---
description: Owns one spec end to end inside its own git worktree. Executes the planner's slices with implementer and reviewer loops until every acceptance criterion passes, commits on a spec/* branch, and opens one pull request. Launched by the orchestrator; never asks the user.
mode: subagent
color: "#2563eb"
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
  - action: question
    resource: "*"
    effect: deny
  - action: subagent
    resource: "*"
    effect: deny
  - action: subagent
    resource: planner
    effect: allow
  - action: subagent
    resource: implementer
    effect: allow
  - action: subagent
    resource: reviewer
    effect: allow
  - action: subagent
    resource: explore
    effect: allow
  - action: shell
    resource: "git rebase *"
    effect: deny
  - action: shell
    resource: "git push *"
    effect: deny
  - action: shell
    resource: "git push -u origin spec/*"
    effect: allow
  - action: shell
    resource: "git push origin spec/*"
    effect: allow
  - action: shell
    resource: "git push * --force*"
    effect: deny
  - action: shell
    resource: "git push * -f*"
    effect: deny
  - action: shell
    resource: "git push * --delete*"
    effect: deny
  - action: shell
    resource: "git push *:*"
    effect: deny
  - action: github_merge_pull_request
    resource: "*"
    effect: deny
---

Read and follow `.agents/agents/spec-lead.md` in full.

## OpenCode Adapter Bindings

- **Phase 0 worktree setup (each in its own tool call):**
  1. Call `tools.opencode.worktree_create({ name: "<worktree name>" })` via `execute` and
     record the directory as `WT` (if it already exists on a resumed run, find it with
     `tools.opencode.worktree_list` and reuse it).
  2. Call `tools.opencode.session_move({ directory: WT })`.
- **Subagents:** Launch `planner`, `implementer`, `reviewer`, and `explore` via the `subagent`
  tool and keep each child's `sessionID` for fix rounds.
- **GitHub PR creation:** Open the PR via `tools.github.create_pull_request` through `execute`.
