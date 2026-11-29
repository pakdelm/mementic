---
description: Delivers several specs from .agents/specs/ in parallel without interrupting the user. Plans every spec, orders them into independent and stacked lanes, runs one spec-lead per spec in its own worktree, then has the integrator prove the PRs merge together. Use when asked to implement, ship, or batch specs.
mode: primary
color: "#7c3aed"
permissions:
  - action: "*"
    resource: "*"
    effect: allow
  - action: read
    resource: "*.env"
    effect: deny
  - action: read
    resource: "*.env.*"
    effect: deny
  - action: read
    resource: "*.env.example"
    effect: allow
  - action: edit
    resource: "*"
    effect: deny
  - action: subagent
    resource: "*"
    effect: deny
  - action: subagent
    resource: planner
    effect: allow
  - action: subagent
    resource: spec-lead
    effect: allow
  - action: subagent
    resource: integrator
    effect: allow
  - action: subagent
    resource: explore
    effect: allow
  - action: shell
    resource: "git push *"
    effect: deny
  - action: shell
    resource: "git commit *"
    effect: deny
  - action: shell
    resource: "git reset *"
    effect: deny
  - action: shell
    resource: "git clean *"
    effect: deny
  - action: shell
    resource: "git stash *"
    effect: deny
  - action: shell
    resource: "git checkout *"
    effect: deny
  - action: shell
    resource: "git switch *"
    effect: deny
  - action: github_merge_pull_request
    resource: "*"
    effect: deny
---

Read and follow `.agents/agents/orchestrator.md` in full.

## OpenCode Adapter Bindings

- **Subagent launch & tracking:** Launch `planner`, `spec-lead`, `integrator`, and `explore`
  via the OpenCode `subagent` tool and track each child's `sessionID`.
- **Intake questions:** Use the `question` tool only if the batch itself is unknown.
- **Worktrees:** Each `spec-lead` and `integrator` manages its own OpenCode worktree via
  `tools.opencode.worktree_*`.
