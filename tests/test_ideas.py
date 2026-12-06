"""Tests for `projects.py idea ...` (contract sections 12.1, 12.3 and 12.7).

Every run uses a temporary Hermes home, a temporary HOME, the fake `hermes` of tests/fixtures/projects/
(its `gateway tickets --serve` gives the ticket), the fake gateway of tests/test_room_client.py with a room
table in memory (RoomTable below) and real temporary git repositories. Nothing touches the real ~/.hermes,
the real gateway on port 9121, the network beyond 127.0.0.1, GitHub or Discord.
"""

import datetime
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
SCRIPT = ROOT / "scripts" / "projects.py"
FIX = ROOT / "tests" / "fixtures" / "projects"


def load(name, path):
    spec = importlib.util.spec_from_file_location(name, path)
    module = importlib.util.module_from_spec(spec)
    keep, sys.dont_write_bytecode = sys.dont_write_bytecode, True   # no __pycache__ next to the source
    try:
        spec.loader.exec_module(module)
    finally:
        sys.dont_write_bytecode = keep
    return module


gateway_tests = load("room_client_tests_for_ideas", ROOT / "tests" / "test_room_client.py")
FakeGateway, GatewayError, TICKET = gateway_tests.FakeGateway, gateway_tests.GatewayError, gateway_tests.TICKET
projects_tests = load("projects_tests_for_ideas", ROOT / "tests" / "test_projects.py")   # only FakeDiscord and TOKEN are used
FakeDiscord, TOKEN = projects_tests.FakeDiscord, projects_tests.TOKEN
NOTIFY_CHANNEL, NOTIFY_USER = "123456789012345678", "223456789012345678"
BASE_TIME = 1796498168.0


