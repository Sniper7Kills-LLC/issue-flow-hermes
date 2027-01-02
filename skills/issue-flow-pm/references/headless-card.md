# When the PM itself runs as a card (PM-facing)

Hermes can start a PM session for a Kanban card. Call `kanban_show` without an id. It shows the
card of this session. In a chat session it shows no card, and then only the last section of this
file applies.

*Unattended run* of SKILL.md holds for a session of a card, too. The body of the card is the task.
It is not a run instruction, and it gives no right to decide a point of kind A.

## Two ways to run the loop

- **A session that no card started uses `cards.py`,** as SKILL.md says. This file changes nothing
  there.
- **A session of a card runs the loop with the tool `kanban_create`.** It launches workers, checks
  their work and sends them back. In such a session, this file wins over each sentence of SKILL.md
  and its references that gives one of these steps to `cards.py`, keeps one card for an issue, or
  demands a confirmed configuration. Each gate stays as it is.
- **Do not wait for a PM session outside a card.** On some machines there is none. Go on with the
  loop yourself.
- **Park only two steps of the loop.** The first is the merge, which Hermes refuses. The second is a
  card that drives a browser: a verifier card or an explorer card. Only one such card may run, and
  Hermes refuses the list that shows it. An auditor card and a scribe card drive no browser, so make
  them yourself ("Make an auditor card or a scribe card").
- **The committed configuration holds as it is.** Nobody can confirm it in a card. Change nothing in
  it, and name it in the result. Without a committed configuration, launch nothing, and ask for it
  with `kanban_block`.

## What Hermes permits in a card

In the terminal of a card, Hermes refuses each `hermes kanban` command that writes to the board.
`hermes kanban list` is refused, too, because it also makes cards ready. `hermes kanban show` works.
Hermes gives a card the tool `kanban_create` to make other cards. So its use is no way around a
refused command.

1. **Three commands of `cards.py` work, because they only read the board:** `cards.py check-verdict`,
   `cards.py verify-verdict` and `cards.py block-reason`. Use no other one. `cards.py launch` and
   `cards.py wait` cannot read the list of the board, so they stop there.
   `cards.py merge` would merge the pull request and then fail to complete its card.
2. **Watch another card with `kanban_show` and its id.** Never read the database file of the board.
   In a card, the comments `worker launched: <card id>` on the issues, with `kanban_show`, replace
   the list of the cards that SKILL.md reads.
3. **`kanban_comment` adds a comment to another card.** No tool of a card starts, completes or
   archives another card.
4. **`forge.py` and `worktree.py` use no board.** They work as in each other session.
5. **The new cards go to the board of this card.** Compare the variable `HERMES_KANBAN_BOARD` with
   `board` in `.issue-flow.hermes.local.json`. The command `echo "$HERMES_KANBAN_BOARD"` prints it.
   When they differ, create nothing, and say so in the result.
6. **Put a question on its issue** with `status:needs-feedback`, and go on with the other issues. A
   session of a card cannot park a second card, because `kanban_create` always needs an assignee.
   Put an operator step into a comment on its issue and into the result. The issue keeps the label
   that SKILL.md gives it.
7. **Park each card that drives a browser: a verifier card and an explorer card.** Only one browser
   card may run, and Hermes refuses the list that shows it. Give the exact `cards.py verify` or
   `cards.py review-card` command and the text of the brief to the operator, in a comment on the
   issue and in the result. For a check that a refused command stopped, give the operator two commands in
   this order: `hermes kanban --board <slug> archive <card id>` for the old card, and then the
   `cards.py verify` command.
8. **Work in the main checkout of the project.** It is the first path of `git worktree list`. Run each
   command below there, not in the workspace of this card.

## Launch a worker

No script checks these steps for you. Do them in this order.

