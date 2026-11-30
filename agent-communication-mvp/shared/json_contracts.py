from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from jsonschema import Draft202012Validator, ValidationError

from shared.errors import JsonContractError


REQUIRED_SCHEMA_KEYS = {
    "$schema",
    "$id",
    "title",
    "type",
    "required",
    "properties",
}


def load_contract(path: Path) -> dict[str, Any]:
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        raise JsonContractError(str(exc)) from exc
    missing = sorted(REQUIRED_SCHEMA_KEYS - set(data))
    if missing:
        raise JsonContractError(f"missing required schema keys: {', '.join(missing)}")
    try:
        Draft202012Validator.check_schema(data)
    except Exception as exc:
        raise JsonContractError(str(exc)) from exc
    return data


def validate_contract(schema: dict[str, Any], instance: dict[str, Any]) -> None:
    try:
        Draft202012Validator(schema).validate(instance)
    except ValidationError as exc:
        raise JsonContractError(str(exc)) from exc
