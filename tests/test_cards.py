"""Tests for skills/issue-flow-pm/scripts/cards.py.

Real temporary git repositories with a local bare `origin`; a fake `gh` and a fake `hermes`
(tests/fixtures) keep their state in JSON files and log every call. No test uses the
network, the real forge CLIs, `hermes`, or a real Kanban board.
"""

import contextlib
import importlib.util
import io
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import textwrap
import time
import unittest
from pathlib import Path
from unittest import mock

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
        # A PM session has the home of its profile. The real one must not be in reach of a test.
        self.hermes_root = self.work / "hermes-root"
        self.env["HERMES_HOME"] = str(self.hermes_root / "profiles" / "if-pm")

    # state helpers
    def write_settings(self, **keys):
        data = {"pluginVersion": "0", **{k: v for k, v in keys.items() if v}}
        (self.project / ".issue-flow.hermes.json").write_text(json.dumps(data))

    def set_gh(self, **state):
        self.gh_state.write_text(json.dumps(state))

    def write_check_brief(self, sha=None, criteria="  1. the demo works\n"):
        sha = sha or git(self.project, "rev-parse", "origin/main")
        self.brief.write_text(f"headSha:      {sha}\ncriteria:\n{criteria}")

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

    # contract 12.114: each label of the issue, and the one after the missing comment is there.
    LABELS = ((["status:ready"], ["status:in-progress"]), ([], ["status:in-progress"]),
              (["status:in-progress"], ["status:in-progress"]),
              (["status:in-review"], ["status:in-review"]),
              (["status:needs-feedback"], ["status:needs-feedback"]))

    def assert_only_the_comment(self, argv, comment, labels):
        """The command adds the comment and sets the label. It changes nothing else.

        `labels` has the labels after the command. Return the output of the command.
        """
        before = self.gh()
        board, trees = self.hermes(), git(self.project, "worktree", "list")
        self.hermes_log.unlink(missing_ok=True)
        out = self.ok(*argv)
        self.assertEqual([c["body"] for c in self.gh()["comments"]],
                         [*(c["body"] for c in before["comments"]), comment])
        self.assertEqual(self.gh()["labels"], labels)
        self.assertEqual(self.hermes_writes(), [])
        self.assertEqual((self.hermes(), git(self.project, "worktree", "list")), (board, trees))
        return out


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
        argv = self.hermes_writes()[0]
        self.assertEqual(argv[1], "T")
        self.assertEqual(argv[-3:], ["--max-runtime", "2h", "--json"])

    def test_a_rerun_after_each_failed_step_makes_one_card_and_one_comment(self):
        # contract 12.113: such a launch has a card and no trace on the issue.
        for status in ("ready", "running", "review", "blocked"):
            for failed in ("issue edit", "issue comment"):
                with self.subTest(status=status, failed=failed):
                    self.set_hermes(cards={}, keys={})
                    self.set_gh(labels=["status:ready"], comments=[], fail_on=failed)
                    self.assertEqual(self.launch().returncode, 1)
                    self.assertEqual(self.gh()["comments"], [])
                    self.set_status("t_00000001", status)
                    self.set_gh(**{**self.gh(), "fail_on": None})
                    result = self.launch()
                    self.assertEqual(result.returncode, 0, result.stderr)
                    self.assertEqual(json.loads(result.stdout), {
                        "card": "t_00000001", "issue": 19, "branch": BRANCH,
                        "worktree": str(self.project / ".worktrees" / "worker_19"),
                        "baseSha": git(self.project, "rev-parse", "origin/main"), "model": None})
                    self.assertEqual(list(self.hermes()["cards"]), ["t_00000001"])
                    self.assertEqual([c["body"] for c in self.gh()["comments"]],
                                     ["worker launched: t_00000001"])
                    self.assertEqual(self.gh()["labels"], ["status:in-progress"])

    def test_a_rerun_writes_only_the_missing_comment_for_each_open_card(self):
        argv = ["launch", "--issue", "19", "--slug", "demo", "--base", "origin/main",
                "--brief-file", str(self.brief), "--tier", "standard"]
        first = self.ok(*argv)
        for status in ("ready", "running", "review", "blocked"):
            for labels, after in self.LABELS:
                with self.subTest(status=status, labels=labels):
                    self.set_status("t_00000001", status)
                    self.set_gh(labels=labels, comments=[])
                    self.assertEqual(self.assert_only_the_comment(
                        argv, "worker launched: t_00000001", after), first)

    def test_goes_on_with_the_card_of_another_key(self):
        # `create` would not find this card by its key, and a second worker would start.
        tree = self.project / ".worktrees" / "worker_19"
        git(self.project, "worktree", "add", "-q", "-b", BRANCH, str(tree), "origin/main")
        base = git(self.project, "rev-parse", "origin/main")
        git(tree, "commit", "-q", "--allow-empty", "-m", "the work of the card")
        for status in ("ready", "running"):
            with self.subTest(status=status):
                self.add_card("t_other", status, assignee="if-worker", body=self.brief.read_text(),
                              model_override="m-card", provider_override="p-card")
                self.set_gh(labels=["status:ready"], comments=[])
                out = self.assert_only_the_comment(
                    ["launch", "--issue", "19", "--slug", "demo", "--base", "origin/main",
                     "--brief-file", str(self.brief), "--tier", "standard"],
                    "worker launched: t_other", ["status:in-progress"])
                self.assertEqual(out, {
                    "card": "t_other", "issue": 19, "branch": BRANCH, "worktree": str(tree),
                    "baseSha": base, "model": "m-card", "provider": "p-card"})

    def test_a_card_whose_branch_is_gone_gets_its_comment_and_no_base(self):
        self.add_card("t_other", "review", assignee="if-worker", body=self.brief.read_text())
        self.set_gh(labels=["status:in-review"], comments=[])
        out = self.assert_only_the_comment(
            ["launch", "--issue", "19", "--slug", "demo", "--base", "origin/main",
             "--brief-file", str(self.brief)], "worker launched: t_other", ["status:in-review"])
        self.assertIsNone(out["baseSha"])

    def test_another_open_card_stops_a_rerun_in_each_order(self):
        for cards in (("t_a", "t_b"), ("t_b", "t_a")):
            with self.subTest(cards=cards):
                self.set_hermes(cards={}, keys={})
                for card in cards:
                    self.add_card(card, "review", assignee="if-worker", body=self.brief.read_text())
                self.set_gh(labels=["status:ready"], comments=[
                    {"author": "pm", "body": "worker launched: t_b",
                     "createdAt": "2026-01-01T00:00:00Z"}])
                self.assert_open("t_b", "review")

    def set_status(self, card, status):
        state = self.hermes()
        state["cards"][card]["task"]["status"] = status
        self.set_hermes(**state)

    def assert_open(self, card, status, *extra):
        """The launch names the open card and changes nothing."""
        before = (self.gh(), self.hermes(), git(self.project, "worktree", "list"))
        result = self.launch(*extra)
        self.assertEqual((result.returncode, result.stdout, result.stderr), (2, "", (
            f"cards.py: launch: issue #19 has the open card {card} in {status}; "
            "send it the answer, or archive it first\n")))
        self.assertEqual((self.gh(), self.hermes(), git(self.project, "worktree", "list")), before)

    def test_a_second_launch_names_the_open_card(self):
        self.assertEqual(self.launch().returncode, 0)
        for status in ("ready", "running", "review", "blocked", "todo", "scheduled", "triage"):
            with self.subTest(status=status):
                self.set_status("t_00000001", status)
                self.assert_open("t_00000001", status)

    def test_refuses_each_open_card_of_another_key(self):
        # Round 3 and a session of a card use other keys, so `create` would make a second card.
        tree = str(self.project / ".worktrees" / "worker_19")
        text = self.brief.read_text()
        for name, task in (
                ("round 3", {"body": f"{text}\nrepairRound: 3 of 3\npreviousCard: t_old\n"}),
                ("a session of a card", {"body": text, "branch_name": None}),
                ("another slug", {"body": text, "branch_name": "issue/19-other",
                                  "workspace_path": "/elsewhere"})):
            for status in ("running", "review", "blocked"):
                with self.subTest(card=name, status=status):
                    self.set_hermes(cards={}, keys={})
                    self.add_card("t_other", status, **{"assignee": "if-worker",
                                                        "workspace_path": tree, **task})
                    self.assert_open("t_other", status)

    def test_a_card_without_a_trace_and_with_another_brief_is_an_open_card(self):
        self.set_gh(labels=["status:ready"], comments=[], fail_on="issue comment")
        self.assertEqual(self.launch().returncode, 1)
        self.brief.write_text("do other work\n")
        self.assert_open("t_00000001", "ready")

    def test_line_ends_at_the_end_make_no_other_brief(self):
        # contract 12.115: a PM that writes the brief again from the card can lose or add them.
        argv = ["launch", "--issue", "19", "--slug", "demo", "--base", "origin/main",
                "--brief-file", str(self.brief), "--tier", "standard"]
        first = self.ok(*argv)
        ends = ("", "\n", "\n\n", "\r\n")
        for body in ends:
            for brief in ends:
                with self.subTest(body=body, brief=brief):
                    self.set_task_body("t_00000001", f"do the\nwork{body}")
                    self.brief.write_bytes(f"do the\nwork{brief}".encode())
                    self.set_gh(labels=["status:ready"], comments=[])
                    self.assertEqual(self.assert_only_the_comment(
                        argv, "worker launched: t_00000001", ["status:in-progress"]), first)

    def test_each_other_difference_makes_another_brief(self):
        self.assertEqual(self.launch().returncode, 0)
        self.set_task_body("t_00000001", "do the\nwork\n")
        self.set_gh(labels=["status:ready"], comments=[])
        for brief in ("do the\nwork \n", "do the\nwork\n ", "do the\nwork\nmore\n", "\ndo the\nwork\n",
                      "do the\n\nwork\n", "do the work\n"):
            with self.subTest(brief=brief):
                self.brief.write_text(brief)
                self.assert_open("t_00000001", "ready")

    def set_task_body(self, card, body):
        state = self.hermes()
        state["cards"][card]["task"]["body"] = body
        self.set_hermes(**state)

    def test_a_finished_card_and_a_card_of_another_issue_do_not_count(self):
        for status in ("done", "archived"):
            self.add_card(f"t_{status}", status, assignee="if-worker")
        self.add_card("t_190", "running", assignee="if-worker", branch_name="issue/190-x",
                      workspace_path=str(self.project / ".worktrees" / "worker_190"))
        self.add_card("t_check", "running", assignee="if-checker", branch_name=None,
                      workspace_path=str(self.project / ".worktrees" / "check_19"))
        self.add_card("t_fix", "review", assignee="if-worker", branch_name="fix/19-ci",
                      workspace_path=str(self.project / ".worktrees" / "fix_19_ci"))
        self.assertEqual(self.launch().returncode, 0)

    def test_the_trace_of_a_stranger_does_not_end_a_launch(self):
        self.set_gh(labels=["status:ready"], comments=[], fail_on="issue comment")
        self.assertEqual(self.launch().returncode, 1)
        self.set_gh(labels=["status:ready"], permissions={"out": "read"}, comments=[
            {"author": "out", "body": "worker launched: t_00000001",
             "createdAt": "2026-01-01T00:00:00Z"}])
        self.assertEqual(self.launch().returncode, 0)
        self.assertEqual(len(self.gh()["comments"]), 2)

    def test_a_trace_whose_author_cannot_be_looked_up_stops_the_launch(self):
        self.assertEqual(self.launch().returncode, 0)
        self.set_gh(**{**self.gh(), "permissions": {"bot": None}})
        before = (self.gh(), self.hermes())
        result = self.launch()
        self.assertEqual((result.returncode, result.stdout, result.stderr), (1, "", (
            "trusted_text: no permission for bot: gh failed with HTTP 404\n"
            "cards.py: forge: the access of bot could not be read, so the comment \"worker "
            "launched: t_00000001\" cannot be counted; run the same command again\n")))
        self.assertEqual((self.gh(), self.hermes()), before)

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

    def assert_no_model(self, tier, key):
        result = self.launch("--tier", tier)
        self.assertEqual((result.returncode, result.stdout, result.stderr),
                         (1, "", f"cards.py: model: tier {tier} needs {key} in "
                                 ".issue-flow.hermes.json\n"))
        self.assertEqual(self.hermes_calls(), [])
        self.assertEqual(self.gh_calls(), [])
        self.assertFalse((self.project / ".worktrees").exists())

    def test_light_tier_without_a_key_is_an_error(self):
        self.assert_no_model("light", "modelLight")

    def test_standard_tier_without_a_settings_file_is_an_error(self):
        (self.project / ".issue-flow.hermes.json").unlink()
        self.assert_no_model("standard", "modelStandard")

    def test_no_tier_and_no_model_adds_no_model_flag(self):
        (self.project / ".issue-flow.hermes.json").unlink()
        out = json.loads(self.launch().stdout)
        self.assertIsNone(out["model"])
        self.assertNotIn("--model", self.hermes_writes()[0])

    def test_light_tier_maps_to_model_light(self):
        self.write_settings(modelLight="m-light")
        self.ok("launch", "--issue", "19", "--slug", "demo", "--base", "origin/main",
                "--brief-file", str(self.brief), "--tier", "light")
        argv = self.hermes_writes()[0]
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

    def test_recovery_launches_from_the_verified_start_without_a_worker_ref(self):
        for branch, task, flags in ((BRANCH, "worker_19", []), ("fix/19-demo", "fix_19_demo", ["--fix"])):
            with self.subTest(branch=branch):
                self.setUp()
                tree = self.project / ".worktrees" / task
                head = git(self.project, "rev-parse", "origin/main")
                prep = subprocess.run([sys.executable, str(SCRIPT.parent / "worktree.py"), "create", "--project",
                                       str(self.project), "--task", task, "--branch", branch, "--base", "origin/" + branch,
                                       "--before-first-commit", "origin/main"], capture_output=True, text=True)
                self.assertEqual(prep.returncode, 0, prep.stderr)
                self.assertEqual(json.loads(prep.stdout), {"path": str(tree), "branch": branch, "base_sha": head})
                out = self.ok("launch", *flags, "--issue", "19", "--slug", "demo", "--base", head,
                              "--brief-file", str(self.brief), "--tier", "standard")
                self.assertEqual(out, {"card": "t_00000001", "issue": 19, "branch": branch, "worktree": str(tree),
                                       "baseSha": head, "model": "m-std"})
                self.assertEqual(git(tree, "rev-parse", "HEAD"), head)

    def test_recovery_keeps_a_dirty_fix_tree_then_advances_the_clean_tree(self):
        branch = "fix/19-demo"
        tree = self.project / ".worktrees" / "fix_19_demo"
        git(self.project, "worktree", "add", "-b", branch, str(tree))
        git(self.project, "commit", "--allow-empty", "-m", "published")
        git(self.project, "push", "origin", "HEAD:refs/heads/" + branch)
        args = ("--fix", "--base", "origin/" + branch, "--tier", "standard")
        (tree / "note").write_text("keep")
        result = self.launch(*args)
        self.assertEqual((result.returncode, result.stdout, result.stderr), (1, "",
            f"cards.py: worktree: worktree.py: {tree} has changes; save them before recovery\n"))
        self.assertEqual((self.hermes_writes(), (tree / "note").read_text()), ([], "keep"))
        (tree / "note").rename(self.work / "saved")
        head = git(self.project, "rev-parse", "HEAD")
        self.assertEqual(json.loads(self.launch(*args).stdout), {"card": "t_00000001", "issue": 19,
                         "branch": branch, "worktree": str(tree), "baseSha": head, "model": "m-std"})
        self.assertEqual(git(tree, "rev-parse", "HEAD"), head)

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
    def setUp(self):
        super().setUp()
        self.write_check_brief()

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
        self.assertEqual(self.hermes_calls(), [["list", "--json", "--archived"], [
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
                               "summary": "ok", "scratchRemoved": False,
                               "warnings": [f"the summary of check card {card} is not the neutral "
                                            "text of 12.53; a later check can read it"]})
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
        self.write_check_brief(second)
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
    def setUp(self):
        super().setUp()
        self.write_check_brief()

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
            {"outcome": "completed", "summary": "Check done. The verdict is in the metadata.",
             "metadata": {"verdict": "pass", "criteria": [1, 2]}}]
        self.set_hermes(**state)
        out = self.ok("check-verdict", "--issue", "19", "--card", card)
        self.assertEqual(out, {"card": card, "issue": 19,
                               "verdict": {"verdict": "pass", "criteria": [1, 2]},
                               "summary": "Check done. The verdict is in the metadata.",
                               "scratchRemoved": False})
        self.assertFalse((self.project / ".worktrees" / "check_19").exists())
        self.assertNotIn("check_19", git(self.project, "worktree", "list"))


class CheckSummaryTest(CardsTest):
    """Contract 12.53: a summary with a result is visible to a later check, so the PM hears of it."""

    def finished(self, card, **run):
        self.add_card(card, status="done")
        state = self.hermes()
        state["cards"][card]["runs"] = [{"outcome": "completed", **run}]
        self.set_hermes(**state)
        return self.ok("check-verdict", "--issue", "19", "--card", card)

    def test_another_summary_gives_a_warning(self):
        summary = "check #19 @6cd0f9d: 7 criteria met, 0 unmet, 0 unclear"
        self.assertEqual(self.finished("t_a", summary=summary), {
            "card": "t_a", "issue": 19, "verdict": None, "summary": summary,
            "scratchRemoved": False,
            "warnings": ["the summary of check card t_a is not the neutral text of 12.53; "
                         "a later check can read it"]})

    def test_the_neutral_summary_and_no_summary_give_no_warning(self):
        for card, summary in (("t_a", "Check done. The verdict is in the metadata."),
                              ("t_b", None), ("t_c", "")):
            with self.subTest(summary=summary):
                self.assertEqual(self.finished(card, summary=summary), {
                    "card": card, "issue": 19, "verdict": None, "summary": summary or None,
                    "scratchRemoved": False})


class ReworkTest(CardsTest):
    """`rework --conflict`: a run that is no repair round (12.110). `RoundCase` has the rounds."""

    def setUp(self):
        super().setUp()
        self.findings = self.work / "findings.md"
        self.findings.write_text("1. fix the thing\n")

    def rework(self, card):
        return self.cli("rework", "--conflict", "--issue", "19", "--card", card,
                        "--findings-file", str(self.findings))

    def test_requeues_a_card_in_review(self):
        card = self.add_card(model_override="m-std")
        out = self.ok("rework", "--conflict", "--issue", "19", "--card", card, "--findings-file",
                      str(self.findings))
        self.assertEqual(out, {"card": card, "issue": 19, "requeued": True})
        self.assertEqual(self.hermes_writes(), [
            ["comment", card, "1. fix the thing"],
            ["reopen-review", card, "--reason", "merge conflict"]])
        self.assertEqual(self.gh_writes(), [])

    def test_exits_2_unless_review_or_blocked(self):
        for command in (["rework"], ["rework", "--conflict"]):
            card = self.add_card(status="running")
            result = self.cli(*command, "--issue", "19", "--card", card, "--findings-file",
                              str(self.findings))
            self.assertEqual((result.returncode, result.stderr), (
                2, f"cards.py: show: card {card} is running; expected review or blocked\n"))
            self.assertEqual((self.hermes_writes(), self.gh_writes()), ([], []))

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

    def trace(self, k, card, runs, text="finish the tests", branch=BRANCH):
        return (f"checkpoint {k}: {text}, replacement spawned\n\ncard: {card}\nbranch: {branch}\n"
                f"runs: {runs}")

    def set_comments(self, *bodies):
        self.set_gh(labels=[], comments=[
            {"author": "bot", "body": body, "createdAt": f"2026-01-01T00:00:0{i}Z"}
            for i, body in enumerate(bodies)])

    def bodies(self):
        return [c["body"] for c in self.gh()["comments"]]

    def came_back(self, card):
        """The card ran once more, and its worker returned."""
        state = self.hermes()
        state["cards"][card]["task"]["status"] = "review"
        state["cards"][card]["runs"].append({"profile": "if-worker", "outcome": "review"})
        self.set_hermes(**state)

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
        self.assertEqual(self.gh()["comments"][-1]["body"], self.trace(3, card, 0))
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
        self.set_comments(self.trace(1, card, 0, "x"))
        out = self.ok("checkpoint", "--issue", "19", "--card", card, "--remaining", "x")
        self.assertEqual(out["k"], 1)
        self.assertEqual(len(self.gh()["comments"]), 1)

    def test_a_checkpoint_that_stops_three_times_counts_once(self):
        # Contract 12.123. The card has its comment, and it did not run.
        card = self.add_card()
        for text in ("finish the tests", "finish the tests", "other words"):
            self.set_hermes(**{**self.hermes(),
                               "failOn": f"reopen-review {card} --reason checkpoint 1"})
            result = self.checkpoint(card, text)
            self.assertEqual((result.returncode, result.stderr), (
                1, "cards.py: reopen-review: fake hermes: the board is locked\n"))
            self.assertEqual(self.bodies(), [self.trace(1, card, 0)])
        self.assertEqual(self.ok("checkpoint", "--issue", "19", "--card", card, "--remaining",
                                 "finish the tests"), {"card": card, "issue": 19, "k": 1})
        self.assertEqual(self.bodies(), [self.trace(1, card, 0)])
        self.assertEqual(self.hermes()["cards"][card]["task"]["status"], "ready")
        # The worker ran and hit its budget again with the same rest: this is a new checkpoint.
        self.came_back(card)
        self.assertEqual(self.ok("checkpoint", "--issue", "19", "--card", card, "--remaining",
                                 "finish the tests")["k"], 2)
        self.assertEqual(self.bodies(), [self.trace(1, card, 0), self.trace(2, card, 1)])

    def test_a_comment_that_is_not_of_this_run_of_this_card_is_finished(self):
        for body in ("checkpoint 1: finish the tests, replacement spawned",  # an older version
                     self.trace(1, "t_old", 1), self.trace(1, "t_review01", 0)):
            with self.subTest(body=body):
                self.set_hermes(cards={}, keys={})
                card = self.add_card()
                self.came_back(card)
                self.set_comments(body)
                self.assertEqual(self.ok("checkpoint", "--issue", "19", "--card", card,
                                         "--remaining", "finish the tests")["k"], 2)
                self.assertEqual(self.bodies(), [body, self.trace(2, card, 1)])

    def test_a_fix_worker_goes_on_after_a_later_checkpoint_of_another_one(self):
        # Both have the same tracking issue.
        card = self.add_card(branch_name="fix/19-ci")
        before = [self.trace(1, card, 0, branch="fix/19-ci"),
                  self.trace(2, "t_other", 0, branch="fix/19-other")]
        self.set_comments(*before)
        self.assertEqual(self.ok("checkpoint", "--issue", "19", "--card", card, "--remaining",
                                 "finish the tests")["k"], 1)
        self.assertEqual(self.bodies(), before)

    def of_two_branches(self, own):
        """Two checkpoints of another branch, one without a line `branch: `, and one of `own`."""
        return [self.trace(1, "t_other", 0, branch="fix/19-other"),
                self.trace(2, "t_other", 1, branch="fix/19-other"),
                "checkpoint 3: finish the tests, replacement spawned",
                self.trace(1, "t_old", 0, branch=own)]

    def test_a_fix_worker_counts_only_the_checkpoints_of_its_branch(self):
        # Contract 12.138. A card that a session of a card made has its branch only in the brief.
        for fields in ({"branch_name": "fix/19-ci"},
                       {"branch_name": None, "body": "branch: fix/19-ci"}):
            with self.subTest(fields=fields):
                self.set_hermes(cards={}, keys={})
                card = self.add_card(**fields)
                before = self.of_two_branches("fix/19-ci")
                self.set_comments(*before)
                self.assertEqual(self.ok("checkpoint", "--issue", "19", "--card", card, "--remaining",
                                         "finish the tests"), {"card": card, "issue": 19, "k": 2})
                self.assertEqual(self.bodies(), [*before, self.trace(2, card, 0, branch="fix/19-ci")])

    def test_a_fix_worker_counts_no_comment_without_a_number(self):
        # Contract 12.138. For a member, such a comment counts as before.
        for branch, k in (("fix/19-ci", 2), (BRANCH, 4)):
            with self.subTest(branch=branch):
                self.set_hermes(cards={}, keys={})
                card = self.add_card(branch_name=branch)
                before = [f"checkpoint discussion: is the limit right?\n\nbranch: {branch}",
                          f"checkpoint 1 has a gap\n\nbranch: {branch}",
                          self.trace(1, "t_old", 0, branch=branch)]
                self.set_comments(*before)
                self.assertEqual(self.ok("checkpoint", "--issue", "19", "--card", card, "--remaining",
                                         "finish the tests"), {"card": card, "issue": 19, "k": k})
                self.assertEqual(self.bodies(), [*before, self.trace(k, card, 0, branch=branch)])

    def test_a_member_counts_each_checkpoint_of_its_issue(self):
        card = self.add_card()
        before = self.of_two_branches(BRANCH)
        self.set_comments(*before)
        self.assertEqual(self.ok("checkpoint", "--issue", "19", "--card", card, "--remaining",
                                 "finish the tests"), {"card": card, "issue": 19, "k": 5})
        self.assertEqual(self.bodies(), [*before, self.trace(5, card, 0)])

    def test_a_line_of_a_stranger_does_not_count(self):
        card = self.add_card()
        self.set_gh(labels=[], permissions={"out": "read"}, comments=[
            {"author": "out", "body": f"checkpoint {k}: x, replacement spawned",
             "createdAt": f"2026-01-01T00:00:0{k}Z"} for k in (1, 2, 3)])
        out = self.ok("checkpoint", "--issue", "19", "--card", card, "--remaining", "x")
        self.assertEqual(out, {"card": card, "issue": 19, "k": 1})


class EscalateTest(CardsTest):
    TRACE = f"escalated: too hard\n\ncard: t_review01\nbranch: {BRANCH}"

    def escalate(self, card, *extra):
        return self.cli("escalate", "--issue", "19", "--card", card, "--reason", "too hard",
                        *extra)

    def test_a_line_of_a_stranger_is_no_escalation(self):
        card = self.add_card()
        self.set_gh(labels=[], permissions={"out": "read"}, comments=[
            {"author": "out", "body": "escalated: by a stranger", "createdAt": "2026-01-01T00:00:00Z"}])
        self.assertEqual(self.ok("escalate", "--issue", "19", "--card", card, "--reason", "too hard"),
                         {"card": card, "issue": 19, "model": "m-strong", "requeued": True})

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
        self.set_gh(labels=[], comments=[{"author": "pm", "body": f"{self.TRACE}\nruns: 0",
                                          "createdAt": "2026-01-01T00:00:00Z"}])
        self.ok("escalate", "--issue", "19", "--card", card, "--reason", "too hard")
        self.assertEqual(self.gh_writes(), [])
        self.assertEqual([c[0] for c in self.hermes_writes()],
                         ["set-model", "comment", "reopen-review"])
        # The strong attempt came back to review: the same call is now a second escalation.
        state = self.hermes()
        state["cards"][card]["task"]["status"] = "review"
        state["cards"][card]["runs"].append({"profile": "if-worker", "outcome": "review"})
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
        self.assertEqual(self.gh()["comments"][0]["body"], f"{self.TRACE}\nruns: 0")
        self.assertEqual(self.hermes()["cards"][card]["task"]["model_override"], "m-strong")
        self.assertEqual(self.gh()["labels"], ["status:ready"])

    def test_from_blocked_uses_unblock(self):
        card = self.add_card(status="blocked", assignee="if-worker")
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

    def set_pr(self):
        self.set_gh(**{**self.gh(), "prs": {"34": {
            "state": "MERGED", "draft": False, "branch": BRANCH, "headSha": "a" * 40,
            "base": "batch/9-x", "mergeSha": "f" * 40}}})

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
                               "status": None, "scratchRemoved": False})
        self.assertEqual(self.local_branch(), "")
        self.assertEqual(self.remote_branch(), "")
        self.assertEqual(self.hermes_writes(), [["complete", self.card, "--summary", "merged ok"]])
        self.assertEqual(self.hermes()["cards"][self.card]["task"]["status"], "done")

    def test_status_ready_is_refused_for_an_issue_that_nobody_accepted(self):
        self.set_gh(labels=["status:in-review"], comments=[], author="out", permissions={"out": "read"})
        result = self.finish("--status", "status:ready")
        self.assertEqual((result.returncode, result.stdout, result.stderr), (
            1, "", "cards.py: forge: issue 19 is not accepted: a person with write access adds status:ready\n"))
        self.assertEqual(self.gh()["labels"], ["status:in-review"])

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
                               "status": None, "scratchRemoved": False})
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
        self.set_pr()
        self.remove_tree()
        out = self.ok("finish", "--issue", "19", "--card", self.card, "--status",
                      "status:batched")
        self.assertEqual(out["status"], "status:batched")
        self.assertEqual(self.gh()["labels"], ["status:batched"])

    def test_safe_on_an_already_done_card_and_on_rerun(self):
        self.set_pr()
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

    def held(self, card):
        """The guard `active_pr` of Hermes: a recent URL with no later handoff event."""
        data = self.hermes()["cards"][card]
        urls = [c["created_at"] for c in data["comments"]
                if "/pull/" in c["body"] and c["created_at"] >= time.time() - 86400]
        handoffs = [e["created_at"] for e in data.get("events", [])
                    if e["kind"] in ("review_reopened", "changes_requested")
                    or (e["kind"] == "assigned" and e["payload"]["assignee"]
                        and e["payload"]["assignee"] != e["payload"]["from"])]
        return bool(urls) and not any(t > max(urls) for t in handoffs)

    def issue_comments(self, *bodies):
        self.set_gh(labels=[], comments=[{"author": "pm", "body": b,
                                          "createdAt": "2026-01-01T00:00:0%dZ" % i}
                                         for i, b in enumerate(bodies)])


class StepUpTest(CardExtras, CardsTest):
    NOTE = ("worker moved to the standard tier: too weak\n\ncard: t_review01\n"
            f"branch: {BRANCH}\nruns: 0")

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
        card = self.add_card(status="blocked", model_override="m-light", assignee="if-worker")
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
        state["cards"][card]["runs"].append({"profile": "if-worker", "outcome": "review"})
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
        card = self.add_card(status="blocked", assignee="if-worker")
        out = self.ok("answer", "--issue", "19", "--card", card, "--text-file", str(self.text))
        self.assertEqual(out, {"card": card, "issue": 19, "requeued": True, "status": None})
        self.assertEqual(self.hermes_writes(), [["comment", card, "use option B"],
                                                ["unblock", card, "--reason", "answered"]])
        self.assertEqual(self.gh_writes(), [])

    def test_applies_status(self):
        card = self.add_card(status="blocked", assignee="if-worker")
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
        card = self.add_card(status="blocked", assignee="if-worker")
        self.text.write_text("z" * 2049)
        self.assertEqual(self.answer(card).returncode, 1)
        self.assertEqual(self.hermes_writes(), [])
        self.text.write_text("z" * 2048)
        self.assertEqual(self.answer(card).returncode, 0)

    def test_rerun_after_failure_before_unblock_does_not_repeat_the_comment(self):
        card = self.add_card(status="blocked", assignee="if-worker")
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

    def test_a_card_in_triage_gives_its_verdict(self):
        # Contract 12.122. Hermes gives the event of the second block another kind.
        reason = {"outcome": "needs-feedback", "question": "which one?"}
        out = {"card": "t_review01", "reason": json.dumps(reason), "verdict": reason}
        for fields in (
                {"runs": [{"outcome": "blocked", "summary": json.dumps(reason)}]},
                {"events": [{"kind": "blocked", "payload": {"reason": "first"}},
                            {"kind": "block_loop_detected",
                             "payload": {"reason": json.dumps(reason)}}]}):
            with self.subTest(fields=list(fields)):
                self.patch_card(self.add_card(status="triage"), **fields)
                self.assertEqual(self.ok("block-reason", "--card", "t_review01"), out)

    def test_exits_2_unless_blocked(self):
        card = self.add_card(status="review")
        result = self.cli("block-reason", "--card", card)
        self.assertEqual((result.returncode, result.stdout, result.stderr), (
            2, "", f"cards.py: show: card {card} is review; expected blocked or triage\n"))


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
        self.assertEqual(self.hermes_writes()[0][1], "T")

    def test_a_rerun_after_a_failed_comment_makes_one_card_and_a_later_one_is_refused(self):
        self.set_gh(labels=[], comments=[], fail_on="issue comment")
        self.assertEqual(self.fix().returncode, 1)
        self.set_gh(labels=[], comments=[])
        self.assertEqual(self.fix().returncode, 0)
        world = (self.gh(), self.hermes())
        self.assertEqual([c["body"] for c in world[0]["comments"]],
                         ["fix worker launched: t_00000001"])
        self.assertEqual(list(world[1]["cards"]), ["t_00000001"])
        result = self.fix()
        self.assertEqual((result.returncode, result.stdout, result.stderr), (2, "", (
            "cards.py: launch: issue #19 has the open card t_00000001 in ready; "
            "send it the answer, or archive it first\n")))
        self.assertEqual((self.gh(), self.hermes()), world)

    def test_goes_on_with_the_card_of_another_key(self):
        tree = self.project / ".worktrees" / "fix_19_demo"
        git(self.project, "worktree", "add", "-q", "-b", self.FIX, str(tree), "origin/main")
        for status in ("ready", "running", "review", "blocked"):
            with self.subTest(status=status):
                self.add_card("t_other", status, assignee="if-worker", branch_name=self.FIX,
                              workspace_path=str(tree), body=self.brief.read_text(),
                              model_override="m-card")
                self.set_gh(labels=["status:ready"], comments=[])
                # The issue is the tracking issue, so its label stays.
                out = self.assert_only_the_comment(
                    ["launch", "--fix", "--issue", "19", "--slug", "demo", "--base", "origin/main",
                     "--brief-file", str(self.brief)], "fix worker launched: t_other",
                    ["status:ready"])
                self.assertEqual(out, {
                    "card": "t_other", "issue": 19, "branch": self.FIX, "worktree": str(tree),
                    "baseSha": git(self.project, "rev-parse", "origin/main"), "model": "m-card"})

    def test_refuses_the_card_of_round_3(self):
        self.brief.write_text("do the work\nrepairRound: 3 of 3\npreviousCard: t_old\n")
        self.add_card("t_other", "running", assignee="if-worker", branch_name=self.FIX,
                      body=self.brief.read_text())
        before = self.gh(), self.hermes()
        result = self.fix()
        self.assertEqual((result.returncode, result.stdout, result.stderr), (2, "", (
            "cards.py: launch: issue #19 has the open card t_other in running; "
            "send it the answer, or archive it first\n")))
        self.assertEqual((self.gh(), self.hermes()), before)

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
                               "status": None, "scratchRemoved": False})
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

    def test_happy_path_names_a_scratch_workspace_and_writes_nothing_on_the_forge(self):
        out = json.loads(self.verify("--tier", "standard").stdout)
        self.assertEqual(out, {"card": "t_00000001", "issue": 19, "sha": self.SHA,
                               "url": self.URL, "model": "m-std"})
        self.assertEqual(self.hermes_writes(), [[
            "create", "verify #19 @0123456", "--assignee", "if-verifier", "--workspace", "scratch",
            "--body-file", str(self.brief), "--skill", "issue-flow-verifier", "--idempotency-key",
            f"if-verify:19:{self.SHA}", "--model", "m-std", "--json"]])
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
                               "summary": "deploy ok", "scratchRemoved": False})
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
                               "status": None, "scratchRemoved": False})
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
            ("merge", *card, "--pr", "34", "--check", "t_check01", "--title", "Add the demo"),
            ("verify", "--issue", "19", "--sha", sha, "--url", "do the work", "--brief-file", brief),
            ("review-card", "--role", "auditor", "--run", "2026-12-25-demo", "--brief-file", brief),
            ("requeue", "--card", "t_review01"), ("quota-switch", "--card", "t_review01"),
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

    def test_the_refused_list_names_every_command_but_five(self):
        parser = load_cards().build_parser()
        names = set(next(a for a in parser._actions if a.dest == "command").choices)
        self.assertEqual(names - {c[0] for c in self.writing_commands()},
                         {"block-reason", "check-verdict", "verify-verdict", "wait", "sweep"})

    def test_requeue_is_refused_for_a_card_that_it_could_free(self):
        card = self.add_card(status="ready", assignee="if-worker")
        state = self.hermes()
        result = self.cli("requeue", "--card", card)
        self.assertEqual((result.returncode, result.stdout, result.stderr), (1, "", self.REFUSAL))
        self.assertEqual((self.hermes_calls(), self.gh_calls()), ([], []))
        self.assertEqual(self.hermes(), state)

    def test_sweep_still_works(self):
        card = self.add_card("t_00000001", "done")
        path = self.hermes_root / "profiles" / "if-worker" / "cache" / "scratch" / f"card-{BOARD}-{card}"
        path.mkdir(parents=True)
        (path / "probe.log").write_text("x" * 10)
        self.assertEqual(self.ok("sweep"), {"removed": [str(path)], "kept": [], "unknown": [],
                                            "freedBytes": 10, "dryRun": False})
        self.assertFalse(path.exists())

    def test_wait_still_works(self):
        done = self.add_card("t_done", status="done", title="#19 demo")
        for board in (BOARD, None):
            with self.subTest(board=board):
                result = self.cli("wait", "--card", done, board=board)
                self.assertEqual((result.returncode, result.stderr), (0, ""))
                self.assertEqual(json.loads(result.stdout), {
                    "reason": "card",
                    "cards": [{"id": done, "status": "done", "title": "#19 demo", "ready": True}],
                    "parked": [], "waited": 0, "seen": ""})
        self.assertEqual(self.hermes_calls(), [["list", "--json", "--archived"]] * 2)
        self.assertEqual(self.gh_calls(), [])

    def test_block_reason_and_the_two_verdicts_still_work(self):
        blocked = self.add_card("t_blocked", status="blocked")
        done = self.add_card("t_done", status="done")
        self.patch_card(blocked, runs=[{"outcome": "blocked", "summary": "waiting"}])
        self.patch_card(done, runs=[{"outcome": "completed", "summary": "ok", "metadata": {"v": 1}}])
        self.assertEqual(self.ok("block-reason", "--card", blocked),
                         {"card": blocked, "reason": "waiting", "verdict": None})
        self.assertEqual(self.ok("check-verdict", "--issue", "19", "--card", done),
                         {"card": done, "issue": 19, "verdict": {"v": 1}, "summary": "ok", "scratchRemoved": False,
                          "warnings": ["the summary of check card t_done is not the neutral text of "
                                       "12.53; a later check can read it"]})
        self.assertEqual(self.ok("verify-verdict", "--card", done),
                         {"card": done, "verdict": {"v": 1}, "summary": "ok", "scratchRemoved": False})

    def test_the_owner_local_is_not_refused(self):
        self.own("local")
        self.assertEqual(self.launch().returncode, 0)


