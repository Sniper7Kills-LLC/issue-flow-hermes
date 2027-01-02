"""Tests for the guard of spikes/project-channels (contract 12.76): no live home, and no network.

The Python of these tests is a fake that prints what it sees. Hermes does not run, and nothing is written below
/home/hermes.
"""

import importlib.util
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
SPIKE = ROOT / "spikes" / "project-channels"
LIVE = Path("/home/hermes")
MESSAGE = ("run.sh: %s would be below /home/hermes: %s. Hermes did not run. "
           "Set TMPDIR to a folder outside /home/hermes.\n")
FAKE = """#!/bin/sh
touch "$2/called"
echo "args: $*"
echo "HOME=$HOME HERMES_HOME=$HERMES_HOME TMPDIR=$TMPDIR TOKEN=$DISCORD_BOT_TOKEN"
echo "networks:" $(sed -n 's/^ *\\([^ :]*\\):.*/\\1/p' /proc/net/dev)
echo "profiles:" $(ls /home/hermes/.hermes/profiles 2>/dev/null)
for name in config.yaml .env; do [ ! -s "/home/hermes/.hermes/$name" ] || echo "$name is not hidden"; done
( : > "SCRIPTS/new-file" ) 2>/dev/null && echo "the checkout can be written" || echo "the checkout is read-only"
""".replace("SCRIPTS", str(SPIKE))


class RunGuard(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="project-channels-test-")).resolve()
        self.addCleanup(shutil.rmtree, self.tmp)

    def fake(self, folder):
        python = folder / "python"
        python.write_text(FAKE, encoding="utf-8")
        python.chmod(0o755)
        return python

    def run_script(self, tmpdir, python, *parts):
        env = dict(os.environ, TMPDIR=str(tmpdir), HERMES_PYTHON=str(python), HOME="/home/hermes",
                   HERMES_HOME="/home/hermes/.hermes", DISCORD_BOT_TOKEN="live-token")
        return subprocess.run(["bash", str(SPIKE / "run.sh"), *parts], capture_output=True, text=True, env=env, timeout=60)

    def outside(self):
        """A new folder outside /home/hermes. TMPDIR of a worker is below it, so the checkout holds the folder."""
        if LIVE in ROOT.parents:
            self.skipTest("the checkout is below /home/hermes")
        ignored = ROOT / ".worktrees"       # .gitignore names it, so no other test sees the folder
        ignored.mkdir(exist_ok=True)
        folder = Path(tempfile.mkdtemp(prefix="project-channels-test-", dir=ignored)).resolve()
        self.addCleanup(shutil.rmtree, folder)
        return folder

    def assert_refused(self, tmpdir, name, real):
        result = self.run_script(tmpdir, self.fake(self.tmp))
        self.assertEqual((1, "", MESSAGE % (name, real)), (result.returncode, result.stdout, result.stderr))

    def test_refuses_a_folder_below_the_live_home(self):
        self.assert_refused("/home/hermes/no-such-folder", "HOME", "/home/hermes/no-such-folder/project-channels/home")

    def test_refuses_a_link_that_leads_below_the_live_home(self):
        link = self.tmp / "link"
        link.symlink_to("/home/hermes/no-such-folder")
        self.assert_refused(link, "HOME", "/home/hermes/no-such-folder/project-channels/home")

    def test_refuses_when_only_hermes_home_is_below_the_live_home(self):
        folder = self.outside()
        (folder / "project-channels" / "home").mkdir(parents=True)
        (folder / "project-channels" / "home" / ".hermes").symlink_to("/home/hermes/no-such-folder")
        self.assert_refused(folder, "HERMES_HOME", "/home/hermes/no-such-folder")

    @unittest.skipUnless(shutil.which("bwrap"), "bwrap is not on PATH")
    def test_the_run_has_new_homes_no_network_and_nothing_of_the_live_home(self):
        folder = self.outside()
        result = self.run_script(folder, self.fake(folder), "settings")
        self.assertEqual((0, ""), (result.returncode, result.stderr))
        (spike,) = folder.glob("project-channels.*")
        self.assertTrue((spike / "called").exists())
        self.assertEqual(["folder: %s" % spike,
                          "args: %s/probe.py <spike> settings" % SPIKE,
                          "HOME=<spike>/home HERMES_HOME=<spike>/home/.hermes TMPDIR=<spike>/tmp TOKEN=",
                          "networks: lo", "profiles:", "the checkout is read-only"],
                         result.stdout.splitlines())


