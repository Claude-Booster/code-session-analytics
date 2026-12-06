"""Small stdlib checker for the analytics snapshot schema.

Supports the subset of JSON Schema used by schemas/analytics_snapshot.schema.json:
type (single or list), const, enum, minimum, required, properties, items and
additionalProperties given as a schema (typed maps). Unknown keys in the checked
object are ignored. Error messages never echo the checked values.
"""
import json
from pathlib import Path

SCHEMA_PATH = Path(__file__).resolve().parent.parent / "schemas" / "analytics_snapshot.schema.json"

_cache = {}


def load_schema(path=None):
    """Read the schema file (binary, read-only). Cached for the default path."""
    use_default = path is None
    if use_default and "default" in _cache:
        return _cache["default"]
    target = SCHEMA_PATH if use_default else Path(path)
    schema = json.loads(target.read_bytes().decode("utf-8"))
    if not isinstance(schema, dict):
        raise ValueError("schema must be a JSON object")
    if use_default:
        _cache["default"] = schema
    return schema


def _type_name(value):
    if value is None:
        return "null"
    if isinstance(value, bool):
        return "boolean"
    if isinstance(value, int):
        return "integer"
    if isinstance(value, float):
        return "number"
    if isinstance(value, str):
        return "string"
    if isinstance(value, list):
        return "array"
    if isinstance(value, dict):
        return "object"
    return "unknown"


def _type_ok(value, expected):
    actual = _type_name(value)
    if actual == expected:
        return True
    return expected == "number" and actual == "integer"


def _check(value, spec, path, errors):
    if not isinstance(spec, dict):
        return
    want = spec.get("type")
    if want is not None:
        wanted = want if isinstance(want, list) else [want]
        if not any(_type_ok(value, w) for w in wanted):
            errors.append("%s: expected %s, got %s" % (path, "|".join(wanted), _type_name(value)))
            return
    if "const" in spec and value != spec["const"]:
        errors.append("%s: value is not the allowed constant" % path)
    if "enum" in spec and value not in spec["enum"]:
        errors.append("%s: value is not one of the allowed values" % path)
    minimum = spec.get("minimum")
    if minimum is not None and isinstance(value, (int, float)) and not isinstance(value, bool):
        if value < minimum:
            errors.append("%s: below minimum %s" % (path, minimum))
    if isinstance(value, dict):
        for name in spec.get("required", []):
            if name not in value:
                errors.append("%s.%s: missing required key" % (path, name))
        props = spec.get("properties", {})
        extra = spec.get("additionalProperties")
        for name in sorted(value, key=str):
            child = "%s.%s" % (path, name)
            if name in props:
                _check(value[name], props[name], child, errors)
            elif isinstance(extra, dict):
                _check(value[name], extra, child, errors)
    elif isinstance(value, list):
        items = spec.get("items")
        if isinstance(items, dict):
            for index, item in enumerate(value):
                _check(item, items, "%s[%d]" % (path, index), errors)


def validate_snapshot(obj, schema=None):
    """Return a list of problems (empty list means valid)."""
    if not isinstance(obj, dict):
        return ["snapshot: expected object, got %s" % _type_name(obj)]
    spec = schema if schema is not None else load_schema()
    expected = spec.get("properties", {}).get("schema_version", {}).get("const")
    if expected is not None and "schema_version" in obj and obj["schema_version"] != expected:
        return ["schema_version mismatch: expected %s" % expected]
    errors = []
    _check(obj, spec, "snapshot", errors)
    # Keep paths short: drop the leading root name.
    return [e.replace("snapshot.", "", 1) if e.startswith("snapshot.") else e for e in errors]
