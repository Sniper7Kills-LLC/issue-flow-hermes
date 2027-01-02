"""Tests for `projects.py update` and `projects.py version` (contract sections 12.67, 12.68, 12.72 and 12.165).

Each test has a temporary Hermes home with a real Git checkout at `plugins/issue-flow`. Its `install.sh` is a fake
that keeps the interface of section 12.65. The fake `hermes` of tests/fixtures/projects/ gives the boards.
No test runs the real installer, but `LockedRealInstaller`: it stops at its lock, before its first write.
"""

import contextlib
import datetime
import fcntl
import importlib.util
import io
import json
import os
import re
import shutil
import socket
import sqlite3
import string
import subprocess
import sys
import time
import unittest
from pathlib import Path
from unittest import mock

try:
    from tests.test_projects import (SCRIPT, TOKEN, Base, FakeDiscord, guide_mark, guide_message, insert_cards,
                                     make_board_file, timeless)
except ImportError:
    from test_projects import (SCRIPT, TOKEN, Base, FakeDiscord, guide_mark, guide_message, insert_cards,
                               make_board_file, timeless)

# FAKE_INSTALL_MODE: ok (default), restart, silent, killed, or `<exit code> <text for stderr>`.
# In that text, @LOOK@ is the path of the `--before-write` file.
# FAKE_INSTALL_OPEN: lines that come directly before the last line on stdout, also when the run fails.
# FAKE_INSTALL_SOURCE: the commit that applied.json gets, when it is not the one of the checkout.
# FAKE_START_BEFORE and FAKE_START_AFTER: a state of the fake hermes that comes into place before or after the call of
# the `--before-write` file. FAKE_START_ONCE: as FAKE_START_BEFORE, but only for the first call.
INSTALL = r'''#!/usr/bin/env bash
set -u
src=$(cd "$(dirname "$0")" && pwd)
{ printf '%s\0' "$@"; } > "$FAKE_INSTALL_LOG.args"
env -0 > "$FAKE_INSTALL_LOG.env"
pwd > "$FAKE_INSTALL_LOG.cwd"
echo call >> "$FAKE_INSTALL_LOG"
mode=${FAKE_INSTALL_MODE:-ok}
case $mode in
  [0-9]*) echo "a line before" >&2; text=${mode#* }; printf '%s\n' "${text//@LOOK@/$3}" >&2
          [ -z "${FAKE_INSTALL_OPEN:-}" ] || printf '%s\n' "$FAKE_INSTALL_OPEN"; exit "${mode%% *}";;
  silent) exit 7;;
  killed) kill -9 $$;;
esac
[ -z "${FAKE_START_BEFORE:-}" ] || cp "$FAKE_START_BEFORE" "$FAKE_HERMES_STATE"
[ ! -e "${FAKE_START_ONCE:-}" ] || mv "$FAKE_START_ONCE" "$FAKE_HERMES_STATE"
"$3"; code=$?
if [ "$code" != 0 ]; then
  echo "install.sh: stopped, nothing was changed: $3 ended with exit $code" >&2
  exit 3
fi
[ -z "${FAKE_START_AFTER:-}" ] || cp "$FAKE_START_AFTER" "$FAKE_HERMES_STATE"
commit=${FAKE_INSTALL_SOURCE:-$(git -C "$src" rev-parse HEAD)}
mkdir -p "$HERMES_HOME/issue-flow"
printf '{"version": 1, "commit": "%s", "appliedAt": "2026-12-26T14:00:00Z", "souls": {}}\n' "$commit" \
  > "$HERMES_HOME/issue-flow/applied.json"
echo "if-pm: installed"
[ -z "${FAKE_INSTALL_OPEN:-}" ] || printf '%s\n' "$FAKE_INSTALL_OPEN"
if [ "$mode" = restart ]; then
  echo "issue-flow v7.8.9 (${commit:0:7}) is installed. Restart the gateway: the Python files of a plugin changed."
else
  echo "issue-flow v7.8.9 (${commit:0:7}) is installed. No restart is needed."
fi
'''
OLD = "0123456789abcdef0123456789abcdef01234567"
NEWER = "fedcba9876543210fedcba9876543210fedcba98"
TIME = re.compile(r"\d{4}-\d\d-\d\dT\d\d:\d\d:\d\dZ")
EARLIER = "2026-12-01T10:00:00Z"
NEED_RESTART = (" Restart the gateway of this machine, and `hermes serve` or `hermes dashboard` when one runs: "
                "a plugin of issue-flow still runs the old version.")
NOT_LOADED = " The gateway did not load the plugins again: {}."
# What `update` says when the fake `hermes` keeps its default answer to the reload (contract 12.181).
RESTART = NOT_LOADED.format("the plugin in the gateway is older") + NEED_RESTART
RELOAD = ["-p", "default", "issue-flow-reload-plugins"]
NEXT = " It comes into use at the next quiet moment."
STOPPED = "install.sh: stopped, nothing was changed: "
SOURCE = "https://github.com/Sniper7Kills-LLC/issue-flow-hermes.git"
BOARDS = ["kanban", "boards", "list", "--json"]
OFF = ("issue-flow was uninstalled on this machine, and nothing is updated. "
       "Remove the plugin: hermes -p default plugins remove issue-flow")
GUARD = "the guard of if-worker is not registered, because its config.yaml has other pre_tool_call hooks"


def load_projects():
    """Return a new copy of scripts/projects.py as a module, so that a test can change its constants."""
    spec = importlib.util.spec_from_file_location("projects_under_test", SCRIPT)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


class UpdateBase(Base):
    def setUp(self):
        super().setUp()
        for key in list(self.env):
            if key.startswith(("HERMES_", "_HERMES_", "FAKE_INSTALL_", "FAKE_START_")):
                del self.env[key]
        self.install_log = self.tmp / "install.log"
        self.env["FAKE_INSTALL_LOG"] = str(self.install_log)
        self.flow = self.home / "issue-flow"
        self.checkout = self.home / "plugins" / "issue-flow"

    def make_checkout(self):
        self.checkout.mkdir(parents=True)
        self.git("init", "-q", cwd=self.checkout)
        (self.checkout / "install.sh").write_text(INSTALL)
        self.git("add", "-A", cwd=self.checkout)
        self.git("commit", "-q", "-m", "one", cwd=self.checkout)
        self.commit = self.git("rev-parse", "HEAD", cwd=self.checkout).strip()
        self.new = f"issue-flow {self.commit[:7]}"

    def write(self, name, data):
        self.flow.mkdir(exist_ok=True)
        (self.flow / name).write_text(data if isinstance(data, str) else json.dumps(data))

    def apply(self, commit):
        self.write("applied.json", {"version": 1, "commit": commit, "appliedAt": EARLIER, "souls": {}})

    def stored(self):
        return json.loads((self.flow / "update.json").read_text())


class UpdateCommandBase(UpdateBase):
    def setUp(self):
        super().setUp()
        self.make_checkout()
        self.projects({"slug": "one", "board": "if-one"}, {"slug": "two", "board": "if-two"})
        self.cards()

    def projects(self, *entries):
        self.write("projects.json", {"version": 1, "projects": list(entries), "clients": []})

    def state_of(self, **running):
        """A state of the fake hermes. `one="t_1"` is a running card on the board `if-one`."""
        boards = {b: {"slug": b, "name": b, "archived": False, "default_workdir": None} for b in ("if-one", "if-two")}
        cards = {b: [{"id": "t_0", "title": "a private title", "status": "ready", "created_at": 1}] for b in boards}
        for name, card in running.items():
            cards[f"if-{name}"].append({"id": card, "title": "a private title", "status": "running", "created_at": 2})
        return {"boards": boards, "cards": cards}

    def cards(self, **running):
        self.state.write_text(json.dumps(self.state_of(**running)))

    def later(self, **running):
        """The path of a state that the fake install.sh brings into place."""
        path = self.tmp / "later.json"
        path.write_text(json.dumps(self.state_of(**running)))
        return str(path)

    def reads(self):
        """The boards that were read, in the order of the calls. The calls for the list of boards are left out."""
        return [argv[2] for argv in self.calls() if argv != BOARDS]

    def installs(self):
        return len(self.install_log.read_text().splitlines()) if self.install_log.exists() else 0

    def assert_stored(self, state, message, restart_since, checkout, points=(), before=()):
        """The whole `update.json`. `points` is `open`, and `before` is `openBefore`, which is there only with a point."""
        stored = self.stored()
        self.assertRegex(stored["at"], TIME)
        since = stored["at"] if restart_since == "now" else restart_since
        whole = {"version": 1, "at": stored["at"], "state": state, "checkout": checkout, "message": message,
                 "restartSince": since, "open": list(points)}
        if before:
            whole["openBefore"] = list(before)
        if state == "waiting":
            waits = stored["waitingSince"]["at"]
            self.assertRegex(waits, TIME)
            whole["waitingSince"] = {"checkout": checkout, "at": waits, "told": False}
        self.assertEqual(stored, whole)

    def no_folder_left(self):
        names = {path.name for path in self.flow.iterdir()}
        self.assertLessEqual(names, {"projects.json", "applied.json", "update.json"})

    def updates(self, state, message, applied=None, restart=False, since=None, points=(), before=(), checkout="", **env):
        """`update` exits with 0. The whole object, the whole `update.json`, and no folder that stays."""
        out = self.ok("update", env=env)
        checkout = self.commit if checkout == "" else checkout
        self.assertEqual(out, {"state": state, "applied": applied, "checkout": checkout, "restart": restart,
                               "message": message, "open": list(points)})
        self.assert_stored(state, message, since, checkout, points, before)
        self.no_folder_left()

    def update_fails(self, message, since=None, checkout="", before=(), points=(), **env):
        """`update` exits with 1. The open points are in its last sentence and in `open`, and not in the stored message."""
        count = "1 point needs" if len(points) == 1 else f"{len(points)} points need"
        more = f". {count} a person: {'; '.join(points)}." if points else ""
        r = self.cli("update", env=env)
        self.assertEqual((r.returncode, r.stdout, r.stderr), (1, "", f"projects.py: {message}{more}\n"))
        self.assert_stored("failed", message, since, self.commit if checkout == "" else checkout, points, before)
        self.no_folder_left()


class UpdateStates(UpdateCommandBase):
    def test_current_when_the_checkout_has_the_commit_in_use(self):
        self.apply(self.commit)
        self.cards(one="t_1")
        self.updates("current", f"{self.new} is in use.", applied=self.commit)
        self.assertEqual((self.installs(), self.reads()), (0, []))

    def test_waits_for_a_running_card_and_does_not_call_the_installer(self):
        self.apply(OLD)
        self.cards(one="t_1", two="t_2")
        self.updates("waiting", f"{self.new} is here and not in use yet: the card t_1 on the board if-one is running."
                     + NEXT, applied=OLD)
        self.assertEqual(self.installs(), 0)

    def test_waits_for_a_board_that_cannot_be_read(self):
        self.fake_state(fail=["--board if-two"])
        self.updates("waiting", f"{self.new} is here and not in use yet: the board if-two cannot be read." + NEXT)
        self.assertEqual(self.installs(), 0)

    def test_waits_when_hermes_cannot_run(self):
        self.updates("waiting", f"{self.new} is here and not in use yet: the board if-one cannot be read." + NEXT,
                     ISSUE_FLOW_HERMES_BIN=str(self.tmp / "no-hermes"))
        self.assertEqual(self.installs(), 0)

    def test_names_the_first_project_of_the_registry(self):
        self.projects({"slug": "two", "board": "if-two"}, {"slug": "one", "board": "if-one"})
        self.cards(one="t_1", two="t_2")
        self.updates("waiting", f"{self.new} is here and not in use yet: the card t_2 on the board if-two is running."
                     + NEXT)

    def test_applies_without_a_restart(self):
        self.apply(OLD)
        self.updates("applied", f"{self.new} is in use.", applied=self.commit)
        self.assertEqual(sorted(self.reads()), ["if-one"] * 3 + ["if-two"] * 3)

    def test_applies_with_a_restart(self):
        self.updates("applied", f"{self.new} is in use." + RESTART, applied=self.commit, restart=True, since="now",
                     FAKE_INSTALL_MODE="restart")

    def test_applies_without_a_registry(self):
        (self.flow / "projects.json").unlink()
        self.updates("applied", f"{self.new} is in use.", applied=self.commit)
        self.assertEqual(self.reads(), [])

    def test_names_the_commit_that_the_installer_took(self):
        self.commit, before = NEWER, self.commit
        self.assertNotEqual(before, NEWER)
        self.updates("applied", f"issue-flow {NEWER[:7]} is in use.", applied=NEWER, FAKE_INSTALL_SOURCE=NEWER)

    def test_stopped_for_another_reason(self):
        self.apply(OLD)
        reason = "the profile if-new is missing; run install.sh --all --create-profiles by hand"
        self.updates("stopped", f"{self.new} is here and not in use: {reason}.", applied=OLD,
                     FAKE_INSTALL_MODE="3 " + STOPPED + reason)

    def test_a_second_run_at_the_same_time_is_stopped(self):
        self.updates("stopped", f"{self.new} is here and not in use: another run of install.sh is at work.",
                     FAKE_INSTALL_MODE="3 " + STOPPED + "another run of install.sh is at work")

    def test_a_registry_that_cannot_be_read_fails_before_the_installer(self):
        self.write("projects.json", "[]")
        self.fails("update", text="is not a JSON object")
        self.assertEqual(self.installs(), 0)
        self.assertFalse((self.flow / "update.json").exists())


class UpdateFailures(UpdateCommandBase):
    def failure(self, line):
        return f"{self.new} is not completely in place: {line}; run projects.py update again"

    def test_the_last_line_of_a_failed_installer(self):
        self.apply(OLD)
        self.update_fails(self.failure("install.sh: cp failed"), FAKE_INSTALL_MODE="1 install.sh: cp failed")

    def test_a_failure_without_a_line(self):
        self.update_fails(self.failure("install.sh ended with exit 7"), FAKE_INSTALL_MODE="silent")
        self.update_fails(self.failure("install.sh ended with exit -9"), FAKE_INSTALL_MODE="killed")

    def test_exit_3_without_the_line_of_a_stop_is_a_failure(self):
        self.update_fails(self.failure("something else"), FAKE_INSTALL_MODE="3 something else")

    def test_an_address_is_shown_without_its_secret(self):
        for address, shown in (("https://will:pass@w0rd@example.com/x", "https://***@example.com/x"),
                               ("https://example.com/x?access_token=secret", "https://example.com/x")):
            self.update_fails(self.failure(f"cannot read {shown}"), FAKE_INSTALL_MODE=f"1 cannot read {address}")
            self.updates("stopped", f"{self.new} is here and not in use: cannot read {shown}.",
                         FAKE_INSTALL_MODE=f"3 {STOPPED}cannot read {address}")

    def test_no_checkout(self):
        self.checkout.rename(self.tmp / "away")
        self.update_fails(f"there is no tracked install: {self.checkout} is missing", checkout=None)
        self.assertEqual((self.installs(), self.reads()), (0, []))

    def test_a_folder_that_is_no_checkout(self):
        (self.checkout / ".git").rename(self.tmp / "git-away")
        self.git("init", "-q", cwd=self.home)        # a repository above the folder is not the checkout
        self.git("add", "plugins", cwd=self.home)
        self.git("commit", "-q", "-m", "home", cwd=self.home)
        self.update_fails(f"there is no tracked install: the commit of {self.checkout} cannot be read", checkout=None)

    def test_the_random_part_of_a_folder_name_is_not_shown(self):
        """The names of the folder of install.sh and of the one for the `--before-write` file change at each run."""
        for name in ("aB3xY9", "Zz0000"):
            self.update_fails(self.failure(f"cp: cannot write {self.home}/.issue-flow-install.*/plugin/x"),
                              FAKE_INSTALL_MODE=f"1 cp: cannot write {self.home}/.issue-flow-install.{name}/plugin/x")
            self.updates("stopped", f"{self.new} is here and not in use: {self.flow}/update-*/look ended with exit 1.",
                         FAKE_INSTALL_MODE=f"3 {STOPPED}@LOOK@ ended with exit 1")

    def test_a_name_without_a_random_part_stays(self):
        text = f"{self.home}/.issue-flow-install.example {self.flow}/update-notes.txt /x/issue-flow/update-abcd1234"
        self.update_fails(self.failure(text), FAKE_INSTALL_MODE=f"1 {text}")