class HoldTest(CardExtras, CardsTest):
    """A project on hold (contract 12.189)."""

    REFUSAL = ("cards.py: hold: this project is on hold: the audit runs. the owner releases it with: "
               "projects.py set --slug widgets --release-hold\n")

    def hold(self):
        (self.project / ".issue-flow.hermes.local.json").write_text(json.dumps(
            {"board": BOARD, "slug": "widgets",
             "hold": {"reason": "the audit runs", "by": "the owner", "since": "2027-01-01T00:00:00Z"}}))

    def test_each_command_that_works_is_refused_before_any_call(self):
        self.hold()
        self.add_card()
        state, refs = self.hermes(), git(self.project, "for-each-ref")
        commands = [c for c in OwnerTest.writing_commands(self) if c[0] != "finish"]
        self.assertLessEqual({"launch", "check", "rework", "answer", "merge"}, {c[0] for c in commands})
        for command in commands:
            with self.subTest(command=command):
                result = self.cli(*command)
                self.assertEqual((result.returncode, result.stdout, result.stderr), (1, "", self.REFUSAL))
        self.assertEqual((self.hermes_calls(), self.gh_calls()), ([], []))
        self.assertEqual((self.hermes(), git(self.project, "for-each-ref")), (state, refs))

    def test_wait_still_runs(self):
        self.hold()
        done = self.add_card("t_done", status="done", title="#19 demo")
        result = self.cli("wait", "--card", done)
        self.assertEqual((result.returncode, result.stderr), (0, ""))
        self.assertEqual(json.loads(result.stdout)["reason"], "card")

    def test_finish_still_runs(self):
        launched = self.ok("launch", "--issue", "19", "--slug", "demo", "--base", "origin/main",
                           "--brief-file", str(self.brief))
        git(Path(launched["worktree"]), "push", "-q", "origin", BRANCH)
        self.hold()
        self.assertEqual(self.ok("finish", "--issue", "19", "--card", launched["card"]),
                         {"card": launched["card"], "issue": 19, "worktreeRemoved": False,
                          "branchDeleted": False, "remoteBranchDeleted": False,
                          "status": None, "scratchRemoved": False})
        self.assertEqual(self.hermes()["cards"][launched["card"]]["task"]["status"], "done")

    def test_without_the_key_a_launch_runs(self):
        (self.project / ".issue-flow.hermes.local.json").write_text(json.dumps({"board": BOARD}))
        self.assertEqual(self.launch().returncode, 0)


class WaitCase(CardExtras, CardsTest):
    """`wait` with a replaced clock and pause: each pause applies the next board change."""

    def setUp(self):
        super().setUp()
        self.module = load_cards()
        self.now = 1000.0
        self.pauses = []
        self.changes = []

    def pause(self, seconds):
        self.pauses.append(seconds)
        if len(self.pauses) > 200:
            raise AssertionError("wait does not end")
        self.now += seconds
        if self.changes:
            self.changes.pop(0)()

    def card(self, cid, status, title, assignee="if-worker"):
        return self.add_card(cid, status, title=title, assignee=assignee)

    def set_task(self, cid, **fields):
        state = self.hermes()
        state["cards"][cid]["task"].update(fields)
        self.set_hermes(**state)

    def remove_card(self, cid):
        state = self.hermes()
        del state["cards"][cid]
        self.set_hermes(**state)

    def fail_looks(self, count):
        state = self.hermes()
        state["failList"] = count
        self.set_hermes(**state)

    def wait(self, *args):
        """Return (exit code, stdout, stderr) of one `wait` in this process."""
        argv = ["--project", str(self.project), "--board", BOARD, "wait", *args]
        out, err, code = io.StringIO(), io.StringIO(), 0
        with mock.patch.dict(os.environ, self.env, clear=True), \
                mock.patch.object(self.module, "clock", lambda: self.now), \
                mock.patch.object(self.module, "pause", self.pause), \
                contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            try:
                self.module.main(argv)
            except SystemExit as stop:
                code = stop.code
        return code, out.getvalue(), err.getvalue()

    def result(self, *args):
        code, out, err = self.wait(*args)
        self.assertEqual((code, err), (0, ""))
        self.assertEqual(len(out.splitlines()), 1)
        return json.loads(out)

    def named(self, cid, status, title, ready):
        return {"id": cid, "status": status, "title": title, "ready": ready}


class WaitTest(WaitCase):
    def test_ends_at_once_for_each_ready_status(self):
        for status in ("review", "blocked", "triage", "done", "archived"):
            with self.subTest(status):
                self.card("t_one", status, "#19 demo")
                self.pauses = []
                self.assertEqual(self.result("--card", "t_one"), {
                    "reason": "card",
                    "cards": [self.named("t_one", status, "#19 demo", True)],
                    "parked": [], "seen": "", "waited": 0})
                self.assertEqual(self.pauses, [])

    def test_ends_when_a_named_card_reaches_each_ready_status(self):
        for status in ("review", "blocked", "triage", "done", "archived"):
            with self.subTest(status):
                self.card("t_one", "running", "#19 demo")
                self.card("t_two", "ready", "#20 demo")
                self.pauses = []
                self.changes = [lambda: None,
                                lambda s=status: self.set_task("t_one", status=s)]
                self.assertEqual(self.result("--card", "t_two", "--card", "t_one"), {
                    "reason": "card",
                    "cards": [self.named("t_two", "ready", "#20 demo", False),
                              self.named("t_one", status, "#19 demo", True)],
                    "parked": [], "seen": "", "waited": 40})
                self.assertEqual(self.pauses, [20, 20])

    def test_the_command_line_prints_one_json_line(self):
        self.card("t_one", "review", "#19 demo")
        self.assertEqual(self.ok("wait", "--card", "t_one"), {
            "reason": "card", "cards": [self.named("t_one", "review", "#19 demo", True)],
            "parked": [], "seen": "", "waited": 0})

    def test_a_card_that_is_not_named_and_not_parked_does_not_end_it(self):
        self.card("t_one", "running", "#19 demo")
        self.card("t_other", "running", "#20 demo")
        self.changes = [lambda: self.set_task("t_other", status="review"),
                        lambda: self.set_task("t_other", status="done"),
                        lambda: self.card("t_new", "blocked", "#21 demo"),
                        lambda: self.remove_card("t_other")]
        self.assertEqual(self.result("--card", "t_one", "--timeout", "100"), {
            "reason": "timeout",
            "cards": [self.named("t_one", "running", "#19 demo", False)],
            "parked": [], "seen": "", "waited": 100})
        self.assertEqual(self.changes, [])

    def parked_result(self, change):
        self.card("t_one", "running", "#19 demo")
        self.changes = [change]
        return self.result("--card", "t_one")

    def assert_parked(self, out, cid, title, before, after, seen):
        self.assertEqual(out, {
            "reason": "parked",
            "cards": [self.named("t_one", "running", "#19 demo", False)],
            "parked": [{"id": cid, "title": title, "from": before, "to": after}],
            "seen": seen, "waited": 20})

    def test_a_new_parked_card_ends_it(self):
        for prefix in ("WILL:", "OPS:", "AIBOX:"):
            with self.subTest(prefix):
                self.set_hermes(cards={}, keys={})
                self.now, self.pauses = 1000.0, []
                out = self.parked_result(
                    lambda p=prefix: self.card("t_park", "blocked", f"{p} a key", assignee=None))
                self.assert_parked(out, "t_park", f"{prefix} a key", None, "blocked",
                                   "t_park:blocked:0")

    def test_a_changed_parked_card_ends_it(self):
        self.card("t_park", "blocked", "WILL: pick a name", assignee=None)
        out = self.parked_result(lambda: self.set_task("t_park", status="ready"))
        self.assert_parked(out, "t_park", "WILL: pick a name", "blocked", "ready",
                           "t_park:ready:0")

    def test_an_archived_parked_card_is_a_changed_card(self):
        self.card("t_park", "blocked", "OPS: restart", assignee=None)
        out = self.parked_result(lambda: self.set_task("t_park", status="archived"))
        self.assert_parked(out, "t_park", "OPS: restart", "blocked", "archived",
                           "t_park:archived:0")

    def test_a_vanished_parked_card_ends_it(self):
        self.card("t_park", "todo", "AIBOX: a model", assignee=None)
        out = self.parked_result(lambda: self.remove_card("t_park"))
        self.assert_parked(out, "t_park", "AIBOX: a model", "todo", None, "")

    def test_a_parked_title_with_an_assignee_is_not_a_parked_card(self):
        self.card("t_one", "running", "#19 demo")
        self.card("t_work", "running", "WILL: a worker card")
        self.changes = [lambda: self.set_task("t_work", status="blocked"),
                        lambda: self.card("t_new", "ready", "OPS: another worker card"),
                        lambda: self.remove_card("t_work")]
        out = self.result("--card", "t_one", "--timeout", "80")
        self.assertEqual((out["reason"], out["parked"]), ("timeout", []))
        self.assertEqual(self.changes, [])

    def test_a_named_card_and_a_parked_card_in_one_look(self):
        self.card("t_one", "running", "#19 demo")

        def both():
            self.set_task("t_one", status="review")
            self.card("t_park", "blocked", "WILL: a key", assignee=None)

        self.changes = [both]
        self.assertEqual(self.result("--card", "t_one"), {
            "reason": "card",
            "cards": [self.named("t_one", "review", "#19 demo", True)],
            "parked": [{"id": "t_park", "title": "WILL: a key", "from": None, "to": "blocked"}],
            "seen": "t_park:blocked:0", "waited": 20})

    def test_the_default_timeout_is_520_and_the_default_interval_is_20(self):
        self.card("t_one", "running", "#19 demo")
        self.assertEqual(self.result("--card", "t_one"), {
            "reason": "timeout",
            "cards": [self.named("t_one", "running", "#19 demo", False)],
            "parked": [], "seen": "", "waited": 520})
        self.assertEqual(self.pauses, [20] * 26)

    def test_the_last_pause_stops_at_the_timeout(self):
        self.card("t_one", "running", "#19 demo")
        out = self.result("--card", "t_one", "--timeout", "25", "--interval", "10")
        self.assertEqual((out["reason"], out["waited"]), ("timeout", 25))
        self.assertEqual(self.pauses, [10, 10, 5])

    def test_one_and_two_failed_looks_do_not_end_it(self):
        self.card("t_one", "running", "#19 demo")
        self.changes = [lambda: self.fail_looks(1), lambda: None,
                        lambda: self.fail_looks(2), lambda: None,
                        lambda: self.set_task("t_one", status="done")]
        self.assertEqual(self.result("--card", "t_one"), {
            "reason": "card", "cards": [self.named("t_one", "done", "#19 demo", True)],
            "parked": [], "seen": "", "waited": 100})

    def test_failed_looks_at_the_start_are_tried_again_past_the_timeout(self):
        self.card("t_one", "running", "#19 demo")
        self.fail_looks(2)
        self.assertEqual(self.result("--card", "t_one", "--timeout", "0"), {
            "reason": "timeout",
            "cards": [self.named("t_one", "running", "#19 demo", False)],
            "parked": [], "seen": "", "waited": 40})

    def test_three_failed_looks_end_it(self):
        self.card("t_one", "running", "#19 demo")
        self.changes = [lambda: self.fail_looks(3)]
        self.assertEqual(self.wait("--card", "t_one"), (
            1, "", "cards.py: wait: the board could not be read three times: "
                   "fake hermes: the board is locked\n"))
        self.assertEqual(self.pauses, [20, 20, 20])

    def test_output_that_is_no_json_list_is_a_failed_look(self):
        self.env["ISSUE_FLOW_HERMES_BIN"] = shutil.which("true")
        self.assertEqual(self.wait("--card", "t_one"), (
            1, "", "cards.py: wait: the board could not be read three times: "
                   "`list --json` printed no JSON list\n"))

    def test_an_unknown_card_is_an_error(self):
        self.card("t_one", "review", "#19 demo")
        self.assertEqual(self.wait("--card", "t_one", "--card", "t_ab12"), (
            1, "", "cards.py: wait: no card t_ab12 on board testboard\n"))
        self.assertEqual(self.pauses, [])

    def test_an_interval_below_1_and_a_timeout_below_0_are_errors(self):
        self.assertEqual(self.wait("--card", "t_one", "--interval", "0"),
                         (1, "", "cards.py: wait: --interval must be 1 or more\n"))
        self.assertEqual(self.wait("--card", "t_one", "--timeout", "-1"),
                         (1, "", "cards.py: wait: --timeout must be 0 or more\n"))
        self.assertEqual(self.hermes_calls(), [])

    def test_makes_no_write(self):
        self.card("t_one", "running", "#19 demo")
        self.changes = [lambda: self.set_task("t_one", status="review")]
        self.result("--card", "t_one")
        self.assertEqual(self.hermes_calls(), [["list", "--json", "--archived"]] * 2)
        self.assertEqual(self.gh_calls(), [])


class WaitSeenTest(WaitCase):
    """contract 12.41: parked cards between two waits."""

    def setUp(self):
        super().setUp()
        self.card("t_one", "running", "#19 demo")
        self.card("t_b", "blocked", "OPS: restart", assignee=None)
        self.card("t_a", "blocked", "WILL: a key", assignee=None)
        self.seen = "t_a:blocked:0,t_b:blocked:0"

    def comment(self, cid, body="use B"):
        comments = self.hermes()["cards"][cid]["comments"]
        self.patch_card(cid, comments=[*comments, {"author": "op", "body": body,
                                                   "created_at": int(time.time())}])

    def outcome(self, seen, parked, after, reason="parked", waited=0):
        return {"reason": reason,
                "cards": [self.named("t_one", "running", "#19 demo", False)],
                "parked": parked, "seen": after, "waited": waited}

    def change(self, cid, title, before, after):
        return {"id": cid, "title": title, "from": before, "to": after}

    def wait_after(self, seen, *args):
        self.pauses = []
        return self.result("--card", "t_one", "--seen", seen, *args)

    def test_seen_holds_each_parked_card_sorted_by_id_with_its_comments(self):
        self.comment("t_b")
        self.assertEqual(self.result("--card", "t_one", "--timeout", "0"), self.outcome(
            None, [], "t_a:blocked:0,t_b:blocked:1", reason="timeout"))

    def test_an_unchanged_board_does_not_end_it(self):
        self.assertEqual(self.wait_after(self.seen, "--timeout", "40"), self.outcome(
            self.seen, [], self.seen, reason="timeout", waited=40))

    def test_a_status_change_between_two_waits_ends_it_at_the_first_look(self):
        self.set_task("t_a", status="ready")
        self.assertEqual(self.wait_after(self.seen), self.outcome(
            self.seen, [self.change("t_a", "WILL: a key", "blocked", "ready")],
            "t_a:ready:0,t_b:blocked:0"))
        self.assertEqual(self.pauses, [])

    def test_a_new_comment_between_two_waits_ends_it_at_the_first_look(self):
        self.comment("t_b")
        self.assertEqual(self.wait_after(self.seen), self.outcome(
            self.seen, [self.change("t_b", "OPS: restart", "blocked", "blocked")],
            "t_a:blocked:0,t_b:blocked:1"))
        self.assertEqual(self.pauses, [])

    def test_a_new_comment_during_one_wait_ends_it(self):
        self.changes = [lambda: self.comment("t_a")]
        self.assertEqual(self.result("--card", "t_one"), self.outcome(
            None, [self.change("t_a", "WILL: a key", "blocked", "blocked")],
            "t_a:blocked:1,t_b:blocked:0", waited=20))

    def test_a_card_that_is_not_in_the_text_is_new(self):
        for seen in ("t_b:blocked:0", ""):
            with self.subTest(seen=seen):
                out = self.wait_after(seen)
                new = [self.change("t_a", "WILL: a key", None, "blocked")]
                if not seen:
                    new.insert(0, self.change("t_b", "OPS: restart", None, "blocked"))
                self.assertEqual(out, self.outcome(seen, new, self.seen))

    def test_a_card_that_left_the_parked_cards_ends_it(self):
        self.set_task("t_a", assignee="if-worker")
        self.remove_card("t_b")
        self.assertEqual(self.wait_after(self.seen), self.outcome(
            self.seen, [self.change("t_a", "WILL: a key", "blocked", None),
                        self.change("t_b", None, "blocked", None)], ""))

    def test_the_text_of_one_wait_is_the_baseline_of_the_next(self):
        first = self.result("--card", "t_one", "--timeout", "0")
        self.comment("t_a")
        second = self.wait_after(first["seen"])
        self.assertEqual((second["reason"], second["waited"]), ("parked", 0))
        third = self.wait_after(second["seen"], "--timeout", "0")
        self.assertEqual((third["reason"], third["parked"]), ("timeout", []))

    def test_a_bad_text_is_refused_before_the_first_look(self):
        bad = {
            "card id": ("t_bad-id:blocked:0", "t_bad_id:blocked:0", "t_A:blocked:0",
                        "T_a:blocked:0", "a:blocked:0", "t_:blocked:0", ":blocked:0"),
            "status": ("t_a:bogus:0", "t_a:Blocked:0", "t_a::0"),
            "number": ("t_a:blocked:x", "t_a:blocked:", "t_a:blocked:-1", "t_a:blocked:+1",
                       "t_a:blocked:00", "t_a:blocked:01"),
            "three parts": ("x", "t_a:blocked", "t_a:blocked:0:0"),
            "commas": (",", "t_a:blocked:0,", ",t_a:blocked:0", "t_a:blocked:0,,t_b:blocked:0",
                       "t_a:blocked:0 t_b:blocked:0"),
            "spaces": (" ", "t_a:blocked:0, t_b:blocked:0", "t_a:blocked:0\n"),
            "order": ("t_b:blocked:0,t_a:blocked:0",),
            "each card once": ("t_a:blocked:0,t_a:blocked:0", "t_a:blocked:0,t_a:ready:0"),
        }
        for part, texts in bad.items():
            for text in texts:
                with self.subTest(part=part, text=text):
                    self.assertEqual(self.wait("--card", "t_one", "--seen", text), (
                        1, "", "cards.py: wait: --seen is not a value that wait printed\n"))
        self.assertEqual(self.hermes_calls(), [])

    def test_a_number_of_any_length_is_a_baseline(self):
        # Python refuses to convert a text of more than 4300 digits to a number.
        for number in ("10", "9" * 5000):
            with self.subTest(digits=len(number)):
                seen = f"t_a:blocked:{number},t_b:blocked:0"
                self.assertEqual(self.wait_after(seen), self.outcome(
                    seen, [self.change("t_a", "WILL: a key", "blocked", "blocked")], self.seen))

    def test_a_text_with_each_status_of_a_card_is_a_baseline(self):
        for status in ("triage", "todo", "scheduled", "ready", "running", "blocked", "review",
                       "done", "archived"):
            with self.subTest(status=status):
                seen = f"t_a:{status}:0,t_b:blocked:0"
                out = self.wait_after(seen, "--timeout", "0")
                changed = [] if status == "blocked" else [
                    self.change("t_a", "WILL: a key", status, "blocked")]
                self.assertEqual(out, self.outcome(
                    seen, changed, self.seen, reason="parked" if changed else "timeout"))

    def test_a_show_that_fails_is_a_failed_look(self):
        state = self.hermes()
        state["failOn"] = "show t_a --json"
        self.set_hermes(**state)
        out = self.result("--card", "t_one", "--timeout", "0")
        self.assertEqual((out["seen"], out["waited"]), (self.seen, 20))

    def test_makes_no_write_with_parked_cards(self):
        self.comment("t_a")
        self.wait_after(self.seen)
        self.assertEqual(self.hermes_writes(), [])
        self.assertEqual(self.gh_calls(), [])


PR_FIELDS = "number,state,isDraft,headRefName,headRefOid,baseRefName,mergeCommit"
FINISH_SUMMARY = "sub-merge verified by the PM"


class MemberCase(CardExtras, CardsTest):
    """A member of batch/9-x with an open draft pull request #34 and two green checks.

    The fake forge and the fake `hermes` write one log, so a test sees the order of all calls.
    """

    BASE = "batch/9-x"
    forge = "github"
    reads = (["pr", "view"], ["pr", "list"], ["issue", "view"])

    def setUp(self):
        super().setUp()
        (self.project / ".issue-flow.json").write_text(json.dumps({"forge": {"type": self.forge}}))
        self.env["ISSUE_FLOW_TEA_BIN"] = str(FAKE_GH.parent / "tea")
        self.env["FAKE_HERMES_LOG"] = str(self.gh_log)
        # Git writes each call to this file itself, also a call that fails.
        self.git_log = self.work / "git.log"
        self.env["GIT_TRACE2_EVENT"] = str(self.git_log)
        self.write_settings(secondCheck={"model": "m-2", "provider": "p-2"})
        git(self.project, "push", "-q", "origin", f"HEAD:refs/heads/{self.BASE}")
        self.head = self.commit(BRANCH, "b.txt", "member\n")
        self.trees = [self.project / ".worktrees" / name for name in ("check_19", "check2_19")]
        for tree in self.trees:
            git(self.project, "worktree", "add", "-q", "--detach", str(tree), self.head)
        self.set_gh(labels=["status:in-review", "bug"], comments=[], prs={"34": {
            "state": "OPEN", "draft": True, "branch": BRANCH, "headSha": self.head,
            "base": self.BASE, "mergeSha": None}})
        self.add_card("t_w", "review", title="#19 demo", assignee="if-worker",
                      workspace_path=str(self.work / "gone"))
        self.add_card("t_a", "done", title=f"check #19 @{self.head[:7]}", assignee="if-checker")
        self.add_card("t_b", "done", title=f"check2 #19 @{self.head[:7]}", assignee="if-checker")
        for card in ("t_a", "t_b"):
            self.verdict(card, *["met"] * 5)

    def commit(self, branch, name, text):
        """Push one commit on `branch`, from the start of the repository. Return its SHA."""
        start = git(self.project, "branch", "--show-current")
        git(self.project, "checkout", "-q", "-B", branch)
        (self.project / name).write_text(text)
        git(self.project, "add", name)
        git(self.project, "commit", "-q", "-m", f"change {name}")
        git(self.project, "push", "-q", "-f", "origin", f"{branch}:refs/heads/{branch}")
        sha = git(self.project, "rev-parse", "HEAD")
        git(self.project, "checkout", "-q", start)
        return sha

    def verdict(self, card, *states, **fields):
        self.patch_card(card, runs=[{"metadata": {"headSha": "0" * 40, "criteria": []}}, {
            "metadata": {"headSha": self.head,
                         "criteria": [{"text": "c", "status": s, "evidence": "e"} for s in states],
                         **fields}}])

    def set_task(self, cid, **fields):
        state = self.hermes()
        state["cards"][cid]["task"].update(fields)
        self.set_hermes(**state)

    def set_board(self, **fields):
        self.set_hermes(**{**self.hermes(), **fields})

    def set_forge(self, **fields):
        self.set_gh(**{**self.gh(), **fields})

    def set_pr(self, **fields):
        state = self.gh()
        state["prs"]["34"].update(fields)
        self.set_gh(**state)

    def calls(self):
        """Every call in order: (tool, argv), without the board flags of `hermes`."""
        if not self.gh_log.exists():
            return []
        lines = [json.loads(x) for x in self.gh_log.read_text().splitlines()]
        return [(x["tool"], x["argv"]) if "tool" in x else ("hermes", x["argv"][3:])
                for x in lines]

    def writes(self):
        return [argv for tool, argv in self.calls()
                if not (argv[0] == "show" if tool == "hermes"
                        else argv[:2] in self.reads or argv[0] == "api" and "-X" not in argv)]

    def git_writes(self):
        """Every git call of the command that is not a known read, in order, without `-C <dir>`.

        A failed `push --delete` changes no ref, so a look at the refs does not find it.
        """
        if not self.git_log.exists():
            return []
        events = [json.loads(x) for x in self.git_log.read_text().splitlines()]
        # A `/` in the session id marks a process that git itself started.
        # `trusted_text.py` reads the remotes. That call has no `-C`.
        calls = [e["argv"][3:] for e in events if e["event"] == "start" and "/" not in e["sid"]
                 and e["argv"][1:] != ["remote", "-v"]]
        reads = ("fetch", "merge-tree", "show-ref", "diff", "show", "cat-file", "rev-parse",
                 "merge-base")
        return [argv for argv in calls if argv[0] not in reads]

    def merges(self):
        return [argv for argv in self.writes() if argv[:2] == ["pr", "merge"]]

    def merge(self, *extra, checks=("--check", "t_a", "--check2", "t_b"), title="Add the demo"):
        return self.cli("merge", "--issue", "19", "--card", "t_w", "--pr", "34", *checks,
                        "--title", title, *extra)

    def merged(self, **kw):
        result = self.merge(**kw)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(len(result.stdout.splitlines()), 1)
        return json.loads(result.stdout)

    def output(self, **changes):
        return {"card": "t_w", "issue": 19, "pr": 34, "headSha": self.head, "mergeSha": "f" * 40,
                "base": self.BASE, "criteria": 5, "worktreeRemoved": True, "branchDeleted": True,
                "remoteBranchDeleted": True, "status": "status:batched",
                "scratchRemoved": False, **changes}

    def world(self):
        """All that a refusal must leave alone."""
        return (self.gh(), self.hermes(), git(self.project, "ls-remote", "--heads", "origin"),
                git(self.project, "branch", "--list"), [tree.exists() for tree in self.trees])

    def assert_fails(self, result, message, code=1):
        self.assertEqual((result.returncode, result.stdout, result.stderr),
                         (code, "", f"cards.py: {message}\n"))

    def assert_refused(self, message, code=1, **kw):
        before = self.world()
        self.assert_fails(self.merge(**kw), f"merge: {message}", code)
        self.assertEqual(self.writes(), [])
        self.assertEqual(self.git_writes(), [])
        self.assertEqual(self.world(), before)

    def assert_finished(self):
        self.assertEqual(self.gh()["labels"], ["bug", "status:batched"])
        self.assertEqual(self.hermes()["cards"]["t_w"]["task"]["status"], "done")
        self.assertEqual([tree.exists() for tree in self.trees], [False, False])
        self.assertEqual(git(self.project, "branch", "--list", BRANCH), "")
        self.assertEqual(git(self.project, "ls-remote", "--heads", "origin", BRANCH), "")


class MergeTest(MemberCase):
    ready = ["pr", "ready"]

    def test_recovery_relaunches_a_moved_review_before_c1(self):
        self.set_task("t_w", branch_name=None, workspace_path=None, body=f"branch: {BRANCH}\n")
        verdict = {"outcome": "ready-to-merge", "prNumber": 34, "branch": BRANCH}
        self.patch_card("t_w", runs=[{"metadata": verdict}])
        self.assert_refused("card t_w has the branch none, not a branch of issue #19")
        tree = self.project / ".worktrees" / "worker_19"
        git(self.project, "worktree", "add", str(tree), BRANCH)
        self.assertEqual(self.gh()["prs"]["34"]["headSha"], self.head)
        prep = subprocess.run([sys.executable, str(SCRIPT.parent / "worktree.py"), "create", "--project",
                               str(self.project), "--task", "worker_19", "--branch", BRANCH, "--base", "origin/" + BRANCH],
                              capture_output=True, text=True)
        self.assertEqual(prep.returncode, 0, prep.stderr)
        self.assertEqual(json.loads(prep.stdout), {"path": str(tree), "branch": BRANCH, "base_sha": self.head})
        self.set_task("t_w", status="archived")
        self.brief.write_text(f"branch: {BRANCH}\nbase: origin/{self.BASE}\nAdopt PR #34. Verify the work again.\n")
        out = self.ok("launch", "--issue", "19", "--slug", "demo", "--base", "origin/" + BRANCH,
                      "--brief-file", str(self.brief), "--model", "m-std", "--title", "#19 demo")
        self.assertEqual(out, {"card": "t_00000004", "issue": 19, "branch": BRANCH, "worktree": str(tree),
                               "baseSha": self.head, "model": "m-std"})
        self.assertEqual(git(tree, "rev-parse", "HEAD"), self.head)
        self.set_task(out["card"], status="review")
        self.patch_card(out["card"], runs=[{"metadata": verdict}])
        for check in ("t_a", "t_b"):
            self.verdict(check, *["met"] * 5)
        self.assertEqual(self.ok(
            "merge", "--issue", "19", "--card", out["card"], "--pr", "34", "--check", "t_a", "--check2", "t_b",
            "--title", "Add the demo"), self.output(card=out["card"], worktreeRemoved=False,
                                                   branchDeleted=False, remoteBranchDeleted=False))
        self.assertEqual(self.hermes()["cards"][out["card"]]["task"]["status"], "done")

    def test_merges_a_member_with_two_green_checks(self):
        self.assertEqual(self.merged(), self.output())
        view = ("gh", ["pr", "view", "34", "--json", PR_FIELDS])
        issue = ("gh", ["issue", "view", "19", "--json", "labels,comments,state"])
        self.assertEqual(self.calls(), [
            ("hermes", ["show", "t_w", "--json"]),
            view,
            ("hermes", ["show", "t_a", "--json"]),
            ("hermes", ["show", "t_b", "--json"]),
            ("gh", ["pr", "ready", "34"]),
            ("gh", ["pr", "merge", "34", "--squash", "--match-head-commit", self.head,
                    "--subject", "Add the demo (#34)", "--body", "[skip ci]"]),
            view,
            ("hermes", ["complete", "t_w", "--summary", FINISH_SUMMARY]),
            issue,
            ("gh", ["issue", "edit", "19", "--add-label", "status:batched",
                    "--remove-label", "status:in-review"]),
            issue])
        self.assert_finished()

    def test_cleans_up_with_these_git_calls(self):
        self.merged()
        self.assertEqual(self.git_writes(), [
            ["worktree", "remove", "-f", "-f", str(self.trees[0])],
            ["worktree", "remove", "-f", "-f", str(self.trees[1])],
            ["worktree", "prune"],
            ["branch", "-D", BRANCH],
            ["push", "origin", "--delete", BRANCH]])

    def test_removes_the_scratch_directory_of_the_worker_card(self):
        root = self.hermes_root / "profiles" / "if-worker" / "cache" / "scratch"
        for card in ("t_w", "t_x"):
            (root / f"card-{BOARD}-{card}" / "tmp.a").mkdir(parents=True)
        self.assertEqual(self.merged(), self.output(scratchRemoved=True))
        self.assertEqual([p.name for p in root.iterdir()], [f"card-{BOARD}-t_x"])

    def test_one_check_is_enough_without_second_check(self):
        self.write_settings(modelStandard="m-std")
        self.assertEqual(self.merged(checks=("--check", "t_a")), self.output())
        self.assert_finished()

    def test_reads_a_second_check_that_is_given_without_the_setting(self):
        self.write_settings(modelStandard="m-std")
        self.verdict("t_b", "met", "unmet")
        self.assert_refused("check card t_b has 1 criterion not met: 2 (unmet)")

    def test_does_not_mark_a_ready_pull_request_ready(self):
        self.set_pr(draft=False)
        self.merged()
        self.assertEqual([argv[:2] for argv in self.writes()],
                         [["pr", "merge"], ["complete", "t_w"], ["issue", "edit"]])

    def test_an_epic_branch_is_an_integration_branch(self):
        git(self.project, "push", "-q", "origin", "HEAD:refs/heads/epic/7-y")
        self.set_pr(base="epic/7-y")
        self.assertEqual(self.merged(), self.output(base="epic/7-y"))

    def test_keeps_the_branch_while_the_worktree_is_there(self):
        self.set_task("t_w", workspace_path=str(self.work))
        self.assertEqual(self.merged(), self.output(
            worktreeRemoved=False, branchDeleted=False, remoteBranchDeleted=False))
        self.assertNotEqual(git(self.project, "ls-remote", "--heads", "origin", BRANCH), "")

    # Refusals: the worker card and the pull request
    def test_refuses_a_worker_card_that_is_not_in_review(self):
        for status in ("running", "blocked", "done", "archived"):
            with self.subTest(status=status):
                self.set_task("t_w", status=status)
                self.assert_refused(f"card t_w is {status}, not review", 2)

    def test_refuses_a_branch_of_another_issue_or_of_a_fix(self):
        for branch in ("fix/19-demo", "issue/190-demo", None):
            with self.subTest(branch=branch):
                self.set_task("t_w", branch_name=branch)
                self.assert_refused(f"card t_w has the branch {branch or 'none'}, "
                                    "not a branch of issue #19")

    def test_refuses_a_closed_pull_request(self):
        self.set_pr(state="CLOSED")
        self.assert_refused("pull request #34 is CLOSED, not open")

    def test_refuses_the_pull_request_of_another_branch(self):
        self.set_pr(branch="issue/20-other")
        self.assert_refused("pull request #34 has the branch issue/20-other, not issue/19-demo")

    def test_refuses_a_base_that_is_no_integration_branch(self):
        self.set_pr(base="dev")
        self.assert_refused("pull request #34 goes into dev, not into an integration branch")

    def test_refuses_a_title_that_is_not_one_line(self):
        for title in ("", " ", "one\ntwo"):
            with self.subTest(title=title):
                self.assert_refused("--title must be one line of text", title=title)

    # Refusals: the checks. Each one is tried on the first and on the second check card.
    def each_check(self):
        for card, prefix in (("t_a", "check"), ("t_b", "check2")):
            with self.subTest(card=card):
                saved = self.hermes()
                yield card, f"{prefix} #19 @{self.head[:7]}"
                self.set_hermes(**saved)

    def test_refuses_without_the_second_check(self):
        # Section 12.110 permits one check for a change of texts only. `OneCheckTest` has it.
        self.head = self.commit(BRANCH, "run.py", "print(1)\n")
        self.set_pr(headSha=self.head)
        self.assert_refused("run.py is no text, so this member needs the second check",
                            checks=("--check", "t_a"))

    def test_refuses_a_check_card_that_is_not_done(self):
        for card, _ in self.each_check():
            self.set_task(card, status="running")
            self.assert_refused(f"check card {card} is running, not done", 2)

    def test_refuses_a_card_of_another_role(self):
        for card, _ in self.each_check():
            self.set_task(card, assignee="if-worker")
            self.assert_refused(f"check card {card} belongs to if-worker, not to if-checker")

    def test_refuses_a_check_of_another_issue_or_commit(self):
        for card, title in self.each_check():
            for other in (title.replace("#19", "#20"), title[:-7] + "0000000"):
                self.set_task(card, title=other)
                self.assert_refused(f'check card {card} is not "{title}"')

    def test_refuses_the_same_card_for_both_checks(self):
        self.assert_refused(f'check card t_a is not "check2 #19 @{self.head[:7]}"',
                            checks=("--check", "t_a", "--check2", "t_a"))

    def test_refuses_a_check_card_without_a_verdict(self):
        for card, _ in self.each_check():
            for runs in ([], [{"metadata": None}], [{"metadata": {"headSha": self.head}}],
                         [{"metadata": {"criteria": [{"status": "met"}]}}]):
                self.patch_card(card, runs=runs)
                self.assert_refused(f"check card {card} has no verdict")

    def test_refuses_a_verdict_on_another_commit_or_a_short_sha(self):
        for card, _ in self.each_check():
            for sha in ("1" * 40, self.head[:7]):
                self.verdict(card, "met", headSha=sha)
                self.assert_refused(f"check card {card} names the commit {sha}, "
                                    f"not the head {self.head}")

    def test_refuses_a_verdict_without_criteria(self):
        for card, _ in self.each_check():
            self.verdict(card)
            self.assert_refused(f"check card {card} has no criteria")

    def test_refuses_one_criterion_not_met_in_only_one_check(self):
        for card, _ in self.each_check():
            for state in ("unmet", "unclear"):
                self.verdict(card, "met", "met", state, "met", "met")
                self.assert_refused(f"check card {card} has 1 criterion not met: 3 ({state})")

    def test_names_each_criterion_that_is_not_met(self):
        self.verdict("t_a", "met", "met", "unclear", "met", "unmet")
        self.assert_refused("check card t_a has 2 criteria not met: 3 (unclear), 5 (unmet)")

    def test_a_criterion_without_a_status_is_not_met(self):
        self.verdict("t_a", "met", None)
        self.assert_refused("check card t_a has 1 criterion not met: 2 (no status)")

    def test_refuses_two_checks_with_different_counts(self):
        self.verdict("t_b", *["met"] * 4)
        self.assert_refused("the two checks have 5 and 4 criteria")

    def test_refuses_a_conflict_that_only_the_remote_base_has(self):
        self.commit(self.BASE, "b.txt", "sibling\n")
        git(self.project, "branch", "-D", self.BASE)
        git(self.project, "update-ref", f"refs/remotes/origin/{self.BASE}", "origin/main")
        self.assert_refused(f"pull request #34 conflicts with {self.BASE}")

    # The merge call and the second run
    def test_stops_when_the_merge_call_did_not_merge(self):
        for code in (0, 1):
            with self.subTest(exit=code):
                self.set_forge(merge_does="nothing", merge_exit=code)
                board, refs, trees = self.world()[1], *self.world()[2:5:2]
                self.assert_fails(self.merge(), "merge: pull request #34 is not merged after the "
                                                "merge call; nothing was cleaned up")
                self.assertEqual(self.gh()["labels"], ["status:in-review", "bug"])
                self.assertEqual((self.world()[1], *self.world()[2:5:2]), (board, refs, trees))
        self.assertEqual([argv[:2] for argv in self.writes()],
                         [self.ready, ["pr", "merge"], ["pr", "merge"]])
        self.assertEqual(self.git_writes(), [])

    def test_goes_on_when_the_merge_call_fails_after_the_merge(self):
        self.set_forge(merge_exit=1)
        self.assertEqual(self.merged(), self.output())
        self.assert_finished()

    def test_stops_when_another_commit_was_merged(self):
        self.set_forge(merge_does="other_head")
        board = self.hermes()
        self.assert_fails(self.merge(), f"merge: pull request #34 was merged at {'e' * 40}, not at "
                                        f"the checked commit {self.head}; nothing was cleaned up")
        self.assertEqual(self.gh()["labels"], ["status:in-review", "bug"])
        self.assertEqual(self.hermes(), board)
        self.assertEqual(self.git_writes(), [])
        self.assertNotEqual(git(self.project, "ls-remote", "--heads", "origin", BRANCH), "")

    def assert_second_run(self, message, repair):
        self.assert_fails(self.merge(), message)
        repair()
        self.assertEqual(self.merged(), self.output())
        self.assert_finished()
        self.assertEqual(len(self.merges()), 1)

    def test_second_run_after_a_check_worktree_that_stays(self):
        git(self.project, "worktree", "remove", "-f", str(self.trees[1]))
        self.trees[1].mkdir()
        self.assert_second_run(
            f"remove check worktree: fatal: '{self.trees[1]}' is not a working tree",
            self.trees[1].rmdir)

    def test_second_run_after_a_card_that_does_not_complete(self):
        self.set_board(failComplete=True)
        self.assert_second_run("complete: fake hermes: the board is locked",
                               lambda: self.set_board(failComplete=False))

    def test_second_run_after_a_remote_branch_that_stays(self):
        git(self.bare, "config", "receive.denyDeletes", "true")
        self.assert_second_run(
            f"delete remote branch: error: failed to push some refs to '{self.bare}'",
            lambda: git(self.bare, "config", "receive.denyDeletes", "false"))

    def test_second_run_after_a_label_that_stays(self):
        self.set_forge(fail_on="edit 19")
        self.assert_second_run(self.label_error, lambda: self.set_forge(fail_on=None))

    @property
    def label_error(self):
        return f"forge: {FAKE_GH} issue edit failed: boom"

    def test_a_run_after_a_complete_run_changes_nothing(self):
        self.merged()
        before, count = self.world(), len(self.writes())
        self.assertEqual(self.merged(), self.output())
        self.assertEqual(self.world(), before)
        self.assertEqual(len(self.writes()), count)


