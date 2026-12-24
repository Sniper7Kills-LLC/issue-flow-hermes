"""issue-flow-projects: the Python half. The routes are in dashboard/plugin_api.py.

`plugin.yaml` and this file exist so that `hermes plugins enable issue-flow-projects` finds the
plugin: Hermes serves a user plugin's backend only while it is enabled.

`register` adds two plugin JSON-RPC methods for the desktop half (contract 12.15):
`plugin.issue-flow-projects.call` and `plugin.issue-flow-projects.wait`. They run the routes of
dashboard/plugin_api.py without HTTP. No tool, hook or command is registered with the agent.
"""

import importlib.util
import sys
import threading
from pathlib import Path

_MODULE = "issue_flow_projects_plugin_api"
_LOCK = threading.Lock()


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
        return module


def _call(params, **context):
    return _api().rpc_call(params, **context)


def _wait(params, **context):
    return _api().rpc_wait(params, **context)


def register(ctx):
    add = getattr(ctx, "register_rpc", None)
    if callable(add):           # a Hermes without plugin RPC: the desktop half uses the HTTP routes
        add("call", _call)
        add("wait", _wait)
    return None
