#!/usr/bin/env python3
"""Print a session's roadmap in Keel's one fixed layout.

Input is one JSON plan on stdin, written by the session that does the work:

    {"name": "...", "asked": "...", "items": [{"title": "...", "state": "done|now|todo",
                                              "who": "...", "steps": [{"title": "...", "state": "done|todo"}]}]}

The layout is a `# <name>: roadmap` title, one `Asked:` line, then the items. A done item is one
struck line, a not-done item is plain, and the one open item is bold with `(now)` and a clause
saying who acts next. Only the open item lists its steps, unless `--detail` lists every item's.
Exit 0 when printed, 1 when the plan is invalid (each error is written to stderr, nothing to stdout).
"""

import argparse
import json
import re
import sys
import unicodedata

MAX_INPUT = 64 * 1024
MAX_LINE = 120
MAX_ITEMS = 20
MAX_STEPS = 20
OPEN_MARK = " (now): "
ITEM_WRAPPER = len("- ~~~~")
STEP_WRAPPER = len("  - ~~~~")
ITEM_STATES = ("done", "now", "todo")
STEP_STATES = ("done", "todo")
PLAN_KEYS = {"name", "asked", "items"}
ITEM_KEYS = {"title", "state", "who", "steps"}
STEP_KEYS = {"title", "state"}
MARKUP = re.compile(r"[*~_<>|`\\\[\]]|\d{4}-\d{2}-\d{2}|\d+\s*(?:of|/)\s*\d+")
HIDDEN = ("Cc", "Cf", "Cs", "Co", "Cn", "Zl", "Zp")
PLAIN_WORDS = "must be plain words, with no markup, icon, checkbox, date, or count"


def _text_errors(path, value, wrapper, starts_line=False):
    """Return the errors for one text field: a non-empty clean line of plain words.

    `wrapper` is the length of what the layout prints around the field, so the printed line stays
    within MAX_LINE.

    A field that starts a list item (`starts_line`) must not start with `#`, which would make a heading.
    Control, format, surrogate, private-use, and unassigned characters are refused: format characters
    such as U+202E reorder or hide text on the terminal.

    Errors name the field and never quote its value, so a control character in the input cannot
    reach the terminal through an error message.
    """
    if not isinstance(value, str) or not value.strip():
        return [f"{path}: must be a non-empty string"]
    if value != value.strip():
        return [f"{path}: has leading or trailing space"]
    if len(value) > MAX_LINE - wrapper:
        return [f"{path}: longer than {MAX_LINE - wrapper} characters"]
    if any(unicodedata.category(char) in HIDDEN for char in value):
        return [f"{path}: must be one line with no control or invisible character"]
    if MARKUP.search(value) or (starts_line and value.startswith("#")) or any(unicodedata.category(char) in ("So", "Sk") for char in value):
        return [f"{path}: {PLAIN_WORDS}"]
    return []


def _open_line(item):
    """Return the printed line of the open item: bold, `(now)`, and the who-acts-next clause."""
    return f"- **{item['title']}{OPEN_MARK}{item['who']}**"


def _unknown_keys(path, value, allowed):
    """Return one error per key of `value` outside `allowed`."""
    return [f"{path}: unknown key {key!r}" for key in value if key not in allowed]


def _step_errors(path, steps):
    """Return the errors of one item's steps list."""
    if not isinstance(steps, list):
        return [f"{path}: must be a list"]
    if len(steps) > MAX_STEPS:
        return [f"{path}: at most {MAX_STEPS} steps"]
    errors = []
    for number, step in enumerate(steps):
        where = f"{path}[{number}]"
        if not isinstance(step, dict):
            errors.append(f"{where}: must be an object")
            continue
        errors += _unknown_keys(where, step, STEP_KEYS)
        errors += _text_errors(f"{where}.title", step.get("title"), STEP_WRAPPER, starts_line=True)
        if step.get("state") not in STEP_STATES:
            errors.append(f"{where}.state: must be done or todo")
    return errors


def _item_errors(number, item):
    """Return the errors of items[number]."""
    where = f"items[{number}]"
    if not isinstance(item, dict):
        return [f"{where}: must be an object"]
    errors = _unknown_keys(where, item, ITEM_KEYS) + _text_errors(f"{where}.title", item.get("title"), ITEM_WRAPPER, starts_line=True)
    state = item.get("state")
    if state not in ITEM_STATES:
        errors.append(f"{where}.state: must be done, now, or todo")
    if state == "now":
        errors += _text_errors(f"{where}.who", item["who"], len(OPEN_MARK) + 6) if "who" in item else [
            f"{where}.who: the open item needs a who-acts-next clause"
        ]
    elif "who" in item:
        errors.append(f"{where}.who: only the open item has one")
    if state == "now" and not errors and len(_open_line(item)) > MAX_LINE:
        errors.append(f"{where}: the open line is longer than {MAX_LINE} characters")
    if "steps" in item:
        errors += _step_errors(f"{where}.steps", item["steps"])
    return errors


def validate(plan):
    """Return a list of error strings for `plan`; empty when it can be rendered."""
    if not isinstance(plan, dict):
        return ["plan: must be an object"]
    errors = _unknown_keys("plan", plan, PLAN_KEYS)
    errors += _text_errors("name", plan.get("name"), len("# : roadmap")) + _text_errors(
        "asked", plan.get("asked"), len("Asked: ")
    )
    items = plan.get("items")
    if not isinstance(items, list) or not items:
        return errors + ["items: must be a non-empty list"]
    if len(items) > MAX_ITEMS:
        return errors + [f"items: at most {MAX_ITEMS} items"]
    for number, item in enumerate(items):
        errors += _item_errors(number, item)
    if sum(1 for item in items if isinstance(item, dict) and item.get("state") == "now") > 1:
        errors.append("items: only one item may be open now")
    return errors


def render(plan, detail):
    """Return the roadmap text for a valid `plan`; `detail` lists every item's steps, not only the open item's."""
    lines = [f"# {plan['name']}: roadmap", "", f"Asked: {plan['asked']}", ""]
    for item in plan["items"]:
        state = item["state"]
        if state == "done":
            lines.append(f"- ~~{item['title']}~~")
        elif state == "now":
            lines.append(_open_line(item))
        else:
            lines.append(f"- {item['title']}")
        if detail or state == "now":
            for step in item.get("steps", []):
                lines.append(f"  - ~~{step['title']}~~" if step["state"] == "done" else f"  - {step['title']}")
    return "\n".join(lines) + "\n"


def main(argv=None, stdin=None):
    """Read a plan from stdin and print its roadmap; return the exit code."""
    args = argparse.ArgumentParser(description="Print a session roadmap from a JSON plan on stdin.")
    args.add_argument("--detail", action="store_true", help="list the steps of every item, not only the open one")
    options = args.parse_args(argv)
    text = (stdin or sys.stdin).read(MAX_INPUT + 1)
    if len(text) > MAX_INPUT:
        print(f"plan: larger than {MAX_INPUT} characters", file=sys.stderr)
        return 1
    try:
        plan = json.loads(text)
    except ValueError:
        print("plan: not valid JSON", file=sys.stderr)
        return 1
    errors = validate(plan)
    if errors:
        print("\n".join(errors), file=sys.stderr)
        return 1
    sys.stdout.write(render(plan, options.detail))
    return 0


if __name__ == "__main__":
    sys.exit(main())
