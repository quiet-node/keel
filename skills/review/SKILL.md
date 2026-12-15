---
name: review
description: Run one round of Keel review on a pull request and post the round comment with every agent's report, or in record-only mode write the round record to a file and post nothing.
allowed-tools: Bash(printenv KEEL_REPLAY_OUT), Bash(mktemp -d), Bash(git status --porcelain), Bash(git rev-parse *), Bash(git cat-file -t *), Bash(gh repo view --json nameWithOwner,defaultBranchRef), Bash(gh api user --jq .login), Read, Agent
---

Run one round of Keel review. Decide the mode first, then work in these steps, in order.

**Permissions.** The skill pre-approves only commands that read and can neither write a file nor run code. Every other step asks under the session's own permission rules: each script run, each write to `<tmp>`, the worktree, the fetch, and the post. A replay or other headless run passes its own allow list.

**Mode.** Run `printenv KEEL_REPLAY_OUT`.

- Lead mode: it prints nothing. The skill was invoked as `/keel:review <n>`, where `<n>` is the pull request number. The lead posts the round comment.
- Record-only mode: it prints a path. The base is `KEEL_REPLAY_BASE`, the head is `KEEL_REPLAY_HEAD`, and the ticket is the file at `KEEL_REPLAY_TICKET`. The session runs in a clean checkout of the base, the trusted rules, never of the head: `git rev-parse HEAD` must equal `KEEL_REPLAY_BASE` and `git status --porcelain` must print nothing; otherwise stop and write no record. It is round 1, with scope `whole_pr`, no prior comments, and no contests.
- **The record-only rule: the skill writes the validated record to `KEEL_REPLAY_OUT`, posts nothing, and calls no GitHub write command.** That means no `gh pr comment`, no `gh issue create`, no `gh api` with a write method, and no `git push`.

1. **Read the config and the ticket.** Run `mktemp -d` and note the folder it prints as `<tmp>`. It is outside the repository. Every config value below comes from `<tmp>/keel.toml`, the config as it stands on the default branch, never the copy the pull request may change.
   - Lead mode: run `gh repo view --json nameWithOwner,defaultBranchRef`; `<repo>` is `nameWithOwner` and `<default>` is `defaultBranchRef.name`. Run `git fetch origin <default>`. The session runs from a clean checkout of the default branch: `git rev-parse --abbrev-ref HEAD` must print `<default>`, `git rev-parse HEAD` must equal `git rev-parse origin/<default>`, and `git status --porcelain` must print nothing. If any check fails, tell the owner and stop. Then `git show origin/<default>:.claude/keel.toml > <tmp>/keel.toml`.
   - Lead mode, then: `gh api user --jq .login` must print a login in `project.owners`, because only an owner's round comment counts; otherwise tell the owner and stop. Run `gh pr view <n> --repo <repo> --json headRefOid,baseRefName,author --jq '[.headRefOid, .baseRefName, .author.login] | @tsv'` for `<head>`, `<baseRefName>`, and `<author>`. Take the ticket number alone, without reading the body: `gh pr view <n> --repo <repo> --json body --jq '.body | (capture("(?:Closes|Part of) #(?<t>[0-9]+)") | .t) as $t | if test("\\b(close[sd]?|fix(e[sd])?|resolve[sd]?) #" + $t + "\\b"; "i") then "Closes " + $t else "Part of " + $t end'` prints `<link> <t>`, where `<link>` is `Closes` or `Part of`. A body that says `Part of #<t>` and also closes #<t> with any GitHub closing keyword, such as `Resolves #<t>`, prints `Closes`, because the merge closes the ticket. If it prints nothing, tell the owner the pull request names no ticket, and stop. Run `git fetch origin <baseRefName> "pull/<n>/head"`. `git cat-file -t <head>` must print `commit`. `<base>` is `git rev-parse origin/<baseRefName>`. Never use the pull request's `baseRefOid`: it can lag behind the base branch.
   - Record-only mode: `<base>` is `KEEL_REPLAY_BASE` and `<head>` is `KEEL_REPLAY_HEAD`. The config is the file at `KEEL_REPLAY_CONFIG` when that variable is set (a replay design selects its panel this way): copy it to `<tmp>/keel.toml`. Otherwise run `git show <base>:.claude/keel.toml > <tmp>/keel.toml`. `<repo>` is `project.repo` from the config.
   - Take `<base>` and `<head>` as full 40-character lowercase hashes: `git rev-parse <base>` and `git rev-parse <head>`.

