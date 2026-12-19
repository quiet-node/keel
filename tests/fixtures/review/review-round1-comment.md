**issue (blocking): Review summary heading does not match the format ticket #​43 requires**

The posted review does not carry the heading the ticket specifies, and no test checks the specified text. `git grep 'Keel review of' 81ca4b0` finds nothing in code, tests or docs.

**Fix:** Write the heading as the ticket says, or amend ticket #​43 to the new format and add a test that pins the heading.

| Kind | Found by | Proven by |
|:---|:---|:---|
| Test | tests (Sonnet) | checker (Opus), ran a command |

<details><summary>Proof</summary>

```
git grep -n 'Keel review of #' -- skills/review/review.py
```
</details>

<!-- keel-defect id=R1-C3 -->
