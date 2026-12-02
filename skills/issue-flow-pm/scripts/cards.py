#!/usr/bin/env python3
"""Kanban card state changes together with their forge trace, for the PM.

    python3 cards.py [--project DIR] [--board SLUG] <command> ...

Commands: launch, check, check-verdict, rework, checkpoint, escalate, finish.
See docs/phase2-contract.md section 5. Success: exit 0 and one JSON object on one line.
Failure: one line on stderr that starts with `cards.py: ` and names the failed step.
Exit codes: 0 done, 1 error, 2 the card is not in a state the command accepts,
3 the issue was already escalated.

The board is `--board`, else $ISSUE_FLOW_BOARD, else `board` in
`.issue-flow.hermes.local.json`. $ISSUE_FLOW_HERMES_BIN names the hermes executable.
"""

import argparse
import json
import os
import subprocess
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import forge  # noqa: E402

HERE = Path(__file__).resolve().parent
BODY_LIMIT = 8192
COMMENT_LIMIT = 2048
TIER_KEYS = {"light": "modelLight", "standard": "modelStandard", "strong": "modelStrong"}


class CardsError(Exception):
    def __init__(self, message, code=1):
        super().__init__(message)
        self.code = code


def fail(step, detail, code=1):
    raise CardsError(f"{step}: {detail}", code)


def run(step, argv, cwd=None):
    try:
        result = subprocess.run(argv, cwd=str(cwd) if cwd else None, capture_output=True, text=True)
    except OSError as error:
        fail(step, f"cannot run {argv[0]}: {error}")
    if result.returncode != 0:
        detail = (result.stderr.strip() or result.stdout.strip()).splitlines()
        fail(step, detail[-1] if detail else f"{argv[0]} exited {result.returncode}")
    return result.stdout


def read_json_file(path):
    try:
        data = json.loads(Path(path).read_text(encoding="utf-8"))
    except FileNotFoundError:
        return {}
    except (OSError, ValueError) as error:
        fail("settings", f"cannot read {path}: {error}")
    return data if isinstance(data, dict) else {}


def read_text(step, path):
    try:
        return Path(path).read_text(encoding="utf-8")
    except (OSError, ValueError) as error:
        fail(step, f"cannot read {path}: {error}")


def forge_call(fn, *args, **kwargs):
    try:
        return fn(*args, **kwargs)
    except forge.ForgeError as error:
        fail("forge", str(error))


class Ctx:
    def __init__(self, project, board_arg):
        self.project = Path(project).resolve()
        self.board_arg = board_arg
        self.hermes_bin = os.environ.get("ISSUE_FLOW_HERMES_BIN") or "hermes"

    @property
    def board(self):
        board = (self.board_arg or os.environ.get("ISSUE_FLOW_BOARD")
                 or read_json_file(self.project / ".issue-flow.hermes.local.json").get("board"))
        if not board:
            fail("board", "no board: give --board, set ISSUE_FLOW_BOARD, or set `board` in "
                          ".issue-flow.hermes.local.json")
        return board

    def kanban(self, step, *args):
        return run(step, [self.hermes_bin, "kanban", "--board", self.board, *args], self.project)

    def show(self, card):
        out = self.kanban("show", "show", card, "--json")
        try:
            data = json.loads(out)
            data["task"]["status"]
        except (ValueError, KeyError, TypeError):
            fail("show", f"unexpected output for card {card}")
        return data

    def card_comment(self, card, text, existing=None):
        """Comment on a card unless the exact body is already there."""
        if len(text) > COMMENT_LIMIT:
            fail("card comment", f"{len(text)} characters; the limit is {COMMENT_LIMIT}")
        if existing and any((c.get("body") or "").strip() == text.strip() for c in existing):
            return
        # `--` keeps a text that starts with a dash from being read as a flag.
        self.kanban("card comment", "comment", card, *(["--"] if text.startswith("-") else []), text)

    def model_for(self, tier, model):
        if model:
            return model
        if not tier:
            return None
        key = TIER_KEYS[tier]
        value = read_json_file(self.project / ".issue-flow.hermes.json").get(key)
        if value:
            return value
        if tier == "strong":
            fail("model", f"tier strong needs {key} in .issue-flow.hermes.json")
        return None

    def worktree_script(self, *args):
        out = run("worktree", [sys.executable, str(HERE / "worktree.py"), *args,
                               "--project", str(self.project)])
        try:
            return json.loads(out)
        except ValueError:
            fail("worktree", "worktree.py printed no JSON")

    def git(self, step, *args):
        return run(step, ["git", "-C", str(self.project), *args])

    def git_ok(self, *args):
        return subprocess.run(["git", "-C", str(self.project), *args],
                              capture_output=True, text=True)

    def create_card(self, title, assignee, workspace, brief_file, skill, key, model,
                    branch=None, max_runtime=None):
        argv = ["create", title, "--assignee", assignee, "--workspace", workspace]
        if branch:
            argv += ["--branch", branch]
        argv += ["--body-file", brief_file, "--skill", skill, "--idempotency-key", key]
        if model:
            argv += ["--model", model]
        if max_runtime:
            argv += ["--max-runtime", max_runtime]
        argv.append("--json")
        out = self.kanban("create card", *argv)
        try:
            return json.loads(out)["id"]
        except (ValueError, KeyError, TypeError):
            fail("create card", "`create --json` printed no card id")


