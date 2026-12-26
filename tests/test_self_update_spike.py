"""Tests for spikes/self-update/run.sh: its guard (contract 12.63) and its scan step (contract 12.66).

The script calls `hermes`, and HERMES_HOME of the calling shell can be a live profile. The `hermes` of
these tests is a fake that records each call. Nothing is written below /home/hermes.
"""

import os
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
SCRIPT = ROOT / "spikes" / "self-update" / "run.sh"
LIVE = Path("/home/hermes")
MESSAGE = ("run.sh: %s would be below /home/hermes: %s. No hermes command ran. "
           "Set TMPDIR to a folder outside /home/hermes.\n")
FAKE = """#!/bin/sh
echo "fake hermes: args=$* HOME=$HOME HERMES_HOME=$HERMES_HOME BOARD=$HERMES_KANBAN_BOARD"
{ echo "$*" >> "$(dirname "$0")/calls"; } 2>/dev/null || true
[ "$1" != spike-scan ] || cat "$(dirname "$0")/scan" 2>/dev/null || true
"""


class RunGuard(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="self-update-test-")).resolve()
        self.addCleanup(shutil.rmtree, self.tmp)
        self.bin = self.tmp / "bin"
        self.bin.mkdir()
        fake = self.bin / "hermes"
        fake.write_text(FAKE, encoding="utf-8")
        fake.chmod(0o755)
        self.calls = self.bin / "calls"

    def run_script(self, tmpdir, *parts):
        env = dict(os.environ, PATH="%s:%s" % (self.bin, os.environ["PATH"]), TMPDIR=str(tmpdir),
                   HOME="/home/hermes", HERMES_HOME="/home/hermes/.hermes", HERMES_KANBAN_BOARD="live-board")
        return subprocess.run(["bash", str(SCRIPT), *parts], capture_output=True, text=True, env=env, timeout=120)

    def assert_refused(self, tmpdir, real):
        result = self.run_script(tmpdir)
        self.assertEqual((1, "", MESSAGE % ("HOME", real + "/self-update/home")),
                         (result.returncode, result.stdout, result.stderr))
        self.assertFalse(self.calls.exists(), "hermes was called")

    def test_the_fake_records_a_call(self):
        subprocess.run([str(self.bin / "hermes"), "plugins", "list"], check=True, capture_output=True)
        self.assertEqual("plugins list\n", self.calls.read_text(encoding="utf-8"))

    def test_refuses_a_folder_below_the_live_home(self):
        self.assert_refused("/home/hermes/no-such-folder", "/home/hermes/no-such-folder")

    def test_refuses_the_live_home_itself(self):
        self.assert_refused("/home/hermes", "/home/hermes")

    def test_refuses_a_link_that_leads_below_the_live_home(self):
        link = self.tmp / "link"
        link.symlink_to("/home/hermes/no-such-folder")
        self.assert_refused(link, "/home/hermes/no-such-folder")

    def outside(self):
        """A new folder outside /home/hermes. TMPDIR of a worker is below it, so the checkout holds the folder."""
        if LIVE in ROOT.parents:
            self.skipTest("the checkout is below /home/hermes")
        ignored = ROOT / ".worktrees"       # .gitignore names it, so no other test sees the folder
        ignored.mkdir(exist_ok=True)
        folder = Path(tempfile.mkdtemp(prefix="self-update-test-", dir=ignored)).resolve()
        self.addCleanup(shutil.rmtree, folder)
        return folder

    def test_refuses_when_only_hermes_home_is_below_the_live_home(self):
        folder = self.outside()
        (folder / "self-update").mkdir()
        (folder / "self-update" / "hermes").symlink_to("/home/hermes/no-such-folder")
        result = self.run_script(folder)
        self.assertEqual((1, "", MESSAGE % ("HERMES_HOME", "/home/hermes/no-such-folder")),
                         (result.returncode, result.stdout, result.stderr))
        self.assertFalse(self.calls.exists(), "hermes was called")

    @unittest.skipUnless(shutil.which("bwrap"), "bwrap is not on PATH")
    def test_calls_hermes_with_new_folders_and_without_the_environment_of_the_shell(self):
        folder = self.outside()
        result = self.run_script(folder, "small")
        self.assertEqual((0, ""), (result.returncode, result.stderr))
        (spike,) = folder.iterdir()
        self.assertEqual("folder: %s" % spike, result.stdout.splitlines()[0])
        calls = [line for line in result.stdout.splitlines() if line.startswith("fake hermes: ")]
        self.assertEqual("fake hermes: args=plugins list --user --plain HOME=<spike>/home HERMES_HOME=<spike>/hermes BOARD=",
                         calls[0])
        self.assertEqual({"HOME=<spike>/home HERMES_HOME=<spike>/hermes BOARD="},
                         {line[line.index(" HOME=") + 1:] for line in calls})

    def scan_repository(self, answer):
        """Run the part `repository`. The fake scan prints `answer`. Return the result and the folder of the run."""
        (self.bin / "scan").write_text(answer, encoding="utf-8")
        folder = self.outside()
        result = self.run_script(folder, "repository")
        (spike,) = folder.iterdir()
        return result, spike

    def assert_stopped(self, answer, verdict):
        result, _ = self.scan_repository(answer)
        self.assertEqual((1, "run.sh: the verdict of the scan is %s, not safe. "
                             "Do not promote this commit into main.\n" % verdict),
                         (result.returncode, result.stderr))
        self.assertTrue(result.stdout.endswith("BOARD=\n%s[exit 0]\n" % answer), result.stdout)
        self.assertNotIn("args=plugins install file://<spike>/issue-flow ", result.stdout)

    @unittest.skipUnless(shutil.which("bwrap"), "bwrap is not on PATH")
    def test_repository_exits_with_1_for_dangerous_and_prints_each_finding(self):
        self.assert_stopped("critical agent_config_mod skills/a.md:56\nhigh read_secrets_file docs/b.md:553\n"
                            'plugin-guard-v17: dangerous, {"critical": 1, "high": 1}\n', "dangerous")

    @unittest.skipUnless(shutil.which("bwrap"), "bwrap is not on PATH")
    def test_repository_exits_with_1_for_caution(self):
        self.assert_stopped('high read_secrets_file docs/b.md:553\nplugin-guard-v17: caution, {"high": 1}\n', "caution")

    @unittest.skipUnless(shutil.which("bwrap"), "bwrap is not on PATH")
    def test_repository_exits_with_1_when_the_scan_gives_no_verdict(self):
        self.assert_stopped("Traceback (most recent call last):\n", "missing")

    @unittest.skipUnless(shutil.which("bwrap"), "bwrap is not on PATH")
    def test_repository_exits_with_0_for_safe_and_installs_the_whole_commit(self):
        result, spike = self.scan_repository('plugin-guard-v17: safe, {"low": 1, "medium": 2}\n')
        self.assertEqual((0, ""), (result.returncode, result.stderr))
        calls = [line.split("args=")[1].split(" HOME=")[0] for line in result.stdout.splitlines()
                 if line.startswith("fake hermes: ")]
        self.assertEqual(["spike-scan <spike>/issue-flow", "plugins install file://<spike>/issue-flow --enable",
                          "plugins list --user --plain", "spike-tick"], calls[-4:])
        head = subprocess.run(["git", "-C", str(ROOT), "rev-parse", "HEAD"], check=True, capture_output=True, text=True)
        # The copy differs from the commit of the checkout only by the two files that make it a plugin.
        changed = subprocess.run(["git", "-C", str(spike / "issue-flow"), "diff", "--name-status",
                                  head.stdout.strip(), "main"], check=True, capture_output=True, text=True)
        self.assertEqual("A\t__init__.py\nA\tplugin.yaml\n", changed.stdout)


if __name__ == "__main__":
    unittest.main()
