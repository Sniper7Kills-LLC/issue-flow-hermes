"""One caller in the REAL Hermes, for contract 12.197: what the tools of the plugins in its home answer.

Arguments: the source folder of Hermes, the caller, then a folder (optional). HERMES_HOME is the home of the caller. The
environment of a card or of a started process is set before this process starts, as Hermes does it. Stdin is a JSON list
of calls, each [the tool, its arguments]. The last line of the output is JSON: {"answers": [<one for each call>],
"tools": {<tool of issue-flow-oversight>: <what the model gets>}}.

With a folder, it then takes the place of the installed issue-flow-oversight, as an update does it. This same process
loads the plugins again, as a gateway does it, and makes the calls once more. The output is then a list of the two.

The callers that are made here:

- `child`: a `delegate_task` child.
- `cron`: a scheduled job that this process runs.
- `no name`: Hermes gives an error when it looks for the name of the profile.
- `person`: nothing is special."""
import contextlib
import json
import os
import shutil
import sys
from pathlib import Path
from unittest import mock

source, caller, *update = sys.argv[1:]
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
calls = json.load(sys.stdin)
manager = plugins.get_plugin_manager()


def answers():
    wrong = [f"{one.manifest.name}: {one.error}" for one in manager.failed_loads()]
    if wrong:
        raise SystemExit("\n".join(wrong))
    scope = manager.scope_key
    with CALLERS[caller]():
        given = [json.loads(registry.dispatch(tool, args, scope=scope)) for tool, args in calls]
    names = {entry.name for entry in registry.get_all_entries(scope=scope) if entry.toolset == "issue-flow-oversight"}
    told = [one["function"] for one in registry.get_definitions(names)]
    return {"answers": given, "tools": {one["name"]: one for one in told}}


try:
    manager.discover_and_load()
    out = answers()
    if update:
        place = Path(os.environ["HERMES_HOME"], "plugins", "issue-flow-oversight")
        shutil.rmtree(place)
        shutil.copytree(update[0], place, ignore=shutil.ignore_patterns("__pycache__"))
        manager.discover_and_load(force=True)
        out = [out, answers()]
finally:
    manager.unload()
    host = manager._running_plugin_host()
    if host:
        host.shutdown()
print(json.dumps(out))
