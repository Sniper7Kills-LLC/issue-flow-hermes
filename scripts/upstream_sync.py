#!/usr/bin/env python3
"""Check the port against `upstream.lock` and move the lock to a new upstream tag.

Adapted from the Codex port's `scripts/upstream_sync.py` (MIT).

`--check` needs no network. It compares each `verbatim` file with the lock, fails when a
`patched` or `rewritten` entry names a file that does not exist, and fails and names
each tracked file (`git ls-files`) that has no lock entry. The lock file needs no entry
of its own. `deferred` and `new` entries are ignored.
`--register-new` appends one `new` entry for each tracked file that has no entry.
`--to <tag>` copies `verbatim` files and updates the lock after it writes
`sync-report.md`. With `--report-only` it writes the report and changes nothing else.

The lock records one `[[file]]` table per path. `mode` is one of `verbatim`, `patched`,
`rewritten`, `deferred`, `dropped`, or `new`. `path` is the path in this repository.
Every entry with an upstream source has `upstream_path`, the path in the upstream
repository, and `upstream_sha256`. A `deferred` entry is a file that a later step ports;
its `path` is the planned path and the file need not exist. A `new` entry has an empty
`upstream_sha256` and no `upstream_path`.
"""

import argparse
import difflib
import hashlib
import json
import subprocess
import sys
import tempfile
import tomllib
from pathlib import Path

UPSTREAM_REPOSITORY = "https://github.com/Sniper7Kills-LLC/claude-plugins"
# Upstream files that the port tracks. A new upstream file under one of these is reported.
PORTED_PREFIXES = ("issue-flow/",)
PORTED_FILES = ("evals/rule-inventory.json", "scripts/rule-coverage.py")
ROOT = Path(__file__).resolve().parent.parent
LOCK = "upstream.lock"
# Modes whose upstream changes the sync report shows as a diff.
REPORTED_MODES = {"patched", "rewritten", "deferred", "dropped"}


class SyncError(Exception):
    """A failure that `main` reports as one line on stderr."""


