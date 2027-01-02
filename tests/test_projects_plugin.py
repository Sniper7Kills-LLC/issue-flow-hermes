"""Tests for plugins/issue-flow-projects (contract sections 10.4, 10.5, 11.5, 11.6 and 12.5): backend functions, the
FastAPI router, the manifest, the dashboard bundle and the desktop half (desktop/plugin.js).

The backend tests call the plain route functions of plugin_api.py with the real
scripts/projects.py and the fake `hermes` and `gh` of tests/fixtures/projects/. The router test
needs `fastapi` and `httpx` (Hermes provides fastapi at run time) and is skipped without them. The
bundle tests run `node` when it is on PATH and skip with a reason otherwise. The desktop half is
imported by node against stub SDK modules (tests/fixtures/projects/desktop/) and mounted in a small
test renderer; no Hermes app, gateway or network is involved.
"""

import argparse
import contextlib
import fcntl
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
import threading
import time
import types
import unittest
from pathlib import Path
from unittest import mock

try:
    from tests.test_projects import Base, CHANNEL, CHANNEL2, FIX, SCRIPT, FakeDiscord, TOKEN, GUILD, SpecBase, key_of, \
        RemoteBase
    from tests.test_transfer import BoardBase, REFUSED
except ImportError:      # `unittest discover -s tests` imports the modules by their bare names
    from test_projects import Base, CHANNEL, CHANNEL2, FIX, SCRIPT, FakeDiscord, TOKEN, GUILD, SpecBase, RemoteBase, key_of
    from test_transfer import BoardBase, REFUSED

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
        for name in ("DISCORD_BOT_TOKEN", "ISSUE_FLOW_DISCORD_API", "GITHUB_TOKEN", "GH_TOKEN"):
            os.environ.pop(name, None)      # a test never uses a real credential or reaches the real services
        for name in ("HERMES_KANBAN_TASK", "HERMES_DELEGATED_CHILD_CONTEXT"):
            os.environ.pop(name, None)      # the tests can run in a card, which cannot release a hold (contract 12.191)
        self.api = load_api()
        # No test starts a ticket server by accident: the scripts run without a ticket (the ticket server has its own tests).
        patcher = mock.patch.object(self.api.TICKETS, "take", return_value=None)
        patcher.start()
        self.addCleanup(patcher.stop)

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

    def test_usage_of_a_project_of_another_owner_is_a_409_without_a_hermes_call(self):
        self.project()
        data = json.loads(self.registry.read_text())
        data["projects"][0]["owner"] = "thebeast"
        self.registry.write_text(json.dumps(data))
        before = self.calls()
        err = self.error(self.api.project_usage, "widgets")
        self.assertEqual((err.status, err.detail), (
            409, "projects.py: project 'widgets' is owned by machine 'thebeast'; change it on that machine"))
        self.assertEqual(self.calls(), before)


class SecondVersionRoutes(PluginBase):
    """Section 11.5: settings, clients, Discord channels, GitHub owners and the new fields of POST /projects."""

    def setUp(self):
        super().setUp()
        self.source = self.make_repo("seed", files={"README.md": "x\n"})
        env = {"FAKE_GH_SOURCE": str(self.source), "FAKE_GH_LOGIN": "me", "FAKE_GH_ORGS": "acme-org"}
        patcher = mock.patch.dict(os.environ, env)
        patcher.start()
        self.addCleanup(patcher.stop)

    def no_process(self):
        return mock.patch.object(self.api.subprocess, "run", side_effect=AssertionError("a process was started"))

    def test_settings_get_and_put_flat_nested_and_null(self):
        got = self.api.get_settings()
        self.assertEqual(got["settings"]["pmProfile"], "if-pm")
        self.assertEqual(got["file"], {})
        out = self.api.put_settings({"dataDir": "~/code", "github.visibility": "public",
                                     "discord": {"freeResponse": False, "guildId": GUILD}})
        self.assertEqual(out["settings"]["dataDir"], "~/code")
        self.assertEqual(out["settings"]["github"]["visibility"], "public")
        self.assertIs(out["settings"]["discord"]["freeResponse"], False)
        self.assertEqual(out["settings"]["discord"]["guildId"], GUILD)
        self.assertEqual(self.api.get_settings(), out)
        out = self.api.put_settings({"github": {"visibility": None}, "discord.guildId": None})
        self.assertEqual(out["settings"]["github"]["visibility"], "private")
        self.assertIsNone(out["settings"]["discord"]["guildId"])

    def test_settings_ideas_notify_keys_flat_nested_and_validated(self):
        out = self.api.put_settings({"ideas": {"notifyChannel": GUILD}, "ideas.notifyUser": "900000000000000003"})
        self.assertEqual(out["settings"]["ideas"], {"notifyChannel": GUILD, "notifyUser": "900000000000000003"})
        self.assertEqual(self.api.get_settings(), out)
        out = self.api.put_settings({"ideas.notifyChannel": None, "ideas.notifyUser": None})
        self.assertEqual(out["settings"]["ideas"], {"notifyChannel": None, "notifyUser": None})
        for body in ({"ideas.notifyChannel": "12"}, {"ideas": {"notifyUser": "abc"}}):
            err = self.error(self.api.put_settings, body)
            self.assertEqual(err.status, 400, body)
        with self.no_process():
            self.assertEqual(self.error(self.api.put_settings, {"ideas": {"nope": "1"}}).status, 400)

    def test_a_value_that_starts_with_a_dash_is_a_value_not_an_option(self):
        out = self.api.put_settings({"dataDir": "-weird"})
        self.assertEqual(out["settings"]["dataDir"], "-weird")

    def test_settings_input_is_validated_before_a_process_starts_and_by_the_script(self):
        with self.no_process():
            for body in ({}, {"nope": "x"}, {"dataDir": 5}, {"dataDir": ""}, {"dataDir": "a\nb"}, {"dataDir": ["x"]},
                         {"github": {"nope": 1}}, "text", None, []):
                self.assertEqual(self.error(self.api.put_settings, body).status, 400, body)
        for body in ({"github.visibility": "secret"}, {"pmProfile": "Bad Name"}, {"discord.guildId": "12"},
                     {"discord.freeResponse": "maybe"}):
            err = self.error(self.api.put_settings, body)
            self.assertEqual(err.status, 400, body)
            self.assertEqual(len(err.detail.splitlines()), 1)

    def test_clients_full_add_patch_delete(self):
        self.assertEqual(self.api.list_clients_full(), {"clients": []})
        out = self.api.add_client({"slug": "acme", "name": "Acme Corp", "githubOwner": "acme-org",
                                   "discordCategory": CHANNEL, "dataDir": "~/acme"})
        self.assertEqual(out["client"]["name"], "Acme Corp")
        self.assertEqual(self.api.list_clients_full()["clients"][0]["projects"], 0)
        out = self.api.patch_client("acme", {"name": "Acme Inc", "githubOwner": None, "dataDir": ""})
        self.assertEqual((out["client"]["name"], out["client"]["githubOwner"], out["client"]["dataDir"]),
                         ("Acme Inc", None, None))
        self.assertEqual(out["client"]["discordCategory"], CHANNEL, "a field that is not named is kept")
        self.project("w", "acme")
        err = self.error(self.api.delete_client, "acme")
        self.assertEqual(err.status, 409)
        self.api.delete_project("w")
        self.assertEqual(self.api.delete_client("acme"), {"removed": "acme"})
        self.assertEqual(self.api.list_clients(), {"clients": []})

    def test_client_errors(self):
        self.api.add_client({"slug": "acme"})
        self.assertEqual(self.error(self.api.add_client, {"slug": "acme"}).status, 409)
        self.assertEqual(self.error(self.api.patch_client, "ghost", {"name": "x"}).status, 404)
        self.assertEqual(self.error(self.api.delete_client, "ghost").status, 404)
        with self.no_process():
            for body in ({}, {"slug": "Bad"}, {"slug": "x", "name": "a" * 81}, {"slug": "x", "discordCategory": "12"},
                         {"slug": "x", "dataDir": 5}, "no", None):
                self.assertEqual(self.error(self.api.add_client, body).status, 400, body)
            for body in ({}, {"path": "/x"}, {"discordCategory": "zz"}, {"name": "x" * 90}, "no"):
                self.assertEqual(self.error(self.api.patch_client, "acme", body).status, 400, body)
            for slug in ("A", "a b", "../x"):
                self.assertEqual(self.error(self.api.patch_client, slug, {"name": "x"}).status, 400, slug)
                self.assertEqual(self.error(self.api.delete_client, slug).status, 400, slug)

    def test_github_owners(self):
        self.assertEqual(self.api.github_owners(), {"login": "me", "orgs": ["acme-org"], "default": "acme-org"})
        with mock.patch.dict(os.environ, {"ISSUE_FLOW_GH_BIN": str(self.tmp / "no")}):
            err = self.error(self.api.github_owners)
        self.assertEqual(err.status, 503)

    def test_discord_channels_and_create(self):
        fake = FakeDiscord(channels={GUILD: []})
        self.addCleanup(fake.stop)
        env = {"DISCORD_BOT_TOKEN": TOKEN, "ISSUE_FLOW_DISCORD_API": fake.url}
        with mock.patch.dict(os.environ, env):
            self.api.add_client({"slug": "acme", "name": "Acme"})
            made = self.api.create_discord_channel({"name": "Widgets Chat", "client": "acme", "topic": "hi"})
            self.assertEqual(made["created"], {"category": True, "channel": True})
            self.assertEqual(made["channel"]["name"], "widgets-chat")
            listed = self.api.discord_channels()
            self.assertEqual([c["name"] for c in listed["channels"]], ["widgets-chat"])
            self.assertEqual(listed["guild"], {"id": GUILD, "name": "Acme HQ"})
            self.assertEqual(self.error(self.api.create_discord_channel, {"name": "x", "client": "ghost"}).status, 404)
            for body in ({}, {"name": "x", "client": "Bad"}, {"name": "x", "category": "12"},
                         {"name": "x", "client": "acme", "category": CHANNEL}, {"name": "a\nb"}, "no"):
                self.assertEqual(self.error(self.api.create_discord_channel, body).status, 400, body)
        env.pop("DISCORD_BOT_TOKEN")
        with mock.patch.dict(os.environ, {"ISSUE_FLOW_DISCORD_API": fake.url}):
            os.environ.pop("DISCORD_BOT_TOKEN", None)
            err = self.error(self.api.discord_channels)
        self.assertEqual(err.status, 503)
        self.assertIn("no Discord bot token", err.detail)

    def test_a_missing_manage_channels_permission_is_a_403_with_the_script_text(self):
        fake = FakeDiscord(channels={GUILD: []})
        self.addCleanup(fake.stop)
        fake.script[("POST", f"/guilds/{GUILD}/channels")] = [(403, {"message": "Missing Permissions"}, {})]
        with mock.patch.dict(os.environ, {"DISCORD_BOT_TOKEN": TOKEN, "ISSUE_FLOW_DISCORD_API": fake.url}):
            err = self.error(self.api.create_discord_channel, {"name": "x"})
        self.assertEqual(err.status, 403)
        self.assertIn("Manage Channels permission", err.detail)
        self.assertNotIn(TOKEN, err.detail)

    def test_add_with_a_new_repository_and_a_new_channel(self):
        self.fake_state(useRoutes={"applied": False, "reason": "config_unreadable"})
        fake = FakeDiscord(channels={GUILD: []})
        self.addCleanup(fake.stop)
        with mock.patch.dict(os.environ, {"DISCORD_BOT_TOKEN": TOKEN, "ISSUE_FLOW_DISCORD_API": fake.url}):
            out = self.api.add_project({"slug": "widgets", "client": "acme", "createRepo": "acme-org/widgets",
                                        "visibility": "internal", "description": "-A description", "discordCreate": True,
                                        "discordName": "Widget Talk"})
        self.assertTrue(out["created"]["repo"])
        self.assertEqual(out["project"]["forge"]["owner"], "acme-org")
        self.assertEqual(fake.posts()[1]["name"], "widget-talk")
        calls = [json.loads(l) for l in self.gh_log.read_text().splitlines()]
        self.assertEqual(calls[1], ["repo", "create", "acme-org/widgets", "--internal", "--add-readme",
                                    "--description", "-A description"])
        self.assertEqual({
            "restartNeeded": True,
            "reason": "the running gateway did not take the new routes: the gateway answered config_unreadable; "
                      "they apply after `hermes -p default gateway restart`",
            "command": "hermes -p default gateway restart"}, out["gateway"])

    def test_add_new_fields_are_validated_before_any_process(self):
        base = {"slug": "w", "client": "acme"}
        with self.no_process():
            for extra in ({}, {"createRepo": "a/b", "path": "/x"}, {"createRepo": "a/b", "clone": "u"},
                          {"createRepo": "a/b", "visibility": "secret"}, {"path": "/x", "visibility": "public"},
                          {"path": "/x", "description": "d"}, {"createRepo": "a/b", "description": "x" * 400},
                          {"createRepo": "a/b", "discordCreate": "yes"}, {"createRepo": 5},
                          {"createRepo": "a/b", "discordCreate": True, "discordChannel": CHANNEL},
                          {"path": "/x", "discordName": "n"}, {"path": "/x", "discordCreate": True, "discordName": "a\nb"},
                          {"path": "/x", "dest": "/y"}):
                self.assertEqual(self.error(self.api.add_project, dict(base, **extra)).status, 400, extra)

    def test_add_without_a_channel(self):
        """Contract 12.168: `noDiscord` is `--no-discord`, and it does not go with a channel."""
        base = {"slug": "w", "client": "acme", "path": "/x"}
        both = "give {} or noDiscord, not both"
        with self.no_process():
            for more, detail in (({"noDiscord": "yes"}, "noDiscord is not valid: true or false"),
                                 ({"noDiscord": None}, "noDiscord is not valid: true or false"),
                                 ({"noDiscord": True, "discordCreate": True}, both.format("discordCreate")),
                                 ({"noDiscord": True, "discordChannel": CHANNEL}, both.format("discordChannel"))):
                err = self.error(self.api.add_project, {**base, **more})
                self.assertEqual((err.status, err.detail), (400, detail))
        with mock.patch.object(self.api, "projects_cli", side_effect=lambda args: args):
            argv = ["add", "--slug", "w", "--client", "acme", "--path", "/x"]
            self.assertEqual(self.api.add_project({**base, "noDiscord": True}), [*argv, "--no-discord"])
            self.assertEqual(self.api.add_project({**base, "noDiscord": False}), argv)

    def test_new_values_are_passed_as_single_arguments(self):
        calls = []
        real = subprocess.run

        def spy(argv, *a, **k):
            calls.append(argv)
            return real(argv, *a, **k)
        body = {"slug": "w", "client": "acme", "createRepo": "--upload-pack=x", "description": "-d; touch pwned",
                "discordCreate": True, "discordName": "$(id)"}
        with mock.patch.object(self.api.subprocess, "run", side_effect=spy):
            self.error(self.api.add_project, body)
        argv = calls[0]
        self.assertIn("--create-repo=--upload-pack=x", argv)
        self.assertIn("--description=-d; touch pwned", argv)
        self.assertIn("--discord-name=$(id)", argv)
        self.assertFalse((self.tmp / "pwned").exists())

    def test_usage_uses_the_pm_profile_of_the_settings(self):
        self.project()
        self.api.put_settings({"pmProfile": "boss"})
        usage = self.home / "profiles" / "boss" / "skills" / "issue-flow-pm" / "scripts" / "usage.py"
        usage.parent.mkdir(parents=True)
        usage.write_text("import json, sys\nprint(json.dumps({'argv': sys.argv[1:]}))\n")
        self.assertEqual(self.api.project_usage("widgets")["argv"][:2], ["--board", "if-widgets"])

    def test_show_and_list_carry_the_state(self):
        self.project()
        self.assertEqual(self.api.get_project("widgets")["project"]["state"]["exists"], True)
        self.assertIn("state", self.api.list_projects(cards=False)["projects"][0])

    def test_the_existing_clients_route_keeps_its_shape(self):
        self.project("a", "globex")
        self.project("b", "acme")
        self.assertEqual(self.api.list_clients(), {"clients": ["acme", "globex"]})

    def test_status_for_the_new_messages(self):
        f = self.api.status_for
        self.assertEqual(f("projects.py: no client with slug 'x'"), 404)
        self.assertEqual(f("projects.py: client 'x' is still used by project 'y'"), 409)
        self.assertEqual(f("projects.py: GitHub repository a/b already exists; add it with --clone"), 409)
        self.assertEqual(f("projects.py: no Discord bot token: DISCORD_BOT_TOKEN is not in the environment of this process"), 503)
        self.assertEqual(f("projects.py: the bot lacks the Manage Channels permission in this server"), 403)
        self.assertEqual(f("projects.py: Discord is rate limiting this bot (HTTP 429)"), 429)
        self.assertEqual(f("projects.py: something else"), 500)


class SpecRoutes(PluginBase, SpecBase):
    """Contract 11.7: the four spec routes, each one call of `projects.py spec ...`."""

    def no_process(self):
        return mock.patch.object(self.api.subprocess, "run", side_effect=AssertionError("a process was started"))

    def test_show_and_page_return_what_the_script_prints(self):
        shown = self.api.get_spec("widgets")
        self.assertEqual(shown, self.show())
        self.assertEqual([p["id"] for p in shown["pages"]], ["index", "feature-intake", "feature-reports", "page-plan", None])
        page = self.api.get_spec_page("widgets", "html/feature-intake.html")
        self.assertEqual(page, self.page("html/feature-intake.html"))
        self.assertEqual(sorted(page), ["html", "path", "warnings"])
        self.assertGreater(len(page["html"]), 5000)
        self.assertIn("ifp-spec-nav", page["html"])

    def test_page_errors_carry_the_script_line_and_a_status(self):
        for path, status, text in (("../x.html", 400, "parent segment"), ("/etc/hosts.html", 400, "absolute"),
                                   ("spec.md", 400, "only .html files"), ("html/none.html", 404, "no such file"),
                                   ("html", 400, "only .html files")):
            err = self.error(self.api.get_spec_page, "widgets", path)
            self.assertEqual(err.status, status, (path, err.detail))
            self.assertIn(text, err.detail)
            self.assertEqual(len(err.detail.splitlines()), 1)
        (self.specs / "link.html").symlink_to(self.specs / "spec.html")
        self.assertIn("symbolic link", self.error(self.api.get_spec_page, "widgets", "link.html").detail)
        self.assertEqual(self.error(self.api.get_spec, "ghost").status, 404)
        with self.no_process():
            for path in ("", None, 5, "a" * 401, "a\nb.html", "a\x00.html"):
                self.assertEqual(self.error(self.api.get_spec_page, "widgets", path).status, 400, repr(path))
            self.assertEqual(self.error(self.api.get_spec_page, "A b", "spec.html").status, 400)
            self.assertEqual(self.error(self.api.get_spec, "../x").status, 400)

    def test_comment_add_and_remove(self):
        out = self.api.add_spec_comment("widgets", {"page": "feature-intake", "section": "intake-purpose",
                                                    "text": "--rm: a text that starts with dashes\nand has two lines.",
                                                    "author": "Ana"})
        c = out["comment"]
        self.assertEqual((c["page"], c["section"], c["status"], c["author"], out["open"]),
                         ("feature-intake", "intake-purpose", "open", "Ana", 1))
        self.assertEqual(c["body"], "--rm: a text that starts with dashes\nand has two lines.")
        self.assertEqual(self.api.get_spec("widgets")["comments"], [c])
        self.assertEqual(self.api.delete_spec_comment("widgets", c["id"]), {"removed": c["id"], "open": 0})
        self.assertEqual(self.api.get_spec("widgets")["comments"], [])
        whole = self.api.add_spec_comment("widgets", {"page": "index", "section": "", "text": "Whole page."})
        self.assertEqual(whole["comment"]["section"], "")

    def test_comment_statuses(self):
        mine = self.api.add_spec_comment("widgets", {"page": "index", "text": "Mine."})["comment"]
        self.review().write_bytes(self.review().read_bytes() + b"\n## [index] overview\nstatus: open\ndate: 2026-01-01\nTheirs.\n")
        theirs = [c for c in self.api.get_spec("widgets")["comments"] if c["body"] == "Theirs."][0]
        err = self.error(self.api.delete_spec_comment, "widgets", theirs["id"])
        self.assertEqual(err.status, 409)
        self.assertIn("was not added through this tool", err.detail)
        self.assertEqual(self.error(self.api.delete_spec_comment, "widgets", "c-0000000000").status, 404)
        err = self.error(self.api.add_spec_comment, "widgets", {"page": "feature-nope", "text": "x"})
        self.assertEqual((err.status, "is not valid" in err.detail), (400, True))
        err = self.error(self.api.add_spec_comment, "widgets", {"page": "index", "section": "nope", "text": "x"})
        self.assertEqual(err.status, 400)
        err = self.error(self.api.add_spec_comment, "widgets", {"page": "index", "text": "a\n## b"})
        self.assertEqual(err.status, 400)
        self.review().write_bytes(b"\xff\xfe not text")
        err = self.error(self.api.add_spec_comment, "widgets", {"page": "index", "text": "x"})
        self.assertEqual(err.status, 409)
        self.assertIn("not rewritten", err.detail)
        self.assertEqual(self.review().read_bytes(), b"\xff\xfe not text")
        (self.specs / "spec.md").unlink()
        err = self.error(self.api.add_spec_comment, "widgets", {"page": "index", "text": "x"})
        self.assertEqual((err.status, "has no docs/specs/spec.md" in err.detail), (404, True))
        self.assertTrue(mine["removable"])

    def test_comment_input_is_validated_before_any_process_starts(self):
        with self.no_process():
            for body in ({"text": "x"}, {"page": "index"}, {"page": "index", "text": ""}, {"page": "index", "text": "   "},
                         {"page": "../x", "text": "x"}, {"page": "a b", "text": "x"}, {"page": 5, "text": "x"},
                         {"page": "index", "text": 5}, {"page": "index", "text": "x" * 8001}, {"page": "index", "text": "bell\x07"},
                         {"page": "index", "text": "x", "section": "a b"}, {"page": "index", "text": "x", "section": 5},
                         {"page": "index", "text": "x", "section": "x" * 201},
                         {"page": "index", "text": "x", "author": "a" * 81}, {"page": "index", "text": "x", "author": 5},
                         {"page": "index", "text": "x", "unknown": 1}, "not an object", None, []):
                self.assertEqual(self.error(self.api.add_spec_comment, "widgets", body).status, 400, body)
            for comment_id in ("", "c-12", "../x", "c-0123456789; ls", "C-0123456789", None, 5):
                self.assertEqual(self.error(self.api.delete_spec_comment, "widgets", comment_id).status, 400, comment_id)
            self.assertEqual(self.error(self.api.add_spec_comment, "Bad", {"page": "index", "text": "x"}).status, 400)

    def test_the_text_reaches_the_script_as_one_argument(self):
        seen = []
        real = subprocess.run

        def spy(argv, *a, **kw):
            seen.append(argv)
            return real(argv, *a, **kw)
        with mock.patch.object(self.api.subprocess, "run", side_effect=spy):
            self.api.add_spec_comment("widgets", {"page": "index", "text": "$(id); `x` | y & z '\"quoted\"'"})
        argv = seen[0]
        self.assertIn("--text=$(id); `x` | y & z '\"quoted\"'", argv)
        self.assertEqual(sum(1 for a in argv if a.startswith("--text=")), 1)
        self.assertEqual(self.api.get_spec("widgets")["comments"][0]["body"], "$(id); `x` | y & z '\"quoted\"'")


# A stand-in for projects.py: it records its argument list and, when a --kickoff-file is named, the file's content
# (read while the script runs), then prints a JSON object or fails with the message in FAKE_IDEA_FAIL.
FAKE_IDEA_SCRIPT = textwrap.dedent("""
    import json, os, sys
    argv = sys.argv[1:]
    entry = {"argv": argv}
    for arg in argv:
        if arg.startswith("--kickoff-file="):
            path = arg.split("=", 1)[1]
            entry["kickoffPath"] = path
            entry["kickoff"] = open(path, encoding="utf-8").read()
            entry["mode"] = os.stat(path).st_mode & 0o777
    with open(os.environ["FAKE_IDEA_LOG"], "a") as handle:
        handle.write(json.dumps(entry) + "\\n")
    if os.environ.get("FAKE_IDEA_FAIL"):
        print(os.environ["FAKE_IDEA_FAIL"], file=sys.stderr)
        sys.exit(1)
    print(json.dumps({"ok": True}))
""")


class IdeaFake(PluginBase):
    """The plugin pointed at FAKE_IDEA_SCRIPT, with helpers to read what it was called with."""

    def setUp(self):
        super().setUp()
        self.fake = self.tmp / "fake_projects.py"
        self.fake.write_text(FAKE_IDEA_SCRIPT)
        self.log = self.tmp / "fake-idea.log"
        patcher = mock.patch.dict(os.environ, {"ISSUE_FLOW_PROJECTS_SCRIPT": str(self.fake), "FAKE_IDEA_LOG": str(self.log)})
        patcher.start()
        self.addCleanup(patcher.stop)
        os.environ.pop("FAKE_IDEA_FAIL", None)

    def runs(self):
        return [json.loads(line) for line in self.log.read_text().splitlines()] if self.log.exists() else []

    def tail(self, run):
        """The argument list after `--hermes-home <home>`."""
        self.assertEqual(run["argv"][:2], ["--hermes-home", str(self.home)])
        return run["argv"][2:]

    def timeouts(self):
        """Wrap subprocess.run of the plugin: the `timeout` of every call, then the real call."""
        seen, real = [], subprocess.run

        def spy(argv, *args, **kwargs):
            seen.append(kwargs.get("timeout"))
            return real(argv, *args, **kwargs)

        patcher = mock.patch.object(self.api.subprocess, "run", side_effect=spy)
        patcher.start()
        self.addCleanup(patcher.stop)
        return seen


