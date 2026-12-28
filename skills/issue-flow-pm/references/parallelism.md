# Parallelism & subagents

issue-flow runs faster by fanning work out to subagents and by carrying **multiple
issues in flight at once**, each isolated in its own git worktree. This file is the
reference for *how* and *when* to parallelize. The phase instructions in `SKILL.md`
point here.

## The one rule that makes hybrid safe

**Decisions never run inside a `delegate_task` child or a card.** Both are
non-interactive: a child has no `clarify`, and a card runs headless with nobody to answer.
Anything that needs a human judgment call (product behavior, ambiguous requirement,
irreversible choice) must be resolved on the **main thread**, where you can `clarify` or
park the issue `status:needs-feedback` immediately. In a run with no operator there is no
`clarify`, and the number of children is small: see SKILL.md, *Unattended run*.

A child is a **pure, decision-free executor**. If a child encounters a real decision, it
does **not** guess: it returns `{ needsFeedback: true, question: "<the specific question>" }`
for that work unit and stops that unit. The main thread reads this when the `delegate_task`
call returns, then surfaces it to the user / labels the issue. A worker card does the same
with its `needs-feedback` verdict.

Consequence for alerting: work placed in a child only reports "needs input" when the
`delegate_task` call returns, and a card only when its run ends — not the instant the
decision arises. So keep decision-prone work on the main thread; push only mechanical,
already-decided work into children and cards.

## What is safe to parallelize

| Stage | Work | Parallel? | Mechanism |
|---|---|---|---|
| plan (PM, Stage B) | Locate files, map call sites | ✅ read-only | one `delegate_task` call, one task per area |
| implement (worker) | Edit code | ⚠️ only if file sets are **disjoint** | worktree-per-issue; within an issue, sequential unless partitioned |
| self-review (worker) | Review diff by dimension | ✅ read-only | one `delegate_task` call: correctness / security / maintainability / frontend / backend |
| verify (worker/batch CI) | Read failing logs | ✅ read-only | one `delegate_task` call, one task per failing job |
| across issues | Multiple issues at once | ✅ with isolation | one card, git worktree and branch per issue, concurrency cap |
| across batches | Multiple integration branches live | ✅ but prefer finishing one | batch-level conflicts resolved once at the batch gate |
| within a dependency chain | Sequenced members | ❌ sequential by design | each forks the integration branch after its predecessor sub-merges |

Writes to the **same worktree** must never run concurrently — that corrupts the tree.
Two write-agents are safe only when they touch **provably disjoint** paths (e.g. one
in `frontend/`, one in `backend/`), or when each gets its **own** worktree.

## Multiple issues at once (worktree isolation)

The old "one issue in `status:in-progress` at a time" rule is replaced by a
**concurrency cap** `concurrency` (default 3; let the user override), counted
**across all live batches**. Up to `concurrency` issues may be `status:in-progress`
simultaneously, **each in its own worktree**. Members of a dependency chain are the one
exception to "launch whenever a slot frees": they run **sequentially** within their
batch — each launches after its predecessor sub-merges into the integration branch.
Count the slots from the board (SKILL.md Stage B step 2), not from memory. The Hermes
setting `kanban.max_in_progress` caps running cards across every board on the host, so
it cannot stand in for this repository's `concurrency`.

Setup per issue: the PM creates no worktree by hand. `cards.py launch` runs
`worktree.py create`, which makes `.worktrees/worker_<n>` on `issue/<number>-<slug>` from the
base (the batch's integration branch; `<remote>/<dev>` only for standalone/hotfix work —
see [batching.md](batching.md)), and then creates the card in that worktree (see
[worktrees.md](worktrees.md)):

```bash
python3 ${HERMES_SKILL_DIR}/scripts/cards.py launch --issue <number> --slug <slug> \
  --base <remote>/epic/<n>-<slug> --brief-file <brief file> --tier <tier>
```

