"""Run the real gateway of Hermes against a fake Discord and a fake model (issue #152, contract 12.76).

`run.sh` starts this file. The gateway is `python -m hermes_cli.main gateway run` with the real Discord adapter and
the real discord.py. The fake Discord, the fake model and the class that starts the gateway come from the tests of
Hermes (`tests/fakes`, `tests/e2e/core/platforms`). All of them listen on 127.0.0.1. All ids and texts are made up.
"""

import contextlib
import importlib.util
import io
import json
import os
import re
import shutil
import sqlite3
import subprocess
import sys
import time
import urllib.error
import urllib.request
from pathlib import Path
from unittest import mock

LIVE = Path("/home/hermes")
SPIKE = Path(sys.argv[1]).resolve()
for place in (SPIKE, Path(os.environ["HOME"]).resolve(), Path(os.environ["HERMES_HOME"]).resolve()):
    if place == LIVE or LIVE in place.parents:
        sys.exit(f"probe.py: {place} is below {LIVE}. Hermes did not run.")
if sorted(line.split(":")[0].strip() for line in Path("/proc/net/dev").read_text().splitlines()[2:]) != ["lo"]:
    sys.exit("probe.py: this process has a network. Start it with run.sh. Hermes did not run.")

import hermes_yaml as yaml                                                       # noqa: E402
from tests.e2e.core.platforms._helpers import Director, GatewayUnderTest, hermetic_env, wait_until     # noqa: E402
from tests.fakes.fake_llm_provider import FakeLLMServer, Text, ToolCall, write_hermes_home      # noqa: E402
from tests.fakes.platforms import discord_standin                                # noqa: E402

HERE = Path(__file__).resolve().parent
PRODUCT = HERE.parent.parent / "plugins" / "issue-flow-channels"
PROJECTS_PLUGIN = HERE.parent.parent / "plugins" / "issue-flow-projects"
SHIM = Path(discord_standin.__file__).resolve().parent / "discord_shim"
BOT, GUILD = discord_standin.BOT_ID, discord_standin.GUILD_ID
USER = "200000000000000111"
PROJECT, FREE, NORMAL = "1300000000000000010", "1300000000000000020", "1300000000000000030"
NAMES = {PROJECT: "#project", FREE: "#free", NORMAL: "#normal"}
PROMPT = "PROMPT OF THE PROJECT CHANNEL"
ROUTES = [{"name": "project", "platform": "discord", "guild_id": GUILD, "chat_id": PROJECT, "profile": "if-pm"}]
STRANGER = "200000000000000222"


def title(text):
    print(f"\n== {text}", flush=True)


class Discord(discord_standin.DiscordStandin):
    """The fake Discord. After a new connection it names the open threads, as the real one does (GUILD_CREATE)."""

    def _guild_payload(self):
        payload = super()._guild_payload()
        channels = payload["channels"]
        return {**payload, "channels": [c for c in channels if "thread_metadata" not in c],
                "threads": [c for c in channels if "thread_metadata" in c]}


