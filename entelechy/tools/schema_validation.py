"""P2-10: lightweight JSON-Schema argument validation for tool calls.

Covers the schema subset used by built-in ToolSpecs (type / required /
properties / enum / items / additionalProperties / numeric and length bounds)
without adding a new dependency.  Invalid arguments are rejected *before*
permission/approval/execution so the model gets a precise, recoverable error
instead of a handler traceback.
"""
from __future__ import annotations

from typing import Any

_TYPE_MAP: dict[str, tuple[type, ...]] = {
    "string": (str,),
    "integer": (int,),
    "number": (int, float),
    "boolean": (bool,),
    "array": (list,),
    "object": (dict,),
}


def _type_ok(value: Any, expected: str) -> bool:
    if expected == "null":
        return value is None
    if expected == "integer":
        # bool is a subclass of int in Python; JSON Schema treats it separately.
        return isinstance(value, int) and not isinstance(value, bool)
    if expected == "number":
        return isinstance(value, (int, float)) and not isinstance(value, bool)
    types = _TYPE_MAP.get(expected)
    if types is None:
        return True
    if expected == "boolean":
        return isinstance(value, bool)
    return isinstance(value, types) and not (expected != "boolean" and isinstance(value, bool))


def validate_value(schema: Any, value: Any, path: str = "$") -> list[str]:
    """Validate one value against a schema fragment; return error messages."""
    if not isinstance(schema, dict) or not schema:
        return []
    errors: list[str] = []
    expected = schema.get("type")
    if isinstance(expected, str):
        if value is not None or expected == "null":
            if not _type_ok(value, expected):
                errors.append(f"{path}: expected {expected}, got {type(value).__name__}")
                return errors
    elif isinstance(expected, list):
        if not any(_type_ok(value, str(t)) for t in expected):
            errors.append(f"{path}: expected one of {expected}, got {type(value).__name__}")
            return errors
    if "enum" in schema and isinstance(schema["enum"], list):
        if value not in schema["enum"]:
            allowed = ", ".join(str(v) for v in schema["enum"])
            errors.append(f"{path}: must be one of [{allowed}], got {value!r}")
    if isinstance(value, str):
        if isinstance(schema.get("minLength"), int) and len(value) < schema["minLength"]:
            errors.append(f"{path}: length {len(value)} < minLength {schema['minLength']}")
        if isinstance(schema.get("maxLength"), int) and len(value) > schema["maxLength"]:
            errors.append(f"{path}: length {len(value)} > maxLength {schema['maxLength']}")
    if isinstance(value, (int, float)) and not isinstance(value, bool):
        if isinstance(schema.get("minimum"), (int, float)) and value < schema["minimum"]:
            errors.append(f"{path}: {value} < minimum {schema['minimum']}")
        if isinstance(schema.get("maximum"), (int, float)) and value > schema["maximum"]:
            errors.append(f"{path}: {value} > maximum {schema['maximum']}")
    if isinstance(value, list):
        item_schema = schema.get("items")
        if isinstance(item_schema, dict):
            for idx, item in enumerate(value):
                errors.extend(validate_value(item_schema, item, f"{path}[{idx}]"))
    if isinstance(value, dict):
        properties = schema.get("properties") if isinstance(schema.get("properties"), dict) else {}
        required = schema.get("required") if isinstance(schema.get("required"), list) else []
        for key in required:
            if key not in value:
                errors.append(f"{path}.{key}: required field missing")
        for key, item in value.items():
            if key in properties:
                errors.extend(validate_value(properties[key], item, f"{path}.{key}"))
            elif schema.get("additionalProperties") is False:
                errors.append(f"{path}.{key}: unexpected field")
    return errors


def validate_arguments(schema: Any, arguments: Any) -> list[str]:
    """Validate tool arguments against the tool's top-level JSON Schema."""
    if not isinstance(schema, dict) or not schema:
        return []
    if arguments is None:
        arguments = {}
    if not isinstance(arguments, dict):
        return [f"$: expected object arguments, got {type(arguments).__name__}"]
    # Only enforce schemas that actually describe an object shape.
    if not any(k in schema for k in ("properties", "required", "additionalProperties")):
        return []
    return validate_value(schema, arguments)


def format_validation_errors(tool_name: str, errors: list[str], limit: int = 5) -> str:
    shown = errors[:limit]
    suffix = f" (+{len(errors) - limit} more)" if len(errors) > limit else ""
    return f"Invalid arguments for tool '{tool_name}': " + "; ".join(shown) + suffix
