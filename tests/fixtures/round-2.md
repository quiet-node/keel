<!-- keel-review-round: 2 head: 0123456789abcdef0123456789abcdef01234567 -->
## Keel review round 2 of 3

Head: `0123456789abcdef0123456789abcdef01234567`. Classes: code, test-first. Panel: interim.

### Agents

| Seat | Model ID | Tokens |
|---|---|---|
| correctness | claude-opus-5-5 | 41250 |
| tests_and_simplicity | claude-sonnet-5-5 | 22310 |
| invariants_lens | claude-opus-5-5 | 30120 |
| breaker | claude-opus-5-5 | 38900 |
| verifier | claude-opus-5-5 | 52400 |
| Total | | 184980 |

### Claims

- **C1** (breaker) `src/ledger.py:42`: A transfer of zero leaves a ledger row with no matching entry.
  - Grade: defect, owned by this pull request.
  - Verdict: confirmed by `python3 -m unittest scratch.test_zero_transfer`.
- **C2** (correctness) `src/ledger.py:77`: Two concurrent transfers can both pass the balance check.
  - Grade: defect, owned by this pull request.
  - Verdict: refuted by `python3 -m unittest scratch.test_forced_order`.
- **C3** (tests_and_simplicity) `src/ledger.py:12`: The helper name `check` says nothing about what it checks.
  - Grade: suggestion.
  - Verdict: confirmed by the line src/ledger.py:12: `def check(rows):`.
- **C4** (invariants_lens) `src/importer.py:9`: Import of an empty file writes a header row.
  - Grade: defect, predates this pull request, ticket #58.
  - Verdict: confirmed by `python3 -m unittest scratch.test_empty_import`.

### Refutations

- C2: `python3 -m unittest scratch.test_forced_order` reaches the claimed state: the second transfer reads the balance after the first commits.

### Contests

- C1: rejected, on `python3 -m unittest tests.test_ledger.ZeroTest`.

### Fixes

- `89abcdef0123456789abcdef0123456789abcdef` fixes R1-C2: fail before pass `python3 -m unittest tests.test_ledger.RoundingTest`: pass.
- `fedcba9876543210fedcba9876543210fedcba98` fixes R1-C5: exempt as flaky, loaded rerun `scripts/loaded_rerun.sh tests.test_sync.TimeoutTest`.

### Result

**Not clean.**
