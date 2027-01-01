"""Tests for the five routes of contract 12.8 in plugins/issue-flow-projects/dashboard/plugin_api.py:

    GET  /ideas/{slug}/questions           -> projects.py idea questions --slug S
    POST /ideas/{slug}/questions/request   -> projects.py idea questions --slug S --request
    POST /ideas/{slug}/answers             -> projects.py idea answer --slug S --answers-file=<temporary file>
    POST /ideas/{slug}/plan                -> projects.py idea plan --slug S [--force]
    POST /ideas/{slug}/approve -> projects.py idea approve --slug S --commit SHA
    POST /ideas/{slug}/continue            -> projects.py idea continue --slug S

POST /ideas/{slug}/hand-off (contract 12.32) has the class HandOffRoute.

The ticket server of contract 12.11.9 and the routes POST /ideas/{slug}/restart and /wake have their classes at the end.

Like the idea cases of tests/test_projects_plugin.py (class IdeaRoutes), the plugin is pointed at a stand-in for
projects.py that records its argument list and the content of the answers file while it runs. Nothing touches the
real Hermes home, the gateway or the network.
"""

import importlib.util
import json
import os
import subprocess
import sys
import textwrap
import time
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parent.parent


def load(name, path):
    spec = importlib.util.spec_from_file_location(name, path)
    module = importlib.util.module_from_spec(spec)
    sys.modules[name] = module
    keep, sys.dont_write_bytecode = sys.dont_write_bytecode, True
    try:
        spec.loader.exec_module(module)
    finally:
        sys.dont_write_bytecode = keep
    return module


plugin_tests = load("projects_plugin_tests_for_idea_routes", ROOT / "tests" / "test_projects_plugin.py")
PluginBase, router_available = plugin_tests.PluginBase, plugin_tests.router_available

FAKE_SCRIPT = textwrap.dedent("""
    import json, os, sys
    argv = sys.argv[1:]
    entry = {"argv": argv}
    for arg in argv:
        if arg.startswith("--kickoff-file="):
            path = arg.split("=", 1)[1]
            entry["kickoffPath"] = path
            entry["kickoff"] = open(path, encoding="utf-8").read()
        if arg.startswith("--text-file="):
            path = arg.split("=", 1)[1]
            entry["textPath"] = path
            entry["text"] = open(path, encoding="utf-8").read()
            entry["mode"] = os.stat(path).st_mode & 0o777
        if arg.startswith("--answers-file="):
            path = arg.split("=", 1)[1]
            entry["answersPath"] = path
            entry["answers"] = open(path, encoding="utf-8").read()
            entry["mode"] = os.stat(path).st_mode & 0o777
    if "--ticket-stdin" in argv:
        entry["stdin"] = sys.stdin.readline()
    entry["env"] = {k: v for k, v in os.environ.items() if "tkt-" in v}
    with open(os.environ["FAKE_IDEA_LOG"], "a") as handle:
        handle.write(json.dumps(entry) + "\\n")
    if os.environ.get("FAKE_IDEA_FAIL"):
        print(os.environ.get("FAKE_IDEA_OUT", ""))
        print(os.environ["FAKE_IDEA_FAIL"], file=sys.stderr)
        sys.exit(1)
    print(json.dumps({"ok": True, "repositories": [1, 2, 3]} if "hand-off" in argv else {"ok": True}))
""")


class Fake(PluginBase):
    def setUp(self):
        super().setUp()
        self.fake = self.tmp / "fake_projects.py"
        self.fake.write_text(FAKE_SCRIPT)
        self.log = self.tmp / "fake-idea.log"
        patcher = mock.patch.dict(os.environ, {"ISSUE_FLOW_PROJECTS_SCRIPT": str(self.fake), "FAKE_IDEA_LOG": str(self.log)})
        patcher.start()
        self.addCleanup(patcher.stop)
        os.environ.pop("FAKE_IDEA_FAIL", None)

    def runs(self):
        return [json.loads(line) for line in self.log.read_text().splitlines()] if self.log.exists() else []

    def tail(self, run):
        self.assertEqual(run["argv"][:2], ["--hermes-home", str(self.home)])
        return run["argv"][2:]

    def timeouts(self):
        seen, real = [], subprocess.run

        def spy(argv, *args, **kwargs):
            seen.append(kwargs.get("timeout"))
            return real(argv, *args, **kwargs)

        patcher = mock.patch.object(self.api.subprocess, "run", side_effect=spy)
        patcher.start()
        self.addCleanup(patcher.stop)
        return seen

    def fails_with(self, status, function, *args):
        err = self.error(function, *args)
        self.assertEqual(err.status, status, err.detail)
        self.assertEqual(self.runs(), [], "a refused request starts no process")
        return err


GOOD = {"answers": [{"id": "Q1", "option": "a", "text": None}, {"id": "Q12", "option": None, "text": "Our own way."}],
        "note": "Thanks.\nSecond line é 日本"}
READ = {"commit": "1a2b3c4d" * 5}
# File names with the words of rules that give 400, 404, 500, 502 and 503.
UNNAMED_FILES = ("docs/specs/features/is not valid.md, docs/specs/features/no idea with slug.md, "
                 "docs/specs/features/x; 1 of 3 repositories are done; run the same command again to continue, "
                 "docs/specs/features/cannot reach Discord.md, docs/specs/features/no saved SSH machine.md")


class QuestionRoutes(Fake):
    def test_get_questions_is_one_quick_call(self):
        seen = self.timeouts()
        self.assertEqual(self.api.get_idea_questions("inventory"), {"ok": True})
        self.assertEqual([self.tail(r) for r in self.runs()], [["idea", "questions", "--slug", "inventory"]])
        self.assertEqual(seen, [self.api.QUICK_TIMEOUT])

    def test_request_adds_the_flag_and_has_the_long_timeout(self):
        seen = self.timeouts()
        self.assertEqual(self.api.request_idea_questions("inventory"), {"ok": True})
        self.assertEqual([self.tail(r) for r in self.runs()], [["idea", "questions", "--slug", "inventory", "--request"]])
        self.assertEqual(seen, [self.api.IDEA_ADD_TIMEOUT])

    def test_bad_slugs_are_400_before_any_process(self):
        for slug in ("Bad", "a b", "x" * 42, "", "../x", None, 5, "$(id)"):
            with self.subTest(slug=slug):
                self.fails_with(400, self.api.get_idea_questions, slug)
                self.fails_with(400, self.api.request_idea_questions, slug)
                self.fails_with(400, self.api.post_idea_answers, slug, GOOD)
                self.fails_with(400, self.api.plan_idea, slug, {})
                self.fails_with(400, self.api.approve_idea, slug)

    def test_script_errors_map_to_statuses(self):
        cases = [("projects.py: no idea with slug 'inventory'", 404),
                 ("projects.py: the team is still working", 409),
                 ("projects.py: the question queue has a problem: questions.json is not valid JSON: x", 409),
                 ("projects.py: idea 'inventory' is in stage 'approved', not 'idea' or 'clarifications' or 'review' or 'plan'", 409),
                 ("projects.py: Q1 is not open: it is answered", 409),
                 ("projects.py: no question of the answers file is open: nothing to answer", 409),
                 ("projects.py: 2 blocking question(s) are still open: --force assumes them as well", 409),
                 ("projects.py: the plan is not ready for approval: stage plan, nothing to approve", 409),
                 ("projects.py: idea 'inventory': the planning room could not be read: x", 502),
                 ("projects.py: Q9 is not a question of questions.json", 400),
                 ("projects.py: Q1 has no option 'z'", 400),
                 ("projects.py: Q1 text must be 1 to 2000 characters", 400),
                 ("projects.py: the answers file is not valid: x", 400)]
        for message, status in cases:
            with self.subTest(message=message), mock.patch.dict(os.environ, {"FAKE_IDEA_FAIL": message}):
                for call in (lambda: self.api.get_idea_questions("inventory"), lambda: self.api.request_idea_questions("inventory"),
                             lambda: self.api.plan_idea("inventory", None), lambda: self.api.approve_idea("inventory", READ)):
                    err = self.error(call)
                    self.assertEqual((err.status, err.detail), (status, message))


