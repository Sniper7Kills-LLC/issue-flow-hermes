"""Tests for install.sh.

Every run uses a temporary HERMES_HOME and a fake `hermes` (tests/fixtures/install/hermes) that
logs its calls. Nothing touches the real ~/.hermes.

install.sh runs from a fixture copy of the repository layout built in a temporary directory
(`build_repo`): the real skills and SOUL.md files of every role, except if-verifier, which gets
placeholder source files (its real files were written separately). A role whose real skill or SOUL.md
is absent from the repository also gets a placeholder. No test reads skills/issue-flow-verifier or
profiles/if-verifier from the real repository.
"""

import fcntl
import hashlib
import importlib.util
import json
import os
import re
import shlex
import shutil
import signal
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parent.parent
REAL_PLUGIN = ROOT / "plugins" / "issue-flow-projects"
FAKE = ROOT / "tests" / "fixtures" / "install" / "hermes"
ROLES = {"if-pm": "issue-flow-pm", "if-worker": "issue-flow-worker", "if-checker": "issue-flow-checker",
         "if-verifier": "issue-flow-verifier", "if-auditor": "issue-flow-auditor",
         "if-explorer": "issue-flow-explorer", "if-scribe": "issue-flow-scribe"}
PM_SKILLS = ["issue-flow-pm", "spec-to-issues", "spec-update", "project-planner", "project-inherit",
             "project-review", "repo-mirror"]
ROLE_SKILLS = {r: [s] for r, s in ROLES.items()}
ROLE_SKILLS["if-pm"] = PM_SKILLS
PLANNING = ("if-product", "if-architect", "if-ux", "if-qa")        # contract 12.4: SOUL.md, guard, no skill
INTERVIEWER = "if-interviewer"                                      # contract 12.10: interview guard, clarify on
ARCHITECT2 = "if-architect-2"                                       # contract 12.10: own provider and model
CHALLENGER = "if-challenger"                                        # contract 12.14: as if-architect-2, own env variables
MODELS = json.loads((ROOT / "models.json").read_text(encoding="utf-8"))["defaults"]   # contract 12.39
A2_MODEL, A2_PROVIDER = MODELS["architect2"]["model"], MODELS["architect2"]["provider"]
CH_MODEL, CH_PROVIDER = MODELS["challenger"]["model"], MODELS["challenger"]["provider"]
A2_ID, CH_ID = "%s/%s" % (A2_PROVIDER, A2_MODEL), "%s/%s" % (CH_PROVIDER, CH_MODEL)
ALL_ROLES = tuple(ROLES) + PLANNING + (INTERVIEWER, ARCHITECT2, CHALLENGER)     # install.sh's ROLES, in its order
GUARDED = ("if-checker", "if-verifier", "if-auditor", "if-explorer") + PLANNING + (ARCHITECT2, CHALLENGER)
GATEWAY_ROLES = ("if-pm",) + PLANNING + (INTERVIEWER, ARCHITECT2, CHALLENGER)   # contract 12.75: a gateway serves these
NO_SKILL = PLANNING + (INTERVIEWER, ARCHITECT2, CHALLENGER)                     # roles with a SOUL.md and no skill
PM = "if-pm"                                                        # contract 12.6: the planning guard
CHANNELS = "issue-flow-channels"                                    # contract 12.85: the plugin of the PM profile
READERS = (PM, "if-worker")                                          # contract 12.104: the tracker-read guard
READ_GUARD = "tracker-read-guard.py"
UNGUARDED = tuple(r for r in ALL_ROLES if r not in GUARDED + READERS + (INTERVIEWER,))
MATCHER_12_193 = ("terminal|write_file|patch|execute_code|skill_manage|delegate_task|cronjob_manage|cronjob|browser_exec|browser_cdp|"
                  "process_manage|process")                                                                    # both guards
READONLY_MATCHER = MATCHER_12_193 + "|manage_connections"                                                      # contract 12.201
PLANNING_MATCHER = (READONLY_MATCHER + "|kanban_create|kanban_unblock|kanban_link|kanban_complete|kanban_block|kanban_comment|"
                    "kanban_request_review|kanban_request_changes|kanban_attach|kanban_attach_url|kanban_schedule|kanban_heartbeat")
OLD_READONLY_MATCHER = "terminal|write_file|patch|execute_code|skill_manage"                          # before contract 12.193
OLD_PLANNING_MATCHER = OLD_READONLY_MATCHER + "|delegate_task|cronjob"
CARD_ROLES = tuple(r for r in ALL_ROLES if r not in ("if-pm", ARCHITECT2, CHALLENGER))   # get ISSUE_FLOW_MODEL_STANDARD on creation
SKILL_CARD_ROLES = tuple(r for r in ROLES if r != "if-pm")         # card roles that carry one skill
NEW_ROLES = ("if-auditor", "if-explorer", "if-scribe")
SHARED = ["forge.md", "ste.md", "external-apis.md", "finding-policy.md"]
PLACEHOLDER_SKILL = "---\nname: issue-flow-verifier\ndescription: placeholder for the install tests\n---\n\nplaceholder verifier skill\n"


def placeholder_skill(name):
    return "---\nname: %s\ndescription: placeholder for the install tests\n---\n\nplaceholder skill\n" % name
PLACEHOLDER_SOUL = "placeholder verifier soul\n"


def build_repo(dest):
    """A copy of the repository layout install.sh needs, with a placeholder if-verifier."""
    dest = Path(dest)
    ignore = shutil.ignore_patterns("__pycache__", "*.pyc")
    dest.mkdir(parents=True)
    shutil.copy2(ROOT / "install.sh", dest / "install.sh")
    shutil.copy2(ROOT / "models.json", dest / "models.json")
    shutil.copy2(ROOT / "plugin.yaml", dest / "plugin.yaml")                      # the version of the source (12.155)
    for d in ("hooks", "references"):
        shutil.copytree(ROOT / d, dest / d, ignore=ignore)
    shutil.copytree(ROOT / "skills", dest / "skills", ignore=shutil.ignore_patterns(
        "__pycache__", "*.pyc", "issue-flow-verifier"))
    shutil.copytree(ROOT / "profiles", dest / "profiles", ignore=shutil.ignore_patterns("if-verifier"))
    shutil.copytree(ROOT / "plugins", dest / "plugins", ignore=ignore)           # --dashboard-plugin
    (dest / "scripts").mkdir()
    shutil.copy2(ROOT / "scripts" / "projects.py", dest / "scripts" / "projects.py")
    shutil.copy2(ROOT / "scripts" / "room_client.py", dest / "scripts" / "room_client.py")
    (dest / "skills" / "issue-flow-verifier").mkdir()
    (dest / "skills" / "issue-flow-verifier" / "SKILL.md").write_text(PLACEHOLDER_SKILL)
    (dest / "profiles" / "if-verifier").mkdir()
    (dest / "profiles" / "if-verifier" / "SOUL.md").write_text(PLACEHOLDER_SOUL)
    # a new role whose real files are not in the repository yet gets placeholders
    for role in NEW_ROLES:
        skill = ROLES[role]
        if not (dest / "skills" / skill / "SKILL.md").is_file():
            (dest / "skills" / skill).mkdir(parents=True, exist_ok=True)
            (dest / "skills" / skill / "SKILL.md").write_text(placeholder_skill(skill))
        if not (dest / "profiles" / role / "SOUL.md").is_file():
            (dest / "profiles" / role).mkdir(parents=True, exist_ok=True)
            (dest / "profiles" / role / "SOUL.md").write_text("placeholder %s soul\n" % role)
    # the planning roles have a SOUL.md and no skill; a SOUL.md not written yet gets a placeholder in
    # this copy only (TestPlanningSources checks the real repository)
    for role in PLANNING + (INTERVIEWER, ARCHITECT2, CHALLENGER):
        if not (dest / "profiles" / role / "SOUL.md").is_file():
            (dest / "profiles" / role).mkdir(parents=True, exist_ok=True)
            (dest / "profiles" / role / "SOUL.md").write_text("placeholder %s soul\n" % role)
    return dest


def projects_version(text):
    """What `plugin_version` of scripts/projects.py reads from the text of a top `plugin.yaml`."""
    spec = importlib.util.spec_from_file_location("projects_of_install_tests", ROOT / "scripts" / "projects.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module.plugin_version(text)


def snapshot(root):
    """Everything under root: relative path -> (kind, bytes, mtime_ns, mode).

    The folder issue-flow/ has no time, because the lock of each run is a folder in it for as long as the run is at work."""
    out = {}
    root = Path(root)
    for p in sorted(root.rglob("*")):
        rel = str(p.relative_to(root))
        st = p.lstat()
        if p.is_symlink() and not p.exists():
            out[rel] = ("link", os.readlink(p), st.st_mtime_ns, st.st_mode)
        elif p.is_dir():
            out[rel] = ("dir", None, None if rel == "issue-flow" else st.st_mtime_ns, st.st_mode)
        else:
            out[rel] = ("file", p.read_bytes(), st.st_mtime_ns, st.st_mode)
    return out


class InstallBase(unittest.TestCase):
    def setUp(self):
        FAKE.chmod(0o755)
        self.tmp = Path(tempfile.mkdtemp(prefix="install-test-")).resolve()
        self.addCleanup(shutil.rmtree, self.tmp)
        self.repo = build_repo(self.tmp / "repo")
        self.install = self.repo / "install.sh"
        self.home = self.tmp / "hermes-home"
        self.home.mkdir()
        self.log = self.tmp / "fake.log"
        self.env = dict(os.environ, HERMES_HOME=str(self.home), ISSUE_FLOW_HERMES_BIN=str(FAKE),
                        FAKE_LOG=str(self.log))
        for k in ("FAKE_CREATE_FAIL", "FAKE_CONFIG_FAIL", "FAKE_TOOLS_FAIL", "ISSUE_FLOW_MODEL_STANDARD"):
            self.env.pop(k, None)

    def profile(self, name):
        return self.home / "profiles" / name

    def make_profiles(self, names=ALL_ROLES):
        for n in names:
            (self.profile(n) / "skills").mkdir(parents=True)

    def run_install(self, *args, env=None):
        e = dict(self.env)
        e.update(env or {})
        return subprocess.run([str(self.install), *args], capture_output=True, text=True, env=e, cwd=str(self.tmp))

    def all_calls(self):
        return self.log.read_text().splitlines() if self.log.exists() else []

    def other_calls(self):
        """Every logged call but the look at the enabled plugins of the PM profile, which only reads (contract 12.85)."""
        return [c for c in self.all_calls() if " config get --json plugins." not in c]

    def calls(self):
        """other_calls without the read-only `tools list` (install.sh reads state with it)."""
        return [c for c in self.other_calls() if " tools list" not in c]

    def tool_state(self, role):
        """Toolset name -> state, as the fake keeps it for a profile (defaults when never written)."""
        f = self.profile(role) / "fake-tools"
        return dict(l.split() for l in f.read_text().splitlines()) if f.exists() else {}

    def read_entry(self, role):
        """The entry of the tracker-read guard (contract 12.104)."""
        return {"matcher": "terminal", "command": "python3 %s" % (self.profile(role) / "hooks" / READ_GUARD),
                "timeout": 10, "fail_closed": False}

    def installed(self, role, skill=None):
        return self.profile(role) / "skills" / (skill or ROLES[role])


class OversightPlugin(InstallBase):
    """install.sh --dashboard-plugin copies plugins/issue-flow-oversight/ and never enables it (contract 12.42)."""

    NOTE = ("NOTE: issue-flow-oversight is installed and not enabled. README.md, \"The oversight agent\", has the steps "
            "to enable it for one profile.")

    def setUp(self):
        super().setUp()
        self.plugin = self.home / "plugins" / "issue-flow-oversight"
        self.src = self.repo / "plugins" / "issue-flow-oversight"

    def tree(self, root):
        return {str(p.relative_to(root)): p.read_bytes() for p in sorted(Path(root).rglob("*")) if p.is_file()}

    def dashboard(self, *args):
        r = self.run_install("--dashboard-plugin", *args)
        self.assertEqual(r.returncode, 0, r.stderr + r.stdout)
        return r.stdout

    def test_copies_the_plugin_and_does_not_enable_it(self):
        out = self.dashboard()
        self.assertEqual(sorted(self.tree(self.plugin)), ["__init__.py", "plugin.yaml"])
        self.assertEqual(self.tree(self.plugin), self.tree(self.src))
        self.assertIn(" oversight=installed\n", out)
        self.assertIn(self.NOTE, out.splitlines())
        self.assertEqual(self.all_calls(), [], "no hermes call")
        self.assertFalse((self.home / "config.yaml").exists(), "config is not edited")
        self.assertFalse((self.home / "profiles").exists(), "no profile is touched")
        self.assertNotIn("plugins enable issue-flow-oversight", out)

    def test_a_second_run_changes_nothing_and_an_edited_copy_is_replaced_whole(self):
        self.dashboard()
        before = snapshot(self.home)
        self.assertIn(" oversight=unchanged\n", self.dashboard())
        self.assertEqual(snapshot(self.home), before)
        (self.plugin / "stray.txt").write_text("x")
        self.assertIn(" oversight=replaced\n", self.dashboard())
        self.assertEqual(self.tree(self.plugin), self.tree(self.src))

    def test_a_dry_run_changes_nothing(self):
        self.assertIn("[dry-run] installed plugin issue-flow-oversight", self.dashboard("--dry-run"))
        self.assertFalse(self.plugin.exists())
        self.dashboard()
        self.assertIn("[dry-run] remove plugin", self.dashboard("--uninstall", "--dry-run"))
        self.assertTrue(self.plugin.is_dir())

    def test_uninstall_removes_it_and_a_home_without_profiles_has_no_note(self):
        self.dashboard()
        out = self.dashboard("--uninstall")
        self.assertFalse(self.plugin.exists())
        self.assertIn(" oversight=removed\n", out)
        self.assertNotIn("NOTE: ", out)
        self.assertIn(" oversight=absent\n", self.dashboard("--uninstall"))

    def test_the_help_names_it_at_both_options(self):
        text = self.run_install("--help").stdout
        options = dict(re.findall(r"(?ms)^  (--[a-z-]+) +(.*?)(?=^  -)", text))
        self.assertIn("plugins/issue-flow-oversight/", options["--uninstall"])
        self.assertIn("plugins/issue-flow-oversight/", options["--dashboard-plugin"])
        self.assertIn("With --uninstall: remove these four", options["--dashboard-plugin"])

    def test_the_profile_install_does_not_install_it(self):
        self.make_profiles()
        self.assertEqual(self.run_install().returncode, 0)
        self.assertFalse((self.home / "plugins").exists())

    def test_a_missing_source_stops_before_anything_is_written(self):
        (self.src / "__init__.py").unlink()
        r = self.run_install("--dashboard-plugin")
        self.assertEqual((r.returncode, r.stderr), (1, f"install.sh: missing {self.src / '__init__.py'}\n"))
        self.assertFalse((self.home / "plugins").exists())


class UninstallNotes(InstallBase):
    """The notes of an uninstall on the lists plugins.enabled and on the links to the oversight plugin (contract 12.94)."""

    OVERSIGHT = "issue-flow-oversight"
    PROJECTS = "issue-flow-projects"
    STAYS = ("%s stays in the list plugins.enabled of default. It does nothing without its folder. "
             "A later install finds the plugin enabled.")
    IN_LIST = ("NOTE: issue-flow-oversight stays in the list plugins.enabled of %s. It does nothing without its folder. "
               "To remove its link: rm %s")
    LINK_ONLY = "NOTE: the link of issue-flow-oversight in %s points to nothing now. To remove it: rm %s"

    def setUp(self):
        super().setUp()
        self.install_plugins()

    def install_plugins(self):
        r = self.run_install("--dashboard-plugin")
        self.assertEqual(r.returncode, 0, r.stderr + r.stdout)

    def set_list(self, folder, value):
        """Write plugins.enabled of the home or of a profile."""
        folder.mkdir(parents=True, exist_ok=True)
        (folder / "config.yaml").write_text("plugins.enabled: %s\n" % json.dumps(value))

    def place(self, profile):
        path = self.profile(profile) / "plugins" / self.OVERSIGHT
        path.parent.mkdir(parents=True, exist_ok=True)
        return path

    def link(self, profile, target=None):
        path = self.place(profile)
        path.symlink_to(target or self.home / "plugins" / self.OVERSIGHT)
        return path

    def notes(self, *args):
        """The lines after the SUMMARY line of the plugins."""
        r = self.run_install("--dashboard-plugin", "--uninstall", *args)
        self.assertEqual((r.returncode, r.stderr), (0, ""))
        self.assertNotIn("plugins disable", r.stdout)
        lines = r.stdout.splitlines()
        at = next(i for i, line in enumerate(lines) if line.startswith("SUMMARY dashboard-plugin: "))
        return lines[at + 1:]

    def assert_notes(self, expected):
        """A dry run changes nothing and has the lines of the run that follows it."""
        before = snapshot(self.home)
        self.assertEqual(self.notes("--dry-run"), expected)
        self.assertEqual(snapshot(self.home), before)
        self.assertEqual(self.notes(), expected)

    def test_two_profiles_with_the_link_and_the_plugin_in_the_list_have_a_line_each_sorted_by_name(self):
        links = {name: self.link(name) for name in ("b", "a-b", "a")}
        for name in links:
            self.set_list(self.profile(name), ["other", self.OVERSIGHT])
        self.assert_notes([self.IN_LIST % (name, links[name]) for name in ("a", "a-b", "b")])
        self.assertEqual([links[name].is_symlink() for name in links], [True] * 3, "the run removes no link")
        self.assertEqual(self.notes(), [], "a second run removes no folder")

    def test_a_profile_with_the_link_only_has_the_short_line(self):
        none, other = self.link("none"), self.link("other")
        self.set_list(self.profile("other"), ["other"])
        self.assert_notes([self.LINK_ONLY % ("none", none), self.LINK_ONLY % ("other", other)])

    def test_a_list_that_cannot_be_read_gives_the_short_line(self):
        path = self.link("p")
        self.set_list(self.profile("p"), self.OVERSIGHT)     # a text and no list
        self.assert_notes([self.LINK_ONLY % ("p", path)])
        self.install_plugins()
        self.set_list(self.profile("p"), [self.OVERSIGHT])
        self.env["FAKE_GET_FAIL"] = "1"
        self.assert_notes([self.LINK_ONLY % ("p", path)])

    def test_a_profile_without_the_link_has_no_line(self):
        self.set_list(self.profile("p"), [self.OVERSIGHT])
        self.assert_notes([])

    def test_a_real_folder_with_the_name_has_no_line(self):
        self.place("p").mkdir()
        self.set_list(self.profile("p"), [self.OVERSIGHT])
        self.assert_notes([])

    def test_a_link_to_another_place_has_no_line(self):
        other = self.tmp / "other"
        other.mkdir()
        self.link("p", other)
        self.link("gone", self.tmp / "gone")
        self.set_list(self.profile("p"), [self.OVERSIGHT])
        self.assert_notes([])

    def test_a_relative_link_to_the_folder_counts(self):
        path = self.link("p", os.path.join("..", "..", "..", "plugins", self.OVERSIGHT))
        self.assert_notes([self.LINK_ONLY % ("p", path)])

    def test_a_path_with_a_space_or_a_special_character_is_quoted_for_the_shell(self):
        self.home = self.tmp / "hermes home"
        self.home.mkdir()
        self.env["HERMES_HOME"] = str(self.home)
        self.install_plugins()
        path = self.link("it's")
        quoted = "'%s/hermes home/profiles/it'\"'\"'s/plugins/issue-flow-oversight'" % self.tmp
        self.assertEqual(shlex.split(quoted), [str(path)])
        self.assert_notes([self.LINK_ONLY % ("it's", quoted)])

    def test_the_default_profile_has_a_line_for_each_plugin_in_its_list_and_again_at_a_second_uninstall(self):
        self.set_list(self.home, [self.PROJECTS, self.OVERSIGHT])
        expected = [self.STAYS % self.PROJECTS, self.STAYS % self.OVERSIGHT]
        self.assert_notes(expected)
        self.assert_notes(expected)

    def test_each_line_of_the_default_profile_needs_its_own_name_in_the_list(self):
        for name in (self.PROJECTS, self.OVERSIGHT):
            with self.subTest(name=name):
                self.install_plugins()
                self.set_list(self.home, ["other", name])
                self.assert_notes([self.STAYS % name])

    def test_a_default_list_without_the_plugins_or_no_list_gives_no_line_also_at_a_second_uninstall(self):
        for value in (None, [], ["other"], self.PROJECTS):
            with self.subTest(value=value):
                self.install_plugins()
                if value is not None:
                    self.set_list(self.home, value)
                self.assert_notes([])
                self.assert_notes([])

    def test_a_default_list_that_hermes_does_not_give_has_no_line(self):
        self.set_list(self.home, [self.PROJECTS, self.OVERSIGHT])
        self.env["FAKE_GET_FAIL"] = "1"
        self.assert_notes([])

    def test_the_default_list_is_read_also_when_another_profile_is_the_active_one(self):
        (self.home / "active_profile").write_text("p\n")
        self.set_list(self.profile("p"), [self.PROJECTS])
        self.set_list(self.home, [self.OVERSIGHT])
        self.assert_notes([self.STAYS % self.OVERSIGHT])

    def test_no_uninstall_names_the_command_that_disables_a_plugin(self):
        self.make_profiles()
        for name in (PM, "p"):
            self.set_list(self.profile(name), [CHANNELS, self.OVERSIGHT])
        self.link("p")
        self.set_list(self.home, [self.PROJECTS, self.OVERSIGHT])
        for args in (("--uninstall",), ("--dashboard-plugin", "--uninstall"), ("--all", "--uninstall")):
            self.assertEqual(self.run_install("--all").returncode, 0)
            for dry in (("--dry-run",), ()):
                with self.subTest(args=args, dry=dry):
                    r = self.run_install(*args, *dry)
                    self.assertEqual((r.returncode, r.stderr), (0, ""))
                    self.assertNotIn("plugins disable", r.stdout)
                    self.assertIn("remove ", r.stdout)


class HomeOfACall(InstallBase):
    """Contract 12.182: at_home names the default profile for the default home only."""

    def calls_by_home(self):
        r = self.run_install("--create-profiles")
        self.assertEqual(r.returncode, 0, r.stderr + r.stdout)
        root = "HERMES_HOME=%s " % self.home
        profile = "HERMES_HOME=%s/" % (self.home / "profiles")
        return ([c[len(root):] for c in self.all_calls() if c.startswith(root)],
                [c.split(" ", 1)[1] for c in self.all_calls() if c.startswith(profile)])

    def test_each_call_for_the_default_home_has_p_default_after_the_program(self):
        root, _ = self.calls_by_home()
        self.assertTrue(root)
        self.assertEqual([c for c in root if not c.startswith("-p default ")], [])

    def test_no_call_for_the_home_of_a_profile_has_a_profile_option(self):
        _, profile = self.calls_by_home()
        self.assertTrue(profile)
        self.assertEqual([c for c in profile if c.startswith("-p ")], [])


class DashboardPlugin(InstallBase):
    """install.sh --dashboard-plugin: plugins/issue-flow-projects/ and scripts/projects.py."""

    def setUp(self):
        super().setUp()
        self.plugin = self.home / "plugins" / "issue-flow-projects"
        self.script = self.home / "issue-flow" / "projects.py"
        self.registry = self.home / "issue-flow" / "projects.json"
        self.src = self.repo / "plugins" / "issue-flow-projects"

    def tree(self, root):
        return {str(p.relative_to(root)): p.read_bytes() for p in sorted(Path(root).rglob("*")) if p.is_file()}

    def test_fresh_install_copies_the_plugin_and_the_script_without_any_profile(self):
        r = self.run_install("--dashboard-plugin")
        self.assertEqual(r.returncode, 0, r.stderr + r.stdout)
        self.assertEqual(self.tree(self.plugin), self.tree(self.src))
        self.assertTrue((self.plugin / "dashboard" / "manifest.json").is_file())
        self.assertTrue((self.plugin / "dashboard" / "plugin_api.py").is_file())
        self.assertTrue((self.plugin / "plugin.yaml").is_file())
        self.assertEqual(self.script.read_bytes(), (self.repo / "scripts" / "projects.py").read_bytes())
        self.assertTrue(os.access(self.script, os.X_OK))
        self.assertIn("installed dashboard plugin issue-flow-projects", r.stdout)
        self.assertIn("SUMMARY dashboard-plugin: plugin=installed script=installed registry=left-alone", r.stdout)
        self.assertFalse((self.home / "profiles").exists(), "no profile is created or needed")
        self.assertFalse((self.home / "config.yaml").exists(), "config is not edited")
        self.assertEqual(self.all_calls(), [], "no hermes call is made")

    def test_the_first_action_line_names_the_exact_enable_command(self):
        r = self.run_install("--dashboard-plugin")
        actions = [l for l in r.stdout.splitlines() if l.startswith("ACTION NEEDED")]
        self.assertEqual(len(actions), 2, r.stdout)       # the enable command, then the step in the app
        self.assertTrue(actions[0].endswith(f"HERMES_HOME={self.home} {FAKE} -p default plugins enable issue-flow-projects"),
                        actions[0])
        self.assertIn("restart the dashboard", r.stdout)

    def test_the_printed_command_for_the_web_dashboard_names_the_default_profile(self):
        r = self.run_install("--dashboard-plugin")
        notes = [l for l in r.stdout.splitlines() if l.startswith("NOTE: for the web dashboard")]
        self.assertEqual(notes, [f"NOTE: for the web dashboard instead: restart the dashboard (stop it, run: HERMES_HOME="
                                 f"{self.home} {FAKE} -p default dashboard) and reload the page; the tab is called Projects."])

    def test_second_run_changes_nothing(self):
        self.run_install("--dashboard-plugin")
        before = snapshot(self.home)
        r = self.run_install("--dashboard-plugin")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(snapshot(self.home), before)
        self.assertIn("dashboard plugin issue-flow-projects unchanged", r.stdout)
        self.assertIn("projects.py unchanged", r.stdout)
        self.assertIn("plugin=unchanged script=unchanged", r.stdout)

    def test_plugin_is_replaced_whole_and_stray_files_go(self):
        self.run_install("--dashboard-plugin")
        (self.plugin / "dashboard" / "dist" / "index.js").write_text("// edited\n")
        (self.plugin / "stray.txt").write_text("x")
        (self.plugin / "dashboard" / "extra").mkdir()
        (self.plugin / "dashboard" / "extra" / "f").write_text("x")
        r = self.run_install("--dashboard-plugin")
        self.assertIn("plugin=replaced script=unchanged", r.stdout)
        self.assertEqual(self.tree(self.plugin), self.tree(self.src))

    def test_script_is_replaced_when_it_differs_or_lost_its_exec_bit(self):
        self.run_install("--dashboard-plugin")
        self.script.write_text("old\n")
        r = self.run_install("--dashboard-plugin")
        self.assertIn("plugin=unchanged script=replaced", r.stdout)
        self.assertEqual(self.script.read_bytes(), (self.repo / "scripts" / "projects.py").read_bytes())
        self.script.chmod(0o644)
        r = self.run_install("--dashboard-plugin")
        self.assertIn("script=replaced", r.stdout)
        self.assertTrue(os.access(self.script, os.X_OK))

    def test_bytecode_caches_are_not_copied(self):
        (self.src / "dashboard" / "__pycache__").mkdir()
        (self.src / "dashboard" / "__pycache__" / "plugin_api.cpython-314.pyc").write_bytes(b"x")
        self.run_install("--dashboard-plugin")
        self.assertFalse(list(self.plugin.rglob("__pycache__")))
        self.assertIn("plugin=unchanged", self.run_install("--dashboard-plugin").stdout)

    def test_dry_run_changes_nothing_and_says_so(self):
        r = self.run_install("--dashboard-plugin", "--dry-run")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(list(self.home.rglob("*")), [])
        self.assertIn("[dry-run] installed dashboard plugin", r.stdout)
        self.assertIn("[dry-run] installed projects.py", r.stdout)

    def test_dry_run_with_a_different_install_leaves_it(self):
        self.run_install("--dashboard-plugin")
        (self.plugin / "dashboard" / "dist" / "index.js").write_text("// edited\n")
        self.script.write_text("old\n")
        before = snapshot(self.home)
        r = self.run_install("--dashboard-plugin", "--dry-run")
        self.assertEqual(snapshot(self.home), before)
        self.assertIn("[dry-run] replaced dashboard plugin", r.stdout)
        self.assertIn("[dry-run] replaced projects.py", r.stdout)

    def test_uninstall_removes_both_and_never_touches_the_registry(self):
        self.run_install("--dashboard-plugin")
        self.registry.write_text('{"version": 1, "projects": []}')
        os.utime(self.registry, (1, 1))
        other = self.home / "plugins" / "someone-else"
        other.mkdir()
        (other / "plugin.yaml").write_text("name: someone-else\n")
        r = self.run_install("--dashboard-plugin", "--uninstall")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertFalse(self.plugin.exists())
        self.assertFalse(self.script.exists())
        self.assertEqual(self.registry.read_text(), '{"version": 1, "projects": []}')
        self.assertEqual(self.registry.stat().st_mtime_ns, 1_000_000_000)
        self.assertTrue((other / "plugin.yaml").is_file())
        self.assertIn("plugin=removed script=removed registry=left-alone", r.stdout)
        self.assertNotIn("ACTION NEEDED", r.stdout)
        self.assertEqual(self.all_calls(), [])

    def test_each_uninstall_says_that_the_plugin_stays_in_the_list(self):
        """Contracts 12.90 and 12.94. Hermes disables only a plugin that is there, so the run names no command."""
        self.make_profiles()
        (self.home / "config.yaml").write_text('plugins.enabled: ["issue-flow-projects"]\n')
        line = ("issue-flow-projects stays in the list plugins.enabled of default. It does nothing without its folder. "
                "A later install finds the plugin enabled.")
        for args in (("--dashboard-plugin", "--uninstall"), ("--all", "--uninstall")):
            for dry in (("--dry-run",), ()):
                with self.subTest(args=args, dry=dry):
                    r = self.run_install(*args, *dry)
                    self.assertEqual((r.returncode, r.stderr), (0, ""))
                    lines = r.stdout.splitlines()
                    self.assertEqual([l for l in lines if "plugins.enabled" in l], [line])
                    self.assertTrue(lines[lines.index(line) - 1].startswith("SUMMARY dashboard-plugin: "))

    def test_uninstall_is_idempotent_and_fine_when_nothing_is_installed(self):
        r = self.run_install("--dashboard-plugin", "--uninstall")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn("plugin=absent script=absent", r.stdout)
        self.run_install("--dashboard-plugin")
        self.run_install("--dashboard-plugin", "--uninstall")
        r = self.run_install("--dashboard-plugin", "--uninstall")
        self.assertIn("plugin=absent script=absent", r.stdout)

    def test_dry_run_uninstall_changes_nothing(self):
        self.run_install("--dashboard-plugin")
        before = snapshot(self.home)
        r = self.run_install("--dashboard-plugin", "--uninstall", "--dry-run")
        self.assertEqual(snapshot(self.home), before)
        self.assertIn("[dry-run] remove dashboard plugin", r.stdout)

    def test_the_profile_install_does_not_install_the_plugin_and_its_uninstall_leaves_it(self):
        self.make_profiles()
        self.run_install()
        self.assertFalse((self.home / "plugins").exists())
        self.assertFalse((self.home / "issue-flow").exists())
        self.run_install("--dashboard-plugin")
        r = self.run_install("--uninstall")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertTrue(self.plugin.is_dir())
        self.assertTrue(self.script.is_file())

    def test_a_missing_source_stops_with_a_clear_message_and_installs_nothing(self):
        (self.src / "dashboard" / "plugin_api.py").unlink()
        r = self.run_install("--dashboard-plugin")
        self.assertEqual(r.returncode, 1)
        self.assertIn("missing", r.stderr)
        self.assertFalse(self.plugin.exists())
        shutil.rmtree(self.repo / "plugins")
        r = self.run_install("--dashboard-plugin")
        self.assertEqual(r.returncode, 1)

    def test_help_mentions_the_option(self):
        r = self.run_install("--help")
        self.assertIn("--dashboard-plugin", r.stdout)
        self.assertIn("desktop half", r.stdout)
        self.assertIn(".hermes-package.json", r.stdout)

    # ---- the desktop half (contract section 10.5) -------------------------------------------------
    # Hermes copies <home>/plugins/<id>/desktop/ to <home>/desktop-plugins/<id>/ itself, with a
    # .hermes-package.json marker (hermes_cli/desktop_plugin_halves.py materialize_desktop_half, for a
    # gateway that serves the Webapp; apps/desktop/electron/desktop-plugins-root.ts for the app). The
    # installer therefore ships the half inside the package folder, writes nothing to desktop-plugins/
    # and prints what the operator does in the app.

    @property
    def copy(self):
        return self.home / "desktop-plugins" / "issue-flow-projects"

    def hermes_copy(self):
        """A copy as Hermes writes it (marker included), made by hand for the tests that have no Hermes source."""
        self.copy.mkdir(parents=True)
        (self.copy / "plugin.js").write_bytes((self.src / "desktop" / "plugin.js").read_bytes())
        (self.copy / ".hermes-package.json").write_text(json.dumps(
            {"package": "issue-flow-projects", "source": str(self.plugin / "desktop"), "sourceMtimeMs": 1.0}) + "\n")

    def actions(self, r):
        return [l for l in r.stdout.splitlines() if l.startswith("ACTION NEEDED")]

    def test_the_desktop_half_travels_in_the_package_folder_and_nothing_else_is_written(self):
        r = self.run_install("--dashboard-plugin")
        self.assertEqual(r.returncode, 0, r.stderr + r.stdout)
        self.assertEqual((self.plugin / "desktop" / "plugin.js").read_bytes(),
                         (REAL_PLUGIN / "desktop" / "plugin.js").read_bytes())
        self.assertFalse((self.home / "desktop-plugins").exists(), "Hermes makes that copy, not install.sh")
        self.assertEqual(sorted(p.name for p in self.home.iterdir()), ["issue-flow", "plugins"])
        self.assertIn("desktop=not-copied-yet", r.stdout)
        self.assertIn("Hermes copies it, this script does not", r.stdout)

    def test_the_second_action_line_says_what_to_do_in_the_app(self):
        r = self.run_install("--dashboard-plugin")
        text = self.actions(r)[1]
        for word in ("Capabilities > Plugins", "Rescan", "Desktop", "Agent", "issue-flow-projects", "restart the gateway",
                     "Projects"):
            self.assertIn(word, text)
        self.assertEqual(self.all_calls(), [], "no hermes call, no config edit")
        self.assertFalse((self.home / "config.yaml").exists())

    def test_a_copy_made_by_hermes_is_left_alone_by_install_and_reinstall(self):
        self.hermes_copy()
        before = snapshot(self.home / "desktop-plugins")
        r = self.run_install("--dashboard-plugin")
        self.assertIn("desktop=copied", r.stdout)
        self.assertEqual(len(self.actions(r)), 2)
        (self.src / "desktop" / "plugin.js").write_text((self.src / "desktop" / "plugin.js").read_text() + "\n// edit\n")
        r = self.run_install("--dashboard-plugin")
        self.assertIn("plugin=replaced", r.stdout)
        self.assertEqual(snapshot(self.home / "desktop-plugins"), before)
        r = self.run_install("--dashboard-plugin", "--dry-run")
        self.assertEqual(snapshot(self.home / "desktop-plugins"), before)

    def test_a_hand_installed_plugin_js_is_reported_and_never_touched(self):
        self.copy.mkdir(parents=True)
        (self.copy / "plugin.js").write_text("export default { id: 'issue-flow-projects', register() {} }\n")
        before = snapshot(self.home / "desktop-plugins")
        r = self.run_install("--dashboard-plugin")
        self.assertIn("desktop=hand-installed", r.stdout)
        actions = self.actions(r)
        self.assertEqual(len(actions), 3, r.stdout)
        self.assertIn("Hermes never overwrites it", actions[2])
        self.assertIn(str(self.copy), actions[2])
        self.assertEqual(snapshot(self.home / "desktop-plugins"), before)
        r = self.run_install("--dashboard-plugin", "--uninstall")
        self.assertIn("desktop=hand-installed", r.stdout)
        self.assertIn("is not this package's copy and is left alone", r.stdout)
        self.assertEqual(snapshot(self.home / "desktop-plugins"), before)

    def test_a_damaged_folder_is_named_and_left_for_hermes_to_replace(self):
        self.copy.mkdir(parents=True)
        r = self.run_install("--dashboard-plugin")
        self.assertIn("desktop=damaged", r.stdout)
        self.assertTrue(self.copy.is_dir())

    def test_dry_run_reports_the_desktop_half_and_writes_nothing(self):
        r = self.run_install("--dashboard-plugin", "--dry-run")
        self.assertEqual(list(self.home.rglob("*")), [])
        self.assertIn("[dry-run] desktop half: desktop/plugin.js is in", r.stdout)
        self.assertIn("desktop=not-copied-yet", r.stdout)
        self.assertEqual(len(self.actions(r)), 2)

    def test_uninstall_covers_the_desktop_half_and_leaves_the_copy_for_hermes_to_prune(self):
        self.run_install("--dashboard-plugin")
        self.hermes_copy()
        before = snapshot(self.home / "desktop-plugins")
        r = self.run_install("--dashboard-plugin", "--uninstall", "--dry-run")
        self.assertIn("desktop=copied", r.stdout)
        self.assertTrue((self.plugin / "desktop" / "plugin.js").is_file())
        r = self.run_install("--dashboard-plugin", "--uninstall")
        self.assertFalse(self.plugin.exists(), "the package folder, desktop/ included, is gone")
        self.assertIn("desktop=copied", r.stdout)
        self.assertIn("Hermes' own and is left for Hermes: it drops it at its next scan", r.stdout)
        self.assertEqual(snapshot(self.home / "desktop-plugins"), before)
        self.assertEqual(self.actions(r), [])
        r = self.run_install("--dashboard-plugin", "--uninstall")
        self.assertIn("plugin=absent script=absent", r.stdout)

    def test_a_missing_desktop_source_stops_the_install(self):
        (self.src / "desktop" / "plugin.js").unlink()
        r = self.run_install("--dashboard-plugin")
        self.assertEqual(r.returncode, 1)
        self.assertIn("desktop/plugin.js", r.stderr)
        self.assertFalse(self.plugin.exists())

    def hermes_reconcile(self):
        """Run Hermes' own copy of a package's desktop half (the code a gateway runs when the Webapp's
        loader asks for the desktop-plugins root) on the temporary home. Skips without the Hermes source."""
        source = Path(os.environ.get("ISSUE_FLOW_HERMES_SOURCE") or Path.home() / ".hermes" / "hermes-agent")
        if not (source / "hermes_cli" / "desktop_plugin_halves.py").is_file():
            self.skipTest(f"no Hermes source at {source}: set ISSUE_FLOW_HERMES_SOURCE")
        code = ("import json, sys\nfrom pathlib import Path\n"
                "from hermes_cli.desktop_plugin_halves import reconcile_desktop_halves_report\n"
                "home = Path(sys.argv[1])\n"
                "print(json.dumps(reconcile_desktop_halves_report(home, home / 'desktop-plugins')))\n")
        env = dict(os.environ, PYTHONPATH=str(source), PYTHONDONTWRITEBYTECODE="1", HERMES_HOME=str(self.home))
        r = subprocess.run(["python3", "-B", "-c", code, str(self.home)], capture_output=True, text=True, env=env)
        if r.returncode != 0:
            self.skipTest("the Hermes source cannot be imported here: " + r.stderr.strip().splitlines()[-1][:200])
        return json.loads(r.stdout)

    def test_hermes_own_pass_copies_what_the_installer_leaves_and_prunes_it_after_uninstall(self):
        self.run_install("--dashboard-plugin")
        report = self.hermes_reconcile()
        self.assertEqual(report["refused"], [])
        marker = json.loads((self.copy / ".hermes-package.json").read_text())
        self.assertEqual(marker["package"], "issue-flow-projects")
        self.assertEqual(marker["source"], str(self.plugin / "desktop"))
        self.assertEqual((self.copy / "plugin.js").read_bytes(), (REAL_PLUGIN / "desktop" / "plugin.js").read_bytes())
        before = snapshot(self.home / "desktop-plugins")
        self.assertEqual(self.hermes_reconcile()["refused"], [])
        self.assertEqual(snapshot(self.home / "desktop-plugins"), before, "a second pass finds the copy current")
        r = self.run_install("--dashboard-plugin")
        self.assertIn("desktop=copied", r.stdout)
        self.assertIn("plugin=unchanged", r.stdout)
        self.assertEqual(snapshot(self.home / "desktop-plugins"), before)
        self.run_install("--dashboard-plugin", "--uninstall")
        self.hermes_reconcile()
        self.assertFalse(self.copy.exists(), "Hermes prunes the copy once the package is gone")

    def test_hermes_keeps_a_hand_installed_plugin_js_which_is_why_the_installer_warns(self):
        self.copy.mkdir(parents=True)
        (self.copy / "plugin.js").write_text("// mine\n")
        self.run_install("--dashboard-plugin")
        self.hermes_reconcile()
        self.assertEqual((self.copy / "plugin.js").read_text(), "// mine\n")
        self.assertFalse((self.copy / ".hermes-package.json").exists())

    def test_real_repository_plugin_passes_its_own_layout_checks(self):
        self.run_install("--dashboard-plugin")
        manifest = json.loads((self.plugin / "dashboard" / "manifest.json").read_text())
        self.assertEqual(manifest["name"], "issue-flow-projects")
        for key in ("entry", "css", "api"):
            self.assertTrue((self.plugin / "dashboard" / manifest[key]).is_file(), key)


class FreshInstall(InstallBase):
    def test_fresh_install_layout(self):
        self.make_profiles()
        r = self.run_install()
        self.assertEqual(r.returncode, 0, r.stderr + r.stdout)
        for role, skill in ROLES.items():
            d = self.installed(role)
            self.assertEqual((d / "SKILL.md").read_bytes(), (self.repo / "skills" / skill / "SKILL.md").read_bytes().replace(b"../../references/", b"references/"))
            for ref in SHARED:
                self.assertEqual((d / "references" / ref).read_bytes(), (self.repo / "references" / ref).read_bytes())
            self.assertEqual((self.profile(role) / "SOUL.md").read_bytes(),
                             (self.repo / "profiles" / role / "SOUL.md").read_bytes())
        # the PM skill keeps its own scripts and references
        pm = self.installed("if-pm")
        for rel in ("scripts/cards.py", "scripts/forge.py", "scripts/gitea-ci-watch.sh", "references/batching.md"):
            self.assertTrue((pm / rel).is_file(), rel)
        self.assertEqual((pm / "references/criteria.md").read_bytes(),
                         (self.repo / "skills/issue-flow-pm/references/criteria.md").read_bytes())
        self.assertNotIn("__pycache__", [p.name for p in pm.rglob("*")])
        # the worker gets the CI watcher; the checker does not
        watcher = self.installed("if-worker") / "scripts" / "gitea-ci-watch.sh"
        self.assertEqual(watcher.read_bytes(), (self.repo / "skills/issue-flow-pm/scripts/gitea-ci-watch.sh").read_bytes())
        self.assertTrue(os.access(watcher, os.X_OK))
        # the PM and the worker read tracker text with one script (contract 12.103)
        for role in ("if-pm", "if-worker"):
            self.assertEqual((self.installed(role) / "scripts" / "trusted_text.py").read_bytes(),
                             (self.repo / "skills/issue-flow-pm/scripts/trusted_text.py").read_bytes(), role)
        self.assertEqual(sorted(p.name for p in watcher.parent.iterdir()), ["gitea-ci-watch.sh", "trusted_text.py"])
        for role in ("if-checker", "if-verifier", "if-auditor", "if-explorer", "if-scribe"):
            self.assertFalse((self.installed(role) / "scripts").exists(), role)
        # the guard: the four read-only roles only
        for role in GUARDED:
            guard = self.profile(role) / "hooks" / "readonly-guard.py"
            self.assertEqual(guard.read_bytes(), (self.repo / "hooks" / "readonly-guard.py").read_bytes(), role)
            self.assertTrue(os.access(guard, os.X_OK), role)
        for role in UNGUARDED:
            self.assertFalse((self.profile(role) / "hooks").exists(), role)
        # the PM: the planning guard and its engine (contract 12.6)
        self.assertEqual(sorted(p.name for p in (self.profile(PM) / "hooks").iterdir()),
                         ["planning-guard.py", "readonly-guard.py", READ_GUARD])
        # the planning roles: SOUL.md and the guard, and no skill
        for role in PLANNING:
            self.assertEqual((self.profile(role) / "SOUL.md").read_bytes(),
                             (self.repo / "profiles" / role / "SOUL.md").read_bytes(), role)
            self.assertEqual(list((self.profile(role) / "skills").iterdir()), [], role)

    def test_guard_registered_through_hermes_config_set(self):
        self.make_profiles()
        self.assertEqual(self.run_install().returncode, 0)
        sets = [c for c in self.calls() if " config set " in c]
        self.assertEqual(len(sets), len(GUARDED) + 4, self.calls())   # + the two guards of the PM, the one of the worker and the one of the interviewer
        for role in GUARDED:
            mine = [c for c in sets if c.startswith("HERMES_HOME=%s " % self.profile(role))]
            self.assertEqual(len(mine), 1, (role, sets))
            self.assertIn("hooks.pre_tool_call", mine[0])
            self.assertIn(str(self.profile(role) / "hooks" / "readonly-guard.py"), mine[0])
            self.assertIn('"fail_closed": true', mine[0])
            self.assertIn("terminal|write_file|patch", mine[0])
            self.assertIn("readonly-guard.py", (self.profile(role) / "config.yaml").read_text())
        for role in UNGUARDED:
            self.assertFalse((self.profile(role) / "config.yaml").exists(), role)

    def test_other_pre_tool_call_hooks_are_not_replaced(self):
        self.make_profiles()
        cfg = self.profile("if-checker") / "config.yaml"
        cfg.write_text("hooks:\n  pre_tool_call:\n    - command: other.sh\n")
        r = self.run_install()
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(cfg.read_text(), "hooks:\n  pre_tool_call:\n    - command: other.sh\n")
        # the other guarded roles, which had no hooks of their own, are registered through the CLI
        sets = [c for c in self.calls() if " config set " in c and not c.startswith("HERMES_HOME=%s " % self.profile(PM))]
        self.assertEqual(len(sets), len(GUARDED) + 1, sets)   # GUARDED - if-checker + the interviewer + the worker
        for role in GUARDED:
            self.assertEqual(any("HERMES_HOME=%s " % self.profile(role) in c for c in sets), role != "if-checker")
        self.assertIn("ACTION NEEDED", r.stdout)
        self.assertIn("fail_closed: true", r.stdout)
        self.assertIn("NOT-registered", r.stdout)

    def test_summary_has_one_line_per_profile(self):
        self.make_profiles()
        r = self.run_install()
        lines = [l for l in r.stdout.splitlines() if l.startswith("SUMMARY ")]
        self.assertEqual(len(lines), len(ALL_ROLES), r.stdout)
        for role in ALL_ROLES:
            self.assertEqual(len([l for l in lines if l.startswith("SUMMARY %s:" % role)]), 1)
        self.assertIn("skill=installed", lines[0])
        self.assertIn("guard=planning:installed,registered", lines[0])
        for role in GUARDED:
            self.assertIn("registered", [l for l in lines if role in l][0])
        for role in UNGUARDED:
            self.assertIn("guard=-", [l for l in lines if role in l][0])

    def test_unknown_option_fails(self):
        r = self.run_install("--nope")
        self.assertNotEqual(r.returncode, 0)
        self.assertIn("--nope", r.stderr)

    def test_help(self):
        r = self.run_install("--help")
        self.assertEqual(r.returncode, 0)
        self.assertIn("--create-profiles", r.stdout)

    def test_skill_is_replaced_whole(self):
        self.make_profiles()
        self.assertEqual(self.run_install().returncode, 0)
        stale = self.installed("if-worker") / "stale.md"
        stale.write_text("old")
        (self.installed("if-worker") / "SKILL.md").write_text("tampered")
        r = self.run_install()
        self.assertEqual(r.returncode, 0)
        self.assertFalse(stale.exists())
        self.assertEqual((self.installed("if-worker") / "SKILL.md").read_bytes(),
                         (self.repo / "skills/issue-flow-worker/SKILL.md").read_bytes())
        self.assertIn("replaced skill issue-flow-worker", r.stdout)
        self.assertIn("unchanged", [l for l in r.stdout.splitlines() if "if-pm: skill" in l][0])


class Idempotent(InstallBase):
    def test_second_run_changes_nothing(self):
        self.make_profiles()
        self.assertEqual(self.run_install().returncode, 0)
        before = snapshot(self.home)
        calls_before = self.calls()
        r = self.run_install()
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(snapshot(self.home), before)
        self.assertEqual(self.calls(), calls_before)
        self.assertNotIn("installed skill", r.stdout)
        for l in [l for l in r.stdout.splitlines() if l.startswith("SUMMARY")]:
            self.assertIn("skill=-" if any(l.startswith("SUMMARY %s:" % p) for p in NO_SKILL) else "skill=unchanged", l)
            self.assertIn("soul=unchanged", l)

    def test_second_run_with_create_flag_creates_nothing_more(self):
        self.assertEqual(self.run_install("--create-profiles").returncode, 0)
        n = len(self.calls())
        before = snapshot(self.home)
        r = self.run_install("--create-profiles")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(len(self.calls()), n)
        self.assertEqual(snapshot(self.home), before)


class Profiles(InstallBase):
    def test_missing_profile_stops_and_names_it(self):
        self.make_profiles(["if-worker", "if-checker"])
        before = snapshot(self.home)
        r = self.run_install()
        self.assertNotEqual(r.returncode, 0)
        self.assertIn("if-pm", r.stderr)
        self.assertNotIn("if-worker,", r.stderr)
        self.assertEqual(snapshot(self.home), before)
        self.assertEqual(self.calls(), [])

    def test_all_missing_are_named(self):
        r = self.run_install()
        self.assertNotEqual(r.returncode, 0)
        for role in ALL_ROLES:
            self.assertIn(role, r.stderr)

    def test_create_profiles_creates_only_missing_ones(self):
        self.make_profiles(["if-worker", "if-checker"])
        r = self.run_install("--create-profiles")
        self.assertEqual(r.returncode, 0, r.stderr + r.stdout)
        creates = [c for c in self.calls() if " profile create " in c]
        self.assertEqual(len(creates), 12, creates)  # all but if-worker and if-checker were missing
        for c, role in zip(creates, ("if-pm", "if-verifier", "if-auditor", "if-explorer", "if-scribe") + PLANNING + (INTERVIEWER, ARCHITECT2, CHALLENGER)):
            self.assertIn("profile create %s " % role, c)
        for c in creates:
            self.assertIn("--no-alias", c)
            self.assertIn("--description", c)
        self.assertTrue((self.installed("if-pm") / "SKILL.md").is_file())
        self.assertTrue((self.profile("if-pm") / "SOUL.md").is_file())
        self.assertIn("profile=created", [l for l in r.stdout.splitlines() if l.startswith("SUMMARY if-pm")][0])

    def test_create_profiles_when_none_exist(self):
        r = self.run_install("--create-profiles")
        self.assertEqual(r.returncode, 0, r.stderr + r.stdout)
        creates = [c.split(" profile create ")[1].split()[0] for c in self.calls() if " profile create " in c]
        self.assertEqual(sorted(creates), sorted(ALL_ROLES))
        for role in ROLES:
            self.assertTrue((self.installed(role) / "SKILL.md").is_file())
        for role in PLANNING:
            self.assertTrue((self.profile(role) / "SOUL.md").is_file(), role)

    def test_create_failure_is_reported(self):
        r = self.run_install("--create-profiles", env={"FAKE_CREATE_FAIL": "1"})
        self.assertNotEqual(r.returncode, 0)
        self.assertIn("profile create", r.stderr)

    def test_hermes_home_default_is_dot_hermes(self):
        """Without HERMES_HOME the target is ~/.hermes: checked with --dry-run and a fake HOME only."""
        fake_home = self.tmp / "home"
        (fake_home / ".hermes" / "profiles").mkdir(parents=True)
        env = dict(self.env, HOME=str(fake_home))
        env.pop("HERMES_HOME")
        r = subprocess.run([str(self.install), "--dry-run"], capture_output=True, text=True, env=env, cwd=str(self.tmp))
        self.assertNotEqual(r.returncode, 0)
        self.assertIn(str(fake_home / ".hermes" / "profiles"), r.stderr)


class Soul(InstallBase):
    def test_existing_different_soul_is_kept(self):
        self.make_profiles()
        soul = self.profile("if-worker") / "SOUL.md"
        soul.write_text("my own soul\n")
        r = self.run_install()
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(soul.read_text(), "my own soul\n")
        self.assertIn("SOUL.md kept", r.stdout)
        self.assertIn("if-worker", [l for l in r.stdout.splitlines() if "SOUL.md kept" in l][0])
        self.assertTrue((self.installed("if-worker") / "SKILL.md").is_file())  # the run continued
        self.assertIn("soul=kept", [l for l in r.stdout.splitlines() if l.startswith("SUMMARY if-worker")][0])
        # and a second run reports it again and still exits 0
        self.assertEqual(self.run_install().returncode, 0)
        self.assertEqual(soul.read_text(), "my own soul\n")

    def test_force_soul_overwrites(self):
        self.make_profiles()
        soul = self.profile("if-worker") / "SOUL.md"
        soul.write_text("my own soul\n")
        r = self.run_install("--force-soul")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(soul.read_bytes(), (self.repo / "profiles/if-worker/SOUL.md").read_bytes())
        self.assertIn("overwritten", r.stdout)

    def test_empty_or_blank_soul_is_replaced_without_force(self):
        self.make_profiles()
        (self.profile("if-pm") / "SOUL.md").write_text("")
        (self.profile("if-worker") / "SOUL.md").write_text("  \n\n")
        r = self.run_install()
        self.assertEqual(r.returncode, 0, r.stderr)
        for role in ("if-pm", "if-worker"):
            self.assertEqual((self.profile(role) / "SOUL.md").read_bytes(),
                             (self.repo / "profiles" / role / "SOUL.md").read_bytes())

    def test_identical_soul_is_unchanged(self):
        self.make_profiles()
        shutil.copy(self.repo / "profiles/if-pm/SOUL.md", self.profile("if-pm") / "SOUL.md")
        before = (self.profile("if-pm") / "SOUL.md").stat().st_mtime_ns
        r = self.run_install()
        self.assertIn("soul=unchanged", [l for l in r.stdout.splitlines() if l.startswith("SUMMARY if-pm")][0])
        self.assertEqual((self.profile("if-pm") / "SOUL.md").stat().st_mtime_ns, before)


class DryRun(InstallBase):
    def test_dry_run_changes_nothing_with_existing_profiles(self):
        self.make_profiles()
        (self.profile("if-worker") / "SOUL.md").write_text("mine\n")
        before = snapshot(self.home)
        r = self.run_install("--dry-run", "--force-soul")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(snapshot(self.home), before)
        self.assertEqual(self.calls(), [])
        for role, skill in ROLES.items():
            self.assertIn("[dry-run] %s: installed skill %s" % (role, skill), r.stdout)
        self.assertIn("[dry-run] if-worker: overwritten SOUL.md", r.stdout)
        for role in GUARDED:
            self.assertIn("[dry-run] %s: register guard" % role, r.stdout)

    def test_dry_run_with_create_profiles_creates_nothing(self):
        r = self.run_install("--dry-run", "--create-profiles")
        self.assertEqual(r.returncode, 0, r.stderr + r.stdout)
        self.assertEqual(list(self.home.rglob("*")), [])
        self.assertEqual(self.calls(), [])
        for role in ALL_ROLES:
            self.assertIn("[dry-run] %s: create profile: %s profile create %s" % (role, FAKE, role), r.stdout)

    def test_dry_run_without_create_flag_still_stops_on_missing(self):
        r = self.run_install("--dry-run")
        self.assertNotEqual(r.returncode, 0)
        self.assertIn("if-pm", r.stderr)

    def test_dry_run_uninstall_changes_nothing(self):
        self.make_profiles()
        self.run_install()
        before = snapshot(self.home)
        r = self.run_install("--uninstall", "--dry-run")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(snapshot(self.home), before)
        self.assertIn("[dry-run] if-pm: remove skill", r.stdout)


class Uninstall(InstallBase):
    def test_uninstall_removes_skills_and_guard_keeps_soul_and_profiles(self):
        self.make_profiles()
        self.assertEqual(self.run_install().returncode, 0)
        r = self.run_install("--uninstall")
        self.assertEqual(r.returncode, 0, r.stderr)
        for role in ALL_ROLES:
            for skill in ROLE_SKILLS.get(role, []):
                self.assertFalse(self.installed(role, skill).exists(), (role, skill))
            self.assertTrue(self.profile(role).is_dir())
            self.assertTrue((self.profile(role) / "SOUL.md").is_file())
        self.assertFalse((self.profile("if-checker") / "hooks" / "readonly-guard.py").exists())
        self.assertIn("ACTION NEEDED", r.stdout)  # the config entry is the operator's to remove
        self.assertEqual(len([l for l in r.stdout.splitlines() if l.startswith("SUMMARY ")]), len(ALL_ROLES))

    def test_uninstall_is_idempotent_and_leaves_other_skills(self):
        self.make_profiles()
        other = self.profile("if-pm") / "skills" / "other" / "SKILL.md"
        other.parent.mkdir(parents=True)
        other.write_text("keep")
        self.run_install()
        self.assertEqual(self.run_install("--uninstall").returncode, 0)
        before = snapshot(self.home)
        r = self.run_install("--uninstall")
        self.assertEqual(r.returncode, 0)
        self.assertEqual(snapshot(self.home), before)
        self.assertEqual(other.read_text(), "keep")

    def test_uninstall_with_no_profiles_is_fine(self):
        r = self.run_install("--uninstall")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(list(self.home.rglob("*")), [])


class AllRoles(InstallBase):
    def test_eleven_roles_installed_with_the_guard_on_eight(self):
        self.make_profiles()
        r = self.run_install()
        self.assertEqual(r.returncode, 0, r.stderr + r.stdout)
        self.assertEqual(sorted(ROLES), ["if-auditor", "if-checker", "if-explorer", "if-pm", "if-scribe",
                                         "if-verifier", "if-worker"])
        for role, skill in ROLES.items():
            self.assertEqual((self.installed(role) / "SKILL.md").read_bytes(),
                             (self.repo / "skills" / skill / "SKILL.md").read_bytes().replace(b"../../references/", b"references/"), role)
            self.assertEqual((self.profile(role) / "SOUL.md").read_bytes(),
                             (self.repo / "profiles" / role / "SOUL.md").read_bytes(), role)
            for ref in SHARED:
                self.assertTrue((self.installed(role) / "references" / ref).is_file(), (role, ref))
            self.assertEqual((self.profile(role) / "hooks" / "readonly-guard.py").exists(), role in GUARDED or role == PM, role)
        self.assertEqual((self.profile("if-verifier") / "SOUL.md").read_text(), PLACEHOLDER_SOUL)
        self.assertEqual(sorted(p.name for p in (self.home / "profiles").iterdir()), sorted(ALL_ROLES))
        lines = {l.split(":")[0].split()[1]: l for l in r.stdout.splitlines() if l.startswith("SUMMARY ")}
        self.assertEqual(sorted(lines), sorted(ALL_ROLES))
        for role in PLANNING:
            self.assertEqual((self.profile(role) / "SOUL.md").read_bytes(),
                             (self.repo / "profiles" / role / "SOUL.md").read_bytes(), role)
            self.assertTrue((self.profile(role) / "hooks" / "readonly-guard.py").is_file(), role)
        self.assertIn("guard=installed,registered", lines["if-verifier"])
        self.assertIn("guard=installed,registered", lines["if-checker"])

    def test_registration_is_per_profile(self):
        self.make_profiles()
        self.run_install()
        for role in GUARDED:
            cfg = (self.profile(role) / "config.yaml").read_text()
            self.assertIn(str(self.profile(role) / "hooks" / "readonly-guard.py"), cfg)
            self.assertNotIn(str(self.profile("if-pm")), cfg)

    def test_second_run_registers_nothing_twice(self):
        self.make_profiles()
        self.run_install()
        n = len(self.calls())
        r = self.run_install()
        self.assertEqual(len(self.calls()), n)
        self.assertIn("guard=unchanged,registered", [l for l in r.stdout.splitlines()
                                                      if l.startswith("SUMMARY if-verifier")][0])

    def test_uninstall_removes_both_guards(self):
        self.make_profiles()
        self.run_install()
        r = self.run_install("--uninstall")
        self.assertEqual(r.returncode, 0, r.stderr)
        for role in GUARDED:
            self.assertFalse((self.profile(role) / "hooks" / "readonly-guard.py").exists(), role)
            if role in ROLES:
                self.assertFalse(self.installed(role).exists(), role)
            self.assertTrue((self.profile(role) / "SOUL.md").is_file(), role)
            self.assertIn("ACTION NEEDED: remove the readonly-guard entry", "\n".join(
                l for l in r.stdout.splitlines() if l.startswith(role + ":")))
            self.assertIn("guard=removed,config-entry-remains",
                          [l for l in r.stdout.splitlines() if l.startswith("SUMMARY %s:" % role)][0])
        for role in UNGUARDED:
            self.assertIn("guard=-", [l for l in r.stdout.splitlines() if l.startswith("SUMMARY %s:" % role)][0])
        # idempotent
        before = snapshot(self.home)
        self.assertEqual(self.run_install("--uninstall").returncode, 0)
        self.assertEqual(snapshot(self.home), before)

    def test_missing_verifier_sources_fail_clearly(self):
        self.make_profiles()
        for rel in ("skills/issue-flow-verifier/SKILL.md", "profiles/if-verifier/SOUL.md"):
            with self.subTest(missing=rel):
                src = self.repo / rel
                saved = src.read_bytes()
                src.unlink()
                try:
                    before = snapshot(self.home)
                    r = self.run_install()
                    self.assertNotEqual(r.returncode, 0)
                    self.assertIn("missing %s" % src, r.stderr)
                    self.assertEqual(snapshot(self.home), before)
                    self.assertEqual(self.calls(), [])
                finally:
                    src.write_bytes(saved)

    def test_real_repository_sources_are_not_used(self):
        """The fixture is a copy: the test never writes to or relies on the real verifier files."""
        self.assertNotEqual(self.repo, ROOT)
        self.assertEqual((self.repo / "skills/issue-flow-verifier/SKILL.md").read_text(), PLACEHOLDER_SKILL)


class SkillReferences(InstallBase):
    """Each installed skill must hold every file its SKILL.md points at, in every profile."""

    HSD = re.compile(r"\$\{HERMES_SKILL_DIR\}/([A-Za-z0-9_./-]*)([<A-Za-z0-9_]?)")
    LINK = re.compile(r"\]\(([^)\s#]+)(?:#[^)]*)?\)")
    # skills whose text names at least one ${HERMES_SKILL_DIR}/ path; a count of zero means the
    # regular expression or the skill changed
    NEEDS_HSD = ("issue-flow-pm", "issue-flow-worker", "spec-to-issues", "project-planner", "project-review")

    def setUp(self):
        super().setUp()
        self.make_profiles()
        self.assertEqual(self.run_install().returncode, 0)

    def installed_skills(self):
        for role in ROLES:
            for skill in ROLE_SKILLS[role]:
                yield role, skill, self.installed(role, skill)

    def test_hermes_skill_dir_references_exist(self):
        """Every ${HERMES_SKILL_DIR}/<path> of every installed skill is a file after install."""
        counts = {}
        for role, skill, d in self.installed_skills():
            text = (d / "SKILL.md").read_text()
            for m in self.HSD.finditer(text):
                rel, nxt = m.group(1).rstrip(".,"), m.group(2)
                if nxt == "<" or not rel or rel.endswith("/"):
                    continue  # a placeholder such as scripts/<name>
                counts[skill] = counts.get(skill, 0) + 1
                with self.subTest(role=role, skill=skill, ref=rel):
                    self.assertTrue((d / rel).resolve().is_file(),
                                    "%s references ${HERMES_SKILL_DIR}/%s, not installed" % (skill, rel))
        for skill in self.NEEDS_HSD:
            self.assertGreaterEqual(counts.get(skill, 0), 1, skill)

    def test_relative_links_resolve_in_the_installed_layout(self):
        """A relative link must resolve in the installed layout. Two forms are mapped, not resolved:
        `../../references/<name>` is the repository layout (the skills tell the reader to use
        ${HERMES_SKILL_DIR}/references/<name>), checked against the skill's own references/; a
        `../<skill>/...` link to a skill that is not installed in the same profile is skipped."""
        for role, skill, d in self.installed_skills():
            text = (d / "SKILL.md").read_text()
            for m in self.LINK.finditer(text):
                target = m.group(1)
                if re.match(r"^[a-z]+:", target) or target.startswith("/") or "<" in target:
                    continue
                if target.startswith("../../references/"):
                    path = d / "references" / target[len("../../references/"):]
                elif target.startswith("../"):
                    sibling = target.split("/")[1]
                    if sibling not in ROLE_SKILLS[role]:
                        continue  # a skill installed in another profile
                    path = (d / target).resolve()
                else:
                    path = (d / target).resolve()
                with self.subTest(role=role, skill=skill, link=target):
                    self.assertTrue(path.exists(), "%s links to %s" % (skill, target))

    def test_sibling_skill_paths_use_skills_of_the_same_profile(self):
        """`${HERMES_SKILL_DIR}/../<skill>/...` and `../<skill>/...` links name a skill installed
        next to this one, or a skill that no profile installs is an error."""
        installed_somewhere = {s for ss in ROLE_SKILLS.values() for s in ss}
        pat = re.compile(r"(?:\$\{HERMES_SKILL_DIR\}/|\]\()\.\./([A-Za-z0-9_-]+)/")
        for role, skill, d in self.installed_skills():
            for m in pat.finditer((d / "SKILL.md").read_text()):
                with self.subTest(role=role, skill=skill, sibling=m.group(1)):
                    self.assertIn(m.group(1), installed_somewhere)

    def test_every_shared_reference_is_present_in_each_skill(self):
        for role, skill, d in self.installed_skills():
            for ref in SHARED:
                self.assertEqual((d / "references" / ref).read_bytes(),
                                 (self.repo / "references" / ref).read_bytes(), (role, skill, ref))

    def test_worker_runbook_script_is_installed_and_executable(self):
        text = (self.installed("if-worker") / "SKILL.md").read_text()
        self.assertIn("${HERMES_SKILL_DIR}/scripts/gitea-ci-watch.sh", text)
        self.assertTrue(os.access(self.installed("if-worker") / "scripts" / "gitea-ci-watch.sh", os.X_OK))



RO_OFF = "memory clarify cronjob computer_use image_gen tts video video_gen x_search stt connections session_search"


class Toolsets(InstallBase):
    def tool_calls(self):
        out = {}
        for c in self.calls():
            m = re.match(r"HERMES_HOME=(\S+) (tools .*)$", c)
            if m:
                out.setdefault(Path(m.group(1)).name, []).append(m.group(2))
        return out

    def test_exact_calls_per_role_on_a_fresh_install(self):
        self.make_profiles()
        r = self.run_install()
        self.assertEqual(r.returncode, 0, r.stderr)
        got = self.tool_calls()
        # fresh profile: video, video_gen, x_search and stt are already off, so calls name only the rest
        self.assertEqual(got["if-pm"], ["tools disable --platform cli computer_use image_gen tts",
                                        "tools enable --platform cli kanban"])
        self.assertEqual(got["if-worker"], [
            "tools disable --platform cli memory clarify cronjob computer_use image_gen tts connections session_search"])
        self.assertEqual(got["if-checker"], [
            "tools disable --platform cli memory clarify cronjob computer_use image_gen tts connections "
            "session_search delegation code_execution browser"])
        self.assertEqual(got["if-verifier"], [
            "tools disable --platform cli memory clarify cronjob computer_use image_gen tts connections "
            "session_search delegation code_execution"])
        # auditor: as the checker, and web off
        self.assertEqual(got["if-auditor"], [
            "tools disable --platform cli memory clarify cronjob computer_use image_gen tts connections "
            "session_search delegation code_execution browser web"])
        # explorer: as the verifier (browser stays on, which is its default here)
        self.assertEqual(got["if-explorer"], got["if-verifier"])
        # scribe: as the worker, and delegation, browser, web, code_execution off
        self.assertEqual(got["if-scribe"], [
            "tools disable --platform cli memory clarify cronjob computer_use image_gen tts connections "
            "session_search delegation browser web code_execution"])
        # planning roles: exactly the toolsets of the checker, nothing enabled, web left as it is
        for role in PLANNING:
            self.assertEqual(got[role], got["if-checker"], role)

    def test_state_after_install_matches_policy(self):
        self.make_profiles()
        self.assertEqual(self.run_install().returncode, 0)
        for role, off in (("if-worker", RO_OFF.split()),
                          ("if-checker", RO_OFF.split() + ["delegation", "code_execution", "browser"]),
                          ("if-verifier", RO_OFF.split() + ["delegation", "code_execution"]),
                          ("if-auditor", RO_OFF.split() + ["delegation", "code_execution", "browser", "web"]),
                          ("if-explorer", RO_OFF.split() + ["delegation", "code_execution"]),
                          ("if-scribe", RO_OFF.split() + ["delegation", "browser", "web", "code_execution"]),
                          *((r, RO_OFF.split() + ["delegation", "code_execution", "browser"]) for r in PLANNING),
                          ("if-pm", "computer_use image_gen tts video video_gen x_search stt".split())):
            st = self.tool_state(role)
            for n in off:
                self.assertEqual(st[n], "disabled", (role, n))
        keep = {"if-worker": "web browser terminal file code_execution vision skills todo delegation",
                "if-checker": "web terminal file vision skills todo",
                "if-verifier": "web browser terminal file vision skills todo",
                "if-auditor": "terminal file vision skills todo",
                "if-explorer": "web browser terminal file vision skills todo",
                "if-scribe": "terminal file vision skills todo",
                **{r: "web terminal file vision skills todo" for r in PLANNING},
                "if-pm": "web browser terminal file code_execution vision skills todo kanban memory "
                         "session_search connections clarify delegation cronjob"}
        for role, names in keep.items():
            for n in names.split():
                self.assertEqual(self.tool_state(role)[n], "enabled", (role, n))

    def test_every_call_is_addressed_to_the_profile_and_uses_the_cli_platform(self):
        self.make_profiles()
        self.assertEqual(self.run_install().returncode, 0)
        for c in self.calls():
            if " tools " in c:
                role = c.split(" ")[0].split("/")[-1]
                self.assertIn(role, ALL_ROLES)
                self.assertIn("--platform cli", c)
                self.assertTrue(c.startswith(f"HERMES_HOME={self.profile(role)} "), c)

    def test_second_run_makes_no_tools_change(self):
        self.make_profiles()
        self.assertEqual(self.run_install().returncode, 0)
        n = len(self.tool_calls()["if-pm"]) + len(self.tool_calls()["if-checker"])
        before = {r: self.tool_state(r) for r in ALL_ROLES}
        r = self.run_install()
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(len(self.tool_calls()["if-pm"]) + len(self.tool_calls()["if-checker"]), n)
        self.assertEqual({x: self.tool_state(x) for x in ALL_ROLES}, before)
        for l in [l for l in r.stdout.splitlines() if l.startswith("SUMMARY")]:
            self.assertIn("tools=unchanged", l)

    def test_only_wrong_toolsets_are_changed(self):
        self.make_profiles()
        self.assertEqual(self.run_install().returncode, 0)
        self.log.unlink()
        # someone turns memory back on for the worker and browser off for the verifier
        subprocess.run([str(FAKE), "tools", "enable", "memory"], env=dict(self.env, HERMES_HOME=str(self.profile("if-worker"))), check=True)
        subprocess.run([str(FAKE), "tools", "disable", "browser"], env=dict(self.env, HERMES_HOME=str(self.profile("if-verifier"))), check=True)
        self.log.unlink()
        r = self.run_install()
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(self.tool_calls(), {"if-worker": ["tools disable --platform cli memory"],
                                             "if-verifier": ["tools enable --platform cli browser"]})
        self.assertEqual(self.tool_state("if-worker")["memory"], "disabled")
        self.assertEqual(self.tool_state("if-verifier")["browser"], "enabled")

    def test_summary_lines_carry_tools(self):
        self.make_profiles()
        r = self.run_install()
        lines = [l for l in r.stdout.splitlines() if l.startswith("SUMMARY")]
        self.assertEqual(len(lines), len(ALL_ROLES))
        for l in lines:
            self.assertIn("tools=set", l)
        r = self.run_install("--dry-run")
        for l in [l for l in r.stdout.splitlines() if l.startswith("SUMMARY")]:
            self.assertIn("tools=would-set", l)

    def test_one_report_line_per_profile(self):
        self.make_profiles()
        r = self.run_install()
        for role in ALL_ROLES:
            self.assertEqual(len([l for l in r.stdout.splitlines() if l.startswith(f"{role}: toolsets")]), 1)

    def test_dry_run_calls_hermes_only_to_look_at_the_plugins(self):
        self.make_profiles()
        r = self.run_install("--dry-run")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(self.other_calls(), [])
        self.assertIn("if-checker: set toolsets", r.stdout)
        self.assertFalse((self.profile("if-checker") / "fake-tools").exists())

    def test_uninstall_makes_no_tools_call(self):
        self.make_profiles()
        self.assertEqual(self.run_install().returncode, 0)
        state = {r: self.tool_state(r) for r in ALL_ROLES}
        self.log.unlink()
        r = self.run_install("--uninstall")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual([c for c in self.all_calls() if " tools " in c], [])
        self.assertEqual({x: self.tool_state(x) for x in ALL_ROLES}, state)
        for l in [l for l in r.stdout.splitlines() if l.startswith("SUMMARY")]:
            self.assertIn("tools=left-alone", l)

    def test_failing_tools_command_is_reported(self):
        self.make_profiles()
        r = self.run_install(env={"FAKE_TOOLS_FAIL": "1"})
        self.assertEqual(r.returncode, 0, r.stderr)
        for l in [l for l in r.stdout.splitlines() if l.startswith("SUMMARY")]:
            self.assertIn("tools=FAILED", l)

    def test_created_profile_gets_toolsets(self):
        r = self.run_install("--create-profiles")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(self.tool_state("if-checker")["browser"], "disabled")
        self.assertEqual(self.tool_state("if-pm")["kanban"], "enabled")


class SevenSkills(InstallBase):
    def test_pm_has_seven_skills_side_by_side_each_with_the_shared_references(self):
        self.make_profiles()
        r = self.run_install()
        self.assertEqual(r.returncode, 0, r.stderr + r.stdout)
        self.assertEqual(sorted(p.name for p in (self.profile("if-pm") / "skills").iterdir()), sorted(PM_SKILLS))
        for skill in PM_SKILLS:
            d = self.installed("if-pm", skill)
            self.assertEqual((d / "SKILL.md").read_bytes(), (self.repo / "skills" / skill / "SKILL.md").read_bytes().replace(b"../../references/", b"references/"))
            for ref in SHARED:
                self.assertEqual((d / "references" / ref).read_bytes(),
                                 (self.repo / "references" / ref).read_bytes(), (skill, ref))
            self.assertNotIn("__pycache__", [p.name for p in d.rglob("*")])
        # own files of a skill survive next to the shared ones; the PM scripts are a sibling path
        for rel in ("project-planner/references/spec-format.md", "project-planner/scripts/render-spec.py",
                    "repo-mirror/scripts/mirror_filter.py", "issue-flow-pm/scripts/cards.py"):
            self.assertTrue((self.profile("if-pm") / "skills" / rel).is_file(), rel)
        self.assertTrue((self.installed("if-pm", "spec-to-issues") / ".." / "issue-flow-pm" / "scripts" / "forge.py").is_file())
        # no other role gets the extra skills
        for role in SKILL_CARD_ROLES:
            self.assertEqual([p.name for p in (self.profile(role) / "skills").iterdir()], [ROLES[role]], role)
        for role in PLANNING:
            self.assertEqual(list((self.profile(role) / "skills").iterdir()), [], role)

    def test_both_planning_skills_run_the_installed_plan_state_script(self):
        """Contract 12.37: each skill runs the script by the path that its own SKILL.md gives."""
        self.make_profiles()
        self.assertEqual(self.run_install().returncode, 0)
        for skill, rel in (("project-planner", "scripts/plan-state.py"),
                           ("project-inherit", "../project-planner/scripts/plan-state.py")):
            d = self.installed("if-pm", skill)
            self.assertIn("python3 ${HERMES_SKILL_DIR}/%s resume" % rel, (d / "SKILL.md").read_text())
            clone = self.tmp / ("clone-" + skill)
            clone.mkdir()
            r = subprocess.run(["python3", "-B", "%s/%s" % (d, rel), "set", "--stage", "survey", "--skill", skill],
                               capture_output=True, text=True, cwd=str(clone))
            self.assertEqual((r.returncode, r.stderr), (0, ""))
            self.assertEqual(json.loads((clone / "docs" / "specs" / "planning.json").read_text())["skill"], skill)

    def test_a_missing_plan_state_script_stops_the_install(self):
        self.make_profiles()
        (self.repo / "skills" / "project-planner" / "scripts" / "plan-state.py").unlink()
        before = snapshot(self.home)
        r = self.run_install()
        self.assertEqual((r.returncode, r.stderr), (1, "install.sh: missing plan-state.py\n"))
        self.assertEqual(snapshot(self.home), before)

    def test_a_different_file_in_a_skills_references_is_an_error(self):
        self.make_profiles()
        clash = self.repo / "skills" / "spec-update" / "references"
        clash.mkdir()
        (clash / "forge.md").write_text("not the shared file\n")
        before = snapshot(self.home)
        r = self.run_install()
        self.assertNotEqual(r.returncode, 0)
        self.assertIn("spec-update already has a different references/forge.md", r.stderr)
        # an identical file is fine
        shutil.copy(self.repo / "references" / "forge.md", clash / "forge.md")
        self.assertEqual(self.run_install().returncode, 0)

    def test_pm_skills_are_replaced_whole_and_unchanged_trees_make_no_change(self):
        self.make_profiles()
        self.assertEqual(self.run_install().returncode, 0)
        stale = self.installed("if-pm", "project-review") / "stale.md"
        stale.write_text("old")
        (self.installed("if-pm", "repo-mirror") / "SKILL.md").write_text("tampered")
        r = self.run_install()
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertFalse(stale.exists())
        self.assertIn("replaced skill project-review", r.stdout)
        self.assertIn("replaced skill repo-mirror", r.stdout)
        for skill in ("issue-flow-pm", "spec-to-issues", "spec-update", "project-planner", "project-inherit"):
            self.assertIn("if-pm: skill %s unchanged" % skill, r.stdout)
        before = snapshot(self.home)
        r = self.run_install()
        self.assertEqual(snapshot(self.home), before)
        self.assertNotIn("replaced", r.stdout)
        self.assertNotIn("installed skill", r.stdout)

    def test_summary_names_all_seven_skills_on_one_line(self):
        self.make_profiles()
        r = self.run_install()
        line = [l for l in r.stdout.splitlines() if l.startswith("SUMMARY if-pm:")]
        self.assertEqual(len(line), 1, r.stdout)
        self.assertIn("skill=installed", line[0])
        self.assertIn("skills=" + ",".join(PM_SKILLS), line[0])
        r = self.run_install()
        line = [l for l in r.stdout.splitlines() if l.startswith("SUMMARY if-pm:")][0]
        self.assertIn("skill=unchanged", line)

    def test_uninstall_removes_all_seven_and_leaves_foreign_skills(self):
        self.make_profiles()
        other = self.profile("if-pm") / "skills" / "mine" / "SKILL.md"
        other.parent.mkdir(parents=True)
        other.write_text("keep")
        self.run_install()
        r = self.run_install("--uninstall")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual([p.name for p in (self.profile("if-pm") / "skills").iterdir()], ["mine"])
        line = [l for l in r.stdout.splitlines() if l.startswith("SUMMARY if-pm:")][0]
        self.assertIn("removed=7/7", line)
        self.assertIn("skills=" + ",".join(PM_SKILLS), line)
        for role in ALL_ROLES:
            self.assertEqual(len([l for l in r.stdout.splitlines() if l.startswith("SUMMARY %s:" % role)]), 1)
        r = self.run_install("--uninstall")
        self.assertIn("removed=0/7", [l for l in r.stdout.splitlines() if l.startswith("SUMMARY if-pm:")][0])

    def test_dry_run_reports_all_seven_and_changes_nothing(self):
        self.make_profiles()
        before = snapshot(self.home)
        r = self.run_install("--dry-run")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(snapshot(self.home), before)
        self.assertEqual(self.other_calls(), [])
        for skill in PM_SKILLS:
            self.assertIn("[dry-run] if-pm: installed skill %s" % skill, r.stdout)


class NewRoles(InstallBase):
    def test_three_new_roles_get_skill_soul_and_references(self):
        self.make_profiles()
        r = self.run_install()
        self.assertEqual(r.returncode, 0, r.stderr + r.stdout)
        for role in NEW_ROLES:
            d = self.installed(role)
            self.assertEqual((d / "SKILL.md").read_bytes(), (self.repo / "skills" / ROLES[role] / "SKILL.md").read_bytes())
            self.assertEqual((self.profile(role) / "SOUL.md").read_bytes(),
                             (self.repo / "profiles" / role / "SOUL.md").read_bytes())
            for ref in SHARED:
                self.assertTrue((d / "references" / ref).is_file(), (role, ref))

    def test_create_profiles_creates_the_three_new_roles(self):
        r = self.run_install("--create-profiles")
        self.assertEqual(r.returncode, 0, r.stderr + r.stdout)
        creates = [c.split(" profile create ")[1].split()[0] for c in self.calls() if " profile create " in c]
        self.assertEqual(creates, list(ALL_ROLES))
        for role in NEW_ROLES:
            self.assertTrue((self.installed(role) / "SKILL.md").is_file(), role)
            self.assertTrue((self.profile(role) / "SOUL.md").is_file(), role)
            self.assertIn("profile=created", [l for l in r.stdout.splitlines() if l.startswith("SUMMARY %s:" % role)][0])

    def test_guard_is_on_exactly_eight_profiles(self):
        self.make_profiles()
        r = self.run_install()
        self.assertEqual(r.returncode, 0, r.stderr)
        have = sorted(role for role in ALL_ROLES if (self.profile(role) / "hooks" / "readonly-guard.py").exists()
                      and role not in (PM, INTERVIEWER))     # those two have the file as the planning guard's engine
        self.assertEqual(have, sorted(["if-checker", "if-verifier", "if-auditor", "if-explorer", *PLANNING, ARCHITECT2, CHALLENGER]))
        sets = [c for c in self.calls() if " config set " in c and "readonly-guard.py" in c]
        self.assertEqual(sorted(Path(c.split()[0].split("=", 1)[1]).name for c in sets), have)
        for role in ("if-scribe",):
            self.assertFalse((self.profile(role) / "config.yaml").exists(), role)

    def test_uninstall_removes_all_eight_guards_and_every_skill(self):
        self.make_profiles()
        self.run_install()
        r = self.run_install("--uninstall")
        self.assertEqual(r.returncode, 0, r.stderr)
        for role in GUARDED:
            self.assertFalse((self.profile(role) / "hooks" / "readonly-guard.py").exists(), role)
            self.assertIn("guard=removed,config-entry-remains",
                          [l for l in r.stdout.splitlines() if l.startswith("SUMMARY %s:" % role)][0])
        for role in ALL_ROLES:
            for skill in ROLE_SKILLS.get(role, []):
                self.assertFalse(self.installed(role, skill).exists(), (role, skill))
            self.assertTrue((self.profile(role) / "SOUL.md").is_file())

    def test_hint_covers_all_eight_guarded_profiles(self):
        self.make_profiles()
        r = self.run_install()
        for role in GUARDED:
            for cmd in ("config set hooks_auto_accept true", "hooks doctor"):
                self.assertIn("HERMES_HOME=%s %s %s" % (self.profile(role), FAKE, cmd), r.stdout, (role, cmd))
        for role in UNGUARDED:
            self.assertNotIn("HERMES_HOME=%s %s config set hooks_auto_accept" % (self.profile(role), FAKE), r.stdout)

    def test_second_run_is_idempotent_for_all_eleven_roles(self):
        self.make_profiles()
        self.assertEqual(self.run_install().returncode, 0)
        before = snapshot(self.home)
        n = len(self.other_calls())
        r = self.run_install()
        self.assertEqual(snapshot(self.home), before)
        self.assertEqual(self.calls(), [c for c in self.other_calls()[:n] if " tools list" not in c])
        for l in [l for l in r.stdout.splitlines() if l.startswith("SUMMARY")]:
            if not any(l.startswith("SUMMARY %s:" % p) for p in NO_SKILL):
                self.assertIn("skill=unchanged", l)
            self.assertIn("tools=unchanged", l)


class ModelStep(InstallBase):
    """A profile created by this run gets a model; a profile that already existed never does."""

    def model_calls(self):
        return [c for c in self.calls() if " config set model " in c]

    def test_model_is_set_on_created_card_roles_when_the_variable_is_set(self):
        r = self.run_install("--create-profiles", env={"ISSUE_FLOW_MODEL_STANDARD": "standard-model-x"})
        self.assertEqual(r.returncode, 0, r.stderr + r.stdout)
        calls = self.model_calls()
        self.assertEqual(len(calls), len(CARD_ROLES), calls)
        for role in CARD_ROLES:
            mine = [c for c in calls if c.startswith("HERMES_HOME=%s " % self.profile(role))]
            self.assertEqual(mine, ["HERMES_HOME=%s config set model standard-model-x" % self.profile(role)])
            self.assertIn("model: standard-model-x", (self.profile(role) / "config.yaml").read_text())
            self.assertIn("model=set", [l for l in r.stdout.splitlines() if l.startswith("SUMMARY %s:" % role)][0])
        # the PM keeps the model it inherits
        self.assertFalse(any(self.profile("if-pm").as_posix() in c for c in calls))
        self.assertNotIn("ACTION NEEDED: new profile", r.stdout)

    def test_without_the_variable_one_action_line_per_created_profile_and_no_change(self):
        r = self.run_install("--create-profiles")
        self.assertEqual(r.returncode, 0, r.stderr + r.stdout)
        self.assertEqual(self.model_calls(), [])
        actions = [l for l in r.stdout.splitlines() if "ACTION NEEDED: new profile" in l]
        self.assertEqual(len(actions), len(CARD_ROLES), actions)
        for role in CARD_ROLES:
            mine = [l for l in actions if l.startswith(role + ":")]
            self.assertEqual(len(mine), 1, role)
            self.assertIn("%s -p %s config set model <model>" % (FAKE, role), mine[0])
            self.assertIn("model=action-needed", [l for l in r.stdout.splitlines() if l.startswith("SUMMARY %s:" % role)][0])
            cfg = self.profile(role) / "config.yaml"
            self.assertNotIn("model:", cfg.read_text() if cfg.exists() else "")

    def test_existing_profiles_never_get_a_model(self):
        self.make_profiles(["if-pm", "if-worker", "if-checker"])
        r = self.run_install("--create-profiles", env={"ISSUE_FLOW_MODEL_STANDARD": "m1"})
        self.assertEqual(r.returncode, 0, r.stderr)
        got = sorted(Path(c.split()[0].split("=", 1)[1]).name for c in self.model_calls())
        self.assertEqual(got, sorted(["if-auditor", "if-explorer", "if-scribe", "if-verifier", *PLANNING, INTERVIEWER]))   # not if-architect-2, if-challenger: their model is model.default/provider
        for role in ("if-worker", "if-checker"):
            self.assertIn("model=-", [l for l in r.stdout.splitlines() if l.startswith("SUMMARY %s:" % role)][0])
        # without the variable: ACTION lines only for the created ones
        r = self.run_install("--create-profiles")
        self.assertNotIn("ACTION NEEDED: new profile", r.stdout)

    def test_second_run_sets_no_model_again(self):
        env = {"ISSUE_FLOW_MODEL_STANDARD": "m1"}
        self.assertEqual(self.run_install("--create-profiles", env=env).returncode, 0)
        n = len(self.model_calls())
        before = snapshot(self.home)
        r = self.run_install("--create-profiles", env=env)
        self.assertEqual(len(self.model_calls()), n)
        self.assertEqual(snapshot(self.home), before)
        self.assertNotIn("ACTION NEEDED: new profile", r.stdout)

    def test_dry_run_makes_no_call_and_still_reports_the_model_step(self):
        r = self.run_install("--dry-run", "--create-profiles", env={"ISSUE_FLOW_MODEL_STANDARD": "m1"})
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(self.all_calls(), [])
        self.assertEqual(list(self.home.rglob("*")), [])
        self.assertIn("[dry-run] if-scribe: set model: HERMES_HOME=%s %s config set model m1" % (self.profile("if-scribe"), FAKE), r.stdout)
        r = self.run_install("--dry-run", "--create-profiles")
        self.assertEqual(len([l for l in r.stdout.splitlines() if "ACTION NEEDED: new profile" in l]), len(CARD_ROLES))
        self.assertEqual(self.all_calls(), [])

    def test_failing_model_command_is_reported_and_the_run_goes_on(self):
        r = self.run_install("--create-profiles", env={"ISSUE_FLOW_MODEL_STANDARD": "m1", "FAKE_CONFIG_FAIL": "1"})
        self.assertEqual(r.returncode, 0, r.stderr + r.stdout)
        self.assertIn("model=FAILED", [l for l in r.stdout.splitlines() if l.startswith("SUMMARY if-worker:")][0])
        self.assertIn("if-worker: ACTION NEEDED: 'hermes config set model' failed", r.stdout)


class PlanningRoles(InstallBase):
    """Contract 12.4: if-product, if-architect, if-ux, if-qa: SOUL.md, guard, checker toolsets, no skill."""

    DESCRIPTIONS = {
        "if-product": "issue-flow product planner: scope, users and priorities in a planning room; read-only.",
        "if-architect": "issue-flow architect: stack, data model, interfaces and repository layout in a planning room; read-only.",
        "if-ux": "issue-flow UX planner: flows, screens and states in a planning room; read-only.",
        "if-qa": "issue-flow QA planner: testability and acceptance criteria in a planning room; read-only.",
    }

    def summary(self, r, role):
        return [l for l in r.stdout.splitlines() if l.startswith("SUMMARY %s:" % role)][0]

    def test_the_real_repository_has_a_soul_for_each_planning_role(self):
        missing = [str(ROOT / "profiles" / r / "SOUL.md") for r in PLANNING
                   if not (ROOT / "profiles" / r / "SOUL.md").is_file()]
        self.assertEqual(missing, [], "missing SOUL.md source file(s): %s" % ", ".join(missing))

    def test_a_missing_soul_stops_the_run_and_names_the_file(self):
        self.make_profiles()
        for role in PLANNING:
            src = self.repo / "profiles" / role / "SOUL.md"
            saved = src.read_bytes()
            src.unlink()
            try:
                before = snapshot(self.home)
                r = self.run_install()
                self.assertNotEqual(r.returncode, 0, role)
                self.assertIn("missing %s" % src, r.stderr)
                self.assertEqual(snapshot(self.home), before)
                self.assertEqual(self.calls(), [])
            finally:
                src.write_bytes(saved)

    def test_soul_installed_no_skill_and_no_skill_line_anywhere(self):
        self.make_profiles()
        r = self.run_install()
        self.assertEqual(r.returncode, 0, r.stderr + r.stdout)
        for role in PLANNING:
            self.assertEqual((self.profile(role) / "SOUL.md").read_bytes(),
                             (self.repo / "profiles" / role / "SOUL.md").read_bytes(), role)
            self.assertEqual(list((self.profile(role) / "skills").iterdir()), [], role)
            self.assertFalse([l for l in r.stdout.splitlines() if l.startswith(role + ": ") and "skill" in l.lower()
                              and "guard" not in l], role)
            line = self.summary(r, role)
            self.assertIn("skill=- skills=- soul=installed guard=installed,registered tools=set", line)
        self.assertNotIn("skill=installed skills= ", r.stdout)

    def test_skill_step_does_not_create_the_skills_directory(self):
        for role in PLANNING:
            self.profile(role).mkdir(parents=True)      # a profile with no skills/ at all
        self.make_profiles(tuple(r for r in ALL_ROLES if r not in PLANNING))
        self.assertEqual(self.run_install().returncode, 0)
        for role in PLANNING:
            self.assertFalse((self.profile(role) / "skills").exists(), role)

    def test_guard_registration_and_toolsets_follow_the_checker(self):
        self.make_profiles()
        self.assertEqual(self.run_install().returncode, 0)
        for role in PLANNING:
            self.assertIn("readonly-guard.py", (self.profile(role) / "config.yaml").read_text(), role)
            self.assertEqual(self.tool_state(role), self.tool_state("if-checker"), role)
            self.assertEqual(self.tool_state(role)["web"], "enabled")
            self.assertEqual(self.tool_state(role)["browser"], "disabled")

    def test_create_profiles_uses_the_exact_descriptions_and_sets_the_model(self):
        r = self.run_install("--create-profiles", env={"ISSUE_FLOW_MODEL_STANDARD": "std-m"})
        self.assertEqual(r.returncode, 0, r.stderr + r.stdout)
        for role, text in self.DESCRIPTIONS.items():
            creates = [c for c in self.calls() if " profile create %s " % role in c]
            self.assertEqual(len(creates), 1, role)
            self.assertTrue(creates[0].endswith('--description %s' % text) or text in creates[0], creates[0])
            self.assertIn("model: std-m", (self.profile(role) / "config.yaml").read_text())
            line = self.summary(r, role)
            self.assertIn("model=set", line)
            self.assertIn("profile=created", line)

    def test_without_a_model_variable_each_created_planning_profile_gets_an_action_line(self):
        r = self.run_install("--create-profiles")
        for role in PLANNING:
            self.assertEqual(len([l for l in r.stdout.splitlines()
                                  if l.startswith(role + ": ACTION NEEDED: new profile")]), 1, role)

    def test_an_existing_planning_profile_gets_no_model(self):
        self.make_profiles()
        r = self.run_install(env={"ISSUE_FLOW_MODEL_STANDARD": "std-m"})
        self.assertEqual([c for c in self.calls() if " config set model " in c], [])
        for role in PLANNING:
            self.assertIn("model=-", self.summary(r, role))

    def test_a_non_empty_soul_is_kept_without_force_and_replaced_with_it(self):
        self.make_profiles()
        for role in PLANNING:
            (self.profile(role) / "SOUL.md").write_text("mine\n")
        r = self.run_install()
        for role in PLANNING:
            self.assertEqual((self.profile(role) / "SOUL.md").read_text(), "mine\n")
            self.assertIn("soul=kept", self.summary(r, role))
        r = self.run_install("--force-soul")
        for role in PLANNING:
            self.assertEqual((self.profile(role) / "SOUL.md").read_bytes(),
                             (self.repo / "profiles" / role / "SOUL.md").read_bytes())
            self.assertIn("soul=overwritten", self.summary(r, role))

    def test_dry_run_changes_nothing_and_names_the_planning_roles(self):
        r = self.run_install("--dry-run", "--create-profiles")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(list(self.home.rglob("*")), [])
        self.assertEqual(self.all_calls(), [])
        for role in PLANNING:
            self.assertIn("[dry-run] %s: installed SOUL.md" % role, r.stdout)
            self.assertIn("[dry-run] %s: register guard" % role, r.stdout)
            self.assertNotIn("%s: installed skill" % role, r.stdout)
            line = self.summary(r, role)
            self.assertIn("skill=- skills=-", line)
        self.make_profiles()
        before = snapshot(self.home)
        self.assertEqual(self.run_install("--dry-run").returncode, 0)
        self.assertEqual(snapshot(self.home), before)

    def test_uninstall_removes_the_guard_and_no_skill_and_keeps_soul(self):
        self.make_profiles()
        self.run_install()
        foreign = self.profile("if-ux") / "skills" / "mine" / "SKILL.md"
        foreign.parent.mkdir()
        foreign.write_text("keep")
        r = self.run_install("--uninstall")
        self.assertEqual(r.returncode, 0, r.stderr)
        for role in PLANNING:
            self.assertFalse((self.profile(role) / "hooks" / "readonly-guard.py").exists(), role)
            self.assertTrue((self.profile(role) / "SOUL.md").is_file(), role)
            line = self.summary(r, role)
            self.assertIn("skill=- skills=- removed=0/0 guard=removed,config-entry-remains", line)
            self.assertFalse([l for l in r.stdout.splitlines() if l.startswith(role + ": remove skill")], role)
        self.assertEqual(foreign.read_text(), "keep")
        before = snapshot(self.home)
        self.assertEqual(self.run_install("--uninstall").returncode, 0)
        self.assertEqual(snapshot(self.home), before)

    def test_uninstall_without_profiles_reports_them_absent(self):
        r = self.run_install("--uninstall")
        for role in PLANNING:
            self.assertIn("SUMMARY %s: profile=absent" % role, r.stdout)

    def test_closing_notes_cover_the_gateway_and_the_guard_hint_names_the_planning_roles(self):
        self.make_profiles()
        r = self.run_install()
        self.assertRegex(r.stdout, r"running gateway serves a new profile only after its next profile rescan or a restart")
        self.assertIn("planning room needs", r.stdout)
        for role in PLANNING:
            self.assertIn("HERMES_HOME=%s %s config set hooks_auto_accept true" % (self.profile(role), FAKE), r.stdout)

    def test_help_names_the_planning_roles_and_the_room_client(self):
        out = self.run_install("--help").stdout
        for role in PLANNING:
            self.assertIn(role, out)
        self.assertIn("room_client.py", out)
        self.assertNotIn("set -euo", out)
        self.assertIn("the hermes CLI only for --create-profiles", out)       # the last line is still there


class RoomClientInstall(InstallBase):
    """--dashboard-plugin also installs scripts/room_client.py beside projects.py (contract 12.4)."""

    def setUp(self):
        super().setUp()
        self.dst = self.home / "issue-flow" / "room_client.py"
        self.src = self.repo / "scripts" / "room_client.py"

    def test_installed_beside_projects_py_executable_and_reported(self):
        r = self.run_install("--dashboard-plugin")
        self.assertEqual(r.returncode, 0, r.stderr + r.stdout)
        self.assertEqual(self.dst.read_bytes(), self.src.read_bytes())
        self.assertTrue(os.access(self.dst, os.X_OK))
        self.assertTrue((self.home / "issue-flow" / "projects.py").is_file())
        self.assertIn("installed room_client.py -> %s" % self.dst, r.stdout)
        self.assertIn("room_client=installed", r.stdout)
        self.assertEqual(self.all_calls(), [])

    def test_second_run_is_unchanged_and_writes_nothing(self):
        self.run_install("--dashboard-plugin")
        before = snapshot(self.home)
        r = self.run_install("--dashboard-plugin")
        self.assertEqual(snapshot(self.home), before)
        self.assertIn("room_client.py unchanged", r.stdout)
        self.assertIn("room_client=unchanged", r.stdout)

    def test_replaced_whole_when_different_or_not_executable(self):
        self.run_install("--dashboard-plugin")
        self.dst.write_text("old\n")
        r = self.run_install("--dashboard-plugin")
        self.assertIn("replaced room_client.py", r.stdout)
        self.assertEqual(self.dst.read_bytes(), self.src.read_bytes())
        self.dst.chmod(0o644)
        r = self.run_install("--dashboard-plugin")
        self.assertIn("room_client=replaced", r.stdout)
        self.assertTrue(os.access(self.dst, os.X_OK))
        self.assertEqual([p.name for p in self.dst.parent.iterdir() if ".new." in p.name], [])

    def test_dry_run_changes_nothing(self):
        r = self.run_install("--dashboard-plugin", "--dry-run")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn("[dry-run] installed room_client.py", r.stdout)
        self.assertFalse(self.dst.exists())
        self.run_install("--dashboard-plugin")
        self.dst.write_text("old\n")
        before = snapshot(self.home)
        r = self.run_install("--dashboard-plugin", "--dry-run")
        self.assertIn("[dry-run] replaced room_client.py", r.stdout)
        self.assertEqual(snapshot(self.home), before)

    def test_uninstall_removes_it_and_keeps_the_registry(self):
        self.run_install("--dashboard-plugin")
        registry = self.home / "issue-flow" / "projects.json"
        registry.write_text("{}\n")
        r = self.run_install("--dashboard-plugin", "--uninstall", "--dry-run")
        self.assertIn("[dry-run] remove %s" % self.dst, r.stdout)
        self.assertTrue(self.dst.exists())
        r = self.run_install("--dashboard-plugin", "--uninstall")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertFalse(self.dst.exists())
        self.assertFalse((self.home / "issue-flow" / "projects.py").exists())
        self.assertEqual(registry.read_text(), "{}\n")
        self.assertIn("room_client=removed", r.stdout)
        r = self.run_install("--dashboard-plugin", "--uninstall")
        self.assertIn("room_client=absent", r.stdout)

    def test_a_missing_source_stops_before_anything_is_written(self):
        self.src.unlink()
        r = self.run_install("--dashboard-plugin")
        self.assertEqual(r.returncode, 1)
        self.assertIn("missing %s" % self.src, r.stderr)
        self.assertEqual(list(self.home.rglob("*")), [])

    def test_the_profile_install_does_not_install_it(self):
        self.make_profiles()
        self.run_install()
        self.assertFalse(self.dst.exists())


class PlanningGuardInstall(InstallBase):
    """Contract 12.6: the planning guard and its engine on the PM profile, one merged hook entry."""

    def hooks(self):
        return self.profile(PM) / "hooks"

    def entry(self):
        return {"matcher": PLANNING_MATCHER, "command": "python3 %s" % (self.hooks() / "planning-guard.py"),
                "timeout": 10, "fail_closed": True}

    def pm_list(self):
        """hooks.pre_tool_call of the PM as the fake CLI reads it back."""
        r = subprocess.run([str(FAKE), "config", "get", "--json", "hooks.pre_tool_call"], capture_output=True,
                           text=True, env=dict(self.env, HERMES_HOME=str(self.profile(PM))))
        return json.loads(r.stdout) if r.returncode == 0 else None

    def pm_calls(self):
        return [c for c in self.calls() if c.startswith("HERMES_HOME=%s " % self.profile(PM)) and " config " in c]

    def summary(self, r):
        return [l for l in r.stdout.splitlines() if l.startswith("SUMMARY %s:" % PM)][0]

    def test_fresh_install_copies_both_files_755_and_registers_one_entry(self):
        self.make_profiles()
        r = self.run_install()
        self.assertEqual(r.returncode, 0, r.stderr + r.stdout)
        for name in ("planning-guard.py", "readonly-guard.py"):
            f = self.hooks() / name
            self.assertEqual(f.read_bytes(), (self.repo / "hooks" / name).read_bytes(), name)
            self.assertEqual(oct(f.stat().st_mode & 0o777), "0o755", name)
        self.assertEqual(self.pm_list(), [self.entry(), self.read_entry(PM)])
        sets = [c for c in self.pm_calls() if " config set " in c]
        self.assertEqual(len(sets), 2, self.pm_calls())    # and the tracker-read guard (contract 12.104)
        self.assertIn("hooks.pre_tool_call", sets[0])
        self.assertIn("guard=planning:installed,registered", self.summary(r))
        # no other profile gets the planning guard
        for role in ALL_ROLES:
            if role not in (PM, INTERVIEWER):
                self.assertFalse((self.profile(role) / "hooks" / "planning-guard.py").exists(), role)
                cfg = self.profile(role) / "config.yaml"
                self.assertNotIn("planning-guard", cfg.read_text() if cfg.exists() else "", role)

    def test_other_entries_of_the_pm_are_kept(self):
        self.make_profiles()
        other = {"matcher": "terminal", "command": "/usr/local/bin/audit.sh", "timeout": 5}
        (self.profile(PM) / "config.yaml").write_text("model: m\nhooks:\n  pre_tool_call: %s\n" % json.dumps([other]))
        r = self.run_install()
        self.assertEqual(r.returncode, 0, r.stderr + r.stdout)
        self.assertEqual(self.pm_list(), [other, self.entry(), self.read_entry(PM)])
        self.assertIn("model: m", (self.profile(PM) / "config.yaml").read_text())
        self.assertIn("guard=planning:installed,registered", self.summary(r))

    def test_second_run_changes_nothing_and_calls_nothing(self):
        self.make_profiles()
        self.assertEqual(self.run_install().returncode, 0)
        before, calls = snapshot(self.home), self.other_calls()
        r = self.run_install()
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(snapshot(self.home), before)
        self.assertEqual([c for c in self.other_calls()[len(calls):] if " config " in c], [])
        self.assertIn("guard=planning:unchanged,registered", self.summary(r))
        self.assertEqual(self.pm_list(), [self.entry(), self.read_entry(PM)])

    def test_a_changed_file_or_mode_is_replaced_and_the_entry_is_not_written_again(self):
        self.make_profiles()
        self.run_install()
        (self.hooks() / "planning-guard.py").write_text("tampered")
        (self.hooks() / "readonly-guard.py").chmod(0o700)
        n = len(self.pm_calls())
        r = self.run_install()
        self.assertIn("guard=planning:replaced,registered", self.summary(r))
        for name in ("planning-guard.py", "readonly-guard.py"):
            self.assertEqual((self.hooks() / name).read_bytes(), (self.repo / "hooks" / name).read_bytes())
            self.assertEqual(oct((self.hooks() / name).stat().st_mode & 0o777), "0o755")
        self.assertEqual(len(self.pm_calls()), n)

    def test_dry_run_changes_nothing(self):
        self.make_profiles()
        before = snapshot(self.home)
        r = self.run_install("--dry-run")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(snapshot(self.home), before)
        self.assertEqual(self.other_calls(), [])
        self.assertIn("guard=planning:installed,would-register", self.summary(r))
        self.assertIn("[dry-run] if-pm: register planning guard", r.stdout)
        self.run_install()
        before = snapshot(self.home)
        r = self.run_install("--dry-run")
        self.assertEqual(snapshot(self.home), before)
        self.assertIn("guard=planning:unchanged,registered", self.summary(r))

    def test_a_failing_read_is_reported_and_the_run_goes_on(self):
        self.make_profiles()
        r = self.run_install(env={"FAKE_GET_FAIL": "1"})
        self.assertEqual(r.returncode, 0, r.stderr + r.stdout)
        self.assertIn("guard=planning:installed,NOT-registered", self.summary(r))
        self.assertIn("if-pm: ACTION NEEDED: add the planning guard to hooks.pre_tool_call", r.stdout)
        self.assertIn(PLANNING_MATCHER, r.stdout)
        self.assertEqual([c for c in self.pm_calls() if " config set " in c], [])
        self.assertTrue((self.hooks() / "planning-guard.py").is_file())
        self.assertIn("tools=set", [l for l in r.stdout.splitlines() if l.startswith("SUMMARY if-qa:")][0])

    def test_a_write_that_does_not_read_back_is_not_registered(self):
        self.make_profiles()
        r = self.run_install(env={"FAKE_SET_DROPS": "1"})
        self.assertEqual(r.returncode, 0, r.stderr + r.stdout)
        self.assertIn("guard=planning:installed,NOT-registered", self.summary(r))
        self.assertIn("did not read back", r.stdout)

    def test_uninstall_removes_the_entry_and_both_files_and_keeps_other_entries(self):
        self.make_profiles()
        other = {"command": "/usr/local/bin/audit.sh"}
        (self.profile(PM) / "config.yaml").write_text("hooks:\n  pre_tool_call: %s\n" % json.dumps([other]))
        self.run_install()
        self.assertEqual(self.pm_list(), [other, self.entry(), self.read_entry(PM)])
        r = self.run_install("--uninstall")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(self.pm_list(), [other])
        self.assertEqual(list(self.hooks().iterdir()), [])
        self.assertIn("guard=planning:removed,unregistered", self.summary(r))
        self.assertNotIn("planning-guard", (self.profile(PM) / "config.yaml").read_text())
        before = snapshot(self.home)
        r = self.run_install("--uninstall")
        self.assertEqual(snapshot(self.home), before)
        self.assertIn("guard=planning:absent,not-registered", self.summary(r))

    def test_uninstall_alone_leaves_an_empty_list(self):
        self.make_profiles()
        self.run_install()
        self.run_install("--uninstall")
        self.assertEqual(self.pm_list(), [])

    def test_dry_run_uninstall_changes_nothing(self):
        self.make_profiles()
        self.run_install()
        before, n = snapshot(self.home), len(self.other_calls())
        r = self.run_install("--uninstall", "--dry-run")
        self.assertEqual(snapshot(self.home), before)
        self.assertEqual(len(self.other_calls()), n)
        self.assertIn("guard=planning:removed,would-unregister", self.summary(r))

    def test_uninstall_keeps_the_files_while_the_entry_cannot_be_removed(self):
        self.make_profiles()
        self.run_install()
        r = self.run_install("--uninstall", env={"FAKE_GET_FAIL": "1"})
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn("guard=planning:kept,config-entry-remains", self.summary(r))
        self.assertIn("if-pm: ACTION NEEDED: remove the planning-guard entry", r.stdout)
        self.assertTrue((self.hooks() / "planning-guard.py").is_file())
        self.assertTrue((self.hooks() / "readonly-guard.py").is_file())
        r = self.run_install("--uninstall")
        self.assertIn("guard=planning:removed,unregistered", self.summary(r))

    def test_closing_notes_ask_consent_for_the_pm(self):
        self.make_profiles()
        r = self.run_install()
        for cmd in ("config set hooks_auto_accept true", "hooks doctor"):
            self.assertIn("HERMES_HOME=%s %s %s" % (self.profile(PM), FAKE, cmd), r.stdout)
        self.assertIn("planning guard needs the same consent as the read-only guard", r.stdout)

    def test_a_missing_source_stops_the_run(self):
        self.make_profiles()
        (self.repo / "hooks" / "planning-guard.py").unlink()
        before = snapshot(self.home)
        r = self.run_install()
        self.assertNotEqual(r.returncode, 0)
        self.assertIn("missing %s" % (self.repo / "hooks" / "planning-guard.py"), r.stderr)
        self.assertEqual(snapshot(self.home), before)
        self.assertEqual(self.calls(), [])

    def test_the_installed_guard_runs_from_the_profile(self):
        """Profile home and Hermes home come from where install.sh put the script."""
        import sqlite3
        self.make_profiles()
        self.run_install()
        folder = self.tmp / "plan"
        (folder / "docs" / "specs").mkdir(parents=True)
        (self.home / "issue-flow").mkdir()
        (self.home / "issue-flow" / "projects.json").write_text(json.dumps({"ideas": [{"path": str(folder),
                                                                                      "status": "planning"}]}))
        con = sqlite3.connect(self.profile(PM) / "state.db")
        con.execute("CREATE TABLE sessions (id TEXT PRIMARY KEY, source TEXT)")
        con.execute("INSERT INTO sessions VALUES ('r', 'bot_room'), ('c', 'cli')")
        con.commit()
        con.close()

        def run(session, path):
            payload = {"tool_name": "write_file", "tool_input": {"path": path, "content": "x"},
                       "session_id": session, "cwd": str(self.tmp)}
            return subprocess.run(["python3", str(self.hooks() / "planning-guard.py")], input=json.dumps(payload),
                                  capture_output=True, text=True).returncode
        self.assertEqual(run("r", str(folder / "docs/specs/spec.md")), 0)
        self.assertEqual(run("r", str(folder / "src/app.js")), 2)
        self.assertEqual(run("c", str(folder / "src/app.js")), 0)
        self.assertEqual(sorted(p.name for p in self.hooks().iterdir()), ["planning-guard.py", "readonly-guard.py", READ_GUARD])


class InterviewerAndArchitect2(InstallBase):
    """Contract 12.10: if-interviewer (interview guard, clarify on) and if-architect-2 (own provider/model)."""

    NEW = (INTERVIEWER, ARCHITECT2)
    DESCRIPTIONS = {
        INTERVIEWER: "issue-flow interviewer: talks an idea through with the operator before the planning room and writes idea.md; writes nothing else.",
        ARCHITECT2: "issue-flow second architect: an independent view of the architecture from another model in a planning room; read-only.",
    }

    def hooks(self, role=INTERVIEWER):
        return self.profile(role) / "hooks"

    def command(self):
        return "python3 %s --interview" % (self.hooks() / "planning-guard.py")

    def entry(self):
        return {"matcher": PLANNING_MATCHER, "command": self.command(), "timeout": 10, "fail_closed": True}

    def listed(self, role):
        r = subprocess.run([str(FAKE), "config", "get", "--json", "hooks.pre_tool_call"], capture_output=True,
                           text=True, env=dict(self.env, HERMES_HOME=str(self.profile(role))))
        return json.loads(r.stdout) if r.returncode == 0 else None

    def summary(self, r, role):
        return [l for l in r.stdout.splitlines() if l.startswith("SUMMARY %s:" % role)][0]

    def role_calls(self, role):
        return [c for c in self.calls() if c.startswith("HERMES_HOME=%s " % self.profile(role)) and " config " in c]

    def model_calls(self, role):
        return [c for c in self.role_calls(role) if " config set model" in c]

    # ---- sources, SOUL, no skill
    def test_the_real_repository_has_a_soul_for_each(self):
        for role in self.NEW:
            self.assertTrue((ROOT / "profiles" / role / "SOUL.md").read_text().strip(), role)

    def test_a_missing_soul_stops_the_run_before_any_change(self):
        self.make_profiles()
        for role in self.NEW:
            src = self.repo / "profiles" / role / "SOUL.md"
            saved = src.read_bytes()
            src.unlink()
            try:
                before = snapshot(self.home)
                r = self.run_install()
                self.assertNotEqual(r.returncode, 0, role)
                self.assertIn("missing %s" % src, r.stderr)
                self.assertEqual(snapshot(self.home), before)
                self.assertEqual(self.calls(), [])
            finally:
                src.write_bytes(saved)

    def test_creation_soul_description_and_no_skill(self):
        r = self.run_install("--create-profiles", env={"ISSUE_FLOW_MODEL_STANDARD": "std-m"})
        self.assertEqual(r.returncode, 0, r.stderr + r.stdout)
        for role in self.NEW:
            creates = [c for c in self.calls() if " profile create %s " % role in c]
            self.assertEqual(len(creates), 1, role)
            self.assertIn(self.DESCRIPTIONS[role], creates[0])
            self.assertEqual((self.profile(role) / "SOUL.md").read_bytes(),
                             (self.repo / "profiles" / role / "SOUL.md").read_bytes(), role)
            self.assertEqual(list((self.profile(role) / "skills").iterdir()), [], role)
            line = self.summary(r, role)
            self.assertIn("skill=- skills=- soul=installed", line)
            self.assertIn("profile=created", line)
            self.assertIn("tools=set", line)

    def test_a_non_empty_soul_is_kept_without_force(self):
        self.make_profiles()
        for role in self.NEW:
            (self.profile(role) / "SOUL.md").write_text("mine\n")
        r = self.run_install()
        for role in self.NEW:
            self.assertEqual((self.profile(role) / "SOUL.md").read_text(), "mine\n")
            self.assertIn("soul=kept", self.summary(r, role))
        r = self.run_install("--force-soul")
        for role in self.NEW:
            self.assertEqual((self.profile(role) / "SOUL.md").read_bytes(),
                             (self.repo / "profiles" / role / "SOUL.md").read_bytes())

    # ---- toolsets
    def test_interviewer_has_the_toolsets_of_if_product_with_clarify_on(self):
        self.make_profiles()
        self.assertEqual(self.run_install().returncode, 0)
        want = dict(self.tool_state("if-product"), clarify="enabled")
        self.assertEqual(self.tool_state(INTERVIEWER), want)
        self.assertEqual(self.tool_state("if-product")["clarify"], "disabled")
        self.assertEqual(self.tool_state(INTERVIEWER)["web"], "enabled")
        self.assertEqual(self.tool_state(INTERVIEWER)["browser"], "disabled")

    def test_architect_2_has_the_toolsets_of_if_architect(self):
        self.make_profiles()
        self.assertEqual(self.run_install().returncode, 0)
        self.assertEqual(self.tool_state(ARCHITECT2), self.tool_state("if-architect"))
        self.assertEqual(self.tool_state(ARCHITECT2)["clarify"], "disabled")

    # ---- guards
    def test_interviewer_gets_the_guard_files_and_one_entry_with_the_flag(self):
        self.make_profiles()
        r = self.run_install()
        self.assertEqual(r.returncode, 0, r.stderr + r.stdout)
        for name in ("planning-guard.py", "readonly-guard.py"):
            f = self.hooks() / name
            self.assertEqual(f.read_bytes(), (self.repo / "hooks" / name).read_bytes(), name)
            self.assertEqual(oct(f.stat().st_mode & 0o777), "0o755", name)
        self.assertEqual(self.listed(INTERVIEWER), [self.entry()])
        self.assertEqual(self.entry()["command"], "python3 %s/profiles/if-interviewer/hooks/planning-guard.py --interview"
                         % self.home)
        sets = [c for c in self.role_calls(INTERVIEWER) if " config set hooks.pre_tool_call" in c]
        self.assertEqual(len(sets), 1)
        self.assertIn("guard=interview:installed,registered", self.summary(r, INTERVIEWER))
        self.assertNotIn("readonly-guard", (self.profile(INTERVIEWER) / "config.yaml").read_text())

    def test_the_pm_command_has_no_flag_and_architect_2_has_the_read_only_guard(self):
        self.make_profiles()
        r = self.run_install()
        self.assertEqual(self.listed(PM)[0]["command"], "python3 %s" % (self.profile(PM) / "hooks" / "planning-guard.py"))
        cfg = (self.profile(ARCHITECT2) / "config.yaml").read_text()
        self.assertIn("readonly-guard.py", cfg)
        self.assertNotIn("planning-guard", cfg)
        self.assertFalse((self.hooks(ARCHITECT2) / "planning-guard.py").exists())
        self.assertTrue((self.hooks(ARCHITECT2) / "readonly-guard.py").is_file())
        self.assertIn("guard=installed,registered", self.summary(r, ARCHITECT2))

    def test_other_entries_of_the_interviewer_are_kept_and_an_entry_without_the_flag_is_replaced(self):
        self.make_profiles()
        other = {"matcher": "terminal", "command": "/usr/local/bin/audit.sh", "timeout": 5}
        old = {"matcher": PLANNING_MATCHER, "command": "python3 %s" % (self.hooks() / "planning-guard.py"),
               "timeout": 10, "fail_closed": True}
        (self.profile(INTERVIEWER) / "config.yaml").write_text(
            "hooks:\n  pre_tool_call: %s\n" % json.dumps([other, old]))
        r = self.run_install()
        self.assertEqual(r.returncode, 0, r.stderr + r.stdout)
        self.assertEqual(self.listed(INTERVIEWER), [other, self.entry()])
        self.assertIn("guard=interview:installed,registered", self.summary(r, INTERVIEWER))

    def test_the_installed_interview_guard_runs_with_its_flag_from_the_profile(self):
        self.make_profiles()
        self.run_install()
        folder = self.tmp / "plan"
        (folder / "docs" / "specs").mkdir(parents=True)
        (self.home / "issue-flow").mkdir()
        (self.home / "issue-flow" / "projects.json").write_text(
            json.dumps({"ideas": [{"path": str(folder), "status": "interview"}]}))
        cmd = self.entry()["command"].split()

        def run(path):
            payload = {"tool_name": "write_file", "tool_input": {"path": path, "content": "x"},
                       "session_id": "any", "cwd": str(self.tmp)}
            return subprocess.run(cmd, input=json.dumps(payload), capture_output=True, text=True)
        self.assertEqual(run(str(folder / "idea.md")).returncode, 0)
        r = run(str(folder / "docs/specs/spec.md"))
        self.assertEqual(r.returncode, 2)
        self.assertIn("An interview writes idea.md only", r.stdout)
        self.assertEqual(sorted(p.name for p in self.hooks().iterdir()), ["planning-guard.py", "readonly-guard.py"])

    # ---- model and provider
    def test_architect_2_gets_two_config_set_calls_with_the_defaults(self):
        r = self.run_install("--create-profiles", env={"ISSUE_FLOW_MODEL_STANDARD": "std-m"})
        self.assertEqual(r.returncode, 0, r.stderr + r.stdout)
        home = self.profile(ARCHITECT2)
        self.assertEqual(self.model_calls(ARCHITECT2), ["HERMES_HOME=%s config set model.default %s" % (home, A2_MODEL),
                                                        "HERMES_HOME=%s config set model.provider %s" % (home, A2_PROVIDER)])
        cfg = (home / "config.yaml").read_text()
        self.assertIn("model.default: " + A2_MODEL, cfg)
        self.assertIn("model.provider: " + A2_PROVIDER, cfg)
        self.assertNotIn("std-m", cfg)
        self.assertIn("model=" + A2_ID, self.summary(r, ARCHITECT2))
        self.assertFalse([c for c in self.calls() if " config set model " in c and str(home) in c])

    def test_architect_2_values_come_from_the_environment(self):
        env = {"ISSUE_FLOW_ARCHITECT_2_PROVIDER": "prov-x", "ISSUE_FLOW_ARCHITECT_2_MODEL": "mod-y"}
        r = self.run_install("--create-profiles", env=env)    # no ISSUE_FLOW_MODEL_STANDARD: still set
        self.assertEqual(r.returncode, 0, r.stderr + r.stdout)
        home = self.profile(ARCHITECT2)
        self.assertEqual(self.model_calls(ARCHITECT2), ["HERMES_HOME=%s config set model.default mod-y" % home,
                                                        "HERMES_HOME=%s config set model.provider prov-x" % home])
        self.assertIn("model=prov-x/mod-y", self.summary(r, ARCHITECT2))
        self.assertNotIn("%s: ACTION NEEDED: new profile" % ARCHITECT2, r.stdout)

    def test_an_empty_variable_means_the_default(self):
        r = self.run_install("--create-profiles", env={"ISSUE_FLOW_ARCHITECT_2_PROVIDER": "", "ISSUE_FLOW_ARCHITECT_2_MODEL": ""})
        self.assertIn("model=" + A2_ID, self.summary(r, ARCHITECT2))

    def test_interviewer_gets_the_standard_model_like_a_card_role(self):
        r = self.run_install("--create-profiles", env={"ISSUE_FLOW_MODEL_STANDARD": "std-m"})
        self.assertEqual(self.model_calls(INTERVIEWER), ["HERMES_HOME=%s config set model std-m" % self.profile(INTERVIEWER)])
        self.assertIn("model=set", self.summary(r, INTERVIEWER))

    def test_without_the_standard_variable_the_interviewer_gets_an_action_line(self):
        r = self.run_install("--create-profiles")
        self.assertEqual(len([l for l in r.stdout.splitlines()
                              if l.startswith(INTERVIEWER + ": ACTION NEEDED: new profile")]), 1)
        self.assertEqual(self.model_calls(INTERVIEWER), [])

    def test_an_existing_profile_gets_no_model_and_no_provider(self):
        self.make_profiles()
        r = self.run_install(env={"ISSUE_FLOW_MODEL_STANDARD": "std-m"})
        for role in self.NEW:
            self.assertEqual(self.model_calls(role), [], role)
            self.assertIn("model=-", self.summary(r, role))

    def test_a_failing_config_set_is_reported_with_both_commands(self):
        r = self.run_install("--create-profiles", env={"FAKE_CONFIG_FAIL": "1"})
        self.assertEqual(r.returncode, 0, r.stderr + r.stdout)
        self.assertIn("model=FAILED:" + A2_ID, self.summary(r, ARCHITECT2))
        self.assertIn("%s: ACTION NEEDED: setting the model failed" % ARCHITECT2, r.stdout)
        self.assertIn("config set model.default " + A2_MODEL, r.stdout)
        self.assertIn("config set model.provider " + A2_PROVIDER, r.stdout)

    # ---- idempotency, dry run, uninstall, texts
    def test_a_second_run_changes_nothing_and_sets_nothing(self):
        env = {"ISSUE_FLOW_MODEL_STANDARD": "std-m"}
        self.assertEqual(self.run_install("--create-profiles", env=env).returncode, 0)
        before, n = snapshot(self.home), len(self.other_calls())
        r = self.run_install("--create-profiles", env=env)
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(snapshot(self.home), before)
        self.assertEqual([c for c in self.other_calls()[n:] if " config " in c], [])
        self.assertIn("guard=interview:unchanged,registered", self.summary(r, INTERVIEWER))
        self.assertIn("guard=unchanged,registered", self.summary(r, ARCHITECT2))
        self.assertIn("model=-", self.summary(r, ARCHITECT2))
        self.assertIn("tools=unchanged", self.summary(r, INTERVIEWER))

    def test_dry_run_changes_nothing_and_reports_both_steps(self):
        r = self.run_install("--dry-run", "--create-profiles", env={"ISSUE_FLOW_MODEL_STANDARD": "std-m"})
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(list(self.home.rglob("*")), [])
        self.assertEqual(self.all_calls(), [])
        for role in self.NEW:
            self.assertIn("[dry-run] %s: create profile" % role, r.stdout)
            self.assertIn("[dry-run] %s: installed SOUL.md" % role, r.stdout)
        self.assertIn("[dry-run] if-interviewer: register interview guard", r.stdout)
        self.assertIn("--interview", [l for l in r.stdout.splitlines() if "register interview guard" in l][0])
        self.assertIn("guard=interview:installed,would-register", self.summary(r, INTERVIEWER))
        self.assertIn("[dry-run] if-architect-2: set model: HERMES_HOME=%s %s config set model.default %s;"
                      % (self.profile(ARCHITECT2), FAKE, A2_MODEL), r.stdout)
        self.assertIn("config set model.provider " + A2_PROVIDER, r.stdout)
        self.assertIn("model=would-set:" + A2_ID, self.summary(r, ARCHITECT2))
        self.make_profiles()
        before = snapshot(self.home)
        self.assertEqual(self.run_install("--dry-run").returncode, 0)
        self.assertEqual(snapshot(self.home), before)

    def test_uninstall_removes_the_interview_entry_and_files_and_keeps_the_rest(self):
        self.make_profiles()
        other = {"command": "/usr/local/bin/audit.sh"}
        (self.profile(INTERVIEWER) / "config.yaml").write_text("hooks:\n  pre_tool_call: %s\n" % json.dumps([other]))
        self.run_install()
        self.assertEqual(self.listed(INTERVIEWER), [other, self.entry()])
        r = self.run_install("--uninstall")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(self.listed(INTERVIEWER), [other])
        self.assertEqual(list(self.hooks().iterdir()), [])
        self.assertTrue((self.profile(INTERVIEWER) / "SOUL.md").is_file())
        self.assertIn("guard=interview:removed,unregistered", self.summary(r, INTERVIEWER))
        self.assertFalse((self.hooks(ARCHITECT2) / "readonly-guard.py").exists())
        self.assertIn("guard=removed,config-entry-remains", self.summary(r, ARCHITECT2))
        before = snapshot(self.home)
        r = self.run_install("--uninstall")
        self.assertEqual(snapshot(self.home), before)
        self.assertIn("guard=interview:absent,not-registered", self.summary(r, INTERVIEWER))

    def test_uninstall_dry_run_and_absent_profiles(self):
        r = self.run_install("--uninstall")
        for role in self.NEW:
            self.assertIn("SUMMARY %s: profile=absent" % role, r.stdout)
        self.make_profiles()
        self.run_install()
        before, n = snapshot(self.home), len(self.other_calls())
        r = self.run_install("--uninstall", "--dry-run")
        self.assertEqual(snapshot(self.home), before)
        self.assertEqual(len(self.other_calls()), n)
        self.assertIn("guard=interview:removed,would-unregister", self.summary(r, INTERVIEWER))

    def test_help_and_closing_notes_name_both_roles(self):
        out = self.run_install("--help").stdout
        for text in (INTERVIEWER, ARCHITECT2, "ISSUE_FLOW_ARCHITECT_2_PROVIDER", "ISSUE_FLOW_ARCHITECT_2_MODEL",
                     "--interview", "fourteen"):
            self.assertIn(text, out)
        self.assertIn("the hermes CLI only for --create-profiles", out)
        self.assertNotIn("set -euo", out)
        self.make_profiles()
        r = self.run_install()
        for role in self.NEW:
            for cmd in ("config set hooks_auto_accept true", "hooks doctor"):
                self.assertIn("HERMES_HOME=%s %s %s" % (self.profile(role), FAKE, cmd), r.stdout, (role, cmd))
        self.assertIn("if-architect-2", r.stdout.split("A running gateway")[1])
        self.assertIn("interview", r.stdout.split("A running gateway")[1])


class Challenger(InstallBase):
    """Contract 12.14.2: if-challenger as if-architect-2, with its own two variables."""

    NEW = (CHALLENGER,)
    DESCRIPTIONS = {
        CHALLENGER: "issue-flow challenger: argues against what a planning room is about to record, the operator's answers included; read-only.",
    }

    def hooks(self, role=CHALLENGER):
        return self.profile(role) / "hooks"

    def summary(self, r, role):
        return [l for l in r.stdout.splitlines() if l.startswith("SUMMARY %s:" % role)][0]

    def model_calls(self, role):
        return [c for c in self.calls() if c.startswith("HERMES_HOME=%s " % self.profile(role)) and " config set model" in c]

    def test_the_real_repository_has_a_soul(self):
        self.assertTrue((ROOT / "profiles" / CHALLENGER / "SOUL.md").read_text().strip())

    def test_creation_soul_description_and_no_skill(self):
        r = self.run_install("--create-profiles", env={"ISSUE_FLOW_MODEL_STANDARD": "std-m"})
        self.assertEqual(r.returncode, 0, r.stderr + r.stdout)
        creates = [c for c in self.calls() if " profile create %s " % CHALLENGER in c]
        self.assertEqual(len(creates), 1)
        self.assertIn(self.DESCRIPTIONS[CHALLENGER], creates[0])
        self.assertEqual((self.profile(CHALLENGER) / "SOUL.md").read_bytes(),
                         (self.repo / "profiles" / CHALLENGER / "SOUL.md").read_bytes())
        self.assertEqual(list((self.profile(CHALLENGER) / "skills").iterdir()), [])
        line = self.summary(r, CHALLENGER)
        self.assertIn("skill=- skills=- soul=installed", line)
        self.assertIn("profile=created", line)
        self.assertIn("tools=set", line)

    def test_a_missing_soul_stops_the_run_before_any_change(self):
        self.make_profiles()
        (self.repo / "profiles" / CHALLENGER / "SOUL.md").unlink()
        before = snapshot(self.home)
        r = self.run_install()
        self.assertNotEqual(r.returncode, 0)
        self.assertIn("missing %s" % (self.repo / "profiles" / CHALLENGER / "SOUL.md"), r.stderr)
        self.assertEqual(snapshot(self.home), before)
        self.assertEqual(self.calls(), [])

    def test_challenger_has_the_toolsets_of_if_architect_2(self):
        self.make_profiles()
        self.assertEqual(self.run_install().returncode, 0)
        self.assertEqual(self.tool_state(CHALLENGER), self.tool_state(ARCHITECT2))
        self.assertEqual(self.tool_state(CHALLENGER)["clarify"], "disabled")

    def test_challenger_has_the_read_only_guard_and_not_the_planning_guard(self):
        self.make_profiles()
        r = self.run_install()
        cfg = (self.profile(CHALLENGER) / "config.yaml").read_text()
        self.assertIn("readonly-guard.py", cfg)
        self.assertNotIn("planning-guard", cfg)
        self.assertFalse((self.hooks(CHALLENGER) / "planning-guard.py").exists())
        self.assertTrue((self.hooks(CHALLENGER) / "readonly-guard.py").is_file())
        self.assertIn("guard=installed,registered", self.summary(r, CHALLENGER))

    def test_challenger_gets_two_config_set_calls_with_the_defaults(self):
        r = self.run_install("--create-profiles", env={"ISSUE_FLOW_MODEL_STANDARD": "std-m"})
        self.assertEqual(r.returncode, 0, r.stderr + r.stdout)
        home = self.profile(CHALLENGER)
        self.assertEqual(self.model_calls(CHALLENGER), ["HERMES_HOME=%s config set model.default %s" % (home, CH_MODEL),
                                                        "HERMES_HOME=%s config set model.provider %s" % (home, CH_PROVIDER)])
        cfg = (home / "config.yaml").read_text()
        self.assertIn("model.default: " + CH_MODEL, cfg)
        self.assertIn("model.provider: " + CH_PROVIDER, cfg)
        self.assertNotIn("std-m", cfg)
        self.assertIn("model=" + CH_ID, self.summary(r, CHALLENGER))
        self.assertFalse([c for c in self.calls() if " config set model " in c and str(home) in c])

    def test_challenger_values_come_from_its_own_variables(self):
        env = {"ISSUE_FLOW_CHALLENGER_PROVIDER": "prov-x", "ISSUE_FLOW_CHALLENGER_MODEL": "mod-y",
               "ISSUE_FLOW_ARCHITECT_2_PROVIDER": "prov-a", "ISSUE_FLOW_ARCHITECT_2_MODEL": "mod-a"}
        r = self.run_install("--create-profiles", env=env)
        self.assertEqual(r.returncode, 0, r.stderr + r.stdout)
        home = self.profile(CHALLENGER)
        self.assertEqual(self.model_calls(CHALLENGER), ["HERMES_HOME=%s config set model.default mod-y" % home,
                                                        "HERMES_HOME=%s config set model.provider prov-x" % home])
        self.assertIn("model=prov-x/mod-y", self.summary(r, CHALLENGER))
        home2 = self.profile(ARCHITECT2)     # the output for the existing role does not change
        self.assertEqual(self.model_calls(ARCHITECT2), ["HERMES_HOME=%s config set model.default mod-a" % home2,
                                                        "HERMES_HOME=%s config set model.provider prov-a" % home2])
        self.assertIn("model=prov-a/mod-a", self.summary(r, ARCHITECT2))

    def test_the_architect_2_variables_do_not_reach_the_challenger_and_the_reverse(self):
        r = self.run_install("--create-profiles", env={"ISSUE_FLOW_CHALLENGER_MODEL": "mod-y"})
        self.assertIn("model=%s/mod-y" % CH_PROVIDER, self.summary(r, CHALLENGER))
        self.assertIn("model=" + A2_ID, self.summary(r, ARCHITECT2))

    def test_an_empty_variable_means_the_default(self):
        r = self.run_install("--create-profiles", env={"ISSUE_FLOW_CHALLENGER_PROVIDER": "", "ISSUE_FLOW_CHALLENGER_MODEL": ""})
        self.assertIn("model=" + CH_ID, self.summary(r, CHALLENGER))

    def test_a_failing_config_set_is_reported_with_both_commands(self):
        r = self.run_install("--create-profiles", env={"FAKE_CONFIG_FAIL": "1"})
        self.assertEqual(r.returncode, 0, r.stderr + r.stdout)
        self.assertIn("model=FAILED:" + CH_ID, self.summary(r, CHALLENGER))
        self.assertIn("%s: ACTION NEEDED: setting the model failed" % CHALLENGER, r.stdout)
        self.assertIn("-p if-challenger config set model.default " + CH_MODEL, r.stdout)
        self.assertIn("-p if-challenger config set model.provider " + CH_PROVIDER, r.stdout)

    def test_a_second_run_changes_nothing_and_sets_nothing(self):
        self.assertEqual(self.run_install("--create-profiles").returncode, 0)
        before, n = snapshot(self.home), len(self.other_calls())
        r = self.run_install("--create-profiles")
        self.assertEqual(snapshot(self.home), before)
        self.assertEqual([c for c in self.other_calls()[n:] if " config " in c], [])
        self.assertIn("guard=unchanged,registered", self.summary(r, CHALLENGER))
        self.assertIn("model=-", self.summary(r, CHALLENGER))

    def test_dry_run_changes_nothing_and_reports_both_steps(self):
        r = self.run_install("--dry-run", "--create-profiles")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(list(self.home.rglob("*")), [])
        self.assertEqual(self.all_calls(), [])
        self.assertIn("[dry-run] if-challenger: create profile", r.stdout)
        self.assertIn("[dry-run] if-challenger: set model: HERMES_HOME=%s %s config set model.default %s;"
                      % (self.profile(CHALLENGER), FAKE, CH_MODEL), r.stdout)
        self.assertIn("config set model.provider " + CH_PROVIDER, r.stdout)
        self.assertIn("model=would-set:" + CH_ID, self.summary(r, CHALLENGER))

    def test_uninstall_removes_the_guard_file_and_keeps_the_soul(self):
        self.make_profiles()
        self.run_install()
        r = self.run_install("--uninstall")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertFalse((self.hooks(CHALLENGER) / "readonly-guard.py").exists())
        self.assertTrue((self.profile(CHALLENGER) / "SOUL.md").is_file())
        self.assertIn("guard=removed,config-entry-remains", self.summary(r, CHALLENGER))
        r = self.run_install("--uninstall")
        self.assertIn("if-challenger", r.stdout)

    def test_uninstall_of_an_absent_profile(self):
        self.assertIn("SUMMARY %s: profile=absent" % CHALLENGER, self.run_install("--uninstall").stdout)

    def test_help_and_closing_notes_name_the_challenger(self):
        out = self.run_install("--help").stdout
        for text in (CHALLENGER, "ISSUE_FLOW_CHALLENGER_PROVIDER", "ISSUE_FLOW_CHALLENGER_MODEL", "key challenger of models.json"):
            self.assertIn(text, out)
        self.make_profiles()
        r = self.run_install()
        for cmd in ("config set hooks_auto_accept true", "hooks doctor"):
            self.assertIn("HERMES_HOME=%s %s %s" % (self.profile(CHALLENGER), FAKE, cmd), r.stdout, cmd)
        self.assertIn("if-challenger", r.stdout.split("A running gateway")[1])
        self.assertIn("ISSUE_FLOW_CHALLENGER_PROVIDER", r.stdout)


class DefaultModels(InstallBase):
    """Contract 12.39: the default provider and model of the two roles come from models.json."""

    INVENTED = {"architect2": {"model": "file-model-a", "provider": "file-prov-a"},
                "challenger": {"model": "file-model-c", "provider": "file-prov-c"}}

    def write_models(self, defaults):
        (self.repo / "models.json").write_text(json.dumps({"version": 1, "defaults": defaults}))

    def model_calls(self, role):
        return [c for c in self.calls() if c.startswith("HERMES_HOME=%s " % self.profile(role)) and " config set model" in c]

    def two_calls(self, role, provider, model):
        home = self.profile(role)
        return ["HERMES_HOME=%s config set model.default %s" % (home, model),
                "HERMES_HOME=%s config set model.provider %s" % (home, provider)]

    def test_the_two_defaults_come_from_models_json(self):
        self.write_models(self.INVENTED)
        r = self.run_install("--create-profiles")
        self.assertEqual(r.returncode, 0, r.stderr + r.stdout)
        self.assertEqual(self.model_calls(ARCHITECT2), self.two_calls(ARCHITECT2, "file-prov-a", "file-model-a"))
        self.assertEqual(self.model_calls(CHALLENGER), self.two_calls(CHALLENGER, "file-prov-c", "file-model-c"))

    def test_the_environment_variables_win_over_models_json(self):
        self.write_models(self.INVENTED)
        env = {"ISSUE_FLOW_%s_%s" % (role, what): "env-%s-%s" % (role, what)
               for role in ("ARCHITECT_2", "CHALLENGER") for what in ("PROVIDER", "MODEL")}
        r = self.run_install("--create-profiles", env=env)
        self.assertEqual(r.returncode, 0, r.stderr + r.stdout)
        self.assertEqual(self.model_calls(ARCHITECT2),
                         self.two_calls(ARCHITECT2, "env-ARCHITECT_2-PROVIDER", "env-ARCHITECT_2-MODEL"))
        self.assertEqual(self.model_calls(CHALLENGER),
                         self.two_calls(CHALLENGER, "env-CHALLENGER-PROVIDER", "env-CHALLENGER-MODEL"))

    def assert_stops_before_any_write(self, message):
        self.make_profiles()
        before = snapshot(self.home)
        env = {"ISSUE_FLOW_ARCHITECT_2_MODEL": "m", "ISSUE_FLOW_CHALLENGER_MODEL": "m"}
        for args in ((), ("--create-profiles",), ("--dry-run",)):
            r = self.run_install(*args, env=env)
            self.assertEqual((r.returncode, r.stdout, r.stderr), (1, "", message), args)
        self.assertEqual(snapshot(self.home), before)
        self.assertEqual(self.all_calls(), [])

    def test_an_install_without_models_json_stops_before_any_write(self):
        (self.repo / "models.json").unlink()
        self.assert_stops_before_any_write("install.sh: missing %s\n" % (self.repo / "models.json"))

    def test_a_models_json_that_is_not_json_stops_before_any_write(self):
        (self.repo / "models.json").write_text("x")
        self.assert_stops_before_any_write(
            "install.sh: cannot read the default models from %s: Expecting value: line 1 column 1 (char 0)\n"
            % (self.repo / "models.json"))

    def test_a_models_json_without_a_default_stops_before_any_write(self):
        for value in (None, {}, {"model": "m"}, {"model": "m", "provider": ""}, {"model": "a\nb", "provider": "p"}):
            with self.subTest(value=value):
                self.write_models(dict(self.INVENTED, challenger=value))
                r = self.run_install()
                self.assertEqual((r.returncode, r.stdout, r.stderr), (1, "",
                                 "install.sh: cannot read the default models from %s: "
                                 "no model and provider for challenger\n" % (self.repo / "models.json")))
        self.assertEqual(list(self.home.rglob("*")), [])

    def test_uninstall_and_the_dashboard_plugin_do_not_need_models_json(self):
        (self.repo / "models.json").unlink()
        for args in (("--uninstall",), ("--dashboard-plugin",)):
            r = self.run_install(*args)
            self.assertEqual((r.returncode, r.stderr), (0, ""), args)

    def test_help_names_the_two_keys(self):
        out = self.run_install("--help").stdout
        for key in ("architect2", "challenger"):
            self.assertIn("default: the model of key %s of models.json" % key, out)
            self.assertIn("default: the provider of key %s of models.json" % key, out)


class ChecksUnderLoad(InstallBase):
    """Contract 12.40: a check gives the same answer when its input is longer than a pipe buffer.

    The match stands in the first lines and several hundred kilobytes follow it. A reader that ends
    at the match then breaks the pipe of the writer on every run, not only under load.
    """

    LINES = 50000

    def setUp(self):
        super().setUp()
        # `tools_state` has a `local out`. When the caller exports `out`, bash exports the local too,
        # and a list this long is then too big for the environment of the next command.
        self.env.pop("out", None)

    def test_a_long_toolset_list_reads_the_toolsets_that_are_set_as_set(self):
        self.make_profiles()
        env = {"FAKE_TOOLS_PAD": str(self.LINES)}
        first = self.run_install(env=env)
        self.assertEqual(first.returncode, 0, first.stderr)
        self.assertNotIn("toolsets NOT set as intended", first.stdout)
        n = len(self.calls())
        r = self.run_install(env=env)
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual([c for c in self.calls()[n:] if " tools " in c], [])
        for role in ALL_ROLES:
            self.assertIn("%s: toolsets unchanged" % role, r.stdout.splitlines())

    def test_a_long_config_reads_the_registered_interview_guard_as_registered(self):
        self.make_profiles()
        self.assertEqual(self.run_install().returncode, 0)
        config = self.profile(INTERVIEWER) / "config.yaml"
        with config.open("a") as fh:
            fh.write("# planning-guard.py\n" * self.LINES)
        before, n = snapshot(self.home), len(self.calls())
        r = self.run_install()
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn("if-interviewer: interview guard already registered in config.yaml", r.stdout.splitlines())
        self.assertEqual([c for c in self.calls()[n:] if " config " in c], [])
        self.assertEqual(snapshot(self.home), before)


def content(root):
    """Everything under root without the times: relative path -> (kind, bytes, mode)."""
    return {rel: (kind, data, mode) for rel, (kind, data, _, mode) in snapshot(root).items()}


def file_times(root):
    return {rel: times for rel, (kind, _, times, _) in snapshot(root).items() if kind == "file"}


def sha256(path):
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def entry_sum(entry):
    """The checksum of a guard entry in applied.json: canonical JSON, with sorted keys and no spaces."""
    return hashlib.sha256(json.dumps(entry, sort_keys=True, separators=(",", ":")).encode()).hexdigest()


def skill_sum(files):
    """The checksum of a skill in applied.json (contract 12.82), from path -> (kind, content)."""
    rows = sorted([rel, kind, hashlib.sha256(data).hexdigest()] for rel, (kind, data) in files.items())
    return hashlib.sha256(json.dumps(rows, separators=(",", ":")).encode()).hexdigest()


class OneRunBase(InstallBase):
    """Contract 12.65. The source is a Git checkout, as Hermes and a clone make it."""

    RESTART = "Restart the gateway: the Python files of a plugin changed."
    NO_RESTART = "No restart is needed."
    STOPPED = "install.sh: stopped, nothing was changed: "

    def setUp(self):
        super().setUp()
        self.applied = self.home / "issue-flow" / "applied.json"
        self.plugin = self.home / "plugins" / "issue-flow-projects"
        self.git("init", "-q", "-b", "main")
        self.sha = self.commit()

    def git(self, *args):
        env = dict(os.environ, GIT_CONFIG_GLOBAL="/dev/null", GIT_CONFIG_SYSTEM="/dev/null", GIT_AUTHOR_NAME="T",
                   GIT_AUTHOR_EMAIL="t@example.com", GIT_COMMITTER_NAME="T", GIT_COMMITTER_EMAIL="t@example.com")
        r = subprocess.run(["git", "-C", str(self.repo), *args], capture_output=True, text=True, env=env)
        self.assertEqual(r.returncode, 0, r.stderr)
        return r.stdout.strip()

    def commit(self):
        self.git("add", "-A")
        self.git("commit", "-q", "--allow-empty", "-m", "x")
        return self.git("rev-parse", "HEAD")

    def edit(self, rel, text="\nchanged\n"):
        path = self.repo / rel
        path.write_text(path.read_text() + text)

    def ok(self, *args, env=None):
        r = self.run_install(*args, env=env)
        self.assertEqual((r.returncode, r.stderr), (0, ""), r.stdout)
        return r.stdout

    def approve(self, *roles):
        """The allowlist that Hermes writes when an operator approves the guard of a profile. Without a role: all of them,
        and the plugin for the Discord channels is enabled. Then no step is left to do."""
        for role in roles or GATEWAY_ROLES:
            (self.profile(role) / "shell-hooks-allowlist.json").write_text(json.dumps({"approvals": [
                {"event": "pre_tool_call", "command": entry["command"],
                 "approved_at": "2026-12-26T14:00:00Z", "script_mtime_at_approval": None}
                for entry in [self.guard_entry(role)] + [self.read_entry(role)] * (role in READERS)]}))
        if not roles:
            self.set_plugins(enabled=[CHANNELS])

    def set_plugins(self, **lists):
        """The lists `enabled` and `disabled` of the plugins of the PM profile, as `hermes plugins` writes them."""
        config = self.profile(PM) / "config.yaml"
        lines = [l for l in config.read_text().splitlines() if not l.startswith("plugins.")] if config.exists() else []
        config.write_text("".join(l + "\n" for l in lines + ["plugins.%s: %s" % (key, json.dumps(names))
                                                            for key, names in lists.items()]))

    def last_line(self, *args):
        return self.ok(*args).splitlines()[-1]

    def done_line(self, sha, restart):
        """The last line of a run that succeeded, with the version of the plugin.yaml of the source (contract 12.155)."""
        version = projects_version((self.repo / "plugin.yaml").read_text(encoding="utf-8"))
        return "issue-flow v%s (%s) is installed. %s" % (version, sha[:7], restart)

    def executable(self, name, text):
        path = self.tmp / name
        path.write_text(text)
        path.chmod(0o755)
        return path

    def read_sums(self):
        """What applied.json has for the tracker-read guard. Its key has the profile and `+read`."""
        return {role + "+read": entry_sum(self.read_entry(role)) for role in READERS}

    def source_souls(self):
        return {role: sha256(self.repo / "profiles" / role / "SOUL.md") for role in ALL_ROLES}

    def guard_entry(self, role):
        """The entry of hooks.pre_tool_call that the real repository gives to a profile."""
        name = "readonly-guard.py" if role in GUARDED else "planning-guard.py"
        return {"matcher": READONLY_MATCHER if role in GUARDED else PLANNING_MATCHER,
                "command": "python3 %s%s" % (self.profile(role) / "hooks" / name, " --interview" if role == INTERVIEWER else ""),
                "timeout": 10, "fail_closed": True}

    def source_skill(self, name):
        """What install.sh makes of a skill of the repository: path -> (kind, content)."""
        folder, files = self.repo / "skills" / name, {}
        for path in folder.rglob("*"):
            if path.is_file():
                files[str(path.relative_to(folder))] = ("exec" if os.access(path, os.X_OK) else "file", path.read_bytes())
        for shared in SHARED:
            files["references/" + shared] = ("file", (self.repo / "references" / shared).read_bytes())
        for rel, (kind, data) in files.items():
            if rel.endswith(".md") and rel.count("/") == 0:
                files[rel] = (kind, data.replace(b"../../references/", b"references/"))
            elif rel.endswith(".md") and Path(rel).parent.name == "references":
                files[rel] = (kind, data.replace(b"../../../references/", b""))
        if name == "issue-flow-worker":
            script = self.repo / "skills" / "issue-flow-pm" / "scripts" / "gitea-ci-watch.sh"
            files["scripts/gitea-ci-watch.sh"] = ("exec", script.read_bytes())
            files["scripts/trusted_text.py"] = ("file", (script.parent / "trusted_text.py").read_bytes())
        return files

    def source_sums(self, skills=None):
        """The key skillSums for the skills of the repository, by profile."""
        return {role: {name: skill_sum(self.source_skill(name)) for name in names}
                for role, names in (ROLE_SKILLS if skills is None else skills).items()}

    def finished(self, commit, **keys):
        """The whole applied.json of a finished run without its time, when nobody edited anything."""
        guards = {role: entry_sum(self.guard_entry(role)) for role in GUARDED + (PM, INTERVIEWER)}
        guards.update(self.read_sums())
        return dict({"version": 1, "commit": commit, "souls": self.source_souls(), "guards": guards,
                     "skills": ROLE_SKILLS, "skillSums": self.source_sums(keys.get("skills"))}, **keys)


class AllInOneRun(OneRunBase):
    """--all does the work of the two runs, and applied.json says what is installed."""

    def test_all_leaves_the_tree_of_the_two_runs_and_applied_json(self):
        self.ok("--create-profiles")
        self.ok("--dashboard-plugin")
        two = content(self.home)
        self.assertNotIn("issue-flow/applied.json", two)
        # config.yaml holds the path of the home, so the second home gets the same path
        self.home.rename(self.tmp / "first-home")
        self.home.mkdir()
        self.ok("--all", "--create-profiles")
        one = content(self.home)
        self.assertEqual(one.pop("issue-flow/applied.json")[0], "file")
        self.assertEqual(one, two)
        times = file_times(self.home)
        self.ok("--all")
        again = content(self.home)
        again.pop("issue-flow/applied.json")
        self.assertEqual(again, two)
        after = file_times(self.home)
        times.pop("issue-flow/applied.json"), after.pop("issue-flow/applied.json")
        self.assertEqual(after, times)

    def assert_applied(self, commit, souls):
        got = json.loads(self.applied.read_text())
        self.assertRegex(got["appliedAt"], r"\A\d{4}-\d\d-\d\dT\d\d:\d\d:\d\dZ\Z")
        self.assertEqual(got, dict(self.finished(commit, souls=souls), appliedAt=got["appliedAt"]))

    def test_applied_json_has_the_commit_and_the_checksum_of_each_soul(self):
        self.ok("--all", "--create-profiles")
        self.assert_applied(self.sha, self.source_souls())

    def test_a_source_that_is_no_clean_checkout_has_no_commit(self):
        self.make_profiles()
        self.edit("skills/issue-flow-pm/SKILL.md")
        with self.subTest("a changed file"):
            self.assertEqual(self.last_line("--all"), "issue-flow without a commit is installed. " + self.RESTART)
            self.assert_applied(None, self.source_souls())
        self.git("checkout", "-q", "--", ".")
        (self.repo / "skills" / "issue-flow-pm" / "new.md").write_text("x\n")
        with self.subTest("a new file"):
            self.assertEqual(self.last_line("--all"), "issue-flow without a commit is installed. " + self.NO_RESTART)
            self.assert_applied(None, self.source_souls())
        (self.repo / ".git").rename(self.tmp / "git-folder")
        with self.subTest("no checkout"):
            self.ok("--all")
            self.assert_applied(None, self.source_souls())
        subprocess.run(["git", "init", "-q", str(self.tmp)], check=True)
        (self.tmp / ".gitignore").write_text("*\n")
        with self.subTest("a copy inside another repository"):
            self.ok("--all")
            self.assert_applied(None, self.source_souls())

    def test_a_commit_that_moves_during_all_is_not_recorded(self):
        self.make_profiles()
        real = shutil.which("git")
        (self.tmp / "bin").mkdir()
        self.executable("bin/git", "#!/bin/sh\nout=\"$(%s \"$@\")\" || exit $?\ncase \"$*\" in *'--verify HEAD')\n"
                        "  if [ -e '%s/seen' ]; then echo %s; exit 0; fi; touch '%s/seen' ;; esac\n"
                        "[ -z \"$out\" ] || echo \"$out\"\n" % (real, self.tmp, "b" * 40, self.tmp))
        self.ok("--all", env={"PATH": "%s:%s" % (self.tmp / "bin", os.environ["PATH"])})
        self.assertTrue((self.tmp / "seen").exists())
        self.assert_applied(None, self.source_souls())

    def test_the_two_older_uninstalls_leave_applied_json_alone(self):
        self.ok("--all", "--create-profiles")
        before = snapshot(self.home)["issue-flow/applied.json"]
        self.ok("--uninstall")
        self.ok("--uninstall", "--dashboard-plugin")
        self.assertEqual(snapshot(self.home)["issue-flow/applied.json"], before)

    def test_all_keeps_a_soul_that_differs_and_its_older_checksum(self):
        self.ok("--all", "--create-profiles")
        old = self.source_souls()
        self.edit("profiles/if-pm/SOUL.md")
        kept = self.profile("if-pm") / "SOUL.md"
        before = kept.read_bytes()
        self.assertIn("if-pm: SOUL.md kept: %s is non-empty and differs from profiles/if-pm/SOUL.md "
                      "(use --force-soul to overwrite)" % kept, self.ok("--all").splitlines())
        self.assertEqual(kept.read_bytes(), before)
        self.assert_applied(None, old)
        self.ok("--all", "--force-soul")
        self.assert_applied(None, self.source_souls())

    def test_a_kept_soul_without_an_older_checksum_has_none(self):
        self.make_profiles()
        (self.profile("if-qa") / "SOUL.md").write_text("mine\n")
        self.ok("--all")
        souls = self.source_souls()
        del souls["if-qa"]
        self.assert_applied(self.sha, souls)

    def test_uninstall_with_all_removes_applied_json_and_both_parts(self):
        self.ok("--all", "--create-profiles")
        before = snapshot(self.home)
        out = self.ok("--all", "--uninstall", "--dry-run")
        self.assertEqual(snapshot(self.home), before)
        self.assertEqual(out.splitlines()[-1], "[dry-run] remove %s" % self.applied)
        self.assertEqual(self.last_line("--all", "--uninstall"), "remove %s" % self.applied)
        self.assertEqual(list((self.home / "issue-flow").iterdir()), [])
        self.assertEqual(list((self.home / "plugins").iterdir()), [])
        for role in ROLES:
            self.assertEqual(list((self.profile(role) / "skills").iterdir()), [], role)

    def test_uninstall_with_all_on_an_empty_home_leaves_it_empty(self):
        self.ok("--all", "--uninstall")
        self.assertEqual(list(self.home.rglob("*")), [])

    def test_a_dry_run_changes_nothing(self):
        out = self.ok("--all", "--create-profiles", "--dry-run")
        self.assertEqual(list(self.home.rglob("*")), [])
        self.assertEqual(self.all_calls(), [])
        self.assertEqual(out.splitlines()[-1], "[dry-run] write %s" % self.applied)

    def test_all_without_the_profiles_stops_as_the_run_for_the_roles(self):
        r = self.run_install("--all")
        self.assertEqual((r.returncode, r.stdout, r.stderr), (1, "", self.run_install().stderr))
        self.assertEqual(list(self.home.rglob("*")), [])

    FAILED = "install.sh: the files are in place, but a call of hermes failed. Run it again. "

    def test_a_failed_call_of_hermes_leaves_no_commit_and_the_next_run_does_it_again(self):
        self.make_profiles()
        for name in ("FAKE_TOOLS_FAIL", "FAKE_CONFIG_FAIL"):
            with self.subTest(name):
                (self.profile("if-qa") / "config.yaml").unlink(missing_ok=True)      # so there is a guard to register
                r = self.run_install("--all", env={name: "1"})
                self.assertEqual((r.returncode, r.stderr.splitlines()[-1]), (1, self.FAILED + self.RESTART[:-1]))
                got = json.loads(self.applied.read_text())
                self.assertEqual((got["commit"], got["unfinished"]["restart"]), (None, True))
        self.assertEqual(self.last_line("--all"), self.done_line(self.sha, self.RESTART))
        self.assert_applied(self.sha, self.source_souls())

    def stand_in(self, name, text):
        """A command on PATH before the real one. REAL in the text is the path of the real one."""
        (self.tmp / "bin").mkdir(exist_ok=True)
        self.executable("bin/" + name, "#!/bin/sh\n" + text.replace("REAL", shutil.which(name)))
        return {"PATH": "%s:%s" % (self.tmp / "bin", os.environ["PATH"])}

    def test_a_creation_that_fails_halfway_leaves_no_new_profile_with_the_soul_of_hermes(self):
        hermes = self.executable("hermes", "#!/bin/sh\ncase \"$*\" in\n"
                                 "  '-p default profile create if-qa '*) [ -e '%s/again' ] || { touch '%s/again'; exit 1; } ;;\nesac\n"
                                 "'%s' \"$@\" || exit $?\ncase \"$*\" in\n"
                                 "  '-p default profile create '*) echo 'the default of Hermes' > \"$HERMES_HOME/profiles/$5/SOUL.md\" ;;\nesac\n"
                                 % (self.tmp, self.tmp, FAKE))
        env = {"ISSUE_FLOW_HERMES_BIN": str(hermes), "ISSUE_FLOW_MODEL_STANDARD": "std-m"}
        r = self.run_install("--all", "--create-profiles", env=env)
        self.assertEqual((r.returncode, r.stderr), (1, "install.sh: '%s profile create if-qa' failed\n" % hermes))
        got = json.loads(self.applied.read_text())
        self.assertEqual((got["commit"], got["souls"], got["unfinished"]),
                         (None, {}, {"restart": True, "souls": self.source_souls(), "guards": self.finished(None)["guards"],
                                     "skills": ROLE_SKILLS, "skillSums": self.source_sums()}))
        self.ok("--all", "--create-profiles", env=env)
        for role in ALL_ROLES:
            self.assertEqual(sha256(self.profile(role) / "SOUL.md"), self.source_souls()[role], role)
            if role in CARD_ROLES:
                self.assertIn("model: std-m\n", (self.profile(role) / "config.yaml").read_text(), role)
        self.assert_applied(self.sha, self.source_souls())

    def test_a_file_system_without_locks_stops_the_run(self):
        env = self.stand_in("python3", '[ "$1 $2" != "- 9" ] || exit 2\nexec REAL "$@"\n')
        r = self.run_install("--all", "--create-profiles", env=env)
        self.assertEqual((r.returncode, r.stdout, r.stderr),
                         (3, "", self.STOPPED + "%s/issue-flow/.install.lock cannot be locked on this file system\n" % self.home))
        self.assertEqual(list(self.home.rglob("*")), [])

    def test_a_build_folder_that_another_run_sweeps_is_replaced_by_a_new_one(self):
        env = self.stand_in("python3", "if [ \"$1 $2\" = '- 8' ] && [ ! -e '%s/swept' ]; then touch '%s/swept'; rm -r \"$3\"; exit 1; fi\n"
                                       "exec REAL \"$@\"\n" % (self.tmp, self.tmp))
        self.ok("--all", "--create-profiles", env=env)
        self.assertTrue((self.tmp / "swept").exists())
        self.assert_applied(self.sha, self.source_souls())
        self.assertEqual(list(self.home.glob(".issue-flow-install.*")), [])

    def test_a_build_folder_that_cannot_be_removed_does_not_fail_the_run(self):
        self.make_profiles()
        env = self.stand_in("rm", "case \"$*\" in *' %s/.issue-flow-install.'*) exit 1 ;; esac\nexec REAL \"$@\"\n" % self.home)
        self.ok("--all", env=env)
        self.assert_applied(self.sha, self.source_souls())

    def test_options_that_do_not_go_together(self):
        file = str(self.executable("file", "#!/bin/sh\n"))
        both = "install.sh: --all and --update include --dashboard-plugin; leave it out\n"
        update = "install.sh: --update does not take --create-profiles, --force-soul or --uninstall\n"
        for args, text in (
                (("--all", "--dashboard-plugin"), both), (("--update", "--dashboard-plugin"), both),
                (("--update", "--force-soul"), update), (("--update", "--create-profiles"), update),
                (("--update", "--uninstall"), update),
                (("--before-write", file), "install.sh: --before-write works only with --update\n"),
                (("--all", "--before-write", file), "install.sh: --before-write works only with --update\n"),
                (("--update", "--before-write"), "install.sh: --before-write needs a file\n"),
                (("--update", "--before-write", "/no/file"),
                 "install.sh: --before-write: not an executable file: /no/file\n")):
            with self.subTest(args=args):
                r = self.run_install(*args)
                self.assertEqual((r.returncode, r.stdout, r.stderr), (1, "", text))
        self.assertEqual(list(self.home.rglob("*")), [])

    def test_the_help_names_the_new_options_and_the_file(self):
        out = self.ok("--help")
        for text in ("  --all  ", "  --update  ", "  --before-write FILE  ", "<target>/issue-flow/applied.json"):
            self.assertIn(text, out)


class VersionInTheLastLine(OneRunBase):
    """The last line of --all and --update names the version of the plugin.yaml of the source (contract 12.155)."""

    def source_with(self, line):
        """A new commit whose top plugin.yaml has `line` as its version line. None: no such line."""
        lines = ["name: issue-flow", line, 'description: "x"']
        (self.repo / "plugin.yaml").write_text("".join(l + "\n" for l in lines if l is not None))
        return self.commit()

    def test_all_and_update_name_the_version_of_the_source(self):
        self.make_profiles()
        sha = self.source_with('version: "7.8.9"')
        self.assertEqual(self.last_line("--all"), "issue-flow v7.8.9 (%s) is installed. %s" % (sha[:7], self.RESTART))
        sha = self.source_with('version: "7.8.10"')
        self.assertEqual(self.last_line("--update"),
                         "issue-flow v7.8.10 (%s) is installed. %s" % (sha[:7], self.NO_RESTART))

    def test_install_sh_and_projects_py_read_the_same_version_lines(self):
        self.make_profiles()
        self.ok("--all")
        for line, version in (('version: "0.1.0"', "0.1.0"), ("version: 0.1.0", None), ("version: '0.1.0'", None),
                              ('version: "0.1"', None), ('version: "0.1.0" # x', None),
                              ('  version: "0.1.0"', None), (None, None)):
            with self.subTest(line=line):
                sha = self.source_with(line)
                self.assertEqual(projects_version((self.repo / "plugin.yaml").read_text()), version)
                name = "v%s (%s)" % (version, sha[:7]) if version else sha[:7]
                self.assertEqual(self.last_line("--all"), "issue-flow %s is installed. %s" % (name, self.NO_RESTART))

    def test_a_source_whose_plugin_yaml_cannot_be_read_names_the_commit_alone(self):
        self.make_profiles()
        (self.repo / "plugin.yaml").unlink()
        sha = self.commit()
        self.assertEqual(self.last_line("--all"), "issue-flow %s is installed. %s" % (sha[:7], self.RESTART))

    def test_a_line_without_a_commit_has_no_version(self):
        self.make_profiles()
        self.source_with('version: "7.8.9"')
        self.edit("skills/issue-flow-pm/SKILL.md")          # a change without a commit
        self.assertEqual(self.last_line("--all"), "issue-flow without a commit is installed. " + self.RESTART)


class Update(OneRunBase):
    """--update: --all for a run without a person."""

    def setUp(self):
        super().setUp()
        self.ok("--all", "--create-profiles")
        self.approve()
        self.log.unlink()

    def assert_stops(self, text, *args, option="--update"):
        """Exit 3, the one line, no output, no call of hermes but the reads of the guard entries, and the same tree."""
        before = content(self.home)
        r = self.run_install(option, *args)
        self.assertEqual((r.returncode, r.stdout, r.stderr), (3, "", self.STOPPED + text + "\n"))
        self.assertEqual(content(self.home), before)
        self.assertEqual([c for c in self.other_calls() if " config get --json hooks.pre_tool_call" not in c], [])

    def marker(self):
        """A --before-write file that notes that it ran."""
        return self.executable("marker", "#!/bin/sh\ntouch '%s/ran'\n" % self.tmp)

    def new_version(self):
        self.edit("skills/issue-flow-pm/SKILL.md")
        self.sha = self.commit()

    # ---- the stops
    def test_stops_when_another_run_is_at_work(self):
        lock = self.home / "issue-flow" / ".install.lock"
        lock.mkdir()
        self.new_version()
        fd = os.open(lock, os.O_RDONLY)
        try:
            fcntl.flock(fd, fcntl.LOCK_EX)
            for option in ("--update", "--all"):
                self.assert_stops("another run of install.sh is at work", option=option)
        finally:
            os.close(fd)
        self.ok("--update")        # the folder that a killed run left is no lock
        self.assertFalse(lock.exists())

    def test_the_lock_of_the_registry_does_not_stop_it(self):
        fd = os.open(self.home / "issue-flow", os.O_RDONLY)      # projects.py, registry_lock
        try:
            fcntl.flock(fd, fcntl.LOCK_EX)
            self.ok("--update")
        finally:
            os.close(fd)

    def test_stops_when_a_profile_is_missing(self):
        self.new_version()
        shutil.rmtree(self.profile("if-qa"))
        self.assert_stops("the profile if-qa is missing; run install.sh --all --create-profiles by hand")
        shutil.rmtree(self.profile("if-ux"))
        self.assert_stops("the profile if-ux, if-qa is missing; run install.sh --all --create-profiles by hand")

    def test_stops_without_a_target_and_does_not_make_it(self):
        gone = self.tmp / "no-home"
        r = self.run_install("--update", env={"HERMES_HOME": str(gone)})
        self.assertEqual((r.returncode, r.stdout, r.stderr),
                         (3, "", self.STOPPED + "the profile %s is missing; run install.sh --all --create-profiles by hand\n"
                          % ", ".join(ALL_ROLES)))
        self.assertFalse(gone.exists())

    def test_stops_when_the_source_is_no_checkout_without_changes(self):
        text = "the source is not a Git checkout without changes"
        self.edit("skills/issue-flow-pm/SKILL.md")
        self.assert_stops(text)
        self.git("checkout", "-q", "--", ".")
        (self.repo / ".git").rename(self.tmp / "git-folder")
        self.assert_stops(text)

    def test_stops_when_a_plugin_declares_something_new(self):
        for name, rel, add in (("issue-flow-projects", "plugin.yaml", "provides_tools:\n  - new_tool\n"),
                               ("issue-flow-channels", "plugin.yaml", "  - pre_tool_call\n"),
                               ("issue-flow-oversight", "plugin.yaml", "  other:\n    type: str\n")):
            with self.subTest(name):
                self.edit("plugins/%s/%s" % (name, rel), add)
                self.commit()
                self.assert_stops("plugins/%s/plugin.yaml declares something new; run install.sh --all by hand" % name,
                                  "--before-write", str(self.marker()))
                self.git("revert", "--no-edit", "HEAD")
        self.assertFalse((self.tmp / "ran").exists(), "the file runs after the checks")

    def test_stops_when_a_plugin_gets_a_desktop_half(self):
        folder = self.repo / "plugins" / "issue-flow-oversight" / "desktop"
        folder.mkdir()
        (folder / "plugin.js").write_text("// new\n")
        self.commit()
        self.assert_stops("plugins/issue-flow-oversight/plugin.yaml declares something new; run install.sh --all by hand")

    def test_stops_when_the_installed_plugin_yaml_cannot_be_compared(self):
        (self.plugin / "plugin.yaml").unlink()
        self.assert_stops("plugins/issue-flow-projects/plugin.yaml declares something new; run install.sh --all by hand")

    def test_a_new_version_and_description_declare_nothing_new(self):
        path = self.repo / "plugins" / "issue-flow-projects" / "plugin.yaml"
        path.write_text('name: issue-flow-projects\nversion: "99.0"\ndescription: >\n  Two lines\n\n  of text.\n')
        self.commit()
        self.ok("--update")
        self.assertEqual((self.plugin / "plugin.yaml").read_bytes(), path.read_bytes())

    def test_the_first_version_of_the_oversight_plugin_is_updated_without_a_person(self):
        """Contract 12.197: the SDK wants the tools in another order. `config.yaml` has the setting of the operator."""
        source = self.repo / "plugins" / "issue-flow-oversight"
        new = content(source)
        for name in ("__init__.py", "plugin.yaml"):
            shutil.copy(ROOT / "tests" / "fixtures" / "oversight-0.1.0" / name, source / name)
        self.commit()
        self.ok("--update")
        place = self.home / "plugins" / "issue-flow-oversight"
        self.assertIn('version: "0.1.0"', (place / "plugin.yaml").read_text())
        (self.home / "profiles" / "planner" / "plugins").mkdir(parents=True)
        (self.home / "profiles" / "planner" / "plugins" / "issue-flow-oversight").symlink_to(place)
        config = self.home / "profiles" / "planner" / "config.yaml"
        config.write_text("plugins:\n  enabled: [issue-flow-oversight]\n  entries:\n    issue-flow-oversight:\n"
                          "      settings:\n        profile: planner\n")
        before = config.read_bytes()
        self.git("checkout", "-q", self.sha, "--", "plugins")
        self.sha = self.commit()
        self.assertEqual(content(source), new)
        self.assertEqual(self.last_line("--update"), self.done_line(self.sha, self.RESTART))
        self.assertEqual(content(place), new)
        self.assertEqual(config.read_bytes(), before)

    def test_another_order_of_the_tools_declares_nothing_new_and_another_tool_does(self):
        path = self.repo / "plugins" / "issue-flow-oversight" / "plugin.yaml"
        text = path.read_text()
        tools = "  - issue_flow_parked_show\n  - issue_flow_request\n"
        self.assertIn(tools, text)
        path.write_text(text.replace(tools, "  - issue_flow_request\n  - issue_flow_parked_show\n"))
        self.commit()
        self.ok("--update")
        self.log.unlink()
        for other in ("  - issue_flow_request\n", tools + "  - new_tool\n", tools.replace("request", "other")):
            with self.subTest(other=other):
                path.write_text(text.replace(tools, other))
                self.commit()
                self.assert_stops("plugins/issue-flow-oversight/plugin.yaml declares something new; run install.sh --all by hand")

    def test_a_plugin_that_is_not_installed_is_no_stop(self):
        shutil.rmtree(self.plugin)
        self.assertEqual(self.last_line("--update"), self.done_line(self.sha, self.RESTART))
        self.assertTrue((self.plugin / "plugin.yaml").is_file())

    def test_stops_when_the_source_moves_during_the_run(self):
        self.new_version()
        move = self.executable("move", "#!/bin/sh\ncd '%s' && git -c user.name=T -c user.email=t@example.com "
                                       "commit -q --allow-empty -m moved\n" % self.repo)
        before, old = content(self.home), self.sha
        r = self.run_install("--update", "--before-write", str(move))
        new = self.git("rev-parse", "HEAD")
        self.assertNotEqual(new, old)
        self.assertEqual((r.returncode, r.stdout, r.stderr),
                         (3, "", self.STOPPED + "the source moved from %s to %s during the run\n" % (old[:7], new[:7])))
        self.assertEqual(content(self.home), before)

    def test_stops_when_the_source_is_gone_during_the_run(self):
        self.new_version()
        gone = self.executable("gone", "#!/bin/sh\nmv '%s' '%s'\n" % (self.repo, self.tmp / "away"))
        self.assert_stops("the source moved from %s to no commit during the run" % self.sha[:7], "--before-write", str(gone))

    def test_stops_when_the_file_before_the_write_does_not_exit_with_0(self):
        self.new_version()
        for code in (1, 7):
            file = self.executable("no", "#!/bin/sh\nexit %d\n" % code)
            self.assert_stops("%s ended with exit %d" % (file, code), "--before-write", str(file))

    # ---- a run that goes on
    def test_the_file_before_the_write_sees_the_old_tree_and_then_the_new_files_come(self):
        self.new_version()
        self.edit("plugins/issue-flow-projects/dashboard/plugin_api.py", "\n# changed\n")
        self.edit("hooks/readonly-guard.py", "\n# changed\n")
        self.edit("profiles/if-qa/SOUL.md")
        self.edit("scripts/projects.py", "\n# changed\n")
        self.sha = self.commit()
        copy = self.tmp / "seen-home"
        file = self.executable("look", "#!/bin/sh\necho \"arguments: $#\"\ncp -a '%s' '%s'\n" % (self.home, copy))
        before = content(self.home)
        out = self.ok("--update", "--before-write", str(file))
        self.assertEqual(out.splitlines()[0], "arguments: 0")
        seen = {rel: entry for rel, entry in content(copy).items()
                if not rel.startswith(".issue-flow-install.") and rel != "issue-flow/.install.lock"}
        self.assertEqual(seen, before)
        for place, source in ((self.installed(PM) / "SKILL.md", "skills/issue-flow-pm/SKILL.md"),
                              (self.plugin / "dashboard/plugin_api.py", "plugins/issue-flow-projects/dashboard/plugin_api.py"),
                              (self.profile("if-qa") / "hooks/readonly-guard.py", "hooks/readonly-guard.py"),
                              (self.profile("if-qa") / "SOUL.md", "profiles/if-qa/SOUL.md"),
                              (self.home / "issue-flow/projects.py", "scripts/projects.py")):
            self.assertEqual(place.read_bytes(), (self.repo / source).read_bytes().replace(b"../../references/", b"references/"),
                             source)
        self.assertEqual(json.loads(self.applied.read_text())["commit"], self.sha)

    def test_a_bare_name_before_the_write_is_a_file_and_not_a_command(self):
        self.executable("true", "#!/bin/sh\nexit 5\n")
        self.assert_stops("true ended with exit 5", "--before-write", "true")

    def test_a_dry_run_makes_the_checks_and_changes_nothing(self):
        self.new_version()
        before = snapshot(self.home)
        out = self.ok("--update", "--dry-run", "--before-write", str(self.marker()))
        self.assertEqual(snapshot(self.home), before)
        self.assertFalse((self.tmp / "ran").exists())
        self.assertEqual(out.splitlines()[0], "[dry-run] run %s/marker" % self.tmp)
        self.assertEqual(out.splitlines()[-1], "[dry-run] write %s" % self.applied)
        shutil.rmtree(self.profile("if-qa"))
        self.assert_stops("the profile if-qa is missing; run install.sh --all --create-profiles by hand", "--dry-run")

    def test_a_soul_with_the_recorded_checksum_is_replaced_and_an_edited_one_stays(self):
        old = self.source_souls()
        for role in ("if-pm", "if-qa"):
            self.edit("profiles/%s/SOUL.md" % role)
        self.commit()
        mine = self.profile("if-qa") / "SOUL.md"
        mine.write_text("mine\n")
        lines = self.ok("--update").splitlines()
        replaced = self.profile("if-pm") / "SOUL.md"
        self.assertEqual(replaced.read_bytes(), (self.repo / "profiles/if-pm/SOUL.md").read_bytes())
        self.assertIn("if-pm: overwritten SOUL.md -> %s" % replaced, lines)
        self.assertEqual(mine.read_text(), "mine\n")
        kept = ("if-qa: SOUL.md kept: %s is non-empty and differs from profiles/if-qa/SOUL.md "
                "(use --force-soul to overwrite)" % mine)
        self.assertIn(kept, lines)
        souls = dict(self.source_souls(), **{"if-qa": old["if-qa"]})
        self.assertNotEqual(souls["if-pm"], old["if-pm"])
        self.assertEqual(json.loads(self.applied.read_text())["souls"], souls)

    def test_without_a_readable_applied_json_a_soul_that_differs_stays(self):
        soul = self.profile(PM) / "SOUL.md"
        before = soul.read_bytes()
        self.edit("profiles/if-pm/SOUL.md")
        self.commit()
        for text in (None, "x", "[]", '{"souls": {"if-pm": 1}}', '{"souls": 1, "unfinished": {"souls": [], "restart": 1}}'):
            with self.subTest(text):
                self.applied.unlink()
                if text is not None:
                    self.applied.write_text(text)
                self.ok("--update")
                self.assertEqual(soul.read_bytes(), before)
                self.assertNotIn(PM, json.loads(self.applied.read_text())["souls"])

    def test_it_changes_no_profile_setting_and_prints_no_step_by_hand(self):
        self.new_version()
        out = self.ok("--update")
        self.assertEqual([c for c in self.calls() if " config get --json hooks.pre_tool_call" not in c], [])
        for text in ("ACTION NEEDED", "After install, by hand", "NOTE:"):
            self.assertNotIn(text, out)

    # ---- a run that stops halfway
    def record(self):
        """applied.json without its time."""
        got = json.loads(self.applied.read_text())
        self.assertRegex(got.pop("appliedAt"), r"\A\d{4}-\d\d-\d\dT\d\d:\d\d:\d\dZ\Z")
        return got

    def fail_halfway(self, restart):
        """A run whose last call of hermes fails, after all files are in place."""
        (self.profile(PM) / "fake-tools").unlink(missing_ok=True)
        r = self.run_install("--update", env={"FAKE_TOOLS_FAIL": "1"})
        self.assertEqual((r.returncode, r.stderr.splitlines()[-1]),
                         (1, "install.sh: the files are in place, but a call of hermes failed. Run it again. "
                             + ("Restart the gateway: the Python files of a plugin changed" if restart
                                else "No restart is needed")))

    def halfway(self):
        """The run for a new page, skill and SOUL.md fails. Gives the older commit and its checksums."""
        old, souls, sums = self.sha, self.source_souls(), self.source_sums()
        self.edit("plugins/issue-flow-projects/dashboard/plugin_api.py", "\n# changed\n")
        self.edit("profiles/if-pm/SOUL.md")
        self.new_version()
        self.fail_halfway(restart=True)
        self.assertEqual(self.record(), dict(self.finished(None, souls=souls, skillSums=sums), unfinished={
            "restart": True, "souls": {"if-pm": self.source_souls()["if-pm"]}, "guards": {}, "skills": ROLE_SKILLS,
            "skillSums": self.source_sums({PM: ["issue-flow-pm"]})}))
        self.assertEqual((self.profile(PM) / "SOUL.md").read_bytes(), (self.repo / "profiles/if-pm/SOUL.md").read_bytes())
        return old, souls

    def assert_in_use(self, sha):
        self.assertEqual(self.record(), self.finished(sha))
        self.assertEqual((self.profile(PM) / "SOUL.md").read_bytes(), (self.repo / "profiles/if-pm/SOUL.md").read_bytes())
        self.assertEqual((self.plugin / "dashboard/plugin_api.py").read_bytes(),
                         (self.repo / "plugins/issue-flow-projects/dashboard/plugin_api.py").read_bytes())
        self.assertEqual((self.installed(PM) / "SKILL.md").read_bytes(),
                         (self.repo / "skills/issue-flow-pm/SKILL.md").read_bytes().replace(b"../../references/", b"references/"))

    def test_the_next_run_after_a_failed_one_asks_for_the_restart(self):
        self.halfway()
        self.assertEqual(self.last_line("--update"), self.done_line(self.sha, self.RESTART))
        self.assert_in_use(self.sha)
        self.assertEqual(self.last_line("--update"), self.done_line(self.sha, self.NO_RESTART))

    def test_a_way_back_after_a_failed_run_brings_the_older_files(self):
        old, souls = self.halfway()
        self.git("checkout", "-q", old)
        self.assertEqual(self.last_line("--update"), self.done_line(old, self.RESTART))
        self.assertEqual(self.source_souls(), souls)
        self.assert_in_use(old)

    def test_two_failed_runs_keep_the_restart_and_do_not_take_a_soul_for_edited(self):
        _, souls = self.halfway()
        written = self.source_souls()["if-pm"]
        self.fail_halfway(restart=True)
        self.assertEqual(self.record(), dict(self.finished(None, souls=dict(souls, **{"if-pm": written})), unfinished={
            "restart": True, "souls": {}, "guards": {}, "skills": ROLE_SKILLS, "skillSums": {}}))
        self.edit("profiles/if-pm/SOUL.md", "\nthe third text\n")
        self.sha = self.commit()
        self.assertEqual(self.last_line("--update"), self.done_line(self.sha, self.RESTART))
        self.assert_in_use(self.sha)

    def test_a_failed_run_without_a_new_page_needs_no_restart_and_an_edited_soul_stays(self):
        self.edit("profiles/if-pm/SOUL.md")
        self.new_version()
        self.fail_halfway(restart=False)
        soul = self.profile(PM) / "SOUL.md"
        soul.write_text("mine\n")
        self.edit("profiles/if-pm/SOUL.md")
        self.sha = self.commit()
        self.assertEqual(self.last_line("--update"), self.done_line(self.sha, self.NO_RESTART))
        self.assertEqual(soul.read_text(), "mine\n")

    def test_a_failed_first_run_records_a_soul_that_was_equal_already(self):
        self.applied.unlink()          # as after an install with the two older runs
        self.new_version()
        self.fail_halfway(restart=False)
        equal = dict(self.source_sums(), **self.source_sums({PM: PM_SKILLS[1:]}))
        self.assertEqual(self.record(), dict(self.finished(None, skills={}, skillSums=equal), unfinished={
            "restart": False, "souls": {}, "guards": {}, "skills": ROLE_SKILLS,
            "skillSums": self.source_sums({PM: ["issue-flow-pm"]})}))
        self.edit("profiles/if-pm/SOUL.md")
        self.sha = self.commit()
        self.ok("--update")
        self.assert_in_use(self.sha)

    # ---- the last line
    def test_the_last_line_in_its_forms(self):
        self.new_version()
        self.assertEqual(self.last_line("--update"), self.done_line(self.sha, self.NO_RESTART))
        self.edit("plugins/issue-flow-projects/dashboard/plugin_api.py", "\n# changed\n")
        sha = self.commit()
        self.assertEqual(self.last_line("--update"), self.done_line(sha, self.RESTART))
        self.assertEqual(self.last_line("--all"), self.done_line(sha, self.NO_RESTART))
        self.edit("skills/issue-flow-pm/SKILL.md")
        self.assertEqual(self.last_line("--all"), "issue-flow without a commit is installed. No restart is needed.")


# Stands in for mv, cp, rm, mkdir and chmod. It runs the real command, and then writes one line: the
# command, the inode of the source of a rename, and what each watched folder holds.
RECORDER = '''#!/usr/bin/env python3
import hashlib, json, os, signal, subprocess, sys
name, args = os.path.basename(sys.argv[0]), sys.argv[1:]

def tree(root):
    if not os.path.isdir(root):
        return None
    out = {}
    for folder, _, files in os.walk(root):
        for f in files:
            p = os.path.join(folder, f)
            with open(p, "rb") as fh:
                out[os.path.relpath(p, root)] = hashlib.sha256(fh.read()).hexdigest()
    return out

moved = os.stat(args[-2]).st_ino if name == "mv" else None
code = subprocess.run([os.path.join(os.environ["REC_REAL"], name), *args]).returncode
watch = os.environ["REC_WATCH"].split(":")
row = {"command": [name, *args], "inode": moved, "trees": [tree(w) for w in watch],
       "names": sorted({n for w in watch if os.path.isdir(os.path.dirname(w)) for n in os.listdir(os.path.dirname(w))})}
row["there"] = os.stat(args[-1]).st_ino if name == "mv" else None
with open(os.environ["REC_LOG"], "a") as fh:
    fh.write(json.dumps(row) + "\\n")
if os.environ.get("REC_SIGNAL") and name == "mv" and args[-2] == watch[0]:
    os.kill(os.getppid(), int(os.environ["REC_SIGNAL"]))
sys.exit(code)
'''


class WholeFolders(OneRunBase):
    """Contract 12.65: what is in its place is whole at any time, in every mode."""

    def setUp(self):
        super().setUp()
        self.ok("--create-profiles")
        self.ok("--dashboard-plugin")
        self.skill = self.installed("if-worker")
        self.channels = self.profile(PM) / "plugins" / CHANNELS
        self.bin = self.tmp / "bin"
        self.bin.mkdir()
        self.rows = self.tmp / "rows"

    def recorded(self, *watch):
        for name in ("mv", "cp", "rm", "mkdir", "chmod"):
            self.executable("bin/" + name, RECORDER)
        return {"PATH": "%s:%s" % (self.bin, os.environ["PATH"]), "REC_REAL": str(Path(shutil.which("mv")).parent),
                "REC_LOG": str(self.rows), "REC_WATCH": ":".join(map(str, watch))}

    def remains(self):
        return [p.name for p in self.home.rglob(".issue-flow-install.*")]

    def hashes(self, root):
        return {str(p.relative_to(root)): sha256(p) for p in Path(root).rglob("*") if p.is_file()}

    def assert_only_renames(self, places, args):
        """Run the installer. Each place goes from the old tree to none to the new one, by two renames."""
        old = [self.hashes(p) for p in places]
        names = {n for p in places for n in os.listdir(p.parent)}
        self.rows.write_text("")
        self.ok(*args, env=self.recorded(*places))
        rows = [json.loads(line) for line in self.rows.read_text().splitlines()]
        self.assertGreater(len(rows), 5)
        self.assertLessEqual({n for r in rows for n in r["names"]}, names, "no build folder beside the others")
        for i, place in enumerate(places):
            new = self.hashes(place)
            self.assertNotEqual(new, old[i])
            seen = [r["trees"][i] for r in rows]
            self.assertEqual([t for k, t in enumerate(seen) if k == 0 or t != seen[k - 1]], [old[i], None, new])
            touching = [r for r in rows if any(a == str(place) or a.startswith(str(place) + "/") for a in r["command"][1:])]
            self.assertEqual([r["command"][:2] for r in touching], [["mv", "-T"], ["mv", "-T"]])
            away, into = touching
            self.assertEqual(away["command"][2], str(place))
            self.assertEqual(into["command"][3], str(place))
            for r in touching:
                self.assertEqual(r["there"], r["inode"], "a rename keeps the inode, a copy does not")
        self.assertEqual(self.remains(), [])
        return rows

    def change(self):
        self.edit("skills/issue-flow-worker/SKILL.md")
        self.edit("plugins/issue-flow-projects/dashboard/plugin_api.py", "\n# changed\n")
        self.edit("plugins/issue-flow-oversight/__init__.py", "\n# changed\n")
        self.edit("plugins/issue-flow-channels/__init__.py", "\n# changed\n")
        self.sha = self.commit()

    def plugins(self):
        return [self.plugin, self.home / "plugins" / "issue-flow-oversight"]

    def test_update_replaces_a_skill_and_the_plugins_by_renames(self):
        self.change()
        self.assert_only_renames([self.skill, *self.plugins(), self.channels], ["--update"])

    def test_the_two_older_runs_do_so_too(self):
        self.change()
        self.assert_only_renames([self.skill, self.channels], [])
        self.assert_only_renames(self.plugins(), ["--dashboard-plugin"])

    def test_a_reader_of_a_guard_or_a_soul_keeps_the_whole_old_file(self):
        places = {self.profile("if-qa") / "hooks/readonly-guard.py": "hooks/readonly-guard.py",
                  self.profile(PM) / "hooks/planning-guard.py": "hooks/planning-guard.py",
                  self.profile("if-qa") / "SOUL.md": "profiles/if-qa/SOUL.md",
                  self.home / "issue-flow/room_client.py": "scripts/room_client.py"}
        (self.profile("if-qa") / "SOUL.md").chmod(0o600)
        old = {p: p.read_bytes() for p in places}
        modes = {p: p.stat().st_mode for p in places}
        for rel in places.values():
            self.edit(rel, "\n# changed\n")
        self.commit()
        handles = {p: open(p, "rb") for p in places}
        try:
            self.ok("--all", "--force-soul")
            for p, rel in places.items():
                self.assertEqual(handles[p].read(), old[p], rel)
                self.assertEqual(p.read_bytes(), (self.repo / rel).read_bytes(), rel)
                self.assertEqual(p.stat().st_mode, modes[p], rel)
        finally:
            for h in handles.values():
                h.close()

    def stopped(self, number, place=None, args=("--update",)):
        """A run that gets a signal between the two renames of a folder: of the skill, or of `place`."""
        self.change()
        env = dict(self.recorded(place or self.skill), REC_SIGNAL=str(int(number)))
        self.assertEqual(self.run_install(*args, env=env).returncode, -number)

    def test_a_run_after_a_kill_brings_the_plugin_for_the_discord_channels(self):
        """Contract 12.85."""
        for args in (("--update",), ("--all",), ()):
            with self.subTest(args=args):
                self.stopped(signal.SIGKILL, self.channels, args)
                self.assertFalse(self.channels.exists())
                self.assertEqual(len(self.remains()), 1)
                self.assertIn("if-pm: installed plugin issue-flow-channels -> %s" % self.channels, self.ok(*args).splitlines())
                self.assertEqual(self.hashes(self.channels), self.hashes(self.repo / "plugins" / CHANNELS))
                self.assertEqual(self.remains(), [])
                self.assertEqual(os.listdir(self.channels.parent), [CHANNELS])

    def test_the_remains_of_a_killed_run_are_gone_after_the_next_one(self):
        self.stopped(signal.SIGKILL)
        self.assertFalse(self.skill.exists())
        self.assertEqual(len(self.remains()), 1)
        got = json.loads((self.home / "issue-flow" / "applied.json").read_text())
        self.assertEqual((got["commit"], got["unfinished"]), (None, {
            "restart": True, "souls": {}, "guards": {}, "skills": ROLE_SKILLS,
            "skillSums": self.source_sums({"if-worker": ["issue-flow-worker"]})}))
        self.assertEqual([p.parent for p in self.home.rglob(".issue-flow-install.*")], [self.home])
        self.ok("--update")
        self.assertEqual(self.remains(), [])
        self.assertFalse((self.home / "issue-flow" / ".install.lock").exists())
        self.assertIn(b"changed", (self.skill / "SKILL.md").read_bytes())

    def test_a_run_that_is_ended_between_the_renames_puts_the_old_folder_back(self):
        old = self.hashes(self.skill)
        self.stopped(signal.SIGTERM)
        self.assertEqual(self.hashes(self.skill), old)
        self.assertEqual(self.remains(), [])
        self.assertFalse((self.home / "issue-flow" / ".install.lock").exists())

    def test_each_mode_removes_remains_and_leaves_the_folder_of_a_run_at_work(self):
        live = self.home / ".issue-flow-install.live"
        live.mkdir()
        fd = os.open(live, os.O_RDONLY)
        try:
            fcntl.flock(fd, fcntl.LOCK_EX)
            for args in ((), ("--dashboard-plugin",), ("--all",), ("--update",), ("--uninstall",),
                         ("--dashboard-plugin", "--uninstall"), ("--all", "--uninstall")):
                with self.subTest(args=args):
                    (self.home / ".issue-flow-install.dead" / "skill.x").mkdir(parents=True)
                    (self.profile(PM) / ".issue-flow-install.dead").mkdir()
                    self.ok(*args)
                    self.assertEqual(self.remains(), [live.name])
        finally:
            os.close(fd)

    def other_file_system(self, folder):
        """A stat that gives another device number for everything below the folder."""
        self.executable("bin/stat", "#!/bin/sh\nfor last; do :; done\ncase \"$1 $last/\" in\n"
                        "  \"-Lc %s/\"*) echo 999 ;;\n  *) exec %s \"$@\" ;;\nesac\n" % (folder, shutil.which("stat")))
        return {"PATH": "%s:%s" % (self.bin, os.environ["PATH"])}

    def test_a_profile_on_another_file_system_gets_its_build_folder_in_the_profile(self):
        self.change()
        env = dict(self.recorded(self.skill), **self.other_file_system(self.profile("if-worker")))
        self.rows.write_text("")
        self.ok("--update", env=env)
        into = [r["command"] for r in map(json.loads, self.rows.read_text().splitlines())
                if r["command"][0] == "mv" and r["command"][-1] == str(self.skill)]
        self.assertEqual(len(into), 1)
        self.assertRegex(into[0][2], r"\A%s/\.issue-flow-install\.\w+/new\.\d+\Z" % re.escape(str(self.profile("if-worker"))))
        self.assertEqual(self.remains(), [])
        self.assertIn(b"changed", (self.skill / "SKILL.md").read_bytes())

    def test_a_folder_on_another_file_system_stops_the_run_before_a_write(self):
        self.change()
        (self.profile("if-qa") / "replaced-skills").mkdir()         # contract 12.82
        before = content(self.home)
        for folder, beside, runs in ((self.home / "plugins", self.home, (("--dashboard-plugin",), ("--all",), ("--update",))),
                                     (self.profile("if-qa") / "replaced-skills", self.profile("if-qa"), ((), ("--all",), ("--update",))),
                                     (self.profile(PM) / "plugins", self.profile(PM), ((), ("--all",), ("--update",))),
                                     (self.profile(PM) / "skills", self.profile(PM), ((), ("--all",), ("--update",)))):
            env = self.other_file_system(folder)
            for args in runs:
                with self.subTest(folder=folder.name, args=args):
                    r = self.run_install(*args, env=env)
                    self.assertEqual((r.returncode, r.stdout, r.stderr),
                                     (1, "", "install.sh: %s is on another file system than %s, so nothing can be "
                                             "renamed into it\n" % (folder, beside)))
        self.assertEqual(content(self.home), before)


class RecordBase(OneRunBase):
    """Contract 12.71. A home that --all of this version made. Each run has the same time, STAMP."""

    STAMP = "20261226T221530Z"

    def setUp(self):
        super().setUp()
        self.first = self.sha
        (self.tmp / "clock").mkdir()
        self.executable("clock/date", "#!/bin/sh\n[ \"$*\" = '-u +%%Y%%m%%dT%%H%%M%%SZ' ] || exit 9\necho %s\n" % self.STAMP)
        self.env["PATH"] = "%s:%s" % (self.tmp / "clock", self.env["PATH"])
        self.ok("--all", "--create-profiles")
        self.approve()
        self.log.unlink()

    def replaced(self, role, name):
        """The place in replaced-skills/. The name has the time, and for a second folder the number."""
        return self.profile(role) / "replaced-skills" / name

    def open_changed(self, role, skill, end=""):
        return "OPEN: the skill %s of %s was changed; the old folder is in %s" % (
            skill, role, self.replaced(role, "%s-%s%s" % (skill, self.STAMP, end)))

    def changed(self, role, skill, end=""):
        return "%s: the skill %s was changed; the old folder is in %s" % (
            role, skill, self.replaced(role, "%s-%s%s" % (skill, self.STAMP, end)))

    def not_known(self):
        return ("OPEN: it is not known which skills were changed before this run; the old folders are in "
                "%s/profiles/*/replaced-skills/" % self.home)

    def all_replaced(self):
        return sorted(str(p.relative_to(self.home / "profiles")) for p in self.home.glob("profiles/*/replaced-skills/*"))

    def record(self):
        """applied.json without its time."""
        got = json.loads(self.applied.read_text())
        self.assertRegex(got.pop("appliedAt"), r"\A\d{4}-\d\d-\d\dT\d\d:\d\d:\d\dZ\Z")
        return got

    def change_record(self, **keys):
        self.applied.write_text(json.dumps(dict(json.loads(self.applied.read_text()), **keys)) + "\n")

    def source(self, *changes):
        """A new commit of the repository whose install.sh has other texts."""
        text = self.install.read_text()
        for old, new in changes:
            self.assertEqual(text.count(old), 1, old)
            text = text.replace(old, new)
        self.install.write_text(text)
        self.sha = self.commit()

    def hooks(self, role):
        """hooks.pre_tool_call of the profile, without the entry of the tracker-read guard. It must be there once."""
        lines = (self.profile(role) / "config.yaml").read_text().splitlines()
        (line,) = [l for l in lines if l.startswith("  pre_tool_call: ")]
        hooks = json.loads(line[len("  pre_tool_call: "):])
        rest = [entry for entry in hooks if entry != self.read_entry(role)]
        self.assertEqual(len(hooks) - len(rest), role in READERS, hooks)
        return rest

    def set_hooks(self, role, hooks, read=True):
        """Write the list. The entry of the tracker-read guard comes last, where it belongs."""
        hooks = hooks + [self.read_entry(role)] * (read and role in READERS)
        (self.profile(role) / "config.yaml").write_text("model: m\nhooks:\n  pre_tool_call: %s\n" % json.dumps(hooks))
        if role == PM:
            self.set_plugins(enabled=[CHANNELS])

    def open_lines(self, out):
        return [l for l in out.splitlines() if l.startswith("OPEN: ")]

    def installed_line(self, restart=None):
        return self.done_line(self.sha, restart or self.NO_RESTART)

    def stopped_halfway(self):
        """A run whose last calls of hermes fail, after all files are in place."""
        (self.profile(PM) / "fake-tools").unlink(missing_ok=True)
        r = self.run_install("--update", env={"FAKE_TOOLS_FAIL": "1"})
        self.assertEqual((r.returncode, r.stderr.splitlines()[-1]),
                         (1, "install.sh: the files are in place, but a call of hermes failed. Run it again. "
                             "No restart is needed"))
        return r.stdout


OTHER_HOOK = {"matcher": "terminal", "command": "/usr/local/bin/audit.sh", "timeout": 5}


class OpenPoints(RecordBase):
    """--all and --update print one line for each point that needs a person."""

    def test_a_run_without_an_open_point_has_no_such_line(self):
        for option in ("--update", "--all"):
            self.assertNotIn("OPEN: ", self.ok(option))

    def test_each_of_the_four_lines_stands_directly_before_the_last_line(self):
        self.edit("profiles/if-pm/SOUL.md")
        self.sha = self.commit()
        (self.profile(PM) / "SOUL.md").write_text("mine\n")
        self.set_hooks("if-checker", [OTHER_HOOK])
        edited = dict(self.guard_entry("if-qa"), timeout=99)
        self.set_hooks("if-qa", [edited])
        (self.profile("if-old") / "skills" / "old-skill").mkdir(parents=True)
        skills = dict(self.record()["skills"], **{"if-old": ["old-skill"]})
        self.change_record(skills=skills)
        soul = "OPEN: the SOUL.md of if-pm was edited and stays; the new text is in %s/profiles/if-pm/SOUL.md" % self.repo
        others = "OPEN: the guard of if-checker is not registered, because its config.yaml has other pre_tool_call hooks"
        entry = "OPEN: the guard entry of if-qa in config.yaml was edited and stays"
        left = "OPEN: the profile if-old belongs to no role any more and stays"
        dry = self.ok("--update", "--dry-run")
        self.assertEqual(dry.splitlines()[-5:], [soul, others, entry, left, "[dry-run] write %s" % self.applied])
        out = self.ok("--update")
        self.assertEqual(out.splitlines()[-5:], [soul, others, entry, left, self.installed_line()])
        self.assertEqual(self.open_lines(out), [soul, others, entry, left])
        self.assertEqual((self.hooks("if-checker"), self.hooks("if-qa")), ([OTHER_HOOK], [edited]))
        self.assertTrue((self.profile("if-old") / "skills" / "old-skill").is_dir())
        self.assertEqual(self.record()["skills"], skills)
        self.assertEqual(self.open_lines(self.stopped_halfway()), [soul, others, entry, left])
        self.assertEqual(self.record()["skills"], skills)
        # by hand the entry is replaced, and the other three points stay open
        new = "OPEN: the guard entry of if-qa has a new timeout or fail_closed; a running gateway uses it after its next restart"
        self.assertEqual(self.ok("--all").splitlines()[-5:], [soul, others, new, left, self.installed_line()])
        shutil.rmtree(self.profile("if-old"))
        self.assertEqual(self.ok("--update").splitlines()[-3:], [soul, others, self.installed_line()])
        self.assertEqual(self.record()["skills"], ROLE_SKILLS)

    def test_the_record_keeps_everything_of_a_profile_without_a_role(self):
        self.profile("if-old").mkdir()
        before = self.record()
        for key, value in (("souls", "a" * 64), ("guards", "b" * 64), ("skills", ["one", "two"])):
            with self.subTest(key):
                self.change_record(**dict(before, **{key: dict(before[key], **{"if-old": value})}))
                want = self.record()
                self.assertEqual(self.open_lines(self.ok("--update")),
                                 ["OPEN: the profile if-old belongs to no role any more and stays"])
                self.assertEqual(self.record(), want)


class GuardEntries(RecordBase):
    """The whole entry of each of the three guards is compared, and not the name of its file."""

    ROLES = ("if-checker", PM, INTERVIEWER)
    LABELS = {"if-checker": "guard", PM: "planning guard", INTERVIEWER: "interview guard"}

    def new_matcher(self, tool="web_new"):
        self.source(("\nGUARD_MATCHER='", "\nGUARD_MATCHER='%s|" % tool),
                    ("\nPLANNING_MATCHER='", "\nPLANNING_MATCHER='%s|" % tool))

    def new_entry(self, role, tool="web_new"):
        entry = self.guard_entry(role)
        return dict(entry, matcher=tool + "|" + entry["matcher"])

    def sums(self, tool="web_new"):
        return dict({role: entry_sum(self.new_entry(role, tool)) for role in GUARDED + (PM, INTERVIEWER)}, **self.read_sums())

    def test_an_equal_entry_is_not_written(self):
        for option in ("--update", "--all"):
            out = self.ok(option).splitlines()
            for role in self.ROLES:
                self.assertIn("%s: %s already registered in config.yaml" % (role, self.LABELS[role]), out)
        self.assertEqual([c for c in self.calls() if " config get " not in c], [])

    def test_update_replaces_a_recorded_entry_and_keeps_the_others(self):
        # The order of the list and the raw text of the other entries stay.
        secret = {"matcher": "x", "command": "audit.sh --token=${TOKEN}"}
        for role in self.ROLES:
            self.set_hooks(role, [OTHER_HOOK, self.guard_entry(role), secret])
        self.new_matcher()
        dry = self.ok("--update", "--dry-run").splitlines()
        self.assertEqual(self.hooks(PM), [OTHER_HOOK, self.guard_entry(PM), secret])
        out = self.ok("--update").splitlines()
        self.assertEqual([l for l in out if l.startswith("OPEN: ")], [])
        for role in self.ROLES:
            self.assertEqual(self.hooks(role), [OTHER_HOOK, self.new_entry(role), secret], role)
            line = "%s: %s entry replaced in config.yaml" % (role, self.LABELS[role])
            self.assertIn(line, out)
            self.assertIn("[dry-run] " + line, dry)
        self.assertEqual(self.record(), self.finished(self.sha, guards=self.sums()))
        sets = [c.split(" config set ")[1].split(" ")[0] for c in self.calls() if " config set " in c]
        self.assertEqual(sorted(set(sets)), ["hooks.pre_tool_call.0", "hooks.pre_tool_call.1"])
        self.assertEqual(len(sets), len(GUARDED) + 2, "no list is written back")

    def old_entries(self, readonly=OLD_READONLY_MATCHER, planning=OLD_PLANNING_MATCHER):
        """An older install, by default from before contract 12.193: each guard has the older matcher, and the record
        knows its entry."""
        old = {role: dict(self.guard_entry(role), matcher=readonly if role in GUARDED else planning)
               for role in GUARDED + (PM, INTERVIEWER)}
        for role, entry in old.items():
            self.set_hooks(role, [OTHER_HOOK, entry])
        self.change_record(guards=dict({role: entry_sum(entry) for role, entry in old.items()}, **self.read_sums()))
        return old

    def test_an_update_brings_the_matcher_of_12_193_and_keeps_the_other_entry(self):
        for option in ("--update", "--all"):
            with self.subTest(option):
                self.old_entries()
                out = self.ok(option)
                for role in GUARDED + (PM, INTERVIEWER):
                    self.assertEqual(self.hooks(role), [OTHER_HOOK, self.guard_entry(role)], role)
                # Hermes approves a hook by its command, so the approval of the older entry still counts.
                self.assertEqual(self.open_lines(out), [])
                self.assertEqual(self.record(), self.finished(self.sha))

    def test_an_update_brings_the_matcher_of_12_201_to_an_install_of_12_193(self):
        for option in ("--update", "--all"):
            with self.subTest(option):
                self.old_entries(MATCHER_12_193, MATCHER_12_193)
                out = self.ok(option)
                for role in GUARDED + (PM, INTERVIEWER):
                    self.assertEqual(self.hooks(role), [OTHER_HOOK, self.guard_entry(role)], role)
                self.assertEqual(self.open_lines(out), [])
                self.assertEqual(self.record(), self.finished(self.sha))

    def test_a_run_without_all_says_that_an_entry_has_the_matcher_of_12_193(self):
        old = self.old_entries(MATCHER_12_193, MATCHER_12_193)
        out = self.ok().splitlines()
        labels = dict({role: "guard" for role in GUARDED}, **self.LABELS)
        for role in GUARDED + (PM, INTERVIEWER):
            self.assertEqual(self.hooks(role), [OTHER_HOOK, old[role]], role)
        self.assertEqual([l for l in out if l.startswith("ACTION NEEDED: the ")], [
            "ACTION NEEDED: the %s entry of %s in config.yaml does not have the tools of this version, so the guard does not "
            "run for all of them. Run install.sh --all to replace it." % (labels[role], role)
            for role in ALL_ROLES if role in labels])

    def test_a_run_without_all_says_that_an_entry_has_the_older_matcher(self):
        old = self.old_entries()
        out = self.ok().splitlines()
        labels = dict({role: "guard" for role in GUARDED}, **self.LABELS)
        for role in GUARDED + (PM, INTERVIEWER):
            self.assertEqual(self.hooks(role), [OTHER_HOOK, old[role]], role)
        self.assertEqual([l for l in out if l.startswith("ACTION NEEDED: the ")], [
            "ACTION NEEDED: the %s entry of %s in config.yaml does not have the tools of this version, so the guard does not "
            "run for all of them. Run install.sh --all to replace it." % (labels[role], role)
            for role in ALL_ROLES if role in labels])
        self.ok("--all")
        self.assertEqual([l for l in self.ok().splitlines() if l.startswith("ACTION NEEDED: the ")], [])

    def test_update_keeps_an_edited_entry_and_all_replaces_it(self):
        old = self.record()["guards"]
        edited = {role: dict(self.guard_entry(role), timeout=60) for role in self.ROLES}
        for role in self.ROLES:
            self.set_hooks(role, [OTHER_HOOK, edited[role]])
        self.new_matcher()
        out = self.ok("--update")
        self.assertEqual(self.open_lines(out), ["OPEN: the guard entry of %s in config.yaml was edited and stays" % role
                                                for role in (PM, "if-checker", INTERVIEWER)])
        for role in self.ROLES:
            self.assertEqual(self.hooks(role), [OTHER_HOOK, edited[role]], role)
            self.assertIn("%s: %s entry in config.yaml was edited and stays" % (role, self.LABELS[role]), out.splitlines())
        self.assertIn(" guard=unchanged,edited ", [l for l in out.splitlines() if l.startswith("SUMMARY if-checker:")][0])
        self.assertEqual(self.record()["guards"], dict(self.sums(), **{role: old[role] for role in self.ROLES}))
        self.assertEqual(self.open_lines(self.ok("--all")), [
            "OPEN: the guard entry of %s has a new timeout or fail_closed; a running gateway uses it after its next restart" % role
            for role in (PM, "if-checker", INTERVIEWER)])
        for role in self.ROLES:
            self.assertEqual(self.hooks(role), [OTHER_HOOK, self.new_entry(role)], role)
        self.assertEqual(self.record()["guards"], self.sums())

    def test_the_timeout_and_fail_closed_are_compared_too(self):
        for change in ({"timeout": 60}, {"fail_closed": False}):
            with self.subTest(change):
                self.set_hooks(PM, [dict(self.guard_entry(PM), **change)])
                self.ok("--all")
                self.assertEqual(self.hooks(PM), [self.guard_entry(PM)])

    def test_the_older_run_looks_for_the_name_only(self):
        edited = [dict(self.guard_entry("if-checker"), timeout=60)]
        self.set_hooks("if-checker", edited)
        self.assertIn("if-checker: guard already registered in config.yaml", self.ok().splitlines())
        self.assertEqual(self.hooks("if-checker"), edited)
        self.assertEqual([c for c in self.calls() if " config " in c], [])

    def test_a_name_in_a_comment_is_no_entry(self):
        (self.profile("if-checker") / "config.yaml").write_text("# readonly-guard.py\n")
        self.ok("--update")
        self.assertEqual(self.hooks("if-checker"), [self.guard_entry("if-checker")])

    def test_a_failed_run_does_not_make_its_own_entry_an_edited_one(self):
        old = self.record()["guards"]
        self.new_matcher()
        # The entry of the tracker-read guard is equal, so this run does not write it.
        written = {role: value for role, value in self.sums().items() if role not in self.read_sums()}
        self.stopped_halfway()
        self.assertEqual(self.record(), dict(self.finished(None, guards=old), unfinished={
            "restart": False, "souls": {}, "guards": written, "skills": ROLE_SKILLS, "skillSums": {}}))
        self.stopped_halfway()
        self.assertEqual(self.record()["guards"], self.sums())
        self.git("checkout", "-q", self.first)
        self.sha = self.first
        self.assertEqual(self.last_line("--update"), self.installed_line())
        self.assertEqual(self.hooks(PM), [self.guard_entry(PM)])
        self.assertEqual(self.record(), self.finished(self.first))

    def test_a_list_that_cannot_be_read_or_written_is_a_failed_call(self):
        self.new_matcher()
        for name, line in (("FAKE_GET_FAIL", "if-pm: 'hermes config get hooks.pre_tool_call' failed, so the planning guard "
                                             "entry was not compared."),
                           ("FAKE_SET_DROPS", "if-pm: registering the planning guard through 'hermes config get/set' failed "
                                              "or did not read back.")):
            with self.subTest(name):
                r = self.run_install("--update", env={name: "1"})
                self.assertEqual((r.returncode, r.stderr), (
                    1, "install.sh: the files are in place, but a call of hermes failed. Run it again. No restart is needed\n"))
                self.assertIn(line, r.stdout.splitlines())
                self.assertEqual(self.hooks(PM), [self.guard_entry(PM)])
        self.ok("--update")
        self.assertEqual(self.hooks(PM), [self.new_entry(PM)])

    def test_a_run_that_cannot_read_the_list_keeps_what_the_failed_run_recorded(self):
        self.new_matcher("one")
        self.stopped_halfway()
        self.assertEqual(self.run_install("--update", env={"FAKE_GET_FAIL": "1"}).returncode, 1)
        written = {role: value for role, value in self.sums("one").items() if role not in self.read_sums()}
        self.assertEqual(self.record()["unfinished"]["guards"], written)
        self.source(("\nGUARD_MATCHER='one|", "\nGUARD_MATCHER='two|"), ("\nPLANNING_MATCHER='one|", "\nPLANNING_MATCHER='two|"))
        self.assertEqual(self.open_lines(self.ok("--update")), [])
        self.assertEqual(self.record()["guards"], self.sums("two"))

    def test_a_warning_of_hermes_beside_the_list_is_no_failure(self):
        self.new_matcher()
        r = self.run_install("--update", env={"FAKE_GET_WARNS": "1"})
        self.assertEqual((r.returncode, r.stdout.splitlines()[-1]), (0, self.installed_line()))
        self.assertEqual(self.record(), self.finished(self.sha, guards=self.sums()))

    def test_a_profile_without_a_role_keeps_the_checksum_of_the_entry_in_place(self):
        self.profile("if-old").mkdir()
        entries = [dict(self.guard_entry("if-qa"), timeout=n) for n in (1, 2)]
        old, new = map(entry_sum, entries)
        for entry, want in zip(entries, (old, new)):
            with self.subTest(timeout=entry["timeout"]):
                self.set_hooks("if-old", [OTHER_HOOK, entry])
                self.change_record(guards={"if-old": old}, unfinished={"restart": False, "guards": {"if-old": new}})
                self.ok("--update")
                self.assertEqual(self.record()["guards"]["if-old"], want)

    def test_a_record_of_12_65_ends_well(self):
        old = json.loads(self.applied.read_text())
        del old["guards"], old["skills"], old["skillSums"]
        mine = self.profile(PM) / "skills" / "mine"
        mine.mkdir()
        self.source(("project-review repo-mirror ;;", "project-review ;;"))
        self.applied.write_text(json.dumps(old) + "\n")
        out = self.ok("--update")
        self.assertEqual(out.splitlines()[-1], self.installed_line())
        self.assertNotIn("remove skill", out)
        self.assertTrue(mine.is_dir() and self.installed(PM, "repo-mirror").is_dir())
        self.assertEqual(self.record(), self.finished(self.sha, skills=dict(ROLE_SKILLS, **{PM: PM_SKILLS[:-1]})))


class GoneSkills(RecordBase):
    """A skill of the record that this version does not have goes away."""

    LAST = "project-review repo-mirror ;;"

    def setUp(self):
        super().setUp()
        self.mine = self.profile(PM) / "skills" / "mine" / "SKILL.md"
        self.mine.parent.mkdir()
        self.mine.write_text("mine\n")

    def skills(self):
        return sorted(p.name for p in (self.profile(PM) / "skills").iterdir())

    def assert_skills(self, names):
        self.assertEqual(self.skills(), sorted([*names, "mine"]))
        self.assertEqual(self.mine.read_text(), "mine\n")
        self.assertEqual(self.record()["skills"], dict(ROLE_SKILLS, **{PM: names}))
        self.assertEqual([p for p in self.home.rglob(".issue-flow-install.*")], [])

    def add_skill(self):
        shutil.copytree(self.repo / "skills" / "spec-update", self.repo / "skills" / "new-skill")
        self.source((self.LAST, "project-review repo-mirror new-skill ;;"))

    def back(self):
        self.git("checkout", "-q", self.first)

    def test_a_skill_that_a_version_removes(self):
        shutil.rmtree(self.repo / "skills" / "repo-mirror")
        self.source((self.LAST, "project-review ;;"))
        self.assertIn("[dry-run] if-pm: remove skill repo-mirror", self.ok("--update", "--dry-run").splitlines())
        self.assertTrue(self.installed(PM, "repo-mirror").is_dir())
        self.assertIn("if-pm: remove skill repo-mirror", self.ok("--update").splitlines())
        self.assert_skills(PM_SKILLS[:-1])
        self.assertNotIn("remove skill", self.ok("--update"))

    def assert_rename(self, option):
        (self.repo / "skills" / "repo-mirror").rename(self.repo / "skills" / "mirror-two")
        self.source((self.LAST, "project-review mirror-two ;;"))
        self.assertIn("if-pm: remove skill repo-mirror", self.ok(option).splitlines())
        self.assert_skills(PM_SKILLS[:-1] + ["mirror-two"])

    def test_update_removes_the_old_folder_of_a_skill_that_a_version_renames(self):
        self.assert_rename("--update")

    def test_all_removes_the_old_folder_of_a_skill_that_a_version_renames(self):
        self.assert_rename("--all")

    def test_a_way_back_removes_the_skill_of_the_newer_version(self):
        self.add_skill()
        self.ok("--update")
        self.assert_skills(PM_SKILLS + ["new-skill"])
        self.back()
        self.assertIn("if-pm: remove skill new-skill", self.ok("--update").splitlines())
        self.assert_skills(PM_SKILLS)

    def test_a_way_back_after_a_run_that_failed_halfway(self):
        self.add_skill()
        self.stopped_halfway()
        got = self.record()
        self.assertEqual((got["skills"], got["unfinished"]["skills"]),
                         (ROLE_SKILLS, dict(ROLE_SKILLS, **{PM: PM_SKILLS + ["new-skill"]})))
        self.back()
        self.stopped_halfway()
        self.ok("--update")
        self.assert_skills(PM_SKILLS)

    def test_a_removed_skill_goes_after_a_run_that_was_killed(self):
        self.source((self.LAST, "project-review ;;"))
        kill = self.executable("hermes", "#!/bin/sh\ncase \"$*\" in 'tools list'*) kill -9 $PPID ;; esac\n'%s' \"$@\"\n" % FAKE)
        # The record of the run names the skill also when the run ends before it writes the finished one.
        self.assertNotEqual(self.run_install("--update", env={"ISSUE_FLOW_HERMES_BIN": str(kill)}).returncode, 0)
        self.assertEqual(self.record()["unfinished"]["skills"][PM], PM_SKILLS)
        self.ok("--update")
        self.assert_skills(PM_SKILLS[:-1])

    def test_a_broken_record_leads_to_no_other_folder(self):
        outside = self.profile(PM) / "x"
        outside.mkdir()
        (self.profile("other") / "skills" / "theirs").mkdir(parents=True)
        names = ["../x", "", ".", "..", "/", "mine/SKILL.md", "*", "mine x", "mine\n", str(outside), 1, None, ["mine"]]
        for skills in ({PM: names}, {PM: "mine"}, {"other": ["theirs"], "../profiles/if-pm": ["mine"]}, ["mine"], None):
            with self.subTest(skills=skills):
                self.change_record(skills=skills)
                before = content(self.home)
                self.assertNotIn("remove skill", self.ok("--update"))
                after = content(self.home)
                before.pop("issue-flow/applied.json"), after.pop("issue-flow/applied.json")
                self.assertEqual(after, before)
                self.assertEqual(self.record()["skills"], ROLE_SKILLS)


class OlderRunsAndTheRecord(RecordBase):
    """./install.sh and ./install.sh --dashboard-plugin take the commit out before their first change."""

    def lines(self, args, record):
        """The output of the run on a copy of the home, with or without applied.json."""
        kept = self.tmp / "kept"
        shutil.copytree(self.home, kept, symlinks=True)
        if not record:
            self.applied.unlink()
        out = self.ok(*args)
        self.assertEqual(self.applied.exists(), record, "no run makes the file")
        shutil.rmtree(self.home)
        kept.rename(self.home)
        return out

    def test_a_run_that_changes_something_takes_the_commit_out(self):
        self.edit("skills/issue-flow-worker/SKILL.md")
        self.edit("scripts/projects.py", "\n# changed\n")
        before = json.loads(self.applied.read_text())
        self.assertEqual(before["commit"], self.sha)
        for args in ((), ("--dashboard-plugin",)):
            with self.subTest(args=args):
                self.change_record(commit=self.sha)
                # Without the file nobody knows whether the skill was changed. That run has one line more (contract 12.82).
                more = [] if args else [self.not_known()]
                without = self.lines(args, record=False).splitlines()
                self.assertEqual(self.open_lines("\n".join(without)), more)
                self.assertEqual(self.lines(args, record=True).splitlines(), [l for l in without if l not in more])
                self.ok(*args)
                self.assertEqual(json.loads(self.applied.read_text()),
                                 dict(before, commit=None, skillSums=self.source_sums()))

    def test_the_commit_goes_before_the_first_change(self):
        self.edit("skills/issue-flow-worker/SKILL.md")
        (self.tmp / "bin").mkdir()
        self.executable("bin/mv", "#!/bin/sh\ncase \"$*\" in *issue-flow-worker*) cp '%s' '%s/seen'; exit 1 ;; esac\n"
                                  "exec %s \"$@\"\n" % (self.applied, self.tmp, shutil.which("mv")))
        r = self.run_install(env={"PATH": "%s:%s" % (self.tmp / "bin", os.environ["PATH"])})
        self.assertEqual(r.returncode, 1)
        self.assertIsNone(json.loads((self.tmp / "seen").read_text())["commit"])

    def test_a_call_of_hermes_is_a_change_too(self):
        (self.profile("if-worker") / "fake-tools").unlink()
        self.ok()
        self.assertEqual(self.record(), self.finished(None))

    def test_a_run_that_changes_nothing_leaves_the_file(self):
        before = snapshot(self.home)["issue-flow/applied.json"]
        self.ok()
        self.ok("--dashboard-plugin")
        self.assertEqual(snapshot(self.home)["issue-flow/applied.json"], before)
        self.edit("skills/issue-flow-worker/SKILL.md")
        self.edit("scripts/projects.py", "\n# changed\n")
        self.ok("--dry-run")
        self.ok("--dashboard-plugin", "--dry-run")
        self.assertEqual(snapshot(self.home)["issue-flow/applied.json"], before)

    def test_a_file_that_cannot_be_read_stays(self):
        self.edit("skills/issue-flow-worker/SKILL.md")
        for text in ("x", "[]"):
            self.applied.write_text(text)
            self.edit("skills/issue-flow-worker/SKILL.md")
            self.ok()
            self.assertEqual(self.applied.read_text(), text)

    def test_force_soul_records_the_checksum_that_it_wrote(self):
        old = self.source_souls()
        self.edit("profiles/if-qa/SOUL.md")
        self.commit()
        self.ok("--force-soul")
        self.assertNotEqual(self.source_souls(), old)
        self.assertEqual(self.record(), self.finished(None))
        self.edit("profiles/if-qa/SOUL.md")
        self.sha = self.commit()
        self.assertEqual(self.open_lines(self.ok("--update")), [])
        self.assertEqual(self.record(), self.finished(self.sha))


class UninstallBesideTheTrackedPlugin(RecordBase):
    """Hermes updates <target>/plugins/issue-flow, and its idle task must not install again."""

    ACTION = ("ACTION NEEDED: Hermes still updates the plugin issue-flow. Remove it: "
              "hermes -p default plugins remove issue-flow")
    RUNS = (("--uninstall",), ("--dashboard-plugin", "--uninstall"), ("--all", "--uninstall"))

    def setUp(self):
        super().setUp()
        self.tracked = self.home / "plugins" / "issue-flow"

    def test_each_run_says_so_in_the_record_and_names_the_step(self):
        self.tracked.mkdir()
        for args in self.RUNS:
            with self.subTest(args=args):
                self.ok("--all")
                before = snapshot(self.home)
                dry = self.ok(*args, "--dry-run").splitlines()
                self.assertEqual(snapshot(self.home), before)
                self.assertEqual((dry[0], dry[-1]), ("[dry-run] write %s" % self.applied, self.ACTION))
                out = self.ok(*args).splitlines()
                self.assertEqual((out[-1], out.count(self.ACTION)), (self.ACTION, 1))
                self.assertNotIn("remove %s" % self.applied, out)
                skills = ROLE_SKILLS if "--dashboard-plugin" in args else {}        # contract 12.78
                sums = self.source_sums() if skills else {}
                self.assertEqual(self.record(), {"version": 1, "commit": None, "souls": {}, "skills": skills,
                                                 "skillSums": sums, "uninstalled": True})
                self.assertTrue(self.tracked.is_dir())
                before = content(self.home)
                r = self.run_install("--update")
                self.assertEqual((r.returncode, r.stdout, r.stderr),
                                 (3, "", self.STOPPED + "issue-flow was uninstalled here; run install.sh --all by hand\n"))
                self.assertEqual(content(self.home), before)
        self.ok("--all")
        self.assertEqual(self.record(), self.finished(self.sha))
        self.assertTrue(self.installed(PM).is_dir())
        self.ok("--update")

    def test_a_link_is_the_plugin_too_and_the_record_is_made(self):
        shutil.rmtree(self.home / "issue-flow")
        self.tracked.symlink_to(self.repo)
        self.assertEqual(self.last_line("--all", "--uninstall"), self.ACTION)
        self.assertEqual(self.record(), {"version": 1, "commit": None, "souls": {}, "uninstalled": True})
        self.assertEqual([p.name for p in (self.home / "issue-flow").iterdir()], ["applied.json"])

    def test_the_record_comes_before_the_first_removal(self):
        self.tracked.mkdir()
        (self.tmp / "bin").mkdir()
        self.executable("bin/mv", "#!/bin/sh\ncase \"$*\" in *' '*/skills/*' '*) cp '%s' '%s/seen'; exit 1 ;; esac\nexec %s \"$@\"\n"
                        % (self.applied, self.tmp, shutil.which("mv")))
        r = self.run_install("--uninstall", env={"PATH": "%s:%s" % (self.tmp / "bin", os.environ["PATH"])})
        self.assertEqual(r.returncode, 1)
        self.assertIs(json.loads((self.tmp / "seen").read_text())["uninstalled"], True)

    def test_without_the_plugin_the_runs_are_as_before(self):
        before = snapshot(self.home)["issue-flow/applied.json"]
        for args in self.RUNS[:2]:
            self.assertNotIn(self.ACTION, self.ok(*args))
            self.assertEqual(snapshot(self.home)["issue-flow/applied.json"], before)
        self.assertEqual(self.last_line("--all", "--uninstall"), "remove %s" % self.applied)
        self.assertFalse(self.applied.exists())


class OperatorHooks(RecordBase):
    """Contract 12.73. The PM and the interviewer: no value that hermes filled in or masked is written back."""

    LABELS = {PM: "planning guard", INTERVIEWER: "interview guard"}
    MODES = {PM: "planning", INTERVIEWER: "interview"}
    TOKEN = "tok-0123456789-secret"
    VARIABLE = {"matcher": "terminal", "command": "${HOME}/bin/audit.sh", "timeout": 5}
    KEY = {"command": "/usr/local/bin/audit.sh", "token": TOKEN}
    PLAIN = {"matcher": "terminal", "command": "/usr/local/bin/audit.sh", "timeout": 5, "fail_closed": False}

    def config(self, role):
        return (self.profile(role) / "config.yaml").read_bytes()

    def by_hand(self, role):
        """The lines that a run prints for a list that it does not write."""
        return """\
%s: config.yaml already has other pre_tool_call hooks; not replacing them.
%s: ACTION NEEDED: add the %s to hooks.pre_tool_call in %s/config.yaml, keeping the other entries:
    hooks:
      pre_tool_call:
        - matcher: "%s"
          command: "%s"
          timeout: 10
          fail_closed: true
""" % (role, role, self.LABELS[role], self.profile(role), PLANNING_MATCHER, self.guard_entry(role)["command"])

    def open_line(self, role):
        return "OPEN: the guard of %s is not registered, because its config.yaml has other pre_tool_call hooks" % role

    def writes(self):
        return [c for c in self.calls() if " config set " in c or " config unset " in c]

    def assert_stays(self, role, option):
        """The run writes nothing to the config, and says what is left to do."""
        before, record = self.config(role), self.record()
        self.log.unlink(missing_ok=True)
        out = self.ok(*option)
        self.assertEqual(self.config(role), before)
        self.assertEqual(self.writes(), [])
        self.assertIn(self.by_hand(role), out)
        self.assertNotIn(self.TOKEN, out)
        self.assertIn(" guard=%s:unchanged,NOT-registered%s " % (self.MODES[role], "+read:unchanged,registered" * (role == PM)),
                      [l for l in out.splitlines() if l.startswith("SUMMARY %s:" % role)][0])
        self.assertEqual(self.open_lines(out), [self.open_line(role)] if option else [])
        if "--dry-run" not in option and option:
            self.assertEqual(out.splitlines()[-2:], [self.open_line(role), self.installed_line()])
        self.assertEqual(self.record(), record)

    def test_the_fake_hermes_fills_in_and_masks_as_the_real_one(self):
        self.set_hooks(PM, [self.VARIABLE, self.KEY, {"command": "x --token=abc", "token": "short", "token_count": 3}], read=False)
        r = subprocess.run([str(FAKE), "config", "get", "--json", "hooks.pre_tool_call"], capture_output=True,
                           text=True, env=dict(self.env, HERMES_HOME=str(self.profile(PM)), HOME="/home/op"))
        self.assertEqual(json.loads(r.stdout), [
            dict(self.VARIABLE, command="/home/op/bin/audit.sh"), dict(self.KEY, token="tok-...cret"),
            {"command": "x --token=abc", "token": "***", "token_count": 3}])

    def test_a_list_that_hermes_changes_is_not_written(self):
        nested = {"command": "/usr/local/bin/audit.sh", "matcher": {"token": self.TOKEN}}
        every = (("--all",), ("--update",), ("--all", "--dry-run"), ("--update", "--dry-run"), ())
        for role in self.LABELS:
            for hook, options in ((self.VARIABLE, every), (self.KEY, every), (nested, every[:1]), ("audit.sh", every[:1])):
                for option in options:
                    with self.subTest(role=role, hook=hook, option=option):
                        self.set_hooks(role, [hook])
                        self.assert_stays(role, option)
            self.set_hooks(role, [self.guard_entry(role)])

    def test_a_variable_anywhere_in_the_file_counts(self):
        self.set_hooks(PM, [self.PLAIN])
        path = self.profile(PM) / "config.yaml"
        path.write_text("base: ${HOME}\n" + path.read_text())
        self.assert_stays(PM, ("--update",))

    def test_a_list_of_plain_hooks_gets_the_guard_as_its_last_entry(self):
        more = dict(self.PLAIN, async_rewake=False, max_consecutive_wakes=3)
        for role in self.LABELS:
            for option in (("--all",), ("--update",), ()):
                for hook in (self.PLAIN, more):
                    with self.subTest(role=role, option=option, hook=hook):
                        self.set_hooks(role, [hook])
                        out = self.ok(*option)
                        self.assertEqual(self.hooks(role), [hook, self.guard_entry(role)])
                        self.assertIn("%s: %s registered (hooks.pre_tool_call has %d entries)"
                                      % (role, self.LABELS[role], 2 + (role == PM)), out.splitlines())
                        self.assertEqual(self.open_lines(out), [])

    def test_an_empty_list_gets_the_guard_beside_a_variable(self):
        # There is no hook that the write can damage.
        for text in ("base: ${HOME}\n", "base: ${HOME}\nhooks:\n  pre_tool_call: []\n"):
            with self.subTest(text):
                (self.profile(PM) / "config.yaml").write_text(text)
                self.set_plugins(enabled=[CHANNELS])
                self.assertEqual(self.open_lines(self.ok("--update")), [])
                self.assertEqual(self.hooks(PM), [self.guard_entry(PM)])
                self.assertIn(b"base: ${HOME}\n", self.config(PM))

    def test_the_step_by_hand_closes_the_open_point(self):
        self.set_hooks(PM, [self.VARIABLE])
        self.assertEqual(self.open_lines(self.ok("--update")), [self.open_line(PM)])
        self.set_hooks(PM, [self.VARIABLE, self.guard_entry(PM)])
        self.assertEqual(self.open_lines(self.ok("--update")), [])
        self.assertEqual(self.record(), self.finished(self.sha))

    def test_uninstall_takes_out_its_own_entry_only(self):
        for role in self.LABELS:
            for option in (("--uninstall",), ("--all", "--uninstall")):
                with self.subTest(role=role, option=option):
                    self.ok("--all")
                    own = self.guard_entry(role)
                    self.set_hooks(role, [self.VARIABLE, self.KEY, self.PLAIN], read=False)
                    want = self.config(role)
                    self.set_hooks(role, [own, self.VARIABLE, dict(own, timeout=60), self.KEY, self.PLAIN])
                    self.log.unlink(missing_ok=True)
                    out = self.ok(*option)
                    self.assertEqual(self.config(role), want)
                    self.assertEqual([c for c in self.writes() if c.startswith("HERMES_HOME=%s " % self.profile(role))],
                                     ["HERMES_HOME=%s config unset hooks.pre_tool_call.%d" % (self.profile(role), n)
                                      for n in (2, 0) + (3,) * (role == PM)])     # the third one is the tracker-read guard
                    self.assertEqual([c for c in self.calls() if " config set " in c], [])
                    self.assertIn("%s: planning guard entry removed from hooks.pre_tool_call" % role, out.splitlines())
                    self.assertNotIn(self.TOKEN, out)
                    self.assertEqual(list((self.profile(role) / "hooks").iterdir()), [])

    def test_uninstall_keeps_the_guard_files_when_hermes_does_not_remove_the_entry(self):
        self.set_hooks(PM, [self.VARIABLE, self.guard_entry(PM)])
        before = self.config(PM)
        r = self.run_install("--uninstall", env={"FAKE_CONFIG_FAIL": "1"})
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn("if-pm: ACTION NEEDED: remove the planning-guard entry from hooks.pre_tool_call in %s/config.yaml, "
                      % self.profile(PM), r.stdout)
        self.assertIn(" guard=planning:kept,config-entry-remains+read:kept,config-entry-remains ", r.stdout)
        self.assertEqual(self.config(PM), before)
        self.assertTrue((self.profile(PM) / "hooks" / "planning-guard.py").is_file())

    def test_uninstall_writes_nothing_for_a_name_in_a_comment(self):
        path = self.profile(PM) / "config.yaml"
        self.set_hooks(PM, [self.VARIABLE], read=False)
        path.write_text("# planning-guard.py\n" + path.read_text())
        before = self.config(PM)
        self.assertIn(" guard=planning:removed,not-registered+read:removed,not-registered ", self.ok("--uninstall"))
        self.assertEqual(self.config(PM), before)


class ReadOnlyGuardAndYamlForms(RecordBase):
    """Contract 12.74. The read-only guard asks hermes for the list, in each YAML form."""

    ROLE = "if-checker"
    OPTIONS = ((), ("--all",), ("--update",))
    OTHER = ("hooks: {pre_tool_call: [{command: /usr/local/bin/audit.sh}]}\n",
             'hooks:\n  "pre_tool_call":\n    - command: /usr/local/bin/audit.sh\n')
    EMPTY = ("hooks: {pre_tool_call: []}\n", 'hooks:\n  "pre_tool_call": []\n')
    OPEN = "OPEN: the guard of if-checker is not registered, because its config.yaml has other pre_tool_call hooks"
    FAILED = "if-checker: 'hermes config get hooks.pre_tool_call' failed, so the guard entry was not compared."

    def config(self):
        return self.profile(self.ROLE) / "config.yaml"

    def by_hand(self):
        return """\
if-checker: ACTION NEEDED: register the read-only guard in %s:
    hooks:
      pre_tool_call:
        - matcher: "%s"
          command: "%s"
          timeout: 10
          fail_closed: true
""" % (self.config(), READONLY_MATCHER, self.guard_entry(self.ROLE)["command"])

    def calls_of_the_role(self, verb):
        start = "HERMES_HOME=%s config %s " % (self.profile(self.ROLE), verb)
        return [c for c in self.calls() if c.startswith(start)]

    def test_a_list_with_other_hooks_stays_and_the_step_by_hand_is_printed(self):
        refusal = "if-checker: config.yaml already has other pre_tool_call hooks; not replacing them.\n"
        for text in self.OTHER:
            for option in self.OPTIONS:
                with self.subTest(text=text, option=option):
                    self.config().write_text(text)
                    self.log.unlink(missing_ok=True)
                    out = self.ok(*option)
                    self.assertEqual(self.config().read_bytes(), text.encode())
                    self.assertEqual(self.calls_of_the_role("set"), [])
                    self.assertIn(refusal + self.by_hand(), out)
                    self.assertEqual(self.open_lines(out), [self.OPEN] if option else [])

    def test_an_empty_list_gets_the_guard(self):
        for text in self.EMPTY:
            for option in self.OPTIONS:
                with self.subTest(text=text, option=option):
                    self.config().write_text(text)
                    out = self.ok(*option)
                    self.assertEqual(self.hooks(self.ROLE), [self.guard_entry(self.ROLE)])
                    self.assertEqual(self.open_lines(out), [])

    def test_a_failed_read_writes_nothing(self):
        for text in self.OTHER:
            for option in self.OPTIONS:
                with self.subTest(text=text, option=option):
                    self.config().write_text(text)
                    self.log.unlink(missing_ok=True)
                    r = self.run_install(*option, env={"FAKE_GET_FAIL": "1"})
                    self.assertEqual(self.config().read_bytes(), text.encode())
                    self.assertEqual(self.calls_of_the_role("set"), [])
                    self.assertIn(self.FAILED, r.stdout.splitlines())
                    if option:
                        self.assertEqual((r.returncode, r.stderr.splitlines()[-1]),
                                         (1, "install.sh: the files are in place, but a call of hermes failed. "
                                             "Run it again. No restart is needed"))
                    else:
                        self.assertEqual((r.returncode, r.stderr), (0, ""))
                        self.assertIn(self.FAILED + "\n" + self.by_hand(), r.stdout)

    def test_a_file_without_the_text_gets_no_call_that_reads_the_list(self):
        for text in ("model: m\n", None):
            for option in self.OPTIONS:
                with self.subTest(text=text, option=option):
                    self.config().unlink(missing_ok=True)
                    if text:
                        self.config().write_text(text)
                    self.log.unlink(missing_ok=True)
                    self.ok(*option)
                    self.assertEqual(self.calls_of_the_role("get"), [])
                    self.assertEqual(len(self.calls_of_the_role("set")), 1)


class UninstallTheRecordedSkills(RecordBase):
    """Contract 12.73. --uninstall removes the skills that only applied.json names."""

    RUNS = (("--uninstall",), ("--all", "--uninstall"))

    def folder(self, name, role=PM):
        path = self.profile(role) / "skills" / name
        path.mkdir(parents=True)
        (path / "SKILL.md").write_text(name + "\n")
        return path

    def test_a_recorded_skill_goes_and_the_one_of_the_operator_stays(self):
        mine = self.folder("mine")
        for tracked in (False, True):
            for args in self.RUNS:
                with self.subTest(args=args, tracked=tracked):
                    self.ok("--all")
                    if tracked:
                        (self.home / "plugins" / "issue-flow").mkdir(exist_ok=True)
                    old, unfinished = self.folder("old-skill"), self.folder("half-skill")
                    roleless = self.folder("ux-skill", "if-ux")
                    self.change_record(skills=dict(ROLE_SKILLS, **{PM: PM_SKILLS + ["old-skill"], "if-ux": ["ux-skill"]}),
                                       unfinished={"restart": False, "skills": {PM: ["half-skill", "not-there"]}})
                    before = snapshot(self.home)
                    line = "if-pm: remove skill %s" % old
                    self.assertIn("[dry-run] " + line, self.ok(*args, "--dry-run").splitlines())
                    self.assertEqual(snapshot(self.home), before)
                    out = self.ok(*args).splitlines()
                    self.assertIn(line, out)
                    self.assertIn("if-ux: remove skill %s" % roleless, out)
                    summary = [l for l in out if l.startswith("SUMMARY if-pm:")][0]
                    self.assertIn(" skill=removed skills=%s,old-skill,half-skill removed=9/9 " % ",".join(PM_SKILLS), summary)
                    self.assertFalse(old.exists() or unfinished.exists() or roleless.exists())
                    self.assertEqual([p.name for p in (self.profile(PM) / "skills").iterdir()], ["mine"])
                    self.assertEqual((mine / "SKILL.md").read_text(), "mine\n")

    def test_a_broken_record_removes_nothing_else(self):
        mine, outside = self.folder("mine"), self.profile(PM) / "x"
        outside.mkdir()
        names = ["../x", "", ".", "..", "/", "mine/SKILL.md", "*", str(outside), None, ["mine"]]
        for args in self.RUNS:
            for skills in ({PM: names}, {PM: "mine"}, {"../profiles/if-pm": ["mine"]}, None):
                with self.subTest(args=args, skills=skills):
                    self.ok("--all")
                    self.change_record(skills=skills)
                    self.ok(*args)
                    self.assertTrue(outside.is_dir())
                    self.assertEqual([p.name for p in (self.profile(PM) / "skills").iterdir()], ["mine"])
                    self.assertEqual((mine / "SKILL.md").read_text(), "mine\n")

    def test_a_profile_that_is_no_role_any_more_keeps_its_skills(self):
        old = self.folder("old-skill", "if-old")
        self.change_record(skills=dict(ROLE_SKILLS, **{"if-old": ["old-skill"]}))
        self.ok("--all", "--uninstall")
        self.assertTrue(old.is_dir())


class RestartLine(RecordBase):
    """The .py files of both plugins count."""

    def oversight(self, rel, old, new):
        path = self.repo / "plugins" / "issue-flow-oversight" / rel
        path.write_text(re.sub(old, new, path.read_text(), count=1))
        self.sha = self.commit()

    def test_a_python_file_of_the_oversight_plugin_needs_a_restart(self):
        self.oversight("__init__.py", r"\Z", "\n# changed\n")
        self.assertEqual(self.last_line("--update"), self.installed_line(
            "Restart the gateway: the Python files of a plugin changed."))
        self.assertEqual(self.last_line("--update"), self.installed_line("No restart is needed."))

    def test_the_version_of_the_oversight_plugin_alone_needs_none(self):
        self.oversight("plugin.yaml", r"(?m)^version:.*$", 'version: "99.0"')
        self.assertEqual(self.last_line("--update"), self.installed_line("No restart is needed."))
        self.assertIn('version: "99.0"', (self.home / "plugins/issue-flow-oversight/plugin.yaml").read_text())

    def test_an_oversight_plugin_that_was_not_there_needs_none(self):
        shutil.rmtree(self.home / "plugins" / "issue-flow-oversight")
        self.assertEqual(self.last_line("--update"), self.installed_line("No restart is needed."))
        self.assertTrue((self.home / "plugins/issue-flow-oversight/__init__.py").is_file())


class OperatorSkillBase(RecordBase):
    """The operator has a folder with the name of a skill that the second commit adds."""

    LAST = "project-review repo-mirror ;;"
    OPEN = "OPEN: the skill new-skill of if-pm is not from issue-flow and stays; this version has a skill with the same name"
    MORE = dict(ROLE_SKILLS, **{PM: PM_SKILLS + ["new-skill"]})

    def setUp(self):
        super().setUp()
        self.mine = self.installed(PM, "new-skill")
        (self.mine / "notes").mkdir(parents=True)
        (self.mine / "SKILL.md").write_text("mine\n")
        (self.mine / "notes" / "one.md").write_text("one\n")
        self.before = snapshot(self.mine)
        shutil.copytree(self.repo / "skills" / "spec-update", self.repo / "skills" / "new-skill")
        self.source((self.LAST, "project-review repo-mirror new-skill ;;"))
        self.second = self.sha

    def use(self, commit):
        self.git("checkout", "-q", commit)
        self.sha = commit


class SkillOfTheOperator(OperatorSkillBase):
    """Contract 12.75. A folder with the name of a new skill that issue-flow did not place."""

    def test_update_keeps_it_and_all_by_hand_replaces_it(self):
        dry = self.ok("--update", "--dry-run").splitlines()
        self.assertEqual(dry[-2:], [self.OPEN, "[dry-run] write %s" % self.applied])
        for _ in range(2):
            out = self.ok("--update").splitlines()
            self.assertEqual(out[-2:], [self.OPEN, self.installed_line()])
            self.assertEqual(self.open_lines("\n".join(out)), [self.OPEN])
            self.assertIn("if-pm: skill new-skill is not from issue-flow and stays", out)
            self.assertIn("SUMMARY if-pm: skill=unchanged+kept skills=%s soul=" % ",".join(PM_SKILLS),
                          "\n".join(out))
            self.assertEqual(snapshot(self.mine), self.before)
            self.assertEqual(self.record(), self.finished(self.sha))
        self.use(self.first)
        out = self.ok("--update")
        self.assertEqual((self.open_lines(out), "remove skill" in out), ([], False))
        self.assertEqual(snapshot(self.mine), self.before)
        self.use(self.second)
        out = self.ok("--all")
        self.assertEqual(self.open_lines(out), [self.open_changed(PM, "new-skill")])        # contract 12.82
        self.assertEqual(snapshot(self.replaced(PM, "new-skill-" + self.STAMP)), self.before)
        self.assertIn("if-pm: replaced skill new-skill -> %s" % self.mine, out.splitlines())
        self.assertFalse((self.mine / "notes").exists())
        self.assertEqual(self.record(), self.finished(self.sha, skills=self.MORE))

    def test_the_order_of_the_open_points(self):
        self.source(('"timeout": 10,', '"timeout": 20,'))
        (self.profile(PM) / "SOUL.md").write_text("mine\n")
        self.set_hooks("if-checker", [OTHER_HOOK])
        (self.profile("if-qa") / "shell-hooks-allowlist.json").unlink()
        self.profile("if-old").mkdir()
        self.change_record(skills=dict(ROLE_SKILLS, **{"if-old": ["old-skill"]}))
        self.assertEqual(self.open_lines(self.ok("--update")), [
            "OPEN: the SOUL.md of if-pm was edited and stays; the new text is in %s/profiles/if-pm/SOUL.md" % self.repo,
            self.OPEN,
            "OPEN: the guard of if-checker is not registered, because its config.yaml has other pre_tool_call hooks",
            GuardThatIsNotApproved.line("if-qa"),
            *[line for line in ChangedGuardEntry.lines() if line != ChangedGuardEntry.line("if-checker")],
            "OPEN: the profile if-old belongs to no role any more and stays"])

    def test_a_run_that_stops_after_the_unfinished_record_leaves_it_to_the_older_version(self):
        (self.tmp / "bin").mkdir()
        self.executable("bin/mv", "#!/bin/sh\n%s \"$@\" || exit $?\ncase \"$*\" in *applied.json) kill -9 $PPID ;; esac\n"
                        % shutil.which("mv"))
        env = {"PATH": "%s:%s" % (self.tmp / "bin", os.environ["PATH"])}
        for option in ("--update", "--all"):
            with self.subTest(option):
                self.use(self.second)
                self.assertEqual(self.run_install(option, env=env).returncode, -signal.SIGKILL)
                self.assertEqual(self.record()["unfinished"]["skills"], ROLE_SKILLS)
                self.use(self.first)
                self.assertNotIn("remove skill", self.ok("--update"))
                self.assertEqual(snapshot(self.mine), self.before)

    def test_a_failed_run_by_hand_that_replaced_it_records_it(self):
        (self.profile(PM) / "fake-tools").unlink()
        self.assertEqual(self.run_install("--all", env={"FAKE_TOOLS_FAIL": "1"}).returncode, 1)
        got = self.record()
        self.assertEqual((got["skills"], got["unfinished"]["skills"]), (ROLE_SKILLS, self.MORE))
        self.use(self.first)
        self.assertIn("if-pm: remove skill new-skill", self.ok("--update").splitlines())
        self.assertFalse(self.mine.exists())

    def test_a_record_without_the_key_skills_says_nothing_about_it(self):
        old = json.loads(self.applied.read_text())
        del old["skills"], old["skillSums"]
        self.applied.write_text(json.dumps(old))
        out = self.ok("--update")
        self.assertEqual(self.open_lines(out), [self.not_known()])
        self.assertEqual(snapshot(self.replaced(PM, "new-skill-" + self.STAMP)), self.before)
        self.assertIn("if-pm: replaced skill new-skill -> %s" % self.mine, out.splitlines())
        self.assertEqual(self.record(), self.finished(self.sha, skills=self.MORE))

    def test_an_equal_folder_and_a_recorded_one_are_the_ones_of_issue_flow(self):
        shutil.rmtree(self.mine)
        self.ok("--update")
        self.change_record(skills=ROLE_SKILLS)
        self.assertEqual(self.open_lines(self.ok("--update")), [])
        self.assertEqual(self.record()["skills"], self.MORE)
        (self.mine / "SKILL.md").write_text("edited\n")
        out = self.ok("--update")
        self.assertEqual(self.open_lines(out), [self.open_changed(PM, "new-skill")])
        self.assertIn("if-pm: replaced skill new-skill -> %s" % self.mine, out.splitlines())


class UninstallAndASkillOfTheOperator(OperatorSkillBase):
    """Contract 12.78. --uninstall removes only the skills that issue-flow placed."""

    STAYS = "if-pm: skill new-skill is not from issue-flow and stays"
    RUNS = ((("--uninstall",), False), (("--all", "--uninstall"), False),       # the arguments, and the tracked plugin
            (("--uninstall",), True), (("--all", "--uninstall"), True))
    OFF = {"version": 1, "commit": None, "souls": {}, "skillSums": {}, "uninstalled": True}

    def track(self):
        (self.home / "plugins" / "issue-flow").mkdir()

    def skills_left(self):
        return sorted(str(p.relative_to(self.home / "profiles")) for p in self.home.glob("profiles/*/skills/*"))

    def summary(self, out, role=PM):
        (line,) = [l for l in out if l.startswith("SUMMARY %s:" % role)]
        return line

    def assert_uninstall_keeps_it(self, *args):
        """The run removes each skill of issue-flow and leaves the folder of the operator as it was."""
        tree = snapshot(self.home)
        dry = self.ok(*args, "--dry-run").splitlines()
        self.assertEqual(dry.count("[dry-run] " + self.STAYS), 1)
        self.assertEqual(snapshot(self.home), tree)
        out = self.ok(*args).splitlines()
        self.assertEqual(out.count(self.STAYS), 1)
        self.assertEqual([l for l in out if "new-skill" in l], [self.STAYS])
        self.assertEqual(self.summary(out), "SUMMARY if-pm: profile=present skill=removed+kept skills=%s removed=7/7 "
                         "guard=planning:removed,unregistered+read:removed,unregistered soul=left-alone tools=left-alone" % ",".join(PM_SKILLS))
        self.assertEqual(self.skills_left(), ["if-pm/skills/new-skill"])
        self.assertEqual(snapshot(self.mine), self.before)
        self.assertEqual(list(self.home.rglob(".issue-flow-install.*")), [])

    def test_uninstall_keeps_the_skill_that_an_update_kept(self):
        self.ok("--update")
        self.assert_uninstall_keeps_it("--uninstall")

    def test_all_uninstall_keeps_the_skill_that_an_update_kept(self):
        self.ok("--update")
        self.assert_uninstall_keeps_it("--all", "--uninstall")
        self.assertFalse(self.applied.exists())

    def test_both_runs_keep_it_beside_the_tracked_plugin(self):
        self.ok("--update")
        self.track()
        for args in (("--uninstall",), ("--all", "--uninstall")):
            with self.subTest(args=args):
                self.assert_uninstall_keeps_it(*args)
                self.assertEqual(self.record(), dict(self.OFF, skills={}))
                self.use(self.first)        # this version does not know the name, so it leaves the folder alone
                self.ok("--all")
                self.use(self.second)

    def test_uninstall_keeps_it_after_the_uninstall_of_the_dashboard_plugin(self):
        self.ok("--update")
        self.track()
        for _ in range(2):
            self.ok("--dashboard-plugin", "--uninstall")
            self.assertEqual(self.record(), dict(self.OFF, skills=ROLE_SKILLS, skillSums=self.source_sums()))
        self.assert_uninstall_keeps_it("--uninstall")
        self.assertEqual(self.record(), dict(self.OFF, skills={}))

    def test_an_uninstall_that_stops_halfway_can_be_run_again(self):
        self.ok("--update")
        (self.tmp / "bin").mkdir()
        self.executable("bin/mv", "#!/bin/sh\n%s \"$@\" || exit $?\ncase \"$*\" in *skills/spec-update' '*) kill -9 $PPID ;; esac\n"
                        % shutil.which("mv"))
        env = {"PATH": "%s:%s" % (self.tmp / "bin", os.environ["PATH"])}
        for args, tracked in self.RUNS:
            with self.subTest(args=args, tracked=tracked):
                self.use(self.first)
                self.ok("--all")
                sums = self.source_sums()
                self.use(self.second)
                if tracked and not (self.home / "plugins" / "issue-flow").exists():
                    self.track()
                for name in ("old-skill", "half-skill"):
                    self.installed(PM, name).mkdir()
                self.change_record(skills=dict(ROLE_SKILLS, **{PM: PM_SKILLS + ["old-skill"]}),
                                   unfinished={"restart": False, "skills": {PM: ["repo-mirror", "half-skill"]}})
                self.assertEqual(self.run_install(*args, env=env).returncode, -signal.SIGKILL)
                self.assertFalse(self.installed(PM, "spec-update").exists())
                self.assertTrue(self.installed(PM, "project-planner").exists())
                if tracked:
                    self.assertEqual(self.record(), dict(self.OFF, skills=dict(
                        ROLE_SKILLS, **{PM: PM_SKILLS + ["old-skill", "half-skill"]}), skillSums=sums))
                # An edit between the two runs does not make a recorded skill one of the operator, and it is not lost.
                (self.installed(PM, "project-planner") / "SKILL.md").write_text("edited\n")
                out = self.ok(*args).splitlines()
                self.assertEqual(out.count(self.STAYS), 1)
                (kept,) = [l for l in out if l.startswith("if-pm: the skill project-planner was changed; ")]
                self.assertEqual((Path(kept.split(" is in ")[1]) / "SKILL.md").read_text(), "edited\n")
                self.assertEqual(self.skills_left(), ["if-pm/skills/new-skill"])
                self.assertEqual(snapshot(self.mine), self.before)

    def test_a_folder_made_after_the_uninstall_stays_and_all_installs_again(self):
        shutil.rmtree(self.mine)
        self.ok("--update")
        self.track()
        self.ok("--uninstall")
        self.assertEqual(self.skills_left(), [])
        self.assertEqual(self.record(), dict(self.OFF, skills={}))
        mine = self.installed("if-worker")
        mine.mkdir()
        (mine / "SKILL.md").write_text("mine\n")
        before = snapshot(mine)
        for args in (("--uninstall",), ("--all", "--uninstall")):
            with self.subTest(args=args):
                out = self.ok(*args).splitlines()
                self.assertIn("if-worker: skill issue-flow-worker is not from issue-flow and stays", out)
                self.assertEqual(self.summary(out, "if-worker"), "SUMMARY if-worker: profile=present skill=kept skills=- "
                                 "removed=0/0 guard=read:absent,not-registered soul=left-alone tools=left-alone")
                self.assertEqual(snapshot(mine), before)
                self.assertEqual(self.record(), dict(self.OFF, skills={}))
        self.ok("--all")
        self.assertEqual(self.record(), self.finished(self.sha, skills=self.MORE))
        self.assertEqual(self.skills_left(), sorted("%s/skills/%s" % (r, s) for r, names in self.MORE.items() for s in names))

    def test_a_folder_that_is_equal_to_the_one_of_this_version_is_removed(self):
        shutil.rmtree(self.mine)
        self.ok("--update")
        self.change_record(skills=ROLE_SKILLS)
        out = self.ok("--uninstall").splitlines()
        self.assertIn("if-pm: remove skill %s" % self.mine, out)
        self.assertNotIn(self.STAYS, out)
        self.assertEqual(self.skills_left(), [])

    def output_by_name(self):
        """The whole output of --uninstall when it removes each skill of this version by its name."""
        out = []
        for role in ALL_ROLES:
            home, skills, guard = self.profile(role), self.MORE.get(role, []), "-"
            out += ["%s: remove skill %s" % (role, home / "skills" / name) for name in skills]
            if role == PM:
                out += ["if-pm: remove plugin issue-flow-channels", ChannelsPluginBase.IN_THE_LIST]  # contract 12.85 and 12.90
            if role in (PM, INTERVIEWER):
                out.append("%s: planning guard entry removed from hooks.pre_tool_call" % role)
                out += ["%s: remove planning guard file %s" % (role, home / "hooks" / name)
                        for name in ("planning-guard.py", "readonly-guard.py")]
                guard = "%s:removed,unregistered" % ("planning" if role == PM else "interview")
            if role in READERS:
                out += ["%s: tracker-read guard entry removed from hooks.pre_tool_call" % role,
                        "%s: remove tracker-read guard file %s" % (role, home / "hooks" / READ_GUARD)]
                guard = (guard + "+" if role == PM else "") + "read:removed,unregistered"
            if role in GUARDED:
                out += ["%s: remove guard %s" % (role, home / "hooks" / "readonly-guard.py"),
                        "%s: ACTION NEEDED: remove the readonly-guard entry from hooks.pre_tool_call in %s/config.yaml. "
                        "With fail_closed: true and the script gone, every terminal call of this profile is blocked." % (role, home)]
                guard = "removed,config-entry-remains"
            out.append("SUMMARY %s: profile=present skill=%s skills=%s removed=%d/%d guard=%s soul=left-alone tools=left-alone"
                       % (role, "removed" if skills else "-", ",".join(skills) or "-", len(skills), len(skills), guard))
        return out

    def test_without_the_key_skills_each_skill_goes_by_its_name(self):
        old = json.loads(self.applied.read_text())
        del old["skills"], old["skillSums"]
        action = UninstallBesideTheTrackedPlugin.ACTION
        for text, tracked in ((json.dumps(old), False), (None, False), (json.dumps(old), True), (None, True)):
            with self.subTest(record=text is not None, tracked=tracked):
                self.ok("--all")
                (self.mine / "SKILL.md").write_text("mine\n")
                moved = len(self.all_replaced())
                if tracked and not (self.home / "plugins" / "issue-flow").exists():
                    self.track()
                self.applied.unlink()
                if text:
                    self.applied.write_text(text)
                # The folder that differs is kept, and nobody can say who changed it (contract 12.82).
                self.assertEqual(self.ok("--uninstall").splitlines(),
                                 self.output_by_name() + [self.not_known()] + [action] * tracked)
                self.assertEqual(self.skills_left(), [])
                self.assertEqual(len(self.all_replaced()), moved + 1)
                if tracked:
                    self.assertEqual(self.record(), {"version": 1, "commit": None, "souls": {}, "uninstalled": True})
                else:
                    self.assertEqual(self.applied.read_text() if self.applied.exists() else None, text)


class LockOfEachRun(RecordBase):
    """Contract 12.75. The older runs and each --uninstall take the lock too."""

    RUNS = ((), ("--dashboard-plugin",), ("--uninstall",), ("--dashboard-plugin", "--uninstall"))

    def test_a_run_stops_while_another_one_is_at_work(self):
        lock = self.home / "issue-flow" / ".install.lock"
        lock.mkdir()
        self.edit("skills/issue-flow-pm/SKILL.md")
        self.edit("scripts/projects.py", "\n# changed\n")
        before = snapshot(self.home)
        fd = os.open(lock, os.O_RDONLY)
        try:
            fcntl.flock(fd, fcntl.LOCK_EX)
            for tracked in (False, True):
                if tracked:
                    (self.home / "plugins" / "issue-flow").mkdir()
                    before = snapshot(self.home)
                for args in self.RUNS:
                    with self.subTest(args=args, tracked=tracked):
                        r = self.run_install(*args)
                        self.assertEqual((r.returncode, r.stdout, r.stderr),
                                         (3, "", self.STOPPED + "another run of install.sh is at work\n"))
                        self.assertIn("[dry-run] ", self.ok(*args, "--dry-run"))
                        self.assertEqual(snapshot(self.home), before)
        finally:
            os.close(fd)
        for args in self.RUNS:
            self.ok(*args)
            self.assertFalse(lock.exists())

    def test_an_uninstall_takes_the_lock_without_the_folder_of_issue_flow(self):
        (self.tmp / "bin").mkdir()
        self.executable("bin/python3", "#!/bin/sh\n[ \"$1 $2\" != \"- 9\" ] || touch '%s/locked'\nexec %s \"$@\"\n"
                        % (self.tmp, shutil.which("python3")))
        shutil.rmtree(self.home / "issue-flow")
        self.ok("--uninstall", env={"PATH": "%s:%s" % (self.tmp / "bin", os.environ["PATH"])})
        self.assertTrue((self.tmp / "locked").exists())
        self.assertFalse((self.home / "issue-flow").exists())

    def test_an_uninstall_without_a_target_does_not_make_it(self):
        gone = self.tmp / "no-home"
        for args in self.RUNS[2:]:
            self.ok(*args, env={"HERMES_HOME": str(gone)})
            self.assertFalse(gone.exists())


class InstalledAgainAfterAnUninstall(RecordBase):
    """Contract 12.75. The two older runs say that the updates are off."""

    def setUp(self):
        super().setUp()
        self.tracked = self.home / "plugins" / "issue-flow"
        self.tracked.mkdir()
        self.action = ("ACTION NEEDED: the updates of issue-flow are off, because it was uninstalled here. "
                       "Switch them on: bash %s/install.sh --all" % self.tracked)

    def test_the_last_line_names_the_command(self):
        self.ok("--all", "--uninstall")
        off = {"version": 1, "commit": None, "souls": {}, "skills": {}, "skillSums": {}, "uninstalled": True}
        self.assertEqual(self.record(), off)
        for _ in range(2):          # also when the run changes nothing
            out = self.ok("--dashboard-plugin").splitlines()
            self.assertEqual((out[-1], out.count(self.action)), (self.action, 1))
            self.assertEqual(self.record(), off)
        for _ in range(2):
            out = self.ok().splitlines()
            self.assertEqual((out[-1], out.count(self.action)), (self.action, 1))
            self.assertEqual(self.record(), self.finished(None, uninstalled=True))
        self.assertNotIn(self.action, self.ok("--all"))
        self.assertEqual(self.record(), self.finished(self.sha))

    def test_without_the_plugin_or_the_key_there_is_no_line(self):
        text = "the updates of issue-flow are off"
        runs = ((), ("--dashboard-plugin",))
        plain = [self.ok(*args) for args in runs]
        self.assertNotIn(text, "".join(plain))
        self.change_record(uninstalled=True, commit=None)
        self.assertEqual([self.ok(*args) for args in runs], [out + self.action + "\n" for out in plain])
        self.tracked.rmdir()
        self.assertEqual([self.ok(*args) for args in runs], plain)


class GuardThatIsNotApproved(RecordBase):
    """Contract 12.75. Hermes skips the hook of a gateway that nobody approved."""

    TOKEN = "tok-0123456789-secret"
    READ = "OPEN: the tracker-read guard of if-pm is registered and not approved, so a gateway skips it; " \
           "approve it as in step 1 of the install by hand"

    @staticmethod
    def line(role, guard="guard"):
        return ("OPEN: the %s of %s is registered and not approved, so a gateway skips it; "
                "approve it as in step 1 of the install by hand" % (guard, role))

    def allowlist(self, role=PM):
        return self.profile(role) / "shell-hooks-allowlist.json"

    def set_accept(self, text):
        path = self.profile(PM) / "config.yaml"
        lines = [l for l in path.read_text().splitlines() if not l.startswith("hooks_auto_accept:")]
        path.write_text("\n".join(lines + ["hooks_auto_accept: " + text] if text else lines) + "\n")

    def test_each_profile_of_a_gateway_has_a_line_and_one_that_only_runs_cards_has_none(self):
        for role in GATEWAY_ROLES:
            self.allowlist(role).unlink()
        want = [self.line(role) for role in ALL_ROLES if role in GATEWAY_ROLES]
        want.insert(1, self.READ)
        self.assertEqual(len(want), 9)
        out = self.ok("--update").splitlines()
        self.assertEqual(out[-10:], want + [self.installed_line()])
        self.assertEqual(self.open_lines("\n".join(out)), want)
        for args in (("--all",), ("--update", "--dry-run"), ("--all", "--dry-run")):
            self.assertEqual(self.open_lines(self.ok(*args)), want, args)
        self.assertEqual(self.open_lines(self.ok()), [])
        self.assertEqual({c.split(" config get --json ")[1] for c in self.calls() if " config get " in c},
                         {"hooks.pre_tool_call", "hooks_auto_accept"})
        self.assertEqual([c for c in self.calls() if " config set " in c], [])

    def test_a_guard_that_this_run_registers_has_the_line_too(self):
        for role in ("if-qa", "if-checker"):
            (self.profile(role) / "config.yaml").unlink()
        self.allowlist("if-qa").unlink()
        self.assertEqual(self.open_lines(self.ok("--update")), [self.line("if-qa")])

    def test_only_the_event_and_the_whole_command_in_the_allowlist_count(self):
        command = self.guard_entry(PM)["command"]
        good = {"event": "pre_tool_call", "command": command}
        read = {"event": "pre_tool_call", "command": self.read_entry(PM)["command"]}
        mine, both = [self.line(PM)], [self.line(PM), self.READ]
        for text, want in (
                (json.dumps({"approvals": [None, {"event": "x"}, good, read]}), []),
                ("\ufeff" + json.dumps({"approvals": [good, read]}), []),
                (json.dumps({"approvals": [good]}), [self.READ]),
                (json.dumps({"approvals": [dict(good, event="post_tool_call"), read]}), mine),
                (json.dumps({"approvals": [dict(good, command=command + " --more"), read]}), mine),
                (json.dumps({"approvals": command}), both), (json.dumps([good]), both), ("{", both), ("", both)):
            with self.subTest(text):
                self.allowlist().write_text(text, encoding="utf-8")
                self.assertEqual(self.open_lines(self.ok("--update")), want)

    def test_the_setting_that_accepts_each_hook_counts(self):
        self.allowlist().unlink()
        path = self.profile(PM) / "config.yaml"
        path.write_text("api_token: %s\n" % self.TOKEN + path.read_text())
        for text, accepted in (("true", True), ("\"Yes\"", True), ("on", True), ("1", False), ("false", False),
                               ("\"no\"", False), ("[true]", False), (None, False)):
            with self.subTest(text):
                self.set_accept(text)
                out = self.ok("--update")
                self.assertEqual(self.open_lines(out), [] if accepted else [self.line(PM), self.READ])
                self.assertNotIn(self.TOKEN, out)
                self.assertNotIn("hooks_auto_accept", out)

    def test_an_edited_entry_is_looked_up_by_its_own_command(self):
        edited = dict(self.guard_entry(PM), command=self.guard_entry(PM)["command"] + " --token=" + self.TOKEN)
        self.set_hooks(PM, [edited])
        stays = "OPEN: the guard entry of if-pm in config.yaml was edited and stays"
        out = self.ok("--update")
        self.assertEqual(self.open_lines(out), [stays, self.line(PM)])
        self.assertNotIn(self.TOKEN, out)
        self.allowlist().write_text(json.dumps({"approvals": [{"event": "pre_tool_call", "command": command}
                                                              for command in (edited["command"], self.read_entry(PM)["command"])]}))
        self.assertEqual(self.open_lines(self.ok("--update")), [stays])

    def test_a_guard_that_is_not_registered_has_only_its_own_line(self):
        self.allowlist("if-qa").unlink()
        self.set_hooks("if-qa", [OTHER_HOOK])
        self.assertEqual(self.open_lines(self.ok("--update")), [
            "OPEN: the guard of if-qa is not registered, because its config.yaml has other pre_tool_call hooks"])


class OlderRunsRecordWhatTheyWrite(RecordBase):
    """Contract 12.75. ./install.sh adds its skills, guard entries and SOUL.md files to applied.json."""

    def test_the_next_update_takes_the_things_of_another_clone_away(self):
        shutil.copytree(self.repo / "skills" / "spec-update", self.repo / "skills" / "new-skill")
        self.edit("profiles/if-qa/SOUL.md")
        self.source(("project-review repo-mirror ;;", "project-review repo-mirror new-skill ;;"),
                    ("\nGUARD_MATCHER='", "\nGUARD_MATCHER='web_new|"),
                    ("\nPLANNING_MATCHER='", "\nPLANNING_MATCHER='web_new|"))
        other = {role: dict(self.guard_entry(role), matcher="web_new|" + self.guard_entry(role)["matcher"])
                 for role in ("if-checker", PM)}
        for role in other:
            (self.profile(role) / "config.yaml").unlink()
        self.set_plugins(enabled=[CHANNELS])
        soul = self.profile("if-qa") / "SOUL.md"
        soul.unlink()
        before = self.record()
        self.ok()
        self.assertEqual({role: self.hooks(role) for role in other}, {role: [other[role]] for role in other})
        self.assertEqual(self.record(), dict(
            before, commit=None, skills=dict(ROLE_SKILLS, **{PM: PM_SKILLS + ["new-skill"]}),
            skillSums=self.source_sums(dict(ROLE_SKILLS, **{PM: PM_SKILLS + ["new-skill"]})),
            guards=dict(before["guards"], **{role: entry_sum(entry) for role, entry in other.items()}),
            souls=dict(before["souls"], **{"if-qa": sha256(soul)})))
        self.git("checkout", "-q", self.first)
        self.sha = self.first
        out = self.ok("--update")
        self.assertEqual(self.open_lines(out), [])
        self.assertIn("if-pm: remove skill new-skill", out.splitlines())
        self.assertFalse(self.installed(PM, "new-skill").exists())
        self.assertEqual({role: self.hooks(role) for role in other}, {role: [self.guard_entry(role)] for role in other})
        self.assertEqual(sha256(soul), self.source_souls()["if-qa"])
        self.assertEqual(self.record(), self.finished(self.first))

    def test_what_is_equal_is_recorded_and_the_commit_stays(self):
        full = self.record()
        self.change_record(souls={}, guards={}, skills={"if-pm": ["old-skill"]}, skillSums={})
        self.ok()
        self.assertEqual(self.record(), dict(full, skills=dict(ROLE_SKILLS, **{PM: ["old-skill"] + PM_SKILLS})))
        self.ok("--dry-run")

    def test_what_the_operator_edited_is_not_recorded(self):
        full = self.record()
        self.change_record(souls={}, guards={})
        for role in ("if-checker", PM):
            self.set_hooks(role, [dict(self.guard_entry(role), timeout=60)])
        (self.profile("if-qa") / "SOUL.md").write_text("mine\n")
        self.ok()
        guards = {role: value for role, value in full["guards"].items() if role not in ("if-checker", PM)}
        souls = {role: value for role, value in full["souls"].items() if role != "if-qa"}
        self.assertEqual(self.record(), dict(full, guards=guards, souls=souls))

    def test_a_run_that_ends_at_a_call_of_hermes_has_recorded_the_files(self):
        shutil.copytree(self.repo / "skills" / "spec-update", self.repo / "skills" / "new-skill")
        self.source(("project-review repo-mirror ;;", "project-review repo-mirror new-skill ;;"))
        kill = self.executable("hermes", "#!/bin/sh\ncase \"$*\" in 'tools disable'*) kill -9 $PPID ;; esac\n'%s' \"$@\"\n" % FAKE)
        (self.profile(PM) / "fake-tools").unlink()
        self.assertEqual(self.run_install(env={"ISSUE_FLOW_HERMES_BIN": str(kill)}).returncode, -signal.SIGKILL)
        self.assertEqual(self.record()["skills"][PM], PM_SKILLS + ["new-skill"])


class ChangedGuardEntry(RecordBase):
    """Contract 12.75. A running gateway keeps the older timeout and fail_closed of an entry."""

    GUARDS = tuple(role for role in ALL_ROLES if role in GUARDED + (PM, INTERVIEWER))

    @staticmethod
    def line(role, guard="guard"):
        return ("OPEN: the %s entry of %s has a new timeout or fail_closed; "
                "a running gateway uses it after its next restart" % (guard, role))

    @classmethod
    def lines(cls):
        """The lines for each guard. The tracker-read guard is the second one of if-pm and the one of if-worker."""
        read = [cls.line(role, "tracker-read guard") for role in READERS]
        rest = [cls.line(role) for role in cls.GUARDS]
        return rest[:1] + read + rest[1:]

    def test_a_new_version_with_another_timeout_or_fail_closed(self):
        some = [self.line(role) for role in self.GUARDS]
        self.assertEqual((len(some), len(self.lines())), (12, 14))
        for old, new, want in (('"timeout": 10,', '"timeout": 20,', self.lines()),
                               # The tracker-read guard has no fail_closed.
                               (';; *) echo true ;; esac; } # key', ';; *) echo false ;; esac; } # key', some)):
            with self.subTest(new):
                self.source((old, new))
                self.assertEqual(self.open_lines(self.ok("--update", "--dry-run")), want)
                out = self.ok("--update").splitlines()
                self.assertEqual(out[-len(want) - 1:], want + [self.installed_line()])
                self.assertEqual(self.open_lines(self.ok("--update")), [])

    def test_a_changed_matcher_alone_has_no_line(self):
        self.source(("\nGUARD_MATCHER='", "\nGUARD_MATCHER='web_new|"), ("\nPLANNING_MATCHER='", "\nPLANNING_MATCHER='web_new|"))
        out = self.ok("--update")
        self.assertIn("if-pm: planning guard entry replaced in config.yaml", out.splitlines())
        self.assertEqual(self.open_lines(out), [])

    def test_all_by_hand_replaces_an_edited_entry(self):
        for change, lines in (({"timeout": 60}, [self.line(PM)]), ({"fail_closed": False}, [self.line(PM)]),
                              ({"matcher": "x"}, [])):
            with self.subTest(change):
                self.set_hooks(PM, [dict(self.guard_entry(PM), **change)])
                self.assertEqual(self.open_lines(self.ok("--all")), lines)

    def test_an_entry_that_was_not_replaced_has_no_line(self):
        self.source(('"timeout": 10,', '"timeout": 20,'))
        r = self.run_install("--update", env={"FAKE_SET_DROPS": "1"})
        self.assertEqual((r.returncode, self.open_lines(r.stdout)), (1, []))


class TrackerReadGuardBase(RecordBase):
    """What the classes for the tracker-read guard share (contract 12.104)."""

    RUNS = ((), ("--all",), ("--update",))
    PLAIN = {"matcher": "terminal", "command": "/usr/local/bin/audit.sh --token abc", "timeout": 5}
    VARIABLE = {"matcher": "terminal", "command": "${HOME}/bin/audit.sh", "timeout": 5}

    def file(self, role):
        return self.profile(role) / "hooks" / READ_GUARD

    def config(self, role):
        return self.profile(role) / "config.yaml"

    def full(self, role):
        """The whole list hooks.pre_tool_call of the profile."""
        (line,) = [l for l in self.config(role).read_text().splitlines() if l.startswith("  pre_tool_call: ")]
        return json.loads(line[len("  pre_tool_call: "):])

    def own(self, role):
        """The entries of issue-flow in a profile."""
        return [self.guard_entry(PM)] * (role == PM) + [self.read_entry(role)]

    def write(self, role, hooks):
        # The fake writes a changed list as the last lines, so the list stands there from the start.
        plugins = "plugins.enabled: %s\n" % json.dumps([CHANNELS]) if role == PM else ""
        self.config(role).write_text("model: m\n%shooks:\n  pre_tool_call: %s\n" % (plugins, json.dumps(hooks)))

    def without(self, role):
        """The profile as a version before this guard left it."""
        self.file(role).unlink(missing_ok=True)
        self.write(role, self.own(role)[:-1])
        guards = {key: value for key, value in self.record()["guards"].items() if key != role + "+read"}
        self.change_record(guards=guards)

    def by_hand(self, role):
        return """\
%s: config.yaml already has other pre_tool_call hooks; not replacing them.
%s: ACTION NEEDED: add the tracker-read guard to hooks.pre_tool_call in %s, keeping the other entries:
    hooks:
      pre_tool_call:
        - matcher: "terminal"
          command: "%s"
          timeout: 10
          fail_closed: false
""" % (role, role, self.config(role), self.read_entry(role)["command"])

    def summary(self, out, role):
        (line,) = [l for l in out.splitlines() if l.startswith("SUMMARY %s:" % role)]
        return line

    def words(self, role, planning, read):
        return " guard=%s " % ("planning:%s+read:%s" % (planning, read) if role == PM else "read:" + read)


class TrackerReadGuardInstall(TrackerReadGuardBase):
    """Contract 12.104. The guard on direct reads of tracker text, in if-pm and in if-worker."""

    def test_a_first_install_has_the_file_and_one_entry_in_both_profiles(self):
        for args in (("--all", "--create-profiles"), ("--create-profiles",)):
            with self.subTest(args=args):
                shutil.rmtree(self.home)
                self.home.mkdir()
                out = self.ok(*args)
                for role in READERS:
                    self.assertEqual(self.file(role).read_bytes(), (ROOT / "hooks" / READ_GUARD).read_bytes())
                    self.assertEqual(oct(self.file(role).stat().st_mode & 0o777), "0o755")
                    self.assertEqual(self.full(role), self.own(role))
                    self.assertIn("%s: installed tracker-read guard file -> %s" % (role, self.file(role)), out.splitlines())
                    self.assertIn("%s: tracker-read guard registered (hooks.pre_tool_call has %d entries)"
                                  % (role, len(self.own(role))), out.splitlines())
                    self.assertIn(self.words(role, "installed,registered", "installed,registered"), self.summary(out, role))
                for role in ALL_ROLES:
                    self.assertEqual(self.file(role).exists(), role in READERS, role)

    def test_a_second_run_changes_nothing(self):
        before = content(self.home)
        for args in self.RUNS:
            with self.subTest(args=args):
                self.log.unlink(missing_ok=True)
                out = self.ok(*args)
                after = content(self.home)
                for rel in ("issue-flow/applied.json",):
                    after[rel] = before[rel]       # it has the time of the run
                self.assertEqual(after, before)
                self.assertEqual([c for c in self.calls() if " config set " in c or " config unset " in c], [])
                for role in READERS:
                    self.assertIn("%s: tracker-read guard already registered in config.yaml" % role, out.splitlines())
                    self.assertIn(self.words(role, "unchanged,registered", "unchanged,registered"), self.summary(out, role))
        self.assertEqual(self.record(), self.finished(self.sha))

    def test_a_home_of_an_older_version_gets_the_guard(self):
        for args in self.RUNS:
            for role in READERS:
                with self.subTest(args=args, role=role):
                    self.without(role)
                    if args:
                        self.assertIn("[dry-run] %s: register tracker-read guard: read hooks.pre_tool_call, add {matcher: "
                                      "terminal, command: %s, timeout: 10, fail_closed: false}, keep the other entries, "
                                      % (role, self.read_entry(role)["command"]), self.ok(*args, "--dry-run"))
                        self.assertFalse(self.file(role).exists())
                    self.assertEqual(self.open_lines(self.ok(*args)), [])
                    self.assertEqual(self.full(role), self.own(role))
                    self.assertTrue(self.file(role).is_file())
                    self.assertEqual(self.record()["guards"], self.finished(self.sha)["guards"])


class TrackerReadGuardOtherHooks(TrackerReadGuardBase):
    """Contract 12.104. The hooks of the operator stay as they are."""

    def test_other_hooks_are_the_same_bytes_after_an_install_and_an_uninstall(self):
        for args in self.RUNS:
            for role in READERS:
                with self.subTest(args=args, role=role):
                    self.write(role, [self.PLAIN])
                    before = self.config(role).read_bytes()
                    self.ok(*args)
                    self.assertEqual(self.full(role), [self.PLAIN] + self.own(role))
                    self.ok("--uninstall")
                    self.assertEqual(self.config(role).read_bytes(), before)
                    self.ok("--all")

    def test_a_list_that_hermes_changes_is_not_written(self):
        for args in self.RUNS:
            for role in READERS:
                with self.subTest(args=args, role=role):
                    self.write(role, [self.VARIABLE] + self.own(role)[:-1])
                    before = self.config(role).read_bytes()
                    out = self.ok(*args)
                    self.assertEqual(self.config(role).read_bytes(), before)
                    self.assertIn(self.by_hand(role), out)
                    self.assertIn(self.words(role, "unchanged,registered", "unchanged,NOT-registered"), self.summary(out, role))
                    self.assertEqual(self.open_lines(out), [
                        "OPEN: the tracker-read guard of %s is not registered, because its config.yaml has other "
                        "pre_tool_call hooks" % role] if args else [])
                    self.write(role, [self.VARIABLE] + self.own(role))     # the step by hand
                    self.assertEqual(self.open_lines(self.ok(*args)), [])
                    # The uninstall takes out the entries of issue-flow only.
                    self.ok("--uninstall")
                    self.write(role, [self.VARIABLE])
                    want = self.config(role).read_bytes()
                    self.write(role, [self.read_entry(role), self.VARIABLE])
                    self.ok("--uninstall")
                    self.assertEqual(self.config(role).read_bytes(), want)
                    self.write(role, self.own(role))
                    self.ok("--all")

    def test_a_variable_outside_the_hooks_does_not_stop_it_beside_the_planning_guard(self):
        # The one entry in the list is from issue-flow, so there is no hook of the operator that a write can damage.
        self.without(PM)
        path = self.config(PM)
        path.write_text("base: ${HOME}\n" + path.read_text())
        self.assertEqual(self.open_lines(self.ok("--update")), [])
        self.assertEqual(self.full(PM), self.own(PM))
        self.assertIn("base: ${HOME}\n", path.read_text())


class TrackerReadGuardUninstall(TrackerReadGuardBase):
    """Contract 12.104. --uninstall takes the entry out before the file."""

    def test_uninstall_removes_the_entry_and_the_file(self):
        for args in (("--uninstall",), ("--all", "--uninstall")):
            with self.subTest(args=args):
                before = snapshot(self.home)
                dry = self.ok(*args, "--dry-run")
                self.assertEqual(snapshot(self.home), before)
                out = self.ok(*args)
                for role in READERS:
                    self.assertIn("[dry-run] %s: remove the tracker-read guard entry from hooks.pre_tool_call "
                                  "(the other entries stay)" % role, dry.splitlines())
                    self.assertIn("%s: tracker-read guard entry removed from hooks.pre_tool_call" % role, out.splitlines())
                    self.assertIn("%s: remove tracker-read guard file %s" % (role, self.file(role)), out.splitlines())
                    self.assertIn(self.words(role, "removed,unregistered", "removed,unregistered"), self.summary(out, role))
                    self.assertEqual((self.full(role), list(self.file(role).parent.iterdir())), ([], []))
                    self.assertIn(self.words(role, "absent,not-registered", "absent,not-registered"),
                                  self.summary(self.ok("--uninstall"), role))
                self.ok("--all")

    def test_uninstall_keeps_the_file_while_the_entry_is_there(self):
        # python3 ends with exit 2 without its script, and Hermes takes that for a refusal.
        r = self.run_install("--uninstall", env={"FAKE_CONFIG_FAIL": "1"})
        self.assertEqual(r.returncode, 0, r.stderr)
        for role in READERS:
            self.assertIn("%s: ACTION NEEDED: remove the tracker-read-guard entry from hooks.pre_tool_call in %s, then run "
                          "--uninstall again. The guard file is kept until then: an entry whose script is gone blocks "
                          "every terminal call of this profile." % (role, self.config(role)), r.stdout.splitlines())
            self.assertIn(self.words(role, "kept,config-entry-remains", "kept,config-entry-remains"), self.summary(r.stdout, role))
            self.assertTrue(self.file(role).is_file())


class TrackerReadGuardRecord(TrackerReadGuardBase):
    """Contract 12.104. The second guard of a profile has its own key in applied.json."""

    def test_an_edited_entry_stays_with_update_and_goes_with_all(self):
        for role in READERS:
            with self.subTest(role=role):
                edited = dict(self.read_entry(role), timeout=60)
                self.write(role, self.own(role)[:-1] + [edited])
                out = self.ok("--update")
                self.assertEqual(self.open_lines(out), [
                    "OPEN: the tracker-read guard entry of %s in config.yaml was edited and stays" % role])
                self.assertIn("%s: tracker-read guard entry in config.yaml was edited and stays" % role, out.splitlines())
                self.assertEqual(self.full(role)[-1], edited)
                self.assertEqual(self.record(), self.finished(self.sha))
                self.assertEqual(self.open_lines(self.ok("--all")), [ChangedGuardEntry.line(role, "tracker-read guard")])
                self.assertEqual(self.full(role), self.own(role))

    def test_a_failed_run_does_not_make_its_own_entry_an_edited_one(self):
        old = self.record()["guards"]
        self.source(('"timeout": 10,', '"timeout": 20,'))
        self.stopped_halfway()
        want = {role + "+read": entry_sum(dict(self.read_entry(role), timeout=20)) for role in READERS}
        got = self.record()
        self.assertEqual((got["guards"], {key: got["unfinished"]["guards"][key] for key in want}), (old, want))
        self.source(('"timeout": 20,', '"timeout": 30,'))
        self.ok("--update")
        for role in READERS:
            self.assertEqual(self.full(role)[-1], dict(self.read_entry(role), timeout=30))

    def test_a_profile_without_a_role_keeps_its_checksum(self):
        self.profile("if-old").mkdir()
        guards = dict(self.record()["guards"], **{"if-old+read": "b" * 64, "if-old+other": "c" * 64, "x+read": "d" * 64})
        self.change_record(guards=guards)
        self.assertEqual(self.open_lines(self.ok("--update")), ["OPEN: the profile if-old belongs to no role any more and stays"])
        self.assertEqual(self.record()["guards"], dict(self.finished(self.sha)["guards"], **{"if-old+read": "b" * 64}))

    def test_a_missing_source_stops_the_run(self):
        (self.repo / "hooks" / READ_GUARD).unlink()
        before = content(self.home)
        for args in (("--all",), ()):
            r = self.run_install(*args)
            self.assertEqual((r.returncode, r.stdout, r.stderr),
                             (1, "", "install.sh: missing %s\n" % (self.repo / "hooks" / READ_GUARD)))
        self.assertEqual(content(self.home), before)

    def test_the_installed_guard_names_the_script_of_its_profile(self):
        project = self.tmp / "project"
        project.mkdir()
        (project / ".issue-flow.json").write_text("{}")
        for role in READERS:
            payload = {"tool_name": "terminal", "tool_input": {"command": "gh issue view 5"}, "session_id": "",
                       "cwd": str(project)}
            r = subprocess.run(shlex.split(self.read_entry(role)["command"]), input=json.dumps(payload),
                               capture_output=True, text=True)
            script = self.installed(role) / "scripts" / "trusted_text.py"
            self.assertEqual((r.returncode, r.stderr), (2, ""))
            self.assertIn("\n    python3 %s 5 --forge github\n" % script, json.loads(r.stdout)["message"])
            self.assertTrue(script.is_file())

    def test_the_closing_notes_say_who_approves_it(self):
        self.assertIn("     The tracker-read guard checks each terminal command of if-pm and if-worker in a project of "
                      "issue-flow. The step\n     for if-pm approves it too. if-worker needs no step, because Hermes "
                      "approves the hooks of a card itself.\n", self.ok())


class ChangedSkillBase(RecordBase):
    """Contract 12.82. The operator, an agent or the curator changed an installed skill."""

    NOTE = "the private word quagga"
    UPDATE, ALL, OLDER = ("--update",), ("--all",), ()
    UNINSTALL, ALL_UNINSTALL = ("--uninstall",), ("--all", "--uninstall")
    RUNS = (UPDATE, ALL, OLDER, UNINSTALL, ALL_UNINSTALL)

    def setUp(self):
        super().setUp()
        self.worker = self.installed("if-worker")

    def add_note(self, folder=None):
        folder = folder or self.worker
        (folder / "references").mkdir(exist_ok=True)
        (folder / "references" / "notes.md").write_text(self.NOTE + "\n")
        return snapshot(folder)

    def new_version(self, *files):
        """A commit that changes the files. A shared reference is a file of each skill."""
        for rel in files or ("references/ste.md",):
            self.edit(rel)
        self.sha = self.commit()

    def keep_home(self):
        self.kept = self.tmp / "kept-home"
        shutil.copytree(self.home, self.kept, symlinks=True)

    def restore_home(self):
        shutil.rmtree(self.home)
        shutil.copytree(self.kept, self.home, symlinks=True)

    def files_of(self, folder):
        """As source_skill, for an installed folder."""
        return {str(p.relative_to(folder)): ("exec" if os.access(p, os.X_OK) else "file", p.read_bytes())
                for p in folder.rglob("*") if p.is_file()}

    def assert_new_skills(self):
        for role, names in ROLE_SKILLS.items():
            for name in names:
                self.assertEqual(self.files_of(self.installed(role, name)), self.source_skill(name), name)

    def assert_record_after(self, args):
        """The whole applied.json of a clean run."""
        if args == self.ALL_UNINSTALL:
            self.assertFalse(self.applied.exists())
        elif args == self.UNINSTALL:
            self.assertEqual(self.applied.read_bytes(), (self.kept / "issue-flow" / "applied.json").read_bytes())
        else:
            self.assertEqual(self.record(), self.finished(None if args == self.OLDER else self.sha))

    def lines_of(self, out):
        """Each line of the output about a changed skill."""
        return [l for l in out.splitlines() if "changed; the old folder is in" in l or "changed before this run" in l]

    def remains(self):
        return sorted(p.name for p in self.home.rglob(".issue-flow-install.*"))


class ChangedSkills(ChangedSkillBase):
    """The old folder goes to replaced-skills/, and a line names it."""

    def test_each_run_keeps_a_new_file_and_a_changed_one(self):
        spec = self.installed(PM, "spec-update")
        (spec / "SKILL.md").write_text((spec / "SKILL.md").read_text() + self.NOTE + "\n")
        folders = {"if-pm/replaced-skills/spec-update-" + self.STAMP: snapshot(spec),
                   "if-worker/replaced-skills/issue-flow-worker-" + self.STAMP: self.add_note()}
        self.new_version()
        self.keep_home()
        for args in self.RUNS:
            with self.subTest(args=args):
                self.restore_home()
                text = self.open_changed if args in (self.UPDATE, self.ALL) else self.changed
                want = [text(PM, "spec-update"), text("if-worker", "issue-flow-worker")]
                before = snapshot(self.home)
                dry = self.ok(*args, "--dry-run")
                self.assertEqual(snapshot(self.home), before)
                self.assertEqual(self.lines_of(dry), [("" if l.startswith("OPEN: ") else "[dry-run] ") + l for l in want])
                out = self.ok(*args)
                self.assertEqual(self.lines_of(out), want)
                self.assertEqual({rel: snapshot(self.home / "profiles" / rel) for rel in self.all_replaced()}, folders)
                self.assertNotIn("quagga", dry + out)
                lines = out.splitlines()
                if text == self.open_changed:
                    self.assertEqual(self.open_lines(out), want)
                    self.assertEqual(lines[-3:], want + [self.installed_line()])
                else:
                    named = "if-worker: %s %s" % (("remove skill", self.worker) if args else (
                        "replaced skill issue-flow-worker ->", self.worker))
                    self.assertEqual(lines[lines.index(named) + 1], want[1])
                if args in (self.UNINSTALL, self.ALL_UNINSTALL):
                    self.assertEqual(list(self.home.glob("profiles/*/skills/*")), [])
                else:
                    self.assert_new_skills()
                self.assert_record_after(args)
                self.assertEqual(self.remains(), [])

    def test_a_skill_that_the_new_version_does_not_have(self):
        mirror = self.installed(PM, "repo-mirror")
        self.source(("project-review repo-mirror ;;", "project-review ;;"))
        self.keep_home()
        for args in (self.UPDATE, self.ALL):
            for changed in (True, False):
                with self.subTest(args=args, changed=changed):
                    self.restore_home()
                    before = self.add_note(mirror) if changed else None
                    out = self.ok(*args)
                    self.assertIn("if-pm: remove skill repo-mirror", out.splitlines())
                    self.assertFalse(mirror.exists())
                    self.assertEqual(self.open_lines(out), [self.open_changed(PM, "repo-mirror")] if changed else [])
                    self.assertEqual(self.all_replaced(),
                                     ["if-pm/replaced-skills/repo-mirror-" + self.STAMP] if changed else [])
                    if changed:
                        self.assertEqual(snapshot(self.replaced(PM, "repo-mirror-" + self.STAMP)), before)
                    self.assertEqual(self.record(), self.finished(self.sha, skills=dict(ROLE_SKILLS, **{PM: PM_SKILLS[:-1]})))

    def test_an_unchanged_skill_goes_without_a_line_also_after_a_script_ran(self):
        for role, names in ROLE_SKILLS.items():
            for name in names:
                cache = self.installed(role, name) / "scripts" / "__pycache__"
                cache.mkdir(parents=True)
                (cache / "cards.cpython-311.pyc").write_bytes(b"made by python")
                (cache.parent / "old.pyc").write_bytes(b"made by python")
        before = snapshot(self.worker)
        for option in ("--update", "--all"):
            self.assertIn("if-worker: skill issue-flow-worker unchanged", self.ok(option).splitlines())
            self.assertEqual(snapshot(self.worker), before)
        self.new_version()
        self.keep_home()
        for args in self.RUNS:
            with self.subTest(args=args):
                self.restore_home()
                self.assertEqual(self.lines_of(self.ok(*args)), [])
                self.assertEqual(list(self.home.glob("profiles/*/replaced-skills")), [])
                self.assert_record_after(args)

    def test_a_change_that_the_new_version_makes_too_moves_nothing(self):
        self.new_version("skills/issue-flow-worker/SKILL.md")
        (self.worker / "SKILL.md").write_bytes(self.source_skill("issue-flow-worker")["SKILL.md"][1])
        self.keep_home()
        for args in self.RUNS:
            with self.subTest(args=args):
                self.restore_home()
                out = self.ok(*args)
                self.assertEqual((self.lines_of(out), self.all_replaced()), ([], []))
                if args == self.OLDER:      # it changes nothing, so the older commit stays
                    self.assertEqual(self.record(), self.finished(self.first))
                else:
                    self.assert_record_after(args)

    def test_a_mode_a_link_and_a_pipe_are_changes_too(self):
        outside = self.tmp / "outside"
        outside.mkdir()
        (outside / "SKILL.md").write_text(self.NOTE)
        self.new_version()
        self.keep_home()

        def whole_link():
            shutil.rmtree(self.worker)
            self.worker.symlink_to(outside)

        for name, change in (("mode", lambda: (self.worker / "SKILL.md").chmod(0o755)),
                             ("link", lambda: (self.worker / "more").symlink_to(outside)),
                             ("pipe", lambda: os.mkfifo(self.worker / "pipe")),
                             ("whole folder", whole_link)):
            with self.subTest(name):
                self.restore_home()
                change()
                self.assertEqual(self.open_lines(self.ok("--update")), [self.open_changed("if-worker", "issue-flow-worker")])
                moved = self.replaced("if-worker", "issue-flow-worker-" + self.STAMP)
                self.assertEqual({"mode": (moved / "SKILL.md").stat().st_mode & 0o777 == 0o755,
                                  "link": (moved / "more").is_symlink(), "pipe": (moved / "pipe").is_fifo(),
                                  "whole folder": moved.is_symlink()}[name], True)
                self.assertEqual([p.name for p in outside.iterdir()], ["SKILL.md"])
                self.assertEqual(self.files_of(self.worker), self.source_skill("issue-flow-worker"))

    def test_without_checksums_each_folder_that_differs_is_moved_and_one_line_stands_for_all(self):
        before = self.add_note()
        old = json.loads(self.applied.read_text())
        del old["skillSums"]
        self.new_version()
        self.keep_home()
        every = sorted("%s/replaced-skills/%s-%s" % (role, name, self.STAMP) for role, names in ROLE_SKILLS.items() for name in names)
        for text in (json.dumps(old), None):
            for args in self.RUNS:
                with self.subTest(record=text is not None, args=args):
                    self.restore_home()
                    self.applied.unlink()
                    if text:
                        self.applied.write_text(text)
                    self.assertEqual(self.lines_of(self.ok(*args, "--dry-run")), [self.not_known()])
                    self.assertEqual(self.all_replaced(), [])
                    self.assertEqual(self.lines_of(self.ok(*args)), [self.not_known()])
                    self.assertEqual(self.all_replaced(), every)
                    self.assertEqual(snapshot(self.replaced("if-worker", "issue-flow-worker-" + self.STAMP)), before)
        self.restore_home()
        self.applied.write_text(json.dumps(old))
        self.ok("--update")
        self.new_version()
        self.assertEqual(self.lines_of(self.ok("--update")), [])
        self.assertEqual(self.all_replaced(), every)
        self.assertEqual(self.record(), self.finished(self.sha))

    def test_no_run_touches_what_is_in_replaced_skills(self):
        first = self.add_note()
        self.new_version()
        self.ok("--update")
        mine = self.replaced("if-worker", "mine.txt")
        mine.write_text("mine\n")
        second = self.add_note()
        self.new_version()
        self.assertEqual(self.open_lines(self.ok("--update")), [self.open_changed("if-worker", "issue-flow-worker", "-2")])
        names = ["issue-flow-worker-" + self.STAMP, "issue-flow-worker-%s-2" % self.STAMP]
        self.assertEqual([snapshot(self.replaced("if-worker", name)) for name in names], [first, second])
        kept = snapshot(mine.parent)
        self.assertEqual(sorted(p.name for p in mine.parent.iterdir()), sorted(names + ["mine.txt"]))
        for args in (self.UPDATE, self.ALL, self.OLDER, ("--dashboard-plugin",), ("--dashboard-plugin", "--uninstall"),
                     self.UNINSTALL, self.ALL, self.ALL_UNINSTALL):
            with self.subTest(args=args):
                if args in (self.UPDATE, self.ALL, self.OLDER):
                    self.new_version()
                self.ok(*args)
                self.assertEqual(snapshot(mine.parent), kept)

    def test_a_change_between_the_checksum_and_the_rename_is_kept(self):
        self.new_version()
        (self.tmp / "bin").mkdir()
        self.executable("bin/mv", "#!/bin/sh\nif [ \"$2\" = '%s' ] && [ ! -e '%s/late' ]; then touch '%s/late'; echo '%s' > \"$2/late.md\"; fi\n"
                                  "exec %s \"$@\"\n" % (self.worker, self.tmp, self.tmp, self.NOTE, shutil.which("mv")))
        self.keep_home()
        for args in self.RUNS:
            with self.subTest(args=args):
                self.restore_home()
                (self.tmp / "late").unlink(missing_ok=True)
                out = self.ok(*args, env={"PATH": "%s:%s" % (self.tmp / "bin", self.env["PATH"])})
                text = self.open_changed if args in (self.UPDATE, self.ALL) else self.changed
                self.assertEqual(self.lines_of(out), [text("if-worker", "issue-flow-worker")])
                self.assertEqual(self.all_replaced(), ["if-worker/replaced-skills/issue-flow-worker-" + self.STAMP])
                self.assertEqual((self.replaced("if-worker", "issue-flow-worker-" + self.STAMP) / "late.md").read_text(),
                                 self.NOTE + "\n")
                self.assert_record_after(args)
                self.assertEqual(self.remains(), [])

    def test_a_folder_made_after_an_uninstall_without_the_tracked_plugin_is_kept(self):
        self.keep_home()
        for args, line in ((self.UNINSTALL, self.changed("if-worker", "issue-flow-worker")),
                           (self.ALL_UNINSTALL, self.not_known())):
            with self.subTest(args=args):
                self.restore_home()
                self.ok(*args)
                self.assertFalse(self.worker.exists())
                self.worker.mkdir()
                before = self.add_note()
                self.assertEqual(self.lines_of(self.ok("--uninstall")), [line])
                self.assertEqual(self.all_replaced(), ["if-worker/replaced-skills/issue-flow-worker-" + self.STAMP])
                self.assertEqual(snapshot(self.replaced("if-worker", "issue-flow-worker-" + self.STAMP)), before)


@unittest.skipIf(os.geteuid() == 0, "root can write everywhere, so no right is ever missing")
class SkillFolderThatCannotBeMoved(ChangedSkillBase):
    """Contract 12.90. A folder without the right to write cannot be renamed into another folder."""

    def setUp(self):
        super().setUp()
        self.locked = []
        self.addCleanup(self.unlock)

    def lock(self, *folders):
        for folder in folders:
            folder.chmod(0o555)
            self.locked.append(folder)

    def unlock(self):
        for folder in self.locked:
            if folder.exists():
                folder.chmod(0o755)
        self.locked = []

    def assert_stopped(self, args, *folders):
        """The run ends before its first write, with one line for each folder."""
        before = content(self.home)
        r = self.run_install(*args)
        lines = "".join("the skill folder %s cannot be moved: the right to write is missing; run: chmod u+w %s. "
                        "Nothing was changed.\n" % (folder, folder) for folder in folders)
        self.assertEqual((r.returncode, r.stdout, r.stderr), (1, "", lines))
        self.assertEqual(content(self.home), before)
        self.assertEqual(self.remains(), [])

    def test_each_run_and_its_dry_run_stop_before_the_first_write(self):
        self.new_version()
        for changed in (False, True):
            if changed:
                self.add_note()
            self.lock(self.worker)
            for args in self.RUNS:
                with self.subTest(args=args, changed=changed):
                    self.assert_stopped(args, self.worker)
                    self.assert_stopped((*args, "--dry-run"), self.worker)
            self.unlock()

    def test_the_command_of_the_line_is_enough(self):
        before = self.add_note()
        self.new_version()
        self.lock(self.worker)
        self.assert_stopped(self.UPDATE, self.worker)
        self.worker.chmod(self.worker.stat().st_mode | 0o200)
        self.assertEqual(self.open_lines(self.ok("--update")), [self.open_changed("if-worker", "issue-flow-worker")])
        self.assertEqual({rel: row[:3] for rel, row in snapshot(self.replaced("if-worker", "issue-flow-worker-" + self.STAMP)).items()},
                         {rel: row[:3] for rel, row in before.items()})
        self.assert_new_skills()
        self.assertEqual(self.record(), self.finished(self.sha))

    def test_the_file_of_the_option_before_write_does_not_run(self):
        self.new_version()
        self.lock(self.worker)
        look = self.executable("look", "#!/bin/sh\ntouch %s\n" % (self.tmp / "looked"))
        self.assert_stopped(("--update", "--before-write", str(look)), self.worker)
        self.assertFalse((self.tmp / "looked").exists())

    def test_each_folder_and_the_folder_above_have_a_line_in_the_order_of_the_roles(self):
        mirror, scribe = self.installed(PM, "repo-mirror"), self.installed("if-scribe")
        self.source(("project-review repo-mirror ;;", "project-review ;;"))      # repo-mirror is a skill that is gone
        self.new_version()
        self.lock(mirror, self.worker, self.worker.parent, scribe.parent)
        for args in (self.UPDATE, self.ALL, self.UNINSTALL, self.ALL_UNINSTALL):
            with self.subTest(args=args):
                self.assert_stopped(args, mirror, self.worker.parent, self.worker, scribe.parent)
        # An older run removes no skill that is gone.
        self.assert_stopped(self.OLDER, self.worker.parent, self.worker, scribe.parent)

    def test_a_folder_that_stays_at_its_place_has_no_line(self):
        """Equal to this version, one of another program, and one of the operator that --update keeps."""
        other = self.profile("if-worker") / "skills" / "other"
        other.mkdir()
        record = self.record()
        skills = dict(record["skills"], **{PM: PM_SKILLS[:-1]})
        sums = dict(record["skillSums"], **{PM: {k: v for k, v in record["skillSums"][PM].items() if k != "repo-mirror"}})
        self.change_record(skills=skills, skillSums=sums)
        mine = self.installed(PM, "repo-mirror")
        (mine / "SKILL.md").write_text("mine\n")
        self.lock(self.worker, other, mine)
        self.assertEqual(self.open_lines(self.ok("--update")),
                         ["OPEN: the skill repo-mirror of if-pm is not from issue-flow and stays; "
                          "this version has a skill with the same name"])
        self.assert_stopped(self.ALL, mine)
        self.assert_stopped(self.UNINSTALL, self.worker)

    def test_a_link_can_be_moved_also_when_its_target_cannot(self):
        target = self.tmp / "target"
        self.worker.rename(target)
        self.worker.symlink_to(target)
        self.lock(target)
        self.assertEqual(self.open_lines(self.ok("--update")), [self.open_changed("if-worker", "issue-flow-worker")])


class FailedWithAChangedSkill(ChangedSkillBase):
    """Contract 12.90. A run that fails after it moved a changed skill names the folder before it ends."""

    def setUp(self):
        super().setUp()
        self.before = self.add_note()

    def assert_named(self, r, line):
        self.assertEqual(r.returncode, 1, r.stderr)
        self.assertEqual(self.lines_of(r.stdout), [line])
        self.assertEqual(self.open_lines(r.stdout), [line])
        self.assertEqual(snapshot(self.replaced("if-worker", "issue-flow-worker-" + self.STAMP)), self.before)

    def test_a_failed_call_of_hermes(self):
        self.new_version()
        self.assertEqual(self.lines_of(self.stopped_halfway()), [self.open_changed("if-worker", "issue-flow-worker")])
        self.assertEqual(self.lines_of(self.ok("--update")), [])

    def test_a_command_that_fails_before_the_lines_are_printed(self):
        """if-checker comes after if-worker. Its guard is new, and the place of the guard is a folder."""
        guard = self.profile("if-checker") / "hooks" / "readonly-guard.py"
        guard.unlink()
        (guard / "x").mkdir(parents=True)
        self.new_version()
        self.keep_home()
        record = json.loads(self.applied.read_text())
        for args in (self.UPDATE, self.ALL):
            for known in (True, False):
                with self.subTest(args=args, known=known):
                    self.restore_home()
                    if not known:
                        self.applied.write_text(json.dumps({k: v for k, v in record.items() if k != "skillSums"}))
                    self.assert_named(self.run_install(*args),
                                      self.open_changed("if-worker", "issue-flow-worker") if known else self.not_known())

    def test_a_folder_that_was_not_moved_is_not_named(self):
        self.new_version()
        (self.tmp / "bin").mkdir()
        self.executable("bin/mv", "#!/bin/sh\n[ \"$2\" != '%s' ] || exit 1\nexec %s \"$@\"\n" % (self.worker, shutil.which("mv")))
        r = self.run_install("--update", env={"PATH": "%s:%s" % (self.tmp / "bin", self.env["PATH"])})
        self.assertEqual((r.returncode, self.lines_of(r.stdout)), (1, []))
        self.assertEqual(snapshot(self.worker), self.before)


class ReplacedSkillOfTheOperator(OperatorSkillBase):
    """Contract 12.82. The folder of the operator has its own line, also in a record without checksums."""

    def test_all_and_the_older_run_keep_the_folder(self):
        record = json.loads(self.applied.read_text())
        for sums in (True, False):
            for args, line in ((("--all",), self.open_changed(PM, "new-skill")), ((), self.changed(PM, "new-skill"))):
                with self.subTest(sums=sums, args=args):
                    shutil.rmtree(self.profile(PM) / "replaced-skills", ignore_errors=True)
                    shutil.rmtree(self.mine)
                    self.mine.mkdir()
                    (self.mine / "SKILL.md").write_text("mine\n")
                    before = snapshot(self.mine)
                    self.applied.write_text(json.dumps({k: v for k, v in record.items() if sums or k != "skillSums"}))
                    out = self.ok(*args)
                    self.assertEqual([l for l in out.splitlines() if "the old folder" in l], [line])
                    self.assertEqual(self.all_replaced(), ["if-pm/replaced-skills/new-skill-" + self.STAMP])
                    self.assertEqual(snapshot(self.replaced(PM, "new-skill-" + self.STAMP)), before)
                    self.assertEqual(self.record(), self.finished(self.sha if args else None, skills=self.MORE))


# Stands in for each command that changes a file. A point is the moment before the first rename to replaced-skills/, and
# the moment after each later command. At the point KILL_AT the parent gets the signal. A command of hermes is not counted.
KILLER = '''#!/bin/sh
name=${0##*/}
n=$(cat "$KILL_DIR/count")
grep -qa install.sh "/proc/$PPID/cmdline" || exec "$KILL_REAL/$name" "$@"
if [ "$n" = 0 ]; then
  case "$name $*" in "mv "*/replaced-skills/*) n=1 ;; *) exec "$KILL_REAL/$name" "$@" ;; esac
  if [ "$KILL_AT" = 1 ]; then echo 1 > "$KILL_DIR/count"; kill -"$KILL_SIGNAL" $PPID; exit 1; fi
fi
"$KILL_REAL/$name" "$@"
code=$?
n=$((n + 1))
echo $n > "$KILL_DIR/count"
if [ "$n" = "$KILL_AT" ]; then kill -"$KILL_SIGNAL" $PPID; fi
exit $code
'''


class KilledWithAChangedSkill(ChangedSkillBase):
    """The run is killed at each step from the first rename of the changed skill on. This class has --update."""

    ARGS = ChangedSkillBase.UPDATE

    def setUp(self):
        super().setUp()
        self.bin = self.tmp / "bin"
        self.bin.mkdir()
        for name in ("mv", "cp", "rm", "mkdir", "rmdir", "chmod"):
            self.executable("bin/" + name, KILLER)
        self.before = self.add_note()
        # The skills before and after the changed one are replaced too, and nobody changed them.
        self.new_version("skills/repo-mirror/SKILL.md", "skills/issue-flow-worker/SKILL.md", "skills/issue-flow-scribe/SKILL.md")
        self.keep_home()

    def stopped_at(self, point, number=signal.SIGKILL):
        self.restore_home()
        (self.bin / "count").write_text("0")
        return self.run_install(*self.ARGS, env={
            "PATH": "%s:%s" % (self.bin, self.env["PATH"]), "KILL_DIR": str(self.bin), "KILL_AT": str(point),
            "KILL_SIGNAL": str(int(number)), "KILL_REAL": str(Path(shutil.which("mv")).parent)})

    def places(self):
        """Each folder in the home with the text of the operator."""
        return [p.parent.parent for p in self.home.rglob("notes.md") if p.read_text() == self.NOTE + "\n"]

    def test_the_text_is_at_one_place_and_the_next_run_ends_well(self):
        point = 1
        while True:
            r = self.stopped_at(point)
            if r.returncode == 0:
                break
            with self.subTest(point=point):
                self.assertEqual(r.returncode, -signal.SIGKILL, r.stderr)
                (place,) = self.places()
                self.assertEqual(snapshot(place), self.before)
                self.ok(*self.ARGS)
                self.assertEqual(self.places(), [self.replaced("if-worker", "issue-flow-worker-" + self.STAMP)])
                self.assertEqual(snapshot(self.places()[0]), self.before)
                self.assertEqual(self.all_replaced(), ["if-worker/replaced-skills/issue-flow-worker-" + self.STAMP])
                self.assert_record_after(self.ARGS)
                self.assertEqual(self.remains(), [])
                if "--uninstall" in self.ARGS:
                    self.assertEqual(list(self.home.glob("profiles/*/skills/*")), [])
                else:
                    self.assert_new_skills()
            point += 1
        self.assertGreater(point, 8)


class KilledWithAChangedSkillAll(KilledWithAChangedSkill):
    ARGS = ChangedSkillBase.ALL


class KilledWithAChangedSkillOlderRun(KilledWithAChangedSkill):
    ARGS = ChangedSkillBase.OLDER


class KilledWithAChangedSkillUninstall(KilledWithAChangedSkill):
    ARGS = ChangedSkillBase.UNINSTALL


class KilledWithAChangedSkillAllUninstall(KilledWithAChangedSkill):
    ARGS = ChangedSkillBase.ALL_UNINSTALL


class LeftBuildFolders(ChangedSkillBase):
    """Contract 12.82. The next run looks at each skill in the build folder of a killed one."""

    def setUp(self):
        super().setUp()
        self.dead = self.home / ".issue-flow-install.dead"

    def leave(self, rel, note=True, source=None, build=None):
        """A copy of an installed skill at a place in a build folder."""
        folder = (build or self.dead) / rel
        folder.parent.mkdir(parents=True, exist_ok=True)
        shutil.copytree(source or self.worker, folder)
        return self.add_note(folder) if note else None

    def test_a_changed_skill_is_moved_and_a_recorded_one_is_deleted(self):
        worker = self.leave("old/if-worker/issue-flow-worker")
        self.leave("old/if-scribe/issue-flow-scribe", note=False, source=self.installed("if-scribe"))
        shutil.rmtree(self.worker)
        self.keep_home()
        for args in self.RUNS + (("--dashboard-plugin",), ("--dashboard-plugin", "--uninstall")):
            with self.subTest(args=args):
                self.restore_home()
                before = snapshot(self.home)
                self.ok(*args, "--dry-run")
                self.assertEqual(snapshot(self.home), before)
                text = self.open_changed if args in (self.UPDATE, self.ALL) else self.changed
                self.assertEqual(self.lines_of(self.ok(*args)), [text("if-worker", "issue-flow-worker")])
                self.assertEqual(self.all_replaced(), ["if-worker/replaced-skills/issue-flow-worker-" + self.STAMP])
                self.assertEqual(snapshot(self.replaced("if-worker", "issue-flow-worker-" + self.STAMP)), worker)
                self.assertEqual(self.remains(), [])

    def test_the_names_of_the_older_versions(self):
        first = self.leave("old.3")
        self.leave("gone.4", note=False, source=self.installed("if-scribe"))
        self.leave("old.5", note=False, source=self.plugin)
        second = self.leave("old.1", source=self.installed("if-checker"),
                            build=self.profile("if-checker") / ".issue-flow-install.dead")
        self.assertEqual(self.open_lines(self.ok("--update")),
                         [self.open_changed("if-worker", "issue-flow-worker"), self.open_changed("if-checker", "issue-flow-checker")])
        self.assertEqual(snapshot(self.replaced("if-worker", "issue-flow-worker-" + self.STAMP)), first)
        self.assertEqual(snapshot(self.replaced("if-checker", "issue-flow-checker-" + self.STAMP)), second)
        self.assertEqual(len(self.all_replaced()), 2)
        self.assertEqual(self.remains(), [])

    def test_a_skill_without_a_known_place_stays_in_the_build_folder(self):
        self.leave("old/if-away/some-skill")
        nameless = self.home / ".issue-flow-install.nameless"
        self.leave("old.1", build=nameless)
        (nameless / "old.1" / "SKILL.md").write_text("no name\n")
        before = [snapshot(folder) for folder in (self.dead / "old", nameless)]
        for args in (self.UPDATE, self.UNINSTALL):
            self.assertEqual(self.lines_of(self.ok(*args)), [])
            self.assertEqual([snapshot(folder) for folder in (self.dead / "old", nameless)], before)
            self.assertFalse(self.profile("if-away").exists())
        self.assertEqual(self.all_replaced(), [])

    def test_an_update_that_stops_moves_nothing(self):
        self.leave("old/if-worker/issue-flow-worker")
        before = content(self.home)
        no = self.executable("no", "#!/bin/sh\nexit 1\n")
        r = self.run_install("--update", "--before-write", str(no))
        self.assertEqual((r.returncode, r.stdout, r.stderr), (3, "", self.STOPPED + "%s ended with exit 1\n" % no))
        self.assertEqual(content(self.home), before)


class EndedWithAChangedSkill(KilledWithAChangedSkill):
    """Another signal lets the run put the folder back."""

    def test_the_text_is_at_one_place_and_the_next_run_ends_well(self):
        r = self.stopped_at(2, signal.SIGTERM)
        self.assertEqual(r.returncode, -signal.SIGTERM, r.stderr)
        self.assertEqual(self.places(), [self.worker])
        self.assertEqual(snapshot(self.worker), self.before)
        self.assertEqual((self.all_replaced(), self.remains()), ([], []))
        self.assertEqual(self.lines_of(r.stdout), [])       # no line names a folder that is not there


class ChannelsPluginBase(RecordBase):
    """Contract 12.85: plugins/issue-flow-channels/ in the PM profile. The operator enables it, and install.sh does not."""

    NOT_ENABLED = ("the plugin issue-flow-channels of if-pm is not enabled, so a mention starts no thread and no chat is "
                   "filed; run: hermes -p if-pm plugins enable issue-flow-channels")
    REMOVE = "if-pm: remove plugin issue-flow-channels"
    IN_THE_LIST = ("issue-flow-channels stays in the list plugins.enabled of if-pm. It does nothing without its folder. "
                   "A later install finds the plugin enabled.")
    RUNS = (("--all",), ("--update",), ())
    # The lists `enabled` and `disabled`, and whether the plugin is enabled. None: nobody can say it.
    STATES = (({}, False), ({"enabled": ["other"], "disabled": ["other"]}, False),
              ({"enabled": ["other", CHANNELS]}, True), ({"disabled": [CHANNELS]}, False),
              ({"enabled": [CHANNELS], "disabled": [CHANNELS]}, False), ({"enabled": "no list"}, None))

    def setUp(self):
        super().setUp()
        self.src = self.repo / "plugins" / CHANNELS
        self.channels = self.profile(PM) / "plugins" / CHANNELS

    def lines_of(self, out):
        """The lines of the output on this plugin."""
        return [l for l in out.splitlines() if CHANNELS in l]

    def config(self):
        return (self.profile(PM) / "config.yaml").read_bytes()

    def change_python(self):
        self.edit("plugins/issue-flow-channels/__init__.py", "\n# changed\n")
        self.sha = self.commit()


class ChannelsPluginFolder(ChannelsPluginBase):
    """The folder and the line of each run."""

    def test_each_run_places_the_folder_and_names_what_it_did(self):
        for args in self.RUNS:
            with self.subTest(args=args):
                shutil.rmtree(self.channels)
                config = self.config()
                dry = "[dry-run] if-pm: installed plugin issue-flow-channels -> %s" % self.channels
                self.assertEqual(self.lines_of(self.ok(*args, "--dry-run")), [dry])
                self.assertFalse(self.channels.exists())
                out = self.ok(*args)
                self.assertEqual(self.lines_of(out), ["if-pm: installed plugin issue-flow-channels -> %s" % self.channels])
                lines = out.splitlines()
                self.assertEqual(lines[lines.index(self.lines_of(out)[0]) - 1], "if-pm: skill repo-mirror unchanged")
                self.assertEqual(content(self.channels), content(self.src))
                (self.channels / "__pycache__").mkdir()
                (self.channels / "__pycache__" / "x.pyc").write_bytes(b"x")
                before = snapshot(self.home)
                self.assertEqual(self.lines_of(self.ok(*args)), ["if-pm: plugin issue-flow-channels unchanged"])
                after = snapshot(self.home)
                before.pop("issue-flow/applied.json"), after.pop("issue-flow/applied.json")
                self.assertEqual(after, before)
                path = self.src / "plugin.yaml"
                path.write_text(re.sub(r"(?m)^version:.*$", 'version: "99.%d"' % len(args), path.read_text()))
                self.commit()
                (self.channels / "stray.txt").write_text("x")
                self.assertEqual(self.lines_of(self.ok(*args)), ["if-pm: replaced plugin issue-flow-channels -> %s" % self.channels])
                self.assertEqual(content(self.channels), content(self.src))
                self.assertEqual(self.config(), config)
                self.git("reset", "-q", "--hard", self.first)
                self.ok("--all")

    def test_a_link_at_its_place_is_replaced_and_its_target_stays(self):
        mine = self.tmp / "mine"
        self.channels.rename(mine)
        self.channels.symlink_to(mine)
        before = snapshot(mine)
        self.assertEqual(self.lines_of(self.ok("--update")), ["if-pm: replaced plugin issue-flow-channels -> %s" % self.channels])
        self.assertFalse(self.channels.is_symlink())
        self.assertEqual(snapshot(mine), before)

    def test_the_dashboard_run_leaves_it_as_it_is(self):
        self.set_plugins()
        (self.channels / "plugin.yaml").write_text("mine\n")
        before = snapshot(self.profile(PM))
        for args in (("--dashboard-plugin",), ("--dashboard-plugin", "--uninstall")):
            self.assertEqual(self.lines_of(self.ok(*args)), [])
            self.assertEqual(snapshot(self.profile(PM)), before)

    def test_a_missing_source_stops_the_run(self):
        (self.src / "plugin.yaml").unlink()
        before = content(self.home)
        for args in (("--all",), ()):
            r = self.run_install(*args)
            self.assertEqual((r.returncode, r.stdout, r.stderr), (1, "", "install.sh: missing %s\n" % (self.src / "plugin.yaml")))
        self.assertEqual(content(self.home), before)


class ChannelsPluginEnabled(ChannelsPluginBase):
    """Enabled, disabled by the operator, or neither."""

    def test_a_plugin_that_is_not_enabled_has_a_line_and_one_that_the_operator_disabled_has_none(self):
        for number, (lists, _) in enumerate(self.STATES):
            self.set_plugins(**lists)
            config, told = self.config(), number < 2
            for args in self.RUNS + ((("--update", "--dry-run"),) if told else ()):
                with self.subTest(lists=lists, args=args):
                    out = self.ok(*args)
                    line = ("OPEN: " if args else "ACTION NEEDED: ") + self.NOT_ENABLED
                    self.assertEqual([l for l in out.splitlines() if "not enabled, so" in l], [line] if told else [])
                    self.assertEqual(self.open_lines(out), [line] if told and args else [])
                    if told:
                        self.assertEqual(out.splitlines()[-2 if args else -1], line)
                    self.assertEqual(self.config(), config)

    def test_a_new_profile_has_the_plugin_and_the_line(self):
        for args in (("--all", "--create-profiles"), ("--create-profiles",)):
            with self.subTest(args=args):
                shutil.rmtree(self.home)
                self.home.mkdir()
                self.assertNotIn(self.NOT_ENABLED, self.ok(*args, "--dry-run"))
                self.assertEqual(list(self.home.rglob("*")), [])
                self.assertIn(self.NOT_ENABLED, self.ok(*args))
                self.assertEqual(content(self.channels), content(self.src))


class ChannelsPluginRestart(ChannelsPluginBase):
    """Changed Python of the plugin counts only when the plugin is enabled."""

    def test_changed_python_needs_a_restart_only_when_the_plugin_is_enabled(self):
        """projects.py looks at the same lists, and it has the same answer (contract 12.83)."""
        spec = importlib.util.spec_from_file_location("projects_of_the_installer", ROOT / "scripts" / "projects.py")
        projects = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(projects)
        for lists, enabled in self.STATES:
            with self.subTest(lists=lists):
                self.set_plugins(**lists)
                with mock.patch.dict(os.environ, self.env, clear=True):
                    self.assertIs(projects.channels_plugin_enabled(self.home, {"pmProfile": PM}), enabled is True)
                self.change_python()
                # Nobody can say it: the run asks for the restart, because the old code can be at work.
                self.assertEqual(self.last_line("--update"), self.installed_line(None if enabled is False else self.RESTART))
                self.assertEqual(self.last_line("--update"), self.installed_line())

    def test_the_manifest_alone_needs_no_restart(self):
        path = self.src / "plugin.yaml"
        path.write_text(re.sub(r"(?m)^version:.*$", 'version: "99.0"', path.read_text()))
        self.sha = self.commit()
        out = self.ok("--update")
        self.assertEqual(out.splitlines()[-1], self.installed_line())
        self.assertEqual(self.lines_of(out), ["if-pm: replaced plugin issue-flow-channels -> %s" % self.channels])

    def test_a_folder_that_was_not_there_needs_a_restart_when_the_plugin_is_enabled(self):
        for lists, restart in (({"enabled": [CHANNELS]}, self.RESTART), ({}, None), ({"enabled": "no list"}, None)):
            with self.subTest(lists=lists):
                self.set_plugins(**lists)
                shutil.rmtree(self.channels)
                self.assertEqual(self.last_line("--all"), self.installed_line(restart))

    def test_the_next_run_after_a_failed_one_asks_for_the_restart(self):
        self.change_python()
        (self.profile(PM) / "fake-tools").unlink()
        r = self.run_install("--update", env={"FAKE_TOOLS_FAIL": "1"})
        self.assertEqual((r.returncode, r.stderr.splitlines()[-1]),
                         (1, "install.sh: the files are in place, but a call of hermes failed. Run it again. " + self.RESTART[:-1]))
        self.assertEqual(self.last_line("--update"), self.installed_line(self.RESTART))


class ChannelsPluginUninstall(ChannelsPluginBase):
    """Both uninstalls of the roles."""

    def test_both_uninstalls_remove_the_folder_and_nothing_beside_it(self):
        mine = self.channels.parent / "mine"
        mine.mkdir()
        (mine / "plugin.yaml").write_text("name: mine\n")
        kept = snapshot(mine)
        for args in (("--uninstall",), ("--all", "--uninstall")):
            for lists, enabled in (self.STATES[0], *self.STATES[2:5]):
                with self.subTest(args=args, lists=lists):
                    self.ok("--all")
                    self.set_plugins(**lists)
                    more, before = [self.IN_THE_LIST] if enabled else [], snapshot(self.home)
                    self.assertEqual(self.lines_of(self.ok(*args, "--dry-run")), ["[dry-run] " + self.REMOVE] + more)
                    self.assertEqual(snapshot(self.home), before)
                    out = self.ok(*args)
                    self.assertEqual(self.lines_of(out), [self.REMOVE] + more)
                    at = out.splitlines().index(self.REMOVE)
                    self.assertEqual(out.splitlines()[at:at + 1 + len(more)], [self.REMOVE] + more)
                    self.assertEqual([p.name for p in self.channels.parent.iterdir()], ["mine"])
                    self.assertEqual(snapshot(mine), kept)
                    self.assertEqual([l for l in self.config().decode().splitlines() if l.startswith("plugins.")],
                                     ["plugins.%s: %s" % (key, json.dumps(names)) for key, names in lists.items()])
                    self.assertEqual(self.lines_of(self.ok(*args)), [])


if __name__ == "__main__":
    unittest.main()
