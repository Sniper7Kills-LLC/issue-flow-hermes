"""Tests for plugins/issue-flow-oversight (contract section 12.42).

The plugin is copied into a temporary Hermes home, beside the real scripts/projects.py, as install.sh does it. `hermes`,
`ssh` and `gh` are the fakes of tests/fixtures/projects/. The SDK of Hermes is a small stand-in here, so no test needs a
Hermes installation. tests/test_oversight_hermes.py has the same plugin with the real SDK (contract section 12.197).
"""

import importlib.util
import inspect
import json
import os
import re
import shutil
import sys
import types
import unittest
from pathlib import Path
from unittest import mock

try:
    from tests.test_projects import RemoteBase, SCRIPT, HEADER, RESULT, card, note, parked_card
except ImportError:      # `unittest discover -s tests` imports the modules by their bare names
    from test_projects import RemoteBase, SCRIPT, HEADER, RESULT, card, note, parked_card

ROOT = Path(__file__).resolve().parent.parent
PLUGIN = ROOT / "plugins" / "issue-flow-oversight"
NAMES = ["issue_flow_overview", "issue_flow_parked_show", "issue_flow_request", "issue_flow_parked_answer"]
WRITING = NAMES[2:]
NOT_NAMED = {"error": "issue-flow-oversight: no profile is named in the settings"}
CHILD = {"error": "issue-flow-oversight: a delegated agent may not use this tool"}
ARGS = {"issue_flow_overview": {}, "issue_flow_parked_show": {"slug": "widgets", "card": "t_ab12"},
        "issue_flow_request": {"slug": "widgets", "title": "Add a report", "text": "What and why."},
        "issue_flow_parked_answer": {"slug": "widgets", "card": "t_ab12", "text": "Yes."}}
URL = "https://github.com/acme/widgets/issues/100"


def other_profile(name):
    return {"error": f"issue-flow-oversight: profile {name!r} may not use this tool"}


class SdkPlugin:
    """The part of `hermes_sdk.Plugin` that the plugin uses."""

    def __init__(self):
        self.tools = {}

    def tool(self, *, toolset):
        def declare(function):
            self.tools[function.__name__] = {"toolset": toolset, "function": function}
            return function
        return declare


class Facts:
    """`services` or `session` of a call. A fact that is an error is raised, and one that is not given is not there."""

    def __init__(self, **facts):
        self._facts = facts

    def __getattr__(self, name):
        if name not in self._facts:
            raise AttributeError(name)
        if isinstance(self._facts[name], Exception):
            raise self._facts[name]
        return self._facts[name]


class Context:
    """The caller, as a test sets it."""

    def __init__(self):
        self.settings = {"profile": "planner"}
        self.child, self.role, self.card = False, "cli", None

    def get(self, key):
        if isinstance(self.settings, Exception):
            raise self.settings
        return self.settings.get(key)

    def in_delegated_child(self, *, include_subprocesses=False):
        if isinstance(self.child, Exception):
            raise self.child
        return self.child if include_subprocesses else False


