# Phase 2 contract: scripts and files

This is the interface between the phase 2 work items. A script or runbook that needs a
behaviour not written here stops and reports it; it does not invent one.

Read with [`design.md`](design.md) (sections 3, 4, 5 and 12) and
[`spike-2026-12-01.md`](spike-2026-12-01.md).

## 1. Layout

```
upstream.lock                          lock of every upstream file (section 2)
scripts/upstream_sync.py               repository tool, not installed with a skill
tests/                                 unittest, standard library only
references/                            forge.md, ste.md, external-apis.md, finding-policy.md
profiles/<role>/SOUL.md                if-pm, if-worker, if-checker
skills/issue-flow-pm/SKILL.md
skills/issue-flow-pm/references/
skills/issue-flow-pm/scripts/          forge.py, cards.py, worktree.py, state_cas.py,
                                       verify_ci_ran.py, verify_claim.py, gitea-ci-watch.sh
skills/issue-flow-worker/SKILL.md
skills/issue-flow-checker/SKILL.md
```

Rules for every script:

- Python 3.11 or later, standard library only. No third-party package.
- Tests use `unittest` and run with `python3 -m unittest discover -s tests` from the
  repository root. No test uses the network, the real `gh`, `tea` or `hermes`, or the real
  Kanban database. Tests put fake executables first on `PATH`.
- Success: exit 0 and exactly one JSON object on one line on stdout. Failure: nonzero exit
  and one line on stderr that starts with `<script name>: `. Nothing else on stdout.
- External programs are called with an argument list, never through a shell.
- A script never prints a token or the content of a credential file.

## 2. `upstream.lock` and `scripts/upstream_sync.py`

Modelled on `scripts/upstream_sync.py` of the Codex port
(`~/src/issue-flow-codex`, MIT). Differences from that script:

1. This repository does not mirror the upstream layout. Every entry that has an upstream
   source carries `upstream_path`, the path in the upstream repository (for example
   `issue-flow/scripts/state_cas.py`). `path` is the path in this repository.
2. One more mode, `deferred`: an upstream file that a later step or phase will port. It
   has `upstream_path` and `upstream_sha256`; `path` is the planned path; the file need
   not exist. `--check` ignores it. The sync report treats it like `patched`.
3. There is no inventory file and no `--import`. The lock is the inventory. Commands:
   - `--check`: as in the Codex port. Each `verbatim` file must exist and match its
     `upstream_sha256`. Each tracked file (`git ls-files`) must have an entry, except
     `upstream.lock`. Also fails when a `patched` or `rewritten` entry names a file that
     does not exist.
   - `--register-new`: appends one `mode = "new"` entry (`upstream_sha256 = ""`,
     `notes = "Port-only file."`) for each tracked file that has no entry. Entries stay
     sorted as written by `serialize_lock`: existing order kept, new entries appended in
     sorted order.
   - `--to <tag> [--report-only]`: as in the Codex port (writes `sync-report.md`, copies
     `verbatim` files, updates hashes, tag and commit).
   - `--repository <url or path>` and `--root <dir>` as in the Codex port.
4. No eval import command.

Lock header: `repository`, `tag = "issue-flow--v0.21.0"`,
`commit = "39f2261b11cc1a5c6cf75ee1310bc2419767644f"`.

Initial entries. `U/` stands for `issue-flow/` in the upstream repository.

