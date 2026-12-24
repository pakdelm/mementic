---
mementic: "0.1"
kind: rule
created_at: "2026-12-23"
scope:
- mementic/cli
- mementic/entries.py
---
CLI command modules are thin adapters (parse args, call EntryWriter or MementicStore, render one view); domain writes and atomic/pre-validated auto-resolve live in mementic/entries.py.

## Why
Keep Mementic zero-LLM, zero-API-key, zero-cloud, and deterministic by storing decisions, constraints, paths, and deprecations in raw sqlite3 (schema v5) with derived liveness (no status column). Rejected: built-in LLM/heuristic extractors (Spec 28), OKF/JSONL graph files (Spec 29), and ORMs.
