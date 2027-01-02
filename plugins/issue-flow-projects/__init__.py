"""issue-flow-projects: the Python half. The routes are in dashboard/plugin_api.py.

`plugin.yaml` and this file exist so that `hermes plugins enable issue-flow-projects` finds the
plugin: Hermes serves a user plugin's backend only while it is enabled.

`register` adds two plugin JSON-RPC methods for the desktop half (contract 12.15):
`plugin.issue-flow-projects.call` and `plugin.issue-flow-projects.wait`. They run the routes of
dashboard/plugin_api.py without HTTP.

It also adds the method `plugin.issue-flow-projects.routes` and the command `hermes issue-flow-use-routes`
(contract 12.180). With them a running gateway takes a changed `gateway.profile_routes`.

The method `plugin.issue-flow-projects.code` and the command `hermes issue-flow-reload-plugins` load changed plugin
code into a running gateway (contract 12.181). No tool or hook is registered with the agent.
"""

import asyncio
import hashlib
import importlib.util
import inspect
import json
import logging
import re
import sys
import threading
from pathlib import Path

log = logging.getLogger(__name__)       # Hermes loads a plugin below `hermes_plugins`, which gateway.log takes
_MODULE = "issue_flow_projects_plugin_api"
_LOCK = threading.Lock()
_ROUTES_LOCK = threading.Lock()     # one read and one store of the routes at a time (contract 12.199)
_CHECKSUM = hashlib.sha256(Path(__file__).read_bytes()).hexdigest()     # of the code that runs here (contract 12.68)
ROUTES = "plugin.issue-flow-projects.routes"
USE_ROUTES = "issue-flow-use-routes"
CODE_METHOD = "plugin.issue-flow-projects.code"
RELOAD_PLUGINS = "issue-flow-reload-plugins"
CODE = re.compile(r"[a-z][a-z_]{0,79}")
HOST_MODE = ("issue-flow-projects gives a running gateway no new routes and no new plugin code while plugins.isolation is "
             "host: run `hermes -p %s config set plugins.isolation in_process` and restart the gateway.")


def _load(path, old):
    """Return a new copy of `path` in `sys.modules`. `old` is the module that it replaces, or None.

    A file that does not load raises. `old` then stays, and it is used until a Python file changes again.
    """
    spec = importlib.util.spec_from_file_location(_MODULE, path)
    module = importlib.util.module_from_spec(spec)
    sys.modules[_MODULE] = module
    try:
        spec.loader.exec_module(module)
    except BaseException:
        if old is None:
            sys.modules.pop(_MODULE, None)
        else:
            sys.modules[_MODULE] = old
            if hasattr(old, "python_files"):
                old.DISK = old.python_files()
        raise
    module.DISK = dict(module.LOADED)       # the files at this load; LOADED gets another checksum below
    if old is not None:
        # A job that runs keeps its answer, and the ticket child of the old copy ends (contract 12.181).
        if hasattr(old, "JOBS"):
            module.JOBS.items, module.JOBS.lock = old.JOBS.items, old.JOBS.lock
        if hasattr(old, "TICKETS"):
            with old.TICKETS.lock:
                old.TICKETS.close()
    return module


def _api():
    """dashboard/plugin_api.py for the RPC methods (Hermes loads its own copy for the HTTP mount).

    It loads again when a Python file of the plugin differs from the one at the last load (contract 12.181).
    """
    with _LOCK:
        module = sys.modules.get(_MODULE)
        path = Path(__file__).resolve().parent / "dashboard" / "plugin_api.py"
        if module is not None and getattr(module, "__file__", None) != str(path):
            module = None               # of another installation
        # A module of an older plugin has no DISK, so it loads again.
        if module is None or getattr(module, "DISK", None) is None or module.python_files() != module.DISK:
            module = _load(path, module)
        # This file loads before the first call, so the module cannot know its checksum.
        if hasattr(module, "LOADED"):
            module.LOADED["__init__.py"] = _CHECKSUM
        return module


def _call(params, **context):
    return _api().rpc_call(params, **context)


def _wait(params, **context):
    return _api().rpc_wait(params, **context)


def not_applied(reason):
    return {"applied": False, "reason": reason}


def warn(step, error):
    """Log one warning for an error that the answer drops (contract 12.183).

    It names the step and the class of the error. The text of an error can hold a token or a value of config.yaml.
    """
    log.warning("issue-flow-projects: %s failed: %s", step, type(error).__name__)


