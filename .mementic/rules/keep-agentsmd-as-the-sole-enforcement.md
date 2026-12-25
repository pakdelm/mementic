---
mementic: "0.1"
kind: rule
created_at: "2026-12-23"
---
Keep the target instruction file (AGENTS.md by default, or --target PATH for CLAUDE.md or Cursor) as the sole enforcement source (template <= 35 lines, CLI commands only, no MCP, no harness-specific prompt tool names); never duplicate Mementic instructions into .agents/ agents or skills.

## Why
Agent integration uses CLI commands (never MCP tools) via a single instruction-file block (Required: Query once, Required: Check before done with mementic check -c, Propose durable rules only distinguishing mementic add from mementic reject with a human approval gate at task end and read-only mementic history pre-check) synced from mementic/templates/enforcement.md via mementic init [--target PATH].
