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

A pull request to Keel changes the code of `/keel:review`, so the round must run that pull request's own code. Run it headless from a clean checkout of the default branch, with `--plugin-dir` pointing at the pull request's worktree and the installed `keel@keel` plugin disabled. Preflight needs the checkout's `.claude/`, `.mcp.json`, `CLAUDE.md`, `CLAUDE.local.md` and `AGENTS.md` to match `origin/<default>`, so never run it from the pull request's own worktree when the pull request changes them.

```
claude -p "/keel:review <n>" \
  --plugin-dir <PR worktree> \
  --no-session-persistence \
  --settings "{\"enabledPlugins\":{\"keel@keel\":false},\"remoteControlAtStartup\":false,\"permissions\":{\"allow\":[\"Bash(python3 -c 'import json, sys; pr = json.load(open(sys.argv[1])); print(pr[\\\"baseRefName\\\"], pr[\\\"headRefOid\\\"])' *)\"]}}" \
  --allowedTools "Bash(mktemp)" "Bash(mktemp -d)" "Bash(git status --porcelain)" "Bash(git rev-parse *)" "Bash(git diff *)" "Bash(git fetch origin *)" "Bash(git show *)" "Bash(git log *)" "Bash(git archive *)" "Bash(git worktree add *)" "Bash(git worktree remove *)" "Bash(gh repo view *)" "Bash(gh pr view *)" "Bash(gh issue view *)" "Bash(gh api user --jq .login)" "Bash(gh api --paginate --slurp repos/*/pulls/*/reviews)" "Bash(gh api graphql *)" "Bash(gh api --method POST repos/*/pulls/*/reviews --input *)" "Bash(gh api --method PUT repos/*/pulls/*/reviews/* --input *)" "Bash(gh api --method POST repos/*/pulls/*/comments/*/replies --input *)" "Bash(gh api --paginate --slurp repos/*/pulls/*/reviews/*/comments)" "Bash(python3 \"<PR worktree>/skills/review/review.py\" *)" "Bash(python3 -m unittest *)" "Bash(tar -x -C *)" "Edit(//private/var/folders/**)" "Read" "Agent" \
  --disallowedTools "Bash(git * --output*)" "Bash(git archive * -o *)" "Bash(gh api *merge*)" "Bash(gh api * -X *)" "Bash(gh api *DELETE*)"
```

The list is fixed and holds only what a round runs. Each rule comes from these files, and it changes only when they change:

- [skills/review/SKILL.md](skills/review/SKILL.md): `mktemp` and `mktemp -d`, `git status`, `git fetch`, `git diff`, `git rev-parse`, `git worktree add` and `remove`, `gh repo view`, `gh pr view`, the listed `gh api` calls (reviews, review comments, replies, the `graphql` threads and resolve calls), the quoted `review.py` call, the one `python3 -c` call (allowed in `--settings`, because its rule holds a closing parenthesis that `--allowedTools` splits on), `Read` and the `Agent` tool.
- [skills/review/verifier.md](skills/review/verifier.md), [shared-rules.md](skills/review/shared-rules.md), and the seat prompts: the `git show`, `git log` and `git archive` calls and `gh issue view` that the agents run, `tar -x -C` for the verifier's `git archive` export, `python3 -m unittest` in the head checkout, and `Edit` (which covers `Write`) on the temp folders for each agent's own answer file. `review.py` runs its own `merge-base` and `rev-list` inside the script, so they need no rule.

The deny rules keep `--output` and `-o` from turning a `git diff`, `git log`, `git show` or `git archive` into a file write, and keep `gh api` from merging or deleting. A glob `*` spans spaces, so the allow rules are filters, not proof: the round's agents read untrusted text, which is why the list is never broadened. Never pass `--dangerously-skip-permissions`. If a round refuses a command, add only that one command to the list, here and in the call.

## Writing rules

- No em dashes anywhere.
- No hard-wrapped prose: one paragraph, one line.
- Never quote the owner in a commit, a file, a ticket or a pull request. State the decision in plain words with its date.
- Commit with `git commit -s`: a title and the sign-off, no body, no tooling attribution.
- A pull request description has the sections Overview, What changed, How it works, Testing, and reads as a description of the change, not as a review report.
