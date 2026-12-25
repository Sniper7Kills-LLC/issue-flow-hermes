"""Tests for skills/issue-flow-pm/scripts/cards.py.

Real temporary git repositories with a local bare `origin`; a fake `gh` and a fake `hermes`
(tests/fixtures) keep their state in JSON files and log every call. No test uses the
network, the real forge CLIs, `hermes`, or a real Kanban board.
"""

import importlib.util
import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
SCRIPT = ROOT / "skills" / "issue-flow-pm" / "scripts" / "cards.py"
FAKE_GH = ROOT / "tests" / "fixtures" / "forge" / "gh"
FAKE_HERMES = ROOT / "tests" / "fixtures" / "cards" / "hermes"
BOARD = "testboard"
BRANCH = "issue/19-demo"


def git(cwd, *args, check=True):
    return subprocess.run(["git", "-C", str(cwd), *args], check=check,
                          capture_output=True, text=True).stdout.strip()


def load_cards():
    spec = importlib.util.spec_from_file_location("cards_under_test", SCRIPT)
    module = importlib.util.module_from_spec(spec)
    keep, sys.dont_write_bytecode = sys.dont_write_bytecode, True   # no __pycache__ next to the source
    try:
        spec.loader.exec_module(module)
    finally:
        sys.dont_write_bytecode = keep
    return module


class CardsTest(unittest.TestCase):
    def setUp(self):
        self.work = Path(tempfile.mkdtemp(prefix="cards-test-"))
        self.addCleanup(shutil.rmtree, self.work)
        self.bare = self.work / "origin.git"
        subprocess.run(["git", "init", "-q", "--bare", "-b", "main", str(self.bare)], check=True)
        self.project = self.work / "project"
        subprocess.run(["git", "clone", "-q", str(self.bare), str(self.project)],
                       check=True, capture_output=True)
        git(self.project, "config", "user.email", "test@example.invalid")
        git(self.project, "config", "user.name", "Test")
        (self.project / ".gitignore").write_text(".worktrees/\n")
        (self.project / "a.txt").write_text("a\n")
        git(self.project, "add", "-A")
        git(self.project, "commit", "-q", "-m", "init")
        git(self.project, "push", "-q", "origin", "HEAD:main")
        git(self.project, "fetch", "-q", "origin")
        self.project = self.project.resolve()
        (self.project / ".issue-flow.json").write_text('{"forge": {"type": "github"}}')
        self.write_settings(modelLight=None, modelStandard="m-std", modelStrong="m-strong")
        self.brief = self.work / "brief.md"
        self.brief.write_text("do the work\n")
        self.gh_state = self.work / "gh.json"
        self.gh_log = self.work / "gh.log"
        self.hermes_state = self.work / "hermes.json"
        self.hermes_log = self.work / "hermes.log"
        self.set_gh(labels=["status:ready"], comments=[])
        self.set_hermes(cards={}, keys={})
        self.env = dict(os.environ, FAKE_STATE=str(self.gh_state), FAKE_LOG=str(self.gh_log),
                        FAKE_HERMES_STATE=str(self.hermes_state),
                        FAKE_HERMES_LOG=str(self.hermes_log),
                        ISSUE_FLOW_GH_BIN=str(FAKE_GH), ISSUE_FLOW_HERMES_BIN=str(FAKE_HERMES))
        self.env.pop("ISSUE_FLOW_BOARD", None)

    # state helpers
    def write_settings(self, **keys):
        data = {"pluginVersion": "0", **{k: v for k, v in keys.items() if v}}
        (self.project / ".issue-flow.hermes.json").write_text(json.dumps(data))

    def set_gh(self, **state):
        self.gh_state.write_text(json.dumps(state))

    def gh(self):
        return json.loads(self.gh_state.read_text())

    def set_hermes(self, **state):
        self.hermes_state.write_text(json.dumps(state))

    def hermes(self):
        return json.loads(self.hermes_state.read_text())

    def add_card(self, cid="t_review01", status="review", **task):
        state = self.hermes()
        state["cards"][cid] = {"task": {"id": cid, "status": status, "branch_name": BRANCH,
                                        "workspace_path": str(self.project / ".worktrees"
                                                              / "worker_19"),
                                        "model_override": None, **task},
                               "comments": [], "runs": []}
        self.set_hermes(**state)
        return cid

    def hermes_calls(self):
        if not self.hermes_log.exists():
            return []
        return [json.loads(x)["argv"][3:] for x in self.hermes_log.read_text().splitlines()]

    def hermes_writes(self):
        return [c for c in self.hermes_calls() if c[0] not in ("show", "list")]

    def gh_calls(self):
        if not self.gh_log.exists():
            return []
        return [json.loads(x)["argv"] for x in self.gh_log.read_text().splitlines()]

    def gh_writes(self):
        return [c for c in self.gh_calls() if c[:2] in (["issue", "edit"], ["issue", "comment"])]

    def cli(self, *args, board=BOARD, env=None):
        full = [sys.executable, str(SCRIPT), "--project", str(self.project)]
        if board:
            full += ["--board", board]
        return subprocess.run(full + list(args), capture_output=True, text=True,
                              env=env or self.env)

    def ok(self, *args, **kw):
        result = self.cli(*args, **kw)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(len(result.stdout.splitlines()), 1)
        return json.loads(result.stdout)

    def launch(self, *extra):
        return self.cli("launch", "--issue", "19", "--slug", "demo", "--base", "origin/main",
                        "--brief-file", str(self.brief), *extra)


class LaunchTest(CardsTest):
    def test_happy_path(self):
        out = self.ok("launch", "--issue", "19", "--slug", "demo", "--base", "origin/main",
                      "--brief-file", str(self.brief), "--tier", "standard")
        tree = self.project / ".worktrees" / "worker_19"
        self.assertEqual(out, {"card": "t_00000001", "issue": 19, "branch": BRANCH,
                               "worktree": str(tree), "baseSha": git(self.project, "rev-parse",
                                                                      "origin/main"),
                               "model": "m-std"})
        self.assertEqual(git(tree, "branch", "--show-current"), BRANCH)
        self.assertEqual(self.hermes_writes(), [[
            "create", "#19 demo", "--assignee", "if-worker", "--workspace", f"worktree:{tree}",
            "--branch", BRANCH, "--body-file", str(self.brief), "--skill", "issue-flow-worker",
            "--idempotency-key", "if-issue:19", "--model", "m-std", "--json"]])
        self.assertEqual(self.gh()["labels"], ["status:in-progress"])
        self.assertEqual([c["body"] for c in self.gh()["comments"]],
                         ["worker launched: t_00000001"])

    def test_refuses_a_finished_card_of_the_same_issue(self):
        first = self.ok("launch", "--issue", "19", "--slug", "demo", "--base", "origin/main",
                        "--brief-file", str(self.brief))
        state = self.hermes()
        state["cards"][first["card"]]["task"]["status"] = "done"
        self.set_hermes(**state)
        self.gh_log.unlink()
        result = self.launch()
        self.assertEqual(result.returncode, 1)
        self.assertIn("archive it", result.stderr)
        self.assertEqual(self.gh_writes(), [])

    def test_title_and_max_runtime(self):
        self.ok("launch", "--issue", "19", "--slug", "demo", "--base", "origin/main",
                "--brief-file", str(self.brief), "--title", "T", "--max-runtime", "2h")
        argv = self.hermes_calls()[0]
        self.assertEqual(argv[1], "T")
        self.assertEqual(argv[-3:], ["--max-runtime", "2h", "--json"])

    def test_run_twice_makes_one_card_one_comment_no_error(self):
        first = self.ok("launch", "--issue", "19", "--slug", "demo", "--base", "origin/main",
                        "--brief-file", str(self.brief))
        second = self.ok("launch", "--issue", "19", "--slug", "demo", "--base", "origin/main",
                         "--brief-file", str(self.brief))
        self.assertEqual(first, second)
        self.assertEqual(len(self.hermes()["cards"]), 1)
        self.assertEqual(len(self.gh()["comments"]), 1)
        self.assertEqual(len(self.gh_writes()), 2)  # one label edit and one comment, all told

    def test_refuses_a_brief_over_8192_characters_and_writes_nothing(self):
        self.brief.write_text("x" * 8193)
        result = self.launch()
        self.assertEqual(result.returncode, 1)
        self.assertTrue(result.stderr.startswith("cards.py: brief"), result.stderr)
        self.assertEqual(result.stdout, "")
        self.assertEqual(self.hermes_calls(), [])
        self.assertEqual(self.gh_calls(), [])
        self.assertFalse((self.project / ".worktrees" / "worker_19").exists())
        self.brief.write_text("x" * 8192)
        self.assertEqual(self.launch().returncode, 0)

    def test_light_tier_without_a_key_adds_no_model_flag(self):
        out = self.ok("launch", "--issue", "19", "--slug", "demo", "--base", "origin/main",
                      "--brief-file", str(self.brief), "--tier", "light")
        self.assertIsNone(out["model"])
        self.assertNotIn("--model", self.hermes_calls()[0])

    def test_missing_settings_file_adds_no_model_flag(self):
        (self.project / ".issue-flow.hermes.json").unlink()
        self.ok("launch", "--issue", "19", "--slug", "demo", "--base", "origin/main",
                "--brief-file", str(self.brief), "--tier", "standard")
        self.assertNotIn("--model", self.hermes_calls()[0])

    def test_light_tier_maps_to_model_light(self):
        self.write_settings(modelLight="m-light")
        self.ok("launch", "--issue", "19", "--slug", "demo", "--base", "origin/main",
                "--brief-file", str(self.brief), "--tier", "light")
        argv = self.hermes_calls()[0]
        self.assertEqual(argv[argv.index("--model") + 1], "m-light")

    def test_strong_tier_without_a_key_is_an_error(self):
        self.write_settings(modelStandard="m-std")
        result = self.launch("--tier", "strong")
        self.assertEqual(result.returncode, 1)
        self.assertIn("modelStrong", result.stderr)
        self.assertEqual(self.hermes_calls(), [])

    def test_model_flag_wins(self):
        out = self.ok("launch", "--issue", "19", "--slug", "demo", "--base", "origin/main",
                      "--brief-file", str(self.brief), "--model", "custom")
        self.assertEqual(out["model"], "custom")

    def test_reuses_a_worktree_already_on_the_branch(self):
        subprocess.run([sys.executable, str(SCRIPT.parent / "worktree.py"), "create", "--project",
                        str(self.project), "--task", "worker_19", "--branch", BRANCH,
                        "--base", "origin/main"], check=True, capture_output=True)
        self.ok("launch", "--issue", "19", "--slug", "demo", "--base", "origin/main",
                "--brief-file", str(self.brief))
        self.assertEqual(len(self.hermes()["cards"]), 1)


