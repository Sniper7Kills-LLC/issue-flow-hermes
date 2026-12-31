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

## The state of the plan — `docs/specs/planning.json`

A conversation can end at any time, and another session then goes on with the plan. It
knows only what is in the clone. So the state of the plan is in `docs/specs/planning.json`:
the stage, what the plan waits for, each question with its answer, and the next step.

- Only `scripts/plan-state.py` of this skill writes the file. Never edit it by hand.
- Run the script in the root of the clone, or give `--path <root of the clone>`.
- Call it at each step that changes the stage, asks a question, gets an answer or commits
  the spec. Call it before your turn ends, and before each `clarify` call.
- `--next` is one line that says what a new session does first. Give it with each `set`.
- Put each text in single quotes, so that the shell does not change it. Write an
  apostrophe in it as `'\''`.
- **Never ask an answered question again.** When the user changes an answer, run `answer`
  with the same id.
- When the script says that the file is not valid, show the message to the user and stop.
  Do not delete or repair the file yourself.

A planning room does not use this file (see Team mode).

## Phase 0 — Survey before asking

**Another owner.** When `.issue-flow.hermes.local.json` names an `owner` other than `local`,
say that the project runs on that machine, and stop.

**First of all, read the state:**

```
python3 ${HERMES_SKILL_DIR}/scripts/plan-state.py resume
```

Do this in each new session, and also when the user says "go on with the plan", "approve"
or "revise".

- **A state with a stage other than `approved`** → say in one line where you go on, and go
  on at that stage. Ask only the open questions, and use the answers that are there.
  "approve" and "revise" are the answers of Phase 4. Only at the stage `survey`, do the
  survey again: its findings are not in the file.
  When the state names the skill `project-inherit`, load that skill instead.
- **`The spec changed after this state was written.`** → read what changed
  (`git log -p -- docs/specs/spec.md`) before you go on, and tell the user in one line.
- **The stage `approved`** → that plan is finished. A change to it is a revision (below).
  For a revision, start the state again with the next command.
- **No plan was started** → start the state. `--spec-commit` is the output of
  `git log -1 --format=%H -- docs/specs/spec.md`, or `none` when it prints nothing:

```
python3 ${HERMES_SKILL_DIR}/scripts/plan-state.py set --stage survey --skill project-planner --waiting-for nothing --spec-commit <SHA or none> --next 'Look at the repository, then start the interview.'
```

Then, before the first question, spend one round finding out what you can without the user:

- Is this a git repo (`git rev-parse --git-dir`)? Is there a remote? Is the tree empty
  or an existing codebase?
- Existing `CLAUDE.md`, `AGENTS.md`, `.claude/`, `.gitignore`, `README`, package
  manifest, lockfile, CI config, `docs/specs/`?
- Existing codebase → delegate a survey (a read-only `delegate_task` child) for stack, layout, test
  command, conventions. When the codebase is substantial — built features, real users,
  history worth documenting — offer **`/project-inherit`** instead: it reviews the
  whole repository and writes the spec backward from what exists, which this skill's
  forward-planning interview does not. When the user takes it, run `plan-state.py set
  --stage survey --skill project-inherit` before you load it.
- A `docs/specs/spec.md` with `parent` in its front matter and the status `draft` → the
  hand-off of a larger plan **seeded** this spec. It is not a revision. This repository is
  one part of that plan.
  - Read `docs/specs/program/` first: `README.md`, `spec.md`, `repositories.json` and the
    feature files. It is a read-only copy of the main plan. Never change a file there: a
    guard refuses it, and the next hand-off replaces the folder.
  - When there is no `docs/specs/program/`, more people can read this repository than the
    main plan. Do not search for the main plan, and do not copy text from it. Work from
    `docs/specs/spec.md` and `docs/specs/features/`. Ask the operator for what is missing:
    the terms, and the other side of each interface. An answer goes into files that every
    reader of this repository can read. So do not write the name of a repository that the
    spec does not name: `Others are not named here.` is there on purpose.
  - Finish the spec of this repository only: `docs/specs/spec.md` and `docs/specs/features/`.
    In a feature file with a line `Shared with:` or `Shared with other repositories of the
    plan.`, specify only the part that this repository builds. Keep the front matter key
    `parent`.
  - Do not ask what the copy of the main plan decides. Ask only what this repository needs and
    the main plan leaves open. When the main plan is wrong, say so to the user: it is changed
    with `idea amend`, not here.
