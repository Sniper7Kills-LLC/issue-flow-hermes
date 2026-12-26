#!/usr/bin/env bash
# install.sh — install the issue-flow Hermes port into the fourteen role profiles.
#
#   if-pm       seven skills: issue-flow-pm, spec-to-issues, spec-update, project-planner,
#               project-inherit, project-review, repo-mirror  + SOUL.md + the planning guard
#               (hooks/planning-guard.py and its engine hooks/readonly-guard.py, contract 12.6)
#   if-worker   skill issue-flow-worker    + SOUL.md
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
#   --uninstall        remove every installed skill and the guards; keep SOUL.md and the profiles
#                      (toolsets and models are not touched). With --dashboard-plugin it removes what
#                      that option installs, plugins/issue-flow-oversight/ too, and nothing else.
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
#   -h, --help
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
# the guards (`hermes config get|set`) and for the per-role toolsets (`hermes tools ...`, platform cli).
set -euo pipefail

REPO="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
HERMES_ROOT="${HERMES_HOME:-$HOME/.hermes}"
HERMES_BIN="${ISSUE_FLOW_HERMES_BIN:-hermes}"
SHARED_REFS=(forge.md ste.md external-apis.md finding-policy.md)
GUARD_NAME=readonly-guard.py
GUARD_MATCHER='terminal|write_file|patch|execute_code|skill_manage'
PM_ROLE=if-pm                     # the lead of a planning room: gets the planning guard
PLANNING_GUARD_NAME=planning-guard.py
PLANNING_MATCHER='terminal|write_file|patch|execute_code|skill_manage|delegate_task|cronjob'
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

CREATE=0 FORCE_SOUL=0 DRY=0 UNINSTALL=0 DASHBOARD=0

usage() { awk 'NR > 1 { if (/^#/) { sub(/^# ?/, ""); print } else exit }' "${BASH_SOURCE[0]}"; }
die() { echo "install.sh: $*" >&2; exit 1; }
say() { if [ "$DRY" = 1 ]; then echo "[dry-run] $*"; else echo "$*"; fi; }

for arg in "$@"; do
  case "$arg" in
    --create-profiles) CREATE=1 ;;
    --force-soul) FORCE_SOUL=1 ;;
    --dry-run) DRY=1 ;;
    --uninstall) UNINSTALL=1 ;;
    --dashboard-plugin) DASHBOARD=1 ;;
    -h|--help) usage; exit 0 ;;
    *) die "unknown option: $arg (see --help)" ;;
  esac
done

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
profile_dir() { echo "$HERMES_ROOT/profiles/$1"; }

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
  # project-inherit runs this one from the project-planner skill beside it (contract 12.37).
  [ -f "$REPO/skills/project-planner/scripts/plan-state.py" ] || die "missing plan-state.py"
  [ -f "$REPO/hooks/$GUARD_NAME" ] || die "missing $REPO/hooks/$GUARD_NAME"
  [ -f "$REPO/hooks/$PLANNING_GUARD_NAME" ] || die "missing $REPO/hooks/$PLANNING_GUARD_NAME"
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

nonempty_text() { [ -s "$1" ] && grep -q '[^[:space:]]' "$1"; }

# ---- staging: the exact tree each skill must have ---------------------------------------
STAGE=""
cleanup() { [ -n "$STAGE" ] && rm -rf "$STAGE"; return 0; }
trap cleanup EXIT

build_skill() { # $1 skill name -> $STAGE/$1
  local skill="$1" dest f
  dest="$STAGE/$skill"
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
  fi
}

# ---- per-profile steps; each sets a status word used by the summary ---------------------
declare -A S_SKILL S_SKILLS S_SOUL S_GUARD S_TOOLS S_MODEL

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
    names+=("$skill")
    build_skill "$skill"
    if same_tree "$STAGE/$skill" "$target"; then
      say "$p: skill $skill unchanged"
      word=unchanged
    else
      word=installed
      [ -e "$target" ] && word=replaced
      say "$p: $word skill $skill -> $target"
      if [ "$DRY" = 0 ]; then
        mkdir -p "$pd/skills"
        rm -rf "$target"
        cp -R "$STAGE/$skill" "$target"
      fi
    fi
    case "+$seen+" in *"+$word+"*) ;; *) seen="${seen:+$seen+}$word" ;; esac
  done
  S_SKILL[$p]="$seen"
  S_SKILLS[$p]="$(IFS=,; echo "${names[*]}")"
}

