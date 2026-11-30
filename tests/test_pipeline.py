import pytest

from app.llm.base import LLMError
from app.marketplaces.base import MarketplaceError
from app.marketplaces.sahibinden import SahibindenMarketplace
from app.pipeline import Option, ReelResult, find_car, link_guess
from app.schemas import BodyType, CarCandidate, CarGuess


class FakeLLM:
    def __init__(self, guess: CarGuess | Exception) -> None:
        self.guess = guess
        self.calls: list[tuple[list[bytes], str]] = []

    def identify_car(self, frames: list[bytes], caption: str) -> CarGuess:
        self.calls.append((frames, caption))
        if isinstance(self.guess, Exception):
            raise self.guess
        return self.guess


class FakeMarketplace:
    """Links every known make; records the guesses it was asked to link."""

    name = "fake"

    def __init__(self, unknown: tuple[str, ...] = (), make_only: bool = False) -> None:
        self.unknown = unknown
        self.make_only = make_only
        self.linked: list[CarGuess] = []

    def normalize(self, car: CarGuess) -> CarGuess:
        return car

    def links_model(self, car: CarGuess) -> bool:
        return not self.make_only

    def search_url(self, car: CarGuess) -> str:
        self.linked.append(car)
        if not car.make or car.make in self.unknown:
            raise MarketplaceError("unknown")
        return f"https://example.test/{car.make}/{car.model}"


def car(**fields) -> CarGuess:
    return CarGuess(is_car=True, **fields)


def test_passes_frames_and_caption_to_the_llm():
    llm = FakeLLM(car(make="BMW", model="3 Serisi", confidence=0.9))
    find_car([b"a", b"b"], "başlık", llm, FakeMarketplace())
    assert llm.calls == [([b"a", b"b"], "başlık")]


def test_main_url():
    llm = FakeLLM(car(make="BMW", model="3 Serisi", confidence=0.9))
    result = find_car([b"x"], "", llm, FakeMarketplace())
    assert result.url == "https://example.test/BMW/3 Serisi"
    assert result.alternatives == ()


def test_unknown_make_has_no_url():
    llm = FakeLLM(car(make="Zzz", model="Q"))
    result = find_car([b"x"], "", llm, FakeMarketplace(unknown=("Zzz",)))
    assert result.url is None


def test_not_a_car_skips_the_marketplace():
    market = FakeMarketplace()
    llm = FakeLLM(
        CarGuess(is_car=False, alternatives=[CarCandidate(make="BMW", model="X5")])
    )
    result = find_car([b"x"], "", llm, market)
    assert result.url is None
    assert result.alternatives == ()
    assert market.linked == []


def test_alternatives_get_links_and_inherit_body_type():
    market = FakeMarketplace(unknown=("Zzz",))
    llm = FakeLLM(
        car(
            make="Audi", model="A4", body_type=BodyType.STATION_WAGON,
            alternatives=[
                CarCandidate(make="BMW", model="3 Serisi", confidence=0.3),
                CarCandidate(make="Zzz", model="Q"),
            ],
        )
    )
    result = find_car([b"x"], "", llm, market)
    assert [(o.car.make, o.url) for o in result.alternatives] == [
        ("BMW", "https://example.test/BMW/3 Serisi"),
        ("Zzz", None),
    ]
    linked_alternatives = [g for g in market.linked if g.make != "Audi"]
    assert all(g.is_car for g in linked_alternatives)
    assert all(g.body_type is BodyType.STATION_WAGON for g in linked_alternatives)
    assert linked_alternatives[0].confidence == 0.3


def test_alternatives_without_make_are_dropped():
    llm = FakeLLM(
        car(make="Audi", alternatives=[CarCandidate(model="A4"), CarCandidate(make="BMW")])
    )
    result = find_car([b"x"], "", llm, FakeMarketplace())
    assert [o.car.make for o in result.alternatives] == ["BMW"]


def test_llm_error_propagates():
    with pytest.raises(LLMError):
        find_car([b"x"], "", FakeLLM(LLMError("boom")), FakeMarketplace())


def test_with_the_real_sahibinden_marketplace():
    llm = FakeLLM(car(make="Zzz Motors", model="Q", confidence=0.9))
    result = find_car([b"x"], "", llm, SahibindenMarketplace())
    assert isinstance(result, ReelResult)
    assert result.url is None


def test_option_is_frozen():
    option = Option(car=CarCandidate(make="BMW"), url=None)
    with pytest.raises(AttributeError):
        option.url = "x"  # type: ignore[misc]


class PageMarketplace(FakeMarketplace):
    """One page per make, with a year filter."""

    def search_url(self, car: CarGuess) -> str:
        super().search_url(car)
        return f"https://example.test/{car.make}" + (f"?y={car.year_min}" if car.year_min else "")


def test_alternatives_with_an_already_linked_page_are_left_out():
    market = PageMarketplace(unknown=("Zzz",))
    guess = car(
        make="BMW", model="X5", year_min=2019, year_max=2022,
        alternatives=[
            CarCandidate(make="BMW", model="X6", year_min=2015),
            CarCandidate(make="Audi", model="Q7", year_min=2015),
            CarCandidate(make="Audi", model="Q8"),
            CarCandidate(make="Zzz", model="A"),
            CarCandidate(make="Zzz", model="B"),
        ],
    )  # fmt: skip
    result = find_car([b"x"], "", FakeLLM(guess), market)
    assert result.url == "https://example.test/BMW?y=2019"
    assert [(o.car.model, o.url) for o in result.alternatives] == [
        ("Q7", "https://example.test/Audi"),
        ("A", None),
        ("B", None),
    ]


def test_amg_gt_has_its_own_page():
    guess = car(make="Mercedes-AMG", model="AMG GT 63", series="C192", confidence=0.6)
    result = find_car([b"x"], "", FakeLLM(guess), SahibindenMarketplace())
    assert result.url == "https://www.sahibinden.com/mercedes-benz-amg-gt"


def test_result_says_whether_the_link_reaches_the_model():
    assert link_guess(car(make="Audi", model="R8"), FakeMarketplace()).model_page
    result = link_guess(car(make="Audi", model="R8"), FakeMarketplace(make_only=True))
    assert result.url and not result.model_page
