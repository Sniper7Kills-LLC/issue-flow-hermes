"""Tests for `projects.py idea hand-off` (contract sections 12.31 and 12.32).

The invented idea below is also the fixture of the later hand-off sections: `invented_idea` makes a planning
folder with three repositories in two organisations. Every run uses a temporary Hermes home and HOME, the
fake `gh` of tests/fixtures/projects/ and real temporary git repositories. Nothing touches a real idea.
The classes from `WriteBase` on make the repositories: GitHub is a folder of bare repositories.
"""

import datetime
import fcntl
import importlib.util
import json
import os
import re
import shutil
import subprocess
import sys
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parent.parent


def load(name, path):
    spec = importlib.util.spec_from_file_location(name, path)
    module = importlib.util.module_from_spec(spec)
    keep, sys.dont_write_bytecode = sys.dont_write_bytecode, True   # no __pycache__ next to the source
    try:
        spec.loader.exec_module(module)
    finally:
        sys.dont_write_bytecode = keep
    return module


projects_tests = load("projects_tests_for_handoff", ROOT / "tests" / "test_projects.py")
ideas_tests = load("ideas_tests_for_handoff", ROOT / "tests" / "test_ideas.py")     # the fake gateway and its rooms

FEATURES = ("features/00-foundation.md", "features/01-stock.md", "features/02-screens.md")


def layout_entries():
    """The invented layout: two repositories of `acme`, one of `acme-labs`, and a cycle in `needs`."""
    return [
        {"name": "inventory-api", "repository": "acme/inventory-api", "features": [FEATURES[0], FEATURES[1]],
         "purpose": "Keeps the stock.", "stack": "Python 3.14\n\n- PostgreSQL",
         "branch_model": "dev-and-live", "visibility": "private",
         "needs": [{"from": "inventory-web", "what": "the screens"}]},
        {"name": "inventory-web", "owner": "acme", "features": [FEATURES[0], FEATURES[2]],
         "visibility": "mirrored", "needs": [{"from": "inventory-api", "what": "the stock API"}]},
        {"name": "Stock Scanner", "repository": "acme-labs/stock-scanner",
         "needs": [{"from": "inventory-api", "what": "the stock API"}]},
    ]


def invented_idea(test, status="approved", spec_status="approved"):
    """Write the registry, the settings and the planning folder of the invented idea. Returns the folder."""
    folder = test.tmp / "data" / "acme" / "_planning" / "inventory"
    (folder / "docs" / "specs" / "features").mkdir(parents=True)
    (folder / "idea.md").write_text("# Inventory\n")
    (folder / "docs" / "specs" / "spec.md").write_text(f"---\nstatus: {spec_status}\n---\n# Inventory\n")
    for feature in FEATURES:
        (folder / "docs" / "specs" / feature).write_text(f"# {feature}\n")
    (folder / "docs" / "specs" / "repositories.json").write_text(
        json.dumps({"version": 1, "repositories": layout_entries()}))
    test.git("init", "-q", "-b", "main", str(folder))
    test.git("add", "-A", cwd=folder)
    test.git("commit", "-q", "-m", "plan", cwd=folder)
    head = test.git("rev-parse", "HEAD", cwd=folder).strip()
    test.registry.parent.mkdir(parents=True, exist_ok=True)
    test.registry.write_text(json.dumps({
        "version": 1, "projects": [],
        "clients": [{"slug": "acme", "name": "Acme", "githubOwner": "acme", "discordCategory": None,
                     "dataDir": None}],
        "ideas": [{"slug": "inventory", "client": "acme", "name": "Inventory", "path": str(folder),
                   "status": status, "projects": [], "approvedCommit": head}]}))
    (test.registry.parent / "settings.json").write_text(json.dumps({"dataDir": str(test.tmp / "data")}))
    return folder


def write_plan_layout(folder, entries):
    """Write the layout, and delete each feature file that no entry names: such a file is refused (contract 12.64)."""
    specs = folder / "docs" / "specs"
    (specs / "repositories.json").write_text(json.dumps({"repositories": entries}))
    named = {f"{feature}" for entry in entries if isinstance(entry, dict) for feature in entry.get("features") or []}
    for path in (specs / "features").iterdir():
        if f"features/{path.name}" not in named:
            path.unlink()


class HandOffBase(projects_tests.Base):
    ARGS = ("idea", "hand-off", "--slug", "inventory", "--dry-run")

    def setUp(self):
        super().setUp()
        self.env.pop("FAKE_GH_REPOS", None)
        self.folder = invented_idea(self)

    def write_layout(self, entries):
        write_plan_layout(self.folder, entries)
        self.commit()

    def commit(self, approve=True):
        """Commit the planning folder. With `approve` the new commit is the approved one (contract 12.54)."""
        self.git("add", "-A", cwd=self.folder)
        self.git("commit", "-q", "--allow-empty", "-m", "change", cwd=self.folder)
        if approve:
            head = self.git("rev-parse", "HEAD", cwd=self.folder).strip()
            self.edit_registry(lambda data: data["ideas"][0].update(approvedCommit=head))

    def edit_registry(self, change):
        data = json.loads(self.registry.read_text())
        change(data)
        self.registry.write_text(json.dumps(data))

    def github(self, **repositories):
        """Set the repositories of the fake GitHub: owner__name={commits, branches, files}."""
        self.env["FAKE_GH_REPOS"] = json.dumps({k.replace("__", "/").replace("_", "-"): v
                                                for k, v in repositories.items()})

    def refused(self, *args, env=None):
        return self.fails(*(args or self.ARGS), env=env)

    def gh_calls(self):
        return [json.loads(line) for line in self.gh_log.read_text().splitlines()] if self.gh_log.exists() else []

    def snapshot(self):
        """The bytes of every file of the temporary directory but the call log of the fake `gh`."""
        return {str(p): p.read_bytes() for p in self.tmp.rglob("*") if p.is_file() and p != self.gh_log}

    def project(self, slug, repository, **more):
        owner, repo = repository.split("/")
        entry = {"slug": slug, "client": "acme", "path": str(self.tmp / "elsewhere" / slug), "board": f"if-{slug}",
                 "forge": {"type": "github", "owner": owner, "repo": repo}, "owner": "local"}
        entry.update(more)
        self.edit_registry(lambda data: data["projects"].append(entry))
        return entry


class DryRun(HandOffBase):
    def expected(self):
        data = self.tmp / "data"
        return {
            "slug": "inventory", "commit": self.git("rev-parse", "HEAD", cwd=self.folder).strip(), "dryRun": True,
            "clients": [{"slug": "acme", "githubOwner": "acme", "new": False},
                        {"slug": "acme-labs", "githubOwner": "acme-labs", "new": True}],
            "repositories": [
                {"name": "inventory-api", "slug": "inventory-api", "repository": "acme/inventory-api",
                 "client": "acme", "path": str(data / "acme" / "inventory-api"), "visibility": "private",
                 "branchModel": "dev-and-live", "features": [FEATURES[0], FEATURES[1]],
                 "sharedFeatures": [FEATURES[0]], "needs": ["inventory-web"],
                 "neededBy": ["inventory-web", "Stock Scanner"], "state": "create", "reason": None, "copy": True,
                 "sendTo": None},
                {"name": "inventory-web", "slug": "inventory-web", "repository": "acme/inventory-web",
                 "client": "acme", "path": str(data / "acme" / "inventory-web"), "visibility": "private",
                 "branchModel": "trunk", "features": [FEATURES[0], FEATURES[2]],
                 "sharedFeatures": [FEATURES[0]], "needs": ["inventory-api"], "neededBy": ["inventory-api"],
                 "state": "empty", "reason": None, "copy": True, "sendTo": None},
                {"name": "Stock Scanner", "slug": "stock-scanner", "repository": "acme-labs/stock-scanner",
                 "client": "acme-labs", "path": str(data / "acme-labs" / "stock-scanner"), "visibility": "private",
                 "branchModel": "trunk", "features": [], "sharedFeatures": [], "needs": ["inventory-api"],
                 "neededBy": [], "state": "create", "reason": None, "copy": True, "sendTo": None},
            ], "warnings": []}

    def test_prints_the_object_and_writes_nothing(self):
        self.github(acme__inventory_web={"commits": 0})
        before = self.snapshot()
        self.assertEqual(self.ok(*self.ARGS), self.expected())
        self.assertEqual(self.snapshot(), before)
        self.assertEqual(self.gh_calls(), [["repo", "view", name, "--json", "isEmpty,visibility"] for name in
                                           ("acme/inventory-api", "acme/inventory-web", "acme-labs/stock-scanner")])
        self.assertEqual(self.calls(), [])

    def test_a_handed_off_idea_is_allowed(self):
        self.edit_registry(lambda data: data["ideas"][0].update(status="handed-off"))
        self.assertEqual(self.ok(*self.ARGS)["slug"], "inventory")

    def test_only_keeps_the_named_entries_and_their_clients(self):
        out = self.ok(*self.ARGS, "--only", "Stock Scanner")
        self.assertEqual(out["clients"], [{"slug": "acme-labs", "githubOwner": "acme-labs", "new": True}])
        self.assertEqual([r["name"] for r in out["repositories"]], ["Stock Scanner"])
        out = self.ok(*self.ARGS, "--only", "inventory-web, inventory-api")
        self.assertEqual([r["name"] for r in out["repositories"]], ["inventory-api", "inventory-web"])
        self.assertEqual(out["repositories"][0]["sharedFeatures"], [FEATURES[0]])
        self.assertEqual(out["repositories"][0]["neededBy"], ["inventory-web", "Stock Scanner"])

    def test_only_with_an_unknown_name(self):
        self.assertEqual(self.refused(*self.ARGS, "--only", "inventory-web,x"),
                         "projects.py: no repository named x in the layout\n")
        self.assertEqual(self.gh_calls(), [])


class Refusals(HandOffBase):
    def test_an_idea_that_is_not_approved(self):
        self.edit_registry(lambda data: data["ideas"][0].update(status="planning"))
        self.assertEqual(self.refused(), "projects.py: idea 'inventory' is 'planning'; approve the plan first\n")

    def test_a_spec_that_is_not_approved(self):
        spec = self.folder / "docs" / "specs" / "spec.md"
        spec.write_text("---\nstatus: review\n---\n")
        self.commit()
        self.assertEqual(self.refused(), "projects.py: the spec of idea 'inventory' has the status 'review'; "
                                         "the lead has not confirmed the approval yet\n")
        spec.unlink()
        self.commit()
        self.assertEqual(self.refused(), "projects.py: the spec of idea 'inventory' has the status 'none'; "
                                         "the lead has not confirmed the approval yet\n")

    def test_uncommitted_changes(self):
        (self.folder / "docs" / "specs" / "spec.md").write_text("---\nstatus: approved\n---\nchanged\n")
        self.assertEqual(self.refused(),
                         "projects.py: the planning folder has uncommitted changes: docs/specs/spec.md\n")
        (self.folder / "docs" / "new.md").write_text("x\n")
        self.assertEqual(self.refused(), "projects.py: the planning folder has uncommitted changes: "
                                         "docs/specs/spec.md, docs/new.md\n")
        self.assertEqual(self.gh_calls(), [])

    def test_an_ignored_file_of_the_plan_is_not_there(self):
        """Contract 12.57: the commit decides whether a file is there, and not the disk."""
        self.git("rm", "-q", "--cached", "docs/specs/features/02-screens.md", cwd=self.folder)
        (self.folder / ".gitignore").write_text("02-screens.md\n")
        self.commit()
        self.assertEqual(self.refused(), "projects.py: the repository layout has 1 problem: inventory-web: "
                                         "docs/specs/features/02-screens.md is not there\n")

    def test_the_check_runs_no_program_of_the_planning_folder(self):
        mark, hook = self.tmp / "ran", self.tmp / "hook"
        hook.write_text(f"#!/bin/sh\ntouch {mark}\n")
        hook.chmod(0o755)
        self.git("config", "core.fsmonitor", str(hook), cwd=self.folder)
        self.ok(*self.ARGS)
        self.assertFalse(mark.exists())

    def test_a_planning_folder_that_is_not_there(self):
        self.edit_registry(lambda data: data["ideas"][0].update(path=str(self.tmp / "gone")))
        self.assertEqual(self.refused(), f"projects.py: there is no planning folder at {self.tmp / 'gone'}\n")


class Layout(HandOffBase):
    def test_every_problem_is_in_one_message(self):
        self.write_layout([
            {"name": "inventory-web", "owner": "acme", "features": ["features/09-x.md"]},
            {"name": "inventory-api", "repository": "acme/inventory-api", "owner": "acme-labs",
             "needs": [{"from": "billing"}]},
            {"name": "Inventory Web", "repository": "acme/other", "visibility": "secret", "branch_model": "gitflow"},
        ])
        self.assertEqual(self.refused(), (
            "projects.py: the repository layout has 6 problems: "
            "inventory-web: docs/specs/features/09-x.md is not there; "
            'inventory-api: repository is "acme/inventory-api", but owner and name give "acme-labs/inventory-api"; '
            'inventory-api: needs "billing", which is no entry; '
            'Inventory Web: the project slug "inventory-web" is the slug of "inventory-web" too; '
            'Inventory Web: visibility "secret" is not private, internal, public or mirrored; '
            'Inventory Web: branch_model "gitflow" is not trunk or dev-and-live\n'))
        self.assertEqual(self.gh_calls(), [])

    def test_one_problem(self):
        self.write_layout([{"name": "inventory-web", "owner": "acme", "needs": [{"from": "inventory-web"}]}])
        self.assertEqual(self.refused(), "projects.py: the repository layout has 1 problem: "
                                         'inventory-web: needs "inventory-web", which is this entry\n')

    def test_the_other_problems_of_an_entry(self):
        (self.folder / "docs" / "specs" / "features" / "link.md").symlink_to("00-foundation.md")
        self.write_layout([
            "x",
            {"owner": "acme"},
            {"name": "--", "repository": "acme/a"},
            {"name": "My App", "owner": "acme"},
            {"name": "b", "repository": "b"},
            {"name": "c", "owner": "a/b"},
            {"name": "d", "owner": "acme", "features": "features/01-stock.md", "needs": "c"},
            {"name": "e", "owner": "acme", "features": ["../spec.md", "features/link.md"], "needs": [{}]},
            {"name": "f", "repository": "acme/d"},
        ])
        self.assertEqual(self.refused(), "projects.py: the repository layout has 12 problems: " + "; ".join([
            "entry 1: is not an object",
            "entry 2: has no name",
            "--: the name gives no valid project slug",
            'My App: "My App" is not a valid repository name',
            'b: repository "b" is not owner/name',
            'c: owner "a/b" is not a GitHub user or organisation name',
            "d: features is not a list",
            "d: needs is not a list",
            'e: features holds "../spec.md", which is not a path below docs/specs',
            "e: docs/specs/features/link.md is not there",
            'e: needs has an item without "from"',
            'f: the repository acme/d is the repository of "d" too',
        ]) + "\n")

    def test_odd_values_give_the_message_and_no_traceback(self):
        self.write_layout([{"name": "tool", "owner": "acme", "features": ["features/\ud800.md"],
                            "repository": "https://me:secret@github.com/acme/tool\u001b"}])
        self.assertEqual(self.refused(), "projects.py: the repository layout has 2 problems: "
                                         'tool: repository "https://***@github.com/acme/tool " is not owner/name; '
                                         'tool: features holds "features/\\ud800.md", which is not a path '
                                         "below docs/specs\n")
        (self.folder / "docs" / "specs" / "repositories.json").write_text("[" * 200000)
        self.commit()
        self.assertTrue(self.refused().startswith("projects.py: the repository layout has 1 problem: "
                                                  "docs/specs/repositories.json is not valid JSON: "))

    def test_a_file_that_cannot_be_read(self):
        layout = self.folder / "docs" / "specs" / "repositories.json"
        for text, problem in (('{"repositories": []}', "docs/specs/repositories.json names no repository"),
                              ('{}', "docs/specs/repositories.json names no repository"),
                              ("{", "docs/specs/repositories.json is not valid JSON: Expecting property name "
                                    "enclosed in double quotes: line 1 column 2 (char 1)")):
            layout.write_text(text)
            self.commit()
            self.assertEqual(self.refused(), f"projects.py: the repository layout has 1 problem: {problem}\n")
        layout.unlink()
        self.commit()
        self.assertEqual(self.refused(), "projects.py: the repository layout has 1 problem: "
                                         "docs/specs/repositories.json is not there\n")

    def test_a_bare_list_is_read_and_the_two_forms_agree_without_case(self):
        layout = self.folder / "docs" / "specs" / "repositories.json"
        layout.write_text(json.dumps([{"name": "Tool", "owner": "Acme", "repository": "acme/tool",
                                       "features": list(FEATURES)}]))
        self.commit()
        self.assertEqual([r["repository"] for r in self.ok(*self.ARGS)["repositories"]], ["acme/tool"])

    def test_an_entry_without_owner_takes_the_owner_of_a_new_repository(self):
        self.write_layout([{"name": "tool"}])
        self.assertEqual(self.ok(*self.ARGS)["repositories"][0]["repository"], "acme/tool")
        self.edit_registry(lambda data: data["clients"][0].update(githubOwner=None))
        (self.registry.parent / "settings.json").write_text(json.dumps(
            {"dataDir": str(self.tmp / "data"), "github": {"owner": "from-settings"}}))
        self.assertEqual(self.ok(*self.ARGS)["repositories"][0]["repository"], "from-settings/tool")
        (self.registry.parent / "settings.json").write_text(json.dumps({"dataDir": str(self.tmp / "data")}))
        out = self.ok(*self.ARGS, env={"FAKE_GH_ORGS": "first-org"})
        self.assertEqual(out["repositories"][0]["repository"], "first-org/tool")


class Clients(HandOffBase):
    def client_of(self, owner, *clients):
        """The client that the dry run gives one entry of `owner`, with these clients beside `acme`."""
        self.edit_registry(lambda data: data.update(clients=[data["clients"][0]] + [
            {"slug": slug, "name": slug, "githubOwner": github, "discordCategory": None, "dataDir": None}
            for slug, github in clients]))
        self.write_layout([{"name": "tool", "owner": owner}])
        return self.ok(*self.ARGS)["clients"]

    def test_the_client_of_the_idea_comes_first(self):
        self.assertEqual(self.client_of("ACME", ("other", "acme")),
                         [{"slug": "acme", "githubOwner": "acme", "new": False}])

    def test_then_the_one_client_with_the_owner(self):
        self.assertEqual(self.client_of("Widgets", ("widgets", None), ("big-co", "widgets")),
                         [{"slug": "big-co", "githubOwner": "widgets", "new": False}])

    def test_then_the_client_with_the_slug_of_the_owner(self):
        self.assertEqual(self.client_of("Widgets", ("widgets", None)),
                         [{"slug": "widgets", "githubOwner": None, "new": False}])

    def test_else_a_new_client_that_the_dry_run_does_not_make(self):
        self.assertEqual(self.client_of("Widgets"), [{"slug": "widgets", "githubOwner": "Widgets", "new": True}])
        self.assertEqual([c["slug"] for c in json.loads(self.registry.read_text())["clients"]], ["acme"])

    def test_two_clients_with_the_owner(self):
        self.edit_registry(lambda data: data["clients"].extend(
            {"slug": slug, "name": slug, "githubOwner": "widgets"} for slug in ("one", "two")))
        self.write_layout([{"name": "inventory-web", "owner": "widgets"}])
        self.assertEqual(self.refused(), "projects.py: inventory-web: the clients one and two both name the GitHub "
                                         "owner widgets; set one of them\n")
        self.assertEqual(self.gh_calls(), [])


class States(HandOffBase):
    def states(self, *args):
        return [(r["name"], r["state"], r["reason"]) for r in self.ok(*self.ARGS, *args)["repositories"]]

    def one(self, **repository):
        self.github(acme__tool=repository)
        return self.states()[0][1]

    def test_what_is_empty(self):
        self.write_layout([{"name": "tool", "owner": "acme"}])
        self.assertEqual(self.one(commits=0), "empty")
        self.assertEqual(self.one(commits=1, files=["README.md"]), "empty")
        self.assertEqual(self.one(commits=2, files=["README.md"]), "refused")
        self.assertEqual(self.one(commits=1, files=["main.py"]), "refused")
        self.assertEqual(self.one(commits=1, files=["README.md", "LICENSE"]), "refused")
        self.assertEqual(self.one(commits=1, branches=2, files=["README.md"]), "refused")

    def test_only_the_first_commit_of_github_is_empty(self):
        self.write_layout([{"name": "tool", "owner": "acme"}])
        refused = [("tool", "refused", "acme/tool exists and has commits; it is not a project of this idea")]
        readme = {"commits": 1, "files": ["README.md"]}
        for commit, expected in (
                ({}, [("tool", "empty", None)]),
                ({"message": "Initial commit\n\nWith a README."}, [("tool", "empty", None)]),
                ({"login": "octo"}, refused),
                ({"message": "Create README.md"}, refused),
                ({"login": None}, refused)):
            with self.subTest(commit=commit):
                self.github(acme__tool=dict(readme, **commit))
                self.assertEqual(self.states(), expected)

    def test_the_four_states(self):
        self.edit_registry(lambda data: data["ideas"][0].update(projects=["inventory-web"]))
        mine = self.project("inventory-web", "Acme/inventory-web")
        self.github(acme__inventory_api={"commits": 5}, acme__inventory_web={"commits": 5})
        out = self.ok(*self.ARGS)["repositories"]
        self.assertEqual([(r["state"], r["reason"]) for r in out], [
            ("refused", "acme/inventory-api exists and has commits; it is not a project of this idea"),
            ("project", None), ("create", None)])
        self.assertEqual(out[1]["path"], mine["path"])
        self.github(acme_labs__stock_scanner={"commits": 0})
        self.assertEqual(self.states()[2], ("Stock Scanner", "empty", None))

    def test_a_project_that_names_the_idea_counts(self):
        self.project("api", "acme/inventory-api", idea="inventory")
        self.github(acme__inventory_api={"commits": 5})
        self.assertEqual(self.states()[0], ("inventory-api", "project", None))

    def test_the_slug_and_the_path_of_another_project(self):
        self.project("inventory-api", "acme/something")
        self.project("other", "acme/other-repo", path=str(self.tmp / "data" / "acme" / "inventory-web"))
        self.assertEqual(self.states()[:2], [
            ("inventory-api", "refused", "the slug 'inventory-api' belongs to another project"),
            ("inventory-web", "refused",
             f"the path {self.tmp / 'data' / 'acme' / 'inventory-web'} belongs to the project 'other'")])

    def test_a_gh_failure_is_an_error(self):
        self.assertEqual(self.refused(env={"FAKE_GH_FAIL": "1"}),
                         "projects.py: cannot read the repository acme/inventory-api: gh failed: gh: boom\n")
        self.github(acme__inventory_api={"commits": 3})
        self.assertEqual(self.refused(env={"FAKE_GH_FAIL_ON": "api repos/"}),
                         "projects.py: cannot read the repository acme/inventory-api: gh failed: "
                         "gh: boom on api repos/\n")

    def test_a_repository_with_only_the_seed_of_this_idea_is_empty(self):
        self.write_layout([{"name": "tool", "owner": "acme"}])
        for message, state in (("spec: seed from inventory at 0123abc", "empty"),
                               ("spec: seed from inventory at 0123abc\n\nMore.", "empty"),
                               ("spec: seed from inventory-2 at 0123abc", "refused"),
                               ("spec: seed from inventory at 0123abcd", "refused")):
            with self.subTest(message=message):
                self.assertEqual(self.one(commits=2, message=message, login="octo"), state)

    def test_a_repository_that_more_people_can_read_than_the_layout_says(self):
        for wanted, found, state, reason in (
                ("private", "PUBLIC", "refused", "acme/tool is public, but the layout says private"),
                ("mirrored", "INTERNAL", "refused", "acme/tool is internal, but the layout says private"),
                ("internal", "PUBLIC", "refused", "acme/tool is public, but the layout says internal"),
                ("internal", "PRIVATE", "empty", None), ("public", "PUBLIC", "empty", None)):
            with self.subTest(wanted=wanted, found=found):
                self.write_layout([{"name": "tool", "owner": "acme", "visibility": wanted}])
                self.github(acme__tool={"commits": 0, "visibility": found})
                self.assertEqual(self.states(), [("tool", state, reason)])

    def test_the_repository_of_another_project(self):
        self.project("api", "Acme/inventory-api")
        self.assertEqual(self.states()[0], ("inventory-api", "refused",
                                            "acme/inventory-api is the repository of the project 'api'"))