def check_brief(path):
    text = read_text("brief", path)
    if len(text) > BODY_LIMIT:
        fail("brief", f"brief is {len(text)} characters; the limit is {BODY_LIMIT}")


def cmd_launch(ctx, args):
    check_brief(args.brief_file)
    n, branch = args.issue, f"issue/{args.issue}-{args.slug}"
    model = ctx.model_for(args.tier, args.model)
    tree = ctx.project / ".worktrees" / f"worker_{n}"
    if tree.exists():
        current = subprocess.run(["git", "-C", str(tree), "branch", "--show-current"],
                                 capture_output=True, text=True)
        if current.returncode != 0 or current.stdout.strip() != branch:
            fail("worktree", f"{tree} exists and is not a worktree on {branch}")
        path = str(tree.resolve())
        base_sha = ctx.git("worktree", "rev-parse", "--verify", f"{args.base}^{{commit}}").strip()
    else:
        info = ctx.worktree_script("create", "--task", f"worker_{n}", "--branch", branch,
                                   "--base", args.base, "--remote", args.remote)
        path, base_sha = info["path"], info["base_sha"]
    card = ctx.create_card(args.title or f"#{n} {args.slug}", "if-worker", f"worktree:{path}",
                           args.brief_file, "issue-flow-worker", f"if-issue:{n}", model,
                           branch=branch, max_runtime=args.max_runtime)
    # The idempotency key returns an earlier card of this issue. A finished one cannot run again.
    status = ctx.show(card)["task"]["status"]
    if status in ("done", "archived"):
        fail("create card", f"card {card} of issue {n} is {status}; archive it "
                            "(`hermes kanban archive`) before a new launch")
    forge_call(forge.status_set, ctx.project, n, "status:in-progress")
    forge_call(forge.comment, ctx.project, n, f"worker launched: {card}", once=True)
    return {"card": card, "issue": n, "branch": branch, "worktree": path,
            "baseSha": base_sha, "model": model}


def remove_check_tree(ctx, n):
    tree = ctx.project / ".worktrees" / f"check_{n}"
    if tree.exists():
        ctx.git("remove check worktree", "worktree", "remove", "-f", "-f", str(tree))


