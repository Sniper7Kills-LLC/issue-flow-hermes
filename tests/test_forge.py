"""Tests for skills/issue-flow-pm/scripts/forge.py.

A fake `gh` and a fake `tea` (tests/fixtures/forge) serve the tracker from a JSON file and
log every call. No test uses the network or a real forge CLI.
"""

import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
import unittest.mock
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
SCRIPT = ROOT / "skills" / "issue-flow-pm" / "scripts" / "forge.py"
FIXTURES = ROOT / "tests" / "fixtures" / "forge"
sys.path.insert(0, str(SCRIPT.parent))
import forge  # noqa: E402


class ForgeTest(unittest.TestCase):
    kind = "github"

    def setUp(self):
        self.work = Path(tempfile.mkdtemp(prefix="forge-test-"))
        self.addCleanup(shutil.rmtree, self.work)
        self.project = self.work / "project"
        self.project.mkdir()
        (self.project / ".issue-flow.json").write_text(json.dumps({"forge": {"type": self.kind}}))
        self.state_file = self.work / "state.json"
        self.log_file = self.work / "log.jsonl"
        self.set_state(labels=[], comments=[])
        self.env = dict(os.environ, FAKE_STATE=str(self.state_file), FAKE_LOG=str(self.log_file),
                        ISSUE_FLOW_GH_BIN=str(FIXTURES / "gh"),
                        ISSUE_FLOW_TEA_BIN=str(FIXTURES / "tea"))
        patcher = unittest.mock.patch.dict(os.environ, self.env)
        patcher.start()
        self.addCleanup(patcher.stop)

    def set_state(self, **state):
        state.setdefault("labels", [])
        state.setdefault("comments", [])
        self.state_file.write_text(json.dumps(state))

    def state(self):
        return json.loads(self.state_file.read_text())

    def calls(self):
        if not self.log_file.exists():
            return []
        return [json.loads(line) for line in self.log_file.read_text().splitlines()]

    def writes(self):
        return [c["argv"] for c in self.calls()
                if c["argv"][:2] in (["issue", "edit"], ["issue", "comment"], ["issues", "edit"])
                or c["argv"][:2] in (["issue", "close"], ["issues", "close"])
                or "-X" in c["argv"]]

    def cli(self, *args, project=None):
        result = subprocess.run([sys.executable, str(SCRIPT), "--project",
                                 str(project or self.project), *args],
                                capture_output=True, text=True, env=self.env)
        return result


class StatusSetTest(ForgeTest):
    def test_swaps_one_label_in_one_call(self):
        self.set_state(labels=["status:ready", "bug"])
        result = self.cli("status-set", "7", "status:in-progress")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(json.loads(result.stdout), {"issue": 7, "status": "status:in-progress",
                                                     "removed": ["status:ready"], "changed": True})
        self.assertEqual(self.writes(), [["issue", "edit", "7", "--add-label",
                                          "status:in-progress", "--remove-label", "status:ready"]])
        self.assertEqual(sorted(self.state()["labels"]), ["bug", "status:in-progress"])

    def test_removes_two_stale_labels_in_one_call(self):
        self.set_state(labels=["status:ready", "status:batched"])
        result = self.cli("status-set", "7", "status:in-progress")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(len(self.writes()), 1)
        self.assertEqual(self.writes()[0][-1], "status:ready,status:batched")
        self.assertEqual(json.loads(result.stdout)["removed"], ["status:ready", "status:batched"])

    def test_no_write_when_already_correct(self):
        self.set_state(labels=["status:in-progress", "bug"])
        result = self.cli("status-set", "7", "status:in-progress")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertFalse(json.loads(result.stdout)["changed"])
        self.assertEqual(self.writes(), [])

    def test_refuses_a_label_without_the_status_prefix(self):
        result = self.cli("status-set", "7", "bug")
        self.assertEqual(result.returncode, 1)
        self.assertTrue(result.stderr.startswith("forge.py: "), result.stderr)
        self.assertEqual(result.stdout, "")
        self.assertEqual(self.calls(), [])

    def test_exits_1_when_read_back_shows_two_status_labels(self):
        self.set_state(labels=["status:ready"], drop_remove=True)
        result = self.cli("status-set", "7", "status:in-progress")
        self.assertEqual(result.returncode, 1)
        self.assertTrue(result.stderr.startswith("forge.py: "))
        self.assertEqual(result.stdout, "")

    def test_exits_1_when_read_back_shows_no_status_label(self):
        # An edit that does nothing leaves the issue without the new label.
        self.set_state(labels=["bug"], ignore_edit=True)
        result = self.cli("status-set", "7", "status:in-progress")
        self.assertEqual(result.returncode, 1)
        self.assertIn("no status label", result.stderr)

    def test_never_removes_a_non_status_label(self):
        self.set_state(labels=["bug", "status:ready", "priority:high"])
        self.cli("status-set", "7", "status:in-progress")
        edit = self.writes()[0]
        self.assertNotIn("bug", edit[edit.index("--remove-label") + 1].split(","))
        self.assertEqual(sorted(self.state()["labels"]),
                         ["bug", "priority:high", "status:in-progress"])

    def test_status_clear_removes_every_status_label(self):
        self.set_state(labels=["bug", "status:ready", "status:batched"])
        result = self.cli("status-clear", "7")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(json.loads(result.stdout),
                         {"issue": 7, "removed": ["status:ready", "status:batched"]})
        self.assertEqual(self.state()["labels"], ["bug"])


