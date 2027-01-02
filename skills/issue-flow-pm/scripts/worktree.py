#!/usr/bin/env python3
"""Create and remove the git worktree of one worker.

    python3 scripts/worktree.py create --project . --task worker_19 \
        --branch issue/19-slug --base origin/epic/3-worker-dispatch [--remote origin]
    python3 scripts/worktree.py create --project . --task check_19 --detach <sha>
    python3 scripts/worktree.py remove --project . --task worker_19 [--merged]

`create` prints one JSON line: {"path", "branch", "base_sha"}. With `--detach <sha>`,
it makes a check worktree with `HEAD` at the commit and no branch (`branch` is null).
`--detach` excludes `--branch` and `--base`, and `create` exits 1 when the worktree
exists. Without `--detach`, `create` reuses the
branch when the branch exists, and else creates it from --base. It copies each
file that `.worktreeinclude` names and git ignores, so a tracked file is never
overwritten. When no ignore rule covers `.worktrees/`, it adds the line to the
local git exclude file.

`remove` exits 1 and changes nothing when the worktree has an uncommitted
change or a commit that no remote-tracking ref holds. Otherwise it removes the
worktree and deletes its branch. A detached check worktree has no branch: `remove`
deletes none, and it runs the same commit check, because a commit on no branch and no
remote ref is lost with the tree. With `--merged`, `remove` skips the commit check: the PM passes it
only after it has verified the sub-merge. It still refuses uncommitted changes.

Every failure exits nonzero with one line on stderr.
"""

import argparse
import json
import subprocess
import sys
from pathlib import Path


class WorktreeError(Exception):
    pass


def git(cwd, *args):
    result = subprocess.run(["git", "-C", str(cwd), *args], capture_output=True, text=True)
    if result.returncode != 0:
        detail = (result.stderr.strip() or result.stdout.strip()).splitlines()
        raise WorktreeError(f"git {args[0]} failed: {detail[-1] if detail else 'no output'}")
    return result.stdout.strip()


def included_ignored_files(project):
    """Return the untracked files that `.worktreeinclude` matches and git ignores."""
    include = project / ".worktreeinclude"
    if not include.is_file():
        return []
    listed = git(project, "ls-files", "-z", "-o", "-i", f"--exclude-from={include}")
    names = [name for name in listed.split("\0") if name]
    if not names:
        return []
    # `check-ignore` exits 1 when no path is ignored, so git() cannot run it.
    ignored = subprocess.run(["git", "-C", str(project), "check-ignore", "-z", "--stdin"],
                             input="\0".join(names) + "\0", capture_output=True, text=True)
    return [name for name in ignored.stdout.split("\0") if name]


def recovery_tip(project, tree, args, has_branch):
    """Check the live branch as well as the fetched ref. A deleted branch can leave a tracking ref."""
    branch, remote = args.branch, args.remote
    stop = WorktreeError(f"check the remote branch, original base and prior work of {branch} before archive")
    if not branch or not branch.startswith(("issue/", "fix/")) or args.base != f"{remote}/{branch}":
        raise stop
    name = branch
    if args.before_first_commit is not None:
        name = args.before_first_commit.removeprefix(f"{remote}/")
        if (not name or name == args.before_first_commit or git(project, "ls-remote", remote, f"refs/heads/{branch}")
                or git(project, "for-each-ref", "--format=%(objectname)", f"refs/remotes/{remote}/{branch}")):
            raise stop
    ref = f"refs/heads/{name}"
    live = git(project, "ls-remote", remote, ref)
    tip = git(project, "for-each-ref", "--format=%(objectname)", f"refs/remotes/{remote}/{name}")
    if not tip or live != f"{tip}\t{ref}":
        raise stop
    if tree.exists():
        if (tree.is_symlink() or not (tree / ".git").is_file()
                or git(tree, "branch", "--show-current") != branch
                or git(tree, "rev-parse", "--path-format=absolute", "--git-common-dir") !=
                git(project, "rev-parse", "--path-format=absolute", "--git-common-dir")):
            raise stop
        if git(tree, "status", "--porcelain", "--untracked-files=all"):
            raise WorktreeError(f"{tree} has changes; save them before recovery")
    if has_branch:
        local = git(project, "rev-parse", "--verify", f"refs/heads/{branch}")
        if args.before_first_commit is not None and local != tip:
            raise stop
        if git(project, "rev-list", "--count", f"{tip}..{local}") != "0":
            raise WorktreeError(f"{branch} has local commits; reconcile it with {args.base} first")
    return tip