class MergeGiteaTest(MergeTest):
    """Every case of MergeTest on Gitea, and the calls of `tea`."""

    forge = "gitea"
    ready = ["pr", "edit"]

    @property
    def label_error(self):
        return f"forge: {FAKE_GH.parent / 'tea'} issues edit failed: boom"

    def test_merges_a_member_with_two_green_checks(self):
        self.assertEqual(self.merged(), self.output())
        repo = "/repos/{owner}/{repo}"
        view = ("tea", ["api", f"{repo}/pulls/34"])
        issue = [("tea", ["api", f"{repo}/issues/19"]),
                 ("tea", ["api", f"{repo}/issues/19/comments"])]
        self.assertEqual(self.calls(), [
            ("hermes", ["show", "t_w", "--json"]),
            view,
            ("hermes", ["show", "t_a", "--json"]),
            ("hermes", ["show", "t_b", "--json"]),
            ("tea", ["pr", "edit", "34", "--ready"]),
            ("tea", ["pr", "merge", "34", "--style", "squash", "--title", "Add the demo (#34)",
                     "--message", "[skip ci]"]),
            view,
            ("hermes", ["complete", "t_w", "--summary", FINISH_SUMMARY]),
            *issue,
            ("tea", ["issues", "edit", "19", "--add-labels", "status:batched",
                     "--remove-labels", "status:in-review"]),
            *issue])
        self.assert_finished()

    def test_does_not_mark_a_ready_pull_request_ready(self):
        self.set_pr(draft=False)
        self.merged()
        self.assertEqual([argv[:2] for argv in self.writes()],
                         [["pr", "merge"], ["complete", "t_w"], ["issues", "edit"]])

    def test_second_run_when_the_branch_is_gone(self):
        # Gitea then gives refs/pull/34/head as the `ref` of the head.
        self.set_forge(fail_on="edit 19")
        self.assert_second_run(self.label_error, lambda: (self.set_forge(fail_on=None),
                                                          self.set_pr(gone=True)))


class FinishBatchedTest(MemberCase):
    """`finish --status status:batched` needs a merged pull request; the other forms do not."""

    def finish(self, *extra):
        return self.cli("finish", "--issue", "19", "--card", "t_w", *extra)

    def assert_finish_refused(self, message):
        before = self.world()
        self.assert_fails(self.finish("--status", "status:batched"), f"finish: {message}")
        self.assertEqual(self.writes(), [])
        self.assertEqual(self.git_writes(), [])
        self.assertEqual(self.world(), before)

    def test_refuses_an_open_and_a_closed_pull_request(self):
        for state in ("OPEN", "CLOSED"):
            with self.subTest(state=state):
                self.set_pr(state=state)
                self.assert_finish_refused(
                    f"pull request #34 of branch issue/19-demo is {state}, not merged")

    def test_refuses_a_branch_without_a_pull_request(self):
        self.set_forge(prs={})
        self.assert_finish_refused("branch issue/19-demo has no pull request")

    def test_refuses_a_card_without_a_branch(self):
        self.set_task("t_w", branch_name=None)
        self.assert_finish_refused("card t_w has no branch")

    def test_finishes_a_member_that_is_merged(self):
        self.set_pr(state="MERGED")
        result = self.finish("--status", "status:batched")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(json.loads(result.stdout), {
            "card": "t_w", "issue": 19, "worktreeRemoved": True, "branchDeleted": True,
            "remoteBranchDeleted": True, "status": "status:batched",
            "scratchRemoved": False})
        self.assertEqual(self.gh()["labels"], ["bug", "status:batched"])

    def test_the_other_forms_do_not_read_the_pull_request(self):
        for extra in ((), ("--status", "status:blocked")):
            with self.subTest(extra=extra):
                self.assertEqual(self.finish(*extra).returncode, 0)
        self.assertEqual([argv for _, argv in self.calls() if argv[0] == "pr"], [])


# contract 12.27: briefs that do not fit, and cards that cannot start
PR_URL = "https://github.com/acme/demo/pull/34"


class GuardCase(CardExtras, CardsTest):
    def assert_fails(self, result, message, code=1):
        self.assertEqual((result.returncode, result.stdout, result.stderr),
                         (code, "", f"cards.py: {message}\n"))


class BriefGuardTest(GuardCase):
    URL = "https://example.invalid/app"
    SHA = "0123456789abcdef0123456789abcdef01234567"

    def commands(self):
        head = ["--issue", "19", "--head-sha", self.SHA]
        return {
            "launch": ["launch", "--issue", "19", "--slug", "demo", "--base", "origin/main"],
            "check": ["check", *head],
            "check --second": ["check", "--second", *head],
            "verify": ["verify", "--issue", "19", "--sha", self.SHA, "--url", self.URL],
            "review-card": ["review-card", "--role", "auditor", "--run", "2026-12-01-demo"],
        }

    def full_brief(self, extra):
        return f"headSha: {self.SHA}\ncriteria:\n  1. the demo works\n{self.URL}\n{extra}\n"

    def assert_refused_by_all(self, text, message):
        self.brief.write_text(text)
        trace = self.work / "git-trace"
        env = dict(self.env, GIT_TRACE2_EVENT=str(trace))
        for name, argv in self.commands().items():
            with self.subTest(command=name, text=text[-40:]):
                self.assert_fails(self.cli(*argv, "--brief-file", str(self.brief), env=env),
                                  message)
                self.assertEqual(self.hermes_calls(), [])
                self.assertEqual(self.gh_calls(), [])
                self.assertFalse(trace.exists())

    def test_refuses_an_empty_brief(self):
        for text in ("", " \n\n"):
            self.assert_refused_by_all(text, "brief: the brief is empty")

    def test_refuses_an_unfilled_placeholder(self):
        for mark in ("__SHA__", "@TITLE@", "__HEAD_SHA2__", "@A_1@"):
            self.assert_refused_by_all(self.full_brief(f"head: {mark}"),
                                       f"brief: the brief has an unfilled placeholder: {mark}")

    def test_accepts_marks_in_backquotes_and_names_that_are_no_placeholder(self):
        self.write_settings(secondCheck={"model": "g-model", "provider": "g-vendor"})
        self.SHA = git(self.project, "rev-parse", "origin/main")
        self.brief.write_text(self.full_brief(
            "Refuse `__SHA__` and `@TITLE@`.\n```\n__SHA__\n@TITLE@\n```\n"
            "``@X@`` __init__ @staticmethod a@b.com _______"))
        for name, argv in self.commands().items():
            with self.subTest(command=name):
                result = self.cli(*argv, "--brief-file", str(self.brief))
                self.assertEqual(result.returncode, 0, result.stderr)


class CheckBriefTest(GuardCase):
    def setUp(self):
        super().setUp()
        self.write_settings(secondCheck={"model": "g-model", "provider": "g-vendor"})
        self.sha = git(self.project, "rev-parse", "origin/main")

    def check(self, *extra, sha=None):
        return self.cli("check", "--issue", "19", "--head-sha", sha or self.sha,
                        "--brief-file", str(self.brief), *extra)

    def assert_refused(self, text, message, sha=None):
        self.brief.write_text(text)
        for extra in ((), ("--second",)):
            with self.subTest(text=text, extra=extra):
                self.assert_fails(self.check(*extra, sha=sha), message)
                self.assertEqual(self.hermes_calls(), [])
                self.assertEqual(self.gh_calls(), [])
                self.assertFalse((self.project / ".worktrees").exists())

    def test_refuses_a_brief_that_does_not_name_the_head_commit(self):
        criteria = "criteria:\n  1. it works\n"
        for head in ("", "headSha:\n", f"headSha: {self.sha[:7]}\n", f"head: {self.sha}\n",
                     f"headSha: {'0' * 40}\n"):
            self.assert_refused(head + criteria,
                                f"brief: the brief does not name the head commit {self.sha}")

    def test_refuses_a_short_head_sha(self):
        short = self.sha[:7]
        self.assert_refused(f"headSha: {short}\ncriteria:\n  1. it works\n",
                            f"brief: the brief does not name the head commit {short}", sha=short)

    def test_refuses_a_brief_without_numbered_criteria(self):
        head = f"headSha: {self.sha}\n"
        for rest in ("", "criteria:\n", "criteria:\n  - it works\n",
                     "  1. it works\n", "criteria:\nremote: origin\n  1. it works\n"):
            self.assert_refused(head + rest, "brief: the brief has no numbered criteria")

    def test_warns_about_a_criterion_that_points_at_other_text(self):
        self.write_check_brief(criteria=(
            "  1. The demo works.\n"
            "  2. Each range above is refused.\n"
            "  3. The cases Listed\n     here and in this issue pass.\n"
            "     1. a sub step below\n"
            "  4. `above` and `this issue` are words in backquotes.\n"
            "  5. The aboveboard belowground names pass.\n"
            "remote: origin\nnote: see above\n"))
        warnings = [f"criterion {n} points at text that the checker does not have: \"{word}\""
                    for n, word in ((2, "above"), (3, "below"), (3, "listed here"),
                                    (3, "this issue"))]
        first = self.ok("check", "--issue", "19", "--head-sha", self.sha,
                        "--brief-file", str(self.brief))
        self.assertEqual(first["warnings"], warnings)
        self.assertEqual(first["card"], "t_00000001")
        second = self.ok("check", "--second", "--issue", "19", "--head-sha", self.sha,
                         "--brief-file", str(self.brief))
        self.assertEqual(second["warnings"], warnings)
        self.assertEqual(len(self.hermes()["cards"]), 2)

    def check_warnings(self, criterion):
        """Return the warnings of `check` for a brief with the one criterion."""
        self.write_check_brief(criteria=f"  1. {criterion}\n")
        return self.ok("check", "--issue", "19", "--head-sha", self.sha,
                       "--brief-file", str(self.brief)).get("warnings")

    def test_above_and_below_before_a_text_in_backquotes_are_no_pointer(self):
        self.assertIsNone(self.check_warnings("The files below `src/` and above `lib/` stay."))

    def test_above_and_below_before_other_words_stay_pointers(self):
        self.assertEqual(self.check_warnings("The `demo` cases below and above pass."), [
            f"criterion 1 points at text that the checker does not have: \"{word}\""
            for word in ("above", "below")])

    def test_warns_about_a_numbered_item_point_or_step_and_the_finding(self):
        self.write_check_brief(criteria=(
            "  1. The texts of item 4 are there.\n"
            "  2. Point 2 holds.\n"
            "  3. It does step 3.\n"
            "  4. It fixes the finding.\n"
            "  5. A line item, two points and the steps and the findings stay.\n"
            "  6. `item 4` and `the finding` are words in code marks.\n"
            "  7. The subitem 4 and the checkpoint 2 pass.\n"))
        warnings = [f"criterion {n} points at text that the checker does not have: \"{word}\""
                    for n, word in ((1, "item 4"), (2, "Point 2"), (3, "step 3"),
                                    (4, "the finding"))]
        out = self.ok("check", "--issue", "19", "--head-sha", self.sha,
                      "--brief-file", str(self.brief))
        self.assertEqual(out["warnings"], warnings)
        self.assertEqual(out["card"], "t_00000001")
        self.assertEqual(len(self.hermes()["cards"]), 1)

    def test_has_no_warnings_key_without_a_warning(self):
        self.write_check_brief()
        for extra in ((), ("--second",)):
            result = self.check(*extra)
            self.assertNotIn("warnings", json.loads(result.stdout))


class CheckTierTest(GuardCase):
    def test_refuses_a_tier_without_its_model(self):
        self.write_check_brief()
        sha = git(self.project, "rev-parse", "origin/main")
        for tier, key in (("standard", "modelStandard"), ("strong", "modelStrong")):
            with self.subTest(tier=tier):
                self.write_settings()
                result = self.cli("check", "--issue", "19", "--head-sha", sha,
                                  "--brief-file", str(self.brief), "--tier", tier)
                self.assert_fails(
                    result, f"model: tier {tier} needs {key} in .issue-flow.hermes.json")
                self.assertEqual(self.hermes_calls(), [])
                self.assertFalse((self.project / ".worktrees").exists())


class TitleTest(GuardCase):
    def title(self, *extra):
        self.ok("launch", "--issue", "19", "--slug", "demo", "--base", "origin/main",
                "--brief-file", str(self.brief), *extra)
        return self.hermes_writes()[0][1]

    def test_takes_the_title_of_the_issue(self):
        self.set_gh(labels=[], comments=[], title="Refuse a brief")
        self.assertEqual(self.title(), "#19 Refuse a brief")

    def test_takes_the_title_of_the_issue_on_gitea(self):
        (self.project / ".issue-flow.json").write_text('{"forge": {"type": "gitea"}}')
        self.env["ISSUE_FLOW_TEA_BIN"] = str(FAKE_GH.parent / "tea")
        self.set_gh(labels=[], comments=[], title="Refuse a brief")
        self.assertEqual(self.title(), "#19 Refuse a brief")

    def test_takes_the_slug_when_the_title_cannot_be_read(self):
        self.set_gh(labels=[], comments=[], title="Refuse a brief",
                    fail_on="{repo}/issues/19")
        result = self.launch()
        self.assertEqual(self.hermes_writes()[0][1], "#19 demo", result.stderr)

    def test_takes_the_slug_for_the_title_of_a_stranger(self):
        self.set_gh(labels=[], comments=[], title="Refuse a brief", author="out",
                    permissions={"out": "read"})
        self.assertEqual(self.title(), "#19 demo")

    def test_the_title_flag_wins(self):
        self.set_gh(labels=[], comments=[], title="Refuse a brief")
        self.assertEqual(self.title("--title", "T"), "T")

    def test_a_fix_worker_keeps_its_title(self):
        self.set_gh(labels=[], comments=[], title="Refuse a brief")
        self.assertEqual(self.title("--fix"), "fix #19 demo")


class FindingsLimitTest(GuardCase):
    def setUp(self):
        super().setUp()
        self.write_settings(modelLight="m-light", modelStandard="m-std", modelStrong="m-strong")
        self.findings = self.work / "findings.md"

    def assert_limit(self, command, step, header):
        limit = 2048 - len(header) - 2
        model = "m-light" if command == "step-up" else None
        card = self.add_card(model_override=model)
        argv = [command, "--issue", "19", "--card", card, "--reason", "too weak",
                "--findings-file", str(self.findings)]
        self.findings.write_text("d" * (limit + 1) + "\n")
        self.assert_fails(self.cli(*argv), f"{step}: the findings file has {limit + 1} "
                                           f"characters; with this reason the limit is {limit}")
        self.assertEqual(self.hermes_writes(), [])
        self.assertEqual(self.gh_writes(), [])
        self.findings.write_text("d" * limit + "\n")
        self.ok(*argv)
        self.assertEqual(len(self.hermes()["cards"][card]["comments"][0]["body"]), 2048)

    def test_escalate_names_the_length_and_the_limit_of_the_file(self):
        self.assert_limit("escalate", "escalation", "escalation: too weak")

    def test_step_up_names_the_length_and_the_limit_of_the_file(self):
        self.assert_limit("step-up", "tier step", "tier step: too weak")

    def test_a_reason_that_alone_is_too_long_names_the_comment(self):
        card = self.add_card()
        result = self.cli("escalate", "--issue", "19", "--card", card, "--reason", "r" * 2037)
        self.assert_fails(result, "escalation: card comment is 2049 characters; "
                                  "the limit is 2048")


class RequeueTest(GuardCase):
    COMMANDS = ("answer", "escalate", "step-up")

    def setUp(self):
        super().setUp()
        self.write_settings(modelLight="m-light", modelStandard="m-std", modelStrong="m-strong")
        self.text = self.work / "text.md"
        self.text.write_text("use option B\n")

    def blocked_card(self, command, *ages, url=PR_URL, status="blocked", **task):
        self.set_hermes(cards={}, keys={})
        self.set_gh(labels=[], comments=[])
        if self.hermes_log.exists():
            self.hermes_log.unlink()
        card = self.add_card(status=status, **{
            "assignee": "if-worker",
            "model_override": "m-light" if command == "step-up" else None, **task})
        now = int(time.time())
        self.patch_card(card, runs=[{"profile": "if-worker", "outcome": "blocked"}], comments=[
            {"author": "w", "body": f"opened {url}", "created_at": now - age} for age in ages])
        return card

    def argv(self, command, card):
        extra = (["--text-file", str(self.text)] if command == "answer"
                 else ["--reason", "too weak"])
        return [command, "--issue", "19", "--card", card, *extra]

    def run_command(self, command, card):
        self.ok(*self.argv(command, card))
        return [c for c in self.hermes_writes() if c[0] in ("assign", "unblock", "reopen-review")]

    def reason(self, command):
        return {"answer": "answered", "escalate": "escalated", "step-up": "tier step"}[command]

    def test_a_card_with_a_pull_request_url_is_assigned_again(self):
        for command in self.COMMANDS:
            for age in (0, 3600):
                with self.subTest(command=command, age=age):
                    card = self.blocked_card(command, age)
                    self.assertTrue(self.held(card))
                    self.assertEqual(self.run_command(command, card), [
                        ["assign", card, "none"], ["assign", card, "if-worker"],
                        ["unblock", card, "--reason", self.reason(command)]])
                    self.assertFalse(self.held(card))

    def test_a_card_without_a_url_or_with_an_old_one_is_only_unblocked(self):
        for command in self.COMMANDS:
            for name, ages, url in (("none", (), PR_URL), ("old", (86500,), PR_URL),
                                    ("no pull request", (0,), "https://github.com/a/b/issues/3")):
                with self.subTest(command=command, comment=name):
                    card = self.blocked_card(command, *ages, url=url)
                    self.assertEqual(self.run_command(command, card), [
                        ["unblock", card, "--reason", self.reason(command)]])

    def test_a_rerun_completes_after_each_failed_step(self):
        for command in self.COMMANDS:
            for failed in ("assign {} none", "assign {} if-worker",
                           "unblock {} --reason " + self.reason(command)):
                with self.subTest(command=command, failed=failed):
                    card = self.blocked_card(command, 60)
                    state = self.hermes()
                    state["failOn"] = failed.format(card)
                    self.set_hermes(**state)
                    self.assertEqual(self.cli(*self.argv(command, card)).returncode, 1)
                    self.ok(*self.argv(command, card))
                    task = self.hermes()["cards"][card]["task"]
                    self.assertEqual((task["status"], task["assignee"]), ("ready", "if-worker"))
                    self.assertFalse(self.held(card))

    def test_refuses_a_blocked_card_that_nothing_can_be_assigned_to(self):
        steps = {"answer": "answer", "escalate": "escalation", "step-up": "tier step"}
        for command in self.COMMANDS:
            for ages in ((), (0,)):
                for runs in ([], [{"outcome": "blocked"}]):
                    with self.subTest(command=command, urls=len(ages), runs=len(runs)):
                        card = self.blocked_card(command, *ages, assignee=None)
                        self.patch_card(card, runs=runs)
                        extra = ["--status", "status:in-progress"] if command == "answer" else []
                        result = self.cli(*self.argv(command, card), *extra)
                        self.assert_fails(
                            result, f"{steps[command]}: card {card} has no assignee and no "
                                    f"earlier run; assign it first: hermes kanban --board {BOARD} "
                                    f"assign {card} if-worker")
                        self.assertEqual(self.hermes_writes(), [])
                        self.assertEqual(self.gh_writes(), [])
                        self.assertEqual((self.gh()["labels"], self.gh()["comments"]), ([], []))

    def test_a_url_in_a_text_that_the_command_writes_does_not_stop_the_card(self):
        findings = self.work / "findings.md"
        findings.write_text(f"see {PR_URL}\n")
        for command, status in (("rework", "review"), ("checkpoint", "review"),
                                ("escalate", "review"), ("escalate", "blocked"),
                                ("step-up", "review"), ("step-up", "blocked")):
            with self.subTest(command=command, status=status):
                card = self.blocked_card(command, status=status)
                extra = {"rework": ["--findings-file", str(findings)],
                         "checkpoint": ["--remaining", f"see {PR_URL}"]}.get(
                             command, ["--reason", "too weak", "--findings-file", str(findings)])
                self.ok(command, "--issue", "19", "--card", card, *extra)
                self.assertFalse(self.held(card))

    def test_answer_refuses_a_full_pull_request_url_and_writes_nothing(self):
        for url in (PR_URL, "HTTP://GitHub.com/a/b/pull/34/files"):
            with self.subTest(url=url):
                self.text.write_text(f"look at {url} first\n")
                card = self.blocked_card("answer")
                result = self.cli(*self.argv("answer", card), "--status", "status:in-progress")
                self.assert_fails(result, "answer: write the pull request as #34; a full URL "
                                          "stops the card from starting")
                self.assertEqual(self.hermes_writes(), [])
                self.assertEqual(self.gh_calls(), [])


# contract 12.43: the scratch directory of a card
def skill_lines(skill, start):
    """Return the lines of a skill that start with `start`, without their indentation."""
    text = (ROOT / "skills" / skill / "SKILL.md").read_text()
    return [line.strip() for line in text.splitlines() if line.strip().startswith(start)]


class ScratchCase(CardExtras, CardsTest):
    def root(self, profile="if-checker"):
        return self.hermes_root / "profiles" / profile / "cache" / "scratch"

    def scratch(self, card, profile="if-checker", board=BOARD, size=10):
        """Make the scratch directory of a card with one file of `size` bytes."""
        path = self.root(profile) / f"card-{board}-{card}"
        path.mkdir(parents=True)
        (path / "probe.log").write_text("x" * size)
        return path

    def done(self, card, profile="if-checker", **task):
        return self.add_card(card, "done", assignee=profile, **task)

    def lock(self, path):
        """Make `path` read-only. The clean-up of the test can still remove it."""
        path.chmod(0o500)
        self.addCleanup(lambda: path.exists() and path.chmod(0o700))


class ScratchTest(ScratchCase):
    """`check-verdict`, `verify-verdict` and `finish` remove the directory of their card."""

    COMMANDS = {"if-checker": ("check-verdict", "--issue", "19"),
                "if-verifier": ("verify-verdict",),
                "if-worker": ("finish", "--issue", "19")}

    def expected(self, profile, card, **keys):
        base = ({"card": card, "issue": 19, "worktreeRemoved": True, "branchDeleted": True,
                 "remoteBranchDeleted": True, "status": None} if profile == "if-worker"
                else {"card": card, "verdict": None, "summary": None})
        if profile == "if-checker":
            base["issue"] = 19
        return {**base, **keys}

    def test_removes_the_directory_of_the_card_and_no_other(self):
        for number, (profile, command) in enumerate(self.COMMANDS.items()):
            with self.subTest(command=command[0]):
                card = self.done(f"t_0000000{number}", profile)
                mine, other = self.scratch(card, profile), self.scratch("t_ffffffff", profile)
                self.assertEqual(self.ok(*command, "--card", card),
                                 self.expected(profile, card, scratchRemoved=True))
                self.assertEqual((mine.exists(), other.exists()), (False, True))
                self.assertEqual(self.ok(*command, "--card", card),
                                 self.expected(profile, card, scratchRemoved=False))

    def test_finish_removes_the_directory_of_a_card_that_it_completes(self):
        card = self.add_card("t_0000000a", "review", assignee="if-worker")
        mine = self.scratch(card, "if-worker")
        self.assertTrue(self.ok("finish", "--issue", "19", "--card", card)["scratchRemoved"])
        self.assertFalse(mine.exists())

    def test_a_card_that_is_not_done_keeps_its_directory(self):
        card = self.add_card("t_0000000a", "running", assignee="if-checker")
        mine = self.scratch(card)
        self.assertEqual(self.cli("check-verdict", "--issue", "19", "--card", card).returncode, 2)
        self.assertTrue(mine.exists())

    def test_takes_the_profile_of_the_last_run_without_an_assignee(self):
        card = self.done("t_0000000a", None)
        self.patch_card(card, runs=[{"profile": "if-worker"}])
        mine = self.scratch(card, "if-worker")
        self.assertTrue(self.ok("finish", "--issue", "19", "--card", card)["scratchRemoved"])
        self.assertFalse(mine.exists())

    def test_finds_the_root_from_a_root_home_and_without_a_home(self):
        homes = {"root home": {"HERMES_HOME": str(self.hermes_root)},
                 "no home": {"HOME": str(self.work)}}
        for name, change in homes.items():
            with self.subTest(name):
                env = {**self.env, **change}
                if name == "no home":
                    del env["HERMES_HOME"]
                    self.hermes_root = self.work / ".hermes"
                card = self.done("t_0000000a")
                mine = self.scratch(card)
                self.assertTrue(self.ok("verify-verdict", "--card", card,
                                        env=env)["scratchRemoved"])
                self.assertFalse(mine.exists())

    def test_removes_read_only_files_and_directories(self):
        card = self.done("t_0000000a")
        mine = self.scratch(card)
        deep = mine / "mod" / "pkg@v1"
        deep.mkdir(parents=True)
        (deep / "a.go").write_text("package a\n")
        (deep / "a.go").chmod(0o400)
        for path in (deep, deep.parent, mine):
            self.lock(path)
        self.assertEqual(self.ok("verify-verdict", "--card", card),
                         self.expected("if-verifier", card, scratchRemoved=True))
        self.assertFalse(mine.exists())

    def test_a_removal_that_fails_gives_a_warning_and_the_command_succeeds(self):
        for number, (profile, command) in enumerate(self.COMMANDS.items()):
            with self.subTest(command=command[0]):
                card = self.done(f"t_0000000{number}", profile)
                mine = self.scratch(card, profile)
                # The operating system does not remove an entry of a read-only directory.
                self.lock(mine.parent)
                self.assertEqual(self.ok(*command, "--card", card), self.expected(
                    profile, card, scratchRemoved=False,
                    warnings=[f"cannot remove {mine}: Permission denied"]))

    def test_a_failed_removal_and_another_summary_give_both_warnings(self):
        card = self.done("t_0000000a", "if-checker")
        self.patch_card(card, runs=[{"outcome": "completed", "summary": "7 met"}])
        mine = self.scratch(card)
        self.lock(mine.parent)
        self.assertEqual(self.ok("check-verdict", "--issue", "19", "--card", card), {
            "card": card, "issue": 19, "verdict": None, "summary": "7 met",
            "scratchRemoved": False, "warnings": [
                f"the summary of check card {card} is not the neutral text of 12.53; "
                "a later check can read it",
                f"cannot remove {mine}: Permission denied"]})

    def test_leaves_a_file_and_a_symbolic_link_alone(self):
        target = self.work / "target"
        target.mkdir()
        (target / "keep").write_text("k")
        self.root().mkdir(parents=True)
        for card, make in (("t_0000000a", lambda p: p.write_text("f")),
                           ("t_0000000b", lambda p: p.symlink_to(target))):
            with self.subTest(card):
                path = self.root() / f"card-{BOARD}-{self.done(card)}"
                make(path)
                self.assertEqual(self.ok("verify-verdict", "--card", card),
                                 self.expected("if-verifier", card, scratchRemoved=False))
                self.assertTrue(os.path.lexists(path))
        self.assertEqual((target / "keep").read_text(), "k")

    def test_does_not_follow_a_symbolic_link_out_of_the_directory(self):
        card = self.done("t_0000000a")
        mine = self.scratch(card)
        target = self.work / "node_modules"
        target.mkdir()
        (target / "keep").write_text("k")
        self.lock(target)
        (mine / "node_modules").symlink_to(target)
        (mine / "keep").symlink_to(target / "keep")
        self.assertTrue(self.ok("verify-verdict", "--card", card)["scratchRemoved"])
        self.assertFalse(mine.exists())
        self.assertEqual((target / "keep").read_text(), "k")
        self.assertEqual(target.stat().st_mode & 0o777, 0o500)

    def test_a_board_or_a_profile_with_a_path_in_it_removes_nothing(self):
        victim = self.work / "victim"
        victim.mkdir()
        card = self.done("t_0000000a", "../../victim")
        self.assertFalse(self.ok("verify-verdict", "--card", card)["scratchRemoved"])
        card = self.done("t_0000000b")
        self.scratch(card)
        self.assertFalse(self.ok("verify-verdict", "--card", card,
                                 board="x/../card-testboard")["scratchRemoved"])
        self.assertTrue(victim.exists())
        self.assertEqual(len(list(self.root().iterdir())), 1)

    def test_prunes_a_worktree_that_was_below_the_directory(self):
        card = self.done("t_0000000a")
        mine = self.scratch(card)
        git(self.project, "worktree", "add", "-q", "--detach", str(mine / "copy"), "origin/main")
        self.assertIn(str(mine), git(self.project, "worktree", "list"))
        self.assertTrue(self.ok("verify-verdict", "--card", card)["scratchRemoved"])
        self.assertNotIn(str(mine), git(self.project, "worktree", "list"))


class SweepTest(ScratchCase):
    STATUSES = ("triage", "todo", "scheduled", "ready", "running", "blocked", "review")

    def output(self, removed=(), kept=(), unknown=(), freed=0, dry=False, **keys):
        return {"removed": [str(p) for p in removed], "kept": [str(p) for p in kept],
                "unknown": [str(p) for p in unknown], "freedBytes": freed, "dryRun": dry, **keys}

    def test_removes_finished_keeps_live_and_lists_unknown(self):
        finished = []
        for profile in ("if-worker", "if-checker", "if-verifier", "if-auditor"):
            for card, status in (("t_00000001", "done"), ("t_00000002", "archived")):
                self.add_card(card, status)
                finished.append(self.scratch(card, profile, size=100))
        kept = [self.scratch(self.add_card(f"t_1000000{i}", status), "if-worker")
                for i, status in enumerate(self.STATUSES)]
        unknown = [self.scratch("t_ffffffff", "if-verifier")]
        self.assertEqual(self.ok("sweep", "--dry-run"),
                         self.output(finished, kept, unknown, 800, True))
        self.assertTrue(all(p.exists() for p in finished))
        self.assertEqual(self.ok("sweep"), self.output(finished, kept, unknown, 800))
        self.assertEqual([p.exists() for p in finished + kept + unknown],
                         [False] * 8 + [True] * 8)
        self.assertEqual(self.ok("sweep"), self.output((), kept, unknown))
        self.assertEqual((self.hermes_writes(), self.gh_calls()), ([], []))

    def test_each_profile_loses_the_done_directory_and_keeps_the_running_one(self):
        done = self.done("t_00000001")
        running = self.add_card("t_00000002", "running")
        for profile in ("if-worker", "if-checker", "if-verifier", "if-auditor"):
            with self.subTest(profile):
                gone, stays = self.scratch(done, profile), self.scratch(running, profile)
                self.assertEqual(self.ok("sweep"),
                                 self.output([gone], self.kept_before(profile) + [stays],
                                             freed=10))
                self.assertEqual((gone.exists(), stays.exists()), (False, True))

    def kept_before(self, profile):
        """Return the running directories of the profiles that `sweep` reads before `profile`."""
        order = ("if-worker", "if-checker", "if-verifier", "if-auditor")
        return [self.root(p) / f"card-{BOARD}-t_00000002" for p in order[:order.index(profile)]]

    def test_leaves_other_entries_alone_and_does_not_list_them(self):
        card = self.done("t_00000001")
        root = self.root()
        target = self.work / "target"
        target.mkdir()
        others = [self.scratch(card, board="other"), self.scratch(card, board=f"{BOARD}-2"),
                  self.scratch(card, "if-explorer"), self.scratch(card, "if-scribe")]
        for name in ("tmp.abc", f"card-{BOARD}", f"card-{BOARD}-", f"card-{BOARD}-{card}.bak",
                     f"card-{BOARD}-{card}-2", f"card-{BOARD}-T_00000001",
                     f"xcard-{BOARD}-{card}"):
            others.append(root / name)
            others[-1].mkdir()
        for number, make in ((2, lambda p: p.write_text("f")), (3, lambda p: p.symlink_to(target))):
            others.append(root / f"card-{BOARD}-{self.done(f't_0000000{number}')}")
            make(others[-1])
        self.assertEqual(self.ok("sweep"), self.output())
        self.assertTrue(all(os.path.lexists(p) for p in [*others, target]))

    def test_a_board_whose_slug_starts_another_slug_keeps_the_other_one(self):
        self.done("t_00000001")
        long = self.scratch("t_00000001", board="if-one")
        short = self.scratch("t_00000001", board="if")
        self.assertEqual(self.ok("sweep", board="if"), self.output([short], freed=10))
        self.assertTrue(long.exists())

    def test_does_not_follow_a_symbolic_link_out_of_a_directory(self):
        path = self.scratch(self.done("t_00000001"))
        target = self.work / "target"
        target.mkdir()
        (target / "keep").write_text("k" * 500)
        (path / "link").symlink_to(target)
        self.assertEqual(self.ok("sweep"), self.output([path], freed=10))
        self.assertEqual((target / "keep").read_text(), "k" * 500)

    def test_a_dry_run_changes_no_mode(self):
        path = self.scratch(self.done("t_00000001"))
        self.lock(path)
        self.assertEqual(self.ok("sweep", "--dry-run"), self.output([path], freed=10, dry=True))
        self.assertEqual(path.stat().st_mode & 0o777, 0o500)

    def test_a_directory_that_stays_is_kept_with_a_warning(self):
        path = self.scratch(self.done("t_00000001"))
        self.lock(path.parent)
        good = self.scratch("t_00000001", "if-verifier")
        self.assertEqual(self.ok("sweep"), self.output(
            [good], [path], freed=10, warnings=[f"cannot remove {path}: Permission denied"]))

    def test_no_directory_at_all(self):
        self.assertEqual(self.ok("sweep"), self.output())

    def test_a_board_that_cannot_be_read_removes_nothing(self):
        path = self.scratch(self.done("t_00000001"))
        self.set_hermes(**{**self.hermes(), "failList": 1})
        result = self.cli("sweep")
        self.assertEqual((result.returncode, result.stdout, result.stderr),
                         (1, "", "cards.py: sweep: fake hermes: the board is locked\n"))
        self.assertTrue(path.exists())

    def test_prunes_a_worktree_that_was_below_a_directory(self):
        path = self.scratch(self.done("t_00000001"))
        git(self.project, "worktree", "add", "-q", "--detach", str(path / "copy"), "origin/main")
        self.assertEqual(self.ok("sweep")["removed"], [str(path)])
        self.assertNotIn(str(path), git(self.project, "worktree", "list"))


