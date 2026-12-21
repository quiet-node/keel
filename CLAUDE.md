# Keel

Keel is a Claude Code plugin: skills plus Python standard-library scripts that enforce tickets, pull request rules and multi-agent pull request review for the owner's projects. See [README.md](README.md).

This file is guidance: a model can ignore it.

## Delivery

Once the owner approves the work of a ticket, the builder delivers it to a review-clean pull request with no second approval: branch, commit with `/keel:commit`, check with `/keel:pr-check`, push, open the pull request, run Keel review rounds, and fix each proven finding (test first where code is involved) until a round is clean. Then stop.

A session started by an orchestrator session takes the go-ahead from the orchestrator, which holds the owner's approval.

## Owner only

The owner alone decides these. A builder never does them on its own:

- Starting work the owner has not approved.
- Merging a pull request.
- Releases (the `version` bump in `.claude-plugin/plugin.json`) and tags.

Never force-push. Never push to the default branch: every change reaches it through a pull request.

## Dev checks

- `python3 -m unittest`
- `claude plugin validate .`

## Reviewing Keel's own pull requests

A pull request to Keel changes the code of `/keel:review`, so the round must run that pull request's own code. Run it headless from a clean checkout of the default branch, with `--plugin-dir` pointing at the pull request's worktree and the installed `keel@keel` plugin disabled. Preflight needs the checkout's `.claude/`, `CLAUDE.md` and `AGENTS.md` to match `origin/<default>`, so never run it from the pull request's own worktree when the pull request changes them.

```
claude -p "/keel:review <n>" \
  --plugin-dir <PR worktree> \
  --no-session-persistence \
  --settings '{"enabledPlugins":{"keel@keel":false},"remoteControlAtStartup":false}' \
  --allowedTools "Bash(mktemp -d)" "Bash(git status --porcelain)" "Bash(git rev-parse *)" "Bash(git diff *)" "Bash(git fetch *)" "Bash(git show *)" "Bash(git log *)" "Bash(git worktree add *)" "Bash(git worktree remove *)" "Bash(git merge-base *)" "Bash(git archive *)" "Bash(gh repo view *)" "Bash(gh pr view *)" "Bash(gh api *)" "Bash(gh issue view *)" "Bash(python3 *skills/review/review.py *)" "Bash(python3 -c *)" "Bash(python3 -m unittest *)" "Read" "Agent"
```

The list is fixed and holds only what a round runs. It comes from these two files; change it only when they change:

- [skills/review/SKILL.md](skills/review/SKILL.md): `mktemp`, `git status`, `git fetch`, `git diff`, `git rev-parse`, `git worktree add` and `remove`, `gh repo view`, `gh pr view`, `gh api` (including `graphql`, reviews and comments), the `review.py` subcommands, `python3 -c`, `Read`, and the `Agent` tool.
- [skills/review/review.py](skills/review/review.py), [verifier.md](skills/review/verifier.md) and [shared-rules.md](skills/review/shared-rules.md): the `git` calls the scripts and agents make (`merge-base`, `diff`, `rev-list`, `show`, `log`, `archive`), `gh issue view`, and `python3 -m unittest` run in the head checkout.

Never pass `--dangerously-skip-permissions`. If a round refuses a command, add only that one command to the list, here and in the call.

## Writing rules

- No em dashes anywhere.
- No hard-wrapped prose: one paragraph, one line.
- Never quote the owner in a commit, a file, a ticket or a pull request. State the decision in plain words with its date.
- Commit with `git commit -s`: a title and the sign-off, no body, no tooling attribution.
- A pull request description has the sections Overview, What changed, How it works, Testing, and reads as a description of the change, not as a review report.
