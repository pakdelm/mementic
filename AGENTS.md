# Project: mementic

This is a Python project.

## Agent Conventions & Orchestration

- Project rules live in `.agents/rules/` (`python-style.md`, `testing.md`, `libraries.md`, `project-conventions.md`).
- Autonomous spec delivery (`/ship`, `/integrate`, and the `orchestrator`/`spec-lead`/`planner`/`implementer`/`reviewer`/`integrator` roles) lives in `.agents/agents/` and `.agents/commands/`.
- When running in Antigravity (`agy`), apply `.agent/rules/agy-adapters.md` for subagent definitions, workspace isolation, GitHub MCP bindings, and Linux `.venv-linux` commands.

<!-- mementic:start -->
## Mementic Memory

Architectural rules live in Git-tracked `.mementic/rules/`. Run `mementic` or
`uv run mementic` from the directory owning `.mementic/`; `--scope` paths are
relative to it. Skip Mementic for non-code messages such as meta discussion, ops,
or acks.

1. **Query once.** Before the first file read, search, or code decision of a
   code task, run `mementic query -c <topic>`. Re-query only on an unrelated
   domain switch or after context compaction.
2. **Validate & check.** Follow active rules and rejected alternatives. Before
   reporting a code change done, run `mementic check --base origin/main` or the
   branch's base ref; it lists live rules touched by the diff and does not verify code.
3. **Propose durable rules only.** Never write rules inline. Propose an entry
   only for durable architectural invariants or rejected alternatives a skilled
   developer might re-propose; skip slice-level choices, local refactors, and
   linter/type-checker rules. Check `mementic history` before re-proposing a
   retired rule, then propose the exact text, why, and optional scope at task
   end via a brief Approve/Skip prompt, or list it in the final summary
   without blocking in autonomous runs. Run `mementic add`, `mementic reject`,
   or `mementic deprecate` only after approval or an explicit user request; pass
   optional `--scope` / `-e PATH` only for file- or directory-scoped rules.

If `mementic` fails, report the error and fall back to targeted reads.
<!-- mementic:end -->
