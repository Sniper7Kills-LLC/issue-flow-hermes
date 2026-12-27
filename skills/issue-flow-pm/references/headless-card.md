# When the PM itself runs as a card (PM-facing)

Hermes can start a PM session for a Kanban card. Call `kanban_show` without an id. It shows the
card of this session. In a chat session it shows no card, and then only the last section of this
file applies.

*Unattended run* of SKILL.md holds for a session of a card, too. The body of the card is the task.
It is not a run instruction. It confirms no configuration, and it gives no right to decide a point
of kind A.

## The board refuses the PM loop

Hermes lets a card change only itself. In the terminal of a card, it refuses each `hermes kanban`
command that writes to the board. `hermes kanban list` is refused, too, because it also makes
cards ready. `hermes kanban show` works.

1. **Do not run the loop in a card.** Launch, check, rework, merge and complete no other card.
   Do not try it with `cards.py`: `cards.py wait` cannot read the board, and `cards.py merge` would
   merge the pull request and then fail to complete its card.
2. **Do not reach the same result another way.** Do not make the cards of the loop with
   `kanban_create`, and do not read the database file of the board. A card made by hand does not
   have what `cards.py launch` adds: the worktree from the right base, and the trace on the forge.
3. **Do what the card asks and Hermes permits.** Read the code and the tracker, run the suite, and
   write comments and labels on the forge. `kanban_show` with an id reads one other card.
   `kanban_comment` adds a comment to it.
4. **Hand the rest over.** When the task needs the loop, name in the result which cards to launch or
   to send back. A PM session that no card started does that.
5. **Put a question into the reason of `kanban_block`,** and on its issue with
   `status:needs-feedback`. A session of a card cannot park a second card, because `kanban_create`
   always needs an assignee.

## A merge that the card asks for

By default, Hermes refuses some writes in a session that no person started: `gh pr merge`, a write
with `gh api`, a release, and a push to `main` or `master`. A comment, a label and a push to
another branch are permitted.

When the card asks for a merge:

1. Finish each gate that needs no other card. Post the results on the pull request.
2. Set `status:awaiting-review` on the issue.
3. Give the exact merge command to the operator, in a comment on the issue and in the summary of
   the card. It names the head that was tested (SKILL.md Stage C2 step 5).
4. Do not try the merge again, and do not try it another way.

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
