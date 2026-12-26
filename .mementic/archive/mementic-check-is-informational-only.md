---
mementic: "0.1"
kind: rule
created_at: "2026-12-23"
scope:
- mementic/cli/check.py
deprecated_at: "2026-12-26"
deprecated_reason: Replaced with abstract v0.6.1 check invariant without code internals
---
mementic check is informational-only (exits 0 when rules match, no --exit-code), excludes untracked files, and caps pathless rules at CHECK_GLOBAL_LIMIT = 25.

## Why
mementic check deterministically lists matching path-bound rules plus newest pathless rules (capped at CHECK_GLOBAL_LIMIT = 25), leaving semantic verdicts and filtering to the agent.
