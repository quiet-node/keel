# Ticket and pull request rules

What a ticket holds, and what a pull request must meet before it merges. The rules of a review are in [Review rules](review.md).

## Types and labels

One list of types serves tickets, branches, and commit titles: `feat`, `fix`, `docs`, `refactor`, `test`, `perf`, `chore`. It is fixed in Keel and cannot be changed in `keel.toml`.

A ticket carries one `type:` label, such as `type: feat`, and one size label: `size: S` (one small change in one place), `size: M` (several files), or `size: L` (several parts). `/keel:ticket` creates a missing label when it files a ticket and never changes an existing one. A ticket with no `type:` label keeps working: its type is the one its `## Type` section names. A ticket with two `type:` labels, or one that names no type in the list, fails the branch check.

## Ticket and pull request layouts

Both are written for a reader who has never seen the project: how it works, what goes wrong, what happens now. Plain words, short sentences, a neutral voice. Each section is a `##` heading, what a person needs comes first, and an optional section is left out when there is nothing to say.

A ticket, in this order:

| Section | When |
|---|---|
| Decision needed | Only while the work waits on the owner |
| Background | Only when a newcomer would be lost |
| Problem | Always, with a concrete example |
| Acceptance criteria | Always, a short checklist |
| Out of scope | Only when readers would expect it |
| Details (folded) | Only when agents need more |

A pull request, in this order:

| Section | When |
|---|---|
| Ticket reference | Always, the first line |
| Background | Optional |
| Problem | Always |
| What changed | Always, a list saying what each change means |
| Known limit | Optional |
| Details (folded) | Where the change is, rules updated, how it was tested, what is not covered |

A small pull request, such as a typo fix, is the reference and two or three sentences with no sections. The visible text holds up to 250 words and Details up to 150. Answers that a project's own rules require go in Details under a `### Required answers` heading and do not count. Both tables are kept in `shared/ticket_sections.py`.

`/keel:ticket` and `/keel:pr` check their drafts with `shared/check_layout.py`. CI does not check the layout.

Example, the body of ticket #12, labelled `type: feat` and `size: S`:

```markdown
## Problem

A user cannot get their notes into a spreadsheet. Today they copy 200 notes by hand, one at a time.

## Acceptance criteria

- [ ] `notes export --csv out.csv` writes a header row and one row per note.
- [ ] A note that holds a comma or a newline stays in one cell.

## Out of scope

- Importing from CSV.
```

## Pull request rules

`/keel:pr-check` and the CI job run these checks. Each runs even when another fails.

- **One ticket.** The pull request body names exactly one ticket with `Closes #n`, `Part of #n`, or another closing keyword GitHub recognises (`Fixes`, `Resolves`, and the same forms with `owner/repo#n` or an issue URL). The ticket must be in this repository, so a reference with `owner/repo#n` or an issue URL is counted but fails the check: write `#n`. The ticket must be an issue and not a pull request, and must be written by a listed owner. Two references fail, so `Fixes #9` beside `Part of #5` is refused.
- **Branch.** The name is `<type>/<n>-<slug>`: a type from the list, the ticket number, and a slug of lowercase letters, digits, and hyphens, as in `feat/12-export-csv`. The number equals the ticket, and the type equals the ticket's type: its `type:` label, else its Type section. A branch listed in `branches.grandfathered` is exempt.
- **Title.** A Conventional Commits title, `<type>(<scope>)!: <description>`, whose type equals the branch type. The scope is optional and must be in `commits.scopes`. The title is one line with no control character, such as a tab, and no Unicode line separator. A `(#n)` suffix fails here; it belongs only on the title of the squash commit, which the merge adds.
- **Size, optional.** With `pull_requests.size` set, the added lines in `product_paths` (minus `exclude`) must stay at or under `limit`. A pull request over the limit still passes when its ticket carries the `labels.slice_plan` label. The check is skipped when `pull_requests.size` is not set. A file that git reads as binary, or that holds a bare carriage return, counts by its line breaks, and no `.gitattributes` file changes the count.
- **Rules paths alone.** A pull request that changes any rules path changes nothing else. Rules paths are the `paths.rules` globs, matched as a checkout that ignores case reads names (so `CLAUDE.md` and `claude.md`, `straße` and `STRASSE`, or an accent written as one character or as two, are one name), plus four things that always count: `.claude/keel.toml`, `.gitmodules`, every symbolic link, and every submodule. A link counts when it is added, removed, or retargeted. A changed file also counts when a symbolic link reads it under a rules path: a link on the file or on any folder above it, followed through every further link, on the base, the head, or the merged tree. A link that passes more than 40 links reads nothing and is ignored. A link whose target is absolute or holds a NUL byte, or that climbs above the repository on any step (even to come back in, as `../<checkout folder>/guide.md` does), reads whatever the checkout holds, so it cannot be judged: while the head or the merged tree holds one, the check stops with an error naming it, even when the link has nothing to do with rules, such as `bin/python` pointing at `/usr/bin/python3`. To fix it, remove the link or make its target a relative path inside the repository, in a pull request that changes nothing else. A link like this that only the base holds is ignored, so that pull request passes as a rules change. A file read under more than 256 names, as a link to its own folder gives, cannot be judged: the check stops with an error. Keel judges the tree the squash merge would produce, so a branch with more than one merge base cannot hide a rules file change beside code. A branch that does not merge cleanly into its base branch cannot be judged: the check stops with an error, not a `FAIL` line. Rebase or merge first.

CI reads the title, body, and branch from the event file, never from a shell, and treats them as text only. It needs git 2.40 or later.
