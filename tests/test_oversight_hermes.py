"""Tests of contract 12.197 with the REAL Hermes: issue-flow-oversight and the plugin SDK.

`Package` runs the two checks of Hermes for a plugin with the SDK. `WithTestHost` uses the `TestHost` of the SDK. The
other classes load the plugin as Hermes does it. Each process has a new home. No gateway, no model and no provider starts.
"""

import concurrent.futures
import json
import os
import re
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path

try:
    from tests.test_oversight import ARGS, CHILD, NAMES, NOT_NAMED, PLUGIN, URL, OversightBase, other_profile
    from tests.test_projects import HEADER, RESULT, hermes_for_a_new_home, hermes_source, note, parked_card
except ImportError:      # `unittest discover -s tests` imports the modules by their bare names
    from test_oversight import ARGS, CHILD, NAMES, NOT_NAMED, PLUGIN, URL, OversightBase, other_profile
    from test_projects import HEADER, RESULT, hermes_for_a_new_home, hermes_source, note, parked_card

ROOT = Path(__file__).resolve().parent.parent
FIX = ROOT / "tests" / "fixtures"
NAME = "issue-flow-oversight"
OLD = FIX / "oversight-0.1.0"           # the last version with `register(ctx)`, unchanged
MODES = ("in_process", "host")          # the two values of plugins.isolation
ALLOWED = {"error": f"{NAME}: projects.py is not installed; run install.sh --dashboard-plugin"}
WORKER = {"error": f"{NAME}: a Kanban worker may not use this tool"}
UNKNOWN = other_profile("unknown")
CARD = {"HERMES_KANBAN_TASK": "t_ab12"}
SHOW = ["issue_flow_parked_show", ARGS["issue_flow_parked_show"]]
SLUG_HINT = "(The slug of the project, from issue_flow_overview.)"
CARD_HINT = "(The id of the parked card, for example t_ab12cd34.)"
# Arguments that Hermes refuses, and what it says on them: (the tool, the arguments, the error).
INVALID = (
    ("issue_flow_parked_show", {"slug": "widgets", "card": 5},
     f"issue_flow_parked_show: invalid arguments. card: Input should be a valid string {CARD_HINT}; got int 5."),
    ("issue_flow_parked_answer", {"slug": "widgets", "card": "t_ab12", "text": None},
     "issue_flow_parked_answer: invalid arguments. text: Input should be a valid string "
     "(The words of the operator, at most 2000 characters.); got NoneType None."),
    ("issue_flow_request", {"title": "a", "text": "b"},
     f"issue_flow_request: invalid arguments. slug: Field required {SLUG_HINT}."),
    ("issue_flow_overview", {"slug": "widgets"},
     "issue_flow_overview: invalid arguments. slug: Extra inputs are not permitted; got str 'widgets'."),
)


class RealHermes:
    """The Python and the source of the installed Hermes. A machine without Hermes skips the class."""

    @classmethod
    def setUpClass(cls):
        if not shutil.which("hermes"):
            raise unittest.SkipTest("the real `hermes` CLI is not on PATH")
        super().setUpClass()
        cls.python, cls.source = Path(hermes_for_a_new_home()).parent / "python", hermes_source()

    def run_python(self, script, *args, env, given="", code=0):
        """The output of a script of tests/fixtures, run from the source of Hermes. `env` has the new home."""
        clean = {key: value for key, value in os.environ.items()
                 if not key.startswith(("HERMES_", "_HERMES_", "PYTHON", "XDG_"))}
        clean.update(HERMES_DISABLE_LAZY_INSTALLS="1", PYTHONDONTWRITEBYTECODE="1", **env)
        done = subprocess.run([self.python, "-B", FIX / script, self.source, *args], capture_output=True, text=True,
                              env=clean, cwd=env["HOME"], input=given)
        self.assertEqual(done.returncode, code, done.stdout + done.stderr)
        return done.stdout + (done.stderr if code else "")

    def put(self, place, plugin):
        """Copy a plugin to its folder in the home `place`, as install.sh names it."""
        name = re.search(r"(?m)^name: (.+)$", (plugin / "plugin.yaml").read_text())[1]
        shutil.copytree(plugin, place / "plugins" / name, ignore=shutil.ignore_patterns("__pycache__"))

    def configure(self, place, isolation, profile):
        """The config.yaml of a person who followed the README."""
        enabled = [path.name for path in sorted((place / "plugins").iterdir())]
        (place / "config.yaml").write_text(json.dumps({"plugins": {
            "isolation": isolation, "enabled": enabled, "entries": {NAME: {"settings": {"profile": profile}}}}}))


