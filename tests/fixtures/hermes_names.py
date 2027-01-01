"""The REAL Hermes of one source folder, for contract 12.198. It looks at each name of hermes_names.json.

Arguments: the source folder, the JSON file, a new home, then the names to look at (none: each name). The last line of
the output is JSON: for each name null, or why it does not fit. It starts no gateway and sends nothing.

A name is imported, called with `args` and `kwargs`, and its answer is compared with `answer`:

- `equals`: the answer is this value. `type`: one class of the answer has this name. `text`: the answer as text.
- `attributes`: the answer has these attributes, each with a class of this name.
- `items`: the answer is a dict that has these values.
- `takes`: the name takes the arguments and is of this kind. It is not called.
- `field`: the class has a field of this name. `set in __init__`: the class sets it, and the value is of this type.

`$HOME` is the new home, `$SELF` an object of the class, and `$FOUND` the look for a gateway that does not run."""
import dataclasses
import importlib
import inspect
import json
import re
import sys
from pathlib import Path
from types import SimpleNamespace

source, table, home = sys.argv[1:4]
sys.path.insert(0, source)      # first, so that it wins over a copy in the Python environment

SPECIAL = {"$HOME": Path(home), "$SELF": object(), "$FOUND": SimpleNamespace(state="absent", endpoint=None, reason_code=None)}


class Wrong(Exception):
    """The name is there and does not fit."""


def value(written):
    return SPECIAL.get(written, written) if isinstance(written, str) else written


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


def classes(answer):
    return [one.__name__ for one in type(answer).__mro__]


def compare(answer, row):
    wanted = row["answer"]
    if "equals" in wanted and answer != value(wanted["equals"]):
        raise Wrong(f"the answer is {answer!r}")
    if "type" in wanted and wanted["type"] not in classes(answer):
        raise Wrong(f"the answer is of the type {type(answer).__name__}")
    if "text" in wanted and str(answer) != wanted["text"]:
        raise Wrong(f"the text of the answer is {str(answer)!r}")
    for name, kind in wanted.get("attributes", {}).items():
        if not hasattr(answer, name):
            raise Wrong(f"the answer has no {name}")
        if kind not in classes(getattr(answer, name)):
            raise Wrong(f"{name} of the answer is of the type {type(getattr(answer, name)).__name__}")
    has_items(answer, wanted.get("items", {}))


def has_items(answer, wanted):
    for key, part in wanted.items():
        if not isinstance(answer, dict) or key not in answer:
            raise Wrong(f"the answer has no {key!r}")
        if isinstance(part, dict):
            has_items(answer[key], part)
        elif answer[key] != part:
            raise Wrong(f"{key!r} of the answer is {answer[key]!r}")


def look(row):
    holder, last, found = find(row["name"])
    wanted = row["answer"]
    if "field" in wanted:
        if last not in [field.name for field in dataclasses.fields(holder)]:
            raise Wrong(f"{holder.__name__} has no field {last}")
        return
    if "set in __init__" in wanted:
        line = re.search(rf"^\s+self\.{last}(?:: *(\w+)[^=\n]*)? = ", inspect.getsource(holder.__init__), re.MULTILINE)
        if line is None:
            raise Wrong(f"{holder.__name__} does not set {last}")
        if wanted["set in __init__"] not in (None, line[1]):
            raise Wrong(f"{last} of {holder.__name__} is of the type {line[1]}")
        return
    if found is Wrong:
        raise Wrong(f"{holder.__name__} has no {last}")
    if "args" not in row:
        return compare(found, row)
    args, kwargs = [value(one) for one in row["args"]], {key: value(one) for key, one in row.get("kwargs", {}).items()}
    try:
        inspect.signature(found).bind(*args, **kwargs)
    except TypeError as error:
        raise Wrong(f"it does not take the arguments: {error}")
    if "takes" not in wanted:
        return compare(found(*args, **kwargs), row)
    kind = "coroutine function" if inspect.iscoroutinefunction(found) else type(found).__name__
    if kind != wanted["takes"]:
        raise Wrong(f"it is a {kind}")


answers = {}
for row in json.loads(Path(table).read_text(encoding="utf-8")):
    if row["name"] in sys.argv[4:] or not sys.argv[4:]:
        try:
            answers[row["name"]] = look(row)
        except Wrong as error:
            answers[row["name"]] = str(error)
        except Exception as error:
            answers[row["name"]] = f"{type(error).__name__}: {error}"
print(json.dumps(answers))