def sha256(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def toml_string(value):
    # A JSON string with unescaped non-ASCII text is a valid TOML basic string.
    return json.dumps(value, ensure_ascii=False)


def serialize_lock(repository, tag, commit, entries):
    """Return the TOML text of a lock. Each entry has path, mode, upstream_sha256, notes."""
    lines = [f"repository = {toml_string(repository)}",
             f"tag = {toml_string(tag)}",
             f"commit = {toml_string(commit)}"]
    for entry in entries:
        lines += ["", "[[file]]"]
        lines += [f"{key} = {toml_string(entry[key])}"
                  for key in ("path", "mode", "upstream_sha256", "notes", "upstream_path")
                  if key in entry]
    return "\n".join(lines) + "\n"


def read_lock(root):
    with (root / LOCK).open("rb") as handle:
        return tomllib.load(handle)


def tracked_files(root):
    result = subprocess.run(["git", "-C", str(root), "ls-files"], capture_output=True, text=True)
    if result.returncode:
        raise SyncError(result.stderr.strip() or "git ls-files failed")
    return result.stdout.splitlines()


def cmd_check(root):
    lock = read_lock(root)
    bad = [e["path"] for e in lock["file"]
           if e["mode"] == "verbatim"
           and (not (root / e["path"]).is_file() or sha256(root / e["path"]) != e["upstream_sha256"])]
    if bad:
        raise SyncError("verbatim file differs from the lock: " + ", ".join(bad))
    missing = [e["path"] for e in lock["file"]
               if e["mode"] in {"patched", "rewritten"} and not (root / e["path"]).is_file()]
    if missing:
        raise SyncError("ported file is missing: " + ", ".join(missing))
    locked = {e["path"] for e in lock["file"]} | {LOCK}
    unlocked = [path for path in tracked_files(root) if path not in locked]
    if unlocked:
        raise SyncError("tracked file has no lock entry: " + ", ".join(unlocked))


def cmd_register_new(root):
    lock = read_lock(root)
    entries = list(lock["file"])
    locked = {e["path"] for e in entries} | {LOCK}
    for path in sorted(set(tracked_files(root)) - locked):
        entries.append({"path": path, "mode": "new", "upstream_sha256": "",
                        "notes": "Port-only file."})
    (root / LOCK).write_text(serialize_lock(lock["repository"], lock["tag"], lock["commit"],
                                            entries), encoding="utf-8")


def git_output(args, cwd=None):
    result = subprocess.run(["git", *args], cwd=cwd, capture_output=True, text=True)
    if result.returncode:
        raise SyncError(result.stderr.strip() or "git command failed")
    return result.stdout.strip()


def upstream_files(repository, commit):
    """Return {path: git mode} for every path of the upstream tree at `commit`."""
    listing = git_output(["ls-tree", "-r", commit], cwd=repository)
    files = {}
    for line in listing.splitlines():
        info, path = line.split("\t", 1)
        files[path] = info.split()[0]
    return files


def source_bytes(repository, commit, path):
    result = subprocess.run(["git", "show", f"{commit}:{path}"], cwd=repository,
                            capture_output=True)
    if result.returncode:
        raise SyncError(f"cannot read {path} at {commit}")
    return result.stdout


def source_text(repository, commit, path):
    return source_bytes(repository, commit, path).decode(
        "utf-8", errors="replace").splitlines(keepends=True)


def is_ported_source(path):
    return path.startswith(PORTED_PREFIXES) or path in PORTED_FILES


def sync_report(repository, old_commit, new_commit, old_paths, new_paths, entries):
    modes = {e["upstream_path"]: e["mode"] for e in entries if "upstream_path" in e}
    lines = [f"# Upstream sync: {new_commit}", "", "## Changes to ported files", ""]
    changed = []
    for path in sorted(old_paths & new_paths & modes.keys()):
        if modes[path] not in REPORTED_MODES:
            continue
        old = source_text(repository, old_commit, path)
        new = source_text(repository, new_commit, path)
        if old == new:
            continue
        changed.append(path)
        lines += [f"### `{path}` ({modes[path]})", "", "```diff"]
        lines.extend(difflib.unified_diff(old, new, fromfile=f"a/{path}", tofile=f"b/{path}"))
        lines += ["```", ""]
    if not changed:
        lines.append("No changes.")
    added = sorted(path for path in (new_paths - old_paths) - modes.keys()
                   if is_ported_source(path))
    deleted = sorted(path for path in old_paths - new_paths
                     if is_ported_source(path) or path in modes)
    lines += ["", "## New upstream files without lock entries", ""]
    lines.extend(f"- `{path}`" for path in added)
    if not added:
        lines.append("None.")
    lines += ["", "## Deleted upstream files", ""]
    lines.extend(f"- `{path}`" for path in deleted)
    if not deleted:
        lines.append("None.")
    return "\n".join(lines).rstrip() + "\n"


def cmd_sync(root, repository, tag, report_only):
    status = git_output(["-C", str(root), "status", "--porcelain", "--untracked-files=all"])
    if status:
        raise SyncError("working tree has uncommitted changes")
    lock = read_lock(root)
    with tempfile.TemporaryDirectory() as tmp:
        clone = Path(tmp) / "upstream"
        clone_result = subprocess.run(["git", "clone", "--quiet", "--", repository, str(clone)],
                                      capture_output=True, text=True)
        if clone_result.returncode:
            raise SyncError(f"cannot fetch upstream repository {repository}: "
                            f"{clone_result.stderr.strip()}")
        new_commit = git_output(["rev-parse", f"refs/tags/{tag}^{{commit}}"], cwd=clone)
        old_commit = lock["commit"]
        old_files = upstream_files(clone, old_commit)
        new_files = upstream_files(clone, new_commit)
        entries = lock["file"]
        report = sync_report(clone, old_commit, new_commit, set(old_files), set(new_files),
                             entries)
        updated_entries = []
        for entry in entries:
            updated = dict(entry)
            location = entry.get("upstream_path")
            if location in new_files:
                content = source_bytes(clone, new_commit, location)
                updated["upstream_sha256"] = hashlib.sha256(content).hexdigest()
                if entry["mode"] == "verbatim" and not report_only:
                    target = root / entry["path"]
                    target.parent.mkdir(parents=True, exist_ok=True)
                    target.write_bytes(content)
                    target.chmod(0o755 if new_files[location] == "100755" else 0o644)
            updated_entries.append(updated)
        (root / "sync-report.md").write_text(report, encoding="utf-8")
        if not report_only:
            (root / LOCK).write_text(serialize_lock(lock["repository"], tag, new_commit,
                                                    updated_entries), encoding="utf-8")


def main(argv=None):
    parser = argparse.ArgumentParser(description=(__doc__ or "").splitlines()[0])
    action = parser.add_mutually_exclusive_group()
    action.add_argument("--to", dest="sync_tag", metavar="TAG", help="sync to this upstream tag")
    action.add_argument("--check", action="store_true", help="compare the port with the lock")
    action.add_argument("--register-new", action="store_true",
                        help="add a `new` entry for each tracked file without one")
    parser.add_argument("--report-only", action="store_true",
                        help="write the report without changing port files or the lock")
    parser.add_argument("--root", type=Path, default=ROOT, help="repository root")
    parser.add_argument("--repository", default=UPSTREAM_REPOSITORY,
                        help="upstream git URL or path")
    args = parser.parse_args(argv)
    try:
        if args.report_only and not args.sync_tag:
            raise SyncError("--report-only requires --to")
        if not (args.sync_tag or args.check or args.register_new):
            raise SyncError("one of --check, --register-new, --to is required")
        if args.sync_tag:
            cmd_sync(args.root, args.repository, args.sync_tag, args.report_only)
        elif args.register_new:
            cmd_register_new(args.root)
        else:
            cmd_check(args.root)
    except (SyncError, KeyError, OSError, tomllib.TOMLDecodeError) as error:
        print("upstream_sync: " + " ".join(str(error).split()), file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
