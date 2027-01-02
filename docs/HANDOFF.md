# Handoff

This file is a record and not the present state. The sections "Done", "State of the build
machine", "Next: phase 2" and "Phase 3 and the gap closing" are a record of 2026-12-01. The
later sections have their own dates. The present state is on the tracker. For the next
working session, read `design.md` first.

## Before each batch goes into `dev`

Run these commands at the commit of the batch, and put the last lines of each into the pull request
(contract section 12.198). `hermes plugins validate` must end with `Validation passed.` The plugin
`issue-flow-oversight` 0.2.0 has no warning `private core imports` (12.197). Where the warning stays,
the first command checks these names.

```bash
python3 -m unittest tests.test_hermes_names
for plugin in plugins/*/; do hermes plugins validate "$plugin"; done
folder=$(mktemp -d) && git archive HEAD | tar -x -C "$folder" && hermes plugins validate "$folder"
```

The last command checks the top plugin in an export, because the scan does not end in a checkout with
worktrees.

**Before a machine takes a new Hermes**, run the first command against its checkout. It writes
nothing there and starts no gateway. `HERMES_PYTHON` names a Python with the packages of that Hermes:

```bash
HERMES_SOURCE=<checkout of Hermes> HERMES_PYTHON=<python> python3 -m unittest tests.test_hermes_names
```

Each name that it prints is in the table of section 12.198, with what stops when it is gone.

`tests.test_oversight_hermes` tests `issue-flow-oversight` with the plugin SDK of Hermes (12.197). It
sees only the installed Hermes, and it does not read `HERMES_SOURCE`. So run it after the update of a
test machine, and not before it:

```bash
python3 -m unittest tests.test_oversight_hermes
```

## Before each promotion into `main`

Check out the commit that goes into `main`, and run this command:

```bash
TMPDIR=<folder outside /home/hermes> bash spikes/self-update/run.sh repository
```

It runs the security scan of Hermes over that commit. A verdict other than `safe` stops the
promotion, and the command then exits with 1. Hermes does not take such a version by itself on
any machine. With `safe`, the command installs the commit in a temporary home, makes a next
commit, and lets the update check and the idle task bring it into use. The last five lines must be:

```
new: profiles/if-worker/skills/issue-flow-worker/SKILL.md
new: profiles/if-checker/hooks/readonly-guard.py
new: profiles/if-pm/skills/issue-flow-pm/scripts/cards.py
new: issue-flow/projects.py
new: plugins/issue-flow-projects/dashboard/plugin_api.py
```

A line that starts with `not new: ` stops the promotion too, and the command exits with 1. Contract
section 12.69 has an example of the output. This step is for this repository only.

Each promotion needs a version that has no tag yet (contract section 12.146). Run this command:

```bash
python3 scripts/release_check.py --commit <commit>
```

It must exit with 0. With exit 1, the version is the tag of another commit. A member of the next
batch then raises `version` in the top `plugin.yaml` first. Exit 1 also comes when the version has
no tag and another commit on `main` has it already (contract section 12.148). Then tag that commit
as described below, and make its release. Then raise `version` in the same way (contract section
12.158). With exit 2, the command has no answer, and the promotion waits until it has one.

## After each promotion into `main`

The merge commit on `main` gets the annotated tag `v<version>` and a GitHub release. `<version>`
is the one of the top `plugin.yaml`. Write a short list of what changed for people into a file.
Then run these commands:

```bash
git fetch origin main
git tag -a v<version> <merge commit> -m "issue-flow v<version>"
git push origin v<version>
gh release create v<version> --verify-tag --title "issue-flow v<version>" --notes-file <file>
```

Run all four commands in one session that a person started. Hermes refuses a release in a session
that no person started, and it permits the push of a tag. When the tag is on the remote and only the
release is missing, run only the last command.

A tag is never moved and never deleted. This step is for this repository only.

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

## State after the night of 2026-12-01 to 12-02