class ScratchSkillTest(ScratchCase):
    """The command text of each skill makes the directory that `cards.py` removes."""

    def shell(self, profile, *lines):
        home = self.hermes_root / "profiles" / profile
        self.root(profile).mkdir(parents=True, exist_ok=True)
        env = {**self.env, "HERMES_HOME": str(home), "HERMES_KANBAN_BOARD": BOARD,
               "TMPDIR": str(self.root(profile))}
        return subprocess.run(["bash", "-e", "-c", "\n".join(lines)], cwd=self.project, env=env,
                              check=True, capture_output=True, text=True).stdout.splitlines()

    def start(self, role, card):
        lines = skill_lines(f"issue-flow-{role}", "export TMPDIR=")
        self.assertEqual(len(lines), 1)
        return lines[0].replace("<card id>", card)

    def test_sweep_removes_the_directory_that_each_skill_makes(self):
        made, profiles = [], load_cards().SCRATCH_PROFILES
        for number, profile in enumerate(profiles):
            card = self.done(f"t_0000000{number}", profile)
            start = self.start(profile.removeprefix("if-"), card)
            made += self.shell(profile, start)
        self.assertEqual(self.ok("sweep")["removed"], made)
        self.assertEqual(len(made), 4)

    def test_the_skills_with_the_command_are_the_profiles_of_sweep(self):
        names = {f"if-{path.parent.name.removeprefix('issue-flow-')}"
                 for path in (ROOT / "skills").glob("*/SKILL.md")
                 if skill_lines(path.parent.name, "export TMPDIR=")}
        self.assertEqual(names, set(load_cards().SCRATCH_PROFILES))

    def test_the_verdict_command_keeps_the_verdict_file_of_the_auditor(self):
        card = self.done("t_0000000b", "if-auditor")
        path = Path(self.shell("if-auditor", self.start("auditor", card))[0])
        (path / "verdict.json").write_text("{}")
        verdict = {"outcome": "complete", "verdictFile": str(path / "verdict.json")}
        self.patch_card(card, runs=[{"profile": "if-auditor", "metadata": verdict,
                                     "summary": "audited"}])
        self.assertEqual(self.ok("verify-verdict", "--card", card),
                         {"card": card, "verdict": verdict, "summary": "audited",
                          "scratchRemoved": False})
        self.assertEqual((path / "verdict.json").read_text(), "{}")
        for args, dry in ((("--dry-run",), True), ((), False)):
            self.assertEqual(self.ok("sweep", *args), {"removed": [], "kept": [str(path)], "unknown": [],
                                                       "freedBytes": 0, "dryRun": dry})
        self.assertEqual((path / "verdict.json").read_text(), "{}")
        self.add_card(card, "archived", assignee="if-auditor")
        self.patch_card(card, runs=[{"profile": "if-auditor", "metadata": verdict}])
        self.assertEqual(self.ok("sweep"), {"removed": [str(path)], "kept": [], "unknown": [],
                                            "freedBytes": 2, "dryRun": False})
        self.assertFalse(path.exists())

    def test_sweep_removes_the_directory_of_a_done_card_whose_verdict_names_no_file_in_it(self):
        for number, name in enumerate((None, str(self.work / "verdict.json"))):
            with self.subTest(verdictFile=name):
                card = self.done(f"t_0000000{number}", "if-auditor")
                path = Path(self.shell("if-auditor", self.start("auditor", card))[0])
                self.patch_card(card, runs=[{"profile": "if-auditor", "metadata": {"verdictFile": name}}])
                self.assertEqual(self.ok("sweep")["removed"], [str(path)])

    def test_sweep_removes_nothing_when_a_card_cannot_be_read(self):
        card = self.done("t_0000000b", "if-auditor")
        path = Path(self.shell("if-auditor", self.start("auditor", card))[0])
        self.set_hermes(**{**self.hermes(), "failOn": f"show {card} --json"})
        result = self.cli("sweep")
        self.assertEqual((result.returncode, result.stdout), (1, ""))
        self.assertTrue(result.stderr.startswith("cards.py: sweep: "), result.stderr)
        self.assertTrue(path.exists())

    def test_the_verdict_command_removes_a_directory_without_the_verdict_file(self):
        outside = str(self.work / "verdict.json")
        for number, name in enumerate((None, outside)):
            with self.subTest(verdictFile=name):
                card = self.done(f"t_0000000{number}", "if-auditor")
                path = Path(self.shell("if-auditor", self.start("auditor", card))[0])
                self.patch_card(card, runs=[{"profile": "if-auditor",
                                             "metadata": {"verdictFile": name}}])
                self.assertTrue(self.ok("verify-verdict", "--card", card)["scratchRemoved"])
                self.assertFalse(path.exists())

    def test_each_skill_makes_the_directory_that_the_command_removes(self):
        for number, role in enumerate(("worker", "checker", "verifier")):
            with self.subTest(role):
                profile = f"if-{role}"
                card = self.done(f"t_0000000{number}", profile)
                path = self.root(profile) / f"card-{BOARD}-{card}"
                start = self.start(role, card)
                # The second run of the command stands for a second run of the card.
                out = self.shell(profile, start, start, "mktemp -d")
                self.assertEqual(out[:2], [str(path)] * 2)
                self.assertEqual(Path(out[2]).parent, path)
                command = ScratchTest.COMMANDS[profile]
                self.assertTrue(self.ok(*command, "--card", card)["scratchRemoved"])
                self.assertEqual(list(self.root(profile).iterdir()), [])

    def test_the_copy_of_the_checker_has_the_tracked_files_and_a_link(self):
        card = self.done("t_0000000a")
        (self.project / "node_modules").mkdir()
        (self.project / "node_modules" / "keep").write_text("k")
        copy = [*skill_lines("issue-flow-checker", "mkdir -p \"$TMPDIR/copy\""),
                *skill_lines("issue-flow-checker", "ln -s ")]
        self.assertEqual(len(copy), 2)
        self.shell("if-checker", self.start("checker", card), *copy)
        path = self.root() / f"card-{BOARD}-{card}" / "copy"
        self.assertEqual(sorted(p.name for p in path.iterdir()),
                         [".gitignore", "a.txt", "node_modules"])
        self.assertTrue((path / "node_modules").is_symlink())
        self.assertTrue(self.ok("verify-verdict", "--card", card)["scratchRemoved"])
        self.assertEqual((self.project / "node_modules" / "keep").read_text(), "k")


# contract 12.41: a changed brief for a commit that has a card
class ChangedBriefTest(GuardCase):
    FORMS = (("check", ()), ("check2", ("--second",)))

    def setUp(self):
        super().setUp()
        self.write_settings(modelStandard="m-std",
                            secondCheck={"model": "g-model", "provider": "g-vendor"})
        self.sha = git(self.project, "rev-parse", "origin/main")
        self.write_check_brief()

    def check(self, *extra):
        return self.cli("check", "--issue", "19", "--head-sha", self.sha,
                        "--brief-file", str(self.brief), *extra)

    def message(self, card):
        return (f"brief: card {card} checks this commit with another brief; archive it first: "
                f"hermes kanban --board {BOARD} archive {card}")

    def test_refuses_a_changed_brief_and_changes_nothing(self):
        for prefix, extra in self.FORMS:
            with self.subTest(command=prefix):
                self.write_check_brief()
                card = json.loads(self.check(*extra).stdout)["card"]
                tree = self.project / ".worktrees" / f"{prefix}_19"
                (tree / "probe").write_text("p")
                cards, writes = self.hermes(), self.hermes_writes()
                self.write_check_brief(criteria="  1. the demo works twice\n")
                self.assert_fails(self.check(*extra), self.message(card))
                self.assertEqual((tree / "probe").read_text(), "p")
                self.assertEqual(self.hermes(), cards)
                self.assertEqual(self.hermes_writes(), writes)
                self.assertEqual(self.gh_calls(), [])

    def test_the_same_brief_gives_the_card_back(self):
        for _, extra in self.FORMS:
            with self.subTest(extra=extra):
                first = json.loads(self.check(*extra).stdout)
                again = self.check(*extra)
                self.assertEqual(again.returncode, 0, again.stderr)
                self.assertEqual(json.loads(again.stdout), first)

    def test_a_byte_order_mark_is_not_a_change(self):
        self.brief.write_text("\ufeffissue: #19\n" + self.brief.read_text(), encoding="utf-8")
        first = json.loads(self.check().stdout)
        again = self.check()
        self.assertEqual(again.returncode, 0, again.stderr)
        self.assertEqual(json.loads(again.stdout), first)

    def test_an_archived_card_does_not_refuse_a_changed_brief(self):
        card = json.loads(self.check().stdout)["card"]
        state = self.hermes()
        state["cards"][card]["task"]["status"] = "archived"
        state["keys"] = {}  # the real `create` skips an archived card
        self.set_hermes(**state)
        self.write_check_brief(criteria="  1. the demo works twice\n")
        result = self.check()
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertNotEqual(json.loads(result.stdout)["card"], card)


# contract 12.41: a card in `ready` that the guard `active_pr` holds
class WaitHeldTest(WaitCase):
    def setUp(self):
        super().setUp()
        self.card("t_one", "ready", "#19 demo")
        self.then = int(time.time()) - 60

    def url_comment(self, age=0, card="t_one"):
        self.patch_card(card, comments=[{"author": "w", "body": f"opened {PR_URL}",
                                         "created_at": self.then - age}])

    def event(self, kind, after=1, **payload):
        self.patch_card("t_one", events=[{"kind": kind, "payload": payload or None,
                                          "created_at": self.then + after}])

    def reason(self, *args):
        self.pauses = []
        return self.result("--card", "t_one", "--timeout", "0", *args)["reason"]

    def held_entry(self):
        return {**self.named("t_one", "ready", "#19 demo", False), "held": True,
                "heldReason": "active_pr"}

    def test_a_held_card_ends_it(self):
        self.url_comment()
        self.card("t_two", "running", "#20 demo")
        self.assertTrue(self.held("t_one"))
        self.assertEqual(self.result("--card", "t_two", "--card", "t_one"), {
            "reason": "held",
            "cards": [self.named("t_two", "running", "#20 demo", False), self.held_entry()],
            "parked": [], "seen": "", "waited": 0})
        self.assertEqual(self.hermes_writes(), [])

    def test_a_card_that_becomes_held_during_the_wait_ends_it(self):
        self.changes = [self.url_comment]
        out = self.result("--card", "t_one")
        self.assertEqual((out["reason"], out["cards"], out["waited"]),
                         ("held", [self.held_entry()], 20))

    def test_a_card_without_a_url_is_not_held(self):
        self.assertFalse(self.held("t_one"))
        self.assertEqual(self.result("--card", "t_one", "--timeout", "0"), {
            "reason": "timeout", "cards": [self.named("t_one", "ready", "#19 demo", False)],
            "parked": [], "seen": "", "waited": 0})

    def test_a_url_older_than_24_hours_does_not_hold(self):
        self.url_comment(age=86400)
        self.assertEqual(self.reason(), "timeout")

    def test_a_later_handoff_lifts_the_guard(self):
        self.url_comment()
        for kind, payload in (("review_reopened", {}), ("changes_requested", {}),
                              ("assigned", {"assignee": "if-worker", "from": None}),
                              ("assigned", {"assignee": "if-worker", "from": "if-checker"})):
            with self.subTest(kind=kind, payload=payload):
                self.event(kind, **payload)
                self.assertEqual(self.reason(), "timeout")

    def test_an_event_that_is_no_later_handoff_does_not_lift_it(self):
        self.url_comment()
        worker = {"assignee": "if-worker", "from": None}
        for name, kind, after, payload in (
                ("same second", "review_reopened", 0, {}),
                ("earlier", "assigned", -5, worker),
                ("unassign", "assigned", 1, {"assignee": None, "from": "if-worker"}),
                ("same profile", "assigned", 1, {"assignee": "if-worker", "from": "if-worker"}),
                ("no from", "assigned", 1, {"assignee": "if-worker"}),
                ("default assignee", "assigned", 1,
                 {**worker, "source": "kanban.default_assignee"}),
                ("unblock", "unblocked", 1, {})):
            with self.subTest(name):
                self.event(kind, after, **payload)
                self.assertEqual(self.reason(), "held")

    def test_only_a_named_card_in_ready_is_held(self):
        self.url_comment()
        self.card("t_two", "running", "#20 demo")
        out = self.result("--card", "t_two", "--timeout", "0")
        self.assertEqual(out["reason"], "timeout")
        for status in ("running", "todo"):
            with self.subTest(status):
                self.set_task("t_one", status=status)
                self.assertEqual(self.reason(), "timeout")

    def test_a_ready_card_comes_before_a_held_card_and_held_before_parked(self):
        self.url_comment()
        self.card("t_park", "blocked", "WILL: a key", assignee=None)
        out = self.result("--card", "t_one", "--seen", "")
        self.assertEqual((out["reason"], len(out["parked"])), ("held", 1))
        self.card("t_two", "review", "#20 demo")
        out = self.result("--card", "t_one", "--card", "t_two", "--seen", "")
        self.assertEqual((out["reason"], out["cards"][0]["held"]), ("card", True))


# contract 12.195: the events and the metadata of a run, as Hermes 1.1.2 writes them
def hermes_event(kind, age, payload=None, run=None):
    return {"kind": kind, "payload": payload, "created_at": int(time.time()) - age, "run_id": run}


def guarded(reason, age=30):
    return hermes_event("respawn_guarded", age, {"reason": reason})


def ended_run(outcome, age=90, run=1, **metadata):
    ended = int(time.time()) - age
    return {"id": run, "profile": "if-worker", "step_key": None, "status": outcome,
            "outcome": outcome, "summary": None, "error": "HTTP 429 for key sk-secret",
            "metadata": metadata, "worker_pid": 4242, "started_at": ended - 60, "ended_at": ended}


def quota_run(resets_at=None, age=90, run=1):
    reset = {} if resets_at is None else {"quota_resets_at": resets_at}
    return ended_run("rate_limited", age, run, pid=4242, claimer="host:1", exit_code=75,
                     rate_limit_agent="if-worker", retry_status="ready", **reset)


def held_events(reason, before="rate_limited"):
    return [hermes_event("created", 600), hermes_event(before, 90, {}, 1), guarded(reason, 90),
            hermes_event("commented", 20, {}), hermes_event("heartbeat", 10), guarded(reason)]


def utc(epoch):
    return time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(epoch))


class WaitReasonTest(WaitCase):
    def setUp(self):
        super().setUp()
        self.card("t_one", "ready", "#19 demo")

    def board(self, events, *runs):
        self.patch_card("t_one", events=events, runs=list(runs))

    def look(self, *args):
        self.pauses = []
        return self.result("--card", "t_one", "--timeout", "0", *args)

    def output(self, reason, **keys):
        return {"reason": reason, "cards": [{**self.named("t_one", "ready", "#19 demo", False), **keys}],
                "parked": [], "seen": "", "waited": 0}

    def held(self, reason, **keys):
        return self.output("held", held=True, heldReason=reason, **keys)

    def test_each_reason_of_hermes_and_an_unknown_one(self):
        for reason, before, run in (
                ("infrastructure_cooldown", "spawn_failed",
                 ended_run("spawn_failed", infrastructure=True)),
                ("blocker_auth", "crashed", ended_run("spawn_failed", failures=1)),
                ("recent_success", "completed", ended_run("completed")),
                ("active_pr", "review_requested", ended_run("review_requested")),
                ("a_new_reason", "reclaimed", ended_run("reclaimed"))):
            with self.subTest(reason):
                self.board(held_events(reason, before), run)
                self.assertEqual(self.look(), self.held(reason))
                self.assertEqual(self.hermes_writes(), [])

    def test_a_quota_with_a_time_in_the_future_names_it(self):
        resets = int(time.time()) + 7200
        self.board(held_events("rate_limit_cooldown"), quota_run(resets))
        self.assertEqual(self.look(), self.held("rate_limit_cooldown", heldUntil=utc(resets)))

    def test_a_quota_with_a_time_in_the_past_or_with_none_names_no_time(self):
        for name, resets in (("past", int(time.time()) - 5), ("none", None)):
            with self.subTest(name):
                self.board(held_events("rate_limit_cooldown"), quota_run(resets))
                self.assertEqual(self.look(), self.held("rate_limit_cooldown"))

    def test_the_time_comes_from_the_newest_run_that_ended(self):
        resets = int(time.time()) + 7200
        running = {**quota_run(resets, run=3), "outcome": None, "ended_at": None}
        # The newest run that ended is no quota wall, so the time of the older one does not count.
        self.board(held_events("blocker_auth"), quota_run(resets, age=300),
                   ended_run("crashed", run=2), running)
        self.assertEqual(self.look(), self.held("blocker_auth"))
        self.board(held_events("rate_limit_cooldown"), ended_run("crashed", age=300),
                   quota_run(resets, run=2), running)
        self.assertEqual(self.look(), self.held("rate_limit_cooldown", heldUntil=utc(resets)))

    def test_an_old_guard_event_is_no_hold(self):
        self.board([hermes_event("created", 600), guarded("rate_limit_cooldown", 181)], quota_run())
        self.assertEqual(self.look(), self.output("timeout"))
        self.board([hermes_event("created", 600), guarded("rate_limit_cooldown", 170)], quota_run())
        self.assertEqual(self.look(), self.held("rate_limit_cooldown"))

    def test_a_later_event_ends_the_hold(self):
        for kind, payload in (("unblocked", {}),
                              ("assigned", {"assignee": "if-worker", "from": None}),
                              ("claimed", {"lock": "host:1", "run_id": 2})):
            with self.subTest(kind):
                # The same second as the guard event: the order of the list decides.
                self.board(held_events("rate_limit_cooldown") + [hermes_event(kind, 30, payload)],
                           quota_run())
                self.assertEqual(self.look(), self.output("timeout"))

    def test_an_older_hermes_without_these_events_is_as_before(self):
        self.board([hermes_event("created", 600), hermes_event("claimed", 100, {}, 1)],
                   ended_run("crashed"))
        self.assertEqual(self.look(), self.output("timeout"))

    def test_a_url_comment_holds_before_the_first_tick(self):
        self.patch_card("t_one", comments=[{"author": "w", "body": f"opened {PR_URL}",
                                            "created_at": int(time.time()) - 60}])
        self.assertEqual(self.look(), self.held("active_pr"))

    def test_the_reason_that_hermes_writes_comes_before_the_url_rule(self):
        self.patch_card("t_one", comments=[{"author": "w", "body": f"opened {PR_URL}",
                                            "created_at": int(time.time()) - 60}])
        self.board(held_events("rate_limit_cooldown"), quota_run())
        self.assertEqual(self.look(), self.held("rate_limit_cooldown"))

    def test_a_hold_that_the_caller_knows_does_not_end_the_wait(self):
        self.board(held_events("rate_limit_cooldown"), quota_run())
        keys = {"held": True, "heldReason": "rate_limit_cooldown"}
        self.assertEqual(self.look("--held", "t_one:rate_limit_cooldown"),
                         self.output("timeout", **keys))
        self.assertEqual(self.look("--held", "t_two:x", "--held", "t_one:rate_limit_cooldown"),
                         self.output("timeout", **keys))

    def test_a_known_hold_with_another_reason_or_card_ends_the_wait(self):
        self.board(held_events("blocker_auth", "crashed"), ended_run("crashed"))
        for known in ("t_one:rate_limit_cooldown", "t_two:blocker_auth"):
            with self.subTest(known):
                self.assertEqual(self.look("--held", known), self.held("blocker_auth"))

    def test_a_held_text_of_another_form_is_refused(self):
        for text in ("t_one", "t_one:", ":rate_limit_cooldown", "one:rate_limit_cooldown",
                     "t_one:rate_limit_cooldown,t_two:blocker_auth", "t_one:a b", ""):
            with self.subTest(text):
                self.assertEqual(
                    self.wait("--card", "t_one", "--held", "t_one:x", "--held", text),
                    (1, "", f"cards.py: wait: --held is not <card id>:<reason>: {text!r}\n"))
                self.assertEqual(self.hermes_calls(), [])


class RequeueCommandTest(GuardCase):
    def make(self, age=0, url=True, **task):
        self.set_hermes(cards={}, keys={})
        if self.hermes_log.exists():
            self.hermes_log.unlink()
        card = self.add_card(**{"status": "ready", "assignee": "if-worker", **task})
        self.patch_card(card, comments=[{
            "author": "w", "body": f"opened {PR_URL}" if url else "no link",
            "created_at": int(time.time()) - age}])
        return card

    def test_frees_a_held_card_without_unblock(self):
        card = self.make()
        self.assertTrue(self.held(card))
        self.assertEqual(self.ok("requeue", "--card", card), {"card": card, "requeued": True})
        self.assertEqual(self.hermes_writes(), [["assign", card, "none"],
                                                ["assign", card, "if-worker"]])
        self.assertFalse(self.held(card))
        self.assertEqual(self.gh_calls(), [])
        out = self.ok("wait", "--card", card, "--timeout", "0")
        self.assertEqual(out["reason"], "timeout")

    def test_refuses_a_card_that_hermes_holds_for_another_reason(self):
        # contract 12.195
        for reason in ("rate_limit_cooldown", "infrastructure_cooldown", "recent_success",
                       "a_new_reason"):
            with self.subTest(reason):
                card = self.make()
                self.patch_card(card, events=held_events(reason))
                before = self.hermes()
                self.assert_fails(
                    self.cli("requeue", "--card", card),
                    f"requeue: card {card} is held by Hermes: {reason}; requeue does not lift it")
                self.assertEqual(self.hermes_writes(), [])
                self.assertEqual(self.hermes(), before)
                self.assertEqual(self.gh_calls(), [])

    def test_assigns_again_a_card_that_hermes_holds_for_a_login(self):
        # contract 12.195: with and without a PR URL, and with no other reason to assign
        for url in (False, True):
            with self.subTest(url=url):
                card = self.make(url=url)
                self.patch_card(card, events=held_events("blocker_auth", "spawn_failed"))
                self.assertEqual(self.ok("requeue", "--card", card), {"card": card, "requeued": True})
                self.assertEqual(self.hermes_writes(), [["assign", card, "none"],
                                                        ["assign", card, "if-worker"]])

    def test_frees_a_card_that_hermes_holds_for_the_url(self):
        card = self.make()
        self.patch_card(card, events=held_events("active_pr", "review_requested"))
        self.assertEqual(self.ok("requeue", "--card", card), {"card": card, "requeued": True})
        self.assertEqual(self.hermes_writes(), [["assign", card, "none"],
                                                ["assign", card, "if-worker"]])

    def test_uses_the_profile_of_the_last_run_for_a_card_without_an_assignee(self):
        card = self.make(assignee=None)
        self.patch_card(card, runs=[{"profile": "if-worker"}])
        self.ok("requeue", "--card", card)
        self.assertEqual(self.hermes_writes(), [["assign", card, "if-worker"]])
        self.assertFalse(self.held(card))

    def test_a_card_that_is_not_held_by_a_url_gets_no_call(self):
        for name, age, url in (("none", 0, False), ("old", 86500, True)):
            with self.subTest(name):
                card = self.make(age=age, url=url)
                self.assertEqual(self.ok("requeue", "--card", card),
                                 {"card": card, "requeued": True})
                self.assertEqual(self.hermes_writes(), [])

    def test_a_rerun_completes_after_a_failed_step(self):
        for failed in ("assign {} none", "assign {} if-worker"):
            with self.subTest(failed=failed):
                card = self.make()
                self.patch_card(card, runs=[{"profile": "if-worker"}])
                state = self.hermes()
                state["failOn"] = failed.format(card)
                self.set_hermes(**state)
                self.assertEqual(self.cli("requeue", "--card", card).returncode, 1)
                self.ok("requeue", "--card", card)
                self.assertEqual(self.hermes()["cards"][card]["task"]["assignee"], "if-worker")
                self.assertFalse(self.held(card))

    def test_refuses_another_status_with_exit_2(self):
        for status in ("running", "blocked", "review", "done"):
            with self.subTest(status):
                card = self.make(status=status)
                self.assert_fails(self.cli("requeue", "--card", card),
                                  f"show: card {card} is {status}; expected ready", code=2)
                self.assertEqual(self.hermes_writes(), [])

    def test_refuses_a_card_that_nothing_can_be_assigned_to(self):
        card = self.make(assignee=None)
        self.assert_fails(
            self.cli("requeue", "--card", card),
            f"requeue: card {card} has no assignee and no earlier run; assign it first: "
            f"hermes kanban --board {BOARD} assign {card} if-worker")
        self.assertEqual(self.hermes_writes(), [])


# contract 12.41: the sentences of the PM texts
class FollowUpTextTest(unittest.TestCase):
    def text(self, *parts):
        path = ROOT / "skills" / "issue-flow-pm" / Path(*parts)
        return " ".join(path.read_text().split())

    def assert_in(self, text, *sentences):
        for sentence in sentences:
            with self.subTest(sentence=sentence):
                self.assertIn(sentence, text)

    def assert_not_in(self, text, *sentences):
        for sentence in sentences:
            with self.subTest(sentence=sentence):
                self.assertNotIn(sentence, text)

    def test_the_pm_skill_has_no_out_of_date_sentence(self):
        self.assert_not_in(
            self.text("SKILL.md"), "the three direct pushes",
            "the checker card's `completed` event is your next turn",
            "Wait for both `completed` events",
            "Hermes removes the tree when the card completes (`cards.py finish`)",
            "delete any member branch `cards.py finish` reported as kept")

    def test_the_pm_skill_states_the_corrected_texts(self):
        self.assert_in(
            self.text("SKILL.md"),
            "none of the direct pushes that the Hard rules allow",
            "Wait for it with `cards.py wait --card <checker card>`",
            "The wait ends at the first card, so wait once more for the second card.",
            "when the card completes (`cards.py merge` for a member, `cards.py finish` for "
            "the others)",
            "delete any member branch that `cards.py merge` or `cards.py finish` reported as "
            "kept")

    def test_stage_c_names_seen_and_held(self):
        self.assert_in(
            self.text("SKILL.md"),
            "Give the `seen` text of the last wait to the next one with `--seen`.",
            "- `reason` `held`: a named card is in `ready`, and Hermes does not start it.",
            "`cards.py requeue --card <id>`")

    def test_the_pm_skill_says_what_to_do_after_a_merge_at_another_commit(self):
        self.assert_in(
            self.text("SKILL.md"),
            "was merged at <sha>, not at the checked commit <sha>",
            "Start the same checks on the merged commit",
            "a fix pull request on the integration branch")

    def test_the_worktree_reference_names_requeue_after_reclaim(self):
        text = self.text("references", "worktrees.md")
        self.assert_in(text, "`cards.py requeue --card <card>`")
        self.assertLess(text.index("reclaim <card>"), text.index("cards.py requeue"))

    def test_stage_b_names_the_refusal_of_the_worker_limit(self):
        self.assert_in(
            self.text("SKILL.md"),
            "`cards.py` refuses a command that queues a worker with exit code 4 when "
            "`concurrency` other `if-worker` cards are `ready` or `running`: `limit: <count> "
            "worker cards are ready or running, and concurrency is <n>; wait for one of them "
            "and run the same command again`.",
            "It does not count the cards in `review`, so you still count those yourself.")


class WorkerLimitCase(GuardCase):
    """Contract 12.49. `concurrency` of the project against the `if-worker` cards of the board."""

    COMMANDS = ("launch", "launch --fix", "rework", "answer", "checkpoint", "escalate",
                "step-up", "requeue")

    def limit(self, committed=None, local=None):
        base = {"forge": {"type": "github"}}
        if committed is not None:
            base["concurrency"] = committed
        (self.project / ".issue-flow.json").write_text(json.dumps(base))
        path = self.project / ".issue-flow.local.json"
        if local is not None:
            path.write_text(json.dumps({"concurrency": local}))
        elif path.exists():
            path.unlink()

    def reset(self):
        """Forget the board, the forge and the logs of an earlier subtest."""
        self.set_hermes(cards={}, keys={})
        self.set_gh(labels=["status:ready"], comments=[])
        for path in (self.hermes_log, self.gh_log):
            if path.exists():
                path.unlink()
        shutil.rmtree(self.project / ".worktrees", ignore_errors=True)
        git(self.project, "worktree", "prune")

    def others(self, count, status="running", assignee="if-worker"):
        have = len(self.hermes()["cards"])
        for i in range(have, have + count):
            self.add_card(f"t_other{i:02d}", status=status, assignee=assignee,
                          branch_name=f"issue/{100 + i}-x",
                          workspace_path=str(self.project / ".worktrees" / f"worker_{100 + i}"))

    def command(self, name):
        """Put the card of the command on the board and return the arguments."""
        if name.startswith("launch"):
            return [*name.split(), "--issue", "19", "--slug", "demo", "--base", "origin/main",
                    "--brief-file", str(self.brief)]
        status = {"answer": "blocked", "requeue": "ready"}.get(name, "review")
        model = "m-light" if name == "step-up" else None
        card = self.add_card(status=status, assignee="if-worker", model_override=model)
        if name == "requeue":
            # Without a recent pull request URL `requeue` has nothing to write.
            self.patch_card(card, comments=[{"author": "w", "body": f"opened {PR_URL}",
                                             "created_at": int(time.time()) - 5}])
            return ["requeue", "--card", card]
        note = self.work / "note.md"
        note.write_text("use option B\n")
        extra = {"rework": ["--findings-file", str(note)],
                 "answer": ["--text-file", str(note), "--status", "status:in-progress"],
                 "checkpoint": ["--remaining", "the tests"],
                 "escalate": ["--reason", "too hard"],
                 "step-up": ["--reason", "too weak"]}[name]
        return [name, "--issue", "19", "--card", card, *extra]

    def message(self, count, limit):
        return (f"limit: {count} worker cards are ready or running, and concurrency is {limit}; "
                "wait for one of them and run the same command again")


class WorkerLimitTest(WorkerLimitCase):
    def setUp(self):
        super().setUp()
        self.write_settings(modelLight="m-light", modelStandard="m-std", modelStrong="m-strong")

    def test_each_command_is_refused_at_the_limit_and_writes_nothing(self):
        for name in self.COMMANDS:
            with self.subTest(command=name):
                self.reset()
                self.limit(committed=3)
                argv = self.command(name)
                self.others(2, status="running")
                self.others(1, status="ready")
                self.assert_fails(self.cli(*argv), self.message(3, 3), code=4)
                self.assertEqual(self.hermes_writes(), [])
                self.assertEqual(self.gh_writes(), [])
                self.assertFalse((self.project / ".worktrees").exists())

    def test_each_command_runs_with_one_card_less(self):
        for name in self.COMMANDS:
            with self.subTest(command=name):
                self.reset()
                self.limit(committed=3)
                argv = self.command(name)
                self.others(2)
                self.ok(*argv)
                self.assertTrue(self.hermes_writes())

    def test_a_count_above_the_limit_is_refused(self):
        self.limit(committed=1)
        argv = self.command("rework")
        self.others(2)
        self.assert_fails(self.cli(*argv), self.message(2, 1), code=4)

    def test_the_card_of_the_command_does_not_count(self):
        for name in ("rework", "answer", "checkpoint", "escalate", "step-up", "requeue"):
            with self.subTest(command=name):
                self.reset()
                self.limit(committed=1)
                self.ok(*self.command(name))

    def test_checker_verifier_and_waiting_or_finished_cards_do_not_count(self):
        self.limit(committed=1)
        argv = self.command("rework")
        self.others(1, status="running", assignee="if-checker")
        self.others(1, status="ready", assignee="if-verifier")
        for status in ("review", "blocked", "done", "todo"):
            self.others(1, status=status)
        self.ok(*argv)

    def test_a_rerun_of_a_failed_launch_goes_on_at_the_limit(self):
        for name in ("launch", "launch --fix"):
            with self.subTest(command=name):
                self.reset()
                self.limit(committed=2)
                argv = self.command(name)
                first = self.ok(*argv)
                # Without its trace, the launch did not reach its end (12.113).
                self.set_gh(**{**self.gh(), "comments": []})
                self.others(2)
                self.assertEqual(self.ok(*argv), first)

    def test_a_second_launch_of_a_done_card_keeps_its_message_at_the_limit(self):
        self.limit(committed=1)
        argv = self.command("launch")
        card = self.ok(*argv)["card"]
        state = self.hermes()
        state["cards"][card]["task"]["status"] = "done"
        self.set_hermes(**state)
        self.others(1)
        self.assert_fails(self.cli(*argv),
                          f"create card: card {card} of issue 19 is done; archive it "
                          "(`hermes kanban archive`) before a new launch")

    def test_the_local_file_wins(self):
        argv = self.command("rework")
        self.others(1)
        self.limit(committed=3, local=1)
        self.assert_fails(self.cli(*argv), self.message(1, 1), code=4)
        self.limit(committed=1, local=2)
        self.ok(*argv)

    def test_a_local_file_without_the_key_leaves_the_committed_value(self):
        argv = self.command("rework")
        self.others(1)
        self.limit(committed=1)
        (self.project / ".issue-flow.local.json").write_text('{"batchSize": 2}')
        self.assert_fails(self.cli(*argv), self.message(1, 1), code=4)

    def test_without_the_key_or_both_files_there_is_no_limit(self):
        for files in ("no key", "no files"):
            with self.subTest(files=files):
                self.reset()
                self.limit()
                if files == "no files":
                    (self.project / ".issue-flow.json").unlink()
                argv = self.command("requeue")
                self.others(9)
                self.ok(*argv)
                self.assertNotIn("list", [c[0] for c in self.hermes_calls()])

    def test_a_bad_value_names_the_file_and_writes_nothing(self):
        argv = self.command("rework")
        for value in (0, "3", True, 2.5):
            for name, keys in ((".issue-flow.json", {"committed": value}),
                               (".issue-flow.local.json", {"committed": 3, "local": value})):
                with self.subTest(value=value, file=name):
                    self.limit(**keys)
                    self.assert_fails(
                        self.cli(*argv),
                        f"limit: concurrency in {name} is not a whole number of 1 or more")
                    self.assertEqual(self.hermes_writes(), [])

    def test_answer_that_only_sets_the_label_is_not_refused(self):
        self.limit(committed=1)
        note = self.work / "note.md"
        note.write_text("use option B\n")
        card = self.add_card(status="running", assignee="if-worker")
        self.patch_card(card, comments=[{"author": "pm", "body": "use option B"}])
        self.others(1)
        self.ok("answer", "--issue", "19", "--card", card, "--text-file", str(note),
                "--status", "status:in-review")
        self.assertEqual(self.hermes_writes(), [])


