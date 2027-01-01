---
name: project-review
description: "Use when asked to review the project. Files findings."
version: 0.1.0
license: MIT
metadata:
  hermes:
    tags: [issue-flow, project-review, qa, kanban, github, gitea]
---

# Project Review — use the app like a user, file what you find, fix nothing

This is the QA + documentation pass that follows building: exercise the project **as an
end user** in a **sandbox**, capture how it really behaves, and turn what you learn into
three deliverables:

1. **Tracker issues** — every bug, UX problem, gap, missing implementation, and code TODO
   found becomes an issue, filed **by the PM**, shaped for the issue-flow loop.
2. **A user manual** — per-flow walkthrough pages with screenshots, from the explorers'
   real sessions, landed via a docs PR.
3. **E2E smoke tests** — run the existing suite against the sandbox, or create one
   codifying the explored happy paths, landed in the same PR.

**The prime directive: find, never fix.** No product code changes happen during a
review — not by you, not by any sub-agent. Docs, screenshots, and tests are the only
things written. Fixing is issue-flow's job, and handing the new backlog to issue-flow is
how a review ends.

## Two roles

- **PM (the main thread).** Orchestrates: preps the sandbox, scopes the review, fans out
  reviewers, **gathers every report, dedups, and files all issues itself**, lands the
  deliverables PR, reports, and hands off to issue-flow. The PM never explores inline
  and never lets a sub-agent file issues.
- **Review cards (Kanban cards, self-contained briefs).** `issue-flow-explorer` (profile
  `if-explorer`) walks one flow as a user through the Hermes `browser` toolset;
  `issue-flow-auditor` (profile `if-auditor`) sweeps the code read-only;
  `issue-flow-scribe` (profile `if-scribe`) writes the manual + E2E tests. All are
  decision-free and **none of them files issues or fixes anything**. Each role runs at
  the `standard` tier, the tier its upstream agent definition fixed. Pass `--tier standard`.
  A card returns its verdict JSON as the `metadata` of its `kanban_complete` call.

**Launching a review card.** This covers every review card in this skill: the Phase 2
explorers and auditor, and the Phase 4 scribe. The PM is this chat session, on the `if-pm`
profile. Write the brief to a file first, with the fields that the role's runbook lists.
Keep it under 8192 characters, because Hermes cuts a longer card body in a large card context (more than 100,000
characters). Then launch
the card:

`python3 ${HERMES_SKILL_DIR}/../issue-flow-pm/scripts/cards.py review-card --role <auditor|explorer|scribe> --run <RUN_ID> --brief-file <file> --tier standard [--flow <flow-slug>] [--base <ref>] [--round <k>]`

The command takes `--run <RUN_ID>`, `--brief-file <file>`, `--tier standard`, `--flow
<flow-slug>` (required for an explorer), `--base <ref>` (required for a scribe), and
`--round <k>` for a scribe re-run (default 1). It prints one JSON line with `card`, `role`,
`run`, `flow`, `worktree`, `branch`, `base`, `baseSha` and `model`. Exit codes: 0 done; 1
error (nothing is written); 4 another browser card (`if-explorer` or `if-verifier`) is
ready or running on this board: an explorer waits and tries again later. A rerun of the
same call returns the same card. Do not compose the `hermes kanban create` call by hand.
The scripts of the `issue-flow-pm` skill are in
`${HERMES_SKILL_DIR}/../issue-flow-pm/scripts/`.

A card that `cards.py` creates does not wake this session. Wait for it with
`cards.py wait --card <id>`, as the `issue-flow-pm` skill says (Stage C, *Reading a worker
notification*): that is how you learn that a card is `done`. Then run
`cards.py verify-verdict --card <id>` (exit 2: the card is not `done` yet). It prints the
`metadata` of the card's last run, whatever the role: that is the verdict JSON. When a
verdict names a `verdictFile`, read that file for the full report. A card that ends with no
verdict: archive it (`hermes kanban --board <slug> archive <card>`) and launch the same
card once more. When the error of the card has `Gateway draining`, do what *Reading a worker
notification* of the skill `issue-flow-pm` says in place of that. A second run with no verdict is
`partial` for that flow or role, and goes in the digest. Where this file says *a child*, it means a
`delegate_task` child.

