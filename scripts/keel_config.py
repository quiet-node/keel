"""Load and validate a project's .claude/keel.toml, and match paths against its globs.

This is the API Keel's skills and checks import: load(), matches(), ConfigError.
The schema keywords used by schema/keel.schema.json are interpreted here with
the standard library only. Python 3.13 or later (PurePosixPath.full_match).
"""

import json
import math
import re
import tomllib
from pathlib import Path, PurePosixPath

SCHEMA_PATH = Path(__file__).resolve().parent.parent / "schema" / "keel.schema.json"


def type_name(value):
    """Return the JSON Schema name of a parsed TOML value."""
    if isinstance(value, bool):
        return "boolean"
    for python_type, name in (
        (int, "integer"),
        (float, "number"),
        (str, "string"),
        (list, "array"),
        (dict, "object"),
    ):
        if isinstance(value, python_type):
            return name
    return type(value).__name__


def has_type(value, name):
    """Tell whether value is of the JSON Schema type name."""
    actual = type_name(value)
    return actual == name or (name == "number" and actual == "integer")


def resolve(schema, root):
    """Follow a local "$ref", keeping the keywords written next to it."""
    ref = schema.get("$ref")
    if ref is None:
        return schema
    target = root
    for part in ref.removeprefix("#/").split("/"):
        target = target[part]
    return {**resolve(target, root), **{k: v for k, v in schema.items() if k != "$ref"}}


def join(path, key):
    """Extend a dotted key path with an object key or an array index."""
    if isinstance(key, int):
        return f"{path}[{key}]"
    name = key if re.fullmatch(r"[A-Za-z0-9_-]+", key) else json.dumps(key)
    return f"{path}.{name}" if path else name


def validate_any_of(value, schema, root, path):
    """Check value against the one anyOf branch whose type it has."""
    branches = [resolve(branch, root) for branch in schema["anyOf"]]
    for branch in branches:
        if has_type(value, branch.get("type")):
            return validate(value, branch, root, path)
    expected = " or ".join(dict.fromkeys(branch["type"] for branch in branches))
    return [f"{path or 'config'}: expected {expected}, got {type_name(value)}"]


def validate(value, schema, root, path=""):
    """Return the problems of value against schema, each as "key: problem"."""
    schema = resolve(schema, root)
    label = path or "config"
    if "anyOf" in schema:
        return validate_any_of(value, schema, root, path)
    if "type" in schema and not has_type(value, schema["type"]):
        return [f"{label}: expected {schema['type']}, got {type_name(value)}"]
    if "const" in schema and value != schema["const"]:
        return [f"{label}: expected {schema['const']!r}, got {value!r}"]
    if "enum" in schema and value not in schema["enum"]:
        choices = [repr(choice) for choice in schema["enum"]]
        listed = " or ".join(choices) if len(choices) < 3 else ", ".join(choices[:-1]) + ", or " + choices[-1]
        return [f"{label}: expected {listed}, got {value!r}"]
    if isinstance(value, dict):
        return validate_object(value, schema, root, path)
    if isinstance(value, list):
        return validate_array(value, schema, root, path)
    return validate_scalar(value, schema, label)


def validate_object(value, schema, root, path):
    """Check required keys, unknown keys, and each known key's value."""
    errors = [
        f"{join(path, key)}: missing required key"
        for key in schema.get("required", [])
        if key not in value
    ]
    properties = schema.get("properties", {})
    extra = schema.get("additionalProperties", True)
    for key, item in value.items():
        if key in properties:
            errors += validate(item, properties[key], root, join(path, key))
        elif extra is False:
            errors.append(f"{join(path, key)}: unknown key")
        elif isinstance(extra, dict):
            errors += validate(item, extra, root, join(path, key))
    return errors


def validate_array(value, schema, root, path):
    """Check the item count and each item."""
    errors = []
    minimum = schema.get("minItems")
    if minimum is not None and len(value) < minimum:
        errors.append(f"{path}: expected at least {minimum} item(s), got {len(value)}")
    for index, item in enumerate(value):
        errors += validate(item, schema.get("items", {}), root, join(path, index))
    return errors


def validate_scalar(value, schema, label):
    """Check the length, pattern, and bounds of a string or number."""
    errors = []
    if isinstance(value, str):
        if len(value) < schema.get("minLength", 0):
            errors.append(f"{label}: expected at least {schema['minLength']} character(s)")
        pattern = schema.get("pattern")
        if pattern and not re.fullmatch(pattern, value):
            errors.append(f"{label}: {value!r} does not match {pattern}")
    elif isinstance(value, (int, float)) and not isinstance(value, bool):
        if isinstance(value, float) and not math.isfinite(value):
            return [f"{label}: expected a finite number, got {value}"]
        if "minimum" in schema and value < schema["minimum"]:
            errors.append(f"{label}: expected at least {schema['minimum']}, got {value}")
        if "maximum" in schema and value > schema["maximum"]:
            errors.append(f"{label}: expected at most {schema['maximum']}, got {value}")
    return errors


class ConfigError(Exception):
    """A keel.toml that cannot be read or does not match the schema.

    The message is one "key: problem" line per problem, or one line naming the
    file when it cannot be read or parsed.
    """


def check_references(config):
    """Return the problems of ids that name no listed invariant."""
    known = {item["id"] for item in config.get("invariants", [])}
    return [
        f"review.breaker_invariants[{index}]: unknown invariant id {name!r}"
        for index, name in enumerate(config.get("review", {}).get("breaker_invariants", []))
        if name not in known
    ]


def load_file(path):
    """Read, parse, and validate the keel.toml at path; return it as a dict."""
    try:
        config = tomllib.loads(Path(path).read_text(encoding="utf-8"))
    except OSError as error:
        raise ConfigError(f"{path}: cannot read: {error.strerror}") from error
    except ValueError as error:
        raise ConfigError(f"{path}: invalid TOML: {error}") from error
    except RecursionError as error:
        raise ConfigError(f"{path}: invalid TOML: nested too deeply") from error
    schema = json.loads(SCHEMA_PATH.read_text(encoding="utf-8"))
    errors = validate(config, schema, schema) or check_references(config)
    if errors:
        raise ConfigError("\n".join(errors))
    return config


def load(project_dir):
    """Return the validated <project_dir>/.claude/keel.toml; raise ConfigError."""
    return load_file(Path(project_dir) / ".claude" / "keel.toml")


def matches(path, patterns):
    """Tell whether the POSIX path matches any glob; ** matches any depth.

    A pattern ending in / names a folder and everything below it.
    """
    if isinstance(patterns, str):
        raise TypeError("patterns must be a list of globs, not one string")
    posix = PurePosixPath(path)
    return any(
        posix.full_match(pattern + "**" if pattern.endswith("/") else pattern)
        for pattern in patterns
    )
