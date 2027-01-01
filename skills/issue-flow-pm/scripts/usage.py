#!/usr/bin/env python3
"""Report requests, tokens and estimated cost of issue-flow card runs on a Hermes Kanban board.

    usage.py --board <slug> [--issue N]... [--since <ISO date>] [--hermes-home DIR]
             [--format json|text] [--board-db PATH] [--jobs N]

Read only. The board is read through `hermes kanban --board <slug> list --archived --json`
and `show <id> --json` (executable: $ISSUE_FLOW_HERMES_BIN, default `hermes`), because the
board database schema is internal to Hermes. `--board-db` reads a board database directly
instead, through a read-only SQLite URI; it exists for a shell that may not run `hermes`.
Each `hermes` start takes seconds, so the `show` calls run concurrently (`--jobs`, default 6);
the output order is the order of `list`. With `--since`, `show` is skipped for a card whose
`completed_at` in the `list` output is set and earlier than the cut-off: it has no run that
started after it.

How a run is joined to its tokens (verified against real files, Hermes 0.23.5):

- Each run has an `owner_admitted` event whose payload is {"db": <path of the worker
  profile's state.db>, "session_id": <id>, "request_id", "pid", "birth"}. The `run_id` of the
  event is the run.
- `state.db` table `sessions`, row `id = session_id`: columns `model`, `api_call_count`
  (requests), `input_tokens`, `output_tokens`, `cache_read_tokens`, `cache_write_tokens`,
  `estimated_cost_usd` (`actual_cost_usd` is used only when the estimate is NULL).
- Only those columns are read. No message content, prompt or credential is read or printed.

A run with no `owner_admitted` event, or whose state.db or session row cannot be read, is
listed with "missing": true and counts as zero. Hermes's own cost estimate is used; there is
no price table here. `--since` keeps the runs that started at or after the date. The role
comes from the card's assignee; the issue from the idempotency key, else from the title.

Success: one JSON object on one line (`json`) or a table (`text`). Failure: exit 1 and one
line on stderr that starts with `usage.py: `.
"""

import argparse
import concurrent.futures
import datetime
import json
import math
import os
import re
import sqlite3
import subprocess
import sys
from pathlib import Path

NUMBERS = ("requests", "inputTokens", "outputTokens", "cacheReadTokens", "cacheWriteTokens")
SESSION_SQL = ("SELECT model, api_call_count, input_tokens, output_tokens, cache_read_tokens, "
               "cache_write_tokens, estimated_cost_usd, actual_cost_usd FROM sessions WHERE id = ?")
KEY_ISSUE = re.compile(r"^if-(?:issue|check|fix|verify):(\d+)(?::|$)")
TITLE_ISSUE = re.compile(r"#(\d+)|\bissue (\d+)\b", re.IGNORECASE)
WIDTH = 100


class UsageError(Exception):
    pass


def read_json_file(path):
    try:
        data = json.loads(Path(path).read_text(encoding="utf-8"))
    except FileNotFoundError:
        return {}
    except (OSError, ValueError) as error:
        raise UsageError(f"cannot read {path}: {error}")
    return data if isinstance(data, dict) else {}


def resolve_board(arg, project):
    board = (arg or os.environ.get("ISSUE_FLOW_BOARD")
             or read_json_file(Path(project) / ".issue-flow.hermes.local.json").get("board"))
    if not board:
        raise UsageError("no board: give --board, set ISSUE_FLOW_BOARD, or set `board` in "
                         ".issue-flow.hermes.local.json")
    return board


def parse_since(text):
    try:
        value = datetime.datetime.fromisoformat(text.replace("Z", "+00:00"))
    except ValueError:
        raise UsageError(f"--since is not an ISO date: {text}")
    if value.tzinfo is None:
        value = value.replace(tzinfo=datetime.timezone.utc)
    return value.timestamp()


def role_of(assignee):
    if not assignee:
        return "unassigned"
    return assignee[3:] if assignee.startswith("if-") else assignee


def issue_of(task):
    match = KEY_ISSUE.match(task.get("idempotency_key") or "")
    if match:
        return int(match.group(1))
    match = TITLE_ISSUE.search(task.get("title") or "")
    if match:
        return int(match.group(1) or match.group(2))
    return None


# --- board sources: each returns [{"task": {...}, "events": [...], "runs": [...]}] ---

DEFAULT_JOBS = 6


def kanban_argv(hermes_bin, board):
    """The start of a call of `hermes kanban` for this board (contract 12.183).

    The home is the HERMES_HOME that `hermes` gets. A default home gets `-p default`, as in `hermes_argv` of
    `scripts/projects.py` (12.182): without it, `hermes` takes the active profile. Not set means the default home.
    """
    path = Path(os.environ.get("HERMES_HOME", ""))
    if ".." in path.parts:
        path = path.resolve()
    profile = [] if path.parent.name == "profiles" else ["-p", "default"]
    return [hermes_bin, *profile, "kanban", "--board", board]


