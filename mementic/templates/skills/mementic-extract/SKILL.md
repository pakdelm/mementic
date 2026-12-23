---
name: mementic-extract
description: Seed a Mementic memory graph (.mementic/graph.db) from repository ADRs, specs, architecture docs, and non-obvious code invariants with human review.
---
<!-- managed by mementic skill install; local edits are overwritten -->

# Mementic Extract

Seed a repository's local Mementic graph (`.mementic/graph.db`) with lean,
high-signal architectural decisions and constraints using the Mementic CLI.

## 1. Preflight

1. Run every command from the directory that owns `.mementic/` (if your current
   working directory is a subdirectory, `cd` to the project root first).
2. Check graph state with `mementic status`. If no graph exists yet, initialize
   one first with `mementic init`.
3. If the graph already has entries, inspect live entries before proposing new
   ones so you do not create duplicates:
   - Small or medium graph (<= 50 entries): run
     `mementic list decisions -n 0 -c` and
     `mementic list constraints -n 0 -c`.
   - Larger graph (> 50 entries): run `mementic query -c <topic>` for each
     candidate topic.

## 2. Prioritized discovery

Inspect repository sources in strict priority order:

1. **ADRs and architecture/design docs first** (for example `docs/adr/`,
   `ARCHITECTURE.md`, design docs).
2. **Active specs and project or agent rule files second** (for example active
   specs, `.agents/rules/`, `CONTRIBUTING.md`, `AGENTS.md`).
3. **Non-obvious codebase invariants last** — read code only for invariants not
   captured in docs. Skip rules already enforced by linters, formatters, or type
   checkers (ruff, eslint, mypy, prettier, etc.).

## 3. Curation & scoping rules

- **Pathless by default:** Keep decisions and repo-wide constraints pathless by
  default. Pass `-e` / `--entity <file-or-dir>` only when a constraint genuinely
  applies to a specific subsystem, directory, or file.
- **Rejected alternatives vs. superseded history:** Record rejected alternatives
  inside the live decision's `--rationale` (`-r`) so they stay visible in
  `mementic query -c`. Use `mementic add decision` followed by
  `mementic deprecate <old-id> --reason "..." --replaced-by <live-id>` **only**
  for genuinely superseded historical ADRs, specs, or previously adopted
  decisions.
- **Decision linking & entry budget:** Link constraints backed by a decision via
  `-d` / `--decision-id <decision-id>` so `mementic check --decisions` surfaces
  the enforcing decision. Keep the initial pass focused and high-signal: target
  roughly 10–25 total entries, and keep global normative (`MUST`/`MUST NOT`)
  constraints lean (roughly 5–15) so `mementic check` stays comfortably below
  `CHECK_GLOBAL_LIMIT`.

## 4. Human approval gate

Before running any write commands, present a compact review table grouped into
three sections with source file citations for every row:

- **Decisions:** proposed title, rationale summary (including rejected
  alternatives), and source citation.
- **Constraints:** proposed rule, scope (`global` vs `-e <path>`),
  `-d <decision-id>` link if any, and source citation.
- **Superseded entries:** retired historical decision, deprecation reason,
  `--replaced-by <live-id>`, and source citation.

Wait for the user to approve, edit, or prune the list before writing anything,
unless the user explicitly requested non-interactive or autonomous seeding.

## 5. Write & verify

Execute writes in strict dependency order so decision and successor references
always resolve:

1. Add live decisions first:
   `mementic add decision "<title>" --rationale "..."` (or `-r "..."`, plus
   optional `-e <path>`).
2. Add constraints next:
   `mementic add constraint "<description>"` (with optional `-d <decision-id>`
   and optional `-e <path>`).
3. Add any genuinely superseded historical decisions and immediately retire
   them:
   `mementic add decision "<old-title>" --rationale "..."` followed by
   `mementic deprecate <old-id> --reason "..." --replaced-by <live-id>`.

Finish by running `mementic status` and summarizing the resulting counts
(decisions and constraints, plus any deprecations you recorded).