# ---- the writes (contract 12.32) --------------------------------------------------------------

NAMES = ["inventory-api", "inventory-web", "Stock Scanner"]
SLUGS = ["inventory-api", "inventory-web", "stock-scanner"]
REPOSITORIES = ["acme/inventory-api", "acme/inventory-web", "acme-labs/stock-scanner"]
RENDER = ROOT / "skills" / "project-planner" / "scripts" / "render-spec.py"
PLAN_STATE = RENDER.with_name("plan-state.py")
PLUGIN_API = ROOT / "plugins" / "issue-flow-projects" / "dashboard" / "plugin_api.py"
MAIN_SPEC = """---
name: Inventory
status: approved
features:
  - id: foundation
    file: features/00-foundation.md
---

# Inventory

## Overview

The whole plan.

## Terms

| Term | Meaning |
|---|---|
| stock | What is on the shelf. |

```
## not a heading
```

## Goals

Count the stock.
"""


class WriteBase(HandOffBase):
    """GitHub is <tmp>/github/<owner>/<name>.git, and `git` finds a github.com URL there."""

    CHANNELS = ("idea", "hand-off", "--slug", "inventory")
    # The default makes a channel for each project (contract 12.168). NewChannels tests it.
    RUN = (*CHANNELS, "--no-discord")

    def setUp(self):
        super().setUp()
        specs = self.folder / "docs" / "specs"
        (specs / "spec.md").write_text(MAIN_SPEC)
        (specs / FEATURES[0]).write_text("---\nid: foundation\nstatus: planned\n---\n\n## Purpose\n\nThe start.\n")
        (specs / FEATURES[1]).write_text("---\nid: stock\n---\n\n## Purpose\n\nThe stock.\n")
        (specs / FEATURES[2]).write_text("## Purpose\n\nThe screens.\n")
        (specs / "pages").mkdir()
        (specs / "pages" / "costs.md").write_text("# Costs\n")
        (specs / "mockups").mkdir()
        (specs / "mockups" / "list.html").write_text("<p>x</p>\n")
        self.commit()
        self.github_root = self.tmp / "github"
        self.github_root.mkdir()
        git = self.tmp / "git"
        # These two calls show a URL after `insteadOf`, so they must not have it.
        git.write_text('#!/bin/sh\ncase " $* " in *" remote get-url "*|*" ls-remote --get-url "*) exec git "$@";; esac\n'
                       f'exec git -c "url.{self.github_root}/.insteadOf=https://github.com/" "$@"\n')
        git.chmod(0o755)
        self.env.update(FAKE_GH_ROOT=str(self.github_root), ISSUE_FLOW_GIT_BIN=str(git))

    def head(self):
        return self.git("rev-parse", "HEAD", cwd=self.folder).strip()

    def bare(self, repository):
        return self.github_root / f"{repository}.git"

    def show(self, repository, path, ref="HEAD"):
        return self.git("show", f"{ref}:{path}", cwd=self.bare(repository))

    def files(self, repository, ref="HEAD"):
        return self.git("ls-tree", "-r", "--name-only", ref, cwd=self.bare(repository)).splitlines()

    def messages(self, repository, ref="HEAD"):
        return self.git("log", "--format=%s", ref, cwd=self.bare(repository)).splitlines()

    def clone(self, number):
        return self.tmp / "data" / REPOSITORIES[number].split("/")[0] / SLUGS[number]

    def idea(self):
        return json.loads(self.registry.read_text())["ideas"][0]

    def output(self, **more):
        # `handedOver` names each project that was made or sent in the run, in the order of the layout.
        done, machine = [*more.get("done", ()), *more.get("moved", ())], more.get("machine", "local")
        over = [name for name in NAMES if name in done] + [name for name in more.get("done", ()) if name not in NAMES]
        return {"slug": "inventory", "commit": self.head(), "status": "handed-off", "done": [], "updated": [],
                "skipped": [], "failed": None, "projects": SLUGS, "warnings": [],
                "handedOver": [self.handed(name, machine) for name in over], **more}

    @staticmethod
    def handed(name, machine="local", channel=None, state="has no channel"):
        """One item of `handedOver` (contract 12.168). The plan of a seeded project is not finished."""
        slug = name.lower().replace(" ", "-")
        return {"slug": slug, "machine": machine, "board": f"if-{slug}", "channel": channel,
                "pm": {"state": state, "step": "Go on with the plan."}}

    def fails_after(self, name, reason, count, *args, total=3, **more):
        """A run that stops at `name`: exit 1, the output on stdout and the exact line on stderr."""
        r = self.cli(*(args or self.RUN))
        self.assertEqual(r.returncode, 1, r.stdout)
        self.assertEqual(r.stderr, f"projects.py: {name}: {reason}; {count} of {total} repositories are done; "
                                   "run the same command again to continue\n")
        self.assertEqual(json.loads(r.stdout), self.output(failed={"name": name, "reason": reason}, **more))

    def tree(self, repository):
        """The blobs of the newest commit, and the state of the plan without the time of its run."""
        blobs = self.git("ls-tree", "-r", "HEAD", cwd=self.bare(repository)).splitlines()
        state = json.loads(self.show(repository, "docs/specs/planning.json"))
        del state["updatedAt"]
        return [line for line in blobs if not line.endswith("\tdocs/specs/planning.json")], state

    def reached(self):
        """What a hand-off leaves, without times and commit ids."""
        data = json.loads(self.registry.read_text())
        for project in data["projects"]:
            project.pop("addedAt")
        boards = json.loads(self.state.read_text())
        boards.pop("fail", None)
        return {"registry": data, "hermes": boards,
                "github": {r: (self.messages(r), self.tree(r)) for r in REPOSITORIES},
                "clones": {str(self.clone(n)): (self.git("status", "--porcelain", "--branch", cwd=self.clone(n)),
                                                self.git("worktree", "list", cwd=self.clone(n)).count("\n"),
                                                self.git("branch", "--format=%(refname)", cwd=self.clone(n)))
                           for n in range(3)}}


class HandOff(WriteBase):
    def test_each_entry_becomes_a_project(self):
        self.assertEqual(self.ok(*self.RUN), self.output(done=NAMES))
        data = json.loads(self.registry.read_text())
        self.assertEqual([{k: v for k, v in p.items() if k != "addedAt"} for p in data["projects"]], [
            {"slug": slug, "client": repository.split("/")[0], "path": str(self.clone(n)), "board": f"if-{slug}",
             "forge": {"type": "github", "owner": repository.split("/")[0], "repo": repository.split("/")[1]},
             "discordChannel": None, "notifyTarget": None, "owner": "local", "idea": "inventory", "component": name,
             "hermesProject": "p_fake"}
            for n, (name, slug, repository) in enumerate(zip(NAMES, SLUGS, REPOSITORIES))])
        self.assertEqual(data["clients"][1:], [{"slug": "acme-labs", "name": "acme-labs", "githubOwner": "acme-labs",
                                                "discordCategory": None, "dataDir": None}])
        sha = self.head()
        self.assertEqual(self.idea(), {
            "slug": "inventory", "client": "acme", "name": "Inventory", "path": str(self.folder),
            "status": "handed-off", "projects": SLUGS, "approvedCommit": sha, "handedOffCommit": sha,
            "copies": dict.fromkeys(NAMES, sha)})
        self.assertEqual([c for c in self.gh_calls() if c[:2] == ["repo", "create"]], [
            ["repo", "create", repository, f"--{visibility}", "--add-readme"]
            for repository, visibility in zip(REPOSITORIES, ("private", "private", "private"))])

    def test_the_seed_commit(self):
        self.ok(*self.RUN)
        sha = self.head()
        copy = [f"docs/specs/program/{name}" for name in
                ("README.md", *FEATURES, "pages/costs.md", "repositories.json", "spec.md")]
        for repository, features in zip(REPOSITORIES, (FEATURES[:2], (FEATURES[0], FEATURES[2]), ())):
            with self.subTest(repository=repository):
                self.assertEqual(self.messages(repository), [f"spec: seed from inventory at {sha[:7]}", "Initial commit"])
                self.assertEqual(self.files(repository), ["README.md", *(f"docs/specs/{f}" for f in features),
                                                          "docs/specs/planning.json", *copy, "docs/specs/spec.md"])
                self.assertEqual(self.show(repository, "docs/specs/program/README.md"),
                                 f'This is a read-only copy of the plan "Inventory" at commit {sha}. Do not change it '
                                 'here. The plan is changed with "idea amend" on the machine that holds the idea.\n')
                for name in (*FEATURES, "pages/costs.md", "repositories.json", "spec.md"):
                    self.assertEqual(self.show(repository, f"docs/specs/program/{name}"),
                                     (self.folder / "docs" / "specs" / name).read_text())
        self.assertEqual(self.show(REPOSITORIES[0], f"docs/specs/{FEATURES[0]}"),
                         "---\nid: foundation\nstatus: planned\n---\n\nShared with: inventory-web. This repository "
                         "builds only its own part.\n\n## Purpose\n\nThe start.\n")
        self.assertEqual(self.show(REPOSITORIES[0], f"docs/specs/{FEATURES[1]}"),
                         (self.folder / "docs" / "specs" / FEATURES[1]).read_text())
        for n in range(3):
            self.assertEqual(self.git("status", "--porcelain", "--branch", cwd=self.clone(n)), "## main...origin/main\n")
            self.assertEqual(self.git("rev-parse", "HEAD", cwd=self.clone(n)),
                             self.git("rev-parse", "HEAD", cwd=self.bare(REPOSITORIES[n])))

    def test_the_state_of_the_plan_of_each_seed(self):
        """Contract 12.52: the real plan-state.py reads the seed, and a new session knows the next step."""
        self.ok(*self.RUN)
        for n, slug in enumerate(SLUGS):
            with self.subTest(slug=slug):
                def plan_state(command):
                    r = subprocess.run([sys.executable, "-B", str(PLAN_STATE), command, "--path", str(self.clone(n))],
                                       capture_output=True, text=True, env=self.env)
                    self.assertEqual((r.returncode, r.stderr), (0, ""))
                    return json.loads(r.stdout)

                state = plan_state("show")
                self.assertEqual(state, json.loads(self.show(REPOSITORIES[n], "docs/specs/planning.json")))
                at = state["updatedAt"]
                self.assertEqual(state, {
                    "version": 1, "skill": "project-planner", "stage": "survey", "waitingFor": None, "questions": [],
                    "specCommit": None, "updatedAt": at,
                    "next": "Read docs/specs/program/, then finish the spec of this repository."})
                self.assertEqual(plan_state("resume"), {"text": (
                    "The plan is at the stage survey. The skill project-planner looks at the repository before it asks "
                    "the operator.\nThe plan waits for nothing.\nOpen questions: 0.\nAnswers so far: 0.\n"
                    "Next step: Read docs/specs/program/, then finish the spec of this repository.\n"
                    f"This state was written at {at}.\nThe spec changed after this state was written.")})
                self.assertEqual(self.ok("show", "--slug", slug)["project"]["state"]["planning"], {
                    "skill": "project-planner", "stage": "survey", "waitingFor": None, "openQuestions": 0})

    def test_the_seeded_spec(self):
        self.ok(*self.RUN)
        sha, today = self.head(), datetime.datetime.now(datetime.timezone.utc).strftime("%Y-%m-%d")
        self.assertEqual(self.show(REPOSITORIES[0], "docs/specs/spec.md"), f"""---
name: inventory-api
slug: inventory-api
repo: acme/inventory-api
status: draft
spec_version: 2
created: {today}
approved: null
html_generated: null
branch_model: dev-and-live
visibility: private
parent: {{idea: inventory, commit: {sha}}}
features:
  - id: foundation
    file: features/00-foundation.md
  - id: stock
    file: features/01-stock.md
---

# inventory-api

## Overview

Keeps the stock.

This repository is one part of the plan "Inventory". The main plan is in [program/spec.md](program/spec.md).
That copy is read-only.

## Terms

| Term | Meaning |
|---|---|
| stock | What is on the shelf. |

```
## not a heading
```

## Architecture & stack

Python 3.14

- PostgreSQL

## Needs from other repositories

- `inventory-web` (acme/inventory-web): the screens

## Needed by other repositories

- `inventory-web` (acme/inventory-web): the stock API
- `Stock Scanner` (acme-labs/stock-scanner): the stock API

## Changelog

- {today}: Seeded from the plan "Inventory" at commit {sha[:7]}.
""")
        web = self.show(REPOSITORIES[1], "docs/specs/spec.md")
        self.assertIn("\nvisibility: mirrored\n", web)
        self.assertIn("\n  - id: 02-screens\n    file: features/02-screens.md\n", web)
        scanner = self.show(REPOSITORIES[2], "docs/specs/spec.md")
        self.assertIn("\nfeatures: []\n---\n\n# Stock Scanner\n", scanner)
        self.assertIn("\nThe main plan names no purpose for this repository.\n", scanner)
        self.assertIn("\nThe main plan names no stack for this repository.\n", scanner)
        self.assertIn("\n## Needed by other repositories\n\nNone.\n", scanner)

    def test_the_real_render_script_renders_each_seeded_spec(self):
        self.ok(*self.RUN)
        for n, features in enumerate((2, 2, 0)):
            specs = self.clone(n) / "docs" / "specs"
            shutil.copy(RENDER, specs)
            r = subprocess.run([sys.executable, str(specs / "render-spec.py")], capture_output=True, text=True,
                               env=self.env)
            self.assertEqual((r.returncode, r.stderr), (0, ""))
            self.assertIn(f"{features} feature page", r.stdout)
            self.assertIn("Needed by other repositories", (specs / "spec.html").read_text())

    def test_a_repository_without_a_commit(self):
        self.bare("acme/inventory-web").parent.mkdir()
        self.git("init", "-q", "--bare", "-b", "main", str(self.bare("acme/inventory-web")))
        self.assertEqual(self.ok(*self.RUN), self.output(done=NAMES))
        self.assertEqual(self.messages("acme/inventory-web"), [f"spec: seed from inventory at {self.head()[:7]}"])
        self.assertEqual(self.git("status", "--porcelain", "--branch", cwd=self.clone(1)), "## main...origin/main\n")

    def test_a_refused_entry_stops_the_command_before_any_write(self):
        web = self.bare("acme/inventory-web")
        self.git("clone", "-q", "--bare", str(self.folder), str(web))
        before = self.snapshot()
        self.assertEqual(self.refused(*self.RUN), "projects.py: inventory-web: acme/inventory-web exists and has "
                                                  "commits; it is not a project of this idea\n")
        self.assertEqual(self.snapshot(), before)
        self.assertEqual(self.calls(), [])
        self.assertEqual(self.ok(*self.RUN, "--only", "inventory-api,Stock Scanner"),
                         self.output(status="approved", done=[NAMES[0], NAMES[2]], projects=[SLUGS[0], SLUGS[2]]))
        self.assertNotIn("handedOffCommit", self.idea())

    def test_the_last_entry_with_only_ends_the_hand_off(self):
        self.ok(*self.RUN, "--only", "inventory-api,Stock Scanner")
        self.assertEqual(self.ok(*self.RUN, "--only", "inventory-web"),
                         self.output(done=["inventory-web"], projects=[SLUGS[0], SLUGS[2], SLUGS[1]]))
        self.assertEqual(self.idea()["handedOffCommit"], self.head())

    def test_a_second_run_writes_nothing(self):
        self.ok(*self.RUN)
        before = self.snapshot()
        self.assertEqual(self.ok(*self.RUN), self.output(skipped=NAMES))
        after = self.snapshot()
        self.assertEqual({k for k in before.keys() | after.keys() if before.get(k) != after.get(k)}, set())

    def test_a_layout_that_gives_no_seed_is_refused_before_any_write(self):
        (self.folder / "docs" / "specs" / "01-stock.md").write_text("x\n")
        cases = (({"features": ["01-stock.md", FEATURES[1]]}, "two feature files get the path docs/specs/" + FEATURES[1]),
                 ({"purpose": "x\ud800"}, "a text of the entry is not valid Unicode"),
                 ({"stack": "\ud800"}, "a text of the entry is not valid Unicode"))
        for change, problem in cases:
            with self.subTest(problem=problem):
                entries = layout_entries()
                entries[2].update(change)
                self.write_layout(entries)
                before = self.snapshot()
                self.assertEqual(self.refused(*self.RUN), "projects.py: the repository layout has 1 problem: "
                                                          f"Stock Scanner: {problem}\n")
                self.assertEqual(self.snapshot(), before)

    def test_a_plan_that_changes_during_the_check(self):
        git = Path(self.env["ISSUE_FLOW_GIT_BIN"])
        # `status` comes after the first read of the newest commit, so a commit there is one during the check.
        git.write_text(git.read_text().replace("esac\n", 'esac\ncase " $* " in *" status "*) git -C '
                                               f'"{self.folder}" commit -q --allow-empty -m new;; esac\n', 1))
        self.assertEqual(self.refused(*self.RUN),
                         "projects.py: the plan changed while it was read; run the same command again\n")
        self.assertEqual(self.gh_calls(), [])

    def test_one_hand_off_at_a_time(self):
        fd = os.open(self.folder, os.O_RDONLY)
        self.addCleanup(os.close, fd)
        fcntl.flock(fd, fcntl.LOCK_EX)
        self.assertEqual(self.refused(*self.RUN), "projects.py: a hand-off of idea 'inventory' runs already\n")
        self.assertEqual(self.gh_calls(), [])

    def test_discord_create_needs_the_token_before_any_write(self):
        before = self.snapshot()
        self.assertEqual(self.refused(*self.CHANNELS, "--discord-create"),
                         "projects.py: no Discord bot token: DISCORD_BOT_TOKEN is not in the environment of this "
                         "process and not in the .env file of the Hermes home\n")
        self.assertEqual(self.snapshot(), before)

    def test_discord_create_makes_a_channel_for_each_project(self):
        discord = projects_tests.FakeDiscord()
        self.addCleanup(discord.stop)
        self.env.update(DISCORD_BOT_TOKEN=projects_tests.TOKEN, ISSUE_FLOW_DISCORD_API=discord.url)
        self.refuse_routes()
        out = self.ok(*self.CHANNELS, "--discord-create")
        self.assertEqual(out["done"], NAMES)
        self.assertEqual(out["warnings"], [f"{name}: {projects_tests.NOT_TAKEN}" for name in NAMES])
        self.assertEqual(len({p["discordChannel"] for p in self.entries()} - {None}), 3)


class NewChannels(WriteBase):
    """Contract 12.168: a hand-off makes a channel for each new project, and says who has the project."""

    ONE = (*WriteBase.CHANNELS, "--only", "inventory-api")
    CATEGORY, MADE = "500000000000000001", "500000000000000002"      # the ids that the fake gives, in this order
    GUILD = projects_tests.GUILD
    ROUTE = f"inventory-api: {projects_tests.NOT_TAKEN}"
    RESTART = "waits for a restart of the gateway"
    MISSING = ("inventory-api: inventory-api has no Discord channel: {}. Add one later: projects.py set "
               "--slug inventory-api --discord-channel <channel id>")
    MISSING_THERE = ("inventory-api: inventory-api has no Discord channel: {}. Add one later on machine 'thebeast': "
                     "projects.py set --slug inventory-api --discord-channel <channel id>")
    FIRST = ("**This project starts here.** I am the PM of inventory-api. Its questions and its build updates come into this "
             "channel, and into no other one.\nTo start, write here: `Go on with the plan.`\n"
             "I answer after the next restart of the gateway of this machine.")
    TOPIC = "inventory-api (Acme): the PM of this project answers here. Name the bot and write your question to start a thread."

    def setUp(self):
        super().setUp()
        self.maxDiff = None
        self.refuse_routes()
        self.discord = projects_tests.FakeDiscord()
        self.addCleanup(self.discord.stop)
        self.env.update(DISCORD_BOT_TOKEN=projects_tests.TOKEN, ISSUE_FLOW_DISCORD_API=self.discord.url)
        self.ok("settings", "set", "--key", "machineName", "--value", "box")

    def one(self, warnings=(), channel=None, state="has no channel", **more):
        """The whole output of a hand-off of the first entry alone."""
        return self.output(**{"status": "approved", "done": NAMES[:1], "projects": SLUGS[:1], "warnings": list(warnings),
                              "handedOver": [self.handed(NAMES[0], channel=channel, state=state)], **more})

    def guide(self):
        return projects_tests.guide_message("thread", "inventory-api", "https://github.com/acme/inventory-api/issues",
                                            head="inventory-api (Acme)", folder=self.entries()[0]["path"])

    def message_calls(self, channel, guide):
        at, quiet = f"/channels/{channel}", {"allowed_mentions": {"parse": []}}
        return [("GET", at, None), ("PATCH", at, {"topic": self.TOPIC}),
                ("POST", f"{at}/messages", {"content": self.guide(), **quiet}),
                ("PUT", f"{at}/messages/pins/{guide}", None), ("GET", at, None),
                ("POST", f"{at}/messages", {"content": self.FIRST, **quiet})]

    FIND = [("GET", "/users/@me/guilds", None), ("GET", f"/guilds/{GUILD}/channels", None)]
    MAKE = [("POST", f"/guilds/{GUILD}/channels", {"name": "Acme", "type": 4}),
            ("POST", f"/guilds/{GUILD}/channels", {"name": "inventory-api", "type": 0, "parent_id": CATEGORY})]

    def first_messages(self):
        return [m["channel"] for m in self.discord.messages.values() if m["content"] == self.FIRST]

    def test_a_bot_that_may_make_channels(self):
        self.assertEqual(self.ok(*self.ONE), self.one([self.ROUTE], self.MADE, self.RESTART))
        self.assertEqual(projects_tests.timeless(self.discord.calls()),
                         [*self.FIND, *self.MAKE, *self.message_calls(self.MADE, "500000000000000003")])
        entry = self.entries()[0]
        self.assertEqual((entry["discordChannel"], entry["notifyTarget"], entry["discordFirst"], entry["discordGuide"]),
                         (self.MADE, f"discord:{self.MADE}", "500000000000000004",
                          {"message": "500000000000000003", "topic": self.TOPIC,
                           "hash": projects_tests.guide_mark(self.guide())}))

    def test_no_bot_token(self):
        self.env.pop("DISCORD_BOT_TOKEN")
        self.assertEqual(self.ok(*self.ONE), self.one([self.MISSING.format(projects_tests.NO_TOKEN)]))
        self.assertEqual(([p["slug"] for p in self.entries()], self.discord.calls()), (SLUGS[:1], []))

    NO_RIGHT = "the bot lacks the Manage Channels permission in this server"

    def refuse_channels(self):
        self.discord.script[("POST", f"/guilds/{self.GUILD}/channels")] = [(403, {"message": "no"}, {})]

    def test_a_bot_without_the_right(self):
        self.refuse_channels()
        self.assertEqual(self.ok(*self.ONE), self.one([self.MISSING.format(self.NO_RIGHT)]))
        self.assertEqual(self.discord.calls(), [*self.FIND, self.MAKE[0]])
        self.assertIsNone(self.entries()[0]["discordChannel"])

    def test_discord_create_with_a_missing_right_still_stops(self):
        self.refuse_channels()
        self.fails_after(NAMES[0], self.NO_RIGHT, 0, *self.ONE, "--discord-create", total=1, status="approved", projects=[])
        self.assertEqual(self.entries(), [])

    def test_a_channel_of_this_name_that_is_there_already(self):
        category, channel = projects_tests.CAT_A, projects_tests.CH_1
        self.discord.channels[self.GUILD] = [{"id": category, "name": "Acme", "type": 4},
                                             {"id": channel, "name": "inventory-api", "type": 0, "parent_id": category}]
        self.assertEqual(self.ok(*self.ONE), self.one([self.ROUTE], channel, self.RESTART))
        self.assertEqual(projects_tests.timeless(self.discord.calls()),
                         [*self.FIND, ("GET", f"/channels/{channel}", None),
                          *self.message_calls(channel, "500000000000000001")])

    def seed_found_channel(self, topic=None):
        category, channel = projects_tests.CAT_A, projects_tests.CH_1
        self.discord.channels[self.GUILD] = [{"id": category, "name": "Acme", "type": 4},
                                             {"id": channel, "name": "inventory-api", "type": 0, "parent_id": category}]
        if topic:
            self.discord.topics[channel] = topic
        return channel

    def test_a_found_channel_of_another_project_is_not_bound(self):
        channel = self.seed_found_channel("gadgets (globex): the PM of this project answers here.")
        reason = "the channel inventory-api says that it belongs to another project"
        self.assertEqual(self.ok(*self.ONE), self.one([self.MISSING.format(reason)]))
        self.assertEqual(self.discord.calls(), [*self.FIND, ("GET", f"/channels/{channel}", None)])
        entry = self.entries()[0]
        self.assertEqual((entry["slug"], entry["discordChannel"], entry["notifyTarget"]), ("inventory-api", None, None))
        self.assertEqual(self.config_text(), "")
        self.assertFalse((self.home / "fake-config.json").exists())     # no route and no free response

    def test_a_found_channel_with_a_topic_of_this_project_or_of_a_person_is_bound(self):
        for topic in (self.TOPIC, "Our own words"):
            with self.subTest(topic=topic):
                self.setUp()
                channel = self.seed_found_channel(topic)
                out = self.ok(*self.ONE)
                self.assertEqual((out["handedOver"][0]["channel"], self.entries()[0]["discordChannel"]),
                                 (channel, channel))

    def test_no_discord(self):
        self.assertEqual(self.ok(*self.ONE, "--no-discord"), self.one())
        self.assertEqual(self.discord.calls(), [])

    def test_no_discord_with_discord_create_is_refused_before_anything_is_made(self):
        before = self.snapshot()
        self.assertEqual(self.refused(*self.CHANNELS, "--no-discord", "--discord-create"),
                         "projects.py: give --discord-create or --no-discord, not both\n")
        self.assertEqual((self.snapshot(), self.gh_calls(), self.discord.calls()), (before, [], []))

    def test_a_second_run_makes_no_second_channel_and_no_second_message(self):
        self.ok(*self.CHANNELS)
        self.discord.requests.clear()
        self.assertEqual(self.ok(*self.CHANNELS), self.output(skipped=NAMES))
        self.assertEqual(self.discord.calls(), [])

    def test_a_first_message_whose_id_was_not_stored_is_found_again(self):
        """The run ended between the post and the write of the entry."""
        self.ok(*self.ONE)
        data = json.loads(self.registry.read_text())
        first, data["projects"][0]["discordFirst"] = data["projects"][0]["discordFirst"], None
        self.registry.write_text(json.dumps(data))
        out = self.ok(*self.ONE)
        self.assertEqual(out["handedOver"], [self.handed(NAMES[0], channel=self.MADE, state=self.RESTART)])
        self.assertEqual((self.first_messages(), self.entries()[0]["discordFirst"]), ([self.MADE], first))

    def test_a_repeated_run_asks_the_gateway_again(self):
        """Contract 12.180: the entry has no message id, as after a run that stopped before the post."""
        for answer, state, line in ((projects_tests.REFUSED, self.RESTART, True),
                                    ({"applied": True, "routes": 1}, "waits for the first message", False)):
            with self.subTest(state=state):
                self.setUp()
                self.ok(*self.ONE)
                data = json.loads(self.registry.read_text())
                data["projects"][0]["discordFirst"] = None
                self.registry.write_text(json.dumps(data))
                self.discord.messages.clear()
                self.fake_state(useRoutes=answer)
                self.log.unlink()
                out = self.ok(*self.ONE)
                self.assertEqual(out["handedOver"], [self.handed(NAMES[0], channel=self.MADE, state=state)])
                self.assertEqual(self.calls().count(projects_tests.USE_ROUTES), 1)
                last = self.FIRST if line else self.FIRST.rsplit("\n", 1)[0]
                self.assertEqual([m["content"] for m in self.discord.messages.values()
                                  if m["content"].startswith("**This project starts here.**")], [last])

    def test_a_run_that_stopped_after_the_channel_was_made(self):
        """`hermes` ends the run before the route is written, and after the entry is written."""
        for at, found in (("config set gateway.profile_routes", {"done": NAMES[:1]}),
                          ("project show inventory-api", {"done": [], "skipped": NAMES[:1]})):
            with self.subTest(at=at):
                self.setUp()
                real, stop = self.env["ISSUE_FLOW_HERMES_BIN"], self.tmp / "stop"
                stop.write_text(f'#!/bin/sh\ncase "$*" in "{at}"*|"-p default {at}"*) kill -9 $PPID; exit 1;; esac\nexec "{real}" "$@"\n')
                stop.chmod(0o755)
                self.assertEqual(self.cli(*self.ONE, env={"ISSUE_FLOW_HERMES_BIN": str(stop)}).returncode, -9)
                self.assertEqual(self.discord.posts(), [body for _, _, body in self.MAKE])
                self.assertEqual(self.first_messages(), [])
                out = self.ok(*self.ONE)
                self.assertEqual(out, self.one([self.ROUTE] if found["done"] else [], self.MADE, self.RESTART, **found))
                self.ok(*self.ONE)
                self.assertEqual(len(self.discord.posts()), 2)
                self.assertEqual(self.first_messages(), [self.MADE])


