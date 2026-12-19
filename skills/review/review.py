#!/usr/bin/env python3
"""Plan, check, and record one round of Keel review.

The review skill runs three commands, in order:

- plan: refuse what Keel does not review, count the owner's round markers,
  pick the round, its scope, and its seats, and write plan.json, diff.patch,
  and one prompt per reviewer.
- verify-prompt: check each reviewer's answer, number the claims, and write
  claims.json and the verifier's prompt.
- finish: check the verifier's verdicts, compute the result, and write
  round.md, the round comment.

Everything that decides a round lives here, so the lead never computes a
result and never reads the diff or the pull request body.

Exit 0 when done, 1 when an agent answer is invalid and that agent runs again,
2 when the round stops and the owner is told. Standard library only.
"""

import argparse
import json
import re
import subprocess
import sys
from collections import Counter
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parents[1] / "shared"))  # the shared modules live in shared/, beside skills/

import keel_config  # noqa: E402
import ticket_sections  # noqa: E402

REVIEWERS = ("correctness", "security", "tests")
RULES_SEAT = "rules_weakening"
MODELS = {"correctness": "sonnet", "security": "opus", "tests": "sonnet", RULES_SEAT: "sonnet", "verifier": "opus"}
MAX_ROUND = 4
MAX_DIFF_BYTES = 300_000
MAX_FILES = 150
MAX_COMMENT_CHARS = 60_000  # GitHub refuses a comment body over 65,536 characters
MAX_INPUT_BYTES = 2_000_000
HASH = re.compile(r"[0-9a-f]{40}")
MARKER = re.compile(  # base is the merge base of the base branch and head; markers written before it have none
    r"<!-- keel-review round=([1-4]) head=([0-9a-f]{40})(?: base=([0-9a-f]{40}))? result=(clean|not_clean|stopped) -->"
)
FIELD = re.compile(r"\{([a-z_]+)\}")
CLAIM = re.compile(
    r"### C\d+\n- Seat: [a-z_]+\n- Where: (?:`(?P<where>[^`\n]+:\d+)`|none)\n"
    r"- Claim: (?P<claim>[^\n]+)\n- Reproduce: (?P<reproduce>[^\n]+)"
)
CLAIM_ID = re.compile(r"R\d+-C\d+")
KIND = {"correctness": "Correctness", "security": "Security", "tests": "Test", RULES_SEAT: "Rule change"}
SEAT_OF = {kind: seat for seat, kind in KIND.items()}
DEFECTS_HEADING = "**New problems**"
NOTES_HEADING = "**Older problems** (in the code before this PR; they do not block)"
FIXED, STILL_OPEN = "\u2705 Fixed", "\u274c Still open"
PROOF_SUMMARY = "<details><summary>Proof for each problem</summary>"
ROW = re.compile(rf"\| (\d+) \| ({'|'.join(KIND.values())}) \| (.+?) \| (.*) \|")
PROOF_ROW = re.compile(rf"- \*\*(\d+)\*\* `({CLAIM_ID.pattern})`(?:, .*?)?\. Proof: (.*)")
EXPLANATION = (
    "<details><summary>How this review works</summary>\n\n"
    "Four reviewers each look for one kind of problem: correctness (the code does the wrong thing), "
    "security (a way to cause harm or get around a rule), tests (a test that would not catch a bug), "
    "and rule changes (an edit that weakens the project's rules; only when a rules file changes). "
    "A checker then reproduces each problem, and a problem counts only when it does. "
    f"A pull request gets at most {MAX_ROUND} rounds, and the review stops at the first round with no problems.\n\n"
    "</details>"
)


class ReviewError(Exception):
    """A problem that ends a command, with its exit code: 1 runs the agent again, 2 stops the round."""

    def __init__(self, code, message):
        super().__init__(message)
        self.code = code


def git(repo_dir, *args, check=True):
    """Run git in repo_dir without a shell and return the CompletedProcess, stdout as bytes.

    Pathspecs are literal, so a path name is never read as a glob. A failure
    raises ReviewError(2) when check is true.
    """
    done = subprocess.run(["git", "--literal-pathspecs", *args], cwd=repo_dir, capture_output=True, check=False)
    if check and done.returncode:
        raise ReviewError(2, f"git {' '.join(args[:2])}: {done.stderr.decode(errors='replace').strip()}")
    return done


