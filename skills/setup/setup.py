#!/usr/bin/env python3
"""Turn on the Keel pull request check in the repository whose checkout is --root.

    setup.py [--adopt FILE] [--allow-actions] [--merge] [--root DIR]

Steps, in order, each printing one line `PASS|DONE|ASK|TODO|FAIL <step>: <text>`; a draft adds
`DRAFT <step>: <path>` lines, each followed by the drafted file with every line indented four spaces:

1. repo: the GitHub repository that remote origin of --root fetches from and pushes to, after
   insteadOf, pushInsteadOf and pushurl; refused unless every such URL names that one repository,
   GitHub answers with that name, it is not a fork, and the user is an admin. Nothing is written
   before this step passes, and every gh call names the repository explicitly, or its
   organization for the read-only organization calls of the actions step, except the one that
   reads the signed-in user's login.
2. config: when the default branch has no .claude/keel.toml, the adoption pull request. Without
   --adopt the run drafts keel.toml from what the repository shows (version, project.owners,
   branches.grandfathered, paths.rules) and the .claude/settings.json of the default branch with
   the checkout's Keel pin added, prints both, and stops with `ASK adopt`. With --adopt FILE it
   commits FILE, the keel.toml the user approved, byte for byte, beside that settings.json, on
   the branch chore/keel-adopt, opens a pull request, and stops with `ASK merge: <url>`. With
   --adopt FILE and --merge it squash merges that pull request once it adds exactly FILE and the
   pin and does nothing else, then stops, so one --merge never merges two pull requests. An open
   adoption pull request that holds another keel.toml than FILE is refused; without --adopt, the
   run prints the open pull request's keel.toml as a draft and asks.
3. policy: in a public repository, the Actions policy that allows pull_request_target for the
   caller workflow only. GitHub blocks that event in public repositories by default. An equal
   policy under any name counts; one with POLICY's name and other content is refused.
4. actions: the repository's allowed actions let Keel's reusable workflow and every action it uses
   run. When a selected list leaves one out, the run stops with `ASK actions: add <patterns>`; with
   --allow-actions it adds one `<owner>/<path>@*` pattern each and keeps every pattern already
   there. A ! pattern that blocks Keel, a local_only setting, or an organization's list that
   leaves Keel out is left to the owner or an organization admin with a TODO: organization and
   enterprise settings are read, never changed.
5. caller: when the default branch has no caller, commit it pinned at the full hash
   `.claude/settings.json` pins Keel at, in a temporary detached worktree, push it to the branch
   chore/keel-setup, and open a pull request. The user's checkout is never changed. Without
   --merge the run stops with `ASK merge: <url>`; with --merge it squash merges that pull request
   once it targets the default branch and adds the caller and does nothing else, and deletes the
   remote branch.
6. check: once the caller is on the default branch, a ruleset that requires the check from the
   GitHub Actions app and every review conversation resolved before a merge; a ruleset that
   lacks either, or requires the check from any other source, does not count. It waits
   for the merge because pull_request_target runs the default branch's copy of the caller: the
   pull request that adds the caller cannot report the check, so requiring it earlier would block
   that pull request forever. It also waits for one successful pull_request_target run of the
   caller, since a required check that cannot pass blocks every merge.

Running again changes nothing already set. Exit 0 when every step is set, 1 when a step waits for
the user (ASK or TODO), 2 when a step is refused or fails, including when gh or git cannot run or
gh answers with something other than the JSON expected. JSON reaches gh only through --input
files. Python 3 standard library only.
"""

import argparse
import base64
import json
import re
import subprocess
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "shared"))  # the shared modules live in shared/, beside skills/

import keel_config  # noqa: E402
import project_files  # noqa: E402

