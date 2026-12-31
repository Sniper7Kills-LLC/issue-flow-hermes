"""issue-flow: the plugin that keeps an install of issue-flow current (contract 12.69).

Hermes updates the checkout of this repository at `<home>/plugins/issue-flow`. That changes no file that a profile uses.
The idle task `apply` runs `projects.py update --tell --watch` of the checkout. While a card runs, it looks for a quiet
moment for almost an hour. Then it brings the files into use with `install.sh --update` (contract 12.65, 12.67 and 12.165).
"""

import json
import logging
import os
import shutil
import subprocess
import sys
from pathlib import Path

NAME = "issue-flow"
CHECKOUT = Path(__file__).parent
WATCH_SECONDS = 3300        # Hermes runs the task again one hour after its start, so this run must have ended by then.
log = logging.getLogger(__name__)


def child_env(home):
    """The environment of `projects.py`. HERMES_HOME of a gateway can name another profile."""
    env = dict(os.environ, HERMES_HOME=str(home))
    if not env.get("ISSUE_FLOW_HERMES_BIN") and not shutil.which("hermes", path=env.get("PATH")):
        # A gateway that runs as a service can have a PATH without `hermes`. It is beside this Python then.
        beside = Path(sys.executable or "python3").parent / "hermes"
        if beside.is_file():
            env["ISSUE_FLOW_HERMES_BIN"] = str(beside)
    return env


def update(home):
    """(the level, the line for the log) of one `projects.py update --tell --watch`."""
    checkout, place = Path(os.path.realpath(CHECKOUT)), home / "plugins" / NAME
    # A link at this place leads to a checkout that Hermes does not update, so it is another place.
    if checkout != Path(os.path.realpath(place.parent)) / NAME:
        return logging.WARNING, f"{NAME}: {checkout} is not {place}; nothing is updated"
    # Nothing stops this process: a run that is stopped halfway leaves files of two versions. It ends by itself.
    done = subprocess.run(["python3", str(checkout / "scripts" / "projects.py"), "--hermes-home", str(home),
                           "update", "--tell", "--watch", str(WATCH_SECONDS)], capture_output=True, encoding="utf-8",
                          errors="replace", stdin=subprocess.DEVNULL, env=child_env(home))
    if done.returncode == 0:
        try:
            message = json.loads(done.stdout)["message"]
        except (ValueError, KeyError, TypeError):
            message = None
        if isinstance(message, str) and message:
            return logging.INFO, message
    lines = done.stderr.strip().splitlines()
    return logging.WARNING, (lines[-1] if done.returncode and lines else
                             f"{NAME}: projects.py ended with exit {done.returncode} and without a message")


def register(ctx):
    add = getattr(ctx, "register_idle_task", None)
    if add is None:         # an older Hermes
        return

    def apply(_run):
        try:
            # Hermes gives the home of the profile that holds this plugin. It is known only while the task runs.
            level, line = update(Path(ctx.state.profile_home))
        except Exception as error:
            level, line = logging.WARNING, f"{NAME}: the update did not run: {' '.join(str(error).split())}"
        log.log(level, "%s", line)
        return line         # `hermes plugins idle-tasks` shows it

    add("apply", apply, interval_hours=1, min_idle_hours=0, first_run="immediate")
