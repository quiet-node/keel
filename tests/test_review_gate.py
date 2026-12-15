"""Tests for scripts/review_gate.py: the keel/review status of a pull request's head (SPEC sections 6.1 and 9)."""

import contextlib
import io
import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))

import review_gate  # noqa: E402
import review_panel  # noqa: E402
import round_comment  # noqa: E402

FIXTURES = ROOT / "tests" / "fixtures"
OWNER = "acme-owner"
STRANGER = "drive-by"
HEAD = "a" * 40
OLD = "b" * 40
OTHER = "c" * 40
CONFIG = FIXTURES / "tickets" / "project" / ".claude" / "keel.toml"
TAMPERED = "an owner's comment on this pull request was edited by someone other than an owner"


def round_record(head=HEAD, round=1, claims=(), base_ref="main"):
    """Return a finished record of one round on head, reviewed against base_ref, with these claims."""
    draft = json.loads((FIXTURES / "round-2.json").read_text(encoding="utf-8"))
    draft.update(round=round, head=head, claims=list(claims), refutations=[], contests=[], fixes=[])
    if base_ref is not None:
        draft["base_ref"] = base_ref
    draft.pop("result", None)
    return round_comment.finish(draft)


def round_body(record, reports=None):
    """Return the main round comment of record, with one short report per agent."""
    reports = reports or [f"report of {agent['seat']}\n" for agent in record["agents"]]
    main, parts = round_comment.comment(record, reports)
    assert not parts
    return main


def node(body, author=OWNER, editors=(), url="https://github.com/acme/ledger/pull/7#issuecomment-1"):
    """Return one comment as the gate's GraphQL query returns it; editors lists every edit's editor login."""
    edits = [{"editor": {"login": login} if login else None} for login in editors]
    return {
        "author": {"login": author} if author else None,
        "editor": edits[-1]["editor"] if edits else None,
        "body": body,
        "url": url,
        "userContentEdits": {"totalCount": len(edits), "nodes": edits},
    }


def owned_defect():
    """Return a confirmed defect the pull request owns, so the round is not clean."""
    return {
        "id": "R1-C1",
        "seat": "correctness",
        "text": "A zero transfer leaves a row.",
        "grade": "defect",
        "owned_by_pr": True,
        "verdict": {"outcome": "confirmed", "evidence": {"kind": "command", "command": "make test"}},
    }


def never_merges(head, from_head):
    """A merge check that must not be reached."""
    raise AssertionError("merge check called")


def decide(comments, head=HEAD, merge_check=never_merges, base="main"):
    """Return the gate's status for head on base with these comments and one owner."""
    found = [review_gate.Comment.from_node(item) for item in comments]
    return review_gate.decide(head, base, found, [OWNER], merge_check)