class UpdateLooks(UpdateCommandBase):
    def test_a_card_that_starts_between_the_first_and_the_second_look(self):
        self.apply(OLD)
        self.updates("waiting", f"{self.new} is here and not in use yet: the card t_2 on the board if-two is running."
                     + NEXT, applied=OLD, FAKE_START_BEFORE=self.later(two="t_2"))
        self.assertEqual(self.installs(), 1)

    def test_a_board_that_cannot_be_read_at_the_second_look(self):
        path = self.tmp / "later.json"
        path.write_text(json.dumps(dict(self.state_of(), fail=["--board if-one"])))
        self.updates("waiting", f"{self.new} is here and not in use yet: the board if-one cannot be read." + NEXT,
                     FAKE_START_BEFORE=str(path))
        self.assertEqual(self.installs(), 1)

    def test_a_card_that_starts_after_the_second_look(self):
        started = " The card t_1 on the board if-one started during the update; look at its result with care."
        self.updates("applied", f"{self.new} is in use." + started, applied=self.commit,
                     FAKE_START_AFTER=self.later(one="t_1"))
        self.apply(OLD)
        self.cards()
        self.updates("applied", f"{self.new} is in use." + started + RESTART, applied=self.commit, restart=True,
                     since="now", FAKE_INSTALL_MODE="restart", FAKE_START_AFTER=self.later(one="t_1"))

    def test_a_board_that_cannot_be_read_at_the_third_look_gives_no_sentence(self):
        path = self.tmp / "later.json"
        path.write_text(json.dumps(dict(self.state_of(), fail=["--board if-one"])))
        self.updates("applied", f"{self.new} is in use.", applied=self.commit, FAKE_START_AFTER=str(path))
        self.apply(OLD)
        self.cards()
        path.write_text(json.dumps(dict(self.state_of(two="t_2"), fail=["--board if-one"])))
        self.updates("applied", f"{self.new} is in use. The card t_2 on the board if-two started during the update; "
                     "look at its result with care.", applied=self.commit, FAKE_START_AFTER=str(path))

    def test_reads_only_the_boards_of_this_machine_and_each_one_once(self):
        self.projects({"slug": "far", "board": "if-far", "owner": "laptop"}, {"slug": "none", "board": None},
                      {"slug": "one", "board": "if-one", "owner": "local"}, {"slug": "again", "board": "if-one"})
        self.cards(one="t_1")
        self.updates("waiting", f"{self.new} is here and not in use yet: the card t_1 on the board if-one is running."
                     + NEXT)
        self.assertEqual(self.calls(), [BOARDS, ["kanban", "--board", "if-one", "list", "--json"]])


class BoardGone(UpdateCommandBase):
    """A board of the registry that Hermes does not have (contract 12.72)."""

    POINT = "the board if-old of the project old is not there"
    ONE = ["kanban", "--board", "if-one", "list", "--json"]

    def setUp(self):
        super().setUp()
        self.projects({"slug": "old", "board": "if-old"}, {"slug": "one", "board": "if-one"})

    def test_it_does_not_stop_the_update_and_is_an_open_point(self):
        self.updates("applied", f"{self.new} is in use. 1 point needs a person: {self.POINT}.", applied=self.commit,
                     points=[self.POINT])
        self.assertEqual(self.calls(), [BOARDS, self.ONE] * 3)

    def test_a_running_card_on_another_board_still_waits(self):
        self.cards(one="t_1")
        self.updates("waiting", f"{self.new} is here and not in use yet: the card t_1 on the board if-one is running."
                     + NEXT)
        self.assertEqual((self.calls(), self.installs()), ([BOARDS, self.ONE], 0))

    def test_a_list_that_cannot_be_read_makes_no_board_gone(self):
        message = f"{self.new} is here and not in use yet: the board if-old cannot be read." + NEXT
        self.fake_state(fail=["boards list"])
        self.updates("waiting", message)
        self.assertEqual(sorted(self.reads()), ["if-old", "if-one"])
        spy = self.tmp / "spy"
        for answer in ("", "no json", "{}", "[]", "[1]", '[{"name": "x"}]'):
            with self.subTest(answer):
                spy.write_text(f"#!/bin/sh\ncase \"$*\" in *\"kanban boards\"*) echo '{answer}'; exit 0;; esac\n"
                               f"exec '{self.env['ISSUE_FLOW_HERMES_BIN']}' \"$@\"\n")
                spy.chmod(0o755)
                self.updates("waiting", message, ISSUE_FLOW_HERMES_BIN=str(spy))
        self.assertEqual(self.installs(), 0)

    def test_a_list_that_cannot_be_read_at_the_third_look_gives_no_point(self):
        path = self.tmp / "later.json"
        path.write_text(json.dumps(dict(self.state_of(), fail=["boards list"])))
        self.updates("applied", f"{self.new} is in use.", applied=self.commit, FAKE_START_AFTER=str(path))

    def test_a_board_in_the_list_that_cannot_be_read_still_waits(self):
        self.fake_state(fail=["--board if-one"])
        self.updates("waiting", f"{self.new} is here and not in use yet: the board if-one cannot be read." + NEXT)

    def test_an_archived_board_is_gone(self):
        state = self.state_of()
        state["boards"]["if-old"] = dict(state["boards"]["if-one"], slug="if-old", archived=True)
        self.state.write_text(json.dumps(state))
        self.updates("applied", f"{self.new} is in use. 1 point needs a person: {self.POINT}.", applied=self.commit,
                     points=[self.POINT])

    def test_a_board_name_in_upper_case_is_not_gone(self):
        """Hermes takes such a name, and it lists the board in lower case."""
        self.projects({"slug": "one", "board": "IF-One"})
        self.updates("waiting", f"{self.new} is here and not in use yet: the board IF-One cannot be read." + NEXT)

    def test_a_board_of_two_projects_is_one_point_after_the_ones_of_the_installer(self):
        self.projects({"slug": "old", "board": "if-old"}, {"slug": "again", "board": "if-old"},
                      {"slug": "far", "board": "if-far", "owner": "laptop"}, {"slug": "one", "board": "if-one"})
        self.updates("applied", f"{self.new} is in use. 2 points need a person: {GUARD}; {self.POINT}.",
                     applied=self.commit, points=[GUARD, self.POINT], FAKE_INSTALL_OPEN=f"OPEN: {GUARD}")


class OpenPoints(UpdateCommandBase):
    """The lines `OPEN: ` of install.sh (contract 12.71 and 12.72)."""

    ONE = f" 1 point needs a person: {GUARD}."

    def setUp(self):
        super().setUp()
        self.soul = ("the SOUL.md of if-pm was edited and stays; the new text is in "
                     f"{self.checkout}/profiles/if-pm/SOUL.md")

    def test_one_point(self):
        self.updates("applied", f"{self.new} is in use." + self.ONE, applied=self.commit, points=[GUARD],
                     FAKE_INSTALL_OPEN=f"OPEN: {GUARD}")
        self.updates("current", f"{self.new} is in use." + self.ONE, applied=self.commit, points=[GUARD])
        self.updates("current", f"{self.new} is in use." + self.ONE, applied=self.commit, points=[GUARD])

    def test_two_points_after_the_other_sentences(self):
        text = f" 2 points need a person: {self.soul}; {GUARD}."
        started = " The card t_1 on the board if-one started during the update; look at its result with care."
        self.updates("applied", f"{self.new} is in use." + started + RESTART + text, applied=self.commit, restart=True,
                     since="now", points=[self.soul, GUARD], FAKE_INSTALL_MODE="restart",
                     FAKE_START_AFTER=self.later(one="t_1"), FAKE_INSTALL_OPEN=f"OPEN: {self.soul}\nOPEN: {GUARD}")
        self.updates("current", f"{self.new} is in use." + text, applied=self.commit, points=[self.soul, GUARD],
                     since=self.stored()["restartSince"])

    def test_a_result_for_another_commit_in_between(self):
        """The next `current` has the points of the last `applied`. The next `applied` has only its own."""
        self.ok("update", env={"FAKE_INSTALL_OPEN": f"OPEN: {GUARD}"})
        first = self.commit
        self.git("commit", "-q", "--allow-empty", "-m", "two", cwd=self.checkout)
        second = self.git("rev-parse", "HEAD", cwd=self.checkout).strip()

        def use(commit):
            self.git("checkout", "-q", commit, cwd=self.checkout)
            self.commit, self.new = commit, f"issue-flow {commit[:7]}"

        def waits():
            self.cards(one="t_1")
            self.updates("waiting", f"{self.new} is here and not in use yet: the card t_1 on the board if-one is "
                                    "running." + NEXT, applied=first, before=[GUARD])
            self.cards()

        def stops():
            self.updates("stopped", f"{self.new} is here and not in use: why.", applied=first, before=[GUARD],
                         FAKE_INSTALL_MODE=f"3 {STOPPED}why")

        def fails():
            self.update_fails(f"{self.new} is not completely in place: why; run projects.py update again",
                              before=[GUARD], FAKE_INSTALL_MODE="1 why")

        for between in ((waits,), (stops,), (fails,), (waits, waits, stops, fails, waits)):
            with self.subTest([step.__name__ for step in between]):
                use(second)
                for step in between:
                    step()
                use(first)
                self.updates("current", f"{self.new} is in use." + self.ONE, applied=first, points=[GUARD])
        use(second)
        waits()
        self.updates("applied", f"{self.new} is in use.", applied=second)
        self.updates("current", f"{self.new} is in use.", applied=second)

    AT = "2026-12-10T10:00:00Z"
    LATER = "2026-12-10T10:00:01Z"

    def record(self, applied_at, key="open", at=AT, **more):
        """An `update.json` with one point, and an `applied.json` with the commit of the checkout."""
        self.write("update.json", {"version": 1, "at": at, "state": "applied" if key == "open" else "waiting",
                                   "checkout": self.commit, "message": "x", "restartSince": None, "open": [],
                                   key: [GUARD]})
        self.write("applied.json", dict({"version": 1, "commit": self.commit, "appliedAt": applied_at, "souls": {}},
                                        **more))

    def test_a_run_by_hand_after_the_last_result_takes_the_points_away(self):
        for key in ("open", "openBefore"):
            with self.subTest(key):
                self.record(self.LATER, key)
                self.updates("current", f"{self.new} is in use.", applied=self.commit)

    def test_the_points_stay_without_a_later_run_by_hand(self):
        """An earlier time, the same time, and times that cannot be read."""
        for applied_at in (EARLIER, self.AT, "tomorrow", "2026-13-10T10:00:00Z", "", None, 5):
            for key in ("open", "openBefore"):
                with self.subTest(applied_at=applied_at, key=key):
                    self.record(applied_at, key)
                    self.updates("current", f"{self.new} is in use." + self.ONE, applied=self.commit, points=[GUARD])
        for at in ("yesterday", None):
            with self.subTest(at=at):
                self.record(self.LATER, at=at)
                self.updates("current", f"{self.new} is in use." + self.ONE, applied=self.commit, points=[GUARD])

    def test_a_waiting_after_a_run_by_hand_does_not_keep_the_points(self):
        """Its own time is later than the run by hand, so the next `current` could not see that run."""
        self.record(self.LATER, commit=OLD)
        self.cards(one="t_1")
        self.updates("waiting", f"{self.new} is here and not in use yet: the card t_1 on the board if-one is running."
                     + NEXT, applied=OLD)

    def test_a_run_that_did_not_end_is_no_run_by_hand(self):
        """install.sh writes the time also before its first rename, but then without a commit (contract 12.65)."""
        self.record(self.LATER, commit=None, unfinished={"restart": False, "souls": {}})
        self.update_fails(f"{self.new} is not completely in place: why; run projects.py update again",
                          before=[GUARD], FAKE_INSTALL_MODE="1 why")

    def test_a_point_is_shown_without_a_secret_and_without_a_random_name(self):
        shown = f"cannot read https://***@example.com/x in {self.home}/.issue-flow-install.*/x"
        self.updates("applied", f"{self.new} is in use. 1 point needs a person: {shown}.", applied=self.commit,
                     points=[shown], FAKE_INSTALL_OPEN="OPEN: cannot read https://will:pass@w0rd@example.com/x?token=s "
                                                       f"in {self.home}/.issue-flow-install.aB3xY9/x")


