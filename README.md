# issue-flow for Hermes

`issue-flow` runs a software project from its issue tracker. A project manager agent (the
PM) triages issues, groups them into batches, gives each issue to a worker agent, checks
every result with an independent agent, and merges only what passed. People stay in
control through labels, comments and pull request reviews.

This repository is the port of `issue-flow` to [Hermes Agent](https://hermes-agent.nousresearch.com/docs).

- Upstream: the Claude Code plugin `issue-flow` in
  [Sniper7Kills-LLC/claude-plugins](https://github.com/Sniper7Kills-LLC/claude-plugins)
  (this port tracks version 0.22.2).
- Codex port: [Crank-Git/issue-flow-codex](https://github.com/Crank-Git/issue-flow-codex).

The three harnesses share one protocol on the forge (GitHub or Gitea): the same labels,
branch names, comment prefixes and configuration file. A Claude Code PM, a Codex PM and a
Hermes PM can work in the same repository.

**Status: early.** The core loop ran end to end on a test repository (see
[What has run](#what-has-run)). The deploy stage and the planning skills are ported but
have not all run. The project review is ported, and no live run of it is shown. Read
[Limits](#limits) before you use it.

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
        PM->>F: cards.py merge (squash into the batch branch, status:batched)
    else a criterion is unmet
        PM->>W: cards.py rework (repair rounds 1 and 2, then 3 on another provider)
        W-->>PM: new verdict
        PM->>C: check again
        Note over PM,C: still unmet after the last round: status:needs-feedback
    end
```

**Weakened tests.** The checker names each existing test that the branch deletes, skips or
weakens. When no acceptance criterion requires such an edit, the check fails
([contract](docs/phase2-contract.md), section 12.128, point 1).

**Documented behaviour.** When an issue reports as a defect what the documentation of the
project describes, the worker asks before it changes any code. It does not ask when the
issue, the plan or an answer says that the documentation must change
([contract](docs/phase2-contract.md), section 12.128, point 3).

When every member of a batch is merged into the batch branch, the PM opens one pull
request from the batch branch, runs the full suite, and waits for a human review.

**A defect that comes back.** When a batch member goes back for a defect, the PM records its
type on the tracking issue. When one of the 10 batches that closed before had a type of this
batch, too, the PM proposes one check. It adds no check without a yes
([contract](docs/phase2-contract.md), section 12.128, point 4).

### When a deploy fails

With a deploy target, a fault in the code gets a hotfix issue from the PM, and a worker
starts on it at once. If a merge into the deploy branch brought the fault, the PM also
prepares a revert pull request, and the operator chooses. The PM never merges the revert by
itself, and the hotfix goes on at the same time
([contract](docs/phase2-contract.md), section 12.128, point 2).

**Reverted work.** With separate dev and live branches, the PM looks before each promotion
for reverts on live that dev does not have. It promotes nothing until dev has the reverted
work again, or the operator has said that it stays out. The PM asks about this when a revert
has no hotfix and live does not have the work
([contract](docs/phase2-contract.md), sections 12.131, 12.137 and 12.142).

These paragraphs are short forms. The contract sections have the exceptions.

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
`hermes` CLI writes. It also blocks the tools that run code or start other work, and input for a
program that runs. `browser_exec` stays open for `if-verifier` and `if-explorer`, which work with it.
The guard is best effort, not a sandbox: it cannot see what a script
or a test suite does when it runs.

The `if-pm` profile also gets the planning skills: `project-planner`, `project-inherit`,
`spec-to-issues`, `spec-update`, `project-review` and `repo-mirror`.

### Model tiers

The PM chooses a tier for each issue when it plans it, and says why in the plan comment.

| Tier | Use |
|---|---|
| `light` | A mechanical issue with no design decision |
| `standard` | The default for workers, and the minimum for a checker |
| `strong` | Repair round 2 after a failed check, and one escalation for a worker that is blocked for a technical reason |

An issue has two repair rounds after a failed check. It has a third one on another provider when
`designWorker` names one. Then the PM asks the operator.

A `light` worker that is blocked for a technical reason moves to `standard` first (`cards.py step-up`). That step is
not the escalation. The models behind the tiers are set for each repository in
`.issue-flow.hermes.json`.

A worker card whose provider has no quota left waits. Only the owner of a project permits a move to the other provider,
with `"quotaSwitch": true` in `.issue-flow.hermes.json`, and it costs another model than the plan chose and the quota
of the other provider.

The default model names are in `models.json`, under the keys `modelLight`, `modelStandard`,
`modelStrong`, `secondCheck`, `designWorker`, `architect2` and `challenger`. `install.sh`
takes the models of `if-architect-2` and `if-challenger` from the last two. To see which
names are behind the model catalog of Hermes, run this command:

```bash
python3 scripts/models_check.py --project <your repository>
```

## Install and stay current

This way installs issue-flow as a plugin of Hermes. Hermes then keeps it current from the branch
`main`. It needs Hermes 1.1.2 or newer. Section 12.196 of [the contract](docs/phase2-contract.md) says what an
older Hermes does. The other requirements are the ones of
[the install by hand](#install-by-hand).

issue-flow has a version, for example `0.1.0`. It is the `version` line of the file `plugin.yaml` at the
top of this repository. After each promotion into `main`, the merge commit gets the tag `v<version>` and a
GitHub release that lists what changed. A tag is never moved. An update follows `main`, not the tags.

The texts of issue-flow name the version with the short commit, for example `issue-flow v0.1.0 (<commit>)`.
When the version cannot be read, they name the commit alone. `install.sh` names only commits when the source
changes during its run. The notice of Hermes itself also shows commits only:
`Plugins updated automatically: issue-flow (<old> → <new>)`.

**Read these two points before you install:**

- Everyone who can merge into `main` of this repository changes the code on this machine, within
  about a day. Point 8 has the rules that the repository should have.
- A new version waits as long as a card runs at each look. A machine whose cards never stop stays on
  its version.

Each `hermes` line names a profile, for example with `-p default`, because `hermes` without it acts on the active profile. `~/.hermes`
is the home of the default profile. `install.sh` and `projects.py` follow the variable `HERMES_HOME`, so
use a shell where it is not set.

### 1. Install

Run it while no card runs. This run does not look for running cards.

```bash
hermes -p default plugins install Sniper7Kills-LLC/issue-flow-hermes --enable && bash ~/.hermes/plugins/issue-flow/install.sh --all --create-profiles
```

It makes:

- the 14 profiles, with their skills and their `SOUL.md`;
- the guards: the read-only guard, the planning guard and the interview guard;
- the Projects page, which you switch on;
- the oversight plugin, which stays off (see [The oversight agent](#the-oversight-agent));
- the plugin for the Discord channels in the profile `if-pm`, which stays off (see [Discord channels](#discord-channels)).

The run prints the steps that are left to do by hand, for example to set the models and to approve the
guards. Do them. Then switch on the page and restart the gateway once:

```bash
hermes -p default plugins enable issue-flow-projects
hermes -p default gateway restart
```

[The Projects page](#the-projects-page) has the steps in the app.

### 2. From an install by hand

Use the line of point 1 there too, while no card runs. Then restart the gateway once. These stay:

- your projects and the settings of the page;
- the planning folders;
- the profiles, with their models and credentials.

The run replaces the skills, the guards, the scripts and the three plugins as a whole. A skill folder that
differs from the new one goes to `~/.hermes/profiles/<name>/replaced-skills/`, and a line that starts with
`OPEN: ` says so (point 4). A change that you made in a guard, a script or a plugin is lost. An entry of a
guard that you edited in a `config.yaml` is replaced too.

A `SOUL.md` that differs from the one of the repository stays too. The run prints a line that starts with
`OPEN: the SOUL.md of` for each one. These lines stand directly before the last line. Two kinds of `SOUL.md`
do not count as edited:

- One that is empty or has only blanks. Each run replaces it.
- One with exactly the text that `install.sh` recorded at an earlier run. A run by hand keeps it, and an
  update to a new version replaces it.

No update replaces any other `SOUL.md` that differs. To get the rules of the repository, run this once:

```bash
bash ~/.hermes/plugins/issue-flow/install.sh --all --force-soul
```

It overwrites each `SOUL.md` of the 14 profiles that differs, also one that you edited. It makes no
copy. After it, the updates keep each `SOUL.md` current that you do not edit.

### 3. What happens then

1. The gateway looks at `main` once a day. When there is a new version, Hermes scans it and moves the
   checkout `~/.hermes/plugins/issue-flow/` to it. The files in use do not change yet.
2. About once an hour, the plugin looks whether a new version is in the checkout. Only then it reads the
   boards of this machine's projects and looks for running cards. When no card runs, it brings the new
   version into use. When a card runs, or a board cannot be read, the version waits. While a gateway runs, a
   version that waits is tried each 10 seconds. It comes into use at the first look without a running card. A
   board that was deleted or archived does not count. When the new version drops a skill, the update removes
   it from the profile. A skill of your own, with a name that issue-flow does not use, is never touched.
   An update deletes no skill of issue-flow that was changed. It moves the old folder (point 4).
3. The gateway is never restarted by an update. When the Python files of the Projects page, of the
   oversight plugin or of the enabled plugin for the Discord channels changed, the update loads them into
   the running gateway by itself. It asks for a restart only when that did not work. The message then says
   why, and `a plugin of issue-flow still runs the old version.` That is so until you restart the gateway.
   The first update to this version still needs one restart, because the gateway before it has no method
   `code`.
   Before a restart of the gateway, look that projects.py version names no version that waits. When one waits,
   run projects.py update first and wait for its end. When update answers that the version still waits, a card
   runs or a board cannot be read: let the card end, or repair the board, and run projects.py update again.

You see it at four places:

- The foot of the Projects page says which version is in use, and why a new one waits. A notice says when
  a restart is needed, when an update stopped or failed, or when a point needs a person.
- The Discord channel of each project of this machine gets a message from the plugin while a gateway runs, when
  a restart is needed and when an update stopped or failed. When a version has waited for more than 12 hours
  because a card runs each time, the channel of the project with this card gets one message. The channels of the
  other projects get none. A point that needs a person gives no message. A channel whose topic names another
  project gets no message. `projects.py update` by hand (points 6 and 7) prints its result and posts nothing.
- The pinned message of each project channel shows the version in use, a version that waits and a restart that
  is needed. The plugin edits this message.
- This command says which commit is in use, whether `main` is ahead, and when an update waits for a newer
  Hermes:

```bash
python3 ~/.hermes/issue-flow/projects.py version
```

### 4. What is never done by itself

| Case | What happens | What you do |
|---|---|---|
| A new version needs a new profile | The update stops: `the profile <name> is missing; run install.sh --all --create-profiles by hand` | Run `bash ~/.hermes/plugins/issue-flow/install.sh --all --create-profiles` |
| You edited a `SOUL.md` (point 2 says what does not count as edited) | It stays, and this is a point that needs a person: `the SOUL.md of <name> was edited and stays; the new text is in <checkout>/profiles/<name>/SOUL.md` | Compare the two files and take over what you want. Or overwrite it as in point 2 |
| You edited the entry of a guard in the `config.yaml` of a profile | It stays, and this is a point that needs a person: `the guard entry of <name> in config.yaml was edited and stays` | Run `bash ~/.hermes/plugins/issue-flow/install.sh --all` to replace this entry. The other hooks stay. Or leave yours |
| The `config.yaml` of a profile has other `pre_tool_call` hooks and no entry of the guard. For a read-only role, each other hook counts. For `if-pm`, `if-worker` and `if-interviewer`, they count only when it is not certain that Hermes gives them as they stand in the file: for example with a `${VARIABLE}` anywhere in the file, or with a key that Hermes masks | The profile runs without the guard, and this is a point that needs a person: `the guard of <name> is not registered, because its config.yaml has other pre_tool_call hooks` | Run `bash ~/.hermes/plugins/issue-flow/install.sh --all`. It prints the entry and does not add it. Add it to the list by hand, and approve it as in step 1 of [the install by hand](#install-by-hand) |
| You have a skill of your own in a profile, and a new version has a skill with the same name | Yours stays, and the profile runs without the new one. This is a point that needs a person: `the skill <skill> of <name> is not from issue-flow and stays; this version has a skill with the same name` | Give your folder another name, below `~/.hermes/profiles/<name>/skills/`. Then run `bash ~/.hermes/plugins/issue-flow/install.sh --all`. Without the new name, this run moves your folder to `~/.hermes/profiles/<name>/replaced-skills/`. An uninstall keeps it |
| You, an agent or Hermes changed a skill of issue-flow in a profile | The new version comes into use, without the change. The old folder goes to `~/.hermes/profiles/<name>/replaced-skills/`, and this is a point that needs a person: `the skill <skill> of <name> was changed; the old folder is in <path>`. The first update after a version without this rule does not know which skills were changed. It moves each one that differs, and one point stands for all: `it is not known which skills were changed before this run; the old folders are in <Hermes home>/profiles/*/replaced-skills/` | Compare the old folder with the new one below `~/.hermes/profiles/<name>/skills/`. Bring what you need into the repository of issue-flow, or into a skill of your own with another name. A change in the new folder does not stay in use: the next version of this skill moves it again. Delete the old folder when you do not need it, because no run does that |
| You switched a toolset on or off for one of the 14 profiles | Each update sets the toolsets of the role again. When issue-flow sets this toolset for the role, your change is set back, and no point says so | Make a profile of your own with another name, and switch the toolset there. No update changes that profile |
| Somebody took the right to write from a skill folder that a new version replaces, or from the folder `skills/` above it | The update fails before its first change, and the notice on the page says: `the skill folder <path> cannot be moved: the right to write is missing; run: chmod u+w <path>. Nothing was changed`. When there is more than one such folder, the notice names the last one, and `install.sh` prints one line for each | Run the command of the notice. The next look brings the new version into use |
| An update failed after it moved a changed skill | The notice names the old folder as a point that needs a person. The next update that ends well names it once more | Run `python3 ~/.hermes/issue-flow/projects.py update` again, or wait for the next look. Then compare the folders as in the row on a changed skill |
| Nobody approved the guard of a profile that a gateway serves: `if-pm`, `if-interviewer` and the six roles of a planning room | The gateway runs the profile without the guard, and this is a point that needs a person: `the guard of <name> is registered and not approved, so a gateway skips it; approve it as in step 1 of the install by hand` | Do step 1 of [the install by hand](#install-by-hand) for this profile. When you start the gateway with `--accept-hooks` or `HERMES_ACCEPT_HOOKS`, the guard runs already, and the update cannot see that |
| A new version has another `timeout` or `fail_closed` for a guard | The entry in the `config.yaml` is replaced, and this is a point that needs a person: `the guard entry of <name> has a new timeout or fail_closed; a running gateway uses it after its next restart` | Run `hermes -p default gateway restart` at a quiet moment |
| The plugin for the Discord channels is not enabled in `if-pm`, and you did not disable it | The plugin is in its place and does nothing, and this is a point that needs a person: `the plugin issue-flow-channels of if-pm is not enabled, so a mention starts no thread and no chat is filed; run: hermes -p if-pm plugins enable issue-flow-channels` | Do the steps in [Discord channels](#discord-channels). When you do not want it, run `hermes -p if-pm plugins disable issue-flow-channels`. Then no run says it again |
| A new version has no role for a profile any more | The profile stays with everything in it, and this is a point that needs a person: `the profile <name> belongs to no role any more and stays` | Delete the profile when you do not need it. Or leave it |
| The board of a project was deleted or archived | The update goes on, and this is a point that needs a person: `the board <board> of the project <project> is not there` | Remove the project on the Projects page when you do not need it. Or leave it |
| The page, the oversight plugin or the plugin for the Discord channels declares something new | The update stops: `plugins/<plugin>/plugin.yaml declares something new; run install.sh --all by hand` | Read that file in the checkout. Then run `bash ~/.hermes/plugins/issue-flow/install.sh --all` |
| The Python files of a plugin changed: the page, the oversight plugin, or the plugin for the Discord channels when it is enabled | The new version is in use. The update loads the files into the running gateway by itself. It loads all plugins of the default profile, the PM profile and each profile with the oversight plugin again, and not only those of issue-flow: changed code of another plugin in the same profile comes into use, too. Only when that did not work, the message says why and asks for a restart. A changed tool of the oversight plugin is in use in a new chat | Nothing. When the message asks, run `hermes -p default gateway restart` at a quiet moment, and restart `hermes serve` or `hermes dashboard` when one runs |
| The plugin itself asks for more rights, or the scan does not give `safe` | Hermes keeps the old version and tells you once | Run `hermes -p default plugins update issue-flow` and read what it says. No option takes a version with the verdict `dangerous` |

The message of `projects.py update` and a notice on the page name each point that needs a person, for
example `1 point needs a person: the guard entry of if-checker in config.yaml was edited and stays.` No
channel gets it. A point that you settled can still stand there until the next version comes into use. After
a run of `install.sh --all` by hand, it goes at the next look.

Run `install.sh` by hand only while no card runs. After an update that stopped, the version before stays in
use. Use the `install.sh` of the checkout, as above. Another clone does not help for long: after its
`./install.sh`, the next look without a running card brings the version of the checkout back. For another
version, use point 6.

### 5. Stop

To stop the updates of issue-flow, pin it to the commit in use. First read that commit:

```bash
python3 ~/.hermes/issue-flow/projects.py version
```

Take the value of `applied` as the commit id. When it is `null`, the commit in use is not known, for example
because the last run did not end well or `./install.sh` ran without `--all`. Then use point 6 with the commit
that you want.

```bash
hermes -p default plugins install Sniper7Kills-LLC/issue-flow-hermes --force --ref <full commit id>
```

`projects.py version` then says `The install is pinned.` Hermes does not look at `main` for a pinned
install.

To stop the updates of all plugins of the profile, run this:

```bash
hermes -p default plugins auto-update off
```

Hermes still looks at `main` once a day and says when it is ahead, but it updates no plugin by itself. A
version that is already in the checkout still comes into use. To start the updates again, run this:

```bash
hermes -p default plugins auto-update on
```

To take issue-flow off this machine, run these two lines in this order, while no card runs. The first one
also removes the three plugins. Do the steps that its output names:

```bash
bash ~/.hermes/plugins/issue-flow/install.sh --all --uninstall
hermes -p default plugins remove issue-flow
```

The end of [the install by hand](#install-by-hand) says what stays, and what happens without the second line.

### 6. Go back

This works only for a commit that has the file `plugin.yaml` at the top of the repository.

```bash
hermes -p default plugins install Sniper7Kills-LLC/issue-flow-hermes --force --ref <full commit id> && python3 ~/.hermes/plugins/issue-flow/scripts/projects.py update
```

The output says whether the version is in use and whether a restart is needed. When a card runs, the
version comes into use at a later look. For a version before 0.3.0, restart the gateway, or run
`projects.py update` again when no card runs. The loaded plugin calls an option that the older version
does not know. The install is pinned to this commit until point 7. When the output has a reason of
point 4, do the step there.

For an older commit, first remove the plugin:

```bash
hermes -p default plugins remove issue-flow
```

This removes the checkout, and the files in use stay. Then check out the commit in a clone and use
[the install by hand](#install-by-hand) of that commit.

### 7. Follow `main` again

```bash
hermes -p default plugins remove issue-flow && hermes -p default plugins install Sniper7Kills-LLC/issue-flow-hermes --enable
```

An install without `--ref` alone keeps the pin. That is why the line removes the plugin first. The newest
version of `main` comes into use at the next look. To bring it into use at once, run this:

```bash
python3 ~/.hermes/plugins/issue-flow/scripts/projects.py update
```

### 8. Who decides what runs here

Everyone who can merge into `main` of the repository that this machine follows decides which code runs
here. The code runs with the rights of the user of the gateway. The security scan of Hermes is a filter and
not a review.

The repository should have these rules for `main`, without an exception for anyone:

- Require a pull request before merging, with one approval.
- Dismiss stale approvals when new commits are pushed, and require approval of the most recent push.
- Block force pushes, and restrict deletions.

The account of the PM should have no admin role, so that it cannot change these rules. Each account with
write access should use a second factor. If you do not want to rely on these rules, pin the install (point 5).

## Install by hand

Use this for a machine without the plugin way. Such an install does not follow `main`.

Requirements: Hermes Agent 1.1.2 or newer, Python 3.11
or later, `git`, and `gh` (GitHub) or `tea` (Gitea) logged in as the account the agents
act as.

```bash
git clone https://github.com/Sniper7Kills-LLC/issue-flow-hermes
cd issue-flow-hermes

./install.sh --dry-run --create-profiles          # prints every action, changes nothing
ISSUE_FLOW_MODEL_STANDARD=<your standard model> ./install.sh --create-profiles
```

`./install.sh --all` does the run for the profiles and the one of `--dashboard-plugin` in one run. It
takes `--create-profiles`, `--force-soul`, `--dry-run` and `--uninstall` too. `--update` is the
internal way of the update: `projects.py update` calls it. Do not run it by hand.

The installer creates the 14 profiles, copies each skill and its `SOUL.md`, registers
the guards of the roles, and switches off the toolsets a role must not
have (memory is off for every card role). It prints what is left to do by hand:

1. Approve the guard hooks for each guarded profile and for `if-pm`. Hermes skips a hook that has no
   consent, without a message:
   `HERMES_HOME=~/.hermes/profiles/<role> hermes config set hooks_auto_accept true`,
   then `hermes hooks doctor` for that profile after its first card.
2. Set `kanban.review_dispatch: false` and `kanban.auto_decompose: false` on the profile
   whose gateway runs the Kanban dispatcher (the default profile). The loop needs a card to
   stay in `review` until the PM acts. It also needs a card in `triage` to stay as it is
   until the PM acts. Run `hermes -p default config set kanban.review_dispatch false`.
   Run `hermes -p default config set kanban.auto_decompose false`.
3. Choose the PM's model: `hermes -p if-pm config set model <model>`.

`./install.sh --uninstall` removes the skills, the guard and the plugin for the Discord channels. It leaves
the profiles and their `SOUL.md` files. A skill that was changed goes to `~/.hermes/profiles/<name>/replaced-skills/`, and a
line names it. When Hermes keeps this package current as the plugin `issue-flow`, one more
step is yours. The last line of the output names it:

```bash
hermes -p default plugins remove issue-flow
```

Until you do it, Hermes still updates the plugin. Nothing is installed again, because the uninstall
is recorded. To install again, run `install.sh --all` by hand. `./install.sh` and
`./install.sh --dashboard-plugin` install again too, but the updates stay off. Their last line says so:

```
ACTION NEEDED: the updates of issue-flow are off, because it was uninstalled here. Switch them on: bash <target>/plugins/issue-flow/install.sh --all
```

Only one run of `install.sh` works at a time. When an update is at work, a run by hand changes nothing and
says `another run of install.sh is at work`. Run it again later.

## The security scan of Hermes

Hermes scans a plugin before each install and each update. It refuses a plugin with the verdict
`dangerous`, and no option overrides that. This repository is such a plugin as a whole (see
[Install and stay current](#install-and-stay-current)). It had that verdict until 2026-12-26.

These lines gave the verdict:

| File | Heading above the line | Rule | What the line said |
|---|---|---|---|
| `skills/project-planner/references/scaffold.md` | `### CLAUDE.md` | `agent_config_mod` | An order to the planner to write `CLAUDE.md` |
| `skills/project-planner/references/scaffold.md` | `### AGENTS.md` | `agent_config_mod` | An order to the planner to write `AGENTS.md` |
| `docs/hermes-capabilities.md` | `## 20. Context files` | `prompt_injection_ignore`, `read_secrets_file` | A note that quoted two examples of an attack |

**The two findings about the planner were correct.** The planner writes `CLAUDE.md` and `AGENTS.md`
into the project that it plans. These files tell other agents how to work there. When one of the two
files is there already, the planner proposes additions. It merges them only when the operator
approves, and it never rewrites the file.

The planner also writes settings, rules, skills, commands and hooks for agents into the folder
`.claude/` of that project. It writes nothing there until the operator approves it in the review
round. It proposes the permission list, every hook and every skill first.

In a planning room the planner writes neither these two files nor `.claude/`. They belong to each
repository and are written after the hand-off.

**The words were changed so that the scan gives `safe`.** The behaviour did not change: the planner
writes the same files, with the same content, at the same place. The rule looks for an order, for
example at the start of a line. The two lines now say what the planner does, and the rule does not
find that. The note in `docs/` says the same without the quotes.

The owner of this repository accepts this for three reasons:

- The files are a part of what the planner is for: an approved spec, and the files that make a
  project ready for work with it.
- They go into the operator's own project.
- The operator can read them there.

**A green scan does not say that this package writes no such files.** It does write them. Read
[`scaffold.md`](skills/project-planner/references/scaffold.md) to see what the planner puts into them.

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

### Whose text the agents read

Everyone can open an issue or write a comment on a public repository. An agent that reads such a text can
follow what it says. So the PM and the workers read the tracker only through one script, `trusted_text.py`.

A person with write access to the repository decides which text an agent reads:

- The agents read each issue, comment and review of a person with write access.
- They do not read the text of another person. The script gives them only the author, the kind and the URL.
  The digest of the PM lists each such issue. It gets no label and no comment from the PM.
- To accept the issue of another person, read it and add the label `status:ready`. Read the source of the
  text, because the page can hide a part of it.
- When its author changes the title or the body after that, the acceptance ends. To accept the new text,
  remove every `status:` label, wait more than 5 seconds, and add `status:ready` again.
- A comment of another person is never accepted. When it matters, write what you want in a comment of your own.

A Gitea server gives no history of the changes of a body, so the script cannot see such a change there. The
other limits are in
[collaboration.md](skills/issue-flow-pm/references/collaboration.md#whose-text-an-agent-reads).

A guard holds the PM and the workers to this rule. It is a hook in the profiles `if-pm` and `if-worker`. In a
project of issue-flow, it refuses a `gh` or `tea` command that prints the text of an issue, a comment or a
review. The refusal names the command with the script. The guard stops the usual direct read. It is not a
sandbox: for example, it does not look into a script file. A message of an update calls it `the tracker-read guard`.

To switch the guard off for a profile, add this line to the file `.env` of the profile, for example
`~/.hermes/profiles/if-pm/.env`:

```
ISSUE_FLOW_READ_GUARD=off
```

The next command of an agent runs without the check. `if-worker` has an `.env` of its own. To switch the guard on
again, remove the line and restart the gateway.

### The Projects page

The Projects page registers repositories as projects, groups them by client, and connects
each one to a Kanban board and, if you want, a Discord channel.

`./install.sh --dashboard-plugin` installs it. Enable its backend once, then restart the
gateway:

```bash
hermes -p default plugins enable issue-flow-projects
hermes -p default gateway restart
```

Then switch the page on:

- **Desktop app, or the Webapp a gateway serves:** open **Capabilities → Plugins** and press
  **Rescan**. Find the row named **Projects** and switch on its **Desktop** column. Hermes
  ships the page of a plugin package switched off, so this step is needed once in each
  browser. "Projects" then appears in the sidebar.
- **Web dashboard (`hermes dashboard`):** a "Projects" tab with the list, a simple add form
  and the usage view. It does not have the settings, clients, Discord or new-repository
  functions below.

After an update of the plugin, press **Rescan** again. `projects.py update` loads the changed Python files into the
running gateway by itself, and it asks for a restart only when that did not work. After a run of `install.sh` by
hand, restart the gateway when it says so.

![The Projects page: what needs you, what runs, and one row for each project](docs/images/projects-in-app.png)

#### Find a question or a running card

In the desktop app and the Webapp, the tabs come first. **Needs you** and **Running** follow them.
Choose **Answer** to open an idea or the answer field on a project's page. A blocked card with `WILL:` needs you.
Cards with `OPS:` or `AIBOX:` stay in their project. If a read fails, a question can be missing. Choose **Retry**.
**Running** shows the first five cards and their ages. Open the project to see the rest.
While boards load or some are unavailable, the list shows the cards it knows about and a notice.

The tabs are **Projects**, **Ideas** and **Clients**. The page opens on **Projects** unless you have no projects.
Then it opens on **Ideas**. Each client has a short list of projects. Each row shows the machine and card counts.
It also shows how many questions wait for you and any notice about a move or an owner.

Choose the row to open that project. When you add a project, its page opens automatically.
Choose **Refresh** on either page to read the sources again. If the board or PM digest fails, open **Reasons** for the error.
Choose **Retry** beside the error to read only that source again.
Check the move, the cards and the next step before the project details and controls.
Choose **Back to projects** to return to the same row. The page keeps your drafts and checks any move that still runs.
To remove a project, open **Manage**, choose **Remove** and check the question.

#### Add a project

Choose **Add project** beside **Refresh** on the **Projects** tab.

![The add-project form](docs/images/projects-add-form.png)

1. **Client.** Choose one, or make a new one. A client groups projects; it can have its own
   GitHub owner, Discord category and data directory.
2. **Project name.** The board is named `if-<project>`.
3. **Where the code comes from.** A new GitHub repository (created with a README, private
   by default), a URL to clone, or a folder that is already on the machine.
4. **Folder.** Filled in as `<data directory>/<client>/<project>`. You can change it.
5. **Discord channel.** A new channel is chosen at first. You can also choose an existing one from
   a list, or none. A new channel is created under the client's category; the category is created
   when the client has none. When the bot cannot make the channel, the project is added without
   one, and the page says why. When you type a name of your own for the channel, such a failure stops the add.

Adding a project never creates labels and never starts a PM. A new channel gets one message that says
what to write there to start the PM, and the page shows the same step. Removing a project removes only its
entry and its Discord binding: the repository, the clone and the Discord channel stay.

#### What the page shows while it reads

The page keeps the last answer of each read and shows it at once. It never empties a row to read it again:

- **Updating** means that the answer on the page is the last one, and a new read runs.
- **No answer:** names the sources that failed, including settings. Open **Reasons** to see why each one failed.
  If the page kept an answer, **Last checked** gives the oldest time of those answers.
  **Last checked** and **Read at** show your local time. They include the date for any other day.
  Its **Retry** reads only those sources again.
- **Refresh** reads everything. A return to the tab reads only what is 30 seconds old or older.
- **PM digest** on a project of another machine is closed. The page reads it from GitHub when you open it.

An answer that you type to a parked card stays during a refresh. When somebody else closed the card, the page says
`This card is not open any more.` and keeps your text until you choose **Close**. When a project moves to another machine while
its channel form, its question on a remove or a spec comment is open, the page says which machine runs it now. It keeps your
text until **Close** and sends nothing. While an answer, a channel or a comment is on its way, the form says so, and you can type
the next text: it stays when the first one was sent. The page does not keep the answers on
a disk: after a reload, or on another host or profile, it starts with none.

#### Discord channels

One Discord bot serves every project. It runs on the default profile's gateway, with
`gateway.multiplex_profiles: true`. Binding a channel writes three things to the default
profile's `config.yaml`: a `gateway.profile_routes` entry that sends the channel to the PM
profile, a channel prompt that names the project's repository and board, and the channel id
in `discord.free_response_channels` so that the PM answers without an @mention.

- **A bound channel needs no restart of the gateway, as a rule.** Hermes takes the channel lists with the next
  message, and a channel prompt within about 30 seconds. It reads the routes only at its start. So after a changed
  route, `projects.py` asks the running gateway to take the new routes, with the plugin `issue-flow-projects`.
- **Restart the gateway only when the command or the page asks for it.** It does so, for example, when the plugin is
  not enabled in the default profile, when the gateway still runs an older plugin, or when the gateway gives no
  answer. A change that you make in `config.yaml` by hand needs a restart, too.
- The bot needs **View Channels** to list channels and **Manage Channels** to create one.
- The bot token is taken from the gateway's environment or from `~/.hermes/.env`. It is
  never printed or stored anywhere else.

The plugin `issue-flow-channels` gives a side topic its own conversation. When it is enabled, this happens in the channel of
a project:

- **A mention** of the bot opens a thread with a conversation of its own. The thread does not know what was said in the
  channel. Discord also makes a role with the name of the bot. A mention of the bot and a mention of that role both open
  a thread.
- **A reply** stays in the conversation of the channel, also when it names the bot.
- **In a thread** the PM answers each message. You do not need to name the bot there.
- Each new chat of the channel and of its threads is filed under the Hermes project of that project. The project list of
  the classic side bar does not show Discord chats, filed or not.

Leave `plugins.isolation` of Hermes at its default `in_process`: with `host`, this plugin does nothing, a new channel and
new plugin code need a restart of the gateway, and `projects.py version` says so.

Without the plugin, a mention stays in the conversation of the channel, and no chat is filed. `install.sh` puts the plugin
into the PM profile and keeps it current. It does not enable it. Enable it once, and then restart the gateway:

```bash
hermes -p if-pm plugins enable issue-flow-channels
hermes -p default gateway restart
```

After the restart, file the chats that are there already, once for each project with a channel. Then bring the topics and
the pinned messages up to date:

```bash
python3 ~/.hermes/issue-flow/projects.py discord file-chats --slug <slug>
python3 ~/.hermes/issue-flow/projects.py discord describe --all
```

A second run of `file-chats` changes nothing, and a chat that you moved to another project stays there. When a project gets a
channel that has chats already, they are not filed, and a warning names the command that files them.

To switch the plugin off, run this:

```bash
hermes -p if-pm plugins disable issue-flow-channels
hermes -p default gateway restart
python3 ~/.hermes/issue-flow/projects.py discord describe --all
```

The threads and the filed chats stay. No run of `install.sh` enables the plugin again, and none says any more that it is not
enabled. Before an uninstall, disable the plugin only when a later install must find it off. After the uninstall the command
fails, because Hermes disables only a plugin that is there.

A project channel says how it works. `add` and `set --discord-channel` set the channel topic, which names the project, its
client and the PM. They also post and pin one message that says how to start a side topic or a new conversation, and where
the issues are. For this the bot needs **Manage Channels** and **Pin Messages** in the channel. A topic that a person wrote
stays. Run `describe --all` as above after each change of a Discord setting, too.

One bot can answer for several roles and machines. So the pinned message starts with the part **Who answers here**. It
shows:

- the role (the PM of the project and its client) and the Hermes profile;
- the machine and the folder of the project;
- the version of issue-flow that is in use;
- a version that is on the machine and not in use yet, and a restart of the gateway that is needed;
- the time when the message was written.

`projects.py update --tell` edits the message when one of these changes. A new time alone is no change. The machine is the host name up to its first dot.
The setting `machineName` gives it another name. When the members of a channel must not see the machine and the folder, set
`discord.showPlace` to `false`. Set each one with `projects.py settings set --key <key> --value <value>`. Then run
`discord describe --all`.

The PM keeps the state of a project in one status message of its channel, and edits that message. A question for you is a
new message with a thread, because an edit notifies nobody. After your answer the PM marks the question as answered. For
the thread the bot needs **Create Public Threads** in the channel.

#### What to do after a project is added

![The next step for a project](docs/images/projects-next-step.png)

Planning happens in a chat with the PM, not in the page. The page shows the next step and
the text to give the PM, in the project's Discord channel or in a PM session
(`cd <folder> && hermes -p if-pm`):

| State of the repository | Next step |
|---|---|
| No specification and no `.issue-flow.json`, empty repository | `project-planner`: the PM interviews you and writes the specification |
| No specification, repository has code | `project-inherit`: the PM reads the code and writes the specification from it |
| A specification that is not approved | Review it: see [Review a specification](#review-a-specification) |
| An approved specification, no `.issue-flow.json` | `issue-flow-pm`: the first run asks its configuration questions |
| Configured | Nothing. The row shows the card counts |

The first message of a new channel names a step, too. It differs from the page in two cases:

- For a project that is configured, the channel says `Work the issues.` and the page shows no step.
- For a repository with code and without a specification, the page names the skill and the channel says
  `Plan this project.`

#### Review a specification

![The spec review view](docs/images/projects-spec-review.png)

The planning skills end with your review of the specification they wrote under
`docs/specs/`. When you plan through Discord you cannot open those files, so a project
that has a specification gets a **Spec** control on its project page.

- The view shows the rendered specification, read-only: the index, each feature, extra
  pages and mockups. Links between the pages work inside the view.
- Links to a section of the same page scroll to it.
- Under it you write comments: choose a section of the page you are reading, type, save.
  Comments are written to `docs/specs/review-comments.md` in the project, which is the file
  the planner reads on its next round. You can remove a comment of yours while it is open.
- The view ends with the text to give the PM: that you left comments and it should revise,
  or that the specification is approved. The state of the plan is in
  `docs/specs/planning.json`, so a new PM chat can go on when the old one is gone.

![The comment panel and the text for the PM](docs/images/projects-spec-comments.png)

The view never renders, commits or pushes anything. When the rendered pages are older than
the markdown it says so; the PM renders again on its next round.

#### From an approved plan to its projects

An idea is planned by a team in a room, on the **Ideas** tab. When you approve its plan, the
page makes the projects:

1. **Show what will be made** lists each repository of the plan: its client, its visibility and
   what happens to it. Nothing is written yet.
2. **Make the projects on** chooses the machine. It is there when this host has a saved SSH
   machine ([Two machines](#two-machines)).
3. **Create the projects (N)** asks once more. Then it creates the repositories on GitHub, puts
   its part of the plan into the first commit of each one, and registers the projects. When a run
   stops halfway, **Continue** makes what is left.

Each new project gets its own Discord channel. Clear the box **Also make a Discord channel for each
project** when you want none. When a channel cannot be made, the project is made without one, and a warning says why.

After the hand-off, the PM of each project has the project. Its build updates go only into its own
channel. The result `handedOver` names the machine, the channel and the first step of each project. Whoever made the
hand-off gives it to the operator once, and then follows no build. To start the PM, restart the
gateway when the result says so, and write the step into the channel. Give new work to a project
as an issue on its tracker. Do not create its cards from another chat: the notices of a card go to the chat that created it.

Before the first run, let `git` use the login of `gh`. The hand-off pushes over HTTPS, and `gh`
alone can be set to SSH. Run `gh auth setup-git` on the machine that makes the projects.

Each repository gets its own part of the plan under `docs/specs/`. Who can read a repository
decides whether it also gets a read-only copy of the whole plan under `docs/specs/program/`.
Two values say who can read it: the visibility on GitHub and the one in the layout of the plan.
The more open one of the two values decides. So a repository that the layout calls public gets no
copy while it is still private on GitHub.

- A private repository gets the copy.
- An internal repository gets the copy only when no repository of the plan is private. A mirrored
  one counts as private. A repository that was handed off and is gone from the layout counts as
  private, too. So does a private repository of an earlier approved plan that is gone from the layout.
  When the idea was removed and added again, the drafts of its plan count, too.
- A public repository never gets the copy. The hand-off does not write the names of the private and
  internal repositories into it. Everyone can read its own part of the plan. **Show what will be
  made** names these files before anything is written.

When a project became public on GitHub or in the layout, the next update removes the copy from it. The
older commits still hold the copy. When the repository has a `dev` branch, the update changes only
`dev`. While the default branch still has the copy, each update warns and says what to do: merge `dev`,
or remove `docs/specs/program/` there. An update also warns while the spec of a repository names
another one that fewer people can read. It does not change that spec: take the name out.

**Change the spec** is the way to change an approved plan. The team revises it, you approve it
again, and **Update the projects** replaces the copies. A plan that changed in another way after its
approval is refused. The update of a copy starts no CI, so a pull request from `dev` needs one more
commit after it to get its checks. The same from the command line:

```bash
python3 $P idea hand-off --slug <idea> --dry-run
python3 $P idea hand-off --slug <idea>
python3 $P idea amend --slug <idea> --text "<the change>"
```

#### Settings

![The settings page](docs/images/projects-settings.png)

**Settings → Plugins → Projects**. The values are stored on the host in
`~/.hermes/issue-flow/settings.json`, so every browser and the command line use the same ones.

| Setting | Default | Meaning |
|---|---|---|
| Data directory | `~/src` | Clones go to `<directory>/<client>/<project>` |
| PM profile | `if-pm` | Project channels are routed to this profile |
| Board prefix | `if-` | Board name is `<prefix><project>` |
| GitHub owner | first organisation of the `gh` account, else its login | Owner of new repositories |
| Visibility | `private` | Visibility of new repositories |
| Discord server id | the only server the bot is in | Needed when the bot is in several servers |
| Answer without an @mention | on | For bound project channels |
| `machineName` | the host name up to its first dot | The name of this machine in the pinned message. Command line only |
| `discord.showPlace` | `true` | Show the machine and the folder to the channel. Command line only |

#### Command line

Everything the page does goes through one script, which you can also run yourself:

```bash
P=~/.hermes/issue-flow/projects.py
python3 $P list --cards
python3 $P add --client acme --slug widgets --create-repo acme-widgets
python3 $P add --client acme --slug site --path ~/src/acme/site --discord-channel <channel id>
python3 $P add --client acme --slug tools --path ~/src/acme/tools --no-discord
python3 $P set --slug site --discord-channel none
python3 $P settings get
python3 $P discord channels
```

`add` and `idea hand-off` make a Discord channel for each new project. With `--no-discord` they make none. With
`--discord-create`, a channel that cannot be made stops the command.

### A project on hold

On the machine that owns the project, open it in **Projects** in the desktop app or Webapp.
Select **Hold the project**. Give the reason and select **Hold**. To let the PM start cards again,
select **Release the hold**, then **Confirm**. The web dashboard shows **On hold** without these actions.

A hold says that no work may start on a project for now. It is a field of the registry, so the PM, `cards.py` and a
move know it:

```bash
P=~/.hermes/issue-flow/projects.py
python3 $P set --slug widgets --hold "the audit runs" --hold-by "Ada"
python3 $P set --slug widgets --release-hold
```

The reason has at most 300 characters in one line. The pinned message of the channel shows it, so write it for each
member of the channel. Without `--hold-by`, `the operator` releases the hold.

While the hold is there:

- `cards.py` starts no card and merges nothing. `finish` still runs, so a member that a person merged can be closed.
- The PM of the channel answers questions and starts nothing.
- A transfer takes the hold to the other machine.
- A Kanban card can set a hold and cannot release one.

The hold does not stop a `hermes kanban` command of a person. A service that starts runs by itself must look for
`hold` in `.issue-flow.hermes.local.json` of the clone. The details are in section 12.189 of
[the contract](docs/phase2-contract.md).

### Two machines

A project has one owner: the machine whose PM and board work on it. Open **Projects** in the
desktop app or the Webapp. Each row names the machine. The web dashboard only shows the name.
In these examples, the other machine is `thebeast` and the project is `widgets`.

After setup (below), use the page on the machine with the saved SSH connection. Only that machine needs a key.

- **Two owners:** If both machines claim `widgets`, check which PM must work on it. The page has two controls:
  - **It runs on thebeast** names that machine as owner after you confirm. This does not move the files.
    Restart the gateway of this machine if the page says so.
  - **It runs here** takes the project from `thebeast`. It first shows the preview of that move. The preview also
    shows which values of the entry here will change. When that move is done, only this machine counts as owner.
- **Move:** Choose **Move to another machine** and select the destination. For the return trip, choose
  **Bring to this machine**. Select **Show what will happen**. Check the branches, and the files and commits
  that stay behind. The board moves with all of its cards. Copy files such as `.env` separately.
  Choose **Move the project**. Read the question and its effects. Open **What will happen** to check the preview again.
  Choose **Confirm** to move the project. After a failure, open **Message** for the full reason.
- **Check the result:** You can close the page during the move. Open it again to see the current step.
  If the move ended while the page was closed, the page shows the result, its time, the warnings and the
  gateways to restart. They stay there until you choose **Close**.
  If the connection is lost, the move can still run. The page says so and asks again.
  If the move stops, fix the problem and choose **Continue**. When the page names a gateway after the handover,
  restart it, in the order shown. To undo a finished move, move the project back.
  With another bot on the new machine, the channel gets the pinned message of that bot, and the old one loses its pin.

Before the first transfer, do these steps in this order.

1. **Install this version on both machines.** Run both commands on each machine:

   ```bash
   ./install.sh --create-profiles     # the profiles, with the owner rule in cards.py
   ./install.sh --dashboard-plugin    # projects.py and the Projects page
   ```

   Both are necessary. `projects.py` stores the owner, and `cards.py` refuses to work for a project
   of another owner. With an old `cards.py`, two PMs can work on one project. With an old
   `projects.py` on the other machine, `transfer` stops.

2. **A project that was moved by hand.** Do this after step 1 and before the first transfer. On
   the machine that does not run the project any more, use **It runs on thebeast** if the connection is ready.
   Otherwise use these commands. Run `set` once for each
   such project. `<machine>` is the id of the machine that runs the project now. Run the restart only when `set`
   asks for it:

   ```bash
   P=~/.hermes/issue-flow/projects.py
   python3 $P set --slug <slug> --owner <machine>
   hermes -p default gateway restart
   ```

   A move before `transfer` existed left the old entry without an owner. No owner counts as
   `local`. So both machines are owners: two PMs can work on the project, and both can answer in
   its channel.

3. **Prepare the machine that calls.**
   - Save the other machine as an SSH connection in the Hermes desktop app. The app writes
     `~/.hermes/gateway-connections.json`, which `projects.py` reads.
   - Run `ssh will@10.0.0.2` once as the user that runs Hermes, and check the host key. `projects.py`
     never accepts a new host key.
   - Use a key that works without a prompt. This command must print nothing and ask nothing:

   ```bash
   ssh -o BatchMode=yes will@10.0.0.2 true
   ```

4. **Prepare the target**, the machine that gets the project.
   - It has the profile `if-pm`. Step 1 makes it.
   - Its forge credentials work without a terminal. For GitHub, `gh auth status` shows a login.
     `gh auth setup-git` gives that login to `git`.
   - Its default profile does not start reviewers, and does not change a card in `triage`. It is
     the profile whose gateway runs the Kanban dispatcher. The source needs both settings too.
     `transfer` reads them on both machines. A card that lands in `triage` counts, too.
     Without `kanban.review_dispatch: false`, `transfer` refuses a project with a card in
     `review`. Without `kanban.auto_decompose: false`, it refuses a project with a card in `triage`:

   ```bash
   hermes -p default config set kanban.review_dispatch false
   hermes -p default config set kanban.auto_decompose false
   ```

   - For a project with a Discord channel, it has the bot token and `gateway.multiplex_profiles: true`
     (see [Discord channels](#discord-channels)). When the bot is in several servers, it has the server id:

   ```bash
   P=~/.hermes/issue-flow/projects.py
   python3 $P settings set --key discord.guildId --value <server id>
   ```

**Cards that stop a transfer.** `transfer` refuses while Hermes can start a card of the board on the source. One
refusal names each such card with its step. A card in `blocked` does not stop a transfer, unless only the count of its
failed runs holds it. The move resets that count, so hold the card with the command in the refusal. A card in `scheduled`
without a deadline does not stop it. A card in `todo` does not stop it while one of its parents is open. With
`--no-cards`, each card in `todo` stops it.

A card in `scheduled` with a deadline becomes `ready` when the deadline passes, and `block` does not take such a
card. Run these commands on the source, in this order, to take the deadline away. The card is never `ready` in
between. `<board>` is the board in the refusal, and `<card>` is the card. `create` prints the id of a new card:
that is `<hold>`.

```bash
hermes kanban --board <board> create "Hold for the move" --initial-status blocked
hermes kanban --board <board> link <hold> <card>
hermes kanban --board <board> unblock <card>
hermes kanban --board <board> schedule <card> "held for the move"
hermes kanban --board <board> unlink <hold> <card>
hermes kanban --board <board> archive <hold>
```

You can archive the card instead. `archive` removes the workspace and the worktree of the card. Hermes keeps a
worktree that has changes or commits that are not pushed.

5. **Look first, then transfer.** Use the page as above or run these commands on the machine that calls:

   ```bash
   P=~/.hermes/issue-flow/projects.py
   python3 $P machines                                             # the saved machines and their ids
   python3 $P remote-status --slug gadgets                         # a project that the other machine owns
   python3 $P transfer --slug widgets --to thebeast --dry-run      # checks both sides, changes nothing
   python3 $P transfer --slug widgets --to thebeast
   ```

   `remote-status` refuses a project of this machine. When the other machine owns no project yet, leave
   it out: the `--dry-run` tests the connection too. After the transfer it shows `widgets`. After a
   failure, run the same `transfer` command again. You can also give it `--continue` without `--dest`, `--as` and
   `--no-cards`: it then takes the values of the run that failed or stopped. **Continue** on the page does the same in the report of such a run. With `--run` and
   the `run` of `transfer-status`, `--continue` moves nothing when another move ran after that one. The output lists under `left` what stays behind:
   files without a commit, and the open cards when the board did not move. It lists under `replaces` the client, the channel and the notify target
   that the transfer writes over on the target. During a transfer, `set` and `remove` of the project are
   refused on this machine. `python3 $P transfer-status --slug widgets` shows the step of a transfer
   that runs, or how the last one ended.

   **Both machines keep a record of the move.** `transfer-status` on each one shows it under `last`, also on the machine
   that did not call. It has the two machine names, the times, the warnings of that machine and under `todo` what is
   left to do. The state `running` means that the move did not finish that record. `python3 $P show --slug widgets` on
   the new machine names the old one under `movedFrom`. `remove` deletes the records.

   `python3 $P machine-projects --machine thebeast` lists the projects in
   the registry of the other machine and says which of them it owns.

   **The board moves with the project.** Each card keeps its id, its state, its comments and its attachments. The
   output lists the open cards under `board`:

   - `lands` is the state of the card on the new machine. A card in `todo` or `scheduled` with a worktree lands in
     `triage`.
   - `assigneeHere` is `false` when the new machine has no profile of this name. Make the profile there, or give
     the card another assignee.
   - `retired` names the folder of the old board on each machine. Nothing in it is deleted. The workspaces of the
     cards stay there, too.
   - `leftOnOldBoard` names the open cards that only an older board of the new machine had. Look at them in the
     folder `retired.target`. When `leftovers --clear` deleted that folder, a warning names the backup.

   The full report of an auditor or explorer card stays on the old machine. `transfer` names each such file in one
   warning. Copy the ones that you need within a day, because Hermes deletes them.

   A card of a worker has no worktree after the move. The PM archives such a card and launches its issue again from
   the branch.

   Nobody works on the board during a move. When `transfer` sees a new row on the old board, it stops. Run the same
   command again. It does not see a change without a new row, or a write directly before it retires the board. Such a
   write is only in the folder `retired.source`.

   When the new owner has worked on its board already, a later `transfer` of the same move does not replace that board.
   It stops and names the step. This is so for a move that both machines called, and for one that stopped.

   With `--no-cards`, the cards stay on the old machine, and each open card gets a comment that starts with "Moved:".
   A new machine without a board of the project gets an empty one. A machine that had the project before keeps its old
   board and the cards on it. Look at them before the PM starts there. When an earlier move retired that board,
   `transfer` stops and names the step.

6. **Restart a gateway only when the output names it.** Under `gateway`, the output has `source` and `target`. A
   side with `null` needs nothing. For each other side, restart the gateway of that machine, the source first. The
   machine that gave the project away ignores the channel and its threads before it retires its board, and that needs
   no restart:

   ```bash
   hermes -p default gateway restart
   ```

7. **To go back**, transfer in the other direction from the same machine. Restart a gateway only when the output
   names it, as in step 6. Each open card that the first move marked with "Moved: ..."
   then gets the comment "Back: ...", because the project runs there again.
   The source is now `thebeast`:

   ```bash
   P=~/.hermes/issue-flow/projects.py
   python3 $P transfer --slug widgets --from thebeast --dry-run
   python3 $P transfer --slug widgets --from thebeast
   ```

**Clear the old machine.** After a move, the old machine still has the clone, its worktrees and the retired board.
Open the project there. Select **What is still here** to see the list. The page removes nothing.
Run these commands on the old machine:

```bash
P=~/.hermes/issue-flow/projects.py
python3 $P leftovers --slug widgets                     # lists what is left, changes nothing
python3 $P leftovers --slug widgets --clear --dry-run   # names what a clear removes
python3 $P leftovers --slug widgets --clear             # makes a backup of the boards, then removes all of it
```

`only` in the list names what exists nowhere else. `--clear` removes nothing while it has an entry. Copy the ignored files
such as `.env`, and look at the workspaces of the cards. Then add `--accept-loss` to remove both. Commits, stashes and
changed files that are only there are refused also with `--accept-loss`. Push or commit them first. After a squash merge,
the old branch counts as such commits: push it, or delete it with `git branch -D`.

The backup is in `~/.hermes/issue-flow/backups/`. When it fails, nothing is removed. The registry entry stays, so you can
move the project back. A Kanban card can read the list and cannot clear. After `--no-cards`, the old board is still
active. `--clear` then names the command that archives it. After a stop, run the same command again.
After a clear, the hand-off of an amended plan leaves this project out, because it needs the clone on this machine. It
goes on with the other projects and names the command that makes the clone again.

The limits of a transfer are in sections 12.23, 12.188, 12.191 and 12.205 of [the contract](docs/phase2-contract.md).

A [hold](#a-project-on-hold) on the project goes with it. The output and the dry run show it under `hold`. When the
`projects.py` on the other machine is older, the output warns that the hold did not move. Then install this version
there and set the hold there.

### The oversight agent

One agent can plan across all your projects, next to the PM of each project. The plugin
`issue-flow-oversight` gives one Hermes profile four tools for that. They work for every
project, on whichever machine owns it:

| Tool | Does |
|---|---|
| `issue_flow_overview` | Lists all projects with owner, card counts and parked cards |
| `issue_flow_parked_show` | Reads one parked card |
| `issue_flow_request` | Hands a planning result to the PM of a project, as an issue with the label `from:oversight` |
| `issue_flow_parked_answer` | Writes your answer to a parked card |

The plugin uses the plugin SDK of Hermes. The oldest Hermes for it is 1.1.2, as for issue-flow itself. An
update keeps your setting of the profile, and you do nothing.

`./install.sh --dashboard-plugin` copies the plugin to `~/.hermes/plugins/` and does not enable
it. Enable it for one profile, here `planner`:

```bash
mkdir -p ~/.hermes/profiles/planner/plugins
ln -s ~/.hermes/plugins/issue-flow-oversight ~/.hermes/profiles/planner/plugins/issue-flow-oversight
hermes -p planner plugins enable issue-flow-oversight
hermes -p planner config set plugins.entries.issue-flow-oversight.settings.profile planner
hermes -p default gateway restart
```

The default profile needs no link. Leave out the first two commands, and write `default` in place of
`planner` in the others.

Every other profile, every agent that `delegate_task` starts and every Kanban worker is refused.
Each call of the two writing tools, also a refused one, is one line in
`logs/issue-flow-oversight.jsonl` of the profile that called, here
`~/.hermes/profiles/planner/logs/`. A call with wrong arguments adds no line, because Hermes
refuses it before the tool runs. The agent must pass your own words to a parked card. A tool
cannot check that, so look at the log and the card.

To stop it, run `hermes -p planner plugins disable issue-flow-oversight`, remove the link and restart the
gateway.

When the plugin goes away with an uninstall, disable it before. After the uninstall the command fails, because Hermes
disables only a plugin that is there. The uninstall then names each link to the removed folder and removes none.

### The scripts

The PM does not compose `gh` or `hermes kanban` calls by hand for anything these cover.
Each command checks what already exists and is safe to run again after a failure.

| Script | Purpose |
|---|---|
| `cards.py` | Every card state change with its trace on the forge: `launch`, `check`, `check-verdict`, `rework`, `checkpoint`, `step-up`, `escalate`, `answer`, `block-reason`, `verify`, `verify-verdict`, `review-card`, `merge`, `finish`. `merge` merges a batch member only when its checks are green on the head commit. `rework` counts the repair rounds and gives each one its model. `wait` blocks until a named card or a parked card needs the PM. `sweep` removes the scratch directories of finished cards. `quota-switch` moves a worker card that waits long for a quota to the other provider, when the project permits it |
| `forge.py` | Status label swaps that leave exactly one `status:` label, comments, sub-issue links |
| `trusted_text.py` | The text of one issue or pull request that a person with write access wrote or accepted ([whose text the agents read](#whose-text-the-agents-read)) |
| `worktree.py` | Create and remove the worktree of a card |
| `preflight.py` | A digest of the repository and tracker state for the start of a session |
| `usage.py` | Tokens and estimated cost for each card run, by role and by model |

Their exact interface is in [docs/phase2-contract.md](docs/phase2-contract.md).

## What has run

Since 2026-12-25, this repository is built with issue-flow itself. The sources are the
[handoff](docs/HANDOFF.md), in its section on the unattended run of 2026-12-25, the merged
pull requests into `main`
([#64](https://github.com/Sniper7Kills-LLC/issue-flow-hermes/pull/64),
[#94](https://github.com/Sniper7Kills-LLC/issue-flow-hermes/pull/94),
[#119](https://github.com/Sniper7Kills-LLC/issue-flow-hermes/pull/119),
[#158](https://github.com/Sniper7Kills-LLC/issue-flow-hermes/pull/158),
[#199](https://github.com/Sniper7Kills-LLC/issue-flow-hermes/pull/199),
[#234](https://github.com/Sniper7Kills-LLC/issue-flow-hermes/pull/234),
[#263](https://github.com/Sniper7Kills-LLC/issue-flow-hermes/pull/263),
[#295](https://github.com/Sniper7Kills-LLC/issue-flow-hermes/pull/295),
[#330](https://github.com/Sniper7Kills-LLC/issue-flow-hermes/pull/330)) and the
[closed batches](https://github.com/Sniper7Kills-LLC/issue-flow-hermes/issues?q=is%3Aissue+is%3Aclosed+label%3Atype%3Abatch).

- In the PM run of 2026-12-25, models of two providers checked each member. It had rework
  rounds, an escalation, a worker question that the PM answered, fix workers and the design
  worker. These cards ran
  with the skills installed from the commit 2517b26, not with the texts of that run
  ([handoff](docs/HANDOFF.md), "Seen live in this run").
- Four issues had a third repair round: a comment
  `repair round 3 of 3` on
  [#214](https://github.com/Sniper7Kills-LLC/issue-flow-hermes/issues/214),
  [#250](https://github.com/Sniper7Kills-LLC/issue-flow-hermes/issues/250),
  [#256](https://github.com/Sniper7Kills-LLC/issue-flow-hermes/issues/256) and
  [#319](https://github.com/Sniper7Kills-LLC/issue-flow-hermes/issues/319).
  The [PM skill](skills/issue-flow-pm/SKILL.md) specifies the other provider for round 3.
- On 2026-12-27, one machine updated to the commit d2e0e96. The plugin `issue-flow-channels`
  made a thread, filed two chats and wrote the topics there
  ([handoff](docs/HANDOFF.md), "Not run live").
- Contract sections 12.66, 12.69 and 12.70 have runs with the real Hermes in a temporary home
  ([handoff](docs/HANDOFF.md), "Not run live").
- Two auditors read the parts together before the promotion in
  [#295](https://github.com/Sniper7Kills-LLC/issue-flow-hermes/pull/295).
  An auditor read the whole batch before the promotion in
  [#330](https://github.com/Sniper7Kills-LLC/issue-flow-hermes/pull/330).

On a private test repository, 2026-12-01 ([details](docs/exit-test-2026-12-01.md)):

- A three-issue batch, up to an open batch pull request, with a checkpoint
  continuation, a merge conflict between members, and one escalation to the strong tier.
- One single-issue batch on the light tier.

In the night from 2026-12-01 to 12-02, a verifier card on that repository worked, and the
headless browser opened. A headless PM run for issue 17 of that repository ran, too
([handoff](docs/HANDOFF.md), "State after the night of 2026-12-01 to 12-02").

[`scripts/usage.py`](skills/issue-flow-pm/scripts/usage.py) of the PM skill reports the tokens
and the estimated cost of each card run.

## Limits

- **Not shown in a live run yet:** the light-to-standard step; the project review with its
  three roles; the hand-off of a plan; a transfer between two machines; the oversight
  agent; a real failed deploy with a revert. Sources: [handoff](docs/HANDOFF.md), "Not run
  live" and the "Open" list of 2026-12-02; [contract](docs/phase2-contract.md), section
  12.128, "Limits".
- **Contract sections 12.20 to 12.106:** the handoff records no live run for what they add,
  with the exceptions above ([handoff](docs/HANDOFF.md), "Not run live").
- **Gitea:** no live run on a Gitea server is shown ([handoff](docs/HANDOFF.md), the "Open" list of 2026-12-02).
- **Events:** a card created through the CLI does not wake the PM session
  ([spike](docs/spike-2026-12-01.md), question 3). The PM waits for its cards with
  `cards.py wait` ([PM skill](skills/issue-flow-pm/SKILL.md), Stage C, "Reading a worker
  notification").
- **One machine for each project:** the board and the worktrees are local
  ([design](docs/design.md), section 2). A [transfer](#two-machines) moves a project to another
  machine, without its cards ([contract](docs/phase2-contract.md), section 12.23). Two operators
  coordinate through the forge
  ([rules for other operators](skills/issue-flow-pm/references/collaboration.md)).
- **Browser:** one browser-driving agent at a time, for example a verifier or an explorer
  ([PM skill](skills/issue-flow-pm/SKILL.md), "Hard rules").
- **Projects page:** run for real: a new GitHub repository, and a new Discord channel and
  category. The handoff records no run of unbinding, removing a project or cloning a URL
  ([handoff](docs/HANDOFF.md), "Test repositories"). Answers of the operator in the project
  channel reached the PM, and it acted on them
  ([#250](https://github.com/Sniper7Kills-LLC/issue-flow-hermes/issues/250), comments
  [8136921116](https://github.com/Sniper7Kills-LLC/issue-flow-hermes/issues/250#issuecomment-8136921116)
  and
  [8137261967](https://github.com/Sniper7Kills-LLC/issue-flow-hermes/issues/250#issuecomment-8137261967);
  [the extra round](https://github.com/Sniper7Kills-LLC/issue-flow-hermes/issues/250#issuecomment-8137232942) and
  [the new check](https://github.com/Sniper7Kills-LLC/issue-flow-hermes/issues/250#issuecomment-8137358286)).
  New repositories are GitHub only ([projects.py](scripts/projects.py)).
- **`repo-mirror`** needs `git-filter-repo` ([skill](skills/repo-mirror/SKILL.md)).
  Its test skips the filter checks when that tool is missing ([its test](tests/test_mirror_filter.py)).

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
- [Handoff: dated records and the steps of a promotion](docs/HANDOFF.md)

### Storybook

The Storybook is for a review of the pages. It is no part of the installed plugin.
It shows the desktop page and the page of the web dashboard with sample data, and it asks no gateway.

Use a clone of your own, never the checkout that Hermes installed. The security scan of Hermes reads each file there. With a build in it, an update without a person is refused.

It needs Node 22.12 or later. Run `npm ci` in `storybook/` first. Then run there:

```bash
npm run storybook   # opens it on 127.0.0.1
npm run build       # writes the static build to storybook-static/
STORYBOOK_CHROMIUM=/path/to/chromium npm run check   # opens each story of the build in Chromium
```

To add a story for a new view:

1. Add an export to the file of its page in `storybook/stories/`. Its `play` function reaches the view with the clicks of a person.
2. When the view needs another answer of the backend, name it in `parameters.answers`. The normal ones are in
   `storybook/samples/answers.js`. Invent each name.
3. Add the view and the id of the story to `storybook/views.json`. The id is `<title>--<name of the export>`, in small letters
   with `-` between the words, for example `blocks-desktop--add-project`.
4. Run `python3 -m unittest tests.test_storybook`, then `npm run build` and `npm run check`.

## License

MIT. See [LICENSE](LICENSE). `worktree.py` and `upstream_sync.py` are adapted from the
Codex port by Crank-Git.
