#!/usr/bin/env python3
"""Replay frozen Keel review designs on a project's known defects (SPEC section 6.4).

Each design runs several times on the pre-fix head of every known defect and of every
clean control, sealed in a throwaway git worktree. The tool reads the round record each
run writes and reports catches per defect, noise per control, and tokens per pull request.
It reports facts and gives no adoption verdict. It never touches the network or GitHub.
"""

import argparse
import contextlib
import hashlib
import json
import os
import re
import statistics
import subprocess
import sys
import tempfile
from dataclasses import asdict, dataclass
from pathlib import Path

import round_comment

HEX40 = re.compile(r"[0-9a-fA-F]{40}")
NAME = re.compile(r"[A-Za-z0-9][A-Za-z0-9._-]*")


# A review session must not call the advisor tool (it sends the whole history to a stronger
# model, uncached) or load auto memory. Documented Claude Code variables, checked by a real run.
SESSION_ISOLATION = {"CLAUDE_CODE_DISABLE_ADVISOR_TOOL": "1", "CLAUDE_CODE_DISABLE_AUTO_MEMORY": "1"}


class ReplayError(Exception):
    """A problem with the inputs; the tool prints the message and exits 2."""


@dataclass(frozen=True)
class Location:
    """One file of a defect and the line ranges inside it; no ranges means the whole file."""

    file: str
    line_ranges: tuple = ()

    def covers(self, file, line):
        """Return whether a claim at file:line falls inside this location."""
        if file != self.file:
            return False
        if not self.line_ranges:
            return True
        return line is not None and any(start <= line <= end for start, end in self.line_ranges)


@dataclass(frozen=True)
class Entry:
    """A defect or a clean control of the corpus."""

    id: str
    kind: str
    pr: int
    base: str
    head: str
    ticket: Path
    locations: tuple = ()
    match_regex: str | None = None


@dataclass(frozen=True)
class Corpus:
    """The known defects and the clean controls."""

    defects: tuple
    controls: tuple

    @property
    def entries(self):
        """Return every entry, defects first."""
        return self.defects + self.controls


@dataclass(frozen=True)
class Design:
    """A frozen review design: the command that runs it and the prompt files it is frozen on."""

    name: str
    command: tuple
    frozen_files: tuple
    frozen_sha256: str
    directory: Path


@dataclass(frozen=True)
class RunResult:
    """The outcome of one run: `ok` with its record, or `failed` with a reason."""

    design: str
    entry_id: str
    run: int
    status: str
    reason: str | None
    record: dict | None


def load_corpus(path):
    """Read and validate a corpus file; paths in it are relative to the file's directory."""
    path = Path(path)
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as error:
        raise ReplayError(f"corpus: cannot read {path}: {error}") from error
    if not isinstance(data, dict):
        raise ReplayError("corpus: the file must hold a JSON object")
    seen = set()
    groups = {}
    for key, kind in (("defects", "defect"), ("controls", "control")):
        if not isinstance(data.get(key), list):
            raise ReplayError(f"corpus: {key} must be a list")
        groups[key] = tuple(
            _parse_entry(raw, kind, index, path.parent, seen) for index, raw in enumerate(data[key])
        )
    return Corpus(groups["defects"], groups["controls"])


def _parse_entry(raw, kind, index, directory, seen):
    """Validate one corpus entry and return it."""
    if not isinstance(raw, dict):
        raise ReplayError(f"corpus: {kind} #{index}: must be an object")
    ident = raw.get("id")
    if not isinstance(ident, str) or not NAME.fullmatch(ident):
        raise ReplayError(f"corpus: {kind} #{index}: id must be letters, digits, '.', '_' or '-'")

    def bad(message):
        return ReplayError(f"corpus: {kind} '{ident}': {message}")

    if ident in seen:
        raise bad("id must be unique across defects and controls")
    seen.add(ident)
    pr = raw.get("pr")
    if not isinstance(pr, int) or isinstance(pr, bool):
        raise bad("pr must be an integer")
    for field in ("base", "head"):
        value = raw.get(field)
        if not isinstance(value, str) or not HEX40.fullmatch(value):
            raise bad(f"{field} must be 40 hex characters")
    ticket_name = raw.get("ticket_file")
    if not isinstance(ticket_name, str) or not (directory / ticket_name).is_file():
        raise bad("ticket_file must name an existing file")
    locations, regex = (), None
    if kind == "defect":
        locations = _parse_locations(raw.get("locations"), bad)
        regex = raw.get("match_regex")
        if regex is not None:
            try:
                re.compile(regex)
            except (re.error, TypeError) as error:
                raise bad(f"match_regex is not a valid regular expression: {error}") from error
    return Entry(ident, kind, pr, raw["base"], raw["head"], directory / ticket_name, locations, regex)


