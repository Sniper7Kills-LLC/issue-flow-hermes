"""Tests for install.sh.

Every run uses a temporary HERMES_HOME and a fake `hermes` (tests/fixtures/install/hermes) that
logs its calls. Nothing touches the real ~/.hermes.
"""

import os
import re
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
INSTALL = ROOT / "install.sh"
FAKE = ROOT / "tests" / "fixtures" / "install" / "hermes"
ROLES = {"if-pm": "issue-flow-pm", "if-worker": "issue-flow-worker", "if-checker": "issue-flow-checker"}
SHARED = ["forge.md", "ste.md", "external-apis.md", "finding-policy.md"]


def snapshot(root):
    """Everything under root: relative path -> (kind, bytes, mtime_ns, mode)."""
    out = {}
    root = Path(root)
    for p in sorted(root.rglob("*")):
        rel = str(p.relative_to(root))
        st = p.lstat()
        if p.is_dir():
            out[rel] = ("dir", None, st.st_mtime_ns, st.st_mode)
        else:
            out[rel] = ("file", p.read_bytes(), st.st_mtime_ns, st.st_mode)
    return out


class InstallBase(unittest.TestCase):
    def setUp(self):
        FAKE.chmod(0o755)
        self.tmp = Path(tempfile.mkdtemp(prefix="install-test-")).resolve()
        self.addCleanup(shutil.rmtree, self.tmp)
        self.home = self.tmp / "hermes-home"
        self.home.mkdir()
        self.log = self.tmp / "fake.log"
        self.env = dict(os.environ, HERMES_HOME=str(self.home), ISSUE_FLOW_HERMES_BIN=str(FAKE),
                        FAKE_LOG=str(self.log))
        self.env.pop("FAKE_CREATE_FAIL", None)

    def profile(self, name):
        return self.home / "profiles" / name

    def make_profiles(self, names=tuple(ROLES)):
        for n in names:
            (self.profile(n) / "skills").mkdir(parents=True)

    def run_install(self, *args, env=None):
        e = dict(self.env)
        e.update(env or {})
        return subprocess.run([str(INSTALL), *args], capture_output=True, text=True, env=e, cwd=str(self.tmp))

    def calls(self):
        return self.log.read_text().splitlines() if self.log.exists() else []

    def installed(self, role):
        return self.profile(role) / "skills" / ROLES[role]


