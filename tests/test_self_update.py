"""Tests for the plugin at the top of the repository, `plugin.yaml` and `__init__.py` (contract section 12.69).

`Plugin` loads `__init__.py` with a fake `ctx` and a fake `python3`. `WholeWay` has a local Git repository with a copy
of this one, a clone of it at `<home>/plugins/issue-flow`, the real `install.sh` and the real `projects.py`. Its `hermes`
is the fake of tests/fixtures/install/. No test needs a network, and each one has a temporary home.
"""

import importlib.util
import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

try:
    from tests.test_install import OneRunBase, content
except ImportError:
    from test_install import OneRunBase, content

ROOT = Path(__file__).resolve().parent.parent
LOGGER = "hermes_plugins.issue_flow"        # the name that Hermes gives to the module
# The file of the repository, and its place in the home.
FILES = {"skills/issue-flow-worker/SKILL.md": "profiles/if-worker/skills/issue-flow-worker/SKILL.md",
         "hooks/readonly-guard.py": "profiles/if-checker/hooks/readonly-guard.py",
         "skills/issue-flow-pm/scripts/cards.py": "profiles/if-pm/skills/issue-flow-pm/scripts/cards.py",
         "scripts/projects.py": "issue-flow/projects.py",
         "plugins/issue-flow-projects/dashboard/plugin_api.py": "plugins/issue-flow-projects/dashboard/plugin_api.py"}
RESTART = (" Restart the gateway of this machine, and `hermes serve` or `hermes dashboard` when one runs: "
           "a plugin of issue-flow still runs the old version.")
# These installs have no enabled page plugin, so `hermes` has no command that loads the plugins again (12.181).
ASKS = " The gateway did not load the plugins again: hermes ended with code 64." + RESTART


class FakeContext:
    """The part of the `ctx` of Hermes that the plugin may use. Any other name raises AttributeError."""

    def __init__(self, home):
        self.state = SimpleNamespace(profile_home=home)
        self.tasks = []

    def register_idle_task(self, name, fn, **options):
        self.tasks.append((name, fn, options))


def load(folder):
    """The module of the plugin in `folder`, as Hermes loads it: from the file, below a name of Hermes."""
    spec = importlib.util.spec_from_file_location(LOGGER, Path(folder) / "__init__.py")
    module = importlib.util.module_from_spec(spec)
    with mock.patch.object(sys, "dont_write_bytecode", True):
        spec.loader.exec_module(module)
    return module


def run_task(case, folder, home, env, watch=None):
    """Register the plugin of `folder` and run its task once. Return what it logged as (level, line).

    `watch` is the time for a version that waits, in seconds, in place of the one of the plugin."""
    ctx = FakeContext(home)
    module = load(folder)
    if watch:
        module.WATCH_SECONDS = watch
    module.register(ctx)
    ((_, task, _),) = ctx.tasks
    with mock.patch.dict(os.environ, env, clear=True), case.assertLogs(LOGGER, "DEBUG") as logs:
        result = task(SimpleNamespace(name="apply", idle_for_seconds=0.0, last_run_at=None, run_count=0))
    case.assertEqual(result, logs.records[-1].getMessage())
    return [(record.levelname, record.getMessage()) for record in logs.records]


