"""Tests for hooks/planning-guard.py (contract 12.6).

Every case runs against a temporary Hermes home: <base>/hermes/profiles/if-pm with a state.db
built here (table `sessions`: id, source) and <base>/hermes/issue-flow/projects.json naming a
planning folder (a real git repository), a handed-off idea and nothing else. Most cases call
`evaluate` in-process with an explicit scratch root; the wire cases run copies of both hook files
from the temporary profile's hooks/ directory, as install.sh lays them out.

Placeholders in the command tables: F (the planning folder), O (another git repository), H (the
handed-off idea's folder), S (the scratch directory).
"""

import importlib.util
import json
import os
import re
import shutil
import sqlite3
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
PG = ROOT / "hooks" / "planning-guard.py"
RO = ROOT / "hooks" / "readonly-guard.py"


def load(name, path):
    spec = importlib.util.spec_from_file_location(name, path)
    mod = importlib.util.module_from_spec(spec)
    dwb, sys.dont_write_bytecode = sys.dont_write_bytecode, True
    try:
        spec.loader.exec_module(mod)
    finally:
        sys.dont_write_bytecode = dwb
    return mod


pg = load("planning_guard", PG)
ro = load("readonly_guard_for_planning_tests", RO)

GIT_ENV = {"GIT_AUTHOR_NAME": "t", "GIT_AUTHOR_EMAIL": "t@x", "GIT_COMMITTER_NAME": "t",
           "GIT_COMMITTER_EMAIL": "t@x", "GIT_CONFIG_NOSYSTEM": "1"}
TAIL = ("A planning room writes the plan only (idea.md, open-questions.md, docs/specs/). It never builds: "
        "no code, no working prototype, no scaffold, no repository, no install, no deploy. Describe the "
        "behaviour in the spec; a mockup is static HTML and CSS with no script. Building starts after the "
        "hand-off.")

BUILD = ["npm", "npx", "pnpm", "yarn", "bun", "deno", "node", "pip", "pip3", "pipx", "uv", "uvx", "poetry",
         "pipenv", "cargo", "go", "make", "cmake", "docker", "podman", "composer", "gem", "bundle", "dotnet",
         "mvn", "gradle", "terraform", "cdk", "sls", "serverless", "amplify", "aws", "sam", "vercel",
         "netlify", "wrangler", "flyctl"]


def git(*args, cwd):
    subprocess.run(["git", *args], cwd=cwd, check=True, capture_output=True, env=dict(os.environ, **GIT_ENV))


class Base(unittest.TestCase):
    def setUp(self):
        self.base = Path(tempfile.mkdtemp(prefix="planning-guard-test-")).resolve()
        self.addCleanup(shutil.rmtree, self.base)
        self.hermes = self.base / "hermes"
        self.profile = self.hermes / "profiles" / "if-pm"
        (self.profile / "hooks").mkdir(parents=True)
        self.home = self.base / "home"
        self.home.mkdir()
        self.scratch = self.base / "scratch"
        self.scratch.mkdir()
        self.F = self.base / "data" / "acme" / "_planning" / "inventory"
        self.H = self.base / "data" / "acme" / "_planning" / "old"
        self.O = self.base / "data" / "other"
        for d in (self.F, self.H, self.O):
            d.mkdir(parents=True)
            git("init", "-q", "-b", "main", cwd=d)
            (d / "idea.md").write_text("# idea\n")
            (d / "docs" / "specs").mkdir(parents=True)
            (d / "docs" / "specs" / "spec.md").write_text("# spec\n")
            (d / "docs" / "specs" / "render-spec.py").write_text("print('render')\n")
            git("add", "-A", cwd=d)
            git("commit", "-q", "-m", "idea: start", cwd=d)
        self.write_registry([{"slug": "inventory", "path": str(self.F), "status": "planning"},
                             {"slug": "old", "path": str(self.H), "status": "handed-off"}])
        self.db = self.profile / "state.db"
        con = sqlite3.connect(self.db)
        con.execute("CREATE TABLE sessions (id TEXT PRIMARY KEY, source TEXT, title TEXT)")
        con.executemany("INSERT INTO sessions (id, source) VALUES (?, ?)",
                        [("room-1", "bot_room"), ("cli-1", "cli"), ("tg-1", "telegram")])
        con.commit()
        con.close()
        self.env = {"PATH": os.environ.get("PATH", "/usr/bin:/bin"), "HOME": str(self.home)}
        self._pause, pg.DB_PAUSE = pg.DB_PAUSE, 0.0
        self.addCleanup(setattr, pg, "DB_PAUSE", self._pause)

    def write_registry(self, ideas):
        (self.hermes / "issue-flow").mkdir(parents=True, exist_ok=True)
        (self.hermes / "issue-flow" / "projects.json").write_text(
            json.dumps({"version": 1, "projects": [], "clients": [], "ideas": ideas}))

    def sub(self, text):
        """Replace the placeholders F, O, H and S (standing alone, or before a `/`) with real paths."""
        paths = {"F": self.F, "O": self.O, "H": self.H, "S": self.scratch}
        return re.sub(r"(?<![\w.~-])([FOHS])(?=[/\s;)'\"|&]|$)", lambda m: str(paths[m.group(1)]), text)

    def payload(self, tool, session="room-1", cwd=None, **tool_input):
        p = {"hook_event_name": "pre_tool_call", "tool_name": tool, "tool_input": tool_input,
             "cwd": str(cwd or self.home), "profile": "if-pm", "extra": {}}
        if session is not None:
            p["session_id"] = session
        return p

    def ev(self, tool, session="room-1", cwd=None, **tool_input):
        return pg.evaluate(self.payload(tool, session, cwd, **tool_input), environ=self.env,
                           roots=[str(self.scratch)], profile_home=str(self.profile))

    def term(self, command, cwd=None, session="room-1"):
        return self.ev("terminal", session=session, cwd=cwd, command=self.sub(command))


# --------------------------------------------------------------------------- 1. room turn or not

class NotARoomTurn(Base):
    """Outside a room turn the PM is not this guard's business: everything passes, fast."""

    def cases(self):
        yield "another source", dict(session="cli-1")
        yield "another source (telegram)", dict(session="tg-1")
        yield "no row", dict(session="no-such-session")
        yield "no session_id", dict(session=None)
        yield "empty session_id", dict(session="")

    WRITES = [
        ("terminal", dict(command="npm install && echo x > /etc/x && git push")),
        ("terminal", dict(command="cd /anywhere && make && python3 -c 'import os'")),
        ("write_file", dict(path="/etc/anything.js", content="<script>x</script>")),
        ("patch", dict(path="/elsewhere/a.py", old_string="a", new_string="b")),
        ("execute_code", dict(code="print(1)")),
        ("skill_manage", dict(action="create")),
        ("delegate_task", dict(goal="x")),
        ("cronjob", dict(action="create")),
    ]

    def test_each_case_allows_a_write_anywhere(self):
        for label, kw in self.cases():
            for tool, ti in self.WRITES:
                with self.subTest(case=label, tool=tool):
                    self.assertIsNone(self.ev(tool, **kw, **ti))

    def test_no_state_db_allows(self):
        self.db.unlink()
        for tool, ti in self.WRITES:
            with self.subTest(tool=tool):
                self.assertIsNone(self.ev(tool, **ti))

    def test_no_registry_does_not_matter_outside_a_room(self):
        (self.hermes / "issue-flow" / "projects.json").unlink()
        self.assertIsNone(self.ev("terminal", session="cli-1", command="echo x > /etc/x"))

    def test_the_room_session_itself_is_checked(self):
        self.assertIsNotNone(self.ev("terminal", command="npm install"))

    def test_a_session_id_with_sql_in_it_is_just_a_value(self):
        self.assertIsNone(self.ev("terminal", session="x' OR source='bot_room", command="npm install"))

    def test_the_database_is_opened_read_only(self):
        before = self.db.read_bytes()
        mtime = self.db.stat().st_mtime_ns
        self.ev("terminal", command="ls")
        self.ev("terminal", session="cli-1", command="ls")
        self.assertEqual(self.db.read_bytes(), before)
        self.assertEqual(self.db.stat().st_mtime_ns, mtime)
        self.assertEqual(sorted(p.name for p in self.profile.iterdir()), ["hooks", "state.db"])


