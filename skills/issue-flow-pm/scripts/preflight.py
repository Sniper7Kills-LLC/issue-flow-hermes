#!/usr/bin/env python3
"""Preflight script: hand the issue-flow PM its mechanical preflight in one call.

    python3 <skill dir>/scripts/preflight.py [--project DIR]

Hermes has no SessionStart hook for this, so the PM runs the script itself as the first
step of Phase 0 and reads stdout. It takes no stdin and prints the digest as plain text,
then exits 0. This script is an exception to the one-JSON-line rule of
docs/phase2-contract.md section 1: its output is the digest text, not a JSON object.
`--project` (default `.`) is the working directory for every git and forge call.
`ISSUE_FLOW_GH_BIN` and `ISSUE_FLOW_TEA_BIN` name the executables (default `gh`, `tea`).
Phase 0 of the issue-flow skill opens with a
dozen steps, and several are pure bookkeeping — detect the remote, fetch it, list the
live integration branches, list worktrees from an earlier session, compare the labels against the
standard set, list what is parked. Re-deriving those with tool calls costs inference
every session; a script costs CPU once, before the first turn. The fetch it runs is also
the mechanical fix for the stale-ref failure class the skill documents (a locate pass
reading a checkout one merge behind the remote).

Scope, deliberately narrow:

* **Silent everywhere except an issue-flow project.** The script emits nothing unless the
  repository root carries a committed `.issue-flow.json` — the file the run
  configuration writes. Every other repo pays one stat call.
* **One line for a project of another machine.** When `.issue-flow.hermes.local.json` names
  an `owner` other than `local`, the script prints only that fact. It fetches nothing and
  asks the forge nothing (contract 12.51).
* **The toolchains.** A line names each tool of this machine that differs from the pin of a
  tracked file, because a green local test then does not prove the one of CI (contract 12.151).
* **Read-only, plus one `git fetch --prune`.** Nothing is created, labeled, or pushed.
  Label *creation* stays in Phase 0 where the PM can act on it; the script only reports
  what is missing.
* **Forge queries are best-effort and GitHub-only for now.** They run through `gh` and
  are skipped — with a note saying so — when the CLI is absent, unauthenticated, or
  slow. Gitea sessions get the git-side digest and run their own `tea` queries in
  Phase 0.
* **Fail open.** Any error or timeout exits 0, silently or with
  whatever partial digest was gathered. A convenience script must never be the reason a
  session cannot start.

`ISSUE_FLOW_PREFLIGHT=off` disables it (read from the environment).
"""

import json
import os
import argparse
import re
import shutil
import subprocess
import sys

# Keep in sync with the bootstrap block in
# skills/issue-flow-pm/references/labels.md — tests/test_preflight.py asserts this.
STANDARD_LABELS = (
    "status:ready",
    "status:in-progress",
    "status:in-review",
    "status:batched",
    "status:deploying",
    "status:deploy-failed",
    "status:awaiting-review",
    "status:blocked",
    "status:needs-feedback",
    "type:epic",
    "type:batch",
    "type:hotfix",
    "type:spec-update",
    "review:finding",
    "flow:status",
    "priority:high",
    "priority:low",
)

PARKED_LABELS = ("status:awaiting-review", "status:deploy-failed", "flow:status")

FETCH_TIMEOUT = 20
FORGE_TIMEOUT = 10
LIST_CAP = 10

VERSION = r"[0-9]+(?:\.[0-9]+)*"
PIN_FILES = {"go.mod": "go", ".nvmrc": "node", ".node-version": "node", ".python-version": "python3"}
# The order of the tools is the order of the entries in the digest.
VERSION_COMMANDS = {
    "go": (["version"], rf"\bgo({VERSION})"),
    "node": (["--version"], rf"\bv({VERSION})"),
    "python3": (["--version"], rf"\bPython ({VERSION})"),
}


# The version of this port (the `version` of the issue-flow-pm skill), not the upstream
# plugin version. `.issue-flow.hermes.json` records it as `pluginVersion`.
PLUGIN_VERSION = "0.1.0"


def gh_bin():
    return os.environ.get("ISSUE_FLOW_GH_BIN") or "gh"


