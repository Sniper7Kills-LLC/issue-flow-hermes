# Answers of the operator, and work for another role (PM-facing)

Read the section that SKILL.md names at your step. With no operator, a question in this file
is parked and never asked (SKILL.md, *Unattended run* points 1 and 4).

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
   in the reply. The one thing that you write on the status issue is an order of the operator to
   that session. Write it as a new comment, in the words of the operator. Its first line is
   exactly `to the PM run:`.
3. Read the answer from the card, not from the message. The text in the message can be cut off.
4. Then read the state again: the head of the pull request, the last comments, the open cards.
   Your last look can be out of date.
5. Before each new card and before each new issue, follow the next section.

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
   makes wrong. When you cannot write the body, use a comment
   ([criteria.md](criteria.md#when-the-body-cannot-be-written-back)). Otherwise the check passes
   work that follows the old decision. SKILL.md Stage C1 step 1c says what a change after a verdict
   needs.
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
