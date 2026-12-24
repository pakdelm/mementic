---
mementic: "0.1"
kind: rule
created_at: "2026-12-23"
scope:
- mementic/cli/skill.py
---
mementic init must never install skills; mementic skill commands must work without .mementic/ or AGENTS.md and remain lazy-loaded in mementic/cli/__init__.py.

## Why
Deliver mementic-extract via explicit mementic skill install [--dir/-d PATH] and mementic skill show without requiring or creating .mementic/ or AGENTS.md, keeping mementic init strictly graph.db + AGENTS.md + .gitignore. Rejected: installing skills during mementic init, vendor auto-detection, and a --user flag that silently misses harnesses like Claude Code.
