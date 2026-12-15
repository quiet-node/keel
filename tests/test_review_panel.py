"""Tests for scripts/review_panel.py.

The config loader and glob matcher of #5 and the ticket section parser of #7
are used as they are.
"""

import contextlib
import io
import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))

import review_panel  # noqa: E402

HEAD_A = "a" * 40
HEAD_B = "b" * 40
HEAD_C = "c" * 40
GIT_ENV = {
    **os.environ,
    "GIT_CONFIG_GLOBAL": os.devnull,
    "GIT_CONFIG_SYSTEM": os.devnull,
    "GIT_AUTHOR_NAME": "Test",
    "GIT_AUTHOR_EMAIL": "test@example.com",
    "GIT_COMMITTER_NAME": "Test",
    "GIT_COMMITTER_EMAIL": "test@example.com",
}
EMPTY_REPO = None


def git(repo, *args):
    """Run git in repo with the machine's git configuration ignored; return stdout."""
    return subprocess.run(
        ["git", "-C", str(repo), *args], capture_output=True, text=True, check=True, env=GIT_ENV
    ).stdout.strip()


def setUpModule():
    """Build one git repository with one empty commit, which the command-line tests read links from."""
    global EMPTY_REPO
    tmp = tempfile.TemporaryDirectory()
    unittest.addModuleCleanup(tmp.cleanup)
    EMPTY_REPO = Path(tmp.name)
    git(EMPTY_REPO, "init", "-q", "-b", "main", "--template=")
    git(EMPTY_REPO, "commit", "-q", "--allow-empty", "-m", "base")


def config(**overrides):
    """Return a config with every review model set, updated by overrides."""
    base = {
        "project": {"repo": "acme/app", "default_branch": "main", "owners": ["owner"]},
        "paths": {
            "harness": [".github/**", "CLAUDE.md"],
            "tests": ["tests/**"],
            "docs": ["**/*.md"],
            "test_first": {"money": ["src/money.rs", "src/money/**"]},
            "risky": {"keys": ["src/keys.rs"]},
        },
        "commands": {},
        "review": {
            "round_cap": 3,
            "invariants_lens_text": "Can the change lose a record?",
            "models": {
                "reader": {"risky_or_test_first": "opus", "otherwise": "sonnet"},
                "breaker": {"risky_or_test_first": "opus", "otherwise": "sonnet"},
                "gate_weakening": "opus",
                "correctness": {"harness_or_test_first": "opus", "otherwise": "sonnet"},
                "tests_and_simplicity": "sonnet",
                "records": "sonnet",
                "invariants_lens": "opus",
            },
        },
    }
    for key, value in overrides.items():
        base[key] = {**base.get(key, {}), **value}
    return base


def plan(paths, cfg=None, ticket=None, security="no", comments=None, harness_exit=None, harness_printed=None, links=(), link_targets=()):
    """Build a plan with the default config.

    links are the changed symbolic link and submodule paths; link_targets the (link, target) pairs at base and head.
    """
    return review_panel.build_plan(
        cfg or config(), paths, ticket=ticket, security=security, comments=comments or [],
        harness_exit=harness_exit, harness_printed=harness_printed, links=set(links), link_targets=set(link_targets),
    )


def raw(paths, links=()):
    """Return the paths as `git diff -z --raw --no-renames` prints them; links are symbolic links at the head."""
    return "".join(
        f":{'000000' if path in links else '100644'} {'120000' if path in links else '100644'} 1111111 2222222 M\0{path}\0"
        for path in paths
    )


def seats(result):
    """Return the seat names of a plan, in order."""
    return [seat["seat"] for seat in result["seats"]]


def seat(result, name):
    """Return one seat of a plan by name."""
    return next(item for item in result["seats"] if item["seat"] == name)


def marker_comment(number, head, login="owner"):
    """Return a round comment in the shape of gh pr view --json comments."""
    body = f"<!-- keel-review-round: {number} head: {head} -->\n## Keel review round {number}\n"
    return {"author": {"login": login}, "body": body}


class PanelTest(unittest.TestCase):
    """Shared assertions of the panel tests."""

    def assert_error(self, code, message, call):
        with self.assertRaises(review_panel.PanelError) as raised:
            call()
        self.assertEqual((raised.exception.code, str(raised.exception)), (code, message))


