"""Tests for scripts/upstream_sync.py. No test uses the network."""

import contextlib
import hashlib
import io
import os
import shutil
import subprocess
import sys
import tempfile
import tomllib
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "scripts"))

import upstream_sync  # noqa: E402

FIXTURES = Path(__file__).resolve().parent / "fixtures" / "upstream_sync"
GIT = ["git", "-c", "user.name=test", "-c", "user.email=test@example.invalid",
       "-c", "commit.gpgsign=false", "-c", "tag.gpgsign=false"]


def init_repo(path):
    """Track every file under `path`, as `--check` reads `git ls-files`."""
    for args in (["init", "-q"], ["add", "."]):
        subprocess.run(GIT + args, cwd=path, check=True)


def run_main(argv):
    err = io.StringIO()
    with contextlib.redirect_stderr(err):
        code = upstream_sync.main(argv)
    return code, err.getvalue()


def head(path):
    return subprocess.run(["git", "rev-parse", "HEAD"], cwd=path, check=True,
                          capture_output=True, text=True).stdout.strip()


class TreeCase(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.tmp)
        self.tree = self.tmp / "tree"
        shutil.copytree(FIXTURES / "tree", self.tree)
        init_repo(self.tree)

    def lock(self):
        return tomllib.loads((self.tree / "upstream.lock").read_text())

    def paths(self):
        return [entry["path"] for entry in self.lock()["file"]]


class CheckTest(TreeCase):
    def check(self):
        return run_main(["--check", "--root", str(self.tree)])

    def test_check_reports_a_missing_lock_as_one_line(self):
        (self.tree / "upstream.lock").unlink()
        code, err = self.check()
        self.assertEqual(code, 1)
        self.assertTrue(err.startswith("upstream_sync: "))
        self.assertEqual(len(err.splitlines()), 1)

    def test_check_passes_on_a_good_tree(self):
        self.assertEqual(self.check(), (0, ""))

    def test_check_fails_and_names_a_verbatim_file_that_differs_by_one_byte(self):
        (self.tree / "sub" / "verbatim.txt").write_text("kept as upstreaM\n")
        code, err = self.check()
        self.assertEqual(code, 1)
        self.assertIn("sub/verbatim.txt", err)
        self.assertEqual(len(err.strip().splitlines()), 1)

    def test_check_fails_when_a_verbatim_file_is_missing(self):
        (self.tree / "sub" / "verbatim.txt").unlink()
        code, err = self.check()
        self.assertEqual(code, 1)
        self.assertIn("sub/verbatim.txt", err)

    def test_check_fails_when_a_patched_file_is_missing(self):
        (self.tree / "patched.txt").unlink()
        code, err = self.check()
        self.assertEqual(code, 1)
        self.assertIn("patched.txt", err)

    def test_check_fails_when_a_rewritten_file_is_missing(self):
        (self.tree / "rewritten.txt").unlink()
        code, err = self.check()
        self.assertEqual(code, 1)
        self.assertIn("rewritten.txt", err)

    def test_check_ignores_patched_and_rewritten_hashes(self):
        # The fixture hashes of these two files never match the tree.
        self.assertEqual(self.check()[0], 0)

    def test_check_ignores_a_deferred_entry_whose_file_does_not_exist(self):
        self.assertIn("planned/deferred.txt", self.paths())
        self.assertFalse((self.tree / "planned" / "deferred.txt").exists())
        self.assertEqual(self.check(), (0, ""))

    def test_check_ignores_dropped_and_new_entries_without_files(self):
        (self.tree / "new.txt").unlink()
        self.assertEqual(self.check()[0], 0)

    def test_check_fails_and_names_a_tracked_file_with_no_lock_entry(self):
        (self.tree / "stray.txt").write_text("no row\n")
        (self.tree / "other.txt").write_text("no row\n")
        init_repo(self.tree)
        code, err = self.check()
        self.assertEqual(code, 1)
        self.assertIn("stray.txt", err)
        self.assertIn("other.txt", err)
        self.assertNotIn("verbatim.txt", err)

    def test_check_does_not_require_a_lock_entry_for_the_lock_itself(self):
        self.assertEqual(self.check(), (0, ""))

    def test_check_ignores_an_untracked_file_with_no_lock_entry(self):
        (self.tree / "scratch.txt").write_text("untracked\n")
        self.assertEqual(self.check(), (0, ""))


