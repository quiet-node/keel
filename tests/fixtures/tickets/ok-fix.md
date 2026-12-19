## Type

fix

## Goal

An import of the same file twice counts each purchase once.

## Steps to reproduce

Import `march.csv` (3 purchases). Import it again.

## Expected

3 purchases.

## Actual

6 purchases.

## Why

A second import doubles the month's total.

## Acceptance criteria

1. Importing a file of 3 purchases twice leaves 3 purchases, not 6.

## Out of scope

- Matching purchases across different files.

## Size estimate

About 30 product lines.
