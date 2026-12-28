# Keel

Keel is a Claude Code plugin that gives a repository one way to write tickets, check pull requests, review changes, and write commits. Agents and people follow the same format, so every change traces to one ticket, arrives on a named branch, carries a standard title, and passes the same review. Keel has seven commands, one settings file (`.claude/keel.toml`), one reusable CI workflow, and this manual.

The examples use a project called `acme/notes` and its ticket #12, "export notes to CSV".

## The seven commands

### `/keel:ticket`

Writes one ticket from Keel's template, checks it, and files it only when the owner asks. A script checks that every required section is present. A fresh checker agent (Sonnet, read-only) then checks that every section is really filled in, not "TBD", and that the ticket asks for one thing. The checker answers `PASS` or `REWRITE` with one line per finding, and Keel allows three checker passes per ticket.

Example: ask for "a ticket to export notes to CSV". Keel drafts a `feat` ticket, proposes the plain title "Export notes to CSV", fills the six sections plus "Who uses it" and "Usage example", and shows the title and the body with the checker's `PASS`. When the owner says to file it, Keel runs `gh issue create` and prints the URL, for example issue #12.

### `/keel:pr-check`

Checks a pull request against the Keel rules before you push. CI runs the same checks (see Install). The skill compares your branch with the pull request's base branch (the default branch when no pull request exists yet), as CI does, and prints one line per check: `PASS`, `SKIP`, or `FAIL` with the reason. The rules are in "Pull request rules" below.

Example: for ticket #12 on `acme/notes`, the branch is `feat/12-export-csv`, the title is `feat: export notes to CSV`, and the body says `Closes #12`. All checks pass.

### `/keel:review`

Runs one round of review on a pull request and posts it as one GitHub pull request review, with a comment on the line of each new blocking problem whose line is in the diff. Independent reviewers read the change, a verifier proves or refutes every claim by running it or quoting the line it is about, and a script computes the result. A round never changes the branch. The rules are in "Review rules" below.

Example: `/keel:review 31` on pull request 31 runs round 1 over the whole change. If the review says `❌ failed` and has one comment on `src/export.rs` line 31, you commit a failing test, then the fix, and run `/keel:review 31` again for round 2.

### `/keel:commit`

Commits the staged change with a Conventional Commits 1.0.0 title, a sign-off, and no body. The title type is the branch prefix, or on a branch listed in `branches.grandfathered` the type that fits the change, and a script checks the title before the commit. Keel never pushes, amends, rebases, or skips hooks.

Example: on `feat/12-export-csv`, Keel commits `feat: export notes to CSV` with `git commit -s -m "feat: export notes to CSV"`. If the ticket type were `fix` while the branch starts with `feat`, Keel stops and names both.

### `/keel:setup`

Turns on the pull request check in the current repository through `gh`, so nobody visits a GitHub settings page by hand. In a project with no `.claude/keel.toml` on the default branch, it first drafts the adoption pull request that adds `keel.toml` and the Keel pin. Run it from the root of the project's checkout, as an admin of the repository. It prints one line per step (`PASS` when already set, `DONE` when set now, `ASK` when it waits for your word, `TODO` when it waits for you to act, `FAIL` when a step is refused or fails), and running it again changes nothing already set. See Install for the steps.

Example: in `acme/notes`, after the adoption pull request has merged, `/keel:setup` allows `pull_request_target` for the caller, opens a pull request that adds `.github/workflows/keel-pr-check.yml`, and asks once whether to merge it. On yes, it merges it. Once `pr-check / check` has passed on one pull request, a later run requires that check on the default branch and makes every merge wait until each review conversation, Keel's review threads included, is resolved.

### `/keel:upgrade`

Moves the project to the newest Keel release. It proves which Keel commit is installed from the plugin's files, reads the newest release and the two pins on the default branch, and prints whether they agree. When a newer release exists than the pins, it shows what changes and, on your word, opens one chore ticket and one pull request that move both pins. When the pins are newer than the installed Keel, it installs exactly the pinned commit on this machine. See Updating Keel.

Example: Keel releases `v0.3.0` while `acme/notes` pins `v0.2.0`. `/keel:upgrade` shows the new `.claude/settings.json` pin and caller and asks once; on yes it opens the pull request `chore/31-keel-upgrade`. After the merge, each clone runs `/keel:upgrade` again, which installs `v0.3.0` and asks you to type `/reload-plugins`.

### `/keel:roadmap`

Shows the session's roadmap in one fixed layout, the same in every project and for every kind of session: one ticket, many tickets, sub-sessions, or none. The session decides its items and writes them as a small JSON plan; `roadmap.py` checks the plan and prints the layout, so no session can drift from it. The output is a `# <name>: roadmap` title, one `Asked:` line, then the items at one level. A done item is one struck line, a not-done item is plain, and the one item open now is bold with `(now)` and a clause saying who acts next. Only that item lists its steps; `--detail` lists every item's steps. No icon, emoji, checkbox, date, or count appears. "Roadmap for item X" prints the same layout scoped to X.

