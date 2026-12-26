---
mementic: "0.1"
kind: rule
created_at: "2026-12-23"
scope:
- mementic/store.py
deprecated_at: "2026-12-26"
deprecated_reason: Rewritten in plain English with accurate rationale
---
Path-overlap semantics (anchored directory equality, no globs) must be defined once in mementic/store.py and shared across check, query file, and query files.

## Why
Rules and rejected alternatives are repo-wide (pathless) by default to avoid Day-0 friction and junk-drawer file bindings; --scope (-e) is opt-in for specific files or ancestor directories.