class Package(RealHermes, unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="oversight-package-")).resolve()
        self.addCleanup(shutil.rmtree, self.tmp)
        (self.tmp / ".hermes").mkdir()
        self.env = {"HOME": str(self.tmp), "HERMES_HOME": str(self.tmp / ".hermes")}

    def hermes(self, *args, code=0):
        """The words of the output. Hermes wraps its lines at the width of a terminal."""
        return " ".join(self.run_python("hermes_from_source.py", "plugins", *args, env=self.env, code=code).split())

    def test_hermes_validates_it_as_a_plugin_of_the_sdk(self):
        out = self.hermes("validate", str(PLUGIN), "--require-sdk")
        self.assertIn("Validation passed.", out)
        self.assertNotIn("private core imports", out)
        self.assertIn("legacy register(ctx)", self.hermes("validate", str(OLD), "--require-sdk", code=1))

    def test_the_manifest_has_the_tools_of_the_code(self):
        self.assertEqual(self.hermes("manifest", str(PLUGIN), "--check"), "plugin.yaml matches the SDK declarations")
        self.put(self.tmp, PLUGIN)
        copy = self.tmp / "plugins" / NAME
        manifest = (copy / "plugin.yaml").read_text()
        (copy / "plugin.yaml").write_text(manifest.replace("  - issue_flow_request\n", ""))
        self.assertEqual(self.hermes("manifest", str(copy), "--check", code=1),
                         f"Plugin manifest: Stale provides_tools. Run `hermes plugins manifest {copy}`.")

    def test_the_hermes_that_issue_flow_needs_has_the_sdk(self):
        """`requires_hermes` stands at the top only (contract 12.196). The page of the SDK names its first Hermes."""
        page = Path(self.source, "apps/docs/content/en/developer-guide/plugins/sdk/index.md").read_text(encoding="utf-8")
        first = re.search(r"Requires Hermes Agent v([\d.]+) or later\.", page)[1]
        needed = re.search(r'(?m)^requires_hermes: ">=([\d.]+)"$', (ROOT / "plugin.yaml").read_text())[1]
        self.assertEqual(needed, "1.1.2")
        self.assertLessEqual([int(part) for part in first.split(".")], [int(part) for part in needed.split(".")])
        self.assertNotIn("requires_hermes", (PLUGIN / "plugin.yaml").read_text())
        self.assertIn(f"The oldest Hermes for it is {needed}, as for issue-flow itself.", (ROOT / "README.md").read_text())


