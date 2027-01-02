"""Tests for `projects.py transfer` (contract section 12.23), its state and `machine-projects` (section 12.91), and
`remove` and `set` during a move (section 12.95).

Two temporary Hermes homes stand for two machines: `here` runs the command, and the fake `ssh`
(tests/fixtures/projects/ssh) runs the other half with the home `box`. Each home has its own copy of the state
of the fake `hermes`. The repositories are real, and their `origin` is a local bare repository. No test opens a
connection.
"""

import base64
import contextlib
import fcntl
import hashlib
import io
import json
import os
import re
import shlex
import shutil
import signal
import socket
import sqlite3
import subprocess
import sys
import threading
import time
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

try:
    from tests.test_projects import (CHANNEL, CHANNEL2, FIX, NO_TOKEN, SCRIPT, TOKEN, Base, FakeDiscord, guide_message,
                                     guide_mark, key_of, load_module, timeless, GATEWAY, REFUSED)
except ImportError:
    from test_projects import (CHANNEL, CHANNEL2, FIX, NO_TOKEN, SCRIPT, TOKEN, Base, FakeDiscord, guide_message,
                               guide_mark, key_of, load_module, timeless, GATEWAY, REFUSED)

LOCAL = ".issue-flow.hermes.local.json"
GUILD = "3" * 18
HELD = {"kanban.review_dispatch": False}    # both machines keep a card in `review` (contract 12.44)
IGNORES = {**HELD, "discord.ignored_channels": CHANNEL}      # after a machine gave the project away (contract 12.88)
AGAIN = "; run the same command again to continue\n"
UNSAVED = "source: no saved SSH machine 'laptop' on this host; its status cannot be read here"
OPEN = ["t_a", "t_b", "t_c"]
# The last warning of a move whose source is the calling machine (contract 12.191).
LEFT_HERE = "source: the clone and the old board are still here; projects.py leftovers --slug widgets lists them"
TODO = "todo: {} (archive them)"


def startable(*parts):
    """The one refusal for cards that Hermes can start (contract 12.187), with `parts` in their order."""
    return "Hermes can start cards of board if-widgets on the source machine. " + ". ".join(parts)


RUNNING = "running: {} (wait for them)"
READY = "ready: {} (block them)"
DEADLINE = ('scheduled with a deadline: {} (take the deadline away as the README says under "Two machines", '
            'or archive them)')
TRIAGE = "triage: {} (set kanban.auto_decompose to false there)"
REVIEW = "review: {} (set kanban.review_dispatch to false there)"


def moved(name):
    return f"Moved: this project now runs on machine '{name}'. This card stays here as a record; do not run it."


BACK = 'Back: this project runs on this machine again. The comment "Moved: ..." above no longer holds.'
NO_BACK = "did not get the comment that the project is back: "
BOOM = f"{FIX / 'hermes'} kanban --board failed: boom"


class TransferBase(Base):
    # The older classes test a move that leaves the cards on the source. The class `BoardBase` tests the other one
    # (contract 12.188).
    CARDS = ["--no-cards"]

    def setUp(self):
        super().setUp()
        (FIX / "ssh").chmod(0o755)
        self.here = SimpleNamespace(home=self.home, state=self.state, log=self.log, src=self.tmp / "here-src")
        self.box = SimpleNamespace(home=self.tmp / "box-home", state=self.tmp / "box-state.json",
                                   log=self.tmp / "box-hermes.log", src=self.tmp / "box-src")
        (self.box.home / "profiles" / "if-pm").mkdir(parents=True)
        (self.box.home / "issue-flow").mkdir()
        shutil.copy(SCRIPT, self.box.home / "issue-flow" / "projects.py")
        self.no_channel = False
        self.ssh_log = self.tmp / "ssh.log"
        remote_bin = self.tmp / "remote-bin"
        remote_bin.mkdir()
        (remote_bin / "python3").symlink_to(sys.executable)
        (remote_bin / "git").symlink_to(shutil.which("git"))
        self.env.update(ISSUE_FLOW_SSH_BIN=str(FIX / "ssh"), FAKE_SSH_LOG=str(self.ssh_log),
                        FAKE_SSH_HOME=str(self.box.home), FAKE_SSH_STATE=str(self.box.state),
                        FAKE_SSH_HERMES_LOG=str(self.box.log), FAKE_SSH_PATH=str(remote_bin))
        self.env.pop("FAKE_SSH_MODE", None)
        (self.home / "gateway-connections.json").write_text(json.dumps({"version": 2, "connections": [
            {"id": "thebeast", "kind": "ssh", "label": "The Beast", "host": "10.0.0.2", "user": "will",
             "remoteHermesPath": str(FIX / "hermes")}]}))
        for side in (self.here, self.box):
            self.on(side, "settings", "set", "--key", "discord.guildId", "--value", GUILD,
                    "--key", "dataDir", "--value", str(side.src))
            self.dispatch_reviews(side, False)
        self.origin = self.make_bare()

    # -- the two machines --

    def on(self, side, *args):
        """Run a command on one machine, as its operator does."""
        env = dict(self.env, FAKE_HERMES_STATE=str(side.state), FAKE_HERMES_LOG=str(side.log))
        r = subprocess.run([sys.executable, str(SCRIPT), "--hermes-home", str(side.home), *args],
                           capture_output=True, text=True, env=env, cwd=str(self.tmp))
        self.assertEqual((r.returncode, r.stderr), (0, ""))
        return json.loads(r.stdout)

    def setting(self, side, key, value):
        """Set one setting of Hermes on one machine. `None` removes it."""
        file = side.home / "fake-config.json"
        config = json.loads(file.read_text()) if file.exists() else {}
        config.pop(key, None)
        file.write_text(json.dumps(config if value is None else dict(config, **{key: value})))

    def dispatch_reviews(self, side, value):
        """Set `kanban.review_dispatch` on one machine. `None` removes it."""
        self.setting(side, "kanban.review_dispatch", value)

    def decompose(self, side, value):
        """Set `kanban.auto_decompose` on one machine. `None` removes it."""
        self.setting(side, "kanban.auto_decompose", value)

    def begin(self, way, *extra):
        """Put `widgets` on the source of the direction `way`, with a branch to push and five cards."""
        self.way = way
        self.source, self.target = (self.here, self.box) if way == "to" else (self.box, self.here)
        self.name = "thebeast" if way == "to" else "laptop"
        self.args = ["transfer", "--slug", "widgets", *self.CARDS] + (
            ["--to", "thebeast"] if way == "to" else ["--from", "thebeast", "--as", "laptop"])
        self.on(self.source, "add", "--slug", "widgets", "--client", "acme", "--clone", str(self.origin),
                "--discord-channel", CHANNEL, *extra)
        self.repo = self.source.src / "acme" / "widgets"
        self.copy = self.target.src / "acme" / "widgets"
        self.branch("issue/5-x")
        self.cards(self.source, t_a="blocked", t_b="blocked", t_c="review", t_d="done", t_e="archived")

    def both_ways(self):
        """Yield `to` and `from`, each with two fresh machines."""
        self.begin("to")
        yield "to"
        self.setUp()
        self.begin("from")
        yield "from"

    def branch(self, name, commits=1, start="main"):
        """A branch of the source clone with commits that `origin` lacks. `main` stays checked out."""
        self.git("switch", "-q", "-c", name, start, cwd=self.repo)
        self.commit(commits)
        self.git("switch", "-q", "main", cwd=self.repo)

    def commit(self, count=1, cwd=None):
        for _ in range(count):
            # Two commits with the same parent, message and second would be the same commit.
            self.made = getattr(self, "made", 0) + 1
            self.git("commit", "-q", "--allow-empty", "-m", f"work {self.made}", cwd=cwd or self.repo)

    def edit_state(self, side, **changes):
        data = json.loads(side.state.read_text()) if side.state.exists() else {}
        data.update(changes)
        side.state.write_text(json.dumps(data))

    def cards(self, side, **statuses):
        """The cards of the board. A status can be a dict with the further keys of the card."""
        cards = [{"id": k, "title": k, **(v if isinstance(v, dict) else {"status": v})} for k, v in statuses.items()]
        self.edit_state(side, cards={"if-widgets": cards})

    def entry(self, side):
        """The registry entry of `widgets` without its time, or None."""
        file = side.home / "issue-flow" / "projects.json"
        projects = json.loads(file.read_text())["projects"] if file.exists() else []
        self.assertLessEqual(len(projects), 1)
        return {k: v for k, v in projects[0].items() if k != "addedAt"} if projects else None

    def set_entry(self, side, **changes):
        file = side.home / "issue-flow" / "projects.json"
        data = json.loads(file.read_text())
        data["projects"][0].update(changes)
        file.write_text(json.dumps(data))

    def heads(self):
        out = self.git("for-each-ref", "--format=%(refname:lstrip=2) %(objectname)", "refs/heads", cwd=self.origin)
        return dict(line.split() for line in out.splitlines())

    def tip(self, name):
        return self.git("rev-parse", name, cwd=self.repo).strip()

    def comments(self, side):
        cards = json.loads(side.state.read_text()).get("cards", {}).get("if-widgets", [])
        return {card["id"]: [c["body"] for c in card["comments"]] for card in cards if card.get("comments")}

    def photo(self):
        """The bytes of every file of both machines and of `origin`, without the git object stores."""
        out = {}
        for root in (self.here.home, self.box.home, self.here.src, self.box.src, self.origin):
            out[str(root)] = root.exists()
            for path in root.rglob("*"):
                if path.is_file() and "objects" not in path.parts:
                    out[str(path)] = path.read_bytes()
        for side in (self.here, self.box):
            out[str(side.state)] = side.state.read_bytes() if side.state.exists() else None
        return out

    def without_move(self, photo):
        """The photo without the state and the lock of a move (contract 12.91). Each run writes both."""
        own = (str(self.here.home / "issue-flow" / "transfers"), str(self.here.home / "issue-flow" / "transfer-"))
        return {path: data for path, data in photo.items() if not path.startswith(own)}

    # -- the command --

    def transfer(self, *extra):
        return self.ok(*self.args, *extra)

    def refuses(self, text, *extra):
        """The command exits 1 with exactly `text` and changes nothing on either side.

        A run without --dry-run writes the state of the move."""
        kept = dict if "--dry-run" in extra else self.without_move
        before = kept(self.photo())
        r = self.cli(*self.args, *extra)
        self.assertEqual((r.returncode, r.stdout, r.stderr), (1, "", f"projects.py: {text}\n"))
        self.assertEqual(kept(self.photo()), before)

    def created(self, **changes):
        return dict({"clone": True, "board": True, "channelPrompt": True, "repo": False, "route": True,
                     "freeResponse": True, "hermesProject": True}, **changes)

    def expected(self, **changes):
        ends = ("local", "thebeast") if self.way == "to" else ("thebeast", "local")
        out = dict({"slug": "widgets", "from": ends[0], "to": ends[1], "pushed": ["issue/5-x"],
                    "target": {"path": str(self.copy), "board": "if-widgets", "created": self.created()},
                    "commented": OPEN, "commentedBack": [], "board": None,
                    "left": {"dirty": [], "detached": [], "cards": OPEN},
                    "replaces": [], "hold": None,
                    "gateway": {"source": None, "target": None},
                    "warnings": [] if self.way == "to" else [UNSAVED]}, **changes)
        # No machine here has a token. So the target says that it did not describe the channel
        # (12.84 and 12.88). The source says its warning about the owner after that.
        if not self.no_channel:
            warnings = out["warnings"]
            place = next((n for n, text in enumerate(warnings) if text.startswith("source: no saved")), len(warnings))
            out["warnings"] = [*warnings[:place], f"target: {NO_TOKEN}", *warnings[place:]]
        if self.way == "to":
            out["warnings"] = [*out["warnings"], LEFT_HERE]
        return out

    def assert_moved(self, *others):
        """The whole end state of a transfer. A run after a failure must give the same one.

        `others` are the branches that `origin` gets next to `issue/5-x`."""
        stored = {"slug": "widgets", "client": "acme", "board": "if-widgets",
                  "forge": {"type": "gitea", "owner": "acme", "repo": "widgets"},
                  "discordChannel": CHANNEL, "notifyTarget": f"discord:{CHANNEL}", "hermesProject": "p_fake"}
        local = {"board": "if-widgets", "notifyTarget": f"discord:{CHANNEL}"}
        # the source: the entry and the board stay, the three channel writes are gone, and the channel is ignored (12.88)
        self.assertEqual(self.entry(self.source), dict(stored, path=str(self.repo), owner=self.name, discordIgnored=True))
        self.assertEqual((self.source.home / "config.yaml").read_text(), "discord:\n  channel_prompts: {}\n")
        self.assertEqual(json.loads((self.source.home / "fake-config.json").read_text()), IGNORES)
        self.assertEqual(json.loads((self.repo / LOCAL).read_text()), dict(local, owner=self.name))
        # the target: the clone, the board, the entry and the three channel writes
        self.assertEqual(self.entry(self.target), dict(stored, path=str(self.copy), owner="local"))
        self.assertEqual(json.loads((self.target.home / "fake-config.json").read_text()), {
            "gateway.profile_routes": [{"name": "issue-flow-widgets", "platform": "discord", "guild_id": GUILD,
                                        "chat_id": CHANNEL, "profile": "if-pm"}],
            "discord.free_response_channels": CHANNEL, **HELD})
        prompt = re.findall(r"""(?m)^\s+'(\d+)': (".*")$""", (self.target.home / "config.yaml").read_text())
        self.assertEqual([(channel, json.loads(text).splitlines()[1]) for channel, text in prompt],
                         [(CHANNEL, f"Repository: {self.copy}. Kanban board: if-widgets. Forge: gitea acme/widgets.")])
        self.assertEqual(json.loads((self.copy / LOCAL).read_text()), local)
        self.assertEqual(self.board(self.target),
                         {"slug": "if-widgets", "name": "If-Widgets", "archived": False,
                          "default_workdir": str(self.copy)})
        self.assert_cards()
        self.assertEqual(self.git("remote", "get-url", "origin", cwd=self.copy).strip(), str(self.origin))
        self.assertEqual(self.git("rev-parse", "origin/issue/5-x", cwd=self.copy).strip(), self.tip("issue/5-x"))
        self.assertEqual(self.heads(), {name: self.tip(name) for name in ("main", "issue/5-x", *others)})

    def assert_cards(self):
        """The cards stay on the source, and each open one has the comment."""
        self.assertFalse(self.board(self.source)["archived"])
        self.assertEqual(self.comments(self.source), {card: [moved(self.name)] for card in OPEN})
        self.assertEqual(self.comments(self.target), {})

    def board(self, side):
        return json.loads(side.state.read_text())["boards"]["if-widgets"]

    def had_before(self, channel=CHANNEL, **changes):
        """The target had the project before, and gave it to the source."""
        self.on(self.target, "add", "--slug", "widgets", "--client", "acme", "--clone", str(self.origin),
                "--discord-channel", channel)
        self.on(self.target, "set", "--slug", "widgets", "--owner", "elsewhere")
        if changes:
            self.set_entry(self.target, **changes)


class TransferTo(TransferBase):
    def test_moves_the_project_and_prints_the_exact_object(self):
        self.begin("to")
        self.assertEqual(self.transfer(), self.expected())
        self.assert_moved()

    def record_answers(self):
        """Give `ssh` a file that gets each answer of the other machine, and return the file."""
        script, answers, last = self.tmp / "answering-ssh", self.tmp / "answers", self.tmp / "answer"
        cat = shutil.which("cat")
        script.write_text(f'#!/bin/sh\n"{FIX / "ssh"}" "$@" > "{last}"\ncode=$?\n'
                          f'{cat} "{last}" >> "{answers}"\n{cat} "{last}"\nexit $code\n')
        script.chmod(0o755)
        self.env["ISSUE_FLOW_SSH_BIN"] = str(script)
        return answers

    def test_the_own_message_of_a_machine_does_not_travel(self):
        """Contract 12.186: each machine keeps its own `discordGuideOwn`, and none goes over the connection."""
        source_own = {"channel": CHANNEL, "message": "500000000000000001"}
        target_own = {"channel": CHANNEL, "message": "500000000000000002"}
        travels = {"client": "acme", "board": "if-widgets", "discordChannel": CHANNEL,
                   "notifyTarget": f"discord:{CHANNEL}", "hold": None}
        for way in ("to", "from"):
            for had_it in (False, True):
                with self.subTest(way=way, had_it=had_it):
                    self.setUp()
                    self.begin(way)
                    if had_it:
                        self.on(self.source, "set", "--slug", "widgets", "--owner", "elsewhere")
                        self.had_before(discordGuideOwn=target_own)
                        self.on(self.source, "set", "--slug", "widgets", "--owner", "local")
                    self.set_entry(self.source, discordGuideOwn=source_own)
                    answers = self.record_answers()
                    self.transfer()
                    commands = [json.loads(line)[-1] for line in self.ssh_log.read_text().splitlines()]
                    self.assertEqual([], [command for command in commands if "discordGuideOwn" in command])
                    if way == "to":     # the request of `take` goes to the other machine
                        (project,) = [json.loads(words[-1])["project"] for words in map(shlex.split, commands)
                                      if words[2:4] == ["transfer-step", "take"]]
                    else:               # the answer of the source comes from the other machine
                        (project,) = [answer["project"] for answer in map(json.loads, answers.read_text().splitlines())
                                      if "origin" in answer]
                    self.assertEqual(travels, project)
                    self.assertEqual(target_own if had_it else None, self.entry(self.target).get("discordGuideOwn"))
                    self.assertEqual(source_own, self.entry(self.source)["discordGuideOwn"])

    def test_a_move_there_and_back_with_two_bots_pins_the_message_of_the_machine_that_has_the_project(self):
        """Contract 12.186: each bot keeps one message, and only the one of the owner is pinned."""
        discord = FakeDiscord([{"id": GUILD, "name": "Acme HQ"}], {GUILD: []})
        self.addCleanup(discord.stop)
        discord.bots = ["token-of-thebeast"]
        self.env.pop("DISCORD_BOT_TOKEN", None)
        self.env.update(ISSUE_FLOW_DISCORD_API=discord.url)
        for side, token, machine in ((self.here, TOKEN, "laptop"), (self.box, "token-of-thebeast", "thebeast")):
            (side.home / ".env").write_text(f"DISCORD_BOT_TOKEN={token}\n")
            self.on(side, "settings", "set", "--key", "machineName", "--value", machine)

        def pinned():
            return [(discord.authors[id_], re.search(r"\*\*Machine:\*\* (\S+)", m["content"])[1])
                    for id_, m in discord.messages.items() if m["pinned"]]

        self.begin("to")
        self.assertEqual([("Bot " + TOKEN, "laptop")], pinned())
        self.transfer()
        self.assertEqual([("Bot token-of-thebeast", "thebeast")], pinned())
        self.assertEqual(2, len(discord.messages))
        self.ok("transfer", "--slug", "widgets", "--no-cards", "--from", "thebeast", "--as", "laptop")
        self.assertEqual("local", self.entry(self.here)["owner"])
        self.assertEqual([("Bot " + TOKEN, "laptop")], pinned())
        self.assertEqual(2, len(discord.messages))

    def test_the_message_of_the_channel_goes_with_the_project(self):
        """Contract 12.84: the target keeps `discordGuide`, so it posts no second message."""
        guide = {"message": "500000000000000001", "topic": "a topic"}
        for had_it in (False, True):
            with self.subTest(had_it=had_it):
                self.setUp()
                if had_it:
                    self.begin("to")
                    self.on(self.source, "set", "--slug", "widgets", "--owner", "thebeast")
                    self.had_before()
                    self.on(self.source, "set", "--slug", "widgets", "--owner", "local")
                else:
                    self.begin("to")
                self.set_entry(self.source, discordGuide=guide)
                self.transfer()
                self.assertEqual(guide, self.entry(self.target)["discordGuide"])

    def test_the_target_makes_no_channel_for_a_project_without_one(self):
        """Contract 12.168: a move brings a project into the registry of the target, and makes no channel there."""
        self.begin("to")
        self.on(self.source, "set", "--slug", "widgets", "--discord-channel", "none")
        discord = FakeDiscord([{"id": GUILD, "name": "Acme HQ"}], {GUILD: []})
        self.addCleanup(discord.stop)
        self.env.update(DISCORD_BOT_TOKEN=TOKEN, ISSUE_FLOW_DISCORD_API=discord.url)
        self.assertEqual(self.transfer()["warnings"], [LEFT_HERE])
        entry = self.entry(self.target)
        self.assertEqual((entry["discordChannel"], entry["notifyTarget"], "discordFirst" in entry), (None, None, False))
        self.assertEqual(discord.calls(), [])

    def test_the_status_message_and_the_open_questions_go_with_the_project(self):
        """Contract 12.167: the target edits the message and marks the questions that are in the channel already."""
        keys = {"discordStatus": "500000000000000005", "discordQuestions": ["500000000000000006"]}
        for had_it in (False, True):
            with self.subTest(had_it=had_it):
                self.setUp()
                self.begin("to")
                if had_it:
                    self.on(self.source, "set", "--slug", "widgets", "--owner", "thebeast")
                    self.had_before()
                    self.on(self.source, "set", "--slug", "widgets", "--owner", "local")
                self.set_entry(self.source, **keys)
                self.transfer()
                entry = self.entry(self.target)
                self.assertEqual(keys, {key: entry.get(key) for key in keys})

    def test_the_id_of_the_first_message_goes_with_the_project(self):
        self.begin("to")
        self.set_entry(self.source, discordFirst="500000000000000004")
        self.transfer()
        self.assertEqual("500000000000000004", self.entry(self.target)["discordFirst"])

    def test_the_target_edits_the_message_of_the_source_and_names_its_machine(self):
        """Contract 12.166."""
        for way in ("to", "from"):
            with self.subTest(way=way):
                self.setUp()
                self.discord = FakeDiscord()
                self.addCleanup(self.discord.stop)
                self.env.update(DISCORD_BOT_TOKEN=TOKEN, ISSUE_FLOW_DISCORD_API=self.discord.url)
                for side, machine in ((self.here, "here-box"), (self.box, "other-box")):
                    self.on(side, "settings", "set", "--key", "machineName", "--value", machine)
                self.begin(way)
                (message_id,) = self.discord.messages
                source, target = ("here-box", "other-box") if way == "to" else ("other-box", "here-box")
                first = timeless(self.discord.messages[message_id]["content"])
                self.assertEqual(guide_message("thread", address=None, machine=source, folder=str(self.repo)), first)
                self.discord.requests.clear()
                self.transfer()
                self.assertEqual([message_id], list(self.discord.messages))
                self.assertEqual(guide_message("thread", address=None, machine=target, folder=str(self.copy)),
                                 timeless(self.discord.messages[message_id]["content"]))
                self.assertIn(("PATCH", f"/channels/{CHANNEL}/messages/{message_id}"),
                              [(method, path) for method, path, _ in self.discord.calls()])

    def test_a_second_run_changes_nothing(self):
        self.begin("to")
        self.transfer()
        before = self.without_move(self.photo())
        out = self.transfer()
        self.assertEqual(out, self.expected(
            pushed=[], commented=[], gateway={"source": None, "target": None},
            target={"path": str(self.copy), "board": "if-widgets", "created": {"clone": False, "board": False}}))
        self.assert_moved()
        after = self.without_move(self.photo())
        fetched = str(self.copy / ".git" / "FETCH_HEAD")
        # Each run writes the records of the move, as it writes the state of the move (contract 12.190).
        record = str(self.box.home / "issue-flow" / "transfers" / "widgets.received.json")
        self.assertNotEqual(json.loads(after[record])["run"], json.loads(before[record])["run"])
        self.assertEqual(json.loads(after[record])["state"], "done")
        self.assertEqual({k: v for k, v in after.items() if k not in (fetched, record)},
                         {k: v for k, v in before.items() if k not in (fetched, record)})

    def test_a_second_run_keeps_a_later_channel_of_the_target(self):
        self.begin("to")
        self.transfer()
        self.on(self.box, "set", "--slug", "widgets", "--discord-channel", CHANNEL2, "--client", "globex")
        entry, config = self.entry(self.box), (self.box.home / "config.yaml").read_bytes()
        self.transfer()
        self.assertEqual((self.entry(self.box), (self.box.home / "config.yaml").read_bytes()), (entry, config))

    def test_a_target_that_loses_its_route_has_a_gateway_object(self):
        self.begin("to")
        self.edit_state(self.source, fail=["comment t_a"])
        self.fails(*self.args)
        self.edit_state(self.source, fail=[])
        self.on(self.source, "set", "--slug", "widgets", "--discord-channel", "none")
        self.edit_state(self.box, useRoutes=REFUSED)
        self.assertEqual(self.transfer()["gateway"], {"source": None, "target": GATEWAY})
        self.assertEqual(json.loads((self.box.home / "fake-config.json").read_text()), HELD)

    # -- the routes of the running gateways (contract 12.180) --

    def test_each_side_asks_its_gateway_one_time(self):
        for way in self.both_ways():
            with self.subTest(way=way):
                self.source.log.unlink()
                self.target.log.unlink(missing_ok=True)
                self.assertEqual(self.transfer(), self.expected())
                for name, side in (("source", self.source), ("target", self.target)):
                    with self.subTest(side=name):
                        self.asked_once_after_the_last_write(side.log)

    def test_a_side_whose_gateway_did_not_take_the_routes_says_so(self):
        for way in self.both_ways():
            with self.subTest(way=way):
                self.edit_state(self.source, useRoutes=REFUSED)
                self.edit_state(self.target, useRoutes=REFUSED)
                self.assertEqual(self.transfer(), self.expected(gateway={"source": GATEWAY, "target": GATEWAY}))

    def test_the_source_ignores_the_channel_before_the_comments_and_keeps_the_owner_until_the_last(self):
        for way in self.both_ways():
            with self.subTest(way=way):
                self.source.log.unlink()
                self.edit_state(self.source, fail=[f"comment {OPEN[-1]}"])
                self.fails(*self.args)
                calls = [" ".join(json.loads(line)["argv"]) for line in self.source.log.read_text().splitlines()]
                ignored = next(n for n, call in enumerate(calls)
                               if call.startswith("config set discord.ignored_channels "))
                written = next(n for n, call in enumerate(calls) if " comment " in call and "Moved: " in call)
                self.assertLess(ignored, written)
                entry = self.entry(self.source)
                self.assertEqual((entry.get("owner"), entry["discordIgnored"]), ("local", True))
                config = json.loads((self.source.home / "fake-config.json").read_text())
                self.assertEqual(config["discord.ignored_channels"], CHANNEL)
                self.assertEqual([route["chat_id"] for route in config["gateway.profile_routes"]], [CHANNEL])
                self.edit_state(self.source, fail=[])
                self.assertEqual(self.transfer()["commented"], OPEN[-1:])
                entry = self.entry(self.source)
                self.assertEqual((entry["owner"], entry["discordIgnored"]), (self.name, True))
                self.assertEqual(json.loads((self.source.home / "fake-config.json").read_text()), IGNORES)

    def test_a_target_that_has_the_route_already_is_not_asked(self):
        """Contract 12.199: a transfer keeps its rule. Its `add` on the target asks only after a changed route."""
        self.begin("to")
        route = {"name": "issue-flow-widgets", "platform": "discord", "guild_id": GUILD, "chat_id": CHANNEL,
                 "profile": "if-pm"}
        (self.target.home / "fake-config.json").write_text(json.dumps({"gateway.profile_routes": [route], **HELD}))
        self.edit_state(self.target, useRoutes=REFUSED)
        self.target.log.unlink(missing_ok=True)
        self.assertEqual(self.transfer(), self.expected(target={
            "path": str(self.copy), "board": "if-widgets", "created": {**self.created(), "route": False}}))

    def test_a_target_with_an_entry_takes_the_project_back(self):
        self.begin("to")
        self.had_before()
        out = self.transfer()
        self.assertEqual(out, self.expected(target={
            "path": str(self.copy), "board": "if-widgets", "created": {"clone": False, "board": False}}))
        self.assert_moved()

    def test_an_old_entry_gets_the_channel_and_the_notify_target_of_the_source(self):
        self.begin("to")
        self.had_before(CHANNEL2, notifyTarget=None, client="old")
        self.transfer()
        self.assert_moved()

    def test_a_missing_clone_and_board_of_an_old_entry_are_made_again(self):
        self.begin("to")
        self.had_before()
        shutil.rmtree(self.copy)
        self.edit_state(self.target, boards={})
        out = self.transfer()
        self.assertEqual(out["target"]["created"], {"clone": True, "board": True})
        self.assert_moved()

    def test_a_channel_of_another_project_on_the_target_is_refused_by_the_step_take(self):
        self.begin("to")
        self.had_before()
        file = self.box.home / "issue-flow" / "projects.json"
        data = json.loads(file.read_text())
        data["projects"].append(dict(data["projects"][0], slug="gadgets", path="/elsewhere"))
        file.write_text(json.dumps(data))
        self.assertEqual(self.fails(*self.args), "projects.py: step take failed on the target machine: project "
                         f"'gadgets' already uses discord channel {CHANNEL}" + AGAIN)

    def test_the_notify_target_none_stays_none(self):
        self.begin("to")
        self.on(self.source, "set", "--slug", "widgets", "--notify-target", "none")
        self.assertEqual(self.transfer(), self.expected())
        self.assertIsNone(self.entry(self.box)["notifyTarget"])
        self.assertEqual(json.loads((self.copy / LOCAL).read_text()), {"board": "if-widgets"})

    def test_a_project_without_a_channel_has_no_gateway_object(self):
        self.begin("to")
        self.on(self.source, "set", "--slug", "widgets", "--discord-channel", "none")
        self.no_channel = True
        self.assertEqual(self.transfer(), self.expected(
            gateway={"source": None, "target": None},
            target={"path": str(self.copy), "board": "if-widgets",
                    "created": self.created(channelPrompt=False, route=False, freeResponse=False)}))

    def test_dest_is_the_clone_folder_on_the_target(self):
        self.begin("to")
        self.copy = self.tmp / "chosen" / "folder"
        self.assertEqual(self.transfer("--dest", str(self.copy)), self.expected())
        self.assert_moved()

    def test_dest_of_a_target_with_an_entry_is_a_warning(self):
        self.begin("to")
        self.had_before()
        out = self.transfer("--dest", str(self.tmp / "chosen"))
        self.assertEqual(out["warnings"], [f"target: the project is at {self.copy} already; --dest was not used",
                                           f"target: {NO_TOKEN}", LEFT_HERE])
        self.assertFalse((self.tmp / "chosen").exists())
        self.assert_moved()

    def test_the_other_half_runs_the_installed_script_through_ssh(self):
        self.begin("to")
        self.transfer()
        calls = [json.loads(line) for line in self.ssh_log.read_text().splitlines()]
        options = ["-o", "BatchMode=yes", "-o", "ConnectTimeout=8", "-o", "ServerAliveInterval=10", "will@10.0.0.2"]
        script = 'python3 "${HERMES_HOME:-$HOME/.hermes}/issue-flow/projects.py" transfer-step '
        hermes = {"hermes": str(FIX / "hermes")}
        project = {"client": "acme", "board": "if-widgets", "discordChannel": CHANNEL,
                   "notifyTarget": f"discord:{CHANNEL}", "hold": None}
        # Each request names the move, for the records of the two machines (contract 12.190).
        state = json.loads((self.here.home / "issue-flow" / "transfers" / "widgets.json").read_text())
        move = {"from": socket.gethostname().split(".")[0].lower(), "to": "thebeast", "run": state["run"],
                "startedAt": state["startedAt"]}
        sent = [json.loads(shlex.split(call[-1].split(" --request ")[1])[0]) for call in calls]
        steps = [request.get("steps", {}) for request in sent]
        self.assertEqual([list(times) for times in steps], [[], [], ["take", "release"], ["take", "release", "back"]])
        for text in [text for times in steps for text in times.values()]:
            self.assertRegex(text, r"^\d{4}-\d\d-\d\dT\d\d:\d\d:\d\dZ$")
        requests = [("inspect", {"side": "target", "slug": "widgets", "origin": str(self.origin),
                                 "board": "if-widgets", "given": False, **move}),
                    ("take", {"slug": "widgets", "origin": str(self.origin), "project": project, "dest": None,
                              "targetHold": None, "keep": False, "backLater": True, **move}),
                    ("back", {"slug": "widgets", **move, "steps": steps[2]}),
                    ("note", {"slug": "widgets", **move, "side": "target", "steps": steps[3],
                              "todo": [{"machine": move["from"], "who": "operator",
                                        "what": "copy the files that git does not hold, such as .env"}],
                              "warnings": [NO_TOKEN]})]
        self.assertEqual(calls, [options + [f"{script}{step} --request {shlex.quote(json.dumps(dict(r, **hermes)))}"]
                                 for step, r in requests])

    def test_a_password_in_the_origin_url_is_not_sent(self):
        module = load_module()
        for url, sent in (("https://user:secret@example.com/a/b.git", "https://example.com/a/b.git"),
                          ("HTTP://token@example.com/a/b", "HTTP://example.com/a/b"),
                          ("https://user:pa@ss@example.com/a/b", "https://example.com/a/b"),
                          ("ssh://git@example.com/a/b", "ssh://git@example.com/a/b"),
                          ("git@example.com:a/b.git", "git@example.com:a/b.git"), ("/srv/a@b/c.git", "/srv/a@b/c.git")):
            self.assertEqual(module.url_without_user(url), sent)