def tea_bin():
    return os.environ.get("ISSUE_FLOW_TEA_BIN") or "tea"


def off():
    setting = os.environ.get("ISSUE_FLOW_PREFLIGHT", "").strip().lower()
    return setting in {"off", "0", "false", "no"}


def run(cmd, cwd, timeout=5, env=None):
    """Command stdout, or None on any failure — the script never raises over a tool."""
    try:
        result = subprocess.run(
            cmd, cwd=cwd, capture_output=True, text=True, timeout=timeout, env=env
        )
    except Exception:
        return None
    if result.returncode != 0:
        return None
    return result.stdout


def repo_root(cwd):
    out = run(["git", "rev-parse", "--show-toplevel"], cwd)
    return out.strip() if out else None


def detect_remote(root):
    out = run(["git", "remote"], root)
    if not out:
        return None
    remotes = out.split()
    return "origin" if "origin" in remotes else (remotes[0] if remotes else None)


def default_branch(root, remote):
    out = run(["git", "symbolic-ref", "--short", f"refs/remotes/{remote}/HEAD"], root)
    if out:
        return out.strip().removeprefix(f"{remote}/")
    # No refs/remotes/<remote>/HEAD: only `git clone` (or `git remote set-head`) writes it,
    # not `git remote add` plus fetch. Ask the remote; any failure leaves the branch unknown.
    out = run(["git", "ls-remote", "--symref", remote, "HEAD"], root, FETCH_TIMEOUT)
    for line in (out or "").splitlines():
        parts = line.split()  # "ref: refs/heads/<branch>\tHEAD"
        if len(parts) == 3 and parts[0] == "ref:" and parts[2] == "HEAD" \
                and parts[1].startswith("refs/heads/"):
            return parts[1].removeprefix("refs/heads/")
    return None


def remote_branches(root, remote, patterns):
    args = ["git", "branch", "-r", "--format=%(refname:short)", "--list"]
    args += [f"{remote}/{p}" for p in patterns]
    out = run(args, root)
    return [line.strip() for line in out.splitlines() if line.strip()] if out else []


def leftover_worktrees(root):
    """Worktrees on issue/* or worktree-agent-* branches — a previous session's."""
    out = run(["git", "worktree", "list", "--porcelain"], root)
    if not out:
        return []
    leftovers, path = [], None
    for line in out.splitlines():
        if line.startswith("worktree "):
            path = line[len("worktree "):]
        elif line.startswith("branch "):
            branch = line[len("branch "):].removeprefix("refs/heads/")
            if branch.startswith("issue/") or branch.startswith("worktree-agent-"):
                leftovers.append(f"{path} ({branch})")
    return leftovers


def pin_of(path, name):
    """Return the version that the file at `path` pins, or None when it names none."""
    try:
        with open(path, encoding="utf-8") as handle:
            lines = handle.read().splitlines()
    except (OSError, UnicodeError):
        return None
    if name == "go.mod":
        words = [line.split() for line in lines]
        found = {w[0]: w[1] for w in words if len(w) > 1}
        toolchain = found.get("toolchain", "")
        pin = toolchain[2:] if toolchain.startswith("go") else found.get("go", "")
    else:
        pin = lines[0].strip() if lines else ""
        if name != ".python-version":
            pin = pin.removeprefix("v")
    return pin if re.fullmatch(VERSION, pin) else None


def machine_version(tool, root):
    """Return the version of `tool` on this machine, or None when the command gives none."""
    args, pattern = VERSION_COMMANDS[tool]
    # Without `local`, go answers for the version that go.mod names, and not for its own.
    env = dict(os.environ, GOTOOLCHAIN="local") if tool == "go" else None
    found = re.search(pattern, run([tool] + args, root, env=env) or "")
    return found.group(1) if found else None


def differs(tool, version, pin):
    """Tell whether a test with `version` of `tool` can differ from one with `pin`."""
    have = [int(part) for part in version.split(".")]
    want = [int(part) for part in pin.split(".")]
    if have[:len(want)] == want:
        return False
    # An older Go gets the pinned version by itself.
    return tool != "go" or have > want