def read_text(path, code):
    """Return the UTF-8 text of path, at most MAX_INPUT_BYTES; raise ReviewError(code) otherwise."""
    try:
        data = Path(path).read_bytes()
    except OSError as error:
        raise ReviewError(code, f"{path}: cannot read: {error.strerror}") from error
    if len(data) > MAX_INPUT_BYTES:
        raise ReviewError(code, f"{path}: larger than {MAX_INPUT_BYTES} bytes")
    return data.decode("utf-8", errors="replace")


def read_json(path, code):
    """Return the JSON object in path; raise ReviewError(code) when it is not one."""
    try:
        value = json.loads(read_text(path, code))
    except ValueError as error:
        raise ReviewError(code, f"{path}: not JSON: {error}") from error
    if not isinstance(value, dict):
        raise ReviewError(code, f"{path}: expected a JSON object")
    return value


def write_json(path, value):
    """Write value to path as indented JSON."""
    Path(path).write_text(json.dumps(value, indent=2) + "\n", encoding="utf-8")


def counted_markers(pr, owners):
    """Return (round, head, result, body, base) for each counted round comment, oldest first.

    A comment counts only when its author is an owner, compared without regard
    to case, and its first line is the marker, so a quoted or planted marker
    never counts. Time O(total comment length).
    """
    owners = {owner.casefold() for owner in owners}
    found = []
    for comment in (item for item in pr["comments"] if isinstance(item, dict)):
        login = ((comment.get("author") or {}).get("login") or "").casefold()
        body = comment.get("body") or ""
        marker = MARKER.fullmatch(body.split("\n", 1)[0].rstrip("\r"))
        if marker and login in owners:
            found.append((int(marker[1]), marker[2], marker[4], body, marker[3]))
    return found


def current_series(markers, head, merge_base):
    """Return the counted rounds of the current series, or None when head is already clean.

    A clean result counts for its head and merge base only, so a later push or
    a retarget starts a new series at round 1; a marker without a base never
    matches. Raise ReviewError(2) after a stopped result, or when the
    rounds of the series skip or repeat a number.
    """
    if markers and markers[-1][2] == "stopped":
        raise ReviewError(2, f"round {markers[-1][0]} stopped the review: Keel runs no further round, the owner decides")
    if markers and markers[-1][2] == "clean":
        return None if markers[-1][1] == head and markers[-1][4] == merge_base else []
    cleans = [index for index, marker in enumerate(markers) if marker[2] == "clean"]
    series = markers[cleans[-1] + 1:] if cleans else markers
    rounds = [marker[0] for marker in series]
    if rounds != list(range(1, len(rounds) + 1)):
        raise ReviewError(2, f"counted round markers {rounds} skip or repeat a round")
    return series


def ticket_of(body):
    """Return the one ticket of this repository the body references; else ReviewError(2)."""
    refs = ticket_sections.ticket_refs(body)
    if len(refs) != 1:
        raise ReviewError(2, f"the pull request body names {len(refs)} tickets; it must name exactly one")
    repository, number = refs[0]
    if repository is not None:
        raise ReviewError(2, f"#{number} names the repository '{repository}': Keel reviews a ticket of this repository")
    return number


def refuse(config, pr, login, base):
    """Raise ReviewError(2) for a malformed pr.json, a lead that is no owner, a fork, or a base that is no full hash."""
    shape = {"number": int, "body": str, "headRefOid": str, "isCrossRepository": bool, "comments": list}
    for key, kind in shape.items():
        if not isinstance(pr.get(key), kind):
            raise ReviewError(2, f"pr.json: {key}: expected {kind.__name__}")
    if not HASH.fullmatch(pr["headRefOid"]):
        raise ReviewError(2, "pr.json: headRefOid: expected a full commit hash")
    if login.casefold() not in {owner.casefold() for owner in config["project"]["owners"]}:
        raise ReviewError(2, f"{login} is not in project.owners, so its round comment would not count")
    if pr["isCrossRepository"]:
        raise ReviewError(2, "the pull request comes from a fork: the verifier runs its code here, so Keel does not review it")
    if not HASH.fullmatch(base):
        raise ReviewError(2, "--base: expected a full lowercase commit hash")


def merge_base_of(repo_dir, base, head):
    """Return the one merge base of base and head; raise ReviewError(2) for zero or several."""
    bases = git(repo_dir, "merge-base", "--all", base, head, check=False).stdout.split()
    if len(bases) != 1:
        raise ReviewError(2, f"base and head have {len(bases)} merge bases; Keel reviews a branch with exactly one")
    return bases[0].decode()