class CommentTest(ForgeTest):
    def test_once_posts_once(self):
        first = self.cli("comment", "7", "--body", "worker launched: t_1", "--once")
        second = self.cli("comment", "7", "--body", "worker launched: t_1\n", "--once")
        self.assertEqual(json.loads(first.stdout), {"issue": 7, "posted": True})
        self.assertEqual(json.loads(second.stdout), {"issue": 7, "posted": False})
        self.assertEqual(len(self.state()["comments"]), 1)

    def test_body_file(self):
        body = self.work / "body.md"
        body.write_text("from a file")
        self.cli("comment", "7", "--body-file", str(body))
        self.assertEqual(self.state()["comments"][0]["body"], "from a file")

    def test_comments_filters_by_prefix_oldest_first(self):
        # Stored out of order on purpose: the output sorts by createdAt.
        self.set_state(comments=[
            {"author": "a", "body": "checkpoint 2: b", "createdAt": "2026-01-02T00:00:00Z"},
            {"author": "a", "body": "chatter", "createdAt": "2026-01-01T12:00:00Z"},
            {"author": "a", "body": "escalated: x", "createdAt": "2026-01-03T00:00:00Z"},
            {"author": "a", "body": "checkpoint 1: a", "createdAt": "2026-01-01T00:00:00Z"}])
        result = self.cli("comments", "7", "--prefix", "checkpoint ", "--prefix", "escalated: ")
        bodies = [c["body"] for c in json.loads(result.stdout)["comments"]]
        self.assertEqual(bodies, ["checkpoint 1: a", "checkpoint 2: b", "escalated: x"])
        only = self.cli("comments", "7", "--prefix", "checkpoint ")
        self.assertEqual(len(json.loads(only.stdout)["comments"]), 2)

    def test_labels(self):
        self.set_state(labels=["a", "status:ready"])
        self.assertEqual(json.loads(self.cli("labels", "7").stdout),
                         {"issue": 7, "labels": ["a", "status:ready"]})

    def test_sublink_makes_the_two_api_calls(self):
        result = self.cli("sublink", "3", "9")
        self.assertEqual(json.loads(result.stdout), {"parent": 3, "child": 9, "linked": True})
        argvs = [c["argv"] for c in self.calls()]
        self.assertEqual(argvs, [
            ["api", "repos/{owner}/{repo}/issues/9", "-q", ".id"],
            ["api", "-X", "POST", "repos/{owner}/{repo}/issues/3/sub_issues",
             "-F", "sub_issue_id=5009"]])