def cmd_check(ctx, args):
    if args.tier == "light":
        fail("tier", "tier light is not allowed for a check")
    check_brief(args.brief_file)
    n, sha = args.issue, args.head_sha
    model = ctx.model_for(args.tier, args.model)
    remove_check_tree(ctx, n)
    info = ctx.worktree_script("create", "--task", f"check_{n}", "--detach", sha)
    card = ctx.create_card(f"check #{n} @{sha[:7]}", "if-checker", f"dir:{info['path']}",
                           args.brief_file, "issue-flow-checker", f"if-check:{n}:{sha}", model)
    return {"card": card, "issue": n, "worktree": info["path"], "headSha": sha, "model": model}


def cmd_check_verdict(ctx, args):
    data = ctx.show(args.card)
    status = data["task"]["status"]
    if status != "done":
        raise CardsError(f"show: card {args.card} is {status}, not done", 2)
    runs = data.get("runs") or []
    last = runs[-1] if runs else {}
    remove_check_tree(ctx, args.issue)
    return {"card": args.card, "issue": args.issue, "verdict": last.get("metadata"),
            "summary": last.get("summary") or data.get("latest_summary")}


def require_status(data, card, allowed):
    status = data["task"]["status"]
    if status not in allowed:
        raise CardsError(f"show: card {card} is {status}; expected {' or '.join(allowed)}", 2)
    return status


def cmd_rework(ctx, args):
    data = ctx.show(args.card)
    require_status(data, args.card, ("review",))
    findings = read_text("findings", args.findings_file).strip()
    if len(findings) > COMMENT_LIMIT:
        fail("findings", f"{len(findings)} characters; the limit is {COMMENT_LIMIT}")
    ctx.card_comment(args.card, findings, data.get("comments"))
    ctx.kanban("reopen-review", "reopen-review", args.card, "--reason", "rework round")
    return {"card": args.card, "issue": args.issue, "requeued": True}


def cmd_checkpoint(ctx, args):
    text = args.remaining
    if "\n" in text or "\r" in text:
        fail("remaining", "TEXT must be one line")
    data = ctx.show(args.card)
    require_status(data, args.card, ("review",))
    existing = forge_call(forge.comments, ctx.project, args.issue, ("checkpoint ",))
    k = 1 + len(existing)
    # A rerun after a failure part-way finds its own issue comment as the newest one,
    # with no matching card comment yet.
    if existing and existing[-1]["body"].strip() == f"checkpoint {k - 1}: {text}, replacement spawned":
        mine = f"checkpoint {k - 1}: continue from the pushed branch. Remaining: {text}"
        if not any((c.get("body") or "").strip() == mine for c in data.get("comments") or []):
            k -= 1
    forge_call(forge.comment, ctx.project, args.issue,
               f"checkpoint {k}: {text}, replacement spawned", once=True)
    ctx.card_comment(args.card, f"checkpoint {k}: continue from the pushed branch. "
                                f"Remaining: {text}", data.get("comments"))
    ctx.kanban("reopen-review", "reopen-review", args.card, "--reason", f"checkpoint {k}")
    return {"card": args.card, "issue": args.issue, "k": k}


def cmd_escalate(ctx, args):
    done = forge_call(forge.comments, ctx.project, args.issue,
                      ("escalated: ", "escalated to Opus: "))
    data = ctx.show(args.card)
    # A rerun after a failure part-way finds its own issue comment and no card comment yet.
    # Any other escalation comment means the issue had its one escalation.
    resumed = (len(done) == 1 and done[0]["body"].strip() == f"escalated: {args.reason}"
               and not any((c.get("body") or "").startswith("escalation: ")
                           for c in data.get("comments") or []))
    if done and not resumed:
        raise CardsError(f"forge: issue {args.issue} was already escalated", 3)
    status = require_status(data, args.card, ("review", "blocked"))
    model = args.model or ctx.model_for("strong", None)
    text = f"escalation: {args.reason}"
    if args.findings_file:
        text += "\n\n" + read_text("findings", args.findings_file).strip()
    if len(text) > COMMENT_LIMIT:
        fail("escalation", f"card comment is {len(text)} characters; "
                           f"the limit is {COMMENT_LIMIT}")
    forge_call(forge.comment, ctx.project, args.issue, f"escalated: {args.reason}", once=True)
    ctx.kanban("set-model", "set-model", args.card, model)
    ctx.card_comment(args.card, text, data.get("comments"))
    verb = "reopen-review" if status == "review" else "unblock"
    ctx.kanban(verb, verb, args.card, "--reason", "escalated")
    return {"card": args.card, "issue": args.issue, "model": model, "requeued": True}


