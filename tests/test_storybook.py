"""Tests for storybook/ (contract 12.172). They need no Node package and no network.

`npm run check` in storybook/ opens the stories in a browser. These tests look at the files alone."""

import json
import re
import shutil
import subprocess
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
STORYBOOK = ROOT / "storybook"
PLUGIN = ROOT / "plugins" / "issue-flow-projects"
DRIVER = Path(__file__).resolve().parent / "fixtures" / "storybook" / "faults.mjs"

# The file of each page, and how a view starts there: a function at the top level whose name begins with a capital letter.
PAGES = {
    "desktop": (PLUGIN / "desktop" / "plugin.js", re.compile(r"^function ([A-Z]\w*)", re.M)),
    "dashboard": (PLUGIN / "dashboard" / "dist" / "index.js", re.compile(r"^  function ([A-Z]\w*)", re.M)),
}
MAX_FILES = 40
MAX_BYTES = 700 * 1000

# The table of the states in section 12.172. A page that does not have a state shows another one in its place.
STATES = {
    "No projects": ("pages-desktop--no-projects", "pages-dashboard--no-projects"),
    "Several projects": ("pages-desktop--several-projects", "pages-dashboard--several-projects"),
    "Loading": ("pages-desktop--loading", "pages-dashboard--loading"),
    "Error": ("pages-desktop--read-fails", "pages-dashboard--read-fails"),
    "A write fails": ("blocks-desktop--add-project-fails", "blocks-dashboard--add-project-fails"),
    "Another machine": ("pages-desktop--machine-does-not-answer", "pages-dashboard--project-on-another-machine"),
    "Parked cards": ("pages-desktop--parked-cards", "pages-dashboard--blocked-cards"),
    "Long names": ("pages-desktop--long-names", "pages-dashboard--long-names"),
}
DESKTOP_PLACES = ("pages-desktop--several-projects", "pages-desktop--ideas", "pages-desktop--clients",
                  "pages-desktop--one-project", "pages-desktop--one-idea", "pages-desktop--settings")


def read(path):
    return path.read_text(encoding="utf-8")


def views_in(page, text):
    return PAGES[page][1].findall(text)


def title_of(text):
    return re.search(r"^export default \{\n  title: '([^']+)',$", text, re.M).group(1)


def ids_in(text):
    """The ids that Storybook gives to the stories of one file: `<title>--<name of the export>`, with `-` between the words."""
    title = re.sub(r"[^a-z0-9]+", "-", title_of(text).lower())
    names = re.findall(r"^export const (\w+) = \{$", text, re.M)
    return [title + "--" + re.sub(r"(?<!^)(?=[A-Z])", "-", name).lower() for name in names]


def faults(pages, views, ids):
    """The lines for each fault. `pages`: the text of each page file. `views`: views.json. `ids`: the stories that exist."""
    lines = []
    for page, text in pages.items():
        there, listed = views_in(page, text), views.get(page, {})
        lines += [f"{page}: {view} has no story: add it to storybook/views.json" for view in there if view not in listed]
        lines += [f"{page}: {view} is in storybook/views.json and not in the page" for view in listed if view not in there]
        lines += [f"{page}: the story {story} of {view} does not exist" for view, story in listed.items() if story not in ids]
    return lines


def story_files():
    return sorted((STORYBOOK / "stories").glob("*.stories.js"))


def story_ids():
    return [story for path in story_files() for story in ids_in(read(path))]


NO_GIT = "no .git here: the files that git tracks are not known"
# A worktree has a file `.git`, and a checkout has a folder.
needs_git = unittest.skipUnless((ROOT / ".git").exists(), NO_GIT)


def own_files():
    """The files that git tracks in storybook/."""
    out = subprocess.run(["git", "-C", str(ROOT), "ls-files", "-z", "--", "storybook"], check=True, capture_output=True, text=True)
    return [ROOT / name for name in out.stdout.split("\0") if name]