ROOT = Path(".")  # the project's checkout; main sets it from --root
STEP = "repo"  # the step of the last gh call, named when its answer lacks a field
CALLER = ".github/workflows/keel-pr-check.yml"
TEMPLATE = Path(__file__).resolve().parents[1] / "pr-check" / "keel-pr-check.yml"
REUSABLE = Path(__file__).resolve().parents[2] / ".github" / "workflows" / "pr-check.yml"
KEEL_WORKFLOW = "quiet-node/keel/.github/workflows/pr-check.yml"
USES = re.compile(r"^\s*(?:-\s*)?uses:\s*([^\s#]+)", re.MULTILINE)
DENIED = re.compile(r"\(HTTP 40[34]\)")
ZEROS = "0" * 40
TIMEOUT = 300  # seconds any one gh or git command may run
FULL_SHA = re.compile(r"[0-9a-f]{40}", re.ASCII)
GITHUB_URL = re.compile(r"(?:https://github\.com/|git@github\.com:|ssh://git@github\.com/)([\w.-]+/[\w.-]+?)(?:\.git)?/?", re.ASCII)
BRANCH = "chore/keel-setup"
TITLE = "chore: add the Keel pull request check"
KEEL_TOML = ".claude/keel.toml"
SETTINGS = ".claude/settings.json"
ADOPT_BRANCH = "chore/keel-adopt"
ADOPT_TITLE = "chore: adopt Keel"
ADOPTION = f"add {KEEL_TOML} and the Keel pin"
OPEN_LIMIT = 1000  # open pull requests read for branches.grandfathered; reaching it is refused
RULES_FILES = ("CLAUDE.md", "AGENTS.md", "GEMINI.md")  # agent instruction files drafted into paths.rules wherever found
CHECK = "pr-check / check"  # the caller's job pr-check, then the reusable workflow's job check
ACTIONS_APP_ID = 15368  # the GitHub Actions app, so only an Actions run can report the check
POLICY = {
    "name": "Allow pull_request_target for Keel",
    "enforcement": "active",
    "conditions": {"workflow_path": {"include": [CALLER], "exclude": []}},
    "rules": [{"type": "restrict_action_events", "parameters": {"allowed_events": ["pull_request_target"]}}],
}
RULESET = {
    "name": "Keel pull request check",
    "target": "branch",
    "enforcement": "active",
    "conditions": {"ref_name": {"include": ["~DEFAULT_BRANCH"], "exclude": []}},
    "rules": [
        {
            "type": "required_status_checks",
            "parameters": {
                "strict_required_status_checks_policy": False,
                "required_status_checks": [{"context": CHECK, "integration_id": ACTIONS_APP_ID}],
            },
        },
        {
            # Every review conversation, such as a Keel review thread, is resolved before a merge.
            # The other parameters are the ones the REST API requires, left off.
            "type": "pull_request",
            "parameters": {
                "dismiss_stale_reviews_on_push": False,
                "require_code_owner_review": False,
                "require_last_push_approval": False,
                "required_approving_review_count": 0,
                "required_review_thread_resolution": True,
            },
        },
    ],
}


class Stop(Exception):
    """A step that is refused or fails; the message is the line to print."""


class NotFound(Exception):
    """gh answered HTTP 404."""


class Wait(Exception):
    """A step that waits for the user; the message is the line to print."""


def gh_run(args, cwd):
    """Run gh with args in cwd, no shell, for at most TIMEOUT seconds; return (exit code, stdout, stderr)."""
    done = subprocess.run(["gh", *args], cwd=cwd, capture_output=True, text=True, check=False, timeout=TIMEOUT)
    return done.returncode, done.stdout, done.stderr


def gh(step, *args, payload=None, missing_ok=False):
    """Run gh in ROOT and return its stdout; raise Stop on failure, or NotFound on HTTP 404 with missing_ok."""
    global STEP
    STEP = step
    with tempfile.NamedTemporaryFile("w", suffix=".json", encoding="utf-8") as sent:
        if payload is not None:
            json.dump(payload, sent)
            sent.flush()
            args = (*args, "--input", sent.name)
        try:
            code, out, err = gh_run(list(args), ROOT)
        except OSError as error:
            raise Stop(f"FAIL {step}: cannot run gh: {error.strerror}; install the GitHub CLI") from None
        except subprocess.TimeoutExpired:
            raise Stop(f"FAIL {step}: gh did not finish within {TIMEOUT} s") from None
    if code == 0:
        return out
    if missing_ok and "(HTTP 404)" in err:
        raise NotFound()
    first = err.strip().splitlines()[0] if err.strip() else f"gh exited {code}"
    raise Stop(f"FAIL {step}: {first}")


def gh_json(step, *args, payload=None, missing_ok=False):
    """Run gh and parse its stdout as JSON; raise Stop when it is not JSON."""
    out = gh(step, *args, payload=payload, missing_ok=missing_ok)
    try:
        return json.loads(out)
    except ValueError:
        raise Stop(f"FAIL {step}: gh printed something that is not JSON") from None


def subcommand(args):
    """Return the git subcommand of args, skipping the options before it and the value each -c or -C takes."""
    rest = iter(args)
    for arg in rest:
        if arg in ("-c", "-C"):
            next(rest, None)
        elif not arg.startswith("-"):
            return arg
    return args[0]


