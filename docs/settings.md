# Settings

All project values live in `.claude/keel.toml`. The schema is `shared/keel.schema.json`. A key left out means the feature is off or empty.

| Key | Type | Meaning |
|---|---|---|
| `version` | integer | Always `1`. Required. |
| `project.owners` | list of strings | GitHub logins whose issues count as tickets, and who may run `/keel:review`. Compared without regard to letter case. At least one. Required. |
| `labels.slice_plan` | string | Label an owner puts on a ticket so that pull requests for it may go over the size limit. Required when the `[labels]` table is present. |
| `commits.scopes` | list of strings | Allowed Conventional Commits scopes, as in `feat(api): ...`. Empty or absent means no scope is used. |
| `branches.grandfathered` | list of strings | Branches open at adoption that keep their old names. A listed branch skips the branch check, and its title type need not equal the branch prefix. The title is still checked for form and scope. |
| `pull_requests.size.limit` | integer | Most product lines a pull request may add. Leave the table out for no limit. |
| `pull_requests.size.product_paths` | list of globs | Paths whose added lines count, written from the repository root with no leading `/`. Required with `limit`. |
| `pull_requests.size.exclude` | list of globs | Paths left out of the count, written from the repository root with no leading `/`. |
| `review.check` | string | The project's own check, such as `python3 -m unittest` or `cargo test`: one command, split into words as a shell splits them and run with no shell. Keel review runs it once per round and every reviewer reads its log. Required when the `[review]` table is present. |
| `review.timeout_minutes` | integer | Minutes the check may run before it is killed, from 1 to 120. 15 when left out. |
| `paths.rules` | list of globs | Rules paths: the files that define how the project works, such as `CLAUDE.md` and `.github/**`. Written from the repository root: a glob that starts with `/`, such as `/CLAUDE.md`, is refused as a config error, so write `CLAUDE.md`. A glob ending in `/` means the folder and everything below. Matched without regard to letter case. |

Not configurable, by design: the type list, the models Keel asks for, the five review rounds that run with no word from the owner, and the review seats. They are the same in every project, which is what makes the format shared.

A minimal file:

```toml
version = 1

[project]
owners = ["acme-owner"]

[commits]
scopes = ["api", "cli"]

[pull_requests.size]
limit = 400
product_paths = ["src/**"]
exclude = ["src/**/*_test.rs"]

[paths]
rules = ["CLAUDE.md", "AGENTS.md", ".claude/**", ".github/**"]

[labels]
slice_plan = "slice-plan"
```