class BoardTest(CardsTest):
    def verdict(self, **kw):
        self.add_card("t_done", status="done")
        return self.cli("check-verdict", "--issue", "19", "--card", "t_done", **kw)

    def board_used(self):
        return json.loads(self.hermes_log.read_text().splitlines()[0])["argv"][2]

    def test_flag_beats_environment_beats_local_file(self):
        (self.project / ".issue-flow.hermes.local.json").write_text('{"board": "from-file"}')
        env = dict(self.env, ISSUE_FLOW_BOARD="from-env")
        self.assertEqual(self.verdict(board="from-flag", env=env).returncode, 0)
        self.assertEqual(self.board_used(), "from-flag")
        self.hermes_log.unlink()
        self.assertEqual(self.verdict(board=None, env=env).returncode, 0)
        self.assertEqual(self.board_used(), "from-env")
        self.hermes_log.unlink()
        self.assertEqual(self.verdict(board=None).returncode, 0)
        self.assertEqual(self.board_used(), "from-file")

    def test_no_board_is_an_error(self):
        result = self.verdict(board=None)
        self.assertEqual(result.returncode, 1)
        self.assertTrue(result.stderr.startswith("cards.py: board"), result.stderr)
        self.assertEqual(result.stdout, "")
        self.assertEqual(self.hermes_calls(), [])


class CheckTest(CardsTest):
    def head(self):
        return git(self.project, "rev-parse", "origin/main")

    def check(self, sha=None, *extra):
        return self.cli("check", "--issue", "19", "--head-sha", sha or self.head(),
                        "--brief-file", str(self.brief), *extra)

    def test_creates_a_detached_worktree_and_a_dir_card(self):
        sha = self.head()
        out = json.loads(self.check(sha, "--tier", "standard").stdout)
        tree = self.project / ".worktrees" / "check_19"
        self.assertEqual(out, {"card": "t_00000001", "issue": 19, "worktree": str(tree),
                               "headSha": sha, "model": "m-std"})
        self.assertEqual(git(tree, "rev-parse", "HEAD"), sha)
        self.assertEqual(self.hermes_calls(), [[
            "create", f"check #19 @{sha[:7]}", "--assignee", "if-checker", "--workspace",
            f"dir:{tree}", "--body-file", str(self.brief), "--skill", "issue-flow-checker",
            "--idempotency-key", f"if-check:19:{sha}", "--model", "m-std", "--json"]])
        self.assertEqual(self.gh_calls(), [])

    def test_refuses_tier_light(self):
        result = self.check(None, "--tier", "light")
        self.assertEqual(result.returncode, 1)
        self.assertTrue(result.stderr.startswith("cards.py: tier"), result.stderr)
        self.assertEqual(self.hermes_calls(), [])
        self.assertFalse((self.project / ".worktrees" / "check_19").exists())

    def test_refuses_a_long_brief(self):
        self.brief.write_text("y" * 8193)
        self.assertEqual(self.check().returncode, 1)
        self.assertEqual(self.hermes_calls(), [])

    # contract 12.19: the same check on the model of another vendor
    def second_settings(self, **second):
        self.write_settings(modelStandard="m-std", secondCheck=second)

    def test_second_check_runs_beside_the_first_with_its_own_tree_key_and_provider(self):
        self.second_settings(model="g-model", provider="g-vendor")
        sha = self.head()
        self.assertEqual(self.check(sha, "--tier", "standard").returncode, 0)
        out = json.loads(self.check(sha, "--second").stdout)
        tree = self.project / ".worktrees" / "check2_19"
        self.assertEqual(out, {"card": "t_00000002", "issue": 19, "worktree": str(tree),
                               "headSha": sha, "model": "g-model", "provider": "g-vendor",
                               "second": True})
        self.assertEqual(git(tree, "rev-parse", "HEAD"), sha)
        self.assertTrue((self.project / ".worktrees" / "check_19").exists())
        self.assertEqual(self.hermes_calls()[-1], [
            "create", f"check2 #19 @{sha[:7]}", "--assignee", "if-checker", "--workspace",
            f"dir:{tree}", "--body-file", str(self.brief), "--skill", "issue-flow-checker",
            "--idempotency-key", f"if-check2:19:{sha}", "--model", "g-model",
            "--provider", "g-vendor", "--json"])

    def test_second_check_needs_the_setting(self):
        for second in (None, {"model": "g-model"}, {"provider": "g-vendor"}, "g-model"):
            self.write_settings(modelStandard="m-std", secondCheck=second)
            result = self.check(None, "--second")
            self.assertEqual(result.returncode, 1, second)
            self.assertEqual(result.stderr.strip(), "cards.py: --second: --second needs secondCheck "
                             "with model and provider in .issue-flow.hermes.json")
        self.assertEqual(self.hermes_calls(), [])
        self.assertFalse((self.project / ".worktrees" / "check2_19").exists())

    def test_second_check_refuses_a_tier_or_a_model(self):
        self.second_settings(model="g-model", provider="g-vendor")
        result = self.check(None, "--second", "--tier", "standard")
        self.assertEqual(result.returncode, 1)
        self.assertEqual(result.stderr.strip(),
                         "cards.py: second: give --second without --tier and --model")
        self.assertEqual(self.check(None, "--second", "--model", "x").returncode, 1)
        self.assertEqual(self.hermes_calls(), [])

    def test_second_verdict_removes_only_the_second_tree(self):
        self.second_settings(model="g-model", provider="g-vendor")
        sha = self.head()
        self.assertEqual(self.check(sha).returncode, 0)
        card = json.loads(self.check(sha, "--second").stdout)["card"]
        state = self.hermes()
        state["cards"][card]["task"]["status"] = "done"
        state["cards"][card]["runs"] = [{"outcome": "completed", "summary": "ok",
                                         "metadata": {"verdict": "pass"}}]
        self.set_hermes(**state)
        out = self.ok("check-verdict", "--issue", "19", "--card", card, "--second")
        self.assertEqual(out, {"card": card, "issue": 19, "verdict": {"verdict": "pass"},
                               "summary": "ok"})
        self.assertFalse((self.project / ".worktrees" / "check2_19").exists())
        self.assertTrue((self.project / ".worktrees" / "check_19").exists())

    def test_replaces_an_existing_check_worktree(self):
        first = self.head()
        self.assertEqual(self.check(first).returncode, 0)
        (self.project / ".worktrees" / "check_19" / "scratch.txt").write_text("leftover")
        git(self.project, "checkout", "-q", "-b", "other")
        (self.project / "b.txt").write_text("b\n")
        git(self.project, "add", "b.txt")
        git(self.project, "commit", "-q", "-m", "second")
        second = git(self.project, "rev-parse", "HEAD")
        result = self.check(second)
        self.assertEqual(result.returncode, 0, result.stderr)
        tree = self.project / ".worktrees" / "check_19"
        self.assertEqual(git(tree, "rev-parse", "HEAD"), second)
        self.assertFalse((tree / "scratch.txt").exists())
        self.assertEqual(len(self.hermes()["cards"]), 2)