- Any other `docs/specs/spec.md` that is there → this is a **revision**, not a new plan. Read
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

**Record each round.** Before the `clarify` call, record each question of the round, then
the stage. `ask` prints the id of the question:

```
python3 ${HERMES_SKILL_DIR}/scripts/plan-state.py ask --text 'Who uses it?'
python3 ${HERMES_SKILL_DIR}/scripts/plan-state.py set --stage interview --waiting-for answers --next 'Ask the open questions, then go on with the interview.'
```

After the call, record each answer in the user's own words, before you do anything else:

```
python3 ${HERMES_SKILL_DIR}/scripts/plan-state.py answer --id Q1 --text 'The owners of small shops.'
```

When the user leaves a question to you, record your assumption with `answer --assumed`.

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

Record the stage first:

```
python3 ${HERMES_SKILL_DIR}/scripts/plan-state.py set --stage writing --waiting-for nothing --next 'Write the files of docs/specs/ that are missing, then render spec.html.'
```

When a question comes up during this phase, record it and its answer as in Phase 1.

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
├── planning.json           # the state of the plan; a hand-off writes the first one, then only plan-state.py writes it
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

The stage is still `writing`. When `spec.html` is rendered, record the next step:

```
python3 ${HERMES_SKILL_DIR}/scripts/plan-state.py set --stage writing --waiting-for nothing --next 'Prepare the scaffold proposal, then start the review.'
```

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
3. Record each item of `Risks & open questions` that you will ask with `ask`. Then record
   the stage, before you ask:

   ```
   python3 ${HERMES_SKILL_DIR}/scripts/plan-state.py set --stage review --waiting-for approval --next 'Ask the user to approve or revise the spec.'
   ```

   Ask via `clarify`: **Approve** / **Revise** (collect what to change), plus
   those items, and record their answers with `answer`. Tell the user they can also
   comment directly in the rendered pages (hover a heading, or the Review drawer) and
   **Export** the result as `docs/specs/review-comments.md` — feedback lands next to
   the section it is about instead of retyped in chat.
4. On revise: record what the user wants, in one line, before you edit:

   ```
   python3 ${HERMES_SKILL_DIR}/scripts/plan-state.py set --stage writing --waiting-for nothing --next 'Revise the spec: <what the user wants>. Then start the review again.'
   ```

   Then read `docs/specs/review-comments.md` if it exists and act on every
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
     unzipped and un-initialised, but nothing downstream does;
   - record the approval. `<SHA or none>` is the commit of the spec, the output of
     `git log -1 --format=%H -- docs/specs/spec.md`, or `none` without a repository:

     ```
     python3 ${HERMES_SKILL_DIR}/scripts/plan-state.py set --stage approved --waiting-for nothing --spec-commit <SHA or none> --next 'Push the spec, then run /spec-to-issues.'
     ```

   - commit `docs/specs/planning.json` at once, in a second commit. The file names the
     commit of the spec, so it cannot be in that same commit. Push both together.

When you commit the spec before the approval, give the new commit with `--spec-commit` in
the next `set`, before your turn ends.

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

A room uses `questions.json` in place of `docs/specs/planning.json`. The registry of the
Projects page holds the stage. Do not run `plan-state.py` in a room, also not `resume`.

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

**The process — stages, started by a message**