def git(root, *args, step="caller", errors="strict", env=None):
    """Run git in root, with env or else this process's environment, for at most TIMEOUT seconds; return its stdout, decoded as UTF-8 with errors; raise Stop on failure naming the subcommand."""
    name = subcommand(args)
    try:
        done = subprocess.run(["git", *args], cwd=root, capture_output=True, encoding="utf-8", errors=errors, check=False, timeout=TIMEOUT, env=env)
    except OSError as error:
        raise Stop(f"FAIL {step}: cannot run git: {error.strerror}") from None
    except subprocess.TimeoutExpired:
        raise Stop(f"FAIL {step}: git {name} did not finish within {TIMEOUT} s") from None
    except UnicodeDecodeError:
        raise Stop(f"FAIL {step}: git {name} printed text that is not UTF-8") from None
    if done.returncode != 0:
        raise Stop(f"FAIL {step}: git {name} failed: {done.stderr.strip().splitlines()[-1] if done.stderr.strip() else done.returncode}")
    return done.stdout


def keel_sha(root):
    """Return the full Keel commit .claude/settings.json pins; raise Stop unless it is 40 hex."""
    try:
        settings = json.loads((root / ".claude" / "settings.json").read_text(encoding="utf-8"))
        ref = settings["extraKnownMarketplaces"]["keel"]["source"]["ref"]
    except (OSError, ValueError, KeyError, TypeError):
        ref = None
    if not isinstance(ref, str) or not FULL_SHA.fullmatch(ref):
        raise Stop("FAIL caller: .claude/settings.json must pin Keel at a full 40-character commit hash (extraKnownMarketplaces.keel.source.ref); the two install commands in the README write it")
    return ref


def caller_text(sha):
    """Return the caller workflow pinned at sha."""
    template = TEMPLATE.read_text(encoding="utf-8")
    if template.count(ZEROS) != 1:
        raise Stop("FAIL caller: the caller template must hold exactly one zero hash")
    return template.replace(ZEROS, sha)


def github_repo(url):
    """Return owner/name, lowercased, of a GitHub URL, or None for any other URL."""
    found = GITHUB_URL.fullmatch(url)
    return found.group(1).lower() if found else None


def target_repo(root):
    """Return the owner/name that origin fetches from and pushes to; raise Stop unless every URL names it."""
    urls = git(root, "remote", "get-url", "--all", "origin", step="repo").split()
    urls += git(root, "remote", "get-url", "--push", "--all", "origin", step="repo").split()
    names = {github_repo(url) for url in urls}
    if len(names) != 1 or None in names:
        raise Stop("FAIL repo: remote origin must fetch from and push to one GitHub repository (see git remote get-url --all, with and without --push)")
    return names.pop()


def check_repo(target, admin=True, command="/keel:setup"):
    """Return the repository JSON of target; raise Stop for another name, a fork, or, with admin, a user who is not an admin.

    command names the Keel command that runs this check, in the line that tells the user what to run.
    """
    info = gh_json("repo", "api", f"repos/{target}")
    name = info["full_name"]
    if name.lower() != target:
        raise Stop(f"FAIL repo: origin names {target} but GitHub answers {name}; point origin at {name}")
    if info.get("fork"):
        raise Stop(f"FAIL repo: {name} is a fork; run {command} in the repository it was forked from")
    if admin and (info.get("permissions") or {}).get("admin") is not True:
        raise Stop(f"FAIL repo: {name} needs an admin to run {command}")
    print(f"PASS repo: {name}, {info['visibility']}{', admin' if admin else ''}")
    return info


def same_policy(policy):
    """Return True when policy allows pull_request_target for the caller exactly as POLICY does."""
    return all(policy.get(key) == POLICY[key] for key in ("enforcement", "conditions", "rules"))


def ensure_policy(repo):
    """Allow pull_request_target for the caller in a public repository."""
    if repo["visibility"] != "public":
        print(f"PASS policy: {repo['visibility']} repository needs none")
        return
    name = repo["full_name"]
    listed = gh_json("policy", "api", f"repos/{name}/actions/policies?per_page=100")
    # The list holds summaries without conditions or rules, so each policy is read in full.
    stored = [gh_json("policy", "api", f"repos/{name}/actions/policies/{summary['id']}") for summary in listed["policies"]]
    if any(same_policy(policy) for policy in stored):
        print(f"PASS policy: pull_request_target already allowed for {CALLER}")
        return
    for policy in stored:
        if policy["name"].lower() == POLICY["name"].lower():
            raise Stop(f"FAIL policy: policy {policy['id']} is named {POLICY['name']} but allows something else; check it by hand")
    gh("policy", "api", "--method", "POST", f"repos/{name}/actions/policies", payload=POLICY)
    print(f"DONE policy: allowed pull_request_target for {CALLER} only")