class OversightBase(RemoteBase):
    """`widgets` is owned by `thebeast`. The profile `planner` calls the tools."""

    def setUp(self):
        super().setUp()
        self.forge = self.tmp / "forge.json"
        self.env["FAKE_GH_STATE"] = str(self.forge)
        self.env.pop("FAKE_SSH_DEAD", None)
        self.env.pop("HERMES_KANBAN_TASK", None)        # the tests can run in a Kanban worker
        self.profile, self.profile_home = "planner", None
        for name in ("planner", "if-worker"):
            (self.home / "profiles" / name).mkdir()
        self.logs = self.home / "profiles" / "planner" / "logs" / "issue-flow-oversight.jsonl"
        shutil.copy(SCRIPT, self.home / "issue-flow" / "projects.py")
        folder = self.home / "plugins" / "issue-flow-oversight"
        shutil.copytree(PLUGIN, folder, ignore=shutil.ignore_patterns("__pycache__"))
        self.module = self.load(folder)
        self.tools = self.module.plugin.tools
        self.context = Context()
        self.log.unlink()

    def load(self, folder):
        spec = importlib.util.spec_from_file_location("issue_flow_oversight_under_test", folder / "__init__.py")
        module = importlib.util.module_from_spec(spec)
        # `Field` gives its description here, so a test can read it in the annotation of a parameter.
        sdk = {"hermes_sdk": types.SimpleNamespace(Plugin=SdkPlugin, ToolCall=object),
               "pydantic": types.SimpleNamespace(Field=lambda description: description)}
        with mock.patch.object(sys, "dont_write_bytecode", True), mock.patch.dict(sys.modules, sdk):
            spec.loader.exec_module(module)
        return module

    def caller(self):
        """`services` and `session` for the calling profile `self.profile`, with its home or `self.profile_home`."""
        home = self.home / "profiles" / (self.profile if self.profile == "if-worker" else "planner")
        return types.SimpleNamespace(
            services=Facts(settings=self.context, profile=self.profile, process_role=self.context.role,
                           profile_home=home if self.profile_home is None else self.profile_home),
            session=Facts(kanban_task_id=self.context.card, in_delegated_child=self.context.in_delegated_child))

    def call(self, tool, **changes):
        with mock.patch.dict(os.environ, self.env, clear=True):
            out = self.tools[tool]["function"](self.caller(), **dict(ARGS[tool], **changes))
        self.assertIsInstance(out, dict)
        return json.loads(json.dumps(out, allow_nan=False))         # as the SDK does it

    def gh_calls(self):
        return [json.loads(l) for l in self.gh_log.read_text().splitlines()] if self.gh_log.exists() else []

    def no_call(self):
        """No SSH, forge or board call was made."""
        self.assertEqual((self.ssh_calls(), self.gh_calls(), self.calls()), ([], [], []))

    def log_lines(self):
        lines = [json.loads(l) for l in self.logs.read_text().splitlines()] if self.logs.exists() else []
        for line in lines:
            self.assertRegex(line.pop("time"), r"^\d{4}-\d\d-\d\dT\d\d:\d\d:\d\dZ$")
        return lines


class Registration(OversightBase):
    def test_registers_exactly_the_four_tools_in_one_toolset(self):
        """tests/test_oversight_hermes.py compares what the model gets, with the real SDK."""
        self.assertEqual(list(self.tools), NAMES)
        self.assertEqual({t["toolset"] for t in self.tools.values()}, {"issue-flow-oversight"})
        for name, tool in self.tools.items():
            context, *fields = inspect.signature(tool["function"]).parameters.values()
            self.assertEqual((context.name, context.annotation), ("ctx", object))
            self.assertEqual([field.name for field in fields], list(ARGS[name]))
            for field in fields:
                self.assertEqual((field.annotation.__origin__, field.default), (str, inspect.Parameter.empty))
                self.assertRegex(field.annotation.__metadata__[0], r"^The .+\.$")

    def test_the_answer_tool_says_whose_words_it_takes(self):
        self.assertIn("Call it only after the operator has answered this card, and pass the operator's words.",
                      self.tools["issue_flow_parked_answer"]["function"].__doc__)

    def test_the_manifest_names_the_tools_and_the_version(self):
        text = (PLUGIN / "plugin.yaml").read_text()
        self.assertIn('name: issue-flow-oversight\nversion: "0.2.0"\n', text)
        self.assertEqual(re.findall(r"^  - (\w+)$", text, re.M), sorted(NAMES))

    def test_the_plugin_has_no_ssh_board_or_forge_call_and_no_owner_lookup(self):
        text = (PLUGIN / "__init__.py").read_text()
        code = text.split('"""', 2)[2]
        for word in ("ssh_bin", '"ssh"', '"gh"', '"kanban"', "projects.json", "gateway-connections"):
            self.assertNotIn(word, code)
        self.assertEqual(code.count("subprocess.run("), 1)