def read_board_cli(hermes_bin, board, jobs=DEFAULT_JOBS, since=None):
    def call(*args):
        try:
            done = subprocess.run([*kanban_argv(hermes_bin, board), *args],
                                  capture_output=True, text=True,
                              stdin=subprocess.DEVNULL)
        except OSError as error:
            raise UsageError(f"cannot run {hermes_bin}: {error}")
        if done.returncode != 0:
            raise UsageError(f"`{hermes_bin} kanban {' '.join(args)}` failed: "
                             f"{(done.stderr or done.stdout).strip()[:200]}")
        try:
            return json.loads(done.stdout)
        except ValueError:
            raise UsageError(f"`{hermes_bin} kanban {' '.join(args)}` did not print JSON")

    listing = call("list", "--archived", "--json")
    if isinstance(listing, dict):
        listing = listing.get("tasks") or []
    ids = []
    for item in listing:
        card_id = item.get("id") if isinstance(item, dict) else None
        if not card_id:
            continue
        done_at = item.get("completed_at")
        if (since is not None and isinstance(done_at, (int, float))
                and not isinstance(done_at, bool) and done_at < since):
            continue
        ids.append(card_id)

    def show(card_id):
        data = call("show", card_id, "--json")
        task = data.get("task") if isinstance(data, dict) else None
        if not isinstance(task, dict):
            raise UsageError(f"unexpected `show` output for card {card_id}")
        return {"task": task, "events": data.get("events") or [], "runs": data.get("runs") or []}

    with concurrent.futures.ThreadPoolExecutor(max_workers=max(1, jobs)) as pool:
        return list(pool.map(show, ids))  # list order; the first failure in that order raises


def read_board_db(path):
    try:
        db = sqlite3.connect(f"file:{path}?mode=ro", uri=True)
        db.row_factory = sqlite3.Row
        cards = []
        for row in db.execute("SELECT id, title, assignee, idempotency_key FROM tasks "
                              "ORDER BY created_at, id"):
            task = dict(row)
            events = [{"kind": e["kind"], "run_id": e["run_id"],
                       "payload": json.loads(e["payload"]) if e["payload"] else None}
                      for e in db.execute("SELECT kind, run_id, payload FROM task_events "
                                          "WHERE task_id = ? AND kind = 'owner_admitted' "
                                          "ORDER BY id", (task["id"],))]
            runs = [dict(r) for r in db.execute(
                "SELECT id, profile, started_at, ended_at FROM task_runs WHERE task_id = ? "
                "ORDER BY id", (task["id"],))]
            cards.append({"task": task, "events": events, "runs": runs})
        db.close()
    except (sqlite3.Error, ValueError) as error:
        raise UsageError(f"cannot read board database {path}: {error}")
    return cards


# --- sessions ---

def admitted_by_run(events):
    found = {}
    for event in events:
        if event.get("kind") != "owner_admitted":
            continue
        payload = event.get("payload")
        if isinstance(payload, str):
            try:
                payload = json.loads(payload)
            except ValueError:
                continue
        if isinstance(payload, dict) and event.get("run_id") is not None:
            found.setdefault(event["run_id"], payload)
    return found


def read_session(db_path, session_id):
    """Return the numeric row of one session, or None when it cannot be read."""
    if not db_path or not session_id or not os.path.isfile(db_path):
        return None
    try:
        db = sqlite3.connect(f"file:{db_path}?mode=ro", uri=True)
        try:
            return db.execute(SESSION_SQL, (session_id,)).fetchone()
        finally:
            db.close()
    except sqlite3.Error:
        return None


def run_row(run, admitted, sessions, home):
    start = run.get("started_at")
    row = {"run": run.get("id"), "startedAt": start, "model": None, "requests": 0,
           "inputTokens": 0, "outputTokens": 0, "cacheReadTokens": 0, "cacheWriteTokens": 0,
           "costUsd": 0.0, "session": None, "missing": True}
    info = admitted.get(run.get("id")) or {}
    row["session"] = info.get("session_id")
    found = None
    # The event's path first; else the run's profile under --hermes-home.
    paths = [info.get("db")]
    if run.get("profile"):
        paths.append(os.path.join(home, "profiles", run["profile"], "state.db"))
    for path in paths:
        key = (path, info.get("session_id"))
        if key not in sessions:
            sessions[key] = read_session(*key)
        found = sessions[key]
        if found is not None:
            break
    if found is None:
        return row
    model, calls, inp, out, cread, cwrite, estimated, actual = found
    cost = estimated if estimated is not None else actual
    row.update(model=model, requests=calls or 0, inputTokens=inp or 0, outputTokens=out or 0,
               cacheReadTokens=cread or 0, cacheWriteTokens=cwrite or 0,
               costUsd=float(cost or 0.0), missing=False)
    return row