class DecisionTest(unittest.TestCase):
    def assertStatus(self, status, state, description):
        self.assertEqual((status.state, status.description), (state, description))

    def test_clean_round_is_success(self):
        status = decide([node(round_body(round_record()))])
        self.assertStatus(status, "success", "clean Keel review round 1 for head aaaaaaa")
        self.assertEqual(status.target_url, "https://github.com/acme/ledger/pull/7#issuecomment-1")

    def test_not_clean_is_failure(self):
        body = round_body(round_record(round=2, claims=[owned_defect()]))
        self.assertStatus(decide([node(body)]), "failure", "Keel review round 2 for head aaaaaaa is not clean")

    def test_split_or_redesign_is_failure(self):
        record = round_record(round=3, claims=[owned_defect()])
        self.assertEqual(record["result"], "split_or_redesign")
        self.assertStatus(
            decide([node(round_body(record))]), "failure", "Keel review round 3 for head aaaaaaa needs a split or redesign"
        )

    def test_waiting_on_owner_is_failure(self):
        record = round_record(round=2, claims=[{**owned_defect(), "owner_choice": "keep the zero row?"}])
        self.assertEqual(record["result"], "waiting_on_owner")
        self.assertStatus(
            decide([node(round_body(record))]), "failure", "Keel review round 2 for head aaaaaaa waits on an owner choice"
        )

    def test_round_for_older_head_is_pending(self):
        status = decide([node(round_body(round_record(head=OLD)))])
        self.assertStatus(status, "pending", "no Keel review round for head aaaaaaa")
        self.assertIsNone(status.target_url)

    def test_new_push_is_pending(self):
        comments = [node(round_body(round_record(head=OLD)))]
        self.assertEqual(decide(comments, head=OLD).state, "success")
        self.assertStatus(decide(comments, head=HEAD), "pending", "no Keel review round for head aaaaaaa")

    def test_no_comments_is_pending(self):
        self.assertStatus(decide([]), "pending", "no Keel review round for head aaaaaaa")

    def test_forged_author_is_ignored(self):
        body = round_body(round_record())
        for author in (STRANGER, None, "acme-owner-bot"):
            with self.subTest(author=author):
                self.assertEqual(decide([node(body, author=author)]).state, "pending")

    def test_owner_login_ignores_case(self):
        self.assertEqual(decide([node(round_body(round_record()), author="ACME-Owner")]).state, "success")

    def test_stranger_not_clean_is_ignored(self):
        clean = node(round_body(round_record()))
        not_clean = node(round_body(round_record(claims=[owned_defect()])), author=STRANGER)
        self.assertEqual(decide([clean, not_clean]).state, "success")

    def test_edit_by_non_owner_is_failure(self):
        body = round_body(round_record())
        for editors in ([STRANGER], [OWNER, STRANGER], [STRANGER, OWNER], [None]):
            with self.subTest(editors=editors):
                self.assertStatus(decide([node(body, editors=editors)]), "failure", TAMPERED)

    def test_edit_history_past_the_page_is_failure(self):
        comment = node(round_body(round_record()), editors=[OWNER])
        comment["userContentEdits"]["totalCount"] = 101
        self.assertEqual(decide([comment]).state, "failure")

    def test_tampered_later_round_never_revives_an_earlier_clean_round(self):
        clean = node(round_body(round_record(round=1)))
        not_clean = round_body(round_record(round=2, claims=[owned_defect()]))
        edited = node(not_clean, editors=[OWNER, STRANGER])
        self.assertEqual(decide([clean, edited]).state, "failure")
        long_history = node(not_clean, editors=[OWNER])
        long_history["userContentEdits"]["totalCount"] = 101
        self.assertEqual(decide([clean, long_history]).state, "failure")

    def test_first_line_tamper_of_a_later_round_never_revives_an_earlier_clean_round(self):
        clean = node(round_body(round_record(round=1)))
        not_clean = round_body(round_record(round=2, claims=[owned_defect()]))
        for tampered in ("x" + not_clean, not_clean.replace(HEAD, OLD, 1), "gone"):
            with self.subTest(first_line=tampered.split("\n", 1)[0][:30]):
                self.assertStatus(decide([clean, node(tampered, editors=[OWNER, STRANGER])]), "failure", TAMPERED)

    def test_stranger_edit_of_any_owner_comment_is_failure(self):
        clean = node(round_body(round_record()))
        for edited in (node(round_body(round_record(head=OLD)), editors=[STRANGER]), node("looks good", editors=[STRANGER])):
            with self.subTest(body=edited["body"][:20]):
                self.assertStatus(decide([edited, clean]), "failure", TAMPERED)

    def test_edit_of_a_stranger_comment_is_irrelevant(self):
        edited = node("drive-by note", author=STRANGER, editors=[STRANGER])
        self.assertEqual(decide([edited, node(round_body(round_record()))]).state, "success")

    def test_owner_edit_counts(self):
        edited = node(round_body(round_record()), editors=[OWNER, OWNER])
        self.assertEqual(decide([edited]).state, "success")
        to_not_clean = node(round_body(round_record(claims=[owned_defect()])), editors=[OWNER])
        self.assertEqual(decide([to_not_clean]).state, "failure")

    def test_deleted_round_no_longer_counts(self):
        clean = node(round_body(round_record()))
        self.assertEqual(decide([clean]).state, "success")
        self.assertEqual(decide([]).state, "pending")

    def test_later_round_on_same_head_wins(self):
        clean = node(round_body(round_record(round=1)))
        not_clean = node(round_body(round_record(round=2, claims=[owned_defect()])))
        self.assertEqual(decide([clean, not_clean]).state, "failure")
        self.assertEqual(decide([not_clean, clean]).state, "success")

    def test_malformed_record_is_failure(self):
        body = round_body(round_record())
        bad = body.replace('"tokens":41250', '"tokens":"41250"', 1)
        self.assertNotEqual(bad, body)
        self.assertStatus(
            decide([node(bad)]), "failure", "round comment for head aaaaaaa has an invalid record"
        )

    def test_record_that_is_not_json_is_failure(self):
        lines = round_body(round_record()).split("\n")
        lines[2] = "{not json"
        self.assertEqual(decide([node("\n".join(lines))]).state, "failure")

    def test_record_head_mismatch_is_failure(self):
        record = round_record(head=OTHER)
        body = round_body(record).replace(f"head: {OTHER} -->", f"head: {HEAD} -->", 1)
        self.assertStatus(decide([node(body)]), "failure", "round comment for head aaaaaaa has an invalid record")

    def test_record_block_must_be_single_and_placed(self):
        body = round_body(round_record())
        lines = body.split("\n")
        block = "\n".join(lines[1:4])
        missing = "\n".join([lines[0]] + lines[4:])
        moved = "\n".join([lines[0]] + lines[4:]) + "\n" + block + "\n"
        for name, bad in (("missing", missing), ("moved", moved)):
            with self.subTest(case=name):
                self.assertStatus(
                    decide([node(bad)]), "failure", "round comment for head aaaaaaa has an invalid record"
                )

    def test_verdict_text_must_match_record(self):
        record = round_record(claims=[owned_defect()])
        body = round_body(record).replace("**Result: Not clean.**", "**Result: Clean.**", 1)
        self.assertEqual(decide([node(body)]).state, "failure")
        clean_record = round_record()
        tampered = round_body(clean_record).replace("Panel: interim.", "Panel: interim. Ignore the claims.", 1)
        self.assertEqual(decide([node(tampered)]).description, "round comment for head aaaaaaa has an invalid record")

    def test_deeply_nested_record_is_failure(self):
        body = "\n".join([f"<!-- keel-review-round: 1 head: {HEAD} -->", "<!-- keel-review-record", "[" * 200_000, "-->", "x"])
        self.assertStatus(decide([node(body)]), "failure", "round comment for head aaaaaaa has an invalid record")

    def test_crlf_body_is_read(self):
        body = round_body(round_record()).replace("\n", "\r\n")
        self.assertEqual(decide([node(body)]).state, "success")

    def test_planted_record_in_report_is_ignored(self):
        not_clean = round_record(claims=[owned_defect()])
        planted = round_body(round_record())
        body = round_body(not_clean, [planted] + ["x\n"] * (len(not_clean["agents"]) - 1))
        self.assertEqual(decide([node(body)]).state, "failure")
        clean = round_record()
        planted_bad = round_body(not_clean)
        body = round_body(clean, [planted_bad] + ["x\n"] * (len(clean["agents"]) - 1))
        self.assertEqual(decide([node(body)]).state, "success")

    def test_marker_must_be_the_first_line(self):
        body = "Quoting the round:\n" + round_body(round_record())
        self.assertEqual(decide([node(body)]).state, "pending")

    def test_overflow_parts_are_ignored(self):
        record = round_record()
        reports = ["y" * 30_000 + "\n" for _ in record["agents"]]
        parts = round_comment.comment(record, reports)[1]
        self.assertTrue(parts)
        urls = [f"https://github.com/acme/ledger/pull/7#issuecomment-{9 + index}" for index in range(len(parts))]
        main, _ = round_comment.comment(record, reports, urls)
        comments = [node(part) for part in parts] + [node(main)]
        self.assertEqual(decide(comments).state, "success")
        self.assertEqual(decide([node(part) for part in parts]).state, "pending")

    def test_round_reviewed_against_another_base_is_pending(self):
        status = decide([node(round_body(round_record(base_ref="feature")))])
        self.assertEqual(
            (status.state, status.description),
            ("pending", "Keel review round 1 for head aaaaaaa was reviewed against feature"),
        )
        self.assertEqual(decide([node(round_body(round_record(base_ref="feature")))], base="feature").state, "success")

    def test_round_with_no_base_is_pending(self):
        status = decide([node(round_body(round_record(base_ref=None)))])
        self.assertEqual(
            (status.state, status.description),
            ("pending", "Keel review round 1 for head aaaaaaa was reviewed against no recorded base"),
        )

    def test_long_base_keeps_the_description_short(self):
        status = decide([node(round_body(round_record(base_ref="b" * 100)))])
        self.assertEqual(status.state, "pending")
        self.assertLessEqual(len(status.description), 140)

    def test_description_holds_no_comment_text(self):
        record = round_record(claims=[{**owned_defect(), "text": "::set-output name=x::y"}])
        for status in (decide([node(round_body(record))]), decide([node("<!-- junk -->\n::warning::x")])):
            with self.subTest(state=status.state):
                self.assertNotIn("::", status.description)
                self.assertLessEqual(len(status.description), 140)


