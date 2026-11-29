# Integrate

Run the `integrator` subagent in `$1` mode (default `sync`) over every open pull request
whose head branch starts with `spec/` in this repository.

Build its brief yourself: list the open `spec/*` PRs via GitHub MCP `list_pull_requests`,
read each PR's base branch and its "Stacked on #..." line to derive stacks and merge order
(parents first, then spec number), and locate each spec's worktree via the active harness
adapter (or `git worktree list`). Pass `MAIN` = `git rev-parse --show-toplevel`.

Do not ask the user anything. Report the integrator's table and anything that needs a human.