class ClassTest(PanelTest):
    def test_docs(self):
        self.assertEqual(review_panel.classes_of(config(), ["README.md"], None), {"docs"})

    def test_harness_beats_docs(self):
        self.assertEqual(review_panel.classes_of(config(), ["CLAUDE.md"], None), {"rules"})

    def test_workflow_is_rules(self):
        self.assertEqual(
            review_panel.classes_of(config(), [".github/workflows/ci.yml"], None), {"rules"}
        )

    def test_code(self):
        self.assertEqual(review_panel.classes_of(config(), ["src/a.rs"], None), {"code"})

    def test_keel_config_is_always_rules(self):
        cfg = config(paths={"harness": []})
        self.assertEqual(review_panel.classes_of(cfg, [".claude/keel.toml"], None), {"rules"})

    def test_test_paths_are_code(self):
        self.assertEqual(review_panel.classes_of(config(), ["tests/a.rs"], None), {"code"})

    def test_harness_beats_tests(self):
        cfg = config(paths={"tests": ["tests/**", ".github/**"]})
        self.assertEqual(review_panel.classes_of(cfg, [".github/workflows/ci.yml"], None), {"rules"})

    def test_tests_beat_docs(self):
        self.assertEqual(review_panel.classes_of(config(), ["tests/README.md"], None), {"code"})

    def test_test_first_by_path(self):
        self.assertEqual(
            review_panel.classes_of(config(), ["src/money.rs"], None), {"code", "test-first"}
        )

    def test_test_first_by_ticket(self):
        ticket = "## Goal\n\nX.\n\n## Test first\n\nYes for the parser.\n\n## Out of scope\n\nNone.\n"
        self.assertEqual(
            review_panel.classes_of(config(), ["src/a.rs"], ticket), {"code", "test-first"}
        )

    def test_ticket_that_says_no_adds_nothing(self):
        ticket = "## Test first\n\nNo: a rename. Yes would be wrong.\n"
        self.assertEqual(review_panel.classes_of(config(), ["src/a.rs"], ticket), {"code"})

    def harness_cfg(self):
        return config(paths={"harness_check_command": "python3 .github/scripts/harness_paths.py {base} {head}"})

    def test_harness_check_that_printed_a_path_adds_rules(self):
        for code in (0, 1):
            result = plan(["src/a.rs"], cfg=self.harness_cfg(), harness_exit=code, harness_printed=["CLAUDE.md"])
            self.assertEqual(result["classes"], ["code", "rules"])
            self.assertIn("gate_weakening", seats(result))
            self.assertNotIn("rules_reason", result)

    def test_harness_check_that_could_not_run_adds_rules_with_reason(self):
        for printed in (None, [], ["CLAUDE.md"]):
            result = plan(["src/a.rs"], cfg=self.harness_cfg(), harness_exit=2, harness_printed=printed)
            self.assertEqual(result["classes"], ["code", "rules"])
            self.assertIn("gate_weakening", seats(result))
            self.assertEqual(
                result["rules_reason"],
                "the harness check exited 2 (could not run), so the change is treated as touching a harness path",
            )

    def test_mixed_harness_check_with_no_paths_adds_rules_with_reason(self):
        result = plan(["src/a.rs"], cfg=self.harness_cfg(), harness_exit=1, harness_printed=[])
        self.assertEqual(result["classes"], ["code", "rules"])
        self.assertEqual(
            result["rules_reason"],
            "the harness check exited 1 (mixed) but printed no harness path, so the change is treated as touching one",
        )

    def test_harness_check_with_no_harness_paths_adds_no_rules(self):
        result = plan(["src/a.rs"], cfg=self.harness_cfg(), harness_exit=0, harness_printed=[])
        self.assertEqual(result["classes"], ["code"])
        self.assertNotIn("gate_weakening", seats(result))
        self.assertNotIn("rules_reason", result)

    def test_harness_check_needs_its_exit_code(self):
        self.assert_error(
            2,
            "paths.harness_check_command: set, so its exit code is required",
            lambda: plan(["src/a.rs"], cfg=self.harness_cfg(), harness_printed=[]),
        )
        self.assert_error(
            2,
            "harness check exit code: expected 0, 1, or 2, got 3",
            lambda: plan(["src/a.rs"], cfg=self.harness_cfg(), harness_exit=3, harness_printed=[]),
        )

    def test_harness_check_that_ran_needs_its_output(self):
        for code in (0, 1):
            self.assert_error(
                2,
                f"paths.harness_check_command: exited {code}, so the paths it printed are required",
                lambda: plan(["src/a.rs"], cfg=self.harness_cfg(), harness_exit=code),
            )

    def test_mixed_paths_give_every_class(self):
        self.assertEqual(
            review_panel.classes_of(config(), ["README.md", "src/a.rs", "CLAUDE.md"], None),
            {"docs", "code", "rules"},
        )


