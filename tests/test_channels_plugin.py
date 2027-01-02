"""Tests for plugins/issue-flow-channels (contract sections 12.79 and 12.83).

The plugin is copied into a temporary Hermes home. The event, the message, the adapter and the gateway are small fakes
with the names of Hermes 1.1.0, so no test needs a Hermes installation. `spikes/project-channels/run.sh plugin project`
is the check against the real gateway.
"""

import argparse
import asyncio
import contextlib
import dataclasses
import enum
import importlib.util
import io
import json
import logging
import re
import shutil
import sqlite3
import sys
import tempfile
import threading
import unittest
from pathlib import Path
from types import SimpleNamespace as Fake
from typing import Any
from unittest import mock

PLUGIN = Path(__file__).resolve().parent.parent / "plugins" / "issue-flow-channels"
SKIP = {"action": "skip", "reason": "issue-flow: a thread was made for the mention"}
CHANNEL, SERVER, MESSAGE, THREAD = "1300", "1000", 7001, 9001
BOT, PERSON, ANNA, ROLE, OTHER_CHANNEL = 500000000000000001, 200000000000000002, 200000000000000003, 60000000000006, 1400
BOT_ROLE, OTHER_BOT = 60000000000007, 500000000000000009


def role(number, name, bot=None):
    """A role of discord.py. `tags` is None for most roles. The role that Discord manages for a bot has its id there."""
    return Fake(id=number, name=name, tags=None if bot is None else Fake(bot_id=bot))


EDITORS = role(ROLE, "editors")
OWN_ROLE = role(BOT_ROLE, "Hermes", bot=BOT)
Platform = enum.Enum("Platform", {"DISCORD": "discord", "TELEGRAM": "telegram"})
DISCORD = Platform.DISCORD
TOKEN = "the-token-of-the-bot"
PROJECT = {"slug": "widgets", "discordChannel": CHANNEL, "owner": "local"}
READ = "issue-flow-channels: projects.json cannot be read: "
NO_THREAD = "issue-flow-channels: no thread in the channel of widgets: "


class DiscordError(Exception):
    """An error of discord.py: its text has the text of Discord."""

    def __init__(self, status, code):
        super().__init__(f"{status} Forbidden (error code: {code}): token {TOKEN}")
        self.status, self.code = status, code


@dataclasses.dataclass
class Event:
    text: str
    source: Any
    raw_message: Any
    message_id: str = str(MESSAGE)
    media_urls: list = dataclasses.field(default_factory=lambda: ["/cache/a.png"])
    channel_prompt: str = "the prompt of the channel"

    def get_command(self):
        return self.text[1:].split()[0] if self.text.startswith("/") else None


class Message:
    """A message of discord.py. `calls` has each call that makes a thread."""

    def __init__(self, content="build the login page", names=(BOT,), kind="default", bot=False, webhook=None, error=None,
                 server=True, roles=(EDITORS,)):
        # Hermes takes the mention of the bot out of `content` before the hook runs.
        self.content, self.type, self.webhook_id = content, Fake(name=kind), webhook
        self.id, self.author = MESSAGE, Fake(id=PERSON, bot=bot, display_name="Olga")
        self.guild = Fake(id=int(SERVER), me=Fake(id=BOT, display_name="Hermes")) if server else None
        self.mentions = [Fake(id=number, display_name={BOT: "Hermes", ANNA: "Anna B"}[number]) for number in names]
        # discord.py puts only a role that the cache of the server has into this list. `@everyone` is not in it.
        self.role_mentions = list(roles)
        self.mention_everyone = "@everyone" in content
        self.calls, self.error = [], error

    async def create_thread(self, *args, **options):
        self.calls.append((args, options))
        if self.error:
            raise self.error
        return Fake(id=THREAD)


class Adapter:
    """`events` has what the gateway gets for an answer. `error` comes before the adapter takes the event."""

    def __init__(self, error=None, late_error=None, refuses=False):
        self.events, self.error, self.late_error, self.refuses = [], error, late_error, refuses

    def build_source(self, **fields):
        return Fake(platform=DISCORD, **fields)

    async def handle_message(self, event):
        event._gateway_accepted = False
        if self.error:
            raise self.error
        if self.refuses:
            return
        self.events.append(event)
        event._gateway_accepted = True
        if self.late_error:
            raise self.late_error


class Gateway:
    def __init__(self, adapter=None, allowed=True, error=None):
        self.adapters = {DISCORD: adapter or Adapter()}
        self.allowed, self.error, self.asked = allowed, error, []

    async def _authorize_source_prepared(self, source):
        self.asked.append(source)
        if self.error:
            raise self.error
        return self.allowed(source) if callable(self.allowed) else self.allowed