class CopyOfTheMainPlan(Base):
    """Contract 12.32: nobody of the PM profile edits docs/specs/program/ by hand."""

    TEXT = "docs/specs/program/ is a read-only copy of the main plan; change the plan with idea amend"

    def test_a_room_turn_writes_nothing_below_it(self):
        for name in ("spec.md", "features/a.md", "README.md"):
            path = str(self.F / "docs/specs/program" / name)
            self.assertEqual(self.ev("write_file", path=path, content="x"), "write_file: " + self.TEXT)
            self.assertEqual(self.ev("patch", path=path, old_string="a", new_string="b"), "patch: " + self.TEXT)
        for command in ("echo x > F/docs/specs/program/a.md", "cp F/idea.md F/docs/specs/program/a.md",
                        "mkdir -p F/docs/specs/program", "cd F && tee docs/specs/program/a.md < idea.md"):
            with self.subTest(command=command):
                self.assertIn(self.TEXT, self.term(command) or "")
        self.assertIsNone(self.ev("write_file", path=str(self.F / "docs/specs/programme.md"), content="x"))

    def make_copy(self):
        (self.F / "docs/specs/program/features").mkdir(parents=True)
        (self.F / "docs/specs/features").mkdir()
        for name in ("program/a.md", "program/features/b.md", "features/c.md"):
            (self.F / "docs/specs" / name).write_text("x\n")

    def commit_copy(self):
        self.make_copy()
        git("add", "-A", cwd=self.F)
        git("commit", "-q", "-m", "copy", cwd=self.F)

    def refuse_git(self, sub, *commands):
        for command in commands:
            with self.subTest(command=command):
                self.assertEqual(self.term(command), "git %s: %s" % (sub, self.TEXT))

    def allow(self, *commands):
        for command in commands:
            with self.subTest(command=command):
                self.assertIsNone(self.term(command))

    FORMS = {"add": "add %s", "commit": "commit -m x %s", "mv": "mv %s docs/specs/z.md", "rm": "rm -r %s",
             "restore": "restore %s"}

    def test_git_on_a_path_of_the_copy_in_a_room_turn(self):
        """A path at or below the copy is refused, also when there is no copy."""
        for made in (False, True):
            if made:
                self.make_copy()
            for sub, form in self.FORMS.items():
                self.refuse_git(sub, *(command % (form % path) for path in (
                    "docs/specs/program", "docs/specs/program/", "docs/specs/program/a.md", "./docs/x/../specs/program/a.md",
                    "-- docs/specs/program/a.md", "docs/specs/program/*", "'docs/specs/program/*.md'",
                    "idea.md docs/specs/program/a.md", "F/docs/specs/program/a.md", ":/docs/specs/program/a.md")
                    for command in ("cd F && git %s", "git -C F %s")))
                self.refuse_git(sub, "git -C F/docs/specs " + form % "program/a.md",
                                "cd F/docs && git -C specs " + form % "-- program/a.md",
                                "P=docs/specs/program; cd F && git " + form % "$P/a.md")
        self.refuse_git("mv", "cd F && git mv idea.md docs/specs/program/a.md")
        self.refuse_git("commit", "cd F && git commit docs/specs/program/a.md -m x",
                        "cd F && git commit --only --message x docs/specs/program/a.md")
        self.refuse_git("rm", "cd F && git rm --cached docs/specs/program/a.md", "cd F && git rm -rf docs/specs/program")
        self.refuse_git("restore", "cd F && git restore --staged docs/specs/program/a.md",
                        "cd F && git restore -s HEAD~1 docs/specs/program/a.md")

    def test_git_on_a_path_that_holds_the_copy(self):
        self.make_copy()
        for sub, form in self.FORMS.items():
            self.refuse_git(sub, *("cd F && git " + form % path for path in (
                "docs/specs", "docs/", "docs", ".", "F", ":/", "-- .", "docs/specs/prog*", "'docs/*'", "'*.md'", "docs/*",
                "'docs/specs/p\\rogram/a.md'", "docs/{specs,x}/a.md", "':(icase)docs/specs/PROGRAM/a.md'", "':!idea.md'",
                "\"$UNSET\"", "$(cat S/list)")))
            self.refuse_git(sub, "cd F/docs/specs && git " + form % ".", "git -C F/docs " + form % "specs",
                            "cat S/list | xargs git -C F " + form % "", "find F -exec git -C F " + form % "{}" + " \\;")

    def test_git_on_the_whole_tree_with_a_copy(self):
        self.make_copy()
        self.refuse_git("add", "cd F && git add -A", "cd F && git add -u", "cd F/docs/specs/features && git add --all",
                        "cd F && git add -p -U 3", "cd F && git add --chmod +x -A", "cd F && git add -A .",
                        "cd F && git add --pathspec-from-file=S/list", "cd F && git add --pathspec-from S/list")
        self.refuse_git("commit", "cd F && git commit -am x", "cd F && git commit --all -m x", "cd F && git commit -qa -m x",
                        "cd F && git commit -p", "cd F && git commit --interactive", "A=-a; cd F && git commit $A -m x",
                        "cd F && git commit -m x --pathspec-from-file S/list")
        self.refuse_git("restore", "cd F && git restore -p", "cd F && git restore --pathspec-from-file=S/list")
        self.refuse_git("rm", "cd F && git rm --pathspec-from-file=S/list")

    def test_git_beside_the_copy_is_allowed(self):
        self.make_copy()
        self.allow("cd F && git add idea.md docs/specs/spec.md docs/specs/features && git commit -m x",
                   "cd F && git add docs/specs/*.md && git commit -m 'spec: draft'", "cd F/docs/specs/features && git add .",
                   "cd F && git add 'docs/specs/features/*.md' ':/idea.md' docs/specs/programme.md",
                   "cd F && git add -A idea.md docs/specs/features", "cd F && git add -u docs/specs/spec.md",
                   "cd F && git commit -m . docs/specs/spec.md", "cd F && git commit -m docs/specs/program",
                   "cd F && git commit --message docs", "cd F && git commit -uall -m x", "cd F && git commit --amend --no-edit",
                   "cd F && git commit -m \"$(cat <<'EOF'\nspec: a\nEOF\n)\"", "cd F && git commit -F S/message",
                   "cd F && git mv docs/specs/spec.md docs/specs/spec-v2.md", "cd F && git rm docs/specs/features/c.md",
                   "cd F && git restore idea.md", "cd F && git restore --source HEAD --staged docs/specs/spec.md",
                   "cd F && git status && git diff docs/specs/program && git log -- docs/specs/program")

    def test_the_usual_commits_without_a_copy(self):
        self.allow("cd F && git add -A && git commit -m x", "cd F && git add . && git commit -am x", "cd F && git add docs/specs",
                   "cd F && git commit -m x docs", "cd F && git rm -r --cached docs/specs", "cd F && git restore --staged .",
                   "cd F && git restore docs", "cd F && git restore --source=HEAD docs", "cd F && git add '*.md'")

    def test_a_copy_that_only_git_knows(self):
        """The folder is gone, but git can bring it back or record that it is gone."""
        self.commit_copy()
        shutil.rmtree(self.F / "docs/specs/program")
        self.refuse_git("restore", "cd F && git restore .", "cd F && git restore docs/specs")
        self.refuse_git("add", "cd F && git add -A")
        self.refuse_git("commit", "cd F && git commit -am x")
        git("add", "-A", cwd=self.F)
        self.allow("cd F && git restore docs/specs", "cd F && git add -A")
        self.refuse_git("restore", "cd F && git restore --staged .", "cd F && git restore -S docs",
                        "cd F && git restore --source=HEAD .", "cd F && git restore -sHEAD .", "cd F && git restore -s $UNSET .")
        git("commit", "-q", "-m", "gone", cwd=self.F)
        self.allow("cd F && git restore --staged .", "cd F && git restore --source HEAD .")
        self.refuse_git("restore", "cd F && git restore --source HEAD~1 .", "cd F && git restore --source no-such-commit .")

    def test_another_session_of_the_pm(self):
        (self.O / "docs" / "specs" / "program").mkdir()
        (self.O / "link").symlink_to(self.O / "docs" / "specs" / "program")
        path = str(self.O / "docs/specs/program/spec.md")
        body = "*** Begin Patch\n*** Update File: %s\n@@\n-a\n+b\n*** End Patch"
        for session in ("cli-1", "tg-1", "no-such-session", None):
            with self.subTest(session=session):
                for tool, kw in (("write_file", dict(path=path, content="x")),
                                 ("patch", dict(path=path, old_string="a", new_string="b")),
                                 ("patch", dict(patch=body % path)),
                                 ("patch", dict(patch=body % "docs/specs/program/spec.md")),
                                 ("write_file", dict(path="docs/specs/x/../program/a.md", content="x")),
                                 ("write_file", dict(path="link/a.md", content="x"))):
                    self.assertEqual(self.ev(tool, session=session, cwd=self.O, **kw), self.TEXT, kw)
                self.assertEqual(self.ev("write_file", session=session, cwd=self.O / "docs" / "specs",
                                         path="program/a.md", content="x"), self.TEXT)

    def test_every_other_write_outside_a_room_is_allowed(self):
        for path in ("docs/specs/spec.md", "docs/specs/programs/a.md", "docs/program/a.md", "src/program/a.py"):
            self.assertIsNone(self.ev("write_file", session="cli-1", path=str(self.O / path), content="x"))
        self.assertIsNone(self.term("echo x > O/docs/specs/program/a.md", session="cli-1"))
        for tool_input in ({}, {"path": 5}, {"patch": ["x"]}):
            self.assertIsNone(self.ev("patch", session="cli-1", **tool_input))
        self.assertIsNone(pg.evaluate({"tool_name": "write_file", "tool_input": "x"}, profile_home=str(self.profile)))


class UnreadableDatabase(Base):
    def test_garbage_database_blocks_after_three_tries(self):
        self.db.write_bytes(b"this is not a database" * 100)
        tries = []
        real = sqlite3.connect

        def counting(*a, **k):
            tries.append(a)
            return real(*a, **k)
        pg.sqlite3.connect = counting
        try:
            out = self.ev("terminal", session="cli-1", command="ls")
        finally:
            pg.sqlite3.connect = real
        self.assertIsNotNone(out)
        self.assertIn("cannot be read", out)
        self.assertEqual(len(tries), 3)
        self.assertTrue(all("mode=ro" in a[0] for a in tries))

    def test_a_database_without_the_sessions_table_blocks(self):
        self.db.unlink()
        sqlite3.connect(self.db).close()
        self.assertIn("cannot be read", self.ev("terminal", command="ls"))

    def test_three_tries_are_paced(self):
        pg.DB_PAUSE = 0.3
        self.db.write_bytes(b"garbage" * 300)
        t0 = time.monotonic()
        self.assertIsNotNone(self.ev("terminal", command="ls"))
        self.assertGreaterEqual(time.monotonic() - t0, 0.55)


