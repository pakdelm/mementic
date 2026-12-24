---
mementic: "0.1"
kind: rule
created_at: "2026-12-23"
---
Keep AGENTS.md as the sole enforcement source (template <= 28 lines, CLI commands only, no MCP, no harness-specific prompt tool names); never duplicate Mementic instructions into .agents/ agents or skills.

## Why
Agent integration uses CLI commands (never MCP tools) via a single AGENTS.md block (Query once, Validate & check, Propose durable rules only with a human approval gate at task end and read-only mementic history pre-check) synced from mementic/templates/enforcement.md. Rejected: MCP tool integration, mandatory per-file-read query file gate, duplicated enforcement prose across .agents/ prompts and skills, un-gated inline recording, mandatory [mementic: ...] response echoes/citations, and harness-specific prompt tool names.