def source(**change):
    return Fake(**{**dict(platform=DISCORD, chat_id=CHANNEL, chat_name="Acme / #widgets", chat_type="group",
                          user_id=str(PERSON), user_name="Olga", thread_id=None, chat_topic="the topic", is_bot=False,
                          guild_id=SERVER, parent_chat_id=None, message_id=str(MESSAGE), role_authorized=False), **change})


class Base(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="issue-flow-channels-"))
        self.addCleanup(shutil.rmtree, self.tmp)
        self.home = self.tmp / "hermes"
        self.registry = self.home / "issue-flow" / "projects.json"
        self.registry.parent.mkdir(parents=True)
        self.bind(PROJECT)
        # The name of the profile says nothing to the plugin.
        self.plugin = self.load(self.home / "profiles" / "someone")
        self.lines = []
        handler = logging.Handler()
        handler.emit = lambda record: self.lines.append(record.getMessage())
        self.plugin.log.addHandler(handler)
        self.plugin.log.propagate = False
        self.addCleanup(self.plugin.log.removeHandler, handler)

    def load(self, home):
        folder = home / "plugins" / "issue-flow-channels"
        shutil.copytree(PLUGIN, folder, ignore=shutil.ignore_patterns("__pycache__"))
        spec = importlib.util.spec_from_file_location("issue_flow_channels_under_test", folder / "__init__.py")
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
        return module

    def bind(self, *projects):
        self.registry.write_text(json.dumps({"version": 1, "projects": list(projects)}), encoding="utf-8")

    def event(self, message=None, text=None, **change):
        message = message or Message()
        return Event(text=message.content if text is None else text, source=source(**change), raw_message=message)

    def hook(self, event, gateway):
        return asyncio.run(self.plugin.mention_starts_a_thread(event=event, gateway=gateway, session_store=None))

    def assert_as_today(self, event, gateway=None, lines=(), threads=0):
        """The hook returns nothing, so Hermes answers in the channel. The adapter gets no second event."""
        adapter = Adapter()
        gateway = gateway or Gateway(adapter)
        before = dataclasses.replace(event)
        self.assertIsNone(self.hook(event, gateway))
        self.assertEqual(before, event)
        self.assertEqual(threads, len(event.raw_message.calls))
        self.assertEqual([], adapter.events)
        self.assertEqual(list(lines), self.lines)
        self.assertNotIn(TOKEN, "\n".join(self.lines))

    def assert_thread(self, event, name="build the login page"):
        adapter = Adapter()
        self.assertEqual(SKIP, self.hook(event, Gateway(adapter)))
        self.assertEqual([((), {"name": name, "auto_archive_duration": 1440})], event.raw_message.calls)
        self.assertEqual(1, len(adapter.events))
        self.assertEqual([], self.lines)
        return adapter.events[0]


class Registration(Base):
    def test_registers_two_hooks_and_one_command_and_nothing_else(self):
        calls = []

        class Context:
            def __getattr__(self, name):
                return lambda *args, **options: calls.append((name, args, options))

        self.assertIsNone(self.plugin.register(Context()))
        self.assertEqual([("register_hook", ("pre_gateway_dispatch", self.plugin.mention_starts_a_thread), {}),
                          ("register_hook", ("on_session_start", self.plugin.new_chat_is_filed), {}),
                          ("register_cli_command", (
                              "issue-flow-file-chat", "File one chat under a Hermes project (issue-flow).",
                              self.plugin.file_chat_arguments, self.plugin.file_chat_command), {})], calls)

    def test_does_nothing_without_the_parts_of_hermes(self):
        self.assertIsNone(self.plugin.register(object()))

    def test_names_its_version_and_its_hooks(self):
        self.assertEqual(
            'name: issue-flow-channels\nversion: "0.4.0"\n'
            'description: "In a Discord channel of an issue-flow project, a message that names the bot starts a thread, '
            'and each new chat is filed under the Hermes project. It belongs in the PM profile."\n'
            'provides_hooks:\n  - pre_gateway_dispatch\n  - on_session_start\n',
            (PLUGIN / "plugin.yaml").read_text(encoding="utf-8"))


