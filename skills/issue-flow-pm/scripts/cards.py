#!/usr/bin/env python3
"""Kanban card state changes together with their forge trace, and the board wait, for the PM.

    python3 cards.py [--project DIR] [--board SLUG] <command> ...

Commands: launch (also --fix), check, check-verdict, rework, checkpoint, escalate, step-up,
answer, block-reason, merge, finish, verify, verify-verdict, review-card, wait, sweep, requeue,
quota-switch.
See docs/phase2-contract.md sections 5, 8.1, 9.1, 12.25, 12.26, 12.27, 12.41, 12.43, 12.110,
12.113, 12.114, 12.115, 12.118, 12.120, 12.121, 12.122, 12.123, 12.127, 12.129, 12.195 and 12.202.
Success: exit 0 and one JSON object on one line.
Failure: one line on stderr that starts with `cards.py: ` and names the failed step.
Exit codes: 0 done, 1 error, 2 the card is not in a state the command accepts,
3 the issue was already escalated or had its last repair round, 4 another browser card
(`if-explorer` or `if-verifier`) is ready or running on the board, or the worker limit is
reached (contract 12.49).

The board is `--board`, else $ISSUE_FLOW_BOARD, else `board` in
`.issue-flow.hermes.local.json`. $ISSUE_FLOW_HERMES_BIN names the hermes executable.
When that file has an `owner` other than `local`, only block-reason, check-verdict,
verify-verdict, wait and sweep run (contract 12.20).
When it has `hold`, these five and finish run (contract 12.189).
"""

import argparse
import contextlib
import json
import os
import re
import shutil
import stat
import subprocess
import sys
import tempfile
import textwrap
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import forge  # noqa: E402

HERE = Path(__file__).resolve().parent
BODY_LIMIT = 8192
COMMENT_LIMIT = 2048
RUN_ID_RE = re.compile(r"\d{4}-\d{2}-\d{2}-[a-z0-9-]+")
SLUG_RE = re.compile(r"[a-z0-9-]+")
BROWSER_ASSIGNEES = ("if-explorer", "if-verifier")
TIER_KEYS = {"light": "modelLight", "standard": "modelStandard", "strong": "modelStrong"}
# The commands that run on a machine that does not own the project (contract 12.20).
OWNER_FREE_COMMANDS = ("block-reason", "check-verdict", "verify-verdict", "wait", "sweep")
# Contract 12.27. A brief field that nobody filled, and words that point outside a criterion.
CODE_RE = re.compile(r"(?s:```.*?```)|``[^\n]*?``|`[^`\n]*`")
PLACEHOLDER_RE = re.compile(r"__(?=_*[A-Z0-9])[A-Z0-9_]+?__|@[A-Z0-9_]+@")
CRITERION_RE = re.compile(r"([ \t]*)(\d+)[.)][ \t]+(.*)")
POINTER_WORDS = ("above", "below", "listed here", "this issue")
# Contract 12.49. The warning quotes these as the criterion writes them.
POINTER_PATTERNS = (r"item \d+", r"point \d+", r"step \d+", "the finding")
# The pattern and the window of the respawn guard `active_pr` of Hermes (contract 12.27).
PR_URL_RE = re.compile(r"https?://github\.com/[^/\s]+/[^/\s]+/pull/(\d+)", re.IGNORECASE)
PR_URL_WINDOW = 86400
# `wait` (contract 12.25): the statuses that end it, and the titles of a card for the operator.
# Hermes puts a card that blocks twice for the same kind into `triage` (contract 12.122).
READY_STATUSES = ("review", "blocked", "triage", "done", "archived")
PARKED_PREFIXES = ("WILL:", "OPS:", "AIBOX:")
# Contract 12.195. The dispatcher of Hermes writes `respawn_guarded` at each tick of about 60
# seconds in which it holds a card. An older event than this window is from a hold that ended.
HOLD_WINDOW = 180
# The events that a held card gets without a change of the hold.
HOLD_SILENT_KINDS = ("commented", "respawn_guarded", "heartbeat")
# The form of a card id (contracts 12.41 and 12.43).
CARD_ID = r"t_[a-z0-9]+"
# Contract 12.53. A checker gives this summary for each result, because Hermes shows it to later cards.
NEUTRAL_SUMMARY = "Check done. The verdict is in the metadata."
# One card of the `seen` text of `wait` (contract 12.41). Hermes gives a card no other status.
CARD_STATUSES = ("triage", "todo", "scheduled", "ready", "running", "blocked", "review",
                 "done", "archived")
SEEN_RE = re.compile(rf"({CARD_ID}):({'|'.join(CARD_STATUSES)}):(0|[1-9][0-9]*)")
# One `--held` value of `wait` (contract 12.195). Hermes can add a reason, so its words are free.
HELD_RE = re.compile(rf"({CARD_ID}):([A-Za-z0-9_.-]+)")
# Scratch directories (contract 12.43 and 12.46). A card id has no hyphen, so a name has one
# reading.
SCRATCH_PROFILES = ("if-worker", "if-checker", "if-verifier", "if-auditor")
SCRATCH_NAME_RE = re.compile(rf"card-([a-z0-9][a-z0-9_-]*)-({CARD_ID})")
PROFILE_RE = re.compile(r"[a-z0-9][a-z0-9_-]*")
# Contract 12.110. The first line of a repair round, and the other comments that count as one.
ROUND_RE = re.compile(r"repair round \d+ of \d+: ")
CHECKPOINT_RE = re.compile(r"checkpoint (\d+): ")
ESCALATED_PREFIXES = ("escalated: ", "escalated to Opus: ")
STEP_PREFIX = "worker moved to the standard tier: "
OTHER_ROUND_PREFIXES = (*ESCALATED_PREFIXES, STEP_PREFIX)
# Contract 12.202. The comment of a move for a quota. It is no round, so no prefix above fits it.
QUOTA_PREFIX = "quota switch: "
MAIN_PROVIDER = "the main provider"
# A wait for a quota is long when it has more than these seconds.
LONG_WAIT = 3600
# Contract 12.122. A mark is a line that this script reads again. The text of a person in a brief
# starts below one of these fields, and it is no place for a mark.
TEXT_FIELDS = ("findings:", "escalation:", "tier step:", "answer:")
BLOCK_START = "This is not a first run. Continue the branch"
CONTINUED = "continued on a new card: cards.py "
# A tool can read a `.txt` file (`requirements.txt`, `CMakeLists.txt`), so it is no text.
TEXT_SUFFIXES = (".md", ".rst")
# A test replaces both, so that no test sleeps.
clock = time.monotonic
pause = time.sleep


class CardsError(Exception):
    def __init__(self, message, code=1):
        super().__init__(message)
        self.code = code


def fail(step, detail, code=1):
    raise CardsError(f"{step}: {detail}", code)


def run(step, argv, cwd=None):
    try:
        result = subprocess.run(argv, cwd=str(cwd) if cwd else None, capture_output=True, text=True,
                              stdin=subprocess.DEVNULL)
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

    def need_owner(self):
        """Refuse when the local settings file names another machine as the owner (contract 12.20)."""
        owner = read_json_file(self.project / ".issue-flow.hermes.local.json").get("owner")
        if owner and owner != "local":
            fail("owner", f"this project is owned by machine {owner!r}; run its cards there")

    def need_no_hold(self):
        """Refuse when the local settings file says that the project is on hold (contract 12.189)."""
        local = read_json_file(self.project / ".issue-flow.hermes.local.json")
        hold = local.get("hold")
        if hold:
            fail("hold", f"this project is on hold: {hold['reason']}. {hold['by']} releases it with: "
                         f"projects.py set --slug {local['slug']} --release-hold")

    def kanban(self, step, *args):
        return run(step, [self.hermes_bin, "kanban", "--board", self.board, *args], self.project)

    def show(self, card, step="show"):
        out = self.kanban(step, "show", card, "--json")
        try:
            data = json.loads(out)
            data["task"]["status"]
        except (ValueError, KeyError, TypeError):
            fail(step, f"unexpected output for card {card}")
        return data

    def card_comment(self, card, text, existing=None):
        """Comment on a card unless the exact body is already there."""
        if len(text) > COMMENT_LIMIT:
            fail("card comment", f"{len(text)} characters; the limit is {COMMENT_LIMIT}")
        if existing and any((c.get("body") or "").strip() == text.strip() for c in existing):
            return
        # `--` keeps a text that starts with a dash from being read as a flag.
        self.kanban("card comment", "comment", card, *(["--"] if text.startswith("-") else []), text)

    def setting(self, key):
        return read_json_file(self.project / ".issue-flow.hermes.json").get(key)

    def model_for(self, tier, model, required=False):
        """Return `model`, else the model of `tier`, else None.

        A missing key is an error for `strong`, and for every tier when `required`.
        """
        if model:
            return model
        if not tier:
            return None
        key = TIER_KEYS[tier]
        value = read_json_file(self.project / ".issue-flow.hermes.json").get(key)
        if value:
            return value
        if required or tier == "strong":
            fail("model", f"tier {tier} needs {key} in .issue-flow.hermes.json")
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
                              capture_output=True, text=True,
                              stdin=subprocess.DEVNULL)

    def ensure_worktree(self, task, branch, base, remote):
        """Create `.worktrees/<task>` on `branch` from `base`; reuse it when it already is a
        worktree on that branch. Returns (path, base sha)."""
        tree = self.project / ".worktrees" / task
        recovery = branch.startswith(("issue/", "fix/")) and base == f"{remote}/{branch}"
        if tree.exists() and not recovery:
            current = subprocess.run(["git", "-C", str(tree), "branch", "--show-current"],
                                     capture_output=True, text=True,
                                     stdin=subprocess.DEVNULL)
            if current.returncode != 0 or current.stdout.strip() != branch:
                fail("worktree", f"{tree} exists and is not a worktree on {branch}")
            return (str(tree.resolve()),
                    self.git("worktree", "rev-parse", "--verify", f"{base}^{{commit}}").strip())
        info = self.worktree_script("create", "--task", task, "--branch", branch,
                                    "--base", base, "--remote", remote)
        return info["path"], info["base_sha"]

    def check_no_browser_card(self, own_title, own_assignee):
        """Exit 4 when a card of `if-explorer` or `if-verifier` is ready or running here.
        The card this call would create is not counted: a rerun finds it by its title and
        assignee, and the idempotency key then returns it."""
        try:
            cards = json.loads(self.kanban("browser check", "list", "--json"))
            if not isinstance(cards, list):
                raise ValueError
        except ValueError:
            fail("browser check", "`list --json` printed no JSON list")
        for card in cards:
            if (card.get("assignee") in BROWSER_ASSIGNEES
                    and card.get("status") in ("ready", "running")
                    and not (card.get("assignee") == own_assignee
                             and card.get("title") == own_title)):
                raise CardsError(f"browser check: card {card.get('id')} of {card.get('assignee')} "
                                 f"is {card.get('status')}; wait for it to finish", 4)

    def other_vendor(self, key, flag):
        """`{model, provider}` under KEY in `.issue-flow.hermes.json` (contract 12.19)."""
        value = self.setting(key)
        if (not isinstance(value, dict) or not isinstance(value.get("model"), str)
                or not value["model"].strip() or not isinstance(value.get("provider"), str)
                or not value["provider"].strip()):
            fail(flag, f"{flag} needs {key} with model and provider in .issue-flow.hermes.json")
        return value["model"].strip(), value["provider"].strip()

    def create_card(self, title, assignee, workspace, brief_file, skill, key, model,
                    branch=None, max_runtime=None, provider=None):
        # Always name the workspace (12.204): on a board that is bound to a project, Hermes
        # gives a card without one a worktree of that project.
        argv = ["create", title, "--assignee", assignee, "--workspace", workspace]
        if branch:
            argv += ["--branch", branch]
        argv += ["--body-file", brief_file, "--skill", skill, "--idempotency-key", key]
        if model:
            argv += ["--model", model]
        if provider:
            argv += ["--provider", provider]
        if max_runtime:
            argv += ["--max-runtime", max_runtime]
        argv.append("--json")
        out = self.kanban("create card", *argv)
        try:
            return json.loads(out)["id"]
        except (ValueError, KeyError, TypeError):
            fail("create card", "`create --json` printed no card id")