class Access(OversightBase):
    def refused(self, answer):
        for tool in NAMES:
            with self.subTest(tool=tool), mock.patch.object(
                    self.module.subprocess, "run", side_effect=AssertionError("a process was started")):
                self.assertEqual(self.call(tool), answer)
        self.no_call()

    def test_another_profile_is_refused(self):
        self.profile = "if-worker"
        self.refused(other_profile("if-worker"))

    def test_a_delegate_task_child_is_refused(self):
        self.context.child = True
        self.refused(CHILD)

    def test_a_kanban_worker_of_the_named_profile_is_refused(self):
        error = RuntimeError("x")
        # A scheduled job in a worker has the role and no card. A Hermes that gives no role is not trusted.
        for role, card in (("worker", "t_ab12"), ("worker", None), ("cli", "t_ab12"), (error, None), ("cli", error), (None, None)):
            self.context.role, self.context.card = role, card
            self.refused({"error": "issue-flow-oversight: a Kanban worker may not use this tool"})

    def test_without_a_named_profile_every_call_is_refused(self):
        for settings in ({}, {"profile": ""}, {"profile": " "}, {"profile": ["planner"]}, RuntimeError("no config")):
            self.context.settings = settings
            self.refused(NOT_NAMED)

    def test_a_caller_that_hermes_cannot_name_is_refused(self):
        for profile in (RuntimeError("x"), None, "", "custom"):
            self.profile = profile
            for named in ("planner", "unknown", "custom", "default"):
                self.context.settings = {"profile": named}
                self.refused(other_profile("unknown"))

    def test_the_name_default_from_the_home_of_another_profile_is_refused(self):
        """Hermes says `default` after an error, too (contract 12.197)."""
        self.profile, self.context.settings = "default", {"profile": "default"}
        link = self.tmp / "link"
        link.symlink_to(self.home / "profiles" / "planner")
        for home in (self.home / "profiles" / "planner", link, self.home / "no-home", RuntimeError("x"), 5):
            with self.subTest(home=home):
                self.profile_home = home
                self.refused(other_profile("unknown"))
        self.profile_home = self.home
        self.assertEqual(self.call("issue_flow_overview")["projects"][0]["slug"], "widgets")

    def test_a_caller_that_may_be_a_child_is_refused(self):
        for child in (RuntimeError("x"), None, "no"):
            self.context.child = child
            self.refused(CHILD)

    def test_a_hermes_without_the_question_for_a_child_is_refused(self):
        with mock.patch.object(Context, "in_delegated_child", None):
            self.refused(CHILD)


class Overview(OversightBase):
    def setUp(self):
        super().setUp()
        self.add("mine", "globex")
        self.add("far", "acme")
        self.machines(self.BOX, {"id": "aibox", "kind": "ssh", "host": "10.0.0.9", "user": "will",
                                 "keyPath": "~/.ssh/aibox_key"})
        self.own("far", "aibox")
        self.env["FAKE_SSH_DEAD"] = "will@10.0.0.9"
        self.fake_state(cards={"if-mine": [card(1, "blocked", 5, "OPS: restart the gateway"), card(2, "ready", 6)],
                               "if-widgets": [card(9, "running", 1)]})
        self.remote_board([card(3, "blocked", 7, "WILL: approve: the spend"), card(4, "blocked", 8), card(5, "done", 9)])
        self.gh_log.unlink(missing_ok=True)

    def own(self, slug, owner):
        data = json.loads(self.registry.read_text())
        next(p for p in data["projects"] if p["slug"] == slug)["owner"] = owner
        self.registry.write_text(json.dumps(data))

    WIDGETS = {"slug": "widgets", "client": "acme", "owner": "thebeast", "cards": {"blocked": 2, "done": 1},
               "parked": [{"id": "t_3", "kind": "WILL", "title": "approve: the spend"}], "error": None}
    MINE = {"slug": "mine", "client": "globex", "owner": "local", "cards": {"blocked": 1, "ready": 1},
            "parked": [{"id": "t_1", "kind": "OPS", "title": "restart the gateway"}], "error": None}
    FAR = {"slug": "far", "client": "acme", "owner": "aibox", "cards": None, "parked": [],
           "error": "ssh: connect to host 10.0.0.9 port 22: Connection refused"}

    def test_the_exact_object_for_a_local_an_answering_and_a_silent_machine(self):
        self.assertEqual(self.call("issue_flow_overview"), {"projects": [self.WIDGETS, self.MINE, self.FAR]})

    def test_it_writes_nothing(self):
        before = self.snapshot(self.repo), self.state.read_bytes(), self.remote_state.read_bytes()
        self.call("issue_flow_overview")
        self.assertEqual((self.snapshot(self.repo), self.state.read_bytes(), self.remote_state.read_bytes()), before)
        self.assertEqual(self.log_lines(), [])

    def test_the_next_call_uses_the_new_owner(self):
        self.ok("set", "--slug", "widgets", "--owner", "local")
        self.ok("set", "--slug", "mine", "--owner", "aibox")
        self.assertEqual(self.call("issue_flow_overview")["projects"][:2], [
            dict(self.WIDGETS, owner="local", cards={"running": 1}, parked=[]),
            dict(self.MINE, owner="aibox", cards=None, parked=[], error=self.FAR["error"])])
        self.ok("set", "--slug", "widgets", "--owner", "thebeast")
        self.assertEqual(self.call("issue_flow_overview")["projects"][0], self.WIDGETS)

    def test_a_machine_that_is_not_saved_and_a_board_that_cannot_be_read_have_an_error(self):
        self.own("far", "gone")
        self.fake_state(fail=["--board if-mine"])
        self.assertEqual(self.call("issue_flow_overview"), {"projects": [
            self.WIDGETS, dict(self.MINE, cards=None, parked=[], error="the board cannot be read"),
            dict(self.FAR, owner="gone", error="projects.py: no saved SSH machine 'gone' on this host")]})

    def test_a_project_without_a_board_has_an_error(self):
        data = json.loads(self.registry.read_text())
        data["projects"][1]["board"] = None
        self.registry.write_text(json.dumps(data))
        self.assertEqual(self.call("issue_flow_overview")["projects"][1],
                         dict(self.MINE, cards=None, parked=[], error="the project has no board"))


