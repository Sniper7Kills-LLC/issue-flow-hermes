#!/usr/bin/env python3
"""Say which model names are behind the model catalog of Hermes (contract 12.39).

The script compares the defaults of `models.json` with the catalog. With `--project` it also
compares the models in the settings of that project. It reads files only: it writes nothing and
asks no network. Exit 0: no name is behind. Exit 1: a name is behind. Exit 2: a file that the
script needs cannot be read.
"""

import argparse
import json
import os
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
PROJECT_KEYS = ("modelLight", "modelStandard", "modelStrong", "secondCheck", "designWorker")
KEYS = PROJECT_KEYS + ("architect2", "challenger")
SETTINGS = ".issue-flow.hermes.json"
# A segment of four or more digits is a date, not a version number.
NUMBER = re.compile(r"\d{1,3}(\.\d{1,3})*\Z")


class ReadError(Exception):
    """A file that the script needs cannot be read."""


def read_json(path, what):
    """Return the JSON value of `path`. `what` names the file in the message of a ReadError."""
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except OSError as error:
        raise ReadError(f"cannot read {what}{path}: {error.strerror}") from None
    except ValueError as error:
        raise ReadError(f"cannot read {what}{path}: {error}") from None


def split_name(name):
    """Return (segments, start, end) of a model name without its vendor prefix.

    `segments[start:end]` is the version number. `start == end` for a name without one.
    """
    segments = name.rsplit("/", 1)[-1].split("-")
    start = next((i for i, part in enumerate(segments) if NUMBER.match(part)), len(segments))
    end = start
    while end < len(segments) and NUMBER.match(segments[end]):
        end += 1
    return segments, start, end


def parse(name):
    """Return (family, version): `claude-opus-5.6` and `claude-opus-5-6` give the same pair.

    A name without a version number is a family of its own.
    """
    segments, start, end = split_name(name)
    version = tuple(int(n) for part in segments[start:end] for n in part.split("."))
    # The empty part marks the place of the number. `claude-opus` must not get that mark.
    mark = [""] if version else []
    return tuple(segments[:start] + mark + segments[end:]), version


def written_as(offered, setting):
    """Return the name of `offered` in the form of `setting`: its prefix and its separator."""
    old, start, end = split_name(setting)
    if end - start > 1:
        separator = "-"
    elif "." in old[start]:
        separator = "."
    else:
        # The provider `anthropic` writes a version with dashes. The catalog writes dots.
        separator = "-" if old[0] == "claude" else "."
    segments, start, end = split_name(offered)
    number = separator.join(n for part in segments[start:end] for n in part.split("."))
    prefix = setting[:setting.rfind("/") + 1]
    return prefix + "-".join(segments[:start] + [number] + segments[end:])


def read_catalog(path):
    """Return {family: {version: id}} for the models of each provider of the catalog."""
    data = read_json(path, "the model catalog ")
    try:
        ids = [model["id"] for provider in data["providers"].values() for model in provider["models"]]
        families = {}
        for name in ids:
            family, version = parse(name)
            families.setdefault(family, {})[version] = name
    except (AttributeError, KeyError, TypeError):
        families = {}
    if not families:
        raise ReadError(f"cannot read the model catalog {path}: no list of models")
    return families


def named(settings, keys):
    """Yield (key, model) for each key that names a model, as a string or as {"model": ...}."""
    for key in keys:
        value = settings.get(key)
        if isinstance(value, dict):
            value = value.get("model")
        if isinstance(value, str) and value:
            yield key, value


def compare(owner, key, model, families):
    family, version = parse(model)
    offered = families.get(family, {})
    newest = max(offered, default=version)
    fact = {"owner": owner, "key": key, "model": model, "state": "not in the catalog", "offered": None}
    if newest > version:
        fact.update(state="behind", offered=written_as(offered[newest], model))
    elif version in offered:
        fact["state"] = "current"
    return fact


def line(fact):
    state = fact["state"]
    if state == "behind":
        state = f"behind, {fact['offered']} is offered"
    return f"{fact['owner']} {fact['key']} {fact['model']}: {state}"


def default_catalog():
    home = Path(os.environ.get("HERMES_HOME") or Path.home() / ".hermes").expanduser()
    # A profile has its own HERMES_HOME. The catalog is in the Hermes root above `profiles/`.
    if home.parent.name == "profiles":
        home = home.parent.parent
    return home / "cache" / "model_catalog.json"


def facts(project, catalog):
    families = read_catalog(catalog)
    path = ROOT / "models.json"
    data = read_json(path, "")
    if not isinstance(data, dict) or not isinstance(data.get("defaults"), dict):
        raise ReadError(f"cannot read {path}: no object `defaults`")
    found = [compare("defaults", key, model, families) for key, model in named(data["defaults"], KEYS)]
    if project:
        path = Path(project).resolve() / SETTINGS
        settings = read_json(path, "the project settings ")
        if not isinstance(settings, dict):
            raise ReadError(f"cannot read the project settings {path}: not an object")
        found += [compare(path.parent.name, key, model, families)
                  for key, model in named(settings, PROJECT_KEYS)]
    return found


def main(argv=None):
    parser = argparse.ArgumentParser(description=(__doc__ or "").splitlines()[0])
    parser.add_argument("--project", metavar="DIR", help="also check the settings of this project")
    parser.add_argument("--catalog", metavar="FILE", type=Path,
                        help="model catalog (default: <Hermes root>/cache/model_catalog.json)")
    parser.add_argument("--json", action="store_true", help="print one JSON object")
    args = parser.parse_args(argv)
    try:
        found = facts(args.project, args.catalog or default_catalog())
    except ReadError as error:
        print(f"models_check.py: {error}", file=sys.stderr)
        return 2
    if args.json:
        print(json.dumps({"models": found}))
    else:
        for fact in found:
            print(line(fact))
    return 1 if any(fact["state"] == "behind" for fact in found) else 0


if __name__ == "__main__":
    sys.exit(main())
