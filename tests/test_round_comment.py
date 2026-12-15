"""Tests for scripts/round_comment.py: the round record, its result, and its comment."""

import contextlib
import copy
import io
import json
import re
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))

import review_panel  # noqa: E402
import round_comment  # noqa: E402

FIXTURES = ROOT / "tests" / "fixtures"
RECORD = json.loads((FIXTURES / "round-2.json").read_text(encoding="utf-8"))
URLS = [f"https://github.com/acme/ledger/pull/7#issuecomment-{100 + index}" for index in range(5)]
LIMIT = 60_000


def record(**overrides):
    """Return a deep copy of the fixture record with top-level keys replaced."""
    result = copy.deepcopy(RECORD)
    result.update(overrides)
    return result


def claim(id, grade="defect", owned=True, outcome="confirmed", **extra):
    """Return a claim with a command verdict, or an open reason when grade is open."""
    found = {"id": id, "seat": "correctness", "text": f"claim {id}", "grade": grade, "owned_by_pr": owned}
    if grade == "open":
        found["open_reason"] = "needs a device the verifier does not have"
    else:
        found["verdict"] = {"outcome": outcome, "evidence": {"kind": "quote", "source": "a.py:1", "text": "x"}}
    found.update(extra)
    return found


def result_of(claims, round=1, round_cap=3, fixes=()):
    """Return the result the script computes for these claims and fixes."""
    return round_comment.compute_result(
        record(claims=claims, refutations=[], contests=[], fixes=list(fixes), round=round, round_cap=round_cap)
    )


def fix(result):
    """Return a fix of a prior round's claim with this fail-before-pass result."""
    return {"commit": "9" * 40, "claim": "R1-C1", "fail_before_pass_command": "make test", "result": result}


