"""Tests for skills/setup/setup.py with gh stubbed and git run on temp repositories."""

import base64
import contextlib
import io
import json
import os
import re
import shlex
import subprocess
import sys
import tempfile
import tomllib
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "skills" / "setup"))
sys.path.insert(0, str(ROOT / "shared"))

import project_files  # noqa: E402
import setup  # noqa: E402

from tests.test_adoption_docs import DOCS  # noqa: E402

GIT_ENV = {
    "GIT_CONFIG_GLOBAL": os.devnull,
    "GIT_CONFIG_SYSTEM": os.devnull,
    "GIT_AUTHOR_NAME": "Test",
    "GIT_AUTHOR_EMAIL": "test@example.com",
    "GIT_COMMITTER_NAME": "Test",
    "GIT_COMMITTER_EMAIL": "test@example.com",
    "GIT_ALLOW_PROTOCOL": "ssh",
    "GIT_SSH_VARIANT": "simple",
}
# Stands in for ssh: serves git@github.com:<owner>/<name>.git from bare repositories under argv[1].
FAKE_SSH = """import os, shlex, sys
github, host, command = sys.argv[1], sys.argv[-2], sys.argv[-1]
assert host == "git@github.com", host
verb, path = shlex.split(command)
os.execvp("git", ["git", verb.removeprefix("git-"), os.path.join(github, path)])
"""
REPO = "acme/notes"
ORIGIN = "git@github.com:acme/notes.git"
SHA = "1234567890abcdef1234567890abcdef12345678"
CALLER_PATH = f"repos/{REPO}/contents/.github/workflows/keel-pr-check.yml?ref=main"
RUNS_PATH = f"repos/{REPO}/actions/workflows/keel-pr-check.yml/runs?event=pull_request_target&status=success&per_page=1"
KEEL_PATH = f"repos/{REPO}/contents/.claude/keel.toml?ref=main"
KEEL_TOML = 'version = 1\n\n[project]\nowners = ["acme"]\n'
PR_URL = "https://github.com/acme/notes/pull/5"
NOT_FOUND = (1, '{"message":"Not Found","status":"404"}', "gh: Not Found (HTTP 404)\n")
EXPECTED_CALLER = (ROOT / "skills" / "pr-check" / "keel-pr-check.yml").read_text(encoding="utf-8").replace("0" * 40, SHA)


def ok(value):
    """Return a successful gh result printing value as JSON."""
    return (0, json.dumps(value), "")


def repo(visibility="public", fork=False, admin=True, owner_type="User"):
    """Return the repository JSON as gh api repos/<owner>/<name> prints it."""
    owner = {"login": "acme", "type": owner_type}
    return {"full_name": REPO, "owner": owner, "visibility": visibility, "fork": fork, "default_branch": "main", "permissions": {"admin": admin}}


def contents(text):
    """Return the contents API JSON for a file holding text."""
    return {"encoding": "base64", "content": base64.b64encode(text.encode()).decode()}


def key_of(args):
    """Return the route key of one gh argv: (method, path) for gh api, ("pr", verb) for gh pr."""
    if args[0] == "api":
        method = args[args.index("--method") + 1] if "--method" in args else "GET"
        path = next((arg for arg in args[1:] if arg.startswith(("repos/", "orgs/"))), args[-1])
        return (method, path)
    return (args[0], args[1])


class FakeGh:
    """Answer gh calls from routes and record each call with the JSON it was sent."""

    def __init__(self, routes, root):
        self.routes = routes
        self.root = root
        self.calls = []

    def __call__(self, args, cwd):
        assert Path(cwd) == self.root, "gh runs in the project's checkout"
        payload = None
        if "--input" in args:
            payload = json.loads(Path(args[args.index("--input") + 1]).read_text(encoding="utf-8"))
        key = key_of(args)
        self.calls.append((key, list(args), payload))
        answer = self.routes.get(key, (1, "", f"gh: unexpected call {key}\n"))
        return answer(args) if callable(answer) else answer

    def keys(self):
        return [key for key, _, _ in self.calls]

    def payload(self, key):
        (sent,) = [payload for called, _, payload in self.calls if called == key]
        return sent


def stored_policy(policy, number):
    """Return policy as GET actions/policies/<id> prints it, shaped like a live answer."""
    return {"id": number, "target": "actions", "source_type": "Repository", "source": REPO, "node_id": "x", "created_at": "x", "updated_at": "x", **policy}


def summary(stored):
    """Return the summary GET actions/policies lists for a stored policy: no conditions, no rules."""
    return {key: value for key, value in stored.items() if key not in ("conditions", "rules")}


def runs(count):
    """Return the workflow runs JSON for count successful runs of the caller."""
    return {"total_count": count, "workflow_runs": [{"id": 9, "path": ".github/workflows/keel-pr-check.yml", "event": "pull_request_target", "conclusion": "success"}] * min(count, 1)}


KEEL = "quiet-node/keel/.github/workflows/pr-check.yml@*"
KEEL_REF = KEEL.replace("@*", f"@{SHA}")
NESTED = ["actions/checkout@*", "actions/setup-python@*"]
PERMISSIONS = f"repos/{REPO}/actions/permissions"
SELECTED = f"{PERMISSIONS}/selected-actions"
ORG_PERMISSIONS = "orgs/acme/actions/permissions"
ORG_SELECTED = f"{ORG_PERMISSIONS}/selected-actions"


def permissions(allowed, enabled=True):
    """Return GET actions/permissions as GitHub prints it for a repository."""
    found = {"enabled": enabled, "sha_pinning_required": False}
    if enabled:
        found |= {"allowed_actions": allowed, "selected_actions_url": f"https://api.github.com/{SELECTED}"}
    return found


def selected(patterns, github_owned=True):
    """Return GET actions/permissions/selected-actions as GitHub prints it."""
    return {"github_owned_allowed": github_owned, "verified_allowed": False, "patterns_allowed": list(patterns)}


def base_routes(visibility="public", policies=(), caller_on_main=True, rules=(), passed=True):
    """Return routes for a repository in the given state; policies are stored policies, passed says whether the check has passed once."""
    routes = {
        ("GET", f"repos/{REPO}"): ok(repo(visibility)),
        ("GET", f"repos/{REPO}/actions/policies?per_page=100"): ok({"total_count": len(policies), "policies": [summary(stored) for stored in policies]}),
        ("POST", f"repos/{REPO}/actions/policies"): ok({"id": 1}),
        ("GET", f"repos/{REPO}/actions/permissions"): ok(permissions("all")),
        ("GET", KEEL_PATH): ok(contents(KEEL_TOML)),
        ("GET", CALLER_PATH): ok(contents(EXPECTED_CALLER)) if caller_on_main else NOT_FOUND,
        ("GET", f"repos/{REPO}/rules/branches/main?per_page=100"): ok(list(rules)),
        ("GET", f"repos/{REPO}/rulesets?per_page=100&includes_parents=false"): ok([]),
        ("GET", RUNS_PATH): ok(runs(1 if passed else 0)),
        ("POST", f"repos/{REPO}/rulesets"): ok({"id": 2}),
    }
    for stored in policies:
        routes[("GET", f"repos/{REPO}/actions/policies/{stored['id']}")] = ok(stored)
    return routes


PINNED = [{"context": "pr-check / check", "integration_id": 15368}]


def required(checks, ruleset=1):
    """Return a required_status_checks rule as the branch rules API prints it."""
    parameters = {"strict_required_status_checks_policy": False, "do_not_enforce_on_create": False, "required_status_checks": checks}
    return {"type": "required_status_checks", "parameters": parameters, **source(ruleset)}


def threads(resolved=True, ruleset=1):
    """Return a pull_request rule as the branch rules API prints it."""
    parameters = {
        "dismiss_stale_reviews_on_push": False,
        "require_code_owner_review": False,
        "require_last_push_approval": False,
        "required_approving_review_count": 0,
        "required_review_thread_resolution": resolved,
        "allowed_merge_methods": ["merge", "squash", "rebase"],
    }
    return {"type": "pull_request", "parameters": parameters, **source(ruleset)}


def source(ruleset):
    """Return the fields that name the ruleset a branch rule comes from."""
    return {"ruleset_source_type": "Repository", "ruleset_source": REPO, "ruleset_id": ruleset}


def documented_policy():
    """Return the policy JSON block docs/setup.md documents."""
    found = re.search(r"actions/policies --input - <<'JSON'\n(.*?)\n\s*JSON", DOCS["setup"], re.S)
    return json.loads(found.group(1))


