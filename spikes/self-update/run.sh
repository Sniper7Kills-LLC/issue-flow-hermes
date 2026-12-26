#!/usr/bin/env bash
# Show what `hermes plugins` does with an install that comes from Git (issue #120, contract 12.63).
#
# Usage: TMPDIR=<folder outside /home/hermes> bash spikes/self-update/run.sh [part ...]
# Parts: small, folder, idle, widen, broken, adopt, repository. Without a part, all of them run.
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
  title "repository: this repository as a plugin, as it is"
  prepare_small
  local copy="$spike/issue-flow" row where
  boxed git clone -q --no-hardlinks "$root" "$copy"
  boxed git -C "$copy" checkout -q -B main
  boxed git -C "$copy" config uploadpack.allowFilter true
  echo "commit $(git -C "$copy" rev-parse HEAD), $(git -C "$copy" ls-files | wc -l) files"
  show hermes plugins install "file://$copy" --force --no-enable | grep -vE "^ +(MEDIUM|LOW) "
  show hermes spike-scan "$copy" | tee "$spike/scan.txt"
  for row in hooks scripts skills/issue-flow-pm/scripts plugins/issue-flow-projects plugins/issue-flow-oversight; do
    show hermes spike-scan "$copy/$row"
  done
  title "repository: only a folder"
  show hermes plugins install "file://$copy#plugins/issue-flow-projects" --force --no-enable
  show hermes plugins install "file://$copy#plugins/issue-flow-oversight" --force --no-enable
  ls -A "$HERMES_HOME/plugins"
  # Only in the copy: what is left when the lines of the findings are not there, and a plugin.yaml is.
  title "repository: a plugin.yaml at the top, and without the lines that the scan refuses"
  grep -oE '^(critical|high) [^ ]+ .*:[0-9]+$' "$spike/scan.txt" | sed -E 's/^[^ ]+ [^ ]+ //' | sort -u -t: -k1,1 -k2,2nr | while read -r where; do
    echo "without $where"; sed -i "${where##*:}d" "$copy/${where%:*}"
  done
  write_plugin "$copy" issue-flow 0.1
  commit "$copy" "a plugin at the top"
  show hermes spike-scan "$copy"
  show hermes plugins install "file://$copy" --enable
  show hermes plugins list --user --plain
  echo "from the top: $(cd "$HERMES_HOME/plugins/issue-flow" && ls -d .git install.sh plugins/issue-flow-projects skills | tr '\n' ' ')"
  write_plugin "$copy" issue-flow 0.2; commit "$copy" "the next version"
  tick
  version_of issue-flow
}

echo "folder: $spike"
# Hermes prepares its Python packages for a new home, and downloads them. Only this call has a network.
network=()
title "preparation: the Python packages of Hermes for the new home"
show hermes plugins list --user --plain
network=(--unshare-net)
[ $# -gt 0 ] || set -- small folder idle widen broken adopt repository
for part in "$@"; do "part_$part"; done
