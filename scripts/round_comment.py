#!/usr/bin/env python3
"""Validate, finish, and render the record of one Keel review round (SPEC section 6.1).

The record is JSON. `finish` checks a draft record and fills in its result,
`validate` checks a finished record, and `render` prints the round comment as
Markdown, whose first line is the round marker that review_panel.py counts.

Usage:
  round_comment.py validate RECORD
  round_comment.py finish DRAFT --out RECORD
  round_comment.py render RECORD

Exit 0 on success. Exit 1 with one line on stderr, naming the field, when a
record breaks the format or cannot be read. Standard library only.
"""

import argparse
import json
import re
import sys
from pathlib import Path

from review_panel import MARKER_LINE, SPLIT_RESULT

CLASSES = ("docs", "code", "test-first", "rules")
HASH = re.compile(r"[0-9a-f]{40}")
CLAIM_ID = re.compile(r"[A-Za-z0-9-]+")
RESULTS = {
    "clean": "Clean.",
    "not_clean": "Not clean.",
    "split_or_redesign": SPLIT_RESULT,
    "waiting_on_owner": "Waiting on an owner choice.",
}


class RecordError(Exception):
    """A round record that breaks the format; the message names the field."""


def name(where, key):
    """Return the dotted name of key inside where."""
    return f"{where}.{key}" if where else key


def listing(values):
    """Return values quoted and joined as 'a' or 'b', or 'a', 'b', or 'c'."""
    quoted = [repr(value) for value in values]
    if len(quoted) == 2:
        return " or ".join(quoted)
    return ", ".join(quoted[:-1]) + ", or " + quoted[-1]


def is_count(value):
    """Return True for an int that is not a bool."""
    return isinstance(value, int) and not isinstance(value, bool)


def need_text(obj, key, where):
    """Return obj[key] when it is a non-blank string."""
    value = obj.get(key)
    if not isinstance(value, str) or not value.strip():
        raise RecordError(f"{name(where, key)}: required")
    return value


def need_choice(obj, key, where, allowed):
    """Return obj[key] when it is one of allowed."""
    value = obj.get(key)
    if not isinstance(value, str) or value not in allowed:
        raise RecordError(f"{name(where, key)}: expected {listing(allowed)}, got {value!r}")
    return value


def need_hash(obj, key, where):
    """Return obj[key] when it is a full 40-character commit hash."""
    value = obj.get(key)
    if not isinstance(value, str) or not HASH.fullmatch(value):
        raise RecordError(f"{name(where, key)}: expected 40 lowercase hex characters, got {value!r}")
    return value


def need_positive(obj, key, where, noun):
    """Return obj[key] when it is a whole number of at least 1."""
    value = obj.get(key)
    if not is_count(value) or value < 1:
        raise RecordError(f"{name(where, key)}: expected a {noun}, got {value!r}")
    return value


def need_objects(record, key, required):
    """Return record[key] when it is a list of objects, non-empty when required."""
    value = record.get(key)
    if not isinstance(value, list) or (required and not value):
        raise RecordError(f"{key}: required")
    for index, item in enumerate(value):
        if not isinstance(item, dict):
            raise RecordError(f"{key}[{index}]: expected an object")
    return value


def need_quote(obj, where):
    """Check a quoted line: its source and its text."""
    need_text(obj, "source", where)
    need_text(obj, "text", where)


def need_evidence(obj, where):
    """Check obj['evidence']: a command, or a quoted line."""
    evidence = obj.get("evidence")
    where = name(where, "evidence")
    if not isinstance(evidence, dict):
        raise RecordError(f"{where}: required")
    if need_choice(evidence, "kind", where, ("command", "quote")) == "command":
        need_text(evidence, "command", where)
    else:
        need_quote(evidence, where)


