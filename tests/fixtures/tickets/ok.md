## Type

feature

## Goal

The summary page shows the month's total spend for each account.

## Who uses it

The account owner, reading the summary page.

## Usage example

The owner opens the summary page for the account "Checking" in March, which has purchases of 12.50 and 7.50 in its own currency. The page shows "Total: 20.00" for March.

## Why

Owners now add the purchases by hand to learn the month's spend.

## Acceptance criteria

1. An account with purchases of 12.50 and 7.50 in March shows "Total: 20.00" for March. Test: `tests/test_summary.py::TotalTest.test_month_total`.
2. A month with no purchases shows "Total: 0.00". Test: `TotalTest.test_empty_month`.

## Must not break

- `counted-once`: a purchase imported twice adds to the total once.

## Test first

No. The total is display only and a wrong figure is caught by the owner's next smoke test.

## Out of scope

- Totals across accounts.
- Currency conversion.

## Size estimate

About 60 product lines.