class Views(unittest.TestCase):
    """Each view of the two pages has a story."""

    def test_each_view_of_both_pages_has_a_story(self):
        pages = {page: read(path) for page, (path, _) in PAGES.items()}
        self.assertEqual(faults(pages, json.loads(read(STORYBOOK / "views.json")), story_ids()), [])
        self.assertEqual({page: len(views_in(page, text)) > 5 for page, text in pages.items()}, {"desktop": True, "dashboard": True})

    DESKTOP = "function Field({ id }) {\n}\nfunction helper() {\n}\nconst Group = 1\nexport default {}\n"
    DASHBOARD = "(function () {\n  function Field(props) {\n    function Inner() {}\n  }\n  function text(value) {}\n})();\n"
    IDS = ["blocks-desktop--form", "blocks-dashboard--form"]
    MAP = {"desktop": {"Field": "blocks-desktop--form"}, "dashboard": {"Field": "blocks-dashboard--form"}}

    def of(self, desktop=DESKTOP, dashboard=DASHBOARD, views=None, ids=None):
        return faults({"desktop": desktop, "dashboard": dashboard}, self.MAP if views is None else views, self.IDS if ids is None else ids)

    def test_complete_pages_give_no_line(self):
        self.assertEqual(self.of(), [])

    def test_a_view_without_a_story_gives_its_line(self):
        self.assertEqual(self.of(desktop=self.DESKTOP + "function NewPanel({ api }) {\n}\n"),
                         ["desktop: NewPanel has no story: add it to storybook/views.json"])
        self.assertEqual(self.of(dashboard=self.DASHBOARD + "  function NewPanel(props) {\n  }\n"),
                         ["dashboard: NewPanel has no story: add it to storybook/views.json"])

    def test_an_entry_without_a_view_gives_its_line(self):
        self.assertEqual(self.of(desktop="function helper() {\n}\n"),
                         ["desktop: Field is in storybook/views.json and not in the page"])
        self.assertEqual(self.of(dashboard=""), ["dashboard: Field is in storybook/views.json and not in the page"])

    def test_a_story_that_does_not_exist_gives_its_line(self):
        self.assertEqual(self.of(ids=self.IDS[1:]), ["desktop: the story blocks-desktop--form of Field does not exist"])
        self.assertEqual(self.of(ids=self.IDS[:1]), ["dashboard: the story blocks-dashboard--form of Field does not exist"])

    def test_the_contract_has_the_three_lines(self):
        contract = read(ROOT / "docs" / "phase2-contract.md").splitlines()
        self.assertEqual([line for line in ("<page>: <view> has no story: add it to storybook/views.json",
                                            "<page>: <view> is in storybook/views.json and not in the page",
                                            "<page>: the story <id> of <view> does not exist") if line not in contract], [])


class Stories(unittest.TestCase):
    """The titles, the states and the sample data."""

    def test_each_title_starts_with_a_kind(self):
        titles = [title_of(read(path)) for path in story_files()]
        self.assertEqual(sorted(titles), ["Blocks/Dashboard", "Blocks/Desktop", "Components/Dashboard", "Components/Desktop",
                                          "Pages/Dashboard", "Pages/Desktop"])
        for title in titles:
            self.assertRegex(title, r"^(Components|Blocks|Pages)/")

    def test_the_id_of_a_story_comes_from_its_title_and_its_name(self):
        text = "export default {\n  title: 'Pages/Desktop',\n}\n\nexport const NoProjects = {\n}\nexport const Ideas = {\n}\n"
        self.assertEqual(ids_in(text), ["pages-desktop--no-projects", "pages-desktop--ideas"])

    def test_each_story_is_found(self):
        # A story in another form would not be in `story_ids`, and the tests here would not see it.
        self.assertEqual(len(story_files()), 6)
        for path in story_files():
            self.assertEqual(len(re.findall(r"^export (?!default)", read(path), re.M)), len(ids_in(read(path))), path.name)

    def test_each_state_and_each_place_has_a_story(self):
        there = set(story_ids())
        self.assertEqual({state: ids for state, ids in STATES.items() if not set(ids) <= there}, {})
        self.assertEqual([story for story in DESKTOP_PLACES if story not in there], [])

    def test_the_long_name_has_41_characters_without_a_space(self):
        name = re.search(r"LONG_NAME = '([^']*)'", read(STORYBOOK / "samples" / "answers.js")).group(1)
        self.assertRegex(name, r"^[a-z]{41}$")

    def test_the_sample_data_names_nothing_real(self):
        for path in [STORYBOOK / "samples" / "answers.js", *story_files()]:
            text = read(path)
            self.assertEqual(re.findall(r"/home/(?!someone/)\S*", text), [], path.name)
            self.assertEqual([i for i in re.findall(r"\d{17,20}", text) if len(set(i)) > 1], [], path.name)
            hosts = re.findall(r"(?:https?://|@)([\w-]+(?:\.[\w-]+)+)", text)
            self.assertEqual([host for host in hosts if not host.endswith((".test", ".example"))], [], path.name)