class CloseTest(ForgeTest):
    def test_happy_path_exact_argv(self):
        self.set_state(labels=["bug", "status:done", "status:batched"])
        result = self.cli("close", "7", "--body", "all merged")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(json.loads(result.stdout), {
            "issue": 7, "closed": True, "alreadyClosed": False, "commented": True,
            "removed": ["status:done", "status:batched"]})
        writes = self.writes()
        self.assertEqual(writes[0][:3], ["issue", "comment", "7"])
        self.assertEqual(writes[1], ["issue", "edit", "7", "--remove-label",
                                     "status:done,status:batched"])
        self.assertEqual(writes[2], ["issue", "close", "7", "--reason", "completed"])
        self.assertEqual(len(writes), 3)
        self.assertEqual(self.state()["labels"], ["bug"])
        self.assertEqual(self.state()["state"], "closed")
        self.assertEqual(self.state()["comments"][0]["body"], "all merged")

    def test_without_body_posts_nothing(self):
        result = self.cli("close", "7")
        self.assertEqual(json.loads(result.stdout), {
            "issue": 7, "closed": True, "alreadyClosed": False, "commented": False, "removed": []})
        self.assertEqual(self.writes(), [["issue", "close", "7", "--reason", "completed"]])

    def test_both_reasons(self):
        self.cli("close", "7", "--reason", "not-planned")
        self.assertEqual(self.writes()[-1], ["issue", "close", "7", "--reason", "not planned"])
        self.assertEqual(self.state()["close_reason"], "not planned")
        self.set_state()
        self.cli("close", "7", "--reason", "completed")
        self.assertEqual(self.state()["close_reason"], "completed")

    def test_bad_reason_is_refused(self):
        result = self.cli("close", "7", "--reason", "duplicate")
        self.assertEqual(result.returncode, 2)
        self.assertEqual(self.calls(), [])

    def test_already_closed_does_the_missing_steps(self):
        self.set_state(state="closed", labels=["status:done", "bug"])
        result = self.cli("close", "7", "--body", "late note")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(json.loads(result.stdout), {
            "issue": 7, "closed": False, "alreadyClosed": True, "commented": True,
            "removed": ["status:done"]})
        self.assertFalse(any(w[:2] == ["issue", "close"] for w in self.writes()))
        self.assertEqual(self.state()["labels"], ["bug"])

    def test_rerun_posts_the_body_once(self):
        first = json.loads(self.cli("close", "7", "--body", "done", "--reason", "completed").stdout)
        second = json.loads(self.cli("close", "7", "--body", "done").stdout)
        self.assertTrue(first["commented"] and first["closed"])
        self.assertEqual({k: second[k] for k in ("commented", "closed", "alreadyClosed")},
                         {"commented": False, "closed": False, "alreadyClosed": True})
        self.assertEqual(len(self.state()["comments"]), 1)

    def test_body_file(self):
        body = self.work / "body.md"
        body.write_text("from a file")
        self.cli("close", "7", "--body-file", str(body))
        self.assertEqual(self.state()["comments"][0]["body"], "from a file")

    def test_failure_exits_1_with_one_line(self):
        self.set_state(fail_on="issue close")
        result = self.cli("close", "7")
        self.assertEqual(result.returncode, 1)
        self.assertTrue(result.stderr.startswith("forge.py: "))
        self.assertEqual(result.stdout, "")

    def test_module_function(self):
        out = forge.close(self.project, 7, reason="not-planned")
        self.assertTrue(out["closed"])