| Upstream path | Path here | Mode |
|---|---|---|
| `U/scripts/state_cas.py`, `verify_ci_ran.py`, `verify_claim.py`, `gitea-ci-watch.sh` | `skills/issue-flow-pm/scripts/<name>` | verbatim |
| `U/references/finding-policy.md`, `forge.md`, `ste.md`, `external-apis.md` | `references/<name>` | verbatim |
| `U/skills/issue-flow/references/labels.md` | `skills/issue-flow-pm/references/labels.md` | verbatim |
| `U/skills/issue-flow/references/<the other 8 files>` | `skills/issue-flow-pm/references/<name>` | deferred |
| `U/skills/issue-flow/SKILL.md` | `skills/issue-flow-pm/SKILL.md` | deferred |
| `U/agents/issue-worker.md` | `skills/issue-flow-worker/SKILL.md` | deferred |
| `U/agents/criteria-checker.md` | `skills/issue-flow-checker/SKILL.md` | deferred |
| `U/hooks/preflight.py` | `skills/issue-flow-pm/scripts/preflight.py` | deferred (now patched; prints the digest as plain text, an exception to section 1) |
| `U/agents/deploy-verifier.md`, `code-auditor.md`, `review-scribe.md`, `ux-explorer.md` | `skills/issue-flow-<verifier, auditor, scribe, explorer>/SKILL.md` | deferred |
| `U/scripts/usage.py` | `skills/issue-flow-pm/scripts/usage.py` | deferred |
| `U/skills/<project-inherit, project-planner, project-review, repo-mirror, spec-to-issues, spec-update>/**` | `skills/<same name>/<same relative path>` | deferred |
| `evals/rule-inventory.json`, `scripts/rule-coverage.py` (outside `U/`) | same path | deferred |
| `U/hooks/guard-spawn.py`, `U/hooks/hooks.json` | the upstream path | dropped |
| `U/scripts/peers.py`, `U/scripts/pricing.json` | the upstream path | dropped |
| `U/.claude-plugin/plugin.json`, `U/README.md` | the upstream path | dropped |

A step that ports a `deferred` file changes its mode to `patched` or `rewritten` in the
same commit. Every file under `U/` at the locked commit has exactly one entry.

## 3. Settings files read by the scripts

- `.issue-flow.hermes.json` (committed, flat keys): `pluginVersion`, `modelLight`,
  `modelStandard`, `modelStrong`. A missing file or key means "no model override" for
  `light` and `standard`, and an error for `strong`.
- `.issue-flow.hermes.local.json` (gitignored): `board`, the Kanban board slug; and
  `notifyTarget`, optional, the `hermes send --to` target for milestone notices (read by
  the PM, not by a script).
- Board resolution in `cards.py`: `--board`, then the environment variable
  `ISSUE_FLOW_BOARD`, then the local file. None of them: exit 1.
- `.issue-flow.json` `forge.type` (`github` or `gitea`) is read by `forge.py` (section 4).

No script writes any of these files.

## 4. `skills/issue-flow-pm/scripts/forge.py`

Importable module and CLI. Global option `--project <dir>` (default `.`); every forge
command runs with that directory as the working directory, because `gh` and `tea` take the
repository from it.

Forge detection (`detect_forge(project) -> "github" | "gitea"`): `forge.type` in
`.issue-flow.json` wins. Otherwise the host of `git remote get-url origin`: `github.com`
is GitHub. Any other host: exit 1 with a message that tells the PM to set `forge.type`.
The script does not probe the network and does not guess.

Commands for both forges, per `references/forge.md`:

| Command | Behaviour | stdout JSON |
|---|---|---|
| `status-set <n> <status:label>` | Read the issue's labels. Refuse a label that does not start with `status:`. Add the new label and remove every other `status:` label in one CLI call (`gh issue edit <n> --add-label X --remove-label A,B` / `tea issues edit <n> --add-labels X --remove-labels A,B`). When the issue already carries only the new label, make no write. Read the labels back. Exit 1 unless exactly one `status:` label remains and it is the new one. | `{"issue", "status", "removed": [...], "changed": bool}` |
| `status-clear <n>` | Remove every `status:` label; read back; exit 1 if one remains. | `{"issue", "removed": [...]}` |
| `comment <n> (--body TEXT \| --body-file PATH)` | Post one issue comment. GitHub: `gh issue comment <n> --body-file`. Gitea: `tea api -X POST /repos/{owner}/{repo}/issues/<n>/comments --data @<json file>`. With `--once`, post nothing when a comment with exactly the same body (after `strip()`) exists. | `{"issue", "posted": bool}` |
| `comments <n> [--prefix P]...` | List the issue's comments, oldest first, optionally only those whose body starts with one of the prefixes. | `{"issue", "comments": [{"author", "body", "createdAt"}]}` |
| `labels <n>` | The issue's label names. | `{"issue", "labels": [...]}` |
| `sublink <parent> <child>` | GitHub only: link `child` as a sub-issue of `parent` with the two `gh api` calls the Codex port uses (find them in `~/src/issue-flow-codex`). Gitea: exit 1, "not supported". | `{"parent", "child", "linked": bool}` |

