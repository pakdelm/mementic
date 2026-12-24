---
mementic: "0.1"
kind: rule
created_at: "2026-12-24"
scope:
- mementic/store.py
- mementic/context/search.py
---
Rules live as Git-tracked Markdown files with YAML frontmatter (mementic: 0.1) under .mementic/rules/ and .mementic/archive/ with transient :memory: FTS5 search and no disk cache.

## Why
Keep Mementic zero-LLM, zero-API-key, zero-cloud, PR-reviewable, and natively usable in linked Git worktrees; derive rule ID from filename stem and liveness from directory without storing id or status in frontmatter.
