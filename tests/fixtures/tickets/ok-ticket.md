## Problem

`notes` is a command-line tool that keeps short notes. People cannot move their notes into a spreadsheet: they copy them one by one.

## Acceptance criteria

- [ ] `notes export --csv out.csv` writes a header row and one row per note.
- [ ] A note that holds a comma or a line break stays one row.

## Out of scope

- Importing from CSV.

<details>
<summary>Details</summary>

A note has a title, a body and a creation time. The columns follow that order.

</details>
