---
mementic: "0.1"
kind: rule
created_at: "2026-12-26"
---
Keep the target instruction file (AGENTS.md or --target PATH) as the sole <= 35-line CLI enforcement source; never duplicate into .agents/ agents or skills

## Why
Agent integration uses CLI commands (never MCP tools or manual .mementic/ edits) via a single 3-step block (Query first, Check before done with mementic check -c, Propose durable rules only distinguishing mementic add from mementic reject with a human approval gate and mementic history pre-check) synced from mementic/templates/enforcement.md via mementic init [--target PATH].