def check_brief(path):
    """Return the text of a brief that can go on a card. Refuse a long, empty or unfilled one."""
    text = read_text("brief", path)
    if len(text) > BODY_LIMIT:
        fail("brief", f"brief is {len(text)} characters; the limit is {BODY_LIMIT}")
    if not text.strip():
        fail("brief", "the brief is empty")
    mark = PLACEHOLDER_RE.search(CODE_RE.sub(" ", text))
    if mark:
        fail("brief", f"the brief has an unfilled placeholder: {mark.group()}")
    return text


def brief_criteria(text):
    """Return `[number, text]` for each numbered line under `criteria:`.

    A line with no number belongs to the criterion before it. The list ends at the next
    field of the brief: a line without indentation that starts with `name:`.
    """
    criteria, inside, indent = [], False, None
    for line in text.splitlines():
        if re.match(r"criteria:\s*$", line):
            inside = True
        elif inside and re.match(r"[A-Za-z]\w*:", line):
            break
        elif inside:
            item = CRITERION_RE.match(line)
            # A deeper numbered line is a step of one criterion, not a criterion.
            if item and (indent is None or len(item.group(1)) <= indent):
                indent = len(item.group(1))
                criteria.append([item.group(2), item.group(3)])
            elif criteria:
                criteria[-1][1] += "\n" + line
    return criteria


def check_card_brief(path, head_sha):
    """Check a checker brief and return its warnings (contract 12.27)."""
    text = check_brief(path)
    named = re.search(r"(?m)^[ \t]*headSha:(.*)$", text)
    if (not re.fullmatch(r"[0-9a-f]{40}(?:[0-9a-f]{24})?", head_sha) or not named
            or head_sha not in named.group(1).replace("`", " ").split()):
        fail("brief", f"the brief does not name the head commit {head_sha}")
    criteria = brief_criteria(text)
    if not criteria:
        fail("brief", "the brief has no numbered criteria")
    warnings = []
    for number, criterion in criteria:
        # Contract 12.184. A NUL keeps the place of a text in backquotes. "below `profiles/`"
        # names a path, so `above` and `below` are no pointer directly before that mark.
        marked = " ".join(CODE_RE.sub("\0", criterion).split())
        words = " ".join(marked.replace("\0", " ").split())
        found = [word for word in POINTER_WORDS
                 if (re.search(rf"\b{word}\b(?! ?\0)", marked, re.IGNORECASE)
                     if word in ("above", "below")
                     else re.search(rf"\b{word}\b", words, re.IGNORECASE))]
        found += [match.group() for match in (re.search(rf"\b{pattern}\b", words, re.IGNORECASE)
                                              for pattern in POINTER_PATTERNS) if match]
        warnings += [f"criterion {number} points at text that the checker does not have: "
                     f"\"{word}\"" for word in found]
    return warnings


def newest_pr_url(comments):
    """Return the time of the newest comment that the guard `active_pr` sees, or None."""
    now = int(time.time())
    # A comment without a time counts as new: to assign a card again does no harm.
    times = [c.get("created_at") or now for c in comments or []
             if PR_URL_RE.search(c.get("body") or "")]
    return max((t for t in times if t >= now - PR_URL_WINDOW), default=None)


def is_handoff(event):
    """Return True when the event lifts the guard `active_pr` (contract 12.27)."""
    if event.get("kind") in ("review_reopened", "changes_requested"):
        return True
    payload = event.get("payload") or {}
    # An unassign, a no-op assign and the default assignee of the board hand nothing over.
    return (event.get("kind") == "assigned" and bool(payload.get("assignee"))
            and "from" in payload and payload["from"] != payload["assignee"]
            and payload.get("source") != "kanban.default_assignee")


def guard_holds(data):
    """Return True when the guard `active_pr` holds this `ready` card (contract 12.41)."""
    newest = newest_pr_url(data.get("comments"))
    # Hermes needs a handoff strictly later than the comment.
    return newest is not None and not any(
        (e.get("created_at") or 0) > newest and is_handoff(e) for e in data.get("events") or [])


def held_reason(data):
    """Return why Hermes holds this `ready` card, or None (contract 12.195).

    The reason of Hermes comes first. The rule for `active_pr` is for the time before the first tick.
    """
    # Hermes lists the events from the oldest to the newest. Many share one second, so only the
    # place in the list says which one is later.
    events = data.get("events") or []
    guard = next((place for place in reversed(range(len(events)))
                  if events[place].get("kind") == "respawn_guarded"), None)
    if guard is not None and all(event.get("kind") in HOLD_SILENT_KINDS
                                 for event in events[guard + 1:]):
        reason = (events[guard].get("payload") or {}).get("reason")
        if reason and int(time.time()) - (events[guard].get("created_at") or 0) <= HOLD_WINDOW:
            return reason
    return "active_pr" if guard_holds(data) else None


def quota_times(data):
    """Return (end, reset) of the newest run that ended, when a quota ended it, else (None, None).

    Both are seconds since 1970. `reset` is the time that the provider named, or None.
    """
    ended = [run for run in data.get("runs") or [] if run.get("ended_at")]
    if not ended:
        return None, None
    # The sort keeps the order of the list for two ends in one second, as Hermes does by the id.
    newest = sorted(ended, key=lambda run: run["ended_at"])[-1]
    if newest.get("outcome") != "rate_limited":
        return None, None
    resets = (newest.get("metadata") or {}).get("quota_resets_at")
    return newest["ended_at"], resets if isinstance(resets, (int, float)) else None


def utc_text(seconds):
    return time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(seconds))


def held_until(data):
    """Return the UTC time at which the provider of the last run opens again, or None."""
    resets = quota_times(data)[1]
    return None if resets is None or resets <= time.time() else utc_text(resets)


def card_profile(data):
    """Return the assignee of the card, else the profile of its last run, else None."""
    return data["task"].get("assignee") or next(
        (r["profile"] for r in reversed(data.get("runs") or []) if r.get("profile")), None)


def require_profile(ctx, data, card, step):
    """Refuse a card that `requeue` cannot assign, because no run would start it."""
    if not card_profile(data):
        fail(step, f"card {card} has no assignee and no earlier run; assign it first: "
                   f"hermes kanban --board {ctx.board} assign {card} if-worker")


def requeue(ctx, card, status, reason, reassign=False):
    """Make Hermes start a card that is in `review`, `blocked` or `ready`.

    Hermes does not start a `ready` card with a recent pull request URL in a comment, until a
    later event hands the card over. `reopen-review` writes such an event, `unblock` does not.
    So a blocked or ready card with such a URL is unassigned and assigned again (contracts
    12.27 and 12.41). Only a blocked card needs `unblock`, and only it uses `reason` there.
    `reassign` unassigns and assigns also a card with no such URL, which lifts `blocker_auth`
    (contract 12.195).
    """
    data = ctx.show(card)
    newest = newest_pr_url(data.get("comments"))
    if newest is not None:
        # The event must be later than the comment, and Hermes counts whole seconds.
        pause(max(0, min(1, newest + 1 - time.time())))
    if status == "review":
        ctx.kanban("reopen-review", "reopen-review", card, "--reason", reason)
        return
    assigned = data["task"].get("assignee")
    # A run that failed between the two calls left the card without an assignee.
    profile = card_profile(data)
    if profile and (reassign or newest is not None or not assigned):
        if assigned:
            ctx.kanban("assign", "assign", card, "none")
        ctx.kanban("assign", "assign", card, profile)
    if status == "blocked":
        ctx.kanban("unblock", "unblock", card, "--reason", reason)


def card_note(step, header, findings_file):
    """Return the card comment of `escalate` or `step-up`: the header and the findings."""
    findings = read_text("findings", findings_file).strip() if findings_file else None
    text = header if findings is None else f"{header}\n\n{findings}"
    if len(text) > COMMENT_LIMIT:
        room = COMMENT_LIMIT - len(header) - 2
        if findings is not None and room >= 0:
            fail(step, f"the findings file has {len(findings)} characters; "
                       f"with this reason the limit is {room}")
        fail(step, f"card comment is {len(text)} characters; the limit is {COMMENT_LIMIT}")
    return text


def issue_title(ctx, n, slug):
    """Return the title of the issue, or the slug when the forge does not give it."""
    try:
        return forge.issue_title(ctx.project, n) or slug
    except forge.ForgeError:
        return slug  # The title is for the reader of the board. A launch does not need it.


def check_worker_limit(ctx, card=None, same_launch=None):
    """Refuse a command that would queue a worker at the limit (contract 12.49).

    `card` is the card of the command, which does not count. A `launch` has no card id yet and
    gives `same_launch(card)` instead. When the board has such a card, `create` gives it back
    and queues nothing, so the command passes. Call this before the first write of the command.
    Fail with exit code 4 at the limit.
    """
    limit = worker_limit(ctx)
    if limit is None:
        return
    cards = look(ctx, "limit").values()
    if same_launch and any(same_launch(c) and c["status"] != "archived" for c in cards):
        return
    count = sum(1 for c in cards if c.get("assignee") == "if-worker"
                and c["status"] in ("ready", "running") and c["id"] != card)
    if count >= limit:
        fail("limit", f"{count} worker cards are ready or running, and concurrency is {limit}; "
                      "wait for one of them and run the same command again", 4)


def worker_limit(ctx):
    """Return `concurrency` of the project, or None when no file sets it."""
    for name in (".issue-flow.local.json", ".issue-flow.json"):
        data = read_json_file(ctx.project / name)
        if "concurrency" in data:
            value = data["concurrency"]
            # `type`, because `True` is an `int`.
            if type(value) is not int or value < 1:
                fail("limit", f"concurrency in {name} is not a whole number of 1 or more")
            return value
    return None


def is_partial_launch(ctx, n, card, branch, brief, trace):
    """Return True when `card` comes from this launch, and the launch did not reach its end.

    The trace on the issue is the last write of a launch. The board does not print the key of a
    card, so the branch and the brief tell this launch from another card of the issue. Line ends at
    the end of the two texts do not count, because a PM can write the brief again from the card
    (12.115).
    """
    body = card.get("body") or ""
    if card.get("branch_name") != branch \
            or body.rstrip("\r\n") != brief.removeprefix("\ufeff").rstrip("\r\n"):
        return False
    # Round 3 uses another key even when the PM supplies its exact brief.
    if any(line.startswith("repairRound: ") for line in mark_lines(body).values()):
        return False
    return not any(c["body"].strip() == trace for c in forge_call(
        forge.comments, ctx.project, n, (trace,), f'the comment "{trace}"'))


def indented(text):
    """Return `text` with two spaces before each line but the first one (contract 12.122).

    The first line is of this script. The rest is the text of a person, and no line of it can then
    look like a mark. An empty line stays empty.
    """
    first, *rest = text.splitlines(keepends=True)
    return first + textwrap.indent("".join(rest), "  ")


def card_text(field, text, marks):
    """Return `text` as a card comment. A text that starts like a mark gets the line `field` first."""
    return indented(f"{field}\n{text}") if text.startswith(marks) else text


def mark_lines(body):
    """Return `{index: line}` of the lines of a brief where a mark can stand (contract 12.122).

    A session of a card and an older version write the text of a person without the two spaces.
    So the text below a field of `TEXT_FIELDS` is left out, until the next block of this script.
    """
    lines, found, text = (body or "").splitlines(), {}, False
    for i, line in enumerate(lines):
        if line.startswith(BLOCK_START) and "".join(lines[i + 1:i + 2]).startswith(
                ("repairRound: ", "previousCard: ")):
            text = False
        elif line.startswith(TEXT_FIELDS):
            text = True
        if not text:
            found[i] = line
    return found


def comment_mark(comment, name):
    """Return the value of the first line `<name>: ` in the comment of a round, or None.

    A session of a card can write the findings of a person below the lines of the script.
    """
    return next((line.removeprefix(f"{name}: ") for line in comment["body"].splitlines()
                 if line.startswith(f"{name}: ")), None)


def card_branch(task):
    """Return the branch of a worker card, or "" when nothing names it (contract 12.118).

    `kanban_create` has no parameter for the branch. So a card that a session of a card made has it
    only in the line `branch: ` of its brief. The findings can quote such a line.
    """
    if task.get("branch_name"):
        return task["branch_name"]
    for line in mark_lines(task.get("body")).values():
        words = line.split()
        if line.startswith("branch:") and len(words) > 1:
            return words[1]
    return ""