class PointsOfAFailedRun(UpdateCommandBase):
    """The lines `OPEN: ` of a run that failed (contract 12.90)."""

    MOVED = ("the skill issue-flow-worker of if-worker was changed; the old folder is in "
             "/x/profiles/if-worker/replaced-skills/issue-flow-worker-20261226T221530Z")
    LAST = "the files are in place, but a call of hermes failed. Run it again. No restart is needed"

    def fails(self, points, own, before=(), last=LAST):
        self.update_fails(f"{self.new} is not completely in place: install.sh: {last}; run projects.py update again",
                          points=points, before=before, FAKE_INSTALL_MODE=f"1 install.sh: {last}",
                          FAKE_INSTALL_OPEN="\n".join(f"OPEN: {point}" for point in own))

    def in_use(self, state, points, own=(), before=()):
        sentence = {0: "", 1: " 1 point needs a person: ", 2: " 2 points need a person: "}[len(points)]
        self.updates(state, f"{self.new} is in use." + (sentence + "; ".join(points) + "." if points else ""),
                     applied=self.commit, points=points, before=before,
                     FAKE_INSTALL_OPEN="\n".join(f"OPEN: {point}" for point in own))

    def test_the_failed_run_and_the_next_good_one_name_the_folder(self):
        self.apply(OLD)
        self.fails([self.MOVED], [self.MOVED])
        self.in_use("applied", [self.MOVED])
        self.in_use("current", [self.MOVED])
        self.apply(OLD)
        self.in_use("applied", [])

    def test_they_come_before_the_points_of_the_good_run_and_each_text_is_there_once(self):
        self.fails([self.MOVED, GUARD], [self.MOVED, GUARD])
        self.in_use("applied", [self.MOVED, GUARD], [GUARD])
        self.apply(OLD)
        self.fails([self.MOVED], [self.MOVED], before=[self.MOVED, GUARD])
        self.in_use("applied", [self.MOVED, GUARD], [GUARD])

    def test_they_stay_through_each_result_in_between(self):
        self.ok("update", env={"FAKE_INSTALL_OPEN": "OPEN: older"})
        self.apply(None)
        self.fails([self.MOVED], [self.MOVED], before=["older"])
        self.cards(one="t_1")
        for _ in range(2):
            self.updates("waiting", f"{self.new} is here and not in use yet: the card t_1 on the board if-one is running."
                         + NEXT, points=[self.MOVED], before=["older"])
        self.cards()
        # A run that stops changes nothing, so it has no points of its own.
        self.updates("stopped", f"{self.new} is here and not in use: why.", points=[self.MOVED], before=["older"],
                     FAKE_INSTALL_MODE=f"3 {STOPPED}why", FAKE_INSTALL_OPEN=f"OPEN: {GUARD}")
        self.fails([self.MOVED, GUARD], [GUARD, self.MOVED], before=["older"])
        self.fails([self.MOVED, GUARD], [], before=["older"])
        self.in_use("applied", [self.MOVED, GUARD])

    def test_a_way_back_to_the_version_in_use_has_both_kinds(self):
        """A run can fail after it moved a folder and before it writes applied.json."""
        self.ok("update", env={"FAKE_INSTALL_OPEN": f"OPEN: {GUARD}"})
        first = self.commit
        self.git("commit", "-q", "--allow-empty", "-m", "two", cwd=self.checkout)
        self.commit = self.git("rev-parse", "HEAD", cwd=self.checkout).strip()
        self.new = f"issue-flow {self.commit[:7]}"
        self.fails([self.MOVED], [self.MOVED], before=[GUARD])
        self.git("checkout", "-q", first, cwd=self.checkout)
        self.commit, self.new = first, f"issue-flow {first[:7]}"
        self.in_use("current", [self.MOVED, GUARD])

    def test_a_run_by_hand_and_an_uninstall_take_them_away(self):
        stored = {"version": 1, "at": "2026-12-10T10:00:00Z", "state": "failed", "checkout": self.commit, "message": "x",
                  "restartSince": None, "open": [self.MOVED]}
        self.write("update.json", stored)
        self.write("applied.json", {"version": 1, "commit": self.commit, "appliedAt": "2026-12-10T10:00:01Z", "souls": {}})
        self.in_use("current", [])
        waiting = f"{self.new} is here and not in use yet: the card t_1 on the board if-one is running." + NEXT
        self.write("update.json", dict(stored, state="waiting", message=waiting))
        self.write("applied.json", {"version": 1, "commit": OLD, "appliedAt": "2026-12-10T10:00:01Z", "souls": {}})
        self.cards(one="t_1")
        self.updates("waiting", waiting, applied=OLD)
        self.write("update.json", stored)
        self.write("applied.json", {"version": 1, "commit": None, "uninstalled": True})
        self.updates("off", OFF)

    def test_a_last_line_with_a_full_stop_has_none_in_the_sentence(self):
        folder = "/x/profiles/if-worker/skills/issue-flow-worker"
        line = (f"the skill folder {folder} cannot be moved: the right to write is missing; run: chmod u+w {folder}. "
                "Nothing was changed")
        self.apply(OLD)
        self.update_fails(f"{self.new} is not completely in place: {line}; run projects.py update again",
                          FAKE_INSTALL_MODE=f"1 {line}.")


class ReloadedPlugins(UpdateCommandBase):
    """Contract 12.181: after changed Python files, `update` asks the gateway one time to load them again."""

    def answers(self, answer):
        self.fake_state(reloadPlugins=answer)

    def asked(self):
        return [argv[3:] for argv in self.calls() if argv[:3] == RELOAD]

    def homes(self, *profiles):
        return [str(self.home), *(str(self.home / "profiles" / name) for name in profiles)]

    def earlier_restart(self):
        self.write("update.json", {"version": 1, "at": EARLIER, "state": "applied", "checkout": OLD,
                                   "message": "issue-flow 0123456 is in use.", "restartSince": EARLIER, "open": []})

    def test_the_readme_says_which_plugins_an_update_loads_again(self):
        """Contract 12.199: the sentence of the row on the Python files of a plugin."""
        readme = (Path(__file__).resolve().parent.parent / "README.md").read_text(encoding="utf-8")
        row = next(line for line in readme.splitlines() if line.startswith("| The Python files of a plugin changed"))
        self.assertIn("It loads all plugins of the default profile, the PM profile and each profile with the oversight "
                      "plugin again, and not only those of issue-flow: changed code of another plugin in the same profile "
                      "comes into use, too.", row)

    def test_loaded_plugins_need_no_restart_and_end_an_older_one(self):
        for gateway in ("running", "absent"):
            with self.subTest(gateway=gateway):
                self.apply(OLD)
                self.earlier_restart()
                self.answers({"reloaded": True, "gateway": gateway})
                self.updates("applied", f"{self.new} is in use.", applied=self.commit, restart=False, since=None,
                             FAKE_INSTALL_MODE="restart")

    def test_a_load_that_worked_ends_without_the_restart_note(self):
        self.apply(OLD)
        self.answers({"reloaded": True, "gateway": "running"})
        self.updates("applied", f"{self.new} is in use.", applied=self.commit, restart=False, since=None,
                     FAKE_INSTALL_MODE="restart")

    def test_a_run_that_is_killed_during_the_question_keeps_the_restart_note(self):
        """The fake `hermes` kills `projects.py` at the call that asks the gateway (contract 12.183)."""
        self.apply(OLD)
        real, stop = self.env["ISSUE_FLOW_HERMES_BIN"], self.tmp / "stop"
        stop.write_text(f'#!/bin/sh\ncase "$*" in "{" ".join(RELOAD)}"*) kill -9 $PPID; exit 1;; esac\n'
                        f'exec "{real}" "$@"\n')
        stop.chmod(0o755)
        r = self.cli("update", env={"FAKE_INSTALL_MODE": "restart", "ISSUE_FLOW_HERMES_BIN": str(stop)})
        self.assertEqual((r.returncode, r.stdout), (-9, ""))
        self.assert_stored("applied", f"{self.new} is in use." + NEED_RESTART, "now", self.commit)
        since = self.stored()["restartSince"]
        self.updates("current", f"{self.new} is in use.", applied=self.commit, since=since)

    def test_each_answer_that_did_not_load_them_asks_for_a_restart(self):
        for answer, reason in (
                ({"reloaded": False, "reason": "the gateway still runs the old page"},
                 "the gateway still runs the old page"),
                ({"failed": "GatewayUnavailableError"}, "it answered GatewayUnavailableError"),
                (2, "hermes ended with code 2")):
            with self.subTest(reason=reason):
                self.apply(OLD)
                self.answers(answer)
                self.updates("applied", f"{self.new} is in use." + NOT_LOADED.format(reason) + NEED_RESTART,
                             applied=self.commit, restart=True, since="now", FAKE_INSTALL_MODE="restart")

    def test_no_answer_in_the_time_limit(self):
        """The real limit is 90 seconds. The test gives the fake `hermes` half a second instead."""
        self.answers("hang")
        module, real, limits = load_projects(), subprocess.run, []

        def short(argv, **how):
            if argv[1:4] == RELOAD:
                limits.append(how["timeout"])
                how["timeout"] = 0.5
            return real(argv, **how)

        out = io.StringIO()
        with mock.patch.dict(os.environ, dict(self.env, FAKE_INSTALL_MODE="restart"), clear=True), \
                mock.patch.object(module.subprocess, "run", short), contextlib.redirect_stdout(out):
            code = module.main(["--hermes-home", str(self.home), "update"])
        self.assertIn(code, (None, 0))
        self.assertEqual([90], limits)
        message = f"{self.new} is in use." + NOT_LOADED.format("no answer in 90 seconds") + NEED_RESTART
        self.assertEqual({"state": "applied", "applied": self.commit, "checkout": self.commit, "restart": True,
                          "message": message, "open": []}, json.loads(out.getvalue()))
        self.assert_stored("applied", message, "now", self.commit)

    def test_asks_once_with_the_homes_of_the_default_and_the_pm_profile(self):
        self.ok("update", env={"FAKE_INSTALL_MODE": "restart"})
        self.assertEqual([self.homes("if-pm")], self.asked())

    def test_names_the_pm_profile_of_the_settings(self):
        self.write("settings.json", {"pmProfile": "lead"})
        self.ok("update", env={"FAKE_INSTALL_MODE": "restart"})
        self.assertEqual([self.homes("lead")], self.asked())

    def test_names_each_profile_that_has_the_oversight_plugin(self):
        source = self.home / "plugins" / "issue-flow-oversight"
        source.mkdir(parents=True)
        for name in ("planner", "if-pm", "gone"):
            (self.home / "profiles" / name / "plugins").mkdir(parents=True)
        (self.home / "profiles" / "planner" / "plugins" / "issue-flow-oversight").symlink_to(source)
        (self.home / "profiles" / "if-pm" / "plugins" / "issue-flow-oversight").symlink_to(source)
        (self.home / "profiles" / "gone" / "plugins" / "issue-flow-oversight").symlink_to(self.tmp / "nowhere")
        self.ok("update", env={"FAKE_INSTALL_MODE": "restart"})
        self.assertEqual([self.homes("if-pm", "planner")], self.asked())

    def test_does_not_ask_without_changed_python_files(self):
        self.ok("update")
        self.assertEqual([], self.asked())
        self.ok("update", env={"FAKE_INSTALL_MODE": "restart"})     # the commit is in use already
        self.assertEqual([], self.asked())


class Uninstalled(UpdateCommandBase):
    """`install.sh --uninstall` wrote `uninstalled` into applied.json (contract 12.71 and 12.72)."""

    def setUp(self):
        super().setUp()
        self.write("applied.json", {"version": 1, "commit": None, "appliedAt": EARLIER, "souls": {},
                                    "uninstalled": True})

    def test_update_does_nothing(self):
        self.cards(one="t_1")
        before = {path: path.read_bytes() for path in self.home.rglob("*") if path.is_file()}
        self.updates("off", OFF)
        (self.flow / "update.json").rename(self.tmp / "update.json")
        self.assertEqual({path: path.read_bytes() for path in self.home.rglob("*") if path.is_file()}, before)
        self.assertEqual((self.installs(), self.calls()), (0, []))

    def test_without_a_checkout_it_is_no_failure(self):
        self.checkout.rename(self.tmp / "away")
        self.updates("off", OFF, checkout=None)

    def test_the_open_points_of_before_are_gone(self):
        self.write("update.json", {"version": 1, "state": "applied", "message": "x", "open": [GUARD]})
        self.updates("off", OFF)

    def test_only_true_counts(self):
        self.write("applied.json", {"version": 1, "commit": self.commit, "uninstalled": "no"})
        self.updates("current", f"{self.new} is in use.", applied=self.commit)

    def test_version_says_it(self):
        self.updates("off", OFF)
        self.assertEqual(self.ok("version"), {
            "applied": None, "checkout": self.commit, "pinned": None, "mainAhead": None, "latest": None,
            "message": f"{OFF}. The checkout has {self.commit[:7]}, which is not in use yet. "
                       "Hermes has not looked at main for this version yet.", "update": self.stored(),
            "restartDue": False})
        self.assertEqual((self.installs(), self.calls()), (0, []))


class InstallerCall(UpdateCommandBase):
    SHELL = {"HERMES_HOME": "/another/home", "HERMES_KANBAN_TASK": "t_9", "HERMES_KANBAN_DB": "/another/kanban.db",
             "HERMES_KANBAN_BOARD": "if-other", "HERMES_PROFILE": "if-worker", "HERMES_SESSION_ID": "s",
             "HERMES_DELEGATED_CHILD_CONTEXT": "1", "_HERMES_GATEWAY": "1",
             "HERMES_KANBAN_HOME": "/shared/boards", "HERMES_RUNTIME_DIR": "/opt/runtime"}

    def test_the_arguments_and_the_environment(self):
        self.updates("applied", f"{self.new} is in use.", applied=self.commit, **self.SHELL)
        args = (self.tmp / "install.log.args").read_text().split("\0")[:-1]
        self.assertEqual(args[:2], ["--update", "--before-write"])
        self.assertEqual(len(args), 3)
        self.assertRegex(args[2], "^" + re.escape(str(self.flow)) + "/update-[^/]+/look$")
        env = dict(item.split("=", 1) for item in (self.tmp / "install.log.env").read_text().split("\0")[:-1])
        self.assertEqual({key: value for key, value in env.items() if key.lstrip("_").startswith("HERMES_")},
                         {"HERMES_HOME": str(self.home), "HERMES_RUNTIME_DIR": "/opt/runtime"})
        self.assertEqual((self.tmp / "install.log.cwd").read_text(), f"{self.home}\n")

    def test_each_look_reads_the_boards_in_the_same_environment(self):
        """A card has pins to its own board. With them, hermes gives that board for each `--board`."""
        spy = self.tmp / "spy"
        seen = self.tmp / "spy.log"
        spy.write_text("#!/bin/sh\n{ env | grep '^_*HERMES_' | sort | tr '\\n' ' '; echo; } "
                       f">> '{seen}'\nexec '{self.env['ISSUE_FLOW_HERMES_BIN']}' \"$@\"\n")
        spy.chmod(0o755)
        self.projects({"slug": "one", "board": "if-one"})
        self.updates("applied", f"{self.new} is in use.", applied=self.commit, ISSUE_FLOW_HERMES_BIN=str(spy),
                     **self.SHELL)
        self.assertEqual(seen.read_text().splitlines(),
                         [f"HERMES_HOME={self.home} HERMES_KANBAN_HOME=/shared/boards "
                          "HERMES_RUNTIME_DIR=/opt/runtime "] * 6)     # the list and one board, at each look

    def test_a_relative_home_and_a_home_with_a_space(self):
        moved = self.home.rename(self.tmp / "a home")
        r = subprocess.run([sys.executable, str(SCRIPT), "--hermes-home", "a home", "update"],
                           capture_output=True, text=True, env=self.env, cwd=str(self.tmp))
        self.assertEqual((r.returncode, r.stderr), (0, ""))
        self.assertEqual(json.loads(r.stdout), {"state": "applied", "applied": self.commit, "checkout": self.commit,
                                                "restart": False, "message": f"{self.new} is in use.", "open": []})
        env = (self.tmp / "install.log.env").read_text().split("\0")
        self.assertIn(f"HERMES_HOME={moved}", env)


class UpdateFile(UpdateCommandBase):
    def earlier(self, **changes):
        self.write("update.json", dict({"version": 1, "at": EARLIER, "state": "applied", "checkout": OLD,
                                        "message": "issue-flow 0123456 is in use.", "restartSince": EARLIER}, **changes))

    def test_the_restart_time_stays(self):
        self.earlier()
        self.cards(one="t_1")
        self.updates("waiting", f"{self.new} is here and not in use yet: the card t_1 on the board if-one is running."
                     + NEXT, since=EARLIER)
        self.cards()
        self.updates("stopped", f"{self.new} is here and not in use: why.", since=EARLIER,
                     FAKE_INSTALL_MODE=f"3 {STOPPED}why")
        self.update_fails(f"{self.new} is not completely in place: why; run projects.py update again", since=EARLIER,
                          FAKE_INSTALL_MODE="1 why")
        self.updates("applied", f"{self.new} is in use.", applied=self.commit, since=EARLIER)
        self.updates("current", f"{self.new} is in use.", applied=self.commit, since=EARLIER)

    def test_a_new_restart_replaces_the_time(self):
        self.earlier()
        self.updates("applied", f"{self.new} is in use." + RESTART, applied=self.commit, restart=True, since="now",
                     FAKE_INSTALL_MODE="restart")
        self.assertNotEqual(self.stored()["restartSince"], EARLIER)

    def test_the_same_waiting_leaves_the_file_as_it_is(self):
        self.cards(one="t_1")
        self.ok("update")
        self.earlier(**dict(self.stored(), at=EARLIER))
        before = (self.flow / "update.json").read_bytes()
        self.ok("update")
        self.assertEqual((self.flow / "update.json").read_bytes(), before)
        self.cards(two="t_2")
        self.updates("waiting", f"{self.new} is here and not in use yet: the card t_2 on the board if-two is running."
                     + NEXT)
        self.assertNotEqual((self.flow / "update.json").read_bytes(), before)

    def test_a_file_that_cannot_be_read_is_replaced(self):
        self.write("update.json", "{")
        self.updates("applied", f"{self.new} is in use.", applied=self.commit)


