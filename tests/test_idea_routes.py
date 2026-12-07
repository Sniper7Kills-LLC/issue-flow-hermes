"""Tests for the five routes of contract 12.8 in plugins/issue-flow-projects/dashboard/plugin_api.py:

    GET  /ideas/{slug}/questions           -> projects.py idea questions --slug S
    POST /ideas/{slug}/questions/request   -> projects.py idea questions --slug S --request
    POST /ideas/{slug}/answers             -> projects.py idea answer --slug S --answers-file=<temporary file>
    POST /ideas/{slug}/plan                -> projects.py idea plan --slug S [--force]
    POST /ideas/{slug}/approve -> projects.py idea approve --slug S
    POST /ideas/{slug}/continue            -> projects.py idea continue --slug S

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
        if arg.startswith("--answers-file="):
            path = arg.split("=", 1)[1]
            entry["answersPath"] = path
            entry["answers"] = open(path, encoding="utf-8").read()
            entry["mode"] = os.stat(path).st_mode & 0o777
    with open(os.environ["FAKE_IDEA_LOG"], "a") as handle:
        handle.write(json.dumps(entry) + "\\n")
    if os.environ.get("FAKE_IDEA_FAIL"):
        print(os.environ["FAKE_IDEA_FAIL"], file=sys.stderr)
        sys.exit(1)
    print(json.dumps({"ok": True}))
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
                 ("projects.py: idea 'inventory' is in stage 'plan', not 'idea' or 'clarifications' or 'review'", 409),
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
                             lambda: self.api.plan_idea("inventory", None), lambda: self.api.approve_idea("inventory")):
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

    def test_approve_is_one_call(self):
        seen = self.timeouts()
        self.assertEqual(self.api.approve_idea("inventory"), {"ok": True})
        self.assertEqual([self.tail(r) for r in self.runs()], [["idea", "approve", "--slug", "inventory"]])
        self.assertEqual(seen, [self.api.IDEA_ADD_TIMEOUT])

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
        for call in (self.api.get_idea_questions, self.api.request_idea_questions, self.api.approve_idea,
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
                         ("POST", "/ideas/{slug}/approve"), ("POST", "/ideas/{slug}/continue")} <= found)

    def test_over_http(self):
        c, b = self.client, self.base
        self.assertEqual(c.get(f"{b}/inv/questions").json(), {"ok": True})
        self.assertEqual(c.post(f"{b}/inv/questions/request").status_code, 200)
        r = c.post(f"{b}/inv/answers", json=GOOD)
        self.assertEqual(r.status_code, 200, r.text)
        self.assertEqual(c.post(f"{b}/inv/plan").status_code, 200)
        self.assertEqual(c.post(f"{b}/inv/plan", json={"force": True}).status_code, 200)
        self.assertEqual(c.post(f"{b}/inv/approve").status_code, 200)
        self.assertEqual(c.post(f"{b}/inv/continue").json(), {"ok": True})
        runs = self.runs()
        self.assertEqual([self.tail(r)[:2] for r in runs], [["idea", "questions"], ["idea", "questions"], ["idea", "answer"],
                                                           ["idea", "plan"], ["idea", "plan"], ["idea", "approve"],
                                                           ["idea", "continue"]])
        self.assertEqual(json.loads(runs[2]["answers"]), GOOD)
        self.assertEqual(["--force" in r["argv"] for r in runs[3:5]], [False, True])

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
            for r in (c.post(f"{b}/inv/answers", json=GOOD), c.post(f"{b}/inv/plan"), c.post(f"{b}/inv/approve"),
                      c.post(f"{b}/inv/continue"),
                      c.post(f"{b}/inv/questions/request")):
                self.assertEqual((r.status_code, r.json()["detail"]), (409, "projects.py: the team is still working"))
        with mock.patch.dict(os.environ, {"FAKE_IDEA_FAIL": "projects.py: no idea with slug 'inv'"}):
            self.assertEqual(c.get(f"{b}/inv/questions").status_code, 404)


if __name__ == "__main__":
    unittest.main()
