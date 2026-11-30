"""Car catalog of a listing site, and matching of free-text names onto it."""

import re
import unicodedata
from collections.abc import Iterable, Iterator
from difflib import get_close_matches
from pathlib import Path
from typing import Annotated, Literal, Self

import yaml
from pydantic import (
    BaseModel,
    ConfigDict,
    Field,
    PrivateAttr,
    StringConstraints,
    ValidationError,
    model_validator,
)

from app.schemas import CarCandidate

# A site's own section for a make: passenger cars, SUVs and pickups, vans, or minibuses.
Section = Literal["car", "suv", "van", "bus"]
Name = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1)]
UrlPath = Annotated[str, StringConstraints(pattern=r"^[a-z0-9]+(?:[.-][a-z0-9]+)*$")]

SERIES_WORDS = {"series", "serie", "serisi", "class", "klasse", "sinifi"}
# Not I, V or X: those can be part of the name (Model X).
GENERATION = re.compile(r"i{2,3}|iv|vi{1,3}|ix|mk\d+")
SERIES_CODE = re.compile(r"[ivx]+|.*\d.*")  # V, G20, 8V
BODY = re.compile(
    r"\b(sports tourer|touring sports|gran coupe|sedan|saloon|hatchback|hb|wagon|estate|sw"
    r"|avant|touring|variant|sportback|grandtour|combi|coupe|cabrio|cabriolet|convertible)\b"
)
# Short names and names with digits differ by one character (A3/A4, 208/2008),
# so only a single longer plain word may be matched approximately.
FUZZY_WORD = re.compile(r"[a-z]{5,}")
FUZZY_CUTOFF = 0.85


class CatalogError(Exception):
    """The catalog file is missing or invalid."""


class _Entry(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    name: Name
    aliases: tuple[Name, ...] = ()

    def names(self) -> Iterator[str]:
        yield self.name
        yield from self.aliases


class Model(_Entry):
    path: UrlPath
    verified: bool = False  # the path was seen as a real address of the site


class Make(_Entry):
    pages: dict[Section, UrlPath] = Field(min_length=1)  # verified pages only
    models: tuple[Model, ...] = ()
    _by_key: dict[str, Model] = PrivateAttr(default_factory=dict)

    @model_validator(mode="after")
    def _index_models(self) -> Self:
        self._by_key.update(_index(self.models))
        return self

    def find_model(self, car: CarCandidate) -> Model | None:
        """Return the model `car` names, or None if the catalog does not have it.

        Extra words are only ignored if they are known to be harmless, so that
        "Corolla Cross" is never taken for "Corolla". Variant words are kept for
        the same reason: they can be part of the name (Megane E-Tech).
        """
        if car.model is None:
            return None
        words = _words(car.model)
        for prefix in self._sub_brand(car.make):
            if model := self._find_exact(prefix + words, car):
                return model
        return _fuzzy(_without_details(self._without_make(words), car.series), self.models)

    def _find_exact(self, words: list[str], car: CarCandidate) -> Model | None:
        short = self._without_make(words)
        base = _without_details(short, car.series)
        # Part of the name can be in another field: Egea + "Cross Hybrid".
        longer = [
            short + details[:count]
            for details in (_words(car.variant or ""), _words(car.series or ""))
            for count in range(len(details), 0, -1)
        ]
        for candidate in (*longer, words, short, base):
            if model := self._by_key.get("".join(candidate)):
                return model
        return None

    def _sub_brand(self, make_name: str | None) -> list[list[str]]:
        """Prefixes to try before the model name: none, then the sub-brand.

        A sub-brand in the make field belongs to the model name: "Mercedes-AMG"
        + "GT" is "AMG GT", "Range Rover" + "Sport" is "Range Rover Sport".
        """
        given = _words(make_name or "")
        extra = [word for word in given if word not in _words(self.name)]
        return [[], extra, given] if extra else [[]]

    def _without_make(self, words: list[str]) -> list[str]:
        """Drop a leading make name: "BMW M3" -> "M3"."""
        for name in sorted(map(_words, self.names()), key=len, reverse=True):
            if len(words) > len(name) and words[: len(name)] == name:
                return words[len(name) :]
        return words


class Catalog(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    makes: tuple[Make, ...]
    _by_key: dict[str, Make] = PrivateAttr(default_factory=dict)

    @model_validator(mode="after")
    def _index_makes(self) -> Self:
        self._by_key.update(_index(self.makes))
        return self

    def find_make(self, name: str | None) -> Make | None:
        words = _words(name or "")
        return self._by_key.get("".join(words)) or _fuzzy(words, self.makes)


def load_catalog(path: Path) -> Catalog:
    """Read a catalog file. Raises CatalogError if it is missing or invalid."""
    try:
        data = yaml.safe_load(path.read_text(encoding="utf-8"))
        return Catalog.model_validate(data)
    except (OSError, UnicodeDecodeError, yaml.YAMLError, ValidationError) as exc:
        raise CatalogError(f"Invalid catalog {path.name}: {exc}") from exc


def _words(text: str) -> list[str]:
    """Split into plain lower-case ASCII words: "Şahin S" -> ["sahin", "s"]."""
    text = text.replace("ı", "i").replace("İ", "I").casefold()
    text = "".join(c for c in unicodedata.normalize("NFKD", text) if not unicodedata.combining(c))
    words = re.findall(r"[a-z0-9]+", text)
    return ["serisi" if word in SERIES_WORDS else word for word in words]


def _without_details(words: list[str], series: str | None) -> list[str]:
    """Drop the generation and body words that follow the model name."""
    codes = {word for word in _words(series or "") if SERIES_CODE.fullmatch(word)}
    rest = BODY.sub(" ", " ".join(words[1:])).split()
    return words[:1] + [
        word for word in rest if word not in codes and not GENERATION.fullmatch(word)
    ]


def _index[E: _Entry](entries: Iterable[E]) -> dict[str, E]:
    """Map every name and alias to its entry. Raises ValueError on a clash."""
    by_key: dict[str, E] = {}
    for entry in entries:
        for name in entry.names():
            key = "".join(_words(name))
            if not key:
                raise ValueError(f"{name!r} has no letters or digits")
            if by_key.setdefault(key, entry) is not entry:
                raise ValueError(
                    f"{name!r} belongs to both {by_key[key].name!r} and {entry.name!r}"
                )
    return by_key


def _fuzzy[E: _Entry](words: list[str], entries: Iterable[E]) -> E | None:
    """Return the entry whose name is a likely misspelling of `words`, if only one is."""
    if len(words) != 1 or not FUZZY_WORD.fullmatch(words[0]):
        return None
    known: dict[str, E] = {}
    for entry in entries:
        for name in entry.names():
            match _words(name):
                case [word] if FUZZY_WORD.fullmatch(word):
                    known[word] = entry
    close = get_close_matches(words[0], known, n=3, cutoff=FUZZY_CUTOFF)
    found = {known[word].name: known[word] for word in close}
    return next(iter(found.values())) if len(found) == 1 else None