def matches(pattern, ref):
    """Return True when an allow-list pattern, where * matches any run of characters, matches ref, ignoring case."""
    return re.fullmatch(".*".join(map(re.escape, pattern.strip().lower().split("*"))), ref.lower()) is not None


def allows(listed, owner, ref):
    """Return True when the selected-actions JSON listed lets ref run in a repository of owner, unless a ! pattern blocks it."""
    patterns = listed.get("patterns_allowed") or []
    if any(matches(pattern[1:], ref) for pattern in patterns if pattern.startswith("!")):
        return False
    ref_owner = ref.split("/")[0].lower()
    github_owned = listed.get("github_owned_allowed") is True and ref_owner in ("actions", "github")
    return ref_owner == owner.lower() or github_owned or any(matches(pattern, ref) for pattern in patterns if not pattern.startswith("!"))


def allow_list(path):
    """Return (allowed_actions, selected-actions JSON or {}) for path, repos/<name> or orgs/<org>; raise Wait when Actions is off."""
    found = gh_json("actions", "api", f"{path}/actions/permissions")
    if found.get("enabled") is False:
        raise Wait(f"TODO actions: GitHub Actions is off in {path.split('/', 1)[1]}; turn it on, then run /keel:setup again")
    if found.get("enabled_repositories") == "none":  # an organization answers this instead of enabled
        raise Wait(f"TODO actions: GitHub Actions is off for the repositories of the organization {path.split('/', 1)[1]}; an organization admin must turn it on, then run /keel:setup again")
    allowed = found["allowed_actions"]
    return allowed, gh_json("actions", "api", f"{path}/actions/permissions/selected-actions") if allowed == "selected" else {}


def ensure_actions(repo, sha, add_now):
    """Let Keel's reusable workflow, pinned at sha, and every action it uses run, adding patterns to the repository's allow-list only with add_now.

    Organization and enterprise settings are read, never changed: a repository cannot widen them.
    """
    name, owner = repo["full_name"], repo["owner"]["login"]
    refs = [f"{KEEL_WORKFLOW}@{sha}", *sorted(set(USES.findall(REUSABLE.read_text(encoding="utf-8"))))]

    def missing_from(listed):
        """Return the pattern to add for each ref that listed does not let run."""
        return [f"{ref.split('@')[0]}@*" for ref in refs if not allows(listed, owner, ref)]

    unread = ""
    if repo["owner"]["type"] == "Organization":
        try:
            org_allowed, org_listed = allow_list(f"orgs/{owner}")
        except Stop as error:
            if not DENIED.search(str(error)):
                raise
            # Reading needs an organization admin. The organization may still block Keel, so every
            # PASS or DONE line of this step says its limits were not read.
            org_allowed, unread = "all", f"; the limits of the organization {owner} were not read, which needs an organization admin"
        if org_allowed != "all" and (missing := missing_from(org_listed)):
            raise Wait(f"TODO actions: the organization {owner} does not allow {', '.join(missing)}; an organization admin must allow it, then run /keel:setup again")
    allowed, listed = allow_list(f"repos/{name}")
    if allowed == "all":
        print(f"PASS actions: all actions and reusable workflows allowed{unread}")
        return
    missing = missing_from(listed)
    if not missing:
        print(f"PASS actions: Keel's reusable workflow and the actions it uses are allowed{unread}")
        return
    if allowed != "selected":
        raise Wait(f"TODO actions: {name} allows only its own actions; allow {', '.join(missing)} under Settings, Actions, then run /keel:setup again")
    patterns = listed.get("patterns_allowed") or []
    for pattern in patterns:
        if pattern.startswith("!") and any(matches(pattern[1:], ref) for ref in refs):
            raise Wait(f"TODO actions: {pattern} in the allowed actions of {name} blocks Keel; remove it by hand, then run /keel:setup again")
    if not add_now:
        raise Wait(f"ASK actions: add {', '.join(missing)} to the allowed actions of {name}")
    # The PUT replaces the whole list, so it sends back every field and pattern it read.
    kept = {key: listed[key] for key in ("github_owned_allowed", "verified_allowed") if key in listed}
    gh("actions", "api", "--method", "PUT", f"repos/{name}/actions/permissions/selected-actions", payload={**kept, "patterns_allowed": [*patterns, *missing]})
    if missing_from(gh_json("actions", "api", f"repos/{name}/actions/permissions/selected-actions")):
        raise Wait(f"TODO actions: GitHub still does not allow {', '.join(missing)} in {name}; check its Actions settings and any organization or enterprise policy, then run /keel:setup again")
    print(f"DONE actions: added {', '.join(missing)} to the allowed actions of {name}{unread}")


