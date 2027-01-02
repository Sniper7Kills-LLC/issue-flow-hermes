#!/usr/bin/env bash
# install.sh — install the issue-flow Hermes port into the fourteen role profiles.
#
#   if-pm       seven skills: issue-flow-pm, spec-to-issues, spec-update, project-planner,
#               project-inherit, project-review, repo-mirror  + SOUL.md + the planning guard
#               (hooks/planning-guard.py and its engine hooks/readonly-guard.py, contract 12.6)
#               + plugins/issue-flow-channels/ for the Discord channels, which stays off (contract 12.85)
#               + the tracker-read guard (hooks/tracker-read-guard.py, contract 12.104)
#   if-worker   skill issue-flow-worker    + SOUL.md + the tracker-read guard
#   if-checker  skill issue-flow-checker   + SOUL.md + the read-only guard (hooks/readonly-guard.py)
#   if-verifier skill issue-flow-verifier  + SOUL.md + the read-only guard
#   if-auditor  skill issue-flow-auditor   + SOUL.md + the read-only guard
#   if-explorer skill issue-flow-explorer  + SOUL.md + the read-only guard
#   if-scribe   skill issue-flow-scribe    + SOUL.md
#   if-product, if-architect, if-ux, if-qa   planning-room roles (contract 12.4): SOUL.md + the
#               read-only guard + the toolsets of if-checker, and NO skill (none installed, none
#               removed). They get the default model like a card role when this run creates them.
#   if-architect-2  a second architect on another model family (contract 12.10): as if-architect
#               (SOUL.md, read-only guard, toolsets, no skill). When this run creates it, it gets
#               provider ISSUE_FLOW_ARCHITECT_2_PROVIDER and model ISSUE_FLOW_ARCHITECT_2_MODEL.
#   if-challenger   argues against what a planning room is about to record (contract 12.14): as
#               if-architect-2 (SOUL.md, read-only guard, toolsets, no skill). When this run creates
#               it, it gets provider ISSUE_FLOW_CHALLENGER_PROVIDER and model ISSUE_FLOW_CHALLENGER_MODEL.
#   if-interviewer  the interview before a planning room (contract 12.10): SOUL.md + the toolsets of
#               if-product with clarify on + the planning guard in interview mode (hooks/planning-guard.py
#               --interview: it writes idea.md only) and NO skill. It gets the default model when created.
#
# Target: $HERMES_HOME when set, else ~/.hermes. Profiles live in <target>/profiles/<name>/.
# Skills go to <profile>/skills/<skill>/ (Hermes finds a skill by directory name or frontmatter
# name anywhere under the profile's skills/, tools/skills_tool.py:425-455; no category folder).
#
# Options:
#   --create-profiles  create a missing profile with `hermes profile create` (else stop)
#   --force-soul       overwrite a non-empty SOUL.md that differs from the repository's
#   --dry-run          print every action, change nothing
#   --uninstall        remove every installed skill, also one that only applied.json names, the guards, and
#                      profiles/if-pm/plugins/issue-flow-channels/;
#                      keep SOUL.md and the profiles (toolsets and models are not touched). A skill of
#                      yours that has the name of one of issue-flow stays when applied.json has the
#                      names of the skills and not this one. With --dashboard-plugin it removes what
#                      that option installs, plugins/issue-flow-oversight/ too, and nothing else.
#                      When <target>/plugins/issue-flow is there, Hermes updates it and would install all
#                      of this again. Then applied.json says "uninstalled", and the last line names the
#                      command that removes that plugin.
#   --dashboard-plugin install only the two plugins and their scripts (no profile is needed or touched):
#                      plugins/issue-flow-projects/ -> <target>/plugins/issue-flow-projects/ and
#                      plugins/issue-flow-oversight/ -> <target>/plugins/issue-flow-oversight/ and
#                      scripts/projects.py -> <target>/issue-flow/projects.py and
#                      scripts/room_client.py -> <target>/issue-flow/room_client.py, each replaced
#                      whole, unchanged when identical. Prints ACTION lines: the projects plugin must be
#                      enabled (`hermes plugins enable issue-flow-projects`); config is not edited.
#                      With --uninstall: remove these four; projects.json is never touched.
#                      The oversight plugin is never enabled here: README.md, "The oversight agent", has
#                      the steps for one profile.
#                      The desktop half of the projects plugin (desktop/plugin.js, for the Hermes desktop app and
#                      the Webapp) travels in that same folder. Nothing is copied to
#                      <target>/desktop-plugins/ here: Hermes does that itself, with its own
#                      .hermes-package.json marker, when the app or the gateway next scans (Rescan).
#                      A second ACTION line says what to switch on in the app; an existing copy is
#                      only inspected, never written.
#   --all              the run for the roles and the one of --dashboard-plugin in one run. It builds
#                      everything before the first write. It takes --create-profiles, --force-soul,
#                      --dry-run and --uninstall, and not --dashboard-plugin. A run that succeeded writes
#                      <target>/issue-flow/applied.json last: the commit that is installed (null when the
#                      source is no Git checkout or has uncommitted changes), the time, the checksum of
#                      each SOUL.md, of each guard entry in config.yaml and of each skill, and the names of the skills.
#                      While it writes, and after a run that failed halfway, the commit is null and the key
#                      "unfinished" says what is open. It removes a skill that applied.json names and that
#                      this version does not have. It replaces a guard entry that differs, and a skill of
#                      yours that has the name of one of issue-flow. Directly before
#                      its last line it prints a line "OPEN: ..." for each point that needs a person.
#                      With --uninstall it removes applied.json too.
#   --update           --all for a run without a person. It takes --dry-run and --before-write only. It
#                      stops with exit 3 before the first write when another run is at work, issue-flow was
#                      uninstalled, a profile is missing, the source is not a Git checkout without changes,
#                      a plugin declares something new, or the source moved during the run. It replaces a
#                      SOUL.md and a guard entry that have the checksum in applied.json, and keeps one that
#                      was edited. A skill of yours stays, also when this version has one with the same
#                      name. It enables no plugin and never restarts the gateway.
#   --before-write FILE  only with --update: run this executable, without arguments, after the build and
#                      the checks and directly before the first write. When it does not exit with 0, the
#                      run stops with exit 3.
#   -h, --help
#
# No run deletes a skill that you or an agent changed. The new version comes into use, and the old folder goes to
# <profile>/replaced-skills/<skill>-<time>/. A line names it. No run removes anything there. When a folder that must go
# away has no right to write, the run ends with exit 1 before its first write. One line for each such folder names it.
#
# One run at a time: each run but a dry run takes a lock. When another run is at work, it stops with exit 3
# and changes nothing.
#
# Environment: HERMES_HOME, ISSUE_FLOW_HERMES_BIN (default: hermes).
#   ISSUE_FLOW_MODEL_STANDARD  model for the card roles of a profile this run creates
#                      (`hermes config set model <value>`). Unset: one ACTION line per created
#                      card-role profile, nothing changed. A profile that already exists is
#                      never given a model.
#   ISSUE_FLOW_ARCHITECT_2_PROVIDER  provider of if-architect-2 when this run creates it
#                      (default: the provider of key architect2 of models.json):
#                      `hermes config set model.provider <value>`.
#   ISSUE_FLOW_ARCHITECT_2_MODEL     its model (default: the model of key architect2 of models.json):
#                      `hermes config set model.default <value>`. (`config set model <provider>/<model>`
#                      leaves the provider alone.)
#   ISSUE_FLOW_CHALLENGER_PROVIDER   provider of if-challenger when this run creates it
#                      (default: the provider of key challenger of models.json):
#                      `hermes config set model.provider <value>`.
#   ISSUE_FLOW_CHALLENGER_MODEL      its model (default: the model of key challenger of models.json):
#                      `hermes config set model.default <value>`.
# models.json (at the root of the repository) holds the default model names. An install without it
# stops before any write. --uninstall and --dashboard-plugin do not read it.
# Needs: bash, coreutils, python3; the hermes CLI only for --create-profiles, for registering
# the guards (`hermes config get|set|unset`) and for the per-role toolsets (`hermes tools ...`, platform cli).
set -euo pipefail

REPO="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
HERMES_ROOT="${HERMES_HOME:-$HOME/.hermes}"
HERMES_BIN="${ISSUE_FLOW_HERMES_BIN:-hermes}"
SHARED_REFS=(forge.md ste.md external-apis.md finding-policy.md)
GUARD_NAME=readonly-guard.py
# The names of the tools that the guards know (contracts 12.193 and 12.201). Hermes compares the whole name.
GUARD_MATCHER='terminal|write_file|patch|execute_code|skill_manage|delegate_task|cronjob_manage|cronjob|browser_exec|browser_cdp|process_manage|process|manage_connections'
PM_ROLE=if-pm                     # the lead of a planning room: gets the planning guard
READ_GUARD_NAME=tracker-read-guard.py   # refuses a direct read of tracker text (contract 12.104)
READ_ROLES=(if-pm if-worker)      # they get it. if-pm has two guards, so the key of this one is <profile>+read
PLANNING_GUARD_NAME=planning-guard.py
PLANNING_MATCHER='terminal|write_file|patch|execute_code|skill_manage|delegate_task|cronjob_manage|cronjob|browser_exec|browser_cdp|process_manage|process|manage_connections|kanban_create|kanban_unblock|kanban_link|kanban_complete|kanban_block|kanban_comment|kanban_request_review|kanban_request_changes|kanban_attach|kanban_attach_url|kanban_schedule|kanban_heartbeat'
INTERVIEW_ROLE=if-interviewer     # the interview before a planning room: gets the planning guard in interview mode
INTERVIEW_FLAG=--interview
ARCHITECT2_ROLE=if-architect-2    # another model family: provider and model of its own
CHALLENGER_ROLE=if-challenger     # same: provider and model of its own (contract 12.14)
ROLES=(if-pm if-worker if-checker if-verifier if-auditor if-explorer if-scribe if-product if-architect if-ux if-qa if-interviewer if-architect-2 if-challenger)
GUARDED_ROLES=(if-checker if-verifier if-auditor if-explorer if-product if-architect if-ux if-qa if-architect-2 if-challenger)   # read-only roles: they get the guard
CARD_ROLES=(if-worker if-checker if-verifier if-auditor if-explorer if-scribe if-product if-architect if-ux if-qa if-interviewer)   # get the default model on creation
MODEL_STANDARD="${ISSUE_FLOW_MODEL_STANDARD:-}"
# An empty value means the default of models.json: load_models fills it.
ARCHITECT2_PROVIDER="${ISSUE_FLOW_ARCHITECT_2_PROVIDER:-}"
ARCHITECT2_MODEL="${ISSUE_FLOW_ARCHITECT_2_MODEL:-}"
CHALLENGER_PROVIDER="${ISSUE_FLOW_CHALLENGER_PROVIDER:-}"
CHALLENGER_MODEL="${ISSUE_FLOW_CHALLENGER_MODEL:-}"

# Toolsets per role. Platform `cli` is what Kanban card runs use (plus `kanban`, added at launch).
# Hermes toolset names; see `hermes tools list`. A role's other toolsets are left as they are.
TOOLS_PLATFORM=cli
RO_OFF=(memory clarify cronjob computer_use image_gen tts video video_gen x_search stt connections session_search)
declare -A TOOLS_OFF=(
  [if-pm]="computer_use image_gen tts video video_gen x_search stt"
  [if-worker]="${RO_OFF[*]}"
  [if-checker]="${RO_OFF[*]} delegation code_execution browser"
  [if-verifier]="${RO_OFF[*]} delegation code_execution"
  [if-auditor]="${RO_OFF[*]} delegation code_execution browser web"   # as if-checker, web off
  [if-explorer]="${RO_OFF[*]} delegation code_execution"              # as if-verifier
  [if-scribe]="${RO_OFF[*]} delegation browser web code_execution"    # as if-worker, four more off
  [if-product]="${RO_OFF[*]} delegation code_execution browser"       # planning roles: as if-checker
  [if-architect]="${RO_OFF[*]} delegation code_execution browser"
  [if-ux]="${RO_OFF[*]} delegation code_execution browser"
  [if-qa]="${RO_OFF[*]} delegation code_execution browser"
  [if-architect-2]="${RO_OFF[*]} delegation code_execution browser"
  [if-challenger]="${RO_OFF[*]} delegation code_execution browser"
  [if-interviewer]="${RO_OFF[*]/clarify} delegation code_execution browser"   # as if-product, clarify stays on
)
declare -A TOOLS_ON=([if-pm]="kanban" [if-worker]="" [if-checker]="" [if-verifier]="browser"
                     [if-auditor]="" [if-explorer]="browser" [if-scribe]=""
                     [if-product]="" [if-architect]="" [if-ux]="" [if-qa]=""
                     [if-architect-2]="" [if-challenger]="" [if-interviewer]="clarify")

CREATE=0 FORCE_SOUL=0 DRY=0 UNINSTALL=0 DASHBOARD=0 ALL=0 UPDATE=0 BEFORE_WRITE=""
SRC="$REPO"                       # where the guards, SOUL.md and the scripts are read; build_all sets it to its copy
STATE_DIR="$HERMES_ROOT/issue-flow"
APPLIED="$STATE_DIR/applied.json"
RUN_LOCK="$STATE_DIR/.install.lock"
CALL_FAILED=0                     # 1 when a call of hermes failed: then applied.json gets no commit

usage() { awk 'NR > 1 { if (/^#/) { sub(/^# ?/, ""); print } else exit }' "${BASH_SOURCE[0]}"; }
die() { echo "install.sh: $*" >&2; exit 1; }
say() { if [ "$DRY" = 1 ]; then echo "[dry-run] $*"; else echo "$*"; fi; }

stop() { echo "install.sh: stopped, nothing was changed: $*" >&2; exit 3; }
# Descriptors 8 and 9 hold the locks. A process that hermes leaves running must not keep them.
# The default home gets `-p default`: without it, hermes takes the profile of `hermes profile use`. hermes trusts
# the home of a profile (contract 12.182).
at_home() { # home, arguments of hermes
  local profile=(-p default) home="$1"
  case "/$home/" in */../*) home="$(realpath -m -- "$home")" ;; esac
  case "$(dirname -- "$home")" in */profiles | profiles) profile=() ;; esac
  HERMES_HOME="$1" "$HERMES_BIN" ${profile[@]+"${profile[@]}"} "${@:2}" 8<&- 9<&-
}
change_at_home() { before_change; at_home "$@"; }                # the same for a call that writes

while [ $# -gt 0 ]; do
  case "$1" in
    --create-profiles) CREATE=1 ;;
    --force-soul) FORCE_SOUL=1 ;;
    --dry-run) DRY=1 ;;
    --uninstall) UNINSTALL=1 ;;
    --dashboard-plugin) DASHBOARD=1 ;;
    --all) ALL=1 ;;
    --update) UPDATE=1 ;;
    --before-write)
      [ -n "${2:-}" ] || die "--before-write needs a file"
      BEFORE_WRITE="$2"
      shift ;;
    -h|--help) usage; exit 0 ;;
    *) die "unknown option: $1 (see --help)" ;;
  esac
  shift
done
if [ "$UPDATE" = 1 ]; then
  [ "$CREATE$FORCE_SOUL$UNINSTALL" = 000 ] || die "--update does not take --create-profiles, --force-soul or --uninstall"
  ALL=1
fi
if [ "$ALL" = 1 ] && [ "$DASHBOARD" = 1 ]; then die "--all and --update include --dashboard-plugin; leave it out"; fi
if [ -n "$BEFORE_WRITE" ]; then
  [ "$UPDATE" = 1 ] || die "--before-write works only with --update"
  { [ -f "$BEFORE_WRITE" ] && [ -x "$BEFORE_WRITE" ]; } || die "--before-write: not an executable file: $BEFORE_WRITE"
fi