class Rig:
    """One gateway with one configuration, in a home of its own."""

    def __init__(self, name, discord=None, plugin=None, route=True, pm=None, people=None, fast=False):
        self.root = SPIKE / name
        self.home = self.root / "home" / ".hermes"
        self.pm = self.home / "profiles" / "if-pm"
        self.discord = Discord()
        for channel, label in NAMES.items():
            self.discord.add_text_channel(channel, label[1:])
        self.discord.user(USER)["_in_guild"] = True
        self.discord.start()
        self.director = Director()
        self.model = FakeLLMServer(self.director)
        self.model.start()
        self.count = 0
        extra = {"require_mention": True, "free_response_channels": [PROJECT, FREE],
                 "channel_prompts": {PROJECT: PROMPT}, **(discord or {})}
        config = {"discord": extra, "platforms": {"discord": {"enabled": True}},
                  "gateway": {"multiplex_profiles": True, "profile_routes": ROUTES if route else []}}
        env = {"DISCORD_BOT_TOKEN": self.discord.token, **(people or {"DISCORD_ALLOWED_USERS": USER}),
               "DISCORD_COMMAND_SYNC_POLICY": "bulk",
               "HERMES_STANDIN_DISCORD_API": self.discord.api_base,
               "HERMES_STANDIN_DISCORD_GATEWAY": self.discord.gateway_url,
               "SPIKE_DISCORD_SHIM": str(SHIM / "sitecustomize.py"),
               "PYTHONPATH_PREPEND": str(HERE / "fast-housekeeping" if fast else SHIM)}
        self.gateway = GatewayUnderTest(self.root, llm_base_url=self.model.base_url, config=config, env=env,
                                        ready=lambda: bool(self.discord.sessions()
                                                           and self.discord.calls_of("bulk_commands")))
        write_hermes_home(self.pm, self.model.base_url)
        # /new asks before it runs, and nobody clicks here.
        self.configure(self.pm, approvals={"destructive_slash_confirm": False}, **(pm or {}))
        (self.home / "SOUL.md").write_text("SOUL OF default\n", encoding="utf-8")
        (self.pm / "SOUL.md").write_text("SOUL OF if-pm\n", encoding="utf-8")
        for home in plugin or ():
            self.add_plugin(self.home if home == "default" else self.pm)

    @staticmethod
    def configure(home, **blocks):
        config = yaml.safe_load((home / "config.yaml").read_text(encoding="utf-8"))
        for key, block in blocks.items():
            config[key] = {**(config.get(key) or {}), **block}
        (home / "config.yaml").write_text(yaml.safe_dump(config, sort_keys=False), encoding="utf-8")

    def add_plugin(self, home):
        """The plugin of the product makes the threads (12.79) and files the chats (12.83)."""
        shutil.copytree(PRODUCT, home / "plugins" / "issue-flow-channels", ignore=shutil.ignore_patterns("__pycache__"))
        shutil.copytree(HERE / "channels-plugin", home / "plugins" / "spike-channels")
        self.configure(home, plugins={"enabled": ["issue-flow-channels", "spike-channels"]})
        self.register()

    def register(self, **change):
        """The registry of `projects.py`, in the default home. Without `hermesProject`, no new chat is filed."""
        path = self.home / "issue-flow" / "projects.json"
        path.parent.mkdir(exist_ok=True)
        entry = {"slug": "demo", "path": str(self.root / "repository"), "discordChannel": PROJECT, "owner": "local", **change}
        path.write_text(json.dumps({"version": 1, "projects": [entry]}), encoding="utf-8")

    def file_chats(self):
        """The command of the product for the chats that are there, with the real `hermes`."""
        hermes = SPIKE / "tools" / "hermes"
        hermes.write_text(f'#!/bin/sh\nexec "{sys.executable}" -m hermes_cli.main "$@"\n', encoding="utf-8")
        hermes.chmod(0o755)
        done = subprocess.run([sys.executable, str(HERE.parent.parent / "scripts/projects.py"), "discord", "file-chats",
                               "--slug", "demo"], env={**hermetic_env(self.root / "home"), "ISSUE_FLOW_HERMES_BIN": str(hermes)},
                              capture_output=True, text=True, stdin=subprocess.DEVNULL, timeout=300)
        print("$ projects.py discord file-chats --slug demo")
        print((done.stdout + done.stderr).strip() + f"\n[exit {done.returncode}]")

    def command(self, channel, text, seconds=5):
        """A slash command as text. Hermes answers it without the model."""
        before = {m["id"] for m in self.discord.messages.values()}
        self.post(channel, text)
        time.sleep(seconds)
        for message in list(self.discord.messages.values()):
            if message["id"] not in before and message["author"]["id"] == BOT:
                print(f"{text}: " + " / ".join(message["content"].split("\n"))[:200])

    def restart(self):
        self.gateway.stop()
        self.discord.calls.clear()
        self.gateway.start()

    def __enter__(self):
        self.gateway.start()
        return self

    def __exit__(self, *_):
        self.gateway.stop()
        self.model.stop()
        self.discord.stop()

    # ---- messages --------------------------------------------------------------------------------
    def place(self, channel):
        if channel in NAMES:
            return NAMES[channel]
        return "thread of " + NAMES[self.discord.channels[channel]["parent_id"]]

    def post(self, channel, text, mention=False, reply_to=None, ping=False, user=USER):
        """One message of a person. `ping`: a reply that notifies the bot, without its name in the text."""
        body = self.discord.inbound_message(channel, user, (f"<@{BOT}> " if mention else "") + text,
                                            mentions=[BOT] if mention or ping else [], dispatch=False)
        if reply_to:
            body.update(type=19, message_reference={"message_id": reply_to["id"], "channel_id": channel,
                                                    "guild_id": GUILD}, referenced_message=reply_to)
        self.discord.dispatch("MESSAGE_CREATE", body)
        return body

    def send(self, label, channel, text="", seconds=20.0, script=(), **how):
        """Send a message, wait for the answer, and print where the answer is and what the model got."""
        self.count += 1
        token = f"m{self.count}"
        self.director.script(token, *script, Text(f"answer to {token}"))
        threads = set(self.discord.channels)
        self.post(channel, f"{text or 'text'} [in:{token}]", **how)
        answer = self.answer(token, seconds)
        made = [c for c in self.discord.channels if c not in threads]
        where = self.place(answer["channel_id"]) if answer else "no answer"
        print(f"{label}: {self.place(channel)} -> {where}; new threads: {len(made)}")
        for body in self.director.requests.get(token, [])[-1:]:
            print("   the model got: " + self.seen(body))
        return answer

    def answer(self, token, seconds):
        end = time.monotonic() + seconds
        while time.monotonic() < end:
            for message in list(self.discord.messages.values()):
                if message["author"]["id"] == BOT and f"answer to {token}" in message["content"]:
                    if message["content"].strip().endswith(token):
                        time.sleep(0.7)          # the adapter closes the turn after the last send
                        return message
            time.sleep(0.05)
        return None

    @staticmethod
    def seen(body):
        system = " ".join(Director._text(m) for m in body["messages"] if m["role"] in ("system", "developer"))
        everything = json.dumps(body["messages"])
        users = [Director._text(m) for m in body["messages"] if m["role"] == "user"]
        soul = "if-pm" if "SOUL OF if-pm" in system else "default" if "SOUL OF default" in system else "?"
        tokens = [t for u in users for t in re.findall(r"\[in:(m\d+)\]", u)]
        return f"profile {soul}; channel prompt {'yes' if PROMPT in everything else 'no'}; messages of the person {tokens}"

    # ---- what is stored --------------------------------------------------------------------------
    def rows(self, home, columns="id, chat_id, chat_type, project_id, cwd, end_reason, parent_session_id, archived"):
        with sqlite3.connect(f"file:{home / 'state.db'}?mode=ro", uri=True) as db:
            db.row_factory = sqlite3.Row
            return [dict(r) for r in db.execute(f"SELECT {columns} FROM sessions WHERE source='discord' ORDER BY started_at")]

    def sessions(self):
        """Print the stored chats of both profiles, with a short name for each id."""
        for name, home in (("default", self.home), ("if-pm", self.pm)):
            rows = self.rows(home) if (home / "state.db").exists() else []
            short = {r["id"]: f"S{n}" for n, r in enumerate(rows, 1)}
            print(f"   chats of {name}: {len(rows)}")
            for r in rows:
                parent = f", parent {short.get(r['parent_session_id'], '?')}" if r["parent_session_id"] else ""
                print(f"     {short[r['id']]}: {self.place(r['chat_id'])}, project {r['project_id']}, cwd {r['cwd']}, "
                      f"end {r['end_reason']}{parent}{', archived' if r['archived'] else ''}")

    def lines(self, *texts):
        """Print the lines of gateway.log of both homes that have one of the texts, without the time."""
        for home in (self.home, self.pm):
            log = home / "logs" / "gateway.log"
            for line in log.read_text(encoding="utf-8").splitlines() if log.exists() else []:
                if any(text in line for text in texts):
                    print(f"   gateway.log of {home.name}: " + re.sub(r"^[-\d]+ [:,.\d]+ ", "", line))

    def project(self):
        """Make a Hermes project in the PM profile, as `projects.py add` does. Return its id."""
        folder = self.root / "repository"
        folder.mkdir()
        made = self.gateway.run_cli("-p", "if-pm", "project", "create", "Demo", str(folder), "--slug", "demo").stdout
        print("$ hermes -p if-pm project create Demo <repository> --slug demo\n" + made.splitlines()[0])
        return re.search(r"\((p_\w+)\)", made).group(1)


