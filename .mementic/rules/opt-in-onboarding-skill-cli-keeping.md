---
mementic: "0.1"
kind: rule
created_at: "2026-12-23"
---
Opt-in onboarding skill CLI keeping init pure

## Why
Deliver mementic-extract via explicit mementic skill install [--dir/-d PATH] and mementic skill show without requiring or creating .mementic/ or AGENTS.md, keeping mementic init strictly graph.db + AGENTS.md + .gitignore. Rejected: installing skills during mementic init, vendor auto-detection, and a --user flag that silently misses harnesses like Claude Code.
