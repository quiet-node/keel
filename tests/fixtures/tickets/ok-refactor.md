## Type

refactor

## Goal

Date parsing lives in one function.

## Behavior unchanged

Every date string that parsed before gives the same value; every one that failed still fails.

## Why

Three copies of the parser drifted apart.

## Acceptance criteria

1. One function parses dates; the other two copies are gone.
2. Every existing test passes unchanged.

## Out of scope

- New date formats.

## Size estimate

About 80 product lines.
