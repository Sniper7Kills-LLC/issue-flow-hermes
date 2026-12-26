"""Tests for `projects.py update` and `projects.py version` (contract sections 12.67 and 12.68).

Each test has a temporary Hermes home with a real Git checkout at `plugins/issue-flow`. Its `install.sh` is a fake
that keeps the interface of section 12.65. The fake `hermes` of tests/fixtures/projects/ gives the boards.
No test runs the real installer.
"""

import json
import os
import re
import subprocess
import sys
import unittest

try:
    from tests.test_projects import SCRIPT, TOKEN, Base, FakeDiscord
except ImportError:
    from test_projects import SCRIPT, TOKEN, Base, FakeDiscord

# FAKE_INSTALL_MODE: ok (default), restart, silent, killed, or `<exit code> <text for stderr>`.
# FAKE_INSTALL_SOURCE: the commit that applied.json gets, when it is not the one of the checkout.
# FAKE_START_BEFORE and FAKE_START_AFTER: a state of the fake hermes that comes into place before or after the call of
# the `--before-write` file.
INSTALL = r'''#!/usr/bin/env bash
set -u
src=$(cd "$(dirname "$0")" && pwd)
{ printf '%s\0' "$@"; } > "$FAKE_INSTALL_LOG.args"
env -0 > "$FAKE_INSTALL_LOG.env"
pwd > "$FAKE_INSTALL_LOG.cwd"
echo call >> "$FAKE_INSTALL_LOG"
mode=${FAKE_INSTALL_MODE:-ok}
case $mode in
  [0-9]*) echo "a line before" >&2; printf '%s\n' "${mode#* }" >&2; exit "${mode%% *}";;
  silent) exit 7;;
  killed) kill -9 $$;;
esac
[ -z "${FAKE_START_BEFORE:-}" ] || cp "$FAKE_START_BEFORE" "$FAKE_HERMES_STATE"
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
if [ "$mode" = restart ]; then
  echo "issue-flow ${commit:0:7} is installed. Restart the gateway: the Python files of the Projects page changed."
else
  echo "issue-flow ${commit:0:7} is installed. No restart is needed."
fi
'''
OLD = "0123456789abcdef0123456789abcdef01234567"
NEWER = "fedcba9876543210fedcba9876543210fedcba98"
TIME = re.compile(r"\d{4}-\d\d-\d\dT\d\d:\d\d:\d\dZ")
EARLIER = "2026-12-01T10:00:00Z"
RESTART = (" Restart the gateway of this machine, and `hermes serve` or `hermes dashboard` when one runs: "
           "the Projects page still runs the old version.")
NEXT = " The next look is in about one hour."
STOPPED = "install.sh: stopped, nothing was changed: "
SOURCE = "https://github.com/Sniper7Kills-LLC/issue-flow-hermes.git"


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
        """The boards that were read, in the order of the calls."""
        return [argv[2] for argv in self.calls()]

    def installs(self):
        return len(self.install_log.read_text().splitlines()) if self.install_log.exists() else 0

    def assert_stored(self, state, message, restart_since, checkout):
        stored = self.stored()
        self.assertRegex(stored["at"], TIME)
        since = stored["at"] if restart_since == "now" else restart_since
        self.assertEqual(stored, {"version": 1, "at": stored["at"], "state": state, "checkout": checkout,
                                  "message": message, "restartSince": since})

    def no_folder_left(self):
        names = {path.name for path in self.flow.iterdir()}
        self.assertLessEqual(names, {"projects.json", "applied.json", "update.json"})

    def updates(self, state, message, applied=None, restart=False, since=None, **env):
        """`update` exits with 0. The whole object, the whole `update.json`, and no folder that stays."""
        out = self.ok("update", env=env)
        self.assertEqual(out, {"state": state, "applied": applied, "checkout": self.commit, "restart": restart,
                               "message": message})
        self.assert_stored(state, message, since, self.commit)
        self.no_folder_left()

    def update_fails(self, message, since=None, checkout="", **env):
        r = self.cli("update", env=env)
        self.assertEqual((r.returncode, r.stdout, r.stderr), (1, "", f"projects.py: {message}\n"))
        self.assert_stored("failed", message, since, self.commit if checkout == "" else checkout)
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
        self.assertEqual(self.calls(), [["kanban", "--board", "if-one", "list", "--json"]])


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
                          "HERMES_RUNTIME_DIR=/opt/runtime "] * 3)

    def test_a_relative_home_and_a_home_with_a_space(self):
        moved = self.home.rename(self.tmp / "a home")
        r = subprocess.run([sys.executable, str(SCRIPT), "--hermes-home", "a home", "update"],
                           capture_output=True, text=True, env=self.env, cwd=str(self.tmp))
        self.assertEqual((r.returncode, r.stderr), (0, ""))
        self.assertEqual(json.loads(r.stdout), {"state": "applied", "applied": self.commit, "checkout": self.commit,
                                                "restart": False, "message": f"{self.new} is in use."})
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


