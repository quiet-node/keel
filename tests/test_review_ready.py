"""Tests for scripts/review_ready.py: whether a pull request is ready for a review round (SPEC 6.1)."""

import contextlib
import io
import json
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))

import review_ready  # noqa: E402

HEAD = "c" * 40
TRIED = "b" * 40
MERGE = "d" * 40
FIRST = "a" * 40
MAIN = "e" * 40

CONFIG = {
    "project": {"repo": "acme/app", "default_branch": "main", "owners": ["quiet-node"]},
    "tickets": {"types": {}, "milestones": [19]},
    "labels": {"owner_trial": "owner-trial"},
    "review": {"required_check": "required"},
}

# git rev-list --first-parent --parents <base>..<head>, newest first: HEAD, then a merge of
# the default branch, then the tried commit, then the first commit of the pull request.
COMMITS = [(HEAD, [MERGE]), (MERGE, [TRIED, MAIN]), (TRIED, [FIRST]), (FIRST, ["f" * 40])]


def run(status="completed", conclusion="success"):
    """Return the check runs of the head, as the GitHub API lists them, with one run."""
    return {"total_count": 1, "check_runs": [{"name": "required", "status": status, "conclusion": conclusion}]}


def comment(body, login="quiet-node"):
    """Return one pull request comment, as `gh pr view --json comments` lists it."""
    return {"author": {"login": login}, "body": body}


def ready(config=CONFIG, runs=None, ticket=19, link="Closes", labels=(), comments=(), commits=COMMITS):
    """Return what review_ready.ready gives for these inputs."""
    runs = (run() if runs is None else runs)["check_runs"]
    return review_ready.ready(config, runs, ticket, link, list(labels), list(comments), commits)


class ReadyTest(unittest.TestCase):
    def assertNotReady(self, message, **inputs):
        with self.assertRaises(review_ready.ReadyError) as caught:
            ready(**inputs)
        self.assertEqual(caught.exception.code, 1)
        self.assertEqual(str(caught.exception), message)

    def test_required_check_missing_is_an_error(self):
        config = {**CONFIG, "review": {}}
        with self.assertRaises(review_ready.ReadyError) as caught:
            ready(config=config, link="Part of")
        self.assertEqual(caught.exception.code, 2)
        self.assertIn("review.required_check", str(caught.exception))

    def test_check_not_green_is_not_ready(self):
        message = f"not ready: check 'required' is not green at {HEAD}"
        for runs in (
            {"total_count": 0, "check_runs": []},
            run(status="in_progress", conclusion=None),
            run(conclusion="failure"),
            run(conclusion="skipped"),
            {"check_runs": [run()["check_runs"][0], {"name": "required", "status": "completed", "conclusion": "failure"}]},
            {"check_runs": [{"name": "other", "status": "completed", "conclusion": "success"}]},
        ):
            with self.subTest(runs=runs):
                self.assertNotReady(message, runs=runs, link="Part of")

    def test_green_check_is_ready(self):
        self.assertEqual(ready(link="Part of"), {"trial": None})

    def test_milestone_without_trial_is_not_ready(self):
        self.assertNotReady("not ready: #19 needs the owner's trial of a commit of this pull request")

    def test_trial_label_without_trial_is_not_ready(self):
        self.assertNotReady(
            "not ready: #40 needs the owner's trial of a commit of this pull request", ticket=40, labels=["owner-trial"]
        )
        self.assertEqual(ready(ticket=40, labels=["bug"]), {"trial": None})

    def test_part_of_needs_no_trial(self):
        self.assertEqual(ready(link="Part of"), {"trial": None})
        self.assertEqual(ready(ticket=40, link="Part of", labels=["owner-trial"]), {"trial": None})

    def test_no_milestones_or_labels_configured_needs_no_trial(self):
        config = {key: value for key, value in CONFIG.items() if key not in ("tickets", "labels")}
        self.assertEqual(ready(config=config), {"trial": None})

    def test_trial_by_non_owner_is_ignored(self):
        self.assertNotReady(
            "not ready: #19 needs the owner's trial of a commit of this pull request",
            comments=[comment(f"Trial {TRIED}: tried it.", login="someone-else")],
        )

    def test_trial_marker_must_be_the_first_line(self):
        for body in (f"Looks good.\nTrial {TRIED}: tried it.", f"> Trial {TRIED}: tried it.", f"Trial {TRIED.upper()}: x"):
            with self.subTest(body=body):
                self.assertNotReady(
                    "not ready: #19 needs the owner's trial of a commit of this pull request", comments=[comment(body)]
                )

    def test_owner_login_ignores_case(self):
        result = ready(comments=[comment(f"Trial {TRIED}: tried it.", login="Quiet-Node")])
        self.assertEqual(result["trial"]["commit"], TRIED)

    def test_trial_of_commit_outside_pr_is_not_ready(self):
        self.assertNotReady(f"not ready: trial commit {MAIN} is not in this pull request", comments=[comment(f"Trial {MAIN}: x")])

    def test_last_trial_counts(self):
        comments = [comment(f"Trial {FIRST}: first try."), comment(f"Trial {TRIED}: second try.")]
        self.assertEqual(ready(comments=comments)["trial"]["commit"], TRIED)

    def test_later_commits_skip_merges(self):
        result = ready(comments=[comment(f"Trial {TRIED}: tried it.")])
        self.assertEqual(result, {"trial": {"commit": TRIED, "later_commits": [HEAD]}})
        result = ready(comments=[comment(f"Trial {FIRST}: tried it.")])
        self.assertEqual(result["trial"]["later_commits"], [TRIED, HEAD])
        result = ready(comments=[comment(f"Trial {HEAD}: tried it.")])
        self.assertEqual(result["trial"]["later_commits"], [])

    def test_later_commits_name_merges_of_other_branches(self):
        # The author merges a sibling branch after the trial: its commit X and the merge M2
        # are in <base>..<head>, so neither was tried, and both are named.
        sibling, merge = "1" * 40, "2" * 40
        commits = [(HEAD, [merge]), (merge, [TRIED, sibling]), (sibling, [FIRST]), (TRIED, [FIRST]), (FIRST, ["f" * 40])]
        result = ready(comments=[comment(f"Trial {TRIED}: tried it.")], commits=commits)
        self.assertEqual(result["trial"]["later_commits"], [sibling, merge, HEAD])

    def test_trial_of_a_merged_branch_commit_counts(self):
        sibling, merge = "1" * 40, "2" * 40
        commits = [(HEAD, [merge]), (merge, [TRIED, sibling]), (sibling, [FIRST]), (TRIED, [FIRST]), (FIRST, ["f" * 40])]
        result = ready(comments=[comment(f"Trial {merge}: tried it.")], commits=commits)
        self.assertEqual(result["trial"]["later_commits"], [HEAD])

    def test_no_trial_is_recorded_when_none_is_needed(self):
        self.assertEqual(ready(link="Part of", comments=[comment(f"Trial {TRIED}: tried it.")]), {"trial": None})


