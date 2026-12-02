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
   the only channel. The `SPIKE-Q3` passage of the PM skill still needs the rewrite.
6. Run on 2026-12-01: see `exit-test-2026-12-01.md`. Batch PR open, escalation shown. Not
   shown: a rework round after a failed independent check. Eight findings to act on.

Gaps found by the PM port, not yet decided:

- `./install.sh --create-profiles --force-soul` ran on the build machine on 2026-12-01:
  profile `if-pm` created (model `claude-fable-5-2`), the three skills and `SOUL.md` files
  installed, the guard registered in `if-checker` with `hooks_auto_accept: true`.
  `hermes hooks test pre_tool_call` fires the guard. `hermes hooks list` still shows it
  as not allowlisted: consent is recorded when a session of that profile first starts.
  Check `hermes hooks doctor` after the first checker card. The guard is best effort: it
  cannot see what a script or a test suite writes, and it lets `hermes kanban` write
  commands pass.
- `cards.py` has no command for: the `light` to `standard` step, a fix worker on the
  integration branch (no `issue/` branch, no status change), a card comment or unblock
  after an answer. The PM skill uses raw `hermes kanban` calls for these.
- A second check at the same SHA and a relaunch after `archive` depend on Hermes making a
  new card for a reused idempotency key after archive. Not verified.
- Not verified against the real CLI: where the block reason is in `show --json`, the
  field names of `list --json`, and whether `list --json` output is stable between
  polls (the fallback watch compares it).
- A `crossCheck` URL added after launch goes in a card comment; the worker runbook reads
  it only from the brief.
- The worker runbook says a worker runs on `standard`; design section 12 also allows
  `light` and `strong` at plan time. Design 4.2 and 12 disagree on the tier of the PM's
  children (the skill uses `light`).
- The hard rule "a deploy is done only when browser-verified" is kept, but the verifier
  is phase 3; Stage D uses an HTTP check until then.

Use the cheapest model that fits each task. Scripts and runbooks: standard tier. The PM
skill port: strong tier.