class RegisterNewTest(TreeCase):
    def register(self):
        return run_main(["--register-new", "--root", str(self.tree)])

    def test_register_new_appends_sorted_entries_for_tracked_files_only(self):
        before = self.lock()["file"]
        (self.tree / "zeta.txt").write_text("z\n")
        (self.tree / "alpha.txt").write_text("a\n")
        (self.tree / "untracked.txt").write_text("u\n")
        for name in ("zeta.txt", "alpha.txt"):
            subprocess.run(GIT + ["add", name], cwd=self.tree, check=True)
        self.assertEqual(self.register(), (0, ""))
        files = self.lock()["file"]
        self.assertEqual(files[:len(before)], before)
        added = files[len(before):]
        self.assertEqual([e["path"] for e in added], ["alpha.txt", "zeta.txt"])
        for entry in added:
            self.assertEqual((entry["mode"], entry["upstream_sha256"], entry["notes"]),
                             ("new", "", "Port-only file."))
            self.assertNotIn("upstream_path", entry)
        self.assertEqual(run_main(["--check", "--root", str(self.tree)]), (0, ""))

    def test_register_new_is_idempotent(self):
        (self.tree / "alpha.txt").write_text("a\n")
        subprocess.run(GIT + ["add", "alpha.txt"], cwd=self.tree, check=True)
        self.register()
        first = (self.tree / "upstream.lock").read_bytes()
        self.assertEqual(self.register(), (0, ""))
        self.assertEqual((self.tree / "upstream.lock").read_bytes(), first)

    def test_register_new_changes_nothing_when_every_file_has_an_entry(self):
        old = (self.tree / "upstream.lock").read_bytes()
        self.register()
        self.assertEqual(self.lock()["file"], tomllib.loads(old.decode())["file"])


class ReportOnlyOptionTest(unittest.TestCase):
    def test_report_only_without_to_is_an_error(self):
        with tempfile.TemporaryDirectory() as tmp:
            code, err = run_main(["--report-only", "--root", tmp])
            self.assertEqual(code, 1)
            self.assertEqual(err, "upstream_sync: --report-only requires --to\n")
            code, err = run_main(["--check", "--report-only", "--root", tmp])
            self.assertEqual(code, 1)
            self.assertIn("--report-only requires --to", err)