EARLIER = ("target: 1 chat was in the channel of widgets before. It is not filed. When they belong to widgets, run: "
           "projects.py discord file-chats --slug widgets")


class ComesBack(TransferBase):
    """Contract 12.88: the target had the project before."""

    def begin_with_discord(self, way):
        self.begin(way)
        self.had_before()
        self.discord = FakeDiscord()
        self.addCleanup(self.discord.stop)
        self.env.update(DISCORD_BOT_TOKEN=TOKEN, ISSUE_FLOW_DISCORD_API=self.discord.url)
        # An entry from before there was a key `hermesProject`.
        file = self.target.home / "issue-flow" / "projects.json"
        data = json.loads(file.read_text())
        del data["projects"][0]["hermesProject"]
        file.write_text(json.dumps(data))
        self.db = self.target.home / "profiles" / "if-pm" / "state.db"
        with contextlib.closing(sqlite3.connect(str(self.db))) as con, con:
            con.execute("CREATE TABLE sessions (id TEXT, source TEXT, chat_id TEXT, origin_json TEXT, project_id TEXT, "
                        "started_at REAL)")
            con.executemany("INSERT INTO sessions VALUES (?, 'discord', ?, NULL, ?, ?)",
                            [("a", CHANNEL, None, 1), ("b", CHANNEL, "p_other", 2), ("c", CHANNEL2, None, 3)])

    def filed(self):
        with contextlib.closing(sqlite3.connect(str(self.db))) as con:
            return dict(con.execute("SELECT id, project_id FROM sessions"))

    def test_the_target_gets_the_key_files_the_chats_and_describes_the_channel(self):
        for way in ("to", "from"):
            with self.subTest(way=way):
                self.setUp()
                self.begin_with_discord(way)
                out = self.transfer()
                self.assertEqual([LEFT_HERE if way == "to" else UNSAVED], out["warnings"])
                topic = "widgets (acme): the PM of this project answers here. Name the bot and write your question to start a thread."
                guide = {"message": "500000000000000001", "topic": topic,
                         "hash": guide_mark(self.discord.messages["500000000000000001"]["content"])}
                entry = self.entry(self.target)
                self.assertEqual(("local", "p_fake", guide),
                                 (entry["owner"], entry["hermesProject"], entry["discordGuide"]))
                self.assertNotIn("discordIgnored", entry)
                self.assertEqual({"a": "p_fake", "b": "p_other", "c": None}, self.filed())
                channel = f"/channels/{CHANNEL}"
                self.assertEqual([("GET", channel), ("PATCH", channel), ("POST", f"{channel}/messages"),
                                  ("PUT", f"{channel}/messages/pins/{guide['message']}")],
                                 [(method, path) for method, path, _ in self.discord.calls()])
                self.assertEqual(topic, self.discord.topics[CHANNEL])

    def test_each_failure_is_a_warning(self):
        self.begin_with_discord("to")
        self.edit_state(self.target, projects={}, fail=["project create"])
        self.discord.script[("GET", f"/channels/{CHANNEL}")] = [(500, {}, {})]
        self.assertEqual(["target: no Hermes project was made: boom",
                          "target: the Hermes project of widgets was not found in the profile if-pm; its chats are not filed",
                          "target: the topic of the channel of widgets was not set: 500", LEFT_HERE], self.transfer()["warnings"])
        self.assertEqual("local", self.entry(self.target)["owner"])
        self.assertNotIn("hermesProject", self.entry(self.target))
        # The same command again completes it. It files no chat: the project is of this machine already.
        self.edit_state(self.target, fail=[])
        self.assertEqual([EARLIER, LEFT_HERE], self.transfer()["warnings"])
        self.assertEqual(("p_fake", None), (self.entry(self.target)["hermesProject"], self.filed()["a"]))

    def test_a_chat_that_cannot_be_filed_is_a_warning(self):
        self.begin_with_discord("to")
        self.edit_state(self.target, chats={"a": "not_found"})
        self.assertEqual(["target: 1 chat was not filed: not_found.", LEFT_HERE], self.transfer()["warnings"])

    def test_a_channel_that_is_new_on_the_target_gets_no_chat_filed(self):
        """The chats there can be of another project, also when a run before this one added the entry."""
        self.begin_with_discord("to")
        self.set_entry(self.target, discordChannel=CHANNEL2)
        self.assertEqual([EARLIER, LEFT_HERE], self.transfer()["warnings"])
        self.assertEqual({"a": None, "b": "p_other", "c": None}, self.filed())

        self.setUp()
        self.begin_with_discord("to")
        file = self.target.home / "issue-flow" / "projects.json"
        file.write_text(json.dumps({"version": 1, "projects": []}))
        self.edit_state(self.source, fail=["comment t_b"])
        self.fails(*self.args)
        self.edit_state(self.source, fail=[])
        self.assertEqual([EARLIER, LEFT_HERE], self.transfer()["warnings"])
        self.assertEqual({"a": None, "b": "p_other", "c": None}, self.filed())

    def test_a_channel_that_the_operator_of_the_source_ignores_stays_in_the_list(self):
        self.begin("to")
        file = self.source.home / "fake-config.json"
        file.write_text(json.dumps({**json.loads(file.read_text()), "discord.ignored_channels": f"{CHANNEL},111"}))
        entry = self.entry(self.source)
        self.transfer()
        self.assertEqual({**entry, "owner": "thebeast"}, self.entry(self.source))
        self.assertEqual({**HELD, "discord.ignored_channels": f"{CHANNEL},111"}, json.loads(file.read_text()))

    def test_a_target_with_another_channel_ignores_the_old_one_no_more(self):
        self.begin("to")
        self.had_before(CHANNEL2)
        file = self.target.home / "fake-config.json"
        self.assertEqual({**HELD, "discord.ignored_channels": CHANNEL2}, json.loads(file.read_text()))
        self.transfer()
        self.assert_moved()


class TransferFrom(TransferBase):
    def test_moves_the_project_without_an_entry_here(self):
        self.begin("from")
        self.assertEqual(self.transfer(), self.expected())
        self.assert_moved()

    def test_moves_the_project_with_an_entry_here(self):
        self.begin("from")
        self.had_before()
        self.assertEqual(self.transfer(), self.expected(target={
            "path": str(self.copy), "board": "if-widgets", "created": {"clone": False, "board": False}}))
        self.assert_moved()

    def test_the_default_name_is_the_short_host_name_in_lower_case(self):
        self.begin("from")
        self.args = self.args[:-2]
        self.name = os.uname().nodename.split(".")[0].lower()
        out = self.transfer()
        self.assertEqual(out["warnings"], [f"target: {NO_TOKEN}", UNSAVED.replace("laptop", self.name)])
        self.assert_moved()

    def test_the_short_host_name(self):
        module = load_module()
        with mock.patch.object(module.socket, "gethostname", return_value="TheLaptop.Example.net"):
            self.assertEqual(module.short_host_name(), "thelaptop")

    def test_there_and_back_again(self):
        self.begin("to")
        self.transfer()
        out = self.ok("transfer", "--slug", "widgets", "--no-cards", "--from", "thebeast", "--as", "laptop")
        self.assertEqual((out["pushed"], out["commented"], out["left"]["cards"]), ([], [], []))
        self.assertEqual((self.entry(self.here)["owner"], self.entry(self.box)["owner"]), ("local", "laptop"))
        self.assertEqual(json.loads((self.box.home / "fake-config.json").read_text()), IGNORES)
        self.assertEqual(json.loads((self.here.home / "fake-config.json").read_text())
                         ["discord.free_response_channels"], CHANNEL)


class SaysBack(TransferBase):
    """Contract 12.177: a card of a project that came back says so."""

    def marked(self, side, **cards):
        """Put cards on the board of one machine. Each value is (status, comment, ...)."""
        self.edit_state(side, cards={"if-widgets": [
            {"id": card, "title": card, "status": status,
             "comments": [{"author": "user", "body": body, "created_at": n} for n, body in enumerate(bodies)]}
            for card, (status, *bodies) in cards.items()]})

    def table(self, name):
        """One card for each row of the table of 12.177, for the machine `name`, and two closed cards."""
        self.rows = {
            "t_none": ("blocked",),
            "t_note": ("blocked", "a note"),
            "t_same": ("blocked", moved(name)),
            "t_then": ("review", moved(name), "a later note"),
            "t_other": ("blocked", moved("otherbox")),
            "t_last": ("blocked", moved(name), moved("otherbox")),
            "t_back": ("blocked", moved(name), BACK),
            "t_again": ("blocked", BACK, moved(name)),
            "t_done": ("done", moved("otherbox")),
            "t_gone": ("archived", moved("otherbox")),
        }
        return self.rows

    def added(self, text, *cards):
        """The comments of `table` with `text` at the end of each of `cards`."""
        out = {card: [*bodies, *([text] if card in cards else [])] for card, (_, *bodies) in self.rows.items()}
        return {card: bodies for card, bodies in out.items() if bodies}

    def back(self):
        return self.ok("transfer", "--slug", "widgets", "--no-cards", "--from", "thebeast", "--as", "laptop")

    def set_local(self):
        return self.ok("set", "--slug", "widgets", "--owner", "local")

    def test_there_and_back_and_there_again(self):
        self.begin("to")
        self.cards(self.source, t_a="blocked")
        self.transfer()
        out = self.back()
        self.assertEqual(out["commentedBack"], ["t_a"])
        self.assertEqual(self.comments(self.here), {"t_a": [moved("thebeast"), BACK]})
        self.assertEqual(self.back()["commentedBack"], [])
        self.assertEqual(self.comments(self.here), {"t_a": [moved("thebeast"), BACK]})
        out = self.transfer()
        self.assertEqual((out["commented"], out["commentedBack"]), (["t_a"], []))
        self.assertEqual(self.comments(self.here), {"t_a": [moved("thebeast"), BACK, moved("thebeast")]})

    def test_the_way_back_follows_the_table(self):
        self.begin("from")
        self.had_before()
        self.marked(self.target, **self.table("laptop"))
        got = ("t_same", "t_then", "t_other", "t_last", "t_again")
        self.assertEqual(self.transfer()["commentedBack"], list(got))
        self.assertEqual(self.comments(self.target), self.added(BACK, *got))
        self.assertEqual(self.transfer()["commentedBack"], [])
        self.assertEqual(self.comments(self.target), self.added(BACK, *got))

    def test_the_step_release_follows_the_table(self):
        self.begin("to")
        self.marked(self.source, **self.table("thebeast"))
        got = ("t_none", "t_note", "t_other", "t_last", "t_back")
        self.assertEqual(self.transfer()["commented"], list(got))
        self.assertEqual(self.comments(self.source), self.added(moved("thebeast"), *got))

    def test_a_target_without_an_entry_comments_the_board_of_an_earlier_entry(self):
        self.begin("from")
        self.marked(self.target, t_a=("blocked", moved("laptop")))
        self.assertEqual(self.transfer()["commentedBack"], ["t_a"])
        self.assertEqual(self.comments(self.target), {"t_a": [moved("laptop"), BACK]})

    def test_set_owner_local_of_an_entry_of_another_machine_or_of_this_one(self):
        for away, channel in ((True, True), (True, False), (False, True), (False, False)):
            with self.subTest(away=away, channel=channel):
                self.setUp()
                self.begin("to")
                if not channel:
                    self.on(self.here, "set", "--slug", "widgets", "--discord-channel", "none")
                if away:
                    self.on(self.here, "set", "--slug", "widgets", "--owner", "elsewhere")
                self.marked(self.here, t_a=("blocked", moved("elsewhere")), t_b=("blocked",),
                            t_c=("done", moved("elsewhere")))
                out = self.set_local()
                self.assertEqual(out["commentedBack"], ["t_a"])
                self.assertEqual(self.comments(self.here), {"t_a": [moved("elsewhere"), BACK],
                                                            "t_c": [moved("elsewhere")]})
                self.assertNotIn("commentedBack", self.set_local())
                self.assertEqual(len(self.comments(self.here)["t_a"]), 2)

    def test_a_card_that_fails_is_a_warning_and_the_move_ends_done(self):
        self.begin("from")
        self.had_before()
        self.marked(self.target, **{card: ("blocked", moved("laptop")) for card in ("t_a", "t_b", "t_c", "t_d")})
        self.edit_state(self.target, fail=["comment t_b", "show t_c"])
        out = self.transfer()
        self.assertEqual(out["commentedBack"], ["t_a", "t_d"])
        self.assertEqual(out["warnings"], [f"target: {NO_TOKEN}", f"target: card t_b {NO_BACK}{BOOM}",
                                           f"target: card t_c {NO_BACK}{BOOM}", UNSAVED])
        self.assertEqual(self.entry(self.target)["owner"], "local")
        self.assertEqual(self.ok("transfer-status", "--slug", "widgets")["state"], "done")

    def test_a_board_that_cannot_be_listed_is_a_warning_and_the_move_ends_done(self):
        self.begin("from")
        self.had_before()
        self.marked(self.target, t_a=("blocked", moved("laptop")))
        self.edit_state(self.target, fail=["--board if-widgets list"])
        out = self.transfer()
        self.assertEqual(out["commentedBack"], [])
        self.assertEqual(out["warnings"], [f"target: {NO_TOKEN}",
                                           f"target: the cards of board if-widgets {NO_BACK}{BOOM}", UNSAVED])
        self.assertEqual(self.entry(self.target)["owner"], "local")
        self.assertEqual(self.ok("transfer-status", "--slug", "widgets")["state"], "done")

    def test_set_owner_local_with_a_board_that_cannot_be_listed(self):
        self.begin("to")
        self.marked(self.here, t_a=("blocked", moved("elsewhere")))
        self.edit_state(self.here, fail=["--board if-widgets list"])
        out = self.set_local()
        self.assertNotIn("commentedBack", out)
        self.assertEqual(out["warnings"], [NO_TOKEN, f"the cards of board if-widgets {NO_BACK}{BOOM}"])

    # -- contract 12.179 --

    def calls_of(self, side):
        """The words of each call of the fake `hermes` on one machine, in order."""
        return [" ".join(json.loads(line)["argv"]) for line in side.log.read_text().splitlines()]

    def drop_project(self, side):
        """Take `hermesProject` out of the entry, so that the way back asks Hermes for the project."""
        file = side.home / "issue-flow" / "projects.json"
        data = json.loads(file.read_text())
        del data["projects"][0]["hermesProject"]
        file.write_text(json.dumps(data))

    def board_meta(self, side, **changes):
        state = json.loads(side.state.read_text())
        state["boards"]["if-widgets"].update(changes)
        side.state.write_text(json.dumps(state))

    def assert_comments_last(self, side):
        calls = self.calls_of(side)
        project = [n for n, call in enumerate(calls) if call.startswith("project ")]
        comments = [n for n, call in enumerate(calls) if call.startswith("kanban --board if-widgets comment ")]
        self.assertTrue(project and comments, calls)
        self.assertLess(max(project), min(comments), calls)

    def test_set_owner_local_comments_after_the_hermes_project_and_the_channel(self):
        self.begin("to")
        self.on(self.here, "set", "--slug", "widgets", "--owner", "elsewhere")
        self.drop_project(self.here)
        self.marked(self.here, t_a=("blocked", moved("elsewhere")))
        self.here.log.write_text("")
        out = self.set_local()
        self.assert_comments_last(self.here)
        self.assertEqual((out["commentedBack"], out["warnings"]), (["t_a"], [NO_TOKEN]))
        self.assertEqual(self.comments(self.here), {"t_a": [moved("elsewhere"), BACK]})

    def test_a_transfer_to_a_target_with_an_entry_comments_after_the_hermes_project_and_the_channel(self):
        self.begin("from")
        self.had_before()
        self.drop_project(self.target)
        self.marked(self.target, t_a=("blocked", moved("laptop")))
        self.target.log.write_text("")
        out = self.transfer()
        self.assert_comments_last(self.target)
        self.assertEqual((out["commentedBack"], out["warnings"]), (["t_a"], [f"target: {NO_TOKEN}", UNSAVED]))

    def test_the_comments_are_read_side_by_side_and_written_in_the_order_of_the_board(self):
        module = load_module()
        jobs = module.KANBAN_JOBS
        cards = [f"t_{n:02}" for n in range(2 * jobs)]
        # Each read waits for `jobs` reads. So one read after the other breaks the barrier.
        together = threading.Barrier(jobs, timeout=10)
        later_ended = threading.Event()
        lock, running, peak, events = threading.Lock(), [0], [0], []

        def read(home, board, card):
            with lock:
                running[0] += 1
                peak[0] = max(peak[0], running[0])
            together.wait()
            if card == cards[0]:        # the first card ends after the second one
                later_ended.wait(10)
            with lock:
                running[0] -= 1
                events.append(("read", card))
            if card == cards[1]:
                later_ended.set()
            if card in (cards[0], cards[1]):
                raise module.ProjectsError(f"no {card}")
            return [moved("elsewhere")]

        def write(home, board, card, text):
            self.assertIs(threading.current_thread(), threading.main_thread())
            events.append(("write", card))
            if card == cards[3]:
                raise module.ProjectsError(f"no {card}")

        with mock.patch.object(module, "open_cards", lambda home, board: [{"id": card} for card in cards]), \
                mock.patch.object(module, "card_comments", read), \
                mock.patch.object(module, "add_comment", write), \
                mock.patch.object(module, "list_boards", lambda home: {}):
            out = module.say_back(None, {"project": {"board": "if-widgets", "path": "/w"}})
        self.assertEqual(peak[0], jobs)
        self.assertLess(events.index(("read", cards[1])), events.index(("read", cards[0])))
        self.assertEqual([card for kind, card in events if kind == "write"], cards[2:])
        self.assertEqual(out["commentedBack"], [cards[2], *cards[4:]])
        self.assertEqual(out["warnings"], [f"card {card} {NO_BACK}no {card}"
                                           for card in (cards[0], cards[1], cards[3])])

    def refused_board(self, reason, **meta):
        """Come back to a board with these values, and assert that no card gets the comment."""
        self.begin("to")
        self.on(self.here, "set", "--slug", "widgets", "--owner", "elsewhere")
        self.marked(self.here, t_a=("blocked", moved("elsewhere")), t_b=("blocked", moved("elsewhere")))
        self.board_meta(self.here, **meta)
        r = self.cli("set", "--slug", "widgets", "--owner", "local")
        self.assertEqual((r.returncode, r.stderr), (0, ""))
        out = json.loads(r.stdout)
        self.assertNotIn("commentedBack", out)
        self.assertEqual(out["warnings"], [NO_TOKEN, f"the cards of board if-widgets {NO_BACK}{reason}"])
        self.assertEqual(self.comments(self.here), {"t_a": [moved("elsewhere")], "t_b": [moved("elsewhere")]})
        self.assertEqual(self.entry(self.here)["owner"], "local")

    def test_a_board_of_another_folder_gets_no_comment(self):
        self.refused_board("the board belongs to another folder: /srv/other", default_workdir="/srv/other")

    def test_an_archived_board_gets_no_comment(self):
        self.refused_board("the board is archived", archived=True, default_workdir="/srv/other")

    def test_a_list_of_the_boards_that_fails_is_the_warning_of_the_board(self):
        self.begin("to")
        self.marked(self.here, t_a=("blocked", moved("elsewhere")))
        self.edit_state(self.here, fail=["kanban boards list"])
        out = self.set_local()
        self.assertNotIn("commentedBack", out)
        self.assertEqual(out["warnings"], [
            NO_TOKEN, f"the cards of board if-widgets {NO_BACK}{FIX / 'hermes'} kanban boards failed: boom"])
        self.assertEqual(self.comments(self.here), {"t_a": [moved("elsewhere")]})

    def test_no_card_that_needs_the_comment_means_no_look_at_the_boards(self):
        self.begin("to")
        self.marked(self.here, t_a=("blocked",), t_b=("blocked", moved("elsewhere"), BACK),
                    t_c=("done", moved("elsewhere")))
        self.here.log.write_text("")
        self.set_local()
        calls = self.calls_of(self.here)
        self.assertIn("kanban --board if-widgets show t_b --json", calls)
        self.assertEqual([call for call in calls if call.startswith("kanban boards ")], [])

    def test_a_target_of_an_older_version_gives_an_empty_list(self):
        self.begin("to")
        # Such a target ignores `backLater`, and its output has no key `commentedBack` (contract 12.185).
        script, text = self.box.home / "issue-flow" / "projects.py", SCRIPT.read_text()
        for old, new in (('later = request.get("backLater") is True', "later = False"),
                         ('{"commentedBack": out.get("commentedBack", [])}', "{}")):
            self.assertIn(old, text)
            text = text.replace(old, new)
        script.write_text(text)
        self.assertEqual(self.transfer(), self.expected())
        self.assertNotIn("transfer-step back", self.ssh_log.read_text())
        self.assert_moved()


class SourceSilentFirst(TransferBase):
    """Contract 12.185: the `Back:` comments of a transfer come after the source is silent."""

    marked = SaysBack.marked
    calls_of = SaysBack.calls_of
    TOOK = {"clone": False, "board": False}

    def wrap(self, side, words, action):
        """Give one machine a `hermes` that runs the shell text `action` at each call with `words`."""
        script = self.tmp / "wrapped-hermes"
        script.write_text(f'#!/bin/sh\ncase "$*" in *"{words}"*) {action};; esac\nexec "{FIX / "hermes"}" "$@"\n')
        script.chmod(0o755)
        if side is self.here:
            self.env["ISSUE_FLOW_HERMES_BIN"] = str(script)
        else:
            file = self.home / "gateway-connections.json"
            data = json.loads(file.read_text())
            data["connections"][0]["remoteHermesPath"] = str(script)
            file.write_text(json.dumps(data))

    def back_ssh(self, action):
        """Give `ssh` the shell text `action` for the step `back`, and the fake for each other call."""
        script = self.tmp / "wrapped-ssh"
        script.write_text(f'#!/bin/sh\ncase "$*" in *"transfer-step back "*) {action};; esac\n'
                          f'exec "{FIX / "ssh"}" "$@"\n')
        script.chmod(0o755)
        self.env["ISSUE_FLOW_SSH_BIN"] = str(script)

    def box_script(self, old, new):
        """Change one line of the installed projects.py of the other machine."""
        script = self.box.home / "issue-flow" / "projects.py"
        text = script.read_text()
        self.assertEqual(text.count(old), 1)
        script.write_text(text.replace(old, new))

    def came_back(self, way, *cards):
        """A target with an entry, whose cards say that the project moved."""
        self.begin(way)
        self.had_before()
        self.marked(self.target, **{card: ("blocked", moved(self.name)) for card in cards})

    def moved_back(self, commented, *warnings):
        """The output of a move to a target with an entry. `warnings` follow the one of `take`."""
        out = self.expected(target={"path": str(self.copy), "board": "if-widgets", "created": self.TOOK},
                            commentedBack=commented)
        out["warnings"][1:1] = warnings
        return out

    def assert_silent_before_the_first_comment(self, way):
        self.came_back(way, "t_a", "t_b")
        # Both machines write one log, so that it has the order of their calls.
        self.env["FAKE_SSH_HERMES_LOG"] = str(self.here.log)
        self.here.log.write_text("")
        cp, source = shutil.which("cp"), self.source.home
        self.wrap(self.target, "comment t_a Back:",
                  f"{cp} '{source}/issue-flow/projects.json' '{self.tmp}/registry'; "
                  f"{cp} '{source}/fake-config.json' '{self.tmp}/config'")
        self.assertEqual(self.transfer(), self.moved_back(["t_a", "t_b"]))
        # What the source had when the first `Back:` comment was written.
        (entry,) = json.loads((self.tmp / "registry").read_text())["projects"]
        self.assertEqual((entry["owner"], entry["discordIgnored"]), (self.name, True))
        self.assertEqual(json.loads((self.tmp / "config").read_text()), IGNORES)
        calls = [(record["home"], " ".join(record["argv"]))
                 for record in map(json.loads, self.here.log.read_text().splitlines())]
        ignored = next(n for n, (home, call) in enumerate(calls)
                       if home == str(source) and call.startswith("config set discord.ignored_channels "))
        said = next(n for n, (home, call) in enumerate(calls)
                    if home == str(self.target.home) and " comment t_a Back:" in call)
        self.assertLess(ignored, said)
        self.assertEqual(self.comments(self.target), {card: [moved(self.name), BACK] for card in ("t_a", "t_b")})

    def test_to_a_target_with_an_entry_the_source_is_silent_before_the_first_back_comment(self):
        self.assert_silent_before_the_first_comment("to")

    def test_from_a_source_that_is_silent_before_the_first_back_comment(self):
        self.assert_silent_before_the_first_comment("from")

    def test_a_target_without_an_entry_gets_the_back_comments_after_release(self):
        self.begin("to")
        self.marked(self.target, t_a=("blocked", moved("thebeast")))
        self.env["FAKE_SSH_HERMES_LOG"] = str(self.here.log)
        self.here.log.write_text("")
        self.assertEqual(self.transfer(), self.expected(commentedBack=["t_a"]))
        calls = self.calls_of(self.here)
        ignored = next(n for n, call in enumerate(calls)
                       if call.startswith("config set discord.ignored_channels "))
        said = next(n for n, call in enumerate(calls) if " comment t_a Back:" in call)
        self.assertLess(ignored, said)
        self.assertEqual(self.comments(self.target), {"t_a": [moved("thebeast"), BACK]})

    def take(self, **more):
        """Run the step `take` on the target, as a caller does. Gives its output."""
        found = self.on(self.source, "transfer-step", "inspect", "--request",
                        json.dumps({"side": "source", "slug": "widgets", "target": self.name}))
        return self.on(self.target, "transfer-step", "take", "--request", json.dumps(
            {"slug": "widgets", "origin": found["origin"], "project": found["project"], "dest": None,
             "keep": False, **more}))

    def taken(self, created, **said):
        return {"target": {"path": str(self.copy), "board": "if-widgets", "created": created}, **said,
                "gateway": None, "warnings": [NO_TOKEN]}

    def test_a_caller_without_backLater_gets_the_comments_from_take(self):
        self.came_back("to", "t_a")
        self.assertEqual(self.take(), self.taken(self.TOOK, commentedBack=["t_a"]))
        self.assertEqual(self.comments(self.target), {"t_a": [moved("thebeast"), BACK]})

    def test_take_with_backLater_reads_and_writes_no_comment(self):
        for entry in (True, False):
            with self.subTest(entry=entry):
                self.setUp()
                self.begin("to")
                if entry:
                    self.had_before()
                self.marked(self.target, t_a=("blocked", moved("thebeast")))
                self.target.log.write_text("")
                created = self.TOOK if entry else self.created()
                self.assertEqual(self.take(backLater=True), self.taken(created, backLater=True))
                self.assertEqual(self.comments(self.target), {"t_a": [moved("thebeast")]})
                self.assertEqual([call for call in self.calls_of(self.target)
                                  if call.startswith("kanban --board ")], [])

    def test_a_target_that_ignores_backLater_is_asked_for_no_step_back(self):
        self.came_back("to", "t_a")
        self.box_script('later = request.get("backLater") is True', "later = False")
        self.assertEqual(self.transfer(), self.moved_back(["t_a"]))
        self.assertNotIn("transfer-step back", self.ssh_log.read_text())
        self.assertEqual(self.comments(self.target), {"t_a": [moved("thebeast"), BACK]})

    def failed_back(self, reason):
        """The move is done, and the comments that did not come are one warning."""
        self.assertEqual(self.transfer(), self.moved_back(
            [], f"target: the cards of board if-widgets {NO_BACK}{reason}"))
        self.assertEqual(self.ok("transfer-status", "--slug", "widgets")["state"], "done")
        self.assertEqual(self.comments(self.target), {"t_a": [moved("thebeast")]})

    def test_a_machine_that_does_not_answer_the_step_back_is_a_warning(self):
        self.came_back("to", "t_a")
        self.back_ssh("echo 'Connection refused' >&2; exit 255")
        self.failed_back("machine 'thebeast' gave no answer: Connection refused")

    def test_a_step_back_that_ends_with_an_error_is_a_warning(self):
        self.came_back("to", "t_a")
        self.box_script('out = say_back(home, {"project": find(load_registry(home), request["slug"])})',
                        'raise ProjectsError("the registry is broken")')
        self.failed_back("the registry is broken")

    def killed_and_run_again(self, *extra):
        """A move that is killed during the comments, and the run after it, which writes only the missing ones."""
        cards = ("t_a", "t_b", "t_c")
        self.came_back("from", *cards)
        real = self.env["ISSUE_FLOW_HERMES_BIN"]
        # In a move from box, the step `back` runs in the process of the move, which is the parent of `hermes`.
        self.wrap(self.here, "comment t_b Back:", "kill -9 $PPID; exit 1")
        self.assertEqual(self.cli(*self.args).returncode, -9)
        self.env["ISSUE_FLOW_HERMES_BIN"] = real
        status = self.ok("transfer-status", "--slug", "widgets")
        self.assertEqual((status["state"], status["step"], status["side"]), ("stopped", "release", "source"))
        self.assertEqual(self.comments(self.target),
                         {"t_a": [moved("laptop"), BACK], "t_b": [moved("laptop")], "t_c": [moved("laptop")]})
        self.assertEqual(self.transfer(*extra)["commentedBack"], ["t_b", "t_c"])
        self.assertEqual(self.comments(self.target), {card: [moved("laptop"), BACK] for card in cards})
        self.assertEqual(self.ok("transfer-status", "--slug", "widgets")["state"], "done")

    def test_the_same_command_after_a_killed_move_writes_only_the_missing_comments(self):
        self.killed_and_run_again()

    def test_continue_after_a_killed_move_writes_only_the_missing_comments(self):
        self.killed_and_run_again("--continue")


class HermesPath(TransferBase):
    """The saved path of `hermes` on the other machine (contract 12.44)."""

    def moves_with(self, path, file):
        """Each step on the other machine uses the `hermes` at `file` when `path` is saved."""
        for _ in self.both_ways():
            there = self.tmp / "home-there"
            there.mkdir()
            self.env["FAKE_SSH_USER_HOME"] = str(there)
            config = self.home / "gateway-connections.json"
            data = json.loads(config.read_text())
            data["connections"][0]["remoteHermesPath"] = path.format(tmp=self.tmp)
            config.write_text(json.dumps(data))
            hermes = Path(file.format(tmp=self.tmp, there=there))
            hermes.parent.mkdir(parents=True, exist_ok=True)
            hermes.symlink_to(FIX / "hermes")
            self.assertEqual(self.transfer(), self.expected())
            self.assert_moved()
            self.assertEqual(list(self.tmp.rglob("ran")), [])

    def test_a_tilde_is_the_home_directory_of_the_other_machine(self):
        self.moves_with("~/x/hermes", "{there}/x/hermes")

    def test_a_path_with_shell_characters_is_used_as_it_is_and_nothing_in_it_runs(self):
        path = "{tmp}/$HOME/it's \"a\" $(touch ran) `touch ran`/hermes"
        self.moves_with(path, path)

    def test_an_unknown_host_key_stops_the_transfer_with_the_command(self):
        for _ in self.both_ways():
            self.env.update(FAKE_SSH_MODE="fail", FAKE_SSH_STDERR="Host key verification failed.")
            self.refuses("machine 'thebeast' gave no answer: the host key of 10.0.0.2 is not known here; "
                         'run "ssh will@10.0.0.2" once as this user and check the key')


