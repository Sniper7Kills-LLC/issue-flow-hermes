"""Run the real gateway of Hermes against a fake Discord and a fake model (issue #152, contract 12.76).

`run.sh` starts this file. The gateway is `python -m hermes_cli.main gateway run` with the real Discord adapter and
the real discord.py. The fake Discord, the fake model and the class that starts the gateway come from the tests of
Hermes (`tests/fakes`, `tests/e2e/core/platforms`). All of them listen on 127.0.0.1. All ids and texts are made up.
"""

import asyncio
import json
import os
import shutil
import sqlite3
import subprocess
import sys
import time
from pathlib import Path

LIVE = Path("/home/hermes")
SPIKE = Path(sys.argv[1]).resolve()
for place in (SPIKE, Path(os.environ["HOME"]).resolve(), Path(os.environ["HERMES_HOME"]).resolve()):
    if place == LIVE or LIVE in place.parents:
        sys.exit(f"probe.py: {place} is below {LIVE}. Hermes did not run.")
if sorted(line.split(":")[0].strip() for line in Path("/proc/net/dev").read_text().splitlines()[2:]) != ["lo"]:
    sys.exit("probe.py: this process has a network. Start it with run.sh. Hermes did not run.")

import hermes_yaml as yaml                                                       # noqa: E402
from tests.e2e.core.platforms._helpers import Director, GatewayUnderTest, wait_until     # noqa: E402
from tests.fakes.fake_llm_provider import FakeLLMServer, Text, ToolCall, write_hermes_home      # noqa: E402
from tests.fakes.platforms import discord_standin                                # noqa: E402

HERE = Path(__file__).resolve().parent
SHIM = Path(discord_standin.__file__).resolve().parent / "discord_shim"
BOT, GUILD = discord_standin.BOT_ID, discord_standin.GUILD_ID
USER = "200000000000000111"
PROJECT, FREE, NORMAL = "1300000000000000010", "1300000000000000020", "1300000000000000030"
NAMES = {PROJECT: "#project", FREE: "#free", NORMAL: "#normal"}
PROMPT = "PROMPT OF THE PROJECT CHANNEL"


def title(text):
    print(f"\n== {text}", flush=True)