class PmInACardTest(CardsTest):
    """The commands that a PM in a card may use, on a board that permits only `show` (12.89)."""

    REFUSED = ("launch: kanban: delegate_task child contexts cannot mutate Kanban tasks "
               "via the CLI")

    def in_card(self, **changes):
        self.set_hermes(**{**self.hermes(), "inCard": True, **changes})

    def permitted(self):
        """Return the commands that the text permits."""
        text = (ROOT / "skills/issue-flow-pm/references/headless-card.md").read_text(encoding="utf-8")
        start = text.index("**Three commands of `cards.py` work")
        return re.findall(r"`cards\.py ([\w-]+)`", text[start:text.index("Use no other one.", start)])

    def test_each_permitted_command_works(self):
        commands = self.permitted()
        self.assertEqual(commands, ["check-verdict", "verify-verdict", "block-reason"])
        self.add_card("t_done", status="done", assignee="if-checker")
        self.add_card("t_blocked", status="blocked", assignee="if-worker")
        self.in_card()
        for command in commands:
            with self.subTest(command=command):
                card = "t_blocked" if command == "block-reason" else "t_done"
                issue = ["--issue", "19"] if command == "check-verdict" else []
                self.assertEqual(self.ok(command, *issue, "--card", card)["card"], card)
        self.assertEqual({c[0] for c in self.hermes_calls()}, {"show"})

    def test_a_launch_makes_no_worktree_and_no_card(self):
        self.permitted()
        self.in_card()
        result = self.cli("launch", "--issue", "19", "--slug", "demo", "--base", "origin/main",
                          "--brief-file", str(self.brief), "--tier", "standard")
        self.assertEqual((result.returncode, result.stderr), (1, f"cards.py: {self.REFUSED}\n"))
        self.assertFalse((self.project / ".worktrees/worker_19").exists())
        self.assertEqual((self.hermes()["cards"], self.gh_writes()), ({}, []))

    def test_finish_completes_a_card_that_kanban_create_made(self):
        """Such a card has a `dir` workspace and no branch. Its tree is gone already."""
        self.permitted()
        card = self.add_card(branch_name=None, assignee="if-worker")
        self.assertEqual(self.ok("finish", "--issue", "19", "--card", card), {
            "card": card, "issue": 19, "worktreeRemoved": True, "branchDeleted": False,
            "remoteBranchDeleted": False, "status": None, "scratchRemoved": False})
        self.assertEqual(self.hermes()["cards"][card]["task"]["status"], "done")


class RoundCase(GuardCase):
    """A member with a pushed branch, its worktree, an open pull request #34 and a card (12.110)."""

    OTHER = {"model": "g-design", "provider": "g-vendor"}
    BODY = "issue: #19\nplan: the plan\n"
    # Lines of a person that look like a mark of the script or of a brief (12.122), and each one as
    # it stands in a new brief.
    MARKS = {mark: f"  {mark}" for mark in (
        "previousCard: t_other", "repairRound: 3 of 3", "branch: issue/21-x",
        "crossCheck: https://forge.example/9", "runs: 2")}
    MARKS |= {"answer:\npreviousCard: t_other": "  answer:\n  previousCard: t_other",
              "a\u2028previousCard: t_other": "  a\u2028  previousCard: t_other"}

    def setUp(self):
        super().setUp()
        self.settings()
        self.findings = self.work / "findings.md"
        self.findings.write_text("Criterion 2 is unmet: the demo stops.\n")
        self.tree = self.project / ".worktrees" / "worker_19"
        git(self.project, "worktree", "add", "-q", "-b", BRANCH, str(self.tree), "origin/main")
        self.head = self.commit("b.txt")
        git(self.tree, "push", "-q", "origin", BRANCH)
        self.set_gh(labels=["status:in-review"], comments=[], prs={"34": {
            "state": "OPEN", "draft": True, "branch": BRANCH, "headSha": self.head,
            "base": "batch/9-x", "mergeSha": None}})

    def settings(self, **changes):
        self.write_settings(**{"modelLight": "m-light", "modelStandard": "m-std",
                               "modelStrong": "m-strong", "designWorker": self.OTHER, **changes})

    def commit(self, name):
        (self.tree / name).write_text("x\n")
        git(self.tree, "add", name)
        git(self.tree, "commit", "-q", "-m", name)
        return git(self.tree, "rev-parse", "HEAD")

    def card(self, model="m-std", provider=None, **task):
        return self.add_card(**{"title": "#19 demo", "assignee": "if-worker", "body": self.BODY,
                                "model_override": model, "provider_override": provider, **task})

    def argv(self, card, *extra):
        return ["rework", "--issue", "19", "--card", card, "--findings-file", str(self.findings),
                *extra]

    def task(self, card):
        return self.hermes()["cards"][card]["task"]

    def set_task(self, card, **fields):
        state = self.hermes()
        state["cards"][card]["task"].update(fields)
        self.set_hermes(**state)

    def came_back(self, card, status="review"):
        """The card ran once more, and its worker ended the run."""
        self.set_task(card, status=status)
        self.patch_card(card, runs=[*self.hermes()["cards"][card]["runs"],
                                    {"profile": "if-worker", "outcome": status}])

    def next_round(self, card):
        """The worker answers, its check fails, and the PM sends the member back."""
        self.came_back(card)
        return self.ok(*self.argv(card))

    def traces(self):
        return [c["body"] for c in self.gh()["comments"]]

    def first_lines(self):
        return [body.splitlines()[0] for body in self.traces()]

    def comments(self, *bodies, author="pm", **state):
        self.set_gh(**{**self.gh(), "comments": [
            {"author": author, "body": b, "createdAt": f"2026-01-01T00:00:0{i}Z"}
            for i, b in enumerate(bodies)], **state})

    def used(self, count):
        self.comments(*[f"repair round {k} of 3: m\n\ncard: t_old\nbranch: {BRANCH}"
                        for k in range(1, count + 1)])

    def world(self):
        return (self.gh(), self.hermes(), git(self.project, "worktree", "list"),
                git(self.project, "ls-remote", "--heads", "origin"))

    def assert_refused(self, argv, message, code=1):
        before = self.world()
        self.assert_fails(self.cli(*argv), message, code)
        self.assertEqual(self.world(), before)


class RoundTest(RoundCase):
    def run_rounds(self, model, provider=None):
        """Do three rounds. Return (round, of, model, provider) of each, and the last output."""
        card, seen = self.card(model, provider), []
        for _ in range(3):
            out = self.next_round(card)
            card = out["card"]
            task = self.task(card)
            self.assertEqual((task["status"], task["model_override"], task["provider_override"]),
                             ("ready", out["model"], out["provider"]))
            seen.append((out["round"], out["of"], out["model"], out["provider"]))
        return seen, out

    def test_a_standard_worker_goes_to_strong_and_then_to_the_other_provider(self):
        self.assertEqual(self.run_rounds("m-std")[0], [
            (1, 3, "m-std", None), (2, 3, "m-strong", None), (3, 3, "g-design", "g-vendor")])
        self.assertEqual(self.first_lines(), [
            "repair round 1 of 3: m-std", "repair round 2 of 3: m-strong",
            "repair round 3 of 3: g-design", "worker launched: t_00000002"])

    def test_goes_on_with_a_round_of_a_session_of_a_card(self):
        # headless-card.md: the comment of the round has these lines, and the session made no card.
        card = self.card()
        self.comments(f"repair round 1 of 3: m-std\n\ncard: {card}\nbranch: {BRANCH}\nruns: 0\n\n"
                      "Criterion 2 is unmet.")
        out = self.ok(*self.argv(card))
        self.assertEqual((out["card"], out["round"], out["model"]), (card, 1, "m-std"))
        self.assertEqual(self.first_lines(), ["repair round 1 of 3: m-std"])

    def test_a_light_worker_goes_to_strong_in_round_2(self):
        self.assertEqual(self.run_rounds("m-light")[0], [
            (1, 3, "m-light", None), (2, 3, "m-strong", None), (3, 3, "g-design", "g-vendor")])

    def test_a_strong_worker_stays_on_strong_in_round_2(self):
        self.assertEqual(self.run_rounds("m-strong")[0], [
            (1, 3, "m-strong", None), (2, 3, "m-strong", None), (3, 3, "g-design", "g-vendor")])
        self.assertNotIn("set-model", [c[0] for c in self.hermes_calls()])

    def test_a_worker_of_the_other_provider_goes_to_strong_of_the_main_one_in_round_3(self):
        self.assertEqual(self.run_rounds("g-design", "g-vendor")[0], [
            (1, 3, "g-design", "g-vendor"), (2, 3, "g-design", "g-vendor"),
            (3, 3, "m-strong", None)])
        self.assertNotIn("set-model", [c[0] for c in self.hermes_calls()])

    def test_round_1_makes_these_writes(self):
        card = self.card()
        self.assertEqual(self.ok(*self.argv(card)), {
            "card": card, "issue": 19, "requeued": True, "round": 1, "of": 3, "model": "m-std",
            "provider": None})
        self.assertEqual(self.traces(), [
            f"repair round 1 of 3: m-std\n\ncard: {card}\nbranch: {BRANCH}\nruns: 0"])
        self.assertEqual(self.hermes_writes(), [
            ["comment", card, "Criterion 2 is unmet: the demo stops."],
            ["reopen-review", card, "--reason", "repair round 1 of 3"]])
        self.assertEqual(self.gh()["labels"], ["status:in-review"])

    def test_round_2_makes_these_writes(self):
        self.used(1)
        card = self.card()
        self.ok(*self.argv(card))
        self.assertEqual(self.hermes_writes(), [
            ["set-model", card, "m-strong"],
            ["comment", card, "Criterion 2 is unmet: the demo stops."],
            ["reopen-review", card, "--reason", "repair round 2 of 3"]])

    def test_a_card_of_another_issue_is_refused(self):
        for branch in ("issue/21-x", "issue/190-x", "fix/21-ci"):
            for extra in ((), ("--conflict",)):
                with self.subTest(branch=branch, extra=extra):
                    card = self.card(branch_name=branch)
                    self.assert_refused(self.argv(card, *extra), (
                        f"rework: card {card} has the branch {branch}, not a branch of issue #19"))

    def test_a_card_without_a_model_names_the_model_of_the_profile(self):
        self.ok(*self.argv(self.card(model=None)))
        self.assertEqual(self.first_lines(), ["repair round 1 of 3: the model of the profile"])

    def test_a_blocked_card_starts_a_round_too(self):
        card = self.card(status="blocked")
        self.assertEqual(self.ok(*self.argv(card))["round"], 1)
        self.assertEqual(self.hermes_writes()[-1],
                         ["unblock", card, "--reason", "repair round 1 of 3"])
        self.came_back(card, "blocked")
        self.assertEqual(self.ok(*self.argv(card))["round"], 2)

    def test_a_blocked_card_that_nothing_can_be_assigned_to_is_refused(self):
        card = self.card(status="blocked", assignee=None)
        self.assert_refused(self.argv(card), (
            f"rework: card {card} has no assignee and no earlier run; assign it first: "
            f"hermes kanban --board {BOARD} assign {card} if-worker"))

    def test_a_fourth_round_is_refused(self):
        card = self.run_rounds("m-std")[1]["card"]
        self.came_back(card)
        self.assert_refused(self.argv(card), (
            "rework: #19 has had 3 of 3 repair rounds; set status:needs-feedback and ask the "
            "operator"), 3)

    def test_a_third_round_is_refused_without_another_provider(self):
        self.settings(designWorker=None)
        card = self.card()
        self.assertEqual([self.next_round(card)["of"] for _ in range(2)], [2, 2])
        self.came_back(card)
        self.assert_refused(self.argv(card), (
            "rework: #19 has had 2 of 2 repair rounds; set status:needs-feedback and ask the "
            "operator"), 3)

    def test_a_design_worker_has_two_rounds_without_a_strong_model(self):
        self.settings(modelStrong=None)
        self.used(2)
        self.assert_refused(self.argv(self.card("g-design", "g-vendor")), (
            "rework: #19 has had 2 of 2 repair rounds; set status:needs-feedback and ask the "
            "operator"), 3)

    def test_round_2_needs_the_strong_model(self):
        self.settings(modelStrong=None)
        self.used(1)
        self.assert_refused(self.argv(self.card()),
                            "model: tier strong needs modelStrong in .issue-flow.hermes.json")

    def test_a_design_worker_without_a_provider_is_an_error(self):
        self.settings(designWorker={"model": "g-design"})
        self.assert_refused(self.argv(self.card()), (
            "rework: rework needs designWorker with model and provider in .issue-flow.hermes.json"))

    def test_a_merge_conflict_does_not_change_the_count(self):
        card = self.card()
        self.next_round(card)
        for _ in range(4):
            self.came_back(card)
            self.assertEqual(self.ok(*self.argv(card, "--conflict")),
                             {"card": card, "issue": 19, "requeued": True})
        self.assertEqual(self.first_lines(), ["repair round 1 of 3: m-std"])
        self.assertEqual(self.next_round(card)["round"], 2)

    def test_a_merge_conflict_goes_back_after_the_last_round(self):
        self.used(3)
        card = self.card("g-design", "g-vendor")
        self.ok(*self.argv(card, "--conflict"))
        self.assertEqual((self.task(card)["status"], self.task(card)["model_override"]),
                         ("ready", "g-design"))

    def test_a_comment_of_a_person_without_write_access_does_not_count(self):
        self.comments(*[f"repair round {k} of 3: m" for k in (1, 2, 3)], author="out",
                      permissions={"out": "read"})
        self.assertEqual(self.ok(*self.argv(self.card()))["round"], 1)

    def test_only_a_first_line_of_the_exact_form_counts(self):
        self.comments("repair round 1 is over", "I ask for repair round 1 of 3: m",
                      "repair round one of 3: m")
        self.assertEqual(self.ok(*self.argv(self.card()))["round"], 1)

    def test_each_older_escalation_and_each_tier_step_counts_as_one_round(self):
        for body in ("escalated: too hard", "escalated to Opus: too hard",
                     "worker moved to the standard tier: too weak"):
            with self.subTest(body=body):
                self.comments(body)
                self.assertEqual(self.ok(*self.argv(self.card()))["round"], 2)

    def test_a_round_on_a_new_card_of_the_issue_is_the_next_one(self):
        old = self.card()
        self.next_round(old)
        self.set_task(old, status="archived")
        self.assertEqual(self.ok(*self.argv(self.card(cid="t_new")))["round"], 2)

    def test_a_fix_worker_has_its_own_count(self):
        self.comments(f"repair round 1 of 3: m\n\ncard: t_x\nbranch: {BRANCH}",
                      "repair round 1 of 3: m\n\ncard: t_y\nbranch: fix/19-other", "escalated: x")
        card = self.card(branch_name="fix/19-ci")
        self.assertEqual([self.next_round(card)["round"] for _ in range(2)], [1, 2])

    def test_a_rerun_after_each_failed_step_starts_one_round(self):
        for used, failed in ((0, "comment {} Criterion 2 is unmet: the demo stops."),
                             (0, "reopen-review {} --reason repair round 1 of 3"),
                             (1, "set-model {} m-strong"),
                             (1, "comment {} Criterion 2 is unmet: the demo stops."),
                             (1, "reopen-review {} --reason repair round 2 of 3")):
            with self.subTest(used=used, failed=failed):
                self.used(used)
                card = self.card()
                self.set_hermes(**{**self.hermes(), "failOn": failed.format(card)})
                self.assertEqual(self.cli(*self.argv(card)).returncode, 1)
                out = self.ok(*self.argv(card))
                self.assertEqual(out["round"], used + 1)
                self.assertEqual(len(self.traces()), used + 1)
                notes = [c["body"] for c in self.hermes()["cards"][card]["comments"]]
                self.assertEqual(notes, ["Criterion 2 is unmet: the demo stops.",
                                         f"CHANGES REQUESTED: repair round {used + 1} of 3"])
                self.assertEqual(self.task(card)["model_override"], out["model"])

    def test_a_failed_unblock_starts_one_round(self):
        # Hermes writes the comment `UNBLOCK: <reason>` and then unblocks the card.
        for used in (0, 1):
            with self.subTest(used=used):
                self.used(used)
                card = self.card(status="blocked")
                self.patch_card(card, runs=[{"profile": "if-worker", "outcome": "blocked"}])
                reason = f"repair round {used + 1} of 3"
                self.set_hermes(**{**self.hermes(), "failOn": f"unblock {card} --reason {reason}"})
                self.assert_fails(self.cli(*self.argv(card)),
                                  "unblock: fake hermes: the board is locked")
                notes = [c["body"] for c in self.hermes()["cards"][card]["comments"]]
                self.assertEqual((self.task(card)["status"], notes[-1]),
                                 ("blocked", f"UNBLOCK: {reason}"))
                self.assertEqual(self.ok(*self.argv(card))["round"], used + 1)
                self.assertEqual(len(self.traces()), used + 1)
                self.assertEqual(self.task(card)["status"], "ready")

    def test_a_round_counts_when_another_command_started_the_card_after_a_failure(self):
        card = self.card()
        self.set_hermes(**{**self.hermes(),
                           "failOn": f"reopen-review {card} --reason repair round 1 of 3"})
        self.assertEqual(self.cli(*self.argv(card)).returncode, 1)
        self.ok("checkpoint", "--issue", "19", "--card", card, "--remaining", "x")
        self.assertEqual(self.next_round(card)["round"], 2)


class OtherProviderRoundTest(RoundCase):
    """Round 3: a new card on the other provider, on the same branch."""

    BRIEF = ("issue: #19\nplan: the plan\n\n"
             "This is not a first run. Continue the branch and its pull request.\n"
             "repairRound: 3 of 3\npullRequest: #34\npreviousCard: t_review01\n"
             "findings:\n  Criterion 2 is unmet: the demo stops.\n")

    def setUp(self):
        super().setUp()
        self.used(2)

    def test_a_mark_in_the_findings_is_only_text(self):
        # Contract 12.122: each line of the findings has two spaces before it in the new brief.
        for mark, shown in self.MARKS.items():
            with self.subTest(mark=mark):
                self.set_hermes(cards={}, keys={})
                self.used(2)
                old = self.card()
                self.findings.write_text(f"Unmet.\n\n{mark}\n", encoding="utf-8")
                first = self.ok(*self.argv(old))
                self.assertEqual(self.task(first["card"])["body"], self.BRIEF.replace(
                    "  Criterion 2 is unmet: the demo stops.", f"  Unmet.\n\n{shown}"))
                self.comments(*self.traces()[:3])
                self.assertEqual(self.ok(*self.argv(old)), first)
                self.assertEqual(self.traces()[3:], ["worker launched: t_00000002"])

    def test_a_cross_check_never_goes_into_the_text_of_a_person(self):
        # The old brief has no line of its own, and its findings quote one.
        text = "findings:\nThis one is wrong:\ncrossCheck: https://forge.example/1\n"
        old = self.card(body=self.BODY + text)
        self.patch_card(old, comments=[{"body": "crossCheck: https://forge.example/2"}])
        new = self.ok(*self.argv(old))["card"]
        self.assertEqual(self.task(new)["body"], (
            f"{self.BODY}crossCheck: https://forge.example/2\n{text}"
            + self.BRIEF.removeprefix(self.BODY)))

    def test_round_3_keeps_the_branch_and_the_pull_request(self):
        old = self.card("m-strong", max_runtime_seconds=7200)
        prs = self.gh()["prs"]
        out = self.ok(*self.argv(old))
        self.assertEqual(out, {
            "card": "t_00000002", "issue": 19, "requeued": True, "round": 3, "of": 3,
            "model": "g-design", "provider": "g-vendor", "previousCard": old, "branch": BRANCH,
            "pr": 34, "worktree": str(self.tree)})
        writes = self.hermes_writes()
        self.assertEqual(writes[0], ["archive", old])
        body_file = writes[1][writes[1].index("--body-file") + 1]
        self.assertEqual(writes[1:], [[
            "create", "#19 demo", "--assignee", "if-worker", "--workspace",
            f"worktree:{self.tree}", "--branch", BRANCH, "--body-file", body_file, "--skill",
            "issue-flow-worker", "--idempotency-key", "if-issue:19:round3", "--model", "g-design",
            "--provider", "g-vendor", "--max-runtime", "7200", "--json"]])
        self.assertEqual(self.task("t_00000002")["body"], self.BRIEF)
        self.assertEqual(self.task(old)["status"], "archived")
        self.assertEqual(self.gh()["prs"], prs)
        self.assertEqual(git(self.tree, "branch", "--show-current"), BRANCH)
        self.assertEqual(git(self.tree, "rev-parse", "HEAD"), self.head)
        self.assertEqual(git(self.project, "ls-remote", "--heads", "origin", BRANCH).split()[0],
                         self.head)
        self.assertEqual(self.traces()[2:], [
            f"repair round 3 of 3: g-design\n\ncard: {old}\nbranch: {BRANCH}\nruns: 0",
            "worker launched: t_00000002"])
        self.assertEqual(self.gh()["labels"], ["status:in-review"])

    def test_the_newest_cross_check_of_the_card_comments_is_in_the_new_brief(self):
        # contract 12.113: the new card has no comment of the old one.
        notes = ["crossCheck: https://forge.example/1", "crossCheck: https://forge.example/2\nmore",
                 "I say crossCheck: https://forge.example/3", "UNBLOCK: answered"]
        line = "crossCheck: https://forge.example/2\n"
        for body, start in (
                ("issue: #19\ncrossCheck: pending\nplan: the plan\n",
                 f"issue: #19\n{line}plan: the plan\n"),
                (self.BODY, f"{self.BODY}{line}")):
            with self.subTest(body=body):
                self.set_hermes(cards={}, keys={})
                self.used(2)
                old = self.card(body=body)
                self.patch_card(old, comments=[{"author": "pm", "body": note} for note in notes])
                new = self.ok(*self.argv(old))["card"]
                self.assertEqual(self.task(new)["body"], start + self.BRIEF.removeprefix(self.BODY))

    def test_the_cross_check_of_the_brief_stays_without_such_a_comment(self):
        body = "issue: #19\ncrossCheck: https://forge.example/1\n"
        old = self.card(body=body)
        self.patch_card(old, comments=[{"author": "pm", "body": "the findings"}])
        new = self.ok(*self.argv(old))["card"]
        self.assertEqual(self.task(new)["body"], body + self.BRIEF.removeprefix(self.BODY))

    def test_a_missing_worktree_is_made_again(self):
        git(self.project, "worktree", "remove", str(self.tree))
        git(self.project, "branch", "-D", BRANCH)
        self.ok(*self.argv(self.card()))
        self.assertEqual(git(self.tree, "rev-parse", "HEAD"), self.head)

    def test_an_older_local_branch_gets_the_commits_of_the_remote_branch(self):
        new = self.commit("c.txt")
        git(self.tree, "push", "-q", "origin", BRANCH)
        git(self.tree, "reset", "-q", "--hard", self.head)
        self.ok(*self.argv(self.card()))
        self.assertEqual(git(self.tree, "rev-parse", "HEAD"), new)
        self.assertEqual(git(self.tree, "branch", "--show-current"), BRANCH)

    def test_a_late_rerun_writes_the_missing_trace(self):
        for status in ("running", "review", "blocked"):
            with self.subTest(status=status):
                self.set_hermes(cards={}, keys={})
                self.used(2)
                old = self.card()
                first = self.ok(*self.argv(old))
                self.comments(*self.traces()[:3])
                self.came_back(first["card"], status)
                self.assertEqual(self.ok(*self.argv(old)), first)
                self.assertEqual(self.first_lines()[2:], [
                    "repair round 3 of 3: g-design", f"worker launched: {first['card']}"])

    def test_a_rerun_writes_only_the_missing_comment_for_each_open_card(self):
        old = self.card()
        first = self.ok(*self.argv(old))
        rounds = self.traces()[:3]
        for status in ("ready", "running", "review", "blocked"):
            for labels, after in self.LABELS:
                with self.subTest(status=status, labels=labels):
                    self.set_task(first["card"], status=status)
                    self.comments(*rounds, labels=labels)
                    self.assertEqual(self.assert_only_the_comment(
                        self.argv(old), f"worker launched: {first['card']}", after), first)

    def test_a_rerun_with_the_comment_there_leaves_the_label(self):
        old = self.card()
        first = self.ok(*self.argv(old))
        self.set_gh(**{**self.gh(), "labels": ["status:ready"]})
        before = self.world()
        self.assertEqual(self.ok(*self.argv(old)), first)
        self.assertEqual(self.world(), before)

    def test_a_fix_worker_keeps_its_names(self):
        git(self.project, "worktree", "remove", str(self.tree))
        self.tree = self.project / ".worktrees" / "fix_19_ci"
        git(self.project, "worktree", "add", "-q", "-b", "fix/19-ci", str(self.tree), "origin/main")
        git(self.tree, "push", "-q", "origin", "fix/19-ci")
        prs = self.gh()["prs"]
        prs["34"]["branch"] = "fix/19-ci"
        self.comments(*[f"repair round {k} of 3: m\n\ncard: t_o\nbranch: fix/19-ci" for k in (1, 2)],
                      prs=prs)
        out = self.ok(*self.argv(self.card(branch_name="fix/19-ci",
                                           workspace_path=str(self.tree))))
        self.assertEqual((out["branch"], out["worktree"]), ("fix/19-ci", str(self.tree)))
        self.assertIn("if-fix:19:ci:round3", self.hermes_writes()[-1])
        self.assertEqual(self.traces()[-1], "fix worker launched: t_00000002")
        # Round 3 ended, so the old card gets the message of the last round.
        self.set_task(out["card"], status="review")
        self.assert_refused(self.argv(out["previousCard"]), (
            "rework: #19 has had 3 of 3 repair rounds; keep the label of the tracking issue and "
            "ask the operator"), 3)
        # The issue is the tracking issue, so a rerun leaves its label.
        self.comments(*self.traces()[:3], labels=["status:ready"])
        self.assertEqual(self.assert_only_the_comment(
            self.argv(out["previousCard"]), "fix worker launched: t_00000002", ["status:ready"]), out)

    def test_refuses_work_that_is_not_pushed(self):
        card = self.card()
        (self.tree / "c.txt").write_text("not committed\n")
        self.assert_refused(self.argv(card), (
            f"rework: the worktree {self.tree} has changes that are not committed; commit and "
            "push them first"))
        self.commit("c.txt")
        self.assert_refused(self.argv(card), (
            f"rework: the branch {BRANCH} has 1 commit not on origin; push first"))
        self.commit("d.txt")
        self.assert_refused(self.argv(card), (
            f"rework: the branch {BRANCH} has 2 commits not on origin; push first"))

    def test_refuses_a_worktree_on_another_branch(self):
        git(self.tree, "checkout", "-q", "--detach")
        self.assert_refused(self.argv(self.card()), (
            f"rework: the worktree {self.tree} is on no branch, not on {BRANCH}"))

    def test_refuses_a_card_without_the_branch_of_a_worker(self):
        card = self.card(branch_name="review/x")
        self.assert_refused(self.argv(card), (
            f"rework: card {card} has the branch review/x, not the branch of a worker"))

    def test_refuses_without_an_open_pull_request(self):
        pr = self.gh()["prs"]["34"]
        for prs in ({}, {"34": {**pr, "state": "CLOSED"}}):
            self.set_gh(**{**self.gh(), "prs": prs})
            self.assert_refused(self.argv(self.card()),
                                f"rework: branch {BRANCH} has no open pull request")

    def test_refuses_a_brief_that_is_too_long(self):
        rest = len(self.BRIEF) - len(self.BODY.strip())
        card = self.card(body="b" * (8193 - rest))
        self.assert_refused(self.argv(card), (
            "rework: the new brief has 8193 characters; the limit is 8192; shorten the findings "
            f"or the body of card {card}"))
        self.ok(*self.argv(self.card(body="b" * (8192 - rest))))

    def test_the_worker_limit_holds(self):
        (self.project / ".issue-flow.json").write_text(
            '{"forge": {"type": "github"}, "concurrency": 1}')
        self.add_card("t_busy", status="running", assignee="if-worker", branch_name="issue/7-x",
                      workspace_path=str(self.project / ".worktrees" / "worker_7"))
        self.assert_refused(self.argv(self.card()), (
            "limit: 1 worker cards are ready or running, and concurrency is 1; wait for one of "
            "them and run the same command again"), 4)

    def assert_one_round(self, old):
        out = self.ok(*self.argv(old))
        self.assertEqual((out["card"], out["round"]), ("t_00000002", 3))
        self.assertEqual(self.first_lines()[2:], ["repair round 3 of 3: g-design",
                                                  "worker launched: t_00000002"])
        self.assertEqual({c: d["task"]["status"] for c, d in self.hermes()["cards"].items()},
                         {old: "archived", "t_00000002": "ready"})
        return out

    def test_a_rerun_after_a_failed_archive_makes_one_card(self):
        old = self.card()
        self.set_hermes(**{**self.hermes(), "failOn": f"archive {old}"})
        self.assert_fails(self.cli(*self.argv(old)), "archive: fake hermes: the board is locked")
        self.assert_one_round(old)

    def test_a_rerun_after_a_worktree_that_was_not_made_makes_one_card(self):
        old = self.card()
        self.comments(*self.traces(), f"repair round 3 of 3: g-design\n\ncard: {old}\n"
                                      f"branch: {BRANCH}\nruns: 0")
        self.set_task(old, status="archived")
        git(self.project, "worktree", "remove", str(self.tree))
        self.assert_one_round(old)

    def test_a_rerun_after_the_archive_finishes_the_round(self):
        # contract 12.115: the state that SKILL.md Phase 0 step 12 finds after such a stop.
        old = self.card()
        self.set_hermes(**{**self.hermes(), "failCreate": True})
        self.assert_fails(self.cli(*self.argv(old)), "create card: fake hermes: the board is locked")
        comment = f"repair round 3 of 3: g-design\n\ncard: {old}\nbranch: {BRANCH}\nruns: 0"
        self.assertEqual(self.traces()[2:], [comment])
        self.assertEqual({c: d["task"]["status"] for c, d in self.hermes()["cards"].items()},
                         {old: "archived"})
        self.assertEqual(self.ok(*self.argv(old)), {
            "card": "t_00000002", "issue": 19, "requeued": True, "round": 3, "of": 3,
            "model": "g-design", "provider": "g-vendor", "previousCard": old, "branch": BRANCH,
            "pr": 34, "worktree": str(self.tree)})
        self.assertEqual(self.traces()[2:], [comment, "worker launched: t_00000002"])
        self.assertEqual({c: d["task"]["status"] for c, d in self.hermes()["cards"].items()},
                         {old: "archived", "t_00000002": "ready"})
        self.assertEqual(self.task("t_00000002")["body"], self.BRIEF)

    def test_an_archived_card_of_an_ended_round_is_refused(self):
        # SKILL.md Phase 0 step 12 names this exit code: the round did not stop at its archive.
        for used, runs in ((1, 0), (1, 1), (2, 1), (3, 1)):
            with self.subTest(used=used, runs=runs):
                old = self.card(status="archived")
                self.patch_card(old, runs=[{"profile": "if-worker", "outcome": "review"}] * runs)
                self.comments(*[f"repair round {k} of 3: m\n\ncard: {old}\nbranch: {BRANCH}\nruns: 0"
                                for k in range(1, used + 1)])
                self.assert_refused(self.argv(old), (
                    f"show: card {old} is archived; expected review or blocked"), 2)

    def test_launch_refuses_the_exact_brief_of_round_3_before_its_last_comment(self):
        old = self.card()
        first = self.ok(*self.argv(old))
        self.comments(*self.traces()[:3])
        self.brief.write_text(self.task(first["card"])["body"])
        writes = self.hermes_writes(), self.gh_writes()
        self.assert_refused(
            ["launch", "--issue", "19", "--slug", "demo", "--base", "origin/main",
             "--brief-file", str(self.brief)],
            "launch: issue #19 has the open card t_00000002 in ready; send it the answer, "
            "or archive it first", code=2)
        self.assertEqual((self.hermes_writes(), self.gh_writes()), writes)
        self.assertEqual(self.assert_one_round(old), first)

    def test_a_rerun_after_the_card_was_made_only_writes_the_trace(self):
        old = self.card()
        first = self.ok(*self.argv(old))
        self.comments(*self.traces()[:3])
        self.assertEqual(self.assert_one_round(old), first)
        self.assertEqual(self.assert_one_round(old), first)
        self.assertEqual([c[0] for c in self.hermes_writes()], ["archive", "create"])

    def test_the_old_card_starts_no_round_after_round_3(self):
        old = self.card()
        new = self.ok(*self.argv(old))["card"]
        for status in ("review", "blocked", "triage"):
            self.set_task(new, status=status)
            self.assert_refused(self.argv(old), (
                "rework: #19 has had 3 of 3 repair rounds; set status:needs-feedback and ask the "
                "operator"), 3)

    def test_a_rerun_reports_no_queue_for_a_new_card_that_cannot_run(self):
        # Contract 12.123. Nothing queues an archived or done card, so the command says so.
        for status in ("archived", "done"):
            for left_out in (["worker launched: t_00000002"], []):
                for pr_state in ("OPEN", "MERGED"):
                    with self.subTest(status=status, left_out=left_out, pr=pr_state):
                        self.set_hermes(cards={}, keys={})
                        self.used(2)
                        old = self.card()
                        new = self.ok(*self.argv(old))["card"]
                        self.set_task(new, status=status)
                        prs = self.gh()["prs"]
                        prs["34"]["state"] = pr_state
                        self.comments(*[b for b in self.traces() if b not in left_out], prs=prs)
                        self.assert_refused(self.argv(old), (
                            f"rework: the card {new} of repair round 3 is {status}; launch the "
                            "issue again or ask the operator"), 2)
                        prs["34"]["state"] = "OPEN"
                        self.set_gh(**{**self.gh(), "prs": prs})