class StartableCards(TransferBase):
    """The one refusal for the cards that Hermes can start (contract 12.187)."""

    IN_REVIEW = startable(REVIEW)
    DUE = {"status": "scheduled", "scheduled_until": 1893456000}
    WAITS = {"status": "scheduled", "scheduled_until": None}
    # One card of each state, and the part of the text that names it. The settings are not set.
    STATES = (("running", RUNNING), ("ready", READY), (DUE, DEADLINE), ({"status": "scheduled"}, DEADLINE),
              ("triage", TRIAGE), ("review", REVIEW), ("todo", TODO))

    def unset(self):
        """Remove both settings of the source, so that Hermes takes them as true."""
        self.dispatch_reviews(self.source, None)
        self.decompose(self.source, None)

    def test_a_card_in_each_state_is_named_with_its_step(self):
        self.begin("to")
        self.unset()
        for status, part in self.STATES:
            with self.subTest(status=status):
                self.cards(self.source, t_a=status, t_b="blocked")
                self.refuses(startable(part.format("t_a")))

    def test_a_board_with_a_card_in_each_state_names_all_of_them_in_one_text(self):
        for _ in self.both_ways():
            self.unset()
            self.cards(self.source, **{f"t_{number}": status for number, (status, _) in enumerate(self.STATES)})
            self.refuses(startable(
                RUNNING.format("t_0"), READY.format("t_1"), DEADLINE.format("t_2, t_3"), TRIAGE.format("t_4"),
                REVIEW.format("t_5"), TODO.format("t_6")))

    def test_the_parts_keep_their_order_whatever_the_order_of_the_cards(self):
        self.begin("to")
        self.unset()
        self.cards(self.source, t_a="todo", t_b="review", t_c="triage", t_d="ready", t_e="running")
        self.refuses(startable(RUNNING.format("t_e"), READY.format("t_d"), TRIAGE.format("t_c"), REVIEW.format("t_b"),
                               TODO.format("t_a")))

    def test_a_scheduled_card_without_a_deadline_is_transferred(self):
        for _ in self.both_ways():
            self.cards(self.source, t_a=self.WAITS, t_b="blocked")
            self.assertEqual(self.transfer()["commented"], ["t_a", "t_b"])

    def test_a_card_in_triage_is_refused_unless_auto_decompose_is_false(self):
        for _ in self.both_ways():
            self.cards(self.source, t_a="triage", t_b="blocked", t_c="triage")
            for value in (None, True, "false"):
                self.decompose(self.source, value)
                self.refuses(startable(TRIAGE.format("t_a, t_c")))
            self.decompose(self.source, False)
            self.assertEqual(self.transfer()["commented"], ["t_a", "t_b", "t_c"])

    def test_a_card_in_review_is_refused_unless_review_dispatch_is_false(self):
        for _ in self.both_ways():
            self.cards(self.source, t_a="review", t_b="blocked", t_c="review")
            for value in (None, True, "false"):
                self.dispatch_reviews(self.source, value)
                self.refuses(self.IN_REVIEW.format("t_a, t_c"))
                self.refuses(self.IN_REVIEW.format("t_a, t_c"), "--dry-run")
            self.dispatch_reviews(self.source, False)
            self.assertEqual(self.transfer()["commented"], ["t_a", "t_b", "t_c"])

    def test_a_card_in_todo_is_refused(self):
        for _ in self.both_ways():
            self.cards(self.source, t_a="todo", t_b="blocked", t_c="todo", t_d="done")
            self.refuses(startable(TODO.format("t_a, t_c")))
            self.refuses(startable(TODO.format("t_a, t_c")), "--dry-run")

    def test_the_dry_run_and_the_step_release_give_the_same_text(self):
        self.begin("to")
        self.unset()
        self.cards(self.source, t_a="ready", t_b=self.DUE, t_c="triage")
        text = startable(READY.format("t_a"), DEADLINE.format("t_b"), TRIAGE.format("t_c"))
        self.refuses(text, "--dry-run")
        module = load_module()
        before = self.photo()
        with mock.patch.dict(os.environ, self.env), self.assertRaises(module.ProjectsError) as caught:
            module.step_release(self.source.home, {"slug": "widgets", "target": "thebeast"})
        self.assertEqual(str(caught.exception), text)
        self.assertEqual(self.photo(), before)

    def test_a_project_with_only_blocked_cards_is_transferred(self):
        for _ in self.both_ways():
            self.cards(self.source, t_a="blocked", t_b="blocked", t_c="blocked")
            self.assertEqual(self.transfer(), self.expected())
            self.assert_moved()

    def test_a_setting_is_not_read_without_a_card_that_needs_it(self):
        for _ in self.both_ways():
            self.unset()
            self.cards(self.source, t_a="blocked", t_b=self.WAITS)
            self.assertEqual(self.transfer()["commented"], ["t_a", "t_b"])
            log = self.source.log.read_text()
            self.assertNotIn("review_dispatch", log)
            self.assertNotIn("auto_decompose", log)

    def changes_during_the_push(self, reason, dispatch, **statuses):
        """The cards get `statuses` after step 1. Step 4 then stops and changes nothing on the source."""
        for _ in self.both_ways():
            before = self.source.state.read_text()
            self.cards(self.source, **statuses)
            later = self.tmp / "later.json"
            later.write_text(self.source.state.read_text())
            self.source.state.write_text(before)
            config = self.tmp / "later-config.json"
            stored = json.loads((self.source.home / "fake-config.json").read_text())
            config.write_text(json.dumps(dict(stored, **{"kanban.review_dispatch": dispatch})))
            copy = shutil.which("cp")
            hook = self.origin / "hooks" / "post-receive"
            hook.parent.mkdir(exist_ok=True)
            hook.write_text(f"#!/bin/sh\n{copy} '{later}' '{self.source.state}'\n"
                            f"{copy} '{config}' '{self.source.home}/fake-config.json'\n")
            hook.chmod(0o755)
            files = [self.source.home / "issue-flow" / "projects.json", self.source.home / "config.yaml",
                     self.repo / LOCAL]
            unchanged = [file.read_bytes() for file in files]
            self.assertEqual(self.fails(*self.args),
                             f"projects.py: step release failed on the source machine: {reason}{AGAIN}")
            self.assertEqual([file.read_bytes() for file in files], unchanged)
            self.assertEqual(self.source.state.read_text(), later.read_text())
            hook.unlink()
            self.source.state.write_text(before)
            self.dispatch_reviews(self.source, False)
            self.transfer()
            self.assert_moved()

    def test_step_4_refuses_a_card_that_came_to_triage(self):
        self.changes_during_the_push(startable(TRIAGE.format("t_b")),
                                     False, t_a="blocked", t_b="triage")

    def test_step_4_refuses_a_card_that_came_to_todo(self):
        self.changes_during_the_push(startable(TODO.format("t_b, t_c")), False, t_a="blocked", t_b="todo", t_c="todo")

    def test_step_4_refuses_a_card_in_review_when_the_setting_changed(self):
        self.changes_during_the_push(self.IN_REVIEW.format("t_b"), True, t_a="blocked", t_b="review")

    def refuses_all_of_a_thousand(self, status, text):
        """`--from` gives `text` with 1000 ids of cards in `status`, so `ssh` did not cut the refusal."""
        self.begin("from")
        ids = [f"t_{number:08x}" for number in range(1000)]
        self.cards(self.source, **dict.fromkeys(ids, status))
        self.refuses(text.format(", ".join(ids)))

    def test_a_refusal_of_1000_cards_in_todo_arrives_whole_from_the_other_machine(self):
        self.refuses_all_of_a_thousand("todo", startable(TODO))

    def test_a_refusal_of_1000_cards_that_can_start_arrives_whole_from_the_other_machine(self):
        self.refuses_all_of_a_thousand(
            "ready", startable(READY))


class BoardErrors(TransferBase):
    """The board of the target stops the step `take` before it changes anything (contract 12.44)."""

    def stops(self, text, **board):
        for _ in self.both_ways():
            for known in (False, True):
                if known:
                    self.had_before()
                meta = {"slug": "if-widgets", "name": "If-Widgets", "archived": False, "default_workdir": None}
                self.edit_state(self.target, boards={"if-widgets": dict(meta, **board)})
                files = [self.target.home / "issue-flow" / "projects.json", self.target.state,
                         self.target.home / "config.yaml"]
                before = [file.read_bytes() if file.exists() else None for file in files]
                self.assertEqual(self.fails(*self.args),
                                 f"projects.py: step take failed on the target machine: {text}{AGAIN}")
                self.assertEqual([file.read_bytes() if file.exists() else None for file in files], before)
                self.assertEqual(self.copy.exists(), known)
                self.assertEqual(self.entry(self.source)["owner"], "local")
                self.edit_state(self.target, boards={})

    def test_an_archived_board(self):
        self.stops("the board 'if-widgets' on the target is archived; restore or delete it there first",
                   archived=True)

    def test_a_board_of_another_folder(self):
        self.stops("the board 'if-widgets' on the target belongs to another folder: /srv/old",
                   default_workdir="/srv/old")

    def moves_to_the_board_of(self, folder, *extra):
        self.edit_state(self.target, boards={"if-widgets": {
            "slug": "if-widgets", "name": "If-Widgets", "archived": False, "default_workdir": str(folder)}})
        target = self.transfer(*extra)["target"]
        self.assertEqual((target["path"], target["created"]["board"]), (str(folder), False))

    def test_a_board_of_the_folder_of_the_client_is_taken(self):
        self.begin("to")
        self.on(self.target, "client", "add", "--slug", "acme", "--data-dir", str(self.tmp / "data"))
        self.moves_to_the_board_of(self.tmp / "data" / "acme" / "widgets")

    def test_a_board_of_the_folder_of_dest_is_taken(self):
        self.begin("to")
        self.moves_to_the_board_of(self.tmp / "chosen", "--dest", str(self.tmp / "chosen"))


class Refusals(TransferBase):
    def test_a_source_that_does_not_own_the_project(self):
        for _ in self.both_ways():
            self.set_entry(self.source, owner="x")
            self.refuses("project 'widgets' is not owned by the source machine; its owner there is 'x'")

    def test_cards_that_run_or_can_start(self):
        for _ in self.both_ways():
            self.cards(self.source, t_a="running", t_b="ready", t_c="blocked", t_d="scheduled")
            self.refuses(startable(RUNNING.format("t_a"), READY.format("t_b"), DEADLINE.format("t_d")))

    def test_a_default_branch_that_is_ahead(self):
        for _ in self.both_ways():
            self.commit(2)
            self.refuses("branch main is ahead of origin/main by 2 commit(s); "
                         "a transfer never pushes the default branch")

    def test_a_branch_that_has_diverged_from_a_commit_that_was_never_fetched(self):
        for _ in self.both_ways():
            other = self.tmp / "other"
            self.git("clone", "-q", str(self.origin), str(other))
            self.git("switch", "-q", "-c", "issue/5-x", cwd=other)
            self.commit(3, cwd=other)
            self.git("push", "-q", "origin", "issue/5-x", cwd=other)
            self.refuses("branch issue/5-x and origin/issue/5-x have diverged; settle that first")

    def test_a_diverged_branch_whose_commits_are_on_another_branch_of_origin(self):
        self.begin("to")
        self.git("push", "-q", "origin", "issue/5-x", cwd=self.repo)
        self.branch("issue/6-y")
        self.git("push", "-q", "origin", "issue/6-y", cwd=self.repo)
        self.git("branch", "-f", "issue/5-x", "issue/6-y", cwd=self.repo)
        self.refuses("branch issue/5-x and origin/issue/5-x have diverged; settle that first")

    def test_another_repository_on_the_target(self):
        for _ in self.both_ways():
            other = self.make_bare("acme", "gadgets")
            self.on(self.target, "add", "--slug", "widgets", "--client", "acme", "--clone", str(other))
            self.refuses("project 'widgets' on the target is another project")

    def test_another_repository_on_the_target_without_its_clone(self):
        self.begin("to")
        other = self.make_bare("acme", "gadgets")
        self.on(self.target, "add", "--slug", "widgets", "--client", "acme", "--clone", str(other))
        shutil.rmtree(self.copy)
        self.refuses("project 'widgets' on the target is another project")

    def test_another_board_on_the_target(self):
        for _ in self.both_ways():
            self.had_before(board="if-other")
            self.refuses("project 'widgets' on the target is another project")

    def test_a_script_on_the_other_machine_without_the_command(self):
        for _ in self.both_ways():
            script = self.box.home / "issue-flow" / "projects.py"
            script.write_text(script.read_text().replace('"transfer-step"', '"unknown-step"'))
            self.refuses("the projects.py on machine 'thebeast' is too old for a transfer; "
                         "install this version there first")

    def test_a_project_that_the_target_gave_to_a_third_machine(self):
        self.begin("to")
        self.transfer()
        self.set_entry(self.box, owner="aibox")
        self.refuses("project 'widgets' on the target is owned by 'aibox'; the source gave it away before")

    def test_a_slug_that_the_source_does_not_have(self):
        for _ in self.both_ways():
            self.args[2] = "gadgets"
            self.refuses("no project with slug 'gadgets' on the source machine")

    def test_an_origin_without_a_default_branch(self):
        self.begin("to")
        self.git("symbolic-ref", "HEAD", "refs/elsewhere/main", cwd=self.origin)
        self.git("update-ref", "refs/elsewhere/main", "refs/heads/main", cwd=self.origin)
        self.refuses(f"origin of {self.repo} names no default branch")

    def test_a_machine_that_does_not_answer(self):
        self.begin("to")
        self.env.update(FAKE_SSH_MODE="fail", FAKE_SSH_STDERR="ssh: connect to host 10.0.0.2 port 22: No route to host")
        self.refuses("machine 'thebeast' gave no answer: ssh: connect to host 10.0.0.2 port 22: No route to host")

    def test_a_project_that_was_given_to_the_target_by_hand_is_taken(self):
        self.begin("to")
        self.on(self.source, "set", "--slug", "widgets", "--owner", "thebeast")
        self.edit_state(self.target, useRoutes=REFUSED)
        self.assertEqual(self.transfer(), self.expected(gateway={"source": None, "target": GATEWAY}))
        self.assert_moved()


class Pushes(TransferBase):
    def test_only_branches_with_commits_that_origin_lacks_are_pushed(self):
        for _ in self.both_ways():
            self.branch("issue/6-same")
            self.branch("issue/7-ahead")
            self.git("push", "-q", "origin", "issue/6-same", "issue/7-ahead", cwd=self.repo)
            self.git("switch", "-q", "issue/7-ahead", cwd=self.repo)
            self.commit()
            self.git("branch", "no-new-commit", "main", cwd=self.repo)
            self.git("branch", "other-name", "issue/6-same", cwd=self.repo)
            before = self.heads()
            self.assertEqual(self.transfer()["pushed"], ["issue/5-x", "issue/7-ahead"])
            self.assertEqual(self.heads(), dict(before, **{"issue/5-x": self.tip("issue/5-x"),
                                                           "issue/7-ahead": self.tip("issue/7-ahead")}))

    def test_a_branch_that_is_behind_origin_is_not_pushed(self):
        self.begin("to")
        self.git("push", "-q", "origin", "issue/5-x", cwd=self.repo)
        before = self.heads()
        self.git("branch", "-f", "issue/5-x", "main", cwd=self.repo)
        self.assertEqual(self.transfer()["pushed"], [])
        self.assertEqual(self.heads(), before)

    def test_the_push_names_each_branch_and_uses_no_force(self):
        self.begin("to")
        log = self.tmp / "git.log"
        wrapper = self.tmp / "git-wrapper"
        wrapper.write_text(f'#!/bin/sh\necho "$*" >> {log}\nexec {shutil.which("git")} "$@"\n')
        wrapper.chmod(0o755)
        self.env["ISSUE_FLOW_GIT_BIN"] = str(wrapper)
        self.transfer()
        self.assertEqual([line for line in log.read_text().splitlines() if " push " in line],
                         [f"-C {self.repo} push --atomic --no-follow-tags origin "
                          "refs/heads/issue/5-x:refs/heads/issue/5-x"])


class PushAddress(TransferBase):
    """Contract 12.59: a transfer pushes only to the repository that it reads."""

    def test_another_push_address_is_refused_before_any_change(self):
        for way in self.both_ways():
            other = self.make_bare("acme", "gadgets")
            refs = self.git("for-each-ref", cwd=other)
            config = self.repo / ".git" / "config"
            plain = config.read_text()
            for lines, shown in (
                    (f'[remote "origin"]\n\tpushurl = {other}\n', other),
                    (f'[remote "origin"]\n\tpushurl = {self.origin}\n\tpushurl = {other}\n', other),
                    (f'[url "{other}"]\n\tpushInsteadOf = {self.origin}\n', other),
                    ('[remote "origin"]\n\tpushurl = https://me:secret@git.invalid/acme/gadgets\n',
                     "https://git.invalid/acme/gadgets"),
                    ('[remote "origin"]\n\tpushurl = https://git.invalid/acme/gadgets?access_token=secret\n',
                     "https://git.invalid/acme/gadgets"),
                    ('[remote "origin"]\n\tpushurl = "https://git.invalid/acme/gadgets#secret"\n',
                     "https://git.invalid/acme/gadgets"),
                    ('[remote "origin"]\n\tpushurl = me@git.invalid:acme/gadgets.git\n', "git.invalid:acme/gadgets.git")):
                with self.subTest(way=way, lines=lines):
                    config.write_text(plain + lines)
                    text = (f"the clone at {self.repo} pushes origin to another address than it reads: {shown}; "
                            "remove remote.origin.pushurl first")
                    self.refuses(text)
                    self.refuses(text, "--dry-run")
                    self.assertEqual(self.git("for-each-ref", cwd=other), refs)
            config.write_text(plain)
            self.assertEqual(self.transfer()["pushed"], ["issue/5-x"])

    def test_the_step_push_looks_again(self):
        self.begin("to")
        other = self.make_bare("acme", "gadgets")
        self.git("config", "remote.origin.pushurl", str(other), cwd=self.repo)
        before = self.photo()
        self.assertEqual(self.fails("transfer-step", "push", "--request", json.dumps({"slug": "widgets"})), (
            f"projects.py: the clone at {self.repo} pushes origin to another address than it reads: {other}; "
            "remove remote.origin.pushurl first\n"))
        self.assertEqual(self.photo(), before)

    def test_an_ssh_address_of_the_same_repository_is_accepted(self):
        self.begin("to")
        reads, pushes = "https://git.invalid/acme/widgets.git", "git@git.invalid:Acme/Widgets.git"
        # Both addresses are on the disk. `git remote get-url` shows a URL after `insteadOf`, so it must not have them.
        wrapper, git = self.tmp / "git-wrapper", shutil.which("git")
        wrapper.write_text(f'#!/bin/sh\ncase " $* " in *" remote get-url "*) exec {git} "$@";; esac\n'
                           f'exec {git} -c "url.{self.origin}.insteadOf={reads}" -c "url.{self.origin}.insteadOf={pushes}"'
                           ' "$@"\n')
        wrapper.chmod(0o755)
        self.env["ISSUE_FLOW_GIT_BIN"] = str(wrapper)
        remote = self.tmp / "remote-bin" / "git"
        remote.unlink()
        remote.symlink_to(wrapper)
        self.git("remote", "set-url", "origin", reads, cwd=self.repo)
        self.git("remote", "set-url", "--push", "origin", pushes, cwd=self.repo)
        self.assertEqual(self.transfer(), self.expected())
        self.assertEqual(self.heads()["issue/5-x"], self.tip("issue/5-x"))


class SharedBranches(TransferBase):
    """The shared branches are never pushed (contract 12.47 and 12.55)."""

    NEVER = "; a transfer never pushes a branch that pull requests merge into"
    AHEAD = "branch {0} is ahead of origin/{0} by 1 commit(s)" + NEVER
    ABSENT = "branch {0} is not on origin and holds 1 commit(s) that origin lacks" + NEVER
    OTHERS = ("master", "dev", "develop", "development")     # `main` is the default branch of the fixture

    def default_is(self, name):
        """Make `name` the default branch of `origin`."""
        self.git("push", "-q", "origin", f"main:refs/heads/{name}", cwd=self.repo)
        self.git("symbolic-ref", "HEAD", f"refs/heads/{name}", cwd=self.origin)

    def shared(self, name, commits):
        """A branch that `origin` has at `main`, with `commits` local commits on top."""
        self.git("push", "-q", "origin", f"main:refs/heads/{name}", cwd=self.repo)
        self.branch(name, commits=commits)

    def test_a_shared_branch_that_is_ahead_is_refused(self):
        for _ in self.both_ways():
            for name in self.OTHERS:
                with self.subTest(name=name):
                    self.shared(name, 1)
                    self.refuses(self.AHEAD.format(name))
                    self.refuses(self.AHEAD.format(name), "--dry-run")
                    self.git("branch", "-q", "-D", name, cwd=self.repo)

    def test_main_is_refused_when_another_branch_is_the_default(self):
        for _ in self.both_ways():
            self.default_is("dev")
            self.commit()
            self.refuses(self.AHEAD.format("main"))

    def test_the_default_branch_keeps_its_own_text(self):
        self.begin("to")
        self.default_is("dev")
        self.shared("dev", 1)
        self.refuses("branch dev is ahead of origin/dev by 1 commit(s); a transfer never pushes the default branch")

    def test_a_shared_branch_that_has_diverged_is_refused_as_ahead(self):
        self.begin("to")
        self.shared("dev", 1)
        self.git("push", "-q", "origin", "issue/5-x:refs/heads/dev", cwd=self.repo)
        self.refuses(self.AHEAD.format("dev"))

    def test_a_shared_branch_whose_commit_is_on_another_branch_of_origin_is_refused(self):
        self.begin("to")
        self.shared("dev", 0)
        self.git("push", "-q", "origin", "issue/5-x", cwd=self.repo)
        self.git("branch", "-f", "dev", "issue/5-x", cwd=self.repo)
        self.refuses(self.AHEAD.format("dev"))

    def test_a_shared_branch_that_origin_lacks_and_that_holds_an_own_commit_is_refused(self):
        self.begin("to")
        for name in self.OTHERS:
            with self.subTest(name=name):
                self.branch(name)
                self.refuses(self.ABSENT.format(name))
                self.git("branch", "-q", "-D", name, cwd=self.repo)

    def test_main_that_origin_lacks_is_refused_when_it_holds_an_own_commit(self):
        self.begin("to")
        self.default_is("dev")
        self.git("update-ref", "-d", "refs/heads/main", cwd=self.origin)
        self.commit()
        self.refuses(self.ABSENT.format("main"))

    def test_a_shared_branch_without_an_own_commit_does_not_stop_the_transfer(self):
        for _ in self.both_ways():
            self.shared("dev", 0)                                            # equal to origin
            self.branch("seed")
            self.git("push", "-q", "origin", "seed:refs/heads/develop", cwd=self.repo)
            self.git("branch", "-q", "-D", "seed", cwd=self.repo)
            self.git("branch", "develop", "main", cwd=self.repo)             # behind origin
            self.git("branch", "master", "main", cwd=self.repo)              # origin lacks it
            before = self.heads()
            self.assertEqual(self.transfer()["pushed"], ["issue/5-x"])
            self.assertEqual(self.heads(), dict(before, **{"issue/5-x": self.tip("issue/5-x")}))

    def refuses_a_deploy_branch(self, name):
        """`name` is refused when it is ahead of `origin`, and when `origin` lacks it (12.55)."""
        for _ in self.both_ways():
            self.shared(name, 1)
            self.refuses(self.AHEAD.format(name))
            self.refuses(self.AHEAD.format(name), "--dry-run")
            self.git("push", "-q", "origin", "--delete", name, cwd=self.repo)
            self.refuses(self.ABSENT.format(name))
            self.refuses(self.ABSENT.format(name), "--dry-run")
            self.git("branch", "-q", "-D", name, cwd=self.repo)

    def test_production_is_never_pushed(self):
        self.refuses_a_deploy_branch("production")

    def test_prod_is_never_pushed(self):
        self.refuses_a_deploy_branch("prod")

    def test_live_is_never_pushed(self):
        self.refuses_a_deploy_branch("live")

    def test_staging_is_never_pushed(self):
        self.refuses_a_deploy_branch("staging")

    def test_stable_is_never_pushed(self):
        self.refuses_a_deploy_branch("stable")

    def test_release_is_never_pushed(self):
        self.refuses_a_deploy_branch("release")

    def test_a_branch_below_release_is_never_pushed(self):
        self.refuses_a_deploy_branch("release/1.2")

    def test_a_name_that_only_looks_like_a_release_branch_is_pushed(self):
        for _ in self.both_ways():
            names = ["my/release/1", "release-notes", "releases"]
            for name in names:
                self.branch(name)
            self.assertEqual(self.transfer()["pushed"], ["issue/5-x", *names])

    def test_the_names_are_compared_exactly(self):
        self.begin("to")
        names = ["DEV", "Release/1", "dev-2"]
        for name in names:
            self.branch(name)
        self.assertEqual(self.transfer()["pushed"], ["DEV", "Release/1", "dev-2", "issue/5-x"])

    def test_the_step_push_checks_the_shared_branches_again(self):
        self.begin("to")
        self.shared("dev", 1)
        before = self.heads()
        module = load_module()
        with mock.patch.dict(os.environ, self.env), self.assertRaises(module.ProjectsError) as caught:
            module.step_push(self.source.home, {"slug": "widgets"})
        self.assertEqual(str(caught.exception), self.AHEAD.format("dev"))
        self.assertEqual(self.heads(), before)


class Comments(TransferBase):
    def test_each_open_card_gets_the_comment_once_also_after_two_runs(self):
        for _ in self.both_ways():
            self.assertEqual(self.transfer()["commented"], OPEN)
            self.assertEqual(self.transfer()["commented"], [])
            self.assertEqual(self.comments(self.source), {card: [moved(self.name)] for card in OPEN})

    def test_another_comment_of_the_card_stays(self):
        self.begin("to")
        self.edit_state(self.source, cards={"if-widgets": [
            {"id": "t_a", "title": "t_a", "status": "blocked", "comments": [{"body": "older"}]}]})
        self.transfer()
        self.assertEqual(self.comments(self.source)["t_a"], ["older", moved("thebeast")])


class Continues(TransferBase):
    def stops(self, text):
        self.assertEqual(self.fails(*self.args), f"projects.py: {text}{AGAIN}")

    def test_after_a_failure_in_the_step_push(self):
        for _ in self.both_ways():
            hook = self.origin / "hooks" / "pre-receive"
            hook.parent.mkdir(exist_ok=True)
            hook.write_text("#!/bin/sh\nexit 1\n")
            hook.chmod(0o755)
            self.stops("step push failed on the source machine: git push failed: ! [remote rejected] "
                       "issue/5-x -> issue/5-x (pre-receive hook declined)")
            self.assertEqual((self.entry(self.source)["owner"], self.entry(self.target)), ("local", None))
            hook.unlink()
            self.assertEqual(self.transfer(), self.expected())
            self.assert_moved()

    def test_after_origin_refuses_the_lower_of_two_stacked_branches(self):
        for _ in self.both_ways():
            self.branch("issue/6-y", start="issue/5-x")
            before = self.heads()
            hook = self.origin / "hooks" / "update"
            hook.parent.mkdir(exist_ok=True)
            hook.write_text('#!/bin/sh\n[ "$1" != refs/heads/issue/5-x ]\n')
            hook.chmod(0o755)
            self.stops("step push failed on the source machine: git push failed: ! [remote rejected] "
                       "issue/5-x -> issue/5-x (hook declined); ! [remote rejected] "
                       "issue/6-y -> issue/6-y (atomic push failure)")
            self.assertEqual(self.heads(), before)
            hook.unlink()
            self.assertEqual(self.transfer(), self.expected(pushed=["issue/5-x", "issue/6-y"]))
            self.assert_moved("issue/6-y")

    def test_after_a_failure_in_the_step_take(self):
        for _ in self.both_ways():
            self.on(self.target, "settings", "get")
            self.target.state.write_text(json.dumps({"fail": ["boards create"]}))
            self.stops(f"step take failed on the target machine: {FIX / 'hermes'} kanban boards failed: boom; "
                       f"the clone at {self.copy} was left in place")
            self.assertEqual((self.entry(self.source)["owner"], self.entry(self.target)), ("local", None))
            self.edit_state(self.target, fail=[])
            self.assertEqual(self.transfer(), self.expected(pushed=[], target={
                "path": str(self.copy), "board": "if-widgets", "created": self.created(clone=False)}))
            self.assert_moved()

    def test_work_pushed_after_a_failure_in_the_step_take_reaches_the_target(self):
        self.begin("to")
        self.target.state.write_text(json.dumps({"fail": ["boards create"]}))
        self.fails(*self.args)
        self.edit_state(self.target, fail=[])
        self.git("switch", "-q", "issue/5-x", cwd=self.repo)
        self.commit()
        self.assertEqual(self.transfer()["pushed"], ["issue/5-x"])
        self.assert_moved()

    def test_a_card_that_started_before_the_step_release_stops_it(self):
        self.begin("to")
        self.edit_state(self.source, fail=["comment t_a"])
        self.fails(*self.args)
        self.cards(self.source, t_a="ready")
        module = load_module()
        with mock.patch.dict(os.environ, self.env), self.assertRaises(module.ProjectsError) as caught:
            module.step_release(self.source.home, {"slug": "widgets", "target": "thebeast"})
        self.assertEqual(str(caught.exception), startable(READY.format("t_a")))
        self.assertEqual((self.comments(self.source), self.entry(self.source)["owner"]), ({}, "local"))

    def test_after_a_failure_in_the_step_take_with_an_entry(self):
        self.begin("to")
        self.had_before()
        self.edit_state(self.target, fail=["config set"])
        self.stops(f"step take failed on the target machine: {FIX / 'hermes'} config set failed: boom; "
                   "config.yaml was put back as it was")
        self.assertEqual(self.entry(self.target)["owner"], "elsewhere")
        self.edit_state(self.target, fail=[])
        self.transfer()
        self.assert_moved()

    def test_after_a_failure_in_the_step_release_at_a_comment(self):
        for _ in self.both_ways():
            self.edit_state(self.source, fail=["comment t_b"])
            self.stops(f"step release failed on the source machine: {FIX / 'hermes'} kanban --board failed: boom")
            self.assertEqual((self.entry(self.source)["owner"], self.entry(self.target)["owner"]), ("local", "local"))
            self.edit_state(self.source, fail=[])
            out = self.transfer()
            self.assertEqual((out["pushed"], out["commented"]), ([], ["t_b", "t_c"]))
            self.assert_moved()

    def test_after_a_failure_in_the_step_release_at_the_channel(self):
        for _ in self.both_ways():
            self.edit_state(self.source, fail=["config unset"])
            self.stops(f"step release failed on the source machine: {FIX / 'hermes'} config unset failed: boom; "
                       "config.yaml was put back as it was")
            self.edit_state(self.source, fail=[])
            self.assertEqual(self.transfer()["commented"], [])
            self.assert_moved()


