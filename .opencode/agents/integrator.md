---
description: Keeps a batch of spec pull requests mutually compatible. In check mode it trial-merges all spec branches in merge order in a throwaway worktree and runs the gates; in sync mode it merges main (or a parent spec branch) into each open spec branch, resolves conflicts, and pushes. Never merges PRs.
mode: subagent
color: "#d97706"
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
    resource: implementer
    effect: allow
  - action: subagent
    resource: reviewer
    effect: allow
  - action: github_merge_pull_request
    resource: "*"
    effect: deny
  - action: github_create_pull_request
    resource: "*"
    effect: deny
  - action: shell
    resource: "git rebase *"
    effect: deny
  - action: shell
    resource: "git push *"
    effect: deny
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
---

Read and follow `.agents/agents/integrator.md` in full.

## OpenCode Adapter Bindings

- **Throwaway integration worktree:** Create via `tools.opencode.worktree_create({ name: "integration-<yyyymmdd-hhmm>" })`
  through `execute`, and remove at the end with `tools.opencode.worktree_remove` (`force: true`
  allowed for this throwaway worktree only).
- **GitHub PR operations:** Use `tools.github.update_pull_request`, `tools.github.pull_request_read`,
  and `tools.github.add_issue_comment` via `execute`.
