<!-- keel-review round=2 head=eae422589a1aad84e66104e91d355052dda7da36 base=f2519b018906bdbb124be72550df5626c9773da0 result=not_clean -->
## Keel review - round 2 of 4: ❌ failed

### Round 1 Issues

| # | Issue | Status |
|---|---|---|
| 1 | Reviewer text can turn `GH-1` into a link | ❌ Still open |
| 2 | Review summary heading does not match the format ticket #​43 requires | ✅ Fixed |

### Round 2 Issues

| # | Kind | Where | Issue |
|---|---|---|---|
| 3 | Correctness | [`skills/review/review.py:615`](https://github.com/quiet-node/keel/pull/50#discussion_r4988813527) | A verifier proof with an extra non-text field crashes the round with a traceback <!-- keel-defect id=R2-C1 --> |
| 4 | Security | [`skills/review/review.py:575`](https://github.com/quiet-node/keel/pull/50#discussion_r4988813532) | HTML character references get past the mention and link guard in posted review text <!-- keel-defect id=R2-C2 --> |
| 5 | Test | [`tests/test_review.py:454`](https://github.com/quiet-node/keel/pull/50#discussion_r4988813534) | Test name and comment still say "only changed lines" and "added" after anchors became whole hunks <!-- keel-defect id=R2-C4 --> |

Commit reviewed: eae422589a1aad84e66104e91d355052dda7da36

