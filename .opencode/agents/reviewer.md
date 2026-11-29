---
description: Independent read-only reviewer that checks a change in a given worktree against its spec's acceptance criteria, mementic constraints, and project conventions, and runs the quality gates. Use after implementation or for a second opinion.
mode: subagent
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
    resource: "git diff *"
    effect: allow
  - action: shell
    resource: "git log *"
    effect: allow
  - action: shell
    resource: "git show *"
    effect: allow
  - action: shell
    resource: "git status *"
    effect: allow
  - action: shell
    resource: "git blame *"
    effect: allow
  - action: shell
    resource: "git rev-parse *"
    effect: allow
  - action: shell
    resource: "git ls-files *"
    effect: allow
  - action: shell
    resource: "uv run pytest *"
    effect: allow
  - action: shell
    resource: "uv run ruff check *"
    effect: allow
  - action: shell
    resource: "uv run ruff format --check *"
    effect: allow
  - action: shell
    resource: "uv run mypy *"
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

Read and follow `.agents/agents/reviewer.md` in full.
