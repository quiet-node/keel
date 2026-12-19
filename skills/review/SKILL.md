---
name: review
description: Run one round of Keel review on a pull request and post the round comment.
allowed-tools: Bash(mktemp -d), Bash(git status --porcelain), Bash(git rev-parse *), Bash(git cat-file -t *), Bash(gh repo view --json nameWithOwner,defaultBranchRef), Bash(gh api user --jq .login), Read, Agent
---

Run one round of Keel review on pull request `<n>`, as `/keel:review <n>`. The lead posts the round comment. Work in these steps, in order.

**Permissions.** The skill pre-approves only commands that read and can neither write a file nor run code. Every other step asks under the session's own permission rules: each script run, each write to `<tmp>`, the worktree, the fetch, and the post.

1. **Read the config and the ticket.** Run `mktemp -d` and note the folder it prints as `<tmp>`. It is outside the repository. Every config value below comes from `<tmp>/keel.toml`, the config as it stands on the default branch, never the copy the pull request may change.
   - Run `gh repo view --json nameWithOwner,defaultBranchRef`; `<repo>` is `nameWithOwner` and `<default>` is `defaultBranchRef.name`. Run `git fetch origin <default>`. The session runs from a clean checkout of the default branch: `git rev-parse --abbrev-ref HEAD` must print `<default>`, `git rev-parse HEAD` must equal `git rev-parse origin/<default>`, and `git status --porcelain` must print nothing. If any check fails, tell the owner and stop. Then `git show origin/<default>:.claude/keel.toml > <tmp>/keel.toml`.
   - Then: `gh api user --jq .login` must print a login in `project.owners`, because only an owner's round comment counts; otherwise tell the owner and stop. Run `gh pr view <n> --repo <repo> --json headRefOid,baseRefName,author --jq '[.headRefOid, .baseRefName, .author.login] | @tsv'` for `<head>`, `<baseRefName>`, and `<author>`. Take the ticket number alone, without reading the body: `gh pr view <n> --repo <repo> --json body --jq '.body | capture("(?:Closes|Part of) #(?<t>[0-9]+)") | .t'` prints `<t>`. If it prints nothing, tell the owner the pull request names no ticket, and stop. Run `git fetch origin <baseRefName> "pull/<n>/head"`. `git cat-file -t <head>` must print `commit`. `<base>` is `git rev-parse origin/<baseRefName>`. Never use the pull request's `baseRefOid`: it can lag behind the base branch.
   - Take `<base>` and `<head>` as full 40-character lowercase hashes: `git rev-parse <base>` and `git rev-parse <head>`.

2. **Write the inputs.** Write these to `<tmp>`. The lead never reads the diff, the pull request body, or a comment beyond what a step names: only the agents read the change.
   - the diff: `git diff --output=<tmp>/diff.patch <base>...<head>`.
   - the changed paths, NUL-separated, so no path name is quoted or split: `git -c core.quotePath=false diff -z --no-renames --name-only --output=<tmp>/paths.txt <base>...<head>`.
   - the ticket body: `gh issue view <t> --repo <repo> --json body --jq .body > <tmp>/ticket.md`. Call this file `<ticket file>`.
   - the prior comments: `gh pr view <n> --repo <repo> --json comments > <tmp>/comments.json`.
   Decide the security input from the ticket's Test first section: `yes` when it marks the change security-sensitive, `no` when it plainly says the change is not, and `unknown` otherwise. When unsure, `unknown`.

3. **Plan the round.** Run this.

   ```
   python3 "${CLAUDE_PLUGIN_ROOT}/skills/review/review_panel.py" --config <tmp>/keel.toml --paths-file <tmp>/paths.txt --ticket-file <ticket file> --security <yes|no|unknown> --comments-file <tmp>/comments.json
   ```

   Exit 0 prints the plan as JSON: `round`, `scope`, `since` from round 2 on, `classes`, `seats`, and `security_review` when planned. Exit 2: show the message to the owner and stop.

   After exit 0, make the checkout at the head, `<dir>`: `git worktree add --detach <tmp>/head <head>`. The agents run commands there; the session never moves into it. From round 2 on, list the commits since the last round with `git rev-list --reverse --no-merges --first-parent <since>..<head>`: the verifier reads them to find the fixes. A test-only commit, a merge, or a default-branch commit fixes no claim and gets no `fixes` entry.

