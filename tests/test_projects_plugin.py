"""Tests for plugins/issue-flow-projects (contract sections 10.4 and 10.5): backend functions, the
FastAPI router, the manifest, the dashboard bundle and the desktop half (desktop/plugin.js).

The backend tests call the plain route functions of plugin_api.py with the real
scripts/projects.py and the fake `hermes` and `gh` of tests/fixtures/projects/. The router test
needs `fastapi` and `httpx` (Hermes provides fastapi at run time) and is skipped without them. The
bundle tests run `node` when it is on PATH and skip with a reason otherwise. The desktop half is
imported by node against stub SDK modules (tests/fixtures/projects/desktop/) and mounted in a small
test renderer; no Hermes app, gateway or network is involved.
"""

import importlib.util
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import textwrap
import unittest
from pathlib import Path
from unittest import mock

try:
    from tests.test_projects import Base, CHANNEL, CHANNEL2, FIX, SCRIPT
except ImportError:      # `unittest discover -s tests` imports the modules by their bare names
    from test_projects import Base, CHANNEL, CHANNEL2, FIX, SCRIPT

ROOT = Path(__file__).resolve().parent.parent
PLUGIN = ROOT / "plugins" / "issue-flow-projects"
DASH = PLUGIN / "dashboard"
API = DASH / "plugin_api.py"
DESKTOP = PLUGIN / "desktop" / "plugin.js"
DESKTOP_FIX = ROOT / "tests" / "fixtures" / "projects" / "desktop"

# Documented in website/docs/user-guide/features/extending-the-dashboard.md ("The Plugin SDK").
SDK_TOP = {"React", "hooks", "components", "api", "fetchJSON", "utils", "useI18n"}
SDK_HOOKS = {"useState", "useEffect", "useCallback", "useMemo", "useRef", "useContext", "createContext"}
SDK_COMPONENTS = {"Card", "CardHeader", "CardTitle", "CardContent", "Badge", "Button", "Input", "Label",
                  "Select", "SelectOption", "Separator", "Tabs", "TabsList", "TabsTrigger", "PluginSlot"}
SDK_UTILS = {"cn", "timeAgo", "isoTimeAgo"}
ICONS = {"Activity", "BarChart3", "Clock", "Code", "Database", "Eye", "FileText", "Globe", "Heart", "KeyRound",
         "MessageSquare", "Package", "Puzzle", "Settings", "Shield", "Sparkles", "Star", "Terminal", "Wrench", "Zap"}


def load_api(path=API, name="issue_flow_projects_api_under_test"):
    spec = importlib.util.spec_from_file_location(name, path)
    module = importlib.util.module_from_spec(spec)
    sys.modules[name] = module
    keep, sys.dont_write_bytecode = sys.dont_write_bytecode, True   # no __pycache__ next to the source
    try:
        spec.loader.exec_module(module)
    finally:
        sys.dont_write_bytecode = keep
    return module


class PluginBase(Base):
    def setUp(self):
        super().setUp()
        env = dict(self.env, ISSUE_FLOW_HERMES_HOME=str(self.home), ISSUE_FLOW_PROJECTS_SCRIPT=str(SCRIPT))
        patcher = mock.patch.dict(os.environ, env)
        patcher.start()
        self.addCleanup(patcher.stop)
        self.api = load_api()

    def error(self, function, *args, **kwargs):
        with self.assertRaises(self.api.PluginError) as caught:
            function(*args, **kwargs)
        return caught.exception

    def project(self, slug="widgets", client="acme", *extra):
        repo = self.make_repo(slug, remote=f"https://github.com/{client}/{slug}.git")
        body = {"slug": slug, "client": client, "path": str(repo)}
        for key, value in zip(extra[::2], extra[1::2]):
            body[key] = value
        return self.api.add_project(body)


