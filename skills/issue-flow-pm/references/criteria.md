# How to write acceptance criteria

An independent checker judges each criterion. It has the branch and the numbered criteria of
its brief, and nothing else. It may not read the pull request, the comments or the rest of the
issue. A criterion that needs one of those can only be `unclear`, and that costs a round.

Read this list when you write the criteria of an issue. The PM reads each criterion against it
again before the first launch (SKILL.md, Stage B step 3).

1. **Each criterion can be judged from the branch alone.** What must be stated or measured has
   a place in the repository: a document, a comment, a test name. Before a criterion names a
   fixture, check that the tool can read that file. Look at its first bytes, or run the tool on it
   once.
   - Bad: The pull request states the measured response time.
   - Good: `docs/performance.md` states the response time of `GET /orders`, measured with
     10,000 orders.
2. **It stands alone.** It repeats the text or the number that it needs. It does not say
   "above", "below" or "as listed".
   - Bad: The form shows the error messages listed above.
   - Good: With an empty name, the form shows `Enter a name.`
3. **It names a behavior, not a technique.** A ruling is written into it as a fact.
   - Bad: The export uses a queue, unless the maintainer rules against it.
   - Good: `POST /exports` answers with status 202 before the export file exists.
4. **It says nothing about the conduct of the worker.** That goes into the limits of the brief.
   - Bad: The worker does not change the billing module.
   - Good: Write "Do not edit `src/billing/`" in the limits of the brief. The criterion is: An
     invoice of 100.00 with a discount of 10 % has the total 90.00, and a test asserts it.
5. **A limit has a number. A guard says what is permitted,** not a list of what is forbidden.
   - Bad: Large uploads are refused, and `.exe` and `.sh` files are not accepted.
   - Good: An upload over 5 MB gets status 413. Only `.png` and `.jpg` files are accepted, and
     every other file gets status 415.
6. **For a dependency or a security fix, one criterion names the built or deployed artifact.**
   The lockfile can be right while the image still holds the old version.
   - Bad: The lockfile has `openssl` 3.0.15.
   - Good: `openssl version` in the image that `docker build .` makes prints `3.0.15`.
7. **One acceptance section for each issue.** The number of criteria in the brief equals the
   number in the issue.
   - Bad: The issue has "Acceptance criteria" with four points and "Also required" with two.
     The brief has four criteria.
   - Good: The issue has one section "Acceptance criteria" with six points. The brief has the
     same six.
8. **Two issues that cannot pass without each other are one member.**
   - Bad: One issue adds the endpoint, and its criterion needs the page. A second issue adds the
     page, and its criterion needs the endpoint.
   - Good: One issue adds the endpoint and the page.
9. **One criterion says who can read a published result, and what is not in it.** This applies
   to an issue that pushes, publishes, uploads or sends something.
   - Bad: The hand-off copies the plan into each repository.
   - Good: The hand-off copies the plan only into private repositories. A public repository gets
     no file of the plan.
10. **A criterion on many texts names the cases of a table, or a rule that a script can count.**
    Without one of them, each check finds a new, rarer place, and the criterion has no end.
   - Bad: No two sentences of the manual contradict each other.
   - Good: The manual gives one next step for each of these cases: a refused card, an expired card,
     a lost card.
11. **A criterion is one line.** A list below it can get lost on the way into the check brief. When
    it needs a list, write the items into the line, or make a criterion of each item.
   - Bad: The export has these columns: (and three lines below it)
   - Good: The export has the columns `id`, `name` and `total`, in this order.
12. **A criterion on data that can change between two reads names its condition.** Examples are
    a list in pages, a search index and a copy. Without the condition, a check changes the data
    between the reads, and correct code fails.
   - Bad: `GET /messages` gives each message one time over all its pages.
   - Good: `GET /messages` gives each message one time over all its pages, for a folder that
     does not change between the first and the last page.