skills_for() { # profile -> its skill names, space separated
  case "$1" in
    if-pm) echo issue-flow-pm spec-to-issues spec-update project-planner project-inherit project-review repo-mirror ;;
    if-worker) echo issue-flow-worker ;;
    if-checker) echo issue-flow-checker ;;
    if-verifier) echo issue-flow-verifier ;;
    if-auditor) echo issue-flow-auditor ;;
    if-explorer) echo issue-flow-explorer ;;
    if-scribe) echo issue-flow-scribe ;;
    if-product|if-architect|if-ux|if-qa|if-architect-2|if-challenger|if-interviewer) ;;   # planning roles: no skill
  esac
}
card_role() { local r; for r in "${CARD_ROLES[@]}"; do [ "$r" = "$1" ] && return 0; done; return 1; }
guarded() { local r; for r in "${GUARDED_ROLES[@]}"; do [ "$r" = "$1" ] && return 0; done; return 1; }
reads_tracker() { local r; for r in "${READ_ROLES[@]}"; do [ "$r" = "$1" ] && return 0; done; return 1; }
guards_of() { # profile -> the key of each of its guards: <profile> for one of the first three, <profile>+read
  if guarded "$1" || [ "$1" = "$PM_ROLE" ] || [ "$1" = "$INTERVIEW_ROLE" ]; then echo "$1"; fi
  if reads_tracker "$1"; then echo "$1+read"; fi
}
is_role() { local r; for r in "${ROLES[@]}"; do [ "$r" = "$1" ] && return 0; done; return 1; }
description_for() {
  case "$1" in
    if-pm) echo "issue-flow project manager: plans, launches and gates work cards." ;;
    if-worker) echo "issue-flow worker: implements one issue per card." ;;
    if-checker) echo "issue-flow checker: independently verifies acceptance criteria; read-only." ;;
    if-verifier) echo "issue-flow verifier: checks a deployed change against its URL; read-only." ;;
    if-auditor) echo "issue-flow auditor: audits a project against its spec and standards; read-only." ;;
    if-explorer) echo "issue-flow explorer: explores a running application and reports what it finds; read-only." ;;
    if-scribe) echo "issue-flow scribe: writes user documentation from a running application." ;;
    if-product) echo "issue-flow product planner: scope, users and priorities in a planning room; read-only." ;;
    if-architect) echo "issue-flow architect: stack, data model, interfaces and repository layout in a planning room; read-only." ;;
    if-ux) echo "issue-flow UX planner: flows, screens and states in a planning room; read-only." ;;
    if-qa) echo "issue-flow QA planner: testability and acceptance criteria in a planning room; read-only." ;;
    if-interviewer) echo "issue-flow interviewer: talks an idea through with the operator before the planning room and writes idea.md; writes nothing else." ;;
    if-architect-2) echo "issue-flow second architect: an independent view of the architecture from another model in a planning room; read-only." ;;
    if-challenger) echo "issue-flow challenger: argues against what a planning room is about to record, the operator's answers included; read-only." ;;
  esac
}
profile_dir() { echo "$HERMES_ROOT/profiles/${1%+read}"; }   # profile, or the key of a guard

# ---- source files must exist -------------------------------------------------------------
check_sources() {
  local r f s
  for r in "${ROLES[@]}"; do
    [ -f "$REPO/profiles/$r/SOUL.md" ] || die "missing $REPO/profiles/$r/SOUL.md"
    for s in $(skills_for "$r"); do
      [ -f "$REPO/skills/$s/SKILL.md" ] || die "missing $REPO/skills/$s/SKILL.md"
    done
  done
  for f in "${SHARED_REFS[@]}"; do
    [ -f "$REPO/references/$f" ] || die "missing $REPO/references/$f"
  done
  [ -f "$REPO/skills/issue-flow-pm/scripts/gitea-ci-watch.sh" ] || die "missing gitea-ci-watch.sh"
  [ -f "$REPO/skills/issue-flow-pm/scripts/trusted_text.py" ] || die "missing trusted_text.py"
  # project-inherit runs this one from the project-planner skill beside it (contract 12.37).
  [ -f "$REPO/skills/project-planner/scripts/plan-state.py" ] || die "missing plan-state.py"
  [ -f "$REPO/hooks/$GUARD_NAME" ] || die "missing $REPO/hooks/$GUARD_NAME"
  [ -f "$REPO/hooks/$PLANNING_GUARD_NAME" ] || die "missing $REPO/hooks/$PLANNING_GUARD_NAME"
  [ -f "$REPO/hooks/$READ_GUARD_NAME" ] || die "missing $REPO/hooks/$READ_GUARD_NAME"
  for f in plugin.yaml __init__.py; do
    [ -f "$REPO/plugins/$CHANNELS_NAME/$f" ] || die "missing $REPO/plugins/$CHANNELS_NAME/$f"
  done
}

# ---- default models (contract 12.39): read before the first write --------------------------
load_models() {
  local file="$REPO/models.json" out values
  [ -f "$file" ] || die "missing $file"
  out="$(python3 - "$file" 2>&1 <<'PY'
import json, sys
try:
    with open(sys.argv[1], encoding="utf-8") as fh:
        data = json.load(fh)
except (OSError, ValueError) as error:
    sys.exit(str(error))
defaults = data.get("defaults") if isinstance(data, dict) else None
found = []
for key in ("architect2", "challenger"):
    value = defaults.get(key) if isinstance(defaults, dict) else None
    pair = [value.get("provider"), value.get("model")] if isinstance(value, dict) else [None]
    if not all(isinstance(v, str) and v.split() == [v] for v in pair):
        sys.exit("no model and provider for " + key)
    found += pair
print("\n".join(found))
PY
)" || die "cannot read the default models from $file: $out"
  mapfile -t values <<<"$out"
  ARCHITECT2_PROVIDER="${ARCHITECT2_PROVIDER:-${values[0]}}"
  ARCHITECT2_MODEL="${ARCHITECT2_MODEL:-${values[1]}}"
  CHALLENGER_PROVIDER="${CHALLENGER_PROVIDER:-${values[2]}}"
  CHALLENGER_MODEL="${CHALLENGER_MODEL:-${values[3]}}"
}

# Do two directory trees hold the same files, contents and exec bits? exit 0 when equal.
same_tree() {
  python3 - "$1" "$2" <<'PY'
import os, sys
def walk(root):
    out = {}
    for d, dirs, files in os.walk(root):
        dirs.sort()
        for f in files:
            p = os.path.join(d, f)
            rel = os.path.relpath(p, root)
            with open(p, "rb") as fh:
                out[rel] = (fh.read(), os.access(p, os.X_OK))
    return out
a, b = sys.argv[1:3]
sys.exit(0 if os.path.isdir(a) and os.path.isdir(b) and walk(a) == walk(b) else 1)
PY
}

# The checksum of a skill folder (contract 12.82), and of the plugin in the PM profile (12.85): the path, the content
# and the executable bit of each file. A script that ran leaves __pycache__ and *.pyc files, so they do not count. A
# link counts as a link. No output and exit 1 when something in the folder cannot be read.
tree_sum() {
  python3 - "$1" 2>/dev/null <<'PY'
import hashlib, json, os, stat, sys
root, rows = sys.argv[1], []
def fail(error):
    raise error
def add(path, rel):
    mode = os.lstat(path).st_mode
    if stat.S_ISLNK(mode):
        kind, data = "link", os.fsencode(os.readlink(path))
    elif stat.S_ISREG(mode):
        kind = "exec" if mode & 0o100 else "file"
        with open(path, "rb") as fh:
            data = fh.read()
    else:
        sys.exit(1)     # a pipe or a device: a read of it can wait for ever
    rows.append([rel, kind, hashlib.sha256(data).hexdigest()])
if os.path.islink(root) or not os.path.isdir(root):
    add(root, "")
else:
    for folder, dirs, files in os.walk(root, onerror=fail):
        for name in files + dirs:
            path = os.path.join(folder, name)
            if os.path.islink(path) or name in files and not name.endswith(".pyc"):
                add(path, os.path.relpath(path, root))
        dirs[:] = [name for name in dirs if name != "__pycache__"]
print(hashlib.sha256(json.dumps(sorted(rows), separators=(",", ":")).encode()).hexdigest())
PY
}

nonempty_text() { [ -s "$1" ] && grep -q '[^[:space:]]' "$1"; }

# ---- the way into place (contract 12.65) --------------------------------------------------
# Everything is built in a folder of this run at the top of the target, and then renamed into place.
# That folder is on the file system of the target, and not below a skills/ or plugins/ folder,
# where Hermes would find a skill or a plugin in it.
BUILD_NAME=.issue-flow-install
BUILD="" NEAR="" STEP=0 SWAP_OLD="" SWAP_DST="" MADE_STATE_DIR=0 LOCKED=0
NAME_KEPT=0                       # 1 while --all or --update writes and has not ended well

cleanup() {
  local d
  # A run that ends between the two renames of a folder puts the old one back.
  if [ -n "$SWAP_DST" ] && [ ! -e "$SWAP_DST" ] && { [ -e "$SWAP_OLD" ] || [ -L "$SWAP_OLD" ]; }; then
    mv -T "$SWAP_OLD" "$SWAP_DST" || { name_kept || true; return 0; }
  fi
  if [ -n "$BUILD" ]; then
    for d in "$HERMES_ROOT"/profiles/*/"${BUILD##*/}" "$BUILD"; do
      [ -d "$d" ] || continue
      { rescue "$d" && rm -rf "$d"; } || true
    done
  fi
  name_kept || true
  if [ "$LOCKED" = 1 ]; then rmdir "$RUN_LOCK" 2>/dev/null || true; fi
  if [ "$MADE_STATE_DIR" = 1 ]; then rmdir "$STATE_DIR" 2>/dev/null || true; fi
  return 0
}
trap cleanup EXIT

# Lock the folder that an open descriptor stands for. Exit 1 when another run holds it, or when the path is
# another folder by now. Exit 2 when this file system has no locks. The lock ends with the run, so a run
# that was killed leaves none.
lock_folder() { # descriptor folder
  python3 - "$1" "$2" <<'PY'
import fcntl, os, sys
fd, path = int(sys.argv[1]), sys.argv[2]
try:
    fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
except BlockingIOError:
    sys.exit(1)
except OSError:
    sys.exit(2)
try:
    held, there = os.fstat(fd), os.stat(path)
except OSError:
    sys.exit(1)
sys.exit(0 if (held.st_dev, held.st_ino) == (there.st_dev, there.st_ino) else 1)
PY
}

# Remove the build folders of runs that stopped halfway. It can move a skill to replaced-skills/, so it comes after
# read_applied and open_build, and after the last stop of --update.
sweep() {
  local d
  [ "$DRY" = 0 ] || return 0
  for d in "$HERMES_ROOT/$BUILD_NAME".*; do
    [ -d "$d" ] || continue
    { lock_folder 7 "$d" && rescue "$d" && rm -rf "$d"; } 7<"$d" || true   # a run at work holds the lock of its own
  done
  for d in "$HERMES_ROOT"/profiles/*/"$BUILD_NAME".*; do
    [ -d "$d" ] || continue
    [ -e "$HERMES_ROOT/${d##*/}" ] || { rescue "$d" && rm -rf "$d"; } || true
  done
}

open_build() {
  local rc
  if [ "$DRY" = 1 ]; then BUILD="$(mktemp -d)"; return; fi
  mkdir -p "$HERMES_ROOT"
  while :; do
    BUILD="$(mktemp -d "$HERMES_ROOT/$BUILD_NAME.XXXXXX")"
    rc=0
    { exec 8<"$BUILD"; } 2>/dev/null || continue
    lock_folder 8 "$BUILD" || rc=$?
    # 1: a sweep of another run took the folder before it had its lock, so take a new one.
    # 2: no locks on this file system, and then no run sweeps either.
    [ "$rc" = 1 ] || return 0
  done
}

# The device and the mount: a rename fails between two mounts of one file system, too.
device() { stat -Lc '%d %m' "$1"; }

# Set NEAR to a build folder on the file system of a place. A profile can be on another one than the target.
near() { # folder of the place, folder that can hold a build folder
  NEAR="$BUILD"
  if [ "$(device "$1")" != "$(device "$BUILD")" ]; then
    NEAR="$2/${BUILD##*/}"
    mkdir -p "$NEAR"
  fi
}

one_file_system() { # folder of places, folder that can hold a build folder
  [ ! -d "$1" ] || [ "$(device "$1")" = "$(device "$2")" ] \
    || die "$1 is on another file system than $2, so nothing can be renamed into it"
}

check_role_places() {
  local p pd
  for p in "${ROLES[@]}"; do
    pd="$(profile_dir "$p")"
    one_file_system "$pd/skills" "$pd"
    one_file_system "$pd/hooks" "$pd"
    one_file_system "$pd/replaced-skills" "$pd"
  done
  pd="$(profile_dir "$PM_ROLE")"
  one_file_system "$pd/plugins" "$pd"
}

check_dashboard_places() {
  one_file_system "$HERMES_ROOT/plugins" "$HERMES_ROOT"
  one_file_system "$STATE_DIR" "$HERMES_ROOT"
}

# The older runs can bring other files into place than those of the commit in applied.json. So that commit
# goes out of the file directly before their first change, and the next look of projects.py update brings its
# own version back (contract 12.71).
FORGET_COMMIT=0                   # 1 in an older run until its first change
before_change() {
  [ "$FORGET_COMMIT" = 1 ] || return 0
  FORGET_COMMIT=0
  edit_applied
}

# Nothing: take the commit out. Else three words for each thing to add, as in ROWS. Everything else stays.
edit_applied() {
  local forget="$FORGET_COMMIT"
  [ -f "$APPLIED" ] || return 0
  python3 - "$APPLIED" "$@" >"$BUILD/applied.json" <<'PY' || return 0   # exit 1: there is nothing to write
import json, sys
path, rows = sys.argv[1], sys.argv[2:]
try:
    with open(path, encoding="utf-8") as fh:
        data = json.load(fh)
except (OSError, ValueError):
    sys.exit(1)
if not isinstance(data, dict):
    sys.exit(1)
before = json.dumps(data)
def part(record, key, kind):
    if not isinstance(record.get(key), kind):
        record[key] = kind()
    return record[key]
for key, name, value in zip(rows[::3], rows[1::3], rows[2::3]):
    prefix, _, kind = key.rpartition(".")
    found = part(part(data, prefix, dict) if prefix else data, kind, dict)
    if kind == "skillSums":
        profile, _, skill = name.partition("/")
        part(found, profile, dict)[skill] = value
    elif kind != "skills":
        found[name] = value
    elif value not in part(found, name, list):
        found[name].append(value)
if not rows and data.get("commit") is not None:
    data["commit"] = None
if json.dumps(data) == before:
    sys.exit(1)
print(json.dumps(data))
PY
  FORGET_COMMIT=0   # the record is no change of the target, so the commit stays when nothing else changes
  place_file "$BUILD/applied.json" "$APPLIED" keep "$HERMES_ROOT"
  FORGET_COMMIT="$forget"
}

# ---- a skill folder that goes away (contract 12.82) ------------------------------------------
# No run deletes a skill folder with a content that install.sh did not write. Each folder below skills/ goes away
# through take_skill and settle_skill, and through nothing else. The names in a build folder:
#   old/<profile>/<skill>  taken away and not looked at again: rescue decides
#   trash.*                a content of install.sh, or a plugin: it can be deleted at any time
declare -A OLD_SUMS UNFINISHED_SUMS           # checksum by <profile>/<skill>, from applied.json
declare -A NEW_SUMS                           # checksum by skill: what this version writes
declare -A KEPT                               # lines OPEN by profile, for open_points
UNKNOWN=()                                    # new places of the folders of which nobody can say whether they were changed
KEEP="" STAMP=""

build_once() { # skill -> $BUILD/skill.$1 and its checksum
  [ -z "${NEW_SUMS[$1]:-}" ] || return 0
  build_skill "$1"
  NEW_SUMS[$1]="$(tree_sum "$BUILD/skill.$1")" || die "cannot read $BUILD/skill.$1"
}

has_skill() { case " $(skills_for "$1") " in *" $2 "*) return 0 ;; esac; return 1; } # profile, skill: in this version?
named() { case " ${OLD_SKILLS[$1]:-} " in *" $2 "*) return 0 ;; esac; return 1; } # profile, skill: in the record?
recorded() { # profile, skill, checksum
  [ -n "$3" ] || return 1
  [ "$3" = "${OLD_SUMS[$1/$2]:-}" ] || [ "$3" = "${UNFINISHED_SUMS[$1/$2]:-}" ]
}

# Set KEEP to the place in replaced-skills/ when install.sh did not write what is in the folder, and name it for the
# operator. Else set it to nothing.
judge_skill() { # folder, profile, skill
  local p="$2" skill="$3" sum n=1 base
  KEEP=""
  sum="$(tree_sum "$1")" || sum=""
  if recorded "$p" "$skill" "$sum"; then return 0; fi
  if has_skill "$p" "$skill"; then
    build_once "$skill"
    if [ "$sum" = "${NEW_SUMS[$skill]}" ]; then return 0; fi
  fi
  STAMP="${STAMP:-$(date -u +%Y%m%dT%H%M%SZ)}"
  base="$(profile_dir "$p")/replaced-skills/$skill-$STAMP"
  KEEP="$base"
  while [ -e "$KEEP" ] || [ -L "$KEEP" ]; do n=$((n + 1)); KEEP="$base-$n"; done
  # A record with the names of the skills and not this one says that the folder is the one of the operator.
  if [ -z "${OLD_SUMS[$p/$skill]:-}" ] && { [ "$HAS_SKILLS" = 0 ] || named "$p" "$skill"; }; then
    UNKNOWN+=("$KEEP")
  elif [ "$ALL" = 1 ] && [ "$UNINSTALL" = 0 ]; then
    KEPT[$p]="${KEPT[$p]:-}OPEN: the skill $skill of $p was changed; the old folder is in $KEEP"$'\n'
  else
    say "$p: the skill $skill was changed; the old folder is in $KEEP"
  fi
}

