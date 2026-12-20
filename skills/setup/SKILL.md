---
name: setup
description: Turn on the Keel pull request check in the current repository through gh, adding the pinned CI caller in a pull request, allowing pull_request_target in a public repository, adding Keel to the allowed actions on the user's yes when they are limited, and, once the caller is merged and its check has passed once, requiring the check and resolved review threads before every merge. Use once when a repository adopts Keel, from the root of its checkout.
---

# /keel:setup

Turn on the Keel pull request check in the repository of the current checkout. The script prints one line per step: `PASS` (already set), `DONE` (set now), `ASK` (waits for the user's word), `TODO` (waits for the user to act), or `FAIL` (refused or failed). Running it again changes nothing already set. Once set up, a pull request merges only when the check passes and every review conversation, each Keel review thread included, is resolved. Keel's ruleset also blocks direct pushes to the default branch, for everyone, because every change must go through a pull request.

The script acts on the GitHub repository that the remote `origin` fetches from and pushes to, and refuses before any change when they differ. The user must be an admin of that repository, and `.claude/settings.json` must pin Keel at a full commit hash (README, Install). The script reads but never changes organization or account settings and never changes the user's checkout: it commits the caller in a temporary worktree.

## Steps

1. Run `python3 "${CLAUDE_PLUGIN_ROOT}/skills/setup/setup.py"` from the root of the checkout.
2. Show every line of the output, unchanged.
3. If the last line is `ASK actions: add <patterns> to the allowed actions of <repo>`, the repository's Actions settings allow only selected actions and leave out Keel's reusable workflow or an action it uses. Ask the user once whether to add those patterns, naming them. On a clear yes, run `python3 "${CLAUDE_PLUGIN_ROOT}/skills/setup/setup.py" --allow-actions` and show every line again; then follow these steps for its last line. On anything else, stop.
4. If the last line is `ASK merge: <url>`, the script opened a pull request that adds `.github/workflows/keel-pr-check.yml`. Ask the user once whether to merge it, naming the URL. On a clear yes, run `python3 "${CLAUDE_PLUGIN_ROOT}/skills/setup/setup.py" --merge` and show every line again. On anything else, stop: the user can run `/keel:setup` later.
5. If the last line starts with `TODO`, tell the user what it asks, for example to merge the pull request by hand when a branch rule refuses the merge, or to have an organization admin allow Keel, and to run `/keel:setup` again after.
6. Exit 2 means a step was refused or failed, including when `gh` or `git` cannot run or `gh` answers in an unexpected form: show the `FAIL` line and stop.

## Never

- Never run `--merge` or `--allow-actions` without the user's yes to that step in this conversation.
- Never change a repository setting by hand to make a step pass.