class WithTestHost(RealHermes, OversightBase):
    """The four tools and each refusal with the `TestHost` of the SDK."""

    def ask(self, *calls):
        """The answers to the calls: each is (the tool, the arguments or None for the usual ones, the changed facts)."""
        facts = {"settings": {"profile": "planner"}, "profile": "planner", "role": "cli", "child": False, "card": None,
                 "profile_home": str(self.home / "profiles" / "planner")}
        given = [{**facts, "tool": tool, "args": ARGS[tool] if args is None else args, **changes}
                 for tool, args, changes in calls]
        out = self.run_python("oversight_host.py", str(self.home / "plugins" / NAME), env=self.env, given=json.dumps(given))
        return json.loads(out.splitlines()[-1])

    def refused(self, answer, *changes):
        """Each of the four tools refuses each of these callers, and starts nothing."""
        calls = [(tool, None, one) for one in changes for tool in NAMES]
        self.assertEqual(self.ask(*calls), [{"answer": answer}] * len(calls))
        self.no_call()

    def test_the_four_tools(self):
        self.remote_board([parked_card(comments=[note("first")])])
        self.assertEqual(self.ask(*[(tool, None, {}) for tool in NAMES]), [{"answer": answer} for answer in (
            {"projects": [{"slug": "widgets", "client": "acme", "owner": "thebeast", "cards": {"blocked": 1},
                           "parked": [{"id": "t_ab12", "kind": "WILL", "title": "approve the spend"}], "error": None}]},
            {"slug": "widgets", "owner": "thebeast", "card": "t_ab12", "kind": "WILL", "title": "approve the spend",
             "status": "blocked", "body": "Spend 20 USD?\nSay yes or no.",
             "comments": [{"author": "if-pm", "body": "first", "createdAt": 100}]},
            {"slug": "widgets", "issue": 100, "url": URL, "created": True},
            {"slug": "widgets", "card": "t_ab12", "answered": True})])
        self.assertEqual(json.loads(self.remote_state.read_text())["cards"]["if-widgets"], [
            parked_card(status="done", result=RESULT, comments=[note("first"), note(HEADER + "Yes.", author="user", created=500)])])
        self.assertEqual(self.log_lines(), [
            {"tool": "issue_flow_request", "slug": "widgets", "issue": 100, "result": "created"},
            {"tool": "issue_flow_parked_answer", "slug": "widgets", "card": "t_ab12", "result": "answered"}])

    def test_without_a_named_profile_every_call_is_refused(self):
        self.refused(NOT_NAMED, {"settings": {}}, {"settings": {"profile": ""}}, {"settings": {"profile": " "}},
                     {"settings": {"profile": ["planner"]}}, {"raises": "settings"})

    def test_a_delegate_task_child_is_refused(self):
        self.refused(CHILD, {"child": True}, {"child": None}, {"child": "no"}, {"raises": "child"})

    def test_a_kanban_worker_is_refused(self):
        self.refused(WORKER, {"role": "worker", "card": "t_ab12"}, {"role": "worker"}, {"card": "t_ab12"}, {"role": None},
                     {"raises": "role"}, {"raises": "card"})

    def test_another_profile_is_refused(self):
        self.refused(other_profile("if-worker"), {"profile": "if-worker"})
        self.refused(other_profile("default"), {"profile": "default", "profile_home": str(self.home)})

    def test_a_caller_that_hermes_cannot_name_is_refused(self):
        named = [{"settings": {"profile": name}} for name in ("planner", "unknown", "custom", "default")]
        self.refused(UNKNOWN, *[dict(one, **more) for one in named for more in (
            {"raises": "profile"}, {"profile": None}, {"profile": ""}, {"profile": "custom"},
            {"profile": "default"},                                       # the home is the one of planner
            {"profile": "default", "profile_home": str(self.tmp / "no-home")})])
        self.refused(UNKNOWN, {"settings": {"profile": "default"}, "profile": "default", "raises": "profile_home"})

    def test_a_refusal_has_its_line_in_the_log(self):
        self.ask(*[(tool, None, {"child": True}) for tool in NAMES])
        self.assertEqual(self.log_lines(), [
            {"tool": "issue_flow_request", "slug": "widgets", "issue": None, "result": "refused"},
            {"tool": "issue_flow_parked_answer", "slug": "widgets", "card": "t_ab12", "result": "refused"}])

    def test_a_value_that_is_no_text_is_refused_without_a_call(self):
        """The tool does not run, so the log has no line."""
        self.assertEqual(self.ask(*[(tool, args, {}) for tool, args, _ in INVALID]),
                         [{"invalid": error} for _, _, error in INVALID])
        self.assertEqual((self.log_lines(), self.logs.exists()), ([], False))
        self.no_call()

    def test_a_text_that_is_not_valid_unicode_is_refused_without_a_call(self):
        answer = self.ask(("issue_flow_parked_answer", dict(ARGS["issue_flow_parked_answer"], text="\ud800"), {}))
        self.assertEqual(list(answer[0]), ["invalid"])
        self.assertIn("issue_flow_parked_answer: invalid arguments. ", answer[0]["invalid"])
        self.assertFalse(self.logs.exists())
        self.no_call()