class Plugin(unittest.TestCase):
    """The files of the repository, with a `python3` that notes its call and gives the answer of the test."""

    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="self-update-test-")).resolve()
        self.addCleanup(shutil.rmtree, self.tmp)
        self.home = self.tmp / "hermes-home"
        self.checkout = self.home / "plugins" / "issue-flow"
        self.checkout.mkdir(parents=True)
        for name in ("plugin.yaml", "__init__.py"):
            shutil.copy2(ROOT / name, self.checkout / name)
        self.bin = self.tmp / "bin"
        self.bin.mkdir()
        self.env = {"PATH": f"{self.bin}:{os.environ['PATH']}", "HERMES_HOME": str(self.tmp / "another-home")}

    def python(self, stdout="", stderr="", code=0):
        """The answer of `projects.py`."""
        for name, text in (("stdout", stdout), ("stderr", stderr)):
            (self.bin / name).write_text(text, encoding="utf-8")
        fake = self.bin / "python3"
        fake.write_text("#!/bin/sh\nhere=${0%/*}\n{ printf '%s\\0' \"$@\"; } >> \"$here/args\"\n"
                        "printf '%s' \"$HERMES_HOME\" > \"$here/home\"\n"
                        f"cat \"$here/stdout\"; cat \"$here/stderr\" >&2; exit {code}\n")
        fake.chmod(0o755)

    def calls(self):
        path = self.bin / "args"
        return path.read_text().split("\0")[:-1] if path.exists() else []

    def test_the_manifest_declares_a_name_a_version_a_description_and_the_oldest_hermes_only(self):
        lines = (ROOT / "plugin.yaml").read_text(encoding="utf-8").splitlines()
        self.assertEqual(lines[0], "name: issue-flow")
        # The form of contract 12.146, so that a new version needs no change here.
        self.assertRegex(lines[1], r'\Aversion: "[0-9]+\.[0-9]+\.[0-9]+"\Z')
        self.assertEqual([line.split(":")[0] for line in lines], ["name", "version", "description", "requires_hermes"])

    def test_register_registers_the_one_task_and_does_nothing_else(self):
        self.python()
        before = content(self.tmp)
        ctx = FakeContext(self.home)
        with mock.patch.dict(os.environ, self.env, clear=True), \
                mock.patch.object(subprocess, "Popen", side_effect=AssertionError("a process was started")):
            load(self.checkout).register(ctx)
        ((name, task, options),) = ctx.tasks
        self.assertEqual((name, options), ("apply", {"interval_hours": 1, "min_idle_hours": 0, "first_run": "immediate"}))
        self.assertTrue(callable(task))
        self.assertEqual(self.calls(), [])
        self.assertEqual(content(self.tmp), before)

    def test_a_hermes_without_idle_tasks_gets_nothing(self):
        before = content(self.tmp)
        self.assertIsNone(load(self.checkout).register(object()))
        self.assertEqual(content(self.tmp), before)

    def test_the_whole_call_has_the_home_of_the_plugin_and_not_the_one_of_the_process(self):
        self.python(stdout='{"state": "current", "message": "issue-flow 0123456 is in use."}\n')
        self.assertEqual(run_task(self, self.checkout, self.home, self.env),
                         [("INFO", "issue-flow 0123456 is in use.")])
        self.assertEqual(self.calls(), [str(self.checkout / "scripts" / "projects.py"), "--hermes-home", str(self.home),
                                        "update", "--tell", "--watch", "3300"])
        self.assertEqual((self.bin / "home").read_text(), str(self.home))

    def test_a_failure_of_projects_py_is_its_error_line(self):
        line = "projects.py: issue-flow 0123456 is not completely in place: cp failed; run projects.py update again"
        self.python(stdout='{"notTold": []}\n', stderr=f"a line before\n{line}\n", code=1)
        self.assertEqual(run_task(self, self.checkout, self.home, self.env), [("WARNING", line)])

    def test_an_answer_without_a_line(self):
        self.python(code=7)
        self.assertEqual(run_task(self, self.checkout, self.home, self.env),
                         [("WARNING", "issue-flow: projects.py ended with exit 7 and without a message")])
        for answer in ("", "no json", "[]", '{"message": 1}'):
            with self.subTest(answer=answer):
                self.python(stdout=answer)
                self.assertEqual(run_task(self, self.checkout, self.home, self.env),
                                 [("WARNING", "issue-flow: projects.py ended with exit 0 and without a message")])

    def test_a_python_that_cannot_start(self):
        self.assertEqual(run_task(self, self.checkout, self.home, dict(self.env, PATH=str(self.bin))),
                         [("WARNING", "issue-flow: the update did not run: [Errno 2] No such file or directory: "
                                      "'python3'")])

    def test_a_home_that_hermes_does_not_give(self):
        self.python()
        ctx = FakeContext(self.home)
        del ctx.state
        load(self.checkout).register(ctx)
        with self.assertLogs(LOGGER, "DEBUG") as logs:
            ctx.tasks[0][1](None)
        self.assertEqual([record.getMessage() for record in logs.records],
                         ["issue-flow: the update did not run: 'FakeContext' object has no attribute 'state'"])
        self.assertEqual(self.calls(), [])

    def test_a_checkout_at_another_place_updates_nothing(self):
        self.python()
        other = self.tmp / "clone"
        self.checkout.rename(other)
        line = [("WARNING", f"issue-flow: {other} is not {self.checkout}; nothing is updated")]
        self.assertEqual(run_task(self, other, self.home, self.env), line)
        self.checkout.symlink_to(other)             # Hermes loads the plugin through the link
        self.assertEqual(run_task(self, self.checkout, self.home, self.env), line)
        self.assertEqual(self.calls(), [])

    def test_a_home_behind_a_link_is_the_same_place(self):
        self.python(stdout='{"message": "issue-flow 0123456 is in use."}\n')
        link = self.tmp / "link"
        link.symlink_to(self.home)
        self.assertEqual(run_task(self, self.checkout, link, self.env), [("INFO", "issue-flow 0123456 is in use.")])
        self.assertEqual(self.calls()[2], str(link))

    def test_a_hermes_beside_the_python_of_the_gateway_is_named(self):
        module = load(self.checkout)
        hermes = self.bin / "hermes"
        hermes.touch()
        with mock.patch.object(sys, "executable", str(self.bin / "python")):
            with mock.patch.dict(os.environ, {"PATH": str(self.home)}, clear=True):
                self.assertEqual(module.child_env(self.home), {"PATH": str(self.home), "HERMES_HOME": str(self.home),
                                                               "ISSUE_FLOW_HERMES_BIN": str(hermes)})
            with mock.patch.dict(os.environ, {"PATH": "", "ISSUE_FLOW_HERMES_BIN": "/x/hermes"}, clear=True):
                self.assertEqual(module.child_env(self.home)["ISSUE_FLOW_HERMES_BIN"], "/x/hermes")


