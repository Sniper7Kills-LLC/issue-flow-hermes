# Batching — integration branches, CI-free sub-PRs, one CI run per batch

Why: per-issue PRs into dev meant every merge forced a rebase + full CI run on every
other open PR, and dependency chains became stacks of PRs each burning CI. The batch
model spends **one CI run per batch**, and the worker of a member resolves a conflict
**once**, against a stable integration branch.

## Shapes

| Work | Batch | Integration branch | Tracking |
|---|---|---|---|
| Epic with sub-issues | the epic's ready sub-issues | `epic/<epicnum>-<slug>` | the epic issue itself (checklist in body) |
| Loose ready issues | PM-grouped, ≤ `batchSize` (default 4) | `batch/<tracknum>-<slug>` | a `type:batch` tracking issue (member checklist) |
| `type:hotfix` / urgent `priority:high` singleton | none — standalone | `issue/<n>-<slug>` off dev | the issue itself |

Grouping heuristics for loose batches: same area/subsystem first, shared files second,
then dependency chains (a chain **always** lands in one batch, sequenced). Don't pad a
batch just to hit `batchSize`; a singleton batch is fine. Don't mix an experiment-risk
issue (likely to be reverted) into a batch of safe work.

## Branch lifecycle

Create the integration branch off dev **on the remote** (no local checkout needed):

```bash
git fetch <remote>
git push <remote> <remote>/<dev>:refs/heads/epic/<n>-<slug>
```

Member branches fork the integration branch. Kanban has no base-branch option: a branch
that it creates itself comes from the main checkout's `HEAD`. So `cards.py launch` creates
the member branch from the integration branch first, in the card's own worktree, and only
then creates the card on that branch (SKILL.md Stage B step 5):

```bash
python3 ${HERMES_SKILL_DIR}/scripts/cards.py launch --issue <m> --slug <slug> \
  --base <remote>/epic/<n>-<slug> --brief-file <brief file> --tier <tier>
```