def file_on(repo, path, ref, step):
    """Return the text of path on ref, or None when it is not there."""
    try:
        found = gh_json(step, "api", f"repos/{repo['full_name']}/contents/{path}?ref={ref}", missing_ok=True)
    except NotFound:
        return None
    try:
        return base64.b64decode(found["content"]).decode("utf-8")
    except UnicodeDecodeError:
        raise Stop(f"FAIL {step}: {path} is not UTF-8") from None


def open_pull_request(repo, branch, step):
    """Return the URL of the open pull request from branch of this repository, never a fork's, or None."""
    found = gh_json(step, "pr", "list", "--repo", repo["full_name"], "--head", branch, "--state", "open", "--json", "url,isCrossRepository")
    own = [pull["url"] for pull in found if pull.get("isCrossRepository") is False]
    return own[0] if own else None


def fetch_tip(root, repo, step):
    """Fetch the default branch from origin and return its tip commit."""
    git(root, "fetch", "--quiet", "--no-tags", "origin", f"refs/heads/{repo['default_branch']}", step=step)
    return git(root, "rev-parse", "FETCH_HEAD", step=step).strip()


def file_at(root, tip, path, step):
    """Return the text of path in commit tip, or None when the commit has no such file."""
    if git(root, "ls-tree", "--name-only", tip, "--", path, step=step).strip() != path:
        return None
    return git(root, "show", f"{tip}:{path}", step=step)


def commit_files(root, tip, branch, title, files, step, command="/keel:setup"):
    """Commit files, {path: text}, on tip in a temporary worktree and push the commit to branch of origin.

    Refuses when branch exists on origin, and when a path or any folder above it is a symbolic
    link in tip, so a link on the default branch cannot send a write outside the worktree. Each
    text is written byte for byte, with no newline translation. The user's checkout is never
    changed. command names the Keel command to run again in a refusal.
    """
    if git(root, "ls-remote", "--heads", "origin", f"refs/heads/{branch}", step=step).strip():
        raise Stop(f"FAIL {step}: branch {branch} exists with no open pull request; delete it or open its pull request, then run {command} again")
    with tempfile.TemporaryDirectory() as tmp:
        tree = Path(tmp) / "tree"
        git(root, "worktree", "add", "--quiet", "--detach", str(tree), tip, step=step)
        try:
            for path, text in files.items():
                place = tree
                for part in Path(path).parts:
                    place = place / part
                    if place.is_symlink():
                        raise Stop(f"FAIL {step}: {path} passes through a symbolic link on the default branch; remove the link, then run {command} again")
                try:
                    place.parent.mkdir(parents=True, exist_ok=True)
                    place.write_text(text, encoding="utf-8", newline="")
                except OSError as error:
                    raise Stop(f"FAIL {step}: cannot write {path}: {error.strerror}") from None
            git(tree, "add", "--", *files, step=step)
            git(tree, "commit", "--quiet", "-s", "-m", title, step=step)
            git(tree, "push", "--quiet", "origin", f"HEAD:refs/heads/{branch}", step=step)
        finally:
            git(root, "worktree", "remove", "--force", str(tree), step=step)


def create_pull_request(repo, branch, title, body, step):
    """Open the pull request from branch into the default branch and return its URL."""
    with tempfile.NamedTemporaryFile("w", suffix=".md", encoding="utf-8") as file:
        file.write(body)
        file.flush()
        out = gh(step, "pr", "create", "--repo", repo["full_name"], "--base", repo["default_branch"], "--head", branch, "--title", title, "--body-file", file.name)
    return out.strip().splitlines()[-1]


def merge(repo, url, branch, approves, what):
    """Squash merge the pull request at url from branch into the default branch once approves(files, head) holds; raise Wait when GitHub refuses.

    approves gets gh's files field, each file with its changeType, and the head commit; what
    names, for the refusal, what the pull request may do.
    """
    name, default = repo["full_name"], repo["default_branch"]
    view = gh_json("merge", "pr", "view", url, "--repo", name, "--json", "headRefOid,baseRefName,files")
    if view["baseRefName"] != default:
        raise Stop(f"FAIL merge: {url} targets {view['baseRefName']}, not {default}; check it by hand")
    head = view["headRefOid"]
    if not approves(view["files"], head):
        raise Stop(f"FAIL merge: {url} does more than {what}; check it by hand")
    try:
        gh("merge", "pr", "merge", url, "--repo", name, "--squash", "--delete-branch", "--match-head-commit", head)
    except Stop:
        # gh exits non-zero both when GitHub refuses the merge and when only the branch delete fails.
        if gh_json("merge", "pr", "view", url, "--repo", name, "--json", "state")["state"] != "MERGED":
            raise Wait(f"TODO merge: merge {url}, then run /keel:setup again") from None
        print(f"DONE merge: merged {url}")
        raise Wait(f"TODO branch: GitHub did not delete {branch}; delete it by hand, then run /keel:setup again") from None
    print(f"DONE merge: merged {url}")


