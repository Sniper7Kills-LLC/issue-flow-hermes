"""The two hooks of the spike (issue #152, contract 12.76). This is a proof, not the code of the product.

`bound.json` beside this file maps the id of a bound channel to the id of a Hermes project (or to null).
Each call writes a line into `calls.log` beside this file, with the home that the hook ran for.
"""

import asyncio
import dataclasses
import json
import threading
import uuid
from pathlib import Path

HERE = Path(__file__).parent


def bound():
    try:
        return json.loads((HERE / "bound.json").read_text(encoding="utf-8"))
    except FileNotFoundError:
        return {}


def note(text):
    from hermes_constants import get_hermes_home
    with open(HERE / "calls.log", "a", encoding="utf-8") as log:
        log.write("%s [home %s, thread %s]\n" % (text, Path(get_hermes_home()).name, threading.current_thread().name))


async def mention_makes_a_thread(event, gateway, **_):
    """Move a mention in a bound channel into a new thread. Each other message goes on as before."""
    source, message = event.source, event.raw_message
    note("pre_gateway_dispatch chat_type=%s text=%r" % (source.chat_type, event.text))
    if source.platform.value != "discord" or source.chat_type != "group" or source.chat_id not in bound():
        return None
    if message.guild.me not in message.mentions or message.type.name == "reply" or event.get_command():
        return None
    name = " ".join((event.text or "").split())[:80] or "Conversation"
    try:
        thread = await message.create_thread(name=name, auto_archive_duration=1440)
    except Exception as error:      # without the right to make a thread, the channel answers
        note("no thread: %s" % error)
        return None
    adapter = gateway.adapters[source.platform]
    moved = adapter.build_source(
        chat_id=str(thread.id), chat_name=f"{source.chat_name} / {name}", chat_type="thread", user_id=source.user_id,
        user_name=source.user_name, thread_id=str(thread.id), chat_topic=source.chat_topic, is_bot=source.is_bot,
        guild_id=source.guild_id, parent_chat_id=source.chat_id, message_id=source.message_id,
        role_authorized=source.role_authorized, auto_thread_created=True, auto_thread_initial_name=name)
    await adapter.handle_message(dataclasses.replace(event, source=moved))
    return {"action": "skip", "reason": "a thread was made for the mention"}


async def file_session(home, session_id, project):
    """File one chat under a project with the gateway method that the app uses."""
    from hermes_cli.gateway_client import connect_gateway
    from hermes_cli.gateway_runtime import discover_gateway_endpoint
    found = await asyncio.to_thread(discover_gateway_endpoint, home)
    async with connect_gateway(endpoint=found.endpoint) as client:
        revision = 0
        while True:
            try:
                return await client.rpc(
                    "session.mutate", session_id=session_id, request_id=uuid.uuid4().hex, expected_revision=revision,
                    operation="sidebar", payload={"project_membership": {"state": "assigned", "project_id": project}})
            except ValueError as error:
                fresh = (getattr(error, "data", None) or {}).get("revision")
                if str(error) != "revision_conflict" or fresh in (None, revision):
                    raise
                revision = fresh


def register(ctx):
    def new_session(session_id, platform="", **_):
        # The hook gets no channel, and `ctx.sessions.get` does not give one. The context of the turn has it.
        from gateway.session_context import get_session_env
        chat, parent = get_session_env("HERMES_SESSION_CHAT_ID"), get_session_env("HERMES_SESSION_PARENT_CHAT_ID")
        note("on_session_start platform=%s chat=%s parent=%s" % (platform, chat or None, parent or None))
        projects = bound()
        project = projects.get(chat) or projects.get(parent)
        if platform != "discord" or not project:
            return
        from hermes_constants import get_hermes_home
        home = Path(get_hermes_home())

        def run():
            try:
                result = asyncio.run(file_session(home, session_id, project))
            except Exception as error:
                result = "%s: %s" % (type(error).__name__, error)
            note("filed: %s" % (result,))
        threading.Thread(target=run, name="spike-file", daemon=True).start()     # the turn does not wait for it

    ctx.register_hook("pre_gateway_dispatch", mention_makes_a_thread)
    ctx.register_hook("on_session_start", new_session)
