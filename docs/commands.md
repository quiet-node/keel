# Commands

What each Keel command does, with an example. The examples use a project called `acme/notes` and its ticket #12, "export notes to CSV".

## `/keel:ticket`

Writes one short ticket in [Keel's layout](rules.md#ticket-and-pull-request-layouts), checks it, and files it only when the owner asks. A script checks that every required section is present and that the word limits hold. A fresh checker agent (Sonnet, read-only) then checks that every section is really filled in, not "TBD", that the ticket asks for one thing, and that a newcomer understands it. The checker answers `PASS` or `REWRITE` with one line per finding, and Keel allows three checker passes per ticket.

Example: ask for "a ticket to export notes to CSV". Keel drafts the body, proposes the plain title "Export notes to CSV" with the labels `type: feat` and `size: S`, and shows them with the checker's `PASS`. When the owner says to file it, Keel creates any missing label, runs `gh issue create` and prints the URL, for example issue #12.

## `/keel:pr`

Writes the title and the short description of the current branch's pull request in [Keel's layout](rules.md#ticket-and-pull-request-layouts), checks the description with the same script, and shows both. It opens nothing and pushes nothing.

Example: on `feat/12-export-csv`, Keel reads ticket #12 and the diff, then shows the title `feat: export notes to CSV` and a description that starts with `Closes #12`, followed by Problem and What changed.

## `/keel:pr-check`

Checks a pull request against the Keel rules before you push. CI runs the same checks (see [Install](setup.md#install)). The skill compares your branch with the pull request's base branch (the default branch when no pull request exists yet), as CI does, and prints one line per check: `PASS`, `SKIP`, or `FAIL` with the reason. The rules are in [Pull request rules](rules.md#pull-request-rules).

Example: for ticket #12 on `acme/notes`, the branch is `feat/12-export-csv`, the title is `feat: export notes to CSV`, and the body says `Closes #12`. All checks pass.

## `/keel:review`

Runs one round of review on a pull request and posts it as one GitHub pull request review, with a comment on the line of each new blocking problem whose line is in the diff. Independent reviewers read the change, a verifier proves or refutes every claim by running it or quoting the line it is about, and a script computes the result. A round never changes the branch. The rules are in [Review rules](review.md).

Example: `/keel:review 31` on pull request 31 runs round 1 over the whole change. If the review says `❌ failed` and has one comment on `src/export.rs` line 31, you commit a failing test, then the fix, and run `/keel:review 31` again for round 2.

## `/keel:commit`

Commits the staged change with a Conventional Commits 1.0.0 title, a sign-off, and no body. The title type is the branch prefix, which must equal the ticket's type (its `type:` label, else its `## Type` section), or on a branch listed in `branches.grandfathered` the type that fits the change, and a script checks the title before the commit. Keel never pushes, amends, rebases, or skips hooks.

Example: on `feat/12-export-csv`, Keel commits `feat: export notes to CSV` with `git commit -s -m "feat: export notes to CSV"`. If the ticket type were `fix` while the branch starts with `feat`, Keel stops and names both.

## `/keel:setup`

Turns on the pull request check in the current repository through `gh`, so nobody visits a GitHub settings page by hand. In a project with no `.claude/keel.toml` on the default branch, it first drafts the adoption pull request that adds `keel.toml` and the Keel pin. Run it from the root of the project's checkout, as an admin of the repository. It prints one line per step (`PASS` when already set, `DONE` when set now, `ASK` when it waits for your word, `TODO` when it waits for you to act, `FAIL` when a step is refused or fails), and running it again changes nothing already set. See [Install](setup.md#install) for the steps.

Example: in `acme/notes`, after the adoption pull request has merged, `/keel:setup` allows `pull_request_target` for the caller, opens a pull request that adds `.github/workflows/keel-pr-check.yml`, and asks once whether to merge it. On yes, it merges it. Once `pr-check / check` has passed on one pull request, a later run requires that check on the default branch and makes every merge wait until each review conversation, Keel's review threads included, is resolved.

## `/keel:upgrade`

Moves the project to the newest Keel release. It proves which Keel commit is installed from the plugin's files, reads the newest release and the two pins on the default branch, and prints whether they agree. When a newer release exists than the pins, it shows what changes and, on your word, opens one chore ticket and one pull request that move both pins. When the pins are newer than the installed Keel, it installs exactly the pinned commit on this machine. See [Updating Keel](setup.md#updating-keel).

Example: Keel releases `v0.3.0` while `acme/notes` pins `v0.2.0`. `/keel:upgrade` shows the new `.claude/settings.json` pin and caller and asks once; on yes it opens the pull request `chore/31-keel-upgrade`. After the merge, each clone runs `/keel:upgrade` again, which installs `v0.3.0` and asks you to type `/reload-plugins`.

## `/keel:roadmap`

Shows the session's roadmap in one fixed layout, the same in every project and for every kind of session: one ticket, many tickets, sub-sessions, or none. The session decides its items and writes them as a small JSON plan; `roadmap.py` checks the plan and prints the layout, so no session can drift from it. The output is a `# <name> Roadmap` title with the project's name, one `Asked:` line, one line explaining the icons, then the items. An item or a step is finished (struck), waiting for you (🔴, the whole line bold), in progress (🟡), or not started (plain), and any number can be waiting or in progress. A waiting or in-progress item carries a short clause after its title saying what is needed or who is on it, and an item with a waiting step is shown as waiting. Steps are sorted in that order of states; items keep the order of the plan. The session chooses which steps to give, and every one it gives is printed. No emoji but these two icons, and no checkbox, date, or count appears. "Roadmap for item X" prints the same layout scoped to X, under the project's title.

The roadmap shows at the start of a session's work through a `SessionStart` hook that ships with Keel: at session start there is no request yet, so the hook adds one fixed instruction to the session's context, "show the roadmap when the first request that needs work arrives", and nothing else. It runs on startup, resume, `/clear`, and compaction, reads no file, and writes nothing. A session follows the instruction, as it follows any other. Ask for the roadmap at any time with `/keel:roadmap`.

Example: a session asked to ship the next versions prints

```
# Shop Roadmap

Asked: Ship the next versions.

🔴 = waiting for you · 🟡 = in progress

- ~~Version 1~~
- 🔴 **Version 2: approve the release**
  - ~~Build it~~
  - 🔴 **Publish it**
  - 🟡 Write the release notes
  - Announce it
- 🟡 Version 3: the agent is building it
  - ~~Design it~~
  - 🟡 Write the code
  - Test it
- Version 4
```