def check_claims(claims):
    """Check every claim and return the set of claim ids."""
    ids = set()
    for index, claim in enumerate(claims):
        where = f"claims[{index}]"
        claim_id = need_text(claim, "id", where)
        if not CLAIM_ID.fullmatch(claim_id):
            raise RecordError(f"{where}.id: expected letters, digits, and hyphens only, got {claim_id!r}")
        if claim_id in ids:
            raise RecordError(f"{where}.id: {claim_id!r} is used twice")
        ids.add(claim_id)
        need_text(claim, "seat", where)
        need_text(claim, "text", where)
        grade = need_choice(claim, "grade", where, ("defect", "suggestion", "open"))
        if not isinstance(claim.get("owned_by_pr"), bool):
            raise RecordError(f"{where}.owned_by_pr: expected true or false, got {claim.get('owned_by_pr')!r}")
        for key in ("file", "ticket", "owner_choice"):
            if key in claim:
                need_text(claim, key, where)
        if "line" in claim:
            need_positive(claim, "line", where, "line number")
        if grade == "open":
            need_text(claim, "open_reason", where)
            if "verdict" in claim:
                raise RecordError(f"{where}.verdict: an open claim has no verdict")
            continue
        verdict = claim.get("verdict")
        if not isinstance(verdict, dict):
            raise RecordError(f"{where}.verdict: required")
        need_choice(verdict, "outcome", f"{where}.verdict", ("confirmed", "refuted"))
        need_evidence(verdict, f"{where}.verdict")
    return ids


def check_fix(fix, where):
    """Check one fix: its commit, and its fail-before-pass command or its exemption."""
    need_hash(fix, "commit", where)
    need_text(fix, "claim", where)
    if "fail_before_pass_command" in fix:
        need_text(fix, "fail_before_pass_command", where)
        need_choice(fix, "result", where, ("pass", "fail"))
    elif "exempt" in fix:
        exempt = fix["exempt"]
        where = f"{where}.exempt"
        if not isinstance(exempt, dict):
            raise RecordError(f"{where}: required")
        if need_choice(exempt, "kind", where, ("flaky", "text")) == "flaky":
            need_text(exempt, "command", where)
        else:
            if not isinstance(exempt.get("quote"), dict):
                raise RecordError(f"{where}.quote: required")
            need_quote(exempt["quote"], f"{where}.quote")
    else:
        raise RecordError(f"{where}: needs fail_before_pass_command or exempt")


def check_trial(trial):
    """Check the trial a round names: the commit the owner tried and the commits after it."""
    if not isinstance(trial, dict):
        raise RecordError("trial: expected an object")
    need_hash(trial, "commit", "trial")
    later = trial.get("later_commits")
    if not isinstance(later, list):
        raise RecordError("trial.later_commits: expected a list")
    for index, commit in enumerate(later):
        if not isinstance(commit, str) or not HASH.fullmatch(commit):
            raise RecordError(f"trial.later_commits[{index}]: expected 40 lowercase hex characters, got {commit!r}")


def check(record):
    """Check every field of a record except its result."""
    if not isinstance(record, dict):
        raise RecordError("record: expected an object")
    need_positive(record, "round", "", "round number")
    need_positive(record, "round_cap", "", "round number")
    need_hash(record, "head", "")
    classes = record.get("classes")
    if not isinstance(classes, list) or not classes:
        raise RecordError("classes: required")
    for found in classes:
        if found not in CLASSES:
            raise RecordError(f"classes: unknown class {found!r}")
    need_choice(record, "panel", "", ("interim", "candidate"))
    for index, agent in enumerate(need_objects(record, "agents", required=True)):
        where = f"agents[{index}]"
        need_text(agent, "seat", where)
        need_text(agent, "model_id", where)
        if "tokens" not in agent:
            raise RecordError(f"{where}.tokens: required")
        if not is_count(agent["tokens"]) or agent["tokens"] < 0:
            raise RecordError(f"{where}.tokens: expected a whole number, got {agent['tokens']!r}")
    claims = need_objects(record, "claims", required=False)
    ids = check_claims(claims)
    refuted = set()
    for index, refutation in enumerate(need_objects(record, "refutations", required=False)):
        where = f"refutations[{index}]"
        claim_id = need_text(refutation, "claim", where)
        if claim_id not in ids:
            raise RecordError(f"{where}.claim: no claim {claim_id!r}")
        need_text(refutation, "run", where)
        need_text(refutation, "step_reaching_state", where)
        refuted.add(claim_id)
    for index, claim in enumerate(claims):
        verdict = claim.get("verdict")
        if (
            verdict
            and verdict["outcome"] == "refuted"
            and verdict["evidence"]["kind"] == "command"
            and claim["id"] not in refuted
        ):
            raise RecordError(f"claims[{index}].verdict: a refutation by a run needs an entry in refutations")
    for index, contest in enumerate(need_objects(record, "contests", required=False)):
        where = f"contests[{index}]"
        claim_id = need_text(contest, "claim", where)
        if claim_id not in ids:
            raise RecordError(f"{where}.claim: no claim {claim_id!r}")
        need_evidence(contest, where)
        outcome = need_choice(contest, "outcome", where, ("upheld", "rejected"))
        verdict = next(claim for claim in claims if claim["id"] == claim_id).get("verdict")
        if outcome == "upheld" and verdict and verdict["outcome"] == "confirmed":
            raise RecordError(f"{where}.outcome: an upheld contest leaves claim {claim_id!r} confirmed")
    for index, fix in enumerate(need_objects(record, "fixes", required=False)):
        check_fix(fix, f"fixes[{index}]")
    if "trial" in record:
        check_trial(record["trial"])
    if "not_run" in record:
        for index, skipped in enumerate(need_objects(record, "not_run", required=False)):
            for key in ("seat", "step", "reason"):
                need_text(skipped, key, f"not_run[{index}]")