class DesignLaunchTest(CardsTest):
    # contract 12.19: a worker for visual design work on the model of another vendor
    def test_design_worker_takes_model_and_provider_from_the_setting(self):
        self.write_settings(modelStandard="m-std",
                            designWorker={"model": "g-design", "provider": "g-vendor"})
        out = json.loads(self.launch("--design").stdout)
        tree = self.project / ".worktrees" / "worker_19"
        self.assertEqual(out, {"card": "t_00000001", "issue": 19, "branch": BRANCH,
                               "worktree": str(tree),
                               "baseSha": git(self.project, "rev-parse", "origin/main"),
                               "model": "g-design", "provider": "g-vendor"})
        self.assertEqual(self.hermes_writes(), [[
            "create", "#19 demo", "--assignee", "if-worker", "--workspace", f"worktree:{tree}",
            "--branch", BRANCH, "--body-file", str(self.brief), "--skill", "issue-flow-worker",
            "--idempotency-key", "if-issue:19", "--model", "g-design", "--provider", "g-vendor",
            "--json"]])

    def test_design_needs_the_setting_and_no_tier(self):
        result = self.launch("--design")
        self.assertEqual(result.returncode, 1)
        self.assertEqual(result.stderr.strip(), "cards.py: --design: --design needs designWorker "
                         "with model and provider in .issue-flow.hermes.json")
        self.write_settings(designWorker={"model": "g-design", "provider": "g-vendor"})
        result = self.launch("--design", "--tier", "standard")
        self.assertEqual(result.returncode, 1)
        self.assertEqual(result.stderr.strip(),
                         "cards.py: design: give --design without --tier and --model")
        self.assertEqual(self.hermes_writes(), [])


class VerdictTest(CardsTest):
    def test_not_done_exits_2_and_changes_nothing(self):
        subprocess.run([sys.executable, str(SCRIPT), "--project", str(self.project), "--board",
                        BOARD, "check", "--issue", "19", "--head-sha",
                        git(self.project, "rev-parse", "origin/main"), "--brief-file",
                        str(self.brief)], env=self.env, check=True, capture_output=True)
        card = next(iter(self.hermes()["cards"]))
        result = self.cli("check-verdict", "--issue", "19", "--card", card)
        self.assertEqual(result.returncode, 2)
        self.assertTrue(result.stderr.startswith("cards.py: "))
        self.assertEqual(result.stdout, "")
        self.assertTrue((self.project / ".worktrees" / "check_19").exists())

    def test_done_returns_the_last_runs_metadata_and_removes_the_worktree(self):
        subprocess.run([sys.executable, str(SCRIPT), "--project", str(self.project), "--board",
                        BOARD, "check", "--issue", "19", "--head-sha",
                        git(self.project, "rev-parse", "origin/main"), "--brief-file",
                        str(self.brief)], env=self.env, check=True, capture_output=True)
        card = next(iter(self.hermes()["cards"]))
        state = self.hermes()
        state["cards"][card]["task"]["status"] = "done"
        state["cards"][card]["runs"] = [
            {"outcome": "crashed", "summary": "old", "metadata": {"verdict": "stale"}},
            {"outcome": "completed", "summary": "all criteria met",
             "metadata": {"verdict": "pass", "criteria": [1, 2]}}]
        self.set_hermes(**state)
        out = self.ok("check-verdict", "--issue", "19", "--card", card)
        self.assertEqual(out, {"card": card, "issue": 19,
                               "verdict": {"verdict": "pass", "criteria": [1, 2]},
                               "summary": "all criteria met"})
        self.assertFalse((self.project / ".worktrees" / "check_19").exists())
        self.assertNotIn("check_19", git(self.project, "worktree", "list"))


class ReworkTest(CardsTest):
    def setUp(self):
        super().setUp()
        self.findings = self.work / "findings.md"
        self.findings.write_text("1. fix the thing\n")

    def rework(self, card):
        return self.cli("rework", "--issue", "19", "--card", card, "--findings-file",
                        str(self.findings))

    def test_requeues_a_card_in_review(self):
        card = self.add_card()
        out = self.ok("rework", "--issue", "19", "--card", card, "--findings-file",
                      str(self.findings))
        self.assertEqual(out, {"card": card, "issue": 19, "requeued": True})
        self.assertEqual(self.hermes_writes(), [
            ["comment", card, "1. fix the thing"],
            ["reopen-review", card, "--reason", "rework round"]])
        self.assertEqual(self.gh_calls(), [])

    def test_exits_2_unless_review(self):
        card = self.add_card(status="running")
        result = self.rework(card)
        self.assertEqual(result.returncode, 2)
        self.assertEqual(self.hermes_writes(), [])

    def test_refuses_long_findings(self):
        card = self.add_card()
        self.findings.write_text("z" * 2049)
        result = self.rework(card)
        self.assertEqual(result.returncode, 1)
        self.assertEqual(self.hermes_writes(), [])
        self.findings.write_text("z" * 2048)
        self.assertEqual(self.rework(card).returncode, 0)

    def test_findings_starting_with_a_dash_are_not_a_flag(self):
        card = self.add_card()
        self.findings.write_text("- first finding\n")
        self.assertEqual(self.rework(card).returncode, 0)
        self.assertEqual(self.hermes()["cards"][card]["comments"][0]["body"].strip(),
                         "- first finding")


class CheckpointTest(CardsTest):
    def checkpoint(self, card, text="finish the tests"):
        return self.cli("checkpoint", "--issue", "19", "--card", card, "--remaining", text)

    def test_numbers_k_from_existing_issue_comments(self):
        card = self.add_card()
        self.set_gh(labels=[], comments=[
            {"author": "bot", "body": "checkpoint 1: a, replacement spawned",
             "createdAt": "2026-01-01T00:00:00Z"},
            {"author": "bot", "body": "unrelated checkpoint note",
             "createdAt": "2026-01-01T00:00:01Z"},
            {"author": "bot", "body": "checkpoint 2: b, replacement spawned",
             "createdAt": "2026-01-01T00:00:02Z"}])
        out = self.ok("checkpoint", "--issue", "19", "--card", card, "--remaining",
                      "finish the tests")
        self.assertEqual(out, {"card": card, "issue": 19, "k": 3})
        self.assertEqual(self.gh()["comments"][-1]["body"],
                         "checkpoint 3: finish the tests, replacement spawned")
        self.assertEqual(self.hermes_writes(), [
            ["comment", card, "checkpoint 3: continue from the pushed branch. "
                              "Remaining: finish the tests"],
            ["reopen-review", card, "--reason", "checkpoint 3"]])
        self.assertEqual(self.gh_writes(), [["issue", "comment", "19", "--body-file",
                                             self.gh_writes()[0][4]]])

    def test_first_checkpoint_is_1(self):
        card = self.add_card()
        self.assertEqual(self.ok("checkpoint", "--issue", "19", "--card", card,
                                 "--remaining", "x")["k"], 1)

    def test_rejects_a_newline(self):
        card = self.add_card()
        result = self.checkpoint(card, "line one\nline two")
        self.assertEqual(result.returncode, 1)
        self.assertEqual(self.hermes_writes(), [])
        self.assertEqual(self.gh_writes(), [])

    def test_exits_2_unless_review(self):
        card = self.add_card(status="blocked")
        self.assertEqual(self.checkpoint(card).returncode, 2)
        self.assertEqual(self.gh_writes(), [])

    def test_rerun_after_a_partial_failure_reuses_k(self):
        card = self.add_card()
        self.set_gh(labels=[], comments=[
            {"author": "bot", "body": "checkpoint 1: x, replacement spawned",
             "createdAt": "2026-01-01T00:00:00Z"}])
        out = self.ok("checkpoint", "--issue", "19", "--card", card, "--remaining", "x")
        self.assertEqual(out["k"], 1)
        self.assertEqual(len(self.gh()["comments"]), 1)


