# Ship

Deliver these specs from `.agents/specs/`: `$ARGUMENTS`

Run fully autonomously as the `orchestrator` role (`.agents/agents/orchestrator.md`). Each
spec gets its own isolated worktree/workspace, its own `spec/<NN>-<slug>` branch, and its
own pull request (against `main`, or against its parent spec's branch when stacked).

Plan every spec first, prove the PRs merge together with the `integrator`, and do not ask
the user anything after launch. Report the PR table with the merge order when every spec
has finished.
