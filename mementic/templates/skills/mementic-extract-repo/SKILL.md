---
name: mementic-extract-repo
description: Seed a Mementic rules store (.mementic/rules/) from repository ADRs, specs, architecture docs, and non-obvious code invariants with human review.
---
<!-- managed by mementic skill install; local edits are overwritten -->

# Mementic Extract (Repo)

Seed a repository's Git-tracked Mementic rules store (`.mementic/rules/`) with
lean, high-signal architectural rules and rejected alternatives using the
Mementic CLI.

## 1. Preflight

1. Commands can be run from any directory inside the repository (Mementic
   discovers `.mementic/rules/` up to the enclosing `.git` root).
2. Check store state with `mementic status`. If no rules store exists yet,
   initialize one from the repository root with `mementic init`.
3. If the store already has entries, inspect live entries before proposing new
   ones so you do not create duplicates:
   - Small or medium store (<= 50 rules): run `mementic list -n 0 -c`.
   - Larger store (> 50 rules): run `mementic query -c <topic>` for each
     candidate topic.

## 2. Prioritized discovery

Inspect repository sources in strict priority order:

1. **ADRs and architecture/design docs first** (for example `docs/adr/`,
   `ARCHITECTURE.md`, design docs).
2. **Active specs and project or agent rule files second** (for example active
   specs, `.agents/rules/`, `CONTRIBUTING.md`, `AGENTS.md`).
3. **Non-obvious codebase invariants last:** read code only for invariants not
   captured in docs. Skip rules already enforced by linters, formatters, or type
   checkers (ruff, eslint, mypy, prettier, etc.).

## 3. Curation & scoping rules

- **Pathless by default:** Keep repo-wide rules pathless by default. Pass
  `--scope` / `-s <file-or-dir>` only when a rule genuinely applies to a
  specific subsystem, directory, or file.
- **Active rules vs. rejected alternatives:** Record durable architectural
  invariants with `mementic add` (`kind: rule`). Record rejected approaches that
  a skilled developer might re-propose with `mementic reject` (`kind: rejected`,
  with optional `--instead`), so they stay visible in `mementic query -c` and
  `mementic check`.
- **Archived history:** Use `mementic add` followed by
  `mementic deprecate <id> --reason "..."` **only** for genuinely retired
  historical ADRs, specs, or previously adopted rules that belong in
  `.mementic/archive/`.
- **Entry budget:** Keep the initial pass focused and high-signal: target
  roughly 10 to 25 total rules, and keep repo-wide global rules lean (roughly
  5 to 15) so `mementic check` stays comfortably below `CHECK_GLOBAL_LIMIT`.

## 4. Human approval gate

Before running any write commands, present a compact review table grouped into
three sections with source file citations for every row:

- **Active rules (`rule`):** proposed statement, `--why` rationale, scope
  (`global` vs `--scope <path>`), and source citation.
- **Rejected alternatives (`rejected`):** rejected proposal, `--why` rationale,
  optional `--instead` alternative, scope (`global` vs `--scope <path>`), and
  source citation.
- **Archived entries:** retired historical rule, deprecation `--reason`, and
  source citation.

Wait for the user to approve, edit, or prune the list before writing anything,
unless the user explicitly requested non-interactive or autonomous seeding.

## 5. Write & verify

Execute writes in order:

1. Add active rules:
   `mementic add "<statement>" --why "..."` (with optional `--scope` /
   `-s <path>`).
2. Add rejected alternatives:
   `mementic reject "<proposal>" --why "..."` (with optional `--instead "..."`
   and optional `--scope` / `-s <path>`).
3. Add any genuinely retired historical rules and immediately archive them:
   `mementic add "<old-statement>" --why "..."` followed by
   `mementic deprecate <old-id> --reason "..."`.

Finish by running `mementic status` and summarizing the resulting counts
(active rules, rejected alternatives, and archived entries).