class IdeaRoutes(IdeaFake):
    """Section 12.5: GET /ideas, GET /ideas/{slug}, POST /ideas, DELETE /ideas/{slug}."""

    def test_list_and_show_are_one_call_each_and_list_asks_for_no_room_state(self):
        seen = self.timeouts()
        self.assertEqual(self.api.list_ideas(), {"ok": True})
        self.assertEqual(self.api.get_idea("inventory"), {"ok": True})
        runs = self.runs()
        self.assertEqual([self.tail(r) for r in runs], [["idea", "list"], ["idea", "show", "--slug", "inventory"]])
        self.assertNotIn("--state", runs[0]["argv"], "a state read takes seconds for each idea")
        self.assertEqual(seen, [self.api.QUICK_TIMEOUT] * 2)

    def test_add_sends_the_kickoff_in_a_file_that_is_removed_afterwards(self):
        seen = self.timeouts()
        kickoff = "A stock system.\nLine two with $(touch x) and 'quotes' \"q\" and é 日本."
        out = self.api.add_idea({"client": "acme", "slug": "inventory", "name": "Inventory system",
                                 "members": ["if-pm", "if-product", "if-ux"], "kickoff": kickoff})
        self.assertEqual(out, {"ok": True})
        [run] = self.runs()
        path = run["kickoffPath"]
        self.assertEqual(self.tail(run), ["idea", "add", "--client", "acme", "--slug", "inventory", "--name=Inventory system",
                                          "--members=if-pm,if-product,if-ux", f"--kickoff-file={path}"])
        self.assertEqual(run["kickoff"], kickoff, "the text arrives whole")
        self.assertEqual(run["mode"], 0o600, "a file only this process can read")
        self.assertFalse(Path(path).exists(), "removed after the call")
        self.assertFalse(any("--kickoff=" in a or kickoff[:10] in a for a in run["argv"]), "never on the command line")
        self.assertEqual(seen, [180], "the call makes five gateway connections")
        self.assertEqual(self.api.IDEA_ADD_TIMEOUT, 180)

    def test_add_with_only_the_required_fields(self):
        self.api.add_idea({"client": "acme", "slug": "inv", "kickoff": "  x  "})
        [run] = self.runs()
        self.assertEqual(self.tail(run), ["idea", "add", "--client", "acme", "--slug", "inv", f"--kickoff-file={run['kickoffPath']}"])
        self.api.add_idea({"client": "acme", "slug": "inv2", "name": "", "members": None, "kickoff": "x"})
        self.assertNotIn("--name=", " ".join(self.runs()[1]["argv"]))
        self.assertFalse(any(a.startswith(("--name", "--members")) for a in self.runs()[1]["argv"]))

    def test_the_kickoff_file_is_removed_when_the_script_fails_and_when_it_times_out(self):
        with mock.patch.dict(os.environ, {"FAKE_IDEA_FAIL": "projects.py: idea 'inv' already exists"}):
            err = self.error(self.api.add_idea, {"client": "acme", "slug": "inv", "kickoff": "text"})
        self.assertEqual((err.status, err.detail), (409, "projects.py: idea 'inv' already exists"))
        [run] = self.runs()
        self.assertEqual(run["kickoff"], "text")
        self.assertFalse(Path(run["kickoffPath"]).exists())
        made = []
        real = tempfile.mkstemp

        def spy(*args, **kwargs):
            handle, path = real(*args, **kwargs)
            made.append(path)
            return handle, path

        with mock.patch.object(self.api.tempfile, "mkstemp", side_effect=spy), \
                mock.patch.object(self.api.subprocess, "run", side_effect=subprocess.TimeoutExpired("x", 180)):
            err = self.error(self.api.add_idea, {"client": "acme", "slug": "inv", "kickoff": "text"})
        self.assertEqual(err.status, 504)
        self.assertEqual(len(made), 1)
        self.assertFalse(Path(made[0]).exists(), "removed after a timeout")
        # and when the script is not installed
        with mock.patch.dict(os.environ, {"ISSUE_FLOW_PROJECTS_SCRIPT": str(self.tmp / "nope.py")}), \
                mock.patch.object(self.api.tempfile, "mkstemp", side_effect=spy):
            err = self.error(self.api.add_idea, {"client": "acme", "slug": "inv", "kickoff": "text"})
        self.assertEqual(err.status, 503)
        self.assertFalse(Path(made[-1]).exists())

    def test_add_accepts_the_limits(self):
        self.api.add_idea({"client": "a" * 41, "slug": "b" * 41, "name": "n" * 80, "members": ["if-pm", "a", "b", "c", "d", "e"],
                           "kickoff": "k" * 8000})
        self.assertEqual(len(self.runs()[0]["kickoff"]), 8000)
        self.api.add_idea({"client": "acme", "slug": "x", "kickoff": " " * 5 + "k" * 8000 + " " * 5})     # the script strips first
        self.api.add_idea({"client": "acme", "slug": "x", "members": ["if-pm", "if-product"], "kickoff": "k\tt\r\nl"})

    def test_every_invalid_add_is_a_400_before_any_process_or_file(self):
        good = {"client": "acme", "slug": "inv", "kickoff": "text"}
        bad = [{**good, "client": "Bad"}, {**good, "client": None}, {**good, "client": "$(id)"}, {**good, "slug": "a b"},
               {**good, "slug": "x" * 42}, {**good, "slug": 5}, {k: v for k, v in good.items() if k != "slug"},
               {**good, "name": "n" * 81}, {**good, "name": "two\nlines"}, {**good, "name": 7}, {**good, "name": "a\x07b"},
               {**good, "members": "if-pm,if-product"}, {**good, "members": ["if-pm"]}, {**good, "members": ["a"] * 2},
               {**good, "members": [f"p{i}" for i in range(7)]}, {**good, "members": ["if-pm", "Bad Name"]},
               {**good, "members": ["if-pm", 3]}, {**good, "members": ["if-pm", "../x"]},
               {k: v for k, v in good.items() if k != "kickoff"}, {**good, "kickoff": None}, {**good, "kickoff": ""},
               {**good, "kickoff": " \n\t "}, {**good, "kickoff": "k" * 8001}, {**good, "kickoff": 5}, {**good, "kickoff": ["x"]},
               {**good, "kickoff": "bad\x00byte"}, {**good, "kickoff": "bell\x07"}, "not an object", None, []]
        with mock.patch.object(self.api.subprocess, "run", side_effect=AssertionError("a process was started")), \
                mock.patch.object(self.api.tempfile, "mkstemp", side_effect=AssertionError("a file was made")):
            for body in bad:
                self.assertEqual(self.error(self.api.add_idea, body).status, 400, body)
            for slug in ("A", "../etc", "a b", "a;b", "x" * 50):
                self.assertEqual(self.error(self.api.get_idea, slug).status, 400, slug)
                self.assertEqual(self.error(self.api.delete_idea, slug).status, 400, slug)
        self.assertEqual(self.runs(), [])

    def test_delete_adds_disband_only_when_asked_and_has_a_timeout(self):
        seen = self.timeouts()
        self.api.delete_idea("inventory")
        self.api.delete_idea("inventory", False)
        self.api.delete_idea("inventory", True)
        self.assertEqual([self.tail(r) for r in self.runs()], [["idea", "remove", "--slug", "inventory"]] * 2
                         + [["idea", "remove", "--slug", "inventory", "--disband"]])
        self.assertEqual(seen, [self.api.QUICK_TIMEOUT] * 3)

    def test_script_errors_map_to_statuses(self):
        cases = [("projects.py: no idea with slug 'ghost'", 404), ("projects.py: idea 'inv' already exists", 409),
                 ("projects.py: a planning room has 2 to 6 members, not 1", 400),
                 ("projects.py: the members must include the pmProfile 'if-pm', the lead of the room", 400),
                 ("projects.py: members must not repeat a profile", 400), ("projects.py: kickoff must be 1 to 8000 characters", 400),
                 ("projects.py: no profile directory under /h/profiles for if-ux: create the profiles with install.sh --create-profiles", 503),
                 ("projects.py: the gateway does not serve the profile(s) if-ux: a running gateway serves a new profile after its next "
                  "profile rescan or a restart; the planning folder /d/_planning/inv is in place, run the same command again", 503),
                 ("projects.py: planning folder /d/_planning/inv is not empty and is not a git repository that holds idea.md", 409),
                 ("projects.py: groups.disband: the gateway refused", 500)]
        for message, status in cases:
            with mock.patch.dict(os.environ, {"FAKE_IDEA_FAIL": message}):
                for call in (self.api.list_ideas, lambda: self.api.get_idea("a"), lambda: self.api.delete_idea("a", True),
                             lambda: self.api.add_idea({"client": "acme", "slug": "inv", "kickoff": "x"})):
                    err = self.error(call)
                    self.assertEqual((err.status, err.detail), (status, message))

    def test_the_real_script_answers_an_empty_registry_and_unknown_ideas(self):
        with mock.patch.dict(os.environ, {"ISSUE_FLOW_PROJECTS_SCRIPT": str(SCRIPT)}):
            self.assertEqual(self.api.list_ideas(), {"ideas": []})
            for call in (lambda: self.api.get_idea("ghost"), lambda: self.api.delete_idea("ghost"),
                         lambda: self.api.delete_idea("ghost", True)):
                err = self.error(call)
                self.assertEqual((err.status, err.detail), (404, "projects.py: no idea with slug 'ghost'"))
            # no profile directories in this home: the script refuses before it touches a gateway; the file is gone
            made, real = [], tempfile.mkstemp

            def spy(*args, **kwargs):
                handle, path = real(*args, **kwargs)
                made.append(path)
                return handle, path

            with mock.patch.object(self.api.tempfile, "mkstemp", side_effect=spy):
                err = self.error(self.api.add_idea, {"client": "acme", "slug": "inv", "kickoff": "x"})
            self.assertEqual(err.status, 503, err.detail)
            self.assertIn("no profile directory under", err.detail)
            self.assertEqual(len(made), 1)
            self.assertFalse(Path(made[0]).exists())
            self.assertFalse(list(self.home.glob("**/inv")), "nothing was made for the idea")


class ParkedRoutes(PluginBase, RemoteBase):
    """GET /projects/{slug}/parked/{card} and POST .../answer (contract 12.22)."""

    def setUp(self):
        super().setUp()
        self.board({"id": "t_ab12", "title": "OPS: restart the gateway", "status": "blocked", "body": "Restart?",
                    "comments": [{"author": "if-pm", "body": "first", "created_at": 100}]})

    def board(self, card):
        self.remote_board([card])

    def test_both_routes_give_the_objects_of_the_commands(self):
        shown = self.api.get_parked("widgets", "t_ab12")
        self.assertEqual(shown, {"slug": "widgets", "owner": "thebeast", "card": "t_ab12", "kind": "OPS",
                                 "title": "restart the gateway", "status": "blocked", "body": "Restart?",
                                 "comments": [{"author": "if-pm", "body": "first", "createdAt": 100}]})
        self.assertEqual(shown, self.ok("parked", "show", "--slug", "widgets", "--card", "t_ab12"))
        self.assertEqual(self.api.answer_parked("widgets", "t_ab12", {"text": "--yes\n$(id)"}),
                         {"slug": "widgets", "card": "t_ab12", "answered": True})
        self.assertEqual(self.api.get_parked("widgets", "t_ab12")["comments"][1]["body"],
                         "Answer from the operator:\n\n--yes\n$(id)")

    def test_the_routes_are_reached_by_their_paths(self):
        if self.api.router is None:
            self.skipTest("fastapi is not importable in this interpreter")
        status, body = self.api.dispatch("GET", "/projects/widgets/parked/t_ab12")
        self.assertEqual((status, body["kind"]), (200, "OPS"))
        self.assertEqual(self.api.dispatch("POST", "/projects/widgets/parked/t_ab12/answer", {"text": "Yes."}),
                         (200, {"slug": "widgets", "card": "t_ab12", "answered": True}))

    def test_the_answer_file_is_removed_after_the_call(self):
        seen = []
        real = subprocess.run

        def spy(argv, *a, **kw):
            seen.extend(arg for arg in argv if arg.startswith("--text-file="))
            return real(argv, *a, **kw)
        with mock.patch.object(self.api.subprocess, "run", side_effect=spy):
            self.api.answer_parked("widgets", "t_ab12", {"text": "Yes."})
        self.assertEqual(len(seen), 1)
        self.assertFalse(Path(seen[0].split("=", 1)[1]).exists())

    def check(self, status, detail, function, *args):
        err = self.error(function, *args)
        self.assertEqual((err.status, err.detail), (status, detail))

    def test_a_bad_text_is_a_400(self):
        for text, detail in (("", "the answer is empty"),
                             ("x" * 2001, "the answer has 2001 characters; the limit is 2000"),
                             ("a\x07", "the answer has a control character; only newline and tab are allowed")):
            self.check(400, "projects.py: " + detail, self.api.answer_parked, "widgets", "t_ab12", {"text": text})

    def test_a_lone_carriage_return_is_a_400_without_an_ssh_call(self):
        detail = "projects.py: the answer has a control character; only newline and tab are allowed"
        self.check(400, detail, self.api.answer_parked, "widgets", "t_ab12", {"text": "a\rb"})
        if self.api.router is not None:
            self.assertEqual(self.api.dispatch("POST", "/projects/widgets/parked/t_ab12/answer", {"text": "a\rb"}),
                             (400, {"detail": detail}))
        self.assertEqual(self.ssh_calls(), [])

    def test_a_crlf_arrives_as_one_newline(self):
        self.assertEqual(self.api.answer_parked("widgets", "t_ab12", {"text": "one\r\ntwo"}),
                         {"slug": "widgets", "card": "t_ab12", "answered": True})
        self.assertEqual(self.api.get_parked("widgets", "t_ab12")["comments"][1]["body"],
                         "Answer from the operator:\n\none\ntwo")

    def test_bad_input_is_a_400_before_any_process_starts(self):
        with mock.patch.object(self.api.subprocess, "run", side_effect=AssertionError("a process was started")):
            for card_id in ("x", "t_abc", "t_ABCD", "t_ab12\n", None):
                self.check(400, f"card id {card_id!r} is not valid", self.api.get_parked, "widgets", card_id)
                self.check(400, f"card id {card_id!r} is not valid", self.api.answer_parked, "widgets", card_id,
                           {"text": "Yes."})
            for body in ({}, {"text": 5}, {"text": "\ud800"}):
                self.check(400, "text is not valid", self.api.answer_parked, "widgets", "t_ab12", body)
            self.check(400, "unknown field 'note'", self.api.answer_parked, "widgets", "t_ab12",
                       {"text": "Yes.", "note": 1})
            self.check(400, "slug 'Bad' is not valid", self.api.get_parked, "Bad", "t_ab12")

    def test_a_card_that_takes_no_answer_is_a_409(self):
        self.board({"id": "t_ab12", "title": "no prefix", "status": "blocked"})
        for function, args in ((self.api.get_parked, ()), (self.api.answer_parked, ({"text": "Yes."},))):
            self.check(409, "projects.py: card t_ab12 is not a parked card", function, "widgets", "t_ab12", *args)
        self.board({"id": "t_ab12", "title": "OPS: x", "status": "done"})
        self.check(409, "projects.py: card t_ab12 is done; it waits for no answer",
                   self.api.answer_parked, "widgets", "t_ab12", {"text": "Yes."})

    def test_an_unknown_card_is_a_404(self):
        self.check(404, "projects.py: no such task: t_ffff", self.api.get_parked, "widgets", "t_ffff")

    def test_a_machine_that_does_not_answer_is_a_502(self):
        # The reason holds words that give another status when they stand in another message.
        with mock.patch.dict(os.environ, {"FAKE_SSH_MODE": "fail", "FAKE_SSH_STDERR": "host key is not valid"}):
            detail = "projects.py: machine 'thebeast' did not answer: host key is not valid"
            self.check(502, detail, self.api.get_parked, "widgets", "t_ab12")
            self.check(502, detail, self.api.answer_parked, "widgets", "t_ab12", {"text": "Yes."})

    def test_a_project_without_a_board_is_a_409(self):
        self.set_entry(board=None)
        detail = "projects.py: the project has no board"
        self.check(409, detail, self.api.get_parked, "widgets", "t_ab12")
        self.check(409, detail, self.api.answer_parked, "widgets", "t_ab12", {"text": "Yes."})

    def test_a_failed_hermes_on_the_other_machine_is_a_502(self):
        self.remote_board([], board="if-other")
        detail = "projects.py: kanban: board 'if-widgets' does not exist"
        self.check(502, detail, self.api.get_parked, "widgets", "t_ab12")
        self.check(502, detail, self.api.answer_parked, "widgets", "t_ab12", {"text": "Yes."})

    def test_a_failed_hermes_on_this_machine_stays_a_500(self):
        self.set_entry(owner="local")
        self.fake_state(fail=["kanban"])
        self.check(500, "projects.py: boom", self.api.get_parked, "widgets", "t_ab12")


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

    def test_a_project_owned_elsewhere_is_a_conflict(self):
        self.project()
        data = json.loads(self.registry.read_text())
        data["projects"][0]["owner"] = "thebeast"
        self.registry.write_text(json.dumps(data))
        refusal = "projects.py: project 'widgets' is owned by machine 'thebeast'; change it on that machine"
        for call in ((self.api.patch_project, "widgets", {"client": "globex"}),
                     (self.api.delete_project, "widgets")):
            err = self.error(*call)
            self.assertEqual((err.status, err.detail), (409, refusal))
        repo = self.make_repo("w2", remote="https://github.com/acme/w2.git")
        err = self.error(self.api.add_project, {"slug": "widgets", "client": "acme", "path": str(repo)})
        self.assertEqual((err.status, err.detail), (
            409, "projects.py: project 'widgets' already exists and is owned by machine 'thebeast'"))

    def test_the_two_refusals_of_remote_status(self):
        self.project()
        err = self.error(self.api.get_remote, "widgets")
        self.assertEqual((err.status, err.detail), (
            409, "projects.py: project 'widgets' is owned by this machine; use show"))
        data = json.loads(self.registry.read_text())
        data["projects"][0]["owner"] = "thebeast"
        self.registry.write_text(json.dumps(data))
        err = self.error(self.api.get_remote, "widgets")
        self.assertEqual((err.status, err.detail), (503, "projects.py: no saved SSH machine 'thebeast' on this host"))
        self.assertEqual(self.error(self.api.get_remote, "ghost").status, 404)
        self.assertEqual(self.error(self.api.get_remote, "Bad Slug").status, 400)

    def test_remote_answers_200_with_the_object_when_the_machine_does_not_answer(self):
        self.project()
        data = json.loads(self.registry.read_text())
        data["projects"][0]["owner"] = "thebeast"
        self.registry.write_text(json.dumps(data))
        (self.home / "gateway-connections.json").write_text(json.dumps(
            {"connections": [{"id": "thebeast", "kind": "ssh", "host": "10.0.0.2"}]}))
        (FIX / "ssh").chmod(0o755)
        env = {"ISSUE_FLOW_SSH_BIN": str(FIX / "ssh"), "FAKE_SSH_LOG": str(self.tmp / "ssh.log"),
               "FAKE_SSH_MODE": "fail", "FAKE_SSH_STDERR": "Connection refused"}
        with mock.patch.dict(os.environ, env):
            out = self.api.get_remote("widgets")
            if self.api.router is not None:
                status, body = self.api.dispatch("GET", "/projects/widgets/remote")
                self.assertEqual((status, dict(body, fetchedAt=out["fetchedAt"])), (200, out))
        self.assertEqual(out, {"slug": "widgets", "owner": "thebeast", "ok": False, "error": "Connection refused",
                               "fetchedAt": out["fetchedAt"], "counts": None, "cards": [], "digest": None,
                               "digestError": None})

    def test_the_routes_for_the_board_and_the_digest_alone(self):
        """Contract 12.99. Without `digest=false` the call of the older route does not change."""
        calls = []
        with mock.patch.object(self.api, "projects_cli", side_effect=lambda args, timeout: calls.append((args, timeout)) or {}):
            self.api.get_remote("widgets")
            self.api.get_remote("widgets", digest=False)
            self.api.get_digest("widgets")
            if self.api.router is not None:
                for path in ("remote", "remote?digest=true", "remote?digest=false", "digest"):
                    self.assertEqual(self.api.dispatch("GET", "/projects/widgets/" + path), (200, {}))
        whole = (["remote-status", "--slug", "widgets"], self.api.QUICK_TIMEOUT)
        board = ([*whole[0], "--no-digest"], self.api.QUICK_TIMEOUT)
        digest = (["digest", "--slug", "widgets"], self.api.QUICK_TIMEOUT)
        self.assertEqual(calls, [whole, board, digest] + ([whole, whole, board, digest] if self.api.router is not None else []))
        self.assertEqual(self.error(self.api.get_digest, "Bad Slug").status, 400)
        self.assertEqual(self.error(self.api.get_digest, "ghost").status, 404)
        for line, status in (("projects.py: no digest: the forge is gitea", 409), ("projects.py: no digest: the forge is not known", 409),
                             ("projects.py: no digest: gh failed: gh: Not Found (HTTP 404) already exists", 502),
                             ("projects.py: no digest: gh did not answer within 25 seconds", 502)):
            self.assertEqual(self.api.status_for(line), status, line)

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
        first_version = {("GET", "/projects"), ("GET", "/clients"), ("GET", "/projects/{slug}"),
                         ("POST", "/projects"), ("PATCH", "/projects/{slug}"),
                         ("DELETE", "/projects/{slug}"), ("GET", "/projects/{slug}/usage")}
        added = {("GET", "/settings"), ("PUT", "/settings"), ("GET", "/clients/full"), ("POST", "/clients"),
                 ("PATCH", "/clients/{slug}"), ("DELETE", "/clients/{slug}"), ("GET", "/discord/channels"),
                 ("POST", "/discord/channels"), ("GET", "/github/owners")}
        spec = {("GET", "/projects/{slug}/spec"), ("GET", "/projects/{slug}/spec/page"),
                ("POST", "/projects/{slug}/spec/comments"), ("DELETE", "/projects/{slug}/spec/comments/{comment_id}")}
        self.assertTrue(first_version <= found, "the routes of the first version are all still there")
        pm = {("GET", "/projects/{slug}/pm-session")}
        ideas = {("GET", "/ideas"), ("GET", "/ideas/{slug}"), ("POST", "/ideas"), ("DELETE", "/ideas/{slug}"),
                 ("GET", "/ideas/{slug}/questions"), ("POST", "/ideas/{slug}/questions/request"),
                 ("POST", "/ideas/{slug}/answers"), ("POST", "/ideas/{slug}/plan"),
                 ("POST", "/ideas/{slug}/approve"), ("POST", "/ideas/{slug}/continue"),
                 ("POST", "/ideas/{slug}/start"), ("POST", "/ideas/{slug}/restart"), ("POST", "/ideas/{slug}/wake"), ("POST", "/ideas/{slug}/members"),
                 ("POST", "/ideas/{slug}/hand-off"), ("POST", "/ideas/{slug}/amend"),
                 ("GET", "/ideas/{slug}/spec"), ("GET", "/ideas/{slug}/spec/page"),
                 ("POST", "/ideas/{slug}/spec/comments"), ("DELETE", "/ideas/{slug}/spec/comments/{comment_id}")}
        remote = {("GET", "/projects/{slug}/remote"), ("GET", "/machines")}        # contracts 12.21 and 12.35
        remote.add(("GET", "/projects/{slug}/digest"))              # contract 12.99
        remote |= {("GET", "/projects/{slug}/parked/{card}"),       # contract 12.22
                   ("POST", "/projects/{slug}/parked/{card}/answer")}
        version = {("GET", "/version")}                             # contract 12.68
        move = {("POST", "/projects/{slug}/transfer"), ("GET", "/projects/{slug}/transfer"),        # contract 12.91
                ("POST", "/projects/{slug}/hold"), ("GET", "/projects/{slug}/leftovers"),
                ("GET", "/machines/{machine}/projects"), ("POST", "/projects/{slug}/owner")}
        self.assertEqual(found, first_version | added | spec | pm | ideas | remote | version | move)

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

    def test_new_routes_over_http(self):
        r = self.client.put(f"{self.base}/settings", json={"dataDir": "~/x", "github": {"visibility": "internal"}})
        self.assertEqual(r.status_code, 200, r.text)
        self.assertEqual(self.client.get(f"{self.base}/settings").json()["settings"]["dataDir"], "~/x")
        self.assertEqual(self.client.put(f"{self.base}/settings", json={"nope": 1}).status_code, 400)
        self.assertEqual(self.client.post(f"{self.base}/clients", json={"slug": "acme", "name": "Acme"}).status_code, 200)
        self.assertEqual(self.client.get(f"{self.base}/clients/full").json()["clients"][0]["name"], "Acme")
        r = self.client.patch(f"{self.base}/clients/acme", json={"name": "Acme 2"})
        self.assertEqual(r.json()["client"]["name"], "Acme 2")
        self.assertEqual(self.client.delete(f"{self.base}/clients/acme").json(), {"removed": "acme"})
        self.assertEqual(self.client.delete(f"{self.base}/clients/acme").status_code, 404)
        self.assertEqual(self.client.get(f"{self.base}/discord/channels").status_code, 503)
        self.assertEqual(self.client.post(f"{self.base}/discord/channels", json={}).status_code, 400)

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


@unittest.skipUnless(router_available(), "fastapi or httpx is not importable in this interpreter: "
                     "the FastAPI router layer is not exercised (the route functions are, above)")
class SpecRouterLayer(PluginBase, SpecBase):
    def setUp(self):
        super().setUp()
        from fastapi import FastAPI
        from fastapi.testclient import TestClient
        app = FastAPI()
        app.include_router(self.api.router, prefix="/api/plugins/issue-flow-projects")
        self.client = TestClient(app)
        self.base = "/api/plugins/issue-flow-projects"

    def test_spec_routes_over_http(self):
        shown = self.client.get(f"{self.base}/projects/widgets/spec")
        self.assertEqual((shown.status_code, shown.json()["exists"], len(shown.json()["pages"])), (200, True, 5))
        r = self.client.get(f"{self.base}/projects/widgets/spec/page", params={"path": "html/feature-reports.html"})
        self.assertEqual((r.status_code, r.json()["path"]), (200, "html/feature-reports.html"))
        self.assertEqual(self.client.get(f"{self.base}/projects/widgets/spec/page").status_code, 422, "path is required")
        r = self.client.get(f"{self.base}/projects/widgets/spec/page", params={"path": "../x.html"})
        self.assertEqual((r.status_code, "parent segment" in r.json()["detail"]), (400, True))
        r = self.client.get(f"{self.base}/projects/widgets/spec/page?path=html%2Fnone.html")
        self.assertEqual(r.status_code, 404)
        r = self.client.post(f"{self.base}/projects/widgets/spec/comments",
                             json={"page": "feature-reports", "section": "reports-purpose", "text": "Over HTTP."})
        self.assertEqual(r.status_code, 200, r.text)
        added = r.json()["comment"]
        self.assertEqual(self.client.get(f"{self.base}/projects/widgets/spec").json()["open"], 1)
        r = self.client.post(f"{self.base}/projects/widgets/spec/comments", json={"page": "x y", "text": "x"})
        self.assertEqual(r.status_code, 400)
        r = self.client.delete(f"{self.base}/projects/widgets/spec/comments/{added['id']}")
        self.assertEqual((r.status_code, r.json()), (200, {"removed": added["id"], "open": 0}))
        self.assertEqual(self.client.delete(f"{self.base}/projects/widgets/spec/comments/{added['id']}").status_code, 404)
        self.assertEqual(self.client.get(f"{self.base}/projects/ghost/spec").status_code, 404)


@unittest.skipUnless(router_available(), "fastapi or httpx is not importable in this interpreter: "
                     "GET /version is not exercised")
class VersionRoute(PluginBase):
    """GET /version (contract 12.68), over HTTP and over the RPC, from an own copy of the plugin."""

    COMMIT = "0123456789abcdef0123456789abcdef01234567"
    UPDATE = {"version": 1, "at": "2026-12-26T10:00:00Z", "state": "applied", "checkout": COMMIT,
              "message": "issue-flow 0123456 is in use.", "restartSince": None}

    def setUp(self):
        super().setUp()
        self.plugin = self.tmp / "plugin"
        shutil.copytree(PLUGIN, self.plugin, ignore=shutil.ignore_patterns("__pycache__"))
        flow = self.home / "issue-flow"
        flow.mkdir(exist_ok=True)
        (flow / "applied.json").write_text(json.dumps({"version": 1, "commit": self.COMMIT}))
        (flow / "update.json").write_text(json.dumps(self.UPDATE))

    def answer(self, restart):
        return {"applied": self.COMMIT, "checkout": None, "pinned": None, "mainAhead": None, "latest": None,
                "message": "issue-flow 0123456 is in use. There is no tracked install.", "update": self.UPDATE,
                "restartDue": False, "restart": restart}

    def http(self):
        """A process that loads the routes now: a function that asks GET /version."""
        from fastapi import FastAPI
        from fastapi.testclient import TestClient
        app = FastAPI()
        app.include_router(load_api(self.plugin / "dashboard" / "plugin_api.py", "ifp_version_http").router,
                           prefix="/api/plugins/issue-flow-projects")
        self.addCleanup(sys.modules.pop, "ifp_version_http", None)
        client = TestClient(app)

        def ask():
            response = client.get("/api/plugins/issue-flow-projects/version")
            self.assertEqual(response.status_code, 200, response.text)
            return response.json()
        return ask

    def rpc(self):
        """A process that loads the Python half now: a function that asks over the RPC."""
        module = load_api(self.plugin / "__init__.py", "ifp_version_init")
        self.addCleanup(sys.modules.pop, "ifp_version_init", None)
        self.addCleanup(sys.modules.pop, module._MODULE, None)
        sys.modules.pop(module._MODULE, None)

        def ask():
            answer = module._call({"method": "GET", "path": "/version"})
            self.assertEqual((answer["done"], answer["status"]), (True, 200), answer)
            return answer["body"]
        return ask

    def change(self, name):
        with open(self.plugin / name, "a", encoding="utf-8") as out:
            out.write("# a new version\n")

    def test_the_whole_object_and_restart(self):
        """The RPC copy loads a changed page again (12.181), so only its `__init__.py` needs the reload."""
        for load, name, restart in ((self.http, "dashboard/plugin_api.py", True), (self.http, "__init__.py", True),
                                    (self.http, "dashboard/another.py", True),
                                    (self.rpc, "dashboard/plugin_api.py", False), (self.rpc, "__init__.py", True),
                                    (self.rpc, "dashboard/another.py", False)):
            with self.subTest(load.__name__, name=name):
                ask = load()
                self.assertEqual(ask(), self.answer(False))
                self.change(name)
                self.assertEqual(ask(), self.answer(restart))
                self.assertEqual(load()(), self.answer(False))

    def test_a_file_that_is_not_python_needs_no_restart(self):
        ask = self.http()
        self.change("dashboard/dist/index.js")
        self.assertEqual(ask(), self.answer(False))

    def test_each_copy_answers_for_itself(self):
        rpc = self.rpc()
        self.assertEqual(rpc(), self.answer(False))
        self.change("__init__.py")
        self.assertEqual((self.http()(), rpc()), (self.answer(False), self.answer(True)))

    def test_the_python_half_that_changed_before_the_first_call(self):
        """The RPC copy of plugin_api.py loads at the first call, and `__init__.py` loaded before it."""
        ask = self.rpc()
        self.change("__init__.py")
        self.assertEqual(ask(), self.answer(True))

    def test_an_older_routes_module_that_is_still_loaded_answers_404(self):
        ask = self.rpc()
        ask()
        module = sys.modules["issue_flow_projects_plugin_api"]
        del module.LOADED
        module.router.routes[:] = [route for route in module.router.routes if route.path != "/version"]
        answer = sys.modules["ifp_version_init"]._call({"method": "GET", "path": "/version"})
        self.assertEqual(answer, {"done": True, "status": 404, "body": {"detail": "Not Found"}})


def load_init():
    spec = importlib.util.spec_from_file_location("issue_flow_projects_init_routes", PLUGIN / "__init__.py")
    module = importlib.util.module_from_spec(spec)
    keep, sys.dont_write_bytecode = sys.dont_write_bytecode, True
    try:
        spec.loader.exec_module(module)
    finally:
        sys.dont_write_bytecode = keep
    return module


def fake_modules(**modules):
    """`sys.modules` entries with these attributes. A key `a_b__c` is the module `a_b.c`, a part of `a_b`."""
    made = {}
    for key, attributes in modules.items():
        name = key.replace("__", ".")
        parent, _, child = name.rpartition(".")
        made[name] = types.ModuleType(name)
        made[name].__dict__.update(attributes)
        if parent:
            setattr(made.setdefault(parent, types.ModuleType(parent)), child, made[name])
    return mock.patch.dict(sys.modules, made)


