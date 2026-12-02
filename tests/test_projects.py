"""Tests for scripts/projects.py (contract section 10.1 to 10.3).

Every run uses a temporary Hermes home, a temporary HOME, fake `hermes` and `gh`
(tests/fixtures/projects/) and real temporary git repositories whose `origin` is a local bare
repository or a URL. Nothing touches the real ~/.hermes, the network, GitHub or Discord.
One test (RealHermesConfig) runs the real `hermes config set|get|unset` against a temporary
HERMES_HOME and is skipped when `hermes` is not on PATH.
"""

import importlib.util
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parent.parent
SCRIPT = ROOT / "scripts" / "projects.py"
FIX = ROOT / "tests" / "fixtures" / "projects"
CHANNEL = "123456789012345678"
CHANNEL2 = "223456789012345678"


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
        (self.tmp / "gitconfig").write_text("[user]\n\tname = T\n\temail = t@example.com\n"
                                            "[init]\n\tdefaultBranch = main\n")
        self.state = self.tmp / "hermes-state.json"
        self.log = self.tmp / "hermes.log"
        self.gh_log = self.tmp / "gh.log"
        self.env = dict(os.environ, HOME=str(self.user), GIT_CONFIG_GLOBAL=str(self.tmp / "gitconfig"),
                        GIT_CONFIG_NOSYSTEM="1", ISSUE_FLOW_HERMES_BIN=str(FIX / "hermes"),
                        ISSUE_FLOW_GH_BIN=str(FIX / "gh"), FAKE_HERMES_STATE=str(self.state),
                        FAKE_HERMES_LOG=str(self.log), FAKE_GH_LOG=str(self.gh_log))
        for key in ("HERMES_HOME", "ISSUE_FLOW_GIT_BIN", "FAKE_GH_FAIL", "FAKE_GH_SOURCE"):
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

    def fails(self, *args, text=None, **kw):
        r = self.cli(*args, **kw)
        self.assertNotEqual(r.returncode, 0, r.stdout)
        self.assertEqual(r.stdout, "")
        self.assertEqual(len(r.stderr.splitlines()), 1, r.stderr)
        self.assertTrue(r.stderr.startswith("projects.py: "), r.stderr)
        if text:
            self.assertIn(text, r.stderr)
        return r.stderr

    def entries(self):
        return json.loads(self.registry.read_text())["projects"]

    def calls(self):
        return [json.loads(l)["argv"] for l in self.log.read_text().splitlines()] if self.log.exists() else []

    def fake_state(self, **kw):
        data = json.loads(self.state.read_text()) if self.state.exists() else {}
        data.update(kw)
        self.state.write_text(json.dumps(data))

    def config_text(self):
        f = self.home / "profiles" / "if-pm" / "config.yaml"
        return f.read_text() if f.exists() else ""

    def fake_config(self):
        """{discord.channel_prompts.<id>: text} read from the one-line entries projects.py writes."""
        found = re.findall(r"""(?m)^\s+'(\d+)': (".*")$""", self.config_text())
        return {f"discord.channel_prompts.{k}": json.loads(v) for k, v in found}

    def add(self, slug="widgets", client="acme", path=None, *extra):
        if path is None:
            path = self.make_repo(slug, remote=f"https://github.com/{client}/{slug}.git")
        return self.ok("add", "--slug", slug, "--client", client, "--path", str(path), *extra)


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
                                   "notifyTarget", "addedAt"])
        self.assertEqual((p["board"], p["discordChannel"], p["notifyTarget"]), ("if-widgets", None, None))
        self.assertRegex(p["addedAt"], r"^\d{4}-\d\d-\d\dT\d\d:\d\d:\d\dZ$")
        self.assertEqual(out["created"], {"clone": False, "board": True, "channelPrompt": False})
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
        self.fails("add", "--slug", "w", "--client", "a", "--path", str(repo), "--board", "mine",
                   text="default workdir /elsewhere")
        self.assertFalse(self.registry.exists())

    def test_archived_board_is_refused(self):
        repo = self.make_repo("w", remote="https://github.com/acme/w.git")
        self.fake_state(boards={"default": {"slug": "default", "archived": False, "default_workdir": None},
                                "if-w": {"slug": "if-w", "archived": True, "default_workdir": None}})
        self.fails("add", "--slug", "w", "--client", "a", "--path", str(repo), text="archived")

    def test_no_labels_and_no_issue_flow_json_are_written(self):
        repo = self.make_repo("w", remote="https://github.com/acme/w.git")
        self.add("w", "acme", repo)
        self.assertFalse((repo / ".issue-flow.json").exists())
        self.assertEqual(self.gh_log.exists(), False)

    def test_hermes_calls_are_made_with_the_given_home(self):
        self.add()
        homes = {json.loads(l)["home"] for l in self.log.read_text().splitlines()}
        self.assertEqual(homes, {str(self.home)})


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
        self.assertEqual(out["created"], {"clone": False, "board": True, "channelPrompt": False})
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
        self.assertEqual(out["created"], {"clone": False, "board": False, "channelPrompt": True})
        self.assertEqual(len(self.entries()), 1)

    def test_rerun_with_everything_done_but_the_entry_skips_every_step(self):
        repo = self.make_repo("w", remote="https://github.com/acme/w.git")
        self.ok("add", "--slug", "w", "--client", "acme", "--path", str(repo), "--discord-channel", CHANNEL)
        data = json.loads(self.registry.read_text())
        data["projects"] = []
        self.registry.write_text(json.dumps(data))
        self.log.unlink()
        out = self.ok("add", "--slug", "w", "--client", "acme", "--path", str(repo), "--discord-channel", CHANNEL)
        self.assertEqual(out["created"], {"clone": False, "board": False, "channelPrompt": False})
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

    def test_a_path_failure_does_not_mention_a_clone(self):
        repo = self.make_repo("w", remote="https://github.com/acme/w.git")
        self.fake_state(fail=["boards create"])
        err = self.fails("add", "--slug", "w", "--client", "acme", "--path", str(repo))
        self.assertNotIn("clone", err)