def same_worker(n, branch, tree):
    """Return a function that tells whether a card is a worker card of this work.

    One issue has one worker, whatever the slug. A tracking issue can have more than one fix
    worker, so for a fix only the same branch counts. The worktree counts in both cases.
    """
    fix = branch.startswith("fix/") or Path(tree).name.startswith("fix_")

    def same(card):
        # The brief of a checker can name the branch, too. An unassigned worker card still counts.
        if card.get("assignee") not in (None, "if-worker"):
            return False
        name = card_branch(card)
        return ((bool(name) and name == branch) if fix else name.startswith(f"issue/{n}-")) \
            or card.get("workspace_path") == tree
    return same


def open_cards(cards, same):
    """Return each card of `cards` that `same` accepts and that can still run."""
    return [c for c in cards.values() if same(c) and c["status"] not in ("done", "archived")]


def open_launch(ctx, n, same_launch, branch, brief, note):
    """Return the open card of this launch when only its last steps are missing, else None.

    Fail when the issue has another open worker card (contract 12.113). The key does not find
    each one: repair round 3 and a session of a card use another key. A second card would work in
    the same worktree.
    """
    found = None
    for task in open_cards(look(ctx, "launch"), same_launch):
        if not is_partial_launch(ctx, n, task, branch, brief, f"{note}{task['id']}"):
            fail("launch", f"issue #{n} has the open card {task['id']} in {task['status']}; "
                           "send it the answer, or archive it first", 2)
        found = found or task
    return found


def set_in_progress(ctx, n):
    """Set `status:in-progress` on an issue with `status:ready` or no status label (12.114).

    Another label is newer than the launch: the card can have a verdict or a question already.
    """
    found = [name for name in forge_call(forge.labels, ctx.project, n)
             if name.startswith("status:")]
    if found in ([], ["status:ready"]):
        forge_call(forge.status_set, ctx.project, n, "status:in-progress")


def cmd_launch(ctx, args):
    brief = check_brief(args.brief_file)
    n = args.issue
    if args.fix:
        # A fix worker on the integration branch: `--issue` is the tracking issue.
        branch, task = f"fix/{n}-{args.slug}", f"fix_{n}_{args.slug}"
        key, title = f"if-fix:{n}:{args.slug}", f"fix #{n} {args.slug}"
        note = "fix worker launched: "
    else:
        branch, task = f"issue/{n}-{args.slug}", f"worker_{n}"
        key, title = f"if-issue:{n}", None
        note = "worker launched: "
    provider = None
    if args.design:
        if args.tier or args.model:
            fail("design", "give --design without --tier and --model")
        model, provider = ctx.other_vendor("designWorker", "--design")
    else:
        model = ctx.model_for(args.tier, args.model, required=True)
    tree = str(ctx.project / ".worktrees" / task)
    same_launch = same_worker(n, branch, tree)
    found = open_launch(ctx, n, same_launch, branch, brief, note)
    if found:
        # The card can have another key, and then `create` would make a second one (12.114).
        # This starts no worker, so the worker limit does not count.
        card, path = found["id"], found.get("workspace_path") or tree
        model, provider = found.get("model_override"), found.get("provider_override")
        # The worker can have commits by now. The start of its work is still the common commit.
        base_sha = ctx.git_ok("merge-base", branch, args.base).stdout.strip() or None
        if not args.fix:
            set_in_progress(ctx, n)
    else:
        check_worker_limit(ctx, same_launch=same_launch)
        title = args.title or title or f"#{n} {issue_title(ctx, n, args.slug)}"
        path, base_sha = ctx.ensure_worktree(task, branch, args.base, args.remote)
        card = ctx.create_card(title, "if-worker", f"worktree:{path}",
                               args.brief_file, "issue-flow-worker", key, model,
                               branch=branch, max_runtime=args.max_runtime, provider=provider)
        # The key returns an earlier card of this issue. A finished one cannot run again.
        status = ctx.show(card)["task"]["status"]
        if status in ("done", "archived"):
            fail("create card", f"card {card} of issue {n} is {status}; archive it "
                                "(`hermes kanban archive`) before a new launch")
        if not args.fix:
            forge_call(forge.status_set, ctx.project, n, "status:in-progress")
    forge_call(forge.comment, ctx.project, n, f"{note}{card}", once=True)
    out = {"card": card, "issue": n, "branch": branch, "worktree": path,
           "baseSha": base_sha, "model": model}
    if provider:
        out["provider"] = provider
    return out


def remove_check_tree(ctx, n, second=False):
    tree = ctx.project / ".worktrees" / f"{'check2' if second else 'check'}_{n}"
    if tree.exists():
        ctx.git("remove check worktree", "worktree", "remove", "-f", "-f", str(tree))


def refuse_changed_brief(ctx, title, brief_file):
    """Fail when a card of `title` holds another text than the brief (contract 12.41).

    `create` gives such a card back and drops the new brief without a word.
    """
    # `create` drops a byte order mark, so the mark is not a change.
    brief = read_text("brief", brief_file).removeprefix("\ufeff")
    for card, task in look(ctx, "brief").items():
        if task.get("title") == title and task["status"] != "archived" \
                and task.get("body") != brief:
            fail("brief", f"card {card} checks this commit with another brief; archive it "
                          f"first: hermes kanban --board {ctx.board} archive {card}")


def cmd_check(ctx, args):
    if args.tier == "light":
        fail("tier", "tier light is not allowed for a check")
    n, sha = args.issue, args.head_sha
    warnings = check_card_brief(args.brief_file, sha)
    extra = {"warnings": warnings} if warnings else {}
    if args.second:
        # The same check on the model of another vendor (contract 12.19): its own worktree,
        # card and key, so that it runs beside the first check of the same commit.
        if args.tier or args.model:
            fail("second", "give --second without --tier and --model")
        model, provider = ctx.other_vendor("secondCheck", "--second")
        title = f"check2 #{n} @{sha[:7]}"
        refuse_changed_brief(ctx, title, args.brief_file)
        remove_check_tree(ctx, n, second=True)
        info = ctx.worktree_script("create", "--task", f"check2_{n}", "--detach", sha)
        card = ctx.create_card(title, "if-checker", f"dir:{info['path']}",
                               args.brief_file, "issue-flow-checker", f"if-check2:{n}:{sha}",
                               model, provider=provider)
        return {"card": card, "issue": n, "worktree": info["path"], "headSha": sha,
                "model": model, "provider": provider, "second": True, **extra}
    model = ctx.model_for(args.tier, args.model, required=True)
    title = f"check #{n} @{sha[:7]}"
    refuse_changed_brief(ctx, title, args.brief_file)
    remove_check_tree(ctx, n)
    info = ctx.worktree_script("create", "--task", f"check_{n}", "--detach", sha)
    card = ctx.create_card(title, "if-checker", f"dir:{info['path']}",
                           args.brief_file, "issue-flow-checker", f"if-check:{n}:{sha}", model)
    return {"card": card, "issue": n, "worktree": info["path"], "headSha": sha, "model": model,
            **extra}


def cmd_check_verdict(ctx, args):
    data = ctx.show(args.card)
    status = data["task"]["status"]
    if status != "done":
        raise CardsError(f"show: card {args.card} is {status}, not done", 2)
    runs = data.get("runs") or []
    last = runs[-1] if runs else {}
    remove_check_tree(ctx, args.issue, second=args.second)
    summary = last.get("summary") or data.get("latest_summary")
    scratch = drop_scratch(ctx, data, args.card)
    warnings = scratch.pop("warnings", [])
    if summary and summary != NEUTRAL_SUMMARY:
        warnings.insert(0, f"the summary of check card {args.card} is not the neutral text of "
                           "12.53; a later check can read it")
    return {"card": args.card, "issue": args.issue, "verdict": last.get("metadata"),
            "summary": summary, **scratch, **({"warnings": warnings} if warnings else {})}


def require_status(data, card, allowed):
    status = data["task"]["status"]
    if status not in allowed:
        if status == "triage":
            raise CardsError(f"show: card {card} is triage; a second block of the same kind put "
                             "it there, so use cards.py answer", 2)
        raise CardsError(f"show: card {card} is {status}; expected {' or '.join(allowed)}", 2)
    return status


def continued_mark(command):
    """Return the comment on a card in `triage` that `command` replaces with a new one."""
    return f"{CONTINUED}{command}"


def marked_command(data):
    """Return the command whose mark the card has, or None. The first mark counts."""
    bodies = [(c.get("body") or "").strip() for c in data.get("comments") or []]
    return next((command for body in bodies for command in ("answer", "step-up", "escalate")
                 if body == continued_mark(command)), None)


def needs_new_card(data, command):
    """Return True when `command` has to go on with a new card (contract 12.122).

    Hermes cannot queue a card in `triage`. The archived card with the mark of the same command is
    such a card, too: an earlier run of the command stopped after the archive.
    """
    status = data["task"]["status"]
    return status == "triage" or status == "archived" and marked_command(data) == command


def refuse_half_done(ctx, args, data):
    """Fail with exit code 2 when another command stopped on this card (contract 12.122).

    That command has the text of the PM for the new card. If this one took its place, a rerun of
    the first one would find the new card and drop its text.
    """
    task, command = data["task"], marked_command(data)
    if command in (None, args.command) or task["status"] not in ("triage", "archived"):
        return
    if task["status"] == "archived":
        made = next_card(ctx, args)
        # The comment `worker launched: ` is the end of the command.
        if made and launch_trace(ctx, args, card_branch(task), made["id"])[1]:
            return
    raise CardsError(f"show: card {args.card} is {task['status']}; cards.py {command} stopped "
                     "before its end, so run that command again with the same arguments", 2)


def round_comments(ctx, issue, branch):
    """Return the comments that count as a repair round, oldest first (contract 12.110).

    `forge.comments` gives only the comments of people with write access. It fails when an
    access could not be read (contract 12.113).
    """
    found = [c for c in forge_call(forge.comments, ctx.project, issue,
                                   ("repair round ", *OTHER_ROUND_PREFIXES),
                                   "the repair rounds")
             if ROUND_RE.match(c["body"]) or c["body"].startswith(OTHER_ROUND_PREFIXES)]
    # The issue of a fix worker is the tracking issue. It has the rounds of other workers, too.
    if branch.startswith("fix/"):
        return [c for c in found if comment_mark(c, "branch") == branch]
    return found


def other_provider(ctx, provider, step="rework"):
    """Return (model, provider) of the provider that does not run the card, or None without one.

    The provider None is the main one: such a card has no provider of its own. `step` names the
    command in the message on a wrong setting.
    """
    if provider:
        strong = ctx.setting("modelStrong")
        return (strong, None) if strong else None
    if ctx.setting("designWorker") is None:
        return None
    return ctx.other_vendor("designWorker", step)


def quota_switches(ctx, issue, branch):
    """Return the comments of `quota-switch` on the issue (contract 12.202).

    As for the rounds, a fix worker has only the ones of its own branch.
    """
    found = forge_call(forge.comments, ctx.project, issue, (QUOTA_PREFIX,), "the quota switches")
    if branch.startswith("fix/"):
        return [c for c in found if comment_mark(c, "branch") == branch]
    return found


def refuse_moved_card(ctx, step, issue, data, rounds):
    """Fail when the card was moved for a quota (contract 12.202). It has no other tier there.

    `rounds` has the comments that count as a round. After the last one, `rework` would refuse the
    card, too, so the message on the rounds comes first.
    """
    task = data["task"]
    # A card that did not end its run has no findings. The command names its status instead.
    if task["status"] not in ("review", "blocked", "triage"):
        return
    provider, branch = task.get("provider_override"), card_branch(task)
    # A card from `answer` goes on for the card that the comment names. A switch that stopped
    # before `set-model` moved nothing, so the card must be on the provider of the comment.
    cards, now = (task["id"], *previous_cards(task)), provider or MAIN_PROVIDER
    if not any(comment_mark(c, "card") in cards and comment_mark(c, "provider") == now
               for c in quota_switches(ctx, issue, branch)):
        return
    refuse_round(ctx, step, issue, len(rounds), provider, branch)
    fail(step, f"card {task['id']} was moved to {now} for a quota, so it has no other tier; "
               "send the findings with cards.py rework")


def refuse_round(ctx, step, issue, used, provider, branch):
    """Fail with exit code 3 when the issue has had its last round. Return the last number."""
    limit = 3 if other_provider(ctx, provider) else 2
    if used >= limit:
        # The issue of a fix worker is the tracking issue, and its label is the one of the batch.
        label = ("keep the label of the tracking issue" if branch.startswith("fix/")
                 else "set status:needs-feedback")
        fail(step, f"#{issue} has had {used} of {limit} repair rounds; {label} and ask the "
                   "operator", 3)
    return limit