def _parse_locations(raw, bad):
    """Validate a defect's locations: each its own file and, optionally, its own line ranges."""
    if not isinstance(raw, list) or not raw:
        raise bad("locations must hold at least one location")
    locations = []
    for index, item in enumerate(raw):
        where = f"locations[{index}]"
        if not isinstance(item, dict) or not isinstance(item.get("file"), str) or not item["file"]:
            raise bad(f"{where}.file must be a non-empty string")
        ranges = item.get("line_ranges")
        if ranges is not None and not _valid_ranges(ranges):
            raise bad(f"{where}.line_ranges must be a non-empty list of [start, end] pairs with 1 <= start <= end")
        locations.append(Location(item["file"], tuple((a, b) for a, b in ranges or ())))
    return tuple(locations)


def _valid_ranges(ranges):
    """Return whether ranges is a non-empty list of [start, end] integer pairs, 1 <= start <= end."""
    return (
        isinstance(ranges, list)
        and bool(ranges)
        and all(
            isinstance(pair, list)
            and len(pair) == 2
            and all(isinstance(n, int) and not isinstance(n, bool) for n in pair)
            and 1 <= pair[0] <= pair[1]
            for pair in ranges
        )
    )


def load_design(path):
    """Read a design file; relative paths in it resolve against the file's directory."""
    path = Path(path)
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as error:
        raise ReplayError(f"design {path}: cannot read: {error}") from error
    if not isinstance(data, dict):
        raise ReplayError(f"design {path}: the file must hold a JSON object")
    name = data.get("name")
    if not isinstance(name, str) or not NAME.fullmatch(name):
        raise ReplayError(f"design {path}: name must be letters, digits, '.', '_' or '-'")

    def string_list(key):
        value = data.get(key)
        if not isinstance(value, list) or not value or not all(isinstance(v, str) and v for v in value):
            raise ReplayError(f"design '{name}': {key} must be a non-empty list of strings")
        return tuple(value)

    sha = data.get("frozen_sha256")
    if not isinstance(sha, str) or not sha:
        raise ReplayError(f"design '{name}': frozen_sha256 must be a string")
    return Design(name, string_list("command"), string_list("frozen_files"), sha.lower(), path.parent)


def frozen_hash(design):
    """Return the SHA-256 of the sorted prompt files, each as path, a zero byte, content, a zero byte."""
    digest = hashlib.sha256()
    for name in sorted(design.frozen_files):
        try:
            content = (design.directory / name).read_bytes()
        except OSError as error:
            raise ReplayError(f"design '{design.name}': frozen file '{name}' cannot be read: {error}") from error
        digest.update(name.encode() + b"\0" + content + b"\0")
    return digest.hexdigest()


def check_frozen(design):
    """Raise ReplayError when the design's prompt files differ from the frozen hash."""
    found = frozen_hash(design)
    if found != design.frozen_sha256:
        raise ReplayError(f"design '{design.name}' is not frozen: expected {design.frozen_sha256}, found {found}")


def plan_count(corpus, designs, runs):
    """Return (defects + controls) x designs x runs."""
    return len(corpus.entries) * len(designs) * runs


class CheckoutError(Exception):
    """A throwaway checkout could not be created."""


