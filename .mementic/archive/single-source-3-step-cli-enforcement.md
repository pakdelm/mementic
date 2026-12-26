---
mementic: "0.1"
kind: rule
created_at: "2026-12-23"
deprecated_at: "2026-12-26"
deprecated_reason: Superseded by multi-harness enforcement contract (<= 35 lines,
  --target PATH, CLI-only store mutations)
---
Single-source 3-step CLI enforcement contract in AGENTS.md

## Why
Agent integration uses CLI commands (never MCP tools) via a single AGENTS.md block (Query once, Validate & check, Propose durable rules only with a human approval gate at task end and read-only mementic history pre-check) synced from mementic/templates/enforcement.md.
