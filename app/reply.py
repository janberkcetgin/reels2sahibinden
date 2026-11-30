"""Short Turkish plain-text answer for a ReelResult (CLI output and DM text)."""

from dataclasses import dataclass
from enum import StrEnum

from app.pipeline import Option, ReelResult
from app.schemas import CarCandidate, CarGuess
from app.state import Choice

LOW_CONFIDENCE = 0.6

NOT_A_CAR = "Burada bir araba bulamadım."
UNKNOWN_CAR = "Arabayı tanıyamadım."
NO_LINK = "Bu araç için ilan linki oluşturamadım."
UNSURE_PREFIX = "Emin değilim, galiba: "
DISCLAIMER = "Otomatik tahmindir, yanlış olabilir."
MAX_DM_BYTES = 1000  # Instagram's own limit
MAX_NAME_CHARS = 80  # a longer one is not a car's name
ALTERNATIVES_HEADER = "Şunlar da olabilir:"
# The other cars are only worth offering below this; see PLAN.md "2c sonucu".
CHOICES_BELOW = 0.7
MAX_CHOICES = 9  # one digit; the model is asked for up to 3
CAPTION_PREFIX = "Açıklamaya göre: "
UNSURE_CAPTION_PREFIX = "Emin değilim, açıklamaya göre galiba: "
CHOICES_HEADER = "Bu değilse numarasını yaz:"
MAKE_PAGE_NOTE = "{model} için ayrı sayfa bulamadım, tüm {make} ilanları:"
ONLY_CHOICES_HEADER = "Şunlardan biriyse numarasını yaz:"


class Source(StrEnum):
    """What a guess was made from."""

    CAPTION = "caption"
    IMAGES = "images"


@dataclass(frozen=True)
class DmReply:
    text: str
    choices: tuple[Choice, ...] = ()  # in the order they are numbered in the text


def format_reply(result: ReelResult) -> str:
    """Build the message; no markdown."""
    guess = result.guess
    if not guess.is_car:
        return NOT_A_CAR
    lines: list[str] = []
    if guess.make:
        lines += [*_headline(guess, Source.IMAGES), *_link_lines(result)]
    else:
        lines.append(UNKNOWN_CAR)
    lines += _alternative_lines(result)
    return "\n".join(lines)


def format_dm(result: ReelResult, source: Source) -> DmReply:
    """The answer as a DM: one link, and numbered choices if the guess is unsure.

    Choices that do not fit are left out; a link is never cut.
    """
    choices = _choices(result)
    while True:
        text = _dm_text(result, source, choices)
        if len(text.encode()) <= MAX_DM_BYTES or not choices:
            return DmReply(text, choices)
        choices = choices[:-1]


def format_choice(choice: Choice) -> str:
    return f"{choice.name}\n{choice.url}\n\n{DISCLAIMER}"


def _dm_text(result: ReelResult, source: Source, choices: tuple[Choice, ...]) -> str:
    guess = result.guess
    if not guess.is_car:
        lines = [NOT_A_CAR]
    elif guess.make:
        lines = [*_headline(guess, source), *_link_lines(result)]
    else:
        lines = [UNKNOWN_CAR]
    if choices:
        lines += ["", CHOICES_HEADER if guess.make else ONLY_CHOICES_HEADER]
        lines += [f"{number}) {choice.name}" for number, choice in enumerate(choices, start=1)]
    return "\n".join([*lines, "", DISCLAIMER])


def _link_lines(result: ReelResult) -> list[str]:
    """The link, said to be the make's page when the model has none of its own."""
    guess = result.guess
    if not result.url:
        return [NO_LINK]
    if guess.model and not result.model_page:
        note = MAKE_PAGE_NOTE.format(model=_short(guess.model), make=_short(guess.make or ""))
        return [note, result.url]
    return [result.url]


def _headline(guess: CarGuess, source: Source) -> list[str]:
    """The car and, unless it was only read in the caption, how sure the model is."""
    unsure = guess.confidence < LOW_CONFIDENCE
    if source is Source.CAPTION:
        return [(UNSURE_CAPTION_PREFIX if unsure else CAPTION_PREFIX) + _with_years(guess)]
    first = (UNSURE_PREFIX if unsure else "") + _with_years(guess)
    return [first, f"Güven: %{round(guess.confidence * 100)}"]


def _choices(result: ReelResult) -> tuple[Choice, ...]:
    """The other cars that have a link of their own."""
    if not result.guess.is_car or result.guess.confidence >= CHOICES_BELOW:
        return ()
    seen = {car_name(result.guess)}
    choices: list[Choice] = []
    for option in result.alternatives:
        name = car_name(option.car)
        if option.url and name and name not in seen:
            seen.add(name)
            choices.append(Choice(name, option.url))
    return tuple(choices[:MAX_CHOICES])


def _short(name: str) -> str:
    return " ".join(name.split())[:MAX_NAME_CHARS]


def car_name(car: CarCandidate) -> str:
    """Make Model (series) variant, without the unknown parts."""
    parts = [car.make, car.model, f"({car.series})" if car.series else None, car.variant]
    name = " ".join(part for part in parts if part)
    return " ".join(name.split())[:MAX_NAME_CHARS]


def year_range(car: CarCandidate) -> str:
    """Return "2016–2019", "2016", "2016+", "≤2019" or "" if no year is known."""
    low, high = car.year_min, car.year_max
    if low is not None and high is not None:
        return str(low) if low == high else f"{low}–{high}"
    if low is not None:
        return f"{low}+"
    if high is not None:
        return f"≤{high}"
    return ""


def _with_years(car: CarCandidate) -> str:
    years = year_range(car)
    return f"{car_name(car)} · {years}" if years else car_name(car)


def _alternative_lines(result: ReelResult) -> list[str]:
    seen = {car_name(result.guess)}
    lines: list[str] = []
    for option in result.alternatives:
        name = car_name(option.car)
        if not name or name in seen:
            continue
        seen.add(name)
        lines.append(_alternative_line(name, option))
    return [ALTERNATIVES_HEADER, *lines] if lines else []


def _alternative_line(name: str, option: Option) -> str:
    return f"- {name}: {option.url}" if option.url else f"- {name}"
