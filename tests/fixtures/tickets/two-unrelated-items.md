## Type

feature

## Goal

The owner can export the purchase list, and the log file stops growing without limit.

## Who uses it

The account owner for the export, and whoever runs the server for the log.

## Usage example

The owner presses "Export" and gets `purchases.csv`. Separately, the server's log file rotates when it reaches 10 MB.

## Why

Owners ask for a copy of their data, and one server filled its disk with logs.

## Acceptance criteria

1. Pressing "Export" on an account with 14 purchases downloads a CSV of 14 rows. Test: `tests/test_export.py::ExportTest.test_rows`.
2. A log file that reaches 10 MB is renamed `app.log.1` and a new `app.log` starts. Test: `tests/test_logging.py::RotateTest.test_rotates_at_10mb`.

## Must not break

- `counted-once`: an exported purchase appears once.

## Test first

No. Both are plain features.

## Out of scope

- Export formats other than CSV.

## Size estimate

About 150 product lines.