def diff_paths(repo_dir, base, head):
    """Return the paths base...head changes, read NUL-separated."""
    raw = git(repo_dir, "-c", "core.quotePath=false", "diff", "-z", "--no-renames", "--name-only", f"{base}...{head}")
    return [path for path in raw.stdout.decode("utf-8", "surrogateescape").split("\0") if path]


def changed_paths(repo_dir, base, head):
    """Return the paths base...head changes.

    Raise ReviewError(2) for no change, or more than MAX_FILES paths.
    """
    paths = diff_paths(repo_dir, base, head)
    if not paths:
        raise ReviewError(2, "the pull request changes nothing")
    if len(paths) > MAX_FILES:
        raise ReviewError(2, f"the pull request changes {len(paths)} files, over {MAX_FILES}: split it")
    return paths


def scope_of(repo_dir, number, since, head):
    """Return "whole" for rounds 1 and 2, else "since", or "whole" when since is no ancestor of head."""
    if number <= 2:
        return "whole"
    ancestor = git(repo_dir, "merge-base", "--is-ancestor", since, head, check=False).returncode == 0
    return "since" if ancestor else "whole"


def write_diff(repo_dir, plan, paths, out):
    """Write the diff of the round's scope to out/diff.patch; never truncate.

    Scope "since" diffs since..head only on the paths of base...head and
    base...since, so default-branch commits merged in are left out and a fix
    that removes a file, or reverts it to base, stays in. Raise ReviewError(2) when
    the diff is empty or over MAX_DIFF_BYTES. Space O(diff size).
    """
    if plan["scope"] == "whole":
        args = [f"{plan['base']}...{plan['head']}"]
    else:
        listed = sorted({*paths, *diff_paths(repo_dir, plan["base"], plan["since"])})
        args = [plan["since"], plan["head"], "--", *listed]
    data = git(repo_dir, "diff", "--no-color", "--no-ext-diff", *args).stdout
    if not data:
        raise ReviewError(2, "the diff of this round's scope is empty: nothing to review")
    if len(data) > MAX_DIFF_BYTES:
        raise ReviewError(2, f"the diff is {len(data)} bytes, over {MAX_DIFF_BYTES}: split the pull request")
    (Path(out) / "diff.patch").write_bytes(data)


def fill(template, values):
    """Return template with every {field} replaced in one pass, so a value is never filled again.

    Raise ReviewError(2) naming each field that has no value.
    """
    missing = sorted(set(FIELD.findall(template)) - values.keys())
    if missing:
        raise ReviewError(2, f"prompt fields without a value: {', '.join(missing)}")
    return FIELD.sub(lambda found: str(values[found[1]]), template)


def prompt_text(name):
    """Return the text of the prompt file skills/review/<name>.md, with _ in name read as -."""
    return (HERE / f"{name.replace('_', '-')}.md").read_text(encoding="utf-8")


def prompt_values(plan, out):
    """Return the fields every prompt shares, from the plan."""
    return {
        "n": plan["n"], "repo": plan["repo"], "dir": Path(out) / "head", "head": plan["head"],
        "base": plan["base"], "diff_file": Path(out) / "diff.patch", "ticket": plan["ticket"],
        "scope": plan["scope"], "since": plan["since"] or "none: round 1", "round": plan["round"],
    }


def plan_round(config, pr, login, base, repo, out, repo_dir):
    """Plan one round, write its files to out, and return the plan.

    Return {"done": "clean", "head": ...} when head is already clean. Raise
    ReviewError(2) for anything Keel does not review.
    """
    refuse(config, pr, login, base)
    head, owners = pr["headRefOid"], config["project"]["owners"]
    ticket = ticket_of(pr["body"])
    markers = counted_markers(pr, owners)
    merge_base = merge_base_of(repo_dir, base, head)
    series = current_series(markers, head, merge_base)
    if series is None:
        return {"done": "clean", "head": head}
    number = len(series) + 1
    if number > MAX_ROUND:
        raise ReviewError(2, f"round {MAX_ROUND} was the last: Keel runs no further round, the owner decides")
    since = series[-1][1] if series else None
    if since == head:
        raise ReviewError(2, f"no new commits since round {number - 1}: nothing to review")
    paths = changed_paths(repo_dir, base, head)
    seats = list(REVIEWERS) + ([RULES_SEAT] if keel_config.rules_paths(repo_dir, base, head, config) else [])
    plan = {
        "round": number, "scope": scope_of(repo_dir, number, since, head), "since": since, "head": head,
        "base": base, "merge_base": merge_base, "n": pr["number"], "repo": repo, "ticket": ticket, "owners": owners,
        "seats": [{"seat": seat, "model": MODELS[seat]} for seat in [*seats, "verifier"]],
        "prior_defects": parse_defects(series[-1][3]) if series else [], "markers": len(markers),
    }
    write_diff(repo_dir, plan, paths, out)
    values = prompt_values(plan, out)
    shared = prompt_text("shared-rules")
    for seat in seats:
        text = fill(prompt_text(seat) + "\n" + shared, {**values, "seat": seat})
        (Path(out) / f"prompt-{seat}.md").write_text(text, encoding="utf-8")
    write_json(Path(out) / "plan.json", plan)
    return plan