say_unknown() { # one line for all folders that judge_skill could not tell
  [ "${#UNKNOWN[@]}" -gt 0 ] || return 0
  echo "OPEN: it is not known which skills were changed before this run; the old folders are in $HERMES_ROOT/profiles/*/replaced-skills/"
}

# A run that fails before open_points still names each folder that it moved (contract 12.90). A line can be there for a
# folder that was not moved or that cleanup put back, so only a folder at its new place counts.
name_kept() {
  local p line path found=()
  [ "$NAME_KEPT" = 1 ] || return 0
  for p in "${!KEPT[@]}"; do
    while IFS= read -r line; do
      path="${line##*; the old folder is in }"
      if [ -n "$path" ] && { [ -e "$path" ] || [ -L "$path" ]; }; then echo "$line"; fi
    done <<<"${KEPT[$p]}"
  done | sort
  for path in ${UNKNOWN[@]+"${UNKNOWN[@]}"}; do
    if [ -e "$path" ] || [ -L "$path" ]; then found+=("$path"); fi
  done
  UNKNOWN=(${found[@]+"${found[@]}"})
  say_unknown
}

take_skill() { # profile, skill; after near. A dry run only names the folder
  local target
  target="$(profile_dir "$1")/skills/$2"
  judge_skill "$target" "$1" "$2"
  [ "$DRY" = 0 ] || return 0
  if [ -n "$KEEP" ]; then
    mkdir -p "$(dirname "$KEEP")"
    SWAP_OLD="$KEEP"
  else
    mkdir -p "$NEAR/old/$1"
    SWAP_OLD="$NEAR/old/$1/$2"
  fi
  SWAP_DST="$target"
  mv -T "$target" "$SWAP_OLD"
}

# A session can have written into the folder between the checksum and the rename. Nobody finds it at its new place, so
# the second look is the last word.
settle_skill() { # profile, skill; after take_skill and the new folder, if one comes
  SWAP_DST=""
  if [ -e "$NEAR/old/$1/$2" ] || [ -L "$NEAR/old/$1/$2" ]; then clear_away "$NEAR" "$NEAR/old/$1/$2" "$1" "$2"; fi
}

clear_away() { # build folder, skill folder in it, profile, skill
  # A profile that is gone gets no new folder, and no line names one. The build folder stays then.
  [ -d "$(profile_dir "$3")" ] || return 1
  judge_skill "$2" "$3" "$4"
  if [ -z "$KEEP" ]; then mv -T "$2" "$1/trash.$3.$4"
  else mkdir -p "$(dirname "$KEEP")" && mv -T "$2" "$KEEP"
  fi
}

rescue() { # build folder: move each skill in it that is not from install.sh; exit 1 when the folder must stay
  local d p
  for d in "$1"/old/*/*; do
    if [ ! -e "$d" ] && [ ! -L "$d" ]; then continue; fi
    p="${d%/*}"
    clear_away "$1" "$d" "${p##*/}" "${d##*/}" || return 1
  done
  # The versions before 12.82 gave the folder a number and no name.
  for d in "$1"/old.* "$1"/gone.*; do
    if [ ! -d "$d" ] || [ -f "$d/plugin.yaml" ]; then continue; fi
    numbered_skill "$1" "$d" || return 1
  done
}

numbered_skill() { # build folder, skill folder in it: find its name and its profile, and clear it away
  local name p="${1%/*}" r
  name="$(awk '/^name:/ { print $2; exit }' "$2/SKILL.md" 2>/dev/null)" || return 1
  [[ "$name" =~ ^[a-z0-9][a-z0-9_-]*$ ]] || return 1
  if [ "$p" != "$HERMES_ROOT" ]; then
    clear_away "$1" "$2" "${p##*/}" "$name"
    return
  fi
  for r in "${ROLES[@]}"; do
    if has_skill "$r" "$name" || named "$r" "$name"; then
      clear_away "$1" "$2" "$r" "$name"
      return
    fi
  done
  return 1
}

# Between the two renames the place is empty for a very short moment. The old folder is deleted at the end of the run, but
# for a changed skill, which take_skill puts into replaced-skills/.
place_folder() { # built folder, its place, folder that can hold a build folder; for a skill also: profile, skill
  local new="$1" dst="$2"
  before_change
  mkdir -p "$(dirname "$dst")"
  near "$(dirname "$dst")" "$3"
  STEP=$((STEP + 1))
  if [ "$NEAR" != "$BUILD" ]; then
    new="$NEAR/new.$STEP"
    cp -R "$1" "$new"
  fi
  if [ -e "$dst" ] || [ -L "$dst" ]; then
    if [ $# = 5 ]; then take_skill "$4" "$5"
    else
      SWAP_OLD="$NEAR/trash.$STEP"
      SWAP_DST="$dst"
      mv -T "$dst" "$SWAP_OLD"
    fi
  fi
  mv -T "$new" "$dst"
  SWAP_DST=""
  if [ $# = 5 ]; then settle_skill "$4" "$5"; fi
}

place_file() { # source, its place, mode (755, keep, or exec: keep and executable), folder that can hold a build folder
  local dst="$2" new
  before_change
  mkdir -p "$(dirname "$dst")"
  near "$(dirname "$dst")" "$4"
  STEP=$((STEP + 1))
  new="$NEAR/file.$STEP"
  cp "$1" "$new"
  if [ "$3" = 755 ]; then chmod 755 "$new"
  elif [ -e "$dst" ]; then chmod --reference="$dst" "$new"
  fi
  if [ "$3" = exec ]; then chmod +x "$new"; fi
  mv -fT "$new" "$dst"
}

# ---- the build: the exact tree of each skill and plugin ------------------------------------
build_plugin() { # plugin name -> $BUILD/plugin.$1
  mkdir -p "$BUILD/plugin.$1"
  cp -R "$REPO/plugins/$1/." "$BUILD/plugin.$1/"
  find "$BUILD/plugin.$1" \( -name __pycache__ -o -name '*.pyc' \) -prune -exec rm -rf {} + 2>/dev/null || true
}

# Everything that a run with --all or --update writes. After it, the run reads nothing from the
# repository, because Hermes can replace the checkout at any time.
build_all() {
  local p s
  VERSION="$(source_version)"   # before the second look at the commit, so both are of the same files
  for p in "${ROLES[@]}"; do
    for s in $(skills_for "$p"); do build_once "$s"; done
    mkdir -p "$BUILD/source/profiles/$p"
    cp "$REPO/profiles/$p/SOUL.md" "$BUILD/source/profiles/$p/"
  done
  build_plugin "$PLUGIN_NAME"
  build_plugin "$OVERSIGHT_NAME"
  build_plugin "$CHANNELS_NAME"
  mkdir -p "$BUILD/source/hooks" "$BUILD/source/scripts"
  cp "$REPO/hooks/$GUARD_NAME" "$REPO/hooks/$PLANNING_GUARD_NAME" "$REPO/hooks/$READ_GUARD_NAME" "$BUILD/source/hooks/"
  cp "$REPO/scripts/projects.py" "$REPO/scripts/room_client.py" "$BUILD/source/scripts/"
  SRC="$BUILD/source"
}

build_skill() { # $1 skill name -> $BUILD/skill.$1
  local skill="$1" dest f
  dest="$BUILD/skill.$skill"
  mkdir -p "$dest"
  cp -R "$REPO/skills/$skill/." "$dest/"
  find "$dest" \( -name __pycache__ -o -name '*.pyc' \) -prune -exec rm -rf {} + 2>/dev/null || true
  mkdir -p "$dest/references"
  for f in "${SHARED_REFS[@]}"; do
    if [ -e "$dest/references/$f" ] && ! cmp -s "$dest/references/$f" "$REPO/references/$f"; then
      die "skill $skill already has a different references/$f"
    fi
    cp "$REPO/references/$f" "$dest/references/$f"
  done
  # Links to the shared references are written for the repository layout
  # (<repo>/references/). In an installed skill those files are in its own references/.
  python3 - "$dest" <<'PY'
import pathlib, sys
root = pathlib.Path(sys.argv[1])
for path in root.rglob("*.md"):
    text = path.read_text(encoding="utf-8")
    if path.parent == root:
        new = text.replace("../../references/", "references/")
    elif path.parent.name == "references":
        new = text.replace("../../../references/", "")
    else:
        continue
    if new != text:
        path.write_text(new, encoding="utf-8")
PY
  if [ "$skill" = issue-flow-worker ]; then
    mkdir -p "$dest/scripts"
    cp "$REPO/skills/issue-flow-pm/scripts/gitea-ci-watch.sh" "$dest/scripts/gitea-ci-watch.sh"
    chmod +x "$dest/scripts/gitea-ci-watch.sh"
    # The one way to read tracker text (contract 12.103).
    cp "$REPO/skills/issue-flow-pm/scripts/trusted_text.py" "$dest/scripts/trusted_text.py"
  fi
}

# ---- per-profile steps; each sets a status word used by the summary ---------------------
declare -A S_SKILL S_SKILLS S_SOUL S_GUARD S_TOOLS S_MODEL
declare -A SOULS OLD_SOULS UNFINISHED_SOULS   # checksum of SOUL.md by profile: for applied.json, and from it
# The guard entries in config.yaml (contract 12.71), each by its key of guards_of. The key stands in applied.json, too.
declare -A GUARDS OLD_GUARDS UNFINISHED_GUARDS
declare -A GUARD_STATE NEW_GUARDS             # plan_guard: what to do with the entry, and its checksum in this version
declare -A GUARD_LIST GUARD_TIMING            # plan_guard: the list with an edited entry; 1 for a new timeout or fail_closed
declare -A OLD_SKILLS                         # names of the skills by profile, from applied.json
declare -A FOREIGN                            # find_foreign: skills by profile that issue-flow did not place
HAS_SKILLS=0                                  # 1 when applied.json has the key skills
LEFT=()                                       # profiles in applied.json that are no role any more
UNINSTALLED=0                                 # 1 when applied.json says that issue-flow was uninstalled
UNFINISHED_RESTART=0                          # 1 when a run that stopped halfway changed a plugin

install_skill() { # profile: every skill of the profile, one status word for the summary
  local p="$1" skill pd target state word seen="" names=()
  pd="$(profile_dir "$p")"
  if [ -z "$(skills_for "$p")" ]; then   # a role with no skill installs nothing and says nothing
    S_SKILL[$p]=-
    S_SKILLS[$p]=-
    return
  fi
  for skill in $(skills_for "$p"); do
    target="$pd/skills/$skill"
    build_once "$skill"
    if [ "$UPDATE" = 1 ] && foreign "$p" "$skill"; then
      say "$p: skill $skill is not from issue-flow and stays"
      word=kept
    elif [ "$(tree_sum "$target")" = "${NEW_SUMS[$skill]}" ]; then
      say "$p: skill $skill unchanged"
      word=unchanged
    else
      word=installed
      if [ -e "$target" ] || [ -L "$target" ]; then word=replaced; fi
      say "$p: $word skill $skill -> $target"
      if [ "$DRY" = 0 ]; then
        place_folder "$BUILD/skill.$skill" "$target" "$pd" "$p" "$skill"
        # write_unfinished left it out. From here on the folder is the one of issue-flow.
        if foreign "$p" "$skill"; then edit_applied unfinished.skills "$p" "$skill"; fi
      elif [ "$word" = replaced ]; then take_skill "$p" "$skill"
      fi
    fi
    if [ "$word" != kept ]; then names+=("$skill"); fi
    case "+$seen+" in *"+$word+"*) ;; *) seen="${seen:+$seen+}$word" ;; esac
  done
  S_SKILL[$p]="$seen"
  S_SKILLS[$p]="$(IFS=,; echo "${names[*]:--}")"
}

# A folder with the name of a skill of this version that differs from it, and that applied.json does not name.
# An applied.json without the key skills says nothing about it (contract 12.75).
# An uninstall also builds here each skill that judge_skill compares later, so a build that fails stops it before its
# first change.
find_foreign() { # after read_applied and open_build: sets FOREIGN
  local p skill target sum
  [ "$HAS_SKILLS$UNINSTALL" != 00 ] || return 0
  for p in "${ROLES[@]}"; do
    for skill in $(skills_for "$p"); do
      if [ "$UNINSTALL" = 0 ] && named "$p" "$skill"; then continue; fi
      target="$(profile_dir "$p")/skills/$skill"
      if [ ! -e "$target" ] && [ ! -L "$target" ]; then continue; fi
      sum="$(tree_sum "$target")" || sum=""
      if recorded "$p" "$skill" "$sum"; then continue; fi
      build_once "$skill"
      if [ "$HAS_SKILLS" = 0 ] || named "$p" "$skill" || [ "$sum" = "${NEW_SUMS[$skill]}" ]; then continue; fi
      FOREIGN[$p]="${FOREIGN[$p]:-} $skill"
    done
  done
}
foreign() { case " ${FOREIGN[$1]:-} " in *" $2 "*) return 0 ;; esac; return 1; } # profile, skill
known_skills() { # profile -> its skills in this version without the ones of the operator
  local s
  for s in $(skills_for "$1"); do foreign "$1" "$s" || echo "$s"; done
}

taken_away() { # profile -> the skills whose folder this run replaces or moves; after find_foreign
  local p="$1" skill target
  for skill in $(skills_for "$p") ${OLD_SKILLS[$p]:-}; do
    target="$(profile_dir "$p")/skills/$skill"
    if [ ! -e "$target" ] && [ ! -L "$target" ]; then continue; fi
    if [ "$UNINSTALL" = 1 ]; then
      if foreign "$p" "$skill"; then continue; fi
    elif ! has_skill "$p" "$skill"; then
      [ "$ALL" = 1 ] || continue       # remove_gone_skills does the same
    elif [ "$UPDATE" = 1 ] && foreign "$p" "$skill"; then continue
    elif [ "$(tree_sum "$target")" = "${NEW_SUMS[$skill]}" ]; then continue
    fi
    echo "$skill"
  done | awk '!seen[$0]++'
}

# A rename into another folder needs the right to write in the folder itself, too, because its entry ".." changes. So
# a run looks at each folder that goes away before its first write (contract 12.90). A link has no such entry.
check_skill_folders() { # after find_foreign
  local p skill skills target path taken paths=()
  for p in "${ROLES[@]}"; do
    if [ "$UNINSTALL" = 0 ]; then
      for skill in $(skills_for "$p"); do build_once "$skill"; done
    fi
    taken="$(taken_away "$p")"
    [ -n "$taken" ] || continue
    skills="$(profile_dir "$p")/skills"
    [ -w "$skills" ] || paths+=("$skills")
    for skill in $taken; do
      target="$skills/$skill"
      if [ -d "$target" ] && [ ! -L "$target" ] && [ ! -w "$target" ]; then paths+=("$target"); fi
    done
  done
  [ "${#paths[@]}" -gt 0 ] || return 0
  for path in "${paths[@]}"; do
    echo "the skill folder $path cannot be moved: the right to write is missing; run: chmod u+w $path. Nothing was changed." >&2
  done
  exit 1
}

# Only read_applied fills OLD_SKILLS, and it takes nothing but names of one folder below skills/.
remove_gone_skills() { # profile: the skills that an earlier run installed and that this version does not have
  local p="$1" pd skill target
  [ "$ALL" = 1 ] || return 0       # an older run removes no skill
  pd="$(profile_dir "$p")"
  for skill in ${OLD_SKILLS[$p]:-}; do
    if has_skill "$p" "$skill"; then continue; fi
    target="$pd/skills/$skill"
    [ -e "$target" ] || [ -L "$target" ] || continue
    say "$p: remove skill $skill"
    remove_skill "$p" "$skill"
  done
}

remove_skill() { # profile, skill whose folder is there
  local pd
  pd="$(profile_dir "$1")"
  if [ "$DRY" = 0 ]; then near "$pd/skills" "$pd"; fi
  take_skill "$1" "$2"
  if [ "$DRY" = 0 ]; then settle_skill "$1" "$2"; fi
}