Module functions with the same names in snake case (`status_set(project, n, label)`,
`comment(project, n, body, once=False)`, `comments(project, n, prefixes=())`,
`labels(project, n)`), which raise `ForgeError`. `cards.py` imports them.

Reading on GitHub: `gh issue view <n> --json labels,comments`. Reading on Gitea:
`tea api /repos/{owner}/{repo}/issues/<n>` and
`tea api /repos/{owner}/{repo}/issues/<n>/comments`.

## 5. `skills/issue-flow-pm/scripts/cards.py`

CLI only. It imports `forge` and calls `worktree.py` (same directory) and
`hermes kanban --board <slug> ...`. Global options: `--project <dir>` (default `.`),
`--board <slug>`.

The executable names come from the environment when set: `ISSUE_FLOW_HERMES_BIN` (default
`hermes`). `forge.py` does the same with `ISSUE_FLOW_GH_BIN` and `ISSUE_FLOW_TEA_BIN`.

Verified `hermes kanban` syntax (v0.23.5):

```
hermes kanban --board B create "<title>" --assignee P --workspace worktree:<abs path> \
    --branch <branch> --body-file F --skill S --idempotency-key K [--model M] \
    [--max-runtime 2h] --json                      # JSON object with "id"
hermes kanban --board B create "<title>" --assignee P --workspace dir:<abs path> ...
hermes kanban --board B show <id> --json           # {"task": {"id","status","branch_name",
                                                   #   "workspace_path","model_override",...},
                                                   #  "comments": [...], "events": [...],
                                                   #  "runs": [{"outcome","summary","metadata",...}]}
hermes kanban --board B comment <id> <text>
hermes kanban --board B reopen-review <id> --reason <text>      # review -> ready
hermes kanban --board B unblock <id> --reason <text>            # blocked -> ready
hermes kanban --board B set-model <id> <model>
hermes kanban --board B complete <id> --summary <text>
hermes kanban --board B list --json [--status S]
```

Card statuses: `triage`, `todo`, `scheduled`, `ready`, `running`, `blocked`, `review`,
`done`, `archived`. A card body over 8192 characters is truncated for the worker, and a
card comment over 2048 characters is truncated; `cards.py` refuses both (exit 1) and
writes nothing.

Every command is safe to run again after a failure part-way: it checks what already
exists (worktree, card by idempotency key, comment by exact body) and does only the
missing steps. On failure the stderr line names the step that failed.

