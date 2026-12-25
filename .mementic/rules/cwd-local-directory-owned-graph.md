---
mementic: "0.1"
kind: rule
created_at: "2026-12-23"
---
Git-bounded rules store discovery with CWD-local init and no env override

## Why
Read and write commands walk upward from CWD to the nearest .mementic/rules/ stopping at the enclosing .git boundary (file or directory) so subdirectories inside a repo work seamlessly while multi-repo workspaces never cross-contaminate stores. Outside any Git repo and during mementic init, resolution stays CWD-local; scope paths owned by a foreign rules store are refused.
