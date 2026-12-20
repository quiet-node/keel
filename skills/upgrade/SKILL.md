---
name: upgrade
description: Move the current repository to the newest Keel release through gh, proving which Keel commit is installed by its files, reading the newest release and the two pins on the default branch, and then, on the owner's yes, either opening one chore ticket and one pull request that move both pins to the release and migrate keel.toml by the release's migrations.json, read as data, or installing the pinned commit on this machine. Use when Keel cuts a release, or after an upgrade pull request merges, from the root of the checkout.
---

# /keel:upgrade

Move the repository of the current checkout to the newest Keel release. The script prints one line per step: `PASS` (already set), `DONE` (set now), `ASK` (waits for the user's word), `TODO` (waits for the user to act), or `FAIL` (refused or failed). A `DIFF` line names a file the upgrade pull request changes, and the unified diff of that file follows, each line indented four spaces. A `FAIL` before the first `DONE` line changes nothing, unless it names a file to restore by hand. After a `DONE` line, the steps done stay, and the `FAIL` names what is left: the ticket it closed as not planned and any pushed branch to delete, or Keel's marketplace already moved to the pin.

The script first proves which Keel commit is installed: only a commit whose tree equals the installed files counts. It reads the newest release and the two pins on the default branch, `.claude/settings.json` and `.github/workflows/keel-pr-check.yml`, and reports whether they equal each other, the installed Keel, and the newest release. No code of a newer release runs: its caller, schema, and `shared/migrations.json` are read as data, and the installed Keel applies the migration steps itself. It orders commits by ancestry on Keel's `main` only, and never moves a project or a machine to an older Keel commit. The user needs no admin rights on the repository that the remote `origin` names; opening the upgrade pull request needs a user listed in `project.owners` of `.claude/keel.toml`.

## Steps

1. Run `python3 "${CLAUDE_PLUGIN_ROOT}/skills/upgrade/upgrade.py"` from the root of the checkout.
2. Show every line of the output, unchanged.
3. If the last line is `ASK upgrade: move Keel from <old> to <tag> (<commit>), approval code <code>`, a newer release exists than the pins. Show the `DIFF` of each file and ask the user once whether to open one chore ticket and one pull request with those changes, saying the pull request is a rules change and installs nothing. On a clear yes, run `python3 "${CLAUDE_PLUGIN_ROOT}/skills/upgrade/upgrade.py" --yes <code>`, with `<code>` copied exactly from the end of that `ASK` line, and show every line again. On anything else, stop.
4. If the last line is `ASK sync: install Keel <commit> on this machine, approval code <code>`, the pins on the default branch are newer than the installed Keel. Ask the user once whether to install that commit on this machine. On a clear yes, run `python3 "${CLAUDE_PLUGIN_ROOT}/skills/upgrade/upgrade.py" --yes <code>`, with `<code>` copied exactly from the end of that `ASK` line, and show every line again. On anything else, stop.
5. If the last line starts with `TODO`, tell the user what it asks: to merge the upgrade pull request and then run `/keel:upgrade` again, or to type `/reload-plugins` so this session loads the Keel just installed. Never type `/reload-plugins` for the user: Claude Code runs it only when the user types it.
6. Exit 2 means a step was refused or failed, including when `gh`, `git`, or `claude` cannot run or `gh` answers in an unexpected form: show the `FAIL` line and stop. When a `DONE` line came before it, tell the user what the `FAIL` line names as left.

## Never

- Never run `--yes` without the user's yes to the last `ASK` line in this conversation, and never with a code other than the one that line ends with.
- Never run the script again on your own to get a new approval code after a `FAIL` saying what would open or install changed since the user said yes: the yes covered only what was shown, so a new code needs the user to run `/keel:upgrade` and say yes again.
- Never move a pin, edit the caller, or run `claude plugin` by hand to make a step pass.
