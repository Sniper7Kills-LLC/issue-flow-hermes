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

`comments` prints the comments of people with write access. Of each other comment it prints
the author, the kind and the URL, under `heldBack` (contract 12.103). `trusted_text.py` in
this directory says who has write access.

`comments --prefix` and `comment --once` exit 1 when the access of the author of a comment with
those words could not be read. A count then has no guess in it (contract 12.113).

`status-set <n> status:ready` changes nothing and exits 1 when the author has no write access
and nobody accepted the issue. Each other status label needs no acceptance.

`cards.py` also imports the functions for pull requests (`pr_view`, `pr_of_branch`,
`pr_ready`, `pr_merge_squash`). They have no command here.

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

import trusted_text

GITEA_REPO = "/repos/{owner}/{repo}"
GITHUB_PR_FIELDS = "number,state,isDraft,headRefName,headRefOid,baseRefName,mergeCommit"


class ForgeError(Exception):
    pass


def run(argv, cwd):
    try:
        result = subprocess.run(argv, cwd=str(cwd), capture_output=True, text=True,
                              stdin=subprocess.DEVNULL)
    except OSError as error:
        raise ForgeError(f"cannot run {argv[0]}: {error}")
    if result.returncode != 0:
        # stdout is not in the error, because it can hold an answer with the text of a stranger.
        detail = result.stderr.strip().splitlines()
        raise ForgeError(f"{' '.join(argv[:3])} failed: "
                         f"{detail[-1] if detail else f'exit code {result.returncode}'}")
    return result.stdout


def gh_bin():
    return os.environ.get("ISSUE_FLOW_GH_BIN") or "gh"


def tea_bin():
    return os.environ.get("ISSUE_FLOW_TEA_BIN") or "tea"


def remote_host(url):
    url = url.strip()
    # The user part ends at the last `@` before the path, because a password can hold an `@`.
    match = re.match(r"^[a-z][a-z0-9+.-]*://(?:[^/]*@)?(\[[^\]]+\]|[^:/]+)", url, re.I)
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
    """Return (labels: list[str], comments: list[{author, body, createdAt, url}]), oldest first.

    The comments of everyone are in it. Only `by_trust` may take them, so that no text of a
    person without write access gets out of this script.
    """
    return read_issue_full(project, n)[:2]


def read_issue_full(project, n):
    """Like read_issue, plus the state: (labels, comments, closed: bool)."""
    if detect_forge(project) == "github":
        out = run([gh_bin(), "issue", "view", str(n), "--json", "labels,comments,state"], project)
        try:
            data = json.loads(out)
            labels = [item["name"] for item in data.get("labels", [])]
            comments = [{"author": (c.get("author") or {}).get("login"), "body": c.get("body", ""),
                         "createdAt": c.get("createdAt"), "url": c.get("url")} for c in data.get("comments", [])]
            closed = str(data.get("state", "")).upper() == "CLOSED"
        except (ValueError, KeyError, AttributeError, TypeError) as error:
            raise ForgeError(f"unexpected gh output for issue {n}: {error}")
    else:
        try:
            issue = json.loads(run([tea_bin(), "api", f"{GITEA_REPO}/issues/{n}"], project))
            raw = json.loads(run([tea_bin(), "api", f"{GITEA_REPO}/issues/{n}/comments"], project))
            labels = [item["name"] for item in issue.get("labels") or []]
            comments = [{"author": (c.get("user") or {}).get("login"), "body": c.get("body", ""),
                         "createdAt": c.get("created_at"), "url": c.get("html_url")} for c in raw or []]
            closed = str(issue.get("state", "")).lower() == "closed"
        except (ValueError, KeyError, AttributeError, TypeError) as error:
            raise ForgeError(f"unexpected tea output for issue {n}: {error}")
    comments.sort(key=lambda c: c["createdAt"] or "")  # stable: keeps forge order on ties
    return labels, comments, closed