def is_open_round(data, comment):
    """Return True when `comment` starts a step of this card and the card did not run since then.

    A step is a repair round, a tier step, an escalation or a checkpoint (contract 12.123).

    The number of runs decides, and no comment on the card does: Hermes writes the comment of an
    `unblock` also when that `unblock` fails.
    """
    return (comment_mark(comment, "card") == data["task"]["id"]
            and comment_mark(comment, "runs") == str(len(data.get("runs") or [])))


def round_text(data, first_line):
    """Return the issue comment of a step. Its last lines tell a rerun from the next step.

    `first_line` can end with the reason of a person, and a reason can have more than one line.
    """
    task = data["task"]
    return (f"{indented(first_line)}\n\ncard: {task['id']}\nbranch: {card_branch(task) or 'none'}\n"
            f"runs: {len(data.get('runs') or [])}")


def is_half_step(data, comment, command, first_line, target):
    """Return True when an older version posted `comment` and stopped before `set-model` (12.118).

    `command` is the subcommand of the step. Its comment starts with `first_line` and has no line
    `runs: `, so the model and the status of the card decide: a step that reached the card changed
    its model to `target`.
    """
    task = data["task"]
    return (comment["body"].strip().splitlines()[0] == first_line
            and comment_mark(comment, "runs") is None
            and comment_mark(comment, "card") in (None, task["id"])
            and (task["status"] in ("review", "blocked") or needs_new_card(data, command))
            and task.get("model_override") != target)


def previous_cards(task):
    """Return the ids in the lines `previousCard: ` of the card body."""
    return [line.removeprefix("previousCard: ").strip()
            for line in mark_lines(task.get("body")).values() if line.startswith("previousCard: ")]


def is_round_card(card, old, k):
    """Return True when `card` is the new card of round `k` for the card `old`."""
    return old in previous_cards(card) and any(
        line.startswith(f"repairRound: {k} of ") for line in mark_lines(card.get("body")).values())


def is_next_card(card, old):
    """Return True when this script made `card` to go on for the card `old` in `triage`.

    A card that a session of a card made has no branch of its own. The brief of a card that was
    replaced twice has two lines `previousCard: `, and the last one names the card before it.
    """
    return bool(card.get("branch_name")) and previous_cards(card)[-1:] == [old]


def next_card(ctx, args):
    """Return the card that goes on for the card of the command, or None."""
    return next((c for c in look(ctx, args.command).values() if is_next_card(c, args.card)), None)


def card_that_can_run(command, made, what):
    """Return the first card of `made` that can still run, or None when `made` is empty.

    `made` has the new cards of an earlier run of `command`, and `what` names their work. Fail with
    exit code 2 when each of them is `done` or `archived`: nothing can queue such a card, so a
    rerun must not report a queue (contract 12.123).
    """
    found = next((c for c in made if c["status"] not in ("done", "archived")), None)
    if made and not found:
        raise CardsError(f"{command}: the card {made[-1]['id']} {what} is {made[-1]['status']}; "
                         "launch the issue again or ask the operator", 2)
    return found


def refuse_open_card(ctx, args, task, own=lambda card: False):
    """Fail with exit code 2 when another open worker card has this work (contract 12.118, 12.121).

    Each command that queues a worker card again calls this before its first write. A session of
    a card gives each further run a new card. When it stopped before the comment
    `worker launched: `, a start of the old card would put two workers into one worktree.
    `own(card)` tells whether an earlier run of the same command made `card`. A rerun finishes it.
    """
    command, issue = args.command, args.issue
    cards = look(ctx, command)
    # Such a session cannot archive the card that it replaced, so that card stays in `review`,
    # `blocked` or `triage` for good. It is no reason to refuse the newer card.
    replaced, todo = set(), [task]
    while todo:
        new = [c for c in previous_cards(todo.pop()) if c not in replaced]
        replaced.update(new)
        todo += [cards[c] for c in new if c in cards]
    tree = task.get("workspace_path") or str(ctx.project / ".worktrees" / f"worker_{issue}")
    same = same_worker(issue, card_branch(task), tree)
    for card in open_cards(cards, lambda c: same(c) or task["id"] in previous_cards(c)):
        if card["id"] == task["id"] \
                or card["id"] in replaced and card["status"] in ("review", "blocked", "triage"):
            continue
        # A card that this script made has a branch of its own.
        if card.get("branch_name") and own(card):
            continue
        found = f"issue #{issue} has the open card {card['id']} in {card['status']}"
        # With its comment, no step of Phase 0 is left, so that message would lead nowhere (12.127).
        traces = (f"worker launched: {card['id']}", f"fix worker launched: {card['id']}")
        if any(c["body"].strip() in traces for c in forge_call(
                forge.comments, ctx.project, issue, traces, f'the comment "{traces[0]}"')):
            fail(command, f"{found}, and its comment is there; archive the one of the two cards that "
                          "does not go on", 2)
        fail(command, f"{found}; write its missing comment first, as SKILL.md Phase 0 step 12 says", 2)


def refuse_stopped_step(ctx, args, data):
    """Fail with exit code 2 when another command posted its step and stopped (contract 12.123).

    `step-up` and `escalate` post their comment on the issue first. If this command started the
    card then, the step would count and the card would never get it. The number of runs decides
    whether the step is over, as in `is_open_round`.
    """
    task = data["task"]
    if task["status"] not in ("review", "blocked", "triage"):
        return
    newest = round_comments(ctx, args.issue, card_branch(task))[-1:]
    if not newest or ROUND_RE.match(newest[0]["body"]) or not is_open_round(data, newest[0]):
        return
    command = "step-up" if newest[0]["body"].startswith(STEP_PREFIX) else "escalate"
    if command == args.command:
        return
    # A session of a card gives the step to a new card. When that card is open, it is the one to
    # look at, and `command` would refuse the old card, too.
    refuse_open_card(ctx, args, task)
    raise CardsError(f"show: cards.py {command} stopped before its end on card {args.card}, so run "
                     "that command again with the same arguments", 2)


def refuse_other_issue(args, branch):
    """Fail when the branch of a worker belongs to another issue than the one of the command."""
    if (branch.startswith(("issue/", "fix/"))
            and not branch.startswith((f"issue/{args.issue}-", f"fix/{args.issue}-"))):
        fail(args.command, f"card {args.card} has the branch {branch}, "
                           f"not a branch of issue #{args.issue}")


def cmd_rework(ctx, args):
    """Start the next repair round, or with `--conflict` a run that is no round (12.110)."""
    data = ctx.show(args.card)
    task = data["task"]
    model, provider = task.get("model_override"), task.get("provider_override")
    branch = card_branch(task)
    refuse_other_issue(args, branch)
    refuse_half_done(ctx, args, data)
    refuse_stopped_step(ctx, args, data)
    k, limit, resumed = 0, 0, False
    allowed = ("review", "blocked")
    if not args.conflict:
        rounds = round_comments(ctx, args.issue, branch)
        resumed = (bool(rounds) and bool(ROUND_RE.match(rounds[-1]["body"]))
                   and is_open_round(data, rounds[-1]))
        k = len(rounds) + (not resumed)
        if resumed and k > 2:
            allowed += ("archived",)  # Round 3 archives the card before it makes the new one.
    status = require_status(data, args.card, allowed)
    refuse_open_card(ctx, args, task,
                     lambda c: resumed and k > 2 and is_round_card(c, args.card, k))
    if not args.conflict:
        limit = refuse_round(ctx, "rework", args.issue, k - 1, provider, branch)
    findings = read_text("findings", args.findings_file).strip()
    if len(findings) > COMMENT_LIMIT:
        fail("findings", f"{len(findings)} characters; the limit is {COMMENT_LIMIT}")
    if k > 2:
        return other_provider_round(ctx, args, data, k, limit, findings, resumed)
    # Findings that quote a mark at their start are no mark on the card (contract 12.122).
    findings = card_text("findings:", findings, (CONTINUED, "crossCheck: "))
    if len(findings) > COMMENT_LIMIT:
        fail("findings", f"{len(findings)} characters; the limit is {COMMENT_LIMIT}")
    if status == "blocked":
        require_profile(ctx, data, args.card, "rework")
    # A card on another provider is on the strong model of that provider already.
    target = ctx.model_for("strong", None) if k == 2 and not provider else model
    check_worker_limit(ctx, args.card)
    if k and not resumed:
        forge_call(forge.comment, ctx.project, args.issue, round_text(
            data, f"repair round {k} of {limit}: {target or 'the model of the profile'}"), once=True)
    if target != model:
        ctx.kanban("set-model", "set-model", args.card, target)
    ctx.card_comment(args.card, findings, data.get("comments"))
    requeue(ctx, args.card, status, f"repair round {k} of {limit}" if k else "merge conflict")
    out = {"card": args.card, "issue": args.issue, "requeued": True}
    return {**out, "round": k, "of": limit, "model": target, "provider": provider} if k else out


def refuse_unpushed(ctx, step, tree, branch, remote):
    """Fail when the tree or the local branch has work that the remote does not have.

    Return the ref with the head of the branch: the tracking branch of the remote branch, or the
    local branch when the worker did not push yet.
    """
    local, ref = f"refs/heads/{branch}", f"refs/remotes/{remote}/{branch}"
    has_local = ctx.git_ok("show-ref", "--verify", "--quiet", local).returncode == 0
    pushed = ref
    # Exit code 2 means that the remote answered and has no such branch.
    if ctx.git_ok("ls-remote", "--exit-code", "--heads", remote, local).returncode == 2:
        if not has_local:
            fail(step, f"the branch {branch} is not on {remote} and not in this repository")
        ref, pushed = local, f"--remotes={remote}"
    else:
        ctx.git(step, "fetch", "-q", remote, f"+{local}:{ref}")
    if tree.exists():
        at = ["git", "-C", str(tree)]
        # Another branch in the tree would stop this command after the archive.
        current = run(step, [*at, "branch", "--show-current"]).strip()
        if current != branch:
            fail(step, f"the worktree {tree} is on {current or 'no branch'}, not on {branch}")
        if run(step, [*at, "status", "--porcelain"]).strip():
            fail(step, f"the worktree {tree} has changes that are not committed; "
                       "commit and push them first")
    if has_local:
        count = ctx.git(step, "rev-list", "--count", local, "--not", pushed).strip()
        if count != "0":
            fail(step, f"the branch {branch} has {count} "
                       f"{'commit' if count == '1' else 'commits'} not on {remote}; push first")
    return ref


def with_cross_check(brief, comments):
    """Return the brief with the newest `crossCheck: ` line of the card comments (12.113).

    The new card has no comment of the old one, and its worker stops without this line. When the
    brief has no such line, the line comes above the first text of a person, else at the end.
    """
    lines = [c["body"].splitlines()[0].rstrip() for c in comments or []
             if (c.get("body") or "").startswith("crossCheck: ")]
    if not lines:
        return brief
    rows = brief.splitlines(keepends=True)
    for i, line in mark_lines(brief).items():
        if line.startswith("crossCheck:"):
            rows[i] = lines[-1] + rows[i].removeprefix(line)
            return "".join(rows)
    for i, row in enumerate(rows):
        if row.startswith(TEXT_FIELDS):
            return "".join([*rows[:i], f"{lines[-1]}\n", *rows[i:]])
    return f"{brief}\n{lines[-1]}"


def worker_branch(args, task):
    """Return the branch of the card. Fail when it is not the branch of a worker.

    Without any branch, exit code 2 and the message name the next step (contract 12.129).
    """
    branch = card_branch(task)
    if not branch:
        fail(args.command, f"card {args.card} has no branch and no line \"branch: \" in its brief; "
                           "archive it and launch the issue again", 2)
    if not branch.startswith(("issue/", "fix/")):
        fail(args.command, f"card {args.card} has the branch {branch}, not the branch of a worker")
    return branch


