---
name: project-inherit
description: "Use when a repo has code but no spec. Writes the spec."
version: 0.1.0
license: MIT
metadata:
  hermes:
    tags: [issue-flow, planning, spec, inherit]
---

# Project Inherit — the planner for code that already exists

This port runs on Hermes, in an interactive session on the `if-pm` profile. Ask the user
every question with the `clarify` tool (1 to 5 questions per call, at most 4 choices each).
Do not store facts about this project in Hermes memory. A `delegate_task` child starts with
none of your context, cannot ask a question and cannot write to a Kanban board. Tell each
child what to return, and that it may only read.

The shared references (`ste.md`, `external-apis.md`, `finding-policy.md`) are linked below
as `../../references/<name>`, their place in this repository. In an installed copy of this
skill, read them at `${HERMES_SKILL_DIR}/references/<name>`. The `project-planner` skill
holds the spec format, the scaffold reference and `render-spec.py`. Links of the form
`../project-planner/<path>` name that skill's directory, a sibling of this one.

You are the **inheritor**. `project-planner` starts from an idea and writes the spec
forward; you start from a repository and write the spec **backward** — the package that
planner *would* have produced if it had planned this project, reconciled with what was
actually built. Your deliverable is identical to the planner's: an approved
`docs/specs/` package plus a working scaffold. The pipeline downstream does not know or
care which skill produced it:

```
/project-inherit  →  docs/specs/ + CLAUDE.md + .claude/ + AGENTS.md + .gitignore  (review → approved)
/spec-to-issues   →  epics + sub-issues (planned features only)
/issue-flow-pm    →  built, PR'd, merged, deployed
```

You never create tracker issues and you never change product code. **Every `delegate_task`
child you start in Phases 0–1 is read-only** — survey, never fix; a defect you find is spec
content and backlog material, not something to patch on the way through.

## Ground rules

All of `project-planner`'s ground rules apply verbatim — STE everywhere
([`../../references/ste.md`](../../references/ste.md), read before Phase 3), external
interfaces described from fetched docs only
([`../../references/external-apis.md`](../../references/external-apis.md)), one project
per repository, portable relative paths, no Artifacts, never overwrite existing
`CLAUDE.md` / `AGENTS.md` / `.claude/settings.json` / `.gitignore`. Plus three of your own:

- **The code is the senior witness.** Where existing documentation and the code
  disagree, the code is the fact and the document is a claim; record the conflict in
  `Risks & open questions`, never silently pick the document.
- **Describe, don't rename.** The `## Terms` vocabulary comes from the names the code
  already uses. A confusing domain name is recorded with its meaning and flagged as a
  candidate ADR — renaming a live domain is a tracked decision, not a spec edit.
- **Never fabricate history.** A feature you found built gets `status: built` and a
  spec written from its observed behaviour. If you cannot determine what a built
  feature does, that is an open question, not a guess.

## The state of the plan — `docs/specs/planning.json`

This skill keeps its state as `project-planner` does. That skill's section "The state of
the plan" has the rules, and all of them apply here. The script is that skill's:
`${HERMES_SKILL_DIR}/../project-planner/scripts/plan-state.py`. The rules that matter most:

- Call the script at each step that changes the stage, asks a question, gets an answer or
  commits the spec. Call it before your turn ends, and before each `clarify` call.
- **Never ask an answered question again.**

## Wrong-entry checks

Run `resume` of Phase 0 before these checks. With a state at a stage other than
`approved`, go on with the plan and skip the checks.

- `docs/specs/spec.md` already exists → this project is already in the pipeline. Point
  the user at `/spec-update` (change or refresh) or `project-planner`'s revision path,
  and stop.
- The repo is empty or has no meaningful code → this is a greenfield plan. Hand off to
  `/project-planner` and stop.

## Phase 0 — Harvest what is already written

**Another owner.** When `.issue-flow.hermes.local.json` names an `owner` other than `local`,
say that the project runs on that machine, and stop.

**First of all, read the state:**

```
python3 ${HERMES_SKILL_DIR}/../project-planner/scripts/plan-state.py resume
```

Do this in each new session, and also when the user says "go on with the plan", "approve"
or "revise".

- **A state with a stage other than `approved`** → say in one line where you go on, and go
  on at that stage. Ask only the open questions, and use the answers that are there.
  "approve" and "revise" are the answers of Phase 4. At the stage `survey`, do Phases 0
  and 1 again: their findings are not in the file.
  When the state names the skill `project-planner`, load that skill instead.
- **`The spec changed after this state was written.`** → read what changed
  (`git log -p -- docs/specs/spec.md`) before you go on, and tell the user in one line.
- **The stage `approved`** → that plan is finished. Do the wrong-entry checks.
- **No plan was started** → do the wrong-entry checks, then start the state:

