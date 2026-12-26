# Project: mementic

This is a Python project.

## Agent Conventions & Orchestration

- Project rules live in `.agents/rules/` (`python-style.md`, `testing.md`, `libraries.md`, `project-conventions.md`).
- Autonomous spec delivery (`/ship`, `/integrate`, and the `orchestrator`/`spec-lead`/`planner`/`implementer`/`reviewer`/`integrator` roles) lives in `.agents/agents/` and `.agents/commands/`.
- When running in Antigravity (`agy`), apply `.agent/rules/agy-adapters.md` for subagent definitions, workspace isolation, GitHub MCP bindings, and Linux `.venv-linux` commands.

<!-- mementic:start -->
## Mementic: Required Workflow

Rules live in Git-tracked `.mementic/rules/`. Run `mementic` from any repo
directory; never edit `.mementic/` files manually (reading is allowed).

1. **Required: Query first.** Before reading code, designing, or discussing
   architecture, run `mementic query -c <topic>`. Re-query on topic switches
   or after context compaction.
2. **Required: Check before done.** Follow active rules and rejected
   alternatives. Before reporting a code change done, run `mementic check -c`
   (or `mementic check --base <ref> -c` for committed branch work); it lists
   live rules for the diff and does not statically verify code.
3. **Propose durable rules only.** Never write rules inline. Proactively
   propose only essential, abstract, single-principle architectural invariants
   or rejected alternatives (no code internals like function/constant names,
   refactors, or lint rules). Check `mementic history` first, then propose
   exact text, why, and optional scope at task end (Approve/Skip, or list
   without blocking in autonomous runs). Mutate the store only after approval;
   pass optional `--scope` / `-e PATH` only for file/directory rules:
   - Active invariant: `mementic add "<statement>" --why "..."`
   - Ruled-out approach: `mementic reject "<proposal>" --why "..." --instead "..."`
     (use `mementic reject`, not `mementic add "Never ..."`)
   - Retire rule: `mementic deprecate <id>`

If `mementic` fails, report the error and fall back to targeted reads.
<!-- mementic:end -->
