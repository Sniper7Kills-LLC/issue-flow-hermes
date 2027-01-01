"""The REAL Hermes of one source folder, for contract 12.198. It looks at each name of hermes_names.json.

Arguments: the source folder, the JSON file, a new home, then the names to look at (none: each name). The last line of
the output is JSON: for each name null, or why it does not fit. With `--where` in place of the names, it is the file that
defines each class and each member of a class. It starts no gateway and sends nothing.

A name is imported, called with `args` and `kwargs`, and its answer is compared with `answer`. A name with `of` is read from
that object, and called there when it has `args`. A name with `calls` is called once for each of them, and `given` names
what has to be there for a call.
`called` says how our code calls the name: `awaited`, `directly` (without `await`) or `in a thread` (by
`asyncio.to_thread`). The look calls it in the same way. An error that Hermes makes and our code only reads has
`by Hermes`. `signature` has the parameters that our code looks for in the signature.

- `equals`: the answer is this value, of the same type. `type`: one class of the answer has this name. `class`: its own
  class has it. `text`: the answer as text.
- `attributes`: the answer has these attributes, each with a class of this name. `values`: each with this value.
- `items`: the answer is a dict that has these values. `returns`: the annotation of the answer names this type.
- `raises`: the call ends with an error, which is compared in the same way.
- `field`: the class has a field of this type. `enum`: that type has a member with this value. `writable`: it can be set.
  `replaced in`: a copy of this object can have the object `by` in the field.
- `set in __init__`: the class sets it, with this annotation.
- An empty `answer`: our code does not read it.

The words with `$` are made by `special`."""
import asyncio
import contextlib
import dataclasses
import importlib
import inspect
import json
import os
import re
import sys
import types
import typing
from pathlib import Path
from types import SimpleNamespace

source, table, home = sys.argv[1:4]
sys.path.insert(0, source)      # first, so that it wins over a copy in the Python environment
made = {}


class Wrong(Exception):
    """The name is there and does not fit."""


class AnsweringSocket:
    """The connection of a gateway client. It answers each request with the method and the parameters of that request.

    While it has a `refusal`, it answers with that error.
    """

    def __init__(self):
        from websockets.protocol import State
        self.state, self.answers, self.refusal = State.OPEN, asyncio.Queue(), None

    async def send(self, text):
        asked = json.loads(text)
        answer = {"error": self.refusal} if self.refusal else {"result": {key: asked[key] for key in ("method", "params")}}
        await self.answers.put(json.dumps({"id": asked["id"], **answer}))

    def __aiter__(self):
        return self

    async def __anext__(self):
        return await self.answers.get()


def special(word):
    """The object for one word with `$`. Each is made once."""
    if word not in made:
        made[word] = SPECIAL[word]()
    return made[word]


def runner():
    """The object of the gateway. It is made and not started, so it has no connection and no process."""
    from gateway.config import load_gateway_config
    from gateway.run import GatewayRunner
    return GatewayRunner(load_gateway_config(strict=True))


def person():
    from gateway.config import Platform
    from gateway.session import SessionSource
    return SessionSource(platform=Platform("discord"), chat_id="1", chat_type="group", user_id="2")


def message(text):
    from gateway.platforms.event import MessageEvent
    return MessageEvent(text=text)


def client():
    from hermes_cli.gateway_client import GatewayClient
    return GatewayClient(special("$SOCKET"))


def context():
    from hermes_cli.plugins import PluginContext, PluginManager
    from hermes_cli.plugins_manifest import PluginManifest
    return PluginContext(PluginManifest(name="issue-flow-oversight"), PluginManager())


def adapter():
    """A connection to Discord with the code that all adapters share, and without a network."""
    from gateway.config import Platform, PlatformConfig
    from gateway.platforms.base import BasePlatformAdapter
    without_network = type("Adapter", (BasePlatformAdapter,), {})
    without_network.__abstractmethods__ = frozenset()
    return without_network(PlatformConfig(), Platform("discord"))


def call_of_a_tool():
    """What a tool of the SDK gets, for a plugin that Hermes has just loaded."""
    from hermes_cli.plugin_sdk.activation import Activation
    from hermes_sdk import ToolCall
    activation = Activation(special("$CONTEXT"))
    return ToolCall("", _services=activation.services, _session=activation.session(""))


