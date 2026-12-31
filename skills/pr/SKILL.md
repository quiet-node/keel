---
name: pr
description: Draft the title and the short description of a pull request in Keel's layout, check them with the script, and show them. Use before /keel:pr-check and before opening or rewriting a pull request in a repository that adopted Keel.
allowed-tools: Bash(python3 *check_layout.py* *), Read, Write
---

# /keel:pr

Write the title and the description of the current branch's pull request, check the description, and show both. This skill opens and changes no pull request.

## Steps

1. Read the layout: `${CLAUDE_PLUGIN_ROOT}/shared/ticket_sections.py`. `WORDING` holds the wording rules, `LAYOUTS["pr"]` the sections in order with when each is written, and `WORD_LIMIT`, `DETAILS_LIMIT` and `SMALL_PR_LIMIT` the word limits.
2. Read the change. Take the ticket number `<n>` from the branch name, `git branch --show-current`, or ask for it. Read the ticket, `gh issue view <n>`. Find the base branch as `/keel:pr-check` does: the pull request's base, else the default branch. Run `git fetch origin <base>` and `git diff origin/<base>...HEAD`.
3. Write the description to a file in a scratch directory from `mktemp -d`; call it BODY. Its first line is the ticket reference, `Closes #<n>`, and the body names no other ticket with a closing phrase. Add one `##` heading per section used. Put what only agents need in a folded block at the end, with a blank line after the summary line: where the change is, rules updated, how it was tested, what is not covered.

   ```
   <details>
   <summary>Details</summary>

   text

   </details>
   ```

   Answers that the project's own rules require go in that block under a `### Required answers` heading, which the word limit does not count. A small change, such as a typo fix, is the reference and two or three sentences with no sections.
4. Check it: `python3 "${CLAUDE_PLUGIN_ROOT}/shared/check_layout.py" --kind pr --body-file BODY`. On exit 1, fix each printed problem and check again. On exit 2, fix the command or the file.
5. Show the title and the body. The title is a commit title by the rules of `/keel:commit`: `<type>: <description>`, with the branch prefix as `<type>`.

`/keel:pr-check` then checks the same title and body against the ticket and the branch.

## Never

- Never open or edit a pull request, and never push, unless the user asks. To open or edit one, pass the body as a file with `--body-file BODY`.
- Never put the body in a command line.
