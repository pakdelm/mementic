---
mementic: "0.1"
kind: rule
created_at: "2026-12-23"
scope:
- mementic/cli/check.py
---
mementic check is informational-only (exits 0 when rules match, no --exit-code), excludes untracked files, and caps pathless rules at CHECK_GLOBAL_LIMIT = 25.

## Why
mementic check deterministically lists matching path-bound constraints plus newest pathless constraints (capped at CHECK_GLOBAL_LIMIT = 25), leaving semantic verdicts and filtering to the agent. Rejected: --exit-code non-zero on rule matches, lexical diff-matching heuristics, and bundling a mementic-check skill in init.
