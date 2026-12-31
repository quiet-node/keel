#!/usr/bin/env python3
"""Print a session's roadmap in Keel's one fixed layout.

Input is one JSON plan on stdin, written by the session that does the work:

    {"name": "...", "asked": "...", "items": [{"title": "...", "state": "done|waiting|now|todo",
        "who": "...", "steps": [{"title": "...", "state": "done|waiting|now|todo"}]}]}

`name` is the project's name. An item that is waiting or now has `who`, a short clause printed after
its title; no other item and no step has one. The layout is a `# <name> Roadmap` title, one `Asked:`
line, one line explaining the icons, then every item with every step the plan gives it. Done is
struck, waiting for the user is a red circle and bold, now is a yellow circle, todo is plain. An item
with a waiting step prints as waiting. Steps are sorted by state; items keep the order of the plan.
Exit 0 when printed, 1 when the plan is invalid (each error is written to stderr, nothing to stdout).
"""

import json
import re
import sys
import unicodedata

MAX_INPUT = 64 * 1024
MAX_LINE = 120
MAX_ITEMS = 20
MAX_STEPS = 20
LINES = {"done": "- ~~{}~~", "waiting": "- 🔴 **{}**", "now": "- 🟡 {}", "todo": "- {}"}
STATES = tuple(LINES)  # also the order of the steps inside an item
ACTIVE = ("waiting", "now")
STEP_INDENT = "  "
LEGEND = "🔴 = waiting for you · 🟡 = in progress"
PLAN_KEYS = {"name", "asked", "items"}
ITEM_KEYS = {"title", "state", "who", "steps"}
STEP_KEYS = {"title", "state"}
MARKUP = re.compile(r"[*~_<>|`\\\[\]]|\d{4}-\d{2}-\d{2}|\d+\s*(?:of|/)\s*\d+")
HIDDEN = ("Cc", "Cf", "Cs", "Co", "Cn", "Zl", "Zp")
PLAIN_WORDS = "must be plain words, with no markup, icon, checkbox, date, or count"


def _text_errors(path, value, starts_line=False):
    """Return the errors for one text field: a non-empty clean line of plain words.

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
    if any(unicodedata.category(char) in HIDDEN for char in value):
        return [f"{path}: must be one line with no control or invisible character"]
    if MARKUP.search(value) or (starts_line and value.startswith("#")) or any(unicodedata.category(char) in ("So", "Sk") for char in value):
        return [f"{path}: {PLAIN_WORDS}"]
    return []


def _length_errors(path, line):
    """Return the error for a printed `line` longer than MAX_LINE, its icon and marks included."""
    return [f"{path}: the printed line is longer than {MAX_LINE} characters"] if len(line) > MAX_LINE else []


def _step_line(step):
    """Return the printed line of one step."""
    return STEP_INDENT + LINES[step["state"]].format(step["title"])


def _item_line(item):
    """Return the printed line of one item; a `now` item with a waiting step prints as waiting."""
    state = item["state"]
    if state == "now" and any(step["state"] == "waiting" for step in item.get("steps", [])):
        state = "waiting"
    text = f"{item['title']}: {item['who']}" if state in ACTIVE else item["title"]
    return LINES[state].format(text)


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
        found = _unknown_keys(where, step, STEP_KEYS) + _text_errors(f"{where}.title", step.get("title"), starts_line=True)
        if step.get("state") not in STATES:
            found.append(f"{where}.state: must be done, waiting, now, or todo")
        errors += found or _length_errors(where, _step_line(step))
    return errors


def _item_errors(number, item):
    """Return the errors of items[number].

    The checks that read the steps together with the item run only once every field is valid.
    """
    where = f"items[{number}]"
    if not isinstance(item, dict):
        return [f"{where}: must be an object"]
    errors = _unknown_keys(where, item, ITEM_KEYS) + _text_errors(f"{where}.title", item.get("title"), starts_line=True)
    state = item.get("state")
    if state not in STATES:
        errors.append(f"{where}.state: must be done, waiting, now, or todo")
    if state in ACTIVE:
        errors += _text_errors(f"{where}.who", item["who"]) if "who" in item else [
            f"{where}.who: a waiting or now item needs a who clause"
        ]
    elif "who" in item:
        errors.append(f"{where}.who: only a waiting or now item has one")
    if "steps" in item:
        errors += _step_errors(f"{where}.steps", item["steps"])
    if errors:
        return errors
    if state not in ACTIVE and any(step["state"] in ACTIVE for step in item.get("steps", [])):
        return [f"{where}.state: must be waiting or now, because a step is"]
    return _length_errors(where, _item_line(item))


def validate(plan):
    """Return a list of error strings for `plan`; empty when it can be rendered."""
    if not isinstance(plan, dict):
        return ["plan: must be an object"]
    errors = _unknown_keys("plan", plan, PLAN_KEYS)
    for key, template in (("name", "# {} Roadmap"), ("asked", "Asked: {}")):
        errors += _text_errors(key, plan.get(key)) or _length_errors(key, template.format(plan[key]))
    items = plan.get("items")
    if not isinstance(items, list) or not items:
        return errors + ["items: must be a non-empty list"]
    if len(items) > MAX_ITEMS:
        return errors + [f"items: at most {MAX_ITEMS} items"]
    for number, item in enumerate(items):
        errors += _item_errors(number, item)
    return errors


def render(plan):
    """Return the roadmap text for a valid `plan`, with each item's steps sorted by state."""
    lines = [f"# {plan['name']} Roadmap", "", f"Asked: {plan['asked']}", "", LEGEND, ""]
    for item in plan["items"]:
        lines.append(_item_line(item))
        steps = sorted(item.get("steps", []), key=lambda step: STATES.index(step["state"]))
        lines += [_step_line(step) for step in steps]
    return "\n".join(lines) + "\n"


def main(stdin=None):
    """Read a plan from stdin and print its roadmap; return the exit code."""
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
    sys.stdout.write(render(plan))
    return 0


if __name__ == "__main__":
    sys.exit(main())
