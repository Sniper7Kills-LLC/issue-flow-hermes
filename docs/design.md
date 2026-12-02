# issue-flow on Hermes: design

Status: draft for review, 2026-12-01. Nothing has been built or configured yet.

Source: issue-flow 0.21.0 (`claude-plugins` at `39f2261`). Target: Hermes Agent v0.23.5 on this machine.
Also reviewed: the Codex port `Crank-Git/issue-flow-codex` at `9a666a8` (release 0.2.0, locked to upstream 0.21.0). See section 5.1.

Supporting notes:

- [`hermes-capabilities.md`](hermes-capabilities.md): what Hermes supports, with source file and line for each claim.
- Two extractions of the upstream plugin (`extract-loop-references.md`, `extract-skills-hooks-scripts.md`) are working notes and are not in this repository.

Names introduced by this document (profile names, script names, file names) are proposals.

## 1. Goals and constraints

1. A team of Hermes agents runs the issue-flow workflow on any number of repositories.
2. The forge stays the shared protocol. A Claude Code PM (issue-flow 0.21.0), a Codex PM (issue-flow-codex 0.2.0) and a Hermes PM must be able to work the same repository without taking each other's issues. Everything another operator can see is unchanged: labels, branch names, commit tokens, comment prefixes, marker blocks, the status issue, `.issue-flow.json`.
3. Hermes Kanban is the local execution layer. It replaces the Claude Code `Agent` tool, its worktree isolation and its completion notifications. It holds nothing another operator needs.
4. Mechanical forge writes are done by scripts, not composed by an agent each time.

## 2. Architecture

```
GitHub / Gitea  (authoritative, shared)
  issues, labels, comments, PRs, status issue, .issue-flow.json
        ^                         ^
        | gh / tea                | gh / tea
        |                         |
  PM session (profile if-pm)      workers, checker, verifier
  one chat session per repo       (profiles if-worker, if-checker, if-verifier)
        |                         ^
        | creates cards           | dispatcher spawns one process per card,
        v                         | in a git worktree of the repo
  Kanban board, one per repo  ----+
  (local: attempts, worktrees, model override)
```

### 2.1 Roles become profiles

| issue-flow role | Hermes profile | Model tier | Tools |
|---|---|---|---|
| PM (main thread) | `if-pm` | strong | all, plus `kanban` toolset, `clarify`, delegation |
| `issue-worker` | `if-worker` | standard | terminal, file, web, delegation; no memory |
| `criteria-checker` | `if-checker` | standard | terminal, file (read enforced by a hook, see 4.4); no memory |
| `deploy-verifier` | `if-verifier` | standard | browser, terminal, web |
| `ux-explorer`, `code-auditor`, `review-scribe` | `if-explorer`, `if-auditor`, `if-scribe` | standard | phase 4 |

Each agent definition becomes that profile's `SOUL.md` (role and boundaries) plus one skill (the runbook). Memory is disabled on every profile except `if-pm`, because parallel cards under one profile share that profile's memory.

All profiles share one OS user and therefore one `gh` login. That matches the original: one operator, one `<me>`.

### 2.2 Projects become boards

One Hermes Project and one Kanban board per repository, bound together, with the board's default workdir set to the local clone. The same seven profiles serve every board. Boards are hard-isolated, so a worker on one repository cannot see another repository's cards.

### 2.3 How the PM runs

The PM is an interactive chat session (Desktop or gateway) on the `if-pm` profile, one session per repository. This is the closest match to the original "main thread":

- A chat session that creates a card is subscribed to it automatically. When the card completes, blocks, or requests review, the session receives a message and a turn. This replaces the Claude Code completion notification.
- `clarify` works, so the run-configuration questions and the batched feedback questions still work.
- Background shells with a completion notice exist, so the CI watch and deploy watch stay "one background shell per merge".

Two alternatives were rejected for the first version. A PM that is itself a card can only be woken when all of its children are done, which does not fit a loop that reacts to each verdict. A cron-driven PM gets no notifications and cannot ask questions; it becomes useful later for unattended sweeps (section 8).