class RecordTest(unittest.TestCase):
    def assertRejected(self, bad, message):
        with self.assertRaises(round_comment.RecordError) as caught:
            round_comment.validate(bad)
        self.assertEqual(str(caught.exception), message)

    def test_fixture_is_valid(self):
        round_comment.validate(copy.deepcopy(RECORD))

    def test_head_must_be_full_hash(self):
        for head in ("0123456", "0123456789ABCDEF0123456789ABCDEF01234567", None):
            with self.subTest(head=head):
                self.assertRejected(record(head=head), f"head: expected 40 lowercase hex characters, got {head!r}")

    def test_agent_needs_model_and_tokens(self):
        bad = record()
        del bad["agents"][0]["model_id"]
        self.assertRejected(bad, "agents[0].model_id: required")
        bad = record()
        bad["agents"][2]["model_id"] = ""
        self.assertRejected(bad, "agents[2].model_id: required")
        bad = record()
        del bad["agents"][1]["tokens"]
        self.assertRejected(bad, "agents[1].tokens: required")
        for tokens in ("41250", True, -1, 4.5):
            with self.subTest(tokens=tokens):
                bad = record()
                bad["agents"][0]["tokens"] = tokens
                self.assertRejected(bad, f"agents[0].tokens: expected a whole number, got {tokens!r}")

    def test_base_ref_is_a_branch_name_when_present(self):
        round_comment.validate(record(base_ref="release/2026-12"))
        for base_ref in ("", "a b", "x" * 256, 7, "-->", "a\nb"):
            with self.subTest(base_ref=base_ref):
                self.assertRejected(record(base_ref=base_ref), f"base_ref: expected a branch name, got {base_ref!r}")

    def test_agent_needs_effort(self):
        bad = record()
        del bad["agents"][0]["effort"]
        self.assertRejected(bad, "agents[0].effort: required")
        bad = record()
        bad["agents"][3]["effort"] = " "
        self.assertRejected(bad, "agents[3].effort: required")

    def test_record_needs_an_agent(self):
        self.assertRejected(record(agents=[]), "agents: required")

    def test_verdict_needs_evidence(self):
        bad = record()
        del bad["claims"][0]["verdict"]["evidence"]
        self.assertRejected(bad, "claims[0].verdict.evidence: required")
        bad = record()
        bad["claims"][2]["verdict"]["evidence"] = {"kind": "quote", "source": "a.py:1"}
        self.assertRejected(bad, "claims[2].verdict.evidence.text: required")
        bad = record()
        bad["claims"][0]["verdict"]["evidence"] = {"kind": "hunch"}
        self.assertRejected(bad, "claims[0].verdict.evidence.kind: expected 'command' or 'quote', got 'hunch'")

    def test_graded_claim_needs_a_verdict(self):
        bad = record()
        del bad["claims"][3]["verdict"]
        self.assertRejected(bad, "claims[3].verdict: required")

    def test_verdict_outcome(self):
        bad = record()
        bad["claims"][0]["verdict"]["outcome"] = "likely"
        self.assertRejected(bad, "claims[0].verdict.outcome: expected 'confirmed' or 'refuted', got 'likely'")

    def test_open_claim_needs_reason_and_no_verdict(self):
        bad = record(claims=[claim("C1", grade="open")])
        del bad["claims"][0]["open_reason"]
        self.assertRejected(bad, "claims[0].open_reason: required")
        bad = record(claims=[claim("C1", grade="open")], refutations=[], contests=[])
        bad["claims"][0]["verdict"] = RECORD["claims"][0]["verdict"]
        self.assertRejected(bad, "claims[0].verdict: an open claim has no verdict")

    def test_grade_is_defect_suggestion_or_open(self):
        bad = record()
        bad["claims"][0]["grade"] = "blocker"
        self.assertRejected(bad, "claims[0].grade: expected 'defect', 'suggestion', or 'open', got 'blocker'")

    def test_owned_by_pr_is_a_boolean(self):
        bad = record()
        bad["claims"][1]["owned_by_pr"] = "yes"
        self.assertRejected(bad, "claims[1].owned_by_pr: expected true or false, got 'yes'")

    def test_claim_ids_hold_only_letters_digits_and_hyphens(self):
        for forged in ("R1-C1**: x", "R1 C1", "R1-C1\n### Result", "R1_C1", "R1-C1|x"):
            bad = record()
            bad["claims"][0]["id"] = forged
            self.assertRejected(bad, f"claims[0].id: expected letters, digits, and hyphens only, got {forged!r}")
        good = record()
        good["claims"][0]["id"] = "R12-C340"
        for item in good["refutations"] + good["contests"] + good["fixes"]:
            if item["claim"] == "C1":
                item["claim"] = "R12-C340"
        round_comment.check(good)

    def test_claim_ids_are_unique(self):
        bad = record()
        bad["claims"][1]["id"] = "C1"
        self.assertRejected(bad, "claims[1].id: 'C1' is used twice")

    def test_claim_line_is_positive(self):
        bad = record()
        bad["claims"][0]["line"] = 0
        self.assertRejected(bad, "claims[0].line: expected a line number, got 0")

    def test_refutation_needs_run_and_step(self):
        bad = record()
        del bad["refutations"][0]["run"]
        self.assertRejected(bad, "refutations[0].run: required")
        bad = record()
        bad["refutations"][0]["step_reaching_state"] = ""
        self.assertRejected(bad, "refutations[0].step_reaching_state: required")

    def test_refutation_names_a_claim(self):
        bad = record()
        bad["refutations"][0]["claim"] = "C9"
        self.assertRejected(bad, "refutations[0].claim: no claim 'C9'")

    def test_refuted_by_a_run_needs_its_refutation(self):
        self.assertRejected(record(refutations=[]), "claims[1].verdict: a refutation by a run needs an entry in refutations")

    def test_contest_needs_evidence_and_outcome(self):
        bad = record()
        del bad["contests"][0]["evidence"]
        self.assertRejected(bad, "contests[0].evidence: required")
        bad = record()
        bad["contests"][0]["outcome"] = "argued"
        self.assertRejected(bad, "contests[0].outcome: expected 'upheld' or 'rejected', got 'argued'")

    def test_fix_needs_command_or_exemption(self):
        bad = record()
        del bad["fixes"][0]["fail_before_pass_command"]
        del bad["fixes"][0]["result"]
        self.assertRejected(bad, "fixes[0]: needs fail_before_pass_command or exempt")

    def test_fix_command_needs_its_result(self):
        bad = record()
        del bad["fixes"][0]["result"]
        self.assertRejected(bad, "fixes[0].result: expected 'pass' or 'fail', got None")

    def test_fix_commit_is_full_hash(self):
        bad = record()
        bad["fixes"][1]["commit"] = "fedcba9"
        self.assertRejected(bad, "fixes[1].commit: expected 40 lowercase hex characters, got 'fedcba9'")

    def test_exemption_needs_its_rerun_or_cited_line(self):
        bad = record()
        bad["fixes"][1]["exempt"] = {"kind": "flaky"}
        self.assertRejected(bad, "fixes[1].exempt.command: required")
        bad = record()
        bad["fixes"][1]["exempt"] = {"kind": "text"}
        self.assertRejected(bad, "fixes[1].exempt.quote: required")
        bad = record()
        bad["fixes"][1]["exempt"] = {"kind": "style"}
        self.assertRejected(bad, "fixes[1].exempt.kind: expected 'flaky' or 'text', got 'style'")

    def test_upheld_contest_refutes_its_claim(self):
        bad = record()
        bad["contests"][0]["outcome"] = "upheld"
        self.assertRejected(bad, "contests[0].outcome: an upheld contest leaves claim 'C1' confirmed")

    def test_not_run_names_seat_step_and_reason(self):
        good = record(not_run=[{"seat": "reader", "step": "code-review", "reason": "record-only"}])
        round_comment.validate(good)
        self.assertRejected(record(not_run="code-review"), "not_run: required")
        self.assertRejected(record(not_run=[{"seat": "reader", "step": "code-review"}]), "not_run[0].reason: required")

    def test_text_exemption_is_valid(self):
        good = record()
        good["fixes"][1]["exempt"] = {"kind": "text", "quote": {"source": "README.md:3", "text": "Run `make`."}}
        round_comment.validate(good)

    def test_classes_and_panel(self):
        self.assertRejected(record(classes=["code", "money"]), "classes: unknown class 'money'")
        self.assertRejected(record(classes=[]), "classes: required")
        self.assertRejected(record(panel="both"), "panel: expected 'interim' or 'candidate', got 'both'")

    def test_round_is_positive(self):
        self.assertRejected(record(round=0), "round: expected a round number, got 0")
        self.assertRejected(record(round_cap="3"), "round_cap: expected a round number, got '3'")

    def test_result_must_match_the_claims(self):
        self.assertRejected(record(result="clean"), "result: expected 'not_clean', got 'clean'")

    def test_finish_fills_the_result(self):
        draft = record()
        del draft["result"]
        self.assertEqual(round_comment.finish(draft)["result"], "not_clean")

    def test_finish_still_checks_every_other_field(self):
        draft = record(head="abc")
        del draft["result"]
        with self.assertRaises(round_comment.RecordError):
            round_comment.finish(draft)


