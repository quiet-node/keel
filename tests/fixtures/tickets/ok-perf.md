## Type

perf

## Goal

The import of a 10,000 row file finishes in under 2 seconds.

## Benchmark

`bench/import.sh`, which imports `bench/sample.csv` (10,000 rows) and prints the seconds.

## Before and after

Before: 9.1 seconds. After: under 2 seconds.

## Why

Owners wait 9 seconds for a year of purchases.

## Acceptance criteria

1. Importing the 10,000 row sample file takes under 2 seconds on the benchmark machine.

## Out of scope

- Files over 100,000 rows.

## Size estimate

About 50 product lines.