This skill runs on **GitHub or Gitea**. All tracker interaction goes through the forge's
CLI — `gh` or `tea` — falling back to that forge's MCP server when the CLI is
unavailable. Every command is named as an abstract operation and resolved in
[../../references/forge.md](../../references/forge.md). Never hardcode `gh`. In an installed copy of this skill, read the shared references at
`${HERMES_SKILL_DIR}/references/<name>`.

**Every issue you file is Simplified Technical English** — the standard is
[`../../references/ste.md`](../../references/ste.md), and a planned project carries it at
`.claude/rules/ste.md` with its vocabulary in `docs/specs/spec.md` § Terms. You are
turning a sub-agent's report into a work item, so the split matters: **write** the title,
the context and the "what to build" in STE; **quote verbatim** the reproduction steps,
the expected-vs-actual, the console and server-log excerpts, the `path:line` references,
and any acceptance criterion the finding contradicts. Evidence you reword is evidence you
have damaged.

---

# Phase 0 — Preflight

**Another owner.** When `.issue-flow.hermes.local.json` names an `owner` other than `local`,
say that the project runs on that machine, and stop.

1. **Repo check.** Same as issue-flow: `git rev-parse --is-inside-work-tree`,
   `forge.repo.view`, `forge.auth.check`. Detect the remote name and the dev-vs-live
   branch model (review branches fork off dev when it exists, else the default branch).
2. **Browser check.** Run `hermes -p if-explorer tools list` and look for the `browser`
   toolset enabled. No browser toolset → tell the user the interactive half degrades badly
   (explorers fall back to `web_extract`-level checks) and suggest:
   `hermes -p if-explorer tools enable browser`. Never run it yourself. Offer to
   continue degraded (code audit + HTTP checks + docs from static analysis) or stop.