checksum() { local out; out="$(sha256sum <"$1")" && echo "${out%% *}"; }

not_edited() { # profile, its SOUL.md: with --update, is it a file that an earlier run wrote?
  [ "$UPDATE" = 1 ] && [ -n "${OLD_SOULS[$1]:-}" ] && [ "$(checksum "$2")" = "${OLD_SOULS[$1]}" ]
}

soul_state() { # profile, 1 when this run created it -> unchanged|kept|installed|overwritten
  local src="$SRC/profiles/$1/SOUL.md" dst
  dst="$(profile_dir "$1")/SOUL.md"
  if [ -e "$dst" ] && cmp -s "$src" "$dst"; then echo unchanged
  elif [ ! -e "$dst" ] || ! nonempty_text "$dst"; then echo installed
  elif [ "$FORCE_SOUL" = 1 ] || [ "$2" = 1 ] || not_edited "$1" "$dst"; then echo overwritten
  else echo kept
  fi
}

install_soul() { # profile, 1 when this run created it
  local p="$1" src dst state
  src="$SRC/profiles/$p/SOUL.md"; dst="$(profile_dir "$p")/SOUL.md"
  state="$(soul_state "$p" "$2")"
  S_SOUL[$p]=$state
  SOULS[$p]="$(checksum "$src")"
  case "$state" in
    unchanged) say "$p: SOUL.md unchanged" ;;
    kept)
      say "$p: SOUL.md kept: $dst is non-empty and differs from profiles/$p/SOUL.md (use --force-soul to overwrite)"
      SOULS[$p]="${OLD_SOULS[$p]:-}" ;;
    *)
      say "$p: $state SOUL.md -> $dst"
      if [ "$DRY" = 0 ]; then place_file "$src" "$dst" keep "$(profile_dir "$p")"; fi ;;
  esac
}

guard_command() { python3 -c 'import shlex,sys; print("python3 " + shlex.quote(sys.argv[1]))' "$1"; }

guard_label() { # key of the guard
  case "$1" in *+read) echo "tracker-read guard" ;; "$PM_ROLE") echo "planning guard" ;; "$INTERVIEW_ROLE") echo "interview guard" ;; *) echo guard ;; esac
}
guard_name() { # key of the guard
  case "$1" in *+read) echo "$READ_GUARD_NAME"; return ;; esac
  if guarded "$1"; then echo "$GUARD_NAME"; else echo "$PLANNING_GUARD_NAME"; fi
}
guard_matcher() { # key of the guard
  case "$1" in *+read) echo terminal; return ;; esac
  if guarded "$1"; then echo "$GUARD_MATCHER"; else echo "$PLANNING_MATCHER"; fi
}
# A fault of the tracker-read guard must not stop a run, so its entry lets the call pass.
guard_closed() { case "$1" in *+read) echo false ;; *) echo true ;; esac; } # key of the guard

guard_call() { # key of the guard -> the command of its guard entry
  local flag=""
  if [ "$1" = "$INTERVIEW_ROLE" ]; then flag=" $INTERVIEW_FLAG"; fi
  echo "$(guard_command "$(profile_dir "$1")/hooks/$(guard_name "$1")")$flag"
}

guard_entry() { # key of the guard -> its entry of hooks.pre_tool_call in this version, as JSON
  python3 -c '
import json, sys
print(json.dumps({"matcher": sys.argv[1], "command": sys.argv[2], "timeout": 10,
                  "fail_closed": sys.argv[3] == "true"}))
' "$(guard_matcher "$1")" "$(guard_call "$1")" "$(guard_closed "$1")"
}

print_guard_manual() { # profile command
  cat <<EOF
$1: ACTION NEEDED: register the read-only guard in $(profile_dir "$1")/config.yaml:
    hooks:
      pre_tool_call:
        - matcher: "$GUARD_MATCHER"
          command: "$2"
          timeout: 10
          fail_closed: true
EOF
}

place_guard() { # profile (a guarded role)
  local p="$1" pd src dst
  pd="$(profile_dir "$p")"; src="$SRC/hooks/$GUARD_NAME"; dst="$pd/hooks/$GUARD_NAME"
  if [ -f "$dst" ] && cmp -s "$src" "$dst" && [ -x "$dst" ]; then
    say "$p: guard $GUARD_NAME unchanged"
    S_GUARD[$p]=unchanged
  else
    local state=installed
    [ -e "$dst" ] && state=replaced
    say "$p: $state guard -> $dst"
    if [ "$DRY" = 0 ]; then place_file "$src" "$dst" exec "$pd"; fi
    S_GUARD[$p]=$state
  fi
}

# ---- the guard entry in config.yaml (contract 12.71) ----------------------------------------
# Set GUARD_STATE of a guard:
#   equal       the entry is there
#   absent      it is not there and can be added
#   others      it is not there, and the list has other hooks: the read-only guard touches no such list, and each
#               other guard only one that hermes gives as it stands in the file
#   replace     --all and --update: there is another one, and it may be replaced
#   edited      --update: there is another one that no run wrote
#   unreadable  hermes did not give the list: --all and --update, and each run for a read-only guard
# The older runs look for the name of the file only. --all and --update compare the whole entry.
plan_guard() { # key of the guard
  local p="$1" cfg name cur="[]" state=absent new timing old there=0
  cfg="$(profile_dir "$p")/config.yaml"
  name="$(guard_name "$p")"
  GUARD_TIMING[$p]=0
  if [ -f "$cfg" ] && grep -qF "$name" "$cfg"; then there=1; fi
  if [ "$ALL" = 0 ]; then
    if [ "$p" = "$INTERVIEW_ROLE" ] && [ "$there" = 1 ] && ! interview_registered "$cfg"; then there=0; fi
    if [ "$there" = 1 ]; then state=equal; fi
  else
    if [ "$there" = 1 ] && ! cur="$(read_pre_tool_call "$(profile_dir "$p")")"; then
      GUARD_STATE[$p]=unreadable
      return
    fi
    read -r state new timing old < <(compare_guard "$cur" "$(guard_entry "$p")" "$name" "${OLD_GUARDS[$p]:-}" "${UNFINISHED_GUARDS[$p]:-}")
    NEW_GUARDS[$p]="$new"
    OLD_GUARDS[$p]="$old"
    GUARD_LIST[$p]="$cur"
    if [ "$state" = edited ] && [ "$UPDATE" = 0 ]; then state=replace; fi
    if [ "$state" = replace ]; then GUARD_TIMING[$p]="$timing"; fi
  fi
  if [ "$state" = absent ]; then
    if guarded "$p"; then
      # Only hermes reads each YAML form of the list (contract 12.74). cur has the list already when the file
      # has the name of the guard.
      if [ "$there" = 0 ] && [ -f "$cfg" ] && grep -qF pre_tool_call "$cfg" \
         && ! cur="$(read_pre_tool_call "$(profile_dir "$p")")"; then
        state=unreadable
      elif [ "$cur" != "[]" ]; then
        state=others
      fi
    elif [ -f "$cfg" ] && grep -qF pre_tool_call "$cfg"; then
      # When hermes does not give the list, add_planning_entry asks again and reports the failed call.
      if cur="$(read_pre_tool_call "$(profile_dir "$p")")" && ! as_in_file "$cfg" "$cur" "$p"; then state=others; fi
    fi
  fi
  GUARD_STATE[$p]="$state"
  if [ "$ALL" = 0 ]; then older_guard_checksum "$p" "$name"; fi
}

# The older runs take an entry with the name of the file for the guard. It goes into applied.json only when it is
# equal to the one of this version. hermes gives the list for that, and only when the record would change.
older_guard_checksum() { # key of the guard, name of the guard file: sets NEW_GUARDS
  local p="$1" entry new cur state="${GUARD_STATE[$1]}"
  if [ "$DRY" = 1 ] || [ ! -f "$APPLIED" ]; then return 0; fi
  entry="$(guard_entry "$p")"
  read -r _ new _ < <(compare_guard "[]" "$entry" "$2" "" "")
  if [ "$state" = equal ] && [ "$new" != "${OLD_GUARDS[$p]:-}" ]; then
    cur="$(read_pre_tool_call "$(profile_dir "$p")")" || return 0
    read -r state _ < <(compare_guard "$cur" "$entry" "$2" "" "")
    [ "$state" = equal ] || return 0
  fi
  NEW_GUARDS[$p]="$new"
}

# Did `hermes config get` give each value of the list as it stands in the file? It fills in a ${VARIABLE}, and it
# masks the value of a key whose name says that it is a secret. Only a list without both may be written back
# (contract 12.73). These are the keys that Hermes reads in a hook (agent/shell_hooks/spec.py). None is masked.
# An entry with the exact command of a guard of this profile is no hook of the operator, so it does not count (12.104).
as_in_file() { # config.yaml, list that hermes gave, key of a guard of the profile
  local k own=()
  [ "$2" != "[]" ] || return 0
  for k in $(guards_of "${3%+read}"); do own+=("$(guard_call "$k")"); done
  python3 - "$1" "$2" "${own[@]}" 2>/dev/null <<'PY'
import json, sys
KEYS = {"matcher", "command", "timeout", "fail_closed", "failClosed", "async_rewake", "asyncRewake", "max_consecutive_wakes"}
with open(sys.argv[1], "rb") as fh:
    variable = b"${" in fh.read()
def plain(entry):
    return isinstance(entry, dict) and set(entry) <= KEYS and not any(isinstance(v, (dict, list)) for v in entry.values())
others = [e for e in json.loads(sys.argv[2]) if not (plain(e) and e.get("command") in sys.argv[3:])]
sys.exit(0 if not others or not variable and all(map(plain, others)) else 1)
PY
}

# -> the state, the checksum of the entry of this version, 1 when an entry has another timeout or fail_closed than
# this version and else 0, and the recorded checksum or nothing. An entry that an unfinished run wrote takes the
# place of the older one in the record, as a SOUL.md does.
compare_guard() { # list, entry, name of the guard file, checksum in guards, checksum in unfinished.guards
  python3 - "$@" <<'PY'
import hashlib, json, sys
hooks, entry, name, old, unfinished = json.loads(sys.argv[1]), json.loads(sys.argv[2]), *sys.argv[3:]
def checksum(value):
    return hashlib.sha256(json.dumps(value, sort_keys=True, separators=(",", ":")).encode()).hexdigest()
new = checksum(entry)
own = [e for e in hooks if isinstance(e, dict) and name in str(e.get("command", ""))]
found = [checksum(e) for e in own]
timing = any(e.get(key) != entry.get(key) for e in own for key in ("timeout", "fail_closed"))
if not found:
    state = "absent"
elif set(found) == {new}:
    state = "equal"
elif set(found) <= {new, old, unfinished}:
    state = "replace"
else:
    state = "edited"
print(state, new, int(timing), unfinished if unfinished in found else old)
PY
}

register_guard() { # key of the guard, after plan_guard and the files of the guard
  local p="$1" label word=registered
  label="$(guard_label "$p")"
  GUARDS[$p]="${NEW_GUARDS[$p]:-}"
  case "${GUARD_STATE[$p]}" in
    equal)
      say "${p%+read}: $label already registered in config.yaml"
      # An older run finds the entry by the name of the file, so it cannot replace an entry of an older version.
      if [ "$ALL" = 0 ] && ! grep -qF -- "$(guard_matcher "$p")" "$(profile_dir "$p")/config.yaml"; then
        echo "ACTION NEEDED: the $label entry of ${p%+read} in config.yaml does not have the tools of this version, so the guard does not run for all of them. Run install.sh --all to replace it."
      fi ;;
    edited)
      say "${p%+read}: $label entry in config.yaml was edited and stays"
      GUARDS[$p]="${OLD_GUARDS[$p]:-}"
      word=edited ;;
    others)
      echo "${p%+read}: config.yaml already has other pre_tool_call hooks; not replacing them."
      print_manual "$p" "$label"
      GUARDS[$p]="${OLD_GUARDS[$p]:-}"
      word=NOT-registered ;;
    unreadable)
      echo "${p%+read}: 'hermes config get hooks.pre_tool_call' failed, so the $label entry was not compared."
      # A run without --all has no next run that does this by itself, so it prints the step by hand.
      if [ "$ALL" = 0 ]; then print_manual "$p" "$label"; fi
      GUARDS[$p]="${OLD_GUARDS[$p]:-}"
      word=NOT-compared
      CALL_FAILED=1 ;;
    *)
      if ! write_guard_entry "$p" "$label"; then
        GUARDS[$p]="${OLD_GUARDS[$p]:-}"
        word=NOT-registered
        CALL_FAILED=1
      elif [ "$DRY" = 1 ]; then word=would-register
      fi ;;
  esac
  S_GUARD[$p]="${S_GUARD[$p]},$word"
}

# ---- the consent for a guard (contract 12.75) -----------------------------------------------
# A gateway serves these: the roles of a planning room and the interviewer. The other guarded roles only run
# cards, and Hermes approves the hooks of a card itself.
gateway_role() {
  case "${1%+read}" in "$PM_ROLE"|"$INTERVIEW_ROLE"|if-product|if-architect|if-ux|if-qa|"$ARCHITECT2_ROLE"|"$CHALLENGER_ROLE") return 0 ;; esac
  return 1
}

# Would a gateway run the guard entry of the profile? As agent/shell_hooks/consent.py: the event and the command are
# in the allowlist, or the setting accepts each hook. What cannot be read is no consent.
guard_approved() { # key of the guard, after register_guard
  local pd list value
  pd="$(profile_dir "$1")"
  if [ "${GUARD_STATE[$1]}" = edited ]; then list="${GUARD_LIST[$1]}"; else list="[$(guard_entry "$1")]"; fi
  python3 - "$list" "$(guard_name "$1")" "$pd/shell-hooks-allowlist.json" <<'PY' && return 0
import json, sys
hooks, name, path = json.loads(sys.argv[1]), sys.argv[2], sys.argv[3]
try:
    with open(path, encoding="utf-8-sig") as fh:
        data = json.load(fh)
except (OSError, ValueError):
    data = None
found = data.get("approvals") if isinstance(data, dict) else None
approved = [e.get("command") for e in (found if isinstance(found, list) else ())
            if isinstance(e, dict) and e.get("event") == "pre_tool_call"]
own = [str(e.get("command")).strip() for e in hooks if isinstance(e, dict) and name in str(e.get("command", ""))]
sys.exit(0 if all(command in approved for command in own) else 1)
PY
  value="$(at_home "$pd" config get --json hooks_auto_accept 2>/dev/null)" || return 1
  python3 - "$value" <<'PY'
import json, sys
try:
    value = json.loads(sys.argv[1])
except ValueError:
    value = None
if isinstance(value, str):
    value = value.strip().lower() in ("1", "true", "yes", "on")
sys.exit(0 if value is True else 1)
PY
}

write_guard_entry() { # key of the guard, label
  if [ "${GUARD_STATE[$1]}" = replace ]; then replace_guard_entry "$1" "$2"
  elif guarded "$1"; then first_guard_entry "$1"
  else add_planning_entry "$1" "$2"
  fi
}

# `hermes config set` replaces the whole list, so this is only for a profile without pre_tool_call hooks.
first_guard_entry() { # profile
  local p="$1" pd json
  pd="$(profile_dir "$p")"
  json="[$(guard_entry "$p")]"
  say "$p: register guard: HERMES_HOME=$pd $HERMES_BIN config set hooks.pre_tool_call '$json'"
  [ "$DRY" = 0 ] || return 0
  change_at_home "$pd" config set hooks.pre_tool_call "$json" >/dev/null && return 0
  echo "$p: 'hermes config set' failed."
  print_guard_manual "$p" "$(guard_call "$p")"
  return 1
}

# Only the one entry is written, by its number in the list. `hermes config get` fills in a ${VARIABLE} and masks the
# value of a key with a secret name, so a list that it gave must not be written back over the hooks of the operator.
replace_guard_entry() { # key of the guard, label
  local p="$1" pd entry cur back i ok=1 rows=()
  pd="$(profile_dir "$p")"
  entry="$(guard_entry "$p")"
  if [ "$DRY" = 0 ]; then
    if cur="$(read_pre_tool_call "$pd")"; then mapfile -t rows < <(replaced_guard "$cur" "$entry" "$(guard_name "$p")"); fi
    [ "${#rows[@]}" -gt 1 ] || ok=0
    for i in "${rows[@]:1}"; do
      change_at_home "$pd" config set "hooks.pre_tool_call.$i" "$entry" >/dev/null || ok=0
    done
    if [ "$ok" = 0 ] || ! back="$(read_pre_tool_call "$pd")" || ! same_json "${rows[0]}" "$back"; then
      echo "${p%+read}: registering the $2 through 'hermes config get/set' failed or did not read back."
      print_manual "$p" "$2"
      return 1
    fi
  fi
  say "${p%+read}: $2 entry replaced in config.yaml"
}