2. **Write the inputs.** Write these to `<tmp>`. The lead never reads the diff, the pull request body, or a comment beyond what a step names: only the agents read the change.
   - the diff: `git diff --output=<tmp>/diff.patch <base>...<head>`.
   - the changed paths, NUL-separated, so no path name is quoted or split: `git -c core.quotePath=false diff -z --no-renames --name-only --output=<tmp>/paths.txt <base>...<head>`.
   - when the config sets `paths.harness_check_command`, the harness paths it prints: run it in the session's checkout, never in the head's, with `{base}` and `{head}` replaced by the hashes, write its stdout to `<tmp>/harness.txt`, and note its exit code: 0, 1, and 2 are its answers, so pass each to the panel. The panel takes the check's verdict, not path matching: any output on exit 0 or 1 adds the rules panel, and exit 2, or exit 1 with no output, adds it with the reason (SPEC section 8.1). If it exits with any other code, stop and tell the owner.
   - the ticket body: in lead mode `gh issue view <t> --repo <repo> --json body --jq .body > <tmp>/ticket.md`. In record-only mode, use the file at `KEEL_REPLAY_TICKET` as it is. Call the ticket file `<ticket file>`.
   - in lead mode only, the prior comments: `gh pr view <n> --repo <repo> --json comments > <tmp>/comments.json`.
   - in lead mode only, for the readiness check: the check runs of the head, with `<check>` the config's `review.required_check`, `gh api -X GET repos/<repo>/commits/<head>/check-runs -f check_name=<check> -f filter=latest > <tmp>/check-runs.json`; the ticket's labels, `gh issue view <t> --repo <repo> --json labels > <tmp>/labels.json`; and the pull request's commits, `git rev-list --topo-order --parents <base>..<head> > <tmp>/commits.txt`.

   **Check that the pull request is ready, in lead mode only.** Run this before any agent starts:

   ```
   python3 "${CLAUDE_PLUGIN_ROOT}/scripts/review_ready.py" --config <tmp>/keel.toml --check-runs-file <tmp>/check-runs.json --ticket <t> --link "<link>" --labels-file <tmp>/labels.json --comments-file <tmp>/comments.json --commits-file <tmp>/commits.txt
   ```

   Exit 0 prints the trial as JSON. When it prints a `trial` that is not null, copy it into the draft as `trial`. Exit 1 or 2: show its message to the owner and stop. No agent starts. The round waits until the required check is green at the head and, for a pull request that closes a milestone ticket, an owner comment whose first line is `Trial <hash>:` confirms a trial of one of its commits. Record-only mode skips this check: it has no pull request and no CI.

   Decide the security input from the ticket's Test first section: `yes` when it marks the change security-sensitive, `no` when it plainly says the change is not, and `unknown` otherwise. When unsure, `unknown`.

3. **Plan the round.** Run this. In record-only mode, leave out `--comments-file` and its path. When the config sets no `paths.harness_check_command`, leave out `--harness-paths-file`, `--harness-exit`, and their values.

   ```
   python3 "${CLAUDE_PLUGIN_ROOT}/scripts/review_panel.py" --config <tmp>/keel.toml --paths-file <tmp>/paths.txt --ticket-file <ticket file> --security <yes|no|unknown> --comments-file <tmp>/comments.json --harness-paths-file <tmp>/harness.txt --harness-exit <harness exit code>
   ```

   Exit 0 prints the plan as JSON: `round`, `scope`, `since` from round 2 on, `classes`, `panel`, `seats`, and `security_review` when planned. Exit 2: show the message to the owner and stop.

   After exit 0, make the checkout at the head, `<dir>`, in both modes: `git worktree add --detach <tmp>/head <head>`. The agents run commands there; the session never moves into it. From round 2 on, list the commits since the last round with `git rev-list --reverse --no-merges --first-parent <since>..<head>`: the verifier reads them to find the fixes. A test-only commit, a merge, or a default-branch commit fixes no claim and gets no `fixes` entry.