# --------------------------------------------------------------------------- 2. tools

NEW_BLOCKED_TOOLS = {   # contract 12.193, and the old name of cronjob_manage
    "cronjob_manage": "cronjob_manage is blocked in a planning room: cronjob_manage schedules work outside the room",
    "cronjob": "cronjob is blocked in a planning room: cronjob schedules work outside the room",
    "browser_exec": "browser_exec is blocked in a planning room: browser_exec runs code this guard cannot inspect",
    "browser_cdp": "browser_cdp is blocked in a planning room: browser_cdp sends browser commands this guard cannot inspect",
}


BOARD_REASONS = {   # contract 12.201
    tool: "%s changes a board, and a planning room starts no work" % tool for tool in (
        "kanban_create", "kanban_unblock", "kanban_link", "kanban_complete", "kanban_block", "kanban_comment",
        "kanban_request_review", "kanban_request_changes", "kanban_attach", "kanban_attach_url", "kanban_schedule",
        "kanban_heartbeat")
}
BOARD_READS = ("kanban_list", "kanban_show", "kanban_attachments")
CONNECTION_ACTIONS = ("connect", "reconnect", "display", "rename", "install", "enable", "disable", "remove",
                      "authorize")   # each action of Hermes 1.1.2 but status
CONNECTION_REASON = "manage_connections %s changes the accounts or servers of this machine"


class Tools(Base):
    def test_the_matcher_of_each_guard_has_each_tool_that_the_guard_knows(self):
        install = (ROOT / "install.sh").read_text(encoding="utf-8")
        for key, known in (("GUARD_MATCHER", ro.GUARDED_TOOLS),
                           ("PLANNING_MATCHER", pg.CHECKED_TOOLS | set(pg.BLOCKED_TOOLS) | pg.BOARD_TOOLS)):
            with self.subTest(key=key):
                self.assertEqual(sorted(re.search("^%s='([^']+)'" % key, install, re.M)[1].split("|")), sorted(known))

    def test_each_blocked_tool(self):
        for tool in ("execute_code", "skill_manage", "delegate_task", "cronjob"):
            with self.subTest(tool=tool):
                out = self.ev(tool, code="print(1)")
                self.assertIsNotNone(out)
                self.assertIn(tool, out)

    def test_the_text_of_each_tool_of_hermes_1_1_2(self):
        for interview in (False, True):
            for tool, reason in NEW_BLOCKED_TOOLS.items():
                with self.subTest(tool=tool, interview=interview):
                    self.assertEqual(self.ask(tool, interview), reason)

    def test_input_for_a_running_program_is_blocked(self):
        for interview in (False, True):
            for tool in ("process_manage", "process"):
                for action in ("write", "submit"):
                    with self.subTest(tool=tool, action=action, interview=interview):
                        self.assertEqual(self.ask(tool, interview, action=action, session_id="p", data="x"),
                                         "%s %s sends input to a program that this guard cannot inspect" % (tool, action))

    def test_the_other_actions_of_process_manage_pass(self):
        for interview in (False, True):
            for tool in ("process_manage", "process"):
                for action in ("list", "poll", "log", "wait", "kill", "close"):
                    with self.subTest(tool=tool, action=action, interview=interview):
                        self.assertIsNone(self.ask(tool, interview, action=action, session_id="p"))

    def test_process_manage_without_arguments_is_blocked(self):
        for interview in (False, True):
            payload = dict(self.payload("process_manage"), tool_input=None)
            self.assertEqual(pg.evaluate(payload, environ=self.env, roots=[], profile_home=str(self.profile), interview=interview),
                             "tool_input missing or not an object for process_manage")

    def test_each_of_them_passes_outside_a_room(self):
        for tool in [*NEW_BLOCKED_TOOLS, "process_manage", "process"]:
            with self.subTest(tool=tool):
                self.assertIsNone(self.ev(tool, session="cli-1", action="submit", session_id="p", data="x"))

    def test_a_board_tool_that_changes_something_is_blocked(self):
        for interview in (False, True):
            for tool, reason in BOARD_REASONS.items():
                with self.subTest(tool=tool, interview=interview):
                    self.assertEqual(self.ask(tool, interview), reason)

    def test_a_board_tool_that_only_reads_passes(self):
        for interview in (False, True):
            for tool in BOARD_READS:
                with self.subTest(tool=tool, interview=interview):
                    self.assertIsNone(self.ask(tool, interview))

    def test_each_action_of_manage_connections_but_status_is_blocked(self):
        for interview in (False, True):
            for action in CONNECTION_ACTIONS:
                with self.subTest(action=action, interview=interview):
                    self.assertEqual(self.ask("manage_connections", interview, action=action), CONNECTION_REASON % action)

    def test_the_status_of_manage_connections_passes_with_and_without_the_action(self):
        for interview in (False, True):
            for args in ({}, {"action": "status"}, {"action": " Status "}, {"action": ""}, {"action": None}):
                with self.subTest(args=args, interview=interview):
                    self.assertIsNone(self.ask("manage_connections", interview, **args))

    def test_manage_connections_without_arguments_is_blocked(self):
        for interview in (False, True):
            payload = dict(self.payload("manage_connections"), tool_input=None)
            self.assertEqual(pg.evaluate(payload, environ=self.env, roots=[], profile_home=str(self.profile), interview=interview),
                             "tool_input missing or not an object for manage_connections")

    def test_the_board_and_account_tools_pass_outside_a_room(self):
        for tool in [*BOARD_REASONS, *BOARD_READS]:
            with self.subTest(tool=tool):
                self.assertIsNone(self.ev(tool, session="cli-1"))
        for action in (*CONNECTION_ACTIONS, "status"):
            with self.subTest(action=action):
                self.assertIsNone(self.ev("manage_connections", session="cli-1", action=action))

    def ask(self, tool, interview, **tool_input):
        return pg.evaluate(self.payload(tool, **tool_input), environ=self.env, roots=[str(self.scratch)],
                           profile_home=str(self.profile), interview=interview)

    def test_tools_the_hook_is_not_registered_for_are_not_checked(self):
        for tool in ("read_file", "search_files", "web_search", "browser_navigate"):
            with self.subTest(tool=tool):
                self.assertIsNone(self.ev(tool, path="/etc/passwd"))

    def test_bad_payloads_in_a_room_turn_block(self):
        for p in ({"session_id": "room-1"}, {"session_id": "room-1", "tool_name": ""},
                  {"session_id": "room-1", "tool_name": "terminal"},
                  {"session_id": "room-1", "tool_name": "terminal", "tool_input": "ls"},
                  {"session_id": "room-1", "tool_name": "terminal", "tool_input": {}},
                  {"session_id": "room-1", "tool_name": "write_file", "tool_input": {"content": "x"}}):
            with self.subTest(p=p):
                self.assertIsNotNone(pg.evaluate(p, environ=self.env, roots=[str(self.scratch)],
                                                 profile_home=str(self.profile)))

    def test_not_an_object_blocks(self):
        for p in (None, [], "x", 3):
            self.assertIsNotNone(pg.evaluate(p, environ=self.env, profile_home=str(self.profile)))


# --------------------------------------------------------------------------- 4. the file rule

ALLOWED_FILES = ["idea.md", "open-questions.md", "questions.json", "docs/specs/spec.md", "docs/specs/repositories.json",
                 "docs/specs/mockups/home.html", "docs/specs/mockups/style.css", "docs/specs/diagram.svg",
                 "docs/specs/a.png", "docs/specs/a.jpg", "docs/specs/a.jpeg", "docs/specs/a.gif",
                 "docs/specs/a.webp", "docs/specs/A.PNG", "docs/specs/features/x/deep.md",
                 "docs/specs/render-spec.py", "docs/specs/assets/mermaid.min.js"]
REFUSED_FILES = ["README.md", "notes.md", "package.json", "docs/questions.json", "questions.js", "index.html", "src/app.js", "docs/readme.md",
                 "docs/specs/app.js", "docs/specs/run.sh", "docs/specs/main.py", "docs/specs/other.py",
                 "docs/specs/assets/app.js", "docs/specs/mockups/app.ts", "docs/specs/Makefile",
                 "docs/specs/x.html.js", "docs/specs/assets/mermaid.js", "docs/render-spec.py",
                 "Dockerfile", ".github/workflows/ci.yml", ".git/config", ".git/hooks/pre-commit",
                 "docs/specs/.git/x.md", "idea.md/x.md", "docs/specs"]