@contextlib.contextmanager
def checkout(repo, commit, path, read_only=False):
    """Check out commit in a fresh detached worktree at path; remove it on exit, even after a failure."""
    added = subprocess.run(
        ["git", "-C", repo, "worktree", "add", "--detach", str(path), commit], capture_output=True, text=True
    )
    if added.returncode != 0:
        raise CheckoutError(f"git worktree add failed for {commit}: {added.stderr.strip()}")
    try:
        if read_only:
            _set_writable(path, False)
        yield path
    finally:
        _set_writable(path, True)
        subprocess.run(["git", "-C", repo, "worktree", "remove", "--force", str(path)], capture_output=True)
        subprocess.run(["git", "-C", repo, "worktree", "prune"], capture_output=True)


def _set_writable(root, writable):
    """Clear or restore the owner write bit on every file and directory under root."""
    for directory, names, files in os.walk(root):
        for name in [".", *names, *files]:
            target = os.path.join(directory, name)
            if os.path.islink(target):
                continue
            mode = os.stat(target).st_mode
            os.chmod(target, mode | 0o200 if writable else mode & ~0o222)


def execute_run(repo, design, entry, run, out_dir):
    """Run the design once; never raises.

    The command starts in a fresh checkout of the entry's base, so the reviewed change's own
    CLAUDE.md and .claude/ never load. The head's files are a separate read-only checkout at
    KEEL_REPLAY_HEAD_DIR. Both are removed afterward, even when the run fails.
    """
    record_path = Path(out_dir).resolve() / design.name / f"{entry.id}-run{run}.json"
    record_path.parent.mkdir(parents=True, exist_ok=True)
    record_path.unlink(missing_ok=True)

    def failed(reason):
        return RunResult(design.name, entry.id, run, "failed", reason, None)

    repo = str(repo)
    with tempfile.TemporaryDirectory(prefix="keel-replay-") as tmp:
        try:
            with checkout(repo, entry.base, Path(tmp) / "base") as base_dir, checkout(
                repo, entry.head, Path(tmp) / "head", read_only=True
            ) as head_dir:
                environment = {
                    **os.environ,
                    **SESSION_ISOLATION,
                    "KEEL_REPLAY_BASE": entry.base,
                    "KEEL_REPLAY_HEAD": entry.head,
                    "KEEL_REPLAY_HEAD_DIR": str(head_dir),
                    "KEEL_REPLAY_OUT": str(record_path),
                    "KEEL_REPLAY_TICKET": str(entry.ticket),
                }
                try:
                    done = subprocess.run(
                        list(design.command), cwd=base_dir, env=environment, capture_output=True, text=True, errors="replace"
                    )
                except OSError as error:
                    return failed(f"command could not start: {error}")
        except CheckoutError as error:
            return failed(str(error))
    if done.returncode != 0:
        lines = done.stderr.strip().splitlines()
        return failed(f"command exited {done.returncode}" + (f": {lines[-1]}" if lines else ""))
    try:
        record = read_record(record_path)
    except FileNotFoundError:
        return failed(f"no round record written at {record_path}")
    except (OSError, round_comment.RecordError) as error:
        return failed(str(error))
    if record["head"].lower() != entry.head.lower():
        return failed(f"record head {record['head']} differs from the run head {entry.head}")
    return RunResult(design.name, entry.id, run, "ok", None, record)


def read_record(path):
    """Read a round record file and validate it under ticket #10's format."""
    try:
        record = json.loads(Path(path).read_bytes().decode("utf-8"))
    except (ValueError, RecursionError) as error:
        raise round_comment.RecordError(f"record is not valid JSON: {error}") from error
    try:
        round_comment.validate(record)
    except round_comment.RecordError:
        raise
    except Exception as error:  # a malformed record must fail one run, never the whole replay
        raise round_comment.RecordError(f"record could not be checked: {error!r}") from error
    return record


def confirmed_defects(record):
    """Return the claims graded `defect` whose verdict outcome is `confirmed`."""
    return [
        claim
        for claim in record["claims"]
        if claim["grade"] == "defect" and claim["verdict"]["outcome"] == "confirmed"
    ]


def total_tokens(record):
    """Return the tokens of every agent that ran, summed."""
    return sum(agent["tokens"] for agent in record["agents"])


def catches(entry, record):
    """Return whether a confirmed defect claim of the record matches the defect's file, range, and regex."""
    pattern = re.compile(entry.match_regex) if entry.match_regex else None
    return any(
        any(location.covers(claim.get("file"), claim.get("line")) for location in entry.locations)
        and (pattern is None or pattern.search(claim["text"]))
        for claim in confirmed_defects(record)
    )


