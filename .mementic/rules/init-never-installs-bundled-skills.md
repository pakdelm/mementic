---
mementic: "0.1"
kind: rule
created_at: "2026-12-26"
scope:
- mementic/cli/skill.py
- mementic/cli/init.py
---
mementic init must never install skills; bundled skills are opt-in via mementic skill and work without an initialized rules store.

## Why
Keeping init focused on the rules store and instruction file avoids surprising users with extra files in their workspace.