# ---- question 1 and 2a: the settings of Hermes ------------------------------------------------------
def part_settings():
    cases = (
        ("as projects.py writes it: free_response_channels, free_response_auto_thread off", {}),
        ("free_response_auto_thread on", {"free_response_auto_thread": True}),
        ("the channel is not in free_response_channels", {"free_response_channels": [FREE]}),
        ("require_mention off, the channel is not in free_response_channels",
         {"require_mention": False, "free_response_channels": []}),
        ("free_response_auto_thread on, and the channel in no_thread_channels",
         {"free_response_auto_thread": True, "no_thread_channels": [PROJECT]}),
    )
    for number, (label, discord) in enumerate(cases, 1):
        title(f"settings {number}: {label}")
        with Rig(f"settings-{number}", discord) as rig:
            rig.send("no mention", PROJECT, seconds=8)
            rig.send("a mention", PROJECT, seconds=8, mention=True)
            if number == 1:
                rig.send("a mention in a normal channel", NORMAL, mention=True)


# ---- question 2b, 3 and 4: a hook of a plugin -------------------------------------------------------
def part_plugin():
    title("plugin 1: the plugin only in the default home")
    with Rig("plugin-default", plugin=["default"]) as rig:
        rig.send("a mention", PROJECT, mention=True)
        rig.send("no mention, a channel without a route", FREE)

    title("plugin 2: the plugin in the home of if-pm")
    with Rig("plugin-pm", plugin=["if-pm"]) as rig:
        first = rig.send("no mention", PROJECT)
        made = rig.send("a mention", PROJECT, mention=True)
        thread = made["channel_id"]
        rig.send("no mention again", PROJECT)
        rig.send("no mention, in the thread", thread)
        rig.send("a mention, in the thread", thread, mention=True)
        rig.send("a reply to the bot, without a ping", PROJECT, reply_to=first)
        rig.send("a reply to the bot, with a ping", PROJECT, reply_to=first, ping=True)
        rig.send("a reply to the bot, with its name", PROJECT, reply_to=first, mention=True)
        rig.send("a mention in a free channel without a project", FREE, mention=True)
        rig.send("a mention in a normal channel", NORMAL, mention=True)
        rig.discord.user(STRANGER)["_in_guild"] = True
        rig.send("a mention of a person who is not allowed", PROJECT, seconds=5, mention=True, user=STRANGER)
        rig.sessions()

        title("plugin 3: a mention while the channel answers another message")
        rig.count += 1
        slow = f"m{rig.count}"
        rig.director.script(slow, Text(f"a long text, then answer to {slow}", chunk_chars=2, delay_per_chunk=0.25))
        rig.post(PROJECT, f"slow [in:{slow}]")
        wait_until(lambda: rig.director.turns.get(slow), "the slow turn", timeout=20)
        rig.send("a mention", PROJECT, mention=True)
        done = rig.answer(slow, 20)
        print(f"the slow message: {'answered in ' + rig.place(done['channel_id']) if done else 'no answer'}")

        title("plugin 4: Discord refuses the thread")
        rig.discord.fail("start_thread_from_message", {"message": "Missing Permissions", "code": 50013}, status=403)
        rig.send("a mention", PROJECT, mention=True)
        (rig.home / "issue-flow" / "projects.json").write_text("{", encoding="utf-8")
        rig.send("a mention, and projects.json is broken", PROJECT, mention=True)
        rig.lines("issue-flow-channels:")

    title("plugin 5: two messages of one person, one directly after the other, and with two seconds between them")
    with Rig("plugin-batch", plugin=["if-pm"]) as rig:
        for label, first, pause in (("no mention first", False, 0), ("the mention first", True, 0),
                                    ("no mention first, two seconds between", False, 2)):
            rig.count += 2
            one, two = f"m{rig.count - 1}", f"m{rig.count}"
            before = set(rig.discord.channels)
            rig.post(PROJECT, f"text [in:{one}]", mention=first)
            time.sleep(pause)
            rig.post(PROJECT, f"text [in:{two}]", mention=not first)
            wait_until(lambda: rig.director.requests.get(two), "the turn of the second message", timeout=20)
            time.sleep(2)
            print(f"{label}: new threads: {len(set(rig.discord.channels) - before)}")
            print("   the model got: " + rig.seen(rig.director.requests[two][-1]))

    title("plugin 6: only DISCORD_ALLOWED_CHANNELS is set: the adapter lets the person in, and the check of Hermes says no")
    with Rig("plugin-check", plugin=["if-pm"], people={"DISCORD_ALLOWED_CHANNELS": PROJECT}) as rig:
        rig.send("a mention", PROJECT, seconds=5, mention=True)
        rig.lines("Unauthorized user", "issue-flow-channels:")

    title("plugin 7: the person may use the bot only through group_allowed_chats, a right for the channel")
    with Rig("plugin-channel", {"group_allowed_chats": [PROJECT]}, plugin=["if-pm"],
             people={"DISCORD_ALLOWED_CHANNELS": PROJECT}) as rig:
        rig.send("a mention", PROJECT, seconds=8, mention=True)
        rig.lines("Unauthorized user", "issue-flow-channels:")