class ReviewComments(WriteBase):
    """Contract 12.52: docs/specs/review-comments.md of an approved plan does not stop its hand-off."""

    FILE = "docs/specs/review-comments.md"
    ONE = 'the plan has 1 open review comment; a hand-off does not use it; send it to the team with "Change the spec"'
    TWO = ('the plan has 2 open review comments; a hand-off does not use them; send them to the team with '
           '"Change the spec"')

    def comment(self, text):
        return self.ok("spec", "comment", "--idea", "--slug", "inventory", "--page", "index", "--text", text)["comment"]

    def dry_run(self, *warnings):
        expected = DryRun.expected(self)
        expected["repositories"][1]["state"] = "create"
        expected["warnings"] = list(warnings)
        self.assertEqual(self.ok(*self.ARGS), expected)

    def test_open_comments_give_a_warning(self):
        first = self.comment("Explain the stock.")
        self.dry_run(self.ONE)
        self.comment("Explain the screens.")
        self.dry_run(self.TWO)
        self.assertEqual(self.ok(*self.RUN), self.output(done=NAMES, warnings=[self.TWO]))
        for repository in REPOSITORIES:
            self.assertEqual([f for f in self.files(repository) if "review-comments" in f], [])
        self.ok("spec", "comment-remove", "--idea", "--slug", "inventory", "--id", first["id"])
        self.assertEqual(self.ok(*self.RUN), self.output(skipped=NAMES, warnings=[self.ONE]))

    def test_a_comment_that_was_removed_gives_none(self):
        added = self.comment("Explain the stock.")
        self.ok("spec", "comment-remove", "--idea", "--slug", "inventory", "--id", added["id"])
        self.assertIn(self.FILE, self.git("status", "--porcelain", "-uall", cwd=self.folder))
        self.dry_run()
        self.assertEqual(self.ok(*self.RUN), self.output(done=NAMES))

    def test_a_committed_file_that_is_changed_or_deleted(self):
        path = self.folder / self.FILE
        path.write_text("# Review comments\n\n## [index]\nstatus: resolved\n\nDone.\n")
        self.commit()
        self.comment("Explain the stock.")
        self.dry_run(self.ONE)
        path.unlink()
        self.dry_run()
        self.git("checkout", "-q", "--", self.FILE, cwd=self.folder)
        self.assertEqual(self.ok(*self.RUN), self.output(done=NAMES))
        for repository in REPOSITORIES:
            self.assertEqual([f for f in self.files(repository) if "review-comments" in f], [])

    def test_a_file_that_cannot_be_read_does_not_stop_the_run(self):
        (self.folder / self.FILE).write_bytes(b"\xff")
        self.dry_run("the open review comments of the plan cannot be counted: review-comments.md is not UTF-8 text; "
                     "it is not rewritten")

    def test_another_uncommitted_file_is_still_refused(self):
        self.comment("Explain the stock.")
        for name in ("docs/specs/features/review-comments.md", "docs/specs/new.md", "review-comments.md"):
            path = self.folder / name
            path.write_text("x\n")
            for command in (self.ARGS, self.RUN):
                self.assertEqual(self.refused(*command),
                                 f"projects.py: the planning folder has uncommitted changes: {name}\n")
            path.unlink()
        self.assertEqual(self.gh_calls(), [])


class RouteOfAStoppedRun(WriteBase):
    """Contract 12.52: the route gives the warnings of the repositories that are done, with the real script."""

    def test_a_warning_of_the_first_and_a_failure_of_the_second(self):
        self.write_layout(layout_entries()[:2])
        self.refuse_routes()
        discord = projects_tests.FakeDiscord()
        self.addCleanup(discord.stop)
        env = dict(self.env, DISCORD_BOT_TOKEN=projects_tests.TOKEN, ISSUE_FLOW_DISCORD_API=discord.url,
                   ISSUE_FLOW_HERMES_HOME=str(self.home), ISSUE_FLOW_PROJECTS_SCRIPT=str(projects_tests.SCRIPT),
                   FAKE_GH_FAIL_ON="repo create acme/inventory-web")
        api = load("plugin_api_for_handoff", PLUGIN_API)
        with mock.patch.dict(os.environ, env, clear=True), mock.patch.object(api.TICKETS, "take", return_value=None):
            status, answer = api.dispatch("POST", "/ideas/inventory/hand-off", {"discordCreate": True})
        self.assertEqual((status, answer), (500, {"detail": (
            f"projects.py: inventory-web: {self.env['ISSUE_FLOW_GH_BIN']} repo create failed: gh: boom on repo create "
            "acme/inventory-web; 1 of 2 repositories are done; run the same command again to continue "
            f"Warnings of the part that is done: inventory-api: {projects_tests.NOT_TAKEN}")}))


class Failures(WriteBase):
    def check(self, pattern, repair, creations=1):
        """The run stops at the second entry. After `repair` the next run ends as a run without a failure.

        `creations`: how often the two runs ask GitHub for the second repository.
        """
        r = self.cli(*self.RUN)
        reason = json.loads(r.stdout)["failed"]["reason"]
        self.assertRegex(reason, rf"\A{pattern}\Z")
        self.assertEqual((r.returncode, r.stderr),
                         (1, f"projects.py: inventory-web: {reason}; 1 of 3 repositories are done; "
                             "run the same command again to continue\n"))
        self.assertEqual(json.loads(r.stdout), self.output(status="approved", done=NAMES[:1], projects=SLUGS[:1],
                                                           failed={"name": "inventory-web", "reason": reason}))
        self.assertEqual(self.idea()["status"], "approved")
        self.assertEqual([p["slug"] for p in self.entries()], SLUGS[:1])
        repair()
        self.assertEqual(self.ok(*self.RUN), self.output(done=NAMES[1:], skipped=NAMES[:1]))
        found = self.reached()
        self.assertEqual([p["slug"] for p in self.entries()], SLUGS)
        self.assertEqual([c[2] for c in self.gh_calls() if c[:2] == ["repo", "create"]],
                         [REPOSITORIES[0], *REPOSITORIES[1:2] * creations, REPOSITORIES[2]])
        # The same hand-off without a failure, in the same place.
        for path in (self.tmp / "data" / "acme" / SLUGS[0], self.tmp / "data" / "acme" / SLUGS[1],
                     self.tmp / "data" / "acme-labs", self.github_root):
            path.rename(self.tmp / f"first-{path.name}")
        self.github_root.mkdir()
        self.state.unlink()
        self.registry.write_text(self.first_registry)
        self.assertEqual(self.ok(*self.RUN), self.output(done=NAMES))
        self.assertEqual(found, self.reached())

    def setUp(self):
        super().setUp()
        self.first_registry = self.registry.read_text()

    def test_at_the_creation(self):
        self.env["FAKE_GH_FAIL_ON"] = "repo create acme/inventory-web"
        self.check(re.escape(f"{self.env['ISSUE_FLOW_GH_BIN']} repo create failed: "
                             "gh: boom on repo create acme/inventory-web"),
                   lambda: self.env.pop("FAKE_GH_FAIL_ON"), creations=2)

    def test_at_the_push(self):
        # The hook template of git reaches the bare repository that the fake `gh` makes.
        template = self.tmp / "template"
        (template / "hooks").mkdir(parents=True)
        hook = template / "hooks" / "pre-receive"
        hook.write_text('#!/bin/sh\ncase "$PWD" in */inventory-web.git) echo no >&2; exit 1;; esac\n')
        hook.chmod(0o755)
        self.env["GIT_TEMPLATE_DIR"] = str(template)

        def repair():
            self.assertEqual(self.messages("acme/inventory-web"), ["Initial commit"])
            self.env.pop("GIT_TEMPLATE_DIR")
            (self.bare("acme/inventory-web") / "hooks" / "pre-receive").unlink()

        self.check(r"git push failed: ! \[remote rejected\] [0-9a-f]{40} -> main \(pre-receive hook declined\)", repair)

    def test_at_the_registration(self):
        self.fake_state(fail=["boards create if-inventory-web"])
        self.check(re.escape(f"{self.env['ISSUE_FLOW_HERMES_BIN']} kanban boards failed: boom"),
                   lambda: self.fake_state(fail=[]))

    def test_a_newer_plan_after_a_failure_at_the_registration(self):
        self.fake_state(fail=["boards create if-inventory-web"])
        self.assertEqual(self.cli(*self.RUN).returncode, 1)
        old = self.head()
        self.fake_state(fail=[])
        self.commit()
        self.assertEqual(self.ok(*self.RUN), self.output(updated=NAMES[:1], done=NAMES[1:]))
        self.assertEqual(self.messages("acme/inventory-web"), [
            f"spec: seed from inventory at {self.head()[:7]}",
            f"spec: seed from inventory at {old[:7]}", "Initial commit"])

    def test_a_clone_with_work_of_its_own_is_refused_before_the_push(self):
        subprocess.run([self.env["ISSUE_FLOW_GH_BIN"], "repo", "create", "acme/inventory-api", "--private",
                        "--add-readme"], env=self.env, check=True, capture_output=True)
        clone = self.clone(0)
        self.git("clone", "-q", str(self.bare("acme/inventory-api")), str(clone))
        self.git("remote", "set-url", "origin", "https://github.com/acme/inventory-api.git", cwd=clone)
        reason = f"the clone at {clone} has work on main that is not on origin; move it away first"
        untracked = clone / "docs" / "specs" / "spec.md"
        untracked.parent.mkdir(parents=True)
        untracked.write_text("mine\n")
        self.fails_after("inventory-api", reason, 0, status="approved", projects=[])
        self.git("add", "-A", cwd=clone)
        self.git("commit", "-q", "-m", "mine", cwd=clone)
        self.fails_after("inventory-api", reason, 0, status="approved", projects=[])
        self.assertEqual(self.messages("acme/inventory-api"), ["Initial commit"])
        self.assertEqual(untracked.read_text(), "mine\n")
        self.git("reset", "-q", "--hard", "HEAD~1", cwd=clone)
        self.assertEqual(self.ok(*self.RUN), self.output(done=NAMES))

    def test_without_a_git_identity(self):
        config = self.tmp / "gitconfig"
        text = config.read_text()
        config.write_text(text.replace("[user]\n\tname = T\n\temail = t@example.com\n", ""))
        # The fake GitHub needs an identity for its own commit, so the repository is there before the run.
        env = {f"GIT_{who}_{what}": "t@example.com" for who in ("AUTHOR", "COMMITTER") for what in ("NAME", "EMAIL")}
        subprocess.run([self.env["ISSUE_FLOW_GH_BIN"], "repo", "create", "acme/inventory-api", "--private",
                        "--add-readme"], env={**self.env, **env}, check=True, capture_output=True)
        self.fails_after("inventory-api", f"the clone at {self.clone(0)} has no git identity; set user.name and "
                                          "user.email for git", 0, status="approved", projects=[])
        config.write_text(text)
        self.assertEqual(self.ok(*self.RUN), self.output(done=NAMES))


class NewCommitOfThePlan(WriteBase):
    def setUp(self):
        super().setUp()
        self.ok(*self.RUN)
        self.old = self.head()
        specs = self.folder / "docs" / "specs"
        (specs / "pages" / "costs.md").unlink()
        (specs / FEATURES[0]).write_text("---\nid: foundation\n---\n\n## Purpose\n\nAnother start.\n")
        self.commit()
        self.edit_registry(lambda data: data["ideas"][0].update(status="approved"))

    def own_spec(self, repository, ref="HEAD"):
        names = [f for f in self.files(repository, ref) if not f.startswith("docs/specs/program/")]
        return {name: self.show(repository, name, ref) for name in names}

    def test_the_copy_is_replaced_on_dev_or_on_the_default_branch(self):
        api = self.bare(REPOSITORIES[0])
        self.git("branch", "dev", cwd=api)
        clone = self.clone(1)               # another branch, with a change in the index and one outside it
        self.git("checkout", "-q", "-b", "work", cwd=clone)
        (clone / "docs" / "specs" / "spec.md").write_text("mine\n")
        (clone / "new.txt").write_text("mine\n")
        self.git("add", "new.txt", cwd=clone)
        (clone / "docs" / "specs" / "program" / "spec.md").write_text("mine too\n")
        before = {r: self.own_spec(r) for r in REPOSITORIES}
        clones = [self.clone_state(n) for n in range(3)]
        main = self.git("rev-parse", "main", cwd=api)

        self.assertEqual(self.ok(*self.RUN), self.output(updated=NAMES))

        sha = self.head()
        message = f"spec: main plan of inventory at {sha[:7]} [skip ci]"
        seed = f"spec: seed from inventory at {self.old[:7]}"
        self.assertEqual(self.git("rev-parse", "main", cwd=api), main, "the default branch stays when there is a dev")
        for repository, ref in zip(REPOSITORIES, ("dev", "main", "main")):
            self.assertEqual(self.messages(repository, ref), [message, seed, "Initial commit"])
            self.assertEqual([f for f in self.files(repository, ref) if f.startswith("docs/specs/program/")],
                             [f"docs/specs/program/{name}" for name in
                              ("README.md", *FEATURES, "repositories.json", "spec.md")])
            self.assertIn(f" at commit {sha}. ", self.show(repository, "docs/specs/program/README.md", ref))
            self.assertIn("Another start.", self.show(repository, f"docs/specs/program/{FEATURES[0]}", ref))
            self.assertEqual(self.own_spec(repository, ref), before[repository])
        self.assertEqual([self.clone_state(n) for n in range(3)], clones)
        self.assertEqual((self.idea()["status"], self.idea()["handedOffCommit"]), ("handed-off", sha))
        self.assertEqual(self.ok(*self.RUN), self.output(skipped=NAMES))

    def clone_state(self, number):
        """The checkout, the index, the branches and the worktrees of a clone."""
        clone = self.clone(number)
        return ({str(p): p.read_bytes() for p in clone.rglob("*") if p.is_file() and ".git" not in p.parts},
                self.git("status", "--porcelain", cwd=clone), self.git("diff", "--cached", cwd=clone),
                self.git("symbolic-ref", "HEAD", cwd=clone),
                self.git("for-each-ref", "refs/heads", cwd=clone), self.git("worktree", "list", cwd=clone))

    def test_a_new_entry_is_made_and_the_others_are_updated(self):
        self.write_layout(layout_entries() + [{"name": "docs", "owner": "acme"}])
        self.assertEqual(self.ok(*self.RUN), self.output(updated=NAMES, done=["docs"], projects=[*SLUGS, "docs"]))

    def test_a_project_that_left_the_layout_gets_the_new_copy(self):
        self.write_layout(layout_entries()[:2])
        self.assertEqual(self.ok(*self.RUN), self.output(updated=NAMES))
        self.write_layout([dict(entry, needs=[]) for entry in layout_entries()[:1]])
        self.assertEqual(self.ok(*self.RUN, "--only", NAMES[0]), self.output(updated=NAMES[:1]))

    def test_the_slug_of_a_removed_project_can_belong_to_another_repository(self):
        self.write_layout([dict(entry, needs=[]) for entry in layout_entries()[:2]])
        self.edit_registry(lambda data: data["projects"].pop())
        other = self.project("stock-scanner", "acme/other")        # its path does not exist: a write would fail
        self.assertEqual(self.ok(*self.RUN), self.output(updated=NAMES[:2]))
        self.assertIn(other, self.entries())
        self.assertEqual(len(self.messages(REPOSITORIES[2])), 2)

    def test_a_project_of_another_machine_gets_the_new_copy(self):
        self.edit_registry(lambda data: data["projects"][1].update(owner="aibox"))
        self.assertEqual(self.ok(*self.RUN), self.output(updated=NAMES))
        self.assertIn("Another start.", self.show(REPOSITORIES[1], f"docs/specs/program/{FEATURES[0]}"))

    def without_clone(self, number):
        """Another machine owns the project, and `leftovers --clear` removed the clone here. Gives the item of `leftOut`."""
        self.edit_registry(lambda data: data["projects"][number].update(owner="aibox"))
        self.clone(number).rename(self.tmp / f"away-{number}")
        command = f"git clone https://github.com/{REPOSITORIES[number]}.git {self.clone(number)}"
        return {"name": NAMES[number], "reason": "the project runs on 'aibox' and has no clone here; make one with: " + command}

    def leaves_out(self, line, **more):
        r = self.cli(*self.RUN)
        self.assertEqual((r.returncode, r.stderr), (1, f"projects.py: {line}; run the same command again to continue\n"))
        self.assertEqual(json.loads(r.stdout), self.output(status="approved", **more))

    def test_a_project_of_another_machine_without_a_clone_is_left_out_and_the_others_get_the_copy(self):
        web = self.without_clone(1)
        self.leaves_out(f"{web['name']}: {web['reason']}; 2 of 3 repositories are done", leftOut=[web],
                        updated=[NAMES[0], NAMES[2]])
        self.assertEqual([len(self.messages(repository)) for repository in REPOSITORIES], [3, 2, 3])
        # The step in the text helps.
        command = web["reason"].split("make one with: git ")[1].split()
        subprocess.run([self.env["ISSUE_FLOW_GIT_BIN"], *command], check=True, capture_output=True, env=self.env)
        self.assertEqual(self.ok(*self.RUN), self.output(updated=NAMES[1:2], skipped=[NAMES[0], NAMES[2]]))

    def test_the_clone_command_keeps_two_spaces_in_the_path(self):
        web = self.without_clone(1)
        path = self.tmp / "two  spaces"
        self.edit_registry(lambda data: data["projects"][1].update(path=str(path)))
        web["reason"] = web["reason"].replace(str(self.clone(1)), f"'{path}'")
        self.leaves_out(f"{web['name']}: {web['reason']}; 2 of 3 repositories are done", leftOut=[web],
                        updated=[NAMES[0], NAMES[2]])

    def test_each_project_without_a_clone_is_named_also_before_a_failure(self):
        api, web = self.without_clone(0), self.without_clone(1)
        self.leaves_out("; ".join(f"{one['name']}: {one['reason']}" for one in (api, web))
                        + "; 1 of 3 repositories are done", leftOut=[api, web], updated=NAMES[2:])
        self.clone(2).rename(self.tmp / "away")
        failed = {"name": NAMES[2], "reason": f"there is no clone at {self.clone(2)}"}
        self.leaves_out("; ".join(f"{one['name']}: {one['reason']}" for one in (api, web, failed))
                        + "; 0 of 3 repositories are done", leftOut=[api, web], failed=failed)

    def test_a_missing_clone_is_a_failure(self):
        self.clone(1).rename(self.tmp / "away")
        self.fails_after("inventory-web", f"there is no clone at {self.clone(1)}", 1, status="approved",
                         updated=NAMES[:1])
        self.assertEqual(self.idea()["handedOffCommit"], self.old)
        (self.tmp / "away").rename(self.clone(1))
        self.assertEqual(self.ok(*self.RUN), self.output(updated=NAMES[1:], skipped=NAMES[:1]))

    def test_a_link_in_the_repository_is_not_followed(self):
        clone, outside = self.clone(0), self.tmp / "outside"
        outside.mkdir()
        (outside / "keep.txt").write_text("x")
        self.git("rm", "-rq", "docs/specs/program", cwd=clone)
        (clone / "docs" / "specs" / "program").symlink_to(outside)
        self.git("add", "-A", cwd=clone)
        self.git("commit", "-q", "-m", "link", cwd=clone)
        self.git("push", "-q", str(self.bare(REPOSITORIES[0])), "main", cwd=clone)
        self.fails_after("inventory-api", "docs/specs/program is a symbolic link in the repository", 0,
                         status="approved")
        self.assertEqual([p.name for p in outside.iterdir()], ["keep.txt"])


