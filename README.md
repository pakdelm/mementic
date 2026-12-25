# Mementic

[![CI](https://github.com/pakdelm/mementic/actions/workflows/ci.yml/badge.svg?branch=main)](https://github.com/pakdelm/mementic/actions/workflows/ci.yml)
[![Release](https://img.shields.io/github/v/release/pakdelm/mementic)](https://github.com/pakdelm/mementic/releases)
[![Python 3.11+](https://img.shields.io/badge/python-3.11%2B-blue)](https://www.python.org/downloads/)
[![License: Apache-2.0](https://img.shields.io/github/license/pakdelm/mementic)](LICENSE)

**Declarative architectural memory for AI coding agents.**

AI coding agents start every session from scratch, re-reading the same ADRs
and docs, burning tokens, and still breaking rules your project already agreed
on.

Mementic fixes that with a local CLI and a Git-tracked plain-text rules store
(`.mementic/rules/*.md`) where you and your agents record one unified model
(`Rule`) with two kinds:

- **Active rules (`kind: rule`):** architectural invariants the code must
  follow, with a required `--why` rationale and optional file or directory
  `--scope`.
- **Rejected alternatives (`kind: rejected`):** approaches the project
  explicitly ruled out, with a required `--why` rationale, optional
  `--instead` alternative, and optional `--scope`.

`mementic init` adds a short instruction block to `AGENTS.md` (or another harness
file via `--target PATH`, such as `CLAUDE.md` or `.cursor/rules/mementic.mdc`).
Before starting a task, your agent asks Mementic which rules apply; before
wrapping up, it runs `mementic check -c` against `git diff` to see active rules
and rejected alternatives for the changed files alongside repo-wide rules.

![mementic demo](scripts/demo/terminal.gif)

> **Beta:** The core workflow (`init`, `add`, `reject`, `query`, `check`,
> `deprecate`, `history`, `list`, `status`, `skill`) is in daily use across
> `AGENTS.md`-aware coding agents, but the project is still evolving before
> `1.0`.

## Key features

- **Less wasted context, fewer repeated reads:** Agents ask a question and get
  back only the rules and rejected alternatives that apply to the task instead
  of burning tokens re-reading entire docs and ADR folders every session.
- **Git-native plain-text storage:** Every rule is a readable Markdown file
  with YAML frontmatter in `.mementic/rules/<slug>.md`, reviewable in pull
  requests, diffable in Git, and shared automatically across branches,
  worktrees, and teammates.
- **Rules that stay scoped to the right code:** Define repo-wide principles or
  tie rules to specific files and folders with `--scope` (`-e`), so agents see
  the right rules whenever they touch that area.
- **A safety net before every commit:** Check your `git diff` against active
  rules before wrapping up, catching forgotten invariants before they reach
  code review.
- **Rules that evolve cleanly:** Retire outdated rules to `.mementic/archive/`
  with `mementic deprecate`, inspect retired history with `mementic history`,
  and automatically down-rank rules whose scoped paths no longer exist.
- **Auditable agent behavior:** Compact output keeps context tight while
  echoing exactly which rules Mementic supplied, so you can see what guided
  your agent's work.
- **Private and zero-setup:** Everything lives in plain Markdown files in your
  repository. No cloud service, no API keys, no telemetry, and no background
  daemon.

## How mementic differs

Most tools that claim to remember your project watch what the agent did and
summarize it. That gives you a picture of past behavior, not a record of what
the project decided or why.

Mementic stores the rules themselves. When an agent asks what rules apply to a
task, the answer comes from what the project wrote down:

- Every active rule (`mementic add`) and rejected alternative
  (`mementic reject`) carries a required `--why` rationale; rejected entries
  can also record `--instead`.
- Nothing is inferred behind your back. Rules enter only through
  `mementic add`, `mementic reject`, or direct Markdown edits in
  `.mementic/rules/`.
- The store is plain text on disk, tracked in Git alongside your code. No
  external service, no credentials, no telemetry.

**Why not just `AGENTS.md` or `.claude/rules/`?** Hand-maintained instruction
files mix prose across harnesses and silently accumulate stale advice, whereas
Mementic keeps one vendor- and CI-agnostic store in `.mementic/rules/` synced
via `mementic init --target`. Every active rule and first-class
`kind: rejected` negative-space entry requires a `Why` rationale (and optional
`--instead`), giving agents both what to follow and what not to re-propose.
Built-in lifecycle commands (`mementic deprecate`, `mementic history`),
stale-scope warnings in `mementic status`, and diff-time `mementic check -c`
keep rules verifiable as the codebase evolves.

## Install

```bash
uv tool install git+https://github.com/pakdelm/mementic.git
```

Or with `pipx`: `pipx install git+https://github.com/pakdelm/mementic.git`.

That installs the `mementic` binary (requires Python 3.11+). Upgrade later with
`uv tool upgrade mementic`. Distribution is git-only (no PyPI package), with
prebuilt wheels and sdists attached to each [GitHub Release](https://github.com/pakdelm/mementic/releases).

## Quick start

Browse [Mementic's own rules store](.mementic/rules/) for real active and
rejected examples.

```bash
cd ~/dev/my-project

# 1. Create .mementic/rules/ and sync AGENTS.md (or pass --target CLAUDE.md)
mementic init

# 2. Record active rules and rejected alternatives (repo-wide by default, or scoped with --scope)
mementic add "Require idempotency keys on charge endpoints" \
  --why "Avoid double billing on client retries" \
  --scope src/payments.py

mementic reject "Log raw payment payloads for debugging" \
  --why "Exposes cardholder PII in application logs" \
  --instead "Log redacted transaction IDs via the shared helper" \
  --scope src/payments.py

# 3. Before a task, ask what rules apply (natural-language question or keywords)
mementic query "how do payments avoid double billing?"
#    or compact agent output:
mementic query -c "how do payments avoid double billing?"

# 4. After editing src/payments.py, check which live rules apply to your git diff
git diff --stat
mementic check -c

# 5. Retire outdated rules into .mementic/archive/ and inspect history
mementic deprecate require-idempotency-keys-on-charge \
  --reason "Replaced by gateway-managed deduplication"
mementic history
```

`mementic init` also writes an enforcement section into `AGENTS.md` (or the file
passed to `--target PATH`, creating parent directories and the file if needed
and replacing only the `<!-- mementic:start -->` ... `<!-- mementic:end -->`
block on re-runs). It does not modify `.gitignore`, and warns if `.gitignore`
still ignores `.mementic/`, because `.mementic/rules/` is intended to be
committed to Git.

Adding a duplicate slug fails cleanly rather than overwriting an existing rule
(including slugs already archived in `.mementic/archive/`). Edit the Markdown
file directly to update an active rule, or pass `--id <slug>` to choose a
distinct slug.

## Agent setup

`mementic init` syncs the enforcement section into `AGENTS.md` by default, or
into another harness instruction file with `--target PATH` (for example,
`mementic init --target CLAUDE.md` or
`mementic init --target .cursor/rules/mementic.mdc`, creating missing parent
directories automatically). Any agent that reads the target file picks it up
automatically.

Core commands agents use:

| Action | Command |
|---|---|
| Load context before a task | `mementic query -c <topic or question>` |
| Check rules for one file | `mementic query file <path> [-c]` |
| Check rules for several files | `mementic query files <path...> [-c]` |
| Record an active rule | `mementic add STATEMENT --why "..." [--scope PATH] [--id SLUG]` |
| Record a rejected alternative | `mementic reject PROPOSAL --why "..." [--instead "..."] [--scope PATH] [--id SLUG]` |
| Deprecate outdated rules | `mementic deprecate ID... [--reason "..."]` |
| List active or archived rules | `mementic list [--kind rule\|rejected] [--archived] [-c]` |
| Inspect archived rules, or one active/archived slug | `mementic history [slug] [-c]` |
| List rules for the current diff | `mementic check [--base REF] [-c]` |

`--scope` (`-e`) accepts a file or directory path and can be repeated. Omit it
for repo-wide rules (retrieved via `mementic query` and listed by
`mementic check` alongside path-bound matches, newest first, capped at 25);
pass it to bind rules to specific files or ancestor directories for
`mementic check` and for `mementic query file` / `query files` (which only
return path-bound rules). `--why` is required on both `mementic add` and
`mementic reject`; on `mementic deprecate`, `-r` is `--reason`.

`mementic query`, `query file`, `query files`, and `mementic check` accept
`-c`/`--compact` for plain text without Rich panels.

### Onboarding skill

To seed a rules store on an existing repository from its ADRs, specs,
architecture docs, and code invariants, install the bundled `mementic-extract`
skill (opt-in; `mementic init` never installs skills, and `mementic skill` does
not require or create `.mementic/` or `AGENTS.md`):

```bash
# Project-local (default: .agents/skills)
mementic skill install
mementic skill install -d .claude/skills

# User-level / global harness directories (~ is expanded)
mementic skill install -d ~/.claude/skills
mementic skill install -d ~/.config/opencode/skills
mementic skill install -d ~/.agents/skills

# Inspect or pipe the raw SKILL.md without writing files
mementic skill show
mementic skill show mementic-extract
```

`mementic skill install [--dir PATH]` (`-d`) writes
`<dir>/mementic-extract/SKILL.md` idempotently while leaving sibling skills and
extra files untouched. `mementic skill show [NAME]` prints the raw `SKILL.md`
to stdout (default `mementic-extract`). The skill guides your agent through
preflight checks, prioritized discovery, curation, and a human approval gate
before running `mementic add`, `mementic reject`, or `mementic deprecate`.

### The enforcement contract (summary)

This is a copy of what `mementic init` writes into `AGENTS.md` (or the file
passed to `--target PATH`; see
[mementic/templates/enforcement.md](mementic/templates/enforcement.md) for the
verbatim template):

```markdown
## Mementic (Required on Code Tasks)

Architectural rules live in Git-tracked `.mementic/rules/`. Run `mementic`
directly from any directory in the repo; `--scope` paths are relative to the
store root owning `.mementic/`. Skip Mementic for non-code messages such as
meta discussion, ops, or acks.

1. **Required: Query once.** Before the first code read, search, or decision of
   a code task, run `mementic query -c <topic>`. Re-query only on an unrelated
   domain switch or after context compaction.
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
   without blocking in autonomous runs. Run commands only after approval or an
   explicit user request, and pass optional `--scope` / `-e PATH` only for
   file- or directory-scoped rules:
   - Active invariant: `mementic add "<statement>" --why "..."`
   - Ruled-out approach: `mementic reject "<proposal>" --why "..." --instead "..."`
     (use `mementic reject`, not `mementic add "Never ..."`)
   - Retire rule: `mementic deprecate <id>`

If `mementic` fails, report the error and fall back to targeted reads.
```

## Working directory & multi-repo workspaces

Inside a Git repository (including linked worktrees with a `.git` file),
`mementic` walks upward from your current working directory to find the nearest
`.mementic/rules/` store and stops at the enclosing `.git` boundary. Outside a
Git repository, resolution stays strictly CWD-local. There is no environment
variable to override the store location, and `mementic init` always initializes
`.mementic/rules/` in the current working directory without walking upward so
nested packages or child repositories can keep their own stores.

Relative CLI path arguments (`--scope`, `mementic query file`, `mementic query
files`) resolve from your current working directory and are normalized relative
to the store root, so running `mementic add ... --scope handler.py` inside
`packages/api/` records `packages/api/handler.py`.

In a workspace with multiple repositories, initialize each repository and run
`mementic` from inside the repository that owns the file. Walking never crosses
a `.git` boundary, and paths are never routed across stores:

```sh
cd ~/dev/workspace/repo-a
mementic init
mementic add "Never log raw payment payloads" --why "Protects cardholder PII" --scope src/payments.py
mementic query file src/payments.py
```

Passing a path owned by another repository's store is refused with the exact
command to run:

```text
mementic query file ../repo-b/x.py
Error: ../repo-b/x.py belongs to the rules store at ../repo-b.
Run: cd ../repo-b; mementic query file x.py
```

Repositories that receive the enforcement block another way (a parent folder, a
shared instruction file, or a hand-maintained `AGENTS.md`) can run
`mementic init --rules-only` to create `.mementic/rules/` without touching
`AGENTS.md`.

`mementic query file --prefix src` returns every rule bound under that prefix
(anchored at the start of the stored path, not a substring search or glob).

## CLI reference

| Command | What it does |
|---|---|
| `mementic --version` (`-V`) | Print the installed package version and exit |
| `mementic init [--rules-only] [--target PATH]` | Create `.mementic/rules/` when missing (idempotent), warn if `.gitignore` ignores `.mementic/`, and sync `AGENTS.md` (or `--target PATH`, creating missing parent directories; mutually exclusive with `--rules-only`) |
| `mementic query [-c/--compact] <topic or question>` | Ranked context pack via in-memory FTS5 BM25 search over active rules and rejected alternatives |
| `mementic query file <path> [--prefix] [-c/--compact]` | Active rules and rejected alternatives for a file (exact path and ancestor-directory match by default) |
| `mementic query files <path...> [-c/--compact]` | Merged active rules and rejected alternatives for several files (exact + ancestor-directory match) |
| `mementic query stats` | Rules store statistics (active rules, rejected alternatives, scoped paths, archived count) |
| `mementic add <statement> --why TEXT [--scope/-e PATH] [--id SLUG]` | Record an active architectural rule in `.mementic/rules/<slug>.md` |
| `mementic reject <proposal> --why TEXT [--instead TEXT] [--scope/-e PATH] [--id SLUG]` | Record a rejected alternative in `.mementic/rules/<slug>.md` |
| `mementic deprecate <id...> [-r/--reason REASON]` | Move one or more active rules from `.mementic/rules/` to `.mementic/archive/` with optional reason; IDs accept exact slugs or unique prefixes (min 3 chars) |
| `mementic history [slug] [-n/--limit N] [-o/--offset N] [-c/--compact]` | List archived rules from `.mementic/archive/` (default 20; `-n 0` = all; `-o`/`--offset` to page; `-c` for TSV), or inspect one active or archived rule by exact slug or unique prefix |
| `mementic check [--base REF] [-c/--compact]` | Live rules for `git diff`: path-bound matches for changed files plus repo-wide global rules (newest first, capped at 25; informational, exits 0 on matches); `--base REF` diffs against the merge-base with `REF`; `-c` emits compact plain text |
| `mementic list [--kind rule\|rejected] [--archived] [-n/--limit N] [-o/--offset N] [-c/--compact]` | List active (or `--archived`) rules newest-first (default 20; `-n 0` = all; `-o`/`--offset` to page; `-c` for TSV) |
| `mementic status` | Health checklist for `.mementic/rules/`, rule frontmatter validity, active scope liveness, `.gitignore`, and `AGENTS.md` / `CLAUDE.md` enforcement markers |
| `mementic skill install [--dir/-d PATH]` | Install or update bundled agent skills into `<dir>/<name>/SKILL.md` (default `.agents/skills`; supports `~` expansion; no store required) |
| `mementic skill show [NAME]` | Print the raw `SKILL.md` of a bundled skill to stdout (default `mementic-extract`; no store required) |

**CLI conventions:**

- **Subcommand disambiguation:** For a single-word query matching a `query`
  subcommand (`file`, `files`, `stats`), prefix it with `--` (e.g.,
  `mementic query -- stats`). Multi-word queries such as
  `mementic query "file permissions"` route to search automatically.
- **Paging & compact TSV:** Browsing commands (`list`, `history`) page
  newest-first with `-n`/`--limit` (`0` = all) and `-o`/`--offset`, emit a next-page
  footer when truncated, render full untruncated slugs in Rich tables, and
  support `-c`/`--compact` for plain tab-separated output.
- **Short slug prefixes:** Commands taking rule IDs (`deprecate`, `history`)
  resolve an exact slug or a case-insensitive unique prefix (minimum 3
  characters), exiting 1 without writing if ambiguous.

## Storage

Rules live as plain-text Markdown files with YAML frontmatter in Git-tracked
directories:

| Directory | Holds |
|---|---|
| `.mementic/rules/<slug>.md` | Active architectural rules (`kind: rule`) and rejected alternatives (`kind: rejected`) |
| `.mementic/archive/<slug>.md` | Deprecated rules moved by `mementic deprecate`, with `deprecated_at` and optional `deprecated_reason` in frontmatter |

Rule IDs are derived from the filename stem (`<slug>.md`) rather than stored in
frontmatter, and liveness is derived from the directory (`.mementic/rules/` vs
`.mementic/archive/`). Each file uses YAML frontmatter starting with
`mementic: "0.1"`, followed by `kind`, `created_at` (`"YYYY-MM-DD"`), optional
`scope`, and archive-only `deprecated_at`/`deprecated_reason`,
then the plain-text rule statement (no `# ` heading), `## Why`, and optional
`## Instead`:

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

`mementic query` builds a transient in-memory SQLite FTS5 index (Porter
stemming + BM25 ranking) directly from `.mementic/rules/*.md` on demand, with
no persistent database file on disk.

## Limitations

- **Starts empty:** `mementic init` scans nothing; the rules store builds up as
  you and your agents record rules while working (or seed it with the optional
  `mementic-extract` skill).
- **Informational `check`:** `mementic check -c` surfaces live rules touched by
  the diff for you and your agent to review; it does not statically verify code
  or fail CI on matches.
- **Agent integration relies on instruction adherence:** `mementic init` wires
  `AGENTS.md` by default (or any target file via `mementic init --target PATH`,
  such as `CLAUDE.md` or `.cursor/rules/mementic.mdc`); `mementic status`
  auto-detects `AGENTS.md` and `CLAUDE.md` and warns without failing on custom
  targets.

<details>
<summary><strong>Docker Sandboxes (<code>sbx</code>)</strong></summary>

The v3 mixin in [docker/sbx-mementic/](docker/sbx-mementic/) installs the CLI
into a sandbox workload. The kit image is not published; the committed kit
directory is self-contained and installs the pinned public release tag archive
directly, with no staging step required. Pass that directory from your mementic
checkout as `--kit` and run `sbx` from the repository that owns the rules
store:

```sh
sbx run docker.io/docker/sbx-kit-shell:1.0.0 \
  --kit /path/to/mementic/docker/sbx-mementic --name mementic
mementic init
```

See [docker/sbx-mementic/README.md](docker/sbx-mementic/README.md) for details.
Use direct mode (not `--clone`, which breaks workspace persistence). The
workload must provide `python3` (Docker's default agent templates do;
`*-minimal` variants may not). On Windows, the guest path appears under
`/c/...`.

</details>

## Testing v0.6?

We would love feedback in [GitHub Issues](https://github.com/pakdelm/mementic/issues) or [GitHub Discussions](https://github.com/pakdelm/mementic/discussions) on three things:
whether your agents follow the `mementic query -c` and `mementic check -c` workflow consistently,
how high the signal-to-noise ratio of `mementic-extract` is on your repository,
and where rules were missed or surfaced at the wrong time.

## Contributing

See [CONTRIBUTING.md](CONTRIBUTING.md). PRs are welcome: tests (run in parallel
with `pytest-xdist`), lint, formatting, and `mypy` must be clean, and no CLA or
DCO sign-off is required.

## License

Apache 2.0. See [LICENSE](LICENSE).