class SingleSourceTest(unittest.TestCase):
    def test_patterns_and_owner_helpers_have_one_copy(self):
        for name in ("HASH", "COMMENT_URL", "EDITS_PAGE"):
            with self.subTest(name=name):
                self.assertNotIn(name, vars(review_gate))
        self.assertIs(review_gate.is_owner, review_panel.is_owner)
        self.assertIs(review_gate.first_line, review_panel.first_line)

    def test_owner_helpers(self):
        self.assertTrue(review_panel.is_owner("ACME-Owner", [OWNER]))
        self.assertFalse(review_panel.is_owner(None, [OWNER]))
        self.assertFalse(review_panel.is_owner("acme-owner-bot", [OWNER]))
        self.assertEqual(review_panel.first_line("  <!-- x -->  \nrest"), "<!-- x -->")


def git(repo, *args, check=True):
    """Run git in repo with a fixed identity and no user config, and return its stripped stdout."""
    env = {"GIT_AUTHOR_NAME": "t", "GIT_AUTHOR_EMAIL": "t@example.com", "GIT_COMMITTER_NAME": "t",
           "GIT_COMMITTER_EMAIL": "t@example.com", "GIT_CONFIG_NOSYSTEM": "1", "HOME": str(repo),
           "PATH": "/usr/bin:/bin:/usr/local/bin:/opt/homebrew/bin"}
    done = subprocess.run(["git", "-C", str(repo), *args], capture_output=True, text=True, env=env)
    if check and done.returncode != 0:
        raise AssertionError(f"git {' '.join(args)} failed: {done.stdout}{done.stderr}")
    return done.stdout.strip()