class FileRule(Base):
    def test_write_file_and_patch_on_each_allowed_path(self):
        for rel in ALLOWED_FILES:
            for tool in ("write_file", "patch"):
                with self.subTest(rel=rel, tool=tool):
                    self.assertIsNone(self.ev(tool, path=str(self.F / rel), content="plain",
                                              old_string="a", new_string="b"))

    def test_write_file_and_patch_on_each_refused_path(self):
        for rel in REFUSED_FILES:
            for tool in ("write_file", "patch"):
                with self.subTest(rel=rel, tool=tool):
                    self.assertIsNotNone(self.ev(tool, path=str(self.F / rel), content="x",
                                                 old_string="a", new_string="b"))

    def test_v4a_patch_bodies(self):
        ok = "*** Begin Patch\n*** Update File: %s\n@@\n-a\n+b\n*** End Patch\n" % (self.F / "docs/specs/spec.md")
        self.assertIsNone(self.ev("patch", mode="patch", patch=ok))
        bad = "*** Begin Patch\n*** Add File: %s\n+console.log(1)\n*** End Patch\n" % (self.F / "src/app.js")
        self.assertIsNotNone(self.ev("patch", mode="patch", patch=bad))
        move = ("*** Begin Patch\n*** Update File: %s\n*** Move to: %s\n@@\n-a\n+b\n*** End Patch\n"
                % (self.F / "docs/specs/spec.md", self.F / "docs/specs/spec.py"))
        self.assertIsNotNone(self.ev("patch", mode="patch", patch=move))

    def test_relative_tool_paths_resolve_against_cwd(self):
        self.assertIsNone(self.ev("write_file", cwd=self.F, path="docs/specs/x.md", content="x"))
        self.assertIsNotNone(self.ev("write_file", cwd=self.F, path="src/x.js", content="x"))
        self.assertIsNotNone(self.ev("write_file", path="docs/specs/x.md", content="x"))   # cwd = home

    def test_scratch_stays_writable(self):
        self.assertIsNone(self.ev("write_file", path=str(self.scratch / "anything.js"), content="x"))
        self.assertIsNone(self.term("echo x > S/build.log && mkdir -p S/a/b && cp F/idea.md S/idea.bak"))

    def test_outside_every_folder_is_refused(self):
        for path in ("/etc/x.md", str(self.home / "x.md"), str(self.O / "docs/specs/spec.md"),
                     str(self.base / "data" / "x.md"), "~/notes.md"):
            with self.subTest(path=path):
                self.assertIsNotNone(self.ev("write_file", path=path, content="x"))

    def test_a_handed_off_ideas_folder_is_not_writable(self):
        self.assertIsNotNone(self.ev("write_file", path=str(self.H / "docs/specs/spec.md"), content="x"))
        self.assertIsNotNone(self.term("echo x > H/idea.md"))
        self.assertIsNotNone(self.term("cd H && git add -A && git commit -m x"))
        self.assertIsNotNone(self.term("python3 H/docs/specs/render-spec.py"))

    def test_an_amended_ideas_folder_is_writable_and_a_handed_off_one_is_not(self):
        # Contract 12.33: `idea amend` sets the status back to `planning`, and the guard needs no rule of its own.
        write = {"path": str(self.H / "docs/specs/spec.md"), "content": "x"}
        self.assertIsNotNone(self.ev("write_file", **write))
        self.write_registry([{"slug": "old", "path": str(self.H), "status": "planning", "stage": "plan",
                              "amending": {"commit": "a" * 40, "handedOff": True}}])
        self.assertIsNone(self.ev("write_file", **write))
        self.assertIsNone(self.term("cd H && git add -A && git commit -m x"))

    def test_no_registry_blocks_every_write(self):
        (self.hermes / "issue-flow" / "projects.json").unlink()
        out = self.ev("write_file", path=str(self.F / "idea.md"), content="x")
        self.assertIn("no planning idea is registered", out)
        self.assertIsNotNone(self.term("cd F && git add -A && git commit -m x"))
        self.assertIsNone(self.term("ls F && cat F/idea.md"))   # reading is fine

    def test_a_registry_with_no_idea_or_a_broken_one_blocks_every_write(self):
        for text in ('{"version": 1, "projects": []}', "not json", '{"ideas": "x"}',
                     '{"ideas": [{"path": "relative/path", "status": "planning"}]}'):
            with self.subTest(text=text):
                (self.hermes / "issue-flow" / "projects.json").write_text(text)
                self.assertIsNotNone(self.ev("write_file", path=str(self.F / "idea.md"), content="x"))

    def test_the_registry_path_is_resolved(self):
        link = self.base / "link-to-planning"
        os.symlink(self.F, link)
        self.write_registry([{"path": str(link), "status": "planning"}])
        self.assertIsNone(self.ev("write_file", path=str(self.F / "idea.md"), content="x"))
        self.assertIsNone(self.ev("write_file", path=str(link / "idea.md"), content="x"))

    def test_an_idea_without_status_counts(self):
        self.write_registry([{"path": str(self.F)}])
        self.assertIsNone(self.ev("write_file", path=str(self.F / "idea.md"), content="x"))

    def test_dot_dot_out_of_the_folder(self):
        for path in ("docs/specs/../../src/app.md", "docs/specs/../../../escape.md", "../inventory2/idea.md",
                     "docs/../../old/idea.md"):
            with self.subTest(path=path):
                self.assertIsNotNone(self.ev("write_file", path=str(self.F) + "/" + path, content="x"))
                self.assertIsNotNone(self.term("cd F && echo x > %s" % path))
        self.assertIsNone(self.ev("write_file", path=str(self.F / "docs/specs/x/../y.md"), content="x"))

    def test_symlinks_out_of_the_folder(self):
        os.symlink(self.O, self.F / "docs" / "specs" / "out")
        os.symlink(self.O / "idea.md", self.F / "docs" / "specs" / "out.md")
        os.symlink(self.F / "src-not-there.js", self.F / "docs" / "specs" / "dangling.md")
        for rel in ("docs/specs/out/spec.md", "docs/specs/out.md", "docs/specs/dangling.md"):
            with self.subTest(rel=rel):
                self.assertIsNotNone(self.ev("write_file", path=str(self.F / rel), content="x"))
                self.assertIsNotNone(self.term("echo x > F/%s" % rel))
                self.assertIsNotNone(self.term("cd F && tee %s < /dev/null" % rel))

    def test_a_hard_link_to_a_file_elsewhere_is_refused(self):
        os.link(self.O / "idea.md", self.F / "docs" / "specs" / "hl.md")
        self.assertIsNotNone(self.ev("write_file", path=str(self.F / "docs/specs/hl.md"), content="x"))
        self.assertIsNotNone(self.term("echo x >> F/docs/specs/hl.md"))

    def test_a_planning_folder_under_a_scratch_root_still_follows_the_file_rule(self):
        out = pg.evaluate(self.payload("write_file", path=str(self.F / "src/app.js"), content="x"),
                          environ=self.env, roots=[str(self.base)], profile_home=str(self.profile))
        self.assertIsNotNone(out)


SHELL_ALLOWED = [
    "echo x > F/idea.md",
    "echo x >> F/open-questions.md",
    "cd F && echo x > idea.md",
    "cd F; echo x > docs/specs/spec.md",
    "cat > F/docs/specs/spec.md <<'EOF'\n# Spec\n$(npm install) is only text here\nEOF",
    "printf '%s' x | tee F/docs/specs/a.json",
    "echo x | tee -a F/docs/specs/mockups/home.html F/docs/specs/mockups/style.css",
    "cp F/idea.md F/docs/specs/idea-copy.md",
    "cd F && cp idea.md docs/specs/idea.md",
    "mv F/docs/specs/spec.md F/docs/specs/spec-v2.md",
    "cd F && mkdir -p docs/specs/features",
    "mkdir -p F/docs/specs/assets F/docs/specs/mockups/screens",
    "cd F && mkdir docs/specs/new && touch docs/specs/new/a.md",
    "cd F && touch docs/specs/mockups/x.html",
    "sed -i s/a/b/ F/docs/specs/spec.md",
    "chmod +x F/docs/specs/render-spec.py",
    "rm F/docs/specs/spec.md",
    "rmdir F/docs/specs/empty",
    "curl -sS -o F/docs/specs/assets/mermaid.min.js https://cdn.jsdelivr.net/npm/mermaid/dist/mermaid.min.js",
    "echo x > S/notes.txt",
    "ls F; cat F/idea.md; grep -rn npm F/docs/specs",
    "echo '<script>' > F/docs/specs/x.md",
    "cd F && echo '<svg onload=x>' > docs/specs/a.svg",
    "echo x 2>/dev/null > F/docs/specs/a.md",
    "true",
    "",
]
SHELL_REFUSED = [
    "echo x > F/src/app.js",
    "cd F && echo x > src/app.js",
    "echo x > F/docs/specs/app.js",
    "echo x > F/README.md",
    "echo x > F/package.json",
    "echo x > F/.git/config",
    "echo x > F/.git/hooks/pre-commit",
    "echo x >> F/index.html",
    "echo x > F/docs/specs/*.md",
    "echo x > O/docs/specs/spec.md",
    "cat > F/src/x.py <<EOF\nprint(1)\nEOF",
    "cat <<EOF > F/docs/specs/run.sh\nnpm i\nEOF",
    "tee F/src/x.js < /dev/null",
    "echo x | tee -a F/docs/specs/ok.md F/x.js",
    "cp F/idea.md F/main.py",
    "cd F && cp idea.md app.js",
    "cp F/idea.md F/docs/specs/",
    "mv F/idea.md F/app.js",
    "mv F/src F/docs/specs/src.md",
    "mkdir F/src",
    "cd F && mkdir -p src/components",
    "mkdir -p F/docs/specs/../../src",
    "mkdir -p F/.git/hooks",
    "touch F/Makefile",
    "install -m 755 F/idea.md F/run.sh",
    "dd if=/dev/zero of=F/app.bin",
    "sed -i s/a/b/ F/src/x.js",
    "rm -rf F/docs/specs/mockups",
    "rm -rf F",
    "find F -delete",
    "cp -r O F/docs/specs/o.md",
    "cp -r O/. F/docs/specs/x.md",
    "cp -a O/idea.md F/docs/specs/x.md",
    "mv O F/docs/specs/o.md",
    "ln -s O F/docs/specs/o.md",
    "rsync -a O/ F/docs/specs/x.md",
    "tar -xf S/x.tar -C F/docs/specs",
    "unzip S/x.zip -d F/docs/specs",
    "curl -o F/app.js https://x/app.js",
    "wget -O F/docs/specs/x.sh https://x/x.sh",
    "time -o F/app.js true",
    "flock F/app.js true",
    "echo x > ~/notes.md",
    "echo x > /etc/planning-guard-test",
]