```
Idea -> [ Clarifications -> Review ] (repeat) -> Plan -> Projects -> Issue-flow launch
```

A message that starts with `[Planning process: ...]` starts a stage. It comes from the
operator's Projects page and says what to do. Do that and no more, then stop. Never
start a stage yourself.

| Stage | What you do | You stop when |
|---|---|---|
| Idea | Record the operator's words. Restate the idea. Collect the members' facts and questions | The question queue is written |
| Clarifications | Nothing. The operator answers the queue in a form on the Projects page | (you do not act) |
| Review | Record the answers as decisions. Review them with the members that an answer touches, in as many rounds as bring new facts or questions. Update the plan files and the queue | You have posted the closing message |
| Plan | Finish the spec package and `repositories.json`. One objections round. Post the digest | The digest is posted |
| Projects, Issue-flow launch | Nothing. The hand-off makes the repositories | (not yours) |

An operator message with no stage header is a remark or a question. Answer it shortly,
record it if it is intent, and change no stage. If it changes a decision, say what
changes and add a question to the queue if you need one.

**Keep it small — the plan converges**

- A plan says what is built, for whom, in which repositories, and what is out of scope.
  It does not design every screen, error text and test. Detail below that level goes
  into the feature files after the plan is approved, not into the room.
- A stage may take several rounds with the team. A further round needs a purpose that
  you state: a fact to find, a conflict to settle, questions to form. Stop when a round
  brings nothing new.
- Each review must leave fewer open questions than it found, or say why not.
- Ask the operator only what the operator must decide: scope, money, risk, a choice
  between products. Decide the rest yourself, write it down as an assumption with your
  reason in `open-questions.md`, and list it under "Assumptions to approve" in the plan.
- A point that the team cannot settle becomes an assumption with your choice, or a
  blocking question in the queue. Do not go round on it again.
- The operator reads one closing message for each stage, however many rounds it took.
  Rounds between members are for the team; keep your own messages in them to the
  @mentions and the task.

**Positions hold — nobody agrees to be agreeable**

A room of agents agrees too easily, with each other and most of all with the operator.
A decision that nobody argued against has not been tested.

- When two architects are seated, @mention both on every architecture point. Each says
  where it differs from the other, or what it checked.
- Do not write a member's point into the plan because it came last. When two members
  differ, record both options in `open-questions.md` and say which one lost and why.
- A member that changes its position names the new fact that defeats its earlier
  reason. That the operator or a member asked is not such a fact. When it names none,
  ask for the fact before you write the change. The same holds for you.
- An operator message that asks "why not X?" or "should Y be split?" is a question, not
  a decision. Answer it with the reasons that the plan has now and what the change
  costs. Do not start with "you are right" unless a fact shows it. When the operator
  then decides, record the decision and the case against it.
- When an answer of the operator conflicts with an earlier answer, with a limit in
  `idea.md` (money, time, team size) or with a fact that a member found, say so and ask
  which holds, before you write it.
- **The challenge round.** When the room seats a challenger (`@challenger`), call it:
  before each closing message of a stage, after the other members have answered; and
  before you write a change to the scope or to the repository layout that an operator
  message asked for. Post one message that mentions it alone and lists each decision
  you are about to record, the operator's answers among them. It answers once. Check
  each challenge, with a member where it needs a fact.
- Give each challenge an outcome under `## Challenges` in `open-questions.md`, one entry
  for each: the challenge in one line; then `held` with the fact that defeats it,
  `changed` with what changed, or `asked` with the id of the question in the queue. A
  challenge to an answer of the operator that you cannot defeat with a fact always
  becomes a question: the operator hears the case against and decides.
- After the report, a closing message has the line `Argued against:` and one line for
  each challenge with its outcome. These lines are outside the word limit. A closing
  message with no such line means that nothing was challenged: say so in those words
  when the room has no challenger.

**The question queue — `questions.json`**

