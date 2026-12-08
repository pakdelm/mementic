---
name: integrate
description: Check or sync open spec/* pull requests so they merge cleanly together using the integrator subagent. Use when asked to run /integrate check or /integrate sync.
---

# Integrate

Read and follow `.agents/commands/integrate.md` and `.agents/agents/integrator.md` in full.
When running in Antigravity (`agy`), apply `.agent/rules/agy-adapters.md`.
Use `call_mcp_tool(ServerName="github", ToolName="list_pull_requests", ...)` and `git worktree list` to build the integrator brief.
