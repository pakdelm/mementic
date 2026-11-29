# Antigravity (`agy`) Adapter for `.agents/`

Canonical rules (`.agents/rules/`), skills (`.agents/skills/`), roles (`.agents/agents/`),
and commands (`.agents/commands/`) are harness-agnostic. When executing them in `agy`, apply
these concrete bindings:

## Subagent Definitions & Workspaces

Define each role with `define_subagent` using the full text of `.agents/agents/<role>.md`
plus the role's adapter rules below, then launch with `invoke_subagent`:

| Role | `EnableWriteTools` | `EnableSubagentTools` | `EnableMCPTools` | `Workspace` | Notes |
| --- | --- | --- | --- | --- | --- |
| `planner` | `true` | `false` | `false` | `"inherit"` | Prompt-restricted: never edit files; needs `run_command` for `mementic` and `git show`/`log` |
| `spec-lead` | `true` | `true` | `true` | `"share"` | Runs in its own shared-repo working copy (`WT`); children inherit `WT` |
| `implementer` | `true` | `false` | `false` | `"inherit"` | Inherits `spec-lead`'s `WT`; never commits, pushes, or writes mementic decisions |
| `reviewer` | `true` | `false` | `false` | `"inherit"` | Prompt-restricted: never edit files; needs `run_command` for independent `mementic` + gates (`spec-lead` verifies `git status --short` before/after) |
| `integrator` | `true` | `true` | `true` | `"share"` | `Workspace: "share"` isolates throwaway trial merges; clean up via `manage_subagents(Action="kill")` after check mode |

- **Exploration:** Use the built-in `research` subagent wherever canonical docs mention a
  read-only exploration subagent (`explore` / `research`).
- **Handles & fix rounds:** Track each child's `conversationId` returned by `invoke_subagent`
  and use `send_message` for fix rounds or follow-ups. Never poll or sleep; rely on reactive
  wakeup.
- **No user prompts during autonomous runs:** `spec-lead`, `planner`, `implementer`,
  `reviewer`, and `integrator` must never call `ask_question`.

## GitHub MCP Bindings

Invoke GitHub operations via `call_mcp_tool(ServerName="github", ToolName="<name>", Arguments={...})`
after checking the tool schema in `<appDataDir>/mcp/github/<name>.json`:

- `create_pull_request` (`spec-lead` only)
- `update_pull_request`, `list_pull_requests`, `pull_request_read`, `add_issue_comment` (`integrator` / `orchestrator`)
- Never call `merge_pull_request`.

## Local Python / Mementic Commands

In Linux sandboxes using `.venv-linux`, run project gates and mementic via
`.venv-linux/bin/<tool>` or `UV_PROJECT_ENVIRONMENT=.venv-linux uv run --no-sync <tool>`.
Always run `mementic` from `MAIN` (the primary repo root holding `.mementic/graph.db`).