class VersionedCheckout:
    """A checkout whose commits have a `plugin.yaml` (contract 12.146)."""

    def release(self, line):
        """Commit a `plugin.yaml` with this second line, make it the checkout and return (commit, short commit)."""
        (self.checkout / "plugin.yaml").write_text(f"name: issue-flow\n{line}\ndescription: \"x\"\n")
        self.git("add", "plugin.yaml", cwd=self.checkout)
        self.git("commit", "-q", "--allow-empty", "-m", line or "none", cwd=self.checkout)
        self.commit = self.git("rev-parse", "HEAD", cwd=self.checkout).strip()
        return self.commit, self.commit[:7]

    def version(self, number):
        """A commit with this version. `self.new` is the name that each text must have."""
        commit, short = self.release(f'version: "{number}"')
        self.new = f"issue-flow v{number} ({short})"
        return commit, short


class NamedUpdates(VersionedCheckout, UpdateCommandBase):
    """Each text of `update` names the version and the commit (contract 12.146)."""

    def setUp(self):
        super().setUp()
        self.version("0.1.0")

    def test_current_and_applied(self):
        self.updates("applied", f"{self.new} is in use.", applied=self.commit)
        self.updates("current", f"{self.new} is in use.", applied=self.commit)

    def test_applied_with_a_restart(self):
        self.updates("applied", f"{self.new} is in use." + RESTART, applied=self.commit, restart=True, since="now",
                     FAKE_INSTALL_MODE="restart")

    def test_a_version_that_waits_has_the_name_of_its_own_commit(self):
        first, _ = self.commit, self.apply(self.commit)
        self.version("0.2.0")
        self.cards(one="t_1")
        self.updates("waiting", f"{self.new} is here and not in use yet: the card t_1 on the board if-one is running."
                     + NEXT, applied=first)
        self.cards()
        self.fake_state(fail=["--board if-two"])
        self.updates("waiting", f"{self.new} is here and not in use yet: the board if-two cannot be read." + NEXT,
                     applied=first)

    def test_stopped_and_failed(self):
        self.updates("stopped", f"{self.new} is here and not in use: why.", FAKE_INSTALL_MODE=f"3 {STOPPED}why")
        self.update_fails(f"{self.new} is not completely in place: why; run projects.py update again",
                          FAKE_INSTALL_MODE="1 why")

    def test_a_version_of_another_form_is_not_read(self):
        for line in ("", "version: 0.1.0", 'version: "0.1"', 'version: "v0.1.0"', 'version: "0.1.0-rc1"',
                     '  version: "0.1.0"', 'version: "0.1.0" # x'):
            with self.subTest(line):
                commit, short = self.release(line)
                self.updates("applied", f"issue-flow {short} is in use.", applied=commit)


class NamedVersion(VersionedCheckout, UpdateBase):
    """`version` names each commit from the `plugin.yaml` of that commit (contract 12.146)."""

    def setUp(self):
        super().setUp()
        self.make_checkout()
        self.old, self.old_short = self.version("0.1.0")
        self.here, self.here_short = self.version("0.2.0")
        self.ahead, self.ahead_short = self.version("0.3.0")
        self.git("checkout", "-q", self.here, cwd=self.checkout)
        self.apply(self.old)

    def message(self, latest):
        (self.home / "plugins" / ".install-metadata.json").write_text(json.dumps(
            {"issue-flow": {"pinned": False, "revision": self.here, "source": SOURCE}}))
        checks = self.home / "plugin-update-checks"
        checks.mkdir(exist_ok=True)
        (checks / "results.json").write_text(json.dumps([{
            "name": "issue-flow", "class": "git", "latest": latest, "update_available": True,
            "checked_install": {"pinned": False, "revision": self.here, "source": SOURCE}}]))
        out = self.ok("version")
        self.assertEqual((out["applied"], out["checkout"], out["latest"]), (self.old, self.here, latest))
        return out["message"]

    def test_three_commits_have_three_names(self):
        self.assertEqual(self.message(self.ahead),
                         f"issue-flow v0.1.0 ({self.old_short}) is in use. The checkout has v0.2.0 ({self.here_short}), "
                         f"which is not in use yet. main is ahead: v0.3.0 ({self.ahead_short}).")

    def test_a_commit_of_main_that_the_checkout_does_not_have(self):
        self.assertEqual(self.message(NEWER),
                         f"issue-flow v0.1.0 ({self.old_short}) is in use. The checkout has v0.2.0 ({self.here_short}), "
                         f"which is not in use yet. main is ahead: {NEWER[:7]}.")


class WaitsForHermes(VersionedCheckout, UpdateBase):
    """Contract 12.196: `version` says when an update waits for a newer Hermes."""

    SENTENCE = " The update waits for a newer Hermes: it needs >=1.2.0, and Hermes was 1.1.2 at the last try."

    def setUp(self):
        super().setUp()
        self.make_checkout()
        self.here, self.short = self.version("0.4.0")
        self.apply(self.here)
        (self.home / "plugins" / ".install-metadata.json").write_text(json.dumps(
            {"issue-flow": {"pinned": False, "revision": self.here, "source": SOURCE}}))
        self.checks, self.logs = self.home / "plugin-update-checks", self.home / "logs"
        self.checks.mkdir()
        self.logs.mkdir()
        self.results()
        self.told()
        self.write_log("errors.log", self.line())

    def results(self, ahead=True):
        (self.checks / "results.json").write_text(json.dumps([{
            "name": "issue-flow", "class": "git", "latest": NEWER, "update_available": ahead,
            "checked_install": {"pinned": False, "revision": self.here, "source": SOURCE}}]))

    def told(self, status="failed", latest=NEWER):
        (self.checks / "auto-apply.json").write_text(json.dumps({"issue-flow": [status, latest]}))

    def line(self, reason="requires hermes >=1.2.0, running 1.1.2 Run hermes update to update Hermes.",
             name="issue-flow"):
        return (f"2027-01-01 13:18:05,982 WARNING hermes_cli.plugins_cadence: auto-apply of {name} not applied: "
                f"Plugin '{name}' {reason}")

    def write_log(self, name, *lines):
        (self.logs / name).write_text("".join(line + "\n" for line in lines))

    def assert_message(self, more="", ahead=True):
        main = f"main is ahead: {NEWER[:7]}." if ahead else "main is not ahead."
        self.assertEqual(self.ok("version")["message"],
                         f"issue-flow v0.4.0 ({self.short}) is in use. {main}{more}")

    def test_the_sentence(self):
        self.assert_message(self.SENTENCE)

    def test_the_rotated_log_has_the_reason(self):
        self.write_log("errors.log.1", self.line())
        for lines in ((), ("2027-01-01 13:20:00,000 WARNING x: something else",)):
            with self.subTest(lines=lines):
                self.write_log("errors.log", *lines)
                self.assert_message(self.SENTENCE)

    def test_the_last_refusal_of_this_plugin_decides(self):
        self.write_log("errors.log", self.line(), self.line("requires hermes >=9.0.0, running 1.1.2 ", name="other"))
        self.assert_message(self.SENTENCE)
        self.write_log("errors.log.1", self.line())
        self.write_log("errors.log", self.line("has local changes."))
        self.assert_message()

    def test_no_sentence_without_each_of_the_facts(self):
        for name, change in (("another commit", lambda: self.told(latest=self.here)),
                             ("another status", lambda: self.told("needs_review")),
                             ("nothing told", (self.checks / "auto-apply.json").unlink),
                             ("no log", (self.logs / "errors.log").unlink),
                             ("other words in the place of a version", lambda: self.write_log(
                                 "errors.log", self.line("requires hermes <@everyone>, running 1.1.2 ")))):
            with self.subTest(name):
                self.told()
                self.write_log("errors.log", self.line())
                change()
                self.assert_message()

    def test_no_sentence_when_main_is_not_ahead(self):
        self.results(ahead=False)
        self.assert_message(ahead=False)

    def test_the_sentence_stands_before_the_ones_on_host(self):
        HostMode.setting(self, self.home, "host", "issue-flow-projects")
        HostMode.setting(self, self.home / "profiles" / "if-pm", "host", "issue-flow-channels")
        self.assert_message(" ".join([self.SENTENCE, HostMode.PROJECTS, HostMode.CHANNELS.format("if-pm")]))


class TellBase(UpdateCommandBase):
    A, B, C = "111111111111111111", "222222222222222222", "333333333333333333"
    STAYS = "The version before stays in use."
    SOME = "Some files can be new already."
    NO_TOKEN = ("no Discord bot token: DISCORD_BOT_TOKEN is not in the environment of this process "
                "and not in the .env file of the Hermes home")

    def setUp(self):
        super().setUp()
        self.discord = FakeDiscord()
        self.addCleanup(self.discord.stop)
        self.env.update(DISCORD_BOT_TOKEN=TOKEN, ISSUE_FLOW_DISCORD_API=self.discord.url)
        self.projects(self.one(), self.two())
        self.restart = (f"{self.new} is in use on this machine. Please restart the gateway at a quiet moment: "
                        "a plugin of issue-flow still runs the old version.")

    def one(self, **more):
        return dict({"slug": "one", "board": "if-one", "discordChannel": self.A}, **more)

    def two(self, **more):
        return dict({"slug": "two", "board": "if-two", "discordChannel": self.B}, **more)

    def not_in_use(self, end, new=None):
        return f"{new or self.new} is on this machine and not in use. {end} The Projects page has the reason."

    def posted(self):
        """The posts since the last call: (channel, text). Each request is checked as a whole.

        A post comes directly after the read of its channel (contract 12.170). `looks` gets the channels that were read."""
        out, self.looks, looked = [], [], None
        for request in self.discord.requests:
            channel = request["path"].split("/")[2]
            got = {key: request[key] for key in ("method", "path", "auth", "body")}
            if request["method"] == "GET":
                self.assertEqual(got, {"method": "GET", "path": f"/channels/{channel}", "auth": "Bot " + TOKEN,
                                       "body": None})
                self.looks.append(channel)
                looked = channel
                continue
            text = request["body"]["content"]
            self.assertEqual(got, {"method": "POST", "path": f"/channels/{channel}/messages", "auth": "Bot " + TOKEN,
                                   "body": {"content": text, "allowed_mentions": {"parse": []}}})
            self.assertEqual(looked, channel)
            looked = None
            out.append((channel, text))
        self.discord.requests.clear()
        return out

    def tells(self, state, *posts, not_told=None, told=None, to_tell=None, looks=None, **env):
        """`update --tell` exits with 0. The posts, `notTold`, `told` and `toTell`, each as a whole.

        `looks` is the channels that were read, when they are not the ones of the posts."""
        out = self.ok("update", "--tell", env=env)
        self.assertEqual(out["state"], state)
        if not_told is None:
            self.assertNotIn("notTold", out)
        else:
            self.assertEqual(out["notTold"], not_told)
        self.assertEqual(self.posted(), list(posts))
        self.assertEqual(self.looks, [channel for channel, _ in posts] if looks is None else looks)
        self.assert_told(told, to_tell)
        return out

    def fails_and_tells(self, *posts, not_told=None, told=None, to_tell=None, **env):
        r = self.cli("update", "--tell", env=env)
        self.assertEqual((r.returncode, r.stdout), (1, json.dumps({"notTold": not_told}) + "\n" if not_told else ""))
        self.assertEqual(r.stderr, f"projects.py: {self.stored()['message']}\n")
        self.assertEqual(self.stored()["state"], "failed")
        self.assertEqual(self.posted(), list(posts))
        self.assert_told(told, to_tell)

    OTHER_TOPIC = "gadgets (globex): the PM of this project answers here."
    OWN_TOPICS = ("one (acme): the PM of this project answers here.", "Our own words", None)

    def refuse_read(self, channel, status, times=1):
        self.discord.script[("GET", f"/channels/{channel}")] = [(status, {"message": "no"}, None)] * times

    def assert_told(self, told, to_tell=None):
        stored = self.stored()
        self.assertEqual((stored.get("told"), stored.get("toTell")), (told, to_tell))
        self.assertNotIn(TOKEN, json.dumps(stored))

    def refuse(self, channel, times=1):
        self.discord.script[("POST", f"/channels/{channel}/messages")] = [(500, {"message": "broken"}, None)] * times


class NamedTell(VersionedCheckout, TellBase):
    """The texts for the channels name the version, and a stored text of the old form is the same text (12.146)."""

    def setUp(self):
        super().setUp()
        self.old_new = self.new                      # the name that an older version of projects.py used
        _, self.short = self.version("0.1.0")
        self.old_new = f"issue-flow {self.short}"

    def restart_text(self, name):
        return (f"{name} is in use on this machine. Please restart the gateway at a quiet moment: "
                "a plugin of issue-flow still runs the old version.")

    def test_each_text_names_the_version(self):
        both = [self.A, self.B]
        for state, text, mode in (("stopped", self.not_in_use(self.STAYS), f"3 {STOPPED}why"),
                                  ("applied", self.restart_text(self.new), "restart")):
            with self.subTest(state):
                self.tells(state, (self.A, text), (self.B, text), told={"message": text, "channels": both},
                           FAKE_INSTALL_MODE=mode)

    def test_the_failed_text_names_the_version(self):
        text = self.not_in_use(self.SOME)
        self.fails_and_tells((self.A, text), (self.B, text), told={"message": text, "channels": [self.A, self.B]},
                             FAKE_INSTALL_MODE="1 why")

    def stored_before(self, told, to_tell):
        """An `update.json` with a restart text for the channel B that got it, and for the channel A that did not."""
        self.apply(self.commit)
        self.write("update.json", {"version": 1, "at": EARLIER, "state": "applied", "checkout": self.commit,
                                   "message": "x", "restartSince": EARLIER, "open": [],
                                   "told": {"message": told, "channels": [self.B]},
                                   "toTell": {"message": to_tell, "channels": [self.A]}})

    def test_a_channel_of_an_older_state_gets_the_restart_once_in_the_new_form(self):
        text = self.restart_text(self.new)
        self.stored_before(self.restart_text(self.old_new), self.restart_text(self.old_new))
        both = {"message": text, "channels": [self.B, self.A]}
        self.tells("current", (self.A, text), told=both)
        self.tells("current", told=both)

    def test_a_text_with_the_version_counts_when_the_version_cannot_be_read_now(self):
        stored = self.restart_text(self.new)
        commit, short = self.release("")
        self.stored_before(stored.replace(self.short, short), stored.replace(self.short, short))
        text = self.restart_text(f"issue-flow {short}")
        self.tells("current", (self.A, text), told={"message": text, "channels": [self.B, self.A]})

    def test_a_stopped_or_failed_text_of_the_old_form_is_not_posted_again(self):
        for end, state in ((self.STAYS, "stopped"), (self.SOME, "failed")):
            with self.subTest(state):
                told = {"message": self.not_in_use(end, self.old_new), "channels": [self.A, self.B]}
                self.write("update.json", {"version": 1, "told": told})
                if state == "stopped":
                    self.tells("stopped", told=told, FAKE_INSTALL_MODE=f"3 {STOPPED}why")
                else:
                    self.fails_and_tells(told=told, FAKE_INSTALL_MODE="1 why")

    def test_the_text_of_another_commit_is_posted(self):
        other = self.not_in_use(self.STAYS, f"issue-flow {OLD[:7]}")
        self.write("update.json", {"version": 1, "told": {"message": other, "channels": [self.A, self.B]}})
        text = self.not_in_use(self.STAYS)
        self.tells("stopped", (self.A, text), (self.B, text), told={"message": text, "channels": [self.A, self.B]},
                   FAKE_INSTALL_MODE=f"3 {STOPPED}why")