class SyncTest(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.tmp)
        self.upstream = self.tmp / "upstream"
        source = self.upstream / "issue-flow"
        source.mkdir(parents=True)
        (self.upstream / "evals").mkdir()
        (source / "verbatim.txt").write_text("old verbatim\n")
        (source / "script.sh").write_text("#!/bin/sh\necho old\n")
        (source / "script.sh").chmod(0o755)
        (source / "patched.txt").write_text("old patched\n")
        (source / "rewritten.txt").write_text("old rewritten\n")
        (source / "deferred.txt").write_text("old deferred\n")
        (source / "deleted.txt").write_text("old deleted\n")
        (source / "dropped.txt").write_text("old dropped\n")
        (source / "unchanged.txt").write_text("same\n")
        (self.upstream / "evals" / "rule-inventory.json").write_text("{}\n")
        self.old_commit = self.commit("v1")
        (source / "verbatim.txt").write_text("new verbatim\n")
        (source / "script.sh").write_text("#!/bin/sh\necho new\n")
        (source / "patched.txt").write_text("new patched\n")
        (source / "rewritten.txt").write_text("new rewritten\n")
        (source / "deferred.txt").write_text("new deferred\n")
        (source / "dropped.txt").write_text("new dropped\n")
        (source / "deleted.txt").unlink()
        (source / "added.txt").write_text("brand new upstream file\n")
        (self.upstream / "evals" / "other.json").write_text("not ported\n")
        self.new_commit = self.commit("v2")

        self.root = self.tmp / "port"
        (self.root / "sub").mkdir(parents=True)
        (self.root / "sub" / "verbatim.txt").write_text("old verbatim\n")
        (self.root / "script.sh").write_text("#!/bin/sh\necho old\n")
        (self.root / "script.sh").chmod(0o755)
        (self.root / "patched.txt").write_text("port patched\n")
        (self.root / "rewritten.txt").write_text("port rewritten\n")
        (self.root / "port-only.txt").write_text("port only\n")

        def entry(path, mode, upstream, notes=""):
            result = {"path": path, "mode": mode, "notes": notes,
                      "upstream_sha256": self.sha(upstream) if upstream else ""}
            if upstream:
                result["upstream_path"] = upstream
            return result

        entries = [
            entry("sub/verbatim.txt", "verbatim", "issue-flow/verbatim.txt"),
            entry("script.sh", "verbatim", "issue-flow/script.sh"),
            entry("patched.txt", "patched", "issue-flow/patched.txt"),
            entry("rewritten.txt", "rewritten", "issue-flow/rewritten.txt"),
            entry("planned/deferred.txt", "deferred", "issue-flow/deferred.txt", "Phase 4."),
            entry("dropped.txt", "dropped", "issue-flow/dropped.txt", "Not used."),
            entry("gone.txt", "dropped", "issue-flow/deleted.txt", "Not used."),
            entry("evals/rule-inventory.json", "deferred", "evals/rule-inventory.json"),
            entry("port-only.txt", "new", None, "Port-only file."),
        ]
        (self.root / "upstream.lock").write_text(
            upstream_sync.serialize_lock(str(self.upstream), "v1", self.old_commit, entries))
        for args in (["init", "-q"], ["add", "."], ["commit", "-q", "-m", "port"]):
            subprocess.run(GIT + args, cwd=self.root, check=True)

    def sha(self, upstream_path):
        blob = subprocess.run(["git", "show", f"{self.old_commit}:{upstream_path}"],
                              cwd=self.upstream, check=True, capture_output=True).stdout
        return hashlib.sha256(blob).hexdigest()

    def commit(self, tag):
        for args in (["init", "-q"], ["add", "-A"], ["commit", "-q", "-m", tag], ["tag", tag]):
            subprocess.run(GIT + args, cwd=self.upstream, check=True)
        return head(self.upstream)

    def run_sync(self, *options):
        return run_main([*options, "--root", str(self.root), "--repository", str(self.upstream)])

    def lock(self):
        return tomllib.loads((self.root / "upstream.lock").read_text())

    def report(self):
        return (self.root / "sync-report.md").read_text()

    def test_sync_copies_verbatim_files_and_updates_the_lock(self):
        self.assertEqual(self.run_sync("--to", "v2"), (0, ""))
        self.assertEqual((self.root / "sub" / "verbatim.txt").read_text(), "new verbatim\n")
        self.assertIn("echo new", (self.root / "script.sh").read_text())
        self.assertTrue(os.access(self.root / "script.sh", os.X_OK))
        self.assertFalse(os.access(self.root / "sub" / "verbatim.txt", os.X_OK))
        self.assertEqual((self.root / "patched.txt").read_text(), "port patched\n")
        self.assertEqual((self.root / "rewritten.txt").read_text(), "port rewritten\n")
        self.assertFalse((self.root / "planned" / "deferred.txt").exists())
        lock = self.lock()
        self.assertEqual((lock["tag"], lock["commit"]), ("v2", self.new_commit))
        self.assertEqual(lock["repository"], str(self.upstream))
        by_path = {e["path"]: e for e in lock["file"]}
        for entry in lock["file"]:
            location = entry.get("upstream_path")
            if location and entry["path"] != "gone.txt":
                blob = (self.upstream / location).read_bytes()
                self.assertEqual(entry["upstream_sha256"], hashlib.sha256(blob).hexdigest())
        self.assertEqual(by_path["gone.txt"]["upstream_sha256"], self.sha("issue-flow/deleted.txt"))
        self.assertEqual(by_path["port-only.txt"]["upstream_sha256"], "")
        self.assertEqual([e["path"] for e in lock["file"]],
                         [e["path"] for e in tomllib.loads(
                             upstream_sync.serialize_lock("", "", "", lock["file"]))["file"]])

    def test_sync_report_lists_changes_to_non_verbatim_files(self):
        self.run_sync("--to", "v2")
        report = self.report()
        changes = report.split("## New upstream files")[0]
        for heading in ("### `issue-flow/patched.txt` (patched)",
                        "### `issue-flow/rewritten.txt` (rewritten)",
                        "### `issue-flow/deferred.txt` (deferred)",
                        "### `issue-flow/dropped.txt` (dropped)"):
            self.assertIn(heading, changes)
        self.assertIn("+new patched", changes)
        self.assertIn("+new deferred", changes)
        self.assertNotIn("verbatim.txt", changes)
        self.assertNotIn("unchanged.txt", changes)

    def test_sync_report_lists_new_and_deleted_upstream_files(self):
        self.run_sync("--to", "v2")
        added, deleted = self.report().split("## New upstream files without lock entries")[1] \
            .split("## Deleted upstream files")
        self.assertIn("- `issue-flow/added.txt`", added)
        self.assertNotIn("unchanged.txt", added.split("issue-flow/added.txt")[0])
        self.assertNotIn("evals/other.json", added)
        self.assertNotIn("verbatim.txt", added)
        self.assertIn("- `issue-flow/deleted.txt`", deleted)

    def test_report_only_changes_neither_the_port_nor_the_lock(self):
        old_lock = (self.root / "upstream.lock").read_bytes()
        self.assertEqual(self.run_sync("--to", "v2", "--report-only"), (0, ""))
        self.assertEqual((self.root / "upstream.lock").read_bytes(), old_lock)
        self.assertEqual((self.root / "sub" / "verbatim.txt").read_text(), "old verbatim\n")
        self.assertIn("### `issue-flow/rewritten.txt` (rewritten)", self.report())

    def test_sync_refuses_a_dirty_tree_without_writing_files(self):
        (self.root / "sub" / "verbatim.txt").write_text("local edit\n")
        old_lock = (self.root / "upstream.lock").read_bytes()
        self.assertEqual(self.run_sync("--to", "v2"),
                         (1, "upstream_sync: working tree has uncommitted changes\n"))
        self.assertEqual((self.root / "sub" / "verbatim.txt").read_text(), "local edit\n")
        self.assertEqual((self.root / "upstream.lock").read_bytes(), old_lock)
        self.assertFalse((self.root / "sync-report.md").exists())

    def test_sync_reports_an_unknown_tag_as_one_line(self):
        code, err = self.run_sync("--to", "v9", "--report-only")
        self.assertEqual(code, 1)
        self.assertTrue(err.startswith("upstream_sync: "))
        self.assertEqual(len(err.splitlines()), 1)

    def test_check_passes_after_a_sync_is_committed(self):
        self.run_sync("--to", "v2")
        (self.root / "sync-report.md").unlink()
        self.assertEqual(run_main(["--check", "--root", str(self.root)]), (0, ""))


