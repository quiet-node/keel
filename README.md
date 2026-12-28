# Keel

[![CI](https://github.com/quiet-node/keel/actions/workflows/ci.yml/badge.svg)](https://github.com/quiet-node/keel/actions/workflows/ci.yml)
[![Release](https://img.shields.io/github/v/release/quiet-node/keel)](https://github.com/quiet-node/keel/releases)
[![License](https://img.shields.io/github/license/quiet-node/keel)](LICENSE)

**One consistent way of working for AI agents, in any GitHub repository.**

AI agents write the code now, and each one tends to work its own way. Keel gives every agent the same conventions, from ticket to merge, and checks that each change follows them. It is a [Claude Code](https://code.claude.com/docs) plugin, built for agents first. People can work by the same rules.

## Why Keel

Whichever agent does the work, every change takes the same shape:

| Part | The convention | Example |
|---|---|---|
| Ticket | One goal, written in fixed sections | #12 "Export notes to CSV" |
| Branch | `<type>/<ticket>-<slug>` | `feat/12-export-csv` |
| Commit | A [Conventional Commits](https://www.conventionalcommits.org) title and a sign-off | `feat: export notes to CSV` |
| Pull request | Exactly one ticket, and a title of the same type | `Closes #12` |
| Review | Proof for every finding | Round 1: ✅ passed |

- **Agents come first.** Each step is a command an agent can run, with a result it can act on, such as `FAIL` and the reason.
- **Agents check agents.** Independent agents review each change, and another must prove a finding before it counts.
- **Rules, not reminders.** An agent can ignore a prompt. A required check on GitHub tests the ticket, branch and title of each pull request, and a pull request cannot loosen its own rules.
- **You stay in charge.** Work starts from a ticket written by an owner you list.

## Commands

Keel has seven commands. [Commands](docs/commands.md) shows an example of each.

| Command | What it does |
|---|---|
| `/keel:ticket` | Drafts a ticket, checks it, and files it when you ask |
| `/keel:commit` | Commits the staged change with a Conventional Commits title and a sign-off |
| `/keel:pr-check` | Checks a pull request against the rules before you push |
| `/keel:review` | Runs one round of review and posts it on the pull request |
| `/keel:setup` | Adds Keel to a repository and turns on its required check |
| `/keel:upgrade` | Moves a project to the newest Keel release |
| `/keel:roadmap` | Shows what the session has done and what is next |

## Install

You need Claude Code, git 2.40 or later, Python 3.13 or later, and the [GitHub CLI](https://cli.github.com) logged in as an admin of the repository.

1. Get the full commit hash of the [newest release](https://github.com/quiet-node/keel/releases/latest), with its tag in place of `<tag>`. The command prints the hash:

   ```bash
   gh api "repos/quiet-node/keel/commits/<tag>" --jq .sha
   ```

2. From the root of your project, install Keel at that commit, with the printed hash in place of `<keel-sha>`:

   ```bash
   claude plugin marketplace add "quiet-node/keel#<keel-sha>" --scope project
   claude plugin install keel@keel --scope project
   ```

3. Start Claude Code in the project and run `/keel:setup`. It opens the pull request that adds Keel's settings, and asks before it merges anything. Run it again after each merge, and once more after the check has passed on one pull request. Setup is complete when every line says `PASS` or `DONE`.

[Setup](docs/setup.md) explains each step, how to do it by hand, and how to adopt Keel with pull requests already open. If the check of a public repository ends in `startup_failure`, [allow `pull_request_target`](docs/setup.md#set-up-by-hand) for Keel's workflow file.

## How it works

1. **Ticket.** `/keel:ticket` writes ticket #12, "Export notes to CSV".
2. **Branch.** The work happens on `feat/12-export-csv`, committed with `/keel:commit`.
3. **Check.** `/keel:pr-check` tests the ticket, branch, title, and size. CI runs the same checks.
4. **Review.** `/keel:review` runs a round. You fix each blocking problem and run it again until a round is clean.
5. **Merge.** GitHub allows the merge once the check has passed and every review conversation is resolved.

## Configuration

A project sets only what differs, in `.claude/keel.toml`. Only the version and the owners are required:

```toml
version = 1

[project]
owners = ["acme-owner"]
```

[Settings](docs/settings.md) lists every key, such as a size limit for pull requests or the project's own test command.

## Documentation

- [Commands](docs/commands.md): each command, with an example
- [Setup](docs/setup.md): install, adopt, and update Keel
- [Settings](docs/settings.md): every key of `.claude/keel.toml`
- [Ticket and pull request rules](docs/rules.md): what the checks enforce
- [Review rules](docs/review.md): reviewers, proof, severity, and rounds

## Updating Keel

Run `/keel:upgrade`. It shows what changes and, when you say yes, opens a pull request that moves the project to the newest release. After the merge, run it again in each clone to install that release. [Updating Keel](docs/setup.md#updating-keel) covers the details and updating by hand.

## Development

```bash
python3 -m unittest
claude plugin validate .
```

The scripts use the Python standard library only.

## License

[MIT](LICENSE)