class AnswerRoute(Fake):
    def test_the_answers_go_in_a_file_that_is_removed_afterwards(self):
        seen = self.timeouts()
        self.assertEqual(self.api.post_idea_answers("inventory", GOOD), {"ok": True})
        [run] = self.runs()
        path = run["answersPath"]
        self.assertEqual(self.tail(run), ["idea", "answer", "--slug", "inventory", f"--answers-file={path}"])
        self.assertEqual(json.loads(run["answers"]), GOOD, "the object arrives whole")
        self.assertEqual(run["mode"], 0o600, "a file only this process can read")
        self.assertFalse(Path(path).exists(), "removed after the call")
        self.assertFalse(any("Our own way" in a or "Thanks" in a for a in run["argv"]), "never on the command line")
        self.assertEqual(seen, [self.api.IDEA_ADD_TIMEOUT])

    def test_the_file_is_removed_when_the_script_fails_times_out_or_is_missing(self):
        with mock.patch.dict(os.environ, {"FAKE_IDEA_FAIL": "projects.py: Q1 is not open: it is answered"}):
            err = self.error(self.api.post_idea_answers, "inventory", GOOD)
        self.assertEqual((err.status, err.detail), (409, "projects.py: Q1 is not open: it is answered"))
        self.assertFalse(Path(self.runs()[0]["answersPath"]).exists())
        made, real = [], self.api.tempfile.mkstemp

        def spy(*args, **kwargs):
            handle, path = real(*args, **kwargs)
            made.append(path)
            return handle, path

        with mock.patch.object(self.api.tempfile, "mkstemp", side_effect=spy), \
                mock.patch.object(self.api.subprocess, "run", side_effect=subprocess.TimeoutExpired("x", 180)):
            err = self.error(self.api.post_idea_answers, "inventory", GOOD)
        self.assertEqual(err.status, 504)
        self.assertFalse(Path(made[0]).exists(), "removed after a timeout")
        with mock.patch.dict(os.environ, {"ISSUE_FLOW_PROJECTS_SCRIPT": str(self.tmp / "nope.py")}), \
                mock.patch.object(self.api.tempfile, "mkstemp", side_effect=spy):
            err = self.error(self.api.post_idea_answers, "inventory", GOOD)
        self.assertEqual(err.status, 503)
        self.assertFalse(Path(made[-1]).exists())

    def test_only_the_known_keys_are_passed_on_and_note_may_be_missing(self):
        self.api.post_idea_answers("inventory", {"answers": [{"id": "Q1", "option": "b", "extra": 1}], "other": 2})
        self.assertEqual(json.loads(self.runs()[0]["answers"]),
                         {"answers": [{"id": "Q1", "option": "b", "text": None}], "note": None})

    def test_the_limits_are_accepted(self):
        many = [{"id": f"Q{n}", "option": "a", "text": None} for n in range(1, 201)]
        self.api.post_idea_answers("inventory", {"answers": many})
        self.api.post_idea_answers("inventory", {"answers": [{"id": "Q1", "option": None, "text": "t" * 2000}], "note": "n" * 4000})
        self.api.post_idea_answers("inventory", {"answers": [{"id": "Q1", "option": "a", "text": "ok\tline\nbreak"}], "note": ""})
        self.assertEqual(len(json.loads(self.runs()[0]["answers"])["answers"]), 200)
        self.assertEqual(len(self.runs()), 3)

    def test_every_invalid_body_is_a_400_before_any_process_or_file(self):
        one = {"id": "Q1", "option": "a", "text": None}
        bad = [None, [], "x", {}, {"answers": []}, {"answers": "Q1"}, {"answers": [one] * 2},
               {"answers": [{"id": "Q%d" % n, "option": "a"} for n in range(1, 202)]},
               {"answers": ["Q1"]}, {"answers": [{"option": "a"}]}, {"answers": [{"id": "q1", "option": "a"}]},
               {"answers": [{"id": "Q12345", "option": "a"}]}, {"answers": [{"id": 1, "option": "a"}]},
               {"answers": [{"id": "Q1"}]}, {"answers": [{"id": "Q1", "option": None, "text": None}]},
               {"answers": [{"id": "Q1", "option": None, "text": "   "}]},
               {"answers": [{"id": "Q1", "option": "A"}]}, {"answers": [{"id": "Q1", "option": "ab"}]},
               {"answers": [{"id": "Q1", "option": 1}]},
               {"answers": [{"id": "Q1", "text": "t" * 2001}]}, {"answers": [{"id": "Q1", "text": 5}]},
               {"answers": [{"id": "Q1", "text": "a\x07b"}]},
               {"answers": [one], "note": "n" * 4001}, {"answers": [one], "note": 5}, {"answers": [one], "note": "a\x00b"}]
        made = []
        with mock.patch.object(self.api.tempfile, "mkstemp", side_effect=lambda *a, **k: made.append(1)):
            for body in bad:
                with self.subTest(body=str(body)[:60]):
                    self.fails_with(400, self.api.post_idea_answers, "inventory", body)
        self.assertEqual(made, [], "no temporary file for a refused request")