class LeftBehind(TransferBase):
    def test_changed_files_and_a_detached_commit_are_listed_and_not_changed(self):
        for _ in self.both_ways():
            (self.repo / "README.md").write_text("changed\n")
            (self.repo / "new dir").mkdir()
            (self.repo / "new dir" / "ü.txt").write_text("new\n")
            with open(os.fsencode(self.repo) + b"/z\xff", "w"):
                pass                        # a name that is not UTF-8
            (self.repo / ".env").write_text("SECRET=1\n")
            with open(self.repo / ".git" / "info" / "exclude", "a") as handle:
                handle.write(".env\n")
            tree = self.repo / "trees" / "five"
            self.git("worktree", "add", "-q", str(tree), "issue/5-x", cwd=self.repo)
            (tree / "draft.md").write_text("draft\n")
            loose = self.repo / "trees" / "loose"
            self.git("worktree", "add", "-q", "--detach", str(loose), "main", cwd=self.repo)
            self.commit(cwd=loose)
            for name, commit in (("on-origin", "main"), ("on-a-pushed-branch", "issue/5-x")):
                self.git("worktree", "add", "-q", "--detach", str(self.repo / "trees" / name), commit, cwd=self.repo)
            commit = self.git("rev-parse", "HEAD", cwd=loose).strip()
            out = self.transfer()
            self.assertEqual(out["left"], {
                "dirty": [{"worktree": str(self.repo), "count": 3, "files": ["README.md", "new dir/ü.txt", "z\ufffd"]},
                          {"worktree": str(tree), "count": 1, "files": ["draft.md"]}],
                "detached": [{"worktree": str(loose), "commit": commit}], "cards": OPEN})
            self.assertEqual((self.repo / "README.md").read_text(), "changed\n")
            self.assertEqual((tree / "draft.md").read_text(), "draft\n")
            self.assertEqual(self.git("rev-parse", "HEAD", cwd=loose).strip(), commit)
            self.assertEqual((self.copy / "README.md").read_text(), "x\n")
            self.assertEqual(sorted(p.name for p in self.copy.iterdir()),
                             [".git", LOCAL, ".issue-flow.json", "README.md"])
            self.assertEqual(self.heads(), {"main": self.tip("main"), "issue/5-x": self.tip("issue/5-x")})

    def test_at_most_50_files_of_a_worktree(self):
        self.begin("to")
        for number in range(51):
            (self.repo / f"f{number:02}").write_text("")
        out = self.transfer()
        self.assertEqual(out["left"]["dirty"],
                         [{"worktree": str(self.repo), "count": 51, "files": [f"f{number:02}" for number in range(50)]}])
        self.assertEqual(out["warnings"], [f"source: {self.repo} has 51 changed files; the list holds the first 50",
                                           f"target: {NO_TOKEN}", LEFT_HERE])

    def test_a_worktree_whose_folder_is_gone_is_left_out(self):
        self.begin("to")
        tree = self.tmp / "gone"
        self.git("worktree", "add", "-q", str(tree), "issue/5-x", cwd=self.repo)
        shutil.rmtree(tree)
        self.assertEqual(self.transfer(), self.expected())


class DryRun(TransferBase):
    def test_lists_the_branches_and_files_and_writes_nothing(self):
        for way in self.both_ways():
            (self.repo / "notes.txt").write_text("n\n")
            before = self.photo()
            out = self.transfer("--dry-run")
            ends = ("local", "thebeast") if way == "to" else ("thebeast", "local")
            self.assertEqual(out, {
                "slug": "widgets", "from": ends[0], "to": ends[1], "dryRun": True, "pushed": ["issue/5-x"],
                "left": {"dirty": [{"worktree": str(self.repo), "count": 1, "files": ["notes.txt"]}], "detached": [],
                         "cards": OPEN},
                "replaces": [], "board": None, "hold": None, "warnings": []})
            self.assertEqual(self.photo(), before)

    def test_refuses_as_a_real_run_does(self):
        self.begin("to")
        self.commit()
        self.refuses("branch main is ahead of origin/main by 1 commit(s); a transfer never pushes the default branch",
                     "--dry-run")


NEW = {"client": "acme", "discordChannel": CHANNEL, "notifyTarget": f"discord:{CHANNEL}"}      # what the source has


class Replaces(TransferBase):
    """Contract 12.95: the output names what `take` writes over in an entry of the target."""

    def values(self, side):
        return {field: self.entry(side)[field] for field in NEW}

    def names(self, *replaces, new=NEW, **changes):
        """The whole output of a dry run and then of a real run has these (field, old, new). The entry gets `new`."""
        replaces = [{"field": field, "old": old, "new": value} for field, old, value in replaces]
        ends = ("local", "thebeast") if self.way == "to" else ("thebeast", "local")
        before = self.photo()
        self.assertEqual(self.transfer("--dry-run"), {
            "slug": "widgets", "from": ends[0], "to": ends[1], "dryRun": True, "pushed": ["issue/5-x"],
            "left": {"dirty": [], "detached": [], "cards": OPEN}, "replaces": replaces, "board": None, "hold": None,
            "warnings": []})
        self.assertEqual(self.photo(), before)
        out = self.transfer()
        changes.setdefault("target", {"path": str(self.copy), "board": "if-widgets",
                                      "created": {"clone": False, "board": False}})
        self.assertEqual(out, self.expected(replaces=replaces, **changes))
        stored = json.loads((self.here.home / "issue-flow" / "transfers" / "widgets.json").read_text())
        self.assertEqual((stored["state"], stored["result"]), ("done", out))
        self.assertEqual(self.values(self.target), new)

    def test_three_fields_of_a_target_that_is_an_owner_too(self):
        for way in self.both_ways():
            with self.subTest(way=way):
                self.had_before(CHANNEL2, client="old", notifyTarget="telegram:9", owner="local")
                self.names(("client", "old", "acme"), ("discordChannel", CHANNEL2, CHANNEL),
                           ("notifyTarget", "telegram:9", f"discord:{CHANNEL}"))

    def test_one_field(self):
        for way in self.both_ways():
            with self.subTest(way=way):
                self.had_before(client="old")
                self.names(("client", "old", "acme"))

    def test_equal_values(self):
        for way in self.both_ways():
            with self.subTest(way=way):
                self.had_before()
                self.names()

    def test_a_target_without_an_entry(self):
        for way in self.both_ways():
            with self.subTest(way=way):
                self.names(target={"path": str(self.copy), "board": "if-widgets", "created": self.created()})

    def test_no_value_on_the_target(self):
        for way in self.both_ways():
            with self.subTest(way=way):
                self.had_before()
                self.on(self.target, "set", "--slug", "widgets", "--owner", "local")
                self.on(self.target, "set", "--slug", "widgets", "--discord-channel", "none")
                self.names(("discordChannel", None, CHANNEL), ("notifyTarget", None, f"discord:{CHANNEL}"))

    def test_no_value_on_the_source(self):
        for way in self.both_ways():
            with self.subTest(way=way):
                self.had_before()
                self.on(self.source, "set", "--slug", "widgets", "--discord-channel", "none")
                self.edit_state(self.target, useRoutes=REFUSED)
                self.no_channel = True
                # The channel leaves the list of the ignored ones on the target. That needs no question there, so the
                # refusing gateway is not asked and `gateway` is null (contract 12.180).
                self.names(("discordChannel", CHANNEL, None), ("notifyTarget", f"discord:{CHANNEL}", None),
                           new={"client": "acme", "discordChannel": None, "notifyTarget": None})

    def test_an_entry_that_is_kept(self):
        for way in self.both_ways():
            with self.subTest(way=way):
                self.transfer()
                self.on(self.target, "set", "--slug", "widgets", "--discord-channel", CHANNEL2, "--client", "globex")
                entry = self.entry(self.target)
                self.assertEqual(self.transfer("--dry-run")["replaces"], [])
                self.assertEqual(self.transfer()["replaces"], [])
                self.assertEqual(self.entry(self.target), entry)

    def test_an_older_script_on_the_other_machine(self):
        line = '"values": taken_values(entry)'       # one in the answer of each side
        for way in self.both_ways():
            with self.subTest(way=way):
                script = self.box.home / "issue-flow" / "projects.py"
                text = script.read_text()
                self.assertEqual(text.count(line), 2)
                script.write_text(text.replace(line, '"other": None'))
                self.had_before(CHANNEL2, client="old")
                self.names()
                self.assert_moved()

    def test_no_output_names_another_project_of_the_target(self):
        for way in self.both_ways():
            with self.subTest(way=way):
                self.had_before(client="old")
                file = self.target.home / "issue-flow" / "projects.json"
                data = json.loads(file.read_text())
                data["projects"].append(dict(data["projects"][0], slug="hidden-slug", client="hidden-client",
                                             path="/hidden", board="if-hidden", discordChannel=CHANNEL2,
                                             notifyTarget=f"discord:{CHANNEL2}"))
                file.write_text(json.dumps(data))
                for extra in (["--dry-run"], []):
                    r = self.cli(*self.args, *extra)
                    self.assertEqual((r.returncode, r.stderr), (0, ""))
                    self.assertEqual(json.loads(r.stdout)["replaces"], [{"field": "client", "old": "old", "new": "acme"}])
                    self.assertNotIn("hidden", r.stdout)
                    self.assertNotIn(CHANNEL2, r.stdout)


class Usage(TransferBase):
    def says(self, text, *args):
        before = self.photo()
        r = self.cli("transfer", "--slug", "widgets", *args)
        self.assertEqual((r.returncode, r.stdout, r.stderr), (1, "", f"projects.py: {text}\n"))
        self.assertEqual(self.photo(), before)

    def test_errors_of_the_options(self):
        self.begin("to")
        self.says("give exactly one of --to and --from")
        self.says("give exactly one of --to and --from", "--to", "thebeast", "--from", "thebeast")
        self.says("--as goes with --from", "--to", "thebeast", "--as", "laptop")
        self.says("--run goes with --continue", "--to", "thebeast", "--run", "9f86d081884c7d65")
        self.says("--run goes with --continue", "--from", "thebeast", "--run", "", "--dry-run")
        self.says("no saved SSH machine 'x' on this host", "--to", "x")
        self.says("no saved SSH machine 'x' on this host", "--from", "x")
        self.says("no saved SSH machine 'local' on this host", "--to", "local")
        self.says("the name 'local' means the machine itself; give another name with --as",
                  "--from", "thebeast", "--as", "local")
        self.says("machine id 'a b' is not valid: use [A-Za-z0-9][A-Za-z0-9._-]{0,63}",
                  "--from", "thebeast", "--as", "a b")
        self.assertFalse(self.ssh_log.exists())

    def test_a_request_that_is_not_an_object(self):
        for text in ("{", "[1]"):
            self.assertEqual(self.fails("transfer-step", "inspect", "--request", text),
                             "projects.py: --request is not a JSON object\n")


STOPPED = "the move stopped in this step; run it again to continue"
MOVE_STEPS = [("inspect", "source"), ("inspect", "target"), ("push", "source"), ("take", "target"),
              ("release", "source")]


class MoveBase(TransferBase):
    """The state of a move (contract 12.91)."""

    def move_file(self, slug="widgets"):
        return self.here.home / "issue-flow" / "transfers" / f"{slug}.json"

    def key(self, board="if-widgets", origin=None):
        """The key of the project. The origin is a local path, so it has no host."""
        origin = origin or self.origin
        return key_of("gitea", "", str(origin.parent), origin.stem, board)

    def moving(self):
        """The whole state file without its two times, its key and its run, which are checked here."""
        data = json.loads(self.move_file().read_text())
        self.assertEqual(list(data), ["version", "slug", "from", "to", "state", "step", "side", "startedAt", "at",
                                      "message", "result", "key", "dest", "as", "noCards", "carriesBoard", "run"])
        self.assertRegex(data.pop("run"), r"^[0-9a-f]{16}$")
        times = data.pop("startedAt"), data.pop("at")
        for text in times:
            self.assertRegex(text, r"^\d{4}-\d\d-\d\dT\d\d:\d\d:\d\dZ$")
        self.assertLessEqual(*times)
        self.assertIn(data.pop("key"), (None, self.key(), self.key("if-other")))
        return data

    def state_of(self, step, side, state="running", message=None, result=None, dest=None):
        ends = ("local", "thebeast") if self.way == "to" else ("thebeast", "local")
        return {"version": 1, "slug": "widgets", "from": ends[0], "to": ends[1], "state": state, "step": step,
                "side": side, "message": message, "result": result, "dest": dest,
                "as": None if self.way == "to" else "laptop", "noCards": bool(self.CARDS),
                "carriesBoard": not self.CARDS and step != "inspect"}

    def watched(self):
        """Run the move in this process. Gives ([(step, the file before it)], exit code, stdout, stderr)."""
        module, seen = load_module(), []
        far = module.remote_step

        def near(name, function):
            def step(home, request):
                seen.append((name, self.moving()))
                return function(home, request)
            return step

        def remote(machine, name, request):
            seen.append((name, self.moving()))
            return far(machine, name, request)

        steps = {name: near(name, function) for name, function in module.TRANSFER_STEPS.items()}
        out, err, code = io.StringIO(), io.StringIO(), 0
        with mock.patch.dict(os.environ, self.env, clear=True), mock.patch.dict(module.TRANSFER_STEPS, steps), \
                mock.patch.object(module, "remote_step", remote), \
                contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            try:
                module.main(["--hermes-home", str(self.home), *self.args])
            except SystemExit as stop:
                code = stop.code
        return seen, code, out.getvalue(), err.getvalue()

    def running(self, steps):
        return [(step, self.state_of(step, side)) for step, side in steps]

    def all_steps(self):
        """`running` of each step, and of `back` and the two `note`, which the file does not name (12.185, 12.190)."""
        unnamed = [(step, self.state_of("release", "source")) for step in ("back", "note", "note")]
        return [*self.running(MOVE_STEPS), *unnamed]

    def hook(self, name, text):
        hook = self.origin / "hooks" / name
        hook.parent.mkdir(exist_ok=True)
        hook.write_text("#!/bin/sh\n" + text)
        hook.chmod(0o755)
        return hook

    def begin_move(self):
        """Start the move and wait until its step `push` hangs after the push. Gives the process."""
        self.arrived, self.go = self.tmp / "arrived", self.tmp / "go"
        self.arrived.unlink(missing_ok=True)
        sleep = shutil.which("sleep")
        self.blocker = self.hook("post-receive", f": > '{self.arrived}'\n"
                                                 f"while [ ! -e '{self.go}' ]; do {sleep} 0.05; done\n")
        child = subprocess.Popen([sys.executable, str(SCRIPT), "--hermes-home", str(self.home), *self.args],
                                 stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, env=self.env,
                                 cwd=str(self.tmp), start_new_session=True)
        self.addCleanup(self.end_move, child)
        deadline = time.monotonic() + 60
        while not self.arrived.exists():
            self.assertIsNone(child.poll(), "the move ended before its step `push`")
            self.assertLess(time.monotonic(), deadline, "the step `push` did not start")
            time.sleep(0.02)
        return child

    def end_move(self, child):
        """Kill the move with all of its children."""
        if child.poll() is None:
            os.killpg(child.pid, signal.SIGKILL)
        child.communicate()

    def status(self):
        """The output of `transfer-status`, which changes no file and makes no call, without its key `last`.

        These tests leave this machine one record at most (contract 12.190), and `last` is that record or null.
        """
        before, calls = self.photo(), self.ssh_log.read_bytes() if self.ssh_log.exists() else None
        out = self.ok("transfer-status", "--slug", "widgets")
        self.assertEqual(self.photo(), before)
        self.assertEqual(self.ssh_log.read_bytes() if self.ssh_log.exists() else None, calls)
        self.assertEqual(out.pop("last"), self.only_record())
        return out

    def only_record(self):
        """The one record of `widgets` on this machine, or None."""
        found = []
        for kind in ("given", "received"):
            file = self.move_file().with_name(f"widgets.{kind}.json")
            if os.access(file, os.R_OK) and file.is_file():
                found.append(json.loads(file.read_text()))
        self.assertLessEqual(len(found), 1)
        return found[0] if found else None


class MoveState(MoveBase):
    def test_the_file_before_each_step_and_after_a_success(self):
        """`release` runs here for a move to box, and `take` for a move from box. Both keep the file (contract 12.109)."""
        for _ in self.both_ways():
            seen, code, out, err = self.watched()
            self.assertEqual((code, err), (0, ""))
            self.assertEqual(seen, self.all_steps())
            self.assertEqual(json.loads(out), self.expected())
            self.assertEqual(self.moving(), self.state_of("release", "source", "done", result=self.expected()))
            self.assert_moved()

    def fails_and_continues(self, number, fail, repair, text):
        """The move fails in the step `number` of MOVE_STEPS with `text`. The next one goes to the end."""
        for _ in self.both_ways():
            with self.subTest(way=self.way):
                fail()
                seen, code, out, err = self.watched()
                message = text()
                self.assertEqual((code, out, err), (1, "", f"projects.py: {message}\n"))
                self.assertEqual(seen, self.running(MOVE_STEPS[:number + 1]))
                self.assertEqual(self.moving(), self.state_of(*MOVE_STEPS[number], "failed", message))
                repair()
                seen, code, out, err = self.watched()
                self.assertEqual((code, err), (0, ""))
                self.assertEqual(seen, self.all_steps())
                self.assertEqual(self.moving(), self.state_of("release", "source", "done", result=json.loads(out)))
                self.assert_moved()

    def test_a_refusal_of_the_source(self):
        self.fails_and_continues(
            0, lambda: self.set_entry(self.source, owner="x"), lambda: self.set_entry(self.source, owner="local"),
            lambda: "project 'widgets' is not owned by the source machine; its owner there is 'x'")

    def test_a_refusal_of_the_target(self):
        self.fails_and_continues(
            1, lambda: self.had_before(board="if-other"), lambda: self.set_entry(self.target, board="if-widgets"),
            lambda: "project 'widgets' on the target is another project")

    def test_a_failure_in_the_step_push(self):
        self.fails_and_continues(
            2, lambda: self.hook("pre-receive", "exit 1\n"), lambda: (self.origin / "hooks" / "pre-receive").unlink(),
            lambda: "step push failed on the source machine: git push failed: ! [remote rejected] issue/5-x -> "
                    "issue/5-x (pre-receive hook declined); run the same command again to continue")

    def test_a_failure_in_the_step_take(self):
        self.fails_and_continues(
            3, lambda: self.edit_state(self.target, fail=["boards create"]),
            lambda: self.edit_state(self.target, fail=[]),
            lambda: f"step take failed on the target machine: {FIX / 'hermes'} kanban boards failed: boom; the clone "
                    f"at {self.copy} was left in place; run the same command again to continue")

    def test_a_failure_in_the_step_release(self):
        self.fails_and_continues(
            4, lambda: self.edit_state(self.source, fail=["comment t_b"]),
            lambda: self.edit_state(self.source, fail=[]),
            lambda: f"step release failed on the source machine: {FIX / 'hermes'} kanban --board failed: boom; "
                    "run the same command again to continue")

    def test_a_machine_that_does_not_answer(self):
        for way, side in (("to", "target"), ("from", "source")):
            self.setUp()
            self.begin(way)
            self.env.update(FAKE_SSH_MODE="fail", FAKE_SSH_STDERR="Connection refused")
            self.refuses("machine 'thebeast' gave no answer: Connection refused")
            self.assertEqual(self.moving(), self.state_of(
                "inspect", side, "failed", "machine 'thebeast' gave no answer: Connection refused"))

    def test_the_message_holds_no_password_of_an_address(self):
        for _ in self.both_ways():
            self.git("config", "remote.origin.pushurl", "https://me:secret@git.invalid/a/b?access_token=secret",
                     cwd=self.repo)
            text = (f"the clone at {self.repo} pushes origin to another address than it reads: "
                    "https://git.invalid/a/b; remove remote.origin.pushurl first")
            self.refuses(text)
            self.assertEqual(self.moving(), self.state_of("inspect", "source", "failed", text))

    def test_a_dry_run_writes_no_file(self):
        for _ in self.both_ways():
            before = self.photo()
            self.transfer("--dry-run")
            self.assertEqual(self.photo(), before)
            self.assertEqual([path for path in before if "transfer" in Path(path).relative_to(self.tmp).as_posix()], [])

    def test_a_dry_run_keeps_the_state_of_the_last_move(self):
        self.begin("to")
        self.transfer()
        before = self.move_file().read_bytes()
        self.transfer("--dry-run")
        self.assertEqual(self.move_file().read_bytes(), before)

    def test_a_state_that_cannot_be_written_is_a_warning_and_the_move_goes_on(self):
        for way in self.both_ways():
            folder = self.move_file().parent
            folder.write_text("a file is in the place of the folder")
            here = "source" if way == "to" else "target"
            expected = self.expected()
            # The record cannot be written in that folder either (contract 12.190). Only the line on what is left comes
            # after the state (contract 12.191).
            last = [expected["warnings"].pop()] if way == "to" else []
            record = "the record of the move cannot be written: File exists"
            if way == "to":
                expected["warnings"].append(f"source: {record}")
            else:       # the steps `take` and `back` run here, and the warning of the source comes after them
                expected["warnings"][1:1] = [f"target: {record}"] * 2
            expected["warnings"] += [
                f"{here}: the record of the move was not finished there: {record}",
                f"{here}: the state of the move cannot be written to {self.move_file()}: File exists", *last]
            self.assertEqual(last, [LEFT_HERE] if way == "to" else [])
            self.assertEqual(self.transfer(), expected)
            self.assert_moved()
            self.assertEqual(folder.read_text(), "a file is in the place of the folder")

    def test_a_last_write_that_fails_is_a_warning_too(self):
        self.begin("to")
        module, out = load_module(), io.StringIO()
        real = module.write_json_atomic

        def write(path, data):
            if path == self.move_file() and data["state"] == "done":
                raise OSError(28, "No space left on device")
            real(path, data)

        with mock.patch.dict(os.environ, self.env, clear=True), mock.patch.object(module, "write_json_atomic", write), \
                contextlib.redirect_stdout(out):
            module.main(["--hermes-home", str(self.home), *self.args])
        self.assertEqual(json.loads(out.getvalue())["warnings"], [*self.expected()["warnings"][:-1], (
            f"source: the state of the move cannot be written to {self.move_file()}: No space left on device"), LEFT_HERE])


class OneMoveAtATime(MoveBase):
    def test_a_second_move_of_the_project_is_refused_before_any_call(self):
        for _ in self.both_ways():
            first = self.begin_move()
            calls, stored = self.ssh_log.read_bytes(), self.move_file().read_bytes()
            self.assertEqual(self.fails(*self.args), "projects.py: a transfer of project 'widgets' runs already\n")
            self.assertEqual((self.ssh_log.read_bytes(), self.move_file().read_bytes()), (calls, stored))
            self.go.write_text("")
            out, err = first.communicate(timeout=120)
            self.assertEqual((first.returncode, err, json.loads(out)), (0, "", self.expected()))
            self.assert_moved()

    def test_a_second_move_is_refused_also_when_the_first_one_ends_a_moment_later(self):
        for _ in self.both_ways():
            first, ended = self.begin_move(), []
            calls = self.ssh_log.read_bytes()

            def end_first(seconds=None):
                if not ended:
                    self.go.write_text("")
                    ended.append(first.communicate())

            # A second move that waits lets the first one end. It must not wait.
            with mock.patch.object(time, "sleep", end_first):
                seen, code, out, err = self.watched()
            self.assertEqual((seen, code, out, err),
                             ([], 1, "", "projects.py: a transfer of project 'widgets' runs already\n"))
            self.assertEqual((ended, self.ssh_log.read_bytes()), ([], calls))
            end_first()
            self.assertEqual((first.returncode, ended[0][1], json.loads(ended[0][0])), (0, "", self.expected()))
            self.assert_moved()

    def test_a_move_of_another_project_runs_at_the_same_time(self):
        self.begin("to")
        other = self.make_bare("acme", "gadgets")
        self.on(self.here, "add", "--slug", "gadgets", "--client", "acme", "--clone", str(other))
        first = self.begin_move()
        out = self.ok("transfer", "--slug", "gadgets", "--to", "thebeast")
        self.assertEqual((out["slug"], out["to"]), ("gadgets", "thebeast"))
        self.assertIsNone(first.poll())
        self.assertEqual(json.loads(self.move_file("gadgets").read_text())["state"], "done")
        self.assertEqual(self.moving(), self.state_of("push", "source"))

    def test_a_dry_run_is_possible_during_a_move(self):
        self.begin("to")
        self.begin_move()
        self.assertIs(self.transfer("--dry-run")["dryRun"], True)

    def test_a_reader_of_the_state_does_not_stop_a_move(self):
        self.begin("to")
        lock = self.here.home / "issue-flow" / "transfer-widgets.lock"
        lock.write_text("")
        module = load_module()
        with open(lock) as handle:
            fcntl.flock(handle, fcntl.LOCK_SH)
            with mock.patch.object(module.time, "sleep", lambda seconds: fcntl.flock(handle, fcntl.LOCK_UN)), \
                    module.transfer_lock(self.here.home, "widgets"):
                pass


RUNS = "projects.py: a transfer of project 'widgets' runs already\n"
CHANGES = (["remove"], ["remove", "--archive-board"], ["set", "--owner", "local"], ["set", "--owner", "aibox"],
           ["set", "--client", "globex"], ["set", "--discord-channel", CHANNEL2], ["set", "--discord-channel", "none"],
           ["set", "--notify-target", "telegram:9"])


class ChangesDuringAMove(MoveBase):
    """Contract 12.95: `remove` and `set` look at the lock of a move."""

    def lock(self):
        return self.here.home / "issue-flow" / "transfer-widgets.lock"

    def test_each_change_is_refused_and_the_move_goes_to_its_end(self):
        for way in self.both_ways():
            discord = FakeDiscord()
            self.addCleanup(discord.stop)
            token = {"DISCORD_BOT_TOKEN": TOKEN, "ISSUE_FLOW_DISCORD_API": discord.url}
            first = self.begin_move()
            before, calls = self.photo(), self.calls()
            for command, *options in CHANGES:
                with self.subTest(way=way, command=command, options=options):
                    r = self.cli(command, "--slug", "widgets", *options, env=token)
                    self.assertEqual((r.returncode, r.stdout, r.stderr), (1, "", RUNS))
                    self.assertEqual(self.photo(), before)
                    self.assertEqual((self.calls(), discord.calls()), (calls, []))
            self.go.write_text("")
            out, err = first.communicate(timeout=120)
            self.assertEqual((first.returncode, err, json.loads(out)), (0, "", self.expected()))
            self.assert_moved()

    def test_an_error_of_the_options_comes_first(self):
        self.begin("to")
        self.begin_move()
        self.assertEqual(self.fails("set", "--slug", "widgets"),
                         "projects.py: nothing to change: give --client, --discord-channel or --notify-target\n")
        self.assertEqual(self.fails("set", "--slug", "widgets", "--owner", "aibox", "--client", "x"),
                         "projects.py: give --owner without other options\n")

    def test_another_project_is_changed_during_the_move(self):
        self.begin("to")
        other = self.make_bare("acme", "gadgets")
        self.on(self.here, "add", "--slug", "gadgets", "--client", "acme", "--clone", str(other))
        first = self.begin_move()
        out = self.ok("set", "--slug", "gadgets", "--client", "globex")
        self.assertEqual(out["project"]["client"], "globex")
        self.assertEqual(self.ok("set", "--slug", "gadgets", "--owner", "local")["project"]["owner"], "local")
        self.assertEqual(self.ok("remove", "--slug", "gadgets"), {"removed": "gadgets", "boardArchived": False})
        self.assertIsNone(first.poll())

    def test_a_reader_of_the_state_does_not_refuse_them(self):
        self.begin("to")
        self.lock().write_text("")
        with open(self.lock()) as handle:
            fcntl.flock(handle, fcntl.LOCK_SH)
            self.assertEqual(self.ok("set", "--slug", "widgets", "--client", "globex")["project"]["client"], "globex")
            self.assertEqual(self.ok("remove", "--slug", "widgets"), {"removed": "widgets", "boardArchived": False})

    def test_the_lock_of_a_move_that_was_killed_does_not_refuse_them(self):
        self.begin("to")
        self.end_move(self.begin_move())
        self.assertTrue(self.lock().exists())
        self.assertEqual(self.ok("set", "--slug", "widgets", "--client", "globex")["project"]["client"], "globex")

    def test_without_a_lock_file_there_is_no_move_and_the_look_makes_none(self):
        self.begin("to")
        self.ok("set", "--slug", "widgets", "--client", "globex")
        self.assertFalse(self.lock().exists())
        module, folder = load_module(), self.here.home / "issue-flow"
        folder.chmod(0o500)
        self.addCleanup(folder.chmod, 0o700)
        module.refuse_during_move(self.here.home, "widgets")
        folder.chmod(0o700)
        module.refuse_during_move(self.tmp / "no-home", "widgets")
        self.assertEqual((self.lock().exists(), (self.tmp / "no-home").exists()), (False, False))

    def test_the_step_take_uses_the_code_of_set_under_the_lock_of_its_own_move(self):
        """`take` of a new entry removes the notify target that `add` took from the channel."""
        self.begin("from")
        self.on(self.source, "set", "--slug", "widgets", "--notify-target", "none")
        seen, code, out, err = self.watched()
        self.assertEqual((code, err), (0, ""))
        self.assertEqual(seen, self.all_steps())
        self.assertEqual(json.loads(out), self.expected())
        entry = self.entry(self.here)
        self.assertEqual((entry["owner"], entry["discordChannel"], entry["notifyTarget"]), ("local", CHANNEL, None))
        self.assertEqual(json.loads((self.copy / LOCAL).read_text()), {"board": "if-widgets"})


class TransferStatus(MoveBase):
    def test_none(self):
        self.begin("to")
        self.assertEqual(self.status(), {"slug": "widgets", "state": "none"})

    def test_running_and_stopped_and_the_next_run(self):
        for _ in self.both_ways():
            child = self.begin_move()
            running = self.status()
            self.assertEqual(running, json.loads(self.move_file().read_text()))
            self.assertEqual(self.moving(), self.state_of("push", "source"))
            self.end_move(child)
            self.assertEqual(self.status(), {**running, "state": "stopped", "message": STOPPED})
            self.assertEqual(self.moving(), self.state_of("push", "source"))
            self.blocker.unlink()
            self.assertEqual(self.transfer(), self.expected(pushed=[]))
            self.assertEqual(self.moving(), self.state_of("release", "source", "done", result=self.expected(pushed=[])))
            self.assert_moved()

    def test_two_runs_in_one_second_have_another_run(self):
        """`startedAt` has whole seconds only, so the page needs `run` to tell two runs apart."""
        self.begin("to")
        self.hook("pre-receive", "exit 1\n")
        stored = []
        for extra in ([], ["--dest", str(self.tmp / "chosen")], ["--continue"]):
            module, seen = load_module(), []
            write = module.write_json_atomic

            def watch(path, data):
                if path == self.move_file():
                    seen.append(data["run"])
                write(path, data)

            with mock.patch.dict(os.environ, self.env, clear=True), mock.patch.object(module, "now", lambda: "2026-12-27T01:02:03Z"), \
                    mock.patch.object(module, "write_json_atomic", watch), contextlib.redirect_stderr(io.StringIO()), \
                    self.assertRaises(SystemExit):
                module.main(["--hermes-home", str(self.home), *self.args, *extra])
            stored.append(self.status())
            self.assertEqual(seen, [stored[-1]["run"]] * len(seen))     # one run keeps its value in each write
            self.assertGreater(len(seen), 2)
        self.assertEqual([(s["startedAt"], s["at"], s["state"], s["step"]) for s in stored],
                         [("2026-12-27T01:02:03Z", "2026-12-27T01:02:03Z", "failed", "push")] * 3)
        for one in stored:
            self.assertRegex(one["run"], r"^[0-9a-f]{16}$")
        self.assertEqual(len({one["run"] for one in stored}), 3)

    def test_stopped_without_a_lock_file(self):
        self.begin("to")
        stored = {**self.state_of("take", "target"), "startedAt": "2026-12-27T01:02:03Z", "at": "2026-12-27T01:02:09Z"}
        self.move_file().parent.mkdir()
        self.move_file().write_text(json.dumps(stored))
        self.assertEqual(self.status(), {**stored, "state": "stopped", "message": STOPPED})

    def test_a_move_that_ends_during_the_look_is_not_stopped(self):
        self.begin("to")
        self.transfer()
        done = json.loads(self.move_file().read_text())
        module = load_module()
        with mock.patch.object(module, "read_move", side_effect=[{**done, "state": "running", "result": None}, done]):
            self.assertEqual(module.cmd_transfer_status(self.home, SimpleNamespace(slug="widgets")),
                             {**done, "last": self.only_record()})

    def test_failed(self):
        self.begin("to")
        self.cards(self.source, t_a="ready")
        text = startable(READY.format("t_a"))
        self.refuses(text)
        self.assertEqual(self.status(), json.loads(self.move_file().read_text()))
        self.assertEqual(self.moving(), self.state_of("inspect", "source", "failed", text))

    def test_done(self):
        self.begin("to")
        out = self.transfer()
        self.assertEqual(self.status(), json.loads(self.move_file().read_text()))
        self.assertEqual(self.moving(), self.state_of("release", "source", "done", result=out))

    def test_errors(self):
        self.assertEqual(self.fails("transfer-status", "--slug", "../x")[:41], "projects.py: slug '../x' is not valid: us")
        self.move_file().parent.mkdir()
        self.move_file().write_text("[]")
        self.assertEqual(self.fails("transfer-status", "--slug", "widgets"),
                         f"projects.py: the state of the move {self.move_file()} is not a JSON object\n")

    def test_a_state_that_cannot_be_reached_is_an_error(self):
        """Contract 12.109: only a file that is not there gives `none`."""
        self.begin("to")
        path = self.move_file()
        path.parent.mkdir()
        path.write_text(json.dumps(self.state_of("take", "target", "failed", "The whole reason.")))
        self.addCleanup(path.parent.chmod, 0o700)
        for place, mode in ((path.parent, 0o400), (path.parent, 0o000), (path, 0o000)):
            with self.subTest(place=place.name, mode=oct(mode)):
                usual = place.stat().st_mode & 0o777
                place.chmod(mode)
                try:
                    err = self.fails("transfer-status", "--slug", "widgets")
                finally:
                    place.chmod(usual)
                self.assertEqual(err, f"projects.py: cannot read the state of the move {path}: "
                                      f"[Errno 13] Permission denied: '{path}'\n")


