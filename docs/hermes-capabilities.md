# Hermes Agent capabilities — verified facts for the issue-flow port

- **Checked with:** Hermes Agent v1.1.2, commit `d8778557d325`, on 2027-01-01 (contract 12.196). The check read the source. It covered only the facts that a skill, a script or a hook of this repository uses. Each section says so, or says "Not used here".
- **First verified against:** Hermes Agent v0.23.5 (2026.9.24), git checkout `a428f5344f` at `~/.hermes/hermes-agent` (abbreviated `$SRC` below). A `file:line` is of v0.23.5, unless the text names v1.1.2.
- **Method:** read-only. Source files, bundled docs (`$SRC/website/docs/...`), `hermes <cmd> --help`, and a read-only open of `~/.hermes/state.db`. No config, profile, board, task, cron job or plugin was created or changed.
- **Evidence notation:** `file:line` is relative to `$SRC`. "docs" = `$SRC/website/docs/user-guide/features/<name>.md` unless a longer path is given. Online equivalents live under `https://hermes-agent.nousresearch.com/docs/user-guide/...`.
- **Markers:** **NOT VERIFIED** = could not be confirmed from a primary source. **DOES NOT EXIST** = searched for and absent. **DOC/SOURCE MISMATCH** = docs say one thing, code does another; the code is what runs.

---

## 1. Kanban workspaces (git worktree on a named branch)

Checked with v1.1.2 on 2027-01-01. Changed in v1.1.2: a clean and pushed worktree also stays when it has submodule work, an embedded repository, ignored files that Hermes cannot scan or private refs (`worktree_retention.py`, `removal_blocker`). Each branch that starts with `wt/` is deleted with its tree.

**Answer: partially.** A card can run in a git worktree on a named branch, but there is **no base-branch parameter**, and the `kanban_create` tool has **no branch parameter** at all.

**CLI syntax** (`hermes kanban create --help`):

```bash
hermes kanban --board <slug> create "<title>" \
  --assignee worker \
  --workspace worktree:/abs/path/to/repo \   # repo root => <repo>/.worktrees/<task-id>
  --branch issue-123-fix-login \
  --body-file spec.md
# forms: --workspace scratch | worktree | worktree:<path> | dir:<path>
# bare `worktree` needs the board's default_workdir; `--project <id|slug>` anchors under the project's primary repo
```

**`kanban_create` tool params** (`tools/kanban_tools_schemas.py:386-521`): `title`, `assignee` (both required), `body`, `parents`, `tenant`, `priority`, `workspace_kind` (`scratch|dir|worktree`), `workspace_path`, `project`, `triage`, `idempotency_key`, `max_runtime_seconds`, `initial_status`, `skills`, `goal_mode`, `goal_max_turns`, `completion_contract`, `model`, `provider`.
- **DOES NOT EXIST:** `branch` / `branch_name` on the tool (handler passes none: `tools/kanban_tools.py:1150-1168`). Also no `max_retries` on the tool. A PM agent that needs a specific branch name must shell out to `hermes kanban create --branch ...`, or use a Project binding (deterministic branch, see §2).

**Base branch — DOES NOT EXIST as an option.** `_ensure_git_worktree` (`hermes_cli/kanban_db_workspace.py:689-705`):
- branch already exists → `git worktree add <target> <branch>` (checked out as-is);
- branch missing → `git worktree add -b <branch> <target> HEAD` — i.e. based on **whatever HEAD the main checkout is on**.
- Consequence: to base a worker branch on an integration branch, the PM must pre-create it (`git branch issue-123 integration/batch-7`) before the card dispatches, then pass `--branch issue-123`.
- Default branch name when none is given: `wt/<task-id>` (`kanban_db_workspace.py:721`).

**Who creates the worktree: the dispatcher.** `kanban_db_dispatch.py:2131-2145` calls `_resolve_worktree_workspace` after the claim and before spawn, then persists `workspace_path` and `branch_name`. A failure is booked as `spawn_failed` ("workspace: …").
- **DOC/SOURCE MISMATCH:** docs `kanban.md:137` say "Worker-side `git worktree add` creates it"; `KANBAN_GUIDANCE` keeps a worker-side fallback ("for a worktree kind with no `.git`, `git worktree add …`", `agent/prompt_builder.py`).

**Where it lives** (`kanban_db_workspace.py:715-784`):
- `worktree:<repo root>` or bare `worktree` with board `default_workdir` → `<repo>/.worktrees/<task-id>`;
- `worktree:<other abs path inside a repo>` → exactly that path;
- bare `worktree` with no `default_workdir` → error ("has workspace_kind=worktree but no workspace_path, and board … has no default_workdir set");
- relative paths rejected.

**Removal:**
- **On completion** (`_cleanup_workspace`, `kanban_db_workspace.py:362-423`; `_cleanup_worktree_workspace`, `:426-496`): the worktree is `git worktree remove`d (no `--force`) **only when the tree is clean AND every commit is reachable from a remote-tracking ref**. Dirty or unpushed → preserved. The auto-generated `wt/<id>` branch is deleted with it; **custom branch names are kept** (`:492-494`).
- Deferred while the task has non-terminal children (`:382-388`) or another non-terminal task (any board) uses the same path (`:239-252`, event `workspace_cleanup_deferred_shared`).
- **On archive:** same hook (`kanban_db.py:3832`).
- **`hermes kanban gc`:** backstop for archived tasks' worktrees, same safety predicate (`hermes_cli/kanban_ops.py:304-330`).
- **DOC/SOURCE MISMATCH:** docs `kanban.md:137` say worktrees are "Preserved on completion"; code removes clean, fully-pushed ones.
- A card in `review` keeps its workspace (cleanup runs on `complete_task`).

**Two cards sharing one worktree/branch: partially.**
- Supported path: a second card with `--workspace worktree:<abs path of the EXISTING worktree> --branch <same branch>` reuses it when the checkout's current branch equals the card's branch (`kanban_db_workspace.py:754-757`).
- If the branch differs, the card silently falls back to its own `<repo>/.worktrees/<new-id>` (`:758-768`).
- A second card with the same branch but a *different* path will hit `git worktree add <path> <branch>` on a branch already checked out elsewhere — git refuses this, so expect `spawn_failed` (git behaviour; **NOT VERIFIED** by execution).
- No locking between cards sharing a path; serialise them with a parent link.
- **Simpler for "checkpoint re-spawn" and "escalate to a stronger model":** keep the *same card*. Every new run of a card is a fresh worker session in the same persisted worktree and branch, and sees "Prior attempts" in its context. Change the model with `hermes kanban set-model` first (§7), then `unblock` / `reclaim` / `reopen-review`.

---

## 2. Boards + Projects

Checked with v1.1.2 on 2027-01-01. A board whose `board.json` has a `project_id` makes a project worktree for a card without `--workspace` (`kanban_db.py`, `create_task`). The dashboard writes this key. The `hermes project` commands do not.

**Answer: yes.** Two independent bindings, stored in the board's `board.json` (`hermes_cli/kanban_db_boards.py:38-54`): `default_workdir` and `project_id`.

```bash
# Board with a repo directory
hermes kanban boards create myrepo --name "My Repo" --default-workdir /abs/path/repo [--switch]
hermes kanban boards set-default-workdir myrepo /abs/path/repo     # omit path to clear
hermes kanban --board myrepo list                                   # per-call board selection

# Project (per-profile state) bound to a board
hermes project create "My Repo" /abs/path/repo --slug myrepo --board myrepo
hermes project bind-board <project-id|slug> <board-slug>            # omit board to unbind
```

**What a task inherits** (`kanban_db.py:1198-1259`, `:1031-1072`):
- `default_workdir` is inherited **only by `dir` and `worktree` tasks** with no explicit path. A `scratch` task never inherits it (it would point cleanup at the source tree).
- A **project-bound board** upgrades a task created with no `--workspace` to a worktree at `<project primary repo>/.worktrees/<task-id>` with deterministic branch `<project-slug>/<task-id>[-<title-slug ≤40 chars>]` (`hermes_cli/projects_db.py:480-485`). An explicit `--workspace scratch` opts out.
- An unresolvable project id/slug silently degrades to an ordinary scratch task (`kanban_db.py:1060-1063`).
- Children created by a worker via `kanban_create` inherit the worker card's project when no workspace args are passed (`tools/kanban_tools.py:1147-1149`).
- Projects are **per-profile** (`hermes project --help`: "State is per-profile"); the repo path is stored absolute on the task so the dispatcher needs no projects.db access.
- Board resolution order: `--board` > `HERMES_KANBAN_BOARD` > `~/.hermes/kanban/current` > `default` (docs `kanban.md:192-199`). Boards are hard-isolated: own DB at `~/.hermes/kanban/boards/<slug>/kanban.db`; no cross-board links.
- Docs also list a config key `kanban.default_workdir` (`kanban.md:1017`); it is not in `config_defaults.py`'s kanban block. The board-level `board.json` value is what the code reads. Treat the config key as **NOT VERIFIED**.