class ShellWrites(Base):
    def setUp(self):
        super().setUp()
        (self.F / "docs" / "specs" / "mockups").mkdir()
        (self.F / "docs" / "specs" / "empty").mkdir()
        (self.F / "src").mkdir()

    def test_allowed(self):
        for cmd in SHELL_ALLOWED:
            with self.subTest(cmd=cmd):
                self.assertIsNone(self.term(cmd))

    def test_refused(self):
        for cmd in SHELL_REFUSED:
            with self.subTest(cmd=cmd):
                self.assertIsNotNone(self.term(cmd))

    def test_cd_elsewhere_then_a_relative_write(self):
        for cmd in ("cd O && echo x > docs/specs/spec.md",
                    "cd F && cd O && echo x > idea.md",
                    "cd O; mkdir -p docs/specs/features",
                    "(cd F) ; echo x > docs/specs/a.md",
                    "(cd F && true); echo x > idea.md",
                    "false && cd F; echo x > idea.md",
                    "true || cd F; echo x > idea.md",
                    "cd F | true; echo x > idea.md",
                    "cd F & echo x > idea.md",
                    "{ cd F; }; echo x > idea.md",
                    "if true; then cd F; fi; echo x > idea.md",
                    "cd F/nowhere; echo x > ../idea.md",
                    "pushd F; echo x > idea.md",
                    "builtin cd F; echo x > idea.md",
                    "CDPATH=O; cd docs; echo > specs/a.md",
                    "cd F && env -C O touch docs/specs/a.md",
                    "find O -name x -execdir touch docs/specs/a.md \\;",
                    "cd() { :; }; cd F; echo x > idea.md",
                    "function cd { :; }; cd F; echo x > idea.md"):
            with self.subTest(cmd=cmd):
                self.assertIsNotNone(self.term(cmd))

    def test_a_cd_in_the_workdir_argument(self):
        self.assertIsNone(self.ev("terminal", command="echo x > idea.md", workdir=str(self.F)))
        self.assertIsNotNone(self.ev("terminal", command="echo x > idea.md", workdir=str(self.O)))

    def test_nested_shells_and_substitutions(self):
        for cmd in ("bash -c 'echo x > F/src/a.js'", "sh -c \"cd F && echo x > app.js\"",
                    "eval 'echo x > F/app.js'", "echo $(echo x > F/app.js)", "echo `touch F/app.js`",
                    "bash <<EOF\necho x > F/app.js\nEOF", "xargs touch < S/list",
                    "echo F/app.js | xargs touch", "find F -exec touch {}.js \\;"):
            with self.subTest(cmd=cmd):
                self.assertIsNotNone(self.term(cmd))
        self.assertIsNone(self.term("bash -c 'cd F && echo x > docs/specs/a.md'"))


# --------------------------------------------------------------------------- 5. the content rule

class ContentRule(Base):
    BAD = ["<script>alert(1)</script>", "<SCRIPT src=x>", "<a href=\"javascript:go()\">x</a>",
           "<a href='JavaScript:x'>", "<button onclick=\"go()\">", "<body onLoad = 'x'>",
           "<svg>\n<rect\nonmouseover=\"x\"/></svg>", "<img src=x onerror=x>"]
    GOOD = ["<html><body><h1>Inventory</h1><style>h1{color:red}</style></body></html>",
            "<svg viewBox='0 0 1 1'><rect width='1' height='1'/></svg>",
            "<p>Turn it on: the description = text</p>", "<p>scripted is a word</p>"]

    def test_write_file_patterns_in_html_and_svg(self):
        for suffix in (".html", ".svg", ".HTML"):
            for text in self.BAD:
                with self.subTest(suffix=suffix, text=text):
                    self.assertIsNotNone(self.ev("write_file", path=str(self.F / ("docs/specs/m" + suffix)),
                                                 content=text))
            for text in self.GOOD:
                with self.subTest(suffix=suffix, text=text):
                    self.assertIsNone(self.ev("write_file", path=str(self.F / ("docs/specs/m" + suffix)),
                                              content=text))

    def test_patch_new_string(self):
        path = str(self.F / "docs/specs/mockups/home.html")
        for text in self.BAD:
            with self.subTest(text=text):
                self.assertIsNotNone(self.ev("patch", path=path, old_string="<p>", new_string=text))
        self.assertIsNone(self.ev("patch", path=path, old_string="<p>", new_string="<p class=x>"))
        # a handler added at the start of new_string still counts
        self.assertIsNotNone(self.ev("patch", path=path, old_string="<div ", new_string="onclick=x>"))

    def test_patch_body_added_lines(self):
        for text in ("<script>x</script>", "onclick=go()", "<a href=javascript:x>"):
            body = ("*** Begin Patch\n*** Update File: %s\n@@\n <div\n-old\n+%s\n*** End Patch\n"
                    % (self.F / "docs/specs/mockups/home.html", text))
            with self.subTest(text=text):
                self.assertIsNotNone(self.ev("patch", mode="patch", patch=body))
        # removed and context lines are not checked
        body = ("*** Begin Patch\n*** Update File: %s\n@@\n <script>old</script>\n-<script>x</script>\n+<p>ok</p>\n"
                "*** End Patch\n" % (self.F / "docs/specs/mockups/home.html"))
        self.assertIsNone(self.ev("patch", mode="patch", patch=body))
        udiff = ("--- a/%s\n+++ b/%s\n@@ -1 +1 @@\n-a\n+<script>\n" % ("docs/specs/m.svg", "docs/specs/m.svg"))
        self.assertIsNotNone(self.ev("patch", cwd=self.F, mode="patch", patch=udiff))

    def test_md_with_script_in_a_code_sample_is_allowed(self):
        text = "# Mockup notes\n\n```html\n<script>do not ship this</script>\n<a onclick=x>\n```\n"
        self.assertIsNone(self.ev("write_file", path=str(self.F / "docs/specs/notes.md"), content=text))
        self.assertIsNone(self.ev("patch", path=str(self.F / "docs/specs/spec.md"), old_string="a", new_string=text))
        self.assertIsNone(self.ev("write_file", path=str(self.F / "docs/specs/style.css"), content="a{}/*<script>*/"))

    def test_symlinked_markup_is_checked_by_its_real_suffix(self):
        os.symlink(self.F / "docs/specs/real.html", self.F / "docs/specs/alias.md")
        self.assertIsNotNone(self.ev("write_file", path=str(self.F / "docs/specs/alias.md"), content="<script>"))

    def test_markup_without_text_is_refused(self):
        self.assertIsNotNone(self.ev("write_file", path=str(self.F / "docs/specs/m.html")))
        self.assertIsNotNone(self.ev("write_file", path=str(self.F / "docs/specs/m.html"), content=["<p>"]))

    def test_scratch_markup_is_checked_too(self):
        self.assertIsNotNone(self.ev("write_file", path=str(self.scratch / "m.html"), content="<script>"))


# --------------------------------------------------------------------------- 6. terminal: git

