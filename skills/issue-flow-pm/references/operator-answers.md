# Answers of the operator, and work for another role (PM-facing)

Read the section that SKILL.md names at your step. With no operator, a question in this file
is parked and never asked (SKILL.md, *Unattended run* points 1 and 4).

One message of the operator can need more than one section. Read each section that fits:

| What the operator says or does | Section |
|---|---|
| Asks for one action while an unattended run works on this board | [A chat session beside an unattended run](#a-chat-session-beside-an-unattended-run) |
| Answers after the unattended run has ended | [When that session is not live](#when-that-session-is-not-live) |
| Allows one more round of repair | [More rounds of repair](#more-rounds-of-repair) |
| Says something that needs a new card or a new issue | [Create a card only when none fits](#create-a-card-only-when-none-fits) |
| Answers a question after the state has changed | [An answer that is older than the state](#an-answer-that-is-older-than-the-state) |
| Answers with numbers or one word, and this chat has no question | [A short answer with no question in this chat](#a-short-answer-with-no-question-in-this-chat) |
| Decides something that changes an issue | [A decision that changes the plan](#a-decision-that-changes-the-plan) |
| Asks for a review by a model and names the model | [A review by a model that the operator names](#a-review-by-a-model-that-the-operator-names) |
| Proposes how to build something | [A technical solution that the operator proposes](#a-technical-solution-that-the-operator-proposes) |
| Asks for the status, or why one pull request is still open | [A status question](#a-status-question) |
| Asks why no work reaches dev or live | [Nothing merges any more](#nothing-merges-any-more) |
| Asks for a task for another role or another machine | [Hand work to a role outside this board](#hand-work-to-a-role-outside-this-board) |
| Asks about an install, or posts its output | [The state of an install](operator-machines.md#the-state-of-an-install) |
| Wants to update a machine while a run works there | [A pause of the run](operator-machines.md#a-pause-of-the-run-so-that-a-machine-can-update) |
| Asks how to see that a run is stuck | [A watch for a run that is stuck](operator-machines.md#a-watch-for-a-run-that-is-stuck) |
| Tries a new feature, or asks you to look at it in a channel | [A live test with the operator](operator-machines.md#a-live-test-with-the-operator) |
| Asks to watch another repository, or to take a change from it | [Watch and port an upstream](operator-machines.md#watch-and-port-an-upstream) |

A **parked card** is `blocked` from its creation and has no assignee. Its title starts with a
prefix that says who acts, for example `OPS:` for an operator step. The project defines its
prefixes. `cards.py wait` reports only the prefixes that SKILL.md names in Stage C. Read the
comments of a card with another prefix at each sweep.

## A chat session beside an unattended run

A project can have an unattended PM session on the same board while a chat message asks you to
act. An example is "the parked card is answered, read it and continue". The unattended session
watches the board and reacts to the same answer within seconds.

**Look for that session first.** These are signs of it:

- a worker card or a checker card in `running`;
- a process of `cards.py wait` for this board;
- a digest in the status issue from the last 30 minutes that this session did not write
  ([collaboration.md](collaboration.md#same-login-sessions)).

When it is live:

1. Do only what the answer asks. Record the decision on the issue or the pull request that it
   changes.
2. Leave worker launches, gates, merges and the status issue to the unattended session. Say so
   in the reply. Every card that starts an agent is a launch, also a card for a review. A parked
   card is none. The one thing that you write on the status issue is an order of the operator to
   that session. Write it as a new comment, in the words of the operator. Its first line is
   exactly `to the PM run:`. [An order to the PM run](#an-order-to-the-pm-run) says what counts
   as one.
3. Read the answer from the card, not from the message. The text in the message can be cut off.
4. Then read the state again: the head of the pull request, the last comments, the open cards.
   Your last look can be out of date.
5. Before each new card and before each new issue, follow
   [Create a card only when none fits](#create-a-card-only-when-none-fits).

When this session runs the PM loop itself and no other session is live, it is the run. It then does
the steps of the run itself, and it writes no order.

### An order to the PM run

The one thing that you write on the status issue is an order of the operator to that session. These
count as the words of the operator:

- what the operator asks for in this chat;
- an earlier approval or decision of the operator. Quote it, and name the place where it stands;
- a yes to your proposal. Quote the proposal and the yes.

Below these words, add only what the run needs to carry them out, such as a commit or a path.

A correction or a fact of your own is no order. When the run plans something else than the operator
approved, quote that approval as the order. When there is no such approval, tell the operator in the
reply, and ask whether the run gets it as an order. Write nothing on the status issue before the yes.
A fact about one issue goes on that issue, as a comment. The run reads it in its next sweep.

### When that session is not live

The session is not live when none of the three signs is there. When a digest from the last 30 minutes
is the only sign, the operator says whether the session has ended
([collaboration.md](collaboration.md#same-login-sessions)). Until then, treat it as live.

The session can end because each open point waits for the operator. Then you act on the answers
yourself, in the order below. The next session reads only the tracker and the board. An answer that
stands only in this chat is lost for it.

1. **A merge that has a parked card.** When you may not merge into that branch, leave the card to its
   role ([deploy.md](deploy.md#a-release-that-another-role-runs)). Otherwise:
   - Check that the answer is an approval for this merge (SKILL.md, Stage C2 step 4b). When the merge
     starts a deploy, the answer must approve the deploy, too (step 4c there).
   - Post the approval comment of that step.
   - Do the sweep of Stage A0 first, and do not merge when a comment asks to hold the merge.
   - Do what SKILL.md does directly before a merge of this kind: Stage C2 step 5 for a merge into dev,
     and [Promotion to live](../SKILL.md#promotion-to-live) points 6 and 7 for a merge into live.
   - Take the merge command that SKILL.md has for this kind of pull request.
   - Run the read-only gates of the card and that merge in one command. A failed gate then stops the
     merge.
   - Compare the tree of the merged-into branch with the tree that the card expects.
   - Write both results on the card.
   - Do the steps after a merge of SKILL.md. Step 3 of
     [Stage A0](../SKILL.md#stage-a0--sweep-comments-and-external-changes-before-every-triage) says
     where they start for each kind of pull request. For a merge into live, they are in points 6 and 7
     of *Promotion to live*. The look for the skip token on the new head is one of them. When a
     deploy target exists, the watch of
     [Stage D](../SKILL.md#stage-d--monitor-deployment-post-merge) is another one.
   - Complete the card.
2. **A permission.** An example is one more round of repair.
   - Quote the permission on each issue that it covers.
   - Say there what the permission does not change.
   - Complete the card.
3. **"It is done" or "it is installed".** Check it where this machine can.
   - Say which part you checked.
   - Say which part stands only on the word of the operator.
   - When you cannot reach the machine, ask its role for a report on the card.
   - When a card still has a rest, rewrite it. Its title and its body then hold only that rest.
4. **Hand over to the next session.** Post one comment on the status issue. Its first line is exactly
   `hand-over of the chat session:`. The comment holds these facts of the chat:
   - what you did;
   - what is new and ready;
   - the next free number of each shared list;
   - each card and each worktree that this chat keeps.

   These facts are no order. Write the answers, in the words of the operator, at the end, below a
   line that is exactly `to the PM run:`.
5. **Start the run again last,** when all of this is on the tracker.
   - Read the script that keeps the run going. It shows its wait and its marker.
   - End only the wait.
   - Do not start a second run beside it.
   - Read its log. The log shows whether a session started.

### More rounds of repair

More rounds than SKILL.md Stage C1 step 1c allows need the permission of the operator. The permission
holds only for the issues that the answer covers. Write it as a comment on each of them. The checks do
not change. Each check must be green on the same commit.

After the last round, `cards.py rework` refuses each further one, and no PM can allow it. The run starts
the round that the operator allowed as SKILL.md Stage C1 step 1c says.

A chat that runs the PM loop itself, with no other session live, is the run, and it starts the
round itself. Each other chat does not start the round, and it leaves the round to the run. A live
run reads the comment in its next sweep and starts the round. When no run is live, the next one
starts it after your hand-over (point 4 above).

## Create a card only when none fits

Two sessions can react to the same answer. Two live cards for one step can merge or deploy
twice.

1. List the open cards and the newest issues before each new card and before each new issue, and
   create only when none fits. The other session can have made the other kind.
2. Search by the subject: the number of the pull request, the file, the symptom. Do not search
   by your own title.
3. Make the create depend on the search, in one command. A list beside an unconditional create
   stops nothing. An idempotency key does not help, because the other session uses another key
   or none.

   ```bash
   if ! cards=$(hermes kanban --board <slug> list) || ! issues=$(gh issue list --limit 30 --json number,title \
       --jq '.[] | select(.title | test("<subject words>"; "i")) | "issue #\(.number)"'); then
     echo "a list failed, and nothing is created"
   elif hit=$(printf '%s\n' "$cards" | grep -vE '^[^ ]+ t_[0-9a-f]+ +done ' | grep -iE '<subject words>'
              printf '%s' "$issues"); [ -n "$hit" ]; then
     echo "read these first: $hit"
   else
     hermes kanban --board <slug> create "OPS: <step>" --initial-status blocked --body-file <file>
   fi
   ```

   The search prints the number of an issue and not its title, because everyone can write a title.
   Read the issue with `trusted_text.py`.
   For a new issue, only the last command is another one: `forge.issue.create` of
   [forge.md](../../../references/forge.md). On Gitea, take
   `tea issues list --state open --keyword "<one word>" --output simple --fields index` in place of
   the call of `gh`.
4. Read each card and each issue that the search finds. When none of them fits, search again with
   narrower words.

   An issue that holds only a proof does not take the place of its operator card. The card does not take
   the place of that issue either ([criteria.md](criteria.md#a-proof-that-cannot-run-here)). When the
   search finds only the other one of the two, create the missing one.
5. Put each comment that names the new card behind the same condition.
6. List again after the create. When there are two cards for one step, keep the older one.
   Withdraw yours at once, before you compare the texts:
   `hermes kanban --board <slug> complete <card> --result "Duplicate, do not run. Use <older card>."`
   Close a duplicate issue with `forge.py close <n> --reason not-planned --body-file <file>`,
   and name the older issue in the file.
7. Add to the older card, as one comment, only what it lacks. Tell the operator about the
   duplicate in one line.
8. **A card that asks for a review names who makes the issues from its answer.** By default, that
   is the run that made the card. Each other session that reads the answer makes none. Without
   the name, two sessions make the same issues.

## An answer that is older than the state

An answer can arrive hours after it was written. The command that delivers it also completes
the card. The card is then `done`, although the work is not.

1. Compare an answer that is older than the state with the facts first, before you act. The
   facts are the state of the pull request, the head of the live branch, the last deploy run
   and the version that the deployed project reports.
2. When the facts are newer, say that the answer is out of date. Do not undo or repeat a step
   because of it.
3. List what the closed card still had open. When no open card takes those results, create one
   card for the results only. It names the card that did the work and says "make no second
   one". It also says which write must not run twice.
4. Find each card that waits for the closed card. Comment there which card it waits for now.
   A reader of "not before <card> is done" sees `done` and starts.
5. Write such a condition as a result, not as the state of a card. An example is "the queue
   exists and its consumer is enabled".

## A short answer with no question in this chat

The operator often answers a digest of another session, for example "1 yes, 2 fine, 3 ok?".
This session did not write the digest and does not see it.

1. Find the text that the numbers belong to before you act. Look in this order: the status
   issue, the earlier sessions of this project (`session_search`), the parked card that the
   digest names.
2. Match each number to its question. Ask only when no digest fits.
3. An answer to a question whose text the operator never saw is not an approval. "ok?" is not
   an approval either. Show the question in full, with your recommendation and what waits for
   it.
4. When you find no source and the answer has more than one reading, do only what is safe under
   every reading. State the readings with a recommendation, and ask which one holds. Change no
   automation, no run instruction and no card on a guess.
5. Record what was approved in the words of the operator, the conditions, and what was **not**
   answered. A session that reads only "approved" also applies the points beside it.

The approval of a merge has its own conditions (SKILL.md Stage C2 step 4b).

**A digest that you write states each open question in full.** Nobody can answer "four
questions come with the spec".

## A decision that changes the plan

A comment alone does not carry a decision through the loop. The checkers read the criteria, and
triage reads the issue bodies.

1. Before you record the decision, compare it with the earlier rulings of the operator and with
   the open issues. It can change the effect of an earlier approval. For example, a deploy
   trigger now reaches customers. Then put a hold comment on that issue, and ask one question
   with a recommendation.
2. Change the decision text in the issue body, and each acceptance criterion that the decision
   makes wrong. Otherwise the check passes work that follows the old decision. When you cannot
   write the body, use a comment
   ([criteria.md](criteria.md#when-the-body-cannot-be-written-back)). SKILL.md Stage C1 step 1c
   says what a change after a verdict needs.
3. Comment the decision, with the list of places that it changes, on the issue **and** on its
   open pull request. The sweep before the merge gate reads the pull request. An issue in flight
   also needs the card comment of
   [collaboration.md](collaboration.md#corrections-reach-work-in-flight).

   With `accepted: false`, post no comment
   ([collaboration.md](collaboration.md#an-answer-for-an-issue-that-is-not-accepted)).
4. When the decision drops an issue, close it with
   `forge.py close <n> --reason not-planned --body-file <file>`. In the same step, correct the
   checklist and the exit criteria of the epic, and each `Depends on #<n>` line. Move work that
   is left, such as spec text, to a named open issue.
5. When the operator asks for an issue for the roadmap, file it with `status:blocked`. Say in
   its body that nothing is built until the operator picks it. An unattended run builds what is
   `status:ready`, and triage unblocks an issue when its dependency closes.

## A review by a model that the operator names

1. Find the exact model and its provider. The operator uses a short name. Look at `secondCheck` and
   `designWorker` in `.issue-flow.hermes.json`, and at the profiles.
2. **When an unattended run is live, create no card and no checkout.** Give the review to that run as
   [an order to the PM run](#an-order-to-the-pm-run). Under the words of the operator, give the model, the
   provider, the commit, and what points 4 and 5 ask for. Say that the run makes the issues from the
   answer. The run then does points 3 to 6. Your part ends here.
3. **When no unattended run is live, or when you are that run, search and create in one command.** The
   search is the one of
   [Create a card only when none fits](#create-a-card-only-when-none-fits), and its points 1, 2 and 4 to
   8 hold here, too. Only the create is another one. `cards.py review-card` takes a model and no
   provider, so it cannot run a model of another vendor. Use the auditor, because it only reads. A
   planning profile has the rules of a room and no return contract. Write the brief first (points 4
   and 5).

   ```bash
   if ! cards=$(hermes kanban --board <slug> list) || ! issues=$(gh issue list --limit 30 --json number,title \
       --jq '.[] | select(.title | test("<subject words>"; "i")) | "issue #\(.number)"'); then
     echo "a list failed, and nothing is created"
   elif hit=$(printf '%s\n' "$cards" | grep -vE '^[^ ]+ t_[0-9a-f]+ +done ' | grep -iE '<subject words>'
              printf '%s' "$issues"); [ -n "$hit" ]; then
     echo "read these first: $hit"
   else
     git worktree add --detach .worktrees/audit-<name> <sha> &&
     hermes kanban --board <slug> create "<title>" --assignee if-auditor --skill issue-flow-auditor \
       --workspace dir:<absolute path of that worktree> --body-file <file> \
       --model <model> --provider <provider> --max-runtime 1h --json
   fi
   ```

   SKILL.md, *Promotion to live* point 2, says how to wait for the card, read it and remove the
   checkout.
4. For the review of a screen, give the paths of the pictures at each width
   ([criteria.md](criteria.md#pictures-of-a-page)).
   - Look at some of the pictures yourself first.
   - Name the views that have no picture.
   - Say who uses the page, and for what.
5. Write these points into the brief:
   - what is known or in work already, so that the review does not find it again;
   - which rules of the runbook the brief replaces;
   - how to use the types of the return contract.
6. Name the one session that makes the issues from the answer
   ([Create a card only when none fits](#create-a-card-only-when-none-fits), point 8). Name it in the
   hand-over, too. A finding on a file that a running issue changes waits for that issue.

## A technical solution that the operator proposes

An example is "can a local database make this page faster?". Answer the need, not only the proposal.

1. Measure before you agree, and before you file an issue.
   - Measure each call that the page waits for, a few times.
   - Measure the start of a process apart from its work.
2. Look for the data where it is already. A copy with a sync can go out of date. A direct read of the
   source cannot. Compare the result of the direct read with the present one, on real data. Do not call
   them the same before that.
3. Say plainly whether the proposal is needed. Give the two numbers. Name the part that you did not
   measure.
4. Write the measurements into the issue. For a new issue, search first
   ([Create a card only when none fits](#create-a-card-only-when-none-fits)). The solution can read the
   internal format of another program. Then the issue also demands a way back to the present path.

## A status question

1. Read the live state, not only the digest. The digest can be out of date. Read the text of an issue
   or a pull request only with `trusted_text.py` (SKILL.md, Stage A0 step 1). The live state is:
   - the open issues and pull requests;
   - the cards that are not done;
   - the last gate comment of each issue in work;
   - the last verdicts.
2. A checker card that is `done` is not a pass. Read its criteria before you name the result. Before you
   say that a check is missing, search all cards of the board for the number of the issue. A list of the
   newest cards leaves out the older ones.
3. Say first whether the operator has to do something. Then give these parts in this order:
   - what is finished;
   - what is in work, with the reason why it is not through;
   - what waits;
   - the machines;
   - the next decision of the operator.

   Write one plain line for each issue. Say what the issue does for the operator, not only its number.
4. Say where finished work is: on an integration branch, in dev, or in live. "Finished" alone reads as
   "installed".
5. Compare the next steps in the digest of the unattended run with what the operator approved. The run
   can plan another order.
   - The one thing that you write on the status issue is an order of the operator to that session. So
     quote the approval of the operator, as [An order to the PM run](#an-order-to-the-pm-run) says.
     When there is no approval to quote, ask first.
   - Tell the operator about it.
   - When no run is live, put the approval into the hand-over
     ([When that session is not live](#when-that-session-is-not-live), point 4).
   - Look again at the next status question. A comment is no proof that the run follows it.
6. When the operator asks why one pull request is still open, give three facts. They are its opening
   time, the result of its checks, and the one thing that it waits for.

## Nothing merges any more

Cards run and checks end, but no work reaches dev or live.

1. List the finished members that wait. Find the members that hold them. Count the check rounds of each
   holder.
2. Answer two questions for each holder:
   - Does the finished work need it?
   - Do the last findings do harm, or does a command only refuse while nothing changes?
3. Ask the operator one question, with a recommendation. These are the ways out:
   - Take a member that nothing depends on out of the batch (SKILL.md, the start of Stage C2).
   - Limit what blocks the holder. Four things still block: a wrong write, a wrong state on the screen,
     lost work, and a failure that looks like success. A rare refusal without a change goes into one
     follow-up issue. When a checker is not sure, the point still blocks.
4. The limit is a decision of the operator. SKILL.md Stage C1 step 1c has the cases in which you make a
   criterion narrower yourself.
5. After the yes, write the limit into each criterion that it changes, as
   [A decision that changes the plan](#a-decision-that-changes-the-plan) says. The checkers read the
   criteria and not the chat. SKILL.md Stage C1 step 1c says which checks then run. Each check must
   still be green on one commit.
   - **An unattended run is live:** start no check, and take no member out of the batch. The run does
     both. Write the way out that the operator chose as
     [an order to the PM run](#an-order-to-the-pm-run). For a limit, the order names each changed issue
     and says: run the checks of these issues again, as Stage C1 step 1c says.
   - **No unattended run is live:** do the way out yourself, and run the checks yourself.
6. Propose the whole order of the work up to the promotion to the operator. Name what does not go into
   it. After the yes, it goes into the same order to the PM run. When no run is live, it goes into the
   hand-over ([When that session is not live](#when-that-session-is-not-live), point 4). Promise the
   operator no result of the next check.

## Hand work to a role outside this board

Some work belongs to a role that this machine cannot reach. An example is an operator role on
another machine that runs the deploys. The route is a parked card on the board of **this
project**. That role reads the board and answers on the card. When the operator says "create a
task for <role>", create the card. Do not give the operator a text to carry over.

1. **Find the route before you say that there is none.** Read the run instructions for the
   prefixes and what each one is for. Then read some `done` cards with those prefixes. Their
   comments show who answered and how fast. When a card says "this machine cannot reach the
   board of <role>", the card itself is the route.
2. **Find which work is meant.** List the blocked cards and the issues that name the role. With
   one clear match, act. With more than one, ask one question that names each candidate and its
   state.
3. **Do not copy work that has a card into a second one.** When that card got no answer, create a
   card that only hands it over:
   - It names the existing card as the only work card.
   - It asks the role to read the body **and the comments**, because a later comment can change
     the order of the steps.
   - It says where to report.

   Comment on the existing card which card hands it over.
4. **Read the state again just before the create:** the head and the state of the pull request,
   its checks, the active runs. Put it into the body with the time of the read. Write the body
   for a reader with no other context.
5. **Create the card** as *Create a card only when none fits* says. It gets no assignee, so that
   no local worker takes it.
6. **In the reply,** give the card id, what comes back, and on which card. Say that `blocked` is
   the normal state of such a card. Say that nobody has taken it until an answer is on it.
7. **Give each actor its own card.** A role that can deploy but not merge stops at the first step
   of a combined card, and the deploy waits behind it. For a release, see
   [deploy.md](deploy.md#a-release-that-another-role-runs).
8. **Do not read silence as progress.** The role can have stopped, and the reason never reached
   this board. Compare with the time that earlier cards with this prefix needed. After that
   time, ask for the state with a hand-over card (point 3).
9. **When only the operator can start a step, put that first in the reply.** Give the exact text
   to send, where to send it, and what it starts. Name each write to live data. A "yes" in this
   chat does not start the step. Say that, and read the state again at the next message.