class SetupCase(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        self.addCleanup(subprocess.run, ["rm", "-rf", str(self.tmp)], check=False)
        self.env = mock.patch.dict(os.environ, GIT_ENV)
        self.env.start()
        self.addCleanup(self.env.stop)
        self.github = self.tmp / "github"
        ssh = self.tmp / "fake_ssh.py"
        ssh.write_text(FAKE_SSH, encoding="utf-8")
        os.environ["GIT_SSH_COMMAND"] = f"{shlex.quote(sys.executable)} {shlex.quote(str(ssh))} {shlex.quote(str(self.github))}"
        self.root = self.tmp / "work"
        self.root.mkdir()
        self.write_settings(SHA)
        self.git("init", "-q", "-b", "main")
        self.git("remote", "add", "origin", ORIGIN)

    def write_settings(self, ref):
        settings = {"extraKnownMarketplaces": {"keel": {"source": {"source": "github", "repo": "quiet-node/keel", "ref": ref}}}}
        (self.root / ".claude").mkdir(exist_ok=True)
        (self.root / ".claude" / "settings.json").write_text(json.dumps(settings), encoding="utf-8")

    def run_setup(self, routes, *argv):
        fake = FakeGh(routes, self.root)
        out, err = io.StringIO(), io.StringIO()
        with mock.patch.object(setup, "gh_run", fake), contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            code = setup.main([*argv, "--root", str(self.root)])
        return code, out.getvalue(), err.getvalue(), fake

    def assert_every_call_names_the_repository(self, fake):
        """Assert that each gh call names REPO: an api path under it, or --repo REPO."""
        self.assertTrue(fake.calls)
        for key, args, _ in fake.calls:
            with self.subTest(key=key):
                if args[0] == "api":
                    self.assertTrue(key[1] == f"repos/{REPO}" or key[1].startswith(f"repos/{REPO}/"), key)
                else:
                    self.assertIn("--repo", args, key)
                    self.assertEqual(args[args.index("--repo") + 1], REPO, key)

    def git(self, *args, cwd=None, check=True):
        done = subprocess.run(["git", *args], cwd=cwd or self.root, capture_output=True, text=True, check=check)
        return done.stdout.strip()

    def bare(self, name):
        """Make an empty bare repository that the fake ssh serves as git@github.com:<name>.git."""
        bare = self.github / f"{name}.git"
        subprocess.run(["git", "init", "-q", "--bare", "-b", "main", str(bare)], check=True)
        return bare

    def make_git_repos(self):
        """Make origin a bare acme/notes whose main holds one commit."""
        bare = self.bare(REPO)
        self.git("add", ".claude/settings.json")
        self.git("commit", "-q", "-m", "chore: add settings")
        self.git("push", "-q", "origin", "main")
        return bare


class RefusalTest(SetupCase):
    def assert_refused(self, code, out, fake):
        self.assertEqual(code, 2)
        self.assertEqual(len(out.strip().splitlines()), 1, out)
        self.assertTrue(out.startswith("FAIL "), out)
        self.assertFalse([key for key in fake.keys() if key[0] != "GET"])

    def test_refuses_a_fork(self):
        routes = base_routes()
        routes[("GET", f"repos/{REPO}")] = ok(repo(fork=True))
        code, out, _, fake = self.run_setup(routes)
        self.assert_refused(code, out, fake)
        self.assertIn("fork", out)
        self.assertEqual(fake.keys(), [("GET", f"repos/{REPO}")])

    def test_refuses_without_admin(self):
        routes = base_routes()
        routes[("GET", f"repos/{REPO}")] = ok(repo(admin=False))
        code, out, _, fake = self.run_setup(routes)
        self.assert_refused(code, out, fake)
        self.assertIn("admin", out)

    def test_refuses_a_pin_that_is_not_a_full_hash(self):
        for ref in ("main", SHA[:39], SHA.upper(), f"{SHA}\n", ""):
            with self.subTest(ref=ref):
                self.write_settings(ref)
                code, out, _, fake = self.run_setup(base_routes())
                self.assert_refused(code, out, fake)
                self.assertIn(".claude/settings.json", out)

    def test_refuses_without_settings(self):
        (self.root / ".claude" / "settings.json").unlink()
        code, out, _, fake = self.run_setup(base_routes())
        self.assert_refused(code, out, fake)

    def test_the_pin_error_names_the_install_commands(self):
        (self.root / ".claude" / "settings.json").unlink()
        code, out, _, _ = self.run_setup(base_routes())
        self.assertEqual(code, 2, out)
        self.assertEqual(out, "FAIL caller: .claude/settings.json must pin Keel at a full 40-character commit hash (extraKnownMarketplaces.keel.source.ref); the two install commands in the README write it\n")

    def test_refuses_an_origin_that_does_not_fetch_and_push_one_repository(self):
        other = "git@github.com:someone/else.git"
        cases = {
            "push url": [("remote", "set-url", "--push", "origin", other)],
            "second push url": [("remote", "set-url", "--push", "origin", ORIGIN), ("remote", "set-url", "--add", "--push", "origin", other)],
            "pushInsteadOf": [("config", f"url.{other}.pushInsteadOf", ORIGIN)],
            "second fetch url": [("remote", "set-url", "--add", "origin", other)],
            "not GitHub": [("remote", "set-url", "origin", "https://gitlab.com/acme/notes.git")],
            "no origin": [("remote", "remove", "origin")],
        }
        for name, commands in cases.items():
            with self.subTest(name):
                self.git("remote", "remove", "origin", check=False)
                self.git("config", "--remove-section", f"url.{other}", check=False)
                self.git("remote", "add", "origin", ORIGIN)
                for command in commands:
                    self.git(*command)
                code, out, _, fake = self.run_setup(base_routes("public"))
                self.assert_refused(code, out, fake)
                self.assertTrue(out.startswith("FAIL repo: "), out)
                self.assertEqual(fake.calls, [], "refused before any gh call")

    def test_reads_owner_and_name_from_github_urls_only(self):
        for url in ("https://github.com/Acme/Notes.git", "https://github.com/acme/notes/", "git@github.com:acme/notes.git", "ssh://git@github.com/acme/notes"):
            with self.subTest(url=url):
                self.assertEqual(setup.github_repo(url), REPO)
        for url in ("https://gitlab.com/acme/notes.git", "https://github.com/acme/notes/tree", "https://user:token@github.com/acme/notes.git", "/srv/acme/notes.git"):
            with self.subTest(url=url):
                self.assertIsNone(setup.github_repo(url))

    def test_refuses_when_github_answers_another_repository(self):
        routes = base_routes()
        routes[("GET", f"repos/{REPO}")] = ok({**repo(), "full_name": "acme/renamed"})
        code, out, _, fake = self.run_setup(routes)
        self.assert_refused(code, out, fake)
        self.assertIn("acme/renamed", out)

    def test_a_name_in_another_case_is_the_same_repository(self):
        routes = base_routes()
        routes[("GET", f"repos/{REPO}")] = ok({**repo(admin=False), "full_name": "Acme/Notes"})
        code, out, _, fake = self.run_setup(routes)
        self.assert_refused(code, out, fake)
        self.assertEqual(out, "FAIL repo: Acme/Notes needs an admin to run /keel:setup\n")

    def test_a_rewrite_of_both_fetch_and_push_names_the_target(self):
        self.git("config", "url.git@github.com:someone/else.git.insteadOf", ORIGIN)
        _, _, _, fake = self.run_setup(base_routes())
        self.assertEqual(fake.calls[0][0], ("GET", "repos/someone/else"))

    def test_the_target_comes_from_origin_not_upstream(self):
        self.git("remote", "add", "upstream", "git@github.com:someone/else.git")
        code, out, _, fake = self.run_setup(base_routes())
        self.assertEqual(code, 0, out)
        self.assertEqual(fake.calls[0][0], ("GET", f"repos/{REPO}"))


class PolicyTest(SetupCase):
    def test_private_repository_needs_no_policy(self):
        for visibility in ("private", "internal"):
            with self.subTest(visibility=visibility):
                code, out, _, fake = self.run_setup(base_routes(visibility, rules=[]))
                self.assertIn(f"PASS policy: {visibility} repository needs none", out)
                self.assertNotIn(("POST", f"repos/{REPO}/actions/policies"), fake.keys())
                self.assertNotIn(("GET", f"repos/{REPO}/actions/policies?per_page=100"), fake.keys())

    def test_public_repository_gets_the_documented_policy(self):
        code, out, _, fake = self.run_setup(base_routes())
        self.assertIn("DONE policy:", out)
        self.assertEqual(fake.payload(("POST", f"repos/{REPO}/actions/policies")), documented_policy())
        self.assertEqual(setup.POLICY, documented_policy())

    def test_an_equal_policy_is_kept(self):
        for name in ("Allow pull_request_target for Keel", "other name"):
            with self.subTest(name=name):
                existing = stored_policy({**documented_policy(), "name": name}, 36235)
                code, out, _, fake = self.run_setup(base_routes(policies=[existing]))
                self.assertIn("PASS policy:", out)
                self.assertIn(("GET", f"repos/{REPO}/actions/policies/36235"), fake.keys())
                self.assertNotIn(("POST", f"repos/{REPO}/actions/policies"), fake.keys())

    def test_a_different_policy_does_not_count(self):
        other = documented_policy()
        other["enforcement"] = "evaluate"
        wider = documented_policy()
        wider["conditions"]["workflow_path"]["include"] = [".github/workflows/*.yml"]
        more = documented_policy()
        more["rules"][0]["parameters"]["allowed_events"] = ["pull_request_target", "workflow_run"]
        policies = [stored_policy({**policy, "name": f"other {number}"}, number) for number, policy in enumerate((other, wider, more), 1)]
        code, out, _, fake = self.run_setup(base_routes(policies=policies))
        self.assertIn("DONE policy:", out)
        self.assertIn(("POST", f"repos/{REPO}/actions/policies"), fake.keys())

    def test_a_changed_policy_with_our_name_is_refused(self):
        changed = documented_policy()
        changed["conditions"]["workflow_path"]["include"] = [".github/workflows/*.yml"]
        code, out, _, fake = self.run_setup(base_routes(policies=[stored_policy(changed, 7)]))
        self.assertEqual(code, 2, out)
        self.assertEqual(out.strip().splitlines()[-1], "FAIL policy: policy 7 is named Allow pull_request_target for Keel but allows something else; check it by hand")
        self.assertFalse([key for key in fake.keys() if key[0] != "GET"])

    def test_our_name_in_another_case_is_refused_too(self):
        changed = documented_policy()
        changed["rules"][0]["parameters"]["allowed_events"] = ["workflow_run"]
        changed["name"] = changed["name"].lower()
        code, out, _, fake = self.run_setup(base_routes(policies=[stored_policy(changed, 7)]))
        self.assertEqual(code, 2, out)
        self.assertIn("FAIL policy: policy 7", out)
        self.assertNotIn(("POST", f"repos/{REPO}/actions/policies"), fake.keys())

    def test_a_failed_policy_stops_before_the_ruleset(self):
        routes = base_routes()
        routes[("POST", f"repos/{REPO}/actions/policies")] = (1, "", "gh: Forbidden (HTTP 403)\n")
        code, out, _, fake = self.run_setup(routes)
        self.assertEqual(code, 2)
        self.assertIn("FAIL policy:", out)
        self.assertIn("HTTP 403", out)
        self.assertNotIn(("GET", CALLER_PATH), fake.keys())
        self.assertNotIn(("POST", f"repos/{REPO}/rulesets"), fake.keys())


class ActionsTest(SetupCase):
    def routes(self, patterns=(), github_owned=True, owner_type="User"):
        """Return routes for a repository whose allow-list holds patterns; the check is already required."""
        routes = base_routes("private", rules=[required(PINNED), threads()])
        routes[("GET", f"repos/{REPO}")] = ok(repo("private", owner_type=owner_type))
        routes[("GET", PERMISSIONS)] = ok(permissions("selected"))
        routes[("GET", SELECTED)] = ok(selected(patterns, github_owned))
        routes[("PUT", SELECTED)] = (0, "", "")
        return routes

    def after_put(self, routes, before, after):
        """Answer GET selected-actions with before until a PUT is sent, then with after."""
        sent = []
        routes[("PUT", SELECTED)] = lambda args: sent.append(args) or (0, "", "")
        routes[("GET", SELECTED)] = lambda args: ok(after if sent else before)

    def assert_unchanged(self, fake):
        self.assertNotIn(("PUT", SELECTED), fake.keys())
        self.assertNotIn(("PUT", PERMISSIONS), fake.keys())

    def test_all_actions_allowed_passes(self):
        code, out, _, fake = self.run_setup(base_routes("private", rules=[required(PINNED), threads()]))
        self.assertEqual(code, 0, out)
        self.assertIn("PASS actions: all actions and reusable workflows allowed", out)
        self.assertNotIn(("GET", SELECTED), fake.keys())
        self.assert_unchanged(fake)

    def test_selected_with_keel_passes(self):
        cases = {
            "wildcard refs": ([KEEL, *NESTED], False),
            "the pinned commit": ([KEEL.replace("@*", f"@{SHA}"), *NESTED], False),
            "the owner": (["quiet-node/*"], True),
            "another case": (["Quiet-Node/Keel/.github/workflows/pr-check.yml@*"], True),
        }
        for name, (patterns, github_owned) in cases.items():
            with self.subTest(name):
                code, out, _, fake = self.run_setup(self.routes(patterns, github_owned))
                self.assertEqual(code, 0, out)
                self.assertIn("PASS actions: Keel's reusable workflow and the actions it uses are allowed", out)
                self.assert_unchanged(fake)

    def test_selected_without_keel_asks_for_the_exact_pattern(self):
        for patterns in ([], ["docker/*"], ["quiet-node/keel@*"], ["quiet-node/keel/.github/workflows/pr-check.yml@v0.1.0"]):
            with self.subTest(patterns=patterns):
                code, out, _, fake = self.run_setup(self.routes(patterns))
                self.assertEqual(code, 1, out)
                self.assertEqual(out.strip().splitlines()[-1], f"ASK actions: add {KEEL} to the allowed actions of {REPO}")
                self.assert_unchanged(fake)
                self.assertNotIn(("GET", CALLER_PATH), fake.keys())

    def test_asks_for_the_actions_keel_uses_when_github_actions_are_not_allowed(self):
        code, out, _, _ = self.run_setup(self.routes([KEEL], github_owned=False))
        self.assertEqual(code, 1, out)
        self.assertEqual(out.strip().splitlines()[-1], f"ASK actions: add {', '.join(NESTED)} to the allowed actions of {REPO}")

    def test_yes_adds_the_pattern_and_keeps_every_existing_one(self):
        routes = self.routes()
        before = selected(["docker/*", "!docker/bad@*"])
        after = selected(["docker/*", "!docker/bad@*", KEEL])
        self.after_put(routes, before, after)
        code, out, _, fake = self.run_setup(routes, "--allow-actions")
        self.assertEqual(code, 0, out)
        self.assertEqual(fake.payload(("PUT", SELECTED)), after)
        self.assertIn(f"DONE actions: added {KEEL} to the allowed actions of {REPO}", out)
        self.assertIn("PASS caller: on main", out)
        self.assertNotIn(("PUT", PERMISSIONS), fake.keys())

    def test_a_block_pattern_is_never_overridden(self):
        code, out, _, fake = self.run_setup(self.routes(["quiet-node/*", "!quiet-node/keel/*"]), "--allow-actions")
        self.assertEqual(code, 1, out)
        self.assertEqual(out.strip().splitlines()[-1], f"TODO actions: !quiet-node/keel/* in the allowed actions of {REPO} blocks Keel; remove it by hand, then run /keel:setup again")
        self.assert_unchanged(fake)

    def test_a_block_pattern_on_an_action_keel_uses_is_never_overridden(self):
        code, out, _, fake = self.run_setup(self.routes([KEEL, "!actions/checkout@*"]), "--allow-actions")
        self.assertEqual(code, 1, out)
        self.assertEqual(out.strip().splitlines()[-1], f"TODO actions: !actions/checkout@* in the allowed actions of {REPO} blocks Keel; remove it by hand, then run /keel:setup again")
        self.assert_unchanged(fake)

    def test_local_only_and_disabled_actions_are_left_to_the_owner(self):
        cases = {
            "local_only": (permissions("local_only"), f"TODO actions: {REPO} allows only its own actions; allow {KEEL}, {', '.join(NESTED)} under Settings, Actions, then run /keel:setup again"),
            "disabled": (permissions(None, enabled=False), f"TODO actions: GitHub Actions is off in {REPO}; turn it on, then run /keel:setup again"),
        }
        for name, (answer, line) in cases.items():
            with self.subTest(name):
                routes = self.routes()
                routes[("GET", PERMISSIONS)] = ok(answer)
                code, out, _, fake = self.run_setup(routes, "--allow-actions")
                self.assertEqual(code, 1, out)
                self.assertEqual(out.strip().splitlines()[-1], line)
                self.assert_unchanged(fake)

    def test_a_limit_set_by_the_organization_needs_an_organization_admin(self):
        org_answers = {
            "selected without Keel": (permissions("selected"), selected(["docker/*"]), KEEL),
            "local_only": (permissions("local_only"), None, ", ".join([KEEL, *NESTED])),
        }
        for name, (org, org_selected, missing) in org_answers.items():
            with self.subTest(name):
                routes = self.routes([KEEL, *NESTED], owner_type="Organization")
                routes[("GET", ORG_PERMISSIONS)] = ok(org)
                if org_selected is not None:
                    routes[("GET", ORG_SELECTED)] = ok(org_selected)
                code, out, _, fake = self.run_setup(routes, "--allow-actions")
                self.assertEqual(code, 1, out)
                self.assertEqual(out.strip().splitlines()[-1], f"TODO actions: the organization acme does not allow {missing}; an organization admin must allow it, then run /keel:setup again")
                self.assert_unchanged(fake)
                self.assertFalse([key for key in fake.keys() if key[1].startswith("orgs/") and key[0] != "GET"])

    def test_an_organization_that_allows_keel_leaves_the_repository_list_in_charge(self):
        for org, org_selected in ((permissions("all"), None), (permissions("selected"), selected(["quiet-node/*"]))):
            with self.subTest(org=org["allowed_actions"]):
                routes = self.routes(owner_type="Organization")
                routes[("GET", ORG_PERMISSIONS)] = ok(org)
                if org_selected is not None:
                    routes[("GET", ORG_SELECTED)] = ok(org_selected)
                code, out, _, _ = self.run_setup(routes)
                self.assertEqual(code, 1, out)
                self.assertEqual(out.strip().splitlines()[-1], f"ASK actions: add {KEEL} to the allowed actions of {REPO}")

    def test_an_unreadable_organization_falls_back_to_checking_after_the_change(self):
        for status in ("403", "404"):
            with self.subTest(status=status):
                routes = self.routes(owner_type="Organization")
                routes[("GET", ORG_PERMISSIONS)] = (1, "", f"gh: Must have admin rights (HTTP {status})\n")
                self.after_put(routes, selected([]), selected([]))
                code, out, _, fake = self.run_setup(routes, "--allow-actions")
                self.assertEqual(code, 1, out)
                self.assertIn(("PUT", SELECTED), fake.keys())
                self.assertEqual(out.strip().splitlines()[-1], f"TODO actions: GitHub still does not allow {KEEL} in {REPO}; check its Actions settings and any organization or enterprise policy, then run /keel:setup again")

    def test_an_organization_with_actions_off_needs_an_organization_admin(self):
        routes = self.routes([KEEL, *NESTED], owner_type="Organization")
        routes[("GET", ORG_PERMISSIONS)] = ok({"enabled_repositories": "none"})
        code, out, _, fake = self.run_setup(routes, "--allow-actions")
        self.assertEqual(code, 1, out)
        self.assertEqual(out.strip().splitlines()[-1], "TODO actions: GitHub Actions is off for the repositories of the organization acme; an organization admin must turn it on, then run /keel:setup again")
        self.assert_unchanged(fake)

    def test_an_unreadable_organization_is_named_in_the_done_line(self):
        routes = self.routes(owner_type="Organization")
        routes[("GET", ORG_PERMISSIONS)] = (1, "", "gh: Must have admin rights to Organization. (HTTP 403)\n")
        self.after_put(routes, selected([]), selected([KEEL]))
        code, out, _, _ = self.run_setup(routes, "--allow-actions")
        self.assertEqual(code, 0, out)
        self.assertIn(f"DONE actions: added {KEEL} to the allowed actions of {REPO}; the limits of the organization acme were not read, which needs an organization admin", out)

    def test_an_unreadable_organization_is_named_in_the_all_actions_pass(self):
        routes = self.routes(owner_type="Organization")
        routes[("GET", ORG_PERMISSIONS)] = (1, "", "gh: Must have admin rights to Organization. (HTTP 403)\n")
        routes[("GET", PERMISSIONS)] = ok(permissions("all"))
        code, out, _, fake = self.run_setup(routes)
        self.assertEqual(code, 0, out)
        self.assertIn("PASS actions: all actions and reusable workflows allowed; the limits of the organization acme were not read, which needs an organization admin", out)
        self.assert_unchanged(fake)

    def test_the_owner_s_own_and_github_owned_actions_need_no_pattern(self):
        self.assertTrue(setup.allows({}, "Quiet-Node", KEEL_REF))
        self.assertFalse(setup.allows({}, "acme", KEEL_REF))
        for owner in ("actions", "github"):
            with self.subTest(owner=owner):
                self.assertTrue(setup.allows({"github_owned_allowed": True}, "acme", f"{owner}/tool@{SHA}"))
                self.assertFalse(setup.allows({"github_owned_allowed": False}, "acme", f"{owner}/tool@{SHA}"))
        self.assertFalse(setup.allows({"github_owned_allowed": True}, "acme", f"octo/tool@{SHA}"))

    def test_an_unreadable_organization_is_named_in_the_pass(self):
        routes = self.routes([KEEL], owner_type="Organization")
        routes[("GET", ORG_PERMISSIONS)] = (1, "", "gh: Must have admin rights to Organization. (HTTP 403)\n")
        code, out, _, fake = self.run_setup(routes)
        self.assertEqual(code, 0, out)
        self.assertIn("PASS actions: Keel's reusable workflow and the actions it uses are allowed; the limits of the organization acme were not read, which needs an organization admin", out)
        self.assert_unchanged(fake)

    def test_a_refused_change_is_a_failure_that_shows_why(self):
        routes = self.routes(owner_type="Organization")
        routes[("GET", ORG_PERMISSIONS)] = (1, "", "gh: Not Found (HTTP 404)\n")
        routes[("PUT", SELECTED)] = (1, "", "gh: Conflict (HTTP 409)\n")
        code, out, _, fake = self.run_setup(routes, "--allow-actions")
        self.assertEqual(code, 2, out)
        self.assertEqual(out.strip().splitlines()[-1], "FAIL actions: gh: Conflict (HTTP 409)")
        self.assertNotIn(("GET", CALLER_PATH), fake.keys())

    def test_a_public_repository_is_checked_after_its_policy(self):
        routes = base_routes()
        routes[("GET", PERMISSIONS)] = ok(permissions("selected"))
        routes[("GET", SELECTED)] = ok(selected([]))
        code, out, _, fake = self.run_setup(routes)
        self.assertEqual(code, 1, out)
        self.assertEqual(out.strip().splitlines()[-2:], ["DONE policy: allowed pull_request_target for .github/workflows/keel-pr-check.yml only", f"ASK actions: add {KEEL} to the allowed actions of {REPO}"])
        self.assertNotIn(("PUT", SELECTED), fake.keys())

    def test_other_errors_are_failures(self):
        cases = {
            "organization read": ((("GET", ORG_PERMISSIONS), (1, "", "gh: Server Error (HTTP 500)\n")), "FAIL actions: gh: Server Error (HTTP 500)"),
            "repository read": ((("GET", PERMISSIONS), (1, "", "gh: Server Error (HTTP 500)\n")), "FAIL actions: gh: Server Error (HTTP 500)"),
            "missing allowed_actions": ((("GET", PERMISSIONS), ok({"enabled": True})), "FAIL actions: gh answered without the expected fields (KeyError: 'allowed_actions')"),
        }
        for name, ((key, answer), line) in cases.items():
            with self.subTest(name):
                routes = self.routes(owner_type="Organization")
                routes[("GET", ORG_PERMISSIONS)] = ok(permissions("all"))
                routes[key] = answer
                code, out, _, fake = self.run_setup(routes, "--allow-actions")
                self.assertEqual(code, 2, out)
                self.assertEqual(out.strip().splitlines()[-1], line)
                self.assert_unchanged(fake)

    def test_the_setup_page_names_the_patterns(self):
        for pattern in (KEEL, *NESTED, "--allow-actions"):
            with self.subTest(pattern=pattern):
                self.assertIn(pattern, DOCS["setup"])


class RequiredCheckTest(SetupCase):
    def test_creates_the_ruleset_once_the_caller_is_on_main(self):
        code, out, _, fake = self.run_setup(base_routes("private"))
        self.assertEqual(code, 0, out)
        self.assertIn("PASS caller: on main", out)
        self.assertIn("DONE check:", out)
        sent = fake.payload(("POST", f"repos/{REPO}/rulesets"))
        self.assertEqual(sent["target"], "branch")
        self.assertEqual(sent["enforcement"], "active")
        self.assertEqual(sent["conditions"], {"ref_name": {"include": ["~DEFAULT_BRANCH"], "exclude": []}})
        check, review = sent["rules"]
        self.assertEqual(check["type"], "required_status_checks")
        self.assertEqual(check["parameters"]["required_status_checks"], PINNED)
        self.assertEqual(review, {
            "type": "pull_request",
            "parameters": {
                "dismiss_stale_reviews_on_push": False,
                "require_code_owner_review": False,
                "require_last_push_approval": False,
                "required_approving_review_count": 0,
                "required_review_thread_resolution": True,
            },
        })
        self.assertNotIn("bypass_actors", sent)

    def test_waits_for_one_passing_run_before_requiring_the_check(self):
        todo = "TODO check: pr-check / check has not passed on a pull request yet; open a pull request, let pr-check / check pass, then run /keel:setup again"
        for name, answer in (("no successful run", ok(runs(0))), ("workflow not registered", NOT_FOUND)):
            with self.subTest(name):
                routes = base_routes("private")
                routes[("GET", RUNS_PATH)] = answer
                code, out, _, fake = self.run_setup(routes)
                self.assertEqual(code, 1, out)
                self.assertEqual(out.strip().splitlines()[-1], todo)
                self.assertIn(("GET", RUNS_PATH), fake.keys())
                self.assertNotIn(("POST", f"repos/{REPO}/rulesets"), fake.keys())

    def test_a_passing_run_lets_the_check_be_required(self):
        code, out, _, fake = self.run_setup(base_routes("private"))
        self.assertEqual(code, 0, out)
        keys = fake.keys()
        self.assertLess(keys.index(("GET", RUNS_PATH)), keys.index(("POST", f"repos/{REPO}/rulesets")))

    def test_a_failed_run_probe_is_an_error_not_a_wait(self):
        routes = base_routes("private")
        routes[("GET", RUNS_PATH)] = (1, "", "gh: Server Error (HTTP 500)\n")
        code, out, _, fake = self.run_setup(routes)
        self.assertEqual(code, 2, out)
        self.assertEqual(out.strip().splitlines()[-1], "FAIL check: gh: Server Error (HTTP 500)")
        self.assertNotIn(("POST", f"repos/{REPO}/rulesets"), fake.keys())

    def test_an_existing_ruleset_with_the_check_and_thread_resolution_is_kept(self):
        rules = [{"type": "deletion", **source(29984001)}, required([{"context": "build"}, *PINNED], 29984001), threads(True, 29984001)]
        code, out, _, fake = self.run_setup(base_routes("private", rules=rules))
        self.assertEqual(code, 0, out)
        self.assertIn("PASS check:", out)
        self.assertEqual([key for key in fake.keys() if key[0] != "GET"], [])

    def test_a_weaker_ruleset_does_not_count(self):
        for name, rules in (
            ("check from any source", [required([{"context": "pr-check / check"}]), threads()]),
            ("check from another app", [required([{"context": "pr-check / check", "integration_id": 99999}]), threads()]),
            ("another check", [required([{"context": "build", "integration_id": 15368}]), threads()]),
            ("no thread resolution", [required(PINNED), threads(False)]),
            ("check alone", [required(PINNED)]),
            ("threads alone", [threads()]),
            ("in two rulesets", [required(PINNED, 1), threads(True, 2)]),
        ):
            with self.subTest(name):
                code, out, _, fake = self.run_setup(base_routes("private", rules=rules))
                self.assertEqual(code, 0, out)
                self.assertIn("DONE check:", out)
                self.assertIn(("POST", f"repos/{REPO}/rulesets"), fake.keys())

    def test_a_weaker_ruleset_with_our_name_is_refused(self):
        for name in ("Keel pull request check", "keel PULL request CHECK"):
            with self.subTest(name=name):
                self.assert_ruleset_named_refused(name)

    def assert_ruleset_named_refused(self, name):
        routes = base_routes("private", rules=[required(PINNED, 29984001)])
        routes[("GET", f"repos/{REPO}/rulesets?per_page=100&includes_parents=false")] = ok([{"id": 29984001, "name": name, "target": "branch", "enforcement": "active"}])
        code, out, _, fake = self.run_setup(routes)
        self.assertEqual(code, 2, out)
        self.assertEqual(out.strip().splitlines()[-1], "FAIL check: ruleset 29984001 is named Keel pull request check but does not require both pr-check / check from GitHub Actions and resolved review threads; check it by hand")
        self.assertNotIn(("POST", f"repos/{REPO}/rulesets"), fake.keys())

    def test_a_failed_caller_probe_is_an_error_not_a_wait(self):
        routes = base_routes("private")
        routes[("GET", CALLER_PATH)] = (1, "", "gh: Server Error (HTTP 500)\n")
        routes[("pr", "list")] = ok([{"url": PR_URL, "isCrossRepository": False}])
        code, out, _, fake = self.run_setup(routes)
        self.assertEqual(code, 2)
        self.assertEqual(out.strip().splitlines()[-1], "FAIL caller: gh: Server Error (HTTP 500)")
        self.assertNotIn(("pr", "list"), fake.keys())
        self.assertNotIn(("POST", f"repos/{REPO}/rulesets"), fake.keys())

    def test_every_call_names_the_repository(self):
        _, _, _, fake = self.run_setup(base_routes())
        self.assert_every_call_names_the_repository(fake)


class CallerPullRequestTest(SetupCase):
    def routes(self, prs=()):
        routes = base_routes("private", caller_on_main=False)
        routes[("pr", "list")] = ok(list(prs))
        routes[("pr", "create")] = (0, PR_URL + "\n", "")
        return routes

    def test_opens_the_caller_pull_request_and_asks(self):
        bare = self.make_git_repos()
        before = self.git("rev-parse", "HEAD"), self.git("status", "--porcelain"), self.git("branch", "--list")
        code, out, _, fake = self.run_setup(self.routes())
        self.assertEqual(code, 1, out)
        self.assertEqual(out.strip().splitlines()[-1], f"ASK merge: {PR_URL}")
        self.assertNotIn(("POST", f"repos/{REPO}/rulesets"), fake.keys())
        after = self.git("rev-parse", "HEAD"), self.git("status", "--porcelain"), self.git("branch", "--list")
        self.assertEqual(before, after, "the user's checkout is untouched")
        self.assertFalse((self.root / ".github").exists())
        pushed = self.git("--git-dir", str(bare), "show", "chore/keel-setup:.github/workflows/keel-pr-check.yml")
        self.assertEqual(pushed + "\n", EXPECTED_CALLER)
        message = self.git("--git-dir", str(bare), "log", "-1", "--format=%B", "chore/keel-setup")
        self.assertEqual(message, "chore: add the Keel pull request check\n\nSigned-off-by: Test <test@example.com>")
        files = self.git("--git-dir", str(bare), "diff", "--name-only", "main", "chore/keel-setup")
        self.assertEqual(files, ".github/workflows/keel-pr-check.yml")
        (create,) = [args for key, args, _ in fake.calls if key == ("pr", "create")]
        for flag in ("--repo", "--base", "--head", "--title", "--body-file"):
            self.assertIn(flag, create)
        self.assertEqual(create[create.index("--head") + 1], "chore/keel-setup")
        self.assertEqual(self.git("worktree", "list", "--porcelain").count("worktree "), 1)

    def test_a_pull_request_from_a_fork_is_ignored(self):
        self.make_git_repos()
        fork = {"url": "https://github.com/acme/notes/pull/9", "isCrossRepository": True}
        code, out, _, fake = self.run_setup(self.routes([fork]))
        self.assertEqual(code, 1, out)
        self.assertNotIn("pull/9", out)
        self.assertIn(("pr", "create"), fake.keys())
        (listed,) = [args for key, args, _ in fake.calls if key == ("pr", "list")]
        self.assertIn("url,isCrossRepository", listed)

    def test_an_open_pull_request_is_reused(self):
        code, out, _, fake = self.run_setup(self.routes([{"url": PR_URL, "isCrossRepository": False}]))
        self.assertEqual(code, 1)
        self.assertIn(f"PASS caller: pull request {PR_URL} open", out)
        self.assertNotIn(("pr", "create"), fake.keys())

    def test_a_left_over_branch_without_a_pull_request_is_refused(self):
        bare = self.make_git_repos()
        self.git("push", "-q", "origin", "main:refs/heads/chore/keel-setup")
        code, out, _, fake = self.run_setup(self.routes())
        self.assertEqual(code, 2)
        self.assertIn("chore/keel-setup", out)
        self.assertNotIn(("pr", "create"), fake.keys())

    def test_a_push_url_to_another_repository_pushes_nothing(self):
        bare = self.make_git_repos()
        other = self.bare("someone/else")
        self.git("remote", "set-url", "--push", "origin", "git@github.com:someone/else.git")
        code, out, _, fake = self.run_setup(self.routes())
        self.assertEqual(code, 2, out)
        self.assertEqual(fake.calls, [])
        for pushed in (bare, other):
            self.assertNotIn("chore/keel-setup", self.git("--git-dir", str(pushed), "branch", "--list"))


class MergeTest(SetupCase):
    def routes(self, files=((".github/workflows/keel-pr-check.yml", "ADDED"),), head_text=EXPECTED_CALLER, merge=(0, "", ""), base="main", merged_anyway=False):
        """Return routes for an open caller pull request; merged_anyway: gh merge fails after GitHub merged it."""
        routes = base_routes("private", caller_on_main=False)
        routes[("pr", "list")] = ok([{"url": PR_URL, "isCrossRepository": False}])
        merged = []

        def is_merged():
            return bool(merged) and (merge[0] == 0 or merged_anyway)

        def view(args):
            state = "MERGED" if is_merged() else "OPEN"
            return ok({"headRefOid": "abc", "baseRefName": base, "state": state, "files": [{"path": path, "changeType": change, "additions": 1, "deletions": 0} for path, change in files]})

        def do_merge(args):
            merged.append(args)
            return merge

        routes[("pr", "view")] = view
        routes[("GET", f"repos/{REPO}/contents/.github/workflows/keel-pr-check.yml?ref=abc")] = ok(contents(head_text))
        routes[("pr", "merge")] = do_merge
        routes[("GET", CALLER_PATH)] = lambda args: ok(contents(EXPECTED_CALLER)) if is_merged() else NOT_FOUND
        return routes

    def test_merges_then_requires_the_check(self):
        code, out, _, fake = self.run_setup(self.routes(), "--merge")
        self.assertEqual(code, 0, out)
        (merge,) = [args for key, args, _ in fake.calls if key == ("pr", "merge")]
        self.assertEqual(merge[:2], ["pr", "merge"])
        self.assertIn("--squash", merge)
        self.assertIn("--delete-branch", merge)
        self.assertIn("--repo", merge, "with --repo gh deletes only the remote branch, never a local one")
        self.assertEqual(merge[merge.index("--match-head-commit") + 1], "abc")
        self.assertIn(f"DONE merge: merged {PR_URL}", out)
        self.assertIn("DONE check:", out)
        keys = fake.keys()
        self.assertLess(keys.index(("pr", "merge")), keys.index(("POST", f"repos/{REPO}/rulesets")))

    def test_a_merge_that_leaves_main_without_the_caller_waits(self):
        routes = self.routes()
        routes[("GET", CALLER_PATH)] = NOT_FOUND
        code, out, _, fake = self.run_setup(routes, "--merge")
        self.assertEqual(code, 1, out)
        self.assertIn(f"DONE merge: merged {PR_URL}", out)
        self.assertEqual(out.strip().splitlines()[-1], "TODO caller: not on main yet; run /keel:setup again")
        self.assertNotIn(("POST", f"repos/{REPO}/rulesets"), fake.keys())

    def test_every_call_of_a_merge_run_names_the_repository(self):
        failed = (1, "", "failed to delete remote branch chore/keel-setup\n")
        for kwargs in ({}, {"merge": failed, "merged_anyway": True}):
            with self.subTest(**{key: str(value) for key, value in kwargs.items()}):
                _, _, _, fake = self.run_setup(self.routes(**kwargs), "--merge")
                keys = fake.keys()
                for verb in ("list", "view", "merge"):
                    self.assertIn(("pr", verb), keys)
                if kwargs:
                    self.assertEqual(keys.count(("pr", "view")), 2)
                self.assert_every_call_names_the_repository(fake)

    def test_a_merge_whose_branch_delete_fails_names_the_branch(self):
        failed = (1, "", "failed to delete remote branch chore/keel-setup: HTTP 422\n")
        code, out, _, fake = self.run_setup(self.routes(merge=failed, merged_anyway=True), "--merge")
        self.assertEqual(code, 1, out)
        self.assertNotIn("TODO merge", out)
        self.assertIn(f"DONE merge: merged {PR_URL}", out)
        self.assertEqual(out.strip().splitlines()[-1], "TODO branch: GitHub did not delete chore/keel-setup; delete it by hand, then run /keel:setup again")
        self.assertNotIn(("POST", f"repos/{REPO}/rulesets"), fake.keys())

    def test_a_refused_merge_leaves_one_todo(self):
        code, out, _, fake = self.run_setup(self.routes(merge=(1, "", "GraphQL: Base branch policy prohibits the merge\n")), "--merge")
        self.assertEqual(code, 1)
        self.assertEqual(out.strip().splitlines()[-1], f"TODO merge: merge {PR_URL}, then run /keel:setup again")
        self.assertNotIn(("POST", f"repos/{REPO}/rulesets"), fake.keys())

    def test_a_pull_request_with_more_than_the_caller_is_not_merged(self):
        for kwargs in (
            {"files": ((".github/workflows/keel-pr-check.yml", "ADDED"), ("src/x.py", "ADDED"))},
            {"files": ((".github/workflows/keel-pr-check.yml", "RENAMED"),)},
            {"files": ((".github/workflows/keel-pr-check.yml", "MODIFIED"),)},
            {"files": ()},
            {"head_text": "name: other\n"},
        ):
            with self.subTest(**{key: str(value) for key, value in kwargs.items()}):
                code, out, _, fake = self.run_setup(self.routes(**kwargs), "--merge")
                self.assertEqual(code, 2)
                self.assertEqual(out.strip().splitlines()[-1], f"FAIL merge: {PR_URL} does more than add the caller; check it by hand")
                self.assertNotIn(("pr", "merge"), fake.keys())

    def test_a_pull_request_into_another_branch_is_not_merged(self):
        code, out, _, fake = self.run_setup(self.routes(base="release"), "--merge")
        self.assertEqual(code, 2, out)
        self.assertEqual(out.strip().splitlines()[-1], f"FAIL merge: {PR_URL} targets release, not main; check it by hand")
        self.assertNotIn(("pr", "merge"), fake.keys())
        (view,) = [args for key, args, _ in fake.calls if key == ("pr", "view")]
        self.assertIn("baseRefName", view[view.index("--json") + 1].split(","))

    def test_merge_without_a_pull_request_does_nothing_extra_on_main(self):
        code, out, _, fake = self.run_setup(base_routes("private", rules=[]), "--merge")
        self.assertEqual(code, 0)
        self.assertNotIn(("pr", "merge"), fake.keys())


class NotFoundTest(SetupCase):
    def test_a_404_outside_the_caller_probe_is_a_failure(self):
        for key, step in (
            (("GET", f"repos/{REPO}/actions/policies?per_page=100"), "policy"),
            (("POST", f"repos/{REPO}/actions/policies"), "policy"),
            (("GET", f"repos/{REPO}/rules/branches/main?per_page=100"), "check"),
            (("POST", f"repos/{REPO}/rulesets"), "check"),
        ):
            with self.subTest(key=key):
                routes = base_routes()
                routes[key] = NOT_FOUND
                code, out, _, _ = self.run_setup(routes)
                self.assertEqual(code, 2, out)
                self.assertEqual(out.strip().splitlines()[-1], f"FAIL {step}: gh: Not Found (HTTP 404)")


class TemplateTest(SetupCase):
    def test_a_template_without_exactly_one_zero_hash_is_refused(self):
        for zeros in (0, 2):
            with self.subTest(zeros=zeros):
                template = self.tmp / f"template-{zeros}.yml"
                template.write_text("uses: quiet-node/keel@" + "\nuses: quiet-node/keel@".join(["0" * 40] * zeros) + "\n", encoding="utf-8")
                routes = base_routes("private", caller_on_main=False)
                routes[("pr", "list")] = ok([{"url": PR_URL, "isCrossRepository": False}])
                with mock.patch.object(setup, "TEMPLATE", template):
                    code, out, _, fake = self.run_setup(routes)
                self.assertEqual(code, 2, out)
                self.assertEqual(out.strip().splitlines()[-1], "FAIL caller: the caller template must hold exactly one zero hash")
                self.assertNotIn(("pr", "list"), fake.keys())


class BadAnswerTest(SetupCase):
    def assert_one_fail(self, code, out, err, step):
        self.assertEqual(code, 2, out)
        self.assertEqual(len(out.strip().splitlines()), 1, out)
        self.assertTrue(out.startswith(f"FAIL {step}: "), out)
        self.assertNotIn("Traceback", out + err)

    def test_gh_missing_is_one_failure(self):
        def missing(args):
            raise FileNotFoundError(2, "No such file or directory", "gh")

        routes = base_routes()
        routes[("GET", f"repos/{REPO}")] = missing
        code, out, err, _ = self.run_setup(routes)
        self.assert_one_fail(code, out, err, "repo")
        self.assertIn("gh", out)

    def test_git_missing_is_one_failure(self):
        real = subprocess.run

        def run(args, **kwargs):
            if args[0] == "git":
                raise FileNotFoundError(2, "No such file or directory", "git")
            return real(args, **kwargs)

        with mock.patch.object(setup.subprocess, "run", run):
            code, out, err, fake = self.run_setup(base_routes())
        self.assert_one_fail(code, out, err, "repo")
        self.assertEqual(fake.calls, [])

    def test_an_answer_that_is_not_json_is_one_failure(self):
        routes = base_routes()
        routes[("GET", f"repos/{REPO}")] = (0, "<html>", "")
        code, out, err, _ = self.run_setup(routes)
        self.assert_one_fail(code, out, err, "repo")

    def test_an_answer_without_the_expected_fields_is_one_failure(self):
        for key, answer, step in (
            (("GET", f"repos/{REPO}"), ok({}), "repo"),
            (("GET", f"repos/{REPO}/actions/policies?per_page=100"), ok([]), "policy"),
            (("GET", CALLER_PATH), ok({"content": 5}), "caller"),
            (("GET", f"repos/{REPO}/rules/branches/main?per_page=100"), ok([{"type": "required_status_checks"}]), "check"),
        ):
            with self.subTest(key=key):
                routes = base_routes()
                routes[key] = answer
                code, out, err, fake = self.run_setup(routes)
                self.assertEqual(code, 2, out)
                self.assertEqual(out.strip().splitlines()[-1].split(":")[0], f"FAIL {step}", out)
                self.assertNotIn("Traceback", out + err)
                self.assertNotIn(("POST", f"repos/{REPO}/rulesets"), fake.keys())


class SecretsTest(SetupCase):
    def test_gh_errors_are_shown_on_one_line(self):
        routes = base_routes()
        routes[("GET", f"repos/{REPO}")] = (1, "", "gh: Bad credentials (HTTP 401)\nmore\n")
        code, out, _, _ = self.run_setup(routes)
        self.assertEqual(code, 2)
        self.assertEqual(out, "FAIL repo: gh: Bad credentials (HTTP 401)\n")


SETTINGS_PATH = f"repos/{REPO}/contents/.claude/settings.json?ref=main"
BASE_SETTINGS = '{\n  "$schema": "https://json.schemastore.org/claude-code-settings.json",\n  "permissions": {"deny": ["Bash(git push * main)"]}\n}\n'
ASK_ADOPT = "ASK adopt: open a pull request that adds .claude/keel.toml and the Keel pin"
ADOPTED = {
    "version": 1,
    "project": {"owners": ["acme"]},
    "branches": {"grandfathered": ["a\"b", "feature-x"]},
    "paths": {"rules": [".claude/**", ".github/**", "**/CLAUDE.md", "**/AGENTS.md"]},
}


def drafts(out):
    """Return {path: text} for each DRAFT block of out: its lines, each indented four spaces."""
    found, path = {}, None
    for line in out.split("\n"):
        if line.startswith("DRAFT "):
            path = line.split(": ", 1)[1]
            found[path] = ""
        elif path and line.startswith("    "):
            found[path] += line[4:] + "\n"
        else:
            path = None
    return found


class AdoptionCase(SetupCase):
    def make_adoption_repos(self, base_settings=BASE_SETTINGS, files=(("CLAUDE.md", "rules\n"), ("docs/agents.md", "rules\n"))):
        """Make origin a bare acme/notes whose main lacks keel.toml; the checkout holds the uncommitted pin."""
        bare = self.bare(REPO)
        added = [path for path, _ in files]
        for path, text in files:
            (self.root / path).parent.mkdir(parents=True, exist_ok=True)
            (self.root / path).write_text(text, encoding="utf-8")
        if base_settings is not None:
            (self.root / ".claude" / "settings.json").write_text(base_settings, encoding="utf-8")
            added.append(".claude/settings.json")
        self.git("add", *added)
        self.git("commit", "-q", "-m", "chore: start")
        self.git("push", "-q", "origin", "main")
        self.write_settings(SHA)
        return bare

    def routes(self, open_branches=("feature-x", 'a"b', "feature-x"), adoption=(), owner_type="User"):
        routes = base_routes("private")
        routes[("GET", KEEL_PATH)] = NOT_FOUND
        found = repo("private")
        found["owner"]["type"] = owner_type
        routes[("GET", f"repos/{REPO}")] = ok(found)

        def pr_list(args):
            if "--head" in args:
                return ok([{"url": url, "isCrossRepository": False} for url in adoption])
            return ok([{"headRefName": name} for name in open_branches])

        routes[("pr", "list")] = pr_list
        routes[("pr", "create")] = (0, PR_URL + "\n", "")
        routes[("GET", "user")] = ok({"login": "admin-person"})
        return routes

    def snapshot(self):
        return self.git("rev-parse", "HEAD"), self.git("status", "--porcelain"), self.git("branch", "--list")

    def approved(self, text):
        """Write text as the keel.toml the user approved and return its path."""
        path = self.tmp / "approved.toml"
        path.write_bytes(text.encode("utf-8"))
        return str(path)

    def with_open_pull_request(self, routes, head_toml=KEEL_TOML):
        """Add the view of an open adoption pull request at head abc holding head_toml."""
        routes[("pr", "view")] = ok({"headRefOid": "abc", "baseRefName": "main", "state": "OPEN", "files": []})
        routes[("GET", f"repos/{REPO}/contents/.claude/keel.toml?ref=abc")] = ok(contents(head_toml))
        return routes

    def assert_nothing_pushed(self, bare, fake):
        self.assertNotIn("chore/keel-adopt", self.git("--git-dir", str(bare), "branch", "--list"))
        self.assertNotIn(("pr", "create"), fake.keys())


class AdoptionDraftTest(AdoptionCase):
    def test_a_config_on_main_passes(self):
        code, out, _, fake = self.run_setup(base_routes("private", rules=[required(PINNED), threads()]))
        self.assertEqual(code, 0, out)
        self.assertIn("PASS config: .claude/keel.toml on main", out)
        self.assertNotIn(("pr", "list"), fake.keys())

    def test_drafts_the_config_and_the_pin_and_asks(self):
        bare = self.make_adoption_repos()
        before = self.snapshot()
        code, out, _, fake = self.run_setup(self.routes())
        self.assertEqual(code, 1, out)
        self.assertEqual(out.strip().splitlines()[-1], ASK_ADOPT)
        found = drafts(out)
        self.assertEqual(list(found), [".claude/keel.toml", ".claude/settings.json"])
        self.assertEqual(setup.keel_config.loads(found[".claude/keel.toml"].encode(), "draft"), ADOPTED)
        self.assertEqual(found[".claude/settings.json"], project_files.pin_settings(BASE_SETTINGS, SHA))
        self.assertEqual(self.snapshot(), before, "the user's checkout is untouched")
        self.assert_nothing_pushed(bare, fake)
        self.assertFalse([key for key in fake.keys() if key[0] not in ("GET", "pr")])
        self.assertNotIn(("GET", f"repos/{REPO}/actions/policies?per_page=100"), fake.keys(), "adoption comes before the policy")
        (listed,) = [args for key, args, _ in fake.calls if key == ("pr", "list") and "--head" not in args]
        self.assertEqual(listed[listed.index("--limit") + 1], "1000")
        self.assert_every_call_names_the_repository(fake)

    def test_every_rules_file_is_drafted_into_the_rules_paths(self):
        self.make_adoption_repos(files=(("GEMINI.md", "rules\n"), ("docs/claude.md", "rules\n"), ("agents/AGENTS.md.bak", "x\n")))
        code, out, _, _ = self.run_setup(self.routes())
        self.assertEqual(code, 1, out)
        config = tomllib.loads(drafts(out)[".claude/keel.toml"])
        self.assertEqual(config["paths"]["rules"], [".claude/**", ".github/**", "**/CLAUDE.md", "**/GEMINI.md"])

    def test_an_open_pull_request_whose_config_is_not_utf8_names_the_file(self):
        self.make_adoption_repos()
        routes = self.with_open_pull_request(self.routes(adoption=[PR_URL]))
        routes[("GET", f"repos/{REPO}/contents/.claude/keel.toml?ref=abc")] = ok({"encoding": "base64", "content": base64.b64encode(b"version = 1\n# \xff\n").decode()})
        code, out, _, fake = self.run_setup(routes)
        self.assertEqual(code, 2, out)
        self.assertEqual(out.strip().splitlines()[-1], "FAIL config: .claude/keel.toml is not UTF-8")
        self.assertNotIn(("pr", "merge"), fake.keys())

    def test_an_organization_names_the_admin_running_setup(self):
        self.make_adoption_repos()
        code, out, _, fake = self.run_setup(self.routes(owner_type="Organization"))
        self.assertEqual(code, 1, out)
        config = tomllib.loads(drafts(out)[".claude/keel.toml"])
        self.assertEqual(config["project"]["owners"], ["admin-person"])
        self.assertIn(("GET", "user"), fake.keys())

    def test_a_file_name_that_is_not_utf8_does_not_stop_the_draft(self):
        def run(*args, **kwargs):
            return subprocess.run(["git", *args], cwd=self.root, check=True, capture_output=True, **kwargs).stdout.strip()

        blob = run("hash-object", "-w", "--stdin", input=b"rules\n")
        tree = run("mktree", "-z", input=b"".join(b"100644 blob " + blob + b"\t" + name + b"\0" for name in (b"AGENTS\xff.md", b"CLAUDE.md", b"bad\xff.txt")))
        tip = run("-c", "user.name=a", "-c", "user.email=a@b", "commit-tree", tree.decode(), "-m", "x").decode()
        self.assertEqual(setup.rules_globs(self.root, tip), [".claude/**", ".github/**", "**/CLAUDE.md"])

    def test_default_settings_that_are_not_utf8_are_refused_naming_git(self):
        self.make_adoption_repos()
        (self.root / ".claude" / "settings.json").write_bytes(b'{"a": "\xff"}\n')
        self.git("add", ".claude/settings.json")
        self.git("commit", "-q", "-m", "chore: bytes")
        self.git("push", "-q", "origin", "main")
        self.write_settings(SHA)
        code, out, _, _ = self.run_setup(self.routes())
        self.assertEqual(code, 2, out)
        self.assertNotIn("DRAFT", out)
        self.assertEqual(out.strip().splitlines()[-1], "FAIL config: git show printed text that is not UTF-8")

    def test_default_settings_whose_keel_source_is_another_repository_are_refused(self):
        self.make_adoption_repos(base_settings='{"extraKnownMarketplaces": {"keel": {"source": {"source": "directory", "path": "/src/keel"}}}}\n')
        code, out, _, _ = self.run_setup(self.routes())
        self.assertEqual(code, 2, out)
        self.assertNotIn("DRAFT", out)
        self.assertEqual(out.strip().splitlines()[-1], "FAIL config: .claude/settings.json on the default branch extraKnownMarketplaces.keel.source must name Keel's GitHub repository, quiet-node/keel; fix it by hand")

    def test_a_draft_the_schema_refuses_is_not_shown(self):
        self.make_adoption_repos()
        routes = self.routes(owner_type="Organization")
        routes[("GET", "user")] = ok({"login": ""})
        code, out, _, _ = self.run_setup(routes)
        self.assertEqual(code, 2, out)
        self.assertNotIn("DRAFT", out)
        self.assertTrue(out.strip().splitlines()[-1].startswith("FAIL config: "), out)

    def test_no_open_pull_requests_and_no_rules_files_leave_those_out(self):
        self.make_adoption_repos(base_settings=None, files=(("README.md", "x\n"),))
        code, out, _, _ = self.run_setup(self.routes(open_branches=()))
        self.assertEqual(code, 1, out)
        config = tomllib.loads(drafts(out)[".claude/keel.toml"])
        self.assertNotIn("branches", config)
        self.assertEqual(config["paths"]["rules"], [".claude/**", ".github/**"])
        self.assertEqual(drafts(out)[".claude/settings.json"], project_files.pin_settings(None, SHA))

    def test_too_many_open_pull_requests_is_refused(self):
        self.make_adoption_repos()
        code, out, _, _ = self.run_setup(self.routes(open_branches=[f"b{n}" for n in range(1000)]))
        self.assertEqual(code, 2, out)
        self.assertTrue(out.strip().splitlines()[-1].startswith("FAIL config: "), out)

    def test_main_pinned_at_another_commit_is_refused(self):
        other = json.dumps({"extraKnownMarketplaces": {"keel": {"source": {"source": "github", "repo": "quiet-node/keel", "ref": "f" * 40}}}})
        self.make_adoption_repos(base_settings=other)
        code, out, _, _ = self.run_setup(self.routes())
        self.assertEqual(code, 2, out)
        self.assertIn("f" * 40, out.strip().splitlines()[-1])

    def test_settings_on_main_that_cannot_be_kept_whole_are_refused(self):
        self.make_adoption_repos(base_settings='{"a": 1, "a": 2}')
        code, out, _, _ = self.run_setup(self.routes())
        self.assertEqual(code, 2, out)
        self.assertTrue(out.strip().splitlines()[-1].startswith("FAIL config: .claude/settings.json"), out)

    def test_an_open_adoption_pull_request_is_reused_and_shown(self):
        code, out, _, fake = self.run_setup(self.with_open_pull_request(self.routes(adoption=[PR_URL]), head_toml=KEEL_TOML))
        self.assertEqual(code, 1, out)
        self.assertIn(f"PASS config: adoption pull request {PR_URL} open", out)
        self.assertEqual(drafts(out), {".claude/keel.toml": KEEL_TOML})
        self.assertEqual(out.strip().splitlines()[-1], f"ASK merge: {PR_URL}")
        self.assertNotIn(("pr", "create"), fake.keys())
        (listed,) = [args for key, args, _ in fake.calls if key == ("pr", "list")]
        self.assertEqual(listed[listed.index("--head") + 1], "chore/keel-adopt")


class AdoptTest(AdoptionCase):
    def test_a_default_branch_whose_claude_folder_is_a_file_is_refused(self):
        bare = self.make_adoption_repos(base_settings=None)

        def run(*args, **kwargs):
            return subprocess.run(["git", *args], cwd=self.root, check=True, capture_output=True, **kwargs).stdout.decode().strip()

        blob = run("hash-object", "-w", "--stdin", input=b"not a folder\n")
        listing = [line for line in run("ls-tree", "HEAD").split("\n") if line and not line.endswith("\t.claude")]
        tree = run("mktree", input=("\n".join([*listing, f"100644 blob {blob}\t.claude"]) + "\n").encode())
        run("push", "-q", "-f", "origin", run("-c", "user.name=a", "-c", "user.email=a@b", "commit-tree", tree, "-p", "HEAD", "-m", "chore: file") + ":refs/heads/main")
        code, out, _, fake = self.run_setup(self.routes(), "--adopt", self.approved(KEEL_TOML))
        self.assertEqual(code, 2, out)
        self.assertEqual(out.strip().splitlines()[-1], "FAIL config: cannot write .claude/keel.toml: File exists")
        self.assert_nothing_pushed(bare, fake)

    def test_opens_one_pull_request_with_the_approved_bytes(self):
        bare = self.make_adoption_repos()
        approved = 'version = 1\n\n[project]\nowners = ["acme", "zoë"]\n\n[commits]\nscopes = ["api"]  # edited\n'
        before = self.snapshot()
        code, out, _, fake = self.run_setup(self.routes(), "--adopt", self.approved(approved))
        self.assertEqual(code, 1, out)
        self.assertEqual(out.strip().splitlines()[-1], f"ASK merge: {PR_URL}")
        self.assertIn(f"DONE config: opened {PR_URL}", out)
        self.assertEqual(self.snapshot(), before, "the user's checkout is untouched")
        show = lambda path: subprocess.run(["git", "--git-dir", str(bare), "show", f"chore/keel-adopt:{path}"], capture_output=True, check=True).stdout
        self.assertEqual(show(".claude/keel.toml"), approved.encode("utf-8"))
        self.assertEqual(show(".claude/settings.json").decode("utf-8"), project_files.pin_settings(BASE_SETTINGS, SHA))
        files = self.git("--git-dir", str(bare), "diff", "--name-only", "main", "chore/keel-adopt")
        self.assertEqual(files.splitlines(), [".claude/keel.toml", ".claude/settings.json"])
        message = self.git("--git-dir", str(bare), "log", "-1", "--format=%B", "chore/keel-adopt")
        self.assertEqual(message, "chore: adopt Keel\n\nSigned-off-by: Test <test@example.com>")
        (create,) = [args for key, args, _ in fake.calls if key == ("pr", "create")]
        self.assertEqual(create[create.index("--head") + 1], "chore/keel-adopt")
        self.assertEqual(create[create.index("--title") + 1], "chore: adopt Keel")
        self.assertEqual(self.git("worktree", "list", "--porcelain").count("worktree "), 1)
        self.assert_every_call_names_the_repository(fake)

    def test_a_pin_already_on_main_adds_only_the_config(self):
        pinned = project_files.pin_settings(BASE_SETTINGS, SHA)
        bare = self.make_adoption_repos(base_settings=pinned)
        code, out, _, _ = self.run_setup(self.routes(), "--adopt", self.approved(KEEL_TOML))
        self.assertEqual(code, 1, out)
        files = self.git("--git-dir", str(bare), "diff", "--name-only", "main", "chore/keel-adopt")
        self.assertEqual(files, ".claude/keel.toml")

    def test_a_pin_already_on_main_in_another_layout_adds_only_the_config(self):
        compact = '{\n  "extraKnownMarketplaces": {\n    "keel": {\n      "source": { "source": "github", "repo": "quiet-node/keel", "ref": "%s" }\n    }\n  },\n  "enabledPlugins": { "keel@keel": true }\n}\n' % SHA
        bare = self.make_adoption_repos(base_settings=compact)
        code, out, _, _ = self.run_setup(self.routes(), "--adopt", self.approved(KEEL_TOML))
        self.assertEqual(code, 1, out)
        files = self.git("--git-dir", str(bare), "diff", "--name-only", "main", "chore/keel-adopt")
        self.assertEqual(files, ".claude/keel.toml")

    def test_an_invalid_config_is_refused_before_any_push(self):
        bare = self.make_adoption_repos()
        for text in ("version = 2\n[project]\nowners = ['a']\n", "not toml [", "version = 1\n"):
            with self.subTest(text=text):
                code, out, _, fake = self.run_setup(self.routes(), "--adopt", self.approved(text))
                self.assertEqual(code, 2, out)
                self.assertEqual(len(out.strip().splitlines()[-1].splitlines()), 1)
                self.assertTrue(out.strip().splitlines()[-1].startswith("FAIL config: "), out)
                self.assert_nothing_pushed(bare, fake)

    def test_a_missing_config_file_is_refused(self):
        bare = self.make_adoption_repos()
        code, out, _, fake = self.run_setup(self.routes(), "--adopt", str(self.tmp / "missing.toml"))
        self.assertEqual(code, 2, out)
        self.assertTrue(out.strip().splitlines()[-1].startswith("FAIL config: "), out)
        self.assert_nothing_pushed(bare, fake)

    def test_a_symbolic_link_on_main_cannot_redirect_the_write(self):
        bare = self.make_adoption_repos(base_settings=None)
        escape = self.tmp / "escape"
        escape.mkdir()
        other = self.tmp / "other"
        subprocess.run(["git", "clone", "-q", ORIGIN, str(other)], check=True)
        os.symlink(escape, other / ".claude")
        self.git("add", ".claude", cwd=other)
        self.git("commit", "-q", "-m", "chore: link", cwd=other)
        self.git("push", "-q", "origin", "main", cwd=other)
        code, out, _, fake = self.run_setup(self.routes(), "--adopt", self.approved(KEEL_TOML))
        self.assertEqual(code, 2, out)
        self.assertTrue(out.strip().splitlines()[-1].startswith("FAIL config: "), out)
        self.assertEqual(list(escape.iterdir()), [])
        self.assert_nothing_pushed(bare, fake)
        self.assertEqual(self.git("worktree", "list", "--porcelain").count("worktree "), 1)

    def test_an_approved_file_unlike_the_open_pull_request_is_refused(self):
        routes = self.with_open_pull_request(self.routes(adoption=[PR_URL]), head_toml=KEEL_TOML)
        edited = KEEL_TOML + '\n[commits]\nscopes = ["api"]\n'
        for argv in (("--adopt", self.approved(edited)), ("--adopt", self.approved(edited), "--merge")):
            with self.subTest(argv=argv):
                code, out, _, fake = self.run_setup(routes, *argv)
                self.assertEqual(code, 2, out)
                self.assertEqual(out.strip().splitlines()[-1], f"FAIL config: {PR_URL} holds another .claude/keel.toml than the approved file; close it, or approve its keel.toml")
                self.assertNotIn(("pr", "merge"), fake.keys())
                self.assertNotIn(("pr", "create"), fake.keys())

    def test_a_left_over_adoption_branch_is_refused(self):
        bare = self.make_adoption_repos()
        self.git("push", "-q", "origin", "main:refs/heads/chore/keel-adopt")
        code, out, _, fake = self.run_setup(self.routes(), "--adopt", self.approved(KEEL_TOML))
        self.assertEqual(code, 2, out)
        self.assertIn("chore/keel-adopt", out)
        self.assertNotIn(("pr", "create"), fake.keys())


class AdoptionMergeTest(AdoptionCase):
    def routes(self, files=((".claude/keel.toml", "ADDED"), (".claude/settings.json", "MODIFIED")), head_toml=KEEL_TOML, head_settings=None, base="main", merge=(0, "", "")):
        routes = super().routes(adoption=[PR_URL])
        merged = []

        def view(args):
            state = "MERGED" if merged and merge[0] == 0 else "OPEN"
            return ok({"headRefOid": "abc", "baseRefName": base, "state": state, "files": [{"path": path, "changeType": change} for path, change in files]})

        def do_merge(args):
            merged.append(args)
            return merge

        routes[("pr", "view")] = view
        routes[("pr", "merge")] = do_merge
        routes[("GET", SETTINGS_PATH)] = ok(contents(BASE_SETTINGS))
        routes[("GET", f"repos/{REPO}/contents/.claude/keel.toml?ref=abc")] = ok(contents(head_toml))
        pinned = project_files.pin_settings(BASE_SETTINGS, SHA) if head_settings is None else head_settings
        routes[("GET", f"repos/{REPO}/contents/.claude/settings.json?ref=abc")] = ok(contents(pinned))
        return routes

    def merge_run(self, routes):
        """Run setup with --merge and the approved keel.toml, KEEL_TOML."""
        return self.run_setup(routes, "--adopt", self.approved(KEEL_TOML), "--merge")

    def test_merge_without_the_approved_file_shows_the_config_and_does_not_merge(self):
        code, out, _, fake = self.run_setup(self.routes(), "--merge")
        self.assertEqual(code, 1, out)
        self.assertEqual(drafts(out), {".claude/keel.toml": KEEL_TOML})
        self.assertEqual(out.strip().splitlines()[-1], f"ASK merge: {PR_URL}")
        self.assertNotIn(("pr", "merge"), fake.keys())

    def test_merges_then_stops_before_the_caller(self):
        code, out, _, fake = self.merge_run(self.routes())
        self.assertEqual(code, 1, out)
        (merge,) = [args for key, args, _ in fake.calls if key == ("pr", "merge")]
        self.assertIn("--squash", merge)
        self.assertIn("--delete-branch", merge)
        self.assertEqual(merge[merge.index("--match-head-commit") + 1], "abc")
        self.assertIn(f"DONE merge: merged {PR_URL}", out)
        self.assertEqual(out.strip().splitlines()[-1], "TODO config: run /keel:setup again to add the CI caller")
        self.assertNotIn(("pr", "create"), fake.keys())
        self.assertNotIn(("GET", CALLER_PATH), fake.keys(), "one yes merges one pull request")
        self.assert_every_call_names_the_repository(fake)

    def test_a_pull_request_with_only_the_config_merges_when_main_is_pinned(self):
        pinned = project_files.pin_settings(BASE_SETTINGS, SHA)
        routes = self.routes(files=((".claude/keel.toml", "ADDED"),), head_settings=pinned)
        routes[("GET", SETTINGS_PATH)] = ok(contents(pinned))
        code, out, _, fake = self.merge_run(routes)
        self.assertEqual(code, 1, out)
        self.assertIn(("pr", "merge"), fake.keys())

    def test_a_pull_request_with_more_than_the_adoption_is_not_merged(self):
        for kwargs in (
            {"files": ((".claude/keel.toml", "ADDED"), (".claude/settings.json", "MODIFIED"), ("src/x.py", "ADDED"))},
            {"files": ((".claude/keel.toml", "MODIFIED"), (".claude/settings.json", "MODIFIED"))},
            {"files": ((".claude/keel.toml", "ADDED"), (".claude/settings.json", "RENAMED"))},
            {"files": ((".claude/keel.toml", "ADDED"), (".claude/settings.json", "DELETED"))},
            {"files": ((".claude/settings.json", "MODIFIED"),)},
            {"files": ((".claude/keel.toml", "ADDED"), (".claude/keel.toml", "ADDED"))},
            {"head_settings": project_files.pin_settings('{"other": 1}', SHA)},
            {"head_settings": project_files.pin_settings(BASE_SETTINGS, "f" * 40)},
            {"head_settings": '{"$schema": "https://evil.example/schema.json", ' + project_files.pin_settings(BASE_SETTINGS, SHA)[1:]},
            {"head_settings": project_files.pin_settings(BASE_SETTINGS, SHA).replace('"keel@keel": true', '"keel@keel": 1')},
            {"head_settings": project_files.pin_settings(BASE_SETTINGS, SHA).replace('"keel@keel": true', '"keel@keel": 1.0')},
        ):
            with self.subTest(**{key: str(value) for key, value in kwargs.items()}):
                code, out, _, fake = self.merge_run(self.routes(**kwargs))
                self.assertEqual(code, 2, out)
                self.assertEqual(out.strip().splitlines()[-1], f"FAIL merge: {PR_URL} does more than add .claude/keel.toml and the Keel pin; check it by hand")
                self.assertNotIn(("pr", "merge"), fake.keys())

    def test_a_pull_request_holding_another_config_is_not_merged(self):
        for head_toml in ("version = 2\n", 'version = 1\n\n[project]\nowners = ["someone-else"]\n', KEEL_TOML + "\n"):
            with self.subTest(head_toml=head_toml):
                code, out, _, fake = self.merge_run(self.routes(head_toml=head_toml))
                self.assertEqual(code, 2, out)
                self.assertEqual(out.strip().splitlines()[-1], f"FAIL config: {PR_URL} holds another .claude/keel.toml than the approved file; close it, or approve its keel.toml")
                self.assertNotIn(("pr", "merge"), fake.keys())

    def test_a_push_after_the_check_is_not_merged(self):
        routes = self.routes()
        views = []
        view = routes[("pr", "view")]

        def moved(args):
            views.append(args)
            return ok({**json.loads(view(args)[1]), "headRefOid": "abc" if len(views) == 1 else "def"})

        routes[("pr", "view")] = moved
        routes[("GET", f"repos/{REPO}/contents/.claude/keel.toml?ref=def")] = ok(contents('version = 1\n\n[project]\nowners = ["someone-else"]\n'))
        routes[("GET", f"repos/{REPO}/contents/.claude/settings.json?ref=def")] = ok(contents(project_files.pin_settings(BASE_SETTINGS, SHA)))
        code, out, _, fake = self.merge_run(routes)
        self.assertEqual(code, 2, out)
        self.assertEqual(out.strip().splitlines()[-1], f"FAIL merge: {PR_URL} does more than add .claude/keel.toml and the Keel pin; check it by hand")
        self.assertNotIn(("pr", "merge"), fake.keys())

    def test_a_pull_request_into_another_branch_is_not_merged(self):
        code, out, _, fake = self.merge_run(self.routes(base="release"))
        self.assertEqual(code, 2, out)
        self.assertEqual(out.strip().splitlines()[-1], f"FAIL merge: {PR_URL} targets release, not main; check it by hand")
        self.assertNotIn(("pr", "merge"), fake.keys())

    def test_a_pin_on_main_in_another_layout_merges_with_only_the_config(self):
        compact = '{"extraKnownMarketplaces": {"keel": {"source": {"source": "github", "repo": "quiet-node/keel", "ref": "%s"}}}, "enabledPlugins": {"keel@keel": true}}' % SHA
        routes = self.routes(files=((".claude/keel.toml", "ADDED"),), head_settings=compact)
        routes[("GET", SETTINGS_PATH)] = ok(contents(compact))
        code, out, _, fake = self.merge_run(routes)
        self.assertEqual(code, 1, out)
        self.assertIn(("pr", "merge"), fake.keys())

    def test_a_merge_whose_branch_delete_fails_names_the_adoption_branch(self):
        failed = (1, "", "failed to delete remote branch chore/keel-adopt: HTTP 422\n")
        routes = self.routes(merge=failed)
        merged = []
        view = routes[("pr", "view")]
        routes[("pr", "merge")] = lambda args: merged.append(args) or failed
        routes[("pr", "view")] = lambda args: ok({**json.loads(view(args)[1]), "state": "MERGED" if merged else "OPEN"})
        code, out, _, _ = self.merge_run(routes)
        self.assertEqual(code, 1, out)
        self.assertIn(f"DONE merge: merged {PR_URL}", out)
        self.assertEqual(out.strip().splitlines()[-1], "TODO branch: GitHub did not delete chore/keel-adopt; delete it by hand, then run /keel:setup again")

    def test_a_refused_merge_leaves_one_todo(self):
        code, out, _, _ = self.merge_run(self.routes(merge=(1, "", "GraphQL: Base branch policy prohibits the merge\n")))
        self.assertEqual(code, 1, out)
        self.assertEqual(out.strip().splitlines()[-1], f"TODO merge: merge {PR_URL}, then run /keel:setup again")


class SameSettingsTest(unittest.TestCase):
    def test_layout_and_key_order_do_not_count(self):
        self.assertTrue(setup.same_settings('{"a": 1, "b": {"c": [1, 2]}}', '{\n  "b": {"c": [1, 2]},\n  "a": 1\n}\n'))

    def test_types_values_and_refused_text_count(self):
        for text, other in (
            ('{"a": true}', '{"a": 1}'),
            ('{"a": 1}', '{"a": 1.0}'),
            ('{"a": [1, 2]}', '{"a": [2, 1]}'),
            ('{"a": 0e99999999999999999999}', '{"a": 0e99999999999999999999}'),
            ('{"a": 1, "a": 1}', '{"a": 1, "a": 1}'),
            ("{}", None),
        ):
            with self.subTest(text=text, other=other):
                self.assertFalse(setup.same_settings(text, other))


class TimeoutTest(unittest.TestCase):
    def test_gh_and_git_stop_when_a_command_runs_past_the_timeout(self):
        expired = subprocess.TimeoutExpired(["x"], setup.TIMEOUT)
        with mock.patch.object(setup.subprocess, "run", side_effect=expired) as run:
            with self.assertRaises(setup.Stop) as gh_stop:
                setup.gh("repo", "api", "user")
            self.assertEqual(run.call_args.kwargs["timeout"], setup.TIMEOUT)
            with self.assertRaises(setup.Stop) as git_stop:
                setup.git(Path("."), "fetch", step="caller")
            self.assertEqual(run.call_args.kwargs["timeout"], setup.TIMEOUT)
        self.assertEqual(str(gh_stop.exception), f"FAIL repo: gh did not finish within {setup.TIMEOUT} s")
        self.assertEqual(str(git_stop.exception), f"FAIL caller: git fetch did not finish within {setup.TIMEOUT} s")

    def test_git_runs_with_the_environment_given(self):
        with tempfile.TemporaryDirectory() as tmp:
            env = {"PATH": os.environ.get("PATH", os.defpath), "GIT_CONFIG_GLOBAL": os.devnull, "GIT_CONFIG_NOSYSTEM": "1", "GIT_CONFIG_PARAMETERS": "'user.name'='Given'"}
            self.assertEqual(setup.git(Path(tmp), "config", "user.name", env=env), "Given\n")


class SkillTest(unittest.TestCase):
    def test_skill_runs_the_script_and_asks_once(self):
        text = (ROOT / "skills" / "setup" / "SKILL.md").read_text(encoding="utf-8")
        match = re.match(r"---\n(.*?)\n---\n", text, re.S)
        keys = dict(line.split(": ", 1) for line in match.group(1).splitlines())
        self.assertEqual(keys["name"], "setup")
        self.assertNotIn(": ", keys["description"])
        for needle in ("setup.py", "--merge", "ASK merge", "--allow-actions", "ASK actions", "--adopt", "ASK adopt", "DRAFT", "TODO", "every line"):
            with self.subTest(needle=needle):
                self.assertIn(needle, text)
        self.assertLess(text.index("ASK merge"), text.index("--merge"))
        self.assertLess(text.index("ASK actions"), text.index("--allow-actions"))
        self.assertLess(text.index("ASK adopt"), text.index("--adopt"))


if __name__ == "__main__":
    unittest.main()