class RoutesMethod(unittest.TestCase):
    """Contract 12.180: the method `routes` sets `profile_routes` of the running configuration, and nothing else."""

    def setUp(self):
        self.module = load_init()
        self.config = types.SimpleNamespace(loaded_from_home=True, profile_routes=["old"], platforms={"discord": 1})
        self.runner = types.SimpleNamespace(config=self.config)
        self.fresh = types.SimpleNamespace(profile_routes=["one", "two"], platforms={})
        self.strict = []

    def load(self, *, strict=False):
        self.strict.append(strict)
        if isinstance(self.fresh, BaseException):
            raise self.fresh
        return self.fresh

    def answer(self, load=None, home=Path("/gateway/home"), **run):
        run = run or {"_gateway_runner_ref": lambda: self.runner}
        with fake_modules(gateway__run=run, gateway__config={"load_gateway_config": load or self.load},
                          hermes_constants={"get_hermes_home": lambda: home,
                                            "get_process_hermes_home": lambda: Path("/gateway/home")}):
            return self.module._routes({}, session_id=None)

    def assert_kept(self, reason, **how):
        self.assertEqual({"applied": False, "reason": reason}, self.answer(**how))
        self.assertEqual(["old"], self.config.profile_routes)

    def test_keeps_the_routes_of_a_call_from_another_home(self):
        self.assert_kept("other_home", home=Path("/gateway/home/profiles/if-pm"))
        self.assertEqual([], self.strict)

    def test_takes_the_home_of_the_gateway_through_a_link(self):
        with tempfile.TemporaryDirectory() as tmp:
            link = Path(tmp) / "link"
            link.symlink_to("/gateway/home")
            self.assertEqual({"applied": True, "routes": 2}, self.answer(home=link))

    def test_stores_the_newest_routes_when_two_calls_run_at_the_same_time(self):
        """The first read waits until the second call has started. Without a lock, its older list is stored last."""
        on_disk, read, release = [["older"]], threading.Event(), threading.Event()

        def load(*, strict=False):
            routes = on_disk[0]
            if not read.is_set():
                read.set()
                release.wait(10)
            return types.SimpleNamespace(profile_routes=routes)

        with fake_modules(gateway__run={"_gateway_runner_ref": lambda: self.runner},
                          gateway__config={"load_gateway_config": load},
                          hermes_constants={"get_hermes_home": lambda: Path("/gateway/home"),
                                            "get_process_hermes_home": lambda: Path("/gateway/home")}):
            first = threading.Thread(target=self.module._routes)
            second = threading.Thread(target=self.module._routes)
            first.start()
            self.assertTrue(read.wait(10))
            on_disk[0] = ["newest"]
            second.start()
            second.join(0.5)        # with the lock it waits for the first call, without it it ends now
            release.set()
            first.join(10)
            second.join(10)
        self.assertEqual(["newest"], self.config.profile_routes)

    def test_sets_only_the_routes_and_answers_their_number(self):
        before = dict(vars(self.config))
        self.assertEqual({"applied": True, "routes": 2}, self.answer())
        self.assertEqual({**before, "profile_routes": ["one", "two"]}, vars(self.config))
        self.assertIs(self.runner.config, self.config)
        self.assertEqual([True], self.strict)

    def test_keeps_the_routes_of_a_configuration_that_is_not_from_the_home(self):
        self.config.loaded_from_home = False
        self.assert_kept("other_config")
        self.assertEqual([], self.strict)

    def test_keeps_the_routes_when_a_part_of_hermes_is_not_there(self):
        for label, how in (("no runner", {"_gateway_runner_ref": lambda: None}),
                           ("no name of the runner", {"other": 1}),
                           ("a load without `strict`", {"load": lambda: self.fresh})):
            with self.subTest(label):
                self.assert_kept("other_hermes", **how)
        with self.subTest("no loaded_from_home"):
            del self.config.loaded_from_home
            self.assert_kept("other_hermes")

    def test_keeps_the_routes_when_the_configuration_cannot_be_read(self):
        self.fresh = ValueError("token: secret")
        with self.assertLogs(self.module.log, "DEBUG") as logged:
            self.assert_kept("config_unreadable")
        self.assertEqual([("WARNING", "issue-flow-projects: the read of the configuration failed: ValueError", None)],
                         [(r.levelname, r.getMessage(), r.exc_info) for r in logged.records])


class UseRoutesCommand(unittest.TestCase):
    """Contract 12.180: `hermes issue-flow-use-routes` prints one JSON line and never starts a gateway."""

    def setUp(self):
        self.module = load_init()
        self.calls = []

    def run_command(self, state="ready", answer=None):
        found = types.SimpleNamespace(state=state, endpoint="the endpoint" if state == "ready" else None)
        test = self

        class Client:
            async def __aenter__(self):
                return self

            async def __aexit__(self, *_):
                return False

            async def rpc(self, method):
                test.calls.append(method)
                if isinstance(answer, BaseException):
                    raise answer
                return answer

        def connect_gateway(endpoint=None):
            self.calls.append(("connect_gateway", endpoint))
            return Client()

        out, code = io.StringIO(), 0
        with fake_modules(hermes_cli__gateway_client={"connect_gateway": connect_gateway},
                          hermes_cli__gateway_runtime={"attachable": lambda result: result.endpoint is not None,
                                                       "discover_gateway_endpoint": lambda home: found},
                          hermes_constants={"get_hermes_home": lambda: Path("/nowhere")}):
            with contextlib.redirect_stdout(out):
                try:
                    self.module.use_routes_command(None)
                except SystemExit as stop:
                    code = stop.code
        return code, out.getvalue()

    def test_prints_the_answer_of_the_method(self):
        self.assertEqual((0, '{"applied": true, "routes": 2}\n'), self.run_command(answer={"applied": True, "routes": 2}))
        self.assertEqual([("connect_gateway", "the endpoint"), "plugin.issue-flow-projects.routes"], self.calls)

    def test_says_absent_without_a_gateway_and_does_not_connect(self):
        self.assertEqual((0, '{"applied": false, "reason": "absent"}\n'), self.run_command(state="absent"))
        self.assertEqual([], self.calls)

    def test_prints_a_code_and_never_the_text_of_an_error(self):
        class GatewayRPCError(ValueError):
            pass

        for state, error, code in (("ready", GatewayRPCError("unknown_method"), "unknown_method"),
                                   ("ready", GatewayRPCError("Token: secret"), "GatewayRPCError"),
                                   ("ready", OSError("/home/secret"), "OSError"),
                                   ("starting", None, "starting")):
            with self.subTest(code=code):
                self.assertEqual((1, '{"failed": "%s"}\n' % code), self.run_command(state, error))

    def test_register_adds_the_method_and_the_command(self):
        methods, commands = {}, {}
        ctx = mock.Mock(spec=["register_rpc", "register_cli_command"])
        ctx.register_rpc.side_effect = methods.__setitem__
        ctx.register_cli_command.side_effect = lambda name, *how: commands.__setitem__(name, how)
        self.module.register(ctx)
        self.assertEqual(["call", "code", "routes", "wait"], sorted(methods))
        self.assertIs(self.module._routes, methods["routes"])
        self.assertEqual(["issue-flow-use-routes", "issue-flow-reload-plugins"], list(commands))
        self.assertIs(self.module.use_routes_command, commands["issue-flow-use-routes"][2])


class PluginCopy(unittest.TestCase):
    """A copy of the plugin whose files a test changes, with its `__init__.py` loaded."""

    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="reload-test-")).resolve()
        self.addCleanup(shutil.rmtree, self.tmp, True)
        self.plugin = self.tmp / "plugin"
        shutil.copytree(PLUGIN, self.plugin, ignore=shutil.ignore_patterns("__pycache__"))
        keep, sys.dont_write_bytecode = sys.dont_write_bytecode, True
        self.addCleanup(setattr, sys, "dont_write_bytecode", keep)
        self.module = load_api(self.plugin / "__init__.py", "ifp_reload_init")
        self.addCleanup(sys.modules.pop, "ifp_reload_init", None)
        self.addCleanup(sys.modules.pop, self.module._MODULE, None)
        sys.modules.pop(self.module._MODULE, None)

    def change(self, name, text="MARK = 2\n"):
        with open(self.plugin / name, "a", encoding="utf-8") as out:
            out.write(text)


class HostMode(PluginCopy):
    """Contract 12.198: one warning when Hermes runs the plugins in a process of their own."""

    def lines_with(self, config):
        with fake_modules(hermes_cli__config={"load_config_readonly": lambda: config}), \
                self.assertLogs(self.module.log, "WARNING") as logged:
            self.module.log.warning("first")
            self.assertIsNone(self.module.register(mock.Mock(spec=[])))
        return [record.getMessage() for record in logged.records[1:]]

    def test_the_warning_names_the_profile_and_what_to_set(self):
        self.assertEqual(self.lines_with({"plugins": {"isolation": "host"}}), [
            "issue-flow-projects gives a running gateway no new routes and no new plugin code while plugins.isolation is "
            "host: run `hermes -p default config set plugins.isolation in_process` and restart the gateway."])

    def test_no_warning_in_the_other_cases(self):
        for config in ({"plugins": {"isolation": "in_process"}}, {"plugins": {"isolation": None}}, {"plugins": {}}, {}, None):
            with self.subTest(config=config):
                self.assertEqual(self.lines_with(config), [])


class ReloadedApi(PluginCopy):
    """Contract 12.181: `_api()` loads `dashboard/plugin_api.py` again when a Python file of the plugin changed."""

    def test_gives_the_same_module_when_no_python_file_changed(self):
        first = self.module._api()
        self.change("dashboard/dist/index.js", "// more\n")
        self.assertIs(first, self.module._api())

    def test_gives_the_new_module_after_a_change_of_the_file(self):
        first = self.module._api()
        self.change("dashboard/plugin_api.py")
        second = self.module._api()
        self.assertIsNot(first, second)
        self.assertEqual(2, second.MARK)
        self.assertIs(second, sys.modules[self.module._MODULE])
        self.assertIs(second, self.module._api())

    def test_a_file_that_does_not_load_raises_and_the_old_module_stays(self):
        first = self.module._api()
        whole = (self.plugin / "dashboard/plugin_api.py").read_text()
        self.change("dashboard/plugin_api.py", "raise RuntimeError('broken')\n")
        with self.assertRaisesRegex(RuntimeError, "broken"):
            self.module._api()
        self.assertIs(first, sys.modules[self.module._MODULE])
        self.assertIs(first, self.module._api(), "the next call uses the old module")
        (self.plugin / "dashboard/plugin_api.py").write_text(whole + "MARK = 3\n")
        self.assertEqual(3, self.module._api().MARK)

    def test_a_module_of_an_older_plugin_loads_again(self):
        first = self.module._api()
        del first.DISK
        self.assertIsNot(first, self.module._api())

    def test_a_job_keeps_its_answer_and_the_ticket_child_of_the_old_module_ends(self):
        first = self.module._api()
        release = threading.Event()
        first.JOBS.run = lambda *how: (release.wait(10), (200, {"ok": True}))[1]
        job = first.JOBS.start("GET", "/settings", None)
        with mock.patch.object(first.TICKETS, "close") as close:
            self.change("dashboard/plugin_api.py")
            second = self.module._api()
        close.assert_called_once_with()
        release.set()
        self.assertEqual({"done": True, "status": 200, "body": {"ok": True}}, second.rpc_wait({"job": job}))


class CodeMethod(PluginCopy):
    """Contract 12.181: the method `code` says whether the gateway runs the files on the disk."""

    def answer(self, skew=None, failed=(), remount=None, detect=None):
        self.mounted = 0

        def mount():
            self.mounted += 1
            if remount:
                raise remount
            return {"remounted": [], "failed": list(failed)}

        with fake_modules(gateway__code_skew={"detect_code_skew": detect or (lambda: skew)},
                          hermes_cli__web_server_plugin_remount={"remount_updated_plugin_apis": mount}):
            return self.module._code({}, session_id=None)

    def warnings_of(self, call):
        """(the answer of `call`, each record of the log of the plugin)."""
        with self.assertLogs(self.module.log, "DEBUG") as logged:
            answer = call()
        return answer, [(r.levelname, r.getMessage(), r.exc_info) for r in logged.records]

    def test_a_dropped_error_of_the_skew_leaves_one_warning_without_its_text(self):
        def broken():
            raise RuntimeError("token: secret")

        answer, records = self.warnings_of(lambda: self.answer(detect=broken))
        self.assertEqual({"skew": True, "current": True, "pageFailed": False}, answer)
        self.assertEqual([("WARNING", "issue-flow-projects: the look for an update of Hermes failed: RuntimeError",
                           None)], records)

    def test_a_dropped_error_of_the_mount_leaves_one_warning_without_its_text(self):
        answer, records = self.warnings_of(lambda: self.answer(remount=AttributeError("token: secret")))
        self.assertEqual({"skew": False, "current": True, "pageFailed": True}, answer)
        self.assertEqual([("WARNING", "issue-flow-projects: the new mount of the page failed: AttributeError", None)],
                         records)

    def test_a_dropped_error_of_the_files_leaves_one_warning_without_its_text(self):
        self.change("dashboard/plugin_api.py", "raise RuntimeError('token: secret')\n")
        answer, records = self.warnings_of(self.answer)
        self.assertEqual({"skew": False, "current": False, "pageFailed": False}, answer)
        self.assertEqual([("WARNING", "issue-flow-projects: the read of the plugin files failed: RuntimeError", None)],
                         records)

    def test_all_current(self):
        self.assertEqual({"skew": False, "current": True, "pageFailed": False}, self.answer())
        self.assertEqual(1, self.mounted)

    def test_hermes_was_updated_after_the_start_and_no_route_is_mounted_again(self):
        self.assertEqual({"skew": True, "current": True, "pageFailed": False}, self.answer(skew=("a", "b")))
        self.assertEqual(0, self.mounted)

    def test_the_skew_cannot_be_read(self):
        def broken():
            raise RuntimeError("no git")

        self.assertEqual({"skew": True, "current": True, "pageFailed": False}, self.answer(detect=broken))
        self.assertEqual(0, self.mounted)

    def test_hermes_names_the_plugin_under_failed(self):
        self.assertEqual({"skew": False, "current": True, "pageFailed": True},
                         self.answer(failed=["issue-flow-projects"]))

    def test_another_plugin_under_failed_does_not_count(self):
        self.assertEqual({"skew": False, "current": True, "pageFailed": False}, self.answer(failed=["other"]))

    def test_a_remount_that_cannot_run_counts_as_failed(self):
        self.assertEqual({"skew": False, "current": True, "pageFailed": True},
                         self.answer(remount=AttributeError("secret")))

    def test_the_python_half_that_changed_is_not_current(self):
        self.change("__init__.py")
        self.assertEqual({"skew": False, "current": False, "pageFailed": False}, self.answer())

    def test_a_changed_page_that_does_not_load_is_not_current(self):
        self.module._api()
        self.change("dashboard/plugin_api.py", "raise RuntimeError('broken')\n")
        self.assertEqual({"skew": False, "current": False, "pageFailed": False}, self.answer())
        self.assertEqual({"skew": False, "current": False, "pageFailed": False}, self.answer(), "also the next call")


class ReloadPluginsCommand(unittest.TestCase):
    """Contract 12.181: `hermes issue-flow-reload-plugins` prints one JSON line and never starts a gateway."""

    DEFAULT, PM, WATCH = "/h", "/h/profiles/if-pm", "/h/profiles/planner"
    GOOD = {"skew": False, "current": True, "pageFailed": False}

    def setUp(self):
        self.module = load_init()

    def run_command(self, answers=(GOOD, GOOD), state="ready", loaded=None):
        """(exit code, stdout). `answers` are the ones of the method `code`. `loaded`: the answer for a home."""
        self.calls, self.homes = [], []
        found = types.SimpleNamespace(state=state, endpoint="the endpoint" if state == "ready" else None)
        test, left = self, list(answers)

        class Client:
            async def __aenter__(self):
                return self

            async def __aexit__(self, *_):
                return False

            async def rpc(self, method):
                test.calls.append(method)
                answer = left.pop(0)
                if isinstance(answer, BaseException):
                    raise answer
                return answer

        def reload(home, *, profile_home):
            self.assertEqual(Path(self.DEFAULT), home)
            self.homes.append(str(profile_home))
            return (loaded or {}).get(str(profile_home), {"reloaded": True})

        out, code = io.StringIO(), 0
        with fake_modules(hermes_cli__gateway_client={"connect_gateway": lambda endpoint=None: Client()},
                          hermes_cli__gateway_runtime={"attachable": lambda result: result.endpoint is not None,
                                                       "discover_gateway_endpoint": lambda home: found},
                          hermes_constants={"get_hermes_home": lambda: Path(self.DEFAULT)},
                          gateway__control_socket={"reload_gateway_plugins": reload}):
            with contextlib.redirect_stdout(out):
                try:
                    self.module.reload_plugins_command(
                        types.SimpleNamespace(homes=[self.DEFAULT, self.PM, self.WATCH]))
                except SystemExit as stop:
                    code = stop.code
        return code, out.getvalue()

    def not_reloaded(self, reason):
        return 0, '{"reloaded": false, "reason": "%s"}\n' % reason

    def test_success_loads_each_home_between_two_questions(self):
        self.assertEqual((0, '{"reloaded": true, "gateway": "running"}\n'), self.run_command())
        self.assertEqual([self.DEFAULT, self.PM, self.WATCH], self.homes)
        self.assertEqual(["plugin.issue-flow-projects.code"] * 2, self.calls)

    def test_no_gateway(self):
        self.assertEqual((0, '{"reloaded": true, "gateway": "absent"}\n'), self.run_command(state="absent"))
        self.assertEqual(([], []), (self.calls, self.homes))

    def test_a_gateway_without_the_method_loads_no_home(self):
        class GatewayRPCError(ValueError):
            unknown_method = True

        self.assertEqual(self.not_reloaded("the plugin in the gateway is older"),
                         self.run_command([GatewayRPCError("unknown_method")]))
        self.assertEqual([], self.homes)

    def test_skew_loads_no_home(self):
        self.assertEqual(self.not_reloaded("Hermes was updated after the start of the gateway"),
                         self.run_command([{**self.GOOD, "skew": True}]))
        self.assertEqual([], self.homes)

    def test_a_home_that_is_refused_or_has_no_answer(self):
        for home, name in ((self.DEFAULT, "default"), (self.PM, "if-pm"), (self.WATCH, "planner")):
            for answer in ({"reloaded": False, "error": "home is not served by this gateway"}, None):
                with self.subTest(name=name, answer=answer):
                    self.assertEqual(self.not_reloaded(f"the gateway did not load the plugins of {name} again"),
                                     self.run_command(loaded={home: answer}))
                    self.assertEqual(home, self.homes[-1])

    def test_a_page_that_is_still_old(self):
        for label, after in (("current is false", {**self.GOOD, "current": False}),
                             ("pageFailed is true", {**self.GOOD, "pageFailed": True})):
            with self.subTest(label):
                self.assertEqual(self.not_reloaded("the gateway still runs the old page"),
                                 self.run_command([self.GOOD, after]))

    def test_an_error_is_a_code_and_exit_1(self):
        for state, answers, code in (("starting", (), "starting"), ("ready", [OSError("/home/secret")], "OSError"),
                                     ("ready", [self.GOOD, TimeoutError("secret")], "TimeoutError")):
            with self.subTest(code=code):
                self.assertEqual((1, '{"failed": "%s"}\n' % code), self.run_command(answers, state=state))

    def test_the_command_takes_the_homes(self):
        commands = {}
        ctx = mock.Mock(spec=["register_cli_command"])
        ctx.register_cli_command.side_effect = lambda name, *how: commands.__setitem__(name, how)
        self.module.register(ctx)
        _, setup, handler = commands["issue-flow-reload-plugins"]
        parser = argparse.ArgumentParser()
        setup(parser)
        self.assertEqual(["/a", "/b"], parser.parse_args(["/a", "/b"]).homes)
        self.assertIs(self.module.reload_plugins_command, handler)


class RpcTransport(PluginBase):
    """Contract 12.15: `dispatch` runs a route of the router without HTTP; `rpc_call` / `rpc_wait` run it in a thread."""

    def setUp(self):
        super().setUp()
        if self.api.router is None:
            self.skipTest("fastapi is not installed: the routes are not built")

    def test_open_requests_the_cards_with_the_counts(self):
        with mock.patch.object(self.api, "projects_cli", return_value={"projects": []}) as cli:
            for query, args in (("cards=true&open=true", ["list", "--cards", "--open"]),
                                ("cards=true", ["list", "--cards"])):
                self.assertEqual(self.api.dispatch("GET", "/projects?" + query, None), (200, {"projects": []}))
                cli.assert_called_once_with(args, self.api.LIST_TIMEOUT)
                cli.reset_mock()

    def test_dispatch_answers_like_the_http_route(self):
        try:
            from fastapi import FastAPI
            from fastapi.testclient import TestClient
        except ImportError:
            self.skipTest("fastapi or httpx is not installed")
        app = FastAPI()
        app.include_router(self.api.router, prefix="/api/plugins/issue-flow-projects")
        client = TestClient(app)
        repo = self.make_repo("w", remote="https://github.com/acme/widgets.git")
        self.api.add_project({"slug": "widgets", "client": "acme", "path": str(repo)})
        for method, path, body in (("GET", "/projects?cards=false", None), ("GET", "/projects?cards=0&client=acme", None),
                                   ("GET", "/projects/widgets", None), ("GET", "/projects/nope", None),
                                   ("GET", "/settings", None), ("GET", "/clients/full", None),
                                   ("PATCH", "/clients/nope", {"name": "x"}), ("POST", "/clients", {"slug": "Bad Slug"}),
                                   ("GET", "/nothing", None), ("PUT", "/projects", None)):
            with self.subTest(method=method, path=path):
                http = client.request(method, "/api/plugins/issue-flow-projects" + path, json=body)
                status, value = self.api.dispatch(method, path, body)
                self.assertEqual(status, http.status_code)
                self.assertEqual(value, http.json())

    def test_dispatch_reads_parameters_as_fastapi_does(self):
        seen = []
        with mock.patch.object(self.api, "delete_project", side_effect=lambda *a: seen.append(a) or {"removed": a[0]}), \
                mock.patch.object(self.api, "get_spec_page", side_effect=lambda *a: seen.append(a) or {"page": a[1]}):
            self.assertEqual(self.api.dispatch("DELETE", "/projects/w?archive_board=true"), (200, {"removed": "w"}))
            self.assertEqual(self.api.dispatch("DELETE", "/projects/w"), (200, {"removed": "w"}))
            self.assertEqual(self.api.dispatch("GET", "/projects/w/spec/page?path=a%20b.md"), (200, {"page": "a b.md"}))
            self.assertEqual(self.api.dispatch("GET", "/ideas/i/spec/page?path=x.md"), (200, {"page": "x.md"}))
        self.assertEqual(seen, [("w", True), ("w", False), ("w", "a b.md"), ("i", "x.md", True)])
        self.assertEqual(self.api.dispatch("DELETE", "/projects/w?archive_board=perhaps")[0], 422)
        self.assertEqual(self.api.dispatch("GET", "/projects/w/spec/page")[0], 422, "path is required")
        self.assertEqual(self.api.dispatch("POST", "/clients")[0], 422, "a body is required")
        self.assertEqual(self.api.dispatch("POST", "/clients", ["x"])[0], 422)
        self.assertEqual(self.api.dispatch("GET", "/projects/a/b/c"), (404, {"detail": "Not Found"}))
        self.assertEqual(self.api.dispatch("PUT", "/ideas"), (405, {"detail": "Method Not Allowed"}))

    def test_a_route_that_raises_is_a_500_without_its_text(self):
        with mock.patch.object(self.api, "get_settings", side_effect=RuntimeError("secret-looking text")), \
                mock.patch.object(self.api.LOG, "warning"):
            status, value = self.api.dispatch("GET", "/settings")
        self.assertEqual(status, 500)
        self.assertNotIn("secret-looking", json.dumps(value))

    def test_every_route_of_the_router_can_be_dispatched(self):
        for route in self.api.router.routes:
            path = re.sub(r"\{[^}]*\}", "x", route.path)
            for method in route.methods:
                with self.subTest(method=method, path=route.path), \
                        mock.patch.object(self.api, "_arguments", side_effect=self.api.PluginError(418, "found")):
                    self.assertEqual(self.api.dispatch(method, path, {}), (418, {"detail": "found"}))

    def test_call_answers_at_once_for_a_quick_route_and_with_a_job_for_a_slow_one(self):
        self.assertEqual(self.api.rpc_call({"method": "GET", "path": "/settings"}, session_id=None)["status"], 200)
        release = __import__("threading").Event()
        jobs = self.api.Jobs(run=lambda method, path, body: (release.wait(10), (200, {"path": path, "body": body}))[1])
        with mock.patch.object(self.api, "JOBS", jobs):
            first = self.api.rpc_call({"method": "POST", "path": "/projects", "body": {"slug": "w"}, "wait": 0})
            self.assertEqual(set(first), {"done", "job"})
            self.assertIs(first["done"], False)
            self.assertRegex(first["job"], r"^[0-9a-f]{32}$")
            self.assertEqual(self.api.rpc_wait({"job": first["job"], "wait": 0}), first, "still running")
            release.set()
            done = self.api.rpc_wait({"job": first["job"]})
            self.assertEqual(done, {"done": True, "status": 200, "body": {"path": "/projects", "body": {"slug": "w"}}})
            self.assertEqual(self.api.rpc_wait({"job": first["job"]})["status"], 410, "an answer is given once")
            self.assertEqual(jobs.items, {})

    def test_a_request_that_is_not_valid_starts_nothing(self):
        jobs = self.api.Jobs(run=lambda *a: self.fail("nothing may run"))
        with mock.patch.object(self.api, "JOBS", jobs):
            for params in (None, {}, {"method": "TRACE", "path": "/settings"}, {"method": "GET", "path": "settings"},
                           {"method": "GET", "path": "/settings", "body": "x"}, {"method": "GET", "path": "/" + "a" * 2000}):
                self.assertEqual(self.api.rpc_call(params)["status"], 400, params)
            for params in (None, {}, {"job": "../x"}, {"job": 7}):
                self.assertEqual(self.api.rpc_wait(params)["status"], 400, params)
        self.assertEqual(jobs.items, {})

    def test_what_a_route_gives_that_json_cannot_hold_is_its_error(self):
        jobs = self.api.Jobs(run=lambda *a: (200, {"value": float("nan")}))
        with mock.patch.object(self.api, "JOBS", jobs):
            self.assertEqual(self.api.rpc_call({"method": "GET", "path": "/settings"})["status"], 500)
        jobs = self.api.Jobs(run=lambda *a: 1 / 0)
        with mock.patch.object(self.api, "JOBS", jobs):
            self.assertEqual(self.api.rpc_call({"method": "GET", "path": "/settings"})["status"], 500)

    def test_an_answer_nobody_fetched_is_forgotten(self):
        jobs = self.api.Jobs(run=lambda *a: (200, {}), keep=0)
        first = jobs.start("GET", "/settings", None)
        jobs.items[first]["done"].wait(5)
        __import__("time").sleep(0.01)
        second = jobs.start("GET", "/settings", None)
        self.assertNotIn(first, jobs.items)
        self.assertIn(second, jobs.items)

    def test_the_python_half_registers_the_two_methods(self):
        spec = importlib.util.spec_from_file_location("issue_flow_projects_init_under_test", PLUGIN / "__init__.py")
        module = importlib.util.module_from_spec(spec)
        keep, sys.dont_write_bytecode = sys.dont_write_bytecode, True
        try:
            spec.loader.exec_module(module)
            added = {}
            ctx = mock.Mock(spec=["register_rpc"])
            ctx.register_rpc.side_effect = lambda name, handler: added.__setitem__(name, handler)
            self.assertIsNone(module.register(ctx))
            self.assertEqual(sorted(added), ["call", "code", "routes", "wait"])
            self.addCleanup(sys.modules.pop, module._MODULE, None)
            answer = added["call"]({"method": "GET", "path": "/settings"}, session_id=None, later="ignored")
            self.assertEqual((answer["done"], answer["status"]), (True, 200))
            self.assertEqual(added["wait"]({"job": "0" * 32}, session_id=None)["status"], 410)
            self.assertIsNone(module.register(mock.Mock(spec=[])), "a Hermes without plugin RPC registers nothing")
        finally:
            sys.dont_write_bytecode = keep


class RegistryHome(unittest.TestCase):
    """Contract 12.15: one registry for the installation, also for a profile's own copy of the plugin."""

    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.tmp, True)
        self.root = self.tmp / "root"
        (self.root / "issue-flow").mkdir(parents=True)
        (self.root / "issue-flow" / "projects.py").write_text("")
        self.profile = self.root / "profiles" / "work"
        self.profile.mkdir(parents=True)
        self.api = load_api()

    def test_a_profile_without_the_script_gives_the_root(self):
        self.assertEqual(self.api.registry_home(self.profile), self.root)
        self.assertEqual(self.api.registry_home(self.root), self.root)

    def test_a_profile_with_its_own_script_keeps_its_home(self):
        (self.profile / "issue-flow").mkdir()
        (self.profile / "issue-flow" / "projects.py").write_text("")
        self.assertEqual(self.api.registry_home(self.profile), self.profile)

    def test_a_home_that_is_no_profile_is_kept(self):
        other = self.tmp / "elsewhere" / "home"
        other.mkdir(parents=True)
        self.assertEqual(self.api.registry_home(other), other)
        lone = self.tmp / "lone" / "profiles" / "work"
        lone.mkdir(parents=True)
        self.assertEqual(self.api.registry_home(lone), lone, "the root has no registry script either")

    def test_the_copy_of_a_profile_and_the_environment_lead_to_the_root(self):
        copy = self.profile / "plugins" / "issue-flow-projects" / "dashboard"
        copy.mkdir(parents=True)
        shutil.copy2(API, copy / "plugin_api.py")
        with mock.patch.dict(os.environ, {"HERMES_HOME": str(self.tmp / "unused")}):
            os.environ.pop("ISSUE_FLOW_HERMES_HOME", None)
            module = load_api(copy / "plugin_api.py", "issue_flow_projects_api_profile_copy")
            self.addCleanup(sys.modules.pop, "issue_flow_projects_api_profile_copy", None)
            self.assertEqual(module.hermes_home(), self.root)
        with mock.patch.dict(os.environ, {"HERMES_HOME": str(self.profile)}):
            os.environ.pop("ISSUE_FLOW_HERMES_HOME", None)
            self.assertEqual(self.api.hermes_home(), self.root, "a request Hermes runs for another agent")