class LastMoveOfTheProject(MoveBase):
    """Contract 12.106: the state file is of one project, and `remove` deletes it."""

    def failed_move(self):
        """A move that fails in `take` with --dest."""
        self.edit_state(self.target, fail=["boards create"])
        self.fails(*self.args, "--dest", str(self.tmp / "chosen"))
        self.edit_state(self.target, fail=[])
        self.assertEqual(self.status()["state"], "failed")

    def add_another(self):
        """Another repository on the source with the slug and the board of the project that was removed."""
        other = self.make_bare("acme", "gadgets")
        shutil.rmtree(self.source.src)
        self.edit_state(self.source, boards={})
        self.on(self.source, "add", "--slug", "widgets", "--client", "acme", "--clone", str(other))
        return other

    def test_the_key_before_each_step(self):
        for way in self.both_ways():
            module, seen = load_module(), []
            write = module.write_json_atomic

            def watch(path, data):
                if path == self.move_file():
                    seen.append(data["key"])
                write(path, data)

            with mock.patch.dict(os.environ, self.env, clear=True), mock.patch.object(module, "write_json_atomic", watch), \
                    contextlib.redirect_stdout(io.StringIO()):
                module.main(["--hermes-home", str(self.home), *self.args])
            # A project without an entry here has the key that the source gives.
            self.assertEqual(seen, [self.key() if way == "to" else None, *[self.key()] * 5])

    def test_an_older_script_on_the_source_gives_no_key(self):
        self.begin("from")
        script = self.box.home / "issue-flow" / "projects.py"
        text, line = script.read_text(), ', "key": project_key(entry),\n'
        self.assertEqual(text.count(line), 1)
        script.write_text(text.replace(line, ",\n"))
        self.hook("pre-receive", "exit 1\n")
        self.fails(*self.args)
        stored = json.loads(self.move_file().read_text())
        self.assertIsNone(stored["key"])
        self.assertEqual(self.status()["state"], "failed")
        (self.origin / "hooks" / "pre-receive").unlink()
        # `--continue` has nothing to compare then, also when the file has a key.
        self.move_file().write_text(json.dumps({**stored, "key": "0" * 16}))
        self.assertEqual(self.transfer("--continue"), self.expected())
        self.assertEqual(json.loads(self.move_file().read_text())["key"], self.key())

    def test_remove_deletes_the_state_and_the_next_project_has_none(self):
        self.begin("to")
        self.failed_move()
        self.assertEqual(self.ok("remove", "--slug", "widgets"), {"removed": "widgets", "boardArchived": False})
        self.assertFalse(self.move_file().exists())
        self.add_another()
        self.assertEqual(self.status(), {"slug": "widgets", "state": "none"})

    def test_a_state_that_cannot_be_deleted_is_a_warning_and_is_not_of_the_next_project(self):
        self.begin("to")
        self.failed_move()
        folder = self.move_file().parent
        folder.chmod(0o500)
        self.addCleanup(folder.chmod, 0o700)
        self.assertEqual(self.ok("remove", "--slug", "widgets"), {
            "removed": "widgets", "boardArchived": False,
            "warnings": ["the state of the last move could not be deleted: Permission denied"]})
        self.assertIsNone(self.entry(self.here))
        self.assertTrue(self.move_file().exists())
        other = self.add_another()
        self.assertEqual(self.status(), {"slug": "widgets", "state": "none"})
        # The options of the old move are not of this project either.
        folder.chmod(0o700)
        out = self.ok("transfer", "--slug", "widgets", "--to", "thebeast", "--continue", "--dry-run")
        self.assertEqual((out["slug"], out["dryRun"]), ("widgets", True))
        out = self.ok("transfer", "--slug", "widgets", "--to", "thebeast", "--continue")
        self.assertEqual((out["target"]["path"], self.entry(self.box)["path"]), (str(self.copy), str(self.copy)))
        stored = json.loads(self.move_file().read_text())
        self.assertEqual((stored["key"], stored["dest"]), (self.key(origin=other), None))

    def test_continue_refuses_another_project_of_the_source_without_an_entry_here(self):
        self.begin("from")
        hook = self.hook("pre-receive", "exit 1\n")
        chosen = str(self.tmp / "chosen")
        self.fails(*self.args, "--dest", chosen)
        hook.unlink()
        self.on(self.source, "remove", "--slug", "widgets")
        other = self.add_another()
        self.assertIsNone(self.entry(self.here))
        before = self.move_file().read_text()
        message = "the last move of widgets was of another project; run it again without --continue"
        self.assertEqual(self.fails(*self.args, "--continue", "--dry-run"), f"projects.py: {message}\n")
        self.assertEqual(self.move_file().read_text(), before)
        # A source that does not answer gives no key. The file then still has the key of its options.
        self.env.update(FAKE_SSH_MODE="fail", FAKE_SSH_STDERR="no route")
        self.fails(*self.args, "--continue")
        del self.env["FAKE_SSH_MODE"], self.env["FAKE_SSH_STDERR"]
        self.assertEqual(json.loads(self.move_file().read_text())["key"], self.key())
        for _ in range(2):      # a refusal does not make the options count for the next run
            self.assertEqual(self.fails(*self.args, "--continue"), f"projects.py: {message}\n")
            self.assertEqual(json.loads(self.move_file().read_text())["key"], self.key())
            self.assertEqual(self.moving(), self.state_of("inspect", "source", "failed", message, dest=chosen))
        out = self.ok(*self.args)
        self.assertEqual((out["target"]["path"], Path(chosen).exists()), (str(self.copy), False))
        stored = json.loads(self.move_file().read_text())
        self.assertEqual((stored["state"], stored["key"], stored["dest"]), ("done", self.key(origin=other), None))

    def test_remove_without_a_move_has_no_warning(self):
        self.begin("to")
        self.move_file().parent.write_text("a file is in the place of the folder")
        self.assertEqual(self.ok("remove", "--slug", "widgets"), {"removed": "widgets", "boardArchived": False})

    def test_a_file_with_the_key_of_another_project_gives_none(self):
        self.begin("to")
        self.failed_move()
        stored = json.loads(self.move_file().read_text())
        for key, state in ((stored["key"], "failed"), ("0" * 16, "none"), (None, "failed"), (7, "failed")):
            with self.subTest(key=key):
                self.move_file().write_text(json.dumps({**stored, "key": key}))
                self.assertEqual(self.status(), {**stored, "key": key} if state == "failed" else {"slug": "widgets", "state": "none"})
        # Without a clone the project has no key, so nothing can be compared.
        self.move_file().write_text(json.dumps({**stored, "key": "0" * 16}))
        shutil.rmtree(self.repo)
        self.assertEqual(self.status()["state"], "failed")


class StepsOfTheOtherMachine(MoveBase):
    """Contract 12.109: `take` and `release` through `transfer-step` delete the state of the last move here."""

    UNDELETED = "the state of the last move could not be deleted: Permission denied"

    def setUp(self):
        super().setUp()
        self.begin("to")

    def step(self, name):
        """Run one step here, as the other machine does. Gives the process."""
        requests = {
            "inspect": {"side": "source", "target": "thebeast"}, "push": {}, "release": {"target": "thebeast"},
            "take": {"origin": str(self.origin), "dest": None, "keep": False, "project": {
                "client": "acme", "board": "if-widgets", "discordChannel": CHANNEL, "notifyTarget": f"discord:{CHANNEL}"}}}
        return self.cli("transfer-step", name, "--request", json.dumps({"slug": "widgets", **requests[name]}))

    def output(self, name, *warnings):
        """The whole output of the first `take` or `release` here."""
        if name == "release":
            return {"commented": OPEN, "gateway": None, "warnings": [*warnings]}
        return {"target": {"path": str(self.repo), "board": "if-widgets", "created": {"clone": False, "board": False}},
                "commentedBack": [], "gateway": None, "warnings": [NO_TOKEN, *warnings]}

    def succeeds(self, name, *warnings):
        r = self.step(name)
        self.assertEqual((r.returncode, r.stderr), (0, ""))
        self.assertEqual(json.loads(r.stdout), self.output(name, *warnings))
        self.assertEqual(self.entry(self.here)["owner"], "local" if name == "take" else "thebeast")

    def store(self, state="failed"):
        """The state file of an earlier move of this machine. `running` without a lock is a process that has ended."""
        ends = {"running": ("take", "target"), "done": ("release", "source", "done", None, self.expected())}
        stored = {**self.state_of(*ends.get(state, ("take", "target", state, "The whole reason."))),
                  "startedAt": "2026-12-27T01:02:03Z", "at": "2026-12-27T01:02:09Z", "key": self.key(), "run": "0" * 16}
        self.move_file().parent.mkdir(exist_ok=True)
        self.move_file().write_text(json.dumps(stored))
        return self.move_file().read_bytes()

    def test_they_delete_the_state_in_each_state(self):
        for name in ("take", "release"):
            for state in ("failed", "stopped", "done", "running"):
                with self.subTest(step=name, state=state):
                    self.setUp()
                    self.store(state)
                    self.succeeds(name)
                    self.assertFalse(self.move_file().exists())
                    self.assertEqual(self.status(), {"slug": "widgets", "state": "none"})

    def test_without_a_state_they_have_no_warning_and_make_no_lock(self):
        for name in ("take", "release"):
            self.succeeds(name)
            self.assertFalse((self.here.home / "issue-flow" / "transfer-widgets.lock").exists())

    def test_the_other_steps_and_a_step_that_fails_keep_the_state(self):
        before = self.store()
        for name in ("inspect", "push"):
            self.assertEqual(self.step(name).returncode, 0)
            self.assertEqual(self.move_file().read_bytes(), before)
        self.edit_state(self.here, fail=["comment t_b"])
        self.assertEqual(self.step("release").returncode, 1)
        self.assertEqual(self.move_file().read_bytes(), before)
        self.edit_state(self.here, fail=["boards create"], boards={})
        self.assertEqual(self.step("take").returncode, 1)
        self.assertEqual(self.move_file().read_bytes(), before)

    def test_a_move_that_runs_here_keeps_its_state(self):
        first = self.begin_move()
        before = self.move_file().read_bytes()
        self.succeeds("take")
        self.assertEqual(self.move_file().read_bytes(), before)
        self.go.write_text("")
        out, err = first.communicate(timeout=120)
        self.assertEqual((first.returncode, err, json.loads(out)), (0, "", self.expected()))
        self.assertEqual(self.moving(), self.state_of("release", "source", "done", result=self.expected()))

    def test_release_keeps_the_state_of_a_move_that_runs_here(self):
        before, lock = self.store("running"), self.here.home / "issue-flow" / "transfer-widgets.lock"
        with open(lock, "w") as handle:
            fcntl.flock(handle, fcntl.LOCK_EX)
            self.succeeds("release")
            self.assertEqual(self.move_file().read_bytes(), before)

    def test_a_reader_of_the_state_does_not_keep_it(self):
        self.store()
        with open(self.here.home / "issue-flow" / "transfer-widgets.lock", "w") as handle:
            fcntl.flock(handle, fcntl.LOCK_SH)
            self.succeeds("release")
        self.assertFalse(self.move_file().exists())

    def test_a_move_that_starts_during_the_delete_waits_for_it(self):
        """The new move must not lose its file, and it must not be refused."""
        self.store()
        module, seen = load_module(), []
        forget = module.forget_move

        def look(home, slug):
            with open(module.move_lock_path(home, slug)) as handle:
                with self.assertRaises(BlockingIOError):
                    fcntl.flock(handle, fcntl.LOCK_EX | fcntl.LOCK_NB)
                fcntl.flock(handle, fcntl.LOCK_SH | fcntl.LOCK_NB)      # so `transfer_lock` tries again
            seen.append(slug)
            return forget(home, slug)

        with mock.patch.object(module, "forget_move", look):
            self.assertEqual(module.forget_ended_move(self.here.home, "widgets"), [])
        self.assertEqual((seen, self.move_file().exists()), (["widgets"], False))

    def test_a_state_that_cannot_be_deleted_is_a_warning(self):
        """With 0400 and 0000 the step cannot even look at the file. That is not the same as no file."""
        for name in ("take", "release"):
            for mode in (0o500, 0o400, 0o000):
                with self.subTest(step=name, mode=oct(mode)):
                    self.setUp()
                    before, folder = self.store(), self.move_file().parent
                    self.addCleanup(folder.chmod, 0o700)
                    folder.chmod(mode)
                    try:
                        self.succeeds(name, "the record of the move cannot be written: Permission denied",
                                      self.UNDELETED)
                    finally:
                        folder.chmod(0o700)
                    self.assertEqual(self.move_file().read_bytes(), before)

    def test_a_file_in_the_place_of_the_folder_is_no_state(self):
        self.move_file().parent.write_text("a file is in the place of the folder")
        for name in ("take", "release"):
            self.succeeds(name, "the record of the move cannot be written: File exists")
            self.assertFalse((self.here.home / "issue-flow" / "transfer-widgets.lock").exists())
        self.assertEqual(self.status(), {"slug": "widgets", "state": "none"})

    def test_the_machine_that_calls_shows_the_warning_with_the_side(self):
        """The older state is on box, and this machine calls the move."""
        folder = self.box.home / "issue-flow" / "transfers"
        folder.mkdir()
        (folder / "widgets.json").write_text("{}")
        folder.chmod(0o500)
        self.addCleanup(folder.chmod, 0o700)
        expected = self.expected()
        record = "the record of the move cannot be written: Permission denied"       # contract 12.190
        expected["warnings"][1:1] = [f"target: {record}", f"target: {self.UNDELETED}", f"target: {record}"]
        expected["warnings"].insert(-1, f"target: the record of the move was not finished there: {record}")
        self.assertEqual(expected["warnings"][-1], LEFT_HERE)
        self.assertEqual(self.transfer(), expected)

    def test_a_state_that_goes_away_during_a_look_is_none(self):
        self.store("running")
        module, none = load_module(), {"slug": "widgets", "state": "none", "last": None}
        look = SimpleNamespace(slug="widgets")
        (self.here.home / "issue-flow" / "transfer-widgets.lock").write_text("")
        with mock.patch.object(module, "read_move", side_effect=[json.loads(self.move_file().read_text()), None]):
            self.assertEqual(module.cmd_transfer_status(self.here.home, look), none)
        read = module.read_json_object

        def late(path, what):
            path.unlink()
            return read(path, what)

        with mock.patch.object(module, "read_json_object", late):
            self.assertIsNone(module.read_move(self.here.home, "widgets"))


class ContinueKeepsTheOptions(MoveBase):
    """Contract 12.106: `transfer --continue`."""

    def setUp(self):
        super().setUp()
        self.chosen = self.tmp / "chosen" / "folder"

    def plain(self):
        """The command that the page sends: no --dest and no --as."""
        return [part for part in self.args if part not in ("--as", "laptop")]

    def set_host(self, name):
        """The short host name is the default of --as."""
        folder = self.tmp / "host"
        folder.mkdir(exist_ok=True)
        (folder / "sitecustomize.py").write_text(f"import socket\nsocket.gethostname = lambda: {name!r}\n")
        self.env["PYTHONPATH"] = str(folder)

    def fails_in(self, step, *extra):
        """The move fails in `take` or in `push`."""
        hook = None
        if step == "take":
            self.edit_state(self.target, fail=["boards create"])
        else:
            hook = self.hook("pre-receive", "exit 1\n")
        self.assertIn(f"projects.py: step {step} failed on the ", self.fails(*self.args, *extra))
        if hook:
            hook.unlink()
        else:
            self.edit_state(self.target, fail=[])

    def options(self):
        stored = json.loads(self.move_file().read_text())
        return stored["state"], stored["dest"], stored["as"]

    def test_a_move_that_failed_ends_with_the_stored_values(self):
        for step in ("take", "push"):
            for way in self.both_ways():
                with self.subTest(step=step, way=way):
                    self.set_host("another-name")
                    self.copy = self.chosen
                    given = str(self.chosen), None if way == "to" else "laptop"
                    self.fails_in(step, "--dest", given[0])
                    self.assertEqual(self.options(), ("failed", *given))
                    out = self.ok(*self.plain(), "--continue")
                    self.assertEqual(self.options(), ("done", *given))
                    self.assertEqual((out["target"]["path"], out["warnings"]), (given[0], self.expected()["warnings"]))
                    self.assert_moved()
            self.setUp()

    def test_a_second_failure_keeps_them_and_a_move_that_was_killed_has_them(self):
        self.begin("from")
        self.set_host("another-name")
        self.args += ["--dest", str(self.chosen)]
        self.end_move(self.begin_move())
        self.blocker.unlink()
        self.assertEqual(self.status()["state"], "stopped")
        self.args = [*self.plain()[:-2], "--continue"]
        self.fails_in("take")
        self.assertEqual(self.options(), ("failed", str(self.chosen), "laptop"))
        self.copy = self.chosen
        self.ok(*self.args)
        self.assert_moved()

    def test_the_preview_takes_them_too(self):
        self.begin("from")
        self.set_host("local")      # no name for this machine, so the stored one must count
        self.fails_in("push")
        before = self.photo()
        self.assertIs(self.ok(*self.plain(), "--continue", "--dry-run")["dryRun"], True)
        self.assertEqual(self.photo(), before)
        self.assertEqual(self.fails(*self.plain(), "--dry-run"),
                         "projects.py: the name 'local' means the machine itself; give another name with --as\n")

    def test_the_command_line_wins(self):
        self.begin("from")
        self.fails_in("push", "--dest", str(self.tmp / "first"))
        self.copy, self.name = self.chosen, "desk"
        self.ok(*self.plain(), "--continue", "--dest", str(self.chosen), "--as", "desk")
        self.assertEqual(self.options(), ("done", str(self.chosen), "desk"))
        self.assertFalse((self.tmp / "first").exists())
        self.assertEqual(self.entry(self.source)["owner"], "desk")

    def test_each_other_case_changes_nothing(self):
        """The clone goes into the default folder, and the owner has the default name."""
        def ends(**changes):
            stored = {**self.state_of("take", "target", "failed", "x", dest=str(self.chosen)), "as": "laptop",
                      "startedAt": "2026-12-27T01:02:03Z", "at": "2026-12-27T01:02:09Z", "key": self.key(), **changes}
            self.move_file().parent.mkdir(exist_ok=True)
            self.move_file().write_text(json.dumps(stored))

        done = {"state": "done", "step": "release", "side": "source", "message": None}
        cases = {"another machine": lambda: ends(**{"from": "box"}), "the other direction": lambda: ends(**{"from": "local", "to": "thebeast"}),
                 "a move that is done": lambda: ends(**done), "no file": lambda: None,
                 "no JSON object": lambda: (ends(), self.move_file().write_text("[]")),
                 "a file of an older version": lambda: ends(dest=None, **{"as": None}),
                 "values of another kind": lambda: ends(dest=7, **{"as": ["x"]})}
        for name, prepare in cases.items():
            with self.subTest(name=name):
                self.setUp()
                self.begin("from")
                self.set_host("Desk.lan")
                prepare()
                self.ok(*self.plain(), "--continue")
                self.assertEqual(self.options(), ("done", None, None))
                self.assertFalse(self.chosen.exists())
                self.assertEqual((self.entry(self.target)["path"], self.entry(self.source)["owner"]), (str(self.copy), "desk"))

    def test_without_the_option_nothing_is_taken(self):
        self.begin("to")
        self.fails_in("push", "--dest", str(self.chosen))
        self.assertEqual(self.transfer(), self.expected())
        self.assertFalse(self.chosen.exists())
        self.assertEqual(self.options(), ("done", None, None))

    def test_a_relative_folder_of_this_machine_is_stored_with_its_whole_path(self):
        """The page continues in another folder than the shell."""
        self.begin("from")
        self.fails_in("push", "--dest", "chosen/folder")
        folder = json.loads(self.move_file().read_text())["dest"]
        self.assertTrue(Path(folder).is_absolute() and folder.endswith("/chosen/folder"), folder)
        module = load_module()
        for text in ("~/x", "/srv/x"):
            self.assertEqual(module.given_folder(text), text)

    def test_an_error_of_the_options_comes_before_the_lock(self):
        self.begin("from")
        before = self.photo()
        self.assertEqual(self.fails(*self.plain(), "--continue", "--as", "local"),
                         "projects.py: the name 'local' means the machine itself; give another name with --as\n")
        self.assertEqual(self.photo(), before)

    # -- `--run`: the command compares the run, so a reader of the state cannot continue another one --

    def run_id(self):
        return json.loads(self.move_file().read_text())["run"]

    def refuses_run(self, run, *extra):
        """Exit 1 with the exact text. Each file has the same bytes, and the other machine gets no call."""
        before, calls = self.photo(), self.ssh_log.read_bytes()
        r = self.cli(*self.plain(), "--continue", "--run", run, *extra)
        self.assertEqual((r.returncode, r.stdout, r.stderr),
                         (1, "", "projects.py: another move of widgets ran in the meantime, so nothing was moved\n"))
        self.assertEqual(self.photo(), before)
        self.assertEqual(self.ssh_log.read_bytes(), calls)

    def test_the_run_of_the_file_goes_on_with_its_options(self):
        for way in self.both_ways():
            with self.subTest(way=way):
                self.set_host("another-name")
                self.copy = self.chosen
                given = str(self.chosen), None if way == "to" else "laptop"
                self.fails_in("take", "--dest", given[0])
                run = self.run_id()
                before = self.photo()
                self.assertIs(self.ok(*self.plain(), "--continue", "--run", run, "--dry-run")["dryRun"], True)
                self.assertEqual(self.photo(), before)
                self.ok(*self.plain(), "--continue", "--run", run)
                self.assertEqual(self.options(), ("done", *given))
                self.assertNotEqual(self.run_id(), run)
                self.assert_moved()

    def test_another_run_is_refused(self):
        for way in self.both_ways():
            self.set_host("another-name")
            self.fails_in("take")
            first = self.run_id()
            self.fails_in("take", "--dest", str(self.chosen))
            stored = json.loads(self.move_file().read_text())
            other = {**stored, "key": "0" * 16}
            older = {name: value for name, value in stored.items() if name != "run"}
            cases = {"another run": (first, json.dumps(stored)), "an empty value": ("", json.dumps(stored)),
                     "a file of an older version": (first, json.dumps(older)), "no JSON object": (first, "[]"),
                     "no file": (first, None)}
            if way == "to":     # the entry here gives the key of the project
                cases["the run of another project"] = (stored["run"], json.dumps(other))
            for name, (run, text) in cases.items():
                with self.subTest(way=way, name=name):
                    if text is None:
                        self.move_file().unlink()
                    else:
                        self.move_file().write_text(text)
                    self.refuses_run(run)
                    self.refuses_run(run, "--dry-run")
                    self.assertEqual(self.move_file().read_text() if text else self.move_file().exists(), text or False)

    def test_a_run_that_came_before_the_lock_is_refused(self):
        """The page compared the run, and then another window moved the project. Only the lock ends that gap."""
        self.begin("to")
        self.fails_in("take")
        stored = json.loads(self.move_file().read_text())
        module, later = load_module(), json.dumps({**stored, "run": "0" * 16, "dest": str(self.chosen)})
        lock, calls = module.transfer_lock, self.ssh_log.read_bytes()

        @contextlib.contextmanager
        def late(home, slug):
            self.move_file().write_text(later)
            with lock(home, slug):
                yield

        err = io.StringIO()
        with mock.patch.dict(os.environ, self.env, clear=True), mock.patch.object(module, "transfer_lock", late), \
                contextlib.redirect_stderr(err), self.assertRaises(SystemExit) as stop:
            module.main(["--hermes-home", str(self.home), *self.args, "--continue", "--run", stored["run"]])
        self.assertEqual((stop.exception.code, err.getvalue()),
                         (1, "projects.py: another move of widgets ran in the meantime, so nothing was moved\n"))
        self.assertEqual((self.move_file().read_text(), self.ssh_log.read_bytes()), (later, calls))


class StateOfAnOlderVersion(MoveBase):
    """A state file from before contract 12.106 has no `key`, no `dest`, no `as` and no `run`."""

    def test_it_is_shown_and_continued_as_before(self):
        for way in self.both_ways():
            with self.subTest(way=way):
                self.edit_state(self.target, fail=["boards create"])
                self.fails(*self.args)
                self.edit_state(self.target, fail=[])
                stored = json.loads(self.move_file().read_text())
                for name in ("key", "dest", "as", "run"):
                    del stored[name]
                self.move_file().write_text(json.dumps(stored))
                self.assertEqual(self.status(), stored)
                self.move_file().write_text(json.dumps({**stored, "state": "running", "message": None}))
                self.assertEqual(self.status(), {**stored, "state": "stopped", "message": STOPPED})
                out = self.transfer("--continue")
                self.assertEqual(out["target"], {"path": str(self.copy), "board": "if-widgets", "created": self.created(clone=False)})
                self.assert_moved()


class MachineProjects(TransferBase):
    ENTRIES = [{"slug": "widgets", "client": "acme", "path": "/srv/hidden-path", "board": "if-hidden-board",
                "forge": {"type": "github", "owner": "hidden-owner", "repo": "hidden-repo"}, "discordChannel": CHANNEL,
                "notifyTarget": f"discord:{CHANNEL}", "addedAt": "2026-12-27T01:02:03Z", "owner": "local"},
               {"slug": "gadgets", "client": "hidden-client", "path": "/srv/hidden-two", "owner": "hidden-machine"},
               {"slug": "older", "client": "acme", "path": "/srv/hidden-three"}]
    SHOWN = [{"slug": "widgets", "owned": True, "key": None}, {"slug": "gadgets", "owned": False, "key": None},
             {"slug": "older", "owned": True, "key": None}]

    def there(self, text):
        (self.box.home / "issue-flow" / "projects.json").write_text(text)

    def asks(self, **expected):
        """The whole output. Neither machine changes, and no `hermes` starts there."""
        before, calls = self.photo(), self.box.log.read_bytes()
        out = self.ok("machine-projects", "--machine", "thebeast")
        self.assertEqual(out, {"machine": "thebeast", "ok": True, "projects": [], "error": None, **expected})
        self.assertEqual((self.photo(), self.box.log.read_bytes()), (before, calls))

    def setUp(self):
        super().setUp()
        self.box.log.touch()
        self.there(json.dumps({"version": 1, "projects": self.ENTRIES, "clients": [{"slug": "hidden-client"}]}))

    def test_the_owned_entries_and_one_of_another_owner(self):
        self.asks(projects=self.SHOWN)

    def test_no_other_field_leaves_the_other_machine(self):
        module = load_module()
        with mock.patch.dict(os.environ, self.env, clear=True):
            answer = module.remote_json(module.load_machines(self.home)[0], module.REMOTE_PROJECTS, {})
        self.assertEqual(answer, {"ok": True, "projects": self.SHOWN})
        self.assertNotIn("hidden", self.cli("machine-projects", "--machine", "thebeast").stdout)

    def test_the_key_of_a_project_with_its_clone(self):
        """Contract 12.106: two machines with one slug, for one repository and for two."""
        there = self.make_repo("there", remote="https://user:secret@github.com/Hidden-Owner/hidden-repo.git")
        entry = {**self.ENTRIES[0], "path": str(there)}
        self.there(json.dumps({"version": 1, "projects": [entry, self.ENTRIES[1]], "clients": []}))
        key = key_of("github", "github.com", "hidden-owner", "hidden-repo", "if-hidden-board")
        self.asks(projects=[{"slug": "widgets", "owned": True, "key": key}, self.SHOWN[1]])
        output = self.cli("machine-projects", "--machine", "thebeast").stdout
        for word in ("hidden", "secret", "github"):
            self.assertNotIn(word, output.lower())
        for remote, same in (("git@github.com:hidden-owner/hidden-repo.git", True), ("https://github.com/acme/widgets.git", False)):
            here = self.make_repo("here-" + str(same), remote=remote)
            (self.home / "issue-flow" / "projects.json").write_text(json.dumps({"version": 1, "projects": [{**entry, "path": str(here)}]}))
            self.assertEqual(self.ok("list")["projects"][0]["key"] == key, same)

    def test_an_answer_without_a_key_has_null(self):
        self.env.update(FAKE_SSH_MODE="output", FAKE_SSH_STDOUT='{"ok": true, "projects": [{"slug": "a", "owned": true}]}')
        self.asks(projects=[{"slug": "a", "owned": True, "key": None}])

    def test_an_empty_and_a_missing_registry(self):
        self.there(json.dumps({"version": 1, "projects": [], "clients": []}))
        self.asks()
        (self.box.home / "issue-flow" / "projects.json").unlink()
        self.asks()

    def test_an_old_projects_py_there_does_not_matter(self):
        script = self.box.home / "issue-flow" / "projects.py"
        script.write_text("import sys\nsys.exit(\"projects.py: argument command: invalid choice: 'machine-projects'\")\n")
        self.asks(projects=self.SHOWN)

    def test_a_machine_that_does_not_answer(self):
        self.env.update(FAKE_SSH_MODE="fail", FAKE_SSH_STDERR="ssh: connect to host 10.0.0.2 port 22: No route to host")
        self.asks(ok=False, error="ssh: connect to host 10.0.0.2 port 22: No route to host")

    def test_a_registry_that_cannot_be_read(self):
        for text in ("{", "[]", '{"version": 2, "projects": []}', '{"version": 1, "projects": [{}]}'):
            with self.subTest(text=text):
                self.there(text)
                self.asks(ok=False, error="the registry of the machine cannot be read")

    def test_an_answer_of_another_shape(self):
        for answer in ("hello", "{}", '{"ok": true, "projects": [{"slug": "a b", "owned": true}]}',
                       '{"ok": true, "projects": [{"slug": "a", "owned": "yes"}]}', '{"ok": true, "projects": ["a"]}',
                       '{"ok": true, "projects": [{"slug": "a", "owned": true, "key": "acme/widgets"}]}'):
            with self.subTest(answer=answer):
                self.env.update(FAKE_SSH_MODE="output", FAKE_SSH_STDOUT=answer)
                self.asks(ok=False, error="the machine gave no answer that can be read")

    def test_a_machine_that_is_not_saved(self):
        for name in ("aibox", "local"):
            self.assertEqual(self.fails("machine-projects", "--machine", name),
                             f"projects.py: no saved SSH machine '{name}' on this host\n")
        self.assertFalse(self.ssh_log.exists())


