# Working with issue-workers (PM-facing)

The worker's own runbook and limits live in its **self-contained skill**
(`skills/issue-flow-worker/SKILL.md`, pinned to each worker card as `issue-flow-worker`) —
the PM does not pass that runbook. This file is the PM's side: how to launch a worker, what
to hand it, and how to react to what it returns.

## Launch

Launch with `cards.py launch`, one card per claimed issue, up to `concurrency` cards at
once (across all live batches):

```bash
python3 ${HERMES_SKILL_DIR}/scripts/cards.py launch --issue <n> --slug <slug> \
  --base <remote>/epic/<m>-<slug> --brief-file <brief file> --tier <light|standard|strong>
```

It creates the worktree `.worktrees/worker_<n>` on `issue/<n>-<slug>` from the base, creates
the card (assignee `if-worker`, skill `issue-flow-worker`, idempotency key `if-issue:<n>`,
model from the tier through `.issue-flow.hermes.json`), sets `status:in-progress`, and
comments `worker launched: <card id>` on the issue. Keep the **card id** it prints: it is the
worker's address for everything below, and it outlives this session. One card covers the
whole life of the issue — rework, checkpoint and escalation are new runs of the same card.
In a session of a card, each of them is a new card in the same worktree
([headless-card.md](headless-card.md#send-a-worker-back)).
Repair round 3 is a new card everywhere, and `cards.py rework` makes it.
See [worktrees.md](worktrees.md) for how the worktree is made and removed.
Sequenced batch members (dependency chains) launch only after their predecessor
sub-merges. The PM reads each card's events (SKILL.md, *Reading a worker notification*) —
it does **not** sit and wait. In an unattended run it waits with `cards.py wait` (SKILL.md,
*Unattended run* point 1).

The worker is an **independent engineer** (on the tier the plan named, or on the model of
its repair round or of the one escalation of SKILL.md C1): it may research (web), use the MCP servers of the
`if-worker` profile, and spawn its own `delegate_task` children — all on the
**standard** tier, all **confined to that issue's worktree** and its own scratch directory,
and all finished before it returns its verdict. The PM sets none of this;
it lives in the worker's runbook. A worker may also **file new untriaged issues**
for out-of-scope discoveries — but only those that pass the filing gate (behavior, a
user-visible output, a guard that guards nothing, a blocked epic, a maintainer ruling).
Every other discovery it repairs in its own PR, within the files its change already
touches, and reports in `notesForPM` when the repair would reach wider. Filed issues are
picked up by the **next scheduled sweep** (SKILL.md, Stage A0/A: on load, before a merge
gate, or when the ready pool empties) — a routine worker completion does *not* trigger a
full re-triage. `notesForPM` is the exception: read it on every verdict, because a note
the PM never routes is a finding lost.

## Handoff brief (the only thing the PM passes in)

```
issue:        #<number> — <title>
branch:       issue/<number>-<slug>   (cards.py launch creates it and starts the card on it;
                                       the PM passes no worktree path)
base:         <remote>/epic/<n>-<slug>   (the integration branch; <remote>/<dev> only for standalone/hotfix.
                                       Pass the same value to cards.py launch --base. A new card
                                       for an issue whose earlier card is gone passes
                                       <remote>/issue/<number>-<slug> — the branch already has
                                       commits and a PR. See Rework below.)
ci:           skip | run               (skip = batch member: draft PR, [skip ci] commits, local checks.
                                        run = standalone/hotfix: normal PR, watch provider CI,
                                        or run the local suite in a repository with no CI)
batch:        epic #<n> | batch #<n> | standalone
members:      <count of members in the batch; 1 for standalone/hotfix>
              (how the worker knows whether a crossCheck is owed — never omit it)
crossCheck:   <URL of the batch cross-check comment on the tracking issue>
              (required whenever `members` > 1; `n/a` for standalone/hotfix and for a
               single-member batch — SKILL.md Stage B step 4 skips the check there.
               The worker validates this as its first action on every run and returns
               `blocked` without doing any work if it is absent, empty, "pending", or
               unresolvable — see SKILL.md Stage B step 5.)
remote:       <remote>
forge:        the run configuration's forge block, passed verbatim: {type, host, owner,
              repo, interface}. The worker uses it to pick gh or tea. Never omit it; a worker
              that has to guess the forge is a worker that fails on its first tracker call.
plan:         <the plan the PM already commented on the issue, or a link to that comment>
conventions:  <test cmd, lint cmd, merge style, repo specifics>
practices:    tdd: true|false            (tests land with or before the implementation)
              ddd: true|false            (model the domain concepts the plan names)
              e2e: none|user-facing|all  (when an E2E spec is required)
              coverage: <n>|null         (threshold to report in localChecks)
              commitStyle: <e.g. conventional>
              docs: none|public-api|all
steRule:      <path to the writing standard: .claude/rules/ste.md when the project has one
               (the planner writes it), else ${HERMES_SKILL_DIR}/references/ste.md — absolute>
```

The brief is the card body. Write it with `write_file` to a scratch directory outside the
repository and pass the file as `--brief-file`. Keep it under 8192 characters: when the card
context has more than 100,000 characters, Hermes shows a worker only the first 8 KiB of the
body. `cards.py` refuses a longer brief and writes nothing. Link the plan comment instead of pasting a long plan.

The brief has no `escalation:` field when you launch. `cards.py escalate` adds the
escalation as a card comment that starts `escalation:` (the reason, then the
`blocker` of the lower-tier run, quoted), and the worker's runbook reads either form. The
model is not a brief field either: the tier goes to `cards.py launch --tier`, and only
`cards.py escalate` and repair round 2 of `cards.py rework` move a card to `strong`.

The brief has no `pluginRoot`. The worker's runbook resolves its `references/` and
`scripts/` paths (forge operations, the writing standard, the finding policy, the Gitea
CI-watch script) through `${HERMES_SKILL_DIR}`, the directory of its own skill. The reader of
tracker text, `trusted_text.py`, is there, too. Pass
`steRule` as an absolute path for the same reason: the worker cannot resolve a path that is
relative to the PM's skill.

`crossCheck` is not optional on a multi-member batch: it is the field that makes the step-4
gate un-skippable, because you cannot fill it in before the comment exists. A worker that
receives no `crossCheck` line cannot tell "the check was skipped" from "the PM forgot the
field", so it treats both as `blocked`.

`steRule` is not optional decoration: the worker writes **code comments, docstrings, test
names, and its PR body** to that standard, using the spec's `## Terms` vocabulary. Pass
the project's own copy whenever it exists. Hermes does not load `.claude/rules/` files by
path, so the brief is how the worker finds it.

`practices` comes from the session's [run configuration](session-config.md) and is part
of the worker's **definition of done** — not advice. A worker that cannot satisfy one
returns `needs-feedback` naming the practice; the PM checks them at the sub-merge gate
and does not waive them there.

**Do not create the worktree yourself.** `cards.py launch` makes it (through
`worktree.py`) under `.worktrees/worker_<n>` from the base you name, copies the project's
`.worktreeinclude` matches in, and starts the card in it. The path is `workspace_path` in
`hermes kanban --board <slug> show <card> --json`; the worker also reports its `pwd` as
`worktree` in its verdict. The PM's job is
to keep `.worktreeinclude` accurate — a worktree is a fresh checkout of *tracked* files,
so `.env` and local secrets are otherwise missing and env-dependent suites fail as
`blocked`. And remember the worker **cannot answer a permission prompt**: every command
it needs must be allowed by the approval settings of the `if-worker` profile.

## Rework: the same card runs again

Several gates send an issue **back to the worker** — an unevidenced criterion, a missed
practice, a review comment, a conflict to resolve. A comment reaches a run that still works
([worktrees.md](worktrees.md#messaging-a-worker)), but Hermes has no way to resume a finished
run. So every one of them goes back the same way:

1. Post the findings on the forge first (an issue comment, or a PR comment for review
   feedback). The tracker stays the source of truth.
2. Write the same findings to a file (at most 2048 characters; link the forge comment for
   more) and run
   `python3 ${HERMES_SKILL_DIR}/scripts/cards.py rework --issue <n> --card <id> --findings-file <file>`.
   It needs the card in `review` or `blocked` (exit 2 otherwise), adds the findings as a card
   comment, and queues the card again. It counts the repair round and sets the model of that
   round (SKILL.md C1 step 1c). For a merge conflict, add `--conflict`: that is no round.
   After the last round it exits 3. Then set `status:needs-feedback` and ask the operator. For a fix
   worker, set no label: post the findings or the `blocker` on the tracking issue, and ask the operator.
3. A fresh run of the same card starts in the same worktree, on the same branch, with the
   same PR. It reads the card's earlier attempts and its comment thread, so nothing is
   re-pointed and nothing can be lost. The comment is authoritative for the worker.
4. Repair round 3 runs on the other provider. The command archives the card and makes a new
   one on the same branch, with the same PR. The findings are in its brief. When the old
   worktree has work that is not pushed, the command refuses and names the reason. Go on
   with the `card` that it prints.

A new card is the fallback only when the issue has no open card (a card archived by hand,
or SKILL.md Phase 0 step 12). Its brief carries `base: <remote>/issue/<number>-<slug>` — the
published branch — and the same `--base` goes to `cards.py launch`, plus the plan, the PR
number, what the gate rejected, and **the same `crossCheck` URL the original brief
carried** (or the newest one of a card comment `crossCheck: `): a new card runs the First action
exactly like a fresh launch and returns
`blocked` without it. Passing the integration branch as `base` here would point the issue
branch at it and orphan the PR's commits. For a fix worker, run `cards.py launch --fix` with the same
`--slug` and with `--base <remote>/fix/<n>-<slug>`. A session of a card always takes a new card, and `base`
stays the one of the old brief ([headless-card.md](headless-card.md#send-a-worker-back)). There the
worktree has the branch already, so nothing is re-pointed.

The card keeps its worktree until the issue is `status:batched` or terminally parked —
not only between repair rounds, but across checkpoints and the escalation too.

## Return contract

**This mirrors the schema in `skills/issue-flow-worker/SKILL.md`, which is authoritative** —
only the runbook reaches the worker at runtime, so that file decides what is emitted and
this one must track it. Change both together, or the PM reads a field the worker never
sends.

The worker returns exactly this object as its verdict: the `metadata` of its
`kanban_request_review` call (`ready-to-merge`, `checkpoint`), or the reason string of its
`kanban_block` call (`needs-feedback`, `blocked`). In a card context of more than 100,000
characters, Hermes cuts a verdict over 4096 characters, so the worker keeps long evidence in the PR or an issue comment.

```json
{
  "type": "object",
  "required": ["issue", "outcome", "detail"],
  "properties": {
    "issue":      { "type": "number" },
    "branch":     { "type": "string" },
    "worktree":   { "type": "string", "description": "the worker's own worktree path (its pwd) — the same path as the card's workspace_path" },
    "prNumber":   { "type": "number" },
    "outcome":    { "type": "string", "enum": ["ready-to-merge", "checkpoint", "needs-feedback", "blocked"] },
    "detail":     { "type": "string" },
    "remaining":  { "type": "string", "description": "what is done, what is left, the next concrete step (required when outcome is checkpoint)" },
    "localChecks":{ "type": "string", "description": "what was run and the result, e.g. 'pytest 212 passed; ruff clean; build ok' (required when ci: skip, and in a repository with no CI)" },
    "criteria":   { "type": "array", "description": "one entry per acceptance criterion in the issue — required for ready-to-merge",
                    "items": { "type": "object", "required": ["text", "met", "evidence"],
                               "properties": { "text": {"type":"string"}, "met": {"type":"boolean"}, "evidence": {"type":"string"} } } },
    "question":   { "type": "string" },
    "blocker":    { "type": "string" },
    "openThreads":{ "type": "number" },
    "notesForPM": { "type": "string", "description": "findings outside this issue that the worker neither filed nor repaired — a stale record in a file its change never touched, a wider prose drift; one line each, null when there are none" }
  }
}
```

## How the PM reacts to each verdict (Stage C1)

For a fix worker, no row sets or removes a status label, and `cards.py answer` gets no `--status`
(SKILL.md Stage C1).

| outcome | PM action (the gate) |
|---|---|
| `ready-to-merge` | For a fix worker, `ready-to-merge` has its steps in SKILL.md Stage C2 steps 3 and 4: no checker card, and no `cards.py merge`. Verify threads resolved + `localChecks` green (or CI green when `ci: run`) + the **pre-patch check** when the PR adds or changes tests (`localChecks` states the new tests failed against the pre-patch code — absent goes back to the worker) + **every acceptance criterion in `criteria` met and evidenced** (missing/unmet/unevidenced → back to the worker with `cards.py rework`, see Rework; disputed → `needs-feedback`; wider than the rule of the issue → neither, correct the criterion: SKILL.md C1 step 1c) + the **independent criteria check** (SKILL.md C1 step 1c: `cards.py check` on the PR head, never below `standard`, with the criteria quoted from the issue and never the worker's verdict, then `cards.py check-verdict`; any `unmet` or `unclear` criterion that is exact, and that the checker could run (otherwise a new check of the same commit, SKILL.md C1 step 1c) → back to the worker with `cards.py rework`, quoting the checker's `status` and `evidence`, for its next **repair round**, then the whole gate again with a re-check on the new head; a re-check that still finds one → one of the three cases of SKILL.md C1 step 1c: a new check of the same commit, the next repair round, or, after the last round, `status:needs-feedback` and the question to the operator; merge only the `headSha` it checked; when the `notes` of a verdict name an existing test that the branch deletes, skips or weakens, and no criterion requires that edit, treat the edit as an `unmet` criterion, also for a standalone PR); look for a conflict vs the integration branch before the checks start (SKILL.md C1 step 1c); then **`cards.py merge --issue <n> --card <id> --pr <pr> --check <card> [--check2 <card>] --title "<title>"`** (SKILL.md C1 step 4 — it reads the checks itself, squash-merges with `[skip ci]` in the body, completes the card, deletes the member branch once Hermes has removed the worktree, and sets `status:batched`); then **check what landed** — fetch the integration branch and grep its head, re-triggering only per C1 step 4b (SKILL.md C1 step 4b); then tick the tracking checklist, handle a worktree that `merge` reports as kept (SKILL.md C1 step 6), launch any sequenced successor. When the batch completes → batch gate (Stage C2). Standalone/hotfix: gate the PR like a batch PR into dev (the batch-PR column of `prAuthority` — [session-config.md](session-config.md)), run the same criteria check on the PR head (`base` is dev; the same cases after a failed check), merge `--squash` without `--delete-branch` (a hotfix that brings reverted work back gets `--merge` and never `--squash`: [deploy.md](deploy.md#land-the-reverted-work-again)), **close the issue** (`Closes #` auto-closes only when dev is the default branch; otherwise close it manually with a comment linking the PR) and clear its status label, `cards.py finish`, then Stage D directly. No escalation for a proof that nobody here can run: [criteria.md](criteria.md#a-proof-that-cannot-run-here) has its step. |
| `checkpoint` | The worker hit its turn budget with work pushed; nothing is wrong. Run the **same card** again with `cards.py checkpoint --issue <n> --card <id> --remaining "<one line>"`: the next run is a fresh process with an empty context — which is what the checkpoint exists for — in the same worktree, and it reads the full `remaining` from the prior attempt. **When the issue was escalated**, the card keeps its `strong` model and its `escalation:` comment, and the PM posts no second `escalated:` comment: it is the same attempt (*escalation* row below). Keep the worktree. **Leave the status label untouched** — `status:in-review` if the worker had opened its PR, `status:in-progress` if it checkpointed before that; both are correct and the next run adopts the open PR. `cards.py checkpoint` posts the one terse `checkpoint <k>:` comment (the chain cap counts these; for a fix worker, only the ones with the line `branch: <its branch>`). **Does not free the slot** — the issue is still in flight. No gate, no digest line. |
| `needs-feedback` | Label `status:needs-feedback`, post `question` as an issue comment, park per the feedback policy (notify with `discord ask`, once; ask interactively only when it gates work; in an unattended run, never ask: SKILL.md, *Unattended run* point 4). The card stays `blocked` with its worktree; the answer goes to it with `cards.py answer --issue <n> --card <id> --text-file <file> --status <label>` (SKILL.md C1). Free the slot. **Never escalated:** it is a product question for the operator. |
| `blocked` | A missing `crossCheck` is the PM's own omission: post it, and give the card the URL with `cards.py answer` (the text `crossCheck: <URL>`, no `--status`; SKILL.md C1). The acceptance of the issue ended (`accepted: false`) → remove the `status:` label, post no comment, list it in the digest (SKILL.md C1). A **technical** blocker — the worker cannot make the tests pass, or has no way forward in the code — → **escalate to the strong tier** (below; a `light` card goes to `standard` first with `cards.py step-up`). When no repair round is left, set `status:needs-feedback` and ask the operator instead. For a fix worker, set no label: post the findings or the `blocker` on the tracking issue, and ask the operator. A standalone PR whose CI never ran is not blocked: go on with "Standalone/hotfix" (SKILL.md C1). Any other blocker (a permission refusal, a missing env file, a red base, an external service) → label `status:blocked`, comment naming `blocker`, free the slot; the card stays `blocked` until the blocker is gone, then `cards.py answer` with what changed. |
| *escalation* | Triggered only by a technical `blocked`. A failed check starts a repair round instead (SKILL.md C1 step 1c). No escalation for a proof that nobody here can run: [criteria.md](criteria.md#a-proof-that-cannot-run-here) has its step. A card on `strong` or on another provider has no escalation: then `status:blocked`, when a repair round is left. A card that `cards.py quota-switch` moved goes on with `cards.py rework` instead. A fix worker on `strong` or on another provider with a round left gets no label: post the `blocker` on the tracking issue, and ask the operator. Each escalation and each tier step counts as one repair round. After the last round, both commands exit 3, and in each case the issue gets `status:needs-feedback` and not `status:blocked`. A card on the `light` tier moves to `standard` first with `cards.py step-up --issue <n> --card <id> --reason "<reason>" --findings-file <file>`, which is not the escalation (SKILL.md C1). At most one escalation for each member and for each fix worker: `cards.py escalate --issue <n> --card <id> --reason "<reason>" --findings-file <file>` counts the comments that start `escalated: ` or `escalated to Opus: `. When the escalation of that comment stopped before its end, the same command goes on. Only for a finished escalation, it exits 3 with `was already escalated`, and the issue then goes to `status:blocked` with the findings instead. For a fix worker, after each of the two messages of exit 3, set no label: post the findings or the `blocker` on the tracking issue, and ask the operator. Without such a comment, it comments `escalated: <reason>` (the tracker trace, Core invariant 6), sets the card's model to `modelStrong`, adds the findings as an `escalation:` card comment, and queues the same card again; leave the label and the slot. The strong verdict goes through the same gate. When a new check of the same commit is enough, run that check first. When its check fails, the next repair round starts, if one is left. (SKILL.md C1, "Escalation to the strong tier".) |
| *(no verdict)* | A card in `running` or `ready` → not an outcome; keep the slot, the verdict follows. A card in `review` or `blocked` with no verdict JSON (Hermes blocked it after failed runs, or the metadata does not parse) → run it once more with a card comment that asks for the verdict (`cards.py checkpoint` from `review`, `cards.py answer` from `blocked`; neither is a repair round), then `blocked`. For an issue already gated → ignore. (SKILL.md, *Reading a worker notification*.) |

**Before the merge of a member, do SKILL.md C1 steps 3 and 4.** They have the authority gate and the
look at the other members. Under `propose-only`, a person merges the PR, and `cards.py merge` does
only the missing steps. After a standalone merge, look at the epic of the issue, as SKILL.md C1 says.

**The second and the third return of a member can have one more step.** It comes before the
next repair or the question to the operator. See SKILL.md C1 step 1c.

SKILL.md C1 step 1 says which threads count. In a repository with no CI, read `localChecks` also when
`ci: run`. It does not replace the suite run of the PM (SKILL.md C1, "Standalone/hotfix").

**On every verdict, read `notesForPM`** — it carries findings the worker neither filed nor
repaired, and it is the only place they exist. Put each one through the filing gate: a
gate-passing finding becomes an issue, everything else becomes a **pending repair** in your
`flow:status` marker block, taken by the next batch that touches those files. A
`notesForPM` you do not read is a finding the worker deliberately did not file because this
policy told it not to.

After handling any verdict, top the pipeline back up to `concurrency`.

## Why this keeps the PM thin

The worker returns a few lines, not the diff/logs/files it churned through. The PM holds
only pointers + the verdict — the context discipline in
[parallelism.md](parallelism.md). The expensive context lives and dies inside disposable
workers, so a single session can clear far more issues than one context window could
hold.