class Repo:
    """A scratch repository with a default branch `main` and a pull request branch `topic`."""

    def __init__(self, directory):
        self.path = Path(directory)
        git(self.path, "init", "-q", "-b", "main")
        self.commit("a.txt", "one\ntwo\nthree\n", "base")
        git(self.path, "checkout", "-q", "-b", "topic")
        self.reviewed = self.commit("b.txt", "topic\n", "topic work")
        git(self.path, "checkout", "-q", "main")
        self.main_tip = self.commit("c.txt", "main\n", "main work")

    def commit(self, name, text, message):
        """Write name with text, commit it on the current branch, and return the commit hash."""
        (self.path / name).write_text(text, encoding="utf-8")
        git(self.path, "add", name)
        git(self.path, "commit", "-q", "-m", message)
        return git(self.path, "rev-parse", "HEAD")

    def merge_main_into_topic(self):
        """Merge main into topic with no conflict and return the merge commit."""
        git(self.path, "checkout", "-q", "topic")
        git(self.path, "merge", "-q", "--no-edit", "main")
        merged = git(self.path, "rev-parse", "HEAD")
        git(self.path, "checkout", "-q", "main")
        return merged

    def check(self):
        """Return the gate's merge check over this repository, with main as the default branch."""
        return review_gate.git_merge_check(str(self.path), "main")


class MechanicalTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.repo = Repo(self.tmp.name)

    def tearDown(self):
        self.tmp.cleanup()

    def comments(self, head, from_head, clean=True):
        """Return a round on from_head, clean or not, and a mechanical comment naming head."""
        claims = [] if clean else [owned_defect()]
        return [
            node(round_body(round_record(head=from_head, claims=claims))),
            node(round_comment.mechanical(head, from_head), url="https://github.com/acme/ledger/pull/7#issuecomment-2"),
        ]

    def test_clean_merge_of_default_passes(self):
        merged = self.repo.merge_main_into_topic()
        status = decide(self.comments(merged, self.repo.reviewed), head=merged, merge_check=self.repo.check())
        self.assertEqual(
            (status.state, status.description),
            ("success", f"mechanical round for head {merged[:7]} after clean head {self.repo.reviewed[:7]}"),
        )

    def test_conflict_resolution_fails(self):
        git(self.repo.path, "checkout", "-q", "topic")
        self.repo.commit("a.txt", "one\nTOPIC\nthree\n", "topic edits a line")
        reviewed = git(self.repo.path, "rev-parse", "HEAD")
        git(self.repo.path, "checkout", "-q", "main")
        self.repo.commit("a.txt", "one\nMAIN\nthree\n", "main edits the same line")
        git(self.repo.path, "checkout", "-q", "topic")
        git(self.repo.path, "merge", "-q", "main", check=False)
        (self.repo.path / "a.txt").write_text("one\nresolved\nthree\n", encoding="utf-8")
        git(self.repo.path, "add", "a.txt")
        git(self.repo.path, "commit", "-q", "--no-edit")
        merged = git(self.repo.path, "rev-parse", "HEAD")
        status = decide(self.comments(merged, reviewed), head=merged, merge_check=self.repo.check())
        self.assertEqual(
            (status.state, status.description), ("failure", f"mechanical round for head {merged[:7]} does not hold")
        )

    def test_extra_change_fails(self):
        git(self.repo.path, "checkout", "-q", "topic")
        git(self.repo.path, "merge", "-q", "--no-commit", "main")
        (self.repo.path / "b.txt").write_text("slipped in\n", encoding="utf-8")
        git(self.repo.path, "add", "b.txt")
        git(self.repo.path, "commit", "-q", "--no-edit")
        merged = git(self.repo.path, "rev-parse", "HEAD")
        status = decide(self.comments(merged, self.repo.reviewed), head=merged, merge_check=self.repo.check())
        self.assertEqual(status.state, "failure")

    def test_from_head_not_clean_fails(self):
        merged = self.repo.merge_main_into_topic()
        status = decide(self.comments(merged, self.repo.reviewed, clean=False), head=merged, merge_check=self.repo.check())
        self.assertEqual(
            (status.state, status.description), ("failure", f"mechanical round for head {merged[:7]} does not hold")
        )

    def test_from_head_with_no_round_fails(self):
        merged = self.repo.merge_main_into_topic()
        comments = self.comments(merged, self.repo.reviewed)[1:]
        self.assertEqual(decide(comments, head=merged, merge_check=self.repo.check()).state, "failure")

    def test_second_parent_not_on_default_fails(self):
        git(self.repo.path, "checkout", "-q", "-b", "side", self.repo.main_tip)
        self.repo.commit("d.txt", "side\n", "not on main")
        git(self.repo.path, "checkout", "-q", "topic")
        git(self.repo.path, "merge", "-q", "--no-edit", "side")
        merged = git(self.repo.path, "rev-parse", "HEAD")
        status = decide(self.comments(merged, self.repo.reviewed), head=merged, merge_check=self.repo.check())
        self.assertEqual(status.state, "failure")

    def test_first_parent_must_be_the_from_head(self):
        merged = self.repo.merge_main_into_topic()
        status = decide(self.comments(merged, self.repo.main_tip), head=merged, merge_check=self.repo.check())
        self.assertEqual(status.state, "failure")

    def test_chained_mechanical_rounds(self):
        first = self.repo.merge_main_into_topic()
        self.repo.commit("e.txt", "more main\n", "more main work")
        second = self.repo.merge_main_into_topic()
        comments = self.comments(first, self.repo.reviewed) + [node(round_comment.mechanical(second, first))]
        self.assertEqual(decide(comments, head=second, merge_check=self.repo.check()).state, "success")

    def test_mechanical_cycle_fails(self):
        comments = [node(round_comment.mechanical(HEAD, OLD)), node(round_comment.mechanical(OLD, HEAD))]
        self.assertEqual(decide(comments, merge_check=lambda head, from_head: True).state, "failure")

    def test_unknown_commit_fails(self):
        status = decide(self.comments(HEAD, self.repo.reviewed), merge_check=self.repo.check())
        self.assertEqual(status.state, "failure")

    def test_shallow_checkout_fetches_history_for_a_mechanical_round(self):
        merged = self.repo.merge_main_into_topic()
        git(self.repo.path, "update-ref", "refs/pull/7/head", merged)
        with tempfile.TemporaryDirectory() as other:
            clone = Path(other) / "base"
            git(Path(other), "clone", "-q", "--depth", "1", "--branch", "main", f"file://{self.repo.path}", str(clone))
            self.assertEqual(git(clone, "rev-parse", "--is-shallow-repository"), "true")
            comments = self.comments(merged, self.repo.reviewed)
            unfetched = review_gate.git_merge_check(str(clone), "HEAD")
            self.assertEqual(decide(comments, head=merged, merge_check=unfetched).state, "failure")
            fetched = review_gate.git_merge_check(str(clone), "HEAD", "refs/pull/7/head")
            self.assertEqual(decide(comments, head=merged, merge_check=fetched).state, "success")

    def test_failed_fetch_is_an_error(self):
        merged = self.repo.merge_main_into_topic()
        for pull_ref in ("refs/pull/8/head", "refs/heads/main", "refs/pull/7/head:x"):
            with self.subTest(pull_ref=pull_ref):
                check = review_gate.git_merge_check(str(self.repo.path), "main", pull_ref)
                with self.assertRaises(review_gate.GateError):
                    check(merged, self.repo.reviewed)