class UpdateTell(TellBase):
    """`update --tell` (contract 12.68): one post in the channel of each project of this machine."""

    def test_applied_with_a_restart(self):
        out = self.tells("applied", (self.A, self.restart), (self.B, self.restart),
                         told={"message": self.restart, "channels": [self.A, self.B]}, FAKE_INSTALL_MODE="restart",
                         FAKE_INSTALL_OPEN=f"OPEN: {GUARD}")            # an open point is not posted
        self.assertEqual(out, {"state": "applied", "applied": self.commit, "checkout": self.commit, "restart": True,
                               "message": f"{self.new} is in use." + RESTART + OpenPoints.ONE, "open": [GUARD]})
        self.tells("current", told={"message": self.restart, "channels": [self.A, self.B]})

    def test_a_second_restart_for_the_same_commit_is_told_again(self):
        """Somebody ran `./install.sh` of another clone in between, so the same commit comes into use again (12.75)."""
        posts = (self.A, self.restart), (self.B, self.restart)
        both = {"message": self.restart, "channels": [self.A, self.B]}
        for _ in range(2):
            self.apply(None)
            self.tells("applied", *posts, told=both, FAKE_INSTALL_MODE="restart")
            self.tells("current", told=both)
        self.apply(None)
        self.refuse(self.A)
        self.tells("applied", *posts, not_told=[{"slug": "one", "error": "Discord answered HTTP 500: broken"}],
                   told={"message": self.restart, "channels": [self.B]},
                   to_tell={"message": self.restart, "channels": [self.A]}, FAKE_INSTALL_MODE="restart")
        again = {"message": self.restart, "channels": [self.B, self.A]}
        self.tells("current", (self.A, self.restart), told=again)
        self.tells("current", told=again)
        self.apply(None)
        self.tells("applied", told=again)       # without a restart there is no text

    def test_stopped_is_told_once(self):
        """Another reason for the same commit gives the same text, so no channel gets a second post."""
        text = self.not_in_use(self.STAYS)
        told = {"message": text, "channels": [self.A, self.B]}
        mode = {"FAKE_INSTALL_MODE": f"3 {STOPPED}why"}
        out = self.tells("stopped", (self.A, text), (self.B, text), told=told, **mode)
        self.assertEqual(out, {"state": "stopped", "applied": None, "checkout": self.commit, "restart": False,
                               "message": f"{self.new} is here and not in use: why.", "open": []})
        self.tells("stopped", told=told, **mode)
        self.cards(one="t_1")
        self.tells("waiting", told=told)
        self.cards()
        self.tells("stopped", told=told, **mode)
        self.tells("stopped", told=told, FAKE_INSTALL_MODE=f"3 {STOPPED}another")
        self.assertEqual(self.stored()["message"], f"{self.new} is here and not in use: another.")

    def test_failed_is_told_once(self):
        text = self.not_in_use(self.SOME)
        told = {"message": text, "channels": [self.A, self.B]}
        self.fails_and_tells((self.A, text), (self.B, text), told=told, FAKE_INSTALL_MODE="1 install.sh: cp failed")
        self.fails_and_tells(told=told, FAKE_INSTALL_MODE="1 install.sh: mv failed")
        self.assertEqual(self.stored()["message"], f"{self.new} is not completely in place: install.sh: mv failed; "
                                                   "run projects.py update again")

    def test_the_points_of_a_failed_run_are_not_posted(self):
        """Contract 12.90. The channel gets the fixed text, and the terminal and `open` have the folder."""
        text = self.not_in_use(self.SOME)
        r = self.cli("update", "--tell", env={"FAKE_INSTALL_MODE": "1 why", "FAKE_INSTALL_OPEN": f"OPEN: {GUARD}"})
        self.assertEqual((r.returncode, r.stdout, r.stderr),
                         (1, "", f"projects.py: {self.stored()['message']}.{OpenPoints.ONE}\n"))
        self.assertEqual(self.stored()["open"], [GUARD])
        self.assertEqual(self.posted(), [(self.A, text), (self.B, text)])

    def test_a_stopped_and_then_a_failed_are_two_posts(self):
        stopped, failed = self.not_in_use(self.STAYS), self.not_in_use(self.SOME)
        self.tells("stopped", (self.A, stopped), (self.B, stopped),
                   told={"message": stopped, "channels": [self.A, self.B]}, FAKE_INSTALL_MODE=f"3 {STOPPED}why")
        self.fails_and_tells((self.A, failed), (self.B, failed),
                             told={"message": failed, "channels": [self.A, self.B]}, FAKE_INSTALL_MODE="1 why")

    def test_an_uninstalled_machine_posts_nothing(self):
        self.write("applied.json", {"version": 1, "commit": None, "uninstalled": True})
        self.write("update.json", {"version": 1, "toTell": {"message": self.restart, "channels": [self.A]}})
        out = self.tells("off")
        self.assertEqual(out, {"state": "off", "applied": None, "checkout": self.commit, "restart": False,
                               "message": OFF, "open": []})

    def test_failed_without_a_checkout(self):
        self.checkout.rename(self.tmp / "away")
        text = self.not_in_use(self.SOME, "issue-flow (unknown commit)")
        self.fails_and_tells((self.A, text), (self.B, text), told={"message": text, "channels": [self.A, self.B]})

    def tell_in_process(self, module, state, commit, **more):
        """Call `tell_channels` of a loaded module. Return the posts and `notTold`."""
        names = ("DISCORD_BOT_TOKEN", "ISSUE_FLOW_DISCORD_API")
        with mock.patch.dict(os.environ, {name: self.env[name] for name in names}):
            not_told = module.tell_channels(self.home, state, commit, **more)
        return self.posted(), not_told

    def test_stopped_without_a_commit(self):
        """`update` always has a commit for `stopped`, so the test calls `tell_channels` itself."""
        text = self.not_in_use(self.STAYS, "issue-flow (unknown commit)")
        self.assertEqual(self.tell_in_process(load_projects(), "stopped", None),
                         ([(self.A, text), (self.B, text)], []))

    def test_only_the_commit_is_put_into_a_posted_constant(self):
        module = load_projects()
        posted = {name for name in module.tell_channels.__code__.co_names if name.startswith("TELL_")}
        self.assertEqual(posted, {"TELL_RESTART", "TELL_NOT_IN_USE"})
        self.assertEqual(sorted(module.TELL_NOT_IN_USE), ["failed", "stopped"])
        for constant in (module.TELL_RESTART, *module.TELL_NOT_IN_USE.values()):
            fields = [field for _, field, _, _ in string.Formatter().parse(constant) if field is not None]
            self.assertEqual(fields, [""])
        # A marker in place of each constant shows that nothing is added to it before the post.
        module.TELL_RESTART = "restart {}"
        module.TELL_NOT_IN_USE = {"stopped": "stopped {}", "failed": "failed {}"}
        for state, more, marker in (("stopped", {}, "stopped"), ("failed", {}, "failed"),
                                    ("applied", {"restart": True}, "restart")):
            with self.subTest(state):
                text = f"{marker} {self.commit[:7]}"
                self.assertEqual(self.tell_in_process(module, state, self.commit, **more),
                                 ([(self.A, text), (self.B, text)], []))

    def test_the_other_results_are_not_told(self):
        self.cards(one="t_1")
        self.tells("waiting")
        self.cards()
        self.tells("applied")
        self.tells("current")

    def test_a_channel_that_failed_gets_the_text_at_the_next_run(self):
        self.refuse(self.A)
        error = {"slug": "one", "error": "Discord answered HTTP 500: broken"}
        mode = {"FAKE_INSTALL_MODE": f"3 {STOPPED}why"}
        text = self.not_in_use(self.STAYS)
        self.tells("stopped", (self.A, text), (self.B, text), not_told=[error],
                   told={"message": text, "channels": [self.B]}, to_tell={"message": text, "channels": [self.A]}, **mode)
        self.tells("stopped", (self.A, text), told={"message": text, "channels": [self.B, self.A]}, **mode)
        self.tells("stopped", told={"message": text, "channels": [self.B, self.A]}, **mode)

    def test_a_channel_that_failed_gets_the_restart_from_the_next_current_run(self):
        """After `applied` the next run is `current`. A project that came later does not get the old text."""
        self.refuse(self.A, times=2)
        error = {"slug": "one", "error": "Discord answered HTTP 500: broken"}
        told, to_tell = ({"message": self.restart, "channels": [channel]} for channel in (self.B, self.A))
        self.tells("applied", (self.A, self.restart), (self.B, self.restart), not_told=[error], told=told,
                   to_tell=to_tell, FAKE_INSTALL_MODE="restart")
        self.projects(self.one(), self.two(), {"slug": "late", "board": None, "discordChannel": self.C})
        self.tells("current", (self.A, self.restart), not_told=[error], told=told, to_tell=to_tell)
        both = {"message": self.restart, "channels": [self.B, self.A]}
        self.tells("current", (self.A, self.restart), told=both)
        self.tells("current", told=both)

    def test_a_restart_text_of_an_older_version_is_not_sent_later(self):
        self.refuse(self.A)
        self.tells("applied", (self.A, self.restart), (self.B, self.restart),
                   not_told=[{"slug": "one", "error": "Discord answered HTTP 500: broken"}],
                   told={"message": self.restart, "channels": [self.B]},
                   to_tell={"message": self.restart, "channels": [self.A]}, FAKE_INSTALL_MODE="restart")
        self.apply(OLD)
        self.tells("applied", told={"message": self.restart, "channels": [self.B]})
        self.tells("current", told={"message": self.restart, "channels": [self.B]})

    def test_a_channel_that_the_bot_may_not_use(self):
        self.projects(self.one())
        self.discord.script[("POST", f"/channels/{self.A}/messages")] = [(403, {"message": "Missing Access"}, None)]
        self.tells("applied", (self.A, self.restart), to_tell={"message": self.restart, "channels": [self.A]},
                   not_told=[{"slug": "one", "error": "the bot may not post in this channel (HTTP 403): check that it "
                                                      "has View Channel and Send Messages there"}],
                   FAKE_INSTALL_MODE="restart")

    def test_an_answer_that_cannot_be_read_does_not_change_the_result(self):
        self.discord.script[("POST", f"/channels/{self.A}/messages")] = [(429, "busy", {"Retry-After": "tomorrow"})]
        self.tells("applied", (self.A, self.restart), (self.B, self.restart),
                   not_told=[{"slug": "one", "error": "could not convert string to float: 'tomorrow'"}],
                   told={"message": self.restart, "channels": [self.B]},
                   to_tell={"message": self.restart, "channels": [self.A]}, FAKE_INSTALL_MODE="restart")

    def test_the_channels_that_get_a_text(self):
        """One post for two projects with one channel. None for another machine, and none without a channel."""
        self.projects(self.one(), self.two(discordChannel=self.A), {"slug": "far", "board": "if-far", "owner": "laptop",
                                                                 "discordChannel": self.C},
                      {"slug": "none", "board": None, "discordChannel": None}, {"slug": "odd", "discordChannel": "x/y"})
        self.refuse(self.A)
        self.tells("applied", (self.A, self.restart), to_tell={"message": self.restart, "channels": [self.A]},
                   not_told=[{"slug": "one", "error": "Discord answered HTTP 500: broken"}], FAKE_INSTALL_MODE="restart")
        self.tells("current", (self.A, self.restart), told={"message": self.restart, "channels": [self.A]})

    def test_a_channel_of_another_project_gets_no_message_and_counts_as_told(self):
        """Contract 12.170. The channel A is taken and the channel B is free."""
        self.discord.topics[self.A] = self.OTHER_TOPIC
        for state, text, mode in (("applied", self.restart, "restart"),
                                  ("stopped", self.not_in_use(self.STAYS), f"3 {STOPPED}why"),
                                  ("failed", self.not_in_use(self.SOME), "1 why")):
            with self.subTest(state):
                self.apply(None)
                self.write("update.json", "{}")
                told = {"message": text, "channels": [self.A, self.B]}
                if state == "failed":
                    self.fails_and_tells((self.B, text), told=told, FAKE_INSTALL_MODE=mode)
                    self.assertEqual(self.looks, [self.A, self.B])
                    self.fails_and_tells(told=told, FAKE_INSTALL_MODE=mode)
                else:
                    self.tells(state, (self.B, text), looks=[self.A, self.B], told=told, FAKE_INSTALL_MODE=mode)
                    self.tells("current" if state == "applied" else state, told=told, FAKE_INSTALL_MODE=mode)
                self.assertEqual(self.looks, [])

    def test_a_channel_that_two_projects_have_is_not_taken_from_the_second_one(self):
        self.projects(self.one(), self.two(discordChannel=self.A))
        self.discord.topics[self.A] = "two: the PM of this project answers here."
        self.tells("applied", (self.A, self.restart), looks=[self.A, self.A],
                   told={"message": self.restart, "channels": [self.A]}, FAKE_INSTALL_MODE="restart")

    def test_a_refused_read_is_a_failure_of_this_channel_and_the_next_run_tries_it_again(self):
        for status, reason in ((403, "the bot needs the right View Channel"), (500, "500")):
            with self.subTest(status):
                self.apply(None)
                self.write("update.json", "{}")
                self.refuse_read(self.A, status)
                self.tells("applied", (self.B, self.restart), looks=[self.A, self.B],
                           not_told=[{"slug": "one", "error": f"the channel was not read: {reason}"}],
                           told={"message": self.restart, "channels": [self.B]},
                           to_tell={"message": self.restart, "channels": [self.A]}, FAKE_INSTALL_MODE="restart")
                both = {"message": self.restart, "channels": [self.B, self.A]}
                self.tells("current", (self.A, self.restart), told=both)
                self.tells("current", told=both)

    def test_no_answer_to_the_read_is_a_failure_of_this_channel(self):
        module = load_projects()
        with socket.socket() as closed:
            closed.bind(("127.0.0.1", 0))
            url = f"http://127.0.0.1:{closed.getsockname()[1]}"
        with mock.patch.dict(os.environ, {"DISCORD_BOT_TOKEN": TOKEN, "ISSUE_FLOW_DISCORD_API": url}):
            not_told = module.tell_channels(self.home, "stopped", self.commit)
        self.assertEqual(not_told, [{"slug": slug, "error": "the channel was not read: URLError"}
                                    for slug in ("one", "two")])

    def test_no_token(self):
        del self.env["DISCORD_BOT_TOKEN"]
        to_tell = {"message": self.restart, "channels": [self.A, self.B]}
        reason = [{"slug": None, "error": self.NO_TOKEN}]
        self.tells("applied", not_told=reason, to_tell=to_tell, FAKE_INSTALL_MODE="restart")
        self.tells("current", not_told=reason, to_tell=to_tell)
        self.env["DISCORD_BOT_TOKEN"] = TOKEN
        self.tells("current", (self.A, self.restart), (self.B, self.restart),
                   told={"message": self.restart, "channels": [self.A, self.B]})

    def test_a_failure_with_channels_that_were_not_told(self):
        del self.env["DISCORD_BOT_TOKEN"]
        text = self.not_in_use(self.SOME)
        self.fails_and_tells(not_told=[{"slug": None, "error": self.NO_TOKEN}],
                             to_tell={"message": text, "channels": [self.A, self.B]}, FAKE_INSTALL_MODE="1 why")

    def test_without_the_option_nothing_is_posted_and_told_stays(self):
        told = {"message": "an earlier text", "channels": [self.A]}
        to_tell = {"message": "an earlier text", "channels": [self.B]}
        self.write("update.json", {"version": 1, "told": told, "toTell": to_tell})
        for mode, code in (("restart", 0), (f"3 {STOPPED}why", 0), ("1 why", 1)):
            with self.subTest(mode):
                self.apply(OLD)
                r = self.cli("update", env={"FAKE_INSTALL_MODE": mode})
                self.assertEqual((r.returncode, "notTold" in r.stdout, self.posted()), (code, False, []))
                self.assert_told(told, to_tell)

    def test_a_reason_from_outside(self):
        """The reason names another project in each way, an address with a password and a path in the home folder."""
        user = self.env["HOME"]
        clone = f"{user}/src/acme/other-site"
        other = {"slug": "other-site", "name": "Acme Other Site", "board": "if-other", "path": clone,
                 "owner": "laptop"}
        self.projects(self.one(), other)
        words = ["t_0a1b2c3d", "if-other", "IF-OTHER", "other-site", "Acme Other Site", clone,
                 "will:pass", "s3cret", f"{user}/notes.txt"]
        reason = (f"t_0a1b2c3d on if-other and IF-OTHER, other-site, Acme Other Site, {clone}, "
                  f"https://will:pass@example.com/x?token=s3cret, {user}/notes.txt @everyone")
        shown = reason.replace("will:pass@", "***@").replace("?token=s3cret", "")
        stopped, failed = self.not_in_use(self.STAYS), self.not_in_use(self.SOME)
        for text in (stopped, failed):
            self.assertEqual([word for word in words if word in text], [])
        self.tells("stopped", (self.A, stopped), told={"message": stopped, "channels": [self.A]},
                   FAKE_INSTALL_MODE=f"3 {STOPPED}{reason}")
        self.assertEqual(self.stored()["message"], f"{self.new} is here and not in use: {shown}.")
        self.fails_and_tells((self.A, failed), told={"message": failed, "channels": [self.A]},
                             FAKE_INSTALL_MODE=f"1 {reason}")
        self.assertEqual(self.stored()["message"],
                         f"{self.new} is not completely in place: {shown}; run projects.py update again")