class HarnessCommandTest(PanelTest):
    def harness_cfg(self):
        return config(paths={"harness_check_command": "python3 .github/scripts/harness_paths.py {base} {head}"})

    def test_printed_path_is_classed_as_harness_only(self):
        result = plan(["Cargo.toml"], cfg=self.harness_cfg(), harness_exit=0, harness_printed=["Cargo.toml"])
        self.assertEqual(result["classes"], ["rules"])
        self.assertNotIn("tests_and_simplicity", seats(result))

    def test_printed_path_keeps_other_paths_classes(self):
        result = plan(
            ["Cargo.toml", "src/a.rs"], cfg=self.harness_cfg(), harness_exit=1, harness_printed=["Cargo.toml"]
        )
        self.assertEqual(result["classes"], ["code", "rules"])
        result = plan(
            ["Cargo.toml", "README.md"], cfg=self.harness_cfg(), harness_exit=1, harness_printed=["Cargo.toml"]
        )
        self.assertEqual(result["classes"], ["docs", "rules"])

    def test_printed_path_still_adds_test_first(self):
        result = plan(["src/money.rs"], cfg=self.harness_cfg(), harness_exit=0, harness_printed=["src/money.rs"])
        self.assertEqual(result["classes"], ["test-first", "rules"])

    def test_printed_docs_path_is_not_docs(self):
        result = plan(["docs/x.md"], cfg=self.harness_cfg(), harness_exit=0, harness_printed=["docs/x.md"])
        self.assertEqual(result["classes"], ["rules"])

    def test_output_of_a_failed_run_never_classes_a_path(self):
        result = plan(["src/a.rs"], cfg=self.harness_cfg(), harness_exit=2, harness_printed=["src/a.rs"])
        self.assertEqual(result["classes"], ["code", "rules"])


class SymlinkTest(PanelTest):
    def test_symlink_is_classed_as_harness(self):
        result = plan(["docs/x.md", "src/a.rs"], links=["docs/x.md"])
        self.assertEqual(result["classes"], ["code", "rules"])
        self.assertIn("gate_weakening", seats(result))

    def test_config_case_variant_with_check_command(self):
        cfg = config(paths={"harness_check_command": "check {base} {head}"})
        result = plan([".Claude/Keel.toml", "src/a.rs"], cfg=cfg, harness_exit=0, harness_printed=[])
        self.assertEqual(result["classes"], ["code", "rules"])

    def test_submodule_is_classed_as_harness(self):
        result = plan(["vendor/x", "src/a.rs"], links=["vendor/x"])
        self.assertEqual(result["classes"], ["code", "rules"])

    def test_target_of_a_harness_link_is_harness(self):
        result = plan(["AGENTS.md", "src/a.rs"], link_targets=[("CLAUDE.md", "AGENTS.md")])
        self.assertEqual(result["classes"], ["code", "rules"])
        result = plan(["ci/workflows/x.yml"], link_targets=[(".github", "ci")])
        self.assertEqual(result["classes"], ["rules"])

    def test_target_of_a_link_named_by_a_folder_glob_is_harness(self):
        cfg = config(paths={"harness": ["hooks/*"]})
        result = plan(["scripts/lib/x.sh", "src/a.rs"], cfg=cfg, link_targets=[("hooks/lib", "scripts/lib")])
        self.assertEqual(result["classes"], ["code", "rules"])

    def test_too_many_names_through_links_exits_2(self):
        with self.assertRaises(review_panel.PanelError) as raised:
            plan(["src/a.rs"], link_targets=[("docs/x", "."), ("docs/y", ".")])
        self.assertEqual(raised.exception.code, 2)
        self.assertIn("names through symbolic links", str(raised.exception))

    def test_target_of_a_plain_link_keeps_its_class(self):
        result = plan(["README.md"], link_targets=[("docs/x.md", "README.md")])
        self.assertEqual(result["classes"], ["docs"])

    def test_target_of_a_printed_link_is_harness(self):
        cfg = config(paths={"harness_check_command": "check {base} {head}"})
        result = plan(
            ["tools/gate.py"], cfg=cfg, harness_exit=0, harness_printed=["bin/gate"],
            link_targets=[("bin/gate", "tools/gate.py")],
        )
        self.assertEqual(result["classes"], ["rules"])

    def test_symlink_is_harness_with_check_command(self):
        cfg = config(paths={"harness_check_command": "check {base} {head}"})
        result = plan(["docs/x.md"], cfg=cfg, harness_exit=0, harness_printed=[], links=["docs/x.md"])
        self.assertEqual(result["classes"], ["rules"])

    def test_case_variant_of_a_harness_path_is_rules(self):
        self.assertEqual(review_panel.classes_of(config(), ["claude.md"], None), {"rules"})
        self.assertEqual(review_panel.classes_of(config(), [".Claude/keel.toml"], None), {"rules"})


