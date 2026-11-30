"""Data types shared by every layer."""

from enum import StrEnum
from typing import Self

from pydantic import BaseModel, Field, field_validator, model_validator

MIN_YEAR = 1900
MAX_YEAR = 2100


class BodyType(StrEnum):
    SEDAN = "sedan"
    HATCHBACK = "hatchback"
    STATION_WAGON = "station_wagon"
    SUV = "suv"
    COUPE = "coupe"
    CABRIO = "cabrio"
    PICKUP = "pickup"
    MPV = "mpv"
    VAN = "van"
    OTHER = "other"


class CarCandidate(BaseModel):
    """One possible identification. Unknown fields are None."""

    make: str | None = None
    model: str | None = None
    series: str | None = None  # generation / body code: G20, B8, IV
    variant: str | None = None  # engine or trim: 320i, 45 TFSI, Eco-G
    year_min: int | None = Field(default=None, ge=MIN_YEAR, le=MAX_YEAR)
    year_max: int | None = Field(default=None, ge=MIN_YEAR, le=MAX_YEAR)
    confidence: float = Field(default=0.0, ge=0.0, le=1.0)

    @field_validator("make", "model", "series", "variant", mode="before")
    @classmethod
    def _blank_text_to_none(cls, value: object) -> object:
        return _strip_or_none(value)

    @model_validator(mode="after")
    def _check_year_order(self) -> Self:
        if (
            self.year_min is not None
            and self.year_max is not None
            and self.year_min > self.year_max
        ):
            raise ValueError("year_min must not be greater than year_max")
        return self


class CarGuess(CarCandidate):
    """Result of identifying the car in a reel."""

    is_car: bool
    body_type: BodyType | None = None
    color: str | None = None
    # Plain candidates (not CarGuess) keep the JSON schema non-recursive.
    alternatives: list[CarCandidate] = Field(default_factory=list)

    @field_validator("color", mode="before")
    @classmethod
    def _blank_color_to_none(cls, value: object) -> object:
        return _strip_or_none(value)


def _strip_or_none(value: object) -> object:
    if isinstance(value, str):
        return value.strip() or None
    return value