# ---- question 5 to 9: the project -------------------------------------------------------------------
def file_chat(rig, session_id, project, profile="if-pm"):
    """File a chat from a process outside the gateway: the command of the plugin calls `session.mutate`."""
    done = rig.gateway.run_cli("-p", profile, "issue-flow-file-chat", session_id, project)
    print(f"$ hermes -p {profile} issue-flow-file-chat <chat> {project}")
    print((done.stdout + done.stderr).strip().replace(session_id, "<chat>") + f"\n[exit {done.returncode}]")


def tree(rig):
    """What the project list of the app gets: the gateway method `projects.tree`."""
    done = rig.gateway.run_cli("-p", "if-pm", "spike-tree")
    if done.returncode:
        print("projects.tree: " + done.stderr.strip().splitlines()[-1])
        return
    for node in json.loads(done.stdout)["projects"]:
        print(f"projects.tree: {node['label']}: {node['sessionCount']} chats")


def page(rig):
    """The chat that the Projects page opens for the channel: the code of scripts/projects.py."""
    spec = importlib.util.spec_from_file_location("projects", HERE.parent.parent / "scripts/projects.py")
    projects = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(projects)
    rows, warning = projects.pm_session_rows(rig.pm / "state.db")
    picked = projects.pm_session_pick(rows, {"discordChannel": PROJECT})
    names = {r["id"]: f"S{n}" for n, r in enumerate(rig.rows(rig.pm), 1)}
    print(f"   the Projects page opens: {names[picked['id']] if picked else None}, warning {warning}")