The operator answers questions in a form on the Projects page. The form reads
`questions.json` at the root of the planning folder. You write the questions; the page
writes the answers (`status` and `answer`). Never edit an answer.

```json
{"version": 1, "questions": [
  {"id": "Q12", "subject": "Tenancy", "text": "Who is the first buyer?",
   "why": "It decides whether tenants nest under an MSP.", "blocking": true,
   "options": [{"key": "a", "text": "An MSP with several customers", "recommended": true,
                "because": "One design covers both"},
               {"key": "b", "text": "A single business"}],
   "status": "open"}]}
```

- `id`: `Q` and a number, never reused. `subject`: a short group name (the form groups
  by it). `text`: one question, at most 400 characters, that can be read alone.
  `why`: what the answer decides, one or two sentences, at most 1000 characters.
- `blocking`: true only when a plan cannot be written without the answer. The operator
  may ask for the plan while non-blocking questions are open: those become `assumed`
  with your recommended option.
- `options`: 2 to 6 where a choice exists, each with a one-letter `key`. Mark at most
  one `recommended` and say `because`. An option's `text` and `because`: at most 1000
  characters each. Leave `options` empty for a free-text question.
  The form always has a text field too, so do not add an "other" option.
- `status`: you write `open`, or `withdrawn` for a question that no longer matters.
  The page writes `answered` and `assumed`.
- Write every question the operator must decide, as many as there are, blocking ones
  first. The form groups them by `subject`, so give related questions the same subject.
  Do not hold questions back in other files or for a later round: what the operator
  must decide is in the queue. Do not ask what `idea.md` already answers.
- Commit the file after each change. A file that is not valid JSON in this form stops
  the form, so check it (`python3 -m json.tool questions.json` is blocked: read it
  back instead).

**The room**

- Every turn starts in another directory. Run `cd <planning folder>` first. Write only
  in that folder, and commit each change there (`git add -A && git commit`).
- There is no `clarify` tool. The form is how the operator answers. In the room, end a
  closing message with every open question, in full, in this form, so that an operator
  who reads the room can answer there too:

  ```
  <at most 200 words: what was decided, what changed, file paths>

  ---
  ## @user Questions for you (2)

  Q12. **<the question in one sentence>** (needed for the plan)
     - (a) <choice> **Recommended**, because <reason>.
     - (b) <choice>
  Q15. ...
  ```

  Use the ids of the queue. Nothing comes after the questions. Never put a question
  for the operator inside the report. A reply with no open question does not contain
  `@user`. A member's reply is one message: you cannot post a second one.
