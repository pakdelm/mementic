---
mementic: "0.1"
kind: rule
created_at: "2026-12-23"
---
Read commands (query, check, list, history, status, skill) must never mutate .mementic/, write disk caches, or create .mementic/ or AGENTS.md.

## Why
Keep read paths side-effect free so mementic works safely in read-only checkouts, CI, and linked Git worktrees.