class HostMode(Base):
    """Contract 12.198: one warning when Hermes runs the plugins in a process of their own."""

    def lines_with(self, config, home=None):
        plugin = self.load(home) if home else self.plugin
        loaded = Fake(load_config_readonly=lambda: config)
        with mock.patch.dict(sys.modules, {"hermes_cli": Fake(config=loaded), "hermes_cli.config": loaded}), \
                self.assertLogs(plugin.log, "WARNING") as logged:
            plugin.log.warning("first")
            self.assertIsNone(plugin.register(object()))
        return [record.getMessage() for record in logged.records[1:]]

    def test_the_warning_names_the_profile_and_what_to_set(self):
        for mode, home, profile in (("host", None, "someone"), (" Host", self.tmp / "other", "default")):
            with self.subTest(mode=mode):
                self.assertEqual(self.lines_with({"plugins": {"isolation": mode}}, home), [
                    "issue-flow-channels makes no thread and files no chat while plugins.isolation is host: run "
                    f"`hermes -p {profile} config set plugins.isolation in_process` and restart the gateway."])

    def test_no_warning_in_the_other_cases(self):
        for config in ({"plugins": {"isolation": "in_process"}}, {"plugins": {"isolation": None}}, {"plugins": {}}, {}, None):
            with self.subTest(config=config):
                self.assertEqual(self.lines_with(config), [])


class AMention(Base):
    def test_makes_a_thread_and_gives_the_event_to_the_adapter(self):
        event, adapter = self.event(role_authorized=True), Adapter()
        gateway = Gateway(adapter)
        self.assertEqual({"action": "skip", "reason": "issue-flow: a thread was made for the mention"},
                         self.hook(event, gateway))
        self.assertEqual([((), {"name": "build the login page", "auto_archive_duration": 1440})], event.raw_message.calls)
        thread = dict(platform=DISCORD, chat_name="Acme / #widgets / build the login page", chat_type="thread",
                      user_id=str(PERSON), user_name="Olga", chat_topic="the topic", is_bot=False, guild_id="1000",
                      parent_chat_id="1300", message_id="7001", role_authorized=True, auto_thread_created=True,
                      auto_thread_initial_name="build the login page")
        # The check gets the channel, and then the thread, whose id is the one of the message.
        self.assertEqual([event.source, Fake(chat_id="7001", thread_id="7001", **thread)], gateway.asked)
        self.assertEqual([Event(
            text="build the login page", raw_message=event.raw_message, message_id="7001", media_urls=["/cache/a.png"],
            channel_prompt="the prompt of the channel", source=Fake(chat_id="9001", thread_id="9001", **thread))],
            adapter.events)
        self.assertEqual([], self.lines)

    def test_works_for_an_entry_without_an_owner(self):
        self.bind({"slug": "widgets", "discordChannel": CHANNEL})
        self.assert_thread(self.event())

    def test_works_when_the_plugin_is_in_the_default_home(self):
        self.plugin = self.load(self.home)
        self.assert_thread(self.event())

    def test_sees_a_new_binding_without_a_restart(self):
        self.bind()
        self.assert_as_today(self.event())
        self.bind(PROJECT)
        self.assert_thread(self.event())


class AMentionOfTheRoleOfTheBot(Base):
    def message(self, content=f"<@&{BOT_ROLE}> build the login page", **change):
        return Message(content, **{"names": (), "roles": (OWN_ROLE,), **change})

    def test_makes_one_thread_and_the_message_is_answered_there_once(self):
        answered = self.assert_thread(self.event(self.message()))
        self.assertEqual((str(THREAD), "thread", CHANNEL),
                         (answered.source.chat_id, answered.source.chat_type, answered.source.parent_chat_id))

    def test_makes_one_thread_for_a_message_with_both_mentions(self):
        self.assert_thread(self.event(self.message(f"<@{BOT}> <@&{BOT_ROLE}> build the login page", names=(BOT,))))

    def test_leaves_its_mention_out_of_the_thread_name(self):
        content = f"<@&{BOT_ROLE}> ask <@&{ROLE}> about <@&{BOT_ROLE}> the login page"
        self.assert_thread(self.event(self.message(content, roles=(OWN_ROLE, EDITORS))),
                           "ask @editors about the login page")

    def test_names_the_thread_conversation_when_only_the_mention_is_there(self):
        self.assert_thread(self.event(self.message(f"<@&{BOT_ROLE}>")), "Conversation")


