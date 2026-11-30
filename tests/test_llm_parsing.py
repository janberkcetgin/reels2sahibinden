import json

import pytest

from app.llm.base import LLMError
from app.llm.parsing import UNSUPPORTED_KEYS, car_guess_schema, parse_car_guess
from app.schemas import BodyType, CarCandidate, CarGuess

FULL = {
    "make": "Tofaş",
    "model": "Şahin",
    "series": None,
    "variant": "1.6 S",
    "year_min": 1990,
    "year_max": 1995,
    "confidence": 0.8,
    "is_car": True,
    "body_type": "sedan",
    "color": "beyaz",
    "alternatives": [{"make": "Tofaş", "model": "Doğan", "confidence": 0.2}],
}


def parse(**changes):
    return parse_car_guess(json.dumps({**FULL, **changes}))


def objects(node):
    if isinstance(node, dict):
        if node.get("type") == "object":
            yield node
        node = list(node.values())
    if isinstance(node, list):
        for child in node:
            yield from objects(child)


def test_schema_is_strict():
    found = list(objects(car_guess_schema()))
    assert len(found) == 2  # CarGuess and its alternatives
    for obj in found:
        assert obj["additionalProperties"] is False
        assert obj["required"] == list(obj["properties"])


def test_schema_has_every_field_and_no_unsupported_keywords():
    schema = car_guess_schema()
    assert set(schema["properties"]) == set(CarGuess.model_fields)
    text = json.dumps(schema)
    for key in UNSUPPORTED_KEYS | {"$ref", "$defs"}:
        assert f'"{key}":' not in text


def test_schema_lists_body_types():
    options = car_guess_schema()["properties"]["body_type"]["anyOf"]
    assert {"type": "null"} in options
    assert [o["enum"] for o in options if "enum" in o] == [[b.value for b in BodyType]]


def test_full_answer():
    guess = parse()
    assert (guess.make, guess.model, guess.variant) == ("Tofaş", "Şahin", "1.6 S")
    assert guess.body_type is BodyType.SEDAN
    assert guess.alternatives == [CarCandidate(make="Tofaş", model="Doğan", confidence=0.2)]


@pytest.mark.parametrize("wrapper", ["```json\n{}\n```", "Here you go: {} Bye.", "\n {} "])
def test_text_around_the_object_is_ignored(wrapper):
    answer = wrapper.replace("{}", json.dumps(FULL))
    assert parse_car_guess(answer).model == "Şahin"


@pytest.mark.parametrize(
    ("field", "bad", "expected"),
    [
        ("confidence", 85, 0.0),
        ("confidence", None, 0.0),
        ("confidence", float("nan"), 0.0),
        ("body_type", "spaceship", None),
        ("year_min", 0, None),
        ("year_max", "yeni", None),
        ("color", ["kırmızı"], None),
        ("variant", 45, None),
        ("alternatives", None, []),
        ("alternatives", "none", []),
    ],
)
def test_invalid_optional_field_is_dropped(field, bad, expected):
    guess = parse(**{field: bad})
    assert getattr(guess, field) == expected
    assert (guess.make, guess.model) == ("Tofaş", "Şahin")


def test_reversed_years_are_dropped():
    guess = parse(year_min=2020, year_max=2010)
    assert (guess.year_min, guess.year_max) == (None, None)
    assert guess.model == "Şahin"


def test_field_and_whole_object_errors_together():
    guess = parse(confidence=85, year_min=2020, year_max=2010)
    assert (guess.confidence, guess.year_min, guess.year_max) == (0.0, None, None)


def test_only_bad_alternatives_are_dropped():
    good = {"make": "Fiat", "model": "131", "confidence": 0.1}
    reversed_years = {"make": "A", "year_min": 2020, "year_max": 2010}
    guess = parse(alternatives=[{"confidence": 9}, good, reversed_years, "x", None])
    assert guess.alternatives == [CarCandidate(**good)]


def test_unknown_fields_are_ignored():
    assert parse(reasoning="...").model == "Şahin"


@pytest.mark.parametrize(
    "answer", ["", "Bilmiyorum", "{not json}", "}{", "[1, 2]", '{"make": "x"']
)
def test_no_usable_json(answer):
    with pytest.raises(LLMError):
        parse_car_guess(answer)


@pytest.mark.parametrize("answer", ['{"make": "Fiat"}', '{"is_car": null}', '{"is_car": "?"}'])
def test_is_car_is_required(answer):
    with pytest.raises(LLMError, match="schema"):
        parse_car_guess(answer)