class RealHermesCallers(RealHermes, unittest.TestCase):
    """`callers` names each caller: (its home, how the process makes it, its environment, the profile of the setting).

    The home has no `projects.py`, so a call that is allowed ends with that error."""

    callers = {
        "the named profile": ("planner", "person", {}, "planner"),
        "a child": ("planner", "child", {}, "planner"),
        "a process that a child started": ("planner", "person", {"HERMES_DELEGATED_CHILD_CONTEXT": "1"}, "planner"),
        "a worker": ("planner", "person", CARD, "planner"),
        "a child of a worker": ("planner", "child", CARD, "planner"),
        "a scheduled job in a worker": ("planner", "cron", CARD, "planner"),
        "no name for planner": ("planner", "no name", {}, "planner"),
        "no name for planner, the setting names default": ("planner", "no name", {}, "default"),
        "no name for default": ("default", "no name", {}, "default"),
        "no name for a home that is no profile": ("custom", "no name", {}, "default"),
        "a home that is no profile": ("custom", "person", {}, "custom"),
    }

    def setUp(self):
        self.maxDiff = None
        self.tmp = Path(tempfile.mkdtemp(prefix="oversight-hermes-")).resolve()
        self.addCleanup(shutil.rmtree, self.tmp)

    def ask(self, plugin, isolation, home, how, more, named):
        """(the facts of the SDK, the answer of `plugin`) for one caller."""
        user = Path(tempfile.mkdtemp(dir=self.tmp))
        place = {"default": user / ".hermes", "planner": user / ".hermes" / "profiles" / "planner",
                 "custom": user / ".hermes" / "elsewhere" / "planner"}[home]
        for one in (FIX / "sdk-facts", plugin):
            self.put(place, one)
        self.configure(place, isolation, named)
        out = self.run_python("oversight_callers.py", how, env=dict(more, HOME=str(user), HERMES_HOME=str(place)),
                              given=json.dumps([["sdk_facts", {}], SHOW]))
        return json.loads(out.splitlines()[-1])["answers"]

    def all(self, plugin, isolation):
        with concurrent.futures.ThreadPoolExecutor(len(self.callers)) as pool:
            return dict(zip(self.callers, pool.map(lambda one: self.ask(plugin, isolation, *one), self.callers.values())))

    def test_each_caller(self):
        """The table of contract 12.197: the facts of the SDK, and the answer of this version."""
        person = {"profile": "planner", "child": False, "card": None, "role": "cli"}
        wanted = {
            "the named profile": [person, ALLOWED],
            "a child": [dict(person, child=True), CHILD],
            "a process that a child started": [dict(person, child=True), CHILD],
            "a worker": [dict(person, card="t_ab12", role="worker"), WORKER],
            "a child of a worker": [dict(person, child=True, role="worker"), CHILD],
            "a scheduled job in a worker": [dict(person, role="worker"), WORKER],
            "no name for planner": [dict(person, profile="default"), UNKNOWN],
            "no name for planner, the setting names default": [dict(person, profile="default"), UNKNOWN],
            "no name for default": [dict(person, profile="default"), ALLOWED],
            "no name for a home that is no profile": [dict(person, profile="default"), ALLOWED],
            "a home that is no profile": [dict(person, profile="custom"), UNKNOWN],
        }
        for isolation in MODES:
            with self.subTest(isolation=isolation):
                self.assertEqual(self.all(PLUGIN, isolation), wanted)

    def test_each_caller_with_version_0_1_0(self):
        """The same for the version before the SDK. With `host`, it allows a worker and a job in a worker."""
        wanted = {
            "the named profile": ALLOWED, "a child": CHILD, "a process that a child started": CHILD, "a worker": WORKER,
            "a child of a worker": CHILD, "a scheduled job in a worker": WORKER, "no name for planner": UNKNOWN,
            "no name for planner, the setting names default": UNKNOWN, "no name for default": UNKNOWN,
            "no name for a home that is no profile": UNKNOWN, "a home that is no profile": UNKNOWN}
        self.assertEqual({name: answer for name, (_, answer) in self.all(OLD, "in_process").items()}, wanted)
        # The test makes the error in the Hermes process, and this version asks in the process of the plugins.
        wanted.update({
            "a worker": ALLOWED, "a scheduled job in a worker": ALLOWED, "no name for planner": ALLOWED,
            "no name for planner, the setting names default": other_profile("planner"), "no name for default": ALLOWED})
        self.assertEqual({name: answer for name, (_, answer) in self.all(OLD, "host").items()}, wanted)


