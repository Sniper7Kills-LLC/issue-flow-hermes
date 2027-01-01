#!/usr/bin/env bash
# Show what the gateway of Hermes does with the Discord channels of a project (issue #152, contract 12.76).
#
# Usage: TMPDIR=<folder outside /home/hermes> bash spikes/project-channels/run.sh [part ...]
# Parts: settings, plugin, project, routes, reload. Without a part, all of them run.
# The part `isolation` runs only when it is named: each plugin of the product with both values of `plugins.isolation`
# (contract 12.198).
#
# HERMES_HOME of the calling shell can be a live profile. So the script makes a new folder below TMPDIR,
# puts HOME and HERMES_HOME into it, and refuses a folder below /home/hermes. The run has an empty
# environment and no network: only the loopback of its own network namespace, where the fake Discord and
# the fake model listen. The rest of the machine is read-only (bwrap). The profiles, the settings, the tokens and the
# databases of the live home are hidden. The folder stays, so that the result can be read after the run.
#
# HERMES_SOURCE names the checkout of Hermes. HERMES_PYTHON names the Python that has its packages.
set -euo pipefail

live=/home/hermes
here="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
plugin="$(cd "$here/../../plugins/issue-flow-channels" && pwd)"     # the plugin of the product makes the threads (12.79) and files the chats (12.83)
projects="$(cd "$here/../../plugins/issue-flow-projects" && pwd)"   # the plugin of the product sets the routes (12.180) and loads changed code (12.181)

# The real path counts: a link can lead into the live folder.
refuse_live() { # name path
  local real
  real="$(realpath -m -- "$2")"
  case "$real/" in
    "$live"/*)
      echo "run.sh: $1 would be below $live: $real. Hermes did not run. Set TMPDIR to a folder outside $live." >&2
      exit 1 ;;
  esac
}

base="${TMPDIR:-/tmp}"
refuse_live HOME "$base/project-channels/home"
refuse_live HERMES_HOME "$base/project-channels/home/.hermes"
command -v bwrap >/dev/null || { echo "run.sh: bwrap is not on PATH. Hermes did not run." >&2; exit 1; }

source="${HERMES_SOURCE:-$live/.hermes/hermes-agent}"
python="${HERMES_PYTHON:-}"
if [ -z "$python" ]; then
  for found in "$live"/.hermes/installs/*/environments/*/venv; do
    if compgen -G "$found/lib/python3*/site-packages/discord" >/dev/null; then python="$found/bin/python"; fi
  done
fi
[ -x "$python" ] || { echo "run.sh: no Python with discord.py was found. Set HERMES_PYTHON. Hermes did not run." >&2; exit 1; }

spike="$(realpath -- "$(mktemp -d "$base/project-channels.XXXXXX")")"
refuse_live HOME "$spike/home"
refuse_live HERMES_HOME "$spike/home/.hermes"
mkdir -p "$spike/home/.hermes" "$spike/tmp" "$spike/tools"

hide=()
for path in "$live"/.hermes/{config.yaml,.env,auth.json} "$live"/.hermes/*.db*; do
  [ ! -f "$path" ] || hide+=(--ro-bind /dev/null "$path")
done
[ ! -d "$live/.hermes/profiles" ] || hide+=(--tmpfs "$live/.hermes/profiles")

echo "folder: $spike"
[ $# -gt 0 ] || set -- settings plugin project routes reload
# The gateway puts its control socket into /tmp, so the run has a /tmp of its own.
bwrap --ro-bind / / --dev /dev --proc /proc --tmpfs /tmp --ro-bind "$here" "$here" --ro-bind "$plugin" "$plugin" \
  --ro-bind "$projects" "$projects" \
  "${hide[@]}" --bind "$spike" "$spike" --chdir "$spike" \
  --unshare-net --unshare-pid --die-with-parent \
  env -i PATH="$(dirname "$python"):/usr/bin:/bin" HOME="$spike/home" HERMES_HOME="$spike/home/.hermes" \
  HERMES_RUNTIME_DIR="$spike/tools" TMPDIR="$spike/tmp" LANG=C.UTF-8 TERM=dumb PYTHONPATH="$source" \
  PYTHONDONTWRITEBYTECODE=1 "$python" "$here/probe.py" "$spike" "$@" </dev/null 2>&1 | sed "s|$spike|<spike>|g"
