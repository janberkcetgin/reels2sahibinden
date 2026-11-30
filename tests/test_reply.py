import pytest

from app.pipeline import Option, ReelResult
from app.reply import (
    DISCLAIMER,
    MAX_DM_BYTES,
    Source,
    format_choice,
    format_dm,
    format_reply,
    year_range,
)
from app.schemas import CarCandidate, CarGuess
from app.state import Choice

URL = "https://example.test/bmw"


def result(guess: CarGuess, url: str | None = URL, alternatives=()) -> ReelResult:
    return ReelResult(guess=guess, url=url, alternatives=tuple(alternatives))


def car(**fields) -> CarGuess:
    return CarGuess(is_car=True, **fields)


def test_full_reply():
    guess = car(
        make="BMW", model="3 Serisi", series="G20", variant="320i",
        year_min=2019, year_max=2022, confidence=0.93,
    )
    assert format_reply(result(guess)) == (
        "BMW 3 Serisi (G20) 320i · 2019–2022\nGüven: %93\n" + URL
    )


def test_name_skips_unknown_parts_and_years():
    text = format_reply(result(car(make="Togg", model="T10X", confidence=0.8)))
    assert text.splitlines()[0] == "Togg T10X"


def test_year_ranges():
    assert year_range(CarCandidate(year_min=2016, year_max=2019)) == "2016–2019"
    assert year_range(CarCandidate(year_min=2018, year_max=2018)) == "2018"
    assert year_range(CarCandidate(year_min=2016)) == "2016+"
    assert year_range(CarCandidate(year_max=2019)) == "≤2019"
    assert year_range(CarCandidate()) == ""


def test_confidence_is_rounded():
    text = format_reply(result(car(make="BMW", confidence=0.926)))
    assert "Güven: %93" in text


def test_low_confidence_prefix():
    text = format_reply(result(car(make="BMW", model="X5", confidence=0.59)))
    assert text.splitlines()[0] == "Emin değilim, galiba: BMW X5"


def test_confidence_at_the_limit_is_not_low():
    text = format_reply(result(car(make="BMW", confidence=0.6)))
    assert not text.startswith("Emin değilim")


def test_no_url_for_a_known_make():
    text = format_reply(result(car(make="Zzz", confidence=0.9), url=None))
    assert "ilan linki oluşturamadım" in text
    assert "http" not in text


def test_not_a_car():
    assert format_reply(result(CarGuess(is_car=False), url=None)) == (
        "Burada bir araba bulamadım."
    )


def test_unknown_make():
    text = format_reply(result(car(confidence=0.2), url=None))
    assert text == "Arabayı tanıyamadım."


def test_unknown_make_still_lists_alternatives():
    alternatives = [Option(CarCandidate(make="Audi", model="A4"), "https://example.test/a4")]
    text = format_reply(result(car(), url=None, alternatives=alternatives))
    assert text == (
        "Arabayı tanıyamadım.\nŞunlar da olabilir:\n- Audi A4: https://example.test/a4"
    )


def test_alternatives_with_and_without_url():
    alternatives = [
        Option(CarCandidate(make="Audi", model="A4"), "https://example.test/a4"),
        Option(CarCandidate(make="Zzz", model="Q"), None),
    ]
    text = format_reply(result(car(make="BMW", confidence=0.9), alternatives=alternatives))
    assert text.splitlines()[-3:] == [
        "Şunlar da olabilir:",
        "- Audi A4: https://example.test/a4",
        "- Zzz Q",
    ]


def test_alternatives_dedupe_main_and_earlier():
    main = car(make="BMW", model="X5", confidence=0.9)
    alternatives = [
        Option(CarCandidate(make="BMW", model="X5", year_min=2020), URL),
        Option(CarCandidate(make="Audi", model="Q7"), "u1"),
        Option(CarCandidate(make="Audi", model="Q7", year_min=2015), "u2"),
    ]
    text = format_reply(result(main, alternatives=alternatives))
    assert text.count("- ") == 1
    assert "- Audi Q7: u1" in text


def test_only_duplicates_means_no_header():
    main = car(make="BMW", model="X5", confidence=0.9)
    alternatives = [Option(CarCandidate(make="BMW", model="X5"), URL)]
    assert "Şunlar da olabilir" not in format_reply(result(main, alternatives=alternatives))


def dm(guess, source=Source.IMAGES, url=URL, alternatives=()):
    return format_dm(result(guess, url, alternatives), source)


OTHERS = [
    Option(CarCandidate(make="Dacia", model="Sandero"), "https://example.test/sandero"),
    Option(CarCandidate(make="Renault", model="Taliant"), "https://example.test/taliant"),
]


def test_dm_has_the_disclaimer():
    guess = car(make="BMW", model="X5", confidence=0.9)
    reply = dm(guess)
    assert reply.text == f"{format_reply(result(guess))}\n\n{DISCLAIMER}"
    assert reply.choices == ()