def compress(rig):
    print("twelve long messages")
    with contextlib.redirect_stdout(io.StringIO()):
        for _ in range(12):
            rig.send("no mention", PROJECT, "word " * 350)
    rig.command(PROJECT, "/compress", seconds=8)
    rig.send("after /compress", PROJECT)


def part_project():
    title("project 1: file the chat of a channel from a process outside the gateway")
    with Rig("project", plugin=["if-pm"]) as rig:
        project = rig.project()
        pwd = [ToolCall("terminal", {"command": "pwd"})]

        def folder_of_turn():
            body = rig.director.requests[f"m{rig.count}"][-1]
            print("   pwd in the chat: " + [Director._text(m) for m in body["messages"] if m["role"] == "tool"][-1])

        rig.send("no mention", PROJECT, script=pwd)
        folder_of_turn()
        rig.sessions()
        tree(rig)
        chat = rig.rows(rig.pm)[-1]["id"]
        file_chat(rig, chat, "p_unknown")
        file_chat(rig, chat, project)
        rig.sessions()
        tree(rig)
        before = rig.director.requests[f"m{rig.count}"][0]["messages"][0]
        rig.send("no mention, after the chat was filed", PROJECT, script=pwd)
        folder_of_turn()
        print("   the system prompt is the same: %s" % (rig.director.requests[f"m{rig.count}"][0]["messages"][0] == before))

        title("project 2: a compression in the same chat (the default), /new, and a thread")
        compress(rig)
        rig.sessions()
        rig.command(PROJECT, "/new")
        rig.send("after /new", PROJECT)
        rig.send("a mention", PROJECT, mention=True)
        rig.sessions()
        page(rig)

        title("project 3: the chats that are there, one of them archived: projects.py discord file-chats")
        rig.command(PROJECT, "/new")
        rig.send("after /new", PROJECT)
        rig.gateway.run_cli("-p", "if-pm", "spike-archive", rig.rows(rig.pm)[1]["id"])
        rig.sessions()
        rig.file_chats()
        rig.sessions()
        print("a second run")
        rig.file_chats()

        title("project 4: the hook on_session_start files each new chat")
        rig.command(PROJECT, "/new")
        rig.send("after /new", PROJECT)
        thread = rig.send("a mention", PROJECT, mention=True)["channel_id"]
        time.sleep(3)
        rig.sessions()
        rig.lines("issue-flow-channels:")
        tree(rig)

        title("project 5: a restart of the gateway, and a Hermes project that is gone")
        rig.gateway.stop()
        rig.file_chats()
        rig.restart()
        rig.send("no mention, after the restart", PROJECT)
        rig.send("no mention, in the thread, after the restart", thread)
        rig.register(hermesProject="p_unknown")
        rig.command(PROJECT, "/new")
        rig.send("after /new", PROJECT)
        time.sleep(3)
        rig.sessions()
        rig.lines("issue-flow-channels:")

    title("project 6: a compression that makes a new chat (compression.in_place off)")
    with Rig("project-rotate", plugin=["if-pm"], pm={"compression": {"in_place": False}}) as rig:
        rig.register(hermesProject=rig.project())
        compress(rig)
        time.sleep(2)
        rig.sessions()
        page(rig)

    title("project 7: the gateway has not loaded the route, and the plugin is only in the default home")
    with Rig("no-route", route=False, plugin=["default"]) as rig:
        project = rig.project()
        rig.send("no mention", PROJECT)
        rig.sessions()
        file_chat(rig, rig.rows(rig.home)[-1]["id"], project, profile="default")
        rig.file_chats()
        print("the route is written, and the gateway starts again")
        rig.configure(rig.home, gateway={"profile_routes": ROUTES})
        rig.restart()
        rig.send("no mention, after the restart", PROJECT)
        rig.sessions()