class ParkedTools(OversightBase):
    SHOWN = {"slug": "widgets", "owner": "thebeast", "card": "t_ab12", "kind": "WILL", "title": "approve the spend",
             "status": "blocked", "body": "Spend 20 USD?\nSay yes or no.",
             "comments": [{"author": "if-pm", "body": "first", "createdAt": 100}]}
    DONE = {"slug": "widgets", "card": "t_ab12", "answered": True}
    LINE = {"tool": "issue_flow_parked_answer", "slug": "widgets", "card": "t_ab12", "result": "answered"}

    def setUp(self):
        super().setUp()
        self.fill()

    def fill(self):
        """The same parked card on the board of each machine."""
        self.cards = [parked_card(comments=[note("first")])]
        self.fake_state(cards={"if-widgets": self.cards})
        self.remote_board(self.cards)

    def board(self, state):
        return json.loads(state.read_text())["cards"]["if-widgets"]

    def answered_card(self, text):
        return [parked_card(status="done", result=RESULT, comments=[
            note("first"), note(HEADER + text, author="user", created=500)])]

    def test_show_and_answer_go_to_the_owner_of_the_moment_in_both_directions(self):
        for owner, there, other in (("thebeast", self.remote_state, self.state),
                                    ("local", self.state, self.remote_state),
                                    ("thebeast", self.remote_state, self.state)):
            with self.subTest(owner=owner):
                self.ok("set", "--slug", "widgets", "--owner", owner)
                self.fill()
                self.ssh_log.unlink(missing_ok=True)
                self.assertEqual(self.call("issue_flow_parked_show"), dict(self.SHOWN, owner=owner))
                self.assertEqual(self.call("issue_flow_parked_answer", text="--yes\n$(id) ü"), self.DONE)
                self.assertEqual(self.board(there), self.answered_card("--yes\n$(id) ü"))
                self.assertEqual(self.board(other), self.cards)
                self.assertEqual(len(self.ssh_calls()), 0 if owner == "local" else 2)
        self.assertEqual(self.log_lines(), [self.LINE] * 3)

    def test_the_error_texts_of_12_22_are_passed_on_unchanged(self):
        failed = dict(self.LINE, result="failed")
        for owner in ("thebeast", "local"):
            with self.subTest(owner=owner):
                self.ok("set", "--slug", "widgets", "--owner", owner)
                self.logs.unlink(missing_ok=True)
                self.assertEqual(self.call("issue_flow_parked_show", card="t_ffff"),
                                 {"error": "projects.py: no such task: t_ffff"})
                self.assertEqual(self.call("issue_flow_parked_show", card="x"),
                                 {"error": "projects.py: card id 'x' is not valid"})
                self.assertEqual(self.call("issue_flow_parked_answer", text=" "),
                                 {"error": "projects.py: the answer is empty"})
                self.fake_state(cards={"if-widgets": [parked_card(status="ready")]})
                self.remote_board([parked_card(status="ready")])
                self.assertEqual(self.call("issue_flow_parked_answer"),
                                 {"error": "projects.py: card t_ab12 is ready; it waits for no answer"})
                self.assertEqual(self.log_lines(), [failed, failed])

    def test_a_silent_machine_is_named(self):
        self.env["FAKE_SSH_DEAD"] = "will@10.0.0.2"
        error = {"error": "projects.py: machine 'thebeast' did not answer: "
                          "ssh: connect to host 10.0.0.2 port 22: Connection refused"}
        self.assertEqual(self.call("issue_flow_parked_show"), error)
        self.assertEqual(self.call("issue_flow_parked_answer"), error)

    def test_a_value_that_no_process_takes_is_refused_without_a_call(self):
        """The SDK refuses a value that is no text: see tests/test_oversight_hermes.py."""
        self.assertEqual(self.call("issue_flow_parked_show", slug="a\x00"),
                         {"error": "issue-flow-oversight: projects.py could not start with these values"})
        self.no_call()

    def test_the_text_file_is_private_and_removed(self):
        seen, real = [], self.module.subprocess.run

        def spy(argv, **kw):
            path = Path(next(a for a in argv if a.startswith("--text-file=")).split("=", 1)[1])
            seen.append((path, path.stat().st_mode & 0o777))
            return real(argv, **kw)
        with mock.patch.object(self.module.subprocess, "run", side_effect=spy):
            self.assertEqual(self.call("issue_flow_parked_answer"), self.DONE)
        self.assertEqual([mode for _, mode in seen], [0o600])
        self.assertFalse(seen[0][0].exists())