| Command | Steps, in order | stdout JSON |
|---|---|---|
| `launch --issue N --slug S --base REF --brief-file F [--tier light\|standard\|strong \| --model M] [--title T] [--max-runtime D] [--remote origin]` | 1. Refuse a brief over 8192 characters. 2. `worktree.py create --task worker_<N> --branch issue/<N>-<S> --base REF`; when `.worktrees/worker_<N>` already is a worktree on that branch, reuse it. 3. Create the card (a returned card that is `done` or `archived` is an error: archive it first): assignee `if-worker`, `--workspace worktree:<path>`, `--branch issue/<N>-<S>`, `--skill issue-flow-worker`, `--idempotency-key if-issue:<N>`, title default `#<N> <S>`, model from the tier (section 3) or `--model`. 4. `status-set N status:in-progress`. 5. Issue comment `worker launched: <card id>`, once. | `{"card", "issue", "branch", "worktree", "baseSha", "model"}` |
| `check --issue N --head-sha SHA --brief-file F [--tier standard\|strong \| --model M]` | 1. Refuse a brief over 8192 characters and refuse tier `light`. 2. When `.worktrees/check_<N>` exists, remove it with `git worktree remove -f -f`. 3. `worktree.py create --task check_<N> --detach SHA`. 4. Create the card: assignee `if-checker`, `--workspace dir:<path>`, `--skill issue-flow-checker`, `--idempotency-key if-check:<N>:<SHA>`, title `check #<N> @<first 7 of SHA>`. No forge write. | `{"card", "issue", "worktree", "headSha", "model"}` |
| `check-verdict --issue N --card ID` | 1. `show --json`. Status not `done`: exit 2, no change. 2. Take `metadata` of the last run. 3. Remove `.worktrees/check_<N>` with `git worktree remove -f -f` when it exists. | `{"card", "issue", "verdict": <metadata>, "summary"}` |
| `rework --issue N --card ID --findings-file F` | 1. Card status must be `review`, else exit 2. 2. Refuse findings over 2048 characters. 3. Card comment: the findings. 4. `reopen-review ID --reason "rework round"`. No label change, no issue comment (the PM has already posted the findings on the forge). | `{"card", "issue", "requeued": true}` |
| `checkpoint --issue N --card ID --remaining TEXT` | 1. Card status must be `review`, else exit 2. 2. `k` = 1 + the number of issue comments that start with `checkpoint `. 3. Issue comment `checkpoint <k>: <TEXT>, replacement spawned`. 4. Card comment `checkpoint <k>: continue from the pushed branch. Remaining: <TEXT>`. 5. `reopen-review ID --reason "checkpoint <k>"`. No label change. `TEXT` is one line; a newline in it is an error. | `{"card", "issue", "k"}` |
| `escalate --issue N --card ID --reason TEXT [--findings-file F] [--model M]` | 1. Count issue comments that start with `escalated: ` or `escalated to Opus: `. One or more: exit 3, no change. Exception, for a rerun after a failure part-way: exactly one such comment, equal to this call's `escalated: <TEXT>`, and no card comment that starts with `escalation: `; then continue. 2. Card status must be `review` or `blocked`, else exit 2. 3. Model: `--model` or `modelStrong`; neither: exit 1. 4. Issue comment `escalated: <TEXT>`. 5. `set-model ID <model>`. 6. Card comment `escalation: <TEXT>` followed by the findings file content when given (2048 character limit on the whole comment). 7. `reopen-review` (from `review`) or `unblock` (from `blocked`), reason `escalated`. No label change. | `{"card", "issue", "model", "requeued": true}` |
| `finish --issue N --card ID [--summary TEXT] [--status status:batched] [--keep-remote-branch] [--remote origin]` | For use after the PM has verified the sub-merge. 1. `complete ID --summary`, unless the card is already `done`. 2. When the card's worktree directory is gone and the card's branch starts with `issue/`: delete the local branch (`git branch -D`), and delete the remote branch (`git push <remote> --delete <branch>`) unless `--keep-remote-branch`; a remote branch that is already gone is not an error. When the worktree is still there (Hermes kept it because it is dirty or unpushed): delete nothing and report it. 3. With `--status`: `status-set N <status>`. | `{"card", "issue", "worktreeRemoved": bool, "branchDeleted": bool, "remoteBranchDeleted": bool, "status"}` |

Exit codes of `cards.py`: 0 done, 1 error, 2 the card is not in a state the command
accepts, 3 the issue was already escalated.

`escalate` is the only `cards.py` path that changes a card's model after creation. Open gap: the
move of a failed `light` worker to `standard` (design section 12) has no command yet; the PM
skill does it with `hermes kanban set-model` and then `rework` or `unblock`.

## 6. `skills/issue-flow-pm/scripts/worktree.py`

Copied from the Codex port (`scripts/worktree.py`), unchanged. Task names are
`worker_<n>` and `check_<n>`.

## 7. Verdicts on a card

- Worker, `ready-to-merge` or `checkpoint`: tool `kanban_request_review(summary, metadata)`
  where `metadata` is the upstream verdict JSON unchanged (`outcome` field included).
- Worker, `needs-feedback`: `kanban_comment` with the question, then
  `kanban_block(kind="needs_input", reason=<verdict JSON as a string>)`.
- Worker, `blocked`: `kanban_comment` with the detail, then
  `kanban_block(kind="capability", reason=<verdict JSON as a string>)`.
- Checker: `kanban_complete(summary, metadata=<checker verdict JSON>)`.
- A worker never calls `kanban_complete`. A checker never calls `kanban_request_review`.
- A verdict JSON over 4096 characters is truncated by Hermes. The runbooks tell the agent
  to keep it under that and to put long evidence in the PR or an issue comment.

## 8. Additions after the exit test

Facts verified against the real CLI on 2026-12-01 (Hermes v0.23.5):

