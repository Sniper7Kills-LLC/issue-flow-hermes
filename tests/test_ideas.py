"""Tests for `projects.py idea ...` (contract sections 12.1, 12.3, 12.7 and 12.8).

Every run uses a temporary Hermes home, a temporary HOME, the fake `hermes` of tests/fixtures/projects/
(its `gateway tickets --serve` gives the ticket), the fake gateway of tests/test_room_client.py with a room
table in memory (RoomTable below) and real temporary git repositories. Nothing touches the real ~/.hermes,
the real gateway on port 9121, the network beyond 127.0.0.1, GitHub or Discord.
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


def idea_message(kickoff, pm="pm"):
    """The IDEA message of contract 12.8, written out here and not taken from the script."""
    return (f"[Planning process: stage Idea]\nThe operator's idea, in their own words:\n\n{kickoff}\n\n@{pm} do this: "
            + "1. Add these words to idea.md. 2. Restate the idea in three sentences. 3. Ask the members, by "
            "@mention, for the questions that must be answered before a plan can be written. They may gather "
            "facts first, and you may ask follow-up rounds while a round brings new facts or questions: questions "
            "and facts only, no design. The members may question each other by @mention where their areas meet. 4. Write the question queue to questions.json: every question the operator "
            "must decide, grouped by subject, blocking questions first. There is no limit on the count: the operator "
            "answers them in a form. 5. Close with one short message: the restated idea, then every open question in "
            "full under the questions heading. Do not write a spec yet.")


def iso(seq):
    return datetime.datetime.fromtimestamp(BASE_TIME + seq, datetime.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


class RoomTable:
    """The rooms of the fake gateway, in memory. `create` is idempotent; `context` and `send` append events
    (an event_id seen before returns the existing event with idempotent true); `state` and `log` read them.
    fail[method] = n: the next n calls answer an error and do nothing. lost[method] = n: the next n calls do
    their work and then answer an error (a reply that never arrived). after[method]: called after the work."""

    def __init__(self, gateway, seatable=("if-pm", "if-product", "if-architect", "if-architect-2", "if-challenger", "if-ux", "if-qa", "if-custom", "plain")):
        self.rooms = {}
        self.retired = set()        # disbanded rooms: state, log and create answer 4001 invalid_params (run live, 12.11.1)
        self.list_page = None       # groups.list page size (None: one page); the next page starts at `offset`
        self.seatable = list(seatable)
        self.page = 100
        self.fail, self.lost, self.after = {}, {}, {}
        self.raise_next = {}        # method -> [GatewayError, ...]: the next calls answer these errors and do nothing
        self.continued = []
        self.updates = []
        self.status = {"running": True, "working": False, "blocked": False, "counts": {}, "pending_actions": [],
                       "member_activity": [], "last_error": None, "max_rounds": 3}
        for method in ("capabilities", "create", "context", "send", "state", "log", "disband", "list", "continue", "members"):
            gateway.table["groups.members.update" if method == "members" else f"groups.{method}"] = self.wrap(
                "groups.members.update" if method == "members" else f"groups.{method}",
                getattr(self, method + "_" if method == "continue" else method))

    def wrap(self, name, function):
        def handler(params):
            if self.fail.get(name, 0) > 0:
                self.fail[name] -= 1
                raise GatewayError(5000, "injected failure")
            if self.raise_next.get(name):
                raise self.raise_next[name].pop(0)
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
        if found is None and params.get("room_id") in self.retired:
            raise GatewayError(4001, "invalid_params", "invalid_params")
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
        everything = [dict(found["room"]) for found in self.rooms.values()]
        start = params.get("offset") or 0
        if not self.list_page:
            return {"rooms": everything, "next_offset": None}
        page = everything[start:start + self.list_page]
        return {"rooms": page, "next_offset": start + self.list_page if start + self.list_page < len(everything) else None}

    def capabilities(self, params):
        return {"driver": True, "seatable_profiles": self.seatable,
                "methods": ["groups.capabilities", "groups.create", "groups.members.update"]}

    def create(self, params):
        if params["room_id"] in self.retired:
            raise GatewayError(4001, "invalid_params", "invalid_params")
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
        if params.get("room_id") in self.retired:
            return {"tombstone": {"room_id": params["room_id"]}, "idempotent": True}
        self.room(params)
        del self.rooms[params["room_id"]]
        self.retired.add(params["room_id"])
        return {"tombstone": {"room_id": params["room_id"]}}

    def continue_(self, params):
        """groups.continue {room_id, discussion_event_id}: the call is recorded; an unknown discussion is an error."""
        room = self.room(params)
        assert sorted(params) == ["discussion_event_id", "room_id"], params
        known = [e["payload"].get("discussion_event_id") for e in room["events"] if e["kind"] == "room.activity"]
        if params["discussion_event_id"] not in known:
            raise GatewayError(4002, "unknown discussion")
        self.continued.append(dict(params))
        return {"discussion": {"discussion_event_id": params["discussion_event_id"], "budgets": 1}}

    def members(self, params):
        """groups.members.update (run live, 12.14.1): a stale expected_revision answers 4001 room_membership_conflict;
        the roster is replaced, the log gains room.members_changed, the revision counts up."""
        room = self.room(params)
        assert sorted(params) == ["event_id", "expected_revision", "members", "room_id"], params
        self.updates.append(dict(params))
        if params["expected_revision"] != room["room"].get("revision", 1):
            raise GatewayError(4001, "This Group Chat changed. Reopen Manage members and try again.",
                               "room_membership_conflict")
        before = len(room["events"])
        event = self.append(room, params["event_id"], "room.members_changed", {"id": "room-control", "kind": "system"},
                            {"members": params["members"]})
        if len(room["events"]) > before:
            room["room"]["members"] = params["members"]
            room["room"]["revision"] = room["room"].get("revision", 1) + 1
        return {"room": dict(room["room"], idempotent=False, latest_seq=len(room["events"]))}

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
                    {"status": status, "reason_code": reason, "discussion_event_id": f"discussion-{len(room['events'])}"})

    def kinds(self, room_id):
        return [e["kind"] for e in self.rooms[room_id]["events"]]


class Base(unittest.TestCase):
    def setUp(self):
        (FIX / "hermes").chmod(0o755)
        self.tmp = Path(tempfile.mkdtemp(prefix="ideas-test-")).resolve()
        self.addCleanup(shutil.rmtree, self.tmp)
        self.home = self.tmp / "hermes-home"
        for profile in ("if-pm", "if-product", "if-architect", "if-architect-2", "if-challenger", "if-interviewer", "if-ux", "if-qa", "if-custom",
                        "plain"):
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

    def cli(self, *args, env=None, stdin=None, before=()):
        """`before`: global options placed before the command (`--ticket-stdin`); `stdin`: text for the script."""
        e = dict(self.env)
        e.update(env or {})
        return subprocess.run([sys.executable, str(SCRIPT), "--hermes-home", str(self.home), *before, *args],
                              capture_output=True, text=True, env=e, cwd=str(self.tmp),
                              stdin=subprocess.DEVNULL if stdin is None else None, input=stdin)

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
                          "room": "ifp-idea-acme-inventory", "roomSeq": 1,
                          "roomName": "acme / Inventory system planning",
                          "members": ["if-pm", "if-product", "if-architect", "if-architect-2", "if-challenger"],
                          "status": "planning", "stage": "idea", "round": 0, "projects": []})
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
             "display_name": "Architect"},
            {"member_id": "if-architect-2", "profile": "if-architect-2", "handle": "architect-2",
             "display_name": "Architect 2"},
        {"member_id": "if-challenger", "profile": "if-challenger", "handle": "challenger",
         "display_name": "Challenger"}])
        context = self.gateway.requests[3]["params"]
        self.assertEqual(context["routing"], "lead")
        self.assertEqual(context["lead_member_id"], "if-pm")
        self.assertEqual(context["purpose"], 'Turn the idea "Inventory system" of client acme into an approved plan: '
                                             'a spec package and a repository layout.')
        self.assertTrue(context["notes"].startswith(
            f"Idea: Inventory system (client acme). Planning folder: {folder}\nEvery turn: run `cd {folder}` first."))
        self.assertIn("only @pm writes files", context["notes"])
        self.assertIn("End a finding or a question\nfor the lead with a last line that holds only `@pm`.", context["notes"])
        self.assertLessEqual(len(context["notes"].encode()), 4096)
        self.assertLessEqual(len(context["purpose"]), 500)
        self.assertRegex(context["event_id"], r"^ifp-[0-9a-f]{32}$")
        send = self.gateway.requests[4]["params"]
        self.assertEqual(send["payload"], {"thread_id": "main", "text": idea_message("We need stock tracking.")})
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
        self.assertEqual(self.gateway.requests[-1]["params"]["payload"]["text"],
                         idea_message("From a file.\nSecond line."))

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
                         ["if-lead", "if-product", "if-architect", "if-architect-2", "if-challenger"])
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
                         text=["if-product", "if-architect", "if-architect-2", "if-challenger", "does not serve", str(self.folder())])
        self.assertNotIn("if-pm,", err)
        self.assertEqual(self.methods(), ["groups.capabilities"])
        self.assertFalse(self.registry.exists() and self.read_registry().get("ideas"))
        self.rooms.seatable = ["if-pm", "if-product", "if-architect", "if-architect-2", "if-challenger"]     # a rerun finishes the job
        self.assertFalse(self.add()["created"]["folder"])

    def test_notes_over_4096_bytes_are_refused(self):
        module = load("projects_notes_check", SCRIPT)
        with self.assertRaises(module.ProjectsError):
            module.idea_context("n", "acme", Path("/" + "d" * 2300), "if-pm")
        notes = module.idea_context("é" * 80, "a" * 41, Path("/" + "d" * 300), "if-pm")["notes"]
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


class AddAgainTests(Base):
    """Contract 12.61: `idea add` on a folder that was there before stores the commits of its earlier layouts."""

    MEMBERS = ["if-pm", "if-product", "if-architect", "if-architect-2", "if-challenger"]

    def setUp(self):
        super().setUp()
        self.first = self.add()["idea"]
        self.ok("idea", "remove", "--slug", "inventory")
        self.dir = self.folder()
        self.file = self.dir / "docs" / "specs" / "repositories.json"

    def commit(self, message="change"):
        self.git("add", "-A", cwd=self.dir)
        self.git("commit", "-q", "-m", message, cwd=self.dir)
        return self.git("rev-parse", "HEAD", cwd=self.dir).strip()

    def layout(self, name):
        """Commit a layout with one entry of this name. Returns the commit."""
        self.file.parent.mkdir(parents=True, exist_ok=True)
        self.file.write_text(json.dumps({"repositories": [{"name": name}]}))
        return self.commit(name)

    def other_file(self):
        (self.dir / "docs" / "notes.md").write_text("Notes.\n")
        return self.commit()

    def again(self):
        """The whole entry after `idea add`, without its time."""
        out = self.add()
        self.assertEqual(out["created"], {"folder": False, "room": False, "kickoff": False})
        self.assertEqual(self.read_registry()["ideas"], [out["idea"]])
        entry = dict(out["idea"])
        self.assertRegex(entry.pop("createdAt"), r"^\d{4}-\d\d-\d\dT\d\d:\d\d:\d\dZ$")
        return entry

    def expected(self, **more):
        return {"slug": "inventory", "client": "acme", "name": "inventory", "path": str(self.dir),
                "room": "ifp-idea-acme-inventory", "roomSeq": 1, "roomName": "acme / inventory planning",
                "members": self.MEMBERS, "status": "planning", "stage": "idea", "round": 0, "projects": [], **more}

    def test_the_entry_has_the_commits_that_changed_the_layout(self):
        one, two = self.layout("a"), self.layout("b")
        self.other_file()
        self.assertEqual(self.again(), self.expected(earlierLayouts=[two, one]))

    def test_a_commit_that_only_another_branch_has_is_there(self):
        one = self.layout("a")
        self.git("checkout", "-q", "-b", "draft", cwd=self.dir)
        two = self.layout("b")
        self.git("checkout", "-q", "main", cwd=self.dir)
        self.other_file()
        self.assertEqual(self.again(), self.expected(earlierLayouts=[two, one]))

    def test_a_new_folder_and_a_folder_without_a_layout_have_no_key(self):
        self.assertNotIn("earlierLayouts", self.first)
        self.file.parent.mkdir(parents=True)
        self.other_file()
        self.assertEqual(self.again(), self.expected())

    def test_a_commit_that_deleted_the_layout_is_not_there(self):
        one = self.layout("a")
        self.file.unlink()
        self.commit()
        self.assertEqual(self.again(), self.expected(earlierLayouts=[one]))

    def test_a_merge_that_dropped_a_layout_hides_no_commit(self):
        one = self.layout("a")
        self.git("checkout", "-q", "-b", "draft", cwd=self.dir)
        two = self.layout("b")
        self.git("checkout", "-q", "main", cwd=self.dir)
        self.other_file()
        self.git("merge", "-q", "-s", "ours", "-m", "merge", "draft", cwd=self.dir)
        merge = self.git("rev-parse", "HEAD", cwd=self.dir).strip()
        self.git("branch", "-D", "draft", cwd=self.dir)
        self.assertEqual(self.again(), self.expected(earlierLayouts=[merge, two, one]))

    def test_git_replace_hides_no_commit(self):
        one, two = self.layout("a"), self.layout("b")
        self.other_file()
        self.git("replace", "--graft", "HEAD", cwd=self.dir)            # the newest commit without a parent
        self.assertEqual(self.git("rev-list", "--count", "HEAD", cwd=self.dir), "1\n")
        listed = self.again()["earlierLayouts"]
        self.assertEqual([commit for commit in listed if commit in (one, two)], [two, one])

    def test_grafts_hide_no_commit(self):
        """Contract 12.64: `--no-replace-objects` does not switch `.git/info/grafts` off."""
        one, two = self.layout("a"), self.layout("b")
        head = self.other_file()
        (self.dir / ".git" / "info" / "grafts").write_text(f"{head}\n")     # the newest commit without a parent
        self.assertEqual(self.git("rev-list", "--count", "HEAD", cwd=self.dir), "1\n")
        self.assertEqual(self.again(), self.expected(earlierLayouts=[two, one]))

    def test_a_history_that_cannot_be_read_stops_before_the_room(self):
        self.layout("a")
        self.rooms.rooms.clear()
        before, calls = self.registry.read_bytes(), len(self.gateway.requests)
        for command in ("rev-list", "ls-tree"):
            with self.subTest(command=command):
                git = self.tmp / f"git-{command}"
                git.write_text(f'#!/bin/sh\ncase " $* " in *" {command} "*) echo "fatal: broken" >&2; exit 128;; esac\n'
                               'exec git "$@"\n')
                git.chmod(0o755)
                self.assertEqual(
                    self.fails("idea", "add", "--client", "acme", "--slug", "inventory",
                               env={"ISSUE_FLOW_GIT_BIN": str(git)}),
                    f"projects.py: the earlier plans cannot be read; the planning folder {self.dir} is in place, "
                    "run the same command again\n")
                self.assertEqual(self.registry.read_bytes(), before)
                self.assertEqual((len(self.gateway.requests), self.rooms.rooms), (calls, {}))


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
            "lastActivity": None, "waitingForOperator": False, "lastMessageAt": iso(2), "unwoken": []})
        self.assertIs(out["state"]["roomGone"], False)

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
        self.assertIs(out["state"]["roomGone"], True)          # groups.list does not list it: gone, no warning
        self.assertNotIn("warning", out)
        self.assertEqual((out["process"]["waitingOn"], out["process"]["action"]), ("you", "restart"))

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
        self.assertEqual([i["state"]["roomGone"] for i in out["ideas"]], [False, True])
        self.assertNotIn("warning", out)               # a gone room is not a warning
        self.gateway.stop()
        out = self.ok("idea", "list", "--state")
        self.assertIn("other", out["warning"])         # an unreachable gateway is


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
                         [(2, "user", idea_message("Go.")), (3, "if-pm", "One."), (5, "if-product", "Two."), (6, "user", "Three.")])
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
                            and c["full"] == ["-p", "default", "gateway", "tickets", "--serve"]
                            for c in calls), calls)


# ---- contract 12.8: the planning process ------------------------------------------------------

def question(qid, subject="Tenancy", text="Who is the first buyer?", blocking=False, options=None, **extra):
    q = {"id": qid, "subject": subject, "text": text, "why": "It decides the design.", "blocking": blocking,
         "options": [{"key": "a", "text": "An MSP with several customers", "recommended": True, "because": "One design"},
                     {"key": "b", "text": "A single business"}] if options is None else options,
         "status": "open"}
    q.update(extra)
    return q


def answered(qid, option="a", text=None, **extra):
    return question(qid, status="answered", answer={"option": option, "text": text, "at": "2026-12-06T10:00:00Z"}, **extra)


REVIEW_TAIL = ("@pm do this: 1. Record the decisions in the plan files. 2. Open the review: @mention only the members whose "
               "area an answer touches, and name the answers. The team may take several rounds while a round gathers "
               "facts or produces questions for the operator: say what each further round is for, and stop when a "
               "round brings nothing new. 3. Close the review: update the plan files; add to questions.json each new "
               "question that the operator must decide, as many as the answers raise, and mark as blocking only those "
               "without which a plan cannot be written; a point the team can decide itself becomes an assumption with "
               "your choice, in open-questions.md. 4. Post one "
               "closing message of at most 200 words: what was decided, what changed, then every open question in "
               "full under the questions heading.")
PLAN_TEXT = ("[Planning process: stage Plan]\nThe operator asked for the plan. {k} open questions were closed as "
             "assumptions (questions.json, status \"assumed\").\n\n@pm do this: 1. Finish the spec package and "
             "docs/specs/repositories.json from the decisions. List every assumption under \"Assumptions to approve\" in "
             "spec.md. 2. Ask each member once, by @mention, for objections that block the plan: one reply each, no new "
             "features. 3. Fix them, set the spec status to review, render spec.html and post the digest in at most 300 "
             "words: goals, the repositories with their features, the assumptions, what is out of scope. End with: "
             "\"Approve the plan on the Projects page, or tell me what to change.\"")
APPROVED_TEXT = ("[Planning process: stage Approved]\nThe operator approved the plan at commit {sha}. @pm do this: set the spec "
                 "status to approved, commit, and confirm in one line. No other member replies.")
QUEUE_TEXT = ("[Planning process: question queue]\n@pm do this: write every open question for the operator to questions.json in "
              "the format of the skill's Team mode, blocking questions first, commit, and confirm with the count in one "
              "line. No other member replies.")


class ProcessBase(Base):
    def setUp(self):
        super().setUp()
        self.add("inventory", "acme", "--name", "Inventory system", "--kickoff", "Go.",
                 "--members", "if-pm,if-product,if-architect,if-architect-2")    # no challenger: the messages of 12.8 and 12.13
        self.room = self.room_id()
        self.dir = self.folder()

    def queue(self, *questions, commit=True, raw=None):
        text = raw if raw is not None else json.dumps({"version": 1, "questions": list(questions)}, indent=2) + "\n"
        (self.dir / "questions.json").write_text(text)
        if commit:
            self.git("add", "questions.json", cwd=self.dir)
            self.git("commit", "-q", "-m", "queue", cwd=self.dir)

    def spec(self, status="review", repositories=True):
        specs = self.dir / "docs" / "specs"
        specs.mkdir(parents=True, exist_ok=True)
        (specs / "spec.md").write_text(f"---\nname: X\nstatus: {status}\n---\n# X\n")
        if repositories:
            (specs / "repositories.json").write_text(json.dumps({"repositories": [{"name": "api"}]}))
        self.git("add", "docs", cwd=self.dir)
        self.git("commit", "-q", "-m", "spec", cwd=self.dir)

    def stage(self, **fields):
        data = self.read_registry()
        data["ideas"][0].update(fields)
        self.registry.write_text(json.dumps(data))

    def process(self):
        return self.ok("idea", "show", "--slug", "inventory")["process"]

    def entry(self):
        return self.read_registry()["ideas"][0]

    def answers(self, *items, note=None, name="answers.json"):
        path = self.tmp / name
        path.write_text(json.dumps({"answers": list(items), "note": note}))
        return str(path)

    def last_message(self):
        return self.rooms.rooms[self.room]["events"][-1]

    def commits(self):
        return self.git("log", "--format=%s", cwd=self.dir).splitlines()


class QueueValidationTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.module = load("projects_queue_check", SCRIPT)

    def check(self, *questions, version=1, raw=None):
        return self.module.parse_queue(raw if raw is not None else json.dumps({"version": version, "questions": list(questions)}))

    def bad(self, text, *questions, **kw):
        data, problem = self.check(*questions, **kw)
        self.assertIsNone(data)
        self.assertIn(text, problem)

    def test_a_valid_queue_with_unknown_keys_is_kept(self):
        q = question("Q12", blocking=True, extra="kept")
        q["options"][0]["more"] = 1
        data, problem = self.check(q, answered("Q3"), question("Q4", options=[]), dict(question("Q5"), status="withdrawn", answer={}))
        self.assertIsNone(problem)
        self.assertEqual(data["questions"][0]["extra"], "kept")
        self.assertEqual(data["questions"][0]["options"][0]["more"], 1)

    def test_the_file_level_rules(self):
        self.bad("not valid JSON", raw="{nope")
        self.bad("not a JSON object", raw="[]")
        self.bad("version", version=2)
        self.bad("version", raw=json.dumps({"version": True, "questions": []}))
        self.bad("questions must be a list", raw=json.dumps({"version": 1}))
        self.check(*[question(f"Q{n}") for n in range(1, 201)])
        data, _ = self.check(*[question(f"Q{n}") for n in range(1, 201)])
        self.assertEqual(len(data["questions"]), 200)
        self.bad("at most 200", *[question(f"Q{n}") for n in range(1, 202)])
        self.bad("is not an object", "text")

    def test_id_rules(self):
        for ok in ("Q0", "Q1234"):
            self.assertIsNotNone(self.check(question(ok))[0])
        for bad in ("Q", "Q12345", "q1", "Q1a", "X1", "Q1\n", 5, None):
            with self.subTest(id=bad):
                self.bad("id", question(bad))
        self.bad("used twice", question("Q1"), question("Q1"))

    def test_text_subject_why_blocking_rules(self):
        self.assertIsNotNone(self.check(question("Q1", text="t" * 400, subject="s" * 40, why="w" * 1000))[0])
        self.assertIsNotNone(self.check(question("Q1", why=""))[0])
        self.bad("text", question("Q1", text=""))
        self.bad("text", question("Q1", text="t" * 401))
        self.bad("text", question("Q1", text=5))
        self.bad("subject", question("Q1", subject=""))
        self.bad("subject", question("Q1", subject="s" * 41))
        self.bad("why must be at most 1000", question("Q1", why="w" * 1001))
        self.bad("why", question("Q1", why=3))
        self.bad("blocking", question("Q1", blocking="yes"))
        self.bad("blocking", {k: v for k, v in question("Q1").items() if k != "blocking"})

    def test_option_rules(self):
        opts = lambda n: [{"key": "abcdefg"[i], "text": "t"} for i in range(n)]
        self.assertIsNotNone(self.check(question("Q1", options=opts(6)))[0])
        self.bad("at most 6", question("Q1", options=opts(7)))
        self.bad("options", question("Q1", options="a"))
        self.bad("not an object", question("Q1", options=["a"]))
        for key in ("A", "ab", "", "1", None):
            with self.subTest(key=key):
                self.bad("option key", question("Q1", options=[{"key": key, "text": "t"}]))
        self.bad("twice", question("Q1", options=[{"key": "a", "text": "t"}, {"key": "a", "text": "u"}]))
        self.bad("option a needs text", question("Q1", options=[{"key": "a", "text": ""}]))
        self.bad("option a needs text: 1 to 1000", question("Q1", options=[{"key": "a", "text": "t" * 1001}]))
        self.assertIsNotNone(self.check(question("Q1", options=[{"key": "a", "text": "t" * 1000, "because": "b" * 1000}]))[0])
        self.bad("because must be at most 1000", question("Q1", options=[{"key": "a", "text": "t", "because": "b" * 1001}]))
        self.bad("recommended", question("Q1", options=[{"key": "a", "text": "t", "recommended": "yes"}]))
        self.bad("more than one recommended", question("Q1", options=[{"key": "a", "text": "t", "recommended": True},
                                                                      {"key": "b", "text": "t", "recommended": True}]))

    def test_status_and_answer_rules(self):
        self.bad("status", question("Q1", status="done"))
        self.bad("needs an answer object", question("Q1", status="answered"))
        self.bad("needs an answer object", question("Q1", status="assumed", answer="x"))
        self.assertIsNotNone(self.check(question("Q1", status="open"))[0])


class ProcessTests(ProcessBase):
    def test_no_file_is_publish(self):
        self.assertEqual(self.process(), {"stage": "idea", "round": 0, "waitingOn": "you", "action": "publish",
                                          "openQuestions": 0, "blockingOpen": 0,
                                          "queueProblem": "there is no questions.json in the planning folder"})

    def test_an_invalid_file_is_publish_with_the_reason_and_is_never_repaired(self):
        self.queue(raw="{broken")
        process = self.process()
        self.assertEqual(process["action"], "publish")
        self.assertIn("not valid JSON", process["queueProblem"])
        self.assertEqual((self.dir / "questions.json").read_text(), "{broken")
        self.queue(question("Q1", subject=""))
        self.assertIn("Q1 needs subject", self.process()["queueProblem"])

    def test_open_questions_are_clarifications_and_answer(self):
        self.stage(stage="review", round=2)
        self.queue(question("Q1", blocking=True), question("Q2", blocking=True), question("Q3"), answered("Q4"))
        self.assertEqual(self.process(), {"stage": "clarifications", "round": 2, "waitingOn": "you", "action": "answer",
                                          "openQuestions": 3, "blockingOpen": 2, "queueProblem": None})

    def test_no_blocking_question_open_can_plan(self):
        self.queue(question("Q1"))
        process = self.process()
        self.assertEqual((process["action"], process["blockingOpen"], process["canPlan"]), ("answer", 0, True))

    def test_no_open_question_is_review_and_plan(self):
        self.queue(answered("Q1"), question("Q2", status="withdrawn", answer={}))
        self.assertEqual(self.process(), {"stage": "review", "round": 0, "waitingOn": "you", "action": "plan",
                                          "openQuestions": 0, "blockingOpen": 0, "queueProblem": None})

    def test_a_working_room_waits_for_the_team_with_the_stored_stage(self):
        self.queue(question("Q1"))
        self.stage(stage="review", round=3)
        self.rooms.status["working"] = True
        process = self.process()
        self.assertEqual((process["stage"], process["round"], process["waitingOn"], process["action"]),
                         ("review", 3, "team", "wait"))

    def test_the_working_file_wins_over_the_commit_and_the_commit_is_the_fallback(self):
        self.queue(question("Q1"))
        self.queue(answered("Q1"), commit=False)            # newer on disk, not committed
        self.assertEqual(self.process()["action"], "plan")
        (self.dir / "questions.json").unlink()               # the committed file is read again
        self.assertEqual(self.process()["action"], "answer")

    def test_plan_stage(self):
        self.stage(stage="plan")
        self.assertEqual((self.process()["action"], self.process()["waitingOn"]), ("none", "nobody"))
        self.spec("review", repositories=False)
        self.assertEqual(self.process()["action"], "none")
        self.spec("draft")
        self.assertEqual(self.process()["action"], "none")
        self.spec("review")
        process = self.process()
        self.assertEqual((process["stage"], process["waitingOn"], process["action"]), ("plan", "you", "approve"))

    def test_plan_stage_with_open_questions_asks_for_answers(self):
        """Contract 12.13: the plan raised questions; they come before the approval and the stage stays."""
        self.stage(stage="plan", round=3)
        self.spec("review")
        self.queue(question("Q1", blocking=True), question("Q2"))
        process = self.process()
        self.assertEqual((process["stage"], process["waitingOn"], process["action"], process["openQuestions"]),
                         ("plan", "you", "answer", 2))
        self.assertNotIn("canPlan", process)
        self.rooms.status["working"] = True
        self.assertEqual(self.process()["action"], "wait")

    def test_plan_stage_with_a_queue_that_cannot_be_read_says_so(self):
        """Contract 12.16: one entry that breaks the format hid every open question, and the page showed nothing to do."""
        self.stage(stage="plan", round=8)
        self.spec("review")
        self.queue(answered("Q87", why="w" * 1001), question("Q127", blocking=True), question("Q128"))
        process = self.process()
        self.assertEqual((process["stage"], process["waitingOn"], process["action"], process["openQuestions"]),
                         ("plan", "you", "publish", 0), "before the approval: the plan may have questions")
        self.assertEqual(process["queueProblem"], "questions.json: Q87 why must be at most 1000 characters")
        self.rooms.status["working"] = True
        self.assertEqual(self.process()["action"], "wait")
        self.rooms.status["working"] = False
        self.queue(raw="{nope")
        self.assertEqual(self.process()["action"], "publish")
        self.queue(answered("Q87", why="w" * 1000), question("Q127", blocking=True), question("Q128"))
        self.assertEqual((self.process()["action"], self.process()["openQuestions"]), ("answer", 2), "what the lead wrote on 2026-12-24 is read")

    def test_plan_stage_without_a_queue_file_is_as_before(self):
        self.stage(stage="plan")
        self.spec("review")
        self.assertEqual(self.process()["action"], "approve")

    def test_approved_stage(self):
        self.stage(stage="approved", status="approved")
        process = self.process()
        self.assertEqual((process["stage"], process["waitingOn"], process["action"]), ("approved", "you", "hand-off"))

    def test_unreadable_room_keeps_stage_and_round_and_the_warning(self):
        self.stage(stage="review", round=4)
        self.gateway.stop()
        out = self.ok("idea", "show", "--slug", "inventory")
        self.assertIn("warning", out)
        self.assertEqual((out["process"]["stage"], out["process"]["round"], out["process"]["action"]), ("review", 4, "none"))
        self.assertIs(out["state"]["roomGone"], False)

    def test_an_entry_without_stage_and_round_reads_as_idea_and_0(self):
        data = self.read_registry()
        del data["ideas"][0]["stage"], data["ideas"][0]["round"]
        self.registry.write_text(json.dumps(data))
        self.assertEqual(self.process()["stage"], "idea")
        self.assertEqual(self.process()["round"], 0)


class QuestionsTests(ProcessBase):
    def test_paused_is_added_when_the_last_activity_after_the_operator_is_bounded_and_nothing_else_changes(self):
        self.queue(question("Q1", blocking=True))
        plain = self.process()
        self.assertNotIn("paused", plain)
        self.rooms.member_says(self.room, "if-pm", "Working.")
        self.rooms.activity(self.room, "bounded", "max_rounds")
        process = self.process()
        self.assertIs(process.pop("paused"), True)
        self.assertEqual(process, plain)                                  # stage, action and counts as before
        self.assertIs(self.ok("idea", "questions", "--slug", "inventory")["process"]["paused"], True)
        # each stage keeps its action
        self.stage(stage="approved")
        self.assertEqual({k: self.process()[k] for k in ("action", "paused")}, {"action": "hand-off", "paused": True})
        self.stage(stage="review")
        # working: not paused, the team is waited for
        self.rooms.status["working"] = True
        process = self.process()
        self.assertEqual((process["action"], "paused" in process), ("wait", False))
        self.rooms.status["working"] = False
        # settled activity, or an operator message after the bounded one: not paused
        self.rooms.user_says(self.room, "Continue.")
        self.assertNotIn("paused", self.process())
        self.rooms.activity(self.room, "settled", "silent_round")
        self.assertNotIn("paused", self.process())

    def test_paused_is_absent_when_the_room_cannot_be_read(self):
        self.rooms.activity(self.room, "bounded", "max_rounds")
        del self.rooms.rooms[self.room]
        self.assertNotIn("paused", self.process())

    def test_open_questions_blocking_first_then_by_number(self):
        self.queue(question("Q12"), question("Q2", blocking=True), question("Q10", blocking=True), question("Q3"),
                   answered("Q1"), answered("Q4"), question("Q5", status="assumed", answer={"option": None}))
        out = self.ok("idea", "questions", "--slug", "inventory")
        self.assertEqual([q["id"] for q in out["questions"]], ["Q2", "Q10", "Q3", "Q12"])
        self.assertEqual((out["slug"], out["answered"], out["problem"]), ("inventory", 2, None))
        self.assertEqual(out["process"]["action"], "answer")
        self.assertEqual(out["questions"][0]["options"][0]["recommended"], True)

    def test_a_problem_is_reported(self):
        out = self.ok("idea", "questions", "--slug", "inventory")
        self.assertEqual((out["questions"], out["answered"], out["process"]["action"]),
                         ([], 0, "publish"))
        self.assertIn("no questions.json", out["problem"])

    def test_reading_while_the_team_works_is_allowed_and_says_wait(self):
        self.queue(question("Q1"))
        self.rooms.status["working"] = True
        self.assertEqual(self.ok("idea", "questions", "--slug", "inventory")["process"]["action"], "wait")

    def test_unknown_slug(self):
        self.fails("idea", "questions", "--slug", "nope", text="no idea with slug")

    def test_request_posts_the_queue_message_and_every_request_is_a_message(self):
        out = self.ok("idea", "questions", "--slug", "inventory", "--request")
        self.assertEqual(out, {"slug": "inventory", "seq": 3})
        event = self.last_message()
        self.assertEqual((event["kind"], event["payload"]), ("message.user", {"thread_id": "main", "text": QUEUE_TEXT}))
        self.assertEqual(self.ok("idea", "questions", "--slug", "inventory", "--request")["seq"], 4)
        self.assertEqual(self.entry().get("stage"), "idea")

    def test_request_names_what_is_wrong_with_the_file(self):
        """Contract 12.16."""
        self.queue(answered("Q87", why="w" * 1001), question("Q127"))
        self.ok("idea", "questions", "--slug", "inventory", "--request")
        self.assertEqual(self.last_message()["payload"]["text"], QUEUE_TEXT + "\nThe file in the planning folder is not valid now: "
                         "questions.json: Q87 why must be at most 1000 characters. Correct that and every other entry that "
                         "breaks the format; change no answer.")
        self.queue(question("Q1"))
        self.ok("idea", "questions", "--slug", "inventory", "--request")
        self.assertEqual(self.last_message()["payload"]["text"], QUEUE_TEXT, "a valid file: the request as before")

    def test_request_refuses_while_the_team_works(self):
        self.rooms.status["working"] = True
        self.fails("idea", "questions", "--slug", "inventory", "--request", text="the team is still working")
        self.assertEqual(self.rooms.kinds(self.room).count("message.user"), 1)


class AnswerTests(ProcessBase):
    def setUp(self):
        super().setUp()
        self.queue(question("Q1", blocking=True, text="Who is the first buyer?"), question("Q2", subject="Billing", text="Invoice how?",
                   options=[{"key": "a", "text": "Monthly"}, {"key": "b", "text": "Yearly"}]), question("Q3"))

    def review(self, number, sha, lines, note=None):
        return (f"[Planning process: stage Review, round {number}]\nThe operator answered {len(lines)} questions. The answers "
                f"are in questions.json (commit {sha}):\n\n" + "\n".join(lines) + "\n"
                + (f"Note from the operator: {note}\n" if note else "") + "\n" + REVIEW_TAIL)

    def test_answers_in_the_stage_plan_ask_for_a_revision_and_keep_the_stage(self):
        """Contract 12.13."""
        self.stage(stage="plan", round=4)
        path = self.answers({"id": "Q1", "option": "a", "text": None}, note="Keep it small.")
        out = self.ok("idea", "answer", "--slug", "inventory", "--answers-file", path)
        sha = self.git("rev-parse", "HEAD", cwd=self.dir).strip()
        self.assertEqual((out["round"], out["answered"], out["commit"]), (5, 1, sha))
        self.assertEqual((self.entry()["stage"], self.entry()["round"]), ("plan", 5))
        text = self.last_message()["payload"]["text"]
        self.assertEqual(text, "[Planning process: stage Plan, revision round 5]\nThe operator answered 1 questions about the "
                         f"plan. The answers are in questions.json (commit {sha}):\n\n"
                         "Q1 Who is the first buyer?: (a) An MSP with several customers\n"
                         "Note from the operator: Keep it small.\n\n"
                         "@pm do this: 1. Record the decisions and revise the spec package and docs/specs/repositories.json. "
                         "2. Ask by @mention only the members whose area an answer touches, for objections that block the "
                         "plan: one reply each. 3. Add to questions.json each new question that the operator must decide, "
                         "and commit; a point the team can decide itself becomes an assumption under \"Assumptions to "
                         "approve\" in spec.md. 4. While a question is open, leave the spec status at draft and post every "
                         "open question in full. When none is open, set the spec status to review, render spec.html and "
                         "post what changed in at most 200 words. End with: \"Approve the plan on the Projects page, or "
                         "tell me what to change.\"")
        self.assertEqual(re.findall(r"@[A-Za-z0-9][A-Za-z0-9._:-]*", text), ["@pm", "@mention"], "the lead alone is named")
        self.stage(stage="approved", status="approved")
        self.fails("idea", "answer", "--slug", "inventory", "--answers-file", self.answers({"id": "Q2", "option": "a", "text": None}))

    def test_answer_steps_and_the_exact_message(self):
        before = self.git("rev-parse", "HEAD", cwd=self.dir).strip()
        path = self.answers({"id": "Q1", "option": "a", "text": None}, {"id": "Q2", "option": "b", "text": "Only for big accounts."},
                            {"id": "Q3", "option": None, "text": "Not\nsure."}, note="Thanks.")
        out = self.ok("idea", "answer", "--slug", "inventory", "--answers-file", path)
        sha = self.git("rev-parse", "HEAD", cwd=self.dir).strip()
        self.assertNotEqual(sha, before)
        self.assertEqual(out, {"slug": "inventory", "round": 1, "answered": 3, "commit": sha, "seq": 3})
        self.assertEqual(self.commits()[0], "answers: round 1")
        self.assertEqual(self.git("status", "--porcelain", cwd=self.dir), "")
        self.assertEqual(self.git("log", "-1", "--format=%an <%ae>", cwd=self.dir).strip(), "T <t@example.com>")
        self.assertEqual(self.git("show", "--stat", "--format=", "HEAD", cwd=self.dir).split()[0], "questions.json")
        stored = {q["id"]: q for q in json.loads((self.dir / "questions.json").read_text())["questions"]}
        self.assertEqual({k: (v["status"], v["answer"]["option"], v["answer"]["text"]) for k, v in stored.items()},
                         {"Q1": ("answered", "a", None), "Q2": ("answered", "b", "Only for big accounts."),
                          "Q3": ("answered", None, "Not\nsure.")})
        self.assertRegex(stored["Q1"]["answer"]["at"], r"^\d{4}-\d\d-\d\dT\d\d:\d\d:\d\dZ$")
        self.assertEqual(stored["Q1"]["why"], "It decides the design.")
        lines = ['Q1 Who is the first buyer?: (a) An MSP with several customers',
                 'Q2 Invoice how?: (b) Yearly | "Only for big accounts."',
                 'Q3 Who is the first buyer?: "Not sure."']
        event = self.last_message()
        self.assertEqual(event["payload"], {"thread_id": "main", "text": self.review(1, sha, lines, "Thanks.")})
        self.assertEqual(self.entry()["stage"], "review")
        self.assertEqual(self.entry()["round"], 1)
        self.assertEqual(self.process()["action"], "plan")

    def test_partial_answers_leave_the_others_open_and_a_second_round_counts(self):
        out = self.ok("idea", "answer", "--slug", "inventory", "--answers-file", self.answers({"id": "Q2", "option": "a", "text": None}))
        self.assertEqual((out["round"], out["answered"]), (1, 1))
        text = self.last_message()["payload"]["text"]
        self.assertIn("answered 1 questions", text)
        self.assertNotIn("Note from the operator", text)
        self.assertEqual(self.process()["openQuestions"], 2)
        out = self.ok("idea", "answer", "--slug", "inventory", "--answers-file", self.answers({"id": "Q1", "option": "b", "text": None}, name="b.json"))
        self.assertEqual(out["round"], 2)
        self.assertEqual(self.commits()[:2], ["answers: round 2", "answers: round 1"])
        self.assertTrue(self.last_message()["payload"]["text"].startswith("[Planning process: stage Review, round 2]\n"))

    def test_a_failed_post_leaves_the_file_committed_and_a_second_run_posts_without_answering_twice(self):
        path = self.answers({"id": "Q1", "option": "a", "text": None}, {"id": "Q3", "option": None, "text": "x"}, note="n")
        self.rooms.fail["groups.send"] = 1
        err = self.fails("idea", "answer", "--slug", "inventory", "--answers-file", path, text=["committed", "run the same command again"])
        self.assertEqual(self.commits()[0], "answers: round 1")
        self.assertEqual(self.rooms.kinds(self.room).count("message.user"), 1)
        self.assertEqual(self.entry()["stage"], "idea")
        out = self.ok("idea", "answer", "--slug", "inventory", "--answers-file", path)
        self.assertEqual(self.commits().count("answers: round 1"), 1)
        self.assertEqual((out["round"], out["answered"]), (1, 2))
        self.assertEqual(out["commit"], self.git("rev-parse", "HEAD", cwd=self.dir).strip())
        self.assertEqual(self.rooms.kinds(self.room).count("message.user"), 2)
        self.assertEqual(self.entry()["round"], 1)
        # submitted a third time: nothing is open any more
        self.fails("idea", "answer", "--slug", "inventory", "--answers-file", path, text="nothing to answer")
        self.assertEqual(self.entry()["round"], 1)

    def test_a_lost_reply_is_one_message(self):
        path = self.answers({"id": "Q1", "option": "a", "text": None})
        self.rooms.lost["groups.send"] = 1
        self.fails("idea", "answer", "--slug", "inventory", "--answers-file", path, text="committed")
        self.ok("idea", "answer", "--slug", "inventory", "--answers-file", path)
        self.assertEqual(self.rooms.kinds(self.room).count("message.user"), 2)       # the kickoff and one review

    def test_the_message_is_cut_at_8000_characters_in_the_answer_list(self):
        many = [question(f"Q{n}", text="t" * 400, options=[]) for n in range(1, 11)]
        self.queue(*many)
        items = [{"id": q["id"], "option": None, "text": "a" * 2000} for q in many]
        note = "n" * 4000
        out = self.ok("idea", "answer", "--slug", "inventory", "--answers-file", self.answers(*items, note=note))
        text = self.last_message()["payload"]["text"]
        self.assertLessEqual(len(text), 8000)
        self.assertEqual(out["answered"], 10)
        shown = [l for l in text.splitlines() if re.match(r"^Q\d+ ", l)]
        self.assertTrue(0 < len(shown) < 10)
        self.assertIn(f"({10 - len(shown)} more: see questions.json)\nNote from the operator: {note}\n\n@pm do this:", text)
        self.assertIn("answered 10 questions", text)
        # the file holds all of them
        stored = json.loads((self.dir / "questions.json").read_text())["questions"]
        self.assertEqual([q["status"] for q in stored], ["answered"] * 10)

    def test_a_long_question_text_is_cut_at_80_characters(self):
        self.queue(question("Q1", text="x" * 79 + "yz" + "w" * 10, options=[]))
        self.ok("idea", "answer", "--slug", "inventory", "--answers-file", self.answers({"id": "Q1", "option": None, "text": "T"}))
        self.assertIn('\nQ1 ' + "x" * 79 + 'y: "T"\n', self.last_message()["payload"]["text"])

    def test_refusals_change_nothing(self):
        head = self.git("rev-parse", "HEAD", cwd=self.dir)
        good = {"id": "Q1", "option": "a", "text": None}
        cases = [
            ({"id": "Q9", "option": "a", "text": None}, "not a question"),
            ({"id": "Q1", "option": "z", "text": None}, "no option"),
            ({"id": "Q1", "option": None, "text": None}, "needs an option"),
            ({"id": "Q1", "option": None, "text": "  "}, "needs an option"),
            ({"id": "Q1", "option": None, "text": "x" * 2001}, "2000"),
            ({"id": "q1", "option": "a", "text": None}, "id"),
        ]
        for item, text in cases:
            with self.subTest(item=item):
                self.fails("idea", "answer", "--slug", "inventory", "--answers-file", self.answers(item), text=text)
        (self.tmp / "bad.json").write_text("{nope")
        self.fails("idea", "answer", "--slug", "inventory", "--answers-file", str(self.tmp / "bad.json"), text="not valid")
        self.fails("idea", "answer", "--slug", "inventory", "--answers-file", str(self.tmp / "missing.json"), text="not valid")
        self.fails("idea", "answer", "--slug", "inventory", "--answers-file", self.answers(), text="1 to 200")
        self.fails("idea", "answer", "--slug", "inventory", "--answers-file", self.answers(*[{"id": f"Q{n}", "option": "a", "text": None} for n in range(1, 202)]), text="1 to 200")
        self.fails("idea", "answer", "--slug", "inventory", "--answers-file", self.answers(good, good), text="twice")
        self.fails("idea", "answer", "--slug", "inventory", "--answers-file", self.answers(good, note="n" * 4001), text="4000")
        self.fails("idea", "answer", "--slug", "nope", "--answers-file", self.answers(good), text="no idea with slug")
        self.assertEqual(self.git("rev-parse", "HEAD", cwd=self.dir), head)
        self.assertEqual(self.rooms.kinds(self.room).count("message.user"), 1)
        self.assertEqual(self.entry()["round"], 0)

    def test_refuses_while_the_team_works_and_for_a_broken_queue_and_other_stages(self):
        good = self.answers({"id": "Q1", "option": "a", "text": None})
        self.rooms.status["working"] = True
        self.fails("idea", "answer", "--slug", "inventory", "--answers-file", good, text="the team is still working")
        self.rooms.status["working"] = False
        self.queue(raw="{broken")
        self.fails("idea", "answer", "--slug", "inventory", "--answers-file", good, text="question queue has a problem")
        self.queue(question("Q1"))
        self.stage(stage="approved")            # the stage plan takes answers since contract 12.13
        self.fails("idea", "answer", "--slug", "inventory", "--answers-file", good, text="stage 'approved'")
        self.stage(stage="review", status="approved")
        self.fails("idea", "answer", "--slug", "inventory", "--answers-file", good, text="not 'planning'")
        self.assertEqual(self.rooms.kinds(self.room).count("message.user"), 1)

    def test_a_question_answered_otherwise_or_assumed_is_not_open(self):
        self.queue(answered("Q1", option="b"), question("Q2", status="assumed", answer={"option": None, "text": None}))
        self.fails("idea", "answer", "--slug", "inventory", "--answers-file", self.answers({"id": "Q1", "option": "a", "text": None}), text="Q1 is not open")
        self.fails("idea", "answer", "--slug", "inventory", "--answers-file", self.answers({"id": "Q2", "option": "a", "text": None}), text="Q2 is not open")

    def test_unreadable_room_refuses(self):
        del self.rooms.rooms[self.room]
        self.fails("idea", "answer", "--slug", "inventory", "--answers-file", self.answers({"id": "Q1", "option": "a", "text": None}),
                   text="could not be read")


class PlanTests(ProcessBase):
    def test_plan_assumes_every_open_question_commits_and_posts(self):
        self.queue(question("Q1"), question("Q2", options=[{"key": "a", "text": "x"}, {"key": "b", "text": "y"}]), answered("Q3"))
        out = self.ok("idea", "plan", "--slug", "inventory")
        self.assertEqual(out, {"slug": "inventory", "assumed": 2, "seq": 3})
        self.assertEqual(self.commits()[0], "assumptions: plan")
        stored = {q["id"]: q for q in json.loads((self.dir / "questions.json").read_text())["questions"]}
        self.assertEqual((stored["Q1"]["status"], stored["Q1"]["answer"]["option"], stored["Q1"]["answer"]["text"]), ("assumed", "a", None))
        self.assertEqual((stored["Q2"]["status"], stored["Q2"]["answer"]["option"]), ("assumed", None))
        self.assertEqual(stored["Q3"]["status"], "answered")
        self.assertEqual(self.last_message()["payload"], {"thread_id": "main", "text": PLAN_TEXT.format(k=2)})
        self.assertEqual((self.entry()["stage"], self.entry()["round"], self.entry()["status"]), ("plan", 0, "planning"))
        self.assertEqual(self.process()["stage"], "plan")

    def test_plan_with_no_open_question_makes_no_commit(self):
        self.queue(answered("Q1"))
        head = self.git("rev-parse", "HEAD", cwd=self.dir)
        self.assertEqual(self.ok("idea", "plan", "--slug", "inventory")["assumed"], 0)
        self.assertEqual(self.git("rev-parse", "HEAD", cwd=self.dir), head)
        self.assertIn("0 open questions were closed", self.last_message()["payload"]["text"])

    def test_blocking_questions_need_force(self):
        self.queue(question("Q1", blocking=True), question("Q2", blocking=True), question("Q3"))
        head = self.git("rev-parse", "HEAD", cwd=self.dir)
        self.fails("idea", "plan", "--slug", "inventory", text=["2 blocking", "--force"])
        self.assertEqual(self.git("rev-parse", "HEAD", cwd=self.dir), head)
        self.assertEqual(self.entry()["stage"], "idea")
        self.assertEqual(self.ok("idea", "plan", "--slug", "inventory", "--force")["assumed"], 3)

    def test_refusals(self):
        self.fails("idea", "plan", "--slug", "inventory", text="question queue has a problem")        # no file
        self.queue(question("Q1"))
        self.rooms.status["working"] = True
        self.fails("idea", "plan", "--slug", "inventory", text="the team is still working")
        self.rooms.status["working"] = False
        self.stage(stage="plan")
        self.fails("idea", "plan", "--slug", "inventory", text="stage 'plan'")
        self.stage(stage="approved")
        self.fails("idea", "plan", "--slug", "inventory", text="stage 'approved'")
        self.assertEqual(self.rooms.kinds(self.room).count("message.user"), 1)

    def test_a_failed_post_is_said_and_a_rerun_finishes(self):
        self.queue(question("Q1"))
        self.rooms.fail["groups.send"] = 1
        self.fails("idea", "plan", "--slug", "inventory", text=["committed", "again"])
        self.assertEqual(self.entry()["stage"], "idea")
        out = self.ok("idea", "plan", "--slug", "inventory")
        self.assertEqual(self.entry()["stage"], "plan")
        self.assertEqual(self.commits().count("assumptions: plan"), 1)
        self.assertEqual(out["assumed"], 0)


class ApproveTests(ProcessBase):
    def test_approve_posts_and_records_the_commit(self):
        self.stage(stage="plan")
        self.spec("review")
        head = self.git("rev-parse", "HEAD", cwd=self.dir).strip()
        out = self.ok("idea", "approve", "--slug", "inventory")
        self.assertEqual(out, {"slug": "inventory", "commit": head, "seq": 3})
        self.assertEqual(self.last_message()["payload"], {"thread_id": "main", "text": APPROVED_TEXT.format(sha=head)})
        self.assertEqual({k: self.entry()[k] for k in ("stage", "status", "approvedCommit")},
                         {"stage": "approved", "status": "approved", "approvedCommit": head})
        self.assertEqual(self.process()["action"], "hand-off")
        self.fails("idea", "approve", "--slug", "inventory", text="not 'planning'")      # not twice

    def test_approve_keeps_every_approved_commit_in_order(self):
        """Contract 12.59. The first entry is one of the version before: it has only `approvedCommit`."""
        self.planned()
        old = self.ok("idea", "approve", "--slug", "inventory")["commit"]
        data = self.read_registry()
        del data["ideas"][0]["approvedCommits"]
        self.registry.write_text(json.dumps(data))
        before, commits = self.entry(), [old]
        for number in (1, 2):
            self.ok("idea", "amend", "--slug", "inventory", "--text", "Change it.")
            (self.dir / "docs" / "specs" / "features" / "a.md").write_text(f"# A {number}\n")
            self.commit()
            commits.append(self.ok("idea", "approve", "--slug", "inventory")["commit"])
            self.assertEqual(self.entry(), {**before, "round": number, "approvedCommit": commits[-1],
                                            "approvedCommits": commits})
        self.assertEqual(len(set(commits)), 3)

    def test_the_first_approval_starts_the_list_and_the_same_commit_is_there_once(self):
        self.planned()
        self.assertNotIn("approvedCommits", self.entry())
        for _ in range(2):
            self.approves()
            self.assertEqual(self.entry()["approvedCommits"], [self.head()])
            self.ok("idea", "amend", "--slug", "inventory", "--text", "Change nothing.")

    def test_not_ready_and_working_are_refused(self):
        self.fails("idea", "approve", "--slug", "inventory", text="not ready for approval")
        self.stage(stage="plan")
        self.fails("idea", "approve", "--slug", "inventory", text="not ready for approval")
        self.spec("draft")
        self.fails("idea", "approve", "--slug", "inventory", text="not ready for approval")
        self.spec("review")
        self.rooms.status["working"] = True
        self.fails("idea", "approve", "--slug", "inventory", text="the team is still working")
        self.assertEqual(self.rooms.kinds(self.room).count("message.user"), 1)
        self.assertNotIn("approvedCommit", self.entry())

    def test_a_failed_post_changes_nothing(self):
        self.stage(stage="plan")
        self.spec("review")
        self.rooms.fail["groups.send"] = 1
        self.fails("idea", "approve", "--slug", "inventory", text="groups.send")
        self.assertEqual((self.entry()["stage"], self.entry()["status"]), ("plan", "planning"))
        self.ok("idea", "approve", "--slug", "inventory")

    def planned(self):
        """A plan in review with one committed feature file. Returns the folder docs/specs."""
        self.stage(stage="plan")
        specs = self.dir / "docs" / "specs"
        (specs / "features").mkdir(parents=True)
        (specs / "features" / "a.md").write_text("# A\n")
        self.spec("review", repositories=False)
        self.layout("features/a.md")
        return specs

    def layout(self, *features):
        specs = self.dir / "docs" / "specs"
        (specs / "repositories.json").write_text(json.dumps(
            {"repositories": [{"name": "api", "features": list(features)}]}))
        self.commit()

    def commit(self):
        self.git("add", "-A", cwd=self.dir)
        self.git("commit", "-q", "-m", "change", cwd=self.dir)

    def ignore(self, *patterns):
        (self.dir / ".git" / "info" / "exclude").write_text("".join(f"{p}\n" for p in patterns))

    def uncommitted(self, *paths):
        """Exit 1 with the text of 12.31; the room and the registry stay as they were."""
        room, registry = list(self.rooms.rooms[self.room]["events"]), self.registry.read_bytes()
        self.assertEqual(self.fails("idea", "approve", "--slug", "inventory"),
                         f"projects.py: the planning folder has uncommitted changes: {', '.join(paths)}\n")
        self.assertEqual((self.rooms.rooms[self.room]["events"], self.registry.read_bytes()), (room, registry))

    def approves(self):
        head = self.git("rev-parse", "HEAD", cwd=self.dir).strip()
        self.assertEqual(self.ok("idea", "approve", "--slug", "inventory")["commit"], head)
        self.assertEqual(self.entry()["approvedCommit"], head)

    def test_an_edited_file_of_the_plan_is_refused_until_its_commit(self):
        specs = self.planned()
        (specs / "features" / "a.md").write_text("# A\nmore\n")
        self.uncommitted("docs/specs/features/a.md")
        self.commit()
        self.approves()

    def test_a_new_file_that_is_not_in_git_is_refused_until_its_commit(self):
        specs = self.planned()
        (specs / "features" / "new.md").write_text("# New\n")
        self.uncommitted("docs/specs/features/new.md")
        self.layout("features/a.md", "features/new.md")
        self.approves()

    def test_a_file_of_the_layout_that_git_ignores_is_refused(self):
        specs = self.planned()
        self.ignore("docs/specs/features/c.md")
        (specs / "features" / "c.md").write_text("# C\n")
        self.layout("features/a.md", "features/c.md")
        self.uncommitted("docs/specs/features/c.md")
        self.git("add", "-f", "docs/specs/features/c.md", cwd=self.dir)
        self.git("commit", "-q", "-m", "c", cwd=self.dir)
        self.approves()

    def hide(self, flag, *names):
        """Mark files in the index, so that `git status` does not name a change of them."""
        self.git("update-index", flag, *(f"docs/specs/{name}" for name in names), cwd=self.dir)

    def test_changes_that_git_does_not_list_are_refused(self):
        """Contract 12.57: the files of the plan are compared with the commit by their content."""
        specs = self.planned()
        (specs / "pages").mkdir()
        (specs / "pages" / "costs.md").write_text("# Costs\n")
        (specs / "features" / "b.md").write_text("# B\n")
        self.layout("features/a.md", "features/b.md")
        names = ("spec.md", "repositories.json", "features/b.md", "pages/costs.md")
        for flag in ("--assume-unchanged", "--skip-worktree"):
            with self.subTest(flag=flag):
                self.hide(flag, *names)
                for name in names:
                    path = specs / name
                    before = path.read_text()
                    path.write_text(before + "\n")
                    self.assertEqual(self.git("status", "--porcelain", cwd=self.dir), "")
                    self.uncommitted(f"docs/specs/{name}")
                    path.write_text(before)
                (specs / "spec.md").write_text("---\nstatus: review\n---\nOther\n")
                (specs / "repositories.json").write_text('[{"name": "other"}]')
                self.uncommitted("docs/specs/spec.md", "docs/specs/repositories.json")
                self.hide(flag.replace("--", "--no-", 1), *names)
                self.git("checkout", "-q", "--", "docs", cwd=self.dir)
        self.approves()

    def test_a_listed_and_a_hidden_change_are_in_one_text(self):
        specs = self.planned()
        self.hide("--assume-unchanged", "features/a.md")
        (specs / "features" / "a.md").unlink()
        (specs / "new.md").write_text("x\n")
        self.uncommitted("docs/specs/new.md", "docs/specs/features/a.md")

    def test_line_ends_and_odd_names_do_not_stop_the_approval(self):
        """git can change the line ends at a commit, and it accepts names that no layout can hold."""
        specs = self.planned()
        (self.dir / ".gitattributes").write_text("* text=auto\n")
        (specs / "features" / "a.md").write_bytes(b"# A\r\nmore\r\n")
        (specs / "pages").mkdir()
        for name in (b"a\\b.md", b"caf\xe9.md"):
            with open(os.path.join(os.fsencode(specs / "pages"), name), "wb") as handle:
                handle.write(b"x\n")
        self.commit()
        self.assertEqual(self.git("show", "HEAD:docs/specs/features/a.md", cwd=self.dir), "# A\nmore\n")
        self.assertEqual(self.git("status", "--porcelain", cwd=self.dir), "")
        self.approves()

    def test_an_ignored_spec_and_layout_are_refused(self):
        self.planned()
        self.ignore("docs/specs/spec.md", "docs/specs/repositories.json")
        self.git("rm", "-q", "--cached", "docs/specs/spec.md", "docs/specs/repositories.json", cwd=self.dir)
        self.git("commit", "-q", "-m", "untrack", cwd=self.dir)
        self.uncommitted("docs/specs/spec.md", "docs/specs/repositories.json")

    def test_review_comments_ignored_files_and_outside_changes_do_not_stop_the_approval(self):
        specs = self.planned()
        comments = specs / "review-comments.md"
        comments.write_text("## c1\nstatus: open\n")
        self.commit()
        comments.write_text("")                                    # the comment was removed
        self.ignore("docs/specs/spec.html")
        (specs / "spec.html").write_text("<p>X</p>\n")
        (self.dir / "idea.md").write_text("changed\n")
        (self.dir / "notes.txt").write_text("new\n")
        self.approves()

    def test_a_new_file_of_open_review_comments_does_not_stop_the_approval(self):
        specs = self.planned()
        (specs / "review-comments.md").write_text("## c1\nstatus: open\n")
        self.approves()

    # -- a feature file that no entry names, and the refs of the approved commits (contract 12.64) --

    def unnamed(self, *files):
        """The refusal with the whole text; the room, the registry and the refs stay as they were."""
        room, registry = list(self.rooms.rooms[self.room]["events"]), self.registry.read_bytes()
        self.assertEqual(self.fails("idea", "approve", "--slug", "inventory"),
                         f"projects.py: no repository of the plan has these files: {', '.join(files)}; name each one in "
                         "docs/specs/repositories.json, or delete it\n")
        self.assertEqual((self.rooms.rooms[self.room]["events"], self.registry.read_bytes()), (room, registry))
        self.assertEqual(self.approved_refs(), {})

    def approved_refs(self):
        listed = self.git("for-each-ref", "--format=%(refname) %(objectname)", "refs/issue-flow", cwd=self.dir)
        return dict(line.split(" ") for line in listed.splitlines())

    def refs_of(self, *commits):
        return {f"refs/issue-flow/approved/{commit}": commit for commit in commits}

    def drafted(self):
        """The draft had a private entry with two feature files. Only the entry was deleted, before any approval."""
        specs = self.planned()
        for name in ("03-keys.md", "02-vault.md"):
            (specs / "features" / name).write_text("# Private\n")
        self.entries({"name": "vault", "visibility": "private", "features": ["features/03-keys.md", "features/02-vault.md"]})
        self.entries()
        self.unnamed("docs/specs/features/02-vault.md", "docs/specs/features/03-keys.md")
        return specs

    def entries(self, *more):
        (self.dir / "docs" / "specs" / "repositories.json").write_text(json.dumps(
            {"repositories": [{"name": "api", "features": ["features/a.md"]}, *more]}))
        self.commit()

    def test_feature_files_that_no_entry_names_are_refused_until_they_are_deleted(self):
        specs = self.drafted()
        (specs / "features" / "02-vault.md").unlink()
        self.commit()
        self.unnamed("docs/specs/features/03-keys.md")
        (specs / "features" / "03-keys.md").unlink()
        self.commit()
        self.approves()

    def test_feature_files_that_a_retired_entry_names_are_accepted(self):
        self.drafted()
        self.entries({"name": "vault", "visibility": "private", "retired": True,
                      "features": ["features/02-vault.md", "./features/03-keys.md"]})
        self.approves()

    def test_a_feature_file_with_a_name_that_no_layout_can_hold_is_refused(self):
        specs = self.planned()
        (specs / "features" / "deep").mkdir()
        (specs / "features" / "deep" / "a\nb\\c.md").write_text("x\n")
        (specs / "features" / "link.md").symlink_to("a.md")         # no copy holds a link
        self.commit()
        self.unnamed("docs/specs/features/deep/a b\\c.md")

    def test_each_approved_commit_gets_a_ref(self):
        specs = self.planned()
        self.approves()
        first = self.head()
        self.assertEqual(self.approved_refs(), self.refs_of(first))
        self.ok("idea", "amend", "--slug", "inventory", "--text", "Change nothing.")
        self.approves()
        self.assertEqual(self.approved_refs(), self.refs_of(first))
        # An older version wrote no refs, and its list can have a commit that the folder does not have.
        self.git("update-ref", "-d", f"refs/issue-flow/approved/{first}", cwd=self.dir)
        self.stage(approvedCommits=["0" * 40, "main", first])
        self.ok("idea", "amend", "--slug", "inventory", "--text", "Change it.")
        (specs / "features" / "a.md").write_text("# A 2\n")
        self.commit()
        self.approves()
        self.assertEqual(self.entry()["approvedCommits"], ["0" * 40, "main", first, self.head()])
        self.assertEqual(self.approved_refs(), self.refs_of(first, self.head()))
        self.ok("idea", "remove", "--slug", "inventory")
        self.assertEqual(self.approved_refs(), self.refs_of(first, self.head()))

    def test_the_ref_moves_no_branch_and_runs_no_hook(self):
        self.planned()
        head, mark = self.head(), self.tmp / "ran"
        self.git("branch", "other", "HEAD~1", cwd=self.dir)
        before = self.git("rev-parse", "other", cwd=self.dir)
        self.git("symbolic-ref", f"refs/issue-flow/approved/{head}", "refs/heads/other", cwd=self.dir)
        hook = self.dir / ".git" / "hooks" / "reference-transaction"
        hook.parent.mkdir(exist_ok=True)
        hook.write_text(f"#!/bin/sh\ntouch {mark}\n")
        hook.chmod(0o755)
        self.approves()
        self.assertFalse(mark.exists())
        self.assertEqual(self.git("rev-parse", "other", cwd=self.dir), before)
        self.assertEqual(self.approved_refs(), self.refs_of(head))

    def test_a_ref_that_cannot_be_written_stops_the_approval_before_the_post(self):
        self.planned()
        git = self.tmp / "git-without-update-ref"
        git.write_text('#!/bin/sh\ncase " $* " in *" update-ref "*) echo "fatal: broken" >&2; exit 128;; esac\n'
                       'exec git "$@"\n')
        git.chmod(0o755)
        room, registry = list(self.rooms.rooms[self.room]["events"]), self.registry.read_bytes()
        self.assertEqual(self.fails("idea", "approve", "--slug", "inventory", env={"ISSUE_FLOW_GIT_BIN": str(git)}),
                         f"projects.py: {git} -C {self.dir} failed: fatal: broken\n")
        self.assertEqual((self.rooms.rooms[self.room]["events"], self.registry.read_bytes()), (room, registry))
        (self.dir / ".git" / "refs" / "issue-flow").write_text("")          # the same with the real git
        self.fails("idea", "approve", "--slug", "inventory", text=f"git -C {self.dir} failed: ")
        self.assertEqual((self.rooms.rooms[self.room]["events"], self.registry.read_bytes()), (room, registry))
        (self.dir / ".git" / "refs" / "issue-flow").unlink()
        self.approves()

    # -- the commit that the operator read (contract 12.58) --

    def head(self):
        return self.git("rev-parse", "HEAD", cwd=self.dir).strip()

    def shown(self):
        """The `planCommit` of `idea show`; `idea list` gives the same, and both give the whole entry."""
        out = self.ok("idea", "show", "--slug", "inventory")
        commit = out["idea"]["planCommit"]
        self.assertEqual(out["idea"], {**self.entry(), "planCommit": commit})
        self.assertEqual(self.ok("idea", "list"), {"ideas": [{**self.entry(), "planCommit": commit}]})
        return commit

    def test_the_plan_commit_is_the_newest_commit_below_docs_specs(self):
        self.assertIsNone(self.shown())
        specs = self.planned()
        plan = self.head()
        self.assertEqual(self.shown(), plan)
        self.queue()                                                # questions.json alone
        (self.dir / "idea.md").write_text("changed\n")
        self.commit()
        self.assertNotEqual(self.head(), plan)
        self.assertEqual(self.shown(), plan)
        (specs / "features" / "a.md").write_text("# A\nmore\n")
        self.commit()
        self.assertEqual(self.shown(), self.head())
        self.assertNotIn("planCommit", self.entry(), "the registry does not store it")

    def test_an_idea_without_a_planning_folder_has_no_plan_commit(self):
        self.planned()
        self.stage(path=str(self.tmp / "gone"))
        self.assertIsNone(self.ok("idea", "show", "--slug", "inventory")["idea"]["planCommit"])
        self.assertEqual(self.ok("idea", "list"), {"ideas": [{**self.entry(), "planCommit": None}]})

    def test_the_plan_commit_that_was_read_approves(self):
        self.planned()
        plan = self.head()
        self.queue()                                                # a commit of questions.json alone after the reading
        head = self.head()
        self.assertNotEqual(head, plan)
        out = self.ok("idea", "approve", "--slug", "inventory", "--commit", plan.upper())
        self.assertEqual(out, {"slug": "inventory", "commit": head, "seq": 3})
        self.assertEqual(self.entry()["approvedCommit"], head)

    def test_an_older_plan_commit_is_refused_and_nothing_changes(self):
        specs = self.planned()
        read = self.head()
        (specs / "features" / "a.md").write_text("# A\nprivate\n")
        self.commit()
        now = self.head()
        room, registry = list(self.rooms.rooms[self.room]["events"]), self.registry.read_bytes()
        self.assertEqual(self.fails("idea", "approve", "--slug", "inventory", "--commit", read),
                         f"projects.py: the plan changed since you read it at {read[:7]}; it is at {now[:7]} now, "
                         "read it again\n")
        self.assertEqual((self.rooms.rooms[self.room]["events"], self.registry.read_bytes()), (room, registry))
        self.ok("idea", "approve", "--slug", "inventory", "--commit", now)

    def test_a_plan_commit_that_git_cannot_give_is_refused_and_nothing_changes(self):
        self.planned()
        read = self.head()
        git = self.tmp / "git-without-rev-list"
        git.write_text('#!/bin/sh\nfor word in "$@"; do\n  [ "$word" = rev-list ] && exit 128\ndone\nexec git "$@"\n')
        git.chmod(0o755)
        env = {"ISSUE_FLOW_GIT_BIN": str(git)}
        room, registry = list(self.rooms.rooms[self.room]["events"]), self.registry.read_bytes()
        self.assertEqual(self.fails("idea", "approve", "--slug", "inventory", "--commit", read, env=env),
                         f"projects.py: the commit of the plan cannot be read in {self.dir}; run the same command again\n")
        self.assertEqual((self.rooms.rooms[self.room]["events"], self.registry.read_bytes()), (room, registry))
        self.assertEqual(self.ok("idea", "approve", "--slug", "inventory", "--commit", read)["commit"], read)

    def test_a_given_commit_does_not_hide_the_files_that_git_does_not_hold(self):
        self.planned()
        read = self.head()
        self.git("rm", "-r", "-q", "--cached", "docs/specs", cwd=self.dir)
        tree = self.git("write-tree", cwd=self.dir).strip()         # a history that never had the plan
        self.git("update-ref", "HEAD", self.git("commit-tree", "-m", "no plan", tree, cwd=self.dir).strip(), cwd=self.dir)
        self.assertIsNone(self.shown())
        self.assertIn("projects.py: the planning folder has uncommitted changes: docs/specs/",
                      self.fails("idea", "approve", "--slug", "inventory", "--commit", read))

    def test_a_bad_commit_is_a_bad_argument(self):
        self.planned()
        registry = self.registry.read_bytes()
        for value in ("", "HEAD", "a" * 39, "a" * 65, "g" * 40, "a" * 40 + "\n"):
            with self.subTest(value=value):
                self.assertEqual(self.fails("idea", "approve", "--slug", "inventory", f"--commit={value}"),
                                 "projects.py: --commit is not valid: 40 to 64 hexadecimal characters\n")
        self.assertEqual(self.registry.read_bytes(), registry)
        self.assertEqual(self.rooms.kinds(self.room).count("message.user"), 1)


def amend_text(sha, text, number=1, pm="pm"):
    """The AMEND message of contract 12.33, written out here and not taken from the script."""
    return (f"[Planning process: stage Plan, amendment {number}]\n"
            f"The plan was approved at commit {sha}. The operator wants to change it:\n\n{text}\n\n"
            f"@{pm} do this: 1. Revise the spec package and docs/specs/repositories.json for this change only, and "
            "add a line to the Changelog of spec.md. 2. Ask by @mention only the members whose area the change "
            "touches, for objections that block it: one reply each. 3. Add to questions.json each new question "
            "that the operator must decide, and commit. 4. Keep the name of each repository that is there. A "
            "repository that goes away stays in repositories.json with \"retired\": true. 5. While a question is "
            "open, leave the spec status at draft and post every open question in full. When none is open, set the "
            "spec status to review, render spec.html and post what changed in at most 200 words. End with: "
            "\"Approve the plan on the Projects page, or tell me what to change.\"")


CHALLENGE_TEXT = (
    "\nChallenge round: after the other members have answered and before your closing message, post one message "
    "that mentions the challenger alone (its handle is \"challenger\") and lists each decision you are about to "
    "record, the operator's answers among them, and each change to the scope or to the repository layout. The "
    "challenger answers once. Give each challenge an outcome under \"## Challenges\" in open-questions.md: held "
    "(with the fact that defeats the challenge), changed (what changed), or a question for the operator in "
    "questions.json. After the report, your closing message has the line \"Argued against:\" and one line for each "
    "challenge with its outcome; these lines are outside the word limit.")


class AmendTests(ProcessBase):
    AMEND = ("idea", "amend", "--slug", "inventory")

    def approve(self):
        """Approve a plan; return its commit. The entry gets one project."""
        self.stage(stage="plan", round=2)
        self.spec("review")
        out = self.ok("idea", "approve", "--slug", "inventory")
        self.stage(projects=["api"])
        return out["commit"]

    def amended(self, status, members=None):
        sha = self.approve()
        if status == "handed-off":
            self.stage(status="handed-off", handedOffCommit=sha)
        if members:
            self.stage(members=members)
        before = self.entry()
        out = self.ok(*self.AMEND, "--text", "  Add a mobile app.\nKeep the API.  ")
        return sha, before, out

    def test_amend_posts_the_text_and_stores_the_four_fields(self):
        sha, before, out = self.amended("approved")
        self.assertEqual(out, {"slug": "inventory", "round": 3, "commit": sha, "seq": self.last_message()["seq"]})
        self.assertEqual(self.last_message()["payload"],
                         {"thread_id": "main", "text": amend_text(sha, "Add a mobile app.\nKeep the API.", 3)})
        self.assertEqual(self.entry(), {**before, "status": "planning", "stage": "plan", "round": 3,
                                        "amending": {"commit": sha, "handedOff": False,
                                                     "text": "Add a mobile app.\nKeep the API."}})
        self.assertEqual((self.entry()["projects"], self.entry()["approvedCommit"]), (["api"], sha))

    def test_amend_of_a_handed_off_idea_with_a_challenger(self):
        sha, before, _ = self.amended("handed-off", ["if-pm", "if-challenger"])
        self.assertEqual(self.last_message()["payload"]["text"],
                         amend_text(sha, "Add a mobile app.\nKeep the API.", 3) + CHALLENGE_TEXT)
        self.assertEqual(self.entry(), {**before, "status": "planning", "stage": "plan", "round": 3,
                                        "amending": {"commit": sha, "handedOff": True,
                                                     "text": "Add a mobile app.\nKeep the API."}})

    RESTART = ("idea", "restart", "--slug", "inventory")

    def check_restarted(self, out, before, text, **more):
        """The new room holds the AMEND message alone, and only the room of the entry changed."""
        new = self.room_id() + "-r2"
        self.assertEqual(out, {"slug": "inventory", "room": new, "roomName": before["roomName"], "roomSeq": 2,
                               "disbanded": True, "created": True, "stage": "plan", "interview": None, **more})
        self.assertEqual(self.entry(), {**before, "room": new, "roomSeq": 2})
        self.assertEqual(list(self.rooms.rooms), [new])
        self.assertEqual(self.rooms.kinds(new), ["room.context_set", "message.user"])
        self.assertEqual(self.rooms.rooms[new]["events"][-1]["payload"], {"thread_id": "main", "text": text})

    def test_a_restart_posts_the_change_into_the_new_room(self):
        sha, _, _ = self.amended("approved")
        before = self.entry()
        self.stage(notifiedSeq=9)
        self.check_restarted(self.ok(*self.RESTART), before, amend_text(sha, "Add a mobile app.\nKeep the API.", 3))

    def test_a_restart_with_a_challenger_after_an_answer_has_the_present_round(self):
        sha, _, _ = self.amended("handed-off", ["if-pm", "if-challenger"])
        self.queue(question("Q2", status="open"))
        self.ok("idea", "answer", "--slug", "inventory", "--answers-file", self.answers({"id": "Q2", "text": "Yes."}))
        before = self.entry()
        self.assertEqual((before["round"], before["stage"]), (4, "plan"))
        self.check_restarted(self.ok(*self.RESTART), before,
                             amend_text(sha, "Add a mobile app.\nKeep the API.", 4) + CHALLENGE_TEXT)

    def test_a_second_restart_after_a_failed_post_ends_the_same_way(self):
        sha, _, _ = self.amended("approved")
        before = self.entry()
        self.rooms.fail["groups.send"] = 1
        self.fails(*self.RESTART, text=["projects.py: groups.send: ", "injected failure"])
        self.assertEqual(self.entry(), before)
        self.check_restarted(self.ok(*self.RESTART), before,
                             amend_text(sha, "Add a mobile app.\nKeep the API.", 3), created=False)

    def test_a_second_restart_after_a_failed_store_posts_nothing_again(self):
        sha, _, _ = self.amended("approved")
        before, folder = self.entry(), self.registry.parent
        self.rooms.after["groups.send"] = lambda: folder.chmod(0o500)
        self.addCleanup(folder.chmod, 0o700)
        self.assertNotEqual(self.cli(*self.RESTART).returncode, 0)
        del self.rooms.after["groups.send"]
        folder.chmod(0o700)
        self.assertEqual(self.entry(), before)
        self.check_restarted(self.ok(*self.RESTART), before,
                             amend_text(sha, "Add a mobile app.\nKeep the API.", 3), created=False)

    def test_a_restart_of_an_amendment_without_its_text_starts_with_the_interview(self):
        sha, _, _ = self.amended("approved")
        old = {"commit": sha, "handedOff": False}       # an entry of the version before 12.52
        self.stage(amending=old)
        before, new = self.entry(), self.room_id() + "-r2"
        out = self.ok(*self.RESTART)
        self.assertEqual((out["stage"], out["interview"]["profile"]), ("interview", "if-interviewer"))
        self.assertEqual(self.entry(), {**before, "room": new, "roomSeq": 2, "stage": "interview", "round": 0})
        self.assertEqual(self.rooms.kinds(new), ["room.context_set"])

    def test_the_text_can_come_from_a_file_and_hold_4000_characters(self):
        sha = self.approve()
        path = self.tmp / "change.txt"
        path.write_text("x" * 4000 + "\n")
        self.ok(*self.AMEND, "--text-file", str(path))
        self.assertEqual(self.last_message()["payload"]["text"], amend_text(sha, "x" * 4000, 3))

    def test_amend_and_restart_without_an_approved_commit(self):
        """Contract 12.54: the message names no commit, and the entry keeps null."""
        self.approve()
        entry = self.entry()
        del entry["approvedCommit"]
        self.registry.write_text(json.dumps({**json.loads(self.registry.read_text()), "ideas": [entry]}))
        out = self.ok(*self.AMEND, "--text", "Add an app.")
        self.assertEqual(out, {"slug": "inventory", "round": 3, "commit": None, "seq": self.last_message()["seq"]})
        text = amend_text("x", "Add an app.", 3).replace("approved at commit x.", "approved.")
        self.assertIn("\nThe plan was approved. The operator wants to change it:\n", text)
        self.assertEqual(self.last_message()["payload"], {"thread_id": "main", "text": text})
        amended = {**entry, "status": "planning", "stage": "plan", "round": 3,
                   "amending": {"commit": None, "handedOff": False, "text": "Add an app."}}
        self.assertEqual(self.entry(), amended)
        self.check_restarted(self.ok(*self.RESTART), amended, text)

    def test_answer_and_approve_work_after_an_amendment(self):
        self.queue(question("Q1", status="open"))
        self.stage(stage="plan", round=2)
        self.spec("review")
        self.queue()
        sha = self.ok("idea", "approve", "--slug", "inventory")["commit"]
        self.ok(*self.AMEND, "--text", "Add a mobile app.")
        self.queue(question("Q2", status="open"))
        self.assertEqual(self.process(), {"stage": "plan", "round": 3, "waitingOn": "you", "action": "answer",
                                          "openQuestions": 1, "blockingOpen": 0, "queueProblem": None})
        out = self.ok("idea", "answer", "--slug", "inventory", "--answers-file",
                      self.answers({"id": "Q2", "text": "Yes."}))
        self.assertEqual((out["round"], self.entry()["stage"]), (4, "plan"))
        self.spec("draft", repositories=False)          # the lead revises the plan
        self.spec("review", repositories=False)
        head = self.git("rev-parse", "HEAD", cwd=self.dir).strip()
        self.assertNotEqual(head, sha)
        before = self.entry()
        self.assertEqual(self.ok("idea", "approve", "--slug", "inventory")["commit"], head)
        del before["amending"]
        self.assertEqual(self.entry(), {**before, "stage": "approved", "status": "approved", "approvedCommit": head,
                                        "approvedCommits": [sha, head]})

    def test_process_of_an_approved_and_of_a_handed_off_idea(self):
        self.approve()
        same = {"stage": "approved", "round": 2, "openQuestions": 0, "blockingOpen": 0,
                "queueProblem": "there is no questions.json in the planning folder"}
        self.assertEqual(self.process(), {**same, "waitingOn": "you", "action": "hand-off"})
        self.stage(status="handed-off")
        self.assertEqual(self.process(), {**same, "waitingOn": "nobody", "action": "none"})

    def refusal(self, line, *args):
        """Exit 1 with exactly `line`; the room and the registry stay as they were."""
        room, registry = list(self.rooms.rooms[self.room]["events"]), self.registry.read_bytes()
        self.assertEqual(self.fails(*(args or (*self.AMEND, "--text", "Add an app."))), f"projects.py: {line}\n")
        self.assertEqual((self.rooms.rooms[self.room]["events"], self.registry.read_bytes()), (room, registry))

    def test_each_refusal(self):
        self.refusal("idea 'inventory' is 'planning'; an amendment is for an approved plan")
        self.approve()
        self.rooms.status["working"] = True
        self.refusal("the team is still working")
        self.rooms.status["working"] = False
        for text in ("", "  \n "):
            self.refusal("the change is empty", *self.AMEND, "--text", text)
        self.refusal("the change must be 1 to 4000 characters", *self.AMEND, "--text", "x" * 4001)
        self.refusal("give --text or --text-file", *self.AMEND)
        self.refusal("give --text or --text-file, not both", *self.AMEND, "--text", "a", "--text-file", "b")

    def test_a_running_hand_off_is_refused(self):
        self.approve()
        fd = os.open(self.dir, os.O_RDONLY)
        self.addCleanup(os.close, fd)
        fcntl.flock(fd, fcntl.LOCK_EX)
        self.refusal("a hand-off of idea 'inventory' runs already")

    def test_a_failed_post_stores_nothing(self):
        self.approve()
        before = self.registry.read_bytes()
        self.rooms.fail["groups.send"] = 1
        self.fails(*self.AMEND, "--text", "Add an app.", text="groups.send")
        self.assertEqual(self.registry.read_bytes(), before)

    def test_a_second_run_after_a_failed_store_posts_nothing_again(self):
        sha = self.approve()
        before, folder = self.registry.read_bytes(), self.registry.parent
        # The message arrives, and then the registry folder takes no new file.
        self.rooms.after["groups.send"] = lambda: folder.chmod(0o500)
        self.addCleanup(folder.chmod, 0o700)
        self.assertNotEqual(self.cli(*self.AMEND, "--text", "Add an app.").returncode, 0)
        self.assertEqual(self.registry.read_bytes(), before)
        del self.rooms.after["groups.send"]
        folder.chmod(0o700)
        count = len(self.rooms.rooms[self.room]["events"])
        self.ok(*self.AMEND, "--text", "Add an app.")
        self.assertEqual(len(self.rooms.rooms[self.room]["events"]), count)
        self.assertEqual(self.last_message()["payload"]["text"], amend_text(sha, "Add an app.", 3))
        self.assertEqual(self.entry()["status"], "planning")


class ContinueTests(ProcessBase):
    def test_continue_calls_the_gateway_with_the_discussion_of_the_last_bounded_activity(self):
        self.rooms.member_says(self.room, "if-pm", "One.")
        self.rooms.activity(self.room, "settled", "silent_round")             # an earlier discussion
        self.rooms.user_says(self.room, "More.")
        self.rooms.member_says(self.room, "if-pm", "Two.")
        self.rooms.activity(self.room, "bounded", "max_rounds")
        wanted = self.rooms.rooms[self.room]["events"][-1]["payload"]["discussion_event_id"]
        before = len(self.gateway.requests)
        self.assertEqual(self.ok("idea", "continue", "--slug", "inventory"), {"slug": "inventory", "continued": True})
        self.assertEqual(self.rooms.continued, [{"room_id": self.room, "discussion_event_id": wanted}])
        self.assertEqual(self.methods()[before:], ["groups.state", "groups.log", "groups.continue"])
        self.assertEqual(self.gateway.requests[-1]["params"], {"room_id": self.room, "discussion_event_id": wanted})

    def test_the_later_of_two_bounded_activities_is_used(self):
        self.rooms.activity(self.room, "bounded", "max_rounds")
        self.rooms.activity(self.room, "bounded", "max_messages")
        self.ok("idea", "continue", "--slug", "inventory")
        self.assertEqual(self.rooms.continued[0]["discussion_event_id"],
                         self.rooms.rooms[self.room]["events"][-1]["payload"]["discussion_event_id"])

    def test_refused_when_the_state_does_not_hold(self):
        calls = lambda: [m for m in self.methods() if m == "groups.continue"]
        self.fails("idea", "continue", "--slug", "inventory", text="has not stopped")            # no activity at all
        self.rooms.activity(self.room, "settled", "silent_round")
        self.fails("idea", "continue", "--slug", "inventory", text="has not stopped")            # settled
        self.rooms.activity(self.room, "bounded", "max_rounds")
        self.rooms.user_says(self.room, "Continue.")
        self.fails("idea", "continue", "--slug", "inventory", text="has not stopped")            # answered since
        self.rooms.activity(self.room, "bounded", "max_rounds")
        self.rooms.status["working"] = True
        self.fails("idea", "continue", "--slug", "inventory", text="the team is still working")
        self.assertEqual(calls(), [])
        self.rooms.status["working"] = False
        self.fails("idea", "continue", "--slug", "nope", text="no idea with slug")
        del self.rooms.rooms[self.room]
        self.fails("idea", "continue", "--slug", "inventory", text="could not be read")
        self.assertEqual(calls(), [])

    def test_an_activity_event_without_a_discussion_id_is_refused(self):
        self.rooms.activity(self.room, "bounded", "max_rounds")
        del self.rooms.rooms[self.room]["events"][-1]["payload"]["discussion_event_id"]
        self.fails("idea", "continue", "--slug", "inventory", text="no discussion_event_id")
        self.assertEqual(self.rooms.continued, [])

    def test_a_gateway_refusal_is_an_error_line(self):
        self.rooms.activity(self.room, "bounded", "max_rounds")
        self.rooms.fail["groups.continue"] = 1
        self.fails("idea", "continue", "--slug", "inventory", text="groups.continue")
        self.assertEqual(self.ok("idea", "continue", "--slug", "inventory")["continued"], True)


class NotesProcessTests(Base):
    def test_the_notes_carry_the_process_lines_in_place_of_the_old_question_lines(self):
        self.add("inventory", "acme")
        notes = self.gateway.requests[3]["params"]["notes"]
        self.assertIn("planning folder. Approval of the plan is the operator's explicit word.", notes)
        self.assertIn("nothing new.\nProcess: Idea, then Clarifications and Review in turns, then Plan. A message that starts\n"
                      "with \"[Planning process: ...]\" starts a stage and says what to do; do that and no more.\n"
                      "The lead keeps the operator's question queue in questions.json; the operator answers on\n"
                      "the Projects page. In the room the lead ends a closing message with every open question in\n"
                      "full under the heading `## @user Questions for you (N)`. There is no clarify tool.\n"
                      "Members: speak only when @mentioned, at most 200 words each time: a fact with its source,\n"
                      "a conflict with an answer, a risk that changes the plan, or a question for the operator.\n"
                      "A member may question another member by @mention where their areas meet; the lead closes the\n"
                      "exchange. Several rounds are fine while they bring new facts or questions; then the lead closes.\n"
                      + NOTES_ADDED + "The lead keeps idea.md", notes)
        self.assertNotIn("go through @pm", notes)
        self.assertNotIn("at most 3, each with choices", notes)
        self.assertLessEqual(len(notes.encode()), 4096)

    def test_the_notes_fit_with_a_long_folder_path(self):
        module = load("projects_notes_size", SCRIPT)
        notes = module.idea_context("é" * 80, "a" * 41, Path("/" + "d" * 300), "if-pm")["notes"]
        self.assertLessEqual(len(notes.encode()), 4096)


class AddStageTests(Base):
    def test_add_without_a_kickoff_sets_stage_and_round_and_posts_nothing(self):
        entry = self.add("inventory", "acme")["idea"]
        self.assertEqual((entry["stage"], entry["round"]), ("idea", 0))
        self.assertNotIn("groups.send", self.methods())

    def test_the_idea_message_names_the_lead_of_the_room(self):
        (self.home / "profiles" / "if-lead").mkdir()
        self.ok("settings", "set", "--key", "pmProfile", "--value", "if-lead")
        self.rooms.seatable.append("if-lead")
        self.add("inventory", "acme", "--kickoff", "Words.")
        self.assertEqual(self.gateway.requests[-1]["params"]["payload"]["text"], idea_message("Words.", "lead"))


BRIEF_TEXT = (
    "[Planning process: stage Idea]\nThe operator was interviewed about the idea. The operator's words and the brief "
    "are in idea.md (commit {sha}).\n\n@pm do this: 1. Read idea.md. Do not rewrite it. 2. Restate the idea in three "
    "sentences. 3. Ask the members, by @mention, to read idea.md and to give the questions that must be answered "
    "before a plan can be written. They may gather facts first, and you may ask follow-up rounds while a round brings "
    "new facts or questions: questions and facts only, no design. The members may question each other by @mention where their areas meet. Do not ask again what idea.md answers. 4. Write the "
    "question queue to questions.json: every question the operator must decide, grouped by subject, blocking "
    "questions first. There is no limit on the count: the operator answers them in a form. 5. Close with one short "
    "message: the restated idea, then every open question in full under the questions heading. Do not write a spec "
    "yet.")
INTERVIEW_TEXT = (
    "[Planning interview: {name}]\nPlanning folder: {path}\nInterview me about this idea. Write what I say and the "
    "brief to idea.md in that folder. Do not plan, do not write a spec, do not build.")
NOT_STARTED = "the team has not started: finish the interview and start the team"


class InterviewAddTests(Base):
    def test_add_with_a_kickoff_writes_idea_md_commits_and_posts_nothing(self):
        out = self.add("inventory", "acme", "--name", "Inventory system", "--interview", "--kickoff", "A stock system.")
        folder = self.folder()
        today = datetime.date.today().isoformat()
        self.assertEqual((out["idea"]["stage"], out["idea"]["round"]), ("interview", 0))
        self.assertEqual(self.read_registry()["ideas"][0]["stage"], "interview")
        self.assertEqual(out["created"], {"folder": True, "room": True, "kickoff": False})
        self.assertEqual((folder / "idea.md").read_text(),
                         f"# Inventory system\n\n## The operator's first words ({today})\n\nA stock system.\n")
        self.assertEqual(self.git("log", "--format=%s", cwd=folder).splitlines(), ["idea: first words", "idea: start"])
        self.assertEqual(self.git("status", "--porcelain", cwd=folder), "")
        self.assertEqual(self.methods(), ["groups.capabilities", "groups.create", "groups.state", "groups.context"])
        self.assertEqual(self.rooms.kinds(self.room_id()).count("message.user"), 0)
        self.assertEqual(out["interview"], {"profile": "if-interviewer", "ideaFile": True, "brief": False,
                                            "prompt": INTERVIEW_TEXT.format(name="Inventory system", path=folder)})

    def test_add_without_a_kickoff_is_valid_and_keeps_the_start_commit_only(self):
        out = self.add("inventory", "acme", "--interview")
        folder = self.folder()
        self.assertEqual(out["idea"]["stage"], "interview")
        self.assertEqual(self.git("log", "--format=%s", cwd=folder).splitlines(), ["idea: start"])
        self.assertEqual((folder / "idea.md").read_text(), "# inventory\n\nClient: acme\n\n## The operator's words\n\n")
        self.assertNotIn("groups.send", self.methods())
        self.assertEqual(out["interview"]["prompt"], INTERVIEW_TEXT.format(name="inventory", path=folder))

    def test_the_kickoff_file_and_the_kickoff_limits_apply(self):
        (self.tmp / "k.txt").write_text("  From a file.  \n")
        self.add("inventory", "acme", "--interview", "--kickoff-file", str(self.tmp / "k.txt"))
        self.assertIn("\n\nFrom a file.\n", (self.folder() / "idea.md").read_text())
        self.fails("idea", "add", "--client", "acme", "--slug", "other", "--interview", "--kickoff", "x" * 8001,
                   text="kickoff")

    def test_a_rerun_after_a_failure_leaves_one_first_words_commit_one_room_and_one_entry(self):
        self.rooms.fail["groups.context"] = 1
        self.fails("idea", "add", "--client", "acme", "--slug", "inventory", "--interview", "--kickoff", "Words.",
                   text="run the same command again")
        self.assertFalse(self.registry.exists() and self.read_registry().get("ideas"))
        out = self.add("inventory", "acme", "--interview", "--kickoff", "Words.")
        folder = self.folder()
        self.assertEqual(self.git("log", "--format=%s", cwd=folder).splitlines(), ["idea: first words", "idea: start"])
        self.assertEqual((folder / "idea.md").read_text().count("Words."), 1)
        self.assertEqual(len(self.rooms.rooms), 1)
        self.assertEqual(len(self.read_registry()["ideas"]), 1)
        self.assertEqual(out["idea"]["stage"], "interview")
        self.assertEqual(self.rooms.kinds(self.room_id()).count("message.user"), 0)


class InterviewerProfileTests(Base):
    def test_the_interviewer_profile_is_required_for_the_interview_only(self):
        shutil.rmtree(self.home / "profiles" / "if-interviewer")
        self.add("plain-one", "acme")                                    # no interview: not needed
        before = len(self.gateway.requests)
        err = self.fails("idea", "add", "--client", "acme", "--slug", "inventory", "--interview",
                         text=["no profile directory under", "if-interviewer", "install.sh"])
        self.assertNotIn("if-product", err)
        self.assertEqual(len(self.gateway.requests), before)
        self.assertFalse(self.folder().exists())
        (self.home / "profiles" / "if-interviewer").mkdir()
        self.assertEqual(self.add("inventory", "acme", "--interview")["idea"]["stage"], "interview")

    def test_the_interviewer_is_not_a_member_and_is_not_checked_against_the_gateway(self):
        self.assertNotIn("if-interviewer", self.rooms.seatable)
        out = self.add("inventory", "acme", "--interview")
        self.assertNotIn("if-interviewer", out["idea"]["members"])
        self.assertEqual([m["member_id"] for m in self.gateway.requests[1]["params"]["members"]],
                         ["if-pm", "if-product", "if-architect", "if-architect-2", "if-challenger"])
        self.assertEqual(out["interview"]["profile"], "if-interviewer")

    def test_the_interview_profile_does_not_follow_the_pm_profile_setting(self):
        (self.home / "profiles" / "if-lead").mkdir()
        self.ok("settings", "set", "--key", "pmProfile", "--value", "if-lead")
        self.rooms.seatable.append("if-lead")
        self.add("inventory", "acme", "--interview")
        self.assertEqual(self.ok("idea", "show", "--slug", "inventory")["interview"]["profile"], "if-interviewer")
        self.assertEqual(load("projects_interviewer", SCRIPT).INTERVIEW_PROFILE, "if-interviewer")

    def test_the_second_architect_is_a_default_member_with_its_handle(self):
        module = load("projects_second_architect", SCRIPT)
        self.assertEqual(module.IDEA_OPTIONAL, ("if-product", "if-architect", "if-architect-2", "if-challenger"))
        self.assertEqual(module.IDEA_HANDLES["if-architect-2"], ("architect-2", "Architect 2"))
        self.assertEqual(module.idea_member("if-architect-2"), {"member_id": "if-architect-2", "profile": "if-architect-2",
                                                                "handle": "architect-2", "display_name": "Architect 2"})
        self.add("inventory", "acme", "--members", "if-pm,if-architect-2")
        self.assertEqual([(m["handle"], m["display_name"]) for m in self.gateway.requests[1]["params"]["members"]],
                         [("pm", "PM"), ("architect-2", "Architect 2")])


class InterviewShowTests(Base):
    def setUp(self):
        super().setUp()
        self.add("inventory", "acme", "--name", "Inventory system", "--interview")
        self.dir = self.folder()

    def show(self):
        return self.ok("idea", "show", "--slug", "inventory")

    def test_process_and_interview_object(self):
        out = self.show()
        self.assertEqual(out["process"], {"stage": "interview", "round": 0, "waitingOn": "you", "action": "interview",
                                          "openQuestions": 0, "blockingOpen": 0, "queueProblem": None})
        self.assertEqual(out["interview"], {"profile": "if-interviewer", "ideaFile": False, "brief": False,
                                            "prompt": INTERVIEW_TEXT.format(name="Inventory system", path=self.dir)})

    def test_the_process_does_not_depend_on_the_room(self):
        self.rooms.status["working"] = True
        self.assertEqual(self.show()["process"]["action"], "interview")
        self.rooms.activity(self.room_id(), "bounded", "max_rounds")
        self.rooms.status["working"] = False
        self.assertNotIn("paused", self.show()["process"])
        self.gateway.stop()
        out = self.show()
        self.assertIn("warning", out)
        self.assertEqual((out["process"]["action"], out["interview"]["profile"]), ("interview", "if-interviewer"))

    def test_the_bare_header_is_not_an_idea_and_start_is_refused(self):
        self.assertFalse(self.show()["interview"]["ideaFile"], "idea add wrote only the header")
        self.fails("idea", "start", "--slug", "inventory", text="idea.md is empty")
        with (self.dir / "idea.md").open("a") as handle:
            handle.write("We count stock.\n")
        self.assertTrue(self.show()["interview"]["ideaFile"])
        self.ok("idea", "start", "--slug", "inventory")

    def test_idea_file_and_brief_flags(self):
        (self.dir / "idea.md").write_text(" \n\n")
        self.assertEqual({k: self.show()["interview"][k] for k in ("ideaFile", "brief")}, {"ideaFile": False, "brief": False})
        (self.dir / "idea.md").write_text("# X\n\nwords\n\n## Brief\nthe brief\n")
        self.assertEqual({k: self.show()["interview"][k] for k in ("ideaFile", "brief")}, {"ideaFile": True, "brief": True})
        (self.dir / "idea.md").write_text("# X\n\n### Brief\n## Briefing\n")
        self.assertFalse(self.show()["interview"]["brief"])
        (self.dir / "idea.md").unlink()
        self.assertEqual({k: self.show()["interview"][k] for k in ("ideaFile", "brief")}, {"ideaFile": False, "brief": False})

    def test_other_stages_have_no_interview_object(self):
        self.ok("idea", "add", "--client", "acme", "--slug", "plain", "--kickoff", "Go.")
        self.assertNotIn("interview", self.ok("idea", "show", "--slug", "plain"))


class InterviewStartTests(Base):
    def setUp(self):
        super().setUp()
        self.add("inventory", "acme", "--name", "Inventory system", "--interview", "--kickoff", "A stock system.")
        self.dir, self.room = self.folder(), self.room_id()

    def start(self):
        return self.ok("idea", "start", "--slug", "inventory")

    def entry(self):
        return self.read_registry()["ideas"][0]

    def test_start_posts_the_exact_brief_message_and_sets_the_stage(self):
        (self.dir / "idea.md").write_text("# Inventory system\n\nWords.\n\n## Brief\nA brief.\n")      # not committed
        out = self.start()
        sha = self.git("rev-parse", "HEAD", cwd=self.dir).strip()
        self.assertEqual(self.git("log", "-1", "--format=%s", cwd=self.dir).strip(), "idea: brief")
        self.assertEqual(self.git("status", "--porcelain", cwd=self.dir), "")
        self.assertEqual(out, {"slug": "inventory", "commit": sha, "seq": out["seq"]})
        event = self.rooms.rooms[self.room]["events"][-1]
        self.assertEqual(event["payload"]["text"], BRIEF_TEXT.format(sha=sha))
        self.assertEqual(event["seq"], out["seq"])
        self.assertEqual((self.entry()["stage"], self.entry()["round"]), ("idea", 0))
        self.assertEqual(self.ok("idea", "show", "--slug", "inventory")["process"]["action"], "publish")
        self.assertNotIn("interview", self.ok("idea", "show", "--slug", "inventory"))

    def test_a_committed_idea_md_is_not_committed_again(self):
        before = self.git("rev-parse", "HEAD", cwd=self.dir).strip()
        out = self.start()
        self.assertEqual(out["commit"], before)
        self.assertEqual(self.git("log", "--format=%s", cwd=self.dir).splitlines(), ["idea: first words", "idea: start"])
        self.assertEqual(self.rooms.rooms[self.room]["events"][-1]["payload"]["text"], BRIEF_TEXT.format(sha=before))

    def test_the_lead_handle_follows_the_pm_profile(self):
        (self.home / "profiles" / "if-lead").mkdir()
        self.rooms.seatable.append("if-lead")
        self.ok("settings", "set", "--key", "pmProfile", "--value", "if-lead")
        self.start()
        self.assertIn("\n\n@lead do this: 1. Read idea.md.", self.rooms.rooms[self.room]["events"][-1]["payload"]["text"])

    def test_refused_outside_the_interview(self):
        self.start()
        self.fails("idea", "start", "--slug", "inventory", text="is in stage 'idea'")
        self.fails("idea", "start", "--slug", "nope", text="no idea with slug")
        self.assertEqual(self.rooms.kinds(self.room).count("message.user"), 1)

    def test_refused_while_the_room_is_working(self):
        self.rooms.status["working"] = True
        self.fails("idea", "start", "--slug", "inventory", text="the team is still working")
        self.assertEqual(self.entry()["stage"], "interview")
        self.assertEqual(self.rooms.kinds(self.room).count("message.user"), 0)

    def test_refused_when_the_room_cannot_be_read(self):
        del self.rooms.rooms[self.room]
        self.fails("idea", "start", "--slug", "inventory", text="could not be read")
        self.assertEqual(self.entry()["stage"], "interview")

    def test_refused_when_idea_md_is_absent_or_blank(self):
        for content in (None, "", "  \n\n"):
            with self.subTest(content=content):
                if content is None:
                    (self.dir / "idea.md").unlink()
                else:
                    (self.dir / "idea.md").write_text(content)
                self.fails("idea", "start", "--slug", "inventory",
                           text="idea.md is empty: hold the interview first, or write the idea into it")
                self.assertEqual(self.entry()["stage"], "interview")
        self.assertNotIn("groups.send", self.methods())

    def test_a_failed_post_keeps_the_stage_and_a_rerun_posts_once(self):
        (self.dir / "idea.md").write_text("# Inventory system\n\nMore words.\n")
        self.rooms.fail["groups.send"] = 1
        err = self.fails("idea", "start", "--slug", "inventory", text=["idea.md is committed", "run the same command again"])
        self.assertEqual(self.entry()["stage"], "interview")
        self.assertEqual(self.git("log", "-1", "--format=%s", cwd=self.dir).strip(), "idea: brief")
        out = self.start()
        self.assertEqual(self.entry()["stage"], "idea")
        self.assertEqual(self.git("log", "--format=%s", cwd=self.dir).splitlines().count("idea: brief"), 1)
        self.assertEqual(self.rooms.kinds(self.room).count("message.user"), 1)
        self.assertEqual(self.rooms.rooms[self.room]["events"][-1]["seq"], out["seq"])

    def test_a_lost_reply_is_one_message_after_the_rerun(self):
        self.rooms.lost["groups.send"] = 1
        self.fails("idea", "start", "--slug", "inventory", text="run the same command again")
        self.start()
        self.assertEqual(self.rooms.kinds(self.room).count("message.user"), 1)


class InterviewRefusalTests(Base):
    def setUp(self):
        super().setUp()
        self.add("inventory", "acme", "--interview")
        (self.tmp / "answers.json").write_text(json.dumps({"answers": [{"id": "Q1", "option": "a", "text": None}]}))

    def test_every_team_command_is_refused_in_stage_interview(self):
        before = len(self.gateway.requests)
        for args in (("questions",), ("questions", "--request"), ("answer", "--answers-file", str(self.tmp / "answers.json")),
                     ("plan",), ("plan", "--force"), ("approve",), ("continue",)):
            with self.subTest(args=args):
                self.fails("idea", args[0], "--slug", "inventory", *args[1:], text=NOT_STARTED)
        self.assertEqual(len(self.gateway.requests), before, "a refusal makes no gateway call")
        self.assertEqual(self.git("status", "--porcelain", cwd=self.folder()), "")
        self.assertEqual(self.read_registry()["ideas"][0]["stage"], "interview")

    def test_refused_even_while_the_room_is_working(self):
        self.rooms.status["working"] = True
        self.fails("idea", "plan", "--slug", "inventory", text=NOT_STARTED)

    def test_the_stage_commands_work_after_start(self):
        with (self.folder() / "idea.md").open("a") as handle:
            handle.write("A stock system.\n")
        self.ok("idea", "start", "--slug", "inventory")
        self.assertEqual(self.ok("idea", "questions", "--slug", "inventory")["process"]["action"], "publish")
        self.ok("idea", "questions", "--slug", "inventory", "--request")


class StageTextTests(unittest.TestCase):
    def test_the_constants_equal_the_contract_text(self):
        doc = (ROOT / "docs" / "phase2-contract.md").read_text(encoding="utf-8")
        module = load("projects_stage_texts", SCRIPT)

        def block(anchor):
            at = doc.index("```\n", doc.index(anchor)) + 4
            return doc[at:doc.index("\n```", at)]

        def changed(text):
            """The blocks of 12.8 and 12.9 hold the texts with the changes of 12.11.8 already."""
            return text

        self.assertEqual(module.STAGE_IDEA_MESSAGE.format(kickoff="<kickoff text>", pm="<pm>"),
                         changed(block("\nIDEA:\n")))
        review = changed(block("\nREVIEW:\n"))
        self.assertEqual(module.STAGE_REVIEW_TAIL.format(pm="<pm>"), review[review.index("\n@<pm>"):])
        self.assertEqual(module.STAGE_BRIEF_MESSAGE.format(sha="<sha>", pm="<pm>"), changed(block("IDEA-BRIEF message:")))
        self.assertEqual(module.INTERVIEW_PROMPT.format(name="<idea name>", path="<path>"),
                         block("INTERVIEW prompt (the text"))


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
                "--key", "ideas.notifyUser", "--value", NOTIFY_USER, "--key", "machineName", "--value", "box")
        self.source = f"From the planning team of {self.name}, on box\n"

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
            f"{self.source}<@{NOTIFY_USER}> **{self.name}**: the planning team is waiting for your answer\n"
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
            f"{self.source}<@{NOTIFY_USER}> **{self.name}**: the discussion is paused at its limit: say Continue\n"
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
        self.assertEqual(body["content"], (
            f"{self.source}**{self.name}**: the planning team is waiting for your answer\n"
            f"> Question? <@999> @everyone @user\nOpen Webapp > Bots > {self.name}"))
        self.assertEqual(body["allowed_mentions"], {"parse": [], "users": []})

    def test_excerpt_is_cut_at_600_characters(self):
        text = "@user " + "y" * 700
        self.rooms.member_says(self.room, "if-pm", text)
        self.notify()
        lines = self.posts()[0]["body"]["content"].splitlines()
        self.assertEqual(lines[2], "> " + text[:599] + "…")
        self.assertEqual(len(lines[2]), 602)
        self.rooms.user_says(self.room, "ok")
        self.rooms.member_says(self.room, "if-pm", "@user " + "z" * 594)                 # exactly 600: kept whole
        self.notify()
        self.assertEqual(self.posts()[1]["body"]["content"].splitlines()[2], "> @user " + "z" * 594)

    def test_message_is_at_most_1900_characters(self):
        registry = self.read_registry()
        registry["ideas"][0]["roomName"] = name = "R" * 500
        self.registry.write_text(json.dumps(registry))
        text = "@user " + "y" * 594
        self.rooms.member_says(self.room, "if-pm", text)
        self.notify()
        content = self.posts()[0]["body"]["content"]
        start = (f"From the planning team of {name}, on box\n"
                 f"<@{NOTIFY_USER}> **{name}**: the planning team is waiting for your answer\n> ")
        end = f"\nOpen Webapp > Bots > {name}"
        self.assertEqual(start + text[:1900 - len(start) - len(end) - 1] + "…" + end, content)
        self.assertEqual(1900, len(content))

    def test_at_the_limit_the_first_line_stays_whole(self):
        registry = self.read_registry()
        registry["ideas"][0]["roomName"] = name = "R" * 700         # three names are over the limit alone
        self.registry.write_text(json.dumps(registry))
        self.rooms.member_says(self.room, "if-pm", "Question? @user")
        self.notify()
        whole = (f"From the planning team of {name}, on box\n"
                 f"<@{NOTIFY_USER}> **{name}**: the planning team is waiting for your answer\n"
                 f"Open Webapp > Bots > {name}")
        self.assertEqual(whole[:1900], self.posts()[0]["body"]["content"])

    def test_without_show_place_the_first_line_names_no_machine(self):
        self.ok("settings", "set", "--key", "discord.showPlace", "--value", "false")
        for user, mention in ((NOTIFY_USER, f"<@{NOTIFY_USER}> "), ("null", "")):
            with self.subTest(user=user):
                self.ok("settings", "set", "--key", "ideas.notifyUser", "--value", user)
                self.discord.requests.clear()
                self.rooms.user_says(self.room, "Go on.")
                self.rooms.member_says(self.room, "if-pm", "Question? @user")
                self.notify()
                self.assertEqual(f"From the planning team of {self.name}\n"
                                 f"{mention}**{self.name}**: the planning team is waiting for your answer\n"
                                 f"> Question? @user\nOpen Webapp > Bots > {self.name}",
                                 self.posts()[0]["body"]["content"])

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

# ---- contract 12.11: one connection for each run, room ids, wake, restart --------------------------------------

WAKE_TEXT = ("[Planning process: wake]\n{handles} the lead named you in the message above and the room did not wake you. "
             "Answer that message now, and end your reply as the room notes say.")
RESTART_PARAGRAPH = ("\nThis room replaces an earlier room. The planning folder holds the earlier work (questions.json, "
                     "docs/specs). Read it first, keep what is still right, and do not ask the operator again what is "
                     "answered there.")
NOTES_ADDED = (
    "Positions: to disagree with a member or with an answer of the operator is not restating: say\n"
    "it, with the fact. A member that changes a position it gave names the new fact that defeats\n"
    "its earlier reason; that the operator or a member asked is not such a fact. The operator\n"
    "decides, and hears the case against first.\n"
    "Architects: when two are seated the lead names both on every architecture point; each says\n"
    "where it differs from the other, or what it checked.\n"
    "Challenger (when seated): it argues against what the room is about to record. The lead calls\n"
    "it before a closing message, and also before it writes a change to the scope or the\n"
    "repository layout that an operator message asked for; each challenge gets an outcome under\n"
    "\"## Challenges\" in open-questions.md.\n")
NOTES_TEXT = (
    "Idea: Inventory system (client acme). Planning folder: {path}\n"
    "Every turn: run `cd {path}` first. A turn starts in another directory.\n"
    "Deliverable: the spec package in docs/specs/ of that folder, and docs/specs/repositories.json\n"
    "(one entry for each repository the plan needs: name, purpose, the feature files it owns,\n"
    "what it needs from the other repositories). One repository or several: decide it from the\n"
    "idea, and give the reason.\n"
    "One writer: only @pm writes files, in that folder only, and commits each change.\n"
    "Every other member reads and comments.\n"
    "Planning only: this room writes the plan and never builds. No code, no working prototype,\n"
    "no scaffold, no repository, no install, no deploy. A mockup is a rough static sketch (HTML\n"
    "and CSS, no script): enough to show the point, not a design to build against. A wish to build or to see something working is written into the plan as a\n"
    "requirement; building starts after the hand-off. A guard blocks everything else.\n"
    "To get an answer from a member, @mention it: a member gets another turn only when it is\n"
    "@mentioned. A handle wakes a member only when a space, a comma or the end of the line follows\n"
    "it: write \"@product please\", never \"@product:\" or \"@product.\". End a finding or a question\n"
    "for the lead with a last line that holds only `@pm`. Pass when you have nothing new.\n"
    "Process: Idea, then Clarifications and Review in turns, then Plan. A message that starts\n"
    "with \"[Planning process: ...]\" starts a stage and says what to do; do that and no more.\n"
    "The lead keeps the operator's question queue in questions.json; the operator answers on\n"
    "the Projects page. In the room the lead ends a closing message with every open question in\n"
    "full under the heading `## @user Questions for you (N)`. There is no clarify tool.\n"
    "Members: speak only when @mentioned, at most 200 words each time: a fact with its source,\n"
    "a conflict with an answer, a risk that changes the plan, or a question for the operator.\n"
    "A member may question another member by @mention where their areas meet; the lead closes the\n"
    "exchange. Several rounds are fine while they bring new facts or questions; then the lead closes.\n"
    + NOTES_ADDED +
    "The lead keeps idea.md (the operator's own words) and the list of open questions in the\n"
    "planning folder. Approval of the plan is the operator's explicit word.")


class NotesTextTests(Base):
    def test_the_notes_text_whole(self):
        self.add("inventory", "acme", "--name", "Inventory system")
        self.assertEqual(self.gateway.requests[3]["params"]["notes"], NOTES_TEXT.format(path=self.folder()))

    def test_the_notes_fit_a_120_character_folder_path(self):
        module = load("projects_notes_120", SCRIPT)
        folder = Path("/" + "d" * 119)
        self.assertEqual(len(str(folder)), 120)
        notes = module.idea_context("é" * 80, "a" * 41, folder, "if-pm")["notes"]
        self.assertLessEqual(len(notes.encode()), 4096)
        self.assertLess(len(notes.encode()), 4096)       # nothing had to be shortened


class TicketRunTests(Base):
    """12.11.3: one Session for a run, and a ticket from the caller."""
    GIVEN = "given-ticket-SECRET-222"

    def cli_runs(self):
        return len(self.log.read_text().splitlines()) if self.log.exists() else 0

    def ticket_line(self, text=None):
        return text if text is not None else json.dumps({"origin": self.gateway.origin, "ticket": self.GIVEN}) + "\n"

    def test_one_ticket_and_one_connection_for_a_whole_add(self):
        self.add("inventory", "acme", "--kickoff", "Go.")
        self.assertEqual(self.cli_runs(), 1)
        self.assertEqual(len(self.gateway.upgrades), 1)
        self.assertEqual(self.methods(), ["groups.capabilities", "groups.create", "groups.state", "groups.context",
                                          "groups.send"])

    def test_one_ticket_and_one_connection_for_show_with_a_log_over_two_pages(self):
        self.add("inventory", "acme", "--kickoff", "Go.")
        for n in range(4):
            self.rooms.member_says(self.room_id(), "if-pm", f"m{n}")
        self.rooms.page = 2
        before_runs, before_ups = self.cli_runs(), len(self.gateway.upgrades)
        self.ok("idea", "show", "--slug", "inventory")
        self.assertEqual((self.cli_runs() - before_runs, len(self.gateway.upgrades) - before_ups), (1, 1))
        self.assertGreaterEqual(self.methods().count("groups.log"), 3)

    def test_a_command_without_a_gateway_call_opens_nothing(self):
        self.add("inventory", "acme")
        runs, ups = self.cli_runs(), len(self.gateway.upgrades)
        self.ok("idea", "list")
        self.ok("list")
        self.assertEqual((self.cli_runs(), len(self.gateway.upgrades)), (runs, ups))
        self.ok("idea", "list", "--state")
        self.assertEqual((self.cli_runs(), len(self.gateway.upgrades)), (runs + 1, ups + 1))

    def test_ticket_stdin_is_used_and_no_cli_runs(self):
        self.add("inventory", "acme")
        self.gateway.accepted.add(self.GIVEN)
        runs = self.cli_runs()
        r = self.cli("idea", "show", "--slug", "inventory", before=("--ticket-stdin",), stdin=self.ticket_line())
        self.assertEqual((r.returncode, r.stderr), (0, ""), r.stdout)
        self.assertIsNotNone(json.loads(r.stdout)["state"]["room"])
        self.assertEqual(self.cli_runs(), runs)
        self.assertEqual(self.gateway.upgrades[-1]["headers"]["sec-websocket-protocol"],
                         f"hermes-gateway-v1, hermes-gateway-ticket.{self.GIVEN}")
        for text in (r.stdout, r.stderr, self.log.read_text() if self.log.exists() else ""):
            self.assertNotIn(self.GIVEN, text)

    def test_ticket_stdin_after_the_command_words_works_too(self):
        self.add("inventory", "acme")
        self.gateway.accepted.add(self.GIVEN)
        runs = self.cli_runs()
        r = self.cli("idea", "show", "--slug", "inventory", "--ticket-stdin", stdin=self.ticket_line())
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(self.cli_runs(), runs)

    def test_a_malformed_ticket_line_is_ignored_without_a_message(self):
        self.add("inventory", "acme")
        runs = self.cli_runs()
        lines = ["", "\n", "not json\n", "[1]\n", '{"origin": "x"}\n', '{"ticket": "x"}\n',
                 '{"origin": 5, "ticket": "t"}\n', '{"origin": "", "ticket": "t"}\n', '{"origin": "x", "ticket": ""}\n']
        for text in lines:
            with self.subTest(text=text):
                r = self.cli("idea", "show", "--slug", "inventory", before=("--ticket-stdin",), stdin=text)
                self.assertEqual((r.returncode, r.stderr), (0, ""), r.stdout)
                self.assertIsNotNone(json.loads(r.stdout)["state"]["room"])
        self.assertEqual(self.cli_runs() - runs, len(lines))      # each took its own ticket from the CLI

    def test_without_the_option_stdin_is_not_read(self):
        self.add("inventory", "acme")
        self.gateway.accepted.add(self.GIVEN)
        runs = self.cli_runs()
        r = self.cli("idea", "show", "--slug", "inventory", stdin=self.ticket_line())
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(self.cli_runs(), runs + 1)

    def test_a_refused_ticket_from_the_caller_falls_back_to_the_cli(self):
        self.add("inventory", "acme")
        runs = self.cli_runs()
        r = self.cli("idea", "show", "--slug", "inventory", before=("--ticket-stdin",), stdin=self.ticket_line())
        self.assertEqual((r.returncode, r.stderr), (0, ""), r.stdout)
        self.assertIsNotNone(json.loads(r.stdout)["state"]["room"])
        self.assertEqual(self.cli_runs(), runs + 1)
        self.assertNotIn(self.GIVEN, r.stdout)

    def test_a_ticket_from_the_caller_serves_a_whole_add(self):
        self.gateway.accepted.add(self.GIVEN)
        r = self.cli("idea", "add", "--client", "acme", "--slug", "inventory", "--kickoff", "Go.",
                     before=("--ticket-stdin",), stdin=self.ticket_line())
        self.assertEqual((r.returncode, r.stderr), (0, ""), r.stdout)
        self.assertEqual(self.cli_runs(), 0)
        self.assertEqual(len(self.gateway.upgrades), 1)


class RoomSequenceTests(Base):
    def test_ids_of_the_sequence(self):
        module = load("projects_room_ids", SCRIPT)
        self.assertEqual([module.idea_room_id("acme", "inv", n) for n in (1, 2, 3)],
                         ["ifp-idea-acme-inv", "ifp-idea-acme-inv-r2", "ifp-idea-acme-inv-r3"])
        self.assertEqual([module.idea_seq_of(e) for e in ({}, {"roomSeq": 0}, {"roomSeq": "2"}, {"roomSeq": True},
                                                          {"roomSeq": 3})], [1, 1, 1, 1, 3])

    def test_add_stores_room_seq_1(self):
        self.assertEqual(self.add()["idea"]["roomSeq"], 1)
        self.assertEqual(self.read_registry()["ideas"][0]["roomSeq"], 1)

    def test_add_after_a_retired_id_takes_the_next_one(self):
        self.rooms.retired.add(self.room_id())
        out = self.add("inventory", "acme", "--kickoff", "Go.")
        entry = out["idea"]
        self.assertEqual((entry["room"], entry["roomSeq"]), ("ifp-idea-acme-inventory-r2", 2))
        self.assertTrue(out["created"]["room"])
        self.assertEqual(self.methods()[:5], ["groups.capabilities", "groups.create", "groups.list", "groups.create",
                                             "groups.state"])
        self.assertEqual(list(self.rooms.rooms), ["ifp-idea-acme-inventory-r2"])
        self.assertEqual(self.rooms.rooms["ifp-idea-acme-inventory-r2"]["room"]["name"], "acme / inventory planning")
        self.assertEqual(self.read_registry()["ideas"][0]["room"], "ifp-idea-acme-inventory-r2")
        self.assertEqual(self.rooms.kinds("ifp-idea-acme-inventory-r2"), ["room.context_set", "message.user"])
        # a rerun finds the same room and the entry
        self.assertEqual(self.ok("idea", "show", "--slug", "inventory")["state"]["room"]["latestSeq"], 2)

    def test_eight_retired_ids_fail(self):
        module = load("projects_room_ids2", SCRIPT)
        self.rooms.retired.update(module.idea_room_id("acme", "inventory", n) for n in range(1, 9))
        err = self.fails("idea", "add", "--client", "acme", "--slug", "inventory",
                         text=["no free room id after ifp-idea-acme-inventory-r8", str(self.folder())])
        self.assertEqual(self.methods().count("groups.create"), 8)
        self.assertEqual(self.methods().count("groups.list"), 8)
        self.assertNotIn("ideas", self.read_registry() if self.registry.exists() else {})
        self.assertTrue((self.folder() / "idea.md").is_file())
        self.rooms.retired.discard("ifp-idea-acme-inventory-r5")
        self.assertEqual(self.add()["idea"]["room"], "ifp-idea-acme-inventory-r5")      # a rerun goes on from 1

    def test_a_4001_for_a_listed_room_fails_with_the_error(self):
        self.rooms.raise_next["groups.create"] = [GatewayError(4001, "invalid_params", "invalid_params")]
        self.rooms.rooms[self.room_id()] = {"room": {"room_id": self.room_id(), "name": "x", "members": []},
                                            "context": {}, "events": []}
        self.fails("idea", "add", "--client", "acme", "--slug", "inventory", text=["groups.create", "invalid_params"])
        self.assertEqual(self.methods().count("groups.create"), 1)

    def test_any_other_error_fails_without_a_list(self):
        self.rooms.fail["groups.create"] = 1
        self.fails("idea", "add", "--client", "acme", "--slug", "inventory", text=["groups.create", "injected failure"])
        self.assertNotIn("groups.list", self.methods())

    def test_a_list_that_cannot_be_read_fails_with_the_create_error(self):
        self.rooms.retired.add(self.room_id())
        self.rooms.fail["groups.list"] = 1
        self.fails("idea", "add", "--client", "acme", "--slug", "inventory", text=["groups.create", "invalid_params"])
        self.assertEqual(self.methods().count("groups.create"), 1)

    def test_the_list_is_read_on_every_page(self):
        self.rooms.list_page = 1
        for n in range(3):
            self.rooms.rooms[f"other-{n}"] = {"room": {"room_id": f"other-{n}", "name": "o", "members": []},
                                              "context": {}, "events": []}
        self.rooms.retired.add(self.room_id())
        self.add()
        # the retired id is not on any of the 3 pages: the next id is taken
        self.assertEqual(self.read_registry()["ideas"][0]["roomSeq"], 2)
        self.assertEqual(self.methods().count("groups.list"), 3)
        listed = [r["params"] for r in self.gateway.requests if r["method"] == "groups.list"]
        self.assertEqual(listed, [{}, {"offset": 1}, {"offset": 2}])


class RoomGoneTests(Base):
    def setUp(self):
        super().setUp()
        self.add("inventory", "acme", "--name", "Inventory system", "--kickoff", "Go.")
        self.room = self.room_id()

    def show(self):
        return self.ok("idea", "show", "--slug", "inventory")

    def test_a_room_that_is_not_listed_is_gone(self):
        del self.rooms.rooms[self.room]
        out = self.show()
        self.assertEqual((out["state"]["room"], out["state"]["roomGone"]), (None, True))
        self.assertNotIn("warning", out)
        self.assertEqual(self.methods()[-2:], ["groups.state", "groups.list"])
        self.assertEqual(out["process"], {"stage": "idea", "round": 0, "waitingOn": "you", "action": "restart",
                                          "openQuestions": 0, "blockingOpen": 0,
                                          "queueProblem": "there is no questions.json in the planning folder"})

    def test_a_disbanded_room_is_gone(self):
        self.rooms.disband({"room_id": self.room})
        out = self.show()
        self.assertEqual((out["state"]["roomGone"], out["process"]["action"]), (True, "restart"))

    def test_gone_is_decided_by_the_list_and_not_by_an_error_text(self):
        # the same error text as a gone room, but the list holds the room: not gone, a warning
        self.rooms.raise_next["groups.state"] = [GatewayError(4001, "permission_denied", "permission_denied")]
        out = self.show()
        self.assertIs(out["state"]["roomGone"], False)
        self.assertIn("could not be read", out["warning"])
        self.assertNotEqual(out["process"]["action"], "restart")
        # an error text that says nothing about a missing room, and a list without the room: gone
        del self.rooms.rooms[self.room]
        self.rooms.raise_next["groups.state"] = [GatewayError(5000, "boom")]
        out = self.show()
        self.assertIs(out["state"]["roomGone"], True)
        self.assertNotIn("warning", out)

    def test_a_list_that_cannot_be_read_is_not_gone(self):
        del self.rooms.rooms[self.room]
        self.rooms.fail["groups.list"] = 1
        out = self.show()
        self.assertIs(out["state"]["roomGone"], False)
        self.assertIn("could not be read", out["warning"])
        self.assertEqual(out["process"]["action"], "none")

    def test_the_room_is_looked_for_on_every_page_of_the_list(self):
        for n in range(3):
            self.rooms.rooms[f"other-{n}"] = {"room": {"room_id": f"other-{n}", "name": "o", "members": []},
                                              "context": {}, "events": []}
        self.rooms.list_page = 1
        self.rooms.rooms = {**{k: v for k, v in self.rooms.rooms.items() if k != self.room},
                            self.room: self.rooms.rooms[self.room]}               # the room is on the last page
        self.rooms.raise_next["groups.state"] = [GatewayError(5000, "boom")]
        out = self.show()
        self.assertIs(out["state"]["roomGone"], False)
        self.assertEqual(self.methods().count("groups.list"), 4)

    def test_gone_in_every_stage_and_the_stage_is_kept(self):
        for stage in ("interview", "idea", "clarifications", "review", "plan", "approved"):
            with self.subTest(stage=stage):
                data = self.read_registry()
                data["ideas"][0].update(stage=stage, round=3)
                self.registry.write_text(json.dumps(data))
                self.rooms.rooms.pop(self.room, None)
                out = self.show()
                self.assertTrue(out["state"]["roomGone"])
                self.assertEqual((out["process"]["stage"], out["process"]["round"], out["process"]["waitingOn"],
                                  out["process"]["action"]), (stage, 0 if stage == "interview" else 3, "you", "restart"))
                self.assertEqual("interview" in out, stage == "interview")

    def test_list_state_gives_the_same_state(self):
        del self.rooms.rooms[self.room]
        out = self.ok("idea", "list", "--state")
        self.assertEqual(out["ideas"][0]["state"]["roomGone"], True)
        self.assertIsNone(out["ideas"][0]["state"]["room"])
        self.assertNotIn("warning", out)

    def test_notify_skips_a_gone_room_with_its_warning_as_before(self):
        del self.rooms.rooms[self.room]
        self.env.update(DISCORD_BOT_TOKEN=TOKEN)
        self.ok("settings", "set", "--key", "ideas.notifyChannel", "--value", NOTIFY_CHANNEL)
        out = self.ok("idea", "notify", "--dry-run")
        self.assertEqual([i["slug"] for i in out["skipped"]], ["inventory"])
        self.assertIn("does not know this room", out["skipped"][0]["warning"])
        self.assertNotIn("groups.list", self.methods())


class UnwokenTests(Base):
    def setUp(self):
        super().setUp()
        self.add("inventory", "acme", "--name", "Inventory system", "--kickoff", "Go.")
        self.room = self.room_id()

    def lead(self, text, settle=True):
        self.rooms.member_says(self.room, "if-pm", text)
        if settle:
            self.rooms.activity(self.room, "settled", "silent_round")

    def show(self):
        return self.ok("idea", "show", "--slug", "inventory")

    def unwoken(self):
        return self.show()["state"]["room"]["unwoken"]

    def test_each_trailing_character(self):
        for tail in (":", ".", "-", "_", "::", ".-", "._:-"):
            with self.subTest(tail=tail):
                self.setUp_room()
                self.lead(f"Asking @product{tail} what do you think?")
                self.assertEqual(self.unwoken(), ["product"])

    def setUp_room(self):
        self.rooms.rooms[self.room]["events"][:] = self.rooms.rooms[self.room]["events"][:2]

    def test_a_real_mention_is_not_unwoken(self):
        for text in ("@product please look", "@product, please", "(@product)", "ask @product", "@product\nnext line",
                     "@PRODUCT please", "@all: everyone", "@everyone. all", "no mention at all", "mail a@product.com",
                     "@productx: other word", "@product.x"):
            with self.subTest(text=text):
                self.setUp_room()
                self.lead(text)
                self.assertEqual(self.unwoken(), [], text)

    def test_case_is_folded_and_the_list_follows_the_member_order(self):
        self.lead("@Architect-2: a. @PRODUCT. b. @architect_ c. @product: again. @pm: self. @ux: not a member.")
        self.assertEqual(self.unwoken(), ["product", "architect", "architect-2"])

    def test_the_author_is_not_unwoken(self):
        self.rooms.member_says(self.room, "if-product", "Note to self @product: and to @pm: too")
        self.rooms.activity(self.room, "settled", "silent_round")
        self.assertEqual(self.unwoken(), ["pm"])

    def test_a_member_that_posted_afterwards_is_not_unwoken(self):
        self.lead("@product: look", settle=False)
        self.rooms.member_says(self.room, "if-product", "I looked anyway.")
        self.rooms.activity(self.room, "settled", "silent_round")
        self.assertEqual(self.unwoken(), [])
        self.rooms.member_says(self.room, "if-pm", "@architect: and you")
        self.rooms.activity(self.room, "settled", "silent_round")
        self.assertEqual(self.unwoken(), ["architect"])

    def test_only_the_last_member_message_counts(self):
        self.lead("@product: look", settle=False)
        self.lead("Thanks.")
        self.assertEqual(self.unwoken(), [])

    def test_only_after_the_last_operator_message(self):
        self.lead("@product: look")
        self.rooms.user_says(self.room, "Go on.")
        self.rooms.activity(self.room, "settled", "silent_round")
        self.assertEqual(self.unwoken(), [])

    def test_empty_while_the_room_works_or_is_not_settled(self):
        self.lead("@product: look")
        self.assertEqual(self.unwoken(), ["product"])
        self.rooms.status["working"] = True
        self.assertEqual(self.unwoken(), [])
        self.rooms.status["working"] = False
        self.rooms.activity(self.room, "bounded", "max_rounds")
        self.assertEqual(self.unwoken(), [])
        data = self.rooms.rooms[self.room]["events"]
        data.pop()                                              # no activity at all: not settled
        data.pop()
        self.lead("@product: look", settle=False)
        self.assertEqual(self.unwoken(), [])

    def stage(self, **fields):
        data = self.read_registry()
        data["ideas"][0].update(fields)
        self.registry.write_text(json.dumps(data))

    def test_the_process_asks_for_a_wake_in_four_stages(self):
        self.lead("@product: look")
        questions = json.dumps({"version": 1, "questions": [
            {"id": "Q1", "subject": "S", "text": "T?", "blocking": False, "options": [], "status": "open"}]})
        (self.folder() / "questions.json").write_text(questions)
        for stage in ("idea", "clarifications", "review", "plan"):
            with self.subTest(stage=stage):
                self.stage(stage=stage)
                process = self.show()["process"]
                self.assertEqual((process["waitingOn"], process["action"]), ("you", "wake"))
                self.assertNotIn("canPlan", process)
                self.assertEqual(process["openQuestions"], 1)
        for stage in ("approved", "interview"):
            with self.subTest(stage=stage):
                self.stage(stage=stage)
                self.assertNotEqual(self.show()["process"]["action"], "wake")
        self.stage(stage="idea")
        (self.folder() / "questions.json").unlink()
        self.assertEqual(self.show()["process"]["action"], "wake")        # it replaces `publish`
        self.rooms.status["working"] = True
        self.assertEqual(self.show()["process"]["action"], "wait")

    def test_wake_replaces_approve_and_plan(self):
        self.stage(stage="plan")
        specs = self.folder() / "docs" / "specs"
        specs.mkdir(parents=True)
        (specs / "spec.md").write_text("---\nstatus: review\n---\n# X\n")
        (specs / "repositories.json").write_text(json.dumps({"repositories": [{"name": "api"}]}))
        self.lead("Done.")
        self.assertEqual(self.show()["process"]["action"], "approve")
        self.lead("@product: one more")
        self.assertEqual(self.show()["process"]["action"], "wake")

    def test_list_state_has_the_same_unwoken(self):
        self.lead("@product: look")
        out = self.ok("idea", "list", "--state")
        self.assertEqual(out["ideas"][0]["state"]["room"]["unwoken"], ["product"])


class UnwokenNotifyTests(Base):
    def setUp(self):
        super().setUp()
        self.discord = FakeDiscord()
        self.addCleanup(self.discord.stop)
        self.env.update(DISCORD_BOT_TOKEN=TOKEN, ISSUE_FLOW_DISCORD_API=self.discord.url)
        self.add("inventory", "acme", "--name", "Inventory system", "--kickoff", "Go.")
        self.room = self.room_id()
        self.ok("settings", "set", "--key", "ideas.notifyChannel", "--value", NOTIFY_CHANNEL, "--key", "machineName", "--value",
                "box")

    def test_notify_names_the_unwoken_reason(self):
        self.rooms.member_says(self.room, "if-pm", "@product: please look")
        self.rooms.activity(self.room, "settled", "silent_round")
        out = self.ok("idea", "notify")
        self.assertEqual(out["notified"], ["inventory"])
        (post,) = [r for r in self.discord.requests if r["method"] == "POST"]
        self.assertEqual(post["body"]["content"], (
            "From the planning team of acme / Inventory system planning, on box\n"
            "**acme / Inventory system planning**: the lead named members that the room did not wake: use "
            "\"Wake the team\" on the Projects page\n> @product: please look\n"
            "Open Webapp > Bots > acme / Inventory system planning"))

    def test_waiting_comes_before_unwoken_and_unwoken_before_pending(self):
        module = load("projects_reasons", SCRIPT)
        room = {"working": False, "waitingForOperator": True, "unwoken": ["product"], "pendingActions": 1,
                "lastActivity": "settled"}
        self.assertEqual(module.idea_needs_operator(room), "waiting")
        room["waitingForOperator"] = False
        self.assertEqual(module.idea_needs_operator(room), "unwoken")
        room["unwoken"] = []
        self.assertEqual(module.idea_needs_operator(room), "pending")
        self.assertIsNone(module.idea_needs_operator(dict(room, pendingActions=0)))
        self.assertIsNone(module.idea_needs_operator(dict(room, unwoken=["product"], working=True)))


class WakeTests(Base):
    def setUp(self):
        super().setUp()
        self.add("inventory", "acme", "--name", "Inventory system", "--kickoff", "Go.")
        self.room = self.room_id()

    def lead(self, text):
        self.rooms.member_says(self.room, "if-pm", text)
        self.rooms.activity(self.room, "settled", "silent_round")

    def wake(self):
        return self.ok("idea", "wake", "--slug", "inventory")

    def sends(self):
        return [r for r in self.gateway.requests if r["method"] == "groups.send"]

    def test_wake_posts_the_exact_text(self):
        self.lead("@architect: and @product. what do you think? @pm: end")
        before = len(self.sends())
        out = self.wake()
        self.assertEqual(out, {"slug": "inventory", "woken": ["product", "architect"], "seq": out["seq"]})
        event = self.rooms.rooms[self.room]["events"][-1]
        self.assertEqual(event["seq"], out["seq"])
        self.assertEqual(event["kind"], "message.user")
        self.assertEqual(event["payload"], {"thread_id": "main",
                                            "text": WAKE_TEXT.format(handles="@product @architect")})
        self.assertEqual(len(self.sends()), before + 1)
        # no other handle: the lead would get a turn beside the members
        self.assertEqual(re.findall(r"@[A-Za-z0-9._:-]+", event["payload"]["text"]), ["@product", "@architect"])

    def test_the_event_id_comes_from_the_room_the_word_wake_and_the_latest_seq(self):
        self.lead("@product: look")
        latest = len(self.rooms.rooms[self.room]["events"])
        self.wake()
        module = load("projects_wake_id", SCRIPT)
        self.assertEqual(self.sends()[-1]["params"]["event_id"], module.idea_event_id(self.room, "wake", str(latest)))

    def test_a_repeat_with_the_same_latest_seq_is_the_same_event(self):
        self.lead("@product: look")
        self.wake()
        first = self.sends()[-1]["params"]["event_id"]
        self.rooms.rooms[self.room]["events"].pop()                 # the room as it was before the message
        self.wake()
        self.assertEqual(self.sends()[-1]["params"]["event_id"], first)

    def test_a_lost_reply_is_one_message(self):
        self.lead("@product: look")
        self.rooms.lost["groups.send"] = 1
        self.fails("idea", "wake", "--slug", "inventory", text="groups.send")
        users = self.rooms.kinds(self.room).count("message.user")
        # the message arrived: the operator side is newer than the lead's message, so nobody is left to wake
        self.fails("idea", "wake", "--slug", "inventory", text="no member waits to be woken")
        self.assertEqual(self.rooms.kinds(self.room).count("message.user"), users)

    def test_refusals(self):
        self.fails("idea", "wake", "--slug", "inventory", text="no member waits to be woken")
        self.lead("@product: look")
        self.rooms.status["working"] = True
        self.fails("idea", "wake", "--slug", "inventory", text="the team is still working")
        self.rooms.status["working"] = False
        self.fails("idea", "wake", "--slug", "nope", text="no idea with slug")
        for stage in ("interview",):
            data = self.read_registry()
            data["ideas"][0]["stage"] = stage
            self.registry.write_text(json.dumps(data))
            self.fails("idea", "wake", "--slug", "inventory", text=NOT_STARTED)
        data = self.read_registry()
        data["ideas"][0].update(stage="idea", status="approved")
        self.registry.write_text(json.dumps(data))
        self.fails("idea", "wake", "--slug", "inventory", text="not 'planning'")
        data["ideas"][0]["status"] = "planning"
        self.registry.write_text(json.dumps(data))
        del self.rooms.rooms[self.room]
        self.fails("idea", "wake", "--slug", "inventory", text="could not be read")
        self.assertEqual(self.sends().__len__(), 1)                 # only the kickoff was ever sent

    def test_wake_makes_every_call_on_one_connection(self):
        self.lead("@product: look")
        before = len(self.gateway.upgrades)
        self.wake()
        self.assertEqual(len(self.gateway.upgrades) - before, 1)


class RestartTests(Base):
    def setUp(self):
        super().setUp()
        self.add("inventory", "acme", "--name", "Inventory system", "--kickoff", "Go.")
        self.room = self.room_id()
        self.new = self.room_id() + "-r2"

    def restart(self):
        return self.ok("idea", "restart", "--slug", "inventory")

    def entry(self):
        return self.read_registry()["ideas"][0]

    def stage(self, **fields):
        data = self.read_registry()
        data["ideas"][0].update(fields)
        self.registry.write_text(json.dumps(data))

    def test_every_step_and_the_output(self):
        self.stage(stage="review", round=3, notifiedSeq=9)
        folder_before = self.git("status", "--porcelain", "-uall", cwd=self.folder()), self.git("rev-parse", "HEAD", cwd=self.folder())
        before = len(self.gateway.requests)
        upgrades = len(self.gateway.upgrades)
        out = self.restart()
        self.assertEqual(out, {"slug": "inventory", "room": self.new, "roomName": "acme / Inventory system planning",
                               "roomSeq": 2, "disbanded": True, "created": True, "stage": "interview",
                               "interview": {"profile": "if-interviewer", "ideaFile": False, "brief": False,
                                             "prompt": INTERVIEW_TEXT.format(name="Inventory system", path=self.folder())}})
        self.assertEqual([r["method"] for r in self.gateway.requests[before:]],
                         ["groups.disband", "groups.capabilities", "groups.create", "groups.state", "groups.context"])
        self.assertEqual(len(self.gateway.upgrades) - upgrades, 1)
        disband, _, create, _, context = (r["params"] for r in self.gateway.requests[before:])
        self.assertEqual(disband, {"room_id": self.room})
        self.assertEqual((create["room_id"], create["name"]), (self.new, "acme / Inventory system planning"))
        self.assertEqual([m["profile"] for m in create["members"]], ["if-pm", "if-product", "if-architect", "if-architect-2", "if-challenger"])
        self.assertEqual(context["room_id"], self.new)
        self.assertEqual(context["notes"], NOTES_TEXT.format(path=self.folder()))
        self.assertEqual((context["routing"], context["lead_member_id"]), ("lead", "if-pm"))
        self.assertEqual(list(self.rooms.rooms), [self.new])
        self.assertEqual(self.rooms.kinds(self.new), ["room.context_set"])          # no message is sent
        entry = self.entry()
        self.assertEqual((entry["room"], entry["roomSeq"], entry["stage"], entry["round"]), (self.new, 2, "interview", 0))
        self.assertNotIn("notifiedSeq", entry)
        self.assertEqual((entry["status"], entry["roomName"], entry["name"]), ("planning", "acme / Inventory system planning",
                                                                               "Inventory system"))
        self.assertEqual(folder_before, (self.git("status", "--porcelain", "-uall", cwd=self.folder()),
                                         self.git("rev-parse", "HEAD", cwd=self.folder())))

    def test_every_stage_and_while_the_team_works(self):
        for n, stage in enumerate(("interview", "idea", "clarifications", "review", "plan"), 2):
            with self.subTest(stage=stage):
                self.stage(stage=stage, round=4)
                self.rooms.status["working"] = stage == "review"
                out = self.restart()
                self.assertEqual((out["roomSeq"], out["stage"]), (n, "interview"))
                self.assertEqual(self.entry()["round"], 0)
                self.assertEqual(list(self.rooms.rooms), [self.room_id() + f"-r{n}"])

    def test_refused_unless_planning(self):
        for status in ("approved", "handed-off"):
            self.stage(status=status)
            self.fails("idea", "restart", "--slug", "inventory", text=f"not 'planning'")
        self.fails("idea", "restart", "--slug", "nope", text="no idea with slug")
        self.assertNotIn("groups.disband", self.methods())

    def test_a_gone_room_is_not_an_error(self):
        del self.rooms.rooms[self.room]
        out = self.restart()
        self.assertEqual((out["disbanded"], out["created"], out["roomSeq"]), (False, True, 2))
        self.assertEqual(self.methods().count("groups.list"), 1)

    def test_a_disband_that_fails_for_a_listed_room_stops_the_run(self):
        self.rooms.fail["groups.disband"] = 1
        self.fails("idea", "restart", "--slug", "inventory", text=["groups.disband", "injected failure"])
        self.assertEqual(self.entry()["room"], self.room)
        self.assertEqual(self.methods().count("groups.create"), 1)          # the one of `idea add`
        self.rooms.fail["groups.disband"] = 1
        self.rooms.fail["groups.list"] = 1                         # a list that cannot be read is an error too
        self.fails("idea", "restart", "--slug", "inventory", text="groups.disband")
        self.assertEqual(self.entry()["roomSeq"], 1)

    def test_a_member_the_gateway_does_not_serve(self):
        self.rooms.seatable.remove("if-architect")
        self.fails("idea", "restart", "--slug", "inventory",
                   text=["the gateway does not serve the profile(s) if-architect", "profile rescan or a restart"])
        self.assertEqual(self.entry()["room"], self.room)
        self.assertEqual(self.methods().count("groups.create"), 1)

    def test_a_rerun_after_a_stop_before_the_registry_is_written(self):
        self.rooms.fail["groups.context"] = 1
        self.fails("idea", "restart", "--slug", "inventory", text="groups.context")
        entry = self.entry()
        self.assertEqual((entry["room"], entry["roomSeq"], entry["stage"]), (self.room, 1, "idea"))
        self.assertEqual(list(self.rooms.rooms), [self.new])           # the old room is gone, the new one exists
        out = self.restart()
        self.assertEqual((out["room"], out["roomSeq"], out["created"], out["disbanded"]), (self.new, 2, False, True))
        self.assertEqual(list(self.rooms.rooms), [self.new])
        self.assertEqual(self.rooms.kinds(self.new), ["room.context_set"])      # one context event
        self.assertEqual((self.entry()["room"], self.entry()["stage"]), (self.new, "interview"))

    def test_a_rerun_after_a_stop_at_the_capabilities(self):
        self.rooms.fail["groups.capabilities"] = 1
        self.fails("idea", "restart", "--slug", "inventory", text="groups.capabilities")
        self.assertEqual(list(self.rooms.rooms), [])
        out = self.restart()
        self.assertEqual((out["disbanded"], out["created"], out["roomSeq"]), (True, True, 2))

    def test_a_missing_room_seq_reads_as_1_and_a_retired_next_id_is_skipped(self):
        data = self.read_registry()
        del data["ideas"][0]["roomSeq"]
        self.registry.write_text(json.dumps(data))
        self.rooms.retired.add(self.new)
        out = self.restart()
        self.assertEqual((out["room"], out["roomSeq"]), (self.room_id() + "-r3", 3))

    def test_two_restarts(self):
        self.restart()
        self.assertEqual(self.restart()["room"], self.room_id() + "-r3")

    def test_the_planning_folder_is_never_touched(self):
        (self.folder() / "questions.json").write_text("{}")
        (self.folder() / "scratch.txt").write_text("x")
        self.restart()
        self.assertEqual(self.git("status", "--porcelain", "-uall", cwd=self.folder()).splitlines(),
                         ["?? questions.json", "?? scratch.txt"])
        self.assertEqual((self.folder() / "scratch.txt").read_text(), "x")

    def test_start_after_a_restart_appends_the_paragraph(self):
        sha_text = lambda sha: BRIEF_TEXT.format(sha=sha)
        for files, expected in ((("questions.json",), True), (("docs/specs/spec.md",), True),
                                (("docs/specs/repositories.json",), False), ((), False)):
            with self.subTest(files=files):
                if self.entry()["roomSeq"] > 1 or self.entry()["stage"] != "interview":
                    self.restart()
                for old in (self.folder() / "questions.json", self.folder() / "docs" / "specs" / "spec.md",
                            self.folder() / "docs" / "specs" / "repositories.json"):
                    if old.exists():
                        old.unlink()
                for name in files:
                    path = self.folder() / name
                    path.parent.mkdir(parents=True, exist_ok=True)
                    path.write_text("x")
                with (self.folder() / "idea.md").open("a") as handle:
                    handle.write("Words.\n")
                out = self.ok("idea", "start", "--slug", "inventory")
                room = self.entry()["room"]
                text = self.rooms.rooms[room]["events"][-1]["payload"]["text"]
                self.assertEqual(text, sha_text(out["commit"]) + (RESTART_PARAGRAPH if expected else ""))
                self.assertEqual(self.entry()["stage"], "idea")


CHALLENGE_TEXT = (
    "\nChallenge round: after the other members have answered and before your closing message, post one message "
    "that mentions the challenger alone (its handle is \"challenger\") and lists each decision you are about to "
    "record, the operator's answers among them, and each change to the scope or to the repository layout. The "
    "challenger answers once. Give each challenge an outcome under \"## Challenges\" in open-questions.md: held "
    "(with the fact that defeats the challenge), changed (what changed), or a question for the operator in "
    "questions.json. After the report, your closing message has the line \"Argued against:\" and one line for each "
    "challenge with its outcome; these lines are outside the word limit.")
FOUR_MEMBERS = "if-pm,if-product,if-architect,if-architect-2"


class ChallengerTests(Base):
    """Contract 12.14.2 to 12.14.4: the handle, the default members, the challenge round, the notes."""

    def test_the_handle_and_the_default_members(self):
        module = load("projects_challenger_handle", SCRIPT)
        self.assertEqual(module.idea_member("if-challenger"), {"member_id": "if-challenger", "profile": "if-challenger",
                                                               "handle": "challenger", "display_name": "Challenger"})
        self.assertEqual(module.IDEA_OPTIONAL, ("if-product", "if-architect", "if-architect-2", "if-challenger"))
        self.assertEqual(module.idea_members(None, "if-pm"), ["if-pm", "if-product", "if-architect", "if-architect-2",
                                                              "if-challenger"])
        self.add()
        self.assertEqual(self.read_registry()["ideas"][0]["members"],
                         ["if-pm", "if-product", "if-architect", "if-architect-2", "if-challenger"])
        made = next(r for r in self.gateway.requests if r["method"] == "groups.create")["params"]["members"]
        self.assertEqual(made[-1], {"member_id": "if-challenger", "profile": "if-challenger", "handle": "challenger",
                                    "display_name": "Challenger"})

    def test_the_challenge_block_equals_the_contract(self):
        module = load("projects_challenge_block", SCRIPT)
        self.assertEqual(module.CHALLENGE, CHALLENGE_TEXT)
        self.assertTrue(module.CHALLENGE.startswith("\n"))
        self.assertNotIn("@", module.CHALLENGE)

    def test_the_notes_hold_the_added_lines_and_fit_a_120_character_path(self):
        module = load("projects_challenge_notes", SCRIPT)
        notes = module.idea_context("n", "acme", Path("/" + "d" * 119), "if-pm")["notes"]
        self.assertIn("closes.\n" + NOTES_ADDED + "The lead keeps idea.md", notes)
        self.assertLessEqual(len(module.idea_context("é" * 80, "a" * 41, Path("/" + "d" * 119), "if-pm")["notes"].encode()), 4096)

    def sent(self):
        return self.rooms.rooms[self.room_id()]["events"][-1]["payload"]["text"]


class ChallengeMessageTests(ProcessBase):
    """REVIEW, REVISE and PLAN with and without the challenger (12.14.3)."""

    def with_challenger(self):
        data = self.read_registry()
        data["ideas"][0]["members"] = data["ideas"][0]["members"] + ["if-challenger"]
        self.registry.write_text(json.dumps(data))

    def answer(self, **extra):
        self.queue(question("Q1", options=[{"key": "a", "text": "Yes"}]))
        return self.ok("idea", "answer", "--slug", "inventory", "--answers-file",
                       self.answers({"id": "Q1", "option": "a", "text": None}, **extra))

    def test_review_without_and_with_the_challenger(self):
        self.answer()
        plain = self.last_message()["payload"]["text"]
        self.assertTrue(plain.endswith("then every open question in full under the questions heading."))
        self.assertNotIn("Challenge round", plain)
        self.stage(stage="clarifications", round=0)
        self.with_challenger()
        self.queue(question("Q1", options=[{"key": "a", "text": "Yes"}]))
        sha_before = self.git("rev-parse", "HEAD", cwd=self.dir).strip()
        self.ok("idea", "answer", "--slug", "inventory", "--answers-file", self.answers({"id": "Q1", "option": "a", "text": None}))
        sha = self.git("rev-parse", "HEAD", cwd=self.dir).strip()
        self.assertNotEqual(sha, sha_before)
        text = self.last_message()["payload"]["text"]
        lines = ["Q1 Who is the first buyer?: (a) Yes"]
        head = (f"[Planning process: stage Review, round 1]\nThe operator answered 1 questions. The answers are in "
                f"questions.json (commit {sha}):\n\n" + "\n".join(lines) + "\n\n")
        self.assertEqual(text, head + REVIEW_TAIL + CHALLENGE_TEXT)

    def test_revise_without_and_with_the_challenger(self):
        for challenger in (False, True):
            with self.subTest(challenger=challenger):
                self.setUp() if challenger else None
                self.stage(stage="plan", round=4)
                if challenger:
                    self.with_challenger()
                self.queue(question("Q1", options=[{"key": "a", "text": "Yes"}]))
                self.ok("idea", "answer", "--slug", "inventory", "--answers-file",
                        self.answers({"id": "Q1", "option": "a", "text": None}, note="Keep it small."))
                sha = self.git("rev-parse", "HEAD", cwd=self.dir).strip()
                text = self.last_message()["payload"]["text"]
                self.assertEqual(text.endswith(CHALLENGE_TEXT), challenger)
                base = text[:-len(CHALLENGE_TEXT)] if challenger else text
                self.assertTrue(base.startswith(f"[Planning process: stage Plan, revision round 5]\nThe operator answered 1 "
                                                f"questions about the plan. The answers are in questions.json (commit {sha}):\n\n"))
                self.assertTrue(base.endswith('Approve the plan on the Projects page, or tell me what to change."'))
                self.assertEqual(self.entry()["stage"], "plan")

    def test_plan_without_and_with_the_challenger(self):
        self.queue(question("Q1"))
        self.ok("idea", "plan", "--slug", "inventory")
        self.assertEqual(self.last_message()["payload"]["text"], PLAN_TEXT.format(k=1))
        self.stage(stage="review")
        self.with_challenger()
        self.queue(question("Q1"))
        self.ok("idea", "plan", "--slug", "inventory")
        self.assertEqual(self.last_message()["payload"]["text"], PLAN_TEXT.format(k=1) + CHALLENGE_TEXT)

    def test_the_8000_cut_counts_the_paragraph(self):
        many = [question(f"Q{n}", text="t" * 400, options=[]) for n in range(1, 11)]
        self.queue(*many)
        self.with_challenger()
        items = [{"id": q["id"], "option": None, "text": "a" * 2000} for q in many]
        self.ok("idea", "answer", "--slug", "inventory", "--answers-file", self.answers(*items, note="n" * 4000))
        text = self.last_message()["payload"]["text"]
        self.assertLessEqual(len(text), 8000)
        self.assertTrue(text.endswith(CHALLENGE_TEXT))
        shown = [l for l in text.splitlines() if re.match(r"^Q\d+ ", l)]
        self.assertTrue(0 < len(shown) < 10)
        self.assertIn(f"({10 - len(shown)} more: see questions.json)\n", text)
        # a longer answer list than without the paragraph is not possible: the paragraph took room from it
        module = load("projects_challenge_cut", SCRIPT)
        qs = [(q, {"option": None, "text": "a" * 2000}) for q in many]
        without = module.stage_review_message(1, qs, "abc", "n" * 4000, "pm")
        with_it = module.stage_review_message(1, qs, "abc", "n" * 4000, "pm", challenger=True)
        self.assertLessEqual(len(without), 8000)
        self.assertLessEqual(len(with_it), 8000)
        self.assertLessEqual(len([l for l in with_it.splitlines() if re.match(r"^Q\d+ ", l)]),
                             len([l for l in without.splitlines() if re.match(r"^Q\d+ ", l)]))


class MembersTests(Base):
    """`idea members` (contract 12.14.5)."""

    def setUp(self):
        super().setUp()
        self.add("inventory", "acme", "--name", "Inventory system", "--members", FOUR_MEMBERS)
        self.room = self.room_id()
        self.base = len(self.gateway.requests)

    def members(self, *args, **kw):
        return self.ok("idea", "members", "--slug", "inventory", *args, **kw)

    def called(self):
        return [r["method"] for r in self.gateway.requests[self.base:]]

    def roster(self):
        return [m["member_id"] for m in self.rooms.rooms[self.room]["room"]["members"]]

    def stored(self):
        return self.read_registry()["ideas"][0]["members"]

    def old_notes(self):
        """A room made before the notes changed: no context event, the old notes."""
        room = self.rooms.rooms[self.room]
        room["events"] = [e for e in room["events"] if e["kind"] != "room.context_set"]
        room["context"] = dict(room["context"], notes="old notes")

    def test_add_the_challenger(self):
        self.old_notes()
        out = self.members("--add", "if-challenger")
        target = ["if-pm", "if-product", "if-architect", "if-architect-2", "if-challenger"]
        self.assertEqual(out, {"slug": "inventory", "members": target, "added": ["if-challenger"], "removed": [],
                               "changed": True, "contextChanged": True})
        self.assertEqual(self.called(), ["groups.state", "groups.capabilities", "groups.members.update", "groups.state",
                                         "groups.context"])
        update = self.rooms.updates[-1]
        self.assertEqual((update["room_id"], update["expected_revision"]), (self.room, 1))
        self.assertEqual([m["member_id"] for m in update["members"]], target)
        self.assertEqual(update["members"][-1], {"member_id": "if-challenger", "profile": "if-challenger",
                                                 "handle": "challenger", "display_name": "Challenger"})
        module = load("projects_members_event", SCRIPT)
        self.assertEqual(update["event_id"], module.idea_event_id(self.room, "members", "1", *target))
        self.assertEqual(self.roster(), target)
        self.assertEqual(self.rooms.rooms[self.room]["room"]["revision"], 2)
        self.assertIn("room.members_changed", self.rooms.kinds(self.room))
        self.assertEqual(self.stored(), target)
        self.assertEqual(self.read_registry()["ideas"][0]["stage"], "idea")
        self.assertEqual(self.rooms.kinds(self.room).count("message.user"), 0)           # no message is sent
        self.assertEqual(self.rooms.rooms[self.room]["context"]["notes"], NOTES_TEXT.format(path=self.folder()))

    def test_remove_makes_no_capabilities_call(self):
        out = self.members("--remove", "if-architect-2")
        self.assertEqual((out["members"], out["added"], out["removed"], out["changed"], out["contextChanged"]),
                         (["if-pm", "if-product", "if-architect"], [], ["if-architect-2"], True, False))
        self.assertEqual(self.called(), ["groups.state", "groups.members.update", "groups.state"])
        self.assertEqual(self.roster(), self.stored())

    def test_add_and_remove_in_one_run_and_the_order(self):
        out = self.members("--add", "if-ux,if-challenger", "--remove", "if-product,if-architect")
        self.assertEqual(out["members"], ["if-pm", "if-architect-2", "if-ux", "if-challenger"])
        self.assertEqual((out["added"], out["removed"]), (["if-ux", "if-challenger"], ["if-product", "if-architect"]))
        self.assertEqual(self.roster(), out["members"])
        self.assertEqual(self.stored(), out["members"])

    def test_allowed_in_every_stage(self):
        for stage in ("interview", "idea", "clarifications", "review", "plan"):
            data = self.read_registry()
            data["ideas"][0]["stage"] = stage
            self.registry.write_text(json.dumps(data))
            name = "if-ux" if stage == "interview" else "if-qa"
            self.members("--add", name)
            self.members("--remove", name)
            self.assertEqual(self.read_registry()["ideas"][0]["stage"], stage)

    def test_refusals_before_any_gateway_call(self):
        cases = [
            ((), "give --add or --remove"),
            (("--remove", "if-ux"), "if-ux is not a member of the room"),
            (("--add", "if-product"), "if-product is a member already"),
            (("--add", "if-ux", "--remove", "if-product,if-ux"), "if-ux is not a member of the room"),
            (("--remove", "if-product,if-architect,if-architect-2"), "a planning room has 2 to 6 members, not 1"),
            (("--remove", "if-pm"), "must include the pmProfile"),
            (("--add", "if-ux,if-qa,if-challenger"), "a planning room has 2 to 6 members, not 7"),
            (("--add", "bad name"), "is not valid"),
            (("--add", "if-ux,if-ux"), "members must not repeat"),
            (("--add", "if-nobody"), "no profile directory under"),
        ]
        for args, text in cases:
            with self.subTest(args=args):
                self.fails("idea", "members", "--slug", "inventory", *args, text=text)
        self.assertEqual(self.called(), [])
        self.assertEqual(self.stored(), FOUR_MEMBERS.split(","))
        self.fails("idea", "members", "--slug", "nothing", "--add", "if-ux", text="no idea with slug")
        data = self.read_registry()
        data["ideas"][0]["status"] = "approved"
        self.registry.write_text(json.dumps(data))
        self.fails("idea", "members", "--slug", "inventory", "--add", "if-ux", text="not 'planning'")
        self.assertEqual(self.called(), [])

    def test_a_working_room_is_refused(self):
        self.rooms.status["working"] = True
        self.fails("idea", "members", "--slug", "inventory", "--add", "if-challenger", text="the team is still working")
        self.assertEqual(self.called(), ["groups.state"])
        self.assertEqual(self.stored(), FOUR_MEMBERS.split(","))

    def test_a_room_that_is_gone_is_refused_like_the_other_commands(self):
        self.rooms.rooms.clear()
        self.fails("idea", "members", "--slug", "inventory", "--add", "if-challenger", text="could not be read")
        self.assertEqual(self.stored(), FOUR_MEMBERS.split(","))

    def test_a_profile_the_gateway_does_not_serve(self):
        self.rooms.seatable = [m for m in self.rooms.seatable if m != "if-challenger"]
        self.fails("idea", "members", "--slug", "inventory", "--add", "if-challenger", text=["does not serve", "if-challenger"])
        self.assertEqual(self.called(), ["groups.state", "groups.capabilities"])
        self.assertEqual(self.roster(), FOUR_MEMBERS.split(","))
        self.assertEqual(self.stored(), FOUR_MEMBERS.split(","))

    def test_a_stale_revision_is_passed_on_and_nothing_is_written(self):
        def someone_edits():
            self.rooms.rooms[self.room]["room"]["revision"] = 7
        self.rooms.after["groups.capabilities"] = someone_edits
        err = self.fails("idea", "members", "--slug", "inventory", "--add", "if-challenger",
                         text=["groups.members.update", "This Group Chat changed. Reopen Manage members and try again."])
        self.assertEqual(self.called(), ["groups.state", "groups.capabilities", "groups.members.update"])
        self.assertEqual(self.stored(), FOUR_MEMBERS.split(","))
        self.assertEqual(self.roster(), FOUR_MEMBERS.split(","))
        self.assertNotIn("room.members_changed", self.rooms.kinds(self.room))
        self.rooms.after.clear()
        self.assertEqual(self.members("--add", "if-challenger")["changed"], True)       # a rerun reads revision 7
        self.assertEqual(self.rooms.updates[-1]["expected_revision"], 7)

    def test_the_context_is_set_as_idea_context_does(self):
        self.old_notes()
        self.assertEqual(self.members("--add", "if-challenger")["contextChanged"], True)
        context = self.rooms.rooms[self.room]["context"]
        self.assertEqual((context["routing"], context["lead_member_id"]), ("lead", "if-pm"))
        self.assertEqual(context["notes"], NOTES_TEXT.format(path=self.folder()))
        self.assertEqual(self.members("--remove", "if-challenger")["contextChanged"], False)

    def test_a_rerun_after_a_stop_between_the_update_and_the_registry(self):
        self.old_notes()
        self.rooms.fail["groups.context"] = 1
        self.fails("idea", "members", "--slug", "inventory", "--add", "if-challenger", text="groups.context")
        target = FOUR_MEMBERS.split(",") + ["if-challenger"]
        self.assertEqual(self.roster(), target)                              # step 4 ran
        self.assertEqual(self.stored(), FOUR_MEMBERS.split(","))             # step 6 did not
        self.base = len(self.gateway.requests)
        out = self.members("--add", "if-challenger")
        self.assertEqual((out["members"], out["changed"], out["contextChanged"]), (target, False, True))
        self.assertEqual(self.called(), ["groups.state", "groups.capabilities", "groups.state", "groups.context"])
        self.assertEqual(self.stored(), target)
        self.assertEqual(len(self.rooms.updates), 1)

    def test_the_registry_is_written_last(self):
        seen = []
        original = self.rooms.after.get("groups.context")
        self.old_notes()
        self.rooms.after["groups.context"] = lambda: seen.append(self.stored())
        self.members("--add", "if-challenger")
        self.assertEqual(seen, [FOUR_MEMBERS.split(",")])
        self.assertEqual(self.stored(), FOUR_MEMBERS.split(",") + ["if-challenger"])
        self.assertIsNone(original)

    def test_a_registry_that_failed_to_write_is_repaired_by_a_rerun(self):
        self.members("--add", "if-challenger")
        data = self.read_registry()
        data["ideas"][0]["members"] = FOUR_MEMBERS.split(",")
        self.registry.write_text(json.dumps(data))
        out = self.members("--add", "if-challenger")
        self.assertEqual((out["changed"], out["contextChanged"]), (False, False))
        self.assertEqual(self.stored(), FOUR_MEMBERS.split(",") + ["if-challenger"])


if __name__ == "__main__":
    unittest.main()
