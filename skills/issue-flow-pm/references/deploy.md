# Deployment monitoring (Stage D)

A merge to the deploy branch usually triggers a build/deploy outside CI. The PM treats
**deploy success as part of "done"**: after each merge to the deploy branch it launches
**one background shell watch**, anchored to the merged head SHA, and reacts when the
shell exits — so the PM never blocks. A failed deploy is never ignored. In an unattended run
that exit starts no turn: wait for the shell as SKILL.md, *Unattended run* point 1, says.

## The platform is a project choice, not a plugin feature

This plugin ships **no provider integrations**. AWS Amplify, Vercel, Netlify, a
Kubernetes rollout — each is an architecture choice the *project* made, and the project
supplies the way to query it. The plugin knows exactly two generic paths:

1. **`mode: actions`** — the deploy runs as a workflow in the forge's own Actions
   (GitHub Actions or Gitea Actions). Deploy status *is* a run: Stage D watches it with
   the same commit-anchored background loop as CI
   ([../../../references/forge.md](../../../references/forge.md)), filtered to the
   deploy workflow, anchored to the merged head SHA. `no-run-registered` there maps to
   `no-deployment-observed` below.
2. **`mode: command`** — the project ships a **status command** that answers "what is
   the newest deployment of this branch". `project-planner`'s Epic 0 wires it
   (`scripts/deploy-status.sh`, or a `deploy-check` project skill); an existing project
   supplies it in `.issue-flow.json` or the user gives it once at preflight. The
   provider vocabulary lives inside that script — that is where "Amplify" belongs, if
   the project chose Amplify.

No status command, no deploy workflow, nothing from the user → **skip Stage D** and say
so once. Never guess a provider query.

## Detecting the deploy target (Phase 0, step 6)

In order — the first hit wins:

1. An explicit `deploy` block in `.issue-flow.json`.
2. A workflow in the forge's Actions that deploys on push to the deploy branch
   (`.github/workflows/` or `.gitea/workflows/`) → `mode: actions`, record the workflow
   file name.
3. A status command the repo ships (`scripts/deploy-status.sh`, a `deploy-check` /
   `deploy-status` project skill) → `mode: command`.
4. A status command or health URL the user supplies → `mode: command`.

Also capture the **deployed URL** (and the PR-preview URL pattern when the platform
builds previews) — Stage D cannot browser-verify without it. Ambiguity is a
`clarify` question, never a guess. In an unattended run, park the question (SKILL.md,
*Unattended run* point 4). Record everything in the run configuration's `deploy`
block ([session-config.md](session-config.md)).

## The status command contract (`mode: command`)

One-shot, read-only, exits fast. Prints **one line** describing the newest deployment of
the deploy branch:

```
<state> <jobId> <sha>
```

- `state` is normalized to `pending | running | succeeded | failed | rolled-back`. The
  mapping from the provider's own vocabulary (`SUCCEED`, `READY`, …) is written once,
  inside the project's script.
- `jobId` is the platform's deployment/job id — used in comments and links.
- `sha` is the commit the deployment built. The watch correlates on it.
- A query failure exits non-zero. The watch reports it as `watch-error` — never a pass.

The command must run without an approval prompt on the `if-pm` profile: the watch runs in
a background shell with nobody to answer a prompt.

## The watch — one background shell per merge

Launched by the PM at Stage D, after each merge to the deploy branch, with
`terminal(background=true, notify=true)` — one turn to launch, one to read the verdict, however long
the deploy takes (the same ceiling reasoning as the CI watch in
[../../../references/forge.md](../../../references/forge.md)). In an unattended run, launch it
the same way and wait for it in the same turn (SKILL.md, *Unattended run* point 1). Anchor it
to **the head SHA of the deploy branch after the merge** — normally the merge commit, or the recovery
commit whenever one was pushed on top (SKILL.md Stage C2 step 5). The deployment carries
the SHA it built; correlating against a superseded commit finds nothing and reads as a
missing deploy.

