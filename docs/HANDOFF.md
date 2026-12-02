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
  `phase2-contract.md`. Tests: `python3 -m unittest discover -s tests` (194 tests).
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
   `checkpoint`, `escalate`, `finish`) and `preflight.py`, with unit tests.
3. Done. Profile `if-pm` and `SOUL.md` for the three roles, installed by `install.sh`.
4. Skills: `issue-flow-pm`, `issue-flow-worker` and `issue-flow-checker` are written. None
   has run yet. The PM skill finds 158 of the 191 upstream rules by text, and 187 with the
   aliases in `pm-port-aliases.json`; 4 rules are removed (no Hermes equivalent). The
   build scripts of the PM port are in `~/src/issue-flow-hermes-notes/pm-port-build/`.
   Still needed: `install.sh` (installs the three skills and the `SOUL.md` files, and
   copies `references/` and `gitea-ci-watch.sh` into the worker skill) and
   `hooks/readonly-guard.py` (design 4.4).
5. Done. Spike question 3: a CLI-created card does not wake the PM session. The watch is
   the only channel. The PM skill says so.
6. Run on 2026-12-01: see `exit-test-2026-12-01.md`. Batch PR open, escalation shown. Not
   shown: a rework round after a failed independent check. Eight findings to act on.

## Phase 3 and the gap closing (2026-12-01, after the exit test)

Built, tested with fakes, not yet run live:

- `cards.py`: `step-up`, `answer`, `block-reason`, `launch --fix`, `verify`,
  `verify-verdict` (contract section 8.1). The PM skill uses them.
- Role `if-verifier`: skill `issue-flow-verifier`, `SOUL.md`, guard. Not verified: that a
  headless card can open the browser.
- `usage.py`: run on the real `if-spike` board; see the cost table in the session notes
  ($3.70 for 22 card runs of the two exit-test runs).
- `install.sh`: four roles, the guard on `if-checker` and `if-verifier`, and a toolset
  step (memory off for card roles, and so on).
- The guard blocks `hermes` CLI writes and direct board database access.

Open:

- A card parked by the checkpoint chain cap stays in `review`: no verified move from
  `review` to `blocked`.
- A comment on a running card is a raw `hermes kanban comment` call (three places).
- A fix worker opens a PR from `fix/<T>-<slug>` into the integration branch. Upstream
  commits on the integration branch itself.
- Design 4.2 and 12 disagree on the tier of the PM's children (the skill uses `light`).
- `hermes send` has no target on the build machine.
- Not shown live: check fails, rework, check passes; `needs-feedback` and `answer`;
  `step-up`; a fix worker; a verifier card.

## Operator decisions for later phases (2026-12-01)

- Discord: one bot for everything. One private server; a category for each client; a
  channel for each project. Hermes binds a prompt to a channel (`discord.channel_prompts`),
  not to a category, and has no per-channel working directory: the PM skill must take the
  repository path from the channel prompt.
- Client branding and background go in the repository (`AGENTS.md`, spec), not in the
  `if-*` profiles. Cards are assigned to `if-worker` by name.
- A dashboard plugin (web dashboard SDK: `manifest.json`, JS bundle, FastAPI routes under
  `/api/plugins/<name>/`) with a "Projects" tab: list projects, add a project (clone,
  board, config files, labels, channel prompt), show usage. It writes one registry file
  that maps project to repository path, board and channel id, grouped by client.

Use the cheapest model that fits each task. Scripts and runbooks: standard tier. The PM
skill port: strong tier.
