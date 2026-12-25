---
mementic: "0.1"
kind: rule
created_at: "2026-12-23"
scope:
- mementic/paths.py
---
Store resolution in mementic/paths.py walks up from CWD only to the enclosing .git boundary (stopping at .git files or dirs), keeps mementic init and non-Git directories CWD-local with no env override, resolves CLI path arguments from CWD relative to base_dir, and refuses paths owned by a foreign .mementic/rules/ store.

## Why
Git-bounded discovery lets agents run commands from subdirectories (including linked worktrees) without leaking across repository boundaries or double-prefixing store-relative Git diff paths, while keeping foreign-store isolation intact.