class LongWait(TellBase):
    """The message for a commit that waited for more than 12 hours (contract 12.165)."""

    def text(self, board, new=None):
        return (f"{new or self.new} has waited on this machine for more than 12 hours, because a card runs on the board "
                f"{board} each time. The version before stays in use. To bring the new one into use, start no card on "
                "this machine for ten minutes.")

    def waited(self, **how):
        """Store that the commit of the checkout has waited for this time. Return the stored time."""
        at = (datetime.datetime.now(datetime.timezone.utc) - datetime.timedelta(**how)).strftime("%Y-%m-%dT%H:%M:%SZ")
        self.write("update.json", dict(self.stored(), waitingSince={"checkout": self.commit, "at": at, "told": False}))
        return at

    def assert_since(self, at, told):
        self.assertEqual(self.stored()["waitingSince"], {"checkout": self.commit, "at": at, "told": told})

    def test_only_the_channel_of_the_busy_board_gets_it_and_only_once(self):
        for name, channel in (("one", self.A), ("two", self.B)):
            with self.subTest(name):
                self.write("update.json", "{}")
                self.cards(**{name: "t_1"})
                self.tells("waiting")
                at = self.waited(hours=12, seconds=5)
                self.tells("waiting", (channel, self.text(f"if-{name}")))
                self.assert_since(at, True)
                self.tells("waiting")
                self.assert_since(at, True)

    def waits_long(self):
        self.write("update.json", "{}")
        self.cards(one="t_1")
        self.tells("waiting")
        return self.waited(hours=13)

    def test_a_channel_of_another_project_gets_nothing_and_counts_as_told(self):
        """Contract 12.170. The next run makes no request for the same commit."""
        self.discord.topics[self.A] = self.OTHER_TOPIC
        at = self.waits_long()
        self.tells("waiting", looks=[self.A])
        self.assert_since(at, True)
        self.tells("waiting")
        self.assert_since(at, True)

    def test_a_topic_of_this_project_of_a_person_or_none_does_not_stop_it(self):
        for topic in self.OWN_TOPICS:
            with self.subTest(topic):
                self.discord.topics[self.A] = topic
                at = self.waits_long()
                self.tells("waiting", (self.A, self.text("if-one")))
                self.assert_since(at, True)

    def test_a_refused_read_is_tried_again_at_the_next_run(self):
        for status, reason in ((403, "the bot needs the right View Channel"), (500, "500")):
            with self.subTest(status):
                at = self.waits_long()
                self.refuse_read(self.A, status)
                self.tells("waiting", looks=[self.A],
                           not_told=[{"slug": "one", "error": f"the channel was not read: {reason}"}])
                self.assert_since(at, False)
                self.tells("waiting", (self.A, self.text("if-one")))
                self.assert_since(at, True)

    def test_another_commit_gets_its_own_message(self):
        self.cards(one="t_1")
        self.tells("waiting")
        self.waited(hours=13)
        self.tells("waiting", (self.A, self.text("if-one")))
        self.git("commit", "-q", "--allow-empty", "-m", "two", cwd=self.checkout)
        self.commit = self.git("rev-parse", "HEAD", cwd=self.checkout).strip()
        self.new = f"issue-flow {self.commit[:7]}"
        self.tells("waiting")
        self.assert_since(self.stored()["at"], False)
        self.waited(hours=13)
        self.tells("waiting", (self.A, self.text("if-one")))

    def test_a_failed_post_is_tried_again_at_the_next_run(self):
        self.cards(one="t_1")
        self.tells("waiting")
        at = self.waited(hours=13)
        self.refuse(self.A)
        self.tells("waiting", (self.A, self.text("if-one")),
                   not_told=[{"slug": "one", "error": "Discord answered HTTP 500: broken"}])
        self.assert_since(at, False)
        self.tells("waiting", (self.A, self.text("if-one")))
        self.assert_since(at, True)

    def test_without_a_token_it_is_not_told(self):
        self.cards(one="t_1")
        self.tells("waiting")
        at = self.waited(hours=13)
        del self.env["DISCORD_BOT_TOKEN"]
        self.tells("waiting", not_told=[{"slug": "one", "error": self.NO_TOKEN}])
        self.assert_since(at, False)

    def test_no_message(self):
        """A shorter wait, a board that cannot be read, a run without `--tell`, and a project without a channel."""
        self.cards(one="t_1")
        self.tells("waiting")
        self.waited(hours=11, minutes=58)
        self.tells("waiting")
        at = self.waited(hours=13)
        self.ok("update")
        self.assertEqual(self.posted(), [])
        self.fake_state(fail=["--board if-one"])
        self.tells("waiting")
        self.cards(one="t_1")
        self.projects(self.one(discordChannel=None), self.two(),
                      {"slug": "far", "board": "if-one", "owner": "laptop", "discordChannel": self.C})
        self.tells("waiting")
        self.assert_since(at, False)

    def test_the_time_lives_through_each_other_waiting_of_the_commit(self):
        self.cards(one="t_1")
        self.tells("waiting")
        at = self.waited(hours=2)
        for running in ({"one": "t_1"}, {"one": "t_3"}, {"two": "t_2"}):
            self.cards(**running)
            self.tells("waiting")
            self.assert_since(at, False)

    def test_the_time_ends_with_the_wait(self):
        for state, mode in (("applied", "ok"), ("stopped", f"3 {STOPPED}why")):
            with self.subTest(state):
                self.apply(OLD)
                self.cards(one="t_1")
                self.ok("update")
                self.assertIn("waitingSince", self.stored())
                self.cards()
                self.assertEqual(self.ok("update", env={"FAKE_INSTALL_MODE": mode})["state"], state)
                self.assertNotIn("waitingSince", self.stored())

    def test_a_broken_time_starts_again(self):
        self.cards(one="t_1")
        for broken in (None, 5, {"checkout": self.commit, "at": "yesterday", "told": False},
                       {"checkout": self.commit, "at": EARLIER}, {"checkout": OLD, "at": EARLIER, "told": False}):
            with self.subTest(broken):
                self.ok("update")
                self.write("update.json", dict(self.stored(), waitingSince=broken))
                self.tells("waiting")
                self.assert_since(self.stored()["at"], False)


# It runs a copy of projects.py that looks each tenth of a second in place of each 10 seconds.
WATCH = """import importlib.util
import sys

spec = importlib.util.spec_from_file_location("projects_under_test", sys.argv[1])
module = importlib.util.module_from_spec(spec)
spec.loader.exec_module(module)
module.WATCH_STEP = 0.1
module.main(sys.argv[2:])
"""


class WatchBase(TellBase):
    """Each board has its file and the answer of the fake `hermes`."""

    def make_checkout(self):
        super().make_checkout()
        (self.checkout / "scripts").mkdir()
        self.commit_file("scripts/projects.py", SCRIPT.read_text(encoding="utf-8"))
        self.driver = self.tmp / "watch.py"
        self.driver.write_text(WATCH)
        self.started = []

    def commit_file(self, name, text):
        (self.checkout / name).write_text(text, encoding="utf-8")
        self.git("add", "-A", cwd=self.checkout)
        self.git("commit", "-q", "-m", name, cwd=self.checkout)
        self.commit = self.git("rev-parse", "HEAD", cwd=self.checkout).strip()
        self.new = f"issue-flow {self.commit[:7]}"

    def folder(self, name):
        return self.home / "kanban" / "boards" / f"if-{name}"

    def cards(self, **running):
        """The answer of `hermes` changes first. So a small look never sees a quiet moment that is not there."""
        state = self.state_of(**running)
        fresh = self.tmp / "fresh.json"
        fresh.write_text(json.dumps(state))
        fresh.replace(self.state)
        for name in ("one", "two"):
            path = self.folder(name) / "kanban.db"
            if not path.exists():
                make_board_file(path, [])
                (self.folder(name) / "board.json").write_text("{}")
            db = sqlite3.connect(path, timeout=30)
            db.execute("DELETE FROM tasks")
            insert_cards(db, state["cards"][f"if-{name}"])
            db.close()

    def argv(self, seconds):
        return [sys.executable, str(self.driver), str(SCRIPT), "--hermes-home", str(self.home), "update", "--tell",
                "--watch", str(seconds)]

    def start(self, seconds=100, **env):
        process = subprocess.Popen(self.argv(seconds), stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True,
                                   env=dict(self.env, **env), cwd=str(self.tmp))
        self.started.append(process)
        self.addCleanup(process.communicate)
        self.addCleanup(process.kill)
        return process

    def until(self, true):
        end = time.monotonic() + 60
        while not true():
            self.assertLess(time.monotonic(), end, "it did not come in 60 seconds")
            time.sleep(0.02)

    def until_waiting(self, card):
        def waiting():
            # A watch that ended says nothing more, so the test does not wait for it.
            self.assertEqual([process.args for process in self.started if process.poll() is not None], [])
            return (self.flow / "update.json").exists() and f"the card {card} " in self.stored()["message"]
        self.until(waiting)

    def processes(self):
        """The processes of this test. Each of them has the temporary folder in its arguments."""
        lines = subprocess.run(["ps", "-ww", "-eo", "args"], capture_output=True, text=True, check=True).stdout
        return [line for line in lines.splitlines() if str(self.tmp) in line]

    def ended(self, process, code=0, stderr=""):
        """The output of a watch that ended by itself."""
        out, err = process.communicate(timeout=60)
        self.assertEqual((process.returncode, err), (code, stderr))
        self.assertEqual(self.processes(), [])
        return json.loads(out)

    def waiting(self, card="t_1", board="if-one"):
        return {"state": "waiting", "applied": None, "checkout": self.commit, "restart": False, "open": [],
                "message": f"{self.new} is here and not in use yet: the card {card} on the board {board} is running."
                           " It comes into use at the next quiet moment."}

    def in_use(self):
        return {"state": "applied", "applied": self.commit, "checkout": self.commit, "restart": False,
                "message": f"{self.new} is in use.", "open": []}


