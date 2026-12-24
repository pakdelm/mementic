---
mementic: "0.1"
kind: rule
created_at: "2026-12-23"
scope:
- mementic/store.py
---
Path-overlap semantics (anchored directory equality, no globs) must be defined once in mementic/store.py and shared across check, query file, and query files.

## Why
Decisions and constraints are repo-wide (pathless) by default to avoid Day-0 friction and junk-drawer file bindings; --entity is opt-in for specific files or ancestor directories. Rejected: mandatory --entity on constraints, --global flag, and glob patterns (*.py, **/*.py).
