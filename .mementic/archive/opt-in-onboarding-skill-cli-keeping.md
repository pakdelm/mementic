---
mementic: "0.1"
kind: rule
created_at: "2026-12-23"
deprecated_at: "2026-12-26"
deprecated_reason: Duplicate of init-never-installs-bundled-skills
---
Opt-in onboarding skill CLI keeping init pure

## Why
Deliver mementic-extract via explicit mementic skill install [--dir/-d PATH] and mementic skill show without requiring or creating .mementic/ or AGENTS.md, keeping mementic init strictly .mementic/rules/ + AGENTS.md without mutating .gitignore.