class RealHermesTools(RealHermes, OversightBase):
    """The plugin in the profile `planner`, with the real `projects.py` beside it, loaded by Hermes."""

    def setUp(self):
        super().setUp()
        self.maxDiff = None
        self.place = self.home / "profiles" / "planner"
        self.remote_board([parked_card(comments=[note("first")])])

    def install(self, plugin, isolation):
        shutil.rmtree(self.place / "plugins", ignore_errors=True)
        self.put(self.place, plugin)
        self.configure(self.place, isolation, "planner")

    def ask(self, *more, calls):
        mine = {key: value for key, value in self.env.items() if not key.startswith(("HERMES_", "_HERMES_"))}
        out = self.run_python("oversight_callers.py", "person", *more, given=json.dumps(calls),
                              env=dict(mine, HERMES_HOME=str(self.place)))
        return json.loads(out.splitlines()[-1])

    def test_the_four_tools_work_with_each_isolation(self):
        card = {"id": "t_ab12", "kind": "WILL", "title": "approve the spend"}
        for isolation in MODES:
            with self.subTest(isolation=isolation):
                self.forge.unlink(missing_ok=True)
                self.logs.unlink(missing_ok=True)
                self.remote_board([parked_card(comments=[note("first")])])
                self.install(PLUGIN, isolation)
                self.assertEqual(self.ask(calls=[[tool, ARGS[tool]] for tool in NAMES])["answers"], [
                    {"projects": [{"slug": "widgets", "client": "acme", "owner": "thebeast", "cards": {"blocked": 1},
                                   "parked": [card], "error": None}]},
                    {"slug": "widgets", "owner": "thebeast", "card": "t_ab12", "kind": "WILL", "title": "approve the spend",
                     "status": "blocked", "body": "Spend 20 USD?\nSay yes or no.",
                     "comments": [{"author": "if-pm", "body": "first", "createdAt": 100}]},
                    {"slug": "widgets", "issue": 100, "url": URL, "created": True},
                    {"slug": "widgets", "card": "t_ab12", "answered": True}])
                self.assertEqual(self.log_lines(), [
                    {"tool": "issue_flow_request", "slug": "widgets", "issue": 100, "result": "created"},
                    {"tool": "issue_flow_parked_answer", "slug": "widgets", "card": "t_ab12", "result": "answered"}])

    def test_hermes_refuses_wrong_arguments_and_the_tool_does_not_run(self):
        for isolation in MODES:
            with self.subTest(isolation=isolation):
                self.install(PLUGIN, isolation)
                # Hermes itself finds an argument that the tool does not have, before the SDK does.
                unknown = "slug: not a parameter of issue_flow_overview. The tool was NOT invoked. Valid parameters: none."
                self.assertEqual(self.ask(calls=[[tool, args] for tool, args, _ in INVALID])["answers"], [
                    {"error": error, "error_type": "invalid_arguments"}
                    for error in [f"{error} The tool was NOT invoked." for _, _, error in INVALID[:3]] + [unknown]])
                self.assertFalse(self.logs.exists())
                self.no_call()

    def test_an_update_keeps_the_setting_and_the_tools(self):
        """Version 0.1.0 with the settings of a person, then this version in its place. Nobody does anything."""
        for isolation in MODES:
            with self.subTest(isolation=isolation):
                self.install(OLD, isolation)
                config = (self.place / "config.yaml").read_bytes()
                before, after = self.ask(str(PLUGIN), calls=[SHOW])
                self.assertEqual(after["answers"], before["answers"])
                self.assertEqual(after["answers"][0]["title"], "approve the spend")
                self.assertEqual((self.place / "config.yaml").read_bytes(), config)
                self.assertIn('version: "0.2.0"', (self.place / "plugins" / NAME / "plugin.yaml").read_text())
                # The model gets the same names, texts and parameters. New is only that no other argument is allowed.
                self.assertEqual(sorted(after["tools"]), sorted(NAMES))
                for tool in before["tools"].values():
                    tool["parameters"]["additionalProperties"] = False
                self.assertEqual(after["tools"], before["tools"])

    def test_after_an_update_another_profile_is_still_refused(self):
        self.install(OLD, "in_process")
        self.configure(self.place, "in_process", "somebody")
        before, after = self.ask(str(PLUGIN), calls=[SHOW])
        self.assertEqual((before["answers"], after["answers"]), ([other_profile("planner")],) * 2)


if __name__ == "__main__":
    unittest.main()