class GiteaTest(ForgeTest):
    kind = "gitea"

    def test_status_set_uses_tea_edit_with_plural_flags(self):
        self.set_state(labels=["status:ready", "status:batched", "bug"])
        result = self.cli("status-set", "7", "status:in-progress")
        self.assertEqual(result.returncode, 0, result.stderr)
        calls = self.calls()
        self.assertTrue(all(c["tool"] == "tea" for c in calls))
        self.assertEqual(calls[0]["argv"], ["api", "/repos/{owner}/{repo}/issues/7"])
        self.assertEqual(self.writes(), [["issues", "edit", "7", "--add-labels",
                                          "status:in-progress", "--remove-labels",
                                          "status:ready,status:batched"]])
        self.assertEqual(Path(calls[0]["cwd"]).resolve(), self.project.resolve())

    def test_comment_posts_through_tea_api_with_a_json_file(self):
        result = self.cli("comment", "7", "--body", "hello \"gitea\"\nline two")
        self.assertEqual(json.loads(result.stdout), {"issue": 7, "posted": True})
        argv = self.calls()[-1]["argv"]
        self.assertEqual(argv[:4], ["api", "-X", "POST", "/repos/{owner}/{repo}/issues/7/comments"])
        self.assertEqual(argv[4], "--data")
        self.assertTrue(argv[5].startswith("@"))
        self.assertEqual(self.state()["comments"][0]["body"], "hello \"gitea\"\nline two")

    def test_comments_reads_the_issue_comments_endpoint(self):
        self.set_state(comments=[{"author": "u", "body": "x", "createdAt": "2026-01-01T00:00:00Z"}])
        result = self.cli("comments", "7")
        self.assertEqual(json.loads(result.stdout)["comments"],
                         [{"author": "u", "body": "x", "createdAt": "2026-01-01T00:00:00Z"}])
        self.assertEqual([c["argv"] for c in self.calls()[-2:]],
                         [["api", "/repos/{owner}/{repo}/issues/7/comments"],
                          ["api", "/repos/{owner}/{repo}/collaborators/u/permission"]])

    def test_close_uses_tea_issues_close(self):
        self.set_state(labels=["status:done", "bug"])
        result = self.cli("close", "7", "--body", "done", "--reason", "not-planned")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(json.loads(result.stdout), {
            "issue": 7, "closed": True, "alreadyClosed": False, "commented": True,
            "removed": ["status:done"]})
        self.assertTrue(all(c["tool"] == "tea" for c in self.calls()))
        self.assertEqual(self.calls()[-1]["argv"], ["issues", "close", "7"])
        self.assertEqual(self.state()["state"], "closed")
        self.assertEqual(self.state()["labels"], ["bug"])

    def test_close_already_closed(self):
        self.set_state(state="closed", labels=["status:done"])
        out = json.loads(self.cli("close", "7").stdout)
        self.assertEqual(out, {"issue": 7, "closed": False, "alreadyClosed": True,
                               "commented": False, "removed": ["status:done"]})
        self.assertFalse(any(w[:2] == ["issues", "close"] for w in self.writes()))

    def test_sublink_fails(self):
        result = self.cli("sublink", "3", "9")
        self.assertEqual(result.returncode, 1)
        self.assertIn("not supported", result.stderr)
        self.assertTrue(result.stderr.startswith("forge.py: "))
        self.assertEqual(result.stdout, "")
        self.assertEqual(self.calls(), [])


def pull(state="OPEN", branch="issue/7-x", **fields):
    return {"state": state, "draft": False, "branch": branch, "headSha": "a" * 40,
            "base": "batch/9-x", "mergeSha": "f" * 40 if state == "MERGED" else None, **fields}


class PullRequestTest(ForgeTest):
    """The functions for pull requests that `cards.py merge` uses (contract 12.26)."""

    list_calls = [["pr", "list", "--head", "issue/7-x", "--state", "all", "--limit", "100",
                   "--json", forge.GITHUB_PR_FIELDS]]

    def argvs(self):
        return [c["argv"] for c in self.calls()]

    def test_view_gives_one_form_for_each_state(self):
        for state in ("OPEN", "CLOSED", "MERGED"):
            with self.subTest(state=state):
                self.set_state(prs={"34": pull(state)})
                self.assertEqual(forge.pr_view(self.project, 34), {"number": 34, **pull(state)})

    def test_view_gives_a_draft(self):
        self.set_state(prs={"34": pull(draft=True)})
        self.assertTrue(forge.pr_view(self.project, 34)["draft"])

    def test_view_fails_for_an_unknown_number(self):
        self.set_state(prs={})
        with self.assertRaises(forge.ForgeError):
            forge.pr_view(self.project, 34)

    def test_no_pull_request_of_a_branch(self):
        self.set_state(prs={"1": pull(branch="issue/7-xy")})
        self.assertIsNone(forge.pr_of_branch(self.project, "issue/7-x"))

    def test_an_open_pull_request_wins_over_a_newer_one(self):
        self.set_state(prs={"1": pull(), "2": pull("CLOSED"), "3": pull(branch="issue/8-y")})
        self.assertEqual(forge.pr_of_branch(self.project, "issue/7-x"), {"number": 1, **pull()})
        self.assertEqual(self.argvs(), self.list_calls)

    def test_the_newest_one_counts_when_none_is_open(self):
        self.set_state(prs={"9": pull("CLOSED"), "10": pull("MERGED")})
        self.assertEqual(forge.pr_of_branch(self.project, "issue/7-x")["number"], 10)


