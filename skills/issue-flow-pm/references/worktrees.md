# Worktree isolation (how cards get their worktrees)

issue-flow runs several workers at once against one checkout. Isolation between them is
not advisory — it is the thing that makes concurrency safe. This file records how the
Hermes port gives each worker card its own worktree, and the failure modes that the rules
below prevent.

## The rule

- The PM launches every worker with `cards.py launch` and passes **no worktree path** in the
  brief. `cards.py` makes the worktree and gives its path to Kanban.
- One card per issue, for the whole life of the issue. Rework, checkpoint and escalation
  are new runs of the **same card**, in the same worktree and on the same branch — see
  [Rework](#rework-and-re-spawn) below. There are two exceptions. Repair round 3 is a new card
  on the same branch. In a session of a card, each
  further run is a new card in the same worktree
  ([headless-card.md](headless-card.md#send-a-worker-back)).
- Nobody in the run runs `git worktree add`, `remove` or `prune` on a card's worktree but
  the PM and the scripts — not a worker, not a worker's child. Plain `git worktree add` for
  the PM's own integration-branch work stays fine.
- A worker's children are `delegate_task` children; they run in the worker's worktree.
- The PM completes the card with the sub-merge (`cards.py merge`); Hermes then removes
  the worktree when it is clean and fully pushed — see
  [Teardown](#teardown-is-still-the-pms-job).

All Hermes behaviour recorded here was checked with the source of Hermes Agent v1.1.2 on
2027-01-01, or measured in the port's spike on 2026-12-01. Not checked in v1.1.2: that no
setting pins a session to a worktree, that two cards on one path have no lock, and what
guards a shell command. Re-verify against the running version if something reads as stale.

## Why: one worktree per card

A Kanban card with a `worktree:` workspace runs in one git worktree on one named branch.
The dispatcher prepares the workspace after it claims the card and before it starts the
worker, and every later run of the card reuses it. Each card's worker process starts with
its working directory in that tree, so concurrent workers never share a checkout, and the
PM's own checkout never moves.

`cards.py launch` uses this as follows:

| | made by | path | branch |
|---|---|---|---|
| worker card | `worktree.py create` (from `cards.py launch`) | `.worktrees/worker_<n>` | `issue/<n>-<slug>`, from the base you name |
| checker card | `worktree.py create --detach` (from `cards.py check`) | `.worktrees/check_<n>` | none: detached at the PR head SHA |

The checker card uses a `dir:` workspace, because the worker's tree already has the issue
branch checked out and git allows one checkout of a branch.

## The failure modes this prevents

The upstream plugin records a run in which Claude Code workers moved the whole session into
one worker's tree. Hermes has no session-wide worktree pin, so that failure does not exist
here. The hazards that do exist are these:

- **A branch from the wrong base.** Kanban has no base-branch option. When the branch of a
  card does not exist yet, Kanban creates it from the main checkout's `HEAD` — whatever
  branch the operator happens to have checked out. That is why `cards.py launch` creates the
  branch first, from the base you name.
- **A card silently in a tree of its own.** When the worktree path given to a card has a
  different branch checked out than the card's branch, Kanban makes its own tree under
  `.worktrees/<card id>` instead, from `HEAD`. `cards.py launch` refuses a
  `.worktrees/worker_<n>` that is on another branch.
- **A detached tree as a `worktree:` workspace.** Kanban does not reuse it; it makes a new
  tree from `HEAD`. Measured in the spike. That is why the checker card uses `dir:`.
- **Two cards on one branch.** Git refuses a second checkout of a branch, and Kanban has no
  lock between cards that share a path. One card per issue avoids both.
  In a session of a card, a new card starts only when the old one is `review` or `blocked`
  ([headless-card.md](headless-card.md#send-a-worker-back)).

## What `cards.py launch` does instead

Checked with Hermes v1.1.2 and the port's spike:

- `worktree.py create` fetches `<remote>`, resolves the base, and runs
  `git worktree add -b issue/<n>-<slug> .worktrees/worker_<n> <base sha>`. When the local
  branch already exists, it checks that branch out instead. With the matching remote worker branch as
  the base, it advances a clean branch only by fast-forward. It also checks a retained tree.
  For a card that came with a move, use Phase 0 step 12 before archive, not the normal relaunch below.
- It copies each file that `.worktreeinclude` names and git ignores from the main checkout
  into the new tree, so a tracked file is never overwritten.
- When no ignore rule covers `.worktrees/`, it adds the line to the local git exclude file,
  so the trees do not show in `git status` without a tracked change.
- Then the card is created with `--workspace worktree:<that path> --branch issue/<n>-<slug>`.
  Kanban reuses the tree because its branch matches the card's branch.
- The worktree and its commits **survive every run**. A new run of the same card (rework,
  checkpoint, escalation, an answer after `blocked`) starts in the same tree, on the same
  branch, with the earlier attempts and the comment thread in its context. Measured in
  the spike: run 2 after `reopen-review` committed to the same branch and PR.
- A card in `review` or `blocked` keeps its workspace. Hermes cleans a workspace up only on
  completion or archive.
- `hermes kanban set-model` on a card that already ran applies to its next run (measured).
  `cards.py escalate`, `cards.py step-up`, `cards.py quota-switch` and repair round 2 of
  `cards.py rework` use this; they are the only commands that change a card's model.
- **The scratch directory is not isolated.** Workers share the temporary root of their
  profile, so each card makes its own directory under it, `card-<board>-<card id>` (the worker
  runbook, Worktree boundary). `cards.py check-verdict`, `verify-verdict`, `finish` and `merge`
  remove the directory of their card, and `cards.py sweep` removes the ones that are left. A
  `warnings` text in their output names a directory that stayed. The agent deletes nothing.
- **Nothing guards a shell command.** A worker's `terminal` call can write anywhere the OS
  user can write, and so can its children. The worker's runbook keeps it in its tree by
  rule, with relative paths and a `cd <own root> || exit 1` before any command that
  resets, restores or deletes files.

## Messaging a worker

A comment on a running card reaches the worker in the same run, often within seconds, at the
latest after the tool call that runs. It is an order: say what to do with it. Nothing tells you
that it arrived. So put each correction on the issue first, then comment on the card, and look
for it in the verdict. Use `reclaim` only for a run that must stop at once.

A note for the record does not go on a running card. The run takes each new comment as an order,
with the text `New note on your kanban task from the operator`. Your note goes on the issue. A
comment from the profile of the run itself does not reach it, and no `delegate_task` child gets
one (docs/phase2-contract.md, section 12.194).

Write no opinion on the result on the card of a running checker. You may correct a fact of the
brief, such as a command. The verdict then names the correction. For another commit, start a
new check.

A card's worker also reads its card context — the body (the brief), the earlier attempts, and the
comment thread — when its run starts, and its runbook makes it read the card's comments and the
tracking issue's `finding:` comments again before it opens its PR and before Verify. For a
correction:

1. **Put it on the forge first.** The tracker is the source of truth, and the next run of the
   card reads the issue too.
2. For an answer to a parked question, use [the steps for an answer](collaboration.md#an-answer-to-a-parked-question) instead of the following steps.
   **Then add a card comment**, at most 2048 characters (a large card context cuts a longer one):
   `hermes kanban --board <slug> comment <card> "<text>"`. For a card in `review`, use
   `cards.py checkpoint` with the text, or the link to it, as `--remaining`: it comments and
   queues the card again, and it is no repair round. **For a criterion that failed, use
   `cards.py rework`,** for a card in `review` and for a `blocked` card. SKILL.md C1 step 1c
   says what comes after the last round. For each other text to a `blocked` card, use
   `cards.py answer --issue <n> --card <id> --text-file <file>`: it comments and queues the
   card again with `unblock`.
3. **Stop a run only when it must stop at once.** `hermes kanban --board <slug> reclaim <card>`
   ends the running worker and puts the card back in `ready`; the next run starts from the
   pushed branch and reads the comment. Work that the stopped run had not committed stays in
   the tree; work that it had not pushed is not on the PR yet. A card with a full PR URL in a
   comment can then stay in `ready`. `cards.py wait` ends with `held` for it. Run
   `cards.py requeue --card <card>` to free it.

**A card comment with a full PR URL can stop the card.** Hermes does not start a `ready`
card that has `https://github.com/<owner>/<repo>/pull/<n>` in a comment of the last 24 hours
(the guard `active_pr`). Only a later handoff lifts it: `reopen-review`, or an assignment to
another profile. `unblock` does not. Write a PR as `#<n>` in every card comment.

These commands are safe: `cards.py rework`, `checkpoint`, `escalate`, `step-up`, `answer` and
`requeue`. Each one hands the card over when it must. `cards.py answer` refuses a text with a
full PR URL. After a plain `hermes kanban comment` with such a URL, do not use a plain
`unblock`: the card stays in `ready`. `cards.py requeue` frees such a card. See
docs/phase2-contract.md sections 12.27 and 12.41.

Use this for the mid-flight push in [collaboration.md](collaboration.md) and the batch
findings log in [batching.md](batching.md).

## The one thing you must do yourself

Name the right base. `cards.py launch --base` is the only place where the base can be
chosen, because Kanban has no base-branch option:

- a batch member: `<remote>/<integration-branch>`;
- a standalone or hotfix issue: `<remote>/<dev>`;
- a new card for an issue whose earlier card is gone: `<remote>/issue/<n>-<slug>`, the
  published branch, so that its commits and its PR carry over.

`worktree.py` reuses a local branch of the same name when one exists, so a wrong `--base`
does not reset a branch that already has commits. It does create a new branch from a wrong
base, though, and the worker then builds on it.

## Rework and re-spawn

A gate that sends an issue back to the worker does not start a new worker. It queues the
same card again:

| | command | worktree | branch | context of the next run |
|---|---|---|---|---|
| repair rounds 1 and 2 | `cards.py rework` ([issue-worker.md](issue-worker.md#rework-the-same-card-runs-again)) | the same | the same | empty, on the model of the round, plus earlier attempts and the findings comment |
| repair round 3 | `cards.py rework`, which makes a new card | made again on the branch | the same | empty, on the other provider, with the findings in the brief |
| merge conflict | `cards.py rework --conflict` | the same | the same | empty, plus earlier attempts and the findings comment |
| checkpoint | `cards.py checkpoint` | the same | the same | empty, plus earlier attempts and the `checkpoint <k>:` comment |
| escalation | `cards.py escalate` | the same | the same | empty, on the `strong` model, plus the `escalation:` comment |
| tier step | `cards.py step-up` | the same | the same | empty, on the `standard` model, plus the `tier step:` comment |
| answer after `blocked` [except for a failed criterion](collaboration.md#an-answer-to-a-parked-question) | `cards.py answer` with the label the worker had. A fix worker gets it without `--status`, and you set no label for it | the same | the same | empty, plus the answer |

Every run is a fresh process with an empty context. That is what a `checkpoint` asks for,
and the comment thread carries what a rework needs.

**For a failed criterion on a card in `triage`, post the comment of the repair round yourself, and then use
`cards.py answer` with the findings.** `cards.py rework` cannot take this card. SKILL.md Stage C1 step 1c, "Repair
rounds", has the steps.

A card that is `done` or `archived` cannot run again. When an issue has no open card (a
card archived by hand, or an earlier session's card that ended), archive a `done` card
first (`hermes kanban --board <slug> archive <card>`): `cards.py launch` refuses while the
issue's earlier card is `done`, and after the archive the same command makes a new card.
It also refuses an issue with an open card and names that card. When the issue has no comment
`worker launched: <card id>` for that card, do the step of SKILL.md Stage B for it, and launch no
new card. Otherwise, send the open card the answer or the findings (the table above).
Only when the issue has no open card, launch a new card with
`--base <remote>/issue/<number>-<slug>` so that it continues the published branch. For a
fix worker, run `cards.py launch --fix` with the same `--slug` and with `--base <remote>/fix/<n>-<slug>`. A
leftover worktree under `.worktrees/worker_<n>` on that branch is reused by
`cards.py launch`.

## Teardown is still the PM's job

Hermes removes a card's worktree when the card completes (or is archived) **and** the tree
is clean **and** every commit in it is on a remote-tracking ref. A dirty or unpushed tree is
kept. So is a tree with submodule work, an embedded repository or ignored files that Hermes
cannot read. Hermes keeps the branch: it deletes only the default `wt/<card id>` branches it names
itself, and `cards.py launch` always names the branch.

So one command merges a member and tears it down:

```bash
python3 ${HERMES_SKILL_DIR}/scripts/cards.py merge --issue <n> --card <id> --pr <pr> --check <card> --check2 <card> --title "<title>"
```

Under `propose-only`, a person merges first. Then the same command does the rest.

After the merge, `merge` does the steps of `finish`: it completes the card. When the tree is
then gone, it deletes the local `issue/<n>-<slug>` branch and the remote one. A standalone
issue uses `cards.py finish` after its own merge (`--keep-remote-branch` keeps the remote).
When Hermes kept the tree, both commands delete no branch and report
`"worktreeRemoved": false`. Then look at the tree, and after the merge holds its work:

```bash
git -C .worktrees/worker_<n> status --short                       # what Hermes kept, and why
python3 ${HERMES_SKILL_DIR}/scripts/worktree.py remove --project . --task worker_<n> --merged
python3 ${HERMES_SKILL_DIR}/scripts/cards.py finish --issue <n> --card <id>   # deletes the branches now
```

`worktree.py remove` refuses a tree with uncommitted changes, and without `--merged` it
also refuses a tree with commits that no remote holds. Pass `--merged` only after you have
verified the sub-merge: a squash merge leaves the branch's own commits on no remote ref.

A checker card's `dir:` workspace is never removed by Kanban. `cards.py check-verdict`
removes `.worktrees/check_<n>`, and `cards.py check` removes a leftover one before it makes
a new one. Both use `git worktree remove -f -f`, which also removes a locked tree.

At the batch gate and at Stop, sweep for leftovers:

```bash
git worktree list --porcelain        # every tree under .worktrees/, with its branch
git worktree prune                   # drop trees whose directory is gone
```

A tree whose card is still open belongs to that card: leave it. A tree whose card is `done`
or `archived` is one that Hermes kept: handle it as above. Prune first: a tree whose
directory is gone still holds its branch until `prune` drops it.

### Parked standalone worktrees

A parked card keeps its tree. A card that returned `needs-feedback` or `blocked` is in
`blocked`, and a card parked by the checkpoint chain cap stays in `review`; Hermes cleans
up neither. Do not remove the tree of a parked card: the card's next run needs it, and only
that run can commit and push what the tree holds.

When the answer changes a failed criterion, start no worker. Run the check again on the same commit.
For a failed criterion that the answer keeps, use `cards.py rework`
([collaboration.md](collaboration.md#an-answer-to-a-parked-question)). Only the operator can allow another round after the last one.
For each other answer or a blocker that is gone, follow the same reference. From `blocked`, use
`cards.py answer` with the label the worker had. From `review`, use `cards.py checkpoint`, then set `status:in-review`.
For a fix worker, run `cards.py answer` without `--status`. Set no label for it, also after `cards.py checkpoint`.

A parked card that nobody will answer this session holds one tree on disk. List the parked
issues in the digest. When the operator drops such an issue, archive its card
(`hermes kanban --board <slug> archive <card>`); Hermes then removes the tree when it is
clean and fully pushed, and `worktree.py remove` handles a tree that it kept.

## What the PM may still do itself

The PM's own checkout never moves, and `git -C <path>` from the PM works on any tree. So for
its own sequential integration-branch work (the empty commit that re-triggers CI) the PM
may `git worktree add .worktrees/<integration-branch>
<remote>/<integration-branch>` and drive it with `git -C`. Never give such a tree to a
card. A fix worker on the integration branch is a card of its own, made by
`cards.py launch --fix` in its own worktree on `fix/<tracking issue>-<slug>` (SKILL.md
Stage C2 step 3).

### Suite runs

At a batch gate, first run the quick tests ([batching.md](batching.md#the-quick-tests-come-first)).

When the gate is a local suite run (no CI in the repo, or CI that did not run), make a
detached worktree of the integration branch and let one `delegate_task` child run the suite
in it:

```bash
python3 ${HERMES_SKILL_DIR}/scripts/worktree.py create --project . --task suite_<n> --detach <remote>/<integration-branch>
# the child: cd <that path> || exit 1, install, start the services the suite needs, run it,
# and return a short pass/fail summary with the counts of tests that ran and that skipped
python3 ${HERMES_SKILL_DIR}/scripts/worktree.py remove --project . --task suite_<n>
```

Tell the child the full path of the tree, that it may write only inside it and in a scratch
directory of its own, and that it must change no tracked file and push nothing. In an
unattended run with no child left, run the suite yourself (SKILL.md, *Unattended run* point 3).

**A project can run its tests through a list of its own.** An example is a script that names the
test classes. In such a project, compare the number of tests that ran with the number of the test
runner. Do it before the first gate, and after each change of the list. A list can leave out a
class that inherits its tests, and the run is still green. When the numbers differ, repair the
list or name each test that it leaves out on purpose.

For a fix PR, give `--detach` the fix PR's head SHA. With no CI, when dev has commits that
the integration head lacks (SKILL.md Stage C2 step 3), test the merge result: after the
create, run `git -C <that path> merge --no-edit <remote>/<dev>`, then the child. The scratch
merge commit is on no remote, so remove that tree with `git worktree remove -f -f <path>`.

## Related settings

- `.worktreeinclude` at the repo root is read by `worktree.py`, which copies the matching
  gitignored files (`.env`, local secrets) into each worktree it creates. Keep it accurate
  instead of copying those files by hand.
- `.worktrees/` must be ignored by git. `worktree.py` adds it to the local exclude file when
  no rule covers it; a committed `.gitignore` line is better for every operator.
- `kanban.review_dispatch: false` (host-wide). Without it, Hermes starts its own reviewer on
  every card in `review`, and `review` no longer means "waiting for the PM gate". The operator
  sets it, with `hermes -p default config set kanban.review_dispatch false`. The PM stops and
  tells the operator (SKILL.md Phase 0 step 1) and never writes the setting.
- `kanban.auto_decompose: false` on the profile whose gateway runs the dispatcher. Without it,
  Hermes takes a card out of `triage` by itself, writes a new text for it and can split it into
  other cards. The operator sets it, with `hermes -p default config set kanban.auto_decompose false`.
  The PM parks the card of Phase 0 step 1 (SKILL.md) and never writes the setting.
- `kanban.max_in_progress` (host-wide) caps running cards across every board on the host.
  It is a backstop; the PM enforces `concurrency` per repository itself.
- The Claude Code settings `worktree.baseRef`, `worktree.symlinkDirectories`,
  `worktree.sparsePaths` and `worktree.bgIsolation` have no Hermes equivalent.
