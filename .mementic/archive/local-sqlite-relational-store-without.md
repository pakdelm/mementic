---
mementic: "0.1"
kind: rule
created_at: "2026-12-23"
deprecated_at: "2026-12-24"
deprecated_reason: Superseded in v0.6.0 by Git-tracked plain-text Markdown rules under
  .mementic/rules/ and .mementic/archive/ (Spec 71)
---
Local SQLite relational store without ORM or LLM

## Why
Keep Mementic zero-LLM, zero-API-key, zero-cloud, and deterministic by storing decisions, constraints, paths, and deprecations in raw sqlite3 (schema v5) with derived liveness (no status column).