class Folder(unittest.TestCase):
    """The folder storybook/ and what must stay out of it."""

    def test_the_package_has_the_three_commands_and_exact_versions(self):
        package = json.loads(read(STORYBOOK / "package.json"))
        self.assertIs(package["private"], True)
        self.assertEqual(sorted(package["scripts"]), ["build", "check", "storybook"])
        self.assertIn("--host 127.0.0.1", package["scripts"]["storybook"])
        self.assertIn("--no-version-updates", package["scripts"]["storybook"])
        needed = {**package.get("dependencies", {}), **package["devDependencies"]}
        self.assertLessEqual({"@storybook/react-vite", "react", "react-dom", "playwright-core"}, set(needed))
        for name, version in needed.items():
            self.assertRegex(version, r"^\d+\.\d+\.\d+$", name)
        locked = json.loads(read(STORYBOOK / "package-lock.json"))["packages"][""]
        self.assertEqual(locked["devDependencies"], package["devDependencies"])

    def test_the_configuration_turns_telemetry_and_the_notices_off(self):
        config = read(STORYBOOK / ".storybook" / "main.js")
        self.assertIn("core: { disableTelemetry: true, disableWhatsNewNotifications: true, enableCrashReports: false },", config)

    @needs_git
    def test_git_has_few_and_small_files_and_no_built_one(self):
        files = own_files()
        self.assertIn(STORYBOOK / "package-lock.json", files)
        self.assertLessEqual(len(files), MAX_FILES)
        self.assertLessEqual(sum(path.stat().st_size for path in files), MAX_BYTES)
        self.assertEqual([str(path) for path in files if path.suffix not in (".js", ".mjs", ".json", ".css", ".lock")], [])
        ignored = read(ROOT / ".gitignore").splitlines()
        self.assertIn("storybook/node_modules/", ignored)
        self.assertIn("storybook/storybook-static/", ignored)

    @needs_git
    def test_the_stories_load_the_two_files_that_ship(self):
        desktop, dashboard = read(STORYBOOK / "host" / "desktop.js"), read(STORYBOOK / "host" / "dashboard.js")
        self.assertIn("import plugin from '../../plugins/issue-flow-projects/desktop/plugin.js'\n", desktop)
        self.assertIn("  plugin.register({\n", desktop)
        self.assertIn("import '../../plugins/issue-flow-projects/dashboard/dist/index.js'\n", dashboard)
        self.assertIn("import '../../plugins/issue-flow-projects/dashboard/dist/style.css'\n", dashboard)
        self.assertIn("registered.get('issue-flow-projects')", dashboard)
        # A copy of a page would have its views.
        views = {view for page, (path, _) in PAGES.items() for view in views_in(page, read(path))}
        for path in own_files():
            self.assertEqual([view for view in re.findall(r"function ([A-Z]\w*)", read(path)) if view in views], [], path.name)

    @needs_git
    def test_the_installed_plugin_has_no_file_of_the_storybook(self):
        # tests/test_install.py, `test_plugin_is_replaced_whole_and_stray_files_go`, compares the whole installed folder with
        # plugins/issue-flow-projects/. So a file that is not there is not installed.
        self.assertIn('\nPLUGIN_SRC="$REPO/plugins/$PLUGIN_NAME"\n', read(ROOT / "install.sh"))
        self.assertNotIn("storybook", read(ROOT / "install.sh").lower())
        self.assertEqual([str(path) for path in PLUGIN.rglob("*") if "storybook" in path.name.lower()], [])
        shipped = {path.read_bytes() for path in PLUGIN.rglob("*") if path.is_file()}
        self.assertEqual([path.name for path in own_files() if path.read_bytes() in shipped], [])

    def test_the_readme_has_the_three_commands(self):
        section = read(ROOT / "README.md").split("\n### Storybook\n")[1].split("\n## ")[0]
        self.assertIn("The Storybook is for a review of the pages. It is no part of the installed plugin.", section)
        for command in ("npm run storybook", "npm run build", "npm run check"):
            self.assertIn(command, section)

    def test_the_readme_names_the_clone_before_the_commands(self):
        """Contract 12.175."""
        section = read(ROOT / "README.md").split("\n### Storybook\n")[1].split("\n## ")[0]
        self.assertIn("\nUse a clone of your own, never the checkout that Hermes installed. The security scan of Hermes "
                      "reads each file there. With a build in it, an update without a person is refused.\n",
                      section.split("```")[0])

    def test_a_story_shows_an_add_without_a_channel(self):
        """Contract 12.175."""
        self.assertIn("blocks-dashboard--add-project-without-a-channel", story_ids())
        story = read(STORYBOOK / "stories" / "dashboard-blocks.stories.js").split(
            "export const AddProjectWithoutAChannel")[1].split("\nexport const ")[0]
        self.assertIn("mark(await sees(story, 'shelf-labels: ' + NO_CHANNEL))", story)


