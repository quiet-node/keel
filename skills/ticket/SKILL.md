---
name: ticket
description: Draft a ticket body from Keel's template, check it with the script and a fresh Sonnet checker, and file it only when the owner asks.
allowed-tools: Bash(python3 *check_ticket.py* *), Bash(diff -u *), Bash(gh issue create *), Read, Write, Agent
---

Write one ticket. Work in these steps, in order.

1. **Draft the body.** Read `${CLAUDE_PLUGIN_ROOT}/shared/ticket_sections.py`. It holds the table of sections: `COMMON` for every ticket, `EXTRA` for each type. Pick the type, then write a Markdown body with one `##` heading per required section: Type first, then Goal, then the extra sections of the type, then the rest of `COMMON` in table order. Put the type name alone as the Type text. Save the body to a temp file outside the repository, for example from `mktemp`, and remember its path as BODY.

2. **Check the sections by script.** Run:

   ```
   python3 "${CLAUDE_PLUGIN_ROOT}/skills/ticket/check_ticket.py" --body-file BODY --config "${CLAUDE_PROJECT_DIR}/.claude/keel.toml"
   ```

   Exit 0 means every section is present. Exit 1 prints a `missing:` or `unknown type` line for each problem: fix the body and run again. Exit 2 is a config error: show it to the owner and stop.

3. **Start the checker.** Start one fresh agent: Agent tool, `subagent_type: Explore`, which has no edit or write tools, with `model: sonnet` set explicitly in the call, never a fork. Its prompt is the text of `${CLAUDE_PLUGIN_ROOT}/skills/ticket/checker.md`, followed by three paths and nothing else: BODY, `${CLAUDE_PROJECT_DIR}`, and `${CLAUDE_PLUGIN_ROOT}`. Do not tell it your opinion of the ticket. On a re-check after a `REWRITE`, also give it two paths: a file holding the checker's previous answer exactly as returned, and a file holding the output of `diff -u` from the body that pass checked to BODY now. Before each rewrite, save a copy of BODY outside the repository for that diff. `diff -u` exits 1 when the files differ, which is its normal answer here.

4. **Show the result.** Show the owner the checker's answer exactly as returned: the first line (`PASS`, `REWRITE`, or `OWNER`) and every finding. Show the body too.
   - `PASS`: the ticket may be filed.
   - `REWRITE`: fix each finding in BODY and go back to step 2.
   - Run at most 3 checker passes for one ticket. When the third pass still answers `REWRITE`, start no fourth pass: show the owner the body and the open findings, and the owner files it as is or asks for a rewrite. A rewrite the owner asks for starts a new count.
   - `OWNER`: do not rewrite around it. Put the conflict to the owner and wait for the owner's decision.

5. **File the issue only when the owner asks.** Never file on your own. When the owner asks, run `gh issue create --title TITLE --body-file BODY` with a title in the owner's words, and print the issue URL.