class PlanAndApproveRoutes(Fake):
    def test_plan_without_a_body_or_force_is_the_plain_command(self):
        seen = self.timeouts()
        for body in (None, {}, {"force": False}):
            self.api.plan_idea("inventory", body)
        self.assertEqual([self.tail(r) for r in self.runs()], [["idea", "plan", "--slug", "inventory"]] * 3)
        self.assertEqual(seen, [self.api.IDEA_ADD_TIMEOUT] * 3)

    def test_plan_with_force_adds_the_flag(self):
        self.api.plan_idea("inventory", {"force": True})
        self.assertEqual([self.tail(r) for r in self.runs()], [["idea", "plan", "--slug", "inventory", "--force"]])

    def test_a_bad_plan_body_is_a_400(self):
        for body in ([], "x", {"force": "yes"}, {"force": 1}, {"force": None}):
            with self.subTest(body=body):
                self.fails_with(400, self.api.plan_idea, "inventory", body)

    def test_approve_is_one_call_and_hands_the_commit_on(self):
        seen = self.timeouts()
        self.assertEqual(self.api.approve_idea("inventory", READ), {"ok": True})
        self.assertEqual([self.tail(r) for r in self.runs()],
                         [["idea", "approve", "--slug", "inventory", "--commit", READ["commit"]]])
        self.assertEqual(seen, [self.api.IDEA_ADD_TIMEOUT])

    def test_approve_without_a_commit_or_with_a_bad_one_is_a_422(self):
        for body in (None, {}, [], "x", {"commit": None}, {"commit": 5}, {"commit": ""}, {"commit": "HEAD"},
                     {"commit": "a" * 39}, {"commit": "a" * 65}, {"commit": "g" * 40}, {"commit": "a" * 40 + "\n"},
                     {"commit": "--force"}):
            with self.subTest(body=body):
                err = self.error(self.api.approve_idea, "inventory", body)
                self.assertEqual((err.status, err.detail),
                                 (422, "commit is not valid: 40 to 64 hexadecimal characters"))
        self.assertEqual(self.runs(), [])

    def test_approve_gives_409_and_the_line_of_the_script(self):
        for line in ("projects.py: the planning folder has uncommitted changes: docs/specs/spec.md",
                     "projects.py: the plan changed since you read it at 1a2b3c4; it is at 5d6e7f8 now, read it again"):
            with self.subTest(line=line), mock.patch.dict(os.environ, {"FAKE_IDEA_FAIL": line}):
                err = self.error(self.api.approve_idea, "inventory", READ)
                self.assertEqual((err.status, err.detail), (409, line))

    def test_approve_gives_409_for_a_feature_file_that_no_entry_names(self):
        """Contract 12.64. The names of the files hold the words of other rules."""
        for files in ("docs/specs/features/02-vault.md, docs/specs/features/03-keys.md", UNNAMED_FILES):
            line = (f"projects.py: no repository of the plan has these files: {files}; name each one in "
                    "docs/specs/repositories.json, or delete it")
            with self.subTest(files=files), mock.patch.dict(os.environ, {"FAKE_IDEA_FAIL": line}):
                self.assertEqual(self.api.dispatch("POST", "/ideas/inventory/approve", READ), (409, {"detail": line}))

    def test_continue_is_one_call_and_has_no_body(self):
        seen = self.timeouts()
        self.assertEqual(self.api.continue_idea("inventory"), {"ok": True})
        self.assertEqual([self.tail(r) for r in self.runs()], [["idea", "continue", "--slug", "inventory"]])
        self.assertEqual(seen, [self.api.IDEA_ADD_TIMEOUT])
        for slug in ("Bad", "", None, "a b"):
            self.fails_with_extra(400, self.api.continue_idea, slug)

    def fails_with_extra(self, status, function, *args):
        err = self.error(function, *args)
        self.assertEqual(err.status, status)

    def test_continue_errors_map_to_409(self):
        for message in ("projects.py: the team has not stopped at its discussion limit: nothing to continue",
                        "projects.py: the team is still working",
                        "projects.py: the room's last activity event has no discussion_event_id: nothing to continue"):
            with mock.patch.dict(os.environ, {"FAKE_IDEA_FAIL": message}):
                err = self.error(self.api.continue_idea, "inventory")
            self.assertEqual((err.status, err.detail), (409, message))


class InterviewRoutes(Fake):
    BASE = {"client": "acme", "slug": "inv"}

    def test_interview_with_a_kickoff_adds_the_flag_and_the_file(self):
        seen = self.timeouts()
        self.assertEqual(self.api.add_idea({**self.BASE, "interview": True, "kickoff": "First words."}), {"ok": True})
        [run] = self.runs()
        self.assertEqual(self.tail(run), ["idea", "add", "--client", "acme", "--slug", "inv", "--interview",
                                          f"--kickoff-file={run['kickoffPath']}"])
        self.assertEqual(run["kickoff"], "First words.")
        self.assertFalse(Path(run["kickoffPath"]).exists(), "removed afterwards")
        self.assertEqual(seen, [self.api.IDEA_ADD_TIMEOUT])

    def test_the_kickoff_is_optional_with_the_interview(self):
        for extra in ({}, {"kickoff": None}, {"kickoff": ""}, {"kickoff": "  \n\t "}):
            with self.subTest(extra=extra):
                self.api.add_idea({**self.BASE, "interview": True, **extra})
        runs = self.runs()
        self.assertEqual(len(runs), 4)
        for run in runs:
            self.assertEqual(self.tail(run), ["idea", "add", "--client", "acme", "--slug", "inv", "--interview"])
            self.assertNotIn("kickoffPath", run)

    def test_interview_false_or_null_is_the_old_behaviour(self):
        self.api.add_idea({**self.BASE, "interview": False, "kickoff": "x"})
        self.api.add_idea({**self.BASE, "interview": None, "kickoff": "x"})
        for run in self.runs():
            self.assertNotIn("--interview", run["argv"])
        self.log.unlink()
        for body in ({**self.BASE, "interview": False}, {**self.BASE, "interview": None, "kickoff": ""}):
            self.fails_with(400, self.api.add_idea, body)

    def test_interview_keeps_the_other_fields(self):
        self.api.add_idea({**self.BASE, "interview": True, "name": "Stock", "members": ["if-pm", "if-ux"]})
        self.assertEqual(self.tail(self.runs()[0]), ["idea", "add", "--client", "acme", "--slug", "inv", "--name=Stock",
                                                     "--members=if-pm,if-ux", "--interview"])

    def test_every_invalid_body_is_a_400_before_any_process(self):
        for extra in ({"interview": "yes"}, {"interview": 1}, {"interview": [True]}, {"interview": True, "kickoff": "k" * 8001},
                      {"interview": True, "kickoff": 5}, {"interview": True, "kickoff": ["x"]},
                      {"interview": True, "kickoff": "bad\x00byte"}, {"interview": True, "slug": "Bad"},
                      {"interview": True, "client": None}, {"interview": True, "members": ["if-pm"]},
                      {"interview": True, "name": "n" * 81}):
            with self.subTest(extra=str(extra)[:50]):
                self.fails_with(400, self.api.add_idea, {**self.BASE, "kickoff": "ok", **extra})

    def test_the_kickoff_file_is_removed_when_the_script_fails(self):
        with mock.patch.dict(os.environ, {"FAKE_IDEA_FAIL": "projects.py: idea 'inv' already exists"}):
            err = self.error(self.api.add_idea, {**self.BASE, "interview": True, "kickoff": "x"})
        self.assertEqual(err.status, 409)
        self.assertFalse(Path(self.runs()[0]["kickoffPath"]).exists())

    def test_start_is_one_call_with_the_long_timeout(self):
        seen = self.timeouts()
        self.assertEqual(self.api.start_idea("inv"), {"ok": True})
        self.assertEqual([self.tail(r) for r in self.runs()], [["idea", "start", "--slug", "inv"]])
        self.assertEqual(seen, [self.api.IDEA_ADD_TIMEOUT])
        self.log.unlink()
        for slug in ("Bad", "", None, "a b", "../x", 5):
            with self.subTest(slug=slug):
                self.fails_with(400, self.api.start_idea, slug)

    def test_start_and_refusal_errors_map_to_statuses(self):
        cases = [("projects.py: the team has not started: finish the interview and start the team", 409),
                 ("projects.py: idea 'inv' is in stage 'idea', not 'interview'", 409),
                 ("projects.py: the team is still working", 409),
                 ("projects.py: idea.md is empty: hold the interview first, or write the idea into it", 409),
                 ("projects.py: no idea with slug 'inv'", 404)]
        for message, status in cases:
            with self.subTest(message=message), mock.patch.dict(os.environ, {"FAKE_IDEA_FAIL": message}):
                err = self.error(self.api.start_idea, "inv")
                self.assertEqual(err.detail, message)
                if status:
                    self.assertEqual(err.status, status)
        for call in (self.api.get_idea_questions, self.api.request_idea_questions,
                     lambda slug: self.api.approve_idea(slug, READ),
                     self.api.continue_idea, lambda slug: self.api.plan_idea(slug, None),
                     lambda slug: self.api.post_idea_answers(slug, GOOD)):
            with mock.patch.dict(os.environ, {"FAKE_IDEA_FAIL": cases[0][0]}):
                self.assertEqual(self.error(call, "inv").status, 409)


@unittest.skipUnless(router_available(), "fastapi or httpx is not importable in this interpreter: "
                     "the FastAPI router layer is not exercised (the route functions are, above)")
