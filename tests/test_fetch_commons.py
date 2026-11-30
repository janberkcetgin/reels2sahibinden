from pathlib import Path

import httpx
import pytest
import yaml

from scripts import fetch_commons as fc

JPEG = b"\xff\xd8\xff\xe0fake"
CLIO_V = {"make": "Renault", "model": "Clio", "series": "V", "category": "Renault Clio V"}
CLIO_IV = {**CLIO_V, "series": "IV", "category": "Renault Clio IV"}
CARS = [CLIO_V, CLIO_IV]


def make_page(pageid=1, title="2019 Renault Clio Iconic Front", author="A", **info):
    license_name = info.pop("license", "CC BY-SA 4.0")
    return {
        "pageid": pageid,
        "title": f"File:{title}.jpg",
        "imageinfo": [
            {
                "mime": "image/jpeg",
                "width": 2000,
                "user": "uploader",
                "url": "https://upload.wikimedia.org/full.jpg",
                "thumburl": "https://upload.wikimedia.org/thumb.jpg",
                "descriptionurl": "https://commons.wikimedia.org/wiki/File:X.jpg",
                "extmetadata": {
                    "Artist": {"value": f'<a href="x">{author}</a>'},
                    "LicenseShortName": {"value": license_name},
                },
                **info,
            }
        ],
    }


def fake_fetch(pages, image=JPEG):
    calls = []

    def fetch(url, params):
        calls.append(url)
        request = httpx.Request("GET", url)
        if url == fc.API:
            return httpx.Response(200, json={"query": {"pages": pages}}, request=request)
        return httpx.Response(200, content=image, request=request)

    fetch.calls = calls
    return fetch


def chosen_titles(pages, car=CLIO_V, cars=CARS):
    return [fc._stem(p["title"]) for p in fc.candidates(pages, car, cars)]


@pytest.mark.parametrize(
    ("title", "make", "model", "aliases"),
    [
        ("Renault Mégane 2016", "Renault", "Megane", []),
        ("Škoda Superb III", "Skoda", "Superb", []),
        ("TOFAŞ ŞAHİN", "Tofas", "Sahin", []),
        ("VW Passat B8", "Volkswagen", "Passat", []),
        ("Mercedes C 200", "Mercedes-Benz", "C Class", ["C 200"]),
        ("2019 BMW 320i M Sport", "BMW", "3 Series", [320]),
    ],
)
def test_names_car(title, make, model, aliases):
    assert fc.names_car(title, {"make": make, "model": model, "aliases": aliases})


@pytest.mark.parametrize("title", ["2014 DAF CF 440", "Renault Megane", "Clio", "Renault Cliome"])
def test_names_car_rejects_other_files(title):
    assert not fc.names_car(title, CLIO_V)


@pytest.mark.parametrize(
    "title",
    [
        "Renault Clio interior",
        "Renault Clio Wnętrze",
        "Renault Clio dash",
        "Renault Clio CarDoorHandle",
        "Renault Clio HDRadio",
    ],
)
def test_non_car_views_are_skipped(title):
    assert chosen_titles([make_page(title=title)]) == []


@pytest.mark.parametrize(
    "info",
    [{"license": "GFDL"}, {"license": "Fair use"}, {"mime": "image/png"}, {"width": 300}],
)
def test_unusable_files_are_skipped(info):
    assert chosen_titles([make_page(**info)]) == []


@pytest.mark.parametrize("name", ["CC0", "CC BY 2.0", "CC BY-SA 4.0", "Public domain"])
def test_open_licenses_are_accepted(name):
    assert len(chosen_titles([make_page(license=name)])) == 1


def test_non_commercial_license_is_rejected():
    assert chosen_titles([make_page(license="CC BY-NC 4.0")]) == []


def test_other_generation_in_title_is_rejected():
    assert chosen_titles([make_page(title="Renault Clio IV red")]) == []
    assert len(chosen_titles([make_page(title="Renault Clio V red")])) == 1


@pytest.mark.parametrize("title", ["Renault Clio in Turkey", "Renault Clio wheelchair taxi"])
def test_ordinary_words_are_not_mistaken_for_car_parts(title):
    assert chosen_titles([make_page(title=title)]) == [title]


def test_longer_model_name_is_another_car():
    egea = {"make": "Fiat", "model": "Egea", "aliases": ["Tipo"], "series": None}
    cross = {"make": "Fiat", "model": "Egea Cross", "aliases": ["Tipo Cross"], "series": None}
    pages = [make_page(1, "Fiat Tipo", author="A"), make_page(2, "Fiat Tipo Cross", author="B")]
    assert chosen_titles(pages, egea, [egea, cross]) == ["Fiat Tipo"]
    assert chosen_titles(pages, cross, [egea, cross]) == ["Fiat Tipo Cross"]


def test_one_photo_per_author():
    pages = [make_page(i, f"Renault Clio {i}", author=a) for i, a in enumerate("AABC")]
    assert chosen_titles(pages) == ["Renault Clio 0", "Renault Clio 2", "Renault Clio 3"]


def test_build_stops_at_count(tmp_path):
    pages = [make_page(i, f"Renault Clio {i}", author=str(i)) for i in range(5)]
    fc.build(fake_fetch(pages), [CLIO_V], tmp_path, count=2)
    assert len(list(tmp_path.glob("*.jpg"))) == 2


