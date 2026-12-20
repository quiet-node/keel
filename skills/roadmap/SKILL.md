---
name: roadmap
description: Show this session's roadmap in Keel's one fixed layout, with the request, every item and its state, and who acts next. Use at the start of the session's work, whenever the user asks for a roadmap, and for "roadmap for item X".
---

# /keel:roadmap

Show the roadmap of this session's work. The layout is fixed by `roadmap.py`; you only decide what goes in it: a title, one `Asked:` line, then the items. It is the same layout for a session with no ticket, one ticket, many tickets, or sub-sessions: no ticket is assumed.

## Steps

1. Write the plan as JSON:

   ```
   {"name": "Slow login",
    "asked": "Find why login takes 8 seconds and fix it.",
    "items": [
      {"title": "Reproduce the 8 seconds", "state": "done"},
      {"title": "Find the cause", "state": "now", "who": "waiting on you for production timings",
       "steps": [{"title": "Time each login stage", "state": "done"},
                 {"title": "Read the session lookup", "state": "todo"}]},
      {"title": "Fix it", "state": "todo"}]}
   ```

   - `"name"` is a short name for the work, `"asked"` is what the user asked, in one line.
   - You decide every item. Keep them high level: a handful, in order. A sub-session is an ordinary item, listed only when you see fit.
   - `"state"` of an item is `done`, `now`, or `todo`. At most one item is `now`, and it alone has `"who"`: one short clause saying who acts next, such as "waiting on you for X" or "the agent is doing X".
   - `"steps"` are optional, each `done` or `todo`. A done item prints as one struck line; its steps stay hidden unless the user asks for detail.
   - Use plain words: no markup, icon, emoji, checkbox, date, or count, and at most 120 characters per printed line.
2. Run it, with the plan on stdin through a quoted heredoc:

   ```
   python3 "${CLAUDE_PLUGIN_ROOT}/skills/roadmap/roadmap.py" <<'KEEL_ROADMAP'
   <the JSON>
   KEEL_ROADMAP
   ```

   Add `--detail` only when the user asks for detail: it lists every item's steps, the done ones struck. On exit 1 each line on stderr names a field to fix; fix the plan and run it again.
3. Show the output exactly as printed, as your message: no preamble, no rewording, no summary of it.

## Scope

"Roadmap for item X" is the same layout for X alone: `"name"` is X, `"asked"` is what X is for, and the items are X's own items, with the done ones struck and the open one `now`.

## Never

- Never write the roadmap by hand: only `roadmap.py` prints it.
- Never show a roadmap whose plan you have not updated to the work's real state.
