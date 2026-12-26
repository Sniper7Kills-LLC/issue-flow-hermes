"""One hook and two commands of the spike (issue #152, contract 12.76). This is a proof, not the product.

The hook files each new chat under a project. The threads come from plugins/issue-flow-channels (contract 12.79).
`bound.json` beside this file maps the id of a bound channel to the id of a Hermes project (or to null).
Each call of a hook writes a line into `calls.log` beside this file, with the home that the hook ran for.
"""

import asyncio
import json
import threading
import uuid
from pathlib import Path

HERE = Path(__file__).parent


def bound():
    return json.loads((HERE / "bound.json").read_text(encoding="utf-8"))


def home():
    from hermes_constants import get_hermes_home
    return Path(get_hermes_home())


def note(text, where=None):
    with open(HERE / "calls.log", "a", encoding="utf-8") as log:
        log.write("%s [home %s]\n" % (text, (where or home()).name))


async def rpc(where, method, **params):
    """One call of a gateway method through the control socket, as the app does it."""
    from hermes_cli.gateway_client import connect_gateway
    from hermes_cli.gateway_runtime import discover_gateway_endpoint
    found = await asyncio.to_thread(discover_gateway_endpoint, where)
    async with connect_gateway(endpoint=found.endpoint) as client:
        return await client.rpc(method, **params)


async def file_session(where, session_id, project):
    """File one chat under a project. A wrong revision gives the right one back, so the second try fits."""
    revision = 0
    while True:
        try:
            return await rpc(where, "session.mutate", session_id=session_id, request_id=uuid.uuid4().hex,
                             expected_revision=revision, operation="sidebar",
                             payload={"project_membership": {"state": "assigned", "project_id": project}})
        except ValueError as error:
            fresh = (getattr(error, "data", None) or {}).get("revision")
            if str(error) != "revision_conflict" or fresh in (None, revision):
                raise
            revision = fresh


def new_session(session_id, platform="", **_):
    # The hook gets no channel. The context of the turn has it.
    from gateway.session_context import get_session_env
    chat, parent = get_session_env("HERMES_SESSION_CHAT_ID"), get_session_env("HERMES_SESSION_PARENT_CHAT_ID")
    note("on_session_start platform=%s chat=%s parent=%s" % (platform, chat or None, parent or None))
    project, where = bound().get(chat) or bound().get(parent), home()
    if platform != "discord" or not project:
        return

    def run():
        try:
            result = asyncio.run(file_session(where, session_id, project))["project_membership"]
        except Exception as error:
            result = "%s: %s" % (type(error).__name__, error)
        note("filed: %s" % (result,), where)
    threading.Thread(target=run, name="spike-file", daemon=True).start()     # the turn does not wait for it


def command(call):
    def run(args):
        try:
            print(json.dumps(asyncio.run(call(args))))
        except Exception as error:
            raise SystemExit("%s: %s" % (type(error).__name__, error))
    return run


def file_arguments(parser):
    parser.add_argument("session")
    parser.add_argument("project")


def register(ctx):
    ctx.register_hook("on_session_start", new_session)
    ctx.register_cli_command("spike-file", "File one chat under a project.", file_arguments,
                             command(lambda args: file_session(home(), args.session, args.project)))
    ctx.register_cli_command("spike-tree", "The project list that the app gets.", lambda parser: None,
                             command(lambda args: rpc(home(), "projects.tree", preview_limit=10)))
