"""Tests for `scripts/release_check.py` (contract section 12.146).

Each test has a temporary repository with a bare repository as its remote `origin`. No test opens a network connection.
"""

import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

SCRIPT = Path(__file__).resolve().parent.parent / "scripts" / "release_check.py"


class ReleaseCheck(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.tmp = Path(temporary.name)
        self.env = {key: value for key, value in os.environ.items() if not key.startswith(("GIT_", "ISSUE_FLOW_"))}
        self.env.update(HOME=str(self.tmp), GIT_CONFIG_NOSYSTEM="1", GIT_AUTHOR_NAME="t", GIT_AUTHOR_EMAIL="t@x",
                        GIT_COMMITTER_NAME="t", GIT_COMMITTER_EMAIL="t@x")
        self.repo, self.remote = self.tmp / "repo", self.tmp / "remote.git"
        # The global file of this HOME also holds for `git receive-pack` in the remote, which gets no `GIT_CONFIG_*`.
        (self.tmp / ".gitconfig").write_text("[maintenance]\n\tauto = false\n[gc]\n\tauto = 0\n")
        self.git("init", "-q", "--bare", str(self.remote), cwd=self.tmp)
        self.git("init", "-q", str(self.repo), cwd=self.tmp)
        self.git("remote", "add", "origin", str(self.remote))
        self.first = self.commit('version: "0.1.0"')

    def git(self, *args, cwd=None):
        return subprocess.run(["git", *args], cwd=str(cwd or self.repo), env=self.env, check=True,
                              capture_output=True, text=True).stdout.strip()

    def commit(self, line):
        (self.repo / "plugin.yaml").write_text(f"name: issue-flow\n{line}\n")
        self.git("add", "plugin.yaml")
        self.git("commit", "-q", "--allow-empty", "-m", line or "none")
        return self.git("rev-parse", "HEAD")

    def tag(self, name, commit, annotated=True):
        self.git("tag", *(["-a", "-m", name] if annotated else []), name, commit)
        self.git("push", "-q", "origin", f"refs/tags/{name}")

    def check(self, *args, code=0, stdout="", stderr=""):
        """Run the script, and assert the exit code and both whole outputs. It must write nothing."""
        def files():
            return {path: path.read_bytes() for path in self.tmp.rglob("*") if path.is_file()}

        before = files()
        r = subprocess.run([sys.executable, "-B", str(SCRIPT), *args], cwd=str(self.repo), env=self.env,
                           capture_output=True, text=True)
        self.assertEqual((r.returncode, r.stdout, r.stderr), (code, stdout, stderr))
        self.assertEqual(files(), before)

    def test_git_starts_no_background_work(self):
        """Contract 12.185: `git maintenance` in the background adds and removes a file between the two looks."""
        self.assertEqual([self.git("config", "--get", key) for key in ("maintenance.auto", "gc.auto")],
                         ["false", "0"])

    def test_a_version_without_a_tag_passes(self):
        self.check(stdout="v0.1.0 has no tag yet.\n")

    def test_other_tags_do_not_count(self):
        self.tag("v0.1.00", self.first)
        self.tag("v0.1.0-rc1", self.first)
        self.commit('version: "0.1.0"')
        self.check(stdout="v0.1.0 has no tag yet.\n")

    def test_the_tag_of_this_commit_passes(self):
        for annotated in (True, False):
            with self.subTest(annotated=annotated):
                number = f"0.2.{int(annotated)}"
                self.tag(f"v{number}", self.commit(f'version: "{number}"'), annotated)
                self.check(stdout=f"v{number} is the tag of this commit.\n")

    def test_a_version_that_is_tagged_on_another_commit_is_refused(self):
        for annotated in (True, False):
            with self.subTest(annotated=annotated):
                number = f"0.3.{int(annotated)}"
                tagged = self.commit(f'version: "{number}"')
                self.tag(f"v{number}", tagged, annotated)
                self.commit(f'version: "{number}"')
                self.check(code=1, stderr=f"release_check.py: v{number} is the tag of {tagged[:7]} already; "
                                          "raise \"version\" in plugin.yaml\n")

    def test_the_tags_are_the_ones_of_the_remote(self):
        self.git("tag", "v0.1.0", self.first)        # a tag that was not pushed
        self.commit('version: "0.1.0"')
        self.check(stdout="v0.1.0 has no tag yet.\n")

    def test_the_version_is_the_one_of_the_named_commit_and_the_tags_of_the_named_remote(self):
        self.tag("v0.1.0", self.first)
        self.commit('version: "0.2.0"')
        self.check("--commit", self.first, stdout="v0.1.0 is the tag of this commit.\n")
        self.check("--remote", str(self.remote), stdout="v0.2.0 has no tag yet.\n")

    def push_main(self, commit):
        self.git("push", "-q", "--force", "origin", f"{commit}:refs/heads/main")

    def test_main_with_the_same_version_and_no_tag_is_refused(self):
        """Contracts 12.148 and 12.158."""
        self.push_main(self.first)
        self.commit('version: "0.1.0"')
        for remote in ("origin", str(self.remote)):
            with self.subTest(remote=remote):
                self.check("--remote", remote, code=1,
                           stderr=f"release_check.py: main ({self.first[:7]}) has v0.1.0 and no tag; "
                                  "tag that commit, then raise \"version\" in plugin.yaml\n")

    def test_the_commit_of_main_and_a_raised_version_pass(self):
        """Contract 12.148."""
        self.push_main(self.first)
        self.check(stdout="v0.1.0 has no tag yet.\n")
        self.commit('version: "0.2.0"')
        self.check(stdout="v0.2.0 has no tag yet.\n")       # main has another version
        self.tag("v0.1.0", self.first)
        self.check(stdout="v0.2.0 has no tag yet.\n")

    def test_a_commit_of_main_that_is_not_here(self):
        """Contract 12.148."""
        other = self.tmp / "other"
        self.git("init", "-q", str(other), cwd=self.tmp)
        self.git("commit", "-q", "--allow-empty", "-m", "elsewhere", cwd=other)
        self.git("push", "-q", str(self.remote), "HEAD:refs/heads/main", cwd=other)
        missing = self.git("rev-parse", "HEAD", cwd=other)
        for remote, shown in (("origin", "origin"),
                              (f"file://will:secret@{self.remote}", f"file://***@{self.remote}")):
            with self.subTest(remote=shown):
                self.check("--remote", remote, code=2,
                           stderr=f"release_check.py: the commit {missing[:7]} of main is not here; "
                                  f"run git fetch {shown} main\n")

    def test_a_remote_without_a_branch_main_passes(self):
        """Contract 12.148. `git ls-remote` also lists a branch whose name only ends in `refs/heads/main`."""
        self.git("push", "-q", "origin", f"{self.first}:refs/heads/other/refs/heads/main")
        self.commit('version: "0.1.0"')
        self.check(stdout="v0.1.0 has no tag yet.\n")

    def test_a_main_without_a_version_passes(self):
        """Contract 12.148."""
        without_line = self.commit("")
        self.git("rm", "-q", "plugin.yaml")
        self.git("commit", "-q", "-m", "gone")
        without_file = self.git("rev-parse", "HEAD")
        self.commit('version: "0.1.0"')
        for name, commit in (("no line", without_line), ("no file", without_file)):
            with self.subTest(name):
                self.push_main(commit)
                self.check(stdout="v0.1.0 has no tag yet.\n")

    def test_no_version_can_be_read(self):
        for line in ("", "version: 0.1.0", 'version: "0.1"'):
            with self.subTest(line):
                self.commit(line)
                self.check(code=2, stderr="release_check.py: plugin.yaml of HEAD has no line "
                                          "version: \"<number>.<number>.<number>\"\n")
        self.git("rm", "-q", "plugin.yaml")
        self.git("commit", "-q", "-m", "gone")
        self.check(code=2, stderr="release_check.py: plugin.yaml of HEAD cannot be read\n")

    def test_a_commit_that_is_not_there(self):
        for name in ("nothing", "--all"):
            with self.subTest(name):
                self.check(f"--commit={name}", code=2, stderr=f"release_check.py: the commit {name} cannot be read\n")

    def test_a_remote_that_gives_no_answer(self):
        self.check("--remote", "nowhere", code=2, stderr="release_check.py: the remote nowhere gives no answer\n")
        self.check("--remote=--exit-code", code=2,
                   stderr="release_check.py: the remote --exit-code gives no answer\n")

    def test_a_secret_in_the_address_of_the_remote_is_not_printed(self):
        self.check("--remote", "file://will:secret@/nowhere", code=2,
                   stderr="release_check.py: the remote file://***@/nowhere gives no answer\n")

    def test_a_git_that_cannot_run(self):
        self.env["ISSUE_FLOW_GIT_BIN"] = str(self.tmp / "no-git")
        r = subprocess.run([sys.executable, "-B", str(SCRIPT)], cwd=str(self.repo), env=self.env,
                           capture_output=True, text=True)
        self.assertEqual((r.returncode, r.stdout), (2, ""))
        self.assertRegex(r.stderr, r"\Arelease_check\.py: cannot run .*/no-git: .*\n\Z")

    def test_an_unknown_option(self):
        self.check("--tag", code=2, stderr="release_check.py: unrecognized arguments: --tag\n")


if __name__ == "__main__":
    unittest.main()