```bash
# ONE terminal call, background=true, notify=true. Watches the deployment of $SHA.
# Only the three <>-placeholders on the assignment lines are substituted; everything
# below them is literal shell, run as written.
SHA=<head of the deploy branch after the merge>
STATUS_CMD=<the deploy block's statusCmd, e.g. ./scripts/deploy-status.sh>
POLL_SECONDS=<pollSeconds from the deploy block, default 30>
MAX_MINUTES=<maxMinutes from the deploy block, default 30>
seen=0; newest=""
for _ in $(seq 1 $((MAX_MINUTES*60/POLL_SECONDS))); do
  line=$($STATUS_CMD) || { echo "watch-error: status command failed"; exit 1; }
  set -- $line; state=$1; job=$2; sha=$3; newest=$sha
  if [ "$sha" = "$SHA" ]; then
    case "$state" in
      succeeded|failed|rolled-back) echo "$state $job $sha"; exit 0 ;;
      pending|running) seen=1 ;;
    esac
  fi
  sleep "$POLL_SECONDS"
done
if [ "$seen" = 1 ]; then echo "timed-out $SHA"
elif [ -n "$newest" ] && [ "$newest" != "$SHA" ]; then echo "superseded $newest $SHA"
else echo "no-deployment-observed $SHA"
fi
```

**The parse contract** — the PM reads exactly one line, and the first
whitespace-separated token is the verdict:

| line shape | meaning |
|---|---|
| `succeeded\|failed\|rolled-back <jobId> <sha>` | terminal state observed for our SHA |
| `timed-out <sha>` | ours was seen `pending`/`running` but never terminal in budget |
| `superseded <newestSha> <sha>` | ours was never observed; the branch's newest deployment is a different commit |
| `no-deployment-observed <sha>` | nothing deployed at all during the watch |
| `watch-error: <text>` (exit 1) | the status query itself failed — never a verdict |

Five properties worth keeping if you rewrite it:

- **The SHA anchor** — a stale or unrelated deployment can never be mistaken for yours.
- **`no-deployment-observed` distinct from `timed-out`** — "nothing ever started" and
  "started but never finished" have opposite remedies (see the reaction table).
- **`superseded` distinct from `no-deployment-observed`** — the status command returns
  the branch's *newest* deployment, so a deploy replaced before the first poll (the
  hotfix-after-failed-batch shape) is invisible to the anchor. Without this verdict it
  reads as "nothing deployed", whose remedy pushes a recovery commit — an empty push
  per iteration against a pipeline that is running normally.
- **`watch-error` distinct from both** — a failed query is never a verdict.
- **Success is proven, not assumed** — only an observed terminal `succeeded` counts.

For `mode: actions`, the loop is the commit-anchored Actions watch in
[../../../references/forge.md](../../../references/forge.md), filtered to the deploy
workflow; its `no-run-registered` is this table's `no-deployment-observed`.

`pollSeconds` (default 30) and `maxMinutes` (default 30) come from the `deploy` block.

## PM reaction (Stage D)