class Routes(PluginBase):
    def test_add_list_get_patch_delete(self):
        repo = self.make_repo("w", remote="https://github.com/acme/widgets.git")
        added = self.api.add_project({"slug": "widgets", "client": "acme", "path": str(repo),
                                      "discordChannel": CHANNEL})
        self.assertEqual(added["project"]["board"], "if-widgets")
        self.assertTrue(added["created"]["channelPrompt"])
        self.fake_state(cards={"if-widgets": [{"status": "ready"}, {"status": "done"}, {"status": "ready"}]})
        listed = self.api.list_projects()
        self.assertEqual(listed["projects"][0]["cards"], {"ready": 2, "done": 1})
        self.assertNotIn("cards", self.api.list_projects(cards=False)["projects"][0])
        self.assertEqual(self.api.list_projects(client="nobody"), {"projects": []})
        shown = self.api.get_project("widgets")["project"]
        self.assertEqual((shown["slug"], shown["exists"]), ("widgets", True))
        patched = self.api.patch_project("widgets", {"discordChannel": CHANNEL2})
        self.assertEqual(patched["project"]["discordChannel"], CHANNEL2)
        self.assertEqual(list(self.fake_config()), [f"discord.channel_prompts.{CHANNEL2}"])
        unbound = self.api.patch_project("widgets", {"discordChannel": None})
        self.assertIsNone(unbound["project"]["discordChannel"])
        self.assertEqual(self.fake_config(), {})
        self.assertEqual(self.api.delete_project("widgets"), {"removed": "widgets", "boardArchived": False})
        self.assertEqual(self.api.list_projects(cards=False), {"projects": []})
        self.assertTrue((repo / ".git").is_dir())

    def test_empty_string_unbinds_and_notify_target_can_be_set_and_cleared(self):
        self.project("widgets", "acme", "discordChannel", CHANNEL)
        out = self.api.patch_project("widgets", {"discordChannel": "", "notifyTarget": "telegram:9"})
        self.assertEqual((out["project"]["discordChannel"], out["project"]["notifyTarget"]), (None, "telegram:9"))
        out = self.api.patch_project("widgets", {"notifyTarget": None})
        self.assertIsNone(out["project"]["notifyTarget"])

    def test_add_by_clone(self):
        bare = self.make_bare()
        out = self.api.add_project({"slug": "widgets", "client": "acme", "clone": str(bare)})
        self.assertTrue(out["created"]["clone"])
        dest = self.tmp / "d2"
        out = self.api.add_project({"slug": "w2", "client": "acme", "clone": str(bare), "dest": str(dest)})
        self.assertEqual(out["project"]["path"], str(dest))

    def test_delete_with_archive_board(self):
        self.project()
        out = self.api.delete_project("widgets", archive_board=True)
        self.assertTrue(out["boardArchived"])
        self.assertIn(["kanban", "boards", "rm", "if-widgets"], self.calls())

    def test_clients_are_distinct_and_sorted(self):
        self.project("a", "globex")
        self.project("b", "acme")
        self.project("c", "acme")
        self.assertEqual(self.api.list_clients(), {"clients": ["acme", "globex"]})

    def test_usage_runs_the_installed_usage_script_with_the_board(self):
        self.project()
        usage = self.home / "profiles" / "if-pm" / "skills" / "issue-flow-pm" / "scripts" / "usage.py"
        usage.parent.mkdir(parents=True)
        usage.write_text(textwrap.dedent("""
            import json, sys
            print(json.dumps({"argv": sys.argv[1:], "total": {"runs": 3}}))
        """))
        out = self.api.project_usage("widgets")
        self.assertEqual(out["argv"], ["--board", "if-widgets", "--hermes-home", str(self.home)])
        self.assertEqual(out["total"], {"runs": 3})

    def test_usage_without_the_script_says_so(self):
        self.project()
        err = self.error(self.api.project_usage, "widgets")
        self.assertEqual(err.status, 503)
        self.assertIn("usage.py is not installed", err.detail)

    def test_usage_of_an_unknown_project(self):
        self.assertEqual(self.error(self.api.project_usage, "ghost").status, 404)