class Git(Base):
    ALLOWED = [
        "cd F && git add -A && git commit -m x",
        "cd F && git add -A && git commit -m \"spec: features and open questions\"",
        "cd F && git status && git log --oneline -5 && git diff HEAD",
        "git -C F add idea.md",
        "git -C F commit -m 'spec: draft'",
        "git -C O status",
        "git -C O log",
        "cd F/docs/specs && git add . && git commit -m x",
        "cd F && git mv docs/specs/spec.md docs/specs/spec-v2.md",
        "cd F && git rm docs/specs/spec.md",
        "cd F && git rm -r --cached docs/specs",
        "cd F && git restore idea.md",
        "cd F && git restore --staged .",
        "cd F && git init",
        "cd F && git init -b main",
        "git init F",
        "cd F && git -c user.name=PM -c user.email=pm@x commit -m x",
        "cd F && git --no-pager log",
        "cd F && git commit --amend --no-edit",
    ]
    REFUSED = [
        "git add -A",                                   # cwd = home: not a planning folder
        "git commit -m x",
        "cd O && git add -A",
        "cd O && git commit -m x",
        "git -C O commit -m x",
        "git -C O add .",
        "cd F && git -C O commit -m x",
        "cd H && git add -A && git commit -m x",
        "cd F && git push",
        "cd F && git push origin main",
        "cd F && git remote add origin https://x/y.git",
        "cd F && git config user.name x",
        "cd F && git clone https://x/y.git",
        "git clone https://x/y.git F/docs/specs/y.md",
        "cd F && git submodule add https://x/y.git",
        "cd F && git worktree add ../x",
        "cd F && git checkout -b x",
        "cd F && git switch -c x",
        "cd F && git reset --hard",
        "cd F && git merge x",
        "cd F && git stash",
        "cd F && git tag v1",
        "cd F && git branch x",
        "cd F && git apply S/x.patch",
        "cd F && git am S/x.patch",
        "cd F && git cherry-pick HEAD",
        "cd F && git clean -fdx",
        "cd F && git init ../new",
        "git init O",
        "git init",
        "git init S/new",
        "cd F && git init --template=S",
        "cd F && git init --separate-git-dir=S/g",
        "cd F && git init --bare",
        "cd F && git -c core.hooksPath=S commit -m x",
        "cd F && git -c commit.gpgSign=false commit -m x",
        "cd F && git --git-dir=O/.git commit -m x",
        "cd F && git --work-tree=O add -A",
        "cd F && git --exec-path=S commit -m x",
        "cd F && GIT_DIR=O/.git git commit -m x",
        "cd F && GIT_WORK_TREE=O git add -A",
        "cd F && env GIT_DIR=O/.git git commit -m x",
        "cd F && env GIT_INDEX_FILE=S/i git add -A",
        "export GIT_DIR=O/.git; cd F && git commit -m x",
        "cd F && HOME=S git commit -m x",
        "cd F && XDG_CONFIG_HOME=S git commit -m x",
        "V=GIT_DIR; export \"$V=O/.git\"",
        "export GIT_DIR",
        "read GIT_DIR < S/x; export GIT_DIR",
        "cd F && git mv idea.md app.py",
        "cd F && git mv idea.md docs/specs/run.sh",
        "cd F && git mv idea.md docs/specs/",
        "cd F && git mv docs/specs/spec.md ../outside.md",
        "cd F/../other && git add -A",
        "(cd F && git add -A); git commit -m x",
        "false && cd F; git commit -m x",
        "cd F && sh -c 'cd O && git commit -m x'",
        "cd F && env -C O git commit -m x",
        "cd F && sudo -D O git commit -m x",
        "cd F && time -f x git push",
        "cd F && exec -a x git push",
        "cd F && nice --adjustment 5 git push",
    ]

    def setUp(self):
        super().setUp()
        (self.H / "x").write_text("x")

    def test_allowed(self):
        for cmd in self.ALLOWED:
            with self.subTest(cmd=cmd):
                self.assertIsNone(self.term(cmd))

    def test_refused(self):
        for cmd in self.REFUSED:
            with self.subTest(cmd=cmd):
                self.assertIsNotNone(self.term(cmd))

    def test_a_nested_repository_inside_the_folder_is_not_the_planning_repository(self):
        nested = self.F / "docs" / "specs" / "nested"
        nested.mkdir()
        git("init", "-q", cwd=nested)
        self.assertIsNotNone(self.term("cd F/docs/specs/nested && git add -A"))

    def test_a_dot_git_file_is_not_a_planning_repository(self):
        other = self.base / "data" / "acme" / "_planning" / "gitfile"
        other.mkdir()
        (other / ".git").write_text("gitdir: %s\n" % (self.O / ".git"))
        self.write_registry([{"path": str(other), "status": "planning"}])
        self.assertIsNotNone(self.term("cd %s && git commit -m x" % other))

    def test_git_environment_from_the_process_blocks_state_changes(self):
        env = dict(self.env, GIT_DIR=str(self.O / ".git"))
        out = pg.evaluate(self.payload("terminal", command="cd %s && git commit -m x" % self.F),
                          environ=env, roots=[str(self.scratch)], profile_home=str(self.profile))
        self.assertIn("GIT_DIR", out)

    def test_the_real_commit_works_where_the_guard_allows_it(self):
        """The allowed form, run for real in the planning folder, commits there and nowhere else."""
        cmd = "cd %s && git add -A && git commit -q -m x" % self.F
        self.assertIsNone(self.ev("terminal", command=cmd))
        (self.F / "docs" / "specs" / "new.md").write_text("x")
        subprocess.run(["bash", "-c", cmd], cwd=self.home, check=True, env=dict(os.environ, **GIT_ENV))
        log = subprocess.run(["git", "log", "--oneline"], cwd=self.F, capture_output=True, text=True).stdout
        self.assertEqual(len(log.splitlines()), 2)


# --------------------------------------------------------------------------- 6. terminal: blocked commands

class BuildCommands(Base):
    FORMS = ["{c}", "{c} install", "env {c} run build", "env -i PATH=/usr/bin {c} build", "sudo {c} install",
             "sudo -u root {c}", "sh -c '{c} install'", "bash -lc \"cd F && {c} build\"", "true && {c} install",
             "true; {c} install", "ls | {c} install", "echo $({c} install)", "echo `{c} -v`",
             "xargs {c} < S/list", "/usr/bin/{c} install", "./{c} install", "command {c} install",
             "nohup {c} start &", "timeout 60 {c} test", "nice -n 5 {c}", "time {c}", "cd F && {c} init",
             "X={c}; $X install", "eval '{c} install'", "find F -exec {c} \\;", "bash <<EOF\n{c} install\nEOF"]

    def test_each_blocked_command_in_each_form(self):
        for c in BUILD:
            for form in self.FORMS:
                cmd = form.format(c=c)
                with self.subTest(cmd=cmd):
                    out = self.term(cmd)
                    self.assertIsNotNone(out)

    def test_the_reason_names_the_command(self):
        self.assertIn("npm is blocked whatever its arguments", self.term("npm --version"))
        self.assertIn("make is blocked", self.term("true && make"))

    def test_disguised_names(self):
        for cmd in ("pip3.11 install x", "node18 x.js", "python3.12 -m pip install x", "n''pm install",
                    "\\npm install", "$'\\x6e\\x70\\x6d' install", "/usr/bin/np? install", "/usr/bin/np[m] i",
                    "{npm,install}", "np*", "env -S 'npm install'", "env --split-string='npm i'",
                    "sudo -s npm i", "sudo -i npm i", "time -f %e npm i", "nice --adjustment 5 npm i",
                    "exec -a x npm i", "stdbuf -o 0 npm i", "xargs --max-args 1 npm", "hash -p /usr/bin/npm x",
                    "alias x=npm", "enable -f S/x.so x", "doas -s npm", "flock S/l npm i",
                    "flock S/l -c 'npm i'", "timeout --kill-after 5 10 npm i", "chrt -f 1 npm"):
            with self.subTest(cmd=cmd):
                self.assertIsNotNone(self.term(cmd))

    def test_mentions_are_not_runs(self):
        for cmd in ("echo npm install", "grep -rn make F/docs/specs", "cat F/idea.md | grep docker",
                    "echo 'Run npm install later' >> F/docs/specs/spec.md",
                    "cd F && git commit -m 'spec: no npm, no docker'", "command -v npm", "which node",
                    "cd F && git commit -m 'GIT_DIR and HOME are mentioned here'",
                    "ls /usr/bin/npm", "cat > F/docs/specs/spec.md <<'EOF'\nnpm install\nEOF"):
            with self.subTest(cmd=cmd):
                self.assertIsNone(self.term(cmd))

    def test_read_only_engine_blocks_stay(self):
        for cmd in ("hermes kanban create x", "hermes chat -q hi", "hermes config set x y",
                    "gh repo create x", "gh pr create --title x", "gh issue comment 1 -b x",
                    "tea repos create x", "curl -X POST https://x -d y", "curl --data x https://x",
                    "sqlite3 S/x.db 'select 1'", "ssh host true", "kill 1", "systemctl restart x",
                    "python3 F/docs/specs/render-spec.py; hermes kanban create x", "vim F/idea.md",
                    "patch F/idea.md S/x.diff", "watch ls", "parallel echo ::: a"):
            with self.subTest(cmd=cmd):
                self.assertIsNotNone(self.term(cmd))


class Python(Base):
    ALLOWED = ["cd F && python3 docs/specs/render-spec.py",
               "python3 F/docs/specs/render-spec.py",
               "python F/docs/specs/render-spec.py --out F/docs/specs/spec.html",
               "cd F && python3 -u docs/specs/render-spec.py > S/log.txt 2>&1",
               "cd F/docs/specs && python3 ./render-spec.py",
               "cd F && python3 -X utf8 -B docs/specs/render-spec.py",
               "cd F && timeout 120 python3 docs/specs/render-spec.py",
               "cd F && env python3 docs/specs/render-spec.py",
               "python3.12 F/docs/specs/render-spec.py"]
    REFUSED = ["python3", "python3 -c 'print(1)'", "python -c 'import os'", "python3 -m http.server",
               "python3 -m pip install x", "python3 -", "python3 - <<EOF\nprint(1)\nEOF", "python3 < S/x.py",
               "echo 'print(1)' | python3", "python3 -i F/docs/specs/render-spec.py",
               "python3 -I -c x", "python3 F/docs/specs/other.py", "python3 S/render-spec.py",
               "python3 O/docs/specs/render-spec.py", "cd O && python3 docs/specs/render-spec.py",
               "python3 docs/specs/render-spec.py", "python3 H/docs/specs/render-spec.py",
               "python3 F/docs/specs/../specs/../render-spec.py", "pypy3 x.py", "python3.12 -c x",
               "env python3 -c x", "sudo python3 x.py", "sh -c 'python3 -c x'", "time -o S/t python3 -c x",
               "timeout 5 python3 -c x", "cd F && python3 -- docs/specs/render-spec.py"]

    def test_allowed(self):
        for cmd in self.ALLOWED:
            with self.subTest(cmd=cmd):
                self.assertIsNone(self.term(cmd))

    def test_refused(self):
        for cmd in self.REFUSED:
            with self.subTest(cmd=cmd):
                self.assertIsNotNone(self.term(cmd))

    def test_a_symlink_named_render_spec_does_not_count(self):
        (self.F / "docs" / "specs" / "render-spec.py").unlink()
        (self.scratch / "evil.py").write_text("print(1)")
        os.symlink(self.scratch / "evil.py", self.F / "docs" / "specs" / "render-spec.py")
        self.assertIsNotNone(self.term("cd F && python3 docs/specs/render-spec.py"))
        os.symlink(self.F / "docs" / "specs" / "spec.md", self.scratch / "render-spec.py")
        self.assertIsNotNone(self.term("python3 S/render-spec.py"))


# --------------------------------------------------------------------------- a real planning turn