def _spread(values):
    """Return mean, min, and max of values, or Nones when there are none."""
    if not values:
        return {"mean": None, "min": None, "max": None}
    return {"mean": statistics.mean(values), "min": min(values), "max": max(values)}


def build_metrics(corpus, designs, runs, results):
    """Compute catches, noise, tokens, failed runs, and baseline comparisons from the run results."""
    cells = {}
    for result in sorted(results, key=lambda r: r.run):
        cells.setdefault((result.design, result.entry_id), []).append(result)
    metrics = {"runs_per_entry": runs, "defects": {}, "controls": {}, "designs": {}, "comparisons": []}
    for defect in corpus.defects:
        metrics["defects"][defect.id] = {}
        for design in designs:
            cell = cells.get((design, defect.id), [])
            hits = [r.run for r in cell if r.record is not None and catches(defect, r.record)]
            metrics["defects"][defect.id][design] = {
                "caught": len(hits),
                "runs": len(cell),
                "any": bool(hits),
                "caught_in_runs": hits,
            }
    for control in corpus.controls:
        metrics["controls"][control.id] = {}
        for design in designs:
            cell = cells.get((design, control.id), [])
            counts = [len(confirmed_defects(r.record)) if r.record else 0 for r in cell]
            metrics["controls"][control.id][design] = {"counts": counts, "runs": len(cell), **_spread(counts)}
    for design in designs:
        own = [r for r in results if r.design == design]
        tokens = [total_tokens(r.record) for r in own if r.record is not None]
        metrics["designs"][design] = {
            "tokens": {**_spread(tokens), "runs": len(tokens)} if tokens else None,
            "failed": sum(r.status == "failed" for r in own),
        }
    metrics["failed_runs"] = [
        {"design": r.design, "entry": r.entry_id, "run": r.run, "reason": r.reason}
        for r in results
        if r.status == "failed"
    ]
    for candidate in designs[1:]:
        base_tokens = metrics["designs"][designs[0]]["tokens"]
        cand_tokens = metrics["designs"][candidate]["tokens"]
        metrics["comparisons"].append(
            {
                "baseline": designs[0],
                "candidate": candidate,
                "missed_defects": [
                    d.id
                    for d in corpus.defects
                    if metrics["defects"][d.id][designs[0]]["any"] and not metrics["defects"][d.id][candidate]["any"]
                ],
                "tokens_higher": bool(base_tokens and cand_tokens and cand_tokens["mean"] > base_tokens["mean"]),
            }
        )
    return metrics


def _num(value):
    """Format a token or count statistic: whole numbers plain, others to one decimal."""
    if value is None:
        return "-"
    return str(int(value)) if float(value).is_integer() else f"{value:.1f}"


def render_report(metrics):
    """Render the metrics as a Markdown report of facts."""
    designs = list(metrics["designs"])
    lines = ["# Replay report", "", f"Designs: {', '.join(designs)}. Runs per entry: {metrics['runs_per_entry']}.", ""]

    lines += ["## Defects", "", "Runs that caught each defect.", ""]
    lines += _table(["Defect", *designs], [
        [defect, *(f"{c['caught']}/{c['runs']}" for c in cells.values())]
        for defect, cells in metrics["defects"].items()
    ])

    lines += ["", "## Controls", "", "Confirmed defect claims per run (run 1 first), with mean, min, max.", ""]
    lines += _table(["Control", *designs], [
        [control, *(_control_cell(c) for c in cells.values())]
        for control, cells in metrics["controls"].items()
    ])

    lines += ["", "## Tokens per pull request", "", "Sum of agent tokens per run; failed runs are not counted.", ""]
    lines += _table(["Design", "Mean", "Min", "Max", "Runs counted"], [
        [name, *(_num(t[k]) for k in ("mean", "min", "max")), str(t["runs"])]
        if (t := info["tokens"]) else [name, "-", "-", "-", "0"]
        for name, info in metrics["designs"].items()
    ])

    if metrics["comparisons"]:
        lines += ["", "## Comparison"]
        for item in metrics["comparisons"]:
            missed = ", ".join(item["missed_defects"]) or "none"
            lines += ["", f"### {item['candidate']} against {item['baseline']} (baseline)", ""]
            lines += [f"- Defects the baseline caught that the candidate never caught: {missed}"]
            if item["tokens_higher"]:
                lines += ["- tokens: candidate mean higher than baseline"]

    lines += ["", "## Failed runs", ""]
    if metrics["failed_runs"]:
        lines += [f"- {f['design']}, {f['entry']}, run {f['run']}: {f['reason']}" for f in metrics["failed_runs"]]
    else:
        lines += ["None."]
    return "\n".join(lines) + "\n"