4. **Start the reviewers.** For every seat of the plan except `verifier`, start one fresh agent: Agent tool, `subagent_type: general-purpose`, and `model` set explicitly to that seat's `model` in the plan, never a fork and never an inherited model: an agent started without `model` can inherit the lead's. Start them all in one message so they run in parallel, and wait for every result. Each prompt is the file at the seat's `prompt` path under `${CLAUDE_PLUGIN_ROOT}`, with every `{field}` filled:
   - `{n}`: the pull request number. In record-only mode: `none`.
   - `{repo}`: `<repo>`.
   - `{seat}`: the seat name.
   - `{dir}`: `<dir>`.
   - `{head}`: the full head hash.
   - `{base}`: the full base hash.
   - `{diff_file}`: `<tmp>/diff.patch`.
   - `{ticket}`: `#<t>` in lead mode; the path of `<ticket file>` in record-only mode.
   - `{scope}`: the plan's `scope`.
   - `{since}`: the plan's `since`. In round 1: `none: round 1`.
   - `{lens_text}`: the seat's `lens_text` in the plan.
   - `{records}`: the config's `records` list.
   - `{single_source_rules}`: `review.single_source_rules`.
   - `{invariants}`: the config's `invariants` list, each with its id, its text, and whether it is release-blocking.
   - `{breaker_invariants}`: each id in `review.breaker_invariants`, with its text and whether it is release-blocking, from the config's `invariants` list.
   - `{mutation_survivors}`: when the seat's `inputs` list it, run `commands.mutation` in `<dir>` with `{diff_file}` replaced by the diff file path, and pass its output as advisory input. If the command is denied or fails, pass `none:` and the reason. Otherwise `none`.
   - `{claims}`: the verifier's field, filled in step 7.

   In record-only mode, add this line to every prompt, the verifier's included: `This round has no pull request: {n} is none. Skip every gh command in this prompt, read the ticket from the file {ticket}, and treat the pull request body as empty.` Add one last line to every prompt: `End your answer with one line: Model ID: <your exact model ID>.`

   Never pass one reviewer's output to another. Each reviewer numbers its claims from 1; keep each claim with its seat.

   Every planned seat must answer. An agent that errors, answers `Empty diff:`, or answers with neither `No claims.` nor claim blocks has not reviewed: start it again once, fresh, with the same model. If it fails again, stop the round and tell the owner which seat failed. Never count a failed seat as a seat with no claims.

5. **Never load what is under review.** Never let a reviewer or the verifier load a skill, agent, or prompt under review. The session runs from a checkout of the default branch in lead mode and of the base in record-only mode, never from `<dir>`, so the change under review never sets the rules of its own review. Every agent reads the change from the diff file and from `git show <head>:<path>`, and uses `<dir>` only to run commands.

6. **Run the security step.** When the plan holds `security_review`, start one more fresh agent: Agent tool, `subagent_type: general-purpose`, `model: opus`, never a fork. Its prompt is `${CLAUDE_PLUGIN_ROOT}/prompts/security.md` with its fields filled as in step 4 and `{seat}` set to `security`: the review that `/security-review` makes, of exactly the change in the diff file, under the shared reviewer rules. It never invokes the `/security-review` skill itself: that skill reads the diff of the session's own checkout, which in lead mode is the default branch, so it would review nothing. The security agent must answer like every planned seat: on an error or any other answer, start it again once with `model: opus`; if it fails again, stop the round and tell the owner. Each finding becomes a claim for the verifier, with seat `security`.