class ResultTest(unittest.TestCase):
    def test_clean(self):
        claims = [
            claim("C1", outcome="refuted"),
            claim("C2", owned=False, ticket="#7"),
            claim("C3", grade="suggestion"),
        ]
        self.assertEqual(result_of(claims), "clean")

    def test_no_claims_is_clean(self):
        self.assertEqual(result_of([]), "clean")

    def test_owned_defect_is_not_clean(self):
        self.assertEqual(result_of([claim("C1")]), "not_clean")

    def test_predating_defect_without_ticket_is_not_clean(self):
        self.assertEqual(result_of([claim("C1", owned=False)]), "not_clean")

    def test_open_claim_is_never_clean(self):
        self.assertEqual(result_of([claim("C1", grade="open")]), "not_clean")
        self.assertEqual(result_of([claim("C1", grade="open", owned=False)]), "not_clean")

    def test_split_or_redesign(self):
        self.assertEqual(result_of([claim("C1")], round=3), "split_or_redesign")

    def test_cap_comes_from_the_record(self):
        self.assertEqual(result_of([claim("C1")], round=3, round_cap=5), "not_clean")
        self.assertEqual(result_of([claim("C1")], round=2, round_cap=2), "split_or_redesign")

    def test_owned_defect_after_cap_is_split_or_redesign(self):
        rec = record(claims=[claim("C1")], refutations=[], contests=[], fixes=[], round=4, round_cap=3)
        round_comment.check(rec)
        self.assertEqual(round_comment.compute_result(rec), "split_or_redesign")
        self.assertEqual(result_of([], round=4), "clean")

    def test_waiting_on_owner(self):
        self.assertEqual(result_of([claim("C1", owner_choice="keep the zero transfer?")]), "waiting_on_owner")
        self.assertEqual(result_of([claim("C1", grade="open", owner_choice="ship without the device test?")]), "waiting_on_owner")

    def test_failed_fix_is_not_clean(self):
        self.assertEqual(result_of([], round=2, fixes=[fix("pass")]), "clean")
        self.assertEqual(result_of([], round=2, fixes=[fix("fail")]), "not_clean")

    def test_failed_fix_on_the_last_round_splits(self):
        self.assertEqual(result_of([], round=3, fixes=[fix("fail")]), "split_or_redesign")

    def test_owner_choice_on_the_last_round(self):
        self.assertEqual(result_of([claim("C1", owner_choice="keep it?")], round=3), "waiting_on_owner")
        both = [claim("C1", owner_choice="keep it?"), claim("C2")]
        self.assertEqual(result_of(both, round=3), "split_or_redesign")


