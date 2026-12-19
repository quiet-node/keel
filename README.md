# Keel

Keel is a Claude Code plugin that gives an agent-built repository one consistent way to write tickets, check pull requests, review changes, and write commits.

- `/keel:ticket`: writes and checks a ticket against one template for every ticket type.
- `/keel:pr-check`: CI checks that keep each pull request to one ticket, one focus, and a sane size.
- `/keel:review`: prove-it review, where a finding counts only when a run proves it.
- `/keel:commit`: Conventional Commits 1.0.0 titles with a sign-off.

Each project keeps its own values (owners, rules paths, size limit, commit scopes) in `.claude/keel.toml`.

Keel is under construction; see the open issues.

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

2. Each clone runs these once. The first adds the marketplace that step 1 declares; `claude plugin install` alone does not find it on a fresh machine.

   ```bash
   claude plugin marketplace add "quiet-node/keel#<keel-sha>" --scope project
   claude plugin install keel@keel --scope project
   ```

3. Add the project's values as `.claude/keel.toml` (the schema is `shared/keel.schema.json`).

4. Add the CI caller `skills/pr-check/keel-pr-check.yml`. A project that adopts Keel splits these steps across two pull requests, as the next section says.

The commit `<keel-sha>` holds a `.claude-plugin/marketplace.json` that pins the plugin by its own full `sha`, so one project pin fixes every Keel file. To move the pin, change `ref` in `.claude/settings.json`, then run:

```bash
claude plugin marketplace add "quiet-node/keel#<new-keel-sha>" --scope project
claude plugin update keel@keel --scope project
```

### Adopting Keel in a project

CI reads `keel.toml` from the base commit, never from the pull request, so the pull request that adds `keel.toml` cannot pass Keel's own check. Adopt Keel in two pull requests:

1. Pull request 1: the `.claude/settings.json` pin of step 1, the `.claude/keel.toml` of step 3 with `branches.grandfathered` listing every branch open at adoption, and the project's rules files. It is a rules change (`paths.rules`); it merges before Keel's CI runs in the project, and it is reviewed by hand, since `/keel:review` reads `keel.toml` from the default branch.
2. Pull request 2, after pull request 1 merges: copy the CI caller `keel-pr-check.yml` from `skills/pr-check` to `.github/workflows/`. Replace the zeros with `<keel-sha>`, and make its job a required check on the default branch.

Pull requests open at adoption: `branches.grandfathered` exempts the branch name only. Every other check still applies, so retitle each open pull request to a Conventional Commits title whose type is one of Keel's fixed types (`feat`, `fix`, `docs`, `refactor`, `test`, `perf`, `chore`), such as `Add import` to `feat: add import`, and make its body name an owner's ticket with `Closes #n` or `Part of #n`. A grandfathered branch keeps its name, so its title type need not match a branch prefix.

Each pull request open at adoption gets a Keel round 1 that reviews the whole change. Rounds run under the project's earlier review process do not count toward Keel's round number. A pull request that the earlier process sent to split or redesign is split or redesigned before any Keel round.

## Development

```bash
python3 -m unittest
claude plugin validate .
```

The scripts use Python 3.13 or later and the standard library only.

## License

MIT. See [LICENSE](LICENSE).