def ensure_caller(root, repo, sha, merge_now):
    """Get the caller onto the default branch, through a pull request the user approves."""
    default = repo["default_branch"]
    if file_on(repo, CALLER, default, "caller") is not None:
        print(f"PASS caller: on {default}")
        return
    text = caller_text(sha)
    url = open_pull_request(repo, BRANCH, "caller")
    if url:
        print(f"PASS caller: pull request {url} open")
    else:
        commit_files(root, fetch_tip(root, repo, "caller"), BRANCH, TITLE, {CALLER: text}, "caller")
        body = f"Adds `{CALLER}`, the Keel pull request check, pinned at Keel commit `{sha}`. Opened by `/keel:setup`.\n"
        url = create_pull_request(repo, BRANCH, TITLE, body, "caller")
        print(f"DONE caller: opened {url}, pinned at {sha}")
    if not merge_now:
        raise Wait(f"ASK merge: {url}")

    def adds_only_the_caller(files, head):
        # Only an added caller counts: a rename onto CALLER would delete its source file when merged.
        return [(file["path"], file["changeType"]) for file in files] == [(CALLER, "ADDED")] and file_on(repo, CALLER, head, "merge") == text

    merge(repo, url, BRANCH, adds_only_the_caller, "add the caller")
    if file_on(repo, CALLER, default, "caller") is None:
        raise Wait(f"TODO caller: not on {default} yet; run /keel:setup again")


def pinned_ref(text):
    """Return the Keel ref settings.json text pins, or None when it pins none or is not JSON."""
    try:
        return json.loads(text)["extraKnownMarketplaces"]["keel"]["source"]["ref"]
    except (ValueError, KeyError, TypeError):
        return None


def same_settings(text, other):
    """Return True when the settings.json texts hold the same JSON, whatever their layout; None is no file.

    Both are read as project_files.read_settings reads them, so a text that repeats a key, which
    one reader would take as its first copy and another as its last, is never the same. They are
    compared as canonical JSON, not with ==, so true, 1 and 1.0 stay different values.
    """
    if text is None or other is None:
        return text is other

    def canonical(settings_text):
        return json.dumps(project_files.read_settings(settings_text), sort_keys=True, ensure_ascii=False)

    try:
        return canonical(text) == canonical(other)
    except ValueError:
        return False


def adoption_settings(text, sha):
    """Return the default branch's settings.json text with Keel pinned at sha; raise Stop for one that pins another commit or cannot be kept whole."""
    if text is not None and pinned_ref(text) not in (None, sha):
        raise Stop(f"FAIL config: {SETTINGS} on the default branch pins Keel at {pinned_ref(text)}, this checkout at {sha}; make them equal, then run /keel:setup again")
    try:
        return project_files.pin_settings(text, sha)
    except ValueError as error:
        raise Stop(f"FAIL config: {SETTINGS} on the default branch {error}; fix it by hand") from None


def owner_login(repo):
    """Return the login drafted into project.owners: the owner when a person, else the admin running setup, as an organization writes no issues."""
    if repo["owner"]["type"] == "User":
        return repo["owner"]["login"]
    return gh_json("config", "api", "user")["login"]


def open_branches(repo):
    """Return the head branch of every open pull request, sorted, each once; raise Stop at OPEN_LIMIT."""
    found = gh_json("config", "pr", "list", "--repo", repo["full_name"], "--state", "open", "--limit", str(OPEN_LIMIT), "--json", "headRefName")
    if len(found) >= OPEN_LIMIT:
        raise Stop(f"FAIL config: {OPEN_LIMIT} or more open pull requests; write {KEEL_TOML} by hand")
    return sorted({pull["headRefName"] for pull in found})


