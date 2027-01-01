"""Tests for skills/issue-flow-pm/scripts/usage.py.

A fake `hermes` (tests/fixtures/usage) serves board JSON from a file; fixture `state.db`
files are built in a temporary directory with the real table and column names. No test
reads the real ~/.hermes, runs the real `hermes`, or uses the network.
"""

import datetime
import json
import os
import shutil
import sqlite3
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
SCRIPT = ROOT / "skills" / "issue-flow-pm" / "scripts" / "usage.py"
FAKE_HERMES = ROOT / "tests" / "fixtures" / "usage" / "hermes"
SCHEMA = ROOT / "tests" / "fixtures" / "usage" / "hermes-state-1.1.2.sql"
T0 = 1796171000


def usage(requests=0, inp=0, out=0, cache_read=0, cache_write=0, cost=0.0):
    return {"requests": requests, "inputTokens": inp, "outputTokens": out,
            "cacheReadTokens": cache_read, "cacheWriteTokens": cache_write, "costUsd": cost}


def make_state_db(path, sessions):
    """sessions: {id: (model, calls, in, out, cache_read, cache_write, estimated, actual)}"""
    db = sqlite3.connect(path)
    db.execute("CREATE TABLE sessions (id TEXT PRIMARY KEY, source TEXT NOT NULL, model TEXT, "
               "started_at REAL NOT NULL, input_tokens INTEGER DEFAULT 0, "
               "output_tokens INTEGER DEFAULT 0, cache_read_tokens INTEGER DEFAULT 0, "
               "cache_write_tokens INTEGER DEFAULT 0, estimated_cost_usd REAL, "
               "actual_cost_usd REAL, api_call_count INTEGER DEFAULT 0, "
               "system_prompt TEXT, title TEXT)")
    for sid, (model, calls, i, o, cr, cw, est, act) in sessions.items():
        db.execute("INSERT INTO sessions (id, source, model, started_at, input_tokens, "
                   "output_tokens, cache_read_tokens, cache_write_tokens, estimated_cost_usd, "
                   "actual_cost_usd, api_call_count, system_prompt, title) "
                   "VALUES (?, 'kanban', ?, 0, ?, ?, ?, ?, ?, ?, ?, 'SECRET-PROMPT', 'SECRET-TITLE')",
                   (sid, model, i, o, cr, cw, est, act, calls))
    db.commit()
    db.close()


def event(run, db, session):
    return {"kind": "owner_admitted", "run_id": run,
            "payload": {"db": str(db), "session_id": session, "request_id": "kanban:[]",
                        "pid": 1, "birth": 1.0}}


def card(cid, title, assignee, key, runs, events):
    return {"task": {"id": cid, "title": title, "assignee": assignee, "idempotency_key": key,
                     "status": "done"},
            "runs": [{"id": r, "profile": assignee, "started_at": s} for r, s in runs],
            "events": events}