- Phase 4 skills are ported and installed: `spec-to-issues`, `spec-update`,
  `project-planner`, `project-inherit`, `project-review`, `repo-mirror`, and the roles
  `if-auditor`, `if-explorer`, `if-scribe`. None has run. `cards.py review-card` exists.
- Live runs on the spike repository: a verifier card (works; headless browser opens); a
  headless PM run for issue 17; a PM run on `claude-opus-5-5` that merged PRs 11, 16 and
  20 and used two fix workers for conflicts (`~/src/issue-flow-hermes-notes/pm-merge-report-2026-12-02.md`).
  Its findings are fixed in the PM skill and the scripts.
- `if-pm` runs on `claude-opus-5-5` (operator decision; a session cost about $3 against
  $3 to $4.70 on the top model).
- Projects registry, Discord channel prompt and the dashboard plugin are built
  (contract section 10). The plugin is installed and enabled on the build machine, and
  the spike repository is registered. Seen live: the tab, the add form, the usage view.
  Not tried live: adding or removing a project from the tab, the clone path, a Discord
  channel. The first paint shows "unavailable" for cards until the counts load.
- Host settings changed on the build machine: `security.protected_instruction_files:
  false` on the default profile (operator approved; a daily 9:00 cron job reminds while it
  is off; set it back to `true` when the port no longer writes `SOUL.md` or `AGENTS.md`
  files); `hooks_auto_accept: true` on `if-checker`, `if-verifier`, `if-auditor`,
  `if-explorer`.

Open:

- `references/forge.md` (verbatim upstream) says to resolve a batch conflict by a push to
  the PR head branch. The PM skill now gives it to a fix worker. Raise it upstream.
- `repo-mirror` excludes `CLAUDE.md` and `.claude/` by default but not `AGENTS.md`.
- Not shown live: check fails then rework then pass; `answer`; `step-up`; `project-review`
  and its cards; the planning skills; Gitea.
- README images: real screenshots are in `~/src/issue-flow-hermes-notes/` (they show a
  private repository name; the operator decides what is published).
- Phase 5 (evals runner) and phase 6 (interop test with a Claude Code PM) are not started.

## Test repositories (2026-12-02)

- The spike repository `issue-flow-hermes-spike` is retired: its clone and its registry entry
  are removed and its board `if-spike` is archived. Its issues, pull requests, board cards and
  a git bundle are kept outside this repository in
  `~/src/issue-flow-hermes-notes/spike-archive-2026-12-02/` on the build machine. The spike
  and exit-test documents describe runs on it; their issue and PR numbers refer to that archive.
- The test project is now `acme / widgets` (repository `acme-widgets-demo`, board `if-widgets`,
  Discord channel `#widgets`), created through the Projects page. It is empty: no spec, no
  `.issue-flow.json`. Use it for the paths not shown live yet.
- Projects plugin, second version (contract section 11), is installed. Run for real: settings,
  client list, channel list, add with a new GitHub repository and a new Discord channel and
  category, the three config writes. Not run: a message in a bound channel after the restart,
  unbind, remove, clone-a-URL, the "open a new chat" control.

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

## Issue #3 (2026-12-10): mentions that wake, room restart, one connection for each run

Contract 12.11, branch `fix/3-room-restart-mentions-speed` (on top of `feature/2-idea-room`, not pushed).
Built and installed on the build machine; suite 1168 tests OK. Verified against the live gateway
read-only only: `idea show` reports the disbanded `rbs` room as gone, the unwoken rule flags the three
members on the real `rbs` log, a warm idea read through the ticket server takes 0.3 s.
Not yet run live: `idea restart`, `idea wake`, the page controls, a team round with the new texts.
The new routes (`/ideas/{slug}/restart`, `/wake`) and the ticket server load at the next gateway start.

## Hermes 1.1.0 review of the Projects plugin (2026-12-24)