def replace_card(ctx, args, data, lines, key_end, model, provider, before, word="findings",
                 answer=None):
    """Archive the card and make a new one for the same work (contracts 12.110 and 12.122).

    The branch, the worktree, the title and the time limit stay. The new brief is the old one and
    `lines`. `before` writes what the command posts before the archive. `word` names the text of
    the PM in a message. `answer` can start with the newest `crossCheck: ` line, although the card
    does not have it as a comment. A refusal comes before the first write. Return (card id,
    worktree).
    """
    task, step = data["task"], args.command
    branch = card_branch(task)
    name, key = f"worker_{args.issue}", f"if-issue:{args.issue}"
    if branch.startswith("fix/"):
        slug = branch.removeprefix(f"fix/{args.issue}-")
        name, key = f"fix_{args.issue}_{slug}", f"if-fix:{args.issue}:{slug}"
    old_brief = with_cross_check((task.get("body") or "").strip(),
                                 [*(data.get("comments") or []), {"body": answer}])
    brief = f"{old_brief}\n\n{lines}\n"
    if len(brief) > BODY_LIMIT:
        fail(step, f"the new brief has {len(brief)} characters; the limit is {BODY_LIMIT}; "
                   f"shorten the {word} or the body of card {args.card}")
    tree = ctx.project / ".worktrees" / name
    ref = refuse_unpushed(ctx, step, Path(task.get("workspace_path") or tree), branch, args.remote)
    check_worker_limit(ctx, args.card)
    before()
    if task["status"] != "archived":
        ctx.kanban("archive", "archive", args.card)
    # Hermes removes the tree of an archived card when its work is on the remote.
    path, _ = ctx.ensure_worktree(name, branch, ref, args.remote)
    # An older local branch can be there. It has no commit of its own (`refuse_unpushed`).
    run(step, ["git", "-C", str(path), "merge", "-q", "--ff-only", ref])
    seconds = task.get("max_runtime_seconds")
    with tempfile.TemporaryDirectory(prefix="cards-") as tmp:
        body = Path(tmp) / "brief.md"
        body.write_text(brief, encoding="utf-8")
        card = ctx.create_card(
            task.get("title") or f"#{args.issue}", "if-worker", f"worktree:{path}", str(body),
            "issue-flow-worker", f"{key}:{key_end}", model, branch=branch, provider=provider,
            max_runtime=str(seconds) if seconds else None)
    return card, path


def launch_trace(ctx, args, branch, card):
    """Return the last comment of a new card, and whether the issue has it already."""
    trace = f"{'fix ' if branch.startswith('fix/') else ''}worker launched: {card}"
    return trace, any(c["body"].strip() == trace for c in forge_call(
        forge.comments, ctx.project, args.issue, (trace,), f'the comment "{trace}"'))


def other_provider_round(ctx, args, data, k, limit, findings, resumed):
    """Go on with a new card on the other provider. The branch and the pull request stay."""
    task = data["task"]
    branch = worker_branch(args, task)
    # A rerun must not make a second card, also when the first one is archived by now.
    found = [c for c in look(ctx, "rework").values()
             if is_round_card(c, args.card, k)] if resumed else []
    # The pull request of a finished card can be merged by now, so this look comes before that one.
    made = card_that_can_run("rework", found, f"of repair round {k}")
    pr = forge_call(forge.pr_of_branch, ctx.project, branch)
    if pr is None or pr["state"] != "OPEN":
        fail("rework", f"branch {branch} has no open pull request")
    model, provider = other_provider(ctx, task.get("provider_override"))
    if made:
        card, path = made["id"], made.get("workspace_path")
    else:
        def before():
            if not resumed:
                forge_call(forge.comment, ctx.project, args.issue,
                           round_text(data, f"repair round {k} of {limit}: {model}"), once=True)
        card, path = replace_card(
            ctx, args, data,
            "This is not a first run. Continue the branch and its pull request.\n"
            f"repairRound: {k} of {limit}\npullRequest: #{pr['number']}\n"
            f"previousCard: {args.card}\n" + indented(f"findings:\n{findings}"), f"round{k}", model,
            provider, before)
    trace, complete = launch_trace(ctx, args, branch, card)
    # With its trace, round 3 is complete. A new card that ran since then has had its round.
    # Without it, only the trace is missing, whatever the new card did.
    if made:
        if complete and made["status"] in READY_STATUSES:
            refuse_round(ctx, "rework", args.issue, k, task.get("provider_override"), branch)
        if not complete and not branch.startswith("fix/"):
            set_in_progress(ctx, args.issue)
    forge_call(forge.comment, ctx.project, args.issue, trace, once=True)
    return {"card": card, "issue": args.issue, "requeued": True, "round": k, "of": limit,
            "model": model, "provider": provider, "previousCard": args.card, "branch": branch,
            "pr": pr["number"], "worktree": path}


def card_after(ctx, args, data):
    """Return the card that an earlier run of this command made for the card, or None (12.123).

    `answer`, `step-up` and `escalate` call this before they count the rounds. The new card can
    have had more rounds by now, and their count says nothing about this step. Fail with exit code
    2 when the new card cannot run, or when it has gone on with its work.
    """
    made = next_card(ctx, args)
    if made:
        branch = worker_branch(args, data["task"])
        # `done` and `archived` come first, so the message does not depend on the last comment.
        card_that_can_run(args.command, [made], f"that goes on for card {args.card}")
        if made["status"] in READY_STATUSES and launch_trace(ctx, args, branch, made["id"])[1]:
            raise CardsError(f"show: card {args.card} is archived; card {made['id']} has gone on "
                             "with its work", 2)
    return made


def go_on_from_triage(ctx, args, data, made, text, model, provider=None, note=None, label=None,
                      answer=None):
    """Do the work of `answer`, `step-up` or `escalate` on a new card (contract 12.122).

    `made` is the result of `card_after`. `text` stands at the end of the new brief. Only its first
    line starts with a word of this script. `note` is the issue comment of the step, or None when
    the command posts none or has posted it. `label` is the status label to set, or None. `answer`
    is the text of `answer`. Return the id of the new card. A rerun finds the card of the earlier
    run and writes only what is missing.
    """
    task, old = data["task"], args.card
    branch = worker_branch(args, task)
    refuse_open_card(ctx, args, task, lambda c: is_next_card(c, old))
    if made:
        card = made["id"]
    else:
        pr = forge_call(forge.pr_of_branch, ctx.project, branch)
        has_pr = pr is not None and pr["state"] == "OPEN"

        def before():
            if note:
                forge_call(forge.comment, ctx.project, args.issue, note, once=True)
            # Only this comment tells a rerun that the archived card waits for its new one.
            ctx.card_comment(old, continued_mark(args.command), data.get("comments"))
        card, _ = replace_card(
            ctx, args, data,
            f"This is not a first run. Continue the branch{' and its pull request' if has_pr else ''}."
            " Read the comments of the previous card with kanban_show, too.\n"
            f"previousCard: {old}\n" + (f"pullRequest: #{pr['number']}\n" if has_pr else "")
            + indented(text), f"after:{old}", model, provider, before,
            word="answer" if args.command == "answer" else "findings", answer=answer)
    trace, complete = launch_trace(ctx, args, branch, card)
    # The new card can have run since an earlier run made it. Then its worker can have opened the
    # pull request, and `status:in-review` is newer than `label`.
    if label and (not made or not complete and made["status"] in ("ready", "running")
                  and "status:in-review" not in forge_call(forge.labels, ctx.project, args.issue)):
        forge_call(forge.status_set, ctx.project, args.issue, label)
    forge_call(forge.comment, ctx.project, args.issue, trace, once=True)
    return card


def cmd_checkpoint(ctx, args):
    text = args.remaining
    if "\n" in text or "\r" in text:
        fail("remaining", "TEXT must be one line")
    data = ctx.show(args.card)
    refuse_other_issue(args, card_branch(data["task"]))
    refuse_half_done(ctx, args, data)
    refuse_stopped_step(ctx, args, data)
    require_status(data, args.card, ("review",))
    refuse_open_card(ctx, args, data["task"])
    check_worker_limit(ctx, args.card)
    existing = forge_call(forge.comments, ctx.project, args.issue, ("checkpoint ",),
                          "the checkpoints")
    # The issue of a fix worker is the tracking issue. It has the checkpoints of other fix workers,
    # too, and they must not use up the limit of this one. A comment that only talks about a
    # checkpoint has no number, and it must not do so either (contract 12.138).
    branch = card_branch(data["task"])
    if branch.startswith("fix/"):
        existing = [c for c in existing
                    if CHECKPOINT_RE.match(c["body"]) and comment_mark(c, "branch") == branch]
    # A rerun after a failure part-way finds the comment of this card, and the card did not run
    # since then (contract 12.123).
    mine = [m for m in (CHECKPOINT_RE.match(c["body"]) for c in existing if is_open_round(data, c))
            if m]
    if mine:
        k = int(mine[-1][1])
    else:
        k = 1 + len(existing)
        forge_call(forge.comment, ctx.project, args.issue,
                   round_text(data, f"checkpoint {k}: {text}, replacement spawned"), once=True)
    ctx.card_comment(args.card, f"checkpoint {k}: continue from the pushed branch. "
                                f"Remaining: {text}", data.get("comments"))
    requeue(ctx, args.card, "review", f"checkpoint {k}")
    return {"card": args.card, "issue": args.issue, "k": k}


def cmd_escalate(ctx, args):
    data = ctx.show(args.card)
    refuse_other_issue(args, card_branch(data["task"]))
    refuse_half_done(ctx, args, data)
    refuse_stopped_step(ctx, args, data)
    from_triage = needs_new_card(data, "escalate")
    made = card_after(ctx, args, data) if from_triage else None
    provider = data["task"].get("provider_override")
    rounds = round_comments(ctx, args.issue, card_branch(data["task"]))
    # Taken from the rounds, so a fix worker counts only the comments of its own branch (12.143).
    done = [c for c in rounds if c["body"].startswith(ESCALATED_PREFIXES)]
    text = card_note("escalation", f"escalation: {args.reason}", args.findings_file)
    # A rerun after a failure part-way finds the issue comment of this card, and the card did
    # not run since then. Each other command points here for it (12.123), so it counts also beside
    # the comment of another card. Else no command would take the card. Any other escalation
    # comment means the issue, or this fix worker, had its one escalation.
    # With its new card, the step has its comment already, whatever came after it.
    # After a later round, the comment of an older version is over: that round started the card.
    target = args.model or ctx.setting("modelStrong")
    resumed = made is not None or any(is_open_round(data, c) for c in done) or (
        len(done) == 1 and rounds[-1:] == done
        and is_half_step(data, done[0], "escalate", f"escalated: {args.reason}", target))
    if not resumed:
        refuse_moved_card(ctx, "escalation", args.issue, data, rounds)
        # First: after the last round the next step is the question to the operator.
        refuse_round(ctx, "escalation", args.issue, len(rounds), provider,
                     card_branch(data["task"]))
    if done and not resumed:
        raise CardsError(f"forge: issue {args.issue} was already escalated", 3)
    if not from_triage:
        status = require_status(data, args.card, ("review", "blocked", "triage"))
        if status == "blocked":
            require_profile(ctx, data, args.card, "escalation")
    if provider:
        fail("escalation", f"the card {args.card} runs on {provider}; escalate sets a model of "
                           "the main provider")
    model = args.model or ctx.model_for("strong", None)
    note = None if resumed else round_text(data, f"escalated: {args.reason}")
    if from_triage:
        card = go_on_from_triage(ctx, args, data, made, text, model, note=note)
        return {"card": card, "issue": args.issue, "model": model, "requeued": True,
                "previousCard": args.card}
    refuse_open_card(ctx, args, data["task"])
    check_worker_limit(ctx, args.card)
    if note:
        forge_call(forge.comment, ctx.project, args.issue, note, once=True)
    ctx.kanban("set-model", "set-model", args.card, model)
    ctx.card_comment(args.card, text, data.get("comments"))
    requeue(ctx, args.card, status, "escalated")
    return {"card": args.card, "issue": args.issue, "model": model, "requeued": True}


