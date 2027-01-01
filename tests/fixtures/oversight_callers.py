"""One caller in the REAL Hermes, for contract 12.197: what the plugin SDK says on it, and what issue-flow-oversight answers.

Arguments: the source folder of Hermes, the caller. HERMES_HOME is the home of the caller. Its `plugins/` has the plugin
`sdk-facts` and issue-flow-oversight. The environment of a card or of a started process is set before this process starts,
as Hermes does it. The last line of the output is JSON: {"sdk": <the facts>, "plugin": <the answer of the plugin>}.

The callers that are made here:

- `child`: a `delegate_task` child.
- `cron`: a scheduled job that this process runs.
- `no name`: Hermes gives an error when it looks for the name of the profile.
- `person`: nothing is special."""
import contextlib
import json
import sys
from unittest import mock

source, caller = sys.argv[1:3]
sys.path.insert(0, source)      # first, so that it wins over a copy in the Python environment

from agent import delegation_context                # noqa: E402
from hermes_cli import plugins, profiles            # noqa: E402
from tools.registry import registry                 # noqa: E402

CALLERS = {
    "child": delegation_context.delegated_child_context,
    "cron": delegation_context.non_dispatcher_owned_context,
    "no name": lambda: mock.patch.object(profiles, "get_active_profile_name", side_effect=RuntimeError("no answer")),
    "person": contextlib.nullcontext,
}


def call(manager, tool, **args):
    return json.loads(registry.dispatch(tool, args, scope=manager.scope_key))


manager = plugins.get_plugin_manager()
manager.discover_and_load()
try:
    wrong = [f"{one.manifest.name}: {one.error}" for one in manager.failed_loads()]
    if wrong:
        raise SystemExit("\n".join(wrong))
    with CALLERS[caller]():
        answers = {"sdk": call(manager, "sdk_facts"),
                   "plugin": call(manager, "issue_flow_parked_show", slug="demo", card="t_ab12")}
finally:
    manager.unload()
    host = manager._running_plugin_host()
    if host:
        host.shutdown()
print(json.dumps(answers))
