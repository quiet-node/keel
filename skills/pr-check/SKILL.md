---
name: pr-check
description: Check the pull request against the Keel rules before pushing, covering the ticket, the branch name, and the title. Reads the config from the pull request's base branch, as CI does. Use before pushing in a repository that adopted Keel.
---

# /keel:pr-check

Run the pull request checks on the current branch. The output is one `PASS`, `FAIL`, or `SKIP` line per check. This skill changes no file of the repository.

Never put the title, the body, or the branch in a command line: write each to a file in a scratch directory and pass the file. Pull request text can hold shell syntax.

## Steps

1. Make a scratch directory with `mktemp -d`; call it `<tmp>`. Save the branch name: `git branch --show-current > "<tmp>/branch"`.
2. Find the base branch, the one CI judges against: the pull request's base, `gh pr view --json baseRefName --jq .baseRefName`, or, when no pull request exists for the branch, the default branch, `gh repo view --json defaultBranchRef --jq .defaultBranchRef.name`. Call it `<base>`. Refresh it: `git fetch origin <base>`.
3. Save the title and the body. If a pull request exists for the branch, take them from it: `gh pr view --json title --jq .title > "<tmp>/title"` and `gh pr view --json body --jq .body > "<tmp>/body"`. If none exists, write the title and body drafted with `/keel:pr` to `<tmp>/title` and `<tmp>/body` with the file tool.
4. Read the ticket number from the body: `python3 "${CLAUDE_PLUGIN_ROOT}/skills/pr-check/check_pr.py" --ticket-number --body-file "<tmp>/body"`. On exit 1 the body does not name exactly one ticket: skip step 5; step 6 reports it.
5. Fetch the ticket: `gh api repos/{owner}/{repo}/issues/<n> > "<tmp>/ticket.json"`, where `<n>` is the number step 4 printed. If `gh` fails, delete the file; step 6 reports the ticket as unreadable.
6. Run the checks: `python3 "${CLAUDE_PLUGIN_ROOT}/skills/pr-check/check_pr.py" --base origin/<base> --head HEAD --title-file "<tmp>/title" --body-file "<tmp>/body" --branch-file "<tmp>/branch" --ticket-file "<tmp>/ticket.json"`. Leave out `--ticket-file` when there is no file. The script reads the config from the base commit, `origin/<base>`, never from the working tree, and judges the tree a squash merge of `HEAD` would land.
7. Show every line of the output, unchanged. Exit 1 means at least one `FAIL`: name each failed check and its reason, and stop. Exit 2 means the config or an input is unusable, or `HEAD` does not merge cleanly into the base branch: show the message. If the config is not on the base branch yet, say so.

## Never

- Never push, and never open a pull request.
- Never change a file, the branch, or the title to make a check pass without the lead's word.
