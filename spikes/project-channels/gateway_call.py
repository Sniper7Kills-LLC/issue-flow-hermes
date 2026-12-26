"""One call of a gateway method from a process outside the gateway (issue #152, contract 12.76).

Usage: gateway_call.py file <session id> <project id>     (`session.mutate`)
       gateway_call.py tree                               (`projects.tree`)
`probe.py` starts it inside the closed run, with HERMES_HOME of the profile that owns the chat.
"""

import asyncio
import importlib.util
import json
import os
import sys
from pathlib import Path

HOME = Path(os.environ["HERMES_HOME"]).resolve()
if Path("/home/hermes") in HOME.parents:
    sys.exit(f"gateway_call.py: {HOME} is below /home/hermes. No call was made.")


def plugin():
    spec = importlib.util.spec_from_file_location("spike_channels", Path(__file__).parent / "channels-plugin/__init__.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


async def tree():
    from hermes_cli.gateway_client import connect_gateway
    from hermes_cli.gateway_runtime import discover_gateway_endpoint
    async with connect_gateway(endpoint=discover_gateway_endpoint(HOME).endpoint) as client:
        return await client.rpc("projects.tree", preview_limit=10)


call = tree() if sys.argv[1] == "tree" else plugin().file_session(HOME, *sys.argv[2:4])
print(json.dumps(asyncio.run(call)))
