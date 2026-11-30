"""Search links for sahibinden.com. Never fetches the site."""

from pathlib import Path
from urllib.parse import urlencode

from app.marketplaces.base import MarketplaceError
from app.marketplaces.catalog import Catalog, Make, Model, Section, load_catalog
from app.schemas import BodyType, CarCandidate, CarGuess

BASE_URL = "https://www.sahibinden.com"
CATALOG_FILE = Path(__file__).resolve().parents[2] / "data" / "catalog_sahibinden.yaml"

YEAR_MIN_PARAM = "a5_min"
YEAR_MAX_PARAM = "a5_max"
# `confidence` is about make and model, so it is only a rough guard for the years.
MIN_CONFIDENCE_FOR_YEARS = 0.8

SECTIONS: dict[BodyType, Section] = {
    BodyType.SUV: "suv",
    BodyType.PICKUP: "suv",
    BodyType.MPV: "van",
    BodyType.VAN: "van",
}
FALLBACK_SECTIONS: tuple[Section, ...] = ("car", "suv", "van", "bus")


class SahibindenMarketplace:
    """Marketplace for sahibinden.com."""

    name = "sahibinden"

    def __init__(self, catalog: Catalog | None = None) -> None:
        self._catalog = catalog or load_catalog(CATALOG_FILE)

    def normalize(self, car: CarGuess) -> CarGuess:
        """Use the catalog's names where they are known; leave the rest as it is."""
        alternatives = [self._renamed(other) for other in car.alternatives]
        return self._renamed(car).model_copy(update={"alternatives": alternatives})

    def links_model(self, car: CarGuess) -> bool:
        make = self._catalog.find_make(car.make)
        return car.is_car and make is not None and _linked_model(make, car) is not None

    def search_url(self, car: CarGuess) -> str:
        """Link to the model's page, or to the make's page if the model is not known.

        Series, variant and body type never narrow the search: a wrong filter
        hides listings. Raises MarketplaceError if the make is not known either.
        """
        if not car.is_car:
            raise MarketplaceError("There is no car to search for")
        make = self._catalog.find_make(car.make)
        if make is None:
            raise MarketplaceError(f"Unknown make: {car.make!r}")
        model = _linked_model(make, car)
        if model is None:
            return f"{BASE_URL}/{_make_page(make, car.body_type)}"
        years = _year_filter(car)
        query = f"?{urlencode(years)}" if years else ""
        return f"{BASE_URL}/{model.path}{query}"

    def _renamed[C: CarCandidate](self, car: C) -> C:
        make = self._catalog.find_make(car.make)
        if make is None:
            return car
        model = make.find_model(car)
        names = {"make": make.name, "model": model.name if model else car.model}
        return car.model_copy(update=names)


def _linked_model(make: Make, car: CarCandidate) -> Model | None:
    """The model's catalog entry if its page may be linked (verified)."""
    model = make.find_model(car)
    return model if model is not None and model.verified else None


def _make_page(make: Make, body_type: BodyType | None) -> str:
    preferred = SECTIONS.get(body_type, "car") if body_type else "car"
    return next(
        make.pages[section]
        for section in (preferred, *FALLBACK_SECTIONS)
        if section in make.pages
    )


def _year_filter(car: CarCandidate) -> dict[str, int]:
    """Return the year parameters, or {} unless the years are well supported."""
    is_exact = car.year_min == car.year_max
    if (
        car.year_min is None
        or car.confidence < MIN_CONFIDENCE_FOR_YEARS
        or not (car.series or is_exact)
    ):
        return {}
    years = {YEAR_MIN_PARAM: car.year_min}
    if car.year_max is not None:
        years[YEAR_MAX_PARAM] = car.year_max
    return years