def text_reader(project):
    """Return the reader of `trusted_text.py` for the repository of `project`.

    It runs in the project directory and with the executables of this script.
    """
    kind = detect_forge(project)
    programs = {"gh": gh_bin(), "tea": tea_bin()}

    def run_here(args):
        try:
            done = subprocess.run([programs.get(args[0], args[0]), *args[1:]], cwd=str(project),
                                  capture_output=True, text=True, stdin=subprocess.DEVNULL, timeout=60)
        except (OSError, subprocess.SubprocessError) as error:
            return 127, "", str(error)
        return done.returncode, done.stdout, done.stderr

    try:
        host, hosts = trusted_text.github_host(run=run_here) if kind == "github" else (None, ())
    except trusted_text.ReadError as error:
        raise ForgeError(str(error))
    return trusted_text.Reader(kind, host=host, run=run_here, hosts=hosts)


def read_acceptance(project, n):
    """Return (title, accepted) of issue `n`. The title is "" when nobody accepted it.

    The rule is the one of `trusted_text.py`: a person with write access wrote or accepted it.
    A failed lookup of a permission or of the history counts as not accepted. When the issue
    is not readable: ForgeError.
    """
    reader = text_reader(project)
    try:
        item = reader.item(n)
        title = item.get("title") or ""
        if reader.can_write(trusted_text.login_of(item)):
            return title.strip(), True
        names = [label["name"] for label in item.get("labels") or []]
        accepted = reader.acceptance(n, item.get("html_url", ""), names)[0]
        return trusted_text.clean(title).strip() if accepted else "", accepted
    except (trusted_text.ReadError, KeyError, AttributeError, TypeError) as error:
        raise ForgeError(f"unexpected forge output for issue {n}: {error}")


def issue_title(project, n):
    """Return the title of issue `n`, or "" when there is none that an agent may read."""
    return read_acceptance(project, n)[0]


def labels(project, n):
    return read_issue(project, n)[0]


def by_trust(project, found):
    """Split comments of `read_issue` into those of people with write access and the rest.

    The rest has no text. Each author costs one permission lookup, and no comment costs none.
    The third value has the authors whose access could not be read, as `Reader.unread`. Their
    comments are in the rest, too.
    """
    reader = text_reader(project) if found else None
    trusted, held = [], []
    for c in found:
        if reader.can_write(c["author"]):
            trusted.append({key: c[key] for key in ("author", "body", "createdAt")})
        else:
            held.append({"author": c["author"], "kind": "comment", "url": c["url"]})
    return trusted, held, reader.unread if reader else {}


def need_access(unread, what):
    """Fail when the access of an author could not be read. A count never guesses (12.113)."""
    if unread:
        login, for_good = next(iter(unread.items()))
        raise ForgeError(f"the access of {login} could not be read, so {what} cannot be counted; "
                         + ("the token cannot read it, so ask the operator" if for_good
                            else "run the same command again"))


def comments_and_held_back(project, n, prefixes=(), what=None):
    """Return (comments, held back). With `prefixes`, fail when an access could not be read.

    `what` names the wanted comments in that error.
    """
    found = read_issue(project, n)[1]
    if prefixes:
        found = [c for c in found if c["body"].startswith(tuple(prefixes))]
    trusted, held, unread = by_trust(project, found)
    if prefixes:
        need_access(unread, what or "the comments that start with "
                    + " or ".join(f'"{prefix}"' for prefix in prefixes))
    return trusted, held


def comments(project, n, prefixes=(), what=None):
    """Return the comments of people with write access, as [{author, body, createdAt}].

    It fails as `comments_and_held_back` does.
    """
    return comments_and_held_back(project, n, prefixes, what)[0]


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
    # The login of the loop has write access, so this label from it accepts the text of a stranger.
    if label == trusted_text.ACCEPT_LABEL and not read_acceptance(project, n)[1]:
        raise ForgeError(f"issue {n} is not accepted: a person with write access adds {label}")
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
    if once:
        # Only a person with write access can post the trace first. A stranger must not hide it.
        same = [c for c in read_issue(project, n)[1] if c["body"].strip() == body.strip()]
        trusted, _, unread = by_trust(project, same)
        if trusted:
            return {"issue": n, "posted": False}
        first_line = body.strip().partition("\n")[0]
        need_access(unread, f'the comment "{first_line}"')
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