def parse_answer(seat, text):
    """Return the claims of one reviewer's answer; raise ReviewError(1) naming the seat when malformed.

    A valid answer is exactly "No claims." or one or more claim blocks. The
    seat comes from the answer's file, never from its Seat line.
    """
    text = text.strip()
    if text == "No claims.":
        return []
    blocks = re.split(r"\n\s*(?=### C)", text)
    found = [CLAIM.fullmatch(block.strip()) for block in blocks]
    if not text or not all(found):
        raise ReviewError(1, f"answer-{seat}.md: malformed answer: run the {seat} seat again")
    return [{"seat": seat, "where": claim["where"], "claim": claim["claim"], "reproduce": claim["reproduce"]} for claim in found]


def verify_prompt(out, repo_dir):
    """Number every reviewer claim, write claims.json and prompt-verifier.md, and return the claim count."""
    plan = read_json(Path(out) / "plan.json", 2)
    claims = []
    for seat in (entry["seat"] for entry in plan["seats"] if entry["seat"] != "verifier"):
        for claim in parse_answer(seat, read_text(Path(out) / f"answer-{seat}.md", 1)):
            claims.append({"id": f"R{plan['round']}-C{len(claims) + 1}", **claim})
    commits = []
    if plan["since"]:  # a since commit lost to a force-push lists no commits
        listed = git(repo_dir, "rev-list", "--reverse", f"{plan['since']}..{plan['head']}", check=False)
        commits = listed.stdout.decode().split() if listed.returncode == 0 else []
    write_json(Path(out) / "claims.json", {"round": plan["round"], "claims": claims,
                                           "prior_defects": plan["prior_defects"], "commits": commits})
    values = {**prompt_values(plan, out), "claims_file": Path(out) / "claims.json"}
    (Path(out) / "prompt-verifier.md").write_text(fill(prompt_text("verifier"), values), encoding="utf-8")
    return len(claims)


def text_ok(value):
    """Tell whether value is a string with some text."""
    return isinstance(value, str) and bool(value.strip())


def verdict_problem(item, claim):
    """Return why one verdict is invalid, or None when it is valid."""
    if item.get("verdict") == "not_proven":
        return None if text_ok(item.get("reason")) else "not_proven needs a reason"
    if item.get("verdict") != "proven":
        return "verdict must be proven or not_proven"
    proof = item.get("proof")
    kind = proof.get("kind") if isinstance(proof, dict) else None
    if not (kind == "command" and text_ok(proof.get("command"))
            or kind == "quote" and text_ok(proof.get("source")) and text_ok(proof.get("text"))):
        return "proven needs proof: a command, or a quote with source and text"
    if not isinstance(item.get("owned"), bool) or not text_ok(item.get("text")):
        return "proven needs owned and text"
    line = item.get("line")
    has_place = text_ok(item.get("file")) and isinstance(line, int) and not isinstance(line, bool) and line > 0
    if not has_place and (claim.get("where") or "file" in item or "line" in item):
        return "proven needs file and line"
    return None


def check_verdicts(verdicts, expected):
    """Return the verdicts when every expected id has exactly one valid verdict; else ReviewError(1)."""
    items = verdicts.get("claims")
    if not isinstance(items, list) or not all(isinstance(item, dict) for item in items):
        raise ReviewError(1, "verdicts.json: claims: expected a list of objects")
    counts = Counter(item.get("id") if isinstance(item.get("id"), str) else "" for item in items)
    wrong = sorted(set(expected) ^ set(counts)) + sorted(id_ for id_, count in counts.items() if count > 1)
    if wrong:
        named = [id_ for id_ in wrong if CLAIM_ID.fullmatch(id_)]
        unnamed = f"{len(wrong) - len(named)} malformed" if len(named) < len(wrong) else ""
        listed = " and ".join(part for part in (", ".join(named), unnamed) if part)
        raise ReviewError(1, f"verdicts.json: ids missing, extra, or repeated: {listed}")
    for item in items:
        problem = verdict_problem(item, expected[item["id"]])
        if problem:
            raise ReviewError(1, f"verdicts.json: {item['id']}: {problem}")
    return items