class SerializeTest(unittest.TestCase):
    def test_serialize_lock_round_trips_through_tomllib(self):
        entries = [{"path": 'q"uote.md', "mode": "new", "upstream_sha256": "",
                    "notes": "Line one.\nLine two \\ end."},
                   {"path": "b", "mode": "deferred", "upstream_sha256": "x", "notes": "",
                    "upstream_path": "issue-flow/b"}]
        text = upstream_sync.serialize_lock("https://example.invalid/r", "v1", "abc", entries)
        lock = tomllib.loads(text)
        self.assertEqual(lock["file"], entries)
        self.assertEqual(text.count("upstream_path"), 1)
        self.assertEqual((lock["repository"], lock["tag"], lock["commit"]),
                         ("https://example.invalid/r", "v1", "abc"))


def is_top_of_git_worktree(path):
    result = subprocess.run(["git", "-C", str(path), "rev-parse", "--show-toplevel"],
                            capture_output=True, text=True)
    return result.returncode == 0 and Path(result.stdout.strip()).resolve() == path.resolve()


@unittest.skipUnless(is_top_of_git_worktree(ROOT),
                     "the tests do not run in a git worktree, so there are no tracked files")
class RealTreeTest(unittest.TestCase):
    """Run `--check` on the repository of the tests (contract 12.49)."""

    def test_the_repository_passes_the_check(self):
        self.assertEqual(run_main(["--check", "--root", str(ROOT)]), (0, ""))

    def test_the_check_fails_on_a_tracked_test_file_with_no_lock_entry(self):
        with tempfile.TemporaryDirectory() as tmp:
            tree = Path(tmp) / "tree"
            for path in upstream_sync.tracked_files(ROOT):
                target = tree / path
                target.parent.mkdir(parents=True, exist_ok=True)
                shutil.copy2(ROOT / path, target)
            (tree / "tests" / "test_without_entry.py").write_text("# no lock entry\n")
            init_repo(tree)
            self.assertEqual(run_main(["--check", "--root", str(tree)]),
                             (1, "upstream_sync: tracked file has no lock entry: "
                                 "tests/test_without_entry.py\n"))