Every non-verified terminal outcome first gets **`status:deploy-failed`** on the tracking
issue (replacing `status:deploying`), then routes by cause. That label is what Phase 0
recovery looks for when it re-adopts a deployment whose hotfix never landed.
SKILL.md *Deploy failed* step 4 says when the PM removes it.
The one exception is an `unreachable` from a refused command or tool call, which keeps the label that the issue has: see [SKILL.md Stage D](../SKILL.md#stage-d--monitor-deployment-post-merge).

| verdict | PM action |
|---|---|
| `succeeded` | **Verify before declaring done** — build-green ≠ working. Run the deploy verifier against the deployed URL ([below](#the-deploy-verifier-agent-browser-check): a card made with `cards.py verify` and read with `cards.py verify-verdict`). On `verified`: remove `status:deploying`, comment confirmation + screenshot. Then do SKILL.md Stage C2 step 6 for the tracking issue. On `broken`/`unreachable`: treat as a deploy failure (rows below). An `unreachable` from a refused command or tool call is no failed deploy: see [SKILL.md Stage D](../SKILL.md#stage-d--monitor-deployment-post-merge). |
| `failed` / `rolled-back` (cause `code-regression`) | `forge.issue.status.set <n> status:deploy-failed` (removes `status:deploying`), then open a `priority:high` `type:hotfix` `status:ready` **hotfix issue** citing the failed deploy, commit, failing step, and log excerpt. Hotfixes **bypass batching**: schedule a standalone worker immediately (`ci: run`, normal PR straight to dev — the merge gate follows the batch-PR column of `prAuthority`, [session-config.md](session-config.md)). After a merge into the deploy branch, also offer a revert ([Revert offer](#revert-offer)). |
| `failed` (cause `config`/`secret`/`quota`/`infra`) | `forge.issue.status.set <n> status:deploy-failed` (removes `status:deploying`), then route for **human input as a comment** — `needs human input: <what>` naming the cause — and surface it to the user per the feedback policy. **No second `status:` label:** `deploy-failed` stays the only one, so no park is added here for Stage A0 step 3b to destroy. The cost is that the issue is not in the Stage A step 4 `status:needs-feedback` gather; the surfacing is what reaches the user. Do not guess at infra/secret changes. Prepare no revert. |
| `timed-out` | A deployment was observed but never reached a terminal state in the budget. Re-query once (run the status command directly). Still not terminal → surface to the user with the job id/link — never assume success. Leave `status:deploying` in place. |
| `superseded` | The branch's newest deployment is a different commit — ours was replaced before it was observed (typically a hotfix landing right behind the batch). Confirm the newer SHA contains ours (`git merge-base --is-ancestor $SHA <newestSha>`), then watch the **newest** SHA instead — its verdict covers both commits. If the newer SHA does *not* contain ours, the branch was force-moved: surface that to the user. Never push a recovery commit on this verdict. |
| `no-deployment-observed` | Nothing deployed at all during the watch. First run the status command **once, directly**: a newer deployment now in flight means this is really `superseded` — follow that row, push nothing. Then re-run the merged-head token check (SKILL.md Stage C2 step 5): a suppressed head starts no deploy — push the clean recovery commit and watch the new SHA, **once**; a second `no-deployment-observed` on the recovery SHA is a wiring problem (webhook, platform config) — surface it, do not push again. Never a pass. |
| `watch-error` | The status command itself failed — usually a permission refusal or an auth problem. Fix the cause (allow-list the exact command, re-authenticate) and relaunch the watch. Never a pass. |

**Classify the cause before routing a failure.** Delegate the log read to one short-lived
`delegate_task` child. In an unattended run with no child left, read the log yourself
(SKILL.md, *Unattended run* point 3). Take back the failing step, a short excerpt, and one of:

- `code-regression` — build/test/runtime error traceable to the change.
- `config` — bad build settings, env/branch config, redirects.
- `secret` — missing/expired credential, auth failure.
- `quota` — limits, throttling, capacity.
- `infra` — platform/region outage, provisioning failure.
- `unknown` — the logs do not say.

The PM takes back the cause, not the log.

A hotfix issue flows worker → PR (CI on, no batch) → merge → **Stage D again**, so a
deploy that fails twice keeps producing fixes until it goes green or is parked for the
user.

## Revert offer

SKILL.md, *Deploy failed* step 3, says when to offer a revert. Without a deploy target there is no
Stage D, and so there is no offer.

- **Never merge the revert on your own authority, with any value of `prAuthority`.** The operator
  chooses it first.
- **Prepare no revert of a hotfix or of a revert.** The deploy was broken before that merge, too. The
  first offer stays as it is.
- When the tracking issue has a comment `revert offer: `, the offer is there already. Make no second
  one.

### Make the pull request

Use a worktree of its own, never the main checkout. `<n>` is the tracking issue. `<sha>` is the commit
that the merge put on the deploy branch. An empty recovery commit on top of it is not that commit.

```bash
git fetch <remote> <deploy-branch>
git worktree add -b revert/<n>-<slug> .worktrees/revert-<n> <remote>/<deploy-branch>
git -C .worktrees/revert-<n> revert -m 1 --no-edit <sha>   # a squash merge has one parent: no -m 1
git -C .worktrees/revert-<n> push <remote> revert/<n>-<slug>
git worktree remove .worktrees/revert-<n>
git branch -D revert/<n>-<slug>   # the remote has it; this frees the local name only
```

Then open it with `forge.pr.create`. The base is `<deploy-branch>`, and the head is
`revert/<n>-<slug>` (`--head` on `gh`, `"head"` in the JSON file on Gitea). Its body has no `Closes #`.

- **The revert has a conflict** → run `git -C .worktrees/revert-<n> revert --abort`, remove the
  worktree, delete the local branch, and open no pull request.
- **Later merges are on the deploy branch** → a clean revert keeps them. Name them in the comment,
  because they can need the work that the revert removes.
- Before a second attempt, remove what the first one left: the worktree, the local branch, the pull
  request and the remote branch (`git push <remote> --delete revert/<n>-<slug>`).

The gate of this pull request is CI on its head. Without CI, it is the suite run of SKILL.md Stage C2
step 3 on that head. It has no criteria, so it gets no checker card. Post the result on it.

### Ask the operator

Post one comment on the tracking issue. Its first line has one of these two forms:

- With a pull request: `revert offer: #<revert pull request> or the hotfix #<hotfix issue>`.
- Without one: `revert offer: none, because <reason>`. This comment asks nothing, and the hotfix goes on.

Below the first line, say what each choice does. When the merge holds a migration, say that the revert
does not undo it. List the question in the digest until it has an answer. With no operator, also park a
card `OPS: choose the revert #<pr> or the hotfix #<n>` (SKILL.md, *Unattended run* point 4). A session of
a card cannot park it, so the choice stands in its result.

### After the choice

**Set neither `status:deploying` nor `status:awaiting-review`,** also at the gate of `batch-review`.
Each one removes `status:deploy-failed`.

- **The revert** → first look at the hotfix. When its merge is in a deploy now, wait for that verdict.
  After `verified`, do the last point of this list in place of these steps. Otherwise, go on with the
  revert:
  - The gate of the batch-PR column of `prAuthority` holds, too (SKILL.md Stage C2 step 4b). One answer
    can be the choice and the approval, when it meets the conditions there. Under `propose-only`, a
    person merges.
  - Merge it with `--squash`, as SKILL.md Stage C2 step 5 says: the hold on dev, the subject, the empty
    body, the tested head and the check of the head after the merge. In a session of a card, give the
    operator the command ([headless-card.md](headless-card.md#a-merge-that-hermes-refuses)), and set no
    label.
  - Do the steps of [Land the reverted work again](#land-the-reverted-work-again). Do them also when the
    hotfix is merged into dev already: the case with that name there has the steps.
  - Watch the deploy of this merge as in Stage D. On `verified`, comment it on the tracking issue. Keep
    the label, and do not close the issue. For each other end, comment the verdict and tell the operator.
    When a refused command or tool call stopped the check, do the exception of SKILL.md Stage D in place of that.
    Open no second hotfix issue for it.
- **The hotfix** → close the revert pull request and delete its branch. On GitHub, run
  `gh pr close <pr> 2> /dev/null`. On Gitea, run `tea pr close <pr> > /dev/null`. Then run
  `git push <remote> --delete revert/<n>-<slug>`.
- **The revert pull request is still open, and the deploy of the hotfix is `verified`** →
  close the revert pull request in the same way. A later merge of it would remove work from a healthy branch.
  Archive the card `OPS:` of this choice when it is not `done`.

### Land the reverted work again

Git counts the reverted commits as merged, so a second merge of their branch does not bring the changes
back ([git-revert, `-m`](https://git-scm.com/docs/git-revert)).

**The reverted work has landed** when, after `git fetch <remote>`, both commands say so:
`git merge-base --is-ancestor <commit of the revert> <remote>/<dev>` exits 0, and
`git log --format=%H --grep='This reverts commit <commit of the revert>' <remote>/<dev>` prints a commit.
One of them is not enough. The revert can be in dev without the work, and a squash can bring the work
without the revert. `git revert` writes this line into its message, so keep the line. `<commit of the revert>`
is the full SHA of the commit that the merge of the revert pull request put on the base branch,
and not a commit of its head branch. Without a pull request, it is the commit of the revert.
When live has a chain of reverts, it is the oldest one that the check of *Promotion to live* point 1b prints. A
revert that dev has already does not count. So it can be the revert of a commit that brought the work back.
The check prints the revert itself. When a pull request brought it to live with a merge commit,
`<commit of the revert>` is that merge commit, as above.
With one branch for dev and live, that check prints nothing. There, it is the oldest revert after the newest
commit that brought the work back. With one branch for dev and live, `<dev>` is that branch. A closed issue does
not show that the work has landed.

**Live can have reverts of more than one work.** A merge of live brings all of them into dev at once, and
the check of *Promotion to live* point 1b then prints nothing. So before you merge live into a branch or into
dev, take all reverts that this check prints, and of each chain the oldest one. Decide for each work if it
comes back. It does when a hotfix belongs to its revert, or when live has the work again. For the others, ask
the operator in one question. Then do all of them on one branch: step 1 below once, and step 2 for each work
that comes back, the newest revert first. The issue has the criterion below for each of these works, and each
of them must have landed.

**Look again directly before the merge.** Someone can revert more work on live while the branch is built.
This holds for each pull request into dev whose branch has live, with dev and live as two branches. Run
`git fetch <remote>`. Then `git merge-base --all <remote>/<live> <head of the branch>` prints the newest
commits of live that the branch has: one, and sometimes more. Then
`git log --no-merges --format='%H %s' <all these commits> --not <remote>/<dev>` prints what the merge brings
from live. A printed commit is a revert when the test in *Promotion to live* point 1b says so. A title
alone does not show it. Each command must exit 0. Until it does, do not merge. **For each work that a
printed revert takes out, this branch has step 2 below, or the operator said that the work does not come
back.** Until this is true, do not merge. Decide each open work as above. When it comes back, this branch gets
step 2 for it, and the issue of this branch gets the criterion. This holds also when the work has a hotfix of
its own, open or merged: without step 2 here, this merge takes the work out of dev. The result holds for this
head, and a new head needs a new look. When a person merges, look before you ask them, and name the head. The
head of such a pull request is a branch of its own, and never live itself.

So the hotfix also reverts the revert. On the branch of the hotfix, in this order:

1. Merge the branch that has the revert into it, after a fetch: `git merge <remote>/<branch of the revert>`.
   For a revert of the offer, that is the deploy branch. For a revert that *Promotion to live* point 1b
   prints, that is live.
2. Then run `git revert <commit of the revert>`. Add `-m 1` when that commit is a merge commit. When it
   exits 1 and `git status --porcelain` prints nothing, the branch has the work back already. Then record
   it: `git commit --allow-empty -m "Land the reverted work again" -m "This reverts commit <commit of the revert>."`.
3. Add the fix.

Write this into the hotfix issue. A worker that runs already does not know it, so do the steps of
[Corrections reach work in flight](collaboration.md#corrections-reach-work-in-flight), too.

**Write the reverted work into the hotfix issue as an acceptance criterion, before the check:** `The
branch brings the work of the reverted merge <sha> back. The edits of tests in that merge belong to this
criterion.` `<sha>` is the commit of the reverted merge. The diff of the hotfix can show the whole old
batch. Without this criterion, the checker gives `unmet` to each edit of a test in it.

**Merge the pull request of such a hotfix with a merge commit, and never with a squash.** With dev and
live as two branches, a squash leaves the revert out of the history of dev. The next promotion then
removes the reverted work again, with no message. The rule also holds with one branch, where a squash
loses nothing.

1. Before the merge, run `git merge-base --is-ancestor <commit of the revert> <head of the hotfix>`. It
   must exit 0. For exit 1, do not merge: the branch does not have step 1 above, so send it back. For exit 0,
   look again for new reverts, as above.
2. Merge the tested head with the flags of a batch PR (SKILL.md Stage C2 step 5): the subject, an empty
   body and `--merge`. Keep the branch, as for each standalone PR. When a person merges, tell them to
   use a merge commit.
3. After the merge, first run `git fetch <remote> <dev>`. It must exit 0. Until it does, promote nothing.
   Then the reverted work must have landed (both commands above). When it has not, for example after
   exit 1, promote nothing. Then take the case **The hotfix is merged into dev already** below.

**For each other exit code of `git merge-base`, git gave no answer.** An unknown commit gives 128. Then run
`git fetch <remote>`, take the full commit from the forge, and run the same command again. Until it exits 0
or 1, merge nothing (point 1) and promote nothing (point 3).

**The hotfix is merged into dev already** → its issue is closed, and its card has ended. Promote nothing.
Take the first of these that fits: dev and live are two branches, a pull request into dev is open, and its
branch has live → that branch gets step 1 again, and step 2 for this work. Its issue gets the criterion, and you
open no new issue. A second
hotfix issue is open, because the deploy of the first hotfix failed → do steps 1 to 3 above on that issue. An
issue with the title `Land the reverted work of <sha> again` is open → go on with it. Neither → open an issue
with that title and with `type:hotfix`, `priority:high` and `status:ready`. Link the hotfix and the revert in
it. Its branch starts from dev. Do steps 1 and 2 above on it, and leave out step 3, because dev has the fix.
In each case, the issue has the criterion above, and its pull request is merged with a merge commit, as above.
It is done when the reverted work has landed.

**No hotfix belongs to the revert** → promote nothing. When the last revert of a chain on live brought the
work back, live has the work: do the steps of the case above, and ask nothing. Otherwise, ask the operator
if the work comes back. After a yes, do the steps of the case above. After a no, look at the other reverts
that the check prints. When the work of one of them comes back, its branch merges live, and there you leave
out step 2 for this work. When none comes back, merge live into dev with a pull request and a merge commit.
Look again directly before that merge, as above. Then dev does not have the work either.

## Starting a deploy that never started

Everything else here **reads** status. Once — when the merge commit's message suppressed
the push run (see the merged-into-branch check in SKILL.md Stage C2 step 5) — nothing is
building because nothing began, and the PM has to start it.

**Preferred, and provider-independent: one clean empty commit on the deploy branch,
pushed.** Check the branch out by name first — at this point in C2 the PM's worktree is
usually the integration-branch one about to be torn down, and an unqualified commit there
publishes nothing while looking like a fix:

```bash
git fetch <remote> <deploy-branch> -q
git worktree add .worktrees/<deploy-branch> <remote>/<deploy-branch>
git -C .worktrees/<deploy-branch> commit --allow-empty -m "ci: run suite for batch #<n>"   # subject only, no body
git -C .worktrees/<deploy-branch> push <remote> HEAD:<deploy-branch>
git -C .worktrees/<deploy-branch> rev-parse HEAD                                           # correlate the deploy against this
```

A worktree rather than a `checkout -B`, per the PM-worktree convention in
[batching.md](batching.md) — it must not move the user's `HEAD` or their local branch.

It restarts the CI run and the deploy together, and it rewrites nothing. The pushed commit
becomes the branch head, so **it is the SHA to watch** — record it in place of the merge
commit before launching the watch.

Where the branch is protected against direct pushes, start the deploy the project's own
way: `gh workflow run <workflow-file> --ref <branch>` when the deploy workflow declares
`workflow_dispatch`, the project's wired start command (`deploy.startCmd` when the config
carries one), or the platform's own redeploy control. Whichever path is used, **say in
the digest that the deploy was started by hand** — a deployment a human triggered must
not be reported as one the merge triggered.

## A release that another role runs

This section applies when the PM may not merge into live, or may not deploy. The hold on dev,
the review and the merge follow SKILL.md, *Promotion to live*. This section says what the cards
hold.

**The merge card and the deploy card are two cards.** The two steps need different authority. An
approval that covers operator steps does not cover a merge.

- **The merge card** goes to the role that may merge into live. It holds steps 1 to 3 below, with
  the exact command. It says if an answer on the card is enough, or if the operator must type the
  approval in a chat.
- **The deploy card** goes to the role that runs the deploy. It holds steps 4 to 7. It starts with
  "the pull request is merged and the tree of the live branch is `<tree>`", and it says "do not
  merge".

When the merge itself starts the deploy, the merge needs the approval that a deploy needs
(SKILL.md Stage C2 step 4c). Then the merge card also holds step 4, and the second card holds
steps 5 to 7.

A refused merge is not a fault to work around. Do not run it from the PM session or from another
card. Park it for the operator, and say on the deploy card that it waits.

Park the two cards only when the review covers the exact head, because they name the commit to
merge. Until then, keep the gates and the content in one comment on the pull request. Write each
card so that a reader with no other context can run it
([operator-answers.md](operator-answers.md#hand-work-to-a-role-outside-this-board)):

1. **Gates**, read only, each with its expected result. Another head commit is a stop. The check of
   *Promotion to live* point 1b is one of these gates. Its expected result is no line, or only the empty
   commits that you name.
2. **The infrastructure diff, before the merge.** Compare
   `git merge-tree --write-tree <remote>/<live> <head>` with `git rev-parse <head>^{tree}`. When
   both print the same tree, a diff on the head is valid for the merged commit. A stop then
   leaves the live branch as it was. Name the expected counts and the words that mean a stop.
   When the plan can print credentials, say that nobody pastes it.
3. **The merge**, with the command of *Promotion to live* point 6. It names the reviewed head, so
   a late push cannot get in.
4. **The deploy.** Say what to do for a failure before the first change to the live system, and
   for one after it. Name the way back.
5. **Checks after the deploy**, each with a command and an expected result. A check must not write
   to the data of a real customer. Name what to skip when there is no safe target.
6. **Approved writes to live data**, last, and only when the checks pass. Say for each one if a
   second run does harm, and which records to leave out.
7. **What to report**, and what the card holds up.

**Test what you write on the cards.** Run each command that you wrote yourself on sample data. Say
on the card which part was not run. Test a gate against facts, not against words. A gate that asks
for "one test message" is open when no message was sent, also when the other steps are done. Do not
waive it yourself: park the question.

**A green deploy run is not the end of the release.** Report "live" and "verified" separately. It
is "live, checks open" until the results of step 5 are on a card. The right commit on the version
endpoint does not show that queue consumers run or that secrets are readable. Name each check that
is still open, and what fails when its result is bad. From the machine of the PM, check what needs
no access to the cloud: the version endpoint against the merge commit, the public headers, the tree
of the live branch.

### Deletes in a preview that are not deletes

Pulumi, and SST which uses it, do not run an `apply` callback in a preview while its input is
unknown. The preview then lists an existing resource of that callback as a delete, although the
deploy keeps it. The input is unknown when it depends on a resource that the same deploy creates or
replaces.

1. Confirm the cause in the source of the installed version.
2. Accept only the resources that you name on the card. Every other delete is a stop.
3. Make "these resources exist and are enabled" the first check after the deploy.

### Checks for a backend that CloudFormation deploys

These checks apply before a merge that starts such a deploy. Checks 1 and 2 are for AWS CDK, and for
Amplify Gen 2, which uses it. Check 3 is for each stack with an AWS AppSync API key.

1. **Compare the templates of the base and of the head,** resource by resource. Synthesize the base
   twice first. What differs between those two is no change of the head. An example is the expiry of
   an API key.
2. **Synthesize with the bundling of the functions on.** The context key `aws:cdk:bundling-stacks`
   can turn it off. The template then has a hash that does not depend on the code of the function.
   So a green CI job that skips the bundling says nothing about changed function code.
3. **Compare the expiry of each AppSync API key with today.** AppSync deletes a key 60 days after
   its expiry. An update of a stack that still has the key can then fail with `API key not found`.
   A deleted key is a stop, and its repair is an issue. Without access to the cloud, put this check
   on the card of the role that has it.

## The deploy-verifier agent (browser check)

A green build doesn't prove the app runs. After a deployment reports `succeeded` (and
optionally for a PR preview), the deploy verifier checks the deployed app.

The verifier is a card on the `if-verifier` profile with the `issue-flow-verifier` skill, a
port of upstream `agents/deploy-verifier.md`. It drives a real headless browser through the
Hermes `browser` toolset: it loads the URL, checks
HTTP/render/expected-content/console/network, screenshots, and returns
`verified | broken | unreachable` with `kanban_complete`. It never writes to the repository
or the forge. Its brief:

```
url:      <deployed or PR-preview URL>
commit:   <sha that produced the deploy>
expect:   <optional text/selectors that must be present>
issue/pr: #<n> / PR #<m>
```

Write the brief to a file and launch the card:

```bash
python3 ${HERMES_SKILL_DIR}/scripts/cards.py verify --issue <tracking issue> --sha <deployed sha> \
  --url <url> --brief-file <brief file> [--tier standard|strong]
```

The brief must contain the URL (the script checks it) and stay under 8192 characters. Tier
`light` is refused. The card has no worktree: Hermes gives it a scratch directory. Its
idempotency key is `if-verify:<tracking issue>:<sha>`, so a second check at the same SHA
needs the first card archived first (`hermes kanban --board <slug> archive <card>`); after
the archive the same command makes a new card.

**One browser-driving agent at a time.** Before the launch, check that no verify card is in
`ready` or `running` on any board of this machine: `hermes kanban boards list` names the
boards, and `hermes kanban --board <board> list --json --assignee if-verifier` lists the
verify cards of one board. One in flight → launch nothing now, and check again at your next
turn. In an unattended run, check again after the next exit of `cards.py wait` (SKILL.md,
*Unattended run* point 1).

The PM names the card in `cards.py wait`, which ends when the card is `done` (SKILL.md Stage C,
*Reading a worker notification*). Then `cards.py verify-verdict --card <id>` prints
`{"card", "verdict", "summary", "scratchRemoved"}`, where `verdict` is the verifier's JSON (exit 2 while the
card is not `done`). Its `screenshot` field is a path on this machine.

When the browser does not start, the verifier itself falls back to an HTTP/content check
with `curl` or `web_extract` and says so in `detail`. From that fallback it returns
`verified` only when `expect` was given and found. A `broken`/`unreachable` verdict flows
into the same routing as a deploy failure: a hotfix issue, or a comment that asks for human input.
The exception is an `unreachable` from a refused command or tool call: see [SKILL.md Stage D](../SKILL.md#stage-d--monitor-deployment-post-merge).

## Recovery note

Phase 0 state recovery re-adopts deploys: check for any recently merged PR into the
deploy branch whose deployment was never confirmed (no success comment, no open hotfix).
A deploy with a comment `needs human input:` is none of these: SKILL.md Phase 0 step 12 has its step.
A deploy with a comment `deploy check refused: <card id>` is none of these either, and SKILL.md Phase 0 step 12 has its step.
For each, run the status command once (or list the deploy workflow's runs for that SHA):
already terminal → react to it now via the table above; still in flight → launch a watch
for that SHA and carry on.
