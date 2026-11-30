"""JSON schema sent to the model, and parsing of its answer."""

import json
from typing import Any

from pydantic import ValidationError

from app.llm.base import LLMError
from app.schemas import CarGuess

# Range limits and defaults are not accepted by every provider's strict mode.
# CarGuess enforces the limits after parsing instead.
UNSUPPORTED_KEYS = {"default", "title", "description", "minimum", "maximum"}


def car_guess_schema() -> dict[str, Any]:
    """Return CarGuess as a strict schema: no $ref, every field required."""
    schema = CarGuess.model_json_schema()
    return _strict(schema, schema.get("$defs", {}))


def _strict(node: Any, defs: dict[str, Any]) -> Any:
    if isinstance(node, list):
        return [_strict(item, defs) for item in node]
    if not isinstance(node, dict):
        return node
    if "$ref" in node:
        return _strict(defs[node["$ref"].rsplit("/", 1)[-1]], defs)

    result: dict[str, Any] = {}
    for key, value in node.items():
        if key == "properties":  # field names, not schema keywords
            result[key] = {name: _strict(child, defs) for name, child in value.items()}
        elif key not in UNSUPPORTED_KEYS and key != "$defs":
            result[key] = _strict(value, defs)
    if "properties" in result:
        result["required"] = list(result["properties"])
        result["additionalProperties"] = False
    return result


def parse_car_guess(text: str) -> CarGuess:
    """Parse the model's answer.

    An invalid optional field is dropped instead of failing the whole answer.
    Raises LLMError if there is no JSON object or no usable `is_car`.
    """
    data = _load_object(text)
    while True:
        try:
            return CarGuess.model_validate(data)
        except ValidationError as exc:
            if not _drop_invalid(data, exc):
                raise LLMError("The model's answer does not match the schema") from exc


def _load_object(text: str) -> dict[str, Any]:
    # Some models wrap the object in a code fence or a sentence.
    start, end = text.find("{"), text.rfind("}")
    if start == -1:
        raise LLMError("The model did not return a JSON object")
    try:
        data: dict[str, Any] = json.loads(text[start : end + 1])
    except (ValueError, RecursionError) as exc:
        raise LLMError("The model did not return valid JSON") from exc
    return data


def _drop_invalid(data: dict[str, Any], exc: ValidationError) -> bool:
    """Remove the values `exc` complains about. False if nothing could be removed."""
    fields: set[str] = set()
    bad_alternatives: set[int] = set()
    for error in exc.errors():
        loc = error["loc"]
        if not loc:  # the only whole-object rule is the year order
            fields.update(("year_min", "year_max"))
        elif loc[0] == "alternatives" and len(loc) > 1:
            bad_alternatives.add(int(loc[1]))
        else:
            fields.add(str(loc[0]))

    removable = (fields & data.keys()) - {"is_car"}
    for name in removable:
        del data[name]
    if bad_alternatives:
        data["alternatives"] = [
            item for i, item in enumerate(data["alternatives"]) if i not in bad_alternatives
        ]
    return bool(removable or bad_alternatives)