class HeldProject(TransferBase):
    """Contract 12.189: a hold goes with the project."""

    WARNING = "target: the hold of the project did not move: the projects.py there is older"
    ON_HOLD = ("This project is ON HOLD: the audit runs. Answer questions. Start no card and no run, merge nothing "
               "and deploy nothing. Ada releases the hold.")

    def hold_it(self, way, had_before=False):
        self.begin(way)
        if had_before:
            self.had_before()
        self.on(self.source, "set", "--slug", "widgets", "--hold", "the audit runs", "--hold-by", "Ada")
        return self.entry(self.source)["hold"]

    def back(self, *extra):
        """The move in the other direction, from the same machine."""
        args = (["--from", "thebeast", "--as", "laptop"] if self.way == "to" else ["--to", "thebeast"])
        return self.ok("transfer", "--slug", "widgets", *self.CARDS, *args, *extra)

    def local(self, repo):
        return json.loads((repo / LOCAL).read_text())

    def last_line(self, side):
        (text,) = re.findall(r"""(?m)^\s+'\d+': (".*")$""", (side.home / "config.yaml").read_text())
        return json.loads(text).splitlines()[-1]

    def assert_held(self, side, repo, hold):
        self.assertEqual(self.entry(side)["hold"], hold)
        self.assertEqual(self.local(repo), {"board": "if-widgets", "notifyTarget": f"discord:{CHANNEL}",
                                            "hold": hold, "slug": "widgets"})
        self.assertEqual(self.last_line(side), self.ON_HOLD)

    def test_the_target_has_the_hold_and_the_first_machine_has_it_after_the_way_back(self):
        for way in ("to", "from"):
            for had_before in (False, True):
                with self.subTest(way=way, had_before=had_before):
                    self.setUp()
                    hold = self.hold_it(way, had_before)
                    self.assertEqual(self.transfer("--dry-run")["hold"], hold)
                    self.assertEqual(self.transfer()["hold"], hold)
                    self.assert_held(self.target, self.copy, hold)
                    self.assertEqual(self.transfer()["hold"], hold)       # a second run
                    self.assertEqual(self.back()["hold"], hold)
                    self.assert_held(self.source, self.repo, hold)

    def test_a_release_on_the_target_and_the_way_back_leave_no_hold(self):
        for way in ("to", "from"):
            with self.subTest(way=way):
                self.setUp()
                self.hold_it(way)
                self.transfer()
                self.on(self.target, "set", "--slug", "widgets", "--release-hold")
                self.assertIsNone(self.transfer()["hold"])      # a second run does not bring it back
                self.assertNotIn("hold", self.entry(self.target))
                self.assertIsNone(self.back("--dry-run")["hold"])
                self.assertIsNone(self.back()["hold"])
                for side, repo in ((self.source, self.repo), (self.target, self.copy)):
                    self.assertNotIn("hold", self.entry(side))
                    self.assertNotIn("hold", self.local(repo))
                    self.assertNotIn("slug", self.local(repo))
                self.assertNotIn("ON HOLD", self.last_line(self.source))

    def test_a_hold_that_changes_during_the_move_stops_the_release(self):
        self.begin("to")
        changed = self.box.home / "issue-flow" / "projects.py"
        # The target sets the hold on the source while it takes the project.
        text = changed.read_text()
        old = '    """Make this machine the owner: the steps of `add --clone`, or those of `set --owner local`.\n'
        self.assertIn('def step_take(home, request):\n' + old, text)
        source = str(self.here.home / "issue-flow" / "projects.json")
        add = ('def step_take(home, request):\n'
               f'    data = json.loads(Path({source!r}).read_text())\n'
               '    data["projects"][0]["hold"] = {"reason": "late", "by": "Ada", "since": "2027-01-01T00:00:00Z"}\n'
               f'    Path({source!r}).write_text(json.dumps(data))\n'
               '    return real_take(home, request)\n\n\ndef real_take(home, request):\n')
        changed.write_text(text.replace('def step_take(home, request):\n', add))
        r = self.cli(*self.args)
        self.assertEqual((r.returncode, r.stderr), (1, (
            "projects.py: step release failed on the source machine: the hold of the project changed during the "
            f"move{AGAIN}")))
        self.assertNotIn("owner", self.local(self.repo))
        changed.write_text(text)
        self.assertEqual(self.transfer()["hold"]["reason"], "late")
        self.assertEqual(self.entry(self.target)["hold"]["reason"], "late")

    def test_a_second_run_keeps_a_hold_that_the_target_got_after_a_failed_release(self):
        self.begin("to")
        self.edit_state(self.source, fail=["comment t_a"])
        self.assertEqual(self.cli(*self.args).returncode, 1)
        self.edit_state(self.source, fail=[])
        self.on(self.target, "set", "--slug", "widgets", "--hold", "the audit runs", "--hold-by", "Ada")
        hold = self.entry(self.target)["hold"]
        self.assertEqual(self.transfer("--dry-run")["hold"], hold)
        self.assertEqual(self.transfer()["hold"], hold)
        self.assert_held(self.target, self.copy, hold)

    def older_box(self, *changes):
        """Give the other machine a projects.py without the hold."""
        script = self.box.home / "issue-flow" / "projects.py"
        text = script.read_text()
        for old, new in changes:
            self.assertIn(old, text)
            text = text.replace(old, new)
        script.write_text(text)

    def test_an_older_target_drops_the_hold_and_the_caller_warns(self):
        hold = self.hold_it("to")
        self.older_box(('"discordQuestions", "hold")', '"discordQuestions")'), ('"keepsHold": True', '"older": True'),
                       ('parsed.held = project.get("hold")', "parsed.held = None"))
        self.assertEqual(self.transfer("--dry-run")["warnings"], [self.WARNING])
        self.assertEqual(self.transfer(), self.expected(hold=hold, warnings=[self.WARNING]))
        self.assertNotIn("hold", self.entry(self.target))

    def test_an_older_source_leaves_the_hold_of_the_target(self):
        self.begin("from")
        self.had_before()
        hold = {"reason": "the audit runs", "by": "Ada", "since": "2027-01-01T00:00:00Z"}
        self.set_entry(self.target, hold=hold)
        self.older_box(('"discordQuestions", "hold")', '"discordQuestions")'),
                       ('"hold": entry.get("hold")},\n            "values"', '},\n            "values"'))
        self.assertEqual(self.transfer()["hold"], hold)
        self.assert_held(self.target, self.copy, hold)


class BoardBase(TransferBase):
    """A move that carries the board (contract 12.188). Each machine has the profile `if-pm` and no `if-worker`."""

    CARDS = []
    SAID = [{"author": "someone", "body": "first comment", "created_at": 1}]
    # One card for each state of the issue, and an archived one.
    SENT = {
        "t_a": {"status": "blocked", "assignee": "if-worker", "comments": SAID, "attachments": ["note.txt"]},
        "t_b": {"status": "review", "assignee": "if-pm", "workspace_kind": "worktree", "workspace_path": "/w",
                "branch_name": "issue/1-x"},
        "t_c": {"status": "scheduled", "scheduled_until": None},
        "t_d": {"status": "todo", "assignee": "default", "parents": ["t_a"]},
        "t_e": {"status": "done", "assignee": "gone"},
        "t_f": {"status": "archived"},
    }

    wrap = SourceSilentFirst.wrap
    calls_of = SaysBack.calls_of

    def setUp(self):
        super().setUp()
        for side in (self.here, self.box):
            self.edit_state(side, folders=True)

    def begin(self, way, *extra):
        super().begin(way, *extra)
        self.cards(self.source, **self.SENT)

    def unwrap(self):
        """Take the script of `wrap` away on both machines."""
        self.env["ISSUE_FLOW_HERMES_BIN"] = str(FIX / "hermes")
        file = self.home / "gateway-connections.json"
        data = json.loads(file.read_text())
        data["connections"][0]["remoteHermesPath"] = str(FIX / "hermes")
        file.write_text(json.dumps(data))

    def retired(self, side):
        """The folders of the retired boards of one machine, the oldest one first."""
        return sorted(str(path) for path in (side.home / "kanban" / "boards" / "_archived").glob("*"))

    def retired_cards(self, folder):
        return [card["id"] for card in json.loads((Path(folder) / "kanban.db").read_text())]

    def on_board(self, side):
        return json.loads(side.state.read_text())["cards"].get("if-widgets", [])

    def row(self, card, status, lands=None, assignee=None, here=True):
        return {"id": card, "title": card, "status": status, "lands": lands or status, "assignee": assignee,
                "assigneeHere": here}

    def rows(self):
        return [self.row("t_a", "blocked", assignee="if-worker", here=False), self.row("t_b", "review", assignee="if-pm"),
                self.row("t_c", "scheduled"), self.row("t_d", "todo", assignee="default")]

    def moved_board(self, **changes):
        """The key `board` after the move of the cards `SENT`."""
        return {"cards": 6, "open": self.rows(), "leftOnOldBoard": [],
                "retired": {"source": self.retired(self.source)[-1], "target": None}, **changes}

    def expected(self, **changes):
        out = super().expected(**{"commented": [], "board": None, "left": {"dirty": [], "detached": [], "cards": []},
                                  "target": {"path": str(self.copy), "board": "if-widgets",
                                             "created": self.created(board=False)}, **changes})
        return {**out, "board": changes.get("board") or self.moved_board()}

    def assert_cards(self):
        """The source has only the retired board. The target has each card one time, as it was."""
        self.assertTrue(self.board(self.source)["archived"])
        self.assertEqual(self.on_board(self.source), [])
        self.assertEqual(self.retired_cards(self.retired(self.source)[-1]), list(self.SENT))
        self.assertEqual([path.name for path in (self.source.home / "kanban" / "boards" / "if-widgets").iterdir()],
                         ["board.json"])
        got = [{key: value for key, value in card.items() if key != "events"} for card in self.on_board(self.target)]
        self.assertEqual(got, [{"id": card, "title": card, **values,
                                **({"workspace_path": None, "branch_name": None} if "workspace_path" in values else {})}
                               for card, values in self.SENT.items()])
        self.assertEqual([file.name for side in (self.here, self.box)
                          for file in (side.home / "issue-flow").glob("retired-board-*")], [])

    def legacy_move(self, state):
        self.cards(self.source, t_a="blocked")
        self.old_board(t_other="blocked")
        hook = MoveBase.hook(self, "pre-receive", "exit 1\n")
        self.refused_step("push", "source", "git push failed: ! [remote rejected] issue/5-x -> "
                          "issue/5-x (pre-receive hook declined)")
        hook.unlink()
        path = MoveBase.move_file(self)
        stored = json.loads(path.read_text())
        self.assertIs(stored["noCards"], False)
        separate = self.legacy_preview()
        carry = {**separate, "left": {"dirty": [], "detached": [], "cards": []},
                 "warnings": ["target: these open cards are only on the old board of the target: t_other. "
                              "The move retires that board"],
                 "board": {"cards": 1, "open": [self.row("t_a", "blocked")],
                           "retired": {"source": None, "target": None}, "leftOnOldBoard": ["t_other"]}}
        self.assertEqual(self.transfer("--dry-run"), carry)
        self.assertEqual(self.transfer("--continue", "--dry-run"), carry)
        self.assertEqual(self.transfer("--no-cards", "--dry-run"), separate)
        self.assertEqual(self.transfer("--continue", "--no-cards", "--dry-run"), separate)
        del stored["noCards"], stored["carriesBoard"]
        stored["state"] = state
        path.write_text(json.dumps(stored))
        return stored["run"]

    def legacy_preview(self):
        ends = ("local", "thebeast") if self.way == "to" else ("thebeast", "local")
        return {"slug": "widgets", "from": ends[0], "to": ends[1], "dryRun": True, "pushed": ["issue/5-x"],
                "board": None, "left": {"dirty": [], "detached": [], "cards": ["t_a"]},
                "replaces": [], "hold": None, "warnings": []}

    def legacy_result(self):
        return TransferBase.expected(self, commented=["t_a"],
                                     left={"dirty": [], "detached": [], "cards": ["t_a"]},
                                     target={"path": str(self.copy), "board": "if-widgets",
                                             "created": {"clone": False, "board": False}})

    def assert_separate(self):
        for side, name in ((self.source, "t_a"), (self.target, "t_other")):
            self.assertEqual(self.retired(side), [])
            self.assertEqual([card["id"] for card in self.on_board(side)], [name])

    def old_board(self, **cards):
        """The target had the project before, with these cards on its board."""
        self.had_before()
        self.cards(self.target, **cards)

    def refused_step(self, step, side, text, *extra):
        self.assertEqual(self.fails(*self.args, *extra),
                         f"projects.py: step {step} failed on the {side} machine: {text}{AGAIN}")


OLD_CARDS = "target: these open cards were only on the old board of the target: {}. That board is in {}"
STAYS = "{}: the cards stay on the source machine: the projects.py there is too old to carry them"


def would_start(*parts):
    return "Hermes would start cards of board if-widgets on the target machine. " + ". ".join(parts)


class BoardMoves(BoardBase):
    """The whole way of a board, in both directions."""

    def board_calls(self, side):
        """The calls of `hermes kanban boards` of one machine. A temporary file is `FILE`."""
        return [re.sub(r"/\S+/board\.tar\.gz", "FILE", call)[len("kanban boards "):] for call in self.calls_of(side)
                if call.startswith("kanban boards ")]

    def test_the_target_gets_each_card_and_the_source_retires_its_board(self):
        for way in self.both_ways():
            with self.subTest(way=way):
                self.source.log.write_text("")
                self.target.log.write_text("")
                copy = shutil.which("cp")
                # The registry of the source directly before its `boards rm`.
                self.wrap(self.source, "boards rm if-widgets",
                          f"{copy} '{self.source.home}/issue-flow/projects.json' '{self.tmp}/registry'")
                out = self.transfer()
                self.assertEqual(out, self.expected())
                self.assert_moved()
                (entry,) = json.loads((self.tmp / "registry").read_text())["projects"]
                self.assertEqual(entry.get("owner", "local"), "local")
                self.assertEqual(self.board_calls(self.source), [
                    "list --all --json", "export if-widgets -o FILE --json", "list --all --json",
                    "export if-widgets -o FILE --no-attachments --json", "rm if-widgets"])
                # `inspect`, then `board-in` two times, then `take`.
                self.assertEqual(self.board_calls(self.target), [
                    "list --all --json", "list --all --json", "list --all --json", "import FILE --as if-widgets --json",
                    "list --all --json", "list --all --json", f"set-default-workdir if-widgets {self.copy}"])
                for side in (self.source, self.target):
                    self.assertEqual([call for call in self.calls_of(side) if " comment " in call], [])

    def test_the_archive_goes_through_stdin_and_no_temporary_file_stays(self):
        self.begin("to")
        scratch = self.tmp / "scratch"
        scratch.mkdir()
        self.env["TMPDIR"] = str(scratch)
        self.transfer()
        self.assertEqual(list(scratch.iterdir()), [])
        steps = [json.loads(line)[-1] for line in self.ssh_log.read_text().splitlines()]
        (sent,) = [text for text in steps if "transfer-step board-in " in text]
        request = json.loads(shlex.split(sent.split(" --request ")[1])[0])
        state = json.loads((self.here.home / "issue-flow" / "transfers" / "widgets.json").read_text())
        self.assertEqual(request, {
            "from": socket.gethostname().split(".")[0].lower(), "to": "thebeast", "run": state["run"],
            "startedAt": state["startedAt"],      # contract 12.190
            "slug": "widgets", "board": "if-widgets", "client": "acme", "dest": None, "sha256": request["sha256"],
            "tasks": 6, "cards": {"review": ["t_b"], "triage": [], "assignees": ["default", "if-pm", "if-worker"]},
            "hermes": str(FIX / "hermes")})

    def test_an_error_of_the_export_names_no_temporary_file_and_no_token(self):
        for _ in self.both_ways():
            self.edit_state(self.source, exportFails=True)
            self.refused_step("board", "source", f"{FIX / 'hermes'} kanban boards failed: kanban boards export: no space "
                              "for <temporary file> token=***")
            self.edit_state(self.source, exportFails=False)
            self.assertEqual(self.transfer()["pushed"], [])
            self.assert_moved()

    def test_there_and_back(self):
        self.begin("to")
        self.transfer()
        out = self.ok("transfer", "--slug", "widgets", "--from", "thebeast", "--as", "laptop")
        # The marker of the first move is no board, so nothing was retired here.
        self.assertEqual(out["board"], self.moved_board(
            retired={"source": self.retired(self.box)[-1], "target": None}))
        self.assertEqual((out["commentedBack"], out["warnings"]), ([], [f"target: {NO_TOKEN}", UNSAVED]))
        self.assertEqual([card["id"] for card in self.on_board(self.here)], list(self.SENT))
        self.assertEqual(self.on_board(self.box), [])
        self.assertEqual([len(self.retired(side)) for side in (self.here, self.box)], [1, 1])
        self.assertEqual((self.board(self.here)["archived"], self.board(self.box)["archived"]), (False, True))

    def test_a_second_run_moves_no_board(self):
        for _ in self.both_ways():
            self.transfer()
            before, retired = self.on_board(self.target), self.retired(self.source)
            out = self.transfer()
            self.assertEqual((out["board"], out["commented"], out["left"]["cards"]), (None, [], []))
            self.assertEqual((self.on_board(self.target), self.retired(self.source)), (before, retired))
            self.assertEqual(self.retired(self.target), [])

    def test_the_cards_of_a_complete_move_are_not_written_over(self):
        """The source of a complete move with `--no-cards` still has its board. The one of the target is newer."""
        self.begin("to")
        self.cards(self.source, t_a="blocked")
        self.transfer("--no-cards")
        self.cards(self.target, t_new="blocked")
        out = self.transfer()
        self.assertEqual((out["board"], out["left"]["cards"], out["warnings"]), (None, ["t_a"], [f"target: {NO_TOKEN}", LEFT_HERE]))
        self.assertEqual([card["id"] for card in self.on_board(self.target)], ["t_new"])

    def test_a_worker_card_that_waits_lands_in_triage(self):
        for _ in self.both_ways():
            for side in (self.source, self.target):
                self.decompose(side, False)
            self.cards(self.source, t_a={"status": "scheduled", "scheduled_until": None, "workspace_kind": "worktree"},
                       t_b={"status": "todo", "workspace_kind": "dir", "parents": ["t_a"]}, t_c="triage")
            rows = [self.row("t_a", "scheduled", "triage"), self.row("t_b", "todo", "triage"), self.row("t_c", "triage")]
            self.assertEqual(self.transfer("--dry-run")["board"]["open"], rows)
            self.assertEqual(self.transfer()["board"]["open"], rows)

    def test_a_kept_card_that_only_the_old_board_has_is_named(self):
        for _ in self.both_ways():
            self.old_board(t_a="blocked", t_old="blocked", t_past="done")
            before = self.photo()
            look = self.transfer("--dry-run")
            self.assertEqual(look["board"], self.dry_board(leftOnOldBoard=["t_old"]))
            self.assertEqual(look["warnings"], ["target: these open cards are only on the old board of the target: t_old. "
                                                "The move retires that board"])
            self.assertEqual(self.photo(), before)
            out = self.transfer()
            (folder,) = self.retired(self.target)
            self.assertEqual(out["board"], self.moved_board(
                leftOnOldBoard=["t_old"], retired={"source": self.retired(self.source)[0], "target": folder}))
            self.assertEqual(out["warnings"][0], OLD_CARDS.format("t_old", folder))
            self.assertEqual(self.retired_cards(folder), ["t_a", "t_old", "t_past"])
            self.assert_moved()

    def dry_board(self, **changes):
        return {"cards": 6, "open": self.rows(), "retired": {"source": None, "target": None}, "leftOnOldBoard": [], **changes}

    def test_the_dry_run_has_the_whole_key_and_writes_nothing(self):
        for way in self.both_ways():
            before = self.photo()
            ends = ("local", "thebeast") if way == "to" else ("thebeast", "local")
            self.assertEqual(self.transfer("--dry-run"), {
                "slug": "widgets", "from": ends[0], "to": ends[1], "dryRun": True, "pushed": ["issue/5-x"],
                "board": self.dry_board(), "left": {"dirty": [], "detached": [], "cards": []}, "replaces": [],
                "hold": None, "warnings": []})
            self.assertEqual(self.photo(), before)
            self.assertEqual([call for side in (self.source, self.target) for call in self.calls_of(side)
                              if " export " in call or " import " in call], [])


class BoardRefusals(BoardBase):
    """What stops a move with a board, before anything is written (contract 12.188)."""

    REVIEWS = "review: {} (set kanban.review_dispatch to false there)"
    TRIAGES = "triage: {} (set kanban.auto_decompose to false there)"

    def refused_on_the_target(self, text, review, decompose, **cards):
        for _ in self.both_ways():
            self.decompose(self.source, False)
            self.cards(self.source, **cards)
            for value in (None, True, "false"):
                self.dispatch_reviews(self.target, value if review else False)
                self.decompose(self.target, value if decompose else False)
                self.refuses(would_start(*text))
                self.refuses(would_start(*text), "--dry-run")
            self.dispatch_reviews(self.target, False)
            self.decompose(self.target, False)
            self.assertEqual(self.transfer()["board"]["cards"], len(cards))

    def test_a_card_in_review_that_the_target_would_start(self):
        self.refused_on_the_target([self.REVIEWS.format("t_a, t_c")], True, False, t_a="review", t_b="triage", t_c="review")

    def test_a_card_that_lands_in_triage_and_that_the_target_would_start(self):
        self.refused_on_the_target(
            [self.TRIAGES.format("t_b, t_c")], False, True, t_a="review", t_b="triage",
            t_c={"status": "scheduled", "scheduled_until": None, "workspace_kind": "worktree"})

    def test_both_in_one_text(self):
        self.refused_on_the_target([self.REVIEWS.format("t_a"), self.TRIAGES.format("t_b")], True, True,
                                   t_a="review", t_b="triage")

    def test_a_setting_of_the_target_is_not_read_without_a_card_that_needs_it(self):
        self.begin("to")
        self.cards(self.source, t_a="blocked")
        self.dispatch_reviews(self.target, None)
        self.assertEqual(self.transfer()["board"]["cards"], 1)
        self.assertNotIn("config get --json kanban.", "\n".join(self.calls_of(self.target)))

    def test_a_card_in_todo_needs_a_parent_that_is_open(self):
        for _ in self.both_ways():
            self.cards(self.source, t_open="blocked", t_done="done", t_old="archived",
                       t_a={"status": "todo", "parents": ["t_done", "t_old"]}, t_b={"status": "todo", "parents": ["t_done", "t_open"]},
                       t_c="todo")
            self.refuses(startable(TODO.format("t_a, t_c")))
            self.refuses(startable(TODO.format("t_a, t_c")), "--dry-run")
            # Without the board, no parent holds the card.
            self.refuses(startable(TODO.format("t_a, t_b, t_c")), "--no-cards")

    def test_a_card_that_only_the_count_of_its_failed_runs_holds(self):
        """The export sets that count to 0, so Hermes would start the card on the target."""
        gave_up, sticky = {"kind": "gave_up", "payload": {"failures": 2}}, {"kind": "gave_up", "payload": {"sticky": True}}
        blocked, unblocked = ({"kind": kind, "payload": None} for kind in ("blocked", "unblocked"))
        for _ in self.both_ways():
            self.cards(self.source, t_hand={"status": "blocked", "kinds": [unblocked, blocked]},
                       t_sticky={"status": "blocked", "kinds": [unblocked, sticky]},
                       t_a={"status": "blocked", "kinds": [blocked, unblocked, gave_up]},
                       t_b={"status": "blocked", "kinds": [sticky, unblocked]}, t_c={"status": "blocked", "kinds": []},
                       t_d="todo")
            text = startable(TODO.format("t_d"), "blocked after failed runs: t_a, t_b, t_c (hold each one with 'hermes "
                             "kanban --board if-widgets schedule <card>', because the move resets the count of its failed "
                             "runs)")
            self.refuses(text)
            self.refuses(text, "--dry-run")
            # A card that stays on the source keeps its count.
            self.refuses(startable(TODO.format("t_d")), "--no-cards")

    def test_a_source_whose_board_is_archived_by_hand(self):
        for _ in self.both_ways():
            self.old_board(t_old="blocked")
            self.on(self.source, "set", "--slug", "widgets", "--owner", "local")
            subprocess.run([str(FIX / "hermes"), "-p", "default", "kanban", "boards", "rm", "if-widgets"], check=True,
                           capture_output=True, env=dict(self.env, HERMES_HOME=str(self.source.home),
                                                         FAKE_HERMES_STATE=str(self.source.state)))
            text = ("the board 'if-widgets' on the source machine is archived, and the target machine does not have its "
                    "cards; restore it on the source machine first")
            self.refuses(text)
            self.refuses(text, "--dry-run")


class BoardIn(BoardBase):
    """The errors of the step that writes on the target. Each one leaves every board where it is."""

    def sent(self, **changes):
        """(the request, the archive) for the step `board-in`, as the caller makes them."""
        self.begin("to")
        out = self.on(self.source, "transfer-step", "board-out", "--request", json.dumps({"slug": "widgets"}))
        self.assertEqual((out["counts"]["tasks"], [row["id"] for row in out["open"]]), (6, ["t_a", "t_b", "t_c", "t_d"]))
        return {"slug": "widgets", "board": "if-widgets", "client": "acme", "dest": None, "sha256": out["sha256"], "tasks": 6,
                "cards": {"review": ["t_b"], "triage": [], "assignees": []}, **changes}, out["archive"]

    def board_in(self, request, archive):
        """The error of the step on the target."""
        r = subprocess.run([sys.executable, str(SCRIPT), "--hermes-home", str(self.target.home), "transfer-step",
                            "board-in", "--request", json.dumps(request)], input=archive, capture_output=True, text=True,
                           cwd=str(self.tmp),
                           env=dict(self.env, FAKE_HERMES_STATE=str(self.target.state), FAKE_HERMES_LOG=str(self.target.log)))
        self.assertEqual((r.returncode, r.stdout), (1, ""))
        return r.stderr

    def changes_nothing(self, request, archive, text):
        before = self.photo()
        self.assertEqual(self.board_in(request, archive), f"projects.py: {text}\n")
        self.assertEqual(self.photo(), before)

    def deletes(self):
        return [call for call in self.calls_of(self.target) if "--delete" in call]

    def test_a_board_of_another_folder(self):
        request, archive = self.sent()
        self.old_board(t_old="blocked")
        state = json.loads(self.target.state.read_text())
        state["boards"]["if-widgets"]["default_workdir"] = "/srv/other"
        self.target.state.write_text(json.dumps(state))
        self.changes_nothing(request, archive, "the board 'if-widgets' on the target belongs to another folder: /srv/other")
        # The move says it in its step `board`. The dry run does not show the cards of that board.
        self.assertEqual(self.transfer("--dry-run")["board"]["leftOnOldBoard"], [])
        self.refused_step("board", "target", "the board 'if-widgets' on the target belongs to another folder: /srv/other")
        self.assertEqual((self.retired(self.target), self.entry(self.source).get("owner", "local")), ([], "local"))

    def test_a_wrong_sha_256(self):
        request, archive = self.sent()
        self.old_board(t_old="blocked")
        text = "the archive of board 'if-widgets' did not arrive whole: it has another SHA-256"
        self.changes_nothing({**request, "sha256": "0" * 64}, archive, text)
        self.changes_nothing(request, archive[:-8], text)
        self.changes_nothing(request, "no base64!", text)

    def test_an_archive_that_cannot_be_read(self):
        request, _ = self.sent()
        self.old_board(t_old="blocked")
        for data in (b"", b"no archive"):
            self.changes_nothing({**request, "sha256": hashlib.sha256(data).hexdigest()}, base64.b64encode(data).decode(),
                                 "the archive of board 'if-widgets' cannot be read")

    def test_a_setting_that_changed_after_inspect(self):
        request, archive = self.sent()
        self.dispatch_reviews(self.target, None)
        self.changes_nothing(request, archive, would_start("review: t_b (set kanban.review_dispatch to false there)"))

    def test_a_card_that_runs_on_the_old_board_of_the_target(self):
        request, archive = self.sent()
        self.old_board(t_old="blocked", t_a="running", t_b="running")
        self.changes_nothing(request, archive, "cards of the old board if-widgets run on the target: t_a, t_b; wait for them")

    def test_a_marker_that_still_holds_a_database(self):
        request, archive = self.sent()
        self.old_board(t_old="blocked")
        self.edit_state(self.target, keepsDatabase=True)
        place = self.target.home / "kanban" / "boards" / "if-widgets"
        text = (f"projects.py: the folder {place} on the target holds more than the marker of an archived board; nothing "
                "was deleted, so look at it and move it away\n")
        self.assertEqual(self.board_in(request, archive), text)
        (folder,) = self.retired(self.target)
        for _ in range(2):      # the next run finds a board that is archived, and stops in the same way
            self.assertEqual(self.deletes(), [])
            self.assertEqual(self.retired_cards(folder), ["t_old"])
            self.assertEqual(sorted(path.name for path in place.iterdir()), ["board.json", "kanban.db"])
            self.assertEqual(self.board_in(request, archive), text)
        # After the operator moved the folder away, the move goes on and still names the card.
        place.rename(self.tmp / "moved-away")
        state = json.loads(self.target.state.read_text())
        del state["boards"]["if-widgets"]
        self.target.state.write_text(json.dumps({**state, "keepsDatabase": False}))
        self.assertEqual(self.transfer()["warnings"][0], OLD_CARDS.format("t_old", folder))

    def test_a_board_whose_folder_is_in_another_place(self):
        request, archive = self.sent()
        self.old_board(t_old="blocked")
        place = self.target.home / "kanban" / "boards" / "if-widgets"
        place.rename(self.tmp / "elsewhere")
        self.changes_nothing(request, archive, f"the folder of board 'if-widgets' on the target is not {place}")

    def test_an_import_under_another_name(self):
        request, archive = self.sent()
        self.edit_state(self.target, importAs="if-widgets-2")
        text = "projects.py: Hermes imported board 'if-widgets' as 'if-widgets-2' with 6 of 6 cards; "
        self.assertEqual(self.board_in(request, archive), text + "the target had no old board\n")
        self.assertEqual(self.deletes(), [])

        self.setUp()
        request, archive = self.sent()
        self.old_board(t_old="blocked")
        self.edit_state(self.target, importAs="if-widgets-2")
        error = self.board_in(request, archive)
        (folder,) = self.retired(self.target)
        self.assertEqual(error, f"{text}the old board of the target is in {folder}\n")
        # Only the marker was deleted.
        self.assertEqual((self.deletes(), self.retired_cards(folder)), (["kanban boards rm --delete if-widgets"], ["t_old"]))

    def test_an_import_with_another_number_of_cards(self):
        request, archive = self.sent()
        self.assertEqual(self.board_in({**request, "tasks": 7}, archive),
                         "projects.py: Hermes imported board 'if-widgets' as 'if-widgets' with 6 of 7 cards; "
                         "the target had no old board\n")

    def test_empty_lock_files_of_hermes_beside_the_marker(self):
        """The dispatcher of the target can look at the board while its folder moves."""
        request, archive = self.sent()
        self.old_board(t_old="blocked")
        place = self.target.home / "kanban" / "boards" / "if-widgets"
        self.wrap(self.target, "boards rm --delete", "exit 9")
        self.assertIn("step board failed", self.fails(*self.args))
        self.unwrap()
        for name in ("kanban.db.init.lock", "kanban.db.dispatch.lock"):
            (place / name).write_text("")
        self.transfer()
        self.assert_moved()