def cmd_create(args):
    project = Path(args.project).resolve()
    tree = project / ".worktrees" / args.task
    if args.detach and tree.exists():
        raise WorktreeError(f"{tree} exists")
    recover = args.before_first_commit is not None or (
        args.branch and args.branch.startswith(("issue/", "fix/")) and args.base == f"{args.remote}/{args.branch}")
    retained = recover and tree.exists()
    if recover:
        # A stale tracking ref is evidence of prior work, even with fetch.prune enabled.
        git(project, "fetch", "--no-prune", args.remote)
    else:
        git(project, "fetch", args.remote)
    has_branch = not args.detach and subprocess.run(
        ["git", "-C", str(project), "show-ref", "--verify", "--quiet",
         f"refs/heads/{args.branch}"]).returncode == 0
    if recover:
        base_sha = recovery_tip(project, tree, args, has_branch)
    else:
        base_sha = git(project, "rev-parse", "--verify", f"{args.detach or args.base}^{{commit}}")
    # A project set up at the user level has no `.worktrees/` line in `.gitignore`.
    # The local exclude file hides the worktrees from `git status` without a tracked change.
    if subprocess.run(["git", "-C", str(project), "check-ignore", "-q", f".worktrees/{args.task}"]
                      ).returncode != 0:
        exclude = project / git(project, "rev-parse", "--git-path", "info/exclude")
        exclude.parent.mkdir(parents=True, exist_ok=True)
        current = exclude.read_text(encoding="utf-8") if exclude.is_file() else ""
        sep = "" if not current or current.endswith("\n") else "\n"
        exclude.write_text(current + sep + ".worktrees/\n", encoding="utf-8")
    if args.detach:
        git(project, "worktree", "add", "--detach", str(tree), base_sha)
    elif has_branch:
        if not retained:
            git(project, "worktree", "add", str(tree), args.branch)
    else:
        git(project, "worktree", "add", "-b", args.branch, str(tree), base_sha)
    if recover:
        if has_branch:
            git(tree, "merge", "--ff-only", "--no-overwrite-ignore", "--no-autostash", base_sha)
        if git(tree, "rev-parse", "HEAD") != base_sha:
            raise WorktreeError(f"{args.branch} changed; check its commits before recovery")
    for name in [] if retained else included_ignored_files(project):
        target = tree / name
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes((project / name).read_bytes())
    print(json.dumps({"path": str(tree), "branch": args.branch, "base_sha": base_sha}))


def cmd_remove(args):
    project = Path(args.project).resolve()
    tree = project / ".worktrees" / args.task
    if git(tree, "status", "--porcelain"):
        raise WorktreeError(f"{tree} has uncommitted changes")
    branch = git(tree, "branch", "--show-current")
    # A commit that no remote-tracking ref holds is lost when the branch goes.
    # After a verified squash sub-merge the branch commits are on no remote ref,
    # so the PM passes --merged to skip this check. A detached tree is checked too:
    # a commit made on it is on no branch and is lost with the tree.
    if not args.merged and git(tree, "rev-list", "--count", "HEAD", "--not", "--remotes") != "0":
        raise WorktreeError(f"{tree} has commits that no remote holds")
    # `-f -f` overrides the lock that the harness leaves on a worker's tree.
    git(project, "worktree", "remove", "-f", "-f", str(tree))
    if branch:
        git(project, "branch", "-D", branch)


def main():
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    sub = parser.add_subparsers(dest="command", required=True)
    create = sub.add_parser("create")
    create.add_argument("--project", required=True)
    create.add_argument("--task", required=True)
    create.add_argument("--branch")
    create.add_argument("--base")
    create.add_argument("--before-first-commit", metavar="REMOTE/BASE",
                        help="check the original base of a moved worker that has no branch on the remote")
    create.add_argument("--detach", metavar="SHA")
    create.add_argument("--remote", default="origin")
    remove = sub.add_parser("remove")
    remove.add_argument("--project", required=True)
    remove.add_argument("--task", required=True)
    remove.add_argument("--merged", action="store_true")
    args = parser.parse_args()
    if args.command == "create" and (
            (args.branch or args.base) if args.detach else not (args.branch and args.base)):
        print("worktree.py: give --detach, or give --branch with --base, and not both", file=sys.stderr)
        sys.exit(1)
    try:
        {"create": cmd_create, "remove": cmd_remove}[args.command](args)
    except WorktreeError as error:
        print(f"worktree.py: {error}", file=sys.stderr)
        sys.exit(1)


if __name__ == "__main__":
    main()