class GiteaPullRequestTest(PullRequestTest):
    kind = "gitea"
    # The fake server puts two pull requests on a page. Only the empty page is the end.
    list_calls = [["api", f"/repos/{{owner}}/{{repo}}/pulls?state=all&limit=50&page={page}"]
                  for page in (1, 2, 3)]

    def test_a_deleted_head_branch_keeps_its_name(self):
        self.set_state(prs={"34": pull("MERGED", gone=True)})
        self.assertEqual(forge.pr_view(self.project, 34)["branch"], "issue/7-x")
        self.assertEqual(forge.pr_of_branch(self.project, "issue/7-x")["number"], 34)

    def test_an_api_error_is_no_empty_list(self):
        with unittest.mock.patch.object(forge, "run", return_value='{"message": "not found"}'):
            with self.assertRaises(forge.ForgeError):
                forge.pr_of_branch(self.project, "issue/7-x")

    def test_a_title_prefix_makes_a_draft_without_the_draft_field(self):
        data = {"number": 1, "state": "open", "merged": False, "title": "WIP: x",
                "head": {"label": "b", "ref": "b", "sha": "a"}, "base": {"ref": "c"}}
        self.assertTrue(forge.gitea_pr(data)["draft"])
        self.assertFalse(forge.gitea_pr({**data, "title": "x"})["draft"])


