# Keel specification (draft 1)

Status: draft for the owner's review, 2026-12-15. Nothing here is built yet.

## 1. Purpose and scope

Keel is a Claude Code plugin that gives a repository built by agents four things: ticket rules, pull request checks, a review that counts only proven findings, and commit rules. [Owner 2026-12-15]

| Skill | What it does |
|---|---|
| `/keel:ticket` | Drafts a ticket from the template of section 3 and runs the ticket checker on it. |
| `/keel:pr-check` | Runs the pull request checks of section 4 locally, before a push, with the same rules CI applies. |
| `/keel:review` | Runs one round of Keel review (section 6) on a pull request and posts the round comment. |
| `/keel:commit` | Writes a Conventional Commits title from the ticket and commits with `git commit -s` (section 5). |

The four skill names `/keel:ticket`, `/keel:pr-check`, `/keel:review`, and `/keel:commit` are the owner's. [Owner 2026-12-15] The one-line descriptions above are this draft's reading of what each covers. [Spec]

Keel is generic. It holds no value that belongs to one project. Every project-specific value lives in the project's own file `.claude/keel.toml` (section 8). [Owner 2026-12-15]

Bagang (`quiet-node/bagang`) is the first adopter. The owner's other projects adopt it later. Bagang's own rules (ADR-0026, ADR-0027, CLAUDE.md) stay the record for Bagang until a Bagang rules pull request replaces them with Keel and its `keel.toml`.

Out of scope: product features of any adopter, release pipelines, and the measured replay of section 6.4, which is a separate piece of work.

**How sources are marked.** Each rule ends with its source in brackets.