class RequestTool(OversightBase):
    def test_makes_one_issue_with_the_label_and_then_returns_it(self):
        self.assertEqual(self.call("issue_flow_request"),
                         {"slug": "widgets", "issue": 100, "url": URL, "created": True})
        state = {"labels": {"acme/widgets": ["from:oversight"]},
                 "issues": {"acme/widgets": [{"number": 100, "title": "Add a report", "url": URL, "state": "OPEN",
                                              "body": "What and why.", "labels": ["from:oversight"]}]}}
        self.assertEqual(json.loads(self.forge.read_text()), state)
        self.assertEqual(self.call("issue_flow_request", title=" add a REPORT"),
                         {"slug": "widgets", "issue": 100, "url": URL, "created": False})
        self.assertEqual(json.loads(self.forge.read_text()), state)
        self.assertEqual((self.calls(), self.ssh_calls()), ([], []))
        line = {"tool": "issue_flow_request", "slug": "widgets", "issue": 100}
        self.assertEqual(self.log_lines(), [dict(line, result="created"), dict(line, result="found")])

    def test_an_error_is_passed_on_unchanged(self):
        self.assertEqual(self.call("issue_flow_request", slug="ghost"),
                         {"error": "projects.py: no project with slug 'ghost'"})
        self.assertEqual(self.log_lines(), [
            {"tool": "issue_flow_request", "slug": "ghost", "issue": None, "result": "failed"}])


