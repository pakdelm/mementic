---
mementic: "0.1"
kind: rule
created_at: "2026-12-26"
scope:
- mementic/store.py
---
Scoped rules match exact files or ancestor directories only (never globs), using one shared matcher across query and check.

## Why
Exact file and directory matching stays predictable across commands without glob ambiguity or drift.