13. **A criterion on a place in a page compares two places in the same browser.** A number of
    pixels from one machine is wrong on a machine with other fonts.
   - Bad: The label begins 412 pixels from the left edge.
   - Good: The label and the title of its column have the same left edge, and a test reads
     both places in one browser.
14. **A criterion on several commands or cases names each one, and asks for a test of each.**
    Without the names, the tests cover some of them, and a check can miss the rest.
   - Bad: Each command that changes a route asks the gateway one time, and a test asserts it.
   - Good: `add`, `set`, `remove` and both halves of `transfer` ask the gateway one time, and
     one test for each of the five asserts it.

## An issue about a thing with states

A page, a job and a connection are things with states. Before the launch, such an issue has a table
of all its states:

- Each row names one state, and what the user sees or gets in it.
- One row is the state "the answer is not there".
- Each action has a row for its failure, and a row for a failure after that failure.

Put the table into the criterion that tests it, because the checker gets no other text of the issue.
When nobody has decided what a state shows, ask. That is a question of the product (SKILL.md, Stage A
step 4).

## Before the checks of a member

### A check of the whole package

A repository can have a scan or another check that reads the whole package. One word in one file can
change its result. A member can change it when the check reads a file that the member changes.

- Run the check at the head of each such member, in a detached worktree.
- Run it before the criteria checks of that member.
- When the result is worse than at the base, start no criteria check. Send the member back to its
  worker with the output, through `cards.py rework`. This is a repair round. When none is left, set
  `status:needs-feedback` and ask the operator.
- When the base has the same bad result, the base is red (SKILL.md, Stage C1 step 1c).
- A fix pull request has no criteria check. Run the check of the package before its merge.

**Without the check.** When the repository has no such check, go on with the criteria checks. When the
policy refuses the check, or it cannot run here, go on, too. Then write `Not run: <check>.` in a comment
on the tracking issue. The batch pull request gets it when it opens (SKILL.md, Stage C2 step 1). Without
a batch, write the line on the pull request of the issue.

When the batch pull request is open already, write the line into its body, too.