- `hermes kanban --board B list --json` prints a JSON list. Each element has `id`,
  `title`, `assignee`, `status`, `workspace_kind`, `workspace_path`, `branch_name`,
  `model_override`, `skills`, `created_at`, `started_at`, `completed_at` and more. Two
  calls with no change between them print the same bytes.
- A blocked card: the block reason is `runs[-1].summary` of `show --json`, and also the
  `reason` of the last `blocked` event (`events[].payload.reason`). Hermes also adds the
  card comment `BLOCKED: <reason>`.
- After `hermes kanban --board B archive <id>`, `create` with the same
  `--idempotency-key` makes a new card. So "archive, then launch or check again" works.
- A card made through the CLI does not wake the PM chat session.

### 8.1 New `cards.py` commands

| Command | Steps, in order | stdout JSON |
|---|---|---|
| `step-up --issue N --card ID --reason TEXT [--findings-file F]` | For a `light` worker that failed. 1. `modelLight` and `modelStandard` must be set, else exit 1. 2. Card status must be `review` or `blocked`, else exit 2. 3. The card's `model_override` must equal `modelLight`, else exit 2. 4. Issue comment `worker moved to the standard tier: <TEXT>`, once. 5. `set-model ID <modelStandard>`. 6. Card comment `tier step: <TEXT>` and the findings when given (2048 limit). 7. `reopen-review` or `unblock`, reason `tier step`. No label change. This is not the escalation and writes no `escalated: ` comment. | `{"card", "issue", "model", "requeued": true}` |
| `answer --issue N --card ID --text-file F [--status status:in-progress\|status:in-review]` | For a card the worker blocked with `needs-feedback` or `blocked`. 1. Card status must be `blocked`, else exit 2. 2. Refuse text over 2048 characters. 3. Card comment: the text. 4. `unblock ID --reason answered`. 5. With `--status`: `status-set N <status>`. | `{"card", "issue", "requeued": true, "status"}` |
| `block-reason --card ID` | Read only. Card status must be `blocked`, else exit 2. Prints the block reason; when it parses as a JSON object, also as `verdict`. | `{"card", "reason", "verdict": <object or null>}` |
| `launch ... --fix` | A fix worker on the integration branch (PM skill Stage C2 step 3). Same as `launch`, with: `--issue` is the tracking issue; branch `fix/<N>-<S>`; worktree task `fix_<N>_<S>`; idempotency key `if-fix:<N>:<S>`; title default `fix #<N> <S>`; no `status-set`; issue comment `fix worker launched: <card id>`, once. | as `launch` |
| `verify --issue T --sha SHA --url URL --brief-file F [--tier standard\|strong \| --model M]` | The deploy verifier card. 1. Refuse a brief over 8192 characters and tier `light`. 2. Create the card: assignee `if-verifier`, no `--workspace` flag (Hermes gives it a scratch directory), `--skill issue-flow-verifier`, `--idempotency-key if-verify:<T>:<SHA>`, title `verify #<T> @<first 7 of SHA>`. The URL is passed only inside the brief; the script checks that the brief contains it. No forge write. | `{"card", "issue", "sha", "url", "model"}` |
| `verify-verdict --card ID` | Status not `done`: exit 2. Prints the `metadata` of the last run. | `{"card", "verdict", "summary"}` |

`finish` deletes a branch that starts with `issue/` or `fix/`.

### 8.2 The read-only guard

- It blocks every `hermes` command except `hermes --version`, `hermes kanban ... show`,
  `hermes kanban ... list`, `hermes kanban ... runs` and `--help` forms. A read-only role
  writes to the board only through its Kanban tools.
- With no git worktree at the working directory (a scratch workspace), every write
  outside the scratch roots is blocked.
- `install.sh` installs it for `if-checker` and `if-verifier`.

### 8.3 The verifier

- Profile `if-verifier`, skill `issue-flow-verifier`, a port of upstream
  `agents/deploy-verifier.md`. It returns the upstream verifier verdict JSON unchanged with
  `kanban_complete(summary, metadata)`.
- It never writes to the repository or the forge.

### 8.4 `skills/issue-flow-pm/scripts/usage.py`