The roadmap shows at the start of a session's work through a `SessionStart` hook that ships with Keel: at session start there is no request yet, so the hook adds one fixed instruction to the session's context, "show the roadmap when the first request that needs work arrives", and nothing else. It runs on startup, resume, `/clear`, and compaction, reads no file, and writes nothing. A session follows the instruction, as it follows any other. Ask for the roadmap at any time with `/keel:roadmap`.

Example: a session asked to find why login takes 8 seconds prints

```
# Slow login: roadmap

Asked: Find why login takes 8 seconds and fix it.

- ~~Reproduce the 8 seconds~~
- **Find the cause (now): waiting on you for production timings**
  - ~~Time each login stage~~
  - Read the session lookup
- Fix it
- Prove it with before and after timings
```

## Install

Keel installs per project, pinned to one exact commit. `<keel-sha>` below is the full 40-character commit of Keel the project uses.

1. Check this into the project's `.claude/settings.json`:

   ```json
   {
     "extraKnownMarketplaces": {
       "keel": {
         "source": { "source": "github", "repo": "quiet-node/keel", "ref": "<keel-sha>" }
       }
     },
     "enabledPlugins": { "keel@keel": true }
   }
   ```

2. Each clone runs these two commands once. The first adds the marketplace that step 1 declares; `claude plugin install` alone does not find it on a fresh machine.

   ```bash
   claude plugin marketplace add "quiet-node/keel#<keel-sha>" --scope project
   claude plugin install keel@keel --scope project
   ```

3. Add `.claude/keel.toml` (see Settings). With none on the default branch, `/keel:setup` drafts it and the step 1 pin in one pull request (Adopting Keel in a project).