class RenderTest(unittest.TestCase):
    def test_matches_golden_file(self):
        golden = (FIXTURES / "round-2.md").read_text(encoding="utf-8")
        self.assertEqual(round_comment.render(copy.deepcopy(RECORD)), golden)

    def test_first_line_is_the_round_marker(self):
        body = round_comment.render(copy.deepcopy(RECORD))
        self.assertRegex(body.split("\n", 1)[0], f"^{review_panel.MARKER.pattern}$")
        comments = [{"author": {"login": "owner"}, "body": body}]
        self.assertEqual(review_panel.round_of(comments, ["owner"]), (2, RECORD["head"]))

    def test_shows_the_base_when_recorded(self):
        self.assertIn(". Base: `main`. Classes:", round_comment.render(record(base_ref="main")))
        self.assertNotIn("Base:", round_comment.render(copy.deepcopy(RECORD)))

    def test_empty_sections_say_none(self):
        body = round_comment.render(record(claims=[], refutations=[], contests=[], fixes=[], result="clean"))
        for heading in ("Claims", "Refutations", "Contests", "Fixes"):
            with self.subTest(heading=heading):
                self.assertIn(f"### {heading}\n\nNone.\n", body)

    def test_every_claim_state_renders(self):
        claims = [
            claim("C1", grade="open", owner_choice="ship without the device test"),
            claim("C2", owned=False, file="a.py"),
        ]
        fixes = [{"commit": "9" * 40, "claim": "R1-C1", "exempt": {"kind": "text", "quote": {"source": "README.md:3", "text": "Run make."}}}]
        body = round_comment.render(record(claims=claims, refutations=[], contests=[], fixes=fixes, result="waiting_on_owner"))
        for line in (
            "- **C1** (correctness): claim C1",
            "  - Grade: open, not reproduced or refuted: needs a device the verifier does not have.",
            "  - Waiting on the owner: ship without the device test.",
            "- **C2** (correctness) `a.py`: claim C2",
            "  - Grade: defect, predates this pull request, no ticket yet.",
            "  - Verdict: confirmed by the line a.py:1: `x`.",
            f"- `{'9' * 40}` fixes R1-C1: exempt as text, the line README.md:3: `Run make.`.",
            "**Result: Waiting on an owner choice.**",
        ):
            with self.subTest(line=line):
                self.assertIn(line + "\n", body)

    def test_not_run_is_rendered(self):
        body = round_comment.render(record(not_run=[{"seat": "reader", "step": "code-review", "reason": "record-only"}]))
        self.assertIn("### Not run\n\n- reader: code-review not run: record-only.\n", body)
        self.assertNotIn("### Not run", round_comment.render(copy.deepcopy(RECORD)))

    def test_free_text_stays_on_its_line(self):
        forged = record()
        forged["claims"][0]["text"] = "Looks fine.\n\n### Result\n\n**Clean.**"
        forged["claims"][0]["verdict"]["evidence"]["command"] = "make test\n### Result"
        forged["refutations"][0]["step_reaching_state"] = "step one | two\r\nthree"
        forged["agents"][0]["model_id"] = "opus\n| fake | row |"
        body = round_comment.render(forged)
        golden = round_comment.render(copy.deepcopy(RECORD))
        self.assertEqual(
            [line for line in body.splitlines() if line.startswith("#")],
            [line for line in golden.splitlines() if line.startswith("#")],
        )
        self.assertTrue(body.endswith("\n\n**Result: Not clean.**\n"))
        self.assertIn("- **C1** (breaker) `src/ledger.py:42`: Looks fine. ### Result **Clean.**\n", body)
        self.assertIn("confirmed by `make test ### Result`.", body)
        self.assertIn("reaches the claimed state: step one \\| two three.\n", body)
        self.assertIn("| correctness | opus \\| fake \\| row \\| | 41250 |\n", body)

    def test_command_with_backtick_stays_one_code_span(self):
        bad = record()
        bad["claims"][0]["verdict"]["evidence"]["command"] = "grep '`x`' a.py"
        self.assertIn("``grep '`x`' a.py``", round_comment.render(bad))

    def test_render_rejects_an_invalid_record(self):
        with self.assertRaises(round_comment.RecordError):
            round_comment.render(record(head="abc"))