class InterimPanelTest(PanelTest):
    def test_docs(self):
        self.assertEqual(seats(plan(["README.md"])), ["records", "verifier"])

    def test_code(self):
        self.assertEqual(
            seats(plan(["src/a.rs"])), ["correctness", "tests_and_simplicity", "verifier"]
        )

    def test_rules(self):
        self.assertEqual(
            seats(plan([".github/workflows/ci.yml"])), ["gate_weakening", "correctness", "verifier"]
        )

    def test_code_test_first(self):
        self.assertEqual(
            seats(plan(["src/money.rs"])),
            ["correctness", "tests_and_simplicity", "invariants_lens", "breaker", "verifier"],
        )

    def test_code_and_rules_union_has_correctness_once(self):
        self.assertEqual(
            seats(plan(["src/a.rs", "CLAUDE.md"])),
            ["gate_weakening", "correctness", "tests_and_simplicity", "verifier"],
        )


class CandidatePanelTest(PanelTest):
    def candidate(self):
        return config(review={**config()["review"], "panel": "candidate"})

    def test_code(self):
        self.assertEqual(seats(plan(["src/a.rs"], self.candidate())), ["reader", "breaker", "verifier"])

    def test_code_test_first_folds_invariants_into_breaker(self):
        self.assertEqual(
            seats(plan(["src/money.rs"], self.candidate())), ["reader", "breaker", "verifier"]
        )

    def test_docs_unchanged(self):
        self.assertEqual(seats(plan(["README.md"], self.candidate())), ["records", "verifier"])

    def test_rules_unchanged(self):
        self.assertEqual(
            seats(plan(["CLAUDE.md"], self.candidate())), ["gate_weakening", "correctness", "verifier"]
        )


class PanelSelectTest(PanelTest):
    def test_default_interim(self):
        result = plan(["src/a.rs"])
        self.assertEqual(result["panel"], "interim")
        self.assertNotIn("reader", seats(result))

    def test_candidate_selected(self):
        cfg = config(review={**config()["review"], "panel": "candidate"})
        self.assertEqual(plan(["src/a.rs"], cfg)["panel"], "candidate")

    def test_unknown_value_rejected(self):
        cfg = config(review={**config()["review"], "panel": "both"})
        self.assert_error(
            2,
            "review.panel: expected 'interim' or 'candidate', got 'both'",
            lambda: plan(["src/a.rs"], cfg),
        )


class ModelTest(PanelTest):
    def test_verifier_always_opus(self):
        models = {**config()["review"]["models"], "verifier": "sonnet"}
        cfg = config(review={**config()["review"], "models": models})
        self.assertEqual(seat(plan(["README.md"], cfg), "verifier")["model"], "opus")

    def test_reader_model_by_risk(self):
        cfg = config(review={**config()["review"], "panel": "candidate"})
        self.assertEqual(seat(plan(["src/a.rs"], cfg), "reader")["model"], "sonnet")
        self.assertEqual(seat(plan(["src/keys.rs"], cfg), "reader")["model"], "opus")
        self.assertEqual(seat(plan(["src/money.rs"], cfg), "reader")["model"], "opus")
        self.assertEqual(seat(plan(["src/keys.rs"], cfg), "breaker")["model"], "opus")
        self.assertEqual(seat(plan(["src/a.rs", "src/keys.rs"], cfg), "reader")["model"], "opus")

    def test_correctness_model_by_class(self):
        self.assertEqual(seat(plan(["src/a.rs"]), "correctness")["model"], "sonnet")
        self.assertEqual(seat(plan(["CLAUDE.md"]), "correctness")["model"], "opus")
        self.assertEqual(seat(plan(["src/money.rs"]), "correctness")["model"], "opus")

    def test_plain_seats_take_their_entry(self):
        result = plan(["src/money.rs", "CLAUDE.md"])
        self.assertEqual(seat(result, "tests_and_simplicity")["model"], "sonnet")
        self.assertEqual(seat(result, "invariants_lens")["model"], "opus")
        self.assertEqual(seat(result, "gate_weakening")["model"], "opus")

    def test_missing_model_is_an_error(self):
        models = dict(config()["review"]["models"])
        del models["records"]
        cfg = config(review={**config()["review"], "models": models})
        self.assert_error(
            2, "no model configured for seat 'records'", lambda: plan(["README.md"], cfg)
        )

    def test_empty_model_is_an_error(self):
        models = {**config()["review"]["models"], "records": ""}
        cfg = config(review={**config()["review"], "models": models})
        self.assert_error(
            2, "no model configured for seat 'records'", lambda: plan(["README.md"], cfg)
        )

    def test_missing_conditional_model_is_an_error(self):
        models = {**config()["review"]["models"], "correctness": {"otherwise": "sonnet"}}
        cfg = config(review={**config()["review"], "models": models})
        self.assert_error(
            2, "no model configured for seat 'correctness'", lambda: plan(["CLAUDE.md"], cfg)
        )

    def test_every_seat_has_a_model(self):
        for paths in (["README.md"], ["src/money.rs", "CLAUDE.md"], ["src/keys.rs"]):
            for item in plan(paths)["seats"]:
                self.assertTrue(item["model"], item)