Known weakness: several PM sessions on one profile share that profile's memory. The PM skill will state that all run state lives on the forge and that the PM must not store per-repository facts in memory.

## 3. The card lifecycle

One card per issue, for the whole life of the issue. Checkpoints, rework and escalation are new runs of the same card. Each run is a fresh worker process in the same worktree and branch, and it sees the earlier attempts and the comment thread.

| issue-flow step | Claude Code mechanism | Hermes mechanism |
|---|---|---|
| Launch a worker | `Agent`, `subagent_type: issue-flow:issue-worker`, `isolation: worktree` | PM runs `cards.py launch`: creates local branch `issue/<n>-<slug>` from the base ref, creates the card with `--workspace worktree:<repo> --branch issue/<n>-<slug> --assignee if-worker`, sets `status:in-progress`, comments `worker launched: <card id>` |
| Handoff brief | Agent prompt | Card body, same fields in the same order (limit 8 KiB; the plan stays on the issue and the brief links it) |
| `pluginRoot` | Path passed in the brief | Path of the installed skill directory |
| Verdict `ready-to-merge` | Final message with verdict JSON | Worker calls `kanban_request_review(summary, metadata=<verdict JSON>)`; the card moves to `review`; the PM session wakes |
| Verdict `checkpoint` | Final message; PM spawns a replacement | Same call with `outcome: checkpoint`; PM posts the checkpoint comment and runs `reopen-review`; the same card runs again |
| Verdict `needs-feedback` | Final message | Worker calls `kanban_block(kind="needs_input")` with the verdict in the reason and a comment; PM wakes, sets `status:needs-feedback`, posts the question |
| Verdict `blocked` | Final message | `kanban_block(kind="capability")`; PM wakes and classifies it as before |
| Independent criteria check | `Agent`, `issue-flow:criteria-checker` | A separate card assigned to `if-checker`, in its own worktree detached at `headSha`. Its body holds only the criteria brief. It completes with the checker verdict JSON |
| Rework round | `SendMessage` to the same worker | PM comments on the card, then `reopen-review`; a fresh worker run reads the comment |
| Escalation to Opus | New `Agent` with `model: "opus"` | `cards.py escalate`: checks the issue has no `escalated:` or `escalated to Opus:` comment, posts `escalated: <reason>`, runs `hermes kanban set-model <card> <escalation model>`, re-queues the same card |
| Sub-merge | PM, `gh` | Unchanged. After the merge the PM completes the card; Hermes removes the worktree when it is clean and fully pushed |
| Worktree teardown | PM removes tree and harness branch by hand | Automatic on completion. The PM only deletes the local `issue/*` branch |
| Free the slot | In-memory table | Count of this repository's cards in `running` or `review` |

Board setting required: `kanban.review_dispatch: false`. Otherwise Hermes spawns its own reviewer with a bundled review skill on every card in `review`. With it off, `review` means "waiting for the PM gate". The setting is host-wide.

Why the checker is a separate card and not the built-in review lane: a review run sees the card's earlier attempts, including the worker's summary and verdict. The original's check is independent only because the checker never sees the worker's claims.

Order change at the C1 gate: none in logic. The PM still runs steps 1 and 1b before it creates the checker card.

## 4. What changes for each mechanism

### 4.1 Forge writes become scripts

Two small CLIs ship with the PM skill:

- `forge.py`: implements the abstract operations from `references/forge.md` that are error-prone when composed by hand. The first is `status-set`, which adds one `status:` label, removes every other, reads the issue back and fails if more than one remains. The original records the `→ status:batched` swap failing in three live runs; a script removes that class.
- `cards.py`: `launch`, `check`, `rework`, `checkpoint`, `escalate`, `finish`. Each does the Kanban call and the matching forge trace (label and comment) together, so a state change cannot land in one place and not the other.