def running_gateways():
    """The processes of `gateway run`. run.sh gives the spike a process namespace of its own."""
    found = 0
    for entry in Path("/proc").iterdir():
        with contextlib.suppress(OSError):
            if entry.name.isdigit() and b"\0gateway\0run\0" in (entry / "cmdline").read_bytes():
                found += 1
    return found


# ---- the routes of a running gateway (contract 12.180) -------------------------------------------
def part_routes():
    title("routes: a running gateway with the plugin issue-flow-projects in the default home and in if-pm")
    rig = Rig("routes", {"free_response_channels": [PROJECT, FREE], "channel_prompts": {}}, route=False)
    for home in (rig.home, rig.pm):
        shutil.copytree(PROJECTS_PLUGIN, home / "plugins" / "issue-flow-projects",
                        ignore=shutil.ignore_patterns("__pycache__"))
        rig.configure(home, plugins={"enabled": ["issue-flow-projects"]})

    def use_routes():
        done = rig.gateway.run_cli("-p", "default", "issue-flow-use-routes")
        print(f"$ hermes issue-flow-use-routes: {done.stdout.strip()} [exit {done.returncode}]")

    with rig:
        rig.send("before the route", PROJECT)
        rig.configure(rig.home, gateway={"profile_routes": ROUTES})
        use_routes()
        rig.send("at once after the new route", PROJECT)
        # The routes of another profile must not replace the ones of the gateway (contract 12.199).
        done = rig.gateway.run_cli("-p", "if-pm", "issue-flow-use-routes")
        print(f"$ hermes -p if-pm issue-flow-use-routes: {done.stdout.strip()} [exit {done.returncode}]")
        rig.send("after the call of if-pm", PROJECT)
        rig.send("another channel", FREE)
        rig.configure(rig.home, gateway={"profile_routes": []})
        use_routes()
        rig.send("at once after the route is removed", PROJECT)
        rig.configure(rig.home, discord={"ignored_channels": [PROJECT]})
        rig.send("at once after the channel is ignored", PROJECT, seconds=8, mention=True)
        print(f"processes of `gateway run`: {running_gateways()}")
        rig.gateway.stop()
        print(f"the gateway is stopped. processes of `gateway run`: {running_gateways()}")
        use_routes()
        time.sleep(5)
        print(f"5 seconds later. processes of `gateway run`: {running_gateways()}")