def page(head, nodes, has_next=False, cursor=None):
    """Return one page of the gate's GraphQL query, as `gh api graphql --paginate --slurp` writes it."""
    return {
        "data": {
            "repository": {
                "pullRequest": {
                    "headRefOid": head,
                    "comments": {"pageInfo": {"hasNextPage": has_next, "endCursor": cursor}, "nodes": nodes},
                }
            }
        }
    }


class InputTest(unittest.TestCase):
    def test_paginated_comments(self):
        clean = node(round_body(round_record()))
        filler = [node(f"comment {index}", author=STRANGER) for index in range(150)]
        pages = [page(HEAD, filler[:100], True, "c1"), page(HEAD, filler[100:] + [clean])]
        head, comments = review_gate.read_pull_request(pages)
        self.assertEqual((head, len(comments)), (HEAD, 151))
        self.assertEqual(review_gate.decide(head, "main", comments, [OWNER], never_merges).state, "success")

    def test_head_moving_between_pages_is_an_error(self):
        with self.assertRaises(review_gate.GateError):
            review_gate.read_pull_request([page(HEAD, [], True, "c1"), page(OLD, [])])

    def test_bad_input_is_an_error(self):
        for pages in ([], {"data": {}}, [page("abc", [])], [page(HEAD, [{"body": 3}])], [{"errors": [{}]}]):
            with self.subTest(pages=pages):
                with self.assertRaises(review_gate.GateError):
                    review_gate.read_pull_request(pages)


def pull(author=OWNER, head=HEAD, base="main"):
    """Return a pull request as the REST API returns it, with the fields the gate reads."""
    return {"user": {"login": author} if author else None, "head": {"sha": head}, "base": {"ref": base}}


GATE = "github-actions[bot]"


