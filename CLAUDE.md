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
  --settings "{\"enabledPlugins\":{\"keel@keel\":false},\"remoteControlAtStartup\":false,\"disableAllHooks\":true,\"permissions\":{\"additionalDirectories\":[\"/private/var/folders\"],\"allow\":[\"Bash(python3 -I -c 'import json, sys; pr = json.load(open(sys.argv[1])); print(pr[\\\"baseRefName\\\"], pr[\\\"headRefOid\\\"])' *)\"]}}" \
  --allowedTools "Bash(mktemp)" "Bash(mktemp -d)" "Bash(git status --porcelain)" "Bash(git rev-parse *)" "Bash(git diff *)" "Bash(git fetch origin *)" "Bash(git show *)" "Bash(git log *)" "Bash(git worktree add *)" "Bash(git worktree remove *)" "Bash(gh repo view *)" "Bash(gh pr view *)" "Bash(gh issue view *)" "Bash(gh api user --jq .login)" "Bash(gh api --paginate --slurp repos/<repo>/pulls/<n>/reviews)" "Bash(gh api --paginate --slurp repos/<repo>/pulls/<n>/reviews/*/comments)" "Bash(gh api graphql --paginate --slurp -f owner=<owner> -f name=<name> -F number=<n> -F query=@<PR worktree>/skills/review/threads.graphql)" "Bash(gh api --method POST repos/<repo>/pulls/<n>/reviews --input *)" "Bash(gh api --method PUT repos/<repo>/pulls/<n>/reviews/* --input *)" "Bash(gh api --method POST repos/<repo>/pulls/<n>/comments/*/replies --input *)" "Bash(python3 \"<PR worktree>/skills/review/review.py\" plan *)" "Bash(python3 \"<PR worktree>/skills/review/review.py\" check <repo> *)" "Bash(python3 \"<PR worktree>/skills/review/review.py\" verify-prompt *)" "Bash(python3 \"<PR worktree>/skills/review/review.py\" run-tests *)" "Bash(python3 \"<PR worktree>/skills/review/review.py\" finish *)" "Bash(python3 \"<PR worktree>/skills/review/review.py\" link *)" "Bash(python3 \"<PR worktree>/skills/review/review.py\" set-thread <repo> <n> *)" "Bash(python3 \"<PR worktree>/skills/review/review.py\" cleanup *)" "Edit(//var/folders/**)" "Read" "Agent" \
  --disallowedTools "Bash(git * --output*)" "Bash(gh api * -X *)" "Bash(gh api * -H *)" "Bash(gh api * --method * --method *)" "Bash(gh api *merge*)" "Bash(gh api *DELETE*)"