class EscalateTest(CardsTest):
    def escalate(self, card, *extra):
        return self.cli("escalate", "--issue", "19", "--card", card, "--reason", "too hard",
                        *extra)

    def test_exits_3_when_already_escalated_either_form(self):
        for body in ("escalated: earlier reason", "escalated to Opus: earlier reason"):
            with self.subTest(body=body):
                if self.hermes_log.exists():
                    self.hermes_log.unlink()
                if self.gh_log.exists():
                    self.gh_log.unlink()
                card = self.add_card()
                self.set_gh(labels=[], comments=[{"author": "pm", "body": body,
                                                  "createdAt": "2026-01-01T00:00:00Z"}])
                result = self.escalate(card)
                self.assertEqual(result.returncode, 3)
                self.assertTrue(result.stderr.startswith("cards.py: "))
                self.assertEqual(result.stdout, "")
                self.assertEqual(self.gh_writes(), [])
                self.assertEqual(self.hermes_writes(), [])

    def test_rerun_after_a_partial_failure_resumes(self):
        card = self.add_card(status="review")
        self.set_gh(labels=[], comments=[{"author": "pm", "body": "escalated: too hard",
                                          "createdAt": "2026-01-01T00:00:00Z"}])
        self.ok("escalate", "--issue", "19", "--card", card, "--reason", "too hard")
        self.assertEqual(self.gh_writes(), [])
        self.assertEqual([c[0] for c in self.hermes_writes()],
                         ["set-model", "comment", "reopen-review"])
        # The strong attempt came back to review: the same call is now a second escalation.
        state = self.hermes()
        state["cards"][card]["task"]["status"] = "review"
        self.set_hermes(**state)
        self.assertEqual(self.escalate(card).returncode, 3)

    def test_from_review_uses_reopen_review(self):
        card = self.add_card(status="review")
        out = self.ok("escalate", "--issue", "19", "--card", card, "--reason", "too hard")
        self.assertEqual(out, {"card": card, "issue": 19, "model": "m-strong", "requeued": True})
        self.assertEqual(self.hermes_writes(), [
            ["set-model", card, "m-strong"],
            ["comment", card, "escalation: too hard"],
            ["reopen-review", card, "--reason", "escalated"]])
        self.assertEqual(self.gh()["comments"][0]["body"], "escalated: too hard")
        self.assertEqual(self.hermes()["cards"][card]["task"]["model_override"], "m-strong")
        self.assertEqual(self.gh()["labels"], ["status:ready"])

    def test_from_blocked_uses_unblock(self):
        card = self.add_card(status="blocked")
        self.ok("escalate", "--issue", "19", "--card", card, "--reason", "too hard")
        self.assertEqual(self.hermes_writes()[-1], ["unblock", card, "--reason", "escalated"])

    def test_other_status_exits_2_without_a_write(self):
        card = self.add_card(status="running")
        self.assertEqual(self.escalate(card).returncode, 2)
        self.assertEqual(self.gh_writes(), [])
        self.assertEqual(self.hermes_writes(), [])

    def test_no_strong_model_exits_1_without_a_write(self):
        self.write_settings(modelStandard="m-std")
        card = self.add_card()
        result = self.escalate(card)
        self.assertEqual(result.returncode, 1)
        self.assertEqual(self.gh_writes(), [])
        self.assertEqual(self.hermes_writes(), [])

    def test_model_flag_replaces_the_setting_and_findings_are_appended(self):
        self.write_settings()
        card = self.add_card()
        findings = self.work / "f.md"
        findings.write_text("details\n")
        out = self.ok("escalate", "--issue", "19", "--card", card, "--reason", "r",
                      "--model", "opus", "--findings-file", str(findings))
        self.assertEqual(out["model"], "opus")
        self.assertEqual(self.hermes_writes()[1], ["comment", card, "escalation: r\n\ndetails"])

    def test_long_findings_exit_1_without_a_write(self):
        card = self.add_card()
        findings = self.work / "f.md"
        findings.write_text("d" * 2048)
        result = self.escalate(card, "--findings-file", str(findings))
        self.assertEqual(result.returncode, 1)
        self.assertEqual(self.gh_writes(), [])
        self.assertEqual(self.hermes_writes(), [])


class FinishTest(CardsTest):
    def setUp(self):
        super().setUp()
        launched = self.ok("launch", "--issue", "19", "--slug", "demo", "--base", "origin/main",
                           "--brief-file", str(self.brief))
        self.card = launched["card"]
        self.tree = Path(launched["worktree"])
        git(self.tree, "push", "-q", "origin", BRANCH)
        self.hermes_log.unlink()
        self.gh_log.unlink()

    def finish(self, *extra):
        return self.cli("finish", "--issue", "19", "--card", self.card, *extra)

    def local_branch(self):
        return git(self.project, "branch", "--list", BRANCH)

    def remote_branch(self):
        return git(self.project, "ls-remote", "--heads", "origin", BRANCH)

    def remove_tree(self):
        git(self.project, "worktree", "remove", "-f", "-f", str(self.tree))

    def test_worktree_gone_deletes_local_and_remote_branch(self):
        self.remove_tree()
        out = self.ok("finish", "--issue", "19", "--card", self.card, "--summary", "merged ok")
        self.assertEqual(out, {"card": self.card, "issue": 19, "worktreeRemoved": True,
                               "branchDeleted": True, "remoteBranchDeleted": True,
                               "status": None})
        self.assertEqual(self.local_branch(), "")
        self.assertEqual(self.remote_branch(), "")
        self.assertEqual(self.hermes_writes(), [["complete", self.card, "--summary", "merged ok"]])
        self.assertEqual(self.hermes()["cards"][self.card]["task"]["status"], "done")

    def test_a_branch_that_is_not_a_member_branch_is_never_deleted(self):
        self.remove_tree()
        state = self.hermes()
        state["cards"][self.card]["task"]["branch_name"] = "main"
        self.set_hermes(**state)
        out = self.ok("finish", "--issue", "19", "--card", self.card)
        self.assertFalse(out["branchDeleted"])
        self.assertFalse(out["remoteBranchDeleted"])
        self.assertNotEqual(git(self.project, "ls-remote", "--heads", "origin", "main"), "")

    def test_worktree_remaining_deletes_nothing(self):
        out = self.ok("finish", "--issue", "19", "--card", self.card)
        self.assertEqual(out, {"card": self.card, "issue": 19, "worktreeRemoved": False,
                               "branchDeleted": False, "remoteBranchDeleted": False,
                               "status": None})
        self.assertTrue(self.tree.exists())
        self.assertNotEqual(self.local_branch(), "")
        self.assertNotEqual(self.remote_branch(), "")

    def test_tolerates_an_already_deleted_remote_branch(self):
        self.remove_tree()
        git(self.project, "push", "-q", "origin", "--delete", BRANCH)
        out = self.ok("finish", "--issue", "19", "--card", self.card)
        self.assertTrue(out["branchDeleted"])
        self.assertTrue(out["remoteBranchDeleted"])

    def test_keep_remote_branch(self):
        self.remove_tree()
        out = self.ok("finish", "--issue", "19", "--card", self.card, "--keep-remote-branch")
        self.assertTrue(out["branchDeleted"])
        self.assertFalse(out["remoteBranchDeleted"])
        self.assertNotEqual(self.remote_branch(), "")

    def test_applies_status(self):
        self.remove_tree()
        out = self.ok("finish", "--issue", "19", "--card", self.card, "--status",
                      "status:batched")
        self.assertEqual(out["status"], "status:batched")
        self.assertEqual(self.gh()["labels"], ["status:batched"])

    def test_safe_on_an_already_done_card_and_on_rerun(self):
        self.remove_tree()
        self.ok("finish", "--issue", "19", "--card", self.card, "--status", "status:batched")
        self.hermes_log.unlink()
        out = self.ok("finish", "--issue", "19", "--card", self.card, "--status",
                      "status:batched")
        self.assertTrue(out["worktreeRemoved"])
        self.assertEqual(self.hermes_writes(), [])  # no second `complete`
        self.assertEqual(self.gh()["labels"], ["status:batched"])


class CardExtras:
    def patch_card(self, card, **fields):
        state = self.hermes()
        state["cards"][card].update(fields)
        self.set_hermes(**state)

    def issue_comments(self, *bodies):
        self.set_gh(labels=[], comments=[{"author": "pm", "body": b,
                                          "createdAt": "2026-01-01T00:00:0%dZ" % i}
                                         for i, b in enumerate(bodies)])


