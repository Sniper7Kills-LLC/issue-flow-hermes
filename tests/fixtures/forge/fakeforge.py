"""Shared core of the fake `gh` and `tea`. State: JSON file $FAKE_STATE; log: $FAKE_LOG.

State keys: labels (list of names), comments (list of {author, body, createdAt}),
drop_remove (bool: an edit applies the add half only), ignore_edit (bool: an edit
does nothing), state ("open"/"closed", default open; `close` sets closed),
fail_on (string: exit 1 when it
occurs in the joined argv), prs ({number: {state, draft, branch, headSha, base, mergeSha}},
the form of `forge.pr_view`; `gone` true: the head branch is deleted).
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


def merge(state, pr):
    """Merge as the state says: merge_does "nothing", "other_head" or, by default, the merge.

    merge_exit is the exit code. It does not depend on what the merge did.
    """
    does = state.get("merge_does")
    if does != "nothing":
        pr.update(state="MERGED", mergeSha="f" * 40)
    if does == "other_head":
        pr["headSha"] = "e" * 40
    save(state)
    if state.get("merge_exit"):
        print("the merge call failed", file=sys.stderr)
    sys.exit(state.get("merge_exit", 0))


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
