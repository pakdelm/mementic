---
mementic: "0.1"
kind: rule
created_at: "2026-12-23"
scope:
- mementic
deprecated_at: "2026-12-26"
deprecated_reason: Coding-style rule outside architectural invariants
---
Default numeric arguments in function signatures must be named module-level constants, never raw integer literals (exceptions: sentinels 0, None, -1).