A rewrite of upstream `scripts/usage.py` for Hermes data. Read only.

- Input: `--board <slug>` (resolved as in section 3), optional `--issue N` (repeatable),
  `--since <ISO date>`, `--hermes-home <dir>` (default `$HERMES_HOME` or `~/.hermes`),
  `--format json|text` (default `json`).
- Source: the board's cards and runs, and for each run the `owner_admitted` event, which
  names the profile's `state.db` and the session id. The session row gives the model,
  the request count, the token counts and the estimated cost.
- Output (`json`): `{"board", "cards": [{"card", "title", "issue", "role", "runs":
  [{"run", "model", "requests", "inputTokens", "outputTokens", "cacheReadTokens",
  "cacheWriteTokens", "costUsd", "session", "missing": bool}]}], "byRole": {...},
  "byModel": {...}, "total": {...}}`. `role` comes from the assignee
  (`if-worker` → `worker` and so on). `issue` comes from the idempotency key or the title.
  A run with no session row is listed with `"missing": true` and counts as zero.
- `text`: the same numbers as a short table, like the upstream report where it applies.
- It uses Hermes's own cost estimate. `pricing.json` is not ported.
- The exact table and column names of the board database and of `state.db` come from the
  real files on this machine (read-only) and from `docs/hermes-capabilities.md`.

## 9. Phase 4 additions

### 9.1 `cards.py review-card` (used by the skill `project-review`)

```
review-card --role auditor|explorer|scribe --run RUN_ID --brief-file F [--flow SLUG]
            [--base REF] [--round K] [--tier standard|strong | --model M] [--title T]
            [--max-runtime D] [--remote origin]
```

Steps, in order. Each is safe to run again after a failure part-way.

1. Validate. `RUN_ID` matches `YYYY-MM-DD-<slug>` with slug `[a-z0-9-]+`; `SLUG` matches
   `[a-z0-9-]+`. `--flow` is required for an explorer, `--base` for a scribe. `--round`
   defaults to 1. Refuse a brief over 8192 characters and tier `light` (exit 1).
2. Explorer only: exit 4 when a card assigned to `if-explorer` or `if-verifier` is `ready`
   or `running` on this board (`list --json`). Exit code 4 means "another browser card is
   in flight". Other boards are the PM's check, not the script's. The `verify` command
   gets the same check and the same exit code.
3. Workspace. Auditor and explorer: `--workspace dir:<absolute project root>`; no worktree.
   Scribe: branch `review/<RUN_ID>`, task `scribe_<RUN_ID>`,
   `worktree.py create --task scribe_<RUN_ID> --branch review/<RUN_ID> --base <BASE>`;
   reuse `.worktrees/scribe_<RUN_ID>` when it already is a worktree on that branch;
   workspace `worktree:<path>` with `--branch review/<RUN_ID>`.
4. Create the card: assignee `if-<role>`, `--skill issue-flow-<role>`, model from the
   tier. Idempotency keys `if-review:<RUN_ID>:auditor`,
   `if-review:<RUN_ID>:explorer:<SLUG>`, `if-review:<RUN_ID>:scribe:<ROUND>`. A returned
   card that is `done` or `archived` is an error: archive it first. Titles
   `review <RUN_ID> audit`, `review <RUN_ID> explore <SLUG>`, `review <RUN_ID> scribe r<K>`.
5. No forge write and no label change.

stdout: `{"card", "role", "run", "flow", "worktree", "branch", "base", "baseSha", "model"}`
(`null` for the fields a role does not have). The verdict is read with `verify-verdict`.
`finish` never deletes a `review/` branch: the PM pushes it and opens a PR from it.

### 9.2 Install layout

- `if-pm` gets these skills side by side in its skills directory: `issue-flow-pm`,
  `spec-to-issues`, `spec-update`, `project-planner`, `project-inherit`, `project-review`,
  `repo-mirror`. A skill reaches the PM scripts as
  `${HERMES_SKILL_DIR}/../issue-flow-pm/scripts/<name>`. Each installed skill gets the
  four shared reference files in its own `references/`.
- New card roles: `if-auditor` (`issue-flow-auditor`), `if-explorer`
  (`issue-flow-explorer`), `if-scribe` (`issue-flow-scribe`).