def retired_web():
    """The invented layout after an amendment that removes the web repository."""
    entries = layout_entries()
    entries[1]["retired"] = True
    return entries


class RetiredDryRun(HandOffBase):
    def test_a_retired_entry_is_not_read_on_github_and_has_no_client(self):
        entries = layout_entries() + [{"name": "old-tool", "owner": "gone", "retired": True}]
        self.write_layout(entries)
        out = self.ok(*self.ARGS)
        self.assertEqual(out["repositories"][3], {
            "name": "old-tool", "slug": "old-tool", "repository": "gone/old-tool", "client": None, "path": None,
            "visibility": "private", "branchModel": "trunk", "features": [], "sharedFeatures": [], "needs": [],
            "neededBy": [], "state": "retired", "reason": None, "copy": None, "sendTo": None})
        self.assertEqual([c["slug"] for c in out["clients"]], ["acme", "acme-labs"])
        self.assertNotIn("gone/old-tool", [c[2] for c in self.gh_calls()])

    def test_no_other_entry_shares_with_or_is_needed_by_a_retired_one(self):
        self.write_layout(retired_web())
        api = self.ok(*self.ARGS)["repositories"][0]
        self.assertEqual((api["sharedFeatures"], api["neededBy"]), ([], ["Stock Scanner"]))

    def test_a_retired_entry_with_a_project_names_it(self):
        self.project("inventory-web", "acme/inventory-web", idea="inventory")
        self.write_layout(retired_web())
        entry = self.ok(*self.ARGS)["repositories"][1]
        self.assertEqual((entry["state"], entry["client"], entry["path"]),
                         ("retired", "acme", str(self.tmp / "elsewhere" / "inventory-web")))

    def test_retired_must_be_true_or_false(self):
        self.write_layout([{"name": "tool", "owner": "acme", "retired": "yes"}])
        self.assertEqual(self.refused(), "projects.py: the repository layout has 1 problem: "
                                         "tool: retired is not true or false\n")


class RetiredHandOff(WriteBase):
    def test_a_retired_entry_gets_no_repository(self):
        self.write_layout(retired_web())
        self.assertEqual(self.ok(*self.RUN), self.output(done=[NAMES[0], NAMES[2]], skipped=[NAMES[1]],
                                                         projects=[SLUGS[0], SLUGS[2]]))
        self.assertFalse(self.bare(REPOSITORIES[1]).exists())
        self.assertEqual(self.idea()["status"], "handed-off")

    def test_a_new_seed_does_not_name_a_retired_repository(self):
        entries = retired_web()
        del entries[0]["needs"]
        self.write_layout(entries)
        self.ok(*self.RUN)
        self.assertEqual(self.show(REPOSITORIES[0], f"docs/specs/{FEATURES[0]}"),
                         (self.folder / "docs" / "specs" / FEATURES[0]).read_text())
        needed = self.show(REPOSITORIES[0], "docs/specs/spec.md").split("## Needed by other repositories\n")[1]
        self.assertEqual(needed.split("\n## ")[0],
                         "\n- `Stock Scanner` (acme-labs/stock-scanner): the stock API\n")

    def test_the_project_of_a_retired_entry_stays_as_it_is(self):
        self.ok(*self.RUN)
        projects = json.loads(self.registry.read_text())["projects"]
        messages = self.messages(REPOSITORIES[1])
        self.write_layout(retired_web())
        self.edit_registry(lambda data: data["ideas"][0].update(status="approved"))
        self.assertEqual(self.ok(*self.RUN), self.output(updated=[NAMES[0], NAMES[2]], skipped=[NAMES[1]]))
        self.assertEqual(self.messages(REPOSITORIES[1]), messages)
        self.assertEqual(json.loads(self.registry.read_text())["projects"], projects)


