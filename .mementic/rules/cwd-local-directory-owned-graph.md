---
mementic: "0.1"
kind: rule
created_at: "2026-12-23"
---
CWD-local directory-owned graph resolution

## Why
The process CWD owns .mementic/graph.db with no ancestor walk, no Git root lookup, and no env override so multi-repo workspaces never cross-contaminate graphs; entity paths owned by a foreign graph are refused. Rejected: ancestor-walk discovery and MEMENTIC_ROOT env override.