class RealLockTest(unittest.TestCase):
    """Read the repository's own `upstream.lock`. Offline; needs no upstream clone."""

    @classmethod
    def setUpClass(cls):
        with (ROOT / "upstream.lock").open("rb") as handle:
            cls.lock = tomllib.load(handle)

    def test_lock_names_v0_22_2(self):
        self.assertEqual(self.lock["repository"],
                         "https://github.com/Sniper7Kills-LLC/claude-plugins")
        self.assertEqual(self.lock["tag"], "issue-flow--v0.22.2")
        self.assertEqual(self.lock["commit"], "94fc108e7fe5d9c05918e0f6f80b9dad0d909da3")

    def test_the_guard_on_permission_prompts_is_dropped_with_the_reason(self):
        entries = [e for e in self.lock["file"] if e["path"] == "issue-flow/hooks/guard-prompt.py"]
        self.assertEqual(entries, [{
            "path": "issue-flow/hooks/guard-prompt.py",
            "mode": "dropped",
            "upstream_sha256": "7f144839b45837f728133811716adb27c3241f03d3cb1df919bf03385dda6d87",
            "notes": ("Claude Code hook that refuses a permission prompt of a background agent. Hermes refuses "
                      "such a command in a headless run by itself, and no prompt waits."),
            "upstream_path": "issue-flow/hooks/guard-prompt.py",
        }])

    def test_the_notes_name_the_issues_of_the_parts_that_are_left_out(self):
        notes = {e["path"]: e["notes"] for e in self.lock["file"]}
        limit = "The limit on the merges of an unattended run is left out: issue #291."
        public = "The separate yes for `autonomous` on a public repository is left out: issue #292."
        for path, texts in {
            "issue-flow/hooks/guard-unattended-merge.py": [limit],
            "skills/issue-flow-pm/SKILL.md": [limit],
            "skills/issue-flow-pm/scripts/preflight.py": [limit],
            "skills/issue-flow-pm/references/session-config.md": [limit, public],
        }.items():
            for text in texts:
                with self.subTest(path=path, text=text):
                    self.assertIn(text, notes[path])

    def test_every_sourced_entry_has_upstream_path_and_hash(self):
        for entry in self.lock["file"]:
            if entry["mode"] == "new":
                continue
            self.assertTrue(entry.get("upstream_path"), entry["path"])
            self.assertEqual(len(entry["upstream_sha256"]), 64, entry["path"])

    def test_upstream_paths_are_unique(self):
        paths = [e["upstream_path"] for e in self.lock["file"] if "upstream_path" in e]
        self.assertEqual(len(paths), len(set(paths)))

    def test_verbatim_files_match_the_lock(self):
        for entry in self.lock["file"]:
            if entry["mode"] == "verbatim":
                self.assertEqual(upstream_sync.sha256(ROOT / entry["path"]),
                                 entry["upstream_sha256"], entry["path"])


if __name__ == "__main__":
    unittest.main()
