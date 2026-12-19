<!-- keel-review round=1 head=81ca4b06353653a5081ae340a7c2d5564c1e074a base=f2519b018906bdbb124be72550df5626c9773da0 result=not_clean -->
## Keel review - round 1 of 4: ❌ failed

### Problems Found

| # | Kind | Where | Problem |
|---|---|---|---|
| 1 | Security | `skills/review/review.py:556` | inline('See GH-1') returns 'See GH-1' unchanged, so GitHub renders a link and cross-reference to issue #​1 in text Keel posts, contrary to the docstring's promise that the output links nothing. **Why:** The Subject, Why, and Fix are written by reviewer agents that read text from the pull request, which an attacker can shape. Keel then posts them unchanged under the owner's account. Planted text can therefore make Keel's review link to, and leave a "mentioned this" entry on, any issue or pull request in the repository, which is the outcome `inline()` was written to prevent for `#` references. **Fix:** In `inline()`, outside code spans, put a zero-width space after the `GH` of every `GH-<digits>` (case-insensitive), and break up bare 7 to 40 character hex runs the same way, or wrap such references in a code span. **Proof:** `cd /private/tmp && python3 -c "import sys; sys.path.insert(0,'./skills/review'); import review; out = review.inline('See GH-1'); assert out != 'See GH-1', repr(out)"` fails at head. <!-- keel-defect id=R1-C1 --> |
| 2 | Test | [`skills/review/review.py:709`](https://github.com/quiet-node/keel/pull/50#discussion_r4988704552) | render writes the summary heading as '#​#​ Keel review - round \<r\> of 4: \<passed\|failed\>', but ticket #​43 criterion 15 (updated by the owner on 2026-12-19) requires 'Keel review of #​\<n\>, round \<r\> of 4: \<clean \| not clean, \<k\> problems\>', with the pull request number and the problem count; the PR changed this heading line. <!-- keel-defect id=R1-C3 --> |

Commit reviewed: 81ca4b06353653a5081ae340a7c2d5564c1e074a