class Errors(PluginBase):
    def test_script_failures_become_http_errors_with_the_stderr_line(self):
        err = self.error(self.api.get_project, "ghost")
        self.assertEqual((err.status, err.detail), (404, "projects.py: no project with slug 'ghost'"))
        self.project()
        repo2 = self.make_repo("w2", remote="https://github.com/acme/w2.git")
        err = self.error(self.api.add_project, {"slug": "widgets", "client": "acme", "path": str(repo2)})
        self.assertEqual(err.status, 409)
        self.assertIn("already exists", err.detail)
        plain = self.tmp / "plain"
        plain.mkdir()
        err = self.error(self.api.add_project, {"slug": "p", "client": "acme", "path": str(plain)})
        self.assertEqual(err.status, 500)
        self.assertIn("not a git repository", err.detail)
        self.assertEqual(len(err.detail.splitlines()), 1)

    def test_invalid_input_is_refused_before_any_process_starts(self):
        spy = mock.patch.object(self.api.subprocess, "run", side_effect=AssertionError("a process was started"))
        with spy:
            for body in ({"slug": "Bad", "client": "acme", "path": "/x"},
                         {"slug": "a; rm -rf /", "client": "acme", "path": "/x"},
                         {"slug": "a", "client": "$(id)", "path": "/x"},
                         {"slug": "a", "client": "acme"},
                         {"slug": "a", "client": "acme", "path": "/x", "clone": "u"},
                         {"slug": "a", "client": "acme", "clone": "--upload-pack=touch /tmp/x"},
                         {"slug": "a", "client": "acme", "path": "/x\nnewline"},
                         {"slug": "a", "client": "acme", "path": "/x", "dest": "/y"},
                         {"slug": "a", "client": "acme", "path": "/x", "board": "Bad Board"},
                         {"slug": "a", "client": "acme", "path": "/x", "discordChannel": "12"},
                         {"slug": "a", "client": "acme", "path": 5},
                         {"slug": 7, "client": "acme", "path": "/x"},
                         "not an object", None, []):
                self.assertEqual(self.error(self.api.add_project, body).status, 400, body)
            for slug in ("A", "../etc", "a b", "a;b", "x" * 50):
                self.assertEqual(self.error(self.api.get_project, slug).status, 400, slug)
                self.assertEqual(self.error(self.api.delete_project, slug).status, 400, slug)
                self.assertEqual(self.error(self.api.patch_project, slug, {"client": "a"}).status, 400, slug)
            self.assertEqual(self.error(self.api.patch_project, "ok", {}).status, 400)
            self.assertEqual(self.error(self.api.patch_project, "ok", {"path": "/x"}).status, 400)
            self.assertEqual(self.error(self.api.patch_project, "ok", {"discordChannel": "zz"}).status, 400)
            self.assertEqual(self.error(self.api.patch_project, "ok", {"client": "Bad"}).status, 400)
            self.assertEqual(self.error(self.api.patch_project, "ok", {"notifyTarget": "a\nb"}).status, 400)
            self.assertEqual(self.error(self.api.list_projects, client="Bad").status, 400)

    def test_values_are_passed_as_arguments_never_through_a_shell(self):
        calls = []
        real = subprocess.run

        def spy(argv, *args, **kwargs):
            calls.append((argv, kwargs))
            return real(argv, *args, **kwargs)

        repo = self.make_repo("w", remote="https://github.com/acme/w.git")
        with mock.patch.object(self.api.subprocess, "run", side_effect=spy):
            self.api.add_project({"slug": "w", "client": "acme", "path": str(repo), "notifyTarget": "discord:1"})
        self.assertTrue(calls)
        for argv, kwargs in calls:
            self.assertIsInstance(argv, list)
            self.assertFalse(kwargs.get("shell"))

    def test_notify_target_with_shell_characters_is_one_argument_and_refused_by_the_script(self):
        repo = self.make_repo("w", remote="https://github.com/acme/w.git")
        err = self.error(self.api.add_project, {"slug": "w", "client": "acme", "path": str(repo),
                                                "notifyTarget": "discord:1;touch pwned"})
        self.assertIn(err.status, (400, 500))
        self.assertFalse((self.tmp / "pwned").exists())
        self.assertFalse((repo / "pwned").exists())

    def test_script_not_installed(self):
        with mock.patch.dict(os.environ, {"ISSUE_FLOW_PROJECTS_SCRIPT": str(self.tmp / "nope.py")}):
            err = self.error(self.api.list_projects)
        self.assertEqual(err.status, 503)
        self.assertIn("install.sh --dashboard-plugin", err.detail)

    def test_timeout_is_a_504(self):
        slow = self.tmp / "slow.py"
        slow.write_text("import time\ntime.sleep(30)\n")
        with mock.patch.dict(os.environ, {"ISSUE_FLOW_PROJECTS_SCRIPT": str(slow)}):
            with mock.patch.object(self.api, "LIST_TIMEOUT", 1):
                err = self.error(self.api.list_projects)
        self.assertEqual(err.status, 504)

    def test_output_that_is_not_json_is_a_500(self):
        bad = self.tmp / "bad.py"
        bad.write_text("print('hello')\n")
        with mock.patch.dict(os.environ, {"ISSUE_FLOW_PROJECTS_SCRIPT": str(bad)}):
            err = self.error(self.api.list_projects)
        self.assertEqual(err.status, 500)

    def test_script_that_fails_without_output(self):
        bad = self.tmp / "bad.py"
        bad.write_text("import sys\nsys.exit(3)\n")
        with mock.patch.dict(os.environ, {"ISSUE_FLOW_PROJECTS_SCRIPT": str(bad)}):
            err = self.error(self.api.list_projects)
        self.assertEqual(err.status, 500)
        self.assertIn("exited with 3", err.detail)


class Locations(unittest.TestCase):
    def test_home_is_the_install_location_when_installed_under_plugins(self):
        tmp = Path(tempfile.mkdtemp(prefix="plugin-loc-")).resolve()
        self.addCleanup(shutil.rmtree, tmp)
        installed = tmp / "home" / "plugins" / "issue-flow-projects" / "dashboard"
        installed.mkdir(parents=True)
        shutil.copy2(API, installed / "plugin_api.py")
        (tmp / "home" / "issue-flow").mkdir()
        shutil.copy2(SCRIPT, tmp / "home" / "issue-flow" / "projects.py")
        with mock.patch.dict(os.environ, {"HERMES_HOME": str(tmp / "other")}):
            os.environ.pop("ISSUE_FLOW_HERMES_HOME", None)
            module = load_api(installed / "plugin_api.py", "ifp_installed_copy")
            self.assertEqual(module.hermes_home(), tmp / "home")
            self.assertEqual(module.projects_script(tmp / "home"), tmp / "home" / "issue-flow" / "projects.py")
            self.assertEqual(module.usage_script(tmp / "home"),
                             tmp / "home" / "profiles" / "if-pm" / "skills" / "issue-flow-pm" / "scripts" / "usage.py")

    def test_a_plugins_folder_without_the_script_beside_it_is_not_taken_for_an_install(self):
        tmp = Path(tempfile.mkdtemp(prefix="plugin-loc-")).resolve()
        self.addCleanup(shutil.rmtree, tmp)
        folder = tmp / "plugins" / "issue-flow-projects" / "dashboard"
        folder.mkdir(parents=True)
        shutil.copy2(API, folder / "plugin_api.py")
        with mock.patch.dict(os.environ, {"HERMES_HOME": str(tmp / "elsewhere")}):
            os.environ.pop("ISSUE_FLOW_HERMES_HOME", None)
            self.assertEqual(load_api(folder / "plugin_api.py", "ifp_src_copy").hermes_home(), tmp / "elsewhere")

    def test_home_from_the_source_tree_falls_back_to_hermes_home_then_dot_hermes(self):
        with mock.patch.dict(os.environ, {"HERMES_HOME": "/some/home"}):
            os.environ.pop("ISSUE_FLOW_HERMES_HOME", None)
            self.assertEqual(load_api().hermes_home(), Path("/some/home"))
        with mock.patch.dict(os.environ, {"HOME": "/h"}):
            os.environ.pop("ISSUE_FLOW_HERMES_HOME", None)
            os.environ.pop("HERMES_HOME", None)
            self.assertEqual(load_api().hermes_home(), Path.home() / ".hermes")

    def test_explicit_override(self):
        with mock.patch.dict(os.environ, {"ISSUE_FLOW_HERMES_HOME": "/x/y"}):
            self.assertEqual(load_api().hermes_home(), Path("/x/y"))

    def test_hermes_next_to_this_python_is_used_when_not_on_path(self):
        api = load_api()
        with mock.patch.dict(os.environ, {"PATH": "/nonexistent-dir"}):
            os.environ.pop("ISSUE_FLOW_HERMES_BIN", None)
            beside = Path(sys.executable).parent / "hermes"
            with mock.patch.object(api.Path, "is_file", lambda self: self == beside or Path.is_file(self)):
                env = api.child_env()
        self.assertEqual(env.get("ISSUE_FLOW_HERMES_BIN"), str(beside))

    def test_an_explicit_hermes_bin_is_kept(self):
        api = load_api()
        with mock.patch.dict(os.environ, {"ISSUE_FLOW_HERMES_BIN": "/my/hermes"}):
            self.assertEqual(api.child_env()["ISSUE_FLOW_HERMES_BIN"], "/my/hermes")