- Read-only guard: `if-checker`, `if-verifier`, `if-auditor`, `if-explorer`. Not the scribe.
- Toolsets. `if-auditor`: as `if-checker`, and `web` off. `if-explorer`: as `if-verifier`.
  `if-scribe`: as `if-worker`, with `delegation`, `browser`, `web` and `code_execution` off.

## 10. Projects registry, Discord binding and the dashboard plugin

Operator decisions (2026-12-01): one Discord bot for everything, attached to the `if-pm`
profile's gateway; a private server with one category for each client and one channel for
each project; client background lives in the repository, not in a profile; projects are
added from the Hermes web dashboard.

### 10.1 Registry

File `$HERMES_HOME/issue-flow/projects.json` (default home `~/.hermes`). It is local to the
machine and is never committed.

```json
{"version": 1,
 "projects": [{"slug": "widgets", "client": "acme", "path": "/abs/path/to/clone",
               "board": "if-widgets", "forge": {"type": "github", "owner": "acme", "repo": "widgets"},
               "discordChannel": "123456789012345678", "notifyTarget": "discord:123456789012345678",
               "addedAt": "2026-12-02T05:00:00Z"}]}
```

`slug` matches `[a-z0-9][a-z0-9-]{0,40}` and is unique. `client` matches the same pattern.
`discordChannel` and `notifyTarget` may be `null`. Writes are atomic (temporary file in the
same directory, then rename) and keep unknown keys.

### 10.2 `scripts/projects.py` (repository tool, installed to `$HERMES_HOME/issue-flow/projects.py`)

Rules of section 1 apply (one JSON line on stdout, one line on stderr on failure, argument
lists, no shell). Options for every command: `--hermes-home DIR`. Executables from
`ISSUE_FLOW_HERMES_BIN`, `ISSUE_FLOW_GH_BIN`, `ISSUE_FLOW_GIT_BIN`.

| Command | Steps, in order | stdout JSON |
|---|---|---|
| `list [--client C] [--cards]` | Read the registry. With `--cards`, add for each project the count of cards by status from `hermes kanban --board B list --json` (a board that cannot be read gives `"cards": null`). | `{"projects": [...]}` |
| `show --slug S` | One entry, with `cards` as above, and `exists`: whether `path` is a git repository. | `{"project": {...}}` |
| `add --slug S --client C (--path DIR \| --clone URL [--dest DIR]) [--board B] [--discord-channel ID] [--notify-target T]` | 1. Validate names; refuse a slug that exists. 2. With `--clone`: `gh repo clone URL DEST` when the forge is GitHub and `gh` exists, else `git clone URL DEST`; `DEST` defaults to `~/src/<client>/<slug>`; refuse a destination that exists and is not empty. 3. `path` must be a git repository with a remote `origin`; read the forge from the remote URL as `forge.py` does. 4. Board: default `if-<slug>`; create it when it is missing (`hermes kanban boards create`) and set its default working directory to `path` (the real subcommands and flags come from `hermes kanban boards --help`). 5. Write `<path>/.issue-flow.hermes.local.json` with `board` and, when set, `notifyTarget` (keep other keys); add that file name to `<path>/.git/info/exclude` when no ignore rule covers it. 6. With `--discord-channel`: set the channel prompt (section 10.3); `notifyTarget` defaults to `discord:<ID>`. 7. Append the registry entry. A failure after step 2 leaves the clone in place and says so. Safe to run again after a failure: steps that are already done are skipped, and the entry is written last. | `{"project": {...}, "created": {"clone": bool, "board": bool, "channelPrompt": bool}}` |
| `set --slug S [--client C] [--discord-channel ID\|none] [--notify-target T\|none]` | Update the entry, the local file and the channel prompt. | `{"project": {...}}` |
| `remove --slug S [--archive-board]` | Remove the channel prompt and the registry entry. Never deletes the clone. The board is archived only with `--archive-board`. | `{"removed": S, "boardArchived": bool}` |
| `channel-prompt --slug S` | Print the prompt text that step 6 would set, and change nothing. | `{"slug", "channel", "prompt"}` |

It never creates labels, never writes `.issue-flow.json` and never starts a PM: the PM's
Phase 0 does those.

