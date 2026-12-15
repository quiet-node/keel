#!/usr/bin/env python3
"""Check a project's .claude/keel.toml against schema/keel.schema.json.

Exit 0 when the file is valid. Exit 1 and print one "key: problem" line per
problem to stderr when it is not. With --json, a valid file is also printed to
stdout as JSON. Standard library only: the schema keywords used by
keel.schema.json are interpreted here, nothing more.
"""

import argparse
import json
import re
import sys
import tomllib
from pathlib import Path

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
    return f"{path}.{key}" if path else key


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
        if pattern and not re.search(pattern, value):
            errors.append(f"{label}: {value!r} does not match {pattern}")
    elif isinstance(value, (int, float)) and not isinstance(value, bool):
        if "minimum" in schema and value < schema["minimum"]:
            errors.append(f"{label}: expected at least {schema['minimum']}, got {value}")
        if "maximum" in schema and value > schema["maximum"]:
            errors.append(f"{label}: expected at most {schema['maximum']}, got {value}")
    return errors


def load_config(path):
    """Parse the TOML file at path, or raise ValueError with the reason."""
    try:
        return tomllib.loads(Path(path).read_text(encoding="utf-8"))
    except OSError as error:
        raise ValueError(f"{path}: cannot read: {error.strerror}") from error
    except (UnicodeDecodeError, tomllib.TOMLDecodeError) as error:
        raise ValueError(f"{path}: invalid TOML: {error}") from error


def main(argv=None):
    """Run the checker; return the process exit code."""
    parser = argparse.ArgumentParser(description="Check a keel.toml against the Keel schema.")
    parser.add_argument("path", help="path of the keel.toml to check")
    parser.add_argument("--json", action="store_true", help="print a valid config as JSON")
    args = parser.parse_args(argv)
    try:
        config = load_config(args.path)
    except ValueError as error:
        print(error, file=sys.stderr)
        return 1
    schema = json.loads(SCHEMA_PATH.read_text(encoding="utf-8"))
    errors = validate(config, schema, schema)
    if errors:
        print("\n".join(errors), file=sys.stderr)
        return 1
    if args.json:
        print(json.dumps(config, indent=2, default=str))
    return 0


if __name__ == "__main__":
    sys.exit(main())