7. **Start the verifier.** Start one more fresh agent: Agent tool, `subagent_type: general-purpose`, with `model: opus` and the prompt `${CLAUDE_PLUGIN_ROOT}/prompts/verifier.md`, never a fork, its fields filled as in step 4. Its Model ID line comes after the JSON answer. `{claims}` holds:
   - every claim of every reviewer and of the security step, whatever grade, copied whole and numbered R<round>-C1, R<round>-C2, and so on across all reviewers, such as `R2-C1` in round 2, each with its seat. Ids are unique across the pull request, so a contest, a decision, or a ticket names one claim in any round;
   - from round 2 on, every claim the last round left unsettled, with its old id: an owned defect still confirmed, a claim graded open, a claim waiting on an owner choice, a confirmed defect that predates the pull request with no ticket, and a claim whose fix has result `fail`, carried with that failed fix commit. Take them only from the round comment that `review_panel.py` counted: the last comment by a listed owner whose first line is the round marker with head `since`;
   - with each carried claim, the owner's decision or its ticket number when one was given: a comment by a listed owner whose first line is `Decision <id>:` or `Ticket <id>: #<number>`;
   - from round 2 on, the commits listed in step 3;
   - in lead mode, every contest: a comment by `<author>` whose first line is `Contest <id>:`, with a test command or a quoted record line. Only the first contest of each claim id counts, and none for a claim that an earlier round comment already lists under Contests.

8. **Build the record.** Check the verifier's answer: its `claims` must hold every id you sent in `{claims}`, once each, and from round 2 on every carried claim with `owned_by_pr` true that it refutes at the head must have a `fixes` entry naming that claim: the fix that cured it, or for a claim carried with a failed fix, that fix again or a newer one. If the answer is `Empty diff:`, is not JSON, or misses an id or a fix entry, start a fresh verifier with the same model, the same fields, and only what is missing, and add its answer to the first. If something is still missing, stop the round and tell the owner.

   Write a draft to `<tmp>/draft.json`: the verifier's four lists (`claims`, `refutations`, `contests`, `fixes`) as it returned them, without its Model ID line, plus `round` from the plan, `round_cap` (`review.round_cap` from `<tmp>/keel.toml`, or 3 when absent), `head` as the full lowercase `<head>`, `base_ref` as `<baseRefName>` in lead mode, `classes` and `panel` from the plan, `trial` when step 2 printed one that is not null, `agents`, and in record-only mode `not_run`: one entry `{"seat": "<seat>", "step": "code-review", "reason": "record-only"}` for each planned seat whose prompt has the code-review step: every seat but the breaker and the verifier. `agents` has one entry for every agent started this round: each planned seat, the security agent whenever the plan holds `security_review`, every verifier, and every agent started again after a failure. Each entry holds its `seat`, its `model_id` from its Model ID line, its `effort`, the effort set in its Agent call, or `default` when the call set none, and its `tokens`, the total tokens the Agent result reports for it. Save each agent's whole answer, as returned, to `<tmp>/reports/<i>.md`, where `<i>` is its place in `agents`, counted from 1. An agent that returned nothing gets a report file holding the line `No report: the agent returned nothing.` An agent that failed before a Model ID line has `model_id` `requested: <model>`, the model you started it with, and `tokens` as reported, or 0 when none is. Then check the draft with round_comment.py finish:

   ```
   python3 "${CLAUDE_PLUGIN_ROOT}/scripts/round_comment.py" finish <tmp>/draft.json --out <record>
   ```

   `<record>` is the path `KEEL_REPLAY_OUT` holds in record-only mode, and `<tmp>/record.json` in lead mode. Exit 0 writes the record with its `result`. Exit 1 names the field. The lead fixes only the fields the lead wrote: `round`, `round_cap`, `head`, `classes`, `panel`, `trial`, `agents`, and `not_run`. When the field is in the verifier's lists, start a fresh verifier with the same claims and the error, check its answer as in the first paragraph of this step, then use it whole. Never edit a verdict, a refutation, a contest, or a fix, and never drop a field or a claim to make it pass.