class UsageTest(unittest.TestCase):
    def setUp(self):
        self.work = Path(tempfile.mkdtemp(prefix="usage-test-"))
        self.addCleanup(shutil.rmtree, self.work)
        self.home = self.work / "home"
        for profile in ("if-worker", "if-checker"):
            (self.home / "profiles" / profile).mkdir(parents=True)
        self.wdb = self.home / "profiles" / "if-worker" / "state.db"
        self.cdb = self.home / "profiles" / "if-checker" / "state.db"
        make_state_db(self.wdb, {
            "w1": ("model-a", 9, 20, 2000, 200000, 30000, 0.125, None),
            "w2": ("model-b", 5, 12, 1500, 100000, 28000, 0.005, None),
            "w3": ("model-a", 4, 10, 1000, 50000, 1000, None, 0.5),
            "w4": ("model-a", 3, 1, 1, 1, 1, 1.0, None),
        })
        make_state_db(self.cdb, {"c1": ("model-a", 6, 14, 1400, 177000, 8000, 0.05, None),
                                 "c2": ("model-a", 2, 2, 2, 2, 2, 0.25, None)})
        self.state = self.work / "board.json"
        self.log = self.work / "hermes.log"
        self.cwd = self.work / "project"
        self.cwd.mkdir()
        self.env = dict(os.environ, ISSUE_FLOW_HERMES_BIN=str(FAKE_HERMES),
                        FAKE_HERMES_USAGE=str(self.state), FAKE_HERMES_LOG=str(self.log))
        self.env.pop("ISSUE_FLOW_BOARD", None)
        self.env["HERMES_HOME"] = str(self.home / "profiles" / "if-pm")     # a run from a card of the PM
        self.cards = {
            # two runs on different models, then a completion run with no owner_admitted event
            "t_1": card("t_1", "#13 clamp", "if-worker", "if-issue:13",
                        [(1, T0), (2, T0 + 1000), (3, T0 + 2000)],
                        [event(1, self.wdb, "w1"), event(2, self.wdb, "w2")]),
            "t_2": card("t_2", "check #13 @c89d665", "if-checker", "if-check:13:" + "a" * 40,
                        [(4, T0 + 100)], [event(4, self.cdb, "c1")]),
            "t_3": card("t_3", "issue 7: add subtract", "if-worker", None,
                        [(5, T0 + 5000)], [event(5, self.wdb, "w3")]),
            "t_4": card("t_4", "fix it", "if-worker", "if-fix:9:2",
                        [(6, T0 + 6000)], [event(6, self.wdb, "w4")]),
            "t_5": card("t_5", "verify #11 @abc1234", "if-verifier", "if-verify:11:" + "b" * 40,
                        [(7, T0 + 7000)], [event(7, self.cdb, "c2")]),
            "t_6": card("t_6", "no number here", "if-worker", None, [(8, T0 + 8000)], []),
        }
        self.write_board()

    def write_board(self):
        self.state.write_text(json.dumps({"cards": self.cards}))

    def run_script(self, *args, env=None, cwd=None, check=True):
        done = subprocess.run([sys.executable, str(SCRIPT), "--hermes-home", str(self.home), *args],
                              capture_output=True, text=True, env=env or self.env,
                              cwd=cwd or self.cwd)
        if check:
            self.assertEqual(done.returncode, 0, done.stderr)
        return done

    def report(self, *args):
        done = self.run_script("--board", "b", *args)
        self.assertEqual(len(done.stdout.strip().splitlines()), 1)
        return json.loads(done.stdout)

    def by_card(self, report):
        return {c["card"]: c for c in report["cards"]}

    def test_two_runs_on_different_models(self):
        rep = self.report()
        runs = self.by_card(rep)["t_1"]["runs"]
        self.assertEqual([r["model"] for r in runs], ["model-a", "model-b", None])
        self.assertEqual(runs[0], {"run": 1, "startedAt": T0, "model": "model-a", "requests": 9,
                                   "inputTokens": 20, "outputTokens": 2000,
                                   "cacheReadTokens": 200000, "cacheWriteTokens": 30000,
                                   "costUsd": 0.125, "session": "w1", "missing": False,
                                   "children": usage(), "auxiliary": usage()})
        self.assertEqual(rep["board"], "b")

    def test_roles_from_assignees(self):
        cards = self.by_card(self.report())
        self.assertEqual({k: v["role"] for k, v in cards.items()},
                         {"t_1": "worker", "t_2": "checker", "t_3": "worker", "t_4": "worker",
                          "t_5": "verifier", "t_6": "worker"})

    def test_issue_derivation(self):
        cards = self.by_card(self.report())
        self.assertEqual({k: v["issue"] for k, v in cards.items()},
                         {"t_1": 13, "t_2": 13, "t_3": 7, "t_4": 9, "t_5": 11, "t_6": None})

    def test_issue_from_title_when_key_is_unknown(self):
        self.cards["t_6"]["task"]["title"] = "#21 something"
        self.cards["t_6"]["task"]["idempotency_key"] = "other:99"
        self.write_board()
        self.assertEqual(self.by_card(self.report())["t_6"]["issue"], 21)

    def test_issue_filter(self):
        rep = self.report("--issue", "13")
        self.assertEqual(sorted(self.by_card(rep)), ["t_1", "t_2"])
        rep = self.report("--issue", "7", "--issue", "11")
        self.assertEqual(sorted(self.by_card(rep)), ["t_3", "t_5"])
        self.assertEqual(self.report("--issue", "99")["cards"], [])
        self.assertEqual(self.report("--issue", "99")["total"]["runs"], 0)

    def test_since_filters_by_run_start(self):
        since = datetime.datetime.fromtimestamp(T0 + 1000, datetime.timezone.utc).isoformat()
        rep = self.report("--since", since)
        runs = self.by_card(rep)["t_1"]["runs"]
        self.assertEqual([r["run"] for r in runs], [2, 3])
        self.assertNotIn("t_2", self.by_card(rep))
        self.assertEqual(self.report("--since", "2027-01-01")["cards"], [])
        self.assertEqual(self.run_script("--board", "b", "--since", "nope", check=False).returncode, 1)

    def test_run_without_owner_admitted_is_missing(self):
        run = self.by_card(self.report())["t_6"]["runs"][0]
        self.assertTrue(run["missing"])
        self.assertIsNone(run["session"])
        self.assertEqual((run["requests"], run["inputTokens"], run["costUsd"]), (0, 0, 0))

    def test_missing_state_db_and_unknown_session(self):
        self.cdb.unlink()
        self.cards["t_3"]["events"] = [event(5, self.wdb, "no-such-session")]
        self.cards["t_4"]["events"] = [event(6, self.work / "nowhere" / "state.db", "w4")]
        self.write_board()
        rep = self.report()
        cards = self.by_card(rep)
        self.assertTrue(cards["t_2"]["runs"][0]["missing"])
        self.assertEqual(cards["t_2"]["runs"][0]["session"], "c1")
        self.assertTrue(cards["t_3"]["runs"][0]["missing"])
        # the event path is gone, so the profile's db under --hermes-home answers
        self.assertFalse(cards["t_4"]["runs"][0]["missing"])
        self.wdb.write_bytes(b"not a database")
        rep = self.report()
        self.assertTrue(all(r["missing"] for c in rep["cards"] for r in c["runs"]))
        self.assertEqual(rep["total"]["costUsd"], 0)

    def test_totals_are_exact_sums(self):
        rep = self.report()
        runs = [(c["role"], r) for c in rep["cards"] for r in c["runs"]]
        total = rep["total"]
        self.assertEqual(total["runs"], 8)
        self.assertEqual(total["missing"], 2)
        self.assertEqual(total["requests"], 9 + 5 + 6 + 4 + 3 + 2)
        self.assertEqual(total["inputTokens"], 20 + 12 + 14 + 10 + 1 + 2)
        self.assertEqual(total["costUsd"], 0.125 + 0.005 + 0.05 + 0.5 + 1.0 + 0.25)  # actual used when no estimate
        for name in ("requests", "inputTokens", "outputTokens", "cacheReadTokens",
                     "cacheWriteTokens"):
            self.assertEqual(total[name], sum(r[name] for _, r in runs))
            self.assertEqual(sum(v[name] for v in rep["byRole"].values()), total[name])
            self.assertEqual(sum(v[name] for v in rep["byModel"].values()), total[name])
        self.assertAlmostEqual(sum(v["costUsd"] for v in rep["byRole"].values()), total["costUsd"])

    def test_totals_by_role_and_model(self):
        rep = self.report()
        self.assertEqual(sorted(rep["byRole"]), ["checker", "verifier", "worker"])
        self.assertEqual(rep["byRole"]["worker"]["runs"], 6)
        self.assertEqual(rep["byRole"]["worker"]["requests"], 9 + 5 + 4 + 3)
        self.assertEqual(rep["byRole"]["checker"]["costUsd"], 0.05)
        self.assertEqual(sorted(rep["byModel"]), ["model-a", "model-b", "unknown"])
        self.assertEqual(rep["byModel"]["model-b"]["requests"], 5)
        self.assertEqual(rep["byModel"]["unknown"]["runs"], 2)
        self.assertEqual(rep["byModel"]["unknown"]["missing"], 2)

    def test_no_state_db_content_is_printed(self):
        for fmt in ("json", "text"):
            out = self.run_script("--board", "b", "--format", fmt).stdout
            self.assertNotIn("SECRET", out)

    def test_text_format(self):
        out = self.run_script("--board", "b", "--format", "text").stdout
        lines = out.splitlines()
        self.assertTrue(all(len(line) <= 100 for line in lines), max(map(len, lines)))
        self.assertEqual(lines[0].split(), ["card", "issue", "role", "model", "reqs", "input",
                                            "output", "cache_rd", "cache_wr", "cost_usd"])
        self.assertTrue(lines[1].startswith("t_1 "))
        self.assertIn("#13", lines[1])
        self.assertIn("(missing)", out)
        total = next(line for line in lines if line.startswith("TOTAL"))
        self.assertEqual(total.split()[1:3], ["8", "run(s)"])
        self.assertEqual(total.split()[-1], "1.9300")
        self.assertIn("2 run(s) have no readable session", out)
        self.assertTrue(any(line.startswith("model") and "model-b" in line for line in lines))

    def test_text_format_stays_within_100_columns_with_long_names(self):
        self.wdb.unlink()
        make_state_db(self.wdb, {"w1": ("a-very-long-model-name-" + "x" * 40, 9, 12345678901,
                                        12345678901, 12345678901, 12345678901, 123.4, None)})
        out = self.run_script("--board", "b", "--format", "text").stdout
        self.assertTrue(all(len(line) <= 100 for line in out.splitlines()))

    def test_board_resolution(self):
        env = dict(self.env)
        # none: exit 1 and a `usage.py:` line
        done = self.run_script(env=env, check=False)
        self.assertEqual(done.returncode, 1)
        self.assertTrue(done.stderr.startswith("usage.py: no board"), done.stderr)
        self.assertEqual(done.stdout, "")
        # local file
        (self.cwd / ".issue-flow.hermes.local.json").write_text('{"board": "from-file"}')
        self.assertEqual(json.loads(self.run_script(env=env).stdout)["board"], "from-file")
        # environment beats the file
        env["ISSUE_FLOW_BOARD"] = "from-env"
        self.assertEqual(json.loads(self.run_script(env=env).stdout)["board"], "from-env")
        # flag beats the environment
        self.assertEqual(json.loads(self.run_script("--board", "from-flag", env=env).stdout)["board"],
                         "from-flag")
        calls = [json.loads(line)["argv"] for line in self.log.read_text().splitlines()]
        self.assertEqual({a[2] for a in calls}, {"from-file", "from-env", "from-flag"})

    def test_cli_calls_are_read_only(self):
        self.run_script("--board", "b")
        calls = [json.loads(line)["argv"] for line in self.log.read_text().splitlines()]
        self.assertEqual(calls[0], ["kanban", "--board", "b", "list", "--archived", "--json"])
        self.assertTrue(all(a[3] in ("list", "show") for a in calls))
        self.assertEqual(len(calls), 1 + len(self.cards))

    def test_hermes_failure_is_one_stderr_line(self):
        env = dict(self.env, ISSUE_FLOW_HERMES_BIN=str(self.work / "no-such-hermes"))
        done = self.run_script("--board", "b", env=env, check=False)
        self.assertEqual(done.returncode, 1)
        self.assertEqual(done.stdout, "")
        self.assertTrue(done.stderr.startswith("usage.py: "))
        self.assertEqual(len(done.stderr.strip().splitlines()), 1)

    def shows(self):
        calls = [json.loads(line)["argv"] for line in self.log.read_text().splitlines()]
        return [a[4] for a in calls if a[3] == "show"]

    def test_jobs_1_and_jobs_6_give_identical_output(self):
        for fmt in ("json", "text"):
            one = self.run_script("--board", "b", "--format", fmt, "--jobs", "1").stdout
            six = self.run_script("--board", "b", "--format", fmt, "--jobs", "6").stdout
            self.assertEqual(one, six)
        self.assertEqual([c["card"] for c in self.report("--jobs", "6")["cards"]],
            ["t_1", "t_2", "t_3", "t_4", "t_5", "t_6"])  # order of `list`

    def test_each_call_names_the_default_profile_only_for_a_default_home(self):
        """The home is the HERMES_HOME that `hermes` gets, not `--hermes-home` (contract 12.183)."""
        self.cards = {"t_1": self.cards["t_1"]}
        self.write_board()
        for home, profile in ((str(self.home), ["-p", "default"]), (None, ["-p", "default"]),
                              (str(self.home / "profiles" / "if-pm"), [])):
            with self.subTest(home=home):
                env = {key: value for key, value in self.env.items() if key != "HERMES_HOME"}
                if home is not None:
                    env["HERMES_HOME"] = home
                self.log.unlink(missing_ok=True)
                self.run_script("--board", "b", env=env)
                calls = [json.loads(line)["argv"] for line in self.log.read_text().splitlines()]
                start = [*profile, "kanban", "--board", "b"]
                self.assertEqual(calls, [[*start, "list", "--archived", "--json"], [*start, "show", "t_1", "--json"]])

    def test_jobs_must_be_positive(self):
        done = self.run_script("--board", "b", "--jobs", "0", check=False)
        self.assertEqual(done.returncode, 1)
        self.assertTrue(done.stderr.startswith("usage.py: "))

    def test_since_skips_show_for_a_card_completed_before_the_cutoff(self):
        self.cards["t_2"]["task"]["completed_at"] = T0 + 500  # old: its only run began at T0+100
        self.cards["t_3"]["task"]["completed_at"] = T0 + 5500  # not before the cut-off
        self.write_board()
        since = datetime.datetime.fromtimestamp(T0 + 1000, datetime.timezone.utc).isoformat()
        with_skip = self.report("--since", since)
        self.assertNotIn("t_2", self.shows())
        self.assertIn("t_3", self.shows())
        self.assertIn("t_1", self.shows())  # no completed_at: still shown
        self.log.unlink()
        for cid in ("t_2", "t_3"):
            self.cards[cid]["task"].pop("completed_at")
        self.write_board()
        self.assertEqual(self.report("--since", since), with_skip)  # same output without the skip
        self.assertIn("t_2", self.shows())
        self.log.unlink()
        self.report()  # no --since: nothing skipped
        self.assertEqual(len(self.shows()), len(self.cards))

    def test_a_failing_show_fails_the_command_with_one_line(self):
        env = dict(self.env, FAKE_HERMES_FAIL_SHOW="t_3")
        for jobs in ("1", "6"):
            done = self.run_script("--board", "b", "--jobs", jobs, env=env, check=False)
            self.assertEqual(done.returncode, 1)
            self.assertEqual(done.stdout, "")
            self.assertTrue(done.stderr.startswith("usage.py: "), done.stderr)
            self.assertIn("t_3", done.stderr)
            self.assertEqual(len(done.stderr.strip().splitlines()), 1)

    def test_board_db_option_reads_the_database_directly(self):
        path = self.work / "kanban.db"
        db = sqlite3.connect(path)
        db.executescript(
            "CREATE TABLE tasks (id TEXT PRIMARY KEY, title TEXT, assignee TEXT, "
            "idempotency_key TEXT, created_at INTEGER);"
            "CREATE TABLE task_events (id INTEGER PRIMARY KEY AUTOINCREMENT, task_id TEXT, "
            "run_id INTEGER, kind TEXT, payload TEXT, created_at INTEGER);"
            "CREATE TABLE task_runs (id INTEGER PRIMARY KEY AUTOINCREMENT, task_id TEXT, "
            "profile TEXT, status TEXT, started_at INTEGER, ended_at INTEGER);")
        db.execute("INSERT INTO tasks VALUES ('t_9', '#13 clamp', 'if-worker', 'if-issue:13', 1)")
        db.execute("INSERT INTO task_runs (task_id, profile, status, started_at) "
                   "VALUES ('t_9', 'if-worker', 'done', ?)", (T0,))
        db.execute("INSERT INTO task_events (task_id, run_id, kind, payload, created_at) "
                   "VALUES ('t_9', 1, 'owner_admitted', ?, 1)",
                   (json.dumps(event(1, self.wdb, "w1")["payload"]),))
        db.commit()
        db.close()
        before = path.read_bytes()
        rep = json.loads(self.run_script("--board", "b", "--board-db", str(path)).stdout)
        self.assertEqual(rep["cards"][0]["runs"][0]["requests"], 9)
        self.assertEqual(rep["cards"][0]["issue"], 13)
        self.assertEqual(path.read_bytes(), before)
        self.assertFalse(self.log.exists())  # the fake hermes was not called


