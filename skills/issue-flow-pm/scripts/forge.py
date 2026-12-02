#!/usr/bin/env python3
"""Forge writes for the PM: status labels, comments, sub-issue links (GitHub or Gitea).

    python3 forge.py [--project DIR] status-set <n> status:<name>
    python3 forge.py [--project DIR] status-clear <n>
    python3 forge.py [--project DIR] comment <n> (--body TEXT | --body-file PATH) [--once]
    python3 forge.py [--project DIR] comments <n> [--prefix P]...
    python3 forge.py [--project DIR] labels <n>
    python3 forge.py [--project DIR] sublink <parent> <child>
    python3 forge.py [--project DIR] close <n> [--reason completed|not-planned]
                                     [--body TEXT | --body-file PATH]

Success: exit 0 and one JSON object on one line. Failure: exit 1 and one line on stderr
that starts with `forge.py: `. The forge is `forge.type` in `.issue-flow.json`, else the
host of `git remote get-url origin` (`github.com` is GitHub); any other host is an error.
`ISSUE_FLOW_GH_BIN` and `ISSUE_FLOW_TEA_BIN` name the executables (default `gh`, `tea`).
Every forge command runs with the project directory as its working directory.
"""

import argparse
import json
import os
import re
import subprocess
import sys
import tempfile
from pathlib import Path

GITEA_REPO = "/repos/{owner}/{repo}"


class ForgeError(Exception):
    pass


def run(argv, cwd):
    try:
        result = subprocess.run(argv, cwd=str(cwd), capture_output=True, text=True,
                              stdin=subprocess.DEVNULL)
    except OSError as error:
        raise ForgeError(f"cannot run {argv[0]}: {error}")
    if result.returncode != 0:
        detail = (result.stderr.strip() or result.stdout.strip()).splitlines()
        raise ForgeError(f"{' '.join(argv[:3])} failed: {detail[-1] if detail else 'no output'}")
    return result.stdout


def gh_bin():
    return os.environ.get("ISSUE_FLOW_GH_BIN") or "gh"


def tea_bin():
    return os.environ.get("ISSUE_FLOW_TEA_BIN") or "tea"


def remote_host(url):
    url = url.strip()
    match = re.match(r"^[a-z][a-z0-9+.-]*://(?:[^@/]*@)?(\[[^\]]+\]|[^:/]+)", url, re.I)
    if match:
        return match.group(1).lower()
    match = re.match(r"^(?:[^@/]+@)?([^:/]+):", url)  # scp form: git@host:owner/repo.git
    return match.group(1).lower() if match else ""


def detect_forge(project):
    project = Path(project)
    config = project / ".issue-flow.json"
    if config.is_file():
        try:
            data = json.loads(config.read_text(encoding="utf-8"))
        except (OSError, ValueError) as error:
            raise ForgeError(f"cannot read {config}: {error}")
        kind = (data.get("forge") or {}).get("type") if isinstance(data, dict) else None
        if kind:
            if kind not in ("github", "gitea"):
                raise ForgeError(f"forge.type in .issue-flow.json is {kind!r}; use github or gitea")
            return kind
    url = run(["git", "-C", str(project), "remote", "get-url", "origin"], project).strip()
    host = remote_host(url)
    if host == "github.com":
        return "github"
    raise ForgeError(f"cannot tell the forge for host {host or url!r}; "
                     "set forge.type to github or gitea in .issue-flow.json")


def read_issue(project, n):
    """Return (labels: list[str], comments: list[{author, body, createdAt}]), oldest first."""
    return read_issue_full(project, n)[:2]


def read_issue_full(project, n):
    """Like read_issue, plus the state: (labels, comments, closed: bool)."""
    if detect_forge(project) == "github":
        out = run([gh_bin(), "issue", "view", str(n), "--json", "labels,comments,state"], project)
        try:
            data = json.loads(out)
            labels = [item["name"] for item in data.get("labels", [])]
            comments = [{"author": (c.get("author") or {}).get("login"), "body": c.get("body", ""),
                         "createdAt": c.get("createdAt")} for c in data.get("comments", [])]
            closed = str(data.get("state", "")).upper() == "CLOSED"
        except (ValueError, KeyError, AttributeError, TypeError) as error:
            raise ForgeError(f"unexpected gh output for issue {n}: {error}")
    else:
        try:
            issue = json.loads(run([tea_bin(), "api", f"{GITEA_REPO}/issues/{n}"], project))
            raw = json.loads(run([tea_bin(), "api", f"{GITEA_REPO}/issues/{n}/comments"], project))
            labels = [item["name"] for item in issue.get("labels") or []]
            comments = [{"author": (c.get("user") or {}).get("login"), "body": c.get("body", ""),
                         "createdAt": c.get("created_at")} for c in raw or []]
            closed = str(issue.get("state", "")).lower() == "closed"
        except (ValueError, KeyError, AttributeError, TypeError) as error:
            raise ForgeError(f"unexpected tea output for issue {n}: {error}")
    comments.sort(key=lambda c: c["createdAt"] or "")  # stable: keeps forge order on ties
    return labels, comments, closed


def labels(project, n):
    return read_issue(project, n)[0]


def comments(project, n, prefixes=()):
    found = read_issue(project, n)[1]
    if prefixes:
        found = [c for c in found if c["body"].startswith(tuple(prefixes))]
    return found


def edit_labels(project, n, add, remove):
    if detect_forge(project) == "github":
        argv = [gh_bin(), "issue", "edit", str(n)]
        flags = ("--add-label", "--remove-label")
    else:
        argv = [tea_bin(), "issues", "edit", str(n)]
        flags = ("--add-labels", "--remove-labels")
    if add:
        argv += [flags[0], ",".join(add)]
    if remove:
        argv += [flags[1], ",".join(remove)]
    run(argv, project)