class BoardGoesOn(BoardBase):
    """A board that changes during the move, and a move that stops between two calls."""

    def killed(self, side, words, action=""):
        """Run the move. It is killed at the call of `hermes` with `words`, after `action`."""
        self.wrap(side, words, f"{action}kill -9 $PPID; exit 1")
        self.assertEqual(self.cli(*self.args).returncode, -9)
        self.unwrap()

    def test_a_comment_during_the_move_stops_it_and_the_next_run_carries_it(self):
        for _ in self.both_ways():
            self.wrap(self.source, "--no-attachments",
                      f"'{FIX / 'hermes'}' -p default kanban --board if-widgets comment t_a late > /dev/null")
            self.assertEqual(self.fails(*self.args), "projects.py: step release failed on the source machine: the board "
                             "changed while it moved; run the same command again to continue\n")
            self.assertEqual((self.entry(self.source).get("owner", "local"), self.retired(self.source)), ("local", []))
            self.assertNotIn("discordIgnored", self.entry(self.source))
            self.unwrap()
            out = self.transfer()
            self.assertEqual(self.ok("transfer-status", "--slug", "widgets")["state"], "done")
            self.assertEqual((self.comments(self.target)["t_a"], out["board"]["leftOnOldBoard"]), (["first comment", "late"], []))
            # The copy of the first run is the old board of the target now.
            self.assertEqual(out["board"]["retired"], {"source": self.retired(self.source)[0],
                                                       "target": self.retired(self.target)[0]})

    def test_a_kill_after_the_old_board_was_retired(self):
        """`board-in` of a move from box runs in the process of the move. The old card is named in the end."""
        run = f"'{FIX / 'hermes'}' \"$@\" > /dev/null; "
        for name, words, action in (("before the folder is noted", "boards rm if-widgets", run),
                                    ("before the marker goes", "boards rm --delete", ""),
                                    ("before the import", "boards import", ""), ("after the import", "boards import", run)):
            with self.subTest(name=name):
                self.setUp()
                self.begin("from")
                self.old_board(t_old="blocked")
                self.killed(self.target, words, action)
                status = self.ok("transfer-status", "--slug", "widgets")
                self.assertEqual((status["state"], status["step"], status["side"]), ("stopped", "board", "target"))
                folder = self.retired(self.target)[0]
                self.assertEqual(self.retired_cards(folder), ["t_old"])
                out = self.transfer()
                self.assertEqual(out["board"], self.moved_board(
                    leftOnOldBoard=["t_old"], retired={"source": self.retired(self.source)[0], "target": folder}))
                self.assertEqual(out["warnings"][0], OLD_CARDS.format("t_old", folder))
                self.assertEqual(self.ok("transfer-status", "--slug", "widgets")["state"], "done")
                self.assert_moved()

    def test_a_kill_after_the_source_retired_its_board(self):
        for old in (False, True):
            with self.subTest(old=old):
                self.setUp()
                self.begin("to")
                if old:
                    self.old_board(t_old="blocked")
                self.killed(self.source, "boards rm if-widgets", f"'{FIX / 'hermes'}' \"$@\" > /dev/null; ")
                self.assertEqual((self.entry(self.source).get("owner", "local"), len(self.retired(self.source))), ("local", 1))
                look = self.transfer("--dry-run")
                self.assertEqual(look["left"]["cards"], [])
                out = self.transfer()
                target = self.retired(self.target)[0] if old else None
                board = self.moved_board(leftOnOldBoard=["t_old"] if old else [],
                                         retired={"source": self.retired(self.source)[0], "target": target})
                self.assertEqual(look["board"], {**board, "retired": {"source": None, "target": None}})
                self.assertEqual((out["board"], out["commented"]), (board, []))
                self.assertEqual(out["warnings"], [*([OLD_CARDS.format("t_old", target)] if old else []),
                                                   f"target: {NO_TOKEN}", LEFT_HERE])
                self.assertEqual(self.ok("transfer-status", "--slug", "widgets")["state"], "done")
                self.assert_moved()

    def test_a_kill_in_the_boards_rm_of_the_source_leaves_no_marker(self):
        self.begin("to")
        self.killed(self.source, "boards rm if-widgets", f"'{FIX / 'hermes'}' \"$@\" > /dev/null; ")
        place = self.source.home / "kanban" / "boards" / "if-widgets"
        place.rename(self.tmp / "the-marker")
        state = json.loads(self.source.state.read_text())
        del state["boards"]["if-widgets"]
        self.source.state.write_text(json.dumps(state))
        out = self.transfer()
        self.assertEqual((out["board"], out["warnings"]), (self.moved_board(), [f"target: {NO_TOKEN}", LEFT_HERE]))
        self.assertEqual([card["id"] for card in self.on_board(self.target)], list(self.SENT))
        self.assertEqual(self.entry(self.source)["owner"], self.name)

    def test_an_import_that_was_stopped_leaves_a_folder_without_a_board(self):
        self.begin("from")
        place = self.target.home / "kanban" / "boards" / "if-widgets"
        place.mkdir(parents=True)
        (place / "attachments").mkdir()
        out = self.transfer()
        self.assertEqual(out["board"]["retired"]["target"], self.retired(self.target)[0])
        self.assert_moved()


class CardsStay(BoardBase):
    """A side of an older version, and `--no-cards`: the move ends as before contract 12.188."""

    SENT = {"t_a": {"status": "blocked"}, "t_b": {"status": "blocked"}, "t_c": {"status": "review"},
            "t_d": {"status": "done"}, "t_e": {"status": "archived"}}

    def older_box(self):
        """Make the script of the other machine one that knows nothing of a board that moves."""
        script = self.box.home / "issue-flow" / "projects.py"
        text = script.read_text()
        for old, new in (('entry["board"], request.get("cards") is True', 'entry["board"], False'),
                         ('"carriesBoard": True, **({"boardRetired"', '**({"boardRetired"'),
                         ('{"carriesBoard": True}, request.get("cards")', "{}, None"),
                         ('"board-out": step_board_out, "board-in": step_board_in,', "")):
            self.assertEqual(text.count(old), 1, old)
            text = text.replace(old, new)
        script.write_text(text)

    def assert_stayed(self, out, *warnings):
        expected = TransferBase.expected(self)
        expected["warnings"] = [*warnings, *expected["warnings"]]
        self.assertEqual(out, expected)
        with mock.patch.object(self, "assert_cards", lambda: TransferBase.assert_cards(self)):
            self.assert_moved()
        self.assertEqual(self.on_board(self.target), [])

    def test_an_older_source_or_target(self):
        for way in self.both_ways():
            self.older_box()
            warning = STAYS.format("target" if way == "to" else "source")
            look = self.transfer("--dry-run")
            self.assertEqual((look["board"], look["left"]["cards"], look["warnings"]), (None, OPEN, [warning]))
            self.assert_stayed(self.transfer(), warning)

    def test_an_older_target_and_a_card_in_todo(self):
        """The source lets the card pass for a board that moves. Here it stays, so it is refused."""
        self.begin("to")
        self.older_box()
        self.cards(self.source, t_a="blocked", t_b={"status": "todo", "parents": ["t_a"]})
        self.refuses(startable(TODO.format("t_b")))
        self.refuses(startable(TODO.format("t_b")), "--dry-run")

    def test_no_cards(self):
        for _ in self.both_ways():
            look = self.transfer("--no-cards", "--dry-run")
            self.assertEqual((look["board"], look["left"]["cards"], look["warnings"]), (None, OPEN, []))
            self.assert_stayed(self.transfer("--no-cards"))

    def test_continue_keeps_both_legacy_boards(self):
        for way in self.both_ways():
            with self.subTest(way=way):
                self.legacy_move("failed" if way == "to" else "running")
                self.assertEqual(self.transfer("--continue", "--dry-run"), self.legacy_preview())
                self.assertEqual(self.transfer("--continue"), self.legacy_result())
                self.assert_separate()

    def test_continue_takes_the_stored_option(self):
        for _ in self.both_ways():
            self.edit_state(self.target, fail=["boards create"])
            self.fails(*self.args, "--no-cards")
            self.edit_state(self.target, fail=[])
            self.assertIs(self.transfer("--continue", "--dry-run")["board"], None)
            out = self.transfer("--continue")
            self.assertEqual((out["board"], out["commented"]), (None, OPEN))
            self.assertIs(self.ok("transfer-status", "--slug", "widgets")["noCards"], True)

    def test_without_continue_the_cards_move(self):
        self.begin("to")
        self.edit_state(self.target, fail=["boards create"])
        self.fails(*self.args, "--no-cards")
        self.edit_state(self.target, fail=[])
        self.assertEqual(self.transfer()["board"]["cards"], 5)
        self.assertIs(self.ok("transfer-status", "--slug", "widgets")["noCards"], False)


class BoardMoveState(BoardBase, MoveBase):
    """The state file names the step `board` with the side of the half that runs (contract 12.188)."""

    STEPS = [("inspect", "inspect", "source"), ("inspect", "inspect", "target"), ("push", "push", "source"),
             ("board-out", "board", "source"), ("board-in", "board", "target"), ("take", "take", "target"),
             ("release", "release", "source"), ("back", "release", "source"), ("note", "release", "source"),
             ("note", "release", "source")]

    def steps(self, count):
        return [(step, self.state_of(shown, side)) for step, shown, side in self.STEPS[:count]]

    def test_the_file_before_each_step_and_after_a_success(self):
        for _ in self.both_ways():
            seen, code, out, err = self.watched()
            self.assertEqual((code, err), (0, ""))
            self.assertEqual(seen, self.steps(10))
            self.assertEqual(json.loads(out), self.expected())
            self.assertEqual(self.moving(), self.state_of("release", "source", "done", result=self.expected()))
            self.assert_moved()

    def test_a_failure_in_each_half_and_the_next_run(self):
        for side, words, count in (("source", "boards export", 4), ("target", "boards import", 5)):
            for _ in self.both_ways():
                with self.subTest(way=self.way, side=side):
                    machine = getattr(self, side)
                    self.edit_state(machine, fail=[words])
                    seen, code, out, err = self.watched()
                    text = (f"step board failed on the {side} machine: {FIX / 'hermes'} kanban boards failed: boom; "
                            "run the same command again to continue")
                    self.assertEqual((seen, code, out, err), (self.steps(count), 1, "", f"projects.py: {text}\n"))
                    self.assertEqual(self.moving(), self.state_of("board", side, "failed", text))
                    self.edit_state(machine, fail=[])
                    self.assertEqual(self.transfer(), self.expected(pushed=[]))
                    self.assert_moved()
            self.setUp()


HOST = socket.gethostname().split(".")[0].lower()
COPY = "copy the files that git does not hold, such as .env"
RESTART = "restart the gateway: hermes -p default gateway restart"
NOT_FINISHED = "{}: the record of the move was not finished there: {}"
TIME = r"^\d{4}-\d\d-\d\dT\d\d:\d\d:\d\dZ$"


def todo(machine, what, who="operator"):
    return {"machine": machine, "who": who, "what": what}


def old_cards_left(machine, count):
    return todo(machine, f"look at the old board: {count} cards are not on the new one", "agent")


class Records(TransferBase):
    """The records of a move on both machines (contract 12.190). The base has `--no-cards`."""

    key = MoveBase.key

    def record_file(self, side, kind):
        return side.home / "issue-flow" / "transfers" / f"widgets.{kind}.json"

    def record(self, side, kind):
        """The whole record. Its times, its run and its key are checked here, and then replaced."""
        data = json.loads(self.record_file(side, kind).read_text())
        for name in ("startedAt", "at"):
            self.assertRegex(data[name], TIME)
            data[name] = "T"
        for name, text in data["steps"].items():
            self.assertRegex(text, TIME)
            data["steps"][name] = "T"
        self.assertRegex(data["run"], r"^[0-9a-f]{16}$")
        data["run"] = "R"
        self.assertEqual(data["key"], self.key())
        data["key"] = "K"
        return data

    def ends(self):
        """(the name of the source, the name of the target) of the move."""
        return (HOST, "thebeast") if self.way == "to" else ("thebeast", "laptop")

    def done(self, warnings, items=None, steps=("take", "release", "back"), state="done", **more):
        source, target = self.ends()
        return {"version": 1, "slug": "widgets", "run": "R", "from": source, "to": target, "startedAt": "T", "at": "T",
                "state": state, "steps": {step: "T" for step in steps}, "warnings": warnings,
                "todo": [todo(source, COPY)] if items is None else items, "key": "K", **more}

    def source_warnings(self):
        return [] if self.way == "to" else [UNSAVED.removeprefix("source: ")]

    def status_of(self, side):
        return self.on(side, "transfer-status", "--slug", "widgets")

    def stored(self, side, kind):
        return json.loads(self.record_file(side, kind).read_text())

    def show(self, side):
        return self.on(side, "show", "--slug", "widgets")["project"]

    def fail_over_ssh(self, step, reason):
        """The other machine does not answer the step `step`."""
        script = self.tmp / "failing-ssh"
        script.write_text(f'#!/bin/sh\ncase "$*" in *"transfer-step {step} "*) echo "{reason}" >&2; exit 255;; esac\n'
                          f'exec "{FIX / "ssh"}" "$@"\n')
        script.chmod(0o755)
        self.env["ISSUE_FLOW_SSH_BIN"] = str(script)

    def test_the_whole_records_and_the_whole_status_of_both_machines(self):
        for way in self.both_ways():
            with self.subTest(way=way):
                out = self.transfer()
                self.assertEqual(out, self.expected())
                self.assertEqual(self.record(self.source, "given"), self.done(self.source_warnings()))
                self.assertEqual(self.record(self.target, "received"), self.done([NO_TOKEN]))
                self.assertFalse(self.record_file(self.source, "received").exists())
                self.assertFalse(self.record_file(self.target, "given").exists())
                # The machine that called has the state of the move, and the other one has none.
                state = json.loads((self.here.home / "issue-flow" / "transfers" / "widgets.json").read_text())
                given, received = self.stored(self.source, "given"), self.stored(self.target, "received")
                self.assertEqual((given["run"], received["run"]), (state["run"], state["run"]))
                mine = given if way == "to" else received
                theirs = received if way == "to" else given
                self.assertEqual(self.status_of(self.here), {**state, "last": mine})
                self.assertEqual(self.status_of(self.box), {"slug": "widgets", "state": "none", "last": theirs})

    def test_a_refused_post_is_only_in_the_record_of_the_target(self):
        self.begin("to")
        discord = FakeDiscord([{"id": GUILD, "name": "Acme HQ"}], {GUILD: []})
        self.addCleanup(discord.stop)
        discord.script[("POST", f"/channels/{CHANNEL}/messages")] = [
            (403, {"message": "Missing Access", "code": 50001}, {})] * 3
        (self.box.home / ".env").write_text(f"DISCORD_BOT_TOKEN={TOKEN}\n")
        self.env.pop("DISCORD_BOT_TOKEN", None)
        self.env["ISSUE_FLOW_DISCORD_API"] = discord.url
        out = self.transfer()
        refused = [text.removeprefix("target: ") for text in out["warnings"] if text.startswith("target: ")]
        self.assertIn("the message of widgets was not posted: 403", refused)
        self.assertEqual(self.record(self.target, "received"), self.done(refused))
        self.assertEqual(self.record(self.source, "given"), self.done([]))

    def test_a_record_has_no_hold_and_the_output_of_the_move_has_it(self):
        """The registry of each machine has the hold already (contract 12.189)."""
        for _ in self.both_ways():
            self.on(self.source, "set", "--slug", "widgets", "--hold", "the audit runs", "--hold-by", "Ada")
            out = self.transfer()
            self.assertEqual((out["hold"]["reason"], out["hold"]["by"]), ("the audit runs", "Ada"))
            self.assertEqual(self.record(self.source, "given"), self.done(self.source_warnings()))
            self.assertEqual(self.record(self.target, "received"), self.done([NO_TOKEN]))

    def name_the_host(self, **changes):
        """Give the saved machine other values, such as a host name in place of the IP address."""
        file = self.home / "gateway-connections.json"
        data = json.loads(file.read_text())
        data["connections"][0].update(changes)
        file.write_text(json.dumps(data))

    def target_says(self, said):
        """Move to a target that has the project already and cannot list its cards. Returns the record of the target."""
        self.had_before()
        self.wrap(self.target, "--board if-widgets list", f"echo '{said}' >&2; exit 1")
        start = f"the cards of board if-widgets {NO_BACK}{self.tmp / 'wrapped-hermes'} kanban --board failed: "
        out = self.transfer()
        self.assertIn(f"target: {start}{said}", out["warnings"])       # the output of the move keeps the text
        self.assertEqual(self.record(self.source, "given"), self.done(self.source_warnings()))
        received = self.record(self.target, "received")
        self.assertEqual(received, self.done([NO_TOKEN, start + received["warnings"][-1].removeprefix(start)]))
        return received["warnings"][-1].removeprefix(start)

    def test_a_record_hides_a_credential_in_capitals(self):
        for way in self.both_ways():
            with self.subTest(way=way):
                text = "refused token=ABC123XYZ987 and password: SECRET of DISCORD_BOT_TOKEN"
                self.assertEqual(self.target_says(text), "refused token=*** and password: *** of DISCORD_BOT_TOKEN")

    def test_a_record_hides_only_a_whole_host_name(self):
        for way in self.both_ways():
            with self.subTest(way=way):
                self.name_the_host(host="box")
                text = "sandbox, box-2 and box.example.net; not will@box, Box:22 or ssh://box/x. Look at box."
                self.assertEqual(
                    self.target_says(text),
                    "sandbox, box-2 and box.example.net; not <address>, <address>:22 or ssh://<address>/x. "
                    "Look at <address>.")

    def test_a_warning_of_the_caller_is_in_the_record_without_its_reason(self):
        """The error of SSH can name a file of the machine that called."""
        self.begin("to")
        reason = f"Control socket {self.here.home}/cm.sock: File name too long"
        self.fail_over_ssh("back", reason)
        said = f"the cards of board if-widgets {NO_BACK}".removesuffix(": ")
        expected = self.expected()
        expected["warnings"].insert(-1, f"target: {said}: machine 'thebeast' gave no answer: {reason}")
        self.assertEqual(expected["warnings"][-1], LEFT_HERE)
        self.assertEqual(self.transfer(), expected)
        self.assertEqual(self.record(self.here, "given"), self.done([], steps=("take", "release")))
        self.assertEqual(self.record(self.box, "received"), self.done([NO_TOKEN, said], steps=("take", "release")))

    def test_a_record_hides_the_name_of_a_machine_that_is_an_ip_address(self):
        """A saved machine without an id has its host as the id."""
        self.begin("from")
        self.name_the_host(id="")
        self.args[self.args.index("thebeast")] = "10.0.0.2"
        self.transfer()
        hidden = {"from": "<address>", "todo": [todo("<address>", COPY)]}
        self.assertEqual(self.record(self.source, "given"), {**self.done(self.source_warnings()), **hidden})
        self.assertEqual(self.record(self.target, "received"), {**self.done([NO_TOKEN]), **hidden})
        self.assertEqual(self.show(self.target)["movedFrom"]["machine"], "<address>")

    def test_todo_restarts_the_gateway_of_the_target(self):
        for _ in self.both_ways():
            self.edit_state(self.target, useRoutes=REFUSED)
            self.transfer()
            source, target = self.ends()
            items = [todo(target, RESTART), todo(source, COPY)]
            self.assertEqual(self.stored(self.source, "given")["todo"], items)
            self.assertEqual(self.stored(self.target, "received")["todo"], items)

    def test_todo_restarts_the_gateway_of_the_source(self):
        for _ in self.both_ways():
            self.edit_state(self.source, useRoutes=REFUSED)
            self.transfer()
            source, _target = self.ends()
            items = [todo(source, RESTART), todo(source, COPY)]
            self.assertEqual(self.stored(self.source, "given")["todo"], items)
            self.assertEqual(self.stored(self.target, "received")["todo"], items)

    def test_todo_has_always_the_files_that_git_does_not_hold(self):
        for _ in self.both_ways():
            self.transfer()
            items = [todo(self.ends()[0], COPY)]
            self.assertEqual(self.stored(self.source, "given")["todo"], items)
            self.assertEqual(self.stored(self.target, "received")["todo"], items)

    def test_a_move_that_is_killed_after_take_stays_running_until_the_next_run(self):
        self.begin("to")
        self.wrap(self.source, "comment t_a", "kill -9 $PPID; exit 1")
        self.assertEqual(self.cli(*self.args).returncode, -9)
        self.unwrap()
        self.assertEqual(self.record(self.target, "received"),
                         self.done([NO_TOKEN], [], ("take",), "running"))
        self.assertFalse(self.record_file(self.source, "given").exists())
        first = self.stored(self.target, "received")["run"]
        self.transfer()
        self.assertEqual(self.record(self.source, "given"), self.done([]))
        self.assertEqual(self.record(self.target, "received"), self.done([NO_TOKEN]))
        self.assertNotEqual(self.stored(self.target, "received")["run"], first)

    wrap = SourceSilentFirst.wrap

    def unwrap(self):
        self.env["ISSUE_FLOW_HERMES_BIN"] = str(FIX / "hermes")

    def test_a_side_that_does_not_answer_the_step_note_is_a_warning(self):
        for way in self.both_ways():
            with self.subTest(way=way):
                self.fail_over_ssh("note", "connection lost")
                side = "target" if way == "to" else "source"
                out = self.transfer()      # `ok` asserts the exit code 0
                self.assertEqual([text for text in out["warnings"] if text != LEFT_HERE][-1],
                                 NOT_FINISHED.format(side, "machine 'thebeast' gave no answer: connection lost"))
                self.assertEqual(out["warnings"][-1] == LEFT_HERE, way == "to")
                if way == "to":
                    # The request of `back` told the target the end time of `release`.
                    self.assertEqual(self.record(self.box, "received"),
                                     self.done([NO_TOKEN], [], state="running"))
                    self.assertEqual(self.record(self.here, "given"), self.done([]))
                else:
                    self.assertEqual(self.record(self.box, "given"),
                                     self.done(self.source_warnings(), [], ("take", "release"), "running"))
                    self.assertEqual(self.record(self.here, "received"), self.done([NO_TOKEN]))

    def test_a_side_of_an_older_version_gets_no_step_note_and_no_warning(self):
        for way in self.both_ways():
            with self.subTest(way=way):
                script = self.box.home / "issue-flow" / "projects.py"
                text = script.read_text()
                self.assertIn('"keepsRecord": True', text)
                text = text.replace('"keepsRecord": True', '"olderSide": True')
                self.assertEqual(text.count('"note": step_note'), 1)
                script.write_text(text.replace('"note": step_note', ""))
                self.assertEqual(self.transfer(), self.expected())
                self.assertNotIn("transfer-step note ", self.ssh_log.read_text())
                if way == "to":
                    self.assertEqual(self.stored(self.here, "given")["state"], "done")
                else:
                    self.assertEqual(self.stored(self.here, "received")["state"], "done")

    def test_a_record_that_cannot_be_written_is_a_warning_and_the_move_ends(self):
        self.begin("to")
        self.record_file(self.box, "received").mkdir(parents=True)
        out = self.transfer()
        self.assertEqual([text for text in out["warnings"] if "record" in text], [
            "target: the record of the move cannot be written: Is a directory",        # of `take`
            "target: the record of the move cannot be written: Is a directory",        # of `back`
            NOT_FINISHED.format("target", "the record of the move cannot be written: Is a directory")])
        self.assertEqual(self.record(self.here, "given")["state"], "done")

    def test_after_a_move_there_and_back_last_is_the_newer_record(self):
        self.begin("to")
        self.transfer()
        self.ok("transfer", "--slug", "widgets", "--from", "thebeast", "--as", "laptop", "--no-cards")
        for side, newer, older in ((self.here, "received", "given"), (self.box, "given", "received")):
            with self.subTest(newer=newer):
                last = self.status_of(side)["last"]
                self.assertEqual(last, self.stored(side, newer))
                self.assertNotEqual(last["run"], self.stored(side, older)["run"])

    def test_show_names_the_machine_that_a_move_came_from(self):
        for _ in self.both_ways():
            self.assertNotIn("movedFrom", self.show(self.source))       # a person added the project
            self.transfer()
            received = self.stored(self.target, "received")
            self.assertEqual(self.show(self.target)["movedFrom"], {"machine": self.ends()[0], "at": received["at"]})
            self.assertNotIn("movedFrom", self.show(self.source))

    def test_remove_deletes_both_records(self):
        self.begin("to")
        self.transfer()
        self.ok("transfer", "--slug", "widgets", "--from", "thebeast", "--as", "laptop", "--no-cards")
        self.on(self.here, "remove", "--slug", "widgets")
        self.assertEqual([self.record_file(self.here, kind).exists() for kind in ("given", "received")], [False, False])
        self.assertEqual(self.status_of(self.here)["last"], None)
        self.on(self.here, "add", "--slug", "widgets", "--client", "acme", "--clone", str(self.origin))
        self.assertNotIn("movedFrom", self.show(self.here))

    def test_a_record_of_another_project_does_not_count(self):
        self.begin("to")
        self.transfer()
        file = self.record_file(self.box, "received")
        file.write_text(json.dumps({**json.loads(file.read_text()), "key": "0" * 16}))
        self.assertEqual(self.status_of(self.box), {"slug": "widgets", "state": "none", "last": None})
        self.assertNotIn("movedFrom", self.show(self.box))

    def test_a_caller_of_an_older_version_starts_a_new_record_with_release(self):
        """It sends no `run`, so nothing else tells two of its moves apart."""
        module = load_module()
        for target, warning in (("first", "one"), ("second", "two")):
            module.record_step(self.here.home, "given", "release", {"slug": "widgets", "target": target},
                               {"warnings": [warning]})
        record = self.stored(self.here, "given")
        self.assertEqual((record["to"], record["warnings"], list(record["steps"])), ("second", ["two"], ["release"]))

    def test_a_record_that_goes_away_during_a_look_does_not_count(self):
        module = load_module()
        with mock.patch.object(module, "read_record", return_value={"at": "2027-01-01T01:02:03Z"}):
            self.assertIsNone(module.last_record(self.here.home, "widgets"))

    def test_a_record_hides_an_ip_address_and_keeps_a_time_and_a_version(self):
        self.assertEqual(
            load_module().record_text("closed by 10.0.0.5 port 22, then fe80::1. At 01:02:03 with Hermes 1.1.2."),
            "closed by <address> port 22, then <address>. At 01:02:03 with Hermes 1.1.2.")

    def test_a_record_hides_each_form_of_an_ip_address(self):
        record_text = load_module().record_text
        for before, after in (
                # IPv4
                ("at 192.0.2.10 now", "at <address> now"),
                ("at 192.0.2.10:443 now", "at <address>:443 now"),
                ("closed by 192.0.2.10.", "closed by <address>."),
                ("192.0.2.10: refused", "<address>: refused"),
                ("192.0.2.10:443: refused", "<address>:443: refused"),
                ("will@192.0.2.10: denied", "will@<address>: denied"),
                ("peer:192.0.2.10", "peer:<address>"),
                # IPv6
                ("at 2001:db8:0:0:0:0:2:1 now", "at <address> now"),
                ("at 2001:0db8:0000:0000:0000:0000:0000:0001.", "at <address>."),
                ("at 2001:db8::1 now", "at <address> now"),
                ("from ::1 now", "from <address> now"),
                ("from 2001:db8:: now", "from <address> now"),
                ("for 2001:db8::; done", "for <address>; done"),
                ("for 2001:db8::.", "for <address>."),
                ("for 2001:db8::: refused", "for <address>: refused"),
                ("fe80::1: refused", "<address>: refused"),
                ("to fe80::1%eth0 port 22", "to <address> port 22"),
                ("to fe80::1%eth0: refused.", "to <address>: refused."),
                ("to [2001:db8::1]:22 failed", "to [<address>]:22 failed"),
                ("to [fe80::1%eth0]:22", "to [<address>]:22"),
                ("will@2001:db8::1: denied", "will@<address>: denied"),
                ("host:fe80::1", "host:<address>"),
                ("at ::ffff:192.0.2.10 now", "at <address> now"),
                ("Waiting for 192.0.2.10:443 and 2001:db8::; token=abc123",
                 "Waiting for <address>:443 and <address>; token=***"),
                # A version number of four numbers looks like an IPv4 address.
                ("with version 1.2.3.4", "with version <address>"),
                # These stay.
                ("at 12:30:05 now", "at 12:30:05 now"),
                ("at 12:30:05.", "at 12:30:05."),
                ("at 2027-01-01 12:30:05: done", "at 2027-01-01 12:30:05: done"),
                ("at 2027-01-01T12:30:05Z now", "at 2027-01-01T12:30:05Z now"),
                ("at 2027-01-01T12:30:05.123+00:00", "at 2027-01-01T12:30:05.123+00:00"),
                ("Hermes 1.1.2 and 0.19.0.", "Hermes 1.1.2 and 0.19.0."),
                ("std::string failed", "std::string failed")):
            with self.subTest(before=before):
                self.assertEqual(record_text(before), after)

    def test_a_record_hides_a_credential_in_a_warning_and_keeps_the_name_of_a_variable(self):
        record_text = load_module().record_text
        self.assertEqual(record_text("refused: token=abc123 and https://u:pw@example.com/a?x=1"),
                         "refused: token=*** and https://***@example.com/a")
        self.assertEqual(record_text(NO_TOKEN), NO_TOKEN)
        discord = ".".join(("M" * 24, "G" * 6, "x-" * 15))
        for before, after in (
                ("token=ABC123XYZ987", "token=***"),
                ("token=ABCXYZ", "token=***"),
                ("token=ABC_123", "token=***"),
                ("token=DISCORD_BOT_TOKEN", "token=DISCORD_BOT_TOKEN"),
                ("DISCORD_BOT_TOKEN=abc", "DISCORD_BOT_TOKEN=***"),
                ('{"token": "abc def", "code": 1}', '{"token": ***, "code": 1}'),
                ("token: Bearer abc", "token: Bearer ***"),
                ("Authorization: Bot abc", "Authorization: Bot ***"),
                (f"the bot {discord} failed", "the bot *** failed")):
            with self.subTest(before=before):
                self.assertEqual(record_text(before), after)

    def test_no_record_holds_a_path_of_the_other_machine_an_address_or_a_token(self):
        for way in self.both_ways():
            with self.subTest(way=way):
                self.env["DISCORD_BOT_TOKEN"] = TOKEN
                self.env["ISSUE_FLOW_DISCORD_API"] = "http://127.0.0.1:9"
                if way == "to":     # the warning of the failed call names the host and the key of the machine
                    self.fail_over_ssh("back", "Host key verification failed.")
                out = self.transfer()
                if way == "to":
                    self.assertIn("10.0.0.2", " ".join(out["warnings"]))
                for side, other, kind in ((self.source, self.target, "given"), (self.target, self.source, "received")):
                    text = self.record_file(side, kind).read_text()
                    for value in (str(other.home), str(other.src), "10.0.0.2", "will@", TOKEN):
                        self.assertNotIn(value, text)


class RecordsOfABoard(BoardBase):
    """The old board in `todo` and in the records (contract 12.188 and 12.190)."""

    record_file, stored = Records.record_file, Records.stored

    def boards(self):
        return (self.stored(self.source, "given")["board"], self.stored(self.target, "received")["board"])

    def test_todo_names_the_cards_that_are_not_on_the_new_board(self):
        for way in self.both_ways():
            with self.subTest(way=way):
                self.old_board(t_a="blocked", t_old="blocked")
                out = self.transfer()
                source, target = (HOST, "thebeast") if way == "to" else ("thebeast", "laptop")
                items = [todo(source, COPY), old_cards_left(target, 1)]
                self.assertEqual(self.stored(self.source, "given")["todo"], items)
                self.assertEqual(self.stored(self.target, "received")["todo"], items)
                self.assertEqual(self.boards(), (
                    {"retired": out["board"]["retired"]["source"], "leftOnOldBoard": ["t_old"]},
                    {"retired": out["board"]["retired"]["target"], "leftOnOldBoard": ["t_old"]}))

    def test_todo_with_all_three(self):
        for way in self.both_ways():
            with self.subTest(way=way):
                self.old_board(t_old="blocked", t_past="blocked")
                self.edit_state(self.source, useRoutes=REFUSED)
                self.edit_state(self.target, useRoutes=REFUSED)
                self.transfer()
                source, target = (HOST, "thebeast") if way == "to" else ("thebeast", "laptop")
                items = [todo(source, RESTART), todo(target, RESTART), todo(source, COPY), old_cards_left(target, 2)]
                self.assertEqual(self.stored(self.source, "given")["todo"], items)
                self.assertEqual(self.stored(self.target, "received")["todo"], items)


