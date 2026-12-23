# Mementic

[![CI](https://github.com/pakdelm/mementic/actions/workflows/ci.yml/badge.svg?branch=main)](https://github.com/pakdelm/mementic/actions/workflows/ci.yml)
[![Release](https://img.shields.io/github/v/release/pakdelm/mementic)](https://github.com/pakdelm/mementic/releases)
[![Python 3.11+](https://img.shields.io/badge/python-3.11%2B-blue)](https://www.python.org/downloads/)
[![License: Apache-2.0](https://img.shields.io/github/license/pakdelm/mementic)](LICENSE)

**Declarative architectural memory for AI coding agents.**

AI coding agents start every session from scratch, re-reading the same ADRs
and docs, burning tokens, and still breaking rules your project already agreed
on.

Mementic fixes that with a local CLI and SQLite store (`.mementic/graph.db`)
where you and your agents record two things:

- **Decisions:** what the project chose and *why* (`--rationale`).
- **Constraints:** rules the code must follow, either repo-wide or tied to
  specific files and folders (`--entity`).

`mementic init` adds a short instruction block to `AGENTS.md`. Before starting
a task, your agent asks Mementic which rules apply; before wrapping up, it runs
`mementic check` against `git diff` to see active constraints for the changed
files alongside repo-wide rules.

![mementic demo](scripts/demo/terminal.gif)

> **Beta:** The core workflow (`init`, `add`, `query`, `check`, `deprecate`,
> `history`, `list`, `log`, `status`) is in daily use across `AGENTS.md`-aware
> coding agents, but the project is still evolving before `1.0`.

## Key features

- **Less wasted context, fewer repeated reads:** Agents ask a question and get
  back only the rules that apply to the task instead of burning tokens
  re-reading entire docs and ADR folders every session.
- **Rules that stay scoped to the right code:** Define repo-wide principles or
  tie rules to specific files and folders, so agents see the right constraints
  whenever they touch that area.
- **A safety net before every commit:** Check your `git diff` against active
  rules before wrapping up, catching forgotten constraints before they reach
  code review.
- **Decisions that evolve instead of going stale:** Retire outdated rules with
  a reason and a successor, trace why things changed, and down-rank rules whose
  referenced files no longer exist.
- **Auditable agent behavior:** Compact output keeps context tight while
  echoing exactly which rules Mementic supplied, so you can see what guided
  your agent's work.
- **Private and zero-setup:** Everything lives in one local SQLite file. No
  cloud service, no API keys, no telemetry, and no config files to maintain.

## How mementic differs

Most tools that claim to remember your project watch what the agent did and
summarize it. That gives you a picture of past behavior, not a record of what
the project decided or why.

Mementic stores the decisions themselves. When an agent asks what rules apply to
a task, the answer comes from what the project wrote down:

- Decisions carry a required `--rationale`; constraints carry a description and
  an optional `--decision-id` link (`enforced_by`) to the decision behind them.
- Nothing is inferred behind your back. The only way in is
  `mementic add decision` or `mementic add constraint`.
- The graph is a local SQLite file on disk. No external service, no credentials,
  no telemetry.

## Install

```bash
uv tool install git+https://github.com/pakdelm/mementic.git
```

That installs the `mementic` binary (requires Python 3.11+). Upgrade later with
`uv tool upgrade mementic`. Distribution is git-only (no PyPI package), with
prebuilt wheels and sdists attached to each [GitHub Release](https://github.com/pakdelm/mementic/releases).

## Quick start

```bash
cd ~/dev/my-project

# 1. Create an empty graph at .mementic/graph.db (idempotent)
mementic init

# 2. Record decisions and constraints (repo-wide by default, or scoped with --entity)
mementic add decision "Idempotency keys" \
  --rationale "Avoid double billing" \
  --entity src/payments.py

mementic add constraint "Never log raw payment payloads" \
  --entity src/payments.py

# 3. Before a task, ask what rules apply (natural-language question or keywords)
mementic query "how do payments avoid double billing?"
#    or compact agent output:
mementic query -c "how do payments avoid double billing?"

# 4. After editing src/payments.py, check which live rules apply to your git diff
git diff --stat
mementic check

# 5. Retire outdated rules with a reason and successor, then trace the chain
mementic add constraint "Redact PII from payment logs" \
  --entity src/payments.py
mementic deprecate never-log \
  --reason "Use shared redaction helper" \
  --replaced-by redact-pii
mementic history never-log
```

`mementic init` also writes an enforcement section into `AGENTS.md` (creating
the file if needed and replacing only the `<!-- mementic:start -->` …
`<!-- mementic:end -->` block on re-runs). In a Git work tree, it adds
`.mementic/` to `.gitignore` so the local graph stays uncommitted.

Adding the same title twice is safe: near-identical content (80% word overlap)
is skipped; materially different content deprecates the old entry and records
the new one atomically.

## Agent setup

`mementic init` syncs the enforcement section into `AGENTS.md`. Any agent that
reads `AGENTS.md` picks it up automatically; for other tools, copy the block
into that agent's instruction file.

Core commands agents use:

| Action | Command |
|---|---|
| Load context before a task | `mementic query -c <topic or question>` |
| Check rules for one file | `mementic query file <path> [-c]` |
| Check rules for several files | `mementic query files <path...> [-c]` |
| Record a decision | `mementic add decision TITLE --rationale "..." [--entity PATH]` |
| Record a constraint | `mementic add constraint DESC [--entity PATH] [--decision-id ID]` |
| Deprecate outdated rules | `mementic deprecate ID... --reason "..." [--replaced-by ID]` |
| Trace a rule's replacement chain | `mementic history <id>` |
| List rules for the current diff | `mementic check [--base REF] [--decisions]` |

`--entity` (`-e`) accepts a file or directory path and can be repeated. Omit it
for repo-wide rules (retrieved via `mementic query` and listed by
`mementic check` alongside path-bound matches, newest first, capped at 25);
pass it to bind rules to specific files or ancestor directories for
`mementic check` and for `mementic query file` / `query files` (which only
return path-bound rules). `--rationale` (`-r`) is required on `add decision`
(on `deprecate`, `-r` is `--reason`).

`mementic query`, `query file`, and `query files` accept `-c`/`--compact` for
plain text: the `[mementic: ...]` summary line plus the undecorated pack text
with no Rich panel.

### Onboarding skill

To seed a graph on an existing repository from its ADRs, specs, architecture
docs, and code invariants, install the bundled `mementic-extract` skill
(opt-in; `mementic init` never installs skills, and `mementic skill` does not
require or create `.mementic/` or `AGENTS.md`):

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
before running `mementic add` or `mementic deprecate`.

### The enforcement contract (summary)

This is a shortened copy of what `mementic init` writes into `AGENTS.md` (see
[mementic/templates/enforcement.md](mementic/templates/enforcement.md) for the
verbatim template):

```markdown
## Mementic Memory (HARD CONSTRAINT)

This project keeps its architectural rules in a local graph (`.mementic/`).
Run every mementic command from the directory that contains `.mementic`; if
your CWD is a subdirectory, `cd` to that directory first. Entity paths are
relative to it: `src/auth.py` in a single-repo project,
or `repo-a/src/auth.py` from a multi-repo workspace root.

These steps apply to code work: reading, searching, editing, or making
architectural claims. Messages that trigger none of those (acknowledgements,
ops commands, meta discussion) need no query.

1. **Query.** Before the first file read, search, or code decision of a task,
   run `mementic query -c <topic or question>`. Re-query when the task shifts
   to a new module, domain, or file area, after recording an entry, and after
   context compaction. Echo the `[mementic: ...]` summary line verbatim; it is
   the auditable trace of what mementic contributed.
2. **Validate & check.** Do not write code that violates an active constraint;
   cite every entity you apply or reject as `[mementic: <id>]`. Before
   reporting a change done, run `mementic check --base origin/main` (or the
   branch's base ref).
3. **Record inline.** Run `mementic add decision TITLE -r "..."` or
   `mementic add constraint DESC` immediately, with no gate (pass optional
   `--entity` / `-e PATH` only for file- or directory-scoped rules). Deprecate
   superseded rules with `mementic deprecate ID... -r "reason"`. Check
   `mementic history <id>` before re-adding retired rules.
```

## Working directory & multi-repo workspaces

The graph belongs to the directory where you ran `mementic init`. Run `mementic`
from that directory. There is no environment variable to override the scope,
and subdirectories or child repositories have no graph until initialized.

In a workspace with multiple repositories, initialize each repository and run
`mementic` from the repository that owns the file. Paths are not routed across
graphs:

```sh
cd ~/dev/workspace/repo-a
mementic init
mementic add constraint "Never log raw payment payloads" --entity src/payments.py
mementic query file src/payments.py
```

Passing a path owned by another repository's graph is refused with the exact
command to run:

```text
mementic query file ../repo-b/x.py
Error: ../repo-b/x.py belongs to the graph at ../repo-b.
Run: cd ../repo-b; mementic query file x.py
```

Repositories that receive the enforcement block another way (a parent folder, a
shared instruction file, or a hand-maintained `AGENTS.md`) can run
`mementic init --graph-only` to create the graph and update `.gitignore` without
touching `AGENTS.md`.

`mementic query file --prefix src` returns every rule bound under that prefix
(anchored at the start of the stored path, not a substring search or glob).

## Docker Sandboxes (`sbx`)

The v3 mixin in [docker/sbx-mementic/](docker/sbx-mementic/) installs the CLI
into a sandbox workload. The kit image is not published; the committed kit
directory is self-contained and installs the pinned public release tag archive
directly, with no staging step required. Pass that directory from your mementic
checkout as `--kit` and run `sbx` from the repository that owns the graph:

```sh
sbx run docker.io/docker/sbx-kit-shell:1.0.0 \
  --kit /path/to/mementic/docker/sbx-mementic --name mementic
mementic init
```

See [docker/sbx-mementic/README.md](docker/sbx-mementic/README.md) for details.
Use direct mode (not `--clone`, which breaks graph persistence). The workload
must provide `python3` (Docker's default agent templates do; `*-minimal`
variants may not). On Windows, the guest path appears under `/c/...`.

## CLI reference

| Command | What it does |
|---|---|
| `mementic --version` (`-V`) | Print the installed package version and exit |
| `mementic init [--graph-only]` | Create `.mementic/graph.db` when missing (idempotent), sync `.gitignore` in Git repos, and sync `AGENTS.md` unless `--graph-only` is set |
| `mementic query [-c/--compact] <topic or question>` | Ranked context pack via FTS5 BM25 search (`query keywords` and `query search` remain as hidden aliases) |
| `mementic query file <path> [--prefix] [-c/--compact]` | Live constraints and decisions for a file (exact path and ancestor-directory match by default) |
| `mementic query files <path...> [-c/--compact]` | Merged live constraints and decisions for several files in a single store open (exact + ancestor-directory match) |
| `mementic query stats` | Store statistics |
| `mementic add decision <title> --rationale TEXT [--entity PATH]` | Record a decision (duplicates and material updates resolved automatically) |
| `mementic add constraint <desc> [--entity PATH] [-d/--decision-id ID]` | Record a constraint (duplicates resolved automatically); `--decision-id` accepts an exact slug or unique prefix (min 3 chars) |
| `mementic deprecate <id...> [--reason REASON] [--replaced-by ID]` | Deprecate rules with optional successor links; IDs accept exact slugs or unique prefixes (min 3 chars) |
| `mementic history [id] [-n/--n N] [--offset N] [-c/--compact]` | Deprecation records (default 20; `-n 0` = all; `--offset` to page; `-c` for TSV); with an ID (exact slug or unique prefix), follow its replacement chain |
| `mementic check [--base REF] [--decisions]` | Live rules for `git diff`: path-bound matches for changed files plus repo-wide global rules (newest first, capped at 25; informational, exits 0 on matches); `--base REF` diffs against the merge-base with `REF` |
| `mementic list [decisions\|constraints\|entities] [-n/--n N] [--offset N] [-c/--compact]` | List entries newest-first (default 20; `-n 0` = all; `--offset` to page; `-c` for TSV) |
| `mementic log [-n/--n N] [--offset N] [-c/--compact]` | Recent audit log entries (default 20; `-n 0` = all; `--offset` to page; `-c` for TSV) |
| `mementic status` | Health checklist for the local graph and setup |
| `mementic skill install [--dir/-d PATH]` | Install or update bundled agent skills into `<dir>/<name>/SKILL.md` (default `.agents/skills`; supports `~` expansion; no graph required) |
| `mementic skill show [NAME]` | Print the raw `SKILL.md` of a bundled skill to stdout (default `mementic-extract`; no graph required) |

**CLI conventions:**

- **Subcommand disambiguation:** For a single-word query matching a `query`
  subcommand (`file`, `files`, `stats`, `keywords`, `search`), prefix it with
  `--` (e.g., `mementic query -- search`). Multi-word queries such as
  `mementic query "file permissions"` route to search automatically.
- **Paging & compact TSV:** Browsing commands (`list`, `history`, `log`) page
  newest-first with `-n`/`--n` (`0` = all) and `--offset`, emit a next-page
  footer when truncated, render full untruncated slugs in Rich tables, and
  support `-c`/`--compact` for plain tab-separated output.
- **Short slug prefixes:** Commands taking rule IDs (`deprecate`,
  `deprecate --replaced-by`, `history`, `add constraint --decision-id`) resolve
  an exact slug or a case-insensitive unique prefix (minimum 3 characters),
  exiting 1 without writing if ambiguous.

## Storage

Everything lives in one SQLite file at `.mementic/graph.db`, schema v5
(`PRAGMA user_version = 5`). Five flat tables, no ORM:

| Table | Holds |
|---|---|
| `decisions` | `id`, `title`, `rationale`, `created_at` |
| `constraints` | `id`, `description`, `enforced_by` (FK to `decisions`), `created_at` |
| `entry_paths` | One row per entry and file/directory association |
| `deprecations` | Tombstones: `reason`, optional `replaced_by` successor, timestamp |
| `audit_log` | Every graph mutation |

There is no status column. An entry is retired when a `deprecations` row for it
is newer than its `created_at`, so re-adding a slug brings it back cleanly.
Liveness is computed at query time with no background cleanup scan.

## Limitations

- **Starts empty:** `mementic init` scans nothing; the graph builds up as you
  and your agents record decisions and constraints while working.
- **Local and single-user:** The graph lives in `.mementic/graph.db` on your
  machine; there is no built-in sync or team sharing yet.
- **Agent integration relies on instruction adherence:** `mementic init` wires
  `AGENTS.md`; tools that ignore `AGENTS.md` need the enforcement block copied
  into their own instruction file.

## Contributing

See [CONTRIBUTING.md](CONTRIBUTING.md). PRs are welcome: tests (run in parallel
with `pytest-xdist`), lint, formatting, and `mypy` must be clean, and no CLA or
DCO sign-off is required.

## License

Apache 2.0. See [LICENSE](LICENSE).