def github_pr(data):
    return {"number": data["number"], "state": data["state"], "draft": data["isDraft"],
            "branch": data["headRefName"], "headSha": data["headRefOid"],
            "base": data["baseRefName"], "mergeSha": (data.get("mergeCommit") or {}).get("oid")}


def gitea_pr(data):
    head, merged = data["head"], data["merged"]
    return {"number": data["number"], "state": "MERGED" if merged else data["state"].upper(),
            # An older Gitea has no `draft` field. The title prefix is what makes a draft.
            "draft": bool(data.get("draft")) or data["title"].upper().startswith(("WIP:", "[WIP]")),
            # Gitea changes `ref` to refs/pull/<n>/head when the branch is deleted.
            "branch": head.get("label") or head["ref"], "headSha": head["sha"],
            "base": data["base"]["ref"],
            "mergeSha": data.get("merge_commit_sha") if merged else None}


def pr_view(project, pr):
    """Return {number, state, draft, branch, headSha, base, mergeSha} of one pull request.

    `state` is OPEN, CLOSED or MERGED on both forges.
    """
    github = detect_forge(project) == "github"
    argv = ([gh_bin(), "pr", "view", str(pr), "--json", GITHUB_PR_FIELDS] if github
            else [tea_bin(), "api", f"{GITEA_REPO}/pulls/{pr}"])
    out = run(argv, project)
    try:
        return (github_pr if github else gitea_pr)(json.loads(out))
    except (ValueError, KeyError, AttributeError, TypeError) as error:
        raise ForgeError(f"unexpected output for pull request {pr}: {error!r}")


def pr_of_branch(project, branch):
    """Return the pull request of a head branch in the form of `pr_view`, or None.

    An open pull request wins. Else the newest one counts.
    """
    try:
        if detect_forge(project) == "github":
            found = [github_pr(item) for item in json.loads(run(
                [gh_bin(), "pr", "list", "--head", branch, "--state", "all", "--limit", "100",
                 "--json", GITHUB_PR_FIELDS], project))]
        else:
            found, page = [], 1
            # Gitea has no filter for the head branch, and only an empty page is the last one.
            while items := json.loads(run(
                    [tea_bin(), "api", f"{GITEA_REPO}/pulls?state=all&limit=50&page={page}"],
                    project)):
                found += [pr for pr in map(gitea_pr, items) if pr["branch"] == branch]
                page += 1
    except (ValueError, KeyError, AttributeError, TypeError) as error:
        raise ForgeError(f"unexpected output for the pull requests of {branch}: {error!r}")
    return max(found, key=lambda pr: (pr["state"] == "OPEN", pr["number"]), default=None)


def pr_ready(project, pr):
    if detect_forge(project) == "github":
        run([gh_bin(), "pr", "ready", str(pr)], project)
    else:
        run([tea_bin(), "pr", "edit", str(pr), "--ready"], project)


def pr_merge_squash(project, pr, subject, body, head_sha):
    """Squash-merge a pull request and keep its branch.

    GitHub refuses the merge when the head is not `head_sha`. `tea` has no such flag.
    """
    if detect_forge(project) == "github":
        run([gh_bin(), "pr", "merge", str(pr), "--squash", "--match-head-commit", head_sha,
             "--subject", subject, "--body", body], project)
    else:
        run([tea_bin(), "pr", "merge", str(pr), "--style", "squash", "--title", subject,
             "--message", body], project)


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
            found, held = comments_and_held_back(project, args.issue, args.prefix)
            out = {"issue": args.issue, "comments": found, "heldBack": held}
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
