"""Tests for the guard of spikes/self-update/run.sh (contract 12.63).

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
echo "$*" >> "$(dirname "$0")/calls" 2>/dev/null || true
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


if __name__ == "__main__":
    unittest.main()
