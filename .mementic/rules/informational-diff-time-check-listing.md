---
mementic: "0.1"
kind: rule
created_at: "2026-12-23"
---
Informational diff-time check listing path-bound and pathless rules

## Why
mementic check deterministically lists matching path-bound constraints plus newest pathless constraints (capped at CHECK_GLOBAL_LIMIT = 25), leaving semantic verdicts and filtering to the agent. Rejected: --exit-code non-zero on rule matches, lexical diff-matching heuristics, and bundling a mementic-check skill in init.