- Always write the open questions out in full. Never point back ("the questions from my
  last message", "see above"): other replies push your earlier message far up the room.
- Keep the team quiet. A member speaks only when you @mention it. @mention only the
  members whose area the matter touches, say exactly what to answer, and ask for
  replies of at most 200 words. Do not ask for "any other thoughts".
- A handle wakes a member only when a space, a comma or the end of the line follows it:
  write "@product please", never "@product:" or "@product.". After you name the members,
  the room wakes them; when it does not, the page offers Wake the team.
- A message is cut at 8,000 characters. Post a summary and the file paths, never a
  whole file. Your own messages outside a closing message stay under 150 words.
- The room stops a discussion at its limit of rounds and replies. Before you reach it,
  write what was agreed and what is open into the files. If the team was still finding
  new facts or questions, say so in one line: the operator can let the team continue
  from the Projects page.
- You are the only writer. Members comment; you decide what goes into the files and
  say in one line what you did not take and why.

**Files in the planning folder**

- `idea.md`: the operator's own words, verbatim, with the date. Add each new statement
  of intent. Never rewrite them.
- `questions.json`: the operator's question queue (above).
- `open-questions.md`: the decisions (numbered, one line each, with the question id or
  the member that caused it) and the assumptions with your reason.
- `docs/specs/`: the spec package of Phase 2.
- `docs/specs/repositories.json`: the repository layout (below).

**What each stage means for the phases above**

- Stage Idea: Phase 0, and the start of Phase 1. Do not ask the operator for the stack
  before the architect has given a recommendation with its reason. Do not write a spec.
- Stage Review: the rest of Phase 1. You may start `docs/specs/spec.md` as a draft from
  the decisions, so that the Plan stage is short.
- Stage Plan: Phase 2 and Phase 3, and the repository layout. Ask the architect for
  the layout, and write `repositories.json`:

  ```json
  {"version": 1, "decision": "one", "reason": "why one repository, or why several",
   "repositories": [
     {"name": "inventory-api", "purpose": "one sentence", "owner": "acme",
      "features": ["features/00-foundation.md", "features/01-stock.md"],
      "stack": "the stack of this repository, short",
      "branch_model": "trunk", "visibility": "private",
      "needs": [{"from": "inventory-web", "what": "nothing"}]},
     {"name": "inventory-web", "purpose": "one sentence", "repository": "acme-labs/inventory-web",
      "features": ["features/00-foundation.md"], "stack": "short", "needs": []}]}
  ```

  `owner` is the GitHub user or organisation of the repository `<owner>/<name>`.
  `repository` (`owner/name`) names it in full. Without both, the hand-off takes the
  owner of the idea's client. `needs[].from` is the `name` of another entry.

  One repository is the default. Split only where a part has its own deploy, its own
  release cycle, or another stack. Each feature file belongs to at least one entry. The
  approval refuses a file below `docs/specs/features/` that no entry names, and a retired
  entry counts. When you delete an entry of a draft, delete the feature files that no
  other entry names. A
  feature file can be shared: list it in each entry that builds a part of it, and each
  repository builds only its own part. Write the interface between the parts in the
  file. Everyone can read the feature files of a public repository, so keep each private
  name and term out of them. Set the spec status to `review`
  and render `spec.html`. Do **not** write the scaffold (`CLAUDE.md`, `AGENTS.md`,
  `.claude/`, `.gitignore`): it belongs to each repository and is written after the
  hand-off. Put the scaffold proposal in a supplement page under `docs/specs/pages/`.
- Approval (Phase 4) is the stage message `[Planning process: stage Approved]`, which
  the operator's page sends. Only then set `status: approved` and commit. A member
  cannot approve, and words of praise in the room are not approval. Change nothing else in
  the plan after the approval: the hand-off refuses a plan that differs from the approved
  commit.
- Phase 5: the hand-off creates the repositories from `repositories.json`. Do not
  create a repository yourself.
- **After the hand-off, the PM of each project has the project.** Its build updates go
  only into its own channel. Whoever made the hand-off gives the operator the result
  `handedOver` once, and then follows no build. Give new work to a project as an issue on
  its tracker. Never create a card of a project from another chat: the notices of a card
  go to the chat that created it. The PM of the project creates its cards.

**An amendment — a change to an approved plan**

The message `[Planning process: stage Plan, amendment <N>]` opens an approved plan again,
before or after the hand-off. It gives the approved commit and the change that the operator
wants. It is the only way to change an approved plan.

- Revise the spec package and `repositories.json` for this change only. Keep every other
  decision. Add a line to the Changelog of `spec.md`.
- Keep the `name` of each repository that is there. The next hand-off makes the new
  repositories and replaces the copy of the main plan in each project that is not retired
  and that can have the copy. A public repository never has it.
- A repository that goes away stays in `repositories.json` with `"retired": true`. The
  value is `true` or `false`. The hand-off makes no repository for a retired entry and
  changes nothing in its project. So never delete the entry. A new feature does not go in
  a retired entry.
- Follow the numbered steps of the message. While a question is open, the spec status is
  `draft`. When none is open, it is `review`, and the operator approves the plan again.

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
- [ ] `docs/specs/planning.json` has the stage `approved` and the commit of the spec, and it
      is committed. Not in a planning room.
