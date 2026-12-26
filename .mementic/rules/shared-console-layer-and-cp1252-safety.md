---
mementic: "0.1"
kind: rule
created_at: "2026-12-26"
scope:
- mementic/cli
- mementic/console.py
- mementic/text.py
---
CLI informational output must go through a single shared console presentation layer and stay safe for Windows cp1252 terminals.

## Why
Centralizing terminal styling keeps CLI output consistent while preventing Unicode encoding failures on Windows.
