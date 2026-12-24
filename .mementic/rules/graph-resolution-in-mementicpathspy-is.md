---
mementic: "0.1"
kind: rule
created_at: "2026-12-23"
scope:
- mementic/paths.py
---
Graph resolution in mementic/paths.py is strictly CWD-local (no ancestor walk, Git root lookup, or env override); entity paths belonging to a foreign .mementic/ graph must be refused.

## Why
The process CWD owns .mementic/graph.db with no ancestor walk, no Git root lookup, and no env override so multi-repo workspaces never cross-contaminate graphs; entity paths owned by a foreign graph are refused. Rejected: ancestor-walk discovery and MEMENTIC_ROOT env override.