class StepUpTest(CardExtras, CardsTest):
    NOTE = "worker moved to the standard tier: too weak"

    def setUp(self):
        super().setUp()
        self.write_settings(modelLight="m-light", modelStandard="m-std", modelStrong="m-strong")

    def step_up(self, card, *extra):
        return self.cli("step-up", "--issue", "19", "--card", card, "--reason", "too weak",
                        *extra)

    def test_happy_path_from_review(self):
        card = self.add_card(model_override="m-light")
        out = self.ok("step-up", "--issue", "19", "--card", card, "--reason", "too weak")
        self.assertEqual(out, {"card": card, "issue": 19, "model": "m-std", "requeued": True})
        self.assertEqual(self.hermes_writes(), [
            ["set-model", card, "m-std"],
            ["comment", card, "tier step: too weak"],
            ["reopen-review", card, "--reason", "tier step"]])
        self.assertEqual([c["body"] for c in self.gh()["comments"]], [self.NOTE])
        self.assertEqual(len(self.gh_writes()), 1)  # the comment only, no label change
        self.assertEqual(self.gh()["labels"], ["status:ready"])

    def test_from_blocked_uses_unblock_and_findings_are_appended(self):
        card = self.add_card(status="blocked", model_override="m-light")
        findings = self.work / "f.md"
        findings.write_text("details\n")
        self.ok("step-up", "--issue", "19", "--card", card, "--reason", "too weak",
                "--findings-file", str(findings))
        self.assertEqual(self.hermes_writes()[1], ["comment", card, "tier step: too weak\n\ndetails"])
        self.assertEqual(self.hermes_writes()[2], ["unblock", card, "--reason", "tier step"])

    def test_without_light_or_standard_model_exits_1_and_writes_nothing(self):
        for keys in ({"modelStandard": "m-std"}, {"modelLight": "m-light"}):
            with self.subTest(keys=keys):
                self.write_settings(**keys)
                card = self.add_card(model_override="m-light")
                result = self.step_up(card)
                self.assertEqual(result.returncode, 1)
                self.assertIn("modelLight", result.stderr)
                self.assertEqual(self.hermes_writes(), [])
                self.assertEqual(self.gh_writes(), [])

    def test_other_status_exits_2(self):
        card = self.add_card(status="running", model_override="m-light")
        self.assertEqual(self.step_up(card).returncode, 2)
        self.assertEqual(self.hermes_writes(), [])
        self.assertEqual(self.gh_writes(), [])

    def test_a_card_not_on_model_light_exits_2_with_no_escalated_comment(self):
        for model in ("m-strong", "m-std", None):
            with self.subTest(model=model):
                card = self.add_card(model_override=model)
                result = self.step_up(card)
                self.assertEqual(result.returncode, 2)
                self.assertEqual(self.hermes_writes(), [])
                self.assertEqual(self.gh_writes(), [])
                self.assertFalse([c for c in self.gh()["comments"]
                                  if c["body"].startswith("escalated: ")])

    def test_never_writes_an_escalated_comment(self):
        card = self.add_card(model_override="m-light")
        self.ok("step-up", "--issue", "19", "--card", card, "--reason", "too weak")
        self.assertFalse([c for c in self.gh()["comments"]
                          if c["body"].startswith(("escalated: ", "escalated to Opus: "))])

    def test_long_findings_exit_1_without_a_write(self):
        card = self.add_card(model_override="m-light")
        findings = self.work / "f.md"
        findings.write_text("d" * 2048)
        self.assertEqual(self.step_up(card, "--findings-file", str(findings)).returncode, 1)
        self.assertEqual(self.hermes_writes(), [])
        self.assertEqual(self.gh_writes(), [])

    def test_rerun_after_failure_between_comment_and_set_model(self):
        card = self.add_card(model_override="m-light")
        self.issue_comments(self.NOTE)
        self.ok("step-up", "--issue", "19", "--card", card, "--reason", "too weak")
        self.assertEqual(self.gh_writes(), [])  # the comment is not posted twice
        self.assertEqual([c[0] for c in self.hermes_writes()],
                         ["set-model", "comment", "reopen-review"])

    def test_rerun_after_failure_between_set_model_and_card_comment_completes(self):
        card = self.add_card(model_override="m-std")  # set-model already done
        self.issue_comments(self.NOTE)
        out = self.ok("step-up", "--issue", "19", "--card", card, "--reason", "too weak")
        self.assertEqual(out["model"], "m-std")
        self.assertEqual(self.gh_writes(), [])
        self.assertEqual(self.hermes_writes(), [
            ["comment", card, "tier step: too weak"],
            ["reopen-review", card, "--reason", "tier step"]])
        self.assertEqual(self.hermes()["cards"][card]["task"]["status"], "ready")

    def test_rerun_after_failure_between_card_comment_and_requeue_completes(self):
        card = self.add_card(model_override="m-std")
        self.patch_card(card, comments=[{"author": "pm", "body": "tier step: too weak"}])
        self.issue_comments(self.NOTE)
        self.ok("step-up", "--issue", "19", "--card", card, "--reason", "too weak")
        self.assertEqual(self.hermes_writes(), [["reopen-review", card, "--reason", "tier step"]])

    def test_a_standard_card_without_this_calls_issue_comment_is_not_resumed(self):
        card = self.add_card(model_override="m-std")
        self.issue_comments("worker moved to the standard tier: another reason")
        self.assertEqual(self.step_up(card).returncode, 2)
        self.assertEqual(self.hermes_writes(), [])

    def test_a_completed_step_up_is_not_repeated(self):
        card = self.add_card(model_override="m-light")
        self.ok("step-up", "--issue", "19", "--card", card, "--reason", "too weak")
        state = self.hermes()
        state["cards"][card]["task"]["status"] = "review"  # the standard attempt failed too
        state["cards"][card]["comments"].append({"author": "w", "body": "still failing"})
        self.set_hermes(**state)
        self.hermes_log.unlink()
        self.assertEqual(self.step_up(card).returncode, 2)
        self.assertEqual(self.hermes_writes(), [])


class AnswerTest(CardExtras, CardsTest):
    def setUp(self):
        super().setUp()
        self.text = self.work / "answer.md"
        self.text.write_text("use option B\n")

    def answer(self, card, *extra):
        return self.cli("answer", "--issue", "19", "--card", card, "--text-file", str(self.text),
                        *extra)

    def test_happy_path(self):
        card = self.add_card(status="blocked")
        out = self.ok("answer", "--issue", "19", "--card", card, "--text-file", str(self.text))
        self.assertEqual(out, {"card": card, "issue": 19, "requeued": True, "status": None})
        self.assertEqual(self.hermes_writes(), [["comment", card, "use option B"],
                                                ["unblock", card, "--reason", "answered"]])
        self.assertEqual(self.gh_writes(), [])

    def test_applies_status(self):
        card = self.add_card(status="blocked")
        out = self.ok("answer", "--issue", "19", "--card", card, "--text-file", str(self.text),
                      "--status", "status:in-progress")
        self.assertEqual(out["status"], "status:in-progress")
        self.assertEqual(self.gh()["labels"], ["status:in-progress"])

    def test_refuses_a_status_outside_the_two(self):
        card = self.add_card(status="blocked")
        self.assertEqual(self.answer(card, "--status", "status:ready").returncode, 2)
        self.assertEqual(self.hermes_writes(), [])

    def test_exits_2_unless_blocked(self):
        for status in ("review", "running", "ready"):
            with self.subTest(status=status):
                card = self.add_card(cid="t_" + status, status=status)
                self.assertEqual(self.answer(card).returncode, 2)
                self.assertEqual(self.hermes_writes(), [])
                self.assertEqual(self.gh_writes(), [])

    def test_refuses_long_text(self):
        card = self.add_card(status="blocked")
        self.text.write_text("z" * 2049)
        self.assertEqual(self.answer(card).returncode, 1)
        self.assertEqual(self.hermes_writes(), [])
        self.text.write_text("z" * 2048)
        self.assertEqual(self.answer(card).returncode, 0)

    def test_rerun_after_failure_before_unblock_does_not_repeat_the_comment(self):
        card = self.add_card(status="blocked")
        self.patch_card(card, comments=[{"author": "pm", "body": "use option B"}])
        self.ok("answer", "--issue", "19", "--card", card, "--text-file", str(self.text))
        self.assertEqual(self.hermes_writes(), [["unblock", card, "--reason", "answered"]])

    def test_rerun_after_failure_before_status_set_applies_only_the_label(self):
        card = self.add_card(status="ready")
        self.patch_card(card, comments=[{"author": "pm", "body": "use option B"}])
        self.ok("answer", "--issue", "19", "--card", card, "--text-file", str(self.text),
                "--status", "status:in-review")
        self.assertEqual(self.hermes_writes(), [])
        self.assertEqual(self.gh()["labels"], ["status:in-review"])


class BlockReasonTest(CardExtras, CardsTest):
    def test_json_reason_gives_a_verdict(self):
        card = self.add_card(status="blocked")
        reason = {"outcome": "needs-feedback", "question": "which one?"}
        self.patch_card(card, runs=[{"outcome": "crashed", "summary": "old"},
                                    {"outcome": "blocked", "summary": json.dumps(reason)}])
        out = self.ok("block-reason", "--card", card)
        self.assertEqual(out, {"card": card, "reason": json.dumps(reason), "verdict": reason})
        self.assertEqual(self.hermes_writes(), [])
        self.assertEqual(self.gh_calls(), [])

    def test_plain_text_gives_null(self):
        card = self.add_card(status="blocked")
        self.patch_card(card, runs=[{"outcome": "blocked", "summary": "waiting on a person"}])
        out = self.ok("block-reason", "--card", card)
        self.assertEqual(out, {"card": card, "reason": "waiting on a person", "verdict": None})

    def test_json_that_is_not_an_object_gives_null(self):
        card = self.add_card(status="blocked")
        self.patch_card(card, runs=[{"outcome": "blocked", "summary": "[1, 2]"}])
        self.assertIsNone(self.ok("block-reason", "--card", card)["verdict"])

    def test_falls_back_on_the_last_blocked_event(self):
        card = self.add_card(status="blocked")
        self.patch_card(card, runs=[], events=[
            {"kind": "blocked", "payload": {"reason": "first"}},
            {"kind": "blocked", "payload": {"reason": "{\"outcome\": \"blocked\"}"}}])
        out = self.ok("block-reason", "--card", card)
        self.assertEqual(out["verdict"], {"outcome": "blocked"})

    def test_exits_2_unless_blocked(self):
        card = self.add_card(status="review")
        result = self.cli("block-reason", "--card", card)
        self.assertEqual(result.returncode, 2)
        self.assertEqual(result.stdout, "")