class NoThread(Base):
    def test_no_mention(self):
        self.assert_as_today(self.event(Message(names=())))

    def test_a_mention_of_another_person(self):
        self.assert_as_today(self.event(Message(f"ask <@{ANNA}>", names=(ANNA,))))

    def test_a_reply(self):
        self.assert_as_today(self.event(Message(kind="reply")))

    def test_a_slash_command(self):
        self.assert_as_today(self.event(Message("/new")))

    def test_a_message_in_a_thread(self):
        self.assert_as_today(self.event(chat_type="thread", chat_id=str(THREAD), thread_id=str(THREAD),
                                        parent_chat_id=CHANNEL))

    def test_a_direct_message(self):
        self.assert_as_today(self.event(Message(server=False), chat_type="dm", guild_id=None))

    def test_a_bot(self):
        self.assert_as_today(self.event(Message(bot=True)))
        self.assert_as_today(self.event(is_bot=True))

    def test_a_webhook(self):
        self.assert_as_today(self.event(Message(webhook=4242)))

    def test_a_mention_of_a_role(self):
        self.assert_as_today(self.event(Message(f"<@&{ROLE}> hello", names=())))

    def test_a_mention_of_everyone(self):
        self.assert_as_today(self.event(Message("@everyone hello", names=(), roles=())))
        self.assert_as_today(self.event(Message("@here hello", names=(), roles=())))

    def test_a_role_with_the_name_of_the_bot(self):
        same_name = role(61, "Hermes")
        self.assert_as_today(self.event(Message("<@&61> hello", names=(), roles=(same_name,))))

    def test_the_role_of_another_bot(self):
        other = role(62, "Hermes", bot=OTHER_BOT)
        self.assert_as_today(self.event(Message("<@&62> hello", names=(), roles=(other,))))

    def test_a_role_that_the_cache_of_the_server_does_not_have(self):
        self.assert_as_today(self.event(Message(f"<@&{BOT_ROLE}> hello", names=(), roles=())))

    def test_a_reply_with_a_mention_of_the_role_of_the_bot(self):
        self.assert_as_today(self.event(Message(f"<@&{BOT_ROLE}> hello", names=(), roles=(OWN_ROLE,), kind="reply")))

    def test_a_message_in_a_thread_with_a_mention_of_the_role_of_the_bot(self):
        self.assert_as_today(self.event(Message(f"<@&{BOT_ROLE}> hello", names=(), roles=(OWN_ROLE,)),
                                        chat_type="thread", chat_id=str(THREAD), thread_id=str(THREAD),
                                        parent_chat_id=CHANNEL))

    def test_a_slash_command_with_a_mention_of_the_role_of_the_bot(self):
        self.assert_as_today(self.event(Message(f"/new <@&{BOT_ROLE}>", names=(), roles=(OWN_ROLE,))))

    def test_a_bot_that_mentions_the_role_of_the_bot(self):
        self.assert_as_today(self.event(Message(f"<@&{BOT_ROLE}> hello", names=(), roles=(OWN_ROLE,), bot=True)))

    def test_a_channel_without_a_project(self):
        self.assert_as_today(self.event(chat_id="1301"))
        self.bind({"slug": "widgets", "discordChannel": None})
        self.assert_as_today(self.event())

    def test_a_project_of_another_owner(self):
        self.bind({**PROJECT, "owner": "thebeast"})
        self.assert_as_today(self.event())

    def test_another_platform(self):
        self.assert_as_today(self.event(platform=Platform.TELEGRAM))

    def test_an_event_of_another_form(self):
        event = Event(text="hello", source=source(), raw_message=None)
        self.assertIsNone(self.hook(event, Gateway()))
        self.assertIsNone(self.hook(None, None))
        self.assertEqual([], self.lines)


class WhoMayUseTheBot(Base):
    def test_the_answer_no(self):
        # Only True is a yes.
        for answer in (False, None, "no", 1):
            with self.subTest(answer=answer):
                adapter, event = Adapter(), self.event()
                gateway = Gateway(adapter, allowed=answer)
                self.assert_as_today(event, gateway)
                self.assertEqual([event.source], gateway.asked)
                self.assertEqual([], adapter.events)

    def test_a_person_who_may_use_the_bot_only_in_the_channel(self):
        adapter = Adapter()
        self.assert_as_today(self.event(), Gateway(adapter, allowed=lambda source: source.chat_type == "group"),
                             [NO_THREAD + "the person may use the bot only in the channel"])
        self.assertEqual([], adapter.events)

    def test_a_check_that_raises(self):
        adapter = Adapter()
        self.assert_as_today(self.event(), Gateway(adapter, error=RuntimeError(TOKEN)),
                             [NO_THREAD + "the check of the person failed (RuntimeError)"])
        self.assertEqual([], adapter.events)

    def test_a_hermes_without_the_check(self):
        adapter = Adapter()
        self.assert_as_today(
            self.event(), Fake(adapters={DISCORD: adapter}),
            ["issue-flow-channels: this Hermes has no gateway._authorize_source_prepared; no thread is made"])
        self.assertEqual([], adapter.events)


