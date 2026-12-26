"""Tests for skills/issue-flow-pm/scripts/preflight.py.

The script runs as the PM runs it: a subprocess with no stdin, against throwaway git
repositories with a local bare remote. Forge calls go to a fake `gh`
(tests/fixtures/preflight/gh) named by ISSUE_FLOW_GH_BIN. No test uses the network or
the real `gh` or `tea`.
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
import unittest.mock
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
SCRIPT = ROOT / "skills" / "issue-flow-pm" / "scripts" / "preflight.py"
LABELS_MD = ROOT / "skills" / "issue-flow-pm" / "references" / "labels.md"
FAKE_GH = ROOT / "tests" / "fixtures" / "preflight" / "gh"

spec = importlib.util.spec_from_file_location("preflight", SCRIPT)
preflight = importlib.util.module_from_spec(spec)
spec.loader.exec_module(preflight)


def git(repo, *args):
    result = subprocess.run(["git", "-C", str(repo), *args], capture_output=True, text=True)
    assert result.returncode == 0, f"git {args}: {result.stderr}"
    return result.stdout


class PreflightTest(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory(prefix="preflight-test-")
        self.addCleanup(self._tmp.cleanup)
        self.base = Path(self._tmp.name)
        self.project = self.make_project()

    def make_project(self, config=None):
        remote = self.base / "remote.git"
        subprocess.run(["git", "init", "--bare", "-q", "-b", "main", str(remote)], check=True)
        repo = self.base / "project"
        subprocess.run(["git", "init", "-q", "-b", "main", str(repo)], check=True)
        git(repo, "config", "user.email", "test@example.invalid")
        git(repo, "config", "user.name", "test")
        (repo / "README.md").write_text("test\n")
        git(repo, "add", ".")
        git(repo, "commit", "-q", "-m", "init")
        git(repo, "remote", "add", "origin", str(remote))
        git(repo, "push", "-q", "origin", "main")
        git(repo, "push", "-q", "origin", "main:refs/heads/dev")
        git(repo, "push", "-q", "origin", "main:refs/heads/epic/42-auth")
        # forge type gitea keeps gh from being invoked
        self.write_config(repo, config or {"version": 1, "forge": {"type": "gitea"}})
        return repo

    def write_config(self, repo, config, name=".issue-flow.json"):
        (Path(repo) / name).write_text(json.dumps(config))

    def run_script(self, *args, cwd=None, env=None, stdin=subprocess.DEVNULL):
        environment = dict(os.environ)
        for key in ("ISSUE_FLOW_PREFLIGHT", "ISSUE_FLOW_GH_BIN", "ISSUE_FLOW_TEA_BIN"):
            environment.pop(key, None)
        environment.update(env or {})
        return subprocess.run(
            [sys.executable, str(SCRIPT), *args],
            stdin=stdin, capture_output=True, text=True,
            cwd=str(cwd or self.project), env=environment, timeout=60,
        )

    def digest(self, *args, **kwargs):
        result = self.run_script(*args, **kwargs)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertNotIn("Traceback", result.stderr)
        return result.stdout

    # --- silence outside an issue-flow project -------------------------------
    def test_plain_repo_is_silent(self):
        plain = self.base / "plain"
        subprocess.run(["git", "init", "-q", "-b", "main", str(plain)], check=True)
        self.assertEqual(self.digest(cwd=plain), "")

    def test_not_a_git_repo_is_silent(self):
        not_repo = self.base / "notrepo"
        not_repo.mkdir()
        result = self.run_script(cwd=not_repo)
        self.assertEqual((result.returncode, result.stdout, result.stderr), (0, "", ""))

    def test_missing_project_dir_is_silent_no_traceback(self):
        result = self.run_script("--project", str(self.base / "nope"))
        self.assertEqual((result.returncode, result.stdout), (0, ""))
        self.assertNotIn("Traceback", result.stderr)

    def test_kill_switch(self):
        self.assertEqual(self.digest(env={"ISSUE_FLOW_PREFLIGHT": "off"}), "")

    # --- the digest ----------------------------------------------------------
    def test_digest_contents(self):
        out = self.digest()
        for expected in (
            "issue-flow preflight",
            "remote: origin (fetched",
            "epic/42-auth",
            "dev branch: present",
            "worktrees from an earlier session: none",
            "forge queries: skipped (forge is gitea",
        ):
            self.assertIn(expected, out)
        self.assertTrue(out.endswith("are still yours)\n"))

    def test_plain_text_no_stdin_needed(self):
        out = self.digest()  # stdin is /dev/null: the script never reads it
        self.assertTrue(out.startswith("issue-flow preflight (mechanical facts"))
        with self.assertRaises(json.JSONDecodeError):
            json.loads(out)
        self.assertNotIn("hookSpecificOutput", out)
        self.assertNotIn("additionalContext", out)
        # garbage on stdin is ignored, not parsed
        garbage = subprocess.run(
            [sys.executable, str(SCRIPT)], input="{not json", capture_output=True,
            text=True, cwd=str(self.project), timeout=60,
        )
        self.assertEqual(garbage.returncode, 0)
        self.assertEqual(garbage.stdout, out)

    def test_project_option_is_honoured(self):
        elsewhere = self.base / "elsewhere"
        elsewhere.mkdir()
        out = self.digest("--project", str(self.project), cwd=elsewhere)
        self.assertIn("remote: origin (fetched", out)
        self.assertEqual(self.digest(cwd=elsewhere), "")

    def test_project_option_relative(self):
        out = self.digest("--project", "project", cwd=self.base)
        self.assertIn("issue-flow preflight", out)

    def test_version_drift(self):
        current = preflight.PLUGIN_VERSION
        self.assertIn("no pluginVersion recorded in .issue-flow.hermes.json", self.digest())
        # the shared file's pluginVersion is not the port's
        self.write_config(self.project, {"forge": {"type": "gitea"}, "pluginVersion": current})
        self.assertIn("no pluginVersion recorded", self.digest())
        hermes = ".issue-flow.hermes.json"
        self.write_config(self.project, {"pluginVersion": current}, hermes)
        self.assertIn(f"plugin version: {current} (matches the last run)", self.digest())
        self.write_config(self.project, {"pluginVersion": "0.0.1"}, hermes)
        self.assertIn(f"plugin version: {current}, project last ran 0.0.1", self.digest())

    def test_script_writes_no_files(self):
        self.write_config(self.project, {"pluginVersion": "0.0.1"}, ".issue-flow.hermes.json")
        before = {p: p.read_bytes() for p in self.project.glob(".issue-flow*.json")}
        self.digest()
        self.assertEqual(before, {p: p.read_bytes() for p in self.project.glob(".issue-flow*.json")})

    def test_spec_branch_model(self):
        specs = self.project / "docs" / "specs"
        specs.mkdir(parents=True)
        (specs / "spec.md").write_text("---\nbranch_model: dev-and-live\n---\n# Spec\n")
        self.assertIn("spec branch_model: dev-and-live", self.digest())

    def test_leftover_worktree_reported(self):
        tree = self.base / "leftover"
        git(self.project, "worktree", "add", "-q", "-b", "issue/7-fix", str(tree))
        out = self.digest()
        self.assertIn("issue/7-fix", out)
        self.assertIn("check each issue's status before removing", out)
        self.assertNotIn("leftover worktrees", out)

    def test_dot_worktrees_path_is_used(self):
        tree = self.project / ".worktrees" / "issue-9"
        git(self.project, "worktree", "add", "-q", "-b", "issue/9-thing", str(tree))
        out = self.digest()
        self.assertIn(f"{tree.resolve()} (issue/9-thing)", out)
        self.assertNotIn(".claude/worktrees", out)
        self.assertNotIn(".claude/worktrees", SCRIPT.read_text())

    def test_no_claude_code_specifics_left(self):
        text = SCRIPT.read_text()
        for needle in ("CLAUDE_PLUGIN_ROOT", "hookSpecificOutput", "additionalContext", "sys.stdin"):
            self.assertNotIn(needle, text)

    # --- a project of another machine (contract 12.51) -----------------------
    def test_a_project_of_another_machine_gets_one_line_and_no_call(self):
        self.github_project()
        env, log = self.fake_gh({"label list": [], "pr list": [], "issue list": []})
        bin_dir, git_log = self.base / "bin", self.base / "git.log"
        bin_dir.mkdir()
        (bin_dir / "git").write_text(f'#!/bin/sh\necho "$*" >> "{git_log}"\nexec "{shutil.which("git")}" "$@"\n')
        (bin_dir / "git").chmod(0o755)
        env["PATH"] = f"{bin_dir}:{os.environ['PATH']}"
        local = ".issue-flow.hermes.local.json"
        self.write_config(self.project, {"owner": "thebeast"}, local)
        line = ("issue-flow preflight: this project runs on machine 'thebeast'. "
                "Do no work here: no label, no comment, no card.\n")
        self.assertEqual(self.digest(env=env), line)
        self.assertEqual(git_log.read_text(), "rev-parse --show-toplevel\n")
        self.assertFalse(log.exists())

        (self.project / ".issue-flow.json").rename(self.base / "config.json")
        self.assertEqual(self.digest(env=env), line, "a clone without a run configuration")
        (self.base / "config.json").rename(self.project / ".issue-flow.json")

        (self.project / local).unlink()
        before = self.digest(env=env)
        self.assertTrue(before.startswith("issue-flow preflight (mechanical facts"))
        self.assertIn("fetch origin --prune --quiet\n", git_log.read_text())
        self.assertTrue(log.exists())
        for text in ('{"owner": "local"}', '{"board": "if-x"}', '{"owner": null}', "[]", "{broken"):
            with self.subTest(local=text):
                (self.project / local).write_text(text)
                self.assertEqual(self.digest(env=env), before)

    # --- failure paths -------------------------------------------------------
    def test_no_remote(self):
        git(self.project, "remote", "remove", "origin")
        self.assertIn("- remote: none detected (no fetch run)", self.digest())

    def test_fetch_failure_still_digests(self):
        git(self.project, "remote", "set-url", "origin", str(self.base / "gone.git"))
        self.assertIn("fetch FAILED — refs may be stale", self.digest())

    def test_default_branch_falls_back_to_ls_remote(self):
        # make_project uses `git remote add`, so there is no refs/remotes/origin/HEAD.
        result = subprocess.run(["git", "-C", str(self.project), "symbolic-ref",
                                 "refs/remotes/origin/HEAD"], capture_output=True)
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("- default branch: main; dev branch: present", self.digest())

    def test_default_branch_prefers_origin_head_over_the_fallback(self):
        git(self.project, "remote", "set-head", "origin", "dev")  # differs from the remote's HEAD
        self.assertIn("- default branch: dev;", self.digest())

    def test_default_branch_from_ls_remote_with_a_slashed_name(self):
        subprocess.run(["git", "-C", str(self.base / "remote.git"), "symbolic-ref", "HEAD",
                        "refs/heads/epic/42-auth"], check=True)
        self.assertIn("- default branch: epic/42-auth;", self.digest())

    def test_failing_fallback_prints_unknown_and_exits_0(self):
        # An unreachable remote: fetch and ls-remote both fail, the digest still prints.
        git(self.project, "remote", "set-url", "origin", str(self.base / "gone.git"))
        out = self.digest()
        self.assertIn("fetch FAILED", out)
        self.assertIn("- default branch: unknown; dev branch:", out)

    def test_malformed_config_keeps_git_digest(self):
        (self.project / ".issue-flow.json").write_text("{broken json")
        self.assertIn("issue-flow preflight", self.digest())

    # --- forge (fake gh) -----------------------------------------------------
    def fake_gh(self, state):
        path = self.base / "gh-state.json"
        path.write_text(json.dumps(state))
        return {"ISSUE_FLOW_GH_BIN": str(FAKE_GH), "FAKE_GH_STATE": str(path)}, Path(str(path) + ".log")

    def github_project(self):
        self.write_config(self.project, {"version": 1, "forge": {"type": "github"}})

    def test_github_digest_via_fake_gh(self):
        self.github_project()
        env, log = self.fake_gh({
            "label list": [{"name": n} for n in preflight.STANDARD_LABELS if n != "type:epic"],
            "pr list": [{"number": 3, "title": "t", "isDraft": True,
                         "headRefName": "issue/3", "baseRefName": "dev"}],
            "issue list": [{"number": 5, "title": "x", "labels": [{"name": "status:awaiting-review"}]},
                           {"number": 6, "title": "y", "labels": [{"name": "bug"}]}],
        })
        out = self.digest(env=env)
        self.assertIn("- missing standard labels: type:epic\n", out)
        self.assertIn("- open PRs: #3 (draft) issue/3 → dev\n", out)
        self.assertIn("- parked/status issues: #5 [status:awaiting-review]\n", out)
        calls = [json.loads(line) for line in log.read_text().splitlines()]
        self.assertEqual(len(calls), 3)
        self.assertTrue(all(os.path.samefile(c["cwd"], self.project) for c in calls))

    def test_gh_runs_in_project_dir(self):
        self.github_project()
        env, log = self.fake_gh({"label list": [], "pr list": [], "issue list": []})
        elsewhere = self.base / "elsewhere"
        elsewhere.mkdir()
        out = self.digest("--project", str(self.project), cwd=elsewhere, env=env)
        self.assertIn("- open PRs: none", out)
        calls = [json.loads(line) for line in log.read_text().splitlines()]
        self.assertTrue(calls and all(os.path.samefile(c["cwd"], self.project) for c in calls))

    def test_gh_failure_is_skipped_with_note(self):
        self.github_project()
        env, _ = self.fake_gh({"fail": True})
        self.assertIn("- forge queries: skipped (gh missing, unauthenticated, or slow", self.digest(env=env))

    def test_gh_missing_is_skipped_with_note(self):
        self.github_project()
        out = self.digest(env={"ISSUE_FLOW_GH_BIN": str(self.base / "no-such-gh")})
        self.assertIn("- forge queries: skipped (gh missing", out)

    def test_env_bin_names(self):
        self.assertEqual(preflight.gh_bin(), os.environ.get("ISSUE_FLOW_GH_BIN") or "gh")
        with unittest.mock.patch.dict(os.environ, {"ISSUE_FLOW_GH_BIN": "/x/gh", "ISSUE_FLOW_TEA_BIN": "/x/tea"}):
            self.assertEqual((preflight.gh_bin(), preflight.tea_bin()), ("/x/gh", "/x/tea"))
        with unittest.mock.patch.dict(os.environ, {"ISSUE_FLOW_GH_BIN": "", "ISSUE_FLOW_TEA_BIN": ""}):
            self.assertEqual((preflight.gh_bin(), preflight.tea_bin()), ("gh", "tea"))


class VersionTest(unittest.TestCase):
    def test_the_script_version_is_the_pm_skill_version(self):
        skill = (ROOT / "skills" / "issue-flow-pm" / "SKILL.md").read_text(encoding="utf-8")
        found = re.search(r"^version: (\S+)$", skill, re.M)
        self.assertIsNotNone(found)
        self.assertEqual(found.group(1), preflight.PLUGIN_VERSION)


class LabelsTest(unittest.TestCase):
    def test_standard_labels_match_labels_md(self):
        documented = re.findall(r'^gh label create "([^"]+)"', LABELS_MD.read_text(), re.MULTILINE)
        self.assertTrue(documented, "could not parse the bootstrap labels out of labels.md")
        self.assertEqual(set(documented), set(preflight.STANDARD_LABELS))

    def test_parked_labels_are_standard(self):
        for parked in preflight.PARKED_LABELS:
            self.assertIn(parked, preflight.STANDARD_LABELS)


if __name__ == "__main__":
    unittest.main()
