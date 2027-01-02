"""issue-flow-channels: two hooks and a command for the Discord channels of the projects.

A mention of the bot or of its role starts a thread (contract 12.79, 12.105). The hook `pre_gateway_dispatch` sees each
message before Hermes checks who may use the bot. So the hook asks that check itself before it makes a thread. In each
other case it returns nothing, and Hermes answers as it does without the plugin.

A new chat is filed under the Hermes project of the channel (contract 12.83). The hook `on_session_start` does it for a
new chat, and the command `hermes issue-flow-file-chat` for one that is there. The gateway writes, never the plugin.

The plugin belongs in the home of the PM profile. The hooks of another home do not see these messages (contract 12.76).
"""

import asyncio
import contextlib
import contextvars
import dataclasses
import json
import logging
import re
import sqlite3
import threading
import urllib.parse
import uuid
from pathlib import Path

NAME = "issue-flow-channels"
LENGTH = 80             # characters of a thread name; Discord takes at most 100
ARCHIVE = 1440          # minutes without a message, as Hermes sets it for its own threads
SECONDS = 30            # Hermes sets no limit for this hook, and discord.py waits as long as a rate limit lasts
SKIP = {"action": "skip", "reason": "issue-flow: a thread was made for the mention"}
TRIES = 5               # another change of the chat can come between the look and the call
CODE = re.compile(r"[a-z][a-z_]{0,79}")
MARKUP = re.compile(r"<(@[!&]?|#)(\d+)>|<a?(:\w+:)\d+>|<(/[^:<>]+):\d+>")
LINK = re.compile(r"<?https?://(?:\w+\.)?discord(?:app)?\.com/channels/[\w@/]+>?")     # a channel or a message, by its ids
HOST_MODE = ("issue-flow-channels makes no thread and files no chat while plugins.isolation is host: run "
             "`hermes -p %s config set plugins.isolation in_process` and restart the gateway.")

log = logging.getLogger(__name__)       # Hermes loads a plugin below `hermes_plugins`, which gateway.log takes


# ---- the projects ----------------------------------------------------------------------------

def own_home():
    """The Hermes home that has this plugin in its folder `plugins`."""
    return Path(__file__).absolute().parents[2]


def default_home():
    """The Hermes home that has the profiles. The plugin is in `<home>/plugins/` or in `<home>/profiles/<name>/plugins/`."""
    home = own_home()
    return home.parent.parent if home.parent.name == "profiles" else home


def project_of(*channels):
    """The entry of the project that this machine owns and that has one of the channels, or None.

    It reads projects.json for each call, so a new binding needs no restart. A file that cannot be read gives one line
    in the log.
    """
    try:
        data = json.loads((default_home() / "issue-flow" / "projects.json").read_text(encoding="utf-8"))
    except FileNotFoundError:
        return None
    except json.JSONDecodeError as error:
        return unreadable(f"it is not JSON (line {error.lineno})")
    except UnicodeDecodeError:
        return unreadable("it is not UTF-8")
    except Exception as error:
        return unreadable(getattr(error, "strerror", None) or type(error).__name__)
    projects = data.get("projects") if isinstance(data, dict) else None
    if not isinstance(projects, list) or not all(isinstance(entry, dict) for entry in projects):
        return unreadable("it has no list of projects")
    for entry in projects:
        if entry.get("discordChannel") in channels and (entry.get("owner") or "local") == "local":
            return entry
    return None


def unreadable(reason):
    log.warning("%s: projects.json cannot be read: %s", NAME, reason)


# ---- the message -----------------------------------------------------------------------------

def names_the_bot(event):
    """True for a message of a person in a channel of a Discord server that names the bot and is no reply or command."""
    source, message = event.source, event.raw_message
    if source.platform.value != "discord" or source.chat_type != "group" or source.thread_id or not message.guild:
        return False
    if source.is_bot or message.author.bot or message.webhook_id is not None:
        return False
    if message.type.name == "reply" or event.get_command():
        return False
    # `mentions` has only persons and bots. A mention of a role is in `role_mentions`.
    return message.guild.me.id in [named.id for named in message.mentions] or bool(roles_of_the_bot(message))


def roles_of_the_bot(message):
    """The ids of the mentioned roles that Discord manages for this bot.

    The list after `@` shows this role and the bot with one name. Only the bot id in the tags of a role names this bot.
    """
    bot = message.guild.me.id
    return [role.id for role in message.role_mentions if role.tags is not None and role.tags.bot_id == bot]