---

## 3. Statuses and the review flow

Checked with v1.1.2 on 2027-01-01. The facts on a hold of a `ready` card and on `unblock` are in section 12.195 of the contract.

**Statuses** (`hermes_cli/kanban_workflow.py:114-142`): `triage`, `todo`, `scheduled`, `ready`, `running`, `blocked`, `review`, `done`, plus `archived`. (Docs `kanban.md:131` omit `scheduled`.)

| Verb (CLI / tool) | Transition | Notes |
|---|---|---|
| `request-review <id> [--summary] [--reviewer PROFILE] [--metadata JSON] [--force]` / `kanban_request_review(summary, reviewer?, metadata?, artifacts?)` | `running`/`ready` → `review` | Not a block; no block-loop accounting. Records implementer + reviewer on the `review_requested` event (`kanban_db.py:3259-3380`). |
| `request-changes <id> <reason>` / `kanban_request_changes(reason)` | active review run → back to the **original implementer** (`ready`/`todo`) | Only valid from a run claimed out of `review` (`kanban_db.py:3411-3470`). |
| `reopen-review <id>... [--reason]` | `review` → `ready`/`todo` | Operator-side "changes requested" without a reviewer run; restores the implementer (`kanban_db.py:3601-3632`). |
| `complete` / `kanban_complete` from a review run | `review` → `done` | This is the approval. |

**Who picks up a card in `review`:** the dispatcher claims it (`claim_review_task`, `kanban_db.py:2206-2233`) and spawns **the card's current assignee** with the bundled `sdlc-review` skill force-loaded (`kanban_db_dispatch.py:2147-2150`; skill at `skills/devops/sdlc-review/`). Controlled by `kanban.review_dispatch` (default `true`; `false` = human-only review).

**Can a different profile review: yes.** Pass `--reviewer checker` / `reviewer="checker"` — the task is reassigned to that profile before review dispatch (`kanban_db.py:3340-3343`). Without it, the assignee stays the implementer profile, so **the implementer's own profile reviews in a fresh run**. On re-review the reviewer defaults to the one recorded on the latest `changes_requested` event (`:3314-3322`). There is no automatic reviewer selection or per-board default reviewer — **DOES NOT EXIST**.

**Limit on review rounds: DOES NOT EXIST.** No round counter was found (grep for review round/limit keys in `hermes_cli/kanban*.py`, `tools/kanban*.py` returned nothing). Review transitions deliberately preserve `consecutive_failures` and skip block-recurrence accounting. Issue-flow must count rounds itself (e.g. count `changes_requested` events from `hermes kanban show --json`).

Other relevant behaviour:
- The review lane ignores the `recent_success` and `active_pr` respawn guards (docs `kanban.md:1041`).
- A card with a PR URL in a recent comment is **not re-spawned in the `ready` lane** (`active_pr` guard) unless handed to a *different* profile — relevant to "re-spawn a fresh worker on the same branch".

---

## 4. Kanban lifecycle plugin hooks

Not used here.

Complete list (`hermes_cli/plugins.py:171-190`; docs `hooks.md:1992-2016`). All are **observers** (return values ignored) and fire after the DB commit.

| Hook | Fires in | Payload (kwargs) |
|---|---|---|
| `kanban_task_claimed` | dispatcher, right before spawn | `task_id`, `profile_name`, `board`, `assignee`, `run_id` |
| `kanban_task_completed` | whichever process completed (normally the worker) | common + `summary` |
| `kanban_task_blocked` | whichever process blocked (normally the worker) | common + `reason` |
| `on_kanban_worker_spawned` | dispatcher (inside the dispatch lock — keep fast) | common + `worker_pid`, `workspace_path` |
| `on_kanban_worker_exited` | dispatcher (tick-derived, dead-PID reclaim) | common + `worker_pid`, `exit_kind`, `exit_code`, `outcome`, `retry_status` |
| `on_kanban_worker_stale_claim` | dispatcher | common + `worker_pid`, `heartbeat_stale`, `retry_status` |
| `on_kanban_task_updated` | whichever process committed the write | common + `changed_fields` (names only) |
| `on_kanban_dispatch_tick` | dispatcher, after lock release | `board`, `profile_name`, `dry_run`, `outcome` (`ok|skipped_locked|idle`), `result` (DispatchResult) |

**Review transitions / general status changes: DOES NOT EXIST as a hook.**
- `request_review`, `request_changes`, `reopen_review_task`, `unblock`, promote, archive fire no plugin hook.
- `kanban_task_claimed` fires only from `claim_task` (`kanban_db.py:2202`); `claim_review_task` (`:2206-2233`) fires nothing, so a **review-lane claim is not observable** via that hook (`on_kanban_worker_spawned` still fires for it).
- `on_kanban_task_updated` is called only for assignee changes, model/reasoning overrides, and result/summary edits (`kanban_db.py:1483, 1516, 3121`) plus dashboard field editors.
- Workaround: poll `task_events` (`hermes kanban watch --kinds …`, `hermes kanban show --json`) — event kinds include `review_requested`, `changes_requested`, `review_reopened` — or use gateway notification subscriptions, which do wake on `review_requested` (§9).

Process split matters: register in the dispatcher's profile (the gateway that runs the dispatcher) to see claims/spawns; completed/blocked fire in the worker's profile process.

---

## 5. General hooks; blocking a tool call; plugin scope; shell hooks

Checked with v1.1.2 on 2027-01-01. The shell hook code is now the package `agent/shell_hooks/`. The names of the guarded tools are in section 12.193 of the contract.

Hermes has four hook systems (docs `hooks.md:9-16`): gateway hooks, plugin hooks, shell hooks, outbound webhooks.

**Plugin hook names — complete list (50), from `hermes_cli.plugins.VALID_HOOKS`** (`hermes_cli/plugins.py:115`):
`agent_loop_stopped`, `api_request_error`, `gateway_platform_event`, `kanban_task_blocked`, `kanban_task_claimed`, `kanban_task_completed`, `on_human_input_request`, `on_human_input_resolved`, `on_interim_message`, `on_kanban_dispatch_tick`, `on_kanban_task_updated`, `on_kanban_worker_exited`, `on_kanban_worker_spawned`, `on_kanban_worker_stale_claim`, `on_room_member_activity`, `on_session_delete`, `on_session_end`, `on_session_finalize`, `on_session_open`, `on_session_prompt`, `on_session_prompt_settled`, `on_session_reset`, `on_session_start`, `on_skill_lifecycle`, `on_stream_delta`, `on_stream_end`, `on_stream_start`, `post_api_request`, `post_approval_response`, `post_auxiliary_call`, `post_compaction`, `post_curator_run`, `post_gateway_admission`, `post_llm_call`, `post_tool_call`, `pre_api_request`, `pre_approval_request`, `pre_auxiliary_call`, `pre_command`, `pre_gateway_dispatch`, `pre_llm_call`, `pre_tool_call`, `pre_transcription`, `pre_verify`, `subagent_start`, `subagent_stop`, `transform_api_error_classification`, `transform_llm_output`, `transform_terminal_output`, `transform_tool_result`.

**Can `pre_tool_call` deny a tool call: yes** (docs `hooks.md:556-599`). Callback gets `tool_name`, `args`, `task_id`, `**kwargs`; return one of:
- `{"action": "block", "message": "<non-empty reason>"}` — tool is short-circuited, message returned to the model as the error;
- `{"action": "approve", "message": "...", "rule_key": "..."}` — escalate to the human-approval gate (denial/timeout fails closed);
- `{"action": "modify", "args": {...}}` — shallow-merge argument rewrite.
- Precedence `block` > `approve`. A `pre_tool_call` callback that times out (`plugins.hook_callback_timeout`, default 30 s) or raises **fails closed** (`plugins_dispatch.py:58-60`).
- `pre_verify` can keep the agent going at the finish gate (`{"action":"continue","message":...}`), bounded by `agent.max_verify_nudges` (default 3).

