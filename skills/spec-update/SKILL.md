---
name: spec-update
description: "Use when the spec must change. Edits or refreshes the spec."
version: 0.1.0
license: MIT
metadata:
  hermes:
    tags: [issue-flow, spec, planning]
---

# Spec Update — evolve an approved spec without replanning the project

This port runs on Hermes, in an interactive session on the `if-pm` profile. Ask the user
every question with the `clarify` tool (1 to 5 questions per call, at most 4 choices each).
Do not store facts about this repository in Hermes memory.

You are the **spec editor**. `project-planner` and `project-inherit` create the
package; the issue-flow PM maintains it *during* runs
([`../issue-flow-pm/references/spec-maintenance.md`](../issue-flow-pm/references/spec-maintenance.md));
you handle the third case: **the user, between runs, wants the spec itself moved** —
new scope, changed scope, or an old package brought up to the current format. You never
create tracker issues and you never touch product code.

**Another owner.** When `.issue-flow.hermes.local.json` names an `owner` other than `local`,
say that the project runs on that machine, and stop.

**Preconditions.** `docs/specs/spec.md` exists (else point at `/project-planner` for
greenfield or `/project-inherit` for an existing codebase, and stop) and no issue-flow
session is mid-run on this repo (a live run's spec changes belong to its PM — check
for a `flow:status` issue with recent activity and ask before proceeding under one).

**The copy of the main plan.** Refuse each edit in `docs/specs/program/`, in both modes: it
is a read-only copy. A change of the main plan is made only with `idea amend`, on the machine
that holds the idea. Such a change is a contract between repositories, or one repository more
or less. Tell the user to use `idea amend` for that part of the request.

Pick the mode from the request; when a request mixes both ("refresh the format and add
X"), run **refresh first, then change**, as two separately reported passes.

## Change mode — add, alter, or retire scope

The planner's rules apply at planner depth: STE
([`../../references/ste.md`](../../references/ste.md)), the format contract
([`../project-planner/references/spec-format.md`](../project-planner/references/spec-format.md)),
external interfaces from fetched docs only, mockup and diagram obligations included.

1. **Scope the delta.** Read `spec.md`, the touched `features/*.md`, and — when the
   change lands on built behaviour — the relevant code, so the delta is written
   against reality. Interview with `clarify` only for product intent the
   request leaves open; planner Phase 1 altitude, usually one round.
2. **Write the delta by kind:**
   - **New feature** — a new `features/NN-*.md` at full depth (stable new `id`,
     `status: planned`, `issues: []`, flow diagrams, mockups, FRs, acceptance
     criteria), an epic entry (existing epic if it fits the sizing rules, else a new
     one), and every `spec.md` section the feature touches: `Terms`, feature map,
     architecture/data-model **diagrams**, data model, milestones.
   - **Change to a built feature** — never rewrite history into fiction: update the
     built feature file to keep describing current reality, and express the change as
     a **separate delta feature file** (new stable `id`, `status: planned`, referencing
     the built feature it modifies) with its own FRs and acceptance criteria. Always a
     separate file, never a delta section inside the built file: `spec-to-issues` gates
     on the file-level `status:`, so planned work inside a `built` file is skipped
     whole — silently, on a run that reads as clean.
   - **Retire a feature** — do not delete the file (`id`s are permanent, and
     spec-to-issues dedups on them). Set `status: retired` in its front-matter — from
     any state; spec-to-issues creates nothing for it — mark the feature map, move the
     epic entry accordingly, and record why in the `Changelog`. The file stays as the
     record of what the feature was. If removal requires engineering, that removal is
     itself a new planned feature.
3. **Keep the invariants.** Never renumber or re-`id` existing features; never edit
   `issues:` lists by hand; never silently regenerate a hand-edited mockup; keep
   `Terms` free of synonym drift.
4. **Review cycle.** Regenerate the rendered site (`python3
   docs/specs/render-spec.py`), open it, and run the same approve/revise loop as
   planner Phase 4 — including collecting `docs/specs/review-comments.md` if the user
   commented in the rendered pages, acting on each open comment and marking it
   resolved. A spec that was `approved` returns to `approved` only through the user's
   explicit approval of this round; record the round in `## Changelog`.
5. **Handoff.** Commit and push, then point at `/spec-to-issues` — its `id` dedup
   means only the new or changed `planned` work becomes issues.

## Refresh mode — migrate the package to the current format

Mechanical modernization after a plugin upgrade (the preflight digest's
plugin-version drift is the usual trigger). **The product content is frozen**: you may
restructure, generate, and backfill *form*; any gap that needs product knowledge
becomes a question or an open-questions entry, never an invention.

1. **Diff the package against the current contracts** —
   [`spec-format.md`](../project-planner/references/spec-format.md) and
   [`scaffold.md`](../project-planner/references/scaffold.md). Typical findings, oldest
   packages first:
   - No mermaid diagrams: draw the architecture flowchart, data-model erDiagram, and
     per-flow diagrams **from the existing prose**. Prose too thin to diagram → ask,
     or file it in `Open questions`; never guess a flow into a picture.
   - Hand-written `spec.html`: copy `render-spec.py` in, vendor
     `assets/mermaid.min.js`, delete the hand-written page, regenerate.
   - Single-page renderer (plugin ≤ 0.14.0): replace the project's copied
     `render-spec.py` with the skill's current one and regenerate — the render is now
     multi-page (`spec.html` index + `html/` leaf pages, `pages:` front-matter
     supported, in-page review layer). Commit `html/` and, when present,
     `review-comments.md` with the package; never leave them untracked.
   - Missing `docs/adr/` (template), `docs/external.md`, `.claude/rules/quality.md`,
     `.claude/rules/ste.md`: scaffold per `scaffold.md` — proposing before writing
     anything under `.claude/` or to `AGENTS.md`, as always.
   - Front-matter drift: missing `branch_model`, `visibility`, `spec_version`, `html_generated`,
     feature `id`s, or a `features:` list that disagrees with the directory. Ask for
     anything you cannot derive (a wrong `branch_model` guess would misroute every
     batch).
   - Orphaned mockups or dead mockup references; STE violations in headings and FRs.
2. **Apply, then report.** One pass, then a plain list: what was generated, what was
   moved, what was asked, what remains open. Add a `Changelog` entry naming the plugin
   version refreshed against.
3. **Approval stance.** A refresh does not change what the project builds, so an
   `approved` spec **stays approved** — provided every content-affecting fix went
   through an explicit question. If any did not fit that bar, drop to `draft` and run
   the review cycle.
4. **Commit.** Offer to commit (and push) the refreshed package as one commit; no
   spec-to-issues handoff — refresh never creates plannable work.

## Output checklist

- [ ] Mode(s) stated up front; refresh ran before change when both applied.
- [ ] No feature `id` renamed or renumbered; no `issues:` list hand-edited;
      `built` features still describe reality.
- [ ] Every new or changed `planned` item carries FRs, acceptance criteria, and its
      flow diagram; touched `spec.md` diagrams updated with the prose.
- [ ] `spec.html` + `html/` regenerated by `render-spec.py` after the last edit;
      `html_generated` stamped; any `review-comments.md` round fully resolved and
      committed.
- [ ] `## Changelog` has one entry per pass; approval status handled per mode.
- [ ] Refresh invented zero product content — every gap it could not fill mechanically
      is a recorded question.
