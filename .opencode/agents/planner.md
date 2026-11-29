---
description: Read-only planner that cuts one spec into ordered, independently implementable slices with file footprints, interface contracts, and a test per acceptance criterion. Use before implementation and when the orchestrator needs to detect overlap between specs.
mode: subagent
color: "#0d9488"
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
  - action: question
    resource: "*"
    effect: deny
  - action: subagent
    resource: "*"
    effect: deny
  - action: github_*
    resource: "*"
    effect: deny
  - action: shell
    resource: "*"
    effect: deny
  - action: shell
    resource: "git log *"
    effect: allow
  - action: shell
    resource: "git show *"
    effect: allow
  - action: shell
    resource: "git diff *"
    effect: allow
  - action: shell
    resource: "git ls-files *"
    effect: allow
  - action: shell
    resource: "git grep *"
    effect: allow
  - action: shell
    resource: "git rev-parse *"
    effect: allow
  - action: shell
    resource: "mementic query *"
    effect: allow
  - action: shell
    resource: "mementic history *"
    effect: allow
  - action: shell
    resource: "uv run mementic query *"
    effect: allow
  - action: shell
    resource: "uv run mementic history *"
    effect: allow
---

Read and follow `.agents/agents/planner.md` in full.