class TheNameOfTheThread(Base):
    def assert_name(self, content, name, names=(BOT,)):
        self.assert_thread(self.event(Message(content, names)), name)

    def test_a_normal_text(self):
        self.assert_name("Please build the login page.", "Please build the login page.")

    def test_a_text_of_200_characters_is_cut_to_80(self):
        self.assert_name("abcdefghij" * 20, "abcdefghij" * 8)

    def test_a_cut_text_has_no_space_at_its_end(self):
        self.assert_name("a" * 79 + " " + "b" * 120, "a" * 79)

    def test_only_the_mention(self):
        self.assert_name("", "Conversation")
        self.assert_name(f"<@{BOT}> <@!{BOT}>", "Conversation")

    def test_line_breaks(self):
        self.assert_name("  the login page\n\nit is\t slow \r\n", "the login page it is slow")

    def test_a_text_that_names_another_person(self):
        self.assert_name(f"ask <@{ANNA}> and <@!{ANNA}> about it", "ask @Anna B and @Anna B about it", (BOT, ANNA))

    def test_the_mention_of_the_bot_inside_the_text(self):
        self.assert_name(f"can <@{BOT}> do it?", "can do it?")

    def test_no_id_of_a_role_a_channel_an_emoji_or_somebody_unknown(self):
        self.assert_name(f"<@&{ROLE}> <@&61> <@62> <#{OTHER_CHANNEL}> <:ship:63> <a:wave:64> </new:65>",
                         "@editors @unknown-role @unknown-user #channel :ship: :wave: /new")

    def test_no_id_of_a_link_to_a_channel_or_a_message(self):
        self.assert_name("see https://discord.com/channels/1000/1400/7001, <https://ptb.discord.com/channels/1000/1400> "
                         "and https://example.com/channels/1", "see #channel, #channel and https://example.com/channels/1")

    def test_the_text_of_an_attached_file_is_not_in_the_name(self):
        event = self.event(Message("read this"), text="[Content of notes.txt]:\nsecret\n\nread this")
        self.assertEqual("[Content of notes.txt]:\nsecret\n\nread this", self.assert_thread(event, "read this").text)


class WhenItDoesNotWork(Base):
    def assert_unreadable(self, reason):
        self.assert_as_today(self.event(), lines=[READ + reason])

    def test_a_broken_file(self):
        self.registry.write_text('{"projects": [\n{"token": "%s"' % TOKEN, encoding="utf-8")
        self.assert_unreadable("it is not JSON (line 2)")

    def test_an_empty_file(self):
        self.registry.write_text("", encoding="utf-8")
        self.assert_unreadable("it is not JSON (line 1)")

    def test_a_file_that_is_not_utf_8(self):
        self.registry.write_bytes(b"\xff\xfe")
        self.assert_unreadable("it is not UTF-8")

    def test_a_file_that_cannot_be_opened(self):
        self.registry.unlink()
        self.registry.mkdir()
        self.assert_unreadable("Is a directory")

    def test_a_file_without_a_list_of_projects(self):
        for text in ("[]", "{}", '{"projects": {}}', '{"projects": ["%s"]}' % TOKEN):
            with self.subTest(text=text):
                self.lines.clear()
                self.registry.write_text(text, encoding="utf-8")
                self.assert_unreadable("it has no list of projects")

    def test_a_missing_file_is_no_error(self):
        self.registry.unlink()
        self.assert_as_today(self.event())

    def test_a_message_without_a_mention_does_not_read_the_file(self):
        self.registry.write_text("", encoding="utf-8")
        self.assert_as_today(self.event(Message(names=())))

    def test_discord_refuses_the_thread(self):
        self.assert_as_today(self.event(Message(error=DiscordError(403, 50013))), threads=1,
                             lines=[NO_THREAD + "Discord answered with status 403 and code 50013"])

    def test_discord_cannot_be_reached(self):
        self.assert_as_today(self.event(Message(error=ConnectionError(TOKEN))), threads=1,
                             lines=[NO_THREAD + "ConnectionError"])

    def test_discord_does_not_answer(self):
        class Slow(Message):
            async def create_thread(self, *args, **options):
                await super().create_thread(*args, **options)
                await asyncio.sleep(60)

        self.assertEqual(30, self.plugin.SECONDS)
        self.plugin.SECONDS = 0.01
        self.assert_as_today(self.event(Slow()), threads=1,
                             lines=[NO_THREAD + "Discord did not answer in 0.01 seconds"])

    def test_a_gateway_without_an_adapter_for_discord(self):
        gateway = Gateway()
        gateway.adapters = {}
        self.assert_as_today(self.event(), gateway, [NO_THREAD + "the gateway has no adapter for Discord"])

    def test_a_hermes_without_a_part(self):
        async def check(_):
            return True

        whole = Adapter()
        cases = {"gateway.adapters": Fake(_authorize_source_prepared=check)}
        for name in ("build_source", "handle_message"):
            parts = {key: getattr(whole, key) for key in ("build_source", "handle_message") if key != name}
            cases["adapter." + name] = Fake(adapters={DISCORD: Fake(**parts)}, _authorize_source_prepared=check)
        for name, gateway in cases.items():
            with self.subTest(name=name):
                self.lines.clear()
                self.assert_as_today(self.event(), gateway,
                                     [f"issue-flow-channels: this Hermes has no {name}; no thread is made"])
                self.assertEqual([], whole.events)