def add_up(rows):
    total = {"runs": len(rows), "missing": sum(1 for r in rows if r["missing"])}
    for name in NUMBERS:
        total[name] = sum(r[name] for r in rows)
    total["costUsd"] = math.fsum(r["costUsd"] for r in rows)
    return total


def build_report(board, cards, issues, since, home):
    sessions = {}
    out_cards, all_rows = [], []
    for card in cards:
        task = card["task"]
        issue = issue_of(task)
        if issues and issue not in issues:
            continue
        role = role_of(task.get("assignee"))
        admitted = admitted_by_run(card["events"])
        rows = []
        for run in sorted(card["runs"], key=lambda r: r.get("id") or 0):
            if since is not None and (run.get("started_at") or 0) < since:
                continue
            rows.append(run_row(run, admitted, sessions, home))
        if not rows:
            continue
        out_cards.append({"card": task.get("id"), "title": task.get("title"), "issue": issue,
                          "role": role, "runs": rows})
        all_rows.extend((role, row) for row in rows)
    by_role, by_model = {}, {}
    for role in sorted({r for r, _ in all_rows}):
        by_role[role] = add_up([row for r, row in all_rows if r == role])
    for model in sorted({row["model"] or "unknown" for _, row in all_rows}):
        by_model[model] = add_up([row for _, row in all_rows if (row["model"] or "unknown") == model])
    return {"board": board, "cards": out_cards, "byRole": by_role, "byModel": by_model,
            "total": add_up([row for _, row in all_rows])}


# --- text ---

def cost_text(value):
    return f"{value:.4f}"


def format_text(report):
    head = ["card", "issue", "role", "model", "reqs", "input", "output", "cache_rd", "cache_wr",
            "cost_usd"]

    def numbers(item):
        return [item[n] for n in NUMBERS] + [cost_text(item["costUsd"])]

    lines = []
    for card in report["cards"]:
        for run in card["runs"]:
            label = run["model"] or "(missing)"
            lines.append([card["card"], "" if card["issue"] is None else f"#{card['issue']}",
                          card["role"], label] + numbers(run))
    lines.append([""] * len(head))
    for role, item in report["byRole"].items():
        lines.append(["role", "", role, f"{item['runs']} run(s)"] + numbers(item))
    for model, item in report["byModel"].items():
        lines.append(["model", "", f"{item['runs']} run(s)", model] + numbers(item))
    total = report["total"]
    lines.append(["TOTAL", "", "", f"{total['runs']} run(s)"] + numbers(total))
    table = [head] + [[str(c) for c in line] for line in lines]
    widths = [max(len(line[i]) for line in table) for i in range(len(head))]
    over = sum(widths) + len(widths) - 1 - WIDTH
    if over > 0:  # only the model column shrinks
        widths[3] = max(8, widths[3] - over)
    out = []
    for line in table:
        cells = []
        for i, cell in enumerate(line):
            if len(cell) > widths[i]:
                cell = cell[:widths[i] - 1] + "~"
            cells.append(cell.rjust(widths[i]) if i >= 4 else cell.ljust(widths[i]))
        out.append(" ".join(cells).rstrip())
    out.append("")
    out.append(f"Board {report['board']}. Cost is Hermes's own estimate (sessions.estimated_cost_usd).")
    if total["missing"]:
        out.append(f"{total['missing']} run(s) have no readable session and count as zero.")
    return "\n".join(out)


def build_parser():
    parser = argparse.ArgumentParser(prog="usage.py", description=__doc__.split("\n")[0])
    parser.add_argument("--board")
    parser.add_argument("--issue", type=int, action="append", default=[])
    parser.add_argument("--since")
    parser.add_argument("--hermes-home", help="default $HERMES_HOME or ~/.hermes; used when an "
                        "event's state.db path is unreadable")
    parser.add_argument("--format", choices=("json", "text"), default="json")
    parser.add_argument("--jobs", type=int, default=DEFAULT_JOBS,
                        help="concurrent `show` calls (default %(default)s)")
    parser.add_argument("--board-db", help="read this board database directly (read only)")
    return parser


def main(argv=None):
    args = build_parser().parse_args(argv)
    try:
        if args.jobs < 1:
            raise UsageError("--jobs must be at least 1")
        since = parse_since(args.since) if args.since else None
        home = args.hermes_home or os.environ.get("HERMES_HOME") or os.path.expanduser("~/.hermes")
        board = resolve_board(args.board, os.getcwd())
        if args.board_db:
            cards = read_board_db(args.board_db)
        else:
            cards = read_board_cli(os.environ.get("ISSUE_FLOW_HERMES_BIN") or "hermes", board,
                                    args.jobs, since)
        report = build_report(board, cards, set(args.issue), since, home)
    except UsageError as error:
        print(f"usage.py: {error}", file=sys.stderr)
        return 1
    print(format_text(report) if args.format == "text" else json.dumps(report))
    return 0


if __name__ == "__main__":
    sys.exit(main())