4. **Start the reviewers.** For every seat of the plan except `verifier`, start one fresh agent: Agent tool, `subagent_type: general-purpose`, and `model` set explicitly to that seat's `model` in the plan, never a fork and never an inherited model: an agent started without `model` can inherit the lead's. Start them all in one message so they run in parallel, and wait for every result. Each prompt is the file at the seat's `prompt` path under `${CLAUDE_PLUGIN_ROOT}`, with every `{field}` filled:
   - `{n}`: the pull request number.
   - `{repo}`: `<repo>`.
   - `{seat}`: the seat name.
   - `{dir}`: `<dir>`.
   - `{head}`: the full head hash.
   - `{base}`: the full base hash.
   - `{diff_file}`: `<tmp>/diff.patch`.
   - `{ticket}`: `#<t>`.
   - `{scope}`: the plan's `scope`.
   - `{since}`: the plan's `since`. In round 1: `none: round 1`.
   - `{records}`: the config's `records` list.
   - `{single_source_rules}`: `review.single_source_rules`.
   - `{invariants}`: the config's `invariants` list, each with its id, its text, and whether it is release-blocking.
   - `{claims}`: the verifier's field, filled in step 7.

   Add one last line to every prompt: `End your answer with one line: Model ID: <your exact model ID>.`

   Never pass one reviewer's output to another. Each reviewer numbers its claims from 1; keep each claim with its seat.

   Every planned seat must answer. An agent that errors, answers `Empty diff:`, or answers with neither `No claims.` nor claim blocks has not reviewed: start it again once, fresh, with the same model. If it fails again, stop the round and tell the owner which seat failed. Never count a failed seat as a seat with no claims.

5. **Never load what is under review.** Never let a reviewer or the verifier load a skill, agent, or prompt under review. The session runs from a checkout of the default branch, never from `<dir>`, so the change under review never sets the rules of its own review. Every agent reads the change from the diff file and from `git show <head>:<path>`, and uses `<dir>` only to run commands.

6. **Run the security step.** When the plan holds `security_review`, start one more fresh agent: Agent tool, `subagent_type: general-purpose`, `model: opus`, never a fork. Its prompt is `${CLAUDE_PLUGIN_ROOT}/skills/review/security.md` with its fields filled as in step 4 and `{seat}` set to `security`: the review that `/security-review` makes, of exactly the change in the diff file, under the shared reviewer rules. It never invokes the `/security-review` skill itself: that skill reads the diff of the session's own checkout, which is the default branch, so it would review nothing. The security agent must answer like every planned seat: on an error or any other answer, start it again once with `model: opus`; if it fails again, stop the round and tell the owner. Each finding becomes a claim for the verifier, with seat `security`.

7. **Start the verifier.** Start one more fresh agent: Agent tool, `subagent_type: general-purpose`, with `model: opus` and the prompt `${CLAUDE_PLUGIN_ROOT}/skills/review/verifier.md`, never a fork, its fields filled as in step 4. Its Model ID line comes after the JSON answer. `{claims}` holds:
   - every claim of every reviewer and of the security step, whatever grade, copied whole and numbered R<round>-C1, R<round>-C2, and so on across all reviewers, such as `R2-C1` in round 2, each with its seat. Ids are unique across the pull request, so a contest, a decision, or a ticket names one claim in any round;
   - from round 2 on, every claim the last round left unsettled, with its old id: an owned defect still confirmed, a claim graded open, a claim waiting on an owner choice, a confirmed defect that predates the pull request with no ticket, and a claim whose fix has result `fail`, carried with that failed fix commit. Take them only from the round comment that `review_panel.py` counted: the last comment by a listed owner whose first line is the round marker with head `since`;
   - with each carried claim, the owner's decision or its ticket number when one was given: a comment by a listed owner whose first line is `Decision <id>:` or `Ticket <id>: #<number>`;
   - from round 2 on, the commits listed in step 3;
   - every contest: a comment by `<author>` whose first line is `Contest <id>:`, with a test command or a quoted record line. Only the first contest of each claim id counts, and none for a claim that an earlier round comment already lists under Contests.