def test_failed_download_is_replaced_and_short_car_is_topped_up(tmp_path):
    pages = [make_page(i, f"Renault Clio {i}", author=str(i)) for i in range(3)]
    pages[0]["imageinfo"][0]["thumburl"] = "https://evil.example/x.jpg"
    problems = fc.build(fake_fetch(pages[:2]), [CLIO_V], tmp_path, count=2)
    assert len(problems) == 1
    fc.build(fake_fetch(pages), [CLIO_V], tmp_path, count=2)
    labels = yaml.safe_load((tmp_path / "labels.yaml").read_text(encoding="utf-8"))
    assert [label["id"] for label in labels] == ["commons_1", "commons_2"]


def test_label_fields():
    label = fc.make_label(make_page(7), CLIO_V)
    assert label["id"] == "commons_7"
    assert (label["make"], label["model"], label["series"]) == ("Renault", "Clio", "V")
    assert (label["year_min"], label["year_max"]) == (2019, 2019)
    assert label["author"] == "A"
    assert label["license"] == "CC BY-SA 4.0"


@pytest.mark.parametrize("title", ["Renault Clio 2019", "20190405 Renault Clio", "Renault Clio"])
def test_year_only_from_a_leading_year(title):
    assert fc.make_label(make_page(title=title), CLIO_V)["year_min"] is None


def test_build_saves_photos_and_labels(tmp_path):
    assert fc.build(fake_fetch([make_page()]), [CLIO_V], tmp_path) == []
    (label,) = yaml.safe_load((tmp_path / "labels.yaml").read_text(encoding="utf-8"))
    assert (tmp_path / label["file"]).read_bytes() == JPEG


def test_second_build_does_nothing(tmp_path):
    fc.build(fake_fetch([make_page()]), [CLIO_V], tmp_path, count=1)
    fetch = fake_fetch([make_page()])
    fc.build(fetch, [CLIO_V], tmp_path, count=1)
    assert fetch.calls == []


def test_car_without_photos_is_reported(tmp_path):
    problems = fc.build(fake_fetch([make_page(title="DAF truck")]), [CLIO_V], tmp_path)
    assert problems == ["Renault Clio V: no usable photo"]


def test_failing_category_does_not_stop_the_rest(tmp_path):
    good = fake_fetch([make_page()])

    def fetch(url, params):
        if params and params["gcmtitle"] == "Category:Renault Clio IV":
            raise httpx.ConnectError("down")
        return good(url, params)

    problems = fc.build(fetch, [CLIO_IV, CLIO_V], tmp_path)
    assert problems == ["Renault Clio IV: down"]
    assert len(list(tmp_path.glob("*.jpg"))) == 1


def test_html_error_page_is_not_saved_as_a_photo(tmp_path):
    problems = fc.build(fake_fetch([make_page()], image=b"<html>"), [CLIO_V], tmp_path)
    assert any("not a JPEG" in problem for problem in problems)
    assert list(tmp_path.glob("*.jpg")) == []


@pytest.mark.parametrize("url", ["https://evil.example/x.jpg", "http://upload.wikimedia.org/x.jpg"])
def test_photos_come_only_from_wikimedia(tmp_path, url):
    fetch = fake_fetch([])
    with pytest.raises(RuntimeError, match="Unexpected"):
        fc.download(fetch, make_page(thumburl=url), tmp_path / "x.jpg")
    assert fetch.calls == []


def test_api_error_is_raised():
    def fetch(url, params):
        return httpx.Response(200, json={"error": {"info": "bad"}})

    with pytest.raises(RuntimeError, match="bad"):
        fc.list_photos(fetch, "X")


def test_list_photos_follows_continuation():
    replies = [
        {"query": {"pages": [make_page(1)]}, "continue": {"gcmcontinue": "n"}},
        {"query": {"pages": [make_page(2)]}},
    ]
    seen = []

    def fetch(url, params):
        seen.append(params.get("gcmcontinue"))
        return httpx.Response(200, json=replies[len(seen) - 1])

    assert len(fc.list_photos(fetch, "X")) == 2
    assert seen == [None, "n"]


def test_polite_fetch_retries_when_throttled(monkeypatch):
    sleeps = []
    monkeypatch.setattr(fc.time, "sleep", sleeps.append)
    replies = iter([httpx.Response(429, headers={"retry-after": "7"}), httpx.Response(200)])
    client = httpx.Client(transport=httpx.MockTransport(lambda request: next(replies)))
    assert fc.polite_fetch(client, delay=1)("https://x.test/", None).status_code == 200
    assert 7 in sleeps


def test_polite_fetch_gives_up(monkeypatch):
    monkeypatch.setattr(fc.time, "sleep", lambda seconds: None)
    client = httpx.Client(transport=httpx.MockTransport(lambda request: httpx.Response(429)))
    with pytest.raises(httpx.HTTPStatusError):
        fc.polite_fetch(client)("https://x.test/", None)


def test_car_list_is_valid():
    cars = yaml.safe_load(Path(fc.CARS_FILE).read_text(encoding="utf-8"))
    assert len({car["category"] for car in cars}) == len(cars)
    for car in cars:
        assert isinstance(car["model"], str)
        assert car["series"] is None or isinstance(car["series"], str)