Rework, checkpoint and escalation are new runs of the **same card**, on the same branch in
the same worktree, so nothing is re-pointed between attempts. Repair round 3 is a new card on that
branch, which `cards.py rework` makes. In a session of a card, each
further run is a new card in the same worktree
([headless-card.md](headless-card.md#send-a-worker-back)). A new card for an issue whose
earlier card is gone (SKILL.md Phase 0 step 12) passes `--base <remote>/issue/<m>-<slug>`:
`worktree.py` reuses a local branch of that name when one exists, and otherwise starts the
branch from the published one. Pointing an existing member branch at the integration branch
would discard its commits.

Sequenced members (dependency chains) launch only after their predecessor sub-merges,
so they fork the **updated** integration branch and never conflict with it.

Teardown: `cards.py merge` deletes a member branch after its sub-merge, once
Hermes has removed the card's worktree (the worktree has the branch checked out until then,
so the forge's merge call does not delete it); the integration branch is
deleted at batch merge, but only when no open pull request has it as its base. Hermes removes a card's worktree when the card completes and the
tree is clean and fully pushed, and `cards.py merge` reports a tree that Hermes kept. At
batch merge the PM sweeps `git worktree list --porcelain` for trees under `.worktrees/`
whose cards are done, removes them, then runs `git worktree prune`
([worktrees.md](worktrees.md#teardown-is-still-the-pms-job)).

**"An integration-branch worktree" below always means one of two things**: for the PM's
own sequential work (the empty CI commit) a plain
`git worktree add .worktrees/<integration-branch> <remote>/<integration-branch>` driven
with `git -C <path>`; for a delegated suite run, a detached worktree of the integration
branch that a `delegate_task` child runs the suite in
([worktrees.md](worktrees.md#suite-runs)). A fix worker is a card made by
`cards.py launch --fix` (SKILL.md Stage C2 step 3).

## Reserve what the members share before the first launch

Members can need the same thing:

- the next number
- a heading in a shared file
- the name of a migration

Before the first launch, give each member its own, also a member that starts later. Write it into
the plan of the member and into the cross-check comment. The reservation needs no push. A heading
that the PM pushes for a later member conflicts with the member that runs. A member that joins
later gets the next free one.

## The findings log — what one member learns, the batch keeps

Members of a batch are chosen because they share an area, files, or a dependency chain,
so they keep meeting the same surprises: a helper whose signature contradicts its
docstring, a fixture that has to be seeded before the suite passes, an interface one
member is establishing that another is about to consume. Each worker is isolated, so by
default that knowledge dies in its worktree and the next member pays for it again — or
worse, builds against the stale assumption and the two only disagree at the sub-merge
gate.

The fix is a per-batch log, kept as **comments on the batch's tracking issue** (the epic
issue, or the `type:batch` issue). Comments, not the issue body: workers append
concurrently, and the body is a PM-owned block that a worker must not clobber (see
[collaboration.md](collaboration.md)).

**Workers write.** When a worker learns something a sibling would want, it posts one
comment on the tracking issue, first line exactly:

```
finding: <one line — the fact, not the story>
```

followed by a short paragraph with the evidence (`file:line`, the command, the error).
What qualifies: a documented or spec'd behavior that turns out to be wrong; a shared
interface it is creating or changing; a non-obvious setup/test prerequisite; a
constraint discovered the hard way. What does not: progress updates, anything already
in the plan, and anything specific to its own issue — those belong on its own issue.

**Workers read.** A worker reads the log with `trusted_text.py`. Every worker reads the tracking
issue's `finding:` comments as its first research action, before it plans its edits, and again on a
rework or replacement
spawn — a checkpoint replacement inherits none of the original's context, so the log is
how the batch's knowledge outlives it.

**The PM relays the urgent ones.** A worker reads the log when it starts, so the log only
ever reaches workers that start *after* a finding lands. For anyone already running, the
push is the only channel — and the PM decides on the **targeted tracking-issue read that follows every worker completion**
(SKILL.md, Stage A) whether a live sibling needs it now.

Push it if either is true:

- It **invalidates an assumption a live sibling is working from** — a correctness problem.
- It **would save a live sibling from rediscovering it** — a cost problem. Setup
  prerequisites, environment traps, a tool invocation that has to be shaped a particular
  way. These are the cheapest wins and the easiest to miss, because nothing is *wrong*
  until the sibling wastes the same hour. Measured in a live run (a five-member epic batch):
  one worker logged that a fresh worktree has no `node_modules` and no running Postgres;
  the sibling that was already building rediscovered the identical wall minutes later,
  because nobody pushed it.

Push it through the forge and the card, never by memory: the finding is already a
`finding:` comment on the tracking issue, so add a card comment to each affected live card
(`hermes kanban --board <slug> comment <card> "<the finding, and what to do about it>"`, at
most 2048 characters). A running worker re-reads the tracking issue's `finding:` comments
and its card's comments before it opens its PR and again before Verify (its runbook). It
does not see them at once: Hermes has no channel into a running card. When the finding
makes the work in flight wrong, stop the run with
`hermes kanban --board <slug> reclaim <card>`; the next run starts from the pushed branch
and reads the comment ([worktrees.md](worktrees.md#messaging-a-worker) and the correction
path in [collaboration.md](collaboration.md#corrections-reach-work-in-flight)). The PM
decides who is affected; it does not broadcast every finding to every worker.

**Carry forward what constrains someone else.** The log dies with the batch, so a finding
that limits work **outside** it needs a home where that work will look:

- It changes what the shipped product is → the repo (spec, README, a code comment), as part
  of the change.
- It constrains **another epic or a specific open issue** → comment it **on that issue**,
  headed `Carried forward from <this batch> — <the constraint>`, naming what it rules out
  and what the options are. Do not decide for that issue; record the constraint and leave
  the decision to whoever works it.

Recording it only where it was found buries it: nobody planning the other epic reads a
sibling's closed sub-issue. This is worth stating because workers invent it on their own —
a later epic in the dogfooded repo carries a `Carried forward from …` note that a worker
wrote unprompted — and a practice that useful should not depend on being reinvented.

Cost: one extra issue read per worker start, one comment per genuine discovery.

## Keeping sub-issue PRs CI-free

Two mechanisms, layered:

1. **`[skip ci]` in the head commit message.** GitHub Actions natively skips `push` and
   `pull_request` triggered workflows when the head commit message contains `[skip ci]`
   (or `[ci skip]`); Gitea Actions does the same from Gitea 1.20. Both match the token
   **anywhere in the message, body included** — measured on GitHub Actions and on Gitea
   1.25.3, where a commit whose subject was clean and whose body held the token registered
   no run. Workers append it to **every pushed head commit**.

   That covers commits a worker writes. It does **not** cover the merge commit, which the
   forge composes: on Gitea a squash merge's default message is the pull request title
   alone, so the token does not survive the sub-merge and the integration branch runs CI
   once per member. `cards.py merge` (step 3 of the sub-merge checklist below) writes the
   merge message with the token, so neither forge's default is used.
2. **Draft PRs.** Sub-PRs open as drafts — signals "not for dev" to humans and to any
   bot keyed on ready state. (Draft alone does **not** stop either provider — `[skip ci]`
   does the work.)

Phase 0 sanity-checks that the project's CI honors `[skip ci]`. If it can't (other
provider, or triggers that ignore it), propose **one** workflow edit to the user:

```yaml
on:
  push:
    branches-ignore: ['epic/**', 'batch/**', 'issue/**']
  pull_request:
    branches: [dev, main]        # PRs into integration branches don't match
```

If the user declines any workflow change, keep the sub-PRs and accept the CI runs: the
provider then runs CI for the pushes and the sub-merge of each member. Tell the user this
cost once. You still merge a member only through `cards.py merge`, because a merge without a pull
request has no gate. Everything else in the flow is unchanged.

## Sub-merge gate checklist (PM, per member — Stage C1)

1. Worker verdict `ready-to-merge`; `localChecks` green; all PR threads resolved; PR
   targets the integration branch (never dev).
2. Conflicting with the integration branch (a sibling landed) → a mechanical conflict goes
   back to the worker on the same card, with both issues' context; **semantic** conflicts →
   `status:needs-feedback` on both issues. Look for the conflict **before** the criteria
   checks start (SKILL.md Stage C1 step 1c). Check two members that change the same file one
   after the other: a conflict after the checks costs the checks again.

   Then comes the authority gate (SKILL.md Stage C1 step 3). Under `review-all`, the approval of a
   person comes before the merge. Under `propose-only`, a person merges. There, do the look below
   before you request the review.

   Before the merge, look at each other member that waits for its checks or is in them. When it
   describes or calls what comes in, take the first of these cases that fits:

   - The other member changes the same file and waits for this merge: merge without a wait.
   - This merge is the fix of a red base: merge without a wait. Each waiting member then merges the
     new base. Its checks run at its new head.
   - In each other case, first wait for the verdict of the criteria check of that member. Then
     merge. Without the wait, the integration branch changes during that check.

   After the merge, read whether the text of the other member is still true. When it is not, send
   that member back to its worker with `cards.py rework --conflict`.
3. `cards.py merge --issue <m> --card <id> --pr <pr> --check <card> [--check2 <card>] --title
   "<title>"`. It refuses unless the checks are green on the PR's head commit. It
   squash-merges with the subject `<title> (#<pr>)` and the body `[skip ci]`, completes the
   card, deletes the member branch once Hermes has removed the card's worktree, and sets
   `status:batched` in place of `status:in-review` (at most one `status:` label per issue).
   One clean squashed commit per member lands on the integration branch, and it stays
   CI-free because of the token in the body. Neither default message is safe: GitHub folds
   the member's commits into the body (the token arrives by luck, and a repository setting
   can withdraw it), Gitea folds nothing and starts a run per sub-merge.
3b. Read the integration branch head afterwards — **fetch first, always.** The merge
   happened on the server, so without the fetch `<remote>/<integration-branch>` still
   points at the *previous* head (typically the last member's `[skip ci]` squash), the
   grep returns non-zero, and the check reports the intended state for a merge it never
   saw:

   ```bash
   git fetch <remote> <integration-branch> -q
   git log -1 --format='%s%n%b' <remote>/<integration-branch> \
     | grep -ciE '\[(skip[ -]?ci|ci skip|no ci|skip actions|actions skip)\]' || true
   ```

   `0` means a run just started. In a repository without CI, push no trigger commit (point 2 of
   the batch checklist). The rest of this point is for a repository with CI only.

   **If the batch PR is already open**, the sub-merge
   replaced the head the batch gate was watching. **When the batch is complete with this
   merge**, first run [the quick tests](#the-quick-tests-come-first). Then push a fresh subject-only
   trigger commit. Then re-anchor the watch. While the batch
   has an open member (SKILL.md Stage C1 step 4b), leave the branch CI-free.

   The gate (step 2
   of the batch checklist) then re-triggers once on the final head. A trigger per late member
   burns one full run each, which is the cost the batch model exists to avoid.
4. When `cards.py merge` fails, read its message, repair the cause, and run the same command
   again: it does only the missing steps. Then tick the tracking checklist; launch any
   sequenced successor. Anything sent
   back to the worker instead goes to the same card with `cards.py rework`, and a merge conflict with
   `cards.py rework --conflict` ([issue-worker.md](issue-worker.md#rework-the-same-card-runs-again)).

## Batch gate checklist (PM, per batch — Stage C2)

Batch complete = every member `status:batched` or terminally parked.

- **Ship-partial decision** (PM): parked members that stand alone → ship the rest now,
  move parked members to a future batch, comment the decision on the tracking issue.
  Entangled → hold the batch and surface per the feedback policy.
- **When the members call each other or share code, audit the parts together** before step 1.
  Do it before a stack, too. See [The audit of the parts](#the-audit-of-the-parts).
- **The spec and the decision records come before step 1, too** (SKILL.md Stage C2). Commit them to the
  integration branch with `[skip ci]`.
- **Then run the quick tests** on the merged tree. See
  [The quick tests come first](#the-quick-tests-come-first).
- **More than one finished batch waits: stack them** before step 1 (SKILL.md Stage C2).
  Merge each integration branch into the next one. Run the suite once on the top one.
  In a repository with CI, then start CI for all of them. Without CI, run the suite on each lower
  head, too.

  Each of these merges goes through a pull request with a
  merge commit and the body `[skip ci]`. Merge the batches from the lowest up, and hold each
  batch above a held one. Merge a batch only when `git merge-tree --write-tree` gives
  exactly the tree that was tested. Otherwise test that batch again.

1. Open **one PR integration branch → dev**. Title `Epic #<n>: <title>` /
   `Batch #<n>: <summary>`. Body: member table + one `Closes #<m>` line per member. Under
   "not run", the body names the step of each comment `Not run:` on the tracking issue.
2. In a repository without CI, push no trigger commit. The suite runs on the head that merges
   (SKILL.md Stage C2 step 3).

   In a repository with CI, trigger it. The last commit likely carries `[skip ci]`. So push an
   empty commit without it, from a worktree of the integration branch:
   `git commit --allow-empty -m "ci: run full suite for batch #<n>"`.

   **One `-m`, subject only, no body:** both
   providers match the token anywhere in the message, body included, so a body that
   *explains* the token suppresses the run just as well as one that uses it. Verify
   before pushing — `git log -1 --format='%s%n%b' | grep -ciE 'skip|no ci' || true` must
   print `0` (the alternation covers `[no ci]`, which a bare `skip` match misses; the
   `|| true` absorbs `grep -c`'s exit 1 on a zero count, which is the *passing* case) —
   then poll `ci-watch` to a terminal verdict, anchored to the SHA you just pushed.

   `no-run-registered` means the trigger did not take; it is never a pass. Fetch the SHA. Then grep
   the commit as SKILL.md Stage C2 step 1 says. The result has two cases:

   - **A token in the message.** When the batch is complete, push one clean subject-only trigger.
     Then watch the new SHA. While the batch has an open member (SKILL.md Stage C1 step 4b), push
     nothing. The trigger comes when the batch is complete.
   - **A clean message.** Wait 60–120 seconds. Then poll the run list for that SHA once more. A slow
     self-hosted runner is the usual cause.

     When there is still no run, read the PR. A conflict or a
     changed base can stop the run on GitHub. [forge.md](../../../references/forge.md) has the
     repair. A runner or workflow problem is the last case, and a new push does not repair it.

   A later push replaces the head that the trigger started. The sub-merge of a late member also
   brings the token in again (sub-merge step 3), so no run starts. While the batch has an open
   member (SKILL.md Stage C1 step 4b), push no new trigger. **In a repository with CI, a
   complete batch needs a trigger: push one. After each later push, run the quick tests again.
   When they are green, push a new trigger.**
3. **Batch review**, for each batch with the work of more than one member. One subagent
   reviews the whole batch diff for cross-member integration problems:

   - interface drift between members
   - duplicate migrations
   - conflicting config

   Count only the members of this batch. The batch diff is the integration→dev diff. When the batch
   directly below in the stack is not merged, the diff starts at the head of that batch:
   `git diff <remote>/<lower-branch>...<remote>/<integration-branch>`.

   When the batch has a single member, or when one member wrote this entire diff, leave the review
   out. Then say so on the batch PR.

   Cheap — no CI involved. In an unattended run it has the first claim on the small budget for
   children (SKILL.md, *Unattended run* point 3).
4. CI failure → fix worker, a card launched with `cards.py launch --fix` on the tracking
   issue with `--base <remote>/<integration-branch>` (SKILL.md Stage C2 step 3). It opens a
   PR from `fix/<tracking issue>-<slug>` into the integration branch, which the PM gates
   and squash-merges. Interim commits may `[skip ci]`. In a repository with CI, the re-trigger
   after the merge (point 2) re-runs it.

   A failure that dev has without the batch, too, goes to the same fix worker. Say so on the batch PR.
   When no change of code can repair the failure, set `status:blocked` on the tracking issue. A comment
   names the cause.

   With no CI, the fix PR's
   independent check is a suite run at its head; no checker card.
5. Conflict vs dev (another batch landed first) → resolve once here; semantic → park.
   A mechanical conflict goes to a fix worker, never to the PM's hands: `cards.py launch
   --fix --slug conflict-<dev>` on the tracking issue, which merges `<remote>/<dev>` into
   `fix/<tracking issue>-conflict-<dev>` (brief template: SKILL.md Stage C2 step 4). The PM
   merges that fix PR with a merge commit (`--merge`, body `[skip ci]`), never a squash: a
   squash drops the dev parent and the batch PR stays conflicting. A later fix for another
   conflict gets its own slug (SKILL.md Stage C2 step 4).
6. **A changed trigger or branch list of a deploy workflow:** read what the merge itself
   starts, before the merge. A deploy needs the approval that a deploy needs.

   The authority gate and the look for the hold on dev also come before point 7 (SKILL.md Stage C2
   steps 4b and 5).
7. **Before the merge, change the base of each open pull request** that has the integration
   branch as its base. Delete the branch only when no open pull request has it as its base.
   A member that moves to another batch has the same order. On Gitea, the operator changes the
   base before the merge, and the batch is held until it is done. The commands and the repair
   are in SKILL.md Stage C2 step 5.
   The merge names the tested head: `--match-head-commit <sha>` on GitHub. On Gitea, read the
   head directly before the merge, and stop when it differs.
   Then merge `--merge` (preserves per-member squashed commits; `--squash` only if the
   project's history style demands one commit), always with an explicit subject and an
   **empty** body, then `git fetch <remote> dev -q` and check `<remote>/dev`'s head for the
   token whatever the style (the fetch is not optional — the merge was server-side, so an
   unfetched tracking ref answers for the commit *before* it). A repository can compose
   merge-commit messages from the PR description too. When the repository has no CI and no deploy
   that a push starts, push nothing. In each other case, repair it. A suppressed head means no post-merge
   run and no deploy: remedy with one clean subject-only empty commit on dev, **checked out
   by name and pushed** (not a rewrite of the merge commit), or start the deploy at the
   provider if dev is protected ([deploy.md](deploy.md)) — and re-anchor Stage D's
   correlation to the pushed commit, which is now the head the deploy builds. Delete the
   branch (`git push <remote> --delete <integration-branch>` when the merge did not, and no
   open pull request has it as its base).
8. Close members: automatic via `Closes #` **only when dev is the default branch**;
   otherwise close each manually with a comment linking the batch PR. Clear the `status:batched`
   label of each auto-closed member with `forge.py status-clear <m>`. The batch PR has `Closes`
   lines for members only.

   Then do [the step for the tracking issue](#when-a-tracking-issue-closes).
9. Compare the `rework:` lines ([below](#a-type-of-defect-that-comes-back)). Then the digest (terminal +
   status issue + status message of the channel), then Stage D.

## When a tracking issue closes

The tracking issue is a `type:batch` issue or an epic. This section says when it closes, and which
one stays open.

- When Stage D watches the deploy of this merge, leave the tracking issue open, with its label.
  Stage D sets its own label there. Use the table after the verdict `verified`. When the
  fix of a failed deploy has that verdict, use the table then, too.
- When Stage D does not run for this merge, use the table at once.

`forge.py close` removes each `status:` label. A tracking issue that closes before Stage D would lose
the label of the deploy.

| Tracking issue | What to do |
|---|---|
| A `type:batch` issue | Close it |
| An epic whose last child is closed. No criterion waits for a real machine | Close it |
| An epic whose last child is closed. A criterion waits for a real machine | Set `status:blocked`. List the open steps in a comment. When each step has its result on the issue, close the epic |
| An epic with an open child | Set `status:blocked`. Name the open children in a comment |

Close with `forge.py close <n> --body-file <file>`. With no operator, park the open steps as an
operator step (SKILL.md, *Unattended run* point 4).

**An issue with no batch closes at its own merge** (SKILL.md Stage C1, "Standalone/hotfix"). Stage D
puts its labels on that closed issue. When it was the last open child of an epic, use the table for
the epic at once.

## A type of defect that comes back

The same type of defect can come back in one batch after another. A check that a machine runs stops it.
The PM proposes that check, and the operator decides.

### Write the line at each return

Post the line on the tracking issue of the batch when a member goes back for a defect. An example is
`rework: #12, a missing input file gives a traceback`.

- The reasons are a failed criterion, a criterion without evidence, a missed practice and a review
  comment that names a defect.
- It does not matter which command sends the member back. A session of a card posts the line, too.
- Post no line for a merge conflict, a checkpoint, an answer to a question, a tier step, an escalation or a
  new check of the same commit.
- A standalone issue and an issue under `per-issue` have no batch, so they get no line.
- Write it in words that also fit another issue. Name the type, and no file and no function.
- Each type of defect gets a comment of its own. Write the line to a file, and run
  `forge.py comment <tracking issue> --body-file <file> --once`.

### Compare the lines after the merge

This is Stage C2 step 8b of SKILL.md.

1. Read the lines of this batch:
   `python3 ${HERMES_SKILL_DIR}/scripts/forge.py comments <tracking issue> --prefix "rework: " --prefix "check proposal: "`.
   When it has no line `rework:`, stop here.
2. Find the 10 batches that closed before it. A batch has a tracking issue with `type:batch` or
   `type:epic`. Each command reads all closed batches first, and then it takes the 10 that closed last. A
   batch that closed long ago can have the newest comment, so the time of the last update says nothing.
   On GitHub, one search gives at most 1000 results:

   ```bash
   gh issue list --state closed --search 'label:"type:batch","type:epic" sort:created-desc' --limit 1000 --json number,closedAt \
     --jq 'map(select(.number != <tracking issue>)) | sort_by(.closedAt) | reverse | .[:10] | .[].number'
   ```

   On Gitea, two labels in one call mean both labels, and one call gives one page. So the command reads each
   page of each label. `<file>` is a new file in your own directory. The number is the last word of each line:

   ```bash
   for label in type:batch type:epic; do
     page=1
     while :; do
       out=$(tea api "/repos/{owner}/{repo}/issues?state=closed&type=issues&labels=$label&limit=50&page=$page" \
         | jq -er 'if type == "array" then (length, (.[] | select(.number != <tracking issue>) | "\(.closed_at) \(.number)")) else error("not an issue list") end') \
         || exit 1
       [ "$(printf '%s\n' "$out" | head -n 1)" -eq 0 ] && break
       printf '%s\n' "$out" | tail -n +2
       page=$((page + 1))
     done
   done > <file>
   sort -ru <file> | head -n 10
   ```

   Exit 1 means that a call failed. It never means that there is no batch.
3. Read the lines of each of them with the command of point 1. When a read fails, run it once more. Then
   go on without that batch, and name it in the digest.
4. Compare the types. Two lines have the same type when one check would find both defects.
5. When no type of this batch is in another batch, stop here. Otherwise, take the type with the most lines.
   When a comment `check proposal: ` names a check for it already, make no second proposal.

### Propose one check

Propose one check only: a lint rule, a hook or a test. When none of them can find the defect, propose one
line for `.claude/rules/quality.md`. When the project does not have that file, the proposal and the issue
say that the new file must also hold the default rules of the `project-planner` skill
(`references/scaffold.md`), because a project file replaces the default list of the reviewers.

- Write the proposal as a comment on the tracking issue of this batch. The first line of the comment is
  `check proposal: <check>`.
- Quote the two `rework:` lines, and ask the operator for approval.
- **Never add the check without approval,** and never decide it yourself. It is no point of kind A.
- This question gets no `status:` label, because its work is merged. The digest carries it until the
  operator answers.
- With no operator, also park a card `WILL: add the check <check>` (SKILL.md, *Unattended run* point 4). A
  session of a card names the question in its result instead.

**After a yes,** create an issue for a later batch. The operator asked for it, so the filing gate does not
bind it, and it does not count as `filed`. Write its criteria by [criteria.md](criteria.md).

**After a no,** write the answer on the tracking issue, and add nothing.

## The quick tests come first

Some tests take seconds, and the full suite takes minutes. The quick ones find many faults of a merge.
An example is a heading that is gone because its member is parked.

- Take the tests that need seconds. A scan of the whole package is one of them when it is quick.
- Make a detached worktree at the integration head ([worktrees.md](worktrees.md#suite-runs)).
- When dev has commits that the head does not have, merge dev into that worktree. Push nothing from it.
  A conflict there is the conflict of SKILL.md Stage C2 step 4: do that step first.
- Run the quick tests there yourself. They need no child, because their output is short.
- When one is red, start no suite. Push no trigger either. A fix worker repairs it (SKILL.md Stage C2 step 3).
- The quick tests run before the batch PR is open. A comment that such a step puts on the batch PR then
  goes on the tracking issue.
- Run them again on each new head, before its suite or its trigger. After a fix before the first
  trigger, go on with SKILL.md Stage C2 step 1.

When the project has no test that takes seconds, start with the suite.

## The audit of the parts

A member check sees one member. The audit looks for the faults between the parts, after all checks
of the members are green. When the batch is complete, it runs once, before the batch PR is open.

When the batch has one member, leave the audit out. When the members share no code and do not call
each other, leave it out, too. Then the batch PR has one line that names the reason.

1. Fetch the remote with `git fetch <remote>`. Then make a checkout at the head of the integration
   branch:
   `git worktree add --detach .worktrees/audit <remote>/<integration-branch>`.
2. Write the brief of the `issue-flow-auditor` runbook to a file:
   - `repo`: the path of that checkout.
   - `recentWork`: the members of the batch, with their criteria.
   - `conventions`: `Report only faults between two parts. Read each path for a system in real use.`
     Then add what each of these four means in this project:
     - old data
     - changes by hand
     - a second run
     - a killed run

   An audit that reads the code only for a new, empty system does not find the worst faults.
3. Launch the card:
   `python3 ${HERMES_SKILL_DIR}/scripts/cards.py review-card --role auditor --run <YYYY-MM-DD>-<slug> --brief-file <file> --tier standard`
   Then wait for it with `cards.py wait --card <id>`.
4. Read the verdict with `cards.py verify-verdict --card <id>`. Then remove the checkout with
   `git worktree remove .worktrees/audit`.
5. Sort each finding. One that cannot wait goes to a fix worker (SKILL.md Stage C2 step 3)
   before the batch PR is open. The CI run of the batch, or the suite run without CI, then tests
   the fix. It needs no second audit. One that can wait goes through the filing gate.
6. When the batch PR is open, write on it what the audit found and what became of each finding.

The audit does not replace the batch review. The review reads the diff of the batch, with its text
and its quality. The audit reads the code as it runs together.

## Cost/latency notes

- CI runs per batch: **1** (plus re-runs on genuine failures) vs N per-issue runs + up
  to N·(N−1)/2 rebase-triggered re-runs in the old model.
- Conflict work: members conflict against a **frozen-ish** integration branch at
  sub-merge (one small rework on the same card) instead of racing a moving dev.
- Latency tradeoff: a member's code reaches dev only when its batch lands. Anything
  urgent goes standalone — that's the hotfix/priority:high exception, not a batch.
- WIP: a finished batch waiting on human review is inventory, not throughput. When
  `reviewWipLimit` batches (default 2) sit `status:awaiting-review`, Stage B stops
  forming new batches and tells the operator reviews are the constraint
  ([session-config.md](session-config.md)) — more parallel batches in front of a
  saturated reviewer only age against a moving dev.