def compute_result(record):
    """Return the round result a checked record gives (SPEC 6.1, Rounds).

    Each round re-lists every owned defect still open, so the claims of this
    round and its fixes decide the result. A fix whose fail-before-pass run
    did not pass leaves its defect unproven, so it counts as an open defect.
    """
    claims = record["claims"]

    def confirmed_defect(claim):
        return claim["grade"] == "defect" and claim["verdict"]["outcome"] == "confirmed"

    owned_open = [
        claim for claim in claims if confirmed_defect(claim) and claim["owned_by_pr"] and not claim.get("owner_choice")
    ]
    owned_open += [fix for fix in record["fixes"] if fix.get("result") == "fail"]
    if owned_open and record["round"] >= record["round_cap"]:
        return "split_or_redesign"
    if any(claim.get("owner_choice") for claim in claims):
        return "waiting_on_owner"
    if owned_open or any(claim["grade"] == "open" for claim in claims):
        return "not_clean"
    if any(confirmed_defect(claim) and not claim["owned_by_pr"] and not claim.get("ticket") for claim in claims):
        return "not_clean"
    return "clean"


def validate(record):
    """Check a finished record, including that its result is the one its claims give."""
    check(record)
    expected = compute_result(record)
    if record.get("result") != expected:
        raise RecordError(f"result: expected {expected!r}, got {record.get('result')!r}")


def finish(record):
    """Check a draft record and return it with its result filled in."""
    check(record)
    return {**record, "result": compute_result(record)}


def one_line(value):
    """Return value with every line break, and the space around it, as one space."""
    return re.sub(r"\s*[\r\n]+\s*", " ", str(value))


def inline(value):
    """Return free text as one line of Markdown that cannot open a heading, list, or table row."""
    return one_line(value).replace("|", "\\|")


def code(value):
    """Return value as one Markdown code span, whatever backticks it holds."""
    value = one_line(value)
    longest = max((len(run) for run in re.findall(r"`+", value)), default=0)
    fence = "`" * (longest + 1)
    pad = " " if value.startswith("`") or value.endswith("`") else ""
    return f"{fence}{pad}{value}{pad}{fence}"


def cell(value):
    """Return value safe for a Markdown table cell."""
    return inline(value)


def sentence(value):
    """Return value ending in one full stop."""
    value = value.strip()
    return value if value.endswith((".", "!", "?")) else value + "."


def cited(evidence):
    """Return the command or quoted line behind a verdict, as Markdown."""
    if evidence["kind"] == "command":
        return code(evidence["command"])
    return f"the line {inline(evidence['source'])}: {code(evidence['text'])}"


def claim_lines(claim):
    """Return the Markdown lines of one claim."""
    where = claim.get("file")
    if where and "line" in claim:
        where = f"{where}:{claim['line']}"
    location = f" {code(where)}" if where else ""
    lines = [f"- **{inline(claim['id'])}** ({inline(claim['seat'])}){location}: {inline(claim['text'])}"]
    if claim["grade"] == "defect":
        if claim["owned_by_pr"]:
            lines.append("  - Grade: defect, owned by this pull request.")
        else:
            ticket = f"ticket {inline(claim['ticket'])}" if claim.get("ticket") else "no ticket yet"
            lines.append(f"  - Grade: defect, predates this pull request, {ticket}.")
    elif claim["grade"] == "suggestion":
        lines.append("  - Grade: suggestion.")
    else:
        lines.append(f"  - Grade: open, not reproduced or refuted: {sentence(inline(claim['open_reason']))}")
    if "verdict" in claim:
        verdict = claim["verdict"]
        lines.append(f"  - Verdict: {verdict['outcome']} by {cited(verdict['evidence'])}.")
    if claim.get("owner_choice"):
        lines.append(f"  - Waiting on the owner: {sentence(inline(claim['owner_choice']))}")
    return lines