def _routes(params=None, **context):
    """Set `profile_routes` of the running gateway to the routes of its config.yaml (contract 12.180).

    It returns `{"applied": true, "routes": <number>}`, or `applied` false with a code. The old routes then stay.
    The answer holds nothing of config.yaml but the number of the routes, and no text of an error.
    """
    try:
        # The name `_gateway_runner_ref` gets a new value when the gateway starts. So each call reads it.
        from gateway import run
        from gateway.config import load_gateway_config
        from hermes_constants import get_hermes_home, get_process_hermes_home
        config = run._gateway_runner_ref().config
        from_home, _ = config.loaded_from_home, config.profile_routes
        if "strict" not in inspect.signature(load_gateway_config).parameters:
            return not_applied("other_hermes")
    except (ImportError, AttributeError, TypeError, ValueError):
        return not_applied("other_hermes")
    # Hermes runs a call in the home of its profile, and `load_gateway_config` reads that home. The routes of another
    # profile must not replace the ones of the gateway (contract 12.199).
    if get_hermes_home().resolve() != get_process_hermes_home().resolve():
        return not_applied("other_home")
    if not from_home:       # `gateway run --config <file>`: the routes of the home are not its routes
        return not_applied("other_config")
    # Without the lock, a slow older read can be stored after a newer one (contract 12.199).
    with _ROUTES_LOCK:
        try:
            # Without `strict`, a broken config.yaml gives a configuration without its routes.
            routes = load_gateway_config(strict=True).profile_routes
        except Exception as error:
            warn("the read of the configuration", error)
            return not_applied("config_unreadable")
        config.profile_routes = routes
    return {"applied": True, "routes": len(routes)}


def _code(params=None, **context):
    """Say whether this gateway runs the files on the disk, and mount a changed page again (contract 12.181).

    It returns `{"skew": <bool>, "current": <bool>, "pageFailed": <bool>}`, with no text of an error.
    """
    try:
        from gateway.code_skew import detect_code_skew
        skew = detect_code_skew() is not None
    except Exception as error:
        warn("the look for an update of Hermes", error)
        skew = True         # new plugin code must not load into a Hermes that may be older than its files
    page_failed = False
    if not skew:
        try:
            from hermes_cli.web_server_plugin_remount import remount_updated_plugin_apis
            page_failed = "issue-flow-projects" in remount_updated_plugin_apis()["failed"]
        except Exception as error:
            warn("the new mount of the page", error)
            page_failed = True
    try:
        api = _api()
        current = api.python_files() == api.LOADED
    except Exception as error:
        warn("the read of the plugin files", error)
        current = False
    return {"skew": skew, "current": current, "pageFailed": page_failed}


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


def not_reloaded(reason):
    return {"reloaded": False, "reason": reason}


def profile_of(home):
    return home.name if home.parent.name == "profiles" else "default"


async def reload_plugins(homes):
    """The line of `hermes issue-flow-reload-plugins` (contract 12.181). It never starts a gateway."""
    from hermes_cli.gateway_client import connect_gateway
    from hermes_cli.gateway_runtime import attachable, discover_gateway_endpoint
    from hermes_constants import get_hermes_home
    gateway_home = get_hermes_home()
    found = await asyncio.to_thread(discover_gateway_endpoint, gateway_home)
    if not attachable(found):           # without an endpoint, connect_gateway starts a gateway
        if found.state == "absent":     # no gateway runs, and it loads the files when it starts
            return {"reloaded": True, "gateway": "absent"}
        raise GatewayState(found.state)
    async with connect_gateway(endpoint=found.endpoint) as client:
        try:
            before = await client.rpc(CODE_METHOD)
        except Exception as error:
            if getattr(error, "unknown_method", False):
                return not_reloaded("the plugin in the gateway is older")
            raise
        if before["skew"]:
            return not_reloaded("Hermes was updated after the start of the gateway")
        from gateway.control_socket import reload_gateway_plugins
        for home in map(Path, homes):
            answer = await asyncio.to_thread(reload_gateway_plugins, gateway_home, profile_home=home)
            if not (isinstance(answer, dict) and answer.get("reloaded") is True):
                return not_reloaded(f"the gateway did not load the plugins of {profile_of(home)} again")
        after = await client.rpc(CODE_METHOD)
    if not after["current"] or after["pageFailed"]:
        return not_reloaded("the gateway still runs the old page")
    return {"reloaded": True, "gateway": "running"}


def reload_plugins_command(args):
    """`hermes issue-flow-reload-plugins <home> ...`, for `projects.py`. It prints one JSON line."""
    try:
        answer = json.dumps(asyncio.run(reload_plugins(args.homes)))
    except Exception as error:
        print(json.dumps({"failed": code_of(error)}))
        raise SystemExit(1)
    print(answer)


def warn_of_host():
    """One warning when Hermes runs the plugins in a process of their own (contract 12.198).

    The page works there. But Hermes takes no command of the plugin, and the plugin does not reach the running gateway.
    `projects.py version` has the same sentence.
    """
    try:
        from hermes_cli.config import load_config_readonly
        mode = load_config_readonly()["plugins"]["isolation"]
    except Exception:           # a Hermes without the setting loads each plugin into itself
        return
    if str(mode).strip().lower() == "host":
        log.warning(HOST_MODE, profile_of(Path(__file__).absolute().parents[2]))


def register(ctx):
    warn_of_host()
    add = getattr(ctx, "register_rpc", None)
    if callable(add):           # a Hermes without plugin RPC: the desktop half uses the HTTP routes
        add("call", _call)
        add("wait", _wait)
        add("routes", _routes)
        add("code", _code)
    command = getattr(ctx, "register_cli_command", None)
    if callable(command):
        command(USE_ROUTES, "Use the routes of config.yaml in the running gateway (issue-flow).",
                lambda parser: None, use_routes_command)
        command(RELOAD_PLUGINS, "Load the plugins of these homes again in the running gateway (issue-flow).",
                lambda parser: parser.add_argument("homes", nargs="+", metavar="home"), reload_plugins_command)
    return None