@unittest.skipUnless(shutil.which("node"), "node is not on PATH: the rules of npm run check are not run")
class BrowserCheck(unittest.TestCase):
    """storybook/faults.mjs: what `npm run check` says about an opened story. No browser runs here."""

    BASE = "http://127.0.0.1:4000/review/storybook/"
    MAP = {"desktop": {"Page": "pages-desktop--one", "Field": "blocks-desktop--form"}, "dashboard": {"Field": "blocks-dashboard--form"}}

    def run_check(self, **seen):
        story = {"id": "pages-desktop--one", "errors": [], "asked": [self.BASE + "iframe.html"], "base": self.BASE, "drawn": [["desktop", "Page"]], **seen}
        ids = ["pages-desktop--one", "blocks-desktop--form", "blocks-dashboard--form"]
        done = subprocess.run(["node", str(DRIVER)], input=json.dumps({"map": self.MAP, "ids": ids, "story": story}),
                              capture_output=True, text=True, timeout=60)
        self.assertEqual(done.returncode, 0, done.stderr)
        return json.loads(done.stdout)

    def test_a_good_story_gives_no_line(self):
        asked = [self.BASE + "iframe.html", "data:text/html;base64,AA==", "blob:http://127.0.0.1:4000/1"]
        self.assertEqual(self.run_check(asked=asked), {"faults": [], "missing": []})

    def test_a_view_that_is_not_drawn_names_the_story(self):
        self.assertEqual(self.run_check(drawn=[["desktop", "Field"]])["faults"],
                         ["pages-desktop--one: the view Page of the desktop page is not drawn"])

    def test_a_view_of_the_other_page_with_the_same_name_does_not_count(self):
        story = "blocks-desktop--add-project"
        self.MAP = {"desktop": {"AddForm": story}, "dashboard": {"AddForm": story}}
        self.assertEqual(self.run_check(id=story, drawn=[["desktop", "AddForm"]])["faults"],
                         ["blocks-desktop--add-project: the view AddForm of the dashboard page is not drawn"])
        self.assertEqual(self.run_check(id=story, drawn=[["dashboard", "AddForm"]])["faults"],
                         ["blocks-desktop--add-project: the view AddForm of the desktop page is not drawn"])
        self.assertEqual(self.run_check(id=story, drawn=[["dashboard", "AddForm"], ["desktop", "AddForm"]])["faults"], [])

    def test_a_request_to_another_place_names_the_story(self):
        asked = [self.BASE + "iframe.html", "https://fonts.example/a.woff2", "https://fonts.example/a.woff2", "http://127.0.0.1:4000/logo.svg"]
        self.assertEqual(self.run_check(asked=asked)["faults"], [
            "pages-desktop--one: the story asks for something outside of the static build: https://fonts.example/a.woff2",
            "pages-desktop--one: the story asks for something outside of the static build: http://127.0.0.1:4000/logo.svg"])

    def test_a_story_that_fails_is_named_with_the_first_line_of_its_error(self):
        self.assertEqual(self.run_check(errors=["Unable to find a label\n\n<body />"])["faults"],
                         ["pages-desktop--one: the story fails: Unable to find a label"])

    def test_a_story_that_the_build_does_not_have_is_named(self):
        self.MAP = {**self.MAP, "dashboard": {"Field": "blocks-dashboard--gone", "AddForm": "blocks-dashboard--gone"}}
        self.assertEqual(self.run_check()["missing"],
                         ["blocks-dashboard--gone: the story is in storybook/views.json and not in the static build"])


if __name__ == "__main__":
    unittest.main()