install_soul() { # profile
  local p="$1" src dst created="${2:-0}"
  src="$REPO/profiles/$p/SOUL.md"; dst="$(profile_dir "$p")/SOUL.md"
  if [ -e "$dst" ] && cmp -s "$src" "$dst"; then
    say "$p: SOUL.md unchanged"
    S_SOUL[$p]=unchanged
  elif [ -e "$dst" ] && nonempty_text "$dst" && [ "$FORCE_SOUL" = 0 ] && [ "$created" = 0 ]; then
    say "$p: SOUL.md kept: $dst is non-empty and differs from profiles/$p/SOUL.md (use --force-soul to overwrite)"
    S_SOUL[$p]=kept
  else
    local state=installed
    nonempty_text "$dst" 2>/dev/null && state=overwritten
    say "$p: $state SOUL.md -> $dst"
    if [ "$DRY" = 0 ]; then
      mkdir -p "$(profile_dir "$p")"
      cp "$src" "$dst"
    fi
    S_SOUL[$p]=$state
  fi
}

guard_command() { python3 -c 'import shlex,sys; print("python3 " + shlex.quote(sys.argv[1]))' "$1"; }

guard_json() { # command -> JSON list for hooks.pre_tool_call
  python3 -c '
import json, sys
print(json.dumps([{"matcher": sys.argv[1], "command": sys.argv[2], "timeout": 10, "fail_closed": True}]))
' "$GUARD_MATCHER" "$1"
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

install_guard() { # profile (a guarded role)
  local p="$1" pd src dst cmd cfg json
  pd="$(profile_dir "$p")"; src="$REPO/hooks/$GUARD_NAME"; dst="$pd/hooks/$GUARD_NAME"
  cmd="$(guard_command "$dst")"
  if [ -f "$dst" ] && cmp -s "$src" "$dst" && [ -x "$dst" ]; then
    say "$p: guard $GUARD_NAME unchanged"
    S_GUARD[$p]=unchanged
  else
    local state=installed
    [ -e "$dst" ] && state=replaced
    say "$p: $state guard -> $dst"
    if [ "$DRY" = 0 ]; then
      mkdir -p "$pd/hooks"
      cp "$src" "$dst"
      chmod +x "$dst"
    fi
    S_GUARD[$p]=$state
  fi
  # Registration lives in config.yaml (hooks.pre_tool_call). `hermes config set` replaces the
  # whole list, so it is used only when the profile has no pre_tool_call hooks yet.
  cfg="$pd/config.yaml"
  if [ -f "$cfg" ] && grep -q "$GUARD_NAME" "$cfg"; then
    say "$p: guard already registered in config.yaml"
    S_GUARD[$p]="${S_GUARD[$p]},registered"
  elif [ -f "$cfg" ] && grep -Eq '^[[:space:]]*pre_tool_call:' "$cfg" \
       && ! grep -Eq '^[[:space:]]*pre_tool_call:[[:space:]]*(\[\]|null|~)[[:space:]]*$' "$cfg"; then
    S_GUARD[$p]="${S_GUARD[$p]},NOT-registered"
    echo "$p: config.yaml already has other pre_tool_call hooks; not replacing them."
    print_guard_manual "$p" "$cmd"
  else
    json="$(guard_json "$cmd")"
    say "$p: register guard: HERMES_HOME=$pd $HERMES_BIN config set hooks.pre_tool_call '$json'"
    if [ "$DRY" = 0 ]; then
      if HERMES_HOME="$pd" "$HERMES_BIN" config set hooks.pre_tool_call "$json" >/dev/null; then
        S_GUARD[$p]="${S_GUARD[$p]},registered"
      else
        S_GUARD[$p]="${S_GUARD[$p]},NOT-registered"
        echo "$p: 'hermes config set' failed."
        print_guard_manual "$p" "$cmd"
      fi
    else
      S_GUARD[$p]="${S_GUARD[$p]},would-register"
    fi
  fi
}

# ---- the planning guard (contract 12.6): the PM profile only --------------------------------
# Two files in <pm>/hooks/ (the guard and its engine), replaced whole, mode 755, unchanged when
# identical; one hooks.pre_tool_call entry. The entry is merged into the profile's list read with
# `hermes config get --json` (other entries are kept), written with `hermes config set` and read
# back. A second run finds the entry in config.yaml and calls nothing.
planning_json() { # command -> the entry as JSON
  python3 -c '
import json, sys
print(json.dumps({"matcher": sys.argv[1], "command": sys.argv[2], "timeout": 10, "fail_closed": True}))
' "$PLANNING_MATCHER" "$1"
}

# hooks.pre_tool_call of a profile as a JSON list on stdout ("[]" when not set); fails otherwise.
read_pre_tool_call() { # profile-dir
  local out rc=0
  out="$(HERMES_HOME="$1" "$HERMES_BIN" config get --json hooks.pre_tool_call 2>&1)" || rc=$?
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

# $1 current list, $2 entry JSON or "" -> the list without planning-guard entries, plus the entry.
planning_merge() {
  python3 - "$1" "$2" "$PLANNING_GUARD_NAME" <<'PY'
import json, sys
cur, entry, name = json.loads(sys.argv[1]), sys.argv[2], sys.argv[3]
keep = [e for e in cur if not (isinstance(e, dict) and name in str(e.get("command", "")))]
if entry:
    keep.append(json.loads(entry))
print(json.dumps(keep))
PY
}

same_json() { python3 -c 'import json,sys; sys.exit(0 if json.loads(sys.argv[1]) == json.loads(sys.argv[2]) else 1)' "$1" "$2"; }

# Is the guard entry in config.yaml? The interviewer's needs the flag on the line of the command.
planning_registered() { # config mode
  if [ "$2" = interview ]; then
    # No pipe (12.40): under pipefail, a reader that ends at its match can fail the writer.
    local lines
    lines="$(grep -F "$PLANNING_GUARD_NAME" "$1")" || return 1
    grep -qF -- "$INTERVIEW_FLAG" <<<"$lines"
  else
    grep -qF "$PLANNING_GUARD_NAME" "$1"
  fi
}

print_planning_manual() { # profile command [label]
  cat <<EOF
$1: ACTION NEEDED: add the ${3:-planning guard} to hooks.pre_tool_call in $(profile_dir "$1")/config.yaml, keeping the other entries:
    hooks:
      pre_tool_call:
        - matcher: "$PLANNING_MATCHER"
          command: "$2"
          timeout: 10
          fail_closed: true
EOF
}

hook_file_state() { # src dst -> installed|replaced|unchanged
  if [ -f "$2" ] && cmp -s "$1" "$2" && [ "$(stat -c %a "$2")" = 755 ]; then echo unchanged
  elif [ -e "$2" ] || [ -L "$2" ]; then echo replaced
  else echo installed
  fi
}

install_planning_guard() { # profile (the PM, or the interviewer with mode interview)
  local p="$1" mode="${2:-planning}" pd f src dst st state="" words=() cmd cfg cur merged back label="planning guard" flag=""
  if [ "$mode" = interview ]; then label="interview guard"; flag=" $INTERVIEW_FLAG"; fi
  pd="$(profile_dir "$p")"
  for f in "$PLANNING_GUARD_NAME" "$GUARD_NAME"; do
    src="$REPO/hooks/$f"; dst="$pd/hooks/$f"
    st="$(hook_file_state "$src" "$dst")"
    words+=("$st")
    if [ "$st" = unchanged ]; then
      say "$p: $label file $f unchanged"
    else
      say "$p: $st $label file -> $dst"
      if [ "$DRY" = 0 ]; then
        mkdir -p "$pd/hooks"
        cp "$src" "$dst.new.$$"
        chmod 755 "$dst.new.$$"
        mv -f "$dst.new.$$" "$dst"
      fi
    fi
  done
  if [ "${words[0]}" = unchanged ] && [ "${words[1]}" = unchanged ]; then state=unchanged
  elif [ "${words[0]}" = installed ] && [ "${words[1]}" = installed ]; then state=installed
  else state=replaced
  fi
  cmd="$(guard_command "$pd/hooks/$PLANNING_GUARD_NAME")$flag"
  cfg="$pd/config.yaml"
  if [ -f "$cfg" ] && planning_registered "$cfg" "$mode"; then
    say "$p: $label already registered in config.yaml"
    S_GUARD[$p]="$mode:$state,registered"
    return
  fi
  if [ "$DRY" = 1 ]; then
    say "$p: register $label: read hooks.pre_tool_call, add {matcher: $PLANNING_MATCHER, command: $cmd, timeout: 10, fail_closed: true}, keep the other entries, HERMES_HOME=$pd $HERMES_BIN config set hooks.pre_tool_call <list>"
    S_GUARD[$p]="$mode:$state,would-register"
    return
  fi
  if cur="$(read_pre_tool_call "$pd")" \
     && merged="$(planning_merge "$cur" "$(planning_json "$cmd")")" \
     && HERMES_HOME="$pd" "$HERMES_BIN" config set hooks.pre_tool_call "$merged" >/dev/null \
     && back="$(read_pre_tool_call "$pd")" && same_json "$merged" "$back"; then
    say "$p: $label registered (hooks.pre_tool_call has $(python3 -c 'import json,sys; print(len(json.loads(sys.argv[1])))' "$merged") entries)"
    S_GUARD[$p]="$mode:$state,registered"
  else
    echo "$p: registering the $label through 'hermes config get/set' failed or did not read back."
    print_planning_manual "$p" "$cmd" "$label"
    S_GUARD[$p]="$mode:$state,NOT-registered"
  fi
}

uninstall_planning_guard() { # profile (the PM, or the interviewer: mode interview); sets PLAN_GD for the summary
  # The entry goes first: when it cannot be removed, the files stay, because an entry with
  # fail_closed: true whose script is gone blocks every matched tool call of the PM.
  local p="$1" mode="${2:-planning}" pd f files=absent entry="" cur merged back
  pd="$(profile_dir "$p")"
  if [ -f "$pd/config.yaml" ] && grep -qF "$PLANNING_GUARD_NAME" "$pd/config.yaml"; then
    if [ "$DRY" = 1 ]; then
      say "$p: remove the planning guard entry from hooks.pre_tool_call (the other entries stay)"
      entry=would-unregister
    elif cur="$(read_pre_tool_call "$pd")" && merged="$(planning_merge "$cur" "")" \
         && HERMES_HOME="$pd" "$HERMES_BIN" config set hooks.pre_tool_call "$merged" >/dev/null \
         && back="$(read_pre_tool_call "$pd")" && same_json "$merged" "$back"; then
      say "$p: planning guard entry removed from hooks.pre_tool_call"
      entry=unregistered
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

# Print "enabled NAME" / "disabled NAME" lines from `hermes tools list` of a profile; fail if the
# command fails.
tools_state() { # profile
  local out
  out="$(HERMES_HOME="$(profile_dir "$1")" "$HERMES_BIN" tools list --platform "$TOOLS_PLATFORM" 2>/dev/null)" || return 1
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
    HERMES_HOME="$pd" "$HERMES_BIN" tools disable --platform "$TOOLS_PLATFORM" $d >/dev/null || ok=0
  fi
  if [ -n "$e" ]; then
    # shellcheck disable=SC2086
    HERMES_HOME="$pd" "$HERMES_BIN" tools enable --platform "$TOOLS_PLATFORM" $e >/dev/null || ok=0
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
  elif HERMES_HOME="$pd" "$HERMES_BIN" config set model.default "$mod" >/dev/null \
       && HERMES_HOME="$pd" "$HERMES_BIN" config set model.provider "$prov" >/dev/null; then
    say "$p: model set to $both"
    S_MODEL[$p]="$both"
  else
    echo "$p: ACTION NEEDED: setting the model failed. Run: $HERMES_BIN -p $p config set model.default $mod && $HERMES_BIN -p $p config set model.provider $prov"
    S_MODEL[$p]="FAILED:$both"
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
  elif HERMES_HOME="$pd" "$HERMES_BIN" config set model "$MODEL_STANDARD" >/dev/null; then
    say "$p: model set to $MODEL_STANDARD"
    S_MODEL[$p]=set
  else
    echo "$p: ACTION NEEDED: 'hermes config set model' failed. Run: $HERMES_BIN -p $p config set model $MODEL_STANDARD"
    S_MODEL[$p]=FAILED
  fi
}

ensure_profile() { # profile
  local p="$1" pd
  pd="$(profile_dir "$p")"
  [ -d "$pd" ] && return 0
  CREATED_NOW[$p]=1
  say "$p: create profile: $HERMES_BIN profile create $p --no-alias --description \"$(description_for "$p")\""
  if [ "$DRY" = 0 ]; then
    HERMES_HOME="$HERMES_ROOT" "$HERMES_BIN" profile create "$p" --no-alias \
      --description "$(description_for "$p")" >/dev/null \
      || die "'$HERMES_BIN profile create $p' failed"
    [ -d "$pd" ] || die "profile $p was not created at $pd"
  fi
}

uninstall_profile() { # profile
  local p="$1" pd skill target names=() removed=0 present=0
  pd="$(profile_dir "$p")"
  names=($(skills_for "$p"))
  if [ ! -d "$pd" ]; then
    say "$p: profile not present, nothing to remove"
    echo "SUMMARY $p: profile=absent skill=- guard=- tools=left-alone"
    return
  fi
  for skill in ${names[@]+"${names[@]}"}; do
    target="$pd/skills/$skill"
    if [ -e "$target" ]; then
      say "$p: remove skill $target"
      [ "$DRY" = 1 ] || rm -rf "$target"
      removed=$((removed+1))
    fi
  done
  local sk=absent gd=- skl
  [ "$removed" -gt 0 ] && sk=removed
  skl="$(IFS=,; echo "${names[*]:-}")"
  if [ "${#names[@]}" = 0 ]; then sk=-; skl=-; fi
  if [ "$p" = "$PM_ROLE" ]; then
    uninstall_planning_guard "$p"
    gd="$PLAN_GD"
  fi
  if [ "$p" = "$INTERVIEW_ROLE" ]; then
    uninstall_planning_guard "$p" interview
    gd="$PLAN_GD"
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

# ---- dashboard plugin (--dashboard-plugin) --------------------------------------------------
PLUGIN_NAME=issue-flow-projects
PLUGIN_SRC="$REPO/plugins/$PLUGIN_NAME"
PLUGIN_DST="$HERMES_ROOT/plugins/$PLUGIN_NAME"
SCRIPT_SRC="$REPO/scripts/projects.py"
SCRIPT_DST="$HERMES_ROOT/issue-flow/projects.py"
OVERSIGHT_NAME=issue-flow-oversight
OVERSIGHT_SRC="$REPO/plugins/$OVERSIGHT_NAME"
OVERSIGHT_DST="$HERMES_ROOT/plugins/$OVERSIGHT_NAME"
ROOM_SRC="$REPO/scripts/room_client.py"
ROOM_DST="$HERMES_ROOT/issue-flow/room_client.py"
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
  [ -f "$SCRIPT_SRC" ] || die "missing $SCRIPT_SRC"
  [ -f "$ROOM_SRC" ] || die "missing $ROOM_SRC"
}

install_dashboard() {
  local pstate sstate rstate
  mkdir -p "$STAGE/plugin"
  cp -R "$PLUGIN_SRC/." "$STAGE/plugin/"
  find "$STAGE/plugin" \( -name __pycache__ -o -name '*.pyc' \) -prune -exec rm -rf {} + 2>/dev/null || true
  if same_tree "$STAGE/plugin" "$PLUGIN_DST"; then
    pstate=unchanged
    say "dashboard plugin $PLUGIN_NAME unchanged: $PLUGIN_DST"
  else
    pstate=installed
    [ -e "$PLUGIN_DST" ] && pstate=replaced
    say "$pstate dashboard plugin $PLUGIN_NAME -> $PLUGIN_DST"
    if [ "$DRY" = 0 ]; then
      mkdir -p "$HERMES_ROOT/plugins"
      rm -rf "$PLUGIN_DST"
      cp -R "$STAGE/plugin" "$PLUGIN_DST"
    fi
  fi
  if [ -f "$SCRIPT_DST" ] && cmp -s "$SCRIPT_SRC" "$SCRIPT_DST" && [ -x "$SCRIPT_DST" ]; then
    sstate=unchanged
    say "projects.py unchanged: $SCRIPT_DST"
  else
    sstate=installed
    [ -e "$SCRIPT_DST" ] && sstate=replaced
    say "$sstate projects.py -> $SCRIPT_DST"
    if [ "$DRY" = 0 ]; then
      mkdir -p "$(dirname "$SCRIPT_DST")"
      cp "$SCRIPT_SRC" "$SCRIPT_DST.new.$$"
      chmod 755 "$SCRIPT_DST.new.$$"
      mv -f "$SCRIPT_DST.new.$$" "$SCRIPT_DST"
    fi
  fi
  if [ -f "$ROOM_DST" ] && cmp -s "$ROOM_SRC" "$ROOM_DST" && [ -x "$ROOM_DST" ]; then
    rstate=unchanged
    say "room_client.py unchanged: $ROOM_DST"
  else
    rstate=installed
    [ -e "$ROOM_DST" ] && rstate=replaced
    say "$rstate room_client.py -> $ROOM_DST"
    if [ "$DRY" = 0 ]; then
      mkdir -p "$(dirname "$ROOM_DST")"
      cp "$ROOM_SRC" "$ROOM_DST.new.$$"
      chmod 755 "$ROOM_DST.new.$$"
      mv -f "$ROOM_DST.new.$$" "$ROOM_DST"
    fi
  fi
  local dstate
  dstate="$(desktop_copy_state)"
  say "desktop half: desktop/plugin.js is in $PLUGIN_DST/desktop/ ($dstate at $DESKTOP_COPY); Hermes copies it, this script does not"
  local ostate
  mkdir -p "$STAGE/oversight"
  cp -R "$OVERSIGHT_SRC/." "$STAGE/oversight/"
  find "$STAGE/oversight" \( -name __pycache__ -o -name '*.pyc' \) -prune -exec rm -rf {} + 2>/dev/null || true
  if same_tree "$STAGE/oversight" "$OVERSIGHT_DST"; then
    ostate=unchanged
    say "plugin $OVERSIGHT_NAME unchanged: $OVERSIGHT_DST"
  else
    ostate=installed
    [ -e "$OVERSIGHT_DST" ] && ostate=replaced
    say "$ostate plugin $OVERSIGHT_NAME -> $OVERSIGHT_DST"
    if [ "$DRY" = 0 ]; then
      mkdir -p "$HERMES_ROOT/plugins"
      rm -rf "$OVERSIGHT_DST"
      cp -R "$STAGE/oversight" "$OVERSIGHT_DST"
    fi
  fi
  echo "SUMMARY dashboard-plugin: plugin=$pstate script=$sstate registry=left-alone desktop=$dstate room_client=$rstate oversight=$ostate"
  echo "ACTION NEEDED: enable the dashboard plugin (Hermes serves a user plugin only while enabled; config.yaml is not edited here): HERMES_HOME=$HERMES_ROOT $HERMES_BIN plugins enable $PLUGIN_NAME"
  echo "ACTION NEEDED: in the Hermes desktop app or the Webapp open Capabilities > Plugins, press Rescan, then switch on both columns of the $PLUGIN_NAME row (Desktop: a package's desktop half starts off; Agent: serves its backend), restart the gateway, and open Projects in the sidebar."
  if [ "$dstate" = hand-installed ]; then
    echo "ACTION NEEDED: $DESKTOP_COPY holds a plugin.js that Hermes did not put there (no $PACKAGE_MARKER). Hermes never overwrites it, so the Projects page of this package will not load. Remove that folder, then press Rescan."
  fi
  echo "NOTE: for the web dashboard instead: restart the dashboard (stop it, run: HERMES_HOME=$HERMES_ROOT $HERMES_BIN dashboard) and reload the page; the tab is called Projects."
  echo "NOTE: $OVERSIGHT_NAME is installed and not enabled. README.md, \"The oversight agent\", has the steps to enable it for one profile."
}

uninstall_dashboard() {
  local pstate=absent sstate=absent rstate=absent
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
    say "remove plugin $OVERSIGHT_DST"
    [ "$DRY" = 1 ] || rm -rf "$OVERSIGHT_DST"
    ostate=removed
  fi
  local dstate
  dstate="$(desktop_copy_state)"
  echo "SUMMARY dashboard-plugin: plugin=$pstate script=$sstate registry=left-alone desktop=$dstate room_client=$rstate oversight=$ostate"
  echo "ACTION NEEDED: take the plugin out of the enabled list (config.yaml is not edited here): HERMES_HOME=$HERMES_ROOT $HERMES_BIN plugins disable $PLUGIN_NAME"
  case "$dstate" in
    copied) echo "NOTE: the desktop copy $DESKTOP_COPY is Hermes' own and is left for Hermes: it drops it at its next scan, now that the package is gone (Capabilities > Plugins > Rescan does it at once)." ;;
    hand-installed) echo "NOTE: $DESKTOP_COPY has no $PACKAGE_MARKER: it is not this package's copy and is left alone." ;;
  esac
  if [ "$ostate" = removed ]; then
    echo "NOTE: when a profile uses $OVERSIGHT_NAME, run in that profile: hermes plugins disable $OVERSIGHT_NAME. Then remove its link $HERMES_ROOT/profiles/<name>/plugins/$OVERSIGHT_NAME"
  fi
}

# ---- main ---------------------------------------------------------------------------------
if [ "$DASHBOARD" = 1 ]; then
  if [ "$UNINSTALL" = 1 ]; then
    uninstall_dashboard
  else
    check_dashboard_sources
    STAGE="$(mktemp -d)"
    install_dashboard
  fi
  exit 0
fi

check_sources
[ "$UNINSTALL" = 1 ] || load_models
STAGE="$(mktemp -d)"

if [ "$UNINSTALL" = 1 ]; then
  for p in "${ROLES[@]}"; do uninstall_profile "$p"; done
  exit 0
fi

missing=()
for p in "${ROLES[@]}"; do
  [ -d "$(profile_dir "$p")" ] || missing+=("$p")
done
if [ "${#missing[@]}" -gt 0 ] && [ "$CREATE" = 0 ]; then
  die "profile(s) not found under $HERMES_ROOT/profiles: ${missing[*]}. Create them with: $HERMES_BIN profile create <name> --no-alias, or re-run with --create-profiles."
fi

for p in "${ROLES[@]}"; do
  CREATED_NOW[$p]=0
  S_SKILL[$p]="" S_SOUL[$p]="" S_GUARD[$p]="-" S_TOOLS[$p]="-" S_MODEL[$p]="-"
  ensure_profile "$p"
  install_skill "$p"
  install_soul "$p" "${CREATED_NOW[$p]}"
  if guarded "$p"; then install_guard "$p"; fi
  if [ "$p" = "$PM_ROLE" ]; then install_planning_guard "$p"; fi
  if [ "$p" = "$INTERVIEW_ROLE" ]; then install_planning_guard "$p" interview; fi
  install_tools "$p"
  if [ "${CREATED_NOW[$p]}" = 1 ]; then install_model "$p"; fi
done

for p in "${ROLES[@]}"; do
  echo "SUMMARY $p: skill=${S_SKILL[$p]} skills=${S_SKILLS[$p]} soul=${S_SOUL[$p]} guard=${S_GUARD[$p]} tools=${S_TOOLS[$p]} model=${S_MODEL[$p]}$([ "${CREATED_NOW[$p]}" = 1 ] && echo ' profile=created')"
done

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
