# Antigravity (`agy`) Adapter for `.agents/`

Canonical rules (`.agents/rules/`), skills (`.agents/skills/`), roles (`.agents/agents/`),
and commands (`.agents/commands/`) are harness-agnostic. When executing them in `agy`, apply
these concrete bindings:

## Subagent Definitions & Workspaces

Define each role with `define_subagent` using the full text of `.agents/agents/<role>.md`
plus the role's adapter rules below, then launch with `invoke_subagent`:

| Role | `Model` | `EnableWriteTools` | `EnableSubagentTools` | `EnableMCPTools` | `Workspace` | Notes |
| --- | --- | --- | --- | --- | --- | --- |
| `planner` | `"flash"` | `true` | `false` | `false` | `"inherit"` | Prompt-restricted: never edit files; needs `run_command` for read-only `git show`/`log` and repo inspection |
| `spec-lead` | `"flash"` | `true` | `true` | `true` | `"share"` | Runs in its own shared-repo working copy (`WT`); children inherit `WT` |
| `implementer` | `"inherit"` | `true` | `false` | `false` | `"inherit"` | Inherits `spec-lead`'s `WT`; reused across all slices of one spec via `send_message`; never commits or pushes |
| `reviewer` | `"inherit"` | `true` | `false` | `false` | `"inherit"` | Prompt-restricted: never edit files; runs once per spec in `final` mode (reused via `send_message` for fix re-checks); trusts `spec-lead`'s verified gate output instead of re-running full gates |
| `integrator` | `"flash"` | `true` | `true` | `true` | `"share"` | Only launched when >= 2 parallel/unstacked lanes exist; `Workspace: "share"` isolates throwaway trial merges; clean up via `manage_subagents(Action="kill")` after check mode |

- **Exploration:** Use the built-in `research` subagent wherever canonical docs mention a
  read-only exploration subagent (`explore` / `research`).
- **Handles & fix rounds:** Track each child's `conversationId` returned by `invoke_subagent`
  and use `send_message` for fix rounds or follow-ups. Never poll or sleep; rely on reactive
  wakeup.
- **No user prompts during autonomous runs:** `spec-lead`, `planner`, `implementer`,
  `reviewer`, and `integrator` must never call `ask_question`.
- **Worktree retention:** Keep `spec-lead` subagents alive until after `integrator` finishes
  (and for follow-up fixes); calling `manage_subagents(Action="kill")` deletes a
  `Workspace: "share"` worktree.

## GitHub MCP Bindings

Invoke GitHub operations via `call_mcp_tool(ServerName="github", ToolName="<name>", Arguments={...})`
after checking the tool schema in `<appDataDir>/mcp/github/<name>.json`:

- `create_pull_request` (`spec-lead` only)
- `update_pull_request`, `list_pull_requests`, `pull_request_read`, `add_issue_comment` (`integrator` / `orchestrator`)
- Never call `merge_pull_request`.

## Local Python & Worktree Commands

In Linux sandboxes using `.venv-linux` (`UV_PROJECT_ENVIRONMENT` is not persisted across
shell sessions, and `Workspace: "share"` worktrees start without a virtualenv):

- **In a `Workspace: "share"` worktree (`WT`):** during Phase 0 (`spec-lead` / `integrator`),
  create the worktree's virtualenv with `UV_PROJECT_ENVIRONMENT=.venv-linux uv sync`
  (not bare `uv sync`). Then run all project gates and `mementic` commands in `WT` via
  `.venv-linux/bin/<tool>` or `UV_PROJECT_ENVIRONMENT=.venv-linux uv run --no-sync <tool>`
  (`pytest`, `ruff`, `mypy`, `mementic`).
