---
mementic: "0.1"
kind: rule
created_at: "2026-12-26"
scope:
- mementic/store.py
- mementic/models.py
---
Rule files must declare their schema version; unsupported schema versions must fail loudly with an upgrade error, and unknown optional check metadata must be preserved untouched on round-trip.

## Why
Failing loudly prevents silent misreads of newer rule formats, while preserving optional metadata keeps forward-compatibility without executing predicates.
