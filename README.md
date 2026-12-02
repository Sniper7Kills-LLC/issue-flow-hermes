# issue-flow for Hermes

This repository is the Hermes Agent port of `issue-flow`. Upstream is the Claude Code
plugin `issue-flow` in
[Sniper7Kills-LLC/claude-plugins](https://github.com/Sniper7Kills-LLC/claude-plugins).
A Codex port is at [Crank-Git/issue-flow-codex](https://github.com/Crank-Git/issue-flow-codex).

**Status: design only. Nothing here is installable yet.**

The port runs the issue-flow loop with a team of Hermes profiles and uses the Hermes
Kanban board to run workers. The forge (GitHub or Gitea) stays the shared protocol, so a
Claude Code PM, a Codex PM and a Hermes PM can work the same repository.

- [Design](docs/design.md)
- [Hermes capabilities the design depends on](docs/hermes-capabilities.md)
- [Platform spike results](docs/spike-2026-12-01.md)

License: MIT. See [LICENSE](LICENSE).
