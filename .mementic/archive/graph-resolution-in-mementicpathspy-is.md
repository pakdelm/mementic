---
mementic: "0.1"
kind: rule
created_at: "2026-12-23"
scope:
- mementic/paths.py
deprecated_at: "2026-12-26"
deprecated_reason: Superseded by Spec 73 Git-bounded subdirectory rules store discovery
---
Graph resolution in mementic/paths.py is strictly CWD-local (no ancestor walk, Git root lookup, or env override); entity paths belonging to a foreign .mementic/ graph must be refused.

## Why
The process CWD owns .mementic/rules/ with no ancestor walk, no Git root lookup, and no env override so multi-repo workspaces never cross-contaminate stores; scope paths owned by a foreign rules store are refused.
