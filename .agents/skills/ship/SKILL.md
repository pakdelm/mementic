---
name: ship
description: Deliver one or more specs from .agents/specs/ autonomously as separate pull requests using the orchestrator role. Use when asked to ship, batch, or autonomously implement specs.
---

# Ship

Read and follow `.agents/commands/ship.md` and `.agents/agents/orchestrator.md` in full.
When running in Antigravity (`agy`), apply `.agent/rules/agy-adapters.md`.

## Lean Execution Model (Token Efficiency)

- **Model tiering:** `planner` (`flash`), `spec-lead` (`flash`), `implementer` (`inherit`), `reviewer` (`inherit`), `integrator` (`flash`).
- **One warm `implementer` per spec:** reuse the same `implementer` across all slices and fix rounds via `send_message` rather than cold-starting per slice.
- **Single gate owner:** `spec-lead` runs the full-repo gates once per checkpoint in a chained command and passes results to `reviewer`; `reviewer` does not re-run the full test suite.
- **One final review per spec:** run `reviewer` (`inherit`) once in `final` mode over the full PR diff (plus fix re-checks via `send_message` on the same reviewer) instead of per-slice reviews.
- **Conditional `integrator`:** skip `integrator` for 1-spec batches or single linear stacks (the tip PR's final gate already tests the full stack).