def cmd_step_up(ctx, args):
    light, standard = (ctx.setting(k) for k in ("modelLight", "modelStandard"))
    if not light or not standard:
        fail("model", "step-up needs modelLight and modelStandard in .issue-flow.hermes.json")
    data = ctx.show(args.card)
    refuse_other_issue(args, card_branch(data["task"]))
    refuse_half_done(ctx, args, data)
    refuse_stopped_step(ctx, args, data)
    from_triage = needs_new_card(data, "step-up")
    made = card_after(ctx, args, data) if from_triage else None
    if not from_triage:
        status = require_status(data, args.card, ("review", "blocked", "triage"))
        if status == "blocked":
            require_profile(ctx, data, args.card, "tier step")
    text = card_note("tier step", f"tier step: {args.reason}", args.findings_file)
    model = data["task"].get("model_override")
    rounds = round_comments(ctx, args.issue, card_branch(data["task"]))
    # A rerun after a failure part-way finds the comment of this card, and the card did not run
    # since then. Only then can the card be on the standard model already. With its new card, the
    # step has its comment already, whatever came after it.
    resumed = made is not None or (
        bool(rounds) and rounds[-1]["body"].startswith(STEP_PREFIX)
        and (is_open_round(data, rounds[-1])
             or is_half_step(data, rounds[-1], "step-up", f"{STEP_PREFIX}{args.reason}", standard)))
    if not resumed:
        refuse_moved_card(ctx, "tier step", args.issue, data, rounds)
    if model != light and not (resumed and model == standard):
        raise CardsError(f"show: card {args.card} runs on {model or 'no model override'}, "
                         f"not modelLight", 2)
    if not resumed:
        refuse_round(ctx, "tier step", args.issue, len(rounds),
                     data["task"].get("provider_override"), card_branch(data["task"]))
    note = None if resumed else round_text(
        data, f"worker moved to the standard tier: {args.reason}")
    if from_triage:
        card = go_on_from_triage(ctx, args, data, made, text, standard, note=note)
        return {"card": card, "issue": args.issue, "model": standard, "requeued": True,
                "previousCard": args.card}
    refuse_open_card(ctx, args, data["task"])
    check_worker_limit(ctx, args.card)
    if note:
        forge_call(forge.comment, ctx.project, args.issue, note, once=True)
    if model != standard:
        ctx.kanban("set-model", "set-model", args.card, standard)
    ctx.card_comment(args.card, text, data.get("comments"))
    requeue(ctx, args.card, status, "tier step")
    return {"card": args.card, "issue": args.issue, "model": standard, "requeued": True}


def cmd_answer(ctx, args):
    text = read_text("answer", args.text_file).strip()
    url = PR_URL_RE.search(text)
    if url:
        fail("answer", f"write the pull request as #{url.group(1)}; a full URL stops the card "
                       "from starting")
    data = ctx.show(args.card)
    task = data["task"]
    branch = card_branch(task)
    refuse_other_issue(args, branch)
    if len(text) > COMMENT_LIMIT:
        fail("answer", f"{len(text)} characters; the limit is {COMMENT_LIMIT}")
    refuse_half_done(ctx, args, data)
    refuse_stopped_step(ctx, args, data)
    # The issue of a fix worker is the tracking issue, and its label is the one of the batch.
    if args.status and branch.startswith("fix/"):
        fail("answer", f"card {args.card} is a fix worker, so its tracking issue keeps its label; "
                       "run the command without --status", 2)
    if needs_new_card(data, "answer"):
        card = go_on_from_triage(ctx, args, data, card_after(ctx, args, data), f"answer:\n{text}",
                                 task.get("model_override"), task.get("provider_override"),
                                 label=args.status, answer=text)
        return {"card": card, "issue": args.issue, "requeued": True, "status": args.status,
                "previousCard": args.card}
    # An answer can start with `crossCheck: ` on purpose. It is never the mark of a new card.
    text = card_text("answer:", text, CONTINUED)
    if len(text) > COMMENT_LIMIT:
        fail("answer", f"{len(text)} characters; the limit is {COMMENT_LIMIT}")
    status = task["status"]
    existing = data.get("comments")
    # Resume: a rerun after the unblock but before `status-set` finds the card no longer
    # blocked, with the answer already on it. Only the label is left to do.
    left_over = (status in ("ready", "running") and args.status
                 and any((c.get("body") or "").strip() == text for c in existing or []))
    if not left_over:
        require_status(data, args.card, ("blocked", "triage"))
        require_profile(ctx, data, args.card, "answer")
        refuse_open_card(ctx, args, data["task"])
        check_worker_limit(ctx, args.card)
        ctx.card_comment(args.card, text, existing)
        requeue(ctx, args.card, "blocked", "answered")
    if args.status:
        forge_call(forge.status_set, ctx.project, args.issue, args.status)
    return {"card": args.card, "issue": args.issue, "requeued": True, "status": args.status}


def cmd_requeue(ctx, args):
    """Free a `ready` card that the guard `active_pr` or `blocker_auth` holds (contracts 12.41 and 12.195)."""
    data = ctx.show(args.card)
    require_status(data, args.card, ("ready",))
    # A new assignment lifts other holds too, so each other reason is refused before a write.
    reason = held_reason(data)
    if reason not in (None, "active_pr", "blocker_auth"):
        fail("requeue", f"card {args.card} is held by Hermes: {reason}; requeue does not lift it")
    require_profile(ctx, data, args.card, "requeue")
    check_worker_limit(ctx, args.card)
    requeue(ctx, args.card, "ready", "requeued", reassign=reason == "blocker_auth")
    return {"card": args.card, "requeued": True}


def quota_wait(data, card):
    """Return the words on how long the quota is empty. Fail when the wait is not long (12.202)."""
    reason = held_reason(data)
    if reason != "rate_limit_cooldown":
        fail("quota-switch", f"card {card} does not wait for a quota: Hermes "
                             f"{f'holds it for {reason}' if reason else 'does not hold it'}", 2)
    now, (ended, resets) = time.time(), quota_times(data)
    if resets is not None:
        # The last event of the hold can be younger than the end of the quota.
        if resets <= now:
            fail("quota-switch", f"card {card} waited until {utc_text(resets)}, and that time is over", 2)
        if resets - now <= LONG_WAIT:
            fail("quota-switch", f"card {card} waits until {utc_text(resets)}, and that is not more than "
                                 "one hour away", 2)
        return f"until {utc_text(resets)}"
    if ended is None:
        fail("quota-switch", f"card {card} has no run that a quota ended", 2)
    if now - ended <= LONG_WAIT:
        fail("quota-switch", f"card {card} waits since {utc_text(ended)}, and that is not more than one "
                             "hour ago", 2)
    return f"since {utc_text(ended)}"


def cmd_quota_switch(ctx, args):
    """Move a worker card that waits long for its quota to the other provider (contract 12.202).

    The comment on the issue comes first. It is the mark of the move, and a rerun goes on from it.
    """
    step, card = args.command, args.card
    # `setting` gives None for a missing key and for `null`, and only the first one is allowed.
    allowed = read_json_file(ctx.project / ".issue-flow.hermes.json").get("quotaSwitch", False)
    if type(allowed) is not bool:
        fail(step, f"quotaSwitch in .issue-flow.hermes.json is {json.dumps(allowed)}; it must be true or "
                   "false")
    if not allowed:
        fail(step, f"quotaSwitch is not true in .issue-flow.hermes.json, so card {card} waits for its quota; "
                   "only the owner of the project turns it on")
    data = ctx.show(card)
    task = data["task"]
    if task.get("assignee") != "if-worker":
        fail(step, f"card {card} is a card of {task.get('assignee') or 'nobody'}; only a card of if-worker "
                   "can change its provider, and a check waits for its quota")
    branch = worker_branch(args, task)
    number = re.match(r"(?:issue|fix)/(\d+)-", branch)
    if not number:
        fail(step, f"card {card} has the branch {branch}, not the branch of a worker")
    issue = int(number[1])
    require_status(data, card, ("ready",))
    old_model, old_provider = task.get("model_override"), task.get("provider_override")
    other = other_provider(ctx, old_provider, step)
    if other is None:
        fail(step, f"no other provider for card {card}: {'modelStrong' if old_provider else 'designWorker'} "
                   "is missing in .issue-flow.hermes.json")
    model, provider = other
    here, there = old_provider or MAIN_PROVIDER, provider or MAIN_PROVIDER
    first = f"{QUOTA_PREFIX}from {old_model or 'the model of the profile'} on {here} to {model} on {there}; "
    marks = quota_switches(ctx, issue, branch)
    # An earlier run posted this comment and stopped, and the card did not run since then. The
    # comment is true only after the move, so the length of the wait does not count any more.
    resumed = any(c["body"].startswith(first) and is_open_round(data, c) for c in marks)
    if marks and not resumed:
        fail(step, f"the work of card {card} was moved for a quota before, so the card stays on {here} and "
                   "waits for its quota", 2)
    if not resumed:
        text = f"{first}the quota of {here} is empty {quota_wait(data, card)}"
        forge_call(forge.comment, ctx.project, issue, f"{round_text(data, text)}\nprovider: {there}",
                   once=True)
    ctx.kanban("set-model", "set-model", card, model, *(["--provider", provider] if provider else []))
    return {"card": card, "issue": issue, "model": model, "provider": provider,
            "previousModel": old_model, "previousProvider": old_provider}


def cmd_block_reason(ctx, args):
    data = ctx.show(args.card)
    require_status(data, args.card, ("blocked", "triage"))
    runs = data.get("runs") or []
    reason = runs[-1].get("summary") if runs else None
    if not reason:  # fall back on the last event of a block
        for event in reversed(data.get("events") or []):
            payload = event.get("payload") or {}
            # Hermes gives the block that leads to `triage` another kind.
            if event.get("kind") in ("blocked", "block_loop_detected") and payload.get("reason"):
                reason = payload["reason"]
                break
    verdict = None
    try:
        parsed = json.loads(reason or "")
        verdict = parsed if isinstance(parsed, dict) else None
    except ValueError:
        pass
    return {"card": args.card, "reason": reason, "verdict": verdict}


def cmd_verify(ctx, args):
    if args.tier == "light":
        fail("tier", "tier light is not allowed for a verify")
    brief = check_brief(args.brief_file)
    if args.url not in brief:
        fail("brief", f"the brief does not contain the URL {args.url}")
    model = ctx.model_for(args.tier, args.model)
    title = f"verify #{args.issue} @{args.sha[:7]}"
    ctx.check_no_browser_card(title, "if-verifier")
    card = ctx.create_card(title, "if-verifier", "scratch",
                           args.brief_file, "issue-flow-verifier",
                           f"if-verify:{args.issue}:{args.sha}", model)
    return {"card": card, "issue": args.issue, "sha": args.sha, "url": args.url, "model": model}


def cmd_verify_verdict(ctx, args):
    data = ctx.show(args.card)
    status = data["task"]["status"]
    if status != "done":
        raise CardsError(f"show: card {args.card} is {status}, not done", 2)
    runs = data.get("runs") or []
    last = runs[-1] if runs else {}
    verdict = last_verdict(data)
    # The PM reads a `verdictFile` after this command. `sweep` removes that directory when the card is archived.
    path = scratch_dir(ctx, card_profile(data), args.card)
    scratch = ({"scratchRemoved": False} if holds_verdict_file(path, verdict)
               else drop_scratch(ctx, data, args.card))
    return {"card": args.card, "verdict": verdict,
            "summary": last.get("summary") or data.get("latest_summary"), **scratch}


def last_verdict(data):
    """Return the metadata of the last run of a card, or None without a run."""
    runs = data.get("runs") or []
    return runs[-1].get("metadata") if runs else None


def holds_verdict_file(path, verdict):
    """Return True when the `verdictFile` of the verdict is below the scratch directory `path`."""
    name = verdict.get("verdictFile") if isinstance(verdict, dict) else None
    if not path or not isinstance(name, str):
        return False
    return Path(os.path.realpath(path)) in Path(os.path.realpath(name)).parents


def cmd_review_card(ctx, args):
    role, run_id, flow = args.role, args.run, args.flow
    if not RUN_ID_RE.fullmatch(run_id):
        fail("run", f"RUN_ID must look like YYYY-MM-DD-<slug> (slug [a-z0-9-]+): {run_id!r}")
    if flow is not None and not SLUG_RE.fullmatch(flow):
        fail("flow", f"SLUG must match [a-z0-9-]+: {flow!r}")
    if role == "explorer" and not flow:
        fail("flow", "an explorer card needs --flow")
    if role == "scribe" and not args.base:
        fail("base", "a scribe card needs --base")
    if args.round < 1:
        fail("round", "--round must be 1 or more")
    if args.tier == "light":
        fail("tier", "tier light is not allowed for a review card")
    check_brief(args.brief_file)
    model = ctx.model_for(args.tier, args.model)
    if role == "auditor":
        key, title = f"if-review:{run_id}:auditor", f"review {run_id} audit"
    elif role == "explorer":
        key, title = f"if-review:{run_id}:explorer:{flow}", f"review {run_id} explore {flow}"
    else:
        key, title = (f"if-review:{run_id}:scribe:{args.round}",
                      f"review {run_id} scribe r{args.round}")
    title = args.title or title
    if role == "explorer":
        ctx.check_no_browser_card(title, "if-explorer")
    branch = path = base = base_sha = None
    if role == "scribe":
        branch, base = f"review/{run_id}", args.base
        path, base_sha = ctx.ensure_worktree(f"scribe_{run_id}", branch, base, args.remote)
        workspace = f"worktree:{path}"
    else:
        workspace = f"dir:{ctx.project}"
    card = ctx.create_card(title, f"if-{role}", workspace, args.brief_file,
                           f"issue-flow-{role}", key, model, branch=branch,
                           max_runtime=args.max_runtime)
    # The idempotency key returns an earlier card of this run. A finished one cannot run again.
    status = ctx.show(card)["task"]["status"]
    if status in ("done", "archived"):
        fail("create card", f"card {card} of review {run_id} ({role}) is {status}; archive it "
                            "(`hermes kanban archive`) before a new launch")
    return {"card": card, "role": role, "run": run_id, "flow": flow if role == "explorer" else None,
            "worktree": path, "branch": branch, "base": base, "baseSha": base_sha,
            "model": model}