def status_set(project, n, label):
    if not label.startswith("status:") or label == "status:":
        raise ForgeError(f"refusing {label!r}: a status label starts with 'status:'")
    current = [name for name in labels(project, n) if name.startswith("status:")]
    stale = [name for name in current if name != label]
    changed = current != [label]
    if changed:
        edit_labels(project, n, [label], stale)
        after = [name for name in labels(project, n) if name.startswith("status:")]
        if after != [label]:
            raise ForgeError(f"issue {n} carries {after or 'no status label'} after status-set "
                             f"{label}; expected exactly [{label!r}]")
    return {"issue": n, "status": label, "removed": stale, "changed": changed}


def status_clear(project, n):
    current = [name for name in labels(project, n) if name.startswith("status:")]
    if current:
        edit_labels(project, n, [], current)
        after = [name for name in labels(project, n) if name.startswith("status:")]
        if after:
            raise ForgeError(f"issue {n} still carries {after} after status-clear")
    return {"issue": n, "removed": current}


def comment(project, n, body, once=False):
    if once and any(c["body"].strip() == body.strip() for c in comments(project, n)):
        return {"issue": n, "posted": False}
    with tempfile.TemporaryDirectory(prefix="forge-") as tmp:
        if detect_forge(project) == "github":
            path = Path(tmp) / "body.md"
            path.write_text(body, encoding="utf-8")
            run([gh_bin(), "issue", "comment", str(n), "--body-file", str(path)], project)
        else:
            path = Path(tmp) / "comment.json"
            path.write_text(json.dumps({"body": body}), encoding="utf-8")
            run([tea_bin(), "api", "-X", "POST", f"{GITEA_REPO}/issues/{n}/comments",
                 "--data", f"@{path}"], project)
    return {"issue": n, "posted": True}


def close(project, n, reason="completed", body=None):
    """Post `body` once, clear the status labels, close. Already closed is not an error."""
    if reason not in ("completed", "not-planned"):
        raise ForgeError(f"unknown reason {reason!r}; use completed or not-planned")
    already = read_issue_full(project, n)[2]
    commented = bool(body) and comment(project, n, body, once=True)["posted"]
    removed = status_clear(project, n)["removed"]
    if not already:
        if detect_forge(project) == "github":
            run([gh_bin(), "issue", "close", str(n), "--reason",
                 "not planned" if reason == "not-planned" else "completed"], project)
        else:
            # forge.md documents `tea issues close <n>`; tea has no reason option.
            run([tea_bin(), "issues", "close", str(n)], project)
    return {"issue": n, "closed": not already, "alreadyClosed": already,
            "commented": commented, "removed": removed}


def sublink(project, parent, child):
    if detect_forge(project) != "github":
        raise ForgeError("sublink is not supported on Gitea (no sub-issue API)")
    sid = run([gh_bin(), "api", f"repos/{{owner}}/{{repo}}/issues/{child}", "-q", ".id"],
              project).strip()
    if not sid.isdigit():
        raise ForgeError(f"no database id for issue {child}")
    run([gh_bin(), "api", "-X", "POST", f"repos/{{owner}}/{{repo}}/issues/{parent}/sub_issues",
         "-F", f"sub_issue_id={sid}"], project)
    return {"parent": parent, "child": child, "linked": True}


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--project", default=".")
    sub = parser.add_subparsers(dest="command", required=True)
    p = sub.add_parser("status-set")
    p.add_argument("issue", type=int)
    p.add_argument("label")
    p = sub.add_parser("status-clear")
    p.add_argument("issue", type=int)
    p = sub.add_parser("comment")
    p.add_argument("issue", type=int)
    group = p.add_mutually_exclusive_group(required=True)
    group.add_argument("--body")
    group.add_argument("--body-file")
    p.add_argument("--once", action="store_true")
    p = sub.add_parser("comments")
    p.add_argument("issue", type=int)
    p.add_argument("--prefix", action="append", default=[])
    p = sub.add_parser("labels")
    p.add_argument("issue", type=int)
    p = sub.add_parser("sublink")
    p.add_argument("parent", type=int)
    p.add_argument("child", type=int)
    p = sub.add_parser("close")
    p.add_argument("issue", type=int)
    p.add_argument("--reason", choices=["completed", "not-planned"], default="completed")
    group = p.add_mutually_exclusive_group()
    group.add_argument("--body")
    group.add_argument("--body-file")
    args = parser.parse_args(argv)
    project = Path(args.project)
    try:
        if args.command == "status-set":
            out = status_set(project, args.issue, args.label)
        elif args.command == "status-clear":
            out = status_clear(project, args.issue)
        elif args.command in ("comment", "close"):
            try:
                body = args.body if args.body is not None else (
                    Path(args.body_file).read_text(encoding="utf-8") if args.body_file else None)
            except OSError as error:
                raise ForgeError(f"cannot read body file: {error}")
            if args.command == "close":
                out = close(project, args.issue, args.reason, body)
            else:
                out = comment(project, args.issue, body, once=args.once)
        elif args.command == "comments":
            out = {"issue": args.issue, "comments": comments(project, args.issue, args.prefix)}
        elif args.command == "labels":
            out = {"issue": args.issue, "labels": labels(project, args.issue)}
        else:
            out = sublink(project, args.parent, args.child)
    except ForgeError as error:
        print(f"forge.py: {error}", file=sys.stderr)
        sys.exit(1)
    print(json.dumps(out))


if __name__ == "__main__":
    main()