def cmd_finish(ctx, args):
    data = ctx.show(args.card)
    task = data["task"]
    if task["status"] != "done":
        ctx.kanban("complete", "complete", args.card, "--summary",
                   args.summary or "sub-merge verified by the PM")
    branch = task.get("branch_name") or ""
    tree_path = task.get("workspace_path") or str(ctx.project / ".worktrees"
                                                   / f"worker_{args.issue}")
    tree_gone = not Path(tree_path).exists()
    branch_deleted = remote_deleted = False
    # Only a member branch is deleted. Any other branch name on the card is left alone.
    if tree_gone and branch.startswith("issue/"):
        ctx.git_ok("worktree", "prune")  # a registered but missing tree still holds the branch
        if ctx.git_ok("show-ref", "--verify", "--quiet", f"refs/heads/{branch}").returncode == 0:
            ctx.git("delete local branch", "branch", "-D", branch)
        branch_deleted = True
        if not args.keep_remote_branch:
            result = ctx.git_ok("push", args.remote, "--delete", branch)
            if result.returncode != 0 and "remote ref does not exist" not in result.stderr:
                detail = result.stderr.strip().splitlines()
                fail("delete remote branch", detail[-1] if detail else "git push failed")
            remote_deleted = True
    if args.status:
        forge_call(forge.status_set, ctx.project, args.issue, args.status)
    return {"card": args.card, "issue": args.issue, "worktreeRemoved": tree_gone,
            "branchDeleted": branch_deleted, "remoteBranchDeleted": remote_deleted,
            "status": args.status}


def build_parser():
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--project", default=".")
    parser.add_argument("--board")
    sub = parser.add_subparsers(dest="command", required=True)

    def add(name, **flags):
        p = sub.add_parser(name)
        for flag, kw in flags.items():
            p.add_argument("--" + flag.replace("_", "-"), **kw)

    req_int, req = {"type": int, "required": True}, {"required": True}
    tiers = ("light", "standard", "strong")
    add("launch", issue=req_int, slug=req, base=req, brief_file=req,
        tier={"choices": tiers}, model={}, title={}, max_runtime={}, remote={"default": "origin"})
    add("check", issue=req_int, head_sha=req, brief_file=req, tier={"choices": tiers}, model={})
    add("check-verdict", issue=req_int, card=req)
    add("rework", issue=req_int, card=req, findings_file=req)
    add("checkpoint", issue=req_int, card=req, remaining=req)
    add("escalate", issue=req_int, card=req, reason=req, findings_file={}, model={})
    add("finish", issue=req_int, card=req, summary={}, status={},
        keep_remote_branch={"action": "store_true"}, remote={"default": "origin"})
    return parser


COMMANDS = {"launch": cmd_launch, "check": cmd_check, "check-verdict": cmd_check_verdict,
            "rework": cmd_rework, "checkpoint": cmd_checkpoint, "escalate": cmd_escalate,
            "finish": cmd_finish}


def main(argv=None):
    parser = build_parser()
    args = parser.parse_args(argv)
    if getattr(args, "tier", None) and getattr(args, "model", None):
        parser.error("give --tier or --model, not both")
    ctx = Ctx(args.project, args.board)
    try:
        ctx.board  # every command needs a board; fail before any write
        out = COMMANDS[args.command](ctx, args)
    except CardsError as error:
        print(f"cards.py: {error}", file=sys.stderr)
        sys.exit(error.code)
    print(json.dumps(out))


if __name__ == "__main__":
    main()