class RoundOfOtherCommandsTest(RoundCase):
    """`escalate` and `step-up` after a technical `blocked` (12.110)."""

    def escalate(self, card):
        return ["escalate", "--issue", "19", "--card", card, "--reason", "too hard"]

    def step_up(self, card):
        return ["step-up", "--issue", "19", "--card", card, "--reason", "too weak"]

    def test_escalate_refuses_a_card_on_another_provider(self):
        card = self.card("g-design", "g-vendor", status="blocked")
        self.assert_refused(self.escalate(card), (
            f"escalation: the card {card} runs on g-vendor; escalate sets a model of the main "
            "provider"))

    def test_each_of_them_counts_as_a_round(self):
        card = self.card("m-light", status="blocked")
        self.ok(*self.step_up(card))
        self.came_back(card, "blocked")
        self.ok(*self.escalate(card))
        self.assertEqual(self.next_round(card)["round"], 3)

    def test_an_older_step_with_the_same_reason_counts(self):
        # A new card on `light` must not take the comment of an older card for its own.
        self.comments("worker moved to the standard tier: too weak\n\ncard: t_old\n"
                      f"branch: {BRANCH}\nruns: 0")
        card = self.card("m-light", status="blocked")
        self.ok(*self.step_up(card))
        self.assertEqual(len(self.traces()), 2)
        self.assertEqual(self.next_round(card)["round"], 3)

    def test_an_older_step_with_the_same_reason_can_be_the_last_round(self):
        self.settings(designWorker=None)
        for older in ("worker moved to the standard tier: another reason",
                      "worker moved to the standard tier: too weak\n\ncard: t_old\n"
                      f"branch: {BRANCH}\nruns: 0"):
            with self.subTest(older=older):
                self.comments("repair round 1 of 2: m", older)
                self.assert_refused(self.step_up(self.card("m-light", status="blocked")), (
                    "tier step: #19 has had 2 of 2 repair rounds; set status:needs-feedback and "
                    "ask the operator"), 3)

    def test_an_escalation_of_an_older_card_with_the_same_reason_is_the_one_escalation(self):
        for older in ("escalated: too hard\n\ncard: t_old",
                      f"escalated: too hard\n\ncard: t_old\nbranch: {BRANCH}\nruns: 0"):
            with self.subTest(older=older):
                self.comments(older)
                self.assert_refused(self.escalate(self.card(status="blocked")),
                                    "forge: issue 19 was already escalated", 3)

    def test_after_the_last_round_an_escalated_issue_gets_the_message_of_the_rounds(self):
        self.settings(designWorker=None)
        self.comments("escalated: too hard", "repair round 2 of 2: m")
        self.assert_refused(self.escalate(self.card(status="blocked")), (
            "escalation: #19 has had 2 of 2 repair rounds; set status:needs-feedback and ask the "
            "operator"), 3)

    def test_a_rerun_after_each_failed_step_counts_once(self):
        for command, model, target, note, reason in (
                (self.escalate, "m-std", "m-strong", "escalation: too hard", "escalated"),
                (self.step_up, "m-light", "m-std", "tier step: too weak", "tier step")):
            for failed in (f"set-model {{}} {target}", f"comment {{}} {note}",
                           f"unblock {{}} --reason {reason}"):
                with self.subTest(command=command.__name__, failed=failed):
                    self.comments()
                    card = self.card(model, status="blocked")
                    self.set_hermes(**{**self.hermes(), "failOn": failed.format(card)})
                    self.assertEqual(self.cli(*command(card)).returncode, 1)
                    self.ok(*command(card))
                    self.assertEqual(len(self.traces()), 1)
                    self.assertEqual((self.task(card)["status"], self.task(card)["model_override"]),
                                     ("ready", target))
                    self.assertEqual(self.next_round(card)["round"], 2)

    def test_each_of_them_counts_for_the_branch_of_a_fix_worker(self):
        card = self.card("m-light", status="blocked", branch_name="fix/19-ci")
        self.ok(*self.step_up(card))
        self.came_back(card, "blocked")
        self.ok(*self.escalate(card))
        self.assertEqual(self.traces(), [
            f"worker moved to the standard tier: too weak\n\ncard: {card}\nbranch: fix/19-ci\nruns: 0",
            f"escalated: too hard\n\ncard: {card}\nbranch: fix/19-ci\nruns: 1"])
        self.set_gh(**{**self.gh(), "prs": {}})
        self.came_back(card)
        self.assert_refused(self.argv(card),
                            "rework: branch fix/19-ci has no open pull request")

    OTHER_FIX = "escalated: too hard\n\ncard: t_fix1\nbranch: fix/19-ci-fix\nruns: 0"
    SECOND_FIX = "fix/19-ci-fix-2"

    def second_fix(self):
        return self.card(cid="t_fix2", status="blocked", branch_name=self.SECOND_FIX)

    def second_trace(self):
        return f"escalated: too hard\n\ncard: t_fix2\nbranch: {self.SECOND_FIX}\nruns: 0"

    def test_each_fix_worker_has_one_escalation_of_its_own(self):
        self.comments(self.OTHER_FIX)
        card = self.second_fix()
        self.assertEqual(self.ok(*self.escalate(card)), {
            "card": card, "issue": 19, "model": "m-strong", "requeued": True})
        self.assertEqual(self.traces(), [self.OTHER_FIX, self.second_trace()])
        self.assertEqual(self.hermes_writes(), [
            ["set-model", card, "m-strong"],
            ["comment", card, "escalation: too hard"],
            ["unblock", card, "--reason", "escalated"]])
        self.assertEqual((self.task(card)["status"], self.task(card)["model_override"]),
                         ("ready", "m-strong"))

    def test_a_fix_worker_has_no_second_escalation(self):
        for first in ("escalated: earlier reason", "escalated to Opus: earlier reason"):
            with self.subTest(first=first):
                before = [self.OTHER_FIX,
                          f"{first}\n\ncard: t_old\nbranch: {self.SECOND_FIX}\nruns: 0"]
                self.comments(*before)
                card = self.second_fix()
                self.hermes_log.unlink(missing_ok=True)
                result = self.cli(*self.escalate(card))
                self.assertEqual((result.returncode, result.stdout, result.stderr),
                                 (3, "", "cards.py: forge: issue 19 was already escalated\n"))
                self.assertEqual(self.traces(), before)
                self.assertEqual(self.hermes_writes(), [])

    def test_a_stopped_escalation_of_a_fix_worker_goes_on_beside_another_one(self):
        for other in ("before", "after"):
            with self.subTest(other=other):
                self.comments(*([self.OTHER_FIX] if other == "before" else []))
                card = self.second_fix()
                self.set_hermes(**{**self.hermes(), "failOn": f"set-model {card} m-strong"})
                self.assertEqual(self.cli(*self.escalate(card)).returncode, 1)
                if other == "after":
                    self.comments(self.second_trace(), self.OTHER_FIX)
                before = self.traces()
                self.ok(*self.escalate(card))
                self.assertEqual(self.traces(), before)
                self.assertEqual((self.task(card)["status"], self.task(card)["model_override"]),
                                 ("ready", "m-strong"))

    def test_an_escalation_without_a_branch_line_does_not_count_for_a_fix_worker(self):
        self.comments("escalated: too hard")
        card = self.second_fix()
        self.ok(*self.escalate(card))
        self.assertEqual(self.traces(), ["escalated: too hard", self.second_trace()])

    def test_both_are_refused_after_the_last_round(self):
        self.settings(designWorker=None)
        self.used(2)
        for step, command, model in (("escalation", self.escalate, "m-std"),
                                     ("tier step", self.step_up, "m-light")):
            with self.subTest(step=step):
                self.assert_refused(command(self.card(model, status="blocked")), (
                    f"{step}: #19 has had 2 of 2 repair rounds; set status:needs-feedback and "
                    "ask the operator"), 3)

    def test_after_the_last_round_a_fix_worker_keeps_the_label_of_the_tracking_issue(self):
        self.settings(designWorker=None)
        self.comments(*[f"repair round {k} of 2: m\n\ncard: t_old\nbranch: fix/19-ci"
                        for k in (1, 2)])
        for step, command, model in (("rework", self.argv, "m-std"),
                                     ("escalation", self.escalate, "m-std"),
                                     ("tier step", self.step_up, "m-light")):
            with self.subTest(step=step):
                card = self.card(model, status="blocked", branch_name="fix/19-ci")
                self.assert_refused(command(card), (
                    f"{step}: #19 has had 2 of 2 repair rounds; keep the label of the tracking "
                    "issue and ask the operator"), 3)

    def test_a_rerun_of_the_last_one_is_not_refused(self):
        self.settings(designWorker=None)
        for command, model in ((self.escalate, "m-std"), (self.step_up, "m-light")):
            with self.subTest(command=command.__name__):
                self.used(1)
                card = self.card(model, status="blocked")
                target = "m-strong" if model == "m-std" else "m-std"
                self.set_hermes(**{**self.hermes(), "failOn": f"set-model {card} {target}"})
                self.assertEqual(self.cli(*command(card)).returncode, 1)
                self.ok(*command(card))
                self.assertEqual(len(self.traces()), 2)


class HalfStepOfTheOldVersionTest(RoundCase):
    """`escalate` and `step-up` after a comment without the line `runs: ` (12.118)."""

    # command, its extra arguments, the old model, the new model, the comment, the card comment,
    # the reason of the new start
    STEPS = (
        ("escalate", ("--reason", "too hard"), "m-std", "m-strong", "escalated: too hard",
         "escalation: too hard", "escalated"),
        ("step-up", ("--reason", "too weak"), "m-light", "m-std",
         "worker moved to the standard tier: too weak", "tier step: too weak", "tier step"))

    def steps(self):
        for command, extra, *rest in self.STEPS:
            yield [command, "--issue", "19", "--card", "t_review01", *extra], *rest

    def test_goes_on_after_the_comment_of_the_old_version(self):
        for argv, old, new, trace, note, reason in self.steps():
            for status, start in (("review", "reopen-review"), ("blocked", "unblock")):
                with self.subTest(command=argv[0], status=status):
                    self.comments(trace)
                    card = self.card(old, status=status)
                    self.hermes_log.unlink(missing_ok=True)
                    self.assertEqual(self.ok(*argv), {
                        "card": card, "issue": 19, "model": new, "requeued": True})
                    self.assertEqual(self.traces(), [trace])
                    self.assertEqual(self.hermes_writes(), [
                        ["set-model", card, new], ["comment", card, note],
                        [start, card, "--reason", reason]])
                    self.assertEqual(self.task(card)["status"], "ready")
                    # The worker came back on the new model, so the step is over.
                    self.came_back(card, status)
                    self.assert_over(argv, new)

    def assert_over(self, argv, model):
        if argv[0] == "escalate":
            self.assert_refused(argv, "forge: issue 19 was already escalated", 3)
        else:
            self.assert_refused(argv, f"show: card t_review01 runs on {model}, not modelLight", 2)

    def test_goes_on_after_the_last_round(self):
        # The comment is the last round itself, so the limit does not stop its rerun.
        self.settings(designWorker=None)
        for argv, old, _, trace, _, _ in self.steps():
            with self.subTest(command=argv[0]):
                self.comments("repair round 1 of 2: m", trace)
                self.card(old)
                self.ok(*argv)
                self.assertEqual(self.first_lines(), ["repair round 1 of 2: m", trace])

    def test_a_finished_one_is_refused(self):
        for argv, _, new, trace, _, _ in self.steps():
            for status in ("review", "blocked"):
                with self.subTest(command=argv[0], status=status):
                    self.comments(trace)
                    self.card(new, status=status)
                    self.assert_over(argv, new)

    def test_a_card_that_started_is_refused(self):
        for status in ("ready", "running"):
            with self.subTest(status=status):
                self.comments("escalated: too hard")
                self.card(status=status)
                self.assert_refused(next(self.steps())[0],
                                    "forge: issue 19 was already escalated", 3)

    def test_an_escalation_with_another_reason_or_before_a_later_round_is_refused(self):
        for bodies in (["escalated: another reason"],
                       ["escalated: too hard", "repair round 2 of 3: m-strong"]):
            with self.subTest(bodies=bodies):
                self.comments(*bodies)
                self.card()
                self.assert_refused(next(self.steps())[0],
                                    "forge: issue 19 was already escalated", 3)


class SessionCardTest(RoundCase):
    """A card that a session of a card made with `kanban_create`: it has no branch (12.118)."""

    FIX = "fix/19-ci"
    STATUSES = ("ready", "running", "review", "blocked")

    def session_card(self, cid="t_new", status="ready", body=None, branch=BRANCH, k=1, more="",
                     **task):
        return self.card(cid=cid, status=status, branch_name=None, body=body or (
            f"{self.BODY}branch: {branch}\npreviousCard: t_review01\nrepairRound: {k} of 3\n"
            f"findings:\nCriterion 2 is unmet.\n{more}"), **task)

    def round_comment(self, k, card="t_review01", branch=BRANCH, runs=0):
        return f"repair round {k} of 3: m\n\ncard: {card}\nbranch: {branch}\nruns: {runs}"

    def assert_open(self, argv, card, status):
        self.assert_refused(argv, (
            f"{argv[0]}: issue #19 has the open card {card} in {status}; write its missing comment "
            "first, as SKILL.md Phase 0 step 12 says"), 2)

    def use_fix_tree(self):
        git(self.project, "worktree", "remove", str(self.tree))
        self.tree = self.project / ".worktrees" / "fix_19_ci"
        git(self.project, "worktree", "add", "-q", "-b", self.FIX, str(self.tree), "origin/main")
        git(self.tree, "push", "-q", "origin", self.FIX)
        prs = self.gh()["prs"]
        prs["34"]["branch"] = self.FIX
        self.set_gh(**{**self.gh(), "prs": prs})

    def test_rework_starts_no_second_worker_beside_the_card_of_a_session(self):
        for k in (1, 3):
            for status in self.STATUSES:
                for old in ("review", "blocked"):
                    with self.subTest(round=k, status=status, old=old):
                        self.set_hermes(cards={}, keys={})
                        self.comments(*[self.round_comment(i) for i in range(1, k + 1)])
                        card = self.card(status=old)
                        self.session_card(status=status, k=k)
                        self.assert_open(self.argv(card), "t_new", status)
                        self.assert_open(self.argv(card, "--conflict"), "t_new", status)

    def test_each_mark_of_the_card_is_enough(self):
        card = self.card()
        for name, task in (
                ("the worktree", {"body": self.BODY}),
                ("the line branch", {"body": f"branch:       {BRANCH}   (made by the launch)\n",
                                     "workspace_path": "/elsewhere"}),
                ("the line previousCard", {"body": f"previousCard: {card}\n",
                                           "workspace_path": "/elsewhere"})):
            with self.subTest(mark=name):
                self.session_card(**task)
                self.assert_open(self.argv(card), "t_new", "ready")

    def test_a_card_that_cannot_run_or_is_no_worker_of_the_issue_does_not_count(self):
        for name, task in (
                ("done", {"status": "done"}), ("archived", {"status": "archived"}),
                ("a checker", {"assignee": "if-checker", "body": f"branch: {BRANCH}\n",
                               "workspace_path": "/other"}),
                ("another issue", {"body": "branch: issue/190-x\n", "workspace_path": "/other"}),
                ("a branch in the findings", {"body": f"findings:\nbranch: {BRANCH}\n",
                                              "workspace_path": "/other"})):
            with self.subTest(card=name):
                self.set_hermes(cards={}, keys={})
                self.comments()
                card = self.card()
                self.session_card(**task)
                self.assertEqual(self.ok(*self.argv(card))["round"], 1)

    def test_a_fix_worker_of_another_branch_does_not_stop_it(self):
        self.use_fix_tree()
        for k in (1, 3):
            with self.subTest(round=k):
                self.set_hermes(cards={}, keys={})
                self.comments(*[self.round_comment(i, "t_o", self.FIX) for i in range(1, k)])
                card = self.card(branch_name=self.FIX, workspace_path=str(self.tree))
                for cid, branch, tree in (("t_fix", "fix/19-other", "fix_19_other"),
                                          ("t_member", BRANCH, "worker_19")):
                    self.session_card(cid, "running", body=f"branch: {branch}\n",
                                      workspace_path=str(self.project / ".worktrees" / tree))
                self.assertEqual(self.ok(*self.argv(card))["round"], k)

    def test_a_fix_worker_of_the_same_branch_stops_it(self):
        self.use_fix_tree()
        card = self.card(branch_name=self.FIX, workspace_path=str(self.tree))
        self.session_card(branch=self.FIX, workspace_path="/elsewhere")
        self.assert_open(self.argv(card), "t_new", "ready")

    def test_rework_keeps_the_tracking_label_for_a_fix_worker_of_a_session_after_its_last_round(self):
        # The card has no branch_name, so only the line `branch: ` of its brief says it is a fix worker.
        self.use_fix_tree()
        self.comments(*[self.round_comment(i, "t_o", self.FIX) for i in (1, 2, 3)])
        card = self.session_card(status="review", branch=self.FIX, k=3, workspace_path=str(self.tree))
        self.assert_refused(self.argv(card), (
            "rework: #19 has had 3 of 3 repair rounds; keep the label of the tracking issue and "
            "ask the operator"), 3)

    def test_the_card_that_a_session_replaced_does_not_stop_the_newer_one(self):
        # A session cannot archive a card, so the replaced ones stay in the status that they had.
        for first, second in (("blocked", "review"), ("triage", "review"), ("review", "triage")):
            with self.subTest(first=first, second=second):
                self.set_hermes(cards={}, keys={})
                self.comments()
                self.card(status=first)
                self.session_card("t_second", second)
                self.session_card("t_third", "review",
                                  body=f"branch: {BRANCH}\npreviousCard: t_second\n")
                self.assertEqual(self.ok(*self.argv("t_third"))["card"], "t_third")
                self.set_task("t_second", status="review")
                self.assert_open(self.argv("t_second"), "t_third", "ready")

    def test_a_replaced_card_that_runs_stops_the_newer_one(self):
        for status in ("ready", "running"):
            with self.subTest(status=status):
                self.card(status=status)
                self.assert_open(self.argv(self.session_card(status="review")), "t_review01", status)

    def test_a_card_of_a_session_beside_a_stopped_round_3_stops_its_rerun(self):
        self.used(2)
        old = self.card()
        first = self.ok(*self.argv(old))
        self.comments(*self.traces()[:3])
        self.session_card(status="running", k=3)
        self.assert_open(self.argv(old), "t_new", "running")
        self.set_task("t_new", status="archived")
        self.assertEqual(self.ok(*self.argv(old)), first)

    def test_an_archived_card_of_another_run_is_not_the_card_of_round_3(self):
        # A card for a checkpoint names the old card, too, and it is no card of the round.
        self.used(2)
        old = self.card()
        self.session_card(status="archived", body=f"branch: {BRANCH}\npreviousCard: {old}\n")
        self.set_hermes(**{**self.hermes(), "failCreate": True})
        self.assertEqual(self.cli(*self.argv(old)).returncode, 1)
        out = self.ok(*self.argv(old))
        self.assertEqual((out["card"], out["round"]), ("t_00000003", 3))

    def test_a_fix_card_without_a_branch_has_its_own_three_rounds(self):
        self.use_fix_tree()
        other = "fix/19-other"
        self.comments(self.round_comment(1, "t_x", other), self.round_comment(2, "t_x", other))
        card = self.session_card(status="blocked", branch=self.FIX, workspace_path=str(self.tree),
                                 more=f"branch: {other}\n")
        self.assertEqual([self.next_round(card)["round"] for _ in range(2)], [1, 2])
        self.assertEqual(self.traces()[2:], [
            f"repair round 1 of 3: m-std\n\ncard: {card}\nbranch: {self.FIX}\nruns: 1",
            f"repair round 2 of 3: m-strong\n\ncard: {card}\nbranch: {self.FIX}\nruns: 2"])
        self.assertEqual(self.next_round(card), {
            "card": "t_00000002", "issue": 19, "requeued": True, "round": 3, "of": 3,
            "model": "g-design", "provider": "g-vendor", "previousCard": card,
            "branch": self.FIX, "pr": 34, "worktree": str(self.tree)})
        self.assertEqual(self.traces()[4:], [
            f"repair round 3 of 3: g-design\n\ncard: {card}\nbranch: {self.FIX}\nruns: 3",
            "fix worker launched: t_00000002"])
        self.assertEqual(self.task("t_00000002")["branch_name"], self.FIX)

    # command and its reason, the old model, the new model, the comment of the session
    STEPS = ((("escalate", "--reason", "too hard"), "m-std", "m-strong", "escalated: too hard"),
             (("step-up", "--reason", "too weak"), "m-light", "m-std",
              "worker moved to the standard tier: too weak"))

    def steps(self):
        """Yield (argv, old model, new model, comment) on an empty board and an empty issue."""
        for command, old, new, trace in self.STEPS:
            self.set_hermes(cards={}, keys={})
            self.comments()
            yield [*command, "--issue", "19", "--card", "t_review01"], old, new, trace

    def test_escalate_and_step_up_start_no_second_worker_beside_the_card_of_a_session(self):
        # Contract 12.120. The session posted its comment, or it stopped before that, too.
        for argv, model, _, trace in self.steps():
            for status in self.STATUSES:
                for old in ("review", "blocked"):
                    for bodies in ([], [trace], [f"{trace}\n\ncard: t_review01"]):
                        with self.subTest(command=argv[0], status=status, old=old, bodies=bodies):
                            self.comments(*bodies)
                            self.card(model, status=old)
                            self.session_card(status=status)
                            self.assert_open(argv, "t_new", status)

    def test_escalate_and_step_up_go_on_without_an_open_card_of_a_session(self):
        for argv, model, new, trace in self.steps():
            for status in ("done", "archived"):
                with self.subTest(command=argv[0], status=status):
                    self.comments(trace)
                    self.card(model)
                    self.session_card(status=status)
                    self.assertEqual(self.ok(*argv), {
                        "card": "t_review01", "issue": 19, "model": new, "requeued": True})
                    self.assertEqual(self.traces(), [trace])

    def test_escalate_and_step_up_start_the_card_that_replaced_an_open_one(self):
        for replaced in ("blocked", "triage"):
            for argv, model, new, _ in self.steps():
                with self.subTest(command=argv[0], replaced=replaced):
                    self.card(status=replaced)
                    self.session_card(status="review", model=model)
                    self.assertEqual(self.ok(*argv[:-1], "t_new"), {
                        "card": "t_new", "issue": 19, "model": new, "requeued": True})

    def test_a_finished_step_keeps_its_message_beside_an_open_card(self):
        messages = {"escalate": ("forge: issue 19 was already escalated", 3),
                    "step-up": ("show: card t_review01 runs on m-std, not modelLight", 2)}
        for argv, _, new, trace in self.steps():
            with self.subTest(command=argv[0]):
                self.comments(trace)
                self.card(new)
                self.session_card()
                self.assert_refused(argv, *messages[argv[0]])

    def test_the_last_round_keeps_its_message_beside_an_open_card(self):
        for (argv, model, _, _), step in zip(self.steps(), ("escalation", "tier step")):
            with self.subTest(command=argv[0]):
                self.used(3)
                self.card(model)
                self.session_card()
                self.assert_refused(argv, (
                    f"{step}: #19 has had 3 of 3 repair rounds; set status:needs-feedback and "
                    "ask the operator"), 3)

    def test_the_open_card_wins_over_the_worker_limit(self):
        (self.project / ".issue-flow.json").write_text(
            '{"forge": {"type": "github"}, "concurrency": 1}')
        for argv, model, _, _ in self.steps():
            with self.subTest(command=argv[0]):
                self.card(model)
                self.session_card(status="running")
                self.assert_open(argv, "t_new", "running")

    def returns(self):
        """Yield (argv, the status that the command takes, its output, its writes) (12.121)."""
        findings = self.findings.read_text().strip()
        for argv, status, out, writes in (
                (["answer", "--text-file", str(self.findings), "--status", "status:in-progress"],
                 "blocked", {"requeued": True, "status": "status:in-progress"},
                 [["comment", findings], ["unblock", "--reason", "answered"]]),
                (["checkpoint", "--remaining", "the tests"], "review", {"k": 1},
                 [["comment", "checkpoint 1: continue from the pushed branch. Remaining: the tests"],
                  ["reopen-review", "--reason", "checkpoint 1"]])):
            self.set_hermes(cards={}, keys={})
            self.comments(labels=["status:in-review"])
            self.hermes_log.unlink(missing_ok=True)
            yield argv, status, out, writes

    def assert_returned(self, argv, card, out, writes):
        """The command queues the card, with its whole output and each write on the board."""
        self.assertEqual(self.ok(*argv, "--issue", "19", "--card", card),
                         {"card": card, "issue": 19, **out})
        self.assertEqual(self.hermes_writes(), [[w[0], card, *w[1:]] for w in writes])
        self.assertEqual(self.task(card)["status"], "ready")
        checkpoint = argv[0] == "checkpoint"
        self.assertEqual(self.traces(), [
            f"checkpoint 1: the tests, replacement spawned\n\ncard: {card}\nbranch: {BRANCH}\nruns: 0"]
            if checkpoint else [])
        self.assertEqual(self.gh()["labels"],
                         ["status:in-review" if checkpoint else "status:in-progress"])

    def test_answer_and_checkpoint_start_no_second_worker_beside_the_card_of_a_session(self):
        for argv, old, _, _ in self.returns():
            for status in self.STATUSES:
                for bodies in ([], ["checkpoint 1: the tests, replacement spawned"]):
                    with self.subTest(command=argv[0], status=status, bodies=bodies):
                        self.comments(*bodies)
                        card = self.card(status=old)
                        # A card for an answer or a checkpoint is no round.
                        self.session_card(status=status, body=(
                            f"{self.BODY}branch: {BRANCH}\npreviousCard: {card}\n"))
                        self.assert_open([*argv, "--issue", "19", "--card", card], "t_new", status)

    def test_answer_and_checkpoint_work_without_an_open_card_of_a_session(self):
        for other in (None, "done", "archived"):
            for argv, old, out, writes in self.returns():
                with self.subTest(command=argv[0], other=other):
                    card = self.card(status=old)
                    if other:
                        self.session_card(status=other)
                    self.assert_returned(argv, card, out, writes)

    def test_answer_and_checkpoint_start_the_card_that_replaced_an_open_one(self):
        for replaced in ("review", "blocked", "triage"):
            for argv, old, out, writes in self.returns():
                with self.subTest(command=argv[0], replaced=replaced):
                    self.card(status=replaced)
                    self.assert_returned(argv, self.session_card(status=old), out, writes)

    def test_answer_and_checkpoint_start_the_card_of_a_round_3_that_stopped_half_way(self):
        # Round 3 archives the old card first. Only the comment of the new card is missing.
        for argv, old, out, writes in self.returns():
            with self.subTest(command=argv[0]):
                self.card(status="archived")
                card = self.session_card(status=old, k=3)
                self.set_task(card, branch_name=BRANCH)
                expected = "blocked or triage" if argv[0] == "answer" else old
                self.assert_refused([*argv, "--issue", "19", "--card", "t_review01"],
                                    f"show: card t_review01 is archived; expected {expected}", 2)
                self.assert_returned(argv, card, out, writes)

    def test_the_open_card_wins_over_the_limit_for_answer_and_checkpoint(self):
        (self.project / ".issue-flow.json").write_text(
            '{"forge": {"type": "github"}, "concurrency": 1}')
        for argv, old, _, _ in self.returns():
            with self.subTest(command=argv[0]):
                card = self.card(status=old)
                self.session_card(status="running")
                self.assert_open([*argv, "--issue", "19", "--card", card], "t_new", "running")

    def test_an_answer_that_only_sets_the_label_is_not_refused(self):
        argv = next(self.returns())[0]
        card = self.card(status="ready")
        self.patch_card(card, comments=[
            {"author": "pm", "body": self.findings.read_text().strip()}])
        self.session_card()
        self.ok(*argv, "--issue", "19", "--card", card)
        self.assertEqual(self.hermes_writes(), [])
        self.assertEqual(self.gh()["labels"], ["status:in-progress"])

    # The subcommands of `cards.py` that queue no worker card again (12.121). Each other one must
    # look for another open card. Add a new subcommand here only when it queues no such card.
    QUEUE_NO_WORKER_AGAIN = {
        "launch",  # It makes a first card, and it has its own look (12.113).
        "requeue",  # It changes no work, and frees a card that Hermes holds back (12.41).
        "quota-switch",  # Its card is in `ready` already (12.202).
        "check", "verify", "review-card",  # They make a card of another profile.
        "check-verdict", "verify-verdict", "block-reason", "wait",  # They only read cards.
        "merge", "finish", "sweep"}  # They end a card, or remove what it left.

    def commands_without_a_look(self, script):
        """Return each subcommand that can start a worker card beside the card of a session.

        The parser of the script gives the subcommands and the arguments that each one needs.
        """
        with mock.patch.object(sys.modules[__name__], "SCRIPT", script):
            parser = load_cards().build_parser()
            commands = next(a.choices for a in parser._actions if a.dest == "command")
            self.assertLessEqual(self.QUEUE_NO_WORKER_AGAIN, set(commands))
            found = []
            for name in sorted(set(commands) - self.QUEUE_NO_WORKER_AGAIN):
                argv = [name]
                for action in commands[name]._actions:
                    if action.required:
                        argv += [action.option_strings[0], {
                            "issue": "19", "card": "t_review01"}.get(
                                action.dest, str(self.findings))]
                results = []
                for old in ("review", "blocked"):
                    self.set_hermes(cards={}, keys={})
                    self.comments()
                    self.card("m-light", status=old)  # `step-up` takes only this model.
                    self.session_card()
                    before = self.world()
                    result = self.cli(*argv)
                    results.append((result.returncode, result.stdout, result.stderr,
                                    self.world() == before))
                refusal = (2, "", (
                    f"cards.py: {name}: issue #19 has the open card t_new in ready; write its "
                    "missing comment first, as SKILL.md Phase 0 step 12 says\n"), True)
                # A command can refuse one of the two statuses, but it never writes.
                if refusal not in results or not all(r[0] and r[3] for r in results):
                    found.append(name)
            return found

    def test_each_command_that_queues_a_worker_card_again_looks_for_an_open_one(self):
        self.assertEqual(self.commands_without_a_look(SCRIPT), [])

    def test_a_new_command_without_the_look_is_found(self):
        scripts = self.work / "scripts"
        shutil.copytree(SCRIPT.parent, scripts, ignore=shutil.ignore_patterns("__pycache__"))
        copy = scripts / SCRIPT.name
        text = copy.read_text()
        for old, new in (
                ('    add("requeue", card=req)\n',
                 '    add("requeue", card=req)\n    add("again", issue=req_int, card=req, note=req)\n'),
                ('"requeue": cmd_requeue}',
                 '"requeue": cmd_requeue,\n            "again": lambda ctx, args: '
                 'requeue(ctx, args.card, "review", args.note)}')):
            self.assertEqual(text.count(old), 1)
            text = text.replace(old, new)
        copy.write_text(text)
        self.assertEqual(self.commands_without_a_look(copy), ["again"])

    def test_escalate_and_step_up_write_the_branch_of_the_brief(self):
        for argv, model in ((["escalate", "--reason", "x"], "m-std"),
                            (["step-up", "--reason", "x"], "m-light")):
            with self.subTest(command=argv[0]):
                self.comments()
                card = self.session_card(status="review", branch=self.FIX, model=model)
                self.ok(*argv, "--issue", "19", "--card", card)
                self.assertEqual(self.traces()[0].splitlines()[2:], [
                    f"card: {card}", f"branch: {self.FIX}", "runs: 0"])

    def test_the_branch_of_the_card_wins_over_the_line(self):
        card = self.session_card(status="review", branch="fix/19-other")
        self.set_task(card, branch_name=BRANCH)
        self.ok(*self.argv(card))
        self.assertIn(f"branch: {BRANCH}", self.traces()[0].splitlines())


class TriageCase(RoundCase):
    """The helpers for a worker card that Hermes put into `triage` (12.122)."""

    OLD, NEW = "t_review01", "t_00000002"
    TRACE = f"worker launched: {NEW}"
    FINDINGS = "Criterion 2 is unmet: the demo stops."
    # command and its arguments, the old model, the new model, the first line on the issue,
    # the end of the new brief
    COMMANDS = (
        (("answer", "--status", "status:in-progress"), "m-std", "m-std", None,
         f"answer:\n  {FINDINGS}\n"),
        (("step-up", "--reason", "too weak"), "m-light", "m-std",
         "worker moved to the standard tier: too weak", f"tier step: too weak\n\n  {FINDINGS}\n"),
        (("escalate", "--reason", "too hard"), "m-std", "m-strong", "escalated: too hard",
         f"escalation: too hard\n\n  {FINDINGS}\n"))

    def triage_card(self, model="m-std", **task):
        card = self.card(model, status="triage", **task)
        self.patch_card(card, runs=[{"profile": "if-worker", "outcome": "blocked"}] * 2)
        return card

    def cases(self):
        """Yield (argv, old model, new model, comments of the issue, brief, output) for each command.

        The card is in `triage` each time.
        """
        for (name, *extra), old, new, first, end in self.COMMANDS:
            self.start(old)
            argv = [name, *extra, "--issue", "19", "--card", self.OLD,
                    "--text-file" if name == "answer" else "--findings-file", str(self.findings)]
            note = [f"{first}\n\ncard: {self.OLD}\nbranch: {BRANCH}\nruns: 2"] if first else []
            out = {"card": self.NEW, "issue": 19, "requeued": True, "previousCard": self.OLD,
                   **({"model": new} if first else {"status": "status:in-progress"})}
            yield argv, old, new, note, self.brief_of(end), out

    def start(self, model):
        """Make an empty board and an empty issue, with the card in `triage` and its worktree."""
        self.set_hermes(cards={}, keys={})
        self.comments(labels=["status:needs-feedback"])
        self.hermes_log.unlink(missing_ok=True)
        if not self.tree.exists():
            git(self.project, "worktree", "add", "-q", str(self.tree), BRANCH)
        self.triage_card(model, max_runtime_seconds=7200)

    def brief_of(self, end, pr=True):
        return (f"{self.BODY}\nThis is not a first run. Continue the branch"
                f"{' and its pull request' if pr else ''}. Read the comments of the previous card "
                f"with kanban_show, too.\npreviousCard: {self.OLD}\n"
                f"{'pullRequest: #34' + chr(10) if pr else ''}{end}")

    def assert_done(self, argv, model, note, brief, out):
        """The board has one new card, the issue one comment of each kind, and nothing is lost."""
        self.assertEqual({c: d["task"]["status"] for c, d in self.hermes()["cards"].items()},
                         {self.OLD: "archived", self.NEW: "ready"})
        self.assertEqual(self.task(self.NEW), {
            "id": self.NEW, "status": "ready", "assignee": "if-worker", "title": "#19 demo",
            "branch_name": BRANCH, "workspace_path": str(self.tree), "model_override": model,
            "provider_override": None, "body": brief})
        self.assertEqual([c["body"] for c in self.hermes()["cards"][self.OLD]["comments"]],
                         [f"continued on a new card: cards.py {argv[0]}"])
        self.assertEqual(self.hermes()["cards"][self.NEW]["comments"], [])
        self.assertEqual(self.traces(), [*note, self.TRACE])
        self.assertEqual(self.gh()["labels"], [out.get("status", "status:needs-feedback")])
        self.assertEqual(git(self.tree, "branch", "--show-current"), BRANCH)
        self.assertEqual(git(self.tree, "rev-parse", "HEAD"), self.head)