class WholeWay(OneRunBase):
    """From a new commit in the repository to the new files in the home."""

    def setUp(self):
        super().setUp()
        for rel in subprocess.run(["git", "-C", str(ROOT), "ls-files", "-co", "--exclude-standard"], check=True,
                                  capture_output=True, text=True).stdout.splitlines():
            if (ROOT / rel).is_file():
                (self.repo / rel).parent.mkdir(parents=True, exist_ok=True)
                shutil.copy2(ROOT / rel, self.repo / rel)
        self.first = self.commit()
        self.boards = self.tmp / "boards"
        self.boards.mkdir()
        for key in [key for key in self.env if key.startswith(("HERMES_", "_HERMES_", "DISCORD_"))]:
            del self.env[key]
        self.env.update(FAKE_BOARDS=str(self.boards), GIT_CONFIG_GLOBAL="/dev/null", GIT_CONFIG_NOSYSTEM="1")
        self.clone = self.home / "plugins" / "issue-flow"
        self.git("clone", "-q", f"file://{self.repo}", str(self.clone))
        self.install = self.clone / "install.sh"
        self.ok("--all", "--create-profiles", env={"HERMES_HOME": str(self.home)})
        self.approve()
        (self.home / "issue-flow" / "projects.json").write_text(json.dumps(
            {"version": 1, "projects": [{"slug": "one", "board": "if-one"}], "clients": []}))
        self.card("done")

    def name(self, commit):
        """The name of a commit in a text (contract 12.146). Each commit of these tests has the version of this tree."""
        lines = (ROOT / "plugin.yaml").read_text(encoding="utf-8").splitlines()
        return f"issue-flow v{lines[1].split(chr(34))[1]} ({commit[:7]})"

    def card(self, status):
        """The one card of the board of the project."""
        (self.boards / "if-one.json").write_text(json.dumps(
            [{"id": "t_1", "title": "a private title", "status": status, "created_at": 1}]))

    def new_commit(self):
        """A commit that changes one line of each of the five files."""
        for rel in FILES:
            self.edit(rel, "\n# The next version.\n")
        return self.commit()

    def pull(self):
        self.git("-C", str(self.clone), "pull", "-q", "--ff-only")

    def task(self):
        # HERMES_HOME of the process names another home, as in a gateway that started for another profile.
        return run_task(self, self.clone, self.home, dict(self.env, HERMES_HOME=str(self.tmp / "another-home")), watch=1)

    def installed(self):
        return {rel: (self.home / place).read_bytes() for rel, place in FILES.items()}

    def files_of(self, commit):
        return {rel: subprocess.run(["git", "-C", str(self.repo), "show", f"{commit}:{rel}"], check=True,
                                    capture_output=True).stdout for rel in FILES}

    def assert_in_use(self, commit):
        self.assertEqual(self.installed(), self.files_of(commit))
        self.assertEqual(json.loads(self.applied.read_text())["commit"], commit)

    def stored(self):
        return json.loads((self.home / "issue-flow" / "update.json").read_text())

    def test_a_new_commit_comes_into_use(self):
        self.assert_in_use(self.first)
        new = self.new_commit()
        self.pull()
        self.assert_in_use(self.first)
        self.assertEqual(self.task(), [("INFO", f"{self.name(new)} is in use." + ASKS)])
        self.assert_in_use(new)
        self.assertEqual(self.task(), [("INFO", f"{self.name(new)} is in use.")])
        self.assertFalse((self.tmp / "another-home").exists())

    def test_a_running_card_holds_the_old_files(self):
        new = self.new_commit()
        self.pull()
        self.card("running")
        message = (f"{self.name(new)} is here and not in use yet: the card t_1 on the board if-one is running. "
                   "It comes into use at the next quiet moment.")
        self.assertEqual(self.task(), [("INFO", message)])
        self.assert_in_use(self.first)
        stored = self.stored()
        self.assertEqual(stored, {"version": 1, "at": stored["at"], "state": "waiting", "checkout": new,
                                  "message": message, "restartSince": None, "open": [],
                                  "waitingSince": {"checkout": new, "at": stored["at"], "told": False}})
        self.card("done")
        self.assertEqual(self.task(), [("INFO", f"{self.name(new)} is in use." + ASKS)])
        self.assert_in_use(new)

    def test_a_changed_skill_is_an_open_point(self):
        """Contract 12.82. The line of install.sh comes into `open`, and no word of the changed file does."""
        notes = self.profile("if-worker") / "skills" / "issue-flow-worker" / "references" / "notes.md"
        notes.write_text("the private word quagga\n")
        new = self.new_commit()
        self.pull()
        self.task()
        self.assert_in_use(new)
        (folder,) = (self.profile("if-worker") / "replaced-skills").iterdir()
        self.assertRegex(folder.name, r"\Aissue-flow-worker-\d{8}T\d{6}Z\Z")
        self.assertEqual((folder / "references" / "notes.md").read_text(), "the private word quagga\n")
        self.assertEqual(self.stored()["open"],
                         [f"the skill issue-flow-worker of if-worker was changed; the old folder is in {folder}"])
        self.assertNotIn("quagga", (self.home / "issue-flow" / "update.json").read_text())

    def test_a_run_that_fails_after_it_moved_a_changed_skill(self):
        """Contract 12.90. The result of the failed run and the one of the next good run name the folder."""
        notes = self.profile("if-worker") / "skills" / "issue-flow-worker" / "references" / "notes.md"
        notes.write_text("the private word quagga\n")
        new = self.new_commit()
        self.pull()
        (self.profile("if-pm") / "fake-tools").unlink()
        self.env["FAKE_TOOLS_FAIL"] = "1"
        ((level, line),) = self.task()
        (folder,) = (self.profile("if-worker") / "replaced-skills").iterdir()
        point = f"the skill issue-flow-worker of if-worker was changed; the old folder is in {folder}"
        sentence = f" 1 point needs a person: {point}."
        message = (f"{self.name(new)} is not completely in place: install.sh: the files are in place, but a call of hermes "
                   "failed. Run it again. Restart the gateway: the Python files of a plugin changed; run projects.py update again")
        self.assertEqual((level, line), ("WARNING", f"projects.py: {message}.{sentence}"))
        stored = self.stored()
        self.assertEqual((stored["state"], stored["message"], stored["open"]), ("failed", message, [point]))
        del self.env["FAKE_TOOLS_FAIL"]
        self.assertEqual(self.task(), [("INFO", f"{self.name(new)} is in use." + ASKS + sentence)])
        self.assert_in_use(new)
        self.assertEqual((self.stored()["state"], self.stored()["open"]), ("applied", [point]))
        self.new_commit()
        self.pull()
        self.task()
        self.assertEqual((self.stored()["state"], self.stored()["open"]), ("applied", []))

    def test_the_plugin_for_the_discord_channels(self):
        """Contract 12.85. Changed Python of the enabled plugin asks for the restart. Without it, the point is open."""
        rel = "plugins/issue-flow-channels/__init__.py"
        for lists, restart, points in (
                ({"enabled": ["issue-flow-channels"]}, ASKS, []),
                ({}, "", ["the plugin issue-flow-channels of if-pm is not enabled, so a mention starts no thread and no chat "
                          "is filed; run: hermes -p if-pm plugins enable issue-flow-channels"])):
            with self.subTest(lists=lists):
                self.set_plugins(**lists)
                self.edit(rel, "\n# The next version.\n")
                new = self.commit()
                self.pull()
                self.task()
                stored = self.stored()
                self.assertTrue(stored["message"].startswith(f"{self.name(new)} is in use." + restart), stored["message"])
                self.assertEqual((stored["open"], RESTART in stored["message"]), (points, bool(restart)))
                self.assertEqual((self.profile("if-pm") / rel).read_bytes(), (self.repo / rel).read_bytes())
                self.assertEqual(self.task()[0][1].count(RESTART), 0)

    def test_a_pin_keeps_its_commit(self):
        # Hermes checks out the commit without a branch, and writes this record (plugins_cmd_install.py:628-632).
        self.git("-C", str(self.clone), "checkout", "-q", "--detach", self.first)
        (self.home / "plugins" / ".install-metadata.json").write_text(json.dumps(
            {"issue-flow": {"pinned": True, "revision": self.first, "source": f"file://{self.repo}"}}, indent=2))
        new = self.new_commit()
        self.git("-C", str(self.clone), "fetch", "-q")
        message = f"{self.name(self.first)} is in use."
        self.assertNotEqual(new, self.first)
        self.assertEqual(self.task(), [("INFO", message)])
        self.assert_in_use(self.first)
        stored = self.stored()
        version = subprocess.run(["python3", str(self.clone / "scripts" / "projects.py"), "--hermes-home",
                                  str(self.home), "version"], capture_output=True, text=True, env=self.env)
        self.assertEqual((version.returncode, version.stderr), (0, ""))
        self.assertEqual(json.loads(version.stdout), {
            "applied": self.first, "checkout": self.first, "pinned": True, "mainAhead": None, "latest": None,
            "message": message + " The install is pinned.", "update": stored, "restartDue": False})
        self.assertEqual(stored, {"version": 1, "at": stored["at"], "state": "current", "checkout": self.first,
                                  "message": message, "restartSince": None, "open": []})


if __name__ == "__main__":
    unittest.main()