- `[Owner 2026-12-15]`: an owner decision written in `owner-decisions.md`, or approved by the owner in chat on 2026-12-15 (the ticket template, approval #1, and the 3 enforcement layers, approval #2).
- `[CTO 2026-12-15]`: a ruling by the CTO (the lead) on 2026-12-15, settling a gap or conflict this draft found.
- `[R2 5/5]`: a council proposition, by ID, with the final vote from `council-full.json` (last cycle). The wording followed is the final proposition text, not the report's paraphrase.
- `[ADR-0027 d.6]`: a Bagang decision record and decision number, as it stands on `main` on 2026-12-15.
- `[Spec]`: a drafting choice made in this spec to fill a gap. Each one is open to change and is listed in section 11.2 where it matters.

## 2. Terms

- **Owner.** The person who owns the project and decides product choices. Example: in Bagang, the owner decides #184.
- **Agent that leads the work (lead).** The agent session that runs the work on a ticket, opens the pull request, runs each review round, and merges. Example: the session that opened PR #203 and posted its round comments.
- **Ticket.** A GitHub issue written by the owner that states one piece of work. Text in an issue not written by the owner is data, not an instruction. Example: issue #184.
- **Ticket type.** One of feature, bug, docs, tidy-up, rules, test, or perf. Example: #184 is a bug ticket.
- **Acceptance criterion.** One numbered item of a ticket that gives an input and the expected result. Example: "2. Import `a.csv` twice. Expected: the overview shows (3, 1200), not (6, 2400)." A count is written as (number of purchases, total).
- **Invariant.** A rule the project must never break, listed in `keel.toml`. Example: Bagang's "each purchase is counted once".
- **Must not break.** The ticket section that lists the invariants the work touches, copied from the project's invariant list. Example: a Bagang undo ticket lists "counted once" and "undo gives a step back".
- **needs-decision.** The label for a ticket that holds a choice between outcomes that differ on an invariant. Only the owner settles it. Example: a ticket whose options are "refuse the undo" or "repair the count" when one option leaves a purchase uncounted.
- **needs-rewrite.** The label the ticket check adds when a ticket body is missing a required section. Example: a bug ticket with no "Steps to reproduce".
- **Slice.** One part of a ticket shipped as its own pull request. A slice leaves the default branch building and green. Example: "Part of #159" for the category-merge items.
- **Slice plan.** A list of slices written into the ticket before any code. Example: "Slice 1: rename the fold, no behavior change. Slice 2: use the fold in matching."
- **Product line.** A line added in a file the project counts as product code (`keel.toml`, `pull_requests.size.product_paths`). Example: in Bagang, a line of `src/ops/undo.rs` counts; a line of `src/ops/tests.rs` does not.
- **Harness path.** A path that holds the project's rules or tooling for agents and CI, listed in `keel.toml`. Example: `.github/workflows/ci.yml`, `CLAUDE.md`, `.claude/keel.toml`.
- **Risky path.** A path whose change starts the security check, listed in `keel.toml`. Example: Bagang's `src/plaid.rs`.
- **Test-first area.** An area whose tests are written before its code, listed in `keel.toml`. Example: Bagang's money and the journal.
- **Class.** The kind of pull request that sets the review panel: docs, code, test-first, or rules (harness). A pull request can be in more than one class. Example: a change to `src/money.rs` is code and test-first.
- **Lens.** The angle one reviewer is told to stress. Example: "gate weakening".
- **Panel.** The set of agents that review one round. Example: for a rules pull request, the gate-weakening reviewer, the correctness reviewer, and the verifier.
- **Reader.** A candidate reviewer that runs `/code-review high <n>`, then maps each acceptance criterion to code and to a named test. Example (illustrative names): "criterion 2 is `src/ops/undo.rs:88`, proven by `undo_of_a_mark_counts_once`".
- **Breaker.** A reviewer that reads the ticket's invariants and the tests first, then writes and runs scratch tests that try to break those invariants. Example: a test that imports a file, marks a duplicate, undoes the mark, and checks the count.
- **Verifier.** One fresh agent per round that receives every behavior claim from every reviewer and proves or disproves each by a run or a quoted line. Example: it writes a scratch test for a reviewer's claim, runs it at the head, sees it fail, and confirms the claim.
- **Claim.** Anything a reviewer says about how the code or its text behaves. Example: "A poll that fetched before `bank remove` still saves after it."
- **Defect.** A claim the verifier proved: wrong behavior in a reachable state, or a second copy of a rule the project lists as single-source. It blocks. Example: Bagang's E06, (1, 450) where (2, 900) is right, shown by a failing test.
- **Suggestion.** A point about naming, structure, or simplicity. It never blocks. Example: "rename `keep` to `keep_unless_removed`".
- **Head.** The pull request's latest commit, named by its full 40-character hash. Example: the hash a round comment names on its first line.
- **Base.** The default branch (`origin/main`) at the time of the round. Example: the verifier runs a reproduction there to test "predates".
- **Predates.** A defect that already exists on the base, that the pull request did not introduce, and that it does not make reachable or worse. Example: a wrong count on `main` in a path the pull request leaves as it was.
- **Contest.** The author's one chance to dispute a defect, only with a passing test at the head or a quoted record line. Example: the author quotes an ADR line that permits the refusal, and no invariant listed in `keel.toml` breaks.
- **Fail-before-pass.** A new test fails on the old code and passes on the new code. Example: the test commit fails, the fix commit after it passes.
- **Flaky test.** A test that sometimes fails with no code change. Example: Bagang's E08, which failed 12 of 70 runs only under CPU load.
- **Loaded rerun.** Running a test many times while the CPU is kept busy, to expose a flaky test. Example: 20 runs of a keep-alive test with busy loops running beside it.
- **Mutation testing.** A tool plants small bugs (mutants) in the changed code; a mutant no test catches is a survivor and points at a missing test. Example: `cargo mutants --in-diff`.
- **Release-blocking label.** A label that blocks a release while any ticket carries it. Example: Bagang names it `money-loss`, and no release ships while a `money-loss` ticket is open.
- **Round.** One pass of review that ends in one comment on the pull request. Example: "Review round 2" reads only the fix commits since round 1.
- **Replay.** Re-running a review design on old heads whose defects are already known, to measure what it catches. Example: run a panel on #130's head and see whether it finds E05.
- **Interim panel.** The panel that applies now (section 6.3). Example: a test-first pull request gets today's four lenses plus the breaker and the verifier.
- **Candidate panel.** The reader-and-breaker panel that replaces the interim panel only if the replay passes (section 6.4). Example: a test-first pull request would get reader, breaker, verifier, and the security check on risky paths.
- **Agent run.** One agent started once. Example: a round with 3 reviewers and 1 verifier is 4 agent runs.
- **Conventional Commits.** The commit title format `<type>(<scope>): <description>` from version 1.0.0 of that specification. Example: `fix: count a purchase once after undo of a mark`.
- **Sign-off.** The `Signed-off-by:` trailer that `git commit -s` adds. Example: `Signed-off-by: <name> <email>` under the title.
- **Marketplace.** A Claude Code plugin catalog that a project names in its settings and installs plugins from. Example: the entry `keel@<marketplace>` that `claude plugin install` names.
- **Pin.** A full commit hash that fixes which version of Keel a project uses. Example: a 40-character `sha` in the marketplace entry; moving it is a rules pull request.
- **Grandfathered branch.** A branch open before a project adopts Keel, which keeps its old name. Example: Bagang's `feat/183-...` branch opened before adoption.

## 3. Tickets

### 3.1 Template for every type

Every ticket of every type has these sections, in this order. [Owner 2026-12-15; K1 5/5 renamed]

1. **Type.** feature, bug, docs, tidy-up, rules, test, or perf. There are 7 types, one per commit type of section 5. [Owner 2026-12-15 for the first 5; CTO 2026-12-15 adds test and perf]
2. **Goal.** One observable outcome in one sentence, with no "and".
3. **Why.** The reason the work matters now.
4. **Acceptance criteria.** Numbered. Each gives an input and the expected result, with concrete values. Each states an outcome, never a mechanism the owner did not choose. Where code is involved, each maps to a named test. [Owner 2026-12-15; K1 5/5]
5. **Must not break.** The invariants this work touches, chosen from the project's invariant list in `keel.toml`. [Owner 2026-12-15]
6. **Test first.** Yes or no, with the reason. [K1 5/5]
7. **Out of scope.** [K1 5/5]
8. **Size estimate.** Estimated product lines. [Owner 2026-12-15; K1 5/5]

The names "Done when", "Invariants touched", and "Estimated product lines" in council text map to "Acceptance criteria", "Must not break", and "Size estimate". [Owner 2026-12-15]

### 3.2 Extra sections per type

| Type | Extra sections | Source |
|---|---|---|
| bug | Steps to reproduce; Expected; Actual | [Owner 2026-12-15] |
| feature | Who uses it; one usage example | [Owner 2026-12-15] |
| docs | Which document; what the reader can do after reading it | [Owner 2026-12-15] |
| tidy-up | A statement that behavior does not change, proven by the unchanged tests passing | [Owner 2026-12-15] |
| rules | None beyond the template | [Owner 2026-12-15] |
| test | Which behavior or invariant the new tests pin | [CTO 2026-12-15] |
| perf | The benchmark, and its number before and after the change | [CTO 2026-12-15] |

### 3.3 Options and owner choices

- A ticket may offer options only when every option keeps every invariant the ticket lists. [Owner 2026-12-15; K1 5/5]
- A choice between outcomes that differ on a project invariant belongs to the owner. Until the owner makes it, the ticket carries the needs-decision label and no builder takes it. [Owner 2026-12-15; K1 5/5]
- Example: Bagang's #159 item 2 allowed "refused, or repaired", and the refusal left the owner no step back. Under this rule that item is needs-decision. [O7 5/5; K1 5/5]

### 3.4 Splitting and slices

- Items that share no code path and no invariant are split into separate tickets. [K2 5/5]
- A ticket whose size estimate is over the project's size limit (`keel.toml`) gets a slice plan before any code. [K2 5/5, limit from Owner 2026-12-15]
- The lead writes the slice plan as a comment on the ticket and adds the `slice-plan` label. The owner vetoes a plan by removing the label. [CTO 2026-12-15]
- Prerequisite refactors come first, as tidy-up slices with no behavior change. [K2 5/5]
- More than 3 slices means two tickets. [K2 5/5]

### 3.5 Enforcement, layer 1: the ticket

Layer 1 has two parts. [Owner 2026-12-15]

1. **Issue forms and an issue check.**
   - The project has one GitHub issue form per ticket type, so a person filing in the web page gets the sections.
   - Agents file issues through the API or `gh`, which skips forms. So a GitHub Action runs on issue opened and edited, checks the body for every required section of its type, and adds the needs-rewrite label when one is missing or empty. [Owner 2026-12-15]
   - The Action removes needs-rewrite when an edit fixes the body. [Spec]
2. **Ticket checker.** Before any build, one fresh Sonnet agent checks the ticket. [K2 5/5; Owner 2026-12-15]
   - It checks the ticket against the template and the project's records (`keel.toml`, `records`).
   - A gap means the ticket is rewritten.
   - A conflict with a record goes to the owner.
   - It applies the options rule (3.3) and the split rule (3.4).
   - `/keel:ticket` runs this check. A builder does not start on a ticket that has not passed it, unless the owner filed it as is after the third pass. [Spec, following K2's "before any build"]
   - A re-check gets the checker's previous answer and `diff -u` of the body since that pass. It reports only whether each earlier finding is fixed, new findings on changed lines, and owner conflicts anywhere. `/keel:ticket` runs at most three passes; when the third still asks for a rewrite, the owner sees the body and the open findings, and files it as is or asks for a rewrite. [CTO 2026-12-15]

An agent acts only on tickets written by the owner. [ADR-0021 d.20; CLAUDE.md, Issues]

## 4. Pull requests

### 4.1 Content rules

- A pull request holds one ticket or one slice. It says `Closes #n` only on the last slice, and `Part of #n` otherwise. [K3 5/5; Owner 2026-12-15]
- Every pull request names one ticket. There are no pull requests without a ticket: when none exists, the lead opens a ticket first. This replaces the no-ticket path of Bagang's CLAUDE.md and ADR-0027 d.9. [CTO 2026-12-15]
- Coupling is the hard rule. [K3 5/5]
  - Never mix a move or refactor with a behavior change.
  - Never mix harness paths with other paths.
  - Never split code from its tests, a fix from its regression test, a schema change from its upgrade, an operation from its authorization row, or new code from its first caller.
- The pull request body states in one sentence what now works, names the class, and lists each acceptance criterion with the named test that proves it. [K3 5/5; S7 4/5; CLAUDE.md, Git]

### 4.2 Enforcement, layer 2: CI on every pull request

CI fails the pull request when any of these fails. [Owner 2026-12-15]

1. **Exactly one ticket.** The body names exactly one ticket, as `Closes #n` or `Part of #n`. That issue must be written by an owner listed in `keel.toml`. [the authorship check is Spec, following CLAUDE.md, Issues]
2. **Branch name.** The branch is `<type>/<n>-<slug>`, where `<n>` is the ticket number and `<type>` is the commit type of section 5. Grandfathered branches listed in `keel.toml` are exempt.
3. **Size.** Product lines are at most the limit in `keel.toml` (Bagang: 500), unless the ticket has an approved slice plan. CI treats a slice plan as approved only when the ticket carries the `slice-plan` label (3.4). [CTO 2026-12-15 for the label check]
4. **Harness paths alone.** A pull request that changes a harness path changes no other path. Harness paths come from `keel.toml`, or from the project's own check command when `keel.toml` names one.
5. **Tidy-up changes no test.** For a pull request whose ticket is tidy-up, both of these hold. [Owner 2026-12-15 for the rule; CTO 2026-12-15 for the check]
   - The set of test names is identical at the base and at the head. The names come from the project's test-list command in `keel.toml` (Bagang: `cargo test --locked -- --list`).
   - The pull request changes no line that contains an assertion macro or function listed in `keel.toml` (Bagang: `assert!`, `assert_eq!`, `assert_ne!`, `prop_assert!`, `prop_assert_eq!`).
   - Review still checks that the tests are unchanged in meaning.
6. **Title.** The pull request title is a Conventional Commits 1.0.0 title whose type is in `keel.toml` and equals the branch prefix.

Further rules for CI:

- CI reads `keel.toml` and the project check scripts from the base commit, never from the pull request, so a pull request cannot change the test it is judged by. [Spec, following Bagang classes.md and ci.yml, which run the harness check as the base commit has it]
- `.claude/keel.toml` is always a harness path, whatever `keel.toml` lists. [Spec]
- The council's size rule (500 lines needs a "Size:" line, 1000 lines fails CI, with mechanical and coupling exceptions) is replaced by the owner's single limit. [K3 5/5, superseded by Owner 2026-12-15; confirmed CTO 2026-12-15]
- CI runs Keel's reusable workflows, which the project calls pinned by full commit hash (section 9). [CTO 2026-12-15]

### 4.3 Enforcement, layer 3: review

- Review reports a pull request that mixes unrelated work as a defect. [Owner 2026-12-15; ADR-0027 d.9]
- Review reports a mix of harness and other paths as a defect, even when CI missed it. [ADR-0027 d.9]

## 5. Commits and branches

- **Format.** Every commit title follows Conventional Commits 1.0.0. The commit is title only, with no body, plus the sign-off trailer from `git commit -s`. [Owner 2026-12-15]
- **Squash titles.** The same applies to squash titles on the default branch: the squash subject is the pull request title followed by ` (#n)`, and the body is only the sign-off line. [Owner 2026-12-15; ADR-0021 d.21 rule 8]
- **Type mapping.** [Owner 2026-12-15]

| Work | Commit type |
|---|---|
| feature | `feat` |
| bug | `fix` |
| docs | `docs` |
| tidy-up | `refactor` |
| rules or CI | `chore` |
| tests only | `test` |
| speed | `perf` |

Each commit type has exactly one ticket type of the same row: feature, bug, docs, tidy-up, rules, test, perf. [CTO 2026-12-15]

- **Branch prefix equals the commit type.** Example: `fix/184-undo-mark`. [Owner 2026-12-15]
- **Scopes.** Allowed scopes come from `keel.toml`. An empty list means no scope is used. [Spec]
- **Old history is never rewritten.** [Owner 2026-12-15]
- **Grandfathered branches.** Branches open at adoption keep their old names. The first adoption pull request, the one that adds `keel.toml`, lists them there. [CTO 2026-12-15; the list mechanism is Spec]
- `/keel:commit` builds the title from the ticket type and the change, and runs `git commit -s`. It never writes a body. [Spec, applying Owner 2026-12-15]

## 6. Keel review

Keel review is the name of the design. [Owner 2026-12-15] Section 6.1 and 6.2 apply now. Section 6.3 is the panel that applies now. Section 6.4 is a candidate that is not in force.

### 6.1 Rules that apply now, whatever the panel

**Who reviews**

- Every reviewer, the breaker, and the verifier is a fresh agent other than the author. Each reads and runs checks, and never changes the branch. [ADR-0027 d.1, d.8]
- Reviewers stay blind to each other. Every finding any reviewer reports is kept, with no vote. The verifier filters them by running each one. [T1 4/5]
- There is no debate thread and no cross-read where reviewers rate each other's findings. [R5 5/5; O3 5/5]
- Every lens seat (records, gate weakening, correctness, tests and simplicity, invariants lens, and the reader) runs `/code-review high <n>` as its first step. Its findings are candidates the verifier runs, nothing more. The breaker, the security step, and the verifier do not run it. [CTO 2026-12-15]

**Before a round starts** [CTO 2026-12-15]

- In lead mode, `/keel:review` starts no agent until the pull request is ready for review:
  1. the check named by `review.required_check` is green at the head: it has a run there, and every run of it completed with success;
  2. when the pull request says `Closes #n` and ticket n is listed in `tickets.milestones` or carries the `labels.owner_trial` label, an owner comment whose first line is `Trial <hash>:` confirms a trial of a commit of the pull request. The last such comment counts. A `Part of #n` slice needs no trial.
- Without `review.required_check`, `/keel:review` stops in lead mode and names the key.
- Record-only mode runs neither check: it has no pull request and no CI.
- The round comment names the commit the owner tried and every commit after it, merges of the default branch left out, so the owner sees what the trial did not cover.

**A finding counts only when a run proves it** [Owner 2026-12-15; R2 5/5; R3 5/5]

- The verifier receives every behavior claim from every reviewer, whatever grade the reviewer gave it. [R2 5/5]
- It confirms a claim with a scratch test or command that fails at the head.
- A timing or ordering claim needs a test that forces the order of steps, or a loaded rerun (section 7.5). Example: Bagang's E05 needed the order fetch, then `bank remove`, then `keep`. [R2 5/5]
- For a claim a test cannot show, such as pull request body or hint text, it confirms by quoting the line. [R2 5/5]
- It decides "predates" by running the same reproduction on the base, and by checking whether the pull request touches that code or makes the state newly reachable. [R2 5/5]
- A claim it can neither reproduce nor refute stays open, with the reason it could not be run. The author settles it with a committed test, or it goes to the owner before the merge. It never fades to a lower grade by default. [R2 5/5]
- Every verdict names the command or the quoted line it rests on. [R2 5/5]

**When a refutation stands** [R3 5/5; CTO 2026-12-15 extends the guard to every listed invariant]

- Only in one of two cases:
  1. A run at the head passes, and that run reaches the state the claim names.
  2. A quoted record line permits the behavior, and no invariant listed in `keel.toml` breaks, release-blocking or not.
- "The ticket asks for it" never refutes a claim that breaks an invariant listed in `keel.toml`, release-blocking or not. Such a claim goes to the owner as a product choice before the merge.
- A contest by a quoted record line is upheld only under case 2.
- `release_blocking` decides only which defects get the release-blocking label, and through that label the fail-before-pass gate of section 7.3 and the release block of section 7.4.
- A dismissal with no run and no record is not allowed. Each refutation names its run and the step where it reaches the claimed state.

**Two grades** [R4 4/5; Owner 2026-12-15]

- **Defect.** Wrong behavior in a reachable state, or a second copy of a rule the project lists as single-source. It blocks.
  - If the pull request introduced it, made it reachable, or made it worse, the pull request fixes it, in any round, unless the fix needs an owner product choice. The verifier decides this by running the reproduction on the base and at the head.
  - Any other defect gets a ticket before the merge. Who files that ticket is an open owner call (section 11.1).
  - A defect that breaks a release-blocking invariant gets the release-blocking label.
- **Suggestion.** Naming, structure, or simplicity. It never blocks. The author may decline it in one line.
- **What is not a defect.** The "not reported" list of ADR-0027 d.3 stays. [CTO 2026-12-15]
  - Style that the formatter and the lints check is not reported at all.
  - A failure that needs someone to plant files on the owner's machine, misuse on purpose, missing hardening, and wording that changes no behavior are Suggestions at most.
- The old grades blocker, should-fix, and note are gone, and with them the rule that a predating defect or a new finding in a later round becomes a note. [R4 4/5]
- Performance: a performance claim counts as a defect only when the verifier shows it on a big input, such as the input of the project's benchmark. [Owner 2026-12-15]

**Contest and fixes** [R5 5/5; S4 5/5]

- The author may contest a defect once, only with a test that passes at the head or a quoted record line. The verifier judges it. Prose rebuttals carry no weight. [R5 5/5; CTO 2026-12-15]
- Every fix of a behavior defect commits its reproduction as a failing test before the fix. The verifier runs that test on the commit before the fix, requires a failure (a compile failure does not count), and records the command.
- Exemptions, from the final R5 and S4 wording:
  - A fix of a flaky test is exempt, because a flake cannot fail on demand. It passes the loaded rerun of section 7.5 instead.
  - A fix to text, such as a pull request body or hint wording, or to a duplicated rule, cites the line it changed.
  - A fix to text that states how the code behaves also names the test that pins that behavior. The verifier runs that test at the head, and a pass refutes the claim by that run. With no such test, the fix is not shown. [CTO 2026-12-15]
- The absolute wording of O4 ("no fix of a confirmed defect lands without its failing test committed first") failed 0/5 and is not a Keel rule. Its amended wording is an open owner call (section 11.1). [O4 0/5]

**Rounds** [R6 5/5; Owner 2026-12-15]

- Round 1 covers the whole pull request.
- Round 2 and every later round read the fix commits in full, plus every function and test function those commits add or change, and the helpers those tests call. They do not read whole test files.
- A defect found in any round counts at full grade, whatever caused it.
- Rounds continue until no defect the pull request owns is open.
- If a defect the pull request owns is still open after round 3, the pull request is split or redesigned. It never counts as clean with a follow-up issue. Only product choices go to the owner. Once a round comment records split or redesign, the panel planner refuses any further round on that pull request.
- A round is clean when no defect the pull request owns is open and every other defect has its ticket.
- A clean round counts only for its head. Any later push needs a new round, except a push that only merges the default branch with no conflict; the lead records it with a mechanical comment that names the new head and the clean head, and the `keel/review` check verifies the merge (Merge lock, below). [ADR-0027 d.7; Owner 2026-12-15]

**Security check** [T3 5/5; Owner 2026-12-15]

- `/security-review` runs as a tool step only when the diff touches a risky path listed in `keel.toml`, or when the ticket's Test first section marks the change security-sensitive. When unsure, run it.
- A new module that takes input from outside the program joins the risky list. The `keel.toml` change that adds it lands as its own harness pull request, merged before the code pull request, because a harness path changes alone (section 4.2). [T3 5/5; CTO 2026-12-15]
- The security step is a fresh Opus agent that makes the review `/security-review` makes, of the pull request's diff file and the files at the head. It does not invoke the `/security-review` skill, because that skill reads the diff of the session's own checkout, which is the default branch during a review, so it would review nothing. [CTO 2026-12-15]
- Known limit: `/keel:review` pre-approves only commands that read and can neither write a file nor run code. Its script runs, its writes, and its post go through the session's own permission rules, so a headless run, such as the replay's record-only mode, must pass its own allow list, and the rule that record-only mode writes nothing to GitHub rests on the skill's text and that list. [CTO 2026-12-15]
- Bagang-specific: T3 also asks Bagang to repair the checkout tooling of its security step and to measure the step's yield again (section 8.2 notes).

**Round comment** [T4 5/5; R2 5/5; Owner 2026-12-15]

One comment per round, posted by the lead only after every agent of the round has finished. Reviewers, the breaker, and the verifier never see each other's output during the round, and nothing about the round reaches the pull request before it ends. [Owner 2026-12-15] From the top, the comment holds:

1. the round marker, `<!-- keel-review-round: N head: H -->`, as its first line;
2. the record block: `<!-- keel-review-record`, the round record as one line of JSON with every `>` written as `\u003e`, and `-->`. It is hidden on the page; the `keel/review` check reads it;
3. the verdict, which holds:
   - the full head hash and the classes;
   - each agent that ran, with its exact model ID and the tokens it used;
   - each claim, its grade, the verifier's verdict, and the command or quoted line behind that verdict; a claim the verifier refuted stays listed, marked refuted;
   - each refutation with its run and the step that reaches the claimed state;
   - each contest and its result;
   - each fix commit, with the fail-before-pass command and its result;
   - the commit the owner tried, and every commit after it, when the ticket needs a trial;
   - last, the result line: `**Result: Clean.**`, `**Result: Not clean.**`, `**Result: Split or redesign.**`, or `**Result: Waiting on an owner choice.**`. `Result: Clean` is the approval;
4. each agent's whole report, verbatim in a code fence, in a collapsed `<details>` section whose summary line names its seat, exact model ID, effort, tokens, and the full head hash.

GitHub refuses a comment body over 65,536 characters, so `round_comment.py comment` keeps every comment it writes under 60,000 UTF-8 bytes. Reports that do not fit go, in order, to numbered part comments, posted before the round comment, which links each part. A part never starts with the round marker, so it never counts as a round. The marker, the record, and the verdict always stay in the round comment. [Owner 2026-12-15]

**Merge lock** [Owner 2026-12-15]

- A project requires the commit status `keel/review` on its default branch (section 9). Keel's gate sets it on the current head of a pull request that an owner opened from the repository itself, and reads only comments whose author is listed in `project.owners` of the default branch's `keel.toml`. Among those, the last comment whose first line names the head decides. For a pull request from a fork, or one whose author is not an owner, the gate posts nothing, so another pull request on the same head commit never moves that commit's status. [CTO 2026-12-15]
- `success`: that comment is a round comment that starts with exactly the marker, record block, and verdict its own record renders to, whose record is valid and names the head, with result clean. Or it is a mechanical comment, whose first line is `<!-- keel-review-mechanical head: H from: F -->`, where F itself passes and H merges a commit of the default branch into F, with its files exactly what that automatic merge gives.
- `pending`: no comment names the head. A new push leaves the new head pending, so it cannot merge until a new round, or a mechanical round, names it. Also `pending`: the deciding round's record names, as `base_ref`, a base other than the pull request's current base, or none; the description says which base it was reviewed against. A pull request reviewed against another branch and then retargeted to the default branch needs a new round. [CTO 2026-12-16]
- `failure`: the deciding round is not clean, its record is invalid, the mechanical round does not hold, or the pull request's base is not the default branch. Also `failure`: someone outside `project.owners` has edited any comment by an owner on the pull request, or an edit history is longer than one page. Once a comment is edited, its text no longer shows which head it was for, so any such edit fails the head, and tampering with a later round never brings back an earlier one. To clear it, the owner deletes the edited comment and posts a new round for the head; deleting it alone could bring back an earlier round. [CTO 2026-12-15]
- A comment by anyone else neither approves nor blocks. The status description is fixed text and hashes, never comment text.

**Reader checklist for performance** [Owner 2026-12-15]

- The reviewer that runs `/code-review high` also checks for loops nested over all rows and for reads of a whole table.
- No extra reviewer seat is added for performance or quality. [Owner 2026-12-15]
- So every lens seat carries this checklist. [CTO 2026-12-15]

### 6.2 Models

| Agent | Model | Source |
|---|---|---|
| Verifier | Opus, always | [Owner 2026-12-15; R2 5/5] |
| Reader, breaker | Opus on test-first or risky-path pull requests; Sonnet otherwise | [Owner 2026-12-15 says "money or risky"; R1 5/5 says "test-first"; Spec reads both as test-first or risky path] |
| Security check | Opus | [Owner 2026-12-15] |
| Harness reviewers (gate weakening, correctness on rules pull requests) | Opus | [Owner 2026-12-15] |
| Ticket checker | Sonnet | [Owner 2026-12-15; K2 5/5] |
| Other interim lenses | As `keel.toml` sets; Bagang keeps its current table (correctness Opus on test-first or harness, else Sonnet; tests and simplicity Sonnet; records Sonnet; invariants lens Opus) | [pr-review SKILL.md step 7] |

Every agent is started with an explicit model. None inherits one. [CLAUDE.md, Models]

### 6.3 Interim panel (in force now)

The candidate panel of 6.4 is not adopted. Until the replay of 6.4 passes, this panel applies. [R1 5/5; T4 5/5; the docs row is from Owner 2026-12-15, and the report's section 3]

| Class | Panel |
|---|---|
| docs | 1 records reviewer, plus the verifier |
| code | correctness reviewer, tests-and-simplicity reviewer, plus the verifier |
| test-first | correctness, tests and simplicity, invariants lens (Bagang: data and money integrity), the breaker, plus the verifier; the security check only under the risky-path rule |
| rules (harness) | gate-weakening reviewer, correctness reviewer, plus the verifier |

- A pull request in more than one class gets every seat of each class. A pull request that changes a harness path always gets the rules panel. [ADR-0027 d.2]
- The breaker joins test-first pull requests only. [R1 5/5]
- The verifier runs every round, because it gets every claim. [T4 5/5]
- A test-first round costs 5 or 6 agent runs, against 4 or 5 today. Cost rises before it falls. [T4 5/5]
- The breaker receives mutation survivors when the project configures a mutation command; the survivors are advisory. [R1 5/5; S6 5/5]

### 6.4 Candidate panel (not in force)

This design replaces the interim panel for code pull requests only after the replay below shows it passes. [R1 5/5; R7 5/5]

- **Code pull requests: reader plus breaker plus verifier, plus the security check on risky paths.** [R1 5/5; Owner 2026-12-15]
  - Reader and breaker are fresh, blind to each other, and both read the whole pull request. They differ by method, not by angle.
  - The reader runs `/code-review high <n>`, then maps each acceptance criterion to code and to a named test, and applies the performance checklist.
  - The breaker reads the ticket's Must not break list and the tests first, gets the mutation survivors, and writes and runs scratch tests against the project's breaker invariants in `keel.toml`.
  - The invariants lens folds into the breaker.
- **Docs and rules pull requests: unchanged** from the interim panel. [R1 5/5]
- **Adoption test.** [R1 5/5; R7 5/5]
  - Freeze both designs' prompts. Replay each 3 times, once, with tokens recorded.
  - Inputs: the pre-fix heads of every known defect in the project's corpus, plus clean controls. Each run starts in a clean checkout of the entry's base, so the reviewed change's own `CLAUDE.md` and `.claude/` never load into its own review; the head is a separate read-only checkout. The base, rules, and records are pinned to that time. [CTO 2026-12-15]
  - The candidate must catch at least what the interim panel catches, at no more tokens per pull request. For Bagang that includes D10 (found only by the data-and-money lens) and D23 (found only by correctness).
  - Report recall per defect and noise per clean control, with run-to-run spread.
  - A seat that catches nothing the others miss is dropped. A third whole-PR reader is kept only if the replay shows unique catches. [T1 4/5; T4 5/5]
- If adopted, a test-first round costs 3 or 4 agent runs. [T4 5/5]
- The replay needs a custom script; `/eval-builder` does not evaluate a multi-agent panel. [R7 5/5]
- **Replay corpus file.** The project supplies it as JSON; `scripts/replay.py` reads it. [Spec, ticket #11]
  - `defects`: each has `id`, `pr`, `base` and `head` (40 hex each, `head` is the pre-fix head), `ticket_file`, and `locations`, a list of at least one `{file, line_ranges}`. Each location carries its own file and its own optional `line_ranges` (a list of `[start, end]` lines, 1-based, inclusive); a location without `line_ranges` covers the whole file. A defect may also carry `match_regex`.
  - `controls`: each has `id`, `pr`, `base`, `head`, and `ticket_file`.
  - Ids are unique across both lists. Paths in the file, including `ticket_file`, are relative to the directory of the corpus file.
  - Unknown keys, at any level, are allowed and ignored, so a project can keep its own notes in the file.
  - A run catches a defect when a claim graded `defect` with a confirmed verdict sits in one of the defect's locations (same file; line inside that location's ranges, when it has any) and its text matches `match_regex`, when the defect has one.
- **Frozen design file.** `name`, `command` (an argument list), `frozen_files` (the prompt files, relative to the design file), and `frozen_sha256`: the SHA-256 of the files sorted by path, each as its path, a zero byte, its content, and a zero byte. A design whose hash differs never runs. [Spec, ticket #11]

## 7. Tests and benchmarks Keel requires of a project

These rules are generic. Each project sets its values in `keel.toml` and its own records. Bagang's specifics (every_order, its Step enum, `cargo mutants`, its four breaker invariants) live in Bagang's config and ADRs, not here.

### 7.1 When tests come first

- Test first is mandatory for the project's test-first areas (`keel.toml`), for every bug fix, and for any acceptance criterion that states an invariant. [T2 5/5] A flaky-test fix and a text fix follow the exemptions of section 6.1 instead. [R5 5/5; S4 5/5]
- Outside those, Keel enforces test strength, not write order. [T2 5/5]
- A project may let the owner try a milestone change before its full tests are written. That applies only to tickets listed as milestones in `keel.toml`. [T2 5/5; ADR-0021 d.12]
- Every code pull request carries its tests before review starts, and passes the CI test gates at merge. [T2 5/5]

### 7.2 Acceptance mapping

- Each acceptance criterion maps to a named test. The pull request body lists the mapping. [S7 4/5; K1 5/5]
- In test-first areas, acceptance tests are written from the ticket and the records before the code. [S7 4/5]

### 7.3 Fail-before-pass gate

- CI enforces fail-before-pass for a pull request whose ticket carries the bug label or the release-blocking label. [S4 5/5]
  - The reproducing test lands in its own first commit. Any new type or signature it needs is added there as a stub that keeps the old behavior, so the commit compiles.
  - CI runs that test at the test commit and requires a test failure. A compile failure does not count. It then requires a pass at the head.
  - A flaky-test fix is exempt and passes the loaded rerun instead.
- A `fix/` branch also triggers the gate. S4 keyed it on the label only because, when it was voted, branch names could not tell a bug fix apart; section 5 now lets them. The label stays a trigger. [S4 5/5; CTO 2026-12-15]
- Test-first feature work lands its test commit first, with new signatures as stubs that compile and fail; the verifier runs it on that commit. [S4 5/5]

### 7.4 Strength of tests

- **Exhaustive over small domains.** Any property over a finite domain of under about 10 million values is tested on every value, not sampled. Example: every Unicode scalar through a text fold, about 0.1 s. [S1 5/5]
- **One model test for the invariants.** The project names, in `keel.toml` (`tests.invariant_model`), a model-based property test that checks its release-blocking invariants after every step, in both directions (no overcount and no undercount, or the project's equivalent). Every operation that changes state the invariants cover has a step in it. A refusal is never a pass by itself. [S2 4/5, generalized; Bagang's own text stays in its ADR]
- **Required-test registry.** CI fails when a test that a project record requires does not exist. The project lists these tests in `keel.toml`. [S3 5/5]
- **No hidden exemptions.** In an invariant test, any skipped or weakened check goes through a named exemption helper that cites an open release-blocking ticket. CI fails when that ticket is closed or missing. The breaker reports a bypass as a defect. [S3 5/5]
- **Release block.** Any open issue that carries the release-blocking label blocks the release: the release workflow fails while one exists. `keel.toml` names the label (Bagang: `money-loss`). [S3 5/5; R4 4/5; CTO 2026-12-15] Which invariants beyond money and count are release-blocking, and who may remove the label, are open owner calls (section 11.1).
- **Coverage floor.** CI enforces the line coverage floor in `keel.toml`. [S6 5/5; ADR-0026 d.24]

### 7.5 Flaky-test gate

- Each new or changed test that matches the timing patterns in `keel.toml` (wall-clock time, sleeps, timeouts, keep-alives, real sockets) reruns in CI under induced CPU load. The rerun count and the load recipe come from `keel.toml`. [S5 4/5]
- Property tests are not rerun this way; the nightly run serves them better. [S5 4/5]

### 7.6 Mutation testing and nightly runs (optional per project)

- A project may name a mutation command run on the diff of its test-first areas. It is advisory for a calibration period, with survivors handed to the breaker. It becomes a gate only if calibration shows most survivors were real test gaps; then a survivor passes only with an "equivalent" justification. [S6 5/5]
- A project may name a nightly command that runs its property tests at high case counts. A failure opens or appends one ticket, labeled release-blocking when an invariant breaks. The owner adopts that ticket before any agent acts on it. Whether to adopt each such ticket is an open owner call (section 11.1). [S6 5/5]

### 7.7 Benchmarks

- The project supplies timed tests on its busy paths, and the command that runs them, in `keel.toml`. Example: a 10,000-transaction import for Bagang. [Owner 2026-12-15]
- CI fails on a slowdown past a set percent, set in `keel.toml`. [Owner 2026-12-15]
- Risk: a wall-clock percent gate on GitHub-hosted runners is noisy, because runner speed varies from run to run. So: [CTO 2026-12-15]
  - A wall-clock percent gate is advisory until the project shows it stable: repeated runs of an unchanged head stay inside the set percent. Only then is it required.
  - A project may instead use assertions that do not depend on runner speed: a scaling assertion (time at 10 times the input stays under about 10 times the time, not 100 times), or an instruction-count assertion.
- A performance claim in review counts only when the verifier shows it on a big input (section 6.1). [Owner 2026-12-15]

## 8. Project config: `.claude/keel.toml`

### 8.1 What belongs in `keel.toml`

Everything that differs between projects. Keel reads nothing project-specific from anywhere else. [Owner 2026-12-15]

| Key | What it holds |
|---|---|
| `version` | The schema version of this file. |
| `project` | Repository, default branch, owner logins whose issues count as tickets. |
| `records` | Paths of the records the ticket checker and reviewers read. |
| `invariants` | The project's invariant list: id, text, and whether breaking it is release-blocking. |
| `tickets.types` | The 7 ticket types and the commit type each maps to. |
| `tickets.milestones` | Tickets the owner tries before full tests. |
| `labels` | Names for needs-rewrite, needs-decision, release-blocking, bug, owner-trial, and slice-plan. |
| `commits` | Allowed commit types and scopes; sign-off on. |
| `branches.grandfathered` | Branches open at adoption that keep their old names. |
| `pull_requests.size` | Size limit and the globs that count as product lines. |
| `paths` | Harness, tests, docs, test-first, and risky globs; an optional harness check command. |
| `commands` | Fast check, test, test list, coverage, dependency check, mutation, and nightly commands. |
| `tests` | Required-test registry, the invariant model test, assertion names and the test-name regex for the tidy-up check, timing patterns, rerun count, load recipe, coverage floor. |
| `benchmarks` | Benchmark command, gate percent, whether the gate is required yet. |
| `review` | Models per agent and class, lens texts, breaker invariants, round cap, and the required CI check that must be green before a round. |

Paths are glob patterns. `**` matches any depth. A pattern ending in `/` names a folder and everything below it. A file is matched by the first list that names it. [Spec]

The harness check command, `paths.harness_check_command`, runs as `<command> {base} {head}` with both hashes filled in. It prints every changed harness path on stdout, each followed by a NUL, then exits 0 when the change touches harness paths only or none, 1 when it mixes harness and other paths, and 2 when it could not run. The command is project config read from the base commit, so it is trusted. The pull request check uses the exit code. The review panel uses the command's verdict, not path matching. On exit 0 or 1 with any output, it adds the rules panel. On exit 0 with no output, it adds nothing. On exit 2, or exit 1 with no output, it fails closed: it adds the rules panel and records why in its plan. On exit 2 it never reads the output. [CTO 2026-12-15]

The file is TOML, read with Python's standard `tomllib`, because the standard library has no YAML parser and Keel takes no third-party package. [CTO 2026-12-15] TOML has no null, so a value the project has not decided is a key left out of the file. [Spec]

`schema/keel.schema.json` defines every key above, with its type. Only `version` and `project` (with `repo`, `default_branch`, and `owners`) are required; a skill that needs another section reports its absence. A key the schema does not name is an error. `scripts/check_config.py <path>` checks a file against the schema: it exits 0 when the file is valid, and exits 1 and names each bad key and its problem when it is not. [Spec]

Keel's skills and checks read the config through `scripts/keel_config.py` (Python 3.13 or later, standard library only): `load(project_dir)` returns the validated `<project_dir>/.claude/keel.toml` as a dict, or raises `ConfigError` with one `key: problem` line per problem; `matches(path, patterns)` tells whether a POSIX path matches any glob, with `**` matching any depth (`PurePosixPath.full_match`). `check_config.py` is a thin command line over the same code. [CTO 2026-12-15]

### 8.2 Bagang example

Values come from Bagang's records as of 2026-12-15. Lines marked `# confirm` are this draft's mapping of a record's topics to paths, and the first adoption pull request confirms them.

```toml
# .claude/keel.toml for quiet-node/bagang
version = 1

# Read by the ticket checker and reviewers.
records = [
  "CLAUDE.md",
  "docs/decisions/",
  "docs/prd/product-requirements.md",
  "REVIEW.md",                               # R7: to be added; states invariants and escape lessons
]

[project]
repo = "quiet-node/bagang"
default_branch = "main"
owners = ["quiet-node"]                      # CLAUDE.md, Issues: only owner-written issues are tickets

# K1 fixed list. A release_blocking line left out is an owner call (section 11.1).
[[invariants]]
id = "counted-once"
text = "Each purchase is counted once."
release_blocking = true                      # R4: a money or count defect gets money-loss

[[invariants]]
id = "never-below-reported"
text = "A count is never below what the bank reports."
release_blocking = true                      # R4: count

[[invariants]]
id = "journaled"
text = "Every change is recorded in the journal."

[[invariants]]
id = "undo-step-back"
text = "Undo gives the owner a step back."

[[invariants]]
id = "key-scope"
text = "A key acts only within its scope."

[[invariants]]
id = "no-secret-in-logs"
text = "No log line holds a key, a token, or bank text."

[tickets]
milestones = [9, 11, 13, 19, 31, 32]         # ADR-0021 d.12, plus any ticket labeled owner-trial

[tickets.types]
feature = "feat"
bug = "fix"
docs = "docs"
tidy-up = "refactor"
rules = "chore"
test = "test"
perf = "perf"

[labels]
needs_rewrite = "needs-rewrite"              # to be created
needs_decision = "needs-decision"            # to be created
release_blocking = "money-loss"              # to be created; who may remove it is open
bug = "bug"                                  # exists
owner_trial = "owner-trial"                  # exists
slice_plan = "slice-plan"                    # to be created; the lead adds it, the owner removes it to veto

[commits]
types = ["feat", "fix", "docs", "refactor", "chore", "test", "perf"]
scopes = []                                  # none decided
signoff = true

[branches]
grandfathered = []                           # filled by the first adoption pull request

[pull_requests.size]
limit = 500                                  # Owner 2026-12-15
product_paths = ["src/**/*.rs"]
exclude = ["src/**/tests.rs", "src/**/tests/**", "src/storage/testing.rs"]   # confirm

[paths]
harness = [                                  # ADR-0021 d.15
  ".github/**",
  ".claude/**",
  ".cargo/**",
  "CLAUDE.md",
  "CODEOWNERS",
  "deny.toml",
  "rust-toolchain.toml",
  "rust-toolchain",
  "clippy.toml",
  ".clippy.toml",
  "docs/decisions/0020-code-layout-and-rust-tools.md",
  "docs/decisions/0021-gates-and-harness-build-order.md",
  "docs/decisions/0026-test-strategy-and-engineering-standards.md",
  "docs/decisions/0027-pull-request-review.md",
]
# A glob list cannot express the [lints] and [profile.*] split of Cargo.toml,
# case-insensitive names, or symbolic links, so Bagang keeps its own check.
harness_check_command = "python3 .github/scripts/harness_paths.py {base} {head}"
tests = ["src/**/tests.rs", "src/**/tests/**", "tests/**"]
docs = ["**/*.md"]                           # harness wins over docs, so CLAUDE.md is harness

[paths.test_first]                           # ADR-0026 d.13 areas; confirm each glob
money = ["src/money.rs", "src/money/**"]
journal_and_undo = ["src/storage/journal.rs", "src/storage/journal/**", "src/storage/undo.rs", "src/storage/undo/**", "src/storage/owner_undo.rs", "src/storage/owner_undo/**", "src/ops/undo.rs", "src/ops/undo/**", "src/ops/owner_undo.rs", "src/ops/owner_undo/**"]
keys_and_authorization = ["src/key_file.rs", "src/key_file/**", "src/storage/keys.rs", "src/ops/keys.rs", "src/ops/keys/**", "src/server/**"]
upgrades = ["src/storage/upgrade.rs", "src/storage/upgrade/**", "tests/upgrades/**"]
backup_and_restore = ["src/storage/backup.rs", "src/storage/backup/**", "src/storage/restore.rs", "src/storage/restore/**", "src/ops/backup.rs", "src/ops/restore.rs", "src/ops/restore/**"]
import_and_matching = ["src/import.rs", "src/import/**", "src/storage/imports.rs", "src/storage/imports/**", "src/storage/duplicates.rs", "src/storage/duplicates/**", "src/ops/imports.rs", "src/ops/imports/**", "src/ops/duplicates.rs", "src/ops/duplicates/**", "src/sync.rs", "src/sync/**", "src/storage/sync.rs", "src/storage/sync/**"]
secrets = ["src/secret.rs", "src/secret/**", "src/ops/plaid_keys.rs", "src/ops/plaid_keys/**"]

[paths.risky]                                # T3 list; confirm each glob
keys_and_authorization = ["src/key_file.rs", "src/key_file/**", "src/storage/keys.rs", "src/ops/keys.rs", "src/ops/keys/**"]
secrets = ["src/secret.rs", "src/secret/**", "src/ops/plaid_keys.rs", "src/ops/plaid_keys/**"]
sign_in = ["src/sign_in.rs", "src/sign_in/**", "src/storage/sign_in.rs", "src/storage/sign_in/**"]
http_and_mcp_servers = ["src/server.rs", "src/server/**"]
plaid = ["src/plaid.rs", "src/plaid/**"]
bank_text_and_file_parsing = ["src/bank_text.rs", "src/bank_text/**", "src/import.rs", "src/import/**"]
sql_text = ["src/storage.rs", "src/storage/**"]

# .github/workflows/ci.yml as of 2026-12-15. No nightly key: S6 first reads PROPTEST_CASES in code (14 calls hard-code it).
[commands]
fast = [
  "cargo fmt --check",
  "cargo clippy --all-targets --locked -- -D warnings",
]
test = "cargo test --locked"
test_list = "cargo test --locked -- --list"  # tidy-up check: test names at base and head
coverage = "cargo llvm-cov --locked --fail-under-lines 85"
deny = "cargo deny --locked check advisories licenses bans sources"
mutation = "cargo mutants --in-diff {diff_file}"   # S6: advisory; not installed in CI yet

[tests]
required = []                                # S3: one entry per test an ADR-0026 decision requires
invariant_model = "every_order tests in src/storage/imports/tests.rs"   # S2: confirm the exact test names
assertions = ["assert!", "assert_eq!", "assert_ne!", "prop_assert!", "prop_assert_eq!"]   # tidy-up check
test_name_regex = "^\\S+: test$"           # tidy-up check: the lines of test_list that are test names; default every non-blank line; confirm
timing_patterns = ["tokio::time", "std::thread::sleep", "Instant", "reqwest", "TcpListener"]   # S5
reruns = 20                                  # S5
load = "two busy loops (#181)"               # S5 final text; Chen's per-core amendment not adopted
coverage_floor_percent = 85

# No command and no max_slowdown_percent: no benches/ yet; a ticket adds the 10,000-transaction import.
[benchmarks]
required = false                             # true only after the gate is shown stable

[review]
round_cap = 3
required_check = "required"                  # the CI check that must be green before a round
invariants_lens_text = "Can the change lose, duplicate, or miscount a transaction or a cent, and can a crash or a repeat leave a wrong state?"   # ADR-0027 d.2
breaker_invariants = ["counted-once", "never-below-reported", "journaled", "undo-step-back"]   # R1
single_source_rules = ["money", "count", "undo"]   # R4: a second copy of these is a defect

[review.models]
verifier = "opus"
reader = { risky_or_test_first = "opus", otherwise = "sonnet" }
breaker = { risky_or_test_first = "opus", otherwise = "sonnet" }
security = "opus"
gate_weakening = "opus"
correctness = { harness_or_test_first = "opus", otherwise = "sonnet" }
tests_and_simplicity = "sonnet"
records = "sonnet"
invariants_lens = "opus"
ticket_checker = "sonnet"
```

Notes on the Bagang values:

- Flaky gate: the final S5 text sets 20 reruns under #181's recipe of two busy loops. Chen's dissent (one busy loop per runner core, and prove the gate first by making it fail the pre-#181 test at 44fea3f0) was not adopted. [S5 4/5]
- Security step: before relying on its yield, Bagang repairs the checkout tooling of `/security-review` (34 of about 135 rounds that mention security also mention a degraded run) and measures the yield again. [T3 5/5]

Bagang-only items that stay in Bagang's ADRs, not in Keel: the every_order Step list and its compile-time mapping to `journal::Operation` (S2 4/5); the debug overcount assertion after each write (S2 4/5); the paused-clock rule for Tokio tests (S5 4/5); the test-author pilot on the next 3 money or matching tickets (S7 4/5); Linux and macOS for the required check (ADR-0026 d.22).

## 9. Delivery and pinning

The plugin and pinning rules below are CTO rulings. [CTO 2026-12-15]

- Keel ships as a Claude Code plugin from the public repository `quiet-node/keel`.
- A marketplace entry pins Keel by its full commit `sha`. The pin has two levels: the project's `extraKnownMarketplaces` entry pins the Keel commit that holds `marketplace.json` (its `ref`), and that file's plugin entry pins the plugin files by their own full `sha`. [CTO 2026-12-15]
- The project enables Keel in its checked-in `.claude/settings.json`, with `extraKnownMarketplaces` and `enabledPlugins`.
- Each clone runs two commands once, in this order: `claude plugin marketplace add "quiet-node/keel#<keel-sha>" --scope project`, then `claude plugin install keel@<marketplace> --scope project`. `install` alone fails with `Plugin "keel" not found in marketplace "keel"`, because the command does not add a marketplace that only `extraKnownMarketplaces` declares. [CTO 2026-12-15]
- Cloud sessions skip `extraKnownMarketplaces`.
- Upgrading the pin in a project is a rules (harness) pull request in that project, with a `chore` title.

**Spike ticket, first.** That Keel's skills can read `${CLAUDE_PROJECT_DIR}/.claude/keel.toml` is inferred, not documented. The first Keel ticket is a spike that confirms it on a real clone of Bagang. [CTO 2026-12-15] The spike also records how a cloud session gets Keel, given that it skips `extraKnownMarketplaces`. [Spec]

- Fallback if the spike fails: the project vendors a pinned copy of Keel into its own `.claude/`. [CTO 2026-12-15]

**CI delivery: reusable workflows pinned by hash.** [CTO 2026-12-15]

- A plugin installs skills for agent sessions; it cannot install GitHub workflows.
- Keel is public (owner, 2026-12-15), so any project can call its reusable workflows.
- Keel exposes the ticket check and the pull request checks as `workflow_call` workflows that read the caller's `.claude/keel.toml`.
- A project calls them by full commit hash: `uses: quiet-node/keel/.github/workflows/<name>.yml@<40-character hash>`.
- Moving the pin is a rules pull request in the project.
- The scripts are Python 3 with the standard library only. No third-party packages.

**Merge lock: the `keel/review` gate.** [Owner 2026-12-15; CTO 2026-12-15]

- Keel ships `review-gate.yml` as a `workflow_call` workflow. The project calls it, pinned by full hash, from `.github/workflows/keel-review-gate.yml` (copied from `examples/callers/`), on `pull_request_target` (opened, reopened, synchronize, edited) and `issue_comment` (created, edited, deleted). GitHub runs the default branch's copy of the caller for both events, so a pull request cannot change its own gate. A push, a changed base branch, and every comment, edit, or deletion run the gate again.
- The job has only `contents: read`, `pull-requests: read`, and `statuses: write`. It runs one at a time per pull request: a newer run that queues replaces one still waiting, and every run reads the live state, so an older run never overwrites a newer status ([concurrency](https://docs.github.com/en/actions/writing-workflows/workflow-syntax-for-github-actions#concurrency), read 2026-12-15).
- Its first step finds the head. For `pull_request_target` the event carries the pull request, so it reads no network. For `issue_comment` the event carries no head, so one REST read of the pull request is the only network read before the run knows the head. A pull request from a fork ends there, and one whose author is not an owner ends once the default branch's config is read: the gate posts nothing for either. [CTO 2026-12-15]
- Once the run has found an owner's pull request from the repository, the gate fails closed: when a later step fails or the run is cancelled, a last step sets `keel/review` to `pending`, so a failed read never leaves an earlier `success` standing. A run that fails before then posts nothing. [CTO 2026-12-16] That step also reads the gate's own newest status first and posts only a change; it posts `pending` unconditionally only when that read itself fails. The gate's own statuses are those whose creator is `github-actions[bot]`, the account that `GITHUB_TOKEN` posts as; a status any other account set is never read as the gate's. When it decides, it reads the head's newest `keel/review` status of its own first and posts only a status whose state or description differs. A run that changes nothing posts nothing, so comments by anyone cannot use up GitHub's limit of 1000 statuses per commit and context ([commit statuses](https://docs.github.com/en/rest/commits/statuses), read 2026-12-15). [CTO 2026-12-15]
- It checks out Keel and a shallow copy of the default branch. Only for a mechanical round does it fetch the history and the head's commits, as git objects; it never checks out or runs the pull request's code. It reads `keel.toml` from the default branch, not from the pull request's base branch. This is a deliberate exception to the rule of section 4.2 that CI reads its config from the base: a pull request aimed at a branch with its own `keel.toml`, then retargeted to the default branch, must gain nothing, and a status stays on its commit across a retarget. [CTO 2026-12-15]
- It sets a commit status, not a check run. A run started by `issue_comment` belongs to the default branch's last commit, and GitHub advises a commit status, set with `statuses: write`, over a check run made with `GITHUB_TOKEN` ([troubleshooting required status checks](https://docs.github.com/en/pull-requests/collaborating-with-pull-requests/collaborating-on-repositories-with-code-quality-features/troubleshooting-required-status-checks), read 2026-12-15).
- The project's ruleset for the default branch requires the status check `keel/review` with GitHub Actions (app id 15368) as its source. A required check can name the app expected to set it, and then a status from any other person or integration does not count ([available rules for rulesets](https://docs.github.com/en/repositories/configuring-branches-and-merges-in-your-repository/managing-rulesets/available-rules-for-rulesets), read 2026-12-15). That refuses a status set with a personal token, which any agent session signed in as the owner holds. The docs say a required check can be a check or a status; that a status set with `GITHUB_TOKEN` counts as GitHub Actions for this rule is not yet shown end to end, so the project checks it once when it applies the rule: a status set with a personal token leaves the check unmet, and the gate's own status meets it.
- Known limit: the lock stops mistakes and outsiders, not a session that holds the owner's token. Every workflow run in the repository sets statuses as GitHub Actions, including a workflow on a branch that is pushed without a merge ([events that trigger workflows](https://docs.github.com/en/actions/writing-workflows/choosing-when-your-workflow-runs/events-that-trigger-workflows), read 2026-12-15). So an account or agent session with write access, which can push workflow files, can set `keel/review` on its own head. A session that holds the owner's token can also post a made-up clean round as the owner, and the gate accepts it, or change the ruleset. A GitHub App kept for the gate would not stop that session, so the gate uses a commit status. [CTO 2026-12-15]
- Known limit: a dead runner. If the runner dies, or the fail-closed step's own post fails, no step of the run sets `pending`, and an earlier `success` on the head stands until the next run. [CTO 2026-12-15]
- Known limit: a failed read of the pull request. An `issue_comment` event carries no head, so when the run's first read of the pull request fails, or any step fails before the owner check, the run posts nothing, and an earlier `success` on the head stands until the next run. After posting a round, `/keel:review` reads `keel/review` on the head, and when a round that is not clean left `success` standing, the lead reruns the gate. [CTO 2026-12-16]
- Known limit: a status belongs to a commit, so two pull requests by owners with the same head commit share one `keel/review` state.
- Known limit: for a fork's or a non-owner's pull request the gate posts nothing, so nothing on its head opposes a check run from that pull request's own workflow with a job named `keel/review`. Whether such a check run meets the rule pinned to GitHub Actions is not yet shown; a live fork pull request against the applied rule settles it.
- Known limit: a deleted comment no longer counts, so an account with write access that deletes the owner's later not-clean round on a head brings back an earlier clean round on that same head. GitHub records the deletion in the audit log.

## 10. Bootstrap: reviewing Keel's own pull requests

Until `/keel:review` exists and is pinned, Keel's own pull requests are reviewed by hand with fresh agents. [Owner 2026-12-15; ADR-0027 d.12, which set the same rule for Bagang's review skill]

- **Class.** Keel's skills, prompts, and workflows are rules for every adopter. So a Keel pull request that changes them gets the rules panel of 6.3: a gate-weakening reviewer, a correctness reviewer checking the change against its ticket, and the verifier. All three run on Opus. A pull request that changes only this spec or other documents gets 1 records reviewer plus the verifier. [the class choice is Spec; the panels and models are Owner 2026-12-15 and Owner 2026-12-15]
- **Fresh agents.** The lead starts each reviewer and the verifier as a new agent with an explicit model, never a fork. The author never reviews its own change. [ADR-0027 d.1, d.8; CLAUDE.md, Models]
- **No self-loading.** A reviewer never loads the skills it reviews. Agents read the change from a diff file and from `git show <head>:<path>`, in a session started from a checkout of Keel's default branch. [pr-review SKILL.md step 2]
- **Same rules by hand.** The lead applies section 6.1 by hand: the verifier gets every claim, two grades, one contest, failing test first for behavior fixes, R6 round scope, and one round comment with model IDs, tokens, and the command behind each verdict. [Spec, applying section 6.1]
- **Commits.** Keel's own commits and squash titles follow section 5 from its first commit. [Spec, applying Owner 2026-12-15]
- **After bootstrap.** Once `/keel:review` is merged, a Keel pull request is reviewed by the previously pinned Keel version, never by the version in the pull request. [Spec, following the base-branch rule of pr-review SKILL.md step 2]
- **Suggested order.** The spike of section 9; `keel.toml` schema and `/keel:commit`; `/keel:ticket` with the issue forms and issue Action; `/keel:pr-check` with the reusable workflows; `/keel:review`. Then Bagang adopts Keel in two pull requests: a rules pull request that adds `keel.toml`, then one that adds the CI callers. [Spec]

## 11. Open decisions

### 11.1 Owner calls (not decided here)

1. **#184, options A, B, or C.** The product choice for an undo that is refused and leaves a purchase uncounted. [R3 5/5; S2 4/5; report section 1]
2. **Who may remove the money-loss label** (Keel's release-blocking label). Chen proposes only the owner. [R4 4/5 dissent]
3. **Which other invariants are release-blocking.** Any `money-loss` issue blocks the release (section 7.4). Beyond money and count (Bagang: counted-once, never-below-reported), the owner decides whether journaled, undo-step-back, key-scope, and no-secret-in-logs are release-blocking. [R4 4/5; CTO 2026-12-15]
4. **Who files the ticket for a defect that predates a pull request.** R4's text says the lead drafts it and the owner files it. Chen says the lead files it and no agent acts on it until the owner adopts it. [R4 4/5]
5. **Adoption of nightly-run tickets.** Whether the owner adopts each ticket the nightly run opens. [S6 5/5]
6. **Amended wording of O4, O6, and O8.** [O4 0/5; O6 0/5; O8 2/5]
   - O4: scope the rule to a "confirmed behavioral defect"; flaky-test fixes use the loaded rerun; text fixes cite the changed line.
   - O6: say where E06 was missed. The count of escapes seen and parked is disputed: 4 (Ada, Ben, Dana, Eli) or 5 (Chen, who counts E06). E06 was missed by the review of the pull request that introduced it, then named and parked as "predates" in #177 round 3.
   - O8: the test-pin rule for text that states how the code behaves today is in force by CTO ruling of 2026-12-15 (section 6.1). Whether a decision about future behavior names the ticket whose tests will pin it stays open.

### 11.2 Design questions this draft could not settle from the record

1. **Chen's R4 clause** for a pull request that added or changed the lines that produce the wrong result, even when the base shows the same result. Not adopted (R4 passed 4/5 without it).

Settled by CTO ruling on 2026-12-15 and moved into the body: CI delivery (section 9), ticket types for test and perf (3.1, 3.2, 5), slice plan approval (3.4, 4.2), the "not reported" list (6.1), release-blocking label (7.4), tidy-up check (4.2), no-ticket pull requests (4.1), fail-before-pass trigger (7.3), and the size limit (4.2).

## 12. Sources

Files:

- `bagang-research/council-2026-12-14/owner-decisions.md`: owner decisions, 2026-12-15 (4 entries).
- The brief for this draft: further owner decisions of 2026-12-15 not yet written in `owner-decisions.md`, and the owner's chat approval of #1 and #2 on 2026-12-15.
- CTO rulings of 2026-12-15 on this draft's gaps and conflicts, tagged `[CTO 2026-12-15]`.
- `bagang-research/council-2026-12-14/council-full.json`, key `history`, last cycle (cycle 3), `tally`: final wording and votes of all 29 propositions.
- `bagang-research/council-2026-12-14/council-report.md`: summary, escapes E01 to E08, fact-check corrections.
- `bagang-research/council-2026-12-14/council-critique.md`: completeness check of the report.
- Bagang (`startup-03` on `main`, 2026-12-15): `CLAUDE.md`; `docs/decisions/0021-gates-and-harness-build-order.md` (d.12, d.15, d.20, d.21); `docs/decisions/0026-test-strategy-and-engineering-standards.md` (d.13, d.22, d.24, d.25, d.27); `docs/decisions/0027-pull-request-review.md` (d.1 to d.13); `.claude/skills/pr-review/` (`SKILL.md`, `classes.md`, `reviewer-prompt.md`, `skeptic-prompt.md`, `round-comment.md`, `head-update-comment.md`); `.github/workflows/ci.yml`.

Council propositions used, with final votes:

| ID | Vote | Used in |
|---|---|---|
| O3 | 5/5 | 6.1 (no debate) |
| O4 | 0/5 | 6.1, 11.1 (not a rule) |
| O6 | 0/5 | 11.1 |
| O7 | 5/5 | 3.3 |
| O8 | 2/5 | 6.1 (its pin rule for today's behavior, by CTO ruling), 11.1 |
| T1 | 4/5 | 6.1, 6.4 |
| T2 | 5/5 | 7.1 |
| T3 | 5/5 | 6.1 |
| T4 | 5/5 | 6.1, 6.3, 6.4 |
| R1 | 5/5 (candidate by its own text) | 6.2, 6.3, 6.4 |
| R2 | 5/5 | 6.1, 6.2 |
| R3 | 5/5 | 6.1 |
| R4 | 4/5 | 6.1, 7.4 |
| R5 | 5/5 | 6.1 |
| R6 | 5/5 | 6.1 |
| R7 | 5/5 | 6.4 |
| S1 | 5/5 | 7.4 |
| S2 | 4/5 | 7.4, 8.2 |
| S3 | 5/5 | 7.4 |
| S4 | 5/5 | 6.1, 7.3 |
| S5 | 4/5 | 7.5 |
| S6 | 5/5 | 7.4, 7.6 |
| S7 | 4/5 | 4.1, 7.2 |
| K1 | 5/5 | 3.1, 3.3 |
| K2 | 5/5 | 3.4, 3.5 |
| K3 | 5/5 | 4.1, 4.2 (size rule superseded) |

Not used as rules: O1 (3/5) and O2 (5/5) and O5 (4/5) are findings about the old process, not rules for Keel.