8. **Build the record.** Check the verifier's answer: its `claims` must hold every id you sent in `{claims}`, once each, and from round 2 on every carried claim with `owned_by_pr` true that it refutes at the head must have a `fixes` entry naming that claim: the fix that cured it, or for a claim carried with a failed fix, that fix again or a newer one. If the answer is `Empty diff:`, is not JSON, or misses an id or a fix entry, start a fresh verifier with the same model, the same fields, and only what is missing, and add its answer to the first. If something is still missing, stop the round and tell the owner.

   Write a draft to `<tmp>/draft.json`: the verifier's four lists (`claims`, `refutations`, `contests`, `fixes`) as it returned them, without its Model ID line, plus `round` from the plan, `round_cap` (`review.round_cap` from `<tmp>/keel.toml`, or 3 when absent), `head` as the full lowercase `<head>`, `classes` from the plan, and `agents`. `agents` has one entry for every agent started this round: each planned seat, the security agent whenever the plan holds `security_review`, every verifier, and every agent started again after a failure. Each entry holds its `seat`, its `model_id` from its Model ID line, and its `tokens`, the total tokens the Agent result reports for it. An agent that failed before a Model ID line has `model_id` `requested: <model>`, the model you started it with, and `tokens` as reported, or 0 when none is. Then check the draft with round_comment.py finish:

   ```
   python3 "${CLAUDE_PLUGIN_ROOT}/skills/review/round_comment.py" finish <tmp>/draft.json --out <record>
   ```

   `<record>` is `<tmp>/record.json`. Exit 0 writes the record with its `result`. Exit 1 names the field. The lead fixes only the fields the lead wrote: `round`, `round_cap`, `head`, `classes`, and `agents`. When the field is in the verifier's lists, start a fresh verifier with the same claims and the error, check its answer as in the first paragraph of this step, then use it whole. Never edit a verdict, a refutation, a contest, or a fix, and never drop a field or a claim to make it pass.

9. **Post the comment.** Render the record with round_comment.py render:

   ```
   python3 "${CLAUDE_PLUGIN_ROOT}/skills/review/round_comment.py" render <tmp>/record.json > <tmp>/round.md
   ```

   Check that the head has not moved: `gh pr view <n> --repo <repo> --json headRefOid --jq .headRefOid` still prints `<head>`. If it moved, post nothing, run `git worktree remove --force <dir>`, and start the round again. Post with `gh pr comment <n> --repo <repo> --body-file <tmp>/round.md`; never pass the comment as inline text, and never use `--edit-last` or `--delete-last`. Then run `git worktree remove --force <dir>`.

10. **Say what the result means.** Read `result` from the record and tell the owner the next step:
    - `clean`: no owned defect is open and every other defect has its ticket. It counts for `<head>` only: any later push needs a new round, except a push that only merges the default branch with no conflict.
    - `not_clean`: the author fixes each owned defect, with its reproduction committed as a failing test before the fix. Each open claim is settled by a committed test or by the owner, and each predating defect gets a ticket, recorded by an owner comment whose first line is `Ticket <id>: #<number>`. The author may contest one defect once, with a comment whose first line is `Contest <id>:` followed by a test command that passes at the head or a quoted record line. The next round reads the fix commits.
    - `split_or_redesign`: an owned defect is still open at or after the round cap. Run no further round on this pull request: it is split or redesigned.
    - `waiting_on_owner`: put each `owner_choice` question to the owner and wait for the decision. The owner answers with a comment whose first line is `Decision <id>:`, and the next round carries it to the verifier.