class RouterLayer(Fake):
    def setUp(self):
        super().setUp()
        from fastapi import FastAPI
        from fastapi.testclient import TestClient
        app = FastAPI()
        app.include_router(self.api.router, prefix="/api/plugins/issue-flow-projects")
        self.client = TestClient(app)
        self.base = "/api/plugins/issue-flow-projects/ideas"

    def test_the_five_routes_are_mounted(self):
        found = {(m, r.path) for r in self.api.router.routes for m in r.methods}
        self.assertTrue({("GET", "/ideas/{slug}/questions"), ("POST", "/ideas/{slug}/questions/request"),
                         ("POST", "/ideas/{slug}/answers"), ("POST", "/ideas/{slug}/plan"),
                         ("POST", "/ideas/{slug}/approve"), ("POST", "/ideas/{slug}/continue"),
                         ("POST", "/ideas/{slug}/restart"), ("POST", "/ideas/{slug}/wake"),
                         ("POST", "/ideas/{slug}/members"),
                         ("GET", "/ideas/{slug}/spec"), ("GET", "/ideas/{slug}/spec/page"),
                         ("POST", "/ideas/{slug}/spec/comments"),
                         ("DELETE", "/ideas/{slug}/spec/comments/{comment_id}")} <= found)

    def test_over_http(self):
        c, b = self.client, self.base
        self.assertEqual(c.get(f"{b}/inv/questions").json(), {"ok": True})
        self.assertEqual(c.post(f"{b}/inv/questions/request").status_code, 200)
        r = c.post(f"{b}/inv/answers", json=GOOD)
        self.assertEqual(r.status_code, 200, r.text)
        self.assertEqual(c.post(f"{b}/inv/plan").status_code, 200)
        self.assertEqual(c.post(f"{b}/inv/plan", json={"force": True}).status_code, 200)
        self.assertEqual(c.post(f"{b}/inv/approve", json=READ).status_code, 200)
        self.assertEqual(c.post(f"{b}/inv/continue").json(), {"ok": True})
        runs = self.runs()
        self.assertEqual([self.tail(r)[:2] for r in runs], [["idea", "questions"], ["idea", "questions"], ["idea", "answer"],
                                                           ["idea", "plan"], ["idea", "plan"], ["idea", "approve"],
                                                           ["idea", "continue"]])
        self.assertEqual(json.loads(runs[2]["answers"]), GOOD)
        self.assertEqual(["--force" in r["argv"] for r in runs[3:5]], [False, True])

    def test_the_approve_route_without_a_commit_is_a_422_over_http_and_rpc(self):
        c, b = self.client, self.base
        detail = "commit is not valid: 40 to 64 hexadecimal characters"
        for body in (None, {}, {"commit": "HEAD"}):
            with self.subTest(body=body):
                r = c.post(f"{b}/inv/approve", json=body)
                self.assertEqual((r.status_code, r.json()), (422, {"detail": detail}))
                self.assertEqual(self.api.dispatch("POST", "/ideas/inv/approve", body), (422, {"detail": detail}))
        self.assertEqual(c.post(f"{b}/inv/approve", json=["x"]).status_code, 422)
        self.assertEqual(self.runs(), [])

    def test_the_start_route_and_the_interview_body(self):
        c, b = self.client, self.base
        found = {(m, r.path) for r in self.api.router.routes for m in r.methods}
        self.assertIn(("POST", "/ideas/{slug}/start"), found)
        self.assertEqual(c.post(f"{b}/inv/start").json(), {"ok": True})
        r = c.post(b, json={"client": "acme", "slug": "inv", "interview": True})
        self.assertEqual(r.status_code, 200, r.text)
        self.assertEqual(c.post(b, json={"client": "acme", "slug": "inv", "interview": "yes"}).status_code, 400)
        self.assertEqual(c.post(b, json={"client": "acme", "slug": "inv"}).status_code, 400)
        runs = self.runs()
        self.assertEqual([self.tail(r) for r in runs], [["idea", "start", "--slug", "inv"],
                                                        ["idea", "add", "--client", "acme", "--slug", "inv", "--interview"]])

    def test_statuses_and_details(self):
        c, b = self.client, self.base
        r = c.post(f"{b}/Bad/answers", json=GOOD)
        self.assertEqual(r.status_code, 400)
        r = c.post(f"{b}/inv/answers", json={"answers": []})
        self.assertEqual(r.status_code, 400)
        r = c.post(f"{b}/inv/plan", json={"force": "x"})
        self.assertEqual(r.status_code, 400)
        self.assertEqual(self.runs(), [])
        with mock.patch.dict(os.environ, {"FAKE_IDEA_FAIL": "projects.py: the team is still working"}):
            for r in (c.post(f"{b}/inv/answers", json=GOOD), c.post(f"{b}/inv/plan"), c.post(f"{b}/inv/approve", json=READ),
                      c.post(f"{b}/inv/continue"),
                      c.post(f"{b}/inv/questions/request")):
                self.assertEqual((r.status_code, r.json()["detail"]), (409, "projects.py: the team is still working"))
        with mock.patch.dict(os.environ, {"FAKE_IDEA_FAIL": "projects.py: no idea with slug 'inv'"}):
            self.assertEqual(c.get(f"{b}/inv/questions").status_code, 404)


# ---- contract 12.11.9: the ticket server, the ticket on stdin, the two routes ------------------

FAKE_HERMES = textwrap.dedent("""\
    #!%(python)s
    import json, os, sys, time
    argv = sys.argv[1:]
    log = os.environ["FAKE_TICKET_LOG"]
    def note(entry):
        with open(log, "a") as handle:
            handle.write(json.dumps(entry) + "\\n")
    default_home = os.path.basename(os.path.dirname(os.environ.get("HERMES_HOME") or "")) != "profiles"
    if argv != (["-p", "default"] if default_home else []) + ["gateway", "tickets", "--serve"]:
        sys.exit(9)
    starts = sum(1 for line in open(log) if json.loads(line)["event"] == "start") if os.path.exists(log) else 0
    note({"event": "start", "pid": os.getpid(), "home": os.environ.get("HERMES_HOME"), "argv": argv})
    mode = os.environ.get("FAKE_TICKET_MODE", "ok")
    if mode == "die-first" and starts == 0:
        sys.stdin.readline()
        sys.exit(1)                      # the first child ends without an answer
    if mode == "hang":
        sys.stdin.readline()
        time.sleep(60)
    hello = False
    count = 0
    for raw in sys.stdin:                # ends when the backend closes the pipe
        request = json.loads(raw)
        note({"event": "request", "id": request["id"], "purpose": request.get("purpose")})
        if mode == "refuse":
            print(json.dumps({"id": request["id"], "ok": False, "error": {"code": "forbidden"}}), flush=True)
            continue
        if mode == "error":
            print(json.dumps({"type": "error", "error": {"code": "no_gateway"}}), flush=True)
            sys.exit(1)
        if not hello and mode != "nohello":
            print(json.dumps({"type": "hello", "protocol": 1, "endpoint": {"api_origin": "http://127.0.0.1:9999"}}), flush=True)
            hello = True
        count += 1
        print("not json at all", flush=True)
        print(json.dumps({"id": request["id"], "ok": True, "ticket": "tkt-%%d-%%d" %% (os.getpid(), count), "expires_in": 30}), flush=True)
    note({"event": "end", "pid": os.getpid()})
""")