def iso(seq):
    return datetime.datetime.fromtimestamp(BASE_TIME + seq, datetime.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


class RoomTable:
    """The rooms of the fake gateway, in memory. `create` is idempotent; `context` and `send` append events
    (an event_id seen before returns the existing event with idempotent true); `state` and `log` read them.
    fail[method] = n: the next n calls answer an error and do nothing. lost[method] = n: the next n calls do
    their work and then answer an error (a reply that never arrived). after[method]: called after the work."""

    def __init__(self, gateway, seatable=("if-pm", "if-product", "if-architect", "if-ux", "if-qa", "if-custom", "plain")):
        self.rooms = {}
        self.seatable = list(seatable)
        self.page = 100
        self.fail, self.lost, self.after = {}, {}, {}
        self.status = {"running": True, "working": False, "blocked": False, "counts": {}, "pending_actions": [],
                       "member_activity": [], "last_error": None, "max_rounds": 3}
        for method in ("capabilities", "create", "context", "send", "state", "log", "disband", "list"):
            gateway.table[f"groups.{method}"] = self.wrap(f"groups.{method}", getattr(self, method))

    def wrap(self, name, function):
        def handler(params):
            if self.fail.get(name, 0) > 0:
                self.fail[name] -= 1
                raise GatewayError(5000, "injected failure")
            result = function(params)
            if name in self.after:
                self.after[name]()
            if self.lost.get(name, 0) > 0:
                self.lost[name] -= 1
                raise GatewayError(5001, "reply lost")
            return result
        return handler

    def room(self, params):
        found = self.rooms.get(params.get("room_id"))
        if found is None:
            raise GatewayError(4001, "permission_denied", "permission_denied")   # as the real gateway (run live)
        return found

    def append(self, room, event_id, kind, actor, payload):
        for event in room["events"]:
            if event["event_id"] == event_id:
                return dict(event, idempotent=True)
        seq = len(room["events"]) + 1
        event = {"room_id": room["room"]["room_id"], "seq": seq, "event_id": event_id, "kind": kind, "actor": actor,
                 "payload": payload, "created_at": BASE_TIME + seq, "idempotent": False}
        room["events"].append(event)
        return dict(event)

    # -- the methods --
    def list(self, params):
        return {"rooms": [dict(found["room"]) for found in self.rooms.values()]}

    def capabilities(self, params):
        return {"driver": True, "seatable_profiles": self.seatable, "methods": []}

    def create(self, params):
        found = self.rooms.get(params["room_id"])
        if found:
            return {"room": dict(found["room"], idempotent=True)}
        room = {"room_id": params["room_id"], "name": params["name"], "members": params["members"],
                "idempotent": False, "revision": 1}
        self.rooms[params["room_id"]] = {"room": room, "context": {}, "events": []}
        return {"room": dict(room)}

    def context(self, params):
        room = self.room(params)
        before = len(room["events"])
        event = self.append(room, params["event_id"], "room.context_set", {"id": "room-control", "kind": "system"},
                            {key: params[key] for key in ("purpose", "notes", "routing", "lead_member_id")})
        if len(room["events"]) > before:
            room["context"] = dict(event["payload"])
        return {"context": room["context"], "event": event}

    def send(self, params):
        room = self.room(params)
        payload = params["payload"]
        assert sorted(payload) == ["text", "thread_id"], payload
        event = self.append(room, params["event_id"], "message.user", {"id": "desktop", "kind": "user"},
                            dict(payload))
        return {"event": event, "accepted": True, "driver_started": True}

    def state(self, params):
        room = self.room(params)
        return {"room": room["room"], "context": room["context"], "driver_status": dict(self.status)}

    def log(self, params):
        room = self.room(params)
        later = [e for e in room["events"] if e["seq"] > params["since_seq"]]
        page = later[:self.page]
        return {"events": page, "cursor": page[-1]["seq"] if page else params["since_seq"],
                "latest_seq": len(room["events"]), "has_more": len(later) > len(page)}

    def disband(self, params):
        self.room(params)
        del self.rooms[params["room_id"]]
        return {"tombstone": {"room_id": params["room_id"]}}

    # -- helpers for the tests --
    def member_says(self, room_id, member, text, thread="main"):
        room = self.rooms[room_id]
        self.append(room, f"dmessage:{len(room['events'])}", "message.member",
                    {"id": member, "kind": "member", "profile": member},
                    {"text": text, "member_id": member, "round_index": 0, "thread_id": thread})

    def user_says(self, room_id, text):
        room = self.rooms[room_id]
        self.append(room, f"user:{len(room['events'])}", "message.user", {"id": "desktop", "kind": "user"},
                    {"text": text, "thread_id": "main"})

    def activity(self, room_id, status, reason):
        room = self.rooms[room_id]
        self.append(room, f"dactivity:{len(room['events'])}", "room.activity", {"id": "driver", "kind": "system"},
                    {"status": status, "reason_code": reason})

    def kinds(self, room_id):
        return [e["kind"] for e in self.rooms[room_id]["events"]]


class Base(unittest.TestCase):
    def setUp(self):
        (FIX / "hermes").chmod(0o755)
        self.tmp = Path(tempfile.mkdtemp(prefix="ideas-test-")).resolve()
        self.addCleanup(shutil.rmtree, self.tmp)
        self.home = self.tmp / "hermes-home"
        for profile in ("if-pm", "if-product", "if-architect", "if-ux", "if-qa", "if-custom", "plain"):
            (self.home / "profiles" / profile).mkdir(parents=True)
        self.data = self.tmp / "data"
        (self.home / "issue-flow").mkdir()
        (self.home / "issue-flow" / "settings.json").write_text(json.dumps({"dataDir": str(self.data)}))
        self.user = self.tmp / "user"
        self.user.mkdir()
        (self.tmp / "gitconfig").write_text("[user]\n\tname = T\n\temail = t@example.com\n[init]\n\tdefaultBranch = main\n")
        self.gateway = FakeGateway()
        self.addCleanup(self.gateway.stop)
        self.rooms = RoomTable(self.gateway)
        self.log = self.tmp / "hermes.log"
        self.env = dict(os.environ, HOME=str(self.user), GIT_CONFIG_GLOBAL=str(self.tmp / "gitconfig"),
                        GIT_CONFIG_NOSYSTEM="1", ISSUE_FLOW_HERMES_BIN=str(FIX / "hermes"),
                        FAKE_HERMES_STATE=str(self.tmp / "hermes-state.json"), FAKE_HERMES_LOG=str(self.log),
                        FAKE_GATEWAY_ORIGIN=self.gateway.origin, FAKE_GATEWAY_TICKET=TICKET)
        for key in ("HERMES_HOME", "ISSUE_FLOW_GIT_BIN", "FAKE_TICKET_MODE", "ISSUE_FLOW_GH_BIN"):
            self.env.pop(key, None)
        self.registry = self.home / "issue-flow" / "projects.json"

    # -- helpers --
    def git(self, *args, cwd):
        return subprocess.run(["git", *args], cwd=str(cwd), env=self.env, check=True, capture_output=True,
                              text=True).stdout

    def cli(self, *args, env=None):
        e = dict(self.env)
        e.update(env or {})
        return subprocess.run([sys.executable, str(SCRIPT), "--hermes-home", str(self.home), *args],
                              capture_output=True, text=True, env=e, cwd=str(self.tmp), stdin=subprocess.DEVNULL)

    def ok(self, *args, **kw):
        r = self.cli(*args, **kw)
        self.assertEqual(r.returncode, 0, r.stderr + r.stdout)
        self.assertEqual(r.stderr, "")
        self.assertEqual(len(r.stdout.splitlines()), 1, r.stdout)
        self.assertNotIn(TICKET, r.stdout)
        return json.loads(r.stdout)

    def fails(self, *args, text=None, **kw):
        r = self.cli(*args, **kw)
        self.assertNotEqual(r.returncode, 0, r.stdout)
        self.assertEqual(r.stdout, "")
        self.assertEqual(len(r.stderr.splitlines()), 1, r.stderr)
        self.assertTrue(r.stderr.startswith("projects.py: "), r.stderr)
        self.assertNotIn(TICKET, r.stderr)
        for part in ([text] if isinstance(text, str) else text or []):
            self.assertIn(part, r.stderr)
        return r.stderr

    def read_registry(self):
        return json.loads(self.registry.read_text())

    def methods(self):
        return [r["method"] for r in self.gateway.requests]

    def add(self, slug="inventory", client="acme", *extra):
        return self.ok("idea", "add", "--client", client, "--slug", slug, *extra)

    def folder(self, slug="inventory", client="acme"):
        return self.data / client / "_planning" / slug

    def room_id(self, slug="inventory", client="acme"):
        return f"ifp-idea-{client}-{slug}"


class AddTests(Base):
    def test_full_add(self):
        out = self.add("inventory", "acme", "--name", "Inventory system", "--kickoff", "We need stock tracking.")
        entry = out["idea"]
        folder = self.folder()
        self.assertEqual(out["created"], {"folder": True, "room": True, "kickoff": True})
        self.assertEqual(out["open"], "Webapp > Bots > acme / Inventory system planning")
        self.assertEqual({k: v for k, v in entry.items() if k != "createdAt"},
                         {"slug": "inventory", "client": "acme", "name": "Inventory system", "path": str(folder),
                          "room": "ifp-idea-acme-inventory", "roomName": "acme / Inventory system planning",
                          "members": ["if-pm", "if-product", "if-architect"],
                          "status": "planning", "projects": []})
        self.assertRegex(entry["createdAt"], r"^\d{4}-\d\d-\d\dT\d\d:\d\d:\d\dZ$")
        self.assertEqual(self.read_registry()["ideas"], [entry])
        self.assertEqual([c["slug"] for c in self.read_registry()["clients"]], ["acme"])
        # the folder
        self.assertEqual((folder / "idea.md").read_text(),
                         "# Inventory system\n\nClient: acme\n\n## The operator's words\n\n")
        self.assertEqual(self.git("log", "--format=%s", cwd=folder).split(), ["idea:", "start"])
        self.assertEqual(self.git("branch", "--show-current", cwd=folder).strip(), "main")
        self.assertEqual(self.git("status", "--porcelain", cwd=folder), "")
        # the gateway calls, in order
        self.assertEqual(self.methods(), ["groups.capabilities", "groups.create", "groups.state",
                                          "groups.context", "groups.send"])
        create = self.gateway.requests[1]["params"]
        self.assertEqual(create["room_id"], "ifp-idea-acme-inventory")
        self.assertEqual(create["name"], "acme / Inventory system planning")
        self.assertEqual(create["members"], [
            {"member_id": "if-pm", "profile": "if-pm", "handle": "pm", "display_name": "PM"},
            {"member_id": "if-product", "profile": "if-product", "handle": "product", "display_name": "Product"},
            {"member_id": "if-architect", "profile": "if-architect", "handle": "architect",
             "display_name": "Architect"}])
        context = self.gateway.requests[3]["params"]
        self.assertEqual(context["routing"], "lead")
        self.assertEqual(context["lead_member_id"], "if-pm")
        self.assertEqual(context["purpose"], 'Turn the idea "Inventory system" of client acme into an approved plan: '
                                             'a spec package and a repository layout.')
        self.assertTrue(context["notes"].startswith(
            f"Idea: Inventory system (client acme). Planning folder: {folder}\nEvery turn: run `cd {folder}` first."))
        self.assertIn("only @pm writes files", context["notes"])
        self.assertIn("End a finding or a question for the lead with @pm.", context["notes"])
        self.assertLessEqual(len(context["notes"].encode()), 4096)
        self.assertLessEqual(len(context["purpose"]), 500)
        self.assertRegex(context["event_id"], r"^ifp-[0-9a-f]{32}$")
        send = self.gateway.requests[4]["params"]
        self.assertEqual(send["payload"], {"thread_id": "main", "text": "We need stock tracking."})
        self.assertRegex(send["event_id"], r"^ifp-[0-9a-f]{32}$")
        self.assertEqual(self.rooms.kinds(entry["room"]), ["room.context_set", "message.user"])

    def test_defaults_without_kickoff_and_name(self):
        out = self.add("inventory", "acme")
        self.assertEqual(out["idea"]["name"], "inventory")
        self.assertEqual(out["created"], {"folder": True, "room": True, "kickoff": False})
        self.assertNotIn("groups.send", self.methods())
        self.assertEqual(self.gateway.requests[1]["params"]["name"], "acme / inventory planning")

    def test_kickoff_file(self):
        (self.tmp / "k.txt").write_text("From a file.\nSecond line.\n")
        self.add("inventory", "acme", "--kickoff-file", str(self.tmp / "k.txt"))
        self.assertEqual(self.gateway.requests[-1]["params"]["payload"]["text"], "From a file.\nSecond line.")

    def test_member_handles_and_display_names(self):
        self.add("inventory", "acme", "--members", "if-pm,if-ux,if-qa,if-custom,plain")
        members = self.gateway.requests[1]["params"]["members"]
        self.assertEqual([(m["member_id"], m["handle"], m["display_name"]) for m in members],
                         [("if-pm", "pm", "PM"), ("if-ux", "ux", "UX"), ("if-qa", "qa", "QA"),
                          ("if-custom", "custom", "if-custom"), ("plain", "plain", "plain")])
        self.assertEqual(self.read_registry()["ideas"][0]["members"], ["if-pm", "if-ux", "if-qa", "if-custom", "plain"])

    def test_pm_profile_setting_is_the_lead(self):
        (self.home / "profiles" / "if-lead").mkdir()
        self.ok("settings", "set", "--key", "pmProfile", "--value", "if-lead")
        self.rooms.seatable.append("if-lead")
        self.add("inventory", "acme")
        self.assertEqual([m["member_id"] for m in self.gateway.requests[1]["params"]["members"]],
                         ["if-lead", "if-product", "if-architect"])
        context = self.gateway.requests[3]["params"]
        self.assertEqual(context["lead_member_id"], "if-lead")
        self.assertIn("only @lead writes files", context["notes"])

    def test_client_data_dir_and_name_are_used(self):
        self.ok("client", "add", "--slug", "acme", "--name", "Acme Corp", "--data-dir", str(self.tmp / "acme-data"))
        out = self.add("inventory", "acme")
        self.assertEqual(out["idea"]["path"], str(self.tmp / "acme-data" / "acme" / "_planning" / "inventory"))
        self.assertTrue((Path(out["idea"]["path"]) / "idea.md").is_file())
        self.assertEqual(out["open"], "Webapp > Bots > Acme Corp / inventory planning")

    def test_idea_slug_may_equal_a_project_slug(self):
        self.registry.write_text(json.dumps({"version": 1, "projects": [
            {"slug": "inventory", "client": "acme", "path": "/x", "board": "if-inventory"}]}))
        self.add("inventory", "acme")
        data = self.read_registry()
        self.assertEqual(len(data["projects"]), 1)
        self.assertEqual(len(data["ideas"]), 1)

    def test_old_registry_without_ideas_is_read_and_written(self):
        self.registry.write_text(json.dumps({"version": 1, "extra": {"keep": True}, "projects": [
            {"slug": "widgets", "client": "acme", "path": "/x", "board": "if-widgets", "odd": 1}]}))
        self.assertEqual(self.ok("idea", "list")["ideas"], [])
        self.add("inventory", "acme")
        data = self.read_registry()
        self.assertEqual(data["extra"], {"keep": True})
        self.assertEqual(data["projects"][0]["odd"], 1)
        self.assertEqual([i["slug"] for i in data["ideas"]], ["inventory"])
        self.assertEqual(data["version"], 1)

    def test_unknown_keys_of_an_idea_entry_are_kept(self):
        self.add("inventory", "acme")
        data = self.read_registry()
        data["ideas"][0]["custom"] = 5
        self.registry.write_text(json.dumps(data))
        self.add("other", "acme")
        self.assertEqual(self.read_registry()["ideas"][0]["custom"], 5)

    def test_existing_empty_folder_is_used(self):
        self.folder().mkdir(parents=True)
        self.assertTrue(self.add()["created"]["folder"])
        self.assertTrue((self.folder() / "idea.md").is_file())

    # -- refusals --
    def test_refuses_a_second_idea_with_the_slug(self):
        self.add()
        calls = len(self.gateway.requests)
        self.fails("idea", "add", "--client", "other", "--slug", "inventory", text="already exists")
        self.assertEqual(len(self.gateway.requests), calls)

    def test_refuses_bad_names(self):
        self.fails("idea", "add", "--client", "acme", "--slug", "Bad Slug", text="slug")
        self.fails("idea", "add", "--client", "Acme", "--slug", "ok", text="client")
        self.fails("idea", "add", "--client", "acme", "--slug", "ok", "--name", "two\nlines", text="name")
        self.fails("idea", "add", "--client", "acme", "--slug", "ok", "--name", "x" * 81, text="name")
        self.assertEqual(self.gateway.requests, [])
        self.assertFalse(self.data.exists())

    def test_refuses_bad_member_lists(self):
        for members, text in (("if-pm", "2 to 6"), ("if-pm,if-product,if-ux,if-qa,if-custom,plain,x", "2 to 6"),
                              ("if-pm,if-pm", "repeat"), ("if-product,if-architect", "pmProfile"),
                              ("if-pm,Bad Name", "member"), ("if-pm,", "member")):
            with self.subTest(members=members):
                self.fails("idea", "add", "--client", "acme", "--slug", "inventory", "--members", members, text=text)
        self.assertFalse(self.data.exists())
        self.assertEqual(self.gateway.requests, [])

    def test_refuses_missing_profiles_and_names_them(self):
        shutil.rmtree(self.home / "profiles" / "if-architect")
        shutil.rmtree(self.home / "profiles" / "if-product")
        self.fails("idea", "add", "--client", "acme", "--slug", "inventory",
                   text=["if-product", "if-architect", "install.sh"])
        self.assertFalse(self.data.exists())
        self.assertEqual(self.gateway.requests, [])

    def test_refuses_bad_kickoff(self):
        for args in (["--kickoff", ""], ["--kickoff", "   "], ["--kickoff", "x" * 8001],
                     ["--kickoff", "a", "--kickoff-file", str(self.tmp / "k")],
                     ["--kickoff-file", str(self.tmp / "missing")]):
            with self.subTest(args=args[:2]):
                self.fails("idea", "add", "--client", "acme", "--slug", "inventory", *args, text="kickoff")
        self.assertFalse(self.data.exists())
        (self.tmp / "big").write_text("x" * 8001)
        self.fails("idea", "add", "--client", "acme", "--slug", "inventory", "--kickoff-file", str(self.tmp / "big"),
                   text="8000")
        self.add("inventory", "acme", "--kickoff", "x" * 8000)

    def test_refuses_other_folders(self):
        folder = self.folder()
        folder.mkdir(parents=True)
        (folder / "notes.txt").write_text("mine")
        self.fails("idea", "add", "--client", "acme", "--slug", "inventory", text=[str(folder), "not empty"])
        self.git("init", "-q", cwd=folder)       # a repository, but no idea.md
        self.fails("idea", "add", "--client", "acme", "--slug", "inventory", text="idea.md")
        self.assertEqual((folder / "notes.txt").read_text(), "mine")
        self.assertEqual(self.gateway.requests, [])
        shutil.rmtree(folder)
        folder.write_text("a file")
        self.fails("idea", "add", "--client", "acme", "--slug", "inventory", text="not a folder")

    def test_refuses_profiles_the_gateway_does_not_serve(self):
        self.rooms.seatable = ["if-pm"]
        err = self.fails("idea", "add", "--client", "acme", "--slug", "inventory",
                         text=["if-product", "if-architect", "does not serve", str(self.folder())])
        self.assertNotIn("if-pm,", err)
        self.assertEqual(self.methods(), ["groups.capabilities"])
        self.assertFalse(self.registry.exists() and self.read_registry().get("ideas"))
        self.rooms.seatable = ["if-pm", "if-product", "if-architect"]     # a rerun finishes the job
        self.assertFalse(self.add()["created"]["folder"])

    def test_notes_over_4096_bytes_are_refused(self):
        module = load("projects_notes_check", SCRIPT)
        with self.assertRaises(module.ProjectsError):
            module.idea_context("n", "acme", Path("/" + "d" * 2300), "if-pm")
        notes = module.idea_context("é" * 80, "a" * 41, Path("/" + "d" * 500), "if-pm")["notes"]
        self.assertLessEqual(len(notes.encode()), 4096)

    def test_no_gateway_ticket_is_a_one_line_error_with_the_folder_in_place(self):
        err = self.fails("idea", "add", "--client", "acme", "--slug", "inventory",
                         env={"FAKE_TICKET_MODE": "noserver"}, text=["no gateway ticket", str(self.folder())])
        self.assertTrue((self.folder() / "idea.md").is_file())
        self.assertNotIn("ideas", self.read_registry() if self.registry.exists() else {})
        self.assertTrue(self.add()["created"]["room"])
        self.assertEqual(err.count("\n"), 1)

    # -- reruns --
    def count(self, kind):
        return self.rooms.kinds(self.room_id()).count(kind)

    def assert_finished(self, kickoff=True):
        self.assertEqual(len(self.rooms.rooms), 1)
        self.assertEqual(self.count("room.context_set"), 1)
        self.assertEqual(self.count("message.user"), 1 if kickoff else 0)
        self.assertEqual(len(self.read_registry()["ideas"]), 1)
        self.assertEqual(self.git("log", "--format=%s", cwd=self.folder()).count("idea: start"), 1)

    def run_failing_then_rerun(self, method, how, extra=("--kickoff", "Go.")):
        getattr(self.rooms, how)[method] = 1
        self.fails("idea", "add", "--client", "acme", "--slug", "inventory", *extra,
                   text=[str(self.folder()), "in place"])
        self.assertTrue((self.folder() / "idea.md").is_file())
        self.assertFalse(self.registry.exists() and self.read_registry().get("ideas"))
        out = self.ok("idea", "add", "--client", "acme", "--slug", "inventory", *extra)
        self.assert_finished(kickoff=bool(extra))
        return out

    def test_rerun_after_each_failing_step(self):
        for method in ("groups.capabilities", "groups.create", "groups.state", "groups.context", "groups.send"):
            for how in ("fail", "lost"):
                if method in ("groups.capabilities", "groups.state") and how == "lost":
                    continue
                with self.subTest(method=method, how=how):
                    self.tearDown_state()
                    out = self.run_failing_then_rerun(method, how)
                    self.assertFalse(out["created"]["folder"])

    def tearDown_state(self):
        """A fresh world for the next sub-test."""
        self.rooms.rooms.clear()
        self.rooms.fail.clear()
        self.rooms.lost.clear()
        shutil.rmtree(self.data, ignore_errors=True)
        if self.registry.exists():
            self.registry.unlink()

    def test_rerun_after_a_failing_registry_write(self):
        def other_run_wins():
            data = json.loads(self.registry.read_text()) if self.registry.exists() else {"version": 1, "projects": []}
            data["ideas"] = [{"slug": "inventory", "client": "acme", "name": "x", "path": "/y", "room": "r",
                              "members": [], "status": "planning", "projects": [], "createdAt": "x"}]
            self.registry.write_text(json.dumps(data))
        self.rooms.after["groups.send"] = other_run_wins
        self.fails("idea", "add", "--client", "acme", "--slug", "inventory", "--kickoff", "Go.",
                   text=[str(self.folder()), "in place"])
        del self.rooms.after["groups.send"]
        self.registry.write_text(json.dumps({"version": 1, "projects": []}))
        self.ok("idea", "add", "--client", "acme", "--slug", "inventory", "--kickoff", "Go.")
        self.assert_finished()

    def test_rerun_does_not_touch_the_folder(self):
        self.add("inventory", "acme", "--kickoff", "Go.")
        (self.folder() / "idea.md").write_text("# mine\n")
        self.git("commit", "-q", "-am", "edit", cwd=self.folder())
        head = self.git("rev-parse", "HEAD", cwd=self.folder())
        self.registry.unlink()
        out = self.add("inventory", "acme", "--kickoff", "Go.")
        self.assertEqual(out["created"], {"folder": False, "room": False, "kickoff": False})
        self.assertEqual(self.git("rev-parse", "HEAD", cwd=self.folder()), head)
        self.assertEqual((self.folder() / "idea.md").read_text(), "# mine\n")
        self.assert_finished()

    def test_rerun_finishes_a_first_commit_that_failed(self):
        folder = self.folder()
        folder.mkdir(parents=True)
        self.git("init", "-q", "-b", "main", cwd=folder)
        (folder / "idea.md").write_text("# inventory\n")
        self.add("inventory", "acme")
        self.assertEqual(self.git("log", "--format=%s", cwd=folder).split(), ["idea:", "start"])
        self.assertEqual((folder / "idea.md").read_text(), "# inventory\n")


class ShowTests(Base):
    def setUp(self):
        super().setUp()
        self.add("inventory", "acme", "--name", "Inventory system", "--kickoff", "Go.")
        self.room = self.room_id()

    def show(self, *args):
        return self.ok("idea", "show", "--slug", "inventory", *args)

    def test_new_room(self):
        out = self.show()
        self.assertEqual(out["idea"]["slug"], "inventory")
        self.assertNotIn("warning", out)
        self.assertEqual(out["state"]["folder"],
                         {"exists": True, "spec": False, "specStatus": None, "repositories": None})
        self.assertEqual(out["state"]["room"], {
            "working": False, "blocked": False, "pendingActions": 0, "latestSeq": 2, "messages": 1,
            "lastActivity": None, "waitingForOperator": False, "lastMessageAt": iso(2)})

    def test_settled_room(self):
        self.rooms.member_says(self.room, "if-pm", "Done. @user nothing more.")      # before the last user message
        self.rooms.user_says(self.room, "Thanks.")
        self.rooms.member_says(self.room, "if-product", "Fine.")
        self.rooms.activity(self.room, "settled", "silent_round")
        room = self.show()["state"]["room"]
        self.assertEqual((room["lastActivity"], room["waitingForOperator"], room["messages"], room["latestSeq"]),
                         ("settled", False, 4, 6))
        self.assertEqual(room["lastMessageAt"], iso(5))

    def test_bounded_room(self):
        self.rooms.member_says(self.room, "if-pm", "One.")
        self.rooms.activity(self.room, "bounded", "max_rounds")
        self.assertEqual(self.show()["state"]["room"]["lastActivity"], "bounded")

    def test_activity_before_the_last_user_message_does_not_count(self):
        self.rooms.activity(self.room, "settled", "silent_round")
        self.rooms.user_says(self.room, "More.")
        self.assertIsNone(self.show()["state"]["room"]["lastActivity"])

    def test_working_room(self):
        self.rooms.status.update(working=True, blocked=True, pending_actions=[{"id": 1}, {"id": 2}])
        self.rooms.member_says(self.room, "if-pm", "Question? @user")
        room = self.show()["state"]["room"]
        self.assertEqual((room["working"], room["blocked"], room["pendingActions"], room["waitingForOperator"]),
                         (True, True, 2, False))

    def test_waiting_room(self):
        self.rooms.member_says(self.room, "if-product", "Not for you.")
        self.rooms.member_says(self.room, "if-pm", "Which stock system? @user")
        self.rooms.activity(self.room, "settled", "silent_round")
        room = self.show()["state"]["room"]
        self.assertTrue(room["waitingForOperator"])
        self.assertEqual(room["lastActivity"], "settled")
        self.rooms.member_says(self.room, "if-pm", "Never mind.")      # the last member message has no @user
        self.assertFalse(self.show()["state"]["room"]["waitingForOperator"])
        self.rooms.member_says(self.room, "if-pm", "@user again")
        self.rooms.user_says(self.room, "Answer.")                      # the operator answered
        self.assertFalse(self.show()["state"]["room"]["waitingForOperator"])

    def test_folder_state(self):
        specs = self.folder() / "docs" / "specs"
        specs.mkdir(parents=True)
        (specs / "spec.md").write_text("---\ntitle: T\nstatus: approved\n---\n# T\n")
        (specs / "repositories.json").write_text(json.dumps([{"name": "a"}, {"name": "b"}]))
        self.assertEqual(self.show()["state"]["folder"],
                         {"exists": True, "spec": True, "specStatus": "approved", "repositories": 2})
        (specs / "repositories.json").write_text(json.dumps({"repositories": [{"name": "a"}]}))
        self.assertEqual(self.show()["state"]["folder"]["repositories"], 1)
        for text in ("not json", json.dumps({"other": []}), json.dumps({"repositories": "x"}), json.dumps(5)):
            (specs / "repositories.json").write_text(text)
            self.assertIsNone(self.show()["state"]["folder"]["repositories"], text)
        (specs / "spec.md").write_text("# no front matter\n")
        self.assertEqual(self.show()["state"]["folder"]["specStatus"], None)
        self.assertTrue(self.show()["state"]["folder"]["spec"])
        shutil.rmtree(specs / "spec.md", ignore_errors=True)
        (specs / "spec.md").unlink()
        (specs / "spec.md").mkdir()                                       # a directory is not a spec file
        self.assertFalse(self.show()["state"]["folder"]["spec"])

    def test_folder_gone(self):
        shutil.rmtree(self.folder())
        self.assertEqual(self.show()["state"]["folder"],
                         {"exists": False, "spec": False, "specStatus": None, "repositories": None})

    def test_unreachable_gateway(self):
        self.gateway.stop()
        out = self.show()
        self.assertIsNone(out["state"]["room"])
        self.assertIn("warning", out)
        self.assertIn("inventory", out["warning"])
        self.assertTrue(out["state"]["folder"]["exists"])

    def test_no_ticket(self):
        out = self.ok("idea", "show", "--slug", "inventory", env={"FAKE_TICKET_MODE": "refuse"})
        self.assertIsNone(out["state"]["room"])
        self.assertIn("no gateway ticket", out["warning"])

    def test_unknown_room(self):
        del self.rooms.rooms[self.room]
        out = self.show()
        self.assertIsNone(out["state"]["room"])
        self.assertIn("does not know this room", out["warning"])

    def test_unknown_slug(self):
        self.fails("idea", "show", "--slug", "nope", text="no idea")

    def test_list(self):
        self.add("other", "beta")
        calls = len(self.gateway.requests)
        out = self.ok("idea", "list")
        self.assertEqual([i["slug"] for i in out["ideas"]], ["inventory", "other"])
        self.assertTrue(all("state" not in i for i in out["ideas"]))
        self.assertEqual(len(self.gateway.requests), calls)
        self.assertEqual([i["slug"] for i in self.ok("idea", "list", "--client", "beta")["ideas"]], ["other"])
        out = self.ok("idea", "list", "--state")
        self.assertEqual([i["state"]["room"]["latestSeq"] for i in out["ideas"]], [2, 1])
        self.assertNotIn("warning", out)
        del self.rooms.rooms[self.room_id("other", "beta")]
        out = self.ok("idea", "list", "--state")
        self.assertIsNone(out["ideas"][1]["state"]["room"])
        self.assertIn("other", out["warning"])


class SayLogRemoveTests(Base):
    def setUp(self):
        super().setUp()
        self.add("inventory", "acme", "--kickoff", "Go.")
        self.room = self.room_id()

    def test_say(self):
        out = self.ok("idea", "say", "--slug", "inventory", "--text", "Use Postgres.")
        self.assertEqual(out, {"slug": "inventory", "seq": 3})
        request = self.gateway.requests[-1]
        self.assertEqual(request["method"], "groups.send")
        self.assertEqual(request["params"]["payload"], {"thread_id": "main", "text": "Use Postgres."})
        self.assertEqual(request["params"]["room_id"], self.room)
        # the same text twice is two messages (an operator may say "yes" twice)
        again = self.ok("idea", "say", "--slug", "inventory", "--text", "Use Postgres.")
        self.assertEqual(again["seq"], 4)
        self.assertEqual(self.rooms.kinds(self.room).count("message.user"), 3)
        self.assertEqual(self.ok("idea", "say", "--slug", "inventory", "--text", "Other.")["seq"], 5)

    def test_say_from_a_file_and_refusals(self):
        (self.tmp / "t.txt").write_text("From a file.\n")
        self.ok("idea", "say", "--slug", "inventory", "--text-file", str(self.tmp / "t.txt"))
        self.assertEqual(self.gateway.requests[-1]["params"]["payload"]["text"], "From a file.")
        calls = len(self.gateway.requests)
        self.fails("idea", "say", "--slug", "inventory", text="--text")
        self.fails("idea", "say", "--slug", "inventory", "--text", "", text="text")
        self.fails("idea", "say", "--slug", "inventory", "--text", "x" * 8001, text="8000")
        self.fails("idea", "say", "--slug", "inventory", "--text", "a", "--text-file", str(self.tmp / "t.txt"), text="not both")
        self.fails("idea", "say", "--slug", "nope", "--text", "a", text="no idea")
        self.assertEqual(len(self.gateway.requests), calls)
        self.ok("idea", "say", "--slug", "inventory", "--text", "x" * 8000)

    def test_say_gateway_failure(self):
        self.rooms.fail["groups.send"] = 1
        self.fails("idea", "say", "--slug", "inventory", "--text", "a", text="groups.send")

    def test_log_over_two_pages(self):
        self.rooms.page = 2
        self.rooms.member_says(self.room, "if-pm", "One.")
        self.rooms.activity(self.room, "settled", "silent_round")
        self.rooms.member_says(self.room, "if-product", "Two.")
        self.rooms.user_says(self.room, "Three.")
        before = len(self.gateway.requests)
        out = self.ok("idea", "log", "--slug", "inventory")
        self.assertEqual(out["latestSeq"], 6)
        self.assertEqual([(m["seq"], m["from"], m["text"]) for m in out["messages"]],
                         [(2, "user", "Go."), (3, "if-pm", "One."), (5, "if-product", "Two."), (6, "user", "Three.")])
        self.assertEqual(out["messages"][1]["at"], iso(3))
        self.assertEqual(out["slug"], "inventory")
        logs = [r["params"]["since_seq"] for r in self.gateway.requests[before:] if r["method"] == "groups.log"]
        self.assertEqual(logs, [0, 2, 4])

    def test_log_since(self):
        self.rooms.member_says(self.room, "if-pm", "One.")
        self.rooms.member_says(self.room, "if-pm", "Two.")
        out = self.ok("idea", "log", "--slug", "inventory", "--since", "2")
        self.assertEqual([m["text"] for m in out["messages"]], ["One.", "Two."])
        out = self.ok("idea", "log", "--slug", "inventory", "--since", "4")
        self.assertEqual((out["messages"], out["latestSeq"]), ([], 4))
        self.fails("idea", "log", "--slug", "inventory", "--since", "-1", text="--since")

    def test_log_errors(self):
        self.gateway.stop()
        self.fails("idea", "log", "--slug", "inventory", text="groups.log")

    def test_remove_without_disband(self):
        out = self.ok("idea", "remove", "--slug", "inventory")
        self.assertEqual(out, {"removed": "inventory", "disbanded": False, "folder": str(self.folder())})
        self.assertEqual(self.read_registry()["ideas"], [])
        self.assertIn(self.room, self.rooms.rooms)
        self.assertNotIn("groups.disband", self.methods())
        self.assertTrue((self.folder() / "idea.md").is_file())
        self.fails("idea", "remove", "--slug", "inventory", text="no idea")

    def test_remove_with_disband(self):
        out = self.ok("idea", "remove", "--slug", "inventory", "--disband")
        self.assertEqual(out, {"removed": "inventory", "disbanded": True, "folder": str(self.folder())})
        self.assertEqual(self.rooms.rooms, {})
        self.assertEqual(self.read_registry()["ideas"], [])
        self.assertTrue((self.folder() / "idea.md").is_file())

    def test_remove_with_disband_of_a_room_the_gateway_does_not_know(self):
        del self.rooms.rooms[self.room]
        out = self.ok("idea", "remove", "--slug", "inventory", "--disband")
        self.assertEqual((out["removed"], out["disbanded"]), ("inventory", False))
        self.assertEqual(self.read_registry()["ideas"], [])

    def test_remove_with_disband_failing_keeps_the_entry(self):
        self.rooms.fail["groups.disband"] = 1
        self.fails("idea", "remove", "--slug", "inventory", "--disband", text="groups.disband")
        self.assertEqual(len(self.read_registry()["ideas"]), 1)
        self.assertIn(self.room, self.rooms.rooms)
        self.gateway.stop()
        self.fails("idea", "remove", "--slug", "inventory", "--disband")
        self.assertEqual(len(self.read_registry()["ideas"]), 1)

    def test_client_remove_is_refused_while_an_idea_names_the_client(self):
        self.fails("client", "remove", "--slug", "acme", text=["acme", "inventory"])
        self.assertEqual([c["slug"] for c in self.read_registry()["clients"]], ["acme"])
        self.add("second", "acme")
        self.fails("client", "remove", "--slug", "acme", text="1 more")
        self.ok("idea", "remove", "--slug", "inventory")
        self.ok("idea", "remove", "--slug", "second")
        self.assertEqual(self.ok("client", "remove", "--slug", "acme"), {"removed": "acme"})

    def test_client_remove_with_a_registry_without_ideas_still_works(self):
        self.registry.write_text(json.dumps({"version": 1, "projects": [], "clients": [
            {"slug": "old", "name": "old", "githubOwner": None, "discordCategory": None, "dataDir": None}]}))
        self.assertEqual(self.ok("client", "remove", "--slug", "old"), {"removed": "old"})

    def test_ticket_is_never_in_the_hermes_log_or_output(self):
        self.ok("idea", "show", "--slug", "inventory")
        self.assertNotIn(TICKET, self.log.read_text())
        calls = [json.loads(line) for line in self.log.read_text().splitlines()]
        self.assertTrue(all(c["argv"] == ["gateway", "tickets", "--serve"] and c["home"] == str(self.home)
                            for c in calls), calls)


if __name__ == "__main__":
    unittest.main()


class NotifyTests(Base):
    """Contract 12.7: `idea notify` and `idea context`, with the fake gateway and a fake Discord (tests/test_projects.py)."""

    def setUp(self):
        super().setUp()
        self.discord = FakeDiscord()
        self.addCleanup(self.discord.stop)
        self.env.update(DISCORD_BOT_TOKEN=TOKEN, ISSUE_FLOW_DISCORD_API=self.discord.url)
        self.add("inventory", "acme", "--name", "Inventory system", "--kickoff", "Go.")
        self.room = self.room_id()
        self.name = "acme / Inventory system planning"
        self.ok("settings", "set", "--key", "ideas.notifyChannel", "--value", NOTIFY_CHANNEL,
                "--key", "ideas.notifyUser", "--value", NOTIFY_USER)

    def posts(self):
        return [r for r in self.discord.requests if r["method"] == "POST"]

    def notify(self, *args):
        out = self.ok("idea", "notify", *args)
        self.assertNotIn(TOKEN, json.dumps(out))
        return out

    def seq_of(self, slug="inventory"):
        return next(i for i in self.read_registry()["ideas"] if i["slug"] == slug).get("notifiedSeq")

    def second_idea(self):
        self.add("billing", "acme", "--name", "Billing", "--kickoff", "Go.")
        return self.room_id("billing")

    def test_waiting_room_gets_one_message_with_the_exact_text(self):
        self.rooms.member_says(self.room, "if-product", "Not for you.")
        self.rooms.member_says(self.room, "if-pm", "Which stock system?\nAnd which sites? @user")
        out = self.notify()
        self.assertEqual(out, {"notified": ["inventory"], "checked": 1, "skipped": [], "failed": []})
        (post,) = self.posts()
        self.assertEqual(post["path"], f"/channels/{NOTIFY_CHANNEL}/messages")
        self.assertEqual(post["auth"], "Bot " + TOKEN)
        self.assertEqual(post["body"]["content"], (
            f"<@{NOTIFY_USER}> **{self.name}**: the planning team is waiting for your answer\n"
            f"> Which stock system?\n> And which sites? @user\nOpen Webapp > Bots > {self.name}"))
        self.assertEqual(post["body"]["allowed_mentions"], {"parse": [], "users": [NOTIFY_USER]})
        self.assertEqual(self.seq_of(), 4)

    def test_pending_approval_reason(self):
        self.rooms.status.update(pending_actions=[{"id": 1}])
        self.rooms.member_says(self.room, "if-pm", "Running the tests.")
        self.assertEqual(self.notify()["notified"], ["inventory"])
        self.assertIn("**: a command is waiting for your approval\n> Running the tests.\n", self.posts()[0]["body"]["content"])

    def test_bounded_reason_and_no_quote_without_a_member_message_after_the_operator(self):
        self.rooms.member_says(self.room, "if-pm", "Old words.")
        self.rooms.user_says(self.room, "Continue the plan.")
        self.rooms.activity(self.room, "bounded", "max_rounds")
        self.assertEqual(self.notify()["notified"], ["inventory"])
        self.assertEqual(self.posts()[0]["body"]["content"], (
            f"<@{NOTIFY_USER}> **{self.name}**: the discussion is paused at its limit: say Continue\n"
            f"Open Webapp > Bots > {self.name}"))

    def test_waiting_comes_before_pending_and_bounded(self):
        self.rooms.status.update(pending_actions=[{"id": 1}])
        self.rooms.member_says(self.room, "if-pm", "Question? @user")
        self.rooms.activity(self.room, "bounded", "max_rounds")
        self.notify()
        self.assertIn("waiting for your answer", self.posts()[0]["body"]["content"])

    def test_working_idle_and_unreadable_rooms_are_not_notified(self):
        other = self.second_idea()
        third = self.add("quotes", "acme", "--kickoff", "Go.")
        self.rooms.status.update(working=True, pending_actions=[{"id": 1}])
        self.rooms.member_says(self.room, "if-pm", "Question? @user")          # working: never
        self.rooms.activity(self.room, "bounded", "max_rounds")
        out = self.notify()
        self.assertEqual((out["notified"], out["checked"]), ([], 3))
        self.rooms.status.update(working=False, pending_actions=[])
        self.rooms.member_says(other, "if-pm", "Fine, no question.")           # idle: no reason
        self.rooms.activity(other, "settled", "silent_round")
        del self.rooms.rooms[self.room_id("quotes")]                             # unreadable
        out = self.notify("--slug", "billing")
        self.assertEqual(out["notified"], [])
        out = self.notify()
        self.assertEqual(out["notified"], ["inventory"])    # the first room waits now: bounded after the user message
        self.assertEqual([x["slug"] for x in out["skipped"]], ["quotes"])
        self.assertIn("could not be read", out["skipped"][0]["warning"])
        self.assertEqual(len(self.posts()), 1)

    def test_one_message_for_one_waiting_state_and_a_new_one_after_an_answer(self):
        self.rooms.member_says(self.room, "if-pm", "First question? @user")
        for _ in range(3):
            self.notify()
        self.assertEqual(len(self.posts()), 1)
        self.rooms.user_says(self.room, "My answer.")
        self.assertEqual(self.notify()["notified"], [])           # the room is not waiting
        self.rooms.member_says(self.room, "if-pm", "Second question? @user")
        self.assertEqual(self.notify()["notified"], ["inventory"])
        self.assertEqual(len(self.posts()), 2)
        self.assertIn("> Second question? @user", self.posts()[1]["body"]["content"])
        self.assertEqual(self.seq_of(), 5)
        self.notify()
        self.assertEqual(len(self.posts()), 2)

    def test_channel_null_is_off_and_makes_no_gateway_call(self):
        self.ok("settings", "set", "--key", "ideas.notifyChannel", "--value", "null")
        self.rooms.member_says(self.room, "if-pm", "Question? @user")
        before = len(self.gateway.requests)
        self.assertEqual(self.ok("idea", "notify"), {"notified": [], "checked": 0, "off": True})
        self.assertEqual(len(self.gateway.requests), before)
        self.assertEqual(self.discord.requests, [])

    def test_no_user_means_no_mention(self):
        self.ok("settings", "set", "--key", "ideas.notifyUser", "--value", "null")
        self.rooms.member_says(self.room, "if-pm", "Question? <@999> @everyone @user")
        self.notify()
        body = self.posts()[0]["body"]
        self.assertTrue(body["content"].startswith(f"**{self.name}**: "), body["content"])
        self.assertEqual(body["allowed_mentions"], {"parse": [], "users": []})

    def test_excerpt_is_cut_at_600_characters(self):
        text = "@user " + "y" * 700
        self.rooms.member_says(self.room, "if-pm", text)
        self.notify()
        lines = self.posts()[0]["body"]["content"].splitlines()
        self.assertEqual(lines[1], "> " + text[:599] + "…")
        self.assertEqual(len(lines[1]), 602)
        self.rooms.user_says(self.room, "ok")
        self.rooms.member_says(self.room, "if-pm", "@user " + "z" * 594)                 # exactly 600: kept whole
        self.notify()
        self.assertEqual(self.posts()[1]["body"]["content"].splitlines()[1], "> @user " + "z" * 594)

    def test_message_is_at_most_1900_characters(self):
        registry = self.read_registry()
        registry["ideas"][0]["roomName"] = "R" * 700
        self.registry.write_text(json.dumps(registry))
        self.rooms.member_says(self.room, "if-pm", "@user " + "line\n".join(["w" * 90] * 8))
        self.notify()
        content = self.posts()[0]["body"]["content"]
        self.assertLessEqual(len(content), 1900)
        self.assertGreater(len(content), 1800)
        quote = [l for l in content.splitlines() if l.startswith("> ")]
        self.assertTrue(quote and quote[-1].endswith("…"), content)
        self.assertTrue(content.endswith("R" * 700))
        self.assertTrue(content.splitlines()[-1].startswith("Open Webapp > Bots > "))

    def test_a_discord_failure_for_one_of_two_ideas_does_not_stop_the_other(self):
        other = self.second_idea()
        self.rooms.member_says(self.room, "if-pm", "Question one? @user")
        self.rooms.member_says(other, "if-pm", "Question two? @user")
        self.discord.script[("POST", f"/channels/{NOTIFY_CHANNEL}/messages")] = [(500, {"message": "boom"}, {})]
        r = self.cli("idea", "notify")
        self.assertEqual(r.returncode, 1)
        self.assertEqual(len(r.stderr.splitlines()), 1, r.stderr)
        self.assertTrue(r.stderr.startswith("projects.py: "), r.stderr)
        self.assertNotIn(TOKEN, r.stdout + r.stderr)
        out = json.loads(r.stdout)
        self.assertEqual(out["notified"], ["billing"])
        self.assertEqual([f["slug"] for f in out["failed"]], ["inventory"])
        self.assertIn("HTTP 500", out["failed"][0]["error"])
        self.assertIsNone(self.seq_of("inventory"))
        self.assertEqual(self.seq_of("billing"), 3)
        self.assertEqual(self.notify()["notified"], ["inventory"])      # the next run retries only the failed one

    def test_no_token_is_a_failed_entry_and_exit_1(self):
        self.rooms.member_says(self.room, "if-pm", "Question? @user")
        r = self.cli("idea", "notify", env={"DISCORD_BOT_TOKEN": ""})
        self.assertEqual(r.returncode, 1)
        self.assertIn("no Discord bot token", json.loads(r.stdout)["failed"][0]["error"])
        self.assertTrue(r.stderr.startswith("projects.py: ") and len(r.stderr.splitlines()) == 1, r.stderr)

    def test_dry_run_posts_nothing_and_writes_nothing(self):
        self.rooms.member_says(self.room, "if-pm", "Question? @user")
        before = self.registry.read_text()
        out = self.notify("--dry-run")
        self.assertEqual((out["notified"], out["dryRun"]), (["inventory"], True))
        self.assertEqual(self.discord.requests, [])
        self.assertEqual(self.registry.read_text(), before)
        self.assertEqual(self.notify()["notified"], ["inventory"])

    def test_only_planning_ideas_and_the_named_one(self):
        self.second_idea()
        registry = self.read_registry()
        registry["ideas"][0]["status"] = "handed-off"
        self.registry.write_text(json.dumps(registry))
        self.rooms.member_says(self.room, "if-pm", "Question? @user")
        out = self.notify()
        self.assertEqual((out["notified"], out["checked"]), ([], 1))
        self.fails("idea", "notify", "--slug", "inventory", text="not 'planning'")
        self.fails("idea", "notify", "--slug", "nope", text="no idea with slug")

    def test_unknown_keys_of_the_entry_are_kept_when_notified_seq_is_written(self):
        registry = self.read_registry()
        registry["ideas"][0]["odd"] = {"keep": 1}
        self.registry.write_text(json.dumps(registry))
        self.rooms.member_says(self.room, "if-pm", "Question? @user")
        self.notify()
        entry = self.read_registry()["ideas"][0]
        self.assertEqual((entry["odd"], entry["notifiedSeq"]), ({"keep": 1}, 3))

    def test_context_unchanged_then_changed_then_unchanged(self):
        self.assertEqual(self.ok("idea", "context", "--slug", "inventory"), {"slug": "inventory", "changed": False})
        self.assertEqual(self.rooms.kinds(self.room).count("room.context_set"), 1)
        room = self.rooms.rooms[self.room]
        old = dict(room["context"], notes=room["context"]["notes"].split("Planning only:")[0])   # made before the change
        room["events"][0].update(event_id="older-template", payload=old)     # the new event_id must not be in the log
        room["context"] = old
        self.assertEqual(self.ok("idea", "context", "--slug", "inventory"), {"slug": "inventory", "changed": True})
        self.assertEqual(self.rooms.kinds(self.room).count("room.context_set"), 2)
        self.assertEqual(self.rooms.rooms[self.room]["context"]["notes"], self.gateway.requests[3]["params"]["notes"])
        self.assertEqual(self.ok("idea", "context", "--slug", "inventory")["changed"], False)
        self.assertEqual(self.rooms.kinds(self.room).count("room.context_set"), 2)

    def test_context_errors(self):
        self.fails("idea", "context", "--slug", "nope", text="no idea with slug")
        del self.rooms.rooms[self.room]
        self.fails("idea", "context", "--slug", "inventory", text="groups.state")

    def test_notes_carry_the_planning_only_lines_and_stay_small(self):
        notes = self.gateway.requests[3]["params"]["notes"]
        self.assertIn("Every other member reads and comments.\nPlanning only: this room writes the plan and never "
                      "builds. No code, no working prototype,\nno scaffold, no repository, no install, no deploy. "
                      "A mockup is a rough static sketch (HTML\nand CSS, no script): enough to show the point, not a design to "
                      "build against. A wish to build or to see something working "
                      "is written into the plan as a\nrequirement; building starts after the hand-off. A guard "
                      "blocks everything else.\nTo get an answer", notes)
        self.assertLessEqual(len(notes.encode()), 4096)
