# Keel

Keel is a Claude Code plugin that gives an agent-built repository one consistent way to write tickets, check pull requests, review changes, and write commits.

- `/keel:ticket`: writes and checks a ticket against one template for every ticket type.
- `/keel:pr-check`: CI checks that keep each pull request to one ticket, one focus, and a sane size.
- `/keel:review`: prove-it review, where a finding counts only when a run proves it.
- `/keel:commit`: Conventional Commits 1.0.0 titles with a sign-off.
- `/keel:config`: prints the project's resolved `.claude/keel.toml`, or names each bad key.

Each project keeps its own values (invariants, risky paths, commands, size limit, models) in `.claude/keel.toml`.

## Replay

`scripts/replay.py` replays frozen review designs on a project's known defects and clean controls ([SPEC.md](SPEC.md) section 6.4). It reports catches, noise, and tokens as facts; it gives no adoption verdict, and it never posts to GitHub.

```
python3 scripts/replay.py --corpus corpus.json --design interim.json --design candidate.json --runs 3 --out-dir out/
```

Add `--plan` to print the number of runs and stop. The first `--design` is the baseline.

**Cost.** One review round costs about $16, and every run is one round. A full replay of 36 entries, 2 designs, and 3 runs is 216 runs, about $3,500; the cost runs from hundreds to thousands of dollars with the corpus and the number of designs. The tool prints the planned run count before it starts, and `--plan` prints it and stops, so check the count first.

Each run is sealed. The design command starts in a fresh checkout of the entry's `base`, so the reviewed change's own `CLAUDE.md` and `.claude/` never load. The `head` is a separate read-only checkout at `KEEL_REPLAY_HEAD_DIR`. The command also gets `KEEL_REPLAY_BASE`, `KEEL_REPLAY_HEAD`, `KEEL_REPLAY_OUT` (where it writes its round record), and `KEEL_REPLAY_TICKET`. Both checkouts are removed afterward. The tool checks each design's frozen hash before and after every run. A design that edits its frozen files fails that run, and the replay stops with exit 2 after it writes the report for the runs done.

The runner sets `CLAUDE_CODE_DISABLE_ADVISOR_TOOL=1` and `CLAUDE_CODE_DISABLE_AUTO_MEMORY=1` for every design command, whatever the caller's environment says. One review with the advisor on cost $13 of its $29 in two calls that sent the whole history to a stronger model; a check on a trivial prompt (`--model haiku`) showed an `advisor_message` iteration and a second model in `modelUsage` with the advisor on, and neither with it off. A design that runs `claude -p` should also pass `--setting-sources project --strict-mcp-config --disable-slash-commands`, which skips the user's settings, `CLAUDE.md`, MCP servers, and skills while the base checkout's own project config still loads. Those flags belong to the design's `command`, not to the runner.

The corpus is a JSON file. `defects` hold `id`, `pr`, `base`, `head`, `ticket_file`, `locations`, and an optional `match_regex`; `controls` hold `id`, `pr`, `base`, `head`, and `ticket_file`. Each defect location carries its own file and its own optional `line_ranges`:

```json
{"id": "D1", "pr": 7, "base": "<40 hex>", "head": "<40 hex>", "ticket_file": "tickets/pr-7.md",
 "locations": [{"file": "src/a.rs", "line_ranges": [[10, 40]]}, {"file": "src/b.rs"}],
 "match_regex": "(?i)drops a row"}
```

Unknown keys are allowed and ignored, at every level, so a project can keep its own notes in the corpus.

The design is in [SPEC.md](SPEC.md). Keel is under construction; see the open issues.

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

3. Add the project's values as `.claude/keel.toml` (SPEC section 8; the schema is `schema/keel.schema.json`), then run `/keel:config`. It prints the resolved config, or the checker's error naming each bad key.