replaced_guard() { # list, entry, name of the guard file -> the new list, then the number of each entry to replace
  python3 - "$@" <<'PY'
import json, sys
hooks, entry, name = json.loads(sys.argv[1]), json.loads(sys.argv[2]), sys.argv[3]
numbers = [i for i, e in enumerate(hooks)
           if isinstance(e, dict) and name in str(e.get("command", "")) and e != entry]
print(json.dumps([entry if i in numbers else e for i, e in enumerate(hooks)]), *numbers, sep="\n")
PY
}

# ---- the planning guard (contract 12.6): the PM profile only --------------------------------
# Two files in <pm>/hooks/ (the guard and its engine), replaced whole, mode 755, unchanged when
# identical; one hooks.pre_tool_call entry. Hermes cannot add one entry to a list. So the list is read with
# `hermes config get --json`, the entry is added, and the whole list is written with `hermes config set` and
# read back, when as_in_file allows it. A second older run finds the entry in config.yaml and calls nothing.

read_pre_tool_call() { read_list "$1" hooks.pre_tool_call; } # profile-dir

# A setting of a profile as a JSON list on stdout ("[]" when not set); fails otherwise.
read_list() { # profile-dir key
  local out rc=0
  # A warning on stderr is no part of the list. Only a call that failed is made again, to see why.
  out="$(at_home "$1" config get --json "$2" 2>/dev/null)" || rc=$?
  if [ "$rc" != 0 ]; then out="$(at_home "$1" config get --json "$2" 2>&1)" || true; fi
  python3 - "$rc" "$out" <<'PY'
import json, sys
rc, out = int(sys.argv[1]), sys.argv[2]
if rc != 0:
    if "not set" in out:
        print("[]")
        sys.exit(0)
    sys.exit(1)
try:
    value = json.loads(out)
except ValueError:
    sys.exit(1)
if value is None:
    value = []
if not isinstance(value, list):
    sys.exit(1)
print(json.dumps(value))
PY
}

# -> the list without the entries of the guard, plus the entry.
planning_merge() { # list, entry, name of the guard file
  python3 - "$@" <<'PY'
import json, sys
cur, entry, name = json.loads(sys.argv[1]), json.loads(sys.argv[2]), sys.argv[3]
keep = [e for e in cur if not (isinstance(e, dict) and name in str(e.get("command", "")))]
print(json.dumps(keep + [entry]))
PY
}

# -> the list without the entries of the guard, then the number of each such entry, the highest first: a removal
# moves the entries after it.
planning_numbers() { # list, name of the guard file
  python3 - "$@" <<'PY'
import json, sys
cur, name = json.loads(sys.argv[1]), sys.argv[2]
own = [i for i, e in enumerate(cur) if isinstance(e, dict) and name in str(e.get("command", ""))]
print(json.dumps([e for i, e in enumerate(cur) if i not in own]), *reversed(own), sep="\n")
PY
}

same_json() { python3 -c 'import json,sys; sys.exit(0 if json.loads(sys.argv[1]) == json.loads(sys.argv[2]) else 1)' "$1" "$2"; }

# For the older runs: has a line with the interviewer's guard the flag too?
interview_registered() { # config
  # No pipe (12.40): under pipefail, a reader that ends at its match can fail the writer.
  local lines
  lines="$(grep -F "$PLANNING_GUARD_NAME" "$1")" || return 1
  grep -qF -- "$INTERVIEW_FLAG" <<<"$lines"
}

print_planning_manual() { # key of the guard, command, label
  cat <<EOF
${1%+read}: ACTION NEEDED: add the $3 to hooks.pre_tool_call in $(profile_dir "$1")/config.yaml, keeping the other entries:
    hooks:
      pre_tool_call:
        - matcher: "$(guard_matcher "$1")"
          command: "$2"
          timeout: 10
          fail_closed: $(guard_closed "$1")
EOF
}

print_manual() { # key of the guard, label: the step by hand for its guard
  if guarded "$1"; then print_guard_manual "$1" "$(guard_call "$1")"
  else print_planning_manual "$1" "$(guard_call "$1")" "$2"
  fi
}

hook_file_state() { # src dst -> installed|replaced|unchanged
  if [ -f "$2" ] && cmp -s "$1" "$2" && [ "$(stat -c %a "$2")" = 755 ]; then echo unchanged
  elif [ -e "$2" ] || [ -L "$2" ]; then echo replaced
  else echo installed
  fi
}

place_planning_guard() { # profile (the PM, or the interviewer with mode interview)
  local p="$1" mode="${2:-planning}" pd f src dst st state="" words=() label="planning guard"
  if [ "$mode" = interview ]; then label="interview guard"; fi
  pd="$(profile_dir "$p")"
  for f in "$PLANNING_GUARD_NAME" "$GUARD_NAME"; do
    src="$SRC/hooks/$f"; dst="$pd/hooks/$f"
    st="$(hook_file_state "$src" "$dst")"
    words+=("$st")
    if [ "$st" = unchanged ]; then
      say "$p: $label file $f unchanged"
    else
      say "$p: $st $label file -> $dst"
      if [ "$DRY" = 0 ]; then place_file "$src" "$dst" 755 "$pd"; fi
    fi
  done
  if [ "${words[0]}" = unchanged ] && [ "${words[1]}" = unchanged ]; then state=unchanged
  elif [ "${words[0]}" = installed ] && [ "${words[1]}" = installed ]; then state=installed
  else state=replaced
  fi
  S_GUARD[$p]="$mode:$state"
}

place_read_guard() { # profile (the PM or the worker)
  local p="$1" pd dst st
  pd="$(profile_dir "$p")"; dst="$pd/hooks/$READ_GUARD_NAME"
  st="$(hook_file_state "$SRC/hooks/$READ_GUARD_NAME" "$dst")"
  if [ "$st" = unchanged ]; then
    say "$p: tracker-read guard file $READ_GUARD_NAME unchanged"
  else
    say "$p: $st tracker-read guard file -> $dst"
    if [ "$DRY" = 0 ]; then place_file "$SRC/hooks/$READ_GUARD_NAME" "$dst" 755 "$pd"; fi
  fi
  S_GUARD[$p+read]="read:$st"
}

guard_words() { # profile -> the words of its guards in the SUMMARY line
  local k words=""
  for k in $(guards_of "$1"); do words="${words:+$words+}${S_GUARD[$k]}"; done
  echo "${words:--}"
}

add_planning_entry() { # key of the guard, label
  local p="$1" label="$2" pd cmd cur merged back
  pd="$(profile_dir "$p")"
  cmd="$(guard_call "$p")"
  if [ "$DRY" = 1 ]; then
    say "${p%+read}: register $label: read hooks.pre_tool_call, add {matcher: $(guard_matcher "$p"), command: $cmd, timeout: 10, fail_closed: $(guard_closed "$p")}, keep the other entries, HERMES_HOME=$pd $HERMES_BIN config set hooks.pre_tool_call <list>"
    return 0
  fi
  # The list is looked at again: the operator can have changed it since plan_guard.
  if cur="$(read_pre_tool_call "$pd")" && as_in_file "$pd/config.yaml" "$cur" "$p" \
     && merged="$(planning_merge "$cur" "$(guard_entry "$p")" "$(guard_name "$p")")" \
     && change_at_home "$pd" config set hooks.pre_tool_call "$merged" >/dev/null \
     && back="$(read_pre_tool_call "$pd")" && same_json "$merged" "$back"; then
    say "${p%+read}: $label registered (hooks.pre_tool_call has $(python3 -c 'import json,sys; print(len(json.loads(sys.argv[1])))' "$merged") entries)"
  else
    echo "${p%+read}: registering the $label through 'hermes config get/set' failed or did not read back."
    print_planning_manual "$p" "$cmd" "$label"
    return 1
  fi
}

# Hermes takes each entry out of its file by its number, so no value that `hermes config get` gave is written.
REMOVED=""                        # unregistered, or not-registered when the list has no such entry
remove_planning_entry() { # profile-dir, name of the guard file; exit 1 when the entry can still be there
  local cur back i rows=()
  cur="$(read_pre_tool_call "$1")" || return 1
  mapfile -t rows < <(planning_numbers "$cur" "$2")
  [ "${#rows[@]}" -gt 0 ] || return 1
  REMOVED=not-registered
  [ "${#rows[@]}" -gt 1 ] || return 0
  for i in "${rows[@]:1}"; do
    at_home "$1" config unset "hooks.pre_tool_call.$i" >/dev/null || return 1
  done
  REMOVED=unregistered
  back="$(read_pre_tool_call "$1")" && same_json "${rows[0]}" "$back"
}

uninstall_planning_guard() { # profile (the PM, or the interviewer: mode interview); sets PLAN_GD for the summary
  # The entry goes first: when it cannot be removed, the files stay, because an entry with
  # fail_closed: true whose script is gone blocks every matched tool call of the PM.
  local p="$1" mode="${2:-planning}" pd f files=absent entry=""
  pd="$(profile_dir "$p")"
  if [ -f "$pd/config.yaml" ] && grep -qF "$PLANNING_GUARD_NAME" "$pd/config.yaml"; then
    if [ "$DRY" = 1 ]; then
      say "$p: remove the planning guard entry from hooks.pre_tool_call (the other entries stay)"
      entry=would-unregister
    elif remove_planning_entry "$pd" "$PLANNING_GUARD_NAME"; then
      entry="$REMOVED"
      if [ "$entry" = unregistered ]; then say "$p: planning guard entry removed from hooks.pre_tool_call"; fi
    else
      echo "$p: ACTION NEEDED: remove the planning-guard entry from hooks.pre_tool_call in $pd/config.yaml," \
           "then run --uninstall again. The guard files are kept until then: with fail_closed: true an" \
           "entry whose script is gone blocks every matched tool call of this profile."
      entry=config-entry-remains
    fi
  else
    entry=not-registered
  fi
  for f in "$PLANNING_GUARD_NAME" "$GUARD_NAME"; do
    if [ -e "$pd/hooks/$f" ] || [ -L "$pd/hooks/$f" ]; then
      if [ "$entry" = config-entry-remains ]; then
        files=kept
        continue
      fi
      say "$p: remove planning guard file $pd/hooks/$f"
      [ "$DRY" = 1 ] || rm -f "$pd/hooks/$f"
      files=removed
    fi
  done
  PLAN_GD="$mode:$files,$entry"
}

uninstall_read_guard() { # profile (the PM or the worker); sets READ_GD for the summary
  # The entry goes first here, too. python3 ends with exit 2 when its script is gone, and Hermes takes exit 2 for a
  # refusal, also without fail_closed.
  local p="$1" pd dst file=absent entry=not-registered
  pd="$(profile_dir "$p")"; dst="$pd/hooks/$READ_GUARD_NAME"
  if [ -f "$pd/config.yaml" ] && grep -qF "$READ_GUARD_NAME" "$pd/config.yaml"; then
    if [ "$DRY" = 1 ]; then
      say "$p: remove the tracker-read guard entry from hooks.pre_tool_call (the other entries stay)"
      entry=would-unregister
    elif remove_planning_entry "$pd" "$READ_GUARD_NAME"; then
      entry="$REMOVED"
      if [ "$entry" = unregistered ]; then say "$p: tracker-read guard entry removed from hooks.pre_tool_call"; fi
    else
      echo "$p: ACTION NEEDED: remove the tracker-read-guard entry from hooks.pre_tool_call in $pd/config.yaml," \
           "then run --uninstall again. The guard file is kept until then: an entry whose script is gone blocks" \
           "every terminal call of this profile."
      entry=config-entry-remains
    fi
  fi
  if [ -e "$dst" ] || [ -L "$dst" ]; then
    if [ "$entry" = config-entry-remains ]; then file=kept
    else
      say "$p: remove tracker-read guard file $dst"
      [ "$DRY" = 1 ] || rm -f "$dst"
      file=removed
    fi
  fi
  READ_GD="read:$file,$entry"
}

# Print "enabled NAME" / "disabled NAME" lines from `hermes tools list` of a profile; fail if the
# command fails.
tools_state() { # profile
  local out
  out="$(at_home "$(profile_dir "$1")" tools list --platform "$TOOLS_PLATFORM" 2>/dev/null)" || return 1
  printf '%s\n' "$out" | awk '($1=="✓" && $2=="enabled") || ($1=="✗" && $2=="disabled") {print $2, $3}'
}

# Names from $2.. whose state in the list $1 is not $3 (enabled|disabled); unknown counts as wrong.
tools_wrong() { # state-lines want name...
  local state="$1" want="$2" n out=()
  shift 2
  for n in "$@"; do
    grep -qx "$want $n" <<<"$state" || out+=("$n")   # no pipe (12.40)
  done
  echo "${out[*]:-}"
}

install_tools() { # profile
  local p="$1" pd state="" off on
  pd="$(profile_dir "$p")"
  read -r -a off <<<"${TOOLS_OFF[$p]}"; read -r -a on <<<"${TOOLS_ON[$p]}"
  if [ "$DRY" = 1 ]; then
    say "$p: set toolsets (platform $TOOLS_PLATFORM): disable ${off[*]:-none}; enable ${on[*]:-none}"
    S_TOOLS[$p]=would-set
    return
  fi
  state="$(tools_state "$p")" || state=""
  local d e
  d="$(tools_wrong "$state" disabled ${off[@]+"${off[@]}"})"; e="$(tools_wrong "$state" enabled ${on[@]+"${on[@]}"})"
  if [ -z "$d" ] && [ -z "$e" ]; then
    say "$p: toolsets unchanged"
    S_TOOLS[$p]=unchanged
    return
  fi
  local ok=1
  if [ -n "$d" ]; then
    # shellcheck disable=SC2086
    change_at_home "$pd" tools disable --platform "$TOOLS_PLATFORM" $d >/dev/null || ok=0
  fi
  if [ -n "$e" ]; then
    # shellcheck disable=SC2086
    change_at_home "$pd" tools enable --platform "$TOOLS_PLATFORM" $e >/dev/null || ok=0
  fi
  # `hermes tools` exits 0 on an unknown toolset name, so read the state back.
  state="$(tools_state "$p")" || state=""
  if [ "$ok" = 1 ] && [ -z "$(tools_wrong "$state" disabled ${off[@]+"${off[@]}"})" ] \
     && [ -z "$(tools_wrong "$state" enabled ${on[@]+"${on[@]}"})" ]; then
    say "$p: toolsets set (platform $TOOLS_PLATFORM): disabled ${d:-none}; enabled ${e:-none}"
    S_TOOLS[$p]=set
  else
    echo "$p: toolsets NOT set as intended; check: HERMES_HOME=$pd $HERMES_BIN tools list"
    S_TOOLS[$p]=FAILED
    CALL_FAILED=1
  fi
}

# Default model for a profile this run created (a new profile inherits the active profile's model,
# the top tier). Never called for a profile that already existed.
install_model_own() { # profile: provider and model of their own, two calls (contract 12.10, 12.14)
  local p="$1" pd prov mod both
  case "$p" in
    "$CHALLENGER_ROLE") prov="$CHALLENGER_PROVIDER"; mod="$CHALLENGER_MODEL" ;;
    *) prov="$ARCHITECT2_PROVIDER"; mod="$ARCHITECT2_MODEL" ;;
  esac
  both="$prov/$mod"
  pd="$(profile_dir "$p")"
  if [ "$DRY" = 1 ]; then
    say "$p: set model: HERMES_HOME=$pd $HERMES_BIN config set model.default $mod; HERMES_HOME=$pd $HERMES_BIN config set model.provider $prov"
    S_MODEL[$p]="would-set:$both"
  elif at_home "$pd" config set model.default "$mod" >/dev/null \
       && at_home "$pd" config set model.provider "$prov" >/dev/null; then
    say "$p: model set to $both"
    S_MODEL[$p]="$both"
  else
    echo "$p: ACTION NEEDED: setting the model failed. Run: $HERMES_BIN -p $p config set model.default $mod && $HERMES_BIN -p $p config set model.provider $prov"
    S_MODEL[$p]="FAILED:$both"
    CALL_FAILED=1
  fi
}

