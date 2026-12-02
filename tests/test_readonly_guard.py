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


class GuardCase(unittest.TestCase):
    def setUp(self):
        self.base = Path(tempfile.mkdtemp(prefix="guard-test-")).resolve()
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