class TriageTest(TriageCase):
    """A worker card that blocked twice for one reason: Hermes put it into `triage` (12.122)."""

    def test_each_command_goes_on_with_a_new_card(self):
        for argv, _, model, note, brief, out in self.cases():
            self.assertEqual(self.ok(*argv), out)
            self.assert_done(argv, model, note, brief, out)
            writes = self.hermes_writes()
            self.assertEqual(writes[:2], [
                ["comment", self.OLD, f"continued on a new card: cards.py {argv[0]}"],
                ["archive", self.OLD]])
            body_file = writes[2][writes[2].index("--body-file") + 1]
            self.assertEqual(writes[2:], [[
                "create", "#19 demo", "--assignee", "if-worker", "--workspace",
                f"worktree:{self.tree}", "--branch", BRANCH, "--body-file", body_file, "--skill",
                "issue-flow-worker", "--idempotency-key", f"if-issue:19:after:{self.OLD}",
                "--model", model, "--max-runtime", "7200", "--json"]])

    def test_without_an_open_pull_request_the_brief_names_none(self):
        pr = self.gh()["prs"]["34"]
        for prs in ({}, {"34": {**pr, "state": "CLOSED"}}):
            self.set_gh(**{**self.gh(), "prs": prs})
            for (argv, _, model, note, _, out), command in zip(self.cases(), self.COMMANDS):
                self.assertEqual(self.ok(*argv), out)
                self.assert_done(argv, model, note, self.brief_of(command[-1], pr=False), out)

    def test_a_branch_that_was_never_pushed_stays(self):
        git(self.project, "worktree", "remove", str(self.tree))
        git(self.project, "branch", "-D", BRANCH)
        git(self.project, "push", "-q", "origin", "--delete", BRANCH)
        git(self.project, "worktree", "add", "-q", "-b", BRANCH, str(self.tree), "origin/main")
        self.head = git(self.tree, "rev-parse", "HEAD")
        self.set_gh(**{**self.gh(), "prs": {}})
        for (argv, _, model, note, _, out), command in zip(self.cases(), self.COMMANDS):
            self.assertEqual(self.ok(*argv), out)
            self.assert_done(argv, model, note, self.brief_of(command[-1], pr=False), out)
        argv = next(self.cases())[0]
        self.commit("c.txt")
        self.assert_refused(argv, f"answer: the branch {BRANCH} has 1 commit not on origin; push first")
        git(self.project, "worktree", "remove", "--force", str(self.tree))
        git(self.project, "branch", "-D", BRANCH)
        self.assert_refused(argv, (
            f"answer: the branch {BRANCH} is not on origin and not in this repository"))

    def test_a_rerun_after_each_stop_finishes_the_same_work(self):
        mark = "continued on a new card: cards.py {}"
        stops = {
            "the first write": lambda name: {"failOn": f"comment {self.OLD} {mark.format(name)}"},
            "the mark on the card": lambda name: {"failOn": f"archive {self.OLD}"},
            "the archive": lambda name: {"failCreate": True},
            "the worktree": lambda name: {"failCreate": True}}
        for stop, state in stops.items():
            for argv, _, model, note, brief, out in self.cases():
                with self.subTest(command=argv[0], after=stop):
                    self.set_hermes(**{**self.hermes(), **state(argv[0])})
                    self.assertEqual(self.cli(*argv).returncode, 1)
                    self.assertEqual(len(self.hermes()["cards"]), 1)
                    self.assertEqual(self.traces(), note)
                    if stop == "the archive":
                        git(self.project, "worktree", "remove", str(self.tree))
                    self.assertEqual(self.ok(*argv), out)
                    self.assert_done(argv, model, note, brief, out)

    def test_a_rerun_after_the_new_card_was_made_writes_only_the_rest(self):
        for argv, _, model, note, brief, out in self.cases():
            self.ok(*argv)
            for labels in (["status:needs-feedback"], [out.get("status", "status:needs-feedback")]):
                with self.subTest(command=argv[0], labels=labels):
                    self.comments(*note, labels=labels)
                    self.hermes_log.unlink()
                    self.assertEqual(self.ok(*argv), out)
                    self.assertEqual(self.hermes_writes(), [])
                    self.assert_done(argv, model, note, brief, out)
            # Nothing is left to do now, so one more run changes nothing.
            before = self.world()
            self.assertEqual(self.ok(*argv), out)
            self.assertEqual(self.world(), before)

    def test_a_late_rerun_keeps_a_newer_label(self):
        for status, labels in (("running", "status:in-review"), ("review", "status:in-review"),
                               ("blocked", "status:needs-feedback")):
            argv, _, _, _, _, out = next(self.cases())
            with self.subTest(status=status):
                self.ok(*argv)
                self.came_back(self.NEW, status)
                self.comments(labels=[labels])
                self.assertEqual(self.assert_only_the_comment(argv, self.TRACE, [labels]), out)

    def test_a_card_that_went_on_already_is_refused(self):
        for argv, *_ in self.cases():
            self.ok(*argv)
            for status in ("review", "blocked", "triage"):
                with self.subTest(status=status):
                    self.came_back(self.NEW, status)
                    self.assert_refused(argv, (
                        f"show: card {self.OLD} is archived; card {self.NEW} has gone on with its "
                        "work"), 2)

    def test_a_rerun_reports_no_queue_for_a_new_card_that_cannot_run(self):
        # Contract 12.123. Nothing queues such a card, whatever comments the issue has.
        for argv, _, _, note, _, _ in self.cases():
            self.ok(*argv)
            for bodies in ([*note, self.TRACE], note):
                for status in ("archived", "done"):
                    for other in ("done", "running"):
                        with self.subTest(command=argv[0], bodies=bodies, status=status, other=other):
                            self.comments(*bodies, labels=["status:needs-feedback"])
                            self.set_task(self.NEW, status=status)
                            self.card(cid="t_other", status=other)
                            self.assert_refused(argv, (
                                f"{argv[0]}: the card {self.NEW} that goes on for card {self.OLD} "
                                f"is {status}; launch the issue again or ask the operator"), 2)

    def test_the_state_of_the_new_card_decides_before_the_count_of_the_rounds(self):
        # Contract 12.123. The new card had more rounds since then, so the step is not the newest.
        dead = (f"the card {self.NEW} that goes on for card {self.OLD} is {{}}; launch the issue "
                "again or ask the operator")
        gone = f"show: card {self.OLD} is archived; card {self.NEW} has gone on with its work"
        for argv, _, _, note, _, out in self.cases():
            self.ok(*argv)
            steps = [note, [n.splitlines()[0] for n in note]]  # An older version wrote no lines.
            for step in steps[:1 + len(note)]:
                for last in (2, 3):
                    rounds = [f"repair round {k} of 3: m\n\ncard: {self.NEW}\nbranch: {BRANCH}\nruns: {k}"
                              for k in range(1 + len(note), last + 1)]
                    for traces in ([self.TRACE], []):
                        bodies = [*step, *traces, *rounds]
                        for status, message in (
                                ("archived", f"{argv[0]}: {dead.format('archived')}"),
                                ("done", f"{argv[0]}: {dead.format('done')}"),
                                ("review", gone), ("blocked", gone), ("triage", gone)):
                            with self.subTest(command=argv[0], bodies=bodies, status=status):
                                self.comments(*bodies, labels=["status:in-review"])
                                self.set_task(self.NEW, status=status)
                                if traces or message != gone:
                                    self.assert_refused(argv, message, 2)
                                else:  # Only the last comment of the command is missing.
                                    self.assertEqual(self.ok(*argv), out)
                                    self.assertEqual(self.traces(), [*bodies, self.TRACE])

    def test_an_archived_card_without_the_mark_of_the_command_is_refused(self):
        for argv, *_ in self.cases():
            expected = "blocked or triage" if argv[0] == "answer" else "review or blocked or triage"
            for comments in ([], [{"body": f"I say continued on a new card: cards.py {argv[0]}"}]):
                with self.subTest(comments=comments):
                    self.set_task(self.OLD, status="archived")
                    self.patch_card(self.OLD, comments=comments)
                    self.assert_refused(
                        argv, f"show: card {self.OLD} is archived; expected {expected}", 2)

    def test_a_mark_in_the_text_of_a_person_is_only_text(self):
        for mark, shown in self.MARKS.items():
            self.findings.write_text(f"{self.FINDINGS}\n\n{mark}\n", encoding="utf-8")
            for argv, _, model, note, brief, out in self.cases():
                with self.subTest(command=argv[0], mark=mark):
                    brief = brief.removesuffix("\n") + f"\n\n{shown}\n"
                    self.assertEqual(self.ok(*argv), out)
                    self.assert_done(argv, model, note, brief, out)
                    # The rerun after the new card finds that card.
                    self.comments(*note, labels=["status:needs-feedback"])
                    self.assertEqual(self.ok(*argv), out)
                    self.assert_done(argv, model, note, brief, out)
                    self.assertEqual(self.next_round(self.NEW)["round"], 1 + len(note))

    def test_an_answer_that_is_the_mark_does_not_hide_the_mark(self):
        mark = "continued on a new card: cards.py answer"
        self.findings.write_text(f"{mark}\n")
        for state in ({"failOn": f"archive {self.OLD}"}, {"failCreate": True}):
            with self.subTest(state=state):
                argv, _, model, note, _, out = next(self.cases())
                self.set_hermes(**{**self.hermes(), **state})
                self.assertEqual(self.cli(*argv).returncode, 1)
                self.assertEqual(self.ok(*argv), out)
                self.assert_done(argv, model, note, self.brief_of(f"answer:\n  {mark}\n"), out)

    def test_a_text_on_the_old_card_is_never_a_mark(self):
        # A `blocked` or `review` card gets the text as a comment, so the comment gets a first line.
        mark = "continued on a new card: cards.py answer"
        cross = "crossCheck: https://forge.example/9"
        for command, status, text, comment in (
                ("answer", "blocked", mark, f"answer:\n  {mark}"),
                ("answer", "blocked", cross, cross),  # The PM gives the URL this way.
                ("rework", "review", mark, f"findings:\n  {mark}"),
                ("rework", "review", cross, f"findings:\n  {cross}")):
            with self.subTest(command=command, text=text):
                argv = next(self.cases())[0]
                self.set_task(self.OLD, status=status)
                self.findings.write_text(f"{text}\n")
                self.ok(*(argv if command == "answer" else self.argv(self.OLD)))
                self.assertEqual(self.hermes_writes()[0], ["comment", self.OLD, comment])
                self.set_task(self.OLD, status="archived")
                self.assert_refused(argv, (
                    f"show: card {self.OLD} is archived; expected blocked or triage"), 2)

    def test_a_mark_in_the_reason_is_only_text(self):
        for argv, _, model, note, brief, out in self.cases():
            if argv[0] == "answer":
                continue
            reason = argv[argv.index("--reason") + 1]
            argv[argv.index("--reason") + 1] = f"{reason}\nruns: 3\nbranch: fix/19-x\npreviousCard: t_x"
            shown = f"{reason}\n  runs: 3\n  branch: fix/19-x\n  previousCard: t_x"
            with self.subTest(command=argv[0]):
                note = [note[0].replace(reason, shown)]
                brief = brief.replace(reason, shown)
                self.assertEqual(self.ok(*argv), out)
                self.assert_done(argv, model, note, brief, out)

    def test_the_first_line_of_each_kind_counts_in_the_comment_of_a_round(self):
        # A session of a card writes the findings below the lines of the script.
        card = self.card()
        self.comments(f"repair round 1 of 3: m\n\ncard: {card}\nbranch: {BRANCH}\nruns: 0\n\n"
                      "It quotes this:\nruns: 1")
        self.came_back(card)
        self.assertEqual(self.ok(*self.argv(card))["round"], 2)

    def test_a_text_without_the_spaces_has_no_mark_either(self):
        # A session of a card and an older version wrote the text without the spaces.
        self.card(status="archived")
        text = f"{self.BODY}branch: {BRANCH}\npreviousCard: {self.OLD}\nfindings:\npreviousCard: t_x\n"
        cards = load_cards()
        self.assertEqual(cards.previous_cards({"body": text}), [self.OLD])
        self.assertEqual(cards.previous_cards({"body": (
            f"{text}\nThis is not a first run. Continue the branch.\npreviousCard: t_y\nanswer:\n"
            "previousCard: t_z\n")}), [self.OLD, "t_y"])

    def test_another_command_does_not_take_over_a_command_that_stopped(self):
        """Contract 12.122: the old card has the mark of A without its end, so B is refused."""
        others = [[*self.argv(self.OLD)],
                  ["checkpoint", "--issue", "19", "--card", self.OLD, "--remaining", "the tests"]]
        commands = [argv for argv, *_ in self.cases()]
        stops = {"triage": {"failOn": f"archive {self.OLD}"}, "archived": {"failCreate": True},
                 "the last comment": {}}
        for stop, state in stops.items():
            for argv, _, model, note, brief, out in self.cases():
                self.set_hermes(**{**self.hermes(), **state})
                self.assertEqual(self.cli(*argv).returncode, 1 if state else 0)
                if not state:
                    self.comments(*note, labels=["status:needs-feedback"])
                status = "triage" if stop == "triage" else "archived"
                for other in [*commands, *others]:
                    if other[0] == argv[0]:
                        continue
                    with self.subTest(stopped=argv[0], after=stop, command=other[0]):
                        self.assert_refused(other, (
                            f"show: card {self.OLD} is {status}; cards.py {argv[0]} stopped before "
                            "its end, so run that command again with the same arguments"), 2)
                self.assertEqual(self.ok(*argv), out)
                self.assert_done(argv, model, note, brief, out)
                # Now that command has its end, so the others see an archived card as before.
                for other in commands:
                    if other[0] != argv[0]:
                        result = self.cli(*other)
                        self.assertNotIn("stopped before its end", result.stderr)
                        self.assertNotEqual(result.returncode, 0)
                self.assert_done(argv, model, note, brief, out)

    def test_the_new_card_can_come_into_triage_again(self):
        argv = next(self.cases())[0]
        self.ok(*argv)
        first = self.task(self.NEW)["body"]
        self.came_back(self.NEW, "triage")
        again = [self.NEW if a == self.OLD else a for a in argv]
        self.assertEqual(self.ok(*again), {
            "card": "t_00000003", "issue": 19, "requeued": True, "status": "status:in-progress",
            "previousCard": self.NEW})
        self.assertEqual(self.task("t_00000003")["body"], first + self.brief_of(
            f"answer:\n  {self.FINDINGS}\n").removeprefix(self.BODY).replace(self.OLD, self.NEW))
        self.assert_refused(argv, (
            f"answer: the card {self.NEW} that goes on for card {self.OLD} is archived; launch the "
            "issue again or ask the operator"), 2)

    def test_the_counts_stay(self):
        cases = self.cases()
        self.ok(*next(cases)[0])
        self.assertEqual(self.next_round(self.NEW)["round"], 1)  # An answer is no round.
        for argv, *_ in cases:
            self.ok(*argv)
            self.assertEqual(self.next_round(self.NEW)["round"], 2)

    def test_an_answer_keeps_the_model_and_the_provider(self):
        for model, provider in (("g-design", "g-vendor"), (None, None)):
            with self.subTest(provider=provider):
                argv = next(self.cases())[0]
                self.set_task(self.OLD, model_override=model, provider_override=provider)
                self.ok(*argv)
                new = self.task(self.NEW)
                self.assertEqual((new["model_override"], new["provider_override"]), (model, provider))

    def test_the_url_of_a_cross_check_comes_into_the_new_brief(self):
        argv = next(self.cases())[0]
        self.set_task(self.OLD, body="issue: #19\ncrossCheck: pending\n")
        self.findings.write_text("crossCheck: https://forge.example/2\n")
        self.ok(*argv)
        self.assertEqual(self.task(self.NEW)["body"], (
            "issue: #19\ncrossCheck: https://forge.example/2\n\nThis is not a first run. Continue the "
            "branch and its pull request. Read the comments of the previous card with kanban_show, "
            f"too.\npreviousCard: {self.OLD}\npullRequest: #34\nanswer:\n"
            "  crossCheck: https://forge.example/2\n"))

    def test_a_fix_worker_keeps_its_names(self):
        branch, tree = "fix/19-ci", self.project / ".worktrees" / "fix_19_ci"
        git(self.project, "worktree", "add", "-q", "-b", branch, str(tree), "origin/main")
        git(tree, "push", "-q", "origin", branch)
        argv = next(self.cases())[0]
        # A session of a card made this one, so only its brief names the branch.
        self.set_task(self.OLD, branch_name=None, workspace_path=str(tree),
                      body=f"branch: {branch}\n")
        # Contract 12.127: the tracking issue keeps its label, so the command has no `--status`.
        at = argv.index("--status")
        self.ok(*argv[:at], *argv[at + 2:])
        self.assertEqual(self.gh()["labels"], ["status:needs-feedback"])
        new = self.task(self.NEW)
        self.assertEqual((new["branch_name"], new["workspace_path"]), (branch, str(tree)))
        self.assertIn(f"if-fix:19:ci:after:{self.OLD}", self.hermes_writes()[-1])
        self.assertEqual(self.traces(), [f"fix {self.TRACE}"])

    def test_a_half_done_step_of_the_old_version_gets_no_second_comment(self):
        cases = self.cases()
        next(cases)
        for argv, _, _, note, _, out in cases:
            for state in ({}, {"failCreate": True}):
                with self.subTest(state=state):
                    self.start("m-light" if argv[0] == "step-up" else "m-std")
                    first = note[0].splitlines()[0]
                    self.comments(first)
                    self.set_hermes(**{**self.hermes(), **state})
                    if state:
                        self.assertEqual(self.cli(*argv).returncode, 1)
                    self.assertEqual(self.ok(*argv), out)
                    self.assertEqual(self.traces(), [first, self.TRACE])

    def test_a_refusal_writes_nothing(self):
        for argv, model, *_ in self.cases():
            name = argv[0]
            self.card(cid="t_new", status="triage", branch_name=None)
            self.assert_refused(argv, (
                f"{name}: issue #19 has the open card t_new in triage; write its missing comment "
                "first, as SKILL.md Phase 0 step 12 says"), 2)
            self.set_task("t_new", status="done")
            self.set_task(self.OLD, branch_name="issue/13-y")
            self.assert_refused(argv, (
                f"{name}: card {self.OLD} has the branch issue/13-y, not a branch of issue #19"))
            self.set_task(self.OLD, branch_name=BRANCH)
            (self.tree / "c.txt").write_text("not committed\n")
            self.assert_refused(argv, (
                f"{name}: the worktree {self.tree} has changes that are not committed; commit and "
                "push them first"))
            (self.tree / "c.txt").unlink()
            self.set_task(self.OLD, body="b" * 8192)
            before = self.world()
            result = self.cli(*argv)
            word = "answer" if name == "answer" else "findings"
            self.assertEqual(result.returncode, 1)
            self.assertRegex(result.stderr, (
                rf"^cards\.py: {name}: the new brief has \d+ characters; the limit is 8192; shorten "
                rf"the {word} or the body of card {self.OLD}\n$"))
            self.assertEqual(self.world(), before)

    def test_the_worker_limit_holds(self):
        (self.project / ".issue-flow.json").write_text(
            '{"forge": {"type": "github"}, "concurrency": 1}')
        for argv, *_ in self.cases():
            self.add_card("t_busy", status="running", assignee="if-worker", branch_name="issue/7-x",
                          workspace_path=str(self.project / ".worktrees" / "worker_7"))
            self.assert_refused(argv, (
                "limit: 1 worker cards are ready or running, and concurrency is 1; wait for one of "
                "them and run the same command again"), 4)

    def test_rework_and_checkpoint_name_the_way(self):
        card = self.triage_card()
        for argv in (self.argv(card), self.argv(card, "--conflict"),
                     ["checkpoint", "--issue", "19", "--card", card, "--remaining", "the tests"]):
            with self.subTest(argv=argv):
                self.assert_refused(argv, (
                    f"show: card {card} is triage; a second block of the same kind put it there, "
                    "so use cards.py answer"), 2)


class StoppedStepTest(TriageCase):
    """`step-up` or `escalate` posted its comment on the issue and stopped (12.123)."""

    STATUSES = ("review", "blocked", "triage")
    # command, the old model, the new model, the comment on the issue, the reason of the new start
    STEPS = (("step-up", "m-light", "m-std", "worker moved to the standard tier: ", "tier step"),
             ("escalate", "m-std", "m-strong", "escalated: ", "escalated"))

    def step(self, command, reason="too weak"):
        return [command, "--issue", "19", "--card", self.OLD, "--reason", reason]

    def others(self, command):
        """Return each other command that queues a worker card again."""
        return [argv for argv in (
            self.step("step-up"), self.step("escalate"), self.argv(self.OLD),
            self.argv(self.OLD, "--conflict"),
            ["checkpoint", "--issue", "19", "--card", self.OLD, "--remaining", "the tests"],
            ["answer", "--issue", "19", "--card", self.OLD, "--text-file", str(self.findings)],
            ["answer", "--issue", "19", "--card", self.OLD, "--text-file", str(self.findings),
             "--status", "status:in-review"]) if argv[0] != command]

    def begin(self, model, status):
        self.start(model)
        self.set_task(self.OLD, status=status)

    def note(self, first, reason="too weak", card=None, runs=2):
        return f"{first}{reason}\n\ncard: {card or self.OLD}\nbranch: {BRANCH}\nruns: {runs}"

    def assert_held(self, command):
        for argv in self.others(command):
            with self.subTest(stopped=command, status=self.task(self.OLD)["status"], argv=argv):
                self.assert_refused(argv, (
                    f"show: cards.py {command} stopped before its end on card {self.OLD}, so run "
                    "that command again with the same arguments"), 2)

    def assert_finished(self, command, status, model, traces, reason="too weak"):
        """The same command ends its step. `traces` has the comments of the issue before that."""
        out = self.ok(*self.step(command, reason))
        new = self.NEW if status == "triage" else self.OLD
        self.assertEqual(out, {"card": new, "issue": 19, "model": model, "requeued": True,
                               **({"previousCard": self.OLD} if status == "triage" else {})})
        self.assertEqual(self.traces(), traces + ([self.TRACE] if status == "triage" else []))
        self.assertEqual((self.task(new)["status"], self.task(new)["model_override"]),
                         ("ready", model))
        # The step counts once.
        self.assertEqual(self.next_round(new)["round"], len(traces) + 1)

    def test_each_other_command_waits_for_a_step_that_stopped_after_its_comment(self):
        for command, old, new, first, _ in self.STEPS:
            for status in self.STATUSES:
                self.begin(old, status)
                # The first write on the board fails, so only the comment on the issue is there.
                self.set_hermes(**{**self.hermes(), "failOn": (
                    f"comment {self.OLD} continued on a new card: cards.py {command}"
                    if status == "triage" else f"set-model {self.OLD} {new}")})
                self.assertEqual(self.cli(*self.step(command)).returncode, 1)
                self.assertEqual((self.hermes_writes()[1:], self.traces()), ([], [self.note(first)]))
                self.assert_held(command)
                self.assert_finished(command, status, new, [self.note(first)])

    def test_each_other_command_waits_until_the_card_is_queued(self):
        for command, old, new, first, reason in self.STEPS:
            word = "escalation" if command == "escalate" else "tier step"
            for status, start in (("review", "reopen-review"), ("blocked", "unblock")):
                for failed in (f"comment {self.OLD} {word}: too weak",
                               f"{start} {self.OLD} --reason {reason}"):
                    self.begin(old, status)
                    self.set_hermes(**{**self.hermes(), "failOn": failed})
                    self.assertEqual(self.cli(*self.step(command)).returncode, 1)
                    self.assert_held(command)
                    self.assert_finished(command, status, new, [self.note(first)])

    def test_the_last_round_waits_too(self):
        # The comment is the last round, so each other command would name the operator.
        self.settings(designWorker=None)
        for command, old, new, first, _ in self.STEPS:
            self.begin(old, "blocked")
            before = ["repair round 1 of 2: m", self.note(first)]
            self.comments(*before)
            self.assert_held(command)
            self.ok(*self.step(command))
            self.assertEqual(self.traces(), before)

    def test_a_step_of_a_card_session_goes_on_with_other_words(self):
        # headless-card.md: the comment has the three lines, and the session made no card.
        for command, old, new, first, _ in self.STEPS:
            for status in self.STATUSES:
                with self.subTest(command=command, status=status):
                    self.begin(old, status)
                    comment = self.note(first, "the parser is too hard") + "\n\nCriterion 2 is unmet."
                    self.comments(comment)
                    self.assert_finished(command, status, new, [comment], "other words")

    def test_an_escalation_goes_on_beside_the_one_of_another_card(self):
        # Two fix workers have one tracking issue. A refusal would leave this card without a command.
        self.begin("m-std", "blocked")
        self.set_task(self.OLD, branch_name="fix/19-ci")
        comments = [self.note("escalated: ", card="t_other").replace(BRANCH, "fix/19-other"),
                    self.note("escalated: ").replace(BRANCH, "fix/19-ci")]
        self.comments(*comments)
        self.assert_held("escalate")
        self.assertEqual(self.ok(*self.step("escalate"))["card"], self.OLD)
        self.assertEqual(self.traces(), comments)

    def test_a_step_that_does_not_wait_stops_no_command(self):
        for _, old, _, first, _ in self.STEPS:
            for name, bodies in (
                    ("the card ran since then", [self.note(first, runs=1)]),
                    ("another card", [self.note(first, card="t_other")]),
                    ("an older version", [f"{first}too weak"]),
                    ("a later round", [self.note(first), self.note("repair round 2 of 3: ", "m")])):
                for argv in self.others(None)[2:]:
                    if argv[0] == "answer":
                        status = "blocked"
                    else:
                        status = "review"
                    with self.subTest(first=first, name=name, argv=argv):
                        self.begin(old, status)
                        self.comments(*bodies)
                        self.ok(*argv)

    def test_the_open_card_of_a_session_wins(self):
        # The session gave the step to a new card, so the old one is not the one to start.
        for command, old, _, first, _ in self.STEPS:
            for status in self.STATUSES:
                self.begin(old, status)
                self.comments(self.note(first))
                self.card(cid="t_new", status="running", branch_name=None,
                          body=f"branch: {BRANCH}\npreviousCard: {self.OLD}\n")
                for argv in [*self.others(command), self.step(command)]:
                    with self.subTest(command=command, status=status, argv=argv):
                        self.assert_refused(argv, (
                            f"{argv[0]}: issue #19 has the open card t_new in running; write its "
                            "missing comment first, as SKILL.md Phase 0 step 12 says"), 2)

    def test_each_command_takes_the_card_that_a_session_made_for_a_step_in_triage(self):
        # headless-card.md: the session makes the card of the step, and the old one stays in `triage`.
        for command, old, new, first, _ in self.STEPS:
            for argv in self.others(None):
                status = "blocked" if argv[0] == "answer" else "review"
                with self.subTest(stopped=command, argv=argv):
                    self.begin(old, "triage")
                    self.comments(self.note(first), "worker launched: t_new")
                    self.card("m-light" if argv[0] == "step-up" else new, cid="t_new",
                              status=status, branch_name=None,
                              body=f"branch: {BRANCH}\npreviousCard: {self.OLD}\n")
                    argv = ["t_new" if a == self.OLD else a for a in argv]
                    if argv[0] == command == "escalate":
                        self.assert_refused(argv, "forge: issue 19 was already escalated", 3)
                        continue
                    self.assertEqual(self.ok(*argv)["card"], "t_new")
                    self.assertEqual(self.task("t_new")["status"], "ready")

    def test_the_comment_of_a_round_and_an_answer_send_a_card_in_triage_back(self):
        # SKILL.md Stage C1 step 1c: `rework` cannot take this card, so the PM counts the round.
        argv = next(self.cases())[0]
        comment = self.note("repair round 1 of 3: ", "m-std")
        self.comments(comment)
        self.assertEqual(self.ok(*argv)["card"], self.NEW)
        self.assertEqual(self.traces(), [comment, self.TRACE])
        # headless-card.md: only the line `previousCard: ` shows that this round has its card.
        lines = self.task(self.NEW)["body"].splitlines()
        self.assertIn(f"previousCard: {self.OLD}", lines)
        self.assertEqual([line for line in lines if line.startswith("repairRound: ")], [])
        self.came_back(self.NEW)
        # So the next round starts from the new card. The archived one cannot start it.
        self.assert_refused(self.argv(self.OLD), (
            f"show: card {self.OLD} is archived; expected review or blocked"), 2)
        self.assertEqual(self.ok(*self.argv(self.NEW)), {
            "card": self.NEW, "issue": 19, "requeued": True, "round": 2, "of": 3,
            "model": "m-strong", "provider": None})
        self.assertEqual(self.traces(), [comment, self.TRACE, (
            f"repair round 2 of 3: m-strong\n\ncard: {self.NEW}\nbranch: {BRANCH}\nruns: 1")])


class NextCardTest(TriageCase):
    """A card session and `cards.py` find the same next card (12.127)."""

    FIX = "fix/19-ci"
    HEADLESS = ROOT / "skills" / "issue-flow-pm" / "references" / "headless-card.md"

    def commands(self, card, issue="19"):
        """Yield (argv, the statuses that the command takes) for each of the five commands."""
        ids, text = ("--issue", issue, "--card", card), str(self.findings)
        yield ["rework", *ids, "--findings-file", text], ("review", "blocked")
        yield ["checkpoint", *ids, "--remaining", "the tests"], ("review",)
        yield ["answer", *ids, "--text-file", text], ("blocked", "triage")
        yield ["step-up", *ids, "--reason", "too weak"], ("review", "blocked", "triage")
        yield ["escalate", *ids, "--reason", "too hard"], ("review", "blocked", "triage")

    def begin(self, status, **task):
        self.start("m-light")
        self.set_task(self.OLD, status=status, **task)

    def block(self, old):
        """Return the example block of headless-card.md, with the values of this test."""
        text = self.HEADLESS.read_text(encoding="utf-8")
        point = text[text.index("\n3. **Write the new brief.**"):
                     text.index("\n4. **Keep the worktree and the branch.**")]
        found = re.findall(r"\n\n((?: {7}.*\n)+)\n", point)
        self.assertEqual(len(found), 1)
        block = textwrap.dedent(found[0])
        for name, value in (("repairRound", "2 of 3"), ("previousCard", old), ("branch", BRANCH),
                            ("pullRequest", "#34")):
            block, count = re.subn(rf"(?m)^{name}: .*$", f"{name}: {value}", block)
            self.assertEqual(count, 1)
        return block

    def test_each_command_takes_the_second_and_the_third_card_of_a_session(self):
        for text in ("findings:\nCriterion 1 is unmet.\npreviousCard: t_quoted\n",
                     "answer:\nTake option B.\npreviousCard: t_quoted\n"):
            first = f"{self.BODY}{text}"
            second = f"{first}\n{self.block(self.OLD)}"
            third = f"{second}\n{self.block('t_second')}"
            for card, body in (("t_second", second), ("t_third", third)):
                for argv, statuses in self.commands(card):
                    for status in statuses:
                        with self.subTest(text=text, card=card, command=argv[0], status=status):
                            # The session cannot archive the cards that it replaced.
                            self.begin("review", body=first)
                            if card == "t_third":
                                self.card(cid="t_second", status="blocked", branch_name=None,
                                          body=second)
                            self.card("m-light", cid=card, status=status, branch_name=None,
                                      body=body)
                            new = self.ok(*argv)["card"]
                            self.assertEqual(new == card, status != "triage")
                            self.assertEqual(self.task(new)["status"], "ready")

    def test_the_block_counts_with_the_field_of_each_run(self):
        cards = load_cards()
        example = self.block("t_b")
        self.assertIn("\nfindings:\n  ", example)
        for field in ("findings:", "answer:", "tier step: too weak", "escalation: too hard"):
            for block in (example, re.sub(r"(?m)^repairRound: .*\n", "", example)):
                with self.subTest(field=field, block=block):
                    task = {"body": f"{self.BODY}answer:\nYes.\npreviousCard: t_a\n\n"
                                    + block.replace("\nfindings:\n", f"\n{field}\n")
                                    + "  previousCard: t_c\n"}
                    self.assertEqual(cards.previous_cards(task), ["t_b"])
                    self.assertEqual(cards.card_branch(task), BRANCH)

    def test_the_refusal_names_the_way_out_when_the_comment_is_there(self):
        for branch, trace in ((BRANCH, "worker launched: "), (self.FIX, "fix worker launched: ")):
            for argv, statuses in self.commands(self.OLD):
                for status in statuses:
                    with self.subTest(branch=branch, command=argv[0], status=status):
                        self.begin(status, branch_name=branch)
                        self.card(cid="t_new", status="running", branch_name=None,
                                  body=f"branch: {branch}\npreviousCard: {self.OLD}\n")
                        start = f"{argv[0]}: issue #19 has the open card t_new in running"
                        self.comments(f"{trace}{self.OLD}", f"{trace}t_new2")
                        self.assert_refused(argv, (
                            f"{start}; write its missing comment first, as SKILL.md Phase 0 step 12 "
                            "says"), 2)
                        self.comments(f"{trace}{self.OLD}", f"{trace}t_new")
                        self.assert_refused(argv, (
                            f"{start}, and its comment is there; archive the one of the two cards "
                            "that does not go on"), 2)

    def test_a_wrong_issue_writes_nothing(self):
        for argv, _ in self.commands(self.OLD, issue="20"):
            for status in ("review", "blocked", "triage"):
                for task in ({}, {"branch_name": None, "body": f"branch: {BRANCH}\n"}):
                    with self.subTest(command=argv[0], status=status, task=task):
                        self.begin(status, **task)
                        self.assert_refused(argv, (
                            f"{argv[0]}: card {self.OLD} has the branch {BRANCH}, not a branch of "
                            "issue #20"))

    def test_an_answer_never_sets_the_label_of_a_tracking_issue(self):
        argv = next(a for a, _ in self.commands(self.OLD) if a[0] == "answer")
        for status in ("blocked", "triage"):
            for task in ({"branch_name": self.FIX},
                         {"branch_name": None, "body": f"branch: {self.FIX}\n"}):
                for label in ("status:in-review", "status:in-progress"):
                    with self.subTest(status=status, task=task, label=label):
                        self.begin(status, **task)
                        self.assert_refused([*argv, "--status", label], (
                            f"answer: card {self.OLD} is a fix worker, so its tracking issue keeps "
                            "its label; run the command without --status"), 2)


class NewLaunchTest(TriageCase):
    """A new launch ends an old stopped step, and a card without a branch has a way out (12.129)."""

    def new_launch(self):
        """The operator archives the card and launches the issue again. Return the new card."""
        self.set_task(self.OLD, status="archived")
        # Hermes removes the worktree of an archived card when its work is on the remote.
        git(self.project, "worktree", "remove", str(self.tree))
        return self.ok("launch", "--issue", "19", "--slug", "demo", "--base", f"origin/{BRANCH}",
                       "--brief-file", str(self.brief), "--tier", "standard")["card"]

    def step(self, command, *extra):
        return [command, "--issue", "19", "--card", self.OLD, *extra]

    def no_branch(self, command):
        return (f"{command}: card {self.OLD} has no branch and no line \"branch: \" in its brief; "
                "archive it and launch the issue again")

    def test_a_round_after_a_new_launch_has_the_next_number_and_one_comment(self):
        lines = f"\n\ncard: {self.OLD}\nbranch: {BRANCH}\nruns: 2"
        for argv, model, first, stop in (
                (self.step("escalate", "--reason", "too hard"), "m-std", "escalated: too hard",
                 f"set-model {self.OLD} m-strong"),
                (self.step("step-up", "--reason", "too weak"), "m-light",
                 "worker moved to the standard tier: too weak", f"set-model {self.OLD} m-std"),
                (self.argv(self.OLD), "m-std", "repair round 1 of 3: m-std",
                 f"comment {self.OLD} {self.FINDINGS}")):
            for status in ("review", "blocked"):
                with self.subTest(command=argv[0], status=status):
                    self.start(model)
                    self.set_task(self.OLD, status=status)
                    # The first write on the board fails, so only the comment on the issue is there.
                    self.set_hermes(**{**self.hermes(), "failOn": stop})
                    self.assertEqual(self.cli(*argv).returncode, 1)
                    self.assertEqual(self.traces(), [first + lines])
                    new = self.new_launch()
                    launched = [first + lines, f"worker launched: {new}"]
                    self.assertEqual(self.traces(), launched)
                    # The old command ends with exit code 2 each time, so no text may name it now.
                    self.assertEqual(self.cli(*argv).returncode, 2)
                    self.assertEqual(self.traces(), launched)
                    self.came_back(new)
                    self.assertEqual(self.ok(*self.argv(new)), {
                        "card": new, "issue": 19, "requeued": True, "round": 2, "of": 3,
                        "model": "m-strong", "provider": None})
                    self.assertEqual(self.traces(), [*launched, (
                        f"repair round 2 of 3: m-strong\n\ncard: {new}\nbranch: {BRANCH}\nruns: 1")])

    def test_a_round_after_a_step_that_stopped_after_the_archive(self):
        # The old card has the mark of 12.122, and the new launch is newer than the step.
        for argv, _, _, note, _, _ in self.cases():
            with self.subTest(command=argv[0]):
                self.set_hermes(**{**self.hermes(), "failCreate": True})
                self.assertEqual(self.cli(*argv).returncode, 1)
                self.assertEqual(self.task(self.OLD)["status"], "archived")
                new = self.new_launch()
                launched = [*note, f"worker launched: {new}"]
                self.assert_refused(argv, (
                    f"{argv[0]}: issue #19 has the open card {new} in ready, and its comment is "
                    "there; archive the one of the two cards that does not go on"), 2)
                self.came_back(new)
                k = len(note) + 1
                model = "m-strong" if k == 2 else "m-std"
                self.assertEqual(self.ok(*self.argv(new)), {
                    "card": new, "issue": 19, "requeued": True, "round": k, "of": 3,
                    "model": model, "provider": None})
                self.assertEqual(self.traces(), [*launched, (
                    f"repair round {k} of 3: {model}\n\ncard: {new}\nbranch: {BRANCH}\nruns: 1")])

    def test_a_card_in_triage_without_a_branch_names_the_way_out(self):
        # The text of a person can quote the line, and the quote names no branch.
        for body in (self.BODY, f"{self.BODY}findings:\nbranch: {BRANCH}\n"):
            for argv, *_ in self.cases():
                with self.subTest(command=argv[0], body=body):
                    self.set_task(self.OLD, branch_name=None, body=body)
                    self.assert_refused(argv, self.no_branch(argv[0]), 2)

    def test_the_last_round_of_a_card_without_a_branch_names_the_way_out(self):
        for status in ("review", "blocked"):
            with self.subTest(status=status):
                self.start("m-std")
                self.used(2)
                self.set_task(self.OLD, status=status, branch_name=None)
                self.assert_refused(self.argv(self.OLD), self.no_branch("rework"), 2)

    def test_the_way_out_leads_to_a_card_that_each_command_takes(self):
        argv = next(self.cases())[0]
        self.set_task(self.OLD, branch_name=None)
        self.assert_refused(argv, self.no_branch("answer"), 2)
        new = self.new_launch()
        self.assertEqual(self.task(new)["branch_name"], BRANCH)
        self.came_back(new, "triage")
        self.assertEqual(self.ok(*[new if a == self.OLD else a for a in argv])["previousCard"], new)


