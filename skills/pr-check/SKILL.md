---
name: pr-check
description: Check the pull request against the Keel rules before pushing, covering the ticket, the branch name, and the title. Reads the config from the default branch, as CI does. Use before pushing in a repository that adopted Keel.
---

# /keel:pr-check

Run the pull request checks of SPEC section 4.2 on the current branch. The output is one `PASS` or `FAIL` line per check. This skill changes no file of the repository.

Never put the title, the body, or the branch in a command line: write each to a file in a scratch directory and pass the file. Pull request text can hold shell syntax.

## Steps

1. Make a scratch directory with `mktemp -d`; call it `<tmp>`. Save the branch name: `git branch --show-current > "<tmp>/branch"`.
2. Find the default branch: `gh repo view --json defaultBranchRef --jq .defaultBranchRef.name`; call it `<default>`. Refresh it: `git fetch origin <default>`.
3. Save the title and the body. If a pull request exists for the branch, take them from it: `gh pr view --json title --jq .title > "<tmp>/title"` and `gh pr view --json body --jq .body > "<tmp>/body"`. If none exists, write the title and body the lead drafted to `<tmp>/title` and `<tmp>/body` with the file tool.
4. Read the ticket number from the body: `python3 "${CLAUDE_PLUGIN_ROOT}/scripts/check_pr.py" --ticket-number --body-file "<tmp>/body"`. On exit 1 the body does not name exactly one ticket: skip step 5; step 7 reports it.
5. Fetch the ticket: `gh api repos/{owner}/{repo}/issues/<n> > "<tmp>/ticket.json"`, where `<n>` is the number step 4 printed. If `gh` fails, delete the file; step 7 reports the ticket as unreadable.
6. Find out whether the pull request is a tidy-up: `python3 "${CLAUDE_PLUGIN_ROOT}/scripts/check_pr.py" --is-tidy-up --config-ref origin/<default> --branch-file "<tmp>/branch" --ticket-file "<tmp>/ticket.json"` (leave out `--ticket-file` when there is no file). If it prints `true`, make the two test lists. Read `commands.test_list` with `git show origin/<default>:.claude/keel.toml`. Run it in the working tree into `<tmp>/head-tests`. Then run it at the merge base into `<tmp>/base-tests`: `git worktree add --detach "<tmp>/base-tree" "$(git merge-base origin/<default> HEAD)"`, run the command with that directory as the working directory, then `git worktree remove --force "<tmp>/base-tree"`. If it prints `false`, make no lists.
7. Run the checks, with the config read from the default branch and not from the working tree: `python3 "${CLAUDE_PLUGIN_ROOT}/scripts/check_pr.py" --config-ref origin/<default> --base origin/<default> --head HEAD --title-file "<tmp>/title" --body-file "<tmp>/body" --branch-file "<tmp>/branch" --ticket-file "<tmp>/ticket.json"`. Leave out `--ticket-file` when there is no file. Add `--base-tests "<tmp>/base-tests" --head-tests "<tmp>/head-tests"` when step 6 made the lists.
8. Show every line of the output, unchanged. Exit 1 means at least one `FAIL`: name each failed check and its reason, and stop. Exit 2 means the config or an input is unusable: show the message. If the config is not on the default branch yet, say so.

## Never

- Never push, and never open a pull request.
- Never change a file, the branch, or the title to make a check pass without the lead's word.
- Never run the checks of step 7 without `--config-ref`: a branch must not choose the rules it is judged by.
