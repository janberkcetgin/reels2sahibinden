"""Compare a guess with the label: does the bot link to the right page?

Names are compared by the page the listing site adapter links to, so spellings
the bot understands ("320i", "Golf VII") count as right.
"""

import re
from dataclasses import dataclass
from enum import StrEnum
from urllib.parse import urlsplit

from app.marketplaces.base import Marketplace, MarketplaceError
from app.schemas import CarGuess
from evals.samples import Label
from fetch_commons import fold

ROMAN = {
    name: str(i)
    for i, name in enumerate("i ii iii iv v vi vii viii ix x xi xii".split(), start=1)
}
GENERATION = re.compile(r"(?:mk|gen)?(\d{1,2})(?:st|nd|rd|th)?")


class Outcome(StrEnum):
    CORRECT = "correct"
    MAKE_PAGE = "make_page"  # right make, but no model page
    WRONG = "wrong"  # another car's page, or a car where there is none
    NOT_FOUND = "not_found"  # no link


@dataclass(frozen=True)
class Score:
    outcome: Outcome
    make_ok: bool
    series_ok: bool | None = None  # None: not scored
    year_ok: bool | None = None  # None: the label or the guess has no year


def score(label: Label, guess: CarGuess | None, site: Marketplace) -> Score:
    """Score one answer. `guess` is None if the model's answer was unusable."""
    if guess is None:
        return Score(Outcome.NOT_FOUND, make_ok=False)
    if not label.is_car:
        outcome = Outcome.WRONG if guess.is_car else Outcome.CORRECT
        return Score(outcome, make_ok=not guess.is_car)
    make_ok = guess.is_car and _same_make(label, guess, site)
    outcome = _outcome(label, guess, site, make_ok)
    if outcome is not Outcome.CORRECT:
        return Score(outcome, make_ok)
    return Score(outcome, make_ok, _series_ok(label, guess), _year_ok(label, guess))


def _outcome(label: Label, guess: CarGuess, site: Marketplace, make_ok: bool) -> Outcome:
    page = _page(guess, site)
    if page is None:
        return Outcome.NOT_FOUND
    if not make_ok:
        return Outcome.WRONG
    if page == _make_page(guess, site):
        # The name may still be right, if the site has no confirmed page for it.
        return Outcome.CORRECT if _same_model_name(label, guess) else Outcome.MAKE_PAGE
    expected = CarGuess(is_car=True, make=label.make, model=label.model)
    return Outcome.CORRECT if page == _page(expected, site) else Outcome.WRONG


def _same_make(label: Label, guess: CarGuess, site: Marketplace) -> bool:
    expected = site.normalize(CarGuess(is_car=True, make=label.make)).make
    actual = site.normalize(guess).make
    return bool(expected and actual) and fold(expected) == fold(actual)


def _same_model_name(label: Label, guess: CarGuess) -> bool:
    names = {fold(name) for name in (label.model or "", *label.aliases)}
    return bool(guess.model) and fold(guess.model) in names


def _page(car: CarGuess, site: Marketplace) -> str | None:
    """Return the linked page without its year filter, or None if there is no link."""
    try:
        return urlsplit(site.search_url(car)).path
    except MarketplaceError:
        return None


def _make_page(car: CarGuess, site: Marketplace) -> str | None:
    return _page(car.model_copy(update={"model": None, "variant": None}), site)


def _year_ok(label: Label, guess: CarGuess) -> bool | None:
    if label.year is None or guess.year_min is None:
        return None
    return guess.year_min <= label.year <= (guess.year_max or label.year)


def _series_ok(label: Label, guess: CarGuess) -> bool | None:
    if label.series is None:
        return None
    actual = _series_words(guess.series or "")
    return any(_series_words(name) <= actual for name in (label.series, *label.series_aliases))


def _series_words(text: str) -> set[str]:
    """Split a generation name: "Mk7.5 facelift" -> {"7", "facelift"}."""
    words = [ROMAN.get(w, w) for w in fold(re.sub(r"(\d)\.\d", r"\1", text)).split()]
    return {m[1] if (m := GENERATION.fullmatch(word)) else word for word in words}