**Plugin install: per profile vs global**
- Layout: `<plugin>/plugin.yaml` + `__init__.py` exposing `register(ctx)`; hooks via `ctx.register_hook(name, fn)`.
- Location: `~/.hermes/plugins/<name>/` (root home) or a profile's own `~/.hermes/profiles/<p>/plugins/<name>/`; the profile's copy wins a same-name conflict (docs `plugins.md:926-928`).
- Enablement is **per profile**: nothing loads until the name is in that profile's `plugins.enabled` (docs `plugins.md:176`). Commands: `hermes -p <profile> plugins install <catalog-name|git-url|owner/repo> [--enable]`, `hermes -p <profile> plugins enable <name>`.
- Project-local plugins (`./.hermes/plugins/`) are **not loaded** by the gateway that runs sessions (docs `plugins.md:97-101`).
- Dependency preparation reads the union of every profile's `plugins.enabled` (docs `plugins.md:541-548`). Exact isolation of in-process plugin code between profiles on a multiplexed gateway: **NOT VERIFIED** beyond that paragraph.

**Shell hooks: yes, they exist** (docs `hooks.md:2020-2171`). Profile `config.yaml`:

```yaml
hooks:
  <event_name>:                  # any VALID_HOOKS name
    - matcher: "<regex>"         # optional; pre/post_tool_call only (matches tool name)
      command: "<shell command>" # required; shlex.split, shell=False
      timeout: <seconds>         # default 60, max 300
      fail_closed: <bool>        # pre_tool_call only; default false
hooks_auto_accept: false
```

- stdin JSON: `hook_event_name`, `tool_name`, `tool_input`, `session_id`, `cwd`, `profile`, `extra` (incl. `extra.kanban_task_id` for a kanban worker's own card).
- Block a tool: stdout `{"decision":"block","reason":"..."}` or `{"action":"block","message":"..."}`, **or exit code 2** (stderr = message). Claude-Code-compatible.
- Consent: each `(event, command)` pair needs approval in `<profile home>/shell-hooks-allowlist.json`. Only a foreground `hermes chat` prompts; gateway/cron need `--accept-hooks`, `HERMES_ACCEPT_HOOKS=1`, `hooks_auto_accept: true`, or a manual allowlist entry (docs `hooks.md:2256-2283`). `gateway/session_kanban.py:57` sets `accept_hooks=True` in the kanban worker context; what that implies for unapproved hooks is **NOT VERIFIED**.
- CLI: `hermes hooks list | test <event> [--for-tool X] [--payload-file F] | revoke <command> | doctor`.

**Gateway hooks** (`~/.hermes/hooks/<name>/HOOK.yaml` + `handler.py`, gateway only, events like `agent:start`, `session:end`, `command:*`) cannot block tools. **Outbound webhooks** (`hooks.outbound:` list with `url`, `events`, `secret_env`, `matcher`, `timeout`) push signed JSON for any plugin-hook event.

---

## 6. PR completion contracts

Not used here.

**Flag:** `--completion-contract CONTRACT` on `hermes kanban create`; tool param `completion_contract`. Values (`hermes_cli/kanban_pr_acceptance.py:23-28`): `local-only` (default), `OWNER/REPO`, or an exact `https://github.com/OWNER/REPO/pull/N` URL. GitHub.com only (GitHub Enterprise not covered).

**`metadata.published_pr`:** the PR URL the worker passes in `kanban_complete(metadata={"published_pr": "https://github.com/OWNER/REPO/pull/N"})`. With an `OWNER/REPO` contract, the first matching URL **permanently rebinds** the card's contract to that exact PR (`hermes_cli/kanban_pr_acceptance_store.py:22-31`); a retry cannot swap in a different PR.

**Gate semantics** (`collect_acceptance`, `kanban_pr_acceptance.py:138-225`), applied at the shared `complete_task` boundary (worker tool, CLI, review approval, dashboard):
1. PR must be `OPEN` or `MERGED` (`:163`).
2. Required checks = classic branch protection `requiredStatusChecks` on the PR's **base branch** (`baseRefName`) ∪ active ruleset `required_status_checks` for that branch (`:165-173`). The base branch is whatever the PR targets — default branch is not special.
3. Each required context must have a `success` check run or commit status on the **exact current head SHA**; missing, pending, failed, stale, skipped/neutral → rejected.
4. PR head/base re-read at the end; a change → `stale`.
5. `gh` runs as the **assignee profile's** login (`GH_TOKEN`/`GITHUB_TOKEN`/`GH_CONFIG_DIR` from that profile's `.env`); a profile with no login is refused (`classification=auth`), never falls through to `~/.config/gh` (`:85-121`).
6. Rejection keeps the card active with its workspace; a `pr_acceptance` event stores the receipt; `last_failure_error` gets the next step.

**PR to a non-default branch with CI intentionally skipped (`[skip ci]`): the card CANNOT complete under a PR contract.**
- If the target (integration) branch has **no required checks**: rejected with "No repository-required checks are configured; explicitly use a local-only contract for non-CI tasks." (`kanban_pr_acceptance.py:175-177`). "Zero-run acceptance" is never accepted (docs `kanban.md:64-66`).
- If the target branch **does** have required checks but `[skip ci]` suppressed them: the contexts are `missing` → rejected.
- No force/override path through the gate was found (`complete --force` only overrides the live-claim guard). The contract cannot be changed with `hermes kanban edit` (flags: title, body, priority, result, summary, metadata).
- **Design consequence:** issue-flow sub-PR cards (worker PR → integration branch, `[skip ci]`) must use `local-only` and record the PR URL in ordinary metadata/comments. A PR contract fits only the final batch PR, and only if its base branch has required checks.

---

## 7. Per-task model override and per-profile model

Checked with v1.1.2 on 2027-01-01.

**Per task:**
```bash
hermes kanban create "hard refactor" --assignee coder --model <model> --provider <provider>
hermes kanban set-model <task_id> <model> [--provider <provider>]   # takes effect on the next dispatch
hermes kanban set-model <task_id> none                              # clear
```
Tool: `kanban_create(model=..., provider=...)`; `provider` requires `model`. A `reasoning_effort` override also exists at the DB layer (`kanban_db.py:1165`); its CLI surface is **NOT VERIFIED**.

**Change on a card that already ran: yes.** `_set_task_override` (`kanban_db.py:1503-1516`) refuses only `archived` tasks; the help text says "takes effect on the next dispatch". Escalation re-run = `set-model`, then re-queue the same card (`unblock`, `reclaim`, `reopen-review`, or drag `done→ready`). **DOES NOT EXIST:** a `kanban_*` tool for changing the model — set-model is CLI/dashboard only, so a PM agent must shell out. `hermes kanban reassign <id> <profile> [--reclaim]` moves a card to a different profile instead.

**Per profile:** each profile has its own `config.yaml`; the dispatcher injects the profile's `HERMES_HOME` (`kanban_db_dispatch.py:2742-2743`).
```bash
hermes -p worker config set model.default <model>     # or the alias: worker config set model.default <model>
hermes -p worker model                                 # interactive provider+model picker
```
(docs `profiles.md:194, 307`; `kanban.md:687-701`). The exact key for the provider (`model.provider`) is **NOT VERIFIED** — use `hermes -p <name> model` or check `hermes -p <name> config show`.

---

## 8. What a kanban worker is told

Checked with v1.1.2 on 2027-01-01. The tool `kanban_block` adds no card comment. Only the command `hermes kanban block` adds `BLOCKED: <reason>` (`hermes_cli/kanban.py`, `_commented`).

