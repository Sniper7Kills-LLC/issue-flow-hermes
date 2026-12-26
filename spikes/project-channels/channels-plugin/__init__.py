"""Two commands of the spike (issue #152, contract 12.76). This is a proof, not the product.

plugins/issue-flow-channels makes the threads (contract 12.79) and files the chats (contract 12.83). The commands here do
what a person does in the app: archive a chat, and look at the project list.
"""

import asyncio
import json
import uuid


async def rpc(method, **params):
    """One call of a gateway method through the control socket, as the app does it."""
    from hermes_cli.gateway_client import connect_gateway
    from hermes_cli.gateway_runtime import discover_gateway_endpoint
    from hermes_constants import get_hermes_home
    found = await asyncio.to_thread(discover_gateway_endpoint, get_hermes_home())
    async with connect_gateway(endpoint=found.endpoint) as client:
        return await client.rpc(method, **params)


async def archive(session_id):
    """Archive one chat. A wrong number of the last change gives the right one back, so the second try fits."""
    revision = 0
    while True:
        try:
            return await rpc("session.mutate", session_id=session_id, request_id=uuid.uuid4().hex,
                             expected_revision=revision, operation="sidebar", payload={"archived": True})
        except ValueError as error:
            fresh = (getattr(error, "data", None) or {}).get("revision")
            if str(error) != "revision_conflict" or fresh in (None, revision):
                raise
            revision = fresh


def command(call):
    def run(args):
        try:
            print(json.dumps(asyncio.run(call(args))))
        except Exception as error:
            raise SystemExit("%s: %s" % (type(error).__name__, error))
    return run


def register(ctx):
    ctx.register_cli_command("spike-archive", "Archive one chat.", lambda parser: parser.add_argument("session"),
                             command(lambda args: archive(args.session)))
    ctx.register_cli_command("spike-tree", "The project list that the app gets.", lambda parser: None,
                             command(lambda args: rpc("projects.tree", preview_limit=10)))