def sdk_plugin():
    from hermes_sdk import Plugin
    return Plugin()


SPECIAL = {
    "$HOME": lambda: Path(home),                # the new home
    "$CALL": call_of_a_tool, "$PLUGIN": sdk_plugin,
    "$SERVICES": lambda: special("$CALL").services, "$SESSION": lambda: special("$CALL").session,
    "$SETTINGS": lambda: special("$SERVICES").settings,
    "$FUNCTION": lambda: print,
    "$ABSENT": lambda: SimpleNamespace(state="absent", endpoint=None, reason_code=None),       # the look for a gateway
    "$READY": lambda: SimpleNamespace(state="ready", endpoint=object(), reason_code=None),
    "$SOCKET": AnsweringSocket,
    "$RUNNER": runner, "$PERSON": person, "$CLIENT": client, "$CONTEXT": context, "$ADAPTER": adapter,
    "$STATE": lambda: special("$CONTEXT").state,
    "$COMMAND": lambda: message("/new"), "$TEXT": lambda: message("hello"),
}


@contextlib.asynccontextmanager
async def control_socket():
    """The control socket of the gateway in the new home, with the one request that loads the plugins again."""
    from gateway.control_socket import GatewayControlServer
    from gateway.run_plugin_rewire import reload_plugins_verb
    handler = reload_plugins_verb(special("$RUNNER"), asyncio.get_running_loop())
    server = GatewayControlServer(Path(home), verb_handlers={"reload-plugins": handler})
    if not await server.start():
        raise Wrong("the control socket does not start")
    try:
        yield
    finally:
        await server.stop()


@contextlib.asynccontextmanager
async def setting(name, text):
    """The environment variable `name` with this text."""
    before = os.environ.get(name)
    os.environ[name] = text
    try:
        yield
    finally:
        if before is None:
            del os.environ[name]
        else:
            os.environ[name] = before


@contextlib.asynccontextmanager
async def another_home(*place):
    """A plugin that Hermes loads in another folder below the new home."""
    def forget():
        for word in ("$CONTEXT", "$STATE", "$CALL", "$SERVICES", "$SESSION", "$SETTINGS"):
            made.pop(word, None)

    Path(home, *place).mkdir(parents=True, exist_ok=True)
    forget()
    try:
        async with setting("HERMES_HOME", str(Path(home, *place))):
            yield
    finally:
        forget()


@contextlib.asynccontextmanager
async def configuration(text):
    """The config.yaml of the new home with this text."""
    file = Path(home, "config.yaml")
    before = file.read_text(encoding="utf-8")
    file.write_text(text, encoding="utf-8")
    try:
        yield
    finally:
        file.write_text(before, encoding="utf-8")


@contextlib.asynccontextmanager
async def refusing_connection(refusal):
    special("$SOCKET").refusal = refusal
    try:
        async with special("$CLIENT"):
            yield
    finally:
        special("$SOCKET").refusal = None


@contextlib.asynccontextmanager
async def delegated_agent():
    from agent.delegation_context import delegated_child_context
    with delegated_child_context():
        yield


@contextlib.asynccontextmanager
async def made_runner():
    special("$RUNNER")
    yield


@contextlib.asynccontextmanager
async def turn():
    """The context of a message in the thread 1 of the channel 2."""
    from gateway.session_context import clear_session_vars, set_session_vars
    tokens = set_session_vars(platform="discord", chat_id="1", parent_chat_id="2")
    try:
        yield
    finally:
        clear_session_vars(tokens)


GIVEN = {
    None: contextlib.nullcontext, "the control socket": control_socket, "a runner": made_runner, "a turn": turn,
    "an allowed person": lambda: setting("DISCORD_ALLOWED_USERS", "2"),
    "the home of a profile": lambda: another_home("profiles", "somebody"),
    "a home that is no profile": lambda: another_home("other"),
    "a worker": lambda: setting("HERMES_KANBAN_TASK", "t_1"),
    "no gateway": lambda: setting("_HERMES_GATEWAY", ""),       # the import of gateway.run sets it
    "a broken configuration": lambda: configuration("gateway: [\n"),
    "the setting host": lambda: configuration("plugins:\n  isolation: host\n"),
    "a delegated agent": delegated_agent,
    "a connection": lambda: special("$CLIENT"),
    "a connection that answers revision_conflict": lambda: refusing_connection({"message": "revision_conflict"}),
    # The gateway of an older plugin answers so.
    "a connection that does not know the method":
        lambda: refusing_connection({"code": -32601, "message": "unknown method: plugin.issue-flow-projects.code"})}