def toolchain_line(root):
    """Return the line on the toolchains that differ from their pins, or None."""
    pins = {tool: {} for tool in VERSION_COMMANDS}  # tool -> pin -> path of the first file
    for path in (run(["git", "ls-files", "-z"], root) or "").split("\0"):
        name = os.path.basename(path)
        # A file below these folders is test data or a copy of another project (contract 12.159).
        if name not in PIN_FILES or {"testdata", "vendor"} & set(path.split("/")[:-1]):
            continue
        pin = pin_of(os.path.join(root, path), name)
        if pin:
            pins[PIN_FILES[name]].setdefault(pin, path)
    entries = []
    for tool, found in pins.items():
        if not found:
            continue
        missing = shutil.which(tool) is None
        version = None if missing else machine_version(tool, root)
        for pin, path in found.items():
            if missing:
                entries.append(f"{tool} is not installed ({path}: {pin})")
            elif version and differs(tool, version, pin):
                entries.append(f"{tool} {version} ({path}: {pin})")
    if not entries:
        return None
    return "- toolchains that differ from the pins: " + "; ".join(entries[:LIST_CAP])


def spec_branch_model(root):
    spec = os.path.join(root, "docs", "specs", "spec.md")
    try:
        with open(spec, encoding="utf-8") as handle:
            head = handle.read(4096)
    except OSError:
        return None
    if not head.startswith("---"):
        return None
    for line in head.split("\n---", 1)[0].splitlines():
        if line.strip().startswith("branch_model:"):
            return line.split(":", 1)[1].strip() or None
    return None


def plugin_version():
    """The version of this port."""
    return PLUGIN_VERSION


def version_line(root):
    """Report plugin-version drift: the project's Hermes config remembers which version
    last ran it (`pluginVersion` in `.issue-flow.hermes.json`; read-only here)."""
    current = plugin_version()
    if not current:
        return None
    path = os.path.join(root, ".issue-flow.hermes.json")
    try:
        with open(path, encoding="utf-8") as handle:
            hermes_config = json.load(handle)
        last = hermes_config.get("pluginVersion") if isinstance(hermes_config, dict) else None
    except (OSError, json.JSONDecodeError):
        last = None
    if not isinstance(last, str) or not last:
        return (
            f"- plugin version: {current} (no pluginVersion recorded in "
            ".issue-flow.hermes.json — first run, or a pre-tracking config; step 11 stamps it)"
        )
    if last == current:
        return f"- plugin version: {current} (matches the last run)"
    return (
        f"- plugin version: {current}, project last ran {last} — the plugin changed "
        "since this project's previous session. In step 11, walk the config against "
        "the current option tables: ask about any field the saved file lacks instead "
        "of silently defaulting it, then stamp the new version."
    )


def gh_json(root, args):
    out = run([gh_bin()] + args, root, timeout=FORGE_TIMEOUT)
    if out is None:
        return None
    try:
        return json.loads(out)
    except json.JSONDecodeError:
        return None


def forge_lines(root, config):
    """Best-effort tracker facts via gh. Returns display lines; says when skipped."""
    forge_type = (config.get("forge") or {}).get("type", "github")
    if forge_type != "github":
        return [f"- forge queries: skipped (forge is {forge_type} — run them in Phase 0)"]

    lines = []
    labels = gh_json(root, ["label", "list", "--limit", "200", "--json", "name"])
    if labels is None:
        return ["- forge queries: skipped (gh missing, unauthenticated, or slow — run them in Phase 0)"]
    have = {entry.get("name") for entry in labels}
    missing = [name for name in STANDARD_LABELS if name not in have]
    lines.append(
        "- missing standard labels: " + (", ".join(missing) if missing else "none")
    )

    prs = gh_json(
        root,
        ["pr", "list", "--state", "open", "--limit", "50",
         "--json", "number,title,isDraft,headRefName,baseRefName"],
    )
    if prs is not None:
        if prs:
            shown = [
                "#{number} {draft}{head} → {base}".format(
                    number=p.get("number"),
                    draft="(draft) " if p.get("isDraft") else "",
                    head=p.get("headRefName"),
                    base=p.get("baseRefName"),
                )
                for p in prs[:LIST_CAP]
            ]
            extra = f" (+{len(prs) - LIST_CAP} more)" if len(prs) > LIST_CAP else ""
            lines.append("- open PRs: " + "; ".join(shown) + extra)
        else:
            lines.append("- open PRs: none")

    issues = gh_json(
        root,
        ["issue", "list", "--state", "open", "--limit", "100",
         "--json", "number,title,labels"],
    )
    if issues is not None:
        parked = []
        for issue in issues:
            names = {label.get("name") for label in issue.get("labels", [])}
            hits = names.intersection(PARKED_LABELS)
            if hits:
                parked.append(f"#{issue.get('number')} [{', '.join(sorted(hits))}]")
        lines.append(
            "- parked/status issues: " + ("; ".join(parked[:LIST_CAP]) if parked else "none")
        )
    return lines