def statuses(*entries, pages=1):
    """Return a commit's statuses, newest first, split over pages, from (context, state, description[, creator]) entries."""
    items = [
        {"context": entry[0], "state": entry[1], "description": entry[2],
         "creator": {"login": entry[3] if len(entry) > 3 else GATE}}
        for entry in entries
    ]
    size = -(-len(items) // pages) if items else 0
    return [items[index * size:(index + 1) * size] for index in range(pages)]


class PullTest(unittest.TestCase):
    def test_reads_the_rest_pull_request(self):
        self.assertEqual(review_gate.Pull.from_rest(pull()), review_gate.Pull(OWNER, HEAD, "main"))
        self.assertEqual(review_gate.Pull.from_rest(pull(author=None)).author, None)

    def test_bad_pull_request_is_an_error(self):
        for data in ({}, [], pull(head="abc"), pull(base=None), {**pull(), "head": None}):
            with self.subTest(data=data):
                with self.assertRaises(review_gate.GateError):
                    review_gate.Pull.from_rest(data)

    def test_only_an_owner_pull_request_is_in_scope(self):
        self.assertTrue(review_gate.in_scope(review_gate.Pull(OWNER, HEAD, "main"), [OWNER]))
        self.assertTrue(review_gate.in_scope(review_gate.Pull("ACME-Owner", HEAD, "main"), [OWNER]))
        for author in (STRANGER, None, "acme-owner-bot"):
            with self.subTest(author=author):
                self.assertFalse(review_gate.in_scope(review_gate.Pull(author, HEAD, "main"), [OWNER]))

    def test_invalid_config_keeps_the_gate_in_scope(self):
        self.assertTrue(review_gate.in_scope(review_gate.Pull(STRANGER, HEAD, "main"), None))


class StatusOfTest(unittest.TestCase):
    def status_of(self, base="main", owners=(OWNER,), comments=None):
        """Return the gate's status for an owner's pull request on head with base."""
        comments = [node(round_body(round_record()))] if comments is None else comments
        found = [review_gate.Comment.from_node(item) for item in comments]
        owners = list(owners) if owners is not None else None
        return review_gate.status_of(review_gate.Pull(OWNER, HEAD, base), found, owners, "main", never_merges)

    def test_clean_round_on_the_default_branch_is_success(self):
        self.assertEqual(self.status_of().state, "success")

    def test_retarget_to_the_default_branch_needs_a_new_round(self):
        reviewed = [node(round_body(round_record(base_ref="feature")))]
        self.assertEqual(self.status_of(base="feature", comments=reviewed).state, "failure")
        status = self.status_of(base="main", comments=reviewed)
        self.assertEqual(
            (status.state, status.description),
            ("pending", "Keel review round 1 for head aaaaaaa was reviewed against feature"),
        )

    def test_base_other_than_the_default_branch_is_failure(self):
        status = self.status_of(base="release")
        self.assertEqual(
            (status.state, status.description), ("failure", "pull request for head aaaaaaa does not target the default branch")
        )

    def test_invalid_config_is_failure(self):
        status = self.status_of(owners=None)
        self.assertEqual((status.state, status.description), ("failure", "Keel config on the default branch is invalid"))


class LatestTest(unittest.TestCase):
    def test_reads_the_newest_gate_status(self):
        pages = statuses(("ci", "success", "ok"), ("ci", "success", "ok"), ("keel/review", "success", "clean"),
                         ("keel/review", "pending", "older"), pages=2)
        self.assertEqual(review_gate.latest_of(pages), ("success", "clean"))
        self.assertIsNone(review_gate.latest_of(statuses(("ci", "success", "ok"))))
        self.assertIsNone(review_gate.latest_of([[]]))

    def test_reads_only_the_gate_identity(self):
        pages = statuses(("keel/review", "failure", "not clean", "acme-owner"), ("keel/review", "success", "clean"))
        self.assertEqual(review_gate.latest_of(pages), ("success", "clean"))
        self.assertIsNone(review_gate.latest_of(statuses(("keel/review", "success", "clean", "someone"))))

    def test_status_with_no_description_is_overwritten(self):
        base = {"context": "keel/review", "state": "success", "creator": {"login": GATE}}
        for entry in (base, {**base, "description": None}):
            with self.subTest(entry=entry):
                latest = review_gate.latest_of([[entry]])
                self.assertEqual(latest, ("success", None))
                self.assertTrue(review_gate.changed(review_gate.Status("success", "clean"), latest))

    def test_bad_status_list_is_an_error(self):
        bad_entry = {"context": "keel/review", "description": "x", "creator": {"login": GATE}}
        for pages in ([], {}, ["x"], [{"statuses": []}], [[bad_entry]]):
            with self.subTest(pages=pages):
                with self.assertRaises(review_gate.GateError):
                    review_gate.latest_of(pages)

    def test_posts_only_a_change(self):
        status = review_gate.Status("success", "clean", "https://github.com/acme/ledger/pull/7#issuecomment-1")
        self.assertFalse(review_gate.changed(status, ("success", "clean")))
        for latest in (None, ("pending", "clean"), ("success", "clean Keel review round 2 for head aaaaaaa")):
            with self.subTest(latest=latest):
                self.assertTrue(review_gate.changed(status, latest))


class MainTest(unittest.TestCase):
    def run_main(self, pages, config=CONFIG, pull_data=None, latest=None):
        """Run decide on pages and return (exit code, stdout, stderr, status JSON or None)."""
        with tempfile.TemporaryDirectory() as directory:
            files = {}
            for name, data in (("pr", pages), ("pull", pull() if pull_data is None else pull_data),
                               ("latest", statuses() if latest is None else latest)):
                files[name] = Path(directory) / f"{name}.json"
                files[name].write_text(json.dumps(data), encoding="utf-8")
            out = Path(directory) / "status.json"
            stdout, stderr = io.StringIO(), io.StringIO()
            argv = ["decide", "--pull", str(files["pull"]), "--pr-file", str(files["pr"]), "--latest", str(files["latest"]),
                    "--config", str(config), "--default-branch", "main", "--repo-dir", directory,
                    "--default-ref", "HEAD", "--out", str(out)]
            with contextlib.redirect_stdout(stdout), contextlib.redirect_stderr(stderr):
                code = review_gate.main(argv)
            status = json.loads(out.read_text(encoding="utf-8")) if out.exists() else None
        return code, stdout.getvalue(), stderr.getvalue(), status

    def run_scope(self, pull_data, config=CONFIG):
        """Run scope on pull_data and return (exit code, stdout)."""
        with tempfile.TemporaryDirectory() as directory:
            pull_file = Path(directory) / "pull.json"
            pull_file.write_text(json.dumps(pull_data), encoding="utf-8")
            with contextlib.redirect_stdout(io.StringIO()) as out, contextlib.redirect_stderr(io.StringIO()):
                code = review_gate.main(["scope", "--pull", str(pull_file), "--config", str(config)])
        return code, out.getvalue()

    def test_scope_prints_whether_the_gate_applies(self):
        self.assertEqual(self.run_scope(pull()), (0, "true\n"))
        self.assertEqual(self.run_scope(pull(author=STRANGER)), (0, "false\n"))
        self.assertEqual(self.run_scope({}), (2, ""))

    def test_writes_a_changed_status(self):
        code, out, _, status = self.run_main([page(HEAD, [node(round_body(round_record()))])])
        self.assertEqual((code, out), (0, ""))
        self.assertEqual(
            status,
            {
                "state": "success",
                "context": "keel/review",
                "description": "clean Keel review round 1 for head aaaaaaa",
                "target_url": "https://github.com/acme/ledger/pull/7#issuecomment-1",
            },
        )

    def test_writes_nothing_when_the_status_is_unchanged(self):
        latest = statuses(("keel/review", "success", "clean Keel review round 1 for head aaaaaaa"))
        code, out, _, status = self.run_main([page(HEAD, [node(round_body(round_record()))])], latest=latest)
        self.assertEqual((code, out, status), (0, "", None))
        code, _, _, status = self.run_main([page(HEAD, [])], latest=latest)
        self.assertEqual((code, status["state"]), (0, "pending"))

    def test_unreadable_latest_status_writes_no_status(self):
        code, _, err, status = self.run_main([page(HEAD, [])], latest={})
        self.assertEqual((code, status), (2, None))
        self.assertTrue(err)

    def test_head_moved_since_the_pull_request_was_read_writes_no_status(self):
        code, _, err, status = self.run_main([page(HEAD, [node(round_body(round_record()))])], pull_data=pull(head=OLD))
        self.assertEqual((code, status), (2, None))
        self.assertIn("the head moved", err)

    def test_base_other_than_the_default_branch_is_failure(self):
        code, _, _, status = self.run_main([page(HEAD, [node(round_body(round_record()))])], pull_data=pull(base="release"))
        self.assertEqual((code, status["state"]), (0, "failure"))

    def test_pending_status_has_no_target_url(self):
        code, _, _, status = self.run_main([page(HEAD, [])])
        self.assertEqual(code, 0)
        self.assertEqual(status, {"state": "pending", "context": "keel/review",
                                  "description": "no Keel review round for head aaaaaaa"})

    def test_bad_config_is_failure(self):
        with tempfile.TemporaryDirectory() as directory:
            config = Path(directory) / "keel.toml"
            config.write_text("version = 1\n", encoding="utf-8")
            code, out, _, status = self.run_main([page(HEAD, [node(round_body(round_record()))])], config)
        self.assertEqual((code, out), (0, ""))
        self.assertEqual(status["state"], "failure")
        self.assertEqual(status["description"], "Keel config on the default branch is invalid")

    def test_unreadable_input_writes_no_status(self):
        code, out, err, status = self.run_main({"data": {}})
        self.assertEqual((code, out, status), (2, "", None))
        self.assertTrue(err)

    def test_target_url_must_be_a_github_comment(self):
        body = round_body(round_record())
        code, _, _, status = self.run_main([page(HEAD, [node(body, url="javascript:alert(1)")])])
        self.assertEqual(code, 0)
        self.assertEqual(status["state"], "success")
        self.assertNotIn("target_url", status)


if __name__ == "__main__":
    unittest.main()