def thread_name(message):
    """The text of the message without the mention of the bot or its role, on one line, as Discord shows it."""
    bot, own = message.guild.me.id, roles_of_the_bot(message)

    def shown(match):
        kind, number, emoji, command = match.groups()
        if emoji or command:
            return emoji or command
        if kind == "#":
            return "#channel"           # not each reader may see that channel, and its name can be another project
        if kind == "@&":
            if int(number) in own:
                return " "
            return "@" + next((role.name for role in message.role_mentions if role.id == int(number)), "unknown-role")
        if int(number) == bot:
            return " "
        return "@" + next((user.display_name for user in message.mentions if user.id == int(number)), "unknown-user")

    text = MARKUP.sub(shown, LINK.sub("#channel", message.content or ""))
    # Discord removes a space at the end. Hermes gives the thread its title only while the name is the one it knows.
    return " ".join(text.split())[:LENGTH].rstrip() or "Conversation"


# ---- the thread ------------------------------------------------------------------------------

def reason_of(error):
    """What the log says about an error. The text of an error can hold a token or an address, so it is left out."""
    status, code = getattr(error, "status", None), getattr(error, "code", None)
    if isinstance(status, int) and isinstance(code, int):
        return f"Discord answered with status {status} and code {code}"
    return type(error).__name__


def missing_part(gateway, adapter):
    """The name of a part of Hermes that the hook needs and that is not there, or None."""
    for name, owner in (("gateway._authorize_source_prepared", gateway), ("adapter.build_source", adapter),
                        ("adapter.handle_message", adapter)):
        if not callable(getattr(owner, name.split(".")[1], None)):
            return name
    return None


async def mention_starts_a_thread(event=None, gateway=None, **_):
    """The hook `pre_gateway_dispatch`. It returns SKIP only when the adapter took the message for the thread."""
    try:
        if not names_the_bot(event):
            return None
        source, message, name = event.source, event.raw_message, thread_name(event.raw_message)
    except Exception:           # an event of another form is not a message of a person in a channel
        return None
    entry = project_of(source.chat_id)
    if entry is None:
        return None

    def no_thread(reason):
        log.warning("%s: no thread in the channel of %s: %s", NAME, entry.get("slug"), reason)

    adapters = getattr(gateway, "adapters", None)
    if not isinstance(adapters, dict):
        log.warning("%s: this Hermes has no %s; no thread is made", NAME, "gateway.adapters")
        return None
    adapter = adapters.get(source.platform)
    if adapter is None:
        return no_thread("the gateway has no adapter for Discord")
    missing = missing_part(gateway, adapter)
    if missing:
        log.warning("%s: this Hermes has no %s; no thread is made", NAME, missing)
        return None

    def place(thread):
        return adapter.build_source(
            chat_id=str(thread), chat_name=f"{source.chat_name} / {name}", chat_type="thread",
            user_id=source.user_id, user_name=source.user_name, thread_id=str(thread), chat_topic=source.chat_topic,
            is_bot=source.is_bot, guild_id=source.guild_id, parent_chat_id=source.chat_id, message_id=source.message_id,
            role_authorized=source.role_authorized, auto_thread_created=True, auto_thread_initial_name=name)

    try:
        if await gateway._authorize_source_prepared(source) is not True:
            return None         # Hermes refuses the person itself, and its log says so
        # Hermes asks again for the event in the thread. A right that is only for the channel does not count there.
        # Discord gives the thread the id of the message.
        if await gateway._authorize_source_prepared(place(message.id)) is not True:
            return no_thread("the person may use the bot only in the channel")
    except Exception as error:
        return no_thread(f"the check of the person failed ({reason_of(error)})")

    try:
        thread = await asyncio.wait_for(message.create_thread(name=name, auto_archive_duration=ARCHIVE), SECONDS)
    except asyncio.TimeoutError:
        return no_thread(f"Discord did not answer in {SECONDS} seconds")
    except Exception as error:
        return no_thread(reason_of(error))

    # The adapter marks an event that it took. It can also refuse one without an error, for example while the gateway
    # stops. The channel answers only an event that was not taken: no message is lost, and none is answered twice.
    moved, failed = None, None
    try:
        moved = dataclasses.replace(event, source=place(thread.id))
        await adapter.handle_message(moved)
    except Exception as error:
        failed = f" ({reason_of(error)})"
    taken = getattr(moved, "_gateway_accepted", failed is None)
    if taken is not True:
        return no_thread("the thread was made, but Hermes did not take the message" + (failed or ""))
    return dict(SKIP)


# ---- the Hermes project of a chat ------------------------------------------------------------

class GatewayState(Exception):
    """The gateway takes no call now. The text is the state that Hermes names, for example `absent`."""


def code_of(error):
    """What a line says about an error: a code of Hermes, or the name of the class. Never the text of another error."""
    if type(error).__name__ in ("GatewayRPCError", "GatewayState") and CODE.fullmatch(str(error)):
        return str(error)
    return type(error).__name__


