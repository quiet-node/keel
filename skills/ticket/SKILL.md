---
name: ticket
description: Draft a short ticket in Keel's layout, check it with the script and a fresh Sonnet checker, and file it with its type and size labels only when the owner asks.
allowed-tools: Bash(python3 *check_layout.py* *), Bash(gh label create "type: feat"), Bash(gh label create "type: fix"), Bash(gh label create "type: docs"), Bash(gh label create "type: refactor"), Bash(gh label create "type: test"), Bash(gh label create "type: perf"), Bash(gh label create "type: chore"), Bash(gh label create "size: S"), Bash(gh label create "size: M"), Bash(gh label create "size: L"), Bash(gh issue create *), Read, Write, Agent
---

Write one ticket. Work in these steps, in order.

1. **Draft the body.** Read `${CLAUDE_PLUGIN_ROOT}/shared/ticket_sections.py`: `WORDING` holds the wording rules, `LAYOUTS["ticket"]` the sections in order with when each is written, and `WORD_LIMIT` and `DETAILS_LIMIT` the word limits. Write a Markdown body with one `##` heading per section used. Put what only agents need in a folded block at the end, with a blank line after the summary line:

   ```
   <details>
   <summary>Details</summary>

   text

   </details>
   ```

   Answers that the project's own rules require go in that block under a `### Required answers` heading, which the word limit does not count. Pick TYPE, one of `TYPES` in `${CLAUDE_PLUGIN_ROOT}/shared/check_commit_title.py`, and SIZE: `S` for one small change in one place, `M` for a change across several files, `L` for work with several parts. Type and size are labels, so the body holds neither. Save the body to a temp file outside the repository, for example from `mktemp`, and remember its path as BODY.

2. **Check the layout by script.** Run:

   ```
   python3 "${CLAUDE_PLUGIN_ROOT}/shared/check_layout.py" --kind ticket --body-file BODY
   ```

   Exit 0 means the layout holds. Exit 1 prints one line per missing section or passed word limit: fix the body and run again. Exit 2 means a usage error, a body file that could not be read, or a body longer than 65536 characters, GitHub's limit for an issue body: fix the command, the path, or the body and run again.

3. **Start the checker.** Start one fresh agent: Agent tool, `subagent_type: Explore`, which has no edit or write tools, with `model: sonnet` set explicitly in the call, never a fork. Its prompt is the text of `${CLAUDE_PLUGIN_ROOT}/skills/ticket/checker.md`, followed by the path BODY and the path `${CLAUDE_PLUGIN_ROOT}/shared/ticket_sections.py`, and nothing else. Do not tell it your opinion of the ticket.

4. **Show the result.** Show the owner the checker's answer exactly as returned: the first line (`PASS` or `REWRITE`) and every finding. Write TITLE, a short title in plain words from the draft's problem, such as "Export notes to CSV", with no Conventional type prefix (`fix:`, `feat:`) and no scope. TITLE is one line and holds only letters, digits, spaces, and the characters `. , : ( ) / _ -`, because step 5 puts it in a shell command: say anything else in plain words. Show the title, the two labels and the body together. Never ask the owner to write a title.
   - `PASS`: the ticket may be filed.
   - `REWRITE`: fix each finding in BODY and go back to step 2.
   - Run at most 3 checker passes for one ticket. When the third pass still answers `REWRITE`, start no fourth pass: show the owner the title, the body and the open findings, and the owner files it as is or asks for a rewrite. A rewrite the owner asks for starts a new count.

5. **File the issue only when the owner asks.** Never file on your own. When the owner asks, first make sure both labels exist: run `gh label create "type: TYPE"` and `gh label create "size: SIZE"`. A label that exists makes the command fail and stays as it is: go on. Never pass `--force`, which would change it. Then run `gh issue create --title "TITLE" --body-file BODY --label "type: TYPE" --label "size: SIZE"` with the TITLE last shown, and print the issue URL. That approval covers the title and labels shown: ask no second question. When the owner asks for a different title, rewrite TITLE by the same rules of step 4 and show it again.
