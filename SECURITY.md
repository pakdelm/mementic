# Security Policy

## Reporting a Vulnerability

If you discover a security vulnerability in mementic, report it through
**GitHub private vulnerability reporting**: open the
[Security tab](https://github.com/pakdelm/mementic/security/advisories/new) and
create a private advisory. Do not open a public issue before the issue is
disclosed.

You can expect:

- **Acknowledgment** within 48 hours of your report.
- A **timeline and assessment** once the issue has been triaged.
- Coordinated disclosure so that a fix is available before public announcement.

## Supported Versions

`0.5.x` is the first public release line. Only the latest release line receives
security updates.

| Version | Supported |
| ------- | --------- |
| 0.5.x   | yes       |
| older   | no        |

## Security Model

mementic is a local CLI. It runs no server, collects no telemetry, and makes no
network requests at runtime. The rules store consists of plain-text Markdown
files with YAML frontmatter under `.mementic/rules/` (active rules and rejected
alternatives) and `.mementic/archive/` (deprecated rules). These files are not
encrypted and are readable by anyone with access to the repository.

There is no LLM extraction, no API key handling, no keyring integration, no
`capture` command, and no `init --deep` mode. Rules and rejected alternatives
are written explicitly with `mementic add` and `mementic reject` (or edited
directly as Markdown).

The rules store belongs to the directory where `mementic init` was run and is
designed to be tracked in Git alongside your codebase. Do not store secrets or
credentials in `.mementic/rules/` or `.mementic/archive/`.