def finish(out):
    """Check the verdicts and the pull request now, write round.md, and return the result."""
    plan = read_json(Path(out) / "plan.json", 2)
    claims = read_json(Path(out) / "claims.json", 2)
    now = read_json(Path(out) / "pr-now.json", 2)
    if now.get("headRefOid") != plan["head"]:
        raise ReviewError(2, "the head moved since plan: post nothing and start the round again")
    if not isinstance(now.get("comments"), list) or len(counted_markers(now, plan["owners"])) != plan["markers"]:
        raise ReviewError(2, "a round comment appeared since plan: post nothing")
    expected = {claim["id"]: claim for claim in claims["claims"] + plan["prior_defects"]}
    items = check_verdicts(read_json(Path(out) / "verdicts.json", 1), expected)
    proven = [item for item in items if item["verdict"] == "proven"]
    defects = [item for item in proven if item["owned"]]
    notes = [item for item in proven if not item["owned"]]
    result = "clean" if not defects else "stopped" if plan["round"] == MAX_ROUND else "not_clean"
    body = render(plan, result, defects, notes, expected)
    if len(body) > MAX_COMMENT_CHARS:
        raise ReviewError(2, f"the round comment is {len(body)} characters, over {MAX_COMMENT_CHARS}")
    (Path(out) / "round.md").write_text(body, encoding="utf-8")
    return result


def one_line(value):
    """Return value with every line break, and the space around it, as one space."""
    return re.sub(r"\s*[\r\n]+\s*", " ", str(value)).strip()


def inline(value):
    """Return free text as one line of Markdown that renders as plain text and mentions no one.

    Markdown punctuation is escaped, and every @ gets a zero-width space after it.
    """
    return re.sub(r"([\\`*_\[\]<>|])", r"\\\1", one_line(value)).replace("@", "@\u200b")


def code(value):
    """Return value as one Markdown code span, whatever backticks it holds."""
    value = one_line(value)
    fence = "`" * (max((len(run) for run in re.findall(r"`+", value)), default=0) + 1)
    pad = " " if value.startswith("`") or value.endswith("`") else ""
    return f"{fence}{pad}{value}{pad}{fence}"


def sentence(value):
    """Return value ending in one full stop."""
    value = value.strip()
    return value if value.endswith((".", "!", "?")) else value + "."


def cell(value):
    """Return value as one line of a Markdown table cell: no line break, and no bare pipe."""
    return one_line(value).replace("|", "\\|")


def where_of(item):
    """Return the Where cell of a proven defect: its file and line as a code span, or none."""
    return cell(code(f"{item['file']}:{item['line']}")) if "file" in item else "none"


def table(rows):
    """Return the Markdown table of (number, kind, where, text) rows."""
    return ["| # | Kind | Where | Problem |", "| --- | --- | --- | --- |",
            *(f"| {number} | {kind} | {where} | {text} |" for number, kind, where, text in rows)]


def proof_line(number, item):
    """Return the list line that gives the id, the place, and the proof of one problem."""
    proof = item["proof"]
    if proof["kind"] == "command":
        shown = f"{code(proof['command'])} fails at head."
    else:
        shown = f"{code(proof['source'])} reads {code(proof['text'])}."
    place = f", {code(item['file'] + ':' + str(item['line']))}" if "file" in item else ""
    return f"- **{number}** `{item['id']}`{place}. Proof: {shown}"


def last_round_table(plan, still_open):
    """Return the table of the round before's problems, each fixed or still open, then a blank line."""
    rows = [f"| {prior['number']} | {prior['text']} | {STILL_OPEN if prior['id'] in still_open else FIXED} |"
            for prior in plan["prior_defects"]]
    return [f"**Round {plan['round'] - 1}'s problems**", "", "| # | Problem | Status |", "| --- | --- | --- |",
            *rows, ""]