def value(written):
    return special(written) if isinstance(written, str) and written.startswith("$") else written


def find(name):
    """(the object that holds the last part of the name, that part, what the name is). The holder of a module is None."""
    parts = name.split(".")
    for count in range(len(parts), 0, -1):
        try:
            found = importlib.import_module(".".join(parts[:count]))
        except ModuleNotFoundError as error:
            if not ".".join(parts[:count]).startswith(error.name or ""):
                raise           # a module that this one needs
            continue
        if not Path(found.__file__).is_relative_to(source):
            raise Wrong(f"this source has no {found.__name__}")        # the Python environment can have a copy
        holder = None
        for part in parts[count:]:
            holder = found
            found = getattr(holder, part, Wrong)
            if found is Wrong and part != parts[-1]:
                raise Wrong(f"{holder.__name__} has no {part}")
        return holder, parts[-1], found
    raise Wrong(f"there is no module {parts[0]}")


def where(name):
    """The file that defines a class or its member, or None for each other name."""
    holder, last, found = find(name)
    if not inspect.isclass(holder):
        return inspect.getsourcefile(found) if inspect.isclass(found) else None
    found = inspect.unwrap(getattr(found, "fget", None) or found)
    if inspect.isfunction(found):       # a class can hold a function of another file
        return inspect.getsourcefile(found)
    owner = next((one for one in holder.__mro__ if last in vars(one) or last in inspect.get_annotations(one)), holder)
    return inspect.getsourcefile(owner)


def classes(answer):
    return [one.__name__ for one in type(answer).__mro__]


def differs(answer, wanted):
    return type(answer) is not type(wanted) or answer != wanted        # 1 is equal to True, and our code needs True


def named(hint):
    """An annotation as the names of its types, for example `str | None`."""
    if typing.get_origin(hint) in (typing.Union, types.UnionType):
        return " | ".join(named(one) for one in typing.get_args(hint))
    if hint is type(None):
        return "None"
    return getattr(typing.get_origin(hint) or hint, "__name__", str(hint))


def compare(answer, wanted):
    if "equals" in wanted and differs(answer, value(wanted["equals"])):
        raise Wrong(f"the answer is {answer!r}")
    if "type" in wanted and wanted["type"] not in classes(answer):
        raise Wrong(f"the answer is of the type {type(answer).__name__}")
    if "class" in wanted and wanted["class"] != type(answer).__name__:      # our code compares this name
        raise Wrong(f"the answer is of the type {type(answer).__name__}")
    if "text" in wanted and str(answer) != wanted["text"]:
        raise Wrong(f"the text of the answer is {str(answer)!r}")
    for name in [*wanted.get("attributes", {}), *wanted.get("values", {})]:
        if not hasattr(answer, name):
            raise Wrong(f"the answer has no {name}")
    for name, kind in wanted.get("attributes", {}).items():
        if kind not in classes(getattr(answer, name)):
            raise Wrong(f"{name} of the answer is of the type {type(getattr(answer, name)).__name__}")
    for name, one in wanted.get("values", {}).items():
        if differs(getattr(answer, name), one):
            raise Wrong(f"{name} of the answer is {getattr(answer, name)!r}")
    has_items(answer, wanted.get("items", {}))


def has_items(answer, wanted):
    for key, part in wanted.items():
        if not isinstance(answer, dict) or key not in answer:
            raise Wrong(f"the answer has no {key!r}")
        if isinstance(part, dict):
            has_items(answer[key], part)
        elif differs(answer[key], part):
            raise Wrong(f"{key!r} of the answer is {answer[key]!r}")


