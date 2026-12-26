---
mementic: "0.1"
kind: rule
created_at: "2026-12-26"
scope:
- mementic/cli/__init__.py
- mementic/__init__.py
---
CLI commands must be lazy-loaded on demand so root invocation stays fast without importing command modules or heavy parsers up front.

## Why
Agents invoke mementic frequently in short commands, so CLI startup latency must stay minimal.