def render(plan, result, defects, notes, expected):
    """Return the round comment: the marker line, then tables a reader with no context can follow.

    A problem of the round before is still open when the verifier proved it again, so it is among the
    defects or the notes; otherwise it is fixed. expected maps each id to its claim or prior defect.
    """
    count = f"{len(defects)} problem{'' if len(defects) == 1 else 's'}"
    summary = {"clean": "clean", "not_clean": f"not clean, {count}",
               "stopped": f"not clean, {count}, the owner decides"}[result]
    shown = defects + notes
    rows = [(number, KIND[expected[item["id"]]["seat"]], where_of(item), inline(sentence(item["text"])))
            for number, item in enumerate(shown, 1)]
    proofs = ["", PROOF_SUMMARY, "", *(proof_line(number, item) for number, item in enumerate(shown, 1)),
              "", "</details>"]
    return "\n".join([
        f"<!-- keel-review round={plan['round']} head={plan['head']} base={plan['merge_base']} result={result} -->",
        f"**Keel review of #{plan['n']}, round {plan['round']} of {MAX_ROUND}: {summary}**",
        "",
        *(last_round_table(plan, {item["id"] for item in shown}) if plan["prior_defects"] else []),
        DEFECTS_HEADING,
        "",
        *(table(rows[:len(defects)]) if defects else ["None."]),
        "",
        NOTES_HEADING,
        "",
        *(table(rows[len(defects):]) if notes else ["None."]),
        *(proofs if shown else []),
        "",
        EXPLANATION,
    ]) + "\n"


def unwrap(code_span):
    """Return the text of one code span as rendered by code(), unescaping the pipes of a table cell."""
    return re.fullmatch(r"(`+) ?(.*?) ?\1", code_span.replace("\\|", "|"))[2]


def parse_defects(body):
    """Return {"number", "id", "seat", "where", "text", "proof"} for each row under New problems in a round comment.

    "where" is "file:line", or None; "text" and "proof" are kept as rendered, as data for the verifier, so they
    need no unescaping. The id and the proof come from the Proof for each problem list, matched by number.
    Nothing outside the New problems table is read as a defect, so the table of the round before is never one.
    """
    lines = [line.rstrip("\r") for line in body.split("\n")]
    if DEFECTS_HEADING not in lines:
        return []
    rows = []
    for line in lines[lines.index(DEFECTS_HEADING) + 1:]:
        row = ROW.fullmatch(line)
        if row:
            rows.append(row)
        elif not line.startswith("|") and line.strip() not in ("", "None."):
            break
    proofs = {}
    if PROOF_SUMMARY in lines:
        for line in lines[lines.index(PROOF_SUMMARY) + 1:]:
            proof = PROOF_ROW.fullmatch(line)
            if proof:
                proofs[proof[1]] = proof
    found = []
    for row in rows:
        proof = proofs.get(row[1])
        if proof:
            where = None if row[3] == "none" else unwrap(row[3])
            found.append({"number": int(row[1]), "id": proof[2], "seat": SEAT_OF[row[2]], "where": where,
                          "text": row[4], "proof": proof[3]})
    return found


def main(argv=None):
    """Run one command; return the process exit code."""
    parser = argparse.ArgumentParser(prog="review.py", description="Plan, check, and record one round of Keel review.")
    commands = parser.add_subparsers(dest="command", required=True)
    plan = commands.add_parser("plan", help="plan the round and write its prompts")
    for flag, text in (("--config", "the default branch's keel.toml"), ("--pr", "gh pr view --json output"),
                       ("--login", "the lead's GitHub login"), ("--base", "full hash of origin/<baseRefName>"),
                       ("--repo", "owner/name of the repository"), ("--out", "the round's folder")):
        plan.add_argument(flag, required=True, help=text)
    for name, text in (("verify-prompt", "check the answers and write the verifier's prompt"),
                       ("finish", "check the verdicts and write round.md")):
        commands.add_parser(name, help=text).add_argument("--out", required=True, help="the round's folder")
    args = parser.parse_args(argv)
    try:
        if args.command == "plan":
            config = keel_config.load_file(args.config)
            planned = plan_round(config, read_json(args.pr, 2), args.login, args.base, args.repo, args.out, Path.cwd())
            shown = {key: planned[key] for key in ("done", "round", "scope", "head", "seats") if key in planned}
        elif args.command == "verify-prompt":
            shown = {"claims": verify_prompt(args.out, Path.cwd())}
        else:
            shown = {"result": finish(args.out)}
    except (keel_config.ConfigError, keel_config.ChangeError, ReviewError) as error:
        print(error, file=sys.stderr)
        return getattr(error, "code", 2)
    print(json.dumps(shown, indent=2))
    return 0


if __name__ == "__main__":
    sys.exit(main())