def check_card_criteria(ctx, card, titles, head):
    """Return the number of criteria of a green check card of the commit `head`, else fail.

    `titles` has each title that the card may have.
    """
    data = ctx.show(card)
    task = data["task"]
    if task["status"] != "done":
        fail("merge", f"check card {card} is {task['status']}, not done", 2)
    if task.get("assignee") != "if-checker":
        fail("merge", f"check card {card} belongs to {task.get('assignee')}, not to if-checker")
    if task.get("title") not in titles:
        fail("merge", f"check card {card} is not " + " or ".join(f'"{t}"' for t in titles))
    runs = data.get("runs") or []
    verdict = runs[-1].get("metadata") if runs else None
    if (not isinstance(verdict, dict) or not isinstance(verdict.get("headSha"), str)
            or not isinstance(verdict.get("criteria"), list)):
        fail("merge", f"check card {card} has no verdict")
    if verdict["headSha"] != head:
        fail("merge", f"check card {card} names the commit {verdict['headSha']}, "
                      f"not the head {head}")
    criteria = verdict["criteria"]
    if not criteria:
        fail("merge", f"check card {card} has no criteria")
    states = [c.get("status") if isinstance(c, dict) else None for c in criteria]
    bad = [f"{i} ({state or 'no status'})" for i, state in enumerate(states, 1) if state != "met"]
    if bad:
        fail("merge", f"check card {card} has {len(bad)} "
                      f"{'criterion' if len(bad) == 1 else 'criteria'} not met: {', '.join(bad)}")
    return len(criteria)


def check_conflict(ctx, pr, remote):
    base = f"refs/remotes/{remote}/{pr['base']}"
    ctx.git("merge", "fetch", "-q", remote, f"+refs/heads/{pr['base']}:{base}",
            f"refs/heads/{pr['branch']}")
    result = ctx.git_ok("merge-tree", "--write-tree", base, pr["headSha"])
    if result.returncode == 1:
        fail("merge", f"pull request #{pr['number']} conflicts with {pr['base']}")
    if result.returncode != 0:
        detail = result.stderr.strip().splitlines()
        fail("merge", detail[-1] if detail else "git merge-tree failed")


def text_paths(ctx, base):
    """Return the `textPaths` of the base branch, so that a member cannot add a path for itself."""
    shown = ctx.git_ok("show", f"{base}:.issue-flow.hermes.json")
    try:
        paths = json.loads(shown.stdout).get("textPaths", [])
    except (ValueError, AttributeError):
        return []  # No file, or no JSON object: then no further file is a text.
    if not isinstance(paths, list) or not all(isinstance(p, str) for p in paths):
        fail("merge", "textPaths in .issue-flow.hermes.json is not a list of paths")
    for path in paths:
        if not {"test", "tests"} & set(Path(path).parts[:-1]):
            fail("merge", f"textPaths has {path}, and only a file below a folder test or tests "
                          "can be there")
    return paths


def changed_files(ctx, pr, base):
    """Return the fields of `git diff --raw -z` for the pull request, or [] when git cannot tell.

    A merged pull request gives the list that it had while it was open.
    """
    if pr["state"] == "MERGED":
        # The base branch can hold the head by now. Its state before the merge is the first parent.
        merge = pr["mergeSha"]
        # A fast-forward makes no commit of its own, so its parent can be a commit of the member.
        if (not merge or ctx.git_ok("merge-base", "--is-ancestor", merge, pr["headSha"]).returncode == 0
                or ctx.git_ok("rev-parse", "-q", "--verify", f"{merge}^1").returncode != 0):
            return []
        base = f"{merge}^1"
    # Without renames, a script that becomes a text still shows as a deleted script.
    return ctx.git("merge", "diff", "--raw", "-z", "--no-renames", "--no-relative",
                   "--ignore-submodules=none", f"{base}...{pr['headSha']}").split("\0")[:-1]


def require_texts(ctx, pr, remote):
    """Fail when the pull request changes a file that is no text (contract 12.110)."""
    base = f"refs/remotes/{remote}/{pr['base']}"
    ctx.git("merge", "fetch", "-q", remote, f"+refs/heads/{pr['base']}:{base}")
    # The branch of a merged pull request can be gone. Its commit is here from the first run.
    if ctx.git_ok("cat-file", "-e", f"{pr['headSha']}^{{commit}}").returncode != 0:
        ctx.git("merge", "fetch", "-q", remote, f"refs/heads/{pr['branch']}")
    named = text_paths(ctx, base)
    fields = changed_files(ctx, pr, base)
    if not fields:
        fail("merge", f"pull request #{pr['number']} gives no list of changed files, so this "
                      "member needs the second check")
    for info, name in zip(fields[::2], fields[1::2]):
        # A link, a submodule and an executable file have another mode, whatever their name is.
        plain = set(info.lstrip(":").split()[:2]) <= {"000000", "100644"}
        settings = any(part.startswith(".issue-flow") for part in name.split("/"))
        if settings or not plain or not (name.endswith(TEXT_SUFFIXES) or name in named):
            fail("merge", f"{name} is no text, so this member needs the second check")


def require_other_provider(ctx, check, worker, issue):
    """Fail unless the one check ran on the provider that did not write the change."""
    # After a move for a quota, no check alone is enough, whatever provider it ran on (12.202).
    if quota_switches(ctx, issue, worker["branch_name"]):
        fail("merge", "both providers wrote this member, so it needs the second check")
    ran = ctx.show(check)["task"].get("provider_override")
    if ran == worker.get("provider_override"):
        fail("merge", f"the check {check} ran on {ran or 'the main provider'}, and so did the "
                      "worker; use the check of the other provider")
    if any(re.match(r"repair round 3 of ", c["body"])
           for c in round_comments(ctx, issue, worker["branch_name"])):
        fail("merge", "both providers wrote this member, so it needs the second check")


def cmd_merge(ctx, args):
    """Merge one member with green checks on its head commit, then finish it (contract 12.26)."""
    n, number = args.issue, args.pr
    if len(args.title.splitlines()) != 1 or not args.title.strip():
        fail("merge", "--title must be one line of text")
    data = ctx.show(args.card)
    task = data["task"]
    # `done` is for a second run after a failure in the clean-up of a merged pull request.
    if task["status"] not in ("review", "done"):
        fail("merge", f"card {args.card} is {task['status']}, not review", 2)
    branch = task.get("branch_name") or ""
    if not branch.startswith(f"issue/{n}-"):
        fail("merge", f"card {args.card} has the branch {branch or 'none'}, "
                      f"not a branch of issue #{n}")

    pr = forge_call(forge.pr_view, ctx.project, number)
    merged, head = pr["state"] == "MERGED", pr["headSha"]
    if task["status"] == "done" and not merged:
        fail("merge", f"card {args.card} is done, not review", 2)
    if pr["state"] not in ("OPEN", "MERGED"):
        fail("merge", f"pull request #{number} is {pr['state']}, not open")
    if pr["branch"] != branch:
        fail("merge", f"pull request #{number} has the branch {pr['branch']}, not {branch}")
    if not pr["base"].startswith(("epic/", "batch/")):
        fail("merge", f"pull request #{number} goes into {pr['base']}, "
                      "not into an integration branch")

    first, second = f"check #{n} @{head[:7]}", f"check2 #{n} @{head[:7]}"
    one = ctx.setting("secondCheck") is not None and not args.check2
    if one:
        require_texts(ctx, pr, args.remote)
    # The one check of a member on the main provider is the card of `check --second`.
    count = check_card_criteria(ctx, args.check, (first, second) if one else (first,), head)
    if one:
        require_other_provider(ctx, args.check, task, n)
    if args.check2:
        other = check_card_criteria(ctx, args.check2, (second,), head)
        if other != count:
            fail("merge", f"the two checks have {count} and {other} criteria")

    if not merged:
        check_conflict(ctx, pr, args.remote)
        if pr["draft"]:
            forge_call(forge.pr_ready, ctx.project, number)
        try:
            forge.pr_merge_squash(ctx.project, number, f"{args.title} (#{number})", "[skip ci]",
                                  head)
        except forge.ForgeError:
            pass  # The call can fail after the forge merged. Only the next read decides.
        pr = forge_call(forge.pr_view, ctx.project, number)
        if pr["state"] != "MERGED":
            fail("merge", f"pull request #{number} is not merged after the merge call; "
                          "nothing was cleaned up")
        if pr["headSha"] != head:
            fail("merge", f"pull request #{number} was merged at {pr['headSha']}, not at the "
                          f"checked commit {head}; nothing was cleaned up")

    remove_check_tree(ctx, n)
    remove_check_tree(ctx, n, second=True)
    return {"pr": number, "headSha": head, "mergeSha": pr["mergeSha"], "base": pr["base"],
            "criteria": count,
            **finish_card(ctx, data, args.card, n, args.remote, status="status:batched")}


def cmd_finish(ctx, args):
    data = ctx.show(args.card)
    task = data["task"]
    if args.status == "status:batched":
        # A member that is not merged would lose its remote branch, and that closes its
        # pull request (contract 12.26).
        branch = task.get("branch_name")
        if not branch:
            fail("finish", f"card {args.card} has no branch")
        pr = forge_call(forge.pr_of_branch, ctx.project, branch)
        if pr is None:
            fail("finish", f"branch {branch} has no pull request")
        if pr["state"] != "MERGED":
            fail("finish", f"pull request #{pr['number']} of branch {branch} is {pr['state']}, "
                           "not merged")
    return finish_card(ctx, data, args.card, args.issue, args.remote, args.status, args.summary,
                       args.keep_remote_branch)


def finish_card(ctx, data, card, issue, remote, status=None, summary=None,
                keep_remote_branch=False):
    """Complete the card, delete its branch once the worktree is gone, set the label.

    The scratch directory goes last, so that a rerun after a failure still reports it.
    """
    task = data["task"]
    if task["status"] != "done":
        ctx.kanban("complete", "complete", card, "--summary",
                   summary or "sub-merge verified by the PM")
    branch = task.get("branch_name") or ""
    tree_path = task.get("workspace_path") or str(ctx.project / ".worktrees"
                                                   / f"worker_{issue}")
    tree_gone = not Path(tree_path).exists()
    branch_deleted = remote_deleted = False
    # Only a member branch is deleted. Any other branch name on the card is left alone;
    # a `review/` branch is the PM's to push and open a PR from.
    if tree_gone and branch.startswith(("issue/", "fix/")):
        ctx.git_ok("worktree", "prune")  # a registered but missing tree still holds the branch
        if ctx.git_ok("show-ref", "--verify", "--quiet", f"refs/heads/{branch}").returncode == 0:
            ctx.git("delete local branch", "branch", "-D", branch)
        branch_deleted = True
        if not keep_remote_branch:
            result = ctx.git_ok("push", remote, "--delete", branch)
            if result.returncode != 0 and "remote ref does not exist" not in result.stderr:
                detail = result.stderr.strip().splitlines()
                fail("delete remote branch", detail[-1] if detail else "git push failed")
            remote_deleted = True
    if status:
        forge_call(forge.status_set, ctx.project, issue, status)
    return {"card": card, "issue": issue, "worktreeRemoved": tree_gone,
            "branchDeleted": branch_deleted, "remoteBranchDeleted": remote_deleted,
            "status": status, **drop_scratch(ctx, data, card)}


