# Project: mementic

This is a Python project.

## Agent Conventions & Orchestration

- Project rules live in `.agents/rules/` (`python-style.md`, `testing.md`, `libraries.md`, `project-conventions.md`).
- Autonomous spec delivery (`/ship`, `/integrate`, and the `orchestrator`/`spec-lead`/`planner`/`implementer`/`reviewer`/`integrator` roles) lives in `.agents/agents/` and `.agents/commands/`.
- When running in Antigravity (`agy`), apply `.agent/rules/agy-adapters.md` for subagent definitions, workspace isolation, GitHub MCP bindings, and Linux `.venv-linux` commands.

<!-- mementic:start -->
## Mementic: Required Workflow

Architectural rules live in Git-tracked `.mementic/rules/`. Run `mementic`
directly from any directory in the repo; `--scope` paths are relative to the
store root owning `.mementic/`. Always use the `mementic` CLI to modify the
rules store; never edit `.mementic/` files manually (reading is allowed).

1. **Required: Query first.** Before reading code, making design decisions, or
   discussing codebase architecture, run `mementic query -c <topic>`. Re-query
   whenever moving to a new area or topic, or after context compaction.
2. **Required: Check before done.** Follow active rules and rejected
   alternatives. Before reporting a code change done, run `mementic check -c`
   (or `mementic check --base <ref> -c` for committed branch work); it lists
   live rules for the diff and does not statically verify code.
3. **Propose durable rules only.** Never write rules inline. Propose an entry
   only for durable architectural invariants or rejected alternatives a skilled
   developer might re-propose; skip slice-level choices, local refactors, and
   linter/type-checker rules. Check `mementic history` before re-proposing a
   retired rule, then propose exact text, why, and optional scope at task end
   via a brief Approve/Skip prompt, or list it in the final summary
   without blocking in autonomous runs. Modify the store via the `mementic` CLI
   only after approval or an explicit user request, and pass optional
   `--scope` / `-e PATH` only for file- or directory-scoped rules:
   - Active invariant: `mementic add "<statement>" --why "..."`
   - Ruled-out approach: `mementic reject "<proposal>" --why "..." --instead "..."`
     (use `mementic reject`, not `mementic add "Never ..."`)
   - Retire rule: `mementic deprecate <id>`

If `mementic` fails, report the error and fall back to targeted reads.
<!-- mementic:end -->