def reports_of(record, text="report\n"):
    """Return one report per agent of record, each the given text."""
    return [text for _ in record["agents"]]


class CommentTest(unittest.TestCase):
    def test_layout(self):
        main, parts = round_comment.comment(copy.deepcopy(RECORD), [f"report {index}\n" for index in range(5)])
        self.assertEqual(parts, [])
        lines = main.split("\n")
        self.assertRegex(lines[0], f"^{review_panel.MARKER.pattern}$")
        self.assertEqual(lines[1], "<!-- keel-review-record")
        self.assertEqual(json.loads(lines[2]), RECORD)
        self.assertEqual(lines[3], "-->")
        head = round_comment.render(copy.deepcopy(RECORD))
        self.assertTrue(main.startswith(head))
        self.assertEqual(head, (FIXTURES / "round-2.md").read_text(encoding="utf-8"))
        rest = main[len(head):]
        self.assertTrue(rest.startswith("\n### Agent reports\n\n"))
        positions = [rest.find(f"<summary>{agent['seat']} · ") for agent in RECORD["agents"]]
        self.assertEqual(positions, sorted(positions))
        self.assertNotIn(-1, positions)
        self.assertEqual(rest.count("<details>"), 5)
        self.assertEqual(rest.count("</details>"), 5)

    def test_summary_line(self):
        main, _ = round_comment.comment(copy.deepcopy(RECORD), reports_of(RECORD))
        self.assertIn(
            f"<summary>correctness · claude-opus-5-5 · effort high · 41250 tokens · head {RECORD['head']}</summary>",
            main,
        )
        odd = record()
        odd["agents"][0]["model_id"] = "a<b>&\nc"
        main, _ = round_comment.comment(odd, reports_of(odd))
        self.assertIn("<summary>correctness · a&lt;b&gt;&amp; c · effort high", main)

    def test_report_is_fenced_verbatim(self):
        report = "Claim 1: ```code``` here\n</details>\n<!-- keel-review-record\n@someone ![x](http://t)\n"
        main, _ = round_comment.comment(copy.deepcopy(RECORD), [report] + reports_of(RECORD)[1:])
        self.assertIn("\n\n````\n" + report + "````\n\n</details>\n", main)

    def test_refuted_claim_stays_visible(self):
        main, _ = round_comment.comment(copy.deepcopy(RECORD), reports_of(RECORD))
        self.assertIn("- **C2** (correctness) `src/ledger.py:77`: Two concurrent transfers", main)
        self.assertIn("  - Verdict: refuted by `python3 -m unittest scratch.test_forced_order`.", main)

    def test_record_block_holds_no_comment_close(self):
        odd = record()
        odd["claims"][0]["text"] = "a --> b --!> c > d"
        main, _ = round_comment.comment(odd, reports_of(odd))
        line = main.split("\n")[2]
        self.assertNotIn(">", line)
        self.assertIn("\\u003e", line)
        self.assertEqual(json.loads(line)["claims"][0]["text"], "a --> b --!> c > d")
        self.assertEqual(main.count("\n-->\n"), 1)

    def test_no_overflow_writes_main(self):
        main, parts = round_comment.comment(copy.deepcopy(RECORD), reports_of(RECORD, "x" * 9_000 + "\n"))
        self.assertEqual(parts, [])
        self.assertLessEqual(len(main.encode("utf-8")), LIMIT)

    def test_overflow_goes_to_numbered_parts(self):
        texts = [f"{index}" * 20_000 + "\n" for index in range(5)]
        main, parts = round_comment.comment(copy.deepcopy(RECORD), texts)
        self.assertIsNone(main)
        self.assertEqual(len(parts), 2)
        main, again = round_comment.comment(copy.deepcopy(RECORD), texts, URLS[:2])
        self.assertEqual(again, parts)
        self.assertIn(texts[0], main)
        self.assertIn(texts[1], main)
        self.assertNotIn(texts[2], main)
        self.assertEqual("".join(parts).count("<details>"), 3)
        for index, part in enumerate(parts, start=1):
            with self.subTest(part=index):
                self.assertTrue(part.startswith(f"## Keel review round 2, reports part {index} of 2\n"))
                self.assertIsNone(review_panel.MARKER.search(part.split("\n", 1)[0]))
                self.assertLessEqual(len(part.encode("utf-8")), LIMIT)
        self.assertLessEqual(len(main.encode("utf-8")), LIMIT)
        self.assertIn(texts[2], "".join(parts))
        self.assertIn(texts[4], "".join(parts))
        comments = [{"author": {"login": "owner"}, "body": body} for body in parts + [main]]
        self.assertEqual(review_panel.round_of(comments, ["owner"]), (2, RECORD["head"]))

    def test_main_links_every_part(self):
        texts = [f"{index}" * 20_000 + "\n" for index in range(5)]
        main, _ = round_comment.comment(copy.deepcopy(RECORD), texts, URLS[:2])
        self.assertIn(f"- [Part 1 of 2]({URLS[0]}): invariants_lens, breaker.", main)
        self.assertIn(f"- [Part 2 of 2]({URLS[1]}): verifier.", main)

    def test_huge_report_is_split(self):
        huge = "".join(f"line {index}\n" for index in range(16_000))
        self.assertGreater(len(huge.encode("utf-8")), 130_000)
        texts = [huge] + reports_of(RECORD)[1:]
        main, parts = round_comment.comment(copy.deepcopy(RECORD), texts, URLS[:3])
        self.assertEqual(len(parts), 3)
        self.assertNotIn("<details>", main)
        chunks = [re.findall(r"\n(`{3,})\n(.*?)\1\n", part, re.S) for part in parts]
        first = "".join(text for part in chunks for fence, text in part[:1] if "line 0" in text or "line 1" in text)
        self.assertTrue(first)
        joined = "".join(text for part in chunks for _, text in part)
        self.assertTrue(joined.startswith(huge))
        self.assertIn("correctness · claude-opus-5-5 · effort high · 41250 tokens · head", parts[1])
        self.assertIn("(part 2 of 3 of this report)", parts[1])
        for part in parts:
            self.assertLessEqual(len(part.encode("utf-8")), LIMIT)

    def test_sizes_count_utf8_bytes(self):
        texts = ["é" * 15_000 + "\n"] * 5
        self.assertGreater(len(texts[0].encode("utf-8")), 2 * len(texts[0]) - 2)
        _, parts = round_comment.comment(copy.deepcopy(RECORD), texts)
        self.assertGreaterEqual(len(parts), 2)
        main, _ = round_comment.comment(copy.deepcopy(RECORD), texts, URLS[: len(parts)])
        for body in [main] + parts:
            self.assertLessEqual(len(body.encode("utf-8")), LIMIT)

    def test_split_never_exceeds_its_budget(self):
        for text, budget in (("ab\n\U0001F600\U0001F600", 7), ("x\n" + "\u00e9" * 50, 9), ("a" * 30, 4)):
            with self.subTest(text=text[:10], budget=budget):
                pieces = round_comment.split(text, budget)
                self.assertEqual("".join(pieces), text)
                for piece in pieces:
                    self.assertLessEqual(len(piece.encode("utf-8")), budget)

    def test_many_parts_stay_under_the_limit(self):
        one = record(agents=[RECORD["agents"][0]])
        one.pop("result")
        one = round_comment.finish(one)
        text = ("\n" + "a" * 59_500 + "\U0001F600") * 120
        _, parts = round_comment.comment(one, [text])
        self.assertGreater(len(parts), 100)
        for part in parts:
            self.assertLessEqual(len(part.encode("utf-8")), LIMIT)

    def test_long_summary_fields_are_refused(self):
        odd = record()
        odd["agents"][0]["effort"] = "&" * 12_000
        with self.assertRaises(round_comment.RecordError) as caught:
            round_comment.comment(odd, reports_of(odd))
        self.assertEqual(str(caught.exception), "agents[0]: seat, model_id, and effort are too long for a summary line")

    def test_oversized_verdict_fails(self):
        big = record()
        big["claims"][0]["text"] = "w" * 40_000
        with self.assertRaises(round_comment.RecordError) as caught:
            round_comment.comment(big, reports_of(big))
        self.assertEqual(str(caught.exception), "the verdict and record alone exceed 60000 bytes")

    def test_mechanical_comment(self):
        body = round_comment.mechanical("a" * 40, "b" * 40)
        self.assertEqual(body.split("\n", 1)[0], f"<!-- keel-review-mechanical head: {'a' * 40} from: {'b' * 40} -->")
        comments = [{"author": {"login": "owner"}, "body": body}]
        self.assertEqual(review_panel.round_of(comments, ["owner"]), (1, None))