class UpdateWatch(WatchBase):
    """`update --tell --watch` (contract 12.165)."""

    def test_a_quiet_moment_brings_the_version_into_use_in_the_same_call(self):
        self.cards(one="t_1")
        process = self.start()
        self.until_waiting("t_1")
        self.assertEqual(self.installs(), 0)
        self.cards()
        self.assertEqual(self.ended(process), self.in_use())
        self.assertEqual(self.installs(), 1)
        self.assert_stored("applied", f"{self.new} is in use.", None, self.commit)

    def test_a_call_from_a_card_reads_the_boards_too(self):
        self.cards(one="t_1")
        process = self.start(HERMES_KANBAN_DB="/another/kanban.db", HERMES_KANBAN_TASK="t_9")
        self.until_waiting("t_1")
        self.cards()
        self.assertEqual(self.ended(process), self.in_use())

    def test_a_result_that_is_not_waiting_ends_the_command_at_once(self):
        self.assertEqual(self.ended(self.start()), self.in_use())
        self.assertEqual(self.ended(self.start()), dict(self.in_use(), state="current"))

    def test_a_card_that_starts_before_the_second_look_stops_the_write_and_the_watch_goes_on(self):
        self.cards(one="t_1")
        process = self.start(FAKE_START_ONCE=self.later(two="t_2"))
        self.until_waiting("t_1")
        self.cards()
        self.until_waiting("t_2")
        self.cards(two="t_2")
        self.assertEqual(self.installs(), 1)
        self.assertFalse((self.flow / "applied.json").exists())
        self.assertIsNone(process.poll())
        self.cards()
        self.assertEqual(self.ended(process), self.in_use())
        self.assertEqual(self.installs(), 2)

    def test_a_checkout_that_moved_runs_its_own_code(self):
        self.cards(one="t_1")
        process = self.start()
        self.until_waiting("t_1")
        self.commit_file("scripts/projects.py", SCRIPT.read_text(encoding="utf-8").replace(
            'IN_USE = "issue-flow {} is in use."', 'IN_USE = "issue-flow {} is in use now."'))
        self.cards()
        self.assertEqual(self.ended(process), dict(self.in_use(), message=f"{self.new} is in use now."))

    def test_a_failure_of_the_new_process_is_the_one_of_the_command(self):
        self.projects(self.one())
        self.cards(one="t_1")
        self.refuse(self.A)
        process = self.start(FAKE_INSTALL_MODE="1 why")
        self.until_waiting("t_1")
        self.cards()
        line = f"projects.py: {self.new} is not completely in place: why; run projects.py update again\n"
        self.assertEqual(self.ended(process, 1, line),
                         {"notTold": [{"slug": "one", "error": "Discord answered HTTP 500: broken"}]})

    def test_the_time_is_over(self):
        self.cards(one="t_1")
        started = time.monotonic()
        self.assertEqual(self.ended(self.start(seconds=2)), self.waiting())
        self.assertGreaterEqual(time.monotonic() - started, 2)
        self.assertEqual(self.installs(), 0)

    def ends_after(self, change):
        """The watch ends with its last result after `change`, also while the card runs."""
        self.cards(one="t_1")
        process, waiting = self.start(), self.waiting()
        self.until_waiting("t_1")
        change()
        self.assertEqual(self.ended(process), waiting)
        self.assertEqual(self.installs(), 0)

    def test_the_folder_of_the_plugin_is_gone(self):
        self.ends_after(lambda: self.checkout.rename(self.tmp / "away"))

    def test_the_folder_is_no_checkout_any_more(self):
        self.ends_after(lambda: (self.checkout / ".git").rename(self.tmp / "git-away"))

    def test_an_uninstall(self):
        self.ends_after(lambda: self.write("applied.json", {"version": 1, "commit": None, "uninstalled": True}))

    def test_another_run_brought_the_version_into_use(self):
        self.ends_after(lambda: self.apply(self.commit))

    def test_the_process_that_started_the_command_has_ended(self):
        self.cards(one="t_1")
        out, err = self.tmp / "out", self.tmp / "err"
        starter = subprocess.Popen(["sh", "-c", 'out=$1 err=$2; shift 2; "$@" > "$out" 2> "$err" & wait', "sh", str(out),
                                    str(err), *self.argv(100)], env=self.env, cwd=str(self.tmp))
        self.addCleanup(starter.wait)
        self.addCleanup(starter.kill)
        self.until_waiting("t_1")
        starter.kill()
        starter.wait()
        self.until(lambda: not self.processes())
        self.assertEqual((json.loads(out.read_text()), err.read_text()), (self.waiting(), ""))
        self.assertEqual(self.installs(), 0)

    def test_two_watches_never_write_side_by_side(self):
        """This install.sh has a lock, as the real one. It notes when a run takes the lock and when it lets it go."""
        order = self.tmp / "order"
        lock = (f"if ! mkdir '{order}.lock' 2>/dev/null; then\n  echo '{STOPPED}another run of install.sh is at work' >&2\n"
                f"  exit 3\nfi\necho in >> '{order}'\ntrap \"echo out >> '{order}'; rmdir '{order}.lock'\" EXIT\nsleep 0.5\n")
        self.commit_file("install.sh", INSTALL.replace("mode=${FAKE_INSTALL_MODE:-ok}\n",
                                                       lock + "mode=${FAKE_INSTALL_MODE:-ok}\n"))
        self.cards(one="t_1")
        both = [self.start()]
        self.until_waiting("t_1")
        (self.flow / "update.json").rename(self.tmp / "first.json")      # the first watch does not write it again
        both.append(self.start())
        self.until_waiting("t_1")
        self.cards()
        results = []
        for process in both:
            out, err = process.communicate(timeout=60)
            self.assertEqual((process.returncode, err), (0, ""))
            results.append(json.loads(out))
        self.assertEqual(sorted(results, key=lambda result: result["state"]), [self.in_use(), self.waiting()])
        self.assertEqual(order.read_text().split(), ["in", "out"])
        self.assertEqual((self.processes(), self.posted()), ([], []))

    def test_a_wrong_option_is_refused_before_any_look(self):
        self.cards(one="t_1")
        number = "projects.py: --watch must be a whole number of seconds from 1 to 3500\n"
        for args, line in ((("--tell", "--watch", "0"), number), (("--tell", "--watch", "3501"), number),
                           (("--tell", "--watch", "x"), number), (("--watch", "60"), "projects.py: --watch needs --tell\n")):
            with self.subTest(args):
                r = self.cli("update", *args)
                self.assertEqual((r.returncode, r.stdout, r.stderr), (1, "", line))
        self.assertEqual((self.calls(), (self.flow / "update.json").exists()), ([], False))


class LockedInstaller(WatchBase):
    """Contract 12.169: a try that meets another run of `install.sh` is no result."""

    WAITS = ("{} is on this machine and waits: another run of install.sh is at work. It comes into use at the next "
             "quiet moment.")

    def setUp(self):
        super().setUp()
        # The fake takes the lock as the real install.sh does. The test holds it with the folder.
        self.lock, self.tries = self.tmp / "lock", self.tmp / "tries"
        hold = (f"echo run >> '{self.tries}'\nif [ -d '{self.lock}' ]; then\n"
                f"  echo '{STOPPED}another run of install.sh is at work' >&2\n  exit 3\nfi\n")
        self.commit_file("install.sh", INSTALL.replace("mode=${FAKE_INSTALL_MODE:-ok}\n",
                                                       hold + "mode=${FAKE_INSTALL_MODE:-ok}\n"))
        self.lock.mkdir()
        self.apply(OLD)

    def waits(self):
        return {"state": "waiting", "applied": OLD, "checkout": self.commit, "restart": False,
                "message": self.WAITS.format(self.new), "open": []}

    def count(self):
        return len(self.tries.read_text().splitlines()) if self.tries.exists() else 0

    def test_the_real_install_sh_says_this_line(self):
        self.assertIn('stop "another run of install.sh is at work"',
                      (SCRIPT.parent.parent / "install.sh").read_text(encoding="utf-8"))

    def test_one_run_of_update_tell_is_no_result(self):
        self.write("update.json", {"version": 1, "state": "current", "message": "x", "open": []})
        before = (self.flow / "update.json").read_bytes()
        self.assertEqual(self.waits(), self.ok("update", "--tell"))
        self.assertEqual(before, (self.flow / "update.json").read_bytes())
        self.assertEqual([], self.discord.requests)

    def test_a_watch_goes_on_and_brings_the_version_into_use_when_the_lock_is_free(self):
        process = self.start()
        self.until(lambda: self.count() >= 3)
        self.assertIsNone(process.poll())
        self.assertEqual([], self.discord.requests)
        self.assertFalse((self.flow / "update.json").exists())
        self.lock.rmdir()
        self.assertEqual(self.ended(process), self.in_use())
        self.assert_stored("applied", f"{self.new} is in use.", None, self.commit)
        self.assertEqual([], self.discord.requests)

    def test_update_by_hand_says_stopped(self):
        out = self.ok("update")
        message = f"{self.new} is here and not in use: another run of install.sh is at work."
        self.assertEqual({"state": "stopped", "applied": OLD, "checkout": self.commit, "restart": False,
                          "message": message, "open": []}, out)
        self.assertEqual("stopped", self.stored()["state"])


class LockedRealInstaller(TellBase):
    """Contract 12.169: the real `install.sh` of the checkout stops at its real lock, in the home of the test."""

    def make_checkout(self):
        super().make_checkout()
        root = SCRIPT.parent.parent         # install.sh asks for its sources before it takes the lock
        for name in self.git("ls-files", "-co", "--exclude-standard", cwd=root).splitlines():
            if (root / name).is_file():
                (self.checkout / name).parent.mkdir(parents=True, exist_ok=True)
                shutil.copy2(root / name, self.checkout / name)
        self.git("add", "-A", cwd=self.checkout)
        self.git("commit", "-q", "-m", "the whole repository", cwd=self.checkout)
        self.commit = self.git("rev-parse", "HEAD", cwd=self.checkout).strip()
        version = (root / "plugin.yaml").read_text(encoding="utf-8").splitlines()[1].split('"')[1]
        self.new = f"issue-flow v{version} ({self.commit[:7]})"

    def test_the_held_lock_of_install_sh_is_no_result_for_update_tell(self):
        self.apply(OLD)
        self.write("update.json", {"version": 1, "state": "current", "message": "x", "open": []})
        before = (self.flow / "update.json").read_bytes()
        lock = self.flow / ".install.lock"
        lock.mkdir()
        held = os.open(lock, os.O_RDONLY)
        self.addCleanup(os.close, held)
        fcntl.flock(held, fcntl.LOCK_EX)
        self.assertEqual(
            {"state": "waiting", "applied": OLD, "checkout": self.commit, "restart": False, "open": [],
             "message": f"{self.new} is on this machine and waits: another run of install.sh is at work. It comes "
                        "into use at the next quiet moment."},
            self.ok("update", "--tell"))
        self.assertEqual(before, (self.flow / "update.json").read_bytes())
        self.assertEqual([], self.discord.requests)


class SmallLook(WatchBase):
    """A small look reads only files (contract 12.165)."""

    def setUp(self):
        super().setUp()
        self.module = load_projects()
        # Another open connection, as when Hermes reads the board. So the two files that SQLite keeps beside a database
        # are there already.
        self.connections = [sqlite3.connect(self.folder(name) / "kanban.db") for name in ("one", "two")]
        for db in self.connections:
            db.execute("SELECT count(*) FROM tasks").fetchone()
            self.addCleanup(db.close)

    def tree(self):
        """Each file and folder with its content and its time. `kanban.db-shm` is memory that the open connections of
        SQLite share for their locks. It is no file of a board, and each read of a board touches it."""
        return {str(path): (path.stat().st_mtime_ns, path.read_bytes() if path.is_file() else None)
                for path in [self.tmp, *self.tmp.rglob("*")] if not path.name.endswith("-shm")}

    def without_a_process(self, function, *args):
        """Call a function of projects.py. It may start no process, and no file and no folder may change."""
        before = self.tree()
        with mock.patch.dict(os.environ, self.env, clear=True), \
                mock.patch.object(subprocess, "Popen", side_effect=AssertionError("a process was started")):
            result = function(*args)
        after = self.tree()
        self.assertEqual([path for path in {**before, **after} if before.get(path) != after.get(path)], [])
        return result

    def quiet(self):
        return self.without_a_process(self.module.boards_are_quiet, self.home)

    def test_the_boards_that_can_be_read(self):
        self.assertIs(self.quiet(), True)
        self.cards(two="t_2")
        self.assertIs(self.quiet(), False)
        self.projects(self.one(), self.two(owner="laptop"), {"slug": "none", "board": None})
        self.assertIs(self.quiet(), True)

    def test_a_board_that_is_gone_does_not_count(self):
        self.cards(two="t_2")
        (self.folder("two") / "board.json").write_text('{"archived": true}')
        self.assertIs(self.quiet(), True)
        self.folder("two").rename(self.tmp / "away")
        self.assertIs(self.quiet(), True)

    def test_what_cannot_be_read_counts_as_busy(self):
        (self.home / ".env").write_text("HERMES_KANBAN_HOME=/elsewhere\n")
        self.assertIs(self.quiet(), False)
        (self.home / ".env").write_text("")
        for path in (self.folder("two") / "kanban.db", self.folder("two") / "board.json", self.flow / "projects.json"):
            with self.subTest(path.name):
                before = path.read_bytes()
                path.write_bytes(b"not readable, " * 100)
                self.assertIs(self.quiet(), False)
                path.write_bytes(before)
        self.assertIs(self.quiet(), True)

    def test_a_board_that_nobody_has_open(self):
        """SQLite then makes its two files beside the database, and they hold no card. Each other file stays as it is."""
        for db in self.connections:
            db.close()

        def files():
            return {str(path): path.read_bytes() for path in self.tmp.rglob("*") if path.is_file()}

        before = files()
        with mock.patch.dict(os.environ, self.env, clear=True):
            self.assertIs(self.module.boards_are_quiet(self.home), True)
        after = files()
        self.assertEqual({path: after.get(path) for path in before}, before)
        new = {path: data for path, data in after.items() if path not in before}
        self.assertEqual([path for path in new if not path.endswith(("kanban.db-wal", "kanban.db-shm"))], [])
        self.assertEqual({data for path, data in new.items() if path.endswith("-wal")} - {b""}, set())

    def test_a_whole_watch_without_a_quiet_moment(self):
        self.cards(one="t_1")
        last, looks = self.waiting(), []
        look = self.module.boards_are_quiet
        self.module.boards_are_quiet = lambda home: looks.append(look(home)) or looks[-1]
        self.module.WATCH_STEP = 0.01
        self.assertEqual(self.without_a_process(self.module.watch, self.home, last, os.getppid(), time.monotonic() + 1), last)
        self.assertGreater(len(looks), 5)
        self.assertEqual(set(looks), {False})

    def test_the_time_between_two_looks(self):
        self.assertEqual(self.module.WATCH_STEP, 10)