def router_available():
    try:
        import fastapi  # noqa: F401
        import httpx  # noqa: F401
        from fastapi.testclient import TestClient  # noqa: F401
        return True
    except ImportError:
        return False


@unittest.skipUnless(router_available(), "fastapi or httpx is not importable in this interpreter: "
                     "the FastAPI router layer is not exercised (the route functions are, above)")
class RouterLayer(PluginBase):
    def setUp(self):
        super().setUp()
        from fastapi import FastAPI
        from fastapi.testclient import TestClient
        app = FastAPI()
        app.include_router(self.api.router, prefix="/api/plugins/issue-flow-projects")
        self.client = TestClient(app)
        self.base = "/api/plugins/issue-flow-projects"

    def test_every_route_is_mounted_under_the_plugin_prefix(self):
        found = {(m, r.path) for r in self.api.router.routes for m in r.methods}
        self.assertEqual(found, {("GET", "/projects"), ("GET", "/clients"), ("GET", "/projects/{slug}"),
                                 ("POST", "/projects"), ("PATCH", "/projects/{slug}"),
                                 ("DELETE", "/projects/{slug}"), ("GET", "/projects/{slug}/usage")})

    def test_full_round_trip_over_http(self):
        repo = self.make_repo("w", remote="https://github.com/acme/widgets.git")
        r = self.client.post(f"{self.base}/projects", json={"slug": "widgets", "client": "acme", "path": str(repo)})
        self.assertEqual(r.status_code, 200, r.text)
        self.assertEqual(r.json()["project"]["slug"], "widgets")
        self.assertEqual(self.client.get(f"{self.base}/projects").json()["projects"][0]["cards"], {})
        self.assertEqual(self.client.get(f"{self.base}/projects?cards=false").json()["projects"][0]["slug"], "widgets")
        self.assertEqual(self.client.get(f"{self.base}/clients").json(), {"clients": ["acme"]})
        self.assertTrue(self.client.get(f"{self.base}/projects/widgets").json()["project"]["exists"])
        r = self.client.patch(f"{self.base}/projects/widgets", json={"discordChannel": CHANNEL})
        self.assertEqual(r.json()["project"]["discordChannel"], CHANNEL)
        r = self.client.delete(f"{self.base}/projects/widgets?archive_board=true")
        self.assertEqual(r.json(), {"removed": "widgets", "boardArchived": True})

    def test_errors_carry_the_status_and_the_detail(self):
        r = self.client.get(f"{self.base}/projects/ghost")
        self.assertEqual((r.status_code, r.json()["detail"]), (404, "projects.py: no project with slug 'ghost'"))
        r = self.client.post(f"{self.base}/projects", json={"slug": "Bad", "client": "acme", "path": "/x"})
        self.assertEqual(r.status_code, 400)
        r = self.client.patch(f"{self.base}/projects/ghost", json={"client": "x"})
        self.assertEqual(r.status_code, 404)
        r = self.client.post(f"{self.base}/projects", content="not json", headers={"Content-Type": "application/json"})
        self.assertEqual(r.status_code, 422)

    def test_handlers_are_plain_functions_run_in_a_worker_thread(self):
        import inspect
        for route in self.api.router.routes:
            self.assertFalse(inspect.iscoroutinefunction(route.endpoint), route.path)