class TheAdapterFailsAfterTheThread(Base):
    REASON = NO_THREAD + "the thread was made, but Hermes did not take the message"

    def test_the_channel_answers_when_the_adapter_did_not_take_the_event(self):
        adapter = Adapter(error=RuntimeError(TOKEN))
        self.assert_as_today(self.event(), Gateway(adapter), [self.REASON + " (RuntimeError)"], threads=1)
        self.assertEqual([], adapter.events)

    def test_the_channel_answers_when_the_adapter_refuses_the_event_without_an_error(self):
        adapter = Adapter(refuses=True)
        self.assert_as_today(self.event(), Gateway(adapter), [self.REASON], threads=1)
        self.assertEqual([], adapter.events)

    def test_no_thread_is_made_when_the_place_cannot_be_made(self):
        adapter = Adapter()
        adapter.build_source = lambda: None         # a later Hermes with other arguments
        self.assert_as_today(self.event(), Gateway(adapter), [NO_THREAD + "the check of the person failed (TypeError)"])
        self.assertEqual([], adapter.events)

    def test_an_adapter_without_a_mark_took_the_event_when_it_gives_no_error(self):
        class Plain(Adapter):
            async def handle_message(self, event):
                self.events.append(event)

        adapter = Plain()
        self.assertEqual(SKIP, self.hook(self.event(), Gateway(adapter)))
        self.assertEqual(1, len(adapter.events))

    def test_the_channel_does_not_answer_too_when_the_adapter_took_the_event(self):
        adapter = Adapter(late_error=RuntimeError(TOKEN))
        self.assertEqual(SKIP, self.hook(self.event(), Gateway(adapter)))
        self.assertEqual(1, len(adapter.events))
        self.assertEqual([], self.lines)


class RpcError(ValueError):
    """The error of a refused gateway call. Its text is a code of Hermes."""


RpcError.__name__ = "GatewayRPCError"
CHAT, HERMES_PROJECT = "20261226_120000_aaaaaaaa", "p_1a2b3c4d"
FILED = {**PROJECT, "hermesProject": HERMES_PROJECT}
NOT_FILED = "issue-flow-channels: a chat of widgets was not filed: "


class FilingBase(Base):
    """The gateway of these tests: `calls` has each call. A call writes state.db, as the real gateway does."""

    def setUp(self):
        super().setUp()
        self.bind(FILED)
        self.db = self.home / "profiles" / "someone" / "state.db"
        self.sql("CREATE TABLE sessions (id TEXT, runtime_revision INTEGER, project_id TEXT)")
        self.chat()
        self.calls, self.homes, self.before, self.error = [], [], [], None
        self.state, self.env = "ready", {}
        self.release = threading.Event()
        self.release.set()
        test = self

        class Client:
            async def rpc(self, method, **params):
                await asyncio.to_thread(test.release.wait, 10)
                test.calls.append((method, params))
                if test.before:
                    test.before.pop(0)()
                if test.error:
                    raise test.error
                revision, = test.sql("SELECT runtime_revision FROM sessions WHERE id = ?", params["session_id"])[0]
                if revision != params["expected_revision"]:
                    raise RpcError("revision_conflict")
                test.sql("UPDATE sessions SET project_id = ?, runtime_revision = runtime_revision + 1 WHERE id = ?",
                         params["payload"]["project_membership"]["project_id"], params["session_id"])

        @contextlib.asynccontextmanager
        async def connect_gateway(endpoint=None):
            self.assertEqual("the endpoint", endpoint)
            yield Client()

        def discover(home):
            self.homes.append(home)
            return Fake(state=self.state, endpoint="the endpoint" if self.state == "ready" else None)

        modules = {"gateway": Fake(), "hermes_cli": Fake(),
                   "gateway.session_context": Fake(get_session_env=lambda name: self.env.get(name, "")),
                   "hermes_cli.gateway_client": Fake(connect_gateway=connect_gateway),
                   "hermes_cli.gateway_runtime": Fake(discover_gateway_endpoint=discover,
                                                      attachable=lambda found: found.endpoint is not None)}
        patch = mock.patch.dict(sys.modules, modules)
        patch.start()
        self.addCleanup(patch.stop)

    def sql(self, text, *values):
        with contextlib.closing(sqlite3.connect(self.db)) as db, db:
            return db.execute(text, values).fetchall()

    def chat(self, revision=0, project=None):
        self.sql("DELETE FROM sessions")
        self.sql("INSERT INTO sessions VALUES (?, ?, ?)", CHAT, revision, project)

    def project(self):
        return self.sql("SELECT project_id FROM sessions")[0][0]

    def start(self, chat=CHANNEL, parent="", platform="discord"):
        """Run the hook as Hermes does, for a chat in the channel or in a thread of it."""
        self.env = {"HERMES_SESSION_CHAT_ID": chat, "HERMES_SESSION_PARENT_CHAT_ID": parent}
        self.assertIsNone(self.plugin.new_chat_is_filed(session_id=CHAT, model="m", platform=platform))

    def wait(self):
        for thread in threading.enumerate():
            if thread.name == "issue-flow-channels":
                thread.join(10)

    def assert_calls(self, *revisions):
        self.assertEqual([("session.mutate", {
            "session_id": CHAT, "request_id": params["request_id"], "expected_revision": revision, "operation": "sidebar",
            "payload": {"project_membership": {"state": "assigned", "project_id": HERMES_PROJECT}}})
            for revision, (_, params) in zip(revisions, self.calls, strict=True)], self.calls)
        ids = [params["request_id"] for _, params in self.calls]
        self.assertEqual(len(ids), len(set(ids)))
        self.assertTrue(all(re.fullmatch("[0-9a-f]{32}", one) for one in ids), ids)

    def assert_no_call(self, *lines, project=None, **place):
        self.start(**place)
        self.wait()
        self.assertEqual(([], project, list(lines)), (self.calls, self.project(), self.lines))


