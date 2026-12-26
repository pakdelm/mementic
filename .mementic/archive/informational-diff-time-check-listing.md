---
mementic: "0.1"
kind: rule
created_at: "2026-12-23"
deprecated_at: "2026-12-26"
deprecated_reason: Duplicate of check-informational-diff-listing
---
Informational diff-time check listing path-bound and pathless rules

## Why
mementic check deterministically lists matching path-bound rules plus newest pathless rules (capped at CHECK_GLOBAL_LIMIT = 25), leaving semantic verdicts and filtering to the agent.
