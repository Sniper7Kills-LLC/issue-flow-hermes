"""Tests for hooks/readonly-guard.py (design section 4.4).

Table-driven: each row is a terminal command (or a file-tool call) and whether the guard must
block it. The guard is loaded as a module for the tables, and run as a subprocess for the
wire protocol (stdin JSON, exit code, stdout JSON).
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

ROOT = Path(__file__).resolve().parent.parent
GUARD = ROOT / "hooks" / "readonly-guard.py"

spec = importlib.util.spec_from_file_location("readonly_guard", GUARD)
guard = importlib.util.module_from_spec(spec)
_dwb, sys.dont_write_bytecode = sys.dont_write_bytecode, True  # no hooks/__pycache__
spec.loader.exec_module(guard)
sys.dont_write_bytecode = _dwb

# Commands are written against two placeholders: S (the scratch directory) and W (the worktree).
BLOCKED = [
    # git state changes
    "git commit -m x",
    "git commit --amend --no-edit",
    "git -C x commit -m x",
    "git -C S commit -m x",
    "cd x && git push",
    "git push origin HEAD",
    "git push --force",
    "git merge main",
    "git rebase origin/main",
    "git reset --hard HEAD~1",
    "git checkout -- file.py",
    "git checkout -b other",
    "git switch main",
    "git restore file.py",
    "git add -A",
    "git stash",
    "git stash pop",
    "git worktree add ../x",
    "git worktree remove W",
    "git branch -D old",
    "git branch newbranch",
    "git tag v1",
    "git cherry-pick abc",
    "git apply fix.patch",
    "git clean -fdx",
    "git config user.name x",
    "git remote add o url",
    "git -c alias.x='!rm -rf .' x",
    "git fetch origin +a:refs/heads/main",
    "git diff --output=out.txt",
    "git log; git push",
    "git status && git commit -m x",
    "git status | cat; git reset --hard",
    "env GIT_DIR=x git push",
    "command git push",
    "/usr/bin/git push",
    "sudo git push",
    "timeout 30 git push",
    "xargs git push",
    "true; (git push)",
    "(cd W && git commit -m x)",
    "echo $(git commit -m x)",
    "echo `git push`",
    "sh -c 'git push'",
    'sh -c "git commit -m x"',
    'bash -lc "cd x && git push"',
    "eval 'git push'",
    "bash <<EOF\ngit push\nEOF",
    "find . -exec git commit -m x {} \\;",
    # forge writes
    "gh pr create --title x --body y",
    "gh pr comment 3 --body hi",
    "gh pr merge 3 --squash",
    "gh pr close 3",
    "gh pr edit 3 --add-label x",
    "gh pr review 3 --approve",
    "gh pr checkout 3",
    "gh issue create --title x",
    "gh issue comment 3 -b x",
    "gh issue close 3",
    "gh issue edit 3 --add-label status:done",
    "gh label create x",
    "gh release create v1",
    "gh run rerun 123",
    "gh workflow run ci.yml",
    "gh api -X POST repos/o/r/issues",
    "gh api --method=PATCH repos/o/r/issues/3",
    "gh api --method DELETE repos/o/r/issues/3/labels/x",
    "gh api -XPUT repos/o/r/pulls/3/merge",
    "gh api repos/o/r/issues -f title=x",
    "gh api repos/o/r/issues -F body=@f",
    "gh api repos/o/r/issues --input body.json",
    "gh api graphql -f query='mutation { x }'",
    "gh -R o/r pr merge 3",
    "gh pr view 3 && gh pr close 3",
    "tea issues create --title x",
    "tea issues close 3",
    "tea pulls merge 3",
    "tea pulls create --title x",
    "tea comment 3 hello",
    "tea labels create x",
    "tea api -X POST /repos/o/r/issues",
    "tea api --method=PATCH /repos/o/r/issues/3",
    "tea api /repos/o/r/issues -f title=x",
    "tea logins add",
    "curl -X POST https://api.github.com/repos/o/r/issues -d '{}'",
    "curl --data x https://example.org",
    "curl -O https://example.org/f",
    "wget https://example.org/f",
    # writes inside the worktree
    "echo x > file.txt",
    "echo x >> W/file.txt",
    "echo x > ./sub/file.txt",
    "cat a > W/b",
    "echo x &> out.log",
    "ls 2> err.txt",
    "echo x | tee out.txt",
    "echo x | tee -a W/out.txt",
    "rm -rf W/build",
    "rm file.txt",
    "mv a b",
    "cp S/a W/b",
    "cp a.txt .",
    "touch W/new",
    "mkdir newdir",
    "sed -i s/a/b/ file.py",
    "sed -i.bak 's/a/b/' W/file.py",
    "perl -pi -e 's/a/b/' file.py",
    "dd if=/dev/zero of=W/f",
    "truncate -s 0 W/f",
    "chmod +x W/run.sh",
    "tar xf a.tar",
    "tar -xf a.tar -C W",
    "unzip a.zip",
    "patch -p1 < fix.diff",
    "vim file.py",
    "cat <<EOF > W/f\nx\nEOF",
    "cd W && echo x > f",
    "find . -delete",
    "find W -name '*.pyc' -exec rm {} \\;",
    "python3 -c \"open('f','w').write('x')\"",
    "python3 -c 'import shutil; shutil.rmtree(\"x\")'",
    "python3 -c \"import subprocess; subprocess.run(['git','push'])\"",
    "echo x > $UNSET_VAR/f",
    "echo x > $(pwd)/f",
    "echo x > S/../../work/f",
    "echo x > '$TMPDIR/f'",
    "echo x > /etc/hosts",
    "echo x > ~/.bashrc",
    "cd S/../.. && echo x > f",
    "python3 skills/issue-flow-pm/scripts/forge.py issue comment --issue 1",
    "python3 cards.py launch --issue 1",
    "mktemp foo.XXXX",
    "mktemp -p W",
    "echo x > S/{a,../x}",
    "VAR=$(date); echo x > $VAR/f",
    "echo 'unterminated",
    "cat script.sh | sh",
    "bash <<< 'git push'",
    "git status | bash",
]

ALLOWED = [
    "git status",
    "git status --short --branch",
    "git diff",
    "git diff origin/main...HEAD --stat",
    "git -C W log --oneline -5",
    "git log --format=%H -n 3",
    "git show HEAD:README.md",
    "git rev-parse HEAD",
    "git rev-parse --abbrev-ref HEAD",
    "git ls-files | head",
    "git cat-file -p HEAD",
    "git grep -n foo",
    "git blame README.md",
    "git branch --list 'issue/*'",
    "git branch -a",
    "git branch --show-current",
    "git tag --list",
    "git remote -v",
    "git config --get remote.origin.url",
    "git stash list",
    "git worktree list",
    "git fetch origin",
    "git merge-base HEAD origin/main",
    "git diff HEAD~1 | grep -c foo",
    "git archive HEAD | tar -x -C S",
    "git show HEAD:f > S/f",
    "cd W && git diff --name-only",
    "gh pr view 3 --json title,body",
    "gh pr view 3 --comments",
    "gh pr list --state open",
    "gh pr diff 3",
    "gh pr checks 3",
    "gh issue view 3 --json body",
    "gh issue list -L 50",
    "gh run list --branch x",
    "gh run view 123 --log",
    "gh run watch 123",
    "gh -R o/r pr view 3",
    "gh api repos/o/r/pulls/3",
    "gh api -X GET repos/o/r/issues -f state=open",
    "gh api --method=GET repos/o/r/issues",
    "gh api repos/o/r/pulls/3/comments --paginate --jq '.[].body'",
    "gh auth status",
    "gh search issues foo",
    "tea issues",
    "tea issues list",
    "tea issues 3",
    "tea pulls list --state open",
    "tea pulls 3",
    "tea api /repos/o/r/pulls/3",
    "tea api -X GET /repos/o/r/issues",
    "curl -s https://example.org/api",
    "curl -sSL -o S/page.html https://example.org",
    "curl -X GET https://example.org",
    "wget -qO- https://example.org",
    "wget -O S/f https://example.org/f",
    "ls -la",
    "cat README.md | head -20",
    "grep -rn foo src",
    "find . -name '*.py' -not -path './.git/*'",
    "python3 -m unittest discover -s tests",
    "python3 -c 'print(1 + 1)'",
    "pytest -q",
    "npm test",
    "make test",
    "echo hello > /dev/null",
    "ls nonexistent 2>/dev/null",
    "ls 2>&1 | head",
    "echo x > S/out.txt",
    "echo x >> S/out.txt",
    "mkdir -p S/sub",
    "cp W/a.txt S/a.txt",
    "mv S/a S/b",
    "rm -rf S/sub",
    "rm S/*.log",
    "touch S/marker",
    "cat W/a | tee S/a.copy",
    "tar -xf a.tar -C S",
    "tar -czf S/out.tgz W/src",
    "sed -i s/a/b/ S/file.py",
    "sed -n '1,5p' file.py",
    "sed 's/a/b/' file.py > S/out",
    "S=$(mktemp -d) && echo x > $S/f",
    "S=$(mktemp -d); cd $S; touch f; cd -; git status",
    'S="$(mktemp -d)"; echo x > "$S/out.txt"',
    "mktemp -d",
    "mktemp",
    "echo x > $TMPDIR/f",
    'echo x > "${TMPDIR}/f"',
    "cd S && echo x > f",
    "find S -name '*.tmp' -exec rm {} \\;",
    "echo 'git push' > S/note.txt",
    "echo \"git commit\"",
    "grep -n 'git push' README.md",
    "sh -c 'ls -la'",
    'bash -c "git status && git diff"',
    "bash <<EOF\nls\nEOF",
    "cat <<EOF > S/f\nx\nEOF",
    "cat <<'EOF'\n$(git push)\nEOF",
    "for f in a b; do echo $f; done",
    "if git diff --quiet; then echo clean; fi",
    "git diff --stat; git log -1; echo done",
    "true && false || echo no",
    "echo a; echo b &",
    "which git gh tea",
    "command -v git",
    "hermes kanban list",
    "python3 -m json.tool < data.json",
    "xargs echo",
    "diff <(git show HEAD:a) <(git show HEAD~1:a)",
]


def base_dir():
    """A new directory outside /tmp and /var/tmp: the guard always allows those two, so a test of what it
    refuses outside a scratch root must not sit below them (the system temporary directory often does)."""
    system = Path(tempfile.gettempdir()).resolve()
    if any(system == Path(root) or Path(root) in system.parents for root in ("/tmp", "/var/tmp")):
        parent = Path.home() / ".cache" / "issue-flow-tests"
        parent.mkdir(parents=True, exist_ok=True)
        return Path(tempfile.mkdtemp(prefix="guard-test-", dir=parent)).resolve()
    return Path(tempfile.mkdtemp(prefix="guard-test-")).resolve()


class GuardCase(unittest.TestCase):
    def setUp(self):
        self.base = base_dir()
        self.addCleanup(shutil.rmtree, self.base)
        self.work = self.base / "work"
        self.work.mkdir()
        (self.work / ".git").write_text("gitdir: ../elsewhere\n")
        (self.work / "sub").mkdir()
        self.scratch = self.base / "scratch"
        self.scratch.mkdir()
        self.run_dir = self.scratch / "run1"  # what `mktemp -d` returns: a directory inside $TMPDIR
        self.run_dir.mkdir()
        self.env = {"TMPDIR": str(self.scratch), "HOME": str(self.base / "home"), "PATH": "/usr/bin:/bin"}

    def payload(self, tool, **tool_input):
        return {"hook_event_name": "pre_tool_call", "tool_name": tool, "tool_input": tool_input,
                "session_id": "s", "cwd": str(self.work), "profile": "if-checker", "extra": {}}

    def check(self, tool, **tool_input):
        return guard.evaluate(self.payload(tool, **tool_input), environ=self.env, roots=[str(self.scratch)])

    def term(self, command):
        command = re.sub(r"(?<![\w$])W(?=[/ )]|$)", lambda m: str(self.work), command)
        command = re.sub(r"(?<![\w$])S(?=[/ ]|$)", lambda m: str(self.run_dir), command)
        return self.check("terminal", command=command)


class CommandTables(GuardCase):
    def test_table_sizes(self):
        self.assertGreaterEqual(len(BLOCKED), 15)
        self.assertGreaterEqual(len(ALLOWED), 15)

    def test_blocked(self):
        for cmd in BLOCKED:
            with self.subTest(cmd=cmd):
                self.assertIsNotNone(self.term(cmd), "should be blocked: %r" % cmd)

    def test_allowed(self):
        for cmd in ALLOWED:
            with self.subTest(cmd=cmd):
                self.assertIsNone(self.term(cmd), "should be allowed: %r" % cmd)

    def test_block_reasons_name_the_cause(self):
        self.assertIn("git push", "git push " + self.term("git push"))
        self.assertIn("not on the read-only list", self.term("git commit -m x"))
        self.assertIn("api with method POST", self.term("gh api -X POST repos/o/r/issues"))
        self.assertIn("outside the scratch directory", self.term("echo x > file.txt"))


class FileTools(GuardCase):
    def test_write_file_and_patch_in_worktree_blocked(self):
        for tool in ("write_file", "patch"):
            for path in (str(self.work / "a.py"), "a.py", str(self.work / "sub" / ".." / "b.py"),
                         str(self.base / "elsewhere.txt"), "/etc/passwd", "~/x"):
                with self.subTest(tool=tool, path=path):
                    self.assertIsNotNone(self.check(tool, path=path, content="x", old_string="a", new_string="b"))

    def test_write_file_and_patch_in_scratch_allowed(self):
        for tool in ("write_file", "patch"):
            with self.subTest(tool=tool):
                self.assertIsNone(self.check(tool, path=str(self.scratch / "note.txt"), content="x"))

    def test_scratch_inside_worktree_is_not_scratch(self):
        inner = self.work / "tmp"
        inner.mkdir()
        g = guard.evaluate(self.payload("write_file", path=str(inner / "x"), content="x"),
                           environ=self.env, roots=[str(inner)])
        self.assertIsNotNone(g)

    def test_symlink_out_of_scratch_is_followed(self):
        link = self.scratch / "link"
        os.symlink(self.work, link)
        self.assertIsNotNone(self.check("write_file", path=str(link / "x"), content="x"))

    def test_v4a_patch_paths_are_checked(self):
        body = "*** Begin Patch\n*** Update File: %s\n@@\n-a\n+b\n*** End Patch\n" % (self.work / "x.py")
        self.assertIsNotNone(self.check("patch", mode="patch", patch=body))

    def test_missing_path_blocked(self):
        self.assertIsNotNone(self.check("write_file", content="x"))

    def test_execute_code_and_skill_manage_blocked(self):
        self.assertIsNotNone(self.check("execute_code", code="print(1)"))
        self.assertIsNotNone(self.check("skill_manage", action="create"))

    def test_read_tools_ignored(self):
        self.assertIsNone(self.check("read_file", path="a.py"))
        self.assertIsNone(self.check("search_files", pattern="x"))

    def test_terminal_workdir_is_used_for_relative_paths(self):
        out = self.check("terminal", command="echo x > f", workdir=str(self.run_dir))
        self.assertIsNone(out)
        out = self.check("terminal", command="echo x > f", workdir=str(self.work))
        self.assertIsNotNone(out)


HERMES_BLOCKED = [
    "hermes kanban comment t_1 hi",
    "hermes kanban create x",
    "hermes kanban --board b create x --assignee if-worker",
    "hermes kanban --board=b complete t_1",
    "hermes kanban block t_1 reason",
    "hermes kanban unblock t_1",
    "hermes kanban archive t_1",
    "hermes kanban assign t_1 if-pm",
    "hermes kanban dispatch",
    "hermes kanban",
    "hermes kanban --board b",
    "hermes kanban --board create x",
    "hermes kanban boards create b",
    "hermes",
    "hermes chat -q 'hi'",
    "hermes -z 'do it'",
    "hermes config set model x",
    "hermes profile delete if-pm",
    "hermes cron create '* * * * *' x",
    "hermes skills install x",
    "hermes version --check-updates",
    "hermes --version && hermes kanban comment t_1 hi",
    "hermes kanban list; hermes kanban create x",
    "hermes kanban list | hermes kanban create x",
    "echo t_1 | xargs hermes kanban comment",
    "xargs -I{} hermes kanban complete {}",
    "env HERMES_HOME=/x hermes kanban create y",
    "HERMES_HOME=/x hermes kanban create y",
    "env -i hermes kanban create y",
    "command hermes kanban comment t_1 hi",
    "/home/u/.local/bin/hermes kanban comment t_1 hi",
    "./hermes kanban comment t_1 hi",
    "sh -c 'hermes kanban create x'",
    'bash -lc "cd W && hermes kanban comment t_1 hi"',
    "eval 'hermes kanban create x'",
    "bash <<EOF\nhermes kanban create x\nEOF",
    "sudo hermes kanban create x",
    "timeout 5 hermes kanban create x",
    "nohup hermes kanban create x",
    "flock /tmp/l hermes kanban create x",
    "flock /tmp/l -c 'hermes kanban create x'",
    "find . -exec hermes kanban comment t_1 hi \\;",
    "echo $(hermes kanban create x)",
    "(hermes kanban create x)",
    "hermes-agent kanban create x",
    "python3 -m hermes_cli.main kanban create x",
    "python3 -m hermes kanban create x",
    "python3 /home/u/.local/bin/hermes kanban create x",
    "hermes kanban show t_1 && hermes kanban complete t_1",
    "H=hermes; $H kanban create x",
]

HERMES_ALLOWED = [
    "hermes --version",
    "hermes version",
    "hermes --help",
    "hermes -h",
    "hermes kanban --help",
    "hermes kanban create --help",
    "hermes kanban comment -h",
    "hermes config set --help",
    "hermes kanban show t_1",
    "hermes kanban show t_1 --json",
    "hermes kanban list",
    "hermes kanban list --json",
    "hermes kanban runs t_1",
    "hermes kanban --board b show t_1",
    "hermes kanban --board=b list --json",
    "hermes kanban --board issue-flow runs t_1 --json",
    "env HERMES_HOME=/x hermes kanban --board b show t_1",
    "/home/u/.local/bin/hermes kanban list",
    "command hermes --version",
    "command -v hermes",
    "which hermes",
    "sh -c 'hermes kanban show t_1'",
    "echo t_1 | xargs hermes kanban show",
    "hermes kanban list --json | head -c 200",
    "hermes --version; hermes kanban list",
    "timeout 5 hermes kanban show t_1",
    "echo hermes kanban create x",
    "grep -n 'hermes kanban create' README.md",
    "ls hermes",
]

# Direct routes to the forge or the board that skip the gh/tea/hermes CLIs.
BYPASS_BLOCKED = [
    "sqlite3 ~/.hermes/kanban.db 'delete from tasks'",
    "sqlite3 -readonly ~/.hermes/kanban.db 'select 1'",
    "python3 -c 'import sqlite3'",
    "python3 -c 'from hermes_cli import kanban_db'",
    "python3 -c 'import urllib.request as u; u.urlopen(\"http://x\", b\"d\")'",
    "python3 -c 'import requests; requests.post(\"http://x\")'",
    "node -e \"fetch('http://x', {method: 'POST'})\"",
    "python3 -W ignore skills/issue-flow-pm/scripts/forge.py issue comment",
    "python3 -X dev cards.py launch --issue 1",
    "uv run forge.py issue comment",
    "uv run python cards.py launch",
    "sh forge.py",
    "flock /tmp/l git push",
    "flock /tmp/l -c 'git push'",
    "watch git push",
    "parallel git push ::: a",
    "su -c 'git push' user",
    "busybox git push",
    "ssh host git push",
    "nc host 80",
    "socat - TCP:host:80",
    "kill 1234",
    "pkill -f dispatcher",
    "awk 'BEGIN{system(\"git push\")}'",
    "awk '{print > \"f.txt\"}' a",
    "sort -o W/file W/file",
    "zip out.zip a",
    "split -l 10 big.txt",
]
BYPASS_ALLOWED = [
    "awk '{print $1}' file",
    "sort a | uniq -c | head",
    "sort -o S/out a",
    "zip S/out.zip a",
]


class HermesCli(GuardCase):
    def test_table_sizes(self):
        self.assertGreaterEqual(len(HERMES_BLOCKED), 12)
        self.assertGreaterEqual(len(HERMES_ALLOWED), 8)

    def test_blocked(self):
        for cmd in HERMES_BLOCKED:
            with self.subTest(cmd=cmd):
                self.assertIsNotNone(self.term(cmd), "should be blocked: %r" % cmd)

    def test_allowed(self):
        for cmd in HERMES_ALLOWED:
            with self.subTest(cmd=cmd):
                self.assertIsNone(self.term(cmd), "should be allowed: %r" % cmd)

    def test_same_in_the_scratch_directory_and_in_a_worktree(self):
        for cwd in (self.work, self.run_dir, self.base):
            p = self.payload("terminal", command="hermes kanban comment t_1 hi")
            p["cwd"] = str(cwd)
            self.assertIsNotNone(guard.evaluate(p, environ=self.env, roots=[str(self.scratch)]), cwd)

    def test_reason_names_the_command(self):
        self.assertIn("hermes kanban comment", self.term("hermes kanban comment t_1 hi"))
        self.assertIn("Kanban tools", self.term("hermes kanban create x"))
        self.assertIn("hermes chat", self.term("hermes chat"))

    def test_launcher_under_another_name_is_found(self):
        bindir = self.base / "bin"
        bindir.mkdir()
        real_hermes = bindir / "hermes"
        real_hermes.write_text("#!/bin/sh\n")
        real_hermes.chmod(0o755)
        link = self.run_dir / "h"
        os.symlink(real_hermes, link)
        self.env["PATH"] = "%s:/usr/bin:/bin" % bindir
        self.assertIsNotNone(self.check("terminal", command="%s kanban create x" % link))
        self.assertIsNone(self.check("terminal", command="%s kanban list" % link))
        os.symlink(real_hermes, bindir / "hm")
        self.assertIsNotNone(self.check("terminal", command="hm kanban create x"))

    def test_other_bypasses(self):
        for cmd in BYPASS_BLOCKED:
            with self.subTest(cmd=cmd):
                self.assertIsNotNone(self.term(cmd), "should be blocked: %r" % cmd)
        for cmd in BYPASS_ALLOWED:
            with self.subTest(cmd=cmd):
                self.assertIsNone(self.term(cmd), "should be allowed: %r" % cmd)

    def test_end_to_end_exit_code(self):
        r = subprocess.run([sys.executable, str(GUARD)], capture_output=True, text=True, cwd=str(self.work),
                           input=json.dumps(self.payload("terminal", command="hermes kanban comment t_1 hi")),
                           env=dict(os.environ, TMPDIR=str(self.scratch)))
        self.assertEqual(r.returncode, 2)
        self.assertEqual(json.loads(r.stdout)["action"], "block")
        r = subprocess.run([sys.executable, str(GUARD)], capture_output=True, text=True, cwd=str(self.work),
                           input=json.dumps(self.payload("terminal", command="hermes kanban --board b show t_1")),
                           env=dict(os.environ, TMPDIR=str(self.scratch)))
        self.assertEqual((r.returncode, r.stdout), (0, ""))


class NoWorktree(GuardCase):
    """The working directory is not inside a git worktree: a Kanban scratch workspace."""

    def setUp(self):
        super().setUp()
        self.plain = self.base / "plain"          # a directory with no .git, outside every scratch root
        self.plain.mkdir()
        self.inroot = self.scratch / "ws"          # a directory with no .git, inside a scratch root
        self.inroot.mkdir()
        self.elsewhere = self.base / "elsewhere"
        self.elsewhere.mkdir()

    def at(self, cwd, tool, extra=None, **tool_input):
        p = {"hook_event_name": "pre_tool_call", "tool_name": tool, "tool_input": tool_input,
             "session_id": "s", "cwd": str(cwd), "profile": "if-verifier", "extra": extra or {}}
        return guard.evaluate(p, environ=self.env, roots=[str(self.scratch)])

    def test_find_worktree_is_none_without_git(self):
        self.assertIsNone(guard.find_worktree(str(self.plain)))
        self.assertIsNone(guard.find_worktree(str(self.inroot)))
        self.assertEqual(guard.find_worktree(str(self.work / "sub")), str(self.work))

    def test_write_file_and_patch(self):
        for tool in ("write_file", "patch"):
            for cwd in (self.plain, self.inroot):
                with self.subTest(tool=tool, cwd=cwd.name):
                    self.assertIsNone(self.at(cwd, tool, path=str(self.run_dir / "n.txt"), content="x"))
                    self.assertIsNotNone(self.at(cwd, tool, path=str(self.elsewhere / "n.txt"), content="x"))
                    self.assertIsNotNone(self.at(cwd, tool, path="/etc/hosts", content="x"))
                    self.assertIsNotNone(self.at(cwd, tool, path=str(self.work / "a.py"), content="x"))
            with self.subTest(tool=tool, case="cwd outside every root"):
                self.assertIsNotNone(self.at(self.plain, tool, path=str(self.plain / "n.txt"), content="x"))
                self.assertIsNotNone(self.at(self.plain, tool, path="n.txt", content="x"))
            with self.subTest(tool=tool, case="cwd inside a root"):
                self.assertIsNone(self.at(self.inroot, tool, path=str(self.inroot / "n.txt"), content="x"))
                self.assertIsNone(self.at(self.inroot, tool, path="n.txt", content="x"))
                self.assertIsNotNone(self.at(self.inroot, tool, path="../../n.txt", content="x"))

    def test_shell_redirections(self):
        s = str(self.run_dir)
        cases = [
            # (cwd, command, blocked)
            (self.plain, "echo x > %s/f" % s, False),
            (self.plain, "echo x >> %s/f" % s, False),
            (self.plain, "mkdir -p %s/d && touch %s/d/f" % (s, s), False),
            (self.plain, "echo x > f", True),
            (self.plain, "echo x > ./sub/f", True),
            (self.plain, "echo x > %s/f" % self.elsewhere, True),
            (self.plain, "echo x > /etc/f", True),
            (self.plain, "touch f", True),
            (self.plain, "rm -rf %s" % self.elsewhere, True),
            (self.plain, "tee out.txt", True),
            (self.plain, "cd %s && echo x > f" % s, False),
            (self.plain, "cd %s && echo x > f" % self.elsewhere, True),
            (self.inroot, "echo x > f", False),
            (self.inroot, "echo x > %s/f" % self.inroot, False),
            (self.inroot, "echo x > ../f", False),
            (self.inroot, "echo x > ../../f", True),
            (self.inroot, "echo x > %s/f" % self.elsewhere, True),
            (self.inroot, "cd .. && cd .. && echo x > f", True),
        ]
        for cwd, cmd, blocked in cases:
            with self.subTest(cwd=cwd.name, cmd=cmd):
                out = self.at(cwd, "terminal", command=cmd)
                self.assertEqual(out is not None, blocked, out)

    def test_workdir_does_not_widen_access(self):
        out = self.at(self.plain, "terminal", command="echo x > f", workdir=str(self.elsewhere))
        self.assertIsNotNone(out)
        out = self.at(self.plain, "terminal", command="echo x > f", workdir=str(self.run_dir))
        self.assertIsNone(out)

    def test_git_state_stays_blocked_without_a_worktree(self):
        for cmd in ("git commit -m x", "git push", "hermes kanban comment t_1 hi", "gh issue comment 1 -b x"):
            with self.subTest(cmd=cmd):
                self.assertIsNotNone(self.at(self.plain, "terminal", command=cmd))
        self.assertIsNone(self.at(self.plain, "terminal", command="git status"))

    def test_scratch_root_inside_a_worktree_still_is_not_scratch(self):
        inner = self.work / "tmp"
        inner.mkdir()
        p = self.payload("write_file", path=str(inner / "x"), content="x")
        self.assertIsNotNone(guard.evaluate(p, environ=self.env, roots=[str(inner)]))

    # ---- the card's own Kanban scratch workspace
    def ws(self, tid="t_abc12345", layout="default"):
        if layout == "default":
            d = self.base / "hh" / "kanban" / "workspaces" / tid
        else:
            d = self.base / "hh" / "kanban" / "boards" / "issue-flow" / "workspaces" / tid
        d.mkdir(parents=True, exist_ok=True)
        return d

    def test_card_workspace_is_writable_when_the_hook_input_names_the_card(self):
        for layout in ("default", "board"):
            d = self.ws(layout=layout)
            extra = {"kanban_task_id": "t_abc12345"}
            for tool in ("write_file", "patch"):
                with self.subTest(layout=layout, tool=tool):
                    self.assertIsNone(self.at(d, tool, extra, path=str(d / "n.txt"), content="x"))
                    self.assertIsNone(self.at(d, tool, extra, path="n.txt", content="x"))
                    self.assertIsNone(self.at(d, tool, extra, path=str(d / "a" / "b.txt"), content="x"))
            with self.subTest(layout=layout, shell=True):
                self.assertIsNone(self.at(d, "terminal", extra, command="echo x > out.json"))
                self.assertIsNone(self.at(d, "terminal", extra, command="mkdir -p a && echo x > a/f"))

    def test_card_workspace_is_the_only_extra_writable_place(self):
        d = self.ws()
        sibling = self.ws("t_other999")
        extra = {"kanban_task_id": "t_abc12345"}
        for path in (str(sibling / "n.txt"), str(d.parent / "n.txt"), str(d.parent.parent / "n.txt"),
                     str(self.elsewhere / "n.txt"), "/etc/hosts", "../t_other999/n.txt", "../n.txt"):
            with self.subTest(path=path):
                self.assertIsNotNone(self.at(d, "write_file", extra, path=path, content="x"))
        self.assertIsNotNone(self.at(d, "terminal", extra, command="echo x > ../t_other999/f"))
        self.assertIsNotNone(self.at(d, "terminal", extra, command="rm -rf %s" % sibling))
        self.assertIsNotNone(self.at(d, "terminal", extra, command="git commit -m x"))
        self.assertIsNotNone(self.at(d, "terminal", extra, command="hermes kanban complete t_abc12345"))

    def test_card_workspace_needs_a_matching_card_id(self):
        d = self.ws()
        for extra in ({}, {"kanban_task_id": ""}, {"kanban_task_id": None}, {"kanban_task_id": "t_other999"},
                      {"kanban_task_id": "t_abc1234"}, {"kanban_task_id": ".."}, {"kanban_task_id": "../t_abc12345"},
                      {"kanban_task_id": 5}, "x", None):
            with self.subTest(extra=extra):
                p = {"tool_name": "write_file", "tool_input": {"path": str(d / "n.txt"), "content": "x"},
                     "cwd": str(d), "extra": extra}
                self.assertIsNotNone(guard.evaluate(p, environ=self.env, roots=[str(self.scratch)]))

    def test_card_workspace_needs_the_board_layout(self):
        odd = self.base / "other" / "workspaces" / "t_abc12345"
        odd.mkdir(parents=True)
        odd2 = self.base / "kanban" / "t_abc12345"
        odd2.mkdir(parents=True)
        extra = {"kanban_task_id": "t_abc12345"}
        for d in (odd, odd2, self.plain):
            with self.subTest(cwd=str(d)):
                self.assertIsNotNone(self.at(d, "write_file", extra, path=str(d / "n.txt"), content="x"))
        # an explicit root pin from HERMES_KANBAN_WORKSPACES_ROOT makes the first layout valid
        self.env["HERMES_KANBAN_WORKSPACES_ROOT"] = str(odd.parent)
        self.assertIsNone(self.at(odd, "write_file", extra, path=str(odd / "n.txt"), content="x"))

    def test_card_workspace_with_its_own_git_dir_is_a_worktree(self):
        d = self.ws()
        (d / ".git").mkdir()
        extra = {"kanban_task_id": "t_abc12345"}
        self.assertIsNotNone(self.at(d, "write_file", extra, path=str(d / "n.txt"), content="x"))

    def test_card_workspace_below_a_git_repository(self):
        d = self.ws()
        (self.base / "hh" / ".git").mkdir()
        extra = {"kanban_task_id": "t_abc12345"}
        self.assertIsNone(self.at(d, "write_file", extra, path=str(d / "n.txt"), content="x"))
        self.assertIsNotNone(self.at(d, "write_file", extra, path=str(self.base / "hh" / "config.yaml"), content="x"))

    def test_wire_protocol_with_a_card_workspace(self):
        d = self.ws()
        p = {"hook_event_name": "pre_tool_call", "tool_name": "write_file",
             "tool_input": {"path": str(d / "n.txt"), "content": "x"}, "session_id": "s", "cwd": str(d),
             "profile": "if-verifier", "extra": {"kanban_task_id": "t_abc12345"}}
        env = dict(os.environ, TMPDIR=str(self.scratch))
        r = subprocess.run([sys.executable, str(GUARD)], input=json.dumps(p), capture_output=True, text=True,
                           env=env, cwd=str(d))
        self.assertEqual((r.returncode, r.stdout), (0, ""))
        p["extra"] = {}
        r = subprocess.run([sys.executable, str(GUARD)], input=json.dumps(p), capture_output=True, text=True,
                           env=env, cwd=str(d))
        self.assertEqual(r.returncode, 2)


class ScratchCommands(GuardCase):
    """Contract 12.43: the guard allows the scratch commands that the skills give."""

    def setUp(self):
        super().setUp()
        home = self.base / "root" / "profiles" / "if-checker"
        self.root = home / "cache" / "scratch"
        self.root.mkdir(parents=True)
        # The hook has the environment of the run: TMPDIR is the temporary root of the profile.
        self.env.update(TMPDIR=str(self.root), HERMES_HOME=str(home), HERMES_KANBAN_BOARD="if-demo")

    def reason(self, command):
        return guard.evaluate(self.payload("terminal", command=command), environ=self.env)

    def lines(self, skill, *starts):
        text = (ROOT / "skills" / skill / "SKILL.md").read_text()
        return [line.strip().replace("<card id>", "t_0a1b2c3d") for line in text.splitlines()
                if line.strip().startswith(starts)]

    def test_allows_the_startup_command_of_each_skill(self):
        for skill in ("issue-flow-worker", "issue-flow-checker", "issue-flow-verifier",
                      "issue-flow-auditor"):
            with self.subTest(skill):
                lines = self.lines(skill, "export TMPDIR=")
                self.assertEqual(len(lines), 1)
                self.assertIsNone(self.reason(lines[0]))

    def test_allows_the_auditor_to_write_its_verdict_file_there(self):
        home = self.base / "root" / "profiles" / "if-auditor"
        card = home / "cache" / "scratch" / "card-if-demo-t_0a1b2c3d"
        card.mkdir(parents=True)
        self.env.update(TMPDIR=str(card.parent), HERMES_HOME=str(home))
        payload = self.payload("write_file", path=str(card / "verdict.json"), content="{}")
        self.assertIsNone(guard.evaluate(payload, environ=self.env))

    def test_allows_the_copy_of_the_repository_that_the_checker_makes(self):
        lines = self.lines("issue-flow-checker", 'mkdir -p "$TMPDIR/copy"', "ln -s ")
        self.assertEqual(len(lines), 2)
        for line in lines:
            with self.subTest(line):
                self.assertIsNone(self.reason(line))

    def test_blocks_the_other_ways_to_make_a_copy(self):
        for command in ('git clone --shared . "$TMPDIR/copy"',
                        'git worktree add --detach "$TMPDIR/copy" HEAD'):
            with self.subTest(command):
                self.assertIsNotNone(self.reason(command))


OUTSIDE = "%s is outside the scratch directory (the checker is read-only; write under `mktemp -d`)"
UNKNOWN_PLACE = "cannot tell where %r points; use a literal path under the scratch directory"
CARD = "t_0a1b2c3d"


class ShellCase(GuardCase):
    """A card with its own directory below the scratch root that all cards share."""

    def setUp(self):
        super().setUp()
        self.card = self.scratch / ("card-if-demo-%s" % CARD)
        self.card.mkdir()
        self.env.update(HERMES_KANBAN_BOARD="if-demo", HERMES_HOME=str(self.base / "hh"))
        # A check of another card left this link in the shared root.
        self.other = self.base / "other"
        (self.other / "node_modules").mkdir(parents=True)
        (self.scratch / "copy").mkdir()
        os.symlink(self.other / "node_modules", self.scratch / "copy" / "node_modules")

    def reason(self, command, card=CARD, **kw):
        payload = self.payload("terminal", command=command)
        payload["extra"] = {} if card is None else {"kanban_task_id": card}
        kw.setdefault("roots", [str(self.scratch)])
        return guard.evaluate(payload, environ=self.env, **kw)

    def skill_lines(self, skill, *starts):
        text = (ROOT / "skills" / skill / "SKILL.md").read_text()
        return [line.strip().replace("<card id>", CARD) for line in text.splitlines()
                if line.strip().startswith(starts)]


class ShellValues(ShellCase):
    """Contract 12.149: `$TMPDIR` is the directory of the card, and `$PWD` is the directory of the command."""

    THROUGH = 'echo x > "$TMPDIR/copy/node_modules/a"'

    def test_permits_the_copy_commands_beside_an_old_link_in_the_shared_root(self):
        lines = self.skill_lines("issue-flow-checker", 'mkdir -p "$TMPDIR/copy"', "ln -s ")
        self.assertEqual(len(lines), 2)
        for line in lines:
            with self.subTest(line):
                self.assertIsNone(self.reason(line))

    def test_refuses_a_write_through_a_link_in_the_directory_of_the_card(self):
        (self.card / "copy").mkdir()
        os.symlink(self.work, self.card / "copy" / "node_modules")
        self.assertEqual(self.reason(self.THROUGH), "redirection >: " + OUTSIDE % (self.work / "a"))

    def old_value_refusal(self):
        """The refusal shows the value of the environment: the guard follows the old link."""
        return "redirection >: " + OUTSIDE % (self.other / "node_modules" / "a")

    def test_keeps_the_value_of_the_environment_without_a_card_id(self):
        self.assertIsNone(self.reason(self.THROUGH))
        for card in (None, "", "..", "a/b", "../" + self.card.name):
            with self.subTest(card=card):
                self.assertEqual(self.reason(self.THROUGH, card=card), self.old_value_refusal())

    def test_keeps_the_value_of_the_environment_without_a_board(self):
        del self.env["HERMES_KANBAN_BOARD"]
        self.assertEqual(self.reason(self.THROUGH), self.old_value_refusal())

    def test_keeps_the_value_of_the_environment_without_the_directory_of_the_card(self):
        self.assertEqual(self.reason(self.THROUGH, card="t_ffffffff"), self.old_value_refusal())

    def test_refuses_pwd_in_the_worktree_when_the_environment_names_a_scratch_directory(self):
        self.env["PWD"] = str(self.run_dir)
        self.assertEqual(self.reason('echo x > "$PWD/a.txt"'), "redirection >: " + OUTSIDE % (self.work / "a.txt"))

    def test_permits_pwd_after_cd_into_the_scratch_directory(self):
        self.env["PWD"] = str(self.work)
        self.assertIsNone(self.reason('cd "$TMPDIR" && echo x > "$PWD/a.txt"'))
        self.assertIsNone(self.reason('cd "$TMPDIR" && echo x > "${PWD}/a.txt"'))

    def test_refuses_pwd_after_a_cd_that_the_guard_cannot_follow(self):
        self.env["PWD"] = str(self.run_dir)
        for change in ("cd -", "pushd /", "popd", 'cd "$X"'):
            with self.subTest(change):
                self.assertEqual(self.reason('cd "$TMPDIR" && %s && echo x > "$PWD/a.txt"' % change),
                                 "redirection >: " + UNKNOWN_PLACE % "$PWD/a.txt")

    def test_always_refuses_oldpwd(self):
        self.env["OLDPWD"] = str(self.run_dir)
        for command in ('echo x > "$OLDPWD/a.txt"', 'cd "$TMPDIR" && echo x > "$OLDPWD/a.txt"',
                        'OLDPWD="$TMPDIR"; echo x > "$OLDPWD/a.txt"'):
            with self.subTest(command):
                self.assertEqual(self.reason(command), "redirection >: " + UNKNOWN_PLACE % "$OLDPWD/a.txt")

    def test_does_not_know_a_pwd_that_the_command_assigns(self):
        for start in ('PWD="$TMPDIR"', 'export PWD="$TMPDIR"', '{ PWD="$TMPDIR"; }', "read PWD",
                      "printf -v PWD x", "unset PWD", "for PWD in /etc; do true; done"):
            with self.subTest(start):
                self.assertEqual(self.reason('cd "$TMPDIR"; %s; echo x > "$PWD/a.txt"' % start),
                                 "redirection >: " + UNKNOWN_PLACE % "$PWD/a.txt")

    def test_reads_the_path_after_the_options_of_cd(self):
        self.assertIsNone(self.reason('cd -P "$TMPDIR" && echo x > "$PWD/a.txt"'))
        for change in ("cd -P W", "cd -- W", "cd -L -- W"):
            change = change.replace("W", str(self.work))
            with self.subTest(change):
                self.assertEqual(self.reason('cd "$TMPDIR"; %s; echo x > "$PWD/a.txt"' % change),
                                 "redirection >: " + OUTSIDE % (self.work / "a.txt"))

    def test_does_not_know_pwd_after_an_eval_that_changes_it(self):
        for start in ("eval 'cd /etc'", "eval 'PWD=/etc'", "printf -vPWD %s /etc"):
            with self.subTest(start):
                self.assertEqual(self.reason('cd "$TMPDIR"; %s; echo x > "$PWD/a.txt"' % start),
                                 "redirection >: " + UNKNOWN_PLACE % "$PWD/a.txt")

    def test_knows_pwd_again_after_the_next_cd(self):
        self.assertIsNone(self.reason('PWD=/etc; cd "$TMPDIR" && echo x > "$PWD/a.txt"'))


class TmpdirStays(ShellCase):
    """Contract 12.149: `TMPDIR` of the shell that stays never leaves the scratch directory."""

    def outside(self, path):
        return "TMPDIR: " + OUTSIDE % path

    def unknown(self, value):
        return "TMPDIR: " + UNKNOWN_PLACE % value

    def test_refuses_a_value_outside_the_scratch_directory(self):
        w = str(self.work)
        for command in ("export TMPDIR=W", "TMPDIR=W", "declare -x TMPDIR=W", "typeset TMPDIR=W",
                        "readonly TMPDIR=W", "command export TMPDIR=W", "{ TMPDIR=W; }",
                        "if true; then TMPDIR=W; fi", "eval 'export TMPDIR=W'", "true && export TMPDIR=W",
                        "true || export TMPDIR=W", "export TMPDIR=W; ls", "(true); export TMPDIR=W",
                        "true | cat\nexport TMPDIR=W"):
            command = command.replace("=W", "=" + w)
            with self.subTest(command):
                self.assertEqual(self.reason(command), self.outside(w))

    def test_refuses_an_unknown_value(self):
        for command, value in (('export TMPDIR="$X"', "$X"), ("TMPDIR=$X", "$X"),
                               ('export TMPDIR="$(pwd)"', "$(...)"), ("export TMPDIR=", ""),
                               ("export TMPDIR=sub", "sub"), ("read TMPDIR", "$TMPDIR"),
                               ("printf -v TMPDIR x", "$TMPDIR"),
                               ("for TMPDIR in a; do true; done", "$TMPDIR")):
            with self.subTest(command):
                self.assertEqual(self.reason(command), self.unknown(value))

    def test_judges_the_value_at_the_end(self):
        self.assertIsNone(self.reason("export TMPDIR=%s; export TMPDIR=%s" % (self.work, self.run_dir)))
        self.assertEqual(self.reason("X=%s; export TMPDIR=$X; X=%s" % (self.work, self.run_dir)),
                         self.outside(self.work))
        self.assertEqual(self.reason("export TMPDIR+=/../.."), self.outside(self.base))
        self.assertIsNone(self.reason("export TMPDIR+=/sub"))
        self.assertIsNone(self.reason('export TMPDIR+=/a; export TMPDIR+=/b; export TMPDIR="$TMPDIR"'))
        self.assertEqual(self.reason("{ TMPDIR=%s; }; export TMPDIR+=/y" % self.work),
                         self.outside(self.work / "y"))
        self.assertEqual(self.reason("printf -vTMPDIR x"), self.unknown("$TMPDIR"))

    def test_permits_a_scratch_root_and_each_place_below_it(self):
        for command in ("export TMPDIR=%s" % self.scratch, "export TMPDIR=%s" % self.run_dir,
                        'export TMPDIR="$TMPDIR"', 'export TMPDIR="$(mktemp -d)"'):
            with self.subTest(command):
                self.assertIsNone(self.reason(command))

    def test_refuses_a_scratch_root_that_is_the_worktree(self):
        self.assertEqual(self.reason("export TMPDIR=%s" % self.work, roots=[str(self.work)]),
                         self.outside(self.work))

    def test_permits_the_startup_command_of_each_skill(self):
        self.env.update(TMPDIR=str(self.base / "hh" / "cache" / "scratch"))
        for skill in ("issue-flow-worker", "issue-flow-checker", "issue-flow-verifier", "issue-flow-auditor"):
            with self.subTest(skill):
                lines = self.skill_lines(skill, "export TMPDIR=")
                self.assertEqual(len(lines), 1)
                self.assertIsNone(self.reason(lines[0], roots=None))

    def test_leaves_a_value_that_does_not_stay(self):
        w = str(self.work)
        for command in ("TMPDIR=W ls", "env TMPDIR=W ls", "(export TMPDIR=W)", "(true; export TMPDIR=W)",
                        "echo $(export TMPDIR=W)", "sh -c 'export TMPDIR=W'", "export TMPDIR=W | cat",
                        "true | export TMPDIR=W", "export TMPDIR=W &", "(eval 'export TMPDIR=W')",
                        "bash <<EOF\nexport TMPDIR=W\nEOF"):
            command = command.replace("=W", "=" + w)
            with self.subTest(command):
                self.assertIsNone(self.reason(command))


class BackgroundCall(ShellCase):
    """Contract 12.157: a command in the background does not get the `TMPDIR` of the card."""

    THROUGH = ShellValues.THROUGH
    old_value_refusal = ShellValues.old_value_refusal

    def call(self, command, **tool_input):
        payload = self.payload("terminal", command=command, **tool_input)
        payload["extra"] = {"kanban_task_id": CARD}
        return guard.evaluate(payload, environ=self.env, roots=[str(self.scratch)])

    def test_refuses_the_write_with_background_true(self):
        self.assertEqual(self.call(self.THROUGH, background=True), self.old_value_refusal())

    def test_refuses_the_write_with_a_timeout_of_601(self):
        self.assertEqual(self.call(self.THROUGH, timeout=601), self.old_value_refusal())

    def test_refuses_the_write_with_an_ampersand_at_the_end(self):
        for end in (" &", " &  \n"):
            with self.subTest(end=end):
                self.assertEqual(self.call(self.THROUGH + end), self.old_value_refusal())

    def test_permits_the_write_in_the_foreground(self):
        (self.card / "copy" / "node_modules").mkdir(parents=True)
        self.assertIsNone(self.call(self.THROUGH))
        self.assertIsNone(self.call(self.THROUGH, background=False))
        self.assertIsNone(self.call(self.THROUGH, timeout=600))
        self.assertIsNone(self.call(self.THROUGH + " && true"))

    def test_refuses_the_write_with_background_as_a_text_of_true(self):
        for value in ("true", "True", " true "):
            with self.subTest(value=value):
                self.assertEqual(self.call(self.THROUGH, background=value), self.old_value_refusal())

    def test_refuses_the_write_with_a_timeout_as_a_text_above_the_limit(self):
        for value in ("900", " 900 ", "900.0", "9e2"):
            with self.subTest(value=value):
                self.assertEqual(self.call(self.THROUGH, timeout=value), self.old_value_refusal())

    # Contract 12.161: Hermes keeps each of these values, and each one is true for `if not background`.
    def test_refuses_the_write_with_each_background_value_that_hermes_takes_as_true(self):
        for value in ("true", "yes", "1", "no", "0", "null", " ", 1):
            with self.subTest(value=value):
                self.assertEqual(self.call(self.THROUGH, background=value), self.old_value_refusal())

    def test_permits_the_write_with_each_background_value_that_hermes_takes_as_false(self):
        (self.card / "copy" / "node_modules").mkdir(parents=True)
        for value in ("false", " False ", "", 0, None):
            with self.subTest(value=value):
                self.assertIsNone(self.call(self.THROUGH, background=value))

    def test_permits_the_write_with_each_other_text(self):
        (self.card / "copy" / "node_modules").mkdir(parents=True)
        for tool_input in ({"timeout": "600"},
                           {"timeout": "nan"}, {"timeout": "inf"}, {"timeout": "soon"}):
            with self.subTest(**tool_input):
                self.assertIsNone(self.call(self.THROUGH, **tool_input))

    def test_permits_a_value_that_the_command_sets(self):
        command = 'export TMPDIR=%s && echo x > "$TMPDIR/a"' % self.card
        self.assertIsNone(self.call(command, background=True))

    # Contract 12.162: each of these commands ends with `&`. Without `background` and with a short `timeout`, the guard
    # judges such a call as a foreground call, and as a background call, too.
    def link_in_the_card(self):
        """Put a link that leads out of the scratch directory in the directory of the card.

        The directory in the scratch root becomes a real one, so only the foreground reading refuses `THROUGH`."""
        old = self.scratch / "copy" / "node_modules"
        old.unlink()
        old.mkdir()
        (self.card / "copy").mkdir()
        (self.card / "copy" / "node_modules").symlink_to(self.work)

    def card_refusal(self):
        return "redirection >: " + OUTSIDE % (self.work / "a")

    def test_refuses_a_write_through_a_link_in_the_card_when_the_command_ends_with_an_ampersand(self):
        self.link_in_the_card()
        for end in ("; echo \\&", " # a comment &", " &"):
            with self.subTest(end=end):
                self.assertEqual(self.call(self.THROUGH + end), self.card_refusal())

    def test_gives_the_message_of_the_foreground_when_both_readings_refuse(self):
        (self.card / "copy").mkdir()
        (self.card / "copy" / "node_modules").symlink_to(self.work)
        self.assertEqual(self.call(self.THROUGH, background=True), self.old_value_refusal())
        self.assertEqual(self.call(self.THROUGH + " &"), self.card_refusal())

    def test_reads_a_call_that_background_or_timeout_starts_only_in_the_background(self):
        self.link_in_the_card()
        for tool_input in ({"background": True}, {"timeout": 601}):
            with self.subTest(**tool_input):
                self.assertIsNone(self.call(self.THROUGH + " &", **tool_input))

    def test_permits_a_write_below_the_card_when_the_command_sets_tmpdir_and_ends_with_an_ampersand(self):
        below = self.card / "below"
        below.mkdir()
        self.assertIsNone(self.call('export TMPDIR=%s && echo x > "$TMPDIR/a" &' % below))

    def test_refuses_the_write_with_a_timeout_as_a_text_of_many_digits(self):
        for digits in (309, 4300):
            with self.subTest(digits=digits):
                self.assertEqual(self.call(self.THROUGH, timeout="9" * digits), self.old_value_refusal())

    def test_takes_the_limit_from_the_environment(self):
        self.env["TERMINAL_MAX_FOREGROUND_TIMEOUT"] = "900"
        self.assertIsNone(self.call(self.THROUGH, timeout=601))
        self.assertIsNone(self.call(self.THROUGH, timeout=900))
        self.assertEqual(self.call(self.THROUGH, timeout=901), self.old_value_refusal())

    def test_takes_a_limit_of_600_when_the_value_is_no_whole_number(self):
        self.env["TERMINAL_MAX_FOREGROUND_TIMEOUT"] = "x"
        self.assertIsNone(self.call(self.THROUGH, timeout=600))
        self.assertEqual(self.call(self.THROUGH, timeout=601), self.old_value_refusal())


class KeywordAndAssignment(ShellCase):
    """Contract 12.152: keywords and assignments in front of a command do not hide it."""

    AFTER_KEYWORD = {
        "if": "if X=1 git push; then true; fi",
        "then": "if true; then X=1 git push; fi",
        "else": "if false; then true; else X=1 git push; fi",
        "elif": "if false; then true; elif X=1 git push; then true; fi",
        "do": "for a in b; do X=1 git push; done",
        "while": "while X=1 git push; do break; done",
        "until": "until X=1 git push; do break; done",
        "!": "! X=1 git push",
        "{": "{ X=1 git push; }",
    }

    def same_refusal(self, command, alone):
        expected = self.term(alone)
        self.assertIsNotNone(expected)
        self.assertEqual(self.term(command), expected)

    def test_refuses_a_push_behind_each_keyword_and_an_assignment(self):
        for keyword, command in self.AFTER_KEYWORD.items():
            with self.subTest(keyword):
                subprocess.run(["bash", "-n", "-c", command], check=True)
                self.same_refusal(command, "git push")

    def test_refuses_a_command_behind_two_assignments_or_a_keyword_and_a_write(self):
        self.same_refusal("{ X=1 Y=2 git push; }", "git push")
        self.same_refusal("if true; then X=1 touch a.txt; fi", "touch a.txt")

    def test_reads_time_as_a_keyword(self):
        for command, alone in (("time export TMPDIR=W", "export TMPDIR=W"),
                               ("time -p export TMPDIR=W", "export TMPDIR=W"),
                               ("time X=1 git push", "git push"),
                               ("time -- X=1 git push", "git push"),
                               ("time -p -- X=1 git push", "git push"),
                               ("X=1 ! time -p Y=2 git push", "git push")):
            with self.subTest(command):
                self.same_refusal(command, alone)
        for command in ("time ls", "time -p git status"):
            with self.subTest(command):
                self.assertIsNone(self.term(command))

    def test_permits_a_read_behind_a_keyword_and_an_assignment(self):
        for command in ("{ X=1 git status; }", "if true; then X=1 ls; fi"):
            with self.subTest(command):
                self.assertIsNone(self.term(command))

    def test_counts_an_assignment_of_tmpdir_behind_a_keyword_as_before(self):
        self.same_refusal("if true; then X=1 TMPDIR=W ; fi", "TMPDIR=W")
        self.same_refusal("{ X=1 export TMPDIR=W ; }", "export TMPDIR=W")

    def test_does_not_take_a_value_from_an_assignment_behind_a_keyword(self):
        # The group runs in a pipeline, so bash keeps the first value of D.
        command = 'D=W ; { X=1 D=S ; } | cat; touch "$D/a"'
        self.assertEqual(self.term(command), "touch: " + OUTSIDE % (self.work / "a"))


class FailClosed(GuardCase):
    def test_bad_payloads_block(self):
        for bad in (None, [], "x", 3, {}, {"tool_name": ""}, {"tool_name": "terminal"},
                    {"tool_name": "terminal", "tool_input": "ls"},
                    {"tool_name": "terminal", "tool_input": {}},
                    {"tool_name": "terminal", "tool_input": {"command": 7}},
                    {"tool_name": "write_file", "tool_input": None}):
            with self.subTest(bad=bad):
                self.assertIsNotNone(guard.evaluate(bad, environ=self.env, roots=[str(self.scratch)]))

    def test_unparseable_commands_block(self):
        for cmd in ('echo "x', "echo 'x", "echo $(ls", "echo `ls", "cat <", "echo x >", "echo \\"):
            with self.subTest(cmd=cmd):
                self.assertIsNotNone(self.check("terminal", command=cmd))

    def test_empty_command_allowed(self):
        self.assertIsNone(self.check("terminal", command=""))

    def test_deep_nesting_blocks(self):
        cmd = "ls"
        for _ in range(12):
            cmd = "sh -c '%s'" % cmd.replace("'", "'\\''")
        self.assertIsNotNone(self.check("terminal", command=cmd))


BROWSER_ROLES = ("if-verifier", "if-explorer")
OTHER_READ_ONLY_ROLES = ("if-checker", "if-auditor", "if-product", "if-architect", "if-ux", "if-qa", "if-architect-2", "if-challenger")
NEW_BLOCKED_TOOLS = {   # contract 12.193
    "cronjob_manage": "cronjob_manage is blocked on a read-only role: cronjob_manage schedules work outside the card",
    "cronjob": "cronjob is blocked on a read-only role: cronjob schedules work outside the card",
    "delegate_task": "delegate_task is blocked on a read-only role: delegate_task starts another agent that this guard may not check",
}
BROWSER_TOOLS = {
    "browser_exec": "browser_exec is blocked on a read-only role: browser_exec runs code this guard cannot inspect",
    "browser_cdp": "browser_cdp is blocked on a read-only role: browser_cdp sends browser commands this guard cannot inspect",
}
MESSAGE = ("issue-flow read-only guard: %s. The checker never writes to the worktree, git or the forge; "
           "write scratch files only under the directory from `mktemp -d`.")


class ToolsOfHermes112(GuardCase):
    """Contract 12.193: each tool of Hermes 1.1.2 that can write or run code has an answer."""

    def of_role(self, role, tool, **tool_input):
        return guard.evaluate(self.payload(tool, **tool_input), environ=self.env, roots=[str(self.scratch)],
                              profile_home=str(self.base / "profiles" / role))

    def test_input_for_a_running_program_is_blocked(self):
        for tool in ("process_manage", "process"):
            for action in ("write", "submit"):
                with self.subTest(tool=tool, action=action):
                    self.assertEqual(self.check(tool, action=action, session_id="p", data="x"),
                                     "%s %s sends input to a program that this guard cannot inspect" % (tool, action))

    def test_the_other_actions_of_process_manage_pass(self):
        for tool in ("process_manage", "process"):
            for action in ("list", "poll", "log", "wait", "kill", "close"):
                with self.subTest(tool=tool, action=action):
                    self.assertIsNone(self.check(tool, action=action, session_id="p"))

    def test_process_manage_without_arguments_is_blocked(self):
        payload = dict(self.payload("process_manage"), tool_input=None)
        self.assertEqual(guard.evaluate(payload, environ=self.env, roots=[]),
                         "tool_input missing or not an object for process_manage")

    def test_a_role_reports_with_the_board_tools(self):
        """Contract 12.201: a card is no room turn, and a read-only role returns its verdict there."""
        for role in BROWSER_ROLES + OTHER_READ_ONLY_ROLES:
            for tool in ("kanban_complete", "kanban_block", "kanban_comment"):
                with self.subTest(role=role, tool=tool):
                    self.assertIsNone(self.of_role(role, tool, summary="x"))

    def test_every_role_is_blocked_from_a_change_of_the_accounts_and_servers(self):
        for role in BROWSER_ROLES + OTHER_READ_ONLY_ROLES:
            for action in ("connect", "reconnect", "display", "rename", "install", "enable", "disable", "remove", "authorize"):
                with self.subTest(role=role, action=action):
                    self.assertEqual(self.of_role(role, "manage_connections", action=action),
                                     "manage_connections %s changes the accounts or servers of this machine" % action)
            for args in ({}, {"action": "status"}):
                with self.subTest(role=role, args=args):
                    self.assertIsNone(self.of_role(role, "manage_connections", **args))

    def test_the_whole_message_of_a_blocked_connection(self):
        script = self.base / "profiles" / "if-checker" / "hooks" / "readonly-guard.py"
        script.parent.mkdir(parents=True)
        shutil.copy2(GUARD, script)
        r = subprocess.run([sys.executable, str(script)], input=json.dumps(self.payload("manage_connections", action="install")),
                           capture_output=True, text=True, cwd=str(self.work))
        message = MESSAGE % "manage_connections install changes the accounts or servers of this machine"
        self.assertEqual((r.returncode, json.loads(r.stdout)), (2, {"action": "block", "message": message}))

    def test_every_role_is_blocked_from_a_schedule_and_from_another_agent(self):
        for role in BROWSER_ROLES + OTHER_READ_ONLY_ROLES:
            for tool, reason in NEW_BLOCKED_TOOLS.items():
                with self.subTest(role=role, tool=tool):
                    self.assertEqual(self.of_role(role, tool), reason)

    def test_the_browser_is_open_for_the_two_roles_that_work_with_it(self):
        for tool, reason in BROWSER_TOOLS.items():
            for role in BROWSER_ROLES:
                with self.subTest(role=role, tool=tool):
                    self.assertIsNone(self.of_role(role, tool, code="print(1)"))
            for role in OTHER_READ_ONLY_ROLES:
                with self.subTest(role=role, tool=tool):
                    self.assertEqual(self.of_role(role, tool, code="print(1)"), reason)

    def test_the_installed_script_knows_its_role_and_gives_the_whole_message(self):
        calls = [(tool, {}, reason) for tool, reason in {**BROWSER_TOOLS, **NEW_BLOCKED_TOOLS}.items()]
        calls += [("process_manage", {"action": action},
                   "process_manage %s sends input to a program that this guard cannot inspect" % action) for action in ("write", "submit")]
        for role in ("if-verifier", "if-checker"):
            script = self.base / "profiles" / role / "hooks" / "readonly-guard.py"
            script.parent.mkdir(parents=True)
            shutil.copy2(GUARD, script)
            for tool, args, reason in calls:
                with self.subTest(role=role, tool=tool, args=args):
                    r = subprocess.run([sys.executable, str(script)], input=json.dumps(self.payload(tool, **args)),
                                       capture_output=True, text=True, cwd=str(self.work))
                    if role == "if-verifier" and tool in BROWSER_TOOLS:
                        self.assertEqual((r.returncode, r.stdout), (0, ""))
                    else:
                        self.assertEqual((r.returncode, json.loads(r.stdout)), (2, {"action": "block", "message": MESSAGE % reason}))


class ProgramFromStdin(GuardCase):
    """Contract 12.193: an interpreter without a program reads it from stdin, and no guard sees that."""

    def both(self, command):
        """The answers for a command in the foreground and in the background."""
        return [self.check("terminal", command=command, **more) for more in ({}, {"background": True}, {"background": True, "pty": True})]

    def test_an_interpreter_without_a_program_is_blocked(self):
        for command, name in (
                ("python3", "python3"), ("python3 -i", "python3"), ("python3 -", "python3"), ("node", "node"),
                ("python", "python"), ("python3.14 -u", "python3.14"), ("/usr/bin/python3 -Bi", "python3"),
                ("python3 -i x.py", "python3"), ("python3 -i -c 'print(1)'", "python3"), ("python3 -W ignore", "python3"),
                ("python3 -X dev -", "python3"), ("python3 /dev/stdin", "python3"), ("python3 /proc/self/fd/0", "python3"),
                ("python3 -m code", "python3"), ("python3 -masyncio", "python3"), ("python3 -m pdb x.py", "python3"),
                ("python3 < x.py", "python3"), ("cat x.py | python3", "python3"), ("cat x.py | python3 - a", "python3"),
                ("env A=1 python3", "python3"), ("timeout 5 python3 -q", "python3"), ("ls && python3", "python3"),
                ("python3 <<< \"$(cat x.py)\"", "python3"), ("pypy3", "pypy3"),
                ("node -i", "node"), ("node --interactive", "node"), ("node -", "node"), ("node -r ./x.js", "node"),
                ("node -i -e 'x'", "node"), ("nodejs", "nodejs"),
                ("perl", "perl"), ("perl -w", "perl"), ("ruby", "ruby"), ("ruby -", "ruby"), ("php", "php"), ("php -a", "php"),
                ("lua", "lua"), ("lua -i", "lua")):
            with self.subTest(command=command):
                self.assertEqual(self.both(command), ["%s reading its program from stdin cannot be inspected" % name] * 3)

    def test_each_name_of_the_file_stdin_is_blocked(self):
        for path in (
                "-", "/dev/stdin", "/dev/fd/0", "/proc/self/fd/0", "/proc/thread-self/fd/0", "/proc/$$/fd/0", "/proc/1234/fd/0",
                "/dev/../dev/stdin", "//dev//stdin", "/dev/./fd/0", "/dev/fd/../../self/fd/0", "/proc/self/task/12/fd/0",
                "/proc/1234/../self/fd/0", "/proc/$PID/fd/0", "\"/proc/${PID}/fd/0\"", "/proc/$(pgrep -n x)/fd/0",
                "/proc/`pgrep -n x`/fd/0", "../" * 40 + "dev/stdin"):
            for program in ("python3", "python3 -u", "python3 --", "node", "perl", "ruby", "php", "lua"):
                command = "%s %s" % (program, path)
                with self.subTest(command=command):
                    self.assertEqual(self.both(command),
                                     ["%s reading its program from stdin cannot be inspected" % program.split()[0]] * 3)
        for command in ("cd /dev && python3 stdin", "cd /proc/self/fd && python3 0"):
            with self.subTest(command=command):
                self.assertEqual(self.both(command), ["python3 reading its program from stdin cannot be inspected"] * 3)

    def test_a_file_with_a_similar_path_passes(self):
        for path in ("dev/stdin", "proc/self/fd/0", "stdin", "0", "fd/0", "./dev/fd/0", "/srv/proc/1/fd/0", "/dev/stdin.py",
                     "/proc/self/fd/10"):
            with self.subTest(path=path):
                self.assertEqual(self.both("python3 %s" % path), [None] * 3)

    def test_an_interpreter_with_a_program_passes(self):
        for command in (
                "python3 x.py", "python3 -m unittest", "python3 --version", "python3 -V", "python3 -VV", "python3 -h", "python3 --help",
                "python3 -u x.py -i", "python3 -W ignore x.py", "python3 -Wignore -X dev x.py -", "python3 -Bm unittest -v",
                "python3 -c 'print(1)'", "python3 -Bc 'print(1)'", "python3 -m json.tool < x.json", "cat x.json | python3 -c 'print(1)'",
                "python3 -- x.py", "python3 --check-hash-based-pycs always x.py", "python3-config --includes",
                "python3 - <<'EOF'\nprint(1)\nEOF", "python3 <<< 'print(1)'", "echo x.py | xargs python3",
                "node x.js", "node --test", "node --version", "node -v", "node -p 1", "node -e 1", "node --eval=1", "node -r ./a.js x.js",
                "node --check x.js", "node --run build", "node --watch x.js",
                "perl x.pl", "perl -ne 'print' x", "perl -v", "perl -MJSON -e 1", "ruby x.rb", "ruby -e 1", "ruby --version", "ruby -v",
                "php x.php", "php -r 'echo 1;'", "php -v", "php -l x.php", "php -f x.php", "lua x.lua", "lua -v", "lua -e 'print(1)'"):
            with self.subTest(command=command):
                self.assertEqual(self.both(command), [None] * 3)

    def test_the_code_of_a_here_string_is_inspected(self):
        self.assertEqual(self.check("terminal", command="python3 <<< 'import shutil; shutil.rmtree(1)'"),
                         "inline python3 code that writes files or runs commands ('shutil.'); "
                         "put a read-only check in the test command instead")


SHELL_STDIN = "a shell reading commands from stdin cannot be inspected"
SHELL_XARGS = "a shell that gets its commands from xargs cannot be inspected"


class ShellFromStdin(GuardCase):
    """Contract 12.200: a shell that reads its commands from stdin, in each form."""

    def foreground(self, command):
        return self.check("terminal", command=command)

    def each_way(self, command):
        """The answers for a command in the foreground, in the background and with `pty`."""
        return [self.check("terminal", command=command, **more) for more in ({}, {"background": True}, {"background": True, "pty": True})]

    def blocked(self, reason, commands):
        for command in commands:
            with self.subTest(command=command):
                self.assertEqual(self.each_way(command), [reason] * 3)

    def blocked_with_a_pipe(self, reason, commands):
        for command in commands:
            with self.subTest(command=command):
                self.assertEqual(self.foreground(command), reason)

    def test_a_shell_with_the_option_s_and_an_argument(self):
        self.blocked(SHELL_STDIN, ("bash -s x", "bash -s -- x", "zsh -s x", "env bash -s x", "bash -es x", "sh -s -- -c ls",
                                   "bash -o pipefail -s x", "find . -exec bash -s {} \\;"))
        self.blocked_with_a_pipe(SHELL_STDIN, ("cat x | bash -s x",))

    def test_a_shell_with_stdin_as_its_file(self):
        self.blocked(SHELL_STDIN, ("bash /dev/stdin", "bash /dev/fd/0", "sh -", "bash -- /dev/stdin", "bash /proc/self/fd/0 x",
                                   "bash -x /dev/stdin", "cd /dev && bash stdin", "bash +o posix", "bash -O extglob"))
        self.blocked_with_a_pipe(SHELL_STDIN, ("cat x | bash /dev/stdin", "cat x | sh -"))

    def test_source_of_stdin(self):
        self.blocked(SHELL_STDIN, tuple("%s %s" % (name, path) for name in ("source", ".", "command source", "builtin .")
                                        for path in ("/dev/stdin", "/dev/fd/0", "/proc/self/fd/0", "-", "-- /dev/stdin")))
        self.blocked_with_a_pipe(SHELL_STDIN, ("cat x | source /dev/stdin", "cat x | . /dev/stdin"))

    def test_a_shell_with_an_rcfile(self):
        self.blocked(SHELL_STDIN, ("bash --rcfile x", "bash --init-file x", "bash --rcfile x -i",
                                   "bash --rcfile /dev/stdin -ic true", "bash --rcfile /dev/stdin x.sh"))

    def test_a_shell_that_gets_its_code_from_xargs(self):
        self.blocked_with_a_pipe(SHELL_XARGS, (
            "cat x | xargs -I{} sh -c '{}'", "cat x | xargs -I {} bash -c 'echo {}'", "cat x | xargs -IX sh -c X",
            "cat x | xargs -i sh -c '{}'", "cat x | xargs -iX sh -c X", "cat x | xargs --replace sh -c '{}'",
            "cat x | xargs --replace=X sh -c X", "cat x | xargs -0I{} sh -c '{}'", "cat x | xargs sh -c",
            "cat x | xargs -n 1 bash -c", "cat x | xargs -0n1 zsh -ec", "cat x | xargs --max-args 1 sh -c",
            "cat x | xargs env sh -c"))
        self.blocked(SHELL_XARGS, ("xargs -a x -I{} sh -c '{}'", "xargs -a x sh -c"))

    def test_xargs_options_do_not_hide_the_command(self):
        for command in ("cat x | xargs -i rm {}", "cat x | xargs -0n 1 rm", "cat x | xargs --max-args 1 rm"):
            with self.subTest(command=command):
                self.assertEqual(self.foreground(command), "rm under xargs: its targets come from stdin and cannot be checked")

    def test_the_code_after_an_option_with_a_value_is_inspected(self):
        for command in ("bash --rcfile x -c 'rm y'", "bash -O extglob -c 'rm y'", "bash +x -c 'rm y'"):
            with self.subTest(command=command):
                self.assertTrue(self.foreground(command).startswith("rm: "), command)

    def test_an_option_that_names_stdin_as_the_file(self):
        for command, name in (("php -f /dev/stdin", "php"), ("php -f/dev/fd/0", "php"), ("php -f=/dev/stdin", "php"),
                              ("php --file /dev/stdin", "php"), ("php --file=/proc/self/fd/0", "php"), ("php -f -", "php"),
                              ("php -F /dev/stdin", "php"), ("php --process-file /dev/stdin", "php"),
                              ("node -r /dev/stdin x.js", "node"), ("node --require=/dev/stdin x.js", "node"),
                              ("node --import /dev/stdin x.js", "node"), ("ruby -r /dev/stdin x.rb", "ruby")):
            self.blocked("%s reading its program from stdin cannot be inspected" % name, (command,))

    def test_bun_and_deno_without_a_program(self):
        for name, commands in (
                ("bun", ("bun", "bun repl", "bun -", "bun /dev/stdin", "bun run -", "bun run /dev/fd/0", "bun --cwd sub",
                         "bun -r /dev/stdin x.ts", "bun --smol", "env bun")),
                ("deno", ("deno", "deno repl", "deno repl -A", "deno -", "deno run -", "deno run -A /dev/stdin", "deno -q",
                          "deno -L info"))):
            self.blocked("%s reading its program from stdin cannot be inspected" % name, commands)
        self.assertEqual(self.foreground("cat x.ts | deno run -"), "deno reading its program from stdin cannot be inspected")

    def test_what_reads_no_command_from_stdin_passes(self):
        for command in (
                "bash file.sh", "sh file.sh a b", "bash -x file.sh -s", "bash -- file.sh", "bash - file.sh", "bash -o pipefail file.sh",
                "bash --norc file.sh", "bash --rcfile x file.sh", "bash --rcfile x -c 'ls'", "bash file.sh /dev/stdin",
                "bash -c 'ls'", "bash -lc 'ls -s'", "bash -c 'ls' -s", "sh -ec -- 'ls'", "zsh -oerrexit -c 'ls'",
                # The command of point 5 of the issue: as a shell gets it, and with the backslashes of the issue text.
                "xargs -I{} sh -c 'echo \"$1\"' _ {}", r"""xargs -I{} sh -c 'echo \"$1\"' _ {}""",
                "xargs -a x -I{} sh -c 'echo \"$1\"' _ {}", "cat x | xargs -I{} sh -c 'echo \"$1\"' _ {}",
                "cat x | xargs sh -c 'echo \"$@\"' _", "cat x | xargs -n1 bash file.sh", "cat x | xargs -i echo {}",
                "bash <<'EOF'\nls\nEOF", "bash -s x <<'EOF'\nls\nEOF", "bash /dev/stdin <<<'ls'", "sh - <<<'ls'",
                "source /dev/stdin <<'EOF'\nls\nEOF", ". /dev/stdin <<<'ls'", "source env.sh", ". ./env.sh", "source stdin",
                "bun test", "deno test", "bun run build", "bun x.ts", "bun run x.ts -", "bun -e 1", "bun -p 1", "bun --eval=1",
                "bun --version", "bun -v", "bun --help", "bun - <<<'1'", "deno --version", "deno -V", "deno run x.ts",
                "deno run -A x.ts -", "deno eval 1", "deno fmt -", "cat x | xargs bun", "php -f x.php", "php --file x.php",
                "php -f /dev/stdin <<<'echo 1;'", "node -r ./a.js x.js"):
            with self.subTest(command=command):
                self.assertEqual(self.each_way(command), [None] * 3)

    def test_other_spellings_do_not_hide_stdin(self):
        # bash reads `+s` as `-s`, takes a long option with one dash, and `3<<<` is not its stdin.
        self.blocked(SHELL_STDIN, ("bash +s x", "bash -rcfile /dev/stdin -i", "bash -init-file x", "bash -norc", "bash -s 3<<<ls",
                                   "source /dev/stdin 3<<<ls"))
        self.assertEqual(self.foreground("bash +c 'rm y'")[:4], "rm: ")
        for command in ("bash -norc file.sh", "bash -posix -c 'ls'", "bash -s 0<<<ls", "bash file.sh 3<<<x"):
            with self.subTest(command=command):
                self.assertIsNone(self.foreground(command))

    def test_the_text_of_a_here_document_is_inspected(self):
        for command in ("bash -s x <<'EOF'\nrm y\nEOF", "bash /dev/stdin <<<'rm y'", "source /dev/stdin <<'EOF'\nrm y\nEOF",
                        ". /dev/stdin <<<'rm y'", "bash --rcfile /dev/stdin -ic 'ls' <<<'rm y'"):
            with self.subTest(command=command):
                self.assertTrue(self.foreground(command).startswith("rm: "), command)
        self.assertEqual(self.foreground("bun - <<'EOF'\nrequire('fs').writeFileSync('a', '')\nEOF"),
                         "inline bun code that writes files or runs commands ('writeFile'); "
                         "put a read-only check in the test command instead")

    def test_the_commands_of_the_runbooks_of_the_read_only_roles_pass(self):
        # The checker, the verifier, the auditor and the explorer. `<...>` of a runbook has a value here.
        for command in (
                "git diff --stat main...HEAD", "git fetch origin && git rev-parse HEAD", "git log -1 --format=%cs -- x.py",
                "mktemp -d", "curl -sI https://example.com", "curl -s https://example.com",
                'export TMPDIR="S/card-b-t_1" && mkdir -p "$TMPDIR" && echo "$TMPDIR"',
                'mkdir -p "$TMPDIR/copy" && git archive HEAD | tar -x -C "$TMPDIR/copy"',
                'ln -s "$PWD/node_modules" "$TMPDIR/copy/node_modules"',
                'd=$(mktemp -d) && git archive main | tar -x -C "$d" && ln -s "$PWD/node_modules" "$d/node_modules" && echo "$d"'):
            with self.subTest(command=command):
                self.assertIsNone(self.term(command))


class Protocol(GuardCase):
    def run_guard(self, stdin, env=None):
        e = dict(os.environ, TMPDIR=str(self.scratch))
        e.pop("ISSUE_FLOW_GUARD_SCRATCH", None)
        e.update(env or {})
        return subprocess.run([sys.executable, str(GUARD)], input=stdin, capture_output=True, text=True,
                              env=e, cwd=str(self.work))

    def test_allow_is_exit_zero_and_silent(self):
        r = self.run_guard(json.dumps(self.payload("terminal", command="git status")))
        self.assertEqual((r.returncode, r.stdout, r.stderr), (0, "", ""))

    def test_block_is_exit_two_with_json_message(self):
        r = self.run_guard(json.dumps(self.payload("terminal", command="git push")))
        self.assertEqual(r.returncode, 2)
        out = json.loads(r.stdout)
        self.assertEqual(out["action"], "block")
        self.assertTrue(out["message"].strip())
        self.assertIn("git push", out["message"])
        self.assertTrue(r.stderr.strip())

    def test_garbage_input_blocks(self):
        for stdin in ("", "not json", "{", "[1]", "null"):
            with self.subTest(stdin=stdin):
                r = self.run_guard(stdin)
                self.assertEqual(r.returncode, 2)
                self.assertEqual(json.loads(r.stdout)["action"], "block")

    def test_scratch_from_tmpdir_env(self):
        p = self.payload("write_file", path=str(self.scratch / "n.txt"), content="x")
        self.assertEqual(self.run_guard(json.dumps(p)).returncode, 0)
        p = self.payload("write_file", path=str(self.work / "n.txt"), content="x")
        self.assertEqual(self.run_guard(json.dumps(p)).returncode, 2)

    def test_checker_flow_end_to_end(self):
        """The commands a checker run issues, in order, with a real mktemp -d scratch."""
        flow = [
            "S=$(mktemp -d)",
            "git status --short",
            "git diff origin/main...HEAD --stat",
            "python3 -m unittest discover -s tests > %s/test.out 2>&1" % self.scratch,
            "cat %s/test.out | tail -5" % self.scratch,
        ]
        for cmd in flow:
            with self.subTest(cmd=cmd):
                r = self.run_guard(json.dumps(self.payload("terminal", command=cmd)))
                self.assertEqual(r.returncode, 0, r.stdout)


if __name__ == "__main__":
    unittest.main()
