---
mementic: "0.1"
kind: rule
created_at: "2026-12-23"
deprecated_at: "2026-12-26"
deprecated_reason: Superseded by multi-harness enforcement contract (<= 35 lines,
  --target PATH, CLI-only store mutations)
---
Keep AGENTS.md as the sole enforcement source (template <= 28 lines, CLI commands only, no MCP, no harness-specific prompt tool names); never duplicate Mementic instructions into .agents/ agents or skills.

## Why
Agent integration uses CLI commands (never MCP tools) via a single AGENTS.md block (Query once, Validate & check, Propose durable rules only with a human approval gate at task end and read-only mementic history pre-check) synced from mementic/templates/enforcement.md.