class SecurityTest(PanelTest):
    def test_risky_path(self):
        self.assertEqual(plan(["src/keys.rs"])["security_review"], {"model": "opus"})
        self.assertEqual(plan(["src/a.rs", "src/keys.rs"])["security_review"], {"model": "opus"})

    def test_marked_sensitive(self):
        self.assertEqual(plan(["src/a.rs"], security="yes")["security_review"], {"model": "opus"})

    def test_unknown_runs(self):
        self.assertEqual(
            plan(["src/a.rs"], security="unknown")["security_review"], {"model": "opus"}
        )

    def test_not_needed(self):
        self.assertNotIn("security_review", plan(["src/a.rs"], security="no"))

    def test_bad_input_rejected(self):
        self.assert_error(
            2,
            "security: expected 'yes', 'no', or 'unknown', got 'maybe'",
            lambda: plan(["src/a.rs"], security="maybe"),
        )


class MutationTest(PanelTest):
    def test_breaker_gets_survivors_when_configured(self):
        cfg = config(commands={"mutation": "cargo mutants --in-diff {diff_file}"})
        self.assertIn("mutation_survivors", seat(plan(["src/money.rs"], cfg), "breaker")["inputs"])

    def test_breaker_without_mutation_command(self):
        self.assertNotIn("mutation_survivors", seat(plan(["src/money.rs"]), "breaker")["inputs"])

    def test_no_other_seat_gets_survivors(self):
        cfg = config(commands={"mutation": "cargo mutants"})
        for item in plan(["src/money.rs"], cfg)["seats"]:
            if item["seat"] != "breaker":
                self.assertNotIn("mutation_survivors", item["inputs"])


class RoundTest(PanelTest):
    def test_first_round(self):
        result = plan(["src/a.rs"])
        self.assertEqual((result["round"], result["scope"]), (1, "whole_pr"))
        self.assertNotIn("since", result)

    def test_later_rounds_read_fix_commits(self):
        result = plan(["src/a.rs"], comments=[marker_comment(1, HEAD_A)])
        self.assertEqual((result["round"], result["scope"], result["since"]), (2, "fix_commits", HEAD_A))
        result = plan(
            ["src/a.rs"],
            comments=[marker_comment(1, HEAD_A), {"author": {"login": "x"}, "body": "ok"},
                      marker_comment(2, HEAD_B)],
        )
        self.assertEqual((result["round"], result["scope"], result["since"]), (3, "fix_commits", HEAD_B))

    def test_round_after_cap_is_planned(self):
        comments = [marker_comment(1, HEAD_A), marker_comment(2, HEAD_B), marker_comment(3, HEAD_C)]
        result = plan(["src/a.rs"], comments=comments)
        self.assertEqual((result["round"], result["scope"], result["since"]), (4, "fix_commits", HEAD_C))
        cfg = config(review={**config()["review"], "round_cap": 1})
        self.assertEqual(plan(["src/a.rs"], cfg, comments=[marker_comment(1, HEAD_A)])["round"], 2)

    def test_no_round_after_split_or_redesign(self):
        split = marker_comment(3, HEAD_C)
        split["body"] += "\n### Result\n\n**Split or redesign.**\n"
        comments = [marker_comment(1, HEAD_A), marker_comment(2, HEAD_B), split]
        self.assert_error(
            2,
            "round 3 recorded split or redesign: run no further round; split or redesign the pull request",
            lambda: plan(["src/a.rs"], comments=comments),
        )
        lock_format = marker_comment(3, HEAD_C)
        lock_format["body"] += "\n**Result: Split or redesign.**\n"
        self.assert_error(
            2,
            "round 3 recorded split or redesign: run no further round; split or redesign the pull request",
            lambda: plan(["src/a.rs"], comments=[marker_comment(1, HEAD_A), lock_format]),
        )

    def test_quoted_split_result_from_a_stranger_does_not_stop_rounds(self):
        stranger = marker_comment(2, HEAD_B, login="stranger")
        stranger["body"] += "\n**Split or redesign.**\n"
        clean = marker_comment(3, HEAD_C)
        clean["body"] += "\n### Result\n\n**Clean.**\n\n> **Split or redesign.**\n"
        result = plan(["src/a.rs"], comments=[marker_comment(1, HEAD_A), stranger, marker_comment(2, HEAD_B), clean])
        self.assertEqual(result["round"], 4)

    def test_owner_login_ignores_case(self):
        cfg = config(project={"owners": ["Quiet-Node"]})
        comments = [marker_comment(n, HEAD_A, login="quiet-node") for n in (1, 2)]
        self.assertEqual(plan(["src/a.rs"], cfg=cfg, comments=comments)["round"], 3)
        comments.append(marker_comment(3, HEAD_A, login="QUIET-NODE"))
        self.assertEqual(plan(["src/a.rs"], cfg=cfg, comments=comments)["round"], 4)

    def test_login_that_only_starts_with_an_owner_is_ignored(self):
        cfg = config(project={"owners": ["quiet-node"]})
        result = plan(["src/a.rs"], cfg=cfg, comments=[marker_comment(1, HEAD_A, login="quiet-node-evil")])
        self.assertEqual(result["round"], 1)

    def test_marker_from_non_owner_is_ignored(self):
        result = plan(["src/a.rs"], comments=[marker_comment(1, HEAD_A, login="stranger")])
        self.assertEqual(result["round"], 1)

    def test_no_owners_is_an_error(self):
        cfg = config()
        cfg["project"]["owners"] = []
        self.assert_error(
            2,
            "project.owners: required to count round markers",
            lambda: plan(["src/a.rs"], cfg, comments=[marker_comment(1, HEAD_A)]),
        )

    def test_marker_not_on_first_line_is_ignored(self):
        quoted = {"author": {"login": "owner"}, "body": "> " + marker_comment(1, HEAD_A)["body"]}
        self.assertEqual(plan(["src/a.rs"], comments=[quoted])["round"], 1)

    def test_marker_with_short_hash_is_ignored(self):
        short = {"author": {"login": "owner"}, "body": "<!-- keel-review-round: 1 head: abc123 -->"}
        self.assertEqual(plan(["src/a.rs"], comments=[short])["round"], 1)


