# Project: mementic

This is a Python project.

## Agent Conventions & Orchestration

- Project rules live in `.agents/rules/` (`python-style.md`, `testing.md`, `libraries.md`, `project-conventions.md`).
- Autonomous spec delivery (`/ship`, `/integrate`, and the `orchestrator`/`spec-lead`/`planner`/`implementer`/`reviewer`/`integrator` roles) lives in `.agents/agents/` and `.agents/commands/`.
- When running in Antigravity (`agy`), apply `.agent/rules/agy-adapters.md` for subagent definitions, workspace isolation, GitHub MCP bindings, and Linux `.venv-linux` commands.

<!-- mementic:start -->
## Mementic Memory (HARD CONSTRAINT — ALWAYS ACTIVE)

This project keeps its architectural rules in a local graph (`.mementic/`).
Run every mementic command from the directory that contains `.mementic`; if
your CWD is a subdirectory, `cd` to that directory first. Entity paths are
relative to it: `src/auth.py` in a single-repo project,
or `repo-a/src/auth.py` from a multi-repo workspace root.

These steps apply to code work — reading, searching, editing, or making
architectural claims. Messages that trigger none of those (acknowledgements,
ops commands, meta discussion) need no query.

1. **Query.** Before the first file read, search, or code decision of a task,
   run `mementic query keywords -c <5-8 narrow terms>` (retry as
   `uv run mementic <command>` if `mementic` is not on PATH). Re-query when
   the task shifts to a new module, domain, or file area; after recording an
   entry; and after context compaction. For multi-topic requests, run one
   focused query per sub-task. Echo the `[mementic: ...]` summary line
   verbatim in your response — it is the auditable trace of what mementic
   contributed.
2. **File gate.** Before editing a file, run `mementic query file <path> -c`
   for that path. Exploration reads of one task area may use at most one
   `mementic query files <path...> -c` batch; locating files with grep/glob
   needs no query and reading content without a query is not allowed. `-c` is
   `--compact`; pass file paths, `:line` and `:symbol` suffixes are discarded.
3. **Validate.** Do not write code that violates an active constraint. Cite
   every entity you apply or reject as `[mementic: <id>]`. Before you report a
   change done, run `mementic check --base origin/main` (or the branch's base
   ref): it lists the live rules the diff touches, and does not verify the
   change.
4. **Record inline.** When you make a decision or establish a rule, run
   `mementic add decision TITLE -r "..."` or
   `mementic add constraint DESC -e PATH` immediately — no gate. Deprecate
   superseded rules with `mementic deprecate ID... -r "reason"`. Before
   re-adding content, check `mementic history <id>` — tombstones carry
   reasons and successor chains.

The pack replaces reading ADRs, specs, and instruction files wholesale; it
does not replace reading the code you are about to edit. If mementic fails,
state the error, fall back to targeted reads (grep first), and report it.
Re-query at task boundaries and after graph writes: constraints change
between sessions, and an earlier pack may be stale.
<!-- mementic:end -->
