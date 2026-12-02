"""Shared core of the fake `gh` and `tea`. State: JSON file $FAKE_STATE; log: $FAKE_LOG.

State keys: labels (list of names), comments (list of {author, body, createdAt}),
drop_remove (bool: an edit applies the add half only), ignore_edit (bool: an edit
does nothing), state ("open"/"closed", default open; `close` sets closed),
fail_on (string: exit 1 when it
occurs in the joined argv).
"""
import json
import os
import sys


def load():
    with open(os.environ["FAKE_STATE"]) as handle:
        return json.load(handle)


def save(state):
    with open(os.environ["FAKE_STATE"], "w") as handle:
        json.dump(state, handle)


def log(tool, argv):
    with open(os.environ["FAKE_LOG"], "a") as handle:
        handle.write(json.dumps({"tool": tool, "argv": argv, "cwd": os.getcwd()}) + "\n")


def option(argv, name):
    return argv[argv.index(name) + 1] if name in argv else None


def apply_edit(state, add, remove):
    if state.get("ignore_edit"):
        return
    for name in (add or "").split(","):
        if name and name not in state["labels"]:
            state["labels"].append(name)
    if not state.get("drop_remove"):
        state["labels"] = [x for x in state["labels"] if x not in (remove or "").split(",")]


def add_comment(state, body):
    n = len(state["comments"])
    state["comments"].append({"author": "bot", "body": body,
                              "createdAt": f"2026-01-01T00:00:{n:02d}Z"})
