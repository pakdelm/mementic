---
mementic: "0.1"
kind: rejected
created_at: "2026-12-25"
---
Run a local MCP server for agent integration

## Why
An always-on MCP server adds daemon lifecycle overhead, startup latency, and multi-harness configuration friction compared to a stateless CLI.

## Instead
Keep the fast, stateless CLI plus optional skills and hooks.