class TicketServerBase(Fake):
    def setUp(self):
        super().setUp()
        self.hermes = self.tmp / "fake-hermes"
        self.hermes.write_text(FAKE_HERMES % {"python": sys.executable})
        self.hermes.chmod(0o755)
        self.ticket_log = self.tmp / "tickets.log"
        patcher = mock.patch.dict(os.environ, {"ISSUE_FLOW_HERMES_BIN": str(self.hermes), "FAKE_TICKET_LOG": str(self.ticket_log)})
        patcher.start()
        self.addCleanup(patcher.stop)
        os.environ.pop("FAKE_TICKET_MODE", None)

    def server(self, mode="ok", wait=None):
        os.environ["FAKE_TICKET_MODE"] = mode
        server = self.api.TicketServer(wait) if wait is not None else self.api.TicketServer()
        self.addCleanup(server.close)
        return server

    def events(self, name=None):
        if not self.ticket_log.exists():
            return []
        found = [json.loads(line) for line in self.ticket_log.read_text().splitlines()]
        return [e for e in found if name is None or e["event"] == name]

    def wait_for(self, check, seconds=5):
        end = time.monotonic() + seconds
        while time.monotonic() < end:
            if check():
                return True
            time.sleep(0.02)
        return check()


class TicketServer(TicketServerBase):
    def test_the_child_names_the_default_profile_for_the_default_home(self):
        self.assertIsNotNone(self.server().take())
        self.assertEqual([(e["home"], e["argv"]) for e in self.events("start")],
                         [(str(self.home), ["-p", "default", "gateway", "tickets", "--serve"])])

    def test_the_child_for_the_home_of_a_profile_has_no_profile_option(self):
        home = self.home / "profiles" / "if-pm"
        with mock.patch.dict(os.environ, {"ISSUE_FLOW_HERMES_HOME": str(home)}):
            self.assertIsNotNone(self.server().take())
        self.assertEqual([(e["home"], e["argv"]) for e in self.events("start")],
                         [(str(home), ["gateway", "tickets", "--serve"])])

    def test_one_child_serves_many_calls(self):
        server = self.server()
        taken = [server.take() for _ in range(3)]
        self.assertTrue(all(t and t["origin"] == "http://127.0.0.1:9999" for t in taken), taken)
        self.assertEqual(len({t["ticket"] for t in taken}), 3, "a new ticket for each call")
        self.assertEqual(len(self.events("start")), 1, "one child")
        self.assertEqual([e["id"] for e in self.events("request")], [1, 2, 3], "a new id for each request")
        self.assertEqual({e["purpose"] for e in self.events("request")}, {"interactive"})
        self.assertEqual(self.events("start")[0]["home"], str(self.home), "the environment of room_client.get_ticket")

    def test_the_child_ends_when_the_pipe_closes_and_close_is_safe_to_repeat(self):
        server = self.server()
        self.assertIsNotNone(server.take())
        pid = self.events("start")[0]["pid"]
        server.close()
        server.close()
        self.assertTrue(self.wait_for(lambda: self.events("end")), "the child saw the end of its stdin")
        with self.assertRaises(OSError):
            os.kill(pid, 0)          # no longer there (waited for)
        self.assertIsNotNone(server.take(), "a new child after close")
        self.assertEqual(len(self.events("start")), 2)

    def test_a_dead_child_is_replaced(self):
        server = self.server()
        self.assertIsNotNone(server.take())
        server.child.kill()
        server.child.wait()
        again = server.take()
        self.assertIsNotNone(again)
        self.assertEqual(len(self.events("start")), 2)
        self.assertEqual(again["origin"], "http://127.0.0.1:9999", "the new child's hello gives the origin")

    def test_a_child_that_dies_during_the_wait_gives_none_and_the_next_call_starts_a_new_one(self):
        server = self.server("die-first")
        started = time.monotonic()
        self.assertIsNone(server.take())
        self.assertLess(time.monotonic() - started, 5, "the end of the output is seen at once, not after the wait")
        self.assertIsNone(server.child)
        self.assertIsNotNone(server.take())
        self.assertEqual(len(self.events("start")), 2)

    def test_a_missing_answer_ends_the_child_after_the_wait(self):
        server = self.server("hang", wait=0.4)
        started = time.monotonic()
        self.assertIsNone(server.take())
        self.assertTrue(0.3 < time.monotonic() - started < 5)
        self.assertIsNone(server.child, "the child is ended")
        pid = self.events("start")[0]["pid"]
        with self.assertRaises(OSError):
            os.kill(pid, 0)

    def test_the_wait_is_ten_seconds(self):
        self.assertEqual(self.api.TICKET_WAIT, 10)
        self.assertEqual(self.api.TicketServer().wait, 10)

    def test_a_refusal_an_error_line_and_a_missing_hello_give_none(self):
        for mode in ("refuse", "error", "nohello"):
            with self.subTest(mode=mode):
                server = self.server(mode, wait=2)
                self.assertIsNone(server.take())
                self.assertIsNone(server.child)

    def test_a_missing_hermes_gives_none_without_an_error(self):
        os.environ["ISSUE_FLOW_HERMES_BIN"] = str(self.tmp / "no-such-hermes")
        server = self.server()
        self.assertIsNone(server.take())
        self.assertIsNone(server.take(), "and again: every call tries to start one")
        self.assertEqual(self.events(), [])

    def test_calls_in_parallel_are_answered_one_after_the_other(self):
        import threading
        server = self.server()
        found = []
        threads = [threading.Thread(target=lambda: found.append(server.take())) for _ in range(4)]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join(20)
        self.assertEqual(len({t["ticket"] for t in found if t}), 4)
        self.assertEqual(len(self.events("start")), 1)