class LaunchFixTest(CardExtras, CardsTest):
    FIX = "fix/19-demo"

    def fix(self, *extra):
        return self.cli("launch", "--fix", "--issue", "19", "--slug", "demo", "--base",
                        "origin/main", "--brief-file", str(self.brief), *extra)

    def test_happy_path(self):
        out = json.loads(self.fix("--tier", "standard").stdout)
        tree = self.project / ".worktrees" / "fix_19_demo"
        self.assertEqual(out, {"card": "t_00000001", "issue": 19, "branch": self.FIX,
                               "worktree": str(tree),
                               "baseSha": git(self.project, "rev-parse", "origin/main"),
                               "model": "m-std"})
        self.assertEqual(git(tree, "branch", "--show-current"), self.FIX)
        self.assertEqual(self.hermes_writes(), [[
            "create", "fix #19 demo", "--assignee", "if-worker", "--workspace", f"worktree:{tree}",
            "--branch", self.FIX, "--body-file", str(self.brief), "--skill", "issue-flow-worker",
            "--idempotency-key", "if-fix:19:demo", "--model", "m-std", "--json"]])
        # No status change: the only forge write is the one comment.
        self.assertEqual(self.gh()["labels"], ["status:ready"])
        self.assertEqual([c["body"] for c in self.gh()["comments"]],
                         ["fix worker launched: t_00000001"])
        self.assertEqual(len(self.gh_writes()), 1)
        self.assertEqual(self.gh_writes()[0][:2], ["issue", "comment"])

    def test_title_override(self):
        self.ok("launch", "--fix", "--issue", "19", "--slug", "demo", "--base", "origin/main",
                "--brief-file", str(self.brief), "--title", "T")
        self.assertEqual(self.hermes_calls()[0][1], "T")

    def test_rerun_posts_the_comment_once_and_makes_one_card(self):
        self.assertEqual(self.fix().returncode, 0)
        self.assertEqual(self.fix().returncode, 0)
        self.assertEqual(len(self.hermes()["cards"]), 1)
        self.assertEqual(len(self.gh()["comments"]), 1)
        self.assertEqual(len(self.gh_writes()), 1)

    def test_does_not_collide_with_the_member_worker_of_the_same_issue(self):
        self.assertEqual(self.launch().returncode, 0)
        self.assertEqual(self.fix().returncode, 0)
        self.assertEqual(len(self.hermes()["cards"]), 2)

    def test_a_finished_fix_card_is_refused(self):
        card = self.ok("launch", "--fix", "--issue", "19", "--slug", "demo", "--base",
                       "origin/main", "--brief-file", str(self.brief))["card"]
        self.patch_card(card, task={**self.hermes()["cards"][card]["task"], "status": "done"})
        result = self.fix()
        self.assertEqual(result.returncode, 1)
        self.assertIn("archive it", result.stderr)


class FinishFixTest(CardExtras, CardsTest):
    def make(self, branch):
        card = self.add_card(branch_name=branch, workspace_path=str(self.work / "gone"))
        git(self.project, "branch", branch, "origin/main")
        git(self.project, "push", "-q", "origin", branch)
        return card

    def test_deletes_a_fix_branch_local_and_remote(self):
        card = self.make("fix/19-demo")
        out = self.ok("finish", "--issue", "19", "--card", card)
        self.assertEqual(out, {"card": card, "issue": 19, "worktreeRemoved": True,
                               "branchDeleted": True, "remoteBranchDeleted": True,
                               "status": None})
        self.assertEqual(git(self.project, "branch", "--list", "fix/19-demo"), "")
        self.assertEqual(git(self.project, "ls-remote", "--heads", "origin", "fix/19-demo"), "")

    def test_still_refuses_any_other_prefix(self):
        for branch in ("batch/3-x", "hotfix/19-demo", "fixes/19", "main"):
            with self.subTest(branch=branch):
                card = self.add_card(cid="t_" + branch.replace("/", "_"), branch_name=branch,
                                     workspace_path=str(self.work / "gone"))
                if branch != "main":
                    git(self.project, "branch", branch, "origin/main")
                    git(self.project, "push", "-q", "origin", branch)
                out = self.ok("finish", "--issue", "19", "--card", card)
                self.assertFalse(out["branchDeleted"])
                self.assertFalse(out["remoteBranchDeleted"])
                self.assertNotEqual(git(self.project, "ls-remote", "--heads", "origin", branch), "")


class VerifyTest(CardExtras, CardsTest):
    URL = "https://example.invalid/app"
    SHA = "0123456789abcdef0123456789abcdef01234567"

    def setUp(self):
        super().setUp()
        self.brief.write_text(f"verify the deploy at {self.URL}\n")

    def verify(self, *extra, url=None):
        return self.cli("verify", "--issue", "19", "--sha", self.SHA, "--url", url or self.URL,
                        "--brief-file", str(self.brief), *extra)

    def test_happy_path_has_no_workspace_flag_and_no_forge_write(self):
        out = json.loads(self.verify("--tier", "standard").stdout)
        self.assertEqual(out, {"card": "t_00000001", "issue": 19, "sha": self.SHA,
                               "url": self.URL, "model": "m-std"})
        self.assertEqual(self.hermes_writes(), [[
            "create", "verify #19 @0123456", "--assignee", "if-verifier", "--body-file",
            str(self.brief), "--skill", "issue-flow-verifier", "--idempotency-key",
            f"if-verify:19:{self.SHA}", "--model", "m-std", "--json"]])
        self.assertNotIn("--workspace", self.hermes_calls()[0])
        self.assertEqual(self.gh_calls(), [])
        self.assertFalse((self.project / ".worktrees").exists())

    def test_refuses_tier_light(self):
        result = self.verify("--tier", "light")
        self.assertEqual(result.returncode, 1)
        self.assertTrue(result.stderr.startswith("cards.py: tier"), result.stderr)
        self.assertEqual(self.hermes_calls(), [])

    def test_refuses_a_brief_without_the_url(self):
        result = self.verify(url="https://other.invalid/")
        self.assertEqual(result.returncode, 1)
        self.assertTrue(result.stderr.startswith("cards.py: brief"), result.stderr)
        self.assertEqual(result.stdout, "")
        self.assertEqual(self.hermes_calls(), [])

    def test_refuses_a_long_brief(self):
        self.brief.write_text(self.URL + "x" * 8192)
        self.assertEqual(self.verify().returncode, 1)
        self.assertEqual(self.hermes_calls(), [])

    def test_model_flag_and_rerun_make_one_card(self):
        out = self.ok("verify", "--issue", "19", "--sha", self.SHA, "--url", self.URL,
                      "--brief-file", str(self.brief), "--model", "custom")
        self.assertEqual(out["model"], "custom")
        self.assertEqual(self.verify("--model", "custom").returncode, 0)
        self.assertEqual(len(self.hermes()["cards"]), 1)


class VerifyVerdictTest(CardExtras, CardsTest):
    def test_exits_2_unless_done(self):
        for status in ("review", "running", "blocked"):
            with self.subTest(status=status):
                card = self.add_card(cid="t_" + status, status=status)
                result = self.cli("verify-verdict", "--card", card)
                self.assertEqual(result.returncode, 2)
                self.assertEqual(result.stdout, "")
        self.assertEqual(self.hermes_writes(), [])

    def test_done_returns_the_last_runs_metadata(self):
        card = self.add_card(status="done")
        self.patch_card(card, runs=[
            {"outcome": "crashed", "summary": "old", "metadata": {"outcome": "stale"}},
            {"outcome": "completed", "summary": "deploy ok",
             "metadata": {"outcome": "verified", "checks": [1]}}])
        out = self.ok("verify-verdict", "--card", card)
        self.assertEqual(out, {"card": card, "verdict": {"outcome": "verified", "checks": [1]},
                               "summary": "deploy ok"})
        self.assertEqual(self.hermes_writes(), [])


class FinishReviewTest(CardExtras, CardsTest):
    def test_never_deletes_a_review_branch(self):
        branch = "review/2026-12-01-demo"
        card = self.add_card(branch_name=branch, workspace_path=str(self.work / "gone"))
        git(self.project, "branch", branch, "origin/main")
        git(self.project, "push", "-q", "origin", branch)
        out = self.ok("finish", "--issue", "19", "--card", card)
        self.assertEqual(out, {"card": card, "issue": 19, "worktreeRemoved": True,
                               "branchDeleted": False, "remoteBranchDeleted": False,
                               "status": None})
        self.assertNotEqual(git(self.project, "branch", "--list", branch), "")
        self.assertNotEqual(git(self.project, "ls-remote", "--heads", "origin", branch), "")
        self.assertNotIn("push", [c[0] for c in self.hermes_calls()])


