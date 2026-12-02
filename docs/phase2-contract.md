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
- `.issue-flow.hermes.local.json` (gitignored): `board`, the Kanban board slug.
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
