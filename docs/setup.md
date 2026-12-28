# Setup

How to install Keel in a project, adopt it in a repository that has work in progress, and update it.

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

3. Add `.claude/keel.toml` (see [Settings](settings.md)). With none on the default branch, `/keel:setup` drafts it and the step 1 pin in one pull request ([Adopting Keel in a project](#adopting-keel-in-a-project)).

4. Run `/keel:setup` from the root of the checkout, as an admin of the repository. When step 1 and step 3 are not yet on the default branch, it first opens the pull request that adds them ([Adopting Keel in a project](#adopting-keel-in-a-project)), and you run it again once that merges. It acts on the GitHub repository that the remote `origin` fetches from and pushes to, and refuses before changing anything when a fetch or push URL of `origin` (after `pushurl`, `insteadOf`, and `pushInsteadOf`) names another repository. It never changes organization or account settings, and it never changes your checkout. Once they are, it runs these steps in order:
   1. In a public repository, it allows `pull_request_target` for `.github/workflows/keel-pr-check.yml` only. Since 2 December 2026 GitHub blocks that event in public repositories by default, so without this the caller ends in `startup_failure` and the check never reports. A private or internal repository needs nothing. A policy that already allows exactly this counts, under any name; a policy named `Allow pull_request_target for Keel` that allows anything else stops `/keel:setup` until you check it.
   2. It checks the repository's allowed actions ([REST API endpoints for GitHub Actions permissions](https://docs.github.com/en/rest/actions/permissions)). When they allow all actions, or the selected list already lets Keel's reusable workflow and the actions it uses run, it changes nothing. Otherwise it names the patterns to add, `quiet-node/keel/.github/workflows/pr-check.yml@*` and, when actions created by GitHub are not allowed, `actions/checkout@*` and `actions/setup-python@*`, and asks you once; on yes (`--allow-actions`) it adds them and keeps every pattern already there. A `!` pattern that blocks Keel, the setting that allows only the repository's own actions, and an organization list that leaves Keel out stop `/keel:setup` with a `TODO` for you or an organization admin: it reads organization settings but never changes them.
   3. It commits the CI caller `skills/pr-check/keel-pr-check.yml`, pinned at the `ref` of step 1, to the branch `chore/keel-setup`, pushes it, and opens a pull request. It asks you once whether to merge it, then squash merges it, only when the pull request targets the default branch and adds the caller and does nothing else, and deletes the branch `chore/keel-setup` on GitHub.
   4. It makes the caller's job a required check on the default branch: a ruleset that requires `pr-check / check` (the caller's job `pr-check`, then the reusable workflow's job `check`) from GitHub Actions, and a `pull_request` rule with `required_review_thread_resolution: true` and `required_approving_review_count: 0`, so a pull request merges only once every review conversation, Keel's review threads included, is resolved; it requires no approving review ([REST API endpoints for rulesets](https://docs.github.com/en/rest/repos/rules)). This ruleset also blocks direct pushes to the default branch, for everyone, because every change must go through a pull request. An existing ruleset counts only when it holds both rules. A rule that requires the check from any source, or from another app, does not count, because a commit status of that name from any token would pass it: a weaker ruleset stays, and `/keel:setup` adds its own, or stops when the weaker ruleset is already named `Keel pull request check`.

   The check is required only after the caller is on the default branch and has passed once. `pull_request_target` runs the default branch's copy of the caller, so the pull request that adds the caller cannot report the check, and requiring it earlier would block that pull request forever. A check that cannot pass, for example when an Actions policy blocks the reusable workflow, would block every merge until an admin edits the ruleset, so `/keel:setup` adds the ruleset only once the repository has a successful `pull_request_target` run of `.github/workflows/keel-pr-check.yml`. Until then it prints `TODO check:`: open a pull request, let `pr-check / check` pass, then run `/keel:setup` again. If a branch rule refuses the merge, for example a required review, `/keel:setup` prints the pull request to merge by hand: merge it, then run `/keel:setup` again to finish.

### Set up by hand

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

### Why setup takes two pull requests

The caller runs on `pull_request_target`, so GitHub uses the copy on the default branch and a pull request cannot edit its own check. Keel reads `.claude/keel.toml` from the base commit, never from the pull request, so the pull request that first adds `keel.toml` cannot pass the check. Merge `settings.json`, `keel.toml`, and the rules files first, by hand or through the pull request `/keel:setup` drafts, then run `/keel:setup` again, which adds the caller in a second pull request.

## Adopting Keel in a project

CI reads `keel.toml` from the base commit, never from the pull request, so adopt Keel in two pull requests:

1. Pull request 1: the `.claude/settings.json` pin of step 1, the `.claude/keel.toml` of step 3 with `branches.grandfathered` listing every branch open at adoption, and the project's rules files. It is a rules change (`paths.rules`); it merges before Keel's CI runs in the project, and it is reviewed by hand, since `/keel:review` reads `keel.toml` from the default branch. After the two install commands of step 2, `/keel:setup` drafts it when the default branch has no `.claude/keel.toml`. The draft `keel.toml` holds only values read from the repository: `version = 1`; `project.owners`, the repository owner's login, or yours when an organization owns the repository, since an organization writes no issues; `branches.grandfathered`, the branch of every open pull request; and `paths.rules`, `.claude/**` and `.github/**` plus `**/CLAUDE.md`, `**/AGENTS.md`, and `**/GEMINI.md` for each of those files the repository holds. Keys that need your decision, such as `pull_requests.size` and `commits.scopes`, are left out. The draft `.claude/settings.json` is the default branch's copy with the pin added and every other key kept. You approve or edit the `keel.toml`, then `/keel:setup` commits it as approved, with that `settings.json`, to the branch `chore/keel-adopt`, opens the pull request, and merges it on your word, under the same rules as the caller pull request: only when it targets the default branch and adds exactly the `keel.toml` you approved and the pin and does nothing else. When an adoption pull request is already open, `/keel:setup` shows its `keel.toml` and merges it only once you approve that file. The drafted pull request holds nothing else, so add any new rules files before it, in a pull request of their own.
2. Pull request 2, after pull request 1 merges: run `/keel:setup` again. It opens the pull request that adds the CI caller `keel-pr-check.yml` from `skills/pr-check`, merges it on your word, and, run again once the check has passed on a pull request, makes its job a required check on the default branch ([Install](#install), step 4).

Pull requests open at adoption: `branches.grandfathered` exempts the branch name only. Every other check still applies, so retitle each open pull request to a Conventional Commits title whose type is one of Keel's fixed types (`feat`, `fix`, `docs`, `refactor`, `test`, `perf`, `chore`), such as `Add import` to `feat: add import`, and make its body name an owner's ticket with `Closes #n` or `Part of #n`. A grandfathered branch keeps its name, so its title type need not match a branch prefix.

Before the check can pass on a pull request open at adoption, update its branch with the default branch, by a merge or a rebase (the pull request's "Update branch" button does it). Until then the base commit GitHub records for it predates `keel.toml`, so the check judges nothing and stops with a config error that names that commit and says to update the branch with its base branch.

Each pull request open at adoption gets a Keel round 1 that reviews the whole change. Rounds run under the project's earlier review process do not count toward Keel's round number. A pull request that the earlier process sent to split or redesign is split or redesigned before any Keel round.

## Updating Keel

Run `/keel:upgrade` from the root of the checkout, as any user with access to the repository. The upgrade pull request still needs a user listed in `project.owners` of `.claude/keel.toml`. It never moves a project or a machine to an older Keel commit, and only to a commit on Keel's `main`, judged by ancestry, never by dates or names. A `FAIL` before the first `DONE` line changes nothing, unless it names a file to restore by hand. After a `DONE` line, the steps done stay, and the `FAIL` names what is left: the ticket it closed as not planned and any pushed branch to delete, or Keel's marketplace already moved to the pin.

1. When a newer release exists than the two pins on the default branch, it shows the change and, on your word, opens one chore ticket and one pull request on the branch `chore/<n>-keel-upgrade`. The pull request sets the `.claude/settings.json` pin to the release's full commit hash and keeps every other key, replaces `.github/workflows/keel-pr-check.yml` with the release's caller pinned at the same hash, and, when the release's `keel.toml` format is newer, rewrites `.claude/keel.toml` by the release's `shared/migrations.json`, read as data only from the release fetched by its full commit hash: the installed Keel applies each step with its own code, line by line so comments stay, and no code of the release runs. A step the installed Keel cannot apply is refused: install the release by hand with the two commands below at its full commit hash, type `/reload-plugins`, and run `/keel:upgrade` again. It installs nothing. Review it as a rules change: it changes the checks that judge every other pull request. When `keel.toml` changes, or only one of the two files is a rules path, list both `.claude/settings.json` and `.github/workflows/keel-pr-check.yml` in `paths.rules` first, so the pull request changes rules paths alone. A caller edited by hand is refused: move it by hand. The question ends with an approval code, a hash of the tag, the release commit, and every file shown, and your yes passes that code on. The yes run computes everything again and refuses, changing nothing, when what it would open differs from what you saw; the install below works the same way, with a code of the commit it installs.
2. Merge the pull request, then run `/keel:upgrade` again in this and every other clone, after pulling. When the pins are newer than the installed Keel, it installs exactly the pinned commit on that machine, leaves the checkout unchanged, and asks you to type `/reload-plugins`, which Claude Code runs only when you type it.

### The update notice

A `SessionStart` hook that ships with Keel adds at most one line to the session's context: `This project's two Keel pins differ. Run /keel:upgrade.` when `.github/workflows/keel-pr-check.yml` pins Keel at another commit than `.claude/settings.json` (no caller file, no check), else `This project uses Keel <pin>. Run /keel:upgrade.` when the installed Keel's files are not the tree of the commit `.claude/settings.json` pins, else `Keel <tag> is out. Run /keel:upgrade.` when the newest release is ahead of that pin. It asks GitHub's API without a token for at most 2 seconds in all, after hashing the installed Keel, keeps the newest release for 24 hours and each commit's tree and each compare for good in the plugin's data folder, and stays silent on any failure to look up or check, such as no network or GitHub's limit of 60 requests an hour; a cache that cannot be written does not silence the line. It reads only `.claude/settings.json`, the caller, the installed Keel, and its cache. It writes its cache and, while it hashes the installed Keel, a temporary git object database under the system temporary folder, removed before it exits; it writes nothing else.

### From v0.1.0

A project on `v0.1.0` takes one manual step first, since `v0.1.0` has no `/keel:upgrade`. With `<v0.2.0-sha>` the full commit hash of tag `v0.2.0`, run:

```bash
claude plugin marketplace add "quiet-node/keel#<v0.2.0-sha>" --scope project
claude plugin update keel@keel --scope project
```

Then type `/reload-plugins` and run `/keel:upgrade`, which opens the upgrade pull request with its own code.

### Releases

Releases follow one rule: every release bumps `version` in `.claude-plugin/plugin.json` and tags `v<version>` at that commit, and ships `shared/migrations.json`, data only: one step per `keel.toml` format, each a list of `rename_key`, `remove_key`, `add_default`, and `move_table` operations that the installed Keel applies.