class PlanOutputTest(PanelTest):
    def test_json_shape(self):
        result = json.loads(json.dumps(plan(["src/money.rs"], security="no")))
        self.assertEqual(
            set(result), {"round", "scope", "classes", "panel", "seats"}
        )
        self.assertEqual(result["classes"], ["code", "test-first"])
        for item in result["seats"]:
            self.assertEqual(item["prompt"], f"prompts/{item['seat']}.md")
            self.assertIsInstance(item["model"], str)
            self.assertIsInstance(item["inputs"], list)
        self.assertEqual(
            seat(result, "invariants_lens")["lens_text"], "Can the change lose a record?"
        )
        self.assertNotIn("lens_text", seat(result, "correctness"))
        self.assertIn("claims", seat(result, "verifier")["inputs"])
        self.assertIn("invariants", seat(result, "invariants_lens")["inputs"])
        for item in result["seats"]:
            self.assertIn("single_source_rules", item["inputs"])

    def test_invariants_seat_needs_lens_text(self):
        cfg = config()
        del cfg["review"]["invariants_lens_text"]
        self.assert_error(
            2,
            "review.invariants_lens_text: required for seat 'invariants_lens'",
            lambda: plan(["src/money.rs"], cfg),
        )

    def test_no_changed_paths_is_an_error(self):
        self.assert_error(2, "no changed paths", lambda: plan([]))


