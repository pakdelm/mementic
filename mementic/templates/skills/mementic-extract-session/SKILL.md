---
name: mementic-extract-session
description: Manually extract durable architectural rules, rejected alternatives, and rule deprecations from the current open session into .mementic/rules/ with human approval.
---
<!-- managed by mementic skill install; local edits are overwritten -->

# Mementic Extract (Session)

Curate durable architectural rules, rejected alternatives, and rule
deprecations from the current open session into `.mementic/rules/` using the
Mementic CLI.

## 1. Preflight

1. Commands can be run from any directory inside the repository (Mementic
   discovers `.mementic/rules/` up to the enclosing `.git` root).
2. Check store state with `mementic status`. If no `.mementic/rules/` store
   exists, stop immediately and tell the user to run `mementic init` from the
   repository root first — do not auto-initialize or modify any files.
3. Inspect existing active and archived entries before proposing anything so you
   surface duplicates or previously archived decisions explicitly:
   - Small or medium store (<= 50 rules): run `mementic list -n 0 -c`.
   - Larger store (> 50 rules): run `mementic query -c <topic>` for each
     candidate topic.
   - Archived history: run `mementic history -c` to verify whether a candidate
     was already ruled out or previously deprecated.

## 2. Strict curation & noise filter

Extract **0 to 5** high-signal durable proposals from the current conversation:

- **Keep only:**
  - Abstract, single-principle architectural invariants (`mementic add`).
  - Ruled-out approaches that a skilled developer might re-propose
    (`mementic reject` with `--why` and optional `--instead`).
  - Existing active rules explicitly reversed or superseded during this session
    (`mementic deprecate <id> --reason "..."`).
- **Pathless by default:** Keep repo-wide rules pathless by default. Pass
  `--scope` / `-s <file-or-dir>` only when a rule genuinely applies to a
  specific subsystem, directory, or file.
- **Exclude:** one-off bugfixes, refactor steps, function/constant/internal
  implementation details, linter/formatter/type-checker rules (ruff, eslint,
  mypy, prettier, etc.), temporary TODOs, and anything already covered by an
  existing rule.
- **Zero-candidate exit:** If nothing in the session meets this bar, never
  force filler proposals. Report exactly:
  `No durable architectural rules or rejected alternatives found in this session.`
  and perform zero writes.

## 3. Mandatory human approval gate

Before running any write commands, always present a compact review table
grouped into three sections with brief session rationale/context for each row:

- **Active rules (`rule`):** proposed statement, `--why` rationale, scope
  (`global` vs `--scope <path>`), and session context.
- **Rejected alternatives (`rejected`):** rejected proposal, `--why` rationale,
  optional `--instead` alternative, scope (`global` vs `--scope <path>`), and
  session context.
- **Deprecations (`deprecate`):** existing rule `<id>`, deprecation
  `--reason`, and session context.

Always wait for explicit user **Approve / Edit / Skip** confirmation before
executing any CLI write commands.

## 4. Write & verify

Execute approved writes via the CLI (never edit `.mementic/` files directly):

1. Add approved active rules:
   `mementic add "<statement>" --why "..."` (with optional `--scope` /
   `-s <path>`).
2. Add approved rejected alternatives:
   `mementic reject "<proposal>" --why "..."` (with optional `--instead "..."`
   and optional `--scope` / `-s <path>`).
3. Deprecate approved superseded rules:
   `mementic deprecate <id> --reason "..."`.

Finish by running `mementic status` and summarizing the resulting counts.
