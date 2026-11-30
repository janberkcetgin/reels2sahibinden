"""Frames and caption in, identified car and search links out."""

from dataclasses import dataclass

from app.llm.base import VisionLLM
from app.marketplaces.base import Marketplace, MarketplaceError
from app.schemas import CarCandidate, CarGuess


@dataclass(frozen=True)
class Option:
    """A possible car and its search link, if one could be made."""

    car: CarCandidate
    url: str | None


@dataclass(frozen=True)
class ReelResult:
    guess: CarGuess
    url: str | None
    alternatives: tuple[Option, ...]
    model_page: bool = True  # False: `url` only reaches the make's page


def find_car(
    frames: list[bytes], caption: str, llm: VisionLLM, marketplace: Marketplace
) -> ReelResult:
    """Identify the car and build search links. LLMError propagates."""
    return link_guess(llm.identify_car(frames, caption), marketplace)


def link_guess(guess: CarGuess, marketplace: Marketplace) -> ReelResult:
    """Put the guess in the site's own names and build its links."""
    guess = marketplace.normalize(guess)
    if not guess.is_car:
        return ReelResult(guess=guess, url=None, alternatives=())
    return ReelResult(
        guess=guess,
        url=_url_or_none(marketplace, guess),
        alternatives=_alternatives(guess, marketplace),
        model_page=marketplace.links_model(guess),
    )


def is_confident_match(result: ReelResult, min_confidence: float) -> bool:
    """True if the result names a model, has a link and is at least this sure."""
    guess = result.guess
    return bool(
        guess.is_car
        and guess.make
        and guess.model
        and result.url
        and guess.confidence >= min_confidence
    )


def _alternatives(guess: CarGuess, marketplace: Marketplace) -> tuple[Option, ...]:
    """The other cars, without those whose page is already linked."""
    seen = {_page(guess, marketplace)}
    options: list[Option] = []
    for candidate in guess.alternatives:
        if not candidate.make:
            continue
        page = _page(_as_guess(candidate, guess), marketplace)
        if page is None or page not in seen:
            seen.add(page)
            options.append(Option(car=candidate, url=page))
    return tuple(options)


def _page(car: CarGuess, marketplace: Marketplace) -> str | None:
    """The link without a year filter."""
    yearless = car.model_copy(update={"year_min": None, "year_max": None})
    return _url_or_none(marketplace, yearless)


def _as_guess(candidate: CarCandidate, main: CarGuess) -> CarGuess:
    """Wrap an alternative so the marketplace can link it; it shares the body type."""
    return CarGuess(
        **candidate.model_dump(), is_car=True, body_type=main.body_type
    )


def _url_or_none(marketplace: Marketplace, car: CarGuess) -> str | None:
    try:
        return marketplace.search_url(car)
    except MarketplaceError:
        return None
