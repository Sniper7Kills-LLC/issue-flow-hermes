"""Tests for `projects.py idea hand-off` (contract section 12.31).

The invented idea below is also the fixture of the later hand-off sections: `invented_idea` makes a planning
folder with three repositories in two organisations. Every run uses a temporary Hermes home and HOME, the
fake `gh` of tests/fixtures/projects/ and real temporary git repositories. Nothing touches a real idea.
"""

import importlib.util
import json
import sys
import unittest
from pathlib import Path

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

FEATURES = ("features/00-foundation.md", "features/01-stock.md", "features/02-screens.md")


def layout_entries():
    """The invented layout: two repositories of `acme`, one of `acme-labs`, and a cycle in `needs`."""
    return [
        {"name": "inventory-api", "repository": "acme/inventory-api", "features": [FEATURES[0], FEATURES[1]],
         "branch_model": "dev-and-live", "visibility": "internal",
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
    test.registry.parent.mkdir(parents=True, exist_ok=True)
    test.registry.write_text(json.dumps({
        "version": 1, "projects": [],
        "clients": [{"slug": "acme", "name": "Acme", "githubOwner": "acme", "discordCategory": None,
                     "dataDir": None}],
        "ideas": [{"slug": "inventory", "client": "acme", "name": "Inventory", "path": str(folder),
                   "status": status, "projects": []}]}))
    (test.registry.parent / "settings.json").write_text(json.dumps({"dataDir": str(test.tmp / "data")}))
    return folder


class HandOffBase(projects_tests.Base):
    ARGS = ("idea", "hand-off", "--slug", "inventory", "--dry-run")

    def setUp(self):
        super().setUp()
        self.env.pop("FAKE_GH_REPOS", None)
        self.folder = invented_idea(self)

    def write_layout(self, entries):
        (self.folder / "docs" / "specs" / "repositories.json").write_text(json.dumps({"repositories": entries}))
        self.commit()

    def commit(self):
        self.git("add", "-A", cwd=self.folder)
        self.git("commit", "-q", "--allow-empty", "-m", "change", cwd=self.folder)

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
                 "client": "acme", "path": str(data / "acme" / "inventory-api"), "visibility": "internal",
                 "branchModel": "dev-and-live", "features": [FEATURES[0], FEATURES[1]],
                 "sharedFeatures": [FEATURES[0]], "needs": ["inventory-web"],
                 "neededBy": ["inventory-web", "Stock Scanner"], "state": "create", "reason": None},
                {"name": "inventory-web", "slug": "inventory-web", "repository": "acme/inventory-web",
                 "client": "acme", "path": str(data / "acme" / "inventory-web"), "visibility": "private",
                 "branchModel": "trunk", "features": [FEATURES[0], FEATURES[2]],
                 "sharedFeatures": [FEATURES[0]], "needs": ["inventory-api"], "neededBy": ["inventory-api"],
                 "state": "empty", "reason": None},
                {"name": "Stock Scanner", "slug": "stock-scanner", "repository": "acme-labs/stock-scanner",
                 "client": "acme-labs", "path": str(data / "acme-labs" / "stock-scanner"), "visibility": "private",
                 "branchModel": "trunk", "features": [], "sharedFeatures": [], "needs": ["inventory-api"],
                 "neededBy": [], "state": "create", "reason": None},
            ]}

    def test_prints_the_object_and_writes_nothing(self):
        self.github(acme__inventory_web={"commits": 0})
        before = self.snapshot()
        self.assertEqual(self.ok(*self.ARGS), self.expected())
        self.assertEqual(self.snapshot(), before)
        self.assertEqual(self.gh_calls(), [["repo", "view", name, "--json", "isEmpty"] for name in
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

    def test_without_dry_run_the_hand_off_is_not_built(self):
        self.assertEqual(self.refused("idea", "hand-off", "--slug", "inventory"),
                         "projects.py: the hand-off is not built yet; use --dry-run\n")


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

    def test_an_ignored_file_of_the_plan_is_not_committed(self):
        self.git("rm", "-q", "--cached", "docs/specs/features/02-screens.md", cwd=self.folder)
        (self.folder / ".gitignore").write_text("02-screens.md\n")
        self.commit()
        self.assertEqual(self.refused(), "projects.py: the planning folder has uncommitted changes: "
                                         "docs/specs/features/02-screens.md\n")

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
        layout.write_text(json.dumps([{"name": "Tool", "owner": "Acme", "repository": "acme/tool"}]))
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
        self.github(acme__inventory_api={"commits": 5})
        out = self.ok(*self.ARGS)["repositories"]
        self.assertEqual([(r["state"], r["reason"]) for r in out], [
            ("refused", "acme/inventory-api exists and has commits; it is not a project of this idea"),
            ("project", None), ("create", None)])
        self.assertEqual(out[1]["path"], mine["path"])
        self.github(acme_labs__stock_scanner={"commits": 0})
        self.assertEqual(self.states()[2], ("Stock Scanner", "empty", None))

    def test_a_project_that_names_the_idea_counts(self):
        self.project("api", "acme/inventory-api", idea="inventory")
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


if __name__ == "__main__":
    unittest.main()