class Rig:
    """One gateway with one configuration, in a home of its own."""

    def __init__(self, name, discord=None, plugin=None, route=True, batch="0"):
        self.root = SPIKE / name
        self.home = self.root / "home" / ".hermes"
        self.pm = self.home / "profiles" / "if-pm"
        self.discord = discord_standin.DiscordStandin()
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
                  "gateway": {"multiplex_profiles": True, "profile_routes": [
                      {"name": "project", "platform": "discord", "guild_id": GUILD, "chat_id": PROJECT,
                       "profile": "if-pm"}] if route else []}}
        env = {"DISCORD_BOT_TOKEN": self.discord.token, "DISCORD_ALLOWED_USERS": USER,
               "DISCORD_COMMAND_SYNC_POLICY": "bulk", "DISCORD_TEXT_BATCH_DELAY_SECONDS": batch,
               "DISCORD_TEXT_BATCH_SPLIT_DELAY_SECONDS": batch,
               "HERMES_STANDIN_DISCORD_API": self.discord.api_base,
               "HERMES_STANDIN_DISCORD_GATEWAY": self.discord.gateway_url, "PYTHONPATH_PREPEND": str(SHIM)}
        self.gateway = GatewayUnderTest(self.root, llm_base_url=self.model.base_url, config=config, env=env,
                                        ready=lambda: bool(self.discord.sessions()
                                                           and self.discord.calls_of("bulk_commands")))
        write_hermes_home(self.pm, self.model.base_url)
        (self.home / "SOUL.md").write_text("SOUL OF default\n", encoding="utf-8")
        (self.pm / "SOUL.md").write_text("SOUL OF if-pm\n", encoding="utf-8")
        for home in plugin or ():
            self.add_plugin(self.home if home == "default" else self.pm)

    def add_plugin(self, home):
        folder = home / "plugins" / "spike-channels"
        shutil.copytree(HERE / "channels-plugin", folder)
        (folder / "bound.json").write_text(json.dumps({PROJECT: None}), encoding="utf-8")
        config = yaml.safe_load((home / "config.yaml").read_text(encoding="utf-8"))
        config["plugins"] = {"enabled": ["spike-channels"]}
        (home / "config.yaml").write_text(yaml.safe_dump(config, sort_keys=False), encoding="utf-8")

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

    def post(self, channel, text, mention=False, reply_to=None, ping=False):
        """One message of a person. `ping`: a reply that notifies the bot, without its name in the text."""
        body = self.discord.inbound_message(channel, USER, (f"<@{BOT}> " if mention else "") + text,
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
        tokens = [t for u in users for t in __import__("re").findall(r"\[in:(m\d+)\]", u)]
        return f"profile {soul}; channel prompt {'yes' if PROMPT in everything else 'no'}; messages of the person {tokens}"

    # ---- what is stored --------------------------------------------------------------------------
    def rows(self, home, columns="id, chat_id, chat_type, project_id, cwd, end_reason, parent_session_id"):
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
                      f"end {r['end_reason']}{parent}")

    def calls(self, home):
        log = home / "plugins" / "spike-channels" / "calls.log"
        return log.read_text(encoding="utf-8").splitlines() if log.exists() else []

    def hermes(self, *args, profile=None):
        argv = (["-p", profile] if profile else []) + list(args)
        done = self.gateway.run_cli(*argv)
        print("$ hermes " + " ".join(argv))
        print((done.stdout + done.stderr).strip() + f"\n[exit {done.returncode}]")
        return done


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
        print("   calls in the default home: %s" % rig.calls(rig.home))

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
        print("   " + rig.calls(rig.pm)[-1])

    title("plugin 5: two messages of one person inside the time in which Hermes joins texts (0.3 seconds)")
    with Rig("plugin-batch", plugin=["if-pm"], batch="0.3") as rig:
        for order in (("no mention first", False), ("the mention first", True)):
            rig.count += 2
            one, two = f"m{rig.count - 1}", f"m{rig.count}"
            before = set(rig.discord.channels)
            rig.post(PROJECT, f"text [in:{one}]", mention=order[1])
            rig.post(PROJECT, f"text [in:{two}]", mention=not order[1])
            wait_until(lambda: rig.director.requests.get(two), "the joined turn", timeout=20)
            time.sleep(2)
            print(f"{order[0]}: new threads: {len(set(rig.discord.channels) - before)}")
            print("   the model got: " + rig.seen(rig.director.requests[two][-1]))


# ---- question 5 to 9: the project -------------------------------------------------------------------
def file_chat(rig, home, session_id, project):
    """File a chat from a process outside the gateway: the gateway method `session.mutate`."""
    code = ("import asyncio,json,sys;from pathlib import Path;sys.path.insert(0,sys.argv[1]);"
            "import importlib.util as u;s=u.spec_from_file_location('p',sys.argv[1]+'/channels-plugin/__init__.py');"
            "m=u.module_from_spec(s);s.loader.exec_module(m);"
            "print(json.dumps(asyncio.run(m.file_session(Path(sys.argv[2]),sys.argv[3],sys.argv[4]))))")
    done = subprocess.run([sys.executable, "-c", code, str(HERE), str(home), session_id, project], text=True,
                          capture_output=True, timeout=60, env=dict(os.environ, HERMES_HOME=str(home)))
    print(f"session.mutate sidebar project_membership {project}: "
          + (done.stdout.strip() or (done.stderr.strip().splitlines() or ["?"])[-1]).replace(session_id, "<chat>"))