class TicketOnStdin(TicketServerBase):
    def with_server(self, mode="ok"):
        server = self.server(mode)
        patcher = mock.patch.object(self.api, "TICKETS", server)
        patcher.start()
        self.addCleanup(patcher.stop)
        return server

    def test_an_idea_command_gets_the_ticket_on_stdin_only(self):
        server = self.with_server()
        self.assertEqual(self.api.get_idea("inventory"), {"ok": True})
        (run,) = self.runs()
        self.assertEqual(run["argv"], ["--hermes-home", str(self.home), "--ticket-stdin", "idea", "show", "--slug", "inventory"])
        line = json.loads(run["stdin"])
        self.assertEqual(set(line), {"origin", "ticket"})
        self.assertEqual(line["origin"], "http://127.0.0.1:9999")
        self.assertTrue(line["ticket"].startswith("tkt-"))
        self.assertTrue(run["stdin"].endswith("\n") and run["stdin"].count("\n") == 1, "one line")
        self.assertNotIn(line["ticket"], json.dumps(run["argv"]), "never on the command line")
        self.assertEqual(run["env"], {}, "never in the environment")
        self.assertEqual(len(self.events("request")), 1)
        server.close()

    def test_every_idea_command_but_list_asks_for_a_ticket(self):
        self.with_server()
        self.api.list_ideas()
        self.assertEqual(self.events(), [], "idea list asks for no ticket")
        self.api.get_idea("a"); self.api.delete_idea("a", True); self.api.get_idea_questions("a"); self.api.request_idea_questions("a")
        self.api.plan_idea("a"); self.api.approve_idea("a", READ); self.api.start_idea("a"); self.api.continue_idea("a")
        self.api.restart_idea("a"); self.api.wake_idea("a")
        self.api.post_idea_answers("a", GOOD)
        self.api.add_idea({"client": "acme", "slug": "a", "kickoff": "Hi"})
        runs = self.runs()
        self.assertEqual(len(runs), 13)
        for run in runs[1:]:
            self.assertIn("--ticket-stdin", run["argv"], run["argv"])
            self.assertIn("ticket", json.loads(run["stdin"]))
        self.assertNotIn("--ticket-stdin", runs[0]["argv"])
        self.assertNotIn("stdin", runs[0])
        self.assertEqual(len(self.events("start")), 1, "one child for all of them")
        self.assertEqual(len(self.events("request")), 12)

    def test_the_members_route_gets_the_ticket_on_stdin_only(self):
        self.with_server()
        self.assertEqual(self.api.members_idea("inventory", {"add": ["if-challenger"]}), {"ok": True})
        (run,) = self.runs()
        self.assertEqual(run["argv"], ["--hermes-home", str(self.home), "--ticket-stdin", "idea", "members", "--slug",
                                       "inventory", "--add=if-challenger"])
        self.assertEqual(set(json.loads(run["stdin"])), {"origin", "ticket"})
        self.assertEqual(run["env"], {})

    def test_other_commands_ask_for_no_ticket(self):
        self.with_server()
        self.api.get_settings()
        self.api.list_projects(cards=False)
        self.assertEqual(self.events(), [])
        self.assertEqual([run["argv"][2:] for run in self.runs()], [["settings", "get"], ["list"]])

    def test_without_a_ticket_the_call_is_as_before(self):
        self.with_server("refuse")
        self.api.get_idea("inventory")
        (run,) = self.runs()
        self.assertEqual(run["argv"], ["--hermes-home", str(self.home), "idea", "show", "--slug", "inventory"])
        self.assertNotIn("stdin", run)

    def test_a_missing_hermes_runs_the_script_without_a_ticket(self):
        os.environ["ISSUE_FLOW_HERMES_BIN"] = str(self.tmp / "no-such-hermes")
        self.with_server()
        self.assertEqual(self.api.restart_idea("inventory"), {"ok": True})
        self.assertNotIn("--ticket-stdin", self.runs()[0]["argv"])

    def test_no_ticket_in_an_error_or_a_log(self):
        self.with_server()
        os.environ["FAKE_IDEA_FAIL"] = "idea inventory: the planning room could not be read: gateway down"
        with self.assertLogs(level="DEBUG") as logs, self.assertRaises(self.api.PluginError) as caught:
            import logging
            logging.getLogger().debug("probe")
            self.api.wake_idea("inventory")
        ticket = json.loads(self.runs()[0]["stdin"])["ticket"]
        self.assertNotIn(ticket, caught.exception.detail)
        self.assertNotIn(ticket, str(caught.exception))
        self.assertNotIn(ticket, "\n".join(logs.output))
        self.assertEqual(caught.exception.status, 502)
        source = Path(self.api.__file__).read_text(encoding="utf-8")
        self.assertNotRegex(source, r"\b(print|logging|logger)\b[^\n]*ticket", "the plugin never prints or logs a ticket")

    def test_a_script_that_times_out_leaks_no_ticket(self):
        self.with_server()
        with mock.patch.object(self.api.subprocess, "run", side_effect=subprocess.TimeoutExpired(["x"], 1)):
            err = self.error(self.api.restart_idea, "inventory")
        self.assertEqual(err.status, 504)
        self.assertNotIn("tkt-", err.detail)


class IdeaSpecRoutes(Fake):
    """Contract 12.12: the spec routes of an idea are the `spec` commands with `--idea`, and take no ticket."""

    def test_each_route_is_one_spec_call_with_the_flag(self):
        self.api.get_spec("inventory", True)
        self.api.get_spec_page("inventory", "html/feature-a.html", True)
        self.api.add_spec_comment("inventory", {"page": "index", "text": "Too big."}, True)
        self.api.delete_spec_comment("inventory", "c-0123456789", True)
        self.assertEqual([self.tail(r) for r in self.runs()], [
            ["spec", "show", "--slug", "inventory", "--idea"],
            ["spec", "page", "--slug", "inventory", "--idea", "--path=html/feature-a.html"],
            ["spec", "comment", "--slug", "inventory", "--idea", "--page", "index", "--text=Too big."],
            ["spec", "comment-remove", "--slug", "inventory", "--idea", "--id", "c-0123456789"]])

    def test_without_the_flag_the_calls_are_as_before(self):
        self.api.get_spec("inventory")
        self.api.get_spec_page("inventory", "spec.html")
        self.assertEqual([self.tail(r) for r in self.runs()], [["spec", "show", "--slug", "inventory"],
                                                               ["spec", "page", "--slug", "inventory", "--path=spec.html"]])

    def test_bad_input_is_a_400_before_any_process(self):
        self.fails_with(400, self.api.get_spec, "Bad", True)
        self.fails_with(400, self.api.get_spec_page, "inventory", "", True)
        self.assertEqual(self.runs(), [])


class RestartAndWakeRoutes(Fake):
    def test_restart_is_one_long_call(self):
        seen = self.timeouts()
        self.assertEqual(self.api.restart_idea("inventory"), {"ok": True})
        self.assertEqual([self.tail(r) for r in self.runs()], [["idea", "restart", "--slug", "inventory"]])
        self.assertEqual(seen, [self.api.IDEA_ADD_TIMEOUT], "the timeout of the add route")

    def test_wake_is_one_long_call(self):
        seen = self.timeouts()
        self.assertEqual(self.api.wake_idea("inventory"), {"ok": True})
        self.assertEqual([self.tail(r) for r in self.runs()], [["idea", "wake", "--slug", "inventory"]])
        self.assertEqual(seen, [self.api.IDEA_ADD_TIMEOUT])

    def test_bad_slugs_are_400_before_any_process(self):
        for slug in ("Bad", "a b", "x" * 42, "", "../x", None, 5):
            with self.subTest(slug=slug):
                self.fails_with(400, self.api.restart_idea, slug)
                self.fails_with(400, self.api.wake_idea, slug)

    def test_the_script_line_and_a_status(self):
        for message, status in (("no idea with slug 'x'", 404), ("no member waits to be woken", 409),
                                ("idea x is in stage 'interview': the team has not started", 409),
                                ("the team is still working", 409), ("idea x is not 'planning'", 409),
                                ("the planning room could not be read: gateway down", 502),
                                ("no free room id after ifp-idea-acme-x-r9", 500)):
            with self.subTest(message=message):
                os.environ["FAKE_IDEA_FAIL"] = message
                for function in (self.api.restart_idea, self.api.wake_idea):
                    err = self.error(function, "x")
                    self.assertEqual((err.status, err.detail), (status, message))

    @unittest.skipUnless(router_available(), "fastapi or httpx is not importable in this interpreter")
    def test_over_http(self):
        from fastapi import FastAPI
        from fastapi.testclient import TestClient
        app = FastAPI()
        app.include_router(self.api.router, prefix="/api/plugins/issue-flow-projects")
        client = TestClient(app)
        base = "/api/plugins/issue-flow-projects/ideas"
        self.assertEqual(client.post(f"{base}/inv/restart").json(), {"ok": True})
        self.assertEqual(client.post(f"{base}/inv/wake").json(), {"ok": True})
        self.assertEqual(client.post(f"{base}/Bad/wake").status_code, 400)
        os.environ["FAKE_IDEA_FAIL"] = "no member waits to be woken"
        r = client.post(f"{base}/inv/wake")
        self.assertEqual((r.status_code, r.json()["detail"]), (409, "no member waits to be woken"))
        self.assertEqual([self.tail(r)[:2] for r in self.runs()], [["idea", "restart"], ["idea", "wake"], ["idea", "wake"]])


