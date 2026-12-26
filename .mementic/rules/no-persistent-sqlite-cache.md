---
mementic: "0.1"
kind: rejected
created_at: "2026-12-25"
---
Maintain a persistent on-disk SQLite search cache alongside .mementic/rules/

## Why
A persistent cache adds binary drift, invalidation bugs, and gitignore complexity when rules already live as plain-text Markdown files.

## Instead
Use transient :memory: FTS5 directly from .mementic/rules/*.md, revisiting only if 200-rule latency exceeds 50ms.
