---
mementic: "0.1"
kind: rule
created_at: "2026-12-26"
---
Read commands (query, check, list, history, status, skill show) must never mutate .mementic/, write disk caches, or create .mementic/ or instruction files.

## Why
Keeping read paths strictly side-effect free ensures mementic works safely in read-only checkouts, CI, and linked Git worktrees.