class PmSessionRoute(PluginBase):
    """GET /projects/{slug}/pm-session (contract 11.8) over a fake state.db of the PM profile."""

    def make_db(self, rows):
        import sqlite3
        db = self.home / "profiles" / "if-pm" / "state.db"
        con = sqlite3.connect(str(db))
        con.execute("CREATE TABLE sessions (id TEXT PRIMARY KEY, source TEXT, chat_id TEXT, cwd TEXT, git_repo_root TEXT, "
                    "title TEXT, parent_session_id TEXT, last_activity_at REAL, started_at REAL, archived INTEGER, "
                    "hidden INTEGER, profile_name TEXT)")
        for r in rows:
            con.execute("INSERT INTO sessions VALUES (?,?,?,?,?,?,?,?,?,?,?,?)", r)
        con.commit()
        con.close()
        return db

    def test_the_route_returns_the_script_answer(self):
        self.project("widgets", "acme", "discordChannel", CHANNEL)
        self.assertEqual(self.api.get_pm_session("widgets"), {"session": None})
        db = self.make_db([("20261202_133109_2420660f", "discord", CHANNEL, None, None, "Widgets", None, 5.5, 1.0, 0, 0, "if-pm")])
        before = db.read_bytes()
        self.assertEqual(self.api.get_pm_session("widgets"), {"session": {
            "id": "20261202_133109_2420660f", "title": "Widgets", "source": "discord", "lastActivityAt": 5.5, "profile": "if-pm"}})
        self.assertEqual(db.read_bytes(), before)

    def test_errors(self):
        self.assertEqual(self.error(self.api.get_pm_session, "ghost").status, 404)
        self.assertEqual(self.error(self.api.get_pm_session, "Bad Slug").status, 400)
        self.assertEqual(self.error(self.api.get_pm_session, "../x").status, 400)
        self.assertEqual(self.error(self.api.get_pm_session, None).status, 400)

    def test_a_missing_script_is_503(self):
        with mock.patch.dict(os.environ, {"ISSUE_FLOW_PROJECTS_SCRIPT": str(self.tmp / "nope.py")}):
            self.assertEqual(self.error(self.api.get_pm_session, "widgets").status, 503)

    def test_route_is_registered_as_get_and_is_a_plain_function(self):
        if not router_available():
            self.skipTest("fastapi is not importable in this interpreter")
        routes = [r for r in self.api.router.routes if r.path == "/projects/{slug}/pm-session"]
        self.assertEqual([sorted(r.methods) for r in routes], [["GET"]])


@unittest.skipUnless(router_available(), "fastapi or httpx is not importable in this interpreter: "
                     "the FastAPI router layer is not exercised (the route functions are, above)")
class PmSessionRouterLayer(PluginBase):
    make_db = PmSessionRoute.make_db

    def test_over_http(self):
        from fastapi import FastAPI
        from fastapi.testclient import TestClient
        app = FastAPI()
        app.include_router(self.api.router, prefix="/api/plugins/issue-flow-projects")
        client = TestClient(app)
        base = "/api/plugins/issue-flow-projects"
        self.project("widgets", "acme", "discordChannel", CHANNEL)
        self.make_db([("s1", "discord", CHANNEL, None, None, "T", None, 1.0, 1.0, 0, 0, "if-pm")])
        r = client.get(f"{base}/projects/widgets/pm-session")
        self.assertEqual((r.status_code, r.json()["session"]["id"]), (200, "s1"))
        self.assertEqual(client.get(f"{base}/projects/ghost/pm-session").status_code, 404)


@unittest.skipUnless(router_available(), "fastapi or httpx is not importable in this interpreter: "
                     "the FastAPI router layer is not exercised (the route functions are, above)")
class IdeaRouterLayer(IdeaFake):
    def setUp(self):
        super().setUp()
        from fastapi import FastAPI
        from fastapi.testclient import TestClient
        app = FastAPI()
        app.include_router(self.api.router, prefix="/api/plugins/issue-flow-projects")
        self.client = TestClient(app)
        self.base = "/api/plugins/issue-flow-projects"

    def test_over_http(self):
        self.assertEqual(self.client.get(f"{self.base}/ideas").json(), {"ok": True})
        self.assertEqual(self.client.get(f"{self.base}/ideas/inventory").json(), {"ok": True})
        r = self.client.post(f"{self.base}/ideas", json={"client": "acme", "slug": "inv", "kickoff": "hello", "members": ["if-pm", "if-ux"]})
        self.assertEqual(r.status_code, 200, r.text)
        self.assertEqual(self.client.delete(f"{self.base}/ideas/inv").status_code, 200)
        self.assertEqual(self.client.delete(f"{self.base}/ideas/inv?disband=true").status_code, 200)
        self.assertEqual(self.client.delete(f"{self.base}/ideas/inv?disband=false").status_code, 200)
        runs = self.runs()
        self.assertEqual([self.tail(r)[:2] for r in runs], [["idea", "list"], ["idea", "show"], ["idea", "add"], ["idea", "remove"],
                                                           ["idea", "remove"], ["idea", "remove"]])
        self.assertEqual(runs[2]["kickoff"], "hello")
        self.assertEqual([("--disband" in r["argv"]) for r in runs[3:]], [False, True, False])

    def test_errors_carry_the_status_and_the_detail(self):
        r = self.client.post(f"{self.base}/ideas", json={"client": "Bad", "slug": "inv", "kickoff": "x"})
        self.assertEqual(r.status_code, 400)
        r = self.client.post(f"{self.base}/ideas", json={"client": "acme", "slug": "inv"})
        self.assertEqual(r.status_code, 400)
        self.assertEqual(self.client.get(f"{self.base}/ideas/Bad%20Slug").status_code, 400)
        with mock.patch.dict(os.environ, {"FAKE_IDEA_FAIL": "projects.py: no idea with slug 'ghost'"}):
            r = self.client.get(f"{self.base}/ideas/ghost")
        self.assertEqual((r.status_code, r.json()["detail"]), (404, "projects.py: no idea with slug 'ghost'"))
        self.assertEqual(self.client.post(f"{self.base}/ideas", content="not json", headers={"Content-Type": "application/json"}).status_code, 422)
        import inspect
        for route in self.api.router.routes:
            self.assertFalse(inspect.iscoroutinefunction(route.endpoint), route.path)


class MoveRoutes(PluginBase):
    """The four routes of contract 12.91. A stand-in for `subprocess.run` keeps the argument list and gives the answer."""

    def setUp(self):
        super().setUp()
        self.runs, self.answer = [], (0, '{"ok": true}', "")

        def run(argv, **kwargs):
            self.assertEqual(argv[1:4], [str(SCRIPT), "--hermes-home", str(self.home)])
            self.runs.append((argv[4:], kwargs["timeout"]))
            return subprocess.CompletedProcess(argv, *self.answer)

        patcher = mock.patch.object(self.api.subprocess, "run", side_effect=run)
        patcher.start()
        self.addCleanup(patcher.stop)

    def both(self, method, path, body=None):
        """[(status, JSON)] of the route: through `dispatch`, and through the router over HTTP."""
        if self.api.router is None or not router_available():
            self.skipTest("fastapi or httpx is not importable in this interpreter")
        from fastapi import FastAPI
        from fastapi.testclient import TestClient
        app = FastAPI()
        app.include_router(self.api.router)
        over_http = TestClient(app).request(method, path, json=body)
        return [self.api.dispatch(method, path, body), (over_http.status_code, over_http.json())]

    def test_hold_and_leftovers_use_only_the_named_options(self):
        path = '/projects/widgets/hold'
        for body in ({}, {'reason': 'wait', 'release': True}, {'release': False}, {'release': 1},
                     *({'reason': value} for value in (None, 1, '', ' ', 'a\nb', 'a\0b', 'a' * 301))):
            self.assertEqual(self.both('POST', path, body), [(400, {'detail': 'give a reason or release: true'})] * 2)
        for key in ('clear', 'accept-loss', 'by'):
            self.assertEqual(self.both('POST', path, {'reason': 'wait', key: True}),
                             [(400, {'detail': f"unknown field '{key}'"})] * 2)
        self.assertEqual(self.runs, [])
        for method, route, body, args, limit in (
                ('POST', path, {'reason': 'wait'}, ['set', '--slug', 'widgets', '--hold', 'wait'], 600),
                ('POST', path, {'reason': '-wait'}, ['set', '--slug', 'widgets', '--hold=-wait'], 600),
                ('POST', path, {'release': True}, ['set', '--slug', 'widgets', '--release-hold'], 600),
                ('GET', '/projects/widgets/leftovers', None, ['leftovers', '--slug', 'widgets'], 300)):
            self.runs.clear()
            self.assertEqual(self.both(method, route, body), [(200, {'ok': True})] * 2)
            self.assertEqual(self.runs, [(args, limit)] * 2)

    def test_the_argument_list_and_the_time_limit_of_each_route(self):
        move = ["transfer", "--slug", "widgets"]
        for method, path, body, args, limit in (
                ("POST", "/projects/widgets/transfer", {"to": "thebeast"}, [*move, "--to", "thebeast", "--dry-run"], 2000),
                ("POST", "/projects/widgets/transfer", {"from": "The-Beast_2.lan"},
                 [*move, "--from", "The-Beast_2.lan", "--dry-run"], 2000),
                ("POST", "/projects/widgets/transfer", {"to": "thebeast", "dryRun": True},
                 [*move, "--to", "thebeast", "--dry-run"], 2000),
                ("POST", "/projects/widgets/transfer", {"to": "thebeast", "dryRun": False},
                 [*move, "--to", "thebeast"], 5400),
                ("POST", "/projects/widgets/transfer", {"from": "thebeast", "dryRun": False},
                 [*move, "--from", "thebeast"], 5400),
                # Contract 12.106.
                ("POST", "/projects/widgets/transfer", {"to": "thebeast", "dryRun": False, "continue": False},
                 [*move, "--to", "thebeast"], 5400),
                ("POST", "/projects/widgets/transfer",
                 {"to": "thebeast", "dryRun": False, "continue": True, "run": "9f86d081884c7d65"},
                 [*move, "--to", "thebeast", "--continue", "--run", "9f86d081884c7d65"], 5400),
                ("POST", "/projects/widgets/transfer", {"from": "thebeast", "continue": True, "run": "9f86d081884c7d65"},
                 [*move, "--from", "thebeast", "--continue", "--run", "9f86d081884c7d65", "--dry-run"], 2000),
                ("GET", "/projects/widgets/transfer", None, ["transfer-status", "--slug", "widgets"], 120),
                ("GET", "/machines/thebeast/projects", None, ["machine-projects", "--machine", "thebeast"], 120),
                ("POST", "/projects/widgets/owner", {"owner": "thebeast"},
                 ["set", "--slug", "widgets", "--owner", "thebeast"], 600)):
            with self.subTest(method=method, path=path, body=body):
                self.runs.clear()
                self.assertEqual(self.both(method, path, body), [(200, {"ok": True})] * 2)
                self.assertEqual(self.runs, [(args, limit)] * 2)

    def test_the_time_limit_is_longer_than_the_steps(self):
        seconds = 900           # TRANSFER_SECONDS of projects.py, for one call of the other machine
        self.assertIn(f"\nTRANSFER_SECONDS = {seconds} ", SCRIPT.read_text())
        # The other machine gets four calls: `inspect`, `push`, `board-out`, `release`, or `inspect`, `board-in`, `take`,
        # `back` (contract 12.188).
        self.assertGreater(self.api.TRANSFER_TIMEOUT, 5 * seconds, "four calls, and time for the work of this machine")
        self.assertGreater(self.api.TRANSFER_LOOK_TIMEOUT, 2 * seconds)

    def test_each_400_before_any_process(self):
        one, dry = "give exactly one of to and from", "dryRun is not valid: true or false"
        for path, body, detail in (
                ("/projects/Bad/transfer", {"to": "thebeast"}, "slug 'Bad' is not valid"),
                ("/projects/widgets/transfer", {}, one),
                ("/projects/widgets/transfer", {"dryRun": False}, one),
                ("/projects/widgets/transfer", {"to": "a", "from": "b", "dryRun": False}, one),
                ("/projects/widgets/transfer", {"to": "a", "from": None}, one),
                ("/projects/widgets/transfer", {"to": "a", "dest": "/x", "dryRun": False}, "unknown field 'dest'"),
                ("/projects/widgets/transfer", {"from": "a", "as": "x", "dryRun": False}, "unknown field 'as'"),
                ("/projects/widgets/transfer", {"to": "a b"}, "to 'a b' is not valid"),
                ("/projects/widgets/transfer", {"to": None}, "to None is not valid"),
                ("/projects/widgets/transfer", {"from": "-oProxyCommand=x"}, "from '-oProxyCommand=x' is not valid"),
                *(("/projects/widgets/transfer", {"to": "a", "dryRun": value}, dry) for value in (None, 0, "false", [])),
                *(("/projects/widgets/transfer", {"to": "a", "dryRun": False, "continue": value},
                   "continue is not valid: true or false") for value in (None, 1, "true", [])),
                *(("/projects/widgets/transfer", {"to": "a", "dryRun": False, "continue": True, "run": value},
                   f"run {value!r} is not valid")
                  for value in (None, 7, "", "9f86d081884c7d6", "9f86d081884c7d650", "9F86D081884C7D65", "9f86d081884c7d65\n", "--dry-run")),
                *(("/projects/widgets/transfer", {"to": "a", "dryRun": False, "run": "9f86d081884c7d65", **more},
                   "run goes with continue") for more in ({}, {"continue": False})),
                *(("/projects/widgets/transfer", {**way, "continue": True, **more}, "continue needs run")
                  for way in ({"to": "a"}, {"from": "a"}) for more in ({}, {"dryRun": True}, {"dryRun": False})),
                ("/projects/Bad/owner", {"owner": "thebeast"}, "slug 'Bad' is not valid"),
                ("/projects/widgets/owner", {}, "owner None is not valid"),
                ("/projects/widgets/owner", {"owner": "local"}, "owner 'local' is not valid: name another machine"),
                ("/projects/widgets/owner", {"owner": "a b"}, "owner 'a b' is not valid"),
                ("/projects/widgets/owner", {"owner": "a", "client": "x"}, "unknown field 'client'")):
            with self.subTest(path=path, body=body):
                self.assertEqual(self.both("POST", path, body), [(400, {"detail": detail})] * 2)
        self.assertEqual(self.both("GET", "/projects/Bad/transfer"), [(400, {"detail": "slug 'Bad' is not valid"})] * 2)
        self.assertEqual(self.both("GET", "/machines/-x/projects"), [(400, {"detail": "machine '-x' is not valid"})] * 2)
        # `dispatch` takes a name as it stands in the path. HTTP decodes it first.
        self.assertEqual(self.both("GET", "/machines/a%20b/projects"), [
            (400, {"detail": "machine 'a%20b' is not valid"}), (400, {"detail": "machine 'a b' is not valid"})])
        self.assertEqual(self.runs, [])

    def test_a_body_that_is_no_json_object(self):
        for path, function in (("/projects/widgets/transfer", self.api.transfer_project),
                               ("/projects/widgets/owner", self.api.set_project_owner),
                               ("/projects/widgets/hold", self.api.change_hold)):
            for body in (None, [], "to", 7):
                with self.subTest(path=path, body=body):
                    err = self.error(function, "widgets", body)
                    self.assertEqual((err.status, err.detail), (400, "the request body must be a JSON object"))
                    called, over_http = self.both("POST", path, body)
                    self.assertEqual(called, (422, {"detail": "body: a JSON object is required"}))
                    self.assertEqual((over_http[0], over_http[1]["detail"][0]["loc"]), (422, ["body"]))
        self.assertEqual(self.runs, [])

    def check(self, body, message, status):
        line = "projects.py: " + message
        self.answer = (1, "", line + "\n")
        with self.subTest(body=body, message=message):
            self.assertEqual(self.both("POST", "/projects/widgets/transfer", body), [(status, {"detail": line})] * 2)

    def test_the_status_of_each_refusal(self):
        never = "a transfer never pushes a branch that pull requests merge into"
        # Some paths and names hold the words of other rules.
        for message, status in (
                ("a transfer of project 'widgets' runs already", 409),
                ("project 'widgets' is not owned by the source machine; its owner there is 'x'", 409),
                (("Hermes can start cards of board if-widgets on the source machine. running: t_a (wait for them). "
                  "todo: t_b (archive them)"), 409),
                (("Hermes would start cards of board if-widgets on the target machine. review: t_a "
                  "(set kanban.review_dispatch to false there)"), 409),
                (("the board 'if-widgets' on the source machine is archived, and the target machine does not have its "
                  "cards; restore it on the source machine first"), 409),
                # The three texts of a source with an older version.
                ("these cards are running or can start: t_a, t_b; wait for them or block them first", 409),
                ("these cards are in review and Hermes can start them: t_a; set kanban.review_dispatch to false on the "
                 "source machine first", 409),
                ("these cards are in todo and Hermes starts them when their parents are done: t_a; archive them on the "
                 "source machine first", 409),
                ("the clone at /x/is not valid pushes origin to another address than it reads: https://h/a/b; remove "
                 "remote.origin.pushurl first", 409),
                ("branch main is ahead of origin/main by 2 commit(s); a transfer never pushes the default branch", 409),
                (f"branch dev is ahead of origin/dev by 1 commit(s); {never}", 409),
                (f"branch dev is not on origin and holds 1 commit(s) that origin lacks; {never}", 409),
                ("branch issue/5-x and origin/issue/5-x have diverged; settle that first", 409),
                ("origin of /x/is not valid names no default branch", 409),
                ("project 'widgets' on the target is another project", 409),
                ("project 'widgets' on the target is owned by 'x'; the source gave it away before", 409),
                ("the projects.py on machine 'thebeast' is too old for a transfer; install this version there first", 502),
                ("machine 'thebeast' gave no answer: the key is not valid", 502),
                ("no saved SSH machine 'thebeast' on this host", 503),
                ("no project with slug 'widgets' on the source machine", 404)):
            for way in ("to", "from"):
                for more in ({}, {"dryRun": False}):
                    self.check({way: "thebeast", **more}, message, status)

    def test_a_failed_step_is_a_502_for_the_other_machine_and_a_500_for_this_one(self):
        for step, side in (("push", "source"), ("board", "source"), ("board", "target"), ("take", "target"),
                           ("release", "source")):
            # The reason holds the words of other rules.
            for reason in ("boom", "the slug is not valid, it already exists", "machine 'thebeast' gave no answer: x"):
                message = f"step {step} failed on the {side} machine: {reason}; run the same command again to continue"
                other = {"source": "from", "target": "to"}[side]
                for way in ("to", "from"):
                    self.check({way: "thebeast", "dryRun": False}, message, 502 if way == other else 500)

    def test_the_status_of_the_other_routes(self):
        for method, path, body, message, status in (
                ("GET", "/machines/aibox/projects", None, "no saved SSH machine 'aibox' on this host", 503),
                ("POST", "/projects/widgets/owner", {"owner": "x"}, "no project with slug 'widgets'", 404)):
            line = "projects.py: " + message
            self.answer = (1, "", line + "\n")
            self.assertEqual(self.both(method, path, body), [(status, {"detail": line})] * 2)


class MoveOverRpc(PluginBase, BoardBase):
    """The real projects.py and two homes behind the routes of contract 12.91. The board moves, too (12.188)."""

    both = MoveRoutes.both

    def setUp(self):
        super().setUp()
        if self.api.router is None:
            self.skipTest("fastapi is not importable in this interpreter")

    def test_desktop_move_answers_match_the_commands(self):
        self.begin("to")

        def call(route, body=None):
            status, answer = self.api.dispatch("GET" if body is None else "POST", "/projects/widgets/" + route, body)
            self.assertEqual(status, 200, answer)
            return answer

        hold = call("hold", {"reason": "Wait for Jo"})
        call("hold", {"release": True})
        self.edit_state(self.source, useRoutes=REFUSED)
        self.edit_state(self.target, useRoutes=REFUSED)
        preview = call("transfer", {"to": "thebeast"})
        result = call("transfer", {"to": "thebeast", "dryRun": False})
        state = call("transfer")
        left = call("leftovers")
        examples = json.loads((DESKTOP_FIX / "move.json").read_text())

        def compare_keys(example, actual, path):
            if isinstance(example, dict):
                self.assertEqual(example.keys(), actual.keys(), path)
                for key, value in example.items():
                    compare_keys(value, actual[key], f"{path}.{key}")
            elif isinstance(example, list) and actual:
                for item in example:
                    compare_keys(item, actual[0], path + "[]")

        self.assertEqual(state["result"], result)
        self.assertEqual(state["last"]["run"], state["run"])
        self.assertEqual(len(state["last"]["todo"]), 3)
        self.assertTrue(preview["board"]["open"])
        self.assertTrue(left["boards"])
        # The test clone has no linked worktree. Check that row against look_at_clone (12.191).
        self.assertEqual(examples["leftovers"]["worktrees"], [
            {"path": "/tree", "branch": "dev", "changed": 0, "onOrigin": True}])
        compare_keys(examples, dict(hold=hold, preview=preview, status=state, leftovers=left), "desktop")

    def test_the_move_goes_on_when_the_page_goes_away(self):
        self.begin("to")
        call = {"method": "POST", "path": "/projects/widgets/transfer", "body": {"to": "thebeast"}, "wait": 20}
        looked = self.api.rpc_call(call)
        self.assertEqual((looked["status"], looked["body"]["dryRun"]), (200, True))
        self.assertEqual(self.api.dispatch("GET", "/projects/widgets/transfer"),
                         (200, {"slug": "widgets", "state": "none", "last": None}))
        self.assertEqual(self.entry(self.here)["owner"], "local")
        # The page asks once, does not wait, and never fetches the answer of its job.
        first = self.api.rpc_call({**call, "body": {"to": "thebeast", "dryRun": False}, "wait": 0})
        self.assertIs(first["done"], False)
        deadline = time.monotonic() + 120
        while (state := self.api.dispatch("GET", "/projects/widgets/transfer")[1])["state"] in ("none", "running"):
            self.assertLess(time.monotonic(), deadline, state)
            time.sleep(0.1)
        self.assertEqual((state["state"], state["result"]), ("done", self.expected()))
        self.assert_moved()

    def test_continue_on_the_page_keeps_both_legacy_boards(self):
        for way in self.both_ways():
            with self.subTest(way=way):
                run = self.legacy_move("running" if way == "to" else "failed")
                body = {way: "thebeast", "continue": True, "run": run}
                route = "/projects/widgets/transfer"
                self.assertEqual(self.api.dispatch("POST", route, body),
                                 (200, self.legacy_preview()))
                expected = self.legacy_result()
                self.assertEqual(self.api.dispatch("POST", route, {**body, "dryRun": False}), (200, expected))
                status, stored = self.api.dispatch("GET", route)
                self.assertEqual((status, stored["state"], stored["result"]), (200, "done", expected))
                self.assert_separate()

    def test_continue_on_the_page_keeps_the_options_of_a_move_from_a_shell(self):
        """Contract 12.106."""
        self.begin("from")
        self.copy = self.tmp / "chosen"
        self.edit_state(self.target, fail=["boards set-default-workdir"])
        self.fails(*self.args, "--dest", str(self.copy))
        self.edit_state(self.target, fail=[])
        status, state = self.api.dispatch("GET", "/projects/widgets/transfer")
        self.assertEqual((status, state["state"], state["dest"], state["as"]), (200, "failed", str(self.copy), "laptop"))
        # The report on the screen can be of another run than the file. Then nothing moves.
        go_on = {"from": "thebeast", "dryRun": False, "continue": True}
        self.assertEqual(self.api.dispatch("POST", "/projects/widgets/transfer", {**go_on, "run": "0" * 16}),
                         (409, {"detail": "projects.py: another move of widgets ran in the meantime, so nothing was moved"}))
        self.assertEqual(self.api.dispatch("GET", "/projects/widgets/transfer"), (200, state))
        status, out = self.api.dispatch("POST", "/projects/widgets/transfer", {**go_on, "run": state["run"]})
        self.assertEqual((status, out["target"]["path"]), (200, str(self.copy)))
        self.assert_moved()

    def test_the_owner_route_names_the_other_machine(self):
        self.begin("to")
        status, body = self.api.dispatch("POST", "/projects/widgets/owner", {"owner": "thebeast"})
        self.assertEqual((status, body["project"]["owner"], self.entry(self.here)["owner"]), (200, "thebeast", "thebeast"))

    def test_a_change_during_a_move_is_a_409(self):
        """Contract 12.95: the real projects.py looks at the lock of the move."""
        self.begin("to")
        lock = self.home / "issue-flow" / "transfer-widgets.lock"
        lock.write_text("")
        before, line = self.photo(), "projects.py: a transfer of project 'widgets' runs already"
        with open(lock) as handle:
            fcntl.flock(handle, fcntl.LOCK_EX)
            for method, path, body in (
                    ("DELETE", "/projects/widgets", None),
                    ("PATCH", "/projects/widgets", {"client": "globex"}),
                    ("PATCH", "/projects/widgets", {"discordChannel": CHANNEL2}),
                    ("PATCH", "/projects/widgets", {"notifyTarget": "telegram:9"}),
                    ("POST", "/projects/widgets/owner", {"owner": "thebeast"})):
                with self.subTest(method=method, body=body):
                    self.assertEqual(self.both(method, path, body), [(409, {"detail": line})] * 2)
                    self.assertEqual(self.photo(), before)

    def test_the_projects_of_the_other_machine(self):
        self.begin("from")
        self.assertEqual(self.api.dispatch("GET", "/machines/thebeast/projects"), (200, {
            "machine": "thebeast", "ok": True, "error": None, "projects": [
                {"slug": "widgets", "owned": True, "key": key_of("gitea", "", str(self.origin.parent), "widgets", "if-widgets")}]}))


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

    def test_the_version_is_the_same_in_both_files(self):
        self.assertEqual(self.manifest["version"], "0.20.0")
        self.assertIn('\nversion: "0.20.0"\n', (PLUGIN / "plugin.yaml").read_text())
        self.assertIn('\nversion: "0.5.0"\n', (ROOT / "plugin.yaml").read_text())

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


def version_answer(message, restart=False, state=None, last="issue-flow 0123456 is in use.", due=None, **more):
    """An answer of GET /version, with a last result of `update` when there is a state. `more` are more keys of it.

    An older `projects.py` gives no `restartDue`, so the key is there only with `due`."""
    update = {"version": 1, "at": "2026-12-26T10:00:00Z", "state": state, "checkout": None, "message": last,
              "restartSince": None, **more}
    return {"applied": None, "checkout": None, "pinned": None, "mainAhead": None, "latest": None, "message": message,
            "update": update if state else None, "restart": restart, **({} if due is None else {"restartDue": due})}


# The answers of GET /version for fifteen loads of the page, null for a 404, the notices of each load, and the lines at
# the foot that are not only the message of the answer (contract 12.68 and 12.72). An `update` without `open` is of
# 12.68. The last four loads are of 12.185.
RESTART_DUE_NOTICE = "Restart the gateway of this machine: a plugin of issue-flow still runs the old version."
RESTART_NOTICE = ("Restart the gateway of this machine, and `hermes serve` or `hermes dashboard` when one runs: "
                  "this page still runs the old version.")
STOPPED_NOTICE = "issue-flow 0123456 is here and not in use: another run of install.sh is at work."
FAILED_NOTICE = "issue-flow 0123456 is not completely in place: cp failed; run projects.py update again"
WAITING_TEXT = ("issue-flow fedcba9 is here and not in use yet: the card t_1 on the board if-one is running. "
                "It comes into use at the next quiet moment.")
OPEN_SOUL = "the SOUL.md of if-pm was edited and stays; the new text is in /src/issue-flow/profiles/if-pm/SOUL.md"
OPEN_BOARD = "the board if-old of the project old is not there"
OFF_TEXT = ("issue-flow was uninstalled on this machine, and nothing is updated. "
            "Remove the plugin: hermes -p default plugins remove issue-flow.")
VERSION_ANSWERS = [version_answer("issue-flow 0123456 is in use. main is not ahead."),
                   version_answer("issue-flow 0123456 is in use.", restart=True, state="applied"),
                   version_answer("The commit in use is not known.", restart=True, state="stopped", last=STOPPED_NOTICE),
                   version_answer("The commit in use is not known.", state="failed", last=FAILED_NOTICE),
                   None,
                   version_answer("issue-flow 0123456 is in use.", state="waiting", last=WAITING_TEXT, open=[],
                                  openBefore=[OPEN_BOARD]),
                   version_answer("issue-flow 0123456 is in use.", restart=True, state="applied", open=[OPEN_BOARD]),
                   version_answer("issue-flow 0123456 is in use.", state="current", open=[OPEN_SOUL, OPEN_BOARD]),
                   version_answer(OFF_TEXT, state="off", last="a text of off", open=[]),
                   version_answer(OFF_TEXT, restart=True, state="off", last="a text of off", open=[]),
                   version_answer("issue-flow 0123456 is in use.", state="applied", open=[]),
                   version_answer("issue-flow 0123456 is in use.", due=True),
                   version_answer("issue-flow 0123456 is in use.", restart=True, due=True),
                   version_answer("issue-flow 0123456 is in use.", due=False),
                   version_answer("issue-flow 0123456 is in use.")]
VERSION_NOTICES = [[], [RESTART_NOTICE], [RESTART_NOTICE, STOPPED_NOTICE], [FAILED_NOTICE], [], [],
                   [RESTART_NOTICE, f"1 point needs a person: {OPEN_BOARD}."],
                   [f"2 points need a person: {OPEN_SOUL}; {OPEN_BOARD}."], [], [RESTART_NOTICE], [],
                   [RESTART_DUE_NOTICE], [RESTART_NOTICE], [], []]
VERSION_FEET = {5: f"issue-flow 0123456 is in use. {WAITING_TEXT}"}