class VerifyBrowserTest(CardExtras, CardsTest):
    URL = VerifyTest.URL
    SHA = VerifyTest.SHA

    def setUp(self):
        super().setUp()
        self.brief.write_text(f"verify the deploy at {self.URL}\n")

    def verify(self, *extra):
        return self.cli("verify", "--issue", "19", "--sha", self.SHA, "--url", self.URL,
                        "--brief-file", str(self.brief), *extra)

    def test_exits_4_when_a_browser_card_is_ready_or_running(self):
        for n, (assignee, status) in enumerate([("if-explorer", "ready"), ("if-explorer", "running"),
                                                ("if-verifier", "ready"),
                                                ("if-verifier", "running")]):
            with self.subTest(assignee=assignee, status=status):
                self.set_hermes(cards={}, keys={})
                if self.hermes_log.exists():
                    self.hermes_log.unlink()
                self.add_card("t_other", status=status, assignee=assignee, title="something else")
                result = self.verify()
                self.assertEqual(result.returncode, 4, result.stderr)
                self.assertTrue(result.stderr.startswith("cards.py: "), result.stderr)
                self.assertEqual(result.stdout, "")
                self.assertEqual(self.hermes_writes(), [])
                self.assertEqual(list(self.hermes()["cards"]), ["t_other"])

    def test_passes_when_those_cards_are_done_blocked_or_other_roles(self):
        self.add_card("t_a", status="done", assignee="if-explorer")
        self.add_card("t_b", status="done", assignee="if-verifier")
        self.add_card("t_c", status="blocked", assignee="if-verifier")
        self.add_card("t_d", status="running", assignee="if-worker")
        self.add_card("t_e", status="ready", assignee="if-auditor")
        self.assertEqual(self.verify().returncode, 0)

    def test_a_rerun_returns_its_own_card_even_while_it_is_ready_or_running(self):
        first = json.loads(self.verify().stdout)
        for status in ("ready", "running"):
            with self.subTest(status=status):
                state = self.hermes()
                state["cards"][first["card"]]["task"]["status"] = status
                self.set_hermes(**state)
                self.assertEqual(json.loads(self.ok_text(self.verify())), first)
                self.assertEqual(len(self.hermes()["cards"]), 1)

    def test_own_card_does_not_hide_another_browser_card(self):
        self.verify()
        self.add_card("t_other", status="running", assignee="if-explorer", title="explore")
        self.assertEqual(self.verify().returncode, 4)

    def ok_text(self, result):
        self.assertEqual(result.returncode, 0, result.stderr)
        return result.stdout


class ReviewCardTest(CardExtras, CardsTest):
    RUN = "2026-12-01-demo"

    def review(self, role, *extra):
        argv = ["review-card", "--role", role, "--run", self.RUN, "--brief-file", str(self.brief)]
        return self.cli(*argv, *extra)

    def tree(self):
        return self.project / ".worktrees" / f"scribe_{self.RUN}"

    def create_argv(self, title, assignee, workspace, skill, key, branch=None, model="m-std"):
        argv = ["create", title, "--assignee", assignee, "--workspace", workspace]
        if branch:
            argv += ["--branch", branch]
        return argv + ["--body-file", str(self.brief), "--skill", skill, "--idempotency-key", key,
                       "--model", model, "--json"]

    def test_auditor_happy_path(self):
        out = self.ok("review-card", "--role", "auditor", "--run", self.RUN, "--brief-file",
                      str(self.brief), "--tier", "standard")
        self.assertEqual(out, {"card": "t_00000001", "role": "auditor", "run": self.RUN,
                               "flow": None, "worktree": None, "branch": None, "base": None,
                               "baseSha": None, "model": "m-std"})
        self.assertEqual(self.hermes_writes(), [self.create_argv(
            f"review {self.RUN} audit", "if-auditor", f"dir:{self.project}",
            "issue-flow-auditor", f"if-review:{self.RUN}:auditor")])
        self.assertEqual(self.gh_calls(), [])
        self.assertFalse((self.project / ".worktrees").exists())

    def test_explorer_happy_path(self):
        out = self.ok("review-card", "--role", "explorer", "--run", self.RUN, "--brief-file",
                      str(self.brief), "--flow", "checkout", "--tier", "standard")
        self.assertEqual(out, {"card": "t_00000001", "role": "explorer", "run": self.RUN,
                               "flow": "checkout", "worktree": None, "branch": None, "base": None,
                               "baseSha": None, "model": "m-std"})
        self.assertEqual(self.hermes_writes(), [self.create_argv(
            f"review {self.RUN} explore checkout", "if-explorer", f"dir:{self.project}",
            "issue-flow-explorer", f"if-review:{self.RUN}:explorer:checkout")])
        self.assertEqual(self.gh_calls(), [])
        self.assertFalse((self.project / ".worktrees").exists())

    def test_scribe_happy_path_and_options(self):
        out = self.ok("review-card", "--role", "scribe", "--run", self.RUN, "--brief-file",
                      str(self.brief), "--base", "origin/main", "--tier", "standard",
                      "--max-runtime", "2h")
        branch = f"review/{self.RUN}"
        self.assertEqual(out, {"card": "t_00000001", "role": "scribe", "run": self.RUN,
                               "flow": None, "worktree": str(self.tree()), "branch": branch,
                               "base": "origin/main",
                               "baseSha": git(self.project, "rev-parse", "origin/main"),
                               "model": "m-std"})
        self.assertEqual(git(self.tree(), "branch", "--show-current"), branch)
        expected = self.create_argv(f"review {self.RUN} scribe r1", "if-scribe",
                                    f"worktree:{self.tree()}", "issue-flow-scribe",
                                    f"if-review:{self.RUN}:scribe:1", branch=branch)
        expected[-1:-1] = ["--max-runtime", "2h"]
        self.assertEqual(self.hermes_writes(), [expected])
        self.assertEqual(self.gh_calls(), [])

    def test_title_override_and_model_flag(self):
        out = self.ok("review-card", "--role", "auditor", "--run", self.RUN, "--brief-file",
                      str(self.brief), "--title", "T", "--model", "custom")
        self.assertEqual(out["model"], "custom")
        argv = self.hermes_calls()[0]
        self.assertEqual(argv[1], "T")
        self.assertEqual(argv[argv.index("--model") + 1], "custom")

    def test_no_tier_adds_no_model_flag(self):
        self.ok("review-card", "--role", "auditor", "--run", self.RUN, "--brief-file",
                str(self.brief))
        self.assertNotIn("--model", self.hermes_calls()[0])

    def test_strong_tier_without_a_key_is_an_error(self):
        self.write_settings(modelStandard="m-std")
        self.assertEqual(self.review("auditor", "--tier", "strong").returncode, 1)
        self.assertEqual(self.hermes_calls(), [])

    def test_validation_failures_exit_1_and_write_nothing(self):
        cases = {
            "run without a date": ("auditor", ["--run", "demo"]),
            "run with a bad date": ("auditor", ["--run", "2026-12-1-demo"]),
            "run with no slug": ("auditor", ["--run", "2026-12-01"]),
            "run with upper case": ("auditor", ["--run", "2026-12-01-Demo"]),
            "run with a slash": ("auditor", ["--run", "2026-12-01-a/b"]),
            "run with a trailing newline": ("auditor", ["--run", "2026-12-01-demo\n"]),
            "bad flow slug": ("explorer", ["--flow", "Check Out"]),
            "empty flow slug": ("explorer", ["--flow", ""]),
            "explorer without flow": ("explorer", []),
            "scribe without base": ("scribe", []),
            "tier light": ("auditor", ["--tier", "light"]),
            "tier light for a scribe": ("scribe", ["--base", "origin/main", "--tier", "light"]),
            "round 0": ("scribe", ["--base", "origin/main", "--round", "0"]),
        }
        for name, (role, extra) in cases.items():
            with self.subTest(name):
                argv = ["review-card", "--role", role, "--run", self.RUN, "--brief-file",
                        str(self.brief)]
                if "--run" in extra:  # the case brings its own run id
                    i = argv.index("--run")
                    del argv[i:i + 2]
                result = self.cli(*argv, *extra)
                self.assertEqual(result.returncode, 1, result.stderr)
                self.assertTrue(result.stderr.startswith("cards.py: "), result.stderr)
                self.assertEqual(result.stdout, "")
                self.assertEqual(self.hermes_calls(), [])
                self.assertEqual(self.gh_calls(), [])
                self.assertFalse((self.project / ".worktrees").exists())

    def test_long_brief_exits_1_and_writes_nothing(self):
        self.brief.write_text("x" * 8193)
        for role, extra in (("auditor", []), ("explorer", ["--flow", "a"]),
                            ("scribe", ["--base", "origin/main"])):
            with self.subTest(role=role):
                result = self.review(role, *extra)
                self.assertEqual(result.returncode, 1)
                self.assertTrue(result.stderr.startswith("cards.py: brief"), result.stderr)
                self.assertEqual(result.stdout, "")
                self.assertEqual(self.hermes_calls(), [])
                self.assertFalse((self.project / ".worktrees").exists())
        self.brief.write_text("x" * 8192)
        self.assertEqual(self.review("auditor").returncode, 0)

    def test_explorer_exits_4_while_a_browser_card_is_in_flight(self):
        for assignee in ("if-verifier", "if-explorer"):
            for status in ("ready", "running"):
                with self.subTest(assignee=assignee, status=status):
                    self.set_hermes(cards={}, keys={})
                    if self.hermes_log.exists():
                        self.hermes_log.unlink()
                    self.add_card("t_other", status=status, assignee=assignee,
                                  title="another run")
                    result = self.review("explorer", "--flow", "checkout")
                    self.assertEqual(result.returncode, 4, result.stderr)
                    self.assertTrue(result.stderr.startswith("cards.py: "), result.stderr)
                    self.assertEqual(result.stdout, "")
                    self.assertEqual(self.hermes_writes(), [])
                    self.assertEqual(list(self.hermes()["cards"]), ["t_other"])

    def test_explorer_passes_when_those_cards_are_done(self):
        self.add_card("t_a", status="done", assignee="if-explorer")
        self.add_card("t_b", status="done", assignee="if-verifier")
        self.add_card("t_c", status="ready", assignee="if-worker")
        self.assertEqual(self.review("explorer", "--flow", "checkout").returncode, 0)

    def test_explorer_rerun_returns_its_own_card_while_it_runs(self):
        first = self.ok("review-card", "--role", "explorer", "--run", self.RUN,
                        "--brief-file", str(self.brief), "--flow", "checkout")
        state = self.hermes()
        state["cards"][first["card"]]["task"]["status"] = "running"
        self.set_hermes(**state)
        again = self.ok("review-card", "--role", "explorer", "--run", self.RUN,
                        "--brief-file", str(self.brief), "--flow", "checkout")
        self.assertEqual(again, first)
        self.assertEqual(len(self.hermes()["cards"]), 1)
        # A second flow is another card, and the first one is in flight.
        self.assertEqual(self.review("explorer", "--flow", "login").returncode, 4)

    def test_auditor_and_scribe_ignore_the_browser_check(self):
        self.add_card("t_busy", status="running", assignee="if-explorer", title="x")
        self.add_card("t_busy2", status="ready", assignee="if-verifier", title="y")
        self.assertEqual(self.review("auditor").returncode, 0)
        self.assertEqual(self.review("scribe", "--base", "origin/main").returncode, 0)
        self.assertNotIn("list", [c[0] for c in self.hermes_calls()])

    def test_scribe_reuses_its_worktree_and_makes_no_second_card(self):
        first = self.ok("review-card", "--role", "scribe", "--run", self.RUN, "--brief-file",
                        str(self.brief), "--base", "origin/main")
        (self.tree() / "kept.txt").write_text("work in progress")
        again = self.ok("review-card", "--role", "scribe", "--run", self.RUN, "--brief-file",
                        str(self.brief), "--base", "origin/main")
        self.assertEqual(first, again)
        self.assertTrue((self.tree() / "kept.txt").exists())
        self.assertEqual(len(self.hermes()["cards"]), 1)
        self.assertEqual(len([c for c in self.hermes_writes() if c[0] == "create"]), 2)
        self.assertEqual(git(self.project, "worktree", "list").count("scribe_"), 1)

    def test_scribe_worktree_on_another_branch_is_an_error(self):
        subprocess.run([sys.executable, str(SCRIPT.parent / "worktree.py"), "create", "--project",
                        str(self.project), "--task", f"scribe_{self.RUN}", "--branch",
                        "review/other", "--base", "origin/main"], check=True, capture_output=True)
        result = self.review("scribe", "--base", "origin/main")
        self.assertEqual(result.returncode, 1)
        self.assertTrue(result.stderr.startswith("cards.py: worktree"), result.stderr)
        self.assertEqual(self.hermes_calls(), [])

    def test_a_returned_done_or_archived_card_is_an_error(self):
        roles = (("auditor", []), ("explorer", ["--flow", "checkout"]),
                 ("scribe", ["--base", "origin/main"]))
        for role, extra in roles:
            for status in ("done", "archived"):
                with self.subTest(role=role, status=status):
                    self.set_hermes(cards={}, keys={})
                    first = self.ok("review-card", "--role", role, "--run", self.RUN,
                                    "--brief-file", str(self.brief), *extra)
                    state = self.hermes()
                    state["cards"][first["card"]]["task"]["status"] = status
                    self.set_hermes(**state)
                    result = self.review(role, *extra)
                    self.assertEqual(result.returncode, 1)
                    self.assertIn("archive it", result.stderr)
                    self.assertEqual(result.stdout, "")
                    self.assertEqual(len(self.hermes()["cards"]), 1)
                    if role == "scribe":
                        git(self.project, "worktree", "remove", "-f", "-f", str(self.tree()))
                        git(self.project, "branch", "-D", f"review/{self.RUN}")

    def test_idempotency_keys_and_titles_per_role_and_round(self):
        self.ok("review-card", "--role", "auditor", "--run", self.RUN, "--brief-file",
                str(self.brief))
        self.ok("review-card", "--role", "explorer", "--run", self.RUN, "--brief-file",
                str(self.brief), "--flow", "a-b")
        self.ok("review-card", "--role", "scribe", "--run", self.RUN, "--brief-file",
                str(self.brief), "--base", "origin/main")
        self.ok("review-card", "--role", "scribe", "--run", self.RUN, "--brief-file",
                str(self.brief), "--base", "origin/main", "--round", "2")
        creates = [c for c in self.hermes_writes() if c[0] == "create"]
        got = [(c[1], c[c.index("--idempotency-key") + 1]) for c in creates]
        run = self.RUN
        self.assertEqual(got, [
            (f"review {run} audit", f"if-review:{run}:auditor"),
            (f"review {run} explore a-b", f"if-review:{run}:explorer:a-b"),
            (f"review {run} scribe r1", f"if-review:{run}:scribe:1"),
            (f"review {run} scribe r2", f"if-review:{run}:scribe:2")])
        self.assertEqual(len(self.hermes()["cards"]), 4)
        self.assertEqual(len(self.hermes()["keys"]), 4)

    def test_other_run_makes_another_card(self):
        self.assertEqual(self.review("auditor").returncode, 0)
        self.ok("review-card", "--role", "auditor", "--run", "2026-12-02-next", "--brief-file",
                str(self.brief))
        self.assertEqual(len(self.hermes()["cards"]), 2)