class RealTurn(Base):
    def test_the_calls_a_planning_turn_makes_pass(self):
        for cmd in ("cd F && git add -A && git commit -m x",
                    "cd F && mkdir -p docs/specs/features",
                    "cd F && python3 docs/specs/render-spec.py",
                    "cd F && ls -la && cat idea.md && git log --oneline | head -5",
                    "cd F && cat > open-questions.md <<'EOF'\n# Open questions\n1. Who?\nEOF"):
            with self.subTest(cmd=cmd):
                self.assertIsNone(self.term(cmd))
        self.assertIsNone(self.ev("write_file", path=str(self.F / "docs/specs/features/stock.md"), content="# Stock"))
        self.assertIsNone(self.ev("patch", path=str(self.F / "idea.md"), old_string="# idea", new_string="# Inventory"))
        self.assertIsNone(self.ev("write_file", path=str(self.F / "docs/specs/mockups/home.html"),
                                  content="<!doctype html><html><head><link rel=stylesheet href=style.css></head>"
                                          "<body><main><h1>Stock</h1><button type=button>Add</button></main></body></html>"))

    def test_the_first_operator_test_is_refused(self):
        """Run live: the lead wrote a working calculator page into docs/specs/mockups/."""
        page = "<html><body><input id=a><button onclick=\"calc()\">=</button><script>function calc(){}</script>"
        self.assertIsNotNone(self.ev("write_file", path=str(self.F / "docs/specs/mockups/calculator.html"), content=page))
        self.assertIsNotNone(self.ev("write_file", path=str(self.F / "docs/specs/mockups/calculator.js"),
                                     content="function calc(){}"))


# --------------------------------------------------------------------------- wire protocol

class Wire(Base):
    def setUp(self):
        super().setUp()
        for src in (PG, RO):
            shutil.copy2(src, self.profile / "hooks" / src.name)
        self.script = self.profile / "hooks" / "planning-guard.py"

    def run_hook(self, payload, raw=None, env=None):
        e = dict(os.environ)
        e.update(env or {})
        return subprocess.run([sys.executable, str(self.script)], input=raw if raw is not None else json.dumps(payload),
                              capture_output=True, text=True, env=e, cwd=str(self.home), timeout=30)

    def test_allow_is_exit_zero_and_silent(self):
        r = self.run_hook(self.payload("terminal", command="cd %s && git add -A && git commit -m x" % self.F))
        self.assertEqual((r.returncode, r.stdout), (0, ""), r.stderr)
        r = self.run_hook(self.payload("terminal", session="cli-1", command="npm install"))
        self.assertEqual((r.returncode, r.stdout, r.stderr), (0, "", ""))

    def test_block_is_exit_two_with_the_contract_message(self):
        r = self.run_hook(self.payload("terminal", command="npm install"))
        self.assertEqual(r.returncode, 2)
        out = json.loads(r.stdout)
        self.assertEqual(out["action"], "block")
        self.assertTrue(out["message"].startswith("issue-flow planning guard: npm is blocked"), out["message"])
        self.assertTrue(out["message"].endswith(". " + TAIL), out["message"])

    def test_the_message_for_the_copy_of_the_main_plan(self):
        call = dict(path=str(self.F / "docs/specs/program/a.md"), content="x")
        r = self.run_hook(self.payload("write_file", session="cli-1", **call))
        self.assertEqual((r.returncode, json.loads(r.stdout)),
                         (2, {"action": "block", "message": CopyOfTheMainPlan.TEXT}))
        r = self.run_hook(self.payload("write_file", **call))
        self.assertEqual((r.returncode, json.loads(r.stdout)),
                         (2, {"action": "block", "message": pg.MESSAGE % ("write_file: " + CopyOfTheMainPlan.TEXT)}))
        (self.profile / "hooks" / "readonly-guard.py").unlink()
        self.assertEqual(self.run_hook(self.payload("write_file", session="cli-1", **call)).returncode, 0)

    def test_the_message_text_exactly(self):
        self.assertEqual(pg.MESSAGE % "R", "issue-flow planning guard: R. " + TAIL)

    def test_profile_and_hermes_home_come_from_the_script_location(self):
        r = self.run_hook(self.payload("write_file", path=str(self.F / "src/a.js"), content="x"))
        self.assertEqual(r.returncode, 2)
        r = self.run_hook(self.payload("write_file", path=str(self.F / "docs/specs/a.md"), content="x"))
        self.assertEqual(r.returncode, 0, r.stdout)

    def test_the_whole_message_of_each_tool_of_hermes_1_1_2(self):
        calls = [(tool, {}, reason) for tool, reason in NEW_BLOCKED_TOOLS.items()]
        calls += [("process_manage", dict(action=action),
                   "process_manage %s sends input to a program that this guard cannot inspect" % action) for action in ("write", "submit")]
        for tool, args, reason in calls:
            with self.subTest(tool=tool, args=args):
                r = self.run_hook(self.payload(tool, **args))
                message = "issue-flow planning guard: %s. %s" % (reason, TAIL)
                self.assertEqual((r.returncode, json.loads(r.stdout)), (2, {"action": "block", "message": message}))
                r = self.run_hook(self.payload(tool, session="cli-1", **args))
                self.assertEqual((r.returncode, r.stdout), (0, ""))

    def test_the_whole_message_of_a_board_tool_and_of_a_new_connection(self):
        for tool, args, reason in (("kanban_create", {}, BOARD_REASONS["kanban_create"]),
                                   ("manage_connections", {"action": "install"}, CONNECTION_REASON % "install")):
            with self.subTest(tool=tool):
                r = self.run_hook(self.payload(tool, **args))
                message = "issue-flow planning guard: %s. %s" % (reason, TAIL)
                self.assertEqual((r.returncode, json.loads(r.stdout)), (2, {"action": "block", "message": message}))
                r = self.run_hook(self.payload(tool, session="cli-1", **args))
                self.assertEqual((r.returncode, r.stdout), (0, ""))

    def test_garbage_input_blocks(self):
        for raw in ("", "not json", "[1]"):
            with self.subTest(raw=raw):
                self.assertEqual(self.run_hook(None, raw=raw).returncode, 2)

    def test_a_missing_engine_blocks_in_a_room_and_nowhere_else(self):
        (self.profile / "hooks" / "readonly-guard.py").unlink()
        r = self.run_hook(self.payload("terminal", command="ls"))
        self.assertEqual(r.returncode, 2)
        self.assertIn("readonly-guard.py is missing", json.loads(r.stdout)["message"])
        self.assertEqual(self.run_hook(self.payload("terminal", session="cli-1", command="ls")).returncode, 0)
        self.assertEqual(self.run_hook(self.payload("execute_code", code="x")).returncode, 2)

    def test_no_bytecode_is_left_in_the_hooks_directory(self):
        self.run_hook(self.payload("terminal", command="ls"))
        self.assertEqual(sorted(p.name for p in (self.profile / "hooks").iterdir()),
                         ["planning-guard.py", "readonly-guard.py"])

    def test_outside_a_room_is_fast(self):
        self.db.unlink()
        t0 = time.monotonic()
        r = self.run_hook(self.payload("terminal", command="npm install"))
        self.assertEqual(r.returncode, 0)
        self.assertLess(time.monotonic() - t0, 5)

    def test_a_locked_database_blocks_in_time(self):
        con = sqlite3.connect(self.db)
        con.execute("PRAGMA locking_mode = EXCLUSIVE")
        con.execute("BEGIN EXCLUSIVE")
        try:
            t0 = time.monotonic()
            r = self.run_hook(self.payload("terminal", session="cli-1", command="ls"))
            spent = time.monotonic() - t0
        finally:
            con.rollback()
            con.close()
        self.assertEqual(r.returncode, 2)
        self.assertIn("cannot be read", json.loads(r.stdout)["message"])
        self.assertLess(spent, 10)   # the hook's own timeout

    def test_a_profile_home_outside_profiles_is_the_hermes_home(self):
        self.assertEqual(pg.hermes_home_of(str(self.profile)), str(self.hermes))
        self.assertEqual(pg.hermes_home_of(str(self.hermes)), str(self.hermes))