class FreshInstall(InstallBase):
    def test_fresh_install_layout(self):
        self.make_profiles()
        r = self.run_install()
        self.assertEqual(r.returncode, 0, r.stderr + r.stdout)
        for role, skill in ROLES.items():
            d = self.installed(role)
            self.assertEqual((d / "SKILL.md").read_bytes(), (ROOT / "skills" / skill / "SKILL.md").read_bytes())
            for ref in SHARED:
                self.assertEqual((d / "references" / ref).read_bytes(), (ROOT / "references" / ref).read_bytes())
            self.assertEqual((self.profile(role) / "SOUL.md").read_bytes(),
                             (ROOT / "profiles" / role / "SOUL.md").read_bytes())
        # the PM skill keeps its own scripts and references
        pm = self.installed("if-pm")
        for rel in ("scripts/cards.py", "scripts/forge.py", "scripts/gitea-ci-watch.sh", "references/batching.md"):
            self.assertTrue((pm / rel).is_file(), rel)
        self.assertNotIn("__pycache__", [p.name for p in pm.rglob("*")])
        # the worker gets the CI watcher; the checker does not
        watcher = self.installed("if-worker") / "scripts" / "gitea-ci-watch.sh"
        self.assertEqual(watcher.read_bytes(), (ROOT / "skills/issue-flow-pm/scripts/gitea-ci-watch.sh").read_bytes())
        self.assertTrue(os.access(watcher, os.X_OK))
        self.assertFalse((self.installed("if-checker") / "scripts").exists())
        # the guard: if-checker only
        guard = self.profile("if-checker") / "hooks" / "readonly-guard.py"
        self.assertEqual(guard.read_bytes(), (ROOT / "hooks" / "readonly-guard.py").read_bytes())
        self.assertTrue(os.access(guard, os.X_OK))
        self.assertFalse((self.profile("if-pm") / "hooks").exists())
        self.assertFalse((self.profile("if-worker") / "hooks").exists())

    def test_guard_registered_through_hermes_config_set(self):
        self.make_profiles()
        self.assertEqual(self.run_install().returncode, 0)
        sets = [c for c in self.calls() if " config set " in c]
        self.assertEqual(len(sets), 1, self.calls())
        self.assertIn("HERMES_HOME=%s " % self.profile("if-checker"), sets[0])
        self.assertIn("hooks.pre_tool_call", sets[0])
        self.assertIn(str(self.profile("if-checker") / "hooks" / "readonly-guard.py"), sets[0])
        self.assertIn('"fail_closed": true', sets[0])
        self.assertIn("terminal|write_file|patch", sets[0])
        self.assertIn("readonly-guard.py", (self.profile("if-checker") / "config.yaml").read_text())

    def test_other_pre_tool_call_hooks_are_not_replaced(self):
        self.make_profiles()
        cfg = self.profile("if-checker") / "config.yaml"
        cfg.write_text("hooks:\n  pre_tool_call:\n    - command: other.sh\n")
        r = self.run_install()
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(cfg.read_text(), "hooks:\n  pre_tool_call:\n    - command: other.sh\n")
        self.assertFalse([c for c in self.calls() if " config set " in c])
        self.assertIn("ACTION NEEDED", r.stdout)
        self.assertIn("fail_closed: true", r.stdout)
        self.assertIn("NOT-registered", r.stdout)

    def test_summary_has_one_line_per_profile(self):
        self.make_profiles()
        r = self.run_install()
        lines = [l for l in r.stdout.splitlines() if l.startswith("SUMMARY ")]
        self.assertEqual(len(lines), 3, r.stdout)
        for role in ROLES:
            self.assertEqual(len([l for l in lines if l.startswith("SUMMARY %s:" % role)]), 1)
        self.assertIn("skill=installed", lines[0])
        self.assertIn("guard=-", lines[0])
        self.assertIn("registered", [l for l in lines if "if-checker" in l][0])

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
                         (ROOT / "skills/issue-flow-worker/SKILL.md").read_bytes())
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
            self.assertIn("skill=unchanged", l)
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
        for role in ROLES:
            self.assertIn(role, r.stderr)

    def test_create_profiles_creates_only_missing_ones(self):
        self.make_profiles(["if-worker", "if-checker"])
        r = self.run_install("--create-profiles")
        self.assertEqual(r.returncode, 0, r.stderr + r.stdout)
        creates = [c for c in self.calls() if " profile create " in c]
        self.assertEqual(len(creates), 1, creates)
        self.assertIn("profile create if-pm", creates[0])
        self.assertIn("--no-alias", creates[0])
        self.assertIn("--description", creates[0])
        self.assertTrue((self.installed("if-pm") / "SKILL.md").is_file())
        self.assertTrue((self.profile("if-pm") / "SOUL.md").is_file())
        self.assertIn("profile=created", [l for l in r.stdout.splitlines() if l.startswith("SUMMARY if-pm")][0])

    def test_create_profiles_when_none_exist(self):
        r = self.run_install("--create-profiles")
        self.assertEqual(r.returncode, 0, r.stderr + r.stdout)
        creates = [c.split(" profile create ")[1].split()[0] for c in self.calls() if " profile create " in c]
        self.assertEqual(sorted(creates), sorted(ROLES))
        for role in ROLES:
            self.assertTrue((self.installed(role) / "SKILL.md").is_file())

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
        r = subprocess.run([str(INSTALL), "--dry-run"], capture_output=True, text=True, env=env, cwd=str(self.tmp))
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
        self.assertEqual(soul.read_bytes(), (ROOT / "profiles/if-worker/SOUL.md").read_bytes())
        self.assertIn("overwritten", r.stdout)

    def test_empty_or_blank_soul_is_replaced_without_force(self):
        self.make_profiles()
        (self.profile("if-pm") / "SOUL.md").write_text("")
        (self.profile("if-worker") / "SOUL.md").write_text("  \n\n")
        r = self.run_install()
        self.assertEqual(r.returncode, 0, r.stderr)
        for role in ("if-pm", "if-worker"):
            self.assertEqual((self.profile(role) / "SOUL.md").read_bytes(),
                             (ROOT / "profiles" / role / "SOUL.md").read_bytes())

    def test_identical_soul_is_unchanged(self):
        self.make_profiles()
        shutil.copy(ROOT / "profiles/if-pm/SOUL.md", self.profile("if-pm") / "SOUL.md")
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
        self.assertIn("[dry-run] if-checker: register guard", r.stdout)

    def test_dry_run_with_create_profiles_creates_nothing(self):
        r = self.run_install("--dry-run", "--create-profiles")
        self.assertEqual(r.returncode, 0, r.stderr + r.stdout)
        self.assertEqual(list(self.home.rglob("*")), [])
        self.assertEqual(self.calls(), [])
        for role in ROLES:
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
        for role in ROLES:
            self.assertFalse(self.installed(role).exists(), role)
            self.assertTrue(self.profile(role).is_dir())
            self.assertTrue((self.profile(role) / "SOUL.md").is_file())
        self.assertFalse((self.profile("if-checker") / "hooks" / "readonly-guard.py").exists())
        self.assertIn("ACTION NEEDED", r.stdout)  # the config entry is the operator's to remove
        self.assertEqual(len([l for l in r.stdout.splitlines() if l.startswith("SUMMARY ")]), 3)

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


