#!/usr/bin/env python3
"""SessionStart hook: tell the session to show its roadmap once its first request arrives.

At session start the session has no goal yet, so the hook cannot show a roadmap itself. It adds one
fixed instruction to the session's context and nothing else: it reads no input, no file, and no
environment, and it writes nothing. Exit 0 always.
"""

import json

REMINDER = (
    "Keel roadmap. When the first request that needs work arrives, decide the items of the work, "
    "then show the roadmap as your first message: invoke the keel:roadmap skill and show what it prints "
    "exactly as printed. Show it again whenever the user asks for a roadmap, and when work continues "
    "after /clear or /compact."
)


def main():
    """Print the SessionStart output that carries REMINDER."""
    print(json.dumps({"hookSpecificOutput": {"hookEventName": "SessionStart", "additionalContext": REMINDER}}))


if __name__ == "__main__":
    main()
