#!/usr/bin/env bash
# install.sh — install the issue-flow Hermes port into the four role profiles.
#
#   if-pm       skill issue-flow-pm        + SOUL.md
#   if-worker   skill issue-flow-worker    + SOUL.md
#   if-checker  skill issue-flow-checker   + SOUL.md + the read-only guard (hooks/readonly-guard.py)
#   if-verifier skill issue-flow-verifier  + SOUL.md + the read-only guard
#
# Target: $HERMES_HOME when set, else ~/.hermes. Profiles live in <target>/profiles/<name>/.
# Skills go to <profile>/skills/<skill>/ (Hermes finds a skill by directory name or frontmatter
# name anywhere under the profile's skills/, tools/skills_tool.py:425-455; no category folder).
#
# Options:
#   --create-profiles  create a missing profile with `hermes profile create` (else stop)
#   --force-soul       overwrite a non-empty SOUL.md that differs from the repository's
#   --dry-run          print every action, change nothing
#   --uninstall        remove the four skills and the guards; keep SOUL.md and the profiles
#   -h, --help
#
# Environment: HERMES_HOME, ISSUE_FLOW_HERMES_BIN (default: hermes).
# Needs: bash, coreutils, python3; the hermes CLI only for --create-profiles and for
# registering the guard.
set -euo pipefail

REPO="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
HERMES_ROOT="${HERMES_HOME:-$HOME/.hermes}"
HERMES_BIN="${ISSUE_FLOW_HERMES_BIN:-hermes}"
SHARED_REFS=(forge.md ste.md external-apis.md finding-policy.md)
GUARD_NAME=readonly-guard.py
GUARD_MATCHER='terminal|write_file|patch|execute_code|skill_manage'
ROLES=(if-pm if-worker if-checker if-verifier)
GUARDED_ROLES=(if-checker if-verifier)   # read-only roles: they get the guard

CREATE=0 FORCE_SOUL=0 DRY=0 UNINSTALL=0

usage() { sed -n '2,23p' "${BASH_SOURCE[0]}" | sed 's/^# \{0,1\}//'; }
die() { echo "install.sh: $*" >&2; exit 1; }
say() { if [ "$DRY" = 1 ]; then echo "[dry-run] $*"; else echo "$*"; fi; }

for arg in "$@"; do
  case "$arg" in
    --create-profiles) CREATE=1 ;;
    --force-soul) FORCE_SOUL=1 ;;
    --dry-run) DRY=1 ;;
    --uninstall) UNINSTALL=1 ;;
    -h|--help) usage; exit 0 ;;
    *) die "unknown option: $arg (see --help)" ;;
  esac
done

skill_for() {
  case "$1" in
    if-pm) echo issue-flow-pm ;;
    if-worker) echo issue-flow-worker ;;
    if-checker) echo issue-flow-checker ;;
    if-verifier) echo issue-flow-verifier ;;
  esac
}
guarded() { local r; for r in "${GUARDED_ROLES[@]}"; do [ "$r" = "$1" ] && return 0; done; return 1; }
description_for() {
  case "$1" in
    if-pm) echo "issue-flow project manager: plans, launches and gates work cards." ;;
    if-worker) echo "issue-flow worker: implements one issue per card." ;;
    if-checker) echo "issue-flow checker: independently verifies acceptance criteria; read-only." ;;
    if-verifier) echo "issue-flow verifier: checks a deployed change against its URL; read-only." ;;
  esac
}
profile_dir() { echo "$HERMES_ROOT/profiles/$1"; }

# ---- source files must exist -------------------------------------------------------------
check_sources() {
  local r f
  for r in "${ROLES[@]}"; do
    [ -f "$REPO/profiles/$r/SOUL.md" ] || die "missing $REPO/profiles/$r/SOUL.md"
    [ -f "$REPO/skills/$(skill_for "$r")/SKILL.md" ] || die "missing $REPO/skills/$(skill_for "$r")/SKILL.md"
  done
  for f in "${SHARED_REFS[@]}"; do
    [ -f "$REPO/references/$f" ] || die "missing $REPO/references/$f"
  done
  [ -f "$REPO/skills/issue-flow-pm/scripts/gitea-ci-watch.sh" ] || die "missing gitea-ci-watch.sh"
  [ -f "$REPO/hooks/$GUARD_NAME" ] || die "missing $REPO/hooks/$GUARD_NAME"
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
  if [ "$skill" = issue-flow-worker ]; then
    mkdir -p "$dest/scripts"
    cp "$REPO/skills/issue-flow-pm/scripts/gitea-ci-watch.sh" "$dest/scripts/gitea-ci-watch.sh"
    chmod +x "$dest/scripts/gitea-ci-watch.sh"
  fi
}

# ---- per-profile steps; each sets a status word used by the summary ---------------------
declare -A S_SKILL S_SOUL S_GUARD

install_skill() { # profile
  local p="$1" skill pd target
  skill="$(skill_for "$p")"; pd="$(profile_dir "$p")"; target="$pd/skills/$skill"
  build_skill "$skill"
  if same_tree "$STAGE/$skill" "$target"; then
    say "$p: skill $skill unchanged"
    S_SKILL[$p]=unchanged
    return
  fi
  local state=installed
  [ -e "$target" ] && state=replaced
  say "$p: $state skill $skill -> $target"
  if [ "$DRY" = 0 ]; then
    mkdir -p "$pd/skills"
    rm -rf "$target"
    cp -R "$STAGE/$skill" "$target"
  fi
  S_SKILL[$p]=$state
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
  local p="$1" pd skill target
  pd="$(profile_dir "$p")"; skill="$(skill_for "$p")"; target="$pd/skills/$skill"
  if [ ! -d "$pd" ]; then
    say "$p: profile not present, nothing to remove"
    echo "SUMMARY $p: profile=absent skill=- guard=-"
    return
  fi
  local sk=absent gd=-
  if [ -e "$target" ]; then
    say "$p: remove skill $target"
    [ "$DRY" = 1 ] || rm -rf "$target"
    sk=removed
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
  echo "SUMMARY $p: profile=present skill=$sk guard=$gd soul=left-alone"
}

declare -A CREATED_NOW

# ---- main ---------------------------------------------------------------------------------
check_sources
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
  S_SKILL[$p]="" S_SOUL[$p]="" S_GUARD[$p]="-"
  ensure_profile "$p"
  install_skill "$p"
  install_soul "$p" "${CREATED_NOW[$p]}"
  if guarded "$p"; then install_guard "$p"; fi
done

for p in "${ROLES[@]}"; do
  echo "SUMMARY $p: skill=${S_SKILL[$p]} soul=${S_SOUL[$p]} guard=${S_GUARD[$p]}$([ "${CREATED_NOW[$p]}" = 1 ] && echo ' profile=created')"
done

cat <<EOF

After install, by hand:
  1. A shell hook runs only after consent. Approve it once for if-checker and if-verifier, or
     the guard is silently skipped: set auto-accept for each profile
         HERMES_HOME=$(profile_dir if-checker) $HERMES_BIN config set hooks_auto_accept true
         HERMES_HOME=$(profile_dir if-verifier) $HERMES_BIN config set hooks_auto_accept true
     then verify with
         HERMES_HOME=$(profile_dir if-checker) $HERMES_BIN hooks doctor
         HERMES_HOME=$(profile_dir if-verifier) $HERMES_BIN hooks doctor
  2. Set each profile's model and credentials (blank profiles copy the active profile's keys).
  3. Load the skills in running sessions with /reload-skills, or start new sessions.
EOF