def stored(chat):
    """(number of the last change, project) of a chat, as the gateway stored them.

    No gateway method gives the project of a chat of Discord, so this reads state.db, read-only. The project is None
    when the chat has none. It is an empty text when a person took the chat out of each project. A chat that is not
    there gives (0, None), and then the gateway refuses the call.
    """
    uri = "file:" + urllib.parse.quote(str(own_home() / "state.db")) + "?mode=ro"
    with contextlib.closing(sqlite3.connect(uri, uri=True, timeout=5)) as db:
        return db.execute("SELECT runtime_revision, project_id FROM sessions WHERE id = ?", (chat,)).fetchone() or (0, None)


async def file_chat(chat, project):
    """File a chat that has no project. Returns (the project that the chat has now, True when this call filed it).

    The gateway takes the call only with the number of the last change. So a project that a person sets between the look
    and the call stays: the gateway answers `revision_conflict`, and the next look sees that project.
    """
    from hermes_cli.gateway_client import connect_gateway
    from hermes_cli.gateway_runtime import attachable, discover_gateway_endpoint
    found = await asyncio.to_thread(discover_gateway_endpoint, own_home())
    if not attachable(found):           # without an endpoint, connect_gateway starts a gateway
        raise GatewayState(found.state)
    async with connect_gateway(endpoint=found.endpoint) as client:
        for left in reversed(range(TRIES)):
            revision, current = stored(chat)
            if current is not None:
                return current, False
            try:
                await client.rpc("session.mutate", session_id=chat, request_id=uuid.uuid4().hex,
                                 expected_revision=revision, operation="sidebar",
                                 payload={"project_membership": {"state": "assigned", "project_id": project}})
                return project, True
            except ValueError as error:
                if str(error) != "revision_conflict" or not left:
                    raise


def new_chat_is_filed(session_id=None, platform="", **_):
    """The hook `on_session_start`. The filing runs in a thread of its own, so the answer does not wait for it."""
    try:
        if platform != "discord" or not session_id:
            return
        # Hermes gives the hook no channel. The context of the turn has it.
        from gateway.session_context import get_session_env
        places = [get_session_env(name) for name in ("HERMES_SESSION_CHAT_ID", "HERMES_SESSION_PARENT_CHAT_ID")]
        entry = project_of(*filter(None, places))
        if entry is None or not entry.get("hermesProject"):
            return
        # The context names the profile, so the line comes into the log of that profile.
        threading.Thread(target=contextvars.copy_context().run, args=(file_new_chat, session_id, entry),
                         name=NAME, daemon=True).start()
    except Exception as error:
        log.warning("%s: a chat was not filed: %s", NAME, code_of(error))


def file_new_chat(chat, entry):
    try:
        asyncio.run(file_chat(chat, entry["hermesProject"]))
    except Exception as error:
        log.warning("%s: a chat of %s was not filed: %s", NAME, entry.get("slug"), code_of(error))


def file_chat_arguments(parser):
    parser.add_argument("chat", help="the id of the chat")
    parser.add_argument("project", help="the id of the Hermes project (p_...)")


def file_chat_command(args):
    """`hermes issue-flow-file-chat <chat> <project>`, for `projects.py discord file-chats`. It prints one JSON line."""
    try:
        project, filed = asyncio.run(file_chat(args.chat, args.project))
    except Exception as error:
        print(json.dumps({"failed": code_of(error)}))
        raise SystemExit(1)
    print(json.dumps({"project": project, "filed": filed}))


def warn_of_host():
    """One warning when Hermes runs the plugins in a process of their own (contract 12.198).

    The hook then gets no live gateway and no message of Discord, and Hermes takes no command of the plugin. A mention
    would fail without a word. `projects.py version` has the same sentence.
    """
    try:
        from hermes_cli.config import load_config_readonly
        mode = load_config_readonly()["plugins"]["isolation"]
    except Exception:           # a Hermes without the setting loads each plugin into itself
        return
    if str(mode).strip().lower() == "host":
        home = own_home()
        log.warning(HOST_MODE, home.name if home.parent.name == "profiles" else "default")


def register(ctx):
    warn_of_host()
    hook, command = getattr(ctx, "register_hook", None), getattr(ctx, "register_cli_command", None)
    if callable(hook):
        hook("pre_gateway_dispatch", mention_starts_a_thread)
        hook("on_session_start", new_chat_is_filed)
    if callable(command):
        command("issue-flow-file-chat", "File one chat under a Hermes project (issue-flow).", file_chat_arguments,
                file_chat_command)
