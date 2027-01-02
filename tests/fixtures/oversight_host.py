"""The `TestHost` of the plugin SDK with issue-flow-oversight, for contract 12.197.

Arguments: the source folder of Hermes, the folder of the plugin. Stdin is a JSON list of calls. Each call has `tool`,
`args` and the facts on the caller: `settings`, `profile`, `profile_home`, `role`, `child`, `card`. `raises` names the one
fact that Hermes cannot give. The last line of the output is JSON: for each call {"answer": <what the tool gave>}, or
{"invalid": <the error>} when the SDK refused the arguments and the tool did not run."""
import contextlib
import importlib.util
import json
import sys
from pathlib import Path
from unittest import mock

source, folder = sys.argv[1:3]
sys.path.insert(0, source)      # first, so that it wins over a copy in the Python environment

from hermes_sdk import Services, SessionService                                   # noqa: E402
from hermes_sdk.testing import FakeServices, FakeSession, FakeSettings, TestHost  # noqa: E402

FACTS = {"settings": (FakeSettings, "get"), "profile": (Services, "profile"), "profile_home": (Services, "profile_home"),
         "role": (Services, "process_role"), "child": (SessionService, "in_delegated_child"),
         "card": (SessionService, "kanban_task_id")}


def no_answer(name):
    """A context in which Hermes gives an error for this fact."""
    if name is None:
        return contextlib.nullcontext()
    holder, member = FACTS[name]
    kind = mock.PropertyMock if isinstance(getattr(holder, member), property) else mock.Mock
    return mock.patch.object(holder, member, kind(side_effect=RuntimeError("no answer")))


spec = importlib.util.spec_from_file_location("issue_flow_oversight", Path(folder, "__init__.py"))
module = importlib.util.module_from_spec(spec)
spec.loader.exec_module(module)

answers = []
for call in json.load(sys.stdin):
    services = FakeServices(
        settings=call["settings"], profile=call["profile"], profile_home=call["profile_home"], process_role=call["role"],
        session=FakeSession(delegated_child=call["child"], kanban_task_id=call["card"]))
    with TestHost(module.plugin, services=services, plugin_id="issue-flow-oversight") as host, no_answer(call.get("raises")):
        try:
            answers.append({"answer": host.call_tool(call["tool"], call["args"])})
        except TypeError as error:
            answers.append({"invalid": str(error)})
print(json.dumps(answers))
