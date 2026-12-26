# Changelog

All notable changes to this project will be documented in this file.

The format is based on [Keep a Changelog](https://keepachangelog.com/en/1.1.0/),
and this project adheres to [Semantic Versioning](https://semver.org/spec/v2.0.0.html).

## [Unreleased]

### Added

- Spec 42: `mementic init --graph-only` creates the graph and, in a Git
  work tree, syncs `.gitignore` without touching AGENTS.md.
- Spec 45: `mementic check [--decisions]` lists the live rules bound to the files changed in `git diff` (staged and working-tree changes, renames on both the old and new path, deletions, and directory bindings). It is informational: it lists matches, says that it does not verify the change, exits 0 when rules match, and has no `--exit-code` gate. `--base REF` diffs the working tree against the merge-base with REF, so work committed on the branch is listed too; and the AGENTS.md enforcement block now tells agents to run `mementic check --base <base ref>` before reporting a change done (step 3, so the block keeps its four steps).
- Spec 47: `deprecate --replaced-by` links retired rules to their successors in history and query search.
- Spec 48: `mementic query files <path...> [-c/--compact] [--max-tokens N]` returns one merged pack of live constraints and decisions in a single store open, and the enforcement contract standardizes on `-c` with a single-batch exploration allowance.
- Spec 51: unified `mementic query [-c/--compact] [--json] <topic or question>` command powered by transient SQLite FTS5 BM25 search with Porter stemming and column weights, replacing `query keywords` and `query search` (kept as hidden aliases).
- Spec 55: consistent `-n`/`--n` (`0` = all) and `--offset` paging with next-page footers, pipeable `-c`/`--compact` TSV output across `list`, `history`, and `log`, and case-insensitive unique slug-prefix resolution (minimum 3 characters) for `deprecate`, `--replaced-by`, `history`, and `add constraint --decision-id`.
- Spec 67: bundled `mementic-extract` onboarding skill (`SKILL.md`) delivered opt-in via lazy-loaded `mementic skill install [--dir/-d PATH]` (default `.agents/skills`, `~` expansion, atomic CRLF-preserving sync without requiring `.mementic/` or `AGENTS.md`) and `mementic skill show [NAME]` (raw stdout output).

### Changed

- Spec 42: entity paths owned by another repository's graph are refused with
  an error naming the owning graph and the command to run.
- Spec 51: context packs rank results via FTS5 BM25 without the 3-item per-section floor, filtering weak hits via a 0.25 relative BM25 score cutoff, include decision titles in pack output, and the enforcement template, `AGENTS.md`, and `README.md` standardize on `mementic query -c <topic or question>`.
- Spec 50: constraints are now pathless (repo-wide) by default (matching decisions) with optional file or directory `--entity` scopes, `mementic query file` and `query files` unify ancestor-directory matching with `mementic check`, and `enforcement.md`, `AGENTS.md`, and `README.md` drop the mandatory `query file` gate in favor of a 3-step workflow while keeping `query file`/`query files` as optional commands.
- Spec 55: `list`, `history`, and `log` no longer ellipsize slugs or successor IDs in Rich tables; human `mementic query` folds slug/successor columns, shows full `Rationale` on decisions, and drops the `Match` snippet column; and ambiguous slug prefixes exit 1 with matching candidates before opening a write transaction.
- Spec 58: stop silently dropping live entries with missing `--entity` paths from `mementic query -c`, `mementic query --json`, and `mementic query keywords` (reversing Spec 50/51 dead-path filtering), returning all matching live entries and annotating absent displayed paths with `(missing)` in text packs.
- Spec 60: `mementic query --help` documents free-text usage and `-c`/`--compact`, and `mementic query file` / `query files` truncate long `bound:` path lists (the `(matched: ...)` suffix stays complete).
- Spec 59: down-rank stale entries with missing paths in `mementic query` context packs (graduated path-liveness scaling for decisions, all-missing-only demotion for constraints) and prefix compact decision lines with `[YYYY-MM-DD]` UTC dates.
- Spec 64: keyword context packs (`mementic query -c` and `mementic query keywords`) omit the redundant `## Architectural Context for:` header line, while keeping the `[mementic: ...]` summary line, Rich panel titles, and recency-fallback `## Architectural Context` heading unchanged.
- Spec 66: `mementic check` now lists live pathless (repo-wide) constraints newest-first (capped at 25 with an overflow note) after path-bound matches when `git diff` has changed files, renames the `"Changed files"` column to `"Scope"` (`"global"` for pathless rows), and updates panel copy and help text accordingly.
- Spec 70: tightened the `AGENTS.md` enforcement template (`mementic/templates/enforcement.md`, `<= 28` lines) and `README.md` to eliminate response boilerplate (removing mandatory `[mementic: ...]` echoes, inline `[mementic: <id>]` citations, and the `HARD CONSTRAINT` heading), narrow `mementic query -c` cadence to once per task plus unrelated domain switches or context compaction, and replace un-gated inline graph writes (`Record inline`) with a human-gated constitution proposal workflow (`Propose durable rules only`).
- Spec 71: replaced the gitignored SQLite `.mementic/graph.db` store and `Decision`/`Constraint` model with Git-tracked plain-text Markdown rules under `.mementic/rules/<slug>.md` and `.mementic/archive/<slug>.md` backed by a unified `Rule` (`kind: rule | rejected`) model and transient `:memory:` FTS5 search (breaking `v0.6.0`: `mementic add`, `mementic reject`, flat `mementic list`, `mementic deprecate` without `--replaced-by`, `mementic init --rules-only` without mutating `.gitignore`, `PyYAML>=6.0`, standalone `scripts/migrate_graph_db.py`, and retirement of `mementic log`, `check --decisions`, and `query keywords`/`search`).
- Spec 73: Git-bounded subdirectory store discovery with CWD-relative CLI path resolution (`mementic init` stays CWD-local), untracked non-ignored files and 0-commit repos in `mementic check`, compact `-c`/`--compact` output for `mementic check`, and stale `--scope` `[WARN]` checks in `mementic status`.
- Spec 74: multi-harness `mementic init --target PATH` (mutually exclusive with `--rules-only`, creating missing parent directories), `mementic status` auto-detection for `AGENTS.md` and `CLAUDE.md` (`[WARN]` with exit 0 when absent), tightened `<= 35`-line `enforcement.md` (`## Mementic: Required Workflow`, `mementic check -c`, explicit `add` vs `reject`), README onboarding polish, and 4 seeded `kind: rejected` dogfood entries.

### Deprecated

- Spec 51: legacy keyword-ranking exports in `mementic/context/ranking.py` (`MIN_SHOWN_PER_SECTION` — now `0` — `document_frequencies`, `idf_weights`, and `rank_keyword_section`) remain exported for `0.5.x` backward compatibility and are deprecated.

### Removed

- Spec 62: `--json` output flag from `mementic query`, `mementic query keywords`, and `mementic query file`, along with `format_context_pack_json` and `format_file_history_json` from `mementic.context`, standardizing agent and script output on `-c`/`--compact`.
- Spec 63: `--max-tokens` flag from `mementic query`, `mementic query keywords`, `mementic query file`, and `mementic query files`, along with `split_pack_budget` from `mementic.context`, while keeping internal default token budgets.

## [0.6.2] - 2026-12-26

- Merge pull request #49 from pakdelm/chore/refresh-dogfood-rules-v061

## [0.6.1] - 2026-12-26

- Merge pull request #47 from pakdelm/spec/74-multi-harness-init-enforcement-and-onboarding
- Merge pull request #46 from pakdelm/spec/73-core-cli-ergonomics-and-compact-check
- Merge pull request #45 from pakdelm/chore/optimize-ship-loop-tokens
- Merge pull request #44 from pakdelm/chore/refresh-dogfood-rules-v060

## [0.6.0] - 2026-12-24

- **Breaking change:** Replaced the SQLite `.mementic/graph.db` store and `Decision`/`Constraint` model with Git-tracked plain-text Markdown files under `.mementic/rules/` and `.mementic/archive/` using a unified `Rule` (`rule` / `rejected`) model (migrate existing stores with `scripts/migrate_graph_db.py`).
- **Rule file format contract (`mementic: "0.1"`):** Introduced the versioned Markdown + YAML frontmatter schema (`mementic: "0.1"`, `kind`, `created_at`, optional `scope`/`check`, and archive-only `deprecated_at`/`deprecated_reason`) with plain-text statement, `## Why`, and optional `## Instead` sections; unsupported versions fail loudly with an upgrade prompt.
- Merge pull request #42 from pakdelm/spec/71-git-native-plain-text-rules-store

## [0.5.10] - 2026-12-23

- Merge pull request #40 from pakdelm/spec/70-enforcement-noise-reduction
- Merge pull request #39 from pakdelm/spec/68-harness-hygiene

## [0.5.9] - 2026-12-23

- Merge pull request #36 from pakdelm/spec/67-mementic-extract-skill
- Merge pull request #35 from pakdelm/spec/66-diff-aware-check-and-skill
- Merge pull request #37 from pakdelm/docs/rework-readme-and-demo

## [0.5.8] - 2026-12-23

- Merge pull request #33 from pakdelm/spec/64-compact-pack-token-efficiency
- Merge pull request #32 from pakdelm/spec/59-query-staleness-ranking-and-dates
- Merge pull request #31 from pakdelm/spec/60-query-help-and-compact-bound-paths
- Merge pull request #29 from pakdelm/spec/63-retire-max-tokens-flag
- Merge pull request #28 from pakdelm/spec/62-retire-json-query-output

## [0.5.7] - 2026-12-13

- Merge pull request #26 from pakdelm/spec/55-cli-browsing-short-ids-and-search
- Merge branch 'main' into spec/55-cli-browsing-short-ids-and-search
- Merge pull request #25 from pakdelm/spec/58-remove-dead-path-filtering-from-query

## [0.5.6] - 2026-12-13

- Merge pull request #23 from pakdelm/spec/50-scoped-directory-glob-global-bindings

## [0.5.5] - 2026-12-13

- Merge pull request #21 from pakdelm/feat/skill
- Merge pull request #20 from pakdelm/spec/51-keyword-relevance-filtering
- Merge pull request #19 from pakdelm/fix/agy-agent-tools-and-models
- Merge pull request #18 from pakdelm/fix/agy-orchestrator-discovery
- Merge pull request #17 from pakdelm/refactor/harness-agnostic-agents

## [0.5.4] - 2026-11-27

- Merge pull request #15 from pakdelm/spec/48-batched-file-queries-standalone

## [0.5.3] - 2026-11-26

- Merge pull request #10 from pakdelm/spec/47-deprecation-successor-link
- Merge remote-tracking branch 'origin/main' into spec/47-deprecation-successor-link
- Merge pull request #9 from pakdelm/spec/45-diff-time-rule-check
- Merge remote-tracking branch 'origin/main' into spec/45-diff-time-rule-check
- Merge pull request #8 from pakdelm/spec/42-foreign-graph-path-guard
- Merge pull request #7 from pakdelm/feat/spec-orchestration-agents

## [0.5.2] - 2026-10-31

### Added

- **Tag pushes publish the GitHub Release.** Pushing a `v*` tag runs the
  Release workflow, which verifies the tag, builds the wheel and sdist, and
  creates the GitHub Release from the version's `CHANGELOG.md` section with
  both artifacts attached. Re-running the workflow replaces the assets. No
  local token is required.

## [0.5.1] - 2026-10-30

### Changed

- **sbx kit builds from the public tag archive.** `docker/sbx-mementic/` is a
  standalone build context; the recipe installs the pinned release tag from
  the public repository. Staging is gone: `scripts/kit.py` is replaced by
  `scripts/build_kit.py`, a single build command. Use
  `sbx run ... --kit <checkout>/docker/sbx-mementic`.

## [0.5.0] - 2026-10-28

### Added
- **`mementic --version`** (`-V`) prints the installed package version and
  exits.
- **Compact query output (Spec 33)** — `mementic query keywords` and
  `query file` gain `--compact` (`-c`; echo line plus undecorated pack text, no
  Rich panel); the `[mementic: ...]` summary line is compacted across
  `query keywords`, `query file`, and `query search` (keywords keeps
  shown-of-matched counts as `N of M`; file/search use plain counts;
  `|`-separated terms or path).

### Changed
- **`mementic init` keeps the graph out of Git.** In a Git work tree, `init`
  appends `.mementic/` to `.gitignore` (or prints the exact line when the file
  cannot be written).
- **CLI and context-pack refactor.** `cli.py` is now a `mementic/cli/`
  package with one module per command group; decision and constraint writes
  (including deterministic auto-resolve) live in `mementic/entries.py` as
  `EntryWriter`; context-pack ranking and rendering moved to
  `mementic/context/`; schema constants moved to `mementic/schema.py`.
  `count_tokens` is now `estimate_tokens` to distinguish budget estimation
  from the removed usage metrics. Auto-resolve and the successor write now run
  in one SQLite transaction, so a failed re-add cannot orphan a tombstone.
- **Output noise reduction.** `history` without an ID is capped at 20 records
  (`-n`), `status` renders hints on passing checks (an empty graph is healthy),
  `add` no longer appends `(accepted)`/`(active)`, and `deprecate` prints one
  line per result (`Deprecated x: reason`) with a summary only for multi-ID runs.
- **Consistent CLI language.** `query search` prints a sentence when nothing
  matches, `list entities` marks path liveness, `log` reports shown and total
  records (and `No changes recorded yet.` when empty), and `init` prints
  project-relative paths. Timestamps in `log` and `history` render in UTC and
  are labelled as such.
- **Path liveness fix.** `query file` and `list entities --stale` resolve
  repo-relative paths against the repo root instead of the process CWD.
- **Dead code removed.** Legacy `audit.jsonl` fallback and path helpers,
  `format_memory_context`, `resolve_repo_name`, `timestamp`, `inject.dry_run`,
  and the `scripts/probe_packs.py` context-pack probe harness.
- **Relational storage simplification (Spec 29, schema v5).** Replaced the
  GraphStore hybrid (in-memory NetworkX graph serialized into SQLite payloads,
  full-graph rewrite per change) with a pure relational schema accessed
  through a thin `sqlite3` module (`mementic/store.py`). Decisions and
  constraints are flat tables; file associations live in `entry_paths` rows;
  entry lifecycle moved from cached status columns to a `deprecations`
  tombstone table — liveness is derived at query time, never stored.
  NetworkX dependency removed.
- **New `mementic history [id]` command** — shows deprecation records;
  with an ID it prints the entry's replacement chain (reasons, successors).
- **`mementic deprecate` writes structured tombstones** (reason + optional
  successor in the `deprecations` table) instead of appending
  `[DEPRECATED: ...]` prose to rationale text.
- **`list decisions|constraints`** gained a "Superseded by" column for dead
  entries (successor ID or "none").
- **`query file <path>`** runs on `entry_paths` with exact match by default
  and opt-in `--prefix`; paths whose files no longer exist are filtered
  lazily via a filesystem check at read time.
- **Task-scoped enforcement (Spec 33)** — the AGENTS.md template now triggers
  queries on actions (the first read, search, or code decision of a task, task
  shifts, after graph writes, after compaction) instead of after every
  message; acknowledgement, ops, and meta messages need no query, and the
  per-file gate remains absolute.

### Removed
- `mementic/graph.py`, `mementic/lint.py`, code-entity/edge machinery
  (`CodeEntity`, `EntityType`, `GraphEdge`, `GraphPayload`), the `batch()`
  context manager, and `clean_dead_references()`.
- `networkx` and `types-networkx` dependencies.
- `add decision --rejected` flag.
- **LLM extraction** — the OpenAI SDK, JSON5 parsing, keyring-backed API keys,
  provider configuration, and the extraction pipeline. mementic performs no
  inference; decisions and constraints are written with `mementic add`.
- **`mementic capture`** and the session providers.
- **OS keychain storage** and the old `.mementic/config.json` model.
- **The v4-to-v5 migration path.** No migration is provided. Schema v5 is the
  only supported schema; a pre-launch v4 graph must be replaced with a fresh
  graph.

## [0.4.3] - 2026-10-26

- sbx kit portability: the kit builds from a staged checkout and runs on
  Windows hosts.

## [0.4.2] - 2026-10-25

- CLI output consistency pass across `query`, `list`, `log`, `history`, and
  `init`.
- `-c` / `--compact` alias for compact query output.
- README rewrite and terminal demo.

## [0.4.1] - 2026-10-20

- Performance improvements across query and context-pack paths.
- Release script refreshes and stages `uv.lock` with the version bump.
- sbx kit builds from a staged checkout instead of a tag archive.

## [0.4.0] - 2026-10-19

- Internal research and cleanup; no user-facing changes.

## [0.3.3] - 2026-08-26

- Merge pull request #57 from pakdelm/feat/spec-31

## [0.3.2] - 2026-08-25

- Merge pull request #55 from pakdelm/feat/spec-30

## [0.3.1] - 2026-08-23

- Merge pull request #53 from pakdelm/feat/spec-29

## [0.3.0] - 2026-08-23

- Merge pull request #51 from pakdelm/feat/specs-23-27

## [0.2.5] - 2026-08-06

- Merge pull request #49 from pakdelm/feat/improve-spec-20

## [0.2.4] - 2026-07-17

- Merge pull request #47 from pakdelm/fix/more-release-fixes
- Merge pull request #46 from pakdelm/fix/release-bugs
- Merge pull request #45 from pakdelm/fix/release-bugs

## [0.2.3] - 2026-07-17

- Add release script

## [0.2.2] - 2026-07-12

### Fixed
- `mementic init --provider`/`--model` now preserves existing `sessions` overrides instead of silently dropping them.
- Invalid `--provider` value exits cleanly with an error message instead of a raw traceback.
- Removed dead empty ADR/instruction ingestion loops in `run_init` (the codebase-first auto-scan handles ingestion).
- Fixed stale `~/.mementic` docstrings in `session/generic.py`.
- Corrected README `log` flag (`--limit` -> `-n`) and documented `query search` / `query stats`.

### Tests
- Added regression tests for sessions preservation and invalid-provider exit.

## [0.2.1] - 2026-07-12

### Changed
- **Local per-repo config (Spec 22)** — replaced the global `~/.mementic/` config model with a local `.mementic/` directory. LLM provider/model and session-log overrides now live in `.mementic/config.json`; API keys are stored in the OS keyring. The project registry and `--project` flag were removed.
- **Interactive provider selection** — `mementic init` now prompts for provider and model when no API key or environment variable is set.

### Fixed
- Replaced stale `deepseek-chat` references with `deepseek-v4-pro` across the codebase and docs.
- Stripped ANSI codes in the `init --help` test.

### Docs
- Improved the config reference; removed the Docker SBX section.
- Fixed stale `deepseek-chat` references in README and spec.

### Tests
- Rewrote skipped tests and deleted dead test classes.

## [0.2.0] - 2026-07-12

### Removed

- **MCP server** — removed `mementic/server.py` (~360 lines), `fastmcp` dependency, and all MCP tool implementations. Agent integration now uses CLI commands exclusively, making Mementic agent-agnostic with zero harness-specific configuration required.
- **Metrics infrastructure** — removed `mementic/usage.py`, `scripts/benchmark_*.py`, and associated CLI commands (~1100+ lines). Extraction cost tracking and benchmarking deferred to a future metrics module.
- **`mementic lint` and `mementic review` CLI commands** — removed underused commands to streamline the CLI surface.

### Added

- `--json` flag on `mementic query keywords` and `mementic query file` for machine-readable output.
- Multi-ID support on `mementic deprecate` (single command replaces `review_session`).
- `GraphStore.get_audit_entries(limit)` public method replacing direct `_conn` access.
- `sanitize()` utility in `mementic/console.py` for ASCII-safe CLI output on Windows cp1252 terminals.
- `sys.stdout`/`stderr` UTF-8 reconfiguration on import to prevent Unicode rendering crashes.

### Changed

- **AGENTS.md** — scoped mementic query trigger from "EVERY user message" to code/architecture tasks only, with explicit skip for conversational messages.
- **Enforcement template** — replaced all MCP tool references with CLI commands (`mementic query keywords`, `mementic add decision`, etc.).
- **`deprecate` command** — extended to handle both decisions and constraints (previously decisions-only).
- Moved dev dependencies to `[dependency-groups.dev]` in `pyproject.toml`.

### Fixed

- Duplicate post-bootstrap code block in `mementic init` (dead code removed).
- Missing `python-dotenv` dependency declaration causing CI failures.
- Unicode render crash on Windows cp1252 terminals.

## [0.1.2] - 2026-06-18

## [0.1.1] - 2026-05-31

### Added

- Decoupled session capture with provider protocol (Spec 06b):
  - `SessionProvider` protocol and `SessionProviderRegistry` for agent-agnostic session discovery
  - `OpenCodeSessionProvider` — finds sessions in `~/.local/share/opencode/log/`
  - `ClaudeCodeSessionProvider` — recursively scans `~/.claude/projects/` for `*.jsonl`
  - `GenericSessionProvider` — reads any file, config-driven via `sessions.generic.log_dirs`
  - `mementic capture --agent opencode|claude-code|generic` flag
  - `sessions.<agent>.log_dirs` in `.mementic.json` for per-agent path overrides
  - 53 new tests (310 total)

### Changed

- `mementic/session.py` refactored into `mementic/session/` package
- `mementic capture` auto-detection now searches across all registered agents
- `.mementic.json` now includes `sessions` section with default provider paths

## [0.1.0] - 2026-05-31

Initial release:
- Knowledge graph with decisions, constraints, and code entities
- MCP server for agent integration (get_context_pack, propose_decision, etc.)
- CLI: init (auto-bootstrap), capture (with conflict detection), context (with --benchmark),
  query (with --depth traversal), lint (5 deterministic rules), review, graph (pyvis HTML),
  metrics, status, list, deprecate, log
- GitHub Actions CI (ruff, mypy, pytest on Python 3.11–3.13)
- Pre-commit hooks (ruff, ruff-format, trailing-whitespace, etc.)
- Multi-provider LLM support (DeepSeek, OpenAI, OpenRouter, Ollama)
- Token efficiency measurement with metrics infrastructure (Spec 08)
- Self-contained HTML graph visualization (no CDN, works offline)
- Auto-accept capture with per-decision conflict detection
