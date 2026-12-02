# Handoff: state on 2026-12-01

For the next working session. Read `design.md` first.

## Done

- Design, decisions and model tiers: `design.md`.
- Platform spike, six of seven questions answered: `spike-2026-12-01.md`.
- GitHub: `Sniper7Kills-LLC/issue-flow-hermes` (this repository, public) and
  `Sniper7Kills-LLC/issue-flow-hermes-spike` (private, throwaway).

- Phase 2, steps 1 and 2 and part of step 4 (see "Next"): `upstream.lock` and
  `scripts/upstream_sync.py`; `forge.py`, `cards.py`, `worktree.py` under
  `skills/issue-flow-pm/scripts/`; the worker and checker runbooks. Their interface is
  `phase2-contract.md`. Tests: `python3 -m unittest discover -s tests` (117 tests).
  Not run against the real `gh`, `tea` or `hermes` yet; the Gitea command forms are from
  `references/forge.md` only.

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

1. Done. `upstream.lock` and a sync check, after the Codex port's `upstream_sync.py`.
2. Done. `forge.py` and `cards.py` (`launch`, `check`, `check-verdict`, `rework`,
   `checkpoint`, `escalate`, `finish`), with unit tests.
3. Profile `if-pm`; `SOUL.md` for the three roles. Open: the agent's write tool refuses
   `SOUL.md` files until the operator allows it.
4. Skills: `issue-flow-pm` (port of the upstream PM skill; not started),
   `issue-flow-worker` and `issue-flow-checker` (written, not yet run on a card). Still
   needed for them: `install.sh` (copies `references/` and `gitea-ci-watch.sh` into the
   worker skill) and `hooks/readonly-guard.py` (design 4.4).
5. Open spike question: the PM chat wake on card events (spike question 3).
6. Exit test: a three-member batch on the spike repository, with one forced rework and one
   forced escalation.

Use the cheapest model that fits each task. Scripts and runbooks: standard tier. The PM
skill port: strong tier.
