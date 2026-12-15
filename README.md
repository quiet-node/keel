# Keel

Keel is a Claude Code plugin that gives an agent-built repository one consistent way to write tickets, check pull requests, review changes, and write commits.

- `/keel:ticket`: writes and checks a ticket against one template for every ticket type.
- `/keel:pr-check`: CI checks that keep each pull request to one ticket, one focus, and a sane size.
- `/keel:review`: prove-it review, where a finding counts only when a run proves it.
- `/keel:commit`: Conventional Commits 1.0.0 titles with a sign-off.
- `/keel:setup`: copies Keel's CI files into a project at the pinned Keel version.

Each project keeps its own values (invariants, risky paths, commands, size limit, models) in `.claude/keel.toml`.

The design is in [SPEC.md](SPEC.md). Keel is under construction; see the open issues.

## License

MIT. See [LICENSE](LICENSE).
