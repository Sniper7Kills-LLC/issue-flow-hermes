# issue-flow for Hermes

`issue-flow` runs a software project from its issue tracker. A project manager agent (the
PM) triages issues, groups them into batches, gives each issue to a worker agent, checks
every result with an independent agent, and merges only what passed. People stay in
control through labels, comments and pull request reviews.

This repository is the port of `issue-flow` to [Hermes Agent](https://hermes-agent.nousresearch.com/docs).

- Upstream: the Claude Code plugin `issue-flow` in
  [Sniper7Kills-LLC/claude-plugins](https://github.com/Sniper7Kills-LLC/claude-plugins)
  (this port tracks version 0.21.0).
- Codex port: [Crank-Git/issue-flow-codex](https://github.com/Crank-Git/issue-flow-codex).

The three harnesses share one protocol on the forge (GitHub or Gitea): the same labels,
branch names, comment prefixes and configuration file. A Claude Code PM, a Codex PM and a
Hermes PM can work in the same repository.

**Status: early.** The core loop ran end to end on a test repository (see
[What has run](#what-has-run)). The deploy stage, the review skills and the planning
skills are ported but have not all run. Read [Limits](#limits) before you use it.

## How it works

Each role is a Hermes profile. The PM is a chat session. Every other role runs as a card
on the Hermes Kanban board: one process for each card run, in its own git worktree.

```mermaid
flowchart LR
    operator([Operator]) <-->|chat, questions| pm

    subgraph hermes [Hermes on one machine]
        pm[PM session<br/>profile if-pm]
        board[(Kanban board<br/>one for each repository)]
        worker[Worker cards<br/>if-worker]
        checker[Checker cards<br/>if-checker]
        verifier[Verifier cards<br/>if-verifier]
        pm -->|cards.py| board
        board --> worker
        board --> checker
        board --> verifier
    end

    forge[(Forge<br/>issues, labels, PRs)]
    pm <-->|forge.py, gh or tea| forge
    worker -->|branch, PR, evidence| forge
```

The forge is the source of truth. A card holds the state of one run; a label and a comment
on the issue hold the state of the work. A new PM session rebuilds everything from the
forge and the board. Nothing is kept in agent memory.

### One issue, from ready to merged

```mermaid
sequenceDiagram
    participant PM
    participant W as Worker card
    participant C as Checker card
    participant F as Forge

    PM->>F: plan comment, status:in-progress
    PM->>W: cards.py launch (brief, tier)
    W->>F: branch issue/N-slug, draft PR, status:in-review
    W-->>PM: verdict ready-to-merge, with evidence for each criterion
    PM->>PM: gate: PR, practices, evidence
    PM->>C: cards.py check (detached worktree at the PR head)
    C-->>PM: each criterion met, unmet or unclear
    alt all criteria met
        PM->>F: squash-merge into the batch branch, status:batched
    else a criterion is unmet
        PM->>W: cards.py rework (one round)
        W-->>PM: new verdict
        PM->>C: check again
        Note over PM,C: still unmet: cards.py escalate (strong tier, once)
    end
```

When every member of a batch is merged into the batch branch, the PM opens one pull
request from the batch branch, runs the full suite, and waits for a human review.

### Roles

| Profile | Skill | What it does | Writes code |
|---|---|---|---|
| `if-pm` | `issue-flow-pm` | Triage, batches, gates, merges, the status issue | no |
| `if-worker` | `issue-flow-worker` | Builds one issue in its worktree and opens a PR | yes |
| `if-checker` | `issue-flow-checker` | Checks each acceptance criterion on the PR head. It never sees the worker's claims | no, guarded |
| `if-verifier` | `issue-flow-verifier` | Loads a deployed URL in a browser and reports | no, guarded |
| `if-auditor` | `issue-flow-auditor` | Sweeps the code for unfinished work (project review) | no, guarded |
| `if-explorer` | `issue-flow-explorer` | Walks a user flow in a browser (project review) | no, guarded |
| `if-scribe` | `issue-flow-scribe` | Writes the manual and smoke tests on a review branch | docs and tests only |

"Guarded" means a `pre_tool_call` hook ([`hooks/readonly-guard.py`](hooks/readonly-guard.py))
blocks file writes outside scratch directories, git state changes, forge writes and
`hermes` CLI writes. The guard is best effort, not a sandbox: it cannot see what a script
or a test suite does when it runs.

The `if-pm` profile also gets the planning skills: `project-planner`, `project-inherit`,
`spec-to-issues`, `spec-update`, `project-review` and `repo-mirror`.

### Model tiers

The PM chooses a tier for each issue when it plans it, and says why in the plan comment.

| Tier | Use |
|---|---|
| `light` | A mechanical issue with no design decision |
| `standard` | The default for workers, and the minimum for a checker |
| `strong` | One escalation for an issue that failed its check after a rework round |

A `light` worker that fails moves to `standard` first (`cards.py step-up`). That step is
not the escalation. The models behind the tiers are set for each repository in
`.issue-flow.hermes.json`.

## Install

Requirements: Hermes Agent 0.23.5 (the version this was built and tested on), Python 3.11
or later, `git`, and `gh` (GitHub) or `tea` (Gitea) logged in as the account the agents
act as.

```bash
git clone https://github.com/Sniper7Kills-LLC/issue-flow-hermes
cd issue-flow-hermes

./install.sh --dry-run --create-profiles          # prints every action, changes nothing
ISSUE_FLOW_MODEL_STANDARD=<your standard model> ./install.sh --create-profiles
```

The installer creates the seven profiles, copies each skill and its `SOUL.md`, registers
the guard for the four read-only roles, and switches off the toolsets a role must not
have (memory is off for every card role). It prints what is left to do by hand:

1. Approve the guard hook for each guarded profile. Hermes skips a hook that has no
   consent, without a message:
   `HERMES_HOME=~/.hermes/profiles/<role> hermes config set hooks_auto_accept true`,
   then `hermes hooks doctor` for that profile after its first card.
2. Set `kanban.review_dispatch: false` on the profile whose gateway runs the Kanban
   dispatcher (the default profile). The loop needs a card to stay in `review` until the
   PM acts.
3. Choose the PM's model: `hermes -p if-pm config set model <model>`.

`./install.sh --uninstall` removes the skills and the guard, and leaves the profiles and
their `SOUL.md` files.

## Use

For each repository:

1. Create a Kanban board with its default working directory on your clone.
2. Start a PM session in the clone and tell it what to do:

```bash
cd ~/src/your-repository
hermes -p if-pm
```

```
Load the issue-flow-pm skill and run it on this repository. Board: <board slug>.
```

On the first run the PM creates the labels, asks its configuration questions (how many
workers at once, batch size, who may merge, the model tiers) and writes
`.issue-flow.json` and `.issue-flow.hermes.json`. After that it works the issues labelled
`status:ready` and stops at the points you configured.

You answer its questions in the chat, or in a comment on the issue. The PM reads new
issues and comments at the start of a session, after each worker result and before every
merge. Nothing wakes it between sessions yet.

### The Projects page

`./install.sh --dashboard-plugin` installs a "Projects" page for both Hermes UIs. Enable its
backend once:

```bash
hermes plugins enable issue-flow-projects
```

Then switch the page on in the UI you use:

- **Desktop app, or the Webapp a gateway serves:** open **Capabilities → Plugins** and press
  **Rescan**. Find the row named **Projects** and switch on its **Desktop** column. Hermes
  ships the page of a plugin package switched off, so this step is needed once. "Projects"
  then appears in the sidebar.
- **Web dashboard (`hermes dashboard`):** restart the dashboard, or open
  `/api/dashboard/plugins/rescan` on it while signed in, and reload. "Projects" is a tab.

The page lists the registered projects by client, with each project's repository, board,
cards by status and usage. "Add project" registers a repository: it can clone it, creates
the Kanban board, and writes the board name into the repository's local configuration. With
a Discord channel id it also binds that channel to the project, so the PM in that channel
works on that repository only. The same actions are available from the command line:

```bash
python3 ~/.hermes/issue-flow/projects.py add --client acme --slug widgets --path ~/src/acme/widgets
python3 ~/.hermes/issue-flow/projects.py list --cards
```

The page shows state. It does not start or stop a PM.

### The scripts

The PM does not compose `gh` or `hermes kanban` calls by hand for anything these cover.
Each command checks what already exists and is safe to run again after a failure.

| Script | Purpose |
|---|---|
| `cards.py` | Every card state change with its trace on the forge: `launch`, `check`, `check-verdict`, `rework`, `checkpoint`, `step-up`, `escalate`, `answer`, `block-reason`, `verify`, `verify-verdict`, `review-card`, `finish` |
| `forge.py` | Status label swaps that leave exactly one `status:` label, comments, sub-issue links |
| `worktree.py` | Create and remove the worktree of a card |
| `preflight.py` | A digest of the repository and tracker state for the start of a session |
| `usage.py` | Tokens and estimated cost for each card run, by role and by model |

Their exact interface is in [docs/phase2-contract.md](docs/phase2-contract.md).

## What has run

On a private test repository, 2026-12-01 ([details](docs/exit-test-2026-12-01.md)):

- A three-issue batch from `status:ready` to an open batch pull request, with a checkpoint
  continuation, a merge conflict between members, and one escalation to the strong tier.
- Two single-issue batches on the light tier, one of them with the PM running headless.
- One deploy-verifier card against a local site. It reported real faults.

Card runs of those tests and of the platform spike before them, from `usage.py` (Hermes's
own estimate at API prices):

| Role | Runs | Requests | Estimated cost |
|---|---|---|---|
| worker | 11 | 125 | $3.26 |
| checker | 8 | 45 | $0.56 |
| verifier | 1 | 7 | $0.15 |

One strong-tier run was $1.68 of the worker total. A light-tier worker run cost $0.02 to
$0.03. The PM session is not in these numbers and costs more than its cards.

## Limits

- **Not shown in a live run yet:** a rework round after a failed independent check; a
  worker question answered by the operator; the light-to-standard step; a fix worker; the
  project review with its three roles; the planning skills.
- **Gitea:** the command forms come from the upstream reference only. Nothing ran against
  a Gitea server.
- **Events:** a card created through the CLI does not wake the PM session. The PM keeps a
  background watch on the board.
- **One machine:** the board, the worktrees and the profiles are local. Two operators
  coordinate through the forge, as with the other harnesses.
- **Browser:** one browser-driving card at a time (verifier or explorer).
- **Discord:** the channel binding is written and tested against a temporary Hermes home.
  No bot was connected, so no project channel has been used yet.
- **`repo-mirror`** needs `git-filter-repo`, and its test is skipped when that is missing.

## Development

```bash
python3 -m unittest discover -s tests      # standard library only, no network
python3 scripts/upstream_sync.py --check   # every upstream file is accounted for
```

`upstream.lock` records, for each file of the upstream plugin, whether this port copies
it unchanged, patches it, rewrites it or drops it. On a new upstream release,
`scripts/upstream_sync.py --to <tag>` updates the unchanged copies and writes a report of
what changed in the others.

Documents:

- [Design](docs/design.md)
- [Script contract](docs/phase2-contract.md)
- [Hermes capabilities the design depends on](docs/hermes-capabilities.md)
- [Platform spike](docs/spike-2026-12-01.md) and [exit test](docs/exit-test-2026-12-01.md)
- [Handoff: current state and open items](docs/HANDOFF.md)

## License

MIT. See [LICENSE](LICENSE). `worktree.py` and `upstream_sync.py` are adapted from the
Codex port by Crank-Git.