def fix_line(fix):
    """Return the Markdown line of one fix."""
    start = f"- {code(fix['commit'])} fixes {inline(fix['claim'])}: "
    if "fail_before_pass_command" in fix:
        return start + f"fail before pass {code(fix['fail_before_pass_command'])}: {fix['result']}."
    exempt = fix["exempt"]
    if exempt["kind"] == "flaky":
        return start + f"exempt as flaky, loaded rerun {code(exempt['command'])}."
    return start + f"exempt as text, {cited({'kind': 'quote', **exempt['quote']})}."


def render(record):
    """Return the round comment of a valid record as Markdown."""
    validate(record)
    lines = [
        MARKER_LINE.format(round=record["round"], head=record["head"]),
        f"## Keel review round {record['round']} of {record['round_cap']}",
        "",
        f"Head: {code(record['head'])}. Classes: {', '.join(record['classes'])}. Panel: {record['panel']}.",
        "",
    ]

    def section(title, body):
        lines.extend([f"### {title}", "", *(body or ["None."]), ""])

    agents = record["agents"]
    section(
        "Agents",
        ["| Seat | Model ID | Tokens |", "|---|---|---|"]
        + [f"| {cell(agent['seat'])} | {cell(agent['model_id'])} | {agent['tokens']} |" for agent in agents]
        + [f"| Total | | {sum(agent['tokens'] for agent in agents)} |"],
    )
    section("Claims", [line for claim in record["claims"] for line in claim_lines(claim)])
    section(
        "Refutations",
        [
            f"- {inline(item['claim'])}: {code(item['run'])} reaches the claimed state: "
            f"{sentence(inline(item['step_reaching_state']))}"
            for item in record["refutations"]
        ],
    )
    section(
        "Contests",
        [f"- {inline(item['claim'])}: {item['outcome']}, on {cited(item['evidence'])}." for item in record["contests"]],
    )
    section("Fixes", [fix_line(fix) for fix in record["fixes"]])
    if "trial" in record:
        trial = record["trial"]
        later = trial["later_commits"]
        section(
            "Trial",
            [
                f"The owner tried {code(trial['commit'])}. "
                + (
                    f"Commits after it, which the trial did not cover: {', '.join(code(commit) for commit in later)}."
                    if later
                    else "No commit came after it."
                )
            ],
        )
    if record.get("not_run"):
        section(
            "Not run",
            [
                f"- {inline(item['seat'])}: {inline(item['step'])} not run: {sentence(inline(item['reason']))}"
                for item in record["not_run"]
            ],
        )
    lines.extend(["### Result", "", f"**{RESULTS[record['result']]}**"])
    return "\n".join(lines) + "\n"


def read_record(path):
    """Return the JSON record at path."""
    try:
        return json.loads(Path(path).read_text(encoding="utf-8"))
    except OSError as error:
        raise RecordError(f"{path}: {error.strerror}") from error
    except json.JSONDecodeError as error:
        raise RecordError(f"{path}: {error}") from error


def main(argv):
    """Run one subcommand and return its exit code."""
    parser = argparse.ArgumentParser(description=__doc__.split("\n", 1)[0])
    commands = parser.add_subparsers(dest="command", required=True)
    commands.add_parser("validate", help="check a finished record").add_argument("record")
    finishing = commands.add_parser("finish", help="check a draft, fill its result, and write it")
    finishing.add_argument("draft")
    finishing.add_argument("--out", required=True)
    commands.add_parser("render", help="print the round comment").add_argument("record")
    args = parser.parse_args(argv)
    try:
        if args.command == "validate":
            validate(read_record(args.record))
        elif args.command == "finish":
            record = finish(read_record(args.draft))
            out = Path(args.out)
            out.parent.mkdir(parents=True, exist_ok=True)
            out.write_text(json.dumps(record, indent=2) + "\n", encoding="utf-8")
        else:
            sys.stdout.write(render(read_record(args.record)))
    except RecordError as error:
        print(error, file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