def cmd_wait(ctx, args):
    """Block until a named card is ready or held, a parked card changes, or the timeout ends.

    Read only (contracts 12.25, 12.41 and 12.195). Fails on an unknown card and after three
    failed looks in a row. A hold that `--held` names does not end it.
    """
    if args.interval < 1:
        fail("wait", "--interval must be 1 or more")
    if args.timeout < 0:
        fail("wait", "--timeout must be 0 or more")
    known = set()
    for text in args.held:
        match = HELD_RE.fullmatch(text)
        if not match:
            fail("wait", f"--held is not <card id>:<reason>: {text!r}")
        known.add(match.groups())
    baseline = None if args.seen is None else parse_seen(args.seen)
    start = clock()
    named = None
    titles = {}
    failures = 0
    while True:
        try:
            cards = look(ctx)
            parked = parked_state(ctx, cards)
            # `list` gives no comments or events, so each named `ready` card needs one `show`.
            shown = {c: ctx.show(c, "wait") for c in args.card
                     if c in cards and cards[c]["status"] == "ready"}
        except CardsError as error:
            failures += 1
            if failures == 3:
                fail("wait", "the board could not be read three times: "
                             + str(error).removeprefix("wait: "))
        else:
            failures = 0
            for card in args.card:
                if card not in cards:
                    fail("wait", f"no card {card} on board {ctx.board}")
            if baseline is None:
                baseline = parked
            # A card that is gone from the board keeps the title of an earlier look.
            titles.update({cid: card.get("title") for cid, card in cards.items()})
            named = [{"id": c, "status": cards[c]["status"], "title": cards[c].get("title"),
                      "ready": cards[c]["status"] in READY_STATUSES} for c in args.card]
            for entry in named:
                data = shown.get(entry["id"])
                # The card can have left `ready` between the two calls.
                if data and data["task"]["status"] == "ready":
                    reason = held_reason(data)
                    if reason:
                        entry.update(held=True, heldReason=reason)
                        until = held_until(data)
                        if until:
                            entry["heldUntil"] = until
            changed = parked_changes(baseline, parked, titles)
            seen = seen_text(parked)
        waited = clock() - start
        # A timeout needs one good look, else there is nothing to report.
        if named is not None:
            reason = ("card" if any(c["ready"] for c in named)
                      else "held" if any(c.get("held") and (c["id"], c["heldReason"]) not in known
                                         for c in named)
                      else "parked" if changed
                      else "timeout" if waited >= args.timeout else None)
            if reason:
                return {"reason": reason, "cards": named, "parked": changed, "seen": seen,
                        "waited": int(waited)}
        left = args.timeout - waited
        pause(min(args.interval, left) if left > 0 else args.interval)


def look(ctx, step="wait"):
    """Return `{id: task}` of every card of the board, the archived cards included."""
    out = ctx.kanban(step, "list", "--json", "--archived")
    try:
        cards = json.loads(out)
        if not isinstance(cards, list):
            raise ValueError
        # A card without an id or a status is a failed look, not a traceback later.
        return {card["id"]: {**card, "status": card["status"]} for card in cards}
    except (ValueError, KeyError, TypeError):
        fail(step, "`list --json` printed no JSON list")


def parked_cards(cards):
    """Return the parked cards of one look: no assignee, and a parked title prefix."""
    return {cid: card for cid, card in cards.items()
            if not card.get("assignee") and (card.get("title") or "").startswith(PARKED_PREFIXES)}


def parked_state(ctx, cards):
    """Return `{id: (status, number of comments)}` of the parked cards of one look.

    The number is text, because `int` fails on a `--seen` text with thousands of digits.
    """
    # `list` gives no comments, so each parked card needs one `show`.
    return {cid: (card["status"], str(len(ctx.show(cid, "wait").get("comments") or [])))
            for cid, card in parked_cards(cards).items()}


def seen_text(parked):
    """Return the `seen` text of a parked state (contract 12.41)."""
    return ",".join(f"{cid}:{status}:{count}" for cid, (status, count) in sorted(parked.items()))


def parse_seen(text):
    """Return the parked state of a `--seen` text. Fail on a text of another form (12.41)."""
    matches = [SEEN_RE.fullmatch(item) for item in (text.split(",") if text else [])]
    parked = {m[1]: (m[2], m[3]) for m in matches if m}
    # An item of another form, a wrong order and a card named twice all show as another text.
    if seen_text(parked) != text:
        fail("wait", "--seen is not a value that wait printed")
    return parked


def parked_changes(before, after, titles):
    """Return one `{id, title, from, to}` for each parked card that is new, gone or changed.

    `from` is null for a new card. `to` is null for a card that is no longer a parked card.
    Both hold the same status when only the number of comments changed. `title` is null when
    `titles` does not have the card.
    """
    changes = []
    for cid in {**before, **after}:
        old, new = before.get(cid), after.get(cid)
        if old != new:
            changes.append({"id": cid, "title": titles.get(cid),
                            "from": old[0] if old else None, "to": new[0] if new else None})
    return changes


def is_real_dir(path):
    try:
        return stat.S_ISDIR(os.lstat(path).st_mode)
    except OSError:
        return False


def scratch_root(profile):
    """Return the temporary root of a profile. A PM session has the home of its own profile."""
    home = Path(os.environ.get("HERMES_HOME") or "~/.hermes").expanduser()
    root = home.parent.parent if home.parent.name == "profiles" else home
    return root / "profiles" / profile / "cache" / "scratch"


def scratch_dir(ctx, profile, card):
    """Return the scratch directory of a card, or None when it has none (contract 12.43)."""
    name = f"card-{ctx.board}-{card}"
    # Both values become a part of a path that is removed.
    if not SCRATCH_NAME_RE.fullmatch(name) or not PROFILE_RE.fullmatch(profile or ""):
        return None
    path = scratch_root(profile) / name
    return path if is_real_dir(path) else None


def tree_size(path, unlock=False):
    """Return the bytes of the regular files below `path`. Never follow a symbolic link.

    `unlock` makes each directory writable: a file in a read-only directory cannot be removed.
    An entry that cannot be read counts as nothing. The removal then reports the cause.
    """
    total = 0
    if unlock:
        with contextlib.suppress(OSError):
            os.chmod(path, 0o700)
    for top, dirs, files in os.walk(path):
        for name in dirs + files:
            entry = os.path.join(top, name)
            with contextlib.suppress(OSError):
                info = os.lstat(entry)
                if stat.S_ISREG(info.st_mode):
                    total += info.st_size
                elif unlock and stat.S_ISDIR(info.st_mode):
                    os.chmod(entry, 0o700)
    return total


def remove_scratch(ctx, paths):
    """Remove scratch directories. Return `{path: bytes}` of the removed ones, and warnings."""
    removed, warnings = {}, []
    if not paths:
        return removed, warnings
    listed = ctx.git_ok("worktree", "list", "--porcelain").stdout.splitlines()
    trees = [Path(line.removeprefix("worktree ")) for line in listed
             if line.startswith("worktree ")]
    below = [t for t in trees if any(Path(os.path.realpath(p)) in t.parents for p in paths)]
    for path in paths:
        try:
            size = tree_size(path, unlock=True)
            shutil.rmtree(path)
            removed[path] = size
        except OSError as error:
            warnings.append(f"cannot remove {path}: {error.strerror or error}")
    if any(not t.exists() for t in below):
        ctx.git_ok("worktree", "prune")
    return removed, warnings


def drop_scratch(ctx, data, card):
    """Remove the scratch directory of a finished card. Return the output keys for it."""
    path = scratch_dir(ctx, card_profile(data), card)
    removed, warnings = remove_scratch(ctx, [path] if path else [])
    return {"scratchRemoved": bool(removed), **({"warnings": warnings} if warnings else {})}


def cmd_sweep(ctx, args):
    """Remove the scratch directories of the finished cards of this board (contract 12.43).

    The directory of a `done` card stays while its verdict names a file in it: the PM may not have read
    the file yet. It goes when the card is archived (contract 12.51).
    """
    cards = look(ctx, "sweep")
    finished, kept, unknown = [], [], []
    for profile in SCRATCH_PROFILES:
        for path in sorted(scratch_root(profile).glob("card-*")):
            name = SCRATCH_NAME_RE.fullmatch(path.name)
            if not name or name.group(1) != ctx.board or not is_real_dir(path):
                continue
            card = cards.get(name.group(2))
            if card is None:
                unknown.append(path)
            elif card["status"] == "archived" or card["status"] == "done" \
                    and not holds_verdict_file(path, last_verdict(ctx.show(name.group(2), "sweep"))):
                finished.append(path)
            else:
                kept.append(path)
    if args.dry_run:
        removed, warnings = {path: tree_size(path) for path in finished}, []
    else:
        removed, warnings = remove_scratch(ctx, finished)
        kept += [path for path in finished if path not in removed]
    return {"removed": [str(p) for p in removed], "kept": [str(p) for p in kept],
            "unknown": [str(p) for p in unknown], "freedBytes": sum(removed.values()),
            "dryRun": args.dry_run, **({"warnings": warnings} if warnings else {})}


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
        tier={"choices": tiers}, model={}, title={}, max_runtime={}, remote={"default": "origin"},
        fix={"action": "store_true"}, design={"action": "store_true"})
    add("check", issue=req_int, head_sha=req, brief_file=req, tier={"choices": tiers}, model={},
        second={"action": "store_true"})
    add("check-verdict", issue=req_int, card=req, second={"action": "store_true"})
    add("rework", issue=req_int, card=req, findings_file=req, conflict={"action": "store_true"},
        remote={"default": "origin"})
    add("checkpoint", issue=req_int, card=req, remaining=req)
    origin = {"default": "origin"}
    add("escalate", issue=req_int, card=req, reason=req, findings_file={}, model={}, remote=origin)
    add("step-up", issue=req_int, card=req, reason=req, findings_file={}, remote=origin)
    add("answer", issue=req_int, card=req, text_file=req,
        status={"choices": ("status:in-progress", "status:in-review")}, remote=origin)
    add("block-reason", card=req)
    add("requeue", card=req)
    add("quota-switch", card=req)
    add("verify", issue=req_int, sha=req, url=req, brief_file=req,
        tier={"choices": tiers}, model={})
    add("verify-verdict", card=req)
    add("review-card", role={"required": True, "choices": ("auditor", "explorer", "scribe")},
        run=req, brief_file=req, flow={}, base={}, round={"type": int, "default": 1},
        tier={"choices": tiers}, model={}, title={}, max_runtime={}, remote={"default": "origin"})
    add("merge", issue=req_int, card=req, pr=req_int, check=req, check2={}, title=req,
        remote={"default": "origin"})
    add("finish", issue=req_int, card=req, summary={}, status={},
        keep_remote_branch={"action": "store_true"}, remote={"default": "origin"})
    add("wait", card={"action": "append", "required": True},
        timeout={"type": int, "default": 520}, interval={"type": int, "default": 20}, seen={},
        held={"action": "append", "default": []})
    add("sweep", dry_run={"action": "store_true"})
    return parser


COMMANDS = {"launch": cmd_launch, "check": cmd_check, "check-verdict": cmd_check_verdict,
            "rework": cmd_rework, "checkpoint": cmd_checkpoint, "escalate": cmd_escalate,
            "step-up": cmd_step_up, "answer": cmd_answer, "block-reason": cmd_block_reason,
            "verify": cmd_verify, "verify-verdict": cmd_verify_verdict, "finish": cmd_finish,
            "review-card": cmd_review_card, "wait": cmd_wait, "merge": cmd_merge,
            "sweep": cmd_sweep, "quota-switch": cmd_quota_switch, "requeue": cmd_requeue}


def main(argv=None):
    parser = build_parser()
    args = parser.parse_args(argv)
    if getattr(args, "tier", None) and getattr(args, "model", None):
        parser.error("give --tier or --model, not both")
    ctx = Ctx(args.project, args.board)
    try:
        if args.command not in OWNER_FREE_COMMANDS:
            ctx.need_owner()  # before any Kanban, git or forge call
            if args.command != "finish":     # a member that a person merged can still be closed (contract 12.189)
                ctx.need_no_hold()
        ctx.board  # every command needs a board; fail before any write
        out = COMMANDS[args.command](ctx, args)
    except CardsError as error:
        print(f"cards.py: {error}", file=sys.stderr)
        sys.exit(error.code)
    print(json.dumps(out))


if __name__ == "__main__":
    main()