@unittest.skipUnless(shutil.which("node"), "node is not on PATH: the page of the web dashboard is not run")
class DashboardOwner(unittest.TestCase):
    """The web dashboard shows a project of another owner only by name (contract 12.45)."""

    LINE = ("A project that runs on another machine is shown here only by name. Open the Projects page of the "
            "desktop app or the Webapp for its status.")
    BUTTONS = ["Edit channel", "Usage", "Remove"]

    def row(self, slug, **more):
        return dict({"slug": slug, "client": "acme", "path": "/src/" + slug, "board": "if-" + slug,
                     "discordChannel": None, "forge": {"type": "github", "owner": "acme", "repo": slug},
                     "cards": {"ready": 2}}, **more)

    def show(self, *projects, versions=(None,), usage=None, machines=(), steps=()):
        driver = ROOT / "tests" / "fixtures" / "projects" / "dashboard" / "driver.js"
        r = subprocess.run(["node", str(driver), str(DASH / "dist" / "index.js"), json.dumps(projects),
                            json.dumps(versions), json.dumps(usage), json.dumps(machines), json.dumps(steps)],
                           capture_output=True, text=True, timeout=60)
        self.assertEqual(r.returncode, 0, r.stderr[-3000:])
        return json.loads(r.stdout)

    def test_a_hold_has_a_badge_but_no_action(self):
        hold = {"reason": "Check the board", "by": "Jo", "since": "noon"}
        out = self.show(self.row("widgets", hold=hold), self.row("tools", owner="lab", hold=hold))
        self.assertEqual(out["holds"], [["On hold", "Check the board"]] * 2)
        self.assertEqual([r["buttons"] for r in out["tables"][0]["rows"]], [self.BUTTONS, []])

    def test_the_row_shows_the_warnings_of_a_change_of_the_channel_until_its_next_action(self):
        """Contract 12.174."""
        def change(*warnings):
            return [{"click": "Edit channel"}, {"type": "600000000000000003", "answer": {"warnings": list(warnings)}},
                    {"click": "Save"}]

        both = ["Warning: the first one", "Warning: the second one"]
        for next_action in ("Edit channel", "Usage", "Remove"):
            with self.subTest(next_action):
                out = self.show(self.row("widgets"), usage={"board": "if-widgets", "total": {}, "byRole": {}},
                                steps=[*change("the first one", "the second one"), {"click": next_action}])
                self.assertEqual(out["steps"], [[], [], both, []])
        out = self.show(self.row("widgets"), steps=change())
        self.assertEqual(out["steps"], [[], [], []])
        self.assertEqual(out["tables"], [{"rows": [self.shown("widgets")], "lines": []}])

    # The steps of an add of `shelf-labels` in the form (contract 12.175). The header and the form have a button `Add project`.
    def add_steps(self, *warnings):
        answer = {"warnings": list(warnings)} if warnings else {}
        return [{"click": "Add project"},
                {"fill": {"ifp-client": "acme", "ifp-slug": "shelf-labels", "ifp-path": "/src/shelf-labels"}},
                {"click": "Add project", "answer": answer}]

    REMOVE = staticmethod(lambda *warnings: [
        {"click": "Remove"},
        {"click": "Confirm remove", "answer": {"removed": "widgets", "warnings": list(warnings)} if warnings
         else {"removed": "widgets"}}])

    def test_the_page_shows_each_warning_of_an_add_until_refresh(self):
        """Contract 12.175."""
        lines = ["shelf-labels: the first one", "shelf-labels: the second one"]
        out = self.show(self.row("widgets"), steps=[*self.add_steps("the first one", "the second one"),
                                                    {"click": "Refresh"}])
        added = out["after"][2]
        self.assertEqual((added["lines"], added["form"]), (lines, False))
        self.assertIn("/projects?cards=true", added["asked"])      # the list has loaded again
        self.assertEqual(out["after"][3]["lines"], [])

    def test_the_page_shows_no_line_for_an_add_without_a_warning(self):
        out = self.show(self.row("widgets"), steps=self.add_steps())
        self.assertEqual((out["after"][2]["lines"], out["after"][2]["form"]), ([], False))

    def test_the_page_shows_each_warning_of_a_remove_until_the_next_write_or_refresh(self):
        """Contract 12.175."""
        lines = ["widgets: the first one", "widgets: the second one"]
        removed = self.REMOVE("the first one", "the second one")
        out = self.show(self.row("widgets"), steps=removed)
        self.assertEqual(out["after"][1]["lines"], lines)
        self.assertIn("/projects?cards=true", out["after"][1]["asked"])
        for name, more, at, left in (("Refresh", [{"click": "Refresh"}], 2, []),
                                     ("the next add", self.add_steps(), 4, []),
                                     ("the next remove", self.REMOVE(), 3, [])):
            with self.subTest(name):
                out = self.show(self.row("widgets"), steps=[*removed, *more])
                self.assertEqual(out["after"][at]["lines"], left)
        out = self.show(self.row("widgets"), steps=self.REMOVE())
        self.assertEqual(out["after"][1]["lines"], [])

    def shown(self, slug, name=None, counts="ready 2", actions="Edit channel Usage Remove", buttons=None):
        return {"cells": [name or slug + " Runs on this machine", f"github acme/{slug} /src/{slug}", "if-" + slug, counts, "-", actions],
                "buttons": self.BUTTONS if buttons is None else buttons}

    def test_a_project_of_another_owner_has_its_name_only(self):
        out = self.show(self.row("widgets", owner="local"), self.row("gadgets", owner="thebeast", cards=None))
        self.assertEqual(out["tables"], [{"rows": [
            self.shown("widgets"),
            self.shown("gadgets", name="gadgets Runs on thebeast", counts="on thebeast", actions="", buttons=[]),
        ], "lines": [self.LINE]}])
        self.assertNotIn("Next step", out["text"])

    def test_a_saved_machine_adds_the_move_sentence_without_a_move_button(self):
        out = self.show(self.row("widgets"), machines=[{"id": "thebeast", "label": "The Beast"}])
        self.assertEqual(out["tables"], [{"rows": [self.shown("widgets")], "lines": [
            self.LINE + " To move a project, open the Projects page of the desktop app or the Webapp."]}])

    def test_local_projects_without_a_saved_machine_have_no_note(self):
        out = self.show(self.row("widgets", owner="local"), self.row("older", cards=None))
        self.assertEqual(out["tables"], [{"rows": [
            self.shown("widgets"), self.shown("older", counts="unavailable")], "lines": []}])

    def test_a_client_named_as_a_member_of_an_object_is_shown(self):
        """Contract 12.102: a name from outside is a name like each other one."""
        out = self.show(self.row("widgets"), self.row("gadgets", client="constructor"),
                        self.row("gizmos", client="__proto__"), self.row("cogs", client="toString"))
        self.assertEqual(out["tables"], [{"rows": [self.shown(slug)], "lines": []}
                                         for slug in ("gizmos", "widgets", "gadgets", "cogs")])
        cards = out["loads"][0]["blocks"][1:]
        for card, title in zip(cards, ("__proto__ (1) ", "acme (1) ", "constructor (1) ", "toString (1) "), strict=True):
            self.assertTrue(card["text"].startswith(title), card)

    def test_a_status_and_a_role_named_as_a_member_of_an_object_are_shown(self):
        """Contract 12.102: the counts of the cards and the usage of the roles."""
        counts = {"toString": 3, "constructor": 1, "__proto__": 2}
        role = {"runs": 1, "requests": 2, "inputTokens": 3, "outputTokens": 4, "costUsd": 5}
        report = {"board": "if-widgets", "total": dict(role, missing=0),
                  "byRole": {name: dict(role, runs=runs) for name, runs in counts.items()}}
        out = self.show(self.row("widgets", cards=counts), usage=report)
        self.assertEqual(out["tables"], [{"rows": [
            self.shown("widgets", counts="__proto__ 2 constructor 1 toString 3")], "lines": []}])
        self.assertEqual(out["usage"], [[[name, str(counts[name]), "2", "3", "4", "$5.00"]
                                         for name in ("__proto__", "constructor", "toString")]])

    def test_the_version_and_the_notices(self):
        """Contract 12.68: the notices stand between the head of the page and the list, the line at its foot."""
        loads = self.show(self.row("widgets"), versions=VERSION_ANSWERS)["loads"]
        self.assertEqual(len(loads), len(VERSION_ANSWERS))
        for number, (load, answer, notices) in enumerate(zip(loads, VERSION_ANSWERS, VERSION_NOTICES, strict=True)):
            with self.subTest(answer):
                self.assertEqual(load["asked"], ["/version", "/machines", "/projects?cards=false", "/projects?cards=true"])
                head, *shown, table = load["blocks"][:len(notices) + 2]
                self.assertEqual((head["type"], table["type"]), ("Card", "Card"))
                self.assertTrue(head["text"].startswith("Projects Refresh "), head)
                self.assertTrue(table["text"].startswith("acme (1) "), table)
                self.assertEqual(shown, [{"type": "div", "text": text, "props": {
                    "key": text, "className": "ifp-panel", "role": "status"}} for text in notices])
                self.assertEqual(load["blocks"][len(notices) + 2:], [
                    {"type": "p", "text": VERSION_FEET.get(number, answer["message"]), "props": {"className": "text-sm text-muted-foreground"}}]
                    if answer else [])
                self.assertNotIn("Not Found", json.dumps(load))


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
            self.assertTrue(path.startswith("/projects") or path in ("/version", "/machines"), path)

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

    def test_the_project_table_scrolls_inside_a_narrow_page(self):
        self.assertTrue('className: "ifp-projects-scroll"' in self.js)
        self.assertRegex(self.css, r"\.ifp-projects-scroll\s*\{[^}]*overflow-x: auto;")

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
    for m in re.finditer(r'@router\.(get|post|put|patch|delete)\("([^"]+)"\)\s*\n\s*def \w+\(([^)]*)\)', text):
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
    """plugins/issue-flow-projects/desktop/plugin.js (contract sections 10.5, 11.6, 12.5, 12.8, 12.9 and 12.10 \"The page\")."""

    # What the reference lists at "SDK exports at a glance" (Host, Area constants, UI kit): the names this
    # plugin may import from '@hermes/plugin-sdk'. ToggleRow and ListRow are named in the text of "Plugin
    # settings pages" but are not exports and have no documented props, so they must not be used.
    SDK_DOCUMENTED = {"host", "ROUTES_AREA", "SIDEBAR_NAV_AREA", "SETTINGS_PLUGINS_AREA", "Button", "SandboxedFrame", "useValue"}
    HOST_DOCUMENTED = {"host.state", "host.newChat", "host.composer", "composer.setDraft", "host.openSession", "host.notify", "host.request"}
    # "Composer draft API" (setDraft: stored or runtime id), "Host API": newChat(profile?), openSession(id, {profile?, intent?}) of a
    # stored session, notify({kind, message}), request(method, params?, timeoutMs?) (the gateway JSON-RPC door, contract 12.15)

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

    def test_only_documented_sdk_names_are_imported(self):
        imported = set()
        for match in re.finditer(r"(?m)^import\s*\{([^}]*)\}\s*from\s*'@hermes/plugin-sdk'", self.js):
            imported |= {n.strip() for n in match.group(1).split(",") if n.strip()}
        self.assertTrue(imported)
        self.assertLessEqual(imported, self.SDK_DOCUMENTED)
        for name in ("ToggleRow", "ListRow", "SegmentedControl", "Switch", "Select", "CopyButton", "ConfirmDialog"):
            self.assertNotRegex(self.js, rf"\bh\(\s*{name}\b", f"{name}: the reference gives no props for it")
        self.assertNotRegex(self.js, r"\bwindow\.hermesDesktop\b|\blocalStorage\b|\bdocument\.")

    def test_every_rest_path_is_a_route_of_the_backend(self):
        routes = plugin_routes()
        self.assertGreaterEqual(len(routes), 16)
        calls = []
        for m in re.finditer(r"\bcall\('(GET|POST|PUT|PATCH|DELETE)',", self.js):
            args = split_args(self.js, m.end())
            calls.append((m.group(1), path_template(args[0])))
        self.assertGreaterEqual(len(calls), 14)
        seen = set()
        for method, template in calls:
            path, _, query = template.partition("?")
            matching = [r for r in routes if r[0] == method and r[1] == path]
            self.assertTrue(matching, f"{method} {template} is not a route of plugin_api.py: {routes}")
            for name in re.findall(r"([a-z_]+)=", query):
                self.assertIn(name, matching[0][2], f"{template}: {name} is not a parameter of the route")
            seen.add((method, path))
        self.assertEqual(seen, {("GET", "/projects"), ("POST", "/projects"), ("PATCH", "/projects/{}"),
                                ("DELETE", "/projects/{}"), ("GET", "/projects/{}/usage"),
                                ("POST", "/projects/{}/transfer"), ("GET", "/projects/{}/transfer"),
                                ("POST", "/projects/{}/hold"), ("GET", "/projects/{}/leftovers"),
                                ("POST", "/projects/{}/owner"), ("GET", "/machines/{}/projects"),
                                ("GET", "/projects/{}/remote"), ("GET", "/projects/{}/digest"),
                                ("GET", "/projects/{}/parked/{}"),
                                ("POST", "/projects/{}/parked/{}/answer"),
                                ("GET", "/clients/full"), ("POST", "/clients"), ("PATCH", "/clients/{}"),
                                ("DELETE", "/clients/{}"), ("GET", "/settings"), ("PUT", "/settings"),
                                ("GET", "/discord/channels"), ("POST", "/discord/channels"),
                                ("GET", "/github/owners"), ("GET", "/machines"), ("GET", "/version"),
                                ("GET", "/projects/{}/spec"),
                                ("GET", "/projects/{}/spec/page"), ("POST", "/projects/{}/spec/comments"),
                                ("DELETE", "/projects/{}/spec/comments/{}"), ("GET", "/projects/{}/pm-session"),
                                ("GET", "/ideas"), ("GET", "/ideas/{}"), ("POST", "/ideas"), ("DELETE", "/ideas/{}"),
                                ("GET", "/ideas/{}/questions"), ("POST", "/ideas/{}/questions/request"),
                                ("POST", "/ideas/{}/answers"), ("POST", "/ideas/{}/plan"), ("POST", "/ideas/{}/approve"),
                                ("POST", "/ideas/{}/continue"), ("POST", "/ideas/{}/start"),
                                ("POST", "/ideas/{}/hand-off"),
                                ("POST", "/ideas/{}/amend"),
                                ("POST", "/ideas/{}/restart"), ("POST", "/ideas/{}/wake"), ("POST", "/ideas/{}/members"),
                                ("GET", "/ideas/{}/spec"), ("GET", "/ideas/{}/spec/page"),
                                ("POST", "/ideas/{}/spec/comments"), ("DELETE", "/ideas/{}/spec/comments/{}")})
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
        r = subprocess.run([NODE, str(tmp / "driver.mjs"), str(tmp / "plugin.mjs"), json.dumps(VERSION_ANSWERS),
                            (DESKTOP_FIX / "move.json").read_text()],
                           capture_output=True, text=True,
                           cwd=str(tmp), timeout=120)
        self.assertEqual(r.returncode, 0, r.stderr[-9000:])  # the driver names each case that fails
        self.out = json.loads(r.stdout)
        self.sc = self.out["scenarios"]
        self.check_contract()
        self.check_page_state()
        # Contract 12.99: each source went through each row of the table. The driver compares the texts.
        self.assertEqual(self.sc["sources"], [[name, [1, 2, 1, 3, 4, 5, 4, 3]] for name in (
            "list", "machines", "channel names", "board", "board, no answer of the backend", "digest")])
        self.check_loading()
        self.check_errors()
        self.check_actions()
        self.check_channel_editor()
        self.check_channel_warnings()
        self.check_write_warnings()
        self.check_add_form()
        self.check_next_step()
        self.check_settings_page()
        self.check_clients()
        self.check_channel_names()
        self.check_buttons()
        self.check_add_layout()
        self.check_spec_control_and_view()
        self.check_spec_navigation()
        self.check_spec_comments()
        self.check_spec_notices_and_hand_off()
        self.check_frame_stub()
        self.check_pm_conversation()
        self.check_idea_form()
        self.check_idea_submit()
        self.check_idea_rows()
        self.check_idea_remove()
        self.check_idea_process()
        self.check_idea_questions()
        self.check_idea_plan_approve_publish()
        self.check_tabs()
        self.check_idea_view()
        self.check_interview()
        self.check_idea_restart_wake()
        self.check_idea_challenger()
        self.check_transport()
        self.check_version()
        self.check_move_table()
        self.assertEqual(self.sc["ownership"], {
            "local": {"buttons": ["Spec", "Usage", "Edit channel", "Remove"], "next": True, "owner": ["Runs on this machine"]},
            "remote": {"buttons": ["Spec"], "next": False, "owner": ["Runs on thebeast"]},
        })

    # -- checks on the node run; each reads self.out / self.sc ------------------------------------

    def check_move_table(self):
        """Contract 12.96: the driver asserted each case of the table. This says that no row was left out, here and in the contract."""
        rows = {str(n) for n in range(1, 23)} | {"6a", "18a"}
        self.assertEqual(set(self.sc["moveTable"]), rows)
        contract = (ROOT / "docs" / "phase2-contract.md").read_text(encoding="utf-8")
        section = contract.split("\n### 12.96 ", 1)[1].split("\n### ", 1)[0]
        self.assertEqual(set(re.findall(r"(?m)^\| (\d+a?) \|", section)), rows)
        # Contract 12.106 has the cases on the identity of a project. Each name is in its section.
        section = contract.split("\n### 12.106 ", 1)[1].split("\n### ", 1)[0]
        self.assertEqual(re.findall(r"(?m)^\| `` (.+?) `` \|", section), self.sc["identity"])

    def check_page_state(self):
        """Contract 12.116, 12.119, 12.124, 12.130, 12.132, 12.140 and 12.144: the driver asserted each case. This says that the contract names each one, and no other."""
        contract = (ROOT / "docs" / "phase2-contract.md").read_text(encoding="utf-8")
        for number, scenario in (("12.116", "pageState"), ("12.119", "otherHost"), ("12.124", "moveShows"), ("12.130", "keptResult"),
                                 ("12.132", "addIdentity"), ("12.140", "ownerEntry"),
                                 ("12.144", "backAgain")):
            section = contract.split(f"\n### {number} ", 1)[1].split("\n### ", 1)[0]
            self.assertEqual(re.findall(r"(?m)^\| `` (.+?) `` \|", section), self.sc[scenario], number)

    def check_version(self):
        """Contract 12.68: the notices stand between the head of the panel and the list, the line at its foot."""
        loads = self.sc["version"]
        self.assertEqual(len(loads), len(VERSION_ANSWERS))
        for number, (load, answer, notices) in enumerate(zip(loads, VERSION_ANSWERS, VERSION_NOTICES, strict=True)):
            with self.subTest(answer):
                self.assertEqual(load["asked"], ["GET"], "one look at each load")
                head, *shown, table = load["blocks"][:len(notices) + 2]
                self.assertEqual(head["text"], "Machines: loading… Channel names: loading… Refresh Add project")
                self.assertNotIn("border", head["props"]["style"])
                self.assertTrue(table["text"].startswith("zeta (1) "), table)
                self.assertEqual([(n["tag"], n["props"]["role"], n["props"]["style"], n["text"]) for n in shown],
                                 [("div", "status", {"display": "flex", "flexDirection": "column", "flexShrink": 0,
                                                      "gap": "8px", "padding": "12px", "borderRadius": "6px",
                                                      "border": "1px solid var(--ui-stroke-secondary)"}, text) for text in notices])
                self.assertEqual([(n["tag"], n["props"], n["text"]) for n in load["blocks"][len(notices) + 2:]],
                                 [("span", {"style": {"color": "var(--ui-text-tertiary)"}},
                                   VERSION_FEET.get(number, answer["message"]))] if answer else [])
        self.assertEqual(len(loads[0]["before"]), 2, "nothing is shown before the answer")

    def check_transport(self):
        """Contract 12.15: the routes over plugin JSON-RPC, ctx.rest only for a backend without the methods."""
        t = self.sc["transport"]
        call, wait = "plugin.issue-flow-projects.call", "plugin.issue-flow-projects.wait"
        self.assertEqual(t["quickSent"], [[call, {"method": "GET", "path": "/settings"}, 45000]])
        self.assertEqual(t["quick"], {"got": {"state": "ok", "value": {"settings": {"dataDir": "~/src"}, "file": {}}}, "rest": 0})
        self.assertEqual(t["slowPending"], "pending")
        job = "a" * 32
        self.assertEqual(t["slow"]["sent"], [[call, {"method": "POST", "path": "/projects", "body": {"slug": "widgets"}}, 45000],
                                             [wait, {"job": job}, 45000], [wait, {"job": job}, 45000]])
        self.assertEqual((t["slow"]["got"], t["slow"]["rest"]), ({"state": "ok", "value": {"project": {"slug": "widgets"}}}, 0))
        self.assertEqual(t["routeError"]["got"]["state"], "error")
        self.assertEqual(t["routeError"]["got"]["message"], "404: {\"detail\":\"projects.py: no project with slug 'nope'\"}",
                         "the shape ctx.rest throws, so the page reads both the same way")
        self.assertEqual(t["routeError"]["rest"], 0)
        self.assertEqual((t["late"]["got"]["state"], t["late"]["got"]["name"]), ("error", "AbortError"))
        self.assertEqual((t["late"]["sent"], t["late"]["rest"]), (1, 0), "no wait is sent after the time allowed, and no HTTP request")
        self.assertEqual(t["unreadable"]["state"], "error")
        self.assertRegex(t["unreadable"]["message"], r"^502: .*cannot read")
        self.assertEqual(t["fallbackRest"], [["PUT", "/settings", {"set": {"dataDir": "/data"}}, 620000]])
        self.assertEqual(t["fallback"]["got"], {"state": "ok", "value": {"settings": {}}})
        self.assertEqual(t["fallback"]["rpcCalls"], 1, "the backend is asked once whether it has the methods")
        self.assertEqual([c[:2] for c in t["fallback"]["rest"]], [["PUT", "/settings"], ["GET", "/settings"]])
        self.assertEqual(t["otherFailure"], {"got": {"state": "error", "message": "Hermes gateway unavailable", "name": "Error"}, "rest": 0},
                         "a failed RPC is not repeated over HTTP: the route may have run")
        self.assertEqual(t["page"]["rest"], 0)
        self.assertEqual(t["page"]["methods"], [call])
        self.assertTrue({"/clients/full", "/settings", "/projects?cards=true&open=true", "/machines", "/discord/channels"} <= set(t["page"]["paths"]))
        self.assertTrue(t["page"]["shows"])

    def test_the_frame_gets_only_the_props_and_urls_the_reference_gives(self):
        # "Embedding external content": src, title, sandbox, className, style, onLoad, onError, ref; a data: URL;
        # no extra sandbox token that the allowlist would drop (allow-same-origin and the like are never asked for)
        calls = re.findall(r"h\(SandboxedFrame, \{([^}]*)\}", self.js)
        self.assertEqual(len(calls), 1, "one frame in the page")
        keys = {k.strip().split(":")[0].strip() for k in re.split(r",\s*(?=\w+:)", calls[0])}
        self.assertLessEqual(keys, {"src", "title", "sandbox", "className", "style", "onLoad", "onError", "ref"})
        self.assertTrue({"src", "title", "ref"} <= keys)
        self.assertNotIn("sandbox", keys, "the default posture (allow-scripts) is what a spec page needs")
        self.assertNotRegex(self.js, r"allow-(same-origin|top-navigation|popups|modals)")
        self.assertIn("'data:text/html;charset=utf-8;base64,'", self.js)
        self.assertNotRegex(self.js, r"srcdoc|<webview|\.contentWindow\.postMessage")
        # messages are filtered by source and type, and the listener is the scoped one
        self.assertRegex(self.js, r"event\.source !== guest")
        self.assertRegex(self.js, r"data\.type !== SPEC_NAV")
        self.assertNotRegex(self.js, r"window\.addEventListener|\baddEventListener\(window")
        self.assertRegex(self.js, r"ctx\.addEventListener\(target, type, listener\)")

    def check_contract(self):
        out = self.out
        self.assertEqual((out["id"], out["name"]), ("issue-flow-projects", "Projects"))
        self.assertEqual(out["keys"], ["id", "name", "register"])
        reg = self.sc["register"]
        pages = [c for c in reg["registered"] if c["area"] == reg["areas"]["routes"]]
        navs = [c for c in reg["registered"] if c["area"] == reg["areas"]["nav"]]
        self.assertEqual(len(reg["registered"]), 2, "exactly one page and one nav entry")
        self.assertEqual((len(pages), len(navs)), (1, 1))
        self.assertTrue(pages[0]["hasRender"])
        self.assertEqual(navs[0]["data"], {"path": pages[0]["data"]["path"], "label": "Projects", "codicon": "project"})
        self.assertTrue(pages[0]["data"]["path"].startswith("/"))
        # one settings page, registered as "Plugin settings pages" gives it
        self.assertEqual(len(reg["settingsPages"]), 1)
        page = reg["settingsPages"][0]
        self.assertEqual((page["id"], page["title"], page["icon"], page["hasRender"]), ("settings", "Projects", "project", True))
        self.assertLessEqual(set(page["keys"]), {"id", "title", "icon", "order", "render", "children"})
        # on a host without registerSettingsPage, the same contribution spelled out
        self.assertEqual(len(reg["fallback"]), 1)
        self.assertEqual(reg["fallback"][0]["data"], {"icon": "project"})
        self.assertEqual(reg["fallbackOthers"], 2)
        self.assertLessEqual(set(reg["touched"]), CTX_MEMBERS)
        self.assertEqual(reg["restCalls"], 0, "register() asks the backend nothing")
        self.assertLessEqual(set(out["ctxTouched"]), CTX_MEMBERS)
        self.assertLessEqual(set(out["hostTouched"]), self.HOST_DOCUMENTED)
        self.assertEqual(set(out["hostTouched"]), self.HOST_DOCUMENTED)

    def check_pm_conversation(self):
        """Contract 11.8: controls, when they appear, what they do, and that nothing is sent."""
        c = self.sc["pmConversation"]
        sid = "20261202_133109_2420660f"
        self.assertEqual(c["pending"], [[[True, 0, 0], 0, [sid]], [[True, 0, 0], 1, ["new"]]] * 2)
        self.assertEqual(c["early"], [["/projects/early/pm-session"], 1])
        plain = {"Approve the spec": 0, "Ask for a revision": 0, "Open the PM conversation": 0}
        only = lambda counts, **more: {**{k: v for k, v in counts.items() if k in plain}, **{}} == {**plain, **more}
        # who asks for the conversation: a project that shows a Spec control or a next step that names the PM, by GET, no body
        self.assertEqual(c["asked"], [["GET", "/projects/plan/pm-session", None], ["GET", "/projects/hasspec/pm-session", None],
                                      ["GET", "/projects/zed/pm-session", None]])
        first = "Load the skill project-planner and go on with the plan of this project. Repository: /src/gadgets. Work in that folder."
        self.assertEqual(c["fresh"], [
            {"opened": [], "drafts": [["new", first + "\n" + text]], "toasts": [], "clip": [],
             "newChats": 1, "profiles": ["if-pm"], "requests": 0}
            for text in ["I have no comments. The spec is approved.", "I left 1 review comment on the spec. Revise."] * 2
        ])
        inherit = first.replace("project-planner", "project-inherit")
        self.assertEqual(c["resume"], [
            {"count": 1, "messages": [message], "profiles": ["if-pm", "if-pm"], "clip": [],
             "drafts": [["new", inherit], ["new", inherit + "\nI left 1 review comment on the spec. Revise."]]}
            for message in ('Planning is at the stage "interview". 2 questions wait for your answer.',
                            'The spec waits for your approval.')
        ] + [{"count": 0, "messages": [], "profiles": [], "drafts": [], "clip": []}])
        self.check_ready_for_approval(c["ready"], first)
        self.assertEqual(c["fallback"], [
            {"clip": [first + "\nI left 1 review comment on the spec. Revise.", "cd /src/gadgets && hermes -p if-pm"],
             "visible": [1, 1], "drafts": [], "failed": failed} for failed in (False, True)
        ])
        for counts in (c["noSession"]["counts"], c["failedLookup"]["counts"]):
            self.assertTrue(only(counts, **{"Ask for a revision": 1}), counts)
            self.assertEqual((counts["Copy the text"], counts["Open a new chat with this text"]), (3, 2))
        self.assertFalse(c["noSession"]["text"])
        self.assertEqual(c["noSession"]["snap"], {"opened": [], "drafts": [], "toasts": [], "clip": [], "newChats": 0})
        self.assertTrue(c["failedLookup"]["quiet"], "a failed lookup is no session, not an error on the page")
        self.assertEqual(c["copyClip"], ["I left 1 review comment on the spec. Revise."])
        self.assertEqual(c["newChatStill"]["newChats"], ["if-pm"])
        self.assertEqual(c["newChatStill"]["drafts"][0][0], "new")
        self.assertEqual(c["newChatStill"]["opened"], 0)
        # one open comment: Ask for a revision (not Approve); the session id is the stored id, the profile the PM's
        self.assertTrue(only(c["withComment"]["counts"], **{"Ask for a revision": 1, "Open the PM conversation": 3}), c["withComment"])
        self.assertTrue(c["withComment"]["text"])
        snap = c["revision"]["snap"]
        self.assertEqual(snap["opened"], [[sid, {"profile": "if-pm"}]])
        self.assertEqual(snap["drafts"], [[sid, "I left 1 review comment on the spec. Revise."]])
        self.assertEqual((snap["clip"], snap["toasts"], snap["newChats"]), ([], [], 0))
        self.assertTrue(c["revision"]["note"])
        self.assertEqual(c["revision"]["rest"], 0, "the page asks the backend for nothing when it opens the conversation")
        # the three wordings
        self.assertEqual(c["three"]["drafts"], [[sid, "I left 3 review comments on the spec. Revise."]])
        self.assertTrue(only(c["three"]["counts"], **{"Ask for a revision": 1, "Open the PM conversation": 3}))
        self.assertTrue(only(c["zeroCounts"], **{"Approve the spec": 1, "Open the PM conversation": 3}))
        self.assertEqual(c["zero"]["snap"]["drafts"], [[sid, "I have no comments. The spec is approved."]])
        self.assertEqual(c["zero"]["snap"]["opened"], [[sid, {"profile": "if-pm"}]])
        self.assertTrue(only(c["resolvedCounts"], **{"Approve the spec": 1, "Open the PM conversation": 3}), "a resolved comment is no open comment")
        self.assertTrue(only(c["errorCounts"], **{"Open the PM conversation": 2}), "no hand-off text, so no control that places one")
        # Open the PM conversation: opened with the profile the backend named, no draft, nothing copied
        self.assertEqual(c["plainOpen"]["snap"], {"opened": [[sid, {"profile": "boss"}]], "drafts": [], "toasts": [], "clip": [], "newChats": 0})
        self.assertTrue(c["plainOpen"]["note"])
        self.assertEqual(c["rowOpen"]["opened"], [[sid, {"profile": "if-pm"}]])
        self.assertEqual(c["rowOpen"]["drafts"], 0)
        self.assertEqual(c["rowOpen"]["counts"]["Approve the spec"] + c["rowOpen"]["counts"]["Ask for a revision"], 1, "only the Spec view has them")
        # a draft that is refused while the conversation mounts is asked again; when it never is taken: clipboard, note, toast
        late = c["lateDraft"]
        self.assertEqual(len(late["drafts"]), 3)
        self.assertEqual((late["clip"], late["toasts"]), ([], 0))
        self.assertTrue(late["note"])
        never = c["neverDraft"]
        self.assertEqual((never["tries"], never["ids"], never["opened"]), (8, [sid], 1))
        self.assertEqual(never["clip"], ["I left 1 review comment on the spec. Revise."])
        self.assertEqual([t["kind"] for t in never["toasts"]], ["warning"])
        self.assertTrue(never["note"])
        self.assertEqual(c["draftThrows"]["clip"], ["I left 1 review comment on the spec. Revise."])
        self.assertTrue(c["draftThrows"]["note"])
        self.assertTrue(c["noClipboard"]["note"])
        self.assertEqual(c["openFails"]["clip"], ["I left 1 review comment on the spec. Revise."])
        self.assertEqual(c["openFails"]["drafts"], 0, "no draft for a conversation that did not open")
        self.assertTrue(c["openFails"]["note"])
        self.assertEqual((c["openFailsPlain"]["clip"], c["openFailsPlain"]["toasts"]), ([], 1))
        self.assertTrue(c["openFailsPlain"]["note"])
        # Reload of the spec asks again; a conversation that appeared meanwhile is found
        self.assertEqual((c["beforeReload"], c["reloadAsks"]), (0, ["/projects/gadgets/pm-session"]))
        self.assertTrue(only(c["afterReload"], **{"Ask for a revision": 1, "Open the PM conversation": 2}))

    def check_ready_for_approval(self, ready, first):
        """Contract 12.52: "Approve the spec" is there only when the plan is ready for it."""
        def case(approve, go_on, conversation, sentence, text, drafts):
            return {"approve": approve, "goOn": go_on, "conversation": conversation, "sentence": sentence, "text": text,
                    "drafts": drafts}

        go = [["new", first]]
        self.assertEqual(ready, {
            "review": case(1, 0, 0, 0, 1, []),
            "waits": case(1, 1, 0, 0, 1, []),               # "Next step" has "Go on with the plan"
            "reviewSession": case(1, 0, 1, 0, 1, []),
            "draft": case(0, 1, 0, 1, 0, go),
            "noStatus": case(0, 1, 0, 1, 0, go),
            "draftSession": case(0, 1, 1, 1, 0, go),
            "seed": case(0, 2, 0, 1, 0, go),
            "writing": case(0, 2, 0, 1, 0, go),
            "answers": case(0, 2, 0, 1, 0, go),
            "finished": case(0, 1, 0, 1, 0, go),
            "approved": case(0, 0, 1, 0, 1, []),
            "reload": [0, 1],
            "copied": [first, "cd /src/gadgets && hermes -p if-pm"],
            "idea": [0, 0, 1]})

    def check_idea_form(self):
        """Contract 12.5 and 12.9: the button, the Ideas tab when there is nothing, the form's two modes, fields and rules."""
        e = self.sc["ideaForm"]["empty"]
        self.assertEqual((e["ideasTitle"], e["button"], e["kind"], e["refresh"], e["form"]), (1, True, "Button", True, False),
                         "the list view of the Ideas tab: the button and Refresh, no form, no row")
        self.assertIn("No idea yet.", e["text"])
        self.assertEqual(e["ideasCall"], [["GET", "/ideas", None, 60000]], "the list, once, with no room state")
        failed = self.sc["ideaForm"]["listFails"]
        self.assertIn("Ideas: Not Found", failed["text"], "an error is text on the Ideas tab")
        self.assertTrue(failed["projects"], "the Projects tab stays")
        f = self.sc["ideaForm"]
        self.assertEqual(f["noCallOnOpen"], 0)
        self.assertEqual(f["order"], [True] * 6, "mode, client, name, slug, team, text")
        self.assertEqual(f["ids"], ["ifp-idea-mode-interview", "ifp-idea-mode-team", "ifp-idea-client", "ifp-idea-name", "ifp-idea-slug",
                                    "ifp-idea-role-pm", "ifp-idea-role-product", "ifp-idea-role-architect", "ifp-idea-role-architect2",
                                    "ifp-idea-role-challenger",
                                    "ifp-idea-role-ux", "ifp-idea-role-qa", "ifp-idea-text"],
                         "the fields come in the order of the contract, the choice of the start first")
        self.assertEqual(f["modes"], [["radio", "ifp-idea-mode", True], ["radio", "ifp-idea-mode", False]],
                         "two radio controls of one group; Interview me first is selected at first")
        v = f["interviewView"]
        self.assertTrue(all(v.values()), v)
        self.assertEqual(f["modesAfter"], [False, True])
        v = f["teamView"]
        self.assertTrue(all(v.values()), v)
        self.assertEqual(f["clientOptions"], ["", "acme", "empty", "zeta", "__new__"], "the choice of Add project")
        self.assertEqual(f["roles"], [["pm", True, True], ["product", True, False], ["architect", True, False], ["architect2", True, False],
                                      ["challenger", True, False], ["ux", False, False], ["qa", False, False]],
                         "PM fixed and checked; Product, Architect, Architect 2, Challenger checked; UX, QA not")
        for words in ("PM", "Product", "Architect", "Architect 2", "Challenger", "UX", "QA", "Leads the room", "Who the users are", "How it is built",
                      "A second view of the architecture, from another model: where it differs from the architect, and what both missed.",
                      "Argues against what the team is about to write down, your own answers included, so that nothing passes because nobody objected.",
                      "How people use it", "How each feature is checked", "Describe your idea", "0 / 8000 characters", "Start planning",
                      "Interview me first", "Start the team now"):
            self.assertIn(words, f["roleText"])
        self.assertIn("Choose a client.", f["interviewEmpty"], "the interview needs a client")
        self.assertNotIn("Describe the idea", f["interviewEmpty"], "and no text")
        self.assertEqual(f["textTag"], "textarea")
        self.assertIn("rough description is enough", f["placeholder"])
        self.assertIn("team asks its questions in the room", f["placeholder"])
        self.assertTrue(f["count0"])
        # the slug rule
        self.assertEqual(f["slugFollows"], "inventory-system-v2", "lower case, a run of other characters is one -, trimmed")
        self.assertEqual(f["slugLong"], "n-n-" + "x" * 37, "at most 41 characters")
        self.assertEqual(f["slugEmpty"], "")
        self.assertTrue(f["slugProblem"], "validated as typed")
        self.assertEqual(f["slugKept"], "Bad Slug", "an edited slug stops following the name")
        self.assertTrue(f["nameProblem"])
        self.assertEqual(f["invalidCalls"], 0, "nothing is sent while the form is invalid")
        for words in ("Choose a client.", "Describe the idea"):
            self.assertIn(words, f["invalidText"])
        self.assertTrue(f["tooLong"] and f["tooLongCount"], "the count runs against 8000")
        self.assertTrue(f["control"] and f["blank"])
        self.assertTrue(f["emojiOk"], "characters are counted as the script counts them, not as UTF-16 units")
        self.assertTrue(f["interviewBlankOk"], "with the interview a blank text is no problem")
        self.assertTrue(f["interviewTooLong"], "but the limit holds")

    def check_idea_submit(self):
        t = self.sc["ideaSubmit"]
        self.assertEqual(t["post"], [["POST", "/ideas", {"client": "acme", "slug": "inventory-system", "name": "Inventory system", "interview": False,
                                                         "kickoff": "A system for stock.\nTwo lines."}, 200000]],
                         "Start the team now: interview false, the default team is not sent; a timeout over the backend's 180 s")
        self.assertEqual(t["busy"], {"text": True, "button": True, "cancel": True, "fields": True, "modes": True})
        self.assertIn("is disabled", t["second"], "one request in flight")
        self.assertTrue(t["formClosed"])
        self.assertIn("The team has started on the idea Inventory system.", t["after"])
        self.assertIn("Open Bots in the sidebar and choose the room Acme Corp / Inventory system planning to answer its questions.", t["after"])
        self.assertEqual(t["reload"], ["/ideas"], "the list reloads after an add")
        self.assertEqual(t["noHostCalls"], {"navigated": False, "openedWorkspace": False}, "the page only says where the room is")
        self.assertTrue(t["row"] and t["stillList"], "after the team start the list stays")
        self.assertEqual(t["rowCalls"], ["/ideas/inventory"], "the new row asks for its state")
        self.assertTrue(t["noticeClosed"])
        i = self.sc["ideaInterviewSubmit"]
        self.assertEqual(i["noText"], [["POST", "/ideas", {"client": "acme", "slug": "big-idea", "name": "Big idea", "interview": True, "kickoff": None}, 200000]],
                         "the interview with no text: kickoff null")
        self.assertEqual(i["busy"], {"text": True, "button": True})
        self.assertTrue(i["error"] and i["stillForm"] and i["noView"], "a refusal is text; the form stays")
        self.assertEqual(i["withText"], [["POST", "/ideas", {"client": "acme", "slug": "big-idea", "name": "Big idea",
                                                            "members": ["if-pm", "if-product", "if-architect", "if-architect-2", "if-challenger", "if-ux"],
                                                            "interview": True, "kickoff": "Many words.\nTwo lines."}, 200000]])
        self.assertEqual(i["view"], {"heading": ["Big idea"], "back": True, "formClosed": True, "noNotice": True, "list": False},
                         "after a success with the interview the page shows that idea's view")
        self.assertEqual(i["reload"], [["GET", "/ideas"], ["GET", "/ideas/big-idea"]], "the list reloads; the view reads its state once")
        u = self.sc["ideaTeams"]
        pm = "boss"
        self.assertEqual(u["defaults"], [True, True, True, True, True, False, False])
        self.assertEqual(u["defaultTeam0"][0][2], {"client": "acme", "slug": "inv", "interview": False, "kickoff": "x"}, "the default team has five members and is not sent")
        self.assertTrue(u["limitText"], "all 7 roles checked: the text shows beside the roles")
        self.assertTrue(u["limitDisabled"], "and the submit control is disabled")
        self.assertIn("is disabled", u["limitRefused"])
        self.assertEqual(u["limitCalls"], 0, "nothing is sent")
        self.assertTrue(u["sixText"] and not u["sixDisabled"], "6 members: no text, the control is enabled")
        self.assertTrue(u["pmLocked"])
        self.assertEqual(u["all"], [["POST", "/ideas", {"client": "acme", "slug": "inv", "interview": False,
                                                       "members": [pm, "if-product", "if-architect", "if-architect-2", "if-ux", "if-qa"],
                                                       "kickoff": "x"}, 200000]], "the PM is the pmProfile setting")
        self.assertIn("the gateway does not serve the profile(s) if-ux", u["error"])
        self.assertTrue(u["stillOpen"] and u["noNotice"] and u["enabledAgain"])
        self.assertEqual(u["textKept"], "x", "a failed start keeps what was typed")
        self.assertEqual(u["defaultTeam"], [["POST", "/ideas", {"client": "acme", "slug": "inv", "interview": False, "kickoff": "x"}, 200000]])
        self.assertEqual(u["noProduct"][0][2]["members"], [pm, "if-architect", "if-architect-2", "if-challenger"])
        self.assertEqual(u["noArchitect2"][0][2]["members"], [pm, "if-product", "if-architect", "if-challenger"])
        self.assertEqual(u["noChallenger"][0][2]["members"], [pm, "if-product", "if-architect", "if-architect-2"],
                         "without the challenger the team is not the default one: the members are sent")
        self.assertTrue(u["newClientProblem"])
        self.assertEqual(u["newClient"][0][2]["client"], "fresh")
        self.assertEqual(u["clientsPosts"], 0, "the idea add makes the client")
        self.assertTrue(u["cancelled"])

    def check_idea_rows(self):
        """Contract 12.9: compact rows; with no `process` (an older backend) the wording of 12.5 stays."""
        t = self.sc["ideaRows"]
        self.assertEqual(t["calls"], [["GET", "/ideas/" + s, 130000] for s in ("one", "two", "three", "four", "five", "six")],
                         "one state read for each row, after the list")
        self.assertEqual((t["loading"], t["stillLoading"]), (6, 5), "a row says loading until its request ends")
        r = t["rows"]
        self.assertIn("Team: the team is working", r["one"], "working wins over a waiting or bounded room")
        self.assertIn("Team: waiting for your answer in the room", r["two"], "waiting wins over bounded")
        self.assertIn("Team: paused at the discussion limit: say Continue in the room", r["three"])
        self.assertIn("Team: no message yet: describe the idea in the room", r["four"])
        self.assertIn("Team: idle", r["five"])
        self.assertIn("The room could not be read", r["six"])
        self.assertIn("idea six: the planning room could not be read: gateway down", r["six"])
        self.assertIn("One system client acme", r["one"], "name and client")
        for slug, buttons in t["rowButtons"].items():
            self.assertEqual(buttons, ["Open", "Remove"], f"{slug}: one control and the quiet Remove")
        self.assertEqual(t["noList"], {"ol": 0, "remove": False, "form": False, "copy": False}, "no stepper, no form, no remove control in the list")
        self.assertEqual(t["refreshCount"], 1, "one Refresh in the list view")
        self.assertEqual(t["refresh"], [["GET", "/ideas"]] + [["GET", "/ideas/" + s] for s in ("one", "two", "three", "four", "five", "six")],
                         "the list's Refresh reads the list and each row's state, once")
        self.assertTrue(t["refreshBusy"])
        self.assertEqual(t["afterListRefresh"], 0, "a new list answer starts no more reads")
        self.assertTrue(t["afterRefresh"])
        self.assertIn("projects.py did not finish in 120 seconds", t["stateFails"], "a failed read is text beside its row")
        self.assertIn("One system", t["stateFails"])
        self.assertNotIn("loading", t["stateFails"])
        self.assertEqual(t["failedOpen"], ["Open", "Remove"], "the row can still be opened")

    def check_idea_challenger(self):
        """Contract 12.14.5: the control 'Add the challenger' in the quiet block of the idea view."""
        t = self.sc["ideaChallenger"]
        self.assertTrue(t["shown"] and t["members"], "a planning idea without the challenger")
        self.assertEqual(t["kind"], "button")
        self.assertEqual(t["noRequestOnOpen"], 0)
        self.assertEqual(t["request"], [["POST", "/ideas/inv/members", {"add": ["if-challenger"]}, 200000]])
        self.assertTrue(t["busy"] and t["noNoteYet"], "disabled while it runs")
        self.assertTrue(t["error"] and t["enabledAgain"] and t["stillShown"], "an error is text beside it; the control comes back")
        self.assertTrue(t["note"], "The challenger joined the room. It speaks from the next stage message on.")
        self.assertEqual(t["reload"], [["GET", "/ideas/inv"]], "a state reload")
        self.assertTrue(t["errorGone"])
        self.assertTrue(t["hiddenAfter"] and t["membersAfter"], "the reload shows the new member and hides the control")
        self.assertTrue(t["hiddenWith"], "hidden when the idea has the challenger")
        self.assertTrue(t["hiddenApproved"], "hidden when the status is not planning")

    def check_idea_restart_wake(self):
        """Contract 12.11.10: Restart the room, the two stage panels, the list row controls, Remove from the list."""
        t = self.sc["ideaRestartWake"]
        self.assertEqual(t["heading"][:3], ["All ideas", "Restart the room", "Remove idea"], "the heading row: after the name and the client")
        self.assertEqual(t["heading"][3:], ["Add the challenger", "Refresh", "Copy the path"],
                         "the quiet block: Add the challenger (the idea has none), Refresh and Copy the path")
        self.assertEqual(t["kinds"], ["button", "button"])
        self.assertIn("Disband the room Acme / Inventory planning and create a new room with the same members? "
                      "The room's messages are lost. The planning folder /data/acme/_planning/inv is kept. Afterwards: Start the team.", t["confirm"])
        self.assertEqual(t["confirmButtons"], [True, True])
        self.assertEqual((t["callsAfterClick"], t["afterCancel"], t["callsAfterCancel"]), (0, False, 0), "asks first")
        self.assertEqual(t["request"], [["POST", "/ideas/inv/restart", None, 200000]])
        self.assertTrue(t["busy"] and t["error"] and t["stillAsking"], "one request in flight; a failure is text and the question stays")
        self.assertTrue(t["note"], "the note after a success")
        self.assertTrue(t["closed"])
        self.assertEqual(t["reload"], [["GET", "/ideas/inv", None, 130000]], "a state reload")
        question = ("Disband the room Acme / Inventory planning and create a new room with the same members? "
                    "The room's messages are lost. The planning folder /data/acme/_planning/inv is kept. ")
        first = {"question": [question + "Afterwards: Start the team."],
                 "note": ["A new room is ready. Start the team when you are ready."]}
        self.assertEqual(t["amending"], {
            "withText": {"question": [question + "Afterwards the team gets your change again."],
                         "note": ["A new room is ready. The team has your change again."]},
            "withoutText": first, "none": first}, "a restart during an amendment (contract 12.52)")
        gone = "The planning room is gone (disbanded, or deleted in Bots). Restart the room to continue; the planning folder is intact."
        self.assertIn(gone, t["gone"]["text"])
        self.assertEqual(t["gone"]["buttons"], ["All ideas", "Restart the room", "Remove idea", "Restart the room", "Add the challenger", "Refresh", "Copy the path"],
                         "the stage panel's button; no other stage control")
        self.assertTrue(t["goneConfirm"] and t["goneCalls"] == 0, "the panel's button opens the confirm box")
        named = "The lead named @product, @architect but the room did not wake them: a handle followed by \":\" or \".\" is not a mention."
        self.assertIn(named, t["wake"]["text"])
        self.assertEqual(t["wake"]["buttons"], ["All ideas", "Restart the room", "Remove idea", "Wake the team", "Add the challenger", "Refresh", "Copy the path"])
        self.assertEqual(t["wakeRequest"], [["POST", "/ideas/inv/wake", None, 200000]])
        self.assertTrue(t["wakeBusy"] and t["wakeError"])
        self.assertTrue(t["wakeNote"], "Sent. The named members answer now.")
        self.assertEqual(t["wakeReload"], [["GET", "/ideas/inv", None, 130000]])
        self.assertEqual([t["rows"]["inv"][0], t["rows"]["two"][0], t["rows"]["three"][0]],
                         [["Wake the team", "Remove"], ["Restart the room", "Remove"], ["Open", "Remove"]])
        self.assertIn(gone, t["rows"]["two"][1])
        self.assertIn(named, t["rows"]["inv"][1])
        self.assertEqual(t["rowOpens"], {"view": True, "heading": ["Two system"], "posts": 0, "remove": False}, "the row control opens the view and acts on nothing")
        self.assertEqual(t["wakeRowOpens"], {"view": True, "posts": 0})
        self.assertEqual(t["removeFromList"], {"view": True, "confirm": True, "disband": [True], "calls": 0},
                         "Remove opens the view with the remove box open, the room check box checked")

    def check_idea_view(self):
        """Contract 12.9: the idea view (an older backend: no stepper): quiet block, plan, refresh, copy, back."""
        t = self.sc["ideaView"]
        v = t["views"]
        for slug in ("two", "six", "three"):
            self.assertEqual(v[slug]["read"], [["GET", "/ideas/" + slug, 130000]], "the view reads the state of its idea once")
            self.assertTrue(v[slug]["loading"] and v[slug]["noRow"])
            self.assertEqual(v[slug]["kinds"], ["button"] * 4)
            self.assertEqual(v[slug]["noStepper"], 0)
            plan = ["Read the plan"] if "Plan: spec" in v[slug]["text"] else []     # contract 12.12: only with a spec
            self.assertEqual(v[slug]["buttons"], ["All ideas", *plan, "Restart the room", "Remove idea", "Add the challenger", "Refresh", "Copy the path"])
        self.assertIn("Read the plan", v["two"]["buttons"])
        self.assertEqual(v["two"]["heading"], ["Two system"])
        self.assertIn("Team: waiting for your answer in the room", v["two"]["text"])
        self.assertIn("Plan: spec draft, 1 repository", v["two"]["text"])
        self.assertIn("Plan: spec approved, 3 repositories", v["three"]["text"])
        self.assertIn("Team: paused at the discussion limit: say Continue in the room", v["three"]["text"])
        self.assertIn("The room could not be read", v["six"]["text"])
        self.assertIn("idea six: the planning room could not be read: gateway down", v["six"]["text"])
        self.assertIn("Plan: no spec yet", v["six"]["text"])
        self.assertIn("Room in Bots: Acme Corp / Two system planning", v["two"]["text"])
        self.assertIn("Room in Bots: zeta / Three system planning", v["three"]["text"])
        self.assertIn("Members: @pm @product @architect", v["two"]["text"])
        self.assertIn("Members: @pm @ux @boss", v["six"]["text"], "the handle is the profile name without a leading if-")
        self.assertIn("Planning folder: /data/acme/_planning/two", v["two"]["text"])
        self.assertEqual(t["refresh"], [["GET", "/ideas/two", None, 130000]], "Refresh asks again for this idea only")
        self.assertTrue(t["refreshBusy"])
        self.assertEqual(t["clip"], ["/data/acme/_planning/two"])
        self.assertTrue(t["copied"])
        self.assertIn("projects.py did not finish in 120 seconds", t["stateFails"])
        self.assertIn("Two system", t["stateFails"])
        self.assertEqual(t["back"], {"row": True, "noView": True, "form": True}, "All ideas goes back to the list")

    def check_idea_remove(self):
        t = self.sc["ideaRemove"]
        self.assertIn("The planning folder /data/acme/_planning/one is kept.", t["confirm"])
        self.assertIn("also disband the room", t["confirm"])
        self.assertEqual((t["callsAfterClick"], t["disband"]), (0, [True]), "asks first; the room is disbanded by default (12.11.10)")
        self.assertFalse(t["afterCancel"])
        self.assertEqual(t["callsAfterCancel"], 0)
        self.assertEqual(t["disbandReset"], [True])
        self.assertEqual(t["plain"], [["DELETE", "/ideas/one", None, 130000]], "without disband: no query")
        self.assertTrue(t["busy"], "one request in flight")
        self.assertTrue(t["error"] and t["viewStays"] and t["stillAsking"], "a failure is text, the view stays, the question stays")
        self.assertEqual(t["withDisband"], [["DELETE", "/ideas/one?disband=true", None, 130000]])
        self.assertEqual(t["reload"], ["/ideas", "/ideas/two"], "the list reloads after a remove; the rows read their state")
        self.assertTrue(t["backToList"], "after a remove the list shows")
        self.assertEqual(t["removedAtOnce"], {"one": True, "two": True})
        self.assertEqual(t["after"], {"one": False, "two": True})

    def check_hand_off_machine(self, m):
        """Contract 12.35: the choice of the machine, and a plan whose repositories are all retired."""
        self.assertEqual(m["none"], {"asked": ["GET", "/machines"], "choice": False, "create": True})
        self.assertFalse(m["failed"]["choice"])
        self.assertIn("No machine list.", m["failed"]["text"])
        self.assertEqual([(o["value"], o["label"]) for o in m["options"]],
                         [("local", "This machine"), ("thebeast", "The Beast"), ("aibox", "AI box")])
        self.assertEqual(m["first"], "local")
        question = "Create 2 repositories on GitHub and register 2 projects?"
        self.assertIn(question + " The new projects go to The Beast. Confirm", m["confirm"])
        self.assertIn(question + " Confirm", m["local"])
        self.assertEqual(m["call"], [["POST", "/ideas/stock/hand-off",
                                      {"machine": "thebeast"}, 3100000]])
        self.assertEqual(m["localCall"], [["POST", "/ideas/stock/hand-off", {"noDiscord": True}, 1860000]])
        self.assertIn("Update the projects from this plan?", m["retired"])
        self.assertEqual(m["retiredCall"], [["POST", "/ideas/stock/hand-off", {}, 1860000]])

    def check_hand_off_waits(self, w):
        """Contract 12.50: the row, the choice and the question for a project that waits for its transfer."""
        update, goes = "Update the projects from this plan?", "The new projects go to"
        one = w["one"]
        self.assertEqual((one["cells"], one["choice"]), (["gets the new plan", "waits for The Beast"], "thebeast"))
        self.assertIn(update + " Confirm", one["local"])
        self.assertEqual((one["kept"], one["again"]), ("local", "thebeast"), "the operator can change it; a new preview sets it")
        self.assertIn(" Send 1 projects to The Beast? Confirm", one["confirm"])
        self.assertEqual(one["call"], [["POST", "/ideas/stock/hand-off",
                                        {"machine": "thebeast"}, 3100000]])
        self.assertEqual((w["new"]["cells"], w["new"]["choice"]), (["waits for The Beast", "will be made"], "thebeast"))
        self.assertIn("Create 1 repositories on GitHub and register 1 projects? The new projects go to The Beast. Confirm",
                      w["new"]["confirm"])
        self.assertEqual((w["none"]["cells"], w["none"]["choice"]), (["gets the new plan"] * 2, "local"))
        self.assertIn(update + " Confirm", w["none"]["confirm"])
        self.assertIn(update + " Confirm", w["other"]["confirm"])
        self.assertEqual((w["unsaved"]["cells"], w["unsaved"]["choice"]), (["waits for gone", "gets the new plan"], "local"))
        self.assertIn(update + " Confirm", w["unsaved"]["confirm"])
        self.assertEqual((w["two"]["cells"], w["two"]["choice"]), (["waits for The Beast", "waits for AI box"], "local"))
        for text in (one["local"], one["confirm"], *(w[case]["confirm"] for case in ("none", "other", "unsaved", "two"))):
            self.assertNotIn(goes, text)
        self.assertEqual(w["late"], {"before": ["gets the new plan", "waits for thebeast"],
                                     "cells": ["gets the new plan", "waits for The Beast"], "choice": "thebeast"})
        self.assertIn(update + " Confirm", w["asked"]["confirm"])
        self.assertEqual(w["asked"]["call"], [["POST", "/ideas/stock/hand-off", {}, 1860000]])

    def check_hand_off_readers(self, r):
        """Contract 12.54: the row of a repository without the main plan, and the question for the public ones."""
        alone, read = ", without the main plan", "Everyone can read the part of the plan in:"
        self.assertEqual(r["first"]["cells"], [
            "will be made", "will be made" + alone, "is there and empty" + alone, "is there and empty" + alone,
            "has a project already" + alone, "waits for The Beast" + alone, "is there and empty"])
        self.assertIn("Create 5 repositories on GitHub and register 5 projects? The new projects go to The Beast. "
                      f"{read} kit-1, kit-2. Confirm", r["first"]["confirm"])
        self.assertEqual(r["update"]["cells"], [
            "has a project already" + alone, "gets the new plan", "retired", "will be made" + alone])
        self.assertIn("Update the projects from this plan, and create 1 repositories on GitHub? "
                      f"{read} kit-3. Confirm", r["update"]["confirm"])
        self.assertEqual(r["closed"]["cells"], ["will be made" + alone, "will be made"])
        self.assertIn("Create 2 repositories on GitHub and register 2 projects? Confirm", r["closed"]["confirm"])
        self.assertEqual(r["refused"]["cells"], ["No answer."])
        for case in ("closed", "refused"):
            self.assertNotIn(read, r[case]["confirm"])

    def check_hand_off_warnings(self, t):
        """Contract 12.50: the warnings of a run that ended well stay until Close."""
        lines = ["tool-0: source: restart <b>now</b>", "tool-1: no channel"]
        first, both = [[True, lines]], [[True, [*lines, "tool-1: later"]]]
        self.assertEqual(t["none"], [[], [], False], "no warnings: no title")
        self.assertEqual(t["first"], [first, first])
        self.assertEqual(t["second"], [both, both], "through the new read and the status handed-off")
        self.assertTrue(t["status"])
        self.assertEqual(t["bold"], 0, "a warning is text")
        self.assertEqual(t["refreshed"], both)
        self.assertEqual(t["closed"], [[], False])
        self.assertEqual(t["left"], [], "the warnings go when the operator leaves the idea")

    def check_idea_process(self):
        """Contract 12.8 and 12.9: the six stages, the current one marked, the sentence for each case, the list row, the old backend."""
        hand = self.sc["handOff"]
        self.assertEqual(hand["preview"], [["POST", "/ideas/stock/hand-off", {"dryRun": True}, 620000]])
        self.assertEqual(hand["rows"], [[f"acme/tool-{i}", "acme (new)", "private", text] for i, text in enumerate(
            ["will be made", "is there and empty", "has a project already", "Wrong owner."])])
        self.assertIn("Change the plan first: 1 repositories cannot be made.", hand["blocked"])
        self.assertEqual(hand["create"], [])
        self.assertTrue(hand["initial"], "contract 12.168")
        self.assertIn("Create 2 repositories on GitHub and register 2 projects?", hand["confirm"][0])
        self.assertEqual(hand["confirm"][1], [])
        write = ["POST", "/ideas/stock/hand-off", {}, 1860000]
        self.assertIn("This can take minutes.", hand["running"][0])
        self.assertEqual(hand["running"][1:], [[write], True])
        read = ["GET", "/ideas/stock", None, 130000]
        done = " 1 of 2 repositories are done; run the same command again to continue"
        stopped, question = "The run stopped. Continue makes what is left.", "Create 2 repositories on GitHub"
        self.assertTrue(hand["reading"][1], "Continue waits for the new state of the idea")
        for text, reason in ((hand["reading"][0], "Push failed."), (hand["failure"], "Push failed."),
                             (hand["secondFailure"], "Quota reached."), (hand["stays"]["text"], "Push failed.")):
            self.assertIn(reason + done, text)
            self.assertIn(stopped + " Continue Cancel", text)
            self.assertLess(text.index(reason), text.index(stopped))
            self.assertNotIn(question, text)
            self.assertNotIn("Create the projects (", text)
        self.assertNotIn("Push failed.", hand["secondFailure"])
        self.assertIn("This can take minutes.", hand["again"])
        for text in (stopped, question, "Push failed."):
            self.assertNotIn(text, hand["again"])
        # Each run can make projects and channels, also one that failed, so the page reads both again (contract 12.99).
        after = [read, ["GET", "/projects?cards=true&open=true", None, 200000], ["GET", "/discord/channels", None, 130000]]
        self.assertEqual(hand["retry"], [*after, write, *after, write, *after])
        self.assertNotIn(stopped, hand["finishing"])
        for text in (stopped, "Push failed.", "Create the projects (", "Continue"):
            self.assertNotIn(text, hand["dropped"]["text"])
        self.assertEqual([hand["dropped"][k] for k in ("rows", "choice", "amend")], [0, False, "Keep this text."])
        preview = ["POST", "/ideas/stock/hand-off", {"dryRun": True}, 620000]
        self.assertIn("Plan not readable.", hand["previewFailed"]["text"])
        self.assertNotIn(stopped, hand["previewFailed"]["text"])
        self.assertEqual(hand["previewFailed"]["calls"], [preview])
        self.assertTrue(hand["newChoice"])
        self.assertIn("Create 1 repositories on GitHub and register 1 projects?", hand["newCount"])
        self.assertIn("has a project already", hand["newCount"])
        for text in ("Plan not readable.", "Team busy."):
            self.assertIn(text, hand["stays"]["text"])
        self.assertEqual(hand["stays"]["amend"], "Keep this text.")
        self.assertFalse(hand["stays"]["disabled"])
        # Contract 12.116: a write that failed can have worked, so the page reads the idea again for `Needs you`.
        read = ["GET", "/ideas/stock", None, 130000]
        self.assertEqual(hand["stays"]["calls"], [preview, ["POST", "/ideas/stock/amend", {"text": "Keep this text."}, 200000], read])
        self.assertTrue(hand["replaced"]["create"])
        for text in (stopped, "Push failed.", "Plan not readable."):
            self.assertNotIn(text, hand["replaced"]["text"])
        self.assertIn("The projects are made.", hand["lost"]["text"])
        self.assertEqual([hand["lost"]["amend"], hand["lost"]["more"]], ["Keep this text.", False])
        self.assertIn("The projects are made.", hand["done"][0])
        self.assertEqual(hand["done"][1:], [None, "Projects ✓ (done)"])
        self.assertEqual(hand["links"], [[True, ["widgets"]], ["widgets", "gadgets"],
                                         [True, ["gadgets"]], ["widgets", "gadgets"]])
        self.check_hand_off_machine(hand["machine"])
        self.check_hand_off_waits(hand["waits"])
        self.check_hand_off_readers(hand["readers"])
        self.check_hand_off_warnings(hand["warnings"])
        self.assertEqual(hand["handedOver"], [[
            "The run is done. Read this: Close widgets runs on The Beast. Its channel is #free. To start, write there: "
            "Go on with the plan. gadgets runs on this machine. It has no Discord channel. Tell its PM: Go on with the plan. "
            "tool-1: no channel"], []], "contract 12.168")
        # Contract 12.52: the warnings of the dry run, as text and above the table.
        self.assertEqual(hand["planWarnings"], [
            ['the plan has 2 open review comments; a hand-off does not use them; send them to the team with '
             '"Change the spec"', "a <b>second</b> one", "table"], ["table"], ["table"], 0])
        amend = ["POST", "/ideas/stock/amend", {"text": "  Keep the API.\n"}, 200000]
        self.assertEqual(len(hand["amend"]), 2)
        self.assertIn("has a project already", hand["partial"])
        self.assertIn("Create 2 repositories on GitHub and register 2 projects?", hand["partial"])
        self.assertIn("gets the new plan", hand["expanded"])
        self.assertIn("Update the projects from this plan, and create 1 repositories on GitHub?", hand["expanded"])
        for case in ("update", "existing"):
            self.assertIn("gets the new plan", hand[case])
            self.assertIn("Update the projects from this plan?", hand[case])
        self.assertEqual(hand["updateCall"], [["POST", "/ideas/stock/hand-off", {}, 1860000]])
        for case in hand["amend"]:
            self.assertEqual(case["disabled"], [True, False, False, True, False])
            self.assertEqual(case["failed"][0], amend[2]["text"])
            self.assertIn("Team busy.", case["failed"][1])
            self.assertIn("Change the spec", case["failed"][1])
            self.assertIn("The team revises the plan and asks you about what is open. Then you approve it again. "
                          "The projects keep working until you update them.", case["failed"][1])
            self.assertEqual(case["calls"], [amend, read, amend, read])
            self.assertEqual(case["after"], [True, False])
        t = self.sc["ideaProcess"]
        stages = ["Idea", "Clarifications", "Review", "Plan", "Projects", "Issue-flow launch"]
        sentences = {"wait": "The team is working.", "answer": "5 questions for you (3 must be answered before a plan).",
                     "answerNoBlock": "1 question for you (none must be answered before a plan).",
                     "plan": "No open question: the plan can be written.", "approve": "The plan is ready for your approval.",
                     "handoff": "The plan is approved. Create its projects.",
                     "publish": "The lead has not written the question queue yet. questions.json is not valid JSON.",
                     "stuck": "The plan is not ready: tell the lead in the room what is missing.",
                     "publishPlan": "The question queue cannot be read, so its questions are not shown. Ask the lead to correct it. "
                                    "questions.json is not valid JSON.",
                     "paused": "No open question: the plan can be written. The team stopped at its discussion limit.",
                     "interview": "One agent interviews you about the idea. Start the team when the brief is written."}
        current = {"wait": 2, "answer": 1, "answerNoBlock": 1, "plan": 2, "approve": 3, "handoff": 4, "publish": 0, "stuck": 3, "publishPlan": 3, "paused": 2, "interview": 0}
        chips = {"wait": "Review, round 2", "answer": "Clarifications, round 1", "answerNoBlock": "Clarifications, round 1", "plan": "Review, round 1",
                 "approve": "Plan", "handoff": "Projects", "publish": "Idea", "stuck": "Plan", "publishPlan": "Plan", "paused": "Review, round 3", "interview": "Idea"}
        opens = {"answer": "Answer 5 questions", "answerNoBlock": "Answer 1 question", "interview": "Open the interview"}
        for case, row in t["rows"].items():
            self.assertIn(sentences[case].replace(" questions.json is not valid JSON.", ""), row["row"], f"{case}: the sentence is in the list row (the queue problem is for the view)")
            self.assertEqual(row["rowChip"], [chips[case]], f"{case}: the stage name with the round")
            self.assertEqual(row["rowButtons"], [opens.get(case, "Open"), "Remove"], f"{case}: one control and the quiet Remove")
            self.assertEqual((row["listOl"], row["listQuestionCalls"]), (0, 0), f"{case}: no stepper and no question in the list")
            v = row["view"]
            self.assertEqual(v["steps"], stages, case)
            self.assertEqual(v["current"], [current[case]], f"{case}: exactly one stage is marked (aria-current)")
            self.assertIn(sentences[case], v["sentence"], case)
            self.assertEqual(v["questionCalls"], ["/ideas/s" + case.lower() + "/questions"] if case in ("answer", "answerNoBlock") else [],
                             "only an `answer` view loads the questions")
        self.assertEqual(t["rows"]["wait"]["view"]["flat"][1:3], ["Clarifications \u2713 (done) round 2", "Review round 2"], "the round is beside both stages; a stage before the current one is marked done")
        self.assertEqual(t["rows"]["publish"]["view"]["flat"][1:3], ["Clarifications", "Review"], "round 0: no number")
        self.assertEqual(t["rows"]["wait"]["view"]["buttons"], ["All ideas", "Restart the room", "Remove idea", "Add the challenger", "Refresh", "Copy the path"], "no stage control while the team works")
        o = t["older"]
        self.assertIn("Team: idle", o["listText"], "no `process`: the present wording")
        self.assertIn("Team: idle", o["text"])
        self.assertIn("Plan: no spec yet", o["text"])
        self.assertEqual((o["lists"], o["controls"]), (0, [False] * 5), "and no stepper, no stage control")
        self.assertEqual([c for c in o["calls"] if "questions" in c or "answers" in c], [])

    def check_tabs(self):
        """Contract 12.9: three tabs in a tablist, what shows on each, no request by a tab change, the kept view."""
        t = self.sc["tabs"]
        self.assertEqual(t["tablists"], 1)
        self.assertEqual(t["tabs"], [["Projects", False], ["Ideas", True], ["Clients", False]], "the operator chose Ideas")
        self.assertEqual(t["tabKinds"], ["button"] * 3, "plain buttons, not the SDK's Tabs")
        self.assertEqual(t["tabControls"], [["ifp-tab-" + k, "ifp-panel-" + k] for k in ("projects", "ideas", "clients")])
        self.assertEqual(t["panels"], [["ifp-panel-" + k, "ifp-tab-" + k, d] for k, d in (("ideas", "flex"), ("projects", "none"), ("clients", "none"))],
                         "the panels stay mounted; the ones not shown are hidden")
        none = {"plan": False, "addProject": False, "addClient": False, "tables": False, "settingsLine": False, "rows": 0}
        self.assertEqual(t["first"], {**none, "plan": True, "rows": 2})
        self.assertEqual(t["projects"], {**none, "addProject": True, "tables": True})
        self.assertEqual(t["clients"], {**none, "addClient": True, "settingsLine": True})
        self.assertEqual(t["ideasAgain"], t["first"])
        self.assertEqual(t["projectsTabs"], [["Projects", True], ["Ideas", False], ["Clients", False]])
        self.assertEqual(t["clientsTabs"], [["Projects", False], ["Ideas", False], ["Clients", True]])
        self.assertEqual(t["panelsProjects"], [["ifp-panel-ideas", "none"], ["ifp-panel-projects", "flex"], ["ifp-panel-clients", "none"]])
        self.assertEqual((t["toProjects"], t["toClients"], t["toProjectsAgain"]), (3, 0, 0),
                         "Projects reads the last move of its three projects, and nothing again within 30 seconds (contract 12.99)")
        self.assertEqual(t["toIdeas"], [["GET", "/ideas/one"], ["GET", "/ideas/two"]], "except the state reads of the Ideas tab, when it shows")
        self.assertEqual(t["readsWhileHidden"], 2, "Needs you asks for both ideas on Projects")
        self.assertEqual(t["readsAfterShown"], ["/ideas/one", "/ideas/two"])
        k = self.sc["ideaTabKept"]
        self.assertEqual(k["opened"], ["Two system"])
        self.assertEqual(k["backOnProjects"], ["Projects"], "the tab is kept when the page is left and shown again")
        self.assertEqual(k["readsOnProjects"], 2, "Needs you reads both ideas again on page open")
        self.assertEqual(k["viewKept"], {"heading": ["Two system"], "back": True, "tab": ["Ideas"]}, "and the open idea")
        self.assertTrue(k["whileLoading"], "the idea waits for the list")
        self.assertEqual(k["viewAfterRemount"], {"heading": ["Two system"], "tab": ["Ideas"]})
        self.assertEqual(k["fallback"], {"list": True, "noView": True, "rows": 1}, "an idea that no longer exists: the list")
        self.assertEqual(k["fallbackCleared"], {"list": True, "noView": True}, "and the view is forgotten")
        self.assertEqual(k["backKept"], {"list": True, "noView": True}, "All ideas is kept too")
        self.assertTrue(k["listFailed"]["list"] and k["listFailed"]["error"], "a list that cannot be read: the list view with the error")
        self.assertEqual(k["freshApp"], {"tab": ["Ideas"], "list": True}, "a new app page starts on Ideas")

    def check_interview(self):
        """Contract 12.9: the interview controls of stage `interview` and their two questions."""
        t = self.sc["ideaInterview"]
        prompt = t["copy"]["clip"][0]
        self.assertTrue(prompt.startswith("[Planning interview: Inv system]\n"), "the text is the one of the backend, unchanged")
        self.assertIn("One agent interviews you about the idea. Start the team when the brief is written.", t["text"])
        self.assertIn("The interview saves to idea.md as it goes. To continue it later, open its conversation under Sessions, or start a new one: it reads what is saved.", t["text"])
        self.assertEqual(t["buttons"], ["All ideas", "Restart the room", "Remove idea", "Open the interview in a new chat", "Copy the interview text", "Start the team", "Add the challenger", "Refresh", "Copy the path"])
        self.assertEqual(t["kinds"], ["button", "button", "Button"])
        self.assertEqual(t["stepper"], {"steps": ["Idea", "Clarifications", "Review", "Plan", "Projects", "Issue-flow launch"], "current": [0]}, "Idea is current")
        self.assertTrue(t["noQuestions"] and t["noPlanLine"])
        self.assertEqual(t["noQuestionCalls"], 0)
        self.assertEqual(t["chat"]["newChats"], ["if-interviewer"], "the profile of the backend answer, not a constant of the page")
        self.assertEqual(t["chat"]["drafts"], [["new", prompt]], "the text goes into the input of a new chat; it is not sent")
        self.assertTrue(t["chat"]["note"])
        self.assertEqual((t["chat"]["calls"], t["chat"]["clip"]), (0, []), "no request, nothing copied")
        self.assertEqual((t["copy"]["clip"], t["copy"]["note"], t["copy"]["calls"]), ([prompt], True, 0))
        self.assertTrue(t["chatFails"] and t["draftRefused"], "a chat that does not open or take the text is said")
        self.assertEqual(t["opened"], 0, "no conversation is opened by the page")
        self.assertEqual(t["noChat"], {"open": False, "copy": True, "clip": [prompt]}, "where the app cannot open a chat only the copy control")
        self.assertTrue(t["copyFails"])
        self.assertEqual(t["noFile"], {"disabled": True, "reason": True}, "no idea.md: Start the team is disabled, with the reason")
        self.assertEqual(t["noInterviewObject"]["buttons"], ["All ideas", "Restart the room", "Remove idea", "Start the team", "Add the challenger", "Refresh", "Copy the path"])
        self.assertTrue(t["noInterviewObject"]["disabled"] and t["noInterviewObject"]["text"])
        # with a brief: no question
        self.assertTrue(t["briefEnabled"] and t["noReason"])
        self.assertEqual(t["post"], [["POST", "/ideas/inv/start", None, 130000]], "no body")
        self.assertTrue(t["noAsk"] and t["busy"])
        self.assertIn("is disabled", t["second"], "one request in flight")
        self.assertTrue(t["error"] and t["enabled"] and t["noSent"], "the 409 is text beside the control")
        self.assertTrue(t["sent"])
        self.assertEqual(t["reload"], [["GET", "/ideas/inv", 130000]], "the state reloads, once")
        self.assertEqual(t["after"], {"sentence": True, "noStart": True, "kept": True})
        # without a brief: asks first
        self.assertEqual(t["asked"], {"calls": 0, "text": True, "noStartButton": True})
        self.assertEqual(t["cancelled"], {"calls": 0, "button": True, "noText": True})
        self.assertEqual(t["confirmed"], [["POST", "/ideas/inv/start", None, 130000]])
        self.assertTrue(t["busy"] and t["errorAfterConfirm"])
        self.assertTrue(t["lockedWhileReading"], "the stage controls are locked while the state is read")

    def check_idea_questions(self):
        t = self.sc["ideaQuestions"]
        self.assertEqual(t["request"], [["GET", "/ideas/inv/questions", None, 130000]])
        self.assertTrue(t["loadingText"])
        self.assertEqual(t["order"], ["Q12", "Q13", "Q14", "Q20"], "the order of the response")
        self.assertEqual(t["subjects"], ["Tenancy", "Billing"], "grouped by subject, in order of first appearance")
        self.assertIn("Tenancy Q12 Who is the first buyer? needed for the plan It decides whether tenants nest under an MSP.", t["text"])
        self.assertEqual((t["needed"], t["recommended"]), (2, 2), "marked on blocking and on recommended ones only")
        self.assertIn("a) An MSP with several customers Recommended One design covers both", t["text"])
        self.assertNotIn("A single business Recommended", t["text"])
        self.assertEqual([r[2] for r in t["radios"]], [False] * 6, "nothing is selected at first")
        self.assertTrue(all(not r[3] for r in t["radios"]))
        self.assertEqual({r[1] for r in t["radios"] if r[0].startswith("ifp-q-inv-Q12")}, {"ifp-q-inv-Q12"}, "one radio group for each question")
        self.assertEqual(len({r[0] for r in t["radios"]}), 6)
        by_for = dict(t["labels"])
        for rid, _, _, _ in t["radios"]:
            self.assertIn(rid, by_for, "every radio has a clickable label")
        self.assertEqual(by_for["ifp-q-inv-Q12-text"], "Your own answer or a comment")
        self.assertEqual(by_for["ifp-q-inv-note"], "Note to the team")
        self.assertEqual(t["legends"], [f"Options for Q{n}" for n in (12, 13, 14, 20)], "each group has a legend")
        self.assertEqual([x[0] for x in t["textareas"]], ["ifp-q-inv-Q12-text", "ifp-q-inv-Q13-text", "ifp-q-inv-Q14-text", "ifp-q-inv-Q20-text", "ifp-q-inv-note"])
        self.assertTrue(t["sendDisabled0"], "Send answers needs at least one answer")
        self.assertEqual(t["sendKind"], "Button")
        self.assertTrue(t["sendEnabled"] and t["count"])
        self.assertEqual(t["afterAll"], ["ifp-q-inv-Q12-a", "ifp-q-inv-Q20-a"],
                         "choose all recommended: fills Q12, keeps the answered Q20 (a, not its recommended b), nothing for Q13/Q14")
        self.assertTrue(t["chooseDisabledAfter"], "nothing left to choose")
        sent = {"answers": [{"id": "Q12", "option": "a", "text": None}, {"id": "Q13", "option": None, "text": "Yes, 14 days"},
                            {"id": "Q20", "option": "a", "text": None}], "note": "Please be quick."}
        self.assertEqual(t["body"], [["POST", "/ideas/inv/answers", sent, 130000]], "only the answered questions, text trimmed")
        self.assertEqual(t["busy"], {"send": True, "choose": True, "radios": True, "text": True})
        self.assertIn("is disable", t["second"], "a second click is refused: the control is disabled")
        f = t["fail"]
        self.assertTrue(f["text"] and f["enabled"] and f["noSent"], "the 409 is text beside the form")
        self.assertEqual((f["kept"], f["textKept"], f["noteKept"]), (["ifp-q-inv-Q12-a", "ifp-q-inv-Q20-a"], "  Yes, 14 days  ", "  Please be quick.  "),
                         "the form keeps its state when the request fails")
        self.assertEqual(t["body2"], [["POST", "/ideas/inv/answers", {"answers": sent["answers"][:2], "note": None}, 130000]],
                         "a cleared answer is not sent; a blank note is null")
        self.assertTrue(t["sent"])
        self.assertEqual(t["reload"], [["GET", "/ideas/inv", 130000]], "the row's state reloads")
        self.assertEqual(t["after"], {"form": False, "sentKept": True, "sentence": True})
        u = self.sc["ideaQuestions2"]
        self.assertEqual((u["long"], u["emoji"]), ({"text": True, "send": True}, {"text": False, "send": False}), "2000 characters as the script counts them")
        self.assertEqual(u["note"], {"text": True, "send": True})
        self.assertEqual(u["optionOnly"], [["POST", "/ideas/inv/answers", {"answers": [{"id": "Q14", "option": "b", "text": None}], "note": None}, 130000]])
        self.assertEqual(u["reloadAsk"], [["GET", "/ideas/inv/questions", None, 130000]])
        self.assertEqual(u["afterReload"]["radios"], ["ifp-q-inv-Q14-b"], "an answer to a question that is still open is kept")
        self.assertEqual(u["afterReload"]["ids"], ["ifp-q-inv-Q14-text", "ifp-q-inv-Q20-text", "ifp-q-inv-Q13-text", "ifp-q-inv-note"])
        v = self.sc["ideaQuestions3"]
        self.assertTrue(v["problem"] and v["noSend"], "a queue problem is text; nothing to send")
        self.assertTrue(v["fails"] and v["noSend2"] and v["reloadBtn"], "a failed read is text with a way to ask again")

    def check_idea_plan_approve_publish(self):
        p = self.sc["ideaPlan"]
        self.assertTrue(p["noAsk"])
        self.assertEqual(p["direct"], [["POST", "/ideas/inv/plan", {"force": False}, 130000]], "no open question: no question, never force")
        self.assertTrue(p["busy"] and p["error"] and p["enabled"], "disabled while it runs; the error is text; usable again")
        self.assertEqual(p["reload"], ["/ideas/inv"])
        self.assertTrue(p["sent"] and p["formAlso"], "with a plan possible and questions open, the form stays too")
        self.assertEqual(p["asked"], {"calls": 0, "text": True}, "other questions open: asks first, saying they become assumptions")
        self.assertEqual(p["cancelled"], {"calls": 0, "button": True})
        self.assertEqual(p["confirmed"], [["POST", "/ideas/inv/plan", {"force": False}, 130000]])
        self.assertTrue(p["errorAfterConfirm"])
        self.assertTrue(p["blockedHidden"] and p["blockedHiddenEvenIfCan"], "blocking questions open: no control")
        a = self.sc["ideaApprove"]
        self.assertIn("Spec page: /data/acme/_planning/inv/docs/specs/spec.html", a["text"])
        self.assertEqual(a["kinds"], ["Button", "button"])
        self.assertEqual(a["clip"], ["/data/acme/_planning/inv/docs/specs/spec.html"])
        self.assertEqual(a["asked"], {"calls": 0, "confirm": True}, "asks first")
        self.assertEqual(a["cancelled"], {"calls": 0, "button": True})
        self.assertEqual(a["post"], [["POST", "/ideas/inv/approve", {"commit": "a" * 40}, 130000]])
        self.assertTrue(a["busy"] and a["error"] and a["stillAsking"])
        self.assertEqual(a["reload"], ["/ideas/inv"])
        self.assertTrue(a["sent"])
        self.assertEqual(a["after"], {"sentence": True, "button": False})
        # contract 12.58: the page sends the commit that it showed first
        s = self.sc["ideaSeen"]
        ready = {"changed": False, "readIt": False, "asking": False, "disabled": False}
        changed = {"changed": True, "readIt": True, "asking": False, "disabled": True}
        post = lambda letter: [["POST", "/ideas/seen/approve", {"commit": letter * 40}, 130000]]
        self.assertEqual(s["first"], ready)
        self.assertEqual(s["firstPost"], post("a"))
        self.assertEqual(s["newCommit"], changed, "the open question closes")
        self.assertEqual(s["thirdCommit"], changed)
        self.assertEqual(s["back"], ready, "the commit that was shown again: the question stays closed")
        self.assertEqual(s["reopened"], changed, "the view is built again: the page still has the first commit")
        self.assertEqual(s["read"], {**ready, "calls": 0}, "only the control takes the new commit; it asks nothing")
        self.assertEqual(s["readPost"], post("b"))
        self.assertEqual(s["afterWork"], changed, "the team worked in the stage plan")
        self.assertEqual(s["forgotten"], ready, "the idea left the stage")
        self.assertEqual(s["forgottenPost"], post("c"))
        older = "This machine runs an older version. Run the installer again."
        none = "No commit holds the plan yet. Ask the lead to commit it."
        off = {"changed": False, "readIt": False, "asking": False, "disabled": True}
        for name, shown, absent in (("older", older, none), ("none", none, older)):
            self.assertEqual({k: s[name][k] for k in off}, off, name)
            self.assertIn(shown, s[name]["text"])
            self.assertNotIn(absent, s[name]["text"])
        q = self.sc["ideaPublish"]
        self.assertIn("questions.json does not exist yet.", q["text"])
        self.assertEqual(q["post"], [["POST", "/ideas/inv/questions/request", None, 130000]])
        self.assertTrue(q["busy"] and q["error"] and q["enabled"] and q["sent"])
        self.assertEqual(q["reload"], ["/ideas/inv"])
        c = self.sc["ideaContinue"]
        self.assertTrue(c["sentence"] and c["planAlso"], "paused: the sentence, and the stage's own control stays")
        self.assertEqual(c["post"], [["POST", "/ideas/inv/continue", None, 130000]], "no body")
        self.assertTrue(c["busy"] and c["error"] and c["enabled"] and c["sent"])
        self.assertEqual(c["reload"], ["/ideas/inv"])
        self.assertTrue(c["absent"], "not paused: no control, no sentence")

    def test_the_idea_rules_are_the_ones_of_the_contract(self):
        for words in ("Plan an idea with the team", "Start planning", "Describe your idea", "also disband the room", "is kept."):
            self.assertIn(words, self.js)
        self.assertIn("const KICKOFF_MAX = 8000", self.js)
        self.assertIn("const SLUG_MAX = 41", self.js)
        self.assertIn("'Webapp > Bots > '", self.js)
        self.assertNotRegex(self.js, r"host\.navigate|host\.openWorkspace", "the page only tells where the room is")
        self.assertNotRegex(self.js, r"\bsetInterval\b")

    def test_the_page_never_sends_a_message(self):
        # submit() sends; nothing of the page may name it, nor insertText/getDraft (not needed), nor the DOM of the composer
        self.assertNotRegex(self.js, r"composer\.(submit|insertText|getDraft|focus)\b")
        self.assertRegex(self.js, r"host\.openSession\(session\.id, \{ profile: session\.profile \}\)")
        self.assertRegex(self.js, r"host\.composer\.setDraft\(session\.id, text\)")

    def check_loading(self):
        steps = {s["label"]: s for s in self.sc["loading"]["steps"]}
        # One list of projects, with its counts, and no source waits for another one (contract 12.99).
        first = ["/projects?cards=true&open=true", "/machines", "/discord/channels", "/clients/full", "/settings", "/ideas", "/version"]
        self.assertEqual([c[1] for c in steps["mounted"]["calls"]], first)
        self.assertGreater(steps["mounted"]["calls"][0][2], 180_000, "longer than the backend's 180 s")
        self.assertIn("Projects: loading… Machines: loading… Channel names: loading… Refresh Add project", steps["mounted"]["text"])
        for step in steps.values():
            self.assertNotIn("Registry, boards and Discord channels of issue-flow. Cards by status come from each board.", step["text"])
            self.assertNotIn("up to a minute", step["text"])
        done = steps["counts"]["text"]
        self.assertEqual([c[1] for c in steps["counts"]["calls"]],
                         first + [f"/projects/{slug}/{what}" for slug in ("widgets", "gadgets", "zed") for what in ("transfer", "pm-session")])
        for word in ("widgets", "gadgets", "zed", "acme (2)", "zeta (1)"):
            self.assertIn(word, done)
        for word in ("github acme/widgets", "/src/widgets", "if-widgets", "123456789012345678"):
            self.assertNotIn(word, done)
            self.assertIn(word, self.sc["loading"]["details"])
        self.assertLess(done.index("acme (2)"), done.index("zeta (1)"), "grouped by client, sorted")
        self.assertIn("todo 2", done)
        self.assertIn("done 1", done)
        self.assertIn("no cards", done)
        self.assertIn("unavailable", done)
        self.assertIn("Machines: loading… Channel names: loading… Refresh Add project", done, "the other two still read")
        self.assertEqual([s["calls"] for s in self.sc["countsFail"]["steps"]], [["/projects?cards=true&open=true", "/projects?cards=false"]] * 2,
                         "the list without the counts is read only after the failure")
        fail = {s["label"]: s["text"] for s in self.sc["countsFail"]["steps"]}
        self.assertNotIn("unavailable", fail["before"])
        self.assertIn("unavailable", fail["after"])
        self.assertEqual(self.sc["countsFail"]["reasons"], ["Card counts could not be read: projects.py did not finish in 180 seconds"])
        self.assertIn("widgets", fail["after"], "the registry stays on screen")

    def check_errors(self):
        f = self.sc["failures"]
        self.assertEqual(f["http"]["reasons"], ["projects.py is not installed at /h/issue-flow/projects.py; run install.sh --dashboard-plugin"])
        self.assertIn("Plugin not found", f["notMounted"]["reasons"][0])
        self.assertIn("plugins enable issue-flow-projects", f["notMounted"]["text"])
        self.assertIn("Hermes API returned HTML", f["plain"]["reasons"][0])
        self.assertIn("No answer within 60 seconds", f["aborted"]["reasons"][0])
        self.assertEqual(f["string"]["reasons"], ["just a string"])
        self.assertIn("desktop bridge unavailable", f["syncThrow"]["reasons"][0])
        for name, value in f.items():
            self.assertNotIn("loading…", value["text"], name)
        partial = self.sc["partial"]["text"]
        self.assertIn("Clients: clients are broken", partial)
        self.assertEqual(self.sc["partial"]["reasons"], ["settings are broken"])
        self.assertIn("widgets", partial, "a failing part leaves the others")

    def check_actions(self):
        sc = self.sc
        remove = sc["remove"]
        self.assertIn("Confirm remove", remove["confirmShown"])
        self.assertIn("The clone and the board stay", remove["confirmShown"])
        self.assertEqual(remove["callsAfterRemoveClick"], 0, "nothing is sent before the confirm")
        self.assertFalse(remove["afterCancel"])
        self.assertEqual(remove["callsAfterCancel"], 0)
        self.assertEqual(remove["deleteCall"], [["DELETE", "/projects/widgets?archive_board=true", None, 620000]])
        self.assertTrue(remove["disabledWhileBusy"], "one request in flight: the control is disabled meanwhile")
        self.assertEqual(remove["reloadCalls"], ["/projects?cards=true&open=true", "/clients/full", "/settings", "/ideas", "/version"])
        self.assertIn("The route of the channel goes, too.", remove["confirmShown"])
        usage = sc["usage"]
        self.assertTrue(usage["loading"])
        self.assertEqual(usage["call"], [["GET", "/projects/widgets/usage", None, 620000]])
        self.assertIn("Usage of widgets (board if-widgets)", usage["report"])
        self.assertIn("3 runs, 9 requests, 100 input and 50 output tokens, estimated cost $0.50", usage["report"])
        self.assertIn("if-worker", usage["report"])
        self.assertFalse(usage["closed"])

    def check_write_warnings(self):
        """Contract 12.175: a removal and a change of a client show their warnings."""
        s = self.sc["writeWarnings"]
        self.assertEqual(s["two"], ["widgets was removed. Warning: the first one Warning: the second one"])
        self.assertTrue(s["above"])
        self.assertFalse(s["row"])
        self.assertEqual(s["again"], s["two"])      # the page was left and opened again
        self.assertEqual(s["closed"], [])
        self.assertEqual(s["none"], [])
        self.assertEqual(self.sc["removeRestart"],    # contract 12.180
                         {"gateway": ["widgets was removed. Restart the gateway of this machine."]})
        self.assertEqual((s["quiet"], s["after"]), ([], s["before"]))
        self.assertEqual(s["changed"], ["Client changed. Warning: the third one"])
        self.assertTrue(s["inRow"])
        self.assertEqual((s["editing"], s["cancelled"]), ([], []))

    def check_channel_warnings(self):
        """Contract 12.174: the note of the row has each warning, and a refused `Create channel` stays in the form."""
        s = self.sc["channelWarnings"]
        changed = "Channel changed."
        self.assertEqual(s["two"], [changed + " Warning: the first one Warning: the second one"])
        self.assertEqual(s["none"], [changed])
        # The line on the restart comes only from `gateway` in the answer (contract 12.180).
        self.assertEqual(s["gateway"], [changed + " Restart the gateway of this machine."])
        self.assertEqual(s["created"], [changed + " Warning: the third one"])
        self.assertEqual(s["refusal"], "projects.py: the channel gadgets says that it belongs to another project; "
                                       "choose another channel, or make one with another name")
        # No PATCH follows the refusal. The GET reads the channel names again, as after each `Create channel`.
        self.assertEqual(s["refusedCalls"], [["POST", "/discord/channels"], ["GET", "/discord/channels"]])

    def check_channel_editor(self):
        c = self.sc["channel"]
        self.assertEqual(c["lookup"], [["GET", "/discord/channels", None, 130000]])
        self.assertTrue(c["loadingText"])
        self.assertEqual([o["label"] for o in c["options"]], ["Choose a channel…", "#lobby", "#widgets (Acme) — taken by widgets",
                                                               "#free (Acme)"])
        self.assertEqual([o["disabled"] for o in c["options"]], [False, False, True, False], "a channel bound to another project is taken")
        self.assertTrue(c["useDisabledAtFirst"], "no control without an effect")
        self.assertEqual(c["patch"], [["PATCH", "/projects/gadgets", {"discordChannel": "600000000000000003"}, 620000]])
        self.assertIn("discord channel '1' is not valid", c["patchError"])
        self.assertEqual(c["create"], [["POST", "/discord/channels", {"name": "gadgets", "client": "acme"}, 130000]])
        self.assertEqual(c["thenPatch"], [["PATCH", "/projects/gadgets", {"discordChannel": "600000000000000004"}, 620000]])
        self.assertIn("Channel changed. Restart the gateway of this machine.", c["afterCreate"])    # contract 12.180
        self.assertEqual(c["unbind"], [["PATCH", "/projects/widgets", {"discordChannel": None}, 620000]])
        f = self.sc["channelFallback"]
        self.assertIn("Discord channels: the bot may not read this server's channels", f["error"])
        self.assertTrue(f["typedDisabled"])
        self.assertIn("17 to 20 digits", f["invalid"])
        self.assertEqual(f["callsAfterInvalid"], 0)
        self.assertEqual(f["patch"], [["PATCH", "/projects/gadgets", {"discordChannel": "987654321098765432"}, 620000]])

    def check_add_form(self):
        r = self.sc["addRepo"]
        self.assertTrue(r["formShown"])
        self.assertEqual(r["order"], [True] * 5, "client, project name, source, folder, Discord: in this order")
        self.assertEqual(r["ownersCall"], [["GET", "/github/owners", None, 130000]])
        self.assertTrue(r["sourceDefault"], "a new GitHub repository is the first choice")
        self.assertEqual([o["value"] for o in r["clientOptions"]], ["", "acme", "empty", "zeta", "__new__"])
        self.assertEqual([o["label"] for o in r["clientOptions"]][-1], "New client…")
        self.assertIn("Slug: lowercase letters, digits and -", r["slugProblem"], "validated as typed")
        self.assertEqual(r["owners"], ["acme-org", "second-org", "me"])
        self.assertEqual((r["owner"], r["repoName"], r["visibility"], r["folder"]), ("acme-org", "newone", "private", "~/src/acme/newone"))
        self.assertTrue(r["boardHint"])
        self.assertEqual((r["repoNameFollows"], r["folderFollows"]), ("newer", "~/src/acme/newer"), "defaults follow the slug")
        self.assertEqual((r["repoNameKept"], r["folderStillFollows"]), ("custom-name", "~/src/acme/newest"), "an edited name stays")
        self.assertEqual(r["folderKept"], "/mine/newest", "an edited folder stays")
        self.assertEqual(r["channelName"], "newone", "the channel name defaults to the slug")
        self.assertEqual(r["post"], [["POST", "/projects", {"client": "acme", "slug": "newone", "createRepo": "acme-org/custom-name",
                                                           "visibility": "public", "dest": "/src/acme/newone"}, 620000]])
        # Contract 12.168: the new channel is the first choice, and the page says who has the project.
        self.assertTrue(r["discordFirst"])
        self.assertEqual(r["handedOver"], ["newone runs on this machine. Its channel is #free. To start, write there: "
                                           "Plan this project. The PM answers after a restart of the gateway there."])
        body = {"client": "acme", "slug": "newone", "path": "/home/me/newone"}
        self.assertEqual(self.sc["addChannel"], {name: [["POST", "/projects", {**body, **more}, 620000]] for name, more in (
            ("none", {"noDiscord": True}), ("named", {"discordCreate": True, "discordName": "widget-talk"}))})
        self.assertTrue(r["busy"])
        self.assertIn("is disabled", r["noSecondRequest"], "one request in flight")
        self.assertIn("Project newone was added.", r["afterAdd"])
        self.assertIn("applies after the gateway is restarted (hermes -p default gateway restart)", r["afterAdd"])
        self.assertIn("a warning", r["afterAdd"])
        self.assertIn("Close", r["afterAdd"])
        self.assertEqual(r["reload"][:1], ["/projects?cards=true&open=true"])
        c = self.sc["addClone"]
        self.assertIn("Client: lowercase letters", c["clientProblem"])
        self.assertEqual(c["folder"], "~/src/fresh/cloned", "a new client has no data directory of its own: the setting is used")
        self.assertEqual(c["channelsCall"], "pending")
        self.assertEqual([o["label"] for o in c["channelOptions"]],
                         ["Choose a channel…", "#lobby", "#widgets (Acme) — taken by widgets", "#free (Acme)"])
        self.assertEqual([o["disabled"] for o in c["channelOptions"]], [False, False, True, False])
        self.assertTrue(c["problemShown"])
        self.assertEqual(c["callsAfterInvalid"], 0)
        self.assertEqual(c["first"][0][:3], ["POST", "/clients", {"slug": "fresh", "name": "Fresh Ltd"}])
        self.assertEqual(len(c["first"]), 1, "the project is sent after the client was made")
        self.assertEqual(c["then"], [["POST", "/projects", {"client": "fresh", "slug": "cloned", "clone": "git@example.org:fresh/cloned.git",
                                                           "dest": "~/src/fresh/cloned", "discordChannel": "600000000000000003"}, 620000]])
        self.assertIn("project 'cloned' already exists", c["error"])
        self.assertTrue(c["stillOpen"])
        self.assertTrue(c["enabledAgain"])
        self.assertEqual(c["ownerLookups"], 1, "one lookup, made when the form opened; none after the source changed")
        p = self.sc["addPath"]
        self.assertIn("GitHub owners: gh is not installed or not on PATH", p["ownersError"], "the error is beside that part")
        self.assertTrue(p["formUsable"])
        self.assertEqual(p["folder"], "/data/zeta/zeta/old", "the data directory of the client wins")
        self.assertIn("Discord channels: DISCORD_BOT_TOKEN is not set in this process", p["channelsError"])
        self.assertEqual(p["post"], [["POST", "/projects", {"client": "zeta", "slug": "old", "path": "/home/me/old",
                                                           "discordChannel": "987654321098765432"}, 620000]])
        bad = self.sc["addInvalid"]
        self.assertEqual(bad["calls"], 0)
        self.assertIn("Choose a client.", bad["text"])
        self.assertIn("Give the project a slug.", bad["text"])
        n = self.sc["noSettings"]
        self.assertEqual(n["folder"], "", "no data directory is guessed")
        self.assertTrue(n["error"])
        self.assertEqual(n["post"], [["POST", "/projects", {"client": "acme", "slug": "abc", "createRepo": "acme-org/abc",
                                                           "visibility": "private"}, 620000]])
        self.assertIn("No project yet. Use Add project", self.sc["empty"]["text"])
        self.assertIn("No client yet", self.sc["empty"]["clientsText"], "on the Clients tab")
        self.assertLessEqual(set(self.sc["addRepo"]["post"][0][2]), {"client", "slug", "path", "clone", "dest", "createRepo",
                                                                       "visibility", "description", "discordChannel",
                                                                       "discordCreate", "discordName", "board", "notifyTarget"})

    def check_next_step(self):
        s = self.sc["nextStep"]
        self.assertIn("Next step", s["all"])
        self.assertIn("Planning: this project has no .issue-flow.json and no spec yet.", s["all"])
        inherit = "Load the skill project-inherit and plan this project. Repository: /src/plan. Board: if-plan."
        planner = "Load the skill project-planner and plan this project. Repository: /src/plan. Board: if-plan."
        self.assertIn(inherit, s["all"])
        self.assertIn("Give it in the Discord channel of this project (channel id 123456789012345678).", s["all"])
        self.assertIn("Load the issue-flow-pm skill and run it on this repository. Board: if-pm.", s["all"])
        self.assertIn("No Discord channel is bound. Start a PM chat in the clone: cd /src/pm && hermes -p boss", s["all"])
        self.assertNotIn("Configured. Nothing to do here.", s["all"], "a configured project shows no panel")
        self.assertNotIn("Open cards", s["all"])
        self.assertEqual(s["all"].count("Next step"), 4, "plan, pm, gone and legacy have one; the configured one none")
        self.assertIn("The folder /src/gone is not a git repository any more.", s["all"])
        self.assertIn("The state of the clone is not available from this backend version.", s["all"])
        self.assertIn("loading…", s["loadingCounts"], "counts say loading until their request ended")
        self.assertEqual(s["clip1"], [inherit])
        self.assertIn(planner, s["afterEmpty"])
        self.assertEqual(s["clip2"], [inherit, planner])
        self.assertEqual(s["clip3"][-1], "cd /src/pm && hermes -p boss")
        self.assertTrue(s["copyNote"])
        self.assertEqual(s["chat"], {"newChats": ["boss"], "drafts": [["new", planner]]})
        self.assertTrue(s["chatNote"])
        n = self.sc["nextStepNoChannel"]
        self.assertIn("cd /src/acme/solo && hermes -p if-pm", n["text"])
        self.assertEqual(n["clip"], ["cd /src/acme/solo && hermes -p if-pm"])
        self.assertTrue(n["copyFailed"])
        self.assertTrue(n["chatFailed"])
        self.assertTrue(n["chatThrew"])
        fresh = self.sc["freshRepo"]["text"]
        self.assertIn("Project brand was added.", fresh)
        self.assertIn("Load the skill project-planner and plan this project. Repository: /src/brand. Board: if-brand.", fresh)
        self.assertIn("Wording of project-planner.", fresh, "a repository made by the form is known to be empty")
        f = self.sc["freshRepo"]
        self.assertEqual(f["promptCount"], 1, "the next step is shown once: in the row, not again in the banner")
        self.assertEqual(f["nextStepPanels"], 3, "widgets, gadgets and brand; zed is configured")
        self.assertNotIn("Next step", f["banner"])
        self.assertIn("Close", f["banner"])

    def check_settings_page(self):
        s = self.sc["settings"]
        self.assertEqual(s["call"], [["GET", "/settings", None, 60000]])
        self.assertTrue(s["loading"])
        self.assertEqual(s["values"], ["~/code", "if-pm", "if-", "acme-org", "internal", "800000000000000001",
                                      "900000000000000002", "900000000000000003"])
        self.assertFalse(s["free"])
        self.assertIn("Profile name: lowercase letters", s["problems"])
        self.assertIn("A Discord server id has 17 to 20 digits.", s["problems"])
        self.assertIn("A Discord channel id has 17 to 20 digits.", s["problems"])
        self.assertIn("A Discord user id has 17 to 20 digits.", s["problems"])
        self.assertTrue(s["saveDisabled"])
        self.assertEqual(s["put"], [["PUT", "/settings", {"dataDir": "~/code", "pmProfile": "boss", "boardPrefix": "pm-",
                                                          "github.owner": None, "github.visibility": "public",
                                                          "discord.guildId": None, "discord.freeResponse": True,
                                                          "ideas.notifyChannel": "900000000000000009",
                                                          "ideas.notifyUser": None}, 60000]])
        self.assertTrue(s["busy"])
        self.assertTrue(s["saved"])
        self.assertEqual(s["afterSave"], ["boss", "", "public"])
        self.assertIn("pmProfile 'x' is not valid", s["error"])
        f = self.sc["settingsFail"]
        self.assertIn("projects.py is not installed at /h/issue-flow/projects.py", f["text"])
        self.assertTrue(f["saveDisabled"])
        self.assertEqual([c[1] for c in f["retry"]], ["/settings", "/settings"])

    def check_clients(self):
        c = self.sc["clients"]
        for word in ("acme 2 projects", "empty 0 projects", "zeta 1 project", "In use: remove its projects first.",
                     "name: Acme Corp", "GitHub owner: acme-org", "data directory: /data/zeta",
                     "GitHub owner: settings", "data directory: settings: ~/src", "Discord category: made on first use"):
            self.assertIn(word, c["text"])
        self.assertIn("Discord category: Acme", c["text"], "the category is shown by its name when the lookup gave it")
        self.assertNotIn("700000000000000001", c["text"])
        self.assertFalse(c["inputsBefore"], "a row is read-only text until Edit")
        self.assertEqual(c["editButtons"], 3)
        self.assertEqual(c["saveButtonsBefore"], 0, "no Save on a row that is not being edited")
        self.assertEqual(c["removeButtons"], 1, "only a client without projects can be removed")
        self.assertTrue(c["inputsAfter"])
        self.assertEqual(c["saveButtonsEditing"], 1)
        self.assertTrue(c["saveDisabledAtFirst"], "no control without an effect")
        # Contract 12.101: the page reads the client first, and sends only the fields that the operator changed.
        self.assertEqual(c["patch"], [["GET", "/clients/full", None, 60000],
                                      ["PATCH", "/clients/acme", {"name": "Acme Inc", "githubOwner": None,
                                                                  "dataDir": "/data/acme"}, 60000]])
        self.assertTrue(c["busy"])
        self.assertIn("name is not valid", c["error"])
        self.assertTrue(c["stillEditing"])
        self.assertTrue(c["badCategory"])
        self.assertTrue(c["saveBlocked"])
        self.assertTrue(c["cancelClosesEmpty"])
        self.assertTrue(c["cancelClosesAcme"])
        self.assertIn("name: Acme Corp", c["afterCancel"], "Cancel drops the edit")
        self.assertTrue(c["confirmShown"])
        self.assertEqual(c["afterClick"], 0, "nothing is sent before the confirm")
        self.assertEqual(c["delete"], [["DELETE", "/clients/empty", None, 60000]])
        self.assertEqual(c["reload"], ["/clients/full"])
        self.assertTrue(c["addProblem"])
        self.assertEqual(c["post"], [["POST", "/clients", {"slug": "newco", "name": "New Co", "githubOwner": "newco-org",
                                                           "discordCategory": "700000000000000009"}, 60000]])

    def check_channel_names(self):
        n = self.sc["channelNames"]
        self.assertEqual(n["lookupsBeforeRegistry"], 1, "beside the registry (contract 12.99)")
        self.assertEqual(n["afterRegistry"], [["GET", "/projects?cards=true&open=true", None, 200000], ["GET", "/discord/channels", None, 130000],
                                              *(["GET", f"/projects/{slug}/{what}", None, ms] for slug in ("widgets", "gadgets")
                                                for what, ms in (("transfer", 200000), ("pm-session", 60000)))])
        self.assertTrue(n["idsWhileLoading"])
        self.assertTrue(n["listDone"], "the list does not wait for the names")
        self.assertEqual(n["titled"], [["#widgets", "600000000000000002"]], "#name, the id as title")
        self.assertEqual(n["unknown"], [["123456789012345678", "123456789012345678"]], "an id not in the answer stays as it is")
        self.assertIn("Give it in the Discord channel #widgets of this project (channel id 600000000000000002).", n["text"])
        self.assertIn("Give it in the Discord channel of this project (channel id 123456789012345678).", n["text"])
        self.assertEqual((n["lookups"], n["lookupsAfterRefresh"]), (1, 2), "Refresh reads the names again (contract 12.99)")
        self.assertTrue(n["stillNamed"])
        f = self.sc["channelNamesFail"]["text"]
        self.assertIn("600000000000000002", f)
        self.assertNotIn("#widgets", f)
        self.assertIn("No answer: Channel names. Retry", f)
        self.assertEqual(self.sc["channelNamesFail"]["reasons"], ["DISCORD_BOT_TOKEN is not set"])
        self.assertIn("no cards", f)

    def check_spec_control_and_view(self):
        c = self.sc["specControl"]
        self.assertEqual((c["withSpec"], c["configuredWithSpec"], c["withoutSpec"], c["noState"]), (1, 1, 0, 0),
                         "the Spec control is on a project row with state.spec only")
        self.assertEqual((c["count"], c["kind"]), (2, "button"), "a secondary action: a plain button")
        v = self.sc["specView"]
        self.assertEqual(v["showCall"], [["GET", "/projects/gadgets/spec", None, 130000]])
        self.assertTrue(v["loadingText"])
        self.assertTrue(v["controlDisabled"], "the control has no effect while the view is open")
        self.assertEqual(v["listenersAfterOpen"], [["message", True]], "one scoped listener, on the app window")
        self.assertEqual(v["pageCall"], [["GET", "/projects/gadgets/spec/page?path=spec.html", None, 130000]],
                         "the first page is the index")
        self.assertTrue(v["loadingPage"])
        self.assertTrue(v["listDisabledWhileLoading"], "one page request in flight")
        self.assertEqual(v["noFrameYet"], 0)
        self.assertEqual(v["frame"], {"src": "<p>index \u00e9 \u65e5\u672c page</p>", "title": "Spec page: Gadgets", "sandbox": "allow-scripts"},
                         "the frame holds the document as a data: URL of the same text (UTF-8)")
        self.assertEqual((v["frameProps"], v["problems"], v["warnings"]), (["ref", "src", "style", "title"], [], []))
        self.assertEqual(v["groups"], sorted(v["groups"]))
        self.assertNotIn(-1, v["groups"], "index, features, pages and mockups are listed in this order")
        self.assertIn("assets/x.js: left out (boom)", v["text"], "the warnings of the page are shown")
        self.assertEqual(v["kinds"], {"reload": "button", "close": "button", "list": "button", "copy": "button"})
        self.assertEqual([o[0] for o in v["optionsIndex"]], ["", "page-title", "overview"], "the headings of that page")
        self.assertEqual(v["optionsIndex"][0][1], "The whole page")
        self.assertTrue(v["commentsHere"], "the comments of the shown page, with their status")

    def check_spec_navigation(self):
        v = self.sc["specView"]
        self.assertEqual(v["navCall"], [["GET", "/projects/gadgets/spec/page?path=html%2Ffeature-a.html", None, 130000]])
        self.assertTrue(v["secondClickDisabled"])
        self.assertIn("<p>index", v["stillOld"], "the old page stays until the new one is there")
        self.assertEqual(v["alpha"]["frame"]["src"], "<p>alpha</p>")
        self.assertEqual(v["alpha"]["frame"]["title"], "Spec page: Alpha")
        self.assertEqual(v["alpha"]["options"], ["", "page-title", "a-purpose", "a-flows"])
        self.assertIn("Comments on Alpha", v["alpha"]["text"])
        self.assertIn("Done one", v["alpha"]["text"])
        self.assertNotIn("Old open comment", v["alpha"]["text"].split("Comments on Alpha")[1].split("Section")[0])
        self.assertTrue(v["guestStays"], "the window of the frame is read from ref.current when a message arrives")
        self.assertEqual(v["msgCall"], [["GET", "/projects/gadgets/spec/page?path=html%2Fpage-plan.html", None, 130000]],
                         "a message of the frame navigates")
        self.assertEqual(v["msgWhileLoading"], 1, "a second message while a page loads asks for nothing")
        self.assertEqual(v["plan"], "<p>plan</p>")
        self.assertEqual(set(v["rejected"].values()), {0}, v["rejected"])
        self.assertEqual(set(v["rejected"]), {"otherSource", "noSource", "appWindow", "loadedMessage", "otherType",
                                              "pathNotText", "noPath", "text", "nothing", "noData", "noEvent"})
        self.assertFalse(v["noteBefore"])
        self.assertEqual((v["unknownCalls"], v["mdCalls"]), (0, 0), "a path that is not in the list is never requested")
        self.assertTrue(v["unknownNote"])
        self.assertEqual(v["stillPlan"], "<p>plan</p>")
        self.assertEqual(v["mockup"]["frame"], "<p>mockup</p>")
        self.assertFalse(v["mockup"]["form"], "no comment form on a mockup")
        self.assertIn("A mockup has no comments of its own", v["mockup"]["text"])
        f = v["pageFail"]
        self.assertIn("no such file in docs/specs: html/feature-a.html", f["text"])
        self.assertEqual(f["frame"], "<p>mockup</p>", "a failed request leaves the frame as it was")
        self.assertTrue(f["chosen"])
        self.assertTrue(f["enabled"])
        self.assertEqual(v["reloadFirst"], [["GET", "/projects/gadgets/spec", None, 130000]])
        self.assertEqual(v["reloadAsksPm"], 1, "Reload also looks the PM conversation up again")
        self.assertTrue(v["reloadDisabled"])
        self.assertEqual(v["reloadThen"], [["GET", "/projects/gadgets/spec/page?path=mockups%2Fm.html", None, 130000]],
                         "Reload asks again for the page that is shown")
        self.assertFalse(v["stillOpen"])
        self.assertEqual(v["listenersAfterClose"], 0, "the listener goes with the view")
        self.assertEqual(v["afterClose"], 0)
        self.assertEqual(v["reopen"], [["GET", "/projects/gadgets/spec", None, 130000]])

    def check_spec_comments(self):
        c = self.sc["specComments"]
        self.assertTrue(c["addDisabledAtFirst"], "no control without an effect")
        self.assertEqual(c["kind"], "Button", "the one primary action of the panel")
        for key in ("problem", "problem2", "tooLong", "control"):
            self.assertTrue(c[key], key)
        self.assertTrue(c["problemDisabled"] and c["tooLongDisabled"] and c["blankDisabled"])
        self.assertEqual(c["post"], [["POST", "/projects/gadgets/spec/comments",
                                      {"page": "feature-a", "text": "Explain the flows.\nTwo lines.", "section": "a-flows"}, 130000]])
        self.assertEqual(c["busy"], {"add": True, "text": False, "section": True, "saving": True}, "one request in flight; the operator can go on typing (12.99)")
        self.assertIn("review-comments.md is not UTF-8 text; it is not rewritten", c["error"], "an error is text")
        self.assertEqual(c["textKept"], "  Explain the flows.\nTwo lines.  ", "a failed save keeps what was typed")
        self.assertTrue(c["enabledAgain"])
        self.assertEqual(c["again"], c["post"])
        self.assertIn("Explain the flows.", c["after"])
        self.assertIn("Ana", c["after"])
        self.assertIn("I left 2 review comments on the spec. Revise.", c["after"])
        self.assertEqual((c["textCleared"], c["sectionKept"], c["errorGone"]), ("", "a-flows", True))
        self.assertEqual(c["removeButtons"], 1, "only a comment this tool added can be removed")
        self.assertEqual(c["del"], [["DELETE", "/projects/gadgets/spec/comments/c-cccccccccc", None, 130000]])
        self.assertEqual(c["delBusy"], {"remove": True, "add": True})
        self.assertTrue(c["delError"] and c["stillThere"])
        self.assertTrue(c["removed"])
        self.assertTrue(c["handOffAfter"])
        self.assertEqual(c["wholePage"], [["POST", "/projects/gadgets/spec/comments", {"page": "feature-a", "text": "Whole page."}, 130000]])

    def check_spec_notices_and_hand_off(self):
        n = self.sc["specNotices"]
        self.assertIn("newer than the rendered site", n["stale"])
        self.assertIn("The PM re-renders it on the next round.", n["stale"])
        m = n["missing"]
        self.assertIn("The rendered site (spec.html) is missing", m["text"])
        self.assertIn("The PM renders it on the next round", m["text"])
        self.assertEqual((m["pageCalls"], m["frame"]), (0, 0), "nothing is requested for a site that is not there")
        c = n["missingChoose"]
        self.assertIn("Alpha has not been rendered yet.", c["text"])
        self.assertEqual((c["pageCalls"], c["form"]), (0, True), "comments still work")
        self.assertEqual(c["options"], ["", "page-title", "a-purpose", "a-flows"])
        self.assertIn("This project has no docs/specs/spec.md yet.", n["none"]["text"])
        self.assertEqual((n["none"]["frame"], n["none"]["calls"]), (0, 1))
        self.assertIn("I have no comments. The spec is approved.", n["approved"])
        self.assertNotIn("review comments on the spec", n["approved"])
        self.assertIn("features/x.md skipped: boom", n["approved"], "the warnings of the package are shown")
        self.assertIn("I left 3 review comments on the spec. Revise.", n["three"])
        self.assertEqual(n["approvedClip"], ["I have no comments. The spec is approved."])
        self.assertTrue(n["copied"])
        self.assertEqual(n["threeClip"], ["I left 3 review comments on the spec. Revise."])
        self.assertTrue(n["copyFailed"])
        self.assertIn("review-comments.md is not UTF-8 text; it is not rewritten", n["commentsError"])
        self.assertNotIn("The spec is approved.", n["commentsError"], "no hand-off text when the comments cannot be read")
        self.assertTrue(n["whereChannel"])
        self.assertTrue(n["whereChat"])
        f = self.sc["specFailure"]
        self.assertTrue(f["reloadDisabledWhileLoading"])
        self.assertIn("no project with slug 'gadgets'", f["error"])
        self.assertTrue(f["reloadEnabled"])
        self.assertEqual(f["reload"], [["GET", "/projects/gadgets/spec", None, 130000]])
        self.assertTrue(f["disabled"])
        self.assertIn("larger than 8 MiB", f["pageError"])
        self.assertEqual((f["noFrame"], f["listStillThere"]), (0, True))
        self.assertEqual(len(f["afterError"]), 2, "the list asks again after an error")
        big = self.sc["specBig"]
        self.assertGreater(big["bytes"], 3_900_000)
        self.assertTrue(big["same"], "a document of several megabytes survives the data: URL byte for byte (node only)")

    def check_frame_stub(self):
        s = self.sc["frameStub"]
        self.assertEqual((s["sandbox"], s["default"]), ("allow-forms", "allow-scripts"))
        self.assertEqual(s["fixed"], ["lazy", "no-referrer"])
        self.assertTrue(s["ref"])
        self.assertEqual(s["refused"], [None] * 6)
        self.assertEqual(len(s["unknown"]), 3)
        self.assertEqual(s["untitled"], ["title is required"])

    def check_buttons(self):
        b = self.sc["buttonKinds"]
        k = b["kinds"]
        for label in ("Add project", "Save client", "Add client"):
            self.assertEqual(k[label], "Button", label)
        for label in ("Refresh", "Edit channel", "Usage", "Copy the text", "Repository is empty", "Edit", "formCancel", "clientCancel"):
            self.assertEqual(k[label], "button", label)
        self.assertEqual(k["Remove"], "button")
        self.assertEqual(b["settings"], {"save": "Button", "reload": "button"})
        self.assertTrue(b["reloadDisabledWhileBusy"], "disabled behaviour is kept")
        self.assertLess(b["reloadDisabledStyle"], 1)
        plain, danger = b["styles"]["edit"], b["styles"]["remove"]
        self.assertEqual(plain["background"], "transparent")
        self.assertEqual(plain["color"], "inherit")
        self.assertEqual(plain["border"], "1px solid var(--ui-stroke-secondary)")
        for style in (danger, b["styles"]["confirm"]):
            self.assertEqual(style["background"], "transparent")
            self.assertEqual(style["color"], "var(--ui-accent)")
            self.assertEqual(style["border"], "1px solid var(--ui-accent)")

    def check_add_layout(self):
        s = self.sc["addLayout"]
        self.assertEqual([g[0] for g in s["groups"]], ["Project", "Code", "Discord"])
        self.assertEqual(s["groups"][0][1], ["ifp-client", "ifp-new-client", "ifp-new-name", "ifp-slug"])
        self.assertEqual(s["groups"][1][1], ["ifp-source-repo", "ifp-folder", "ifp-owner"])
        self.assertEqual(s["groups"][2][1], ["ifp-discord-none"])
        self.assertEqual(s["groupShrink"] + [s["formShrink"]], [0, 0, 0, 0], "boxes keep their height: no cut-off labels")
        self.assertGreaterEqual(s["fieldCount"], 7)
        self.assertEqual(s["fieldAligns"], ["flex-start"], "label above control, top-aligned")
        self.assertEqual(s["rowAligns"], ["flex-start"], "no row stretches a field to its tallest neighbour")
        self.assertEqual(s["firstRow"], {"ids": ["ifp-client", "ifp-new-client", "ifp-new-name", "ifp-slug"], "alignItems": "flex-start"})
        self.assertNotIn("1 1", "".join(s["fieldGrows"]), "no field grows to fill the row")
        self.assertEqual(s["hintUnderField"], [3, "Board: if-<slug>."], "the hint stays under its field")
        self.assertIn("Where does the code come from?", s["text"])

if __name__ == "__main__":
    unittest.main()