# The numbers of one session: (model, requests, input, output, cache read, cache write, cost).
RUN = ("model-a", 10, 100, 1000, 10000, 500, 1.0)
CHILD = ("model-b", 4, 40, 400, 4000, 200, 0.5)
GRANDCHILD = ("model-b", 2, 20, 200, 2000, 100, 0.25)
AUX = ("model-c", 1, 5, 50, 500, 0, 0.125)

NO_ROWS = "Children and auxiliary calls are not counted: the state database has no rows for them."
OTHER_FORM = "The state database has another form: {} of {} run(s) are not counted."
FOOTER = "Board b. Cost is Hermes's own estimate (estimated_cost_usd)."


def line(first, issue, role, model, numbers, width=9):
    """One line of the table. `width` is that of the first column: its widest cell, here mostly `+children`."""
    return f"{first:<{width}} {issue:<5} {role:<8} {model:<8} {numbers}"


HEAD = line("card", "issue", "role", "model", "reqs input output cache_rd cache_wr cost_usd")
RUN_TEXT = "  10   100   1000    10000      500   1.0000"
CHILD_TEXT = "   4    40    400     4000      200   0.5000"
BOTH_CHILDREN_TEXT = "   6    60    600     6000      300   0.7500"
AUX_TEXT = "   1     5     50      500        0   0.1250"
NOTHING_TEXT = "   0     0      0        0        0   0.0000"