class LeftoversOfAMove(BoardBase):
    """What a move with its board leaves on the source, a clear of it, and the way back (contract 12.191)."""

    def setUp(self):
        super().setUp()
        self.maxDiff = None

    def left(self, side, *options):
        return self.on(side, "leftovers", "--slug", "widgets", *options)

    def test_the_line_ends_the_warnings_of_a_move_to_another_machine_only(self):
        for way in self.both_ways():
            with self.subTest(way=way):
                self.assertNotIn(LEFT_HERE, self.transfer("--dry-run")["warnings"])
                warnings = self.transfer()["warnings"]
                self.assertEqual(warnings, [f"target: {NO_TOKEN}", LEFT_HERE if way == "to" else UNSAVED])
                last = self.on(self.here, "transfer-status", "--slug", "widgets")
                self.assertEqual(last["result"]["warnings"], warnings)
                self.assertNotIn(LEFT_HERE, last["last"]["warnings"])

    def test_a_clear_and_then_the_way_back(self):
        for way in self.both_ways():
            with self.subTest(way=way):
                work = Path(self.source.home) / "kanban" / "boards" / "if-widgets" / "workspaces" / "t_a"
                work.mkdir(parents=True)
                (work / "report.md").write_text("12345")
                self.transfer()
                (folder,) = self.retired(self.source)
                out = self.left(self.source)
                self.assertEqual((out["owner"], out["clone"]["path"], out["only"]), (
                    self.name, str(self.repo), ["the workspace of card t_a (5 B)"]))
                self.assertEqual([(board["path"], board["workspaces"]) for board in out["boards"]],
                                 [(folder, [{"card": "t_a", "bytes": 5}])])
                out = self.left(self.source, "--clear", "--accept-loss")
                self.assertEqual(out["removed"], [str(self.repo), folder])
                self.assertFalse(self.repo.exists() or Path(folder).exists())
                back = ["--from", "thebeast", "--as", "laptop"] if way == "to" else ["--to", "thebeast"]
                out = self.ok("transfer", "--slug", "widgets", *back)
                self.assertEqual(out["target"], {"path": str(self.repo), "board": "if-widgets",
                                                 "created": {"clone": True, "board": False}})
                self.assertEqual(self.ok("transfer-status", "--slug", "widgets")["state"], "done")
                self.assertEqual(self.entry(self.source)["owner"], "local")
                self.assertEqual(self.git("remote", "get-url", "origin", cwd=self.repo).strip(), str(self.origin))
                self.assertEqual([card["id"] for card in self.on_board(self.source)], list(self.SENT))
                self.assertFalse(self.board(self.source)["archived"])


class HeldProjectWithItsBoard(BoardBase):
    """Contract 12.189: a move carries the board by default, and the hold goes with it."""

    hold_it = HeldProject.hold_it
    back = HeldProject.back
    local = HeldProject.local
    last_line = HeldProject.last_line
    assert_held = HeldProject.assert_held
    ON_HOLD = HeldProject.ON_HOLD

    def test_the_target_has_the_hold_and_the_cards_and_so_has_the_way_back(self):
        for way in ("to", "from"):
            with self.subTest(way=way):
                self.setUp()
                hold = self.hold_it(way)
                look = self.transfer("--dry-run")
                self.assertEqual((look["hold"], look["board"]["cards"]), (hold, len(self.SENT)))
                self.assertEqual(self.transfer(), self.expected(hold=hold))
                self.assert_held(self.target, self.copy, hold)
                self.assert_cards()
                out = self.back()
                self.assertEqual((out["hold"], out["board"]["cards"]), (hold, len(self.SENT)))
                self.assert_held(self.source, self.repo, hold)
                self.assertEqual([card["id"] for card in self.on_board(self.source)], list(self.SENT))

    def test_a_release_on_the_target_goes_back_with_the_cards(self):
        for way in ("to", "from"):
            with self.subTest(way=way):
                self.setUp()
                self.hold_it(way)
                self.transfer()
                self.on(self.target, "set", "--slug", "widgets", "--release-hold")
                out = self.back()
                self.assertEqual((out["hold"], out["board"]["cards"]), (None, len(self.SENT)))
                self.assertNotIn("hold", self.entry(self.source))
                self.assertNotIn("hold", self.local(self.repo))

    def test_a_hold_and_its_release_write_no_row_on_the_board(self):
        """The step `release` compares the board, so a hold must not look like a changed board."""
        for way in ("to", "from"):
            with self.subTest(way=way):
                self.setUp()
                self.begin(way)
                before = self.on_board(self.source)
                self.source.log.write_text("")
                self.on(self.source, "set", "--slug", "widgets", "--hold", "the audit runs", "--hold-by", "Ada")
                self.on(self.source, "set", "--slug", "widgets", "--release-hold")
                self.assertEqual([call for call in self.calls_of(self.source) if call.startswith("kanban ")], [])
                self.assertEqual(self.on_board(self.source), before)


class GapBase(BoardBase):
    """What the tests of contract 12.205 share: a hook before each step, and a move that the other machine calls."""

    def setUp(self):
        super().setUp()
        self.maxDiff = None

    def stepped(self, before, *extra):
        """Run the move in this process. `before(step, number)` runs before each step. Gives (code, stdout, stderr)."""
        module, count = load_module(), iter(range(1, 100))
        far = module.remote_step

        def near(name, function):
            def step(home, request):
                before(name, next(count))
                return function(home, request)
            return step

        def remote(machine, name, request):
            before(name, next(count))
            return far(machine, name, request)

        steps = {name: near(name, function) for name, function in module.TRANSFER_STEPS.items()}
        out, err, code = io.StringIO(), io.StringIO(), 0
        with mock.patch.dict(os.environ, self.env, clear=True), mock.patch.dict(module.TRANSFER_STEPS, steps), \
                mock.patch.object(module, "remote_step", remote), \
                contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            try:
                module.main(["--hermes-home", str(self.home), *self.args, *extra])
            except SystemExit as stop:
                code = stop.code
        return code, out.getvalue(), err.getvalue()

    def env_of(self, side):
        return dict(self.env, FAKE_HERMES_STATE=str(side.state), FAKE_HERMES_LOG=str(side.log))

    def kanban(self, side, *words):
        """A call of `hermes kanban` that a person gives on one machine."""
        subprocess.run([str(FIX / "hermes"), "-p", "default", "kanban", *words], check=True, capture_output=True,
                       env=dict(self.env_of(side), HERMES_HOME=str(side.home)))

    def other_move(self):
        """The same move, called from the other machine. It runs to its end."""
        shutil.copy(SCRIPT, self.here.home / "issue-flow" / "projects.py")
        (self.box.home / "gateway-connections.json").write_text(json.dumps({"version": 2, "connections": [
            {"id": "laptop", "kind": "ssh", "label": "Laptop", "host": "10.0.0.3", "user": "will",
             "remoteHermesPath": str(FIX / "hermes")}]}))
        ends = ["--from", "laptop", "--as", "thebeast"] if self.way == "to" else ["--to", "laptop"]
        r = subprocess.run([sys.executable, str(SCRIPT), "--hermes-home", str(self.box.home), "transfer", "--slug",
                            "widgets", *self.CARDS, *ends], capture_output=True, text=True, cwd=str(self.tmp),
                           env=dict(self.env_of(self.box), FAKE_SSH_HOME=str(self.here.home),
                                    FAKE_SSH_STATE=str(self.here.state), FAKE_SSH_HERMES_LOG=str(self.here.log)))
        self.assertEqual((r.returncode, r.stderr), (0, ""))
        return json.loads(r.stdout)

    def owners(self):
        return self.entry(self.source).get("owner", "local"), self.entry(self.target).get("owner", "local")

    def rows_file(self, side):
        return side.home / "issue-flow" / "board-rows-widgets.json"


class TwoMovesFromBothMachines(GapBase):
    """Contract 12.205, point 1: the later `board-in` keeps the board on which the new owner works."""

    NEWER = ("the board 'if-widgets' on the target got new rows after a move gave the project to that machine, so it was "
             "not replaced. If the source machine still owns the project, add --no-cards to keep that board")

    def works(self):
        """The PM of the target writes a comment."""
        self.kanban(self.target, "--board", "if-widgets", "comment", "t_a", "work of the new owner")

    def without_todo(self):
        """Without the board, no parent holds a card in `todo`, so `--no-cards` refuses it (contract 12.188)."""
        self.cards(self.source, **{card: values for card, values in self.SENT.items() if card != "t_d"})

    def test_the_later_move_keeps_a_board_with_new_work(self):
        for way in self.both_ways():
            with self.subTest(way=way):
                def before(step, number):
                    if step == "board-in":
                        self.assertEqual(self.other_move()["board"]["cards"], len(self.SENT))
                        self.works()
                        self.kept = self.on_board(self.target)

                self.assertEqual(self.stepped(before), (
                    1, "", f"projects.py: step board failed on the target machine: {self.NEWER}{AGAIN}"))
                self.assertEqual((self.on_board(self.target), self.retired(self.target)), (self.kept, []))
                # The first move is complete, so the same command ends well and leaves the board.
                out = self.transfer()
                self.assertEqual((out["board"], self.owners()), (None, (self.name, "local")))
                self.assertEqual((self.on_board(self.target), self.retired(self.target)), (self.kept, []))
                self.assertEqual(self.comments(self.target)["t_a"], ["first comment", "work of the new owner"])

    def test_a_delayed_export_keeps_the_newer_copy(self):
        def before(step, number):
            if step == "board-in":
                self.kanban(self.source, "--board", "if-widgets", "comment", "t_a", "late")
                self.other_move()

        for way in self.both_ways():
            with self.subTest(way=way):
                self.assertEqual(self.stepped(before), (
                    1, "", f"projects.py: step board failed on the target machine: {self.NEWER}{AGAIN}"))
                self.assertEqual(self.comments(self.target)["t_a"], ["first comment", "late"])

    def test_a_kill_after_import_keeps_the_count_for_the_local_owner(self):
        self.begin("from")
        self.edit_state(self.source, fail=["--no-attachments"])
        self.fails(*self.args)
        self.edit_state(self.source, fail=[])
        self.assertEqual(self.owners(), ("local", "local"))
        BoardGoesOn.killed(self, self.target, "boards import", f"'{FIX / 'hermes'}' \"$@\" > /dev/null; ")
        self.works()
        self.refused_step("board", "target", self.NEWER)
        self.assertEqual(self.comments(self.target)["t_a"], ["first comment", "work of the new owner"])

    def test_the_later_move_ends_well_when_the_board_got_no_row(self):
        for way in self.both_ways():
            with self.subTest(way=way):
                code, out, err = self.stepped(lambda step, number: step == "board-in" and self.other_move())
                self.assertEqual((code, err), (0, ""))
                self.assertEqual(json.loads(out)["board"]["leftOnOldBoard"], [])
                self.assertEqual(self.owners(), (self.name, "local"))
                self.assert_cards()

    def test_a_caller_without_a_run_is_refused_by_the_rows_too(self):
        self.begin("to")
        out = self.on(self.source, "transfer-step", "board-out", "--request", json.dumps({"slug": "widgets"}))
        self.transfer()
        self.works()
        request = {"slug": "widgets", "board": "if-widgets", "client": "acme", "dest": None, "sha256": out["sha256"],
                   "tasks": 6, "cards": {"review": [], "triage": [], "assignees": []}}
        before = self.photo()
        self.assertEqual(BoardIn.board_in(self, request, out["archive"]), f"projects.py: {self.NEWER}\n")
        self.assertEqual(self.photo(), before)

    def test_work_after_a_move_without_cards_is_kept_too(self):
        """That move brings no board. So its step `take` notes the rows of the board that is on the target."""
        self.begin("to")
        self.without_todo()
        out = self.on(self.source, "transfer-step", "board-out", "--request", json.dumps({"slug": "widgets"}))
        self.cards(self.target, t_a="blocked")
        self.transfer("--no-cards")
        self.works()
        request = {"slug": "widgets", "board": "if-widgets", "client": "acme", "dest": None, "sha256": out["sha256"],
                   "tasks": 5, "cards": {"review": [], "triage": [], "assignees": []}}
        self.assertEqual(BoardIn.board_in(self, request, out["archive"]), f"projects.py: {self.NEWER}\n")
        self.assertEqual(self.comments(self.target), {"t_a": ["work of the new owner"]})

    def test_work_on_the_target_after_a_stopped_move_is_kept_with_no_cards_or_archived(self):
        for way in self.both_ways():
            with self.subTest(way=way):
                self.without_todo()
                self.edit_state(self.source, fail=["--no-attachments"])
                self.fails(*self.args)
                self.edit_state(self.source, fail=[])
                self.works()
                self.assertEqual(self.owners(), ("local", "local"))
                for _ in range(2):
                    self.refused_step("board", "target", self.NEWER)
                if way == "to":
                    self.assertEqual(self.transfer("--no-cards")["board"], None)
                    self.assertEqual(self.comments(self.target)["t_a"], ["first comment", "work of the new owner"])
                else:
                    self.kanban(self.target, "boards", "rm", "if-widgets")
                    self.assertEqual(self.transfer()["board"]["cards"], 5)
                    self.assertEqual(self.comments(self.target)["t_a"], ["first comment"])
                self.assertEqual(self.owners(), (self.name, "local"))

    def test_a_killed_run_goes_on_also_after_a_second_kill(self):
        run = f"'{FIX / 'hermes'}' \"$@\" > /dev/null; "
        for side, words, action in (("target", "boards import", ""), ("target", "boards import", run),
                                    ("target", "boards set-default-workdir", run), ("source", "--no-attachments", ""),
                                    ("source", "boards rm if-widgets", ""), ("source", "boards rm if-widgets", run)):
            for way in self.both_ways():
                with self.subTest(way=way, side=side, words=words, after=bool(action)):
                    for _ in range(2):
                        machine = getattr(self, side)
                        self.wrap(machine, words, f"{action}kill -9 $PPID; exit 1")
                        # A step of the other machine that is killed gives no answer, and the caller says so.
                        # The second run of the last case finds the board of the source retired, and it is not killed.
                        self.assertIn(self.cli(*self.args).returncode, (-9, 1, 0))
                        self.unwrap()
                    out = self.transfer()
                    self.assertEqual(self.ok("transfer-status", "--slug", "widgets")["state"], "done")
                    self.assertEqual((self.owners(), out["warnings"][-1]),
                                     ((self.name, "local"), LEFT_HERE if way == "to" else UNSAVED))
                    self.assert_cards()
            self.setUp()

    def test_the_note_of_the_rows(self):
        """`board-in` writes it. It goes when the project leaves and with `remove`."""
        for way in self.both_ways():
            with self.subTest(way=way):
                self.transfer()
                # The import adds one event to each of the six cards.
                self.assertEqual(json.loads(self.rows_file(self.target).read_text()), {"version": 1, "rows": {
                    "tasks": 6, "task_links": 1, "task_comments": 1, "task_events": 13, "task_runs": 0, "task_attachments": 1}})
                self.assertFalse(self.rows_file(self.source).exists())
                HeldProject.back(self)
                self.assertEqual((self.rows_file(self.target).exists(), self.rows_file(self.source).exists()), (False, True))
                self.on(self.source, "remove", "--slug", "widgets")
                self.assertFalse(self.rows_file(self.source).exists())

    def test_rows_that_cannot_be_counted_are_a_warning(self):
        for way in self.both_ways():
            with self.subTest(way=way):
                self.without_todo()
                self.edit_state(self.target, fail=["--no-attachments"])
                out = self.transfer("--no-cards")
                self.assertEqual(out["warnings"][0], "target: the rows of board if-widgets were not noted, so a second move "
                                 f"does not see new work on it: {FIX / 'hermes'} kanban boards failed: boom")
                self.assertEqual(self.owners(), (self.name, "local"))


class HoldDuringAMove(GapBase):
    """Contract 12.205, point 2: a hold that comes during a move is on the target after it, or the move stops."""

    CHANGED = "the hold of the project changed during the move"

    def late_hold(self):
        """The shell text of a `set --hold` on the source that looked for a move before this one began.

        So the lock of the move does not refuse it, whoever calls the move. It writes its error into a file."""
        script = self.tmp / "late_hold.py"
        script.write_text(
            "import importlib.util, sys\nfrom pathlib import Path\nsys.dont_write_bytecode = True\n"
            f"spec = importlib.util.spec_from_file_location('late', {str(SCRIPT)!r})\n"
            "late = importlib.util.module_from_spec(spec)\nspec.loader.exec_module(late)\n"
            "args = late.build_parser().parse_args(['set', '--slug=widgets', '--hold=late', '--hold-by=Ada'])\n"
            f"try:\n    late.change_project(Path({str(self.source.home)!r}), args)\n    said = 'held'\n"
            f"except late.ProjectsError as error:\n    said = str(error)\n"
            f"Path({str(self.tmp / 'said')!r}).write_text(said)\n")
        return f"'{sys.executable}' '{script}' > /dev/null"

    def said(self):
        return (self.tmp / "said").read_text()

    def run_late_hold(self):
        subprocess.run(["/bin/sh", "-c", self.late_hold()], check=True, env=self.env_of(self.source))

    def assert_stopped(self, result):
        self.assertEqual(result, (1, "", f"projects.py: step release failed on the source machine: {self.CHANGED}{AGAIN}"))
        self.assertEqual((self.said(), self.owners()), ("held", ("local", "local")))

    def assert_next_run_has_it(self, *extra):
        hold = self.entry(self.source)["hold"]
        self.assertEqual((hold["reason"], hold["by"]), ("late", "Ada"))
        self.assertEqual(self.transfer(*extra)["hold"], hold)
        self.assertEqual((self.entry(self.target)["hold"], self.owners()), (hold, (self.name, "local")))
        self.assertEqual(json.loads((self.copy / LOCAL).read_text())["hold"], hold)
        self.assertEqual(json.loads((self.source.home / "fake-config.json").read_text()), IGNORES)

    def test_a_delayed_take_keeps_the_hold_of_the_completed_move(self):
        def before(step, number):
            if step == "take":
                self.run_late_hold()
                self.assertEqual(self.said(), "held")
                self.other_move()

        for way in self.both_ways():
            with self.subTest(way=way):
                self.on(self.source, "set", "--slug", "widgets", "--hold", "first", "--hold-by", "Ada")
                self.assertEqual(self.stepped(before), (
                    1, "", f"projects.py: step take failed on the target machine: {self.CHANGED}{AGAIN}"))
                self.assertEqual(self.entry(self.target)["hold"], self.entry(self.source)["hold"])
                self.assertEqual(self.transfer()["hold"]["reason"], "late")

    def test_a_hold_before_each_step(self):
        # `inspect` has two calls. The first one reads the hold, so a hold before it goes with the move.
        for number, step in enumerate(("inspect", "inspect", "push", "board-out", "board-in", "take", "release", "back",
                                       "note", "note"), 1):
            for way in self.both_ways():
                with self.subTest(way=way, step=step, number=number):
                    def before(name, count):
                        if count == number:
                            self.assertEqual(name, step)
                            self.run_late_hold()

                    code, out, err = self.stepped(before)
                    if number in range(2, 8):
                        self.assert_stopped((code, out, err))
                        self.assertEqual(self.retired(self.source), [])
                        self.assertNotIn("discordIgnored", self.entry(self.source))
                        self.assert_next_run_has_it()
                        self.assertEqual([card["id"] for card in self.on_board(self.target)], list(self.SENT))
                        continue
                    self.assertEqual((code, err), (0, ""))
                    hold = json.loads(out)["hold"]
                    if number == 1:
                        self.assertEqual((self.said(), hold, hold["reason"]), ("held", self.entry(self.target)["hold"], "late"))
                    else:       # the source is no owner any more, so it takes no hold
                        self.assertEqual((self.said(), hold), (
                            f"project 'widgets' is owned by machine '{self.name}'; change it on that machine", None))
                        self.assertNotIn("hold", self.entry(self.source))
            self.setUp()

    def test_a_hold_inside_the_step_release(self):
        """The export compares the board, and `boards rm` retires it. The owner is written after both."""
        for words, retired in (("--no-attachments", 0), ("boards rm if-widgets", 1)):
            for way in self.both_ways():
                with self.subTest(way=way, words=words):
                    self.wrap(self.source, words, self.late_hold())
                    r = self.cli(*self.args)
                    self.unwrap()
                    self.assert_stopped((r.returncode, r.stdout, r.stderr))
                    self.assertEqual(len(self.retired(self.source)), retired)
                    self.assert_next_run_has_it()
                    self.assertEqual([card["id"] for card in self.on_board(self.target)], list(self.SENT))
            self.setUp()

    def test_a_hold_during_the_comments_of_a_move_without_cards(self):
        for way in self.both_ways():
            with self.subTest(way=way):
                self.cards(self.source, t_a="blocked", t_b="blocked")
                self.wrap(self.source, "comment t_b", self.late_hold())
                r = self.cli(*self.args, "--no-cards")
                self.unwrap()
                self.assert_stopped((r.returncode, r.stdout, r.stderr))
                self.assert_next_run_has_it("--no-cards")


class ReportsThatStay(GapBase):
    """Contract 12.205, point 4: a move names each `verdictFile` of an auditor or explorer card, and copies none."""

    def test_one_warning_names_each_card_and_its_file(self):
        for way in self.both_ways():
            with self.subTest(way=way):
                place = self.source.home / "profiles" / "if-auditor" / "cache" / "scratch" / "card-x"
                place.mkdir(parents=True)
                audit, explore, worker, old = (place / f"{name}.json" for name in ("audit", "explore", "worker", "old"))
                for file in (audit, explore, worker, old):
                    file.write_text("{}")

                def card(assignee, *files, status="done"):
                    return {"status": status, "assignee": assignee, "runs": [
                        {"metadata": None if file is None else {"verdictFile": file}} for file in files]}

                self.cards(self.source, t_audit=card("if-auditor", str(old), str(audit)),
                           t_explore=card("if-explorer", str(explore), status="archived"),
                           t_gone=card("if-auditor", str(place / "gone.json")), t_short=card("if-auditor", ""),
                           t_odd=card("if-auditor", 7), t_near=card("if-auditor", "audit.json"), t_none=card("if-explorer", None),
                           t_new=card("if-auditor"), t_work=card("if-worker", str(worker)))
                text = (f"the full reports of these cards stay on the source machine: t_audit ({audit}), t_explore "
                        f"({explore}). Hermes deletes such a file when nobody used it for 24 hours. Copy each one that you "
                        "still need")
                self.assertEqual(self.transfer("--dry-run")["warnings"], [f"source: {text}"])
                before = self.photo()
                out = self.transfer()
                self.assertEqual([line for line in out["warnings"] if "report" in line], [f"source: {text}"])
                # Each record has the warnings of its own machine only (contract 12.190).
                given = json.loads((self.source.home / "issue-flow" / "transfers" / "widgets.given.json").read_text())
                received = (self.target.home / "issue-flow" / "transfers" / "widgets.received.json").read_text()
                self.assertEqual(given["warnings"][0], text)
                self.assertNotIn(str(self.source.home), received)
                self.assertEqual({path for path in {*self.photo()} - {*before} if path.endswith(
                    ("audit.json", "explore.json"))}, set())
                self.assertTrue(audit.exists() and explore.exists())

    def test_cards_that_stay_give_no_warning(self):
        self.begin("to")
        file = self.source.home / "report.json"
        file.write_text("{}")
        self.cards(self.source, t_a={"status": "done", "assignee": "if-auditor", "runs": [
            {"metadata": {"verdictFile": str(file)}}]})
        self.assertEqual(self.transfer("--no-cards")["warnings"], [f"target: {NO_TOKEN}", LEFT_HERE])


class OldBoardThatWasCleared(GapBase):
    """Contract 12.205, point 5: a move goes on after `leftovers --clear` deleted the old board of the target."""

    def cleared(self, *cards):
        """A move stopped in `take`. Then a person archived the board of the target and cleared it. Gives the backup."""
        self.old_board(**{card: "blocked" for card in cards})
        self.edit_state(self.target, fail=["boards set-default-workdir"])
        self.assertIn("step take failed on the target machine", self.fails(*self.args))
        self.edit_state(self.target, fail=[])
        self.old = self.retired(self.target)[0]
        self.kanban(self.target, "boards", "rm", "if-widgets")
        backup = self.on(self.target, "leftovers", "--slug", "widgets", "--clear", "--accept-loss")["backup"]
        self.assertEqual(self.retired(self.target), [])
        return backup

    def records(self):
        return [json.loads((side.home / "issue-flow" / "transfers" / f"widgets.{kind}.json").read_text())
                for side, kind in ((self.source, "given"), (self.target, "received"))]

    def assert_names(self, place, items):
        out = self.transfer("--continue")
        warning = f"these open cards were only on the old board of the target: t_old, t_past. That board {place}"
        self.assertEqual(out["warnings"][0], f"target: {warning}")
        self.assertEqual(out["board"], self.moved_board(leftOnOldBoard=["t_old", "t_past"]))
        self.assertNotIn(self.old, json.dumps(out))
        source, target = (HOST, "thebeast") if self.way == "to" else ("thebeast", "laptop")
        given, received = self.records()
        self.assertEqual(given["todo"], [todo(source, COPY), *(todo(target, item, "agent") for item in items)])
        self.assertEqual(received["todo"], given["todo"])
        self.assertEqual(received["board"], {"retired": None, "leftOnOldBoard": ["t_old", "t_past"]})
        self.assertEqual(received["warnings"][0], warning)
        self.assertNotIn(str(self.target.home), json.dumps(given))

    def test_a_clear_after_a_kill_during_retirement_keeps_the_backup_name(self):
        self.begin("from")
        self.old_board(t_old="blocked", t_past="blocked")
        BoardGoesOn.killed(self, self.target, "boards rm if-widgets", f"'{FIX / 'hermes'}' \"$@\" > /dev/null; ")
        self.old = self.retired(self.target)[0]
        backup = self.on(self.target, "leftovers", "--slug", "widgets", "--clear", "--accept-loss")["backup"]
        self.assert_names(f"is in the backup {backup}", ["look at the backup of the old board: 2 cards are not on the new one"])

    def test_another_folder_without_the_missing_card_is_not_its_place(self):
        missing = {"folder": None, "backup": "old.tar.gz", "open": ["t_old"]}
        other = {"folder": "another", "backup": None, "open": ["t_a"]}
        self.assertEqual(load_module().not_arrived([missing, other], {"t_a"}), (None, [missing]))

    def test_the_record_hides_an_address_in_the_board_folder(self):
        self.begin("to")
        module = load_module()
        board = {"retired": "/home/10.0.0.5/board", "leftOnOldBoard": []}
        module.step_note(self.target.home, {"slug": "widgets", "side": "target", "warnings": [], "todo": [], "board": board})
        self.assertEqual(module.read_record(self.target.home, "widgets", "received")["board"],
                         {"retired": "/home/<address>/board", "leftOnOldBoard": []})

    def test_the_texts_name_the_backup(self):
        for way in self.both_ways():
            with self.subTest(way=way):
                backup = self.cleared("t_old", "t_past")
                # A newer backup without this board, one that cannot be read, and one of another project.
                folder = Path(backup).parent
                (folder / "widgets-29990101T000000Z.tar.gz").write_bytes(b"no archive")
                shutil.copy(backup, folder / "widgets-two-29990101T000000Z.tar.gz")
                self.assert_names(f"is in the backup {backup}",
                                  ["look at the backup of the old board: 2 cards are not on the new one"])

    def test_without_a_backup_the_texts_name_no_place(self):
        for way in self.both_ways():
            with self.subTest(way=way):
                Path(self.cleared("t_old", "t_past")).rename(self.tmp / "moved-away.tar.gz")
                self.assert_names("is not there any more", [])

    def test_an_import_that_fails_names_the_backup(self):
        self.begin("to")
        backup = self.cleared("t_old")
        self.edit_state(self.target, importAs="if-widgets-2")
        self.refused_step("board", "target", "Hermes imported board 'if-widgets' as 'if-widgets-2' with 6 of 6 cards; "
                          f"the old board of the target is in the backup {backup}")


class OlderTarget(GapBase):
    """Contract 12.205, points 6 and 7: a target that is too old for the board."""

    SENT = {**CardsStay.SENT, "t_a": {"status": "blocked", "kinds": []}}      # only its failed runs hold `t_a`
    older_box, assert_stayed = CardsStay.older_box, CardsStay.assert_stayed

    def test_a_card_that_its_failed_runs_hold_stays_and_the_move_goes_on(self):
        self.begin("to")
        text = startable("blocked after failed runs: t_a (hold each one with 'hermes kanban --board if-widgets schedule "
                         "<card>', because the move resets the count of its failed runs)")
        self.refuses(text)
        self.older_box()
        look = self.transfer("--dry-run")
        self.assertEqual((look["board"], look["left"]["cards"], look["warnings"]), (None, OPEN, [STAYS.format("target")]))
        self.assert_stayed(self.transfer(), STAYS.format("target"))

    def test_a_card_that_can_start_is_refused_as_with_no_cards(self):
        self.begin("to")
        self.older_box()
        self.cards(self.source, t_a={"status": "blocked", "kinds": []}, t_b="ready")
        self.refuses(startable(READY.format("t_b")))
        self.refuses(startable(READY.format("t_b")), "--no-cards")

    def test_a_target_that_gives_no_answer_leaves_the_refusal_of_the_source(self):
        self.begin("to")
        self.env.update(FAKE_SSH_MODE="fail", FAKE_SSH_STDERR="ssh: connect to host 10.0.0.2 port 22: Connection refused")
        self.cards(self.source, t_b="ready")
        self.refuses(startable(READY.format("t_b")))

    def test_the_state_file_says_whether_the_board_moves(self):
        """The keys are the ones of `move.json`, which the page reads (contract 12.192)."""
        def state():
            stored = self.ok("transfer-status", "--slug", "widgets")
            return {key: stored[key] for key in ("state", "noCards", "carriesBoard")}

        def done(**changes):
            return {"state": "done", "noCards": False, "carriesBoard": True, **changes}

        for way in self.both_ways():
            with self.subTest(way=way):
                self.cards(self.source, t_a="blocked")
                self.transfer()
                self.assertEqual(state(), done())
                self.transfer()         # the board of the target is the newer one, so none moves
                self.assertEqual(state(), done(carriesBoard=False))
                self.setUp()
                self.begin(way)
                self.cards(self.source, t_a="blocked")
                self.older_box()
                self.transfer()
                self.assertEqual(state(), done(carriesBoard=False))
                self.setUp()
                self.begin(way)
                self.cards(self.source, t_a="blocked")
                self.transfer("--no-cards")
                self.assertEqual(state(), done(noCards=True, carriesBoard=False))

    def test_no_cards_hides_the_line_after_the_source_retired_its_board(self):
        self.begin("to")
        self.cards(self.source, t_a="blocked")
        BoardGoesOn.killed(self, self.source, "boards rm if-widgets", f"'{FIX / 'hermes'}' \"$@\" > /dev/null; ")
        self.transfer("--no-cards")
        state = self.ok("transfer-status", "--slug", "widgets")
        self.assertEqual((state["state"], state["noCards"], state["carriesBoard"]), ("done", True, False))

    def test_a_run_that_goes_on_after_the_source_retired_its_board_carries_it(self):
        self.begin("to")
        self.cards(self.source, t_a="blocked")
        BoardGoesOn.killed(self, self.source, "boards rm if-widgets", f"'{FIX / 'hermes'}' \"$@\" > /dev/null; ")
        self.transfer()
        self.assertIs(self.ok("transfer-status", "--slug", "widgets")["carriesBoard"], True)


if __name__ == "__main__":
    unittest.main()
