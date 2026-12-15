"""Reads and checks a Keel review round record (ticket #10, acceptance criterion 10).

The replay (scripts/replay.py) depends on the record format only through this module.
Assumed, because ticket #10 names the record's fields but not these two: a claim may carry
`file` and `line` (a claim without them can never match a defect's location), and its `verdict` carries a `status` of `confirmed`, `refuted`, or `open`.
When ticket #10's validator lands, swap the bodies of `parse` and `confirmed_defects`.
"""

import json
import re

HEX40 = re.compile(r"[0-9a-fA-F]{40}")
GRADES = {"defect", "suggestion", "open"}
EVIDENCE_KINDS = {"command", "quote"}


class RecordError(Exception):
    """Raised when a round record is malformed; the message names the field."""


def parse(text):
    """Parse and validate record text; return the record as a dict."""
    try:
        record = json.loads(text)
    except ValueError as error:
        raise RecordError(f"record is not valid JSON: {error}") from error
    validate(record)
    return record


def validate(record):
    """Raise RecordError unless record is a well-formed round record."""
    if not isinstance(record, dict):
        raise RecordError("record must be a JSON object")
    head = record.get("head")
    if not isinstance(head, str) or not HEX40.fullmatch(head):
        raise RecordError("head must be 40 hex characters")
    for index, agent in enumerate(_list(record, "agents")):
        _check_agent(agent, f"agents[{index}]")
    if not record["agents"]:
        raise RecordError("agents must hold at least one agent")
    for index, item in enumerate(_list(record, "claims")):
        _check_claim(item, f"claims[{index}]")
    for index, item in enumerate(_optional_list(record, "refutations")):
        _check_refutation(item, f"refutations[{index}]")
    for index, item in enumerate(_optional_list(record, "fixes")):
        _check_fix(item, f"fixes[{index}]")


def total_tokens(record):
    """Return the tokens of every agent that ran, summed."""
    return sum(agent["tokens"] for agent in record["agents"])


def confirmed_defects(record):
    """Return the claims graded `defect` whose verdict is `confirmed`."""
    return [
        claim
        for claim in record["claims"]
        if claim["grade"] == "defect" and claim.get("verdict", {}).get("status") == "confirmed"
    ]


def _list(record, key):
    value = record.get(key)
    if not isinstance(value, list):
        raise RecordError(f"{key} must be a list")
    return value


def _optional_list(record, key):
    return _list(record, key) if key in record else []


def _is_count(value, minimum):
    return isinstance(value, int) and not isinstance(value, bool) and value >= minimum


def _check_agent(agent, where):
    if not isinstance(agent, dict):
        raise RecordError(f"{where} must be an object")
    if not isinstance(agent.get("model_id"), str) or not agent["model_id"]:
        raise RecordError(f"{where}.model_id must be a non-empty string")
    if not _is_count(agent.get("tokens"), 0):
        raise RecordError(f"{where}.tokens must be a non-negative integer")


def _check_claim(claim, where):
    if not isinstance(claim, dict):
        raise RecordError(f"{where} must be an object")
    if not isinstance(claim.get("text"), str):
        raise RecordError(f"{where}.text must be a string")
    if claim.get("grade") not in GRADES:
        raise RecordError(f"{where}.grade must be one of {sorted(GRADES)}")
    if "file" in claim and (not isinstance(claim["file"], str) or not claim["file"]):
        raise RecordError(f"{where}.file must be a non-empty string")
    if "line" in claim and not _is_count(claim["line"], 1):
        raise RecordError(f"{where}.line must be a positive integer")
    if "verdict" in claim:
        _check_verdict(claim["verdict"], f"{where}.verdict")


def _check_verdict(verdict, where):
    if not isinstance(verdict, dict) or not isinstance(verdict.get("status"), str):
        raise RecordError(f"{where}.status must be a string")
    evidence = verdict.get("evidence")
    if not isinstance(evidence, dict) or evidence.get("kind") not in EVIDENCE_KINDS:
        raise RecordError(f"{where}.evidence must be an object of kind 'command' or 'quote'")


def _check_refutation(item, where):
    if not isinstance(item, dict):
        raise RecordError(f"{where} must be an object")
    for key in ("run", "step_reaching_state"):
        if not item.get(key):
            raise RecordError(f"{where}.{key} is required")


def _check_fix(item, where):
    if not isinstance(item, dict):
        raise RecordError(f"{where} must be an object")
    if not item.get("fail_before_pass_command") and not item.get("exempt"):
        raise RecordError(f"{where} needs fail_before_pass_command or exempt")