The reused scripts (`state_cas.py`, `verify_ci_ran.py`, `verify_claim.py`, `gitea-ci-watch.sh`) are copied unchanged.

### 4.2 Things with no direct equivalent

| Original | Problem | Proposed handling |
|---|---|---|
| `SendMessage` to a running worker | No mid-run message channel to a card | Corrections go on the forge first (as now), then as a card comment. The worker runbook re-reads the tracking issue's `finding:` comments before it opens the PR and before verify. An urgent stop is `hermes kanban reclaim` |
| Base branch for a worktree | Kanban has no base-branch option; new branches come from the main checkout's `HEAD` | `cards.py launch` pre-creates the branch from the right ref |
| `.worktreeinclude` | Not supported | First step of the worker runbook runs a script that copies the listed files from the main checkout |
| `.claude/worktrees/` | Kanban uses `<repo>/.worktrees/<card id>` | Add `.worktrees/` to `.gitignore`. PM-owned worktrees (integration branch, dev) move to `.worktrees/` too |
| `.claude/settings.json` allow-list | Hermes has no per-repository allow-list | Approval mode is set on the worker profiles. Exact setting not verified (section 9) |
| `.claude/rules/*.md` with path globs | No equivalent | `steRule` in the brief already carries the path; quality rules are referenced from `AGENTS.md` |
| Per-spawn `model` | Delegated children take one model per profile | PM's children (locate, cross-check, batch review, log reads) all use the standard tier via `delegation.model` on `if-pm`. This matches the original tiers |
| `Workflow` tool | None | Worker uses `delegate_task` batches |
| `PushNotification` | None | `hermes send`, plus Desktop notifications |
| `claude mcp list`, plugin marketplaces (Phase 0 step 8) | Different CLI | `hermes mcp list`, `hermes mcp add` |
| `rtk` hook | Claude Code hook | Dropped in the first version |

### 4.3 Hooks

- `preflight.py` (SessionStart): becomes a script the PM runs as the first step of Phase 0. The digest format is unchanged. Only the hook wrapper is removed.
- `guard-spawn.py` (PreToolUse on `Agent`): three of its four rules guard Claude Code behaviours that do not exist in Hermes (fork spawns, named peers). The model rule moves into `cards.py escalate`, the only path that changes a card's model.

### 4.4 A new guard: read-only roles

Hermes toolsets are coarse: a profile that can run shell commands can also write. The checker, auditor and explorer must be read-only. A `pre_tool_call` shell hook on those profiles blocks `write_file`, `patch`, and shell commands that commit, push, or write to the forge. Hermes supports this hook and it fails closed.

### 4.5 Configuration files

`.issue-flow.json` and `.issue-flow.local.json` keep their schema, because a Claude Code PM rewrites them and has no rule to keep unknown keys. Hermes-only settings go in `.issue-flow.hermes.json`: committed, flat keys, with its own `pluginVersion`, the same pattern as the Codex port's `.issue-flow.codex.json`. A Hermes run leaves the shared file's `pluginVersion` unchanged. Machine-local values (board slug) go in the gitignored local file.

`concurrency` is enforced by the PM counting its own cards. `kanban.max_in_progress` is host-wide, not per board, so it is only a backstop across repositories. On this machine the derived default is at most 8.

### 4.6 The PM skill file

