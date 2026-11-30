import pytest

from app.marketplaces.base import MarketplaceError
from app.marketplaces.catalog import Catalog
from app.marketplaces.sahibinden import SahibindenMarketplace
from app.schemas import BodyType, CarCandidate, CarGuess

BASE = "https://www.sahibinden.com/"
SITE = SahibindenMarketplace(
    Catalog.model_validate(
        {
            "makes": [
                {
                    "name": "BMW",
                    "pages": {"car": "bmw", "suv": "arazi-suv-pickup-bmw"},
                    "models": [
                        {"name": "3 Serisi", "path": "bmw-3-serisi", "verified": True},
                        {"name": "X5", "path": "arazi-suv-pickup-bmw-x5", "verified": True},
                        {"name": "X7", "path": "arazi-suv-pickup-bmw-x7"},
                    ],
                },
                {"name": "Togg", "pages": {"suv": "arazi-suv-pickup-togg"}},
                {"name": "Tofaş", "pages": {"car": "tofas"}},
                {"name": "Karsan", "pages": {"bus": "ticari-araclar-minibus-midibus-karsan"}},
            ]
        }
    )
)


def guess(**fields):
    fields = {"is_car": True, "make": "BMW", "model": "3 Series", "confidence": 0.9, **fields}
    return CarGuess(**fields)


def url(**fields):
    return SITE.search_url(guess(**fields))


def test_model_page():
    assert url() == BASE + "bmw-3-serisi"
    assert url(model="X5", body_type="suv") == BASE + "arazi-suv-pickup-bmw-x5"


def test_series_variant_and_colour_do_not_narrow_the_search():
    car = {"series": "G20", "variant": "320i", "color": "siyah", "body_type": "sedan"}
    assert url(**car) == BASE + "bmw-3-serisi"


@pytest.mark.parametrize("name", [None, "i8", "X7"])  # X7 is not verified
def test_make_page_if_the_model_has_no_verified_page(name):
    assert url(model=name) == BASE + "bmw"


@pytest.mark.parametrize("body_type", ["suv", "pickup"])
def test_make_page_for_suvs(body_type):
    assert url(model=None, body_type=body_type) == BASE + "arazi-suv-pickup-bmw"


@pytest.mark.parametrize("body_type", ["sedan", "mpv", "van", "other", None])
def test_make_page_falls_back_to_cars(body_type):
    assert url(model=None, body_type=body_type) == BASE + "bmw"


def test_make_page_uses_the_only_section_there_is():
    assert url(make="Togg", model="T10F", body_type="sedan") == BASE + "arazi-suv-pickup-togg"
    assert (
        url(make="Karsan", model="Jest", body_type="van")
        == BASE + "ticari-araclar-minibus-midibus-karsan"
    )


def test_year_filter_for_a_known_generation():
    expected = BASE + "bmw-3-serisi?a5_min=2019&a5_max=2022"
    assert url(series="G20", year_min=2019, year_max=2022) == expected


def test_year_filter_for_an_exact_year():
    assert url(year_min=2021, year_max=2021) == BASE + "bmw-3-serisi?a5_min=2021&a5_max=2021"


def test_year_filter_for_a_generation_still_on_sale():
    assert url(series="G20", year_min=2019) == BASE + "bmw-3-serisi?a5_min=2019"


@pytest.mark.parametrize(
    "car",
    [
        {"year_min": 2019, "year_max": 2022},  # a guessed range
        {"year_min": 2019},
        {"series": "G20", "year_max": 2022},
        {"series": "G20"},
        {"series": "G20", "year_min": 2019, "year_max": 2022, "confidence": 0.79},
        {"year_min": 2021, "year_max": 2021, "confidence": 0.5},
    ],
)
def test_no_year_filter_if_unsure(car):
    assert url(**car) == BASE + "bmw-3-serisi"


def test_no_year_filter_on_a_make_page():
    assert url(model="i8", series="I12", year_min=2014, year_max=2020) == BASE + "bmw"


def test_confidence_at_the_limit_keeps_the_years():
    assert url(year_min=2021, year_max=2021, confidence=0.8).endswith("a5_max=2021")


@pytest.mark.parametrize("make", [None, "Bugatti"])
def test_unknown_make(make):
    with pytest.raises(MarketplaceError, match="make"):
        url(make=make)


def test_not_a_car():
    with pytest.raises(MarketplaceError, match="no car"):
        url(is_car=False)


def test_normalize_uses_catalog_names():
    car = guess(
        make="bmw",
        series="G20",
        body_type=BodyType.SEDAN,
        alternatives=[CarCandidate(make="TOFAS", model="Şahin", confidence=0.1)],
    )
    normalized = SITE.normalize(car)
    assert (normalized.make, normalized.model) == ("BMW", "3 Serisi")
    assert normalized.series == "G20"
    assert normalized.body_type is BodyType.SEDAN
    assert normalized.alternatives == [
        CarCandidate(make="Tofaş", model="Şahin", confidence=0.1)
    ]
    assert SITE.normalize(normalized) == normalized
    assert (car.make, car.model) == ("bmw", "3 Series")  # the input is not changed
    assert SITE.search_url(normalized) == SITE.search_url(car)


def test_normalize_keeps_unknown_names():
    car = guess(make="Bugatti", model="Chiron")
    assert SITE.normalize(car) == car
    assert SITE.normalize(guess(make="bmw", model="i8")).model == "i8"
    assert SITE.normalize(CarGuess(is_car=False)) == CarGuess(is_car=False)


def test_links_model():
    assert SITE.links_model(guess())
    assert SITE.links_model(guess(model="X5", body_type="suv"))
    for name in (None, "i8", "X7"):  # X7 is not verified
        assert not SITE.links_model(guess(model=name))
    assert not SITE.links_model(guess(make="Lada"))
    assert not SITE.links_model(CarGuess(is_car=False))