class OwnerTest(CardExtras, CardsTest):
    """A project that another machine owns (contract 12.20)."""

    REFUSAL = "cards.py: owner: this project is owned by machine 'thebeast'; run its cards there\n"

    def setUp(self):
        super().setUp()
        self.local = self.project / ".issue-flow.hermes.local.json"
        self.own("thebeast")

    def own(self, owner):
        self.local.write_text(json.dumps({"board": BOARD, "owner": owner}))

    def writing_commands(self):
        brief, sha = str(self.brief), git(self.project, "rev-parse", "origin/main")
        launch = ("launch", "--issue", "19", "--slug", "demo", "--base", "origin/main", "--brief-file", brief)
        check = ("check", "--issue", "19", "--head-sha", sha, "--brief-file", brief)
        card = ("--issue", "19", "--card", "t_review01")
        return [
            launch, launch + ("--fix",), launch + ("--design",), check, check + ("--second",),
            ("rework", *card, "--findings-file", brief),
            ("checkpoint", *card, "--remaining", "x"),
            ("escalate", *card, "--reason", "x"),
            ("step-up", *card, "--reason", "x"),
            ("answer", *card, "--text-file", brief),
            ("finish", *card),
            ("verify", "--issue", "19", "--sha", sha, "--url", "do the work", "--brief-file", brief),
            ("review-card", "--role", "auditor", "--run", "2026-12-25-demo", "--brief-file", brief),
        ]

    def test_every_writing_command_is_refused_before_any_call(self):
        self.add_card()
        state = self.hermes()
        trees = git(self.project, "worktree", "list")
        refs = git(self.project, "for-each-ref")
        for command in self.writing_commands():
            for board in (BOARD, None):
                with self.subTest(command=command, board=board):
                    result = self.cli(*command, board=board)
                    self.assertEqual((result.returncode, result.stdout, result.stderr), (1, "", self.REFUSAL))
        self.assertEqual(self.hermes_calls(), [])
        self.assertEqual(self.gh_calls(), [])
        self.assertEqual(self.hermes(), state)
        self.assertEqual(git(self.project, "worktree", "list"), trees)
        self.assertEqual(git(self.project, "for-each-ref"), refs)

    def test_the_refused_list_names_every_command_but_three(self):
        parser = load_cards().build_parser()
        names = set(next(a for a in parser._actions if a.dest == "command").choices)
        self.assertEqual(names - {c[0] for c in self.writing_commands()},
                         {"block-reason", "check-verdict", "verify-verdict"})

    def test_block_reason_and_the_two_verdicts_still_work(self):
        blocked = self.add_card("t_blocked", status="blocked")
        done = self.add_card("t_done", status="done")
        self.patch_card(blocked, runs=[{"outcome": "blocked", "summary": "waiting"}])
        self.patch_card(done, runs=[{"outcome": "completed", "summary": "ok", "metadata": {"v": 1}}])
        self.assertEqual(self.ok("block-reason", "--card", blocked),
                         {"card": blocked, "reason": "waiting", "verdict": None})
        self.assertEqual(self.ok("check-verdict", "--issue", "19", "--card", done),
                         {"card": done, "issue": 19, "verdict": {"v": 1}, "summary": "ok"})
        self.assertEqual(self.ok("verify-verdict", "--card", done),
                         {"card": done, "verdict": {"v": 1}, "summary": "ok"})

    def test_the_owner_local_is_not_refused(self):
        self.own("local")
        self.assertEqual(self.launch().returncode, 0)


if __name__ == "__main__":
    unittest.main()
