---
name: mementic-verify
description: Audit repository diffs (code, specs, or mixed) and explicit plans or specs against live .mementic/rules/ invariants and rejected alternatives with a concise read-only Compliance Report.
---
<!-- managed by mementic skill install; local edits are overwritten -->

# Mementic Verify

Perform a strictly read-only semantic compliance audit of repository changes
(code, specs, or mixed) or an explicitly named plan or spec against live
`.mementic/rules/` invariants and rejected alternatives.

## 1. Preflight

1. Works from any directory inside the repository (Mementic discovers
   `.mementic/rules/` up to the enclosing `.git` root; no directory change is
   required).
2. Run `mementic status` first.
3. Stop with a clear message **only** if no `.mementic/rules/` store exists or
   the store has 0 live rules (`0 rules, 0 rejected`, even if `archived > 0`).
4. Ignore unrelated `[WARN]` items such as missing `AGENTS.md`, `.gitignore`
   warnings, or stale scopes.

## 2. Diff-First Audit (Default)

Use this flow by default for any branch or working-tree diff (code,
specs/design docs, or mixed changes) in one pass:

1. **Resolve the base ref:**
   - If the user supplied `--base <ref>`, use `--base <ref>`.
   - Otherwise, if on a non-base branch and `origin/main` exists, else
     `main`, else `master`, use `--base <ref>` with that resolved base ref.
   - Otherwise (on the base branch or no base ref exists), fall back to
     uncommitted changes using `mementic check -c`.
2. **Gather live rules and rejected alternatives deterministically:**
   - Run `mementic check --base <ref> -c` (or `mementic check -c` for
     uncommitted changes).
   - Always also run `mementic list --kind rejected -n 0 -c` so repo-wide
     rejected alternatives are never missed even if `CHECK_GLOBAL_LIMIT`
     omits older global rules.
   - If `mementic check` prints an overflow note about omitted older global
     rules, run `mementic query -c <topics>` for the diff's domain topics.
   - Because compact `-c` output from `mementic list` omits `Why`, `Instead`,
     and `scope`, read `.mementic/rules/<id>.md` (read-only) for any candidate
     conflict surfaced only via `mementic list` before reporting it.
3. **Inspect the actual changes:**
   - Branch diff: inspect `git diff $(git merge-base <ref> HEAD)`.
   - Uncommitted fallback: inspect `git diff HEAD` (or `git diff`).
   - Untracked non-ignored files: read files listed by
     `git ls-files --others --exclude-standard`.

## 3. Explicit Non-Diff Target Fallback

When the user explicitly names a target outside `git diff` (for example a
gitignored spec file) or asks to audit an in-chat plan or design:

1. Index all live rules and rejected alternatives in one command via
   `mementic list -n 0 -c`.
2. Read `.mementic/rules/<id>.md` (read-only) for every potentially relevant
   rule or rejected alternative to verify its exact `Why`, `Instead`, and
   `scope`.
3. Audit the target's content against those verified rules and rejected
   alternatives.

## 4. Read-Only Compliance Report

- **Strictly read-only:** never modify code, specs, or `.mementic/` files
  during verification.
- **Zero speculative nitpicks:** report only concrete conflicts backed by an
  actual rule's text, `Why`, or `Instead`.
- Present a concise **Compliance Report** containing only essential details:
  - **Verdict line:** `PASS` or `FAIL` with compact counts (rules checked,
    violations, revived rejected ideas, files or target audited).
  - **Violations** (include only when non-empty): `#rule-id`, exact
    `file:line` (or spec section), 1-line conflict citing `Why`, and a
    concrete fix.
  - **Revived Rejected Ideas** (include only when non-empty): `#rule-id`,
    exact `file:line` (or spec section), `Why`, and `Instead`.
- On a clean `PASS`, end with a single-line optional hint to run
  `mementic-extract-session` if the work introduced a new durable invariant or
  rejected alternative.