class HandOffRoute(Fake):
    """Contract 12.32: POST /ideas/{slug}/hand-off is `idea hand-off`."""

    COMMAND = ["idea", "hand-off", "--slug", "inventory"]

    def test_the_argument_lists_and_the_time_limits(self):
        limit = self.api.SCRIPT_TIMEOUT
        dry = [*self.COMMAND, "--dry-run"]
        seen = self.timeouts()
        for body, runs, limits in (
                ({"dryRun": True}, [dry], [limit]),
                ({"dryRun": True, "only": ["Stock Scanner"], "discordCreate": True},
                 [[*self.COMMAND, "--only=Stock Scanner", "--dry-run"]], [limit]),
                ({}, [dry, self.COMMAND], [limit, 3 * limit]),
                ({"dryRun": False, "discordCreate": True}, [dry, [*self.COMMAND, "--discord-create"]],
                 [limit, 3 * limit]),
                ({"noDiscord": True}, [dry, [*self.COMMAND, "--no-discord"]], [limit, 3 * limit]),
                ({"only": ["inventory-api", "Stock Scanner"], "discordCreate": True},
                 [[*self.COMMAND, "--only=inventory-api,Stock Scanner", "--discord-create"]], [2 * limit])):
            with self.subTest(body=body):
                self.log.unlink(missing_ok=True)
                seen.clear()
                self.assertEqual(self.api.hand_off_idea("inventory", body), {"ok": True, "repositories": [1, 2, 3]})
                self.assertEqual([self.tail(r) for r in self.runs()], runs)
                self.assertEqual(seen, limits)

    def test_another_machine_gets_twice_the_time(self):
        limit = self.api.SCRIPT_TIMEOUT
        dry = [*self.COMMAND, "--dry-run"]
        seen = self.timeouts()
        for body, runs, limits in (
                ({"machine": "The-Beast_2.lan", "discordCreate": True},
                 [dry, [*self.COMMAND, "--discord-create", "--machine=The-Beast_2.lan"]], [limit, 6 * limit]),
                ({"machine": "local"}, [dry, self.COMMAND], [limit, 3 * limit]),
                ({"machine": "aibox", "dryRun": True}, [dry], [limit])):
            with self.subTest(body=body):
                self.log.unlink(missing_ok=True)
                seen.clear()
                self.api.hand_off_idea("inventory", body)
                self.assertEqual([self.tail(r) for r in self.runs()], runs)
                self.assertEqual(seen, limits)

    def test_the_saved_machines(self):
        self.assertEqual(self.api.dispatch("GET", "/machines")[0], 200)
        self.assertEqual([self.tail(r) for r in self.runs()], [["machines"]])

    def test_each_400_before_any_process(self):
        self.fails_with(400, self.api.hand_off_idea, "Bad", {})
        for body, detail in (
                (None, "the request body must be a JSON object"),
                ({"owner": "x"}, "unknown field 'owner'"),
                ({"machine": None}, "machine None is not valid"),
                ({"machine": "-oProxyCommand=x"}, "machine '-oProxyCommand=x' is not valid"),
                ({"machine": "a b"}, "machine 'a b' is not valid"),
                ({"dryRun": "yes"}, "dryRun is not valid: true or false"),
                ({"dryRun": None}, "dryRun is not valid: true or false"),
                ({"discordCreate": 1}, "discordCreate is not valid: true or false"),
                ({"discordCreate": None}, "discordCreate is not valid: true or false"),
                ({"noDiscord": None}, "noDiscord is not valid: true or false"),
                ({"noDiscord": True, "discordCreate": True}, "give discordCreate or noDiscord, not both"),
                *(({"only": only}, "only is not valid: a list of repository names of the layout")
                  for only in (None, "a", [], [""], [5], ["a,b"], ["a\nb"], ["x" * 201]))):
            with self.subTest(body=body):
                self.assertEqual(self.fails_with(400, self.api.hand_off_idea, "inventory", body).detail, detail)

    def test_the_script_lines_and_their_statuses(self):
        end = "1 of 3 repositories are done; run the same command again to continue"
        for message, status in (
                ("idea 'inventory' is 'planning'; approve the plan first", 409),
                ("there is no planning folder at /x", 409),
                ("the spec of idea 'inventory' has the status 'review'; the lead has not confirmed the approval yet", 409),
                ("the planning folder has uncommitted changes: docs/specs/spec.md", 409),
                ("the repository layout has 1 problem: docs/specs/repositories.json is not valid JSON: x", 409),
                ("inventory-web: the clients a and b both name the GitHub owner acme; set one of them", 409),
                ("inventory-web: acme/inventory-web exists and has commits; it is not a project of this idea", 409),
                ("inventory-web: the slug 'inventory-web' belongs to another project", 409),
                ("inventory-web: the path /x belongs to the project 'other'", 409),
                ("a hand-off of idea 'inventory' runs already", 409),
                ("the plan changed while it was read; run the same command again", 409),
                ("inventory-web: acme/inventory-web is public, but the layout says private", 409),
                ("inventory-web: acme/inventory-web is the repository of the project 'web'", 409),
                ("inventory-web: git reads another repository than acme/inventory-web: https://github.com/acme/web-kit; "
                 "look for insteadOf in the git configuration", 409),
                ("inventory-web: the clone at /x/is not valid reads another repository than acme/inventory-web: "
                 "https://github.com/acme/web-kit; look for insteadOf in the git configuration", 409),
                ("inventory-web: the clone at /x reads another repository than acme/inventory-web: "
                 f"https://github.com/acme/web-kit; look for insteadOf in the git configuration; {end}", 500),
                ("no repository named x in the layout", 400),
                ("no idea with slug 'inventory'", 404),
                ("cannot read the repository acme/x: gh failed: is not valid", 502),
                ("inventory-web: cannot read the repository acme/x: gh failed: is not valid", 502),
                ("the plan changed after its approval at 1a2b3c4: features/is not valid.md; approve the change with "
                 "idea amend, or take it back", 409),
                ("the approved commit of idea 'inventory' is not in the planning folder; change the plan with idea "
                 "amend and approve it again", 409),
                ("no Discord bot token: DISCORD_BOT_TOKEN is not in the environment", 503),
                (f"inventory-web: clone destination /x already exists; {end}", 500),
                ("no saved SSH machine 'aibox' on this host", 503),
                ("machine 'aibox' gave no answer: the key is not valid", 502),
                ("the projects.py on machine 'aibox' is too old for a transfer; install this version there first", 502),
                ("project 'inventory-web' on the target is another project", 409),
                ("project 'inventory-web' on the target is owned by 'x'; the source gave it away before", 409)):
            line = "projects.py: " + message
            with self.subTest(message=message), mock.patch.dict(os.environ, {"FAKE_IDEA_FAIL": line}):
                err = self.error(self.api.hand_off_idea, "inventory", {"only": ["a"]})
                self.assertEqual((err.status, err.detail), (status, line))

    def test_the_dry_run_and_the_hand_off_give_409_for_a_feature_file_that_no_entry_names(self):
        """Contract 12.64. The names of the files hold the words of other rules."""
        dry = [*self.COMMAND, "--dry-run"]
        for files in ("docs/specs/features/02-vault.md", UNNAMED_FILES):
            line = (f"projects.py: no repository of the plan has these files: {files}; name each one in "
                    "docs/specs/repositories.json, or delete it, and approve the change with idea amend")
            for body, run in (({"dryRun": True}, dry), ({}, dry), ({"only": ["a"]}, [*self.COMMAND, "--only=a"])):
                with self.subTest(files=files, body=body), mock.patch.dict(os.environ, {"FAKE_IDEA_FAIL": line}):
                    self.log.unlink(missing_ok=True)
                    self.assertEqual(self.api.dispatch("POST", "/ideas/inventory/hand-off", body),
                                     (409, {"detail": line}))
                    self.assertEqual([self.tail(r) for r in self.runs()], [run])

    def test_a_run_that_stops_gives_the_warnings_of_the_part_that_is_done(self):
        """Contract 12.52. The status is the one of the line, whatever a warning says."""
        end = "1 of 3 repositories are done; run the same command again to continue"
        for message, status in ((f"inventory-web: boom; {end}", 500), ("the team is still working", 409)):
            line = "projects.py: " + message
            for output, more in (
                    ({"warnings": ["a: is not valid", "b: no idea with slug"]},
                     " Warnings of the part that is done: a: is not valid; b: no idea with slug"),
                    ({"warnings": ["a: one"]}, " Warnings of the part that is done: a: one"),
                    ({"warnings": []}, ""), ({"warnings": "x"}, ""), ({}, ""), (["warnings"], ""), (None, "")):
                with self.subTest(message=message, output=output), mock.patch.dict(
                        os.environ, {"FAKE_IDEA_FAIL": line, "FAKE_IDEA_OUT": json.dumps(output)}):
                    self.assertEqual(self.api.dispatch("POST", "/ideas/inventory/hand-off", {"only": ["a"]}),
                                     (status, {"detail": line + more}))

    def test_the_route(self):
        self.assertEqual(self.api.dispatch("POST", "/ideas/inventory/hand-off", {"dryRun": True}),
                         (200, {"ok": True, "repositories": [1, 2, 3]}))
        self.assertEqual(self.api.dispatch("POST", "/ideas/inventory/hand-off", {"dryRun": 1}),
                         (400, {"detail": "dryRun is not valid: true or false"}))