class ProbeGuard(unittest.TestCase):
    """probe.py refuses by itself when somebody starts it without run.sh. It stops before it imports Hermes."""

    def run_probe(self, folder):
        env = dict(os.environ, HOME=str(folder), HERMES_HOME=str(folder))
        return subprocess.run([sys.executable, str(SPIKE / "probe.py"), str(folder), "settings"], capture_output=True,
                              text=True, env=env, timeout=60)

    def test_refuses_a_live_home(self):
        result = self.run_probe("/home/hermes/no-such-folder")
        self.assertEqual((1, "", "probe.py: /home/hermes/no-such-folder is below /home/hermes. Hermes did not run.\n"),
                         (result.returncode, result.stdout, result.stderr))

    def test_refuses_a_process_with_a_network(self):
        names = [line.split(":")[0].strip() for line in Path("/proc/net/dev").read_text().splitlines()[2:]]
        if names == ["lo"]:
            self.skipTest("this process has no network")
        result = self.run_probe("/no-such-folder")
        self.assertEqual((1, "", "probe.py: this process has a network. Start it with run.sh. Hermes did not run.\n"),
                         (result.returncode, result.stdout, result.stderr))


class ProductPlugin(unittest.TestCase):
    """The threads and the filing of the run come from the plugin of the product (contract 12.79 and 12.83)."""

    def test_the_plugin_of_the_spike_has_no_hook(self):
        class Context:
            def __init__(self):
                self.commands = []

            def register_cli_command(self, name, *_):
                self.commands.append(name)

        spec = importlib.util.spec_from_file_location("spike_channels_under_test", SPIKE / "channels-plugin" / "__init__.py")
        module, context = importlib.util.module_from_spec(spec), Context()
        spec.loader.exec_module(module)
        module.register(context)
        self.assertEqual(["spike-archive", "spike-tree"], context.commands)

    def test_the_part_routes_uses_the_plugin_and_the_command_of_the_product(self):
        probe = (SPIKE / "probe.py").read_text(encoding="utf-8")
        self.assertIn('PROJECTS_PLUGIN = HERE.parent.parent / "plugins" / "issue-flow-projects"\n', probe)
        self.assertIn('run_cli("-p", "default", "issue-flow-use-routes")', probe)
        self.assertIn('run_cli("-p", "if-pm", "issue-flow-use-routes")', probe)      # contract 12.199
        self.assertIn('set -- settings plugin project routes reload\n', (SPIKE / "run.sh").read_text(encoding="utf-8"))

    def test_the_part_reload_uses_the_command_of_the_product_and_asks_over_both_ways(self):
        probe = (SPIKE / "probe.py").read_text(encoding="utf-8")
        self.assertIn('run_cli("-p", "default", "issue-flow-reload-plugins", str(rig.home), str(rig.pm))', probe)
        self.assertIn('session.call("plugin.issue-flow-projects.call"', probe)
        self.assertIn('f"{origin}/api/plugins/issue-flow-projects{path}"', probe)

    def test_the_part_isolation_names_both_values_each_plugin_and_the_files_of_the_checkout(self):
        probe = (SPIKE / "probe.py").read_text(encoding="utf-8").split("def part_isolation():")[1]
        self.assertIn('for mode in ("in_process", "host"):', probe)
        self.assertIn('plugins={"isolation": mode, "enabled": ["issue-flow", "issue-flow-projects"]}', probe)
        self.assertIn('"isolation": mode, "enabled": ["issue-flow-channels", "issue-flow-oversight"]', probe)
        self.assertIn('for name in ("plugin.yaml", "__init__.py", "scripts/projects.py"):', probe)

    def test_the_run_uses_the_plugin_and_the_command_of_the_product(self):
        probe = (SPIKE / "probe.py").read_text(encoding="utf-8")
        self.assertIn('PRODUCT = HERE.parent.parent / "plugins" / "issue-flow-channels"\n', probe)
        self.assertIn('plugins={"enabled": ["issue-flow-channels", "spike-channels"]}', probe)
        self.assertIn('str(HERE.parent.parent / "scripts/projects.py"), "discord", "file-chats"', probe)


if __name__ == "__main__":
    unittest.main()