class UpdateTell(UpdateCommandBase):
    """`update --tell` (contract 12.68): one post in the channel of each project of this machine."""

    A, B, C = "111111111111111111", "222222222222222222", "333333333333333333"
    STAYS = " The version before stays in use."
    SOME = " Some files can be new already."
    NO_TOKEN = ("no Discord bot token: DISCORD_BOT_TOKEN is not in the environment of this process "
                "and not in the .env file of the Hermes home")

    def setUp(self):
        super().setUp()
        self.discord = FakeDiscord()
        self.addCleanup(self.discord.stop)
        self.env.update(DISCORD_BOT_TOKEN=TOKEN, ISSUE_FLOW_DISCORD_API=self.discord.url)
        self.projects(self.one(), self.two())
        self.restart = (f"{self.new} is in use on this machine. Please restart the gateway at a quiet moment: "
                        "the Projects page still runs the old version.")

    def one(self, **more):
        return dict({"slug": "one", "board": "if-one", "discordChannel": self.A}, **more)

    def two(self, **more):
        return dict({"slug": "two", "board": "if-two", "discordChannel": self.B}, **more)

    def not_in_use(self, reason, end):
        return f"{self.new} is on this machine and not in use: {reason}.{end}"

    def posted(self):
        """The posts since the last call: (channel, text). Each request is checked as a whole."""
        out = []
        for request in self.discord.requests:
            channel = request["path"].split("/")[2]
            text = request["body"]["content"]
            self.assertEqual({key: request[key] for key in ("method", "path", "auth", "body")},
                             {"method": "POST", "path": f"/channels/{channel}/messages", "auth": "Bot " + TOKEN,
                              "body": {"content": text, "allowed_mentions": {"parse": []}}})
            out.append((channel, text))
        self.discord.requests.clear()
        return out

    def tells(self, state, *posts, not_told=None, told=None, to_tell=None, **env):
        """`update --tell` exits with 0. The posts, `notTold`, `told` and `toTell`, each as a whole."""
        out = self.ok("update", "--tell", env=env)
        self.assertEqual((out["state"], out.get("notTold")), (state, not_told))
        self.assertEqual(self.posted(), list(posts))
        self.assert_told(told, to_tell)
        return out

    def fails_and_tells(self, *posts, not_told=None, told=None, to_tell=None, **env):
        r = self.cli("update", "--tell", env=env)
        self.assertEqual((r.returncode, r.stdout), (1, json.dumps({"notTold": not_told}) + "\n" if not_told else ""))
        self.assertEqual(r.stderr, f"projects.py: {self.stored()['message']}\n")
        self.assertEqual(self.stored()["state"], "failed")
        self.assertEqual(self.posted(), list(posts))
        self.assert_told(told, to_tell)

    def assert_told(self, told, to_tell=None):
        stored = self.stored()
        self.assertEqual((stored.get("told"), stored.get("toTell")), (told, to_tell))
        self.assertNotIn(TOKEN, json.dumps(stored))

    def refuse(self, channel, times=1):
        self.discord.script[("POST", f"/channels/{channel}/messages")] = [(500, {"message": "broken"}, None)] * times

    def test_applied_with_a_restart(self):
        out = self.tells("applied", (self.A, self.restart), (self.B, self.restart),
                         told={"message": self.restart, "channels": [self.A, self.B]}, FAKE_INSTALL_MODE="restart")
        self.assertEqual(out, {"state": "applied", "applied": self.commit, "checkout": self.commit, "restart": True,
                               "message": f"{self.new} is in use." + RESTART})
        self.tells("current", told={"message": self.restart, "channels": [self.A, self.B]})

    def test_stopped_is_told_once(self):
        text = self.not_in_use("why", self.STAYS)
        told = {"message": text, "channels": [self.A, self.B]}
        mode = {"FAKE_INSTALL_MODE": f"3 {STOPPED}why"}
        out = self.tells("stopped", (self.A, text), (self.B, text), told=told, **mode)
        self.assertEqual(out, {"state": "stopped", "applied": None, "checkout": self.commit, "restart": False,
                               "message": f"{self.new} is here and not in use: why."})
        self.tells("stopped", told=told, **mode)
        self.cards(one="t_1")
        self.tells("waiting", told=told)
        self.cards()
        self.tells("stopped", told=told, **mode)
        other = self.not_in_use("another", self.STAYS)
        self.tells("stopped", (self.A, other), (self.B, other), told={"message": other, "channels": [self.A, self.B]},
                   FAKE_INSTALL_MODE=f"3 {STOPPED}another")

    def test_failed_is_told_once(self):
        text = self.not_in_use(f"{self.new} is not completely in place: install.sh: cp failed; "
                               "run projects.py update again", self.SOME)
        told = {"message": text, "channels": [self.A, self.B]}
        self.fails_and_tells((self.A, text), (self.B, text), told=told, FAKE_INSTALL_MODE="1 install.sh: cp failed")
        self.fails_and_tells(told=told, FAKE_INSTALL_MODE="1 install.sh: cp failed")

    def test_failed_without_a_checkout(self):
        self.checkout.rename(self.tmp / "away")
        text = ("issue-flow (unknown commit) is on this machine and not in use: there is no tracked install: "
                f"{self.checkout} is missing.{self.SOME}")
        self.fails_and_tells((self.A, text), (self.B, text), told={"message": text, "channels": [self.A, self.B]})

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
        text = self.not_in_use("why", self.STAYS)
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
        text = self.not_in_use(f"{self.new} is not completely in place: why; run projects.py update again", self.SOME)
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
        """The reason has an address with a password, a card id and two boards of the registry."""
        reason = ("cannot read https://will:pass@w0rd@example.com/x?token=s3cret for t_0a1b2c3d and x_t_0a1b2c3d_y on if-one and if-far, "
                  "not if-one-more @everyone")
        shown = "cannot read https://***@example.com/x for *** and x_***_y on *** and ***, not if-one-more @everyone"
        self.projects(self.one(), {"slug": "far", "board": "if-far", "owner": "laptop"})
        text = self.not_in_use(shown, self.STAYS)
        self.tells("stopped", (self.A, text), told={"message": text, "channels": [self.A]},
                   FAKE_INSTALL_MODE=f"3 {STOPPED}{reason}")
        text = self.not_in_use(f"{self.new} is not completely in place: {shown}; run projects.py update again", self.SOME)
        self.fails_and_tells((self.A, text), told={"message": text, "channels": [self.A]},
                             FAKE_INSTALL_MODE=f"1 {reason}")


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
                                                   "update": None}, **changes))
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


if __name__ == "__main__":
    unittest.main()