class ANewChatIsFiled(FilingBase):
    def test_a_chat_of_the_channel(self):
        self.start()
        self.wait()
        self.assert_calls(0)
        self.assertEqual((HERMES_PROJECT, []), (self.project(), self.lines))
        self.assertEqual([self.home / "profiles" / "someone"], self.homes)

    def test_a_chat_of_a_thread_of_the_channel(self):
        self.start(chat=str(THREAD), parent=CHANNEL)
        self.wait()
        self.assert_calls(0)
        self.assertEqual((HERMES_PROJECT, []), (self.project(), self.lines))

    def test_sends_the_number_of_the_last_change(self):
        self.chat(revision=4)
        self.start()
        self.wait()
        self.assert_calls(4)

    def test_calls_again_after_a_revision_conflict(self):
        self.before = [lambda: self.chat(revision=1)]
        self.start()
        self.wait()
        self.assert_calls(0, 1)
        self.assertEqual((HERMES_PROJECT, []), (self.project(), self.lines))

    def test_a_project_that_comes_before_the_call_stays(self):
        self.before = [lambda: self.chat(revision=1, project="p_other")]
        self.start()
        self.wait()
        self.assert_calls(0)
        self.assertEqual(("p_other", []), (self.project(), self.lines))

    def test_gives_up_after_five_conflicts(self):
        self.before = [lambda n=n: self.chat(revision=n) for n in range(1, 7)]
        self.start()
        self.wait()
        self.assert_calls(0, 1, 2, 3, 4)
        self.assertEqual((None, [NOT_FILED + "revision_conflict"]), (self.project(), self.lines))

    def test_returns_before_the_call_ends(self):
        self.release.clear()
        self.start()
        self.assertEqual(([], None), (self.calls, self.project()))
        self.release.set()
        self.wait()
        self.assert_calls(0)

    def test_sees_a_new_key_without_a_restart(self):
        self.bind(PROJECT)
        self.assert_no_call()
        self.bind(FILED)
        self.start()
        self.wait()
        self.assert_calls(0)


class ANewChatIsNotFiled(FilingBase):
    def test_another_platform(self):
        self.assert_no_call(platform="telegram")
        self.assert_no_call(platform="")

    def test_a_channel_without_a_project(self):
        self.assert_no_call(chat="1301")
        self.assert_no_call(chat=str(THREAD), parent="1301")

    def test_a_direct_message(self):
        self.bind({**FILED, "discordChannel": None}, {**FILED, "discordChannel": ""})
        self.assert_no_call(chat="1500")
        self.assert_no_call(chat="")

    def test_a_project_of_another_machine(self):
        self.bind({**FILED, "owner": "thebeast"})
        self.assert_no_call()

    def test_an_entry_without_hermes_project(self):
        for entry in (PROJECT, {**PROJECT, "hermesProject": None}):
            self.bind(entry)
            self.assert_no_call()

    def test_a_chat_that_has_a_project(self):
        for project in (HERMES_PROJECT, "p_other"):
            self.chat(revision=3, project=project)
            self.assert_no_call(project=project)

    def test_a_chat_that_a_person_took_out_of_each_project(self):
        self.chat(revision=3, project="")
        self.assert_no_call(project="")

    def test_a_broken_registry_gives_one_line(self):
        self.registry.write_text("{", encoding="utf-8")
        self.assert_no_call(READ + "it is not JSON (line 1)", chat=str(THREAD), parent=CHANNEL)