def look_at_field(holder, last, wanted):
    if last not in [field.name for field in dataclasses.fields(holder)]:
        raise Wrong(f"{holder.__name__} has no field {last}")
    hint = typing.get_type_hints(holder)[last]
    if named(hint) != wanted["field"]:
        raise Wrong(f"{last} of {holder.__name__} is of the type {named(hint)}")
    if "enum" in wanted and wanted["enum"] not in [member.value for member in hint]:
        raise Wrong(f"{hint.__name__} has no {wanted['enum']!r}")
    if wanted.get("writable") and holder.__dataclass_params__.frozen:
        raise Wrong(f"{last} of {holder.__name__} cannot be set")
    if "replaced in" in wanted:
        new = special(wanted["by"])
        if getattr(dataclasses.replace(special(wanted["replaced in"]), **{last: new}), last) is not new:
            raise Wrong(f"a copy of {holder.__name__} does not have the new {last}")


def look_at_init(holder, last, wanted):
    line = re.search(rf"^\s+self\.{last}(?:: *([^=\n]+?))? = ", inspect.getsource(holder.__init__), re.MULTILINE)
    if line is None:
        raise Wrong(f"{holder.__name__} does not set {last}")
    if line[1] != wanted["set in __init__"]:
        raise Wrong(f"{last} of {holder.__name__} is of the type {line[1]}")


async def answer_of(found, args, kwargs, called):
    """The answer to one call, which is made as our code makes it."""
    if called == "in a thread":         # the function asks the gateway, and the loop has to answer meanwhile
        answer = await asyncio.to_thread(found, *args, **kwargs)
    else:
        answer = found(*args, **kwargs)
    if called == "awaited" and not inspect.isawaitable(answer):
        raise Wrong("our code awaits the answer, and Hermes gives it without a wait")
    if called != "awaited" and inspect.isawaitable(answer):
        if inspect.iscoroutine(answer):
            answer.close()
        raise Wrong("our code does not await the answer, and Hermes gives one that must be awaited")
    return await answer if called == "awaited" else answer


async def look_at_call(name, call, called, signature):
    async with GIVEN[call.get("given")]():
        holder, last, found = find(name)        # now: the gateway sets a name of its module again when it is made
        wanted = call["answer"]
        if "field" in wanted:
            return look_at_field(holder, last, wanted)
        if "set in __init__" in wanted:
            return look_at_init(holder, last, wanted)
        if "of" in call and "args" not in call:
            return compare(getattr(special(call["of"]), last), wanted)
        if found is Wrong:
            raise Wrong(f"{holder.__name__} has no {last}")
        if "of" in call:
            found = getattr(special(call["of"]), last)
        if "args" not in call:
            return compare(found, wanted)
        args, kwargs = [value(one) for one in call["args"]], {key: value(one) for key, one in call.get("kwargs", {}).items()}
        try:
            inspect.signature(found).bind(*args, **kwargs)
        except TypeError as error:
            raise Wrong(f"it does not take the arguments: {error}")
        for parameter in signature:
            if parameter not in inspect.signature(found).parameters:
                raise Wrong(f"its signature has no parameter {parameter}")
        if "returns" in wanted and named(typing.get_type_hints(found).get("return")) != wanted["returns"]:
            raise Wrong(f"it returns the type {named(typing.get_type_hints(found).get('return'))}")
        try:
            answer = await answer_of(found, args, kwargs, called)
        except Wrong:
            raise
        except Exception as error:
            if "raises" not in wanted:
                raise
            return compare(error, wanted["raises"])
        if "raises" in wanted:
            raise Wrong(f"it raises no error, and the answer is {answer!r}")
        compare(answer, wanted)


async def main():
    Path(home, "config.yaml").write_text(
        "plugins:\n  entries:\n    issue-flow-oversight:\n      settings:\n        profile: somebody\n", encoding="utf-8")
    rows, asked, answers = json.loads(Path(table).read_text(encoding="utf-8")), sys.argv[4:], {}
    if asked == ["--where"]:
        return {row["name"]: where(row["name"]) for row in rows}
    for row in rows:
        if row["name"] in asked or not asked:
            answers[row["name"]] = None
            try:
                for call in row.get("calls", [row]):
                    await look_at_call(row["name"], call, row.get("called"), row.get("signature", []))
            except Wrong as error:
                answers[row["name"]] = str(error)
            except Exception as error:
                answers[row["name"]] = f"{type(error).__name__}: {error}"
    return answers


print(json.dumps(asyncio.run(main())))