def sub(kind, numbers):
    return line(kind, "", "", "", numbers)


class UsageChildrenTest(unittest.TestCase):
    """The children and the auxiliary calls of a run (contract 12.203)."""

    def setUp(self):
        self.work = Path(tempfile.mkdtemp(prefix="usage-children-test-"))
        self.addCleanup(shutil.rmtree, self.work)
        self.db = self.work / "state.db"
        self.state = self.work / "board.json"
        self.env = dict(os.environ, ISSUE_FLOW_HERMES_BIN=str(FAKE_HERMES), FAKE_HERMES_USAGE=str(self.state),
                        FAKE_HERMES_LOG=str(self.work / "hermes.log"), HERMES_HOME=str(self.work))
        self.cards = {"t_1": card("t_1", "#13 clamp", "if-worker", "if-issue:13", [(1, T0)],
                                  [event(1, self.db, "s")])}
        db = sqlite3.connect(self.db)
        db.executescript(SCHEMA.read_text())
        db.close()
        self.session("s", RUN)

    def sql(self, statement, values=()):
        db = sqlite3.connect(self.db)
        db.execute(statement, values)
        db.commit()
        db.close()

    def session(self, sid, numbers, parent=None, marker=None, end_reason=None):
        """One session as Hermes writes it: the row of `sessions` and its main-loop row of usage."""
        config = json.dumps({"_delegate_from": marker or parent, "api_key": "SECRET-KEY"}) if parent else None
        model, calls, inp, out, cread, cwrite, cost = numbers
        self.sql("INSERT INTO sessions (id, source, model, model_config, system_prompt, title, parent_session_id, "
                 "started_at, end_reason, api_call_count, input_tokens, output_tokens, cache_read_tokens, "
                 "cache_write_tokens, estimated_cost_usd) "
                 "VALUES (?, ?, ?, ?, 'SECRET-PROMPT', ?, ?, 0, ?, ?, ?, ?, ?, ?, ?)",
                 (sid, "subagent" if parent else "cli", model, config, f"SECRET-{sid}", parent, end_reason,
                  calls, inp, out, cread, cwrite, cost))
        self.usage_row(sid, "", numbers)

    def usage_row(self, sid, task, numbers):
        model, calls, inp, out, cread, cwrite, cost = numbers
        self.sql("INSERT INTO session_model_usage (session_id, model, task, api_call_count, input_tokens, "
                 "output_tokens, cache_read_tokens, cache_write_tokens, estimated_cost_usd) "
                 "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)", (sid, model, task, calls, inp, out, cread, cwrite, cost))

    def outputs(self):
        """The JSON report and the lines of the text report. Both runs leave the database as it was."""
        self.state.write_text(json.dumps({"cards": self.cards}))
        before = self.db.read_bytes()
        found = []
        for fmt in ("json", "text"):
            done = subprocess.run([sys.executable, str(SCRIPT), "--board", "b", "--format", fmt],
                                  capture_output=True, text=True, env=self.env, cwd=self.work)
            self.assertEqual(done.returncode, 0, done.stderr)
            self.assertNotIn("SECRET", done.stdout)
            found.append(done.stdout)
        self.assertEqual(self.db.read_bytes(), before)
        return json.loads(found[0]), found[1].splitlines()

    def expected(self, children, auxiliary, all_, models, note=None):
        """The whole report of the one run `s`. `models` has the entries of `byModel` beside `model-a`."""
        run = dict(run=1, startedAt=T0, model="model-a", **usage(*RUN[1:]), session="s", missing=False,
                   children=children, auxiliary=auxiliary)
        summed = dict(runs=1, missing=0, **usage(*RUN[1:]), children=children, auxiliary=auxiliary)
        by_model = {"model-a": dict(summed, children=usage(), auxiliary=usage())}
        for model, (kind, numbers) in models.items():
            by_model[model] = dict(runs=0, missing=0, **usage(), children=usage(), auxiliary=usage())
            by_model[model][kind] = numbers
        return {"board": "b",
                "cards": [{"card": "t_1", "title": "#13 clamp", "issue": 13, "role": "worker", "runs": [run],
                           "children": children, "auxiliary": auxiliary}],
                "byRole": {"worker": summed}, "byModel": by_model, "total": dict(summed, all=all_), "note": note}

    def test_one_child(self):
        self.session("c", CHILD, parent="s")
        report, text = self.outputs()
        self.assertEqual(report, self.expected(usage(*CHILD[1:]), usage(), usage(14, 140, 1400, 14000, 700, 1.5),
                                               {"model-b": ("children", usage(*CHILD[1:]))}))
        self.assertEqual(text, [
            HEAD,
            line("t_1", "#13", "worker", "model-a", RUN_TEXT),
            sub("+children", CHILD_TEXT),
            "",
            line("role", "", "worker", "1 run(s)", RUN_TEXT),
            sub("+children", CHILD_TEXT),
            line("model", "", "1 run(s)", "model-a", RUN_TEXT),
            line("model", "", "0 run(s)", "model-b", NOTHING_TEXT),
            sub("+children", CHILD_TEXT),
            line("TOTAL", "", "", "1 run(s)", RUN_TEXT),
            sub("+children", CHILD_TEXT),
            sub("ALL", "  14   140   1400    14000      700   1.5000"),
            "",
            FOOTER])

    def test_a_child_of_a_child(self):
        self.session("c", CHILD, parent="s")
        self.session("g", GRANDCHILD, parent="c")
        report, text = self.outputs()
        both = usage(6, 60, 600, 6000, 300, 0.75)
        self.assertEqual(report, self.expected(both, usage(), usage(16, 160, 1600, 16000, 800, 1.75),
                                               {"model-b": ("children", both)}))
        self.assertEqual(text, [
            HEAD,
            line("t_1", "#13", "worker", "model-a", RUN_TEXT),
            sub("+children", BOTH_CHILDREN_TEXT),
            "",
            line("role", "", "worker", "1 run(s)", RUN_TEXT),
            sub("+children", BOTH_CHILDREN_TEXT),
            line("model", "", "1 run(s)", "model-a", RUN_TEXT),
            line("model", "", "0 run(s)", "model-b", NOTHING_TEXT),
            sub("+children", BOTH_CHILDREN_TEXT),
            line("TOTAL", "", "", "1 run(s)", RUN_TEXT),
            sub("+children", BOTH_CHILDREN_TEXT),
            sub("ALL", "  16   160   1600    16000      800   1.7500"),
            "",
            FOOTER])

    def test_a_child_a_child_of_a_child_and_an_auxiliary_call(self):
        self.session("c", CHILD, parent="s")
        self.session("g", GRANDCHILD, parent="c")
        self.usage_row("s", "compression", AUX)
        report, text = self.outputs()
        both = usage(6, 60, 600, 6000, 300, 0.75)
        self.assertEqual(report, self.expected(both, usage(*AUX[1:]), usage(17, 165, 1650, 16500, 800, 1.875),
                                               {"model-b": ("children", both),
                                                "model-c": ("auxiliary", usage(*AUX[1:]))}))
        def row(first, issue, role, model, numbers):
            return line(first, issue, role, model, numbers, width=10)

        def under(kind, numbers):
            return row(kind, "", "", "", numbers)

        self.assertEqual(text, [
            row("card", "issue", "role", "model", "reqs input output cache_rd cache_wr cost_usd"),
            row("t_1", "#13", "worker", "model-a", RUN_TEXT),
            under("+children", BOTH_CHILDREN_TEXT),
            under("+auxiliary", AUX_TEXT),
            "",
            row("role", "", "worker", "1 run(s)", RUN_TEXT),
            under("+children", BOTH_CHILDREN_TEXT),
            under("+auxiliary", AUX_TEXT),
            row("model", "", "1 run(s)", "model-a", RUN_TEXT),
            row("model", "", "0 run(s)", "model-b", NOTHING_TEXT),
            under("+children", BOTH_CHILDREN_TEXT),
            row("model", "", "0 run(s)", "model-c", NOTHING_TEXT),
            under("+auxiliary", AUX_TEXT),
            row("TOTAL", "", "", "1 run(s)", RUN_TEXT),
            under("+children", BOTH_CHILDREN_TEXT),
            under("+auxiliary", AUX_TEXT),
            under("ALL", "  17   165   1650    16500      800   1.8750"),
            "",
            FOOTER])

    def test_the_auxiliary_call_of_a_child_counts_as_auxiliary(self):
        self.session("c", CHILD, parent="s")
        self.usage_row("c", "compression", AUX)
        report, _ = self.outputs()
        self.assertEqual(report["total"]["auxiliary"], usage(*AUX[1:]))
        self.assertEqual(report["total"]["children"], usage(*CHILD[1:]))

    def test_a_voice_turn_and_a_cache_keep_alive_are_in_the_run_already(self):
        self.usage_row("s", "voice_chat", AUX)
        self.usage_row("s", "cache_warm", AUX)
        report, _ = self.outputs()
        self.assertEqual(report, self.expected(usage(), usage(), usage(*RUN[1:]), {}, NO_ROWS))

    def test_a_session_of_another_run_counts_only_at_its_run(self):
        self.session("c", CHILD, parent="s")
        self.session("g", GRANDCHILD, parent="c")
        self.cards["t_2"] = card("t_2", "#14 next", "if-worker", "if-issue:14", [(2, T0)], [event(2, self.db, "c")])
        report, _ = self.outputs()
        self.assertEqual([(c["card"], c["children"]) for c in report["cards"]],
                         [("t_1", usage()), ("t_2", usage(*GRANDCHILD[1:]))])
        self.assertEqual(report["total"], dict(runs=2, missing=0, **usage(14, 140, 1400, 14000, 700, 1.5),
                                               children=usage(*GRANDCHILD[1:]), auxiliary=usage(),
                                               all=usage(16, 160, 1600, 16000, 800, 1.75)))

    def test_a_loop_of_parents_counts_each_session_once(self):
        self.session("c", CHILD, parent="s", marker="g")  # found through its parent; its marker closes a loop
        self.session("g", GRANDCHILD, parent="c")
        report, _ = self.outputs()
        self.assertEqual(report["total"]["children"], usage(6, 60, 600, 6000, 300, 0.75))

    def test_only_delegated_rows_and_their_continuations_are_children(self):
        self.session("c", CHILD, parent="s", end_reason="compression")
        self.session("c2", GRANDCHILD, parent="c", marker="s")  # a continuation keeps the marker of its child
        self.sql("INSERT INTO sessions (id, source, parent_session_id, started_at, input_tokens, model_config) "
                 "VALUES ('branch', 'cli', 's', 0, 999, '{\"_branched_from\": \"s\"}')")
        self.sql("INSERT INTO sessions (id, source, parent_session_id, started_at, input_tokens, model_config) "
                 "VALUES ('odd', 'cli', 's', 0, 999, 'not JSON')")
        report, _ = self.outputs()
        self.assertEqual(report["total"]["children"], usage(6, 60, 600, 6000, 300, 0.75))

    def test_a_database_with_no_rows_for_them_gives_the_present_numbers_and_one_line(self):
        report, text = self.outputs()
        self.assertEqual(report, self.expected(usage(), usage(), usage(*RUN[1:]), {}, NO_ROWS))

        def row(first, issue, role, model, numbers):
            return line(first, issue, role, model, numbers, width=5)  # no row `+children`: "model" is the widest

        self.assertEqual(text, [
            row("card", "issue", "role", "model", "reqs input output cache_rd cache_wr cost_usd"),
            row("t_1", "#13", "worker", "model-a", RUN_TEXT),
            "",
            row("role", "", "worker", "1 run(s)", RUN_TEXT),
            row("model", "", "1 run(s)", "model-a", RUN_TEXT),
            row("TOTAL", "", "", "1 run(s)", RUN_TEXT),
            "",
            FOOTER,
            NO_ROWS])

    def test_a_database_without_the_tables_and_columns_gives_the_present_numbers_and_one_line(self):
        self.db.unlink()
        make_state_db(self.db, {"s": (RUN[0], *RUN[1:], None)})
        note = OTHER_FORM.format("children and auxiliary calls", 1)
        report, text = self.outputs()
        self.assertEqual(report, self.expected(usage(), usage(), usage(*RUN[1:]), {}, note))
        self.assertEqual(text[-2:], [FOOTER, note])
        self.assertEqual(text[1], line("t_1", "#13", "worker", "model-a", RUN_TEXT, width=5))

    def test_a_database_without_the_usage_table_still_counts_the_children(self):
        self.session("c", CHILD, parent="s")
        self.sql("DROP TABLE session_model_usage")
        report, _ = self.outputs()
        self.assertEqual(report["note"], OTHER_FORM.format("auxiliary calls", 1))
        self.assertEqual(report["total"]["children"], usage(*CHILD[1:]))

    def test_a_database_without_the_parent_column_still_counts_the_auxiliary_calls(self):
        self.usage_row("s", "compression", AUX)
        self.sql("ALTER TABLE sessions RENAME COLUMN model_config TO config")
        report, _ = self.outputs()
        self.assertEqual(report["note"], OTHER_FORM.format("children", 1))
        self.assertEqual(report["total"]["auxiliary"], usage(*AUX[1:]))

    def test_no_line_when_no_run_has_a_readable_session(self):
        self.cards["t_1"]["events"] = []
        report, _ = self.outputs()
        self.assertIsNone(report["note"])
        self.assertEqual(report["total"]["all"], usage())


if __name__ == "__main__":
    unittest.main()
