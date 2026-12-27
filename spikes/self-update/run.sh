#!/usr/bin/env bash
# Show what `hermes plugins` does with an install that comes from Git (issue #120, contract 12.63).
#
# Usage: TMPDIR=<folder outside /home/hermes> bash spikes/self-update/run.sh [part ...]
# Parts: small, folder, idle, widen, broken, adopt, repository, channels. Without a part, all of them run.
# The part `repository` is the step before each promotion into main (contract 12.69). It exits with 1 when the
# security scan of Hermes does not give `safe` for the commit that is checked out, and when a new commit does not
# come into use in the temporary home.
# The part `channels` shows the plugin for the Discord channels in the PM profile (contract 12.85).
#
# HERMES_HOME of the calling shell can be a live profile. So the script makes a new folder below TMPDIR,
# puts HOME and HERMES_HOME into it, and refuses a folder below /home/hermes. Each command runs with an
# empty environment, without a network, and with the rest of the machine read-only (bwrap).
# The folder stays, so that the result can be read after the run.
set -euo pipefail

live=/home/hermes
here="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
root="$(cd "$here/../.." && pwd)"

# The real path counts: a link can lead into the live folder.
refuse_live() { # name path
  local real
  real="$(realpath -m -- "$2")"
  case "$real/" in
    "$live"/*)
      echo "run.sh: $1 would be below $live: $real. No hermes command ran. Set TMPDIR to a folder outside $live." >&2
      exit 1 ;;
  esac
}

base="${TMPDIR:-/tmp}"
refuse_live HOME "$base/self-update/home"
refuse_live HERMES_HOME "$base/self-update/hermes"
command -v bwrap >/dev/null || { echo "run.sh: bwrap is not on PATH. No hermes command ran." >&2; exit 1; }

spike="$(realpath -- "$(mktemp -d "$base/self-update.XXXXXX")")"
export HOME="$spike/home" HERMES_HOME="$spike/hermes"
refuse_live HOME "$HOME"
refuse_live HERMES_HOME "$HERMES_HOME"
mkdir -p "$HOME" "$HERMES_HOME/plugins" "$spike/tmp"

network=(--unshare-net)
boxed() { # command...
  bwrap --ro-bind / / --dev /dev --proc /proc --bind "$spike" "$spike" --chdir "$spike" \
    "${network[@]}" --unshare-pid --die-with-parent \
    env -i PATH="$PATH" HOME="$HOME" HERMES_HOME="$HERMES_HOME" HERMES_RUNTIME_DIR="$spike/tools" TMPDIR="$spike/tmp" LANG=C.UTF-8 TERM=dumb COLUMNS=220 \
    GIT_CONFIG_GLOBAL=/dev/null GIT_AUTHOR_NAME=S GIT_AUTHOR_EMAIL=s@example.com \
    GIT_COMMITTER_NAME=S GIT_COMMITTER_EMAIL=s@example.com "$@" </dev/null 2>&1
}
show() { # command...: print the command, its output and its exit code
  local rc=0
  echo "\$ $*" | sed "s|$spike|<spike>|g"
  boxed "$@" | sed "s|$spike|<spike>|g" || rc=$?
  echo "[exit $rc]"
}
title() { printf '\n== %s\n' "$*"; }

# ---- a small plugin in a local repository ----------------------------------------------------
write_plugin() { # folder name version [line of plugin.yaml]
  mkdir -p "$1"
  printf 'name: %s\nversion: "%s"\ndescription: "Spike of issue 120."\n%s\n' "$2" "$3" "${4:-}" > "$1/plugin.yaml"
  cat > "$1/__init__.py" <<PY
import os, sys, threading

def register(ctx):
    with open(os.path.join(os.environ["HERMES_HOME"], "loads.log"), "a", encoding="utf-8") as log:
        log.write("$2 $3 thread=%s argv=%s\n" % (threading.current_thread().name, " ".join(sys.argv[1:])))
PY
}
commit() { # repository message
  boxed git -C "$1" add -A
  boxed git -C "$1" commit -q -m "$2"
}
new_repository() { # folder
  mkdir -p "$1"
  boxed git -C "$1" init -q -b main
  boxed git -C "$1" config uploadpack.allowAnySHA1InWant true
  boxed git -C "$1" config uploadpack.allowFilter true
}
files() { echo "-- files"; (cd "$HERMES_HOME/plugins/$1" 2>/dev/null && { find . -path ./.git -prune -o -type f -print | sort; ls -d .git 2>/dev/null; }) || true; }
version_of() { grep -s '^version' "$HERMES_HOME/plugins/$1/plugin.yaml" || echo "($1 has no plugin.yaml)"; }
records() { echo "-- .install-metadata.json"; sed "s|$spike|<spike>|g" "$HERMES_HOME/plugins/.install-metadata.json" 2>/dev/null || echo "(none)"; echo; }
loads() { echo "-- loads.log"; cat "$HERMES_HOME/loads.log" 2>/dev/null || echo "(none)"; }
# The check of the gateway, with the functions that the gateway calls. It has no terminal and no user.
tick() { show hermes spike-tick; }
# The commands of the folder tick-plugin: they reach what has no command in Hermes.
install_tick() {
  cp -R "$here/tick-plugin" "$HERMES_HOME/plugins/spike-tick"
  show hermes plugins enable spike-tick
}
prepare_small() {
  small="$spike/small"
  [ -d "$small" ] && return 0
  new_repository "$small"
  write_plugin "$small" spike-small 1.0
  write_plugin "$small/plugins/spike-inner" spike-inner 1.0
  commit "$small" "version 1.0"
  install_tick
  show hermes plugins install "file://$small" --enable
}

part_small() {
  title "small: install, what is on the disk, update, branch, pin"
  prepare_small
  files spike-small
  records
  show hermes plugins list --user --plain
  show hermes plugins auto-update
  first="$(git -C "$small" rev-parse HEAD)"
  title "small: a new commit on main, then the check of the gateway"
  write_plugin "$small" spike-small 2.0; commit "$small" "version 2.0"
  : > "$HERMES_HOME/loads.log"
  tick
  version_of spike-small; loads
  title "small: a commit on another branch"
  boxed git -C "$small" checkout -q -b dev
  write_plugin "$small" spike-small 3.0-dev; commit "$small" "version 3.0-dev"
  boxed git -C "$small" checkout -q main
  tick
  version_of spike-small
  title "small: the default branch is dev now"
  boxed git -C "$small" checkout -q dev
  tick
  version_of spike-small
  boxed git -C "$small" checkout -q main
  title "small: the pin"
  show hermes plugins install "file://$small" --force --ref "$first"
  version_of spike-small; records
  tick
  show hermes plugins update spike-small
  version_of spike-small
  title "small: the way back to main"
  show hermes plugins install "file://$small" --force
  version_of spike-small
  show hermes plugins remove spike-small
  show hermes plugins install "file://$small" --enable
  version_of spike-small; records
}

part_folder() {
  title "folder: a folder of a repository"
  prepare_small
  show hermes plugins install "file://$small#plugins/spike-inner" --enable
  files spike-inner
  records
  write_plugin "$small/plugins/spike-inner" spike-inner 2.0; commit "$small" "inner 2.0"
  tick
  version_of spike-inner
  show hermes plugins update spike-inner
  version_of spike-inner
}

part_widen() {
  title "widen: a new version that declares more"
  prepare_small
  write_plugin "$small" spike-small 4.0 'provides_hooks: [pre_tool_call]'; commit "$small" "a hook"
  tick
  version_of spike-small
  write_plugin "$small" spike-small 4.1 'capabilities: [tools.override]'; commit "$small" "a capability"
  tick
  version_of spike-small
}

part_idle() {
  title "idle: an idle task of the new version, after the check of the gateway"
  prepare_small
  write_plugin "$small" spike-small 2.5
  cat >> "$small/__init__.py" <<'PY'
    def apply(run):
        from hermes_constants import get_hermes_home
        print("idle task: thread=%s home=%s file=%s" % (threading.current_thread().name, get_hermes_home(), __file__))
        return "done"
    ctx.register_idle_task("apply", apply, interval_hours=1, min_idle_hours=0, first_run="immediate")
PY
  commit "$small" "an idle task"
  tick
  show hermes spike-idle
  show hermes spike-idle
  show hermes plugins idle-tasks
}

part_broken() {
  title "broken: the scan refuses (a program file: caution; a link that leaves the folder: dangerous)"
  prepare_small
  write_plugin "$small" spike-small 5.0
  echo x > "$small/tool.exe"; commit "$small" "a program file"
  tick
  version_of spike-small
  rm "$small/tool.exe"; ln -s /etc/hostname "$small/outside"; commit "$small" "a link"
  tick
  version_of spike-small
  rm "$small/outside"
  title "broken: the code of the new version fails"
  echo 'raise RuntimeError("spike: this version does not load")' >> "$small/__init__.py"; commit "$small" "code that fails"
  tick
  version_of spike-small
  show hermes plugins list --user --plain
  show hermes plugins doctor spike-small
  title "broken: register() needs more than 10 seconds"
  write_plugin "$small" spike-small 6.0
  printf '    import time\n    time.sleep(12)\n    open(os.path.join(os.environ["HERMES_HOME"], "slow.log"), "w").close()\n' >> "$small/__init__.py"
  commit "$small" "slow code"
  tick
  version_of spike-small
  echo "-- slow.log: $(ls "$HERMES_HOME/slow.log" 2>/dev/null || echo "(none)")"
  echo "-- log of Hermes"; grep -hE "WARNING|ERROR" "$HERMES_HOME"/logs/*.log 2>/dev/null | grep -E "spike-small" | sed "s|$spike|<spike>|g" | cut -c1-300 | sort -u || true
  title "broken: the network fails"
  mv "$small" "$small.away"
  tick
  version_of spike-small
  mv "$small.away" "$small"
  title "broken: the history of main is rewritten"
  boxed git -C "$small" commit -q --amend -m "another history"
  tick
  version_of spike-small
  echo "-- plugins"; ls -A "$HERMES_HOME/plugins"
}

part_adopt() {
  title "adopt: a folder without Git that is there already"
  prepare_small
  new_repository "$spike/placed"
  write_plugin "$spike/placed" spike-placed 1.0; commit "$spike/placed" "version 1.0"
  write_plugin "$HERMES_HOME/plugins/spike-placed" spike-placed 0.9
  echo mine > "$HERMES_HOME/plugins/spike-placed/own-file.txt"
  show hermes plugins enable spike-placed
  show hermes plugins adopt spike-placed
  show hermes plugins install "file://$spike/placed"
  show hermes plugins install "file://$spike/placed" --force
  version_of spike-placed
  files spike-placed
  records
  show hermes plugins list --user --plain
}

part_repository() {
  title "repository: the scan of the commit that is checked out"
  prepare_small
  local copy="$spike/issue-flow" checkout="$HERMES_HOME/plugins/issue-flow" verdict rel place old=0
  boxed git clone -q --no-hardlinks "$root" "$copy"
  boxed git -C "$copy" checkout -q -B main
  boxed git -C "$copy" config uploadpack.allowFilter true
  echo "commit $(git -C "$copy" rev-parse HEAD), $(git -C "$copy" ls-files | wc -l) files"
  show hermes spike-scan "$copy" | tee "$spike/scan.txt"
  # No verdict at all, for example after an error of the scan, is not `safe` either.
  verdict="$(sed -nE 's/^plugin-guard-[^ ]+: ([a-z]+), .*$/\1/p' "$spike/scan.txt")"
  if [ "$verdict" != safe ]; then
    echo "run.sh: the verdict of the scan is ${verdict:-missing}, not safe. Do not promote this commit into main." >&2
    exit 1
  fi
  title "repository: the first install"
  show hermes plugins install "file://$copy" --enable
  # Of its output, the end says enough. The file has all of it.
  show bash "$checkout/install.sh" --all --create-profiles | tee "$spike/install.txt" | grep -E '^(\$|\[exit|issue-flow |install\.sh: )|issue-flow-channels'
  # Hermes finds the plugin of the PM profile at the place where install.sh put it (contract 12.85).
  show hermes -p if-pm plugins list --user --plain
  title "repository: a new commit that changes one line of five files, then the update check"
  # Each row: the file of the repository, and its place in the home.
  local files=(
    skills/issue-flow-worker/SKILL.md profiles/if-worker/skills/issue-flow-worker/SKILL.md
    hooks/readonly-guard.py profiles/if-checker/hooks/readonly-guard.py
    skills/issue-flow-pm/scripts/cards.py profiles/if-pm/skills/issue-flow-pm/scripts/cards.py
    scripts/projects.py issue-flow/projects.py
    plugins/issue-flow-projects/dashboard/plugin_api.py plugins/issue-flow-projects/dashboard/plugin_api.py
  )
  set -- "${files[@]}"
  while [ $# -gt 0 ]; do printf '\n# The next version.\n' >> "$copy/$1"; shift 2; done
  commit "$copy" "the next version"
  echo "commit $(git -C "$copy" rev-parse HEAD)"
  tick
  title "repository: one poll of the idle tasks"
  show hermes spike-idle
  echo "-- log of Hermes"
  { grep -hE " hermes_plugins\.issue_flow: |plugin idle task plugin=issue-flow " "$HERMES_HOME"/logs/agent.log 2>/dev/null || echo "(none)"; } | sed "s|$spike|<spike>|g"
  show python3 "$checkout/scripts/projects.py" --hermes-home "$HERMES_HOME" version
  title "repository: the five files in the home"
  set -- "${files[@]}"
  while [ $# -gt 0 ]; do
    rel="$1" place="$2"; shift 2
    if cmp -s "$copy/$rel" "$HERMES_HOME/$place"; then echo "new: $place"; else echo "not new: $place"; old=1; fi
  done
  if [ "$old" = 1 ]; then
    echo "run.sh: a file in the home is not the one of the new commit. Do not promote this commit into main." >&2
    exit 1
  fi
}

part_channels() {
  title "channels: the plugin for the Discord channels, placed by install.sh of the commit that is checked out"
  local source="$spike/channels-source"
  boxed git clone -q --no-hardlinks "$root" "$source"
  echo "commit $(git -C "$source" rev-parse HEAD)"
  install() { # arguments of install.sh: print the lines on this plugin, the last line and the exit code
    show bash "$source/install.sh" "$@" | grep -E '^(\$|\[exit|issue-flow |install\.sh: )|issue-flow-channels'
  }
  state() { show hermes -p if-pm plugins list --user --plain; }
  install --all --create-profiles
  state
  title "channels: enabled"
  show hermes -p if-pm plugins enable issue-flow-channels
  state
  printf '\n# The next version.\n' >> "$source/plugins/issue-flow-channels/__init__.py"
  install --all
  title "channels: disabled by the operator"
  show hermes -p if-pm plugins disable issue-flow-channels
  state
  install --all
  title "channels: --all --uninstall of the enabled plugin, then the command that it names"
  show hermes -p if-pm plugins enable issue-flow-channels
  install --all --uninstall
  show hermes -p if-pm plugins disable issue-flow-channels
}

echo "folder: $spike"
# Hermes prepares its Python packages for a new home, and downloads them. Only this call has a network.
network=()
title "preparation: the Python packages of Hermes for the new home"
show hermes plugins list --user --plain
network=(--unshare-net)
[ $# -gt 0 ] || set -- small folder idle widen broken adopt repository channels
for part in "$@"; do "part_$part"; done