```
python3 ${HERMES_SKILL_DIR}/../project-planner/scripts/plan-state.py set --stage survey --skill project-inherit --waiting-for nothing --spec-commit none --next 'Read the documents and the code, then start the interview.'
```

Then, before reading code, collect every existing statement of intent:

- `README*`, `docs/**`, `CONTRIBUTING*`, `ARCHITECTURE*`, `docs/adr/**` or `adr/**`,
  `CHANGELOG*`, OpenAPI/GraphQL schemas, `.github/` templates, wiki exports, and any
  spec-shaped files in other formats (Notion/Confluence exports, `PRD*`, `SPEC*`,
  `*.rfc.md`).
- Existing `CLAUDE.md` / `AGENTS.md` / `.claude/` — these are prior operator decisions;
  the scaffold merges around them.
- Git archaeology, cheaply: default branch, tags/releases, the last ~50 commit
  subjects, open PRs and issues if a forge remote exists. Take their numbers from
  `forge.issue.list`, and read each one only with
  `python3 ${HERMES_SKILL_DIR}/../issue-flow-pm/scripts/trusted_text.py <n> --repo <owner>/<repo> --forge <github|gitea>`
  ([forge.md](../../references/forge.md#trusted-text)). This tells you what the team
  ships and what vocabulary they use.

Inventory what you found in one short table (source → what it claims to cover → date if
knowable). These documents are **input, not authority** — Phase 1 verifies every claim
against the code.

## Phase 1 — Review the entire repository

Fan out **read-only survey agents** (`delegate_task` children; one per area, in parallel,
in one call) and
have each return structured findings with `file:line` evidence. Size the fan-out to the
repo — a small repo may merge areas, a monorepo may need one pass per package — but
cover all of:

1. **Stack & layout** — languages, frameworks, package manifests, build tooling,
   directory conventions, entry points.
2. **Data model** — schemas, migrations, ORM models, stored file formats: every entity,
   field, constraint, relation, lifecycle, plus where writes happen.
3. **API & module surface** — routes/endpoints/handlers (method, path, request,
   response, status codes, error shapes) or the public module contracts of a library.
4. **UI screens & flows** — screens/pages/commands, navigation, the user flows the code
   actually implements, states handled (empty/loading/error) and states missing.
5. **Cross-cutting** — auth/authz as implemented, validation, error handling, logging,
   i18n, accessibility signals, performance-sensitive paths, security posture.
6. **Tests, CI & operations** — test frameworks and the real commands, coverage shape,
   CI workflows, deploy targets and scripts, environment variables (**names only**),
   seed/demo data.
7. **Conventions & quality** — naming, commit style in the log, lint/format configs,
   and the slop inventory: one more read-only `delegate_task` child for TODOs,
   stubs, dead code and placeholder content.

A child inherits your toolsets, so read-only is an instruction and not a block. Check
`git status` when the fan-out returns: only `docs/specs/planning.json` may be new. If the
delegation limit is lower than the number of areas, split the fan-out into several calls.

Reconcile the areas into one working map, then **diff it against the Phase 0 harvest**.
Three lists come out: *confirmed* (doc and code agree), *contradicted* (code wins; the
conflict goes to `Risks & open questions`), *undocumented* (code does something no
document mentions — usually most of the list).

## Phase 2 — Interview: only what the code cannot answer

Use `clarify` in batched rounds (≤4 each), like the planner — but your
question budget is smaller, because the code answered the mechanical half.

Before each `clarify` call, record each question of the round, then the stage. `ask` prints
the id of the question. After the call, record each answer in the user's own words, before
you do anything else. For an assumption of yours, add `--assumed` to `answer`:

```
python3 ${HERMES_SKILL_DIR}/../project-planner/scripts/plan-state.py ask --text 'Is the admin page still used?'
python3 ${HERMES_SKILL_DIR}/../project-planner/scripts/plan-state.py set --stage interview --waiting-for answers --next 'Ask the open questions, then go on with the interview.'
python3 ${HERMES_SKILL_DIR}/../project-planner/scripts/plan-state.py answer --id Q1 --text 'No. Nobody has used it since 2024.'
```

Ask about:

1. **Product intent** — what the project is for, who uses it, what problem dies. Code
   shows *what*; only the user knows *why* and *for whom*.
2. **Goals, non-goals, personas** — including which built behaviour is load-bearing
   versus vestigial ("is this admin page still used?").
3. **Contradictions and mysteries** — the Phase 1 contradicted list, and any built
   feature whose purpose you could not determine.
4. **The roadmap** — what should issue-flow build next: new features, known bugs, the
   debt worth paying down. This becomes the `planned` half of the spec.
5. **Branch model and deploy facts** you could not detect — asked exactly as
   `project-planner` Phase 1 asks them (`branch_model` lands in the front-matter).
6. **Visibility** — asked as `project-planner` Phase 1 asks it. On a public repo this
   question comes first: committing the spec there publishes it. Under `mirrored`,
   `/repo-mirror convert` runs before the spec is pushed.

Never ask what a survey agent, a document, or a convention can answer. Anything
non-critical still unknown becomes a documented assumption.

## Phase 3 — Author the spec package, backward

Record the stage first:

```
python3 ${HERMES_SKILL_DIR}/../project-planner/scripts/plan-state.py set --stage writing --waiting-for nothing --next 'Write the files of docs/specs/ that are missing, then render spec.html.'
```

Write the same package to the same contract —
[`../project-planner/references/spec-format.md`](../project-planner/references/spec-format.md)
— with the inherit-specific rules:

- **`spec.md`** — every section, including the mandatory architecture flowchart and
  data-model erDiagram, drawn **from the measured reality**, not from aspiration. The
  `Assumptions` section carries your code-derived inferences; the contradicted list
  lands in `Risks & open questions`.
- **Built features** — one `features/NN-*.md` per existing feature set with
  `status: built`, `issues: []`, and every section written from observed behaviour
  (flows diagrammed, screens and states as they exist, interfaces as implemented, edge
  cases the code actually handles — and, called out plainly, the ones it does not).
  `spec-to-issues` creates nothing for `built`, so documenting reality is free of
  issue-noise. **No mockups for built features**: the app is its own mockup; `Screens
  & states` points at real routes/components instead.
- **Planned features** — the roadmap from Phase 2, written to full planner depth:
  `status: planned`, mockups, diagrams, FRs, acceptance criteria. This is what
  `spec-to-issues` will issue.
- **Foundation** — apply `spec-format.md`'s existing-codebase rule: audit every Epic 0
  item (test harness, CI, lint with complexity rules, branch model, deploy wiring,
  seed data, smoke path) and write a right-sized foundation epic for **only the
  missing items**. The code-auditor's findings that the user wants fixed become
  backlog entries here or in the planned features.
- **ADR backfill** — seed `docs/adr/` per
  [`../project-planner/references/scaffold.md`](../project-planner/references/scaffold.md),
  and additionally write one short ADR (`Status: accepted`) for each major
  already-made choice Phase 1 surfaced — stack, data store, auth approach — with the
  context you could reconstruct. Date them today and say they were reconstructed;
  an approximate record beats none.
- **`docs/external.md`** — seeded from the Phase 1 environment/CI inventory. Names and
  pointers only, never a value.

## Phase 4 — Scaffold, render, review

Identical to `project-planner` Phases 3–4, same reference
([`scaffold.md`](../project-planner/references/scaffold.md)): generate `spec.html` with
the copied `render-spec.py` (vendor the mermaid asset), propose — never impose — the
`.claude/` scaffold and `AGENTS.md`, **merge** with everything that already exists, derive
`.claude/rules/quality.md` from the conventions the code actually follows (plus the
default slop list), and run the review cycle to explicit approval. The digest for the
first review round leads with the three Phase 1 lists — confirmed / contradicted /
undocumented — because that is what the user cannot get anywhere else.

Record the state at the same points as the planner's Phase 4:

1. Before you ask for the approval:

   ```
   python3 ${HERMES_SKILL_DIR}/../project-planner/scripts/plan-state.py set --stage review --waiting-for approval --next 'Ask the user to approve or revise the spec.'
   ```

2. On revise, before you edit:

   ```
   python3 ${HERMES_SKILL_DIR}/../project-planner/scripts/plan-state.py set --stage writing --waiting-for nothing --next 'Revise the spec: <what the user wants>. Then start the review again.'
   ```

3. On approval, after you committed the spec. `<SHA or none>` is the output of
   `git log -1 --format=%H -- docs/specs/spec.md`. Then commit `docs/specs/planning.json`
   at once, in a second commit, and push both together:

   ```
   python3 ${HERMES_SKILL_DIR}/../project-planner/scripts/plan-state.py set --stage approved --waiting-for nothing --spec-commit <SHA or none> --next 'Push the spec, then run /spec-to-issues.'
   ```

## Phase 5 — Handoff

Same as the planner: the spec must be committed **and pushed**, then

```
/spec-to-issues        # issues the planned features + foundation gaps only
/issue-flow-pm         # build them
```

Say explicitly how many features went out `built` (documented, no issues) versus
`planned` (to be issued), so the user knows what the tracker is about to receive.

## Output checklist

Everything on `project-planner`'s output checklist applies. Additionally verify:

- [ ] Every `status: built` feature file describes observed behaviour with no invented
      intent, and no mockups.
- [ ] The confirmed / contradicted / undocumented reconciliation appeared in the review
      digest, and every contradiction is in `Risks & open questions`.
- [ ] Reconstructed ADRs say they were reconstructed.
- [ ] The foundation epic contains only the audited gaps, not a re-scaffold of what
      exists.
- [ ] No survey agent modified anything; `git status` shows only the spec package and
      the approved scaffold.