def rules_globs(root, tip):
    """Return the drafted paths.rules: .claude/** and .github/**, then **/<name> for each RULES_FILES name tip holds at any depth, ignoring case."""
    # A name that is not UTF-8 cannot equal a RULES_FILES name, so it is decoded without failing.
    listed = git(root, "ls-tree", "-r", "-z", "--name-only", tip, step="config", errors="surrogateescape")
    names = {Path(path).name.casefold() for path in listed.split("\0") if path}
    return [".claude/**", ".github/**", *(f"**/{name}" for name in RULES_FILES if name.casefold() in names)]


def draft_config(root, repo, tip):
    """Return the drafted keel.toml text: only values read from the repository, checked against the schema."""
    config = {"version": 1, "project": {"owners": [owner_login(repo)]}}
    branches = open_branches(repo)
    if branches:
        config["branches"] = {"grandfathered": branches}
    config["paths"] = {"rules": rules_globs(root, tip)}
    try:
        text = project_files.toml_text(config)
    except ValueError as error:
        raise Stop(f"FAIL config: cannot draft {KEEL_TOML}: {error}") from None
    keel_config.loads(text.encode("utf-8"), "the drafted keel.toml")
    return text


def print_draft(path, text):
    """Print a DRAFT line naming path, then text with every line indented four spaces."""
    print(f"DRAFT config: {path}")
    for line in text.removesuffix("\n").split("\n"):
        print(f"    {line}")


def approved_config(path):
    """Return the text of the keel.toml file the user approved; raise Stop unless it reads and validates."""
    try:
        data = Path(path).read_bytes()
    except OSError as error:
        raise Stop(f"FAIL config: cannot read {path}: {error.strerror}") from None
    try:
        keel_config.loads(data, path)
    except keel_config.ConfigError as error:
        raise Stop("FAIL config: " + "; ".join(str(error).splitlines())) from None
    return data.decode("utf-8")


def merge_adoption(repo, url, sha, approved):
    """Squash merge the adoption pull request once it adds exactly the approved keel.toml and the pin and does nothing else."""

    def adds_only_the_adoption(files, head):
        changes = [(file["path"], file["changeType"]) for file in files]
        allowed = {(KEEL_TOML, "ADDED"), (SETTINGS, "ADDED"), (SETTINGS, "MODIFIED")}
        paths = [path for path, _ in changes]
        if (KEEL_TOML, "ADDED") not in changes or not set(changes) <= allowed or len(set(paths)) != len(paths):
            return False
        if file_on(repo, KEEL_TOML, head, "merge") != approved:
            return False
        return same_settings(file_on(repo, SETTINGS, head, "merge"), adoption_settings(file_on(repo, SETTINGS, repo["default_branch"], "merge"), sha))

    merge(repo, url, ADOPT_BRANCH, adds_only_the_adoption, ADOPTION)


def open_config(repo, url):
    """Return the keel.toml text at the head of the open adoption pull request at url, or None when it holds none."""
    head = gh_json("config", "pr", "view", url, "--repo", repo["full_name"], "--json", "headRefOid")["headRefOid"]
    return file_on(repo, KEEL_TOML, head, "config")


def ensure_config(root, repo, sha, adopt, merge_now):
    """Get keel.toml and the Keel pin onto the default branch, through a pull request the user approves.

    adopt is the path of the keel.toml the user approved. An open adoption pull request merges only
    when it holds exactly that file; without one, the run shows the pull request's keel.toml and asks.
    """
    default = repo["default_branch"]
    if file_on(repo, KEEL_TOML, default, "config") is not None:
        print(f"PASS config: {KEEL_TOML} on {default}")
        return
    approved = None if adopt is None else approved_config(adopt)
    url = open_pull_request(repo, ADOPT_BRANCH, "config")
    if url:
        print(f"PASS config: adoption pull request {url} open")
        held = open_config(repo, url)
        if approved is None:
            print_draft(KEEL_TOML, held or "")
            raise Wait(f"ASK merge: {url}")
        if held != approved:
            raise Stop(f"FAIL config: {url} holds another {KEEL_TOML} than the approved file; close it, or approve its keel.toml")
    else:
        tip = fetch_tip(root, repo, "config")
        base = file_at(root, tip, SETTINGS, "config")
        settings = adoption_settings(base, sha)
        if adopt is None:
            print_draft(KEEL_TOML, draft_config(root, repo, tip))
            print_draft(SETTINGS, settings)
            raise Wait(f"ASK adopt: open a pull request that adds {KEEL_TOML} and the Keel pin")
        files = {KEEL_TOML: approved}
        if not same_settings(settings, base):
            files[SETTINGS] = settings
        commit_files(root, tip, ADOPT_BRANCH, ADOPT_TITLE, files, "config")
        body = f"Adopts Keel: adds `{KEEL_TOML}` and pins Keel at commit `{sha}` in `{SETTINGS}`. Opened by `/keel:setup`.\n"
        url = create_pull_request(repo, ADOPT_BRANCH, ADOPT_TITLE, body, "config")
        print(f"DONE config: opened {url}")
    if not merge_now:
        raise Wait(f"ASK merge: {url}")
    merge_adoption(repo, url, sha, approved)
    raise Wait("TODO config: run /keel:setup again to add the CI caller")


