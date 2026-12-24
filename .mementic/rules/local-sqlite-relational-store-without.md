---
mementic: "0.1"
kind: rule
created_at: "2026-12-23"
---
Local SQLite relational store without ORM or LLM

## Why
Keep Mementic zero-LLM, zero-API-key, zero-cloud, and deterministic by storing decisions, constraints, paths, and deprecations in raw sqlite3 (schema v5) with derived liveness (no status column). Rejected: built-in LLM/heuristic extractors (Spec 28), OKF/JSONL graph files (Spec 29), and ORMs.