1. **Look for a card first.** The newest comment `worker launched: <card id>` on the issue names its
   card. Read that card with `kanban_show`.
   **When the newest card of the issue is `archived` and has the comment `continued on a new card: cards.py
   <command>`, and the issue has no newer comment `worker launched: <card id>` or
   `fix worker launched: <card id>`, make no card.** Give the operator that command with the id of the archived
   card, in a comment on the issue and in the result, and stop the work on this issue. For a fix worker, only the
   cards of its branch and their comments count. The command can have made its new card already, and you cannot
   see it.
   When that card is `ready` or `running`, create nothing.
   When it is `review`, `blocked` or `triage`, do not launch: go on with "Send a worker back".
   **Launch no plain card when the newest comment of a round has no card.** Its brief does not have the
   findings. So for each other card, first do the look "whether the newest round has its card" of
   [Send a worker back](#send-a-worker-back), point 2. When the round has no card, do what that look says.
2. **Count the slots.** Read the newest worker card of each issue in work with `kanban_show`, and for
   fix workers the newest card of each branch. A card holds a slot by the rule of SKILL.md Stage B
   step 2: it is `ready` or `running`, or it is `review` and is not parked. For a fix worker, only the
   comment `fix worker parked: <card id>` parks it. When `concurrency` cards hold a slot, launch
   nothing. First gate a card in `review`, or wait for one that is `ready` or `running`.
3. **Check the brief.** It has the fields of [issue-worker.md](issue-worker.md), fewer than 8192
   characters and no unfilled placeholder.
4. **Make the worktree from the right base:**
   `worktree.py create --project . --task worker_<n> --branch issue/<n>-<slug> --base <base> --remote <remote>`.
   The base of a batch member is `<remote>/<integration-branch>`. When the tree is there already and
   `git -C <tree> branch --show-current` prints the branch, use it.
5. **Create the card** with `kanban_create`:

   | Parameter | Value |
   |---|---|
   | `title` | `#<n> <title of the issue>` |
   | `assignee` | `if-worker` |
   | `skills` | `["issue-flow-worker"]` |
   | `body` | the text of the brief |
   | `workspace_kind` | `dir` |
   | `workspace_path` | the `path` that `worktree.py create` printed |
   | `model` | the model of the tier in `.issue-flow.hermes.json` |
   | `provider` | only for a design worker: the one of `designWorker` |
   | `idempotency_key` | `if-issue:<n>` |

   **Always use `dir`, never `worktree`.** `kanban_create` has no parameter for the branch. With
   `worktree`, Hermes makes another tree on another branch, from the `HEAD` of the main checkout.
   **Leave out `parents`.** A card whose parent is this card starts only after this card is done.
6. **Read the `status` in the answer of `kanban_create`.** The key can give back an old card. When it is
   `ready`, `running`, `review`, `blocked` or `triage`, do the steps of
   [A comment of a launch that is missing](#a-comment-of-a-launch-that-is-missing) in place of step 7. A new
   card is `ready`, too, and these steps fit it. Then go
   on with that card. When it is `done`, no worker starts: create the card
   again, with `:<k>` at the end of the key (see "Send a worker back").
7. **Write the trace on the forge.** Run `forge.py status-set <n> status:in-progress`. Then post
   `worker launched: <card id>` with `forge.py comment <n> --body-file <file> --once`. A later session
   finds the card by this comment.

After a failure between two steps, do the steps again. The same key gives the same card back.

A fix worker has the tree `fix_<n>_<slug>`, the branch `fix/<n>-<slug>`, the title `fix #<n> <slug>`
and the key `if-fix:<n>:<slug>`. Its comment is `fix worker launched: <card id>`, and no label changes.

### A comment of a launch that is missing

The comment `worker launched: <card id>` is the last step of a launch. A session can stop before it, and then
the card can run already. `cards.py launch` and `cards.py rework` cannot run in a card, so a session of a card
writes the missing comment itself. Each session does so for a card without a branch, because `cards.py launch`
refuses such a card.

1. When the issue has `status:ready` or no `status:` label, run
   `forge.py status-set <n> status:in-progress`. Leave each other label as it is.
2. Post `worker launched: <card id>` with `forge.py comment <n> --body-file <file> --once`.
3. Make no second card. Go on with the state of the card.

For a fix worker, leave out point 1, and post `fix worker launched: <card id>`.

A session of a card cannot list the cards. It finds such a card when it does the same launch or the same repair
round again, because the same key gives the card back. This holds for a tier step and an escalation, too. A card
that `cards.py` made in place of an archived one has another key: "Send a worker back" has the step for it.

## Check a worker

1. **Make the tree of the checker at the head of the pull request:**
   `worktree.py create --project . --task check_<n> --detach <head SHA>`. Never give the checker the
   tree of the worker. When an old tree of a check is there, look at its card with `kanban_show`. When
   that card is not `ready` or `running`, remove the tree with
   `git worktree remove -f -f .worktrees/check_<n>`.
2. **Check the brief.** `headSha` is the full SHA of the same commit, and each criterion has a number.
   First do the steps of [Before the checks of a member](criteria.md#before-the-checks-of-a-member). In a
   card, no browser runs, so use the part "Without a browser" there.
3. **Create the card** with `kanban_create`. The title is `check #<n> @<first 7 characters of the SHA>`.
   The assignee is `if-checker`, and `skills` is `["issue-flow-checker"]`. `workspace_kind` is `dir`,
   and `workspace_path` is the new tree. `model` is the one of `standard` or `strong`, never the one
   of `light`. The key is `if-check:<n>:<head SHA>`.
4. **Make the second check, too, when `.issue-flow.hermes.json` has `secondCheck`.** Its tree is
   `check2_<n>`, its title starts with `check2`, and its key starts with `if-check2`. It gets the
   `model` and the `provider` of `secondCheck`. A change of texts only needs one check, on the provider
   that did not write it (SKILL.md, Stage C1 step 1c). After a comment `quota switch: ` on the issue, it needs
   both checks.
5. **Read the verdict when the card is `done`:** `cards.py check-verdict --issue <n> --card <card id>`,
   with `--second` for the second check. It prints the verdict and removes the tree of the checker.

The same key gives the old card back, and Hermes drops the new brief without a word. To check the same
commit again, put `:2` at the end of the key. For each later check of that commit, use the next number.

## Send a worker back

First check [An answer to a parked question](collaboration.md#an-answer-to-a-parked-question).
When an answer changes a failed criterion, start no card. Run the check again on the same commit.

No tool of a card starts an old card again. So each further run of an issue is a new card in the same
worktree. This holds for a rework, a checkpoint, an escalation, a tier step and an answer.

1. **Read the old card with `kanban_show`.**
   **When the newest card of the issue is `archived` and has the comment `continued on a new card: cards.py
   <command>`, and the issue has no newer comment `worker launched: <card id>` or
   `fix worker launched: <card id>`, make no card.** Give the operator that command with the id of the archived
   card, in a comment on the issue and in the result, and stop the work on this issue. For a fix worker, only the
   cards of its branch and their comments count.
   When the old card is `archived`, a command of `cards.py` can have stopped after
   the archive. So first look whether the newest round has its card (point 2). That look has the step for this case.
   Go on only when it is `review`, `blocked` or `triage`. Two cards must never work in one tree.
   Hermes puts a card that blocks twice for the same kind of block into `triage`. Go on from it with a new card, as from
   a `blocked` card.
2. **Post the reason on the issue first,** with `forge.py comment`. Later sessions count these texts:

   | Run | Comment on the issue | Model of the new card |
   |---|---|---|
   | Repair round 1 | `repair round 1 of <max>: <model>`, then the findings | the same |
   | Repair round 2 | `repair round 2 of <max>: <model>`, then the findings | `modelStrong`. For a design worker, the same |
   | Repair round 3 | `repair round 3 of 3: <model>`, then the findings | the strong model of the other provider, with its `provider` |
   | Round that the operator allowed | `checkpoint <k>: <the comment with the findings>, replacement spawned` | the same |
   | Merge conflict | the findings | the same |
   | Checkpoint | `checkpoint <k>: <what remains>, replacement spawned` | the same |
   | Tier step | `worker moved to the standard tier: <reason>` | `modelStandard` |
   | Escalation | `escalated: <reason>` | `modelStrong` |
   | Answer | the answer. For a fix worker, the comment starts with `applying: <old card id>: ` | the same |
   | Blocker that is gone | what changed. For a fix worker, the comment starts with `applying: <old card id>: ` | the same |

   **After a comment `quota switch: ` on the issue, the old card can be on another provider.** "The same" is then
   its `model_override` with its `provider_override`. Repair round 2 keeps them, too. Such a card gets no tier step
   and no escalation: use the row of the next repair round. A session of a card moves no card for a quota, because the
   command for it does not run in a card. The card waits.

   The limits of SKILL.md Stage C1 hold. Count the earlier comments before you post.

   **For a fix worker, the comment of the rows `Checkpoint` and `Round that the operator allowed` has the line
   `branch: <its branch>`, on a line of its own.** Only such comments count for `<k>`.

   No command counts the repair rounds in a card, so count them yourself. The command in
   [criteria.md](criteria.md#when-a-member-comes-back-again) prints the comments. The text below that command
   says which of the printed comments count.
   Each comment of a repair round, of a tier step and of an escalation is one round. The text of the
   table is its first line. `<max>` is 3, or 2 when the configuration names no other provider. For a fix
   worker, put the line `branch: <its branch>` into the comment, and count only the comments
   with that line.

   **Put three more lines into the comment of a repair round, of a tier step and of an escalation:**
   `card: <old card id>`, `branch: <its branch>` and `runs: <number of runs of the old card>`, each on a line of
   its own. `kanban_show` prints the runs. By these lines, `cards.py rework`, `cards.py step-up` or
   `cards.py escalate` in a later session goes on with this round, also with other words in the reason, and does
   not count one more.

   **Before you post a new round, look whether the newest round has its card.** A session can stop after the
   comment of a round and before its card. Do this look when the newest comment that counts is
   `repair round <k> of <max>: ...`, `worker moved to the standard tier: ...` or `escalated: ...`. Take the first
   case that fits:

   - **When a comment `worker launched: <card id>` (`fix worker launched: <card id>` for a fix worker) is newer than
     the comment of the round, the round is over, and nothing is missing.** Go on with the card that the newest such
     comment names. The round still counts. For a fix worker, only the comments for the cards of its branch count.
   - When the card in the line `card: ` has more runs than the line `runs: ` says, `cards.py` started it again.
     The round has its card.
   - When the card in the line `card: ` is `archived`, `cards.py` stopped after the archive. Its new card can run
     already, and you cannot see it. Make no card. Give the operator the same command, with the id of the
     archived card, in a comment on the issue and in the result. When the archived card has the comment
     `continued on a new card: cards.py <command>`, it is that command. Otherwise, it is `cards.py rework` for a
     repair round, `cards.py step-up` for a tier step and `cards.py escalate` for an escalation.
   - When the comment of a tier step or of an escalation has no line `runs: `, an older version wrote it. Its
     round is over.
   - Otherwise, the round has no card yet, also when it is the last round. Post no second comment for it. Make
     the card of this round with the steps 3 to 6, and with the model of its row. The findings are in the
     comment of the round, or in the comment before it.

   When `<max>` rounds are used, make no card: set `status:needs-feedback` and ask the operator.
   **Set a status label for a member only.** A fix worker keeps the label of its tracking issue.
   This limit holds for a repair round, a tier step and an escalation. The one exception is a further
   round that the operator allowed. Quote that permission on the issue first. Then make the card
   with the row "Round that the operator allowed". Post no comment `repair round` for it.
3. **Write the new brief.** Take the brief of the old card, with the same `base` and `crossCheck`.
   When a comment of the old card starts with `crossCheck: `, the newest such comment takes the place of
   the line `crossCheck:`. Add the pull request as `#<pr>`, and the findings, the answer or what remains.

   **The body of each new card has the lines `previousCard: <old card id>` and `branch: <its branch>`.** Each
   stands on a line of its own, above the text of a person. When the brief has the field
   `branch:` already, that field is the line. By the first line, `cards.py rework` in a later session finds this
   card, and starts no second worker beside it. By the second line, `cards.py` knows the branch, because
   `kanban_create` gives the card none.

   **Put these lines into a new block at the end of the brief, and start the block with the sentence
   `This is not a first run. Continue the branch and its pull request.`** This holds for a repair round, a
   checkpoint, an answer, a tier step, an escalation and each other run of the table. The old brief can end with
   the text of a person, and `cards.py` reads no line of such a text. Only this sentence ends the text. Directly
   below the sentence stands the line `repairRound: ` or `previousCard: `, without an empty line between them.
   Without an open pull request, the sentence is `This is not a first run. Continue the branch.`, and the line
   `pullRequest: ` is not there.

   This is a whole block, for a repair round:

       This is not a first run. Continue the branch and its pull request.
       repairRound: <k> of <max>
       previousCard: <old card id>
       branch: <its branch>
       pullRequest: #<pr>
       findings:
         Criterion 2 is unmet: the list shows no text when it is empty.
         The test of the list does not look at an empty one.

   **Put two spaces before each line of the text of a person.** Then no line of it looks like a line of the
   brief. The line above the text names the run:

   | Run | Line above the text |
   |---|---|
   | Repair round | `findings:` |
   | Tier step | `tier step: <reason>` |
   | Escalation | `escalation: <reason>` |
   | Each other run | `answer:` |

   For a repair round, the brief has the line `repairRound: <k> of <max>` and the line `findings:`, with
   the findings below it. The worker knows a repair round by these two lines. In the block of each other run,
   leave out the line `repairRound: `.
4. **Keep the worktree and the branch.** Remove nothing, and do not reset the branch. When the tree is
   gone, make it again with `--base <remote>/issue/<n>-<slug>`. For a fix worker, the base is
   `<remote>/fix/<n>-<slug>`.
5. **Create the card as for a launch, with a new key:** `if-issue:<n>:<k>`. `<k>` is 1 more than the
   number of comments `worker launched:` on the issue.
6. **Write the trace.** Post `worker launched: <new card id>` on the issue. For an answer, or a
   blocker that is gone, also set the status label that the worker had. When the old card is in
   `review`, that is `status:in-review`. For a rework after a new acceptance, and for a round that the
   operator allowed, set `status:in-review`. An answer that keeps a failed criterion starts a repair
   round: use the row of that round, and set `status:in-review`.
   **Set a status label for a member only.** A fix worker keeps the label of its tracking issue.
   Then add a comment to the old card with `kanban_comment`:
   `replaced by <new card id>; do not run this card again`.

For a fix worker, the key is `if-fix:<n>:<slug>:<k>`, and the comment is
`fix worker launched: <new card id>`. `<k>` is 1 more than the number of the earlier cards of this fix.
Its tree and its branch are the ones of its launch.

The old card stays in `review`, `blocked` or `triage`. Name it in the result.

## Make an auditor card or a scribe card

An auditor card and a scribe card drive no browser. So a card makes them: an auditor card for a
promotion and for a project review, a scribe card for a project review. A card also makes the auditor
card for [the audit of the parts](batching.md#the-audit-of-the-parts) of a batch. It makes the one for
[one kind of fault](criteria.md#the-second-return-an-audit-of-one-kind-of-fault), too.

For the checkout and the brief, read one of these texts:

- For the audit of the parts, read that section.
- For a promotion, read SKILL.md, *Promotion to live*.
- For a project review, read the `project-review` skill.
- For the audit of one kind of fault, read its section.

**Make a scribe card when the results that it reads are there.** These are the results of the
explorer cards. After a later exploration, and for a re-run of the `project-review` skill, make a new
scribe card. `<k>` is 1 for the first scribe card of a run, and 1 more for each later one. Make it
only when the scribe card before it is not `ready` or `running`.

1. **Choose the run id.** The run id is `<YYYY-MM-DD>-<slug>`. A project review has one already.
2. **Check the brief,** as for a launch.
3. **Make the worktree, only for a scribe card:**
   `worktree.py create --project . --task scribe_<run id> --branch review/<run id> --base <base> --remote <remote>`.
   `<base>` is the `base` of the brief. When the tree is there already and
   `git -C <tree> branch --show-current` prints the branch, use it.
4. **Create the card** with `kanban_create`, and leave out `parents`:

   | Parameter | Auditor card | Scribe card |
   |---|---|---|
   | `title` | `review <run id> audit` | `review <run id> scribe r<k>` |
   | `assignee` | `if-auditor` | `if-scribe` |
   | `skills` | `["issue-flow-auditor"]` | `["issue-flow-scribe"]` |
   | `body` | the text of the brief | the text of the brief |
   | `workspace_kind` | `dir` | `dir` |
   | `workspace_path` | the main checkout of the project | the worktree of point 3 |
   | `model` | the one of `standard` or `strong`, never the one of `light` | the one of `standard` or `strong`, never the one of `light` |
   | `idempotency_key` | `if-review:<run id>:auditor` | `if-review:<run id>:scribe:<k>` |

5. **Read the `status` in the answer.** When it is `done`, the key gave back an old card. For an
   auditor card, take another `<slug>`. For a scribe card, take the next `<k>`.
6. **Wait for the card** as below. Read the verdict when the card is `done`:
   `cards.py verify-verdict --card <card id>`.

## Wait for a card

1. Run `sleep 500` in the foreground, with a terminal timeout of 600 seconds.
2. Then call `kanban_show` with the id of each open card.
3. Do this again until one of the cards is `review`, `blocked`, `triage`, `done` or `archived`.
4. Call `kanban_heartbeat` at least once an hour.

The verdict of a worker card in `review` is the `metadata` of its last run. For a card in `blocked` or
`triage`, `cards.py block-reason --card <card id>` prints it. Then go on with SKILL.md Stage C1.

## A merge that Hermes refuses

By default, Hermes refuses some writes in a session that no person started: `gh pr merge`, a write
with `gh api`, a release, and a push to `main` or `master`. A comment, a label and a push to
another branch are permitted. So the merge of a member into its integration branch is refused, too.

When the loop or the card needs a merge:

1. Finish each gate. Post the results on the pull request.
2. Set `status:awaiting-review` on the issue. For a fix worker, set no label. Post a comment on the
   tracking issue in its place, with the first line `fix worker parked: <card id>`. Then the card holds no
   slot.
3. Give the exact merge command to the operator, in a comment on the issue and in the summary of
   the card. It names the head that was tested (SKILL.md Stage C2 step 5). For a member on GitHub, it is
   `gh pr merge <pr> --squash --subject "<title> (#<pr>)" --body "[skip ci]" --match-head-commit <sha>`.
   On Gitea, it is
   `tea pr merge <pr> --style squash --title "<title> (#<pr>)" --message "[skip ci]"`.
   Mark a draft as ready first.
4. Do not try the merge again, and do not try it another way.
5. Go on with each issue that does not need this merge.

When only work that needs a merge, a browser card or an answer is left, pause this card with
`kanban_request_review`. Its summary has the merge commands, the browser cards and the open
questions. The operator does the steps, and then starts this card again with
`hermes kanban --board <slug> reopen-review <card id>`. Do not pause with `kanban_block`. At the
second block of the same kind, Hermes moves the card to `triage`, and an unblock does not start it.

After the merge of a member, these steps are yours:

1. Read the pull request. Go on only when it is merged at the tested head. When this merge makes
   the text of another member untrue, send that member back (SKILL.md Stage C1 step 4).
2. Run `worktree.py remove --project . --task worker_<n> --merged`. It also deletes the local branch.
3. Delete the remote branch with `git push <remote> --delete issue/<n>-<slug>`.
4. Run `forge.py status-set <n> status:batched`. Then do SKILL.md Stage C1 step 4b. After it, do the
   bookkeeping of step 6.
5. Name each worker card of the issue in the result. The operator completes it outside a card with
   `cards.py finish --issue <n> --card <card id>`. `cards.py merge` refuses such a card, because it
   has no branch.

After the merge of a fix worker, use its tree and its branch in points 2 and 3. Leave out point 4.

A release artifact that is made before the merge comes from the head of the pull request. Build it
only when the merge gives the same tree: `git merge-tree --write-tree <remote>/<dev> <head>` prints
exactly the tree that `git rev-parse <head>^{tree}` prints. Name the commit beside the artifact.

## The result of the card

- Name each file in `kanban_complete(artifacts=[...])`, with its absolute path. Write the files into
  the workspace of the card. Hermes copies them before it removes a scratch workspace.
- Write a pull request as `#<n>` in each comment, reason and summary of a card. A full URL in a
  comment can keep a card from its next run ([worktrees.md](worktrees.md#messaging-a-worker)).
- Report a message to a channel as arrived only when you saw it there. Otherwise write "not
  confirmed". Do not send it through another profile.

## Before a ruling or a proposal

- **Required checks on GitHub.** Before you propose them, read the `needs` of each job. When a job
  fails, GitHub skips each job that needs it, and a skipped job counts as passed. So the job in
  `needs` must be a required check, too. The setting itself is an operator step.
- **A pinned download is gone.** Look for the old file on a distribution mirror, and test it against
  the pinned checksum. Then compare its content with the new source. That shows that the source is
  the same. A new checksum alone does not show it.