def main(*args):
    """Run review_ready.main; return its exit code, stdout, and stderr."""
    out, err = io.StringIO(), io.StringIO()
    with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
        code = review_ready.main(list(args))
    return code, out.getvalue(), err.getvalue()


CONFIG_TOML = """\
version = 1

[project]
repo = "acme/app"
default_branch = "main"
owners = ["quiet-node"]

[tickets]
milestones = [19]

[tickets.types]
feature = "feat"
bug = "fix"
docs = "docs"
tidy-up = "refactor"
rules = "chore"
test = "test"
perf = "perf"

[review]
required_check = "required"
"""


class MainTest(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.TemporaryDirectory()
        self.addCleanup(self.dir.cleanup)
        self.files = {
            "config": CONFIG_TOML,
            "runs": json.dumps(run()),
            "labels": json.dumps({"labels": [{"name": "bug"}]}),
            "comments": json.dumps({"comments": [comment(f"Trial {TRIED}: tried it.")]}),
            "commits": "".join(f"{commit} {' '.join(parents)}\n" for commit, parents in COMMITS),
        }

    def args(self, link="Closes"):
        """Write the input files and return the command-line arguments."""
        paths = {}
        for key, text in self.files.items():
            paths[key] = Path(self.dir.name) / key
            paths[key].write_text(text, encoding="utf-8")
        return [
            "--config", str(paths["config"]), "--check-runs-file", str(paths["runs"]), "--ticket", "19",
            "--link", link, "--labels-file", str(paths["labels"]), "--comments-file", str(paths["comments"]),
            "--commits-file", str(paths["commits"]),
        ]

    def test_ready_prints_the_trial(self):
        code, out, err = main(*self.args())
        self.assertEqual((code, err), (0, ""))
        self.assertEqual(json.loads(out), {"trial": {"commit": TRIED, "later_commits": [HEAD]}})

    def test_not_ready_exits_1(self):
        self.files["comments"] = json.dumps({"comments": []})
        code, out, err = main(*self.args())
        self.assertEqual((code, out), (1, ""))
        self.assertEqual(err, "not ready: #19 needs the owner's trial of a commit of this pull request\n")

    def test_bad_input_file_is_an_error(self):
        self.files["runs"] = "{}"
        args = self.args()
        code, out, err = main(*args)
        self.assertEqual((code, out), (2, ""))
        self.assertEqual(err, f'{args[3]}: expected {{"check_runs": [...]}}\n')
        for key, text in (("comments", "[]"), ("labels", "{"), ("labels", "[]"), ("commits", "")):
            with self.subTest(key=key, text=text):
                self.setUp()
                self.files[key] = text
                code, out, err = main(*self.args())
                self.assertEqual((code, out), (2, ""), err)
                self.assertIn(key, err)

    def test_missing_required_check_exits_2(self):
        self.files["config"] = CONFIG_TOML.replace('[review]\nrequired_check = "required"\n', "")
        code, out, err = main(*self.args("Part of"))
        self.assertEqual((code, out), (2, ""))
        self.assertIn("review.required_check", err)

    def test_link_is_closes_or_part_of(self):
        with contextlib.redirect_stderr(io.StringIO()), self.assertRaises(SystemExit):
            review_ready.main(self.args("Fixes"))


if __name__ == "__main__":
    unittest.main()