**Worker context** = what `kanban_show()` returns / `hermes kanban context <id>` prints (`hermes_cli/kanban_db_context.py`):
- header: task id + title, assignee, status, tenant, workspace kind + path, max runtime, branch;
- `## Body`;
- `## Attachments` (filename + absolute path; 25 MB per upload);
- `## Prior attempts on this task` (closed runs: outcome, profile, summary, error, metadata);
- `## Parent task results` (each **done** parent's latest completed-run summary + metadata, with relative age);
- `## Recent work by @<assignee>` (5 latest completed runs on other tasks);
- `## Comment thread`.

**Size caps** (`kanban_db_context.py:22-27`) — truncated with a visible marker, not rejected:

| Item | Cap |
|---|---|
| Task body | **8 KiB (8,192 chars)** |
| Each summary / error / metadata / result | 4 KiB |
| Each comment | 2 KiB |
| Prior attempts shown | newest 10 |
| Comments shown | newest 30 |

**v1.1.2** (`d8778557d325`): the character caps of this table apply only when the whole context has more than 100,000 characters (`render_worker_context` in `hermes_cli/kanban_db_context.py`, `DEFAULT_RESULT_SIZE_CHARS` in `tools/results.py`). They count characters (`_ctx_cap`). The two "newest" rows apply always (`_ctx_tail`).

### A comment during a run (v1.1.2, `d8778557d325`)

| Fact | File and function |
|---|---|
| A new comment on the card of a run goes into the turn that runs. The text starts `New note on your kanban task from the operator (delivered mid-run).`, or `New notes` for more than one. It has the whole text of each comment | `tools/kanban_tools.py`, `inject_new_comments_from_env` |
| The look comes at most each 6 seconds, when the agent records activity | `tools/kanban_tools.py`, `_COMMENT_POLL_MIN_INTERVAL_SECONDS`; `agent/activity_tracking.py`, `_touch_activity`; `agent/tool_executor.py`, `_run_tool_activity_heartbeat` |
| The message is delivered after the tool call batch that runs. Nothing interrupts the run | `agent/interrupt_control.py`, `steer` |
| The first look of a run only sets the mark. A comment from before it gives no message. One that comes after the context was built and before that look is in neither | `inject_new_comments_from_env`; `gateway/session_kanban.py` builds the context |
| A comment by the profile of the run is left out | `inject_new_comments_from_env`, `_persisted_identity` |
| A `delegate_task` child gets none | `inject_new_comments_from_env`, `_is_dispatcher_owned_worker` |
| An error of the board, and of the delivery, is only logged at debug level. The writer of the comment learns nothing | `inject_new_comments_from_env` |
| `unblock --reason` and `reopen-review --reason` add a comment: `UNBLOCK: <reason>` and `CHANGES REQUESTED: <reason>` | `hermes_cli/kanban.py`, `_commented`, `_cmd_reopen_review` |

No create-time body limit was found. In a context over the limit, the card context does not show the text beyond 8 KiB, and its marker names `kanban_show` for the rest. Put long specs in an attachment, a file in the repo, or a pinned skill. The `kanban_create` tool also redacts secrets in title/body.

**Auto-injected system prompt:** `KANBAN_GUIDANCE` (`agent/prompt_builder.py:263-340`, ~6.6 K chars), injected only for the dispatcher-spawned worker that owns the task (`agent/agent_init.py:1025-1027`). It covers lifecycle, orchestrator mode, "do NOT call `clarify`", "do not shell out to `hermes kanban`", "do not use `delegate_task` as a board substitute". Up to two stop-nudges are injected if the model tries to finish without a terminal board call (docs `kanban.md:602-613`).

**Skill pinning:** `--skill <name>` (repeatable) / `skills=[...]`. Skills must already be installed on the **assignee's** profile; no runtime install (docs `kanban.md:667`). Review-lane runs additionally get `sdlc-review`.

**Context files:**
- **SOUL.md: yes** — from the assignee profile's `HERMES_HOME` (worker runs with that home).
- **AGENTS.md / CLAUDE.md / .hermes.md / .cursorrules in the workspace: yes** — the dispatcher sets `TERMINAL_CWD` to the task workspace precisely so the context-file loader anchors there (`kanban_db_dispatch.py:2749-2761`, citing bugs #34619/#41312). Only one project file type loads (§20). A file dropped into a `scratch` workspace before spawn is not possible (dispatcher creates it empty); use `worktree`/`dir`.

**Environment given to the worker** (`kanban_db_dispatch.py:2742-2790`): `HERMES_KANBAN_TASK`, `HERMES_KANBAN_WORKSPACE`, `HERMES_KANBAN_BRANCH`, `HERMES_KANBAN_RUN_ID`, `HERMES_KANBAN_CLAIM_LOCK`, `HERMES_KANBAN_BOARD`, `HERMES_KANBAN_DB`, `HERMES_KANBAN_WORKSPACES_ROOT`, `HERMES_PROFILE`, `HERMES_TENANT`, `HERMES_SESSION_SOURCE=kanban`, `TERMINAL_CWD`.

**Toolsets:** the profile's `cli` platform toolsets plus `kanban` (`gateway/session_kanban.py:61`).

---

## 9. How an orchestrator learns a card finished or blocked

Checked with v1.1.2 on 2027-01-01. A card goes to `triage` on the second block of the same kind, also with another reason (`kanban_db.py`, `_route_block`).

**(a) Desktop / TUI / gateway chat session: yes, automatic.**
- `kanban_create` from a session with a persistent delivery channel auto-subscribes it (`kanban.auto_subscribe_on_create`, default `true`); the tool result's `subscribed` flag says whether it happened (`tools/kanban_tools.py:1171-1172, 1247-1253`).
- Chat-originated subscriptions use delivery mode `notify+wake`: passive message **and** a synthetic turn for the agent (docs `kanban.md:1134, 1296-1310`).
- Events that wake: `completed`, `blocked`, `gave_up`, `crashed`, `timed_out`, `review_requested`, `block_loop_detected`.
- Requires a running gateway (notifier polls `task_events` every few seconds; `kanban.notify_in_gateway`).
- Manual: `hermes kanban notify-subscribe <id> --platform <p> --chat-id <id> [--thread-id] [--chat-type dm|group|channel|thread] [--delivery-mode notify|notify+wake|wake] [--notifier-profile <p>]`; `notify-list`; `notify-unsubscribe`.
- Desktop app additionally shows toasts/OS notifications while it is open (not replayed later).
- A classic CLI session is **not** subscribed (docs `kanban.md:104`).

**(b) PM that is itself a kanban card: yes, via the dependency block.**
- Cards a worker creates copy the owning card's notification subscriptions (docs `kanban.md:1116-1122`) — that notifies the *human's* chat, not the PM card.
- To re-run the PM card when children finish: the PM worker links its **own** card as a child of the cards it is waiting for (`kanban_link(parent_id=<child card>, child_id=<own card>)` — explicitly allowed for an active worker on its own running card), then calls `kanban_block(kind="dependency", reason=...)`. The card goes to `todo` and is **auto-promoted to `ready` when all those parents are `done`**, then re-dispatched as a new run with their results in `## Parent task results` (docs `kanban.md:132, 468, 475`; event `dependency_wait`, `:1455`).
- Limits: promotion needs **all** linked parents `done`. A parent that ends `blocked` does not wake the PM card — it waits. `kind=dependency` with no open parent is recorded as `needs_input` (human). Repeated same-kind re-blocks route to `triage` after `BLOCK_RECURRENCE_LIMIT` (default 2) — dependency waits routed to `todo` do not count.
- Warning from the docs: do not link a support card as a *child* of the card it is meant to unblock (deadlock) (`kanban.md:114-116`).
- **A completed child cannot wake a `done` parent** — done cards are immutable history; follow-up is a new card (`kanban.md:1174`).

**(c) Cron-driven PM: no push; it must poll.** Cron/scripted creates are not subscribed (docs `kanban.md:104`) and the `messaging`/`clarify` toolsets are denied in cron (§16). The PM run reads the board each tick: `kanban_list` (needs the `kanban` toolset enabled on the profile) or `hermes kanban list --json` / `hermes kanban show <id> --json` / `hermes kanban runs <id> --json`. Alternatives: a plugin hook (`kanban_task_completed`/`kanban_task_blocked`) or an outbound webhook that fires the cron job via a webhook route (`cron_job`, §15).

**What a `parents` link gives the child:** gating (`todo` until every parent is `done`; created directly `ready` if parents are already done) **and** context handoff — each done parent's completion `summary` + `metadata` verbatim, capped at 4 KiB each (docs `kanban.md:1160-1176`; `kanban_db_context.py:155-195`). Not the parent's transcript, diff or workspace.

---

## 10. Dispatcher concurrency controls

Checked with v1.1.2 on 2027-01-01.

Config keys, all under `kanban:` in the **dispatching** profile's `config.yaml` (`hermes_cli/config_defaults.py:1830-1900`):

| Key | Default | Meaning |
|---|---|---|
| `dispatch_in_gateway` | `true` | Dispatcher runs inside the gateway. No gateway → `ready` cards never start. |
| `dispatch_interval_seconds` | `60` | Tick interval. |
| `max_in_progress` | `None` | **Host-wide** cap on `running` tasks, across all boards and both lanes. Unset = derived ≈ MemTotal/512 MiB clamped to [2, 8] on Linux. |
| `max_in_progress_per_profile` | `None` | Cap per assignee profile ("worker lane" cap). |
| `failure_limit` | `2` | Auto-block after N consecutive non-success attempts (`spawn_failed`, `timed_out`, `crashed`). |
| `dispatch_stale_timeout_seconds` | `14400` | Running > 4 h with no heartbeat in the last hour → reclaimed to `ready` (no failure tick). |
| `review_dispatch` | `true` | Auto-dispatch the review lane. |
| `dispatch_profiles` | `None` | Allowlist of assignees this home may claim (fail-closed when set). |
| `default_assignee`, `orchestrator_profile` | `""` | Fallback assignee; owner of decomposition root. |
| `auto_decompose`, `auto_decompose_per_tick` | `true`, `3` | Triage auto-decomposer (§11). |
| `auto_subscribe_on_create`, `notify_in_gateway` | `true` | §9. |
| `reconcile_orphans` | `true` | Requeue orphaned running cards. |

- **Per-board cap: DOES NOT EXIST.** `max_in_progress` is host-wide per the source comment; docs `kanban.md:1013` describe it per board (**DOC/SOURCE MISMATCH**). `hermes kanban dispatch --max N` caps spawns for one manual pass.
- **Note the default:** on this host the derived cap is at most 8 concurrent workers unless `max_in_progress` is set explicitly.
- **`--max-retries N`** (create-time only on the CLI; not on the tool): per-task override of the breaker; `1` = block on first failure. Clean-exit-without-terminal-call violations have their own budget of 3 consecutive (docs `kanban.md:615-624`).
- **`--max-runtime 30m|2h|<sec>`** / `max_runtime_seconds`: wall-clock cap per run; SIGTERM then SIGKILL, re-queued as `timed_out`.
- **Claim TTL:** 900 s default (`kanban_db.py:280`), env `HERMES_KANBAN_CLAIM_TTL_SECONDS`. A live worker's claim is extended automatically (tool activity is mirrored about once a minute); only dead PIDs are reclaimed. A live PID with no heartbeat for > 1 h is treated as wedged. **Heartbeat rule:** call `kanban_heartbeat` at least hourly on runs longer than 1 h.
- **Rate limits:** worker exit 75 → requeued without a failure tick. After a quota, the cooldown is the time of the provider. Without that time, it doubles from 5 minutes to 6 hours (section 12.195 of `phase2-contract.md`). `HERMES_KANBAN_RATE_LIMIT_COOLDOWN_SECONDS` sets the first 5 minutes. Exit 78 (bad credential/model) → blocked on first occurrence.
- **Iteration budget:** no kanban-specific key. Workers use the assignee profile's `agent.max_turns` — default `None` = **unlimited** (`config_defaults.py:64-67`). With a finite cap, kanban workers get one checkpoint notice near 90 % (`agent.budget_warning_ratio` to move it) (docs `kanban.md:13-27`). Raise/set: `hermes -p <profile> config set agent.max_turns <N>`. Goal-mode has its own `--goal-max-turns` (default 20).
- Diagnostics: `hermes kanban dispatch --dry-run [--json]`, `hermes kanban diagnostics`, `hermes kanban stats`.

---

## 11. `swarm`, `decompose`, `specify`, goal mode

Checked with v1.1.2 on 2027-01-01 for the automatic decompose. `swarm`, `specify` and goal mode are not used here.

**`hermes kanban swarm`** — creates, atomically, a fixed graph: a root "blackboard" card, N parallel worker cards, a verifier card gated on all workers, and a synthesizer card gated on the verifier. Shared context is stored as JSON comments on the root. Flags (CLI help): `goal` (positional), `--worker PROFILE:TITLE[:SKILL,SKILL]` (repeatable), `--verifier PROFILE` (required), `--synthesizer PROFILE` (required), `--tenant`, `--priority`, `--created-by`, `--idempotency-key`, `--json`. **DOC/SOURCE MISMATCH:** docs show `--workers a,b,c`; the CLI only accepts repeatable `--worker`. No workspace/branch/model flags, so it is a poor fit for worktree-per-issue work.

**`hermes kanban decompose [<id> | --all] [--tenant T] [--author NAME] [--json]`** — takes a `triage`-column card and uses an auxiliary LLM (`auxiliary.kanban_decomposer`) plus the profile roster and their descriptions (`hermes profile describe`) to fan it out into child cards routed to best-fit profiles; the root stays as the orchestration anchor (owner: `kanban.orchestrator_profile`). Falls back to a specify-style single-task promotion when fan-out is not useful. **Runs automatically every tick by default** (`kanban.auto_decompose: true`, max `auto_decompose_per_tick: 3`). Children are auto-promoted unless `kanban.auto_promote_children: false`. For issue-flow, where the PM does its own triage, either never use the `triage` column or set `auto_decompose: false`.

**`hermes kanban specify [<id> | --all] [--tenant T] [--author NAME] [--json]`** — single-card variant: the auxiliary LLM (`auxiliary.triage_specifier`) rewrites a rough triage card into a concrete title + body and promotes it `triage → todo`. No fan-out.

**Goal mode (`--goal`, `--goal-max-turns N`; tool `goal_mode`, `goal_max_turns`)** — the worker runs in a judge loop inside one session: after each turn an auxiliary judge checks the output against the card title + body (treated as acceptance criteria); if not done and budget remains, the worker continues. Budget exhausted → card is **blocked** for a human. Judge rules the goal unachievable → blocked immediately, and `complete`/`request-review` on it are rejected. If the judge call itself fails, the handoff is allowed. Default budget 20 turns. Shares the engine, not the state, with the `/goal` slash command (docs `kanban.md:716-736`).

---

## 12. `delegate_task` inside a kanban worker

Checked with v1.1.2 on 2027-01-01. A card has no limit for the children of the whole run. `delegation.oneshot_max_children` counts only in a session with the source `oneshot`, and the source of a card is `kanban` (`agent/subagents/spawn.py`, `_oneshot_spawn_budget`; `gateway/session_kanban.py`, `build_kanban_policy`). A PM run with `hermes chat -q` and no terminal still has the limit. `delegation.max_iterations` has no limit by default now.

- **Allowed: yes.** A card's `delegate_task` children run under the worker, count against `delegation.max_concurrent_children` and `delegation.max_spawn_depth`, return inside the card's turn and end with the worker (docs `kanban.md:122`). `KANBAN_GUIDANCE` tells workers not to use it as a board substitute. Children **cannot mutate the board** (`kanban.md:455, 570`) and never get the kanban protocol.
- **Config keys** (`config_defaults.py:1278-1345`): `delegation.max_spawn_depth` (default `1` = flat; 2 = children may spawn leaves), `delegation.orchestrator_enabled` (default `true`; `false` forces every child to be a leaf), `delegation.max_concurrent_children` (default `10`), `delegation.max_iterations` (no limit by default), `delegation.child_timeout_seconds` (0 = no inactivity cap), `delegation.subagent_auto_approve` (false).
- **Different model than the parent: yes, but globally, not per call.** `delegation.model` / `delegation.provider` (also `base_url`, `api_key`, `reasoning_effort`) pin *all* children of that profile. The default `delegate_task` schema has **no per-task model parameter** (verified: task item keys are `goal`, `context`, `output_schema`, `images`, `group`; docs `delegation.md:303`). Per-task routing requires the `advanced-delegation` plugin: `delegation.backend: model_map` (named model options) or `profile_routes` (a profile per child) (docs `delegation.md:305-333`) — plugin not installed/tested here: **NOT VERIFIED in practice**.
- **Restrict toolsets per child (read-only child): DOES NOT EXIST.** "`delegate_task` does not accept a model-facing `toolsets` parameter. Each subagent inherits the parent's enabled toolsets" (docs `delegation.md:386`). Children additionally lose `clarify`, `memory`, `send_message`, `cronjob_manage`, and (for leaves) `delegate_task`. A read-only checker therefore has to be a separate **profile** (kanban card, or `profile_routes`), not a delegated child.

---

## 13. Profiles

Checked with v1.1.2 on 2027-01-01. Profile distributions and a forge token per profile are not used here.

**Create** (`hermes profile create --help`):
```bash
hermes profile create checker --description "Independently verifies acceptance criteria; read-only." \
  [--clone | --clone-all | --clone-from SRC] [--no-skills] [--no-credentials] [--isolated-auth] [--no-alias]
```
A wrapper command named after the profile is created (`checker chat`, `checker config set …`); `hermes -p checker <cmd>` works everywhere. `--description` feeds the kanban decomposer's routing.

**What is isolated** (docs `profiles.md:9-17, 407-434`): a profile is its own `HERMES_HOME` (`~/.hermes/profiles/<name>/`) with its own `config.yaml`, `.env`, `SOUL.md`, memories, sessions, `state.db`, skills, cron jobs, plugins dir, gateway state, logs.
- **Not a sandbox:** same filesystem access as your user.
- **Credentials caveat:** a blank profile *copies the current profile's API keys* and *shares the default profile's logins* (`auth.json`) unless `--isolated-auth` / `--no-credentials`.
- **OS `HOME` is shared by default**, so `git`, `ssh`, `gh` use the same user-level config across profiles. Set `terminal.home_mode: profile` for a per-profile `HOME={HERMES_HOME}/home`.
- Never run two agents on one profile (memory cross-contamination). Parallel kanban runs under one worker profile are the supported fleet pattern, but share that profile's memory.

**Restrict toolsets** (kanban workers use the profile's `cli` platform selection + `kanban`, `gateway/session_kanban.py:61`):
```bash
hermes -p checker tools list
hermes -p checker tools disable file code_execution delegation browser    # --platform defaults to cli
hermes -p pm tools enable kanban
```
- Toolset names on this install: `web`, `browser`, `terminal`, `file`, `code_execution`, `vision`, `image_gen`, `tts`, `skills`, `todo`, `kanban`, `memory`, `session_search`, `connections`, `clarify`, `delegation`, `cronjob`, `computer_use` (+ plugin toolsets). v1.1.2 has `video`, `video_gen`, `x_search` and `stt`, too (`tools/toolsets.py`, `CONFIGURABLE_TOOLSETS`).
- Stored under `platform_toolsets.<platform>`; `agent.disabled_toolsets` is authoritative on top.
- **Granularity limit:** toolsets are coarse. The `file` toolset bundles read and write tools; a checker that keeps `terminal` can still write via the shell. A truly read-only checker needs either no `terminal`/`file` (then it cannot read the repo) or a `pre_tool_call` hook that blocks `write_file`/`patch` and filters `terminal` commands (§5). Per-tool disable inside a built-in toolset: **NOT VERIFIED** (`hermes tools disable` documents toolset names and `server:tool` for MCP only).

**Skills into a specific profile:** `hermes -p <name> skills install <identifier> [--category C] [--name N] [--yes]`, or place the directory at `~/.hermes/profiles/<name>/skills/<category>/<skill>/SKILL.md`. Shared across profiles: `skills.external_dirs` in each profile's config, or repo-local `<repo>/.hermes/skills/` / `.agents/skills/` after `hermes skills trust <repo>` (§14).

**GitHub credentials per profile:** put `GH_TOKEN` (or `GITHUB_TOKEN`) or `GH_CONFIG_DIR` in that profile's `.env`. This is exactly what the PR-completion gate reads (`kanban_pr_acceptance.py:64-121`; docs `kanban.md:68-79`). A token merely exported in the shell/systemd unit is scrubbed from the gate's `gh` child. Whether a worker's own `terminal` `gh` calls pick up the profile `.env` token rather than the shared `~/.config/gh`: expected (profile `.env` is the worker's environment) but **NOT VERIFIED** by execution; use `terminal.home_mode: profile` for hard separation.

**Profile distributions** (docs `user-guide/profile-distributions.md`): a git repo (or local dir) with `distribution.yaml` at the root that packages **one** profile.
- Manifest: `name`, `version`, `description`, `hermes_requires`, `author`, `license`, `env_requires[]` (`name`, `description`, `required`, `default`), optional `distribution_owned[]`.
- Carries: `SOUL.md`, `config.yaml`, `mcp.json`, `skills/`, `cron/jobs.json` (installed paused), plugins (docs line 22). Never: `.env`, `auth.json`, memories, sessions, `state.db`.
- "Build" = commit and tag a git repo; there is **no pack command** (`hermes profile pack` DOES NOT EXIST — `hermes plugins pack` is a different thing).
- Install/update: `hermes profile install <git-url|owner/repo|local-dir> [--name NAME] [--alias] [--force] [-y]`, `hermes profile update <name>` (user data kept; `config.yaml` preserved unless `--force-config`), `hermes profile info <name>`.
- issue-flow needs several profiles (pm, worker, checker…) → **one distribution per role**. A multi-profile bundle: **DOES NOT EXIST**.
- A third-party `SOUL.md` shipped by a distribution is still subject to the prompt-injection scan.

---

## 14. Skills

Checked with v1.1.2 on 2027-01-01. The size limits and project-local skills are not used here.

**Frontmatter fields** (docs `skills.md:195-214`, `developer-guide/creating-skills.md:55-75, 120-184`, bundled skills):
- top level: `name` (≤ 64 chars), `description` (≤ 1024 chars), `version`, `author`, `license`, `platforms: [linux|macos|windows]`, `environments` (e.g. `[kanban]`, seen in `sdlc-review`), `required_environment_variables`, `required_credential_files`, legacy `prerequisites.env_vars`;
- `metadata.hermes.*`: `tags`, `category`, `related_skills`, `homepage`, `requires_toolsets`, `requires_tools`, `fallback_for_toolsets`, `fallback_for_tools`, `config[]` (`key`, `description`, `default`, `prompt`).
- Claude-Code-only fields such as `allowed-tools`, `disable-model-invocation`: no handling found — **NOT VERIFIED / assume ignored**.

**Size limits** (`tools/skill_manager_tool.py:106-109`):

| Limit | Value | Applies to |
|---|---|---|
| `MAX_SKILL_CONTENT_CHARS` | 100,000 chars | SKILL.md written via the `skill_manage` tool |
| `MAX_SKILL_FILE_BYTES` | 1 MiB | each supporting file written via `skill_manage` |
| scanner structural limits | 50 files, 5,120 KB total, 256 KB per file (`tools/skills_guard.py:615`) | hub installs / project-skill scans; reject-vs-warn behaviour **NOT VERIFIED** |

**Is a 115 KB single-file SKILL.md a problem: yes, in practice.**
- No read-side cap was found in `tools/skills_tool.py`, so a hand-placed 115 KB file should load — but it loads **whole** (`skill_view(name)` returns full content; `--skill` preloads it), roughly 40 K tokens per worker session.
- It exceeds the 100,000-char `skill_manage` limit, so the agent/curator cannot create or rewrite it through the tool.
- Recommended: a short hub `SKILL.md` per role plus topic files under `references/`.

**Linked reference files:** progressive disclosure — `skills_list()` → `skill_view(name)` (full SKILL.md + a `linked_files` listing) → `skill_view(name, file_path="references/x.md")` on demand (docs `skills.md:173-183`). Allowed subdirs: `references/`, `templates/`, `scripts/`, `assets/`, `examples/`. Hub/URL installs copy only files SKILL.md actually references.

**Slash commands:** every installed skill is `/skill-name [instruction]` in CLI and messaging; up to 5 leading `/skill` tokens stack (docs `skills.md:74-104`). Also `hermes chat -s <skill>`, kanban `--skill`, cron `--skill`, webhook `skills:`. "Skill bundles" give one command for a set. `/reload-skills` refreshes slash commands after changes.

**Scripts: yes.** `scripts/` is a first-class subdir; `${HERMES_SKILL_DIR}` expands to the skill's absolute path in the body, and inline `` !`cmd` `` snippets can inject command output at load time when enabled (docs `developer-guide/creating-skills.md:290-309`).

**Project-local skills:** `<repo>/.hermes/skills/` and `<repo>/.agents/skills/`, loaded only after `hermes skills trust [path]`; highest precedence; cron inherits the trust decision via the job's `workdir`. A git worktree counts as a project root (docs `skills.md:468-520`); whether trust on the main checkout extends to `<repo>/.worktrees/<id>` is **NOT VERIFIED**.

---

## 15. Webhooks

Not used here.

**Answer: yes.** The gateway's `webhook` platform adapter runs an HTTP server (default port **8644**; enable with `WEBHOOK_ENABLED=true` or `platforms.webhook.enabled: true`). Each route accepts signed POSTs and starts an agent run, fires a cron job, or delivers text.

**Route config** (docs `user-guide/messaging/webhooks.md:75-131`), in `config.yaml`:

```yaml
platforms:
  webhook:
    enabled: true
    extra:
      port: 8644
      routes:
        issue-flow-events:
          events: ["issue_comment", "pull_request_review", "issues"]   # from X-GitHub-Event
          secret: "<hmac secret>"          # required
          signature: github                # X-Hub-Signature-256
          profile: pm                      # needs gateway.multiplex_profiles; URL becomes /p/pm/webhooks/<route>
          prompt: |
            {action} on {repository.full_name} #{issue.number}: {comment.body}
          skills: ["issue-flow-pm"]
          toolsets: ["terminal", "file", "kanban"]   # manual config edit only
          filters: [{field: "action", equals: "created"}]
          # alternatives: cron_job: "<job id|name>"  |  deliver_only: true + deliver: telegram
          # coalesce: {key: "issue.number", window_seconds: 30, max_wait_seconds: 300}
          deliver: log
```

Dynamic equivalent: `hermes webhook subscribe <name> --events "issue_comment,pull_request_review,issues" --signature github --route-profile pm --skills issue-flow-pm --prompt "..." [--cron-job JOB | --deliver-only] [--script FILTER] [--secret S]`; then `hermes webhook list | test <name> | remove <name>`.

Facts that affect the design:
- **Default webhook toolset is deliberately tiny:** `web_search`, `web_extract`, `vision_analyze`, `clarify` (`toolsets.py:39`; docs `:560`). `terminal`/`kanban` etc. must be granted per route by hand-editing config or `~/.hermes/webhook_subscriptions.json`; `hermes webhook subscribe` has no toolsets flag. Issue/PR text is untrusted input.
- **Safer pattern:** route → `cron_job` (the job's own prompt, skills, model, workdir apply; the rendered prompt is transient context; at-most-once claim prevents double-firing; returns `202`).
- Profile binding: `profile:` / `--route-profile` only with `gateway.multiplex_profiles`; otherwise run the webhook adapter in that profile's own gateway.
- HMAC secret is mandatory (`INSECURE_NO_AUTH` only on loopback binds). Rate limiting and idempotency are built in.
- **Public reachability: required for GitHub.com to deliver.** Docs only say to point the service at `http://your-server:8644/webhooks/<route>` and open the port. A built-in tunnel/relay: **DOES NOT EXIST in the webhook docs** (no ngrok/tunnel mention found). On a NAT'd host you need your own tunnel/reverse proxy, or fall back to cron polling.

---

## 16. Cron

Checked with v1.1.2 on 2027-01-01.

**Recurring run for a profile, in a workdir, with a skill:**
```bash
hermes -p pm cron create "every 30m" "Run the issue-flow PM tick for this repo." \
  --name issue-flow-pm-myrepo \
  --workdir /abs/path/repo \
  --skill issue-flow-pm \
  [--model M --provider P] [--deliver local|origin|telegram|platform:chat_id|bot-chat[:profile]] \
  [--script pre.sh | --no-agent | --monitor-script s.sh | --monitor-url URL] [--continuity] [--paused]
```
- Schedule grammar: `'30m'`, `'every 2h'`, `'0 9 * * *'`. Jobs live in the profile's own `cron/` dir; the ticker (60 s) runs in the gateway.
- `--workdir` (absolute) sets the cwd for terminal/file tools and injects that directory's AGENTS.md / CLAUDE.md / .cursorrules; without it no project context files load.
- `--monitor-script` skips the LLM run entirely when the script's output is unchanged — a cheap "anything new on GitHub?" gate.
- Other verbs: `hermes cron list|edit|pause|resume|run|cancel|remove|status|runs|incidents|notepad|doctor|tick`. `cron notepad` is a durable per-job KV store across runs.

**Per-run time limits — what is actually limited:**

| Limit | Default | Config / env | Scope |
|---|---|---|---|
| Agent **inactivity** timeout | **600 s** | `HERMES_CRON_TIMEOUT` (0 = unlimited) | Time with no activity, not total runtime (`cron/scheduler.py:1188-1198`; `cron/constants.py:14`) |
| Pre-run script timeout | 3600 s | `cron.script_timeout_seconds` / `HERMES_CRON_SCRIPT_TIMEOUT` | Script only (docs `cron.md:980-990`) |
| Post-run cleanup | 10 s per op | `cron.cleanup_timeout_seconds` | Cleanup only |
| Media upload | 300 s | `cron.media_send_timeout_seconds` | Per attachment |
| Standalone send | 60 s | `cron.standalone_send_timeout_seconds` | Delivery |

- **"3-minute hard interrupt": NOT VERIFIED / not found.** No such limit appears in `cron/`, the cron docs, or AGENTS.md. The only "180" hits are an unrelated `--grace-minutes 180` example and `no_progress_timeout: 180` in a model-config example (`user-guide/configuration.md:1236`). A cron agent run has no total wall-clock cap by default.
- Turn cap: the profile's `agent.max_turns` (unlimited by default).
- **Toolset restrictions in cron** (`cron/scheduler.py:419-431`): `messaging` and `clarify` are always removed; `cronjob` too unless `cron.allow_agent_scheduling: true`.

---

## 17. Asking / notifying the user from a background worker or cron run

Checked with v1.1.2 on 2027-01-01.

**Tools that exist:**
- `clarify` (toolset `clarify`): 1–5 questions per call, multiple-choice or open-ended; times out with `"outcome": "timed_out"` (docs `reference/tools-reference.md:28-44`). Interactive sessions only.
- `kanban_block(reason, kind=needs_input|capability|dependency|transient)`, `kanban_comment`, `kanban_request_review`.
- **Generic agent-callable `send_message` tool: DOES NOT EXIST in core** — `toolsets.py:184`: "there is deliberately no agent-callable send_message tool". (The delegation docs still list `send_message` among tools blocked for subagents; platform plugins such as `discord` expose their own actions.)

**Kanban worker needing human input:** `kanban_comment` the context, then `kanban_block(reason=..., kind="needs_input")` and stop. `KANBAN_GUIDANCE` forbids `clarify` ("You are running headless … The call will time out"); `gateway/session_kanban.py:148-149` confirms nobody can answer an approval or clarify in a card. The human answers with `hermes kanban comment <id> "..."` then `hermes kanban unblock <id>` (or `/kanban …` from chat); the next run reads the comment thread. Subscribed chats get a `blocked` notification/wake (§9). Repeated re-blocks of the same kind go to `triage` after 2.

**Cron run:** `clarify` and `messaging` are removed. Notify through the job's `--deliver` target (the run's final response is the message; `--failure-deliver` for failures) — it cannot ask and wait.

**Other notification paths:**
- `hermes send [-t platform[:chat_id[:thread_id]]] [-f FILE] [-s SUBJECT] "msg"` — shell command, no LLM, reuses gateway platform credentials; callable from a worker's `terminal` or a hook script.
- Kanban gateway subscriptions (`notify-subscribe`) and Desktop toasts/OS notifications.
- Webhook route `deliver:` targets (including `github_comment`); outbound webhooks (`hooks.outbound`).
- For issue-flow, GitHub issue comments via `gh` remain the natural durable channel.

---

## 18. Browser automation

Checked with v1.1.2 on 2027-01-01. Playwright MCP is not used here. `browser_exec` takes a `session` name for a browser of its own. Whether two profiles share one browser: **NOT VERIFIED**.

**Built-in:** the `browser` toolset — `browser_exec` (model-written Python over CDP against a Hermes-launched headless Chromium by default), plus `browser_cdp`, `browser_dialog`, `browser_vault` (docs `browser.md:10-29`). Backends: local Chromium (no setup), cloud browsers, Lightpanda, or attach to your own Chrome. Enable/disable per profile: `hermes -p <profile> tools enable|disable browser`.

**Playwright MCP** (`hermes mcp add --help`; docs `mcp.md:519-535`):
```bash
hermes -p checker mcp add playwright --command npx --args -y @playwright/mcp@latest --headless
# --args must be the LAST option; --env KEY=VALUE for stdio servers
```
Resulting config (can also be written by hand):
```yaml
mcp_servers:
  playwright:
    command: "npx"
    args: ["-y", "@playwright/mcp@latest", "--headless"]
    idle_timeout_seconds: 900      # optional recycling of the resident Chromium
    max_lifetime_seconds: 86400
```
A `playwright` entry under `--preset`: **NOT VERIFIED** (docs show only `--preset codex`).

**MCP scoping per profile:** `mcp_servers` lives in each profile's own `config.yaml` (distributions ship `mcp.json`), so run `hermes -p <profile> mcp add/remove/list/test/configure`. Within a server: `enabled: false`, `tools.include: [...]` / `tools.exclude: [...]` (globs allowed). Per platform: `hermes -p <profile> tools disable <server>:<tool> [--platform cli]`. Delegated children keep the parent's MCP toolsets (`delegation.inherit_mcp_toolsets: true`). A webhook route with `toolsets: []` gets no MCP servers.

---

## 19. Session / token usage accounting

Checked with v1.1.2 on 2027-01-01, in the source only. The task event `owner_admitted` joins a run to its session (`gateway/session_kanban.py`). The cost of a `delegate_task` child and of an auxiliary call is not in the session row of the run, and `usage.py` reads only that row.

**Where:** each profile's `state.db` (`~/.hermes/state.db`, `~/.hermes/profiles/<name>/state.db`), SQLite. Schema DDL: `persistence/sqlite/_schema_ddl.py:126`. Verified by read-only open of the local DB.

**Table `sessions`** (relevant columns): `id`, `source`, `created_source`, `profile_name`, `parent_session_id`, `model`, `title`, `started_at`, `ended_at`, `end_reason`, `message_count`, `tool_call_count`, `api_call_count`, **`input_tokens`, `output_tokens`, `cache_read_tokens`, `cache_write_tokens`, `reasoning_tokens`**, `billing_provider`, `billing_base_url`, `billing_mode`, **`estimated_cost_usd`, `actual_cost_usd`**, `cost_status`, `cost_source`, `pricing_version`, `cwd`, `git_branch`, `git_repo_root`.

**Table `session_model_usage`** (per session × model): `session_id`, `model`, `billing_provider`, `billing_base_url`, `billing_mode`, `task`, `api_call_count`, `input_tokens`, `output_tokens`, `cache_read_tokens`, `cache_write_tokens`, `reasoning_tokens`, `estimated_cost_usd`, `actual_cost_usd`, `cost_status`, `cost_source`, `first_seen`, `last_seen`.

Also `messages`, `worker_executions` (`execution_id`, `session_id`, `kind` ∈ `cron|child|compute|kanban`, `status`, …), `async_delegations`, `resumable_subagents`. Delegated children are their own sessions with `source='subagent'` and `parent_session_id` set.

**Do kanban runs record tokens/cost per run: no.** `task_runs` (`kanban_db.py:910-934`) has `id`, `task_id`, `profile`, `step_key`, `status`, claim/pid fields, `started_at`, `ended_at`, `outcome`, `summary`, `metadata`, `error` — **no token or cost columns** (DOES NOT EXIST). Usage lives only in the worker's session row, in the **assignee profile's** `state.db`.

**Building a per-agent report:**
- Kanban worker sessions are tagged `source='kanban'` (`HERMES_SESSION_SOURCE`, `kanban_db_dispatch.py:2747-2748`) and titled after the card (docs `kanban.md:630`); one session per run attempt.
- The session id is derived from `request_id = 'kanban:' + json([board, task_id, run_id])` (`gateway/session_kanban.py:103-104`), and `worker_executions.kind='kanban'` links executions to sessions. A documented, queryable `task_runs.id → sessions.id` column: **DOES NOT EXIST**. The join is the payload of the event `owner_admitted`: `run_id`, `db` and `session_id`. Add children via `parent_session_id`.
- Simplest robust approach: have each worker/checker write its own usage (or just role + model) into `kanban_complete(metadata=…)`, or aggregate per profile with `hermes -p <profile> insights --days N [--source kanban]` (CLI help: "token usage, costs, tool patterns"; that `--source kanban` filters as expected is **NOT VERIFIED**).
- The local DB currently holds only `local` and `subagent` sessions, so no real kanban rows were available to inspect.

---

## 20. Context files

Checked with v1.1.2 on 2027-01-01.

**Auto-injected** (docs `context-files.md:13-27`):

| File | Discovery |
|---|---|
| `.hermes.md` / `HERMES.md` | walks up to the git root (highest priority) |
| `AGENTS.override.md` | cwd + progressive; replaces `AGENTS.md` beside it |
| `AGENTS.md` | merged chain git root → cwd at start; subdirectories progressively |
| `CLAUDE.md` | cwd at start + subdirectories progressively |
| `.cursorrules`, `.cursor/rules/*.mdc` | cwd only |
| `SOUL.md` | `HERMES_HOME/SOUL.md` only (per profile); never from the working directory |

**Precedence:** only **one** project context type per session, first match wins: `.hermes.md` → `AGENTS.override.md` → `AGENTS.md` → `CLAUDE.md` → `.cursorrules`. `SOUL.md` always loads independently. So a repo with both `AGENTS.md` and `CLAUDE.md` gets **only `AGENTS.md`** at startup.

**Mechanics:**
- Startup files go into the system prompt; cap = `context_file_max_chars` if set, else scaled to the model window (floor 20,000, ceiling 500,000 chars), head/tail truncated.
- Progressive discovery: when a tool call touches a path, that directory and up to 5 parents are checked once per session for `AGENTS.md` / `CLAUDE.md` / `.cursorrules`; the file (cap 32,000 chars) is appended to the tool result.
- All project files are scanned for prompt-injection patterns and **blocked** on a hit (e.g. text that tells the agent to drop its earlier instructions, a command that prints an env file, hidden HTML comments) — relevant if issue-flow docs quote such phrases.
- Outside a git repo, only the cwd is checked.
- `hermes chat --ignore-rules` skips AGENTS.md, SOUL.md, .cursorrules, memory and preloaded skills.
- Kanban workers anchor on the task workspace (§8); cron jobs only with `--workdir` (§16).

**Path-scoped rules (Claude Code `.claude/rules/*.md` with path globs): DOES NOT EXIST.** No glob-scoped rule loader is documented or found; `.claude/rules/` is not read. Nearest equivalents:
- per-directory `AGENTS.md` files (directory-scoped, loaded progressively when the agent touches that directory);
- `.cursor/rules/*.mdc` — loaded only as a fallback when no higher-priority file exists, from cwd; whether `.mdc` `globs:` frontmatter is honoured is **NOT VERIFIED** (docs describe them simply as "rule modules");
- a shell `pre_tool_call` hook with a `matcher` to inject or enforce path-specific policy.

---

## Appendix — doc/source mismatches found

Checked with v1.1.2 on 2027-01-01 for the rows on worktrees, on the status list and on `max_in_progress`. The other rows are not used here.

| Topic | Docs say | Code does |
|---|---|---|
| Worktree creation | worker-side `git worktree add` (`kanban.md:137`) | dispatcher creates it before spawn (`kanban_db_dispatch.py:2131-2145`) |
| Worktree lifetime | "Preserved on completion" (`kanban.md:137`) | removed when clean and fully pushed (`kanban_db_workspace.py:426-496`) |
| Status list | 8 statuses (`kanban.md:131`) | also `scheduled` (`kanban_workflow.py:118`) |
| `max_in_progress` scope | per board (`kanban.md:1013`) | host-wide, memory-derived default (`config_defaults.py:1859-1869`) |
| Swarm flag | `--workers a,b,c` (`kanban.md:1066`) | repeatable `--worker PROFILE:TITLE[:SKILL,…]` (CLI help) |
| Worker spawn | `hermes -p <assignee> chat -q` (`kanban-worker-lanes.md:33`) | `python -m hermes_cli.kanban_worker_client`, executed by the assignee profile's gateway owner (`kanban_db_dispatch.py:2641-2644`; `kanban.md:1361`) |
| `kanban schedule` | `--at <ISO8601>` / `create --scheduled-at` (`kanban.md:963, 1032`) | `schedule <id> [reason]`; no `--scheduled-at` in `create --help` |