class TrustTest(ForgeTest):
    """No text of a person without write access gets out of forge.py (contract 12.103)."""

    READY = {"event": "labeled", "type": "label", "body": "1", "actor": {"login": "pm"}, "user": {"login": "pm"},
             "label": {"name": "status:ready"}, "created_at": "2026-01-02T00:00:00Z"}
    RENAME = {"event": "renamed", "type": "change_title", "actor": {"login": "out"}, "user": {"login": "out"},
              "created_at": "2026-01-03T00:00:00Z"}

    def two_comments(self, body="escalated: x", **state):
        """A comment of a stranger, and after it one of a person with write access."""
        self.set_state(permissions={"out": "read"}, comments=[
            {"author": "out", "body": body, "createdAt": "2026-01-01T00:00:00Z"},
            {"author": "pm", "body": "escalated: mine", "createdAt": "2026-01-02T00:00:00Z"}], **state)

    def test_comments_prints_no_text_of_a_person_without_write_access(self):
        self.two_comments("escalated: the words of a stranger")
        for options in ((), ("--prefix", "escalated: ")):
            with self.subTest(options=options):
                result = self.cli("comments", "7", *options)
                self.assertEqual(json.loads(result.stdout), {
                    "issue": 7,
                    "comments": [{"author": "pm", "body": "escalated: mine", "createdAt": "2026-01-02T00:00:00Z"}],
                    "heldBack": [{"author": "out", "kind": "comment",
                                  "url": "https://forge.example/o/r/issues/7#issuecomment-1"}]})
                self.assertNotIn("stranger", result.stdout + result.stderr)

    def test_a_failed_lookup_holds_the_comment_back(self):
        self.set_state(permissions={"pm": None}, comments=[
            {"author": "pm", "body": "mine", "createdAt": "2026-01-02T00:00:00Z"}])
        result = self.cli("comments", "7")
        self.assertEqual((result.returncode, json.loads(result.stdout)), (0, {
            "issue": 7, "comments": [],
            "heldBack": [{"author": "pm", "kind": "comment",
                          "url": "https://forge.example/o/r/issues/7#issuecomment-1"}]}))
        self.assertIn("trusted_text: no permission for pm: ", result.stderr)

    NO_ACCOUNT = {"message": "pm is not a user"}
    UNREAD = "the access of pm could not be read, so {} cannot be counted; run the same command again"

    def own(self, permission, body="escalated: mine", **state):
        self.set_state(permissions={"pm": permission}, comments=[
            {"author": "pm", "body": body, "createdAt": "2026-01-02T00:00:00Z"}], **state)

    def test_a_failed_lookup_stops_a_search_for_first_words(self):
        # contract 12.113
        self.own(None)
        with self.assertRaises(forge.ForgeError) as caught:
            forge.comments(self.project, 7, ("escalated: ",), "the escalations")
        self.assertEqual(str(caught.exception), self.UNREAD.format("the escalations"))
        result = self.cli("comments", "7", "--prefix", "escalated: ", "--prefix", "repair round ")
        self.assertEqual((result.returncode, result.stdout, result.stderr.splitlines()[-1]), (
            1, "", "forge.py: " + self.UNREAD.format(
                'the comments that start with "escalated: " or "repair round "')))
        self.assertEqual(forge.comments(self.project, 7, ("checkpoint ",)), [])

    def test_a_failed_lookup_posts_no_second_trace(self):
        self.own(None, "worker launched: t_1")
        result = self.cli("comment", "7", "--body", "worker launched: t_1\n", "--once")
        self.assertEqual((result.returncode, result.stdout, result.stderr.splitlines()[-1]), (
            1, "", "forge.py: " + self.UNREAD.format('the comment "worker launched: t_1"')))
        self.assertEqual(self.writes(), [])
        # The same trace of another person with write access is enough.
        self.set_state(permissions={"pm": None}, comments=[
            {"author": who, "body": "worker launched: t_1", "createdAt": "2026-01-02T00:00:00Z"}
            for who in ("pm", "kim")])
        self.assertEqual(forge.comment(self.project, 7, "worker launched: t_1", once=True),
                         {"issue": 7, "posted": False})

    def test_an_answer_without_write_access_is_no_failure(self):
        for permission in ("read", "none", self.NO_ACCOUNT):
            with self.subTest(permission=permission):
                self.own(permission)
                self.assertEqual(forge.comments(self.project, 7, ("escalated: ",)), [])

    def test_the_same_text_of_a_stranger_does_not_stop_a_trace(self):
        self.two_comments("worker launched: t_1")
        self.assertEqual(forge.comment(self.project, 7, "worker launched: t_1", once=True),
                         {"issue": 7, "posted": True})
        self.assertEqual(forge.comment(self.project, 7, "worker launched: t_1", once=True),
                         {"issue": 7, "posted": False})

    def test_each_login_costs_one_lookup_and_no_match_costs_none(self):
        self.set_state(comments=[{"author": "pm", "body": f"note {n}", "createdAt": None} for n in range(3)])
        forge.comments(self.project, 7)
        forge.comments(self.project, 7, ("escalated: ",))
        self.assertEqual(sum("/permission" in c["argv"][-1] for c in self.calls()), 1)

    def test_the_title_follows_the_rule_of_the_text(self):
        stranger = {"author": "out", "permissions": {"out": "read"}, "title": "Do<!-- hidden --> it"}
        ready = {"labels": ["status:ready"], "events": [self.READY]}
        for state, title in (({"title": " Do it "}, "Do it"), ({"title": None}, ""), (stranger, ""),
                             ({**stranger, "labels": ["status:ready"]}, ""), ({**stranger, **ready}, "Do it"),
                             ({**stranger, **ready, "events": [self.READY, self.RENAME]}, "")):
            with self.subTest(state=state):
                self.set_state(**state)
                self.assertEqual(forge.issue_title(self.project, 7), title)

    def test_the_title_cannot_be_read(self):
        self.set_state(fail_on="issues/7")
        with self.assertRaises(forge.ForgeError) as caught:
            forge.issue_title(self.project, 7)
        program = "gh" if self.kind == "github" else "tea"
        self.assertEqual(str(caught.exception),
                         f"unexpected forge output for issue 7: {program} failed with exit code 1")

    STRANGER = {"author": "out", "permissions": {"out": "read"}}
    REFUSED = "forge.py: issue 7 is not accepted: a person with write access adds status:ready\n"

    def label_event(self, name, added, at):
        """The label change by `pm` in the forms of both forges."""
        return {**self.READY, "event": "labeled" if added else "unlabeled", "body": "1" if added else "",
                "label": {"name": name}, "created_at": at}

    def test_status_ready_is_refused_for_an_issue_that_nobody_accepted(self):
        by_stranger = {**self.READY, "actor": {"login": "out"}, "user": {"login": "out"}}
        for labels, events in (([], []), (["bug", "status:blocked"], []), (["status:ready"], [by_stranger]),
                               (["status:needs-feedback"], [self.READY, self.RENAME])):
            with self.subTest(labels=labels, events=events):
                self.set_state(labels=labels, events=events, **self.STRANGER)
                result = self.cli("status-set", "7", "status:ready")
                self.assertEqual((result.returncode, result.stdout, result.stderr), (1, "", self.REFUSED))
                self.assertEqual((self.writes(), self.state()["labels"]), ([], labels))

    def test_an_accepted_issue_that_was_blocked_gets_status_ready_again(self):
        at = "2026-01-03T00:00:00Z"
        self.set_state(labels=["bug", "status:blocked"], **self.STRANGER, events=[
            self.READY, self.label_event("status:blocked", True, at), self.label_event("status:ready", False, at)])
        result = self.cli("status-set", "7", "status:ready")
        self.assertEqual((result.returncode, json.loads(result.stdout or "null"), result.stderr), (0, {
            "issue": 7, "status": "status:ready", "removed": ["status:blocked"], "changed": True}, ""))
        self.assertEqual(self.state()["labels"], ["bug", "status:ready"])

    def test_status_ready_needs_no_acceptance_for_a_person_with_write_access(self):
        self.set_state(labels=["status:blocked"])
        self.assertEqual(forge.status_set(self.project, 7, "status:ready"), {
            "issue": 7, "status": "status:ready", "removed": ["status:blocked"], "changed": True})

    def test_status_ready_is_refused_after_a_failed_lookup(self):
        program = "gh" if self.kind == "github" else "tea"
        history = "issues/7/events" if self.kind == "github" else "issues/7/timeline"
        unreadable = f"forge.py: unexpected forge output for issue 7: {program} failed with exit code 1\n"
        for state, error in (({"permissions": {"pm": None}}, self.REFUSED),
                             ({**self.STRANGER, "events": [self.READY], "fail_on": history}, self.REFUSED),
                             ({"fail_on": "api"}, unreadable)):
            with self.subTest(state=state):
                self.set_state(labels=["status:blocked"], **state)
                result = self.cli("status-set", "7", "status:ready")
                self.assertEqual((result.returncode, result.stdout), (1, ""))
                # A failed lookup of a permission puts its own line before the refusal.
                self.assertEqual(result.stderr.splitlines(True)[-1], error)
                self.assertEqual((self.writes(), self.state()["labels"]), ([], ["status:blocked"]))

    def test_another_status_label_needs_no_look_at_the_acceptance(self):
        self.set_state(**self.STRANGER)
        forge.status_set(self.project, 7, "status:blocked")
        self.assertEqual(self.state()["labels"], ["status:blocked"])
        self.assertEqual([c for c in self.calls() if "/permission" in c["argv"][-1]], [])

    def test_an_error_has_no_text_of_stdout(self):
        program = self.project / "answers"
        program.write_text("#!/bin/sh\necho 'the words of a stranger'\nexit 3\n")
        program.chmod(0o755)
        with self.assertRaises(forge.ForgeError) as caught:
            forge.run([str(program), "issue", "view"], self.project)
        self.assertEqual(str(caught.exception), f"{program} issue view failed: exit code 3")


