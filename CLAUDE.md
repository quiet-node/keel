# Keel

Keel is a Claude Code plugin: skills plus Python standard-library scripts that enforce tickets, pull request rules and multi-agent pull request review for the owner's projects. See [README.md](README.md).

This file is guidance: a model can ignore it.

## Delivery

Once the owner approves the work of a ticket, the builder delivers it to a review-clean pull request with no second approval: branch, commit with `/keel:commit`, check with `/keel:pr-check`, push, open the pull request, run Keel review rounds, and fix each blocking finding (test first where code is involved) until a round is clean. Then stop. Fix the whole class of a defect, not only the reported example: test each variant, and for a security check prefer an allowlist over a denylist. A non-blocking finding needs no fix.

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
  --permission-mode default \
  --settings "{\"enabledPlugins\":{\"keel@keel\":false},\"remoteControlAtStartup\":false,\"disableAllHooks\":true,\"permissions\":{\"additionalDirectories\":[\"/private/var/folders\"],\"allow\":[\"Bash(python3 -c 'import json, sys; pr = json.load(open(sys.argv[1])); print(pr[\\\"baseRefName\\\"], pr[\\\"headRefOid\\\"])' *)\"]}}" \
  --allowedTools "Bash(mktemp)" "Bash(mktemp -d)" "Bash(git status --porcelain)" "Bash(git rev-parse *)" "Bash(git diff *)" "Bash(git fetch origin *)" "Bash(git show *)" "Bash(git log *)" "Bash(git worktree add *)" "Bash(git worktree remove *)" "Bash(gh repo view *)" "Bash(gh pr view *)" "Bash(gh issue view *)" "Bash(gh api user --jq .login)" "Bash(gh api --paginate --slurp repos/<repo>/pulls/<n>/reviews)" "Bash(gh api --paginate --slurp repos/<repo>/pulls/<n>/reviews/*/comments)" "Bash(gh api graphql --paginate --slurp -f owner=<owner> -f name=<name> -F number=<n> -F query=@<PR worktree>/skills/review/threads.graphql)" "Bash(gh api --method POST repos/<repo>/pulls/<n>/reviews --input *)" "Bash(gh api --method PUT repos/<repo>/pulls/<n>/reviews/* --input *)" "Bash(gh api --method POST repos/<repo>/pulls/<n>/comments/*/replies --input *)" "Bash(python3 \"<PR worktree>/skills/review/review.py\" plan *)" "Bash(python3 \"<PR worktree>/skills/review/review.py\" check <repo> *)" "Bash(python3 \"<PR worktree>/skills/review/review.py\" verify-prompt *)" "Bash(python3 \"<PR worktree>/skills/review/review.py\" finish *)" "Bash(python3 \"<PR worktree>/skills/review/review.py\" link *)" "Bash(python3 \"<PR worktree>/skills/review/review.py\" set-thread <repo> <n> *)" "Bash(python3 \"<PR worktree>/skills/review/review.py\" cleanup *)" "Bash(python3 -m unittest *)" "Edit(//var/folders/**)" "Read" "Agent" \
  --disallowedTools "Bash(git * --output*)" "Bash(gh api * -X *)" "Bash(gh api * -H *)" "Bash(gh api * --method * --method *)" "Bash(gh api *merge*)" "Bash(gh api *DELETE*)"
```

The list is fixed and holds only what a round runs; `<repo>`, `<owner>`, `<name>` and `<n>` are the repository and the pull request. Each rule comes from these files, and it changes only when they change:

- [skills/review/SKILL.md](skills/review/SKILL.md): `mktemp` and `mktemp -d`, `git status`, `git fetch`, `git diff`, `git rev-parse`, `git worktree add` and `remove`, `gh repo view`, `gh pr view`, the `gh api` calls (the user, the reviews and their comments, the one threads query, and the `--input` posts), the quoted `review.py` call, one rule for each of its commands (`check` is step 4), the one `python3 -c` call (allowed in `--settings`, because its rule holds a closing parenthesis that `--allowedTools` splits on), `Read` and the `Agent` tool.
- [skills/review/verifier.md](skills/review/verifier.md), [shared-rules.md](skills/review/shared-rules.md), and the seat prompts: the `git show` and `git log` calls and `gh issue view` that the agents run, `python3 -m unittest` in the head checkout, and `Edit` (which covers `Write`) on the temp folders for each agent's own answer file. One call a round makes is left out on purpose and is refused: `verifier.md` names `git archive` and `tar` to run another commit, so a claim that needs another commit goes unproven. The round ends either way. `review.py` runs its own `merge-base` and `rev-list` inside the script, so they need no rule. It also sends the one `gh api graphql` mutation of a round itself, in `set-thread`, which sends only a resolve or a reopen, so no rule allows `gh api graphql` beyond the threads query. The round's `plan.json` must name the thread, and, since an agent can write that file, GitHub must also place the thread on the pull request that the `set-thread` rule names. What remains: an agent misled by hostile pull request text can use `set-thread` to resolve or reopen any review thread of this one pull request, and no other. The `check` rule starts the project's check: `review.py` reads its command from the `.claude/keel.toml` that GitHub holds on the default branch of the repository the rule names, never from the round's folder or a local ref, and refuses to run from a repository in a temp folder, and Keel's own `keel.toml` names none. In a project that names one, that command runs the pull request's code with the owner's account, outside any sandbox. The bound on `set-thread` is on the command, not the round: the `python3 -m unittest` rule runs any test file, also one that an agent wrote in the temp folders, and that code can do whatever the owner's account can.

`additionalDirectories` lets an agent `cd` into the round's head checkout, which `mktemp -d` puts under `/private/var/folders`: without it, Claude Code refuses `cd <head checkout> && python3 -m unittest`, whatever the rules say. It adds a place to work, not a command to the list: `curl`, `rm`, `touch`, `git push` or `python3 <script>` is still refused there. Beyond `cd`, it lets only the read-only commands that Claude Code runs in any working directory, such as `cat`, `ls` and `grep`, read the temp folders, which the `Read` rule already allows, and the `Edit` rule already lets a round write there. Claude Code refuses `cd` and git in one command under any rule, so the prompts tell the agents to run git and `gh` on their own and name the commit.

The deny rules refuse `--output` on git, and `-X`, `-H`, a repeated `--method`, `merge` and `DELETE` on `gh api`. A glob `*` spans spaces and an agent can write a file in the temp folders, which includes a file for `--input` posts, so these rules narrow what a round can do by mistake: they are not a sandbox against hostile pull request text, and the list is never broadened. `--permission-mode default` makes the list hold when the user's own settings start in another mode, such as `bypassPermissions`, and `disableAllHooks` keeps a user's hook from rewriting a command so that no rule matches it. Never pass `--dangerously-skip-permissions`. If a round refuses a command, add only that one command to the list, here and in the call.

## Writing rules

- No em dashes anywhere.
- No hard-wrapped prose: one paragraph, one line.
- Never quote the owner in a commit, a file, a ticket or a pull request. State the decision in plain words with its date.
- Commit with `git commit -s`: a title and the sign-off, no body, no tooling attribution.
- A pull request description has the sections Overview, What changed, How it works, Testing, and reads as a description of the change, not as a review report.