install_model() { # profile
  local p="$1" pd
  pd="$(profile_dir "$p")"
  if [ "$p" = "$ARCHITECT2_ROLE" ] || [ "$p" = "$CHALLENGER_ROLE" ]; then install_model_own "$p"; return; fi
  card_role "$p" || { S_MODEL[$p]=-; return; }
  if [ -z "$MODEL_STANDARD" ]; then
    echo "$p: ACTION NEEDED: new profile inherits the active profile's model. Set a card-role model: $HERMES_BIN -p $p config set model <model>   (or set ISSUE_FLOW_MODEL_STANDARD and re-create)"
    S_MODEL[$p]=action-needed
  elif [ "$DRY" = 1 ]; then
    say "$p: set model: HERMES_HOME=$pd $HERMES_BIN config set model $MODEL_STANDARD"
    S_MODEL[$p]=would-set
  elif at_home "$pd" config set model "$MODEL_STANDARD" >/dev/null; then
    say "$p: model set to $MODEL_STANDARD"
    S_MODEL[$p]=set
  else
    echo "$p: ACTION NEEDED: 'hermes config set model' failed. Run: $HERMES_BIN -p $p config set model $MODEL_STANDARD"
    S_MODEL[$p]=FAILED
    CALL_FAILED=1
  fi
}

ensure_profile() { # profile
  local p="$1" pd
  pd="$(profile_dir "$p")"
  [ -d "$pd" ] && return 0
  CREATED_NOW[$p]=1
  say "$p: create profile: $HERMES_BIN profile create $p --no-alias --description \"$(description_for "$p")\""
  if [ "$DRY" = 0 ]; then
    change_at_home "$HERMES_ROOT" profile create "$p" --no-alias \
      --description "$(description_for "$p")" >/dev/null \
      || die "'$HERMES_BIN profile create $p' failed"
    [ -d "$pd" ] || die "profile $p was not created at $pd"
  fi
}

uninstall_profile() { # profile
  local p="$1" pd skill target names=() kept=() removed=0 present=0
  pd="$(profile_dir "$p")"
  names=($(known_skills "$p"))
  kept=(${FOREIGN[$p]:-})
  if [ ! -d "$pd" ]; then
    say "$p: profile not present, nothing to remove"
    echo "SUMMARY $p: profile=absent skill=- guard=- tools=left-alone"
    return
  fi
  # read_applied gives nothing but names of one folder below skills/ (contract 12.73).
  for skill in ${OLD_SKILLS[$p]:-}; do
    case " ${names[*]:-} " in *" $skill "*) continue ;; esac
    if [ -e "$pd/skills/$skill" ] || [ -L "$pd/skills/$skill" ]; then names+=("$skill"); fi
  done
  for skill in ${kept[@]+"${kept[@]}"}; do say "$p: skill $skill is not from issue-flow and stays"; done
  for skill in ${names[@]+"${names[@]}"}; do
    target="$pd/skills/$skill"
    if [ -e "$target" ] || [ -L "$target" ]; then
      say "$p: remove skill $target"
      remove_skill "$p" "$skill"
      removed=$((removed+1))
    fi
  done
  local sk=absent gd=- skl
  [ "$removed" -gt 0 ] && sk=removed
  skl="$(IFS=,; echo "${names[*]:-}")"
  if [ "${#names[@]}" = 0 ]; then sk=-; skl=-; fi
  if [ "${#kept[@]}" -gt 0 ]; then
    case "$sk" in removed) sk=removed+kept ;; *) sk=kept ;; esac
  fi
  if [ "$p" = "$PM_ROLE" ]; then
    uninstall_channels
    uninstall_planning_guard "$p"
    gd="$PLAN_GD"
  fi
  if [ "$p" = "$INTERVIEW_ROLE" ]; then
    uninstall_planning_guard "$p" interview
    gd="$PLAN_GD"
  fi
  if reads_tracker "$p"; then
    uninstall_read_guard "$p"
    if [ "$gd" = - ]; then gd="$READ_GD"; else gd="$gd+$READ_GD"; fi
  fi
  if guarded "$p"; then
    gd=absent
    if [ -e "$pd/hooks/$GUARD_NAME" ]; then
      say "$p: remove guard $pd/hooks/$GUARD_NAME"
      [ "$DRY" = 1 ] || rm -f "$pd/hooks/$GUARD_NAME"
      gd=removed
    fi
    if [ -f "$pd/config.yaml" ] && grep -q "$GUARD_NAME" "$pd/config.yaml"; then
      echo "$p: ACTION NEEDED: remove the readonly-guard entry from hooks.pre_tool_call in $pd/config.yaml." \
           "With fail_closed: true and the script gone, every terminal call of this profile is blocked."
      gd="$gd,config-entry-remains"
    fi
  fi
  echo "SUMMARY $p: profile=present skill=$sk skills=$skl removed=$removed/${#names[@]} guard=$gd soul=left-alone tools=left-alone"
}

declare -A CREATED_NOW

# ---- the plugin for the Discord channels (contract 12.85) ------------------------------------
# It is in the PM profile, because its hooks see no message of the PM from the default home (contract 12.76).
CHANNELS_NAME=issue-flow-channels
CHANNELS_DST="$(profile_dir "$PM_ROLE")/plugins/$CHANNELS_NAME"

# enabled, disabled or not-enabled. Nothing when the profile is not there or hermes does not give a list.
# As _plugin_status of Hermes (hermes_cli/plugins_cmd.py): a name in plugins.disabled is disabled, also when it is in
# plugins.enabled. The lists have the answer without the folder too, and `hermes plugins list` has none then.
channels_state() {
  local pd enabled disabled
  pd="$(profile_dir "$PM_ROLE")"
  [ -d "$pd" ] || return 0     # hermes would make the folder
  enabled="$(read_list "$pd" plugins.enabled)" || return 0
  disabled="$(read_list "$pd" plugins.disabled)" || return 0
  python3 - "$CHANNELS_NAME" "$enabled" "$disabled" <<'PY'
import json, sys
name, enabled, disabled = sys.argv[1], json.loads(sys.argv[2]), json.loads(sys.argv[3])
print("disabled" if name in disabled else "enabled" if name in enabled else "not-enabled")
PY
}

place_channels() { # after build_plugin
  local new word=installed
  new="$(tree_sum "$BUILD/plugin.$CHANNELS_NAME")" || die "cannot read $BUILD/plugin.$CHANNELS_NAME"
  if [ "$(tree_sum "$CHANNELS_DST")" = "$new" ]; then
    say "$PM_ROLE: plugin $CHANNELS_NAME unchanged"
    return
  fi
  if [ -e "$CHANNELS_DST" ] || [ -L "$CHANNELS_DST" ]; then word=replaced; fi
  say "$PM_ROLE: $word plugin $CHANNELS_NAME -> $CHANNELS_DST"
  if [ "$DRY" = 0 ]; then place_folder "$BUILD/plugin.$CHANNELS_NAME" "$CHANNELS_DST" "$(profile_dir "$PM_ROLE")"; fi
}

channels_need_restart() { # before place_channels: does a gateway run other Python files of the plugin?
  if same_python "$BUILD/plugin.$CHANNELS_NAME" "$CHANNELS_DST"; then return 1; fi
  case "$(channels_state)" in
    enabled) return 0 ;;
    disabled|not-enabled) return 1 ;;
  esac
  [ -d "$CHANNELS_DST" ]    # not known: a restart too many does no harm, and a missing one leaves the old code at work
}

say_not_enabled() { # OPEN or ACTION NEEDED; after place_channels
  [ "$(channels_state)" = not-enabled ] || return 0
  echo "$1: the plugin $CHANNELS_NAME of $PM_ROLE is not enabled, so a mention starts no thread and no chat is filed; run: hermes -p $PM_ROLE plugins enable $CHANNELS_NAME"
}

uninstall_channels() {
  if [ ! -e "$CHANNELS_DST" ] && [ ! -L "$CHANNELS_DST" ]; then return 0; fi
  say "$PM_ROLE: remove plugin $CHANNELS_NAME"
  [ "$DRY" = 1 ] || rm -rf "$CHANNELS_DST"
  if [ "$(channels_state)" = enabled ]; then say_stays_in_list "$CHANNELS_NAME" "$PM_ROLE"; fi
}

# Hermes disables only a plugin whose folder is there, so a command would fail here (contract 12.90).
say_stays_in_list() { # plugin name, profile
  echo "$1 stays in the list plugins.enabled of $2. It does nothing without its folder. A later install finds the plugin enabled."
}

# False also when nobody can say it. Without config.yaml there is no list, and a call of hermes can make files.
lists_plugin() { # profile-dir, plugin name
  local enabled
  [ -f "$1/config.yaml" ] || return 1
  enabled="$(read_list "$1" plugins.enabled)" || return 1
  python3 -c 'import json,sys; sys.exit(0 if sys.argv[1] in json.loads(sys.argv[2]) else 1)' "$2" "$enabled"
}

# ---- dashboard plugin (--dashboard-plugin) --------------------------------------------------
PLUGIN_NAME=issue-flow-projects
PLUGIN_SRC="$REPO/plugins/$PLUGIN_NAME"
PLUGIN_DST="$HERMES_ROOT/plugins/$PLUGIN_NAME"
SCRIPT_DST="$STATE_DIR/projects.py"
OVERSIGHT_NAME=issue-flow-oversight
OVERSIGHT_SRC="$REPO/plugins/$OVERSIGHT_NAME"
OVERSIGHT_DST="$HERMES_ROOT/plugins/$OVERSIGHT_NAME"
ROOM_DST="$STATE_DIR/room_client.py"
DESKTOP_COPY="$HERMES_ROOT/desktop-plugins/$PLUGIN_NAME"   # Hermes' own copy of desktop/plugin.js
PACKAGE_MARKER=.hermes-package.json

# What stands at the place where Hermes puts the desktop half. Read only: the copy is made by Hermes
# (hermes_cli/desktop_plugin_halves.py:216-277 for a gateway that serves the Webapp,
# apps/desktop/electron/desktop-plugins-root.ts reconcilePass for the app), never by this script.
#   not-copied-yet  nothing there; Hermes copies it on its next scan
#   copied          a copy with Hermes' marker; Hermes refreshes it when plugin.js changes, drops it
#                   when the package is gone
#   hand-installed  a plugin.js without the marker: Hermes never overwrites it (and the id would load twice)
#   damaged         a folder with neither marker nor plugin.js: Hermes replaces it on the next scan
desktop_copy_state() {
  if [ ! -e "$DESKTOP_COPY" ] && [ ! -L "$DESKTOP_COPY" ]; then echo not-copied-yet
  elif [ -f "$DESKTOP_COPY/$PACKAGE_MARKER" ]; then echo copied
  elif [ -e "$DESKTOP_COPY/plugin.js" ]; then echo hand-installed
  else echo damaged
  fi
}

check_dashboard_sources() {
  local f
  for f in plugin.yaml __init__.py dashboard/manifest.json dashboard/dist/index.js dashboard/plugin_api.py desktop/plugin.js; do
    [ -f "$PLUGIN_SRC/$f" ] || die "missing $PLUGIN_SRC/$f"
  done
  for f in plugin.yaml __init__.py; do
    [ -f "$OVERSIGHT_SRC/$f" ] || die "missing $OVERSIGHT_SRC/$f"
  done
  for f in projects.py room_client.py; do
    [ -f "$REPO/scripts/$f" ] || die "missing $REPO/scripts/$f"
  done
}

place_dashboard() { # after build_plugin for both plugins; sets D_LINE and D_DESKTOP for report_dashboard
  local pstate sstate rstate script="$SRC/scripts/projects.py" room="$SRC/scripts/room_client.py"
  if same_tree "$BUILD/plugin.$PLUGIN_NAME" "$PLUGIN_DST"; then
    pstate=unchanged
    say "dashboard plugin $PLUGIN_NAME unchanged: $PLUGIN_DST"
  else
    pstate=installed
    [ -e "$PLUGIN_DST" ] && pstate=replaced
    say "$pstate dashboard plugin $PLUGIN_NAME -> $PLUGIN_DST"
    if [ "$DRY" = 0 ]; then place_folder "$BUILD/plugin.$PLUGIN_NAME" "$PLUGIN_DST" "$HERMES_ROOT"; fi
  fi
  if [ -f "$SCRIPT_DST" ] && cmp -s "$script" "$SCRIPT_DST" && [ -x "$SCRIPT_DST" ]; then
    sstate=unchanged
    say "projects.py unchanged: $SCRIPT_DST"
  else
    sstate=installed
    [ -e "$SCRIPT_DST" ] && sstate=replaced
    say "$sstate projects.py -> $SCRIPT_DST"
    if [ "$DRY" = 0 ]; then place_file "$script" "$SCRIPT_DST" 755 "$HERMES_ROOT"; fi
  fi
  if [ -f "$ROOM_DST" ] && cmp -s "$room" "$ROOM_DST" && [ -x "$ROOM_DST" ]; then
    rstate=unchanged
    say "room_client.py unchanged: $ROOM_DST"
  else
    rstate=installed
    [ -e "$ROOM_DST" ] && rstate=replaced
    say "$rstate room_client.py -> $ROOM_DST"
    if [ "$DRY" = 0 ]; then place_file "$room" "$ROOM_DST" 755 "$HERMES_ROOT"; fi
  fi
  local dstate
  dstate="$(desktop_copy_state)"
  say "desktop half: desktop/plugin.js is in $PLUGIN_DST/desktop/ ($dstate at $DESKTOP_COPY); Hermes copies it, this script does not"
  local ostate
  if same_tree "$BUILD/plugin.$OVERSIGHT_NAME" "$OVERSIGHT_DST"; then
    ostate=unchanged
    say "plugin $OVERSIGHT_NAME unchanged: $OVERSIGHT_DST"
  else
    ostate=installed
    [ -e "$OVERSIGHT_DST" ] && ostate=replaced
    say "$ostate plugin $OVERSIGHT_NAME -> $OVERSIGHT_DST"
    if [ "$DRY" = 0 ]; then place_folder "$BUILD/plugin.$OVERSIGHT_NAME" "$OVERSIGHT_DST" "$HERMES_ROOT"; fi
  fi
  D_LINE="SUMMARY dashboard-plugin: plugin=$pstate script=$sstate registry=left-alone desktop=$dstate room_client=$rstate oversight=$ostate"
  D_DESKTOP="$dstate"
}

report_dashboard() { # after place_dashboard
  echo "$D_LINE"
  [ "$UPDATE" = 0 ] || return 0   # nobody reads the steps by hand after a run without a person
  echo "ACTION NEEDED: enable the dashboard plugin (Hermes serves a user plugin only while enabled; config.yaml is not edited here): HERMES_HOME=$HERMES_ROOT $HERMES_BIN -p default plugins enable $PLUGIN_NAME"
  echo "ACTION NEEDED: in the Hermes desktop app or the Webapp open Capabilities > Plugins, press Rescan, then switch on both columns of the $PLUGIN_NAME row (Desktop: a package's desktop half starts off; Agent: serves its backend), restart the gateway, and open Projects in the sidebar."
  if [ "$D_DESKTOP" = hand-installed ]; then
    echo "ACTION NEEDED: $DESKTOP_COPY holds a plugin.js that Hermes did not put there (no $PACKAGE_MARKER). Hermes never overwrites it, so the Projects page of this package will not load. Remove that folder, then press Rescan."
  fi
  echo "NOTE: for the web dashboard instead: restart the dashboard (stop it, run: HERMES_HOME=$HERMES_ROOT $HERMES_BIN -p default dashboard) and reload the page; the tab is called Projects."
  echo "NOTE: $OVERSIGHT_NAME is installed and not enabled. README.md, \"The oversight agent\", has the steps to enable it for one profile."
}

# The profiles with a link to the folder of the oversight plugin, one name on each line, sorted. -ef follows the
# link, so this look comes before the removal of the folder.
oversight_links() {
  local link
  for link in "$HERMES_ROOT"/profiles/*/plugins/"$OVERSIGHT_NAME"; do
    if [ -L "$link" ] && [ "$link" -ef "$OVERSIGHT_DST" ]; then
      link="${link%/plugins/*}"
      echo "${link##*/}"
    fi
  done | LC_ALL=C sort
}

# The installer removes no link of the operator. So it names the command (contract 12.94).
say_link_stays() { # profile
  local path
  path="$(python3 -c 'import shlex,sys; print(shlex.quote(sys.argv[1]))' "$(profile_dir "$1")/plugins/$OVERSIGHT_NAME")"
  if lists_plugin "$(profile_dir "$1")" "$OVERSIGHT_NAME"; then
    echo "NOTE: $OVERSIGHT_NAME stays in the list plugins.enabled of $1. It does nothing without its folder. To remove its link: rm $path"
  else
    echo "NOTE: the link of $OVERSIGHT_NAME in $1 points to nothing now. To remove it: rm $path"
  fi
}