4. Add the CI callers from `examples/callers`. A project that adopts Keel splits these steps across two pull requests, as the next section says.
5. Install the merge lock (SPEC section 9), so a pull request merges only with a clean Keel review round for its current head:
   - The caller `examples/callers/keel-review-gate.yml`, which step 4 copies to `.github/workflows/keel-review-gate.yml`, runs the gate. GitHub runs only the default branch's copy for `pull_request_target` and `issue_comment`, so the gate works once that caller is merged.
   - In the repository's Settings, Rules, Rulesets, edit the ruleset that targets the default branch. Turn on **Require status checks to pass**, add the check `keel/review` next to the checks already listed, and choose **GitHub Actions** as its source, so a status set with a personal token does not count. A workflow on any branch of the repository still can set it (SPEC section 9, known limits). Check it once after applying it: a `keel/review` status set with `gh api` and a personal token must leave the check unmet, and the gate's own status must meet it.
   - Through the API, read the ruleset with `gh api repos/<owner>/<repo>/rulesets/<id>`, add `keel/review` to the `required_status_checks` list of its existing `required_status_checks` rule, and never replace the checks already there; then send the whole ruleset back with `gh api --method PUT repos/<owner>/<repo>/rulesets/<id> --input <file>`. For a ruleset that already requires a CI check named `required`, the rule becomes:

     ```json
     {"type": "required_status_checks", "parameters": {"strict_required_status_checks_policy": false, "required_status_checks": [{"context": "required", "integration_id": 15368}, {"context": "keel/review", "integration_id": 15368}]}}
     ```

   The check applies to pull requests that an owner opens from the repository itself; for a fork's or a non-owner's pull request the gate posts nothing, so its required check stays unmet unless its head is a commit that an owner's pull request already turned green. The check reads `project.owners` from the default branch's `.claude/keel.toml`: only round comments posted by those accounts count. A new push makes it pending until `/keel:review` posts a new round, or records a push that only merges the default branch.

The commit `<keel-sha>` holds a `.claude-plugin/marketplace.json` that pins the plugin by its own full `sha`, so one project pin fixes every Keel file. To move the pin, change `ref` in `.claude/settings.json`, then run:

```bash
claude plugin marketplace add "quiet-node/keel#<new-keel-sha>" --scope project
claude plugin update keel@keel --scope project
```

Cloud sessions skip `extraKnownMarketplaces`; SPEC section 9 covers them.

### Adopting Keel in a project

CI reads `keel.toml` from the base commit, never from the pull request (SPEC section 4.2), so the pull request that adds `keel.toml` cannot pass Keel's own check. Adopt Keel in two pull requests:

1. Pull request 1: the `.claude/settings.json` pin of step 1, the `.claude/keel.toml` of step 3 with `branches.grandfathered` listing every branch open at adoption, and the project's rules files. It is a harness change; it merges before Keel's CI runs in the project, and it is reviewed by hand, since `/keel:review` reads `keel.toml` from the default branch.
2. Pull request 2, after pull request 1 merges: the CI callers (SPEC section 9). Copy each workflow in `examples/callers` to `.github/workflows/`, and `examples/callers/keel-prepare/` to `.github/actions/keel-prepare/` with its `steps` set to install the project's toolchain. Replace the zeros with `<keel-sha>`, make the jobs of `keel-pr-check.yml` required checks on the default branch, and add `keel/review` to the ruleset as step 5 says. `keel-ticket-check.yml` runs on issues, never on a pull request, so it is not a required check.

Pull requests open at adoption: `branches.grandfathered` exempts the branch name only. Every other check still applies, so retitle each open pull request to a Conventional Commits title whose type is in `commits.types`, such as `Add import` to `feat: add import`, and make its body name an owner's ticket with `Closes #n` or `Part of #n`. A grandfathered branch keeps its name, so its title type need not match a branch prefix.

Each pull request open at adoption gets a Keel round 1 that reviews the whole change. Rounds run under the project's earlier review process do not count toward Keel's round number. A pull request that the earlier process sent to split or redesign is split or redesigned before any Keel round.

## Development

```bash
python3 -m unittest
claude plugin validate .
```

The scripts use Python 3.13 or later and the standard library only.

## License

MIT. See [LICENSE](LICENSE).