def other_owner(root):
    """Return the machine that owns the project when it is not this one, else None (contract 12.51)."""
    try:
        with open(os.path.join(root, ".issue-flow.hermes.local.json"), encoding="utf-8") as handle:
            owner = json.load(handle).get("owner")
    except (OSError, ValueError, AttributeError):  # no file, or one that names no owner
        return None
    return owner if owner and owner != "local" else None


def digest(cwd):
    root = repo_root(cwd)
    if not root:
        return None
    owner = other_owner(root)
    if owner:
        return (f"issue-flow preflight: this project runs on machine {owner!r}. "
                "Do no work here: no label, no comment, no card.")
    config_path = os.path.join(root, ".issue-flow.json")
    if not os.path.isfile(config_path):
        return None
    try:
        with open(config_path, encoding="utf-8") as handle:
            config = json.load(handle)
        if not isinstance(config, dict):
            config = {}
    except Exception:
        config = {}

    lines = ["issue-flow preflight (mechanical facts, gathered by the SessionStart hook):"]

    drift = version_line(root)
    if drift:
        lines.append(drift)

    remote = detect_remote(root)
    if remote:
        fetched = run(["git", "fetch", remote, "--prune", "--quiet"], root, FETCH_TIMEOUT)
        state = "fetched, refs current" if fetched is not None else "fetch FAILED — refs may be stale"
        lines.append(f"- remote: {remote} ({state})")
        branch = default_branch(root, remote)
        dev = bool(remote_branches(root, remote, ["dev", "develop", "development"]))
        model = spec_branch_model(root)
        lines.append(
            "- default branch: {d}; dev branch: {dev}; spec branch_model: {m}".format(
                d=branch or "unknown", dev="present" if dev else "absent", m=model or "none"
            )
        )
        integration = remote_branches(root, remote, ["epic/*", "batch/*"])
        lines.append(
            "- live integration branches: " + (", ".join(integration) if integration else "none")
        )
    else:
        lines.append("- remote: none detected (no fetch run)")

    leftovers = leftover_worktrees(root)
    # Not "leftovers": a parked issue's tree is kept on purpose (SKILL.md Phase 0
    # step 12), and only the tracker knows which issues are parked.
    lines.append(
        "- worktrees from an earlier session: "
        + (
            "; ".join(leftovers)
            + " — check each issue's status before removing: a parked issue's tree"
            " is kept on purpose (SKILL.md Phase 0 step 12)"
            if leftovers
            else "none"
        )
    )
    toolchains = toolchain_line(root)
    if toolchains:
        lines.append(toolchains)
    lines.extend(forge_lines(root, config))
    lines.append(
        "(read-only snapshot — verify anything surprising; the judgment steps of "
        "Phase 0 are still yours)"
    )
    return "\n".join(lines)


def main(argv=None):
    parser = argparse.ArgumentParser(description="issue-flow preflight digest")
    parser.add_argument("--project", default=".", help="project directory (default .)")
    args = parser.parse_args(argv)
    if off():
        return 0
    try:
        context = digest(os.path.abspath(args.project))
    except Exception:  # fail open — see the module docstring
        return 0
    if context:
        sys.stdout.write(context + "\n")
    return 0


if __name__ == "__main__":
    sys.exit(main())