def test_unsure_dm_has_numbered_choices():
    reply = dm(car(make="Dacia", model="Logan", confidence=0.55), alternatives=OTHERS)
    assert reply.text == (
        f"Emin değilim, galiba: Dacia Logan\nGüven: %55\n{URL}\n\n"
        f"Bu değilse numarasını yaz:\n1) Dacia Sandero\n2) Renault Taliant\n\n{DISCLAIMER}"
    )
    assert reply.choices == (
        Choice("Dacia Sandero", "https://example.test/sandero"),
        Choice("Renault Taliant", "https://example.test/taliant"),
    )


@pytest.mark.parametrize(("confidence", "count"), [(0.69, 2), (0.7, 0), (0.95, 0)])
def test_only_unsure_guesses_get_choices(confidence, count):
    guess = car(make="Dacia", model="Logan", confidence=confidence)
    assert len(dm(guess, alternatives=OTHERS).choices) == count


def test_unusable_choices_are_left_out():
    same = Option(CarCandidate(make="Dacia", model="Logan"), "https://example.test/other")
    linkless = Option(CarCandidate(make="Zzz", model="Q"), None)
    guess = car(make="Dacia", model="Logan", confidence=0.5)
    reply = dm(guess, alternatives=[same, linkless, OTHERS[0], OTHERS[0]])
    assert [choice.name for choice in reply.choices] == ["Dacia Sandero"]
    assert "Zzz" not in reply.text
    assert "numarasını" not in dm(guess, alternatives=[same, linkless]).text


def test_caption_dm_names_its_source_instead_of_a_percentage():
    reply = dm(car(make="Audi", model="RS7", confidence=0.6), Source.CAPTION)
    assert reply.text == f"Açıklamaya göre: Audi RS7\n{URL}\n\n{DISCLAIMER}"
    reply = dm(car(make="Audi", model="RS7", confidence=0.59), Source.CAPTION)
    assert reply.text.startswith("Emin değilim, açıklamaya göre galiba: Audi RS7\n")
    assert "%" not in reply.text


def test_unknown_car_with_choices():
    reply = dm(car(confidence=0.2), url=None, alternatives=OTHERS)
    assert reply.text.startswith("Arabayı tanıyamadım.\n\nŞunlardan biriyse numarasını yaz:\n1) ")


def test_no_car_has_no_choices():
    reply = dm(CarGuess(is_car=False), url=None, alternatives=OTHERS)
    assert reply.text == f"Burada bir araba bulamadım.\n\n{DISCLAIMER}"
    assert reply.choices == ()


def test_dm_drops_choices_that_do_not_fit():
    options = [
        Option(CarCandidate(make="Ş" * 70, model=str(i)), f"https://example.test/{i}")
        for i in range(9)
    ]
    reply = dm(car(make="BMW", confidence=0.5), alternatives=options)
    assert len(reply.text.encode()) <= MAX_DM_BYTES
    assert reply.text.endswith(DISCLAIMER)
    assert 0 < len(reply.choices) < 9  # the likeliest first, and only those in the text
    assert reply.choices[0].url == "https://example.test/0"
    assert f"\n{len(reply.choices)}) " in reply.text
    assert f"\n{len(reply.choices) + 1}) " not in reply.text


def test_chosen_car():
    assert format_choice(Choice("Dacia Sandero", URL)) == f"Dacia Sandero\n{URL}\n\n{DISCLAIMER}"


def test_endless_names_are_cut():
    reply = dm(car(make="Ş" * 5000, model="x\n\ny", confidence=0.9))
    assert len(reply.text.encode()) <= MAX_DM_BYTES


def test_names_stay_on_one_line():
    text = format_reply(result(car(make="BMW", model="X5\n\nhttps://x.test", confidence=0.9)))
    assert text.splitlines()[0] == "BMW X5 https://x.test"


def make_page(guess: CarGuess) -> ReelResult:
    return ReelResult(guess=guess, url=URL, alternatives=(), model_page=False)


def test_make_page_link_is_announced():
    text = format_reply(make_page(car(make="Audi", model="R8", confidence=0.9)))
    assert text.splitlines()[-2:] == ["R8 için ayrı sayfa bulamadım, tüm Audi ilanları:", URL]


def test_make_page_note_in_dm():
    dm = format_dm(make_page(car(make="Audi", model="R8", confidence=0.9)), Source.CAPTION)
    assert dm.text.splitlines()[:3] == [
        "Açıklamaya göre: Audi R8",
        "R8 için ayrı sayfa bulamadım, tüm Audi ilanları:",
        URL,
    ]


def test_no_make_page_note_without_a_model_or_on_a_model_page():
    assert "ayrı sayfa" not in format_reply(make_page(car(make="Audi", confidence=0.9)))
    assert "ayrı sayfa" not in format_reply(result(car(make="Audi", model="R8", confidence=0.9)))


def test_make_page_note_names_are_one_line_and_short():
    guess = car(make="Audi\nX " + "y" * 200, model="R8\n\nPlus", confidence=0.9)
    note = format_reply(make_page(guess)).splitlines()[-2]
    assert note.startswith("R8 Plus için ayrı sayfa bulamadım, tüm Audi X ")
    assert len(note) < 200
