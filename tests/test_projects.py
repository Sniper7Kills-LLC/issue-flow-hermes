"""Tests for scripts/projects.py (contract sections 10.1 to 10.3 and 11.1 to 11.4).

Every run uses a temporary Hermes home, a temporary HOME, fake `hermes` and `gh`
(tests/fixtures/projects/), a fake Discord API served by http.server on 127.0.0.1 in this process
(FakeDiscord) and real temporary git repositories whose `origin` is a local bare repository or a URL.
Nothing touches the real ~/.hermes, the network, GitHub or Discord; the Discord token is a dummy.
One class (RealHermesConfig) runs the real `hermes config set|get|unset` against a temporary
HERMES_HOME and is skipped when `hermes` is not on PATH.
"""

import ast
import base64
import contextlib
import datetime
import fcntl
import hashlib
import html
import importlib.util
import io
import json
import http.server
import posixpath
import threading
import os
import re
import shlex
import shutil
import socket
import sqlite3
import subprocess
import sys
import tarfile
import tempfile
import time
import unittest
import warnings
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parent.parent
SCRIPT = ROOT / "scripts" / "projects.py"
FIX = ROOT / "tests" / "fixtures" / "projects"
CHANNEL = "123456789012345678"
CHANNEL2 = "223456789012345678"
# Each of these alone means a card (contract 12.191): its worker has the first one, and its terminal has the second one.
CARD_MARKS = ({"HERMES_KANBAN_TASK": "t_ab12"}, {"HERMES_DELEGATED_CHILD_CONTEXT": "/srv/hermes-home"})
BLANK_MARKS = {"HERMES_KANBAN_TASK": " ", "HERMES_DELEGATED_CHILD_CONTEXT": ""}
PLAN_STATE = ROOT / "skills" / "project-planner" / "scripts" / "plan-state.py"
USE_ROUTES = ["-p", "default", "issue-flow-use-routes"]
# A gateway that keeps its old routes (contract 12.180), and what the output of a command says then.
REFUSED = {"applied": False, "reason": "config_unreadable"}
# The commands of the README on a card with a deadline (contract 12.187).
README_HOLD = (
    'hermes kanban --board <board> create "Hold for the move" --initial-status blocked',
    "hermes kanban --board <board> link <hold> <card>",
    "hermes kanban --board <board> unblock <card>",
    'hermes kanban --board <board> schedule <card> "held for the move"',
    "hermes kanban --board <board> unlink <hold> <card>",
    "hermes kanban --board <board> archive <hold>",
)
NOT_TAKEN = ("the running gateway did not take the new routes: the gateway answered config_unreadable; "
             "they apply after `hermes -p default gateway restart`")
GATEWAY = {"restartNeeded": True, "reason": NOT_TAKEN, "command": "hermes -p default gateway restart"}


def key_of(*parts):
    """The key of a project (contract 12.106): forge type, host, owner, repository and board."""
    return hashlib.sha256("\n".join(parts).lower().encode()).hexdigest()[:16]


def load_module():
    spec = importlib.util.spec_from_file_location("projects_under_test", SCRIPT)
    module = importlib.util.module_from_spec(spec)
    keep, sys.dont_write_bytecode = sys.dont_write_bytecode, True   # no __pycache__ next to the source
    try:
        spec.loader.exec_module(module)
    finally:
        sys.dont_write_bytecode = keep
    return module


class Base(unittest.TestCase):
    def setUp(self):
        for name in ("hermes", "gh"):
            (FIX / name).chmod(0o755)
        self.tmp = Path(tempfile.mkdtemp(prefix="projects-test-")).resolve()
        self.addCleanup(shutil.rmtree, self.tmp)
        self.home = self.tmp / "hermes-home"
        (self.home / "profiles" / "if-pm").mkdir(parents=True)
        self.user = self.tmp / "user"
        self.user.mkdir()
        # The background maintenance of git changes files of a repository after the command has ended.
        (self.tmp / "gitconfig").write_text("[user]\n\tname = T\n\temail = t@example.com\n"
                                            "[init]\n\tdefaultBranch = main\n"
                                            "[maintenance]\n\tauto = false\n[gc]\n\tauto = 0\n")
        self.state = self.tmp / "hermes-state.json"
        self.log = self.tmp / "hermes.log"
        self.gh_log = self.tmp / "gh.log"
        self.env = dict(os.environ, HOME=str(self.user), GIT_CONFIG_GLOBAL=str(self.tmp / "gitconfig"),
                        GIT_CONFIG_NOSYSTEM="1", ISSUE_FLOW_HERMES_BIN=str(FIX / "hermes"),
                        ISSUE_FLOW_GH_BIN=str(FIX / "gh"), FAKE_HERMES_STATE=str(self.state),
                        FAKE_HERMES_LOG=str(self.log), FAKE_GH_LOG=str(self.gh_log))
        for key in ("HERMES_HOME", "ISSUE_FLOW_GIT_BIN", "FAKE_GH_FAIL", "FAKE_GH_SOURCE", "DISCORD_BOT_TOKEN",
                    # In a card these are set, and the last one names the boards of this machine (contract 12.98).
                    "HERMES_KANBAN_DB", "HERMES_KANBAN_TASK", "HERMES_KANBAN_HOME", "HERMES_MANAGED_DIR", "HERMES_REAL_HOME",
                    "HERMES_DELEGATED_CHILD_CONTEXT",       # the terminal of a card has this one (contract 12.191)
                    "DISCORD_FREE_RESPONSE_CHANNELS", "DISCORD_FREE_RESPONSE_AUTO_THREAD",
                    "ISSUE_FLOW_DISCORD_API", "FAKE_GH_EXISTS", "FAKE_GH_FAIL_ON", "FAKE_GH_ORGS", "FAKE_GH_LOGIN"):
            self.env.pop(key, None)
        self.registry = self.home / "issue-flow" / "projects.json"

    # -- helpers --
    def git(self, *args, cwd=None):
        return subprocess.run(["git", *args], cwd=str(cwd) if cwd else None, env=self.env, check=True,
                              capture_output=True, text=True).stdout

    def make_repo(self, name, remote=None, files=None):
        path = self.tmp / "work" / name
        path.mkdir(parents=True)
        self.git("init", "-q", cwd=path)
        for rel, text in (files or {"README.md": "x\n"}).items():
            (path / rel).write_text(text)
        self.git("add", "-A", cwd=path)
        self.git("commit", "-q", "-m", "init", cwd=path)
        if remote:
            self.git("remote", "add", "origin", remote, cwd=path)
        return path

    def make_bare(self, owner="acme", repo="widgets", forge="gitea"):  # forge: type in .issue-flow.json or ""
        """A bare repository at <tmp>/remotes/<owner>/<repo>.git; returns its path."""
        files = {"README.md": "x\n"}
        if forge:
            files[".issue-flow.json"] = json.dumps({"forge": {"type": forge}})
        work = self.make_repo(f"seed-{owner}-{repo}", files=files)
        bare = self.tmp / "remotes" / owner / f"{repo}.git"
        bare.parent.mkdir(parents=True, exist_ok=True)
        self.git("clone", "-q", "--bare", str(work), str(bare))
        return bare

    def cli(self, *args, env=None, home=True):
        argv = [sys.executable, str(SCRIPT)]
        if home:
            argv += ["--hermes-home", str(self.home)]
        e = dict(self.env)
        e.update(env or {})
        return subprocess.run(argv + list(args), capture_output=True, text=True, env=e, cwd=str(self.tmp))

    def ok(self, *args, **kw):
        r = self.cli(*args, **kw)
        self.assertEqual(r.returncode, 0, r.stderr + r.stdout)
        self.assertEqual(r.stderr, "")
        self.assertEqual(len(r.stdout.splitlines()), 1, r.stdout)
        return json.loads(r.stdout)

    def fails(self, *args, text=None, code=None, **kw):
        r = self.cli(*args, **kw)
        self.assertNotEqual(r.returncode, 0, r.stdout)
        if code is not None:
            self.assertEqual(r.returncode, code, r.stderr)
        self.assertEqual(r.stdout, "")
        self.assertEqual(len(r.stderr.splitlines()), 1, r.stderr)
        self.assertTrue(r.stderr.startswith("projects.py: "), r.stderr)
        if text:
            self.assertIn(text, r.stderr)
        return r.stderr

    def entries(self):
        return json.loads(self.registry.read_text())["projects"]

    def calls(self, log=None):
        if log is None:
            log = self.log
        return [json.loads(line)["argv"] for line in log.read_text().splitlines()] if log.exists() else []

    def asked_once_after_the_last_write(self, log=None):
        calls = self.calls(log)
        self.assertEqual(1, calls.count(USE_ROUTES), calls)
        writes = [i for i, call in enumerate(calls) if call[:2] in (["config", "set"], ["config", "unset"])]
        self.assertTrue(writes, calls)
        self.assertLess(writes[-1], calls.index(USE_ROUTES), calls)

    def fake_state(self, **kw):
        data = json.loads(self.state.read_text()) if self.state.exists() else {}
        data.update(kw)
        self.state.write_text(json.dumps(data))

    def refuse_routes(self):
        self.fake_state(useRoutes=REFUSED)

    def config_text(self):
        f = self.home / "config.yaml"
        return f.read_text() if f.exists() else ""

    def fake_config(self):
        """{discord.channel_prompts.<id>: text} read from the one-line entries projects.py writes
        into config.yaml of the home (the default profile)."""
        found = re.findall(r"""(?m)^\s+'(\d+)': (".*")$""", self.config_text())
        return {f"discord.channel_prompts.{k}": json.loads(v) for k, v in found}

    def created(self, **kw):
        base = {"clone": False, "board": False, "channelPrompt": False, "repo": False, "route": False,
                "freeResponse": False, "hermesProject": True}
        base.update(kw)
        return base

    def add(self, slug="widgets", client="acme", path=None, *extra):
        if path is None:
            path = self.make_repo(slug, remote=f"https://github.com/{client}/{slug}.git")
        # The default makes a channel (contract 12.168). NewChannel tests it, and the other tests do not need one.
        if not any(option.startswith("--discord-") for option in extra):
            extra = (*extra, "--no-discord")
        return self.ok("add", "--slug", slug, "--client", client, "--path", str(path), *extra)

    def handed_over(self, state="has no channel", slug="widgets", channel=None, **more):
        """`handedOver` of a project of this machine without a spec (contract 12.168)."""
        return {"slug": slug, "machine": "local", "board": f"if-{slug}", "channel": channel,
                "pm": {"state": state, "step": "Plan this project."}, **more}


class Validation(Base):
    def test_bad_slug_and_client(self):
        repo = self.make_repo("r", remote="https://github.com/a/b.git")
        for slug in ("Widgets", "-w", "w_x", "w" * 42, "", "a b"):
            self.fails("add", "--slug", slug, "--client", "acme", "--path", str(repo), text="slug")
        for client in ("Acme", "-a", "a/b", "c" * 42):
            self.fails("add", "--slug", "w", "--client", client, "--path", str(repo), text="client")
        self.assertFalse(self.registry.exists())

    def test_longest_valid_slug_is_41_characters(self):
        repo = self.make_repo("r", remote="https://github.com/a/b.git")
        out = self.ok("add", "--slug", "a" * 41, "--client", "c" * 41, "--path", str(repo))
        self.assertEqual(out["project"]["board"], "if-" + "a" * 41)

    def test_bad_channel_notify_board(self):
        repo = self.make_repo("r", remote="https://github.com/a/b.git")
        base = ("add", "--slug", "w", "--client", "c", "--path", str(repo))
        self.fails(*base, "--discord-channel", "abc", text="discord channel")
        self.fails(*base, "--discord-channel", "12345", text="discord channel")
        self.fails(*base, "--notify-target", "has space", text="notify target")
        self.fails(*base, "--notify-target=--evil", text="notify target")
        self.fails(*base, "--board", "Bad Board", text="board")
        self.fails(*base, "--board", "default", text="board")
        self.assertEqual(self.calls(), [])
        self.assertFalse(self.registry.exists())

    def test_path_and_clone_exclusive(self):
        self.fails("add", "--slug", "w", "--client", "c", text="exactly one of --path and --clone")
        self.fails("add", "--slug", "w", "--client", "c", "--path", "/x", "--clone", "u",
                   text="exactly one of --path and --clone")
        self.fails("add", "--slug", "w", "--client", "c", "--path", "/x", "--dest", "/y", text="--dest")

    def test_existing_slug_is_refused(self):
        self.add()
        repo2 = self.make_repo("other", remote="https://github.com/acme/other.git")
        self.fails("add", "--slug", "widgets", "--client", "acme", "--path", str(repo2), text="already exists")
        self.assertEqual(len(self.entries()), 1)

    def test_duplicate_path_and_channel_are_refused(self):
        repo = self.make_repo("w", remote="https://github.com/acme/w.git")
        self.add("w", "acme", repo, "--discord-channel", CHANNEL)
        self.fails("add", "--slug", "w2", "--client", "acme", "--path", str(repo), text="already uses the path")
        repo2 = self.make_repo("w2", remote="https://github.com/acme/w2.git")
        self.fails("add", "--slug", "w2", "--client", "acme", "--path", str(repo2),
                   "--discord-channel", CHANNEL, text="already uses discord channel")

    def test_path_must_be_a_git_repository_with_origin(self):
        plain = self.tmp / "plain"
        plain.mkdir()
        self.fails("add", "--slug", "w", "--client", "c", "--path", str(plain), text="not a git repository")
        noremote = self.make_repo("noremote")
        self.fails("add", "--slug", "w", "--client", "c", "--path", str(noremote), text="remote 'origin'")
        self.fails("add", "--slug", "w", "--client", "c", "--path", str(self.tmp / "missing"),
                   text="not a git repository")
        self.assertFalse(self.registry.exists())
        self.assertEqual(self.calls(), [])

    def test_unknown_forge_host_is_an_error_not_a_guess(self):
        repo = self.make_repo("r", remote="https://git.example.com/acme/r.git")
        self.fails("add", "--slug", "r", "--client", "acme", "--path", str(repo), text="set forge.type")
        self.assertFalse(self.registry.exists())

    def test_bad_forge_type_in_config(self):
        repo = self.make_repo("r", remote="https://github.com/a/r.git",
                              files={".issue-flow.json": '{"forge": {"type": "svn"}}'})
        self.fails("add", "--slug", "r", "--client", "a", "--path", str(repo), text="use github or gitea")

    def test_missing_pm_profile_with_a_channel(self):
        shutil.rmtree(self.home / "profiles")
        repo = self.make_repo("r", remote="https://github.com/a/r.git")
        self.fails("add", "--slug", "r", "--client", "a", "--path", str(repo),
                   "--discord-channel", CHANNEL, text="profile if-pm not found")
        self.assertFalse(self.registry.exists())

    def test_unknown_slug_for_show_set_remove_prompt(self):
        for cmd in (["show"], ["remove"], ["channel-prompt"], ["set", "--client", "x"]):
            self.fails(*cmd, "--slug", "ghost", text="no project with slug 'ghost'")

    def test_set_without_a_change(self):
        self.add()
        self.fails("set", "--slug", "widgets", text="nothing to change")

    def test_argument_error_is_one_line_with_the_script_name(self):
        r = self.cli("add", "--bogus")
        self.assertEqual(r.returncode, 2)
        self.assertEqual(len(r.stderr.splitlines()), 1)
        self.assertTrue(r.stderr.startswith("projects.py: "))

    def test_corrupt_registry_is_an_error_and_untouched(self):
        self.registry.parent.mkdir(parents=True)
        self.registry.write_text("{not json")
        self.fails("list", text="not valid JSON")
        repo = self.make_repo("r", remote="https://github.com/a/r.git")
        self.fails("add", "--slug", "r", "--client", "a", "--path", str(repo), text="not valid JSON")
        self.assertEqual(self.registry.read_text(), "{not json")

    def test_wrong_registry_version(self):
        self.registry.parent.mkdir(parents=True)
        self.registry.write_text('{"version": 2, "projects": []}')
        self.fails("list", text="version 2")


class AddFromPath(Base):
    def test_https_remote(self):
        out = self.add("widgets", "acme", self.make_repo("w", remote="https://github.com/acme/widgets.git"))
        p = out["project"]
        self.assertEqual(p["forge"], {"type": "github", "owner": "acme", "repo": "widgets"})
        self.assertEqual(list(p), ["slug", "client", "path", "board", "forge", "discordChannel",
                                   "notifyTarget", "addedAt", "owner", "hermesProject"])
        self.assertEqual((p["board"], p["discordChannel"], p["notifyTarget"]), ("if-widgets", None, None))
        self.assertRegex(p["addedAt"], r"^\d{4}-\d\d-\d\dT\d\d:\d\d:\d\dZ$")
        self.assertEqual(out["created"], self.created(board=True))
        self.assertEqual(self.entries(), [p])

    def test_ssh_remotes(self):
        for i, url in enumerate(("git@github.com:acme/widgets.git", "ssh://git@github.com/acme/widgets",
                                 "ssh://git@github.com:22/acme/widgets.git",
                                 "https://user:secret@github.com/acme/widgets/")):
            repo = self.make_repo(f"w{i}", remote=url)
            out = self.ok("add", "--slug", f"w{i}", "--client", "acme", "--path", str(repo))
            self.assertEqual(out["project"]["forge"], {"type": "github", "owner": "acme", "repo": "widgets"}, url)
        self.assertNotIn("secret", self.registry.read_text())

    def test_forge_type_in_config_wins_and_gitea_host_needs_it(self):
        repo = self.make_repo("g", remote="git@git.example.com:team/app.git",
                              files={".issue-flow.json": '{"forge": {"type": "gitea"}}'})
        out = self.ok("add", "--slug", "g", "--client", "team", "--path", str(repo))
        self.assertEqual(out["project"]["forge"], {"type": "gitea", "owner": "team", "repo": "app"})
        repo = self.make_repo("g2", remote="https://github.com/acme/g2.git",
                              files={".issue-flow.json": '{"forge": {"type": "gitea"}}'})
        out = self.ok("add", "--slug", "g2", "--client", "team", "--path", str(repo))
        self.assertEqual(out["project"]["forge"]["type"], "gitea")

    def test_relative_path_is_stored_absolute(self):
        repo = self.make_repo("w", remote="https://github.com/acme/w.git")
        r = subprocess.run([sys.executable, str(SCRIPT), "--hermes-home", str(self.home), "add", "--slug", "w",
                            "--client", "acme", "--path", "work/w"], capture_output=True, text=True,
                           env=self.env, cwd=str(self.tmp))
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(json.loads(r.stdout)["project"]["path"], str(repo))

    def test_local_file_written_and_other_keys_kept(self):
        repo = self.make_repo("w", remote="https://github.com/acme/w.git")
        (repo / ".issue-flow.hermes.local.json").write_text('{"keep": 1, "board": "old"}')
        self.add("w", "acme", repo, "--notify-target", "discord:99")
        data = json.loads((repo / ".issue-flow.hermes.local.json").read_text())
        self.assertEqual(data, {"keep": 1, "board": "if-w", "notifyTarget": "discord:99"})

    def test_local_file_without_notify_target(self):
        repo = self.make_repo("w", remote="https://github.com/acme/w.git")
        self.add("w", "acme", repo)
        self.assertEqual(json.loads((repo / ".issue-flow.hermes.local.json").read_text()), {"board": "if-w"})

    def test_local_file_must_be_an_object(self):
        repo = self.make_repo("w", remote="https://github.com/acme/w.git")
        (repo / ".issue-flow.hermes.local.json").write_text("[1]")
        self.fails("add", "--slug", "w", "--client", "a", "--path", str(repo), text="not a JSON object")
        self.assertFalse(self.registry.exists())

    def test_git_exclude_is_added_once_and_the_file_is_untracked(self):
        repo = self.make_repo("w", remote="https://github.com/acme/w.git")
        self.add("w", "acme", repo)
        exclude = (repo / ".git" / "info" / "exclude").read_text().splitlines()
        self.assertEqual(exclude.count(".issue-flow.hermes.local.json"), 1)
        self.assertEqual(self.git("status", "--porcelain", cwd=repo), "")

    def test_git_exclude_keeps_its_content_and_adds_a_missing_newline(self):
        repo = self.make_repo("w", remote="https://github.com/acme/w.git")
        exclude = repo / ".git" / "info" / "exclude"
        exclude.write_text("# mine\n*.log")
        self.add("w", "acme", repo)
        self.assertEqual(exclude.read_text(), "# mine\n*.log\n.issue-flow.hermes.local.json\n")

    def test_git_exclude_untouched_when_an_ignore_rule_covers_the_file(self):
        repo = self.make_repo("w", remote="https://github.com/acme/w.git",
                              files={".gitignore": ".issue-flow.hermes.local.json\n", "a": "1"})
        exclude = repo / ".git" / "info" / "exclude"
        before = exclude.read_text() if exclude.exists() else None
        self.add("w", "acme", repo)
        self.assertEqual(exclude.read_text() if exclude.exists() else None, before)

    def test_git_exclude_in_a_linked_worktree(self):
        repo = self.make_repo("w", remote="https://github.com/acme/w.git")
        wt = self.tmp / "wt"
        self.git("worktree", "add", "-q", "-b", "side", str(wt), cwd=repo)
        self.add("wt", "acme", wt)
        self.assertEqual(self.git("status", "--porcelain", cwd=wt), "")

    def test_board_created_then_workdir_set_in_that_order(self):
        repo = self.make_repo("w", remote="https://github.com/acme/w.git")
        self.add("w", "acme", repo)
        self.assertEqual([c for c in self.calls() if c[1:2] == ["boards"] or c[:2] == ["kanban", "boards"]],
                         [["kanban", "boards", "list", "--all", "--json"],
                          ["kanban", "boards", "create", "if-w"],
                          ["kanban", "boards", "set-default-workdir", "if-w", str(repo)]])

    def test_board_creation_skipped_when_the_board_exists(self):
        repo = self.make_repo("w", remote="https://github.com/acme/w.git")
        self.fake_state(boards={"default": {"slug": "default", "archived": False, "default_workdir": None},
                                "mine": {"slug": "mine", "archived": False, "default_workdir": str(repo)}})
        out = self.add("w", "acme", repo, "--board", "mine")
        self.assertFalse(out["created"]["board"])
        self.assertEqual(out["project"]["board"], "mine")
        self.assertEqual([c[2:4] for c in self.calls() if c[:2] == ["kanban", "boards"]], [["list", "--all"]])

    def test_existing_board_without_workdir_gets_it(self):
        repo = self.make_repo("w", remote="https://github.com/acme/w.git")
        self.fake_state(boards={"default": {"slug": "default", "archived": False, "default_workdir": None},
                                "mine": {"slug": "mine", "archived": False, "default_workdir": None}})
        out = self.add("w", "acme", repo, "--board", "mine")
        self.assertFalse(out["created"]["board"])
        self.assertIn(["kanban", "boards", "set-default-workdir", "mine", str(repo)], self.calls())

    def test_existing_board_with_another_workdir_is_refused(self):
        repo = self.make_repo("w", remote="https://github.com/acme/w.git")
        self.fake_state(boards={"default": {"slug": "default", "archived": False, "default_workdir": None},
                                "mine": {"slug": "mine", "archived": False, "default_workdir": "/elsewhere"}})
        err = self.fails("add", "--slug", "w", "--client", "a", "--path", str(repo), "--board", "mine")
        self.assertEqual(err, f"projects.py: board 'mine' exists with default workdir /elsewhere, not {repo}; "
                         "choose another --board\n")
        self.assertFalse(self.registry.exists())

    def test_archived_board_is_refused(self):
        repo = self.make_repo("w", remote="https://github.com/acme/w.git")
        self.fake_state(boards={"default": {"slug": "default", "archived": False, "default_workdir": None},
                                "if-w": {"slug": "if-w", "archived": True, "default_workdir": None}})
        err = self.fails("add", "--slug", "w", "--client", "a", "--path", str(repo))
        self.assertEqual(err, "projects.py: board 'if-w' exists and is archived; choose another --board\n")

    def test_no_labels_and_no_issue_flow_json_are_written(self):
        repo = self.make_repo("w", remote="https://github.com/acme/w.git")
        self.add("w", "acme", repo)
        self.assertFalse((repo / ".issue-flow.json").exists())
        self.assertEqual(self.gh_log.exists(), False)

    def test_hermes_calls_are_made_with_the_given_home(self):
        self.add()
        homes = {json.loads(l)["home"] for l in self.log.read_text().splitlines() if json.loads(l)["argv"][0] != "project"}
        self.assertEqual(homes, {str(self.home)})       # `project` calls use the PM profile's home (HermesProject)


class HermesArguments(unittest.TestCase):
    """Contract 12.182: one function makes the arguments of a call of `hermes` for a home."""

    def setUp(self):
        self.m = load_module()
        patcher = mock.patch.dict(os.environ, {"ISSUE_FLOW_HERMES_BIN": "/opt/hermes"})
        patcher.start()
        self.addCleanup(patcher.stop)

    def test_the_default_home_gets_p_default_directly_after_the_program(self):
        self.assertEqual(self.m.hermes_argv(Path("/srv/root"), "config", "get", "a"),
                         ["/opt/hermes", "-p", "default", "config", "get", "a"])

    def test_the_home_of_a_profile_stays_as_it_is(self):
        self.assertEqual(self.m.hermes_argv(Path("/srv/root/profiles/if-pm"), "config", "get", "a"),
                         ["/opt/hermes", "config", "get", "a"])

    def test_no_home_is_the_default_home(self):
        self.assertEqual(self.m.hermes_argv("", "kanban", program="/usr/bin/hermes"),
                         ["/usr/bin/hermes", "-p", "default", "kanban"])

    def test_two_dots_are_applied_before_the_look_at_the_home(self):
        self.assertEqual(self.m.hermes_argv("/srv/root/profiles/if-pm/../..", "kanban"),
                         ["/opt/hermes", "-p", "default", "kanban"])

    def test_no_other_place_puts_hermes_at_the_start_of_a_list(self):
        # The one place is the function. The two scripts for the other machine hold its source, too.
        for name, source in (("projects.py", SCRIPT.read_text()), ("REMOTE_BOARD", self.m.REMOTE_BOARD),
                             ("REMOTE_PARKED", self.m.REMOTE_PARKED)):
            with self.subTest(name):
                found = [ast.unparse(node) for node in ast.walk(ast.parse(source))
                         if isinstance(node, (ast.List, ast.Tuple)) and node.elts
                         and any(isinstance(part, ast.Name) and part.id in ("hermes", "hermes_bin")
                                 for part in ast.walk(node.elts[0]))]
                self.assertEqual(found, ["[program or hermes_bin(), *profile, *words]"])


class HermesHomeCalls(Base):
    """Contract 12.182: the calls of `add`, and the fake `hermes` that refuses a call without `-p default`."""

    def full_calls(self):
        return [json.loads(line) for line in self.log.read_text().splitlines()]

    def fake(self, home, *words):
        env = dict(self.env)
        if home is not None:
            env["HERMES_HOME"] = str(home)
        return subprocess.run([str(FIX / "hermes"), *words], capture_output=True, text=True, env=env)

    def test_add_names_the_default_profile_for_the_default_home_only(self):
        self.add("widgets", "acme", self.make_repo("w", remote="https://github.com/acme/widgets.git"),
                 "--discord-channel", CHANNEL)
        pm = str(self.home / "profiles" / "if-pm")
        calls = self.full_calls()
        self.assertEqual({c["home"] for c in calls}, {str(self.home), pm})
        for call in calls:
            with self.subTest(call=call["full"]):
                self.assertEqual(call["full"][:2] == ["-p", "default"], call["home"] == str(self.home))

    def test_a_failed_call_has_the_message_without_the_profile(self):
        self.fake_state(fail=["boards create if-widgets"])
        repo = self.make_repo("w", remote="https://github.com/acme/widgets.git")
        err = self.fails("add", "--slug", "widgets", "--client", "acme", "--path", str(repo))
        self.assertEqual(err, f"projects.py: {FIX / 'hermes'} kanban boards failed: boom\n")

    def test_the_fake_refuses_the_default_home_without_p_default(self):
        for home in (self.home, None):
            with self.subTest(home=home):
                done = self.fake(home, "config", "get", "a")
                self.assertEqual((done.returncode, done.stdout, done.stderr),
                                 (97, "", "fake hermes: HERMES_HOME is the default home, and -p default is missing\n"))

    def test_the_fake_takes_the_home_of_a_profile_without_p_default(self):
        done = self.fake(self.home / "profiles" / "if-pm", "config", "get", "a")
        self.assertEqual((done.returncode, done.stdout, done.stderr), (1, "Config key not set: a\n", ""))


class HermesProject(Base):
    """Contract 12.17: `add` gives the PM profile a Hermes project for the folder."""

    def project_calls(self):
        return [c for c in self.calls() if c[0] == "project"]

    def pm_projects(self):
        return json.loads(self.state.read_text()).get("projects", {}).get(str(self.home / "profiles" / "if-pm"), {})

    def test_add_creates_it_in_the_pm_profile_with_the_board(self):
        repo = self.make_repo("w", remote="https://github.com/acme/widgets.git")
        out = self.add("widgets", "acme", repo)
        self.assertIs(out["created"]["hermesProject"], True)
        self.assertNotIn("warnings", out)
        self.assertEqual(self.project_calls(), [["project", "show", "widgets"],
                                                ["project", "create", "widgets", str(repo), "--slug", "widgets", "--board", "if-widgets"],
                                                ["project", "show", "widgets"]])
        homes = {json.loads(l)["home"] for l in self.log.read_text().splitlines() if json.loads(l)["argv"][0] == "project"}
        self.assertEqual(homes, {str(self.home / "profiles" / "if-pm")}, "the project is attached to the agent that makes it")
        self.assertEqual(self.pm_projects(), {"widgets": {"primary": str(repo), "board": "if-widgets"}})
        self.assertEqual((out["project"]["hermesProject"], self.entries()), ("p_fake", [out["project"]]))

    def test_the_pm_profile_of_the_settings_is_used(self):
        (self.home / "profiles" / "lead").mkdir()
        self.ok("settings", "set", "--key", "pmProfile", "--value", "lead")
        self.add("widgets", "acme", self.make_repo("w", remote="https://github.com/acme/w.git"))
        self.assertEqual(list(json.loads(self.state.read_text())["projects"]), [str(self.home / "profiles" / "lead")])

    def test_a_project_that_is_there_is_kept_and_its_board_is_bound(self):
        repo = self.make_repo("w", remote="https://github.com/acme/w.git")
        pm = str(self.home / "profiles" / "if-pm")
        self.fake_state(projects={pm: {"widgets": {"primary": str(repo), "board": None}}})
        out = self.add("widgets", "acme", repo)
        self.assertIs(out["created"]["hermesProject"], False)
        self.assertNotIn("warnings", out)
        self.assertEqual(self.project_calls(), [["project", "show", "widgets"], ["project", "bind-board", "widgets", "if-widgets"]])
        other = self.make_repo("g", remote="https://github.com/acme/g.git")
        self.fake_state(projects={pm: {"gadgets": {"primary": str(other), "board": "if-gadgets"}}})
        self.log.unlink()
        self.assertIs(self.add("gadgets", "acme", other)["created"]["hermesProject"], False)
        self.assertEqual(self.project_calls(), [["project", "show", "gadgets"]], "the right board: nothing to do")

    def test_a_project_with_another_folder_is_a_warning_and_the_add_succeeds(self):
        repo = self.make_repo("w", remote="https://github.com/acme/w.git")
        self.fake_state(projects={str(self.home / "profiles" / "if-pm"): {"widgets": {"primary": "/elsewhere", "board": "x"}}})
        out = self.add("widgets", "acme", repo)
        self.assertIs(out["created"]["hermesProject"], False)
        self.assertEqual(out["warnings"], ["the Hermes project widgets of profile if-pm has another primary folder "
                                           "(/elsewhere); it was not changed"])
        self.assertEqual([e["slug"] for e in self.entries()], ["widgets"])
        self.assertEqual(self.project_calls(), [["project", "show", "widgets"]])

    def test_a_folder_that_belongs_to_another_project_is_a_warning(self):
        repo = self.make_repo("w", remote="https://github.com/acme/w.git")
        self.fake_state(projects={str(self.home / "profiles" / "if-pm"): {"old": {"primary": str(repo), "board": None}}})
        out = self.add("widgets", "acme", repo)
        self.assertIs(out["created"]["hermesProject"], False)
        self.assertEqual(out["warnings"], ["no Hermes project was made: project: folder already belongs to project 'old' "
                                           "(p_fake); switch to it instead of creating a duplicate"])
        self.assertEqual([e["slug"] for e in self.entries()], ["widgets"])

    def test_a_failing_command_is_a_warning(self):
        self.fake_state(fail=["project create"])
        out = self.add("widgets", "acme", self.make_repo("w", remote="https://github.com/acme/w.git"))
        self.assertEqual((out["created"]["hermesProject"], out["warnings"]), (False, ["no Hermes project was made: boom"]))
        self.assertEqual([e["slug"] for e in self.entries()], ["widgets"])

    def test_without_the_pm_profile_nothing_is_called(self):
        (self.home / "profiles" / "if-pm").rmdir()
        out = self.add("widgets", "acme", self.make_repo("w", remote="https://github.com/acme/w.git"))
        self.assertIs(out["created"]["hermesProject"], False)
        self.assertNotIn("warnings", out)
        self.assertEqual(self.project_calls(), [])

    def test_remove_leaves_the_hermes_project(self):
        repo = self.make_repo("w", remote="https://github.com/acme/w.git")
        self.add("widgets", "acme", repo)
        self.ok("remove", "--slug", "widgets")
        self.assertEqual(self.pm_projects(), {"widgets": {"primary": str(repo), "board": "if-widgets"}})
        self.assertIs(self.add("widgets", "acme", repo)["created"]["hermesProject"], False, "added again: the project is found")


class AddByClone(Base):
    def test_clone_a_local_bare_repository_to_the_default_destination(self):
        bare = self.make_bare()
        out = self.ok("add", "--slug", "widgets", "--client", "acme", "--clone", str(bare))
        dest = self.user / "src" / "acme" / "widgets"
        self.assertEqual(out["project"]["path"], str(dest))
        self.assertTrue((dest / ".git").is_dir())
        self.assertTrue(out["created"]["clone"])
        self.assertEqual(out["project"]["forge"], {"type": "gitea", "owner": "acme", "repo": "widgets"})
        self.assertFalse(self.gh_log.exists(), "gh is for GitHub URLs only")

    def test_dest_option(self):
        bare = self.make_bare()
        dest = self.tmp / "elsewhere" / "w"
        out = self.ok("add", "--slug", "widgets", "--client", "acme", "--clone", str(bare), "--dest", str(dest))
        self.assertEqual(out["project"]["path"], str(dest))
        self.assertTrue((dest / ".git").is_dir())

    def test_destination_not_empty_is_refused(self):
        bare = self.make_bare()
        dest = self.user / "src" / "acme" / "widgets"
        dest.mkdir(parents=True)
        (dest / "file").write_text("x")
        self.fails("add", "--slug", "widgets", "--client", "acme", "--clone", str(bare), text="not empty")
        self.assertEqual((dest / "file").read_text(), "x")
        self.assertFalse(self.registry.exists())

    def test_destination_empty_directory_is_used(self):
        bare = self.make_bare()
        dest = self.user / "src" / "acme" / "widgets"
        dest.mkdir(parents=True)
        out = self.ok("add", "--slug", "widgets", "--client", "acme", "--clone", str(bare))
        self.assertTrue(out["created"]["clone"])

    def test_destination_is_a_file(self):
        bare = self.make_bare()
        dest = self.tmp / "afile"
        dest.write_text("x")
        self.fails("add", "--slug", "w", "--client", "a", "--clone", str(bare), "--dest", str(dest),
                   text="not a directory")

    def test_github_url_uses_gh_repo_clone_when_gh_exists(self):
        source = self.make_repo("src", files={"README.md": "x\n"})
        env = {"FAKE_GH_SOURCE": str(source)}
        out = self.ok("add", "--slug", "widgets", "--client", "acme", "--clone",
                      "https://github.com/acme/widgets.git", env=env)
        dest = self.user / "src" / "acme" / "widgets"
        self.assertEqual([json.loads(l) for l in self.gh_log.read_text().splitlines()],
                         [["repo", "clone", "https://github.com/acme/widgets.git", str(dest)]])
        self.assertEqual(out["project"]["forge"], {"type": "github", "owner": "acme", "repo": "widgets"})

    def test_github_url_uses_git_clone_when_gh_is_missing(self):
        bare = self.make_bare(forge="github")
        (self.tmp / "gitconfig").write_text((self.tmp / "gitconfig").read_text() +
                                            f'[url "{bare}"]\n\tinsteadOf = https://github.com/acme/widgets.git\n')
        out = self.ok("add", "--slug", "widgets", "--client", "acme", "--clone",
                      "https://github.com/acme/widgets.git", env={"ISSUE_FLOW_GH_BIN": str(self.tmp / "no-gh")})
        self.assertTrue(out["created"]["clone"])
        self.assertEqual(out["project"]["forge"]["type"], "github")
        self.assertFalse(self.gh_log.exists())

    def test_non_github_url_never_uses_gh(self):
        bare = self.make_bare()
        self.ok("add", "--slug", "widgets", "--client", "acme", "--clone", f"file://{bare}")
        self.assertFalse(self.gh_log.exists())

    def test_gh_failure_is_reported_and_nothing_is_registered(self):
        err = self.fails("add", "--slug", "widgets", "--client", "acme", "--clone",
                         "https://tok:secret@github.com/acme/widgets.git", env={"FAKE_GH_FAIL": "1"})
        self.assertNotIn("secret", err)
        self.assertFalse(self.registry.exists())

    def test_clone_url_that_looks_like_an_option_is_refused(self):
        self.fails("add", "--slug", "w", "--client", "a", "--clone=--upload-pack=touch /tmp/x", text="must not start")
        self.assertFalse((self.user / "src").exists())

    def test_git_clone_failure(self):
        self.fails("add", "--slug", "w", "--client", "a", "--clone", str(self.tmp / "nope.git"), text="failed")
        self.assertFalse(self.registry.exists())


class RerunAfterFailure(Base):
    def test_failure_after_the_clone_leaves_it_and_says_so_then_a_rerun_completes(self):
        bare = self.make_bare()
        dest = self.user / "src" / "acme" / "widgets"
        self.fake_state(fail=["boards create"])
        err = self.fails("add", "--slug", "widgets", "--client", "acme", "--clone", str(bare))
        self.assertIn(f"the clone at {dest} was left in place", err)
        self.assertTrue((dest / ".git").is_dir())
        self.assertFalse(self.registry.exists())
        self.fake_state(fail=[])
        out = self.ok("add", "--slug", "widgets", "--client", "acme", "--clone", str(bare))
        self.assertEqual(out["created"], self.created(board=True))
        self.assertEqual(len(self.entries()), 1)

    def test_rerun_after_the_board_exists_but_the_workdir_failed(self):
        repo = self.make_repo("w", remote="https://github.com/acme/w.git")
        self.fake_state(fail=["set-default-workdir"])
        self.fails("add", "--slug", "w", "--client", "acme", "--path", str(repo))
        self.assertFalse(self.registry.exists())
        self.fake_state(fail=[])
        out = self.ok("add", "--slug", "w", "--client", "acme", "--path", str(repo))
        self.assertFalse(out["created"]["board"])
        boards = json.loads(self.state.read_text())["boards"]
        self.assertEqual(boards["if-w"]["default_workdir"], str(repo))

    def test_rerun_after_the_channel_prompt_failed(self):
        repo = self.make_repo("w", remote="https://github.com/acme/w.git")
        self.fake_state(fail=["config get"])
        self.fails("add", "--slug", "w", "--client", "acme", "--path", str(repo), "--discord-channel", CHANNEL)
        self.assertFalse(self.registry.exists())
        self.assertEqual(self.fake_config(), {})
        self.fake_state(fail=[])
        out = self.ok("add", "--slug", "w", "--client", "acme", "--path", str(repo), "--discord-channel", CHANNEL)
        self.assertEqual(out["created"], self.created(channelPrompt=True, route=True, freeResponse=True))
        self.assertEqual(len(self.entries()), 1)

    def test_rerun_with_everything_done_but_the_entry_skips_every_step(self):
        repo = self.make_repo("w", remote="https://github.com/acme/w.git")
        self.ok("add", "--slug", "w", "--client", "acme", "--path", str(repo), "--discord-channel", CHANNEL)
        data = json.loads(self.registry.read_text())
        data["projects"] = []
        self.registry.write_text(json.dumps(data))
        self.log.unlink()
        out = self.ok("add", "--slug", "w", "--client", "acme", "--path", str(repo), "--discord-channel", CHANNEL)
        self.assertEqual(out["created"], self.created(hermesProject=False))
        writes = [c for c in self.calls() if c[:2] == ["config", "set"] or c[2:3] == ["create"]
                  or "set-default-workdir" in c]
        self.assertEqual(writes, [])
        self.assertEqual((repo / ".git" / "info" / "exclude").read_text().splitlines().count(
            ".issue-flow.hermes.local.json"), 1)

    def test_a_clone_of_another_origin_at_the_destination_is_not_reused(self):
        bare = self.make_bare()
        other = self.make_bare("acme", "other")
        dest = self.tmp / "d"
        self.git("clone", "-q", str(bare), str(dest))      # a leftover clone of a different repository
        self.fails("add", "--slug", "w2", "--client", "acme", "--clone", str(other), "--dest", str(dest),
                   text="not empty")
        out = self.ok("add", "--slug", "w3", "--client", "acme", "--clone", str(bare), "--dest", str(dest))
        self.assertFalse(out["created"]["clone"])          # the same origin: reused, not cloned again

    def test_a_clone_made_over_ssh_is_adopted_for_the_https_url_of_the_same_repository(self):
        dest = self.user / "src" / "acme" / "widgets"
        for number, (origin, url) in enumerate((
                ("git@github.com:Acme/Widgets.git", "https://github.com/acme/widgets"),
                ("https://github.com/acme/widgets.git", "git@github.com:acme/widgets.git"),
                ("ssh://git@github.com/acme/widgets", "https://tok@github.com/acme/widgets.git/"))):
            repo = self.make_repo(f"ssh{number}", remote=origin)
            if dest.exists():
                shutil.rmtree(dest)
            dest.parent.mkdir(parents=True, exist_ok=True)
            shutil.copytree(repo, dest)
            head = self.git("rev-parse", "HEAD", cwd=dest)
            out = self.ok("add", "--slug", f"w{number}", "--client", "acme", "--clone", url, "--dest", str(dest))
            self.assertIs(out["created"]["clone"], False, origin)
            self.assertIs(out["created"]["board"], True, origin)
            self.assertEqual(out["project"]["path"], str(dest))
            self.assertEqual(self.git("rev-parse", "HEAD", cwd=dest), head)
            self.assertEqual(self.git("remote", "get-url", "origin", cwd=dest).strip(), origin, "the origin is kept")
            self.assertFalse(self.gh_log.exists(), "nothing is cloned")
            self.ok("remove", "--slug", f"w{number}")

    def test_a_clone_of_another_repository_or_host_is_refused_and_named(self):
        dest = self.tmp / "d"
        repo = self.make_repo("other", remote="git@github.com:acme/other.git")
        shutil.copytree(repo, dest)
        origin = "git@github.com:acme/other.git"
        for url in ("https://github.com/acme/widgets", "https://github.com/acme/other-2",
                    "https://gitea.example.com/acme/other", "https://github.com/other/acme/other"):
            err = self.fails("add", "--slug", "w", "--client", "acme", "--clone", url, "--dest", str(dest))
            self.assertIn(f"clone destination {dest} exists and is not empty: it is a clone of {origin}, "
                          f"not of {url}; the clone at {dest} was left in place", err)
        self.git("remote", "set-url", "origin", "https://gitea.example.com/Acme/other.git", cwd=dest)
        self.fails("add", "--slug", "w", "--client", "acme", "--clone", "https://gitea.example.com/acme/other",
                   "--dest", str(dest), text="not empty")      # only github.com names are compared without case
        self.assertFalse(self.registry.exists())
        self.assertFalse(self.gh_log.exists())

    def test_a_path_failure_does_not_mention_a_clone(self):
        repo = self.make_repo("w", remote="https://github.com/acme/w.git")
        self.fake_state(fail=["boards create"])
        err = self.fails("add", "--slug", "w", "--client", "acme", "--path", str(repo))
        self.assertNotIn("clone", err)


class ChannelPrompt(Base):
    def expected(self, repo, slug="widgets", client="acme", board="if-widgets", forge="github acme/widgets"):
        return (f'This channel is the issue-flow project "{slug}" of client "{client}".\n'
                f"Repository: {repo}. Kanban board: {board}. Forge: {forge}.\n"
                "You are the PM of this project in this channel. Work only on this repository in this\n"
                "channel. Do not act on another project's repository or board from here.\n"
                f"Before you act on a request, run `cd {repo}` in the terminal and look at the repository.\n"
                "With no file under `docs/specs/` and no `.issue-flow.json`, the project is not planned:\n"
                "say so, offer to plan it, and for that load the skill `project-planner` (the repository\n"
                "is empty) or `project-inherit` (the repository has code). Otherwise load the skill\n"
                "`issue-flow-pm`. A greeting or a question about this channel needs no skill.\n"
                "When a spec under `docs/specs/` is ready for review, say that it can be read and\n"
                'commented on in the Projects page, under the project\'s "Spec" control.')

    def test_prompt_is_set_in_the_config_of_the_home_and_notify_target_defaults(self):
        repo = self.make_repo("w", remote="https://github.com/acme/widgets.git")
        out = self.add("widgets", "acme", repo, "--discord-channel", CHANNEL)
        self.assertEqual(out["project"]["discordChannel"], CHANNEL)
        self.assertEqual(out["project"]["notifyTarget"], f"discord:{CHANNEL}")
        self.assertTrue(out["created"]["channelPrompt"])
        self.assertEqual(self.fake_config(), {f"discord.channel_prompts.{CHANNEL}": self.expected(repo)})
        homes = {json.loads(l)["home"] for l in self.log.read_text().splitlines()
                 if json.loads(l)["argv"][0] == "config"}
        self.assertEqual(homes, {str(self.home)}, "the shared bot's config is the default profile's")
        self.assertFalse((self.home / "profiles" / "if-pm" / "config.yaml").exists())
        local = json.loads((repo / ".issue-flow.hermes.local.json").read_text())
        self.assertEqual(local["notifyTarget"], f"discord:{CHANNEL}")

    def test_explicit_notify_target_is_kept(self):
        out = self.add("widgets", "acme", None, "--discord-channel", CHANNEL, "--notify-target", "discord:7")
        self.assertEqual(out["project"]["notifyTarget"], "discord:7")

    def test_unchanged_prompt_is_not_written_again(self):
        repo = self.make_repo("w", remote="https://github.com/acme/widgets.git")
        self.add("widgets", "acme", repo, "--discord-channel", CHANNEL)
        config = self.home / "config.yaml"
        before = (config.read_bytes(), config.stat().st_mtime_ns)
        self.ok("set", "--slug", "widgets", "--client", "acme", "--discord-channel", CHANNEL)
        self.assertEqual((config.read_bytes(), config.stat().st_mtime_ns), before)

    def test_the_prompt_is_never_written_through_config_set(self):
        repo = self.make_repo("w", remote="https://github.com/acme/widgets.git")
        self.add("widgets", "acme", repo, "--discord-channel", CHANNEL)
        self.ok("set", "--slug", "widgets", "--discord-channel", CHANNEL2)
        self.ok("remove", "--slug", "widgets")
        writes = [c for c in self.calls() if c[0] == "config" and c[1] != "get"]
        self.assertTrue(writes)
        self.assertEqual([c for c in writes if "channel_prompts" in " ".join(c)], [])
        self.assertEqual({c[2] for c in writes}, {"gateway.profile_routes", "discord.free_response_channels"})

    def test_other_keys_of_config_yaml_are_kept(self):
        config = self.home / "config.yaml"
        config.write_text("# mine\nmodel: x\ndiscord:\n  require_mention: false\nagent:\n  a: 1\n")
        repo = self.make_repo("w", remote="https://github.com/acme/widgets.git")
        self.add("widgets", "acme", repo, "--discord-channel", CHANNEL)
        text = config.read_text()
        self.assertTrue(text.startswith("# mine\nmodel: x\ndiscord:\n  require_mention: false\n  channel_prompts:\n"))
        self.assertTrue(text.endswith("agent:\n  a: 1\n"))
        self.ok("remove", "--slug", "widgets")
        self.assertEqual(config.read_text(), "# mine\nmodel: x\ndiscord:\n  require_mention: false\n"
                         "  channel_prompts: {}\nagent:\n  a: 1\n")

    def test_an_unknown_config_shape_stops_the_add_before_the_entry_is_written(self):
        config = self.home / "config.yaml"
        config.write_text("discord: {require_mention: false}\n")
        repo = self.make_repo("w", remote="https://github.com/acme/widgets.git")
        self.fails("add", "--slug", "widgets", "--client", "acme", "--path", str(repo),
                   "--discord-channel", CHANNEL, text="not a block mapping")
        self.assertEqual(config.read_text(), "discord: {require_mention: false}\n")
        self.assertFalse(self.registry.exists())

    def test_a_prompt_that_does_not_read_back_fails_closed(self):
        repo = self.make_repo("w", remote="https://github.com/acme/widgets.git")
        broken = self.tmp / "hermes-broken"     # a `config get` that never sees the written entry
        broken.write_text(f"#!/bin/sh\nif [ \"$3\" = config ] && [ \"$4\" = get ]; then case \"$*\" in *channel_prompts*)"
                          f" echo 'Config key not set: x'; exit 1;; esac; fi\n"
                          f"exec {FIX / 'hermes'} \"$@\"\n")
        broken.chmod(0o755)
        self.fails("add", "--slug", "widgets", "--client", "acme", "--path", str(repo), "--discord-channel",
                   CHANNEL, env={"ISSUE_FLOW_HERMES_BIN": str(broken)}, text="did not read back")
        self.assertEqual(self.config_text(), "", "the file is put back as it was")
        self.assertFalse(self.registry.exists())

    def test_set_replaces_and_removes(self):
        repo = self.make_repo("w", remote="https://github.com/acme/widgets.git")
        self.add("widgets", "acme", repo, "--discord-channel", CHANNEL)
        out = self.ok("set", "--slug", "widgets", "--discord-channel", CHANNEL2)
        self.assertEqual(out["project"]["discordChannel"], CHANNEL2)
        self.assertEqual(out["project"]["notifyTarget"], f"discord:{CHANNEL2}")
        self.assertEqual(self.fake_config(), {f"discord.channel_prompts.{CHANNEL2}": self.expected(repo)})
        self.assertEqual(json.loads((repo / ".issue-flow.hermes.local.json").read_text())["notifyTarget"],
                         f"discord:{CHANNEL2}")
        out = self.ok("set", "--slug", "widgets", "--discord-channel", "none")
        self.assertIsNone(out["project"]["discordChannel"])
        self.assertIsNone(out["project"]["notifyTarget"])
        self.assertEqual(self.fake_config(), {})
        self.assertNotIn("notifyTarget", json.loads((repo / ".issue-flow.hermes.local.json").read_text()))
        self.assertEqual(self.entries()[0]["discordChannel"], None)

    def test_set_adds_a_channel_to_a_project_without_one(self):
        repo = self.make_repo("w", remote="https://github.com/acme/widgets.git")
        self.add("widgets", "acme", repo)
        out = self.ok("set", "--slug", "widgets", "--discord-channel", CHANNEL)
        self.assertEqual(out["project"]["notifyTarget"], f"discord:{CHANNEL}")
        self.assertEqual(list(self.fake_config()), [f"discord.channel_prompts.{CHANNEL}"])

    def test_set_keeps_a_custom_notify_target_when_the_channel_changes(self):
        repo = self.make_repo("w", remote="https://github.com/acme/widgets.git")
        self.add("widgets", "acme", repo, "--discord-channel", CHANNEL, "--notify-target", "telegram:5")
        out = self.ok("set", "--slug", "widgets", "--discord-channel", CHANNEL2)
        self.assertEqual(out["project"]["notifyTarget"], "telegram:5")

    def test_set_notify_target_only_leaves_the_prompt_alone(self):
        repo = self.make_repo("w", remote="https://github.com/acme/widgets.git")
        self.add("widgets", "acme", repo, "--discord-channel", CHANNEL)
        before = self.fake_config()
        sets = len([c for c in self.calls() if c[:2] == ["config", "set"]])
        out = self.ok("set", "--slug", "widgets", "--notify-target", "discord:55")
        self.assertEqual(out["project"]["notifyTarget"], "discord:55")
        self.assertEqual(self.fake_config(), before)
        self.assertEqual(len([c for c in self.calls() if c[:2] == ["config", "set"]]), sets)
        out = self.ok("set", "--slug", "widgets", "--notify-target", "none")
        self.assertIsNone(out["project"]["notifyTarget"])

    def test_set_client_rewrites_the_prompt(self):
        repo = self.make_repo("w", remote="https://github.com/acme/widgets.git")
        self.add("widgets", "acme", repo, "--discord-channel", CHANNEL)
        self.ok("set", "--slug", "widgets", "--client", "globex")
        self.assertEqual(self.fake_config(),
                         {f"discord.channel_prompts.{CHANNEL}": self.expected(repo, client="globex")})
        self.assertEqual(self.entries()[0]["client"], "globex")

    def test_set_validates(self):
        self.add()
        self.fails("set", "--slug", "widgets", "--client", "Bad", text="client")
        self.fails("set", "--slug", "widgets", "--discord-channel", "x", text="discord channel")
        self.fails("set", "--slug", "widgets", "--notify-target", "a b", text="notify target")

    def test_set_refuses_a_channel_of_another_project(self):
        self.add("a", "acme", None, "--discord-channel", CHANNEL)
        self.add("b", "acme")
        self.fails("set", "--slug", "b", "--discord-channel", CHANNEL, text="already uses discord channel")
        self.ok("set", "--slug", "a", "--discord-channel", CHANNEL)   # its own channel is fine

    def test_set_fails_when_the_clone_is_gone(self):
        repo = self.make_repo("w", remote="https://github.com/acme/widgets.git")
        self.add("widgets", "acme", repo)
        shutil.rmtree(repo)
        self.fails("set", "--slug", "widgets", "--discord-channel", CHANNEL, text="not a git repository")
        self.assertIsNone(self.entries()[0]["discordChannel"])

    def test_channel_prompt_command_prints_and_changes_nothing(self):
        repo = self.make_repo("w", remote="https://github.com/acme/widgets.git")
        self.add("widgets", "acme", repo, "--discord-channel", CHANNEL)
        self.log.unlink()
        before = self.registry.read_text()
        out = self.ok("channel-prompt", "--slug", "widgets")
        self.assertEqual(out, {"slug": "widgets", "channel": CHANNEL, "prompt": self.expected(repo)})
        self.assertEqual(self.calls(), [])
        self.assertEqual(self.registry.read_text(), before)

    def test_channel_prompt_command_without_a_channel(self):
        repo = self.make_repo("w", remote="https://github.com/acme/widgets.git")
        self.add("widgets", "acme", repo)
        out = self.ok("channel-prompt", "--slug", "widgets")
        self.assertIsNone(out["channel"])
        self.assertIn('project "widgets" of client "acme"', out["prompt"])

    def test_the_prompt_tells_the_pm_where_a_spec_is_reviewed(self):
        # contract 11.7: one sentence, last; the copy in docs/phase2-contract.md section 10.3 is the same text
        module = load_module()
        sentence = ("When a spec under `docs/specs/` is ready for review, say that it can be read and\n"
                    "commented on in the Projects page, under the project's \"Spec\" control.")
        self.assertTrue(module.PROMPT.endswith("needs no skill.\n" + sentence))
        self.assertEqual(module.PROMPT.count("Spec"), 1)
        contract = (ROOT / "docs" / "phase2-contract.md").read_text(encoding="utf-8")
        block = re.search(r"### 10\.3 .*?```\n(.*?)```", contract, re.S).group(1)
        self.assertEqual(block, re.sub(r"\{(\w+)\}", r"<\1>", module.PROMPT) + "\n",
                         "section 10.3 of the contract holds the same text, with <...> for the filled parts")

    def test_prompt_template_ends_with_a_character_the_cli_accepts(self):
        # the real `hermes config set` refuses a value that ends in ] or } (taken for a list/mapping)
        module = load_module()
        self.assertFalse(module.PROMPT.rstrip().endswith(("]", "}")))
        self.assertTrue(module.PROMPT.startswith("This channel"))


class ProjectKey(Base):
    """Contract 12.106: the identity of a project."""

    def setUp(self):
        super().setUp()
        self.module = load_module()
        self.repo = self.make_repo("w", remote="https://github.com/acme/widgets.git")

    def key(self, url="https://github.com/acme/widgets.git", kind="github", board="if-widgets", **change):
        self.git("remote", "set-url", "origin", url, cwd=self.repo)
        with mock.patch.dict(os.environ, self.env, clear=True):
            return self.module.project_key({"path": str(self.repo), "board": board,
                                            "forge": {"type": kind, "owner": "acme", "repo": "widgets"}, **change})

    def test_one_repository_and_board_have_one_key(self):
        expected = key_of("github", "github.com", "acme", "widgets", "if-widgets")
        self.assertRegex(expected, r"^[0-9a-f]{16}$")
        for url in ("https://github.com/acme/widgets.git", "https://github.com/acme/widgets/", "git@github.com:acme/widgets",
                    "https://GitHub.com/Acme/Widgets.git", "git@github.com:ACME/widgets.git",
                    "ssh://git@github.com:22/acme/widgets.git", "https://user:secret@github.com/acme/widgets.git",
                    "https://user:p" + "@ss@github.com/acme/widgets"):
            with self.subTest(url=url):
                self.assertEqual(self.key(url), expected)
        self.assertEqual(self.key(board="IF-Widgets"), expected)
        self.assertEqual(self.key("https://Git.Example.com/Acme/Widgets", "gitea"),
                         self.key("git@git.example.com:acme/widgets.git", "gitea"))

    def test_another_repository_board_host_or_forge_has_another_key(self):
        keys = [self.key(), self.key("https://github.com/acme/gadgets.git"), self.key("https://github.com/globex/widgets.git"),
                self.key(board="if-other"), self.key("https://git.example.com/acme/widgets.git"), self.key(kind="gitea")]
        self.assertEqual(keys, [key_of("github", "github.com", "acme", "widgets", "if-widgets"),
                                key_of("github", "github.com", "acme", "gadgets", "if-widgets"),
                                key_of("github", "github.com", "globex", "widgets", "if-widgets"),
                                key_of("github", "github.com", "acme", "widgets", "if-other"),
                                key_of("github", "git.example.com", "acme", "widgets", "if-widgets"),
                                key_of("gitea", "github.com", "acme", "widgets", "if-widgets")])
        self.assertEqual(len(set(keys)), 6)

    def test_the_key_agrees_with_the_look_at_the_target_before_a_move(self):
        """Two addresses that `same_url` takes for one repository have one key."""
        urls = ("https://git.example.com/acme/widgets.git", "git@git.example.com:acme/widgets", "/srv/a/acme/widgets.git",
                "/srv/a/acme/widgets/", "/srv/b/acme/widgets.git", "https://git.example.com/sub/acme/widgets",
                "file:///srv/a/acme/widgets.git", "https://git.example.com:8443/acme/widgets")
        for one in urls:
            for other in urls:
                with self.subTest(one=one, other=other):
                    self.assertEqual(self.key(one, "gitea") == self.key(other, "gitea"), self.module.same_url(one, other))

    def test_an_entry_that_does_not_give_the_identity_has_no_key(self):
        for change in ({"path": str(self.tmp / "gone")}, {"path": None}, {"forge": None}, {"forge": {}}, {"board": None}, {"board": 7}):
            with self.subTest(change=change):
                self.assertIsNone(self.key(**change))
        self.assertIsNone(self.module.project_key({}))
        self.git("remote", "remove", "origin", cwd=self.repo)
        self.assertIsNone(self.module.project_key({"path": str(self.repo), "board": "b", "forge": {"type": "github"}}))

    def test_list_gives_the_key_and_the_registry_does_not_store_it(self):
        self.add("widgets", "acme", self.repo)
        self.add("gadgets", "acme", self.make_repo("g", remote="https://github.com/acme/gadgets.git"))
        shutil.rmtree(self.tmp / "work" / "g")
        before, (one, two) = self.registry.read_bytes(), self.entries()
        state = {"exists": True, "configured": False, "spec": False, "specStatus": None, "planning": None, "openCards": None}
        self.assertEqual(self.ok("list"), {"projects": [
            {**one, "key": key_of("github", "github.com", "acme", "widgets", "if-widgets"), "state": state},
            {**two, "key": None, "state": {**state, "exists": False}}]})
        self.assertEqual(self.registry.read_bytes(), before)


class ListShowRemove(Base):
    def setUp(self):
        super().setUp()
        self.r1 = self.make_repo("a", remote="https://github.com/acme/a.git")
        self.r2 = self.make_repo("b", remote="https://github.com/globex/b.git")
        self.add("a", "acme", self.r1, "--discord-channel", CHANNEL)
        self.add("b", "globex", self.r2)

    def test_list_and_client_filter(self):
        out = self.ok("list")
        self.assertEqual([p["slug"] for p in out["projects"]], ["a", "b"])
        self.assertNotIn("cards", out["projects"][0])
        self.assertEqual([p["slug"] for p in self.ok("list", "--client", "globex")["projects"]], ["b"])
        self.assertEqual(self.ok("list", "--client", "nobody"), {"projects": []})

    def test_list_without_a_registry_is_empty(self):
        self.registry.unlink()
        self.assertEqual(self.ok("list"), {"projects": []})

    def test_list_cards_counts_by_status_and_null_for_an_unreadable_board(self):
        self.fake_state(cards={"if-a": [{"status": "ready"}, {"status": "ready"}, {"status": "done"}]})
        boards = json.loads(self.state.read_text())["boards"]
        del boards["if-b"]
        self.fake_state(boards=boards)
        out = {p["slug"]: p for p in self.ok("list", "--cards")["projects"]}
        self.assertEqual(out["a"]["cards"], {"ready": 2, "done": 1})
        self.assertIsNone(out["b"]["cards"])

    def test_show(self):
        self.fake_state(cards={"if-a": [{"status": "running"}]})
        out = self.ok("show", "--slug", "a")["project"]
        self.assertEqual((out["slug"], out["cards"], out["exists"]), ("a", {"running": 1}, True))
        shutil.rmtree(self.r1)
        self.assertFalse(self.ok("show", "--slug", "a")["project"]["exists"])

    def test_remove_keeps_the_clone_and_the_board(self):
        out = self.ok("remove", "--slug", "a")
        self.assertEqual(out, {"removed": "a", "boardArchived": False})
        self.assertEqual([p["slug"] for p in self.entries()], ["b"])
        self.assertEqual(self.fake_config(), {})
        self.assertTrue((self.r1 / ".git").is_dir())
        self.assertTrue((self.r1 / ".issue-flow.hermes.local.json").exists())
        self.assertFalse([c for c in self.calls() if c[:3] == ["kanban", "boards", "rm"]])

    def test_remove_never_deletes_a_clone_made_by_add(self):
        bare = self.make_bare("acme", "c")
        out = self.ok("add", "--slug", "c", "--client", "acme", "--clone", str(bare))
        self.ok("remove", "--slug", "c")
        self.assertTrue((Path(out["project"]["path"]) / ".git").is_dir())

    def test_remove_archive_board(self):
        out = self.ok("remove", "--slug", "a", "--archive-board")
        self.assertEqual(out, {"removed": "a", "boardArchived": True})
        self.assertIn(["kanban", "boards", "rm", "if-a"], self.calls())
        self.assertNotIn("--delete", [w for c in self.calls() for w in c])
        self.assertTrue(json.loads(self.state.read_text())["boards"]["if-a"]["archived"])

    def test_remove_archive_board_when_already_archived_does_nothing_more(self):
        self.fake_state(boards={"default": {"slug": "default", "archived": False, "default_workdir": None},
                                "if-a": {"slug": "if-a", "archived": True, "default_workdir": None},
                                "if-b": {"slug": "if-b", "archived": False, "default_workdir": None}})
        out = self.ok("remove", "--slug", "a", "--archive-board")
        self.assertEqual(out, {"removed": "a", "boardArchived": False})
        self.assertFalse([c for c in self.calls() if c[:3] == ["kanban", "boards", "rm"]])

    def test_remove_failure_keeps_the_entry(self):
        self.fake_state(fail=["boards rm"])
        self.fails("remove", "--slug", "a", "--archive-board", text="failed")
        self.assertEqual([p["slug"] for p in self.entries()], ["a", "b"])


class RegistryFile(Base):
    def test_unknown_keys_survive_add_set_remove(self):
        self.registry.parent.mkdir(parents=True)
        self.registry.write_text(json.dumps({"version": 1, "futureTop": {"x": 1}, "projects": [
            {"slug": "old", "client": "acme", "path": "/nope", "board": "if-old", "forge": None,
             "discordChannel": None, "notifyTarget": None, "addedAt": "2026-01-01T00:00:00Z",
             "futureKey": [1, 2]}]}))
        repo = self.make_repo("w", remote="https://github.com/acme/w.git")
        self.add("w", "acme", repo)
        data = json.loads(self.registry.read_text())
        self.assertEqual(data["futureTop"], {"x": 1})
        self.assertEqual(data["projects"][0]["futureKey"], [1, 2])
        self.ok("set", "--slug", "w", "--client", "globex")
        self.ok("remove", "--slug", "w")
        data = json.loads(self.registry.read_text())
        self.assertEqual(data["futureTop"], {"x": 1})
        self.assertEqual([p["slug"] for p in data["projects"]], ["old"])
        self.assertEqual(data["projects"][0]["futureKey"], [1, 2])

    def test_unknown_keys_of_the_edited_entry_survive_set(self):
        repo = self.make_repo("w", remote="https://github.com/acme/w.git")
        self.add("w", "acme", repo)
        data = json.loads(self.registry.read_text())
        data["projects"][0]["extra"] = {"keep": True}
        self.registry.write_text(json.dumps(data))
        self.ok("set", "--slug", "w", "--client", "globex")
        self.assertEqual(self.entries()[0]["extra"], {"keep": True})

    def test_no_temporary_file_is_left_behind(self):
        self.add()
        self.add("b", "acme")
        self.assertEqual(sorted(p.name for p in self.registry.parent.iterdir()), ["projects.json"])

    def test_write_is_atomic_a_failed_rename_leaves_the_old_file_and_no_temp_file(self):
        module = load_module()
        self.registry.parent.mkdir(parents=True)
        self.registry.write_text('{"version": 1, "projects": []}')
        with mock.patch.object(module.os, "replace", side_effect=OSError("disk full")):
            with self.assertRaises(OSError):
                module.write_json_atomic(self.registry, {"version": 1, "projects": [{"slug": "x"}]})
        self.assertEqual(self.registry.read_text(), '{"version": 1, "projects": []}')
        self.assertEqual([p.name for p in self.registry.parent.iterdir()], ["projects.json"])

    def test_write_goes_through_a_temporary_file_in_the_same_directory(self):
        module = load_module()
        seen = []
        real = os.replace
        with mock.patch.object(module.os, "replace", side_effect=lambda a, b: (seen.append((a, b)), real(a, b))):
            module.write_json_atomic(self.registry, {"version": 1, "projects": []})
        self.assertEqual(len(seen), 1)
        self.assertEqual(Path(seen[0][0]).parent, self.registry.parent)
        self.assertEqual(seen[0][1], self.registry)

    def test_registry_directory_and_file_are_created_on_first_add(self):
        self.assertFalse(self.registry.parent.exists())
        self.add()
        self.assertEqual(json.loads(self.registry.read_text())["version"], 1)

    def test_default_home_comes_from_hermes_home_then_dot_hermes(self):
        repo = self.make_repo("w", remote="https://github.com/acme/w.git")
        other = self.tmp / "envhome"
        r = self.cli("add", "--slug", "w", "--client", "a", "--path", str(repo), env={"HERMES_HOME": str(other)},
                     home=False)
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertTrue((other / "issue-flow" / "projects.json").exists())
        repo2 = self.make_repo("w2", remote="https://github.com/acme/w2.git")
        r = self.cli("add", "--slug", "w2", "--client", "a", "--path", str(repo2), home=False)
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertTrue((self.user / ".hermes" / "issue-flow" / "projects.json").exists())

    def test_option_may_follow_the_subcommand(self):
        self.add()
        r = subprocess.run([sys.executable, str(SCRIPT), "list", "--hermes-home", str(self.home)],
                           capture_output=True, text=True, env=self.env)
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(len(json.loads(r.stdout)["projects"]), 1)


OWNED = "projects.py: project 'widgets' is owned by machine 'thebeast'; change it on that machine\n"
NO_MACHINE = "no saved SSH machine '{}' on this host; its status cannot be read here"


class OwnerBase(Base):
    """Helpers for the owner of a project (contract 12.20)."""

    LOCAL = ".issue-flow.hermes.local.json"

    def give_away(self, repo, owner="thebeast"):
        """Make `widgets` owned by `owner` by hand, so that its channel stays bound on this host."""
        data = json.loads(self.registry.read_text())
        data["projects"][0]["owner"] = owner
        self.registry.write_text(json.dumps(data))
        local = repo / self.LOCAL
        local.write_text(json.dumps(dict(json.loads(local.read_text()), owner=owner)))

    def snapshot(self, repo):
        """The bytes of every file a refused command must leave alone."""
        files = [self.registry, self.home / "config.yaml", self.home / "fake-config.json", repo / self.LOCAL,
                 self.home / "issue-flow" / "spec-comments.json"]
        files += sorted(p for p in (repo / "docs" / "specs").rglob("*") if p.is_file())
        return {str(f): f.read_bytes() if f.exists() else None for f in files}


class Owner(OwnerBase):
    def setUp(self):
        super().setUp()
        self.ok("settings", "set", "--key", "discord.guildId", "--value", "3" * 18)
        self.repo = self.make_repo("w", remote="https://github.com/acme/widgets.git")

    def bound(self):
        return self.add("widgets", "acme", self.repo, "--discord-channel", CHANNEL)["project"]

    def local_file(self):
        return json.loads((self.repo / self.LOCAL).read_text())

    def machines(self, *connections):
        (self.home / "gateway-connections.json").write_text(json.dumps(
            {"version": 2, "connections": list(connections)}))

    def refused(self, *args):
        before = self.snapshot(self.repo)
        self.log.unlink(missing_ok=True)
        r = self.cli(*args)
        self.assertEqual((r.returncode, r.stdout, r.stderr), (1, "", OWNED))
        self.assertEqual(self.snapshot(self.repo), before)
        self.assertEqual(self.calls(), [])

    def test_add_writes_the_owner_local(self):
        p = self.add("widgets", "acme", self.repo)["project"]
        expected = {"slug": "widgets", "client": "acme", "path": str(self.repo), "board": "if-widgets",
                    "forge": {"type": "github", "owner": "acme", "repo": "widgets"}, "discordChannel": None,
                    "notifyTarget": None, "addedAt": p["addedAt"], "owner": "local", "hermesProject": "p_fake"}
        self.assertEqual(p, expected)
        self.assertEqual(self.entries(), [expected])
        self.assertEqual(self.local_file(), {"board": "if-widgets"})

    def test_add_removes_an_old_owner_from_the_local_file(self):
        (self.repo / self.LOCAL).write_text('{"owner": "thebeast"}')
        self.add("widgets", "acme", self.repo)
        self.assertEqual(self.local_file(), {"board": "if-widgets"})

    def test_list_and_show_print_local_for_an_entry_without_the_key_and_write_nothing(self):
        stored = {"slug": "widgets", "client": "acme", "path": str(self.tmp / "gone"), "board": "if-widgets",
                  "forge": None, "discordChannel": None, "notifyTarget": None, "addedAt": "2026-01-01T00:00:00Z"}
        self.registry.parent.mkdir(parents=True, exist_ok=True)
        self.registry.write_text(json.dumps({"version": 1, "projects": [stored]}))
        before = self.registry.read_bytes()
        state = {"exists": False, "configured": False, "spec": False, "specStatus": None, "planning": None, "openCards": None}
        self.assertEqual(self.ok("list"), {"projects": [dict(stored, owner="local", key=None, state=state)]})
        self.assertEqual(self.ok("show", "--slug", "widgets"),
                         {"project": dict(stored, owner="local", cards=None, exists=False, state=state)})
        self.assertEqual(self.registry.read_bytes(), before)

    def test_list_and_show_print_the_other_owner(self):
        self.bound()
        self.give_away(self.repo)
        before = self.registry.read_bytes()
        self.assertEqual(self.ok("list")["projects"][0]["owner"], "thebeast")
        self.assertEqual(self.ok("show", "--slug", "widgets")["project"]["owner"], "thebeast")
        self.assertEqual(self.registry.read_bytes(), before)

    def test_set_client_is_refused(self):
        self.bound()
        self.give_away(self.repo)
        self.refused("set", "--slug", "widgets", "--client", "globex")

    def test_set_discord_channel_is_refused(self):
        self.bound()
        self.give_away(self.repo)
        self.refused("set", "--slug", "widgets", "--discord-channel", CHANNEL2)

    def test_set_notify_target_is_refused(self):
        self.bound()
        self.give_away(self.repo)
        self.refused("set", "--slug", "widgets", "--notify-target", "discord:5")

    def test_remove_is_refused_also_with_archive_board(self):
        self.bound()
        self.give_away(self.repo)
        self.refused("remove", "--slug", "widgets")
        self.refused("remove", "--slug", "widgets", "--archive-board")

    def test_add_of_a_slug_owned_elsewhere_names_the_owner(self):
        self.bound()
        self.give_away(self.repo)
        other = self.make_repo("other", remote="https://github.com/acme/other.git")
        before = self.snapshot(self.repo)
        err = self.fails("add", "--slug", "widgets", "--client", "acme", "--path", str(other))
        self.assertEqual(err, "projects.py: project 'widgets' already exists and is owned by machine 'thebeast'\n")
        self.assertEqual(self.snapshot(self.repo), before)

    def test_set_owner_moves_the_three_writes_away_and_back_and_is_safe_to_repeat(self):
        other = {"name": "someone-else", "platform": "discord", "chat_id": "1", "profile": "foo"}
        store = self.home / "fake-config.json"
        store.write_text(json.dumps({"gateway.profile_routes": [other], "discord.free_response_channels": "111,222"}))
        (self.home / "config.yaml").write_text("discord:\n  channel_prompts:\n    '999': |\n      keep me\n")
        entry = self.bound()
        bound_config = (self.config_text(), json.loads(store.read_text()))
        warning = NO_MACHINE.format("thebeast")
        self.refuse_routes()
        gateway = GATEWAY
        away = dict(entry, owner="thebeast", discordIgnored=True)

        out = self.ok("set", "--slug", "widgets", "--owner", "thebeast")
        self.assertEqual(out, {"project": away, "gateway": gateway, "warnings": [warning]})
        self.assertEqual(self.entries(), [away])
        self.assertEqual(json.loads(store.read_text()),
                         {"gateway.profile_routes": [other], "discord.free_response_channels": "111,222",
                          "discord.ignored_channels": CHANNEL})
        self.assertEqual(self.config_text(), "discord:\n  channel_prompts:\n    '999': |\n      keep me\n")
        self.assertEqual(self.local_file(), {"board": "if-widgets", "notifyTarget": f"discord:{CHANNEL}",
                                             "owner": "thebeast"})
        state = self.snapshot(self.repo)
        out = self.ok("set", "--slug", "widgets", "--owner", "thebeast")
        self.assertEqual(out, {"project": away, "warnings": [warning]})
        self.assertEqual(self.snapshot(self.repo), state)

        out = self.ok("set", "--slug", "widgets", "--owner", "local")
        self.assertEqual(out, {"project": entry, "gateway": gateway, "warnings": [NO_TOKEN]})
        self.assertEqual(self.entries(), [entry])
        self.assertEqual((self.config_text(), json.loads(store.read_text())), bound_config)
        self.assertEqual(self.local_file(), {"board": "if-widgets", "notifyTarget": f"discord:{CHANNEL}"})
        state = self.snapshot(self.repo)
        self.assertEqual(self.ok("set", "--slug", "widgets", "--owner", "local"), {"project": entry, "warnings": [NO_TOKEN]})
        self.assertEqual(self.snapshot(self.repo), state)

    def test_set_owner_keeps_the_local_file_untracked(self):
        self.bound()
        (self.repo / self.LOCAL).unlink()
        (self.repo / ".git" / "info" / "exclude").write_text("")
        self.ok("set", "--slug", "widgets", "--owner", "thebeast")
        self.assertEqual(self.local_file(), {"board": "if-widgets", "notifyTarget": f"discord:{CHANNEL}",
                                             "owner": "thebeast"})
        self.assertEqual(self.git("status", "--porcelain", cwd=self.repo), "")

    def test_set_owner_without_a_clone_stores_the_owner(self):
        self.bound()
        shutil.rmtree(self.repo)
        self.ok("set", "--slug", "widgets", "--owner", "thebeast")
        self.assertEqual(self.entries()[0]["owner"], "thebeast")
        self.assertFalse(self.repo.exists())
        self.ok("set", "--slug", "widgets", "--owner", "local")
        self.assertEqual(self.entries()[0]["owner"], "local")
        self.assertFalse(self.repo.exists())

    def test_a_failed_config_write_keeps_the_old_owner(self):
        self.bound()
        before = self.snapshot(self.repo)
        self.fake_state(fail=["config unset"])
        self.fails("set", "--slug", "widgets", "--owner", "thebeast", text="put back")
        self.assertEqual(self.snapshot(self.repo), before)

    def test_a_bad_local_file_stops_set_owner_before_config_yaml_changes(self):
        self.bound()
        (self.repo / self.LOCAL).write_text("[1]")
        before = self.snapshot(self.repo)
        self.fails("set", "--slug", "widgets", "--owner", "thebeast", text="is not a JSON object")
        self.assertEqual(self.snapshot(self.repo), before)

    def test_set_owner_stands_alone(self):
        self.bound()
        before = self.snapshot(self.repo)
        for option, value in (("--client", "globex"), ("--discord-channel", CHANNEL2), ("--notify-target", "none")):
            err = self.fails("set", "--slug", "widgets", "--owner", "thebeast", option, value)
            self.assertEqual(err, "projects.py: give --owner without other options\n")
        self.assertEqual(self.snapshot(self.repo), before)

    def test_a_machine_id_that_breaks_the_pattern_is_refused(self):
        self.bound()
        before = self.snapshot(self.repo)
        for value in ("", "a b", "-a", ".a", "a/b", "a" * 65, "a\n"):
            r = self.cli("set", "--slug", "widgets", f"--owner={value}")
            self.assertEqual((r.returncode, r.stderr), (
                1, f"projects.py: machine id {value!r} is not valid: use [A-Za-z0-9][A-Za-z0-9._-]{{0,63}}\n"))
        self.assertEqual(self.snapshot(self.repo), before)
        self.ok("set", "--slug", "widgets", "--owner", "A" + "a._-" * 15 + "abc")     # 64 characters

    def test_a_saved_ssh_machine_gives_no_warning(self):
        self.bound()
        self.machines({"id": "thebeast", "kind": "ssh", "label": "The Beast", "host": "10.0.0.2"})
        out = self.ok("set", "--slug", "widgets", "--owner", "thebeast")
        self.assertNotIn("warnings", out)
        out = self.ok("set", "--slug", "widgets", "--owner", "aibox")
        self.assertEqual(out["warnings"], [NO_MACHINE.format("aibox")])
        self.assertEqual(self.entries()[0]["owner"], "aibox")

    def test_load_machines_reads_only_usable_ssh_entries(self):
        module = load_module()
        self.assertEqual(module.load_machines(self.home), [])
        self.machines({"id": "local", "kind": "local", "label": "This device"},
                      {"id": "box", "kind": "ssh", "label": "Box", "host": "10.0.0.2", "user": "will", "port": 2222,
                       "keyPath": "~/.ssh/id", "remoteHermesPath": "/opt/hermes"},
                      {"kind": "ssh", "host": "bare.example"},
                      {"id": "evil", "kind": "ssh", "host": "-oProxyCommand=x"},
                      {"id": "evil2", "kind": "ssh", "host": "h", "user": "a b"}, "junk")
        self.assertEqual(module.load_machines(self.home), [
            {"id": "box", "label": "Box", "host": "10.0.0.2", "user": "will", "port": 2222, "key": "~/.ssh/id",
             "hermes": "/opt/hermes"},
            {"id": "bare.example", "label": "bare.example", "host": "bare.example", "user": "", "port": None,
             "key": "", "hermes": ""}])
        for text in ("{not json", "[1]", '{"connections": 5}'):
            (self.home / "gateway-connections.json").write_text(text)
            self.assertEqual(module.load_machines(self.home), [], text)


OWNED_HERE = "projects.py: project 'widgets' is owned by this machine; use show\n"
NOT_SAVED = "projects.py: no saved SSH machine 'thebeast' on this host\n"
BEGIN, END = "<!-- issue-flow:begin @bot -->", "<!-- issue-flow:end @bot -->"


class RemoteBase(OwnerBase):
    """`widgets` is owned by machine `thebeast`. The fake `ssh` runs its command here, with the state of
    another machine (contract 12.21)."""

    BOX = {"id": "thebeast", "kind": "ssh", "label": "The Beast", "host": "10.0.0.2", "user": "will",
           "port": 2222, "keyPath": "~/.ssh/beast_key", "remoteHermesPath": str(FIX / "hermes")}

    def setUp(self):
        super().setUp()
        (FIX / "ssh").chmod(0o755)
        self.ssh_log = self.tmp / "ssh.log"
        self.remote_state = self.tmp / "remote-state.json"
        self.remote_log = self.tmp / "remote-hermes.log"
        self.remote_bin = self.tmp / "remote-bin"
        self.remote_bin.mkdir()
        (self.remote_bin / "python3").symlink_to(sys.executable)
        self.env.update(ISSUE_FLOW_SSH_BIN=str(FIX / "ssh"), FAKE_SSH_LOG=str(self.ssh_log),
                        FAKE_SSH_HOME=str(self.tmp / "remote-home"), FAKE_SSH_STATE=str(self.remote_state),
                        FAKE_SSH_HERMES_LOG=str(self.remote_log), FAKE_SSH_PATH=str(self.remote_bin))
        for key in ("FAKE_SSH_MODE", "FAKE_GH_ISSUES", "FAKE_GH_STDOUT", "FAKE_GH_STATE"):
            self.env.pop(key, None)
        self.repo = self.make_repo("w", remote="https://github.com/acme/widgets.git")
        self.add("widgets", "acme", self.repo)
        self.give_away(self.repo)
        self.machines(self.BOX)
        self.remote_board([])

    def machines(self, *connections):
        (self.home / "gateway-connections.json").write_text(json.dumps(
            {"version": 2, "connections": list(connections)}))

    def remote_board(self, cards, board="if-widgets"):
        self.remote_state.write_text(json.dumps(
            {"boards": {board: {"slug": board, "archived": False}}, "cards": {board: cards}}))

    def set_entry(self, **changes):
        data = json.loads(self.registry.read_text())
        data["projects"][0].update(changes)
        self.registry.write_text(json.dumps(data))

    def ssh_calls(self):
        return [json.loads(l) for l in self.ssh_log.read_text().splitlines()] if self.ssh_log.exists() else []

    def status(self):
        out = self.ok("remote-status", "--slug", "widgets")
        self.assertRegex(out["fetchedAt"], r"^\d{4}-\d\d-\d\dT\d\d:\d\d:\d\dZ$")
        return out

    def expected(self, fetched, **changes):
        return dict({"slug": "widgets", "owner": "thebeast", "ok": True, "error": None, "fetchedAt": fetched,
                     "counts": {}, "cards": [], "digest": None, "digestError": None}, **changes)


class Hold(OwnerBase):
    """`set --hold` and `--release-hold` (contract 12.189): the entry, the local file, the prompt and the
    pinned message."""

    SINCE = r"^\d{4}-\d\d-\d\dT\d\d:\d\d:\d\dZ$"
    ID = "500000000000000001"           # the first message of the fake

    def setUp(self):
        super().setUp()
        self.discord = FakeDiscord()        # with a token, `set` writes the pinned message and its record
        self.addCleanup(self.discord.stop)
        self.env.update(DISCORD_BOT_TOKEN=TOKEN, ISSUE_FLOW_DISCORD_API=self.discord.url)
        self.ok("settings", "set", "--key", "discord.guildId", "--value", "3" * 18, "--key", "machineName",
                "--value", "box")
        self.repo = self.make_repo("w", remote="https://github.com/acme/widgets.git")
        self.entry = self.add("widgets", "acme", self.repo, "--discord-channel", CHANNEL)["project"]
        self.prompt = self.prompt_now()
        self.local = {"board": "if-widgets", "notifyTarget": f"discord:{CHANNEL}"}

    def prompt_now(self):
        return self.fake_config()[f"discord.channel_prompts.{CHANNEL}"]

    def assert_state(self, hold):
        """The whole entry, local file, prompt and pinned message, with this hold or without one."""
        entry, local, prompt = dict(self.entry), dict(self.local), self.prompt
        message = guide_message("thread", folder=str(self.repo), hold=hold and hold["reason"])
        entry["discordGuide"] = {
            "message": self.ID, "hash": guide_mark(message),
            "topic": "widgets (acme): the PM of this project answers here. Name the bot and write your question "
                     "to start a thread."}
        if hold:
            entry["hold"], local["hold"], local["slug"] = hold, hold, "widgets"
            prompt += (f"\nThis project is ON HOLD: {hold['reason']}. Answer questions. Start no card and no run, "
                       f"merge nothing and deploy nothing. {hold['by']} releases the hold.")
        self.assertEqual(self.entries(), [entry])
        self.assertEqual(json.loads((self.repo / self.LOCAL).read_text()), local)
        self.assertEqual(self.prompt_now(), prompt)
        self.assertEqual(timeless(self.discord.messages[self.ID]["content"]), message)

    def stored_since(self):
        since = self.entries()[0]["hold"]["since"]
        self.assertRegex(since, self.SINCE)
        return since

    def test_a_hold_and_its_release_without_a_name(self):
        out = self.ok("set", "--slug", "widgets", "--hold", "the audit runs")
        hold = {"reason": "the audit runs", "by": "the operator", "since": self.stored_since()}
        self.assertEqual(out["project"]["hold"], hold)
        self.assert_state(hold)
        self.assertNotIn("hold", self.ok("set", "--slug", "widgets", "--release-hold")["project"])
        self.assert_state(None)

    def test_a_hold_with_a_name(self):
        self.ok("set", "--slug", "widgets", "--hold", "x" * 300, "--hold-by", "y" * 80)
        self.assert_state({"reason": "x" * 300, "by": "y" * 80, "since": self.stored_since()})

    def test_a_second_hold_writes_the_new_reason_and_keeps_since(self):
        self.ok("set", "--slug", "widgets", "--hold", "one", "--hold-by", "Ada")
        data = json.loads(self.registry.read_text())
        data["projects"][0]["hold"]["since"] = "2026-12-01T00:00:00Z"
        self.registry.write_text(json.dumps(data))
        self.ok("set", "--slug", "widgets", "--hold", "two")
        self.assert_state({"reason": "two", "by": "the operator", "since": "2026-12-01T00:00:00Z"})

    def test_a_release_without_a_hold_changes_nothing(self):
        before = self.snapshot(self.repo)
        self.log.unlink()
        out = self.ok("set", "--slug", "widgets", "--release-hold")
        self.assertEqual(out, {"project": self.entries()[0]})
        self.assertEqual(self.snapshot(self.repo), before)
        self.assertEqual(self.calls(), [])

    def test_another_change_keeps_the_hold(self):
        self.ok("set", "--slug", "widgets", "--hold", "the audit runs")
        hold = self.entries()[0]["hold"]
        self.ok("set", "--slug", "widgets", "--notify-target", f"discord:{CHANNEL}")
        self.assert_state(hold)

    def test_a_binding_that_fails_leaves_the_project_held_and_releasable(self):
        broken = (self.home / "config.yaml").read_text()
        (self.home / "config.yaml").write_text("discord:\n\tchannel_prompts:\n")
        r = self.cli("set", "--slug", "widgets", "--hold", "the audit runs")
        self.assertEqual(r.returncode, 1, r.stdout)
        hold = self.entries()[0]["hold"]
        self.assertEqual(json.loads((self.repo / self.LOCAL).read_text())["hold"], hold)
        (self.home / "config.yaml").write_text(broken)
        self.ok("set", "--slug", "widgets", "--release-hold")
        self.assert_state(None)

    def refused(self, text, *args, env=None):
        before = self.snapshot(self.repo)
        self.log.unlink(missing_ok=True)
        r = self.cli("set", "--slug", "widgets", *args, env=env)
        self.assertEqual((r.returncode, r.stdout, r.stderr), (1, "", f"projects.py: {text}\n"))
        self.assertEqual(self.snapshot(self.repo), before)
        self.assertEqual(self.calls(), [])

    def can_hold_and_cannot_release(self, card):
        self.ok("set", "--slug", "widgets", "--hold", "the audit runs", "--hold-by", "Ada", env=card)
        self.refused("a card cannot release the hold of widgets; Ada does it in a normal session",
                     "--release-hold", env=card)

    def test_a_card_cannot_release_a_hold_and_can_set_one(self):
        for card in CARD_MARKS:
            with self.subTest(card=card):
                self.can_hold_and_cannot_release(card)

    def test_a_card_cannot_release_without_a_hold_either(self):
        for card in CARD_MARKS:
            with self.subTest(card=card):
                self.refused("a card cannot release the hold of widgets; the operator does it in a normal session",
                             "--release-hold", env=card)

    def test_a_blank_mark_is_no_card(self):
        self.ok("set", "--slug", "widgets", "--hold", "the audit runs")
        self.ok("set", "--slug", "widgets", "--release-hold", env=BLANK_MARKS)
        self.assert_state(None)

    @unittest.skipUnless(shutil.which("hermes"), "the real `hermes` CLI is not on PATH")
    def test_the_terminal_of_a_card_in_the_real_hermes_cannot_release_a_hold(self):
        self.can_hold_and_cannot_release(env_of_a_card_terminal(self.home, self.user))

    def test_the_refusals_of_wrong_options_and_values(self):
        reason = "--hold takes a reason of 1 to 300 characters, with no line break"
        name = "--hold-by takes a name of 1 to 80 characters, with no line break"
        self.refused("--hold and --release-hold exclude each other", "--hold", "x", "--release-hold")
        self.refused("--hold-by goes with --hold", "--hold-by", "Ada")
        self.refused("give --owner without other options", "--hold", "x", "--owner", "thebeast")
        self.refused("give --owner without other options", "--release-hold", "--owner", "thebeast")
        for value in ("", "  ", "x" * 301, "one\ntwo", "one\rtwo", "one\n"):
            with self.subTest(reason=value):
                self.refused(reason, "--hold", value)
        for value in ("", "y" * 81, "one\ntwo"):
            with self.subTest(name=value):
                self.refused(name, "--hold", "x", "--hold-by", value)

    def test_a_project_of_another_machine_is_refused(self):
        self.give_away(self.repo)
        self.refused("project 'widgets' is owned by machine 'thebeast'; change it on that machine", "--hold", "x")

    def test_list_and_show_have_the_key_only_with_a_hold(self):
        def keys():
            return ("hold" in self.ok("list")["projects"][0], "hold" in self.ok("show", "--slug", "widgets")["project"])

        self.assertEqual(keys(), (False, False))
        self.ok("set", "--slug", "widgets", "--hold", "the audit runs")
        hold = self.entries()[0]["hold"]
        self.assertEqual(self.ok("list")["projects"][0]["hold"], hold)
        self.assertEqual(self.ok("show", "--slug", "widgets")["project"]["hold"], hold)
        self.ok("set", "--slug", "widgets", "--release-hold")
        self.assertEqual(keys(), (False, False))


class RemoteHold(RemoteBase):
    """`remote-status` says what the owner has on hold (contract 12.189)."""

    HOLD = {"reason": "the audit runs", "by": "the operator", "since": "2027-01-01T00:00:00Z"}

    def there(self, **entry):
        """The registry of the other machine."""
        folder = self.tmp / "remote-home" / "issue-flow"
        folder.mkdir(parents=True, exist_ok=True)
        (folder / "projects.json").write_text(json.dumps(
            {"version": 1, "projects": [dict({"slug": "widgets", "board": "if-widgets"}, **entry)]}))

    def test_the_hold_of_the_owner_is_there(self):
        self.there(hold=self.HOLD)
        out = self.status()
        self.assertEqual(out, self.expected(out["fetchedAt"], hold=self.HOLD))

    def test_an_owner_without_a_hold_wins_over_an_old_one_here(self):
        self.there()
        self.set_entry(hold=self.HOLD)
        out = self.status()
        self.assertEqual(out, self.expected(out["fetchedAt"]))

    def test_without_an_entry_there_the_entry_here_counts(self):
        self.set_entry(hold=self.HOLD)
        out = self.status()
        self.assertEqual(out, self.expected(out["fetchedAt"], hold=self.HOLD))


class LaterMoveOfTheOtherMachine(Base):
    """Contract 12.109, with two homes. Each one is a machine that calls the other one through the fake `ssh`."""

    def setUp(self):
        super().setUp()
        (FIX / "ssh").chmod(0o755)
        self.ssh_log, path = self.tmp / "ssh.log", self.tmp / "remote-bin"
        path.mkdir()
        (path / "python3").symlink_to(sys.executable)
        (path / "git").symlink_to(shutil.which("git"))
        self.env.update(ISSUE_FLOW_SSH_BIN=str(FIX / "ssh"), FAKE_SSH_LOG=str(self.ssh_log), FAKE_SSH_PATH=str(path))
        self.env.pop("FAKE_SSH_MODE", None)
        self.origin = self.make_bare()
        for name, other in (("laptop", "thebeast"), ("thebeast", "laptop")):
            home = self.tmp / name
            (home / "profiles" / "if-pm").mkdir(parents=True)
            (home / "issue-flow").mkdir()
            shutil.copy(SCRIPT, home / "issue-flow" / "projects.py")
            (home / "gateway-connections.json").write_text(json.dumps({"version": 2, "connections": [
                {"id": other, "kind": "ssh", "label": other, "host": f"{other}.example",
                 "remoteHermesPath": str(FIX / "hermes")}]}))
            self.on(name, "settings", "set", "--key", "dataDir", "--value", str(self.tmp / f"{name}-src"))
        self.on("laptop", "add", "--slug", "widgets", "--client", "acme", "--clone", str(self.origin))

    def run_on(self, name, *args):
        """Run a command on one of the two machines. Its `ssh` reaches the other one."""
        other = "thebeast" if name == "laptop" else "laptop"
        return subprocess.run(
            [sys.executable, str(SCRIPT), "--hermes-home", str(self.tmp / name), *args],
            capture_output=True, text=True, cwd=str(self.tmp),
            env=dict(self.env, FAKE_HERMES_STATE=str(self.tmp / f"{name}.json"), FAKE_HERMES_LOG=str(self.tmp / f"{name}.log"),
                     FAKE_SSH_HOME=str(self.tmp / other), FAKE_SSH_STATE=str(self.tmp / f"{other}.json"),
                     FAKE_SSH_HERMES_LOG=str(self.tmp / f"{other}.log")))

    def on(self, name, *args):
        r = self.run_on(name, *args)
        self.assertEqual((r.returncode, r.stderr), (0, ""))
        return json.loads(r.stdout)

    def status(self, name):
        return self.on(name, "transfer-status", "--slug", "widgets")

    def record(self, name, kind):
        return json.loads((self.tmp / name / "issue-flow" / "transfers" / f"widgets.{kind}.json").read_text())

    def owners(self):
        """The owner of the project in the registry of each machine."""
        return [json.loads((self.tmp / name / "issue-flow" / "projects.json").read_text())["projects"][0]["owner"]
                for name in ("laptop", "thebeast")]

    def photo(self):
        """The bytes of each file of both machines and of `origin`."""
        roots = [self.tmp / name for name in ("laptop", "thebeast", "laptop-src", "thebeast-src")] + [self.origin]
        files = [path for root in roots for path in root.rglob("*") if path.is_file()]
        files += [self.tmp / "laptop.json", self.tmp / "thebeast.json", self.ssh_log]
        return {str(path): path.read_bytes() for path in files}

    def fails_in_take(self):
        """laptop moves the project to thebeast, and the step `take` fails there. Gives the state on laptop."""
        state = self.tmp / "thebeast.json"
        before = json.loads(state.read_text()) if state.exists() else {}
        state.write_text(json.dumps({**before, "fail": ["boards set-default-workdir"]}))
        r = self.run_on("laptop", "transfer", "--slug", "widgets", "--to", "thebeast")
        self.assertEqual((r.returncode, r.stdout), (1, ""))
        state.write_text(json.dumps({**json.loads(state.read_text()), "fail": []}))
        stored = self.status("laptop")
        self.assertEqual((stored["state"], stored["step"], stored["from"], stored["to"]), ("failed", "take", "local", "thebeast"))
        self.assertEqual(r.stderr, f"projects.py: {stored['message']}\n")
        return stored

    def test_a_later_move_of_the_other_machine_ends_the_older_failure(self):
        run = self.fails_in_take()["run"]
        self.on("thebeast", "transfer", "--slug", "widgets", "--from", "laptop", "--as", "thebeast")
        self.assertEqual(self.owners(), ["thebeast", "local"])
        # `last` is the record of the move that the other machine called (contract 12.190).
        self.assertEqual(self.status("laptop"), {"slug": "widgets", "state": "none", "last": self.record("laptop", "given")})
        self.on("thebeast", "transfer", "--slug", "widgets", "--to", "laptop")
        self.assertEqual(self.owners(), ["local", "laptop"])
        self.assertEqual(self.status("laptop"),
                         {"slug": "widgets", "state": "none", "last": self.record("laptop", "received")})
        # The machine that called both moves keeps the state of the last one.
        stored = self.status("thebeast")
        self.assertEqual((stored["state"], stored["from"], stored["to"]), ("done", "local", "laptop"))

        before = self.photo()
        r = self.run_on("laptop", "transfer", "--slug", "widgets", "--to", "thebeast", "--continue", "--run", run)
        self.assertEqual((r.returncode, r.stdout, r.stderr),
                         (1, "", "projects.py: another move of widgets ran in the meantime, so nothing was moved\n"))
        self.assertEqual(self.photo(), before)
        self.assertEqual(self.owners(), ["local", "laptop"])

    def test_a_failure_without_a_later_move_keeps_its_state_and_goes_on(self):
        stored = self.fails_in_take()
        self.assertEqual(self.status("laptop"), stored)
        out = self.on("laptop", "transfer", "--slug", "widgets", "--to", "thebeast", "--continue", "--run", stored["run"])
        self.assertEqual((out["from"], out["to"]), ("local", "thebeast"))
        self.assertEqual(self.owners(), ["thebeast", "local"])
        self.assertEqual(self.status("laptop")["state"], "done")


class LeftoversBase(OwnerBase):
    """A project that `thebeast` owns, with its clone and one retired board on this machine (contract 12.191)."""

    KEPT = "projects.py: nothing was removed: "
    ONLY = KEPT + "these things are only on this machine: {}\n"
    AGAIN = "; run the same command again to continue\n"
    DONE = {"slug": "widgets", "owner": "thebeast", "clone": None, "worktrees": [], "branches": [], "stashes": 0,
            "changed": [], "boards": [], "only": []}

    def setUp(self):
        super().setUp()
        self.maxDiff = None
        self.origin = self.make_bare()
        self.repo = self.tmp / "src" / "widgets"
        self.ok("add", "--slug", "widgets", "--client", "acme", "--clone", str(self.origin), "--dest", str(self.repo),
                "--no-discord")
        self.give_away(self.repo)
        with open(self.repo / ".git" / "info" / "exclude", "a") as handle:
            handle.write(".env\n.worktrees/\nbuild/\n")
        self.boards = self.home / "kanban" / "boards"
        self.retired = self.retire("if-widgets-1700000000", [card(1, "done", 10), card(2, "blocked", 20)])
        (self.boards / "if-widgets").mkdir()
        (self.boards / "if-widgets" / "board.json").write_text('{"slug": "if-widgets", "archived": true}')
        self.backups = self.home / "issue-flow" / "backups"

    def retire(self, name, cards):
        """A retired board of this name with one attachment."""
        folder = self.boards / "_archived" / name
        make_board_file(folder / "kanban.db", cards)
        (folder / "board.json").write_text('{"slug": "if-widgets", "archived": false}')
        (folder / "attachments" / "t_1").mkdir(parents=True)
        (folder / "attachments" / "t_1" / "note.txt").write_text("a note\n")
        return folder

    def workspace(self, number="t_2", text="12345"):
        folder = self.retired / "workspaces" / number
        folder.mkdir(parents=True)
        (folder / "report.md").write_text(text)
        return folder

    def commit(self, text, cwd=None):
        self.git("commit", "-q", "--allow-empty", "-m", text, cwd=cwd or self.repo)
        return self.git("rev-parse", "HEAD", cwd=cwd or self.repo).strip()

    def branch(self, name):
        """A branch with one commit that `origin` lacks. `main` stays checked out."""
        self.git("switch", "-q", "-c", name, "main", cwd=self.repo)
        commit = self.commit(f"work on {name}")
        self.git("switch", "-q", "main", cwd=self.repo)
        return commit

    def worktree(self, name="five", *options):
        tree = self.repo / ".worktrees" / name
        self.git("worktree", "add", "-q", *(options or ("-b", f"issue/{name}")), str(tree), "main", cwd=self.repo)
        return tree

    def files(self):
        """Each path of both homes, the clone and `origin`: the bytes of a file, the target of a link."""
        out = {}
        for root in (self.tmp / "src", self.home, self.origin, self.user):
            for path in root.rglob("*"):
                out[str(path)] = os.readlink(path) if path.is_symlink() else path.read_bytes() if path.is_file() else None
        return out

    def size(self, folder):
        return sum(path.lstat().st_size for path in folder.rglob("*") if path.is_symlink() or not path.is_dir())

    def board_row(self, folder=None, cards=2, workspaces=()):
        folder = folder or self.retired
        return {"path": str(folder), "bytes": self.size(folder), "cards": cards, "workspaces": list(workspaces)}

    def main_row(self):
        return {"name": "main", "commit": self.git("rev-parse", "main", cwd=self.repo).strip(), "onOrigin": True}

    def look(self, **kw):
        """`leftovers`, which changes no file."""
        before = self.files()
        out = self.ok("leftovers", "--slug", "widgets", **kw)
        self.assertEqual(self.files(), before)
        return out

    def refused(self, text, *options, **kw):
        """`--clear` ends with exit code 1 and the whole `text`, and no file changes. The lock file of a move may be new."""
        before = self.files()
        r = self.cli("leftovers", "--slug", "widgets", "--clear", *options, **kw)
        self.assertEqual((r.returncode, r.stdout, r.stderr), (1, "", text))
        after = self.files()
        for state in (before, after):
            state.pop(str(self.home / "issue-flow" / "transfer-widgets.lock"), None)
        self.assertEqual(after, before)

    def clear(self, *options, **kw):
        return self.ok("leftovers", "--slug", "widgets", "--clear", *options, **kw)

    def archive(self):
        """The one backup, as {name: bytes}."""
        (file,) = self.backups.iterdir()
        with tarfile.open(file) as archive:
            return file, {member.name: archive.extractfile(member).read() for member in archive}

    def assert_cleared(self):
        self.assertFalse(self.repo.exists())
        self.assertEqual([path.name for path in self.repo.parent.iterdir()], [])
        self.assertEqual(list((self.boards / "_archived").iterdir()), [])
        self.assertEqual([path.name for path in (self.boards / "if-widgets").iterdir()], ["board.json"])
        self.assertFalse((self.home / "issue-flow" / "clearing-widgets.json").exists())

    def module_says(self, *options, **changes):
        """Run `--clear` in this process with `changes` in the module. Gives (exit code, stderr)."""
        module, err, code = load_module(), io.StringIO(), 0
        with mock.patch.dict(os.environ, self.env, clear=True), contextlib.redirect_stderr(err), \
                contextlib.redirect_stdout(io.StringIO()), contextlib.ExitStack() as stack:
            for name, value in changes.items():
                stack.enter_context(mock.patch.object(module, name, value(module)))
            try:
                module.main(["--hermes-home", str(self.home), "leftovers", "--slug", "widgets", "--clear", *options])
            except SystemExit as stop:
                code = stop.code
        return code, err.getvalue()


class Leftovers(LeftoversBase):
    """`leftovers` only reads."""

    def test_the_whole_list(self):
        tree = self.worktree()
        (tree / "README.md").write_text("changed\n")
        (tree / "draft.md").write_text("new\n")
        here = self.branch("issue/6-here")
        there = self.branch("issue/7-there")
        self.git("push", "-q", "origin", "issue/7-there:refs/heads/other-name", cwd=self.repo)
        (self.repo / "README.md").write_text("stashed\n")
        self.git("stash", "-q", cwd=self.repo)
        (self.repo / ".env").write_text("SECRET=1\n")
        (self.repo / "notes.txt").write_text("new\n")
        self.workspace()
        (self.retired / "workspaces" / "t_1").mkdir()
        main = self.main_row()
        out = self.look()
        self.assertEqual(out, {
            "slug": "widgets", "owner": "thebeast", "clone": {"path": str(self.repo), "bytes": self.size(self.repo)},
            "worktrees": [{"path": str(tree), "branch": "issue/five", "changed": 2, "onOrigin": True}],
            "branches": [{"name": "issue/6-here", "commit": here, "onOrigin": False},
                         {"name": "issue/7-there", "commit": there, "onOrigin": True},
                         {"name": "issue/five", "commit": main["commit"], "onOrigin": True}, main],
            "stashes": 1, "changed": ["notes.txt", "ignored: .env"],
            "boards": [self.board_row(workspaces=[{"card": "t_1", "bytes": 0}, {"card": "t_2", "bytes": 5}])],
            "only": ["commits on branch issue/6-here", "1 stashes", f"1 changed files in {self.repo}",
                     f"2 changed files in {tree}", f"1 ignored files in {self.repo}", "the workspace of card t_2 (5 B)"]})
        self.assertNotIn("SECRET", json.dumps(out))

    def test_only_is_empty_when_nothing_would_be_lost(self):
        self.worktree()
        out = self.look()
        self.assertEqual((out["only"], out["changed"], "warnings" in out), ([], [], False))

    def test_a_branch_that_origin_does_not_have_any_more_is_only_here(self):
        """The remote-tracking branch of the clone still names the commit."""
        self.branch("issue/8-merged")
        self.git("push", "-q", "-u", "origin", "issue/8-merged", cwd=self.repo)
        self.assertEqual(self.look()["only"], [])
        self.git("update-ref", "-d", "refs/heads/issue/8-merged", cwd=self.origin)
        self.assertEqual(self.look()["only"], ["commits on branch issue/8-merged"])

    def test_commits_without_a_branch_are_named(self):
        tree = self.worktree("loose", "--detach")
        self.commit("loose", tree)
        commit = self.branch("issue/9-x")
        self.git("tag", "v1", commit, cwd=self.repo)
        self.git("branch", "-D", "issue/9-x", cwd=self.repo)
        self.git("tag", "v0", "main", cwd=self.repo)
        out = self.look()
        self.assertEqual(out["only"], ["commits on ref refs/tags/v1", f"commits of the detached worktree {tree}"])
        self.assertEqual(out["worktrees"], [{"path": str(tree), "branch": None, "changed": 0, "onOrigin": False}])
        self.git("push", "-q", "origin", "v1", cwd=self.repo)
        self.assertEqual(self.look()["only"], [f"commits of the detached worktree {tree}"])
        self.git("tag", "-a", "-m", "the notes", "v2", "main", cwd=self.repo)     # its text is only here
        self.assertEqual(self.look()["only"], ["commits on ref refs/tags/v2", f"commits of the detached worktree {tree}"])

    def test_a_stash_without_its_reflog_counts(self):
        (self.repo / "README.md").write_text("stashed\n")
        self.git("stash", "-q", cwd=self.repo)
        self.git("reflog", "expire", "--expire=now", "--all", cwd=self.repo)
        self.assertEqual(self.git("stash", "list", cwd=self.repo), "")
        out = self.look()
        self.assertEqual((out["stashes"], out["only"]), (1, ["1 stashes"]))

    def test_another_clone_in_the_folder_of_a_worktree_is_no_worktree(self):
        tree = self.worktree()
        shutil.rmtree(tree)
        self.git("clone", "-q", str(self.origin), str(tree))
        self.assertEqual(self.look()["worktrees"], [])
        self.assertEqual(self.look()["only"], [f"1 ignored files in {self.repo}"])

    def test_ignored_folders_count_one_time_and_worktrees_do_not_count(self):
        tree = self.worktree()
        (self.repo / "build" / "deep").mkdir(parents=True)
        self.assertEqual(self.look()["only"], [])       # an empty folder is no loss
        for name in ("a", "b"):
            (self.repo / "build" / "deep" / name).write_text("")
        (self.repo / ".worktrees" / "log.txt").write_text("")
        (tree / ".env").write_text("X=1\n")
        out = self.look()
        self.assertEqual(out["changed"], ["ignored: .worktrees/log.txt", "ignored: build/"])
        self.assertEqual(out["only"], [f"2 ignored files in {self.repo}", f"1 ignored files in {tree}"])

    def test_at_most_50_names(self):
        for number in range(51):
            (self.repo / f"f{number:02}").write_text("")
        (self.repo / ".env").write_text("")
        out = self.look()
        self.assertEqual(out["changed"], [f"f{number:02}" for number in range(50)])
        self.assertEqual(out["only"], [f"51 changed files in {self.repo}", f"1 ignored files in {self.repo}"])

    def test_each_retired_board_and_the_board_that_is_still_there(self):
        newer = self.retire("if-widgets-1700000009-1", [card(3, "done", 10)])
        self.retire("if-widgets-two-1700000000", [])
        active = self.boards / "if-widgets"
        make_board_file(active / "kanban.db", [card(4, "done", 10)])
        self.assertEqual(self.look()["boards"], [self.board_row(), self.board_row(newer, 1), self.board_row(active, 1)])

    def test_a_card_that_is_only_in_the_write_ahead_log_counts(self):
        db = sqlite3.connect(self.retired / "kanban.db")
        self.addCleanup(db.close)
        insert_cards(db, [card(3, "done", 30)])
        self.assertGreater((self.retired / "kanban.db-wal").stat().st_size, 0)
        self.assertEqual(self.look()["boards"], [self.board_row(cards=3)])

    def test_a_board_file_that_cannot_be_read_has_no_number(self):
        (self.retired / "kanban.db").write_text("no database, and long enough for the header of one" * 9)
        self.assertEqual(self.look()["boards"], [self.board_row(cards=None)])

    def test_without_an_answer_of_origin_no_commit_counts_as_on_origin(self):
        self.origin.rename(self.tmp / "away")
        out = self.look()
        self.assertEqual((out["branches"], out["only"]), ([dict(self.main_row(), onOrigin=False)], ["commits on branch main"]))
        (warning,) = out["warnings"]
        said = warning.removeprefix("origin gave no answer, so no commit counts as on origin: ")
        self.assertRegex(said, r"^git -C \S+ failed: .+$")
        self.refused(f"{self.KEPT}{warning}\n", "--accept-loss")

    def test_a_project_of_this_machine_has_no_leftovers(self):
        self.give_away(self.repo, "local")
        for options in ([], ["--clear"], ["--clear", "--dry-run"]):
            self.assertEqual(self.fails("leftovers", "--slug", "widgets", *options, code=1),
                             "projects.py: widgets runs on this machine; leftovers are of a project that moved away\n")
        self.assertTrue(self.repo.exists())

    def test_the_options_of_clear_need_clear(self):
        for option in ("--dry-run", "--accept-loss"):
            self.assertEqual(self.fails("leftovers", "--slug", "widgets", option, code=1),
                             "projects.py: --dry-run and --accept-loss go with --clear\n")

    def test_the_text_of_a_size(self):
        module = load_module()
        self.assertEqual([module.size_text(number) for number in (0, 999, 1000, 1234, 72_400_000, 5_100_000_000, 10**13)],
                         ["0 B", "999 B", "1.0 KB", "1.2 KB", "72 MB", "5.1 GB", "10000 GB"])


class LeftoversClear(LeftoversBase):
    """`leftovers --clear`. Each refusal leaves every file as it is."""

    def test_it_removes_the_worktrees_the_clone_and_the_boards_and_keeps_the_entry(self):
        inside, outside = self.worktree(), self.tmp / "src" / "outside"
        self.git("worktree", "add", "-q", "-b", "issue/six", str(outside), "main", cwd=self.repo)
        nested = inside / "nested"
        self.git("worktree", "add", "-q", "-b", "issue/seven", str(nested), "main", cwd=self.repo)
        newer = self.retire("if-widgets-1700000009", [card(3, "done", 10)])
        other = self.retire("if-gadgets-1700000000", [])
        kept = {name: (folder / name.partition("/")[2]).read_bytes() for folder in (self.retired, newer)
                for name in (f"{folder.name}/kanban.db", f"{folder.name}/attachments/t_1/note.txt")}
        before = self.registry.read_bytes()
        out = self.clear()
        file, held = self.archive()
        self.assertEqual(out, {"slug": "widgets", "removed": [str(nested), str(inside), str(outside), str(self.repo),
                                                              str(self.retired), str(newer)],
                               "backup": str(file), "only": []})
        self.assertRegex(file.name, r"^widgets-\d{8}T\d{6}Z\.tar\.gz$")
        self.assertEqual(held, kept)
        self.assertEqual((file.stat().st_mode & 0o777, self.backups.stat().st_mode & 0o777), (0o600, 0o700))
        self.assertEqual(self.registry.read_bytes(), before)
        self.assertEqual(list((self.boards / "_archived").iterdir()), [other])
        shutil.rmtree(other)
        self.assert_cleared()
        self.assertEqual(self.look(), self.DONE)
        self.assertEqual(self.clear(), {"slug": "widgets", "removed": [], "backup": None, "only": []})

    def test_the_backup_has_the_write_ahead_log_and_a_link_as_a_link(self):
        db = sqlite3.connect(self.retired / "kanban.db")
        self.addCleanup(db.close)
        insert_cards(db, [card(3, "done", 30)])
        (self.retired / "attachments" / "link").symlink_to("/nowhere")
        log = (self.retired / "kanban.db-wal").read_bytes()
        out = self.clear()
        with tarfile.open(out["backup"]) as archive:
            self.assertEqual(archive.extractfile("if-widgets-1700000000/kanban.db-wal").read(), log)
            self.assertEqual(archive.getmember("if-widgets-1700000000/attachments/link").linkname, "/nowhere")

    def test_what_is_only_here_and_in_git_is_refused_also_with_accept_loss(self):
        def stash():
            (self.repo / "README.md").write_text("stashed\n")
            self.git("stash", "-q", cwd=self.repo)

        cases = {
            "commit": (lambda: self.branch("issue/6-here"), "commits on branch issue/6-here"),
            "stash": (stash, "1 stashes"),
            "changed": (lambda: (self.repo / "README.md").write_text("changed\n"), "1 changed files in {repo}"),
            "untracked": (lambda: (self.repo / "new.md").write_text("new\n"), "1 changed files in {repo}"),
            "worktree": (lambda: (self.worktree() / "new.md").write_text("new\n"), "1 changed files in {repo}/.worktrees/five"),
        }
        for name, (make, text) in cases.items():
            with self.subTest(name):
                self.setUp()
                make()
                for options in ([], ["--accept-loss"]):
                    self.refused(self.ONLY.format(text.format(repo=self.repo)), *options)

    def test_an_ignored_file_and_a_workspace_need_accept_loss(self):
        cases = {"ignored": (lambda: (self.repo / ".env").write_text("X=1\n"), "1 ignored files in {repo}"),
                 "workspace": (self.workspace, "the workspace of card t_2 (5 B)")}
        for name, (make, text) in cases.items():
            with self.subTest(name):
                self.setUp()
                make()
                text = text.format(repo=self.repo)
                self.refused(self.ONLY.format(text))
                out = self.clear("--accept-loss")
                self.assertEqual(out, {"slug": "widgets", "removed": [str(self.repo), str(self.retired)],
                                       "backup": str(self.archive()[0]), "only": [text]})
                self.assert_cleared()

    def test_the_refusal_names_each_thing(self):
        self.branch("issue/6-here")
        (self.repo / ".env").write_text("X=1\n")
        self.workspace()
        for options in ([], ["--accept-loss"]):
            self.refused(self.ONLY.format(f"commits on branch issue/6-here; 1 ignored files in {self.repo}; "
                                          "the workspace of card t_2 (5 B)"), *options)

    def test_a_backup_folder_that_cannot_be_written(self):
        self.backups.mkdir()
        self.backups.chmod(0o500)
        self.addCleanup(self.backups.chmod, 0o700)
        self.refused(f"{self.KEPT}the backup failed: {self.backups}: Permission denied\n")

    def test_a_backup_that_differs_when_it_is_read_again(self):
        def other_archive(module):
            write = module.write_archive

            def wrong(handle, files):
                fake = self.tmp / "other"
                fake.write_text("other bytes")
                write(handle, {name: fake if name.endswith("note.txt") else path for name, path in files.items()})
            return wrong

        def cut_archive(module):
            return lambda handle, files: handle.write(b"no archive")

        for change, text in ((other_archive, "if-widgets-1700000000/attachments/t_1/note.txt has another SHA-256 in the archive"),
                             (cut_archive, "the archive cannot be read again: not a gzip file")):
            with self.subTest(text):
                before = self.files()
                self.assertEqual(self.module_says(write_archive=change), (1, f"{self.KEPT}the backup failed: {text}\n"))
                after = self.files()
                self.assertEqual({path: data for path, data in after.items() if path not in before},
                                 {str(self.backups): None, str(self.home / "issue-flow" / "transfer-widgets.lock"): b""}
                                 if change is other_archive else {})
                self.assertEqual({path: after.get(path, "gone") for path in before}, before)

    def test_a_change_during_the_backup_stops_the_clear(self):
        note = self.retired / "attachments" / "t_1" / "note.txt"
        for change in (lambda: (self.repo / "late.md").write_text("new\n"),
                       lambda: note.write_text("A NOTE\n")):        # the same size as before
            def late(module):
                write = module.write_backup

                def slow(target, files):
                    marks = write(target, files)
                    change()
                    return marks
                return slow

            self.assertEqual(self.module_says(write_backup=late), (
                1, f"{self.KEPT}the leftovers changed during the backup; run the same command again\n"))
            self.assertTrue(self.repo.exists() and self.retired.exists())
            (self.repo / "late.md").unlink(missing_ok=True)
            time.sleep(1.1)

    def test_a_project_that_came_back_or_changed_during_the_backup_stays(self):
        def late(change):
            def wrapped(module):
                write = module.write_backup

                def slow(target, files):
                    marks = write(target, files)
                    change()
                    return marks
                return slow
            return wrapped

        self.assertEqual(self.module_says(write_backup=late(lambda: self.give_away(self.repo, "local"))), (
            1, "projects.py: widgets runs on this machine; leftovers are of a project that moved away\n"))
        self.assertTrue(self.repo.exists() and self.retired.exists())
        self.give_away(self.repo)
        time.sleep(1.1)
        self.assertEqual(self.module_says(write_backup=late(lambda: self.give_away(self.repo, "laptop"))), (
            1, f"{self.KEPT}the entry of widgets changed; run the same command again\n"))
        self.assertTrue(self.repo.exists() and self.retired.exists())

    def test_the_dry_run_has_the_whole_output_and_writes_nothing(self):
        tree = self.worktree()
        self.branch("issue/6-here")
        self.workspace()
        before = self.files()
        out = self.clear("--dry-run")
        self.assertEqual(self.files(), before)
        self.assertRegex(out["backup"], rf"^{re.escape(str(self.backups))}/widgets-\d{{8}}T\d{{6}}Z\.tar\.gz$")
        self.assertEqual(out, {"slug": "widgets", "removes": [str(tree), str(self.repo), str(self.retired)],
                               "backup": out["backup"],
                               "only": ["commits on branch issue/6-here", "the workspace of card t_2 (5 B)"]})

    def test_a_card_can_look_and_cannot_clear(self):
        for card in CARD_MARKS:
            with self.subTest(card=card):
                self.can_look_and_cannot_clear(card)

    def test_a_blank_mark_is_no_card(self):
        self.assertEqual(self.clear(env=BLANK_MARKS)["removed"], [str(self.repo), str(self.retired)])

    @unittest.skipUnless(shutil.which("hermes"), "the real `hermes` CLI is not on PATH")
    def test_the_terminal_of_a_card_in_the_real_hermes_can_look_and_cannot_clear(self):
        self.can_look_and_cannot_clear(env_of_a_card_terminal(self.home, self.user))

    def can_look_and_cannot_clear(self, env):
        for options in ([], ["--accept-loss"]):
            self.refused("projects.py: a card cannot clear the leftovers of widgets; the operator does it in a normal "
                         "session\n", *options, env=env)
        before = self.files()
        self.assertEqual(self.look(env=env)["only"], [])
        self.assertEqual(self.clear("--dry-run", env=env)["removes"], [str(self.repo), str(self.retired)])
        self.assertEqual(self.files(), before)

    def test_a_clone_path_that_is_a_link_is_never_removed(self):
        real = self.tmp / "src" / "real"
        self.repo.rename(real)
        self.repo.symlink_to(real)
        for options in (["--accept-loss"], ["--accept-loss", "--dry-run"]):
            self.refused(f"projects.py: {self.repo} is a link, and no link is followed\n", *options)

    def test_an_entry_whose_path_is_no_clone_is_never_removed(self):
        text = f"projects.py: {self.repo} is no clone of acme/widgets; look at it and move it away\n"
        away = self.tmp / "src" / "away"

        def plain():
            self.repo.mkdir()
            (self.repo / "a.txt").write_text("a\n")

        def below_a_repository():
            self.git("init", "-q", cwd=self.repo.parent)
            plain()
            (self.repo / ".git").mkdir()

        for make in (plain, below_a_repository,
                     lambda: self.git("worktree", "add", "-q", "-b", "x", str(self.repo), "main", cwd=away),
                     lambda: self.git("clone", "-q", str(self.make_bare(repo="gadgets")), str(self.repo))):
            self.setUp()
            text, away = text.replace(text.split()[1], str(self.repo)), self.tmp / "src" / "away"
            self.repo.rename(away)
            make()
            self.refused(text, "--accept-loss")

    def test_a_worktree_that_the_clone_does_not_name_is_never_removed(self):
        tree = self.tmp / "src" / "five"
        self.git("worktree", "add", "-q", "-b", "issue/five", str(tree), "main", cwd=self.repo)
        copy = self.tmp / "src" / "copy"        # its `.git` file names the same worktree
        shutil.copytree(tree, copy)
        other = self.tmp / "src" / "other"
        self.git("clone", "-q", str(self.origin), str(other))
        theirs = self.tmp / "src" / "theirs"
        self.git("worktree", "add", "-q", "-b", "issue/six", str(theirs), "main", cwd=other)
        self.assertEqual(self.clear()["removed"], [str(tree), str(self.repo), str(self.retired)])
        self.assertEqual(sorted(path.name for path in (self.tmp / "src").iterdir()), ["copy", "other", "theirs"])
        self.assertEqual([(folder / "README.md").read_text() for folder in (copy, other, theirs)], ["x\n"] * 3)

    def test_a_link_in_the_place_of_a_board_or_in_the_clone_is_not_followed(self):
        target = self.tmp / "src" / "target"
        target.mkdir()
        (target / "a.txt").write_text("a\n")
        link = self.boards / "_archived" / "if-widgets-1700000005"
        link.symlink_to(target)
        self.refused(f"{self.KEPT}{link} is a link, and no link is followed\n", "--accept-loss")
        link.unlink()
        (self.repo / "build").mkdir()
        (self.repo / "build" / "link").symlink_to(target)
        self.clear("--accept-loss")
        self.assertEqual((target / "a.txt").read_text(), "a\n")
        self.assertFalse(self.repo.exists())

    def test_what_else_stops_a_clear_before_the_first_removal(self):
        active = self.boards / "if-widgets"

        def lock():
            self.git("worktree", "lock", str(self.worktree()), cwd=self.repo)

        def second(**values):
            data = json.loads(self.registry.read_text())
            data["projects"].append({"slug": "gadgets", "client": "acme", "path": "/nowhere", "board": "if-gadgets", **values})
            self.registry.write_text(json.dumps(data))

        def old_submodule():
            """Its repository is in its own folder, and `git status` shows nothing."""
            self.git("clone", "-q", str(self.origin), str(self.repo / "lib"))
            self.git("-c", "advice.addEmbeddedRepo=false", "add", "lib", cwd=self.repo)
            self.git("commit", "-q", "-m", "lib", cwd=self.repo)
            self.git("push", "-q", "origin", "main", cwd=self.repo)

        def paused_rebase():
            """`--autostash` keeps the change in a commit that no ref names."""
            (self.repo / "README.md").write_text("changed\n")
            self.env["GIT_SEQUENCE_EDITOR"] = "echo break >"
            self.git("rebase", "-q", "-i", "--autostash", "main", cwd=self.repo)
            self.assertEqual(self.git("status", "--porcelain", cwd=self.repo), "")

        cases = [
            (old_submodule, "{repo} has submodules, and their commits are not checked; remove the clone by hand"),
            (paused_rebase, "{repo} has a rebase or a merge that is not finished; finish it first"),
            (lambda: make_board_file(active / "kanban.db", []),
             "the board if-widgets is still at {active}; archive it first: hermes kanban boards rm if-widgets"),
            (lock, "the worktree {repo}/.worktrees/five is locked; unlock it first: "
                   "git -C {repo} worktree unlock {repo}/.worktrees/five"),
            (lambda: (self.repo / ".git" / "modules" / "lib").mkdir(parents=True),
             "{repo} has submodules, and their commits are not checked; remove the clone by hand"),
            (lambda: second(board="if-widgets"), "the board if-widgets is also the one of gadgets"),
            (lambda: second(path=str(self.repo / "build" / "gadgets")),
             "{repo} holds the folder of gadgets: {repo}/build/gadgets"),
        ]
        for make, text in cases:
            with self.subTest(text):
                self.setUp()
                active = self.boards / "if-widgets"
                make()
                for options in (["--accept-loss"], ["--dry-run"]):
                    self.refused(self.KEPT + text.format(repo=self.repo, active=active) + "\n", *options)

    def test_a_clone_that_holds_the_hermes_home_is_never_removed(self):
        """A person can keep the home folder in git."""
        self.registry.write_text(self.registry.read_text().replace(str(self.repo), str(self.tmp)))
        shutil.move(self.repo / ".git", self.tmp / ".git")
        with open(self.tmp / ".git" / "info" / "exclude", "a") as handle:
            handle.write("*\n")
        self.git("reset", "-q", "--hard", cwd=self.tmp)
        self.refused(f"{self.KEPT}{self.tmp} holds the Hermes home: {self.home}\n", "--accept-loss")

    def test_a_clear_that_stops_after_the_clone_goes_on(self):
        archived = self.boards / "_archived"
        archived.chmod(0o500)
        self.addCleanup(lambda: archived.exists() and archived.chmod(0o700))
        r = self.cli("leftovers", "--slug", "widgets", "--clear")
        self.assertEqual((r.returncode, r.stdout, r.stderr), (
            1, "", f"projects.py: the clear stopped at {self.retired}: {self.retired}: Permission denied{self.AGAIN}"))
        self.assertEqual((self.repo.exists(), self.retired.exists()), (False, True))
        archived.chmod(0o700)
        time.sleep(1.1)         # the name of the backup has the second
        out = self.clear()
        self.assertEqual(out["removed"], [str(self.retired)])
        self.assert_cleared()
        self.assertEqual(len(list(self.backups.iterdir())), 2)

    def test_a_delete_that_stops_in_the_middle_of_a_folder_goes_on(self):
        """The rest of the clone stays under another name, and the next run deletes it."""
        fixed = self.repo / "build" / "fixed"
        fixed.mkdir(parents=True)
        (fixed / "a").write_text("a")
        fixed.chmod(0o500)
        rest = self.repo.parent / ".widgets.issue-flow-clear"
        self.addCleanup(lambda: rest.exists() and (rest / "build" / "fixed").chmod(0o700))
        text = self.fails("leftovers", "--slug", "widgets", "--clear", "--accept-loss", code=1)
        # One version of Python names the file, and another one its folder.
        self.assertEqual(text.replace("/fixed/a: ", "/fixed: "),
                         f"projects.py: the clear stopped at {self.repo}: {rest}/build/fixed: Permission denied{self.AGAIN}")
        out = self.look()
        self.assertEqual((out["clone"], out["warnings"]), (
            None, [f"an earlier clear stopped, and the rest of a folder is at {rest}"]))
        self.assertEqual(self.clear("--dry-run")["removes"], [str(rest), str(self.retired)])
        (rest / "build" / "fixed").chmod(0o700)
        time.sleep(1.1)
        self.assertEqual(self.clear("--accept-loss")["removed"], [str(rest), str(self.retired)])
        self.assert_cleared()

    def test_a_worktree_that_git_could_not_delete_whole_goes_on(self):
        for place in (self.repo / "trees" / "five", self.repo / ".worktrees" / "five"):
            with self.subTest(place.parent.name):
                self.setUp()
                tree = self.repo / place.parent.name / "five"
                self.git("worktree", "add", "-q", "-b", "issue/five", str(tree), "main", cwd=self.repo)
                fixed = tree / "build"
                fixed.mkdir()
                (fixed / "a").write_text("a")
                fixed.chmod(0o500)
                rest = tree.parent / ".five.issue-flow-clear"
                self.addCleanup(lambda folder=rest / "build": folder.exists() and folder.chmod(0o700))
                r = self.cli("leftovers", "--slug", "widgets", "--clear", "--accept-loss")
                self.assertEqual((r.returncode, r.stderr.replace("/build/a: ", "/build: ")), (
                    1, f"projects.py: the clear stopped at {tree}: {rest}/build: Permission denied{self.AGAIN}"))
                self.assertEqual(self.look()["only"], [])
                (rest / "build").chmod(0o700)
                time.sleep(1.1)
                self.assertEqual(self.clear()["removed"], [str(rest), str(self.repo), str(self.retired)])
                self.assert_cleared()

    def test_a_note_that_a_person_changed_deletes_no_other_folder(self):
        other = self.tmp / "src" / "other"
        other.mkdir()
        (self.home / "issue-flow" / "clearing-widgets.json").write_text(json.dumps({"version": 1, "aside": [str(other), 5]}))
        self.assertEqual(self.clear()["removed"], [str(self.repo), str(self.retired)])
        self.assertTrue(other.exists())

    def test_a_move_that_runs_stops_a_clear(self):
        with open(self.home / "issue-flow" / "transfer-widgets.lock", "w") as handle:
            fcntl.flock(handle, fcntl.LOCK_EX)
            self.refused("projects.py: a transfer of project 'widgets' runs already\n")


class Machines(RemoteBase):
    def test_prints_id_label_and_host_of_each_usable_ssh_entry(self):
        self.machines({"id": "local", "kind": "local", "label": "This device"}, self.BOX,
                      {"kind": "ssh", "host": "bare.example"},
                      {"id": "a", "kind": "ssh", "host": "-oProxyCommand=x"},
                      {"id": "b", "kind": "ssh", "host": "h", "user": "-l"},
                      {"id": "c", "kind": "ssh", "host": "h h"},
                      {"id": "d", "kind": "ssh", "host": "h", "user": "a b"})
        self.assertEqual(self.ok("machines"), {"machines": [
            {"id": "thebeast", "label": "The Beast", "host": "10.0.0.2"},
            {"id": "bare.example", "label": "bare.example", "host": "bare.example"}]})

    def test_no_file_gives_an_empty_list(self):
        (self.home / "gateway-connections.json").unlink()
        self.assertEqual(self.ok("machines"), {"machines": []})

    def test_leaves_out_a_saved_machine_with_the_id_local(self):
        # `local` is the name of this machine, so `transfer` refuses such a machine each time (contract 12.96).
        named_local = dict(self.BOX, id="local", label="Other")
        self.machines(named_local, self.BOX)
        self.assertEqual(self.ok("machines"), {"machines": [
            {"id": "thebeast", "label": "The Beast", "host": "10.0.0.2"}]})
        self.machines(named_local)
        self.assertEqual(self.ok("machines"), {"machines": []})

    def test_lists_exactly_the_saved_machines_that_a_transfer_accepts(self):
        # The page offers a move to each machine of this list (contract 12.96).
        invalid = "projects.py: machine id {!r} is not valid: use [A-Za-z0-9][A-Za-z0-9._-]{{0,63}}\n"
        long_host = "h" * 65           # an entry without an id gets its host as the id
        refused = {"_lab": invalid, "my box": invalid, long_host: invalid,
                   "local": "projects.py: no saved SSH machine {!r} on this host\n"}
        self.machines(*(dict(self.BOX, id=name) for name in refused if name != long_host),
                      {"kind": "ssh", "host": long_host}, self.BOX)
        self.assertEqual(self.ok("machines"), {"machines": [
            {"id": "thebeast", "label": "The Beast", "host": "10.0.0.2"}]})
        for name, text in refused.items():
            with self.subTest(name=name):
                self.assertEqual(self.fails("transfer", "--slug", "widgets", "--to", name), text.format(name))
        self.assertFalse(self.ssh_log.exists())
        module = load_module()
        with mock.patch.dict(os.environ, self.env, clear=True):
            self.assertEqual(module.saved_machine(self.home, "thebeast")["host"], "10.0.0.2")


class RemoteSsh(RemoteBase):
    OPTIONS = ["-o", "BatchMode=yes", "-o", "ConnectTimeout=8", "-o", "ServerAliveInterval=10"]

    def test_the_whole_argument_list_with_key_port_and_user(self):
        self.status()
        request = {"board": "if-widgets", "hermes": str(FIX / "hermes")}
        self.assertEqual(self.ssh_calls(), [self.OPTIONS + [
            "-i", str(self.user / ".ssh" / "beast_key"), "-o", "IdentitiesOnly=yes", "-p", "2222",
            "will@10.0.0.2", "python3 - " + shlex.quote(json.dumps(request))]])

    def test_a_machine_without_key_port_and_user(self):
        self.machines({"id": "thebeast", "kind": "ssh", "host": "beast.example"})
        (self.remote_bin / "hermes").symlink_to(FIX / "hermes")
        self.status()
        request = {"board": "if-widgets", "hermes": ""}
        self.assertEqual(self.ssh_calls(), [self.OPTIONS + [
            "beast.example", "python3 - " + shlex.quote(json.dumps(request))]])

    def test_a_request_with_a_quote_and_a_space_arrives_unchanged(self):
        module = load_module()
        text = "it's a \"quoted\" text; $(false) `false` \\ \n ü"
        script = "import json, sys\nprint('a banner')\nprint(json.dumps(json.loads(sys.argv[1])))\n"
        with mock.patch.dict(os.environ, self.env):
            answer = module.remote_json(module.load_machines(self.home)[0], script, {"text": text})
        self.assertEqual(answer, {"text": text, "hermes": str(FIX / "hermes")})

    def test_hermes_on_the_path_is_used_without_a_saved_path(self):
        self.machines(dict(self.BOX, remoteHermesPath=""))
        (self.remote_bin / "hermes").symlink_to(FIX / "hermes")
        self.remote_board([{"id": "t_1", "status": "done"}])
        self.assertEqual(self.status()["counts"], {"done": 1})

    def test_hermes_in_the_local_bin_of_the_user_is_the_last_choice(self):
        self.machines(dict(self.BOX, remoteHermesPath=""))
        local = self.user / ".local" / "bin"
        local.mkdir(parents=True)
        (local / "hermes").symlink_to(FIX / "hermes")
        self.remote_board([{"id": "t_1", "status": "ready"}])
        self.assertEqual(self.status()["counts"], {"ready": 1})

    def test_the_only_remote_call_reads_the_board(self):
        self.status()
        calls = [json.loads(l)["argv"] for l in self.remote_log.read_text().splitlines()]
        self.assertEqual(calls, [["kanban", "--board", "if-widgets", "list", "--json"]])

    def test_the_script_for_the_other_machine_names_the_default_profile(self):
        self.status()
        calls = [json.loads(l)["full"] for l in self.remote_log.read_text().splitlines()]
        self.assertEqual(calls, [["-p", "default", "kanban", "--board", "if-widgets", "list", "--json"]])


def card(number, status, created, title=None, **more):
    return dict({"id": f"t_{number}", "title": title or f"card {number}", "assignee": "if-worker",
                 "status": status, "created_at": created, "started_at": None, "body": "not sent"}, **more)


def shown(number, status, created, title=None, parked=None, assignee="if-worker", started=None):
    return {"id": f"t_{number}", "title": title or f"card {number}", "assignee": assignee, "status": status,
            "createdAt": created, "startedAt": started, "parked": parked}


class RemoteStatus(RemoteBase):
    def test_the_exact_object_for_a_board_with_cards_in_every_status(self):
        self.remote_board([
            card(1, "blocked", 50, "OPS: restart the gateway"),
            card(2, "blocked", 40, "AIBOX: pick a model"),
            card(3, "blocked", 30, "WILL: approve the spend"),
            card(4, "blocked", 60, "waits on WILL: something"),
            card(5, "review", 90), card(6, "review", 20),
            card(7, "running", 80, started_at=85), card(8, "running", 10, "WILL: not parked", assignee=None),
            card(9, "triage", 1), card(10, "todo", 2), card(11, "scheduled", 3), card(12, "ready", 4),
            card(13, "ready", 5), card(14, "done", 6), card(15, "archived", 7)])
        out = self.status()
        self.assertEqual(out, self.expected(
            out["fetchedAt"],
            counts={"blocked": 4, "review": 2, "running": 2, "triage": 1, "todo": 1, "scheduled": 1,
                    "ready": 2, "done": 1},
            cards=[shown(8, "running", 10, "WILL: not parked", assignee=None),
                   shown(7, "running", 80, started=85),
                   shown(6, "review", 20), shown(5, "review", 90),
                   shown(3, "blocked", 30, "WILL: approve the spend", "WILL"),
                   shown(2, "blocked", 40, "AIBOX: pick a model", "AIBOX"),
                   shown(1, "blocked", 50, "OPS: restart the gateway", "OPS"),
                   shown(4, "blocked", 60, "waits on WILL: something")]))

    def test_the_board_is_the_board_of_the_registry_entry(self):
        self.set_entry(board="other")
        self.remote_board([card(1, "done", 1)], board="other")
        self.assertEqual(self.status()["counts"], {"done": 1})

    def test_it_writes_nothing(self):
        before = self.snapshot(self.repo)
        self.log.unlink()
        self.status()
        self.assertEqual(self.snapshot(self.repo), before)
        self.assertEqual(self.calls(), [])

    def test_a_project_of_this_machine_is_refused(self):
        self.set_entry(owner="local")
        r = self.cli("remote-status", "--slug", "widgets")
        self.assertEqual((r.returncode, r.stdout, r.stderr), (1, "", OWNED_HERE))
        self.assertEqual(self.ssh_calls(), [])

    def test_an_owner_without_a_saved_machine_is_refused(self):
        self.machines(dict(self.BOX, id="aibox"))
        r = self.cli("remote-status", "--slug", "widgets")
        self.assertEqual((r.returncode, r.stdout, r.stderr), (1, "", NOT_SAVED))
        self.assertEqual(self.ssh_calls(), [])


class RemoteDigest(RemoteBase):
    def issue(self, number, updated, body):
        return {"url": f"https://github.com/acme/widgets/issues/{number}", "updatedAt": updated, "body": body}

    def read(self, *issues):
        self.env["FAKE_GH_ISSUES"] = json.dumps({"acme/widgets": list(issues)})
        out = self.status()
        return out["digest"], out["digestError"]

    def test_the_marked_text_of_the_issue_updated_last(self):
        old = self.issue(1, "2026-12-01T00:00:00Z", f"{BEGIN}\nold\n{END}")
        new = self.issue(2, "2026-12-02T00:00:00Z", f"# status\n\n{BEGIN}\n**Digest**\nnew\n{END}\nafter")
        self.gh_log.unlink(missing_ok=True)
        self.assertEqual(self.read(old, new), (
            {"text": "**Digest**\nnew", "url": "https://github.com/acme/widgets/issues/2",
             "updatedAt": "2026-12-02T00:00:00Z"}, None))
        self.assertEqual([json.loads(l) for l in self.gh_log.read_text().splitlines()], [
            ["issue", "list", "--repo", "acme/widgets", "--state", "open", "--label", "flow:status",
             "--search", "sort:updated-desc", "--limit", "100", "--json", "body,updatedAt,url"]])

    def test_the_issue_updated_last_is_found_among_more_issues_than_the_limit(self):
        oldest = dict(self.issue(1, "2026-12-03T00:00:00Z", f"{BEGIN}\nlast update\n{END}"),
                      createdAt="2026-01-01T00:00:00Z")
        newer = [dict(self.issue(n, "2026-12-01T00:00:00Z", f"{BEGIN}\nstale\n{END}"),
                      createdAt="2026-02-01T00:00:00Z") for n in range(2, 102)]
        self.assertEqual(self.read(oldest, *newer), (
            {"text": "last update", "url": "https://github.com/acme/widgets/issues/1",
             "updatedAt": "2026-12-03T00:00:00Z"}, None))

    def test_no_such_issue(self):
        self.assertEqual(self.read(), (None, None))

    def test_a_body_without_markers_gives_no_digest_and_no_older_one(self):
        old = self.issue(1, "2026-12-01T00:00:00Z", f"{BEGIN}\nold\n{END}")
        for body in ("no markers", f"{BEGIN}\nno end", None):
            self.assertEqual(self.read(old, self.issue(2, "2026-12-02T00:00:00Z", body)), (None, None), body)

    def test_a_long_text_is_cut_at_6000_characters(self):
        digest, error = self.read(self.issue(1, "2026-12-01T00:00:00Z", f"{BEGIN}\n{'a' * 5999}bcd\n{END}"))
        self.assertEqual((digest["text"], error), ("a" * 5999 + "b", None))

    def test_a_failing_gh_is_named_and_the_cards_stay(self):
        self.env["FAKE_GH_FAIL"] = "1"
        out = self.status()
        self.assertEqual(out, self.expected(out["fetchedAt"], digestError="no digest: gh failed: gh: boom"))

    def test_output_of_gh_that_is_not_a_list_of_issues(self):
        for text in ("nonsense", "{}", "[1]"):
            self.env["FAKE_GH_STDOUT"] = text
            out = self.status()
            self.assertEqual((out["digest"], out["digestError"]),
                             (None, "no digest: gh printed no list of issues"), text)

    def test_a_missing_gh_is_named(self):
        self.env["ISSUE_FLOW_GH_BIN"] = str(self.tmp / "no-gh")
        self.assertRegex(self.status()["digestError"], r"^no digest: gh failed: .*No such file or directory")

    def test_a_gitea_project_and_a_project_without_a_forge(self):
        for forge, text in (({"type": "gitea", "owner": "acme", "repo": "widgets"}, "gitea"), (None, "not known")):
            self.set_entry(forge=forge)
            self.gh_log.unlink(missing_ok=True)
            out = self.status()
            self.assertEqual((out["ok"], out["digest"], out["digestError"]),
                             (True, None, f"no digest: the forge is {text}"))
            self.assertFalse(self.gh_log.exists())


class DigestAlone(RemoteBase):
    """Contract 12.99: the board without its digest, and the digest without the board."""

    DIGEST = {"text": "new", "url": "https://github.com/acme/widgets/issues/2", "updatedAt": "2026-12-02T00:00:00Z"}

    def setUp(self):
        super().setUp()
        self.env["FAKE_GH_ISSUES"] = json.dumps({"acme/widgets": [
            dict(self.DIGEST, body=f"{BEGIN}\nnew\n{END}"),
            {"url": "u", "updatedAt": "2026-12-01T00:00:00Z", "body": f"{BEGIN}\nold\n{END}"}]})
        self.gh_log.unlink(missing_ok=True)

    def test_no_digest_starts_no_gh(self):
        out = self.ok("remote-status", "--slug", "widgets", "--no-digest")
        self.assertEqual(out, self.expected(out["fetchedAt"]))
        self.assertFalse(self.gh_log.exists())
        self.assertEqual(len(self.ssh_calls()), 1)

    def test_no_digest_starts_no_gh_when_the_machine_does_not_answer(self):
        self.env.update(FAKE_SSH_MODE="fail", FAKE_SSH_STDERR="Connection refused")
        out = self.ok("remote-status", "--slug", "widgets", "--no-digest")
        self.assertEqual(out, self.expected(out["fetchedAt"], ok=False, error="Connection refused", counts=None))
        self.assertFalse(self.gh_log.exists())

    def test_without_the_option_the_output_is_as_before(self):
        out = self.status()
        self.assertEqual(out, self.expected(out["fetchedAt"], digest=self.DIGEST))
        self.assertEqual(len(self.gh_log.read_text().splitlines()), 1)

    def test_digest_prints_the_same_object_and_opens_no_connection(self):
        for owner in ("thebeast", "local"):
            self.set_entry(owner=owner)
            self.assertEqual(self.ok("digest", "--slug", "widgets"), {"slug": "widgets", "digest": self.DIGEST})
        self.assertEqual(self.ssh_calls(), [])

    def test_digest_is_null_without_such_an_issue(self):
        self.env["FAKE_GH_ISSUES"] = json.dumps({"acme/widgets": []})
        self.assertEqual(self.ok("digest", "--slug", "widgets"), {"slug": "widgets", "digest": None})

    def test_digest_fails_with_the_reason(self):
        self.env["FAKE_GH_FAIL"] = "1"
        r = self.cli("digest", "--slug", "widgets")
        self.assertEqual((r.returncode, r.stdout, r.stderr), (1, "", "projects.py: no digest: gh failed: gh: boom\n"))
        self.set_entry(forge={"type": "gitea", "owner": "acme", "repo": "widgets"})
        r = self.cli("digest", "--slug", "widgets")
        self.assertEqual((r.returncode, r.stdout, r.stderr), (1, "", "projects.py: no digest: the forge is gitea\n"))


class RemoteFailures(RemoteBase):
    def failed(self):
        self.env["FAKE_GH_ISSUES"] = json.dumps({"acme/widgets": [
            {"url": "u", "updatedAt": "2026-12-01T00:00:00Z", "body": f"{BEGIN}\nstill read\n{END}"}]})
        out = self.status()
        self.assertEqual(out, self.expected(
            out["fetchedAt"], ok=False, error=out["error"], counts=None,
            digest={"text": "still read", "url": "u", "updatedAt": "2026-12-01T00:00:00Z"}))
        self.assertEqual(len(out["error"].splitlines()), 1)
        return out["error"]

    def test_a_refused_connection(self):
        self.env.update(FAKE_SSH_MODE="fail",
                        FAKE_SSH_STDERR="ssh: connect to host 10.0.0.2 port 2222: Connection refused")
        self.assertEqual(self.failed(), "ssh: connect to host 10.0.0.2 port 2222: Connection refused")

    def test_no_key_path_and_no_credential_is_in_the_error(self):
        key = str(self.user / ".ssh" / "beast_key")
        for stderr, error in (
                (f"Warning: Identity file {key} not accessible: No such file or directory.\n"
                 "will@10.0.0.2: Permission denied (publickey).",
                 "10.0.0.2 refused the key; the key must work without a prompt for this user"),
                (f'Load key "{key}": invalid format', "ssh exit 255"),
                (f"cannot use {key} or ~/.ssh/beast_key now", "cannot use <key> or <key> now"),
                ("fatal: https://bot:hunter2@example.com/x token=abc123 ghp_0123456789abcdefghij",
                 "fatal: https://***@example.com/x token=*** ***"),
                ("GH_TOKEN=abc123 was refused; Authorization: Bearer abc.def",
                 "GH_TOKEN=*** was refused; Authorization: Bearer ***")):
            self.env.update(FAKE_SSH_MODE="fail", FAKE_SSH_STDERR=stderr)
            self.assertEqual(self.failed(), error)

    def test_output_that_is_not_json(self):
        for text in ("Welcome to the box", "{not json", '{"ok": true, "cards": 5}', '{"ok": true, "cards": [1]}'):
            self.env.update(FAKE_SSH_MODE="output", FAKE_SSH_STDOUT=text)
            self.assertEqual(self.failed(), "the machine gave no answer that can be read", text)

    def test_an_unknown_board_there(self):
        self.remote_board([], board="another")
        self.assertEqual(self.failed(), "kanban: board 'if-widgets' does not exist")

    def test_no_hermes_there(self):
        self.machines(dict(self.BOX, remoteHermesPath="/nope/hermes"))
        self.assertRegex(self.failed(), r"^.*No such file or directory: '/nope/hermes'$")

    def test_an_entry_without_a_board(self):
        self.set_entry(board=None)
        self.assertEqual(self.failed(), "the project has no board")
        self.assertEqual(self.ssh_calls(), [])

    def test_ssh_cannot_start(self):
        self.env["ISSUE_FLOW_SSH_BIN"] = str(self.tmp / "no-ssh")
        self.assertRegex(self.failed(), r"^ssh could not start: .*No such file or directory")

    def test_a_machine_that_does_not_answer_in_time_gives_exit_0(self):
        module = load_module()
        self.assertEqual(module.SSH_SECONDS, 25)
        self.env["FAKE_SSH_MODE"] = "hang"
        out = io.StringIO()
        with mock.patch.dict(os.environ, self.env), mock.patch.object(module, "SSH_SECONDS", 1), \
                contextlib.redirect_stdout(out):
            module.main(["--hermes-home", str(self.home), "remote-status", "--slug", "widgets"])
        answer = json.loads(out.getvalue())
        self.assertEqual((answer["ok"], answer["error"], answer["counts"], answer["cards"]),
                         (False, "no answer within 1 seconds", None, []))


BOARD_COLUMNS = {"id": "TEXT PRIMARY KEY", "title": "TEXT", "body": "TEXT", "assignee": "TEXT", "status": "TEXT",
                 "priority": "INTEGER", "created_at": "INTEGER", "started_at": "INTEGER"}


def make_board_file(path, cards, columns=tuple(BOARD_COLUMNS), table="tasks"):
    """A `kanban.db` in the write-ahead mode of Hermes, with the columns that a read of the board needs."""
    path.parent.mkdir(parents=True, exist_ok=True)
    db = sqlite3.connect(path)
    db.execute("PRAGMA journal_mode=wal")
    db.execute(f"CREATE TABLE {table} ({', '.join(f'{name} {BOARD_COLUMNS[name]}' for name in columns)})")
    insert_cards(db, cards, columns, table)
    db.close()


def insert_cards(db, cards, columns=tuple(BOARD_COLUMNS), table="tasks"):
    for one in cards:
        db.execute(f"INSERT INTO {table} ({', '.join(columns)}) VALUES ({', '.join('?' * len(columns))})",
                   [one.get(name, 0 if name == "priority" else None) for name in columns])
    db.commit()


# One card in each status of Hermes, in the order of the command: `priority` from high to low, then `created_at`.
BOARD = [card(7, "blocked", 70, "WILL: approve the spend", priority=2),
         card(1, "triage", 10), card(2, "todo", 20), card(3, "scheduled", 30), card(4, "ready", 40),
         card(5, "running", 50, started_at=55), card(6, "review", 60, assignee=None),
         card(10, "blocked", 70), card(8, "done", 80), card(9, "archived", 90, priority=9)]
BOARD_COUNTS = {"blocked": 2, "triage": 1, "todo": 1, "scheduled": 1, "ready": 1, "running": 1, "review": 1,
                "done": 1}
BOARD_SHOWN = [shown(5, "running", 50, started=55), shown(6, "review", 60, assignee=None),
               shown(7, "blocked", 70, "WILL: approve the spend", "WILL"), shown(10, "blocked", 70)]
FROM_COMMAND = ({"ready": 1}, [])


class BoardFileHere(Base):
    """The read of a board file (contract 12.98) on this machine. `BoardFileThere` runs the same tests through
    SSH, so it says where the board is, what the command knows and how the board is read."""

    def setUp(self):
        super().setUp()
        self.add("mine", "acme")
        self.log.unlink()
        self.board, self.board_home = "if-mine", self.home
        self.module = load_module()

    def command_has(self, cards):
        self.fake_state(cards={self.board: list(cards)})

    def command_calls(self):
        return self.calls()

    def use_board(self):
        self.fake_state(boards={self.board: {"slug": self.board, "archived": False}})
        self.log.unlink(missing_ok=True)

    def read(self):
        with mock.patch.dict(os.environ, self.env, clear=True):
            return self.module.shown_cards(self.home, self.board)

    def board_folder(self):
        return self.board_home / "kanban" / "boards" / self.board

    def board_file(self, cards=BOARD, meta={"archived": False}, **how):
        make_board_file(self.board_folder() / "kanban.db", cards, **how)
        if meta is not None:
            (self.board_folder() / "board.json").write_text(json.dumps(meta))
        return self.board_folder() / "kanban.db"

    def assert_the_command_answers(self):
        self.command_has([card(1, "ready", 10)])
        self.assertEqual(self.read(), FROM_COMMAND)
        self.assertEqual(self.command_calls(), [["kanban", "--board", self.board, "list", "--json"]])

    def test_the_file_and_the_command_give_the_same_object_for_each_status(self):
        self.command_has(BOARD)
        from_command = self.read()
        self.assertEqual(len(self.command_calls()), 1)
        self.board_file(list(reversed(BOARD)))          # the order of the rows in the file is not the answer
        self.assertEqual(self.read(), from_command)
        self.assertEqual(from_command, (BOARD_COUNTS, BOARD_SHOWN))
        self.assertEqual(len(self.command_calls()), 1)  # the second read started no `hermes`

    def test_a_time_in_text_reads_as_the_command_reads_it(self):
        self.board_file([card(1, "running", "1970-01-01T00:01:00+00:00", started_at="65")])
        self.assertEqual(self.read(), ({"running": 1}, [shown(1, "running", 60, started=65)]))

    def test_no_file(self):
        self.assert_the_command_answers()

    def test_a_board_folder_without_a_database_file(self):
        self.board_folder().mkdir(parents=True)
        (self.board_folder() / "board.json").write_text("{}")
        self.assert_the_command_answers()
        self.assertFalse((self.board_folder() / "kanban.db").exists())

    def test_a_locked_file(self):
        path = self.board_file()
        lock = sqlite3.connect(path, isolation_level=None)
        self.addCleanup(lock.close)
        lock.execute("PRAGMA locking_mode=EXCLUSIVE")
        lock.execute("BEGIN EXCLUSIVE")
        lock.execute("UPDATE tasks SET priority = priority")
        started = time.monotonic()
        self.assert_the_command_answers()
        self.assertLess(time.monotonic() - started, 15)

    def test_a_file_that_is_not_a_database(self):
        self.board_file().write_bytes(b"not a database, " * 100)
        self.assert_the_command_answers()

    def test_a_file_without_the_table(self):
        self.board_file(table="cards_of_a_new_version")
        self.assert_the_command_answers()

    def test_a_table_without_one_of_the_columns(self):
        for number, column in enumerate(("id", "title", "assignee", "status", "priority", "created_at",
                                         "started_at")):
            with self.subTest(column=column):
                self.board = f"if-less-{number}"
                self.board_file(columns=tuple(name for name in BOARD_COLUMNS if name != column))
                self.use_board()
                self.assert_the_command_answers()

    def test_an_archived_board(self):
        self.board_file(meta={"archived": True})
        self.assert_the_command_answers()

    def test_a_board_without_board_json(self):
        self.board_file(meta=None)
        self.assert_the_command_answers()

    def test_a_board_json_that_cannot_be_read(self):
        self.board_file()
        (self.board_folder() / "board.json").write_text("{")
        self.assert_the_command_answers()

    def test_hermes_kanban_db_that_is_set(self):
        self.env["HERMES_KANBAN_DB"] = str(self.board_file())
        self.assert_the_command_answers()

    def test_hermes_kanban_task_that_is_set(self):
        self.board_file()
        self.env["HERMES_KANBAN_TASK"] = "t_ab12"
        self.assert_the_command_answers()

    def test_the_env_file_of_the_hermes_home_that_names_the_boards(self):
        self.board_file()
        self.board_home.mkdir(parents=True, exist_ok=True)
        for number, line in enumerate(("HERMES_KANBAN_HOME=/elsewhere", "export HERMES_KANBAN_DB=/elsewhere.db")):
            with self.subTest(line=line):
                (self.board_home / ".env").write_text(f"OTHER=1\n{line}\n")
                self.use_board()
                self.assert_the_command_answers()

    def test_the_env_file_of_the_active_profile_is_not_read(self):
        """Our calls have `-p default`, so `hermes` does not read that file either (contract 12.183)."""
        self.board_file()
        profile = self.board_home / "profiles" / "if-pm"
        profile.mkdir(parents=True, exist_ok=True)
        (self.board_home / "active_profile").write_text("If-PM\n")
        for line in ("HERMES_KANBAN_HOME=/elsewhere", "HERMES_KANBAN_DB=/elsewhere.db"):
            with self.subTest(line=line):
                (profile / ".env").write_text(f"{line}\n")
                self.use_board()
                self.assertEqual(self.read(), (BOARD_COUNTS, BOARD_SHOWN))
                self.assertEqual(self.command_calls(), [])

    def test_an_active_profile_without_these_names_changes_nothing(self):
        self.board_file()
        profile = self.board_home / "profiles" / "if-pm"
        profile.mkdir(parents=True, exist_ok=True)
        (profile / ".env").write_text("OTHER=1\n")
        for name in ("if-pm", "default", ""):
            with self.subTest(name=name):
                (self.board_home / "active_profile").write_text(f"{name}\n")
                self.assertEqual(self.read(), (BOARD_COUNTS, BOARD_SHOWN))
                self.assertEqual(self.command_calls(), [])

    def test_the_managed_env_file_and_the_op_env_file_that_name_the_boards(self):
        self.board_file()
        managed = self.tmp / "managed"
        managed.mkdir()
        self.env["HERMES_MANAGED_DIR"] = str(managed)
        for path in (managed / ".env", self.board_home / ".op.env"):
            with self.subTest(path=path.name):
                path.write_text("HERMES_KANBAN_DB=/elsewhere.db\n")
                self.use_board()
                self.assert_the_command_answers()
                path.unlink()

    def test_an_env_file_that_starts_with_a_byte_order_mark(self):
        self.board_file()
        (self.board_home / ".env").write_text("HERMES_KANBAN_HOME=/elsewhere\n", encoding="utf-8-sig")
        self.assert_the_command_answers()

    def test_an_env_file_with_a_quoted_key(self):
        self.board_file()
        (self.board_home / ".env").write_text("'HERMES_KANBAN_HOME'=/elsewhere\n")
        self.assert_the_command_answers()

    def test_an_env_file_in_utf_16(self):
        self.board_file()
        for encoding in ("utf-16", "utf-16-le", "utf-16-be"):
            with self.subTest(encoding=encoding):
                (self.board_home / ".env").write_text("HERMES_KANBAN_DB=/elsewhere.db\n", encoding=encoding)
                self.use_board()
                self.assert_the_command_answers()

    def test_an_env_file_with_a_name_in_a_comment(self):
        self.board_file()
        (self.board_home / ".env").write_text("# HERMES_KANBAN_TASK=t_ab12\nOTHER=1\n")
        self.assert_the_command_answers()

    def test_an_env_file_without_these_names_changes_nothing(self):
        self.board_file()
        (self.board_home / ".env").write_text("# HERMES_KANBAN\nOTHER=1\n")
        self.assertEqual(self.read(), (BOARD_COUNTS, BOARD_SHOWN))
        self.assertEqual(self.command_calls(), [])

    def test_hermes_kanban_home_names_the_boards(self):
        self.board_home = self.tmp / "kanban-home"
        self.env["HERMES_KANBAN_HOME"] = str(self.board_home)
        self.board_file()
        self.assertEqual(self.read(), (BOARD_COUNTS, BOARD_SHOWN))
        self.assertEqual(self.command_calls(), [])

    def test_the_default_board_needs_no_board_json(self):
        self.board = "default"
        self.use_board()
        make_board_file(self.board_home / "kanban.db", BOARD)
        self.assertEqual(self.read(), (BOARD_COUNTS, BOARD_SHOWN))
        self.assertEqual(self.command_calls(), [])

    def test_nothing_is_written_to_the_board_file(self):
        path = self.board_file()
        before = (path.read_bytes(), path.stat().st_mtime_ns)
        self.assertEqual(self.read(), (BOARD_COUNTS, BOARD_SHOWN))
        self.assertEqual((path.read_bytes(), path.stat().st_mtime_ns), before)
        self.assertEqual(self.command_calls(), [])

    def test_a_card_that_is_only_in_the_write_ahead_log_is_counted(self):
        path = self.board_file([])
        writer = sqlite3.connect(path)
        self.addCleanup(writer.close)
        writer.execute("PRAGMA wal_autocheckpoint=0")
        insert_cards(writer, [card(1, "running", 10, "only in the log")])
        before = path.read_bytes()
        self.assertNotIn(b"only in the log", before)
        self.assertEqual(self.read(), ({"running": 1}, [shown(1, "running", 10, "only in the log")]))
        self.assertEqual(path.read_bytes(), before)
        self.assertEqual(self.command_calls(), [])


class BoardDisplayHere(Base):
    """Which commands of this machine read the board file (contract 12.98)."""

    def setUp(self):
        super().setUp()
        self.add("mine", "acme")
        self.log.unlink()
        folder = self.home / "kanban" / "boards" / "if-mine"
        make_board_file(folder / "kanban.db", BOARD)
        (folder / "board.json").write_text("{}")
        self.module = load_module()

    def test_list_open_reads_the_file_without_a_process(self):
        project, = self.ok("list", "--cards", "--open")["projects"]
        self.assertEqual((project["cards"], project["openCards"]), (BOARD_COUNTS, BOARD_SHOWN))
        self.assertEqual(self.calls(), [])

    def test_list_cards_and_show_start_no_hermes_process(self):
        listed = self.ok("list", "--parked")["projects"][0]
        self.assertEqual((listed["cards"], listed["parkedCards"]), (BOARD_COUNTS, [BOARD_SHOWN[2]]))
        self.assertEqual(self.ok("list", "--cards")["projects"][0]["cards"], BOARD_COUNTS)
        self.assertEqual(self.ok("show", "--slug", "mine")["project"]["cards"], BOARD_COUNTS)
        self.assertEqual(self.calls(), [])

    def test_running_cards_and_open_cards_run_the_command(self):
        self.fake_state(cards={"if-mine": [card(1, "running", 10)]})
        with mock.patch.dict(os.environ, self.env, clear=True):
            self.assertEqual(self.module.running_cards(self.home, "if-mine"), ["t_1"])
            self.assertEqual(self.module.open_cards(self.home, "if-mine"), [{"id": "t_1", "status": "running"}])
        self.assertEqual(self.calls(), [["kanban", "--board", "if-mine", "list", "--json"]] * 2)

    def test_the_kanban_home_is_the_root_of_the_hermes_home(self):
        native = self.user / ".hermes"
        with mock.patch.dict(os.environ, self.env, clear=True):
            for home, root in ((self.home, self.home), (self.home / "profiles" / "if-pm", self.home),
                               (native, native), (native / "profiles" / "if-pm", native), ("", native)):
                with self.subTest(home=str(home)):
                    self.assertEqual(self.module.kanban_root(home), root)


class BoardFileThere(BoardFileHere, RemoteBase):
    def setUp(self):
        RemoteBase.setUp(self)          # the other machine, not the project of `BoardFileHere`
        self.board, self.board_home = "if-widgets", self.tmp / "remote-home"

    def command_has(self, cards):
        self.remote_board(list(cards), self.board)

    def command_calls(self):
        log = self.remote_log
        return [json.loads(line)["argv"] for line in log.read_text().splitlines()] if log.exists() else []

    def use_board(self):
        self.set_entry(board=self.board)
        self.remote_log.unlink(missing_ok=True)

    def read(self):
        out = self.status()
        self.assertEqual((out["ok"], out["error"]), (True, None))
        return out["counts"], out["cards"]

    def test_the_read_is_in_the_one_ssh_call(self):
        self.board_file()
        self.read()
        self.assertEqual(len(self.ssh_calls()), 1)


class OwnedElsewhereCards(RemoteBase):
    """`list --cards` and `show` do not read the old board of this machine for a project owned elsewhere."""

    def setUp(self):
        super().setUp()
        self.add("mine", "acme")
        self.fake_state(cards={"if-widgets": [{"status": "running"}], "if-mine": [{"status": "ready"}]})
        self.log.unlink()

    def boards_read(self):
        return [c[2] for c in self.calls() if c[:2] == ["kanban", "--board"]]

    def test_list_cards(self):
        out = {p["slug"]: p for p in self.ok("list", "--cards")["projects"]}
        self.assertEqual((out["widgets"]["cards"], out["widgets"]["state"]["openCards"]), (None, None))
        self.assertEqual((out["mine"]["cards"], out["mine"]["state"]["openCards"]), ({"ready": 1}, 1))
        self.assertEqual(self.boards_read(), ["if-mine"])

    def test_show(self):
        out = self.ok("show", "--slug", "widgets")["project"]
        self.assertEqual((out["cards"], out["state"]["openCards"]), (None, None))
        self.assertEqual(self.boards_read(), [])
        self.assertEqual(self.ok("show", "--slug", "mine")["project"]["cards"], {"ready": 1})
        self.assertEqual(self.ssh_calls(), [])

    def test_list_open_adds_only_the_cards_of_this_machine(self):
        self.fake_state(cards={"if-mine": [card(1, "blocked", 10, "WILL: Choose"), card(2, "running", 20)]})
        expected = self.ok("list", "--cards")
        for project in expected["projects"]:
            self.assertNotIn("openCards", project)
            project["openCards"] = None if project["slug"] == "widgets" else [
                shown(2, "running", 20), shown(1, "blocked", 10, "WILL: Choose", "WILL")]
        self.log.unlink()
        self.assertEqual(self.ok("list", "--cards", "--open"), expected)
        self.assertEqual(self.boards_read(), ["if-mine"])
        self.assertEqual(self.ssh_calls(), [])

    def test_list_parked_gives_the_parked_cards_of_the_projects_of_this_machine(self):
        self.fake_state(cards={"if-mine": [
            card(1, "blocked", 50, "OPS: restart the gateway"), card(2, "blocked", 40, "WILL: approve the spend"),
            card(3, "blocked", 30), card(4, "running", 20, "WILL: not parked")]})
        self.log.unlink(missing_ok=True)
        out = {p["slug"]: p for p in self.ok("list", "--parked")["projects"]}
        self.assertEqual((out["widgets"]["cards"], out["widgets"]["parkedCards"]), (None, None))
        self.assertEqual((out["mine"]["cards"], out["mine"]["parkedCards"]), ({"blocked": 3, "running": 1}, [
            shown(2, "blocked", 40, "WILL: approve the spend", "WILL"),
            shown(1, "blocked", 50, "OPS: restart the gateway", "OPS")]))
        self.assertEqual(self.boards_read(), ["if-mine"])
        self.assertEqual(self.ssh_calls(), [])
        self.assertNotIn("parkedCards", self.ok("list", "--cards")["projects"][0])

    def test_list_parked_gives_null_for_a_board_that_cannot_be_read(self):
        self.fake_state(fail=["--board if-mine"])
        out = {p["slug"]: p for p in self.ok("list", "--parked")["projects"]}
        self.assertEqual((out["mine"]["cards"], out["mine"]["parkedCards"]), (None, None))


HEADER = "Answer from the operator:\n\n"
RESULT = "answered by the operator; see the last comment"
EMPTY = "projects.py: the answer is empty\n"
TOO_LONG = "projects.py: the answer has 2001 characters; the limit is 2000\n"
BAD_CHARACTER = "projects.py: the answer has a control character; only newline and tab are allowed\n"
NOT_PARKED = "projects.py: card t_ab12 is not a parked card\n"
NO_WAIT = "projects.py: card t_ab12 is {}; it waits for no answer\n"


def parked_card(status="blocked", title="WILL: approve the spend", comments=(), **more):
    return dict({"id": "t_ab12", "title": title, "assignee": "if-pm", "status": status,
                 "body": "Spend 20 USD?\nSay yes or no.", "comments": list(comments)}, **more)


def note(body, author="if-pm", created=100):
    return {"author": author, "body": body, "created_at": created}


class ParkedBase(RemoteBase):
    """A parked card on the board of another machine (contract 12.22)."""

    def cards(self):
        return json.loads(self.remote_state.read_text())["cards"]["if-widgets"]

    def board_calls(self):
        if not self.remote_log.exists():
            return []
        return [json.loads(l)["argv"] for l in self.remote_log.read_text().splitlines()]

    def show_call(self, card_id="t_ab12"):
        return ["kanban", "--board", "if-widgets", "show", card_id, "--json"]

    def comment_call(self, text):
        return ["kanban", "--board", "if-widgets", "comment", "t_ab12", HEADER + text]

    COMPLETE = ["kanban", "--board", "if-widgets", "complete", "t_ab12", "--result", RESULT]

    def show(self, card_id="t_ab12"):
        return self.cli("parked", "show", "--slug", "widgets", "--card", card_id)

    def answer(self, text="Yes.", card_id="t_ab12"):
        path = self.tmp / "answer.txt"
        path.write_bytes(text if isinstance(text, bytes) else text.encode("utf-8"))
        return self.cli("parked", "answer", "--slug", "widgets", "--card", card_id, "--text-file", str(path))

    def answered(self, result):
        self.assertEqual((result.returncode, result.stderr), (0, ""))
        self.assertEqual(json.loads(result.stdout), {"slug": "widgets", "card": "t_ab12", "answered": True})

    def refused_with(self, result, message):
        self.assertEqual((result.returncode, result.stdout, result.stderr), (1, "", message))

    def writes_nothing(self, result, message, calls):
        """The command fails with `message`, only the calls `calls` run there, and the board does not change."""
        self.refused_with(result, message)
        self.assertEqual(self.board_calls(), calls)
        self.assertEqual(self.remote_state.read_bytes(), self.board_before)

    def board(self, *cards):
        self.remote_board(list(cards))
        self.board_before = self.remote_state.read_bytes()


class ParkedShow(ParkedBase):
    def test_gives_the_exact_object_for_each_kind_with_the_comments_in_order(self):
        for kind in ("WILL", "AIBOX", "OPS"):
            with self.subTest(kind=kind):
                self.board(parked_card(title=f"{kind}: approve the spend", comments=[
                    note("first", created=100), note("second\nline", author="user", created=200)]))
                r = self.show()
                self.assertEqual((r.returncode, r.stderr), (0, ""))
                self.assertEqual(json.loads(r.stdout), {
                    "slug": "widgets", "owner": "thebeast", "card": "t_ab12", "kind": kind,
                    "title": "approve the spend", "status": "blocked", "body": "Spend 20 USD?\nSay yes or no.",
                    "comments": [{"author": "if-pm", "body": "first", "createdAt": 100},
                                 {"author": "user", "body": "second\nline", "createdAt": 200}]})

    def test_makes_one_ssh_call_that_only_reads(self):
        self.board(parked_card())
        before = self.snapshot(self.repo)
        self.assertEqual(self.show().returncode, 0)
        self.assertEqual(len(self.ssh_calls()), 1)
        self.assertEqual(self.board_calls(), [self.show_call()])
        self.assertEqual(self.remote_state.read_bytes(), self.board_before)
        self.assertEqual(self.snapshot(self.repo), before)

    def test_gives_an_empty_body_for_a_card_without_one(self):
        self.board(parked_card(body=None))
        self.assertEqual(json.loads(self.show().stdout)["body"], "")

    def test_refuses_a_card_without_a_prefix(self):
        self.board(parked_card(title="waits on WILL: something"))
        self.writes_nothing(self.show(), NOT_PARKED, [self.show_call()])

    def test_gives_the_last_line_of_hermes_for_an_unknown_card(self):
        self.board()
        self.writes_nothing(self.show(), "projects.py: no such task: t_ab12\n", [self.show_call()])


class ParkedAnswer(ParkedBase):
    def test_writes_the_comment_and_then_completes_the_card_in_one_ssh_call(self):
        self.board(parked_card(comments=[note("first")]))
        self.answered(self.answer("Yes, spend it.\n"))
        self.assertEqual(len(self.ssh_calls()), 1)
        self.assertEqual(self.board_calls(),
                         [self.show_call(), self.comment_call("Yes, spend it."), self.COMPLETE])
        self.assertEqual(self.cards(), [parked_card(status="done", result=RESULT, comments=[
            note("first"), note(HEADER + "Yes, spend it.", author="user", created=500)])])

    def test_the_card_script_for_the_other_machine_names_the_default_profile(self):
        self.board(parked_card())
        self.answered(self.answer("Yes."))
        calls = [json.loads(l)["full"] for l in self.remote_log.read_text().splitlines()]
        self.assertEqual(calls, [["-p", "default", *words] for words in
                                 (self.show_call(), self.comment_call("Yes."), self.COMPLETE)])

    def test_a_text_with_shell_characters_arrives_unchanged(self):
        text = "-n \"double\" 'single' $(false) `false` \\ ; | & *\n\tsecond line ü"
        self.board(parked_card())
        self.answered(self.answer(text))
        self.assertEqual(self.cards()[0]["comments"], [note(HEADER + text, author="user", created=500)])

    def test_accepts_a_text_of_2000_characters_and_a_final_newline(self):
        self.board(parked_card())
        self.answered(self.answer("x" * 2000 + "\n"))
        self.assertEqual(self.cards()[0]["comments"][0]["body"], HEADER + "x" * 2000)

    def test_stores_crlf_line_ends_as_newlines(self):
        self.board(parked_card())
        self.answered(self.answer(b"one\r\ntwo"))
        self.assertEqual(self.cards()[0]["comments"][0]["body"], HEADER + "one\ntwo")

    def test_drops_a_carriage_return_at_the_end(self):
        self.board(parked_card())
        self.answered(self.answer(b"Yes.\r"))
        self.assertEqual(self.cards()[0]["comments"][0]["body"], HEADER + "Yes.")

    def test_a_second_run_after_a_failed_complete_completes_without_a_second_comment(self):
        self.board(parked_card())
        state = json.loads(self.remote_state.read_text())
        self.remote_state.write_text(json.dumps(dict(state, fail=["complete t_ab12"])))
        self.refused_with(self.answer(), "projects.py: boom\n")
        self.assertEqual(self.cards()[0]["status"], "blocked")
        self.remote_state.write_text(json.dumps(dict(json.loads(self.remote_state.read_text()), fail=[])))
        self.remote_log.unlink()
        self.answered(self.answer())
        self.assertEqual(self.board_calls(), [self.show_call(), self.COMPLETE])
        self.assertEqual(self.cards(), [parked_card(status="done", result=RESULT, comments=[
            note(HEADER + "Yes.", author="user", created=500)])])

    def test_a_done_card_with_the_same_answer_gives_the_same_output_and_writes_nothing(self):
        self.board(parked_card(status="done", comments=[note(HEADER + "Yes."), note("later")]))
        self.answered(self.answer())
        self.assertEqual(self.board_calls(), [self.show_call()])
        self.assertEqual(self.remote_state.read_bytes(), self.board_before)

    def test_a_done_card_with_another_answer_is_refused(self):
        self.board(parked_card(status="done", comments=[note(HEADER + "No.")]))
        self.writes_nothing(self.answer(), NO_WAIT.format("done"), [self.show_call()])

    def test_refuses_a_card_that_is_not_blocked_also_with_the_same_answer(self):
        for status in ("ready", "running", "review", "archived"):
            with self.subTest(status=status):
                self.board(parked_card(status=status, comments=[note(HEADER + "Yes.")]))
                self.remote_log.unlink(missing_ok=True)
                self.writes_nothing(self.answer(), NO_WAIT.format(status), [self.show_call()])

    def test_refuses_a_blocked_card_without_a_prefix(self):
        self.board(parked_card(title="approve the spend"))
        self.writes_nothing(self.answer(), NOT_PARKED, [self.show_call()])

    def test_gives_the_last_line_of_hermes_for_an_unknown_card(self):
        self.board()
        self.writes_nothing(self.answer(), "projects.py: no such task: t_ab12\n", [self.show_call()])


class ParkedRefusals(ParkedBase):
    def setUp(self):
        super().setUp()
        self.board(parked_card())

    def no_call(self, result, message):
        self.writes_nothing(result, message, [])
        self.assertEqual(self.ssh_calls(), [])

    def test_refuses_an_empty_text(self):
        for text in ("", " \n\t\n", "\x0c"):
            self.no_call(self.answer(text), EMPTY)

    def test_refuses_a_text_of_2001_characters(self):
        for end in ("", "\x0c"):
            self.no_call(self.answer("x" * 2001 + end), TOO_LONG)

    def test_refuses_a_control_character(self):
        for character in ("\x00", "\x07", "\x0c", "\x1b", "\x7f", "\x9b", "\u2028"):
            self.no_call(self.answer(f"a{character}b"), BAD_CHARACTER)

    def test_refuses_a_lone_carriage_return_inside_the_text(self):
        for text in (b"a\rb", b"a\r\r\nb", b"one\r\ntwo\rthree"):
            self.no_call(self.answer(text), BAD_CHARACTER)

    def test_refuses_a_text_file_that_cannot_be_read(self):
        r = self.cli("parked", "answer", "--slug", "widgets", "--card", "t_ab12", "--text-file",
                     str(self.tmp / "none.txt"))
        self.no_call(r, "projects.py: cannot read the answer file: No such file or directory\n")
        self.no_call(self.answer(b"\xff"), "projects.py: cannot read the answer file: it is not UTF-8 text\n")

    def test_refuses_a_bad_card_id(self):
        for card_id in ("x", "t_abc", "t_ABCD", "t_" + "a" * 33, "t_ab12\n", "t_ab12;id"):
            message = f"projects.py: card id {card_id!r} is not valid\n"
            self.no_call(self.show(card_id), message)
            self.no_call(self.answer(card_id=card_id), message)

    def test_accepts_the_shortest_and_the_longest_card_id(self):
        for card_id in ("t_abcd", "t_" + "a" * 32):
            self.board(parked_card(id=card_id))
            self.assertEqual(self.show(card_id).returncode, 0)

    def test_a_machine_that_does_not_answer_is_named_with_the_reason(self):
        self.env.update(FAKE_SSH_MODE="fail",
                        FAKE_SSH_STDERR="ssh: connect to host 10.0.0.2 port 2222: Connection refused")
        message = ("projects.py: machine 'thebeast' did not answer: "
                   "ssh: connect to host 10.0.0.2 port 2222: Connection refused\n")
        self.writes_nothing(self.show(), message, [])
        self.writes_nothing(self.answer(), message, [])

    def test_output_that_is_no_answer_is_named(self):
        message = "projects.py: machine 'thebeast' did not answer: the machine gave no answer that can be read\n"
        for output in ("a banner", '{"ok": true}'):
            self.env.update(FAKE_SSH_MODE="output", FAKE_SSH_STDOUT=output)
            self.writes_nothing(self.show(), message, [])
            self.writes_nothing(self.answer(), message, [])

    def test_a_machine_without_hermes_did_not_answer(self):
        self.machines(dict(self.BOX, remoteHermesPath=str(self.tmp / "no-hermes")))
        r = self.show()
        self.assertEqual((r.returncode, r.stdout), (1, ""))
        self.assertEqual(r.stderr, "projects.py: machine 'thebeast' did not answer: [Errno 2] No such file or "
                                   f"directory: '{self.tmp / 'no-hermes'}'\n")

    def test_refuses_an_owner_without_a_saved_machine(self):
        self.machines()
        self.no_call(self.show(), NOT_SAVED)
        self.no_call(self.answer(), NOT_SAVED)

    def test_refuses_a_project_without_a_board(self):
        for owner in ("thebeast", "local"):
            self.set_entry(board=None, owner=owner)
            self.no_call(self.show(), "projects.py: the project has no board\n")
            self.no_call(self.answer(), "projects.py: the project has no board\n")


class SavedHermesPath(ParkedBase):
    """The saved path of `hermes` on the other machine (contract 12.44)."""

    def setUp(self):
        super().setUp()
        self.board(parked_card())
        self.there = self.tmp / "home-there"
        self.there.mkdir()
        self.env["FAKE_SSH_USER_HOME"] = str(self.there)

    def save(self, path):
        self.machines(dict(self.BOX, remoteHermesPath=path))

    def runs_there(self, file):
        """Put `hermes` at `file`. Each kind of remote call then works with it."""
        file.parent.mkdir(parents=True, exist_ok=True)
        file.symlink_to(FIX / "hermes")
        self.assertEqual(self.status()["counts"], {"blocked": 1})
        self.assertEqual(json.loads(self.show().stdout)["title"], "approve the spend")
        self.answered(self.answer())

    def test_a_tilde_is_the_home_directory_of_the_other_machine(self):
        self.save("~/x/hermes")
        self.runs_there(self.there / "x" / "hermes")
        for call in self.ssh_calls():
            self.assertIn('"hermes": "~/x/hermes"', call[-1])

    def test_a_tilde_path_that_does_not_exist_is_named_with_the_home_directory_there(self):
        self.save("~/x/hermes")
        self.assertEqual(self.status()["error"], f"[Errno 2] No such file or directory: '{self.there}/x/hermes'")

    def test_a_path_with_shell_characters_is_used_as_it_is_and_nothing_in_it_runs(self):
        path = self.tmp / "$HOME" / "it's \"a\" $(touch ran) `touch ran`" / "hermes"
        self.save(str(path))
        self.runs_there(path)
        self.assertEqual([p for p in self.tmp.rglob("ran")], [])

    def test_the_home_of_another_user_and_a_home_variable_are_not_expanded(self):
        for path in ("~other/hermes", "$HOME/hermes", "x/~/hermes"):
            with self.subTest(path=path):
                self.board(parked_card())
                self.save(path)
                self.runs_there(self.tmp / path)        # a relative path starts at the current directory


class SshReasons(RemoteBase):
    """What the operator reads when `ssh` itself refuses (contract 12.44)."""

    UNKNOWN = ("No ED25519 host key is known for 10.0.0.2 and you have requested strict checking.\n"
               "Host key verification failed.")

    def error(self, stderr, **box):
        self.machines({key: value for key, value in dict(self.BOX, **box).items() if value is not None})
        self.env.update(FAKE_SSH_MODE="fail", FAKE_SSH_STDERR=stderr)
        return self.status()["error"]

    def test_an_unknown_host_key_names_the_command_that_shows_it(self):
        for box, command in (({"port": None}, "ssh will@10.0.0.2"), ({"port": 22}, "ssh will@10.0.0.2"),
                             ({"port": 2222}, "ssh -p 2222 will@10.0.0.2"),
                             ({"port": None, "user": None}, "ssh 10.0.0.2")):
            self.assertEqual(self.error(self.UNKNOWN, **box), "the host key of 10.0.0.2 is not known here; "
                             f'run "{command}" once as this user and check the key')

    def test_a_refused_key(self):
        self.assertEqual(self.error("will@10.0.0.2: Permission denied (publickey,password)."),
                         "10.0.0.2 refused the key; the key must work without a prompt for this user")

    def test_parked_names_the_machine_before_the_reason(self):
        self.error(self.UNKNOWN)
        r = self.cli("parked", "show", "--slug", "widgets", "--card", "t_ab12")
        self.assertEqual((r.returncode, r.stdout, r.stderr), (
            1, "", "projects.py: machine 'thebeast' did not answer: the host key of 10.0.0.2 is not known here; "
            'run "ssh -p 2222 will@10.0.0.2" once as this user and check the key\n'))

    def test_the_argument_list_of_ssh_does_not_change(self):
        self.error(self.UNKNOWN)
        self.assertEqual([call[:-1] for call in self.ssh_calls()], [RemoteSsh.OPTIONS + [
            "-i", str(self.user / ".ssh" / "beast_key"), "-o", "IdentitiesOnly=yes", "-p", "2222", "will@10.0.0.2"]])

    def test_the_same_words_from_a_command_on_the_other_machine_do_not_change(self):
        module = load_module()
        machine = module.load_machines(self.home)[0]
        for text in ("Host key verification failed.", "python3: Permission denied"):
            with mock.patch.dict(os.environ, self.env), self.assertRaises(module.RemoteError) as caught:
                module.ssh_json(machine, f"echo '{text}' >&2; exit 126")
            self.assertEqual(str(caught.exception), text)


class ParkedValues(ParkedBase):
    """The other machine cannot change what this machine knows (contract 12.44)."""

    def says(self, answer):
        self.env.update(FAKE_SSH_MODE="output", FAKE_SSH_STDOUT=json.dumps(answer))

    def test_an_escape_sequence_in_the_status_is_not_in_the_error(self):
        self.says({"refused": "status", "status": "ready\x1b[31mred\n\x9b2J token=abc123"})
        self.refused_with(self.answer(), "projects.py: card t_ab12 is  2J token=***; it waits for no answer\n")
        self.says({"refused": "status", "status": "ready\x1b[31mred"})
        self.refused_with(self.answer(), "projects.py: card t_ab12 is ready [31mred; it waits for no answer\n")

    def test_an_answer_without_a_status_cannot_be_read(self):
        for answer in ({"refused": "status"}, {"refused": "status", "status": " \n"}):
            self.says(answer)
            self.refused_with(self.answer(), "projects.py: machine 'thebeast' did not answer: "
                              "the machine gave no answer that can be read\n")

    def test_slug_owner_and_card_are_the_values_of_this_machine(self):
        card = {"kind": "WILL", "title": "t", "status": "blocked", "body": "", "comments": []}
        self.says({"card": dict(card, slug="other", owner="local", card="t_ffff")})
        r = self.show()
        self.assertEqual((r.returncode, r.stderr), (0, ""))
        self.assertEqual(json.loads(r.stdout), dict(card, slug="widgets", owner="thebeast", card="t_ab12"))


class ScrubbedMessages(RemoteBase):
    """A password with an `@` that is not escaped (contract 12.44)."""

    URL = "https://user:p" + "@ss@host.example/{}"

    def test_the_forge_of_an_unknown_host(self):
        repo = self.make_repo("r", remote=self.URL.format("a/b.git"))
        self.assertEqual(self.fails("add", "--slug", "r", "--client", "a", "--path", str(repo)),
                         "projects.py: cannot tell the forge for host 'host.example'; "
                         "set forge.type to github or gitea in .issue-flow.json of the repository\n")

    def test_a_url_without_an_owner(self):
        repo = self.make_repo("r", remote=self.URL.format("x"))
        self.assertEqual(self.fails("add", "--slug", "r", "--client", "a", "--path", str(repo)),
                         "projects.py: cannot read owner and repository from the remote URL "
                         "'https://***@host.example/x'\n")

    def test_a_clone_of_another_repository(self):
        repo = self.make_repo("r", remote=self.URL.format("a/b.git"))
        self.assertEqual(self.fails("add", "--slug", "r", "--client", "a", "--clone", self.URL.format("a/c.git"),
                                    "--dest", str(repo)),
                         f"projects.py: clone destination {repo} exists and is not empty: it is a clone of "
                         "https://***@host.example/a/b.git, not of https://***@host.example/a/c.git; the clone at "
                         f"{repo} was left in place, run the same command again to continue\n")

    def test_a_secret_in_the_query_or_the_fragment(self):
        """Contract 12.64."""
        for number, secret in enumerate(("?access_token=secret", "#secret")):
            with self.subTest(secret=secret):
                repo = self.make_repo(f"q{number}", remote=f"https://host.example/a/b{secret}")
                self.assertEqual(
                    self.fails("add", "--slug", "r", "--client", "a", "--clone", f"https://host.example/a/c{secret}",
                               "--dest", str(repo)),
                    f"projects.py: clone destination {repo} exists and is not empty: it is a clone of "
                    f"https://host.example/a/b, not of https://host.example/a/c; the clone at {repo} was left in place, "
                    "run the same command again to continue\n")

    def test_a_line_of_another_machine(self):
        self.env.update(FAKE_SSH_MODE="fail", FAKE_SSH_STDERR=f"fatal: cannot open {self.URL.format('x')} now")
        self.assertEqual(self.status()["error"], "fatal: cannot open https://***@host.example/x now")


class ParkedHere(ParkedBase):
    """A parked card of a project that this machine owns (contract 12.42). No call uses `ssh`."""

    def setUp(self):
        super().setUp()
        self.set_entry(owner="local")
        self.log.unlink()

    def here(self, *cards):
        self.fake_state(cards={"if-widgets": list(cards)})

    def cards_here(self):
        return json.loads(self.state.read_text())["cards"]["if-widgets"]

    def tearDown(self):
        self.assertEqual((self.ssh_calls(), self.board_calls()), ([], []))

    def test_show_gives_the_object_of_12_22_with_the_owner_local(self):
        self.here(parked_card(comments=[note("first")]))
        before = self.state.read_bytes()
        r = self.show()
        self.assertEqual((r.returncode, r.stderr), (0, ""))
        self.assertEqual(json.loads(r.stdout), {
            "slug": "widgets", "owner": "local", "card": "t_ab12", "kind": "WILL", "title": "approve the spend",
            "status": "blocked", "body": "Spend 20 USD?\nSay yes or no.",
            "comments": [{"author": "if-pm", "body": "first", "createdAt": 100}]})
        self.assertEqual(self.calls(), [self.show_call()])
        self.assertEqual(self.state.read_bytes(), before)
        self.assertEqual({json.loads(l)["home"] for l in self.log.read_text().splitlines()}, {str(self.home)})

    def test_answer_writes_the_comment_and_then_completes_the_card(self):
        self.here(parked_card())
        self.answered(self.answer("Yes, 'spend' $(it).\n"))
        self.assertEqual(self.calls(),
                         [self.show_call(), self.comment_call("Yes, 'spend' $(it)."), self.COMPLETE])
        self.assertEqual(self.cards_here(), [parked_card(status="done", result=RESULT, comments=[
            note(HEADER + "Yes, 'spend' $(it).", author="user", created=500)])])
        self.answered(self.answer("Yes, 'spend' $(it).\n"))
        self.assertEqual(self.calls()[3:], [self.show_call()])

    def test_the_refusals_have_the_texts_of_12_22(self):
        self.here(parked_card(title="no prefix"))
        self.refused_with(self.show(), NOT_PARKED)
        self.refused_with(self.answer(), NOT_PARKED)
        self.here(parked_card(status="done"))
        self.refused_with(self.answer(), NO_WAIT.format("done"))
        self.here()
        self.refused_with(self.show(), "projects.py: no such task: t_ab12\n")
        self.refused_with(self.answer(""), EMPTY)

    def test_a_missing_hermes_is_named(self):
        self.env["ISSUE_FLOW_HERMES_BIN"] = str(self.tmp / "no-hermes")
        self.refused_with(self.show(), "projects.py: machine 'local' did not answer: [Errno 2] No such file or "
                                       f"directory: '{self.tmp / 'no-hermes'}'\n")

    def test_a_file_in_the_current_directory_cannot_replace_a_module(self):
        (self.tmp / "shutil.py").write_text("open('planted', 'w')\n")     # `cli` runs in self.tmp
        self.here(parked_card())
        self.assertEqual(self.show().returncode, 0)
        self.assertFalse((self.tmp / "planted").exists())


class Request(RemoteBase):
    """`request` makes one issue on the repository of a project (contract 12.42)."""

    LIST = ["issue", "list", "--repo", "acme/widgets", "--state", "open", "--limit", "10000",
            "--json", "number,title,url"]
    LABELS = ["label", "list", "--repo", "acme/widgets", "--limit", "1000", "--json", "name"]
    URL = "https://github.com/acme/widgets/issues/100"

    def setUp(self):
        super().setUp()
        self.forge = self.tmp / "forge.json"
        self.env["FAKE_GH_STATE"] = str(self.forge)
        self.log.unlink()

    def create_label(self, name="oversight"):
        return ["label", "create", f"from:{name}", "--repo", "acme/widgets", "--color", "C5DEF5",
                "--description", f"A request from {name}"]

    def create(self, title="Add a report", name="oversight"):
        return ["issue", "create", "--repo", "acme/widgets", "--title", title, "--body-file", "-",
                "--label", f"from:{name}"]

    def gh_calls(self):
        return [json.loads(l) for l in self.gh_log.read_text().splitlines()] if self.gh_log.exists() else []

    def request(self, title="Add a report", text="What and why.\n", *more):
        path = self.tmp / "text.md"
        path.write_bytes(text if isinstance(text, bytes) else text.encode("utf-8"))
        return self.cli("request", "--slug", "widgets", f"--title={title}", "--text-file", str(path), *more)

    def gives(self, result, **changes):
        self.assertEqual((result.returncode, result.stderr), (0, ""))
        self.assertEqual(json.loads(result.stdout),
                         dict({"slug": "widgets", "issue": 100, "url": self.URL, "created": True}, **changes))

    def refused_with(self, result, message, calls=()):
        self.assertEqual((result.returncode, result.stdout, result.stderr), (1, "", message))
        self.assertEqual(self.gh_calls(), list(calls))

    def test_makes_the_label_and_one_issue_for_each_owner_without_a_hermes_or_ssh_call(self):
        for owner in ("thebeast", "local"):
            with self.subTest(owner=owner):
                self.set_entry(owner=owner)
                self.forge.unlink(missing_ok=True)
                self.gh_log.unlink(missing_ok=True)
                before = self.snapshot(self.repo)
                self.gives(self.request(" Add a report ", "What `x` and\r\n$(why).\n"))
                self.assertEqual(self.gh_calls(), [self.LIST, self.LABELS, self.create_label(), self.create()])
                self.assertEqual(json.loads(self.forge.read_text()), {
                    "labels": {"acme/widgets": ["from:oversight"]},
                    "issues": {"acme/widgets": [{"number": 100, "title": "Add a report", "url": self.URL,
                                                 "state": "OPEN", "body": "What `x` and\n$(why).",
                                                 "labels": ["from:oversight"]}]}})
                self.assertEqual((self.calls(), self.ssh_calls()), ([], []))
                self.assertEqual(self.snapshot(self.repo), before)

    def test_an_open_issue_with_the_same_title_is_returned_and_none_is_made(self):
        self.gives(self.request())
        before = self.forge.read_bytes()
        self.gh_log.unlink()
        self.gives(self.request("  ADD a Report "), created=False)
        self.assertEqual(self.gh_calls(), [self.LIST])
        self.assertEqual(self.forge.read_bytes(), before)

    def test_a_closed_issue_with_the_same_title_does_not_count(self):
        self.gives(self.request())
        state = json.loads(self.forge.read_text())
        state["issues"]["acme/widgets"][0]["state"] = "CLOSED"
        self.forge.write_text(json.dumps(state))
        self.gh_log.unlink()
        self.gives(self.request(), issue=101, url="https://github.com/acme/widgets/issues/101")
        self.assertEqual(self.gh_calls(), [self.LIST, self.LABELS, self.create()])

    def test_from_names_another_sender(self):
        self.gives(self.request("Add a report", "x", "--from", "gadgets"))
        self.assertEqual(self.gh_calls()[2:], [self.create_label("gadgets"), self.create(name="gadgets")])

    def test_a_title_that_starts_with_a_dash_and_the_longest_values_are_accepted(self):
        self.gives(self.request("--web"))
        self.gives(self.request("t" * 256, "x" * 65536), issue=101,
                   url="https://github.com/acme/widgets/issues/101")

    def test_refuses_bad_input_before_any_call(self):
        for title, message in ((" ", "the title is empty"), ("a\nb", "the title has a control character"),
                               ("a\x07", "the title has a control character"),
                               ("t" * 257, "the title has 257 characters; the limit is 256")):
            self.refused_with(self.request(title), f"projects.py: {message}\n")
        for text, message in (("\n", "the text is empty"), (b"\xff", "cannot read the text file: it is not UTF-8 text"),
                              ("a\x07b", "the text has a control character; only newline and tab are allowed"),
                              ("x" * 65537, "the text has 65537 characters; the limit is 65536")):
            self.refused_with(self.request(text=text), f"projects.py: {message}\n")
        self.refused_with(self.request("t", "x", "--from", "A b"),
                          "projects.py: sender 'A b' is not valid: use [a-z0-9][a-z0-9-]{0,40}\n")
        r = self.cli("request", "--slug", "ghost", "--title", "t", "--text-file", str(self.repo / "README.md"))
        self.refused_with(r, "projects.py: no project with slug 'ghost'\n")

    def test_refuses_a_forge_that_is_not_github(self):
        self.set_entry(forge={"type": "gitea", "owner": "acme", "repo": "widgets"})
        self.refused_with(self.request(), "projects.py: cannot make the issue: the forge is gitea\n")
        self.set_entry(forge=None)
        self.refused_with(self.request(), "projects.py: cannot make the issue: the forge is not known\n")

    def test_a_failing_gh_is_named_without_a_credential(self):
        self.env["FAKE_GH_FAIL_ON"] = "issue create"
        self.refused_with(self.request(), "projects.py: gh failed: gh: boom on issue create\n",
                          [self.LIST, self.LABELS, self.create_label(), self.create()])
        fake = self.tmp / "gh-token"
        fake.write_text("#!/bin/sh\necho 'bad token: ghp_abcdefghijklmnop1234' >&2\nexit 1\n")
        fake.chmod(0o755)
        self.env["ISSUE_FLOW_GH_BIN"] = str(fake)
        self.gh_log.unlink()
        self.refused_with(self.request(), "projects.py: gh failed: bad token: ***\n")

    def test_output_of_gh_that_cannot_be_read_is_named(self):
        self.env["FAKE_GH_STDOUT"] = "nothing"
        self.refused_with(self.request(), "projects.py: gh printed no list of issues\n", [self.LIST])
        for name, labels, message in (
                ("labels", "nothing", "gh printed no list of labels"),
                ("create", '[{"name": "from:oversight"}]',
                 "gh printed no address of the new issue; run the same command again to find it")):
            fake = self.tmp / f"gh-{name}"
            fake.write_text(f"#!/bin/sh\ncase \"$1 $2\" in\n'issue list') echo '[]' ;;\n"
                            f"'label list') echo '{labels}' ;;\n'issue create') echo done ;;\nesac\n")
            fake.chmod(0o755)
            self.env["ISSUE_FLOW_GH_BIN"] = str(fake)
            r = self.request()
            self.assertEqual((r.returncode, r.stdout, r.stderr), (1, "", f"projects.py: {message}\n"))

    def test_a_gh_that_does_not_answer_is_named(self):
        module = load_module()
        fake = self.tmp / "gh-slow"
        fake.write_text("#!/bin/sh\nexec sleep 20\n")
        fake.chmod(0o755)
        with mock.patch.dict(os.environ, ISSUE_FLOW_GH_BIN=str(fake)), mock.patch.object(module, "GH_SECONDS", 1):
            with self.assertRaises(module.ProjectsError) as caught:
                module.run_gh(["issue", "list"])
        self.assertEqual(str(caught.exception), "gh did not answer within 1 seconds")


class ParsingHelpers(unittest.TestCase):
    def test_owner_repo_and_host(self):
        m = load_module()
        cases = {"https://github.com/acme/widgets.git": ("github.com", ("acme", "widgets")),
                 "git@github.com:acme/widgets.git": ("github.com", ("acme", "widgets")),
                 "ssh://git@gitea.example.com:2222/team/app": ("gitea.example.com", ("team", "app")),
                 "https://host/sub/path/team/app.git/": ("host", ("team", "app")),
                 "/tmp/remotes/acme/widgets.git": ("", ("acme", "widgets"))}
        for url, (host, pair) in cases.items():
            self.assertEqual(m.remote_host(url), host, url)
            self.assertEqual(m.owner_repo(url), pair, url)
        with self.assertRaises(m.ProjectsError):
            m.owner_repo("https://github.com/onlyone")

    def test_scrub_hides_credentials(self):
        m = load_module()
        self.assertEqual(m.scrub("clone https://u:tok@github.com/a/b failed"), "clone https://***@github.com/a/b failed")

    def test_scrub_hides_a_password_with_an_at_sign(self):
        m = load_module()
        for text, shown in (("https://user:p" + "@ss@host/x", "https://***@host/x"),
                            ("a https://u:p" + "@s@s@h/x b://k" + "@h/y@z c@d", "a https://***@h/x b://***@h/y@z c@d"),
                            ("https://host/a@b", "https://host/a@b"), ("git@host:a/b.git", "git@host:a/b.git")):
            self.assertEqual(m.scrub(text), shown)

    def test_scrub_takes_the_query_and_the_fragment_out(self):
        """Contract 12.64. What closes the URL in the sentence stays."""
        m = load_module()
        url = "https://github.com/acme/other"
        for secret in ("?access_token=abc", "#abc", "?a=b;c,d&e=f#g", "?next=https://h/x?token=abc", "?"):
            for end in ("; not", ", not", ".", ")", "'", '"', "': not", "", " not"):
                with self.subTest(secret=secret, end=end):
                    self.assertEqual(m.scrub(f"see {url}{secret}{end}"), f"see {url}{end}")
        for text, shown in ((f"{url}?a=b\n{url}#c d", f"{url}\n{url} d"),
                            ("https://user:p" + "@ss@host/x?token=abc; not", "https://***@host/x; not"),
                            ("ssh://git@host/a/b?c", "ssh://***@host/a/b"),
                            ("is it #5? yes", "is it #5? yes"), (f"{url} #5? yes", f"{url} #5? yes")):
            with self.subTest(text=text):
                self.assertEqual(m.scrub(text), shown)

    def test_the_host_of_a_url_with_an_at_sign_in_the_password(self):
        m = load_module()
        self.assertEqual(m.remote_host("https://user:p" + "@ss@host:8443/a/b.git"), "host")
        self.assertTrue(m.same_url("https://user:p" + "@ss@github.com/a/b", "git@github.com:a/b.git"))


class ReadmeTwoMachines(unittest.TestCase):
    """The README section "Two machines" (contract 12.44)."""

    def setUp(self):
        text = (ROOT / "README.md").read_text(encoding="utf-8")
        self.section = text.split("\n### Two machines\n")[1].split("\n### ")[0]
        self.lines = [re.sub(r"\s+#.*$", "", line).strip() for block in
                      re.findall(r"```bash\n(.*?)```", self.section, re.S) for line in block.splitlines() if line.strip()]

    def test_the_seven_steps_are_in_their_order(self):
        self.assertEqual(re.findall(r"(?m)^(\d)\. \*\*(.+?)\*\*", self.section), [
            ("1", "Install this version on both machines."), ("2", "A project that was moved by hand."),
            ("3", "Prepare the machine that calls."), ("4", "Prepare the target"),
            ("5", "Look first, then transfer."), ("6", "Restart a gateway only when the output names it."),
            ("7", "To go back")])

    def test_the_point_on_a_project_that_was_moved_by_hand(self):
        point = " ".join(self.section.split("2. **A project that was moved by hand.**")[1].split("\n3. **")[0].split())
        for text in ("Do this after step 1 and before the first transfer.",
                     "On the machine that does not run the project any more",
                     "python3 $P set --slug <slug> --owner <machine> hermes -p default gateway restart",
                     "No owner counts as `local`. So both machines are owners"):
            self.assertIn(text, point)

    def test_the_source_restarts_first_when_both_sides_need_it(self):
        point = " ".join(self.section.split("6. **Restart a gateway only when the output names it.**")[1]
                         .split("\n7. **")[0].split())
        self.assertIn("For each other side, restart the gateway of that machine, the source first.", point)

    def test_the_commands_on_a_card_with_a_deadline_are_the_ones_that_run_with_the_real_hermes(self):
        """`RealHermesHold` runs `README_HOLD` (contract 12.187)."""
        paragraph = self.section.split("**Cards that stop a transfer.**")[1].split("\n5. **")[0]
        block = re.search(r"```bash\n(.*?)```", paragraph, re.S).group(1)
        self.assertEqual(block.splitlines(), list(README_HOLD))
        self.assertIn("`archive` removes the workspace and the worktree of the card.", " ".join(paragraph.split()))

    def test_the_board_moves_with_the_project(self):
        """Contract 12.188."""
        text = " ".join(self.section.split())
        for sentence in ("The board moves with all of its cards.",
                         "A card in `todo` does not stop it while one of its parents is open. With `--no-cards`, each card "
                         "in `todo` stops it.",
                         "**The board moves with the project.** Each card keeps its id, its state, its comments and its "
                         "attachments.",
                         "Nobody works on the board during a move. When `transfer` sees a new row on the old board, it stops. "
                         "Run the same command again. It does not see a change without a new row, or a write directly before "
                         "it retires the board. Such a write is only in the folder `retired.source`.",
                         "With `--no-cards`, the cards stay on the old machine, and each open card gets a comment that starts "
                         "with \"Moved:\". A new machine without a board of the project gets an empty one. A machine that "
                         "had the project before keeps its old board and the cards on it. Look at them before the PM starts "
                         "there. When an earlier move retired that board, `transfer` stops and names the step."):
            self.assertIn(sentence, text)
        self.assertNotIn("The new machine gets a new board", text)

    def test_each_command_of_projects_py_is_accepted(self):
        module = load_module()
        calls = [shlex.split(line.replace("<server id>", CHANNEL))[2:] for line in self.lines
                 if line.startswith("python3 $P ")]
        for call in calls:
            args = module.build_parser().parse_args(call)
            self.assertIn((args.command, getattr(args, "action", None)), module.COMMANDS)
        self.assertEqual([" ".join(call) for call in calls], [
            "set --slug <slug> --owner <machine>",
            f"settings set --key discord.guildId --value {CHANNEL}", "machines", "remote-status --slug gadgets",
            "transfer --slug widgets --to thebeast --dry-run", "transfer --slug widgets --to thebeast",
            "transfer --slug widgets --from thebeast --dry-run", "transfer --slug widgets --from thebeast",
            "leftovers --slug widgets", "leftovers --slug widgets --clear --dry-run", "leftovers --slug widgets --clear"])
        self.assertIn("discord.guildId", module.SETTINGS)

    def test_every_other_command_is_a_known_one(self):
        install = (ROOT / "install.sh").read_text(encoding="utf-8")
        others = [line for line in self.lines if not line.startswith("python3 $P ")]
        self.assertEqual(others, [
            "./install.sh --create-profiles", "./install.sh --dashboard-plugin",
            "P=~/.hermes/issue-flow/projects.py", "hermes -p default gateway restart",
            "ssh -o BatchMode=yes will@10.0.0.2 true", "hermes -p default config set kanban.review_dispatch false",
            "hermes -p default config set kanban.auto_decompose false",
            "P=~/.hermes/issue-flow/projects.py", *README_HOLD, "P=~/.hermes/issue-flow/projects.py",
            "hermes -p default gateway restart",
            "P=~/.hermes/issue-flow/projects.py", "P=~/.hermes/issue-flow/projects.py"])
        for option in ("--create-profiles", "--dashboard-plugin"):
            self.assertIn(f"\n    {option}) ", install)


class ConfigEdit(unittest.TestCase):
    """edit_channel_prompt on config.yaml text: only the one mapping changes, odd shapes fail closed."""

    def setUp(self):
        self.m = load_module()

    def edit(self, text, value="hello", channel=CHANNEL):
        return self.m.edit_channel_prompt(text, channel, value)

    def test_empty_file_gets_the_block(self):
        self.assertEqual(self.edit(""), f"discord:\n  channel_prompts:\n    '{CHANNEL}': \"hello\"\n")

    def test_no_discord_key_appends_without_touching_the_rest(self):
        old = "# top comment\nmodel: x\nagent:\n  a: 1\n"
        self.assertEqual(self.edit(old), old + f"discord:\n  channel_prompts:\n    '{CHANNEL}': \"hello\"\n")

    def test_missing_final_newline(self):
        self.assertTrue(self.edit("model: x").startswith("model: x\ndiscord:\n"))

    def test_discord_without_channel_prompts_gets_it_at_the_end_of_the_block(self):
        old = "discord:\n  require_mention: false  # keep\n  auto_thread: true\n\n# next\nother: 1\n"
        new = self.edit(old)
        self.assertEqual(new, "discord:\n  require_mention: false  # keep\n  auto_thread: true\n"
                              f"  channel_prompts:\n    '{CHANNEL}': \"hello\"\n\n# next\nother: 1\n")

    def test_empty_discord_block(self):
        self.assertEqual(self.edit("discord:\nother: 1\n"),
                         f"discord:\n  channel_prompts:\n    '{CHANNEL}': \"hello\"\nother: 1\n")

    def test_flow_empty_mapping_becomes_a_block(self):
        old = "discord:\n  channel_prompts: {}\n  x: 1\n"
        self.assertEqual(self.edit(old), f"discord:\n  channel_prompts:\n    '{CHANNEL}': \"hello\"\n  x: 1\n")

    def test_entry_is_added_after_the_existing_ones_and_replaced_in_place(self):
        old = ("discord:\n  channel_prompts:\n    '222': |\n      multi\n\n      line\n"
               "    \"333\": plain text\n  after: 1\n")
        added = self.edit(old)
        self.assertEqual(added, old.replace("  after: 1\n", f"    '{CHANNEL}': \"hello\"\n  after: 1\n"))
        replaced = self.edit(added, "second")
        self.assertEqual(replaced, old.replace("  after: 1\n", f"    '{CHANNEL}': \"second\"\n  after: 1\n"))
        self.assertEqual(self.edit(replaced, None), old)

    def test_replace_removes_a_block_scalar_entry_completely(self):
        old = (f"discord:\n  channel_prompts:\n    {CHANNEL}: |\n      old\n\n      text\n    '222': keep\n")
        self.assertEqual(self.edit(old), f"discord:\n  channel_prompts:\n    '{CHANNEL}': \"hello\"\n    '222': keep\n")
        self.assertEqual(self.edit(old, None), "discord:\n  channel_prompts:\n    '222': keep\n")

    def test_removing_the_last_entry_leaves_an_empty_mapping(self):
        old = f"discord:\n  channel_prompts:\n    '{CHANNEL}': \"x\"\n  other: 1\n"
        self.assertEqual(self.edit(old, None), "discord:\n  channel_prompts: {}\n  other: 1\n")

    def test_remove_when_nothing_is_there_changes_nothing(self):
        for old in ("", "a: 1\n", "discord:\n  x: 1\n", "discord:\n  channel_prompts: {}\n",
                    "discord:\n  channel_prompts:\n    '222': a\n"):
            self.assertEqual(self.edit(old, None), old)

    def test_same_prompt_is_a_no_change(self):
        once = self.edit("a: 1\n")
        self.assertEqual(self.edit(once), once)

    def test_four_space_indent(self):
        old = "discord:\n    require_mention: false\n    channel_prompts:\n        '222': a\n"
        self.assertEqual(self.edit(old), old + f"        '{CHANNEL}': \"hello\"\n")

    def test_value_is_a_json_string_with_escapes(self):
        new = self.edit("", 'a "q"\nb: \\ é #')
        self.assertIn(f"'{CHANNEL}': " + json.dumps('a "q"\nb: \\ é #', ensure_ascii=False), new)

    def test_other_discord_blocks_and_keys_with_the_same_words_are_left_alone(self):
        old = "telegram:\n  channel_prompts:\n    '1': a\ndiscord:\n  other: 1\n"
        self.assertEqual(self.edit(old), old + f"  channel_prompts:\n    '{CHANNEL}': \"hello\"\n")

    def test_fails_closed_on_shapes_it_does_not_understand(self):
        shapes = {
            "flow discord": "discord: {require_mention: false}\n",
            "null discord": "discord:\n".replace("discord:", "discord: ~"),
            "two discord keys": "discord:\n  a: 1\ndiscord:\n  b: 2\n",
            "flow channel_prompts": "discord:\n  channel_prompts: {'1': a}\n",
            "scalar channel_prompts": "discord:\n  channel_prompts: text\n",
            "list channel_prompts": "discord:\n  channel_prompts:\n    - a\n    - b\n",
            "two channel_prompts": "discord:\n  channel_prompts:\n    '1': a\n  channel_prompts:\n    '2': b\n",
            "channel twice": f"discord:\n  channel_prompts:\n    '{CHANNEL}': a\n    {CHANNEL}: b\n",
            "uneven entries": "discord:\n  channel_prompts:\n      '1': a\n    '2': b\n",
            "tab": "discord:\n\tchannel_prompts:\n",
            "crlf": "discord:\r\n  a: 1\r\n",
            "two documents": "a: 1\n---\nb: 2\n",
            "anchor": "discord: &d\n  a: 1\n",
        }
        for name, old in shapes.items():
            for value in ("x", None):
                with self.assertRaises(self.m.ProjectsError, msg=f"{name} / {value}"):
                    self.edit(old, value)

    def test_check_chars(self):
        m = self.m
        for bad in ("a\u2028b", "a\x00b", "a\x85b", "a\ufeffb", "a\x1bb"):
            self.assertTrue(m.ODD_CHARS.search(bad), repr(bad))
        self.assertFalse(m.ODD_CHARS.search("é 日本 😀\nline"))


# ---- the second version: settings, clients, Discord, new repositories (section 11) ------------

TOKEN = "dummy-token-for-tests.AbC123_xyz-NOT-REAL"
NO_TOKEN = ("no Discord bot token: DISCORD_BOT_TOKEN is not in the environment of this process "
            "and not in the .env file of the Hermes home")
GUILD = "800000000000000001"
GUILD2 = "800000000000000002"
CAT_A, CAT_B = "700000000000000001", "700000000000000002"
CH_1, CH_2, CH_3 = "600000000000000001", "600000000000000002", "600000000000000003"


class FakeDiscord:
    """A fake Discord API on 127.0.0.1 served from a thread of the test process. Every request is
    recorded in `requests` ({method, path, auth, body}). `script[(method, path)]` is a list of
    (status, body, headers) answers given once, before the normal one. `topics` and `messages` hold
    what the calls wrote."""

    def __init__(self, guilds=None, channels=None):
        self.guilds = guilds if guilds is not None else [{"id": GUILD, "name": "Acme HQ"}]
        self.channels = channels if channels is not None else {GUILD: []}
        self.requests = []
        self.script = {}
        self.counter = 500000000000000000
        self.topics = {}
        self.messages = {}
        self.bots = []          # the tokens of other bots that the fake takes
        self.authors = {}       # message id -> the Authorization of its author. Only the author edits a message.
        self.slow = 0           # seconds before a post is stored, so that two runs can meet
        fake = self

        class Handler(http.server.BaseHTTPRequestHandler):
            def log_message(self, *args):
                pass

            def answer(self, status, body, headers=None):
                data = b"" if status == 204 else json.dumps(body).encode()
                self.send_response(status)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(data)))
                for key, value in (headers or {}).items():
                    self.send_header(key, value)
                self.end_headers()
                self.wfile.write(data)

            def handle_any(self, method):
                length = int(self.headers.get("Content-Length") or 0)
                body = json.loads(self.rfile.read(length)) if length else None
                fake.requests.append({"method": method, "path": self.path, "auth": self.headers.get("Authorization"),
                                      "body": body, "agent": self.headers.get("User-Agent")})
                queued = fake.script.get((method, self.path))
                if queued:
                    status, payload, headers = queued.pop(0)
                    if status is None:      # no answer: the connection ends before a byte of it
                        self.close_connection = True
                        return None
                    return self.answer(status, payload, headers)
                if self.headers.get("Authorization") not in ["Bot " + token for token in (TOKEN, *fake.bots)]:
                    return self.answer(401, {"message": "401: Unauthorized", "code": 0})
                parts = self.path.strip("/").split("/")
                if method == "GET" and parts == ["users", "@me", "guilds"]:
                    return self.answer(200, fake.guilds)
                if parts[0] == "guilds" and len(parts) >= 2:
                    guild = next((g for g in fake.guilds if g["id"] == parts[1]), None)
                    if guild is None:
                        return self.answer(404, {"message": "Unknown Guild", "code": 10004})
                    if method == "GET" and len(parts) == 2:
                        return self.answer(200, guild)
                    if parts[2:] == ["channels"]:
                        chans = fake.channels.setdefault(parts[1], [])
                        if method == "GET":
                            return self.answer(200, chans)
                        if method == "POST":
                            fake.counter += 1
                            made = dict(body, id=str(fake.counter), position=len(chans))
                            chans.append(made)
                            return self.answer(201, made)
                if method == "GET" and parts[0] == "channels" and parts[2:] == ["messages?limit=100"]:
                    return self.answer(200, [{"id": id_, "content": m["content"]}
                                             for id_, m in reversed(fake.messages.items()) if m["channel"] == parts[1]])
                if method == "POST" and len(parts) == 5 and parts[0] == "channels" and parts[4] == "threads":
                    return self.answer(201, {"id": parts[3], "name": body["name"]})
                if method == "POST" and len(parts) == 3 and parts[0] == "channels" and parts[2] == "messages":
                    time.sleep(fake.slow)
                    fake.counter += 1
                    made = str(fake.counter)
                    fake.messages[made] = {"channel": parts[1], "content": (body or {}).get("content"), "pinned": False}
                    fake.authors[made] = self.headers.get("Authorization")
                    return self.answer(200, dict(body or {}, id=made, channel_id=parts[1]))
                if parts[0] == "channels" and len(parts) == 2:
                    if method == "PATCH":
                        fake.topics[parts[1]] = body["topic"]
                    return self.answer(200, {"id": parts[1], "topic": fake.topics.get(parts[1])})
                if parts[0] == "channels" and parts[2:3] == ["messages"] and len(parts) >= 4:
                    message = fake.messages.get(parts[-1])
                    if message is None or message["channel"] != parts[1]:
                        return self.answer(404, {"message": "Unknown Message", "code": 10008})
                    if len(parts) == 5 and parts[3] == "pins":
                        message["pinned"] = method == "PUT"
                        return self.answer(204, None)
                    if method == "PATCH":
                        who = self.headers.get("Authorization")
                        if fake.authors.get(parts[-1], who) != who:
                            return self.answer(403, {"message": "Cannot edit a message authored by another user",
                                                     "code": 50005})
                        message["content"] = body["content"]
                    return self.answer(200, {"id": parts[3], "content": message["content"], "pinned": message["pinned"]})
                self.answer(404, {"message": "Unknown route", "code": 0})

            def do_GET(self):
                self.handle_any("GET")

            def do_POST(self):
                self.handle_any("POST")

            def do_PATCH(self):
                self.handle_any("PATCH")

            def do_PUT(self):
                self.handle_any("PUT")

            def do_DELETE(self):
                self.handle_any("DELETE")

        self.server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.url = f"http://127.0.0.1:{self.server.server_address[1]}"
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()

    def stop(self):
        self.server.shutdown()
        self.server.server_close()
        self.thread.join(5)

    def posts(self):
        """The bodies of the calls that make a channel or a category."""
        return [r["body"] for r in self.requests if r["method"] == "POST" and r["path"].endswith("/channels")]

    def calls(self):
        return [(r["method"], r["path"], r["body"]) for r in self.requests]


class DiscordBase(Base):
    def setUp(self):
        super().setUp()
        self.discord = FakeDiscord()
        self.addCleanup(self.discord.stop)
        self.env.update(DISCORD_BOT_TOKEN=TOKEN, ISSUE_FLOW_DISCORD_API=self.discord.url)

    def chan(self, id_, name, type_=0, parent=None, position=0):
        c = {"id": id_, "name": name, "type": type_, "position": position}
        if parent:
            c["parent_id"] = parent
        return c

    def seed_channels(self, guild=GUILD):
        self.discord.channels[guild] = [
            self.chan(CAT_A, "Acme", 4, position=1), self.chan(CAT_B, "Globex", 4, position=0),
            self.chan(CH_3, "general", 0, CAT_A, position=1), self.chan(CH_2, "widgets", 0, CAT_A, position=0),
            self.chan(CH_1, "lobby", 0, None, position=5), self.chan("600000000000000009", "voice", 2, CAT_A),
            self.chan("600000000000000008", "news", 5, CAT_A)]

    def seed_registry(self, projects=(), clients=None):
        self.registry.parent.mkdir(parents=True, exist_ok=True)
        data = {"version": 1, "projects": list(projects)}
        if clients is not None:
            data["clients"] = clients
        self.registry.write_text(json.dumps(data))

    def everything_written(self):
        """All the bytes of every file of the test's temporary tree."""
        return b"".join(f.read_bytes() for f in self.tmp.rglob("*") if f.is_file() and not f.is_symlink())

    def assert_token_nowhere(self, *results):
        for r in results:
            self.assertNotIn(TOKEN, r.stdout)
            self.assertNotIn(TOKEN, r.stderr)
        self.assertNotIn(TOKEN.encode(), self.everything_written())


class DiscordChannels(DiscordBase):
    def test_lists_text_channels_in_discords_order_with_the_project_they_are_bound_to(self):
        self.seed_channels()
        self.seed_registry([{"slug": "w", "client": "acme", "path": "/x", "board": "if-w", "discordChannel": CH_2}])
        r = self.cli("discord", "channels")
        out = json.loads(r.stdout)
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(out["guild"], {"id": GUILD, "name": "Acme HQ"})
        self.assertEqual(out["categories"], [{"id": CAT_B, "name": "Globex"}, {"id": CAT_A, "name": "Acme"}])
        self.assertEqual(out["channels"], [{"id": CH_1, "name": "lobby", "category": None, "boundTo": None},
                                           {"id": CH_2, "name": "widgets", "category": CAT_A, "boundTo": "w"},
                                           {"id": CH_3, "name": "general", "category": CAT_A, "boundTo": None}])
        self.assertEqual([(q["method"], q["path"]) for q in self.discord.requests],
                         [("GET", "/users/@me/guilds"), ("GET", f"/guilds/{GUILD}/channels")])
        self.assertEqual({q["auth"] for q in self.discord.requests}, {"Bot " + TOKEN})
        self.assertEqual(len(r.stdout.splitlines()), 1)
        self.assert_token_nowhere(r)

    def test_no_token_is_one_line_and_no_request(self):
        self.env.pop("DISCORD_BOT_TOKEN")
        for args in (("discord", "channels"), ("discord", "create-channel", "--name", "x")):
            err = self.fails(*args, text="no Discord bot token")
            self.assertNotIn(TOKEN, err)
        self.assertEqual(self.discord.requests, [])

    def test_the_token_falls_back_to_the_env_file_of_the_hermes_home(self):
        self.env.pop("DISCORD_BOT_TOKEN")
        for line in (f"DISCORD_BOT_TOKEN={TOKEN}", f'export DISCORD_BOT_TOKEN="{TOKEN}"'):
            (self.home / ".env").write_text(f"OTHER=1\n{line}\n")
            r = self.cli("discord", "channels")
            self.assertEqual(r.returncode, 0, r.stderr)
            self.assertNotIn(TOKEN, r.stdout + r.stderr)
        self.assertTrue(self.discord.requests)

    def test_an_env_file_without_the_token_is_no_token(self):
        self.env.pop("DISCORD_BOT_TOKEN")
        (self.home / ".env").write_text("OTHER=1\n")
        self.fails("discord", "channels", text="no Discord bot token")
        self.assertEqual(self.discord.requests, [])

    def test_a_rejected_token_401(self):
        self.env["DISCORD_BOT_TOKEN"] = "another-dummy-token-401"
        err = self.fails("discord", "channels", text="rejected the bot token")
        self.assertIn("401", err)
        self.assertNotIn("another-dummy-token-401", err)

    def test_403_reading_and_creating(self):
        self.discord.script[("GET", f"/guilds/{GUILD}/channels")] = [(403, {"message": "Missing Access", "code": 50001}, {})]
        self.fails("discord", "channels", text="may not read this server's channels")
        self.discord.script[("POST", f"/guilds/{GUILD}/channels")] = [(403, {"message": "Missing Permissions", "code": 50013}, {})]
        err = self.fails("discord", "create-channel", "--name", "x")
        self.assertIn("the bot lacks the Manage Channels permission in this server", err)

    def test_a_rate_limit_is_retried_once_after_retry_after(self):
        path = f"/guilds/{GUILD}/channels"
        self.discord.script[("GET", path)] = [(429, {"message": "slow down", "retry_after": 0.05, "global": False}, {})]
        self.seed_channels()
        out = self.ok("discord", "channels")
        self.assertEqual(len(out["channels"]), 3)
        self.assertEqual([q["path"] for q in self.discord.requests].count(path), 2)

    def test_a_second_429_is_an_error(self):
        path = f"/guilds/{GUILD}/channels"
        self.discord.script[("GET", path)] = [(429, {"retry_after": 0.01}, {}), (429, {"retry_after": 0.01}, {})]
        self.fails("discord", "channels", text="rate limiting")
        self.assertEqual([q["path"] for q in self.discord.requests].count(path), 2, "one retry, not more")

    def test_a_long_retry_after_is_bounded(self):
        module = load_module()
        slept = []
        self.discord.script[("GET", "/users/@me/guilds")] = [(429, {"retry_after": 3600}, {})]
        with mock.patch.dict(os.environ, self.env), mock.patch.object(module.time, "sleep", side_effect=slept.append):
            self.assertEqual(module.discord_request("GET", "/users/@me/guilds"), self.discord.guilds)
        self.assertEqual(slept, [module.RATE_LIMIT_WAIT_MAX])

    def test_two_guilds_without_a_setting_name_both(self):
        self.discord.guilds = [{"id": GUILD, "name": "Acme HQ"}, {"id": GUILD2, "name": "Other"}]
        err = self.fails("discord", "channels", text="2 servers")
        self.assertIn(f"Acme HQ ({GUILD})", err)
        self.assertIn(f"Other ({GUILD2})", err)
        self.assertIn("discord.guildId", err)
        self.ok("settings", "set", "--key", "discord.guildId", "--value", GUILD2)
        self.discord.channels[GUILD2] = [self.chan(CH_1, "lobby")]
        out = self.ok("discord", "channels")
        self.assertEqual(out["guild"], {"id": GUILD2, "name": "Other"})
        self.assertIn(("GET", f"/guilds/{GUILD2}"), [(q["method"], q["path"]) for q in self.discord.requests])

    def test_no_guild_at_all(self):
        self.discord.guilds = []
        self.fails("discord", "channels", text="not in any Discord server")

    def test_the_server_cannot_be_reached(self):
        self.discord.stop()
        err = self.fails("discord", "channels", text="cannot reach Discord")
        self.assertNotIn(TOKEN, err)


class DiscordCreateChannel(DiscordBase):
    def test_name_is_normalised(self):
        m = load_module()
        for raw, wanted in (("My Project_2!!", "my-project-2"), ("--Widgets--", "widgets"), ("A  B", "a-b"),
                            ("ÄÖ x", "x"), ("a" * 150, "a" * 100)):
            self.assertEqual(m.channel_name(raw), wanted, raw)
        with self.assertRaises(m.ProjectsError):
            m.channel_name("!!!")

    def test_create_with_a_category_id_then_reuse_the_channel(self):
        self.seed_channels()
        out = self.ok("discord", "create-channel", "--name", "New Thing", "--category", CAT_A, "--topic", "hello")
        self.assertEqual(out["created"], {"category": False, "channel": True})
        self.assertEqual(out["channel"]["name"], "new-thing")
        self.assertEqual(out["channel"]["category"], CAT_A)
        self.assertEqual(self.discord.posts(), [{"name": "new-thing", "type": 0, "parent_id": CAT_A, "topic": "hello"}])
        again = self.ok("discord", "create-channel", "--name", "NEW thing", "--category", CAT_A)
        self.assertEqual(again["channel"], out["channel"])
        self.assertEqual(again["created"], {"category": False, "channel": False})
        self.assertEqual(len(self.discord.posts()), 1, "an existing channel of the same name is reused")

    def test_the_same_name_under_another_category_is_a_new_channel(self):
        self.seed_channels()
        self.ok("discord", "create-channel", "--name", "widgets", "--category", CAT_B)
        self.assertEqual(self.discord.posts(), [{"name": "widgets", "type": 0, "parent_id": CAT_B}])
        self.ok("discord", "create-channel", "--name", "widgets")        # no category: a third one
        self.assertEqual(self.discord.posts()[-1], {"name": "widgets", "type": 0})

    def test_a_category_that_is_not_one_is_refused(self):
        self.seed_channels()
        self.fails("discord", "create-channel", "--name", "x", "--category", CH_2, text="is not a category")
        self.fails("discord", "create-channel", "--name", "x", "--category", "12", text="discord channel")
        self.fails("discord", "create-channel", "--name", "x", "--category", CAT_A, "--client", "acme",
                   text="not both")
        self.assertEqual(self.discord.posts(), [])

    def test_with_a_client_the_category_is_created_once_and_stored(self):
        self.seed_registry(clients=[{"slug": "acme", "name": "Acme Corp", "githubOwner": None,
                                     "discordCategory": None, "dataDir": None}])
        out = self.ok("discord", "create-channel", "--name", "widgets", "--client", "acme")
        self.assertEqual(out["created"], {"category": True, "channel": True})
        category = self.discord.posts()[0]
        self.assertEqual(category, {"name": "Acme Corp", "type": 4})
        stored = json.loads(self.registry.read_text())["clients"][0]["discordCategory"]
        self.assertEqual(out["channel"]["category"], stored)
        self.assertEqual(self.discord.posts()[1], {"name": "widgets", "type": 0, "parent_id": stored})
        again = self.ok("discord", "create-channel", "--name", "gadgets", "--client", "acme")
        self.assertEqual(again["created"], {"category": False, "channel": True})
        self.assertEqual(len(self.discord.posts()), 3, "the stored category is reused, not created again")

    def test_with_a_client_an_existing_category_of_that_name_is_reused(self):
        self.seed_channels()
        self.seed_registry(clients=[{"slug": "acme", "name": "acme", "githubOwner": None, "discordCategory": None,
                                     "dataDir": None}])
        out = self.ok("discord", "create-channel", "--name", "fresh", "--client", "acme")
        self.assertEqual(out["created"], {"category": False, "channel": True})
        self.assertEqual(out["channel"]["category"], CAT_A)
        again = self.ok("discord", "create-channel", "--name", "widgets", "--client", "acme")
        self.assertEqual(again["created"], {"category": False, "channel": False}, "the channel of that name exists")
        self.assertEqual(again["channel"]["id"], CH_2)
        self.assertEqual(json.loads(self.registry.read_text())["clients"][0]["discordCategory"], CAT_A)

    def test_a_stored_category_that_no_longer_exists_is_replaced(self):
        self.seed_registry(clients=[{"slug": "acme", "name": "Acme", "githubOwner": None,
                                     "discordCategory": CAT_B, "dataDir": None}])
        out = self.ok("discord", "create-channel", "--name", "widgets", "--client", "acme")
        self.assertTrue(out["created"]["category"])
        self.assertNotEqual(json.loads(self.registry.read_text())["clients"][0]["discordCategory"], CAT_B)

    def test_an_unknown_client_is_an_error(self):
        self.fails("discord", "create-channel", "--name", "x", "--client", "ghost", text="no client with slug 'ghost'")

    def test_the_token_goes_in_the_header_only(self):
        r = self.cli("discord", "create-channel", "--name", "widgets")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual({q["auth"] for q in self.discord.requests}, {"Bot " + TOKEN})
        for q in self.discord.requests:
            self.assertNotIn(TOKEN, q["path"] + json.dumps(q["body"]))
        self.assert_token_nowhere(r)
        failing = self.cli("discord", "create-channel", "--name", "widgets", "--category", "1" * 18)
        self.assertNotEqual(failing.returncode, 0)
        self.assert_token_nowhere(failing)

    def test_a_server_that_echoes_the_token_in_an_error_does_not_leak_it(self):
        self.discord.script[("GET", "/users/@me/guilds")] = [(500, {"message": "oops " + TOKEN}, {})]
        r = self.cli("discord", "channels")
        self.assertNotEqual(r.returncode, 0)
        self.assert_token_nowhere(r)


class DiscordWithAdd(DiscordBase):
    def setUp(self):
        super().setUp()
        self.ok("settings", "set", "--key", "discord.guildId", "--value", GUILD)

    def test_add_discord_create_makes_the_channel_and_binds_it(self):
        self.refuse_routes()
        repo = self.make_repo("w", remote="https://github.com/acme/widgets.git")
        out = self.ok("add", "--slug", "widgets", "--client", "acme", "--path", str(repo), "--discord-create")
        channel = out["project"]["discordChannel"]
        self.assertEqual(out["project"]["notifyTarget"], f"discord:{channel}")
        self.assertEqual(out["created"], self.created(board=True, channelPrompt=True, route=True, freeResponse=True,
                                                      channel=True, category=True))
        posts = self.discord.posts()
        self.assertEqual([p["type"] for p in posts], [4, 0])
        self.assertEqual(posts[1]["name"], "widgets")
        store = json.loads((self.home / "fake-config.json").read_text())
        self.assertEqual(store["gateway.profile_routes"], [
            {"name": "issue-flow-widgets", "platform": "discord", "guild_id": GUILD, "chat_id": channel, "profile": "if-pm"}])
        self.assertEqual(store["discord.free_response_channels"], channel)
        self.assertEqual(list(self.fake_config()), [f"discord.channel_prompts.{channel}"])
        self.assertEqual(GATEWAY, out["gateway"])
        stored = json.loads(self.registry.read_text())["clients"][0]["discordCategory"]
        self.assertIsNotNone(stored)
        self.assertEqual(posts[1]["parent_id"], stored)

    def test_discord_name_and_exclusivity(self):
        repo = self.make_repo("w", remote="https://github.com/acme/widgets.git")
        self.ok("add", "--slug", "widgets", "--client", "acme", "--path", str(repo), "--discord-create",
                "--discord-name", "Widget Chat")
        self.assertEqual(self.discord.posts()[1]["name"], "widget-chat")
        repo2 = self.make_repo("w2", remote="https://github.com/acme/w2.git")
        self.fails("add", "--slug", "w2", "--client", "acme", "--path", str(repo2), "--discord-create",
                   "--discord-channel", CHANNEL, text="not both")
        self.fails("add", "--slug", "w2", "--client", "acme", "--path", str(repo2), "--discord-name", "x",
                   text="--discord-create")

    def test_a_second_project_of_the_client_reuses_the_category(self):
        for slug in ("one", "two"):
            repo = self.make_repo(slug, remote=f"https://github.com/acme/{slug}.git")
            self.ok("add", "--slug", slug, "--client", "acme", "--path", str(repo), "--discord-create")
        self.assertEqual([p["type"] for p in self.discord.posts()], [4, 0, 0])
        store = json.loads((self.home / "fake-config.json").read_text())
        self.assertEqual([r["name"] for r in store["gateway.profile_routes"]], ["issue-flow-one", "issue-flow-two"])
        self.assertEqual(store["discord.free_response_channels"].count(","), 1)

    def test_no_token_stops_add_before_anything_is_created(self):
        self.env.pop("DISCORD_BOT_TOKEN")
        repo = self.make_repo("w", remote="https://github.com/acme/widgets.git")
        self.fails("add", "--slug", "w", "--client", "acme", "--path", str(repo), "--discord-create",
                   text="no Discord bot token")
        self.assertEqual(self.calls(), [])
        self.assertFalse(self.registry.exists())

    def test_a_discord_failure_leaves_the_clone_and_a_rerun_reuses_the_channel(self):
        bare = self.make_bare()
        self.discord.script[("POST", f"/guilds/{GUILD}/channels")] = [
            (201, {"id": "500000000000009999", "name": "Acme", "type": 4}, {}),
            (403, {"message": "Missing Permissions"}, {})]
        err = self.fails("add", "--slug", "widgets", "--client", "acme", "--clone", str(bare), "--discord-create",
                         text="Manage Channels")
        self.assertIn("was left in place", err)
        self.assertFalse(self.registry.exists())
        out = self.ok("add", "--slug", "widgets", "--client", "acme", "--clone", str(bare), "--discord-create")
        self.assertFalse(out["created"]["clone"])
        self.assertTrue(out["created"]["channel"])

    def test_channel_given_by_id_gets_the_guild_from_the_setting_and_no_call_for_the_server(self):
        repo = self.make_repo("w", remote="https://github.com/acme/widgets.git")
        self.ok("add", "--slug", "w", "--client", "acme", "--path", str(repo), "--discord-channel", CHANNEL)
        self.assertEqual([r for r in self.discord.requests if not r["path"].startswith(f"/channels/{CHANNEL}")], [])
        routes = json.loads((self.home / "fake-config.json").read_text())["gateway.profile_routes"]
        self.assertEqual(routes[0]["guild_id"], GUILD)

    def test_channel_given_by_id_asks_discord_for_the_guild_when_there_is_no_setting(self):
        self.ok("settings", "set", "--key", "discord.guildId", "--value", "null")
        repo = self.make_repo("w", remote="https://github.com/acme/widgets.git")
        self.ok("add", "--slug", "w", "--client", "acme", "--path", str(repo), "--discord-channel", CHANNEL)
        routes = json.loads((self.home / "fake-config.json").read_text())["gateway.profile_routes"]
        self.assertEqual(routes[0]["guild_id"], GUILD)

    def test_without_token_and_setting_the_route_has_no_guild_and_says_so(self):
        self.ok("settings", "set", "--key", "discord.guildId", "--value", "null")
        self.env.pop("DISCORD_BOT_TOKEN")
        repo = self.make_repo("w", remote="https://github.com/acme/widgets.git")
        out = self.add("w", "acme", repo, "--discord-channel", CHANNEL)
        routes = json.loads((self.home / "fake-config.json").read_text())["gateway.profile_routes"]
        self.assertNotIn("guild_id", routes[0])
        self.assertIn("no guild_id", out["warnings"][0])


SIDE_TOPIC = ("**A side topic:** name the bot and write your question. It opens a thread with a conversation of its own. The "
              "thread does not know what was said here. In it you do not need to name the bot.")
MENTION_LINES = {
    "thread": SIDE_TOPIC,
    "plain": ("**A side topic:** open a thread yourself. It is a conversation of its own and does not know what was "
              "said here."),
    "each": "**Each message** opens a thread with a conversation of its own.",
    "named": ("**Name the bot and write your question.** It opens a thread with a conversation of its own. In it you do not "
              "need to name the bot."),
}
ISSUES = "https://github.com/acme/widgets/issues"


def who_part(folder="~/w", head="widgets (acme)", machine="box", profile="if-pm", version="not known", waits=None,
             restart=False, hold=None):
    """The whole part "Who answers here" of contracts 12.166 and 12.189, written out here on its own.

    The time of the line "Written" is `0`, as `timeless` writes it."""
    lines = ["**Who answers here**", "", f"- **Role:** the PM of {head}, profile `{profile}`"]
    if machine:
        lines.append(f"- **Machine:** {machine}")
    if folder:
        lines.append(f"- **Folder:** `{folder}`")
    lines.append(f"- **Version:** {version}")
    if hold:
        lines.append(f"- **On hold:** {hold}")
    if waits:
        lines.append(f"- **Waits:** {waits} is on this machine and not in use yet")
    if restart:
        lines.append("- **Restart:** the gateway of this machine needs a restart to finish the last update")
    lines.append("- **Written:** <t:0:f>")
    return "\n".join(lines)


def help_part(case, project="widgets", address=ISSUES):
    """The whole part "How this channel works" of contract 12.84, written out here on its own."""
    first = (f"The PM of {project} answers here when you name the bot." if case == "named" else
             f"The PM of {project} answers each message here. You do not need to name the bot.")
    text = ("**How this channel works**\n\n"
            f"{first}\n"
            f"- {MENTION_LINES[case]}\n"
            "- **A reply** stays in this conversation.\n"
            "- **A new start:** send `/new`. The new conversation does not know the old one. A pause or a restart ends "
            "nothing.\n"
            "- **The unattended run** of this project is another conversation. It reads the issues and the board. A "
            "decision from here reaches it when the PM has written it on the issue.")
    return text + (f"\n- **The work** is here: {address}" if address else "")


def guide_message(case, project="widgets", address=ISSUES, **who):
    """The whole pinned message."""
    return who_part(**who) + "\n\n" + help_part(case, project, address)


def timeless(value):
    """A text, or the calls to Discord, with `0` for the time of each line "Written"."""
    if isinstance(value, str):
        return re.sub(r"(\*\*Written:\*\* <t:)\d+(:f>)", r"\g<1>0\2", value)
    if isinstance(value, dict):
        return {key: timeless(item) for key, item in value.items()}
    if isinstance(value, (list, tuple)):
        return type(value)(timeless(item) for item in value)
    return value


def guide_mark(message):
    """What `discordGuide.hash` holds for a message: the SHA-256 of the text without its line "Written"."""
    return hashlib.sha256(re.sub(r"(?m)^- \*\*Written:\*\* <t:\d+:f>\n?", "", message).encode()).hexdigest()


class GuideTexts(unittest.TestCase):
    """Contract 12.84 and 12.166: the whole topic and the whole message of each case."""

    TOPICS = {
        "thread": "{}: the PM of this project answers here. Name the bot and write your question to start a thread.",
        "named": "{}: the PM of this project answers here. Name the bot and write your question to start a thread.",
        "plain": "{}: the PM of this project answers here.",
        "each": "{}: the PM of this project answers here.",
    }
    FACTS = {"profile": "if-pm", "machine": "box", "folder": "~/w", "version": None, "waits": None, "restart": False,
             "written": 0}

    def setUp(self):
        self.module = load_module()

    def texts(self, project, client, case, address, **facts):
        return self.module.guide_texts(project, client, case, address, dict(self.FACTS, **facts))

    def test_each_case_with_and_without_a_client(self):
        for case, topic in self.TOPICS.items():
            for client, head in (("Acme Corp", "widgets (Acme Corp)"), (None, "widgets")):
                with self.subTest(case=case, client=client):
                    self.assertEqual((topic.format(head), guide_message(case, head=head)),
                                     self.texts("widgets", client, case, ISSUES))

    def test_each_case_with_a_version_a_version_that_waits_and_a_restart_that_is_due(self):
        ways = {"a version": ({"version": "v0.3.0 (abc1234)"}, {"version": "issue-flow v0.3.0 (abc1234)"}),
                "no version": ({"version": None}, {"version": "not known"}),
                "waits": ({"version": "v0.3.0 (abc1234)", "waits": "v0.4.0 (def5678)"},
                          {"version": "issue-flow v0.3.0 (abc1234)", "waits": "issue-flow v0.4.0 (def5678)"}),
                "restart": ({"version": "abc1234", "restart": True},
                            {"version": "issue-flow abc1234", "restart": True})}
        for case in self.TOPICS:
            for way, (facts, part) in ways.items():
                with self.subTest(case=case, way=way):
                    self.assertEqual(guide_message(case, head="widgets", **part),
                                     self.texts("widgets", None, case, ISSUES, **facts)[1])

    def test_without_an_address_the_line_about_the_work_is_left_out(self):
        self.assertEqual(guide_message("plain", address=None, head="widgets"),
                         self.texts("widgets", None, "plain", None)[1])

    def test_without_a_machine_and_a_folder_their_lines_are_left_out(self):
        self.assertEqual(guide_message("plain", head="widgets", machine=None, folder=None),
                         self.texts("widgets", None, "plain", ISSUES, machine=None, folder=None)[1])

    def test_a_name_is_not_read_as_markup_or_as_a_mention(self):
        for raw, safe in (("*bold*", "\\*bold\\*"), ("a_b", "a\\_b"), ("@everyone", "@\u200beveryone"),
                          ("<@1>", "<\u200b@\u200b1\\>"), ("[x](y)\nz", "\\[x\\](y) z")):
            for case, topic in self.TOPICS.items():
                with self.subTest(raw=raw, case=case):
                    self.assertEqual((topic.format(f"{safe} ({safe})"),
                                      guide_message(case, project=safe, head=f"{safe} ({safe})", machine=safe)),
                                     self.texts(raw, raw, case, ISSUES, machine=raw))

    def test_a_backtick_of_a_folder_does_not_end_its_code(self):
        self.assertEqual(guide_message("plain", head="widgets", folder="~/a'b"),
                         self.texts("widgets", None, "plain", ISSUES, folder="~/a`b")[1])

    def test_the_longest_texts_are_below_the_limits_of_discord(self):
        address = "https://github.com/" + "o" * 39 + "/" + "r" * 100 + "/issues"
        for case in self.TOPICS:
            topic, message = self.texts("*" * 41, "*" * 80, case, address)
            self.assertLessEqual(len(topic), 1024, case)
            self.assertLess(len(message), 2000, case)

    def test_a_long_topic_is_cut_at_a_word(self):
        topic = self.texts("widgets", "word " * 300, "thread", ISSUES)[0]
        whole = "widgets (" + ("word " * 300).strip() + "): the PM of this project answers here."
        self.assertEqual(topic, whole[:1023])      # 1023: the last whole word ends there
        self.assertEqual(topic[-5:], " word")

    def test_a_repository_name_of_2000_characters_leaves_out_the_line_about_the_work(self):
        address = "https://github.com/acme/" + "r" * 2000 + "/issues"
        for case, topic in self.TOPICS.items():
            with self.subTest(case=case):
                self.assertEqual((topic.format("widgets"), guide_message(case, address=None, head="widgets")),
                                 self.texts("widgets", None, case, address))

    def test_the_line_about_the_work_stays_up_to_exactly_2000_characters(self):
        room = 2000 - len(guide_message("thread", address="x", head="widgets")) + 1
        for address, kept in (("a" * room, "a" * room), ("a" * (room + 1), None)):
            with self.subTest(length=len(address)):
                self.assertEqual(guide_message("thread", address=kept, head="widgets"),
                                 self.texts("widgets", None, "thread", address)[1])

    def test_over_2000_units_the_help_goes_line_by_line_from_the_last_one_up(self):
        """The part "Who answers here" stays whole. A folder of emoji counts two units for each character."""
        for case in self.TOPICS:
            help_lines = help_part(case).split("\n")
            # Each step keeps one line less: first the line about the work, then from the last one up.
            for keep in range(len(help_lines) - 1, 2, -1):
                with self.subTest(case=case, keep=keep):
                    kept = "\n".join(help_lines[:keep])
                    room = 2000 - len(who_part(head="widgets", folder="") + "\n- **Folder:** ``\n\n" + kept)
                    folder = "\U0001F642" * (room // 2)
                    message = self.texts("widgets", None, case, ISSUES, folder=folder)[1]
                    self.assertEqual(who_part(head="widgets", folder=folder) + "\n\n" + kept, message)
                    self.assertLessEqual(len(message.encode("utf-16-le")) // 2, 2000)
            with self.subTest(case=case, keep=0):
                folder = "f" * (1990 - len(who_part(head="widgets", folder="")) - len("- **Folder:** ``\n"))
                self.assertEqual(who_part(head="widgets", folder=folder),
                                 self.texts("widgets", None, case, ISSUES, folder=folder)[1])

    def test_a_slug_of_2000_characters_is_cut_last(self):
        for case in self.TOPICS:
            with self.subTest(case=case):
                name = "s" * (2000 - len(who_part(head="")))
                self.assertEqual(("s" * 1024, who_part(head=name)), self.texts("s" * 2000, None, case, ISSUES))

    def test_a_folder_that_alone_is_over_the_limit_loses_its_start(self):
        message = self.texts("widgets", None, "plain", ISSUES, folder="/a" * 3000 + "/end")[1]
        self.assertLessEqual(len(message), 2000)
        self.assertGreater(len(message), 1990)
        self.assertRegex(message, r"\n- \*\*Folder:\*\* `…[/a]+/end`\n- \*\*Version:\*\* not known\n")

    def test_the_limits_count_utf_16_code_units(self):
        # An emoji is one character and two units. A cut never keeps half of it.
        topic = self.texts("widgets", "\U0001F642 " * 600, "plain", ISSUES)[0]
        self.assertEqual("widgets (" + "\U0001F642 " * 337 + "\U0001F642", topic)
        room = 2000 - len(who_part(head=""))
        self.assertEqual(who_part(head="\U0001F642" * (room // 2)),
                         self.texts("\U0001F642" * 2000, None, "thread", ISSUES)[1])

    def test_the_address_of_the_issues(self):
        tmp = Path(tempfile.mkdtemp(prefix="guide-"))
        self.addCleanup(shutil.rmtree, tmp)
        entry = {"path": str(tmp), "forge": {"type": "gitea", "owner": "acme", "repo": "widgets"}}

        def address(url, kind="gitea"):
            entry["forge"]["type"] = kind
            with mock.patch.object(self.module, "origin_url", return_value=url):
                return self.module.issues_address(entry)

        self.assertEqual("http://git.example:3000/acme/widgets/issues",
                         address("http://user:secret@git.example:3000/acme/widgets.git"))
        self.assertEqual("https://git.example/acme/widgets/issues", address("git@git.example:acme/widgets.git"))
        self.assertIsNone(address("git@forge-nas:acme/widgets.git"), "an alias of this machine")
        self.assertEqual(ISSUES, address("git@github-work:acme/widgets.git", "github"))
        self.assertIsNone(address("/srv/remotes/acme/widgets.git"))
        (tmp / ".issue-flow.json").write_text(json.dumps({"forge": {"host": "forge.example"}}))
        self.assertEqual("https://forge.example/acme/widgets/issues", address("ssh://git@other:22/acme/widgets.git"))
        self.assertIsNone(self.module.issues_address({"path": str(tmp), "forge": None}))


class Guide(DiscordBase):
    """Contract 12.84: the topic and the pinned message of a project channel."""

    PERSON = "the topic of the channel of widgets was written by a person and stays; --force replaces it"
    NO_TOPIC_RIGHT = "the topic of the channel of widgets was not set: the bot needs the right Manage Channels"
    NO_PIN_RIGHT = "the message of widgets was not pinned: the bot needs the right Pin Messages"
    TOPIC = "widgets (acme): the PM of this project answers here. Name the bot and write your question to start a thread."
    ID = "500000000000000001"           # the first message of the fake

    def setUp(self):
        super().setUp()
        self.ok("settings", "set", "--key", "discord.guildId", "--value", GUILD, "--key", "machineName", "--value",
                "box")
        self.repo = self.make_repo("w", remote="https://github.com/acme/widgets.git")

    # -- helpers --
    def message(self, case="thread", **who):
        return guide_message(case, **dict({"folder": str(self.repo)}, **who))

    def stored(self, message=None, id_=None, topic=None):
        """The whole `discordGuide` after a message that Discord took."""
        return {"message": id_ or self.ID, "topic": topic or self.TOPIC, "hash": guide_mark(message or self.message())}

    def sent(self):
        """The content of the message in the fake, with `0` for its time."""
        return timeless(self.discord.messages[self.ID]["content"])

    def bind(self, *extra, **env):
        return self.ok("add", "--slug", "widgets", "--client", "acme", "--path", str(self.repo),
                       "--discord-channel", CHANNEL, *extra, env=env)

    def bound(self):
        self.bind()
        self.discord.requests.clear()

    def describe(self, *extra):
        return self.ok("discord", "describe", "--slug", "widgets", *extra)

    def result(self, topic="unchanged", message="unchanged", pinned=True, warnings=(), slug="widgets"):
        return {"slug": slug, "topic": topic, "message": message, "pinned": pinned, "warnings": list(warnings)}

    def guide(self, slug="widgets"):
        return next(e for e in self.entries() if e["slug"] == slug).get("discordGuide")

    def writes(self):
        return [(method, path) for method, path, _ in self.discord.calls() if method != "GET"]

    def part(self, error, out, *extra):
        """Exit code 1: the output on stdout, the failures on stderr, and no token in either."""
        r = self.cli("discord", "describe", "--slug", "widgets", *extra)
        self.assertEqual((1, f"projects.py: {error}\n"), (r.returncode, r.stderr))
        self.assertEqual(out, json.loads(r.stdout))
        self.assert_token_nowhere(r)

    def refuse(self, method, path, status=403, times=1):
        self.discord.script[(method, path)] = [(status, {"message": "no " + TOKEN}, {})] * times

    CH = f"/channels/{CHANNEL}"
    POSTS = f"/channels/{CHANNEL}/messages"

    # -- a new binding --
    def test_a_new_binding_sends_these_calls_and_stores_the_entry(self):
        out = self.bind()
        message = self.message()
        self.assertEqual(timeless(self.discord.calls()), [
            ("GET", self.CH, None),
            ("PATCH", self.CH, {"topic": self.TOPIC}),
            ("POST", self.POSTS, {"content": message, "allowed_mentions": {"parse": []}}),
            ("PUT", f"{self.POSTS}/pins/{self.ID}", None)])
        entry = {"slug": "widgets", "client": "acme", "path": str(self.repo), "board": "if-widgets",
                 "forge": {"type": "github", "owner": "acme", "repo": "widgets"}, "discordChannel": CHANNEL,
                 "notifyTarget": f"discord:{CHANNEL}", "addedAt": out["project"]["addedAt"], "owner": "local",
                 "hermesProject": "p_fake", "discordGuide": self.stored(),
                 "discordGuideOwn": {"channel": CHANNEL, "message": self.ID}}
        self.assertEqual(entry, out["project"])
        self.assertEqual([entry], self.entries())
        self.assertNotIn("warnings", out)

    def test_each_case_is_read_from_the_settings_in_force(self):
        self.bound()
        config = self.home / "fake-config.json"

        def seen():
            out = self.describe()
            return out["message"], self.sent()

        self.fake_state(channelsPlugin="disabled")
        self.assertEqual(("edited", self.message("plain")), seen())
        store = json.loads(config.read_text())
        config.write_text(json.dumps({**store, "discord.free_response_auto_thread": True}))
        self.assertEqual(("edited", self.message("each")), seen())
        config.write_text(json.dumps({**store, "discord.free_response_channels": CHANNEL2}))
        self.assertEqual(("edited", self.message("named")), seen())
        config.write_text(json.dumps(store))
        self.fake_state(channelsPlugin="enabled")
        self.assertEqual(("edited", self.message("thread")), seen())
        self.assertEqual([self.ID], list(self.discord.messages))

    def test_the_environment_wins_for_free_response_auto_thread(self):
        self.bound()
        (self.home / ".env").write_text("DISCORD_FREE_RESPONSE_AUTO_THREAD=true\n")
        self.describe()
        self.assertEqual(self.message("each"), self.sent())

    def test_the_list_of_config_yaml_wins_over_the_variable(self):
        """Contract 12.88: the variable counts only when config.yaml does not set the key."""
        self.bound()
        config, store = self.home / "config.yaml", self.home / "fake-config.json"
        data = json.loads(store.read_text())
        del data["discord.free_response_channels"]
        store.write_text(json.dumps(data))
        prompts = config.read_text()
        for key, variable, case in (
                (f"free_response_channels: '{CHANNEL}'", CHANNEL2, "thread"),
                (f"free_response_channels: '{CHANNEL}'", CHANNEL, "thread"),
                (f"free_response_channels: '{CHANNEL}'", None, "thread"),
                (f"free_response_channels:\n    - '{CHANNEL}'", CHANNEL2, "thread"),
                (f"free_response_channels: '{CHANNEL2}'", CHANNEL, "named"),
                (f"free_response_channels: '{CHANNEL2}'", CHANNEL2, "named"),
                ("free_response_channels: ''", CHANNEL, "named"),
                ("free_response_channels: []", CHANNEL, "named"),
                ("free_response_channels:", CHANNEL, "thread"),         # a key without a value is not set
                ("other: 1", CHANNEL, "thread"),
                ("other: 1", CHANNEL2, "named"),
                ("other: 1", None, "named")):
            with self.subTest(key=key, variable=variable):
                config.write_text(prompts.replace("discord:\n", f"discord:\n  {key}\n", 1))
                (self.home / ".env").write_text(f"DISCORD_FREE_RESPONSE_CHANNELS={variable}\n" if variable else "")
                self.describe()
                self.assertEqual(self.message(case), self.sent())

    def test_the_name_of_the_client_is_written_as_plain_text(self):
        self.ok("client", "add", "--slug", "acme", "--name", "@everyone *A_* <@1>")
        self.bind()
        self.assertEqual("widgets (@\u200beveryone \\*A\\_\\* <\u200b@\u200b1\\>): the PM of this project answers here. "
                         "Name the bot and write your question to start a thread.", self.discord.topics[CHANNEL])

    # -- a second run --
    def test_a_second_run_writes_nothing(self):
        self.bound()
        before = self.registry.read_bytes()
        self.assertEqual(self.result(), self.describe())
        self.assertEqual([("GET", self.CH, None), ("GET", f"{self.POSTS}/{self.ID}", None)], self.discord.calls())
        self.assertEqual(before, self.registry.read_bytes())

    def test_a_message_that_is_gone_is_posted_again(self):
        self.bound()
        del self.discord.messages[self.ID]
        self.assertEqual(self.result(message="posted"), self.describe())
        self.assertEqual(["500000000000000002"], list(self.discord.messages))
        self.assertEqual(self.stored(id_="500000000000000002"), self.guide())

    def test_a_message_that_nobody_pinned_is_pinned(self):
        self.bound()
        self.discord.messages[self.ID]["pinned"] = False
        self.assertEqual(self.result(), self.describe())
        self.assertEqual([("PUT", f"{self.POSTS}/pins/{self.ID}")], self.writes())

    def test_after_a_failed_pin_there_is_still_one_message(self):
        self.refuse("PUT", f"{self.POSTS}/pins/{self.ID}")
        self.assertEqual([self.NO_PIN_RIGHT], self.bind()["warnings"])
        self.assertEqual(self.result(), self.describe())
        self.assertEqual([self.ID], list(self.discord.messages))
        self.assertTrue(self.discord.messages[self.ID]["pinned"])

    def test_the_id_of_a_new_message_is_stored_before_the_pin(self):
        module = load_module()
        self.bound()
        data = json.loads(self.registry.read_text())
        del data["projects"][0]["discordGuide"]
        self.registry.write_text(json.dumps(data))
        stored = []
        real = module.discord_request

        def request(method, path, *args, **kwargs):
            if method == "PUT":
                stored.append(self.guide())
            return real(method, path, *args, **kwargs)

        with mock.patch.dict(os.environ, self.env), mock.patch.object(module, "discord_request", request):
            module.describe_project(self.home, "widgets")
        self.assertEqual([{"message": "500000000000000002", "topic": self.TOPIC}], stored)

    def test_a_message_that_cannot_be_read_gets_no_second_one(self):
        self.bound()
        self.refuse("GET", f"{self.POSTS}/{self.ID}", 500)
        error = "the message of widgets was not posted: 500"
        self.part(error, self.result(message="failed", warnings=[error]))
        self.assertEqual([("PUT", f"{self.POSTS}/pins/{self.ID}")], self.writes())
        self.assertEqual(self.ID, self.guide()["message"])

    # -- a read of the topic that fails stops the three steps (contract 12.171) --
    def test_a_failed_read_of_the_topic_writes_nothing(self):
        for status in (500, 403):
            with self.subTest(status=status):
                self.setUp()
                self.bound()
                self.ok("settings", "set", "--key", "machineName", "--value", "other")   # the message has another text
                topic, content, guide = self.discord.topics[CHANNEL], self.sent(), self.guide()
                self.discord.messages[self.ID]["pinned"] = False
                self.refuse("GET", self.CH, status)
                error = f"the topic of the channel of widgets was not set: {status}"
                self.part(error, self.result("failed", "kept", False, [error]))
                self.assertEqual([("GET", self.CH, None)], self.discord.calls())
                self.assertEqual((topic, content, False), (self.discord.topics[CHANNEL], self.sent(),
                                                           self.discord.messages[self.ID]["pinned"]))
                self.assertEqual(guide, self.guide())       # the old mark, so the next `update --tell` tries again

    def test_a_refused_write_of_the_topic_lets_the_message_through(self):
        self.bound()
        self.ok("settings", "set", "--key", "machineName", "--value", "other")
        self.discord.topics[CHANNEL] = ""
        self.refuse("PATCH", self.CH)
        self.assertEqual(self.result("failed", "edited", warnings=[self.NO_TOPIC_RIGHT]), self.describe())
        self.assertEqual(self.message(machine="other"), self.sent())

    # -- the topic of a person --
    def test_the_topic_of_a_person_stays_without_force(self):
        self.bound()
        self.discord.topics[CHANNEL] = "Our own words"
        self.assertEqual(self.result("kept", warnings=[self.PERSON]), self.describe())
        self.assertEqual(("Our own words", []), (self.discord.topics[CHANNEL], self.writes()))
        self.assertEqual(self.result("written"), self.describe("--force"))
        self.assertEqual(self.TOPIC, self.discord.topics[CHANNEL])

    def test_a_new_binding_keeps_the_topic_of_a_person(self):
        self.discord.topics[CHANNEL] = "Our own words"
        out = self.bind()
        self.assertEqual([self.PERSON], out["warnings"])
        self.assertEqual({"message": self.ID, "topic": None, "hash": guide_mark(self.message())}, self.guide())

    def test_a_topic_equal_to_ours_counts_as_ours_without_a_stored_one(self):
        # A run that stops between the write of the topic and the entry leaves this state.
        self.bound()
        data = json.loads(self.registry.read_text())
        data["projects"][0]["discordGuide"]["topic"] = None
        self.registry.write_text(json.dumps(data))
        self.assertEqual(self.result(), self.describe())
        self.assertEqual([], self.writes())
        self.assertEqual(self.stored(), self.guide())
        self.ok("set", "--slug", "widgets", "--discord-channel", "none")
        self.assertEqual("", self.discord.topics[CHANNEL])
        self.assertIsNone(self.guide())

    # -- Discord refuses --
    def test_each_refusal_is_a_warning_and_the_binding_stays(self):
        pin = f"{self.POSTS}/pins/{self.ID}"
        for method, path, status, warning, rest in (
                ("PATCH", self.CH, 403, self.NO_TOPIC_RIGHT, ["POST", "PUT"]),
                ("PUT", pin, 403, self.NO_PIN_RIGHT, ["PATCH", "POST"]),
                ("PATCH", self.CH, 500, "the topic of the channel of widgets was not set: 500", ["POST", "PUT"]),
                ("PATCH", self.CH, 429, "the topic of the channel of widgets was not set: 429", ["POST", "PUT"]),
                ("POST", self.POSTS, 403, "the message of widgets was not posted: 403", ["PATCH"]),
                ("PUT", pin, 500, "the message of widgets was not pinned: 500", ["PATCH", "POST"])):
            with self.subTest(warning=warning):
                self.discord.requests.clear()
                self.discord.messages.clear()
                self.discord.topics.clear()
                self.discord.counter = 500000000000000000
                self.refuse(method, path, status)
                r = self.cli("add", "--slug", "widgets", "--client", "acme", "--path", str(self.repo),
                             "--discord-channel", CHANNEL)
                self.assertEqual((0, ""), (r.returncode, r.stderr))
                self.assertEqual([warning], json.loads(r.stdout)["warnings"])
                self.assertEqual(CHANNEL, self.entries()[0]["discordChannel"])
                others = sorted(m for m, p, _ in self.discord.calls() if m != "GET" and (m, p) != (method, path))
                self.assertEqual(rest, others)
                self.assertEqual(1, [(m, p) for m, p, _ in self.discord.calls()].count((method, path)), "no retry")
                self.assert_token_nowhere(r)
                self.ok("remove", "--slug", "widgets")

    def test_the_exit_codes_of_describe(self):
        self.bound()
        pin = f"{self.POSTS}/pins/{self.ID}"
        self.discord.topics[CHANNEL] = ""
        self.refuse("PATCH", self.CH)
        self.assertEqual(self.result("failed", warnings=[self.NO_TOPIC_RIGHT]), self.describe())
        for method, path, status, error, out in (
                ("PATCH", self.CH, 429, "the topic of the channel of widgets was not set: 429",
                 {"topic": "failed"}),
                ("PUT", pin, 403, self.NO_PIN_RIGHT, {"topic": "written", "pinned": False}),
                ("PUT", pin, 502, "the message of widgets was not pinned: 502", {"pinned": False})):
            with self.subTest(error=error):
                self.discord.messages[self.ID]["pinned"] = False
                if "topic" in out:
                    self.discord.topics[CHANNEL] = ""
                self.refuse(method, path, status)
                self.part(error, self.result(warnings=[error], **out))

    def test_a_discord_that_does_not_answer(self):
        self.bound()
        self.discord.stop()
        error = "the topic of the channel of widgets was not set: URLError"
        self.part(error, self.result("failed", "kept", False, [error]))
        self.assertEqual(self.stored(), self.guide())       # nothing was written, so the value stays
        out = self.ok("set", "--slug", "widgets", "--discord-channel", CHANNEL)
        self.assertEqual([error], out["warnings"])

    def test_without_a_token_the_binding_is_written(self):
        self.env.pop("DISCORD_BOT_TOKEN")
        self.assertEqual([NO_TOKEN], self.bind()["warnings"])
        self.assertEqual(([], None), (self.discord.requests, self.guide()))
        self.fails("discord", "describe", "--slug", "widgets", text=NO_TOKEN)

    # -- a message of another bot, after a move (contract 12.186) --
    ID2 = "500000000000000002"
    OTHER_BOT = "Bot the-other-machine"
    STAYS = f"the old pinned message {ID} of widgets is of another bot and stays pinned"

    def of_another_bot(self, **own):
        """The stored message is of another bot, and the machine has another name than its text says."""
        self.bound()
        self.discord.authors[self.ID] = self.OTHER_BOT
        self.edit_entry(discordGuideOwn=own or None)
        self.ok("settings", "set", "--key", "machineName", "--value", "other")

    def edit_entry(self, **changes):
        """Set keys of the entry. A key with None goes."""
        data = json.loads(self.registry.read_text())
        entry = data["projects"][0]
        entry.update(changes)
        for key, value in changes.items():
            if value is None:
                del entry[key]
        self.registry.write_text(json.dumps(data))

    def own(self):
        return self.entries()[0].get("discordGuideOwn")

    def takeover_calls(self, *between):
        body = {"content": self.message(machine="other"), "allowed_mentions": {"parse": []}}
        return [("GET", self.CH, None), ("GET", f"{self.POSTS}/{self.ID}", None),
                ("PATCH", f"{self.POSTS}/{self.ID}", body), *between]

    def posted_calls(self):
        body = {"content": self.message(machine="other"), "allowed_mentions": {"parse": []}}
        return [("POST", self.POSTS, body), ("PUT", f"{self.POSTS}/pins/{self.ID2}", None),
                ("DELETE", f"{self.POSTS}/pins/{self.ID}", None)]

    def assert_new_message(self):
        self.assertEqual(self.stored(self.message(machine="other"), self.ID2), self.guide())
        self.assertEqual({"channel": CHANNEL, "message": self.ID2}, self.own())

    def test_a_message_of_another_bot_gets_a_message_of_this_machine_and_loses_its_pin(self):
        self.of_another_bot()
        r = self.cli("discord", "describe", "--slug", "widgets")
        self.assertEqual((0, ""), (r.returncode, r.stderr))
        self.assertEqual(self.result(message="posted"), json.loads(r.stdout))
        self.assertEqual(self.takeover_calls(*self.posted_calls()), timeless(self.discord.calls()))
        self.assert_new_message()
        self.assertEqual([False, True], [m["pinned"] for m in self.discord.messages.values()])

    def test_a_second_run_after_a_takeover_writes_nothing(self):
        self.of_another_bot()
        self.describe()
        self.discord.requests.clear()
        self.assertEqual(self.result(), self.describe())
        self.assertEqual([("GET", self.CH, None), ("GET", f"{self.POSTS}/{self.ID2}", None)], self.discord.calls())

    def test_a_refused_post_after_a_message_of_another_bot_changes_no_pin(self):
        self.of_another_bot()
        stored = self.guide()
        self.refuse("POST", self.POSTS)
        error = "the message of widgets was not posted: 403"
        self.part(error, self.result(message="failed", warnings=[error]))
        self.assertEqual(["GET", "GET", "PATCH", "POST"], [method for method, _, _ in self.discord.calls()])
        del stored["hash"]      # so that the next `update --tell` tries again
        self.assertEqual((stored, None), (self.guide(), self.own()))

    def test_each_answer_to_the_unpin_of_the_old_message(self):
        for status, warnings in ((403, [f"{self.STAYS}: the bot needs the right Pin Messages"]),
                                 (500, [f"{self.STAYS}: 500"]), (404, [])):
            with self.subTest(status=status):
                self.setUp()
                self.of_another_bot()
                self.refuse("DELETE", f"{self.POSTS}/pins/{self.ID}", status)
                r = self.cli("discord", "describe", "--slug", "widgets")
                self.assertEqual((0, ""), (r.returncode, r.stderr))
                self.assertEqual(self.result(message="posted", warnings=warnings), json.loads(r.stdout))
                self.assert_new_message()
                self.assert_token_nowhere(r)

    def test_an_own_message_that_is_gone_is_posted_again(self):
        gone = "500000000000000009"
        self.of_another_bot(channel=CHANNEL, message=gone)
        self.assertEqual(self.result(message="posted"), self.describe())
        self.assertEqual(self.takeover_calls(("GET", f"{self.POSTS}/{gone}", None), *self.posted_calls()),
                         timeless(self.discord.calls()))
        self.assert_new_message()

    def test_an_own_message_of_another_channel_is_not_read(self):
        self.of_another_bot(channel=CHANNEL2, message="500000000000000009")
        self.assertEqual(self.result(message="posted"), self.describe())
        self.assertEqual(self.takeover_calls(*self.posted_calls()), timeless(self.discord.calls()))
        self.assert_new_message()

    def test_an_own_message_that_cannot_be_read_gets_no_second_one(self):
        for status in (403, 500):
            with self.subTest(status=status):
                self.setUp()
                own = "500000000000000009"
                self.of_another_bot(channel=CHANNEL, message=own)
                self.refuse("GET", f"{self.POSTS}/{own}", status)
                error = f"the message of widgets was not posted: {status}"
                self.part(error, self.result(message="failed", warnings=[error]))
                self.assertEqual(["GET", "GET", "PATCH", "GET"], [method for method, _, _ in self.discord.calls()])
                self.assertEqual(self.ID, self.guide()["message"])

    def test_a_message_without_the_key_of_an_older_version_is_edited_and_gets_none(self):
        self.bound()
        self.edit_entry(discordGuideOwn=None)
        self.ok("settings", "set", "--key", "machineName", "--value", "other")
        self.assertEqual(self.result(message="edited"), self.describe())
        self.assertIsNone(self.own())

    def test_another_channel_or_none_removes_the_own_message(self):
        for value, own in ((CHANNEL2, {"channel": CHANNEL2, "message": self.ID2}), ("none", None)):
            with self.subTest(value=value):
                self.setUp()
                self.bound()
                self.assertEqual({"channel": CHANNEL, "message": self.ID}, self.own())
                self.ok("set", "--slug", "widgets", "--discord-channel", value)
                self.assertEqual(own, self.own())

    # -- three gaps of the takeover (contract 12.199) --
    def whole(self, error=None, **result):
        """`describe`: the exit code, and the whole output."""
        r = self.cli("discord", "describe", "--slug", "widgets")
        self.assertEqual((1, f"projects.py: {error}\n") if error else (0, ""), (r.returncode, r.stderr))
        self.assertEqual(self.result(**result), json.loads(r.stdout))
        self.assert_token_nowhere(r)

    def test_a_failed_pin_of_the_own_message_keeps_the_old_pin(self):
        self.of_another_bot()
        self.refuse("PUT", f"{self.POSTS}/pins/{self.ID2}")
        error = self.NO_PIN_RIGHT
        self.whole(error, message="posted", pinned=False, warnings=[error])
        self.assertEqual(self.takeover_calls(*self.posted_calls()[:2]), timeless(self.discord.calls()))
        self.assert_new_message()
        self.assertEqual([True, False], [m["pinned"] for m in self.discord.messages.values()])

    def own_and_stored(self):
        """The stored message is ID2, of another bot. The own message of this machine is ID, and it is not pinned."""
        self.bound()
        self.discord.messages[self.ID]["pinned"] = False
        content = self.discord.messages[self.ID]["content"]
        self.discord.messages[self.ID2] = {"channel": CHANNEL, "content": content, "pinned": True}
        self.discord.authors[self.ID2] = self.OTHER_BOT
        self.edit_entry(discordGuide=self.stored(id_=self.ID2))
        self.ok("settings", "set", "--key", "machineName", "--value", "other")

    def test_a_stored_message_that_is_gone_gives_the_own_message(self):
        self.own_and_stored()
        del self.discord.messages[self.ID2]
        self.whole(message="edited")
        body = {"content": self.message(machine="other"), "allowed_mentions": {"parse": []}}
        self.assertEqual([("GET", self.CH, None), ("GET", f"{self.POSTS}/{self.ID2}", None),
                          ("GET", f"{self.POSTS}/{self.ID}", None), ("PATCH", f"{self.POSTS}/{self.ID}", body),
                          ("PUT", f"{self.POSTS}/pins/{self.ID}", None)], timeless(self.discord.calls()))
        self.assertEqual(self.stored(self.message(machine="other")), self.guide())
        self.assertEqual({"channel": CHANNEL, "message": self.ID}, self.own())
        self.assertEqual([self.ID], list(self.discord.messages))

    def test_an_own_message_that_cannot_be_used_after_a_gone_one_changes_nothing(self):
        for method, status in (("GET", 500), ("GET", 403), ("PATCH", 500)):
            with self.subTest(method=method, status=status):
                self.setUp()
                self.own_and_stored()
                del self.discord.messages[self.ID2]
                self.refuse(method, f"{self.POSTS}/{self.ID}", status)
                error = f"the message of widgets was not posted: {status}"
                self.whole(error, message="failed", pinned=False, warnings=[error])
                self.assertNotIn("POST", [sent for sent, _, _ in self.discord.calls()])
                self.assertEqual([], [path for sent, path in self.writes() if sent == "PUT"])
                self.assertEqual((self.ID2, {"channel": CHANNEL, "message": self.ID}),
                                 (self.guide()["message"], self.own()))
                self.discord.script.clear()
                self.assertEqual(self.result(message="edited"), self.describe())     # the next run uses it

    def new_bot_calls(self, *before_post, unpinned=()):
        """The calls when the edit of the stored message ID2 and of the own message ID both get 403."""
        body = {"content": self.message(machine="other"), "allowed_mentions": {"parse": []}}
        third = "500000000000000003"
        return [("GET", self.CH, None), ("GET", f"{self.POSTS}/{self.ID2}", None), *before_post,
                ("GET", f"{self.POSTS}/{self.ID}", None), ("PATCH", f"{self.POSTS}/{self.ID}", body),
                ("POST", self.POSTS, body), ("PUT", f"{self.POSTS}/pins/{third}", None),
                *(("DELETE", f"{self.POSTS}/pins/{old}", None) for old in unpinned)]

    def new_bot(self):
        """The two messages of `own_and_stored` are of other bots, and the fake gives the third id next."""
        self.own_and_stored()
        self.discord.authors[self.ID] = "Bot the-first-bot-of-this-machine"
        self.discord.counter = 500000000000000002          # the id of the next post ends with 3

    def test_a_refused_edit_of_the_own_message_gives_a_new_message(self):
        self.new_bot()
        self.whole(message="posted")
        body = {"content": self.message(machine="other"), "allowed_mentions": {"parse": []}}
        edit = ("PATCH", f"{self.POSTS}/{self.ID2}", body)
        self.assertEqual(self.new_bot_calls(edit, unpinned=[self.ID2]), timeless(self.discord.calls()))
        third = "500000000000000003"
        self.assertEqual(self.stored(self.message(machine="other"), third), self.guide())
        self.assertEqual({"channel": CHANNEL, "message": third}, self.own())

    def test_a_refused_edit_of_the_own_message_after_a_gone_one_gives_a_new_message(self):
        """The own message is still pinned here, so its pin goes, as the pin of each message of another bot does."""
        self.new_bot()
        del self.discord.messages[self.ID2]
        self.discord.messages[self.ID]["pinned"] = True
        self.whole(message="posted")
        self.assertEqual(self.new_bot_calls(unpinned=[self.ID]), timeless(self.discord.calls()))
        third = "500000000000000003"
        self.assertEqual(self.stored(self.message(machine="other"), third), self.guide())
        self.assertEqual({"channel": CHANNEL, "message": third}, self.own())

    def test_another_failure_of_the_edit_of_the_own_message_stays_a_failure(self):
        self.new_bot()
        self.discord.script[("PATCH", f"{self.POSTS}/{self.ID}")] = [(500, {}, {})]
        error = "the message of widgets was not posted: 500"
        self.whole(error, message="failed", warnings=[error])
        self.assertNotIn("POST", [sent for sent, _, _ in self.discord.calls()])
        self.assertEqual([], [sent for sent, _ in self.writes() if sent == "DELETE"])
        self.assertEqual((self.ID2, {"channel": CHANNEL, "message": self.ID}), (self.guide()["message"], self.own()))

    # -- the channel is left --
    def leave_calls(self):
        return [("DELETE", f"{self.POSTS}/pins/{self.ID}", None), ("GET", self.CH, None),
                ("PATCH", self.CH, {"topic": ""})]

    def test_set_to_none_unpins_the_message_and_empties_the_topic(self):
        self.bound()
        out = self.ok("set", "--slug", "widgets", "--discord-channel", "none")
        self.assertEqual(self.leave_calls(), self.discord.calls())
        self.assertNotIn("discordGuide", out["project"])
        self.assertNotIn("warnings", out)
        self.assertIsNone(self.guide())
        self.assertEqual({"channel": CHANNEL, "content": self.message(), "pinned": False},
                         timeless(self.discord.messages[self.ID]))

    def test_set_to_another_channel_leaves_the_old_one_first(self):
        self.bound()
        self.ok("set", "--slug", "widgets", "--discord-channel", CHANNEL2)
        self.assertEqual(self.leave_calls(), self.discord.calls()[:3])
        self.assertEqual(self.stored(id_="500000000000000002"), self.guide())
        self.assertEqual(CHANNEL2, self.discord.messages["500000000000000002"]["channel"])

    def test_remove_keeps_the_topic_of_a_person(self):
        self.bound()
        self.discord.topics[CHANNEL] = "Our own words"
        self.assertEqual({"removed": "widgets", "boardArchived": False}, self.ok("remove", "--slug", "widgets"))
        self.assertEqual(self.leave_calls()[:2], self.discord.calls())
        self.assertEqual([], self.entries())

    def test_a_failure_while_the_channel_is_left_is_a_warning(self):
        self.bound()
        self.refuse("DELETE", f"{self.POSTS}/pins/{self.ID}")
        self.refuse("PATCH", self.CH, 500)
        out = self.ok("set", "--slug", "widgets", "--discord-channel", "none")
        self.assertEqual(["the message of widgets was not unpinned: the bot needs the right Pin Messages",
                          "the topic of the channel of widgets was not emptied: 500"], out["warnings"])
        self.assertIsNone(self.guide())
        self.assertEqual([{"channel": CHANNEL, "message": self.ID, "topic": self.TOPIC}], self.left())

    # -- what could not be taken away (contract 12.88) --
    OTHER_TOPIC = "gadgets (globex): the PM of this project answers here. Name the bot and write your question to start a thread."
    ID2 = "500000000000000002"

    def left(self):
        return json.loads(self.registry.read_text()).get("discordLeft")

    def record(self, message=ID, topic=TOPIC, channel=CHANNEL):
        return {"channel": channel, "message": message, "topic": topic}

    def add_other(self, **env):
        """Another project of another client on the same channel."""
        if not hasattr(self, "other"):
            self.other = self.make_repo("g", remote="https://github.com/globex/gadgets.git")
        return self.ok("add", "--slug", "gadgets", "--client", "globex", "--path", str(self.other),
                       "--discord-channel", CHANNEL, env=env)

    def pinned(self, channel=CHANNEL):
        return [key for key, m in self.discord.messages.items() if m["channel"] == channel and m["pinned"]]

    def test_what_discord_refused_is_taken_away_by_the_next_project_of_the_channel(self):
        unpin = ("DELETE", f"{self.POSTS}/pins/{self.ID}")
        ways = {"none": ("set", "--slug", "widgets", "--discord-channel", "none"),
                "another channel": ("set", "--slug", "widgets", "--discord-channel", CHANNEL2),
                "remove": ("remove", "--slug", "widgets")}
        for way, command in ways.items():
            for status in (429, 500, None):
                with self.subTest(way=way, status=status):
                    self.setUp()
                    self.bound()
                    if status:
                        self.refuse(*unpin, status)
                        self.refuse("GET", self.CH, status)
                        warnings = [f"the message of widgets was not unpinned: {status}",
                                    f"the topic of the channel of widgets was not emptied: {status}"]
                        out = self.ok(*command)
                    else:
                        warnings = [NO_TOKEN]
                        out = self.ok(*command, env={"DISCORD_BOT_TOKEN": ""})
                    self.assertEqual(warnings, out["warnings"][:2 if status else 1])
                    self.assertEqual([self.record()], self.left())
                    self.assertEqual((self.TOPIC, [self.ID]), (self.discord.topics[CHANNEL], self.pinned()))

                    self.discord.requests.clear()
                    out = self.add_other()
                    self.assertNotIn("warnings", out)
                    self.assertIsNone(self.left())
                    guide = out["project"]["discordGuide"]
                    self.assertEqual((self.OTHER_TOPIC, [guide["message"]]), (self.discord.topics[CHANNEL], self.pinned()))
                    self.assertEqual(self.OTHER_TOPIC, guide["topic"])
                    self.assertEqual([unpin, ("PATCH", self.CH), ("POST", self.POSTS),
                                      ("PUT", f"{self.POSTS}/pins/{guide['message']}")], self.writes())

    def test_only_the_part_that_failed_stays_in_the_list(self):
        for method, path, record in (("DELETE", f"{self.POSTS}/pins/{self.ID}", self.record(topic=None)),
                                     ("PATCH", self.CH, self.record(message=None))):
            with self.subTest(method=method):
                self.setUp()
                self.bound()
                self.refuse(method, path, 500)
                self.ok("set", "--slug", "widgets", "--discord-channel", "none")
                self.assertEqual([record], self.left())
                self.assertNotIn("warnings", self.add_other())
                self.assertEqual((None, self.OTHER_TOPIC, 1),
                                 (self.left(), self.discord.topics[CHANNEL], len(self.pinned())))

    def test_the_record_is_stored_before_the_first_call(self):
        module = load_module()
        self.bound()
        stored = []

        def request(method, path, *args, **kwargs):
            stored.append(self.left())
            raise KeyboardInterrupt             # the run ends here

        with mock.patch.dict(os.environ, self.env), mock.patch.object(module, "discord_request", request), \
                self.assertRaises(KeyboardInterrupt), contextlib.redirect_stdout(io.StringIO()):
            module.main(["--hermes-home", str(self.home), "remove", "--slug", "widgets"])
        self.assertEqual(([[self.record()]], [self.record()]), (stored, self.left()))
        self.assertEqual([], self.entries())

    def test_a_failure_in_the_second_try_keeps_the_list_and_names_no_other_project(self):
        self.bound()
        self.ok("remove", "--slug", "widgets", env={"DISCORD_BOT_TOKEN": ""})
        self.refuse("DELETE", f"{self.POSTS}/pins/{self.ID}", 500)
        self.refuse("PATCH", self.CH, 429)
        out = self.add_other()
        unpin = f"an old message in the channel {CHANNEL} was not unpinned: 500"
        self.assertEqual([unpin, "the topic of the channel of gadgets was not set: 429"], out["warnings"])
        self.assertEqual([self.record()], self.left())
        self.assertNotIn("widgets", json.dumps([out["warnings"], [body for _, _, body in self.discord.calls()][-3:]]))

        self.refuse("DELETE", f"{self.POSTS}/pins/{self.ID}", 403)
        r = self.cli("discord", "describe", "--slug", "gadgets")
        unpin = f"an old message in the channel {CHANNEL} was not unpinned: the bot needs the right Pin Messages"
        self.assertEqual((1, f"projects.py: {unpin}\n"), (r.returncode, r.stderr))
        self.assertEqual(self.result("written", warnings=[unpin], slug="gadgets"), json.loads(r.stdout))
        self.assertEqual([self.record(topic=None)], self.left())

        self.assertEqual(self.result(slug="gadgets"), self.ok("discord", "describe", "--slug", "gadgets"))
        self.assertEqual((None, [self.ID2]), (self.left(), self.pinned()))

    def test_the_topic_of_a_person_ends_the_wait_and_stays(self):
        self.bound()
        self.ok("remove", "--slug", "widgets", env={"DISCORD_BOT_TOKEN": ""})
        self.discord.topics[CHANNEL] = "Our own words"
        self.assertEqual([self.PERSON.replace("widgets", "gadgets")], self.add_other()["warnings"])
        self.assertEqual(("Our own words", None), (self.discord.topics[CHANNEL], self.left()))

    def test_the_project_itself_comes_back_to_the_channel(self):
        self.bound()
        self.ok("set", "--slug", "widgets", "--discord-channel", "none", env={"DISCORD_BOT_TOKEN": ""})
        self.assertNotIn("warnings", self.ok("set", "--slug", "widgets", "--discord-channel", CHANNEL))
        self.assertEqual((None, self.TOPIC, [self.ID2]), (self.left(), self.discord.topics[CHANNEL], self.pinned()))

    def test_all_takes_away_what_is_left_in_a_channel_without_a_project(self):
        self.bound()
        self.ok("remove", "--slug", "widgets", env={"DISCORD_BOT_TOKEN": ""})
        r = self.cli("discord", "describe", "--all", env={"DISCORD_BOT_TOKEN": ""})
        self.assertEqual((1, f"projects.py: {NO_TOKEN}\n"), (r.returncode, r.stderr))
        self.assertEqual({"projects": [], "warnings": [NO_TOKEN]}, json.loads(r.stdout))
        self.refuse("DELETE", f"{self.POSTS}/pins/{self.ID}", 500)
        self.refuse("PATCH", self.CH, 429)
        r = self.cli("discord", "describe", "--all")
        warnings = [f"an old message in the channel {CHANNEL} was not unpinned: 500",
                    f"an old topic of the channel {CHANNEL} was not emptied: 429"]
        self.assertEqual((1, f"projects.py: {'; '.join(warnings)}\n"), (r.returncode, r.stderr))
        self.assertEqual({"projects": [], "warnings": warnings}, json.loads(r.stdout))
        self.assertEqual([self.record()], self.left())
        self.refuse("PATCH", self.CH)
        right = f"an old topic of the channel {CHANNEL} was not emptied: the bot needs the right Manage Channels"
        self.assertEqual({"projects": [], "warnings": [right]}, self.ok("discord", "describe", "--all"))
        self.assertEqual({"projects": []}, self.ok("discord", "describe", "--all"))
        self.assertEqual((None, "", []), (self.left(), self.discord.topics[CHANNEL], self.pinned()))

    # -- the name of the client (contract 12.88) --
    def test_set_client_writes_the_new_topic(self):
        self.bound()
        out = self.ok("set", "--slug", "widgets", "--client", "globex")
        topic = self.TOPIC.replace("acme", "globex")
        self.assertEqual(self.stored(self.message(head="widgets (globex)"), topic=topic), out["project"]["discordGuide"])
        self.assertNotIn("warnings", out)
        self.assertEqual((topic, [("PATCH", self.CH), ("PATCH", f"{self.POSTS}/{self.ID}")]),
                         (self.discord.topics[CHANNEL], self.writes()))
        self.refuse("PATCH", self.CH, 500)
        out = self.ok("set", "--slug", "widgets", "--client", "acme")
        self.assertEqual(["the topic of the channel of widgets was not set: 500"], out["warnings"])
        self.assertEqual("acme", out["project"]["client"])

    def test_the_name_of_a_client_goes_into_the_topic_of_each_of_its_projects(self):
        def entry(slug, channel, client="acme", **more):
            return {"slug": slug, "client": client, "path": str(self.repo), "board": f"if-{slug}",
                    "discordChannel": channel, **more}

        self.seed_registry([entry("one", CHANNEL), entry("none", None), entry("away", CH_1, owner="laptop"),
                            entry("two", CHANNEL2), entry("other", CH_2, "globex")])
        client = {"slug": "acme", "name": "Acme Inc", "githubOwner": None, "discordCategory": None, "dataDir": None,
                  "projects": 4}
        self.refuse("POST", self.POSTS, 500)
        out = self.ok("client", "set", "--slug", "acme", "--name", "Acme Inc")
        self.assertEqual({"client": client, "warnings": ["the message of one was not posted: 500"]}, out)
        topic = "{} (Acme Inc): the PM of this project answers here. Name the bot and write your question to start a thread."
        self.assertEqual({CHANNEL: topic.format("one"), CHANNEL2: topic.format("two")}, self.discord.topics)
        self.assertEqual({CHANNEL, CHANNEL2}, {path.split("/")[2] for _, path, _ in self.discord.calls()})
        out = self.ok("client", "set", "--slug", "acme", "--name", "Acme", env={"DISCORD_BOT_TOKEN": ""})
        self.assertEqual({"client": {**client, "name": "Acme"}, "warnings": [NO_TOKEN]}, out)
        self.discord.requests.clear()
        self.assertEqual({"client": {**client, "name": "Acme", "githubOwner": "acme"}},
                         self.ok("client", "set", "--slug", "acme", "--github-owner", "acme"))
        self.assertEqual([], self.discord.requests)

    def test_a_project_without_a_channel_gets_no_call_for_a_new_client(self):
        self.add("widgets", "acme", self.repo)
        self.ok("set", "--slug", "widgets", "--client", "globex")
        self.ok("client", "set", "--slug", "globex", "--name", "Globex")
        self.assertEqual([], self.discord.requests)

    # -- the topic of another project (contract 12.93) --
    ANOTHER = ("the channel of widgets says that it belongs to another project; nothing was written there. Give widgets "
               "another channel, or run: projects.py discord describe --slug widgets --force")
    ASK = " Name the bot and write your question to start a thread."
    ASK_BEFORE_12_88 = " Name the bot to start a thread."

    def nothing_written(self, **more):
        return {**self.result("kept", "kept", False, [self.ANOTHER]), **more}

    def names_no_other(self, *results):
        for r in results:
            self.assertNotIn("gadgets", r.stdout + r.stderr)
            self.assertNotIn("globex", r.stdout + r.stderr)

    def run_kept(self, *args):
        """Run a command on a channel of another project: no call that writes. Returns the whole output."""
        self.discord.topics[CHANNEL] = self.OTHER_TOPIC
        self.discord.requests.clear()
        r = self.cli(*args)
        self.assertEqual((0, ""), (r.returncode, r.stderr))
        self.assertEqual([], self.writes())
        self.assertEqual(self.OTHER_TOPIC, self.discord.topics[CHANNEL])
        self.names_no_other(r)
        return json.loads(r.stdout)

    def gateway_note(self):
        return GATEWAY

    def test_set_owner_local_writes_nothing_into_the_channel_of_another_project(self):
        self.bound()
        bound = self.entries()[0]
        self.ok("set", "--slug", "widgets", "--owner", "thebeast")
        self.refuse_routes()
        out = self.run_kept("set", "--slug", "widgets", "--owner", "local")
        self.assertEqual({"project": bound, "gateway": self.gateway_note(), "warnings": [self.ANOTHER]}, out)
        self.assertEqual([bound], self.entries())

    def test_add_writes_nothing_into_the_channel_of_another_project(self):
        self.refuse_routes()
        out = self.run_kept("add", "--slug", "widgets", "--client", "acme", "--path", str(self.repo),
                            "--discord-channel", CHANNEL)
        entry = {"slug": "widgets", "client": "acme", "path": str(self.repo), "board": "if-widgets",
                 "forge": {"type": "github", "owner": "acme", "repo": "widgets"}, "discordChannel": CHANNEL,
                 "notifyTarget": f"discord:{CHANNEL}", "addedAt": out["project"]["addedAt"], "owner": "local",
                 "hermesProject": "p_fake"}
        self.assertEqual({"project": entry, "created": self.created(board=True, channelPrompt=True, route=True,
                                                                    freeResponse=True),
                          "gateway": self.gateway_note(), "warnings": [self.ANOTHER],
                          "handedOver": self.handed_over("waits for a restart of the gateway", channel=CHANNEL)}, out)
        self.assertEqual([entry], self.entries())

    def test_set_discord_channel_writes_nothing_into_the_channel_of_another_project(self):
        before = self.add("widgets", "acme", self.repo)["project"]
        self.refuse_routes()
        out = self.run_kept("set", "--slug", "widgets", "--discord-channel", CHANNEL)
        entry = {**before, "discordChannel": CHANNEL, "notifyTarget": f"discord:{CHANNEL}"}
        self.assertEqual({"project": entry, "gateway": self.gateway_note(), "warnings": [self.ANOTHER]}, out)
        self.assertEqual([entry], self.entries())

    def test_describe_writes_nothing_for_each_form_of_the_topic_of_another_project(self):
        self.bound()
        entry = self.entries()[0]
        self.discord.messages[self.ID].update(content="old", pinned=False)
        for head in ("gadgets", "gadgets (globex)", "big\\*data\\_co", "big\\*data\\_co (A \\*B\\_ (C))"):
            for ask in ("", self.ASK, self.ASK_BEFORE_12_88):
                topic = f"{head}: the PM of this project answers here.{ask}"
                with self.subTest(topic=topic):
                    self.discord.topics[CHANNEL] = topic
                    self.discord.requests.clear()
                    self.assertEqual(self.nothing_written(), self.describe())
                    self.assertEqual([("GET", self.CH, None)], self.discord.calls())
                    self.assertEqual([entry], self.entries())
        self.assertEqual({"channel": CHANNEL, "content": "old", "pinned": False}, self.discord.messages[self.ID])

    def test_force_replaces_the_topic_of_another_project(self):
        self.discord.topics[CHANNEL] = self.OTHER_TOPIC
        self.bind()
        self.discord.requests.clear()
        self.assertEqual(self.result("written", "posted"), self.describe("--force"))
        self.assertEqual([("PATCH", self.CH), ("POST", self.POSTS), ("PUT", f"{self.POSTS}/pins/{self.ID}")],
                         self.writes())
        self.assertEqual(self.stored(), self.guide())

    def test_a_topic_of_the_project_with_another_name_of_the_client_is_written_as_its_own(self):
        self.bound()
        for head in ("widgets", "widgets (Old Name)"):
            for ask in ("", self.ASK, self.ASK_BEFORE_12_88):
                topic = f"{head}: the PM of this project answers here.{ask}"
                if topic == self.TOPIC:
                    continue
                with self.subTest(topic=topic):
                    self.discord.topics[CHANNEL] = topic
                    self.assertEqual(self.result("written"), self.describe())
                    self.assertEqual(self.TOPIC, self.discord.topics[CHANNEL])

    def test_a_sentence_of_a_person_before_the_words_of_the_script_is_a_topic_of_a_person(self):
        topic = "Our channel: the PM of this project answers here."
        self.discord.topics[CHANNEL] = topic
        self.assertEqual([self.PERSON], self.bind()["warnings"])
        self.assertEqual({"message": self.ID, "topic": None, "hash": guide_mark(self.message())}, self.guide())
        self.assertEqual((topic, [self.ID]), (self.discord.topics[CHANNEL], self.pinned()))

    def test_all_goes_on_after_the_channel_of_another_project(self):
        def entry(slug, channel):
            return {"slug": slug, "client": "acme", "path": str(self.repo), "board": f"if-{slug}",
                    "discordChannel": channel}

        self.seed_registry([entry("widgets", CHANNEL), entry("two", CHANNEL2)])
        self.discord.topics[CHANNEL] = self.OTHER_TOPIC
        r = self.cli("discord", "describe", "--all")
        self.assertEqual((0, ""), (r.returncode, r.stderr))
        self.assertEqual({"projects": [self.nothing_written(), self.result("written", "posted", slug="two")]},
                         json.loads(r.stdout))
        self.assertEqual({CHANNEL2}, {path.split("/")[2] for _, path in self.writes()})
        self.names_no_other(r)

    # -- refusals and --all --
    def test_a_project_without_a_channel_or_of_another_machine_is_refused_before_any_call(self):
        self.add("widgets", "acme", self.repo)
        err = self.fails("discord", "describe", "--slug", "widgets")
        self.assertEqual("projects.py: widgets has no Discord channel\n", err)
        data = json.loads(self.registry.read_text())
        data["projects"][0].update(owner="laptop", discordChannel=CHANNEL)
        self.registry.write_text(json.dumps(data))
        self.fails("discord", "describe", "--slug", "widgets", text="'laptop'")
        self.assertEqual([], self.discord.requests)

    def test_all_skips_and_goes_on_after_a_failure(self):
        def entry(slug, channel, **more):
            return {"slug": slug, "client": "acme", "path": str(self.repo), "board": f"if-{slug}",
                    "discordChannel": channel, **more}

        self.seed_registry([entry("one", CHANNEL), entry("none", None), entry("away", CH_1, owner="laptop"),
                            entry("two", CHANNEL2)])
        self.refuse("POST", self.POSTS, 500)
        r = self.cli("discord", "describe", "--all")
        error = "the message of one was not posted: 500"
        self.assertEqual((1, f"projects.py: {error}\n"), (r.returncode, r.stderr))
        self.assertEqual({"projects": [self.result("written", "failed", False, [error], "one"),
                                       self.result("written", "posted", slug="two")]}, json.loads(r.stdout))
        self.assertEqual({CHANNEL, CHANNEL2}, {path.split("/")[2] for _, path, _ in self.discord.calls()})
        self.assertEqual({"projects": [self.result(message="posted", slug="one"), self.result(slug="two")]},
                         self.ok("discord", "describe", "--all"))


class StatusAndQuestions(DiscordBase):
    """Contract 12.167: one status message that is edited, and a new message only for a question."""

    POSTS = f"/channels/{CHANNEL}/messages"
    ID = "500000000000000001"           # the first message of the fake
    ID2 = "500000000000000002"
    USER = "900000000000000007"
    QUIET = {"parse": []}
    TOPIC_READ = ("GET", f"/channels/{CHANNEL}", None)      # each command reads the topic first (contract 12.169)
    ANOTHER = ("projects.py: the channel of widgets says that it belongs to another project; nothing was written there. "
               "Give widgets another channel, or run: projects.py discord describe --slug widgets --force\n")
    OTHER_TOPIC = "gadgets (globex): the PM of this project answers here."

    def setUp(self):
        super().setUp()
        self.seed_registry([{"slug": "widgets", "client": "acme", "discordChannel": CHANNEL, "owner": "local"}])

    def file(self, text, name="text.md"):
        path = self.tmp / name
        path.write_text(text)
        return str(path)

    def entry(self):
        return self.entries()[0]

    def status(self, text):
        return self.ok("discord", "status", "--slug", "widgets", "--file", self.file(text))

    def ask(self, text, *extra):
        return self.ok("discord", "ask", "--slug", "widgets", "--file", self.file(text), *extra)

    def answered(self, message, text):
        return self.ok("discord", "answered", "--slug", "widgets", "--message", message, "--file", self.file(text))

    def post(self, content, mentions=None):
        return ("POST", self.POSTS, {"content": content, "allowed_mentions": mentions or self.QUIET})

    def thread(self, message, name):
        return ("POST", f"{self.POSTS}/{message}/threads", {"name": name})

    def out(self, state, message=ID):
        return {"slug": "widgets", "message": message, "status": state}

    def test_the_first_state_is_posted_and_its_id_is_stored(self):
        self.assertEqual(self.out("posted"), self.status("Batch 1 runs.\n"))
        self.assertEqual([self.TOPIC_READ, self.post("Batch 1 runs.")], self.discord.calls())
        self.assertEqual(self.ID, self.entry()["discordStatus"])
        self.assertEqual(False, self.discord.messages[self.ID]["pinned"])

    def test_a_second_state_edits_the_first_message(self):
        self.status("Batch 1 runs.")
        self.discord.requests.clear()
        self.assertEqual(self.out("edited"), self.status("Batch 1 is merged."))
        self.assertEqual([self.TOPIC_READ, ("GET", f"{self.POSTS}/{self.ID}", None),
                          ("PATCH", f"{self.POSTS}/{self.ID}",
                           {"content": "Batch 1 is merged.", "allowed_mentions": self.QUIET})], self.discord.calls())
        self.assertEqual([self.ID], list(self.discord.messages))

    def test_the_same_state_makes_no_write(self):
        self.status("Batch 1 runs.")
        self.discord.requests.clear()
        self.assertEqual(self.out("unchanged"), self.status("Batch 1 runs.\n"))
        self.assertEqual([self.TOPIC_READ, ("GET", f"{self.POSTS}/{self.ID}", None)], self.discord.calls())

    def test_a_deleted_status_message_is_posted_again_once(self):
        self.status("Batch 1 runs.")
        del self.discord.messages[self.ID]
        self.assertEqual(self.out("posted", self.ID2), self.status("Batch 2 runs."))
        self.assertEqual(self.ID2, self.entry()["discordStatus"])
        self.assertEqual(self.out("unchanged", self.ID2), self.status("Batch 2 runs."))
        self.assertEqual([self.ID2], list(self.discord.messages))

    def test_two_runs_at_the_same_time_leave_one_message(self):
        self.discord.slow = 1
        path, results = self.file("Batch 1 runs."), []
        runs = [threading.Thread(target=lambda: results.append(
            self.cli("discord", "status", "--slug", "widgets", "--file", path))) for _ in range(2)]
        for run in runs:
            run.start()
        for run in runs:
            run.join()
        self.assertEqual([0, 0], [r.returncode for r in results], [r.stderr for r in results])
        self.assertEqual(["posted", "unchanged"], sorted(json.loads(r.stdout)["status"] for r in results))
        self.assertEqual([self.ID], list(self.discord.messages))

    def test_a_long_state_keeps_what_waits_at_the_top_and_cuts_at_the_end_of_a_line(self):
        waits = "**Waits for you**\n- Approve the promotion.\n- Name the server."
        done = [f"- shipped {n:02d} " + "x" * 87 for n in range(30)]      # 100 units each
        self.status("**Shipped**\n" + "\n".join(done[:2]) + "\n\n" + waits + "\n\n" + "\n".join(done[2:]))
        kept = "**Shipped**\n" + "\n".join(done[:2]) + "\n\n" + "\n".join(done[2:19])
        self.assertEqual(waits + "\n\n" + kept + "\n(cut)", self.discord.messages[self.ID]["content"])

    def test_the_limit_counts_utf_16_units(self):
        line = "\U0001F600" * 500          # 1000 units, 500 characters
        self.status(line + "\n" + line)
        self.assertEqual(line + "\n(cut)", self.discord.messages[self.ID]["content"])

    def test_a_state_of_exactly_the_limit_is_not_cut(self):
        text = "a" * 999 + "\n" + "b" * 1000
        self.status(text)
        self.assertEqual(text, self.discord.messages[self.ID]["content"])

    def test_a_state_with_mentions_notifies_nobody(self):
        self.status(f"@everyone and <@{self.USER}> see this.")
        self.assertEqual([self.TOPIC_READ, self.post(f"@everyone and <@{self.USER}> see this.")], self.discord.calls())

    def test_each_question_is_a_new_message_with_a_thread(self):
        first = self.ask("Which region?\nThe choices are A and B.\n")
        self.assertEqual({"slug": "widgets", "message": self.ID, "thread": self.ID}, first)
        self.assertEqual({"slug": "widgets", "message": self.ID2, "thread": self.ID2}, self.ask("Which name?"))
        self.assertEqual([self.TOPIC_READ, self.post("Which region?\nThe choices are A and B."),
                          self.thread(self.ID, "Question: Which region?"),
                          self.TOPIC_READ, self.post("Which name?"), self.thread(self.ID2, "Question: Which name?")],
                         self.discord.calls())
        self.assertEqual([self.ID, self.ID2], self.entry()["discordQuestions"])

    def test_a_refused_thread_leaves_the_message_and_gives_a_warning(self):
        self.discord.script[("POST", f"{self.POSTS}/{self.ID}/threads")] = [(403, {"message": "no"}, {})]
        self.assertEqual({"slug": "widgets", "message": self.ID, "thread": None, "warnings": [
            "the thread of the question of widgets was not made: the bot needs the right Create Public Threads"]},
            self.ask("Which region?"))
        self.assertEqual([self.ID], self.entry()["discordQuestions"])
        self.assertEqual([self.ID], list(self.discord.messages))

    def test_a_long_first_line_gives_a_thread_name_of_100_characters(self):
        self.ask("y" * 200)
        self.assertEqual(self.thread(self.ID, "Question: " + "y" * 90), self.discord.calls()[2])

    def test_a_mention_allows_exactly_the_one_user(self):
        self.ask("Which region? @everyone", "--mention", self.USER)
        self.assertEqual(self.post(f"<@{self.USER}> Which region? @everyone", {"parse": [], "users": [self.USER]}),
                         self.discord.calls()[1])
        self.assertEqual(self.thread(self.ID, "Question: Which region? @everyone"), self.discord.calls()[2])

    def test_a_mention_that_is_no_user_id_makes_no_call(self):
        self.fails("discord", "ask", "--slug", "widgets", "--file", self.file("Which?"), "--mention", "everyone",
                   text="discord user id 'everyone' is not valid: a Discord user id is 17 to 20 digits")
        self.assertEqual([], self.discord.calls())

    def test_a_question_over_the_limit_is_refused_and_nothing_is_posted(self):
        self.assertEqual("projects.py: the question has 2001 UTF-16 units; the limit is 2000\n",
                         self.fails("discord", "ask", "--slug", "widgets", "--file", self.file("z" * 2001)))
        self.assertEqual([], self.discord.calls())
        self.assertNotIn("discordQuestions", self.entry())

    def test_a_question_that_is_not_posted_is_not_stored(self):
        self.discord.script[("POST", self.POSTS)] = [(500, {"message": "no"}, {})]
        self.assertEqual("projects.py: the question of widgets was not posted: 500\n",
                         self.fails("discord", "ask", "--slug", "widgets", "--file", self.file("Which?")))
        self.assertNotIn("discordQuestions", self.entry())

    def test_answered_changes_only_the_message_of_this_question(self):
        self.ask("Which region?\nA or B.")
        self.ask("Which name?")
        self.discord.requests.clear()
        self.assertEqual({"slug": "widgets", "message": self.ID}, self.answered(self.ID, "Region A.\n"))
        text = "**Answered:** Region A.\n\nWhich region?\nA or B."
        self.assertEqual([self.TOPIC_READ, ("GET", f"{self.POSTS}/{self.ID}", None),
                          ("PATCH", f"{self.POSTS}/{self.ID}", {"content": text, "allowed_mentions": self.QUIET})],
                         self.discord.calls())
        self.assertEqual(["Which name?", text], sorted((m["content"] for m in self.discord.messages.values()),
                                                       key=len))
        self.assertEqual([self.ID2], self.entry()["discordQuestions"])

    def test_an_unknown_id_is_refused_before_any_call(self):
        self.ask("Which region?")
        self.answered(self.ID, "Region A.")
        self.discord.requests.clear()
        for message in (self.ID, self.ID2):     # answered already, and never asked
            self.assertEqual(f"projects.py: widgets has no open question with the id {message}\n",
                             self.fails("discord", "answered", "--slug", "widgets", "--message", message,
                                        "--file", self.file("B.")))
        self.assertEqual([], self.discord.calls())

    def test_a_long_question_is_cut_below_its_answer(self):
        lines = [f"line {n:02d} " + "q" * 91 for n in range(20)]     # 99 units each, 1999 together
        self.ask("\n".join(lines))
        self.answered(self.ID, "Region A.")
        self.assertEqual("**Answered:** Region A.\n\n" + "\n".join(lines[:19]) + "\n(cut)",
                         self.discord.messages[self.ID]["content"])

    def test_an_answer_over_its_limit_is_refused_before_any_call(self):
        self.ask("Which region?")
        self.discord.requests.clear()
        self.assertEqual("projects.py: the answer has 1801 UTF-16 units; the limit is 1800\n",
                         self.fails("discord", "answered", "--slug", "widgets", "--message", self.ID,
                                    "--file", self.file("a" * 1801)))
        self.assertEqual([], self.discord.calls())

    def test_a_deleted_question_is_not_marked(self):
        self.ask("Which region?")
        del self.discord.messages[self.ID]
        self.assertEqual("projects.py: the question of widgets was not marked as answered: 404\n",
                         self.fails("discord", "answered", "--slug", "widgets", "--message", self.ID,
                                    "--file", self.file("A.")))

    def refused(self, method, path, *command):
        """The whole error of a command whose one call `method path` gets a 403."""
        self.discord.script[(method, path)] = [(403, {"message": "no"}, {})]
        return self.fails("discord", *command, "--slug", "widgets", "--file", self.file("Batch 2 runs."))

    def test_a_refused_read_of_the_status_names_the_right_to_read(self):
        self.status("Batch 1 runs.")
        self.discord.requests.clear()
        self.assertEqual("projects.py: the status message of widgets was not written: "
                         "the bot needs the right Read Message History\n",
                         self.refused("GET", f"{self.POSTS}/{self.ID}", "status"))
        self.assertEqual([self.TOPIC_READ, ("GET", f"{self.POSTS}/{self.ID}", None)], self.discord.calls())

    def test_a_refused_write_of_the_status_names_the_right_to_send(self):
        line = ("projects.py: the status message of widgets was not written: "
                "the bot needs the right View Channel and Send Messages\n")
        self.assertEqual(line, self.refused("POST", self.POSTS, "status"))
        self.assertNotIn("discordStatus", self.entry())

    def test_a_refused_call_of_answered_names_the_right_of_this_call(self):
        self.ask("Which region?")
        self.assertEqual("projects.py: the question of widgets was not marked as answered: "
                         "the bot needs the right Read Message History\n",
                         self.refused("GET", f"{self.POSTS}/{self.ID}", "answered", "--message", self.ID))
        self.assertEqual([self.ID], self.entry()["discordQuestions"])

    # -- a message of another bot (contract 12.171) --
    def refuse_edit(self, message):
        self.discord.script[("PATCH", f"{self.POSTS}/{message}")] = [
            (403, {"message": "Cannot edit a message authored by another user", "code": 50005}, {})]

    def test_a_status_message_of_another_bot_gets_a_new_one(self):
        self.status("Batch 1 runs.")
        self.discord.requests.clear()
        self.refuse_edit(self.ID)
        self.assertEqual({**self.out("posted", self.ID2), "warnings": [
            f"the status message {self.ID} is of another bot and stays in the channel; delete it by hand"]},
            self.status("Batch 2 runs."))
        self.assertEqual([self.TOPIC_READ, ("GET", f"{self.POSTS}/{self.ID}", None),
                          ("PATCH", f"{self.POSTS}/{self.ID}",
                           {"content": "Batch 2 runs.", "allowed_mentions": self.QUIET}),
                          self.post("Batch 2 runs.")], self.discord.calls())
        self.assertEqual(self.ID2, self.entry()["discordStatus"])
        self.assertEqual(["Batch 1 runs.", "Batch 2 runs."], [m["content"] for m in self.discord.messages.values()])

    def test_a_new_status_message_that_is_refused_keeps_the_stored_id(self):
        self.status("Batch 1 runs.")
        self.refuse_edit(self.ID)
        self.assertEqual("projects.py: the status message of widgets was not written: "
                         "the bot needs the right View Channel and Send Messages\n",
                         self.refused("POST", self.POSTS, "status"))
        self.assertEqual(self.ID, self.entry()["discordStatus"])

    def test_a_question_of_another_bot_leaves_the_list_and_is_not_marked(self):
        self.ask("Which region?")
        self.ask("Which name?")
        self.discord.requests.clear()
        self.refuse_edit(self.ID)
        self.assertEqual({"slug": "widgets", "message": self.ID, "warnings": [
            f"the question {self.ID} is of another bot and was not marked; the answer is on the issue"]},
            self.answered(self.ID, "Region A."))
        self.assertEqual([self.TOPIC_READ, ("GET", f"{self.POSTS}/{self.ID}", None),
                          ("PATCH", f"{self.POSTS}/{self.ID}", {
                              "content": "**Answered:** Region A.\n\nWhich region?",
                              "allowed_mentions": self.QUIET})], self.discord.calls())
        self.assertEqual([self.ID2], self.entry()["discordQuestions"])
        self.assertEqual("Which region?", self.discord.messages[self.ID]["content"])

    def test_a_403_at_the_read_of_a_message_stays_an_error(self):
        self.status("Batch 1 runs.")
        self.ask("Which region?")
        for command, message, line in (
                (("status",), self.ID, "the status message of widgets was not written"),
                (("answered", "--message", self.ID2), self.ID2,
                 "the question of widgets was not marked as answered")):
            with self.subTest(command=command[0]):
                self.discord.requests.clear()
                before = self.entry()
                self.assertEqual(f"projects.py: {line}: the bot needs the right Read Message History\n",
                                 self.refused("GET", f"{self.POSTS}/{message}", *command))
                self.assertEqual([self.TOPIC_READ, ("GET", f"{self.POSTS}/{message}", None)], self.discord.calls())
                self.assertEqual(before, self.entry())

    def test_set_to_no_channel_takes_both_keys_out(self):
        self.ok("settings", "set", "--key", "discord.guildId", "--value", GUILD)
        repo = self.make_repo("w", remote="https://github.com/acme/widgets.git")
        for channel in ("none", CHANNEL2):
            with self.subTest(channel=channel):
                self.seed_registry([])
                self.ok("add", "--slug", "widgets", "--client", "acme", "--path", str(repo),
                        "--discord-channel", CHANNEL)
                self.status("Batch 1 runs.")
                self.ask("Which region?")
                self.assertIn("discordStatus", self.entry())
                self.assertIn("discordQuestions", self.entry())
                self.ok("set", "--slug", "widgets", "--discord-channel", channel)
                self.assertNotIn("discordStatus", self.entry())
                self.assertNotIn("discordQuestions", self.entry())

    def commands(self):
        """The three commands, each with the start of the line for a read that Discord refused. One question is open."""
        self.seed_registry([{"slug": "widgets", "client": "acme", "discordChannel": CHANNEL, "owner": "local",
                             "discordQuestions": [self.ID]}])
        self.discord.messages[self.ID] = {"channel": CHANNEL, "content": "Which region?", "pinned": False}
        file = ("--slug", "widgets", "--file", self.file("Batch 2 runs."))
        return ((("discord", "status", *file), "the status message of widgets was not written"),
                (("discord", "ask", *file), "the question of widgets was not posted"),
                (("discord", "answered", *file, "--message", self.ID),
                 "the question of widgets was not marked as answered"))

    def test_the_channel_of_another_project_stops_each_command_before_a_write(self):
        for command, _ in self.commands():
            with self.subTest(command=command[1]):
                self.discord.topics[CHANNEL] = self.OTHER_TOPIC
                self.discord.requests.clear()
                before = self.registry.read_bytes()
                r = self.cli(*command)
                self.assertEqual((r.returncode, r.stdout, r.stderr), (1, "", self.ANOTHER))
                self.assertEqual([self.TOPIC_READ], self.discord.calls())
                self.assertEqual(before, self.registry.read_bytes())

    def test_a_topic_of_this_project_of_a_person_or_no_topic_stops_no_command(self):
        for topic in ("widgets (acme): the PM of this project answers here.", "Our channel for widgets.", None):
            self.discord.topics[CHANNEL] = topic
            for command, _ in self.commands():
                with self.subTest(topic=topic, command=command[1]):
                    self.ok(*command)

    def test_a_refused_read_of_the_topic_names_the_right_to_view(self):
        for command, start in self.commands():
            with self.subTest(command=command[1]):
                self.discord.script[self.TOPIC_READ[:2]] = [(403, {"message": "no"}, {})]
                self.discord.requests.clear()
                self.assertEqual(f"projects.py: {start}: the bot needs the right View Channel\n", self.fails(*command))
                self.assertEqual([self.TOPIC_READ], self.discord.calls())

    def test_another_machine_and_no_channel_are_refused_before_any_call(self):
        commands = (("status",), ("ask",), ("answered", "--message", self.ID))
        for more, line in (({"owner": "thebeast", "discordChannel": CHANNEL},
                            "project 'widgets' is owned by machine 'thebeast'; change it on that machine"),
                           ({"owner": "local", "discordChannel": None}, "widgets has no Discord channel")):
            self.seed_registry([{"slug": "widgets", "client": "acme", "discordQuestions": [self.ID], **more}])
            for command in commands:
                with self.subTest(command=command[0], line=line):
                    self.assertEqual(f"projects.py: {line}\n", self.fails(
                        "discord", *command, "--slug", "widgets", "--file", self.file("Text.")))
        self.assertEqual([], self.discord.calls())


class NewChannel(DiscordBase):
    """Contract 12.168: `add` makes the channel, posts the first message and says who has the project."""

    CATEGORY, MADE = "500000000000000001", "500000000000000002"      # the ids that the fake gives, in this order
    RESTART = "waits for a restart of the gateway"
    MISSING = ("widgets has no Discord channel: {}. Add one later: projects.py set --slug widgets "
               "--discord-channel <channel id>")
    NO_RIGHT = "the bot lacks the Manage Channels permission in this server"
    HEAD = ("**This project starts here.** I am the PM of widgets. Its questions and its build updates come into this "
            "channel, and into no other one.\nTo start, write here: ")
    LAST = "\nI answer after the next restart of the gateway of this machine."
    FIND = [("GET", "/users/@me/guilds", None), ("GET", f"/guilds/{GUILD}/channels", None)]
    TOPIC = Guide.TOPIC
    gateway = GATEWAY

    def setUp(self):
        super().setUp()
        self.maxDiff = None
        self.refuse_routes()
        self.ok("settings", "set", "--key", "machineName", "--value", "box")
        self.repo = self.make_repo("w", remote="https://github.com/acme/widgets.git")
        self.args = ("add", "--slug", "widgets", "--client", "acme", "--path", str(self.repo))

    def guide_text(self):
        return guide_message("thread", folder=str(self.repo))

    def stored(self, message_id):
        return {"message": message_id, "topic": self.TOPIC, "hash": guide_mark(self.guide_text())}

    def entry(self, out, channel, **more):
        return {"slug": "widgets", "client": "acme", "path": str(self.repo), "board": "if-widgets",
                "forge": {"type": "github", "owner": "acme", "repo": "widgets"}, "discordChannel": channel,
                "notifyTarget": channel and f"discord:{channel}", "addedAt": out["project"]["addedAt"], "owner": "local",
                "hermesProject": "p_fake", **more}

    def message_calls(self, channel, first, step="`Plan this project.`", last=LAST):
        """The calls for the topic, the pinned message `first - 1` and the first message `first`."""
        at = f"/channels/{channel}"
        return [("GET", at, None), ("PATCH", at, {"topic": self.TOPIC}),
                ("POST", f"{at}/messages", {"content": self.guide_text(), "allowed_mentions": {"parse": []}}),
                ("PUT", f"{at}/messages/pins/{int(first) - 1}", None), ("GET", at, None),
                ("POST", f"{at}/messages", {"content": self.HEAD + step + last, "allowed_mentions": {"parse": []}})]

    def refuse(self, method, path, status=403, before=()):
        self.discord.script[(method, path)] = [*before, (status, {"message": "no " + TOKEN}, {})]

    def assert_without_channel(self, reason, created=None, notify=None):
        """Exit 0, the project is there without a channel, and the one warning is the whole text."""
        out = self.ok(*self.args)
        entry = self.entry(out, None, notifyTarget=notify)
        self.assertEqual({"project": entry, "created": created or self.created(board=True),
                          "warnings": [self.MISSING.format(reason)], "handedOver": self.handed_over()}, out)
        self.assertEqual([entry], self.entries())
        self.assertEqual({"board": "if-widgets"}, json.loads((self.repo / ".issue-flow.hermes.local.json").read_text()))
        self.assertEqual("", self.config_text())
        self.assertNotIn(TOKEN, json.dumps(out))

    # -- the five cases --
    def test_a_bot_that_may_make_channels(self):
        out = self.ok(*self.args)
        first = "500000000000000004"
        entry = self.entry(out, self.MADE, discordFirst=first,
                           discordGuide=self.stored("500000000000000003"),
                           discordGuideOwn={"channel": self.MADE, "message": "500000000000000003"})
        made = self.created(board=True, channelPrompt=True, route=True, freeResponse=True, channel=True, category=True)
        self.assertEqual({"project": entry, "created": made, "gateway": self.gateway,
                          "handedOver": self.handed_over(self.RESTART, channel=self.MADE)}, out)
        self.assertEqual([entry], self.entries())
        self.assertEqual([
            *self.FIND, ("POST", f"/guilds/{GUILD}/channels", {"name": "acme", "type": 4}),
            ("POST", f"/guilds/{GUILD}/channels", {"name": "widgets", "type": 0, "parent_id": self.CATEGORY}),
            *self.message_calls(self.MADE, first)], timeless(self.discord.calls()))

    def test_no_bot_token(self):
        self.env.pop("DISCORD_BOT_TOKEN")
        self.assert_without_channel(NO_TOKEN)
        self.assertEqual([], self.discord.calls())

    def test_a_bot_without_the_right(self):
        self.refuse("POST", f"/guilds/{GUILD}/channels")
        self.assert_without_channel(self.NO_RIGHT)
        self.assertEqual([*self.FIND, ("POST", f"/guilds/{GUILD}/channels", {"name": "acme", "type": 4})],
                         self.discord.calls())

    def test_a_channel_of_this_name_that_is_there_already(self):
        self.seed_channels()
        out = self.ok(*self.args)
        first = "500000000000000002"
        entry = self.entry(out, CH_2, discordFirst=first, discordGuide=self.stored(self.CATEGORY),
                           discordGuideOwn={"channel": CH_2, "message": self.CATEGORY})
        made = self.created(board=True, channelPrompt=True, route=True, freeResponse=True, channel=False, category=False)
        self.assertEqual({"project": entry, "created": made, "gateway": self.gateway,
                          "handedOver": self.handed_over(self.RESTART, channel=CH_2)}, out)
        self.assertEqual([entry], self.entries())
        self.assertEqual([*self.FIND, ("GET", f"/channels/{CH_2}", None), *self.message_calls(CH_2, first)],
                         timeless(self.discord.calls()))

    # -- the look before the binding (contract 12.171) --
    OTHER_TOPIC = "gadgets (globex): the PM of this project answers here."
    TAKEN = "the channel widgets says that it belongs to another project"
    LOOK = ("GET", f"/channels/{CH_2}", None)

    def test_a_found_channel_of_another_project_is_not_bound(self):
        self.seed_channels()
        self.discord.topics[CH_2] = self.OTHER_TOPIC
        self.assert_without_channel(self.TAKEN)
        self.assertEqual([*self.FIND, self.LOOK], self.discord.calls())      # no request that writes
        self.assertEqual({}, self.fake_config())
        self.assertFalse((self.home / "fake-config.json").exists())     # no route and no free response

    def test_discord_create_stops_for_a_found_channel_of_another_project(self):
        self.seed_channels()
        self.discord.topics[CH_2] = self.OTHER_TOPIC
        self.assertEqual(f"projects.py: {self.TAKEN}\n", self.fails(*self.args, "--discord-create"))
        self.assertFalse(self.registry.exists())
        self.assertEqual([*self.FIND, self.LOOK], self.discord.calls())
        self.assertEqual("", self.config_text())
        self.assertFalse((self.home / "fake-config.json").exists())

    def test_a_failed_read_of_a_found_channel_is_a_failure_of_the_channel(self):
        for status, end in ((403, "the bot needs the right View Channel"), (500, "500")):
            with self.subTest(status=status):
                self.setUp()
                self.seed_channels()
                self.refuse("GET", f"/channels/{CH_2}", status)
                reason = f"the channel widgets was not read: {end}"
                self.assert_without_channel(reason)
                self.assertEqual([*self.FIND, self.LOOK], self.discord.calls())

    def test_discord_create_stops_for_a_failed_read_of_a_found_channel(self):
        self.seed_channels()
        self.refuse("GET", f"/channels/{CH_2}", 500)
        self.assertEqual("projects.py: the channel widgets was not read: 500\n",
                         self.fails(*self.args, "--discord-create"))
        self.assertFalse(self.registry.exists())
        self.assertEqual([*self.FIND, self.LOOK], self.discord.calls())

    def test_a_found_channel_of_this_project_or_of_a_person_is_bound(self):
        for topic in (self.TOPIC, "Our own words"):
            with self.subTest(topic=topic):
                self.setUp()
                self.seed_channels()
                self.discord.topics[CH_2] = topic
                out = self.ok(*self.args)
                self.assertEqual((CH_2, True, True), (out["project"]["discordChannel"], out["created"]["route"],
                                                      out["created"]["channelPrompt"]))

    def test_a_named_channel_of_another_project_is_bound_as_before(self):
        self.discord.topics[CHANNEL] = self.OTHER_TOPIC
        out = self.ok(*self.args, "--discord-channel", CHANNEL)
        self.assertEqual((CHANNEL, True), (out["project"]["discordChannel"], out["created"]["route"]))

    # -- the command behind `Create channel` of the page (contract 12.174) --
    ADVICE = "; choose another channel, or make one with another name"

    def found(self, topic=None):
        """A channel `widgets` without a category, with this topic."""
        self.discord.channels[GUILD] = [self.chan(CH_2, "widgets")]
        if topic is not None:
            self.discord.topics[CH_2] = topic

    def test_create_channel_refuses_a_found_channel_of_another_project(self):
        self.found(self.OTHER_TOPIC)
        config = self.config_text()
        self.assertEqual(f"projects.py: {self.TAKEN}{self.ADVICE}\n",
                         self.fails("discord", "create-channel", "--name", "widgets", code=1))
        self.assertEqual([*self.FIND, self.LOOK], self.discord.calls())      # no channel is made
        self.assertEqual(config, self.config_text())
        self.assertFalse((self.home / "fake-config.json").exists())     # no route

    def test_create_channel_stops_when_the_topic_of_a_found_channel_is_not_read(self):
        for status, end in ((403, "the bot needs the right View Channel"), (500, "500"), (None, "RemoteDisconnected")):
            with self.subTest(status=status):
                self.setUp()
                self.found()
                self.refuse("GET", f"/channels/{CH_2}", status)
                self.assertEqual(f"projects.py: the channel widgets was not read: {end}\n",
                                 self.fails("discord", "create-channel", "--name", "widgets", code=1))
                self.assertEqual([*self.FIND, self.LOOK], self.discord.calls())

    def test_create_channel_gives_back_a_found_channel_that_no_other_project_has(self):
        for topic in (None, "Our own words", self.TOPIC):
            with self.subTest(topic=topic):
                self.setUp()
                self.found(topic)
                self.assertEqual({"channel": {"id": CH_2, "name": "widgets", "category": None},
                                  "created": {"category": False, "channel": False}},
                                 self.ok("discord", "create-channel", "--name", "widgets"))
                self.assertEqual([*self.FIND, self.LOOK], self.discord.calls())

    def test_create_channel_takes_the_name_in_the_form_of_discord_as_the_same_project(self):
        """Contract 12.175."""
        self.found(self.TOPIC)
        self.assertEqual({"channel": {"id": CH_2, "name": "widgets", "category": None},
                          "created": {"category": False, "channel": False}},
                         self.ok("discord", "create-channel", "--name", "Widgets"))
        self.assertEqual([*self.FIND, self.LOOK], self.discord.calls())

    def test_create_channel_refuses_the_channel_of_another_project_under_any_form_of_the_name(self):
        self.found(self.OTHER_TOPIC)
        self.assertEqual(f"projects.py: {self.TAKEN}{self.ADVICE}\n",
                         self.fails("discord", "create-channel", "--name", "Widgets", code=1))
        self.assertEqual([*self.FIND, self.LOOK], self.discord.calls())

    def test_create_channel_makes_a_new_channel_without_a_read_of_its_topic(self):
        out = self.ok("discord", "create-channel", "--name", "widgets")
        self.assertEqual({"category": False, "channel": True}, out["created"])
        self.assertEqual([*self.FIND, ("POST", f"/guilds/{GUILD}/channels", {"name": "widgets", "type": 0})],
                         self.discord.calls())

    def test_the_category_of_the_client_stays_stored_when_the_channel_is_refused(self):
        self.seed_channels()
        self.seed_registry(clients=[{"slug": "acme", "name": "Acme", "githubOwner": None, "discordCategory": None,
                                     "dataDir": None}])
        self.discord.topics[CH_2] = self.OTHER_TOPIC
        self.fails("discord", "create-channel", "--name", "widgets", "--client", "acme", text=self.TAKEN)
        self.assertEqual(CAT_A, json.loads(self.registry.read_text())["clients"][0]["discordCategory"])

    def test_add_and_then_create_channel_bind_nothing_to_the_channel_of_another_project(self):
        self.seed_channels()
        self.discord.topics[CH_2] = self.OTHER_TOPIC
        self.assert_without_channel(self.TAKEN)
        # `Create channel` of the page sends the slug and the client.
        self.assertEqual(f"projects.py: {self.TAKEN}{self.ADVICE}\n",
                         self.fails("discord", "create-channel", "--name", "widgets", "--client", "acme"))
        self.assertIsNone(self.entries()[0]["discordChannel"])
        self.assertEqual([], self.discord.posts())
        self.assertEqual("", self.config_text())        # no channel prompt
        self.assertFalse((self.home / "fake-config.json").exists())     # no route and no free response

    def test_no_discord(self):
        out = self.ok(*self.args, "--no-discord")
        entry = self.entry(out, None)
        self.assertEqual({"project": entry, "created": self.created(board=True), "handedOver": self.handed_over()}, out)
        self.assertEqual(([entry], []), (self.entries(), self.discord.calls()))

    # -- other failures of the default --
    def test_a_category_that_was_made_before_the_failure_stays_in_the_client(self):
        self.refuse("POST", f"/guilds/{GUILD}/channels", before=[(201, {"id": CAT_A, "name": "acme", "type": 4}, {})])
        self.assert_without_channel(self.NO_RIGHT)
        self.assertEqual(CAT_A, json.loads(self.registry.read_text())["clients"][0]["discordCategory"])

    def test_no_pm_profile(self):
        (self.home / "profiles" / "if-pm").rmdir()
        out = self.ok(*self.args)
        self.assertEqual([self.MISSING.format(f"profile if-pm not found at {self.home / 'profiles' / 'if-pm'}; "
                                              "install the profiles first")], out["warnings"])
        self.assertEqual([], self.discord.calls())

    def test_the_channel_of_another_project(self):
        self.seed_channels()
        self.seed_registry([{"slug": "other", "client": "acme", "path": "/x", "board": "if-x", "discordChannel": CH_2}])
        out = self.ok(*self.args)
        self.assertEqual([self.MISSING.format(f"project 'other' already uses discord channel {CH_2}")], out["warnings"])
        self.assertIsNone(out["project"]["discordChannel"])

    def test_a_config_that_cannot_be_changed_leaves_no_half_entry(self):
        config = self.home / "config.yaml"
        config.write_text("discord: {require_mention: false}\n")
        out = self.ok(*self.args, "--notify-target", "telegram:5")
        self.assertEqual([self.MISSING.format("config.yaml: 'discord' is not a block mapping; not edited; "
                                              "config.yaml was put back as it was")], out["warnings"])
        entry = self.entry(out, None, notifyTarget="telegram:5")
        self.assertEqual((entry, [entry]), (out["project"], self.entries()))
        self.assertEqual({"board": "if-widgets", "notifyTarget": "telegram:5"},
                         json.loads((self.repo / ".issue-flow.hermes.local.json").read_text()))
        self.assertEqual("discord: {require_mention: false}\n", config.read_text())

    def test_a_config_that_cannot_be_written_is_a_reason_too(self):
        """An error of the file system is a failure of the channel, and what was written before it is put back."""
        module = load_module()
        config = self.home / "config.yaml"
        config.write_text("a: 1\n")

        def route(*args):
            config.write_text("a: 2\n")
            return True
        entry = {"slug": "widgets", "discordChannel": CHANNEL}
        with mock.patch.object(module, "route_change", route), mock.patch.object(module, "route_for"), \
                mock.patch.object(module, "prompt_text"), \
                mock.patch.object(module, "prompt_set", side_effect=OSError(28, "No space left on device")):
            with self.assertRaises(module.ProjectsError) as caught:
                module.bind_channel(self.home, {}, entry, None)
        self.assertEqual("[Errno 28] No space left on device; config.yaml was put back as it was", str(caught.exception))
        self.assertEqual("a: 1\n", config.read_text())

    def test_an_answer_that_cannot_be_read_is_a_reason_too(self):
        self.discord.script[("GET", "/users/@me/guilds")] = [(429, "busy", {"Retry-After": "tomorrow"})]
        self.assert_without_channel("could not convert string to float: 'tomorrow'")

    # -- the options --
    def test_discord_create_with_a_missing_right_still_stops(self):
        self.refuse("POST", f"/guilds/{GUILD}/channels")
        self.assertEqual(f"projects.py: {self.NO_RIGHT}\n", self.fails(*self.args, "--discord-create"))
        self.assertFalse(self.registry.exists())

    def test_no_discord_with_another_option_is_refused_before_anything_is_made(self):
        for option in (("--discord-create",), ("--discord-channel", CHANNEL)):
            self.assertEqual(f"projects.py: give {option[0]} or --no-discord, not both\n",
                             self.fails(*self.args, "--no-discord", *option))
        self.assertEqual(([], []), (self.calls(), self.discord.calls()))
        self.assertFalse(self.registry.exists())

    # -- the first message --
    PLANNING = {"version": 1, "skill": "project-planner", "stage": "interview", "waitingFor": "answers", "questions": [],
                "specCommit": None, "next": "Ask.", "updatedAt": "2026-01-31T12:00:00Z"}
    STEPS = (({"docs/specs/planning.json": json.dumps(PLANNING)}, "`Go on with the plan.`", "Go on with the plan."),
             ({}, "`Plan this project.`", "Plan this project."),
             ({"docs/specs/spec.md": "---\nstatus: review\n---\n"},
              "`The spec is approved.` or `Revise the spec: <what>`", "The spec is approved. or Revise the spec: <what>"),
             ({"docs/specs/spec.md": "---\nstatus: approved\n---\n"}, "`Work the issues.`", "Work the issues."),
             ({".issue-flow.json": "{}"}, "`Work the issues.`", "Work the issues."))

    def test_the_first_message_of_each_step_with_and_without_the_line_on_the_restart(self):
        route = {"name": "issue-flow-widgets", "platform": "discord", "guild_id": GUILD, "chat_id": CH_2, "profile": "if-pm"}
        for files, step, said in self.STEPS:
            for restart in (True, False):
                with self.subTest(step=step, restart=restart):
                    self.setUp()
                    self.seed_channels()
                    if not restart:         # the gateway has this route already, and it says so (contract 12.199)
                        (self.home / "fake-config.json").write_text(json.dumps({"gateway.profile_routes": [route]}))
                        self.fake_state(useRoutes={"applied": True, "routes": 1})
                    for name, text in files.items():
                        (self.repo / name).parent.mkdir(parents=True, exist_ok=True)
                        (self.repo / name).write_text(text)
                    out = self.ok(*self.args)
                    first = self.discord.messages[out["project"]["discordFirst"]]
                    self.assertEqual({"channel": CH_2, "content": self.HEAD + step + (self.LAST if restart else ""),
                                      "pinned": False}, first)
                    state = self.RESTART if restart else "waits for the first message"
                    self.assertEqual(self.handed_over(channel=CH_2, pm={"state": state, "step": said}), out["handedOver"])

    def test_the_first_message_of_a_route_that_the_gateway_took_has_no_line_on_the_restart(self):
        self.fake_state(useRoutes={"applied": True, "routes": 1})
        self.seed_channels()
        out = self.ok(*self.args)
        self.assertNotIn("gateway", out)
        self.assertEqual(self.handed_over("waits for the first message", channel=CH_2), out["handedOver"])
        self.assertEqual(self.HEAD + "`Plan this project.`",
                         self.discord.messages[out["project"]["discordFirst"]]["content"])

    def test_a_refused_first_message_is_a_warning(self):
        self.seed_channels()
        self.refuse("POST", f"/channels/{CH_2}/messages", before=[(200, {"id": "500000000000000009"}, {})])
        self.discord.script[("PUT", f"/channels/{CH_2}/messages/pins/500000000000000009")] = [(204, None, {})]
        out = self.ok(*self.args)
        self.assertEqual(["the first message of widgets was not posted: "
                          "the bot needs the right View Channel and Send Messages"], out["warnings"])
        self.assertIsNone(self.entries()[0]["discordFirst"])

    def test_the_first_message_names_the_bot_when_the_channel_is_not_free(self):
        route = {"name": "issue-flow-widgets", "platform": "discord", "guild_id": GUILD, "chat_id": CH_2, "profile": "if-pm"}
        head = self.HEAD.replace("To start, write here: ", "To start, name me here and write: ")
        for restart in (True, False):
            with self.subTest(restart=restart):
                self.setUp()
                self.ok("settings", "set", "--key", "discord.freeResponse", "--value", "false")
                self.seed_channels()
                if not restart:         # the gateway has this route already, and it says so (contract 12.199)
                    (self.home / "fake-config.json").write_text(json.dumps({"gateway.profile_routes": [route]}))
                    self.fake_state(useRoutes={"applied": True, "routes": 1})
                out = self.ok(*self.args)
                first = self.discord.messages[out["project"]["discordFirst"]]
                self.assertEqual(head + "`Plan this project.`" + (self.LAST if restart else ""), first["content"])

    def test_the_channel_of_another_project_gets_no_message(self):
        self.seed_channels()
        self.discord.topics[CH_2] = "gadgets (globex): the PM of this project answers here."
        # The other project takes the channel after the look before the binding (12.171).
        self.discord.script[self.LOOK[:2]] = [(200, {"id": CH_2, "topic": None}, {})]
        out = self.ok(*self.args)
        self.assertEqual([Guide.ANOTHER], out["warnings"])
        self.assertEqual({}, self.discord.messages)

    def test_a_given_channel_gets_no_first_message(self):
        out = self.ok(*self.args, "--discord-channel", CHANNEL)
        self.assertEqual([self.guide_text()], [timeless(m["content"]) for m in self.discord.messages.values()])
        self.assertEqual(self.handed_over(self.RESTART, channel=CHANNEL), out["handedOver"])

    def test_the_id_leaves_the_entry_with_the_channel(self):
        self.ok(*self.args)
        self.assertIn("discordFirst", self.entries()[0])
        self.assertNotIn("discordFirst", self.ok("set", "--slug", "widgets", "--discord-channel", CHANNEL2)["project"])


class SettingsCommands(Base):
    DEFAULTS = {"dataDir": "~/src", "pmProfile": "if-pm", "boardPrefix": "if-",
                "github": {"owner": None, "visibility": "private"},
                "discord": {"guildId": None, "freeResponse": True, "showPlace": True}, "machineName": None,
                "ideas": {"notifyChannel": None, "notifyUser": None}}

    def settings_file(self):
        return self.home / "issue-flow" / "settings.json"

    def test_get_without_a_file_gives_the_defaults_and_writes_nothing(self):
        out = self.ok("settings", "get")
        self.assertEqual(out, {"settings": self.DEFAULTS, "file": {}})
        self.assertFalse(self.settings_file().exists())

    def test_set_pairs_validate_and_print_the_same_shape(self):
        out = self.ok("settings", "set", "--key", "dataDir", "--value", "~/code", "--key", "github.visibility",
                      "--value", "internal", "--key", "discord.freeResponse", "--value", "false",
                      "--key", "boardPrefix", "--value", "pm-")
        self.assertEqual(out["settings"]["dataDir"], "~/code")
        self.assertEqual(out["settings"]["github"], {"owner": None, "visibility": "internal"})
        self.assertIs(out["settings"]["discord"]["freeResponse"], False)
        self.assertEqual(out["file"], {"dataDir": "~/code", "github": {"visibility": "internal"},
                                       "discord": {"freeResponse": False}, "boardPrefix": "pm-"})
        self.assertEqual(json.loads(self.settings_file().read_text()), out["file"])
        self.assertEqual(self.ok("settings", "get"), out)

    def test_null_resets_a_key_and_drops_an_empty_group(self):
        self.ok("settings", "set", "--key", "github.owner", "--value", "acme")
        out = self.ok("settings", "set", "--key", "github.owner", "--value", "null")
        self.assertEqual(out["file"], {})
        self.assertIsNone(out["settings"]["github"]["owner"])

    def test_ideas_notify_settings_set_and_reset(self):
        out = self.ok("settings", "set", "--key", "ideas.notifyChannel", "--value", CHANNEL,
                      "--key", "ideas.notifyUser", "--value", CHANNEL2)
        self.assertEqual(out["settings"]["ideas"], {"notifyChannel": CHANNEL, "notifyUser": CHANNEL2})
        self.assertEqual(out["file"], {"ideas": {"notifyChannel": CHANNEL, "notifyUser": CHANNEL2}})
        out = self.ok("settings", "set", "--key", "ideas.notifyChannel", "--value", "null")
        self.assertEqual(out["file"], {"ideas": {"notifyUser": CHANNEL2}})
        out = self.ok("settings", "set", "--key", "ideas.notifyUser", "--value", "null")
        self.assertEqual(out["file"], {})
        self.assertEqual(out["settings"]["ideas"], {"notifyChannel": None, "notifyUser": None})

    def test_a_tilde_is_stored_as_typed(self):
        self.ok("settings", "set", "--key", "dataDir", "--value", "~/x")
        self.assertEqual(json.loads(self.settings_file().read_text())["dataDir"], "~/x")

    def test_unknown_key_and_bad_values_are_errors_and_change_nothing(self):
        self.fails("settings", "set", "--key", "nope", "--value", "1", text="unknown setting")
        for key, value in (("pmProfile", "Bad Name"), ("boardPrefix", "-x"), ("ideas.notifyChannel", "12"),
                           ("ideas.notifyUser", "<@123456789012345678>"), ("boardPrefix", "p" * 30),
                           ("github.owner", "a b"), ("github.visibility", "secret"), ("discord.guildId", "12"),
                           ("discord.freeResponse", "maybe"), ("dataDir", "a\nb"), ("dataDir", "")):
            self.fails("settings", "set", "--key", key, f"--value={value}", text=key.split(".")[-1])
        self.fails("settings", "set", "--key", "dataDir", text="each --key with a --value")
        self.fails("settings", "set", "--key", "dataDir", "--value", "/a", "--key", "pmProfile", text="each --key")
        self.assertFalse(self.settings_file().exists())

    def test_unknown_keys_of_the_file_survive(self):
        self.settings_file().parent.mkdir(parents=True)
        self.settings_file().write_text(json.dumps({"future": [1], "github": {"extra": 2}}))
        self.ok("settings", "set", "--key", "github.owner", "--value", "acme")
        self.assertEqual(json.loads(self.settings_file().read_text()),
                         {"future": [1], "github": {"extra": 2, "owner": "acme"}})

    def test_a_hand_edited_bad_value_is_an_error_not_a_default(self):
        self.settings_file().parent.mkdir(parents=True)
        self.settings_file().write_text('{"github": {"visibility": "secret"}}')
        self.fails("settings", "get", text="github.visibility")
        self.settings_file().write_text("[1]")
        self.fails("settings", "get", text="not a JSON object")

    def test_dataDir_gives_the_default_clone_destination_and_a_client_dir_wins(self):
        bare = self.make_bare()
        other = self.make_bare("acme", "gadgets")
        self.ok("settings", "set", "--key", "dataDir", "--value", str(self.tmp / "data"))
        out = self.ok("add", "--slug", "widgets", "--client", "acme", "--clone", str(bare))
        self.assertEqual(out["project"]["path"], str(self.tmp / "data" / "acme" / "widgets"))
        self.ok("client", "set", "--slug", "acme", "--data-dir", str(self.tmp / "acme-root"))
        out = self.ok("add", "--slug", "gadgets", "--client", "acme", "--clone", str(other))
        self.assertEqual(out["project"]["path"], str(self.tmp / "acme-root" / "acme" / "gadgets"))

    def test_a_tilde_in_dataDir_is_expanded_when_used(self):
        bare = self.make_bare()
        self.ok("settings", "set", "--key", "dataDir", "--value", "~/code")
        out = self.ok("add", "--slug", "widgets", "--client", "acme", "--clone", str(bare))
        self.assertEqual(out["project"]["path"], str(self.user / "code" / "acme" / "widgets"))

    def test_board_prefix_names_the_default_board(self):
        self.ok("settings", "set", "--key", "boardPrefix", "--value", "pm-")
        out = self.add("widgets", "acme")
        self.assertEqual(out["project"]["board"], "pm-widgets")

    def test_pm_profile_is_the_route_target_and_must_exist(self):
        self.ok("settings", "set", "--key", "pmProfile", "--value", "boss")
        repo = self.make_repo("w", remote="https://github.com/acme/w.git")
        self.fails("add", "--slug", "w", "--client", "acme", "--path", str(repo), "--discord-channel", CHANNEL,
                   text="profile boss not found")
        (self.home / "profiles" / "boss").mkdir()
        self.ok("add", "--slug", "w", "--client", "acme", "--path", str(repo), "--discord-channel", CHANNEL)
        routes = json.loads((self.home / "fake-config.json").read_text())["gateway.profile_routes"]
        self.assertEqual(routes[0]["profile"], "boss")

    def test_free_response_false_leaves_that_key_alone(self):
        self.ok("settings", "set", "--key", "discord.freeResponse", "--value", "false")
        out = self.add("w", "acme", None, "--discord-channel", CHANNEL)
        self.assertFalse(out["created"]["freeResponse"])
        self.assertNotIn("discord.free_response_channels", json.loads((self.home / "fake-config.json").read_text()))


class ClientCommands(Base):
    def clients(self):
        return json.loads(self.registry.read_text())["clients"]

    def test_add_list_set_remove(self):
        out = self.ok("client", "add", "--slug", "acme", "--name", "Acme Corp", "--github-owner", "acme-org",
                      "--discord-category", CAT_A, "--data-dir", "~/acme")
        self.assertEqual(out["client"], {"slug": "acme", "name": "Acme Corp", "githubOwner": "acme-org",
                                         "discordCategory": CAT_A, "dataDir": "~/acme", "projects": 0})
        self.ok("client", "add", "--slug", "globex")
        listed = self.ok("client", "list")["clients"]
        self.assertEqual([c["slug"] for c in listed], ["acme", "globex"])
        self.assertEqual(listed[1], {"slug": "globex", "name": "globex", "githubOwner": None,
                                     "discordCategory": None, "dataDir": None, "projects": 0})
        out = self.ok("client", "set", "--slug", "acme", "--name", "Acme Inc", "--github-owner", "none",
                      "--discord-category", "none", "--data-dir", "none")
        self.assertEqual(out["client"], {"slug": "acme", "name": "Acme Inc", "githubOwner": None,
                                         "discordCategory": None, "dataDir": None, "projects": 0})
        self.assertEqual(self.ok("client", "remove", "--slug", "globex"), {"removed": "globex"})
        self.assertEqual([c["slug"] for c in self.clients()], ["acme"])
        self.assertEqual(json.loads(self.registry.read_text())["version"], 1)

    def test_validation(self):
        self.ok("client", "add", "--slug", "acme")
        self.fails("client", "add", "--slug", "acme", text="already exists")
        self.fails("client", "add", "--slug", "Bad", text="client")
        self.fails("client", "add", "--slug", "x", "--name", "a" * 81, text="name")
        self.fails("client", "add", "--slug", "x", "--github-owner", "a b", text="github owner")
        self.fails("client", "add", "--slug", "x", "--discord-category", "12", text="discord channel")
        self.fails("client", "set", "--slug", "acme", text="nothing to change")
        self.fails("client", "set", "--slug", "ghost", "--name", "x", text="no client with slug 'ghost'")
        self.fails("client", "remove", "--slug", "ghost", text="no client with slug 'ghost'")
        self.assertEqual([c["slug"] for c in self.clients()], ["acme"])

    def test_remove_is_refused_while_a_project_names_the_client(self):
        self.add("widgets", "acme")
        self.fails("client", "remove", "--slug", "acme", text="still used by project 'widgets'")
        self.ok("remove", "--slug", "widgets")
        self.ok("client", "remove", "--slug", "acme")

    def test_a_project_with_an_unknown_client_creates_the_client_with_its_slug_as_name(self):
        self.add("widgets", "acme")
        self.assertEqual(self.clients(), [{"slug": "acme", "name": "acme", "githubOwner": None,
                                           "discordCategory": None, "dataDir": None}])
        self.ok("client", "set", "--slug", "acme", "--name", "Acme")
        self.add("gadgets", "acme")
        self.assertEqual(self.clients()[0]["name"], "Acme", "an existing client is kept")
        self.ok("set", "--slug", "gadgets", "--client", "globex")
        self.assertEqual([c["slug"] for c in self.clients()], ["acme", "globex"])

    def test_client_list_counts_projects(self):
        self.add("a", "acme")
        self.add("b", "acme")
        self.assertEqual(self.ok("client", "list")["clients"][0]["projects"], 2)

    def test_a_version_1_registry_without_clients_is_read_as_one_client_each_and_rewritten_on_write(self):
        self.registry.parent.mkdir(parents=True)
        old = {"version": 1, "futureTop": 1, "projects": [
            {"slug": "a", "client": "acme", "path": "/nope", "board": "if-a", "forge": None, "discordChannel": None,
             "notifyTarget": None, "addedAt": "2026-01-01T00:00:00Z"},
            {"slug": "b", "client": "globex", "path": "/nope2", "board": "if-b", "forge": None,
             "discordChannel": None, "notifyTarget": None, "addedAt": "2026-01-01T00:00:00Z"},
            {"slug": "c", "client": "acme", "path": "/nope3", "board": "if-c", "forge": None, "discordChannel": None,
             "notifyTarget": None, "addedAt": "2026-01-01T00:00:00Z"}]}
        self.registry.write_text(json.dumps(old))
        listed = self.ok("client", "list")["clients"]
        self.assertEqual([(c["slug"], c["name"], c["projects"]) for c in listed],
                         [("acme", "acme", 2), ("globex", "globex", 1)])
        self.assertEqual(json.loads(self.registry.read_text()), old, "reading does not rewrite the file")
        self.assertEqual(len(self.ok("list")["projects"]), 3)
        self.assertEqual(json.loads(self.registry.read_text()), old)
        self.ok("client", "set", "--slug", "acme", "--name", "Acme")
        data = json.loads(self.registry.read_text())
        self.assertEqual(data["version"], 1)
        self.assertEqual(data["futureTop"], 1)
        self.assertEqual(data["projects"], old["projects"])
        self.assertEqual(data["clients"], [
            {"slug": "acme", "name": "Acme", "githubOwner": None, "discordCategory": None, "dataDir": None},
            {"slug": "globex", "name": "globex", "githubOwner": None, "discordCategory": None, "dataDir": None}])

    def test_a_clients_key_that_is_not_a_list_of_objects_is_an_error(self):
        self.registry.parent.mkdir(parents=True)
        self.registry.write_text('{"version": 1, "projects": [], "clients": ["x"]}')
        self.fails("client", "list", text="'clients' must be a list of objects")


class GithubRepositories(Base):
    def setUp(self):
        super().setUp()
        self.source = self.make_repo("seed", files={"README.md": "x\n"})
        self.env.update(FAKE_GH_SOURCE=str(self.source), FAKE_GH_LOGIN="me", FAKE_GH_ORGS="acme-org,second-org")

    def gh_calls(self):
        return [json.loads(l) for l in self.gh_log.read_text().splitlines()] if self.gh_log.exists() else []

    def test_create_repo_creates_clones_and_registers(self):
        out = self.ok("add", "--slug", "widgets", "--client", "acme", "--create-repo", "acme-org/widgets",
                      "--visibility", "public", "--description", "Widgets for acme")
        dest = self.user / "src" / "acme" / "widgets"
        self.assertEqual(self.gh_calls(), [
            ["repo", "view", "acme-org/widgets"],
            ["repo", "create", "acme-org/widgets", "--public", "--add-readme", "--description", "Widgets for acme"],
            ["repo", "clone", "https://github.com/acme-org/widgets.git", str(dest)]])
        self.assertEqual(out["created"], self.created(board=True, clone=True, repo=True))
        self.assertEqual(out["project"]["forge"], {"type": "github", "owner": "acme-org", "repo": "widgets"})
        self.assertEqual(out["project"]["path"], str(dest))

    def test_defaults_visibility_private_and_no_description_flag(self):
        self.ok("add", "--slug", "widgets", "--client", "acme", "--create-repo", "acme-org/widgets")
        self.assertEqual(self.gh_calls()[1], ["repo", "create", "acme-org/widgets", "--private", "--add-readme"])

    def test_the_setting_gives_the_visibility(self):
        self.ok("settings", "set", "--key", "github.visibility", "--value", "internal")
        self.ok("add", "--slug", "widgets", "--client", "acme", "--create-repo", "acme-org/widgets")
        self.assertIn("--internal", self.gh_calls()[1])

    def test_owner_order_explicit_then_client_then_setting_then_first_org_then_login(self):
        counter = [0]

        def created_as(name):
            if self.gh_log.exists():
                self.gh_log.unlink()
            counter[0] += 1
            self.ok("add", "--slug", f"p{counter[0]}", "--client", "acme", "--create-repo", name)
            return next(c[2] for c in self.gh_calls() if c[:2] == ["repo", "create"])
        self.assertEqual(created_as("x1"), "acme-org/x1", "the first organisation")
        self.env["FAKE_GH_ORGS"] = ""
        self.assertEqual(created_as("x2"), "me/x2", "the login when there is no organisation")
        self.ok("settings", "set", "--key", "github.owner", "--value", "from-settings")
        self.assertEqual(created_as("x3"), "from-settings/x3")
        self.ok("client", "set", "--slug", "acme", "--github-owner", "from-client")
        self.assertEqual(created_as("x4"), "from-client/x4")
        self.assertEqual(created_as("explicit/x5"), "explicit/x5")

    def test_an_existing_repository_is_refused_and_nothing_is_created(self):
        self.env["FAKE_GH_EXISTS"] = "acme-org/widgets"
        err = self.fails("add", "--slug", "widgets", "--client", "acme", "--create-repo", "acme-org/widgets",
                         text="already exists")
        self.assertIn("--clone", err)
        self.assertEqual([c[:2] for c in self.gh_calls()], [["repo", "view"]])
        self.assertFalse(self.registry.exists())

    def test_exclusive_with_path_and_clone_and_option_pairing(self):
        repo = self.make_repo("r", remote="https://github.com/a/b.git")
        self.fails("add", "--slug", "w", "--client", "a", "--create-repo", "x", "--path", str(repo),
                   text="exactly one of --path and --clone")
        self.fails("add", "--slug", "w", "--client", "a", "--create-repo", "x", "--clone", "u",
                   text="exactly one of --path and --clone")
        self.fails("add", "--slug", "w", "--client", "a", "--path", str(repo), "--visibility", "public",
                   text="--create-repo")
        self.fails("add", "--slug", "w", "--client", "a", "--create-repo", "x", "--visibility", "secret",
                   text="visibility")
        self.fails("add", "--slug", "w", "--client", "a", "--create-repo", "bad name!", text="repository name")
        self.fails("add", "--slug", "w", "--client", "a", "--create-repo=-bad/x", text="repository owner")
        self.assertEqual(self.gh_calls(), [])

    def test_a_non_empty_destination_is_refused_before_the_repository_is_created(self):
        dest = self.user / "src" / "acme" / "widgets"
        dest.mkdir(parents=True)
        (dest / "f").write_text("x")
        self.fails("add", "--slug", "widgets", "--client", "acme", "--create-repo", "acme-org/widgets", text="not empty")
        self.assertEqual(self.gh_calls(), [])

    def test_without_gh(self):
        self.fails("add", "--slug", "w", "--client", "a", "--create-repo", "x/y",
                   env={"ISSUE_FLOW_GH_BIN": str(self.tmp / "no")}, text="gh is not installed")

    def test_a_failure_after_the_repository_was_created_names_it_and_a_clone_run_finishes(self):
        err = self.fails("add", "--slug", "widgets", "--client", "acme", "--create-repo", "acme-org/widgets",
                         env={"FAKE_GH_FAIL_ON": "repo clone"})
        self.assertIn("the GitHub repository acme-org/widgets was created", err)
        self.assertIn("--clone https://github.com/acme-org/widgets.git", err)
        self.assertFalse(self.registry.exists())
        out = self.ok("add", "--slug", "widgets", "--client", "acme", "--clone", "https://github.com/acme-org/widgets.git")
        self.assertEqual(out["created"], self.created(board=True, clone=True))
        self.assertEqual(len(self.entries()), 1)

    def test_create_failure_is_reported_and_nothing_is_registered(self):
        self.fails("add", "--slug", "widgets", "--client", "acme", "--create-repo", "acme-org/widgets",
                   env={"FAKE_GH_FAIL_ON": "repo create"}, text="failed")
        self.assertFalse(self.registry.exists())

    def test_dest_is_honoured(self):
        dest = self.tmp / "elsewhere"
        out = self.ok("add", "--slug", "widgets", "--client", "acme", "--create-repo", "acme-org/widgets",
                      "--dest", str(dest))
        self.assertEqual(out["project"]["path"], str(dest))

    def test_github_owners(self):
        self.assertEqual(self.ok("github", "owners"),
                         {"login": "me", "orgs": ["acme-org", "second-org"], "default": "acme-org"})
        self.ok("settings", "set", "--key", "github.owner", "--value", "fixed")
        self.assertEqual(self.ok("github", "owners")["default"], "fixed")
        self.env["FAKE_GH_ORGS"] = ""
        self.ok("settings", "set", "--key", "github.owner", "--value", "null")
        self.assertEqual(self.ok("github", "owners"), {"login": "me", "orgs": [], "default": "me"})
        self.fails("github", "owners", env={"ISSUE_FLOW_GH_BIN": str(self.tmp / "no")}, text="gh is not installed")
        self.fails("github", "owners", env={"FAKE_GH_FAIL": "1"}, text="failed")


class ProjectState(Base):
    def test_state_of_each_kind_of_clone(self):
        bare = self.add("bare", "acme")["project"]
        self.assertEqual(self.ok("show", "--slug", "bare")["project"]["state"],
                         {"exists": True, "configured": False, "spec": False, "specStatus": None, "planning": None, "openCards": 0})
        repo = Path(bare["path"])
        (repo / ".issue-flow.json").write_text("{}")
        (repo / "docs" / "specs").mkdir(parents=True)
        (repo / "docs" / "specs" / ".gitkeep").write_text("")
        self.assertFalse(self.ok("show", "--slug", "bare")["project"]["state"]["spec"], "a dot file is no spec")
        (repo / "docs" / "specs" / "feature").mkdir()
        (repo / "docs" / "specs" / "feature" / "spec.md").write_text("# s")
        self.fake_state(cards={"if-bare": [{"status": "ready"}, {"status": "done"}, {"status": "blocked"},
                                           {"status": "archived"}]})
        state = self.ok("show", "--slug", "bare")["project"]["state"]
        self.assertEqual(state, {"exists": True, "configured": True, "spec": True, "specStatus": None, "planning": None, "openCards": 2})
        (repo / "docs" / "specs" / "spec.md").write_text("---\ntitle: T\nstatus: draft\n---\n# T\n")
        self.assertEqual(self.ok("show", "--slug", "bare")["project"]["state"]["specStatus"], "draft")
        (repo / "docs" / "specs" / "spec.md").unlink()
        self.assertEqual(self.ok("list", "--cards")["projects"][0]["state"], state)

    def planning(self):
        """`state.planning` of the project `w`; show and list must agree."""
        shown = self.ok("show", "--slug", "w")["project"]["state"]
        self.assertEqual(self.ok("list", "--cards")["projects"][0]["state"], shown)
        return shown["planning"]

    def test_planning_of_a_valid_and_a_missing_file(self):
        repo = Path(self.add("w", "acme")["project"]["path"])
        self.assertIsNone(self.planning())
        script = [sys.executable, "-B", str(PLAN_STATE)]
        for args in (["set", "--stage", "interview", "--waiting-for", "answers", "--skill", "project-planner"],
                     ["ask", "--text", "A?"], ["ask", "--text", "B?"], ["ask", "--text", "C?"],
                     ["answer", "--id", "Q2", "--text", "b"]):
            subprocess.run(script + args, cwd=repo, check=True, capture_output=True)
        self.assertEqual(self.planning(), {"skill": "project-planner", "stage": "interview", "waitingFor": "answers", "openQuestions": 2})
        subprocess.run(script + ["set", "--stage", "approved", "--waiting-for", "nothing"], cwd=repo, check=True,
                       capture_output=True)
        self.assertEqual(self.planning(), {"skill": "project-planner", "stage": "approved", "waitingFor": None, "openQuestions": 2})

    def test_planning_of_an_invalid_file_is_null(self):
        from tests.test_plan_state import IMPOSSIBLE_TIME, INVALID, state
        entry = {"path": str(self.tmp)}
        file = self.tmp / "docs" / "specs" / "planning.json"
        file.parent.mkdir(parents=True)
        module = load_module()
        file.write_text(json.dumps(state(skill="project-inherit")))
        self.assertEqual(module.planning_state(entry), {"skill": "project-inherit", "stage": "review", "waitingFor": "approval", "openQuestions": 1})
        for text, problem in INVALID:
            with self.subTest(problem=problem):
                file.write_text(text)
                self.assertIsNone(module.planning_state(entry))
        file.write_bytes(b'{"a": "\xff"}')
        self.assertIsNone(module.planning_state(entry))
        file.unlink()
        (self.tmp / "target.json").write_text(json.dumps(state()))
        file.symlink_to(self.tmp / "target.json")
        self.assertIsNone(module.planning_state(entry), "a link is not followed")
        repo = Path(self.add("w", "acme")["project"]["path"])
        (repo / "docs" / "specs").mkdir(parents=True)
        for text in ("{", json.dumps(state(updatedAt=IMPOSSIBLE_TIME))):
            with self.subTest(text=text):
                (repo / "docs" / "specs" / "planning.json").write_text(text)
                self.assertIsNone(self.planning())

    def test_the_rule_for_a_valid_file_is_the_same_in_both_scripts(self):
        rules = [re.search(r"^def planning_problem\(.*?^    return None$", path.read_text(encoding="utf-8"),
                           re.M | re.S).group(0) for path in (SCRIPT, PLAN_STATE)]
        self.assertEqual(rules[0], rules[1])

    def test_list_without_cards_has_open_cards_null_and_a_missing_clone_is_all_false(self):
        entry = self.add("w", "acme")["project"]
        shutil.rmtree(entry["path"])
        self.assertEqual(self.ok("list")["projects"][0]["state"],
                         {"exists": False, "configured": False, "spec": False, "specStatus": None, "planning": None, "openCards": None})

    def test_an_unreadable_board_has_open_cards_null(self):
        self.add("w", "acme")
        boards = json.loads(self.state.read_text())["boards"]
        del boards["if-w"]
        self.fake_state(boards=boards)
        self.assertIsNone(self.ok("show", "--slug", "w")["project"]["state"]["openCards"])
        self.assertIsNone(self.ok("list", "--cards")["projects"][0]["state"]["openCards"])


class PmSession(Base):
    """pm-session (contract 11.8): the PM's conversation, read from a fake state.db of the PM profile."""

    CHAN = "123456789012345678"
    OTHER = "223456789012345678"

    def setUp(self):
        super().setUp()
        self.db = self.home / "profiles" / "if-pm" / "state.db"

    # The columns that say why a session ended and who made it. A database of the tests has them only on request.
    LINEAGE = ("end_reason", "model_config", "created_source")

    def make_db(self, rows, journal=None, lineage=()):
        import sqlite3
        con = sqlite3.connect(str(self.db))
        con.execute("CREATE TABLE sessions (id TEXT PRIMARY KEY, source TEXT, chat_id TEXT, cwd TEXT, "
                    "git_repo_root TEXT, title TEXT, parent_session_id TEXT, last_activity_at REAL, "
                    "started_at REAL, archived INTEGER, hidden INTEGER, profile_name TEXT)")
        for column in lineage:
            con.execute(f"ALTER TABLE sessions ADD COLUMN {column} TEXT")
        for r in rows:
            row = dict(source="discord", chat_id=None, cwd=None, git_repo_root=None, title=None, parent_session_id=None,
                       last_activity_at=1.0, started_at=1.0, archived=0, hidden=0, profile_name="if-pm")
            row.update(r)
            if isinstance(row.get("model_config"), dict):
                row["model_config"] = json.dumps(row["model_config"])
            columns = list(row)
            con.execute(f"INSERT INTO sessions ({', '.join(columns)}) VALUES ({', '.join(':' + c for c in columns)})", row)
        con.commit()
        con.close()

    # ---- continuations (contract 12.77). The rows have the values that Hermes 1.1.0 writes.

    def chat(self, sid, at, **more):
        return dict(id=sid, chat_id=self.CHAN, last_activity_at=at, title=f"title of {sid}", **more)

    def after_reset(self, sid, at, parent, **more):
        return self.chat(sid, at, parent_session_id=parent, model_config={"_reset_from": parent}, **more)

    def delegated(self, sid, at, parent, **more):
        return self.chat(sid, at, parent_session_id=parent, model_config={"_delegate_from": parent},
                         created_source="subagent", **more)

    def chosen(self, sid, at, source="discord"):
        return {"session": {"id": sid, "title": f"title of {sid}", "source": source,
                            "lastActivityAt": at, "profile": "if-pm"}}

    def lineage_db(self, *rows):
        self.db.unlink(missing_ok=True)
        self.make_db(list(rows), lineage=self.LINEAGE)

    def test_the_session_after_a_reset_is_chosen(self):
        self.project(self.CHAN)
        for reason in ("session_reset", "session_switch", "idle", "daily", "suspended", "resume_pending_expired"):
            with self.subTest(reason=reason):
                self.lineage_db(self.chat("s1", 100.0, end_reason=reason), self.after_reset("s2", 200.0, "s1"))
                self.assertEqual(self.session(), self.chosen("s2", 200.0))

    def test_the_last_session_after_two_resets_is_chosen(self):
        self.project(self.CHAN)
        self.lineage_db(self.chat("s1", 100.0, end_reason="session_reset"),
                        self.after_reset("s2", 200.0, "s1", end_reason="session_reset"),
                        self.after_reset("s3", 300.0, "s2"))
        self.assertEqual(self.session(), self.chosen("s3", 300.0))

    def test_the_session_that_a_compression_made_is_chosen(self):
        self.project(self.CHAN)
        self.lineage_db(self.chat("s1", 100.0, end_reason="compression"),
                        self.chat("s2", 200.0, parent_session_id="s1"))
        self.assertEqual(self.session(), self.chosen("s2", 200.0))
        # a compression copies model_config, so a chat that a reset made keeps the marker of the older session
        self.lineage_db(self.chat("s0", 50.0, end_reason="session_reset"),
                        self.after_reset("s1", 100.0, "s0", end_reason="compression"),
                        self.chat("s2", 200.0, parent_session_id="s1", model_config={"_reset_from": "s0"}))
        self.assertEqual(self.session(), self.chosen("s2", 200.0))

    def test_an_ended_session_is_not_chosen_while_its_continuation_is_there(self):
        self.project(self.CHAN)
        for reason in ("session_reset", "compression"):
            with self.subTest(reason=reason):
                self.lineage_db(self.chat("s1", 900.0, end_reason=reason),
                                self.chat("s2", 200.0, parent_session_id="s1"))
                self.assertEqual(self.session(), self.chosen("s2", 200.0))

    def test_a_hidden_session_between_two_others_does_not_bring_back_the_first(self):
        self.project(self.CHAN)
        self.lineage_db(self.chat("s1", 900.0, end_reason="session_reset"),
                        self.after_reset("s2", 200.0, "s1", end_reason="session_reset", hidden=1),
                        self.after_reset("s3", 300.0, "s2"))
        self.assertEqual(self.session(), self.chosen("s3", 300.0))

    def test_an_archived_or_hidden_continuation_leaves_the_ended_session_as_the_choice(self):
        self.project(self.CHAN)
        for flag in ("archived", "hidden"):
            with self.subTest(flag=flag):
                self.lineage_db(self.chat("s1", 100.0, end_reason="session_reset"),
                                self.after_reset("s2", 200.0, "s1", **{flag: 1}))
                self.assertEqual(self.session(), self.chosen("s1", 100.0))

    def test_a_delegated_run_is_never_chosen(self):
        self.project(self.CHAN)
        cases = {
            "the parent is in use": [self.chat("p", 100.0), self.delegated("kid", 900.0, "p")],
            "the parent ended by a reset": [self.chat("p", 100.0, end_reason="session_reset"),
                                            self.delegated("kid", 900.0, "p")],
            "the parent ended by a compression": [self.chat("p", 100.0, end_reason="compression"),
                                                  self.delegated("kid", 900.0, "p")],
            "only the marker says so": [self.chat("p", 100.0, end_reason="session_reset"),
                                        self.chat("kid", 900.0, parent_session_id="p",
                                                  model_config={"_delegate_from": "p"})],
            "only created_source says so": [self.chat("p", 100.0, end_reason="session_reset"),
                                            self.chat("kid", 900.0, parent_session_id="p", created_source="subagent")],
        }
        for name, rows in cases.items():
            with self.subTest(name):
                self.lineage_db(*rows)
                self.assertEqual(self.session(), self.chosen("p", 100.0))

    def test_the_compression_of_a_delegated_run_is_not_chosen(self):
        self.project(self.CHAN)
        self.lineage_db(self.chat("p", 100.0),
                        self.delegated("kid", 800.0, "p", end_reason="compression"),
                        self.chat("kid2", 900.0, parent_session_id="kid", model_config={"_delegate_from": "p"},
                                  created_source="subagent"))
        self.assertEqual(self.session(), self.chosen("p", 100.0))

    def test_a_chat_that_a_reset_made_is_chosen_even_with_a_stray_delegate_marker(self):
        self.project(self.CHAN)
        self.lineage_db(self.chat("s1", 100.0, end_reason="session_reset"),
                        self.chat("s2", 200.0, parent_session_id="s1",
                                  model_config={"_reset_from": "s1", "_delegate_from": "s1"}))
        self.assertEqual(self.session(), self.chosen("s2", 200.0))

    def test_a_child_that_does_not_continue_its_parent_is_left_out(self):
        self.project(self.CHAN)
        cases = {
            "a branch": ("branched", {"_branched_from": "p"}, {}),
            "a branch of a session that a reset ended later": ("session_reset", {"_branched_from": "p"}, {}),
            "a branch of a session that a compression ended later": ("compression", {"_branched_from": "p"}, {}),
            "a tool session": ("compression", None, {"source": "tool"}),
            "a parent that ended for another reason": ("agent_close", None, {}),
            "a parent that is open": (None, None, {}),
        }
        for name, (reason, config, more) in cases.items():
            with self.subTest(name):
                self.lineage_db(self.chat("p", 100.0, end_reason=reason),
                                self.chat("kid", 900.0, parent_session_id="p", model_config=config, **more))
                self.assertEqual(self.session(), self.chosen("p", 100.0))
        with self.subTest("a parent that is not in the database"):
            self.lineage_db(self.chat("p", 100.0), self.after_reset("kid", 900.0, "gone"))
            self.assertEqual(self.session(), self.chosen("p", 100.0))

    def test_a_thread_of_the_channel_is_not_chosen_for_the_channel(self):
        self.project(self.CHAN)
        self.lineage_db(self.chat("s1", 100.0, end_reason="session_reset"), self.after_reset("s2", 200.0, "s1"),
                        dict(id="thread", chat_id=self.OTHER, last_activity_at=900.0))
        self.assertEqual(self.session(), self.chosen("s2", 200.0))

    def test_a_continuation_is_chosen_by_the_folder_for_a_project_without_channel(self):
        path = self.project()["path"]
        for reason in ("session_reset", "compression"):
            with self.subTest(reason=reason):
                self.lineage_db(dict(id="s1", source="tui", cwd=path, title="title of s1", end_reason=reason,
                                     last_activity_at=900.0),
                                dict(id="s2", source="tui", cwd=path, title="title of s2", parent_session_id="s1",
                                     last_activity_at=200.0))
                self.assertEqual(self.session(), self.chosen("s2", 200.0, "tui"))

    # ---- /branch (contract 12.86). The rows have the values that Hermes 1.1.0 writes.

    def branch(self, sid, at, parent, **more):
        return self.chat(sid, at, parent_session_id=parent, model_config={"_branched_from": parent}, **more)

    def test_the_branch_in_the_channel_is_chosen(self):
        self.project(self.CHAN)
        self.lineage_db(self.chat("p", 900.0, end_reason="session_switch"), self.branch("b", 200.0, "p"))
        self.assertEqual(self.session(), self.chosen("b", 200.0))

    def test_the_branch_of_a_branch_is_chosen(self):
        self.project(self.CHAN)
        self.lineage_db(self.chat("p", 900.0, end_reason="session_switch"),
                        self.branch("b", 800.0, "p", end_reason="session_switch"),
                        self.branch("c", 200.0, "b"))
        self.assertEqual(self.session(), self.chosen("c", 200.0))

    def test_a_branch_in_a_new_thread_is_not_chosen_for_the_channel(self):
        self.project(self.CHAN)
        # Hermes gives the thread a chat of its own and ends it at once, then points the thread at the branch.
        self.lineage_db(self.chat("p", 100.0),
                        dict(id="empty", chat_id=self.OTHER, last_activity_at=800.0, end_reason="session_switch"),
                        dict(self.branch("b", 900.0, "p"), chat_id=self.OTHER))
        self.assertEqual(self.session(), self.chosen("p", 100.0))
        # The chat of the channel leaves "p" later. The branch still belongs to the thread.
        self.lineage_db(self.chat("p", 100.0, end_reason="session_switch"),
                        dict(self.branch("b", 900.0, "p"), chat_id=self.OTHER))
        self.assertEqual(self.session(), self.chosen("p", 100.0))

    def test_a_branch_whose_parent_goes_on_is_not_chosen(self):
        self.project(self.CHAN)
        self.lineage_db(self.chat("p", 100.0), self.branch("b", 900.0, "p"))
        self.assertEqual(self.session(), self.chosen("p", 100.0))

    def test_the_way_back_opens_the_older_session_again(self):
        self.project(self.CHAN)
        self.lineage_db(self.chat("p", 900.0, end_reason="session_switch"), self.branch("b", 200.0, "p"))
        self.assertEqual(self.session(), self.chosen("b", 200.0))
        # /resume reopens the older session and ends the branch with session_switch.
        self.lineage_db(self.chat("p", 900.0), self.branch("b", 200.0, "p", end_reason="session_switch"))
        self.assertEqual(self.session(), self.chosen("p", 900.0))

    def test_the_branch_is_chosen_by_the_folder_for_a_project_without_channel(self):
        path = self.project()["path"]
        self.lineage_db(self.chat("p", 900.0, cwd=path, end_reason="session_switch"),
                        self.branch("b", 200.0, "p", cwd=path))
        self.assertEqual(self.session(), self.chosen("b", 200.0))

    def test_the_way_back_opens_the_older_session_again_for_a_project_without_channel(self):
        path = self.project()["path"]
        self.lineage_db(self.chat("p", 900.0, cwd=path, end_reason="session_switch"),
                        self.branch("b", 200.0, "p", cwd=path))
        self.assertEqual(self.session(), self.chosen("b", 200.0))
        self.lineage_db(self.chat("p", 900.0, cwd=path),
                        self.branch("b", 200.0, "p", cwd=path, end_reason="session_switch"))
        self.assertEqual(self.session(), self.chosen("p", 900.0))

    def test_a_model_config_that_is_not_json_does_not_stop_the_choice(self):
        self.project(self.CHAN)
        self.lineage_db(self.chat("p", 100.0, end_reason="session_reset"),
                        self.chat("kid", 900.0, parent_session_id="p", model_config="{not json"))
        self.assertEqual(self.session(), self.chosen("kid", 900.0))

    def test_a_database_without_the_columns_leaves_out_every_session_with_a_parent(self):
        self.project(self.CHAN)
        rows = [self.chat("s1", 100.0), self.chat("s2", 200.0, parent_session_id="s1")]
        for missing in self.LINEAGE:
            with self.subTest(missing=missing):
                self.db.unlink(missing_ok=True)
                kept = [c for c in self.LINEAGE if c != missing]
                self.make_db([dict(r, **({"end_reason": "session_reset"} if "end_reason" in kept else {}))
                              for r in rows], lineage=kept)
                self.assertEqual(self.session(), self.chosen("s1", 100.0))
        with self.subTest("none of them"):
            self.db.unlink()
            self.make_db(rows)
            self.assertEqual(self.session(), self.chosen("s1", 100.0))

    def project(self, channel=None, slug="widgets"):
        entry = self.add(slug)["project"]
        if channel:
            data = json.loads(self.registry.read_text())
            data["projects"][0]["discordChannel"] = channel
            self.registry.write_text(json.dumps(data))
        return entry

    def session(self, slug="widgets"):
        return self.ok("pm-session", "--slug", slug)

    def test_discord_session_of_the_channel_with_the_latest_activity(self):
        self.project(self.CHAN)
        self.make_db([
            dict(id="20261202_100000_aaaaaaaa", chat_id=self.CHAN, last_activity_at=100.5, title="old"),
            dict(id="20261202_133109_2420660f", chat_id=self.CHAN, last_activity_at=300.25, title="Planning widgets"),
            dict(id="20261202_120000_bbbbbbbb", chat_id=self.OTHER, last_activity_at=900.0, title="other channel"),
            dict(id="20261202_110000_cccccccc", source="cli", chat_id=self.CHAN, last_activity_at=999.0),
        ])
        self.assertEqual(self.session(), {"session": {
            "id": "20261202_133109_2420660f", "title": "Planning widgets", "source": "discord",
            "lastActivityAt": 300.25, "profile": "if-pm"}})

    def test_the_profile_is_the_pm_profile_of_the_settings(self):
        self.project(self.CHAN)
        (self.home / "profiles" / "boss").mkdir()
        self.ok("settings", "set", "--key", "pmProfile", "--value", "boss")
        self.db = self.home / "profiles" / "boss" / "state.db"
        self.make_db([dict(id="s1", chat_id=self.CHAN)])
        self.assertEqual(self.session()["session"]["profile"], "boss")

    def test_folder_choice_for_a_project_without_channel(self):
        entry = self.project()
        path = entry["path"]
        self.make_db([
            dict(id="by-cwd", source="cli", cwd=path, last_activity_at=10.0),
            dict(id="by-root", source="tui", cwd=path + "/src", git_repo_root=path, last_activity_at=20.0),
            dict(id="elsewhere", source="cli", cwd=path + "-other", git_repo_root="/x", last_activity_at=99.0),
            dict(id="discord-here", chat_id=self.CHAN, last_activity_at=98.0),     # a channel the project is not bound to
        ])
        self.assertEqual(self.session()["session"]["id"], "by-root")
        self.assertEqual(self.session()["session"]["source"], "tui")

    def test_a_channel_without_a_discord_session_falls_back_to_the_folder(self):
        entry = self.project(self.CHAN)
        self.make_db([dict(id="by-cwd", source="cli", cwd=entry["path"] + "/", last_activity_at=10.0),
                      dict(id="no-match", chat_id=self.OTHER, last_activity_at=50.0)])
        self.assertEqual(self.session()["session"]["id"], "by-cwd")

    def test_discord_wins_over_a_later_folder_session(self):
        entry = self.project(self.CHAN)
        self.make_db([dict(id="discord", chat_id=self.CHAN, last_activity_at=1.0),
                      dict(id="cli", source="cli", cwd=entry["path"], last_activity_at=500.0)])
        self.assertEqual(self.session()["session"]["id"], "discord")

    def test_archived_hidden_and_child_sessions_are_never_chosen(self):
        self.project(self.CHAN)
        self.make_db([
            dict(id="archived", chat_id=self.CHAN, last_activity_at=900.0, archived=1),
            dict(id="hidden", chat_id=self.CHAN, last_activity_at=800.0, hidden=1),
            dict(id="child", chat_id=self.CHAN, last_activity_at=700.0, parent_session_id="parent"),
            dict(id="plain", chat_id=self.CHAN, last_activity_at=5.0, archived=None, hidden=None),
        ])
        self.assertEqual(self.session()["session"]["id"], "plain")

    def test_only_unusable_sessions_gives_null(self):
        self.project(self.CHAN)
        self.make_db([dict(id="archived", chat_id=self.CHAN, archived=1), dict(id="child", chat_id=self.CHAN, parent_session_id="p")])
        self.assertEqual(self.session(), {"session": None})

    def test_a_project_without_channel_and_without_a_folder_session_is_null(self):
        self.project()
        self.make_db([dict(id="d", chat_id=self.CHAN)])
        self.assertEqual(self.session(), {"session": None})

    def test_no_database_is_null_not_an_error(self):
        self.project(self.CHAN)
        self.assertFalse(self.db.exists())
        self.assertEqual(self.session(), {"session": None})
        self.assertFalse(self.db.exists(), "a missing database is not created")
        (self.home / "profiles" / "if-pm").rmdir()
        self.assertEqual(self.session(), {"session": None})

    def test_no_table_is_null_not_an_error(self):
        import sqlite3
        self.project(self.CHAN)
        con = sqlite3.connect(str(self.db))
        con.execute("CREATE TABLE other (x)")
        con.commit()
        con.close()
        self.assertEqual(self.session(), {"session": None})

    def test_an_unreadable_file_is_null_with_a_warning(self):
        self.project(self.CHAN)
        self.db.write_bytes(b"this is not a database" * 100)
        out = self.session()
        self.assertIsNone(out["session"])
        self.assertIn("cannot be read", out["warning"])

    def test_unknown_project_is_an_error(self):
        self.fails("pm-session", "--slug", "nope", text="no project with slug")

    def test_a_locked_database_is_null_with_a_warning_within_the_limit(self):
        import sqlite3
        self.project(self.CHAN)
        self.make_db([dict(id="s1", chat_id=self.CHAN)])
        holder = sqlite3.connect(str(self.db), isolation_level=None)
        holder.execute("BEGIN EXCLUSIVE")
        try:
            start = time.monotonic()
            out = self.session()
            took = time.monotonic() - start
        finally:
            holder.execute("ROLLBACK")
            holder.close()
        self.assertIsNone(out["session"])
        self.assertIn("busy", out["warning"])
        self.assertGreaterEqual(took, 1.5, "a busy database is retried")
        self.assertLess(took, 4.5, "and given up within the limit (2 s plus the start of the interpreter)")
        self.assertEqual(self.session()["session"]["id"], "s1", "readable again once the lock is gone")

    def test_a_reader_does_not_take_a_lock_that_blocks_a_writer(self):
        import sqlite3
        self.project(self.CHAN)
        self.make_db([dict(id="s1", chat_id=self.CHAN)])
        self.session()
        writer = sqlite3.connect(str(self.db), timeout=0.2)
        writer.execute("UPDATE sessions SET title = 'written after' WHERE id = 's1'")
        writer.commit()
        writer.close()

    def test_the_database_is_not_touched(self):
        self.project(self.CHAN)
        self.make_db([dict(id="s1", chat_id=self.CHAN, last_activity_at=2.0), dict(id="s2", chat_id=self.CHAN, last_activity_at=3.0)])
        folder = self.db.parent
        before = (self.db.read_bytes(), sorted(p.name for p in folder.iterdir()), self.db.stat().st_mtime_ns)
        for _ in range(3):
            self.assertEqual(self.session()["session"]["id"], "s2")
        after = (self.db.read_bytes(), sorted(p.name for p in folder.iterdir()), self.db.stat().st_mtime_ns)
        self.assertEqual(before, after, "same bytes, same files next to it, same modification time")

    def test_a_wal_database_is_read_without_changing_the_main_file(self):
        import sqlite3
        self.project(self.CHAN)
        self.make_db([dict(id="s1", chat_id=self.CHAN)])
        con = sqlite3.connect(str(self.db))
        con.execute("PRAGMA journal_mode=WAL")
        con.execute("UPDATE sessions SET title = 'in the wal' WHERE id = 's1'")
        con.commit()                         # the connection stays open: -wal and -shm exist, as under a running gateway
        try:
            before = self.db.read_bytes()
            out = self.session()
            self.assertEqual(out["session"]["title"], "in the wal", out)
            self.assertEqual(self.db.read_bytes(), before)
        finally:
            con.close()


class FileChats(OwnerBase):
    """Contract 12.83: the chats of a project's channel are filed under its Hermes project."""

    THREAD = "323456789012345678"
    DM = "423456789012345678"
    NO_PROJECT = "the Hermes project of widgets was not found in the profile if-pm; its chats are not filed"
    NO_PLUGIN = "the plugin issue-flow-channels is not enabled in the profile if-pm"
    NO_GATEWAY = "the gateway of this machine does not run; start it and run discord file-chats again"

    def setUp(self):
        super().setUp()
        self.ok("settings", "set", "--key", "discord.guildId", "--value", "3" * 18)
        self.pm = self.home / "profiles" / "if-pm"
        self.repo = self.make_repo("w", remote="https://github.com/acme/widgets.git")

    # -- helpers --
    def bound(self, **change):
        """A project with its channel, added before there was a key `hermesProject`."""
        self.add("widgets", "acme", self.repo, "--discord-channel", CHANNEL)
        data = json.loads(self.registry.read_text())
        entry = data["projects"][0]
        del entry["hermesProject"]
        entry.update(change)
        self.registry.write_text(json.dumps(data))
        self.log.unlink()
        return entry

    def make_db(self, *rows):
        con = sqlite3.connect(str(self.pm / "state.db"))
        con.execute("CREATE TABLE sessions (id TEXT PRIMARY KEY, source TEXT, chat_id TEXT, chat_type TEXT, origin_json TEXT, "
                    "title TEXT, started_at REAL, archived INTEGER, hidden INTEGER, parent_session_id TEXT, project_id TEXT, "
                    "ended_at REAL)")
        for number, row in enumerate(rows):
            row = {**dict(source="discord", chat_id=CHANNEL, chat_type="group", origin_json=None, title="SECRET TITLE",
                          started_at=number, archived=0, hidden=0, parent_session_id=None, project_id=None, ended_at=None),
                   **row}
            con.execute("INSERT INTO sessions VALUES (:id,:source,:chat_id,:chat_type,:origin_json,:title,:started_at,"
                        ":archived,:hidden,:parent_session_id,:project_id,:ended_at)", row)
        con.commit()
        con.close()

    def thread(self, chat, parent=CHANNEL, **row):
        return dict(id=chat, chat_id=self.THREAD, chat_type="thread",
                    origin_json=json.dumps({"platform": "discord", "chat_id": self.THREAD, "parent_chat_id": parent}), **row)

    def projects(self):
        con = sqlite3.connect(str(self.pm / "state.db"))
        try:
            return dict(con.execute("SELECT id, project_id FROM sessions ORDER BY started_at"))
        finally:
            con.close()

    def filing(self):
        """Each call that files a chat: (chat, project). Each one has the home of the PM profile."""
        lines = [json.loads(line) for line in self.log.read_text().splitlines()] if self.log.exists() else []
        calls = [line for line in lines if line["argv"][0] == "issue-flow-file-chat"]
        self.assertEqual({str(self.pm)} if calls else set(), {line["home"] for line in calls})
        return [tuple(line["argv"][1:]) for line in calls]

    def out(self, message, **count):
        return {"slug": "widgets", "hermesProject": "p_fake", "filed": 0, "already": 0, "elsewhere": 0, "failed": 0,
                **count, "message": message}

    def file(self):
        return self.ok("discord", "file-chats", "--slug", "widgets")

    def part(self, error, out):
        """The command did a part: the output is on stdout, the error on stderr, and the exit code is 1."""
        r = self.cli("discord", "file-chats", "--slug", "widgets")
        self.assertEqual((1, f"projects.py: {error}\n"), (r.returncode, r.stderr))
        self.assertEqual(out, json.loads(r.stdout))
        self.assertNotIn("SECRET", r.stdout + r.stderr)

    def stopped(self, error, **env):
        before = (self.registry.read_bytes(), self.projects() if (self.pm / "state.db").exists() else None)
        r = self.cli("discord", "file-chats", "--slug", "widgets", env=env)
        self.assertEqual((1, "", f"projects.py: {error}\n"), (r.returncode, r.stdout, r.stderr))
        self.assertEqual(before, (self.registry.read_bytes(), self.projects() if (self.pm / "state.db").exists() else None))
        self.assertEqual([], self.filing())
        # Nothing that changes something was called: these three only read.
        reads = (["project", "show", "widgets"], ["plugins", "list", "--json", "--user"], ["gateway", "tickets", "--serve"])
        self.assertEqual([], [call for call in self.calls() if call not in reads])

    # -- discord file-chats --
    def test_files_the_chats_of_the_channel_and_of_its_threads(self):
        entry = self.bound()
        self.make_db(dict(id="a"), self.thread("b"), dict(id="c", parent_session_id="a"))
        self.assertEqual(self.out("3 chats were filed under the project widgets.", filed=3), self.file())
        self.assertEqual([("a", "p_fake"), ("b", "p_fake"), ("c", "p_fake")], self.filing())
        self.assertEqual({"a": "p_fake", "b": "p_fake", "c": "p_fake"}, self.projects())
        self.assertEqual([{**entry, "hermesProject": "p_fake"}], self.entries())

    def test_one_chat(self):
        self.bound()
        self.make_db(dict(id="a"))
        self.assertEqual(self.out("1 chat was filed under the project widgets.", filed=1), self.file())

    def test_a_second_run_changes_nothing(self):
        self.bound()
        self.make_db(dict(id="a"), self.thread("b"))
        self.file()
        self.log.unlink()
        before = (self.registry.read_bytes(), (self.pm / "state.db").read_bytes())
        self.assertEqual(self.out("Each chat of widgets is filed already.", already=2), self.file())
        self.assertEqual(before, (self.registry.read_bytes(), (self.pm / "state.db").read_bytes()))
        # The stored id is used, so only the two looks before a change are left.
        self.assertEqual([["plugins", "list", "--json", "--user"], ["gateway", "tickets", "--serve"]], self.calls())

    def test_no_chat(self):
        self.bound()
        none = self.out("widgets has no chat in its Discord channel yet.")
        self.assertEqual(none, self.file())
        self.assertFalse((self.pm / "state.db").exists())
        sqlite3.connect(str(self.pm / "state.db")).close()
        self.assertEqual(none, self.file(), "a database without the table")
        self.make_db(dict(id="x", chat_id=CHANNEL2))
        self.assertEqual(none, self.file())

    def test_a_chat_in_another_project_stays(self):
        self.bound()
        self.make_db(dict(id="a", project_id="p_other"), dict(id="b"), dict(id="c", project_id="p_fake"))
        self.assertEqual(self.out("1 chat was filed under the project widgets.", filed=1, already=1, elsewhere=1), self.file())
        self.assertEqual({"a": "p_other", "b": "p_fake", "c": "p_fake"}, self.projects())
        self.assertEqual([("b", "p_fake")], self.filing())

    def test_a_chat_that_a_person_took_out_of_each_project_stays(self):
        self.bound()
        self.make_db(dict(id="a", project_id=""))
        self.assertEqual(self.out("Each chat of widgets is filed already.", elsewhere=1), self.file())
        self.assertEqual(({"a": ""}, []), (self.projects(), self.filing()))

    def test_a_chat_that_somebody_files_in_the_meantime_stays(self):
        self.bound()
        self.make_db(dict(id="a"), dict(id="b"))
        self.fake_state(chats={"a": ["p_other"]})
        self.assertEqual(self.out("1 chat was filed under the project widgets.", filed=1, elsewhere=1), self.file())

    def test_a_failure_in_the_middle_does_not_stop_the_others(self):
        self.bound()
        self.make_db(dict(id="a"), dict(id="b"), dict(id="c"))
        self.fake_state(chats={"b": "invalid_project"})
        self.part("1 chat was not filed: invalid_project.",
                  self.out("2 chats were filed under the project widgets. 1 chat was not filed: invalid_project.",
                           filed=2, failed=1))
        self.assertEqual({"a": "p_fake", "b": None, "c": "p_fake"}, self.projects())

    def test_the_reason_is_the_one_of_the_first_failure(self):
        self.bound()
        self.make_db(dict(id="a"), dict(id="b"))
        self.fake_state(chats={"a": None, "b": "not_found"})
        self.part("2 chats were not filed: hermes ended with code 3.",
                  self.out("0 chats were filed under the project widgets. 2 chats were not filed: hermes ended with code 3.",
                           failed=2))

    def test_only_the_chats_of_the_channel_are_filed(self):
        self.bound()
        self.make_db(dict(id="other-channel", chat_id=CHANNEL2), self.thread("other-thread", parent=CHANNEL2),
                     dict(id="other-platform", source="telegram"), dict(id="cli", source="cli", chat_id=None),
                     dict(id="direct", chat_id=self.DM, chat_type="dm", origin_json='{"chat_id": "%s"}' % self.DM),
                     dict(id="broken", chat_id=self.THREAD, origin_json="{"), dict(id="list", chat_id=None, origin_json="[1]"),
                     dict(id="app", source="desktop", chat_id=None),
                     dict(id="direct-other", chat_id="523456789012345678", chat_type="dm"),
                     dict(id="archived", archived=1), dict(id="hidden", hidden=1),
                     self.thread("archived-thread", archived=1), self.thread("hidden-thread", hidden=1),
                     dict(id="ended", ended_at=9.0))
        filed = ["archived", "hidden", "archived-thread", "hidden-thread", "ended"]
        self.assertEqual(self.out("5 chats were filed under the project widgets.", filed=5), self.file())
        self.assertEqual([(chat, "p_fake") for chat in filed], self.filing())
        self.assertEqual(filed, [chat for chat, project in self.projects().items() if project])

    def test_the_database_is_only_read(self):
        self.bound()
        self.make_db(dict(id="a"), dict(id="b", project_id="p_fake"))
        self.fake_state(chats={"a": "not_found"})
        db = self.pm / "state.db"
        before = (db.read_bytes(), db.stat().st_mtime_ns, sorted(p.name for p in self.pm.iterdir()))
        self.assertEqual(1, self.cli("discord", "file-chats", "--slug", "widgets").returncode)
        self.assertEqual(before, (db.read_bytes(), db.stat().st_mtime_ns, sorted(p.name for p in self.pm.iterdir())))
        module = load_module()
        opened, connect = [], sqlite3.connect
        with mock.patch.object(module.sqlite3, "connect", lambda *a, **k: opened.append((a, k)) or connect(*a, **k)):
            self.assertEqual([("a", None), ("b", "p_fake")], module.channel_chats(self.home, {"pmProfile": "if-pm"}, CHANNEL))
        self.assertEqual([((f"file:{db}?mode=ro",), {"uri": True, "timeout": 2.0})], opened)

    # -- what stops it --
    def test_a_project_of_another_machine(self):
        self.bound(owner="thebeast")
        self.stopped("project 'widgets' is owned by machine 'thebeast'; change it on that machine")
        self.assertEqual([], self.calls())

    def test_a_project_without_a_channel(self):
        self.bound(discordChannel=None)
        self.stopped("widgets has no Discord channel")
        self.assertEqual([], self.calls())

    def test_a_project_without_a_hermes_project(self):
        self.bound()
        self.make_db(dict(id="a"))
        self.fake_state(projects={})
        self.stopped(self.NO_PROJECT)
        self.fake_state(projects={str(self.pm): {"widgets": {"primary": "/elsewhere", "board": None}}})
        self.stopped(self.NO_PROJECT)

    def test_a_gateway_that_does_not_run(self):
        self.bound()
        self.make_db(dict(id="a"))
        self.stopped(self.NO_GATEWAY, FAKE_TICKET_MODE="noserver")

    def test_a_plugin_that_is_not_there_or_not_enabled(self):
        self.bound()
        self.make_db(dict(id="a"))
        for status in (None, "disabled", "not enabled", "invalid manifest"):
            with self.subTest(status=status):
                self.fake_state(channelsPlugin=status)
                self.stopped(self.NO_PLUGIN)
                self.stopped(self.NO_PLUGIN, FAKE_TICKET_MODE="noserver")

    def test_a_database_that_cannot_be_read(self):
        self.bound(hermesProject="p_fake")
        (self.pm / "state.db").write_bytes(b"this is not a database" * 100)
        r = self.cli("discord", "file-chats", "--slug", "widgets")
        self.assertEqual((1, "", "projects.py: state.db of the profile if-pm cannot be read: file is not a database\n"),
                         (r.returncode, r.stdout, r.stderr))

    # -- add and set --
    GATEWAY = GATEWAY

    def add_bound(self, **env):
        self.refuse_routes()
        return self.ok("add", "--slug", "widgets", "--client", "acme", "--path", str(self.repo), "--discord-channel", CHANNEL,
                       env=env)

    def added(self, out, *warnings, **change):
        """The whole output of `add` with a channel, and the stored entry."""
        entry = {"slug": "widgets", "client": "acme", "path": str(self.repo), "board": "if-widgets",
                 "forge": {"type": "github", "owner": "acme", "repo": "widgets"}, "discordChannel": CHANNEL,
                 "notifyTarget": f"discord:{CHANNEL}", "addedAt": out["project"]["addedAt"], "owner": "local", **change}
        made = self.created(board=True, channelPrompt=True, route=True, freeResponse=True,
                            hermesProject="hermesProject" in change)
        # This class has no token, so each binding also says that the channel was not described (12.84).
        self.assertEqual({"project": entry, "created": made, "gateway": self.GATEWAY,
                          "warnings": [*warnings, NO_TOKEN],
                          "handedOver": self.handed_over("waits for a restart of the gateway", channel=CHANNEL)}, out)
        self.assertEqual([entry], self.entries())

    EARLIER = ("{} chats were in the channel of widgets before. They are not filed. When they belong to widgets, run: "
               "projects.py discord file-chats --slug widgets")
    EARLIER_ONE = ("1 chat was in the channel of widgets before. It is not filed. When they belong to widgets, run: "
                   "projects.py discord file-chats --slug widgets")

    def test_add_names_the_chats_that_are_there_and_files_none(self):
        """Contract 12.88: the channel can have belonged to another project."""
        self.make_db(dict(id="a"), self.thread("b"), dict(id="c", project_id="p_other"), dict(id="d", project_id=""),
                     dict(id="e", chat_id=CHANNEL2))
        before = self.projects()
        self.added(self.add_bound(), self.EARLIER.format(2), hermesProject="p_fake")
        self.assertEqual((before, []), (self.projects(), self.filing()))
        # The warning names the command that files them.
        self.assertEqual(self.out("2 chats were filed under the project widgets.", filed=2, elsewhere=2), self.file())

    def test_add_names_one_chat(self):
        self.make_db(dict(id="a"))
        self.added(self.add_bound(), self.EARLIER_ONE, hermesProject="p_fake")
        self.assertEqual([], self.filing())

    def test_add_says_nothing_without_a_chat_that_has_no_project(self):
        self.make_db(dict(id="a", project_id="p_other"))
        self.added(self.add_bound(), hermesProject="p_fake")

    def test_add_warns_and_succeeds(self):
        self.make_db(dict(id="a"))
        self.fake_state(channelsPlugin=None)
        self.added(self.add_bound(), self.NO_PLUGIN, self.EARLIER_ONE, hermesProject="p_fake")
        self.assertEqual([], self.filing())

    def test_add_needs_no_gateway(self):
        self.added(self.add_bound(FAKE_TICKET_MODE="noserver"), hermesProject="p_fake")

    def test_add_warns_without_a_hermes_project(self):
        self.make_db(dict(id="a"))
        self.fake_state(fail=["project create"])
        self.added(self.add_bound(), "no Hermes project was made: boom", self.NO_PROJECT, self.EARLIER_ONE)
        self.assertEqual([], self.filing())

    def test_add_warns_when_the_database_cannot_be_read(self):
        (self.pm / "state.db").write_bytes(b"this is not a database" * 100)
        self.added(self.add_bound(), "state.db of the profile if-pm cannot be read: file is not a database",
                   hermesProject="p_fake")

    def test_add_without_a_channel_files_nothing(self):
        out = self.add("widgets", "acme", self.repo)
        self.assertEqual(("p_fake", None), (out["project"]["hermesProject"], out.get("warnings")))
        self.assertEqual([], [c for c in self.calls() if c[0] in ("plugins", "gateway", "issue-flow-file-chat")])

    def test_set_files_the_chats_of_its_own_channel_and_names_those_of_another_one(self):
        entry = self.bound()
        self.refuse_routes()
        self.make_db(dict(id="a"), dict(id="b", chat_id=CHANNEL2), dict(id="c", chat_id=CHANNEL2))
        new = {**entry, "hermesProject": "p_fake"}
        # The same channel again asks, too, and this gateway refuses (contract 12.199).
        self.assertEqual({"project": new, "gateway": self.GATEWAY, "warnings": [NO_TOKEN]},
                         self.ok("set", "--slug", "widgets", "--discord-channel", CHANNEL))
        filed = {"a": "p_fake", "b": None, "c": None}
        self.assertEqual(([new], filed), (self.entries(), self.projects()))
        new.update(discordChannel=CHANNEL2, notifyTarget=f"discord:{CHANNEL2}")
        self.assertEqual({"project": new, "gateway": self.GATEWAY, "warnings": [self.EARLIER.format(2), NO_TOKEN]},
                         self.ok("set", "--slug", "widgets", "--discord-channel", CHANNEL2))
        self.assertEqual(([new], filed), (self.entries(), self.projects()))
        self.assertEqual({"project": new, "gateway": self.GATEWAY, "warnings": [NO_TOKEN]},
                         self.ok("set", "--slug", "widgets", "--discord-channel", CHANNEL2))
        self.assertEqual({"a": "p_fake", "b": "p_fake", "c": "p_fake"}, self.projects())
        # One chat, and none.
        self.make_other_chat()
        out = self.ok("set", "--slug", "widgets", "--discord-channel", self.DM)
        self.assertEqual([self.EARLIER_ONE, NO_TOKEN], out["warnings"])
        self.assertEqual([NO_TOKEN], self.ok("set", "--slug", "widgets", "--discord-channel", CHANNEL)["warnings"])

    def make_other_chat(self):
        with contextlib.closing(sqlite3.connect(str(self.pm / "state.db"))) as con, con:
            con.execute("INSERT INTO sessions (id, source, chat_id, started_at) VALUES ('z', 'discord', ?, 9)", (self.DM,))

    def test_set_warns_and_succeeds(self):
        entry = self.bound()
        self.make_db(dict(id="a"))
        args = ("set", "--slug", "widgets", "--discord-channel", CHANNEL)
        projects = json.loads(self.state.read_text())["projects"]
        self.fake_state(projects={})
        self.assertEqual({"project": entry, "warnings": [self.NO_PROJECT, NO_TOKEN]}, self.ok(*args))
        self.assertEqual([entry], self.entries())
        self.fake_state(projects=projects, channelsPlugin="not enabled")
        new = {**entry, "hermesProject": "p_fake"}
        self.assertEqual({"project": new, "warnings": [self.NO_PLUGIN, NO_TOKEN]}, self.ok(*args))
        self.assertEqual([new], self.entries())
        self.fake_state(channelsPlugin="enabled", chats={"a": "not_found"})
        self.assertEqual({"project": new, "warnings": [self.NO_GATEWAY, NO_TOKEN]}, self.ok(*args, env={"FAKE_TICKET_MODE": "noserver"}))
        self.assertEqual({"project": new, "warnings": ["1 chat was not filed: not_found.", NO_TOKEN]}, self.ok(*args))

    def test_set_none_and_remove_leave_the_chats(self):
        entry = self.bound(hermesProject="p_fake")
        self.make_db(dict(id="a"), dict(id="b", project_id="p_fake"))
        new = {**entry, "discordChannel": None, "notifyTarget": None}
        self.assertEqual({"project": new}, self.ok("set", "--slug", "widgets", "--discord-channel", "none"))
        self.ok("set", "--slug", "widgets", "--client", "globex")
        self.ok("remove", "--slug", "widgets")
        self.assertEqual({"a": None, "b": "p_fake"}, self.projects())
        # Only `set --discord-channel none` removes a route. So one question to the gateway is the only other call.
        self.assertEqual([USE_ROUTES], [c for c in self.calls() if c[0] != "config"])
        self.assertEqual({"config"}, {c[0] for c in self.calls() if c != USE_ROUTES})

    def test_an_entry_without_the_key_works_as_before(self):
        entry = self.bound()
        self.assertEqual({**entry, "key": key_of("github", "github.com", "acme", "widgets", "if-widgets")},
                         {k: v for k, v in self.ok("list")["projects"][0].items() if k != "state"})
        self.assertEqual(entry, {k: v for k, v in self.ok("show", "--slug", "widgets")["project"].items()
                                 if k not in ("state", "cards", "exists")})
        self.assertEqual({"session": None}, self.ok("pm-session", "--slug", "widgets"))
        self.assertEqual({"project": {**entry, "notifyTarget": "x:1"}},
                         self.ok("set", "--slug", "widgets", "--notify-target", "x:1"))
        self.assertEqual("thebeast", self.ok("set", "--slug", "widgets", "--owner", "thebeast")["project"]["owner"])
        self.assertEqual({"removed": "widgets", "boardArchived": False}, self.remove_after_give_away())
        self.assertEqual([], [c for c in self.calls() if c[0] in ("project", "plugins", "gateway", "issue-flow-file-chat")])

    def remove_after_give_away(self):
        """`remove` of a project whose owner was set by hand, so that nothing of the way back runs."""
        data = json.loads(self.registry.read_text())
        data["projects"][0]["owner"] = "local"
        self.registry.write_text(json.dumps(data))
        return self.ok("remove", "--slug", "widgets")

    # -- the way back (contract 12.88) --
    def test_a_project_that_comes_back_gets_its_key_and_its_chats(self):
        entry = self.bound()
        self.make_db(dict(id="a"), self.thread("b"), dict(id="c", project_id="p_other"))
        self.ok("set", "--slug", "widgets", "--owner", "thebeast")
        self.refuse_routes()
        new = {**entry, "hermesProject": "p_fake"}
        self.assertEqual({"project": new, "gateway": self.GATEWAY, "warnings": [NO_TOKEN]},
                         self.ok("set", "--slug", "widgets", "--owner", "local"))
        self.assertEqual(([new], {"a": "p_fake", "b": "p_fake", "c": "p_other"}), (self.entries(), self.projects()))

    def test_each_failure_on_the_way_back_is_a_warning(self):
        entry = self.bound()
        self.make_db(dict(id="a"))
        here, away = ("set", "--slug", "widgets", "--owner", "local"), ("set", "--slug", "widgets", "--owner", "thebeast")
        self.ok(*away)
        self.refuse_routes()
        self.fake_state(projects={}, fail=["project create"])
        self.assertEqual({"project": entry, "gateway": self.GATEWAY,
                          "warnings": ["no Hermes project was made: boom", self.NO_PROJECT, NO_TOKEN]}, self.ok(*here))
        self.fake_state(fail=[])
        new = {**entry, "hermesProject": "p_fake"}
        for state, env, warning in ((dict(channelsPlugin=None), {}, self.NO_PLUGIN),
                                    (dict(channelsPlugin="enabled"), {"FAKE_TICKET_MODE": "noserver"}, self.NO_GATEWAY),
                                    (dict(chats={"a": "not_found"}), {}, "1 chat was not filed: not_found.")):
            with self.subTest(warning=warning):
                self.ok(*away)
                self.fake_state(**state)
                self.assertEqual({"project": new, "gateway": self.GATEWAY, "warnings": [warning, NO_TOKEN]},
                                 self.ok(*here, env=env))
                self.assertEqual([new], self.entries())

    def test_a_project_without_a_channel_gets_only_the_key(self):
        entry = self.bound(discordChannel=None, owner="thebeast")
        self.assertEqual({"project": {**entry, "owner": "local", "hermesProject": "p_fake"}},
                         self.ok("set", "--slug", "widgets", "--owner", "local"))
        calls = self.calls()
        self.assertEqual({"project", "kanban"}, {c[0] for c in calls})
        # Since 12.177, the way back reads the cards of the board, also without a channel.
        self.assertEqual([["kanban", "--board", entry["board"], "list", "--json"]],
                         [c for c in calls if c[0] == "kanban"])


class WhoAnswers(DiscordBase):
    """Contract 12.166: the part "Who answers here" of the pinned message, from the files of this machine."""

    TOPIC, ID, CH, POSTS = Guide.TOPIC, Guide.ID, Guide.CH, Guide.POSTS
    bind, bound, describe, result = Guide.bind, Guide.bound, Guide.describe, Guide.result
    writes, message, stored, sent, guide = Guide.writes, Guide.message, Guide.stored, Guide.sent, Guide.guide
    def setUp(self):
        DiscordBase.setUp(self)
        self.ok("settings", "set", "--key", "discord.guildId", "--value", GUILD, "--key", "machineName", "--value",
                "box")
        self.repo = self.make_repo("w", remote="https://github.com/acme/widgets.git")

    def test_a_held_project_has_its_line_after_the_version(self):
        """Contract 12.189. The reason is plain text, so it pings nobody."""
        self.bound()
        self.ok("set", "--slug", "widgets", "--hold", "wait for @everyone")
        held = self.message(hold="wait for @\u200beveryone")
        self.assertEqual(held, timeless(self.discord.messages[self.ID]["content"]))
        self.ok("set", "--slug", "widgets", "--release-hold")
        self.assertEqual(self.message(), timeless(self.discord.messages[self.ID]["content"]))
        self.assertEqual([self.ID], list(self.discord.messages))

    def release(self, version):
        """Commit `plugin.yaml` with this version into the tracked checkout. Returns the commit and its name."""
        checkout = self.home / "plugins" / "issue-flow"
        if not checkout.exists():
            checkout.mkdir(parents=True)
            self.git("init", "-q", cwd=checkout)
        (checkout / "plugin.yaml").write_text(f'version: "{version}"\n')
        self.git("add", "-A", cwd=checkout)
        self.git("commit", "-q", "-m", version, cwd=checkout)
        commit = self.git("rev-parse", "HEAD", cwd=checkout).strip()
        return commit, f"issue-flow v{version} ({commit[:7]})"

    def apply(self, commit):
        (self.home / "issue-flow" / "applied.json").write_text(json.dumps({"version": 1, "commit": commit}))

    def edits(self, **who):
        """`describe` edits the one message, and a second run writes nothing."""
        self.discord.requests.clear()
        self.assertEqual(self.result(message="edited"), self.describe())
        self.assertEqual([("PATCH", f"{self.POSTS}/{self.ID}")], self.writes())
        self.kept(**who)

    def kept(self, **who):
        """A run without a change writes nothing, and the line "Written" keeps its time."""
        message = self.discord.messages[self.ID]
        message["content"] = re.sub(r"<t:\d+:f>", "<t:1000:f>", message["content"])
        self.discord.requests.clear()
        before = self.registry.read_bytes()
        self.assertEqual(self.result(), self.describe())
        self.assertEqual([], self.writes())
        self.assertEqual(before, self.registry.read_bytes())
        self.assertEqual(self.message(**who).replace("<t:0:f>", "<t:1000:f>"), message["content"])
        self.assertEqual(self.stored(self.message(**who), topic=self.discord.topics[CHANNEL]), self.guide())
        self.assertEqual([self.ID], list(self.discord.messages))

    def test_the_line_written_has_the_time_of_the_write(self):
        before = int(time.time())
        self.bind()
        written = int(re.search(r"<t:(\d+):f>", self.discord.messages[self.ID]["content"]).group(1))
        self.assertLessEqual(before, written)
        self.assertLessEqual(written, int(time.time()))

    def test_a_changed_version_folder_machine_name_and_client_each_edit_the_one_message(self):
        commit, name = self.release("1.0.0")
        self.apply(commit)
        self.bind()
        self.assertEqual(self.message(version=name), self.sent())
        commit, name = self.release("1.1.0")
        self.apply(commit)
        self.edits(version=name)

        moved = self.make_repo("moved", remote="https://github.com/acme/widgets.git")
        data = json.loads(self.registry.read_text())
        data["projects"][0]["path"] = str(moved)
        self.registry.write_text(json.dumps(data))
        self.edits(version=name, folder=str(moved))

        self.ok("settings", "set", "--key", "machineName", "--value", "other-box")
        self.edits(version=name, folder=str(moved), machine="other-box")

        self.discord.requests.clear()
        self.ok("set", "--slug", "widgets", "--client", "globex")       # `set` describes by itself
        self.assertEqual([("PATCH", self.CH), ("PATCH", f"{self.POSTS}/{self.ID}")], self.writes())
        self.kept(version=name, folder=str(moved), machine="other-box", head="widgets (globex)")

    def test_a_version_that_waits_has_its_line(self):
        applied, name = self.release("1.0.0")
        self.apply(applied)
        _, newer = self.release("1.1.0")
        self.bind()
        self.assertEqual(self.message(version=name, waits=newer), self.sent())

    def test_a_folder_below_the_home_of_the_user_starts_with_a_tilde(self):
        self.repo = self.user / "w"
        self.make_repo("seed", remote="https://github.com/acme/widgets.git").rename(self.repo)
        self.bind()
        self.assertEqual(self.message(folder="~/w"), self.sent())

    def test_the_tilde_is_the_home_of_the_user_also_when_home_is_a_folder_of_hermes(self):
        self.repo = self.user / "w"
        self.make_repo("seed", remote="https://github.com/acme/widgets.git").rename(self.repo)
        self.bind(HOME=str(self.home / "profiles" / "if-pm" / "home"), HERMES_REAL_HOME=str(self.user))
        self.assertEqual(self.message(folder="~/w"), self.sent())

    def test_a_message_that_is_gone_and_cannot_be_posted_is_tried_again(self):
        self.discord.topics[CHANNEL] = "Our own words"      # so no topic is stored
        self.bind()
        self.discord.messages.clear()
        self.refuse_post()
        self.cli("discord", "describe", "--slug", "widgets")
        self.assertEqual({"message": None, "topic": None}, self.guide())

    def refuse_post(self):
        self.discord.script[("POST", self.POSTS)] = [(500, {}, {})]

    def test_without_the_setting_the_machine_is_the_host_name_up_to_its_first_dot(self):
        self.ok("settings", "set", "--key", "machineName", "--value", "null")
        self.bind()
        self.assertEqual(self.message(machine=socket.gethostname().split(".")[0]), self.sent())

    def test_the_line_about_the_restart_is_there_only_while_the_gateway_is_older(self):
        ticks = int(Path("/proc/self/stat").read_bytes().rsplit(b")", 1)[1].split()[19])
        pid, update = self.home / "gateway.pid", self.home / "issue-flow" / "update.json"
        self.bound()
        for since, record, restart in (
                ("2999-01-01T00:00:00Z", {"pid": os.getpid(), "start_time": ticks}, True),
                ("2000-01-01T00:00:00Z", {"pid": os.getpid(), "start_time": ticks}, False),     # restarted since
                ("2999-01-01T00:00:00Z", {"pid": os.getpid(), "start_time": ticks + 1}, False), # not this process
                ("2999-01-01T00:00:00Z", {"pid": 2 ** 30, "start_time": ticks}, False),         # no such process
                ("2999-01-01T00:00:00Z", {}, False),
                (None, {"pid": os.getpid(), "start_time": ticks}, False)):
            with self.subTest(since=since, record=record):
                pid.write_text(json.dumps(record))
                update.write_text(json.dumps({"restartSince": since}))
                self.describe()
                self.assertEqual(self.message(restart=restart), self.sent())

    def test_without_show_place_there_is_no_machine_and_no_folder(self):
        self.bound()
        self.ok("settings", "set", "--key", "discord.showPlace", "--value", "false")
        self.ok("discord", "describe", "--all")
        self.assertEqual(self.message(machine=None, folder=None), self.sent())

    def test_the_message_has_no_token_no_address_and_no_other_project(self):
        (self.home / "gateway-connections.json").write_text(json.dumps({"version": 2, "connections": [
            {"id": "far", "kind": "ssh", "label": "Far", "host": "10.9.8.7", "user": "someone"}]}))
        other = self.make_repo("g", remote="https://github.com/globex/gadgets.git")
        self.ok("add", "--slug", "gadgets", "--client", "globex", "--path", str(other),
                "--discord-channel", CHANNEL2)
        self.discord.requests.clear()
        self.discord.messages.clear()
        self.bind()
        (content,) = [m["content"] for m in self.discord.messages.values()]
        self.assertEqual(self.message(), timeless(content))
        for secret in (TOKEN, "10.9.8.7", "someone", "gadgets", "globex", CHANNEL2):
            self.assertNotIn(secret, content)

    def test_the_two_settings_are_checked(self):
        self.fails("settings", "set", "--key", "machineName", "--value", "m" * 65, text="machineName")
        self.fails("settings", "set", "--key", "machineName", "--value", "a\nb", text="machineName")
        self.fails("settings", "set", "--key", "discord.showPlace", "--value", "maybe", text="discord.showPlace")
        out = self.ok("settings", "set", "--key", "machineName", "--value", "m" * 64,
                      "--key", "discord.showPlace", "--value", "False")
        self.assertEqual(("m" * 64, False), (out["settings"]["machineName"], out["settings"]["discord"]["showPlace"]))


class ComeBack(DiscordBase):
    """Contract 12.88: the channel of a project that comes back is described."""

    def test_the_channel_is_described_and_a_failure_is_a_warning(self):
        self.ok("settings", "set", "--key", "discord.guildId", "--value", GUILD, "--key", "machineName", "--value",
                "box")
        repo = self.make_repo("w", remote="https://github.com/acme/widgets.git")
        self.add("widgets", "acme", repo, "--discord-channel", CHANNEL)
        guide = self.entries()[0]["discordGuide"]
        channel = f"/channels/{CHANNEL}"
        self.discord.topics[CHANNEL] = ""       # the other machine described it in another way
        self.discord.messages[guide["message"]]["content"] = "old"
        self.discord.requests.clear()
        self.ok("set", "--slug", "widgets", "--owner", "thebeast")
        self.assertEqual([], self.discord.requests)
        out = self.ok("set", "--slug", "widgets", "--owner", "local")
        self.assertNotIn("warnings", out)
        self.assertEqual(guide, out["project"]["discordGuide"])
        body = {"content": guide_message("thread", folder=str(repo)), "allowed_mentions": {"parse": []}}
        self.assertEqual([("GET", channel, None), ("PATCH", channel, {"topic": guide["topic"]}),
                          ("GET", f"{channel}/messages/{guide['message']}", None),
                          ("PATCH", f"{channel}/messages/{guide['message']}", body)], timeless(self.discord.calls()))
        self.discord.script[("GET", channel)] = [(500, {}, {})]
        out = self.ok("set", "--slug", "widgets", "--owner", "local")
        self.assertEqual(["the topic of the channel of widgets was not set: 500"], out["warnings"])
        self.assertEqual("local", self.entries()[0]["owner"])


class Ignored(OwnerBase):
    """Contract 12.88: a machine ignores the channel of a project that it gave away."""

    AWAY = ("set", "--slug", "widgets", "--owner", "thebeast")
    HERE = ("set", "--slug", "widgets", "--owner", "local")

    def setUp(self):
        super().setUp()
        self.ok("settings", "set", "--key", "discord.guildId", "--value", "3" * 18)
        self.repo = self.make_repo("w", remote="https://github.com/acme/widgets.git")
        self.store = self.home / "fake-config.json"
        self.refuse_routes()

    def bound(self, **config):
        """The project with its channel. `config` holds other keys of the configuration, which must stay."""
        self.keep = {"model.default": "x", **config}
        self.store.write_text(json.dumps(self.keep))
        self.entry = self.add("widgets", "acme", self.repo, "--discord-channel", CHANNEL)["project"]
        self.away = {**self.entry, "owner": "thebeast", "discordIgnored": True}
        return self.entry

    def config(self):
        return json.loads(self.store.read_text())

    def here_by_hand(self):
        """A local project whose entry still has the key: a run ended between the entry and the owner."""
        data = json.loads(self.registry.read_text())
        data["projects"][0]["owner"] = "local"
        self.registry.write_text(json.dumps(data))

    def test_set_owner_asks_once_after_the_last_write(self):
        self.bound()
        for command in (self.AWAY, self.HERE):
            with self.subTest(owner=command[-1]):
                self.log.unlink()
                self.ok(*command)
                self.asked_once_after_the_last_write()

    def test_away_again_and_back(self):
        self.bound()
        bound = self.config()
        self.assertEqual(GATEWAY, self.ok(*self.AWAY)["gateway"])
        ignored = {**self.keep, "discord.ignored_channels": CHANNEL}
        self.assertEqual(([self.away], ignored), (self.entries(), self.config()))
        self.assertNotIn("gateway", self.ok(*self.AWAY))
        self.assertEqual(([self.away], ignored), (self.entries(), self.config()))
        self.assertEqual(GATEWAY, self.ok(*self.HERE)["gateway"])
        self.assertEqual(([self.entry], bound), (self.entries(), self.config()))

    def test_a_project_that_was_given_away_before_gets_what_is_missing(self):
        self.bound()
        self.ok(*self.AWAY)
        data = json.loads(self.registry.read_text())
        del data["projects"][0]["discordIgnored"]
        self.registry.write_text(json.dumps(data))
        self.store.write_text(json.dumps(self.keep))
        self.log.unlink()
        out = self.ok(*self.AWAY)
        # Only the list of the ignored channels changes, and Hermes takes it with the next message (contract 12.180).
        self.assertEqual({"project": self.away, "warnings": [NO_MACHINE.format("thebeast")]}, out)
        self.assertEqual([], [c for c in self.calls() if c == USE_ROUTES])
        self.assertEqual({**self.keep, "discord.ignored_channels": CHANNEL}, self.config())

    def test_a_channel_that_the_operator_had_put_there_stays(self):
        listed = {"discord.ignored_channels": f"111,{CHANNEL}"}
        ways = {"back": self.HERE, "none": ("set", "--slug", "widgets", "--discord-channel", "none"),
                "another": ("set", "--slug", "widgets", "--discord-channel", CHANNEL2),
                "remove": ("remove", "--slug", "widgets")}
        for way, command in ways.items():
            with self.subTest(way=way):
                self.setUp()
                self.bound(**listed)
                for _ in range(2):
                    self.ok(*self.AWAY)
                    self.assertEqual([{**self.entry, "owner": "thebeast"}], self.entries())
                    self.assertEqual(self.keep, self.config())
                if way != "back":
                    self.here_by_hand()
                self.ok(*command)
                self.assertEqual(listed["discord.ignored_channels"], self.config()["discord.ignored_channels"])

    def test_the_channel_leaves_the_list_with_the_channel_or_the_entry(self):
        new = {"notifyTarget": f"discord:{CHANNEL2}", "discordChannel": CHANNEL2}
        for command, change in (
                (("set", "--slug", "widgets", "--discord-channel", "none"), {"notifyTarget": None, "discordChannel": None}),
                (("set", "--slug", "widgets", "--discord-channel", CHANNEL2), new),
                (("set", "--slug", "widgets", "--discord-channel", CHANNEL), {}),
                (("remove", "--slug", "widgets"), None)):
            with self.subTest(command=command):
                self.setUp()
                self.bound(**{"discord.ignored_channels": f"111,{CHANNEL2}"})
                self.ok(*self.AWAY)
                self.assertEqual(f"111,{CHANNEL2},{CHANNEL}", self.config()["discord.ignored_channels"])
                self.here_by_hand()
                out = self.ok(*command)
                self.assertEqual([] if change is None else [{**self.entry, **change}], self.entries())
                self.assertEqual(f"111,{CHANNEL2}", self.config()["discord.ignored_channels"])
                self.assertEqual("x", self.config()["model.default"])
                # Only a bound channel writes a route here: the route of the other commands was gone already.
                self.assertEqual(command[-1] in (CHANNEL, CHANNEL2), "gateway" in out)

    def test_a_list_in_config_yaml_is_kept_a_list(self):
        self.bound()
        config = self.home / "config.yaml"
        text = config.read_text() + "  ignored_channels:\n    - 111  # mine\n  other: 1\nmodel: y\n"
        config.write_text(text)
        self.ok(*self.AWAY)
        away = config.read_text()
        self.assertIn(f"  ignored_channels:\n    - 111  # mine\n    - '{CHANNEL}'\n  other: 1\nmodel: y\n", away)
        self.assertEqual(self.keep, self.config())
        self.ok(*self.HERE)
        self.assertIn("  ignored_channels:\n    - 111  # mine\n  other: 1\nmodel: y\n", config.read_text())

    def test_a_list_that_does_not_read_back_changes_nothing(self):
        self.bound()
        before = self.registry.read_bytes(), (self.home / "config.yaml").read_bytes()
        self.fake_state(ignore_set=["discord.ignored_channels"])
        self.assertEqual(f"projects.py: discord.ignored_channels did not read back as written for channel {CHANNEL}; "
                         "the file was put back as it was\n", self.fails(*self.AWAY))
        self.assertEqual(before, (self.registry.read_bytes(), (self.home / "config.yaml").read_bytes()))

    def test_a_run_that_ends_before_the_owner_leaves_the_key(self):
        self.bound()
        module = load_module()
        with mock.patch.dict(os.environ, self.env), self.assertRaises(KeyboardInterrupt), \
                mock.patch.object(module, "write_local_file", side_effect=KeyboardInterrupt):
            module.main(["--hermes-home", str(self.home), *self.AWAY])
        self.assertEqual([{**self.entry, "discordIgnored": True}], self.entries())
        self.ok(*self.HERE)
        self.assertEqual([self.entry], self.entries())
        self.assertNotIn("discord.ignored_channels", self.config())


class UsedRoutes(Base):
    """Contract 12.180: a command that changed a route asks the gateway, one time, after its last write."""

    ENDS = "; they apply after `hermes -p default gateway restart`"
    BEGINS = "the running gateway did not take the new routes: "

    def setUp(self):
        super().setUp()
        self.maxDiff = None
        self.ok("settings", "set", "--key", "discord.guildId", "--value", GUILD)
        self.repo = self.make_repo("widgets", remote="https://github.com/acme/widgets.git")

    def note(self, reason):
        return {"restartNeeded": True, "reason": self.BEGINS + reason + self.ENDS, "command": "hermes -p default gateway restart"}

    def output_of_set(self, **answer):
        self.setUp()
        before = self.add("widgets", "acme", self.repo)["project"]
        self.fake_state(**answer)
        self.log.unlink()
        out = self.ok("set", "--slug", "widgets", "--discord-channel", CHANNEL)
        self.asked_once_after_the_last_write()
        return out, {**before, "discordChannel": CHANNEL, "notifyTarget": f"discord:{CHANNEL}"}

    def test_the_gateway_of_set_for_each_answer(self):
        older = "the plugin issue-flow-projects is older there"
        for label, answer, reason in (
                ("applied", {"applied": True, "routes": 1}, None),
                ("absent", {"applied": False, "reason": "absent"}, None),
                ("unknown_method", {"failed": "unknown_method"}, older),
                ("config_unreadable", REFUSED, "the gateway answered config_unreadable"),
                ("another failure", {"failed": "GatewayUnavailableError"}, "the gateway answered GatewayUnavailableError"),
                ("no JSON line", 2, "hermes ended with code 2; the plugin issue-flow-projects is not enabled there, "
                                    "or it is older")):
            with self.subTest(label):
                out, entry = self.output_of_set(useRoutes=answer)
                gateway = {"gateway": self.note(reason)} if reason else {}
                self.assertEqual({"project": entry, **gateway, "warnings": [NO_TOKEN]}, out)

    def test_no_answer_in_the_time_limit(self):
        """The real limit is 30 seconds. The test gives the fake `hermes` half a second instead."""
        before = self.add("widgets", "acme", self.repo)["project"]
        self.fake_state(useRoutes="hang")
        module, real, limits = load_module(), subprocess.run, []

        def short(argv, **how):
            if argv[1:] == USE_ROUTES:
                limits.append(how["timeout"])
                how["timeout"] = 0.5
            return real(argv, **how)

        out = io.StringIO()
        with mock.patch.dict(os.environ, self.env, clear=True), mock.patch.object(module.subprocess, "run", short), \
                contextlib.redirect_stdout(out):
            code = module.main(["--hermes-home", str(self.home), "set", "--slug", "widgets", "--discord-channel", CHANNEL])
        self.assertIn(code, (None, 0))
        self.assertEqual([30], limits)
        entry = {**before, "discordChannel": CHANNEL, "notifyTarget": f"discord:{CHANNEL}"}
        self.assertEqual({"project": entry, "gateway": self.note("no answer in 30 seconds"), "warnings": [NO_TOKEN]},
                         json.loads(out.getvalue()))

    def test_add_and_remove_follow_the_same_rule(self):
        for answer, gateway in (({"applied": True, "routes": 1}, None),
                                (REFUSED, GATEWAY)):
            with self.subTest(answer=answer):
                self.setUp()
                self.fake_state(useRoutes=answer)
                out = self.add("widgets", "acme", self.repo, "--discord-channel", CHANNEL)
                self.assertEqual(gateway, out.get("gateway"))
                self.asked_once_after_the_last_write()
                self.log.unlink()
                out = self.ok("remove", "--slug", "widgets")
                self.assertEqual({"removed": "widgets", "boardArchived": False,
                                  **({"gateway": gateway} if gateway else {})}, out)
                self.asked_once_after_the_last_write()

    def test_the_same_channel_again_asks_and_says_the_restart_both_times(self):
        """Contract 12.199: the first run changed the route. The second one changes nothing, and it asks, too."""
        before = self.add("widgets", "acme", self.repo)["project"]
        self.refuse_routes()
        entry = {**before, "discordChannel": CHANNEL, "notifyTarget": f"discord:{CHANNEL}"}
        for run in ("first", "second"):
            with self.subTest(run):
                self.log.unlink()
                out = self.ok("set", "--slug", "widgets", "--discord-channel", CHANNEL)
                self.assertEqual({"project": entry, "gateway": self.note("the gateway answered config_unreadable"),
                                  "warnings": [NO_TOKEN]}, out)
                self.assertEqual(1, self.calls().count(USE_ROUTES))

    def test_the_same_channel_again_has_no_gateway_when_the_routes_are_taken(self):
        before = self.add("widgets", "acme", self.repo)["project"]
        entry = {**before, "discordChannel": CHANNEL, "notifyTarget": f"discord:{CHANNEL}"}
        for run in ("first", "second"):
            with self.subTest(run):
                self.log.unlink()
                out = self.ok("set", "--slug", "widgets", "--discord-channel", CHANNEL)
                self.assertEqual({"project": entry, "warnings": [NO_TOKEN]}, out)
                self.assertEqual(1, self.calls().count(USE_ROUTES))

    def test_add_asks_for_a_route_that_is_there_already(self):
        """Contract 12.199: `add` asks because the project has a channel, not because the route changed."""
        route = {"name": "issue-flow-widgets", "platform": "discord", "guild_id": GUILD, "chat_id": CHANNEL,
                 "profile": "if-pm"}
        (self.home / "fake-config.json").write_text(json.dumps({"gateway.profile_routes": [route]}))
        self.refuse_routes()
        out = self.add("widgets", "acme", self.repo, "--discord-channel", CHANNEL)
        self.assertFalse(out["created"]["route"])
        self.assertEqual(self.note("the gateway answered config_unreadable"), out["gateway"])

    def test_the_note_for_the_routes_of_another_home(self):
        self.add("widgets", "acme", self.repo)
        self.fake_state(useRoutes={"applied": False, "reason": "other_home"})
        out = self.ok("set", "--slug", "widgets", "--discord-channel", CHANNEL)
        self.assertEqual({"restartNeeded": True,
                          "reason": "the running gateway did not take the new routes: the gateway answered other_home; "
                                    "they apply after `hermes -p default gateway restart`",
                          "command": "hermes -p default gateway restart"}, out["gateway"])

    def test_a_change_without_a_route_asks_nothing(self):
        self.add("widgets", "acme", self.repo, "--discord-channel", CHANNEL)
        self.refuse_routes()
        store = self.home / "fake-config.json"
        for label, args, gone in (("the notify target", ("--notify-target", "x:1"), None),
                                  ("the prompt", ("--client", "globex"), None),
                                  ("the free channels", ("--client", "acme"), "discord.free_response_channels")):
            with self.subTest(label):
                if gone:
                    data = json.loads(store.read_text())
                    del data[gone]
                    store.write_text(json.dumps(data))
                self.log.unlink()
                self.assertNotIn("gateway", self.ok("set", "--slug", "widgets", *args))
                self.assertNotIn(USE_ROUTES, self.calls())


class Binding(Base):
    """The three config writes of a bound channel (11.3), with the fake `hermes`."""

    OTHER = {"name": "someone-else", "platform": "discord", "chat_id": "1", "profile": "foo"}
    OTHER2 = {"name": "zz", "platform": "telegram", "chat_id": "2", "profile": "bar", "enabled": False}

    def store(self):
        f = self.home / "fake-config.json"
        return json.loads(f.read_text()) if f.exists() else {}

    def seed_store(self, **kw):
        (self.home / "fake-config.json").write_text(json.dumps({k.replace("__", "."): v for k, v in kw.items()}))

    def test_the_three_writes_and_their_exact_removal_leave_the_others_untouched_and_in_order(self):
        self.seed_store(gateway__profile_routes=[self.OTHER, self.OTHER2], discord__free_response_channels="111,222")
        config = self.home / "config.yaml"
        config.write_text("discord:\n  channel_prompts:\n    '999': |\n      keep me\n")
        self.add("widgets", "acme", None, "--discord-channel", CHANNEL)
        mine = {"name": "issue-flow-widgets", "platform": "discord", "chat_id": CHANNEL, "profile": "if-pm"}
        self.assertEqual(self.store()["gateway.profile_routes"], [self.OTHER, self.OTHER2, mine])
        self.assertEqual(self.store()["discord.free_response_channels"], f"111,222,{CHANNEL}")
        self.assertIn("'999': |\n      keep me\n", config.read_text())
        self.assertEqual(list(self.fake_config()), [f"discord.channel_prompts.{CHANNEL}"])
        self.ok("remove", "--slug", "widgets")
        self.assertEqual(self.store()["gateway.profile_routes"], [self.OTHER, self.OTHER2])
        self.assertEqual(self.store()["discord.free_response_channels"], "111,222")
        self.assertEqual(config.read_text(), "discord:\n  channel_prompts:\n    '999': |\n      keep me\n")

    def test_removing_the_only_route_and_only_channel_unsets_both_keys(self):
        self.add("widgets", "acme", None, "--discord-channel", CHANNEL)
        self.ok("remove", "--slug", "widgets")
        self.assertEqual(self.store(), {})

    def test_another_projects_entry_is_not_touched_when_one_is_removed_or_changed(self):
        self.add("a", "acme", None, "--discord-channel", CHANNEL)
        self.add("b", "acme", None, "--discord-channel", CHANNEL2)
        self.ok("set", "--slug", "a", "--discord-channel", "323456789012345678")
        routes = self.store()["gateway.profile_routes"]
        self.assertEqual([(r["name"], r["chat_id"]) for r in routes],
                         [("issue-flow-a", "323456789012345678"), ("issue-flow-b", CHANNEL2)], "replaced in place")
        self.assertEqual(self.store()["discord.free_response_channels"], f"{CHANNEL2},323456789012345678")
        self.ok("set", "--slug", "a", "--discord-channel", "none")
        self.assertEqual([r["name"] for r in self.store()["gateway.profile_routes"]], ["issue-flow-b"])
        self.assertEqual(self.store()["discord.free_response_channels"], CHANNEL2)

    def test_a_route_of_the_same_name_is_replaced_not_duplicated(self):
        stale = {"name": "issue-flow-w", "platform": "discord", "chat_id": "5", "profile": "old"}
        self.seed_store(gateway__profile_routes=[self.OTHER, stale])
        self.add("w", "acme", None, "--discord-channel", CHANNEL)
        routes = self.store()["gateway.profile_routes"]
        self.assertEqual([r["name"] for r in routes], ["someone-else", "issue-flow-w"])
        self.assertEqual(routes[1]["chat_id"], CHANNEL)

    def test_unchanged_binding_writes_nothing(self):
        self.add("w", "acme", None, "--discord-channel", CHANNEL)
        self.log.unlink()
        out = self.ok("set", "--slug", "w", "--discord-channel", CHANNEL)
        self.assertNotIn("gateway", out)
        self.assertEqual([c for c in self.calls() if c[:2] in (["config", "set"], ["config", "unset"])], [])

    def test_the_free_response_key_in_string_form_is_kept_a_string(self):
        (self.home / "config.yaml").write_text('discord:\n  free_response_channels: "111,222"\n')
        self.add("w", "acme", None, "--discord-channel", CHANNEL)
        self.assertEqual(self.store()["discord.free_response_channels"], f"111,222,{CHANNEL}")
        sets = [c for c in self.calls() if c[:3] == ["config", "set", "discord.free_response_channels"]]
        self.assertEqual(sets[0][3], f"111,222,{CHANNEL}")

    def test_the_free_response_key_in_list_form_is_kept_a_list_by_a_text_edit(self):
        config = self.home / "config.yaml"
        config.write_text("discord:\n  require_mention: true\n  free_response_channels:\n    - 111  # mine\n"
                          "    - '222'\n  other: 1\n")
        self.add("w", "acme", None, "--discord-channel", CHANNEL)
        self.assertEqual(config.read_text().split("  channel_prompts")[0],
                         "discord:\n  require_mention: true\n  free_response_channels:\n    - 111  # mine\n"
                         f"    - '222'\n    - '{CHANNEL}'\n  other: 1\n")
        self.assertNotIn("discord.free_response_channels", self.store(), "the CLI cannot store a list")
        self.ok("remove", "--slug", "w")
        self.assertEqual(config.read_text(), "discord:\n  require_mention: true\n  free_response_channels:\n"
                                             "    - 111  # mine\n    - '222'\n  other: 1\n  channel_prompts: {}\n")

    def test_a_wrong_read_back_rolls_everything_back(self):
        config = self.home / "config.yaml"
        start = "# mine\nmodel: x\n"
        config.write_text(start)
        repo = self.make_repo("w", remote="https://github.com/acme/w.git")
        self.fake_state(ignore_set=["discord.free_response_channels"])
        self.fails("add", "--slug", "w", "--client", "acme", "--path", str(repo), "--discord-channel", CHANNEL,
                   text="did not read back")
        self.assertEqual(config.read_text(), start, "the prompt written before is put back too")
        self.assertFalse(self.registry.exists())
        (self.home / "fake-config.json").unlink()      # the fake keeps what it stored; start clean
        self.fake_state(ignore_set=["gateway.profile_routes"])
        self.fails("add", "--slug", "w", "--client", "acme", "--path", str(repo), "--discord-channel", CHANNEL,
                   text="gateway.profile_routes did not read back")
        self.assertEqual(config.read_text(), start)

    def test_a_top_level_profile_routes_is_refused(self):
        self.seed_store(profile_routes=[self.OTHER])
        repo = self.make_repo("w", remote="https://github.com/acme/w.git")
        self.fails("add", "--slug", "w", "--client", "acme", "--path", str(repo), "--discord-channel", CHANNEL,
                   text="top level")

    def test_the_restart_note_is_given_for_a_new_route_only(self):
        self.refuse_routes()
        out = self.add("w", "acme", None, "--discord-channel", CHANNEL)
        self.assertEqual(GATEWAY, out["gateway"])
        self.assertEqual(GATEWAY, self.ok("set", "--slug", "w", "--discord-channel", "none")["gateway"])
        self.assertEqual(self.store()["gateway.profile_routes"] if "gateway.profile_routes" in self.store() else [], [])
        self.assertNotIn("gateway", self.add("v", "acme"))
        self.assertNotIn("gateway", self.ok("set", "--slug", "v", "--notify-target", "x:1"))

    def test_remove_of_a_project_without_a_channel_calls_no_config_command(self):
        self.add("v", "acme")
        self.log.unlink()
        self.ok("remove", "--slug", "v")
        self.assertEqual([c for c in self.calls() if c[0] == "config"], [])


class FreeListEdit(unittest.TestCase):
    def setUp(self):
        self.m = load_module()

    def edit(self, text, add=True, channel=CHANNEL):
        return self.m.edit_free_list(text, channel, add)

    def test_block_list_add_remove_and_comments(self):
        old = "discord:\n  free_response_channels:\n    - 1\n    # note\n    - '2'  # two\n  x: 1\n"
        added = self.edit(old)
        self.assertEqual(added, old.replace("  x: 1", f"    - '{CHANNEL}'\n  x: 1"))
        self.assertEqual(self.edit(added), added)
        self.assertEqual(self.edit(added, False), old)
        self.assertEqual(self.edit(old, False), old)

    def test_a_list_at_the_indent_of_its_key(self):
        old = "discord:\n  free_response_channels:\n  - 1\n  other: x\n"
        self.assertEqual(self.edit(old), f"discord:\n  free_response_channels:\n  - 1\n  - '{CHANNEL}'\n  other: x\n")

    def test_flow_list(self):
        old = "discord:\n  free_response_channels: [1, '2']  # c\n"
        added = self.edit(old)
        self.assertEqual(added, f"discord:\n  free_response_channels: [1, '2', '{CHANNEL}']  # c\n")
        self.assertEqual(self.edit(added, False), old)

    def test_removing_the_last_item_leaves_an_empty_list(self):
        self.assertEqual(self.edit(f"discord:\n  free_response_channels:\n    - '{CHANNEL}'\n  x: 1\n", False),
                         "discord:\n  free_response_channels: []\n  x: 1\n")
        self.assertEqual(self.edit(f"discord:\n  free_response_channels: ['{CHANNEL}']\n", False),
                         "discord:\n  free_response_channels: []\n")

    def test_shapes_it_does_not_understand_fail_closed(self):
        for text in ("a: 1\n", "discord:\n  x: 1\n", "discord:\n  free_response_channels: '1,2'\n",
                     "discord:\n  free_response_channels:\n    - a: 1\n", "discord:\n  free_response_channels:\n    - [1]\n",
                     "discord:\n  free_response_channels:\n      - 1\n    - 2\n", "discord: {free_response_channels: [1]}\n",
                     "discord:\n  free_response_channels: [[1]]\n", "discord:\r\n  free_response_channels: [1]\r\n",
                     "discord:\n\tfree_response_channels: [1]\n", "discord:\n  free_response_channels: *x\n"):
            with self.assertRaises(self.m.ProjectsError, msg=text):
                self.edit(text)

    def test_ids(self):
        m = self.m
        self.assertEqual(m.free_ids(None), [])
        self.assertEqual(m.free_ids(["1", 2]), ["1", "2"])
        self.assertEqual(m.free_ids(" 1, 2 ,,3"), ["1", "2", "3"])
        self.assertEqual(m.free_ids(123), ["123"])
        for bad in ("[1, 2]", {"a": 1}, True):
            with self.assertRaises(m.ProjectsError):
                m.free_ids(bad)


# Runs on the code of the installed Hermes (argv[1]). It reads the install record and writes nothing.
FIND_HERMES_OF_THE_ENVIRONMENT = """
import sys
from pathlib import Path
source = Path(sys.argv[1])
sys.path.insert(0, str(source))
from hermes_constants import get_default_hermes_root
from pm.environments import committed_venv_under, owning_home_root, venv_bin_dir
venv = committed_venv_under(source, owning_home_root(source) or get_default_hermes_root())
print(venv_bin_dir(venv) / "hermes" if venv else "")
"""


def hermes_source() -> str:
    """Return the source folder that the `hermes` on the PATH names. It raises AssertionError when it names none."""
    found = shutil.which("hermes")
    asked = subprocess.run([found, "--print-runtime-command"], capture_output=True, text=True)
    source = re.search(r"sys\.path\.insert\(0, '([^']+)'\)", asked.stdout)
    if source is None:
        raise AssertionError(f"The `hermes` at {found} does not name its source folder. "
                             "This class needs the launcher of an installed Hermes.")
    return source[1]


def hermes_for_a_new_home() -> str:
    """Return the path of a `hermes` that runs in a new, empty Hermes home (contract 12.108).

    The `hermes` on the PATH is that one when it belongs to a Python environment. A launcher of
    Hermes is not: it looks for the environment in the home that it gets. The function then asks
    the launcher for its source folder, and returns the `hermes` of the environment that the
    install recorded for that folder. It raises AssertionError when it finds none.
    """
    found = shutil.which("hermes")
    if (Path(found).resolve().parents[1] / "pyvenv.cfg").is_file():
        return found
    source = hermes_source()
    # -B: the run writes no bytecode into the installed Hermes.
    looked = subprocess.run([sys.executable, "-I", "-B", "-c", FIND_HERMES_OF_THE_ENVIRONMENT, source],
                            capture_output=True, text=True)
    hermes = looked.stdout.strip()
    if looked.returncode != 0 or not hermes:
        raise AssertionError(f"No Python environment is recorded for the Hermes source {source}. "
                             "Run `hermes pm repair`.")
    return hermes


def env_of_a_card_terminal(home, user) -> dict:
    """Return the variables that the installed Hermes gives the terminal of a card (contract 12.191).

    `home` and `user` are temporary folders. It raises AssertionError when Hermes has no `scrub_kanban_env` any more, and when
    the result still has the id of the card: then the tests with these variables show nothing new.
    """
    worker = {"HERMES_KANBAN_TASK": "t_ab12", "HERMES_KANBAN_RUN_ID": "1", "HERMES_KANBAN_CLAIM_LOCK": "box:1",
              "HERMES_KANBAN_BOARD": "if-widgets", "HERMES_KANBAN_WORKSPACE": str(user),
              "HERMES_KANBAN_DB": str(home / "kanban" / "boards" / "if-widgets" / "kanban.db"),
              "HERMES_KANBAN_WORKSPACES_ROOT": str(home / "kanban" / "boards" / "if-widgets" / "workspaces"),
              "HERMES_PROFILE": "if-worker", "HERMES_SESSION_SOURCE": "kanban"}
    asked = subprocess.run([str(Path(hermes_for_a_new_home()).with_name("python")), str(FIX / "card_terminal.py"), hermes_source()],
                           input=json.dumps(worker), capture_output=True, text=True, cwd=user,
                           env={"PATH": os.environ["PATH"], "HOME": str(user), "HERMES_HOME": str(home),
                                "HERMES_DISABLE_LAZY_INSTALLS": "1", "PYTHONDONTWRITEBYTECODE": "1"})
    if asked.returncode != 0:
        raise AssertionError(f"Hermes did not give the environment of a card: {asked.stderr}")
    env = json.loads(asked.stdout.splitlines()[-1])
    if "HERMES_KANBAN_TASK" in env:
        raise AssertionError("Hermes leaves HERMES_KANBAN_TASK in the terminal of a card. Read contract 12.191 again.")
    return env


@unittest.skipUnless(shutil.which("hermes"), "the real `hermes` CLI is not on PATH")
class RealHermesConfig(unittest.TestCase):
    """The channel prompt written by projects.py, read by the REAL Hermes YAML reader
    (`hermes config get` on a temporary HERMES_HOME). Only `config set` (to build the starting file)
    and `config get` are run; nothing under the real ~/.hermes is touched.

    The class switches off the installs of Hermes (contract 12.108). Without the switch, Hermes
    installs in the background into a new home, and the home cannot be deleted. With the switch, a
    launcher of Hermes finds no environment in a new home, so see hermes_for_a_new_home()."""

    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="projects-real-hermes-")).resolve()
        self.addCleanup(shutil.rmtree, self.tmp)
        self.profile = self.tmp          # the home: the default profile owns the shared bot
        self.config = self.profile / "config.yaml"
        self.hermes = hermes_for_a_new_home()
        # The installed Hermes reads the switch in pm/install.py, in lazy_installs_allowed().
        # Python writes no bytecode, so a test run changes no file of the installed environment.
        self.patch = mock.patch.dict(os.environ, {"ISSUE_FLOW_HERMES_BIN": self.hermes,
                                                  "HERMES_DISABLE_LAZY_INSTALLS": "1",
                                                  "PYTHONDONTWRITEBYTECODE": "1"})
        self.patch.start()
        self.addCleanup(self.patch.stop)
        self.m = load_module()

    def hermes_run(self, *args):
        return subprocess.run([self.hermes, "config", *args], capture_output=True, text=True,
                              env=dict(os.environ, HERMES_HOME=str(self.profile)))

    def get(self, key):
        r = self.hermes_run("get", key)
        return r.stdout.rstrip("\n") if r.returncode == 0 else None

    def entry(self, **kw):
        e = {"slug": "widgets", "client": "acme", "path": "/srv/clones/widgets", "board": "if-widgets",
             "forge": {"type": "github", "owner": "acme", "repo": "widgets"}}
        e.update(kw)
        return e

    def fake_hermes(self, output):
        """Put a `hermes` that prints `output` first on the PATH, and return its path."""
        folder = self.tmp / "fake-bin"
        folder.mkdir()
        fake = folder / "hermes"
        fake.write_text(f"#!/bin/sh\ncat <<'END'\n{output}\nEND\n")
        fake.chmod(0o755)
        self.patch_path = mock.patch.dict(os.environ, {"PATH": f"{folder}{os.pathsep}{os.environ['PATH']}"})
        self.patch_path.start()
        self.addCleanup(self.patch_path.stop)
        return str(fake)

    def test_the_hermes_of_the_class_belongs_to_a_python_environment(self):
        # A launcher finds no environment in a new home.
        self.assertTrue((Path(self.hermes).resolve().parents[1] / "pyvenv.cfg").is_file(), self.hermes)

    def test_a_hermes_that_names_no_source_folder_fails_the_class(self):
        fake = self.fake_hermes("no launcher")
        with self.assertRaises(AssertionError) as raised:
            hermes_for_a_new_home()
        self.assertEqual(str(raised.exception), f"The `hermes` at {fake} does not name its source folder. "
                         "This class needs the launcher of an installed Hermes.")

    def test_a_source_folder_without_an_environment_fails_the_class(self):
        source = self.tmp / "no-source"
        self.fake_hermes(json.dumps(["python3", "-c", f"sys.path.insert(0, '{source}')"]))
        with self.assertRaises(AssertionError) as raised:
            hermes_for_a_new_home()
        self.assertEqual(str(raised.exception), f"No Python environment is recorded for the Hermes source {source}. "
                         "Run `hermes pm repair`.")

    def test_hermes_installs_nothing_in_the_home(self):
        # First, so that no call of this test starts an install when the switch is gone.
        self.assertEqual(os.environ.get("HERMES_DISABLE_LAZY_INSTALLS"), "1")
        self.assertEqual(self.hermes_run("set", "discord.require_mention", "false").returncode, 0)
        self.assertEqual(self.jget("discord.require_mention"), False)
        self.assertNotIn("_default_plugins_installed", self.config.read_text())
        self.assertFalse((self.tmp / "plugins").exists())
        self.assertEqual(list(self.tmp.glob("cache/default-plugins.*")), [])

    def test_the_cli_cannot_store_the_prompt_which_is_why_the_file_is_edited(self):
        text = self.m.prompt_text(self.entry())
        r = self.hermes_run("set", f"discord.channel_prompts.{CHANNEL}", text)
        self.assertNotEqual(r.returncode, 0)
        self.assertIn("looks like a list/mapping", r.stdout + r.stderr)
        self.assertFalse(self.config.exists() and CHANNEL in self.config.read_text())

    def test_a_channel_lands_in_the_default_config_after_hermes_profile_use(self):
        """Contract 12.182: `projects.py` writes the default home, also when another profile is the active one."""
        other = self.tmp / "profiles" / "other"
        other.mkdir(parents=True)
        (self.tmp / "profiles" / "if-pm").mkdir()
        (other / "config.yaml").write_text("model: {}\n")
        (self.tmp / "active_profile").write_text("other\n")
        user = self.tmp / "user"
        user.mkdir()
        (user / ".gitconfig").write_text("[user]\n\tname = T\n\temail = t@example.com\n")
        # No variable of a card or a profile: the real `hermes kanban` writes the board of the temporary home.
        env = {key: value for key, value in os.environ.items()
               if not key.startswith(("HERMES_", "_HERMES_", "DISCORD_", "GIT_", "XDG_"))
               or key == "HERMES_DISABLE_LAZY_INSTALLS"}
        env.update(HOME=str(user), ISSUE_FLOW_GH_BIN=str(FIX / "gh"), FAKE_GH_LOG=str(self.tmp / "gh.log"))
        (FIX / "gh").chmod(0o755)
        repo = self.tmp / "widgets"
        for args in (["init", "-q", str(repo)], ["-C", str(repo), "commit", "-q", "--allow-empty", "-m", "init"],
                     ["-C", str(repo), "remote", "add", "origin", "https://github.com/acme/widgets.git"]):
            subprocess.run(["git", *args], env=env, check=True, capture_output=True)
        before = (other / "config.yaml").read_bytes()
        done = subprocess.run([sys.executable, str(SCRIPT), "--hermes-home", str(self.tmp), "add", "--slug", "widgets",
                               "--client", "acme", "--path", str(repo), "--discord-channel", CHANNEL],
                              capture_output=True, text=True, env=env, cwd=str(self.tmp))
        self.assertEqual(done.returncode, 0, done.stderr)
        self.assertEqual((other / "config.yaml").read_bytes(), before)
        config = self.config.read_text()
        self.assertIn(CHANNEL, config)
        # `-p default`: without it, `hermes config get` follows the other profile.
        get = lambda key: subprocess.run([self.hermes, "-p", "default", "config", "get", "--json", key],
                                         capture_output=True, text=True, env=dict(env, HERMES_HOME=str(self.tmp)))
        self.assertEqual([(r["name"], r["chat_id"], r["profile"]) for r in json.loads(
            get("gateway.profile_routes").stdout)], [("issue-flow-widgets", CHANNEL, "if-pm")])
        entry = json.loads(done.stdout)["project"]
        self.assertEqual(json.loads(get(f"discord.channel_prompts.{CHANNEL}").stdout), self.m.prompt_text(entry))
        self.assertEqual(json.loads(get("discord.free_response_channels").stdout), CHANNEL)

    def test_set_replace_remove_on_an_empty_profile(self):
        m = self.m
        text = m.prompt_text(self.entry())
        self.assertTrue(m.prompt_set(self.tmp, CHANNEL, text))
        self.assertRegex(self.config.read_text(), r"(?m)^    '" + CHANNEL + r"': \"This channel")
        self.assertEqual(self.get(f"discord.channel_prompts.{CHANNEL}"), text)   # a string key, the full text
        self.assertFalse(m.prompt_set(self.tmp, CHANNEL, text))                  # unchanged: no write
        newer = m.prompt_text(self.entry(client="globex"))
        self.assertTrue(m.prompt_set(self.tmp, CHANNEL, newer))
        self.assertEqual(self.get(f"discord.channel_prompts.{CHANNEL}"), newer)
        self.assertTrue(m.prompt_remove(self.tmp, CHANNEL))
        self.assertIsNone(self.get(f"discord.channel_prompts.{CHANNEL}"))
        self.assertFalse(m.prompt_remove(self.tmp, CHANNEL))

    def test_other_keys_comments_and_other_channels_survive(self):
        m = self.m
        self.hermes_run("set", "discord.require_mention", "false")
        self.hermes_run("set", "discord.channel_prompts.222", "second")
        self.hermes_run("set", "discord.channel_prompts.333", "multi\nline text")
        start = "# my notes\n" + self.config.read_text() + "# trailer\n"
        self.config.write_text(start)
        before = {k: self.get(k) for k in ("discord.require_mention", "discord.channel_prompts.222",
                                           "discord.channel_prompts.333")}
        self.assertEqual(before["discord.channel_prompts.333"], "multi\nline text")
        text = m.prompt_text(self.entry())
        m.prompt_set(self.tmp, CHANNEL, text)
        m.prompt_set(self.tmp, CHANNEL2, m.prompt_text(self.entry(slug="other")))
        m.prompt_set(self.tmp, CHANNEL, text + "\nMore.")
        m.prompt_remove(self.tmp, CHANNEL2)
        m.prompt_remove(self.tmp, CHANNEL)
        after = {k: self.get(k) for k in before}
        self.assertEqual(after, before)
        # The whole text that projects.py had to keep. Hermes can add its own keys after it.
        self.assertEqual(self.config.read_text()[:len(start)], start)

    def test_a_prompt_with_quotes_colons_and_unicode_round_trips(self):
        m = self.m
        text = m.prompt_text(self.entry(path="/srv/it's: \"odd\" # é 日本 😀/w"))
        m.prompt_set(self.tmp, CHANNEL, text)
        self.assertEqual(self.get(f"discord.channel_prompts.{CHANNEL}"), text)

    def test_discord_block_without_channel_prompts_and_with_an_empty_one(self):
        m = self.m
        for start in ("discord:\n  require_mention: false\n", "discord:\n  channel_prompts: {}\n"):
            self.config.write_text(start)
            text = m.prompt_text(self.entry())
            m.prompt_set(self.tmp, CHANNEL, text)
            self.assertEqual(self.get(f"discord.channel_prompts.{CHANNEL}"), text, start)
            m.prompt_remove(self.tmp, CHANNEL)
            self.assertIsNone(self.get(f"discord.channel_prompts.{CHANNEL}"))
            self.assertEqual(self.config.read_text().startswith("discord:"), True)

    def test_an_unknown_shape_is_refused_and_the_file_is_unchanged(self):
        start = "discord: {require_mention: false}\n"
        self.config.write_text(start)
        with self.assertRaises(self.m.ProjectsError):
            self.m.prompt_set(self.tmp, CHANNEL, "x")
        self.assertEqual(self.config.read_text(), start)

    def test_a_write_that_the_real_reader_does_not_return_is_rolled_back(self):
        start = "discord:\n  require_mention: false\n"
        self.config.write_text(start)
        with mock.patch.object(self.m, "edit_channel_prompt",
                               return_value=start + "  channel_prompts:\n    broken: [\n"):
            with self.assertRaises(self.m.ProjectsError):
                self.m.prompt_set(self.tmp, CHANNEL, "x")
        self.assertEqual(self.config.read_text(), start)


    # -- the second version: the route and the free-response channels (11.3) -----------------------

    def jget(self, key):
        r = self.hermes_run("get", "--json", key)
        return json.loads(r.stdout) if r.returncode == 0 else None

    def settings(self):
        return self.m.load_settings(self.tmp)[1]

    def bound_entry(self):
        return self.entry(discordChannel=CHANNEL)

    def test_the_cli_writes_a_list_of_mappings_and_keeps_comments_and_the_other_entries(self):
        other = {"name": "other", "platform": "discord", "guild_id": "1", "chat_id": "2", "profile": "foo"}
        self.config.write_text("# notes\nmodel: x   # keep\ngateway:\n  multiplex_profiles: true\n"
                               "  # routes\n  profile_routes:\n    - name: other\n      platform: discord\n"
                               "      guild_id: \"1\"\n      chat_id: \"2\"\n      profile: foo\n")
        mine = {"name": "issue-flow-widgets", "platform": "discord", "guild_id": "111111111111111111",
                "chat_id": CHANNEL, "profile": "if-pm"}
        self.assertTrue(self.m.route_change(self.tmp, "issue-flow-widgets", mine))
        self.assertEqual(self.jget("gateway.profile_routes"), [other, mine])
        text = self.config.read_text()
        self.assertTrue(text.startswith("# notes\nmodel: x   # keep\ngateway:\n  multiplex_profiles: true\n  # routes\n"))
        self.assertIn("      guild_id: \"1\"\n", text, "the other entry is written as it was")
        self.assertFalse(self.m.route_change(self.tmp, "issue-flow-widgets", mine), "unchanged: no write")
        changed = dict(mine, chat_id=CHANNEL2)
        self.assertTrue(self.m.route_change(self.tmp, "issue-flow-widgets", changed))
        self.assertEqual(self.jget("gateway.profile_routes"), [other, changed], "replaced in place")
        self.assertTrue(self.m.route_change(self.tmp, "issue-flow-widgets", None))
        self.assertEqual(self.jget("gateway.profile_routes"), [other])
        self.assertFalse(self.m.route_change(self.tmp, "issue-flow-widgets", None))

    def test_removing_the_last_route_unsets_the_key(self):
        mine = {"name": "issue-flow-widgets", "platform": "discord", "chat_id": CHANNEL, "profile": "if-pm"}
        self.m.route_change(self.tmp, "issue-flow-widgets", mine)
        self.m.route_change(self.tmp, "issue-flow-widgets", None)
        self.assertEqual(self.jget("gateway.profile_routes"), [], "after an unset `get` shows the default")
        self.assertNotIn("profile_routes", self.config.read_text())

    def test_a_route_the_gateway_would_parse_is_what_was_written(self):
        # gateway/profile_routing.py parse_profile_routes reads exactly these keys
        mine = {"name": "issue-flow-widgets", "platform": "discord", "guild_id": "111111111111111111",
                "chat_id": CHANNEL, "profile": "if-pm"}
        self.m.route_change(self.tmp, "issue-flow-widgets", mine)
        data = self.jget("gateway.profile_routes")[0]
        self.assertEqual(set(data), {"name", "platform", "guild_id", "chat_id", "profile"})
        self.assertTrue(all(isinstance(v, str) for v in data.values()), "ids are strings, not YAML integers")

    def test_the_cli_stores_a_comma_string_but_not_a_list_for_free_response_channels(self):
        self.hermes_run("set", "discord.free_response_channels", f"{CHANNEL},{CHANNEL2}")
        self.assertEqual(self.jget("discord.free_response_channels"), f"{CHANNEL},{CHANNEL2}")
        self.hermes_run("set", "discord.free_response_channels", CHANNEL)
        self.assertEqual(self.jget("discord.free_response_channels"), CHANNEL, "one id stays a string")
        self.hermes_run("set", "discord.free_response_channels", f"[{CHANNEL}, {CHANNEL2}]")
        self.assertEqual(self.jget("discord.free_response_channels"), f"[{CHANNEL}, {CHANNEL2}]",
                         "a list becomes a string: why a list is edited as text")

    def test_free_response_in_string_form_through_the_cli(self):
        m = self.m
        self.assertTrue(m.free_change(self.tmp, CHANNEL, True))
        self.assertEqual(self.jget("discord.free_response_channels"), CHANNEL)
        self.assertTrue(m.free_change(self.tmp, CHANNEL2, True))
        self.assertEqual(self.jget("discord.free_response_channels"), f"{CHANNEL},{CHANNEL2}")
        self.assertFalse(m.free_change(self.tmp, CHANNEL2, True))
        self.assertTrue(m.free_change(self.tmp, CHANNEL, False))
        self.assertEqual(self.jget("discord.free_response_channels"), CHANNEL2)
        self.assertTrue(m.free_change(self.tmp, CHANNEL2, False))
        self.assertEqual(self.jget("discord.free_response_channels"), "", "after an unset `get` shows the default")
        self.assertNotIn("free_response_channels", self.config.read_text())
        self.assertFalse(m.free_change(self.tmp, CHANNEL2, False))

    def test_free_response_in_list_form_stays_a_list(self):
        m = self.m
        start = "# mine\ndiscord:\n  require_mention: true\n  free_response_channels:\n    - 111\n    - '222'  # two\n  x: 1\n"
        self.config.write_text(start)
        self.assertTrue(m.free_change(self.tmp, CHANNEL, True))
        self.assertEqual(self.jget("discord.free_response_channels"), [111, "222", CHANNEL])
        self.assertTrue(m.free_change(self.tmp, CHANNEL, False))
        self.assertEqual(self.config.read_text(), start)
        flow = "discord:\n  free_response_channels: [111, '222']  # c\n"
        self.config.write_text(flow)
        m.free_change(self.tmp, CHANNEL, True)
        self.assertEqual(self.jget("discord.free_response_channels"), [111, "222", CHANNEL])
        m.free_change(self.tmp, CHANNEL, False)
        self.assertEqual(self.config.read_text(), flow)

    def test_a_list_edit_that_does_not_read_back_is_put_back(self):
        start = "discord:\n  free_response_channels:\n    - 111\n"
        self.config.write_text(start)
        with mock.patch.object(self.m, "edit_free_list", return_value="discord:\n  free_response_channels: [\n"):
            with self.assertRaises(self.m.ProjectsError):
                self.m.free_change(self.tmp, CHANNEL, True)
        self.assertEqual(self.config.read_text(), start)

    def test_bind_and_unbind_all_three_with_the_real_cli(self):
        m = self.m
        start = ("# my notes\nmodel: x\ngateway:\n  multiplex_profiles: true\ndiscord:\n  require_mention: false\n"
                 "  channel_prompts:\n    '222': keep me\n")
        self.config.write_text(start)
        entry = self.bound_entry()
        done = m.bind_channel(self.tmp, self.settings(), entry, "111111111111111111")
        self.assertEqual(done, {"route": True, "channelPrompt": True, "freeResponse": True})
        self.assertEqual(self.jget("gateway.profile_routes"), [
            {"name": "issue-flow-widgets", "platform": "discord", "guild_id": "111111111111111111",
             "chat_id": CHANNEL, "profile": "if-pm"}])
        self.assertEqual(self.get(f"discord.channel_prompts.{CHANNEL}"), m.prompt_text(entry))
        self.assertEqual(self.get("discord.channel_prompts.222"), "keep me")
        self.assertEqual(self.jget("discord.free_response_channels"), CHANNEL)
        self.assertEqual(m.bind_channel(self.tmp, self.settings(), entry, "111111111111111111"),
                         {"route": False, "channelPrompt": False, "freeResponse": False})
        done = m.unbind_channel(self.tmp, "widgets", CHANNEL)
        self.assertEqual(done, {"route": True, "channelPrompt": True, "freeResponse": True})
        self.assertEqual(self.jget("gateway.profile_routes"), [])
        self.assertEqual(self.jget("discord.free_response_channels"), "")
        self.assertIsNone(self.get(f"discord.channel_prompts.{CHANNEL}"))
        self.assertEqual(self.get("discord.channel_prompts.222"), "keep me")
        self.assertEqual(self.jget("discord.require_mention"), False)
        self.assertTrue(self.config.read_text().startswith("# my notes\nmodel: x\ngateway:\n  multiplex_profiles: true\n"))

    def test_a_failure_after_the_route_was_written_puts_the_whole_file_back(self):
        start = "# my notes\nmodel: x\ngateway:\n  multiplex_profiles: true\n"
        self.config.write_text(start)
        with mock.patch.object(self.m, "prompt_set", side_effect=self.m.ProjectsError("boom")):
            with self.assertRaises(self.m.ProjectsError) as caught:
                self.m.bind_channel(self.tmp, self.settings(), self.bound_entry(), None)
        self.assertIn("put back", str(caught.exception))
        self.assertEqual(self.config.read_text(), start)
        self.assertEqual(self.jget("gateway.profile_routes"), [])

    def test_a_route_that_does_not_read_back_is_an_error_and_the_file_is_put_back(self):
        start = "model: x\n"
        self.config.write_text(start)
        lie = [[], []]          # the list before the write, and the "read-back" after it
        with mock.patch.object(self.m, "routes_get", side_effect=lie):
            with self.assertRaises(self.m.ProjectsError) as caught:
                self.m.bind_channel(self.tmp, self.settings(), self.bound_entry(), None)
        self.assertIn("did not read back", str(caught.exception))
        self.assertEqual(self.config.read_text(), start)

    def test_a_top_level_profile_routes_is_refused_by_the_real_reader(self):
        self.config.write_text("profile_routes:\n  - name: a\n    platform: discord\n    chat_id: '1'\n    profile: p\n")
        with self.assertRaises(self.m.ProjectsError):
            self.m.route_change(self.tmp, "issue-flow-widgets", {"name": "issue-flow-widgets"})


# ---- spec review (contract 11.7) -------------------------------------------------------------

RENDERER = ROOT / "skills" / "project-planner" / "scripts" / "render-spec.py"
ACME_SPECS = Path.home() / "src" / "acme" / "widgets" / "docs" / "specs"      # read-only: only ever copied

SPEC_MD = """---
name: Widget Tracker
slug: widget-tracker
status: draft
created: 2026-08-16
html_generated: null
features:
  - id: intake
    file: features/01-intake.md
  - id: reports
    file: features/02-reports.md
pages:
  - id: plan
    file: pages/plan.md
---

# Widget Tracker

## Overview

The tracker records every widget. See [intake](features/01-intake.md), [the plan](pages/plan.md)
and the [mockup](mockups/board.html). Outside: [docs](https://example.org/docs) and [top](#overview).

## Architecture & stack

```mermaid
flowchart LR
  ui[Web UI] --> api[API]
```

```
# not a heading, inside a fence
```

## Assumptions

- one shop
"""
INTAKE_MD = """---
id: intake
feature: Widget intake
epic: Epic 0
status: planned
mockups: [mockups/board.html]
---

## Purpose

Receive a widget. Back to the [index](../spec.md).

## User flows

### Flow 1: `scan` a **widget**

#### Deep heading (h5 on the page, no review button)

##### Even deeper

## Purpose

A second heading with the same text keeps the id of the first.

## !!!

## Acceptance criteria
"""
REPORTS_MD = """---
id: reports
feature: Reports
epic: Epic 1
status: planned
---

## Purpose

See [intake](01-intake.md#purpose) and [the plan](../pages/plan.md).
"""
PLAN_MD = """---
id: plan
title: Implementation plan
---

## Order of work

1. foundation
"""
FAKE_MERMAID = "window.mermaid={initialize:function(){},note:'</script> and <!-- here'};\n"


def load_renderer(path):
    spec = importlib.util.spec_from_file_location("render_spec_under_test", path)
    module = importlib.util.module_from_spec(spec)
    keep, sys.dont_write_bytecode = sys.dont_write_bytecode, True
    try:
        spec.loader.exec_module(module)
    finally:
        sys.dont_write_bytecode = keep
    return module


OLD_TOOL_NAMES = {"cronjob": "cronjob_manage", "process": "process_manage"}   # the guards keep these on purpose

# Runs in the Python environment of the installed Hermes, with the home argv[1]. It prints what Hermes registers.
TOOLS_OF_HERMES = """
import json, os, sys
os.environ["HERMES_HOME"] = sys.argv[1]
import model_tools
from tools.registry import registry
from session_rules.tool_call_entries import LEGACY_TOOL_ALIASES
print(json.dumps({"names": registry.get_all_tool_names(), "old": LEGACY_TOOL_ALIASES}))
"""

# Registers the hooks of config.yaml as a gateway does, and then makes each call of argv[2].
CALLS_OF_HERMES = """
import json, os, sys
os.environ.update(HERMES_HOME=sys.argv[1], HERMES_GATEWAY_SESSION="1")   # without a gateway there is no cronjob_manage
import model_tools
from agent import shell_hooks
from hermes_cli.config import load_config
shell_hooks.register_from_config(load_config())
print(json.dumps([json.loads(model_tools.handle_function_call(name, args, task_id="t", session_id="test-session"))
                  for name, args in json.loads(sys.argv[2])]))
"""


@unittest.skipUnless(shutil.which("hermes"), "the real `hermes` CLI is not on PATH")
class RealHermesTools(unittest.TestCase):
    """Contract 12.193: the guards and their matchers, against the tools that the REAL Hermes registers.

    Each run has a temporary home. A rename of a tool in Hermes fails this class."""

    PLANNING = "issue-flow planning guard: %s. A planning room writes the plan only (idea.md, open-questions.md, docs/specs/). " \
               "It never builds: no code, no working prototype, no scaffold, no repository, no install, no deploy. Describe the " \
               "behaviour in the spec; a mockup is static HTML and CSS with no script. Building starts after the hand-off."
    READ_ONLY = "issue-flow read-only guard: %s. The checker never writes to the worktree, git or the forge; write scratch " \
                "files only under the directory from `mktemp -d`."

    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="guards-real-hermes-")).resolve()
        self.addCleanup(shutil.rmtree, self.tmp)
        self.hermes = Path(hermes_for_a_new_home())
        # No variable of a card: Hermes gives other tools to a worker, and the hook input names its card.
        self.env = {key: value for key, value in os.environ.items() if not key.startswith(("HERMES_", "_HERMES_"))}
        self.env.update(HERMES_DISABLE_LAZY_INSTALLS="1", PYTHONDONTWRITEBYTECODE="1")

    def python(self, code, *args):
        done = subprocess.run([self.hermes.parent / "python", "-B", "-c", code, *args], capture_output=True,
                              text=True, env=self.env, cwd=str(self.tmp))
        self.assertEqual(done.returncode, 0, done.stderr)
        return json.loads(done.stdout.splitlines()[-1])

    def matcher(self, key):
        return re.search(rf"^{key}='([^']+)'", (ROOT / "install.sh").read_text(encoding="utf-8"), re.M)[1]

    def guard(self, name):
        spec = importlib.util.spec_from_file_location("guard_for_the_real_hermes", ROOT / "hooks" / name)
        module = importlib.util.module_from_spec(spec)
        with mock.patch.object(sys, "dont_write_bytecode", True):
            spec.loader.exec_module(module)
        return module

    def profile(self, role, guard, matcher):
        """A profile with the guard and its entry. The session of `hermes hooks test` is a room turn in it."""
        home = self.tmp / "profiles" / role
        (home / "hooks").mkdir(parents=True)
        for name in ("readonly-guard.py", "planning-guard.py"):
            shutil.copy2(ROOT / "hooks" / name, home / "hooks" / name)
        command = f"{sys.executable} {home / 'hooks' / guard}"
        (home / "config.yaml").write_text(json.dumps({"hooks": {"pre_tool_call": [
            {"matcher": matcher, "command": command, "timeout": 30, "fail_closed": True}]}}))
        # An approval as an older install has it: Hermes stores the event and the command, and no matcher.
        (home / "shell-hooks-allowlist.json").write_text(json.dumps({"approvals": [
            {"event": "pre_tool_call", "command": command, "approved_at": "2026-12-26T14:00:00Z", "script_mtime_at_approval": None}]}))
        with contextlib.closing(sqlite3.connect(home / "state.db")) as con, con:
            con.execute("CREATE TABLE sessions (id TEXT PRIMARY KEY, source TEXT)")
            con.execute("INSERT INTO sessions VALUES ('test-session', 'bot_room')")
        return home

    def hooks_test(self, home, tool, args=None):
        """What `hermes hooks test` prints for the answer of the guard, or None when no guard runs."""
        more = []
        if args is not None:
            (self.tmp / "payload.json").write_text(json.dumps({"args": args}))
            more = ["--payload-file", str(self.tmp / "payload.json")]
        done = subprocess.run([self.hermes, "hooks", "test", "pre_tool_call", "--for-tool", tool, *more], capture_output=True,
                              text=True, env=dict(self.env, HERMES_HOME=str(home)), cwd=str(self.tmp))
        self.assertEqual(done.returncode, 0, done.stderr)
        if "No shell hooks configured for event: pre_tool_call" in done.stdout:
            return None
        return json.loads(re.search(r"parsed \(Hermes wire shape\): (.*)", done.stdout)[1])

    def test_each_name_in_a_matcher_and_in_a_guard_is_a_tool_of_hermes(self):
        hermes = self.python(TOOLS_OF_HERMES, str(self.tmp / "home"))
        readonly, planning = self.guard("readonly-guard.py"), self.guard("planning-guard.py")
        for where, names in (
                ("GUARD_MATCHER", self.matcher("GUARD_MATCHER").split("|")),
                ("PLANNING_MATCHER", self.matcher("PLANNING_MATCHER").split("|")),
                ("readonly-guard.py", readonly.GUARDED_TOOLS),
                ("planning-guard.py", planning.CHECKED_TOOLS | set(planning.BLOCKED_TOOLS) | planning.BOARD_TOOLS
                 | planning.BOARD_READ_TOOLS)):
            with self.subTest(where):
                self.assertEqual(sorted(set(names) - set(OLD_TOOL_NAMES) - set(hermes["names"])), [])
        for old, new in OLD_TOOL_NAMES.items():
            self.assertEqual(hermes["old"].get(old), new)
            self.assertNotIn(old, hermes["names"])

    def test_each_board_tool_of_hermes_is_in_one_of_the_two_lists_of_the_planning_guard(self):
        """Contract 12.201: a new `kanban_*` tool of Hermes fails here until somebody decides what it does."""
        board = {name for name in self.python(TOOLS_OF_HERMES, str(self.tmp / "home"))["names"] if name.startswith("kanban_")}
        planning = self.guard("planning-guard.py")
        self.assertEqual(sorted(board - planning.BOARD_TOOLS - planning.BOARD_READ_TOOLS), [])
        self.assertEqual(sorted(planning.BOARD_TOOLS & planning.BOARD_READ_TOOLS), [])

    def test_the_guards_fire_for_the_board_and_account_tools(self):
        home = self.profile("if-pm", "planning-guard.py", self.matcher("PLANNING_MATCHER"))
        connection = "manage_connections install changes the accounts or servers of this machine"
        for tool, args, reason in (
                ("kanban_create", None, "kanban_create changes a board, and a planning room starts no work"),
                ("manage_connections", {"action": "install"}, connection)):
            with self.subTest(tool):
                self.assertEqual(self.hooks_test(home, tool, args), {"action": "block", "message": self.PLANNING % reason})
        self.assertIsNone(self.hooks_test(home, "kanban_show"))
        home = self.profile("if-qa", "readonly-guard.py", self.matcher("GUARD_MATCHER"))
        self.assertEqual(self.hooks_test(home, "manage_connections", {"action": "install"}),
                         {"action": "block", "message": self.READ_ONLY % connection})
        self.assertIsNone(self.hooks_test(home, "kanban_complete"))

    def test_the_planning_guard_fires_for_the_tools_of_hermes_1_1_2(self):
        home = self.profile("if-pm", "planning-guard.py", self.matcher("PLANNING_MATCHER"))
        for tool, args, reason in (
                ("cronjob_manage", None, "cronjob_manage is blocked in a planning room: cronjob_manage schedules work outside the room"),
                ("browser_exec", None, "browser_exec is blocked in a planning room: browser_exec runs code this guard cannot inspect"),
                ("process_manage", {"action": "submit"},
                 "process_manage submit sends input to a program that this guard cannot inspect")):
            with self.subTest(tool):
                self.assertEqual(self.hooks_test(home, tool, args), {"action": "block", "message": self.PLANNING % reason})

    def test_the_read_only_guard_fires_for_the_tools_of_hermes_1_1_2(self):
        home = self.profile("if-qa", "readonly-guard.py", self.matcher("GUARD_MATCHER"))
        for tool, args, reason in (
                ("cronjob_manage", None, "cronjob_manage is blocked on a read-only role: cronjob_manage schedules work outside the card"),
                ("browser_exec", None, "browser_exec is blocked on a read-only role: browser_exec runs code this guard cannot inspect"),
                ("process_manage", {"action": "write"},
                 "process_manage write sends input to a program that this guard cannot inspect")):
            with self.subTest(tool):
                self.assertEqual(self.hooks_test(home, tool, args), {"action": "block", "message": self.READ_ONLY % reason})

    def test_the_older_matcher_lets_the_new_name_pass(self):
        home = self.profile("if-pm", "planning-guard.py", "terminal|write_file|patch|execute_code|skill_manage|delegate_task|cronjob")
        self.assertIsNone(self.hooks_test(home, "cronjob_manage"))

    def test_a_call_gives_the_guard_the_name_of_the_real_tool(self):
        """The bridge `tool_call` and an old name do not hide a tool. The approval of the older entry is enough."""
        home = self.profile("if-pm", "planning-guard.py", self.matcher("PLANNING_MATCHER"))
        listing = {"action": "list"}
        answers = self.python(CALLS_OF_HERMES, str(home), json.dumps([
            ["cronjob_manage", listing], ["cronjob", listing],
            ["tool_call", {"calls": [{"name": "cronjob_manage", "arguments": listing}]}],
            ["process", {"action": "submit", "session_id": "p", "data": "x"}]]))
        schedule = self.PLANNING % "cronjob_manage is blocked in a planning room: cronjob_manage schedules work outside the room"
        self.assertEqual(answers, [{"error": schedule}] * 3 + [
            {"error": self.PLANNING % "process_manage submit sends input to a program that this guard cannot inspect"}])


@unittest.skipUnless(shutil.which("hermes"), "the real `hermes` CLI is not on PATH")
class CardNotice(unittest.TestCase):
    """Contract 12.168: the notice of a card goes to the chat that created it. The REAL Hermes creates the card, on a
    board of a new home. HOME is a new folder too, because Hermes takes the live boards for a home below ~/.hermes."""

    OFFICE, PROJECT = CHANNEL, CHANNEL2

    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="card-notice-")).resolve()
        self.addCleanup(shutil.rmtree, self.tmp)
        self.home, user = self.tmp / "home", self.tmp / "user"
        self.home.mkdir()
        user.mkdir()
        (self.home / "marker-of-the-test").write_text("")
        self.hermes = Path(hermes_for_a_new_home())
        self.env = {"PATH": os.environ["PATH"], "HOME": str(user), "HERMES_HOME": str(self.home),
                    "HERMES_DISABLE_LAZY_INSTALLS": "1", "PYTHONDONTWRITEBYTECODE": "1"}

    def create(self, **session):
        r = subprocess.run([str(self.hermes.with_name("python")), str(FIX / "card_notice.py"), hermes_source()],
                           capture_output=True, text=True, env={**self.env, **session}, cwd=self.tmp)
        self.assertEqual(r.returncode, 0, r.stderr)
        return json.loads(r.stdout.splitlines()[-1])

    def kanban(self, *args):
        r = subprocess.run([str(self.hermes), "kanban", *args], capture_output=True, text=True, env=self.env, cwd=self.tmp)
        self.assertEqual(r.returncode, 0, r.stderr)
        return r.stdout

    def test_the_notice_of_a_card_goes_to_the_chat_that_created_it(self):
        out = self.create(HERMES_SESSION_PLATFORM="discord", HERMES_SESSION_CHAT_ID=self.OFFICE)
        self.assertEqual((out["subscribed"], out["chats"]), (True, [["discord", self.OFFICE, "notify+wake"]]))
        # The tool has no parameter that names another chat.
        self.assertEqual([], [name for name in out["parameters"] if re.search("notif|subscri|chat|channel|deliver", name)])
        # The two commands of the contract move the notices of this one card.
        self.kanban("notify-subscribe", out["card"], "--platform", "discord", "--chat-id", self.PROJECT,
                    "--chat-type", "channel", "--notifier-profile", "if-pm")
        self.kanban("notify-unsubscribe", out["card"], "--platform", "discord", "--chat-id", self.OFFICE)
        self.assertEqual([(s["chat_id"], s["notifier_profile"], s["delivery_mode"])
                          for s in json.loads(self.kanban("notify-list", out["card"], "--json"))],
                         [(self.PROJECT, "if-pm", "notify")])

    def test_a_card_that_no_chat_created_has_no_notice(self):
        out = self.create()
        self.assertEqual((out["subscribed"], out["chats"]), (False, []))


@unittest.skipUnless(shutil.which("hermes"), "the real `hermes` CLI is not on PATH")
class CardHold(unittest.TestCase):
    """Contract 12.195: `cards.py` reads a hold that the REAL Hermes wrote. The dispatcher of Hermes makes one
    `rate_limit_cooldown` or `blocker_auth` on a board of a new home. No provider, no worker client and no gateway
    starts."""

    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="card-hold-")).resolve()
        self.addCleanup(shutil.rmtree, self.tmp)
        home, user = self.tmp / "home", self.tmp / "user"
        (home / "profiles" / "if-worker").mkdir(parents=True)
        user.mkdir()
        (home / "marker-of-the-test").write_text("")
        (home / "profiles" / "if-worker" / "config.yaml").write_text("")
        self.hermes = Path(hermes_for_a_new_home())
        # No HERMES_KANBAN_* of the shell. A grace of 0 lets the second tick read the end of the worker.
        self.env = {"PATH": os.environ["PATH"], "HOME": str(user), "HERMES_HOME": str(home),
                    "HERMES_DISABLE_LAZY_INSTALLS": "1", "PYTHONDONTWRITEBYTECODE": "1",
                    "HERMES_KANBAN_CRASH_GRACE_SECONDS": "0", "ISSUE_FLOW_HERMES_BIN": str(self.hermes)}

    def run_json(self, *argv):
        r = subprocess.run(argv, capture_output=True, text=True, env=self.env, cwd=self.tmp)
        self.assertEqual(r.returncode, 0, r.stderr)
        return r.stdout.splitlines()[-1]

    def fixture(self, name, *args):
        """Run a script of `tests/fixtures/cards` with the Python and the source of Hermes."""
        return self.run_json(str(self.hermes.with_name("python")), str(ROOT / "tests" / "fixtures" / "cards" / name),
                             hermes_source(), "quota", *args)

    def cards(self, *args):
        return [sys.executable, str(ROOT / "skills" / "issue-flow-pm" / "scripts" / "cards.py"), "--project", str(self.tmp), "--board", "quota", *args]

    def check(self, resets, until):
        card = self.fixture("quota_card.py", resets)
        out = json.loads(self.run_json(*self.cards("wait", "--card", card, "--timeout", "0")))
        self.assertIsInstance(out.pop("waited"), int)
        self.assertEqual(out, {"reason": "held", "parked": [], "seen": "", "cards": [
            {"id": card, "status": "ready", "title": "#19 demo", "ready": False, "held": True,
             "heldReason": "rate_limit_cooldown", **until}]})
        r = subprocess.run(self.cards("requeue", "--card", card), capture_output=True, text=True,
                           env=self.env, cwd=self.tmp)
        self.assertEqual((r.returncode, r.stdout, r.stderr), (1, "", f"cards.py: requeue: card {card} is held by "
                         "Hermes: rate_limit_cooldown; requeue does not lift it\n"))

    def test_wait_names_a_quota_and_the_time_of_the_provider(self):
        resets = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(time.time() + 7200))
        self.check(resets, {"heldUntil": resets})

    def test_wait_names_a_quota_without_a_time(self):
        self.check("", {})

    def check_switch(self, old, new):
        """Contract 12.202. `old` and `new` are (model, provider). The forge is the fake `gh` of the tests."""
        forge, state = ROOT / "tests" / "fixtures" / "forge", self.tmp / "gh.json"
        self.env.update(ISSUE_FLOW_GH_BIN=str(forge / "gh"), FAKE_STATE=str(state), FAKE_LOG=str(self.tmp / "gh.log"))
        (self.tmp / ".issue-flow.json").write_text('{"forge": {"type": "github"}}')
        (self.tmp / ".issue-flow.hermes.json").write_text(json.dumps({
            "modelStrong": "m-strong", "designWorker": {"model": "g-design", "provider": "g-vendor"}, "quotaSwitch": True}))
        state.write_text('{"labels": [], "comments": []}')
        resets = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(time.time() + 7200))
        card = self.fixture("quota_card.py", resets, json.dumps({
            "body": "branch: issue/19-demo", "model_override": old[0], "provider_override": old[1]}))
        self.assertEqual(json.loads(self.fixture("login_card.py", "look")),
                         {"held": [[card, "rate_limit_cooldown"]], "would_start": []})
        self.assertEqual(json.loads(self.run_json(*self.cards("quota-switch", "--card", card))), {
            "card": card, "issue": 19, "model": new[0], "provider": new[1],
            "previousModel": old[0], "previousProvider": old[1]})
        here, there = old[1] or "the main provider", new[1] or "the main provider"
        self.assertEqual([c["body"] for c in json.loads(state.read_text())["comments"]], [
            f"quota switch: from {old[0]} on {here} to {new[0]} on {there}; the quota of {here} is empty until "
            f"{resets}\n\ncard: {card}\nbranch: issue/19-demo\nruns: 1\nprovider: {there}"])
        self.assertEqual(json.loads(self.fixture("login_card.py", "look")), {"held": [], "would_start": [card]})
        shown = subprocess.run([str(self.hermes), "kanban", "--board", "quota", "show", card, "--json"],
                               capture_output=True, text=True, env=self.env, cwd=self.tmp)
        task = json.loads(shown.stdout)["task"]
        self.assertEqual((task["status"], task["model_override"], task["provider_override"]), ("ready", *new))

    def test_quota_switch_to_the_design_model_ends_the_hold(self):
        self.check_switch(("m-std", None), ("g-design", "g-vendor"))

    def test_quota_switch_to_the_main_provider_ends_the_hold(self):
        self.check_switch(("g-design", "g-vendor"), ("m-strong", None))

    def test_requeue_lifts_a_failed_login(self):
        card = self.fixture("login_card.py", "make")
        out = json.loads(self.run_json(*self.cards("wait", "--card", card, "--timeout", "0")))
        self.assertIsInstance(out.pop("waited"), int)
        self.assertEqual(out, {"reason": "held", "parked": [], "seen": "", "cards": [
            {"id": card, "status": "ready", "title": "#19 demo", "ready": False, "held": True,
             "heldReason": "blocker_auth"}]})
        self.assertEqual(json.loads(self.fixture("login_card.py", "look")),
                         {"held": [[card, "blocker_auth"]], "would_start": []})
        self.assertEqual(json.loads(self.run_json(*self.cards("requeue", "--card", card))),
                         {"card": card, "requeued": True})
        self.assertEqual(json.loads(self.fixture("login_card.py", "look")), {"held": [], "would_start": [card]})


@unittest.skipUnless(shutil.which("hermes"), "the real `hermes` CLI is not on PATH")
class VerifyCardWorkspace(unittest.TestCase):
    """Contract 12.204: the card of `cards.py verify` on a board that is bound to a project. The REAL Hermes creates
    the card and its workspace in a new home. No worker, no provider and no gateway starts."""

    BOARD, URL, SHA = "bound", "https://example.invalid/app", "0123456789abcdef0123456789abcdef01234567"

    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="verify-workspace-")).resolve()
        self.addCleanup(shutil.rmtree, self.tmp)
        self.home, self.repo, user = self.tmp / "home", self.tmp / "repo", self.tmp / "user"
        (self.home / "profiles" / "if-verifier").mkdir(parents=True)
        (self.home / "profiles" / "if-verifier" / "config.yaml").write_text("")
        (self.home / "marker-of-the-test").write_text("")
        self.repo.mkdir()
        user.mkdir()
        self.hermes = Path(hermes_for_a_new_home())
        # No HERMES_KANBAN_* of the shell.
        self.env = {"PATH": os.environ["PATH"], "HOME": str(user), "HERMES_HOME": str(self.home),
                    "HERMES_DISABLE_LAZY_INSTALLS": "1", "PYTHONDONTWRITEBYTECODE": "1",
                    "ISSUE_FLOW_HERMES_BIN": str(self.hermes)}
        self.run_ok("git", "init", "-q", "-b", "main", str(self.repo))
        self.run_ok("git", "-C", str(self.repo), "-c", "user.name=T", "-c", "user.email=t@example.com", "commit", "-q",
                    "--allow-empty", "-m", "first")
        self.project = json.loads(self.fixture("bind", str(self.repo)))

    def run_ok(self, *argv):
        r = subprocess.run(argv, capture_output=True, text=True, env=self.env, cwd=self.tmp)
        self.assertEqual(r.returncode, 0, r.stderr)
        return r.stdout.strip()

    def fixture(self, *step):
        return self.run_ok(str(self.hermes.with_name("python")), str(ROOT / "tests" / "fixtures" / "cards" / "bound_board.py"),
                           hermes_source(), self.BOARD, *step).splitlines()[-1]

    def trees_and_branches(self):
        trees = [line.removeprefix("worktree ") for line in
                 self.run_ok("git", "-C", str(self.repo), "worktree", "list", "--porcelain").splitlines()
                 if line.startswith("worktree ")]
        return trees, self.run_ok("git", "-C", str(self.repo), "branch", "--format=%(refname:short)").splitlines()

    def test_the_card_of_verify_gets_no_worktree(self):
        brief = self.tmp / "brief.md"
        brief.write_text(f"verify the deploy at {self.URL}\n")
        card = json.loads(self.run_ok(
            sys.executable, str(ROOT / "skills" / "issue-flow-pm" / "scripts" / "cards.py"), "--project", str(self.repo),
            "--board", self.BOARD, "verify", "--issue", "19", "--sha", self.SHA, "--url", self.URL,
            "--brief-file", str(brief), "--model", "m"))["card"]
        scratch = self.home / "kanban" / "boards" / self.BOARD / "workspaces" / card
        self.assertEqual(json.loads(self.fixture("dispatch")), [
            {"card": card, "kind": "scratch", "workspace": str(scratch), "branch": None, "project": None}])
        self.assertEqual(self.trees_and_branches(), ([str(self.repo)], ["main"]))

    def test_a_card_without_the_flag_gets_a_worktree_on_this_board(self):
        """The control of the test above: the board is bound, and Hermes gives such a card a worktree."""
        card = json.loads(self.run_ok(str(self.hermes), "kanban", "--board", self.BOARD, "create", "verify #19",
                                      "--assignee", "if-verifier", "--json"))["id"]
        tree, branch = str(self.repo / ".worktrees" / card), f"demo/{card}-verify-19"
        self.assertEqual(json.loads(self.fixture("dispatch")), [
            {"card": card, "kind": "worktree", "workspace": tree, "branch": branch, "project": self.project}])
        self.assertEqual(self.trees_and_branches(), ([str(self.repo), tree], [branch, "main"]))


class SpecBase(Base):
    """A project whose clone holds a small spec package, rendered by a copy of the real render-spec.py."""

    def setUp(self):
        super().setUp()
        quiet = warnings.catch_warnings()           # render-spec.py's parser leaves its file to the garbage collector
        quiet.__enter__()
        self.addCleanup(quiet.__exit__, None, None, None)
        warnings.simplefilter("ignore", ResourceWarning)
        self.repo = self.tmp / "clone"
        self.specs = self.repo / "docs" / "specs"
        self.build_package()
        self.write_registry(self.repo)

    def write_registry(self, path, slug="widgets"):
        self.registry.parent.mkdir(parents=True, exist_ok=True)
        self.registry.write_text(json.dumps({"version": 1, "projects": [
            {"slug": slug, "client": "acme", "path": str(path), "board": "if-" + slug,
             "forge": {"type": "github", "owner": "acme", "repo": slug}, "discordChannel": None,
             "notifyTarget": None, "addedAt": "2026-12-02T00:00:00Z"}]}))

    def build_package(self, render=True):
        files = {"spec.md": SPEC_MD, "features/01-intake.md": INTAKE_MD, "features/02-reports.md": REPORTS_MD,
                 "pages/plan.md": PLAN_MD}
        for rel, text in files.items():
            (self.specs / rel).parent.mkdir(parents=True, exist_ok=True)
            (self.specs / rel).write_text(text, encoding="utf-8")
        (self.specs / "assets").mkdir(exist_ok=True)
        (self.specs / "assets" / "mermaid.min.js").write_text(FAKE_MERMAID)
        (self.specs / "mockups").mkdir(exist_ok=True)
        (self.specs / "mockups" / "board.html").write_text(
            '<!doctype html><html><head><title>Board</title><link rel="stylesheet" href="board.css"></head>'
            '<body><img src="logo.png" alt="logo"><a href="../spec.html#top" target="_blank">index</a>'
            '<script src="board.js"></script></body></html>')
        shutil.copy2(RENDERER, self.specs / "render-spec.py")
        if render:
            self.render()

    def render(self):
        r = subprocess.run([sys.executable, "-B", str(self.specs / "render-spec.py")], capture_output=True, text=True,
                           cwd=str(self.tmp), env=dict(self.env, PYTHONDONTWRITEBYTECODE="1"))
        self.assertEqual(r.returncode, 0, r.stderr)

    def show(self):
        return self.ok("spec", "show", "--slug", "widgets")

    def page(self, path):
        return self.ok("spec", "page", "--slug", "widgets", "--path", path)

    def comment(self, page, text, section=None, author=None):
        args = ["spec", "comment", "--slug", "widgets", "--page", page, f"--text={text}"]
        if section:
            args += ["--section", section]
        if author:
            args += ["--author", author]
        return self.ok(*args)

    def review(self):
        return self.specs / "review-comments.md"

    def real_parser(self):
        """The renderer copy of this package, imported: its own parser functions read this package's file."""
        module = load_renderer(self.specs / "render-spec.py")
        self.assertEqual(module.REVIEW_FILE, str(self.review()))
        return module


class SpecDiscovery(SpecBase):
    def test_show_lists_the_package_in_reading_order(self):
        out = self.show()
        self.assertEqual((out["exists"], out["status"], out["title"], out["rendered"], out["stale"]),
                         (True, "draft", "Widget Tracker", True, False))
        self.assertEqual([(p["path"], p["id"], p["kind"], p["title"]) for p in out["pages"]], [
            ("spec.html", "index", "index", "Widget Tracker"),
            ("html/feature-intake.html", "feature-intake", "feature", "Widget intake"),
            ("html/feature-reports.html", "feature-reports", "feature", "Reports"),
            ("html/page-plan.html", "page-plan", "page", "Implementation plan"),
            ("mockups/board.html", None, "mockup", "board.html")])
        self.assertTrue(all(p["rendered"] for p in out["pages"]))
        self.assertEqual((out["comments"], out["open"], out["commentsError"], out["warnings"]), ([], 0, None, []))

    def test_no_spec_md_is_not_an_error(self):
        (self.specs / "spec.md").unlink()
        out = self.show()
        self.assertEqual((out["exists"], out["pages"], out["comments"], out["open"]), (False, [], [], 0))
        self.write_registry(self.tmp / "nowhere")
        self.assertFalse(self.show()["exists"])

    def test_an_unknown_project_is_an_error(self):
        self.fails("spec", "show", "--slug", "nobody", text="no project with slug")

    def test_not_rendered_and_a_page_that_is_missing(self):
        (self.specs / "html" / "feature-reports.html").unlink()
        out = self.show()
        self.assertEqual([p["rendered"] for p in out["pages"]], [True, True, False, True, True])
        self.assertTrue(out["stale"], "a listed page that was never rendered is older than the markdown")
        (self.specs / "spec.html").unlink()
        out = self.show()
        self.assertEqual((out["rendered"], out["stale"]), (False, False))

    def test_a_listed_file_that_is_missing_or_a_link_is_skipped_with_a_warning(self):
        (self.specs / "features" / "02-reports.md").unlink()
        outside = self.tmp / "outside.md"
        outside.write_text("---\nid: pages-link\n---\n## Secret\n")
        (self.specs / "pages" / "plan.md").unlink()
        (self.specs / "pages" / "plan.md").symlink_to(outside)
        out = self.show()
        self.assertEqual([p["id"] for p in out["pages"]], ["index", "feature-intake", None])
        self.assertEqual(len(out["warnings"]), 2)
        self.assertTrue(any("02-reports.md does not exist" in w for w in out["warnings"]))
        self.assertTrue(any("symbolic link" in w for w in out["warnings"]))
        self.assertNotIn("Secret", json.dumps(out))

    def test_stale_compares_markdown_with_the_rendered_pages(self):
        self.assertFalse(self.show()["stale"], "a fresh render: spec.md is stamped milliseconds after the pages")
        newest = max(p.stat().st_mtime for p in (self.specs / "html").glob("*.html"))
        os.utime(self.specs / "features" / "01-intake.md", (newest + 1, newest + 1))
        self.assertFalse(self.show()["stale"], "within the two seconds of slack")
        os.utime(self.specs / "features" / "01-intake.md", (newest + 10, newest + 10))
        self.assertTrue(self.show()["stale"])
        os.utime(self.specs / "features" / "01-intake.md", None)        # edited just now
        time.sleep(0.05)
        self.render()
        self.assertFalse(self.show()["stale"])
        os.utime(self.specs / "spec.md", (newest + 1000, newest + 1000))
        self.assertTrue(self.show()["stale"])

    def test_writing_a_comment_does_not_make_the_site_stale(self):
        self.comment("index", "A comment.")
        self.assertFalse(self.show()["stale"])

    def test_sections_are_the_ids_the_rendered_pages_use_for_their_headings(self):
        for page in self.show()["pages"]:
            if page["kind"] == "mockup":
                self.assertEqual(page["sections"], [])
                continue
            self.assertEqual([s["id"] for s in page["sections"]], self.rendered_ids(page["path"]), page["path"])
        by_path = {p["path"]: p["sections"] for p in self.show()["pages"]}
        self.assertEqual([s["id"] for s in by_path["spec.html"]],
                         ["page-title", "widget-tracker", "overview", "architecture-stack", "assumptions"])
        intake = by_path["html/feature-intake.html"]
        self.assertEqual([s["id"] for s in intake],
                         ["page-title", "intake-purpose", "intake-user-flows", "intake-flow-1-scan-a-widget", "intake-",
                          "intake-acceptance-criteria"], "h5 and h6 have no review button, the second Purpose repeats an id")
        self.assertEqual({s["id"]: s["title"] for s in intake}["intake-flow-1-scan-a-widget"], "Flow 1: scan a widget")
        self.assertEqual(intake[0]["title"], "Feature: Widget intake")
        self.assertEqual(by_path["spec.html"][0]["title"], "Widget Tracker")
        self.assertEqual(by_path["html/page-plan.html"][0]["title"], "Implementation plan")

    def rendered_ids(self, path):
        """What the review layer sees on the rendered page: the id of every h1 to h4 inside <main> that has one;
        the first <h1> of <main> gets `page-title` from the layer's script when it has none."""
        from html.parser import HTMLParser

        found = []

        class Walk(HTMLParser):
            inside = False
            first_h1 = True

            def handle_starttag(self, tag, attrs):
                attrs = dict(attrs)
                if tag == "main":
                    self.inside = True
                if self.inside and tag in ("h1", "h2", "h3", "h4"):
                    ident = attrs.get("id")
                    if tag == "h1" and self.first_h1:
                        ident = ident or "page-title"
                    if tag == "h1":
                        self.first_h1 = False
                    if ident is not None and ident not in found:
                        found.append(ident)

        Walk().feed((self.specs / path).read_text(encoding="utf-8"))
        return [i for i in found if i]

    @unittest.skipUnless(ACME_SPECS.is_dir(), "the acme package is not on this machine")
    def test_the_ids_match_the_rendered_pages_of_a_real_package(self):
        copy = self.tmp / "acme-copy"
        shutil.copytree(ACME_SPECS, copy / "docs" / "specs")
        shutil.copy2(RENDERER, copy / "docs" / "specs" / "render-spec.py")
        r = subprocess.run([sys.executable, "-B", str(copy / "docs" / "specs" / "render-spec.py")],
                           capture_output=True, text=True, env=dict(self.env, PYTHONDONTWRITEBYTECODE="1"))
        self.assertEqual(r.returncode, 0, r.stderr)
        self.write_registry(copy)
        saved = self.specs
        self.specs = copy / "docs" / "specs"
        try:
            pages = [p for p in self.show()["pages"] if p["kind"] != "mockup"]
            self.assertGreaterEqual(len(pages), 4)
            checked = 0
            for page in pages:
                self.assertEqual([s["id"] for s in page["sections"]], self.rendered_ids(page["path"]), page["path"])
                checked += len(page["sections"])
            self.assertGreater(checked, 40)
        finally:
            self.specs = saved


class SpecPageConfinement(SpecBase):
    def refused(self, path, text):
        return self.fails("spec", "page", "--slug", "widgets", "--path", path, text=text)

    def test_a_path_that_leaves_the_folder(self):
        self.refused("../review.html", "parent segment")
        self.refused("html/../spec.html", "parent segment")
        self.refused("/etc/hosts.html", "absolute")
        (self.tmp / "clone" / "docs" / "other.html").write_text("<p>other</p>")
        self.refused("../other.html", "parent segment")
        self.refused("", "is not valid")
        self.refused("html\\feature-intake.html", "is not valid")

    def test_a_symbolic_link_at_any_level(self):
        secret = self.tmp / "secret.html"
        secret.write_text("<p>SECRET</p>")
        (self.specs / "html" / "linked.html").symlink_to(secret)
        err = self.refused("html/linked.html", "symbolic link")
        self.assertNotIn("SECRET", err)
        outside = self.tmp / "outside-dir"
        outside.mkdir()
        (outside / "page.html").write_text("<p>SECRET</p>")
        (self.specs / "linkdir").symlink_to(outside)
        self.refused("linkdir/page.html", "symbolic link")
        (self.specs / "linkdir.html").symlink_to(outside)                # a link to a directory, named like a page
        self.refused("linkdir.html", "symbolic link")
        (self.specs / "inside.html").symlink_to(self.specs / "spec.html")       # even a link that stays inside
        self.refused("inside.html", "symbolic link")

    def test_docs_or_specs_that_is_a_link(self):
        moved = self.tmp / "moved-specs"
        self.specs.rename(moved)
        self.specs.symlink_to(moved)
        self.refused("spec.html", "symbolic link")
        self.assertFalse(self.show()["exists"], "a linked docs/specs is treated as no spec")

    def test_a_directory_a_non_html_file_a_missing_file_an_oversized_file(self):
        (self.specs / "folder.html").mkdir()
        self.refused("folder.html", "not a regular file")
        self.refused("html", "only .html files are served")
        self.refused("spec.md", "only .html files are served")
        self.refused("assets/mermaid.min.js", "only .html files are served")
        self.refused("html/nothing.html", "no such file")
        (self.specs / "big.html").write_bytes(b"<p>" + b"x" * (8 * 1024 * 1024))
        self.refused("big.html", "larger than 8 MiB")
        (self.specs / "limit.html").write_bytes(b"x" * (8 * 1024 * 1024))
        self.assertEqual(len(self.page("limit.html")["html"]), 8 * 1024 * 1024, "exactly 8 MiB is allowed")

    def test_a_fifo_is_not_a_regular_file_and_does_not_hang(self):
        os.mkfifo(self.specs / "pipe.html")
        self.refused("pipe.html", "not a regular file")

    def test_the_path_is_normalised_in_the_answer(self):
        self.assertEqual(self.page("./html//feature-intake.html")["path"], "html/feature-intake.html")


class SpecPageDocument(SpecBase):
    def source(self, rel):
        return (self.specs / rel).read_text(encoding="utf-8")

    def test_a_rendered_page_changes_in_exactly_the_documented_places(self):
        module = self.real_parser()
        rel = "html/feature-reports.html"
        original = self.source(rel)
        out = self.page(rel)
        self.assertEqual(out["warnings"], [])
        asset = FAKE_MERMAID.replace("</script", "<\\/script").replace("<!--", "<\\!--")
        expected = original.replace(f"<script>{module.REVIEW_JS}</script>", "")
        expected = expected.replace('<script src="../assets/mermaid.min.js"></script>', f"<script>{asset}</script>")
        expected = expected.replace("</head>", '<style id="ifp-spec-hide-review">#rv-drawer,#rv-toggle,.rv-add,.rv-comment'
                                    "{display:none !important}body.rv-open .layout{padding-right:0 !important}</style>\n"
                                    + load_module().SPEC_ANCHORS + "</head>")
        self.assertIn("a[href^=\"#\"]", load_module().SPEC_ANCHORS)
        self.assertIn("data-ifp-path", load_module().SPEC_ANCHORS, "links to other pages keep their own handler")
        self.assertIn("preventDefault", load_module().SPEC_ANCHORS)
        rewritten = []

        def nav(match):
            attrs = match.group(1)
            href = re.search(r'href="([^"]*)"', attrs)
            if not href or re.match(r"(https?:|#|/)", href.group(1)):
                return match.group(0)
            path = posixpath.normpath(posixpath.join("html", href.group(1).split("#")[0]))
            rewritten.append(path)
            message = json.dumps({"type": "ifp-spec-nav", "path": path}, separators=(",", ":"))
            click = html.escape(f"parent.postMessage({message},'*');return false", quote=True)
            return ('<a ' + attrs[:href.start()] + 'href="#"' + attrs[href.end():]
                    + f' data-ifp-path="{path}" onclick="{click}">')

        expected = re.sub(r"<a ([^>]*)>", nav, expected)
        self.assertGreaterEqual(len(rewritten), 8, "the sidebar and the body link to other files of the package")
        self.assertIn("spec.html", rewritten)
        self.assertIn("html/feature-intake.html", rewritten)
        self.assertEqual(out["html"], expected)
        # the parts, one by one
        self.assertNotIn("rv-drawer'", out["html"].replace("#rv-drawer", ""), "the layer's script is gone")
        self.assertIn('<script type="application/json" id="rv-embedded">', out["html"], "its data block stays")
        self.assertIn("mermaid.initialize", out["html"], "the diagram start-up stays")
        self.assertNotIn('src="../assets/mermaid.min.js"', out["html"])

    def test_links_to_other_files_post_a_message_and_other_urls_stay(self):
        module = load_module()
        doc = ('<a href="../spec.html#overview">a</a> <a class="x" href="feature-b.html?q=1">b</a>'
               '<a href="https://example.org/x">c</a> <a href="#local">d</a> <a href="/abs">e</a> '
               '<a href="mailto:a@b.c">f</a> <a href="../../outside.html">g</a> <a href="//cdn.example/x">h</a> '
               '<a href="sub/">i</a> <a href=\'../mockups/board.html\' target=_blank>j</a> '
               '<a href="x.html" onclick="mine()">k</a> <a href="p%20q.html"/> <a name="n">l</a>')
        out, warnings = module.spec_document(doc, "html/feature-a.html", lambda p: b"")
        self.assertIn('href="https://example.org/x"', out)
        self.assertIn('href="#local"', out)
        self.assertIn('href="/abs"', out)
        self.assertIn('href="mailto:a@b.c"', out)
        self.assertIn('href="../../outside.html"', out)
        self.assertIn('href="//cdn.example/x"', out)
        self.assertIn('href="sub/"', out)
        self.assertIn('<a name="n">', out)
        self.assertIn('onclick="mine()"', out)
        self.assertEqual(warnings, ["link x.html: not rewritten (it has its own onclick)"])
        paths = re.findall(r'data-ifp-path="([^"]*)"', out)
        self.assertEqual(paths, ["spec.html", "html/feature-b.html", "mockups/board.html", "html/p q.html"])
        for text in re.findall(r'onclick="([^"]*)"', out):
            if text == "mine()":
                continue
            body = html.unescape(text)
            self.assertTrue(body.startswith("parent.postMessage({"), body)
            self.assertTrue(body.endswith(",'*');return false"), body)
        self.assertNotIn('href="../spec.html', out)
        self.assertIn("target=_blank", out, "other attributes stay")

    def test_a_mockup_gets_its_script_stylesheet_and_image_inlined(self):
        (self.specs / "mockups" / "board.css").write_text("body{color:red}")
        (self.specs / "mockups" / "board.js").write_text("window.x=1;")
        (self.specs / "mockups" / "logo.png").write_bytes(b"\x89PNG\r\n\x1a\nabc")
        out = self.page("mockups/board.html")
        self.assertEqual(out["warnings"], [])
        doc = out["html"]
        self.assertIn("<style>body{color:red}</style>", doc)
        self.assertIn("<script>window.x=1;</script>", doc)
        self.assertIn('<img src="data:image/png;base64,' + base64.b64encode(b"\x89PNG\r\n\x1a\nabc").decode() + '" alt="logo">',
                      doc)
        self.assertNotIn("ifp-spec-hide-review", doc, "a page without the review layer is not given the rule")
        self.assertIn('data-ifp-path="spec.html"', doc)
        self.assertIn('target="_blank"', doc)
        message = json.dumps({"type": "ifp-spec-nav", "path": "spec.html"}, separators=(",", ":"))
        click = html.escape(f"parent.postMessage({message},'*');return false", quote=True)
        self.assertEqual(doc, (
            '<!doctype html><html><head><title>Board</title><style>body{color:red}</style></head><body>'
            '<img src="data:image/png;base64,' + base64.b64encode(b"\x89PNG\r\n\x1a\nabc").decode() + '" alt="logo">'
            f'<a href="#" target="_blank" data-ifp-path="spec.html" onclick="{click}">index</a>'
            '<script>window.x=1;</script></body></html>'), "nothing else changed")

    def test_assets_that_are_missing_outside_or_not_text_stay_and_are_named(self):
        module = load_module()

        def read(path):
            if path == "assets/gone.js":
                raise module.SpecMissing("no such file in docs/specs: assets/gone.js")
            return {"assets/bin.js": b"\xff\xfe", "assets/ok.js": b"ok()"}[path]
        doc = ('<script src="../assets/gone.js"></script><script src="https://cdn.example/x.js"></script>'
               '<script src="/root.js"></script><script src="../../escape.js"></script>'
               '<script src="../assets/bin.js"></script><script async src="../assets/ok.js"></script>'
               '<img src="../assets/pic.xyz"><img src="data:image/png;base64,AAAA"><img alt="no source">')
        out, warnings = module.spec_document(doc, "html/p.html", lambda p: read(p) if p != "assets/pic.xyz" else b"x")
        self.assertIn('<script src="../assets/gone.js"></script>', out)
        self.assertIn('<script src="https://cdn.example/x.js"></script>', out)
        self.assertIn('<script src="/root.js"></script>', out)
        self.assertIn('<script src="../../escape.js"></script>', out)
        self.assertIn('<script src="../assets/bin.js"></script>', out)
        self.assertIn("<script async>ok()</script>", out)
        self.assertIn('<img src="../assets/pic.xyz">', out)
        self.assertEqual(len(warnings), 3)
        self.assertTrue(any("gone.js" in w and "left out" in w for w in warnings))
        self.assertTrue(any("bin.js" in w and "not UTF-8" in w for w in warnings))
        self.assertTrue(any("pic.xyz" in w for w in warnings))

    def test_the_total_of_inlined_files_is_limited_and_the_rest_is_named(self):
        module = load_module()
        big = b"a" * (5 * 1024 * 1024)
        doc = '<script src="1.js"></script><script src="2.js"></script><script src="3.js"></script>'
        out, warnings = module.spec_document(doc, "p.html", lambda path: big)
        self.assertEqual(out.count("<script>"), 2)
        self.assertIn('<script src="3.js"></script>', out)
        self.assertEqual(len(warnings), 1)
        self.assertIn("3.js", warnings[0])
        self.assertIn("12 MiB", warnings[0])

    def test_a_file_that_is_too_large_cannot_be_inlined(self):
        (self.specs / "mockups" / "board.js").write_bytes(b"x" * (8 * 1024 * 1024 + 1))
        (self.specs / "mockups" / "board.css").write_text("p{}")
        (self.specs / "mockups" / "logo.png").write_bytes(b"png")
        out = self.page("mockups/board.html")
        self.assertIn('<script src="board.js"></script>', out["html"])
        self.assertEqual(len(out["warnings"]), 1)
        self.assertIn("board.js", out["warnings"][0])
        self.assertIn("larger than 8 MiB", out["warnings"][0])

    def test_an_asset_that_is_a_link_is_not_followed(self):
        secret = self.tmp / "secret.js"
        secret.write_text("SECRET")
        (self.specs / "mockups" / "board.js").symlink_to(secret)
        out = self.page("mockups/board.html")
        self.assertNotIn("SECRET", out["html"])
        self.assertTrue(any("symbolic link" in w for w in out["warnings"]))

    def test_script_text_cannot_end_the_element(self):
        module = load_module()
        out, _ = module.spec_document('<script src="a.js"></script>', "p.html",
                                      lambda path: b"x='</script><script>y</SCRIPT >'; // <!-- <script>")
        self.assertEqual(out.lower().count("</script"), 1, "only the closing tag of the element")
        self.assertTrue(out.endswith("</script>"))
        self.assertNotIn("<!--", out)

    def test_a_document_without_head_still_gets_the_rule_after_the_doctype(self):
        module = load_module()
        doc = '<!doctype html>\n<div id="rv-drawer"></div><script>var k=\'spec-review:\';var d="rv-drawer";</script>'
        out, warnings = module.spec_document(doc, "p.html", lambda path: b"")
        self.assertTrue(out.startswith('<!doctype html><style id="ifp-spec-hide-review">'))
        self.assertNotIn("var k", out)
        self.assertEqual(warnings, [])
        out, warnings = module.spec_document('<html><head></head><p id="rv-embedded"></p></html>', "p.html", lambda p: b"")
        self.assertIn("review layer of the page was not recognised", warnings[0])

    def test_a_page_with_unclosed_or_odd_markup_is_not_damaged(self):
        module = load_module()
        doc = '<p>1 < 2 &amp; <a href=x.html>t<!-- c --><br/><img src=a.png><script src="s.js">'
        out, _ = module.spec_document(doc, "p.html", lambda path: b"zz")
        self.assertTrue(out.startswith("<p>1 < 2 &amp; <a href=\"#\""))
        self.assertIn("<!-- c --><br/>", out)
        self.assertIn('<img src="data:image/png;base64,eno=">', out)
        self.assertTrue(out.endswith('<script src="s.js">'), "an unclosed script is left as it is")



class SpecOfAnIdea(SpecBase):
    """Contract 12.12: `--idea` reads and comments the package of an idea's planning folder."""

    def setUp(self):
        super().setUp()
        data = json.loads(self.registry.read_text())
        data["ideas"] = [{"slug": "widgets", "client": "acme", "name": "Widgets", "path": str(self.repo),
                          "room": "ifp-idea-acme-widgets", "members": ["if-pm"], "status": "planning", "stage": "plan"}]
        data["projects"][0]["path"] = str(self.tmp / "elsewhere")       # same slug, another folder with no spec
        self.registry.write_text(json.dumps(data))

    def test_show_and_page_read_the_planning_folder(self):
        shown = self.ok("spec", "show", "--slug", "widgets", "--idea")
        self.assertTrue(shown["exists"] and shown["rendered"])
        self.assertEqual(shown["pages"][0]["path"], "spec.html")
        self.assertFalse(self.ok("spec", "show", "--slug", "widgets")["exists"], "the project of the same slug is not the idea")
        page = self.ok("spec", "page", "--slug", "widgets", "--idea", "--path", "spec.html")
        self.assertEqual(page["path"], "spec.html")
        self.assertIn("<html", page["html"])
        self.fails("spec", "show", "--slug", "ghost", "--idea", text="no idea with slug 'ghost'")
        self.fails("spec", "page", "--slug", "widgets", "--idea", "--path", "../../x.html")

    def test_comments_are_kept_apart_from_the_project_of_the_same_slug(self):
        c = self.ok("spec", "comment", "--slug", "widgets", "--idea", "--page", "index", "--text=Too big.")["comment"]
        self.assertTrue(c["removable"])
        self.assertIn("Too big.", self.review().read_text())
        owned = json.loads((self.home / "issue-flow" / "spec-comments.json").read_text())["projects"]
        self.assertEqual(list(owned), ["idea:widgets"])
        self.assertEqual(self.ok("spec", "show", "--slug", "widgets", "--idea")["open"], 1)
        self.assertEqual(self.ok("spec", "comment-remove", "--slug", "widgets", "--idea", "--id", c["id"]),
                         {"removed": c["id"], "open": 0})
        self.assertNotIn("idea:widgets", json.loads((self.home / "issue-flow" / "spec-comments.json").read_text())["projects"])

    def test_an_idea_without_a_spec_says_idea(self):
        shutil.rmtree(self.specs)
        self.assertFalse(self.ok("spec", "show", "--slug", "widgets", "--idea")["exists"])
        self.fails("spec", "comment", "--slug", "widgets", "--idea", "--page", "index", "--text=x",
                   text="idea 'widgets' has no docs/specs/spec.md")


class SpecComments(SpecBase):
    OLD = (b"# Notes\r\n\r\n<!-- keep -->\r\n## [index] overview\r\nstatus: resolved\r\ndate: 2026-01-01\r\n"
           b"Old \xc3\xa9 text\r\n\r\n## Free form heading\r\nbody without status\r\n\r\n## [odd]\r\ndate: 2026-02-02\r\nx\r\n")

    def today(self):
        return datetime.datetime.now(datetime.timezone.utc).strftime("%Y-%m-%d")

    def owned_file(self):
        return self.home / "issue-flow" / "spec-comments.json"

    def clone_files(self):
        return sorted(str(p.relative_to(self.repo)) for p in self.repo.rglob("*") if p.is_file())

    def test_add_list_and_remove_your_own_open_comment(self):
        before = self.clone_files()
        out = self.comment("feature-intake", "Define 'widget'.", section="intake-purpose", author="Ana")
        c = out["comment"]
        self.assertEqual((c["page"], c["section"], c["status"], c["date"], c["body"], c["removable"], c["author"]),
                         ("feature-intake", "intake-purpose", "open", self.today(), "Define 'widget'.", True, "Ana"))
        self.assertRegex(c["id"], r"^c-[0-9a-f]{10}$")
        self.assertEqual(out["open"], 1)
        self.assertEqual(self.review().read_text(),
                         f"# Review comments\n\n## [feature-intake] intake-purpose\nstatus: open\ndate: {self.today()}\n"
                         "Define 'widget'.\n")
        self.assertEqual(self.clone_files(), sorted(before + ["docs/specs/review-comments.md"]),
                         "only review-comments.md is written in the clone")
        second = self.comment("index", "Whole page remark.\n\nTwo paragraphs.")["comment"]
        self.assertEqual(second["section"], "")
        listed = self.show()
        self.assertEqual([x["id"] for x in listed["comments"]], [c["id"], second["id"]])
        self.assertEqual(listed["open"], 2)
        gone = self.ok("spec", "comment-remove", "--slug", "widgets", "--id", c["id"])
        self.assertEqual(gone, {"removed": c["id"], "open": 1})
        text = self.review().read_text()
        self.assertNotIn("Define 'widget'.", text)
        self.assertIn("Whole page remark.", text)
        self.assertEqual([x["id"] for x in self.show()["comments"]], [second["id"]])
        self.assertNotIn(c["id"], self.owned_file().read_text())

    def test_remove_refuses_what_is_not_yours_not_open_or_not_there(self):
        self.review().write_bytes(self.OLD)
        listed = self.show()["comments"]
        self.assertEqual(len(listed), 3, "the malformed blocks are comments too, as the real parser reads them")
        self.assertFalse(any(c["removable"] for c in listed))
        self.assertIn("it is resolved", self.fails("spec", "comment-remove", "--slug", "widgets", "--id", listed[0]["id"]))
        err = self.fails("spec", "comment-remove", "--slug", "widgets", "--id", listed[1]["id"])
        self.assertIn("was not added through this tool", err)
        mine = self.comment("index", "Mine.")["comment"]
        text = self.review().read_text(encoding="utf-8", newline="")
        self.review().write_bytes(text.replace("status: open", "status: resolved").encode("utf-8"))
        shown = [c for c in self.show()["comments"] if c["id"] == mine["id"]][0]
        self.assertEqual((shown["status"], shown["removable"]), ("resolved", False), "the id survives the PM's edit")
        self.assertIn("it is resolved", self.fails("spec", "comment-remove", "--slug", "widgets", "--id", mine["id"]))
        self.assertIn("no comment with id", self.fails("spec", "comment-remove", "--slug", "widgets", "--id", "c-0000000000"))
        self.assertIn("is not valid", self.fails("spec", "comment-remove", "--slug", "widgets", "--id", "../x"))
        self.assertEqual(self.show()["open"], 2)

    def test_the_same_comment_twice_gets_two_ids(self):
        a = self.comment("index", "Same.")["comment"]
        b = self.comment("index", "Same.")["comment"]
        self.assertEqual(b["id"], a["id"] + "-2")
        self.ok("spec", "comment-remove", "--slug", "widgets", "--id", b["id"])
        self.assertEqual([c["id"] for c in self.show()["comments"]], [a["id"]])

    def test_existing_content_is_kept_byte_for_byte(self):
        module = self.real_parser()
        for old in (self.OLD, self.OLD.rstrip(b"\r\n"), b"", b"\n", b"no blocks at all\n"):
            self.review().write_bytes(old)
            count = len(module.load_review_comments())
            added = self.comment("index", "New.")["comment"]
            new = self.review().read_bytes()
            self.assertTrue(new.startswith(old), (old, new))
            self.assertEqual(len(module.load_review_comments()), count + 1)
            self.assertEqual(self.show()["comments"][-1]["id"], added["id"])
            self.ok("spec", "comment-remove", "--slug", "widgets", "--id", added["id"])
            self.assertTrue(self.review().read_bytes().startswith(old), "removing leaves what was there before")
            self.assertEqual(len(module.load_review_comments()), count)
            self.assertEqual(len(self.show()["comments"]), count)
            self.review().unlink()

    def test_the_write_is_atomic_and_keeps_the_mode(self):
        self.review().write_bytes(self.OLD)
        os.chmod(self.review(), 0o600)
        inode = self.review().stat().st_ino
        self.comment("index", "One.")
        self.assertNotEqual(self.review().stat().st_ino, inode, "a new file is renamed over the old one")
        self.assertEqual(self.review().stat().st_mode & 0o777, 0o600)
        self.assertEqual([p.name for p in self.specs.iterdir() if p.name.endswith(".tmp")], [])

    def test_a_failure_while_writing_leaves_the_file_and_no_temporary_file(self):
        module = load_module()
        entry = json.loads(self.registry.read_text())["projects"][0]
        self.review().write_bytes(self.OLD)
        with mock.patch.object(module.os, "rename", side_effect=OSError("disk gone")):
            with self.assertRaises(OSError):
                module.spec_write(entry, "review-comments.md", b"new", self.OLD)
        self.assertEqual(self.review().read_bytes(), self.OLD)
        self.assertEqual([p.name for p in self.specs.iterdir() if p.name.endswith(".tmp")], [])
        with self.assertRaises(module.ProjectsError) as caught:
            module.spec_write(entry, "review-comments.md", b"new", b"something else")
        self.assertIn("changed while it was being written", str(caught.exception))
        self.assertEqual(self.review().read_bytes(), self.OLD)

    def test_a_comment_file_that_cannot_be_parsed_is_never_rewritten(self):
        outside = self.tmp / "outside.md"
        outside.write_text("## [index] a\nstatus: open\ndate: 2026-01-01\nx\n")
        cases = {"not utf-8": b"## [index] a\nstatus: open\ndate: d\n\xff\xfe\n", "NUL": b"## [index] a\n\x00\nx\n",
                 "too large": b"x" * (8 * 1024 * 1024 + 1)}
        for name, data in cases.items():
            self.review().write_bytes(data)
            err = self.fails("spec", "comment", "--slug", "widgets", "--page", "index", "--text", "More.")
            self.assertIn("not rewritten", err, name)
            self.assertEqual(self.review().read_bytes(), data, name)
            shown = self.show()
            self.assertEqual((shown["comments"], shown["open"]), ([], 0), name)
            self.assertIn("not rewritten", shown["commentsError"], name)
            self.assertIn("not rewritten", self.fails("spec", "comment-remove", "--slug", "widgets", "--id", "c-0123456789"), name)
            self.review().unlink()
        self.review().symlink_to(outside)
        before = outside.read_bytes()
        self.assertIn("not rewritten", self.fails("spec", "comment", "--slug", "widgets", "--page", "index", "--text", "More."))
        self.assertEqual((outside.read_bytes(), self.review().is_symlink()), (before, True))
        self.review().unlink()
        self.review().mkdir()
        self.assertIn("not rewritten", self.fails("spec", "comment", "--slug", "widgets", "--page", "index", "--text", "More."))
        self.assertFalse(self.owned_file().exists(), "nothing is recorded for a comment that was not written")

    def test_what_is_not_a_valid_comment(self):
        def bad(text="x", page="index", section=None, author=None, message="is not valid"):
            args = ["spec", "comment", "--slug", "widgets", "--page", page, f"--text={text}"]
            if section:
                args += ["--section", section]
            if author:
                args += ["--author", author]
            self.assertIn(message, self.fails(*args))
        bad(page="feature-nope")
        bad(page="mockups/board.html")
        bad(page="page-title")
        bad(section="no-such-section")
        bad(section="intake-purpose")                       # a section of another page
        bad(text="  ")
        bad(text="a\n## b\nc")
        bad(text="## [index] sneaky")
        bad(text="line\nstatus: resolved")
        bad(text="date: 2026-01-01")
        bad(text="x" * 8001)
        bad(text="bell\x07")
        bad(text="\ufeffx")
        bad(text="x\n   status: y")
        bad(author="a" * 81)
        self.assertFalse(self.review().exists())
        self.assertFalse(self.owned_file().exists())
        (self.specs / "spec.md").unlink()
        self.assertIn("has no docs/specs/spec.md", self.fails("spec", "comment", "--slug", "widgets", "--page", "index", "--text", "x"))

    def test_text_that_looks_like_markup_but_is_not_a_block_is_accepted_and_reads_back(self):
        texts = ["Plain.", "Multi\n\nparagraph with [link](x) and `code`", "# h1 line\n### h3 line\n  ## indented",
                 "Unicode: \u00e9 \u2014 \u65e5\u672c", "mentions status: inline", "tabs\tbecome spaces"]
        for i, text in enumerate(texts):
            self.comment("feature-intake" if i % 2 else "index", text, section="intake-purpose" if i % 2 else "overview")
        self.review().write_bytes(self.OLD + self.review().read_bytes())      # the old, odd blocks first
        ours = self.show()["comments"]
        real = self.real_parser().load_review_comments()
        self.assertEqual([(c["page"], c["section"], c["status"], c["date"], c["body"]) for c in ours],
                         [(c["page"], c["section"], c["status"], c["date"], c["body"]) for c in real])
        self.assertEqual(len(ours), 3 + len(texts))
        bodies = [c["body"] for c in ours]
        for expected in ("Unicode: \u00e9 \u2014 \u65e5\u672c", "mentions status: inline", "tabs    become spaces",
                         "# h1 line\n### h3 line\n  ## indented"):
            self.assertIn(expected, bodies)

    def test_the_file_this_tool_wrote_round_trips_through_the_real_renderer(self):
        placed = [("index", "overview", "On the overview."), ("index", "", "On the whole index."),
                  ("feature-intake", "intake-flow-1-scan-a-widget", "On a deep section."),
                  ("feature-intake", "page-title", "On the title."),
                  ("feature-reports", "reports-purpose", "On reports.\n\nSecond paragraph </script> & <b>."),
                  ("page-plan", "plan-order-of-work", "On the plan.")]
        for page, section, text in placed:
            self.comment(page, text, section=section)
        module = self.real_parser()
        real = module.load_review_comments()
        self.assertEqual([(c["page"], c["section"], c["status"], c["body"]) for c in real],
                         [(p, s, "open", t) for p, s, t in placed])
        self.render()
        files = {"index": "spec.html", "feature-intake": "html/feature-intake.html", "feature-reports": "html/feature-reports.html",
                 "page-plan": "html/page-plan.html"}
        for page, section, text in placed:
            doc = (self.specs / files[page]).read_text(encoding="utf-8")
            embedded = json.loads(re.search(r'<script type="application/json" id="rv-embedded">(.*?)</script>', doc, re.S).group(1))
            self.assertIn({"page": page, "section": section, "status": "open", "date": self.today(), "body": text}, embedded)
            self.assertIn(f'data-page="{page}"', doc)
            if section and section != "page-title":
                self.assertEqual(len(re.findall(rf'<h[1-4] id="{re.escape(section)}"', doc)), 1,
                                 f"the comment lands on a heading that exists: {section}")
            shown = [p for p in self.show()["pages"] if p["id"] == page][0]
            if section:
                self.assertIn(section, [s["id"] for s in shown["sections"]])
        # after a render, `show` reads the same comments and the site is fresh
        shown = self.show()
        self.assertEqual((len(shown["comments"]), shown["open"], shown["stale"]), (len(placed), len(placed), False))
        self.ok("spec", "comment-remove", "--slug", "widgets", "--id", shown["comments"][0]["id"])
        self.assertEqual(len(self.real_parser().load_review_comments()), len(placed) - 1)

    def test_parallel_comments_all_land(self):
        import concurrent.futures
        with concurrent.futures.ThreadPoolExecutor(max_workers=6) as pool:
            results = list(pool.map(lambda i: self.cli("spec", "comment", "--slug", "widgets", "--page", "index",
                                                       f"--text=Parallel {i}"), range(6)))
        self.assertEqual([r.returncode for r in results], [0] * 6, [r.stderr for r in results])
        bodies = sorted(c["body"] for c in self.show()["comments"])
        self.assertEqual(bodies, [f"Parallel {i}" for i in range(6)])
        self.assertEqual(len(self.real_parser().load_review_comments()), 6)

    def test_a_linked_specs_folder_or_review_folder_is_refused_for_writing(self):
        moved = self.tmp / "moved-specs"
        self.specs.rename(moved)
        self.specs.symlink_to(moved)
        self.assertIn("symbolic link", self.fails("spec", "comment", "--slug", "widgets", "--page", "index", "--text", "x"))
        self.assertFalse((moved / "review-comments.md").exists())


class OwnerSpec(SpecBase, OwnerBase):
    """The two spec writes of a project that another machine owns (contract 12.20)."""

    def setUp(self):
        super().setUp()
        (self.repo / self.LOCAL).write_text('{"board": "if-widgets"}')
        self.comment_id = self.comment("index", "Mine.")["comment"]["id"]
        self.give_away(self.repo)

    def refused(self, *args):
        before = self.snapshot(self.repo)
        r = self.cli(*args)
        self.assertEqual((r.returncode, r.stdout, r.stderr), (1, "", OWNED))
        self.assertEqual(self.snapshot(self.repo), before)

    def test_spec_comment_is_refused(self):
        self.refused("spec", "comment", "--slug", "widgets", "--page", "index", "--text", "More.")

    def test_spec_comment_remove_is_refused(self):
        self.refused("spec", "comment-remove", "--slug", "widgets", "--id", self.comment_id)

    def test_the_spec_can_still_be_read(self):
        self.assertEqual([c["id"] for c in self.show()["comments"]], [self.comment_id])
        self.assertEqual(self.page("spec.html")["path"], "spec.html")


@unittest.skipUnless(shutil.which("hermes"), "the real `hermes` CLI is not on PATH")
class RealHermesHold(unittest.TestCase):
    """The commands of the README on a card with a deadline, run by the REAL Hermes (contract 12.187).

    The class follows the rules of `RealHermesConfig` (12.108). It passes no `HERMES_*` variable of the
    caller on, so no command reaches a board outside its temporary home."""

    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="projects-real-hold-")).resolve()
        self.addCleanup(shutil.rmtree, self.tmp)
        self.hermes = hermes_for_a_new_home()
        self.env = {key: value for key, value in os.environ.items() if not key.startswith("HERMES_")}
        self.env.update(HOME=str(self.tmp), HERMES_HOME=str(self.tmp), HERMES_DISABLE_LAZY_INSTALLS="1",
                        PYTHONDONTWRITEBYTECODE="1")
        self.run_hermes("kanban", "boards", "create", "if-widgets")
        self.assertTrue((self.tmp / "kanban" / "boards" / "if-widgets").is_dir())

    def run_hermes(self, *args):
        result = subprocess.run([self.hermes, *args], capture_output=True, text=True, env=self.env)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        return result.stdout

    def kanban(self, *args):
        return self.run_hermes("kanban", "--board", "if-widgets", *args)

    def create(self, *args):
        return json.loads(self.kanban("create", *args, "--json"))["id"]

    def task(self, card):
        return json.loads(self.kanban("show", card, "--json"))["task"]

    def test_the_commands_take_the_deadline_away_and_the_card_is_never_ready(self):
        card = self.create("deploy later")
        deadline = datetime.datetime.now(datetime.timezone.utc) + datetime.timedelta(days=365)
        self.kanban("schedule", card, "wait", "--until", deadline.strftime("%Y-%m-%dT%H:%M:%SZ"))
        task = self.task(card)
        self.assertEqual((task["status"], task["scheduled_until"] is None), ("scheduled", False))
        hold, statuses = None, []
        for line in README_HOLD:
            words = shlex.split(line)
            self.assertEqual(words[:4], ["hermes", "kanban", "--board", "<board>"])
            args = [{"<card>": card, "<hold>": hold}.get(word, word) for word in words[4:]]
            if args[0] == "create":
                hold = self.create(*args[1:])
            else:
                self.kanban(*args)
            statuses.append((args[0], self.task(card)["status"], self.task(hold)["status"]))
        self.assertEqual(statuses, [
            ("create", "scheduled", "blocked"), ("link", "scheduled", "blocked"), ("unblock", "todo", "blocked"),
            ("schedule", "scheduled", "blocked"), ("unlink", "scheduled", "blocked"),
            ("archive", "scheduled", "archived")])
        task = self.task(card)
        self.assertEqual((task["status"], task["scheduled_until"]), ("scheduled", None))

    def test_block_takes_a_card_in_ready(self):
        card = self.create("ready now")
        self.assertEqual(self.task(card)["status"], "ready")
        self.kanban("block", card, "held for the move")
        self.assertEqual(self.task(card)["status"], "blocked")


@unittest.skipUnless(shutil.which("hermes"), "the real `hermes` CLI is not on PATH")
class RealHermesBoardMove(unittest.TestCase):
    """A board that moves to another machine and back, with the REAL Hermes on both sides (contract 12.188).

    The two machines are two temporary homes, and the fake `ssh` runs the other half. The class follows the rules of
    `RealHermesConfig` (12.108). It passes no `HERMES_*` variable of the caller on."""

    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="projects-real-board-")).resolve()
        self.addCleanup(shutil.rmtree, self.tmp)
        self.hermes = hermes_for_a_new_home()
        (FIX / "ssh").chmod(0o755)
        self.here, self.box, user, path = (self.tmp / name for name in ("here", "box", "user", "bin"))
        for folder in (user, path):
            folder.mkdir()
        (path / "python3").symlink_to(sys.executable)
        for name in ("git", "realpath", "dirname"):         # the script `hermes` of an environment calls the last two
            (path / name).symlink_to(shutil.which(name))
        (user / ".gitconfig").write_text("[user]\n\tname = T\n\temail = t@example.com\n[init]\n\tdefaultBranch = main\n")
        self.env = {key: value for key, value in os.environ.items()
                    if not key.startswith(("HERMES_", "_HERMES_", "DISCORD_", "GIT_", "XDG_"))}
        self.env.update(HOME=str(user), HERMES_DISABLE_LAZY_INSTALLS="1", PYTHONDONTWRITEBYTECODE="1",
                        ISSUE_FLOW_HERMES_BIN=self.hermes, ISSUE_FLOW_SSH_BIN=str(FIX / "ssh"),
                        FAKE_SSH_LOG=str(self.tmp / "ssh.log"), FAKE_SSH_HOME=str(self.box), FAKE_SSH_PATH=str(path),
                        FAKE_SSH_STATE="", FAKE_SSH_HERMES_LOG="")
        self.env.pop("FAKE_SSH_MODE", None)
        for home in (self.here, self.box):
            (home / "issue-flow").mkdir(parents=True)
            (home / "config.yaml").write_text("kanban:\n  review_dispatch: false\n  auto_decompose: false\n")
            (home / "issue-flow" / "settings.json").write_text(json.dumps({"dataDir": str(self.tmp / f"{home.name}-src")}))
            shutil.copy(SCRIPT, home / "issue-flow" / "projects.py")
        (self.here / "gateway-connections.json").write_text(json.dumps({"version": 2, "connections": [
            {"id": "box", "kind": "ssh", "label": "Box", "host": "box.example", "remoteHermesPath": self.hermes}]}))
        seed, self.origin = self.tmp / "seed", self.tmp / "remotes" / "acme" / "widgets.git"
        seed.mkdir()
        (seed / ".issue-flow.json").write_text(json.dumps({"forge": {"type": "gitea"}}))
        for args in (["init", "-q"], ["add", "-A"], ["commit", "-q", "-m", "init"]):
            self.run_ok(["git", *args], cwd=seed)
        self.run_ok(["git", "clone", "-q", "--bare", str(seed), str(self.origin)])

    def run_ok(self, argv, cwd=None, home=None):
        result = subprocess.run(argv, capture_output=True, text=True, cwd=str(cwd or self.tmp),
                                env=self.env if home is None else dict(self.env, HERMES_HOME=str(home)))
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        return result.stdout

    def projects(self, *args):
        return json.loads(self.run_ok([sys.executable, str(SCRIPT), "--hermes-home", str(self.here), *args]))

    def kanban(self, home, *args):
        return self.run_ok([self.hermes, "-p", "default", "kanban", *args], home=home)

    def on_board(self, home, *args):
        return self.kanban(home, "--board", "if-widgets", *args)

    def create(self, *args):
        return json.loads(self.on_board(self.here, "create", *args, "--json"))["id"]

    def cards(self, home):
        """What a person sees of each card of the board of one machine."""
        out = {}
        for row in json.loads(self.on_board(home, "list", "--archived", "--json")):
            shown = json.loads(self.on_board(home, "show", row["id"], "--json"))
            self.assertNotIn(row["id"], out)
            folder = home / "kanban" / "boards" / "if-widgets" / "attachments" / row["id"]
            out[row["id"]] = {
                "title": row["title"], "body": row["body"], "status": row["status"], "assignee": row["assignee"],
                "comments": [(c["author"], c["body"]) for c in shown["comments"]], "parents": shown["parents"],
                "attachments": {file.name: file.read_text() for file in folder.glob("*")}}
        return out

    def boards(self, home):
        """(the boards of this name that are not archived, the folders of the retired ones)."""
        boards = json.loads(self.kanban(home, "boards", "list", "--all", "--json"))
        return ([board["slug"] for board in boards if board["slug"].startswith("if-") and not board["archived"]],
                [str(path) for path in (home / "kanban" / "boards" / "_archived").glob("*")])

    def test_each_card_goes_there_and_back_and_no_card_starts(self):
        self.projects("add", "--slug", "widgets", "--client", "acme", "--clone", str(self.origin), "--no-discord")
        blocked = self.create("a blocked card", "--assignee", "if-worker", "--initial-status", "blocked", "--body", "the body")
        self.on_board(self.here, "comment", blocked, "first comment", "--author", "someone")
        (self.tmp / "note.txt").write_text("attached\n")
        self.on_board(self.here, "attach", blocked, str(self.tmp / "note.txt"))
        review = self.create("a card in review", "--assignee", "default", "--workspace", f"worktree:{self.tmp}/wt",
                             "--branch", "issue/1-x")
        self.on_board(self.here, "request-review", review, "--summary", "ready")
        child = self.create("a child in todo", "--parent", blocked)
        timer = self.create("scheduled without a deadline", "--assignee", "default")
        self.on_board(self.here, "schedule", timer, "wait for a person")
        done = self.create("a card that is done", "--assignee", "default")
        self.on_board(self.here, "complete", done, "--summary", "done")
        before = self.cards(self.here)
        self.assertEqual({card: row["status"] for card, row in before.items()}, {
            blocked: "blocked", review: "review", child: "todo", timer: "scheduled", done: "done"})
        self.assertEqual(before[blocked], {
            "title": "a blocked card", "body": "the body", "status": "blocked", "assignee": "if-worker",
            "comments": [("someone", "first comment")], "parents": [], "attachments": {"note.txt": "attached\n"}})
        self.assertEqual(before[child]["parents"], [blocked])

        for args, source, target, retired in (
                (["--to", "box"], self.here, self.box, [1, 0]), (["--from", "box", "--as", "here"], self.box, self.here, [1, 1])):
            with self.subTest(args=args):
                out = self.projects("transfer", "--slug", "widgets", *args)
                self.assertEqual(self.cards(target), before)
                # `board-in` notes the rows of the import, and the next one compares them with an export (12.205).
                counts = json.loads(self.kanban(target, "boards", "export", "if-widgets", "-o", str(self.tmp / "rows.tar.gz"),
                                                "--no-attachments", "--json"))["counts"]
                noted = json.loads((target / "issue-flow" / "board-rows-widgets.json").read_text())["rows"]
                self.assertEqual(noted, {key: value for key, value in counts.items() if not key.endswith("_files")})
                (folder,) = self.boards(source)[1]
                self.assertEqual(out["board"]["retired"], {"source": folder, "target": None})
                self.assertEqual((out["board"]["cards"], out["board"]["leftOnOldBoard"], out["commented"]), (5, [], []))
                self.assertEqual(sorted((row["id"], row["status"], row["lands"], row["assigneeHere"])
                                        for row in out["board"]["open"]),
                                 sorted([(blocked, "blocked", "blocked", False), (review, "review", "review", True),
                                         (child, "todo", "todo", True), (timer, "scheduled", "scheduled", True)]))
                # One pass of the dispatcher: it promotes nothing and starts nothing.
                text = self.on_board(target, "dispatch", "--dry-run")
                self.assertRegex(text, r"(?m)^Promoted:\s+0$")
                self.assertRegex(text, r"(?m)^Spawned:\s+0$")
                self.assertEqual(self.cards(target), before)
                self.assertEqual((self.boards(source)[0], self.boards(target)[0]), ([], ["if-widgets"]))
                self.assertEqual([len(self.boards(home)[1]) for home in (self.here, self.box)], retired)

    def test_a_card_that_gave_up_is_refused_and_then_held_as_the_text_says(self):
        """The folder of the card cannot be made, so no worker starts. With one try, Hermes gives up at once."""
        self.projects("add", "--slug", "widgets", "--client", "acme", "--clone", str(self.origin), "--no-discord")
        card = self.create("a card that failed", "--assignee", "default", "--max-retries", "1", "--workspace",
                           "dir:/proc/no-such-folder")
        self.on_board(self.here, "dispatch")
        self.assertEqual(self.cards(self.here)[card]["status"], "blocked")
        result = subprocess.run([sys.executable, str(SCRIPT), "--hermes-home", str(self.here), "transfer", "--slug", "widgets",
                                 "--to", "box"], capture_output=True, text=True, cwd=str(self.tmp), env=self.env)
        self.assertEqual((result.returncode, result.stderr), (1, (
            "projects.py: Hermes can start cards of board if-widgets on the source machine. blocked after failed runs: "
            f"{card} (hold each one with 'hermes kanban --board if-widgets schedule <card>', because the move resets the "
            "count of its failed runs)\n")))
        self.on_board(self.here, "schedule", card)
        out = self.projects("transfer", "--slug", "widgets", "--to", "box")
        self.assertEqual([(row["id"], row["status"], row["lands"]) for row in out["board"]["open"]],
                         [(card, "scheduled", "triage")])
        self.assertRegex(self.on_board(self.box, "dispatch", "--dry-run"), r"(?m)^Spawned:\s+0$")
        self.assertEqual(self.cards(self.box)[card]["status"], "triage")

    def test_an_old_board_of_the_target_is_retired_and_its_card_is_named(self):
        self.projects("add", "--slug", "widgets", "--client", "acme", "--clone", str(self.origin), "--no-discord")
        card = self.create("a card that moves", "--initial-status", "blocked")
        self.kanban(self.box, "boards", "create", "if-widgets")
        old = json.loads(self.on_board(self.box, "create", "an old card", "--initial-status", "blocked", "--json"))["id"]
        out = self.projects("transfer", "--slug", "widgets", "--to", "box")
        (folder,) = self.boards(self.box)[1]
        self.assertEqual((out["board"]["leftOnOldBoard"], out["board"]["retired"]["target"]), ([old], folder))
        self.assertTrue((Path(folder) / "kanban.db").is_file())
        self.assertEqual((list(self.cards(self.box)), self.boards(self.box)[0]), ([card], ["if-widgets"]))


class HermesVersionFloor(unittest.TestCase):
    """Contract 12.196: which `plugin.yaml` names the oldest Hermes, and that the README names the same one."""

    def test_only_the_file_that_hermes_checks_has_the_field(self):
        field = re.compile(r"(?m)^requires_hermes:.*$")
        found = {str(path.relative_to(ROOT)): field.findall(path.read_text(encoding="utf-8"))
                 for path in (ROOT / "plugin.yaml", *sorted(ROOT.glob("plugins/*/plugin.yaml")))}
        # install.sh copies the three plugins of plugins/ and looks at no field. A gateway on an older Hermes would
        # then skip the copy.
        self.assertEqual(found, {"plugin.yaml": ['requires_hermes: ">=1.1.2"'],
                                 "plugins/issue-flow-channels/plugin.yaml": [],
                                 "plugins/issue-flow-oversight/plugin.yaml": [],
                                 "plugins/issue-flow-projects/plugin.yaml": []})

    def test_the_list_of_facts_names_1_1_2_and_each_section_says_what_was_done(self):
        parts = (ROOT / "docs" / "hermes-capabilities.md").read_text(encoding="utf-8").split("\n## ")
        self.assertIn("- **Checked with:** Hermes Agent v1.1.2, commit `d8778557d325`, on 2027-01-01", parts[0])
        self.assertEqual([part.split("\n")[0] for part in parts[1:]
                          if not part.split("\n")[2].startswith(("Checked with v1.1.2 on 2027-01-01", "Not used here."))],
                         [])
        self.assertEqual(len(parts), 22)          # the head, 20 sections and the appendix

    def test_the_readme_names_the_oldest_hermes(self):
        text = (ROOT / "README.md").read_text(encoding="utf-8")
        self.assertIn("It needs Hermes 1.1.2 or newer.", text)
        self.assertIn("Requirements: Hermes Agent 1.1.2 or newer, Python 3.11", text)


@unittest.skipUnless(shutil.which("hermes"), "the real `hermes` CLI is not on PATH")
class RealHermesRequires(unittest.TestCase):
    """Contract 12.196: what the REAL Hermes does with `requires_hermes` of the top `plugin.yaml`.

    Each test has a temporary home and a plugin repository in it. Hermes runs from its source folder, because the
    copy in its Python environment does not know its version there. An older Hermes is simulated by a floor that no
    Hermes meets."""

    TOO_NEW = 'requires_hermes: ">=99.0.0"'

    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="requires-real-hermes-")).resolve()
        self.addCleanup(shutil.rmtree, self.tmp)
        self.python = Path(hermes_for_a_new_home()).parent / "python"
        self.source = hermes_source()
        self.home, self.origin, user = self.tmp / "home", self.tmp / "origin", self.tmp / "user"
        for folder in (self.home, self.origin, user):
            folder.mkdir()
        (user / ".gitconfig").write_text("[user]\n\tname = T\n\temail = t@example.com\n")
        self.env = {key: value for key, value in os.environ.items()
                    if not key.startswith(("HERMES_", "_HERMES_", "GIT_", "XDG_"))}
        self.env.update(HOME=str(user), HERMES_HOME=str(self.home), HERMES_DISABLE_LAZY_INSTALLS="1",
                        PYTHONDONTWRITEBYTECODE="1")
        self.git("init", "-q", "-b", "main")
        shutil.copy2(ROOT / "__init__.py", self.origin / "__init__.py")
        self.field = (ROOT / "plugin.yaml").read_text(encoding="utf-8")

    def git(self, *args, cwd=None):
        done = subprocess.run(["git", *args], cwd=cwd or self.origin, env=self.env, capture_output=True, text=True)
        self.assertEqual(done.returncode, 0, done.stderr)
        return done.stdout.strip()

    def release(self, manifest):
        (self.origin / "plugin.yaml").write_text(manifest, encoding="utf-8")
        self.git("add", "-A")
        self.git("commit", "-q", "-m", "release")
        return self.git("rev-parse", "HEAD")

    def too_new(self):
        changed, count = re.subn(r"(?m)^requires_hermes:.*$", self.TOO_NEW, self.field)
        self.assertEqual(count, 1)
        return changed

    def run_python(self, script, *args):
        done = subprocess.run([self.python, "-B", FIX.parent / script, self.source, *args], capture_output=True,
                              text=True, env=self.env, cwd=self.tmp, stdin=subprocess.DEVNULL)
        self.assertEqual(done.returncode, 0, done.stdout + done.stderr)
        return done.stdout

    def hermes(self, *args):
        """(exit code, the words of the output). Hermes wraps its lines at the width of a terminal."""
        done = subprocess.run([self.python, "-B", FIX.parent / "hermes_from_source.py", self.source, *args],
                              capture_output=True, text=True, env=self.env, cwd=self.tmp, stdin=subprocess.DEVNULL)
        return done.returncode, " ".join((done.stdout + done.stderr).split())

    def ask(self, action):
        return json.loads(self.run_python("hermes_requires.py", str(self.home), action).splitlines()[-1])

    def install(self, *more):
        return self.hermes("plugins", "install", f"file://{self.origin}", "--no-deps", "--no-enable", *more)

    def installed(self):
        return self.git("rev-parse", "HEAD", cwd=self.home / "plugins" / "issue-flow")

    def refusal(self):
        return (f"Plugin 'issue-flow' requires hermes >=99.0.0, running {self.ask('versions')['running']} "
                "Run hermes update to update Hermes.")

    def enable(self):
        (self.home / "config.yaml").write_text("plugins:\n  enabled:\n    - issue-flow\n")

    def test_the_floor_of_the_repository_is_accepted(self):
        commit = self.release(self.field)
        code, out = self.install()
        self.assertEqual((code, self.installed()), (0, commit), out)
        self.enable()
        self.assertEqual(self.ask("load"), {"issue-flow": None})

    def test_a_refused_install_leaves_nothing(self):
        self.release(self.too_new())
        code, out = self.install()
        self.assertEqual((code, out.partition("Error: ")[2]), (1, self.refusal()), out)
        self.assertFalse((self.home / "plugins" / "issue-flow").exists())

    def test_a_refused_update_keeps_the_version_in_use(self):
        commit = self.release(self.field)
        self.assertEqual(self.install()[0], 0)
        self.release(self.too_new())
        code, out = self.hermes("plugins", "update", "issue-flow")
        self.assertEqual((code, out.partition("Error: ")[2]), (1, self.refusal()), out)
        self.assertEqual(self.installed(), commit)
        self.assertEqual((self.home / "plugins" / "issue-flow" / "plugin.yaml").read_text(), self.field)

    def test_version_says_that_an_unattended_update_waits(self):
        commit = self.release(self.field)
        self.assertEqual(self.install()[0], 0)
        newer = self.release(self.too_new())
        self.ask("check")
        self.assertEqual(self.installed(), commit)
        done = subprocess.run([sys.executable, SCRIPT, "--hermes-home", self.home, "version"], capture_output=True,
                              text=True, env=self.env)
        self.assertEqual(done.returncode, 0, done.stderr)
        self.assertEqual(json.loads(done.stdout)["message"],
                         f"The commit in use is not known. The checkout has v0.5.0 ({commit[:7]}), which is not in use "
                         f"yet. main is ahead: {newer[:7]}. The update waits for a newer Hermes: it needs >=99.0.0, "
                         f"and Hermes was {self.ask('versions')['running']} at the last try.")

    def test_a_start_skips_an_installed_version_that_does_not_fit(self):
        self.release(self.field)
        self.assertEqual(self.install()[0], 0)
        (self.home / "plugins" / "issue-flow" / "plugin.yaml").write_text(self.too_new())
        self.enable()
        self.assertEqual(self.ask("load"),
                         {"issue-flow": f"requires hermes >=99.0.0, running {self.ask('versions')['running']}"})

    def test_an_unknown_version_passes_and_the_fourth_number_does_not_count(self):
        answer = self.ask("versions")
        self.assertEqual((answer["unknownPasses"], answer["fourthNumber"], answer["older"]), (True, True, False))


if __name__ == "__main__":
    unittest.main()