### 10.3 Discord channel binding

The bot runs on the `if-pm` profile. For a project channel, `projects.py` sets
`discord.channel_prompts.<channel id>` in that profile's `config.yaml` to this text (one
template in the script; `<...>` filled from the entry):

```
This channel is the issue-flow project "<slug>" of client "<client>".
Repository: <path>. Kanban board: <board>. Forge: <type> <owner>/<repo>.
You are the PM of this project in this channel. Before any other action in a session, run
`cd <path>` in the terminal and load the skill `issue-flow-pm`. Work only on this
repository in this channel. Do not act on another project's repository or board from here.
```

How the key is written (the `hermes config set` form for a mapping keyed by a numeric
string, or a direct YAML edit when the CLI cannot express it) is decided from the real
CLI on a temporary Hermes home, and tested there. The gateway reads `channel_prompts`
again on the next message; no restart. The PM skill needs no change: its commands run in
the terminal's working directory, which `cd` sets and Hermes keeps between calls.

### 10.4 Dashboard plugin `issue-flow-projects`

Source in this repository under `plugins/issue-flow-projects/dashboard/`: `manifest.json`,
`dist/index.js` (a hand-written IIFE on `window.__HERMES_PLUGIN_SDK__`; no build step, no
dependency), optional `dist/style.css`, and `plugin_api.py` (a FastAPI `router`, mounted by
Hermes under `/api/plugins/issue-flow-projects/`). Installed by
`install.sh --dashboard-plugin` to `$HERMES_HOME/plugins/issue-flow-projects/`, together
with `projects.py` to `$HERMES_HOME/issue-flow/projects.py`.

- Backend routes call `projects.py` as a subprocess and return its JSON: `GET /projects`
  (`list --cards`), `GET /projects/{slug}`, `POST /projects` (add), `PATCH /projects/{slug}`
  (set), `DELETE /projects/{slug}` (remove), `GET /projects/{slug}/usage` (runs `usage.py`
  from the `if-pm` profile's installed skill with `--board`), `GET /clients` (distinct
  clients). A script failure becomes an HTTP 4xx or 5xx with the script's stderr line as
  the detail. Inputs are validated with the same patterns before the subprocess call; no
  input reaches a shell.
- UI: one tab "Projects". A table grouped by client: project, repository, board, cards by
  status, Discord channel. An "Add project" form (client, slug, existing path or clone URL,
  Discord channel id). Per project: edit channel, remove (with a confirm), show usage.
  It uses the SDK's components and theme variables, and no external network resource.
- The plugin shows registry and board state. It does not start, stop or talk to a PM.

### 10.5 Desktop half of the plugin (the Hermes desktop app and its Webapp)

Section 10.4 builds a web dashboard plugin, which only `hermes dashboard` shows. The
desktop app and the Webapp that a gateway serves (`webapp.enabled`) use a different plugin
system (`website/docs/developer-guide/desktop-plugin-sdk.md`). The operator uses the Webapp,
so the package also ships a desktop half.

- File: `plugins/issue-flow-projects/desktop/plugin.js`, one hand-written ESM file, no build
  step, no dependency beyond what the SDK reference says a disk plugin may import, and no
  external network resource. The package stays one folder ("One package, both SDKs").
- It contributes one page "Projects" with a sidebar nav entry. The page has the same
  functions as the dashboard tab: projects grouped by client (repository, board, cards by
  status, Discord channel), the add form (client, slug, existing path or clone URL, Discord
  channel id), edit channel, remove with a confirm step, and the usage view.
- All data goes through `ctx.rest` to the existing routes of `dashboard/plugin_api.py`.
  The backend does not change. A failing or disabled backend shows the error text in the
  page; it never throws out of the plugin.
- Card counts and usage are slow (seconds): the page shows the registry first, marks
  counts as "loading", and never shows "unavailable" before the request has ended.
- `install.sh --dashboard-plugin` also makes the desktop half loadable on this host, in
  the way the Hermes source does it for a unified package (found by reading the source;
  cite file:line), and `--uninstall --dashboard-plugin` removes what it added. Any step
  the operator must do in the app (enable switch, Rescan) is printed as an ACTION line.