Rework, checkpoint and escalation are new runs of the **same card** in the same worktree, so
a second attempt cannot reset away the first attempt's commits. Repair round 3 is a new card on the
same branch, which `cards.py rework` makes. In a session of a card, each
further run is a new card in the same worktree
([headless-card.md](headless-card.md#send-a-worker-back)). A new card for an issue
whose card is gone passes the issue's **own published branch** as the base
(`<remote>/issue/<number>-<slug>`).

- `<remote>` is detected in preflight (`git remote` — usually `origin` but never
  hardcode it).
- Each worktree is a fully independent checkout: build, test, commit, push there.
- The main thread owns the loop and the gates; it launches one card per issue and reacts
  to each card's events as issues complete (SKILL.md, *Reading a worker notification*).

Cleanup on merge (or abandonment) — Hermes removes a card's worktree when the card
completes and the tree is clean and fully pushed. The PM merges the member, completes the
card and deletes the member branch once the tree is gone, all with one command, and sweeps
for leftovers from earlier sessions:

```bash
python3 ${HERMES_SKILL_DIR}/scripts/cards.py merge --issue <n> --card <id> --pr <pr> --check <card> --check2 <card> --title "<title>"
git worktree list --porcelain                                       # leftovers under .worktrees/
python3 ${HERMES_SKILL_DIR}/scripts/worktree.py remove --project . --task worker_<n> --merged   # a kept tree, after the merge
git worktree prune
```

**Two different issues touching the same files is allowed and expected.** Their edits
are isolated by separate worktrees, so concurrent work never corrupts anything. The only
consequence is a possible merge conflict when the second one sub-merges into the
integration branch. That is not a reason to avoid scheduling the issues together. The PM
finds the conflict at the sub-merge gate (Stage C1 steps 1c and 2) and does not resolve it
by hand. The conflict is resolved **once, against a stable integration branch** — no CI
re-runs, and no rebase of the sibling PRs. Do **not** steer the schedule to dodge file
overlap; isolation and one rework of the later member is the design. (A mechanical conflict
goes back to the worker of the member on the same card, with `cards.py rework --conflict`. A semantic
conflict — two intents on the same logic — is a decision and goes to
`status:needs-feedback`. When overlap is *known and heavy*, prefer
putting both issues in the same batch sequenced, so the second builds on the first.)

## Claim race (compare-and-set)

With several issues (and possibly several machines) in flight, picking and claiming
must be atomic-ish. Just before swapping `status:ready → status:in-progress`,
**re-read** the issue's current labels and assignees. If another worker already moved
it (label gone, or assignee set), abandon it and pick the next. Assign `@me` as part
of the claim so the assignee acts as the lock signal.

For an issue claim across machines, re-read-and-hope has a real gap: two
workers can both read "unclaimed" and both proceed to set the forge labels.
Gate entry to that write with the git-native CAS helper first — it doesn't
replace the forge label swap, it decides who is allowed to attempt it:

    python3 "${HERMES_SKILL_DIR}/scripts/state_cas.py" set --repo . --remote origin \
      --key issue-<n> --expect absent --value '{"owner":"<worker-id>"}'

Only the worker whose call exits 0 proceeds to set `status:in-progress` and
the assignee on the forge. Exit 2 (`reason: stale`) or exit 3
(`reason: race-lost`) both mean someone already holds it or won the race —
abandon and pick the next issue rather than racing the forge write too. Exit
4 is different: it means the fetch/push itself failed (network, auth, or a
push rejected for a reason other than someone else's write) — **not** that
the key is claimed. Retry rather than treating it as a lock. Branch on the
printed `reason`, not the bare exit code: a malformed invocation (a typo'd
flag) also exits 2, from argparse itself, with no JSON on stdout at all — a
caller that only checks the exit code reads that the same way as
`reason: stale` and wrongly abandons a claimable issue.

**Release on completion or abandonment**, or the key is claimed forever —
the **claim** gate above is always `--expect absent`, so a key that is still
written blocks the next claim until it is released or taken over (`set`
itself takes any JSON as `--expect`, including a value read back from a
prior `get` — that's what Takeover below relies on). When a worker finishes
an issue, or abandons a claim it made (crash, reassignment, the issue
getting reopened), release the key with the CAS-guarded `delete`:

    python3 "${HERMES_SKILL_DIR}/scripts/state_cas.py" delete --repo . --remote origin \
      --key issue-<n> --expect '{"owner":"<worker-id>"}'

**Takeover**, for when the forge says unclaimed but the ref still says
claimed (the release above was skipped — a crashed worker, a session that
never got to run it): `get` the current value and `set` with that exact
value as `--expect`, so the takeover only succeeds against the state you
actually observed, not a guess:

    python3 "${HERMES_SKILL_DIR}/scripts/state_cas.py" get --repo . --remote origin --key issue-<n>
    # → {"key": "issue-<n>", "value": {"owner": "worker-a"}}
    python3 "${HERMES_SKILL_DIR}/scripts/state_cas.py" set --repo . --remote origin \
      --key issue-<n> --expect '{"owner":"worker-a"}' --value '{"owner":"<worker-id>"}'

**What this actually guards, today.** `issue-flow` documents one PM per repo per
session; nothing here coordinates two PM sessions against the same tracker.
Under that model the PM's own sequencing already serializes every claim it
issues, and the CAS's load-bearing case is a *user* starting a second,
overlapping `issue-flow` session by hand (nothing prevents that) — not an
intentional multi-machine deployment this plugin sets up or documents
elsewhere. Treat "possibly several machines" above as describing that
accidental-overlap case, not a supported feature, until a real multi-PM mode
exists.

**Reverse skew has no reconciliation.** The Invariant 6 sweep (SKILL.md,
Stage A0/A) re-derives an issue's `status:`/assignee from the forge on every
cycle, but it never reads a CAS ref — so a ref left `claimed` after a crashed
or abandoned worker, with the forge already showing the issue unassigned, is
invisible to that sweep. Nothing currently notices; it waits for a human or a
future worker to run Takeover by hand. Folding a CAS check into the sweep
(for each `status:ready` issue about to be claimed, `get` its key and
Takeover if the ref's owner no longer matches the forge assignee) would close
this, but is not implemented.

## Specialist reviewers (worker self-review)

Run reviewers as one `delegate_task` call over the PR diff, one task per lens. Default lenses, pruned to what
the diff actually touches:

- **correctness** — logic, edge cases, regressions
- **security** — injection, authz, secrets, unsafe deserialization
- **maintainability** — always on: the slop a green suite never catches. Check the diff
  **rule by rule** against the project's `.claude/rules/quality.md` when it exists (the
  planner scaffolds it), reporting a pass/fail verdict per rule; else use this default
  list: try/catch that only rethrows or logs-and-continues; defensive casts or null
  checks against states the types already exclude; abstractions with a single caller;
  configuration for a value nothing varies; dead or commented-out code; comments that
  restate the code. This lens exists because test-passing does not measure
  maintainability, so nothing else in the loop penalizes it — and a per-rule verdict is
  auditable where "looks clean" is not.
- **frontend** — only if the diff touches UI/client code: a11y, state, render cost
- **backend** — only if the diff touches server/data code: API contracts, queries, migrations

Each reviewer returns structured findings; the main thread dedupes, posts them as PR
comments, and fixes the real ones. A reviewer that wants a product decision returns
`needsFeedback` rather than inventing intent.

**Check what the diff does not contain before you trust a clean review.** A reviewer can
only see what you hand it, and a diff silently omits things: a file git classifies as
**binary** appears as `+0/-0` with a byte-size change and no content at all, so a lens over
that diff reports nothing and reads as a pass. Measured in a live run — a test file
carrying NUL bytes as a deliberate key separator was binary to git, and six added tests
were invisible to every reviewer and to the sub-merge gate. Generated files, lockfiles and
anything above the host's diff-size cap fail the same way.

So: compare the PR's **file list** against what the diff actually shows. Any file with a
size change but no visible content is **unreviewed, not clean** — review it by reading both
versions directly, and say in the review which files were handled that way. This is the
same failure the loop meets elsewhere in other clothes: a self-skipping test suite exits 0,
a CI job that never started reports a check, a binary file shows an empty diff. **Absence of
signal is not a pass.** Wherever a gate reports green, confirm the thing it was gating
actually ran or was actually read.

Detect the binary case mechanically instead of relying on a reviewer to notice: `git
diff --numstat <base> <head>` reports `-\t-` for any file git treats as binary. (It has
no byte-delta column, so it cannot by itself surface an oversized-diff omission — for
that, compare `git cat-file -s <base>:<path>` against `<head>:<path>` for files whose
line-count delta looks implausibly small next to their blob-size delta, or check the
file against the host's diff-size cap directly.) Route flagged paths to a direct-read
step before the review agent ever sees the PR diff, rather than trusting it to catch
the gap.

### Example review fan-out (`delegate_task`)

One `delegate_task` call with one task per lens. It is decision-free: each child only
*finds and reports*, it never edits or merges. Each child sees nothing of the caller's
context, so the diff (or the command that prints it) and the shape of the answer go into
every task:

```
tasks:
  - goal: "Review this PR diff through the <lens> lens ONLY. Report real, actionable
           issues. Do NOT invent product intent — if a finding needs a human decision,
           set needsFeedback: true. Read only; change no file."
    context: "<unified diff from `forge.pr.diff`, or the git diff command and the
              worktree path>. For the maintainability lens, append the project's
              .claude/rules/quality.md when it exists, and ask for a pass/fail verdict
              per rule."
    output: "JSON {lens, findings: [{severity: blocker|major|minor, file, line, problem,
             fix, needsFeedback}]}"
  - ... one task for each of correctness, security, maintainability, frontend, backend
```

## How many issues per session?

There is **no technical limit on issues per session.** The binding constraint is the
**main thread's context**, not a counter. The session's `runLength` — confirmed with the
user at startup ([session-config.md](session-config.md)) — is a *scope and cost choice*
(one batch / N issues / until the backlog empties / until you stop me), not the real
ceiling.

What actually extends the session is **context discipline** (next section) plus the
fact that **all durable state lives on the forge**, not in context. Labels, comments, and
PRs are the source of truth. So when the harness compacts context, or you start a
fresh session, **Phase 0 state recovery rebuilds everything from the tracker** and the loop
continues. A "session" can therefore span many context compactions and process far
more than any single context window could hold — provided each issue leaves a clean
trail on the tracker and consumes little main-thread context.

Stop conditions are: the session's `runLength` limit is reached, no workable issues
remain, the user says stop, everything left is `status:blocked` /
`status:needs-feedback` / `status:awaiting-review`, or the token budget (if one is set)
is spent. Let in-flight workers finish and gate their results before stopping, and
always report what was skipped — never silently truncate the queue.

## Context discipline — what lets you pass any cap

Subagents only buy a longer session if the **main thread stays thin per issue.** If
the main thread reads full diffs, full CI logs, or full file contents inline, context
fills no matter how much you parallelize. So:

- **Never read a large artifact inline on the main thread.** Delegate it to a
  `delegate_task` child (one for a code map, one for a diff review, one per CI log) and
  take back only a **short structured summary** — findings, root cause, the decision, and
  pointers (`issue#`, `PR#`, file:line). The compressed return is the point. In an
  unattended run with no child left, write the artifact to a file and read only the part you
  need (SKILL.md, *Unattended run* point 3).
- **Hold pointers, not payloads.** The main thread's per-issue footprint should be a
  handful of lines: issue number, branch/worktree path, PR number, current phase, open
  decisions. Everything reconstructable from the tracker stays *on* the tracker.
- **Leave a complete tracker trail every phase** (label + comment). This is also your
  crash-recovery: if context is compacted mid-flight, Phase 0 reads the trail back.
- **Drop finished issues from working memory.** Once merged and the worktree is torn
  down, the issue is fully recorded on the tracker — carry nothing forward but the running
  session summary (counts + blocked/needs-feedback list).