class Manifest(unittest.TestCase):
    """Against the manifest reference in extending-the-dashboard.md."""

    def setUp(self):
        self.manifest = json.loads((DASH / "manifest.json").read_text(encoding="utf-8"))

    def test_required_fields(self):
        m = self.manifest
        for key in ("name", "label", "entry"):
            self.assertIsInstance(m.get(key), str, key)
            self.assertTrue(m[key], key)
        self.assertIsInstance(m.get("tab"), dict)
        self.assertTrue(m["tab"]["path"].startswith("/"))

    def test_name_matches_the_plugin_directory_and_plugin_yaml(self):
        self.assertEqual(self.manifest["name"], PLUGIN.name)
        self.assertRegex(self.manifest["name"], r"^[a-z0-9][a-z0-9-]*$")
        yaml_text = (PLUGIN / "plugin.yaml").read_text()
        self.assertRegex(yaml_text, r"(?m)^name: issue-flow-projects$")

    def test_optional_fields_are_valid(self):
        m = self.manifest
        self.assertRegex(m["version"], r"^\d+\.\d+\.\d+$")
        self.assertIn(m["icon"], ICONS)
        self.assertRegex(m["tab"].get("position", "end"), r"^(end|(after|before):[a-z0-9-]+)$")
        self.assertNotIn("override", m["tab"])
        self.assertFalse(m["tab"].get("hidden", False))
        self.assertLessEqual(set(m), {"name", "label", "description", "icon", "version", "tab", "slots",
                                      "entry", "css", "api"})
        self.assertLessEqual(set(m["tab"]), {"path", "position", "override", "hidden"})

    def test_files_named_in_the_manifest_exist_inside_dashboard(self):
        for key in ("entry", "css", "api"):
            target = (DASH / self.manifest[key]).resolve()
            self.assertTrue(target.is_file(), key)
            target.relative_to(DASH.resolve())
        self.assertEqual(self.manifest["api"], "plugin_api.py")

    def test_plugin_api_exports_a_router_when_fastapi_exists(self):
        api = load_api()
        if router_available():
            self.assertIsNotNone(api.router)
        else:
            self.assertIsNone(api.router)

    def test_plugin_root_is_loadable_by_the_agent_side(self):
        text = (PLUGIN / "__init__.py").read_text()
        self.assertIn("def register(ctx)", text)


class Bundle(unittest.TestCase):
    def setUp(self):
        self.js = (DASH / "dist" / "index.js").read_text(encoding="utf-8")
        self.css = (DASH / "dist" / "style.css").read_text(encoding="utf-8")

    def test_no_external_url(self):
        for name, text in (("index.js", self.js), ("style.css", self.css)):
            self.assertNotRegex(text, r"https?://", name)
            self.assertNotIn("//cdn", text)
            self.assertNotRegex(text, r"@import|url\(", name)
        self.assertNotRegex(self.js, r"\bimport\s*\(|\bimport\s+.*\s+from\b|\brequire\(|\bXMLHttpRequest\b|\bWebSocket\b")
        self.assertNotRegex(self.js, r"(?<![.\w])fetch\(", "use SDK.fetchJSON, not fetch")

    def test_is_an_iife_that_registers_under_the_manifest_name(self):
        manifest = json.loads((DASH / "manifest.json").read_text())
        self.assertRegex(self.js, r"(?s)\(function \(\) \{.*\}\)\(\);\s*$")
        self.assertIn(f'window.__HERMES_PLUGINS__.register("{manifest["name"]}", ', self.js)
        self.assertEqual(self.js.count(".register("), 1)

    def test_uses_the_plugin_routes_only(self):
        paths = set(re.findall(r'request\("(/[^"]*)"', self.js))
        self.assertTrue(paths)
        self.assertIn('var API = "/api/plugins/issue-flow-projects";', self.js)
        for path in paths:
            self.assertTrue(path.startswith("/projects"), path)

    @unittest.skipUnless(shutil.which("node"), "node is not on PATH: the syntax check is skipped")
    def test_node_check(self):
        r = subprocess.run(["node", "--check", str(DASH / "dist" / "index.js")], capture_output=True, text=True)
        self.assertEqual(r.returncode, 0, r.stderr)

    @unittest.skipUnless(shutil.which("node"), "node is not on PATH: the SDK smoke run is skipped")
    def test_runs_against_a_stub_sdk_and_touches_only_documented_members(self):
        driver = textwrap.dedent("""
            const fs = require("fs");
            const used = {top: new Set(), hooks: new Set(), components: new Set(), utils: new Set()};
            function watch(target, bucket) {
              return new Proxy(target, {get(t, k) { if (typeof k === "string") used[bucket].add(k); return t[k]; }});
            }
            const element = (type, props, ...children) => ({type, props: props || {}, children});
            const React = {createElement: element, Fragment: "fragment"};
            const names = ["Card","CardHeader","CardTitle","CardContent","Badge","Button","Input","Label",
                           "Select","SelectOption","Separator","Tabs","TabsList","TabsTrigger","PluginSlot"];
            const components = {}; names.forEach(n => components[n] = n);
            const hooks = {useState: v => [typeof v === "function" ? v() : v, () => {}], useEffect: () => {},
                           useCallback: f => f, useMemo: f => f(), useRef: v => ({current: v}),
                           useContext: () => null, createContext: () => ({})};
            const calls = [];
            const sdk = {React, hooks, components, utils: {cn: () => "", timeAgo: () => "", isoTimeAgo: () => ""},
                         fetchJSON: (url, init) => { calls.push([url, init]); return new Promise(() => {}); }};
            const registered = [];
            global.window = {__HERMES_PLUGIN_SDK__: new Proxy(sdk, {get(t, k) { if (typeof k === "string") used.top.add(k); 
                               if (k === "hooks") return watch(t.hooks, "hooks");
                               if (k === "components") return watch(t.components, "components");
                               if (k === "utils") return watch(t.utils, "utils");
                               return t[k]; }}),
                             __HERMES_PLUGINS__: {register: (name, component) => registered.push([name, component])}};
            eval(fs.readFileSync(process.argv[2], "utf8"));
            const page = registered[0][1];
            const tree = page();
            const out = {name: registered[0][0], isFunction: typeof page === "function", tree: typeof tree,
                         used: Object.fromEntries(Object.entries(used).map(([k, v]) => [k, [...v].sort()])),
                         fetchCalls: calls.length};
            console.log(JSON.stringify(out));
        """)
        script = Path(tempfile.mkdtemp(prefix="ifp-node-")) / "driver.js"
        self.addCleanup(shutil.rmtree, script.parent)
        script.write_text(driver)
        r = subprocess.run(["node", str(script), str(DASH / "dist" / "index.js")], capture_output=True, text=True)
        self.assertEqual(r.returncode, 0, r.stderr)
        out = json.loads(r.stdout)
        self.assertEqual(out["name"], "issue-flow-projects")
        self.assertTrue(out["isFunction"])
        self.assertLessEqual(set(out["used"]["top"]), SDK_TOP)
        self.assertLessEqual(set(out["used"]["hooks"]), SDK_HOOKS)
        self.assertLessEqual(set(out["used"]["components"]), SDK_COMPONENTS)
        self.assertLessEqual(set(out["used"]["utils"]), SDK_UTILS)
        self.assertIn("SDK.fetchJSON(", self.js)
        self.assertIn("Card", out["used"]["components"])

    def test_style_uses_theme_variables_for_colours(self):
        self.assertIn("var(--color-border)", self.css)
        self.assertNotRegex(self.css, r"#[0-9a-fA-F]{3,8}\b")
        self.assertNotRegex(self.css, r"\brgba?\(")


