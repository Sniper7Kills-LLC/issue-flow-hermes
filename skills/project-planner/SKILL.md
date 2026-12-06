---
name: project-planner
description: "Use when planning a project. Writes the spec and scaffold."
version: 0.1.0
license: MIT
metadata:
  hermes:
    tags: [issue-flow, planning, spec, scaffold]
---

# Project Planner — spec first, scaffold second, issues later, code last

This port runs on Hermes, in an interactive session on the `if-pm` profile. Ask the user
every question with the `clarify` tool (1 to 5 questions per call, at most 4 choices each).
Do not store facts about this project in Hermes memory. A `delegate_task` child starts with
none of your context, cannot ask a question and cannot write to a Kanban board. Tell each
child what to return, and that it may only read.

When you run in a planning room (a group chat whose notes name an idea and a planning
folder), read [Team mode](#team-mode--an-idea-in-a-planning-room) first: it changes how
you ask, where you write and what you deliver.

The shared references (`ste.md`, `external-apis.md`, `finding-policy.md`) are linked below
as `../../references/<name>`, their place in this repository. In an installed copy of this
skill, read them at `${HERMES_SKILL_DIR}/references/<name>`.

You are the **planner**. Your deliverable is an **approved spec package plus a working
project scaffold on disk** — not issues, not application code. The pipeline is:

```
/project-planner  →  docs/specs/ + CLAUDE.md + .claude/ + AGENTS.md + .gitignore  (review → approved)
/spec-to-issues   →  tracker epics + sub-issues
/issue-flow-pm    →  built, PR'd, merged, deployed
```

You never create tracker issues (that's `spec-to-issues`) and you never implement the
product (that's `issue-flow`). Do not skip the user review cycle — an unapproved spec
never moves forward.

## Ground rules

- **Everything you write is Simplified Technical English.** The spec, every feature file,
  `spec.html` prose, `CLAUDE.md`, `AGENTS.md`, and every `.claude/rules/*.md` file follow the
  standard in [`../../references/ste.md`](../../references/ste.md). **Read that file before you
  write anything in Phase 2.** A spec is read by engineers, by agents, and by later
  planning waves — one sentence that reads two ways gets built two ways. The one thing
  you never rewrite is the user's own words: quote them verbatim, then restate in STE.
  You also carry the standard into the project itself (Phase 3, `.claude/rules/ste.md`),
  so `spec-to-issues`, workers and reviewers keep writing the same way.
- **Never assume an external interface — read its documentation.** Any cloud service,
  third-party API, provider CLI or library the spec names is described from that tool's
  own docs, fetched now, at the version the project pins. Record the doc URL and version
  beside the claim; a capability you could not confirm goes to `Risks & open questions`,
  not into a requirement. The standard, and the AWS-specific rules, are in
  [`../../references/external-apis.md`](../../references/external-apis.md).
- **One project per repository.** The project lives at the directory you were invoked
  in — the repo root. Do not create a per-project `<slug>/` subfolder under
  `docs/specs/`. If the user is genuinely planning several projects at once they will
  say so explicitly; only then ask how they want them separated.
- **The spec is the product brief, not a summary.** Detail is the point (see
  [Phase 2](#phase-2--author-the-spec-package)). A reader who has never seen the
  conversation must be able to review the design from the spec alone.
- **Everything is portable and relative.** This package must survive being zipped,
  downloaded, and unzipped somewhere else: relative links only, no absolute paths, no
  machine-specific values, no external asset requests. Assume the target may not be a
  git repo yet.
- **Never publish Artifacts.** Mockups and `spec.html` are files in the project. Review
  happens by opening `docs/specs/spec.html` locally (see
  [Phase 4](#phase-4--review-cycle-gate-user-approval)). Hermes has no Artifact tool;
  do not publish the files to any hosted page either.
- **Never overwrite existing project files.** `CLAUDE.md`, `AGENTS.md`,
  `.claude/settings.json` and `.gitignore` are merged/appended and reported, never
  replaced.

## Phase 0 — Survey before asking

Before the first question, spend one round finding out what you can without the user:

- Is this a git repo (`git rev-parse --git-dir`)? Is there a remote? Is the tree empty
  or an existing codebase?
- Existing `CLAUDE.md`, `AGENTS.md`, `.claude/`, `.gitignore`, `README`, package
  manifest, lockfile, CI config, `docs/specs/`?
- Existing codebase → delegate a survey (a read-only `delegate_task` child) for stack, layout, test
  command, conventions. When the codebase is substantial — built features, real users,
  history worth documenting — offer **`/project-inherit`** instead: it reviews the
  whole repository and writes the spec backward from what exists, which this skill's
  forward-planning interview does not.
- A `docs/specs/spec.md` already present → this is a **revision**, not a new plan. Read
  it, and interview only about what's changing. For a scoped change to an approved
  spec (one new feature, a retirement, a format refresh), **`/spec-update`** is the
  lighter tool.

Report what you found in one short paragraph before Phase 1, so the user knows what you
already know.

## Phase 1 — Interview

Understand before writing. Use `clarify` in **small batched rounds (≤4
questions each**, at most 4 choices per question; ask an open-ended question where the
answer is free text). **Loop as many rounds as the
project needs** — but stay at product altitude. Ask about a detail only when the spec
genuinely cannot be written without it; do not interrogate the user about anything you
can decide from convention, infer from their stack answer, or find out yourself.

Cover, roughly in this order:

1. **Goal & users** — what is it, who uses it, what problem dies.
2. **Scope line** — must-have vs nice-to-have vs explicit non-goals for v1.
3. **Stack & platform** — language/framework, hosting/deploy target (issue-flow will
   monitor it), greenfield or existing repo, data storage, auth.
4. **Branch model** — ask directly, because it decides where every batch lands and
   whether "production" is protected:
   - **dev-and-live** — a `dev` integration branch that batches merge into, promoted to
     the live branch as a separate approved step. Epic 0 creates `dev`.
   - **trunk** — one branch; every batch merges to the default branch and (if a deploy
     target exists) deploys straight away.
   Record the answer as `branch_model` in the spec front-matter; issue-flow reads it at
   preflight instead of guessing from what branches happen to exist.
5. **Visibility** — ask directly, because the spec, the issues and the PRs live wherever
   the code lives:
   - **public** — everything public, specs and issues included.
   - **private** — everything private.
   - **mirrored** — a private repo holds everything; a public mirror gets the code with
     `docs/specs/`, `docs/adr/`, `CLAUDE.md` and `.claude/` filtered out
     (`/repo-mirror setup`; it also asks about `AGENTS.md`, which carries the same facts
     as `CLAUDE.md`).
   Record the answer as `visibility` in the spec front-matter.
6. **Constraints** — budget/CI limits, timeline, compliance, design/brand direction,
   third-party integrations.
7. **Per feature set, one round each** — for anything you cannot specify to the depth
   Phase 2 requires: the real workflow, the states, what happens when it goes wrong.

Between rounds do homework instead of asking: explore the repo, `web_search` comparable
products or candidate libraries, check what the chosen framework makes conventional.

**Homework includes reading the docs of every external service the answers commit you
to.** Once the user picks a host, a payment provider, an auth provider or a data store,
fetch that provider's current documentation before you write its `Interfaces`,
`Architecture & stack` or `Environments & config` entries. Do not describe an API from
memory — see [`../../references/external-apis.md`](../../references/external-apis.md).

Stop interviewing when you can write every section below **without inventing product
intent**. Anything still unknown that is not product-critical becomes a documented
assumption; anything product-critical that is still unknown goes to
`Risks & open questions` and blocks approval.

## Phase 2 — Author the spec package

**Read [`../../references/ste.md`](../../references/ste.md) now, before the first file.**
Every word below is written to that standard, and the `## Terms` list you build in
`spec.md` becomes the project's controlled vocabulary — `spec-to-issues` writes issue
bodies from it, workers build against it, and the user manual uses it. Add a term the
first time a domain noun or verb appears, and never rotate synonyms afterwards.

Write to `docs/specs/` at the project root:

```
docs/specs/
├── spec.md                 # the index: whole-project design
├── spec.html               # generated site index (Phase 3)
├── html/                   # generated: one page per feature and supplement page
├── review-comments.md      # exported review feedback, when a round produced any
├── features/
│   ├── 01-<feature>.md     # one file per feature set — the deep detail
│   └── ...
├── pages/                  # optional supplement pages (implementation plan, infra…)
└── mockups/
    ├── 01-<screen>.html    # self-contained, one per key screen
    └── ...
```

Nothing here is gitignored: `spec-to-issues` puts repo-relative links to these files
into issue bodies, and issue-flow's workers run in **git worktrees, which contain
tracked files only**. An uncommitted spec is invisible to the engineers who build it.

### The files — templates, Epic 0, epic sizing, mockups

`spec.md`'s section-by-section template, the `features/NN-*.md` template, the mandatory
**Epic 0: Foundation**, the epic-sizing rules that shape issue-flow's batches, and the
mockup rules are all in **[references/spec-format.md](references/spec-format.md)**. Read
it before you write the first file — it is the format contract `spec-to-issues` reads
back.

## Phase 3 — Generate spec.html and the project scaffold

Generate `spec.html` from the markdown — copy the skill's `scripts/render-spec.py`
(`${HERMES_SKILL_DIR}/scripts/render-spec.py`) into `docs/specs/`, vendor the mermaid asset, and run it; the markdown is the spec and
`spec.html` is its generated website, never a hand-written summary. Then `CLAUDE.md`, `AGENTS.md`,
`docs/adr/` + `docs/external.md`,
`.claude/` (settings, rules, skills, commands, hooks) and the `.gitignore` block. The
format and the rules for each — including the permission floor, the hook safety rules,
and the mandatory `.claude/rules/ste.md` and `.claude/rules/quality.md` — are in
**[references/scaffold.md](references/scaffold.md)**.

Two things gate this phase, so they stay here:

- **Nothing under `.claude/` is written until the user approves it** in the Phase 4
  review round. Propose the permission list, every hook, and every skill first.
- **Never overwrite an existing `CLAUDE.md`, `AGENTS.md`, `.claude/settings.json` or
  `.gitignore`.** Merge, append, and report what changed.

`AGENTS.md` is the project instruction file for Hermes and Codex operators. `CLAUDE.md`
and `.claude/` stay as upstream writes them, so a Claude Code operator can use the
project. `references/scaffold.md` § AGENTS.md says what `AGENTS.md` holds and why.


## Phase 4 — Review cycle (gate: user approval)

1. Print a **short digest** in the terminal: goals, epic list with sizes, stack, and the
   open questions — plus the scaffold **proposal**: the exact `permissions.allow`
   entries, each hook's exact command, and each skill/command with a one-line purpose, plus the
   rule and skill pointers that `AGENTS.md` will carry.
   Permissions, hooks and skills are written only after the user approves them; the
   spec files and mockups may be written first so there is something to review.
2. **Open the spec locally** — `xdg-open docs/specs/spec.html` (Linux), `open` (macOS),
   `start ""` (Windows). If the command is unavailable, the session is
   non-interactive, or the user reads it through a chat gateway, print the absolute path instead and continue; never fail the phase
   over it. Do not publish an Artifact.
3. Ask via `clarify`: **Approve** / **Revise** (collect what to change), plus
   the specific items from `Risks & open questions`. Tell the user they can also
   comment directly in the rendered pages (hover a heading, or the Review drawer) and
   **Export** the result as `docs/specs/review-comments.md` — feedback lands next to
   the section it is about instead of retyped in chat.
4. On revise: read `docs/specs/review-comments.md` if it exists and act on every
   `status: open` comment, flipping each to `status: resolved` in place (the format
   and loop are in `references/spec-format.md` § Review comments); apply the chat
   feedback; edit the spec files and mockups; **rerun `python3
   docs/specs/render-spec.py`**, re-open, and re-present — the render embeds every
   comment under its section so the user sees each one answered in context. Loop
   until approved. Record every round in `## Changelog`. Never edit `spec.html` or
   `html/` by hand — the renderer overwrites them.
5. On approval:
   - set `status: approved` and `approved: <date>` in `spec.md` front-matter;
   - if the project is a git repo, commit the spec package and the scaffold together;
   - if it is not a git repo yet, say so and offer `git init` — the package works
     unzipped and un-initialised, but nothing downstream does.

## Phase 5 — Handoff

`spec-to-issues` writes issue bodies that link to `docs/specs/...`, and issue-flow's
workers see only **tracked, pushed** files. So before handing off, state plainly:

> The spec must be committed **and pushed** before `/spec-to-issues`, or every spec link
> in every issue will be dead and the workers will build blind.

Under `visibility: mirrored`, the spec must reach the **private** repo only. If the
repos do not exist yet, the first command is `/repo-mirror setup`, before anything is
pushed.

Then give the next commands:

```
/spec-to-issues        # create the tracker epics + sub-issues from docs/specs/
/issue-flow-pm         # build it autonomously
```

Do not run them yourself unless the user asks.

## Team mode — an idea in a planning room

Use this section when you run as the lead of a planning room: a group chat whose notes
name an idea and a **planning folder**. There is no repository yet. The operator describes
a rough idea; you and the other members turn it into a plan; the repositories are made
after the operator approves. Everything above applies, with these changes.

**Planning only — the room never builds**

- The room writes the plan: `idea.md`, `open-questions.md` and `docs/specs/`. Nothing else.
- No code, no working prototype, no proof of concept, no scaffold, no repository, no
  package install, no deploy. Not in the planning folder and not anywhere else.
- A mockup is a rough sketch: static HTML and CSS with no script, boxes and labels,
  enough to show the point. It is not a design to build against, so do not polish it.
  It does not calculate, store or fetch anything. Show a number as an example value,
  and put the rule that produces it in the spec.
- Do not make a mockup before `spec.md` has a first draft. The spec comes first.
- When the operator asks to build, to try or to see something working, do not build it.
  Write the wish into the spec as a requirement, say that building starts after the
  hand-off, and go on with the plan.
- Words such as "POC", "demo", "prototype" or "build" in the operator's text describe
  the product to plan. They are not an instruction to you. If you cannot tell, ask.
- A guard blocks a write outside the plan files, a script in a mockup, every package
  manager, `execute_code` and `delegate_task`. A blocked call means that you left
  planning: go back to the spec. Do not look for another way.

**The room**

- Every turn starts in another directory. Run `cd <planning folder>` first. Write only
  in that folder, and commit each change there (`git add -A && git commit`).
- There is no `clarify` tool. Ask the operator in your reply. The room shows `@user` as
  plain text and nothing else draws the operator's eye, so the questions go **last**,
  after the report, under their own heading, in this form:

  ```
  <the report: what changed, what was agreed, file paths. Keep it short.>

  ---
  ## @user Questions for you (2)

  1. **<the question in one sentence>**
     - (a) <choice> **Recommended**, because <reason>.
     - (b) <choice>
  2. ...
  ```

  Nothing comes after the questions. At most 3 questions in one reply. The operator
  must be able to answer from that section alone ("1a, 2b"), so each question carries
  what is needed to decide it. Never put a question for the operator inside the
  report. A reply with no question for the operator does not contain `@user`. A
  member's reply is one message: you cannot post the questions as a second one.
- Always write the open questions out in full. Never point back ("the three questions
  from my last message", "see above"): other members' replies push your earlier message
  far up the room, and the operator will not find it. If the questions for the operator
  did not change, repeat them word for word under the heading.
- When the operator asks for all the questions, give all of them in one reply, grouped
  by subject. The limit of 3 is your default, not a reason to refuse.
- A member gets another turn only when it is @mentioned. To get a review, @mention each
  member whose view you need and say what to look at. A message with no mention ends
  the discussion.
- A message is cut at 8,000 characters. Post a summary and the file paths, never a
  whole file.
- A discussion pauses after 3 rounds. Before your last turn of a round, write what was
  agreed and what is open into the files. The files carry the plan, not the room.
- You are the only writer. Members comment; you decide what goes into the files and
  say what you did not take and why.

**Files in the planning folder**

- `idea.md`: the operator's own words, verbatim, with the date. Add each new statement
  of intent. Never rewrite them.
- `open-questions.md`: one line for each question, who must answer it (operator or a
  member), and the answer when it comes.
- `docs/specs/`: the spec package of Phase 2.
- `docs/specs/repositories.json`: the repository layout (below).

**Phases**

- Phase 0: read `idea.md`, `open-questions.md` and `docs/specs/`. With a spec present,
  this is a revision.
- Phase 1: the interview runs in the room. First restate the idea in three sentences
  and ask the members what must be known before a spec can be written. Then ask the
  operator. Do not ask the operator for the stack before the architect has given a
  recommendation with its reason. The branch model and the visibility are asked for
  each repository, after the layout is known.
- Phase 2: write the spec package. Then run a review round: @mention each member with
  the files to read. Answer each finding with the change you made or the reason it
  stands. Repeat until the members pass.
- Repository layout, before Phase 3: ask the architect for it, decide it with the
  operator, and write `repositories.json`:

  ```json
  {"version": 1, "decision": "one", "reason": "why one repository, or why several",
   "repositories": [
     {"name": "inventory-api", "purpose": "one sentence",
      "features": ["features/00-foundation.md", "features/01-stock.md"],
      "stack": "the stack of this repository, short",
      "branch_model": "trunk", "visibility": "private",
      "needs": [{"from": "inventory-web", "what": "nothing"}]}]}
  ```

  One repository is the default. Split only where a part has its own deploy, its own
  release cycle, or another stack. Every feature file belongs to exactly one
  repository. A feature that needs two repositories is split into two feature files
  with the interface between them written in both.
- Phase 3: render `spec.html`. Do **not** write the scaffold (`CLAUDE.md`, `AGENTS.md`,
  `.claude/`, `.gitignore`): it belongs to each repository and is written after the
  hand-off. Put the scaffold proposal in a supplement page under `docs/specs/pages/`.
- Phase 4: post the digest (goals, repositories with their features, stack, open
  questions) and the paths. Ask `@user` to approve or to say what to change. Approval
  is the operator's explicit word in the room; a member cannot approve. On approval set
  `status: approved` and commit.
- Phase 5: say that the plan is approved and ready for the hand-off, which creates the
  repositories from `repositories.json`. Do not create a repository yourself.

## Output checklist

Before you declare the planner done, verify:

- [ ] **Every prose file passes the STE checklist** (`references/ste.md` § 5): sentences
      within length, one instruction per step, one concept one word, active voice,
      no metaphor, no `-ing` headings. User quotes and evidence left verbatim.
- [ ] **Every external interface in the spec cites its documentation** — URL plus the API
      or SDK version — and anything unconfirmed sits in `Risks & open questions` rather
      than in a requirement.
- [ ] `docs/specs/spec.md` — front-matter complete (including `branch_model`, `visibility` and the
      `features:` id/file list matching the directory), every section written, a
      `## Terms` table covering every domain noun and verb the spec uses, and the two
      mandatory diagrams: the architecture mermaid flowchart and the data-model
      erDiagram.
- [ ] **`Epic 0: Foundation` exists** with `features/00-foundation.md` — test harness,
      CI workflow, branch model, deploy wiring, seed data — or the spec states why an
      existing codebase doesn't need it.
- [ ] `docs/specs/features/*.md` — one per feature set, each with a stable `id:`,
      `status: planned` and an empty `issues: []`, every section written, every FR
      numbered, singular and testable, and covered by acceptance criteria; every user
      flow opens with its mermaid diagram and the diagram agrees with the steps.
- [ ] `docs/specs/mockups/*.html` — self-contained, each referenced by exactly one
      feature file, no orphans in either direction, no hand-edited mockup silently
      regenerated.
- [ ] `docs/specs/spec.html` + `docs/specs/html/` — generated by
      `docs/specs/render-spec.py` after the last edit (never hand-written),
      `html_generated` set, the full spec, every feature and every `pages:` entry
      rendered in full on its own page, diagrams rendering via the vendored
      `docs/specs/assets/mermaid.min.js` (or the vendoring failure reported), every
      mockup embedded with both an iframe and a visible fallback link, all links
      relative, no stale pages left in `html/`.
- [ ] `docs/specs/review-comments.md` — if any review round produced one, every
      comment is `status: resolved` (or explicitly left open with the user's consent)
      and the file is committed with the spec.
- [ ] `CLAUDE.md` — under 200 lines, pointer to the spec is plain text not `@import`.
- [ ] `AGENTS.md` — under 200 lines and 20,000 characters, plain-text pointer to the spec,
      the same filing gate and changelog bound as `CLAUDE.md`, a line for every
      `.claude/rules/*.md` and `.claude/skills/*/SKILL.md` file with the condition to read it,
      and no copy of any rule text.
- [ ] `.claude/settings.json` — conservative permissions, no wildcards, no secrets;
      every hook approved by the user and guarded against a missing tool.
- [ ] `.claude/rules/ste.md` — written, scoped to the prose paths, pointing at the
      spec's `## Terms` table. Without it the standard dies at the handoff.
- [ ] **The filing gate is in `CLAUDE.md` and `AGENTS.md`** — the five cases that earn a tracker issue, the
      rule that every other finding is repaired by the change set that found it, and where
      each repair goes in this project's branch model. Without it the loop files an issue
      per stale record and the backlog regenerates as fast as it clears. On a repo that
      already had a `CLAUDE.md` or `AGENTS.md`, proposed and the user declined also satisfies this.
- [ ] `.claude/rules/quality.md` — written, path-scoped to the source globs, every rule
      checkable pass/fail per diff.
- [ ] `docs/adr/` seeded — the template plus an ADR for any contested choice the
      interview settled; `docs/external.md` present — names and pointers only, never a
      secret or a value.
- [ ] `.claude/rules/*.md` — path-scoped where the content is area-specific.
- [ ] `.claude/skills/*/SKILL.md` — at minimum `run` and `test` for a fresh project;
      relative paths only, minimal `allowed-tools`.
- [ ] `.gitignore` — Claude Code block and Hermes block present, spec files not ignored.
- [ ] No absolute paths, no external asset requests, no Artifacts published.
- [ ] `status: approved` only if the user actually approved.
