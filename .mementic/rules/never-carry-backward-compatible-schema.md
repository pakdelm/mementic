---
mementic: "0.1"
kind: rule
created_at: "2026-12-23"
---
Never carry backward-compatible schema migration or fallback code in the source tree; schema changes use a standalone one-shot conversion script.

## Why
Keep the runtime codebase lean and deterministic by handling breaking storage format changes with a standalone one-shot migration script rather than dual-mode fallback code.