# ---- the desktop half (section 10.5) -----------------------------------------------------------

# website/docs/developer-guide/desktop-plugin-sdk.md: "The plugin contract" (PluginContext), plus the
# members the same page shows elsewhere (ctx.files, ctx.runAction, ctx.listActions, ctx.i18n).
CTX_MEMBERS = {"source", "register", "registerMany", "registerSettingsPage", "rest", "socket", "onEvent",
               "onDispose", "setTimeout", "setInterval", "addEventListener", "os", "pet", "preview",
               "storage", "files", "runAction", "listActions", "i18n"}
DESKTOP_IMPORTS = {"@hermes/plugin-sdk", "react", "react/jsx-runtime"}     # "Pitfalls": the only three that resolve
NODE = shutil.which("node")


def plugin_routes():
    """(method, path template, handler parameter names) of every route of plugin_api.py."""
    text = API.read_text(encoding="utf-8")
    out = []
    for m in re.finditer(r'@router\.(get|post|patch|delete)\("([^"]+)"\)\s*\n\s*def \w+\(([^)]*)\)', text):
        params = {part.split(":")[0].strip() for part in m.group(3).split(",") if part.strip()}
        out.append((m.group(1).upper(), re.sub(r"\{[^}]*\}", "{}", m.group(2)), params))
    return out


def split_args(text, start):
    """The comma-separated top-level arguments of the call whose '(' is at text[start - 1]."""
    args, depth, cur, quote = [], 0, "", None
    for ch in text[start:]:
        if quote:
            cur += ch
            if ch == quote:
                quote = None
        elif ch in "'\"`":
            quote = ch
            cur += ch
        elif ch in "([{":
            depth += 1
            cur += ch
        elif ch in ")]}":
            if depth == 0:
                args.append(cur.strip())
                return args
            depth -= 1
            cur += ch
        elif ch == "," and depth == 0:
            args.append(cur.strip())
            cur = ""
        else:
            cur += ch
    raise AssertionError("unbalanced call")


def path_template(expression):
    """'/projects/' + encodeURIComponent(p.slug) + (archive ? '?archive_board=true' : '') -> /projects/{}?archive_board=true"""
    out, depth, term, terms, quote = "", 0, "", [], None
    for ch in expression + "+":
        if quote:
            term += ch
            if ch == quote:
                quote = None
        elif ch in "'\"":
            quote = ch
            term += ch
        elif ch in "([":
            depth += 1
            term += ch
        elif ch in ")]":
            depth -= 1
            term += ch
        elif ch == "+" and depth == 0:
            terms.append(term.strip())
            term = ""
        else:
            term += ch
    for t in terms:
        literals = re.findall(r"'([^']*)'", t)
        if t.startswith("'") and t.endswith("'") and len(literals) == 1:
            out += literals[0]
        elif t.startswith("("):                       # a ternary with a literal branch: take the non-empty one
            out += "".join(literals)
        else:
            out += "{}"
    return out


