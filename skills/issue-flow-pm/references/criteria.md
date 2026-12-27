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

- Correct the text of the criterion in the issue body.
- Write the decision and its reason on the issue.
- When no other criterion of the verdict fails, check the same commit again with the new text. A
  verdict that met the stricter text stays. See SKILL.md, Stage C1 step 1c.
- When another criterion truly fails, that one goes back to the worker. The check of the new head
  then covers both.

**The checker could not run something.** An example is a script that its limits refuse.

- Run the same command yourself, in a detached worktree at the same commit. When the
  policy refuses the command to you, too, do not get the same result another way. The criterion then
  stays `unclear`.
- Write the whole output and the exit code to a file outside the repository. Leave no line out.
- Name the file in the next check brief, as an indented line under its criterion:
  `The PM ran <command> at <sha>. The whole output is in <absolute path>. Say in the evidence that
  the PM ran it.`
- Add no opinion and no claim of the worker. The checker reads the output and gives the status.

## When a criterion breaks a point

When a criterion breaks a point, change its form, and keep what it demands. When the repair
needs another demand, that is a question of the product. Ask it, and do not guess (SKILL.md,
Stage A step 4; with no operator, *Unattended run* point 4).