class TheFilingFails(FilingBase):
    def assert_line(self, reason, *revisions):
        self.start()
        self.wait()
        self.assert_calls(*revisions)
        self.assertEqual((None, [NOT_FILED + reason]), (self.project(), self.lines))

    def test_a_code_of_hermes(self):
        self.error = RpcError("invalid_project")
        self.assert_line("invalid_project", 0)

    def test_the_text_of_an_error_is_not_in_the_line(self):
        for error, name in ((RpcError(f"Token {TOKEN}"), "GatewayRPCError"), (ValueError(TOKEN), "ValueError"),
                            (ConnectionError(TOKEN), "ConnectionError")):
            with self.subTest(name=name):
                self.calls.clear()
                self.lines.clear()
                self.error = error
                self.assert_line(name, 0)

    def test_a_gateway_that_takes_no_call_is_not_started(self):
        self.state = "absent"
        self.assert_line("absent")

    def test_a_database_that_is_not_there(self):
        self.db.rename(self.db.with_name("moved"))
        self.start()
        self.wait()
        self.assertEqual(([], [NOT_FILED + "OperationalError"], False), (self.calls, self.lines, self.db.exists()))

    def test_a_hermes_without_the_client(self):
        with mock.patch.dict(sys.modules, {"hermes_cli.gateway_client": None}):
            self.assert_line("ModuleNotFoundError")

    def test_a_hermes_without_the_context(self):
        with mock.patch.dict(sys.modules, {"gateway.session_context": None}):
            self.assert_no_call("issue-flow-channels: a chat was not filed: ModuleNotFoundError")


class TheCommand(FilingBase):
    """`hermes issue-flow-file-chat <chat> <project>`."""

    def run_command(self, *argv):
        parser, out = argparse.ArgumentParser(), io.StringIO()
        self.plugin.file_chat_arguments(parser)
        code = 0
        with contextlib.redirect_stdout(out):
            try:
                self.plugin.file_chat_command(parser.parse_args(argv))
            except SystemExit as end:
                code = end.code
        self.assertEqual([], self.lines)
        return code, out.getvalue()

    def test_files_the_chat(self):
        self.assertEqual((0, '{"project": "p_1a2b3c4d", "filed": true}\n'), self.run_command(CHAT, HERMES_PROJECT))
        self.assert_calls(0)

    def test_leaves_a_chat_that_has_a_project(self):
        self.chat(project="p_other")
        self.assertEqual((0, '{"project": "p_other", "filed": false}\n'), self.run_command(CHAT, HERMES_PROJECT))
        self.assert_calls()

    def test_prints_the_code_of_a_failure(self):
        self.error = RpcError("invalid_project")
        self.assertEqual((1, '{"failed": "invalid_project"}\n'), self.run_command(CHAT, HERMES_PROJECT))
        self.error = ConnectionError(TOKEN)
        self.assertEqual((1, '{"failed": "ConnectionError"}\n'), self.run_command(CHAT, HERMES_PROJECT))


class Source(unittest.TestCase):
    def test_uses_only_the_standard_library_outside_of_a_call(self):
        text = (PLUGIN / "__init__.py").read_text(encoding="utf-8")
        self.assertEqual(["asyncio", "contextlib", "contextvars", "dataclasses", "json", "logging", "re", "sqlite3",
                          "threading", "urllib", "uuid", "pathlib"], re.findall(r"^(?:import|from) (\w+)", text, re.M))
        self.assertEqual(["hermes_cli.gateway_client", "hermes_cli.gateway_runtime", "gateway.session_context",
                          "hermes_cli.config"],
                         re.findall(r"^ +(?:import|from) ([\w.]+)", text, re.M))

    def test_reads_the_database_and_never_writes_it(self):
        text = (PLUGIN / "__init__.py").read_text(encoding="utf-8")
        self.assertEqual(["SELECT runtime_revision, project_id FROM sessions WHERE id = ?"],
                         re.findall(r'execute\("([^"]+)"', text))
        self.assertEqual((1, 1), (text.count("sqlite3.connect("), text.count('"?mode=ro"')))


if __name__ == "__main__":
    unittest.main()
