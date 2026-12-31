Closes #12

## Problem

People cannot move their notes into a spreadsheet: they copy them one by one.

## What changed

- A new command, `notes export --csv out.csv`, writes all notes to one file that a spreadsheet opens.
- A note that holds a comma or a line break is quoted, so it stays one row.

## Known limit

Attached images are not exported.

<details>
<summary>Details</summary>

- Where: `src/export.rs`.
- Tested: a note with a comma, a quote and a line break reads back unchanged.
- Not covered: files above 1 GB.

</details>
