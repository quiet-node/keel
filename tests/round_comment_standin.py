"""Test-only stand-in for scripts/round_comment.py of ticket #10 (feat/10-round-record).

It checks the subset of the round record that the replay reads, with #10's names
(`verdict.outcome`, `agents[].tokens`, `refutations`). Delete this file, and the import
fallback in tests/test_replay.py, when #10 merges.
"""

import re

HEX40 = re.compile(r"[0-9a-f]{40}")


class RecordError(Exception):
    """Raised when a record is malformed; the message names the field."""


def _text(obj, key, where):
    if not isinstance(obj.get(key), str) or not obj[key]:
        raise RecordError(f"{where}.{key}: required")


def validate(record):
    """Raise RecordError unless record holds what the replay reads."""
    if not isinstance(record, dict):
        raise RecordError("record: expected an object")
    if not isinstance(record.get("head"), str) or not HEX40.fullmatch(record["head"]):
        raise RecordError("head: expected 40 lowercase hex characters")
    agents = record.get("agents")
    if not isinstance(agents, list) or not agents:
        raise RecordError("agents: required")
    for index, agent in enumerate(agents):
        where = f"agents[{index}]"
        _text(agent, "model_id", where)
        tokens = agent.get("tokens")
        if tokens is None:
            raise RecordError(f"{where}.tokens: required")
        if not isinstance(tokens, int) or isinstance(tokens, bool) or tokens < 0:
            raise RecordError(f"{where}.tokens: expected a whole number, got {tokens!r}")
    claims = record.get("claims")
    if not isinstance(claims, list):
        raise RecordError("claims: required")
    refuted = {r.get("claim") for r in record.get("refutations", [])}
    for index, claim in enumerate(claims):
        where = f"claims[{index}]"
        if claim.get("grade") not in ("defect", "suggestion", "open"):
            raise RecordError(f"{where}.grade: unknown grade")
        if claim["grade"] == "open":
            continue
        verdict = claim.get("verdict")
        if not isinstance(verdict, dict) or verdict.get("outcome") not in ("confirmed", "refuted"):
            raise RecordError(f"{where}.verdict.outcome: expected confirmed or refuted")
        if not isinstance(verdict.get("evidence"), dict):
            raise RecordError(f"{where}.verdict.evidence: required")
        if verdict["outcome"] == "refuted" and claim["id"] not in refuted:
            raise RecordError(f"{where}.verdict: a refutation by a run needs an entry in refutations")