class PinnedMessage(TellBase):
    """Contract 12.166: `update --tell` writes the pinned message of each project whose text has changed."""

    GUILD = "3" * 18
    ADDRESS = "https://github.com/acme/{}/issues"

    def setUp(self):
        super().setUp()
        self.ok("settings", "set", "--key", "discord.guildId", "--value", self.GUILD, "--key", "machineName",
                "--value", "box")
        for name, channel in (("one", self.A), ("two", self.B)):
            (self.tmp / name).mkdir()
        self.projects(self.one(path=str(self.tmp / "one")), self.two(path=str(self.tmp / "two")))

    def describe(self):
        """The first description, which makes the `discordGuide` of both entries."""
        self.ok("discord", "describe", "--all")
        self.discord.requests.clear()

    def message(self, slug, **who):
        case = "named"                  # the channels are in no list of the config of this home
        return guide_message(case, project=slug, address=None,
                             **dict({"head": slug, "folder": str(self.tmp / slug)}, **who))

    def entries_by_slug(self):
        return {entry["slug"]: entry for entry in self.entries()}

    def contents(self):
        return {m["channel"]: timeless(m["content"]) for m in self.discord.messages.values()
                if m["content"].startswith("**Who answers here**")}      # and not the notices of 12.68

    def message_id(self, slug):
        return self.entries_by_slug()[slug]["discordGuide"]["message"]

    def test_without_a_change_there_is_no_request_at_all(self):
        self.apply(self.commit)
        self.describe()
        before = (self.flow / "projects.json").read_bytes()
        out = self.ok("update", "--tell")
        self.assertEqual({"state": "current", "applied": self.commit, "checkout": self.commit, "restart": False,
                          "message": f"{self.new} is in use.", "open": []}, out)
        self.assertEqual([], self.discord.requests)
        self.assertEqual(before, (self.flow / "projects.json").read_bytes())

    def test_a_new_version_that_came_into_use_edits_the_message(self):
        self.apply(OLD)
        self.describe()
        old = f"issue-flow {OLD[:7]}"
        self.assertEqual({self.A: self.message("one", version=old, waits=self.new),
                          self.B: self.message("two", version=old, waits=self.new)}, self.contents())
        ids = list(self.discord.messages)
        out = self.ok("update", "--tell")
        self.assertEqual(("applied", None), (out["state"], out.get("notDescribed")))
        self.assertEqual({self.A: self.message("one", version=self.new), self.B: self.message("two", version=self.new)},
                         self.contents())
        self.assertEqual(ids, list(self.discord.messages))
        writes = [(r["method"], r["path"]) for r in self.discord.requests if r["method"] != "GET"]
        self.assertEqual([("PATCH", f"/channels/{channel}/messages/{self.message_id(slug)}")
                          for slug, channel in (("one", self.A), ("two", self.B))], writes)
        self.assertEqual(guide_mark(self.message("one", version=self.new)),
                         self.entries_by_slug()["one"]["discordGuide"]["hash"])
        self.discord.requests.clear()
        self.ok("update", "--tell")
        self.assertEqual([], self.discord.requests)

    def test_a_project_of_another_machine_and_one_without_a_guide_get_no_request(self):
        self.apply(self.commit)
        self.describe()
        entries = self.entries()
        del entries[1]["discordGuide"]
        entries[0]["owner"] = "laptop"
        self.projects(*entries)
        self.ok("settings", "set", "--key", "machineName", "--value", "other")
        self.ok("update", "--tell")
        self.assertEqual([], self.discord.requests)

    def test_an_older_gateway_gives_the_line_about_the_restart(self):
        self.apply(OLD)
        self.describe()
        ticks = int(Path("/proc/self/stat").read_bytes().rsplit(b")", 1)[1].split()[19])
        (self.home / "gateway.pid").write_text(json.dumps({"pid": os.getpid(), "start_time": ticks}))
        self.ok("update", "--tell", env={"FAKE_INSTALL_MODE": "restart"})
        self.assertEqual(self.message("one", version=self.new, restart=True), self.contents()[self.A])

    def fails_in_discord(self, status, **env):
        """`update --tell` with a Discord that does not take the message. Its state and exit code stay."""
        self.apply(self.commit)
        self.describe()
        self.ok("settings", "set", "--key", "machineName", "--value", "other")
        ids = {slug: self.message_id(slug) for slug in ("one", "two")}
        guides = {slug: entry["discordGuide"] for slug, entry in self.entries_by_slug().items()}
        if status == 500:
            for channel in (self.A, self.B):
                self.refuse_read(channel, 500)
        r = self.cli("update", "--tell", env=env)
        # A read of the topic that fails stops the three steps (contract 12.171).
        errors = [{"slug": slug, "error": f"the topic of the channel of {slug} was not set: {status}"}
                  for slug in ("one", "two")]
        self.assertEqual((0, ""), (r.returncode, r.stderr))
        self.assertEqual({"state": "current", "applied": self.commit, "checkout": self.commit, "restart": False,
                          "message": f"{self.new} is in use.", "open": [], "notDescribed": errors},
                         json.loads(r.stdout))
        self.assertEqual("current", self.stored()["state"])
        self.assertEqual([], [r for r in self.discord.requests if r["method"] != "GET"])
        self.assertEqual(ids, {slug: self.message_id(slug) for slug in ids})
        self.assertEqual(guides, {slug: entry["discordGuide"] for slug, entry in self.entries_by_slug().items()})
        self.assertNotIn(TOKEN, r.stdout)
        # The next run tries again.
        out = self.ok("update", "--tell")
        self.assertNotIn("notDescribed", out)
        self.assertEqual(self.message("one", version=self.new, machine="other"), self.contents()[self.A])

    def test_a_read_of_the_topic_that_gets_403_writes_nothing(self):
        self.apply(self.commit)
        self.describe()
        self.ok("settings", "set", "--key", "machineName", "--value", "other")
        before = (self.contents(), self.entries_by_slug())
        for channel in (self.A, self.B):
            self.refuse_read(channel, 403)
        out = self.ok("update", "--tell")
        self.assertEqual([{"slug": slug, "error": f"the topic of the channel of {slug} was not set: 403"}
                          for slug in ("one", "two")], out["notDescribed"])
        self.assertEqual([("GET", f"/channels/{channel}") for channel in (self.A, self.B)],
                         [(r["method"], r["path"]) for r in self.discord.requests])
        self.assertEqual(before, (self.contents(), self.entries_by_slug()))

    def test_a_discord_that_answers_500_stops_no_update(self):
        self.fails_in_discord(500)

    def test_a_discord_that_does_not_answer_stops_no_update(self):
        with socket.socket() as free:
            free.bind(("127.0.0.1", 0))
            url = f"http://127.0.0.1:{free.getsockname()[1]}"      # nothing listens there after this block
        self.fails_in_discord("URLError", ISSUE_FLOW_DISCORD_API=url)

    def test_without_a_token_only_a_changed_message_is_named(self):
        self.apply(self.commit)
        self.describe()
        out = self.ok("update", "--tell", env={"DISCORD_BOT_TOKEN": ""})
        self.assertNotIn("notDescribed", out)
        self.ok("settings", "set", "--key", "machineName", "--value", "other")
        out = self.ok("update", "--tell", env={"DISCORD_BOT_TOKEN": ""})
        self.assertEqual([{"slug": "one", "error": self.NO_TOKEN}, {"slug": "two", "error": self.NO_TOKEN}],
                         out["notDescribed"])

    def test_a_failed_update_still_writes_the_message(self):
        self.apply(OLD)
        self.describe()
        self.ok("settings", "set", "--key", "machineName", "--value", "other")
        r = self.cli("update", "--tell", env={"FAKE_INSTALL_MODE": "1 why"})
        self.assertEqual((1, ""), (r.returncode, r.stdout))
        self.assertEqual(self.message("one", version=f"issue-flow {OLD[:7]}", waits=self.new, machine="other"),
                         self.contents()[self.A])

    def test_without_tell_no_message_is_written(self):
        self.apply(OLD)
        self.describe()
        self.ok("update")
        self.assertEqual([], self.discord.requests)

    def test_after_an_uninstall_no_pinned_message_is_read_or_written(self):
        self.apply(self.commit)
        self.describe()
        self.ok("settings", "set", "--key", "machineName", "--value", "other")     # the message has another text now
        self.write("applied.json", {"version": 1, "commit": None, "uninstalled": True})
        out = self.ok("update", "--tell")
        self.assertEqual(("off", None), (out["state"], out.get("notDescribed")))
        self.assertEqual([], self.discord.requests)


class PinnedMessageOfAWatch(WatchBase):
    """Contract 12.166: a watch that ends without a new run writes the pinned message, too."""

    def test_another_run_brought_the_version_into_use(self):
        self.ok("settings", "set", "--key", "discord.guildId", "--value", "3" * 18)
        (self.tmp / "one").mkdir()
        self.projects(self.one(path=str(self.tmp / "one")))
        self.apply(OLD)
        self.ok("discord", "describe", "--all")
        self.cards(one="t_1")
        process = self.start()
        self.until_waiting("t_1")
        self.assertIn("**Waits:**", next(iter(self.discord.messages.values()))["content"])
        self.apply(self.commit)
        self.assertEqual(self.waiting() | {"applied": OLD}, self.ended(process))
        self.assertNotIn("**Waits:**", next(iter(self.discord.messages.values()))["content"])


class Version(UpdateBase):
    AHEAD = {"latest": NEWER, "update_available": True}

    def setUp(self):
        super().setUp()
        self.make_checkout()

    def hermes_files(self, revision=None, pinned=False, record=True, **row):
        """The install record of the checkout and one row of the check, in the form of Hermes."""
        install = {"pinned": pinned, "revision": self.commit, "source": SOURCE}
        if record:
            (self.home / "plugins" / ".install-metadata.json").write_text(json.dumps(
                {"another": {"pinned": True, "revision": OLD, "source": "x"}, "issue-flow": install}))
        checks = self.home / "plugin-update-checks"
        checks.mkdir(exist_ok=True)
        other = {"name": "another", "class": "git", "latest": OLD, "update_available": True}
        (checks / "results.json").write_text(json.dumps([other, dict(
            {"name": "issue-flow", "class": "git", "current": revision or self.commit, "latest": None,
             "update_available": None, "needs_fixing": None, "min_hermes": None, "reason": "",
             "checked_install": dict(install, revision=revision or self.commit)}, **row)]))

    def shows(self, message, **changes):
        before = {path: path.read_bytes() for path in self.home.rglob("*") if path.is_file()}
        self.assertEqual(self.ok("version"), dict({"applied": self.commit, "checkout": self.commit, "pinned": False,
                                                   "mainAhead": None, "latest": None, "message": message,
                                                   "update": None, "restartDue": False}, **changes))
        self.assertEqual({path: path.read_bytes() for path in self.home.rglob("*") if path.is_file()}, before)
        self.assertEqual((self.calls(), self.install_log.exists()), ([], False))

    def test_main_is_ahead(self):
        self.apply(self.commit)
        self.hermes_files(**self.AHEAD)
        self.shows(f"{self.new} is in use. main is ahead: {NEWER[:7]}.", mainAhead=True, latest=NEWER)

    def test_main_is_not_ahead(self):
        self.apply(OLD)
        self.hermes_files(latest=self.commit, update_available=False)
        self.shows(f"issue-flow {OLD[:7]} is in use. The checkout has {self.commit[:7]}, which is not in use yet. "
                   "main is not ahead.", applied=OLD, mainAhead=False, latest=self.commit)

    def test_a_row_for_an_older_revision(self):
        self.apply(self.commit)
        self.hermes_files(revision=OLD, **self.AHEAD)
        self.shows(f"{self.new} is in use. Hermes has not looked at main for this version yet.")

    def test_a_row_that_does_not_answer(self):
        """A look that failed, a row for another source, and an answer that is no commit."""
        self.apply(self.commit)
        message = f"{self.new} is in use. Hermes has not looked at main for this version yet."
        for row in ({"reason": "ls-remote failed: x"}, {"latest": "", "update_available": False},
                    {"latest": "2.0", "update_available": True}, dict(self.AHEAD, **{"class": "catalog"}),
                    dict(self.AHEAD, checked_install={"pinned": False, "revision": self.commit, "source": "other"})):
            with self.subTest(row):
                self.hermes_files(**row)
                self.shows(message)

    def test_a_pinned_install(self):
        self.apply(self.commit)
        self.hermes_files(pinned=True, update_available=False)
        self.shows(f"{self.new} is in use. The install is pinned.", pinned=True)

    def test_no_checkout(self):
        self.apply(OLD)
        self.hermes_files(**self.AHEAD)
        self.checkout.rename(self.tmp / "away")
        self.shows(f"issue-flow {OLD[:7]} is in use. There is no tracked install.", applied=OLD, checkout=None,
                   pinned=None)
        (self.flow / "applied.json").unlink()
        self.shows("The commit in use is not known. There is no tracked install.", applied=None, checkout=None,
                   pinned=None)

    def test_no_applied_file(self):
        self.hermes_files(**self.AHEAD)
        self.shows(f"The commit in use is not known. The checkout has {self.commit[:7]}, which is not in use yet. "
                   f"main is ahead: {NEWER[:7]}.", applied=None, mainAhead=True, latest=NEWER)

    def test_the_last_result_of_an_update(self):
        self.apply(self.commit)
        self.hermes_files(**self.AHEAD)
        update = {"version": 1, "at": EARLIER, "state": "applied", "checkout": self.commit,
                  "message": f"{self.new} is in use.", "restartSince": EARLIER}
        self.write("update.json", update)
        self.shows(f"{self.new} is in use. main is ahead: {NEWER[:7]}.", mainAhead=True, latest=NEWER, update=update)

    def test_a_restart_is_due_only_while_the_running_gateway_is_older(self):
        """Contract 12.185."""
        self.apply(self.commit)
        self.hermes_files(**self.AHEAD)
        ticks = int(Path("/proc/self/stat").read_bytes().rsplit(b")", 1)[1].split()[19])
        running = {"pid": os.getpid(), "start_time": ticks}
        for since, gateway, due in (("2999-01-01T00:00:00Z", running, True),
                                    ("2000-01-01T00:00:00Z", running, False),      # restarted since
                                    (None, running, False),
                                    ("2999-01-01T00:00:00Z", None, False)):        # no running gateway
            with self.subTest(since=since, gateway=gateway):
                (self.home / "gateway.pid").unlink(missing_ok=True)
                if gateway:
                    (self.home / "gateway.pid").write_text(json.dumps(gateway))
                update = {"version": 1, "at": EARLIER, "state": "applied", "checkout": self.commit,
                          "message": f"{self.new} is in use.", "restartSince": since}
                self.write("update.json", update)
                self.shows(f"{self.new} is in use. main is ahead: {NEWER[:7]}.", mainAhead=True, latest=NEWER,
                           update=update, restartDue=due)

    def test_files_that_cannot_be_read_give_null(self):
        message = (f"The commit in use is not known. The checkout has {self.commit[:7]}, which is not in use yet. "
                   "Hermes has not looked at main for this version yet.")
        files = (self.flow / "applied.json", self.flow / "update.json", self.flow / "projects.json",
                 self.home / "plugins" / ".install-metadata.json",
                 self.home / "plugin-update-checks" / "results.json")
        self.shows(message, applied=None, pinned=None)
        for content in (b"{", b"\xff\xfe", b"[1]", b'{"issue-flow": 1, "commit": 5}'):
            with self.subTest(content):
                for path in files:
                    path.parent.mkdir(exist_ok=True)
                    path.write_bytes(content)
                shown = json.loads(content) if content.startswith(b'{"') else None
                self.shows(message, applied=None, pinned=None, update=shown)

    def test_a_git_that_cannot_run_gives_no_checkout(self):
        self.apply(OLD)
        self.env["ISSUE_FLOW_GIT_BIN"] = os.path.join(str(self.tmp), "no-git")
        self.shows(f"issue-flow {OLD[:7]} is in use. There is no tracked install.", applied=OLD, checkout=None,
                   pinned=None)


class HostMode(UpdateBase):
    """Contract 12.198: `version` names each plugin that does not work with `plugins.isolation: host`."""

    PROJECTS = ("issue-flow-projects gives a running gateway no new routes and no new plugin code while plugins.isolation "
                "is host: run `hermes -p default config set plugins.isolation in_process` and restart the gateway.")
    CHANNELS = ("issue-flow-channels makes no thread and files no chat while plugins.isolation is host: run "
                "`hermes -p {} config set plugins.isolation in_process` and restart the gateway.")

    def setting(self, home, isolation, *enabled):
        home.mkdir(parents=True, exist_ok=True)
        (home / "config.yaml").write_text(f"plugins:\n  isolation: {isolation}\n")
        (home / "fake-config.json").write_text(json.dumps({"plugins": {"isolation": isolation, "enabled": list(enabled)}}))

    def assert_message(self, *sentences):
        self.assertEqual(self.ok("version")["message"],
                         " ".join(["The commit in use is not known. There is no tracked install.", *sentences]))

    def test_one_sentence_for_each_plugin_at_the_end(self):
        self.setting(self.home, "host", "issue-flow", "issue-flow-projects")
        self.assert_message(self.PROJECTS)
        self.setting(self.home / "profiles" / "if-pm", " Host ", "issue-flow-channels")
        self.assert_message(self.PROJECTS, self.CHANNELS.format("if-pm"))
        self.setting(self.home, "in_process", "issue-flow-projects")
        self.assert_message(self.CHANNELS.format("if-pm"))
        self.assertEqual(self.calls()[-2:], [["config", "get", "--json", "plugins"],
                                             ["config", "get", "--json", "plugins"]])

    def test_the_sentence_names_the_pm_profile_of_the_settings(self):
        self.ok("settings", "set", "--key", "pmProfile", "--value", "lead")
        self.setting(self.home / "profiles" / "lead", "host", "issue-flow-channels")
        self.assert_message(self.CHANNELS.format("lead"))

    def test_no_sentence_for_a_plugin_that_is_not_enabled_or_that_works(self):
        self.setting(self.home, "host", "issue-flow", "issue-flow-channels")
        self.setting(self.home / "profiles" / "if-pm", "host", "issue-flow-oversight", "issue-flow-projects")
        self.assert_message()

    def test_without_the_word_hermes_is_not_asked(self):
        self.setting(self.home, "host", "issue-flow-projects")
        (self.home / "config.yaml").write_text("plugins:\n  enabled: [issue-flow-projects]\n")
        self.assert_message()
        self.assertEqual(self.calls(), [])

    def test_the_setting_of_the_administrator_counts(self):
        self.setting(self.home, "host", "issue-flow-projects")
        (self.home / "config.yaml").unlink()
        managed = self.tmp / "managed"
        managed.mkdir()
        (managed / "config.yaml").write_text("plugins:\n  isolation: host\n")
        self.env["HERMES_MANAGED_DIR"] = str(managed)
        self.assert_message(self.PROJECTS)

    def test_a_setting_that_cannot_be_read_gives_no_sentence(self):
        self.setting(self.home, "host", "issue-flow-projects")
        self.env["ISSUE_FLOW_HERMES_BIN"] = str(self.tmp / "no-hermes")
        self.assert_message()


if __name__ == "__main__":
    unittest.main()
