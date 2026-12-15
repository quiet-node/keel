---
name: config
description: Print the resolved .claude/keel.toml of the current project, or the checker's error.
disable-model-invocation: true
allowed-tools: Bash(python3 *check_config.py* *)
---

Run this command with the Bash tool. Run nothing else.

```
python3 "${CLAUDE_PLUGIN_ROOT}/scripts/check_config.py" --json "${CLAUDE_PROJECT_DIR}/.claude/keel.toml"
```

- Exit 0: print the command's output exactly. It is the project's config as JSON.
- Exit 1: print the command's error output exactly. It names each bad key and its problem.

Add no other text.