class MainTest(PanelTest):
    def run_main(self, toml, paths, ticket=None, comments=None, security="no", harness_output=None, harness_exit=None, links=()):
        with tempfile.TemporaryDirectory() as tmp:
            tmp = Path(tmp)
            (tmp / "keel.toml").write_text(toml, encoding="utf-8")
            (tmp / "paths").write_text(raw(paths, links), encoding="utf-8")
            argv = ["--config", str(tmp / "keel.toml"), "--paths-file", str(tmp / "paths"),
                    "--repo-dir", str(EMPTY_REPO), "--base", "HEAD", "--head", "HEAD",
                    "--security", security]
            if harness_output is not None:
                (tmp / "harness").write_text(harness_output, encoding="utf-8")
                argv += ["--harness-paths-file", str(tmp / "harness")]
            if harness_exit is not None:
                argv += ["--harness-exit", str(harness_exit)]
            if ticket is not None:
                (tmp / "ticket.md").write_text(ticket, encoding="utf-8")
                argv += ["--ticket-file", str(tmp / "ticket.md")]
            if comments is not None:
                (tmp / "comments.json").write_text(json.dumps({"comments": comments}), encoding="utf-8")
                argv += ["--comments-file", str(tmp / "comments.json")]
            out, err = io.StringIO(), io.StringIO()
            with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
                code = review_panel.main(argv)
            return code, out.getvalue(), err.getvalue()

    TOML = """\
version = 1

[project]
repo = "acme/app"
default_branch = "main"
owners = ["owner"]

[paths]
docs = ["**/*.md"]

[review.models]
records = "sonnet"
correctness = { otherwise = "sonnet" }
tests_and_simplicity = "sonnet"
"""

    HARNESS_TOML = TOML.replace(
        "[paths]\n", '[paths]\nharness_check_command = "check {base} {head}"\n'
    ).replace(
        'correctness = { otherwise = "sonnet" }\n',
        'correctness = { harness_or_test_first = "opus", otherwise = "sonnet" }\ngate_weakening = "opus"\n',
    )

    def harness_plan(self, paths, harness_output, harness_exit):
        code, out, err = self.run_main(self.HARNESS_TOML, paths, harness_output=harness_output, harness_exit=harness_exit)
        self.assertEqual((code, err), (0, ""), out)
        return json.loads(out)

    def test_harness_exit_2_ignores_what_it_printed(self):
        result = self.harness_plan(["src/a.rs"], "::error::x\n", 2)
        self.assertEqual(result["classes"], ["code", "rules"])
        self.assertIn("exited 2 (could not run)", result["rules_reason"])

    def test_harness_exit_2_needs_no_output_file(self):
        result = self.harness_plan(["src/a.rs"], None, 2)
        self.assertEqual(result["classes"], ["code", "rules"])
        self.assertIn("exited 2 (could not run)", result["rules_reason"])

    def test_renamed_harness_path_is_rules(self):
        result = self.harness_plan(["src/notes.txt"], "CLAUDE.md\0", 1)
        self.assertEqual(result["classes"], ["code", "rules"])
        self.assertNotIn("rules_reason", result)

    def test_lone_printed_path_without_nul_is_rules(self):
        result = self.harness_plan(["CLAUDE.md"], "CLAUDE.md", 0)
        self.assertEqual(result["classes"], ["rules"])
        self.assertNotIn("rules_reason", result)

    def test_empty_harness_output_with_exit_0_adds_no_rules(self):
        result = self.harness_plan(["src/a.rs"], "", 0)
        self.assertEqual(result["classes"], ["code"])
        self.assertNotIn("rules_reason", result)

    def test_harness_exit_0_or_1_needs_the_output_file(self):
        code, out, err = self.run_main(self.HARNESS_TOML, ["src/a.rs"], harness_exit=1)
        self.assertEqual((code, err), (2, "paths.harness_check_command: exited 1, so the paths it printed are required\n"))

    def test_paths_file_help_asks_for_no_renames(self):
        out = io.StringIO()
        with mock.patch.dict(os.environ, {"COLUMNS": "400"}), contextlib.redirect_stdout(out), self.assertRaises(SystemExit):
            review_panel.main(["--help"])
        self.assertIn("git diff -z --raw --no-renames", " ".join(out.getvalue().split()))

    def test_paths_file_is_nul_separated(self):
        code, out, err = self.run_main(self.TOML, ["docs/a\nb.md"])
        self.assertEqual((code, err), (0, ""))
        self.assertEqual(json.loads(out)["classes"], ["docs"])

    def test_unparsable_raw_record_exits_2(self):
        with tempfile.TemporaryDirectory() as tmp:
            listed = Path(tmp) / "paths"
            for text in ("README.md\nsrc/a.rs\n", "README.md\0src/a.rs\0"):
                listed.write_text(text, encoding="utf-8")
                with self.subTest(text=text), self.assertRaises(review_panel.PanelError) as caught:
                    review_panel.read_paths(str(listed))
                self.assertEqual(caught.exception.code, 2)
                self.assertTrue(
                    str(caught.exception).startswith(f"{listed}: expected `git diff -z --raw --no-renames` output: "),
                    str(caught.exception),
                )

    def test_path_files_keep_every_character(self):
        with tempfile.TemporaryDirectory() as tmp:
            listed = Path(tmp) / "paths"
            listed.write_bytes(raw(["docs/a\rb.md", "src/c\r\nd.rs"]).encode())
            self.assertEqual(review_panel.read_paths(str(listed)), (["docs/a\rb.md", "src/c\r\nd.rs"], set()))
            listed.write_bytes(b"")
            self.assertEqual(review_panel.read_paths(str(listed)), ([], set()))

    def test_symlink_in_the_paths_file_is_rules(self):
        code, out, err = self.run_main(self.HARNESS_TOML, ["docs/x.md"], harness_output="", harness_exit=0, links=["docs/x.md"])
        self.assertEqual((code, err), (0, ""))
        self.assertEqual(json.loads(out)["classes"], ["rules"])

    def test_target_of_a_harness_link_is_rules(self):
        with tempfile.TemporaryDirectory() as tmp:
            repo, tmp = Path(tmp) / "repo", Path(tmp)
            git(tmp, "init", "-q", "-b", "main", "--template=", str(repo))
            (repo / "AGENTS.md").write_text("a\n", encoding="utf-8")
            (repo / "CLAUDE.md").symlink_to("AGENTS.md")
            git(repo, "add", "-A")
            git(repo, "commit", "-q", "-m", "base")
            base = git(repo, "rev-parse", "HEAD")
            (repo / "AGENTS.md").write_text("b\n", encoding="utf-8")
            (repo / "src").mkdir()
            (repo / "src" / "a.rs").write_text("x\n", encoding="utf-8")
            git(repo, "add", "-A")
            git(repo, "commit", "-q", "-m", "head")
            head = git(repo, "rev-parse", "HEAD")
            (tmp / "keel.toml").write_text(self.TOML.replace("[paths]\n", '[paths]\nharness = ["CLAUDE.md"]\n'), encoding="utf-8")
            (tmp / "paths").write_text(git(repo, "diff", "-z", "--raw", "--no-renames", f"{base}...{head}"), encoding="utf-8")
            argv = ["--config", str(tmp / "keel.toml"), "--paths-file", str(tmp / "paths"), "--security", "no",
                    "--repo-dir", str(repo), "--base", base, "--head", head]
            out, err = io.StringIO(), io.StringIO()
            with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
                code = review_panel.main(argv)
        self.assertEqual((code, err.getvalue()), (2, "no model configured for seat 'gate_weakening'\n"))

    def test_unknown_revision_exits_2(self):
        with tempfile.TemporaryDirectory() as tmp:
            tmp = Path(tmp)
            (tmp / "keel.toml").write_text(self.TOML, encoding="utf-8")
            (tmp / "paths").write_text(raw(["README.md"]), encoding="utf-8")
            argv = ["--config", str(tmp / "keel.toml"), "--paths-file", str(tmp / "paths"), "--security", "no",
                    "--repo-dir", str(EMPTY_REPO), "--base", "HEAD", "--head", "no-such-rev"]
            out, err = io.StringIO(), io.StringIO()
            with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
                code = review_panel.main(argv)
        self.assertEqual((code, out.getvalue()), (2, ""))
        self.assertIn("no-such-rev", err.getvalue())

    def test_removed_symlink_is_classed_as_harness(self):
        with tempfile.TemporaryDirectory() as tmp:
            listed = Path(tmp) / "paths"
            listed.write_text(":120000 000000 1111111 0000000 D\0docs/x.md\0", encoding="utf-8")
            self.assertEqual(review_panel.read_paths(str(listed)), (["docs/x.md"], {"docs/x.md"}))

    def test_prints_the_plan(self):
        code, out, err = self.run_main(self.TOML, ["README.md"])
        self.assertEqual((code, err), (0, ""))
        self.assertEqual(seats(json.loads(out)), ["records", "verifier"])

    def test_reads_the_ticket(self):
        code, out, err = self.run_main(self.TOML, ["src/a.rs"], ticket="## Test first\n\nYes.\n")
        self.assertEqual((code, out), (2, ""))
        self.assertEqual(err, "no model configured for seat 'correctness'\n")

    def test_reads_the_comments(self):
        code, out, err = self.run_main(
            self.TOML, ["src/a.rs"], comments=[marker_comment(1, HEAD_A)]
        )
        self.assertEqual((code, err), (0, ""))
        self.assertEqual(json.loads(out)["since"], HEAD_A)

    def test_config_error_exits_2(self):
        toml = self.TOML.replace("[review.models]", '[review]\npanel = "both"\n\n[review.models]')
        code, out, err = self.run_main(toml, ["src/a.rs"])
        self.assertEqual((code, out), (2, ""))
        self.assertEqual(err, "review.panel: expected 'interim' or 'candidate', got 'both'\n")

    def test_round_after_cap_exits_0(self):
        comments = [marker_comment(n, HEAD_A) for n in (1, 2, 3)]
        code, out, err = self.run_main(self.TOML, ["src/a.rs"], comments=comments)
        self.assertEqual((code, err), (0, ""))
        self.assertEqual(json.loads(out)["round"], 4)


if __name__ == "__main__":
    unittest.main()
