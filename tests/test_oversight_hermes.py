"""Tests of contract 12.197 with the REAL Hermes: who calls a tool of issue-flow-oversight.

Each caller is one process in a new home. No gateway, no model and no provider starts. The home has no `projects.py`, so
a call that is allowed ends with that error, and a call that is refused ends with its refusal.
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
    from tests.test_projects import hermes_for_a_new_home
except ImportError:      # `unittest discover -s tests` imports the modules by their bare names
    from test_projects import hermes_for_a_new_home

ROOT = Path(__file__).resolve().parent.parent
FIX = ROOT / "tests" / "fixtures"
NAME = "issue-flow-oversight"
ALLOWED = f"{NAME}: projects.py is not installed; run install.sh --dashboard-plugin"
CHILD = f"{NAME}: a delegated agent may not use this tool"
WORKER = f"{NAME}: a Kanban worker may not use this tool"
UNKNOWN = f"{NAME}: profile 'unknown' may not use this tool"
CARD = {"HERMES_KANBAN_TASK": "t_ab12"}


@unittest.skipUnless(shutil.which("hermes"), "the real `hermes` CLI is not on PATH")
class RealHermesCallers(unittest.TestCase):
    """`callers` names each caller: (its home, how the process makes it, the environment that Hermes gives it)."""

    callers = {
        "the named profile": ("planner", "person", {}),
        "a child": ("planner", "child", {}),
        "a process that a child started": ("planner", "person", {"HERMES_DELEGATED_CHILD_CONTEXT": "1"}),
        "a worker": ("planner", "person", CARD),
        "a child of a worker": ("planner", "child", CARD),
        "a scheduled job in a worker": ("planner", "cron", CARD),
        "no name for planner": ("planner", "no name", {}),
        "no name for default": ("default", "no name", {}),
        "a home that is no profile": ("custom", "person", {}),
    }

    @classmethod
    def setUpClass(cls):
        cls.python = Path(hermes_for_a_new_home()).parent / "python"
        asked = subprocess.run([shutil.which("hermes"), "--print-runtime-command"], capture_output=True, text=True)
        cls.source = re.search(r"sys\.path\.insert\(0, '([^']+)'\)", asked.stdout)[1]

    def setUp(self):
        self.maxDiff = None
        self.tmp = Path(tempfile.mkdtemp(prefix="oversight-hermes-")).resolve()
        self.addCleanup(shutil.rmtree, self.tmp)

    def ask(self, isolation, home, how, more):
        """{"sdk": the facts of the SDK, "plugin": the error of issue-flow-oversight} for one caller."""
        user = Path(tempfile.mkdtemp(dir=self.tmp))
        place = {"default": user / ".hermes", "planner": user / ".hermes" / "profiles" / "planner",
                 "custom": user / ".hermes" / "elsewhere" / "planner"}[home]
        (place / "plugins").mkdir(parents=True)
        for plugin in (FIX / "sdk-facts", ROOT / "plugins" / NAME):
            shutil.copytree(plugin, place / "plugins" / plugin.name, ignore=shutil.ignore_patterns("__pycache__"))
        (place / "config.yaml").write_text(json.dumps({"plugins": {
            "isolation": isolation, "enabled": ["sdk-facts", NAME],
            "entries": {NAME: {"settings": {"profile": home}}}}}))
        env = {key: value for key, value in os.environ.items()
               if not key.startswith(("HERMES_", "_HERMES_", "PYTHON", "XDG_"))}
        env.update(HOME=str(user), HERMES_HOME=str(place), HERMES_DISABLE_LAZY_INSTALLS="1", PYTHONDONTWRITEBYTECODE="1",
                   **more)
        done = subprocess.run([self.python, "-B", FIX / "oversight_callers.py", self.source, how], capture_output=True,
                              text=True, env=env, cwd=user, stdin=subprocess.DEVNULL)
        self.assertEqual(done.returncode, 0, done.stdout + done.stderr)
        answer = json.loads(done.stdout.splitlines()[-1])
        return answer["sdk"], answer["plugin"]["error"]

    def all(self, isolation):
        with concurrent.futures.ThreadPoolExecutor(9) as pool:
            return dict(zip(self.callers, pool.map(lambda one: self.ask(isolation, *one), self.callers.values())))

    def test_what_the_sdk_says_on_each_caller(self):
        """Two answers are weaker than the check of the plugin: `default` after an error, and no card for a job."""
        person = {"profile": "planner", "child": False, "card": None, "role": "cli"}
        wanted = {
            "the named profile": person,
            "a child": dict(person, child=True),
            "a process that a child started": dict(person, child=True),
            "a worker": dict(person, card="t_ab12", role="worker"),
            "a child of a worker": dict(person, child=True, role="worker"),
            "a scheduled job in a worker": dict(person, role="worker"),
            "no name for planner": dict(person, profile="default"),
            "no name for default": dict(person, profile="default"),
            "a home that is no profile": dict(person, profile="custom"),
        }
        for isolation in ("in_process", "host"):
            with self.subTest(isolation=isolation):
                self.assertEqual({name: sdk for name, (sdk, _) in self.all(isolation).items()}, wanted)

    def test_the_plugin_refuses_each_caller_but_the_named_profile(self):
        self.assertEqual({name: error for name, (_, error) in self.all("in_process").items()}, {
            "the named profile": ALLOWED, "a child": CHILD, "a process that a child started": CHILD, "a worker": WORKER,
            "a child of a worker": CHILD, "a scheduled job in a worker": WORKER, "no name for planner": UNKNOWN,
            "no name for default": UNKNOWN, "a home that is no profile": UNKNOWN})


if __name__ == "__main__":
    unittest.main()