class AmendRoute(Fake):
    """Contract 12.33: POST /ideas/{slug}/amend is `idea amend`, with the text in a file."""

    def test_the_text_goes_in_a_file_that_is_removed_afterwards(self):
        seen = self.timeouts()
        text = "Add a mobile app.\nKeep the API é."
        self.assertEqual(self.api.dispatch("POST", "/ideas/inventory/amend", {"text": text}), (200, {"ok": True}))
        [run] = self.runs()
        path = run["textPath"]
        self.assertEqual(self.tail(run), ["idea", "amend", "--slug", "inventory", f"--text-file={path}"])
        self.assertEqual((run["text"], run["mode"]), (text, 0o600))
        self.assertFalse(Path(path).exists())
        self.assertEqual(seen, [self.api.IDEA_ADD_TIMEOUT])

    def test_each_400_before_any_process(self):
        self.fails_with(400, self.api.amend_idea, "Bad", {"text": "x"})
        bad = "text is not valid: 1 to 4000 characters, no control characters"
        for body, detail in (
                (None, "the request body must be a JSON object"),
                ({"text": "x", "force": True}, "unknown field 'force'"),
                *(({"text": text} if text is not None else {}, bad)
                  for text in (None, 5, "", "  \n", "x" * 4001, "a\x00b", "a\ud800b"))):
            with self.subTest(body=str(body)[:60]):
                self.assertEqual(self.fails_with(400, self.api.amend_idea, "inventory", body).detail, detail)

    def test_the_script_lines_and_their_statuses(self):
        for message, status in (
                ("idea 'inventory' is 'planning'; an amendment is for an approved plan", 409),
                ("the team is still working", 409),
                ("the change is empty", 400),
                ("the change must be 1 to 4000 characters", 400),
                ("no idea with slug 'inventory'", 404)):
            line = "projects.py: " + message
            with self.subTest(message=message), mock.patch.dict(os.environ, {"FAKE_IDEA_FAIL": line}):
                err = self.error(self.api.amend_idea, "inventory", {"text": "x"})
                self.assertEqual((err.status, err.detail), (status, line))


class MembersRoute(Fake):
    """Contract 12.14.5: POST /ideas/{slug}/members is `idea members`, with the ticket and the add timeout."""

    def test_the_argument_lists(self):
        seen = self.timeouts()
        self.api.members_idea("inventory", {"add": ["if-challenger"]})
        self.api.members_idea("inventory", {"remove": ["if-architect-2", "if-ux"]})
        self.api.members_idea("inventory", {"add": ["if-ux", "if-qa"], "remove": ["if-product"]})
        self.api.members_idea("inventory", {"add": [], "remove": ["if-qa"]})
        self.api.members_idea("inventory", {"add": None, "remove": ["if-ux"]})
        self.assertEqual([self.tail(r) for r in self.runs()], [
            ["idea", "members", "--slug", "inventory", "--add=if-challenger"],
            ["idea", "members", "--slug", "inventory", "--remove=if-architect-2,if-ux"],
            ["idea", "members", "--slug", "inventory", "--add=if-ux,if-qa", "--remove=if-product"],
            ["idea", "members", "--slug", "inventory", "--remove=if-qa"],
            ["idea", "members", "--slug", "inventory", "--remove=if-ux"]])
        self.assertEqual(seen, [self.api.IDEA_ADD_TIMEOUT] * 5, "the timeout of the add route")

    def test_each_400_before_any_process(self):
        for slug in ("Bad", "a b", "x" * 42, "", "../x", None, 5):
            with self.subTest(slug=slug):
                self.fails_with(400, self.api.members_idea, slug, {"add": ["if-ux"]})
        for body in (None, [], "add", 5, {}, {"add": []}, {"remove": []}, {"add": [], "remove": []},
                     {"add": None, "remove": None}, {"other": ["if-ux"]},
                     {"add": "if-ux"}, {"add": {"a": 1}}, {"remove": 5}, {"add": [5]}, {"add": [None]},
                     {"add": ["if-ux", "Bad name"]}, {"remove": ["a,b"]}, {"add": ["../x"]}, {"add": [""]},
                     {"add": ["if-ux"], "remove": "if-qa"}):
            with self.subTest(body=body):
                self.fails_with(400, self.api.members_idea, "inventory", body)
        self.assertEqual(self.runs(), [])

    def test_the_script_line_and_a_status(self):
        for message, status in (("no idea with slug 'x'", 404), ("the team is still working", 409),
                                ("idea x is not 'planning'", 409),
                                ("a planning room has 2 to 6 members, not 7", 400),
                                ("members must not repeat a profile", 400),
                                ("the gateway does not serve the profile(s) if-challenger: rescan", 503),
                                ("the planning room could not be read: gateway down", 502)):
            with self.subTest(message=message):
                os.environ["FAKE_IDEA_FAIL"] = message
                err = self.error(self.api.members_idea, "x", {"add": ["if-challenger"]})
                self.assertEqual((err.status, err.detail), (status, message))

    @unittest.skipUnless(router_available(), "fastapi or httpx is not importable in this interpreter")
    def test_over_http(self):
        from fastapi import FastAPI
        from fastapi.testclient import TestClient
        app = FastAPI()
        app.include_router(self.api.router, prefix="/api/plugins/issue-flow-projects")
        client = TestClient(app)
        url = "/api/plugins/issue-flow-projects/ideas"
        self.assertEqual(client.post(f"{url}/inv/members", json={"add": ["if-challenger"]}).json(), {"ok": True})
        self.assertEqual(client.post(f"{url}/inv/members", json={}).status_code, 400)
        self.assertEqual(client.post(f"{url}/Bad/members", json={"add": ["if-ux"]}).status_code, 400)
        os.environ["FAKE_IDEA_FAIL"] = "the team is still working"
        r = client.post(f"{url}/inv/members", json={"add": ["if-challenger"]})
        self.assertEqual((r.status_code, r.json()["detail"]), (409, "the team is still working"))
        self.assertEqual([self.tail(r) for r in self.runs()], [
            ["idea", "members", "--slug", "inv", "--add=if-challenger"],
            ["idea", "members", "--slug", "inv", "--add=if-challenger"]])


if __name__ == "__main__":
    unittest.main()