When a criterion demands the check, use
[A proof that cannot run here](#a-proof-that-cannot-run-here).

### Pictures of a page

The main work of a member can be how a screen looks. Give the checkers of such a member pictures of
the page.

- Before you start a browser, look for a verify card that runs (SKILL.md, Stage D). Only one agent
  drives a browser at a time.
- Make the pictures yourself, at the head that the checkers read. Use no picture of the worker.
- Make one picture for each width that a criterion names.
- Save the pictures outside the repository.
- Name each picture in each check brief, as an indented line under its criterion:
  `The PM made this picture of <page> at <sha>, <width> pixels wide: <absolute path>. Look at it.`

**Without a browser.** Write this line on the pull request of the member:
`Not seen: <page> at <width> pixels.` Then start the checks without pictures. For a criterion that
stays `unclear`, use [A proof that cannot run here](#a-proof-that-cannot-run-here).

## After a change of the issue

After each change of an issue, read all its criteria again, not only the changed one. A new
criterion can contradict an older one, and then no commit can pass.

**Write the condition of the rule into the criterion that tests it.** A criterion without the
condition is wider than its rule, and correct code fails it.

- The rule: A logged-in user gets the file. A guest gets status 401.
- Bad: `GET /report` answers with status 200.
- Good: `GET /report` answers with status 200 to a logged-in user, and with 401 to a guest.

## After a verdict

**Before a new check of the same commit, archive the card of the old check.** Until then,
`cards.py check` returns the old card.

**The criterion was not exact, and the behavior follows the rule of the issue.** The worker has
nothing to repair.

- Correct the text of the criterion in the issue body. When you cannot write the body, see
  [When the body cannot be written back](#when-the-body-cannot-be-written-back).
- Write the decision and its reason on the issue.
- When no other criterion of the verdict fails, check the same commit again with the new text. A
  verdict that met the stricter text stays. See SKILL.md, Stage C1 step 1c.
- When another criterion truly fails, that one goes back to the worker. The check of the new head
  then covers both.

**The checker could not run something.** An example is a script that its limits refuse.

- Run the same command yourself, in a detached worktree at the same commit. When the
  policy refuses the command to you, too, do not get the same result another way. The criterion then
  stays `unclear`. Go on with [A proof that cannot run here](#a-proof-that-cannot-run-here).
- Write the whole output and the exit code to a file outside the repository. Leave no line out.
- Name the file in the next check brief, as an indented line under its criterion:
  `The PM ran <command> at <sha>. The whole output is in <absolute path>. Say in the evidence that
  the PM ran it.`
- Add no opinion and no claim of the worker. The checker reads the output and gives the status.

**A note that asks for old data names the version that wrote it.** Only data of a version that was
released or ran in a deployment is old data. A record that only an unreleased version wrote is none,
and a checker that takes one finds a fault that nobody can meet.

## A proof that cannot run here

The policy refuses a command to you, too, or nothing here can run it. The criterion stays `unclear`.
Do not merge the member on it. Take the first of these three steps that fits.

**1. Another proof of the same demand can run here.** An example is a test with a local server in
place of a call to the live service. The other proof does nothing that the policy refused.

- When the branch does not have that proof and no round is left, go on with step 2 or 3.
- Write the other proof into the criterion.
- When the branch has that proof already, check the same commit again.
- When the branch does not have it, send the criterion back in a repair round.

**2. No other proof can come in: none exists, or no round is left.** The criterion is on security or on
data that can be lost. Never move such a criterion away. When the issue has no other criterion, take this
step, too: nothing would be left to merge. The member waits:

- [Park the step](#park-the-step-of-a-proof).
- Set `status:blocked` on the member, with a comment that names the step. Free the slot.
- When the result comes back, write it on the issue. Set `status:in-review`.
- Archive the card of each old check. Then check again, with the result in the brief.

**3. No other proof can come in: none exists, or no round is left.** The criterion is on something else.
The proof is an operator step with an issue of its own. Work in this order:

- Park the step as a card, as [the next section](#park-the-step-of-a-proof) says.
- Create an issue that holds only this criterion, with `status:blocked`. In the batch of an epic, link
  it to the epic. The batch does not wait for this issue, and the batch pull request does not close it.
- Write the number of the issue on the card, as a comment:
  `Write the result here. It belongs to issue #<m>.`
- Take the criterion out of the member. Its issue names the new one.
- Write `Not run: <step>, see #<m>.` in a comment on the tracking issue. The batch pull request gets it
  when it opens (SKILL.md, Stage C2 step 1). When the batch pull request is open already, write the line
  into its body, too. Without a batch, write the line on the pull request of the issue.
- Archive the card of each old check. Then check the rest of the member again at the same commit.
- With two checks, run both again. `cards.py merge` refuses two checks with a different number of
  criteria. So no old verdict stays here.

The demand stays open in the new issue, so this does not make the criterion narrower. The filing gate
does not bind that issue, and it does not count as `filed`.

When the result comes back, it decides the next step of the new issue:

- The result shows the demand: close the issue with `forge.py close <m> --body-file <file>`. The file
  holds the result. When it was the last open child of an epic, do Stage C2 step 6 for the epic.
- The result shows a fault: write the result on the issue. Then set `status:ready`. From then on, it is
  an issue like each other one.

### Park the step of a proof

This section holds with an operator, too. The parked text names the command, and the result that shows
the demand.

- **In a session that no card started,** park a card `OPS: <step>` (SKILL.md, *Unattended run* point 4).
  When an operator is at the keyboard, name the card in your reply, too.
- **In a session of a card,** you cannot park a second card
  ([headless-card.md](headless-card.md#what-hermes-permits-in-a-card)). Write the step in a comment on
  the issue that waits for the result. Name it in the result of your card, too. In step 3, create the
  issue first. Write no comment on a card.

## When a member comes back again

`cards.py rework` counts the returns of the member: each repair round is a return (SKILL.md, Stage C1
step 1c). A failed check is none when a new check of the same commit is enough. A conflict is none either.
A tier step and an escalation count as a round, too.

To read the number of rounds before you start the next one, run this command:

```bash
python3 ${HERMES_SKILL_DIR}/scripts/forge.py comments <n> --prefix "repair round " \
  --prefix "worker moved to the standard tier: " \
  --prefix "escalated: " --prefix "escalated to Opus: "
```

Count a comment only when its first line has the form `repair round <number> of <number>: `, or one
of the three other forms that `cards.py` counts: `escalated: `, `escalated to Opus: ` or
`worker moved to the standard tier: `. The command also prints a comment such as
`repair round 1 is over`, and that comment is no round.

- Each comment under `comments` that has such a form is one round. The next round has the number after it.
- The number in the newest comment `repair round <k> of <max>:` is too low when a tier step or an
  escalation came after it.
- For a fix worker, count only the comments with the line `branch: <its branch>`.

### The second return: an audit of one kind of fault

Before round 2, compare the new gap with the first one. The new gap can be of the same kind. An example is
one more state without a text. Then an audit of that kind runs before the repair:

- Make a checkout at the head of the member:
  `git worktree add --detach .worktrees/audit_<n> <head SHA>`.
- Write the brief of the `issue-flow-auditor` runbook. `repo` is that checkout, and `recentWork` is the
  member with its criteria.
- Its `conventions` are: `Report only faults of this kind: <kind>. Report each place.`
- Launch the card as in point 3 of [The audit of the parts](batching.md#the-audit-of-the-parts), with a
  `<slug>` of its own.
- Read the verdict with `cards.py verify-verdict --card <id>`.
- Remove the checkout with `git worktree remove .worktrees/audit_<n>`.
- Put each finding that breaks the failed criterion into the findings for the worker.
- Put each other finding through the filing gate.

SKILL.md Stage C1 decides which step comes next: a repair round, or the question to the operator.
The audit does not change that. When no repair follows, run no audit. This audit looks at one member,
and the audit of the parts looks between the members.

**Without an auditor card,** read the code for that kind of fault yourself. Then write the same list.

### The third return: a second issue that it needs

Look again for point 8 of the list above. Read the other open issues of the batch, and each issue that
the failed criterion touches. Can this issue pass only after a change of the other one, and the other
one only after a change of this one? Then make one member of the two, before round 3, and before you ask
the operator or set `status:blocked`:

- Create one new issue with the criteria of both. Its repair rounds and its escalation count from zero.
- Plan it as a new member of the batch, with an addendum to the cross-check (SKILL.md, Stage B step 4).
  The plan names both old branches and what to take from each.
- Stop the cards of the two old issues (SKILL.md, Stage A0 step 3). In a session of a card, leave these
  cards. Name them in the result.
- Close their pull requests.
- Close the two old issues with `forge.py close <n> --reason not-planned --body-file <file>`. The
  comment names the new issue.

The filing gate does not bind the new issue, and it does not count as `filed`. When there is no such
second issue, go on with the step that SKILL.md Stage C1 step 1c gives.

## When the body cannot be written back

`trusted_text.py --raw` prints no body of an author without write access. Never write such a body back.
Instead, write each changed criterion into a comment of its own on the issue:

- The first line is `Criterion <n> now reads:`. `<n>` is the number of the criterion in the issue.
- Below it comes the whole criterion, not only the change.
- A new criterion gets the next free number.
- For a criterion that moves away, the comment is `Criterion <n> is now issue #<m>.`

The newest comment on a number holds for the worker and for each check brief. This section wins over
each sentence that changes the body of an issue.

## When a criterion breaks a point

When a criterion breaks a point, change its form, and keep what it demands. When the repair
needs another demand, that is a question of the product. Ask it, and do not guess (SKILL.md,
Stage A step 4; with no operator, *Unattended run* point 4).