class Page:
    """Requests to the page of the plugin issue-flow-projects in the running gateway."""

    # A route that answers with a constant text, and that starts no script.
    request = ("POST", "/projects/demo/owner", {"owner": "local"})

    def __init__(self, rig):
        self.rig = rig

    def environment(self):
        shim = SPIKE / "tools" / "hermes"
        shim.write_text(f'#!/bin/sh\nexec "{sys.executable}" -m hermes_cli.main "$@"\n', encoding="utf-8")
        shim.chmod(0o755)
        return {**hermetic_env(self.rig.root / "home"), "ISSUE_FLOW_HERMES_BIN": str(shim)}

    def over_rpc(self):
        method, path, body = self.request
        spec = importlib.util.spec_from_file_location("room_client", HERE.parent.parent / "scripts/room_client.py")
        client = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(client)
        with mock.patch.dict(os.environ, self.environment()), client.Session(str(self.rig.home)) as session:
            answer = session.call("plugin.issue-flow-projects.call", {"method": method, "path": path, "body": body})
        print(f"an RPC call of the page: {answer['status']} {answer['body']['detail']}")

    def over_http(self):
        method, path, body = self.request
        done = subprocess.run([sys.executable, "-m", "hermes_cli.main", "gateway", "tickets", "--serve"],
                              input=json.dumps({"id": 1, "purpose": "native-http"}) + "\n", env=self.environment(),
                              capture_output=True, text=True, timeout=60)
        lines = [json.loads(line) for line in done.stdout.splitlines()]
        origin = next(line["endpoint"]["api_origin"] for line in lines if line.get("type") == "hello")
        ticket = next(line["ticket"] for line in lines if line.get("id") == 1)
        request = urllib.request.Request(f"{origin}/api/plugins/issue-flow-projects{path}", method=method,
                                         data=json.dumps(body).encode(), headers={
                                             "Content-Type": "application/json", "X-Hermes-Gateway-Ticket": ticket})
        try:
            with urllib.request.urlopen(request, timeout=60) as response:
                status, text = response.status, response.read()
        except urllib.error.HTTPError as error:
            status, text = error.code, error.read()
        print(f"an HTTP request of the page: {status} {json.loads(text)['detail']}")


def part_reload():
    """Contract 12.181: the running gateway loads a changed page of the plugin, over the RPC and over HTTP."""
    title("reload: a running gateway with the plugin issue-flow-projects in the default home")
    rig = Rig("reload", {"free_response_channels": [PROJECT, FREE], "channel_prompts": {}})
    plugin = rig.home / "plugins" / "issue-flow-projects"
    shutil.copytree(PROJECTS_PLUGIN, plugin, ignore=shutil.ignore_patterns("__pycache__"))
    rig.configure(rig.home, plugins={"enabled": ["issue-flow-projects"]})
    over_rpc, over_http = Page(rig).over_rpc, Page(rig).over_http

    def connections():
        log = (rig.home / "logs" / "gateway.log").read_text(encoding="utf-8")
        print(f"gateway.log: discord connected {log.count('discord connected')} times, "
              f"discord disconnected {log.count('discord disconnected')} times")

    with rig:
        rig.send("before the change", PROJECT)      # the gateway takes calls now
        over_rpc()
        over_http()
        api = plugin / "dashboard" / "plugin_api.py"
        api.write_text(api.read_text(encoding="utf-8").replace("name another machine", "name another machine (new)"),
                       encoding="utf-8")
        print("the text in plugin_api.py is changed")
        over_http()
        done = rig.gateway.run_cli("-p", "default", "issue-flow-reload-plugins", str(rig.home), str(rig.pm))
        print(f"$ hermes issue-flow-reload-plugins <home> <home of if-pm>: {done.stdout.strip()} "
              f"[exit {done.returncode}]")
        over_rpc()
        over_http()
        time.sleep(40)                  # a reconcile of the platforms comes within this time
        rig.send("40 seconds later", FREE)
        connections()


