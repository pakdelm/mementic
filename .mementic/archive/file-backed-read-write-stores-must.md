---
mementic: "0.1"
kind: rule
created_at: "2026-12-23"
scope:
- mementic/store.py
- mementic/cli
deprecated_at: "2026-12-24"
deprecated_reason: Superseded in v0.6.0 by Git-tracked plain-text Markdown rules under
  .mementic/rules/ and .mementic/archive/ (Spec 71)
---
File-backed read-write stores must enable WAL before any schema or entry write, upsert entries in place (never delete plus reinsert), close connections on schema setup failure, open MementicStore via with blocks in CLI commands, and load entry_paths in bulk once per type (no N+1 _paths_for loops).

## Why
Keep Mementic zero-LLM, zero-API-key, zero-cloud, and deterministic by storing decisions, constraints, paths, and deprecations in raw sqlite3 (schema v5) with derived liveness (no status column).