class ChannelPrompt(Base):
    def expected(self, repo, slug="widgets", client="acme", board="if-widgets", forge="github acme/widgets"):
        return (f'This channel is the issue-flow project "{slug}" of client "{client}".\n'
                f"Repository: {repo}. Kanban board: {board}. Forge: {forge}.\n"
                "You are the PM of this project in this channel. Before any other action in a session, run\n"
                f"`cd {repo}` in the terminal and load the skill `issue-flow-pm`. Work only on this\n"
                "repository in this channel. Do not act on another project's repository or board from here.")

    def test_prompt_is_set_in_the_if_pm_profile_and_notify_target_defaults(self):
        repo = self.make_repo("w", remote="https://github.com/acme/widgets.git")
        out = self.add("widgets", "acme", repo, "--discord-channel", CHANNEL)
        self.assertEqual(out["project"]["discordChannel"], CHANNEL)
        self.assertEqual(out["project"]["notifyTarget"], f"discord:{CHANNEL}")
        self.assertTrue(out["created"]["channelPrompt"])
        self.assertEqual(self.fake_config(), {f"discord.channel_prompts.{CHANNEL}": self.expected(repo)})
        homes = {json.loads(l)["home"] for l in self.log.read_text().splitlines()
                 if json.loads(l)["argv"][0] == "config"}
        self.assertEqual(homes, {str(self.home / "profiles" / "if-pm")})
        local = json.loads((repo / ".issue-flow.hermes.local.json").read_text())
        self.assertEqual(local["notifyTarget"], f"discord:{CHANNEL}")

    def test_explicit_notify_target_is_kept(self):
        out = self.add("widgets", "acme", None, "--discord-channel", CHANNEL, "--notify-target", "discord:7")
        self.assertEqual(out["project"]["notifyTarget"], "discord:7")

    def test_unchanged_prompt_is_not_written_again(self):
        repo = self.make_repo("w", remote="https://github.com/acme/widgets.git")
        self.add("widgets", "acme", repo, "--discord-channel", CHANNEL)
        config = self.home / "profiles" / "if-pm" / "config.yaml"
        before = (config.read_bytes(), config.stat().st_mtime_ns)
        self.ok("set", "--slug", "widgets", "--client", "acme", "--discord-channel", CHANNEL)
        self.assertEqual((config.read_bytes(), config.stat().st_mtime_ns), before)

    def test_config_set_and_unset_are_never_called(self):
        repo = self.make_repo("w", remote="https://github.com/acme/widgets.git")
        self.add("widgets", "acme", repo, "--discord-channel", CHANNEL)
        self.ok("set", "--slug", "widgets", "--discord-channel", CHANNEL2)
        self.ok("remove", "--slug", "widgets")
        self.assertEqual([c for c in self.calls() if c[0] == "config" and c[1] != "get"], [])

    def test_other_keys_of_config_yaml_are_kept(self):
        config = self.home / "profiles" / "if-pm" / "config.yaml"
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
        config = self.home / "profiles" / "if-pm" / "config.yaml"
        config.write_text("discord: {require_mention: false}\n")
        repo = self.make_repo("w", remote="https://github.com/acme/widgets.git")
        self.fails("add", "--slug", "widgets", "--client", "acme", "--path", str(repo),
                   "--discord-channel", CHANNEL, text="not a block mapping")
        self.assertEqual(config.read_text(), "discord: {require_mention: false}\n")
        self.assertFalse(self.registry.exists())

    def test_a_prompt_that_does_not_read_back_fails_closed(self):
        repo = self.make_repo("w", remote="https://github.com/acme/widgets.git")
        broken = self.tmp / "hermes-broken"     # a `config get` that never sees the written entry
        broken.write_text(f"#!/bin/sh\nif [ \"$1\" = config ]; then echo 'Config key not set: x'; exit 1; fi\n"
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

    def test_prompt_template_ends_with_a_character_the_cli_accepts(self):
        # the real `hermes config set` refuses a value that ends in ] or } (taken for a list/mapping)
        module = load_module()
        self.assertFalse(module.PROMPT.rstrip().endswith(("]", "}")))
        self.assertTrue(module.PROMPT.startswith("This channel"))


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


@unittest.skipUnless(shutil.which("hermes"), "the real `hermes` CLI is not on PATH")
class RealHermesConfig(unittest.TestCase):
    """The channel prompt written by projects.py, read by the REAL Hermes YAML reader
    (`hermes config get` on a temporary HERMES_HOME). Only `config set` (to build the starting file)
    and `config get` are run; nothing under the real ~/.hermes is touched."""

    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="projects-real-hermes-")).resolve()
        self.addCleanup(shutil.rmtree, self.tmp)
        self.profile = self.tmp / "profiles" / "if-pm"
        self.profile.mkdir(parents=True)
        self.config = self.profile / "config.yaml"
        self.hermes = shutil.which("hermes")
        self.patch = mock.patch.dict(os.environ, {"ISSUE_FLOW_HERMES_BIN": self.hermes})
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

    def test_the_cli_cannot_store_the_prompt_which_is_why_the_file_is_edited(self):
        text = self.m.prompt_text(self.entry())
        r = self.hermes_run("set", f"discord.channel_prompts.{CHANNEL}", text)
        self.assertNotEqual(r.returncode, 0)
        self.assertIn("looks like a list/mapping", r.stdout + r.stderr)
        self.assertFalse(self.config.exists() and CHANNEL in self.config.read_text())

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
        self.config.write_text("# my notes\n" + self.config.read_text() + "# trailer\n")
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
        content = self.config.read_text()
        self.assertTrue(content.startswith("# my notes\n"))
        self.assertTrue(content.endswith("# trailer\n"))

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


if __name__ == "__main__":
    unittest.main()