# ---- plugins.isolation (contract 12.198) ---------------------------------------------------------
def part_isolation():
    """Each plugin of the product in a real gateway, with each of the two values of `plugins.isolation`."""
    for mode in ("in_process", "host"):
        title(f"isolation: each plugin with plugins.isolation: {mode}")
        one_isolation(mode)


def one_isolation(mode):
    rig = Rig(f"isolation-{mode}", plugin=["if-pm"], fast=True)
    root = HERE.parent.parent
    for home, name in ((rig.home, "issue-flow-projects"), (rig.pm, "issue-flow-oversight")):
        shutil.copytree(root / "plugins" / name, home / "plugins" / name, ignore=shutil.ignore_patterns("__pycache__"))
    checkout = rig.home / "plugins" / "issue-flow"
    (checkout / "scripts").mkdir(parents=True)
    for name in ("plugin.yaml", "__init__.py", "scripts/projects.py"):
        shutil.copy2(root / name, checkout / name)
    shutil.copy2(root / "scripts" / "projects.py", rig.home / "issue-flow" / "projects.py")
    rig.configure(rig.home, plugins={"isolation": mode, "enabled": ["issue-flow", "issue-flow-projects"]})
    rig.configure(rig.pm, plugins={
        "isolation": mode, "enabled": ["issue-flow-channels", "issue-flow-oversight"],
        "entries": {"issue-flow-oversight": {"settings": {"profile": "if-pm"}}}})

    def command(*argv):
        done = rig.gateway.run_cli(*argv)
        said = (done.stdout.strip() or done.stderr.strip()).splitlines()
        print(f"$ hermes {' '.join(argv[:3])} ...: {said[-1] if said else ''} [exit {done.returncode}]")

    with rig:
        print("-- issue-flow-channels")
        rig.register(hermesProject=rig.project())
        rig.send("no mention", PROJECT, seconds=60)
        rig.send("a mention", PROJECT, seconds=60, mention=True)
        time.sleep(3)
        rig.sessions()
        command("-p", "if-pm", "issue-flow-file-chat", rig.rows(rig.pm)[0]["id"], "p_unknown")

        print("-- issue-flow-projects")
        command("-p", "default", "issue-flow-use-routes")
        command("-p", "default", "issue-flow-reload-plugins", str(rig.home), str(rig.pm))
        for ask in (Page(rig).over_rpc, Page(rig).over_http):
            try:
                ask()
            except Exception as error:
                print(f"{ask.__name__}: {type(error).__name__}: {error}")

        print("-- issue-flow-oversight")
        rig.send("a call of the tool", PROJECT, seconds=60, script=[ToolCall("issue_flow_overview", {})])
        for message in rig.director.requests[f"m{rig.count}"][-1]["messages"]:
            if message["role"] == "tool":
                print("   the tool answered: " + Director._text(message)[:300])

        print("-- issue-flow")
        def state():
            found = list((rig.home / "plugin-data").glob("*/idle-tasks/apply.json"))
            return json.loads(found[0].read_text(encoding="utf-8")) if found else {}

        try:            # the gateway polls the idle tasks at its 60th look
            wait_until(lambda: state().get("run_count"), "the idle task", timeout=180)
            told = state()
            print(f"   the idle task: {told['last_status']}; {told['last_summary'] or told['last_error']}")
        except Exception as error:
            print(f"   the idle task did not run: {type(error).__name__}")

        print("-- what the log and `projects.py version` say")
        for home in (rig.home, rig.pm):
            text = (home / "logs" / "agent.log").read_text(encoding="utf-8")
            for line in sorted(set(re.findall(r"\S+: issue-flow-.* while plugins\.isolation .*", text))):
                print(f"   agent.log of {home.name}: {line}")
        done = subprocess.run([sys.executable, str(rig.home / "issue-flow" / "projects.py"), "version"],
                              env=Page(rig).environment(), capture_output=True, text=True, timeout=120)
        print("   version: " + (json.loads(done.stdout)["message"] if done.returncode == 0 else done.stderr))


print("Hermes: " + json.loads((Path(sys.modules["hermes_yaml"].__file__).parent / "install-stamp.json")
                              .read_text(encoding="utf-8"))["displayVersion"])
for part in sys.argv[2:]:
    globals()["part_" + part]()
