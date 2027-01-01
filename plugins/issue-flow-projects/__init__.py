"""issue-flow-projects: the Python half. The routes are in dashboard/plugin_api.py.

`plugin.yaml` and this file exist so that `hermes plugins enable issue-flow-projects` finds the
plugin: Hermes serves a user plugin's backend only while it is enabled.

`register` adds two plugin JSON-RPC methods for the desktop half (contract 12.15):
`plugin.issue-flow-projects.call` and `plugin.issue-flow-projects.wait`. They run the routes of
dashboard/plugin_api.py without HTTP.

It also adds the method `plugin.issue-flow-projects.routes` and the command `hermes issue-flow-use-routes`
(contract 12.180). With them a running gateway takes a changed `gateway.profile_routes`. No tool or hook is
registered with the agent.
"""

import asyncio
import hashlib
import importlib.util
import inspect
import json
import re
import sys
import threading
from pathlib import Path

_MODULE = "issue_flow_projects_plugin_api"
_LOCK = threading.Lock()
_CHECKSUM = hashlib.sha256(Path(__file__).read_bytes()).hexdigest()     # of the code that runs here (contract 12.68)
ROUTES = "plugin.issue-flow-projects.routes"
USE_ROUTES = "issue-flow-use-routes"
CODE = re.compile(r"[a-z][a-z_]{0,79}")


def _api():
    """dashboard/plugin_api.py, loaded once for the RPC methods (Hermes loads its own copy for the HTTP mount)."""
    with _LOCK:
        module = sys.modules.get(_MODULE)
        path = Path(__file__).resolve().parent / "dashboard" / "plugin_api.py"
        if module is None or getattr(module, "__file__", None) != str(path):
            spec = importlib.util.spec_from_file_location(_MODULE, path)
            module = importlib.util.module_from_spec(spec)
            sys.modules[_MODULE] = module
            try:
                spec.loader.exec_module(module)
            except BaseException:
                sys.modules.pop(_MODULE, None)
                raise
        # This file loads before the first call, so the module cannot know its checksum. A module of version 0.5.1 can
        # still be in sys.modules, and it has no LOADED.
        if hasattr(module, "LOADED"):
            module.LOADED["__init__.py"] = _CHECKSUM
        return module


def _call(params, **context):
    return _api().rpc_call(params, **context)


def _wait(params, **context):
    return _api().rpc_wait(params, **context)


def not_applied(reason):
    return {"applied": False, "reason": reason}


def _routes(params=None, **context):
    """Set `profile_routes` of the running gateway to the routes of its config.yaml (contract 12.180).

    It returns `{"applied": true, "routes": <number>}`, or `applied` false with a code. The old routes then stay.
    The answer holds nothing of config.yaml but the number of the routes, and no text of an error.
    """
    try:
        # The name `_gateway_runner_ref` gets a new value when the gateway starts. So each call reads it.
        from gateway import run
        from gateway.config import load_gateway_config
        config = run._gateway_runner_ref().config
        from_home, _ = config.loaded_from_home, config.profile_routes
        if "strict" not in inspect.signature(load_gateway_config).parameters:
            return not_applied("other_hermes")
    except (ImportError, AttributeError, TypeError, ValueError):
        return not_applied("other_hermes")
    if not from_home:       # `gateway run --config <file>`: the routes of the home are not its routes
        return not_applied("other_config")
    try:
        # Without `strict`, a broken config.yaml gives a configuration without its routes.
        routes = load_gateway_config(strict=True).profile_routes
    except Exception:
        return not_applied("config_unreadable")
    config.profile_routes = routes
    return {"applied": True, "routes": len(routes)}


class GatewayState(Exception):
    """The gateway takes no call now. The text is the state that Hermes names, for example `starting`."""


def code_of(error):
    """What a line says about an error: a code of Hermes, or the name of the class. Never the text of another error."""
    if type(error).__name__ in ("GatewayRPCError", "GatewayState") and CODE.fullmatch(str(error)):
        return str(error)
    return type(error).__name__


async def ask_for_routes():
    """The answer of the method `routes` of the running gateway. It never starts a gateway."""
    from hermes_cli.gateway_client import connect_gateway
    from hermes_cli.gateway_runtime import attachable, discover_gateway_endpoint
    from hermes_constants import get_hermes_home
    found = await asyncio.to_thread(discover_gateway_endpoint, get_hermes_home())
    if not attachable(found):           # without an endpoint, connect_gateway starts a gateway
        if found.state == "absent":     # no gateway runs, and it reads the routes when it starts
            return not_applied("absent")
        raise GatewayState(found.state)
    async with connect_gateway(endpoint=found.endpoint) as client:
        return await client.rpc(ROUTES)


def use_routes_command(args):
    """`hermes issue-flow-use-routes`, for `projects.py`. It prints one JSON line."""
    try:
        answer = json.dumps(asyncio.run(ask_for_routes()))
    except Exception as error:
        print(json.dumps({"failed": code_of(error)}))
        raise SystemExit(1)
    print(answer)


def register(ctx):
    add = getattr(ctx, "register_rpc", None)
    if callable(add):           # a Hermes without plugin RPC: the desktop half uses the HTTP routes
        add("call", _call)
        add("wait", _wait)
        add("routes", _routes)
    command = getattr(ctx, "register_cli_command", None)
    if callable(command):
        command(USE_ROUTES, "Use the routes of config.yaml in the running gateway (issue-flow).",
                lambda parser: None, use_routes_command)
    return None
