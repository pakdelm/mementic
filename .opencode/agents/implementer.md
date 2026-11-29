---
description: Writes tests and production code for one slice of a spec inside a given worktree, then fixes gate failures and review findings. Use for spec-to-code work, feature implementation, bug fixes, and refactors.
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
    resource: "git commit *"
    effect: deny
  - action: shell
    resource: "git push *"
    effect: deny
  - action: shell
    resource: "git reset *"
    effect: deny
  - action: shell
    resource: "git checkout *"
    effect: deny
  - action: shell
    resource: "git switch *"
    effect: deny
  - action: shell
    resource: "git restore *"
    effect: deny
  - action: shell
    resource: "git stash *"
    effect: deny
  - action: shell
    resource: "git clean *"
    effect: deny
  - action: shell
    resource: "git rebase *"
    effect: deny
  - action: shell
    resource: "git merge *"
    effect: deny
  - action: shell
    resource: "git branch *"
    effect: deny
  - action: shell
    resource: "git worktree *"
    effect: deny
---

Read and follow `.agents/agents/implementer.md` in full.

## OpenCode Adapter Bindings

- If `git rev-parse --show-toplevel` does not print `WT`, move with
  `tools.opencode.session_move({ directory: WT })` via `execute` and verify in a separate call.
  If the move does not take effect, pass `workdir: WT` and absolute paths on every call.