class OtherMachine(WriteBase):
    """Contract 12.35: `--machine` makes each project here and moves it, as `transfer --to` does.

    `box-home` is the other machine. The fake `ssh` runs its half here, so no connection is opened.
    """

    TO = (*WriteBase.RUN, "--machine", "thebeast")
    TOO_OLD = "the projects.py on machine 'thebeast' is too old for a transfer; install this version there first"

    def setUp(self):
        super().setUp()
        fix = projects_tests.FIX
        (fix / "ssh").chmod(0o755)
        self.box, self.box_src = self.tmp / "box-home", self.tmp / "box-src"
        (self.box / "issue-flow").mkdir(parents=True)
        shutil.copy(projects_tests.SCRIPT, self.box / "issue-flow" / "projects.py")
        (self.box / "issue-flow" / "settings.json").write_text(json.dumps({"dataDir": str(self.box_src)}))
        remote_bin = self.tmp / "remote-bin"
        remote_bin.mkdir()
        (remote_bin / "python3").symlink_to(sys.executable)
        (remote_bin / "git").symlink_to(shutil.which("git"))
        self.ssh_log = self.tmp / "ssh.log"
        self.env.update(ISSUE_FLOW_SSH_BIN=str(fix / "ssh"), FAKE_SSH_LOG=str(self.ssh_log),
                        FAKE_SSH_HOME=str(self.box), FAKE_SSH_STATE=str(self.tmp / "box-state.json"),
                        FAKE_SSH_HERMES_LOG=str(self.tmp / "box-hermes.log"), FAKE_SSH_PATH=str(remote_bin))
        self.env.pop("FAKE_SSH_MODE", None)
        (self.home / "gateway-connections.json").write_text(json.dumps({"version": 2, "connections": [
            {"id": "thebeast", "kind": "ssh", "label": "The Beast", "host": "10.0.0.2", "user": "will",
             "remoteHermesPath": str(fix / "hermes")}]}))
        self.there = self.box / "issue-flow" / "projects.json"
        self.times = {}     # (registry, slug): the `addedAt` that the entry must keep
        self.start = datetime.datetime.now(datetime.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")

    def registered(self, registry):
        """The whole entries of one registry. The time of a new entry is one of this test."""
        projects = json.loads(registry.read_text())["projects"]
        for project in projects:
            if (registry, project["slug"]) not in self.times:
                self.assertRegex(project["addedAt"], r"\A\d{4}-\d\d-\d\dT\d\d:\d\d:\d\dZ\Z")
                self.assertGreaterEqual(project["addedAt"], self.start)
                self.times[registry, project["slug"]] = project["addedAt"]
        return projects

    def make_old(self, registry):
        """Give each entry an old time of its own. A run that writes a new time is then seen in the same second."""
        data = json.loads(registry.read_text())
        for n, project in enumerate(data["projects"]):
            project["addedAt"] = self.times[registry, project["slug"]] = f"2001-01-01T00:00:0{n}Z"
        registry.write_text(json.dumps(data))

    def entry(self, number, path, owner, registry, **more):
        """The whole registry entry of one project."""
        client, repo = REPOSITORIES[number].split("/")
        return {"slug": SLUGS[number], "client": client, "path": str(path), "board": f"if-{SLUGS[number]}",
                "forge": {"type": "github", "owner": client, "repo": repo}, "discordChannel": None,
                "notifyTarget": None, "addedAt": self.times.get((registry, SLUGS[number])), "owner": owner,
                # The other machine has no PM profile, so it has no Hermes project (contract 12.17 and 12.83).
                **({"hermesProject": "p_fake"} if registry == self.registry else {}),
                "idea": "inventory", "component": NAMES[number], **more}

    def assert_here(self, *owners, status="handed-off", waits=None):
        """The whole entry of the idea and of each project on this machine. `waits` is the number of the one
        project that still waits for its transfer."""
        self.assertEqual(self.registered(self.registry), [
            self.entry(n, self.clone(n), owner, self.registry, **({"sendTo": "thebeast"} if n == waits else {}))
            for n, owner in enumerate(owners)])
        sha = self.head()
        self.assertEqual(self.idea(), {
            "slug": "inventory", "client": "acme", "name": "Inventory", "path": str(self.folder),
            "status": status, "projects": SLUGS[:len(owners)], "approvedCommit": sha,
            "copies": dict.fromkeys(NAMES[:len(owners)], sha),
            **({"handedOffCommit": sha} if status == "handed-off" else {})})

    def assert_there(self, count):
        """The whole entry of each of the first `count` projects on the other machine."""
        self.assertEqual(self.registered(self.there), [
            self.entry(n, self.box_src / REPOSITORIES[n].split("/")[0] / SLUGS[n], "local", self.there)
            for n in range(count)])

    def assert_on_both(self):
        """The whole state of both registries after each project moved."""
        self.assert_here(*["thebeast"] * 3)
        self.assert_there(3)

    def moved(self, **more):
        return self.output(**{"machine": "thebeast", "moved": NAMES, **more})

    def stops_before_any_write(self, text, *args):
        def files():
            return {path: data for path, data in self.snapshot().items() if path != str(self.ssh_log)}

        before = files()
        self.assertEqual(self.refused(*(args or self.TO)), f"projects.py: {text}\n")
        self.assertEqual(files(), before)

    # -- the channels of the new projects (contract 12.168) --
    CHANNELS_TO = (*WriteBase.CHANNELS, "--only", "inventory-api", "--machine", "thebeast")

    def fake_discord(self):
        discord = projects_tests.FakeDiscord()
        self.addCleanup(discord.stop)
        self.env.update(DISCORD_BOT_TOKEN=projects_tests.TOKEN, ISSUE_FLOW_DISCORD_API=discord.url)
        (self.box / "profiles" / "if-pm").mkdir(parents=True)
        self.maxDiff = None
        return discord

    def channel_output(self, *warnings, **more):
        channel, state = NewChannels.MADE, NewChannels.RESTART
        return self.output(**{
            "machine": "thebeast", "moved": NAMES[:1], "status": "approved", "done": NAMES[:1], "projects": SLUGS[:1],
            "handedOver": [self.handed(NAMES[0], "thebeast", channel, state)], "warnings": list(warnings), **more})

    def test_the_first_message_goes_out_once_and_after_the_transfer(self):
        discord = self.fake_discord()
        route = projects_tests.NOT_TAKEN
        self.refuse_routes()
        (self.tmp / "box-state.json").write_text(json.dumps({"useRoutes": projects_tests.REFUSED}))
        self.assertEqual(self.ok(*self.CHANNELS_TO), self.channel_output(
            f"inventory-api: {route}", f"inventory-api: source: {route}", f"inventory-api: target: {route}"))
        guide, first = discord.messages["500000000000000003"], discord.messages["500000000000000004"]
        self.assertEqual((guide["pinned"], first), (True, {
            "channel": NewChannels.MADE, "content": NewChannels.FIRST, "pinned": False}))
        here, there = (json.loads(path.read_text())["projects"][0] for path in (self.registry, self.there))
        self.assertEqual((here["owner"], here["discordFirst"]), ("thebeast", "500000000000000004"))
        # The target described the channel. It has no key for the message that the source had not posted yet.
        self.assertEqual((there["discordChannel"], there["discordGuide"]["message"], "discordFirst" in there),
                         (NewChannels.MADE, "500000000000000003", False))
        discord.requests.clear()
        self.assertEqual(self.ok(*self.CHANNELS_TO), self.channel_output(done=[], moved=[], skipped=NAMES[:1], handedOver=[]))
        self.assertEqual(discord.calls(), [])

    # FIRST without its line on the restart.
    FIRST_IN_USE = NewChannels.FIRST.rsplit("\n", 1)[0]

    def first_contents(self, discord):
        return [m["content"] for m in discord.messages.values()
                if m["content"].startswith("**This project starts here.**")]

    def test_a_failed_transfer_posts_no_first_message_and_the_next_run_does(self):
        """Contract 12.180: the run that finishes the transfer takes the answer of the target, not of this machine."""
        applied, refused = {"applied": True, "routes": 1}, projects_tests.REFUSED
        for here, there, warned, state, message in (
                (applied, applied, [], "waits for the first message", self.FIRST_IN_USE),
                (refused, applied, ["source"], "waits for the first message", self.FIRST_IN_USE),
                (applied, refused, ["target"], NewChannels.RESTART, NewChannels.FIRST)):
            with self.subTest(warned=warned):
                self.setUp()
                discord = self.fake_discord()
                used = self.box_src / REPOSITORIES[0]
                used.mkdir(parents=True)
                (used / "keep.txt").write_text("x")
                r = self.cli(*self.CHANNELS_TO)
                out = json.loads(r.stdout)
                self.assertEqual((r.returncode, out["failed"]["name"], out["handedOver"], discord.messages),
                                 (1, NAMES[0], [], {}))
                self.assertEqual(len(discord.posts()), 2)
                (used / "keep.txt").unlink()
                self.fake_state(useRoutes=here)
                (self.tmp / "box-state.json").write_text(json.dumps({"useRoutes": there}))
                self.assertEqual(self.ok(*self.CHANNELS_TO), self.channel_output(
                    *[f"inventory-api: {side}: {projects_tests.NOT_TAKEN}" for side in warned], done=[],
                    skipped=NAMES[:1],
                    handedOver=[self.handed(NAMES[0], "thebeast", NewChannels.MADE, state)]))
                self.ok(*self.CHANNELS_TO)
                self.assertEqual(len(discord.posts()), 2)
                self.assertEqual(self.first_contents(discord), [message])

    def test_a_project_that_the_other_machine_owns_already_keeps_the_line_on_the_restart(self):
        """Contract 12.180: this run moves nothing, and this machine cannot ask the gateway there."""
        discord = self.fake_discord()
        self.ok(*self.CHANNELS_TO)
        data = json.loads(self.registry.read_text())
        data["projects"][0]["discordFirst"] = None      # as after a run that stopped before the post
        self.registry.write_text(json.dumps(data))
        discord.messages.clear()
        self.log.unlink()
        self.assertEqual(self.ok(*self.CHANNELS_TO), self.channel_output(
            done=[], moved=[], skipped=NAMES[:1],
            handedOver=[self.handed(NAMES[0], "thebeast", NewChannels.MADE, NewChannels.RESTART)]))
        self.assertEqual(self.calls().count(projects_tests.USE_ROUTES), 0)
        self.assertEqual(self.first_contents(discord), [NewChannels.FIRST])

    def test_a_machine_that_cannot_bind_a_channel_gets_the_project_without_one(self):
        discord = self.fake_discord()
        profile = self.box / "profiles" / "if-pm"
        profile.rmdir()
        self.assertEqual(self.ok(*self.CHANNELS_TO), self.channel_output(
            NewChannels.MISSING_THERE.format(f"on machine 'thebeast': profile if-pm not found at {profile}; "
                                             "install the profiles first"),
            handedOver=[self.handed(NAMES[0], "thebeast")]))
        self.assertEqual((discord.posts(), discord.messages), ([], {}))

    def test_a_channel_that_fails_here_names_the_machine_that_takes_the_project(self):
        discord = self.fake_discord()
        discord.script[("POST", f"/guilds/{NewChannels.GUILD}/channels")] = [(403, {"message": "no"}, {})]
        self.assertEqual(self.ok(*self.CHANNELS_TO), self.channel_output(
            NewChannels.MISSING_THERE.format(NewChannels.NO_RIGHT), handedOver=[self.handed(NAMES[0], "thebeast")]))
        self.assertEqual(discord.messages, {})

    def test_the_warning_of_a_channel_of_another_project_names_the_machine(self):
        discord = self.fake_discord()
        category, channel = projects_tests.CAT_A, projects_tests.CH_1
        discord.channels[NewChannels.GUILD] = [{"id": category, "name": "Acme", "type": 4},
                                              {"id": channel, "name": "inventory-api", "type": 0, "parent_id": category}]
        discord.topics[channel] = "gadgets (globex): the PM of this project answers here."
        # The other project takes the channel after the look before the binding (12.171).
        discord.script[("GET", f"/channels/{channel}")] = [(200, {"id": channel, "topic": None}, {})]
        (self.home / "gateway-connections.json").write_text(json.dumps({"version": 2, "connections": [
            {"id": "spare-box", "kind": "ssh", "label": "Spare box", "host": "10.0.0.3", "user": "builder",
             "remoteHermesPath": str(projects_tests.FIX / "hermes")}]}))
        out = self.ok(*WriteBase.CHANNELS, "--only", "inventory-api", "--machine", "spare-box")
        line = ("the channel of inventory-api says that it belongs to another project; nothing was written there. Give "
                "inventory-api another channel on machine 'spare-box', or run there: projects.py discord describe "
                "--slug inventory-api --force")
        self.assertEqual([f"inventory-api: target: {line}"],
                         [text for text in out["warnings"] if "another project" in text])
        self.assertEqual({}, discord.messages)

    def test_a_config_there_that_cannot_be_edited_is_a_reason_before_anything_is_made(self):
        discord = self.fake_discord()
        (self.box / "config.yaml").write_text("discord: {require_mention: false}\n")
        self.assertEqual(self.ok(*self.CHANNELS_TO), self.channel_output(
            NewChannels.MISSING_THERE.format("on machine 'thebeast': config.yaml: 'discord' is not a block mapping; "
                                             "not edited"),
            handedOver=[self.handed(NAMES[0], "thebeast")]))
        self.assertEqual((discord.posts(), discord.messages), ([], {}))
        self.assertEqual((self.box / "config.yaml").read_text(), "discord: {require_mention: false}\n")

    def test_each_project_is_owned_there_and_stays_listed_here(self):
        self.assertEqual(self.ok(*self.TO), self.moved(done=NAMES))
        self.assert_on_both()
        self.make_old(self.registry)
        self.make_old(self.there)
        self.assertEqual(self.ok(*self.TO), self.moved(skipped=NAMES, moved=[]))
        self.assert_on_both()

    def test_local_is_the_default_and_keeps_the_output(self):
        self.assertEqual(self.ok(*self.RUN, "--machine", "local"), self.output(done=NAMES))
        self.assertFalse(self.ssh_log.exists())

    def test_an_unknown_machine(self):
        self.stops_before_any_write("no saved SSH machine 'nowhere' on this host", *self.RUN, "--machine", "nowhere")
        self.assertEqual(self.gh_calls(), [])

    def test_an_unreachable_machine(self):
        self.env.update(FAKE_SSH_MODE="fail",
                        FAKE_SSH_STDERR="ssh: connect to host 10.0.0.2 port 22: Connection refused")
        self.stops_before_any_write("machine 'thebeast' gave no answer: "
                                    "ssh: connect to host 10.0.0.2 port 22: Connection refused")

    def test_a_machine_without_transfer(self):
        (self.box / "issue-flow" / "projects.py").write_text(
            "import sys\nsys.exit(\"projects.py: argument command: invalid choice: 'transfer-step'\")\n")
        self.stops_before_any_write(self.TOO_OLD)

    def test_a_machine_whose_transfer_drops_the_idea(self):
        (self.box / "issue-flow" / "projects.py").write_text("print('{\"done\": false}')\n")
        self.stops_before_any_write(self.TOO_OLD)

    def test_another_project_of_the_slug_there(self):
        (self.box / "issue-flow" / "projects.json").write_text(json.dumps({"version": 1, "clients": [], "projects": [
            {"slug": SLUGS[1], "path": str(self.tmp / "none"), "board": f"if-{SLUGS[1]}",
             "forge": {"type": "github", "owner": "acme", "repo": "other"}}]}))
        self.stops_before_any_write(f"project '{SLUGS[1]}' on the target is another project")

    WAITS = ("inventory-web: the project was made for machine 'thebeast' and is still here; "
             "run the hand-off again with --machine thebeast, or keep it here with: "
             "projects.py set --slug inventory-web --owner local")

    def fail_the_second_transfer(self):
        """The first project moves, the transfer of the second one fails, the third one is not made."""
        self.used = self.box_src / REPOSITORIES[1]
        self.used.mkdir(parents=True)
        (self.used / "keep.txt").write_text("x")
        reason = f"step take failed on the target machine: clone destination {self.used} exists and is not empty; " \
                 f"the clone at {self.used} was left in place"
        self.fails_after("inventory-web", reason, 1, *self.TO, status="approved", done=NAMES[:1],
                         projects=SLUGS[:2], machine="thebeast", moved=NAMES[:1])
        self.assert_here("thebeast", "local", status="approved", waits=1)
        self.assert_there(1)
        self.make_old(self.registry)

    def test_each_transfer_writes_the_state_of_its_move(self):
        """Contract 12.91."""
        self.fail_the_second_transfer()
        folder = self.home / "issue-flow" / "transfers"
        # A record of a move stands beside the state of the one that is done (contract 12.190).
        self.assertEqual(sorted(path.name for path in folder.iterdir()),
                         sorted([f"{SLUGS[0]}.given.json", f"{SLUGS[0]}.json", f"{SLUGS[1]}.json"]))
        states = {name: json.loads((folder / name).read_text()) for name in (f"{SLUGS[0]}.json", f"{SLUGS[1]}.json")}
        self.assertEqual(
            {name: (s["from"], s["to"], s["state"], s["step"], s["side"], s["message"]) for name, s in states.items()},
            {f"{SLUGS[0]}.json": ("local", "thebeast", "done", "release", "source", None),
             f"{SLUGS[1]}.json": ("local", "thebeast", "failed", "take", "target", (
                 f"step take failed on the target machine: clone destination {self.used} exists and is not empty; "
                 f"the clone at {self.used} was left in place; run the same command again to continue"))})

    def test_a_failed_transfer_is_finished_by_the_next_run(self):
        self.fail_the_second_transfer()
        (self.used / "keep.txt").unlink()
        self.assertEqual(self.ok(*self.TO), self.moved(done=NAMES[2:], skipped=NAMES[:2], moved=NAMES[1:]))
        self.assert_on_both()

    def test_a_run_for_this_machine_does_not_end_a_hand_off_with_a_project_that_waits(self):
        self.fail_the_second_transfer()
        local = (*self.RUN, "--machine", "local")
        self.assertEqual(self.ok(*local), self.output(
            status="approved", done=NAMES[2:], skipped=NAMES[:2], warnings=[self.WAITS]))
        self.assert_here("thebeast", "local", "local", status="approved", waits=1)
        self.make_old(self.registry)
        self.assertEqual(self.ok(*local), self.output(status="approved", skipped=NAMES, warnings=[self.WAITS]))
        self.assert_here("thebeast", "local", "local", status="approved", waits=1)

        (self.used / "keep.txt").unlink()
        self.assertEqual(self.ok(*self.TO), self.moved(skipped=NAMES, moved=NAMES[1:2]))
        self.assert_here("thebeast", "thebeast", "local")
        self.assert_there(2)

    def test_set_owner_local_keeps_a_project_that_waits_here(self):
        self.fail_the_second_transfer()
        self.ok(*self.RUN)
        out = self.ok("set", "--slug", SLUGS[1], "--owner", "local")
        self.assertEqual(out, {"project": self.entry(1, self.clone(1), "local", self.registry)})
        self.assert_here("thebeast", "local", "local", status="approved")
        self.assertEqual(self.ok(*self.RUN), self.output(skipped=NAMES))
        self.assert_here("thebeast", "local", "local")

    def test_the_dry_run_names_the_machine_of_a_project_that_waits(self):
        self.fail_the_second_transfer()
        expected = DryRun.expected(self)
        for repository, state, machine in zip(expected["repositories"], ("project", "project", "create"),
                                              (None, "thebeast", None)):
            repository.update(state=state, sendTo=machine)
        self.assertEqual(self.ok(*self.ARGS), expected)

    def test_a_retired_repository_ends_the_wait_of_its_project(self):
        self.fail_the_second_transfer()
        self.write_layout(retired_web())
        self.assertEqual([r["sendTo"] for r in self.ok(*self.ARGS)["repositories"]], [None] * 3)
        warning = ("inventory-web: its repository is retired, so the project stays here; to move it: "
                   "projects.py transfer --slug inventory-web --to thebeast")
        self.assertEqual(self.ok(*self.RUN), self.output(
            updated=NAMES[:1], skipped=NAMES[1:2], done=NAMES[2:], warnings=[warning]))
        self.assertEqual(self.registered(self.registry), [
            self.entry(n, self.clone(n), owner, self.registry) for n, owner in enumerate(("thebeast", "local", "local"))])
        self.make_old(self.registry)
        self.assertEqual(self.ok(*self.RUN), self.output(skipped=NAMES))

    def test_a_run_for_the_machine_does_not_send_the_project_of_a_retired_repository(self):
        self.fail_the_second_transfer()
        self.write_layout(retired_web())
        out = self.ok(*self.TO)
        self.assertEqual((out["moved"], len(out["warnings"])), (NAMES[2:], 1))
        self.assertEqual(self.registered(self.registry)[1], self.entry(1, self.clone(1), "local", self.registry))
        self.assertEqual(self.ok(*self.TO), self.moved(skipped=NAMES, moved=[]))

    def test_an_amended_plan_reaches_the_projects_there(self):
        self.ok(*self.TO)
        (self.folder / "docs" / "specs" / FEATURES[0]).write_text("---\nid: foundation\n---\n\nAnother start.\n")
        self.commit()
        self.edit_registry(lambda data: data["ideas"][0].update(status="approved"))
        self.assertEqual(self.ok(*self.RUN), self.output(updated=NAMES))
        for repository in REPOSITORIES:
            self.assertIn("Another start.", self.show(repository, f"docs/specs/program/{FEATURES[0]}"))


class AmendBase(WriteBase):
    """A room for `idea amend` and `idea approve`."""

    def setUp(self):
        super().setUp()
        self.gateway = ideas_tests.FakeGateway()
        self.addCleanup(self.gateway.stop)
        self.rooms = ideas_tests.RoomTable(self.gateway)
        self.env.update(FAKE_GATEWAY_ORIGIN=self.gateway.origin, FAKE_GATEWAY_TICKET=ideas_tests.TICKET)
        self.rooms.create({"room_id": "room-1", "name": "Inventory", "members": ["if-pm"]})

    def set_spec_status(self, old, new):
        """What the lead does with the spec status, in one commit."""
        spec = self.folder / "docs" / "specs" / "spec.md"
        spec.write_text(spec.read_text().replace(f"status: {old}\n", f"status: {new}\n", 1))
        self.commit(approve=False)


class SeedOfAnOlderPlan(AmendBase):
    """Contract 12.51: the seed is pushed, the registration fails, and the plan is amended before the next run."""

    WEB = REPOSITORIES[1]
    NEW_FEATURE = "features/03-reports.md"
    STAYS = ("inventory-web: the repository has commits after its first plan, so docs/specs/spec.md and features/ "
             "stay as they are; compare them with docs/specs/program/")

    def setUp(self):
        super().setUp()
        self.old = self.head()
        self.edit_registry(lambda data: data["ideas"][0].update(
            room="room-1", members=["if-pm"], stage="approved", approvedCommit=self.old))
        self.stop_at_the_registration()

    def stop_at_the_registration(self):
        self.fake_state(fail=["boards create if-inventory-web"])
        r = self.cli(*self.RUN)
        self.assertEqual(json.loads(r.stdout)["failed"]["name"], "inventory-web", r.stderr)
        self.fake_state(fail=[])

    def amend(self):
        """The amendment changes one feature file of the web repository, removes one and adds one."""
        self.ok("idea", "amend", "--slug", "inventory", "--text", "Reports in place of the screens.")
        self.set_spec_status("approved", "review")
        specs = self.folder / "docs" / "specs"
        (specs / FEATURES[0]).write_text("---\nid: foundation\n---\n\n## Purpose\n\nAnother start.\n")
        (specs / FEATURES[2]).unlink()
        (specs / self.NEW_FEATURE).write_text("## Purpose\n\nThe reports.\n")
        entries = layout_entries()
        entries[1]["features"] = [FEATURES[0], self.NEW_FEATURE]
        self.write_layout(entries)
        self.ok("idea", "approve", "--slug", "inventory")
        self.set_spec_status("review", "approved")

    def specs(self):
        """docs/specs/ of the web repository: its blobs, and the state of the plan without its time."""
        blobs, state = self.tree(self.WEB)
        return [line for line in blobs if "\tdocs/specs/" in line], state

    def seed_of_a_first_run(self):
        """docs/specs/ after a hand-off of the same plan into a new repository."""
        for path in (self.tmp / "data" / "acme" / SLUGS[0], self.clone(1), self.tmp / "data" / "acme-labs",
                     self.github_root):
            path.rename(self.tmp / f"first-{path.name}")
        self.github_root.mkdir()
        self.state.unlink()

        def reset(data):
            data["projects"] = []
            data["ideas"][0].update(status="approved", projects=[], copies={})

        self.edit_registry(reset)
        self.assertEqual(self.ok(*self.RUN), self.output(done=NAMES))
        return self.specs()

    def edit_repository(self, change, *commit):
        """Another person changes the web repository: `change(tree)`, then a commit with these arguments."""
        tree = self.tmp / "person"
        self.git("clone", "-q", str(self.bare(self.WEB)), str(tree))
        change(tree)
        self.git("add", "-A", cwd=tree)
        self.git("commit", "-q", *commit, cwd=tree)
        self.git("push", "-q", "--force", "origin", "main", cwd=tree)

    def test_the_new_seed_replaces_the_old_one(self):
        self.assertIn(f"docs/specs/{FEATURES[2]}", self.files(self.WEB))
        readme = self.show(self.WEB, "README.md")
        self.amend()
        self.assertEqual(self.ok(*self.RUN), self.output(updated=NAMES[:1], done=NAMES[1:]))
        sha = self.head()
        self.assertEqual(self.idea()["handedOffCommit"], sha)
        self.assertEqual(self.messages(self.WEB), [f"spec: seed from inventory at {sha[:7]}",
                                                   f"spec: seed from inventory at {self.old[:7]}", "Initial commit"])
        self.assertEqual(self.files(self.WEB), [
            "README.md", f"docs/specs/{FEATURES[0]}", f"docs/specs/{self.NEW_FEATURE}", "docs/specs/planning.json",
            "docs/specs/program/README.md",
            f"docs/specs/program/{FEATURES[0]}", f"docs/specs/program/{FEATURES[1]}",
            f"docs/specs/program/{self.NEW_FEATURE}", "docs/specs/program/pages/costs.md",
            "docs/specs/program/repositories.json", "docs/specs/program/spec.md", "docs/specs/spec.md"])
        self.assertEqual(self.show(self.WEB, "README.md"), readme)
        self.assertEqual(self.git("status", "--porcelain", "--branch", cwd=self.clone(1)), "## main...origin/main\n")
        self.assertEqual(self.ok(*self.RUN), self.output(skipped=NAMES))
        found = self.specs()
        self.assertEqual(found, self.seed_of_a_first_run())

    def test_only_docs_specs_is_replaced(self):
        def change(tree):
            for name in ("main.py", "docs/notes.md", "docs/specs/extra.md"):
                (tree / name).write_text("mine\n")

        self.edit_repository(change, "--amend", "--no-edit")
        self.clone(1).rename(self.tmp / "away")         # the clone has the seed that the person replaced
        self.amend()
        self.assertEqual(self.ok(*self.RUN), self.output(updated=NAMES[:1], done=NAMES[1:]))
        self.assertEqual([self.show(self.WEB, name) for name in ("main.py", "docs/notes.md")], ["mine\n"] * 2)
        self.assertNotIn("docs/specs/extra.md", self.files(self.WEB))
        found = self.specs()
        self.assertEqual(found, self.seed_of_a_first_run())

    def test_the_files_stay_after_another_commit(self):
        self.edit_repository(lambda tree: (tree / "main.py").write_text("mine\n"), "-m", "work")
        names = ("main.py", "docs/specs/spec.md", f"docs/specs/{FEATURES[0]}", f"docs/specs/{FEATURES[2]}")
        before = [self.show(self.WEB, name) for name in names]
        self.amend()
        self.assertEqual([r["state"] for r in self.ok(*self.ARGS)["repositories"]], ["project", "empty", "create"])
        self.assertEqual(self.ok(*self.RUN), self.output(updated=NAMES[:1], done=NAMES[1:], warnings=[self.STAYS]))
        sha = self.head()
        self.assertEqual([self.show(self.WEB, name) for name in names], before)
        self.assertNotIn(f"docs/specs/{self.NEW_FEATURE}", self.files(self.WEB))
        self.assertIn(f" at commit {sha}. ", self.show(self.WEB, "docs/specs/program/README.md"))
        self.assertEqual(self.messages(self.WEB), [
            f"spec: main plan of inventory at {sha[:7]} [skip ci]", "work",
            f"spec: seed from inventory at {self.old[:7]}", "Initial commit"])
        self.assertEqual(self.ok(*self.RUN), self.output(skipped=NAMES))

    def test_the_warning_on_the_channel_outlives_a_failure_after_the_registration(self):
        """Contract 12.168: the next run finds the project, so it cannot give this warning any more."""
        self.edit_repository(lambda tree: (tree / "main.py").write_text("mine\n"), "-m", "work")
        self.amend()
        hook = self.bare(self.WEB) / "hooks" / "pre-receive"
        hook.parent.mkdir(exist_ok=True)
        hook.write_text("#!/bin/sh\nexit 1\n")
        hook.chmod(0o755)
        r = self.cli(*self.CHANNELS)
        out = json.loads(r.stdout)
        self.assertEqual((r.returncode, out["failed"]["name"]), (1, "inventory-web"), r.stderr)
        self.assertIn("inventory-web", [p["slug"] for p in self.entries()])
        self.assertEqual(out["warnings"], [
            "inventory-web: " + projects_tests.load_module().NO_CHANNEL.format(slug="inventory-web",
                                                                               reason=projects_tests.NO_TOKEN)])

    def test_another_commit_and_the_same_plan_give_no_warning(self):
        self.edit_repository(lambda tree: (tree / "main.py").write_text("mine\n"), "-m", "work")
        self.assertEqual(self.ok(*self.RUN), self.output(skipped=NAMES[:1], done=NAMES[1:]))
        self.assertEqual(self.messages(self.WEB), ["work", f"spec: seed from inventory at {self.old[:7]}",
                                                   "Initial commit"])

    def test_a_dev_branch_with_the_old_seed_gets_the_copy_and_the_warning(self):
        self.git("branch", "dev", cwd=self.bare(self.WEB))
        self.amend()
        self.assertEqual(self.ok(*self.RUN), self.output(updated=NAMES[:1], done=NAMES[1:], warnings=[self.STAYS]))
        sha = self.head()
        self.assertEqual(self.messages(self.WEB)[0], f"spec: seed from inventory at {sha[:7]}")
        self.assertEqual(self.messages(self.WEB, "dev")[0], f"spec: main plan of inventory at {sha[:7]} [skip ci]")

    def test_a_branch_that_moves_during_the_run_is_not_overwritten(self):
        self.amend()
        wrapper, mark = Path(self.env["ISSUE_FLOW_GIT_BIN"]), self.tmp / "moved"
        text, bare = wrapper.read_text(), self.bare(self.WEB)
        # One push of a person comes after the run looked at the branch and before its own push.
        wrapper.write_text(text.replace("esac\n", "\n".join([
            "esac", 'case " $* " in *"/inventory-web push "*)', f'if [ ! -e "{mark}" ]; then touch "{mark}"',
            f'work=$(git --git-dir "{bare}" commit-tree -p main -m work "main^{{tree}}")',
            f'git --git-dir "{bare}" update-ref refs/heads/main "$work"; fi;; esac', ""]), 1))
        r = self.cli(*self.RUN)
        self.assertRegex(json.loads(r.stdout)["failed"]["reason"],
                         r"\Agit push failed: ! \[rejected\] [0-9a-f]{40} -> main \(fetch first\)\Z")
        seed = f"spec: seed from inventory at {self.old[:7]}"
        self.assertEqual(self.messages(self.WEB), ["work", seed, "Initial commit"])
        self.assertEqual(self.ok(*self.RUN), self.output(skipped=NAMES[:1], done=NAMES[1:], warnings=[self.STAYS]))
        self.assertEqual(self.messages(self.WEB)[1:], ["work", seed, "Initial commit"])


KIT = "features/03-kit.md"
PLAN_NAME = "Warehouse Nine"


def open_layout():
    """A layout with a private, an internal and two public repositories (contract 12.54)."""
    return [
        {"name": "vault-core", "owner": "acme", "visibility": "private", "features": [FEATURES[0], FEATURES[1]],
         "needs": [{"from": "web-kit", "what": "the buttons"}]},
        {"name": "staff-desk", "owner": "acme", "visibility": "internal", "features": [FEATURES[2], KIT],
         "needs": [{"from": "vault-core", "what": "the safe door"}, {"from": "web-kit", "what": "the icons"}]},
        {"name": "web-kit", "owner": "acme", "visibility": "public", "features": [FEATURES[0], KIT],
         "purpose": "Draws each control.", "stack": "TypeScript",
         "needs": [{"from": "vault-core", "what": "the safe API"}, {"from": "docs-site", "what": "the examples"}]},
        {"name": "docs-site", "owner": "acme", "visibility": "public",
         "needs": [{"from": "web-kit", "what": "the pictures"}]},
    ]


class ReadersBase(WriteBase):
    """The plan of `open_layout`, and what each repository of it can read."""

    ALL = ["vault-core", "staff-desk", "web-kit", "docs-site"]
    KIT_REPO = "acme/web-kit"
    STAFF = ("staff-desk: the repository is internal, so it gets no copy of the main plan; everyone who can read the "
             "repository can read these files of the plan: features/02-screens.md, features/03-kit.md")
    WEB = ("web-kit: the repository is public, so it gets no copy of the main plan; everyone who can read the "
           "repository can read these files of the plan: features/00-foundation.md, features/03-kit.md")
    DOCS = "docs-site: the repository is public, so it gets no copy of the main plan"
    # The whole seed was replaced, so no older file of the spec stays.
    REPLACED = ("{}: the copy of the main plan was removed, because the repository is {}; its older commits still "
                "hold it")
    REMOVED = REPLACED + ", and docs/specs/spec.md can still tell of the main plan, so read it"
    ON_DEFAULT = "{}: the branch {} still holds the copy of the main plan, and the repository is {}; {}"
    NAMES_LEFT = ("{}: docs/specs/ names a repository that fewer people can read: {}; take the name out, the older "
                  "commits still hold it")
    ALONE = "Finish the spec of this repository. The main plan is not here: ask the operator for what is missing."
    # Each of these texts is in the plan, and a public repository must not tell it.
    SECRET = ["vault-core", "staff-desk", "the safe door", "the buttons", "The stock.", "The screens.",
              "What is on the shelf", "Count the stock", "The whole plan", PLAN_NAME, "Costs"]
    # The line of a seed that leaves a name out, and the line that names the private repository.
    HIDDEN = "- Others are not named here.\n"
    VAULT = "- `vault-core` (acme/vault-core): the safe API\n"

    def setUp(self):
        super().setUp()
        specs = self.folder / "docs" / "specs"
        (specs / KIT).write_text("---\nid: kit\n---\n\n## Purpose\n\nThe kit.\n")
        self.edit_registry(lambda data: data["ideas"][0].update(name=PLAN_NAME))
        self.write_layout(open_layout())

    def run_all(self, *args, **more):
        self.assertEqual(self.ok(*self.RUN, *args), self.output(**{"projects": self.ALL, **more}))

    def plan_files(self, repository, ref="HEAD"):
        return [f for f in self.files(repository, ref) if f.startswith("docs/specs/program/")]

    def with_copy(self):
        """Which repositories of the layout have the copy."""
        return [name for name in self.ALL if self.bare(f"acme/{name}").exists() and self.plan_files(f"acme/{name}")]

    def visibility(self, repository, value):
        self.git("config", "fake.visibility", value, cwd=self.bare(repository))

    def views(self, repository, *answers):
        """What the next reads of the visibility give. None: `gh` fails."""
        before = self.gh_calls().count(["repo", "view", repository, "--json", "isEmpty,visibility"])
        self.env["FAKE_GH_VIEWS"] = json.dumps({repository: ["private"] * before + list(answers)})

    def new_plan(self, text="Another start."):
        (self.folder / "docs" / "specs" / FEATURES[0]).write_text(f"---\nid: foundation\n---\n\n{text}\n")
        self.commit()
        self.edit_registry(lambda data: data["ideas"][0].update(status="approved"))

    def empty(self, repository, visibility):
        """The repository is there before the run, with only the README commit of GitHub."""
        subprocess.run([self.env["ISSUE_FLOW_GH_BIN"], "repo", "create", repository, f"--{visibility}", "--add-readme"],
                       env=self.env, check=True, capture_output=True)

    def names_nothing_private(self, *repositories):
        """No file and no message of the newest commit holds a text of `SECRET`."""
        whole = "\n".join(self.show("acme/vault-core", f) for f in self.plan_files("acme/vault-core"))
        for text in self.SECRET:            # so the search can find it
            self.assertIn(text.lower(), whole.lower())
        for repository in repositories:
            commit = self.git("log", "-1", "--format=%B", cwd=self.bare(repository))
            for name, text in [("the message", commit), *((f, self.show(repository, f)) for f in self.files(repository))]:
                for word in self.SECRET:
                    with self.subTest(repository=repository, file=name, word=word):
                        self.assertNotIn(word.lower(), (name + text).lower())

    def fails_at_the_registration(self, name):
        """A run for one entry that pushes the seed and does not register the project."""
        self.fake_state(fail=[f"boards create if-{name}"])
        self.assertEqual(self.cli(*self.RUN, "--only", name).returncode, 1)
        self.fake_state(fail=[])

    def person(self, repository, change, message):
        """Another person pushes one commit: `change(folder)` works in docs/specs of a new clone."""
        tree = self.tmp / f"person-{len(list(self.tmp.glob('person-*')))}"
        self.git("clone", "-q", str(self.bare(repository)), str(tree))
        change(tree / "docs" / "specs")
        self.git("add", "-A", cwd=tree)
        self.git("commit", "-q", "-m", message, cwd=tree)
        self.git("push", "-q", "origin", "HEAD", cwd=tree)


class PlanReaders(ReadersBase):
    """Contract 12.54: the whole plan goes only to a repository whose readers can all read the plan."""

    def test_only_the_private_repository_gets_the_copy(self):
        dry = self.ok(*self.ARGS)
        self.assertEqual([(r["name"], r["state"], r["copy"]) for r in dry["repositories"]],
                         [(name, "create", name == "vault-core") for name in self.ALL])
        self.assertEqual(dry["warnings"], [self.STAFF, self.WEB, self.DOCS])
        self.run_all(done=self.ALL, warnings=[self.STAFF, self.WEB, self.DOCS])
        self.assertEqual(self.with_copy(), ["vault-core"])
        self.assertEqual(self.files(self.KIT_REPO), [
            "README.md", f"docs/specs/{FEATURES[0]}", f"docs/specs/{KIT}", "docs/specs/planning.json",
            "docs/specs/spec.md"])
        self.assertEqual(self.idea()["copies"], dict.fromkeys(self.ALL, self.head()))
        self.run_all(skipped=self.ALL)

    def test_the_first_commit_of_a_public_repository_names_nothing_private(self):
        self.run_all(done=self.ALL, warnings=[self.STAFF, self.WEB, self.DOCS])
        self.names_nothing_private(self.KIT_REPO, "acme/docs-site")

    def test_the_whole_spec_of_a_public_repository(self):
        self.ok(*self.RUN)
        sha, today = self.head(), datetime.datetime.now(datetime.timezone.utc).strftime("%Y-%m-%d")
        self.assertEqual(self.show(self.KIT_REPO, "docs/specs/spec.md"), f"""---
name: web-kit
slug: web-kit
repo: acme/web-kit
status: draft
spec_version: 2
created: {today}
approved: null
html_generated: null
branch_model: trunk
visibility: public
parent: {{idea: inventory, commit: {sha}}}
features:
  - id: foundation
    file: features/00-foundation.md
  - id: kit
    file: features/03-kit.md
---

# web-kit

## Overview

Draws each control.

This repository is one part of a larger plan. The main plan is not in this repository, because more people can read this repository than the plan.

## Terms

The terms of the main plan are not copied. Add the terms that this repository needs.

## Architecture & stack

TypeScript

## Needs from other repositories

- `docs-site` (acme/docs-site): the examples
- Others are not named here.

## Needed by other repositories

- `docs-site` (acme/docs-site): the pictures
- Others are not named here.

## Changelog

- {today}: Seeded from the main plan at commit {sha[:7]}.
""")
        self.assertEqual(self.show(self.KIT_REPO, f"docs/specs/{KIT}"),
                         "---\nid: kit\n---\n\nShared with other repositories of the plan. This repository builds only "
                         "its own part.\n\n## Purpose\n\nThe kit.\n")
        # An internal repository names the public one, and a list without a gap has no last line.
        staff = self.show("acme/staff-desk", "docs/specs/spec.md")
        self.assertIn("\n## Needs from other repositories\n\n- `web-kit` (acme/web-kit): the icons\n"
                      "- Others are not named here.\n\n## Needed by other repositories\n\nNone.\n", staff)
        self.assertIn("\nShared with: web-kit. This repository builds only its own part.\n",
                      self.show("acme/staff-desk", f"docs/specs/{KIT}"))
        docs = self.show("acme/docs-site", "docs/specs/spec.md")
        self.assertIn("\n## Needs from other repositories\n\n- `web-kit` (acme/web-kit): the pictures\n\n", docs)

    def test_a_list_with_only_private_names(self):
        entries = open_layout()[:3]
        entries[2]["needs"] = entries[2]["needs"][:1]
        self.write_layout(entries)
        self.ok(*self.RUN)
        self.assertIn("\n## Needs from other repositories\n\n- Others are not named here.\n\n"
                      "## Needed by other repositories\n\n- Others are not named here.\n\n",
                      self.show(self.KIT_REPO, "docs/specs/spec.md"))

    def test_the_state_of_the_plan_without_the_copy(self):
        self.ok(*self.RUN)
        clone = self.tmp / "data" / "acme" / "web-kit"

        def plan_state(command):
            r = subprocess.run([sys.executable, "-B", str(PLAN_STATE), command, "--path", str(clone)],
                               capture_output=True, text=True, env=self.env)
            self.assertEqual((r.returncode, r.stderr), (0, ""))
            return json.loads(r.stdout)

        state = plan_state("show")
        at = state["updatedAt"]
        self.assertEqual(state, {
            "version": 1, "skill": "project-planner", "stage": "survey", "waitingFor": None, "questions": [],
            "specCommit": None, "updatedAt": at, "next": self.ALONE})
        self.assertEqual(plan_state("resume"), {"text": (
            "The plan is at the stage survey. The skill project-planner looks at the repository before it asks "
            "the operator.\nThe plan waits for nothing.\nOpen questions: 0.\nAnswers so far: 0.\n"
            f"Next step: {self.ALONE}\nThis state was written at {at}.\n"
            "The spec changed after this state was written.")})

    def one_visibility(self, value, *retired):
        self.write_layout([dict(entry, visibility=value) for entry in open_layout()] + list(retired))

    def test_a_plan_with_only_public_repositories(self):
        self.one_visibility("public")
        self.assertEqual([r["copy"] for r in self.ok(*self.ARGS)["repositories"]], [False] * 4)
        self.assertEqual(self.ok(*self.RUN)["done"], self.ALL)
        self.assertEqual(self.with_copy(), [])
        self.assertIn("\nShared with: staff-desk. This", self.show(self.KIT_REPO, f"docs/specs/{KIT}"))

    def test_a_plan_with_only_internal_repositories(self):
        self.one_visibility("internal")
        self.assertEqual([r["copy"] for r in self.ok(*self.ARGS)["repositories"]], [True] * 4)
        self.run_all(done=self.ALL)
        self.assertEqual(self.with_copy(), self.ALL)
        self.assertIn(f'is one part of the plan "{PLAN_NAME}"', self.show(self.KIT_REPO, "docs/specs/spec.md"))

    def test_a_retired_or_mirrored_entry_counts_as_private(self):
        for more in ({"retired": True}, {"visibility": "mirrored"}):
            with self.subTest(more=more):
                self.one_visibility("internal", {"name": "old-vault", "owner": "acme", **more})
                self.assertEqual([r["copy"] for r in self.ok(*self.ARGS)["repositories"]],
                                 [False] * 4 + [None if "retired" in more else True])

    def test_a_project_that_became_public_loses_the_copy(self):
        self.ok(*self.RUN)
        old = self.head()
        staff = [self.NAMES_LEFT.format("vault-core", "acme/staff-desk")]       # the internal one, contract 12.57
        for value, names in (("public", staff), ("internal", [])):
            with self.subTest(value=value):
                self.visibility("acme/vault-core", value)
                self.new_plan(f"A start for {value}.")
                before = self.files("acme/vault-core")
                dry = self.ok(*self.ARGS)
                self.assertEqual([(r["state"], r["copy"]) for r in dry["repositories"]], [("project", False)] * 4)
                self.assertEqual(dry["warnings"], [])
                self.run_all(updated=["vault-core"], skipped=self.ALL[1:],
                             warnings=[self.REMOVED.format("vault-core", value), *names])
                self.assertEqual(self.messages("acme/vault-core")[0],
                                 f"spec: remove the main plan of inventory, this repository is {value} [skip ci]")
                self.assertEqual(self.files("acme/vault-core"),
                                 [f for f in before if not f.startswith("docs/specs/program/")])
                sha = self.head()
                self.assertNotEqual(sha, old)
                self.assertEqual((self.idea()["status"], self.idea()["handedOffCommit"], self.idea()["copies"]),
                                 ("handed-off", sha, dict.fromkeys(self.ALL, sha)))
                self.run_all(skipped=self.ALL, warnings=names)      # no commit, and no warning on the removal
                self.visibility("acme/vault-core", "private")       # a private one gets the copy again
                self.run_all(updated=["vault-core"], skipped=self.ALL[1:])
                self.assertEqual(self.with_copy(), ["vault-core"])

    def test_the_copy_is_removed_from_dev(self):
        self.ok(*self.RUN)
        self.git("branch", "dev", cwd=self.bare("acme/vault-core"))
        self.visibility("acme/vault-core", "public")
        self.new_plan()
        on_main = self.ON_DEFAULT.format("vault-core", "main", "public", "merge dev into main")
        names = self.NAMES_LEFT.format("vault-core", "acme/staff-desk")
        self.run_all(updated=["vault-core"], skipped=self.ALL[1:],
                     warnings=[self.REMOVED.format("vault-core", "public"), on_main, names])
        self.assertEqual(self.plan_files("acme/vault-core", "dev"), [])
        self.assertEqual(len(self.messages("acme/vault-core", "main")), 2)
        for _ in range(2):              # each run says it while main has the folder
            self.run_all(skipped=self.ALL, warnings=[on_main, names])
        bare = self.bare("acme/vault-core")
        merge = self.git("commit-tree", "-p", "main", "-p", "dev", "-m", "merge", "dev^{tree}", cwd=bare).strip()
        self.git("update-ref", "refs/heads/main", merge, cwd=bare)
        self.run_all(skipped=self.ALL, warnings=[names])

    def test_the_copy_is_only_on_the_default_branch(self):
        self.ok(*self.RUN)
        bare = self.bare("acme/vault-core")
        self.git("branch", "-m", "main", "live", cwd=bare)
        self.git("branch", "dev", "live~1", cwd=bare)
        self.visibility("acme/vault-core", "internal")
        before = self.git("for-each-ref", cwd=bare)
        for _ in range(2):
            self.run_all(skipped=self.ALL, warnings=[
                self.ON_DEFAULT.format("vault-core", "live", "internal", "remove docs/specs/program/ there")])
        self.assertEqual(self.git("for-each-ref", cwd=bare), before)

    def test_a_merge_of_dev_would_not_remove_the_copy(self):
        """The default branch got the copy in its own commit, as after a squash merge."""
        self.ok(*self.RUN)
        bare = self.bare("acme/vault-core")
        self.git("branch", "dev", cwd=bare)
        squash = self.git("commit-tree", "-p", "main~1", "-m", "squash", "main^{tree}", cwd=bare).strip()
        self.git("update-ref", "refs/heads/main", squash, cwd=bare)
        self.visibility("acme/vault-core", "public")
        self.run_all(updated=["vault-core"], skipped=self.ALL[1:], warnings=[
            self.REMOVED.format("vault-core", "public"),
            self.ON_DEFAULT.format("vault-core", "main", "public", "remove docs/specs/program/ there"),
            self.NAMES_LEFT.format("vault-core", "acme/staff-desk")])

    def test_a_private_project_with_dev_gives_no_warning_on_the_default_branch(self):
        self.ok(*self.RUN)
        self.git("branch", "dev", cwd=self.bare("acme/vault-core"))
        self.new_plan()
        self.run_all(updated=["vault-core"], skipped=self.ALL[1:])

    def test_a_project_that_left_the_layout_loses_the_copy_too(self):
        self.ok(*self.RUN)
        self.visibility("acme/vault-core", "public")
        self.write_layout([dict(entry, needs=[]) for entry in open_layout()[1:]])
        self.edit_registry(lambda data: data["ideas"][0].update(status="approved"))
        # A project without an entry counts as private, so the internal repository gets no copy (contract 12.57).
        self.run_all(updated=["vault-core"], skipped=self.ALL[1:],
                     warnings=[self.REMOVED.format("vault-core", "public"),
                               self.NAMES_LEFT.format("vault-core", "acme/staff-desk")])
        self.assertEqual(self.with_copy(), [])

    def test_a_project_that_becomes_public_after_the_dry_run(self):
        self.ok(*self.RUN)
        self.new_plan()
        self.views("acme/vault-core", "private", "public")
        self.run_all(updated=["vault-core"], skipped=self.ALL[1:],
                     warnings=[self.REMOVED.format("vault-core", "public"),
                               self.NAMES_LEFT.format("vault-core", "acme/staff-desk")])
        self.assertEqual(self.with_copy(), [])

    def test_a_visibility_of_a_project_that_cannot_be_read(self):
        self.ok(*self.RUN)
        self.new_plan()
        reason = "cannot read the repository acme/vault-core: gh failed: gh: HTTP 502"
        before = self.messages("acme/vault-core")
        self.views("acme/vault-core", None)
        entry = self.ok(*self.ARGS)["repositories"][0]
        self.assertEqual((entry["state"], entry["reason"], entry["copy"]), ("refused", reason, False))
        snapshot = self.snapshot()
        self.assertEqual(self.refused(*self.RUN), f"projects.py: vault-core: {reason}\n")
        self.assertEqual(self.snapshot(), snapshot)
        self.views("acme/vault-core", "private", None)          # it fails only at the push
        self.fails_after("vault-core", reason, 0, total=4, status="approved", projects=self.ALL)
        self.assertEqual(self.messages("acme/vault-core"), before)
        self.views("acme/vault-core", "secret")
        self.assertEqual(self.ok(*self.ARGS)["repositories"][0]["reason"],
                         "cannot read the repository acme/vault-core: gh gave no known visibility")

    def test_a_new_repository_that_changes_before_the_push(self):
        self.empty("acme/vault-core", "private")
        self.views("acme/vault-core", "private", "public")
        self.fails_after("vault-core", "acme/vault-core is public, but the layout says private", 0, total=4,
                         status="approved", projects=[], warnings=[self.STAFF, self.WEB, self.DOCS])
        self.assertEqual(self.messages("acme/vault-core"), ["Initial commit"])
        self.views("acme/vault-core", "private", None)
        self.fails_after("vault-core", "cannot read the repository acme/vault-core: gh failed: gh: HTTP 502", 0,
                         total=4, status="approved", projects=[], warnings=[self.STAFF, self.WEB, self.DOCS])
        self.assertEqual(self.messages("acme/vault-core"), ["Initial commit"])

    def test_a_public_entry_whose_repository_is_public_only_at_the_push(self):
        self.empty(self.KIT_REPO, "private")
        self.views(self.KIT_REPO, "private", "public")
        self.run_all("--only", "web-kit", status="approved", projects=["web-kit"], done=["web-kit"], warnings=[self.WEB])
        self.assertEqual(self.with_copy(), [])

    def test_a_public_entry_that_is_private_at_the_push(self):
        self.empty(self.KIT_REPO, "public")
        self.views(self.KIT_REPO, "public", "private")
        self.run_all("--only", "web-kit", status="approved", projects=["web-kit"], done=["web-kit"], warnings=[
            self.WEB.replace("the repository is public", "the layout says that the repository is public")])
        self.assertEqual(self.with_copy(), [])

    def stop_with_the_seed(self):
        """A run before 12.57 pushed the seed with the copy into a private repository, and it became public."""
        self.empty(self.KIT_REPO, "private")
        self.fails_at_the_registration("web-kit")

        def change(specs):
            (specs / "program").mkdir()
            (specs / "program" / "README.md").write_text("The copy.\n")
            spec = specs / "spec.md"
            spec.write_text(spec.read_text().replace(self.HIDDEN, self.VAULT, 1))

        self.person(self.KIT_REPO, change, f"spec: seed from inventory at {self.head()[:7]}")
        self.assertEqual(self.with_copy(), ["web-kit"])
        self.assertIn(self.VAULT, self.show(self.KIT_REPO, "docs/specs/spec.md"))
        self.visibility(self.KIT_REPO, "public")

    def test_a_seed_with_the_copy_is_replaced_when_the_repository_became_public(self):
        self.stop_with_the_seed()
        self.run_all("--only", "web-kit", status="approved", projects=["web-kit"], done=["web-kit"],
                     warnings=[self.WEB, self.REPLACED.format("web-kit", "public")])
        self.assertEqual(self.with_copy(), [])
        self.assertNotIn("vault-core", self.show(self.KIT_REPO, "docs/specs/spec.md"))

    def test_a_replaced_seed_whose_old_spec_stays_on_dev(self):
        self.stop_with_the_seed()
        self.git("branch", "dev", cwd=self.bare(self.KIT_REPO))
        self.run_all("--only", "web-kit", status="approved", projects=["web-kit"], done=["web-kit"], warnings=[
            self.WEB, self.REMOVED.format("web-kit", "public"), self.NAMES_LEFT.format("web-kit", "acme/vault-core")])
        self.assertEqual(self.plan_files(self.KIT_REPO, "dev"), [])
        self.assertIn(self.VAULT, self.show(self.KIT_REPO, "docs/specs/spec.md", "dev"))

    def test_a_replaced_seed_and_a_dev_branch_without_a_spec(self):
        self.stop_with_the_seed()
        bare = self.bare(self.KIT_REPO)
        first = self.git("rev-list", "--max-parents=0", "main", cwd=bare).strip()
        self.git("branch", "dev", first, cwd=bare)
        out = self.ok(*self.RUN, "--only", "web-kit")
        self.assertIn(self.REPLACED.format("web-kit", "public"), out["warnings"])

    def test_a_later_failure_does_not_lose_the_warning_on_the_removal(self):
        self.stop_with_the_seed()
        self.fake_state(fail=["boards create if-web-kit"])
        out = json.loads(self.cli(*self.RUN, "--only", "web-kit").stdout)
        self.assertEqual((out["failed"]["name"], out["warnings"]),
                         ("web-kit", [self.WEB, self.REPLACED.format("web-kit", "public")]))
        self.assertEqual(self.with_copy(), [])
        self.fake_state(fail=[])
        self.run_all("--only", "web-kit", status="approved", projects=["web-kit"], done=["web-kit"],
                     warnings=[self.WEB])

    def test_later_commits_keep_the_files_but_not_the_copy(self):
        self.stop_with_the_seed()
        bare = self.bare(self.KIT_REPO)
        work = self.git("commit-tree", "-p", "main", "-m", "work", "main^{tree}", cwd=bare).strip()
        self.git("update-ref", "refs/heads/main", work, cwd=bare)
        spec = self.show(self.KIT_REPO, "docs/specs/spec.md")
        self.run_all("--only", "web-kit", status="approved", projects=["web-kit"], done=["web-kit"], warnings=[
            self.WEB, "web-kit: the repository has commits after its first plan, so docs/specs/spec.md and features/ "
            "stay as they are; compare them with the main plan", self.REMOVED.format("web-kit", "public"),
            self.NAMES_LEFT.format("web-kit", "acme/vault-core")])
        self.assertEqual(self.with_copy(), [])
        self.assertEqual(self.show(self.KIT_REPO, "docs/specs/spec.md"), spec)

    def test_a_new_project_with_the_copy_on_the_default_branch_and_on_dev(self):
        self.stop_with_the_seed()
        bare = self.bare(self.KIT_REPO)
        self.git("branch", "dev", cwd=bare)
        work = self.git("commit-tree", "-p", "main", "-m", "work", "main^{tree}", cwd=bare).strip()
        self.git("update-ref", "refs/heads/main", work, cwd=bare)
        self.run_all("--only", "web-kit", status="approved", projects=["web-kit"], done=["web-kit"], warnings=[
            self.WEB, "web-kit: the repository has commits after its first plan, so docs/specs/spec.md and features/ "
            "stay as they are; compare them with the main plan", self.REMOVED.format("web-kit", "public"),
            self.ON_DEFAULT.format("web-kit", "main", "public", "merge dev into main"),
            self.NAMES_LEFT.format("web-kit", "acme/vault-core")])

    def test_a_dev_branch_with_an_old_seed_and_no_copy_gives_the_warning(self):
        self.fails_at_the_registration("web-kit")
        self.git("branch", "dev", cwd=self.bare(self.KIT_REPO))
        self.new_plan()
        self.run_all("--only", "web-kit", status="approved", projects=["web-kit"], done=["web-kit"], warnings=[
            self.WEB, "web-kit: the repository has commits after its first plan, so docs/specs/spec.md and features/ "
            "stay as they are; compare them with the main plan"])


def by_layout(text):
    """The text of a warning when the layout, and not GitHub, makes the repository that open (contract 12.57)."""
    return text.replace("the repository is ", "the layout says that the repository is ", 1)


class MoreOpen(ReadersBase):
    """Contract 12.57: the more open one of the layout and GitHub decides."""

    def first_commit(self, name, warnings):
        """The repository is there, empty and private, and the layout says more."""
        self.empty(f"acme/{name}", "private")
        dry = self.ok(*self.ARGS)
        entry = next(r for r in dry["repositories"] if r["name"] == name)
        self.assertEqual((entry["state"], entry["reason"], entry["copy"]), ("empty", None, False))
        self.assertEqual(dry["warnings"], warnings)
        self.run_all(done=self.ALL, warnings=warnings)
        self.assertEqual(self.with_copy(), ["vault-core"])
        self.run_all(skipped=self.ALL)

    def test_the_first_commit_of_a_public_entry(self):
        self.assertEqual(by_layout(self.WEB), (
            "web-kit: the layout says that the repository is public, so it gets no copy of the main plan; everyone who "
            "can read the repository can read these files of the plan: features/00-foundation.md, features/03-kit.md"))
        self.first_commit("web-kit", [self.STAFF, by_layout(self.WEB), self.DOCS])
        self.names_nothing_private(self.KIT_REPO)

    def test_the_first_commit_of_an_internal_entry(self):
        self.first_commit("staff-desk", [by_layout(self.STAFF), self.WEB, self.DOCS])
        spec = self.show("acme/staff-desk", "docs/specs/spec.md")
        self.assertNotIn("vault-core", spec)
        self.assertNotIn(PLAN_NAME, spec)

    def amended(self, name, value, names, dev=False):
        """A private project with the copy. The amendment says `value` in the layout; GitHub stays private."""
        self.write_layout([dict(entry, visibility="private") if entry["name"] == name else entry
                           for entry in open_layout()])
        self.ok(*self.RUN)
        self.assertEqual(self.with_copy(), [n for n in self.ALL if n in ("vault-core", name)])
        bare = self.bare(f"acme/{name}")
        if dev:
            self.git("branch", "dev", cwd=bare)
        self.write_layout(open_layout())
        self.new_plan()
        dry = self.ok(*self.ARGS)
        self.assertEqual([(r["state"], r["copy"]) for r in dry["repositories"]],
                         [("project", n == "vault-core") for n in self.ALL])
        rest = [n for n in self.ALL[1:] if n != name]
        left = [self.NAMES_LEFT.format(name, names)]
        if dev:
            left.insert(0, f"{name}: the branch main still holds the copy of the main plan, and the layout says that the "
                           f"repository is {value}; merge dev into main")
        self.run_all(updated=["vault-core", name], skipped=rest, warnings=[
            f"{name}: the copy of the main plan was removed, because the layout says that the repository is {value}; "
            "its older commits still hold it, and docs/specs/spec.md can still tell of the main plan, so read it", *left])
        ref = "dev" if dev else "main"
        self.assertEqual(self.messages(f"acme/{name}", ref)[0],
                         f"spec: remove the main plan of inventory, the layout says {value} [skip ci]")
        self.assertEqual(self.plan_files(f"acme/{name}", ref), [])
        head = self.git("rev-parse", ref, cwd=bare)
        self.new_plan("One more start.")
        self.run_all(updated=["vault-core"], skipped=self.ALL[1:], warnings=left)
        self.assertEqual(self.git("rev-parse", ref, cwd=bare), head)

    def test_a_project_whose_entry_becomes_public(self):
        self.amended("web-kit", "public", "acme/vault-core, acme/staff-desk")

    def test_a_project_whose_entry_becomes_public_and_has_dev(self):
        self.amended("web-kit", "public", "acme/vault-core, acme/staff-desk", dev=True)

    def test_a_project_whose_entry_becomes_internal(self):
        self.amended("staff-desk", "internal", "acme/vault-core")

    def without_the_vault(self):
        """The approved change deletes the private entry from the layout."""
        self.write_layout([dict(entry, needs=[need for need in entry["needs"] if need["from"] != "vault-core"])
                           for entry in open_layout()[1:]])
        self.edit_registry(lambda data: data["ideas"][0].update(status="approved"))

    def staff_gets_no_copy(self):
        staff = self.ok(*self.ARGS)["repositories"][0]
        self.assertEqual((staff["name"], staff["copy"]), ("staff-desk", False))
        self.ok(*self.RUN)
        self.assertEqual(self.with_copy(), ["vault-core"])

    def test_a_deleted_private_entry_with_a_project(self):
        self.ok(*self.RUN)
        self.without_the_vault()
        self.staff_gets_no_copy()

    def test_a_deleted_private_entry_whose_project_was_removed(self):
        self.ok(*self.RUN)
        self.ok("remove", "--slug", "vault-core")
        self.edit_registry(lambda data: data["ideas"][0].update(projects=self.ALL[1:]))
        self.assertIn("vault-core", self.idea()["copies"])
        self.without_the_vault()
        self.staff_gets_no_copy()

    def test_a_deleted_private_entry_of_which_only_the_slug_is_left(self):
        self.ok(*self.RUN)
        self.ok("remove", "--slug", "vault-core")
        self.edit_registry(lambda data: data["ideas"][0].update(projects=self.ALL, copies={}))
        self.without_the_vault()
        self.staff_gets_no_copy()

    def test_a_private_entry_that_the_operator_makes_internal(self):
        self.ok(*self.RUN)
        entries = open_layout()
        entries[0]["visibility"] = "internal"
        self.write_layout(entries)
        self.edit_registry(lambda data: data["ideas"][0].update(status="approved"))
        self.run_all(updated=self.ALL[:2], skipped=self.ALL[2:])
        self.assertEqual(self.with_copy(), self.ALL[:2])


class EarlierBase(ReadersBase, AmendBase):
    """The plan of `open_layout`, approved with the commands."""

    # What the seed of `staff-desk` must not tell. Its own name and its own feature files are not here.
    PRIVATE = ["vault-core", "the safe door", "the safe API", "the buttons", "The stock.", "What is on the shelf",
               "Count the stock", "The whole plan", "Costs"]

    def setUp(self):
        super().setUp()

        def before_the_approval(data):
            data["ideas"][0].update(room="room-1", members=["if-pm"], stage="plan", status="planning")
            del data["ideas"][0]["approvedCommit"]

        self.edit_registry(before_the_approval)
        self.set_spec_status("approved", "review")
        self.first = self.approve()

    def approve(self):
        commit = self.ok("idea", "approve", "--slug", "inventory")["commit"]
        self.set_spec_status("review", "approved")
        return commit

    def amend(self, entries):
        """The operator approves a plan with these entries. Returns its commit."""
        self.ok("idea", "amend", "--slug", "inventory", "--text", "Change the repositories.")
        self.set_spec_status("approved", "review")
        write_plan_layout(self.folder, entries)
        self.commit(approve=False)
        return self.approve()

    def without_the_vault(self):
        return [dict(entry, needs=[need for need in entry["needs"] if need["from"] != "vault-core"])
                for entry in open_layout()[1:]]

    def copies(self):
        """{name: the key `copy`} of the dry run."""
        return {r["name"]: r["copy"] for r in self.ok(*self.ARGS)["repositories"]}

    def tells_nothing(self, repository):
        self.assertEqual(self.plan_files(repository), [])
        plans = self.git("log", "-p", "--format=", cwd=self.folder).lower()
        texts = [self.git("log", "--format=%B", cwd=self.bare(repository)),
                 *(name + "\n" + self.show(repository, name) for name in self.files(repository))]
        for word in self.PRIVATE:
            with self.subTest(repository=repository, word=word):
                self.assertIn(word.lower(), plans)          # so the search can find it
                self.assertNotIn(word.lower(), "\n".join(texts).lower())


class EarlierPlans(EarlierBase):
    """Contract 12.59: a private entry of an earlier approved plan counts as private after it is deleted."""

    def test_a_seeded_repository_that_was_never_registered(self):
        self.fails_at_the_registration("vault-core")
        self.assertEqual(self.with_copy(), ["vault-core"])
        self.assertEqual((self.idea()["projects"], self.idea().get("copies")), ([], None))
        self.amend(self.without_the_vault())
        self.assertEqual(self.copies(), {"staff-desk": False, "web-kit": False, "docs-site": False})
        self.run_all(projects=self.ALL[1:], done=self.ALL[1:], warnings=[self.STAFF, self.WEB, self.DOCS])
        self.assertEqual(self.with_copy(), ["vault-core"])
        self.tells_nothing("acme/staff-desk")

    def test_an_entry_that_was_deleted_before_any_hand_off(self):
        second = self.amend(self.without_the_vault())
        self.assertEqual(self.idea()["approvedCommits"], [self.first, second])
        self.assertEqual(self.copies(), {"staff-desk": False, "web-kit": False, "docs-site": False})
        self.run_all(projects=self.ALL[1:], done=self.ALL[1:], warnings=[self.STAFF, self.WEB, self.DOCS])
        self.assertEqual(self.with_copy(), [])
        self.tells_nothing("acme/staff-desk")

    def test_a_new_internal_entry_with_the_name_of_a_removed_project(self):
        self.ok(*self.RUN)
        self.ok("remove", "--slug", "vault-core")
        clone = self.tmp / "data" / "acme" / "vault-core"
        clone.rename(self.tmp / "old-clone")
        self.amend([{"name": "vault-core", "repository": "acme/open-door", "visibility": "internal"},
                    *self.without_the_vault()])
        self.assertEqual(self.copies(), dict.fromkeys(self.ALL, False))
        self.assertEqual(self.ok(*self.RUN)["done"], ["vault-core"])
        self.assertEqual(self.plan_files("acme/open-door"), [])
        self.assertEqual(self.with_copy(), ["vault-core"])      # the old private repository
        self.tells_nothing("acme/staff-desk")

    def test_a_later_amendment_does_not_forget_the_entry(self):
        self.amend(self.without_the_vault())
        self.amend([dict(entry, purpose="Another purpose.") for entry in self.without_the_vault()])
        self.assertEqual(self.copies(), {"staff-desk": False, "web-kit": False, "docs-site": False})

    def test_each_place_that_names_a_commit_is_read(self):
        """An entry of the version before has no list."""
        second = self.amend(self.without_the_vault())
        for keys, copy in (({"approvedCommits": [self.first]}, False), ({"handedOffCommit": self.first}, False),
                           ({"copies": {"web-kit": self.first}}, False), ({"handedOffCommit": second}, True)):
            def change(data, keys=keys):
                for key in ("approvedCommits", "handedOffCommit", "copies"):
                    data["ideas"][0].pop(key, None)
                data["ideas"][0].update(keys)

            with self.subTest(keys=keys):
                self.edit_registry(change)
                self.assertEqual(self.copies()["staff-desk"], copy)

    def test_an_entry_that_the_operator_makes_internal(self):
        entries = open_layout()
        entries[0]["visibility"] = "internal"
        self.amend(entries)
        self.assertEqual(self.copies(), {"vault-core": True, "staff-desk": True, "web-kit": False, "docs-site": False})
        self.run_all(done=self.ALL, warnings=[self.WEB, self.DOCS])
        self.assertEqual(self.with_copy(), self.ALL[:2])

    def unreadable(self):
        """Commits whose layout cannot be read: it is not there, or it is not JSON."""
        layout = self.folder / "docs" / "specs" / "repositories.json"
        text = layout.read_text()
        layout.write_text("{")
        self.commit(approve=False)
        broken = self.head()
        layout.write_text(text)
        self.commit(approve=False)
        return "0" * 40, broken

    def test_a_commit_that_cannot_be_read_closes_the_copy_for_internal_repositories(self):
        only_open = self.amend(self.without_the_vault())
        self.edit_registry(lambda data: data["ideas"][0].update(approvedCommits=[only_open]))
        self.assertTrue(self.copies()["staff-desk"])
        for commit in (*self.unreadable(), "main", only_open[:12]):
            with self.subTest(commit=commit):
                self.edit_registry(lambda data: data["ideas"][0].update(approvedCommits=[commit, only_open]))
                self.assertEqual(self.copies(), {"staff-desk": False, "web-kit": False, "docs-site": False})
        self.run_all(projects=self.ALL[1:], done=self.ALL[1:], warnings=[self.STAFF, self.WEB, self.DOCS])
        self.assertEqual(self.with_copy(), [])

    def test_a_commit_that_cannot_be_read_stops_nothing_else(self):
        commits = [*self.unreadable(), self.first]
        self.edit_registry(lambda data: data["ideas"][0].update(approvedCommits=commits))
        self.assertEqual(self.copies(), {"vault-core": True, "staff-desk": False, "web-kit": False, "docs-site": False})
        self.run_all(done=self.ALL, warnings=[self.STAFF, self.WEB, self.DOCS])
        self.assertEqual(self.with_copy(), ["vault-core"])

    def test_what_counts_in_an_earlier_layout(self):
        script = load("projects_for_earlier_layouts", projects_tests.SCRIPT)
        present = [{"name": "a", "repository": "acme/a"}, {"name": "b", "repository": "acme/b"}]

        def no_owner():
            raise script.RemoteError("gh failed")

        for listed, private in (
                ([{"name": "a", "owner": "acme", "visibility": "private"}], False),
                ([{"name": "a", "repository": "Acme/A", "visibility": "mirrored"}], False),
                ([{"name": "a"}], False),                                       # the owner of a new repository
                ([{"name": "x", "visibility": "internal"}, {"name": "y", "visibility": "public"}], False),
                ([{"name": "a", "repository": "acme/b", "visibility": "private"}], True),
                ([{"name": "x", "repository": "acme/a", "visibility": "private"}], True),
                ([{"name": "a", "owner": "other"}], True),
                ([{"name": "x", "visibility": "mirrored"}], True),
                ([{"name": "x"}], True),
                ([{"name": "x", "visibility": "secret"}], True),
                ([{"name": "x", "visibility": "private", "retired": True}], True),
                ([{"visibility": "private"}], True),
                (["x"], True), ([], True), ("x", True)):
            with self.subTest(listed=listed):
                for layout in (listed, {"repositories": listed}):
                    self.assertEqual(script.had_private(json.dumps(layout).encode(), present, lambda: "acme"), private)
        self.assertTrue(script.had_private(None, present, lambda: "acme"))
        self.assertTrue(script.had_private(b'[{"name": "a"}]', present, no_owner))


class AddedAgain(EarlierBase):
    """Contract 12.61: `idea add` takes over a folder, and the earlier layouts still count."""

    def write_entries(self, entries):
        write_plan_layout(self.folder, entries)
        self.commit(approve=False)

    def approved_refs(self):
        return self.git("for-each-ref", "--format=%(refname)", "refs/issue-flow", cwd=self.folder).splitlines()

    def without_approved_refs(self):
        """The folder is one of an older version, which wrote no refs."""
        self.assertNotEqual(self.approved_refs(), [])
        for ref in self.approved_refs():
            self.git("update-ref", "-d", ref, cwd=self.folder)

    def only_plan(self, entries):
        """The operator approves these entries, and no ref reaches a layout from before them."""
        self.git("checkout", "-q", "--orphan", "fresh", cwd=self.folder)
        self.write_entries(entries)
        self.git("branch", "-M", "main", cwd=self.folder)
        commit = self.amend(entries)
        self.without_approved_refs()
        return commit

    def remove_idea(self):
        self.ok("idea", "remove", "--slug", "inventory")

    def add_again(self, entries):
        """Remove the idea, add it again, and approve these entries. Returns the entry after `idea add`."""
        self.remove_idea()
        return self.add_removed(entries)

    def add_removed(self, entries):
        """Add the removed idea again, and approve these entries. Returns the entry after `idea add`."""
        for profile in ("if-pm", "if-product"):
            (self.home / "profiles" / profile).mkdir(parents=True, exist_ok=True)
        added = self.ok("idea", "add", "--client", "acme", "--slug", "inventory", "--name", PLAN_NAME,
                        "--members", "if-pm,if-product")
        self.assertEqual((added["created"]["folder"], added["idea"]["path"]), (False, str(self.folder)))
        (self.folder / "questions.json").write_text('{"version": 1, "questions": []}\n')
        self.set_spec_status("approved", "review")
        self.ok("idea", "plan", "--slug", "inventory")
        self.write_entries(entries)
        self.approve()
        return added["idea"]

    def test_a_private_entry_that_was_deleted_after_the_idea_was_added_again(self):
        """The four steps of issue #113. No hand-off ran before, so no project names the private repository."""
        self.only_plan(open_layout())
        self.add_again(self.without_the_vault())
        self.assertEqual(self.copies(), {"staff-desk": False, "web-kit": False, "docs-site": False})
        self.run_all(projects=self.ALL[1:], done=self.ALL[1:], warnings=[self.STAFF, self.WEB, self.DOCS])
        self.assertEqual(self.with_copy(), [])
        self.tells_nothing("acme/staff-desk")

    def hidden_plan(self, *steps):
        """These steps remove the idea and hide the approved private entry. The internal repository gets no copy."""
        for step in steps:
            step()
        self.assertEqual(self.git("branch", "--contains", self.first, cwd=self.folder), "")
        self.assertTrue((self.folder / "docs" / "specs" / FEATURES[1]).exists())     # deleted after `idea add`
        entry = self.add_removed(self.without_the_vault())
        self.assertFalse((self.folder / "docs" / "specs" / FEATURES[1]).exists())
        self.assertEqual(self.copies(), {"staff-desk": False, "web-kit": False, "docs-site": False})
        self.run_all(projects=self.ALL[1:], done=self.ALL[1:], warnings=[self.STAFF, self.WEB, self.DOCS])
        self.assertEqual(self.with_copy(), [])
        self.tells_nothing("acme/staff-desk")
        return entry

    def untrack_the_layout(self):
        """A commit without the layout. The file stays on the disk, so the next commit has it again."""
        self.git("rm", "-q", "--cached", "docs/specs/repositories.json", cwd=self.folder)
        self.git("commit", "-q", "-m", "no layout", cwd=self.folder)

    def rewrite_history(self):
        """No branch has the approved commit any more, and its ref still has it."""
        self.git("checkout", "-q", "--orphan", "fresh", cwd=self.folder)
        self.untrack_the_layout()
        self.git("branch", "-M", "main", cwd=self.folder)
        self.assertEqual(self.approved_refs(), [f"refs/issue-flow/approved/{self.first}"])

    def graft(self):
        """The folder has no refs, and `.git/info/grafts` hides the approved commit from the branch."""
        self.without_approved_refs()
        self.untrack_the_layout()
        (self.folder / ".git" / "info" / "grafts").write_text(f"{self.head()}\n")

    def finds_the_approved_layout(self, *steps):
        self.assertEqual(self.hidden_plan(*steps)["earlierLayouts"][0], self.git(
            "log", "-1", "--format=%H", self.first, "--", "docs/specs/repositories.json", cwd=self.folder).strip())

    def test_an_approved_private_entry_after_a_rewritten_history(self):
        """Contract 12.64: the history is rewritten between `idea remove` and `idea add`."""
        self.finds_the_approved_layout(self.remove_idea, self.rewrite_history)

    def test_a_history_that_was_rewritten_before_the_idea_was_removed(self):
        self.finds_the_approved_layout(self.rewrite_history, self.remove_idea)

    def test_an_approved_private_entry_behind_a_graft(self):
        """Contract 12.64: the graft is written between `idea remove` and `idea add`."""
        self.hidden_plan(self.remove_idea, self.graft)

    def test_a_graft_that_was_written_before_the_idea_was_removed(self):
        self.hidden_plan(self.graft, self.remove_idea)

    def test_a_draft_that_nobody_approved_counts(self):
        self.only_plan(self.without_the_vault())
        self.write_entries(open_layout())
        self.add_again(self.without_the_vault())
        self.assertEqual(self.copies(), {"staff-desk": False, "web-kit": False, "docs-site": False})

    def test_a_history_without_a_private_entry_keeps_the_copy(self):
        self.only_plan(self.without_the_vault())
        entry = self.add_again([dict(e, purpose="Another purpose.") for e in self.without_the_vault()])
        self.assertEqual(len(entry["earlierLayouts"]), 1)
        self.assertEqual(self.copies(), {"staff-desk": True, "web-kit": False, "docs-site": False})
        self.run_all(projects=self.ALL[1:], done=self.ALL[1:], warnings=[self.WEB, self.DOCS])
        self.assertEqual(self.with_copy(), ["staff-desk"])

    def test_a_private_entry_that_is_internal_now_keeps_the_copy(self):
        self.only_plan(open_layout())
        entries = open_layout()
        entries[0]["visibility"] = "internal"
        self.add_again(entries)
        self.assertEqual(self.copies(), {"vault-core": True, "staff-desk": True, "web-kit": False, "docs-site": False})
        self.run_all(done=self.ALL, warnings=[self.WEB, self.DOCS])
        self.assertEqual(self.with_copy(), self.ALL[:2])

    def test_the_later_commands_do_not_change_the_list(self):
        first = self.only_plan(open_layout())
        listed = self.add_again(self.without_the_vault())["earlierLayouts"]
        self.assertEqual(self.git("show", f"{listed[0]}:docs/specs/repositories.json", cwd=self.folder),
                         self.git("show", f"{first}:docs/specs/repositories.json", cwd=self.folder))
        self.assertEqual(self.idea()["earlierLayouts"], listed)         # after `idea approve`
        self.ok(*self.RUN)
        self.assertEqual(self.idea()["earlierLayouts"], listed)
        self.ok("idea", "amend", "--slug", "inventory", "--text", "Change it.")
        self.assertEqual(self.idea()["earlierLayouts"], listed)
        self.ok("idea", "restart", "--slug", "inventory")
        self.assertEqual(self.idea()["earlierLayouts"], listed)


class PushAddress(ReadersBase):
    """Contract 12.59: a hand-off pushes only to the repository whose visibility it read."""

    ONLY = ("idea", "hand-off", "--slug", "inventory", "--only", "vault-core")
    MINE, OTHER = "acme/vault-core", "acme/other"

    def setUp(self):
        super().setUp()
        self.clone_path = self.tmp / "data" / "acme" / "vault-core"
        self.config = self.tmp / "gitconfig"
        self.plain = self.config.read_text()
        # These addresses are on the disk, too, so that a push that is not refused opens no connection.
        git = Path(self.env["ISSUE_FLOW_GIT_BIN"])
        more = {f"{self.github_root}/": "https://me:pa@ss/word@github.com/",
                f"{self.bare(self.MINE)}": "git@github.com:Acme/Vault-Core.git"}
        options = " ".join(f'-c "url.{path}.insteadOf={url}"' for path, url in more.items())
        git.write_text(git.read_text().replace("exec git -c ", f"exec git {options} -c "))
        self.env["GIT_SSH_COMMAND"] = "false"
        self.empty(self.OTHER, "public")

    def refs(self):
        return [self.git("for-each-ref", cwd=self.bare(name)) for name in (self.MINE, self.OTHER)
                if self.bare(name).exists()]

    def cases(self):
        """(lines of the git config, the address in the text)"""
        remote = '[remote "origin"]\n'
        yield remote + "\tpushurl = https://github.com/acme/other\n", "https://github.com/acme/other"
        yield (remote + "\tpushurl = https://me:pa@ss/word@github.com/acme/other.git\n",
               "https://github.com/acme/other.git")
        yield (remote + "\tpushurl = https://github.com/acme/vault-core\n\tpushurl = https://github.com/acme/other\n",
               "https://github.com/acme/other")
        yield (f'[url "{self.github_root}/acme/other"]\n\tpushInsteadOf = https://github.com/acme/vault-core\n',
               f"{self.github_root}/acme/other.git")
        yield ('[url "https://github.com/acme/other"]\n\tpushInsteadOf = https://github.com/acme/vault-core\n',
               "https://github.com/acme/other.git")
        # Contract 12.64: a token can stand in the query.
        yield remote + "\tpushurl = https://github.com/acme/other?access_token=secret\n", "https://github.com/acme/other"
        yield remote + '\tpushurl = "https://github.com/acme/other#secret"\n', "https://github.com/acme/other"

    def refused_for_each_address(self):
        before = self.refs()
        for lines, shown in self.cases():
            with self.subTest(lines=lines):
                self.config.write_text(self.plain + lines)
                r = self.cli(*self.ONLY)
                reason = (f"the clone at {self.clone_path} pushes origin to another address than it reads: {shown}; "
                          "remove remote.origin.pushurl first")
                self.assertEqual((r.returncode, r.stderr), (
                    1, f"projects.py: vault-core: {reason}; 0 of 1 repositories are done; run the same command again "
                       "to continue\n"))
                self.assertEqual(json.loads(r.stdout)["failed"], {"name": "vault-core", "reason": reason})
                self.assertEqual(self.refs(), before)
        self.config.write_text(self.plain)

    def test_a_seed(self):
        self.empty(self.MINE, "private")
        self.refused_for_each_address()
        self.assertEqual(self.ok(*self.ONLY)["done"], ["vault-core"])

    def test_a_copy(self):
        self.ok(*self.ONLY)
        self.new_plan()
        self.refused_for_each_address()
        self.assertEqual(self.ok(*self.ONLY)["updated"], ["vault-core"])

    def test_the_removal_of_a_copy(self):
        self.ok(*self.ONLY)
        self.visibility(self.MINE, "public")
        self.refused_for_each_address()
        self.assertEqual(self.ok(*self.ONLY)["updated"], ["vault-core"])
        self.assertEqual(self.plan_files(self.MINE), [])

    def test_an_ssh_address_of_the_same_repository_is_accepted(self):
        self.config.write_text(self.plain + '[remote "origin"]\n\tpushurl = git@github.com:Acme/Vault-Core.git\n')
        self.assertEqual(self.ok(*self.ONLY)["done"], ["vault-core"])
        self.new_plan()
        self.assertEqual(self.ok(*self.ONLY)["updated"], ["vault-core"])
        self.assertEqual(self.messages(self.MINE)[0], f"spec: main plan of inventory at {self.head()[:7]} [skip ci]")

    def test_which_addresses_name_one_repository(self):
        script = load("projects_for_addresses", projects_tests.SCRIPT)
        for one, other, same in (
                ("https://github.com/acme/web-kit.git", "ssh://git@github.com:22/Acme/Web-Kit", True),
                ("https://me:x@Git.Example/acme/web-kit/", "git@git.example:ACME/web-kit.git", True),
                ("/srv/acme/web-kit.git", "/srv/acme/web-kit.git", True),
                ("https://github.com/acme/web-kit", "https://git.example/acme/web-kit", False),
                ("https://github.com/acme/web-kit", "https://github.com/other/web-kit", False),
                ("https://git.example/a/acme/web-kit", "https://git.example/b/acme/web-kit", False),
                ("https://git.example/acme/web-kit?a", "https://git.example/acme/web-kit?b", False),
                ("/srv/acme/web-kit.git", "/srv/acme/web-kit", False),
                ("/srv/acme/web-kit", "/srv/Acme/web-kit", False),
                ("file:///srv/acme/web-kit", "/srv/acme/web-kit", False),
                ("https://github.com/acme/web-kit", "/srv/acme/web-kit", False)):
            with self.subTest(one=one, other=other):
                self.assertEqual(script.names_one_repository(one, other), same)
                self.assertEqual(script.names_one_repository(other, one), same)

    def test_what_a_text_shows_of_an_address(self):
        script = load("projects_for_shown_addresses", projects_tests.SCRIPT)
        for url, shown in (
                ("https://github.com/acme/web-kit.git", "https://github.com/acme/web-kit.git"),
                ("https://me:pass@github.com/acme/web-kit?access_token=secret", "https://github.com/acme/web-kit"),
                ("https://me:p@ss/word@github.com:443/acme/web-kit#secret", "https://github.com:443/acme/web-kit"),
                ("https://github.com/acme/web-kit#a?b", "https://github.com/acme/web-kit"),
                ("https://github.com/acme/web-kit?access_token=sec@ret", "https://github.com/acme/web-kit"),
                ("git@github.com:acme/web-kit.git?secret", "github.com:acme/web-kit.git"),
                ("/srv/acme/web-kit.git", "/srv/acme/web-kit.git"),
                # The `?` or the `#` can stand in the password, so nothing is shown.
                ("https://me:sec?ret@github.com/acme/web-kit", "***"),
                ("https://sec#ret@github.com/acme/web-kit", "***"),
                ("https://me:sec/more?ret@github.com/acme/web-kit", "***"),
                ("https://me:s@ec/r/e?t@github.com/acme/web-kit", "***")):
            with self.subTest(url=url):
                self.assertEqual(script.shown_address(url), shown)


class UnnamedFile(WriteBase):
    """Contract 12.64: an older version could approve a plan with a feature file that no entry names."""

    def test_the_dry_run_and_the_hand_off_are_refused(self):
        entries = layout_entries()
        entries[1]["features"] = [FEATURES[0]]
        (self.folder / "docs" / "specs" / "repositories.json").write_text(json.dumps({"repositories": entries}))
        self.commit()
        before = self.snapshot()
        for command in (self.ARGS, self.RUN):
            self.assertEqual(self.refused(*command), (
                "projects.py: no repository of the plan has these files: docs/specs/features/02-screens.md; name each one "
                "in docs/specs/repositories.json, or delete it, and approve the change with idea amend\n"))
        self.assertEqual(self.snapshot(), before)
        self.assertEqual((self.gh_calls(), self.calls()), ([], []))
        self.assertEqual(list(self.github_root.iterdir()), [])


class OtherRepository(ReadersBase):
    """Contract 12.64: `insteadOf` sends the clone of a private entry to a public repository."""

    ONLY = PushAddress.ONLY
    MINE = "acme/vault-core"
    refs = PushAddress.refs
    OTHER = ReadersBase.KIT_REPO

    def setUp(self):
        super().setUp()
        self.clone_path = self.tmp / "data" / "acme" / "vault-core"
        self.config, self.wrapper = self.tmp / "gitconfig", Path(self.env["ISSUE_FLOW_GIT_BIN"])
        self.plain, self.git_text = self.config.read_text(), self.wrapper.read_text()
        self.env["GIT_SSH_COMMAND"] = "false"
        self.empty(self.OTHER, "public")

    def instead(self, address, repository):
        """`git remote get-url` gives `address`. Every other git command finds `repository` on the disk there."""
        self.config.write_text(f'{self.plain}[url "{address}"]\n\tinsteadOf = https://github.com/acme/vault-core\n')
        # The longest match wins, so this one is before the one of the config. No command opens a connection.
        self.wrapper.write_text(self.git_text.replace("exec git -c ", (
            f'exec git -c "url.{self.bare(repository)}.insteadOf=https://github.com/acme/vault-core.git" -c ')))

    def no_redirect(self):
        self.config.write_text(self.plain)
        self.wrapper.write_text(self.git_text)

    def refused_for_each_address(self, who):
        """`who` reads the other repository. The dry run has the row, and the hand-off writes nothing."""
        for address, shown in (
                ("https://github.com/acme/web-kit", "https://github.com/acme/web-kit.git"),
                ("git@github.com:acme/web-kit", "github.com:acme/web-kit.git"),
                ("https://me:p@ss/word@github.com/acme/web-kit", "https://github.com/acme/web-kit.git"),
                ("https://github.com/acme/web-kit?access_token=secret", "https://github.com/acme/web-kit"),
                ("https://github.com/acme/web-kit#secret", "https://github.com/acme/web-kit")):
            with self.subTest(address=address):
                self.instead(address, self.OTHER)
                reason = (f"{who} reads another repository than acme/vault-core: {shown}; look for insteadOf in the git "
                          "configuration")
                before, calls = self.snapshot(), len(self.gh_calls())
                rows = self.ok(*self.ONLY, "--dry-run")["repositories"]
                self.assertEqual([(row["name"], row["state"], row["reason"]) for row in rows],
                                 [("vault-core", "refused", reason)])
                r = self.cli(*self.ONLY)
                self.assertEqual((r.returncode, r.stdout, r.stderr), (1, "", f"projects.py: vault-core: {reason}\n"))
                self.assertEqual(self.snapshot(), before)       # the repositories on GitHub are among these files
                self.assertNotIn("create", [call[1] for call in self.gh_calls()[calls:]])
        self.no_redirect()

    def test_no_repository_and_no_clone(self):
        self.refused_for_each_address("git")
        self.assertFalse(self.bare(self.MINE).exists() or self.clone_path.exists())
        self.assertEqual(self.ok(*self.ONLY)["done"], ["vault-core"])
        self.assertTrue(self.with_copy_of_mine())

    def test_an_empty_repository_without_a_clone(self):
        self.empty(self.MINE, "private")
        self.refused_for_each_address("git")
        self.assertFalse(self.clone_path.exists())
        self.assertEqual(self.ok(*self.ONLY)["done"], ["vault-core"])

    def test_a_clone_that_was_there_before(self):
        self.empty(self.MINE, "private")
        subprocess.run([self.env["ISSUE_FLOW_GH_BIN"], "repo", "clone", "https://github.com/acme/vault-core.git",
                        str(self.clone_path)], env=self.env, check=True, capture_output=True)
        self.refused_for_each_address(f"the clone at {self.clone_path}")
        self.assertEqual(self.ok(*self.ONLY)["done"], ["vault-core"])
        self.assertTrue(self.with_copy_of_mine())

    def test_a_rule_that_holds_only_in_the_new_clone(self):
        """The dry run cannot see it, so the check directly after the clone stops the entry."""
        self.empty(self.MINE, "private")
        rule = self.tmp / "rule"
        rule.write_text('[url "https://github.com/acme/web-kit"]\n\tinsteadOf = https://github.com/acme/vault-core\n')
        self.config.write_text(f'{self.plain}[includeIf "gitdir:{self.clone_path}/"]\n\tpath = {rule}\n')
        self.assertEqual(self.ok(*self.ONLY, "--dry-run")["repositories"][0]["state"], "empty")
        before = self.refs()
        r = self.cli(*self.ONLY)
        reason = (f"the clone at {self.clone_path} reads another repository than acme/vault-core: "
                  "https://github.com/acme/web-kit.git; look for insteadOf in the git configuration")
        self.assertEqual((r.returncode, r.stderr), (
            1, f"projects.py: vault-core: {reason}; 0 of 1 repositories are done; run the same command again to "
               "continue\n"))
        self.assertEqual(json.loads(r.stdout)["failed"], {"name": "vault-core", "reason": reason})
        self.assertTrue(self.clone_path.exists())
        self.assertEqual(self.refs(), before)

    def with_copy_of_mine(self):
        self.assertEqual(self.plan_files(self.OTHER), [])
        return bool(self.plan_files(self.MINE))

    def test_the_clone_of_a_project(self):
        self.ok(*self.ONLY)
        self.new_plan()
        self.refused_for_each_address(f"the clone at {self.clone_path}")
        self.assertEqual(self.ok(*self.ONLY)["updated"], ["vault-core"])
        self.assertTrue(self.with_copy_of_mine())

    def test_a_project_without_a_clone_here(self):
        self.ok(*self.ONLY)
        self.new_plan()
        self.clone_path.rename(self.tmp / "away")
        self.refused_for_each_address("git")

    def test_the_clone_of_a_project_of_another_machine(self):
        """Not even a fetch writes into the clone."""
        self.ok(*self.ONLY)
        self.new_plan()
        self.edit_registry(lambda data: data["projects"][0].update(owner="ssh:box"))
        before = self.git("for-each-ref", cwd=self.clone_path)
        self.refused_for_each_address(f"the clone at {self.clone_path}")
        self.assertEqual(self.git("for-each-ref", cwd=self.clone_path), before)
        self.assertEqual(self.ok(*self.ONLY)["updated"], ["vault-core"])

    def test_the_clone_of_a_project_that_left_the_layout(self):
        self.ok(*self.ONLY)
        self.write_layout([dict(entry, needs=[]) for entry in open_layout()[3:]])
        self.edit_registry(lambda data: data["ideas"][0].update(status="approved"))
        self.instead("https://github.com/acme/web-kit", self.OTHER)
        before = self.refs()
        self.assertEqual(json.loads(self.cli(*self.RUN).stdout)["failed"], {"name": "vault-core", "reason": (
            f"the clone at {self.clone_path} reads another repository than acme/vault-core: "
            "https://github.com/acme/web-kit.git; look for insteadOf in the git configuration")})
        self.assertEqual(self.refs(), before)

    def test_an_ssh_address_of_the_same_repository_still_works(self):
        self.instead("git@github.com:acme/vault-core", self.MINE)
        self.assertEqual(self.ok(*self.ONLY)["done"], ["vault-core"])
        self.new_plan()
        self.assertEqual(self.ok(*self.ONLY)["updated"], ["vault-core"])
        self.assertEqual(self.git("remote", "get-url", "origin", cwd=self.clone_path),
                         "git@github.com:acme/vault-core.git\n")
        self.assertTrue(self.with_copy_of_mine())


class SeedThatDiffers(ReadersBase):
    """Contract 12.57: a seed that is the newest commit is replaced when this run would make another one."""

    ONLY = ("--only", "web-kit")

    def finish(self, *warnings):
        self.run_all(*self.ONLY, status="approved", projects=["web-kit"], done=["web-kit"], warnings=list(warnings))

    def seed(self):
        return f"spec: seed from inventory at {self.head()[:7]}"

    def test_a_repository_that_became_public_and_the_layout_says_so(self):
        entries = open_layout()
        entries[2]["visibility"] = "internal"
        self.write_layout(entries)
        self.fails_at_the_registration("web-kit")
        old = self.seed()
        self.assertEqual(self.with_copy(), [])
        self.assertIn("(acme/staff-desk)", self.show(self.KIT_REPO, "docs/specs/spec.md"))
        self.visibility(self.KIT_REPO, "public")
        self.write_layout(open_layout())
        self.finish(self.WEB)
        self.assertEqual(self.messages(self.KIT_REPO), [self.seed(), old, "Initial commit"])
        self.assertNotIn("staff-desk", self.show(self.KIT_REPO, "docs/specs/spec.md"))

    def test_another_seed_of_the_same_plan(self):
        self.fails_at_the_registration("web-kit")
        good = self.show(self.KIT_REPO, "docs/specs/spec.md")
        for change in (lambda specs: (specs / "spec.md").write_text(good.replace(self.HIDDEN, self.VAULT, 1)),
                       lambda specs: (specs / "more.md").write_text("x\n"),
                       lambda specs: (specs / KIT).unlink()):
            self.person(self.KIT_REPO, change, self.seed())
        self.finish(self.WEB)
        self.assertEqual(self.messages(self.KIT_REPO), [self.seed()] * 5 + ["Initial commit"])
        self.assertEqual(self.show(self.KIT_REPO, "docs/specs/spec.md"), good)
        self.assertEqual(self.files(self.KIT_REPO), [
            "README.md", f"docs/specs/{FEATURES[0]}", f"docs/specs/{KIT}", "docs/specs/planning.json",
            "docs/specs/spec.md"])

    def test_a_seed_that_differs_only_in_the_dates_stays(self):
        self.fails_at_the_registration("web-kit")

        def older(specs):
            for name, count in (("spec.md", 2), ("planning.json", 1)):
                text, found = re.subn(r"20\d\d-\d\d-\d\d", "2025-01-31", (specs / name).read_text())
                self.assertEqual(found, count)
                (specs / name).write_text(text)

        self.person(self.KIT_REPO, older, self.seed())
        head = self.git("rev-parse", "HEAD", cwd=self.bare(self.KIT_REPO))
        self.finish(self.WEB)
        self.assertEqual(self.git("rev-parse", "HEAD", cwd=self.bare(self.KIT_REPO)), head)

    def test_a_seed_whose_line_ends_git_changed_stays(self):
        (self.folder / "docs" / "specs" / KIT).write_bytes(b"One.\r\nTwo.\r\n")
        self.commit()
        with (self.tmp / "gitconfig").open("a") as config:
            config.write("[core]\n\tautocrlf = input\n")
        self.fails_at_the_registration("web-kit")
        head = self.git("rev-parse", "HEAD", cwd=self.bare(self.KIT_REPO))
        self.finish(self.WEB)
        self.assertEqual(self.git("rev-parse", "HEAD", cwd=self.bare(self.KIT_REPO)), head)


class NamesThatAreLeft(ReadersBase):
    """Contract 12.57: a run warns while the spec of a repository names one that fewer people can read."""

    def add(self, repository, name, text):
        def change(specs):
            path = specs / name
            path.write_text((path.read_text() if path.exists() else "") + text)

        self.person(repository, change, "work")

    def test_one_name_and_two_names_in_each_run(self):
        self.ok(*self.RUN)
        self.add(self.KIT_REPO, KIT, "See https://github.com/Acme/Vault-Core.\n")
        head = self.git("rev-parse", "HEAD", cwd=self.bare(self.KIT_REPO))
        for _ in range(2):
            self.run_all(skipped=self.ALL, warnings=[
                "web-kit: docs/specs/ names a repository that fewer people can read: acme/vault-core; take the name "
                "out, the older commits still hold it"])
        self.assertEqual(self.git("rev-parse", "HEAD", cwd=self.bare(self.KIT_REPO)), head)
        before = self.show(self.KIT_REPO, "docs/specs/spec.md")
        self.add(self.KIT_REPO, "spec.md", "Ask acme/staff-desk first.\n")
        self.run_all(skipped=self.ALL, warnings=[
            "web-kit: docs/specs/ names a repository that fewer people can read: acme/vault-core, acme/staff-desk; take "
            "the name out, the older commits still hold it"])
        self.person(self.KIT_REPO, lambda specs: ((specs / "spec.md").write_text(before), (specs / KIT).unlink()), "out")
        self.run_all(skipped=self.ALL)

    def test_no_warning_for_a_repository_that_is_as_open_and_for_other_files(self):
        self.ok(*self.RUN)
        self.add("acme/staff-desk", "spec.md", "See acme/staff-desk, acme/web-kit and acme/docs-site.\n")
        self.add("acme/staff-desk", "notes.md", "See acme/vault-core.\n")
        self.add("acme/vault-core", "spec.md", "See acme/vault-core and acme/staff-desk.\n")
        self.run_all(skipped=self.ALL)

    def test_the_target_branch_is_the_one_that_counts(self):
        self.ok(*self.RUN)
        self.git("branch", "dev", cwd=self.bare(self.KIT_REPO))
        self.add(self.KIT_REPO, "spec.md", "See acme/vault-core.\n")
        self.run_all(skipped=self.ALL)
        self.git("branch", "-f", "dev", "main", cwd=self.bare(self.KIT_REPO))
        self.run_all(skipped=self.ALL, warnings=[self.NAMES_LEFT.format("web-kit", "acme/vault-core")])

    def test_a_feature_file_of_the_plan_that_names_a_private_repository(self):
        (self.folder / "docs" / "specs" / KIT).write_text("The door is in `acme/vault-core`.\n")
        self.commit()
        names = [self.NAMES_LEFT.format(name, "acme/vault-core") for name in ("staff-desk", "web-kit")]
        self.run_all(done=self.ALL, warnings=[self.STAFF, self.WEB, self.DOCS, *names])
        self.run_all(skipped=self.ALL, warnings=names)

    def test_what_is_a_name(self):
        script = load("projects_for_names", projects_tests.SCRIPT)
        for text in ("acme/vault", "ACME/Vault.", "(acme/vault)", "https://github.com/acme/vault/issues/1",
                     "git@github.com:acme/vault.git", "acme/vault.git.", "_acme/vault_", "acme/vault...", "acme/vault#5"):
            with self.subTest(text=text):
                self.assertTrue(script.names_it(f"See {text} there.", "acme/vault"))
        for text in ("acme/vault-core", "acme/vault_2", "acme/vault2", "acme/vault.js", "acme/vault.github",
                     "big-acme/vault", "acme / vault", "vault"):
            with self.subTest(text=text):
                self.assertFalse(script.names_it(f"See {text} there.", "acme/vault"))


class OneSource(WriteBase):
    """Contract 12.57: everything of the plan comes from the commit that was compared with the approved one."""

    FLAGS = ("--assume-unchanged", "--skip-worktree")

    def setUp(self):
        super().setUp()
        self.specs = self.folder / "docs" / "specs"
        self.extra = json.dumps({"repositories": layout_entries() + [{"name": "extra", "owner": "acme"}]})

    def hide(self, flag, name, text):
        """Write a file on disk, so that `git status` does not name it."""
        self.git("update-index", flag, f"docs/specs/{name}", cwd=self.folder)
        (self.specs / name).write_text(text)
        self.assertEqual(self.git("status", "--porcelain", cwd=self.folder), "")

    def makes_the_approved_plan(self):
        self.assertEqual(self.ok(*self.RUN), self.output(done=NAMES))
        self.assertIn('"extra"', (self.specs / "repositories.json").read_text())
        self.assertFalse(self.bare("acme/extra").exists())
        self.assertNotIn('"extra"', self.show(REPOSITORIES[0], "docs/specs/program/repositories.json"))

    def test_changes_that_git_does_not_list(self):
        for flag in self.FLAGS:
            with self.subTest(flag=flag):
                self.hide(flag, "repositories.json", self.extra)
                self.hide(flag, "spec.md", MAIN_SPEC.replace("status: approved", "status: draft"))
                dry = self.ok(*self.ARGS)
                self.assertEqual([r["name"] for r in dry["repositories"]], NAMES)
                self.makes_the_approved_plan()
                self.assertEqual(self.show(REPOSITORIES[0], "docs/specs/program/spec.md"), MAIN_SPEC)
            self.doCleanups()
            self.setUp()

    def test_a_status_that_is_only_on_disk(self):
        (self.specs / "spec.md").write_text(MAIN_SPEC.replace("status: approved", "status: review"))
        self.commit()
        self.hide("--assume-unchanged", "spec.md", MAIN_SPEC)
        self.assertEqual(self.refused(*self.RUN), "projects.py: the spec of idea 'inventory' has the status 'review'; "
                                                  "the lead has not confirmed the approval yet\n")

    def test_a_feature_file_that_is_a_link_in_the_commit(self):
        feature = self.specs / FEATURES[2]
        feature.unlink()
        feature.symlink_to("00-foundation.md")
        self.commit()
        self.git("update-index", "--skip-worktree", f"docs/specs/{FEATURES[2]}", cwd=self.folder)
        feature.unlink()
        feature.write_text("The screens.\n")
        self.assertEqual(self.refused(*self.RUN), "projects.py: the repository layout has 1 problem: inventory-web: "
                                                  "docs/specs/features/02-screens.md is not there\n")

    def test_a_replaced_object_does_not_change_the_plan(self):
        """`git replace` changes neither a commit id nor `git status`."""
        old = self.git("rev-parse", "HEAD:docs/specs/repositories.json", cwd=self.folder).strip()
        new = self.tmp / "new.json"
        new.write_text(self.extra)
        blob = self.git("hash-object", "-w", str(new), cwd=self.folder).strip()
        self.git("replace", old, blob, cwd=self.folder)
        self.assertEqual(self.git("show", "HEAD:docs/specs/repositories.json", cwd=self.folder), self.extra)
        self.assertEqual(self.git("status", "--porcelain", cwd=self.folder), "")
        self.assertEqual(self.ok(*self.RUN), self.output(done=NAMES))
        self.assertFalse(self.bare("acme/extra").exists())

    def new_layout_at(self, program, words):
        """The layout on disk changes directly after the first call of `program` that has these words."""
        new, mark, real = self.tmp / "new.json", self.tmp / "mark", self.env[program]
        new.write_text(self.extra)
        wrapper = self.tmp / "wrapper"
        wrapper.write_text(f'#!/bin/sh\n"{real}" "$@"\ncode=$?\ncase " $* " in *" {words} "*) if [ ! -e "{mark}" ]; then '
                           f'touch "{mark}"; cp "{new}" "{self.specs / "repositories.json"}"; fi;; esac\nexit $code\n')
        wrapper.chmod(0o755)
        self.env[program] = str(wrapper)

    def test_a_layout_that_changes_after_the_check_for_changes(self):
        self.new_layout_at("ISSUE_FLOW_GIT_BIN", "status")
        self.makes_the_approved_plan()

    def test_a_layout_that_changes_after_the_comparison_and_before_the_first_write(self):
        self.new_layout_at("ISSUE_FLOW_GH_BIN", "repo view")
        self.makes_the_approved_plan()


class ApprovedPlan(WriteBase):
    """Contract 12.54: a hand-off uses only the plan that the operator approved."""

    UNKNOWN = ("projects.py: the approved commit of idea 'inventory' is not in the planning folder; change the plan "
               "with idea amend and approve it again\n")

    def setUp(self):
        super().setUp()
        self.specs = self.folder / "docs" / "specs"
        self.approved = self.head()

    def changed(self, *files):
        """Both commands refuse the newest commit, name these files and write nothing."""
        self.commit(approve=False)
        before = self.snapshot()
        for command in (self.ARGS, self.RUN):
            self.assertEqual(self.refused(*command), (
                f"projects.py: the plan changed after its approval at {self.approved[:7]}: {', '.join(files)}; "
                "approve the change with idea amend, or take it back\n"))
        self.assertEqual(self.snapshot(), before)
        self.assertEqual(self.gh_calls(), [])
        self.git("reset", "-q", "--hard", self.approved, cwd=self.folder)

    def edit(self, name, old, new):
        text = (self.specs / name).read_text()
        self.assertIn(old, text)
        (self.specs / name).write_text(text.replace(old, new, 1))

    def add_a_repository(self):
        (self.specs / "repositories.json").write_text(json.dumps(
            {"repositories": layout_entries() + [{"name": "extra", "owner": "acme"}]}))

    def test_each_file_that_a_hand_off_uses(self):
        for name, change in (
                ("repositories.json", self.add_a_repository),
                (FEATURES[1], lambda: self.edit(FEATURES[1], "The stock.", "All stock.")),
                ("pages/costs.md", lambda: self.edit("pages/costs.md", "Costs", "More costs")),
                ("pages/new.md", lambda: (self.specs / "pages" / "new.md").write_text("x\n")),
                ("features/09-new.md", lambda: (self.specs / "features" / "09-new.md").write_text("x\n")),
                ("pages/costs.md", lambda: (self.specs / "pages" / "costs.md").unlink()),
                ("spec.md", lambda: self.edit("spec.md", "Count the stock.", "Sell the stock.")),
                ("spec.md", lambda: self.edit("spec.md", "name: Inventory", "name: Other")),
                ("spec.md", lambda: self.edit("spec.md", "The whole plan.", "The whole plan.\n\nstatus: open"))):
            with self.subTest(name=name):
                change()
                self.changed(name)

    def test_all_files_are_named(self):
        self.add_a_repository()
        self.edit(FEATURES[0], "The start.", "Another start.")
        self.edit("spec.md", "Count the stock.", "Sell the stock.")
        self.changed(FEATURES[0], "repositories.json", "spec.md")

    def test_a_feature_file_outside_features(self):
        (self.specs / "extra.md").write_text("one\n")
        entries = layout_entries()
        entries[2]["features"] = ["extra.md"]
        self.write_layout(entries)
        self.approved = self.head()
        (self.specs / "extra.md").write_text("two\n")
        self.changed("extra.md")

    def layout_with(self, *features):
        """Write a layout whose last entry has these feature files. It makes no commit."""
        entries = layout_entries()
        entries[2]["features"] = list(features)
        (self.specs / "repositories.json").write_text(json.dumps({"repositories": entries}))

    def test_a_feature_file_that_leaves_the_layout(self):
        (self.specs / "extra.md").write_text("one\n")
        self.layout_with("./extra.md")
        self.commit()
        self.approved = self.head()
        for gone in (True, False):
            with self.subTest(gone=gone):
                self.layout_with()
                if gone:
                    (self.specs / "extra.md").unlink()
                self.changed("extra.md", "repositories.json")

    def test_a_feature_file_that_is_new_in_the_layout(self):
        self.layout_with("extra.md")
        (self.specs / "extra.md").write_text("one\n")
        self.changed("extra.md", "repositories.json")
        (self.specs / "extra.md").write_text("one\n")       # the approved commit has the file, but not in its layout
        self.commit()
        self.approved = self.head()
        self.layout_with("extra.md")
        self.changed("extra.md", "repositories.json")

    def test_a_layout_of_the_approved_commit_that_cannot_be_read(self):
        (self.specs / "extra.md").write_text("one\n")
        layout = self.specs / "repositories.json"
        for text, files in (
                ("{", ()), ("[" * 100000, ()), ("5", ()), ('{"repositories": 5}', ()), (None, ()),
                ('[5, {"features": 5}, {"features": [7, "../x", "\\ud800", "extra.md"]}]', ("extra.md",))):
            with self.subTest(text=text and text[:20]):
                layout.unlink() if text is None else layout.write_text(text)
                self.commit()
                self.approved = self.head()
                self.layout_with()
                self.changed(*files, "repositories.json")

    def test_what_changes_at_the_approval_is_accepted(self):
        self.edit("spec.md", "status: approved\n", "status: approved\napproved: 2026-12-25\nhtml_generated: now\n")
        (self.specs / "spec.html").write_text("<p>x</p>\n")
        (self.specs / "html").mkdir()
        (self.specs / "html" / "feature-stock.html").write_text("<p>x</p>\n")
        (self.specs / "review-comments.md").write_text("# Review comments\n")
        (self.folder / "open-questions.md").write_text("x\n")
        self.commit(approve=False)
        self.assertEqual(self.ok(*self.ARGS)["commit"], self.head())
        self.assertEqual(self.ok(*self.RUN), self.output(done=NAMES))
        self.assertNotEqual(self.head(), self.approved)

    def test_without_a_known_approved_commit(self):
        for value in (None, "0" * 40, "HEAD", 5):
            with self.subTest(value=value):
                self.edit_registry(lambda data: data["ideas"][0].update(approvedCommit=value))
                self.assertEqual([self.refused(*command) for command in (self.ARGS, self.RUN)], [self.UNKNOWN] * 2)
        self.edit_registry(lambda data: data["ideas"][0].pop("approvedCommit"))
        self.assertEqual([self.refused(*command) for command in (self.ARGS, self.RUN)], [self.UNKNOWN] * 2)
        self.assertEqual(self.gh_calls(), [])


class AmendedPlan(AmendBase):
    """Contract 12.33 from end to end: hand off, amend, approve and hand off again."""

    def test_a_new_repository_and_the_new_plan_in_every_project(self):
        self.ok(*self.RUN)
        first = self.head()
        self.edit_registry(lambda data: data["ideas"][0].update(
            room="room-1", members=["if-pm"], stage="approved", approvedCommit=first))
        out = self.ok("idea", "amend", "--slug", "inventory", "--text", "Add a documentation repository.")
        self.assertEqual((out["commit"], out["round"]), (first, 1))
        self.refused(*self.ARGS)

        self.set_spec_status("approved", "review")
        self.write_layout(layout_entries() + [{"name": "docs", "owner": "acme"}])
        approved = self.ok("idea", "approve", "--slug", "inventory")["commit"]
        self.assertNotEqual(approved, first)
        self.set_spec_status("review", "approved")
        sha = self.head()
        self.assertEqual(self.ok(*self.ARGS)["commit"], sha)
        self.assertEqual(self.ok(*self.RUN), self.output(updated=NAMES, done=["docs"], projects=[*SLUGS, "docs"]))

        self.assertEqual([p["slug"] for p in json.loads(self.registry.read_text())["projects"]], [*SLUGS, "docs"])
        specs = self.folder / "docs" / "specs"
        names = ("repositories.json", "spec.md", *FEATURES, "pages/costs.md")
        for repository in (*REPOSITORIES, "acme/docs"):
            with self.subTest(repository=repository):
                copy = [f for f in self.files(repository) if f.startswith("docs/specs/program/")]
                self.assertEqual(sorted(copy), sorted(f"docs/specs/program/{n}" for n in ("README.md", *names)))
                for name in names:
                    self.assertEqual(self.show(repository, f"docs/specs/program/{name}"), (specs / name).read_text())
                self.assertIn(f" at commit {sha}. ", self.show(repository, "docs/specs/program/README.md"))
        self.assertEqual((self.idea()["status"], self.idea()["handedOffCommit"]), ("handed-off", sha))

    def test_an_amendment_repairs_an_idea_without_a_known_approved_commit(self):
        """Contract 12.54: the refusal names `idea amend`, and that command works then."""
        for sha in (None, "0" * 40):
            with self.subTest(sha=sha):
                self.edit_registry(lambda data: data["ideas"][0].update(
                    room="room-1", members=["if-pm"], stage="approved", status="approved", approvedCommit=sha))
                for command in (self.ARGS, self.RUN):
                    self.assertEqual(self.refused(*command), ApprovedPlan.UNKNOWN)
                out = self.ok("idea", "amend", "--slug", "inventory", "--text", "Read the plan again.")
                self.assertEqual(out["commit"], sha)
                self.set_spec_status("approved", "review")
                approved = self.ok("idea", "approve", "--slug", "inventory")["commit"]
                self.set_spec_status("review", "approved")
                self.assertEqual((self.idea()["approvedCommit"], self.ok(*self.ARGS)["commit"]), (approved, self.head()))

    def amended_two_projects(self):
        """A plan of two projects, handed off, amended and approved again. Returns (old commit, new commit)."""
        self.write_layout([dict(entry) for entry in layout_entries()[:2]])
        self.ok(*self.RUN)
        first = self.first = self.head()
        self.edit_registry(lambda data: data["ideas"][0].update(
            room="room-1", members=["if-pm"], stage="approved", approvedCommit=first))
        self.ok("idea", "amend", "--slug", "inventory", "--text", "Change the start.")
        self.set_spec_status("approved", "review")
        self.approved = self.ok("idea", "approve", "--slug", "inventory")["commit"]
        self.set_spec_status("review", "approved")
        return first, self.head()

    def entry_of_idea(self, status, handed_off, copies):
        return {"slug": "inventory", "client": "acme", "name": "Inventory", "path": str(self.folder),
                "status": status, "projects": SLUGS[:2], "handedOffCommit": handed_off, "copies": copies,
                "room": "room-1", "members": ["if-pm"], "stage": "approved", "round": 1,
                "approvedCommit": self.approved, "approvedCommits": [self.first, self.approved]}

    def action(self):
        return self.ok("idea", "show", "--slug", "inventory")["process"]["action"]

    def test_only_one_project_does_not_hand_off_the_amended_plan(self):
        for rest in (("--only", NAMES[1]), ()):
            with self.subTest(rest=rest):
                first, sha = self.amended_two_projects()
                out = self.ok(*self.RUN, "--only", NAMES[0])
                self.assertEqual((out["status"], out["updated"]), ("approved", NAMES[:1]))
                self.assertEqual(self.idea(), self.entry_of_idea(
                    "approved", first, {NAMES[0]: sha, NAMES[1]: first}))
                self.assertEqual(self.action(), "hand-off")

                self.ok(*self.RUN, *rest)
                self.assertEqual(self.idea(), self.entry_of_idea("handed-off", sha, dict.fromkeys(NAMES[:2], sha)))
                self.assertEqual(self.action(), "none")
            self.doCleanups()
            self.setUp()

    def test_a_plan_with_only_retired_repositories(self):
        self.ok(*self.RUN)
        before = self.reached()
        self.write_layout([dict(entry, retired=True) for entry in layout_entries()])
        self.edit_registry(lambda data: data["ideas"][0].update(status="approved"))
        self.assertEqual(self.ok(*self.RUN), self.output(skipped=NAMES))
        self.assertEqual((self.idea()["status"], self.idea()["handedOffCommit"]), ("handed-off", self.head()))
        after = self.reached()
        self.assertEqual((after["registry"]["projects"], after["github"], after["clones"]),
                         (before["registry"]["projects"], before["github"], before["clones"]))


if __name__ == "__main__":
    unittest.main()