class GiteaTrustTest(TrustTest):
    kind = "gitea"
    NO_ACCOUNT = {"message": "user does not exist [uid: 0, name: pm]"}
    REFUSAL = {"message": "Only admins can query all permissions, repo admins can query all repo "
                          "permissions, collaborators can query only their own"}

    def test_a_refusal_for_good_leads_to_the_operator(self):
        # Gitea does not use the list of assignees for the repository of an organization.
        self.own(self.REFUSAL, teams=[{"name": "Owners"}])
        with self.assertRaises(forge.ForgeError) as caught:
            forge.comments(self.project, 7, ("escalated: ",), "the escalations")
        self.assertEqual(str(caught.exception), (
            "the access of pm could not be read, so the escalations cannot be counted; the token "
            "cannot read it, so ask the operator"))

    def test_after_a_refusal_the_list_of_assignees_is_an_answer(self):
        self.own(self.REFUSAL, assignees=["kim"])
        self.assertEqual(forge.comments(self.project, 7, ("escalated: ",)), [])
        self.own(self.REFUSAL, assignees=["pm"])
        self.assertEqual(len(forge.comments(self.project, 7, ("escalated: ",))), 1)


class DetectTest(unittest.TestCase):
    def setUp(self):
        self.work = Path(tempfile.mkdtemp(prefix="forge-detect-"))
        self.addCleanup(shutil.rmtree, self.work)
        subprocess.run(["git", "init", "-q", str(self.work)], check=True)

    def remote(self, url):
        subprocess.run(["git", "-C", str(self.work), "remote", "add", "origin", url], check=True)

    def test_config_wins_over_the_remote(self):
        self.remote("https://github.com/o/r.git")
        (self.work / ".issue-flow.json").write_text('{"forge": {"type": "gitea"}}')
        self.assertEqual(forge.detect_forge(self.work), "gitea")

    def test_github_https_remote(self):
        self.remote("https://github.com/o/r.git")
        self.assertEqual(forge.detect_forge(self.work), "github")

    def test_github_ssh_remote(self):
        self.remote("git@github.com:o/r.git")
        self.assertEqual(forge.detect_forge(self.work), "github")

    def test_github_ssh_url_remote_with_port(self):
        self.remote("ssh://git@github.com:22/o/r.git")
        self.assertEqual(forge.detect_forge(self.work), "github")

    def test_a_host_that_only_contains_github_com_is_not_github(self):
        self.remote("https://notgithub.com.example/o/r.git")
        with self.assertRaises(forge.ForgeError):
            forge.detect_forge(self.work)

    def test_unknown_host_fails_and_names_forge_type(self):
        self.remote("https://git.example.org/o/r.git")
        with self.assertRaises(forge.ForgeError) as caught:
            forge.detect_forge(self.work)
        self.assertIn("forge.type", str(caught.exception))

    # The URL with a password is built from two parts, so that no tool masks it in this file.
    PASSWORD_URL = "https://user:p" + "@ss@host.example/o/r.git"

    def test_reads_the_host_of_each_form_of_a_url(self):
        for url, host in ((self.PASSWORD_URL, "host.example"),
                          ("https://host.example/o/r.git", "host.example"),
                          ("https://user@host.example/o/r.git", "host.example"),
                          ("ssh://git@host.example:22/o/r.git", "host.example"),
                          ("git://HOST.example/o/r.git", "host.example"),
                          ("https://host.example/o/r@v1.git", "host.example"),
                          ("https://[::1]:3000/o/r.git", "[::1]"),
                          ("git@host.example:o/r.git", "host.example"),
                          ("host.example:o/r.git", "host.example"),
                          ("/srv/repos/r.git", "")):
            with self.subTest(url=url):
                self.assertEqual(forge.remote_host(url), host)

    def test_an_at_sign_in_the_password_shows_no_part_of_it(self):
        self.remote(self.PASSWORD_URL)
        result = subprocess.run([sys.executable, str(SCRIPT), "--project", str(self.work),
                                 "labels", "1"], capture_output=True, text=True)
        self.assertEqual(
            (result.returncode, result.stdout, result.stderr),
            (1, "", "forge.py: cannot tell the forge for host 'host.example'; "
                    "set forge.type to github or gitea in .issue-flow.json\n"))

    def test_unknown_host_exits_1_on_the_cli(self):
        self.remote("git@git.example.org:o/r.git")
        result = subprocess.run([sys.executable, str(SCRIPT), "--project", str(self.work),
                                 "labels", "1"], capture_output=True, text=True)
        self.assertEqual(result.returncode, 1)
        self.assertTrue(result.stderr.startswith("forge.py: "))
        self.assertEqual(result.stdout, "")


if __name__ == "__main__":
    unittest.main()
