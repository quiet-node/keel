"""Tests for scripts/round_comment.py: the round record, its result, and its comment."""

import contextlib
import copy
import io
import json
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
            "**Waiting on an owner choice.**",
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
        self.assertTrue(body.endswith("### Result\n\n**Not clean.**\n"))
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

    def test_render_prints_the_comment(self):
        code, out, err = self.run_main("render", str(FIXTURES / "round-2.json"))
        self.assertEqual((code, err), (0, ""))
        self.assertEqual(out, (FIXTURES / "round-2.md").read_text(encoding="utf-8"))


class TrialTest(unittest.TestCase):
    TRIAL = {"commit": "b" * 40, "later_commits": ["c" * 40, "d" * 40]}

    def test_trial_is_rendered(self):
        text = round_comment.render(round_comment.finish(record(trial=self.TRIAL)))
        section = text[text.index("### Trial") : text.index("### Result")]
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