class MainTest(unittest.TestCase):
    def run_main(self, *argv):
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            code = round_comment.main(list(argv))
        return code, out.getvalue(), err.getvalue()

    def write(self, directory, data):
        path = Path(directory) / "record.json"
        path.write_text(json.dumps(data), encoding="utf-8")
        return str(path)

    def test_validate_passes(self):
        self.assertEqual(self.run_main("validate", str(FIXTURES / "round-2.json")), (0, "", ""))

    def test_validate_names_the_field(self):
        with tempfile.TemporaryDirectory() as directory:
            code, out, err = self.run_main("validate", self.write(directory, record(head="abc")))
        self.assertEqual((code, out), (1, ""))
        self.assertEqual(err, "head: expected 40 lowercase hex characters, got 'abc'\n")

    def test_unreadable_record_exits_1(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "record.json"
            path.write_text("{", encoding="utf-8")
            code, _, err = self.run_main("validate", str(path))
            self.assertEqual(code, 1)
            self.assertTrue(err.startswith(f"{path}: "))
            code, _, err = self.run_main("validate", str(Path(directory) / "missing.json"))
            self.assertEqual(code, 1)

    def test_finish_writes_the_record(self):
        draft = record()
        del draft["result"]
        with tempfile.TemporaryDirectory() as directory:
            out_path = Path(directory) / "out" / "round.json"
            code, out, err = self.run_main("finish", self.write(directory, draft), "--out", str(out_path))
            self.assertEqual((code, out, err), (0, "", ""))
            self.assertEqual(json.loads(out_path.read_text(encoding="utf-8")), RECORD)

    def test_finish_writes_nothing_on_error(self):
        draft = record(head="abc")
        with tempfile.TemporaryDirectory() as directory:
            out_path = Path(directory) / "round.json"
            code, _, _ = self.run_main("finish", self.write(directory, draft), "--out", str(out_path))
            self.assertEqual(code, 1)
            self.assertFalse(out_path.exists())

    def test_render_subcommand_is_gone(self):
        commands = re.search(r"\{([a-z,]+)\}", self.run_help()).group(1).split(",")
        self.assertEqual(commands, ["validate", "finish", "comment", "mechanical"])
        with contextlib.redirect_stderr(io.StringIO()), self.assertRaises(SystemExit):
            round_comment.main(["render", str(FIXTURES / "round-2.json")])

    def run_help(self):
        """Return what --help prints."""
        out = io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.suppress(SystemExit):
            round_comment.main(["--help"])
        return out.getvalue()

    def reports(self, directory, texts):
        """Write one report file per text and return their paths."""
        paths = []
        for index, text in enumerate(texts):
            path = Path(directory) / f"report-{index}.md"
            path.write_text(text, encoding="utf-8")
            paths.append(str(path))
        return paths

    def comment_args(self, directory, texts, urls=()):
        """Return the argv of `comment` for the fixture record, these reports, and these part URLs."""
        argv = ["comment", str(FIXTURES / "round-2.json"), "--out-dir", str(Path(directory) / "out")]
        for path in self.reports(directory, texts):
            argv += ["--report", path]
        for url in urls:
            argv += ["--part-url", url]
        return argv

    def test_no_overflow_writes_main(self):
        with tempfile.TemporaryDirectory() as directory:
            code, out, err = self.run_main(*self.comment_args(directory, ["short\n"] * 5))
            written = sorted(path.name for path in (Path(directory) / "out").iterdir())
            self.assertEqual((code, err, written), (0, "", ["main.md"]))
            self.assertEqual(out, str(Path(directory) / "out" / "main.md") + "\n")

    def test_overflow_writes_parts_then_main(self):
        texts = ["z" * 20_000 + "\n"] * 5
        with tempfile.TemporaryDirectory() as directory:
            code, out, err = self.run_main(*self.comment_args(directory, texts))
            written = sorted(path.name for path in (Path(directory) / "out").iterdir())
            self.assertEqual((code, err, written), (0, "", ["part-1.md", "part-2.md"]))
            self.assertEqual(out.split(), [str(Path(directory) / "out" / name) for name in written])
            code, out, err = self.run_main(*self.comment_args(directory, texts, URLS[:2]))
            written = sorted(path.name for path in (Path(directory) / "out").iterdir())
            self.assertEqual((code, err, written), (0, "", ["main.md", "part-1.md", "part-2.md"]))

    def test_part_url_count_must_match(self):
        texts = ["z" * 20_000 + "\n"] * 5
        with tempfile.TemporaryDirectory() as directory:
            code, out, err = self.run_main(*self.comment_args(directory, texts, URLS[:1]))
            self.assertEqual((code, out, err), (1, "", "--part-url: expected 2 URLs, got 1\n"))
            self.assertFalse((Path(directory) / "out").exists())
            code, _, err = self.run_main(*self.comment_args(directory, ["short\n"] * 5, URLS[:1]))
            self.assertEqual((code, err), (1, "--part-url: expected 0 URLs, got 1\n"))

    def test_part_url_must_be_a_github_comment(self):
        texts = ["z" * 20_000 + "\n"] * 5
        for url in ("https://evil.example/x#issuecomment-1", "https://github.com/a/b/pull/1#issuecomment-1)](x", "javascript:x",
                    "https://github.com/" + "a" * 220 + "/b/pull/1#issuecomment-1",
                    "https://github.com/a/b/issues/1#issuecomment-1"):
            with self.subTest(url=url), tempfile.TemporaryDirectory() as directory:
                code, _, err = self.run_main(*self.comment_args(directory, texts, [URLS[0], url]))
                self.assertEqual(code, 1)
                self.assertTrue(err.startswith("--part-url: expected a GitHub comment URL"), err)

    def test_report_count_must_match_agents(self):
        with tempfile.TemporaryDirectory() as directory:
            code, _, err = self.run_main(*self.comment_args(directory, ["short\n"] * 4))
            self.assertEqual((code, err), (1, "--report: expected 5 reports, one per agent, got 4\n"))

    def test_mechanical_rejects_bad_hashes(self):
        good = "a" * 40
        for flag, value in (("--head", "a" * 39), ("--head", "A" * 40), ("--from", "g" * 40)):
            with self.subTest(flag=flag, value=value):
                argv = {"--head": good, "--from": good, flag: value}
                code, out, err = self.run_main("mechanical", "--head", argv["--head"], "--from", argv["--from"])
                self.assertEqual((code, out), (1, ""))
                self.assertEqual(err, f"{flag}: expected 40 lowercase hex characters\n")

    def test_mechanical_prints_the_comment(self):
        code, out, err = self.run_main("mechanical", "--head", "a" * 40, "--from", "b" * 40)
        self.assertEqual((code, err), (0, ""))
        self.assertEqual(out, round_comment.mechanical("a" * 40, "b" * 40))


class TrialTest(unittest.TestCase):
    TRIAL = {"commit": "b" * 40, "later_commits": ["c" * 40, "d" * 40]}

    def test_trial_is_rendered(self):
        text = round_comment.render(round_comment.finish(record(trial=self.TRIAL)))
        section = text[text.index("### Trial") : text.index("**Result:")]
        self.assertIn(f"The owner tried `{'b' * 40}`.", section)
        self.assertIn(f"Commits after it, which the trial did not cover: `{'c' * 40}`, `{'d' * 40}`.", section)
        none_after = round_comment.render(round_comment.finish(record(trial={**self.TRIAL, "later_commits": []})))
        self.assertIn("No commit came after it.", none_after)
        self.assertNotIn("### Trial", round_comment.render(round_comment.finish(record())))

    def test_trial_leaves_result_unchanged(self):
        self.assertEqual(round_comment.finish(record(trial=self.TRIAL))["result"], round_comment.finish(record())["result"])

    def test_bad_trial_hash_is_rejected(self):
        for trial, message in (
            ({"commit": "abc", "later_commits": []}, "trial.commit: expected 40 lowercase hex characters, got 'abc'"),
            ({"commit": "b" * 40}, "trial.later_commits: expected a list"),
            ({"commit": "b" * 40, "later_commits": ["x"]}, "trial.later_commits[0]: expected 40 lowercase hex characters, got 'x'"),
            ("b" * 40, "trial: expected an object"),
        ):
            with self.subTest(trial=trial):
                with self.assertRaises(round_comment.RecordError) as caught:
                    round_comment.finish(record(trial=trial))
                self.assertEqual(str(caught.exception), message)


if __name__ == "__main__":
    unittest.main()
