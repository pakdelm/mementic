---
mementic: "0.1"
kind: rule
created_at: "2026-12-23"
---
Single-source 3-step CLI enforcement contract in target instruction files (AGENTS.md or --target PATH)

## Why
Agent integration uses CLI commands (never MCP tools) via a single <= 35-line instruction-file block (Required: Query once, Required: Check before done with mementic check -c, Propose durable rules only distinguishing mementic add from mementic reject with a human approval gate at task end and read-only mementic history pre-check) synced from mementic/templates/enforcement.md via mementic init --target.