def pins_check(rule):
    """Return True when rule requires CHECK from GitHub Actions."""
    return rule.get("type") == "required_status_checks" and any(
        check.get("context") == CHECK and check.get("integration_id") == ACTIONS_APP_ID for check in rule["parameters"]["required_status_checks"]
    )


def resolves_threads(rule):
    """Return True when rule requires every review conversation resolved before a merge."""
    return rule.get("type") == "pull_request" and rule["parameters"].get("required_review_thread_resolution") is True


def check_passed(repo):
    """Return True when the caller has at least one successful pull_request_target run in repo."""
    try:
        found = gh_json("check", "api", f"repos/{repo['full_name']}/actions/workflows/{Path(CALLER).name}/runs?event=pull_request_target&status=success&per_page=1", missing_ok=True)
    except NotFound:
        return False
    return found["total_count"] > 0


def ensure_check(repo):
    """Require CHECK from GitHub Actions and resolved review threads on the default branch, unless one active ruleset already does.

    A rule that requires CHECK from any source, or from another app, does not count: a commit
    status with that name from any token would pass it. A weaker ruleset stays, and RULESET is
    added beside it, unless it already holds RULESET's name. Nothing is added until the caller
    has passed once, so the required check is known to be able to pass.
    """
    name, default = repo["full_name"], repo["default_branch"]
    rules = gh_json("check", "api", f"repos/{name}/rules/branches/{default}?per_page=100")
    by_ruleset = {}
    for rule in rules:
        by_ruleset.setdefault(rule.get("ruleset_id"), []).append(rule)
    if any(any(map(pins_check, group)) and any(map(resolves_threads, group)) for group in by_ruleset.values()):
        print(f"PASS check: {CHECK} from GitHub Actions and resolved review threads already required on {default}")
        return
    for ruleset in gh_json("check", "api", f"repos/{name}/rulesets?per_page=100&includes_parents=false"):
        if ruleset["name"].lower() == RULESET["name"].lower():
            raise Stop(f"FAIL check: ruleset {ruleset['id']} is named {RULESET['name']} but does not require both {CHECK} from GitHub Actions and resolved review threads; check it by hand")
    # A required check that cannot pass blocks every merge until an admin edits the ruleset.
    if not check_passed(repo):
        raise Wait(f"TODO check: {CHECK} has not passed on a pull request yet; open a pull request, let {CHECK} pass, then run /keel:setup again")
    gh("check", "api", "--method", "POST", f"repos/{name}/rulesets", payload=RULESET)
    print(f"DONE check: ruleset requires {CHECK} and resolved review threads on {default}")


def main(argv=None):
    """Run every step in order and return the exit code."""
    parser = argparse.ArgumentParser(prog="setup.py", description="Turn on the Keel pull request check.")
    parser.add_argument("--adopt", metavar="FILE", help="the user approved FILE as keel.toml: open the adoption pull request")
    parser.add_argument("--merge", action="store_true", help="the user confirmed: merge the pull request the last run asked about")
    parser.add_argument("--allow-actions", action="store_true", help="the user confirmed: add Keel to the repository's allowed actions")
    parser.add_argument("--root", default=".", help="the project's checkout (default: .)")
    args = parser.parse_args(argv)
    global ROOT
    root = ROOT = Path(args.root)
    try:
        sha = keel_sha(root)
        repo = check_repo(target_repo(root))
        ensure_config(root, repo, sha, args.adopt, args.merge)
        ensure_policy(repo)
        ensure_actions(repo, sha, args.allow_actions)
        ensure_caller(root, repo, sha, args.merge)
        ensure_check(repo)
    except Wait as wait:
        print(wait)
        return 1
    except Stop as stop:
        print(stop)
        return 2
    except keel_config.ConfigError as error:
        print(f"FAIL config: {'; '.join(str(error).splitlines())}")
        return 2
    except (KeyError, IndexError, TypeError, AttributeError, ValueError) as error:
        print(f"FAIL {STEP}: gh answered without the expected fields ({type(error).__name__}: {error})")
        return 2
    return 0


if __name__ == "__main__":
    sys.exit(main())
