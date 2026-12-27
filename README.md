# Mementic

[![CI](https://github.com/pakdelm/mementic/actions/workflows/ci.yml/badge.svg?branch=main)](https://github.com/pakdelm/mementic/actions/workflows/ci.yml)
[![Release](https://img.shields.io/github/v/release/pakdelm/mementic)](https://github.com/pakdelm/mementic/releases)
[![Python 3.11+](https://img.shields.io/badge/python-3.11%2B-blue)](https://www.python.org/downloads/)
[![License: Apache-2.0](https://img.shields.io/github/license/pakdelm/mementic)](LICENSE)

**Git-tracked architectural rules and rejected alternatives for AI coding agents.**

Agents query Mementic before coding (`mementic query -c`) and check their diff before finishing (`mementic check -c`). Rules live as plain Markdown in `.mementic/rules/` with no daemon, no cloud, and no API keys, working with any CLI-capable agent.

![mementic demo](scripts/demo/terminal.gif)

## Quick start

### Install

```bash
uv tool install git+https://github.com/pakdelm/mementic.git
```

Requires Python 3.11+. Upgrade with `uv tool upgrade mementic`. Prebuilt wheels are attached to [GitHub Releases](https://github.com/pakdelm/mementic/releases).

### Usage

```bash
# 1. Create .mementic/rules/ and sync AGENTS.md (or --target CLAUDE.md)
mementic init

# 2. Add an architectural rule and a rejected alternative
mementic add "Require idempotency keys" --why "Avoid double billing" --scope src/payments.py
mementic reject "Log raw payloads" --why "Exposes PII" --instead "Log redacted IDs"

# 3. Query before coding, check before committing
mementic query -c "avoid double billing"
mementic check -c
```

See [Mementic's own rules store](.mementic/rules/) for real examples.

## Why Mementic

- **Plain Markdown in Git:** Rules live in `.mementic/rules/<slug>.md` (archived in `.mementic/archive/`), making them PR-reviewable, diffable, and shared across branches and worktrees.
- **Active rules + rejected alternatives:** Record both invariants (`add`) and ruled-out approaches (`reject` with `--instead`) so agents stop re-proposing dead ends.
- **Harness-agnostic:** One store works across Claude Code, Codex, Cursor, and any CLI-capable agent via `mementic init --target PATH`.
- **Fast & local:** In-memory SQLite FTS5 search with zero setup, no background service, and no telemetry.

## Commands

| Command | Purpose |
|---|---|
| `mementic init [--target PATH] [--rules-only]` | Create `.mementic/rules/` and sync the enforcement block into `AGENTS.md` (or `--target PATH`) |
| `mementic add STATEMENT --why TEXT [--scope/-s PATH] [--id SLUG]` | Add an active rule (repo-wide by default, or scoped with `--scope`/`-s`) |
| `mementic reject PROPOSAL --why TEXT [--instead TEXT] [--scope/-s PATH]` | Record a rejected alternative |
| `mementic query [-c] <topic or question>` | Ranked search across active rules and rejected alternatives |
| `mementic query file <path> [--prefix] [-c]` | Rules scoped to a file or its ancestor directories (`query files` for multiple) |
| `mementic check [--base REF] [-c]` | Informational listing of scoped + global rules for `git diff` (exits `0` on matches) |
| `mementic deprecate <id...> [-r REASON]` | Move rule(s) to `.mementic/archive/` (accepts unique 3+ char slug prefixes) |
| `mementic list [--kind rule\|rejected] [--archived] [-c]` | List rules newest-first (`-n 0` for all, `-o` offset) |
| `mementic history [slug] [-c]` | List archived rules or inspect one rule by slug/prefix |
| `mementic status` | Health check for rules, scopes, `.gitignore`, and `AGENTS.md`/`CLAUDE.md` markers |
| `mementic skill install [-d PATH]` / `skill list` / `skill show NAME` | Opt-in install all bundled skills, list names, or print raw `SKILL.md` (no store needed) |

> Pass `-c`/`--compact` on `query`, `check`, `list`, and `history` for plain agent-friendly output. Prefix single-word queries matching a subcommand with `--` (e.g., `mementic query -- stats`).

## Skills (optional)

Install bundled agent skills on demand (`mementic init` never installs skills):

- **`mementic-extract-repo`:** Seed a repository's rules store from ADRs, specs, architecture docs, and non-obvious code invariants with human review.
- **`mementic-extract-session`:** Curate 0 to 5 durable rules, rejected alternatives, or rule deprecations from the current open session with mandatory human approval.
- **`mementic-verify`:** Audit repository diffs (code, specs, or mixed) or explicit plans/specs against `.mementic/rules/` with a concise, strictly read-only Compliance Report.

```bash
mementic skill install                           # install all bundled skills to .agents/skills
mementic skill install -d ~/.claude/skills       # supports ~ expansion
mementic skill list                              # list available bundled skill names
mementic skill show mementic-extract-repo        # print raw SKILL.md without writing
mementic skill show mementic-verify              # print mementic-verify SKILL.md
```

Example `mementic-verify` Compliance Report (`PASS` omits empty sections and ends with a single-line `mementic-extract-session` hint):

```text
FAIL — 14 rules checked | 1 violation | 1 revived rejected idea | 3 files audited

Violations:
- #read-commands-side-effect-free (mementic/cli/query.py:42): Writes cache state during a read command (Why: keeping read paths side-effect free ensures safe execution in read-only checkouts and CI). Fix: remove the disk write from query.

Revived Rejected Ideas:
- #no-persistent-sqlite-cache (mementic/store.py:88): Why: persistent caches add binary drift and invalidation bugs. Instead: use transient :memory: FTS5 directly from .mementic/rules/*.md.
```

### The enforcement contract (summary)

`mementic init` syncs this block into `AGENTS.md` (or `--target PATH`; see [mementic/templates/enforcement.md](mementic/templates/enforcement.md)):

```markdown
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
   pass optional `--scope` / `-s PATH` only for file/directory rules:
   - Active invariant: `mementic add "<statement>" --why "..."`
   - Ruled-out approach: `mementic reject "<proposal>" --why "..." --instead "..."`
     (use `mementic reject`, not `mementic add "Never ..."`)
   - Retire rule: `mementic deprecate <id>`

If `mementic` fails, report the error and fall back to targeted reads.
```

## Storage & workspaces

Each rule is a Markdown file in `.mementic/rules/<slug>.md` (ID = filename stem, status = directory):

```markdown
---
mementic: "0.1"
kind: rule
created_at: "2026-04-12"
scope:
- src/payments.py
---
Require idempotency keys on charge endpoints

## Why
Avoid double billing on client retries.
```

- **Git-bounded discovery:** Commands walk up from CWD to the nearest `.mementic/rules/` and stop at `.git` (including worktrees). Outside Git and during `mementic init`, resolution stays CWD-local.
- **CWD-relative paths:** `--scope` and `query file` resolve from CWD and refuse paths owned by a foreign store.
- **Limitations:** Starts empty (seed via `mementic-extract-repo`, `mementic-extract-session`, or as you work); `mementic check` is informational (does not statically verify code); enforcement relies on agent instruction adherence.

<details>
<summary><strong>Docker Sandboxes (<code>sbx</code>)</strong></summary>

The v3 mixin in [docker/sbx-mementic/](docker/sbx-mementic/) installs the pinned release tag into a sandbox workload (see [docker/sbx-mementic/README.md](docker/sbx-mementic/README.md)):

```sh
sbx run docker.io/docker/sbx-kit-shell:1.0.0 \
  --kit /path/to/mementic/docker/sbx-mementic --name mementic
mementic init
```

</details>

## Contributing & License

PRs are welcome; see [CONTRIBUTING.md](CONTRIBUTING.md). Licensed under [Apache 2.0](LICENSE).