`SKILL.md` is 115 KB. Hermes loads it whole (about 30,000 to 40,000 tokens), the same cost as on Claude Code. The agent cannot edit a skill over 100,000 characters through its own skill tool, which is acceptable here because the file is maintained in the repository. The first version keeps one file so the rule-coverage check stays comparable. The original measured a split into stage files as 17% more PM tokens (#107).

### 4.7 Usage reporting

`usage.py` reads Claude Code transcripts and must be rewritten. Hermes stores tokens and cost per session in each profile's `state.db`, and worker sessions are tagged `source='kanban'`. Kanban runs themselves carry no token columns, and the join from a card run to its session is not verified.

## 5. Wire protocol: unchanged

The port must not change any of these. The full index is Appendix A of `extract-loop-references.md`.

- 17 labels, and the rule that an issue carries at most one `status:` label.
- Branches `epic/<n>-<slug>`, `batch/<n>-<slug>`, `issue/<n>-<slug>`.
- The `[skip ci]` token rules, the trigger commit subject, the squash and merge message rules.
- Comment prefixes: `finding:`, `worker launched:`, the escalation comment (see 5.1), `checkpoint <k>:`, `status repair:`, `applying:`, `needs human input:`, `Carried forward from`.
- The status issue title `issue-flow: session status — @<me>`, label `flow:status`, the `<!-- issue-flow:begin @<me> -->` marker block, the `<!-- issue-flow:convergence -->` line, `LAST_SWEEP`.
- Assignee as the claim, and the claim compare-and-set.
- Handoff brief field names and verdict JSON schemas.

`worker launched: <id>` is kept; the id is a card id. No other session messages it.

### 5.1 Compatibility with the Codex port

Compared against upstream 0.21.0 by diff and search. I did not read the Codex PM skill (132 KB) line by line, and nothing was run.

Identical in both: the 17 labels, the three branch patterns, the marker block and convergence marker, the status issue title, `state_cas.py`, `verify_ci_ran.py`, `verify_claim.py`, `labels.md`, `finding-policy.md`, the `[skip ci]` and merge-message rules, `checkpoint <k>:`.

Differences another operator can see:

| Item | Upstream 0.21.0 | Codex 0.2.0 | Hermes port |
|---|---|---|---|
| Escalation comment | `escalated to Opus: <reason>` | `escalated: <reason>` | Count either prefix. Write `escalated: <reason>`. See the note below |
| Digest line in the status block | none | `harness: codex <version>` | Write `harness: hermes <version>` |
| Two sessions on one forge login | no rule | A digest under 30 minutes old that this session did not write stops Phase 0 until the operator confirms the other session ended | Adopt the Codex rule |
| Harness settings file | none | `.issue-flow.codex.json`, committed | `.issue-flow.hermes.json`, committed; never read or write the Codex file |
| `worker launched:` id | `agentId` | `task_name` (`worker_<n>`) | card id |
| GitHub sub-merge | `--delete-branch` on the merge | PM deletes the member branch after it removes the worktree | Same as Codex: the worktree holds the branch until the card completes |
| GitHub sub-issue link | not specified | two `gh api` calls with the database id | Use the Codex form in `forge.py` |

The escalation prefix is a real mismatch between the two existing versions. Each counts only its own prefix, so an issue escalated under one harness and picked up by the other can be escalated a second time. The fix belongs upstream: both versions should count both prefixes. Until then the Hermes port counts both.

Decided 2026-12-01: each harness runs under a different person and GitHub account. The existing co-operator rules then apply unchanged: one status issue and marker block per login, and the assignee claim separates the PMs. The same-login rule stays as a safety net for two sessions started by mistake on one account. All Hermes profiles on this machine share the one account that belongs to this machine's operator.

Reusable from the Codex port:

- `scripts/worktree.py`: creates a worktree at `.worktrees/<task>` from a named base, copies `.worktreeinclude` files, and makes a detached check worktree. This covers the base-branch and `.worktreeinclude` gaps in 4.2. Kanban accepts an existing worktree path when the checked-out branch matches the card's branch, so `cards.py launch` can call this script first. To verify in the spike.
- `scripts/ci_wait.py` and `scripts/deploy_wait.py`: one JSON verdict line per run. Optional, because Hermes has background shells.
- `upstream.lock` and `scripts/upstream_sync.py`: record a port mode for each upstream file (`verbatim`, `patched`, `rewritten`, `new`, `dropped`) and check drift on each upstream release. The Hermes port should use the same mechanism.
- `hooks/guard-role.py` and `role-policy.json`: a per-role tool policy, the model for the read-only guard in 4.4.
- `docs/specs/pages/codex-harness.md`: the Codex port hit the same gaps (no worktree isolation, no per-spawn model, no question tool, no push notification) and records its answers with evidence.

## 6. Rule coverage

`evals/rule-inventory.json` holds 191 rules extracted from the PM skill, and `scripts/rule-coverage.py` checks a changed skill against them by exact text or recorded alias.

The port will carry a copy of the inventory with one added field per rule: `kept`, `reworded` (with an alias), or `replaced` (with the Hermes mechanism that now enforces it). I have not classified the 191 rules one by one yet. This document maps them by stage:

| Stage | Change |
|---|---|
| Phase 0 preflight, steps 1-10 | Reworded only: hook becomes a script, CLI names change |
| Phase 0 step 11, worktree and permission paragraphs | Replaced: Kanban creates worktrees; no `EnterWorktree` hazard |
| Phase 0 step 12, state recovery | Reworded: cards are rebuilt from the tracker; orphan worktrees are found under `.worktrees/` |
| Stage A0, A, filing gate | Kept |
| Stage B steps 1-4b | Kept; locate and cross-check agents become `delegate_task` children |
| Stage B step 5, launch | Replaced: `cards.py launch`. The fork paragraph is removed |
| Stage C, reading a notification | Replaced: Kanban events (`review_requested`, `blocked`, `completed`) |
| Stage C1 gate | Kept in logic; rework, checkpoint and escalation use the same card |
| Stage C2, D | Kept; watches are background shells; verifier is a card |
| Stage E, convergence, stop | Kept; push notification channel changes |
| Hard rules | Kept, except the allow-list and model-tier rules, which are reworded |

## 7. Repository layout

In `claude-plugins`, on a branch, beside the original:

```
hermes/issue-flow/
  install.sh                 creates the profiles, installs skills, sets config
  profiles/<role>/           SOUL.md and config fragment for each role
  skills/issue-flow-pm/      SKILL.md, references/, scripts/ (forge.py, cards.py, reused scripts)
  skills/issue-flow-worker/  runbook from agents/issue-worker.md
  skills/issue-flow-checker/ ...
  hooks/readonly-guard.py
  evals/rule-inventory.json  with the per-rule classification
```

`references/forge.md`, `ste.md`, `external-apis.md` and `finding-policy.md` are copied from `issue-flow/references/` by `install.sh`, so there is one source.

Hermes profile distributions package one profile each and there is no multi-profile bundle, so an install script is needed.

## 8. Phases

0. **Prerequisites.** `gh auth login`; choose the standard and escalation models; create the branch.
1. **Spike on a throwaway repository.** Prove the six platform behaviours in section 9 before writing the port. About ten cards, no real code.
2. **Core loop.** `if-pm`, `if-worker`, `if-checker`; `forge.py`, `cards.py`; the PM skill; the worker and checker runbooks. Exit test: one three-member batch on a test repository, from triage to an open batch PR, with one forced rework and one forced escalation.
3. **Deploy stage.** `if-verifier`, deploy watch, usage report.
4. **The other skills.** `spec-to-issues` and `spec-update` (mechanical), then `project-planner` and `project-inherit` (the scaffold must write `AGENTS.md` as well as the `.claude/` files, so both harnesses work), then `project-review` with its three profiles. `repo-mirror` is portable as it is.
5. **Evals.** `run-evals.py` calls `claude -p` for every run and needs a Hermes runner.
6. **Interop test.** A Claude Code PM and a Hermes PM on one repository at the same time.
7. **Later.** GitHub webhooks to wake the PM (GitHub must be able to reach this machine on the webhook port), and a cron sweep for unattended runs.

## 9. Not verified yet (the spike list)

1. With `review_dispatch: false`, a card in `review` stays there, and `reopen-review` starts a fresh worker run in the same worktree and branch.
2. The "active PR" guard: Hermes may refuse to re-run a card whose recent comments contain a PR URL. If so, card comments must use `#<n>` and not URLs.
3. A Desktop chat on `if-pm` is woken by `review_requested`, `blocked` and `completed` for cards it created through the CLI (the documented auto-subscription is for the `kanban_create` tool; `cards.py` may have to subscribe explicitly).
4. `set-model` on a card that already ran takes effect on the next run.
5. A second worktree for the checker, detached at the PR head, while the worker's worktree holds the branch.
6. How a headless worker handles a shell command that needs approval, and which profile setting avoids a stall.
7. A card created with `--workspace worktree:<existing path>` runs in a worktree that `worktree.py` made beforehand.

Also open: whether two sessions on different profiles get separate browsers. Until tested, the "one browser-driving agent at a time" rule stays.

## 10. Decisions needed

1. Standard-tier and escalation-tier model names.
2. Location: `hermes/` in `claude-plugins` (assumed above) or a separate repository.
3. Escalation comment: make upstream and the Codex port count both `escalated:` and `escalated to Opus:` (recommended), or leave them as they are.
4. Profile name prefix `if-` (assumed above).

## 11. Team roster beyond issue-flow

Requested 2026-12-01: a roster for a full software company covering web, mobile and desktop apps. Proposal, not built.

Principle: a profile is for a role that needs its own identity (it talks with the operator, is consulted, or reviews independently). A build specialty is a skill pinned to an `if-worker` card, because issue-flow allows one writer per worktree and every profile runs on the same underlying models.

### 11.1 Profiles

| Profile | Role | Used in issue-flow at | Also a general teammate |
|---|---|---|---|
| `if-pm` | Delivery manager: triage, batches, gates, merges | The loop | no |
| `if-worker` | Builds one issue, with one or more specialty skills | Stage B | no |
| `if-checker` | Independent acceptance-criteria check | Stage C1 | no |
| `if-verifier` | Checks a deployment in a browser | Stage D | no |
| `if-explorer`, `if-auditor`, `if-scribe` | User-viewpoint QA, code audit, manual and E2E tests | `project-review` | no |
| `product-manager` | Requirements, scope, priorities, spec | `project-planner`, `spec-update`, parked product questions | yes |
| `architect` | System design, stack, interfaces, ADRs | Planning; plan consults; batch review | yes |
| `ux-designer` | Flows, mockups, copy, accessibility | Planning; plan consults on UI issues; UI review | yes |
| `db-designer` | Data model, migrations, query design | Planning; plan consults on schema issues; migration review | yes |
| `security-reviewer` | Threat review, auth, secrets, dependencies | Batch review; plan consults on auth and data issues | yes |
| `devops` | CI, deploy wiring, environments, release | Epic 0 foundation; deploy failures classed config or infra | yes |

The first seven are the issue-flow roles from section 2.1. The last six are general profiles: they appear as Bots, can share a planning group chat with the operator, and take consult and review cards from the PM. None of them merges, relabels or decides a gate.

### 11.2 Worker skills

Pinned per card by the PM from what the issue touches: `web-frontend`, `backend-api`, `database`, `mobile-ios`, `mobile-android`, `mobile-cross-platform`, `desktop`, `infra-ci`, `testing-e2e`.

The same skills are installed on `architect` and the reviewers, so a review of a mobile batch loads the mobile skill.

### 11.3 Limits

- This machine is Linux on ARM64. It cannot build or run iOS, macOS or Windows targets, and Android tooling on ARM64 Linux is not verified. A worker can write that code but cannot run its local suite here. issue-flow relies on the local suite for each sub-issue and runs CI once per batch, so those platforms need either a CI runner on the right OS with `prGranularity: per-issue`, or a build machine the worker can reach.
- Each consult or review card is a full agent run. The PM requests one only when the plan touches that area.
- Six general profiles on one machine share 16 GB of memory with the workers. The dispatcher's derived cap is at most 8 concurrent cards.
- Skill content has to be written and maintained. A thin skill adds little over the base model.

### 11.4 Order

After the core loop passes its exit test (phase 2): `architect`, `ux-designer`, `db-designer` and the three web skills first, then the rest. The planning group chat does not depend on issue-flow and can be set up earlier.

### 11.5 Scope decided 2026-12-01

The operator does web development primarily. First build: the profiles in 11.1 and the skills `web-frontend`, `backend-api`, `database`, `infra-ci`, `testing-e2e`. The mobile and desktop skills are deferred until there is a project that needs them, and with them the build-machine question in 11.3.

### 11.6 Stack inputs (2026-12-01)

- Backend varies by project. The current migration target is serverless on AWS.
- Frontend: Vue or React, with Tailwind CSS and shadcn/ui where possible (shadcn/ui is a React library; Vue projects use the shadcn-vue port).
- Databases: DynamoDB, MySQL, PostgreSQL.
- Test tooling, hosting and CI vary by project. CI is usually GitHub Actions. Runner cost is to be kept as low as possible.

Consequences for the skills:

- Each skill is a short hub with one reference file per technology (`react.md`, `vue.md`, `dynamodb.md`, `mysql.md`, `postgresql.md`, `aws-serverless.md`), loaded only when the issue needs it. Project-specific choices (framework version, test command, IaC tool) stay in the repository's `AGENTS.md` and spec, not in the skill.
- AWS falls under `references/external-apis.md`: interfaces are read from current documentation, and any call that creates, deletes or changes a resource is confirmed with the operator first. Worker profiles get no AWS write credentials; deployment goes through CI.
- Local verification for serverless work uses emulators in Docker (DynamoDB Local, and LocalStack or SAM local where the project uses them). Docker is installed on this machine. Not yet tested here.

Runner cost:

- The batch model already limits provider CI to one run per batch; sub-issue commits carry `[skip ci]` and are verified locally.
- Option: register this machine as a self-hosted GitHub Actions runner for private repositories. Jobs on a self-hosted runner use no billed minutes. Limits: ARM64 only, shared capacity with the agents, and it must not be attached to a public repository that accepts fork pull requests.
- Option: where a repository has no CI, issue-flow's local batch gate (the PM runs the full suite on the integration branch) is the gate.

### 11.7 Decisions (2026-12-01)

- AWS projects use AWS Amplify, CDK or the Serverless Framework, depending on the project. The `aws-serverless` reference gets one file per tool; each repository's `AGENTS.md` names the one it uses.
- This machine will not be a self-hosted Actions runner. Runner cost is controlled by the batch model (one CI run per batch) and by local verification of sub-issues.

## 12. Model tiers (decided 2026-12-01)

The operator's rule: the PM chooses the model for each task by what the task needs, and mechanical work must not run on the top model. This differs from upstream, where each agent definition fixes its model and the PM may not override it.

| Tier | Model (initial) | Used for |
|---|---|---|
| none | no model | Anything a script can do: label swaps, branch and worktree handling, renames, CI and deploy waits |
| light | `claude-haiku-5-5` | Mechanical issues with no logic change (renames, config bumps, text edits), log and thread reads, locate passes, the batch cross-check of plan comments |
| standard | `claude-sonnet-5-5` | Default for workers, the criteria checker, the deploy verifier, reviews |
| strong | `claude-opus-5-5` | Escalation after a failed re-check or a technical block; issues the PM judges hard at plan time |
| PM | `claude-fable-5-2` (the current default profile model) | The PM session only |

Rules:

- Tier names, not model names, appear in the skill. `.issue-flow.hermes.json` maps tier to model, so a model change is one edit.
- The PM states the tier and a one-line reason in the plan comment. The card is created with that model.
- The criteria checker never runs below `standard`, whatever the worker's tier: it is the guard against a cheap worker's partial fix.
- A `light` worker that fails goes to `standard` first. That step is not the escalation. The one-escalation rule applies to the move to `strong`.
- Model names are taken from this machine's provider model list on 2026-12-01. Whether each one is usable with the configured Anthropic login is checked in the spike.