9. **Post the comment, in lead mode only.** Post nothing to the pull request until every agent of the round has finished. Write the round comment with round_comment.py comment, with one `--report` for each entry of `agents`, in order:

   ```
   python3 "${CLAUDE_PLUGIN_ROOT}/scripts/round_comment.py" comment <tmp>/record.json --report <tmp>/reports/1.md --report <tmp>/reports/2.md --out-dir <tmp>/comment
   ```

   It prints the files it wrote. The round comment holds the round marker, the record block the `keel/review` check reads, the verdict, and each agent's report in a collapsed section; reports that do not fit go to numbered part files. Check that the head has not moved: `gh pr view <n> --repo <repo> --json headRefOid --jq .headRefOid` still prints `<head>`. If it moved, post nothing, run `git worktree remove --force <dir>`, and start the round again. When it printed only `<tmp>/comment/main.md`, post that. When it printed part files, post each part file first, in the order printed, with `gh pr comment <n> --repo <repo> --body-file <part>`, and note the comment URL each post prints; then run the same command again with one `--part-url <url>` for each part, in the same order, which writes `<tmp>/comment/main.md`. Post `<tmp>/comment/main.md` last, with `gh pr comment <n> --repo <repo> --body-file <tmp>/comment/main.md`. Then check the gate: wait until `gh run list --repo <repo> --workflow keel-review-gate.yml --status in_progress` prints nothing, and run `gh api "repos/<repo>/commits/<head>/statuses?per_page=100" --jq '[.[] | select(.context == "keel/review")][0].state'`. If the round is not clean and it prints `success`, the gate's run for the round comment failed before it knew the head: take the id that `gh run list --repo <repo> --workflow keel-review-gate.yml --status failure --limit 1 --json databaseId --jq '.[0].databaseId'` prints, run `gh run rerun <id>`, and check again; if it still prints `success`, tell the owner. Never pass a comment as inline text, and never use `--edit-last` or `--delete-last`. Then run `git worktree remove --force <dir>`. In record-only mode, finish has written the record to `KEEL_REPLAY_OUT`: run `git worktree remove --force <dir>` and stop there.

10. **Say what the result means.** Read `result` from the record and tell the owner the next step:
    - `clean`: no owned defect is open and every other defect has its ticket. The `keel/review` check turns green for `<head>` only: any later push needs a new round, except a push that only merges the default branch with no conflict, which step 11 records.
    - `not_clean`: the author fixes each owned defect, with its reproduction committed as a failing test before the fix. Each open claim is settled by a committed test or by the owner, and each predating defect gets a ticket, recorded by an owner comment whose first line is `Ticket <id>: #<number>`. The author may contest one defect once, with a comment whose first line is `Contest <id>:` followed by a test command that passes at the head or a quoted record line. The next round reads the fix commits.
    - `split_or_redesign`: an owned defect is still open at or after the round cap. Run no further round on this pull request: it is split or redesigned.
    - `waiting_on_owner`: put each `owner_choice` question to the owner and wait for the decision. The owner answers with a comment whose first line is `Decision <id>:`, and the next round carries it to the verifier.

11. **Record a merge-only push, in lead mode only.** When a push after a clean round only merges the default branch into a head that has a clean round, with no conflict, record it instead of running a new round. Print the comment and write it to `<tmp>/mechanical.md`:

    ```
    python3 "${CLAUDE_PLUGIN_ROOT}/scripts/round_comment.py" mechanical --head <new head> --from <clean head>
    ```

    Post it with `gh pr comment <n> --repo <repo> --body-file <tmp>/mechanical.md`. The `keel/review` check verifies the merge itself: it turns green only when the new head merges a commit of the default branch into `<clean head>` and adds nothing an automatic merge would not, so a push that resolved a conflict or changed a file needs a new round.