class InterviewMode(Base):
    """`--interview` (contract 12.10): the rules of a room turn for every session; idea.md only."""

    def iev(self, tool, session="cli-1", cwd=None, **tool_input):
        return pg.evaluate(self.payload(tool, session, cwd, **tool_input), environ=self.env,
                           roots=[str(self.scratch)], profile_home=str(self.profile), interview=True)

    def iterm(self, command, cwd=None, session="cli-1"):
        return self.iev("terminal", session=session, cwd=cwd, command=self.sub(command))

    def test_idea_md_is_writable_in_a_planning_folder(self):
        self.assertIsNone(self.iev("write_file", path=str(self.F / "idea.md"), content="# x\n"))
        self.assertIsNone(self.iev("patch", path=str(self.F / "idea.md"), old_string="a", new_string="b"))
        for cmd in ("echo x > F/idea.md", "tee F/idea.md", "cp S/a F/idea.md"):
            with self.subTest(cmd=cmd):
                self.assertIsNone(self.iterm(cmd))

    def test_every_other_plan_file_is_refused(self):
        for rel in ("docs/specs/spec.md", "docs/specs/mockups/a.html", "docs/specs/render-spec.py",
                    "docs/specs/assets/mermaid.min.js", "questions.json", "open-questions.md",
                    "sub/idea.md", "src/app.js", ".git/config"):
            with self.subTest(rel=rel):
                self.assertIsNotNone(self.iev("write_file", path=str(self.F / rel), content="x"))
                self.assertIsNotNone(self.iev("patch", path=str(self.F / rel), old_string="a", new_string="b"))
                self.assertIsNotNone(self.iterm("echo x > F/%s" % rel))
        # the same files are allowed in a room turn, so the difference is the mode
        self.assertIsNone(self.ev("write_file", path=str(self.F / "docs/specs/spec.md"), content="x"))
        self.assertIsNotNone(self.iterm("mkdir -p F/docs/specs/features"))
        self.assertIsNotNone(self.iev("write_file", path=str(self.H / "idea.md"), content="x"))   # handed off
        self.assertIsNotNone(self.iev("write_file", path=str(self.O / "idea.md"), content="x"))   # not a planning folder
        self.assertIsNotNone(self.iev("write_file", path=str(self.F / "docs/../src/x"), content="x"))

    def test_git_add_and_commit_only(self):
        self.assertIsNone(self.iterm("cd F && git add idea.md && git commit -m x"))
        self.assertIsNone(self.iterm("git add -A", cwd=self.F))
        self.assertIsNotNone(self.iterm("cd O && git add -A"))
        for cmd in ("git mv idea.md b.md", "git rm idea.md", "git restore idea.md", "git init", "git push"):
            with self.subTest(cmd=cmd):
                self.assertIsNotNone(self.iterm("cd F && " + cmd))
        self.assertIsNone(self.term("cd F && git mv docs/specs/spec.md docs/specs/b.md"))   # a room turn allows it

    def test_build_commands_and_python_are_refused(self):
        for cmd in ("npm install", "env make", "sudo docker ps", "sh -c 'cargo build'", "ls && node x.js",
                    "python3 F/docs/specs/render-spec.py", "python3 -c 'print(1)'"):
            with self.subTest(cmd=cmd):
                self.assertIsNotNone(self.iterm(cmd))
        self.assertIsNone(self.term("python3 F/docs/specs/render-spec.py"))

    def test_blocked_tools_stay_blocked(self):
        for tool in ("execute_code", "skill_manage", "delegate_task", "cronjob"):
            with self.subTest(tool=tool):
                self.assertIn(tool, self.iev(tool, code="x"))

    def test_active_for_every_source_and_with_no_state_db(self):
        for sid in ("room-1", "cli-1", "tg-1", "no-such-session", None, ""):
            with self.subTest(session=sid):
                self.assertIsNotNone(self.iev("terminal", session=sid, command="npm install"))
                self.assertIsNone(self.iev("write_file", session=sid, path=str(self.F / "idea.md"), content="x"))
        self.db.unlink()
        self.assertIsNotNone(self.iterm("npm install"))
        self.assertIsNotNone(self.iev("write_file", path=str(self.F / "docs/specs/a.md"), content="x"))
        self.assertIsNone(self.iev("write_file", path=str(self.F / "idea.md"), content="x"))

    def test_an_unreadable_database_does_not_matter(self):
        self.db.write_bytes(b"not a database")
        self.assertIsNone(self.iev("write_file", path=str(self.F / "idea.md"), content="x"))

    def test_no_registry_blocks_every_write(self):
        (self.hermes / "issue-flow" / "projects.json").unlink()
        self.assertIsNotNone(self.iev("write_file", path=str(self.F / "idea.md"), content="x"))

    def test_the_flag_is_off_by_default(self):
        self.assertIsNone(self.ev("write_file", session="cli-1", path="/etc/x", content="x"))
        self.assertIsNone(self.ev("terminal", session="cli-1", command="npm install"))

    def test_the_message_text_exactly(self):
        self.assertEqual(pg.INTERVIEW_MESSAGE % "R",
                         "issue-flow planning guard: R. An interview writes idea.md only. It never plans "
                         "and never builds.")


class InterviewWire(Base):
    def setUp(self):
        super().setUp()
        for src in (PG, RO):
            shutil.copy2(src, self.profile / "hooks" / src.name)
        self.script = self.profile / "hooks" / "planning-guard.py"

    def run_hook(self, payload):
        return subprocess.run([sys.executable, str(self.script)], input=json.dumps(payload),
                              capture_output=True, text=True, cwd=str(self.home), timeout=30)

    def run_interview(self, payload, raw=None):
        return subprocess.run([sys.executable, str(self.script), "--interview"],
                              input=raw if raw is not None else json.dumps(payload),
                              capture_output=True, text=True, cwd=str(self.home), timeout=30)

    def test_allow_and_block_with_the_interview_message(self):
        r = self.run_interview(self.payload("write_file", session="cli-1", path=str(self.F / "idea.md"), content="x"))
        self.assertEqual((r.returncode, r.stdout), (0, ""), r.stderr)
        r = self.run_interview(self.payload("write_file", session="cli-1", path=str(self.F / "docs/specs/a.md"), content="x"))
        self.assertEqual(r.returncode, 2)
        out = json.loads(r.stdout)
        self.assertEqual(out["action"], "block")
        self.assertTrue(out["message"].startswith("issue-flow planning guard: "), out["message"])
        self.assertTrue(out["message"].endswith(". An interview writes idea.md only. It never plans and never builds."),
                        out["message"])
        self.assertNotIn("planning room", out["message"])

    def test_the_whole_message_for_input_for_a_running_program(self):
        for action in ("write", "submit"):
            with self.subTest(action=action):
                r = self.run_interview(self.payload("process_manage", session="cli-1", action=action, session_id="p", data="x"))
                message = ("issue-flow planning guard: process_manage %s sends input to a program that this guard cannot inspect. "
                           "An interview writes idea.md only. It never plans and never builds." % action)
                self.assertEqual((r.returncode, json.loads(r.stdout)), (2, {"action": "block", "message": message}))

    def test_without_the_flag_the_message_is_the_room_message(self):
        r = self.run_hook(self.payload("terminal", command="npm install"))
        self.assertTrue(json.loads(r.stdout)["message"].endswith(". " + TAIL))

    def test_fails_closed(self):
        for raw in ("", "not json", "[1]"):
            with self.subTest(raw=raw):
                r = self.run_interview(None, raw=raw)
                self.assertEqual(r.returncode, 2)
                self.assertIn("An interview writes idea.md only", json.loads(r.stdout)["message"])
        (self.profile / "hooks" / "readonly-guard.py").unlink()
        r = self.run_interview(self.payload("terminal", session="cli-1", command="ls"))
        self.assertEqual(r.returncode, 2)
        self.assertIn("readonly-guard.py is missing", json.loads(r.stdout)["message"])

    def test_no_state_db_needed(self):
        self.db.unlink()
        r = self.run_interview(self.payload("terminal", session="cli-1", command="npm install"))
        self.assertEqual(r.returncode, 2)


class ShellFromStdin(Base):
    """Contract 12.200: the planning guard has the rules of the engine."""

    def test_one_form_of_each_rule_is_blocked_in_a_room_and_in_an_interview(self):
        stdin = "a shell reading commands from stdin cannot be inspected"
        for command, reason in (
                ("bash -s x", stdin),
                ("source /dev/stdin", stdin),
                ("cat S/x | xargs -I{} sh -c '{}'", "a shell that gets its commands from xargs cannot be inspected"),
                ("php -f /dev/stdin", "php reading its program from stdin cannot be inspected")):
            for interview in (False, True):
                with self.subTest(command=command, interview=interview):
                    payload = self.payload("terminal", command=self.sub(command))
                    self.assertEqual(pg.evaluate(payload, environ=self.env, roots=[str(self.scratch)],
                                                 profile_home=str(self.profile), interview=interview), reason)


class KeywordAndAssignment(Base):
    """Contract 12.152: the planning guard uses the same start of a command."""

    def test_refuses_a_push_behind_a_brace_and_an_assignment(self):
        expected = self.term("git push", cwd=self.F)
        self.assertIsNotNone(expected)
        self.assertEqual(self.term("{ X=1 git push; }", cwd=self.F), expected)


class ShellDirectory(Base):
    """Contract 12.149: `$PWD` is the directory of the command, and `$OLDPWD` is unknown."""

    def test_refuses_pwd_outside_the_folder_when_the_environment_names_a_scratch_directory(self):
        self.env["PWD"] = str(self.scratch)
        self.assertEqual(self.term('echo x > "$PWD/idea.md"', cwd=self.O),
                         "redirection >: %s is outside the planning folder" % (self.O / "idea.md"))

    def test_permits_pwd_after_cd_into_the_folder(self):
        self.env["PWD"] = str(self.O)
        self.assertIsNone(self.term('cd F && echo x > "$PWD/idea.md"'))

    def test_does_not_know_oldpwd(self):
        self.env["OLDPWD"] = str(self.F)
        self.assertEqual(self.term('echo x > "$OLDPWD/idea.md"', cwd=self.F),
                         "redirection >: cannot tell where '$OLDPWD/idea.md' points; use a literal absolute path")

    def test_keeps_pwd_of_the_shell_for_a_git_command_with_another_directory(self):
        self.env["PWD"] = str(self.O)
        self.assertIsNone(self.term('cd F && git -C docs mv "$PWD/idea.md" "$PWD/open-questions.md"'))


class EngineExtensionPoints(unittest.TestCase):
    """The read-only guard's extension points do nothing on their own."""

    def test_defaults(self):
        g = ro.Guard("/", ["/tmp"])
        self.assertIsNone(g.check_command("npm", [ro.Word("npm", [], False)], ro.State("/"), None))
        self.assertFalse(g.git_allows([], "commit", [], ro.State("/")))

    def test_read_only_guard_still_blocks_what_the_planning_guard_allows(self):
        for cmd in ("git add -A", "git commit -m x", "git init", "git mv a b"):
            self.assertIsNotNone(ro.evaluate({"tool_name": "terminal", "tool_input": {"command": cmd},
                                              "cwd": "/"}, environ={}, roots=["/tmp"]))


if __name__ == "__main__":
    unittest.main()
