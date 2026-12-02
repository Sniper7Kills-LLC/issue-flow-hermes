# Handoff: state on 2026-12-01

For the next working session. Read `design.md` first.

## Done

- Design, decisions and model tiers: `design.md`.
- Platform spike, six of seven questions answered: `spike-2026-12-01.md`.
- GitHub: `Sniper7Kills-LLC/issue-flow-hermes` (this repository, public) and
  `Sniper7Kills-LLC/issue-flow-hermes-spike` (private, throwaway).

## State of the build machine

- `gh` and `git` act as the account `sniper7kills-bot`, a member of `Sniper7Kills-LLC`. It
  needs write access granted on each repository it works on. Token scopes: `repo`, `workflow`.
- Local clones under `~/src/`: `claude-plugins` (upstream 0.21.0), `issue-flow-codex`
  (Codex port 0.2.0), `issue-flow-hermes`, `issue-flow-hermes-spike`.
- Working notes not in this repository: `~/src/issue-flow-hermes-notes/` (two extractions of
  the upstream plugin).
- Hermes profiles `if-worker` and `if-checker` exist on `claude-sonnet-5-5`, with no
  `SOUL.md` content and no skills yet.
- Kanban board `if-spike`, bound to the spike clone. The spike clone has a leftover
  detached worktree at `.worktrees/check_1`.
- Host-wide Hermes settings changed: `kanban.review_dispatch: false`; the
  `advanced-delegation` plugin is installed and `delegation.backend` is `model_map`, with
  one route per Anthropic model and `claude-sonnet-5-5` as the default.

## Next: phase 2 (design section 8)

1. `upstream.lock` and a sync check, after the Codex port's `upstream_sync.py`.
2. `scripts/forge.py` (`status-set` first) and `scripts/cards.py` (`launch`, `check`,
   `rework`, `checkpoint`, `escalate`, `finish`), with unit tests.
3. Profile `if-pm`; `SOUL.md` for the three roles.
4. Skills: `issue-flow-pm` (port of the upstream PM skill), `issue-flow-worker`,
   `issue-flow-checker`.
5. Open spike question: the PM chat wake on card events (spike question 3).
6. Exit test: a three-member batch on the spike repository, with one forced rework and one
   forced escalation.

Use the cheapest model that fits each task. Scripts and runbooks: standard tier. The PM
skill port: strong tier.