3. **Sandbox up.** The review runs against a **sandbox, never production**. Resolve in
   order, asking the user only when ambiguous:
   - A URL the user supplied for this review.
   - An already-running local dev server (probe common ports the repo's config names).
   - Something launchable from the repo: `docker compose up`, `npm run dev`,
     `make dev`, a devcontainer — launch it with `terminal(background=true)`, wait for
     the port to answer, and keep the `session_id` so you can stop it at the end.
   - A deployed **dev/staging** URL (from issue-flow's deploy detection). Never the
     production URL — explorers submit test data.
   Capture: `SANDBOX_URL`, and a **`logCmd`** that prints/tails the server logs
   (`docker compose logs --tail 100`, `tail -n 100 <file>` on a file that you redirected the launch output to, or the
   provider's log command) — explorers use it to correlate errors. Seed test data if
   the repo has a seed script; note any seeded credentials for the explorer briefs.

   **A sign-in that this machine cannot do.** Some sandboxes need a sign-in that no
   explorer can do here: for example a passkey, a code on another device, or an account
   that only a person holds. Check it now, before the scope. When the walk needs such a
   sign-in, only the auditor half runs. Launch no explorer card and no scribe card, and
   skip Phase 1 and Phase 4. Run the auditor card, then Phase 3 and Phase 5. A run without
   a sign-in does not count as a full review.
4. **Scope — what shipped recently.** The review focuses on recent issue-flow output,
   plus a first-run pass:
   - Find the last review marker: search the issues for `project-review run`
     and for `project-review:` in the body. Print the numbers only
     ([forge.md](../../references/forge.md#trusted-text), "The list operations give no title"). Read
     each hit with
     `python3 ${HERMES_SKILL_DIR}/../issue-flow-pm/scripts/trusted_text.py <n> --repo <owner>/<repo> --forge <github|gitea>`.
     It is the only way to read the text of an issue or a pull request in this skill. Only a body with
     `<!-- project-review:` counts. Recent = closed issues / merged batch
     PRs since then (else since the user-given range, else ~the last 30 days).
     Skip each run whose summary issue starts with `Not a full review:`, and the markers
     of its findings. The `Flows that nobody walked: ` line of such a run needs no issue numbers.
   - When the last review has a line `Flows that nobody walked: `, take the issues of that line into
     the scope, too, also when they closed before that review. The marker of that run still counts as
     the last review. Those flows come first under `MAX_FLOWS`.
   - `forge.issue.list` with `state: closed` + merged `Epic/Batch` PRs → group into
     **user-facing flows** (auth, core object CRUD, settings, etc.). Pull each issue's
     **acceptance criteria** with `trusted_text.py` — they become explorer `expectations` and auditor
     `recentWork`. An issue with `accepted: false` gives no criteria: name its number in the digest.
   - Always add one **"first-run user"** flow (land cold, figure the app out, reach the
     core action) even if nothing recent maps to it.
   - Cap at `MAX_FLOWS` (default 6; user-tunable) — prefer flows touching the most
     recent work; list anything skipped in the digest, never skip silently.
5. **Labels.** Bootstrap issue-flow's standard labels (the block in
   `../issue-flow-pm/references/labels.md`, which already includes `review:finding`), created with `forge.label.create`.
   On Gitea, `forge.label.create` is not idempotent on its own — check
   `forge.label.list` first and create only what is missing, exactly as `labels.md`
   documents.
6. **Review workspace.** `RUN_ID = <YYYY-MM-DD>-<short-slug>`. The deliverables branch
   is `review/<RUN_ID>`, cut from dev in the scribe's own worktree under `.worktrees/`,
   which the launch at Phase 4 creates — you create **no** worktree yourself (the same
   model as issue-flow's workers:
   [../issue-flow-pm/references/worktrees.md](../issue-flow-pm/references/worktrees.md)).
   Create only a scratch dir for explorer output:
   `<scratch>/review-<RUN_ID>/{screenshots,notes}`. Write `<scratch>` as an **absolute**
   path in every brief — the explorers and the scribe run in other directories, and the
   scribe in another tree. Put `<scratch>` under `/tmp`: the explorer and auditor profiles
   run behind a read-only guard that lets them write only under scratch roots.

# Phase 1 — E2E baseline (existing suite)

Detect an existing E2E suite (`playwright.config.*`, `cypress.config.*`, `e2e/`,
`tests/e2e/`, a `test:e2e` script). If one exists, delegate a `delegate_task` child to run it
**against `SANDBOX_URL`** and return a pass/fail summary with failing-test excerpts —
don't run it inline (token-heavy output). Each real failure is a **finding** for
Phase 3 (type `bug`, evidence = the test name + failure excerpt). If none exists, note
it — the review-scribe creates one in Phase 4.

# Phase 2 — Fan out the reviewers

**The browser is a singleton.** The Hermes `browser` toolset is one shared browser
session — every agent's `browser_exec` calls hit the same tabs. Whether two profiles get
separate browsers is not verified, so treat it as shared. Two browser-driving agents in
flight at once stomp each other's navigation and screenshots.
Therefore: **ux-explorers run strictly one at a time, sequentially** — launch the next
only after the previous one's verdict returns. Before each launch, check that no
browser card is in `ready` or `running` on any board of this machine (an explorer or a
verify card): `hermes kanban boards list` names the boards, and
`hermes kanban --board <board> list --json --assignee if-explorer` and
`... --assignee if-verifier` list the cards of one board. One is in flight → launch
nothing now, and check again at your next turn. Parallelism comes from everything that
*doesn't* touch the browser: while an explorer runs, the code-auditor sweeps, the PM
dedups/files issues from already-returned verdicts, and the E2E baseline child (which
uses the repo's own Playwright install, not the `browser` toolset) can run.

- **One `issue-flow-explorer` card per flow** from Phase 0 scope — **sequential, one in
  flight at any moment**. Brief per flow:
  ```
  url:           <SANDBOX_URL>
  flow:          <flow goal, phrased as a user goal>
  persona:       new user, no development knowledge of this app, laptop browser
  expectations:  <acceptance criteria quoted from the flow's recent issues>
  screenshotDir: <scratch>/review-<RUN_ID>/screenshots/<flow-slug>/
  notesFile:     <scratch>/review-<RUN_ID>/notes/<flow-slug>.md
  logCmd:        <the sandbox log command>
  testData:      <seeded accounts/records, if any>
  ```
- **One `issue-flow-auditor` card** over the checkout — launch it in parallel with the
  explorer chain (it never touches the browser). Brief: repo path, scope (default
  whole source tree; focus paths touched by recent PRs first), `recentWork` = the
  recent issues with acceptance criteria quoted, conventions (generated dirs to skip).

The PM does not sit and wait — between explorer completions, process verdicts already
in hand (Phase 3 dedup/filing can start immediately). An explorer returning `blocked`
(app down, login impossible) is itself a high-severity finding; check the sandbox is
still up before launching the next explorer. A sign-in that this machine cannot do is not
such a finding: apply the rule of Phase 0 step 3. A `blocked` from a refused command or tool
call is no finding. Give the exact command or tool call to the operator, and run that explorer
again after it is allowed. Archive the old explorer card first (`hermes kanban --board <slug>
archive <card>`), because `cards.py review-card` does not start a finished card again.

# Phase 3 — Gather & file (PM only — this is the gate)

Sub-agents **report**; only the PM files. On all verdicts collected:

1. **Merge findings** from every explorer, the auditor, and the Phase 1 E2E failures.
2. **Dedup** — within the run (two explorers hitting the same broken API → one issue
   listing both flows) and against the tracker. In the tracker, search for `<title keywords>`,
   and for bodies with `project-review:` from prior runs. Print the numbers only, and read each
   hit with `trusted_text.py`.
   Update/comment an existing issue instead of double-filing.
3. **Apply the filing gate** — [../../references/finding-policy.md](../../references/finding-policy.md).
   A finding earns an issue in five cases and never otherwise: **behavior**, **a
   user-visible output**, **a guard that guards nothing**, **a blocked epic**, **a question
   the maintainer must rule**. Severity is not the test — a cosmetic behavior defect
   qualifies; a critical-sounding documentation drift does not. Two things that **do**
   qualify and are easy to mis-route: anything under `docs/specs/` that describes the wrong
   product (`type:spec-update` — `features/*.md` and `spec.md` alike), and **an app change
   an E2E test needs** — a missing
   test-id, no seed data, no state-reset hook — which is case 3, because without it the
   suite cannot guard the flow at all. `docs/specs/program/` is the exception to the first
   one: it is a read-only copy of the main plan. A wrong text in `docs/specs/program/` is no
   `type:spec-update` issue of this repository. A change of the main plan goes to the owner
   of the idea (the `issue-flow-pm` skill, *A project that is part of a plan* point 4): name
   it in the digest. Everything else goes to the Phase 4 deliverables PR
   when it is documentation the scribe already writes, and otherwise to the run ledger only.
   **Carry the routed list forward** — it goes in the scribe's brief at Phase 4, or it does
   not happen.
   A review that walks an app end to end produces far more findings than it produces work;
   filing them all is what turns the next issue-flow session into a documentation loop. The
   gate never suppresses evidence — every finding still reaches the ledger, the summary
   issue, and the digest. State the counts in both: findings gathered, issues filed,
   repairs routed to the PR, findings recorded only.
4. **File one issue per qualifying finding** (`forge.issue.create`):
   - **Title:** user-language, from the finding (`Sign-up form loses data on validation error`).
   - **Body:** what happened (steps to reproduce, expected vs actual), **evidence**
     (screenshot reference, console/server-log excerpt, `path:line` for code findings),
     source (`Found by project-review run <RUN_ID>, flow: <flow>` / `code audit`),
     related issue links (`Relates to #<n>` for acceptance-criteria gaps — the shipped
     issue it contradicts), and the marker `<!-- project-review:<RUN_ID> -->`.
   - **Labels:** `review:finding` + `status:ready` when clear and actionable;
     `status:needs-feedback` (+ the question as a comment) when it needs a product
     decision (e.g. "is this flow supposed to exist?"). High-severity breakage of a
     core flow → add `priority:high`. A sprawling UX overhaul → file as `type:epic`
     with the findings as its checklist, and let issue-flow decompose it.
   - Screenshots referenced in issue bodies must be durable: they land in the docs PR
     (Phase 4) — link the repo path the manual will use. Neither `gh` nor `tea` can
     upload an image from the CLI, so until that PR merges the issue stands on its
     quoted evidence: paste the console/server-log excerpt inline, name the scratch
     screenshot path, and say the image lands with the docs PR.
5. Keep a run ledger (finding → issue # / PR / recorded-only) for the digest and the summary issue.

# Phase 4 — Deliverables PR (manual + E2E tests)

1. Launch **`issue-flow-scribe`** (see *Launching a review card*). The launch gives it its
   own worktree under `.worktrees/`, on the branch `review/<RUN_ID>`, cut from `base`; the
   scribe checks the branch itself. Brief: branch `review/<RUN_ID>`, `base:
   <remote>/<dev>` (a re-run for a CI failure passes `<remote>/review/<RUN_ID>` instead,
   once the branch is pushed), `remote`, the explorers' `walkthrough` files, `screenshotDir` =
   `<scratch>/review-<RUN_ID>/screenshots/` (the **root** — it holds one `<flow-slug>/`
   subdir per flow, and those subdirs are preserved in the manual so identically
   numbered screenshots from different flows can't overwrite each other), flow outcomes,
   the Phase 1 E2E detection (`framework/dir/runCmd`), `SANDBOX_URL`, `manualDir`
   (default `docs/manual`), repo conventions, and **`steRule:`** — the path to the
   project's `.claude/rules/ste.md` if it has one, else the absolute path of
   `../../references/ste.md` — so the manual is written to the same standard as the spec —
   and **`routedRepairs:`**, the Phase 3 list of documentation findings routed to this PR
   (each one: file, what is wrong, what it should say). The scribe repairs those in the
   same PR. Omit the list and the ledger claims work nobody did.
2. On its verdict (`cards.py verify-verdict --card <id>`; the scribe's worktree stays,
   because Hermes keeps one that holds unpushed commits) — check `notesForPM` (app changes a test needs — e.g. missing
   test-ids — go through the filing gate like any other finding; a missing test-id that
   blocks a test is a dead guard and earns an issue, marker included, not a fix), then push the
   branch from your own checkout (`git push -u <remote> review/<RUN_ID>` — branch refs are
   shared across worktrees, so you need not enter the scribe's) and open **one PR
   `review/<RUN_ID>` → dev**: title
   `Project review <RUN_ID>: user manual + E2E smoke tests`, body listing manual pages,
   tests added, the test-run result, **the routed repairs and where each landed** (read them
   from the scribe's `repairsMade`), and the filed-issue ledger. A repair the scribe reports
   unmade is stated as unmade with its reason, never dropped from the list. Docs + tests only —
   this PR is standalone, so **CI runs normally** on it.
3. Gate it like any PM merge — which includes the project's merge authority. Read
   `prAuthority` from `.issue-flow.json` when it exists: a PR into dev takes the
   batch-PR column (`../issue-flow-pm/references/session-config.md`), so under the default
   `batch-review` and stricter, request a **human approving review** and do not merge
   without it. Before the merge, look for an open pull request from dev to live and its hold.
   While dev is on hold, do not merge into dev (`../issue-flow-pm/SKILL.md`, Stage C2 step 5).
   Then: CI green, threads resolved → merge. Without CI, and when CI never ran, the local gate of
   Stage C2 step 3 there takes the place of CI. CI failure caused by the new
   tests → send it back to a scribe re-run, then **push again** and wait for CI on the new
   head. A scribe card ends `done` and takes no message, so a re-run is a new scribe card
   (`--round <k+1>`) with `base: <remote>/review/<RUN_ID>`, launched once the branch is
   pushed — but first remove the old scribe's tree, which still has `review/<RUN_ID>`
   checked out and would make the new card's worktree fail (`already used by worktree`):
   find it by branch with `git worktree list --porcelain` and remove it with
   `git worktree remove -f -f`.
   **Never patch product code to make a review test pass.**

# Phase 5 — Report & hand off to issue-flow

**A run without a sign-in** (Phase 0 step 3). The first lines of the summary issue and of
the digest are:

`Not a full review: this machine cannot do the sign-in. Only the code audit ran.`
`Flows that nobody walked: <flow>, <flow>.`

Name each flow of the scope in the second line. The next run must not take this run as the
last review: Phase 0 step 4 skips a run whose summary issue starts with the first line. No
deliverables PR exists, so list each routed repair as recorded only.

**A flow that a refused command stopped.** When a flow of the scope has no walk at the end of
the run because of a refused command or tool call, the body of the summary issue has this line,
below the outcomes:

`Flows that nobody walked: <flow> (#<issue>, #<issue>); <flow> (#<issue>).`

It names the issues of each flow. Below it stands the exact refused command or tool call. A value
that is a secret is written as `<secret>`. The digest has both, too.

1. **Review summary issue.** Create (or update) an issue titled
   `Project review <RUN_ID>`, labeled **`review:finding` only**. Do **not** label it
   `flow:status` — that label means "an operator's live issue-flow session", and
   issue-flow's co-operator check (`references/collaboration.md`) would read this record
   as another person running the loop.
   Body (bookkeeping, not a work item): sandbox used, flows walked with the outcome of
   each, findings filed as a table (issue # / severity / type), findings routed to the
   deliverables PR or recorded only (one line each, so nothing the run found is lost),
   the manual + E2E PR link, and anything skipped (flow cap, degraded browser).
   Marker `<!-- project-review:<RUN_ID> -->` — the next run scopes from it.
   Close it once the handoff decision is made.
2. **Terminal digest** (≤10 lines): flows walked, findings gathered, issues filed by
   severity, repairs routed to the PR, findings recorded only, PR link, skipped items,
   open questions.
3. **Hand off.** The review ends by pointing issue-flow at the new backlog. Ask
   (`clarify`): **launch the `issue-flow-pm` skill now** to work the filed findings, or
   stop here with the backlog triaged and ready? If the user already told you up front
   to "review then fix", skip the ask and load the `issue-flow-pm` skill
   directly — the findings are labeled `status:ready`/`status:needs-feedback`, so its
   Stage A triage picks them straight up.
4. **Teardown.** Stop any sandbox you launched (`process_manage`, by its `session_id`).
   Remove the scribe's worktree when the PR
   merges, and also when the review ends without a merge (a human review still pending,
   an abandoned run) — the branch is pushed, so the tree holds nothing the remote lacks.
   Find it by its branch, not by a remembered path (a restart loses your notes):
   the `git worktree list --porcelain` entry on `refs/heads/review/<RUN_ID>`. Remove it
   with `git worktree remove -f -f <path>` (a lock can outlive its card), then
   `git worktree prune`. Hermes makes no harness branch, so there is none to delete.

---

# Hard rules

- **Find, never fix.** No product code changes during a review — by the PM or any
  sub-agent. The only writes are screenshots, walkthrough notes, manual pages, E2E
  tests, and tracker issues/comments. A broken sandbox or failing flow is a finding,
  not a repair task.
- **One browser-driving agent at a time.** The `browser` toolset is a single shared session;
  ux-explorers run sequentially, and no other browser user (e.g. a deploy-verifier)
  may be in flight while one runs. Parallelize only non-browser work (code-auditor,
  E2E via the repo's own runner, PM filing).
- **Only the PM files issues.** Explorers, the auditor, the scribe, and any fallback
  children report findings; the PM dedups and creates every issue. One finding, one
  issue, with evidence and the `<!-- project-review:<RUN_ID> -->` marker.
- **User viewpoint is the standard.** Explorers are briefed as non-developers judging
  what they can see and do; "works if you know the trick" is a UX finding. Logs and
  code are for *evidence*, never for excusing behavior a user would call broken.
- **Sandbox only.** Never explore production, never real credentials, never real
  personal data; test data is clearly fake. Destructive admin actions stop the flow
  (`partial`) rather than run.
- **Every finding is evidenced** — screenshot, console/log excerpt, or `path:line`.
  No evidence, no issue.
- **Issues and manual pages are STE** (`references/ste.md`). Titles and your own prose
  are written to the standard; steps, excerpts, paths and quoted criteria stay verbatim.
- **Deliverables land via PR** (docs + tests → one standalone CI-run PR to dev),
  through the normal merge gate. Never push directly to dev/live; never merge red.
  The *Hard rules* of the PM skill have the one exception, for a CI that never ran.
- **Caps are loud.** Flow cap, degraded browser, skipped areas — always in the digest
  and summary issue, never silent.
- **The review ends with the handoff** — confirm (or, if pre-authorized, launch)
  issue-flow on the new findings. Filed-but-forgotten defeats the loop.