class DesktopHalf(unittest.TestCase):
    """plugins/issue-flow-projects/desktop/plugin.js (contract section 10.5)."""

    def setUp(self):
        self.js = DESKTOP.read_text(encoding="utf-8")

    def test_is_where_hermes_looks_and_named_like_its_folder(self):
        # desktop_plugin_halves.desktop_source: a root plugin.js wins, else desktop/plugin.js.
        self.assertFalse((PLUGIN / "plugin.js").exists(), "a root plugin.js would win over desktop/plugin.js")
        self.assertRegex(self.js, r"const ID = 'issue-flow-projects'")
        self.assertRegex(self.js, r"(?m)^\s+id: ID,")
        self.assertEqual(json.loads((DASH / "manifest.json").read_text())["name"], "issue-flow-projects")
        links = [p for p in PLUGIN.rglob("*") if p.is_symlink()]
        self.assertEqual(links, [], "Hermes refuses a desktop half that contains a link")

    def test_no_external_url_no_other_import_no_build_syntax(self):
        self.assertNotRegex(self.js, r"https?://")
        self.assertNotRegex(self.js, r"\bimport\s*\(|\brequire\(|\bfetch\(|\bXMLHttpRequest\b|\bWebSocket\b|<webview")
        specifiers = set(re.findall(r"(?m)^import\s[^;]*?from\s+'([^']+)'", self.js))
        self.assertTrue(specifiers)
        self.assertLessEqual(specifiers, DESKTOP_IMPORTS)
        self.assertEqual(len(re.findall(r"(?m)^import\b", self.js)), len(specifiers))
        self.assertRegex(self.js, r"(?m)^export default \{")
        self.assertNotRegex(self.js, r"(?m)^\s*return\s*<[A-Za-z]", "JSX does not parse in a disk plugin")

    def test_colours_come_from_theme_variables(self):
        self.assertNotRegex(self.js, r"#[0-9a-fA-F]{3,8}\b")
        self.assertNotRegex(self.js, r"\brgba?\(|\bhsla?\(")
        self.assertRegex(self.js, r"var\(--ui-")

    @unittest.skipUnless(NODE, "node is not on PATH: the syntax check of desktop/plugin.js is skipped")
    def test_node_check_as_a_module(self):
        r = subprocess.run([NODE, "--check", "--input-type=module", "-"], input=self.js, capture_output=True, text=True)
        self.assertEqual(r.returncode, 0, r.stderr)

    def test_every_rest_path_is_a_route_of_the_backend(self):
        routes = plugin_routes()
        self.assertGreaterEqual(len(routes), 7)
        calls = []
        for m in re.finditer(r"\bcall\('(GET|POST|PATCH|DELETE)',", self.js):
            args = split_args(self.js, m.end())
            calls.append((m.group(1), path_template(args[0])))
        self.assertGreaterEqual(len(calls), 6)
        seen = set()
        for method, template in calls:
            path, _, query = template.partition("?")
            matching = [r for r in routes if r[0] == method and r[1] == path]
            self.assertTrue(matching, f"{method} {template} is not a route of plugin_api.py: {routes}")
            for name in re.findall(r"([a-z_]+)=", query):
                self.assertIn(name, matching[0][2], f"{template}: {name} is not a parameter of the route")
            seen.add((method, path))
        self.assertEqual(seen, {("GET", "/projects"), ("POST", "/projects"), ("PATCH", "/projects/{}"),
                                ("DELETE", "/projects/{}"), ("GET", "/projects/{}/usage")})
        self.assertEqual(len(re.findall(r"ctx\.rest\(", self.js)), 1, "one door to the backend")
        self.assertNotRegex(self.js, r"""['"`]/api/plugins""", "ctx.rest paths are relative to the plugin's namespace")
        self.assertNotIn("..", "".join(t for _, t in calls))

    @unittest.skipUnless(NODE, "node is not on PATH: the SDK stub run of desktop/plugin.js is skipped")
    def test_stub_sdk_run(self):
        tmp = Path(tempfile.mkdtemp(prefix="ifp-desktop-")).resolve()
        self.addCleanup(shutil.rmtree, tmp)
        for name, files in (("@hermes/plugin-sdk", {"index.mjs": "sdk.mjs"}),
                            ("react", {"index.mjs": "react.mjs", "jsx-runtime.mjs": "jsx-runtime.mjs"})):
            module = tmp / "node_modules" / name
            module.mkdir(parents=True)
            for target, source in files.items():
                shutil.copy2(DESKTOP_FIX / source, module / target)
            exports = {".": "./index.mjs"}
            if name == "react":
                exports["./jsx-runtime"] = "./jsx-runtime.mjs"
            (module / "package.json").write_text(json.dumps({"name": name, "type": "module", "exports": exports}))
        shutil.copy2(DESKTOP, tmp / "plugin.mjs")
        shutil.copy2(DESKTOP_FIX / "driver.mjs", tmp / "driver.mjs")
        r = subprocess.run([NODE, str(tmp / "driver.mjs"), str(tmp / "plugin.mjs")], capture_output=True, text=True,
                           cwd=str(tmp), timeout=60)
        self.assertEqual(r.returncode, 0, r.stderr[-3000:])
        self.out = json.loads(r.stdout)
        self.check_contract()
        self.check_loading()
        self.check_errors()
        self.check_actions()

    # -- checks on the node run; each reads self.out ---------------------------------------------

    def check_contract(self):
        out = self.out
        self.assertEqual((out["id"], out["name"]), ("issue-flow-projects", "Projects"))
        self.assertEqual(out["keys"], ["id", "name", "register"])
        reg = out["scenarios"]["register"]
        pages = [c for c in reg["registered"] if c["area"] == reg["areas"]["routes"]]
        navs = [c for c in reg["registered"] if c["area"] == reg["areas"]["nav"]]
        self.assertEqual(len(reg["registered"]), 2, "exactly one page and one nav entry")
        self.assertEqual((len(pages), len(navs)), (1, 1))
        self.assertTrue(pages[0]["hasRender"])
        self.assertEqual(navs[0]["data"], {"path": pages[0]["data"]["path"], "label": "Projects", "codicon": "project"})
        self.assertTrue(pages[0]["data"]["path"].startswith("/"))
        self.assertLessEqual(set(reg["touched"]), CTX_MEMBERS)
        self.assertEqual(reg["restCalls"], 0, "register() asks the backend nothing")

    def check_loading(self):
        steps = {s["label"]: s for s in self.out["scenarios"]["loading"]["steps"]}
        self.assertEqual(steps["mounted"]["calls"][0][:2], ["GET", "/projects?cards=false"])
        self.assertIn("Loading the registry", steps["mounted"]["text"])
        for label in ("registry", "registry-later"):       # registry visible, counts still being read
            text = steps[label]["text"]
            self.assertEqual([c[1] for c in steps[label]["calls"]], ["/projects?cards=false", "/projects?cards=true"])
            for word in ("widgets", "gadgets", "zed", "acme (2)", "zeta (1)", "github acme/widgets", "/src/widgets",
                         "if-widgets", "123456789012345678"):
                self.assertIn(word, text)
            self.assertLess(text.index("acme (2)"), text.index("zeta (1)"), "grouped by client, sorted")
            self.assertIn("loading…", text)
            self.assertNotIn("unavailable", text)
        self.assertGreater(steps["registry"]["calls"][1][2], 180_000, "longer than the backend's 180 s")
        done = steps["counts"]["text"]
        self.assertIn("todo 2", done)
        self.assertIn("done 1", done)
        self.assertIn("no cards", done)
        self.assertIn("unavailable", done)
        self.assertNotIn("loading", done)
        fail = {s["label"]: s["text"] for s in self.out["scenarios"]["countsFail"]["steps"]}
        self.assertNotIn("unavailable", fail["before"])
        self.assertIn("unavailable", fail["after"])
        self.assertIn("Card counts could not be read: projects.py did not finish in 180 seconds", fail["after"])
        self.assertIn("widgets", fail["after"], "the registry stays on screen")

    def check_errors(self):
        f = self.out["scenarios"]["failures"]
        self.assertIn("projects.py is not installed at /h/issue-flow/projects.py; run install.sh --dashboard-plugin", f["http"]["text"])
        self.assertNotIn('{"detail"', f["http"]["text"])
        self.assertIn("Plugin not found", f["notMounted"]["text"])
        self.assertIn("plugins enable issue-flow-projects", f["notMounted"]["text"])
        self.assertIn("Hermes API returned HTML", f["plain"]["text"])
        self.assertIn("No answer within 60 seconds", f["aborted"]["text"])
        self.assertIn("just a string", f["string"]["text"])
        self.assertIn("desktop bridge unavailable", f["syncThrow"]["text"])
        for name, value in f.items():
            self.assertNotIn("loading…", value["text"], name)

    def check_actions(self):
        sc = self.out["scenarios"]
        remove = sc["remove"]
        self.assertIn("Confirm remove", remove["confirmShown"])
        self.assertIn("The clone and the board stay", remove["confirmShown"])
        self.assertEqual(remove["callsAfterRemoveClick"], 0, "nothing is sent before the confirm")
        self.assertFalse(remove["afterCancel"])
        self.assertEqual(remove["callsAfterCancel"], 0)
        self.assertEqual(remove["deleteCall"], [["DELETE", "/projects/widgets?archive_board=true", None, 620000]])
        self.assertEqual(remove["reloadCalls"], ["/projects?cards=false"])
        channel = sc["channel"]
        self.assertIn("17 to 20 digits", channel["invalid"])
        self.assertEqual(channel["callsAfterInvalid"], 0)
        self.assertEqual(channel["patch"], [["PATCH", "/projects/widgets", {"discordChannel": "987654321098765432"}, 620000]])
        self.assertIn("discord channel '1' is not valid", channel["patchError"])
        self.assertEqual(sc["unbind"]["unbind"], [["PATCH", "/projects/widgets", {"discordChannel": None}, 620000]])
        usage = sc["usage"]
        self.assertTrue(usage["loading"])
        self.assertEqual(usage["call"], [["GET", "/projects/widgets/usage", None, 620000]])
        self.assertIn("Usage of widgets (board if-widgets)", usage["report"])
        self.assertIn("3 runs, 9 requests, 100 input and 50 output tokens, estimated cost $0.50", usage["report"])
        self.assertIn("if-worker", usage["report"])
        self.assertFalse(usage["closed"])
        add = sc["add"]
        self.assertTrue(add["formShown"])
        self.assertIn("Client: lowercase letters", add["invalid"])
        self.assertEqual(add["callsAfterInvalid"], 0)
        self.assertEqual(add["post"], [["POST", "/projects", {"client": "acme", "slug": "newone", "path": "/src/newone",
                                                              "discordChannel": "123456789012345678"}, 620000]])
        self.assertTrue(add["busy"])
        self.assertEqual(add["reload"], ["/projects?cards=false"])
        body = add["clonePost"][0][2]
        self.assertEqual(body["clone"], "git@example.org:acme/cloned.git")
        self.assertEqual(body["dest"], "/src/acme/cloned")
        self.assertNotIn("path", body)
        self.assertIn("slug 'cloned' already exists", add["cloneError"])
        allowed = {"client", "slug", "path", "clone", "dest", "board", "discordChannel", "notifyTarget"}
        self.assertLessEqual(set(body), allowed)
        self.assertIn("No project yet", sc["empty"]["empty"])


if __name__ == "__main__":
    unittest.main()
