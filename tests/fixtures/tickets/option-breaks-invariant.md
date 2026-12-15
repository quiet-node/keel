## Type

bug

## Goal

An import that finds a purchase already stored ends in a defined state.

## Steps to reproduce

1. Import the file `march.csv`.
2. Import `march.csv` again.

## Expected

The second import leaves one row per purchase.

## Actual

The second import stores each purchase twice.

## Why

Double rows overstate spend.

## Acceptance criteria

1. After importing `march.csv` twice, the store holds 14 rows, one per purchase. Test: `tests/test_import.py::ImportTest.test_second_import_adds_nothing`.
2. The builder picks one of these for the duplicate rows already stored:
   - Option A: keep the older row and add a correcting row of the opposite amount.
   - Option B: delete the older row and keep the newer one.

## Must not break

- `counted-once`: each purchase is counted once.
- `undo-step-back`: undo gives the owner a step back.

## Test first

Yes. The import is a money path.

## Out of scope

- Changing the file format.

## Size estimate

About 80 product lines.