def tree(rig):
    """What the project list of the app gets: the gateway method `projects.tree`."""
    code = ("import asyncio,json,os;from pathlib import Path\n"
            "from hermes_cli.gateway_client import connect_gateway\n"
            "from hermes_cli.gateway_runtime import discover_gateway_endpoint\n"
            "async def main():\n"
            "    end=discover_gateway_endpoint(Path(os.environ['HERMES_HOME'])).endpoint\n"
            "    async with connect_gateway(endpoint=end) as c:\n"
            "        print(json.dumps(await c.rpc('projects.tree', preview_limit=10)))\n"
            "asyncio.run(main())\n")
    done = subprocess.run([sys.executable, "-c", code], text=True, capture_output=True, timeout=60,
                          env=dict(os.environ, HERMES_HOME=str(rig.pm)))
    if done.returncode:
        print("projects.tree: " + done.stderr.strip().splitlines()[-1])
        return
    for node in json.loads(done.stdout).get("projects", []):
        count = node.get("sessionCount", node.get("session_count"))
        print(f"projects.tree: {node.get('label') or node.get('name')}: {count} chats, "
              f"sources {[s.get('source') for s in node.get('previewSessions') or node.get('preview_sessions') or []]}")


def part_project():
    title("project 1: file the chat of a channel from a process outside the gateway")
    folder = SPIKE / "repository"
    folder.mkdir()
    with Rig("project", plugin=["if-pm"]) as rig:
        rig.hermes("project", "create", "Demo", str(folder), "--slug", "demo", profile="if-pm")
        project = next(w[1:-1] for w in rig.hermes("project", "show", "demo", profile="if-pm").stdout.split()
                       if w.startswith("["))
        pwd = [ToolCall("terminal", {"command": "pwd"})]

        def folder_of_turn():
            body = rig.director.requests[f"m{rig.count}"][-1]
            print("   pwd in the chat: " + [Director._text(m) for m in body["messages"] if m["role"] == "tool"][-1])

        rig.send("no mention", PROJECT, script=pwd)
        folder_of_turn()
        rig.sessions()
        tree(rig)
        chat = rig.rows(rig.pm)[-1]["id"]
        file_chat(rig, rig.pm, chat, "p_unknown")
        file_chat(rig, rig.pm, chat, project)
        rig.sessions()
        tree(rig)
        before = rig.director.requests[f"m{rig.count}"][0]["messages"][0]
        rig.send("no mention, after the chat was filed", PROJECT, script=pwd)
        folder_of_turn()
        print("   the system prompt is the same: %s" % (rig.director.requests[f"m{rig.count}"][0]["messages"][0] == before))

        title("project 2: a compression, /new, and a thread")
        for _ in range(4):
            rig.send("no mention", PROJECT, "word " * 200)
        rig.post(PROJECT, "/compress")
        time.sleep(6)
        rig.send("after /compress", PROJECT)
        rig.sessions()
        rig.post(PROJECT, "/new")
        time.sleep(3)
        rig.send("after /new", PROJECT)
        rig.send("a mention", PROJECT, mention=True)
        rig.sessions()

        title("project 3: the hook on_session_start files each new chat")
        (rig.pm / "plugins/spike-channels/bound.json").write_text(json.dumps({PROJECT: project}), encoding="utf-8")
        rig.post(PROJECT, "/new")
        time.sleep(3)
        rig.send("after /new", PROJECT)
        rig.send("a mention", PROJECT, mention=True)
        time.sleep(2)
        rig.sessions()
        for line in rig.calls(rig.pm)[-6:]:
            print("   " + line)
        tree(rig)

        title("project 4: a restart of the gateway")
        rig.gateway.stop()
        rig.discord.calls.clear()
        rig.gateway.start()
        rig.send("no mention, after the restart", PROJECT)
        rig.sessions()

    title("project 5: the gateway has not loaded the route")
    with Rig("no-route", route=False) as rig:
        rig.hermes("project", "create", "Demo", str(folder), "--slug", "demo", profile="if-pm")
        project = next(w[1:-1] for w in rig.hermes("project", "show", "demo", profile="if-pm").stdout.split()
                       if w.startswith("["))
        rig.send("no mention", PROJECT)
        rig.sessions()
        file_chat(rig, rig.home, rig.rows(rig.home)[-1]["id"], project)


print("Hermes: " + json.loads((Path(sys.modules["hermes_yaml"].__file__).parent / "install-stamp.json")
                              .read_text(encoding="utf-8"))["displayVersion"])
for part in sys.argv[2:]:
    globals()["part_" + part]()