class Log(OversightBase):
    REQUEST = {"tool": "issue_flow_request", "slug": "widgets", "issue": None, "result": "refused"}
    ANSWER = {"tool": "issue_flow_parked_answer", "slug": "widgets", "card": "t_ab12", "result": "refused"}

    def test_a_refused_call_adds_one_line_in_the_logs_of_the_calling_profile(self):
        self.profile = "if-worker"
        for tool in NAMES:
            self.call(tool)
        self.assertFalse(self.logs.exists())
        self.logs = self.home / "profiles" / "if-worker" / "logs" / "issue-flow-oversight.jsonl"
        self.assertEqual(self.log_lines(), [self.REQUEST, self.ANSWER])
        self.assertEqual(self.logs.stat().st_mode & 0o777, 0o600)

    def test_a_child_and_a_missing_setting_add_one_line_each(self):
        self.context.child = True
        self.call("issue_flow_request")
        self.context.child, self.context.settings = False, {}
        self.call("issue_flow_parked_answer")
        self.assertEqual(self.log_lines(), [self.REQUEST, self.ANSWER])

    def test_no_key_path_and_no_token_is_in_the_log(self):
        token = "ghp_abcdefghijklmnop1234"
        self.env.update(FAKE_SSH_MODE="fail", FAKE_SSH_STDERR=f"~/.ssh/beast_key: token={token}")
        self.call("issue_flow_parked_answer", text=token)
        self.call("issue_flow_parked_answer", card=token, slug=token)
        self.call("issue_flow_request", title=token, text=token, slug="~/.ssh/beast_key")
        self.env["FAKE_GH_FAIL"] = "1"
        self.call("issue_flow_request", title=token, text=token)
        text = self.logs.read_text()
        for secret in (token, "beast_key", ".ssh"):
            self.assertNotIn(secret, text)
        self.assertEqual(self.log_lines(), [
            dict(self.ANSWER, result="failed"), dict(self.ANSWER, slug=None, card=None, result="failed"),
            dict(self.REQUEST, slug=None, result="failed"), dict(self.REQUEST, result="failed")])

    def test_a_token_with_the_form_of_a_slug_is_not_in_the_log(self):
        self.profile = "if-worker"
        self.logs = self.home / "profiles" / "if-worker" / "logs" / "issue-flow-oversight.jsonl"
        for token in ("0123456789abcdef" * 2 + "01234567", "sk-abcdefghij0123456789"):
            self.call("issue_flow_request", slug=token)
        self.assertEqual(self.log_lines(), [dict(self.REQUEST, slug=None)] * 2)

    @unittest.skipUnless(os.path.exists("/dev/full"), "needs /dev/full")
    def test_a_line_that_cannot_be_written_does_not_hide_the_result(self):
        self.logs.parent.mkdir(parents=True)
        self.logs.symlink_to("/dev/full")
        self.assertEqual(self.call("issue_flow_request"), {
            "slug": "widgets", "issue": 100, "url": URL, "created": True,
            "warning": "issue-flow-oversight: the line of this call is not in the log"})

    def test_a_writing_tool_does_nothing_when_the_log_cannot_be_written(self):
        self.logs.parent.parent.mkdir(exist_ok=True)
        self.logs.parent.write_text("a file, not a folder")
        for tool in WRITING:
            self.assertEqual(self.call(tool), {"error": "issue-flow-oversight: the log cannot be written"})
        self.no_call()


class Installed(OversightBase):
    def test_a_link_in_a_profile_and_a_copy_in_a_profile_use_the_registry_of_the_root(self):
        plugins = self.home / "profiles" / "planner" / "plugins"
        plugins.mkdir(parents=True)
        (plugins / "issue-flow-oversight").symlink_to(self.home / "plugins" / "issue-flow-oversight")
        self.assertEqual(self.load(plugins / "issue-flow-oversight").registry_home(), self.home)
        shutil.copytree(PLUGIN, plugins / "copy", ignore=shutil.ignore_patterns("__pycache__"))
        self.assertEqual(self.load(plugins / "copy").registry_home(), self.home)
        own = self.home / "profiles" / "planner" / "issue-flow"
        own.mkdir()
        (own / "projects.py").write_text("")
        self.assertEqual(self.load(plugins / "copy").registry_home(), self.home / "profiles" / "planner")

    def test_hermes_beside_this_python_is_used_when_the_path_has_none(self):
        folder = self.tmp / "venv"
        folder.mkdir()
        (folder / "hermes").write_text("")
        with mock.patch.object(self.module.sys, "executable", str(folder / "python3")):
            with mock.patch.dict(os.environ, {"PATH": str(self.tmp)}, clear=True):
                self.assertEqual(self.module.child_env(),
                                 {"PATH": str(self.tmp), "ISSUE_FLOW_HERMES_BIN": str(folder / "hermes")})
            with mock.patch.dict(os.environ, {"PATH": "", "ISSUE_FLOW_HERMES_BIN": "/x/hermes"}, clear=True):
                self.assertEqual(self.module.child_env()["ISSUE_FLOW_HERMES_BIN"], "/x/hermes")

    def test_a_missing_projects_py_is_named(self):
        (self.home / "issue-flow" / "projects.py").unlink()
        self.assertEqual(self.call("issue_flow_overview"), {
            "error": "issue-flow-oversight: projects.py is not installed; run install.sh --dashboard-plugin"})

    def test_a_projects_py_that_hangs_or_prints_no_json_is_named(self):
        script = self.home / "issue-flow" / "projects.py"
        script.write_text("print('hello')\n")
        self.assertEqual(self.call("issue_flow_overview"),
                         {"error": "issue-flow-oversight: projects.py printed no JSON object"})
        script.write_text("import time\ntime.sleep(20)\n")
        with mock.patch.object(self.module, "SECONDS", 1):
            self.assertEqual(self.call("issue_flow_overview"),
                             {"error": "issue-flow-oversight: projects.py did not finish in 1 seconds"})


if __name__ == "__main__":
    unittest.main()
