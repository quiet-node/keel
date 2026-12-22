---
name: ticket
description: Draft a ticket body from Keel's template, check it with the script and a fresh Sonnet checker, and file it only when the owner asks.
allowed-tools: Bash(python3 *check_ticket.py* *), Bash(gh issue create *), Read, Write, Agent
---

Write one ticket. Work in these steps, in order.

1. **Draft the body.** Read `${CLAUDE_PLUGIN_ROOT}/shared/ticket_sections.py`. It holds the table of sections: `COMMON` for every ticket and `EXTRA` for each type; its keys are the valid types, the same list as `TYPES` in `${CLAUDE_PLUGIN_ROOT}/shared/check_commit_title.py`. Pick the type, then write a Markdown body with one `##` heading per required section: Type first, then Goal, then the extra sections of the type, then the rest of `COMMON` in table order. Put the type name alone as the Type text. Save the body to a temp file outside the repository, for example from `mktemp`, and remember its path as BODY.

2. **Check the sections by script.** Run:

   ```
   python3 "${CLAUDE_PLUGIN_ROOT}/skills/ticket/check_ticket.py" --body-file BODY
   ```

   Exit 0 means every section is present. Exit 1 prints a `missing:` or `unknown type` line for each problem: fix the body and run again. Exit 2 means a usage error, a body file that could not be read, or a body longer than 65536 characters, GitHub's limit for an issue body: fix the command, the path, or the body and run again.

3. **Start the checker.** Start one fresh agent: Agent tool, `subagent_type: Explore`, which has no edit or write tools, with `model: sonnet` set explicitly in the call, never a fork. Its prompt is the text of `${CLAUDE_PLUGIN_ROOT}/skills/ticket/checker.md`, followed by the path BODY and the path `${CLAUDE_PLUGIN_ROOT}/shared/ticket_sections.py`, and nothing else. Do not tell it your opinion of the ticket.

4. **Show the result.** Show the owner the checker's answer exactly as returned: the first line (`PASS` or `REWRITE`) and every finding. Write TITLE, a short title in plain words from the draft's Goal, such as "Export notes to CSV", with no Conventional type prefix (`fix:`, `feat:`) and no scope. TITLE is one line and holds only letters, digits, spaces, and the characters `. , : ( ) / _ -`, because step 5 puts it in a shell command: say anything else in plain words. Show the title and the body together. Never ask the owner to write a title.
   - `PASS`: the ticket may be filed.
   - `REWRITE`: fix each finding in BODY and go back to step 2.
   - Run at most 3 checker passes for one ticket. When the third pass still answers `REWRITE`, start no fourth pass: show the owner the title, the body and the open findings, and the owner files it as is or asks for a rewrite. A rewrite the owner asks for starts a new count.

5. **File the issue only when the owner asks.** Never file on your own. When the owner asks, run `gh issue create --title "TITLE" --body-file BODY` with the TITLE last shown, and print the issue URL. That approval covers the title shown: ask no second question. When the owner asks for a different title, rewrite TITLE by the same rules of step 4 and show it again.
