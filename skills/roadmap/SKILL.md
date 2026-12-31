---
name: roadmap
description: Show this session's roadmap in Keel's one fixed layout, with the request, every item and its state, and who acts next. Use at the start of the session's work, whenever the user asks for a roadmap, and for "roadmap for item X".
---

# /keel:roadmap

Show the roadmap of this session's work. The layout is fixed by `roadmap.py`; you only decide what goes in it: a title, one `Asked:` line, then the items. It is the same layout for a session with no ticket, one ticket, many tickets, or sub-sessions: no ticket is assumed.

## Steps

1. Write the plan as JSON:

   ```
   {"name": "Shop",
    "asked": "Ship the next versions.",
    "items": [
      {"title": "Version 1", "state": "done"},
      {"title": "Version 2", "state": "waiting", "who": "approve the release",
       "steps": [{"title": "Build it", "state": "done"},
                 {"title": "Publish it", "state": "waiting"},
                 {"title": "Write the release notes", "state": "now"},
                 {"title": "Announce it", "state": "todo"}]},
      {"title": "Version 3", "state": "now", "who": "the agent is building it"},
      {"title": "Version 4", "state": "todo"}]}
   ```

   - `"name"` is the project's name, `"asked"` is what the user asked, in one line.
   - You decide every item. Keep them high level: a handful, in order. A sub-session is an ordinary item, listed only when you see fit.
   - `"state"` of an item or a step is `done`, `waiting` (for the user), `now` (in progress), or `todo`. Any number can be `waiting` or `now`. Mark `waiting` only what the user can act on now, not their later steps.
   - A `waiting` or `now` item has `"who"`: one short clause printed after its title, such as "approve the release" or "the agent is building it". Other items and steps have none.
   - An item with a `waiting` step prints as waiting, so its `"who"` says what the user must do. An item with a `waiting` or `now` step is itself `waiting` or `now`.
   - `"steps"` are optional, and every one given is printed, sorted by state. Give the steps of `waiting` and `now` items. Give a `done` or `todo` item a single line, unless the user asks about it or its steps help the reader. When the user asks for more on one item, add its steps to the plan and print the roadmap again.
   - Use plain words: no markup, icon, emoji, checkbox, date, or count, and at most 120 characters per printed line. The script adds the icons and the bold.
2. Run it, with the plan on stdin through a quoted heredoc:

   ```
   python3 "${CLAUDE_PLUGIN_ROOT}/skills/roadmap/roadmap.py" <<'KEEL_ROADMAP'
   <the JSON>
   KEEL_ROADMAP
   ```

   On exit 1 each line on stderr names a field to fix; fix the plan and run it again.
3. Show the output exactly as printed, as your message: no preamble, no rewording, no summary of it.

## Scope

"Roadmap for item X" is the same layout for X alone: `"name"` stays the project's name, `"asked"` is what X is for, and the items are X's own items.

## Never

- Never write the roadmap by hand: only `roadmap.py` prints it.
- Never show a roadmap whose plan you have not updated to the work's real state.