Contract 12.15. Hermes commit `f05d8aa717` (2026-12-10) sends `ctx.rest` to the agent of the
chat in focus. Seen live in the Webapp: with an `if-pm` chat in focus the Projects page showed
`Plugin not found` for every request. The page now asks its routes through plugin JSON-RPC
(`plugin.issue-flow-projects.call` and `.wait`, sent with `host.request`), and uses `ctx.rest`
only for a backend without those methods. Plugin version 0.2.0.

Checked and unchanged: the SDK names the page imports, `host.newChat`, `host.openSession`,
`host.composer.setDraft`, `SandboxedFrame`, the ticket hello line, the read routes against
the live gateway.

Open:

- A secondary profile's plugin host does not start on the build machine (`python3 -P -m
  hermes_cli.plugin_host_child` ends with `No module named 'ruamel'`: the launcher adds the
  site-packages of the virtual environment to `sys.path` only in its own process). This is a
  Hermes fault, not one of the plugin. With RPC the page does not need the plugin host.
- Profiles `polymarket` and `real-pure-gaming` hold a copy of the plugin from 2026-12-17
  (profile clone). Not used; remove them.
- A desktop half of a package starts switched off in each browser (Capabilities > Plugins).

## Two checks on two vendors, and a second machine (2026-12-25)

Contract 12.19, branch `feature/second-check-vendor` (on top of
`fix/add-adopts-clone-any-url-form`, pushed, no pull request). `cards.py check --second`
(`secondCheck`) and `cards.py launch --design` (`designWorker`); cards pass `--provider`.
Tests: 15 of 16 modules on thebeast at 2517b26 (`tests.test_projects` not run; it was not changed).

Installed on thebeast only, by its own agent (`install.sh --create-profiles`), with
`claude-sonnet-5-6`, `claude-opus-5-6` (if-pm), `gpt-6.3-astra` (if-ux, if-challenger, the second
check, the design worker) and `gpt-6.2-sol` (if-architect-2). The AI box still runs the skills of
449e23c. Seen live there on 1MC and lettermill: pairs of `check` and `check2` cards on the same
commit, and a rework after them. Not seen yet: a design worker.

1MC and lettermill moved to thebeast by hand; the cases a transfer must cover are in issue #7.

On the AI box, which does not run these three projects any more, run `python3 $P set --slug <slug>
--owner <machine>` once for `issue-flow-hermes`, once for 1MC and once for lettermill. The entry of
`issue-flow-hermes` has no owner there, too, and the project runs on thebeast. `<machine>` is the id
of thebeast. Then run `hermes gateway restart`. `P` is `~/.hermes/issue-flow/projects.py`. Without
an owner the old entry counts as `local`, so both machines are owners. Do this after the install of
this version on both machines and before the first transfer (README, section "Two machines").

## The unattended run on thebeast (2026-12-25)

One PM session worked the backlog of this repository. The contract sections 12.20 to 12.204 are built.

| Batch | Contract |
|---|---|
| #19 `cards.py` that waits and merges, guards for briefs | 12.25 to 12.27 |
| #42 host upkeep: scratch directories, `sweep`, `requeue` | 12.40, 12.41, 12.43 |
| #7 a project lives on one of two machines, the oversight agent | 12.20 to 12.24, 12.42, 12.44, 12.45 |
| #47 skill rules, model names, two gaps of `transfer` | 12.28 to 12.30, 12.36, 12.39, 12.47 |
| #4 with #1 the hand-off of a plan, the plan state in a file, the worker limit | 12.31 to 12.35, 12.37, 12.38, 12.46, 12.48 to 12.50 |
| #86 faults between the parts, found by two code audits of the end state | 12.51, 12.52 |
| #91 a check card no longer shows the result of an earlier check | 12.53 |
| #95 who gets the copy of a plan, only the approved plan, more shared branches | 12.54 to 12.56 |
| #102 the more open of layout and GitHub decides, the commit that the operator read | 12.57, 12.58 |
| #107 private entries of earlier approved plans, the address of a push; rules for who can read a result and for the promotion | 12.59, 12.60 |
| #115 the earlier layouts of an idea that is added again; the hold on `dev` during a promotion | 12.61, 12.62 |
| #122 a feature file without a repository, `insteadOf`, the approved commits in git, a secret in an address | 12.64 |
| #112 the repository is a Hermes plugin that follows `main`: the security scan, `install.sh --all` and `--update`, `projects.py update` and `version`, the page and the channels, README | 12.63, 12.65 to 12.75 |
| #159 the chat in use, an uninstall and the operator's skills, a fixed text for a channel, the notes of PM sessions, a changed skill is kept | 12.77, 12.78, 12.80 to 12.82 |
| #181 the branch in use on the page, a PM that runs in a card | 12.86, 12.89 |
| #151 a mention in a project channel starts a thread, the chats are filed, a topic and a pinned message, the installer brings the plugin, the open points of a failed run | 12.76, 12.79, 12.83 to 12.85, 12.88, 12.90 |
| #192 the page moves a project to another machine and tells the truth in each state of a move, nothing is written into the channel of another project, the card counts come from the board file, and the PM has the rules of the runs of 2026-12-26 | 12.87, 12.91 to 12.96, 12.98, 12.102, 12.106 |
| #222 agents read only tracker text of a person with write access, a guard refuses a direct read, an issue has at most three repair rounds, a text-only change needs one check, and the PM has the lessons of the runs of 2026-12-27 | 12.97, 12.103 to 12.105, 12.107, 12.108, 12.110, 12.111, 12.113, 12.114 |
| #226 the Projects page shows the last answer at once and keeps typed text, it starts with what needs the operator and what runs, and it is a short list with a page for each project | 12.99 to 12.101, 12.109, 12.112, 12.116 |
| #259 a stopped command of the PM never starts a second worker, a write of the page never goes to another host, a worker card in `triage` can go on, and the import of `repo-mirror` looks for the hold on dev | 12.115, 12.117 to 12.125 |
| #286 a card session and `cards.py` find the same next card, and three texts of the skill name the command that fits | 12.126, 12.127 |
| #293 the port of upstream 0.22.0, a new launch ends an old stopped step, and the next page shows the result of a write | 12.128 to 12.130 |
| #307 one next step for each case, three rules for the PM, and one rule for the label of a fix worker | 12.133 to 12.135 |
| #315 the port of upstream 0.22.1 and 0.22.2 | 12.136 |
| #323 a revert after a merged hotfix is not lost, the mark of a parked fix worker ends, a check that a refused command stopped comes back, and the result of an owner belongs to one entry | 12.137 to 12.140 |
| #331 the rests of the audit of batch #323, the six findings of the review of #330, the README, and a version with a GitHub tag, and a second revert on live | 12.141 to 12.147 |
| #351 the findings of the PM runs: the read-only guard and the shell of a card, a refused form, a background command, `Gateway draining`, and a toolchain that differs from its pin | 12.149 to 12.153, and 12.157 |
| #367 the findings of the review of `v0.1.0`: reverts on live, a release that got no tag, the version in the messages of `install.sh`, and `version` 0.2.0 | 12.148, 12.154 to 12.156 |
| #379 three next steps: a drained review card, a promotion without a tag, and a toolchain that cannot run; the findings of the review of `v0.2.0`, and `version` 0.2.1 | 12.158, 12.159 |
| #385 a worker may merge its base into its own branch | 12.160 |
| #389 three rests of the audit before `version` 0.2.1: a background value in the guard, the message of a base merge, a revert with another title | 12.161 |
| #395 the findings of the review of `v0.2.1`, a worker that stops too early, the merges that the SOUL of the worker permits, and `version` 0.2.2 | 12.162 to 12.164 |
| #404 a new version comes into use on a busy machine, the pinned message says who answers, one status message for each channel, a channel by default for a new project, and `version` 0.3.0 | 12.165 to 12.169 |
| #414 the notices of an update look whose channel it is, and next steps for a question that could not be asked | 12.170 |
| #419 the findings of the review of `v0.3.0`: a look before a channel is bound, a failed read of the topic, a message of another bot, and `version` 0.3.1 | 12.171 |
| #424 a Storybook for the two pages of the projects plugin, a commit message from a file, and three rules from the PM runs | 12.172, 12.173 |
| #429 the finding of the audit before `v0.3.1`: `Create channel` of the page looks whose channel it finds, and three small ones | 12.174 |
| #434 the five findings of the review of `v0.3.1`: each page shows the warnings of each write, and `version` 0.3.2 | 12.175 |
| #439 a red run of a checker needs a cause before its verdict, and a card says that its project came back | 12.176, 12.177 |
| #445 the two findings of the audit before `v0.3.2`: a red test that the member must repair, and who repairs a red base | 12.178 |
| #450 the three findings of the review of `v0.3.2`: the comments of a way back, a rule for a time limit, and `version` 0.3.3 | 12.179 |
| #453 no restart of the gateway after a channel change, a move or an update of the plugins, a `hermes` call that names the default profile, the findings of its review, and `version` 0.4.0 | 12.180 to 12.183 |
| #464 six rules from the PM runs: a refused call, a lost assertion, a criterion on several commands, the list of test modules, a false warning of `cards.py check`, and a refused step in a script | 12.184 |
| #468 the audit before v0.4.0: in a move back, the old machine is silent before the new one comments on its cards, and the page says when a restart is due | 12.185 |
| #492 Hermes 1.1.2: the guards cover its tools, a comment reaches a running worker, `cards.py wait` says why a card is held, the list of facts is checked again, and the plugin names the oldest Hermes | 12.193 to 12.196 |
| #503 the read-only guard knows each shell that reads its commands from stdin, a planning room changes no board and no account, a test names each private function of Hermes that our plugins use, and the oversight plugin uses the plugin SDK | 12.197, 12.198, 12.200, 12.201 |
| #513 the usage report counts the children and the auxiliary calls of a run, a verify card gets no worktree, and a setting of the owner lets a worker card change the provider for a quota | 12.202 to 12.204 |
| #481 a move between two machines carries the whole board, the hold and the guide message, both machines keep a record, `projects.py leftovers` lists and clears what is left, and the page shows all of it | 12.186 to 12.192, 12.199 |
| #531 a late move protects the new board and hold, the hand-off skips a missing clone, and the report names what stayed behind | 12.205 |
| #537 a move from an older version keeps both boards, and the PM checks the worker branch before it archives a moved card | 12.207 |

On 2026-12-25, the Projects plugin was version 0.7.0, the plugin `issue-flow` at the top was 0.1.0, and the oversight plugin was 0.1.0 and not enabled. The `plugin.yaml` of each plugin has its present version.

Seen live in this run: two checks on two vendors for each member, rework rounds, the escalation, a
worker question that the PM answered, fix workers, and the design worker. These cards ran with the
installed skills of 2517b26, not with the texts of this run.

Not run live: everything that sections 12.20 to 12.106 add, with two exceptions. On 2026-12-27, one machine updated to d2e0e96, and the plugin `issue-flow-channels` (12.79, 12.83, 12.84) made a thread, filed two chats and wrote the topics there. Sections 12.66, 12.69 and 12.70 have runs with the real Hermes in a temporary home.
In this run a check that started late could read the counts of an earlier check (12.53). The tests use a fake `ssh`, a fake `gh`
with bare repositories, and the page with a stand-in for the SDK. `RealHermesConfig` cannot run on
thebeast.

Known and accepted:

- On the page, a warning of an earlier hand-off run stays until "Close", also when a later run
  settled it. The warnings of a run that failed are only in the output of the command.
- The worker limit is a look at the board and not a lock.
