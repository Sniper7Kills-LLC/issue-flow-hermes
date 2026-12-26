"""Tests for plugins/issue-flow-channels (contract section 12.79).

The plugin is copied into a temporary Hermes home. The event, the message, the adapter and the gateway are small fakes
with the names of Hermes 1.1.0, so no test needs a Hermes installation. `spikes/project-channels/run.sh plugin` is the
check against the real gateway.
"""

import asyncio
import dataclasses
import enum
import importlib.util
import json
import logging
import re
import shutil
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace as Fake
from typing import Any

PLUGIN = Path(__file__).resolve().parent.parent / "plugins" / "issue-flow-channels"
SKIP = {"action": "skip", "reason": "issue-flow: a thread was made for the mention"}
CHANNEL, SERVER, MESSAGE, THREAD = "1300", "1000", 7001, 9001
BOT, PERSON, ANNA, ROLE, OTHER_CHANNEL = 500000000000000001, 200000000000000002, 200000000000000003, 60000000000006, 1400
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
                 server=True):
        # Hermes takes the mention of the bot out of `content` before the hook runs.
        self.content, self.type, self.webhook_id = content, Fake(name=kind), webhook
        self.id, self.author = MESSAGE, Fake(id=PERSON, bot=bot, display_name="Olga")
        self.guild = Fake(id=int(SERVER), me=Fake(id=BOT, display_name="Hermes")) if server else None
        self.mentions = [Fake(id=number, display_name={BOT: "Hermes", ANNA: "Anna B"}[number]) for number in names]
        self.role_mentions = [Fake(id=ROLE, name="editors")]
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
    def test_registers_one_hook_and_nothing_else(self):
        calls = []

        class Context:
            def __getattr__(self, name):
                return lambda *args, **options: calls.append((name, args, options))

        self.assertIsNone(self.plugin.register(Context()))
        self.assertEqual([("register_hook", ("pre_gateway_dispatch", self.plugin.mention_starts_a_thread), {})], calls)

    def test_does_nothing_without_register_hook(self):
        self.assertIsNone(self.plugin.register(object()))

    def test_names_its_version_and_its_hook(self):
        self.assertEqual(
            'name: issue-flow-channels\nversion: "0.1.0"\n'
            'description: "In a Discord channel of an issue-flow project, a message that names the bot starts a thread. '
            'It belongs in the PM profile."\nprovides_hooks:\n  - pre_gateway_dispatch\n',
            (PLUGIN / "plugin.yaml").read_text(encoding="utf-8"))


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
        self.assert_as_today(self.event(Message("@everyone hello", names=())))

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


class Source(unittest.TestCase):
    def test_uses_only_the_standard_library(self):
        text = (PLUGIN / "__init__.py").read_text(encoding="utf-8")
        self.assertEqual(["asyncio", "dataclasses", "json", "logging", "re", "pathlib"],
                         re.findall(r"^\s*(?:import|from) (\w+)", text, re.M))


if __name__ == "__main__":
    unittest.main()