uninstall_dashboard() {
  local pstate=absent sstate=absent rstate=absent name links=()
  if [ -e "$PLUGIN_DST" ]; then
    say "remove dashboard plugin $PLUGIN_DST"
    [ "$DRY" = 1 ] || rm -rf "$PLUGIN_DST"
    pstate=removed
  fi
  if [ -e "$SCRIPT_DST" ]; then
    say "remove $SCRIPT_DST"
    [ "$DRY" = 1 ] || rm -f "$SCRIPT_DST"
    sstate=removed
  fi
  if [ -e "$ROOM_DST" ]; then
    say "remove $ROOM_DST"
    [ "$DRY" = 1 ] || rm -f "$ROOM_DST"
    rstate=removed
  fi
  local ostate=absent
  if [ -e "$OVERSIGHT_DST" ]; then
    mapfile -t links < <(oversight_links)
    say "remove plugin $OVERSIGHT_DST"
    [ "$DRY" = 1 ] || rm -rf "$OVERSIGHT_DST"
    ostate=removed
  fi
  local dstate
  dstate="$(desktop_copy_state)"
  echo "SUMMARY dashboard-plugin: plugin=$pstate script=$sstate registry=left-alone desktop=$dstate room_client=$rstate oversight=$ostate"
  for name in "$PLUGIN_NAME" "$OVERSIGHT_NAME"; do
    if lists_plugin "$HERMES_ROOT" "$name"; then say_stays_in_list "$name" default; fi
  done
  case "$dstate" in
    copied) echo "NOTE: the desktop copy $DESKTOP_COPY is Hermes' own and is left for Hermes: it drops it at its next scan, now that the package is gone (Capabilities > Plugins > Rescan does it at once)." ;;
    hand-installed) echo "NOTE: $DESKTOP_COPY has no $PACKAGE_MARKER: it is not this package's copy and is left alone." ;;
  esac
  for name in "${links[@]}"; do say_link_stays "$name"; done
}

# ---- one role, in three steps --------------------------------------------------------------
start_role() { # profile
  CREATED_NOW[$1]=0
  S_SKILL[$1]="" S_SOUL[$1]="" S_GUARD[$1]="-" S_TOOLS[$1]="-" S_MODEL[$1]="-"
  ensure_profile "$1"
}

place_role() { # profile: its files
  install_skill "$1"
  remove_gone_skills "$1"
  if [ "$1" = "$PM_ROLE" ]; then place_channels; fi
  install_soul "$1" "${CREATED_NOW[$1]}"
  if guarded "$1"; then place_guard "$1"; fi
  if [ "$1" = "$PM_ROLE" ]; then place_planning_guard "$1"; fi
  if [ "$1" = "$INTERVIEW_ROLE" ]; then place_planning_guard "$1" interview; fi
  if reads_tracker "$1"; then place_read_guard "$1"; fi
}

configure_role() { # profile: the calls of hermes
  local k
  for k in $(guards_of "$1"); do
    # run_all planned the guards of the profiles that were there before its first write.
    if [ "$ALL" = 0 ] || [ "${CREATED_NOW[$1]}" = 1 ]; then plan_guard "$k"; fi
    register_guard "$k"
  done
  install_tools "$1"
  if [ "${CREATED_NOW[$1]}" = 1 ]; then install_model "$1"; fi
}

# An older run adds what it wrote or found equal to an applied.json that is there. Without that, the next update
# would keep it as if the operator had made it (contract 12.75).
record_role() { # profile
  local k
  [ "$DRY" = 0 ] || return 0
  ROWS=()
  add_row souls "$1" "${SOULS[$1]:-}"
  for k in $(guards_of "$1"); do add_row guards "$k" "${GUARDS[$k]:-}"; done
  add_rows skills "$1" $(skills_for "$1")
  add_new_sums skillSums "$1" $(skills_for "$1")
  if [ "${#ROWS[@]}" -gt 0 ]; then edit_applied "${ROWS[@]}"; fi
}

# ---- --all and --update (contract 12.65) ---------------------------------------------------
repo_git() { env -u GIT_DIR -u GIT_WORK_TREE -u GIT_INDEX_FILE GIT_OPTIONAL_LOCKS=0 git -C "$REPO" "$@" 2>/dev/null; }

source_commit() { # the full id of the commit of a checkout without changes, else nothing
  local top changes
  top="$(repo_git rev-parse --show-toplevel)" || return 0
  # A copy without .git can stand inside another repository. The commit of that one says nothing.
  [ "$top" = "$(cd "$REPO" 2>/dev/null && pwd -P)" ] || return 0
  changes="$(repo_git status --porcelain --untracked-files=normal)" || return 0
  [ -z "$changes" ] || return 0
  repo_git rev-parse --verify HEAD || true
}

# The version that the top plugin.yaml of the source names, else nothing (contract 12.155). The rule is the one of
# plugin_version in scripts/projects.py, and a test compares both.
source_version() {
  python3 - "$REPO/plugin.yaml" 2>/dev/null <<'PY' || true
import re, sys
with open(sys.argv[1], encoding="utf-8", errors="replace") as fh:
    found = re.search(r'^version: "([0-9]+\.[0-9]+\.[0-9]+)"$', fh.read(), re.MULTILINE)
print(found[1] if found else "")
PY
}

# The lock is on an empty folder of its own: projects.py locks <target>/issue-flow/ itself for each
# write of the registry. The run that holds the lock removes the folder at its end.
take_lock() {
  local rc=0
  [ "$DRY" = 0 ] || return 0
  if [ "$UNINSTALL" = 1 ] && [ ! -d "$HERMES_ROOT" ]; then return 0; fi   # there is nothing to remove
  mkdir -p "$HERMES_ROOT"
  if mkdir "$STATE_DIR" 2>/dev/null; then MADE_STATE_DIR=1; fi
  mkdir -p "$RUN_LOCK"
  if { exec 9<"$RUN_LOCK"; } 2>/dev/null; then lock_folder 9 "$RUN_LOCK" || rc=$?; else rc=1; fi
  if [ "$rc" = 2 ]; then
    LOCKED=1   # nobody can hold it, so this run removes the folder
    stop "$RUN_LOCK cannot be locked on this file system"
  elif [ "$rc" != 0 ]; then
    MADE_STATE_DIR=0
    stop "another run of install.sh is at work"
  fi
  LOCKED=1
}

# Read what the last run with --all or --update left in applied.json. A file that cannot be read gives
# nothing, and then each edited or older SOUL.md stays. A file without guards and skills (contract 12.65) is
# read as one with empty ones. A name that is no profile or no skill is left out, because a skill of the
# record can be removed.
read_applied() {
  local kind p value dst cur key
  [ -f "$APPLIED" ] || return 0
  while read -r kind p value; do
    case "$kind" in
      souls) OLD_SOULS[$p]="$value" ;;
      guards) OLD_GUARDS[$p]="$value" ;;
      skills) OLD_SKILLS[$p]="${OLD_SKILLS[$p]:-} $value" ;;
      unfinished.souls) UNFINISHED_SOULS[$p]="$value" ;;
      unfinished.guards) UNFINISHED_GUARDS[$p]="$value" ;;
      skillSums) OLD_SUMS[$p]="$value" ;;              # here p is <profile>/<skill>
      unfinished.skillSums) UNFINISHED_SUMS[$p]="$value" ;;
      restart) UNFINISHED_RESTART=1 ;;
      uninstalled) UNINSTALLED=1 ;;
      has-skills) HAS_SKILLS=1 ;;
    esac
  done < <(python3 - "$APPLIED" <<'PY'
import json, re, sys
try:
    with open(sys.argv[1], encoding="utf-8") as fh:
        data = json.load(fh)
except (OSError, ValueError):
    sys.exit(0)
data = data if isinstance(data, dict) else {}
unfinished = data.get("unfinished")
unfinished = unfinished if isinstance(unfinished, dict) else {}
if unfinished.get("restart") is True:
    print("restart")
if data.get("uninstalled") is True:
    print("uninstalled")
if "skills" in data:
    print("has-skills")
def profiles(record, key):
    found = record.get(key)
    return [(name, value) for name, value in found.items() if re.fullmatch(r"if-[a-z0-9-]+" + (r"(\+read)?" if key == "guards" else ""), name)] \
        if isinstance(found, dict) else []
for prefix, record in (("", data), ("unfinished.", unfinished)):
    for key in ("souls", "guards"):
        for name, value in profiles(record, key):
            if re.fullmatch(r"[0-9a-f]{64}", str(value)):
                print(prefix + key, name, value)
    for name, value in profiles(record, "skillSums"):
        for skill, found in value.items() if isinstance(value, dict) else ():
            if re.fullmatch(r"[a-z0-9][a-z0-9_-]*", skill) and re.fullmatch(r"[0-9a-f]{64}", str(found)):
                print(prefix + "skillSums", name + "/" + skill, found)
skills = {}
for record in (data, unfinished):
    for name, value in profiles(record, "skills"):
        for skill in value if isinstance(value, list) else ():
            if isinstance(skill, str) and re.fullmatch(r"[a-z0-9][a-z0-9_-]*", skill):
                skills.setdefault(name, {})[skill] = True
for name, found in skills.items():
    for skill in found:
        print("skills", name, skill)
PY
)
  # A SOUL.md that an unfinished run wrote takes the place of the older one in the record. Otherwise
  # a second run that fails would forget it, and the third one would take it for an edited file.
  for p in "${!UNFINISHED_SOULS[@]}"; do
    dst="$(profile_dir "$p")/SOUL.md"
    if [ -f "$dst" ] && [ "$(checksum "$dst")" = "${UNFINISHED_SOULS[$p]}" ]; then OLD_SOULS[$p]="${UNFINISHED_SOULS[$p]}"; fi
  done
  # The same for a skill. The older checksum changes places with it, because the folder from before can still be in the
  # build folder of that run, and sweep must know it.
  for key in "${!UNFINISHED_SUMS[@]}"; do
    dst="$(profile_dir "${key%%/*}")/skills/${key#*/}"
    value="${UNFINISHED_SUMS[$key]}"
    if [ "$(tree_sum "$dst")" = "$value" ]; then
      UNFINISHED_SUMS[$key]="${OLD_SUMS[$key]:-}"
      OLD_SUMS[$key]="$value"
    fi
  done
  # plan_guard does the same for the guard entry of a role. A profile that is no role any more has no plan.
  for p in "${!UNFINISHED_GUARDS[@]}"; do
    if is_role "${p%+read}" || [ ! -d "$(profile_dir "$p")" ]; then continue; fi
    cur="$(read_pre_tool_call "$(profile_dir "$p")")" || continue
    read -r _ _ _ value < <(compare_guard "$cur" '{}' -guard.py "${OLD_GUARDS[$p]:-}" "${UNFINISHED_GUARDS[$p]}")
    OLD_GUARDS[$p]="$value"
  done
  while read -r p; do
    if [ -n "$p" ] && ! is_role "$p" && [ -d "$(profile_dir "$p")" ]; then LEFT+=("$p"); fi
  done < <(printf '%s\n' "${!OLD_SOULS[@]}" "${!OLD_GUARDS[@]}" "${!OLD_SKILLS[@]}" | sed 's/+read$//' | sort -u)
}

# ROWS holds what goes into applied.json, three words for each: the key, the profile, the checksum or the skill.
# For skillSums the second word is <profile>/<skill>.
ROWS=()
add_row() { if [ -n "$3" ]; then ROWS+=("$1" "$2" "$3"); fi; } # key profile value
add_rows() { local v; for v in "${@:3}"; do add_row "$1" "$2" "$v"; done; } # key profile value...
add_new_sums() { local s; for s in "${@:3}"; do add_row "$1" "$2/$s" "${NEW_SUMS[$s]:-}"; done; } # key profile skill...
add_old_sums() { local s; for s in "${@:2}"; do add_row skillSums "$1/$s" "${OLD_SUMS[$1/$s]:-}"; done; } # profile skill...
rows_of_left() { # the profiles that are no role any more keep what is recorded for them
  local p
  for p in ${LEFT[@]+"${LEFT[@]}"}; do
    add_row souls "$p" "${OLD_SOULS[$p]:-}"
    add_row guards "$p" "${OLD_GUARDS[$p]:-}"
    add_row guards "$p+read" "${OLD_GUARDS[$p+read]:-}"
    add_rows skills "$p" ${OLD_SKILLS[$p]:-}
    add_old_sums "$p" ${OLD_SKILLS[$p]:-}
  done
}

# Before the first change of the target: from here on the commit in use is not known.
write_unfinished() { # true or false: does the gateway need a restart?
  local p k old new s
  ROWS=()
  for p in "${ROLES[@]}"; do
    old="${OLD_SOULS[$p]:-}"
    new="$(checksum "$SRC/profiles/$p/SOUL.md")"
    case "$(soul_state "$p" 0)" in
      unchanged) old="$new" ;;   # it is ours, also when no run recorded it
      installed|overwritten) add_row unfinished.souls "$p" "$new" ;;
    esac
    add_row souls "$p" "$old"
    for k in $(guards_of "$p"); do
      old="${OLD_GUARDS[$k]:-}"
      new="${NEW_GUARDS[$k]:-}"
      case "${GUARD_STATE[$k]:-}" in
        equal) old="$new" ;;
        absent|replace) add_row unfinished.guards "$k" "$new" ;;
        unreadable) add_row unfinished.guards "$k" "${UNFINISHED_GUARDS[$k]:-}" ;;   # the entry in place can be that one
      esac
      add_row guards "$k" "$old"
    done
    add_rows skills "$p" ${OLD_SKILLS[$p]:-}
    # A run can end before it places a skill. So a folder of the operator is not in the list.
    add_rows unfinished.skills "$p" ${OLD_SKILLS[$p]:-} $(known_skills "$p")
    add_old_sums "$p" ${OLD_SKILLS[$p]:-}
    for s in $(skills_for "$p"); do
      if [ "$UPDATE" = 1 ] && foreign "$p" "$s"; then continue; fi
      if [ "$(tree_sum "$(profile_dir "$p")/skills/$s")" = "${NEW_SUMS[$s]}" ]; then
        add_new_sums skillSums "$p" "$s"   # it takes the place of an older checksum
      else
        add_new_sums unfinished.skillSums "$p" "$s"
      fi
    done
  done
  rows_of_left
  put_applied "" "$1"
}

write_applied() { # the record of a run that ended well
  local p k names
  ROWS=()
  for p in "${ROLES[@]}"; do
    add_row souls "$p" "${SOULS[$p]}"
    for k in $(guards_of "$p"); do add_row guards "$k" "${GUARDS[$k]:-}"; done
    if [ "$UPDATE" = 1 ]; then names="$(known_skills "$p")"; else names="$(skills_for "$p")"; fi
    add_rows skills "$p" $names
    add_new_sums skillSums "$p" $names
  done
  rows_of_left
  put_applied "$COMMIT" ""
}

