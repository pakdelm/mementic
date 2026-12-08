---
name: roadmap-gap-analysis
description: Use when auditing a software dev or SDLC product's roadmap, open specs, and feature gaps against developer workflows, competitors, and platform defaults.
---

# Roadmap & SDLC Feature-Gap Analysis

Perform a rigorous roadmap analysis and feature-gap audit for a software developer / SDLC product.

## Inputs to Gather First

Before analyzing, gather or confirm:

- **Product & thesis:** 1–2 sentences on what the tool does and its defensible claim.
- **Target user:** Solo devs, small teams, enterprise platform teams, or AI coding agents.
- **Primary interface:** CLI, IDE extension, agent harness/MCP, CI action, or web UI.
- **Artifacts:** README, open specs/backlog, CHANGELOG, architecture docs, and actual source code (verify claims against implementation—never trust spec statuses blindly).
- **Competitors & platform defaults:** Direct competitors plus built-in defaults (native IDE/harness rules, plain git/Markdown, CI scripts).

## Analysis Workflow

### 1. SDLC Coverage & Workflow Fit

Map current capabilities and planned roadmap items across the SDLC stages, distinguishing the **inner loop** (high-frequency local work) from the **outer loop** (PR, CI, release):

- **Plan & Design:** specs, ADRs, issue tracking, architecture decisions.
- **Author & Iterate (Inner Loop):** editor/IDE, CLI ergonomics, AI agent integration, local feedback latency.
- **Verify & Review:** linting, type checks, testing, diff/PR checks, code review surfaces.
- **Integrate & Release (Outer Loop):** CI/CD gates, versioning, changelogs, rollout, rollback.
- **Operate & Maintain:** drift/staleness detection, upgrades/migrations, auditability, telemetry.
- **Collaborate & Govern:** git-native sharing, PR-reviewable diffs, conflict resolution, permissions, multi-repo/monorepo support.

Flag any **workflow friction** (extra commands, startup latency, manual steps, context switching, honor-system compliance) that breaks adoption in the inner loop.

### 2. Roadmap Health Audit

Inspect every open spec / backlog item against the codebase and classify it:

- **Already implemented or partially shipped:** Drift between specs/docs and the actual product.
- **Stale, superseded, or internally contradictory:** Items that conflict with each other or with stated non-goals.
- **Accidental complexity:** Features that exist only to patch flaws in an earlier design choice rather than delivering user value.
- **Gating architectural decisions:** Unresolved choices that block or invalidate downstream items.

### 3. Feature Gap & Differentiation Analysis

Compare against both direct competitors and built-in platform defaults:

- **Table-stakes gaps:** Missing capabilities that block adoption or trust (onboarding, export/backup, migration, error diagnostics, team sharing).
- **Defensible differentiation:** Capabilities competitors or platform defaults do *not* solve well—and whether the roadmap actually invests in them.
- **Commoditizing bets:** Planned features that native platforms/harnesses are rapidly absorbing (candidates to cut or simplify).
- **Non-goals check:** Verify that stated non-goals are consistent and protect product focus.

### 4. Prioritized Roadmap Recommendation

Produce a sequenced, opinionated roadmap:

- **Cut / Close now:** Items to retire immediately, with rationale.
- **P0 — Unblockers & Credibility Fixes:** Decisions or fixes that remove daily friction or broken promises.
- **P1 — Next Release Core:** High-leverage features that strengthen core differentiation.
- **P2 — Adoption & Ecosystem:** Team sharing, portability, integrations, or onboarding polish.
- **P3 / Park:** Nice-to-haves to defer until core adoption is proven.

## Output Rules

- Ground every claim in verified repo artifacts or concrete SDLC mechanics—no generic feature wishlists.
- Explicitly call out contradictions, sunk-cost traps, and "tool-building-for-the-tool" backlog items.
- For each recommended P0/P1 item, state: **user pain solved**, **why now**, **dependencies**, and **what gets cut or simplified if we do it**.
- End with **3–5 sharp strategic questions** the product owner must answer before committing to the next release.
