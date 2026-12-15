"""Check a ticket body against the section table, or decide the needs-rewrite label for an issue.

Body mode:   check_issue_body.py --body-file F --config C
    Prints one "missing: <Section>" line per required section that is absent or blank, or
    "unknown type '<x>'; valid types: ..." when the Type is not configured. Exit 1 on any
    problem, 0 on a complete body.

Event mode:  check_issue_body.py --event-path E --config C
    Reads a GitHub `issues` event and prints one JSON object {"add": [...], "remove": [...]}
    naming the label to add or remove. The label is labels.needs_rewrite of the config. An issue
    whose author is not in project.owners gets two empty lists. The body is judged, not the
    action: a bad body without the label adds it, a good body with the label removes it, and an
    unknown type counts as a bad body. Exit 0 whatever the body, so a caller can apply the answer.

C is the project's <project>/.claude/keel.toml; the config comes from keel_config.load. Exit 2
means a usage or config error. Python 3 standard library only.
"""

import argparse
import json
import sys
from pathlib import Path

import keel_config
import ticket_sections


def project_dir(config_path):
    """Return the project directory of a <project>/.claude/keel.toml path."""
    path = Path(config_path)
    if path.name != "keel.toml" or path.parent.name != ".claude":
        raise keel_config.ConfigError(f"{config_path}: expected <project>/.claude/keel.toml")
    return path.parent.parent


def problems(body, config):
    """Return the printable problems of a ticket body; an empty list means it is complete."""
    try:
        missing = ticket_sections.missing_sections(body, config)
    except ticket_sections.UnknownTypeError as err:
        return [str(err)]
    return [f"missing: {name}" for name in missing]


def label_decision(issue, config):
    """Return {"add": [...], "remove": [...]} for the needs-rewrite label of an issue."""
    decision = {"add": [], "remove": []}
    owners = {owner.casefold() for owner in config["project"]["owners"]}
    if (issue.get("user") or {}).get("login", "").casefold() not in owners:
        return decision
    label = config["labels"]["needs_rewrite"]
    bad = bool(problems(issue.get("body") or "", config))
    has_label = label in {entry["name"] for entry in issue.get("labels", [])}
    if bad and not has_label:
        decision["add"].append(label)
    elif has_label and not bad:
        decision["remove"].append(label)
    return decision


def main(argv=None):
    """Run the check; return the process exit code."""
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    source = parser.add_mutually_exclusive_group(required=True)
    source.add_argument("--body-file", help="file holding the ticket body")
    source.add_argument("--event-path", help="file holding the GitHub issues event JSON")
    parser.add_argument("--config", required=True, help="path of the project's .claude/keel.toml")
    args = parser.parse_args(argv)
    try:
        config = keel_config.load(project_dir(args.config))
    except keel_config.ConfigError as err:
        print(f"config error: {err}", file=sys.stderr)
        return 2
    if args.event_path:
        event = json.loads(Path(args.event_path).read_text(encoding="utf-8"))
        print(json.dumps(label_decision(event["issue"], config)))
        return 0
    found = problems(Path(args.body_file).read_text(encoding="utf-8"), config)
    if found:
        print("\n".join(found))
    return 1 if found else 0


if __name__ == "__main__":
    sys.exit(main())