class UnreadAccessTest(RoundCase):
    """A count stops when the access of the author of a comment could not be read (12.113)."""

    AGAIN = "run the same command again"
    ASK = "the token cannot read it, so ask the operator"
    REFUSAL = {"message": "Only admins can query all permissions, repo admins can query all repo "
                          "permissions, collaborators can query only their own"}

    def setUp(self):
        super().setUp()
        self.env["ISSUE_FLOW_TEA_BIN"] = str(FAKE_GH.parent / "tea")

    def commands(self):
        """Return (argv, what it counts, an earlier comment, the next first line) of each."""
        one = f"repair round 1 of 3: m-std\n\ncard: t_old\nbranch: {BRANCH}\nruns: 0"
        for command, extra, model, what, earlier, line in (
                ("rework", ("--findings-file", str(self.findings)), "m-std", "the repair rounds",
                 one, "repair round 2 of 3: m-strong"),
                ("escalate", ("--reason", "too hard"), "m-std", "the repair rounds", one,
                 "escalated: too hard"),
                ("step-up", ("--reason", "too weak"), "m-light", "the repair rounds", one,
                 "worker moved to the standard tier: too weak"),
                ("checkpoint", ("--remaining", "the tests"), "m-std", "the checkpoints",
                 "checkpoint 1: x, replacement spawned",
                 "checkpoint 2: the tests, replacement spawned")):
            self.set_hermes(cards={}, keys={})  # another open card of the issue stops a round
            card = self.card(model, cid=f"t_{command.replace('-', '')}")
            yield [command, "--issue", "19", "--card", card, *extra], what, earlier, line

    def assert_stops(self, argv, lookup, what, step):
        before = self.world()
        result = self.cli(*argv)
        self.assertEqual((result.returncode, result.stdout, result.stderr), (1, "", (
            f"trusted_text: no permission for pm: {lookup}\n"
            f"cards.py: forge: the access of pm could not be read, so {what} cannot be counted; "
            f"{step}\n")))
        self.assertEqual(self.world(), before)

    def test_each_command_stops_and_then_goes_on_with_the_right_number(self):
        for argv, what, earlier, line in self.commands():
            with self.subTest(command=argv[0]):
                self.comments(earlier, permissions={"pm": None})
                self.assert_stops(argv, "gh failed with HTTP 404", what, self.AGAIN)
                self.set_gh(**{**self.gh(), "permissions": {}})
                self.ok(*argv)
                self.assertEqual(self.first_lines(), [earlier.splitlines()[0], line])

    def test_an_answer_and_a_conflict_stop_too(self):
        # Contract 12.123: they look for a stopped step, and its comment can be the unread one.
        for command, *extra, status in (("answer", "--text-file", "blocked"),
                                        ("rework", "--conflict", "--findings-file", "review")):
            with self.subTest(command=command):
                self.comments("escalated: x", permissions={"pm": None})
                self.assert_stops([command, "--issue", "19", "--card", self.card(status=status),
                                   *extra, str(self.findings)],
                                  "gh failed with HTTP 404", "the repair rounds", self.AGAIN)

    def test_a_refusal_of_gitea_for_good_leads_to_the_operator(self):
        (self.project / ".issue-flow.json").write_text('{"forge": {"type": "gitea"}}')
        for argv, what, earlier, _ in self.commands():
            with self.subTest(command=argv[0]):
                self.comments(earlier, permissions={"pm": self.REFUSAL}, teams=[{"name": "Owners"}])
                self.assert_stops(argv, "Only admins can query all permissions", what, self.ASK)

    def test_no_write_access_and_a_deleted_account_do_not_count_and_do_not_fail(self):
        gone = {"message": "out is not a user"}
        for author, permission in (("out", "read"), ("out", "none"), ("out", gone), ("ghost", None)):
            for argv, _, earlier, line in self.commands():
                with self.subTest(command=argv[0], author=author, permission=permission):
                    self.comments(earlier, author=author, permissions={author: permission})
                    self.ok(*argv)
                    self.assertEqual(self.first_lines()[1:], [
                        line.replace("2 of 3: m-strong", "1 of 3: m-std")
                        .replace("checkpoint 2", "checkpoint 1")])

    def test_a_comment_with_other_words_never_stops_a_command(self):
        for argv, _, _, _ in self.commands():
            with self.subTest(command=argv[0]):
                self.comments("I ask for repair round 1 of 3: m", "is the checkpoint 1 there?",
                              author="out", permissions={"out": None})
                self.ok(*argv)

    def test_a_late_rerun_of_round_3_stops_at_a_trace_that_cannot_be_counted(self):
        self.used(2)
        old = self.card()
        new = self.ok(*self.argv(old))["card"]
        self.set_task(new, status="review")
        # The rounds are from `pm`, and the trace is from a login that cannot be looked up.
        self.set_gh(**{**self.gh(), "permissions": {"late": None}, "comments": [
            {**c, "author": "late" if c["body"].startswith("worker") else c["author"]}
            for c in self.gh()["comments"]]})
        before = self.world()
        result = self.cli(*self.argv(old))
        self.assertEqual((result.returncode, result.stderr.splitlines()[-1]), (1, (
            f"cards.py: forge: the access of late could not be read, so the comment \"worker "
            f"launched: {new}\" cannot be counted; run the same command again")))
        self.assertEqual(self.world(), before)


class OneCheckTest(MemberCase):
    """`merge` with one check for a member that changes only texts (12.110)."""

    CHECK = ("--check", "t_b")
    USE_OTHER = "and so did the worker; use the check of the other provider"

    def setUp(self):
        super().setUp()
        self.set_task("t_b", provider_override="p-2")
        # The commits come from another clone, so the settings files of the project stay.
        self.writer = self.work / "writer"
        subprocess.run(["git", "clone", "-q", str(self.bare), str(self.writer)], check=True,
                       capture_output=True)
        git(self.writer, "config", "user.email", "test@example.invalid")
        git(self.writer, "config", "user.name", "Test")

    def change(self, *names, text="text\n", mode=0o644):
        """Put a new head commit with the files `names` on the branch of the member."""
        git(self.writer, "checkout", "-q", "--detach", "origin/main")
        for name in names:
            path = self.writer / name
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(text)
            path.chmod(mode)
            git(self.writer, "add", "-f", name)
        self.push_head()

    def push_head(self):
        git(self.writer, "commit", "-q", "-m", "change")
        git(self.writer, "push", "-q", "-f", "origin", f"HEAD:refs/heads/{BRANCH}")
        self.head = git(self.writer, "rev-parse", "HEAD")
        self.set_pr(headSha=self.head)
        for card, name in (("t_a", "check"), ("t_b", "check2")):
            self.set_task(card, title=f"{name} #19 @{self.head[:7]}")
            self.verdict(card, *["met"] * 5)

    def base_file(self, name, text):
        """Commit one file on the base branch."""
        git(self.writer, "fetch", "-q", "origin")
        git(self.writer, "checkout", "-q", "--detach", f"origin/{self.BASE}")
        (self.writer / name).write_text(text)
        git(self.writer, "add", "-f", name)
        git(self.writer, "commit", "-q", "-m", name)
        git(self.writer, "push", "-q", "origin", f"HEAD:refs/heads/{self.BASE}")

    def base_settings(self, text):
        self.base_file(".issue-flow.hermes.json", text)

    def refused(self, name):
        self.assert_refused(f"{name} is no text, so this member needs the second check",
                            checks=self.CHECK)

    def test_one_green_check_merges_a_change_of_texts_only(self):
        self.change("docs/a.md", "c.rst")
        self.assertEqual(self.merged(checks=self.CHECK), self.output())
        self.assert_finished()

    def test_refuses_a_change_with_a_file_that_is_no_text(self):
        for name in ("scripts/run.py", "bin/tool.sh", "hooks/guard.py", "hooks/pre-commit",
                     "plugins/p/plugin.yaml", "plugins/p/dashboard/index.js", "install.sh",
                     "settings.json", "pyproject.toml", ".issue-flow.json",
                     ".issue-flow.hermes.json", ".issue-flow.notes.md", "LICENSE",
                     "CMakeLists.txt", "requirements.txt", "docs/notes.txt"):
            with self.subTest(name=name):
                self.change("a.md", name)
                self.refused(name)

    def test_refuses_an_executable_text_and_a_link(self):
        self.change("run.md", mode=0o755)
        self.refused("run.md")
        git(self.writer, "checkout", "-q", "--detach", "origin/main")
        (self.writer / "link.md").symlink_to("install.sh")
        git(self.writer, "add", "link.md")
        self.push_head()
        self.refused("link.md")

    def test_refuses_a_submodule_that_the_settings_of_git_hide(self):
        git(self.writer, "checkout", "-q", "--detach", "origin/main")
        (self.writer / "a.md").write_text("text\n")
        git(self.writer, "add", "a.md")
        git(self.writer, "update-index", "--add", "--cacheinfo", f"160000,{self.head},lib")
        self.push_head()
        git(self.project, "config", "diff.ignoreSubmodules", "all")
        self.refused("lib")

    def test_refuses_a_script_that_becomes_a_text(self):
        self.base_file("tool.sh", "echo a\n" * 20)
        git(self.writer, "mv", "tool.sh", "tool.md")
        self.push_head()
        self.refused("tool.sh")

    def test_a_path_of_the_base_branch_is_a_text(self):
        self.change("a.md", "tests/test_texts.py")
        self.refused("tests/test_texts.py")
        self.base_settings('{"textPaths": ["tests/test_texts.py"]}')
        self.assertEqual(self.merged(checks=self.CHECK), self.output())

    def test_only_the_exact_path_is_a_text_and_never_a_settings_file(self):
        self.base_settings('{"textPaths": ["tests/test_texts.py", "tests/.issue-flow.json"]}')
        for name in ("tests/test_texts.pyc", "x/tests/test_texts.py", "tests/.issue-flow.json"):
            with self.subTest(name=name):
                self.change(name)
                self.refused(name)

    def test_a_path_below_a_folder_test_or_tests_can_be_there(self):
        self.base_settings('{"textPaths": ["test/a.txt", "pkg/tests/x/b.py"]}')
        self.change("test/a.txt", "pkg/tests/x/b.py")
        self.assertEqual(self.merged(checks=self.CHECK), self.output())

    def test_another_path_in_text_paths_stops_the_merge(self):
        # The change itself has only a text, so the entry alone stops the merge.
        self.change("a.md")
        for path in ("install.sh", "requirements.txt", "tests", "src/tests", "mytests/a.py",
                     "Tests/a.py", ".issue-flow.json"):
            with self.subTest(path=path):
                self.base_settings(json.dumps({"textPaths": ["tests/ok.py", path]}))
                self.assert_refused(f"textPaths has {path}, and only a file below a folder test "
                                    "or tests can be there", checks=self.CHECK)

    def test_a_member_cannot_add_a_path_for_itself(self):
        self.change("run.py", ".issue-flow.hermes.json", text='{"textPaths": ["run.py"]}')
        self.write_settings(secondCheck={"model": "m-2", "provider": "p-2"}, textPaths=["run.py"])
        self.refused(".issue-flow.hermes.json")
        self.change("run.py")
        self.write_settings(secondCheck={"model": "m-2", "provider": "p-2"}, textPaths=["run.py"])
        self.refused("run.py")

    def test_refuses_text_paths_that_are_no_list_of_paths(self):
        self.change("a.md")
        for value in ('"a.py"', "[1]", "null"):
            with self.subTest(value=value):
                self.base_settings(f'{{"textPaths": {value}}}')
                self.assert_refused("textPaths in .issue-flow.hermes.json is not a list of paths",
                                    checks=self.CHECK)

    def test_refuses_the_check_of_the_provider_of_the_worker(self):
        self.change("a.md")
        self.assert_refused(f"the check t_a ran on the main provider, {self.USE_OTHER}",
                            checks=("--check", "t_a"))
        self.set_task("t_w", provider_override="p-2")
        self.assert_refused(f"the check t_b ran on p-2, {self.USE_OTHER}", checks=self.CHECK)
        self.assertEqual(self.merged(checks=("--check", "t_a")), self.output())

    def test_refuses_one_check_after_both_providers_wrote_the_member(self):
        self.change("a.md")
        self.set_forge(comments=[{
            "author": "pm", "createdAt": "2026-01-01T00:00:00Z",
            "body": f"repair round 3 of 3: m\n\ncard: t_old\nbranch: {BRANCH}"}])
        self.assert_refused("both providers wrote this member, so it needs the second check",
                            checks=self.CHECK)
        self.assertEqual(self.merged(), self.output())

    def test_a_round_whose_author_cannot_be_looked_up_stops_the_merge(self):
        # contract 12.113: else a member that both providers wrote would merge with one check.
        self.change("a.md")
        self.set_forge(permissions={"pm": None}, comments=[{
            "author": "pm", "createdAt": "2026-01-01T00:00:00Z",
            "body": f"repair round 3 of 3: m\n\ncard: t_old\nbranch: {BRANCH}"}])
        before = self.world()
        result = self.merge(checks=self.CHECK)
        self.assertEqual((result.returncode, result.stdout, result.stderr), (1, "", (
            "trusted_text: no permission for pm: gh failed with HTTP 404\n"
            "cards.py: forge: the access of pm could not be read, so the repair rounds cannot be "
            "counted; run the same command again\n")))
        self.assertEqual((self.writes(), self.git_writes()), ([], []))
        self.assertEqual(self.world(), before)
        self.set_forge(permissions={})
        self.assert_refused("both providers wrote this member, so it needs the second check",
                            checks=self.CHECK)

    def test_the_one_check_must_be_green_and_of_this_commit(self):
        self.change("a.md")
        self.verdict("t_b", "met", "unclear")
        self.assert_refused("check card t_b has 1 criterion not met: 2 (unclear)",
                            checks=self.CHECK)
        self.set_task("t_b", title="check2 #19 @0000000")
        self.assert_refused(f'check card t_b is not "check #19 @{self.head[:7]}" or '
                            f'"check2 #19 @{self.head[:7]}"', checks=self.CHECK)

    def test_a_second_run_works_when_the_branch_is_gone(self):
        self.change("a.md")
        self.set_forge(fail_on="edit 19")
        self.assertEqual(self.merge(checks=self.CHECK).returncode, 1)
        self.set_forge(fail_on=None)
        self.assertEqual(git(self.project, "ls-remote", "--heads", "origin", BRANCH), "")
        # The false forge makes no commit, so the test makes the one of the merge.
        sha = self.land("squash")
        self.assertEqual(self.merged(checks=self.CHECK), self.output(mergeSha=sha))
        self.assertEqual(len(self.merges()), 1)

    def two_commits(self, first, second):
        """Put a new head on the branch of the member: one commit for each file."""
        self.change(first)
        (self.writer / second).write_text("text\n")
        git(self.writer, "add", "-f", second)
        self.push_head()

    def land(self, how):
        """Merge the head into the base branch as a person does. Return the merge commit."""
        git(self.writer, "fetch", "-q", "origin")
        git(self.writer, "checkout", "-q", "--detach", f"origin/{self.BASE}")
        if how == "merge":
            git(self.writer, "merge", "-q", "--no-ff", "-m", "merge", self.head)
        elif how == "squash":
            git(self.writer, "merge", "-q", "--squash", self.head)
            git(self.writer, "commit", "-q", "-m", "squash")
        elif how == "rebase":
            git(self.writer, "cherry-pick", f"origin/{self.BASE}..{self.head}")
        else:
            git(self.writer, "merge", "-q", "--ff-only", self.head)
        git(self.writer, "push", "-q", "origin", f"HEAD:refs/heads/{self.BASE}")
        sha = git(self.writer, "rev-parse", "HEAD")
        self.set_pr(state="MERGED", draft=False, mergeSha=sha)
        return sha

    def assert_same_list_after(self, how):
        """A merged pull request gives the list of the open one, without the files of others."""
        self.two_commits("install.sh", "a.md")
        self.base_file("other.sh", "echo a\n")
        self.refused("install.sh")
        self.land(how)
        self.refused("install.sh")
        # The next commit on the base branch changes nothing.
        self.base_file("later.sh", "echo a\n")
        self.refused("install.sh")

    def assert_texts_pass_after(self, how):
        self.two_commits("b.md", "a.md")
        self.base_file("other.sh", "echo a\n")
        sha = self.land(how)
        self.assertEqual(self.merged(checks=self.CHECK), self.output(mergeSha=sha))
        self.assertEqual(self.merges(), [])

    def test_a_merge_commit_hides_no_file(self):
        self.assert_same_list_after("merge")

    def test_a_squash_hides_no_file(self):
        self.assert_same_list_after("squash")

    def test_a_rebase_hides_no_file(self):
        self.assert_same_list_after("rebase")

    def test_texts_pass_after_a_merge_commit(self):
        self.assert_texts_pass_after("merge")

    def test_texts_pass_after_a_squash(self):
        self.assert_texts_pass_after("squash")

    def test_texts_pass_after_a_rebase(self):
        self.assert_texts_pass_after("rebase")

    def no_list(self):
        self.assert_refused("pull request #34 gives no list of changed files, so this member needs "
                            "the second check", checks=self.CHECK)

    def test_an_empty_list_is_never_texts_only(self):
        self.two_commits("install.sh", "a.md")
        self.land("fast-forward")
        self.set_pr(state="OPEN", mergeSha=None)
        self.no_list()

    def test_a_fast_forward_gives_no_list(self):
        # Its first parent is a commit of the member, so the list would lack `install.sh`.
        self.two_commits("install.sh", "a.md")
        self.land("fast-forward")
        self.no_list()

    def test_a_merged_pull_request_without_a_known_merge_commit_gives_no_list(self):
        self.change("a.md")
        self.land("squash")
        for sha in (None, "e" * 40):
            with self.subTest(sha=sha):
                self.set_pr(mergeSha=sha)
                self.no_list()

    def test_two_checks_need_no_list(self):
        self.two_commits("install.sh", "a.md")
        sha = self.land("fast-forward")
        self.assertEqual(self.merged(), self.output(mergeSha=sha))

    def test_refuses_one_check_after_a_quota_switch(self):
        # contract 12.202: both providers can have written the member.
        self.change("a.md")
        self.set_task("t_w", model_override="g-design", provider_override="g-vendor")
        self.set_forge(comments=[{
            "author": "pm", "createdAt": "2026-01-01T00:00:00Z",
            "body": "quota switch: from m-std on the main provider to g-design on g-vendor; the quota of the "
                    "main provider is empty until 2026-01-01T02:00:00Z\n\n"
                    f"card: t_w\nbranch: {BRANCH}\nruns: 1\nprovider: g-vendor"}])
        for check in ("t_a", "t_b"):
            with self.subTest(check=check):
                self.assert_refused("both providers wrote this member, so it needs the second check",
                                    checks=("--check", check))
        self.assertEqual(self.merged(), self.output())


class QuotaSwitchCase(RoundCase):
    """A worker card that Hermes holds for a quota (12.202)."""

    LONG = 7200
    MAIN = "the main provider"

    def setUp(self):
        super().setUp()
        self.settings(quotaSwitch=True)

    def waiting(self, model="m-std", provider=None, left=LONG, age=90, reason="rate_limit_cooldown",
                runs=1, **task):
        """Make a card in `ready` that is held. Its provider opens in `left` seconds, or names no time."""
        card = self.card(model, provider, **{"status": "ready", **task})
        self.hold(card, left, age, reason, runs)
        return card

    def hold(self, card, left=LONG, age=90, reason="rate_limit_cooldown", runs=1):
        self.resets = None if left is None else int(time.time()) + left
        self.patch_card(card, events=held_events(reason), runs=[
            *[ended_run("review_requested", age=age + 9000, run=k) for k in range(1, runs)],
            quota_run(self.resets, age, run=runs)])

    def switch(self, card):
        return ["quota-switch", "--card", card]

    def comment(self, card, old, new, since=None, runs=1, branch=BRANCH):
        """Return the comment on the issue. `old` and `new` are (model, provider)."""
        when = f"since {since}" if since else f"until {utc(self.resets)}"
        return (f"quota switch: from {old[0]} on {old[1]} to {new[0]} on {new[1]}; the quota of {old[1]} "
                f"is empty {when}\n\ncard: {card}\nbranch: {branch}\nruns: {runs}\nprovider: {new[1]}")


class QuotaSettingTest(QuotaSwitchCase):
    """The setting `quotaSwitch` (12.202)."""

    def set_switch(self, *value):
        self.settings()
        path = self.project / ".issue-flow.hermes.json"
        data = json.loads(path.read_text())
        path.write_text(json.dumps({**data, **({"quotaSwitch": value[0]} if value else {})}))

    def test_a_missing_or_false_setting_refuses_the_switch(self):
        card = self.waiting()
        for value in ((), (False,)):
            with self.subTest(value=value):
                self.set_switch(*value)
                self.assert_refused(
                    self.switch(card), f"quota-switch: quotaSwitch is not true in .issue-flow.hermes.json, so card "
                    f"{card} waits for its quota; only the owner of the project turns it on")
                self.assertEqual(self.gh_calls(), [])

    def test_true_permits_the_switch(self):
        card = self.waiting()
        self.set_switch(True)
        self.ok(*self.switch(card))
        self.assertEqual(self.task(card)["provider_override"], "g-vendor")

    def test_any_other_value_is_refused(self):
        card = self.waiting()
        for value, shown in (("true", '"true"'), (1, "1"), (0, "0"), (None, "null"), ({}, "{}"), ([True], "[true]")):
            with self.subTest(value=value):
                self.set_switch(value)
                self.assert_refused(self.switch(card), "quota-switch: quotaSwitch in .issue-flow.hermes.json is "
                                    f"{shown}; it must be true or false")
                self.assertEqual(self.gh_calls(), [])

    def test_the_setting_changes_no_other_command(self):
        # The same output of `wait` and `requeue` with each value, as after 12.195.
        card = self.waiting()
        for value in ((), (False,), (True,), ("yes",)):
            with self.subTest(value=value):
                self.set_switch(*value)
                self.assertEqual(self.ok("wait", "--card", card, "--timeout", "0"), {
                    "reason": "held", "parked": [], "seen": "", "waited": 0, "cards": [{
                        "id": card, "status": "ready", "title": "#19 demo", "ready": False, "held": True,
                        "heldReason": "rate_limit_cooldown", "heldUntil": utc(self.resets)}]})
                self.assert_refused(["requeue", "--card", card], f"requeue: card {card} is held by Hermes: "
                                    "rate_limit_cooldown; requeue does not lift it")


class QuotaSwitchTest(QuotaSwitchCase):
    """`quota-switch` and each of its refusals (12.202)."""

    def test_a_worker_of_the_main_provider_goes_to_the_design_model(self):
        for model in ("m-light", "m-std", "m-strong", None):
            with self.subTest(model=model):
                self.set_hermes(cards={}, keys={})
                self.comments()
                self.hermes_log.unlink(missing_ok=True)
                self.gh_log.unlink(missing_ok=True)
                card = self.waiting(model)
                self.assertEqual(self.ok(*self.switch(card)), {
                    "card": card, "issue": 19, "model": "g-design", "provider": "g-vendor",
                    "previousModel": model, "previousProvider": None})
                self.assertEqual(self.hermes_writes(), [["set-model", card, "g-design", "--provider", "g-vendor"]])
                self.assertEqual(self.traces(), [self.comment(
                    card, (model or "the model of the profile", self.MAIN), ("g-design", "g-vendor"))])
                self.assertEqual(len(self.gh_writes()), 1)
                self.assertEqual(self.gh()["labels"], ["status:in-review"])
                task = self.task(card)
                self.assertEqual((task["status"], task["assignee"]), ("ready", "if-worker"))

    def test_a_design_worker_goes_to_the_strong_model_of_the_main_provider(self):
        card = self.waiting("g-design", "g-vendor")
        self.assertEqual(self.ok(*self.switch(card)), {
            "card": card, "issue": 19, "model": "m-strong", "provider": None,
            "previousModel": "g-design", "previousProvider": "g-vendor"})
        self.assertEqual(self.hermes_writes(), [["set-model", card, "m-strong"]])
        self.assertIsNone(self.task(card)["provider_override"])
        self.assertEqual(self.traces(), [self.comment(card, ("g-design", "g-vendor"), ("m-strong", self.MAIN))])

    def test_a_hold_without_a_time_counts_from_the_end_of_the_run(self):
        card = self.waiting(left=None, age=3700)
        since = utc(self.hermes()["cards"][card]["runs"][-1]["ended_at"])
        self.ok(*self.switch(card))
        self.assertEqual(self.traces(), [self.comment(
            card, ("m-std", self.MAIN), ("g-design", "g-vendor"), since=since)])

    def test_the_comment_has_no_text_of_the_provider(self):
        card = self.waiting()
        result = self.cli(*self.switch(card))
        self.assertEqual(result.returncode, 0, result.stderr)
        for text in (*self.traces(), result.stdout, result.stderr):
            self.assertNotIn("sk-secret", text)

    def test_a_fix_worker_has_its_comment_on_the_tracking_issue(self):
        branch = "fix/19-gap"
        card = self.waiting(branch_name=branch)
        # Another fix worker of the same tracking issue was moved before.
        other = self.comment("t_other", ("m-std", self.MAIN), ("g-design", "g-vendor"), branch="fix/19-else")
        self.comments(other)
        self.ok(*self.switch(card))
        self.assertEqual(self.traces(), [other, self.comment(
            card, ("m-std", self.MAIN), ("g-design", "g-vendor"), branch=branch)])

    def test_refuses_a_card_that_is_no_worker_card(self):
        for assignee in ("if-checker", "if-verifier", "if-auditor", None):
            with self.subTest(assignee=assignee):
                card = self.waiting(assignee=assignee)
                self.assert_refused(
                    self.switch(card), f"quota-switch: card {card} is a card of {assignee or 'nobody'}; only a card "
                    "of if-worker can change its provider, and a check waits for its quota")

    def test_refuses_a_card_without_the_branch_of_a_worker(self):
        for branch in ("review/x", "issue/x"):
            card = self.waiting(branch_name=branch)
            self.assert_refused(self.switch(card), f"quota-switch: card {card} has the branch {branch}, not the "
                                "branch of a worker")

    def test_refuses_a_card_in_another_status(self):
        for status in ("running", "review", "blocked", "done"):
            with self.subTest(status=status):
                card = self.waiting(status=status)
                self.assert_refused(self.switch(card), f"show: card {card} is {status}; expected ready", 2)

    def test_refuses_a_card_that_is_not_held_for_a_quota(self):
        for reason in ("infrastructure_cooldown", "blocker_auth", "recent_success", "active_pr"):
            with self.subTest(reason=reason):
                card = self.waiting(reason=reason)
                self.assert_refused(self.switch(card), f"quota-switch: card {card} does not wait for a quota: Hermes "
                                    f"holds it for {reason}", 2)
        self.patch_card(card, events=[])
        self.assert_refused(self.switch(card), f"quota-switch: card {card} does not wait for a quota: Hermes does "
                            "not hold it", 2)

    def test_refuses_a_wait_that_ends_within_one_hour(self):
        for left in (60, 3600):
            with self.subTest(left=left):
                card = self.waiting(left=left, age=9000)
                self.assert_refused(self.switch(card), f"quota-switch: card {card} waits until {utc(self.resets)}, "
                                    "and that is not more than one hour away", 2)

    def test_refuses_a_wait_whose_time_is_over(self):
        # The guard event can be up to 180 seconds old, so the card can look held for that time.
        card = self.waiting(left=-5, age=9000)
        self.assert_refused(self.switch(card), f"quota-switch: card {card} waited until {utc(self.resets)}, and that "
                            "time is over", 2)

    def test_refuses_a_hold_without_a_time_that_is_not_older_than_one_hour(self):
        card = self.waiting(left=None, age=3500)
        since = utc(self.hermes()["cards"][card]["runs"][-1]["ended_at"])
        self.assert_refused(self.switch(card), f"quota-switch: card {card} waits since {since}, and that is not more "
                            "than one hour ago", 2)

    def test_refuses_a_hold_without_a_run_that_a_quota_ended(self):
        ended = int(time.time()) - 9000
        for runs in ([], [{"profile": "if-worker", "outcome": "crashed", "ended_at": ended}]):
            with self.subTest(runs=runs):
                card = self.waiting()
                self.patch_card(card, runs=runs)
                self.assert_refused(self.switch(card), f"quota-switch: card {card} has no run that a quota ended", 2)

    def test_refuses_without_another_provider(self):
        card = self.waiting()
        self.settings(quotaSwitch=True, designWorker=None)
        self.assert_refused(self.switch(card), f"quota-switch: no other provider for card {card}: designWorker is "
                            "missing in .issue-flow.hermes.json")
        card = self.waiting("g-design", "g-vendor")
        self.settings(quotaSwitch=True, modelStrong=None)
        self.assert_refused(self.switch(card), f"quota-switch: no other provider for card {card}: modelStrong is "
                            "missing in .issue-flow.hermes.json")
        card = self.waiting()
        self.settings(quotaSwitch=True, designWorker={"model": "g-design"})
        self.assert_refused(self.switch(card), "quota-switch: quota-switch needs designWorker with model and provider "
                            "in .issue-flow.hermes.json")

    def test_refuses_a_card_that_was_moved_before(self):
        for model, provider, now in (("m-std", None, "g-vendor"), ("g-design", "g-vendor", self.MAIN)):
            with self.subTest(provider=provider):
                self.set_hermes(cards={}, keys={})
                self.comments()
                card = self.waiting(model, provider)
                self.ok(*self.switch(card))
                text = (f"quota-switch: the work of card {card} was moved for a quota before, so the card stays on {now} "
                        "and waits for its quota")
                # Directly after the switch, and again when the new provider has no quota either.
                self.assert_refused(self.switch(card), text, 2)
                self.hold(card, runs=2)
                self.assert_refused(self.switch(card), text, 2)

    def test_a_person_without_write_access_moves_no_card(self):
        card = self.waiting()
        self.comments(self.comment(card, ("m-std", self.MAIN), ("g-design", "g-vendor")), author="stranger",
                      permissions={"stranger": "read"})
        self.ok(*self.switch(card))
        self.assertEqual(self.task(card)["provider_override"], "g-vendor")

    def test_a_rerun_goes_on_after_a_failed_step(self):
        card = self.waiting()
        self.set_hermes(**{**self.hermes(), "failOn": f"set-model {card} g-design --provider g-vendor"})
        self.assert_fails(self.cli(*self.switch(card)), "set-model: fake hermes: the board is locked")
        posted = [self.comment(card, ("m-std", self.MAIN), ("g-design", "g-vendor"))]
        self.assertEqual((self.traces(), self.task(card)["model_override"]), (posted, "m-std"))
        # The hold can be over by then. The card did not run, so its comment must still come true.
        self.hold(card, left=30)
        self.assertEqual(self.ok(*self.switch(card)), {
            "card": card, "issue": 19, "model": "g-design", "provider": "g-vendor",
            "previousModel": "m-std", "previousProvider": None})
        self.assertEqual(self.traces(), posted)
        self.assertEqual(self.task(card)["provider_override"], "g-vendor")

    def test_the_machine_that_does_not_own_the_project_moves_no_card(self):
        card = self.waiting()
        (self.project / ".issue-flow.hermes.local.json").write_text('{"owner": "laptop"}')
        self.assert_refused(self.switch(card), "owner: this project is owned by machine 'laptop'; run its cards there")


class AfterQuotaSwitchTest(QuotaSwitchCase):
    """Each later step on a card that was moved for a quota (12.202)."""

    def moved(self, model="m-std", provider=None, **task):
        card = self.waiting(model, provider, **task)
        self.ok(*self.switch(card))
        return card

    def rounds(self, card, count=3):
        seen = []
        for _ in range(count):
            out = self.next_round(card)
            card = out["card"]
            self.assertEqual((self.task(card)["model_override"], self.task(card)["provider_override"]),
                             (out["model"], out["provider"]))
            seen.append((out["round"], out["of"], out["model"], out["provider"]))
        return card, seen

    def test_the_rounds_keep_the_model_and_round_3_goes_back(self):
        for model, provider, here, back in (
                ("m-std", None, ("g-design", "g-vendor"), ("m-strong", None)),
                ("g-design", "g-vendor", ("m-strong", None), ("g-design", "g-vendor"))):
            with self.subTest(provider=provider):
                self.set_hermes(cards={}, keys={})
                self.comments()
                card, seen = self.rounds(self.moved(model, provider))
                self.assertEqual(seen, [(1, 3, *here), (2, 3, *here), (3, 3, *back)])
                # The new card of round 3 stays there, also at a quota.
                self.hold(card)
                self.assert_refused(self.switch(card), f"quota-switch: the work of card {card} was moved for a "
                                    f"quota before, so the card stays on {back[1] or self.MAIN} and waits for its "
                                    "quota", 2)
                self.came_back(card)
                self.assert_refused(self.argv(card), "rework: #19 has had 3 of 3 repair rounds; set "
                                    "status:needs-feedback and ask the operator", 3)

    def test_the_switch_is_no_round(self):
        for count in (0, 1):
            with self.subTest(count=count):
                self.set_hermes(cards={}, keys={})
                self.used(count)
                before = self.cards_module_count()
                card = self.moved()
                self.assertEqual(self.cards_module_count(), before)
                self.assertEqual(self.rounds(card, 1)[1], [(count + 1, 3, "g-design", "g-vendor")])

    def cards_module_count(self):
        """Return the number of rounds that `cards.py` counts on the issue."""
        module = load_cards()
        with mock.patch.dict(os.environ, self.env, clear=True):
            return len(module.round_comments(module.Ctx(self.project, BOARD), 19, BRANCH))

    def test_a_switch_in_a_round_keeps_the_round(self):
        card = self.card()
        self.next_round(card)
        self.hold(card, runs=2)
        self.ok(*self.switch(card))
        self.assertEqual(self.rounds(card, 1)[1], [(2, 3, "g-design", "g-vendor")])

    def test_escalate_and_step_up_name_rework(self):
        for model, provider, now in (("m-light", None, "g-vendor"), ("g-design", "g-vendor", self.MAIN)):
            for command, step in (("escalate", "escalation"), ("step-up", "tier step")):
                for status in ("review", "blocked", "triage"):
                    with self.subTest(command=command, now=now, status=status):
                        self.set_hermes(cards={}, keys={})
                        self.comments()
                        card = self.moved(model, provider)
                        self.came_back(card, status)
                        argv = [command, "--issue", "19", "--card", card, "--reason", "too hard"]
                        self.assert_refused(
                            argv, f"{step}: card {card} was moved to {now} for a quota, so it has no other tier; "
                            "send the findings with cards.py rework")
        # The named step works.
        self.came_back(card, "blocked")
        self.assertEqual(self.ok(*self.argv(card))["round"], 1)

    def test_escalate_names_the_status_of_a_moved_card_that_did_not_end(self):
        for status in ("ready", "running"):
            with self.subTest(status=status):
                self.set_hermes(cards={}, keys={})
                self.comments()
                card = self.moved()
                self.set_task(card, status=status)
                self.assert_refused(["escalate", "--issue", "19", "--card", card, "--reason", "x"],
                                    f"show: card {card} is {status}; expected review or blocked or triage", 2)

    def test_escalate_and_step_up_after_the_last_round_ask_the_operator(self):
        for command, step in (("escalate", "escalation"), ("step-up", "tier step")):
            with self.subTest(command=command):
                self.set_hermes(cards={}, keys={})
                self.used(3)
                card = self.moved("m-light")
                self.came_back(card, "blocked")
                self.assert_refused([command, "--issue", "19", "--card", card, "--reason", "x"],
                                    f"{step}: #19 has had 3 of 3 repair rounds; set status:needs-feedback and ask "
                                    "the operator", 3)

    def test_an_answer_in_triage_keeps_the_provider_and_the_mark(self):
        card = self.moved()
        self.came_back(card, "triage")
        new = self.ok("answer", "--issue", "19", "--card", card, "--text-file", str(self.findings))["card"]
        self.assertEqual((self.task(new)["model_override"], self.task(new)["provider_override"]),
                         ("g-design", "g-vendor"))
        self.came_back(new, "blocked")
        self.assert_refused(["escalate", "--issue", "19", "--card", new, "--reason", "x"],
                            f"escalation: card {new} was moved to g-vendor for a quota, so it has no other tier; "
                            "send the findings with cards.py rework")
        self.set_task(new, status="ready")
        self.hold(new)
        self.assert_refused(self.switch(new), f"quota-switch: the work of card {new} was moved for a quota before, so the card "
                            "stays on g-vendor and waits for its quota", 2)

    def test_a_switch_that_stopped_does_not_stop_the_escalation(self):
        # The quota came back before the rerun, and the card ran with its old model.
        card = self.waiting()
        self.set_hermes(**{**self.hermes(), "failOn": f"set-model {card} g-design --provider g-vendor"})
        self.assertEqual(self.cli(*self.switch(card)).returncode, 1)
        self.came_back(card, "blocked")
        out = self.ok("escalate", "--issue", "19", "--card", card, "--reason", "too hard")
        self.assertEqual(out, {"card": card, "issue": 19, "model": "m-strong", "requeued": True})

    def test_a_checkpoint_keeps_the_provider(self):
        card = self.moved()
        self.came_back(card)
        self.ok("checkpoint", "--issue", "19", "--card", card, "--remaining", "the page")
        self.assertEqual((self.task(card)["model_override"], self.task(card)["provider_override"]),
                         ("g-design", "g-vendor"))

    def test_both_checks_stay_on_two_providers(self):
        self.settings(quotaSwitch=True, secondCheck={"model": "m-2", "provider": "p-2"})
        for model, provider in (("m-std", None), ("g-design", "g-vendor")):
            with self.subTest(provider=provider):
                self.set_hermes(cards={}, keys={})
                self.comments()
                self.came_back(self.moved(model, provider))
                self.write_check_brief(self.head)
                check = ["check", "--issue", "19", "--head-sha", self.head, "--brief-file", str(self.brief)]
                first = self.ok(*check, "--tier", "standard")["card"]
                second = self.ok(*check, "--second")["card"]
                self.assertEqual([(self.task(c)["model_override"], self.task(c)["provider_override"])
                                  for c in (first, second)], [("m-std", None), ("m-2", "p-2")])


if __name__ == "__main__":
    unittest.main()
