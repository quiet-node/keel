---
name: setup
description: Turn on the Keel pull request check in the current repository through gh, first drafting the adoption pull request that adds keel.toml and the Keel pin when the default branch has no keel.toml, then adding the pinned CI caller in a pull request, allowing pull_request_target in a public repository, adding Keel to the allowed actions on the user's yes when they are limited, and, once the caller is merged and its check has passed once, requiring the check and resolved review threads before every merge. Use when a repository adopts Keel, from the root of its checkout.
---

# /keel:setup

Turn on the Keel pull request check in the repository of the current checkout. The script prints one line per step: `PASS` (already set), `DONE` (set now), `ASK` (waits for the user's word), `TODO` (waits for the user to act), or `FAIL` (refused or failed). A `DRAFT` line names a drafted file, whose lines follow, each indented four spaces. Running it again changes nothing already set. Once set up, a pull request merges only when the check passes and every review conversation, each Keel review thread included, is resolved. Keel's ruleset also blocks direct pushes to the default branch, for everyone, because every change must go through a pull request.

The script acts on the GitHub repository that the remote `origin` fetches from and pushes to, and refuses before any change when they differ. The user must be an admin of that repository, and the checkout's `.claude/settings.json` must pin Keel at a full commit hash, as the two install commands write it (README, Install). The script reads but never changes organization or account settings and never changes the user's checkout: it commits each pull request's files in a temporary worktree.

## Steps

1. Run `python3 "${CLAUDE_PLUGIN_ROOT}/skills/setup/setup.py"` from the root of the checkout.
2. Show every line of the output, unchanged.
3. If the last line is `ASK adopt: ...`, the default branch has no `.claude/keel.toml`. Show the drafted `.claude/keel.toml` and `.claude/settings.json` and ask the user once whether to open the adoption pull request with them, or what to change in the `keel.toml`. Add no key the user did not ask for. On a clear yes, write the approved `keel.toml` text, unindented, to a new temporary file outside the checkout, run `python3 "${CLAUDE_PLUGIN_ROOT}/skills/setup/setup.py" --adopt <file>`, and show every line again. On anything else, stop.
4. If the last line is `ASK actions: add <patterns> to the allowed actions of <repo>`, the repository's Actions settings allow only selected actions and leave out Keel's reusable workflow or an action it uses. Ask the user once whether to add those patterns, naming them. On a clear yes, run `python3 "${CLAUDE_PLUGIN_ROOT}/skills/setup/setup.py" --allow-actions` and show every line again; then follow these steps for its last line. On anything else, stop.
5. If the last line is `ASK merge: <url>`, the script opened a pull request: the adoption pull request that adds `.claude/keel.toml` and the pin, or the one that adds `.github/workflows/keel-pr-check.yml`. Ask the user once whether to merge it, naming the URL, and, for the adoption pull request, showing its `keel.toml`. On a clear yes, run `python3 "${CLAUDE_PLUGIN_ROOT}/skills/setup/setup.py" --merge` and show every line again. For the adoption pull request, add `--adopt <file>`, the file of the `keel.toml` the user approved: the one written for step 3, or, when the run printed a `DRAFT` of the open pull request's `keel.toml`, that text, unindented, in a new temporary file outside the checkout. The script merges only when the pull request holds exactly that file. On anything else, stop: the user can run `/keel:setup` later.
6. If the last line starts with `TODO`, tell the user what it asks, for example to merge the pull request by hand when a branch rule refuses the merge, or to have an organization admin allow Keel, and to run `/keel:setup` again after.
7. Exit 2 means a step was refused or failed, including when `gh` or `git` cannot run or `gh` answers in an unexpected form: show the `FAIL` line and stop.

## Never

- Never run `--adopt`, `--merge`, or `--allow-actions` without the user's yes to that step in this conversation.
- Never change a repository setting by hand to make a step pass.