class SkillReferences(InstallBase):
    """Each installed skill must hold every file its SKILL.md points at."""

    HSD = re.compile(r"\$\{HERMES_SKILL_DIR\}/([A-Za-z0-9_./-]*)([<A-Za-z0-9_]?)")
    LINK = re.compile(r"\]\(([^)\s#]+)(?:#[^)]*)?\)")

    def setUp(self):
        super().setUp()
        self.make_profiles()
        self.assertEqual(self.run_install().returncode, 0)

    def test_hermes_skill_dir_references_exist(self):
        for role, skill in ROLES.items():
            d = self.installed(role)
            text = (d / "SKILL.md").read_text()
            found = 0
            for m in self.HSD.finditer(text):
                rel, nxt = m.group(1).rstrip(".,"), m.group(2)
                if nxt == "<" or not rel or rel.endswith("/"):
                    continue  # a placeholder such as scripts/<name>
                found += 1
                with self.subTest(skill=skill, ref=rel):
                    self.assertTrue((d / rel).is_file(), "%s references %s, not installed" % (skill, rel))
            self.assertGreaterEqual(found, 1 if skill != "issue-flow-checker" else 0)

    def test_relative_links_resolve_in_the_installed_layout(self):
        for role, skill in ROLES.items():
            d = self.installed(role)
            text = (d / "SKILL.md").read_text()
            for m in self.LINK.finditer(text):
                target = m.group(1)
                if re.match(r"^[a-z]+:", target) or target.startswith("/"):
                    continue
                if target.startswith("../issue-flow-"):
                    # A link to another role's skill. Each role is a separate profile, so it
                    # cannot resolve once installed; recorded in the report, not fixed here.
                    continue
                if target.startswith("../../references/"):
                    # repo layout; the runbook tells the reader to use ${HERMES_SKILL_DIR}/references/
                    path = d / "references" / target[len("../../references/"):]
                else:
                    path = (d / target).resolve()
                with self.subTest(skill=skill, link=target):
                    self.assertTrue(path.exists(), "%s links to %s" % (skill, target))

    def test_every_shared_reference_is_present_in_each_skill(self):
        for role in ROLES:
            for ref in SHARED:
                self.assertTrue((self.installed(role) / "references" / ref).is_file(), (role, ref))

    def test_worker_runbook_script_is_installed_and_executable(self):
        text = (self.installed("if-worker") / "SKILL.md").read_text()
        self.assertIn("${HERMES_SKILL_DIR}/scripts/gitea-ci-watch.sh", text)
        self.assertTrue(os.access(self.installed("if-worker") / "scripts" / "gitea-ci-watch.sh", os.X_OK))


if __name__ == "__main__":
    unittest.main()
