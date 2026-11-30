import pytest
from pydantic import ValidationError

from app.schemas import BodyType, CarCandidate, CarGuess


def test_minimal_non_car_guess():
    guess = CarGuess(is_car=False)
    assert guess.make is None
    assert guess.confidence == 0.0
    assert guess.alternatives == []


def test_is_car_is_required():
    with pytest.raises(ValidationError):
        CarGuess()


def test_blank_text_becomes_none_and_text_is_stripped():
    guess = CarGuess(is_car=True, make="  Fiat ", model="   ", series="", color="")
    assert guess.make == "Fiat"
    assert guess.model is None
    assert guess.series is None
    assert guess.color is None


@pytest.mark.parametrize("confidence", [-0.01, 1.01])
def test_confidence_out_of_range(confidence):
    with pytest.raises(ValidationError):
        CarCandidate(confidence=confidence)


@pytest.mark.parametrize("confidence", [0, 1])
def test_confidence_bounds_are_allowed(confidence):
    assert CarCandidate(confidence=confidence).confidence == confidence


def test_reversed_years_are_rejected():
    with pytest.raises(ValidationError, match="year_min"):
        CarCandidate(year_min=2020, year_max=2018)


@pytest.mark.parametrize("year", [0, 1899, 2101])
def test_implausible_year_is_rejected(year):
    with pytest.raises(ValidationError):
        CarCandidate(year_min=year)


def test_single_or_equal_years_are_allowed():
    assert CarCandidate(year_min=2020).year_max is None
    assert CarCandidate(year_min=2020, year_max=2020).year_max == 2020


def test_unknown_body_type_is_rejected():
    with pytest.raises(ValidationError):
        CarGuess(is_car=True, body_type="spaceship")


def test_json_round_trip_keeps_turkish_characters():
    guess = CarGuess(
        is_car=True,
        make="Tofaş",
        model="Şahin",
        body_type=BodyType.SEDAN,
        color="gümüş",
        confidence=0.8,
        alternatives=[CarCandidate(make="Tofaş", model="Doğan", confidence=0.2)],
    )
    assert CarGuess.model_validate_json(guess.model_dump_json()) == guess