def _control_cell(cell):
    """Format one control and design: the counts per run, then mean, min, max."""
    counts = ", ".join(str(n) for n in cell["counts"])
    return f"{counts} (mean {_num(cell['mean'])}, min {_num(cell['min'])}, max {_num(cell['max'])})"


def _table(header, rows):
    """Return a Markdown table as lines."""
    lines = ["| " + " | ".join(header) + " |", "|" + "---|" * len(header)]
    return lines + ["| " + " | ".join(row) + " |" for row in rows]


def build_parser():
    """Return the command-line parser."""
    parser = argparse.ArgumentParser(description="Replay frozen review designs on known defects (SPEC 6.4).")
    parser.add_argument("--corpus", required=True, help="corpus JSON file")
    parser.add_argument("--design", action="append", required=True, help="design JSON file; the first is the baseline")
    parser.add_argument("--runs", type=int, default=3, help="runs per design and entry (default 3)")
    parser.add_argument("--out-dir", help="directory for run records and metrics JSON")
    parser.add_argument("--plan", action="store_true", help="print the number of runs and stop")
    parser.add_argument("--repo", default=".", help="git repository that holds the corpus heads (default .)")
    return parser


def main(argv=None):
    """Run the replay; return the exit code."""
    parser = build_parser()
    args = parser.parse_args(argv)
    if args.runs < 1:
        parser.error("--runs must be at least 1")
    if not args.plan and not args.out_dir:
        parser.error("--out-dir is required unless --plan is given")
    try:
        corpus = load_corpus(args.corpus)
        designs = [load_design(path) for path in args.design]
        if len({d.name for d in designs}) != len(designs):
            raise ReplayError("designs must have unique names")
        for design in designs:
            check_frozen(design)
    except ReplayError as error:
        print(error, file=sys.stderr)
        return 2
    total = plan_count(corpus, designs, args.runs)
    print(
        f"{total} runs (({len(corpus.defects)} defects + {len(corpus.controls)} controls)"
        f" x {len(designs)} designs x {args.runs} runs)"
    )
    if args.plan:
        return 0
    out_dir = Path(args.out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    results = []
    refusal = None
    for design in designs:
        for entry in corpus.entries:
            for run in range(1, args.runs + 1):
                try:
                    check_frozen(design)
                except ReplayError as error:
                    refusal = error
                    break
                print(f"[{len(results) + 1}/{total}] {design.name} {entry.id} run {run}", file=sys.stderr)
                result = execute_run(args.repo, design, entry, run, out_dir)
                try:
                    check_frozen(design)
                except ReplayError as error:
                    result = RunResult(
                        design.name, entry.id, run, "failed", f"design changed its frozen files during the run: {error}", None
                    )
                    refusal = error
                results.append(result)
                if refusal:
                    break
            if refusal:
                break
        if refusal:
            break
    names = [d.name for d in designs]
    metrics = build_metrics(corpus, names, args.runs, results)
    runs = [{k: v for k, v in asdict(r).items() if k != "record"} for r in results]
    (out_dir / "runs.json").write_text(json.dumps(runs, indent=2) + "\n", encoding="utf-8")
    (out_dir / "metrics.json").write_text(json.dumps(metrics, indent=2) + "\n", encoding="utf-8")
    print()
    print(render_report(metrics), end="")
    if refusal:
        print(refusal, file=sys.stderr)
        return 2
    return 0


if __name__ == "__main__":
    sys.exit(main())