put_applied() { # commit or nothing; true or false for a run at work, uninstalled, or nothing for a finished run
  python3 - "$1" "$2" "$HAS_SKILLS" ${ROWS[@]+"${ROWS[@]}"} >"$BUILD/applied.json" <<'PY'
import datetime, json, sys
commit, state, has_skills, rows = sys.argv[1], sys.argv[2], sys.argv[3], sys.argv[4:]
now = datetime.datetime.now(datetime.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
data = {"version": 1, "commit": commit or None, "appliedAt": now, "souls": {}}
if state == "uninstalled":
    # Without the key, the next uninstall removes the skills by their names, as this one does.
    if has_skills == "1":
        data.update(skills={}, skillSums={})
    data["uninstalled"] = True
else:
    data.update(guards={}, skills={}, skillSums={})
if state in ("true", "false"):
    data["unfinished"] = {"restart": state == "true", "souls": {}, "guards": {}, "skills": {}, "skillSums": {}}
for key, name, value in zip(rows[::3], rows[1::3], rows[2::3]):
    prefix, _, kind = key.rpartition(".")
    found = (data[prefix] if prefix else data)[kind]
    if kind == "skillSums":
        profile, _, skill = name.partition("/")
        found.setdefault(profile, {})[skill] = value
    elif kind != "skills":
        found[name] = value
    elif value not in found.setdefault(name, []):
        found[name].append(value)
print(json.dumps(data))
PY
  place_file "$BUILD/applied.json" "$APPLIED" keep "$HERMES_ROOT"
}

# Does the built plugin declare something that the installed one does not? A plugin.yaml that cannot
# be read counts as new. Only the values of the top-level keys version and description may differ, and the
# order of the names in provides_tools.
declares_new() { # plugin name, its place
  local built="$BUILD/plugin.$1" there="$2"
  [ -e "$there" ] || [ -L "$there" ] || return 1
  if [ -f "$built/desktop/plugin.js" ] && [ ! -f "$there/desktop/plugin.js" ]; then return 0; fi
  ! python3 - "$built/plugin.yaml" "$there/plugin.yaml" 2>/dev/null <<'PY'
import re, sys
def declared(path):
    out, in_value = [], False
    with open(path, encoding="utf-8") as fh:
        for line in fh.read().splitlines():
            key = re.match(r"(version|description)\s*:", line)
            if key:
                out.append(key.group(1))
                in_value = True
            elif in_value and (not line.strip() or line[0] in " \t"):
                continue
            else:
                out.append(line)
                in_value = False
    # Hermes wants the names of the tools in the order of the alphabet. Another order declares nothing new.
    start = end = out.index("provides_tools:") + 1 if "provides_tools:" in out else 0
    while start and end < len(out) and re.match(r" *- ", out[end]):
        end += 1
    out[start:end] = sorted(out[start:end])
    return out
sys.exit(0 if declared(sys.argv[1]) == declared(sys.argv[2]) else 1)
PY
}

same_python() { # two folders: do they hold the same .py files?
  python3 - "$1" "$2" <<'PY'
import pathlib, sys
def files(root):
    root = pathlib.Path(root)
    return {str(p.relative_to(root)): p.read_bytes() for p in root.rglob("*.py")}
sys.exit(0 if files(sys.argv[1]) == files(sys.argv[2]) else 1)
PY
}

find_missing() { # sets missing: the roles without a profile
  local p
  missing=()
  for p in "${ROLES[@]}"; do
    [ -d "$(profile_dir "$p")" ] || missing+=("$p")
  done
}

stop_when_missing() {
  local names
  find_missing
  [ "${#missing[@]}" -gt 0 ] || return 0
  names="$(printf ', %s' "${missing[@]}")"
  stop "the profile ${names#, } is missing; run install.sh --all --create-profiles by hand"
}

check_update() { # the stops of --update that need no write
  local place name
  stop_when_missing
  [ -n "$COMMIT" ] || stop "the source is not a Git checkout without changes"
  for place in "$PLUGIN_DST" "$OVERSIGHT_DST" "$CHANNELS_DST"; do
    name="${place##*/}"
    if declares_new "$name" "$place"; then
      stop "plugins/$name/plugin.yaml declares something new; run install.sh --all by hand"
    fi
  done
}

run_before_write() {
  local file="$BEFORE_WRITE" rc=0
  [ -n "$file" ] || return 0
  if [ "$DRY" = 1 ]; then say "run $file"; return 0; fi
  case "$file" in */*) ;; *) file="./$file" ;; esac   # a bare name is a file here, not a command on PATH
  "$file" 8<&- 9<&- || rc=$?
  [ "$rc" = 0 ] || stop "$BEFORE_WRITE ended with exit $rc"
}

# The name of a guard in a line OPEN. The older texts say only "guard", and the tracker-read guard has its whole name.
open_guard() { case "$1" in *+read) guard_label "$1" ;; *) echo guard ;; esac; } # key of the guard

open_points() { # one line for each point that needs a person
  local p k skill keys=()
  for p in "${ROLES[@]}"; do
    if [ "${S_SOUL[$p]}" = kept ]; then
      echo "OPEN: the SOUL.md of $p was edited and stays; the new text is in $REPO/profiles/$p/SOUL.md"
    fi
  done
  if [ "$UPDATE" = 1 ]; then
    for p in "${ROLES[@]}"; do
      for skill in ${FOREIGN[$p]:-}; do
        echo "OPEN: the skill $skill of $p is not from issue-flow and stays; this version has a skill with the same name"
      done
    done
  fi
  for p in "${ROLES[@]}"; do
    printf '%s' "${KEPT[$p]:-}"
    unset "KEPT[$p]"
  done
  for p in "${!KEPT[@]}"; do printf '%s' "${KEPT[$p]}"; done   # from a killed run, for a profile that is no role any more
  say_unknown
  KEPT=() UNKNOWN=()     # they are named, so name_kept has nothing left to say
  for p in "${ROLES[@]}"; do keys+=($(guards_of "$p")); done
  for k in "${keys[@]}"; do
    case "${GUARD_STATE[$k]:-}" in
      others) echo "OPEN: the $(open_guard "$k") of ${k%+read} is not registered, because its config.yaml has other pre_tool_call hooks" ;;
      edited) echo "OPEN: the $(open_guard "$k") entry of ${k%+read} in config.yaml was edited and stays" ;;
    esac
  done
  for k in "${keys[@]}"; do
    # In a dry run, a new profile is not there yet, and hermes would make its folder.
    if ! gateway_role "$k" || [ ! -d "$(profile_dir "$k")" ]; then continue; fi
    case "${S_GUARD[$k]}" in *,registered|*,edited|*,would-register) ;; *) continue ;; esac
    if ! guard_approved "$k"; then
      echo "OPEN: the $(open_guard "$k") of ${k%+read} is registered and not approved, so a gateway skips it; approve it as in step 1 of the install by hand"
    fi
  done
  for k in "${keys[@]}"; do
    case "${GUARD_TIMING[$k]:-0}${S_GUARD[$k]}" in
      1*,registered|1*,would-register)
        echo "OPEN: the $(open_guard "$k") entry of ${k%+read} has a new timeout or fail_closed; a running gateway uses it after its next restart" ;;
    esac
  done
  say_not_enabled OPEN
  for p in ${LEFT[@]+"${LEFT[@]}"}; do
    echo "OPEN: the profile $p belongs to no role any more and stays"
  done
}

run_all() {
  local p k now needed=false restart="No restart is needed."
  # Without the target there is no profile, and a run that stops must not make the target.
  if [ "$UPDATE" = 1 ] && [ ! -d "$HERMES_ROOT" ]; then stop_when_missing; fi
  take_lock
  read_applied
  if [ "$UPDATE" = 1 ] && [ "$UNINSTALLED" = 1 ]; then
    stop "issue-flow was uninstalled here; run install.sh --all by hand"
  fi
  open_build
  build_all
  if [ "$UPDATE" = 1 ]; then check_update; fi
  check_role_places
  check_dashboard_places
  # These calls of hermes only read. They come before the file, so that the first write follows it directly.
  for p in "${ROLES[@]}"; do
    for k in $(guards_of "$p"); do plan_guard "$k"; done
  done
  find_foreign
  check_skill_folders
  if channels_need_restart; then needed=true; fi
  run_before_write
  now="$(source_commit)"
  if [ "$now" != "$COMMIT" ]; then
    if [ "$UPDATE" = 1 ]; then
      [ -n "$now" ] || now="no commit"
      [ "$now" = "no commit" ] || now="${now:0:7}"
      stop "the source moved from ${COMMIT:0:7} to $now during the run"
    fi
    COMMIT=""   # the build can hold files of two commits
  fi
  # No process runs an oversight plugin that was not there before.
  if [ "$UNFINISHED_RESTART" = 1 ] || ! same_python "$BUILD/plugin.$PLUGIN_NAME" "$PLUGIN_DST" \
     || { [ -d "$OVERSIGHT_DST" ] && ! same_python "$BUILD/plugin.$OVERSIGHT_NAME" "$OVERSIGHT_DST"; }; then
    needed=true
  fi
  if [ "$needed" = true ]; then restart="Restart the gateway: the Python files of a plugin changed."; fi

  if [ "$DRY" = 0 ]; then NAME_KEPT=1; fi
  sweep
  if [ "$DRY" = 0 ]; then write_unfinished "$needed"; fi
  # A new profile is finished before the next one is made, as in the older run. A later run cannot tell
  # that this one made it: it would keep the SOUL.md that Hermes puts there, and set no model.
  for p in "${ROLES[@]}"; do
    start_role "$p"
    if [ "${CREATED_NOW[$p]}" = 1 ]; then
      place_role "$p"
      configure_role "$p"
    fi
  done
  for p in "${ROLES[@]}"; do
    if [ "${CREATED_NOW[$p]}" = 0 ]; then place_role "$p"; fi
  done
  place_dashboard
  for p in "${ROLES[@]}"; do
    if [ "${CREATED_NOW[$p]}" = 0 ]; then configure_role "$p"; fi
  done
  report_roles
  if [ "$UPDATE" = 0 ]; then role_notes; fi
  report_dashboard
  open_points

  if [ "$DRY" = 1 ]; then say "write $APPLIED"; return 0; fi
  # projects.py puts the last line of a failed run into a sentence, so it ends without a full stop.
  if [ "$CALL_FAILED" = 1 ]; then
    die "the files are in place, but a call of hermes failed. Run it again. ${restart%.}"
  fi
  write_applied
  NAME_KEPT=0
  if [ -z "$COMMIT" ]; then now="without a commit"
  elif [ -n "$VERSION" ]; then now="v$VERSION (${COMMIT:0:7})"
  else now="${COMMIT:0:7}"
  fi
  echo "issue-flow $now is installed. $restart"
}

# ---- --uninstall beside the plugin that Hermes updates (contract 12.71) ----------------------
# Its idle task calls projects.py update, and that would install everything again. So applied.json says
# "uninstalled" before the first removal, and projects.py update then does nothing.
TRACKED="$HERMES_ROOT/plugins/issue-flow"
tracked() { [ -e "$TRACKED" ] || [ -L "$TRACKED" ]; }

begin_uninstall() { # after read_applied
  local p
  [ -d "$HERMES_ROOT" ] || return 0   # there is nothing to remove, and open_build would make the folder
  open_build
  # A build that fails stops the run here, before the first change.
  if [ "$DASHBOARD" = 0 ]; then
    find_foreign
    check_skill_folders
  fi
  sweep
  tracked || return 0
  if [ "$DRY" = 1 ]; then say "write $APPLIED"; return 0; fi
  # The names stay in the record until the skills are gone. So a run after a stop still knows them (contract 12.78).
  ROWS=()
  if [ "$HAS_SKILLS" = 1 ]; then
    for p in "${!OLD_SKILLS[@]}"; do
      add_rows skills "$p" ${OLD_SKILLS[$p]}
      add_old_sums "$p" ${OLD_SKILLS[$p]}
    done
  fi
  put_applied "" uninstalled
}

end_uninstall() {
  tracked || return 0
  # From here on, a folder with the name of a skill is one of the operator. --dashboard-plugin removed no skill.
  if [ "$DRY" = 0 ] && [ "$DASHBOARD" = 0 ] && [ "$HAS_SKILLS" = 1 ]; then
    ROWS=()
    put_applied "" uninstalled
  fi
  echo "ACTION NEEDED: Hermes still updates the plugin issue-flow. Remove it: hermes -p default plugins remove issue-flow"
}

# ./install.sh and --dashboard-plugin install less than an update does, so they do not switch the updates on.
updates_are_off() {
  if [ "$UNINSTALLED" = 1 ] && tracked; then
    echo "ACTION NEEDED: the updates of issue-flow are off, because it was uninstalled here. Switch them on: bash $TRACKED/install.sh --all"
  fi
}

uninstall_all() {
  local p
  take_lock
  read_applied      # before begin_uninstall, which can replace the record
  begin_uninstall
  for p in "${ROLES[@]}"; do uninstall_profile "$p"; done
  say_unknown
  uninstall_dashboard
  if [ -e "$APPLIED" ] && ! tracked; then
    say "remove $APPLIED"
    [ "$DRY" = 1 ] || rm -f "$APPLIED"
  fi
  end_uninstall
}

report_roles() {
  local p
  for p in "${ROLES[@]}"; do
    echo "SUMMARY $p: skill=${S_SKILL[$p]} skills=${S_SKILLS[$p]} soul=${S_SOUL[$p]} guard=$(guard_words "$p") tools=${S_TOOLS[$p]} model=${S_MODEL[$p]}$([ "${CREATED_NOW[$p]}" = 1 ] && echo ' profile=created')"
  done
}

role_notes() {
  cat <<EOF

After install, by hand:
  1. A shell hook runs only after consent. Approve it once for each guarded profile
     (if-checker, if-verifier, if-auditor, if-explorer, if-product, if-architect, if-ux, if-qa,
     if-architect-2, if-challenger), for if-pm, whose planning guard needs the same consent as the read-only guard,
     and for if-interviewer (that guard in interview mode), or the guard is silently skipped: set
     auto-accept for each profile
$(for r in "${GUARDED_ROLES[@]}" "$PM_ROLE" "$INTERVIEW_ROLE"; do echo "         HERMES_HOME=$(profile_dir "$r") $HERMES_BIN config set hooks_auto_accept true"; done)
     then verify with
$(for r in "${GUARDED_ROLES[@]}" "$PM_ROLE" "$INTERVIEW_ROLE"; do echo "         HERMES_HOME=$(profile_dir "$r") $HERMES_BIN hooks doctor"; done)
     The planning guard checks only the PM's planning-room turns; outside a room it lets everything pass.
     The interview guard (if-interviewer) checks every session of that profile: it writes idea.md only.
     The tracker-read guard checks each terminal command of if-pm and if-worker in a project of issue-flow. The step
     for if-pm approves it too. if-worker needs no step, because Hermes approves the hooks of a card itself.
  2. Set each profile's model and credentials (blank profiles copy the active profile's keys; a
     profile created by this run got ISSUE_FLOW_MODEL_STANDARD, or an ACTION line above;
     if-architect-2 got ISSUE_FLOW_ARCHITECT_2_PROVIDER/ISSUE_FLOW_ARCHITECT_2_MODEL and
     if-challenger got ISSUE_FLOW_CHALLENGER_PROVIDER/ISSUE_FLOW_CHALLENGER_MODEL; their providers
     need credentials of their own).
  3. Load the skills in running sessions with /reload-skills, or start new sessions.
  4. A running gateway serves a new profile only after its next profile rescan or a restart.
     A planning room needs if-product, if-architect, if-ux, if-qa and, when used, if-architect-2 and
     if-challenger served: rescan or restart the gateway after creating them. The interview (if-interviewer) is an
     ordinary conversation and needs that profile served too. The planning roles have no skill.
EOF
}

# ---- main ---------------------------------------------------------------------------------
if [ "$DASHBOARD" = 1 ]; then
  if [ "$UNINSTALL" = 1 ]; then
    take_lock
    read_applied    # before begin_uninstall, which can replace the record
    begin_uninstall
    say_unknown
    uninstall_dashboard
    end_uninstall
  else
    check_dashboard_sources
    take_lock
    read_applied
    check_dashboard_places
    open_build
    sweep
    say_unknown
    if [ "$DRY" = 0 ]; then FORGET_COMMIT=1; fi
    build_plugin "$PLUGIN_NAME"
    build_plugin "$OVERSIGHT_NAME"
    place_dashboard
    report_dashboard
    updates_are_off
  fi
  exit 0
fi

COMMIT="" VERSION=""
if [ "$ALL" = 1 ] && [ "$UNINSTALL" = 0 ]; then COMMIT="$(source_commit)"; fi
check_sources
if [ "$UNINSTALL" = 1 ]; then
  if [ "$ALL" = 1 ]; then uninstall_all; exit 0; fi
  take_lock
  read_applied      # before begin_uninstall, which can replace the record
  begin_uninstall
  for p in "${ROLES[@]}"; do uninstall_profile "$p"; done
  say_unknown
  end_uninstall
  exit 0
fi
if [ "$ALL" = 1 ]; then check_dashboard_sources; fi
load_models

if [ "$UPDATE" = 0 ]; then
  find_missing
  if [ "${#missing[@]}" -gt 0 ] && [ "$CREATE" = 0 ]; then
    die "profile(s) not found under $HERMES_ROOT/profiles: ${missing[*]}. Create them with: $HERMES_BIN profile create <name> --no-alias, or re-run with --create-profiles."
  fi
fi
if [ "$ALL" = 1 ]; then run_all; exit 0; fi

take_lock
read_applied
check_role_places
open_build
check_skill_folders
sweep
if [ "$DRY" = 0 ]; then FORGET_COMMIT=1; fi
build_plugin "$CHANNELS_NAME"
for p in "${ROLES[@]}"; do
  start_role "$p"
  place_role "$p"
  record_role "$p"  # before the calls of hermes, because they take long and the run can end there
  configure_role "$p"
  record_role "$p"
done
say_unknown
report_roles
role_notes
say_not_enabled "ACTION NEEDED"
updates_are_off