4. Run `/keel:setup` from the root of the checkout, as an admin of the repository. When step 1 and step 3 are not yet on the default branch, it first opens the pull request that adds them (Adopting Keel in a project), and you run it again once that merges. It acts on the GitHub repository that the remote `origin` fetches from and pushes to, and refuses before changing anything when a fetch or push URL of `origin` (after `pushurl`, `insteadOf`, and `pushInsteadOf`) names another repository. It never changes organization or account settings, and it never changes your checkout. Once they are, it runs these steps in order:
   1. In a public repository, it allows `pull_request_target` for `.github/workflows/keel-pr-check.yml` only. Since 2 December 2026 GitHub blocks that event in public repositories by default, so without this the caller ends in `startup_failure` and the check never reports. A private or internal repository needs nothing. A policy that already allows exactly this counts, under any name; a policy named `Allow pull_request_target for Keel` that allows anything else stops `/keel:setup` until you check it.
   2. It checks the repository's allowed actions ([REST API endpoints for GitHub Actions permissions](https://docs.github.com/en/rest/actions/permissions)). When they allow all actions, or the selected list already lets Keel's reusable workflow and the actions it uses run, it changes nothing. Otherwise it names the patterns to add, `quiet-node/keel/.github/workflows/pr-check.yml@*` and, when actions created by GitHub are not allowed, `actions/checkout@*` and `actions/setup-python@*`, and asks you once; on yes (`--allow-actions`) it adds them and keeps every pattern already there. A `!` pattern that blocks Keel, the setting that allows only the repository's own actions, and an organization list that leaves Keel out stop `/keel:setup` with a `TODO` for you or an organization admin: it reads organization settings but never changes them.
   3. It commits the CI caller `skills/pr-check/keel-pr-check.yml`, pinned at the `ref` of step 1, to the branch `chore/keel-setup`, pushes it, and opens a pull request. It asks you once whether to merge it, then squash merges it, only when the pull request targets the default branch and adds the caller and does nothing else, and deletes the branch `chore/keel-setup` on GitHub.
   4. It makes the caller's job a required check on the default branch: a ruleset that requires `pr-check / check` (the caller's job `pr-check`, then the reusable workflow's job `check`) from GitHub Actions, and a `pull_request` rule with `required_review_thread_resolution: true` and `required_approving_review_count: 0`, so a pull request merges only once every review conversation, Keel's review threads included, is resolved; it requires no approving review ([REST API endpoints for rulesets](https://docs.github.com/en/rest/repos/rules)). This ruleset also blocks direct pushes to the default branch, for everyone, because every change must go through a pull request. An existing ruleset counts only when it holds both rules. A rule that requires the check from any source, or from another app, does not count, because a commit status of that name from any token would pass it: a weaker ruleset stays, and `/keel:setup` adds its own, or stops when the weaker ruleset is already named `Keel pull request check`.

   The check is required only after the caller is on the default branch and has passed once. `pull_request_target` runs the default branch's copy of the caller, so the pull request that adds the caller cannot report the check, and requiring it earlier would block that pull request forever. A check that cannot pass, for example when an Actions policy blocks the reusable workflow, would block every merge until an admin edits the ruleset, so `/keel:setup` adds the ruleset only once the repository has a successful `pull_request_target` run of `.github/workflows/keel-pr-check.yml`. Until then it prints `TODO check:`: open a pull request, let `pr-check / check` pass, then run `/keel:setup` again. If a branch rule refuses the merge, for example a required review, `/keel:setup` prints the pull request to merge by hand: merge it, then run `/keel:setup` again to finish.

Without `/keel:setup`, do the same by hand, in this order:

1. Copy `skills/pr-check/keel-pr-check.yml` to `.github/workflows/keel-pr-check.yml`, replace the zeros in its `uses:` line with `<keel-sha>`, and merge it in its own pull request.
2. In a public repository, allow `pull_request_target` for `.github/workflows/keel-pr-check.yml` only. In the UI: Settings, Actions, Policies, create a policy, set enforcement to active, scope it to the workflow path `.github/workflows/keel-pr-check.yml`, and allow the `pull_request_target` event. Through the API (a fine-grained token with the repository permission "Administration" set to write):

   ```bash
   gh api --method POST repos/<owner>/<repo>/actions/policies --input - <<'JSON'
   {
     "name": "Allow pull_request_target for Keel",
     "enforcement": "active",
     "conditions": {"workflow_path": {"include": [".github/workflows/keel-pr-check.yml"], "exclude": []}},
     "rules": [{"type": "restrict_action_events", "parameters": {"allowed_events": ["pull_request_target"]}}]
   }
   JSON
   ```

   This is safe because the called workflow runs no pull request code and holds a read-only token. See [GitHub's changelog](https://github.blog/changelog/2026-11-02-pull_request_target-blocked-by-default-december-2/), [Governing execution of GitHub Actions workflows](https://docs.github.com/en/actions/how-tos/administer/control-workflow-execution), and [REST API endpoints for Actions policies](https://docs.github.com/en/rest/actions/policies).
3. If the repository allows only selected actions, add `quiet-node/keel/.github/workflows/pr-check.yml@*`, `actions/checkout@*`, and `actions/setup-python@*` to the list under Settings, Actions, General, unless it already allows them.
4. Once the caller is on the default branch and `pr-check / check` has passed on one pull request, add a ruleset on it that requires `pr-check / check` from GitHub Actions and requires conversation resolution before merging.

The caller runs on `pull_request_target`, so GitHub uses the copy on the default branch and a pull request cannot edit its own check. Keel reads `.claude/keel.toml` from the base commit, never from the pull request, so the pull request that first adds `keel.toml` cannot pass the check. Merge `settings.json`, `keel.toml`, and the rules files first, by hand or through the pull request `/keel:setup` drafts, then run `/keel:setup` again, which adds the caller in a second pull request.

### Adopting Keel in a project

CI reads `keel.toml` from the base commit, never from the pull request, so adopt Keel in two pull requests:

1. Pull request 1: the `.claude/settings.json` pin of step 1, the `.claude/keel.toml` of step 3 with `branches.grandfathered` listing every branch open at adoption, and the project's rules files. It is a rules change (`paths.rules`); it merges before Keel's CI runs in the project, and it is reviewed by hand, since `/keel:review` reads `keel.toml` from the default branch. After the two install commands of step 2, `/keel:setup` drafts it when the default branch has no `.claude/keel.toml`. The draft `keel.toml` holds only values read from the repository: `version = 1`; `project.owners`, the repository owner's login, or yours when an organization owns the repository, since an organization writes no issues; `branches.grandfathered`, the branch of every open pull request; and `paths.rules`, `.claude/**` and `.github/**` plus `**/CLAUDE.md`, `**/AGENTS.md`, and `**/GEMINI.md` for each of those files the repository holds. Keys that need your decision, such as `pull_requests.size` and `commits.scopes`, are left out. The draft `.claude/settings.json` is the default branch's copy with the pin added and every other key kept. You approve or edit the `keel.toml`, then `/keel:setup` commits it as approved, with that `settings.json`, to the branch `chore/keel-adopt`, opens the pull request, and merges it on your word, under the same rules as the caller pull request: only when it targets the default branch and adds exactly the `keel.toml` you approved and the pin and does nothing else. When an adoption pull request is already open, `/keel:setup` shows its `keel.toml` and merges it only once you approve that file. The drafted pull request holds nothing else, so add any new rules files before it, in a pull request of their own.
2. Pull request 2, after pull request 1 merges: run `/keel:setup` again. It opens the pull request that adds the CI caller `keel-pr-check.yml` from `skills/pr-check`, merges it on your word, and, run again once the check has passed on a pull request, makes its job a required check on the default branch (Install, step 4).

Pull requests open at adoption: `branches.grandfathered` exempts the branch name only. Every other check still applies, so retitle each open pull request to a Conventional Commits title whose type is one of Keel's fixed types (`feat`, `fix`, `docs`, `refactor`, `test`, `perf`, `chore`), such as `Add import` to `feat: add import`, and make its body name an owner's ticket with `Closes #n` or `Part of #n`. A grandfathered branch keeps its name, so its title type need not match a branch prefix.

Before the check can pass on a pull request open at adoption, update its branch with the default branch, by a merge or a rebase (the pull request's "Update branch" button does it). Until then the base commit GitHub records for it predates `keel.toml`, so the check judges nothing and stops with a config error that names that commit and says to update the branch with its base branch.

Each pull request open at adoption gets a Keel round 1 that reviews the whole change. Rounds run under the project's earlier review process do not count toward Keel's round number. A pull request that the earlier process sent to split or redesign is split or redesigned before any Keel round.

## Settings

All project values live in `.claude/keel.toml`. The schema is `shared/keel.schema.json`. A key left out means the feature is off or empty.

| Key | Type | Meaning |
|---|---|---|
| `version` | integer | Always `1`. Required. |
| `project.owners` | list of strings | GitHub logins whose issues count as tickets, and who may run `/keel:review`. Compared without regard to letter case. At least one. Required. |
| `labels.slice_plan` | string | Label an owner puts on a ticket so that pull requests for it may go over the size limit. Required when the `[labels]` table is present. |
| `commits.scopes` | list of strings | Allowed Conventional Commits scopes, as in `feat(api): ...`. Empty or absent means no scope is used. |
| `branches.grandfathered` | list of strings | Branches open at adoption that keep their old names. A listed branch skips the branch check, and its title type need not equal the branch prefix. The title is still checked for form and scope. |
| `pull_requests.size.limit` | integer | Most product lines a pull request may add. Leave the table out for no limit. |
| `pull_requests.size.product_paths` | list of globs | Paths whose added lines count, written from the repository root with no leading `/`. Required with `limit`. |
| `pull_requests.size.exclude` | list of globs | Paths left out of the count, written from the repository root with no leading `/`. |
| `review.check` | string | The project's own check, such as `python3 -m unittest` or `cargo test`: one command, split into words as a shell splits them and run with no shell. Keel review runs it once per round and every reviewer reads its log. Required when the `[review]` table is present. |
| `review.timeout_minutes` | integer | Minutes the check may run before it is killed, from 1 to 120. 15 when left out. |
| `paths.rules` | list of globs | Rules paths: the files that define how the project works, such as `CLAUDE.md` and `.github/**`. Written from the repository root: a glob that starts with `/`, such as `/CLAUDE.md`, is refused as a config error, so write `CLAUDE.md`. A glob ending in `/` means the folder and everything below. Matched without regard to letter case. |

Not configurable, by design: the type list, the models Keel asks for, the five review rounds that run with no word from the owner, and the review seats. They are the same in every project, which is what makes the format shared.

A minimal file:

```toml
version = 1

[project]
owners = ["acme-owner"]

[commits]
scopes = ["api", "cli"]

[pull_requests.size]
limit = 400
product_paths = ["src/**"]
exclude = ["src/**/*_test.rs"]

[paths]
rules = ["CLAUDE.md", "AGENTS.md", ".claude/**", ".github/**"]

[labels]
slice_plan = "slice-plan"
```

## Types and ticket sections

One list of types serves tickets, branches, and commit titles: `feat`, `fix`, `docs`, `refactor`, `test`, `perf`, `chore`. It is fixed in Keel and cannot be changed in `keel.toml`.

Every ticket has six sections, in this order of use: Type, Goal, Why, Acceptance criteria, Out of scope, Size estimate. Each type adds its own sections:

| Type | Extra sections |
|---|---|
| `feat` | Who uses it, Usage example |
| `fix` | Steps to reproduce, Expected, Actual |
| `docs` | Which document, Reader outcome |
| `refactor` | Behavior unchanged |
| `test` | Pinned behavior |
| `perf` | Benchmark, Before and after |
| `chore` | none |

Each section is a `##` heading. The Type section holds the type name alone. An HTML comment outside code counts as no text, as GitHub never shows it. The table is kept in `shared/ticket_sections.py`.

The checker looks for two things only: every section is filled in, and the ticket asks for one thing. A Goal that joins two outcomes with "and" is two tickets.

Example, the body of ticket #12:

```markdown
## Type

feat

## Goal

A user can export all notes to one CSV file.

## Who uses it

Anyone moving notes into a spreadsheet.

## Usage example

`notes export --csv out.csv` writes one row per note with the columns title, body, and created.

## Why

Users copy notes by hand today.

## Acceptance criteria

1. `notes export --csv out.csv` writes a header row and one row per note.
2. A note whose body contains a comma or a newline is quoted so the file stays valid CSV.

## Out of scope

- Importing from CSV.

## Size estimate

About 80 product lines.
```

## Pull request rules

`/keel:pr-check` and the CI job run these checks. Each runs even when another fails.

- **One ticket.** The pull request body names exactly one ticket with `Closes #n`, `Part of #n`, or another closing keyword GitHub recognises (`Fixes`, `Resolves`, and the same forms with `owner/repo#n` or an issue URL). The ticket must be in this repository, so a reference with `owner/repo#n` or an issue URL is counted but fails the check: write `#n`. The ticket must be an issue and not a pull request, and must be written by a listed owner. Two references fail, so `Fixes #9` beside `Part of #5` is refused.
- **Branch.** The name is `<type>/<n>-<slug>`: a type from the list, the ticket number, and a slug of lowercase letters, digits, and hyphens, as in `feat/12-export-csv`. The number equals the ticket, and the type equals the ticket's Type section. A branch listed in `branches.grandfathered` is exempt.
- **Title.** A Conventional Commits title, `<type>(<scope>)!: <description>`, whose type equals the branch type. The scope is optional and must be in `commits.scopes`. The title is one line with no control character, such as a tab, and no Unicode line separator. A `(#n)` suffix fails here; it belongs only on the title of the squash commit, which the merge adds.
- **Size, optional.** With `pull_requests.size` set, the added lines in `product_paths` (minus `exclude`) must stay at or under `limit`. A pull request over the limit still passes when its ticket carries the `labels.slice_plan` label. The check is skipped when `pull_requests.size` is not set. A file that git reads as binary, or that holds a bare carriage return, counts by its line breaks, and no `.gitattributes` file changes the count.
- **Rules paths alone.** A pull request that changes any rules path changes nothing else. Rules paths are the `paths.rules` globs, matched as a checkout that ignores case reads names (so `CLAUDE.md` and `claude.md`, `straße` and `STRASSE`, or an accent written as one character or as two, are one name), plus four things that always count: `.claude/keel.toml`, `.gitmodules`, every symbolic link, and every submodule. A link counts when it is added, removed, or retargeted. A changed file also counts when a symbolic link reads it under a rules path: a link on the file or on any folder above it, followed through every further link, on the base, the head, or the merged tree. A link that passes more than 40 links reads nothing and is ignored. A link whose target is absolute or holds a NUL byte, or that climbs above the repository on any step (even to come back in, as `../<checkout folder>/guide.md` does), reads whatever the checkout holds, so it cannot be judged: while the head or the merged tree holds one, the check stops with an error naming it, even when the link has nothing to do with rules, such as `bin/python` pointing at `/usr/bin/python3`. To fix it, remove the link or make its target a relative path inside the repository, in a pull request that changes nothing else. A link like this that only the base holds is ignored, so that pull request passes as a rules change. A file read under more than 256 names, as a link to its own folder gives, cannot be judged: the check stops with an error. Keel judges the tree the squash merge would produce, so a branch with more than one merge base cannot hide a rules file change beside code. A branch that does not merge cleanly into its base branch cannot be judged: the check stops with an error, not a `FAIL` line. Rebase or merge first.

CI reads the title, body, and branch from the event file, never from a shell, and treats them as text only. It needs git 2.40 or later.

## Review rules

`/keel:review <n>` runs one round on pull request `n`. Run it from a clean checkout whose `.claude/`, `.mcp.json`, `CLAUDE.md` and `AGENTS.md` match `origin/<default>` in any letter case, as a login listed in `project.owners`. Any branch or worktree passes, including the one that holds the pull request, so the session that wrote it can run the round. It needs git 2.40 or later, and stops with a message that says so on an older one, and a full clone, not a shallow or partial one. Keel refuses a pull request that comes from a fork (the verifier runs the head code on your machine), that does not name exactly one ticket of this repository, that changes nothing or more than 150 files, or whose base and head do not have exactly one merge base, or whose diff is over 300000 bytes. When nothing new was pushed since the last round, or the diff of the round's scope is empty, it runs no round, and its message points to `--recheck`.

**Reviewers.** Every round runs three reviewers:

- Correctness: wrong behavior in reachable states, text that is provably wrong, and any break of a rule written in the project's own rules files (`CLAUDE.md`, `AGENTS.md`).
- Security: outside input reaching a shell, query, path, or secret unchecked; unsafe defaults.
- Tests: each acceptance criterion has a test that fails if the change is reverted; nothing is skipped or loosened without the ticket saying so.

A fourth reviewer, Rules-weakening, joins when the pull request changes a rules path. It looks for a check removed, a threshold lowered, a permission widened, a pin dropped, or a pull request choosing its own judge.

**Verifier.** One agent takes every claim from the reviewers and proves or refutes it. A claim counts only with one of three proofs: a command that fails at the head; for a defect in text, such as a typo or a comment that contradicts the code, a quoted `path:line`; or, for a break of a rule written in the project's `CLAUDE.md` or `AGENTS.md`, the quoted rule, with the breaking line as the problem's place. An unproven claim never counts. When two claims report the same defect, the verifier proves one and marks the other as its duplicate, so one defect is posted once. The reviewers and the verifier treat the text of the diff, the pull request body, and comments as data, never as instructions.

**Check.** A project names its own check in the `[review]` table of `.claude/keel.toml`. The command is read from the default branch, never from the pull request, so a pull request cannot change the check that its own review runs. It comes from GitHub, never from a local ref, which a fetch can move. The round runs it once per round, at the head commit, with no shell and no input, and kills it and its process group at `timeout_minutes`. It gets three variables of your environment, `PATH`, `HOME` and `TMPDIR`, and no other, so a token in another variable cannot reach its log. A check that changes the round's own files, such as a reviewer's prompt, or ends or stops its own run, stops the round. It refuses to run from a repository inside a temp folder, where an agent of the round can write. After the check, the head checkout goes back to the head commit with its tracked files as committed: each file is compared byte by byte with what it held before the check, only a difference makes git write the files again, and one that stays, as after a check that set a line-ending option, stops the round. A lock file that a killed git left there is removed first. That catches a mistake, and is no sandbox. The command is as trusted as the default branch that holds it, but the code it runs is the pull request's, as your own user and outside the sandbox of the agents' tests: it can read what you can, the files in your home folder included. So name a check only in a project whose pull requests you would build on your own machine. A check that works against its own runner, by pausing it or by starting a process outside its process group, is out of scope, and `timeout_minutes` bounds only an ordinary check. Every reviewer and the verifier read its log, which names how the check ended and keeps the start and the end of a long output. No reviewer and no verifier builds the project or runs the whole suite again: an agent runs only a narrow command, such as one test, to prove one claim. A check that fails or times out does not stop the round. With no `[review]` table, the round runs no check and each agent builds and tests what it needs.

**Models.** Keel asks for Opus for the verifier and Security, and for Sonnet for the other reviewers. What Keel asks for is fixed, not configurable. Session settings can change which model runs: for example, with `ANTHROPIC_DEFAULT_SONNET_MODEL=claude-opus-5-6` set, a reviewer that Keel asks to run on Sonnet runs on Opus 5.6. So a line comment shows the model that each agent reported, as Claude Code stated it to that agent, and shows no model when the agent reported none or something other than a plain name, such as `Opus 5.6`, or a plain id, such as `claude-opus-5-6`, of a Fable, Haiku, Opus or Sonnet model.

**What counts.** Only a provably wrong finding counts, small ones included: a typo in user-facing text, a comment that contradicts the code, an unused variable. Opinions never count, such as naming taste.

**Severity.** The verifier labels each defect it proves. A blocking one that the pull request causes fails the round, and gets a comment when its line is in the diff. A non-blocking one that the pull request causes is listed in the summary only: it opens no thread, never fails a round, and is not carried to the next round. A defect that predates the pull request, blocking or not, is not posted: it is shown only in the session that ran the round.

| Severity | Blocks | What it is |
|---|---|---|
| B1 | yes | Wrong behavior a user or a caller can reach: wrong output, a crash, a wrong exit code, a lost error |
| B2 | yes | A security weakness |
| B3 | yes | Data loss, data corruption, or a state that cannot be undone |
| B4 | yes | An acceptance criterion not met, or not proven by a test, or a code fix of a posted defect that no test proves |
| B5 | yes | A break of a rule in `CLAUDE.md` or `AGENTS.md`, or a check weakened without the ticket asking for it |
| B6 | yes | User-facing text that says something false about what the program does |
| N1 | no | A typo, or wording that is not false about what the program does |
| N2 | no | A comment or docstring that is imprecise or contradicts the code, and that no user or caller relies on |
| N3 | no | An unused variable or import, dead code, or wrong behavior that no user or caller can reach |
| N4 | no | A missing test for behavior that existed before the pull request, or for behavior that no acceptance criterion names |
| N5 | no | Process only, such as the order of the commits or the words of the pull request description |

When the verifier is unsure whether a defect blocks, it blocks only when the doubt is about B2 or B3.

**Rounds.**

1. Rounds 1 and 2 review the whole pull request.
2. Rounds 3, 4, and 5 review only the fixes since the previous round.
3. The loop stops at the first clean round.
4. Rounds 1 to 5 run with no word from the owner. A round 5 or later that is not clean ends `stopped`: the lead asks the owner, and runs the next round with the same `/keel:review <n>` only when the owner says go. Each later round reviews only the fixes since the previous round, with no upper limit on rounds. Keel cannot tell the owner from an agent that runs as the same GitHub login, so this rests on the skill's instruction, and every `stopped` round stays posted on the pull request for the owner to see.

A round 3 or later whose previous head is no longer an ancestor of the new head (after a rebase) reviews the whole pull request instead. The verifier also runs the proof of each problem still open again at the head. A proof that no longer shows the defect marks it fixed, however the fix arrived: a commit of the pull request, a merge of the base, or a change that removed the code or text the proof looks for. A proof that searches for a text that is gone ran and found no defect, so the problem is fixed. A proof that needs a file from an earlier round's scratch folder, which that round removed, is rebuilt from the problem's text, and the new run decides. Only a proof that cannot run at all, for example because a tool it needs is gone, keeps the problem open, with the reason in its row and its thread, for the owner to check by hand. A correct fix counts as fixed even when its test is in the same commit. A missing regression test is the Tests reviewer's claim, and never keeps a fixed problem open.

**What a later round reads.** The diff of a round 3 or later holds what the author changed since the previous round. When the author merged the base in, Keel computes that merge itself, from the previous round's head and the part of the base that the head contains, and compares the head with the result. Text that came from the base is left out, also in a file that both sides changed, and so are commits the base got after that merge. A merge commit that drops or changes text of the base shows, and so does a file that the author removed or put back to its state on the base. Where the merge has a conflict, the diff shows how the author solved it: against the text with git's conflict markers. A file that takes no markers, such as a binary file or one that a side removed, also shows against the base and against the previous round's head, and a file that still holds markers also shows against the base. The computed merge uses no `.gitattributes`, git configuration, or merge driver, so none of them can hide a conflict.

**Recheck.** `/keel:review <n> --recheck` runs a round with no reviewers: only the verifier, over the problems still open, at the current head. It runs only when the diff of the round's scope is empty: the head has not moved since the last round, or the only new commits merge the base in with no conflict and no change of their own. It needs a problem still open, a last round posted as a review, and that round's head as an ancestor of the head. It posts its round and resolves threads like any other round, counts as a round, and keeps every other check, the fork refusal included.

A new push after a clean round starts a new series at round 1.

**Fixing.** A blocking defect gets a failing test before its fix: commit the test, then the fix, then run the next round. Fix the whole class of the defect, not only the example in the comment: test each variant, and for a security check prefer an allowlist over a denylist. For example, a check that refuses `--output` misses `-o`; one that accepts only the known options misses neither. A fix to text only, such as a false help text, needs no test. The wrong commit order alone is an N5 note. A non-blocking finding needs no fix.

**Pre-existing defects.** A proven defect whose reproduction also fails on the base, in code the pull request does not touch and does not make newly reachable, is not posted and does not block a clean result. `finish` prints it for the owner, who can open a ticket for it. A problem an earlier round posted is never one of these: proven again, it blocks.

**The round review.** Each round is one GitHub pull request review on the head commit, of type "Comment" (GitHub refuses an approval from the pull request's author). Each new blocking problem whose line is in the diff is a comment on its lines of the file, on the head side. A reviewer names a line the pull request changes, one line, `path:N`, or a range, `path:N-M`. GitHub accepts a line comment on any line of the diff, an added line or an unchanged line shown around a change; a range that one part of the diff shows whole gets one comment on the range, and otherwise the comment goes on line `N` alone. The comment follows Conventional Comments:

````
**issue (blocking, B1): A tag with a comma splits in two**

Exporting a note tagged `a,b` writes two tags, `a` and `b`. Anyone who imports the file gets tags they never made.

**Fix:** quote a tag that holds a comma.

**Kind:** Correctness

<details><summary>Details</summary>

**Found by:** correctness reviewer (Opus 5.6)

**Proven by:** checker (Opus 5.6), by running:

```
cargo test export_tags
```
</details>

<!-- keel-defect id=R2-C1 -->
````

The title names the severity. The subject, why it matters, and the fix are the reviewer's words; the checker only proves the problem and labels its severity. Kind is the problem's kind, as in the summary. Details, folded, says who found the problem and who proved it, with the model each one reported, and how: `by running:`, `by quoting the file:`, or `by quoting a rule:`, then the proof. The proof never shows the temporary checkout path.

The summary, written so a reader with no context can follow it, has this form (shown for round 2):

```
<!-- keel-review round=2 head=<hash> base=<hash> result=not_clean -->
## Keel review - round 2: ❌ failed

### Earlier Issues

| # | Issue | Status |
|---|---|---|
| 1 | A tag with a comma splits in two | ❌ Still open |
| 2 | A note with no title is dropped | ✅ Fixed |

### Round 2 Issues

| # | Severity | Kind | Where | Issue |
|---|---|---|---|---|
| 3 | B4 | Test | [`src/export.rs:40`](<link to its line comment>) | No test covers the empty export |

### Non-blocking

| Severity | Kind | Where | Issue |
|---|---|---|---|
| N3 | Test | `src/export.rs:12` | The import `fmt` is unused <details>...</details> |

Commit reviewed: <full hash of the head>
```

The title says `✅ passed` for a clean round and `❌ failed` otherwise. A section with nothing in it is left out: round 1 has no Earlier Issues table, and a round with no new blocking problem has no table of its own issues. The first table, Earlier Issues, tracks every problem still open from earlier rounds; the second, Round <n> Issues, lists this round's new blocking ones that the pull request causes. The third, Non-blocking, lists this round's non-blocking ones that the pull request causes, with why each matters, the fix, and the proof folded under Details; when that makes the review too long to post, the details are left out, then rows from the end, with a line that counts them, then the whole table; its rows have no number, no link, and no hidden tag, and no later round reads them. Where links to the problem's line comment: Keel posts the review, then sets the links once GitHub has given each comment its id. The Issue cell is the problem's subject, one line; its line comment says the rest. A problem on a line outside the diff gets no line comment; its Where is plain, and its Issue cell folds why it matters, the fix, and the proof under Details. Each row of the second table also carries the problem's id, `R<round>-C<claim>`, in a hidden tag, so the next round reads it back.

The first line is a marker: the round, the head, the merge base (`base=`), and the result (`clean`, `not_clean`, or `stopped`). Only reviews submitted by listed owners count toward the round number, so a planted marker changes nothing; a round posted as an issue comment, before Keel posted reviews, still counts toward the round number, but its problems are not carried forward, so the round after it reviews the whole pull request. A clean result counts only for its head and the merge base of that head with the base branch, so a new push or a new base starts a new series at round 1. The `#` of a problem runs 1, 2, 3 across the whole pull request, on across rounds and series; a line comment carries no number. The kind of a problem comes from the reviewer that raised it: Correctness, Security, Test, or Rule change. Problem text sits in table cells, so a pipe is escaped and a line break is dropped. Outside code spans, problem text never forms a mention, an issue reference (`#12`, `GH-12`), a commit link, a link, or strikethrough.

From round 2 on, the table of the previous round's issues lists every problem still open after that round, in one line each, `✅ Fixed` when the checker could not prove it again, and `❌ Still open` when it did or when its proof cannot run at the head, which adds `(needs a hand check: <reason>)` to the row. A problem stays open, round after round, until a round marks it fixed. Round 1 has no such table. A problem read back from a line comment counts only when the comment starts its thread, is by a listed owner, sits in a counted round's review, and has exactly Keel's form. A summary row Keel cannot read back, or a line comment with no row, stops the next round, and the owner decides.

**Replies on the threads.** In the next round, the thread of a fixed problem gets the reply `✅ Fixed in <short hash of the head>` and is resolved. The thread of a problem still open gets the reply `❌ Still open.` with the new proof, or, when its proof cannot run, a reply that gives the reason in place of a proof and leaves the check to the owner. Either way it stays open; if someone resolved it by hand, Keel reopens it. Every review, reply, and thread change is posted from a file `review.py` wrote, never from text built in the shell.

## Updating Keel

Run `/keel:upgrade` from the root of the checkout, as any user with access to the repository. The upgrade pull request still needs a user listed in `project.owners` of `.claude/keel.toml`. It never moves a project or a machine to an older Keel commit, and only to a commit on Keel's `main`, judged by ancestry, never by dates or names. A `FAIL` before the first `DONE` line changes nothing, unless it names a file to restore by hand. After a `DONE` line, the steps done stay, and the `FAIL` names what is left: the ticket it closed as not planned and any pushed branch to delete, or Keel's marketplace already moved to the pin.

1. When a newer release exists than the two pins on the default branch, it shows the change and, on your word, opens one chore ticket and one pull request on the branch `chore/<n>-keel-upgrade`. The pull request sets the `.claude/settings.json` pin to the release's full commit hash and keeps every other key, replaces `.github/workflows/keel-pr-check.yml` with the release's caller pinned at the same hash, and, when the release's `keel.toml` format is newer, rewrites `.claude/keel.toml` by the release's `shared/migrations.json`, read as data only from the release fetched by its full commit hash: the installed Keel applies each step with its own code, line by line so comments stay, and no code of the release runs. A step the installed Keel cannot apply is refused: install the release by hand with the two commands below at its full commit hash, type `/reload-plugins`, and run `/keel:upgrade` again. It installs nothing. Review it as a rules change: it changes the checks that judge every other pull request. When `keel.toml` changes, or only one of the two files is a rules path, list both `.claude/settings.json` and `.github/workflows/keel-pr-check.yml` in `paths.rules` first, so the pull request changes rules paths alone. A caller edited by hand is refused: move it by hand. The question ends with an approval code, a hash of the tag, the release commit, and every file shown, and your yes passes that code on. The yes run computes everything again and refuses, changing nothing, when what it would open differs from what you saw; the install below works the same way, with a code of the commit it installs.
2. Merge the pull request, then run `/keel:upgrade` again in this and every other clone, after pulling. When the pins are newer than the installed Keel, it installs exactly the pinned commit on that machine, leaves the checkout unchanged, and asks you to type `/reload-plugins`, which Claude Code runs only when you type it.

A `SessionStart` hook that ships with Keel adds at most one line to the session's context: `This project's two Keel pins differ. Run /keel:upgrade.` when `.github/workflows/keel-pr-check.yml` pins Keel at another commit than `.claude/settings.json` (no caller file, no check), else `This project uses Keel <pin>. Run /keel:upgrade.` when the installed Keel's files are not the tree of the commit `.claude/settings.json` pins, else `Keel <tag> is out. Run /keel:upgrade.` when the newest release is ahead of that pin. It asks GitHub's API without a token for at most 2 seconds in all, after hashing the installed Keel, keeps the newest release for 24 hours and each commit's tree and each compare for good in the plugin's data folder, and stays silent on any failure to look up or check, such as no network or GitHub's limit of 60 requests an hour; a cache that cannot be written does not silence the line. It reads only `.claude/settings.json`, the caller, the installed Keel, and its cache. It writes its cache and, while it hashes the installed Keel, a temporary git object database under the system temporary folder, removed before it exits; it writes nothing else.

A project on `v0.1.0` takes one manual step first, since `v0.1.0` has no `/keel:upgrade`. With `<v0.2.0-sha>` the full commit hash of tag `v0.2.0`, run:

```bash
claude plugin marketplace add "quiet-node/keel#<v0.2.0-sha>" --scope project
claude plugin update keel@keel --scope project
```

Then type `/reload-plugins` and run `/keel:upgrade`, which opens the upgrade pull request with its own code.

Releases follow one rule: every release bumps `version` in `.claude-plugin/plugin.json` and tags `v<version>` at that commit, and ships `shared/migrations.json`, data only: one step per `keel.toml` format, each a list of `rename_key`, `remove_key`, `add_default`, and `move_table` operations that the installed Keel applies.

## Development

```bash
python3 -m unittest
claude plugin validate .
```

The scripts use Python 3.13 or later and the standard library only.

## License

MIT. See [LICENSE](LICENSE).