```

The list is fixed and holds only what a round runs; `<repo>`, `<owner>`, `<name>` and `<n>` are the repository and the pull request. Each rule comes from these files, and it changes only when they change:

- [skills/review/SKILL.md](skills/review/SKILL.md): `mktemp` and `mktemp -d`, `git status`, `git fetch`, `git diff`, `git rev-parse`, `git worktree add` and `remove`, `gh repo view`, `gh pr view`, the `gh api` calls (the user, the reviews and their comments, the one threads query, and the `--input` posts), the quoted `review.py` call, one rule for each command that a round calls (`check` is step 4; `run-check` has no rule and must never get one, because `check` starts it itself and it runs whatever command its arguments name), the one `python3 -I -c` call (allowed in `--settings`, because its rule holds a closing parenthesis that `--allowedTools` splits on; `-I` keeps a `json.py` planted in the current folder from replacing the standard library's), `Read` and the `Agent` tool.
- [skills/review/verifier.md](skills/review/verifier.md), [shared-rules.md](skills/review/shared-rules.md), and the seat prompts: the `git show` and `git log` calls and `gh issue view` that the agents run, `review.py run-tests` for every `unittest` run, and `Edit` (which covers `Write`) on the temp folders for each agent's own answer file. One call a round makes is left out on purpose and is refused: `verifier.md` names `git archive` and `tar` to run another commit, so a claim that needs another commit goes unproven. The round ends either way. `review.py` runs its own `merge-base` and `rev-list` inside the script, so they need no rule. It also sends the one `gh api graphql` mutation of a round itself, in `set-thread`, which sends only a resolve or a reopen, so no rule allows `gh api graphql` beyond the threads query. The round's `plan.json` must name the thread, and, since an agent can write that file, GitHub must also place the thread on the pull request that the `set-thread` rule names. What remains: an agent misled by hostile pull request text can use `set-thread` to resolve or reopen any review thread of this one pull request, and no other.

Test code is the one code a round runs that an agent can write, so no rule allows `python3 -m unittest`: `review.py run-tests` runs it inside a macOS sandbox (`/usr/bin/sandbox-exec`), whose profile denies everything it does not name. It accepts only the round's folder, a scratch folder in it, and dotted test names. Where the sandbox is missing or does not start, or a folder is not what it must be, it runs nothing and exits 2.

- What the sandbox covers: a test and every process it starts have no network and no Unix socket, so no GitHub API call; they write only in the agent's own scratch folder and to `/dev/null`; they cannot read the owner's home folder, except the `.git` folder of this repository, so the `gh` login stays out of reach; they get a new environment with only `PATH`, `HOME`, `TMPDIR` and `PYTHONDONTWRITEBYTECODE`; they cannot signal a process outside the sandbox; and they cannot run `launchctl` or any program in the temp folder that holds the rounds, which covers every scratch folder and the head checkout, so no copy of it either.
- What it does not cover: a test can read files outside the home folder, such as other temp folders, and the name and size of any file; it can read this repository's `.git` folder, its configuration included; it can read the environment of the owner's other running programs, the `claude` of the round included, so start a round from a shell that holds no credential in its environment; it can still send its own messages to `launchd`, the service manager of macOS, which can list the owner's services and start or stop one that exists, but not add one; and it can use any amount of CPU, memory and disk. What a test reads can reach the pull request only through an agent's answer. The commands on the list, which run outside the sandbox, keep the rights of the owner's account. Apple marks `sandbox-exec` as deprecated: if a macOS release drops it, `run-tests` refuses and claims that need a test run go unproven.

The `check` rule starts the project's check, outside this sandbox. `review.py` reads its command from the `.claude/keel.toml` that GitHub holds on the default branch of the repository the rule names, never from the round's folder or a local ref, and refuses to run from a repository in a temp folder. Keel's own `keel.toml` names no check, so here the rule runs nothing, and a test fails if a change names one while this list allows the rule. That test matters: a check runs the pull request's code with the owner's account, and an agent could add a test file to a checkout before it starts one, so in a project that names a check this rule is a way around the sandbox of `run-tests`.

The threat model of the check: its command is read from the project's default branch, so the command is as trusted as that branch. The code it runs is the pull request's, and it runs as the owner's user outside the sandbox, with only `PATH`, `HOME` and `TMPDIR` from the caller's environment. What the round compares and restores after the check catches an ordinary check that leaves something behind. A check that works against its own runner, by pausing it or by starting a process outside its process group, is out of scope, and the time limit bounds only an ordinary check.

`additionalDirectories` lets an agent `cd` into the round's head checkout, which `mktemp -d` puts under `/private/var/folders`: without it, Claude Code refuses `cd <head checkout> && <command>`, whatever the rules say. It adds a place to work, not a command to the list: `curl`, `rm`, `touch`, `git push` or `python3 <script>` is still refused there. Beyond `cd`, it lets only the read-only commands that Claude Code runs in any working directory, such as `cat`, `ls` and `grep`, read the temp folders, which the `Read` rule already allows, and the `Edit` rule already lets a round write there. Claude Code refuses `cd` and git in one command under any rule, so the prompts tell the agents to run git and `gh` on their own and name the commit.

The deny rules refuse `--output` on git, and `-X`, `-H`, a repeated `--method`, `merge` and `DELETE` on `gh api`. A glob `*` spans spaces and an agent can write a file in the temp folders, which includes a file for `--input` posts, so these rules narrow what a round can do by mistake: they are not a sandbox against hostile pull request text, and the list is never broadened. `--permission-mode default` makes the list hold when the user's own settings start in another mode, such as `bypassPermissions`, and `disableAllHooks` keeps a user's hook from rewriting a command so that no rule matches it. Never pass `--dangerously-skip-permissions`. If a round refuses a command, add only that one command to the list, here and in the call.

## Writing rules

- No em dashes anywhere.
- No hard-wrapped prose: one paragraph, one line.
- Never quote the owner in a commit, a file, a ticket or a pull request. State the decision in plain words with its date.
- Commit with `git commit -s`: a title and the sign-off, no body, no tooling attribution.
- A pull request description follows Keel's own layout in `shared/ticket_sections.py` (draft it with `/keel:pr`) and reads as a description of the change, not as a review report.
