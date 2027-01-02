#!/usr/bin/env python3
"""Registry of issue-flow projects: one clone, one Kanban board and one Discord channel each.

    projects.py [--hermes-home DIR] list [--client C] [--cards [--open]] [--parked]
    projects.py [--hermes-home DIR] show --slug S
    projects.py [--hermes-home DIR] add --slug S --client C
                    (--path DIR | --clone URL [--dest DIR] | --create-repo [OWNER/]NAME [--visibility V]
                     [--description D] [--dest DIR])
                    [--board B] [--discord-channel ID | --discord-create [--discord-name N] | --no-discord]
                    [--notify-target T]
    projects.py [--hermes-home DIR] set --slug S [--client C] [--discord-channel ID|none]
                                        [--notify-target T|none]
    projects.py [--hermes-home DIR] set --slug S --owner local|MACHINE
    projects.py [--hermes-home DIR] set --slug S --hold REASON [--hold-by NAME] | --release-hold
    projects.py [--hermes-home DIR] transfer --slug S (--to MACHINE | --from MACHINE) [--dest DIR]
                                        [--as NAME] [--no-cards] [--continue [--run RUN]] [--dry-run]
    projects.py [--hermes-home DIR] transfer-status --slug S
    projects.py [--hermes-home DIR] leftovers --slug S [--clear [--dry-run] [--accept-loss]]
    projects.py [--hermes-home DIR] machine-projects --machine MACHINE
    projects.py [--hermes-home DIR] remove --slug S [--archive-board]
    projects.py [--hermes-home DIR] channel-prompt --slug S
    projects.py [--hermes-home DIR] machines
    projects.py [--hermes-home DIR] remote-status --slug S [--no-digest]
    projects.py [--hermes-home DIR] digest --slug S
    projects.py [--hermes-home DIR] parked show --slug S --card ID | answer --slug S --card ID --text-file F
    projects.py [--hermes-home DIR] request --slug S --title T --text-file F [--from NAME]
    projects.py [--hermes-home DIR] pm-session --slug S
    projects.py [--hermes-home DIR] update [--tell [--watch SECONDS]]
    projects.py [--hermes-home DIR] version
    projects.py [--hermes-home DIR] settings get | set --key K --value V [--key K --value V ...]
    projects.py [--hermes-home DIR] client list | add --slug S [--name N] [--github-owner O]
                    [--discord-category ID] [--data-dir DIR] | set --slug S ... | remove --slug S
    projects.py [--hermes-home DIR] discord channels | create-channel --name N
                    [--category ID | --client C] [--topic T] | file-chats --slug S
                    | describe (--slug S | --all) [--force]
                    | status --slug S --file F | ask --slug S --file F [--mention USER]
                    | answered --slug S --message ID --file F
    projects.py [--hermes-home DIR] github owners
    projects.py [--hermes-home DIR] spec show --slug S | page --slug S --path P
                    | comment --slug S --page P [--section ID] --text T [--author A]
                    | comment-remove --slug S --id ID
    projects.py [--hermes-home DIR] idea add --client C --slug S [--name N] [--members P,P,...]
                    [--kickoff TEXT | --kickoff-file F] | list [--client C] [--state] | show --slug S
                    | say --slug S (--text T | --text-file F) | log --slug S [--since N]
                    | remove --slug S [--disband] | notify [--slug S] [--dry-run] | context --slug S
                    | questions --slug S [--request] | answer --slug S --answers-file F
                    | hand-off --slug S [--dry-run] [--only NAME,...] [--discord-create | --no-discord]
                    | plan --slug S [--force] | approve --slug S | continue --slug S
                    | amend --slug S (--text T | --text-file F)

Files under `<hermes home>/issue-flow/` (home: --hermes-home, else $HERMES_HOME, else ~/.hermes):
`projects.json` (registry and clients) and `settings.json`. Both are local to the machine; writes are
atomic and keep keys this script does not know. A Discord channel is bound to a project by three
writes to the config.yaml of the home itself (the default profile, whose gateway owns the shared
bot): a `gateway.profile_routes` entry and `discord.free_response_channels` through the real
`hermes config set` CLI, `discord.channel_prompts.<id>` by a text edit of that one mapping (the CLI
cannot store the text; see `edit_channel_prompt`). Every write is read back through `hermes config
get` and the file is put back as it was when the read-back differs. `remove` never deletes the clone
or the Discord channel. Only `leftovers --clear` deletes a clone. Only `request` creates a label. This script never writes `.issue-flow.json` and
never starts a PM.

Hermes reads `gateway.profile_routes` only at its start. So a command that changed a route asks the running gateway
to use the new routes, with `hermes issue-flow-use-routes` of the plugin issue-flow-projects (contract 12.180). The
output has `gateway`, with the restart, only when the gateway did not take them. Hermes reads the ignored channels,
the prompt and the free channels again without a restart.

Each project has an owner (contract 12.20): `local` or the id of another machine. A project of
another owner refuses each write to its entry, its clone and its channel. These commands work for every owner:
`set --owner`, `request`, `parked answer`, `transfer`, and the internal `transfer-step`.

A project can be on hold (contract 12.189). Its entry and the local file of its clone then have `hold`. `cards.py`
refuses its work, the channel prompt and the pinned message say it, and a transfer takes the hold with it. A Kanban card
can set a hold and cannot release one.

`transfer` (contract 12.23) moves a project to or from a saved SSH machine. It runs the other half there as
the internal command `transfer-step` of the installed projects.py. The board of the project moves with all of its
cards, and the old board goes into the folder `boards/_archived` of its machine. With `--no-cards`, the cards stay on
the source (contract 12.188). A second run continues after a failure. With `--continue` it also takes the `--dest`,
`--as` and `--no-cards` of the run that failed or stopped (contract 12.106). `--run` names that
run by the `run` of `transfer-status`. When another move ran after it, the command moves nothing.
Before each step and at its end, a move writes its state to `<hermes home>/issue-flow/transfers/<slug>.json` (contract
12.91). `transfer-status` prints that state. `machine-projects` prints the slugs in the registry of a saved SSH
machine, and which of them that machine owns. Both only read. Each side of a move also keeps its own record in
`transfers/<slug>.given.json` or `<slug>.received.json`. `transfer-status` prints the newer one as `last`, and `show`
names the earlier machine as `movedFrom` (contract 12.190). While a move runs on this machine, `set` and `remove` of
the project are refused (contract 12.95). `list` and `machine-projects` give the `key` of each project, because two
machines can use one slug for two projects. `remove` deletes the state of the last move (contract 12.106).
So do the steps `take` and `release` of a later move that the other machine calls (contract 12.109).

`leftovers` (contract 12.191) lists what a project that moved away left on this machine: the clone, its worktrees and
the retired boards. `only` names what exists nowhere else. With `--clear`, it makes a backup of the boards and then
removes all three. The entry stays. It refuses commits, stashes and changed files that are only here. With
`--accept-loss`, it also removes ignored files and the workspaces of cards. A Kanban card cannot clear.

`machines` and `remote-status` (contract 12.21) only read. `remote-status` asks the owner of a project for its board
over SSH ($ISSUE_FLOW_SSH_BIN, default `ssh`) and reads the newest PM digest from the forge with `gh`. With `--no-digest`
it starts no `gh`. `digest` (contract 12.99) reads only that digest, for every owner.

`parked show` and `parked answer` (contract 12.22) read and answer one parked card on the machine that owns the project.
For another machine they make one SSH call. `parked answer` comments the card there and completes it.

`request` (contract 12.42) makes one issue with the label `from:NAME` on the repository of a project, with `gh`. An open
issue with the same title is returned instead. It works for every owner, because the forge is the same.

`update` (contract 12.67) brings the commit of the checkout `<hermes home>/plugins/issue-flow` into use with its
`install.sh --update`. It waits while a card runs on a board of this machine. The last result is in `<hermes home>/issue-flow/
update.json`. `version` only reads: the commit in use, the one of the checkout, and whether `main` is ahead. The internal
command `update-look` is the look at the boards that install.sh runs directly before it writes. `update --tell` (contract
12.68) also posts in the Discord channel of each project of this machine when a restart is needed, and when the new
version did not come into use. Each text goes to a channel once. After an uninstall, `update` does nothing (contract 12.72).
With `--watch` (contract 12.165), a version that waits is tried again at the next quiet moment within this time. When it
waited for more than 12 hours, `--tell` says so once in the channel of the project whose card runs. When the update
changed Python files of a plugin, `update` asks the running gateway to load them again, and it says that a restart is
needed only when that did not work (contract 12.181).

`spec` (contract 11.7) reads the package `<clone>/docs/specs` and writes exactly one file there, `review-comments.md`
(atomically, existing text kept byte for byte, a file it cannot parse never rewritten), plus `<hermes home>/issue-flow/
spec-comments.json`, the ids of the comments this tool added (only those can be removed through it). Every path is opened
segment by segment without following links and refused when it leaves docs/specs, is a link, is not a regular file or is
larger than 8 MiB; it runs no script of the repository and never commits.

`idea` (contract 12) keeps ideas in the registry's `ideas` list: a planning folder, `<client data dir>/<client>/_planning/<slug>`
(a git repository), and a Hermes group chat room made through the gateway with scripts/room_client.py (found beside this
file). `idea remove` never deletes the folder. `idea hand-off --dry-run` (contract 12.31) reads docs/specs/repositories.json
of that folder and says what a hand-off would make; it reads GitHub with `gh` and writes nothing. Without --dry-run
(contract 12.32) it makes the repository, the clone, the seed commit and the project of each entry, or replaces the copy
of the main plan in the projects that are there. A second run goes on after a failure. `idea amend` (contract 12.33)
opens an approved plan again: it posts the change to the room and sets the stage back to `plan`.

`pm-session` (contract 11.8) looks up the project's conversation in `<hermes home>/profiles/<pmProfile>/state.db`,
opened read-only (`mode=ro`, one SELECT, a busy file is retried for 2 seconds): `{"session": {...} | null}`.

`discord file-chats` (contract 12.83) files the chats of a project's channel and of its threads under its Hermes
project. It reads the same database read-only. The gateway writes, through a command of the plugin issue-flow-channels.
`set --discord-channel` with the channel that the project has does the same. With another channel, it and `add` only
name the chats that are there, because they can belong to another project (contract 12.88).

`discord describe` (contract 12.84) sets the topic of a project's channel, and posts and pins one message that says how
the channel works. `add` and `set --discord-channel` do the same. `set` to another channel or to none, and `remove`,
unpin the message and empty the topic that this script wrote. The entry keeps both in `discordGuide`. It keeps the
last message that this machine posted itself in `discordGuideOwn`, which no transfer sends (contract 12.186). What
Discord refused then is in the list `discordLeft` of the registry, and the next `describe` tries it again (12.88).
A channel whose topic names another project is left alone, unless `describe` has `--force` (contract 12.93).

`discord status` (contract 12.167) keeps one message with the state of a project in its channel, and edits it. `discord
ask` posts a question as a new message with a thread, and `discord answered` marks it. The entry keeps their ids in
`discordStatus` and `discordQuestions`. Nothing is deleted or pinned by these three.

`add` and `idea hand-off` make a channel for each new project (contract 12.168). `--no-discord` leaves it out. Without
`--discord-create`, a failure there is a warning. One message in the new channel asks for the first message to the PM, and
the entry keeps its id in `discordFirst`. `handedOver` of the output says who has the project now.

A machine that gives a project away puts its channel into `discord.ignored_channels`, and the entry gets
`discordIgnored`. Two machines can run the same bot, and else both would answer there (contract 12.88).

The Discord token is the environment variable DISCORD_BOT_TOKEN of this process, else the line
DISCORD_BOT_TOKEN= of `<hermes home>/.env` (the file the gateway takes it from; a gateway that serves
several profiles does not pass it to a plugin's process). It is never printed, logged or written. The API base is $ISSUE_FLOW_DISCORD_API (tests).

Success: exit 0 and one JSON object on one line. Failure: exit 1 and one line on stderr that
starts with `projects.py: `. Executables: $ISSUE_FLOW_HERMES_BIN, $ISSUE_FLOW_GH_BIN,
$ISSUE_FLOW_GIT_BIN (default `hermes`, `gh`, `git`).
"""

import argparse
import base64
import concurrent.futures
import datetime
import errno
import fcntl
import hashlib
import html as htmllib
import http.client
import inspect
import io
import ipaddress
import json
import os
import posixpath
import pwd
import re
import secrets
import shlex
import shutil
import socket
import sqlite3
import stat
import subprocess
import sys
import tarfile
import tempfile
import time
import urllib.error
import uuid
import urllib.parse
import urllib.request
import zlib
from contextlib import contextmanager, suppress
from functools import cache
from html.parser import HTMLParser
from pathlib import Path
from typing import NamedTuple
from urllib.parse import unquote, urlsplit

NAME = re.compile(r"^[a-z0-9][a-z0-9-]{0,40}$")
BOARD_NAME = re.compile(r"^[a-z0-9][a-z0-9_-]{0,63}$")   # Hermes: 1-64 chars, lowercase, - and _
CHANNEL = re.compile(r"^[0-9]{17,20}$")                    # a Discord snowflake
LOCAL_FILE = ".issue-flow.hermes.local.json"
KANBAN_JOBS = 6
DISCORD_API = "https://discord.com/api/v10"
GITHUB_LOGIN = re.compile(r"^[A-Za-z0-9][A-Za-z0-9-]{0,38}$")
GITHUB_REPO = re.compile(r"^[A-Za-z0-9_][A-Za-z0-9._-]{0,99}$")
PROFILE_NAME = re.compile(r"^[a-z0-9][a-z0-9_-]{0,63}$")
PREFIX = re.compile(r"^[a-z0-9][a-z0-9_-]{0,21}$")        # prefix + a 41-character slug stays a valid board name
MACHINE_ID = re.compile(r"[A-Za-z0-9][A-Za-z0-9._-]{0,63}")
MACHINE_HOST = re.compile(r"[A-Za-z0-9][A-Za-z0-9._-]{0,252}")  # never starts with `-`: ssh reads that as an option
MACHINE_USER = re.compile(r"[A-Za-z_][A-Za-z0-9._-]{0,63}")
VISIBILITIES = ("private", "internal", "public")
CLOSED_STATUSES = ("done", "archived")
SHOWN_STATUSES = ("running", "review", "blocked")     # the cards of `remote-status`, in this order
PARKED = ("WILL", "AIBOX", "OPS")                      # `<prefix>:` starts the title of a parked card
CARD_ID = re.compile(r"t_[0-9a-f]{4,32}")
ANSWER_HEADER = "Answer from the operator:\n\n"
ANSWER_RESULT = "answered by the operator; see the last comment"
ANSWER_MAX = 2000            # with the header it stays below the 2048 characters that Hermes keeps in a large context
ANSWER_CONTROL = re.compile("[\x00-\x08\x0b-\x1f\x7f-\x9f\u2028\u2029\ufeff]")   # all but tab and newline
SSH_SECONDS = 25             # one SSH call, the connection included
GH_SECONDS = 25
TITLE_MAX = 256              # GitHub refuses a longer issue title
REQUEST_MAX = 65536          # GitHub refuses a longer issue body
OPEN_ISSUES_MAX = 10000      # `gh issue list` reads pages of 100 up to this number
REQUEST_SENDER = "oversight"
DIGEST_MAX = 6000
DIGEST = re.compile(r"<!-- issue-flow:begin\b[^>]*-->(.*?)<!-- issue-flow:end\b[^>]*-->", re.S)
NO_ANSWER = "the machine gave no answer that can be read"
TOKENS = re.compile(r"\b(?:gh[pousr]_[A-Za-z0-9]{10,}|github_pat_[A-Za-z0-9_]{10,}|sk-[A-Za-z0-9_-]{16,})")
SECRET_VALUES = re.compile(r"(?i)((?:token|password|secret|api[_-]?key)\s*[=:]\s*|bearer\s+)\S+")
RATE_LIMIT_WAIT_MAX = 10.0
PM_SESSION_WAIT = 2.0        # seconds a busy state.db is retried before pm-session answers null with a warning
USE_ROUTES = "issue-flow-use-routes"        # the command of the plugin issue-flow-projects (contract 12.180)
PLUGIN_SECONDS = 30          # for one command of a plugin; a gateway that hangs must not stop the caller
GATEWAY_RESTART = "the running gateway did not take the new routes: {}; they apply after `hermes -p default gateway restart`"
OLDER_PLUGIN = "the plugin issue-flow-projects is older there"
NO_PLUGIN_ANSWER = ("hermes ended with code {}; the plugin issue-flow-projects is not enabled there, "
                    "or it is older")
PROMPT = (
    'This channel is the issue-flow project "{slug}" of client "{client}".\n'
    "Repository: {path}. Kanban board: {board}. Forge: {type} {owner}/{repo}.\n"
    "You are the PM of this project in this channel. Work only on this repository in this\n"
    "channel. Do not act on another project's repository or board from here.\n"
    "Before you act on a request, run `cd {path}` in the terminal and look at the repository.\n"
    "With no file under `docs/specs/` and no `.issue-flow.json`, the project is not planned:\n"
    "say so, offer to plan it, and for that load the skill `project-planner` (the repository\n"
    "is empty) or `project-inherit` (the repository has code). Otherwise load the skill\n"
    "`issue-flow-pm`. A greeting or a question about this channel needs no skill.\n"
    "When a spec under `docs/specs/` is ready for review, say that it can be read and\n"
    'commented on in the Projects page, under the project\'s "Spec" control.'
)
# The last line of the prompt of a held project (contract 12.189).
PROMPT_ON_HOLD = ("\nThis project is ON HOLD: {reason}. Answer questions. Start no card and no run, merge nothing and "
                  "deploy nothing. {by} releases the hold.")
HOLD_BY = "the operator"
HOLD_REASON_MAX = 300
HOLD_BY_MAX = 80
CARD_RELEASE = "a card cannot release the hold of {}; {} does it in a normal session"
HOLD_NOT_MOVED = "target: the hold of the project did not move: the projects.py there is older"
HOLD_CHANGED = "the hold of the project changed during the move"


class ProjectsError(Exception):
    pass


# ---- process helpers ------------------------------------------------------------------------

AFTER_URL = ";:,.)]}>'\"`"       # what can close a URL in a sentence


def scrub(text):
    """Hide credentials in a URL (`https://user:token@host/x?token=y`) before the text is printed.

    The user part ends at the last `@` before the path: a password can hold an `@` that is not escaped.
    The query and the fragment are taken out, because a token can stand there (contract 12.64)."""
    def without_query(match):
        rest = match.group(2)       # up to the next white space, so it can hold the punctuation of the sentence
        return match.group(1) + rest[len(rest.rstrip(AFTER_URL)):]

    return re.sub(r"(://[^\s?#]*)[?#](\S*)", without_query, re.sub(r"(://)[^/\s]+@", r"\1***@", text))


def hermes_bin():
    return os.environ.get("ISSUE_FLOW_HERMES_BIN") or "hermes"


# The scripts for the other machine hold the source of this function, too. So they give `program`.
def hermes_argv(home, *words, program=None):
    """The arguments of a call of `hermes` with `home` as HERMES_HOME (contract 12.182).

    `home` is empty when HERMES_HOME is not set. A default home gets `-p default`: without it, `hermes` takes the
    profile that `hermes profile use` made the active one. `hermes` trusts the home of a profile.
    """
    path = Path(str(home))
    if ".." in path.parts:
        path = path.resolve()
    profile = [] if path.parent.name == "profiles" else ["-p", "default"]
    return [program or hermes_bin(), *profile, *words]


def gh_bin():
    return os.environ.get("ISSUE_FLOW_GH_BIN") or "gh"


def git_bin():
    return os.environ.get("ISSUE_FLOW_GIT_BIN") or "git"


def ssh_bin():
    return os.environ.get("ISSUE_FLOW_SSH_BIN") or "ssh"


def run(argv, cwd=None, env=None, check=True, errors="replace"):
    """Run an argument list; return the CompletedProcess. With check, a nonzero exit raises."""
    try:
        # A file name can hold bytes that are not UTF-8.
        result = subprocess.run(argv, cwd=str(cwd) if cwd else None, env=env, capture_output=True,
                                text=True, errors=errors, stdin=subprocess.DEVNULL)
    except OSError as error:
        raise ProjectsError(scrub(f"cannot run {argv[0]}: {error}"))
    if check and result.returncode != 0:
        detail = (result.stderr.strip() or result.stdout.strip()).splitlines()
        # The message names the command, not the profile of `hermes_argv`.
        named = [argv[0], *argv[3:]] if list(argv[1:3]) == ["-p", "default"] else argv
        raise ProjectsError(scrub(f"{' '.join(named[:3])} failed: {detail[-1] if detail else 'no output'}"))
    return result


def have_executable(name):
    return (os.path.isfile(name) and os.access(name, os.X_OK)) if os.sep in name \
        else shutil.which(name) is not None


# ---- homes, registry ------------------------------------------------------------------------

def hermes_home(option):
    return Path(option or os.environ.get("HERMES_HOME") or Path.home() / ".hermes").expanduser()


def registry_path(home):
    return home / "issue-flow" / "projects.json"


def settings_path(home):
    return home / "issue-flow" / "settings.json"


def read_json_object(path, what):
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except OSError as error:
        raise ProjectsError(f"cannot read {what} {path}: {error}")
    except ValueError as error:
        raise ProjectsError(f"{what} {path} is not valid JSON: {error}")
    if not isinstance(data, dict):
        raise ProjectsError(f"{what} {path} is not a JSON object")
    return data


def write_json_atomic(path, data):
    """Temporary file in the same directory, fsync, rename. Keeps the file mode when it exists."""
    path.parent.mkdir(parents=True, exist_ok=True)
    handle, tmp = tempfile.mkstemp(prefix=path.name + ".", suffix=".tmp", dir=str(path.parent))
    try:
        with os.fdopen(handle, "w", encoding="utf-8") as out:
            json.dump(data, out, indent=2, ensure_ascii=False)
            out.write("\n")
            out.flush()
            os.fsync(out.fileno())
        try:
            os.chmod(tmp, path.stat().st_mode & 0o777)
        except FileNotFoundError:
            os.chmod(tmp, 0o644)
        os.replace(tmp, path)
    except BaseException:
        try:
            os.unlink(tmp)
        except OSError:
            pass
        raise


def load_registry(home):
    path = registry_path(home)
    if not path.exists():
        return {"version": 1, "projects": [], "clients": []}
    data = read_json_object(path, "registry")
    if data.get("version") != 1:
        raise ProjectsError(f"registry {path} has version {data.get('version')!r}; this script reads version 1")
    if not isinstance(data.get("projects"), list) or not all(isinstance(p, dict) for p in data["projects"]):
        raise ProjectsError(f"registry {path}: 'projects' must be a list of objects")
    if "clients" not in data:
        data["clients"] = []        # a registry of the first version: the clients are read from the projects
    if not isinstance(data["clients"], list) or not all(isinstance(c, dict) for c in data["clients"]):
        raise ProjectsError(f"registry {path}: 'clients' must be a list of objects")
    for entry in data["projects"]:
        if entry.get("client"):
            ensure_client(data, entry["client"])
    return data


def new_client(slug, name=None):
    return {"slug": slug, "name": name or slug, "githubOwner": None, "discordCategory": None, "dataDir": None}


def ensure_client(data, slug):
    """The client entry of `slug`; one with name = slug is added to `data` (in memory) when missing."""
    for client in data["clients"]:
        if client.get("slug") == slug:
            return client
    client = new_client(slug)
    data["clients"].append(client)
    return client


def find_client(data, slug):
    for client in data["clients"]:
        if client.get("slug") == slug:
            return client
    raise ProjectsError(f"no client with slug {slug!r}")


@contextmanager
def directory_lock(directory):
    """An advisory lock on a directory. It makes no file."""
    fd = os.open(str(directory), os.O_RDONLY)
    try:
        fcntl.flock(fd, fcntl.LOCK_EX)
        yield
    finally:
        os.close(fd)


@contextmanager
def registry_lock(home):
    """Serialise read-modify-write of the registry: an advisory lock on its directory."""
    directory = registry_path(home).parent
    directory.mkdir(parents=True, exist_ok=True)
    with directory_lock(directory):
        yield


def find(data, slug):
    for entry in data["projects"]:
        if entry.get("slug") == slug:
            return entry
    raise ProjectsError(f"no project with slug {slug!r}")


# ---- the owner of a project (contract 12.20) -------------------------------------------------

def owner_of(entry):
    """The machine that owns the project: `local`, or the id of another saved machine."""
    return entry.get("owner") or "local"


def need_owner(entry):
    """Refuse a write to a project that another machine owns."""
    if owner_of(entry) != "local":
        raise ProjectsError(f"project {entry.get('slug')!r} is owned by machine {owner_of(entry)!r}; "
                            "change it on that machine")


def check_machine(value):
    if not MACHINE_ID.fullmatch(value):
        raise ProjectsError(f"machine id {value!r} is not valid: use [A-Za-z0-9][A-Za-z0-9._-]{{0,63}}")
    return value


def load_machines(home):
    """The saved SSH machines: [{id, label, host, user, port, key, hermes}].

    The Hermes desktop app owns <home>/gateway-connections.json. A missing or unreadable file gives [].
    An entry with a host or user that `ssh` could read as an option is left out.
    """
    try:
        data = json.loads((home / "gateway-connections.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return []
    connections = data.get("connections") if isinstance(data, dict) else None
    out = []
    for c in connections if isinstance(connections, list) else []:
        if not isinstance(c, dict) or c.get("kind") != "ssh":
            continue
        host, user = str(c.get("host") or ""), str(c.get("user") or "")
        if not MACHINE_HOST.fullmatch(host) or (user and not MACHINE_USER.fullmatch(user)):
            continue
        port = c.get("port")
        out.append({"id": str(c.get("id") or host), "label": str(c.get("label") or c.get("id") or host),
                    "host": host, "user": user, "port": port if isinstance(port, int) else None,
                    "key": str(c.get("keyPath") or ""), "hermes": str(c.get("remoteHermesPath") or "")})
    return out


def now():
    return datetime.datetime.now(datetime.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


# ---- a project on another machine (contract 12.21) -------------------------------------------

class RemoteError(ProjectsError):
    """Another machine gave no usable answer. The text is one line without a key path or a credential."""


def remote_reason(text, key, limit=300):
    """One printable line from the output of `ssh`, `hermes` or `gh`, or `""` when there is none.

    It removes the path of the saved key and anything that looks like a credential, and cuts at `limit`.
    """
    # OpenSSH names the key file in these warnings. A later line states why the call failed.
    lines = [line.strip() for line in text.splitlines()
             if line.strip() and not line.strip().startswith(("Load key ", "Warning: Identity file ",
                                                              "no such identity"))]
    if not lines:
        return ""
    line = lines[-1]
    if key:
        for form in sorted({key, os.path.expanduser(key)}, key=len, reverse=True):
            line = line.replace(form, "<key>")
    line = TOKENS.sub("***", SECRET_VALUES.sub(r"\1***", scrub(line)))
    return ODD_CHARS.sub(" ", line)[:limit]


def remote_json(machine, script, request, timeout=None):
    """Return the JSON object that the Python `script` prints last on a saved machine.

    `machine` is one entry of `load_machines`. The script goes in through stdin. It reads `request` from
    `sys.argv[1]`, with the added key `hermes` (the saved path of `hermes` there, or `""`).
    Raises RemoteError as `ssh_json` does.
    """
    # ssh gives the last argument to a shell on the other machine, so the request is quoted.
    command = "python3 - " + shlex.quote(json.dumps(dict(request, hermes=machine["hermes"])))
    return ssh_json(machine, command, script, timeout)


def ssh_address(machine):
    return (machine["user"] + "@" if machine["user"] else "") + machine["host"]


def ssh_reason(machine, reason):
    """The error of `ssh` with what the operator must do, for an unknown host key and a refused key."""
    if "Host key verification failed" in reason:
        port = f"-p {machine['port']} " if (machine["port"] or 22) != 22 else ""
        return (f"the host key of {machine['host']} is not known here; run \"ssh {port}{ssh_address(machine)}\" "
                "once as this user and check the key")
    if "Permission denied" in reason:
        return f"{machine['host']} refused the key; the key must work without a prompt for this user"
    return reason


def ssh_json(machine, command, script="", timeout=None, limit=300):
    """Return the JSON object that the shell command `command` prints last on a saved machine.

    `script` goes in through stdin. The caller quotes the values in `command`.
    Raises RemoteError when `ssh` cannot start, ends with an error, gives no answer in `timeout`
    seconds (default SSH_SECONDS) or prints no JSON object. Its text has at most `limit` characters.
    """
    seconds = timeout or SSH_SECONDS
    argv = [ssh_bin(), "-o", "BatchMode=yes", "-o", "ConnectTimeout=8", "-o", "ServerAliveInterval=10"]
    if machine["key"]:
        argv += ["-i", os.path.expanduser(machine["key"]), "-o", "IdentitiesOnly=yes"]
    if machine["port"]:
        argv += ["-p", str(machine["port"])]
    argv += [ssh_address(machine), command]
    try:
        result = subprocess.run(argv, input=script, capture_output=True, text=True, errors="replace",
                                timeout=seconds)
    except subprocess.TimeoutExpired:
        raise RemoteError(f"no answer within {seconds} seconds")
    except OSError as error:
        raise RemoteError(remote_reason(f"ssh could not start: {error}", machine["key"]))
    if result.returncode != 0:
        reason = remote_reason(result.stderr or result.stdout, machine["key"], limit)
        if result.returncode == 255:            # the exit of `ssh` itself; another one is that of the command there
            reason = ssh_reason(machine, reason)
        raise RemoteError(reason or f"ssh exit {result.returncode}")
    # A login shell there can print a banner before the answer.
    for line in reversed(result.stdout.splitlines()):
        if line.startswith("{"):
            try:
                return json.loads(line)
            except ValueError:
                break
    raise RemoteError(NO_ANSWER)


# ---- the board file (contract 12.98) ---------------------------------------------------------

# `REMOTE_BOARD` holds the source of functions of this part. So each of them uses only its imports, `hermes_argv`
# and the other functions of this part.

def hermes_root(home):
    """The root of this HERMES_HOME, as `hermes` finds it. It holds the boards, the profiles and `active_profile`.

    `home` is empty when HERMES_HOME is not set.
    """
    native = Path.home() / (".hermes" + os.environ.get("HERMES_DATA_DIR_SUFFIX", ""))
    if not str(home).strip():
        return native
    path = Path(os.path.expandvars(str(home).strip())).expanduser()
    try:
        path.resolve().relative_to(native.resolve())
        return native
    except ValueError:
        if ".." in path.parts:
            path = path.resolve()
        return path.parent.parent if path.parent.name == "profiles" else path


def kanban_root(home):
    """The directory that holds the boards, as `hermes kanban` finds it for this HERMES_HOME."""
    override = os.environ.get("HERMES_KANBAN_HOME", "").strip()
    return Path(override).expanduser() if override else hermes_root(home)


def env_names_boards(home):
    """True when a `.env` file that `hermes` loads for this HERMES_HOME can name other boards.

    A failed read raises OSError.
    """
    path = Path(os.path.expandvars(str(home).strip())).expanduser() if str(home).strip() else hermes_root("")
    # Not the `.env` of the profile that `active_profile` names: our calls have `-p default` for such a home (12.183).
    files = [path / name for name in (".env", ".op.env")]
    files.append(Path(os.environ.get("HERMES_MANAGED_DIR", "").strip() or "/etc/hermes") / ".env")
    # A search, not a parser: `hermes` takes quoted keys and UTF-16 files, too. The NUL bytes of
    # UTF-16 go first. A wrong hit only costs the time of the command.
    return any(file.exists() and re.search(rb"HERMES_KANBAN_(HOME|DB|TASK)", file.read_bytes().replace(b"\0", b""))
               for file in files)


def card_epoch(value):
    """Seconds since 1970 from a time cell, as `hermes kanban` reads it; None when the cell holds no time."""
    if value is None:
        return None
    if isinstance(value, (int, float)):
        return int(value)
    text = str(value).strip()
    try:
        return int(text)
    except ValueError:
        pass
    try:
        return int(datetime.datetime.fromisoformat(text).timestamp())
    except (ValueError, OSError):
        return None


def board_file_rows(home, board):
    """The cards of a board from its file, or None when `hermes kanban list` must answer.

    Each row has six of the keys of `list --json`, and the rows have the order of the command. The read
    writes nothing. The command makes a card ready when its parents are done. This read does not.
    """
    # With one of these, Hermes chooses the board another way.
    if os.environ.get("HERMES_KANBAN_DB", "").strip() or os.environ.get("HERMES_KANBAN_TASK", "").strip():
        return None
    slug = str(board).strip().lower()
    if not re.fullmatch(r"[a-z0-9][a-z0-9_-]{0,63}", slug):
        return None
    try:
        if env_names_boards(home):
            return None
        root = kanban_root(home)
        if slug == "default":
            path = root / "kanban.db"
        else:
            folder = root / "kanban" / "boards" / slug
            # Hermes refuses a board without this file and an archived board.
            meta = json.loads((folder / "board.json").read_text(encoding="utf-8-sig"))
            if not isinstance(meta, dict) or meta.get("archived"):
                return None
            path = folder / "kanban.db"
        # Not `immutable=1` and not a copy: a new card can be only in the write-ahead log.
        db = sqlite3.connect(path.resolve().as_uri() + "?mode=ro", uri=True, timeout=1)
        try:
            db.text_factory = lambda raw: raw.decode("utf-8", "replace")
            found = db.execute("SELECT id, title, assignee, status, created_at, started_at FROM tasks "
                               "WHERE status != 'archived' ORDER BY priority DESC, created_at ASC").fetchall()
        finally:
            db.close()
        rows = []
        for cells in found:
            number, title, assignee, status, created, started = (
                cell.decode("utf-8", "replace") if isinstance(cell, bytes) else cell for cell in cells)
            rows.append({"id": number, "title": title, "assignee": assignee, "status": status,
                         "created_at": card_epoch(created), "started_at": card_epoch(started)})
        return rows
    except (OSError, ValueError, OverflowError, RuntimeError, sqlite3.Error):
        return None


# Runs on the other machine. It only reads. It reads the board file there, and it runs the command when the
# file cannot answer.
REMOTE_BOARD = "\n\n".join([
    "import datetime, json, os, re, shutil, sqlite3, subprocess, sys\nfrom pathlib import Path",
    *(inspect.getsource(part) for part in (hermes_argv, hermes_root, kanban_root, env_names_boards, card_epoch,
                                           board_file_rows)),
    r'''
request = json.loads(sys.argv[1])
hermes = request["hermes"] or shutil.which("hermes") or "~/.local/bin/hermes"
if hermes.startswith("~/"):
    hermes = os.path.expanduser(hermes)
try:
    cards = board_file_rows(os.environ.get("HERMES_HOME", ""), request["board"])
    if cards is None:
        done = subprocess.run(hermes_argv(os.environ.get("HERMES_HOME", ""), "kanban", "--board", request["board"],
                                          "list", "--json", program=hermes),
                              capture_output=True, text=True, timeout=20)
        if done.returncode != 0:
            lines = (done.stderr or done.stdout).strip().splitlines()
            raise RuntimeError(lines[-1] if lines else "hermes exit %d" % done.returncode)
        keep = ("id", "title", "assignee", "status", "created_at", "started_at")
        cards = [{key: row.get(key) for key in keep} for row in json.loads(done.stdout)]
    answer = {"ok": True, "cards": cards}
    # The hold is a field of the registry there (contract 12.189). Without a readable entry, the key is left out.
    try:
        home = Path(os.environ.get("HERMES_HOME") or "~/.hermes").expanduser()
        entries = json.loads((home / "issue-flow" / "projects.json").read_text(encoding="utf-8"))["projects"]
        answer["hold"] = next(e for e in entries if e.get("board") == request["board"]).get("hold")
    except Exception:
        pass
    print(json.dumps(answer))
except Exception as error:
    print(json.dumps({"ok": False, "error": str(error)}))
'''])


def remote_cards(machine, board):
    """(counts by status, the shown cards, what the owner says on the hold) of a board on another machine.

    The last one is `{"hold": <object or None>}`, or `{}` when the registry there could not be read. Raises
    RemoteError.
    """
    if not board:
        raise RemoteError("the project has no board")
    answer = remote_json(machine, REMOTE_BOARD, {"board": board})
    if answer.get("ok") is not True:
        raise RemoteError(remote_reason(str(answer.get("error") or ""), machine["key"]) or NO_ANSWER)
    rows = answer.get("cards")
    if not isinstance(rows, list) or not all(isinstance(row, dict) for row in rows):
        raise RemoteError(NO_ANSWER)
    return (*board_view(rows), {"hold": answer["hold"]} if "hold" in answer else {})


def board_view(rows):
    """(counts by status, the shown cards) from the objects of `hermes kanban list --json` or of `board_file_rows`."""
    counts, cards = {}, []
    for row in rows:
        status, title = str(row.get("status")), row.get("title")
        counts[status] = counts.get(status, 0) + 1
        if status not in SHOWN_STATUSES:
            continue
        parked = next((p for p in PARKED if status == "blocked" and str(title).startswith(p + ":")), None)
        cards.append({"id": row.get("id"), "title": title, "assignee": row.get("assignee"), "status": status,
                      "createdAt": row.get("created_at"), "startedAt": row.get("started_at"), "parked": parked})
    cards.sort(key=lambda c: (SHOWN_STATUSES.index(c["status"]),
                              c["createdAt"] if isinstance(c["createdAt"], (int, float)) else 0))
    return counts, cards


def run_gh(args, text=None):
    """The output of one `gh` call. `text` goes in through stdin. Raises RemoteError with one clean line."""
    feed = {"stdin": subprocess.DEVNULL} if text is None else {"input": text}
    try:
        result = subprocess.run([gh_bin(), *args], capture_output=True, encoding="utf-8", errors="replace",
                                timeout=GH_SECONDS, **feed)
    except subprocess.TimeoutExpired:
        raise RemoteError(f"gh did not answer within {GH_SECONDS} seconds")
    except OSError as error:
        raise RemoteError("gh failed: " + remote_reason(str(error), ""))
    if result.returncode != 0:
        reason = remote_reason(result.stderr or result.stdout, "") or f"gh exit {result.returncode}"
        raise RemoteError(f"gh failed: {reason}")
    return result.stdout


def forge_digest(forge):
    """(digest, None) or (None, the reason): the newest PM digest of the repository, read from the forge.

    (None, None) means that the repository has none.
    """
    kind = forge.get("type") if isinstance(forge, dict) else None
    if kind != "github":
        return None, f"no digest: the forge is {'gitea' if kind == 'gitea' else 'not known'}"
    try:
        # gh sorts by creation, so the limit could drop the issue that was updated last.
        text = run_gh(["issue", "list", "--repo", f"{forge.get('owner')}/{forge.get('repo')}", "--state", "open",
                       "--label", "flow:status", "--search", "sort:updated-desc", "--limit", "100",
                       "--json", "body,updatedAt,url"])
    except RemoteError as error:
        return None, f"no digest: {error}"
    try:
        issues = json.loads(text)
        if not isinstance(issues, list):
            raise ValueError
        newest = max(issues, key=lambda issue: issue["updatedAt"], default=None)
        found = DIGEST.search(newest.get("body") or "") if newest else None
        if not found:
            return None, None
        return {"text": found.group(1).strip()[:DIGEST_MAX], "url": newest["url"],
                "updatedAt": newest["updatedAt"]}, None
    except (ValueError, KeyError, TypeError, AttributeError):
        return None, "no digest: gh printed no list of issues"


def transfer_machines(home):
    """The saved SSH machines that a transfer accepts by their id.

    `local` names this machine everywhere. The registry cannot store an owner whose id `check_machine` refuses.
    """
    return [m for m in load_machines(home) if m["id"] != "local" and MACHINE_ID.fullmatch(m["id"])]


def cmd_machines(home, args):
    return {"machines": [{"id": m["id"], "label": m["label"], "host": m["host"]} for m in transfer_machines(home)]}


def owner_machine(home, entry):
    """The saved SSH machine that owns the project. Refuses a project of this machine."""
    owner = owner_of(entry)
    if owner == "local":
        raise ProjectsError(f"project {entry.get('slug')!r} is owned by this machine; use show")
    machine = next((m for m in load_machines(home) if m["id"] == owner), None)
    if machine is None:
        raise ProjectsError(f"no saved SSH machine {owner!r} on this host")
    return machine


def cmd_remote_status(home, args):
    entry = find(load_registry(home), args.slug)
    machine = owner_machine(home, entry)
    owner = owner_of(entry)
    out = {"slug": entry.get("slug"), "owner": owner, "ok": True, "error": None, "fetchedAt": now(),
           "counts": None, "cards": []}
    # The owner says whether the project is on hold. Without its answer, the entry here is what is known.
    there = {"hold": entry.get("hold")}
    try:
        out["counts"], out["cards"], said = remote_cards(machine, entry.get("board"))
        there.update(said)
    except RemoteError as error:
        out.update(ok=False, error=str(error))
    if there["hold"]:
        out["hold"] = there["hold"]
    out["digest"], out["digestError"] = (None, None) if args.no_digest else forge_digest(entry.get("forge"))
    return out


def cmd_digest(home, args):
    """The PM digest alone, for every owner: it comes from the forge, so no other machine is asked (contract 12.99)."""
    entry = find(load_registry(home), args.slug)
    digest, error = forge_digest(entry.get("forge"))
    if error:
        raise ProjectsError(error)
    return {"slug": entry.get("slug"), "digest": digest}


# ---- parked cards (contract 12.22) -----------------------------------------------------------

# Runs on the machine that owns the project. With `comment` null it only reads. All checks and writes are in
# this one run, so the card cannot change between two SSH calls.
REMOTE_PARKED = "\n\n".join(["import json, os, shutil, subprocess, sys\nfrom pathlib import Path",
                             inspect.getsource(hermes_argv), r'''
request = json.loads(sys.argv[1])
hermes = request["hermes"] or shutil.which("hermes") or "~/.local/bin/hermes"
if hermes.startswith("~/"):
    hermes = os.path.expanduser(hermes)


class Failed(Exception):
    pass


def kanban(*args):
    done = subprocess.run(hermes_argv(os.environ.get("HERMES_HOME", ""), "kanban", "--board", request["board"], *args,
                                      program=hermes),
                          capture_output=True, text=True, errors="replace", timeout=20)
    if done.returncode != 0:
        lines = (done.stderr or done.stdout).strip().splitlines()
        raise Failed(lines[-1] if lines else "hermes exit %d" % done.returncode)
    return done.stdout


def parked():
    shown = json.loads(kanban("show", request["card"], "--json"))
    task, comments = shown["task"], shown["comments"]
    title, status = str(task["title"]), task["status"]
    kind = next((p for p in request["prefixes"] if title.startswith(p + ":")), None)
    if kind is None:
        return {"refused": "parked"}
    comment = request["comment"]
    if comment is None:
        return {"card": {"kind": kind, "title": title[len(kind) + 1:].strip(), "status": status,
                         "body": task.get("body") or "",
                         "comments": [{"author": c["author"], "body": c["body"], "createdAt": c["created_at"]}
                                      for c in comments]}}
    held = any(c["body"] == comment for c in comments)
    if status == "done" and held:
        return {"answered": True}
    if status != "blocked":
        return {"refused": "status", "status": status}
    if not held:
        kanban("comment", request["card"], comment)
    kanban("complete", request["card"], "--result", request["result"])
    return {"answered": True}


try:
    print(json.dumps(parked()))
except Failed as error:
    print(json.dumps({"error": str(error)}))
except Exception as error:
    print(json.dumps({"broken": str(error)}))
'''])


def check_card_id(value):
    if not CARD_ID.fullmatch(value):
        raise ProjectsError(f"card id {value!r} is not valid")
    return value


def local_json(home, script, request):
    """Return the JSON object that a script for `remote_json` prints when it runs on this machine, without SSH."""
    request = dict(request, hermes=os.environ.get("ISSUE_FLOW_HERMES_BIN") or "")
    try:
        # -I keeps the current directory off the module path: a file there could replace a module of the script.
        result = subprocess.run([sys.executable or "python3", "-I", "-", json.dumps(request)], input=script,
                                capture_output=True, text=True, errors="replace", env=kanban_env(home),
                                timeout=SSH_SECONDS)
        return json.loads(result.stdout)
    except subprocess.TimeoutExpired:
        raise RemoteError(f"no answer within {SSH_SECONDS} seconds")
    except OSError as error:
        raise RemoteError(remote_reason(str(error), ""))
    except ValueError:
        raise RemoteError(NO_ANSWER)


def owner_parked(home, slug, card, comment=None):
    """Return (the registry entry, the answer of REMOTE_PARKED from the owner). `comment` None reads the card.

    Raises ProjectsError for every refusal, with the last line of `hermes` for a failed `hermes` call.
    """
    entry = find(load_registry(home), slug)
    owner = owner_of(entry)
    machine = None if owner == "local" else owner_machine(home, entry)
    key = machine["key"] if machine else ""
    if not entry.get("board"):
        raise ProjectsError("the project has no board")
    silent = f"machine {owner!r} did not answer: "
    request = {"board": entry["board"], "card": card, "prefixes": PARKED, "comment": comment,
               "result": ANSWER_RESULT}
    try:
        answer = (remote_json(machine, REMOTE_PARKED, request) if machine
                  else local_json(home, REMOTE_PARKED, request))
    except RemoteError as error:
        raise ProjectsError(silent + str(error))
    if "error" in answer:
        raise ProjectsError(remote_reason(str(answer["error"]), key) or NO_ANSWER)
    if "broken" in answer:
        raise ProjectsError(silent + (remote_reason(str(answer["broken"]), key) or NO_ANSWER))
    if answer.get("refused") == "parked":
        raise ProjectsError(f"card {card} is not a parked card")
    if answer.get("refused") == "status":
        status = remote_reason(str(answer.get("status") or ""), key)
        if not status:
            raise ProjectsError(silent + NO_ANSWER)
        raise ProjectsError(f"card {card} is {status}; it waits for no answer")
    if not (answer.get("answered") is True if comment is not None else isinstance(answer.get("card"), dict)):
        raise ProjectsError(silent + NO_ANSWER)
    return entry, answer


def read_text(path, what, limit):
    """Return the text of the file, without white space at its end. Raises ProjectsError, which names `what`."""
    try:
        # Text mode would also turn a lone CR into a newline. Only a CRLF line end becomes one.
        text = Path(path).read_bytes().decode("utf-8-sig").replace("\r\n", "\n")
    except UnicodeDecodeError:
        raise ProjectsError(f"cannot read the {what} file: it is not UTF-8 text")
    except OSError as error:
        raise ProjectsError(f"cannot read the {what} file: {error.strerror}")
    # Hermes stores a comment without white space at its end. A second run compares the stored text.
    # Drop it before the checks: a form feed at the end is white space, not a bad character.
    text = text.rstrip()
    if not text:
        raise ProjectsError(f"the {what} is empty")
    if ANSWER_CONTROL.search(text):
        raise ProjectsError(f"the {what} has a control character; only newline and tab are allowed")
    if len(text) > limit:
        raise ProjectsError(f"the {what} has {len(text)} characters; the limit is {limit}")
    return text


def cmd_parked_show(home, args):
    card = check_card_id(args.card)
    entry, answer = owner_parked(home, args.slug, card)
    # The keys of this machine are last, so the other machine cannot replace them.
    return {**answer["card"], "slug": entry.get("slug"), "owner": owner_of(entry), "card": card}


def cmd_parked_answer(home, args):
    card = check_card_id(args.card)
    comment = ANSWER_HEADER + read_text(args.text_file, "answer", ANSWER_MAX)
    entry, _ = owner_parked(home, args.slug, card, comment)
    return {"slug": entry.get("slug"), "card": card, "answered": True}


# ---- a request to the PM of a project (contract 12.42) ---------------------------------------

def check_title(value):
    title = value.strip()
    if not title:
        raise ProjectsError("the title is empty")
    if ODD_CHARS.search(title) or "\n" in title:
        raise ProjectsError("the title has a control character")
    if len(title) > TITLE_MAX:
        raise ProjectsError(f"the title has {len(title)} characters; the limit is {TITLE_MAX}")
    return title


def gh_objects(args, what):
    """The list of objects that a `gh ... --json` call prints."""
    try:
        rows = json.loads(run_gh(args))
    except ValueError:
        rows = None
    if not isinstance(rows, list) or not all(isinstance(row, dict) for row in rows):
        raise ProjectsError(f"gh printed no list of {what}")
    return rows


def cmd_request(home, args):
    sender = check_name(args.sender, "sender")
    title = check_title(args.title)
    text = read_text(args.text_file, "text", REQUEST_MAX)
    entry = find(load_registry(home), args.slug)
    forge = entry.get("forge") if isinstance(entry.get("forge"), dict) else {}
    if forge.get("type") != "github":
        kind = "gitea" if forge.get("type") == "gitea" else "not known"
        raise ProjectsError(f"cannot make the issue: the forge is {kind}")
    repo = ["--repo", f"{forge.get('owner')}/{forge.get('repo')}"]
    # No --search: the search index of GitHub lags, and a second call would make a second issue.
    issues = gh_objects(["issue", "list", *repo, "--state", "open", "--limit", str(OPEN_ISSUES_MAX),
                         "--json", "number,title,url"], "issues")
    for issue in issues:
        if str(issue.get("title")).strip().casefold() == title.casefold():
            return {"slug": entry.get("slug"), "issue": issue.get("number"), "url": issue.get("url"),
                    "created": False}
    label = f"from:{sender}"
    labels = gh_objects(["label", "list", *repo, "--limit", "1000", "--json", "name"], "labels")
    if not any(str(row.get("name")).casefold() == label for row in labels):
        run_gh(["label", "create", label, *repo, "--color", "C5DEF5",
                "--description", f"A request from {sender}"])
    printed = run_gh(["issue", "create", *repo, "--title", title, "--body-file", "-", "--label", label], text)
    made = re.search(r"https://\S+/issues/([0-9]+)\s*$", printed)
    if not made:
        raise ProjectsError("gh printed no address of the new issue; run the same command again to find it")
    return {"slug": entry.get("slug"), "issue": int(made.group(1)), "url": made.group(0).strip(), "created": True}


# ---- validation -----------------------------------------------------------------------------

def check_name(value, what):
    if not isinstance(value, str) or not NAME.match(value):
        raise ProjectsError(f"{what} {value!r} is not valid: use [a-z0-9][a-z0-9-]{{0,40}}")
    return value


def check_channel(value):
    if not CHANNEL.match(value or ""):
        raise ProjectsError(f"discord channel {value!r} is not valid: a Discord channel id is 17 to 20 digits")
    return value


def check_notify(value):
    if (not value or len(value) > 200 or value.startswith("-")
            or re.search(r"[\s\x00-\x1f\x7f]", value)):
        raise ProjectsError(f"notify target {value!r} is not valid: no spaces or control characters, "
                            "not starting with '-', at most 200 characters (for example discord:<channel id>)")
    return value


def check_board(value):
    if not BOARD_NAME.match(value or "") or value == "default":
        raise ProjectsError(f"board {value!r} is not valid: lowercase letters, digits, - and _, "
                            "at most 64 characters, not 'default'")
    return value


def check_path_text(path):
    if ODD_CHARS.search(str(path)) or "\n" in str(path):
        raise ProjectsError("a path with control characters (a newline, for example) is not supported")
    return path


def absolute(text):
    return Path(os.path.abspath(os.path.expanduser(text)))


# ---- settings -------------------------------------------------------------------------------

def _text(limit, what):
    def check(value):
        if (not isinstance(value, str) or not value.strip() or len(value) > limit or ODD_CHARS.search(value)
                or "\n" in value):
            raise ProjectsError(f"{what} {value!r} is not valid: a line of text, at most {limit} characters")
        return value
    return check


def _pattern(regex, what, hint):
    def check(value):
        if not isinstance(value, str) or not regex.match(value):
            raise ProjectsError(f"{what} {value!r} is not valid: {hint}")
        return value
    return check


def _choice(options, what):
    def check(value):
        if value not in options:
            raise ProjectsError(f"{what} {value!r} is not valid: use one of {', '.join(options)}")
        return value
    return check


def _bool(what):
    def check(value):
        if isinstance(value, bool):
            return value
        if isinstance(value, str) and value.strip().lower() in ("true", "false"):
            return value.strip().lower() == "true"
        raise ProjectsError(f"{what} {value!r} is not valid: use true or false")
    return check


# key -> (default, validator). `github.*` and `discord.*` are nested objects in the file.
SETTINGS = {
    "dataDir": ("~/src", _text(500, "dataDir")),
    "pmProfile": ("if-pm", _pattern(PROFILE_NAME, "pmProfile", "lowercase letters, digits, - and _, at most 64 characters")),
    "boardPrefix": ("if-", _pattern(PREFIX, "boardPrefix", "lowercase letters, digits, - and _, at most 22 characters")),
    "github.owner": (None, _pattern(GITHUB_LOGIN, "github.owner", "a GitHub user or organisation name")),
    "github.visibility": ("private", _choice(VISIBILITIES, "github.visibility")),
    "discord.guildId": (None, _pattern(CHANNEL, "discord.guildId", "a Discord server id is 17 to 20 digits")),
    "discord.freeResponse": (True, _bool("discord.freeResponse")),
    "discord.showPlace": (True, _bool("discord.showPlace")),     # the machine and the folder in texts (12.166)
    "machineName": (None, _text(64, "machineName")),
    "ideas.notifyChannel": (None, _pattern(CHANNEL, "ideas.notifyChannel", "a Discord channel id is 17 to 20 digits")),
    "ideas.notifyUser": (None, _pattern(CHANNEL, "ideas.notifyUser", "a Discord user id is 17 to 20 digits")),
}


def _walk(data, key, create=False):
    """(container, last name) of a dotted settings key inside `data`; None when a level is missing."""
    *parents, last = key.split(".")
    for name in parents:
        nxt = data.get(name)
        if not isinstance(nxt, dict):
            if not create:
                return None, last
            nxt = data[name] = {}
        data = nxt
    return data, last


def load_settings(home):
    """(file, effective): the stored object (unknown keys kept) and the values with defaults."""
    path = settings_path(home)
    stored = read_json_object(path, "settings file") if path.exists() else {}
    effective = {}
    for key, (default, check) in SETTINGS.items():
        container, last = _walk(stored, key)
        value = container.get(last) if isinstance(container, dict) else None
        if value is None:
            value = default
        else:
            try:
                value = check(value)
            except ProjectsError as error:
                raise ProjectsError(f"{path}: {error}")
        _walk(effective, key, create=True)[0][key.split(".")[-1]] = value
    return stored, effective


def settings_view(stored, effective):
    return {"settings": effective, "file": stored}


def cmd_settings_get(home, args):
    return settings_view(*load_settings(home))


def cmd_settings_set(home, args):
    keys, values = args.key or [], args.value or []
    if not keys or len(keys) != len(values):
        raise ProjectsError("give each --key with a --value (use --value null to reset a key)")
    for key in keys:
        if key not in SETTINGS:
            raise ProjectsError(f"unknown setting {key!r}: use one of {', '.join(SETTINGS)}")
    with registry_lock(home):
        stored, _ = load_settings(home)
        for key, value in zip(keys, values):
            container, last = _walk(stored, key, create=True)
            if value == "null":
                container.pop(last, None)
                if not container and "." in key:
                    stored.pop(key.split(".")[0], None)
            else:
                container[last] = SETTINGS[key][1](value)
        write_json_atomic(settings_path(home), stored)
        return settings_view(*load_settings(home))


# ---- git and forge --------------------------------------------------------------------------

def remote_host(url):
    url = url.strip()
    match = re.match(r"^[a-z][a-z0-9+.-]*://(?:[^/]*@)?(\[[^\]]+\]|[^:/]+)", url, re.I)
    if match:
        return match.group(1).lower()
    match = re.match(r"^(?:[^@/]+@)?([^:/]+):", url)  # scp form: git@host:owner/repo.git
    return match.group(1).lower() if match else ""


def owner_repo(url):
    """(owner, repo) from the last two path segments of a remote URL (https, ssh, scp form, path)."""
    url = url.strip()
    if re.match(r"^[a-z][a-z0-9+.-]*://", url, re.I):
        path = urlsplit(url).path
    elif re.match(r"^(?:[^@/]+@)?[^:/]+:(?!//)", url):
        path = url.split(":", 1)[1]
    else:
        path = url
    parts = [p for p in path.split("/") if p]
    if parts and parts[-1].endswith(".git"):
        parts[-1] = parts[-1][:-4]
    if len(parts) < 2 or not parts[-1] or not parts[-2]:
        raise ProjectsError(scrub(f"cannot read owner and repository from the remote URL {url!r}"))
    return parts[-2], parts[-1]


def origin_url(path):
    result = run([git_bin(), "-C", str(path), "remote", "get-url", "origin"], check=False)
    url = result.stdout.strip()
    return url if result.returncode == 0 and url else None


def is_git_repo(path):
    return path.is_dir() and (path / ".git").exists()


def detect_forge(path, url):
    """`forge.type` in .issue-flow.json wins, else github.com is GitHub, else an error."""
    config = path / ".issue-flow.json"
    if config.is_file():
        try:
            data = json.loads(config.read_text(encoding="utf-8"))
        except (OSError, ValueError) as error:
            raise ProjectsError(f"cannot read {config}: {error}")
        kind = (data.get("forge") or {}).get("type") if isinstance(data, dict) else None
        if kind:
            if kind not in ("github", "gitea"):
                raise ProjectsError(f"forge.type in .issue-flow.json is {kind!r}; use github or gitea")
            return kind
    host = remote_host(url)
    if host == "github.com":
        return "github"
    raise ProjectsError(scrub(f"cannot tell the forge for host {host or url!r}; "
                              "set forge.type to github or gitea in .issue-flow.json of the repository"))


def forge_of(path):
    url = origin_url(path)
    if not url:
        raise ProjectsError(f"{path} is not a git repository with a remote 'origin'"
                            if is_git_repo(path) else f"{path} is not a git repository")
    owner, repo = owner_repo(url)
    return {"type": detect_forge(path, url), "owner": owner, "repo": repo}


def remote_key(url):
    """(host, path) of a remote URL in any of its forms (https, ssh://, scp form), without the user
    part, a trailing slash or `.git`; None for a local path. github.com names are compared without
    case, as GitHub does."""
    url = url.strip()
    host = remote_host(url)
    if not host or re.match(r"^file:", url, re.I):
        return None
    if re.match(r"^[a-z][a-z0-9+.-]*://", url, re.I):
        path = urlsplit(url).path
    else:
        path = url.split(":", 1)[1]
    path = path.strip("/")
    if path.endswith(".git"):
        path = path[:-4]
    return host, (path.lower() if host == "github.com" else path)


def plain_url(url):
    """The text of a remote URL without a slash or `.git` at the end."""
    url = url.strip().rstrip("/")
    return url[:-4] if url.endswith(".git") else url


def same_url(a, b):
    """True when two remote URLs name the same repository. `git@host:owner/repo.git`,
    `ssh://git@host/owner/repo` and `https://host/owner/repo` are the same repository."""
    if plain_url(a) == plain_url(b):
        return True
    key_a, key_b = remote_key(a), remote_key(b)
    return key_a is not None and key_a == key_b


def project_key(entry):
    """The identity of a project (contract 12.106), or None when its clone or its entry does not give it.

    It has 16 characters and names no repository. The registry does not hold the host, so the clone gives the
    address. The address is read as `same_url` reads it: equal addresses always give equal keys.
    """
    try:
        path = Path(entry["path"])
        kind, board = entry["forge"]["type"], entry["board"]
        origin = origin_url(path) if is_git_repo(path) else None
        if not (origin and kind and board):
            return None
        # A local path has no host. Its whole text counts, as in `same_url`.
        host, name = remote_key(origin) or ("", plain_url(origin))
        owner, _, repo = name.rpartition("/")
        text = "\n".join((kind, host, owner, repo, board)).lower()
        return hashlib.sha256(text.encode("utf-8")).hexdigest()[:16]
    except (ProjectsError, OSError, KeyError, TypeError, ValueError):
        return None


def is_key(value):
    """True for a text that `project_key` can give. The value can come from another machine or from a file."""
    return isinstance(value, str) and re.fullmatch(r"[0-9a-f]{16}", value) is not None


def clone_repository(url, dest):
    """Clone url into dest. Returns True when it cloned, False when dest already holds that clone."""
    if dest.exists():
        if not dest.is_dir():
            raise ProjectsError(f"clone destination {dest} exists and is not a directory")
        if any(dest.iterdir()):
            existing = origin_url(dest) if is_git_repo(dest) else None
            if existing and same_url(existing, url):
                return False
            if existing:
                raise ProjectsError(scrub(f"clone destination {dest} exists and is not empty: it is a clone of "
                                          f"{existing}, not of {url}"))
            raise ProjectsError(f"clone destination {dest} exists and is not empty")
    if url.startswith("-"):
        raise ProjectsError("clone URL must not start with '-'")
    dest.parent.mkdir(parents=True, exist_ok=True)
    if remote_host(url) == "github.com" and have_executable(gh_bin()):
        run([gh_bin(), "repo", "clone", url, str(dest)])
    else:
        run([git_bin(), "clone", "--", url, str(dest)])
    return True


# ---- Kanban boards --------------------------------------------------------------------------

def kanban_env(home):
    return dict(os.environ, HERMES_HOME=str(home))


def in_a_card():
    """True in a process of a Kanban card, and in one of a `delegate_task` child (contract 12.191).

    Hermes takes the first variable out of each process that a worker starts, and sets the second one there.
    """
    return any(os.environ.get(name, "").strip() for name in ("HERMES_KANBAN_TASK", "HERMES_DELEGATED_CHILD_CONTEXT"))


def list_boards(home):
    out = run(hermes_argv(home, "kanban", "boards", "list", "--all", "--json"), env=kanban_env(home)).stdout
    try:
        boards = json.loads(out)
        return {b["slug"]: b for b in boards}
    except (ValueError, KeyError, TypeError) as error:
        raise ProjectsError(f"unexpected output from 'hermes kanban boards list': {error}")


def other_workdir(meta, path):
    """The default workdir of a board that belongs to another folder than `path`, else None."""
    workdir = meta.get("default_workdir")
    return workdir if workdir and os.path.abspath(workdir) != str(path) else None


def ensure_board(home, board, path):
    """Create the board when missing; its default workdir is the clone. Returns True when created."""
    boards = list_boards(home)
    created = False
    meta = boards.get(board)
    if meta is None:
        run(hermes_argv(home, "kanban", "boards", "create", board), env=kanban_env(home))
        created = True
        meta = {}
    elif meta.get("archived"):
        raise ProjectsError(f"board {board!r} exists and is archived; choose another --board")
    if other_workdir(meta, path):
        raise ProjectsError(f"board {board!r} exists with default workdir {other_workdir(meta, path)}, not {path}; "
                            "choose another --board")
    if created or meta.get("default_workdir") != str(path):
        run(hermes_argv(home, "kanban", "boards", "set-default-workdir", board, str(path)), env=kanban_env(home))
    return created


# ---- the Hermes project of a registered project (contract 12.17) ----------------------------

def shown_project(home, settings, slug):
    """{"id", "primary", "board"} of the Hermes project `slug` in the PM profile, each a text or None, or None."""
    pm_home = pm_profile_home(home, settings)
    shown = run(hermes_argv(pm_home, "project", "show", slug), env=config_env(pm_home), check=False)
    if shown.returncode != 0:
        return None
    parts = {"id": r"(?m)^\S+\s+\[(p_[^\]\s]+)\]", "primary": r"(?m)^\s+primary:\s+(.+)$", "board": r"(?m)^\s+board:\s+(.+)$"}
    found = {key: re.search(pattern, shown.stdout) for key, pattern in parts.items()}
    return {key: match.group(1).strip() if match else None for key, match in found.items()}


def hermes_project_id(home, settings, slug, path):
    """The id of the Hermes project of a registered project, or None. One with another folder is another project."""
    found = shown_project(home, settings, slug)
    return found["id"] if found and found["primary"] and os.path.abspath(found["primary"]) == str(path) else None


def hermes_project(home, settings, slug, path, board):
    """Give the PM profile a Hermes project for the folder: the group its chats and cards show under in
    the app. (created, id or None, warning or None). Never raises: the registry entry is written already."""
    pm_home = pm_profile_home(home, settings)
    if not pm_home.is_dir():
        return False, None, None            # no profiles on this home: nothing to attach a project to
    env = config_env(pm_home)
    found = None
    try:
        found = shown_project(home, settings, slug)
        if found:
            if not found["primary"] or os.path.abspath(found["primary"]) != str(path):
                return False, None, (f"the Hermes project {slug} of profile {settings['pmProfile']} has another primary "
                                     f"folder ({found['primary'] or 'none'}); it was not changed")
            if found["board"] != board:
                run(hermes_argv(pm_home, "project", "bind-board", slug, board), env=env)
            return False, found["id"], None
        made = run(hermes_argv(pm_home, "project", "create", slug, str(path), "--slug", slug, "--board", board),
                   env=env, check=False)
        if made.returncode != 0:
            lines = (made.stderr or made.stdout or "").strip().splitlines()
            return False, None, f"no Hermes project was made: {lines[-1] if lines else 'hermes project create failed'}"
        return True, hermes_project_id(home, settings, slug, path), None
    except ProjectsError as error:
        return False, found and found["id"], f"no Hermes project was made: {error}"


# ---- the chats of a project's Discord channel (contract 12.83) -------------------------------

CHANNELS_PLUGIN = "issue-flow-channels"
FILE_CHAT = "issue-flow-file-chat"          # the command of that plugin


def no_hermes_project(settings, slug):
    return ProjectsError(f"the Hermes project of {slug} was not found in the profile {settings['pmProfile']}; "
                         "its chats are not filed")


def channel_chats(home, settings, channel):
    """[(id, project or None)] of each chat of the channel and of its threads, the oldest first. Read-only.

    An archived or hidden chat is among them. The project is an empty text when a person took the chat out of each one.
    """
    db = pm_profile_home(home, settings) / "state.db"
    if not db.is_file():
        return []
    try:
        con = sqlite3.connect("file:" + urllib.parse.quote(str(db)) + "?mode=ro", uri=True, timeout=PM_SESSION_WAIT)
        try:
            rows = con.execute("SELECT id, chat_id, origin_json, project_id FROM sessions WHERE source = 'discord' "
                               "ORDER BY started_at, id").fetchall()
        finally:
            con.close()
    except sqlite3.Error as error:
        if "no such table" in str(error):
            return []
        raise ProjectsError(f"state.db of the profile {settings['pmProfile']} cannot be read: {error}")

    def parent(origin):
        try:
            data = json.loads(origin or "{}")
        except ValueError:
            return None
        return data.get("parent_chat_id") if isinstance(data, dict) else None

    return [(chat, project) for chat, place, origin, project in rows
            if channel in (str(place or ""), str(parent(origin) or ""))]


def channels_plugin_enabled(home, settings):
    """Whether the plugin issue-flow-channels is enabled in the PM profile. The call only reads."""
    pm_home = pm_profile_home(home, settings)
    listed = run(hermes_argv(pm_home, "plugins", "list", "--json", "--user"), env=config_env(pm_home)).stdout
    try:
        return any(p["name"] == CHANNELS_PLUGIN and p["status"] == "enabled" for p in json.loads(listed))
    except (ValueError, KeyError, TypeError):
        return False                        # without any plugin, Hermes prints a sentence


def need_channels_plugin(home, settings):
    if not channels_plugin_enabled(home, settings):
        raise ProjectsError(f"the plugin {CHANNELS_PLUGIN} is not enabled in the profile {settings['pmProfile']}")


def need_filing(home, settings):
    """Refuse when the PM profile cannot file a chat now. Both calls only read, and neither starts a gateway."""
    pm_home = pm_profile_home(home, settings)
    need_channels_plugin(home, settings)
    # `run` gives it no input, so it names the gateway of the profile and ends.
    if run(hermes_argv(pm_home, "gateway", "tickets", "--serve"), env=config_env(pm_home), check=False).returncode != 0:
        raise ProjectsError("the gateway of this machine does not run; start it and run discord file-chats again")


def file_chat(home, settings, chat, project):
    """(the project that the chat has now, None), or (None, why it was not filed). The gateway writes it."""
    pm_home = pm_profile_home(home, settings)
    done = run(hermes_argv(pm_home, FILE_CHAT, chat, project), env=config_env(pm_home), check=False)
    try:
        answer = json.loads(done.stdout.strip().splitlines()[-1])
        if done.returncode == 0:
            return answer["project"], None
        return None, answer["failed"]
    except (ValueError, IndexError, KeyError, TypeError):
        return None, f"hermes ended with code {done.returncode}"


def file_chats(home, settings, entry):
    """File each chat of the channel that has no project. Returns the output of `discord file-chats`."""
    slug, project = entry["slug"], entry["hermesProject"]
    chats = channel_chats(home, settings, entry["discordChannel"])
    count = {"filed": 0, "already": 0, "elsewhere": 0, "failed": 0}
    first = None
    for chat, current in chats:
        if current is not None:
            count["already" if current == project else "elsewhere"] += 1
            continue
        current, reason = file_chat(home, settings, chat, project)
        count["failed" if reason else "filed" if current == project else "elsewhere"] += 1
        first = first or reason

    def were(number):
        return "1 chat was" if number == 1 else f"{number} chats were"

    if count["filed"] or first:
        message = f"{were(count['filed'])} filed under the project {slug}."
    else:
        message = f"Each chat of {slug} is filed already." if chats else f"{slug} has no chat in its Discord channel yet."
    out = {"slug": slug, "hermesProject": project, **count, "message": message}
    if first:
        failure = f"{were(count['failed'])} not filed: {first}."
        raise PartialFailure(failure, {**out, "message": f"{message} {failure}"})
    return out


def cmd_discord_file_chats(home, args):
    settings = load_settings(home)[1]
    entry = find(load_registry(home), args.slug)
    need_owner(entry)
    if not entry.get("discordChannel"):
        raise ProjectsError(f"{entry['slug']} has no Discord channel")
    need_pm_profile(home, settings)
    project = entry.get("hermesProject") or hermes_project_id(home, settings, entry["slug"], entry["path"])
    if not project:
        raise no_hermes_project(settings, entry["slug"])
    need_filing(home, settings)
    if not entry.get("hermesProject"):
        with registry_lock(home):
            data = load_registry(home)
            entry = find(data, args.slug)
            need_owner(entry)
            entry["hermesProject"] = project
            write_json_atomic(registry_path(home), data)
    return file_chats(home, settings, entry)


def add_warnings(out, warnings):
    """Put the warnings at the end of the ones of an output. Without any, the output gets no key."""
    if warnings:
        out["warnings"] = [*out.get("warnings", []), *warnings]
    return out


def file_bound_chats(home, settings, out):
    """File the chats of the project's own channel. What stops that is a warning in `out`."""
    entry = out["project"]
    try:
        if not entry.get("hermesProject"):
            raise no_hermes_project(settings, entry["slug"])
        need_filing(home, settings)
        file_chats(home, settings, entry)
    except ProjectsError as error:
        add_warnings(out, [str(error)])
    return out


def name_earlier_chats(home, settings, out):
    """Warn about the chats that were in a channel before the project got it. They can belong to another project, so
    nothing files them (contract 12.88). What stops the filing of new chats is a warning, too."""
    entry, warnings = out["project"], []
    slug = entry["slug"]
    try:
        if not entry.get("hermesProject"):
            raise no_hermes_project(settings, slug)
        need_channels_plugin(home, settings)
    except ProjectsError as error:
        warnings.append(str(error))
    try:
        count = sum(project is None for _, project in channel_chats(home, settings, entry["discordChannel"]))
        if count:
            were, they = ("1 chat was", "It is") if count == 1 else (f"{count} chats were", "They are")
            warnings.append(f"{were} in the channel of {slug} before. {they} not filed. When they belong to {slug}, "
                            f"run: projects.py discord file-chats --slug {slug}")
    except ProjectsError as error:
        warnings.append(str(error))
    return add_warnings(out, warnings)


def come_back(home, settings, out, own, comment=True):
    """Finish the way back of a project to this machine: its Hermes project, its chats and its channel (contract
    12.88), and then its cards (contract 12.177).

    `own` says that the project had this channel here before, so the chats are its own. Else they are only named.
    Without `comment`, the cards get no `Back:` comment: a transfer writes them after the source is silent
    (contract 12.185).
    Call it without a lock, after the entry is written. Each failure is a warning in `out`.
    """
    entry = out["project"]
    if not entry.get("hermesProject"):
        _, project, warning = hermes_project(home, settings, entry["slug"], entry["path"], entry["board"])
        add_warnings(out, [warning] if warning else [])
        if project:
            try:
                with registry_lock(home):
                    data = load_registry(home)
                    entry = find(data, entry["slug"])
                    entry["hermesProject"] = project
                    write_json_atomic(registry_path(home), data)
                out["project"] = entry
            except ProjectsError as error:
                add_warnings(out, [str(error)])
    if entry.get("discordChannel"):
        describe_bound(home, (file_bound_chats if own else name_earlier_chats)(home, settings, out))
    # The comments are last (contract 12.179): a board has many cards, and a caller can stop before the end.
    return say_back(home, out) if comment else out


def local_cards(home, board, env=None):
    """(counts by status, the shown cards) from `hermes kanban --board B list --json`; (None, None) when it
    cannot be read."""
    result = run(hermes_argv(home, "kanban", "--board", board, "list", "--json"), env=env or kanban_env(home),
                 check=False)
    if result.returncode != 0:
        return None, None
    try:
        rows = json.loads(result.stdout)
    except ValueError:
        return None, None
    if not isinstance(rows, list) or not all(isinstance(row, dict) and "status" in row for row in rows):
        return None, None
    return board_view(rows)


def shown_cards(home, board):
    """`local_cards` for a display: the file of the board first, the command when the file cannot answer.

    A check that decides whether something may happen does not call this.
    """
    rows = board_file_rows(home, board)
    return local_cards(home, board) if rows is None else board_view(rows)


def has_local_board(entry):
    """The board of a project owned elsewhere is on that machine. The board of the same name here is old."""
    return bool(entry.get("board")) and owner_of(entry) == "local"


def with_cards(home, entries, parked=False, include_open=False):
    """The entries with `cards`, the counts by status. With `parked` also `parkedCards`, the blocked cards
    with a prefix, as `remote-status` shows them."""
    entries = [dict(e) for e in entries]
    with concurrent.futures.ThreadPoolExecutor(max_workers=KANBAN_JOBS) as pool:
        results = list(pool.map(lambda e: shown_cards(home, e["board"]) if has_local_board(e) else (None, None),
                                entries))
    for entry, (counts, cards) in zip(entries, results):
        entry["cards"] = counts
        if include_open:
            entry["openCards"] = cards
        if parked:
            entry["parkedCards"] = None if cards is None else [c for c in cards if c["parked"]]
    return entries


# ---- the local file in the clone ------------------------------------------------------------

def write_local_file(path, board, notify, owner="local", slug=None, hold=None):
    """Set `board`, `notifyTarget`, `owner`, `hold` and `slug` in <path>/.issue-flow.hermes.local.json.

    A `notifyTarget` of None and the owner `local` remove their key. Without a hold, `hold` and `slug` leave the file:
    `cards.py` needs the slug only for the text of its refusal (contract 12.189).
    """
    target = path / LOCAL_FILE
    data = read_json_object(target, "local settings file") if target.exists() else {}
    wanted = dict(data)
    wanted["board"] = board
    if notify:
        wanted["notifyTarget"] = notify
    else:
        wanted.pop("notifyTarget", None)
    if owner != "local":
        wanted["owner"] = owner
    else:
        wanted.pop("owner", None)
    if hold:
        wanted["hold"], wanted["slug"] = hold, slug
    else:
        wanted.pop("hold", None)
        wanted.pop("slug", None)
    if wanted != data or not target.exists():
        write_json_atomic(target, wanted)


def ensure_excluded(path):
    check = run([git_bin(), "-C", str(path), "check-ignore", "-q", "--", LOCAL_FILE], check=False)
    if check.returncode == 0:
        return
    if check.returncode != 1:
        raise ProjectsError(f"git check-ignore failed in {path}: {check.stderr.strip() or check.returncode}")
    out = run([git_bin(), "-C", str(path), "rev-parse", "--git-path", "info/exclude"]).stdout.strip()
    exclude = Path(out) if os.path.isabs(out) else path / out
    exclude.parent.mkdir(parents=True, exist_ok=True)
    text = exclude.read_text(encoding="utf-8") if exclude.exists() else ""
    if LOCAL_FILE not in text.splitlines():
        with open(exclude, "a", encoding="utf-8") as handle:
            handle.write(("" if not text or text.endswith("\n") else "\n") + LOCAL_FILE + "\n")


# ---- Discord binding: config.yaml of the home (default profile) -----------------------------

def config_file(home):
    return home / "config.yaml"


def pm_profile_home(home, settings):
    return home / "profiles" / settings["pmProfile"]


def need_pm_profile(home, settings):
    if not pm_profile_home(home, settings).is_dir():
        raise ProjectsError(f"profile {settings['pmProfile']} not found at {pm_profile_home(home, settings)}; "
                            "install the profiles first")


def prompt_key(channel):
    return f"discord.channel_prompts.{channel}"


def config_env(home):
    return dict(os.environ, HERMES_HOME=str(home))


def prompt_text(entry):
    forge = entry.get("forge") or {}
    text = PROMPT.format(slug=entry["slug"], client=entry["client"], path=entry["path"],
                         board=entry["board"], type=forge.get("type"), owner=forge.get("owner"),
                         repo=forge.get("repo"))
    hold = entry.get("hold")
    return text + PROMPT_ON_HOLD.format(reason=hold["reason"], by=hold["by"]) if hold else text


def config_get_text(home, key):
    """The value `hermes config get KEY` prints (None: not set)."""
    result = run(hermes_argv(home, "config", "get", key), env=config_env(home), check=False)
    if result.returncode == 0:
        return result.stdout.rstrip("\n")
    if "not set" in (result.stdout + result.stderr):
        return None
    raise ProjectsError(scrub(f"hermes config get {key} failed: "
                              f"{(result.stderr or result.stdout).strip() or result.returncode}"))


def config_get_json(home, key):
    """(found, value) of `hermes config get --json KEY`."""
    result = run(hermes_argv(home, "config", "get", "--json", key), env=config_env(home), check=False)
    if result.returncode == 0:
        try:
            return True, json.loads(result.stdout)
        except ValueError:
            raise ProjectsError(f"hermes config get --json {key} printed output that is not JSON")
    if "not set" in (result.stdout + result.stderr):
        return False, None
    raise ProjectsError(scrub(f"hermes config get --json {key} failed: "
                              f"{(result.stderr or result.stdout).strip() or result.returncode}"))


def prompt_get(home, channel):
    """The channel's prompt as the real YAML reader sees it (`hermes config get`), or None."""
    return config_get_text(home, prompt_key(channel))


# `hermes config set discord.channel_prompts.<id> <text>` cannot store the prompt: the CLI takes a
# multi-line value for a YAML mapping when a line has the shape `word: text` (our second line starts
# with `Repository: `) and then refuses it; quoting the value stores the quotes. So the one mapping
# is edited as text, with the checks below, and the result is read back through the real CLI.

ODD_CHARS = re.compile("[\x00-\x09\x0b-\x1f\x7f-\x9f\u2028\u2029\ufeff]")


def indent_of(line):
    return len(line) - len(line.lstrip(" "))


def skippable(line):
    return not line.strip() or line.lstrip().startswith("#")


def value_after_colon(rest):
    rest = rest.strip()
    return "" if rest.startswith("#") else re.sub(r"\s+#.*$", "", rest).strip()


def edit_channel_prompt(text, channel, value):
    """Return config.yaml text with discord.channel_prompts.<channel> set to `value` (removed when
    None). Touches only that mapping; raises ProjectsError, changing nothing, for a shape it does
    not understand (tabs, CRLF, several documents, flow or anchored `discord`/`channel_prompts`,
    a list, an entry indented less than its siblings, a duplicated key)."""
    if "\r" in text:
        raise ProjectsError("config.yaml has CRLF line endings; edit discord.channel_prompts by hand")
    lines = text.split("\n")
    if lines and lines[-1] == "":
        lines.pop()
    for number, line in enumerate(lines):
        if re.match(r"^ *\t", line):
            raise ProjectsError(f"config.yaml line {number + 1} is indented with a tab; not edited")
        if (line.startswith("---") and number > 0) or line.startswith("..."):
            raise ProjectsError("config.yaml holds more than one YAML document; not edited")
    entry = None if value is None else f"'{channel}': " + json.dumps(value, ensure_ascii=False)

    def finish(result):
        return "\n".join(result) + "\n" if result else ""

    # discord:
    found = [i for i, l in enumerate(lines) if re.match(r"""^(["']?)discord\1\s*:""", l)]
    if len(found) > 1:
        raise ProjectsError("config.yaml has several top-level 'discord' keys; not edited")
    if not found:
        if value is None:
            return text
        return finish(lines + ["discord:", "  channel_prompts:", f"    {entry}"])
    d = found[0]
    if value_after_colon(lines[d].split(":", 1)[1]):
        raise ProjectsError("config.yaml: 'discord' is not a block mapping; not edited")
    end = next((i for i in range(d + 1, len(lines)) if not skippable(lines[i]) and indent_of(lines[i]) == 0),
               len(lines))
    block = [i for i in range(d + 1, end) if not skippable(lines[i])]
    if not block:
        if value is None:
            return text
        return finish(lines[:d + 1] + ["  channel_prompts:", f"    {entry}"] + lines[d + 1:])
    c = indent_of(lines[block[0]])
    if any(indent_of(lines[i]) < c for i in block):
        raise ProjectsError("config.yaml: the 'discord' block is not evenly indented; not edited")
    # channel_prompts:
    keys = [i for i in block if indent_of(lines[i]) == c and re.match(r"""^ *(["']?)channel_prompts\1\s*:""", lines[i])]
    if len(keys) > 1:
        raise ProjectsError("config.yaml has several discord.channel_prompts keys; not edited")
    if not keys:
        if value is None:
            return text
        at = block[-1] + 1
        return finish(lines[:at] + [" " * c + "channel_prompts:", " " * (c + 2) + entry] + lines[at:])
    p = keys[0]
    rest = value_after_colon(lines[p].split(":", 1)[1])
    if rest not in ("", "{}"):
        raise ProjectsError("config.yaml: discord.channel_prompts is not a block mapping; not edited")
    stop = next((i for i in range(p + 1, end) if not skippable(lines[i]) and indent_of(lines[i]) <= c), end)
    body = [i for i in range(p + 1, stop) if not skippable(lines[i])]
    if rest == "{}" and body:
        raise ProjectsError("config.yaml: discord.channel_prompts is '{}' and has a body; not edited")
    if not body:
        if value is None:
            return text
        head = lines[:p] + [" " * c + "channel_prompts:", " " * (c + 2) + entry]
        return finish(head + lines[p + 1:])
    k = indent_of(lines[body[0]])
    if k <= c or any(indent_of(lines[i]) < k for i in body):
        raise ProjectsError("config.yaml: discord.channel_prompts entries are not evenly indented; not edited")
    top = [i for i in body if indent_of(lines[i]) == k]
    if any(lines[i].lstrip().startswith("- ") or lines[i].strip() == "-" for i in top):
        raise ProjectsError("config.yaml: discord.channel_prompts is a list, not a mapping; not edited")
    mine = [i for i in top if re.match(rf"""^ {{{k}}}(?:'{channel}'|"{channel}"|{channel})\s*:(?:\s|$)""", lines[i])]
    if len(mine) > 1:
        raise ProjectsError(f"config.yaml has channel {channel} twice in discord.channel_prompts; not edited")
    if not mine:
        if value is None:
            return text
        at = body[-1] + 1
        return finish(lines[:at] + [" " * k + entry] + lines[at:])
    first = mine[0]
    after = next((i for i in top if i > first), None)
    last = max(i for i in body if after is None or i < after)
    span = (first, last + 1)
    if value is None:
        remaining = [i for i in body if not span[0] <= i < span[1]]
        out = lines[:span[0]] + lines[span[1]:]
        if not remaining:
            out[p] = " " * c + "channel_prompts: {}"
        return finish(out)
    return finish(lines[:span[0]] + [" " * k + entry] + lines[span[1]:])


def write_text_atomic(path, text):
    path.parent.mkdir(parents=True, exist_ok=True)
    handle, tmp = tempfile.mkstemp(prefix=path.name + ".", suffix=".tmp", dir=str(path.parent))
    try:
        with os.fdopen(handle, "w", encoding="utf-8") as out:
            out.write(text)
            out.flush()
            os.fsync(out.fileno())
        try:
            os.chmod(tmp, path.stat().st_mode & 0o777)
        except FileNotFoundError:
            os.chmod(tmp, 0o600)
        os.replace(tmp, path)
    except BaseException:
        try:
            os.unlink(tmp)
        except OSError:
            pass
        raise


def read_config_text(config):
    try:
        return config.read_text(encoding="utf-8") if config.exists() else None
    except (OSError, UnicodeDecodeError) as error:
        raise ProjectsError(f"cannot read {config}: {error}")


def put_back(config, old):
    if old is None:
        if config.exists():
            config.unlink()
    else:
        write_text_atomic(config, old)


def change_prompt(home, channel, value):
    """Edit config.yaml and read the result back; put the old text back on a mismatch."""
    config = config_file(home)
    old = read_config_text(config)
    new = edit_channel_prompt(old or "", channel, value)
    if new == (old or ""):
        return False
    write_text_atomic(config, new)
    try:
        ok = prompt_get(home, channel) == value
    except ProjectsError:
        ok = False
    if not ok:
        put_back(config, old)
        raise ProjectsError(f"{config} did not read back as written for channel {channel}; "
                            "the file was put back as it was")
    return True


def prompt_set(home, channel, text):
    """Set the channel prompt; True when written, False when it already has exactly this text."""
    if ODD_CHARS.search(text):
        raise ProjectsError("the prompt would hold a control character; refusing to write it to config.yaml")
    if prompt_get(home, channel) == text:
        return False
    return change_prompt(home, channel, text)


def prompt_remove(home, channel):
    """Remove the channel prompt; True when there was one."""
    text = read_config_text(config_file(home))
    if not text or channel not in text:
        return False
    return change_prompt(home, channel, None)


# gateway.profile_routes: `hermes config set` writes a list of mappings correctly (checked on a
# temporary home: comments and the other entries stay), so the CLI is used and read back.

def route_name(slug):
    return f"issue-flow-{slug}"


def routes_get(home):
    found, top = config_get_json(home, "profile_routes")
    if found and top:
        raise ProjectsError("config.yaml sets profile_routes at the top level, which the gateway reads before "
                            "gateway.profile_routes; move it under gateway: first. Not edited")
    found, routes = config_get_json(home, "gateway.profile_routes")
    if not found or routes is None:
        return []
    if not isinstance(routes, list):
        raise ProjectsError("gateway.profile_routes in config.yaml is not a list; not edited")
    return routes


def routes_write(home, routes):
    if routes:
        run(hermes_argv(home, "config", "set", "gateway.profile_routes", json.dumps(routes)), env=config_env(home))
    else:
        run(hermes_argv(home, "config", "unset", "gateway.profile_routes"), env=config_env(home))


def route_change(home, name, route):
    """Set (route dict) or remove (None) the entry called `name`; True when the list changed. The
    other entries are neither touched nor reordered; an entry of that name is replaced in place."""
    routes = routes_get(home)
    if route is None:
        wanted = [r for r in routes if not (isinstance(r, dict) and r.get("name") == name)]
    elif any(isinstance(r, dict) and r.get("name") == name for r in routes):
        wanted = [route if isinstance(r, dict) and r.get("name") == name else r for r in routes]
    else:
        wanted = routes + [route]
    if wanted == routes:
        return False
    routes_write(home, wanted)
    try:
        ok = routes_get(home) == wanted
    except ProjectsError:
        ok = False
    if not ok:
        raise ProjectsError(f"gateway.profile_routes did not read back as written for {name}")
    return True


# Each of the two lists is a comma string or a YAML list. `hermes config set` stores a
# comma string correctly (a single id is quoted) but turns a list into a string, so a list is
# edited as text, with the same fail-closed checks, and both are read back.

FREE_LIST = "free_response_channels"
IGNORED_LIST = "ignored_channels"       # the bot never answers there, also not in a thread (contract 12.88)


def free_ids(raw, key=FREE_LIST):
    if raw is None:
        return []
    if isinstance(raw, list):
        return [str(item).strip() for item in raw if str(item).strip()]
    if isinstance(raw, (int, str)) and not isinstance(raw, bool):
        text = str(raw).strip()
        if text.startswith("["):
            raise ProjectsError(f"discord.{key} is a string that looks like a list; edit it by hand")
        return [part.strip() for part in text.split(",") if part.strip()]
    raise ProjectsError(f"discord.{key} in config.yaml has an unexpected type; not edited")


def split_config_lines(text):
    if "\r" in text:
        raise ProjectsError("config.yaml has CRLF line endings; edit it by hand")
    lines = text.split("\n")
    if lines and lines[-1] == "":
        lines.pop()
    for number, line in enumerate(lines):
        if re.match(r"^ *\t", line):
            raise ProjectsError(f"config.yaml line {number + 1} is indented with a tab; not edited")
        if (line.startswith("---") and number > 0) or line.startswith("..."):
            raise ProjectsError("config.yaml holds more than one YAML document; not edited")
    return lines


def edit_free_list(text, channel, add, key=FREE_LIST):
    """config.yaml text with `channel` added to / removed from the YAML list
    discord.<key> (block items or one flow line). Anything else raises."""
    lines = split_config_lines(text)
    found = [i for i, l in enumerate(lines) if re.match(r"""^(["']?)discord\1\s*:""", l)]
    if len(found) != 1 or value_after_colon(lines[found[0]].split(":", 1)[1]):
        raise ProjectsError(f"config.yaml: no block 'discord' mapping to edit {key} in; not edited")
    d = found[0]
    end = next((i for i in range(d + 1, len(lines)) if not skippable(lines[i]) and indent_of(lines[i]) == 0), len(lines))
    block = [i for i in range(d + 1, end) if not skippable(lines[i])]
    c = indent_of(lines[block[0]]) if block else 2
    keys = [i for i in block if indent_of(lines[i]) == c
            and re.match(rf"""^ *(["']?){key}\1\s*:""", lines[i])]
    if len(keys) != 1:
        raise ProjectsError(f"config.yaml: discord.{key} is not found exactly once; not edited")
    k = keys[0]
    rest = value_after_colon(lines[k].split(":", 1)[1])
    token = f"'{channel}'"

    def same(item):
        return item.strip().strip("'\"") == channel

    flow = re.match(r"^(\s*[^:]+:\s*)\[(.*)\](\s+#.*)?\s*$", lines[k])
    if flow and rest.startswith("["):
        items = [i.strip() for i in flow.group(2).split(",") if i.strip()]
        if any(re.search(r"[\[\]{}&*!|>]", i) for i in items):
            raise ProjectsError(f"config.yaml: discord.{key} has an item this tool does not parse; not edited")
        wanted = [i for i in items if not same(i)] if not add else (items if any(same(i) for i in items) else items + [token])
        if wanted == items:
            return text
        lines[k] = flow.group(1) + "[" + ", ".join(wanted) + "]" + (flow.group(3) or "")
        return "\n".join(lines) + "\n"
    if rest:
        raise ProjectsError(f"config.yaml: discord.{key} is not a block list; not edited")
    body = [i for i in range(k + 1, end) if not skippable(lines[i])]
    stop = next((n for n, i in enumerate(body) if indent_of(lines[i]) < c or (
        indent_of(lines[i]) == c and not lines[i].lstrip().startswith("-"))), len(body))
    body = body[:stop]
    if not body or not all(lines[i].lstrip().startswith("- ") for i in body):
        raise ProjectsError(f"config.yaml: discord.{key} is not a list of plain items; not edited")
    indent = indent_of(lines[body[0]])
    if any(indent_of(lines[i]) != indent for i in body):
        raise ProjectsError(f"config.yaml: discord.{key} items are not evenly indented; not edited")
    values = [re.sub(r"\s+#.*$", "", lines[i].lstrip()[2:]).strip() for i in body]
    if any(re.search(r"[\[\]{}&*!|>:]", v) for v in values):
        raise ProjectsError(f"config.yaml: discord.{key} has an item this tool does not parse; not edited")
    mine = [i for i, v in zip(body, values) if same(v)]
    if add:
        if mine:
            return text
        at = body[-1] + 1
        return "\n".join(lines[:at] + [" " * indent + f"- {token}"] + lines[at:]) + "\n"
    if not mine:
        return text
    out = [l for i, l in enumerate(lines) if i not in mine]
    if len(mine) == len(body):
        out[k] = re.sub(r":.*$", ": []", lines[k])
    return "\n".join(out) + "\n"


def free_read(home, key=FREE_LIST):
    found, raw = config_get_json(home, f"discord.{key}")
    return (raw if found else None)


def free_change(home, channel, add, key=FREE_LIST):
    """Add or remove the channel in the list discord.<key> in the form the file uses."""
    config = config_file(home)
    old = read_config_text(config)
    raw = free_read(home, key)
    ids = free_ids(raw, key)
    wanted = ids + [channel] if add and channel not in ids else [i for i in ids if i != channel] if not add else ids
    if wanted == ids:
        return False
    try:
        if isinstance(raw, list):
            write_text_atomic(config, edit_free_list(old or "", channel, add, key))
        elif wanted:
            run(hermes_argv(home, "config", "set", f"discord.{key}", ",".join(wanted)),
                env=config_env(home))
        else:
            run(hermes_argv(home, "config", "unset", f"discord.{key}"), env=config_env(home))
        ok = free_ids(free_read(home, key), key) == wanted
    except ProjectsError:
        put_back(config, old)
        raise
    if not ok:
        put_back(config, old)
        raise ProjectsError(f"discord.{key} did not read back as written for channel {channel}; "
                            "the file was put back as it was")
    return True


def put_back_text(error):
    text = str(error)
    return text if "put back" in text else f"{text}; config.yaml was put back as it was"


def route_for(slug, channel, guild, settings):
    route = {"name": route_name(slug), "platform": "discord"}
    if guild:
        route["guild_id"] = guild
    route.update({"chat_id": channel, "profile": settings["pmProfile"]})
    return route


def bind_channel(home, settings, entry, guild):
    """The three writes of a bound channel (route, prompt, free response), all or none: on any failure
    config.yaml is put back as it was before the first of them. A channel that this script had put into the
    ignored ones leaves them, and the entry loses `discordIgnored`."""
    config = config_file(home)
    old = read_config_text(config)
    channel = entry["discordChannel"]
    done = {"route": False, "channelPrompt": False, "freeResponse": False}
    try:
        if entry.get("discordIgnored") and free_change(home, channel, False, IGNORED_LIST):
            done["ignored"] = True
        done["route"] = route_change(home, route_name(entry["slug"]), route_for(entry["slug"], channel, guild, settings))
        done["channelPrompt"] = prompt_set(home, channel, prompt_text(entry))
        if settings["discord"]["freeResponse"]:
            done["freeResponse"] = free_change(home, channel, True)
    except (ProjectsError, OSError) as error:
        try:
            if read_config_text(config) != old:
                put_back(config, old)
        except (ProjectsError, OSError) as second:
            raise ProjectsError(f"{error}; config.yaml could not be put back: {second}")
        raise ProjectsError(put_back_text(error))
    entry.pop("discordIgnored", None)
    return done


def unbind_channel(home, slug, channel, keep_route=False, ignore=None):
    """Remove exactly the three writes of bind_channel (never the Discord channel itself).

    `ignore` puts the channel into the ignored ones (True), takes it off them (False) or leaves them (None).
    """
    config = config_file(home)
    old = read_config_text(config)
    done = {"route": False, "channelPrompt": False, "freeResponse": False}
    try:
        if not keep_route:
            done["route"] = route_change(home, route_name(slug), None)
        done["channelPrompt"] = prompt_remove(home, channel)
        done["freeResponse"] = free_change(home, channel, False)
        if ignore is not None and free_change(home, channel, ignore, IGNORED_LIST):
            done["ignored"] = True
    except ProjectsError as error:
        put_back(config, old)
        raise ProjectsError(put_back_text(error))
    return done


def plugin_command(home, *words, seconds=None):
    """Run a command of a plugin in the default profile, for at most `seconds` seconds, else PLUGIN_SECONDS.

    Returns (the JSON object of its last line, its exit code). The object is None without such a line, and both are
    None when no answer came in time.
    """
    try:
        # `hermes_argv` names the default profile: without it, `hermes` can take another one.
        done = subprocess.run(hermes_argv(home, *words), env=config_env(home), capture_output=True,
                              text=True, errors="replace", stdin=subprocess.DEVNULL, timeout=seconds or PLUGIN_SECONDS)
    except subprocess.TimeoutExpired:
        return None, None
    except OSError:
        return None, 127            # the code of a shell for a command that it cannot run
    try:
        answer = json.loads(done.stdout.strip().splitlines()[-1])
    except (ValueError, IndexError):
        answer = None
    return answer if isinstance(answer, dict) else None, done.returncode


def routes_refused(home):
    """Ask the running gateway to use the routes of config.yaml. Returns why it did not, or None (contract 12.180).

    Without a running gateway it is None, too: a gateway reads the routes when it starts. It never raises.
    """
    answer, code = plugin_command(home, USE_ROUTES)
    if code is None:
        return f"no answer in {PLUGIN_SECONDS} seconds"
    answer = answer or {}
    if answer.get("applied") is True or answer.get("reason") == "absent":
        return None
    said = answer.get("failed") or answer.get("reason")
    if said == "unknown_method":
        return OLDER_PLUGIN
    # Only a code goes into the text. Another value could be a text of an error.
    if isinstance(said, str) and re.fullmatch(r"[A-Za-z_]{1,80}", said):
        return f"the gateway answered {said}"
    return NO_PLUGIN_ANSWER.format(code)


def gateway_note(home, *changes, ask=False):
    """The `gateway` object of an output when the gateway did not take the routes, else None.

    Without a changed route it does not ask, unless `ask` is true: the gateway can still have the old routes from an
    earlier run (contract 12.199). The list of the ignored channels, the prompt and the free channels need no
    question: Hermes reads them again.
    """
    if not ask and not any(change.get("route") for change in changes):
        return None
    reason = routes_refused(home)
    return reason and {"restartNeeded": True, "reason": GATEWAY_RESTART.format(reason),
                       "command": "hermes -p default gateway restart"}


def add_gateway(home, out, *changes, ask=False):
    """Put `gateway` into `out` when it is needed. Call it after the last write to config.yaml, without a lock."""
    note = gateway_note(home, *changes, ask=ask)
    if note:
        out["gateway"] = note
    return out


# ---- GitHub ---------------------------------------------------------------------------------

def gh_json(*args):
    if not have_executable(gh_bin()):
        raise ProjectsError("gh is not installed or not on PATH; it is needed for GitHub repositories")
    out = run([gh_bin(), *args]).stdout
    try:
        return json.loads(out)
    except ValueError:
        raise ProjectsError(f"unexpected output from 'gh {' '.join(args)}'")


def github_owner_info(settings):
    user = gh_json("api", "user")
    orgs = gh_json("api", "user/orgs")
    if not isinstance(user, dict) or not user.get("login") or not isinstance(orgs, list):
        raise ProjectsError("unexpected output from 'gh api user'")
    logins = [o["login"] for o in orgs if isinstance(o, dict) and o.get("login")]
    default = settings["github"]["owner"] or (logins[0] if logins else user["login"])
    return {"login": user["login"], "orgs": logins, "default": default}


def cmd_github_owners(home, args):
    return github_owner_info(load_settings(home)[1])


def repo_owner_name(spec, client, settings):
    """(owner, name) of --create-repo [OWNER/]NAME: the client's owner, then the setting, then gh's."""
    owner, _, name = spec.rpartition("/") if "/" in spec else ("", "", spec)
    if not GITHUB_REPO.match(name) or name in (".", "..") or name.endswith(".git"):
        raise ProjectsError(f"repository name {name!r} is not valid: letters, digits, . - _ (at most 100)")
    if owner:
        if not GITHUB_LOGIN.match(owner):
            raise ProjectsError(f"repository owner {owner!r} is not valid: a GitHub user or organisation name")
    else:
        owner = default_repo_owner(client, settings)
    return owner, name


def default_repo_owner(client, settings):
    """The owner of a new repository of `client` when none is named: the client's, then the setting, then gh's."""
    return client.get("githubOwner") or settings["github"]["owner"] or github_owner_info(settings)["default"]


def create_github_repo(owner, name, visibility, description):
    """`gh repo create`; refused when the repository exists. Returns the clone URL."""
    if not have_executable(gh_bin()):
        raise ProjectsError("gh is not installed or not on PATH; --create-repo needs it (logged in with `gh auth login`)")
    full = f"{owner}/{name}"
    if run([gh_bin(), "repo", "view", full], check=False).returncode == 0:
        raise ProjectsError(f"GitHub repository {full} already exists; add it with --clone instead of --create-repo")
    argv = [gh_bin(), "repo", "create", full, f"--{visibility}", "--add-readme"]
    if description:
        argv += ["--description", description]
    run(argv)
    return f"https://github.com/{full}.git"


# ---- Discord API ----------------------------------------------------------------------------

class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *args, **kwargs):
        return None


_HOME = None  # the Hermes home of this run, set in main(); where the token's fallback file is


def env_value(name):
    """A variable of the gateway: of this process, else its line in <home>/.env; an empty text when neither has it."""
    found = os.environ.get(name, "").strip()
    if not found and _HOME is not None:
        try:
            lines = (Path(_HOME) / ".env").read_text(encoding="utf-8", errors="replace").splitlines()
        except OSError:
            lines = []
        for line in lines:
            line = line.strip()
            if line.startswith("export "):
                line = line[7:].lstrip()
            if line.startswith(f"{name}="):
                value = line.split("=", 1)[1].strip()
                if len(value) >= 2 and value[0] == value[-1] and value[0] in "\"'":
                    value = value[1:-1]
                found = value.strip()
    return found


def discord_token(required=True):
    """The bot token: the environment variable, else the DISCORD_BOT_TOKEN line of <home>/.env."""
    token = env_value("DISCORD_BOT_TOKEN")
    if not token and required:
        raise ProjectsError("no Discord bot token: DISCORD_BOT_TOKEN is not in the environment of this process "
                            "and not in the .env file of the Hermes home")
    return token


def _discord_message(body):
    try:
        message = json.loads(body).get("message")
    except (ValueError, AttributeError):
        message = None
    return str(message)[:200] if message else "no details"


class DiscordRefused(ProjectsError):
    """A call of a step that did not work. `status` is the HTTP status, or the class of the error."""

    def __init__(self, status):
        super().__init__(f"Discord refused the call: {status}")
        self.status = status


def discord_request(method, path, payload=None, step=False):
    """One Discord REST call; the JSON answer. A 429 is retried once after the wait Discord names
    (at most RATE_LIMIT_WAIT_MAX seconds). With `step`, nothing is waited for or retried, and a failure
    is a DiscordRefused without any text of the answer. The token appears in the request header only."""
    token = discord_token()
    base = (os.environ.get("ISSUE_FLOW_DISCORD_API") or DISCORD_API).rstrip("/")
    opener = urllib.request.build_opener(_NoRedirect)

    def fail(text):
        raise ProjectsError(scrub(text.replace(token, "***")).replace("\n", " "))

    for attempt in (1, 2):
        request = urllib.request.Request(
            base + path, method=method, data=None if payload is None else json.dumps(payload).encode(),
            headers={"Authorization": f"Bot {token}", "User-Agent": "DiscordBot (issue-flow-projects, 1)",
                     "Content-Type": "application/json", "Accept": "application/json"})
        try:
            with opener.open(request, timeout=20) as response:
                return json.loads(response.read().decode("utf-8") or "null")
        except urllib.error.HTTPError as error:
            status = error.code
            if step:
                raise DiscordRefused(status)
            body = error.read().decode("utf-8", "replace")
            if status == 429:
                try:
                    wait = float(json.loads(body).get("retry_after"))
                except (ValueError, TypeError, AttributeError):
                    wait = float(error.headers.get("Retry-After") or 1)
                if attempt == 1:
                    time.sleep(min(max(wait, 0.0), RATE_LIMIT_WAIT_MAX))
                    continue
                fail("Discord is rate limiting this bot (HTTP 429); try again in a moment")
            if status == 401:
                fail("Discord rejected the bot token (HTTP 401); check DISCORD_BOT_TOKEN of the gateway process")
            if status == 403:
                if method == "GET":
                    fail("the bot may not read this server's channels (HTTP 403): check that it is in the server "
                         "and may View Channels")
                if path.endswith("/messages"):
                    fail("the bot may not post in this channel (HTTP 403): check that it has View Channel and "
                         "Send Messages there")
                fail("the bot lacks the Manage Channels permission in this server")
            fail(f"Discord answered HTTP {status}: {_discord_message(body)}")
        except (urllib.error.URLError, http.client.HTTPException, OSError, ValueError) as error:
            if step:
                raise DiscordRefused(type(error).__name__)
            fail(f"cannot reach Discord: {getattr(error, 'reason', error)}")


def discord_guild(settings):
    """{"id", "name"} of the server the bot works in: the setting, else the only server it is in."""
    wanted = settings["discord"]["guildId"]
    if wanted:
        guild = discord_request("GET", f"/guilds/{wanted}")
        return {"id": str(guild["id"]), "name": str(guild.get("name", ""))}
    guilds = discord_request("GET", "/users/@me/guilds")
    if not isinstance(guilds, list) or not guilds:
        raise ProjectsError("the bot is not in any Discord server; invite it first")
    if len(guilds) > 1:
        names = ", ".join(f"{g.get('name')} ({g.get('id')})" for g in guilds)
        raise ProjectsError(f"the bot is in {len(guilds)} servers: {names}; choose one with "
                            "`settings set --key discord.guildId --value <id>`")
    return {"id": str(guilds[0]["id"]), "name": str(guilds[0].get("name", ""))}


def discord_channel_list(guild):
    channels = discord_request("GET", f"/guilds/{guild['id']}/channels")
    if not isinstance(channels, list):
        raise ProjectsError("unexpected answer from Discord for the channel list")
    return [c for c in channels if isinstance(c, dict) and c.get("id")]


def channel_name(text):
    """Lower-case, every run of characters outside [a-z0-9-] becomes one '-', trimmed, at most 100."""
    name = re.sub(r"-{2,}", "-", re.sub(r"[^a-z0-9-]+", "-", str(text).lower())).strip("-")[:100].strip("-")
    if not name:
        raise ProjectsError(f"channel name {text!r} has no letter or digit left after reducing it to [a-z0-9-]")
    return name


def snowflake_order(channel):
    return int(channel["id"]) if str(channel["id"]).isdigit() else 0


def cmd_discord_channels(home, args):
    data = load_registry(home)
    guild = discord_guild(load_settings(home)[1])
    channels = discord_channel_list(guild)
    cats = sorted((c for c in channels if c.get("type") == 4), key=lambda c: (c.get("position", 0), snowflake_order(c)))
    rank = {c["id"]: n for n, c in enumerate(cats)}
    texts = sorted((c for c in channels if c.get("type") == 0),
                   key=lambda c: (rank.get(c.get("parent_id"), -1), c.get("position", 0), snowflake_order(c)))
    bound = {p.get("discordChannel"): p.get("slug") for p in data["projects"] if p.get("discordChannel")}
    return {"guild": guild,
            "categories": [{"id": c["id"], "name": c.get("name")} for c in cats],
            "channels": [{"id": c["id"], "name": c.get("name"), "category": c.get("parent_id"),
                          "boundTo": bound.get(c["id"])} for c in texts]}


def ensure_discord_channel(data, settings, name, category=None, client=None, topic=None):
    """Create (or find) the text channel; mutates `data` when a client gets its category. Returns
    {"guild", "channel", "created"}. Nothing is deleted."""
    if category and client:
        raise ProjectsError("give --category or --client, not both")
    name = channel_name(name)
    if topic is not None and (len(topic) > 1024 or ODD_CHARS.search(topic)):
        raise ProjectsError("topic is not valid: at most 1024 characters, no control characters")
    if category:
        check_channel(category)
    owner = find_client(data, client) if client else None
    guild = discord_guild(settings)
    channels = discord_channel_list(guild)
    created = {"category": False, "channel": False}
    categories = {c["id"]: c for c in channels if c.get("type") == 4}
    if category and category not in categories:
        raise ProjectsError(f"category {category} is not a category of the server {guild['name']!r}")
    if owner:
        category = owner.get("discordCategory")
        if category not in categories:
            by_name = [c for c in categories.values() if str(c.get("name", "")).lower() == owner["name"].lower()]
            if by_name:
                category = by_name[0]["id"]
            else:
                made = discord_request("POST", f"/guilds/{guild['id']}/channels",
                                       {"name": owner["name"][:100], "type": 4})
                category, created["category"] = str(made["id"]), True
            owner["discordCategory"] = category
    for existing in channels:
        if existing.get("type") == 0 and existing.get("name") == name and (existing.get("parent_id") or None) == (category or None):
            return {"guild": guild, "created": created,
                    "channel": {"id": existing["id"], "name": name, "category": category or None}}
    body = {"name": name, "type": 0}
    if category:
        body["parent_id"] = category
    if topic:
        body["topic"] = topic
    made = discord_request("POST", f"/guilds/{guild['id']}/channels", body)
    created["channel"] = True
    return {"guild": guild, "created": created, "channel": {"id": str(made["id"]), "name": name, "category": category or None}}


def cmd_discord_create_channel(home, args):
    with registry_lock(home):
        data = load_registry(home)
        before = json.dumps(data["clients"], sort_keys=True)
        out = ensure_discord_channel(data, load_settings(home)[1], args.name, args.category, args.client, args.topic)
        if json.dumps(data["clients"], sort_keys=True) != before:
            write_json_atomic(registry_path(home), data)
        # The page links this channel next, so a found channel of another project stops here (contract 12.174).
        # The look comes after the write above: what the run stored for the client stays stored.
        if not out["created"]["channel"]:
            # A topic holds the slug of its project. A person can type that slug in another form than the one of the
            # channel, so both forms name the same project (contract 12.175).
            look_before_binding(home, args.name, out["channel"],
                                "; choose another channel, or make one with another name", also=out["channel"]["name"])
    return {"channel": out["channel"], "created": out["created"]}


# ---- the topic and the pinned message of a project channel (contract 12.84) -----------------

GUIDE_TOPIC_MAX = 1024
GUIDE_MESSAGE_MAX = 2000
GUIDE_HEAD = "**How this channel works**"
GUIDE_WHO = "**Who answers here**"
GUIDE_WRITTEN = re.compile(r"(?m)^- \*\*Written:\*\* <t:\d+:f>$\n?")
GUIDE_MENTIONS = {
    # Hermes drops a message with nothing but the mention, so the texts ask for the question, too.
    "thread": "**A side topic:** name the bot and write your question. It opens a thread with a conversation of its "
              "own. The thread does not know what was said here. In it you do not need to name the bot.",
    "plain": "**A side topic:** open a thread yourself. It is a conversation of its own and does not know what was "
             "said here.",
    "each": "**Each message** opens a thread with a conversation of its own.",
    "named": "**Name the bot and write your question.** It opens a thread with a conversation of its own. In it you "
             "do not need to name the bot.",
}
GUIDE_STAYS = "the topic of the channel of {} was written by a person and stays; --force replaces it"
GUIDE_ANOTHER = ("the channel of {0} says that it belongs to another project; nothing was written there. Give {0} another "
                 "channel, or run: projects.py discord describe --slug {0} --force")
# For a project that machine {1} owns: this machine refuses `set` and `discord describe` for it (contract 12.169).
GUIDE_ANOTHER_THERE = ("the channel of {0} says that it belongs to another project; nothing was written there. Give {0} "
                       "another channel on machine '{1}', or run there: projects.py discord describe --slug {0} --force")
# The sentences of a topic. `guide_texts` writes them, and `GUIDE_TOPIC_OF` knows a topic of this script by them.
GUIDE_ANSWERS = ": the PM of this project answers here."
GUIDE_ASK = " Name the bot and write your question to start a thread."
GUIDE_ASK_BEFORE = " Name the bot to start a thread."      # the sentence of 12.84 until 12.88: channels still have it
# The group is the name of the project. It has no space, so a sentence of a person before these words is no match.
GUIDE_TOPIC_OF = re.compile(rf"(\S+)(?: \(.*\))?{re.escape(GUIDE_ANSWERS)}"
                            rf"(?:{re.escape(GUIDE_ASK)}|{re.escape(GUIDE_ASK_BEFORE)})?")


def guide_name(text):
    """The name of a project or a client as one line that Discord reads as plain text."""
    text = re.sub(r"([\\`*_~|\[\]>])", r"\\\1", " ".join(str(text).split()))
    # A zero-width space ends `@everyone`, `<@1>`, `<#1>` and `<:name:1>`. A backslash does not end each of them.
    return text.replace("<", "<\u200b").replace("@", "@\u200b")


def discord_length(text):
    """The length in UTF-16 code units. It is never below the count of characters, so no limit is passed."""
    return len(text.encode("utf-16-le")) // 2


def discord_cut(text, limit):
    """The start of the text in at most `limit` UTF-16 code units, with no half character."""
    return text.encode("utf-16-le")[:2 * limit].decode("utf-16-le", "ignore")


def guide_texts(project, client, case, address, facts):
    """(topic, message) of the channel in the case `thread`, `plain`, `each` or `named`.

    `facts` says who answers (contract 12.166), as `guide_facts` gives it. The part about that is never cut."""
    name = guide_name(project)
    head = f"{name} ({guide_name(client)})" if client else name
    topic = head + GUIDE_ANSWERS
    if case in ("thread", "named"):
        topic += GUIDE_ASK
    if discord_length(topic) > GUIDE_TOPIC_MAX:
        cut = discord_cut(topic, GUIDE_TOPIC_MAX + 1)
        topic = (cut.rsplit(" ", 1)[0] if " " in cut else discord_cut(cut, GUIDE_TOPIC_MAX)).rstrip("\\")
    client = guide_name(client) if client else None
    lines = guide_help_lines(name, case, address)

    def message():
        return guide_message_text(name, client, facts, lines)

    def over():
        return discord_length(message()) - GUIDE_MESSAGE_MAX

    if over() > 0 and address:                          # the line about the work goes first
        lines.pop()
    while over() > 0 and len(lines) > 3:                # then the other lines of the help, from the last one up
        lines.pop()
    if over() > 0:
        lines = []                                      # a heading without a line says nothing
    if over() > 0:
        name = discord_cut(name, max(0, discord_length(name) - over())).rstrip("\\")
    if over() > 0 and facts["folder"]:
        # Only a path of thousands of characters comes here. Its end names the folder, so the start goes.
        folder = facts["folder"]
        while over() > 0 and len(folder) > 1:
            folder = folder[max(1, over()) + 1:]
            facts = dict(facts, folder="…" + folder)
    return topic, message()


def guide_who_lines(name, client, facts):
    """The lines of the part "Who answers here" (contract 12.166)."""
    head = f"{name} ({client})" if client else name
    lines = [GUIDE_WHO, "", f"- **Role:** the PM of {head}, profile `{facts['profile']}`"]
    if facts["machine"]:
        lines.append(f"- **Machine:** {guide_name(facts['machine'])}")
    if facts["folder"]:
        lines.append("- **Folder:** `{}`".format(facts["folder"].replace("`", "'")))
    lines.append(f"- **Version:** issue-flow {facts['version']}" if facts["version"] else "- **Version:** not known")
    if facts.get("hold"):
        lines.append(f"- **On hold:** {guide_name(facts['hold'])}")
    if facts["waits"]:
        lines.append(f"- **Waits:** issue-flow {facts['waits']} is on this machine and not in use yet")
    if facts["restart"]:
        lines.append("- **Restart:** the gateway of this machine needs a restart to finish the last update")
    lines.append(f"- **Written:** <t:{facts['written']}:f>")
    return lines


def guide_help_lines(name, case, address):
    """The lines of the part "How this channel works"."""
    first = (f"The PM of {name} answers here when you name the bot." if case == "named" else
             f"The PM of {name} answers each message here. You do not need to name the bot.")
    lines = [GUIDE_HEAD, "", first, "- " + GUIDE_MENTIONS[case],
             "- **A reply** stays in this conversation.",
             "- **A new start:** send `/new`. The new conversation does not know the old one. A pause or a restart "
             "ends nothing.",
             "- **The unattended run** of this project is another conversation. It reads the issues and the board. "
             "A decision from here reaches it when the PM has written it on the issue."]
    if address:
        lines.append(f"- **The work** is here: {address}")
    return lines


def guide_message_text(name, client, facts, help_lines):
    """The message with these parts, at any length."""
    lines = guide_who_lines(name, client, facts)
    return "\n".join([*lines, "", *help_lines] if help_lines else lines)


def guide_without_time(message):
    """The message without its line "Written". A change of that line alone is no change."""
    return GUIDE_WRITTEN.sub("", message, count=1)


def guide_mark(message):
    """What `discordGuide` stores to know this text again without a call to Discord."""
    return hashlib.sha256(guide_without_time(message).encode("utf-8", "surrogatepass")).hexdigest()


def machine_name(settings):
    """The setting `machineName`, else the host name up to its first dot. It is never an SSH address."""
    return settings["machineName"] or socket.gethostname().split(".")[0]


def user_home(home):
    """The home folder of the user of the machine, also when `HOME` is a folder of Hermes.

    Hermes can give a profile its own `HOME` (`terminal.home_mode: profile`), and names the real one in
    `HERMES_REAL_HOME` (`hermes_constants.py`, `apply_subprocess_home_env`). Each caller of the pinned message
    must get the same folder, else the text changes with the caller."""
    for found in (os.environ.get("HERMES_REAL_HOME"), os.environ.get("HOME")):
        if found and not (Path(found).name == "home" and Path(found).is_relative_to(home)):
            return found
    return pwd.getpwuid(os.getuid()).pw_dir


def home_relative(home, path):
    """The path with `~` for the home folder of the user."""
    path, base = str(path), user_home(home).rstrip("/")
    if base and (path == base or path.startswith(base + "/")):
        return "~" + path[len(base):]
    return path


def gateway_start(home):
    """When the running gateway of the default profile started, in seconds since 1970, or None.

    Hermes writes the process id and the start of the process into `gateway.pid` (`gateway/status.py`,
    `_build_pid_record`). On Linux the start is field 22 of `/proc/<pid>/stat`: clock ticks since boot.
    A system without `/proc` gives None."""
    record = read_quiet(home / "gateway.pid")
    pid, ticks = record.get("pid"), record.get("start_time")
    if type(pid) is not int or type(ticks) is not int or pid <= 0:
        return None
    try:
        # The name of the process can have spaces, so the fields count from the last ")".
        fields = Path(f"/proc/{pid}/stat").read_bytes().rsplit(b")", 1)[1].split()
        if int(fields[19]) != ticks:        # the gateway has ended, and another process has its id
            return None
        boot = re.search(r"(?m)^btime (\d+)$", Path("/proc/stat").read_text())
        return int(boot[1]) + ticks / os.sysconf("SC_CLK_TCK") if boot else None
    except (OSError, ValueError, IndexError):
        return None


def restart_due(home):
    """Is `restartSince` of `update.json` later than the start of the running gateway? No, when one is unknown."""
    since = read_quiet(home / "issue-flow" / "update.json").get("restartSince")
    age, start = seconds_since(since), gateway_start(home)
    return age is not None and start is not None and time.time() - age > start


def guide_facts(home, settings, entry):
    """What the part "Who answers here" says about this project on this machine (contract 12.166)."""
    applied, checkout = applied_commit(home), checkout_commit(home)
    shown = settings["discord"]["showPlace"]
    return {"profile": settings["pmProfile"],
            "machine": machine_name(settings) if shown else None,
            "folder": home_relative(home, entry.get("path")) if shown else None,
            "version": commit_name(home, applied) if applied else None,
            "waits": commit_name(home, checkout) if applied and checkout and checkout != applied else None,
            "restart": restart_due(home),
            "hold": (entry.get("hold") or {}).get("reason"),
            "written": int(time.time())}


def issues_address(entry):
    """The web address of the issues of the project, or None. It never has the user part of a URL."""
    forge = entry.get("forge") or {}
    owner, repo = forge.get("owner"), forge.get("repo")
    if not owner or not repo:
        return None
    path = Path(str(entry.get("path")))
    try:
        host = (json.loads((path / ".issue-flow.json").read_text(encoding="utf-8")).get("forge") or {}).get("host")
    except (OSError, ValueError, AttributeError):
        host = None
    url = (origin_url(path) if path.is_dir() else None) or ""
    if not host and re.match(r"^https?://", url, re.I):
        host = url                              # the web address of the forge, with its port
    if not host and forge.get("type") == "github":
        host = "github.com"                     # the host of an SSH address can be an alias of this machine
    if not host and "." in remote_host(url):
        host = remote_host(url)                 # a name without a dot is an alias or a name of the local network
    host = str(host or "")
    parts = urlsplit(host if "://" in host else "https://" + host)
    if not parts.hostname:
        return None
    scheme = "http" if parts.scheme.lower() == "http" else "https"
    return f"{scheme}://{parts.netloc.rpartition('@')[2]}/{owner}/{repo}/issues"


def free_list_set(home):
    """The value of discord.free_response_channels when config.yaml sets the key, else None.

    Without the key, `hermes config get` prints the empty default of Hermes. Only the file tells the two apart.
    """
    raw = free_read(home)
    if free_ids(raw):
        return raw
    text = read_config_text(config_file(home)) or ""
    block = re.search(r"""(?m)^(["']?)discord\1\s*:.*\n((?:[ #].*\n|\n)*)""", text + "\n")
    line = re.search(rf"""(?m)^ +(["']?){FREE_LIST}\1\s*:(.*)$""", block.group(2)) if block else None
    return raw if line and value_after_colon(line.group(2)) not in ("", "~", "null") else None


def guide_case(home, settings, channel):
    """The case of the channel, from the settings in force, each in the order of the Discord adapter of Hermes.

    For the list, config.yaml comes first. For `free_response_auto_thread`, the environment of the gateway does.
    """
    listed = free_list_set(home)
    if listed is None:
        listed = env_value("DISCORD_FREE_RESPONSE_CHANNELS")
    if channel not in free_ids(listed):
        return "named"
    each = env_value("DISCORD_FREE_RESPONSE_AUTO_THREAD") or config_get_json(home, "discord.free_response_auto_thread")[1]
    if str(each).strip().lower() in ("true", "1", "yes", "on"):
        return "each"
    return "thread" if channels_plugin_enabled(home, settings) else "plain"


@contextmanager
def guide_lock(home):
    """One run at a time reads, writes and stores a topic and a message, so a channel never gets two messages.

    Take it before the registry lock, never inside it.
    """
    directory = registry_path(home).parent
    directory.mkdir(parents=True, exist_ok=True)
    fd = os.open(str(directory / "discord-guide.lock"), os.O_RDWR | os.O_CREAT, 0o600)
    try:
        fcntl.flock(fd, fcntl.LOCK_EX)
        yield
    finally:
        os.close(fd)


def write_guide(channel, slug, topic, message, stored, own, force, keep, left=()):
    """Bring the topic, the message and the pin of one channel up to date, each step on its own.

    `own` is `discordGuideOwn`: the last message that this machine posted itself. Discord lets only the author edit
    a message. So after a move, this machine uses its own message when the stored one is of another bot (12.186).

    `left` holds the topics of earlier bindings. They are of this script, too, so the new one replaces them.

    Another topic of this script that names another project stops all three steps without `force` (contract 12.93).
    The other machine can have given the channel to that project, maybe one of another client.

    `keep` stores a `discordGuide`, and a `discordGuideOwn` when it gets one. It is called right after a post, so a
    run that ends in the next step loses no id.

    Returns (output, the failures that give exit code 1, the new value of `discordGuide` or None).
    """
    out = {"slug": slug, "topic": "unchanged", "message": "unchanged", "pinned": False, "warnings": []}
    failed = []
    stored_topic, message_id = stored.get("topic"), stored.get("message")
    new_topic = stored_topic

    def refused(text, error, right=None, fails=True):
        text = f"{text}: the bot needs the right {right}" if right and error.status == 403 else f"{text}: {error.status}"
        out["warnings"].append(text)
        if fails:
            failed.append(text)

    where = f"/channels/{channel}"
    step = None
    try:
        current = discord_request("GET", where, step=True).get("topic") or ""
        script = GUIDE_TOPIC_OF.fullmatch(current)
        named = script.group(1) if script else None
        if current == topic:
            new_topic = topic       # ours, also without a stored one: a run can stop between the write and the entry
        elif current and current not in (stored_topic, *left) and named != guide_name(slug) and not force:
            if named:
                out.update(topic="kept", message="kept")
                out["warnings"].append(GUIDE_ANOTHER.format(slug))
                return out, failed, stored or None
            out["topic"] = "kept"
            out["warnings"].append(GUIDE_STAYS.format(slug))
        else:
            step = "PATCH"
            discord_request("PATCH", where, {"topic": topic}, step=True)
            out["topic"], new_topic = "written", topic
    except DiscordRefused as error:
        out["topic"] = "failed"
        # A bot without Manage Channels is a normal setup: that one warning is no failure of the command.
        right = step == "PATCH" and error.status == 403
        refused(f"the topic of the channel of {slug} was not set", error,
                "Manage Channels" if right else None, fails=not right)
        if step is None:
            # Without the topic, nobody knows whose channel it is. So no step writes there (contract 12.171).
            out["message"] = "kept"
            return out, failed, stored or None

    body = {"content": message, "allowed_mentions": {"parse": []}}
    found, unknown, gone = None, False, False
    others = []             # the messages of another bot, whose pin goes

    def read(wanted):
        """The message, or None when the channel does not have it."""
        try:
            return discord_request("GET", f"{where}/messages/{wanted}", step=True)
        except DiscordRefused as error:
            if error.status != 404:
                raise
        return None

    def post():
        made = str(discord_request("POST", f"{where}/messages", body, step=True)["id"])
        out["message"] = "posted"
        keep({"message": made, "topic": new_topic}, {"channel": channel, "message": made})
        return made

    def edit(wanted, current):
        if guide_without_time(current.get("content") or "") != guide_without_time(message):
            discord_request("PATCH", f"{where}/messages/{wanted}", body, step=True)
            out["message"] = "edited"

    def take_own():
        """Edit the own message of this channel and return (id, message). None when there is none for this bot.

        It is tried before a post, so that a bot never gets a second message (contract 12.199)."""
        mine = own.get("message") if own.get("channel") == channel else None
        again = read(mine) if mine and mine != message_id else None
        if again is None:
            return None
        try:
            edit(mine, again)
        except DiscordRefused as error:
            if error.status != 403:
                raise
            if again.get("pinned"):         # this machine has a new bot, so the message is of another one
                others.append(mine)
            return None
        return mine, again

    try:
        if message_id:
            try:
                found = read(message_id)
            except DiscordRefused:
                unknown = True      # it can be there, so no second one is posted
                raise
            if found is not None:
                try:
                    edit(message_id, found)
                except DiscordRefused as error:
                    if error.status != 403:
                        raise
                    # Only after the new message: after a failure, the stored id and its pin stay as they are.
                    taken = take_own() or (post(), None)
                    others.append(message_id)
                    message_id, found = taken
            else:
                gone = True         # until the own message is read and edited, the stored id stays
                taken = take_own()
                gone = False
                message_id, found = taken or (None, None)
        if message_id is None:
            message_id = post()
    except DiscordRefused as error:
        others.clear()
        out["message"] = "failed"
        refused(f"the message of {slug} was not posted", error)

    if message_id and not gone:
        try:
            if unknown or not (found or {}).get("pinned"):
                discord_request("PUT", f"{where}/messages/pins/{message_id}", step=True)
            out["pinned"] = True
        except DiscordRefused as error:
            refused(f"the message of {slug} was not pinned", error, "Pin Messages")

    # A text of another bot is about another machine, so its pin goes, and the message stays. Without the own pin,
    # the old one stays: else the channel has no pinned message (contract 12.199).
    for other in others if out["pinned"] else ():
        try:
            discord_request("DELETE", f"{where}/messages/pins/{other}", step=True)
        except DiscordRefused as error:
            if error.status != 404:         # what is gone needs nothing
                refused(f"the old pinned message {other} of {slug} is of another bot and stays pinned", error,
                        "Pin Messages", fails=False)

    guide = {"message": message_id, "topic": new_topic} if message_id or new_topic else None
    return out, failed, guide


def describe_project(home, slug, force=False, only_changed=False):
    """`discord describe` for one project: (output, the failures that give exit code 1, the entry).

    With `only_changed`, a message that has the stored text makes no call to Discord, and the result is None."""
    settings = load_settings(home)[1]
    with guide_lock(home):
        data = load_registry(home)
        entry = find(data, slug)
        need_owner(entry)
        channel = entry.get("discordChannel")
        if not channel:
            raise ProjectsError(f"{slug} has no Discord channel")
        need_pm_profile(home, settings)
        if not only_changed:
            discord_token()                     # before any call
        client = next((c.get("name") for c in data["clients"] if c.get("slug") == entry.get("client")), None)
        topic, message = guide_texts(entry["slug"], client or entry.get("client"),
                                     guide_case(home, settings, channel), issues_address(entry),
                                     guide_facts(home, settings, entry))
        mark = guide_mark(message)
        if only_changed:
            if (entry.get("discordGuide") or {}).get("hash") == mark:
                return None
            discord_token()

        def keep(guide, own=None):
            with registry_lock(home):
                data = load_registry(home)
                entry = find(data, slug)
                if entry.get("discordChannel") != channel:
                    return entry
                before = dict(entry)
                if guide:
                    entry["discordGuide"] = guide
                else:
                    entry.pop("discordGuide", None)
                if own:
                    entry["discordGuideOwn"] = own
                if entry != before:
                    write_json_atomic(registry_path(home), data)
                return entry

        # First the message that is left from an earlier binding, so that the channel has one pinned message. The new
        # topic takes the place of the old one: Discord allows few changes of a topic, so it is not emptied before.
        left, warnings, errors = [], [], []
        for record in left_records(data):
            if record["channel"] == channel:
                record, more, failures = take_away(home, record, old_message(channel))
                left.append(record)
                warnings += more
                errors += failures
        out, failed, guide = write_guide(channel, slug, topic, message, entry.get("discordGuide") or {},
                                         entry.get("discordGuideOwn") or {}, force, keep,
                                         [record["topic"] for record in left if record.get("topic")])
        # A message that failed keeps no mark, so the next `update --tell` tries it again. The channel of another
        # project keeps one: without a new text, no run asks Discord again. After a failed read of the topic, the
        # value stays as it is (contract 12.171).
        unread = out["topic"] == "failed" and out["message"] == "kept"
        if guide and out["message"] != "failed" and not unread:
            guide = dict(guide, hash=mark)
        elif not guide and out["message"] == "failed" and entry.get("discordGuide"):
            # The message is gone, and the new post failed. Without the key, no `update --tell` would try again.
            guide = {"message": None, "topic": None}
        entry = keep(guide)
        if out["topic"] != "failed":
            for record in left:
                if record.get("topic"):
                    settle_left(home, record, "topic")
        out["warnings"] = warnings + out["warnings"]
    return out, errors + failed, entry


def describe_changed(home):
    """Write each pinned message of this machine whose text has changed (contract 12.166).

    Returns `notDescribed`: [{"slug", "error"}]. Nothing here stops an update."""
    if is_uninstalled(home):        # an uninstalled machine says nothing more (contract 12.72)
        return []
    try:
        data = load_registry(home)
    except ProjectsError:           # `tell_channels` names it when it has a text to post
        return []
    failures = []
    for entry in data["projects"]:
        if owner_of(entry) != "local" or not entry.get("discordChannel") or not entry.get("discordGuide"):
            continue
        slug = entry.get("slug")
        try:
            done = describe_project(home, slug, only_changed=True)
        except (ProjectsError, http.client.HTTPException, OSError, ValueError) as error:
            failures.append({"slug": slug, "error": str(error)})
            continue
        if done and done[1]:
            failures.append({"slug": slug, "error": "; ".join(done[1])})
    return failures


def cmd_discord_describe(home, args):
    if not args.all:
        out, failed, _ = describe_project(home, args.slug, args.force)
        if failed:
            raise PartialFailure("; ".join(failed), out)
        return out
    data = load_registry(home)
    entries = [e for e in data["projects"] if e.get("discordChannel") and owner_of(e) == "local"]
    rows, warnings, failed = [], [], []
    # What is left in the channel of one of these projects is tried again when that project is described.
    described = {entry["discordChannel"] for entry in entries}
    with guide_lock(home):
        for record in left_records(load_registry(home)):
            channel = record["channel"]
            if channel not in described:
                _, more, errors = take_away(home, record, old_message(channel),
                                            f"an old topic of the channel {channel} was not emptied")
                warnings += more
                failed += errors
    # A missing token has the same text for each record.
    warnings, failed = list(dict.fromkeys(warnings)), list(dict.fromkeys(failed))
    for entry in entries:
        slug = entry["slug"]
        try:
            row, errors, _ = describe_project(home, slug, args.force)
        except ProjectsError as error:
            row = {"slug": slug, "topic": "failed", "message": "failed", "pinned": False, "warnings": [str(error)]}
            errors = [f"{slug}: {error}"]
        rows.append(row)
        failed += errors
    out = add_warnings({"projects": rows}, warnings)
    if failed:
        raise PartialFailure("; ".join(failed), out)
    return out


def describe_bound(home, out):
    """Describe the channel after `add` or `set` bound it. What stops that is a warning in `out`."""
    try:
        row, _, out["project"] = describe_project(home, out["project"]["slug"])
        return add_warnings(out, row["warnings"])
    except ProjectsError as error:
        return add_warnings(out, [str(error)])


# ---- the status message and the questions of a project channel (contract 12.167) -------------

STATUS_WAITS = "**Waits for you**"
CUT_LINE = "(cut)"
QUESTION_ANSWER_MAX = 1800      # so that a part of the question always stays below the answer
THREAD_NAME_MAX = 100


def cut_at_line(text, limit):
    """The text in at most `limit` UTF-16 code units. A cut one ends at the end of a line, then the line `(cut)`."""
    if discord_length(text) <= limit:
        return text
    room = limit - discord_length("\n" + CUT_LINE)
    head = discord_cut(text, room + 1)      # one more, so that a last line that fits as a whole stays
    head = head.rsplit("\n", 1)[0] if "\n" in head else discord_cut(head, room)
    return f"{head.rstrip()}\n{CUT_LINE}"


def status_message(text):
    """The status message: the part that waits for the operator first, so that a cut takes it last."""
    lines = text.split("\n")
    start = next((i for i, line in enumerate(lines) if line.rstrip() == STATUS_WAITS), None)
    if start is not None:
        end = next((i for i in range(start, len(lines)) if not lines[i].strip()), len(lines))
        parts = (lines[start:end], lines[:start], lines[end:])
        text = "\n\n".join(filter(None, ("\n".join(part).strip("\n") for part in parts)))
    return cut_at_line(text.strip(), GUIDE_MESSAGE_MAX)


def channel_project(home, slug):
    """The entry of a project of this machine that has a channel. The caller holds the guide lock."""
    entry = find(load_registry(home), slug)
    need_owner(entry)
    if not entry.get("discordChannel"):
        raise ProjectsError(f"{slug} has no Discord channel")
    return entry


def store_in_entry(home, slug, key, value):
    with registry_lock(home):
        data = load_registry(home)
        find(data, slug)[key] = value
        write_json_atomic(registry_path(home), data)


def file_text(args, what):
    # Each caller has a limit of its own in UTF-16 units. This one only stops a file that is no message.
    return read_text(args.file, what, 100000).strip()


def refused_right(error, right):
    return f"the bot needs the right {right}" if error.status == 403 else str(error.status)


def channel_is_taken(home, entry, also=None):
    """Whether the topic of the channel says that it belongs to another project (contract 12.93).

    The topic of the entry and a topic that is left from an earlier binding do not count. `also` is a second slug of
    the same project (12.175). Raises DiscordRefused."""
    channel = entry["discordChannel"]
    topic = discord_request("GET", f"/channels/{channel}", step=True).get("topic") or ""
    known = [(entry.get("discordGuide") or {}).get("topic"),
             *(record.get("topic") for record in left_records(load_registry(home)) if record["channel"] == channel)]
    script = GUIDE_TOPIC_OF.fullmatch(topic)
    own = {guide_name(slug) for slug in (entry["slug"], also) if slug}
    return bool(script) and script.group(1) not in own and topic not in known


def refuse_taken_channel(home, entry, failed):
    """Stop a command before its first write into the channel of another project. `failed` starts the line of a
    read that Discord refused."""
    try:
        taken = channel_is_taken(home, entry)
    except DiscordRefused as error:
        raise ProjectsError(f"{failed}: {refused_right(error, 'View Channel')}")
    if taken:
        raise ProjectsError(GUIDE_ANOTHER.format(entry["slug"]))


def look_before_binding(home, slug, channel, advice="", also=None):
    """Stop a new binding to a found channel that another project has taken, or that cannot be read.

    `advice` ends the line of a taken channel. `also` is a second slug of the same project."""
    name = channel["name"]
    try:
        taken = channel_is_taken(home, {"slug": slug, "discordChannel": channel["id"]}, also)
    except DiscordRefused as error:
        raise ProjectsError(f"the channel {name} was not read: {refused_right(error, 'View Channel')}")
    if taken:
        raise ProjectsError(f"the channel {name} says that it belongs to another project{advice}")


def cmd_discord_status(home, args):
    message = status_message(file_text(args, "state"))
    body = {"content": message, "allowed_mentions": {"parse": []}}
    with guide_lock(home):
        entry = channel_project(home, args.slug)
        where = f"/channels/{entry['discordChannel']}/messages"
        message_id, found, state = entry.get("discordStatus"), None, "unchanged"
        other = None                            # a stored message that another bot wrote
        discord_token()                         # before any call
        refuse_taken_channel(home, entry, f"the status message of {args.slug} was not written")
        right = "View Channel and Send Messages"
        try:
            if message_id:
                try:
                    found = discord_request("GET", f"{where}/{message_id}", step=True)
                except DiscordRefused as error:
                    if error.status != 404:     # it can be there, so no second one is posted
                        right = "Read Message History"
                        raise
            if found is not None and found.get("content") != message:
                try:
                    discord_request("PATCH", f"{where}/{message_id}", body, step=True)
                    state = "edited"
                except DiscordRefused as error:
                    if error.status != 403:
                        raise
                    # Only the author may edit the content of a message (contract 12.171).
                    other, found = message_id, None
            if found is None:
                message_id = str(discord_request("POST", where, body, step=True)["id"])
                store_in_entry(home, args.slug, "discordStatus", message_id)
                state = "posted"
        except DiscordRefused as error:
            raise ProjectsError(f"the status message of {args.slug} was not written: "
                                f"{refused_right(error, right)}")
    out = {"slug": args.slug, "message": message_id, "status": state}
    if other:
        out["warnings"] = [f"the status message {other} is of another bot and stays in the channel; "
                           "delete it by hand"]
    return out


def cmd_discord_ask(home, args):
    question = file_text(args, "question")
    content, mentions = question, {"parse": []}
    if args.mention is not None:
        if not CHANNEL.fullmatch(args.mention):
            raise ProjectsError(f"discord user id {args.mention!r} is not valid: a Discord user id is 17 to 20 digits")
        content, mentions["users"] = f"<@{args.mention}> {question}", [args.mention]
    if discord_length(content) > GUIDE_MESSAGE_MAX:
        raise ProjectsError(f"the question has {discord_length(content)} UTF-16 units; the limit is {GUIDE_MESSAGE_MAX}")
    name = discord_cut("Question: " + question.split("\n")[0].strip(), THREAD_NAME_MAX)
    with guide_lock(home):
        entry = channel_project(home, args.slug)
        where = f"/channels/{entry['discordChannel']}/messages"
        discord_token()
        refuse_taken_channel(home, entry, f"the question of {args.slug} was not posted")
        try:
            made = str(discord_request("POST", where, {"content": content, "allowed_mentions": mentions},
                                       step=True)["id"])
        except DiscordRefused as error:
            raise ProjectsError(f"the question of {args.slug} was not posted: "
                                f"{refused_right(error, 'View Channel and Send Messages')}")
        # Before the thread, so that a run that ends in the next step loses no id.
        store_in_entry(home, args.slug, "discordQuestions", [*(entry.get("discordQuestions") or []), made])
        out = {"slug": args.slug, "message": made, "thread": None}
        try:
            out["thread"] = str(discord_request("POST", f"{where}/{made}/threads", {"name": name}, step=True)["id"])
        except DiscordRefused as error:
            out["warnings"] = [f"the thread of the question of {args.slug} was not made: "
                               f"{refused_right(error, 'Create Public Threads')}"]
    return out


def cmd_discord_answered(home, args):
    answer = file_text(args, "answer")
    if discord_length(answer) > QUESTION_ANSWER_MAX:
        raise ProjectsError(f"the answer has {discord_length(answer)} UTF-16 units; the limit is {QUESTION_ANSWER_MAX}")
    head = f"**Answered:** {answer}\n\n"
    with guide_lock(home):
        entry = channel_project(home, args.slug)
        questions = entry.get("discordQuestions") or []
        if args.message not in questions:
            raise ProjectsError(f"{args.slug} has no open question with the id {args.message}")
        where = f"/channels/{entry['discordChannel']}/messages/{args.message}"
        discord_token()
        refuse_taken_channel(home, entry, f"the question of {args.slug} was not marked as answered")
        right = "Read Message History"
        warnings = []
        try:
            question = discord_request("GET", where, step=True)["content"]
            # A run that ended after the edit left the id in the entry. The answer is not put there twice.
            if not question.startswith(head):
                content = head + cut_at_line(question, GUIDE_MESSAGE_MAX - discord_length(head))
                right = "View Channel and Send Messages"
                try:
                    discord_request("PATCH", where, {"content": content, "allowed_mentions": {"parse": []}}, step=True)
                except DiscordRefused as error:
                    if error.status != 403:
                        raise
                    # Only the author may edit the content of a message (contract 12.171).
                    warnings = [f"the question {args.message} is of another bot and was not marked; "
                                "the answer is on the issue"]
        except DiscordRefused as error:
            raise ProjectsError(f"the question of {args.slug} was not marked as answered: "
                                f"{refused_right(error, right)}")
        store_in_entry(home, args.slug, "discordQuestions", [q for q in questions if q != args.message])
    out = {"slug": args.slug, "message": args.message}
    return add_warnings(out, warnings)


# ---- the first message of a new project, and who has the project (contract 12.168) -----------

FIRST_MESSAGE = ("**This project starts here.** I am the PM of {project}. Its questions and its build updates come into "
                 "this channel, and into no other one.\n"
                 "To start, {say}: {step}")
FIRST_RESTART = "\nI answer after the next restart of the gateway of this machine."
NO_CHANNEL = ("{slug} has no Discord channel: {reason}. Add one later: projects.py set --slug {slug} "
              "--discord-channel <channel id>")
# This machine refuses `set` after the transfer, so the warning names the machine that takes the project.
NO_CHANNEL_THERE = ("{slug} has no Discord channel: {reason}. Add one later on machine '{machine}': projects.py set "
                    "--slug {slug} --discord-channel <channel id>")


def next_steps(entry):
    """What a person writes to the PM next: one text, or the two choices for a spec that waits.

    The rule follows `nextStepKind` of the Projects page (desktop/plugin.js), with two differences. For a project
    that is configured, this gives `Work the issues.` and the page shows no step. For a repository with code and
    without a spec, the page names the skill and this gives `Plan this project.`
    """
    state = project_state(entry)
    if state["planning"] and state["planning"]["stage"] != "approved":
        return ["Go on with the plan."]
    if not state["configured"] and not state["spec"]:
        return ["Plan this project."]
    if not state["configured"] and state["specStatus"] not in (None, "", "approved"):
        return ["The spec is approved.", "Revise the spec: <what>"]
    return ["Work the issues."]


def waits_for_first(entry):
    """Whether the channel of this project still has to get its first message. `finish_add` stores null for that."""
    return bool(entry.get("discordChannel")) and "discordFirst" in entry and not entry["discordFirst"]


def post_first(home, slug, restart, again):
    """Post the first message once, and store its id. Returns (the warnings, the entry).

    This machine posts it for a project of another machine too, because it made the channel. `again` says that an earlier
    run stopped. It can have posted the message without storing the id, so the channel is read first.
    """
    with guide_lock(home):
        entry = find(load_registry(home), slug)
        if not waits_for_first(entry):          # another run was faster
            return [], entry
        channel = entry["discordChannel"]
        right = "View Channel"
        try:
            if channel_is_taken(home, entry):       # maybe a project of another client
                machine = owner_of(entry)
                return [GUIDE_ANOTHER.format(slug) if machine == "local" else
                        GUIDE_ANOTHER_THERE.format(slug, machine)], entry
            settings = load_settings(home)[1]
            # The channel of a project of another machine is bound there. Only the setting here is known.
            named = (guide_case(home, settings, channel) == "named" if owner_of(entry) == "local"
                     else not settings["discord"]["freeResponse"])
            text = FIRST_MESSAGE.format(project=guide_name(slug), say="name me here and write" if named else
                                        "write here", step=" or ".join(f"`{step}`" for step in next_steps(entry)))
            right = "Read Message History"
            there = discord_request("GET", f"/channels/{channel}/messages?limit=100", step=True) if again else []
            right = "View Channel and Send Messages"
            made = next((m for m in there if m["content"].startswith(text.split("\n")[0])), None) or discord_request(
                "POST", f"/channels/{channel}/messages",
                {"content": text + (FIRST_RESTART if restart else ""), "allowed_mentions": {"parse": []}}, step=True)
        except DiscordRefused as error:
            return [f"the first message of {slug} was not posted: {refused_right(error, right)}"], entry
        except ProjectsError as error:          # no token
            return [str(error)], entry
        with registry_lock(home):
            data = load_registry(home)
            entry = find(data, slug)
            if entry.get("discordChannel") == channel:
                entry["discordFirst"] = str(made["id"])
                write_json_atomic(registry_path(home), data)
        return [], entry


def start_project(home, out, restart, again=False):
    """Bring the channel of a new project up to date, and put `handedOver` into its output `out`.

    `restart` says that the gateway of the owner has to read the new route first, and `again` that an earlier run stopped.
    """
    entry = out["project"]
    if entry.get("discordChannel") and owner_of(entry) == "local":      # else the other machine has described it
        describe_bound(home, out)
    if waits_for_first(out["project"]):
        warnings, out["project"] = post_first(home, entry["slug"], restart, again)
        said = out.get("warnings", [])
        add_warnings(out, [text for text in warnings if not any(other.endswith(text) for other in said)])
    entry = out["project"]
    state = ("has no channel" if not entry.get("discordChannel") else
             "waits for a restart of the gateway" if restart else "waits for the first message")
    out["handedOver"] = {"slug": entry["slug"], "machine": owner_of(entry), "board": entry["board"],
                         "channel": entry.get("discordChannel"),
                         "pm": {"state": state, "step": " or ".join(next_steps(entry))}}
    return out


# What a project leaves behind in a channel is in the list `discordLeft` of the registry until Discord has taken it
# away: {"channel", "message", "topic"}, and null for a part that is done (contract 12.88). It names no project.

def left_records(data):
    return [record for record in data.get("discordLeft") or [] if isinstance(record, dict) and record.get("channel")]


def note_left(data, channel, guide):
    """Put the message and the topic of a channel that a project leaves into the list. Returns the record or None.

    The caller writes the registry before the first call to Discord, so a failure or an end of the run loses nothing.
    """
    if not channel or not guide or not (guide.get("message") or guide.get("topic")):
        return None
    record = {"channel": channel, "message": guide.get("message"), "topic": guide.get("topic")}
    data["discordLeft"] = [*(data.get("discordLeft") or []), record]
    return record


def settle_left(home, record, *done):
    """Take the parts `message` and `topic` that are done out of a record. A record without a part leaves the list."""
    if not done:
        return record
    rest = {**record, **{part: None for part in done}}
    with registry_lock(home):
        data = load_registry(home)
        records = data.get("discordLeft") or []
        if record in records:
            at = records.index(record)
            records[at:at + 1] = [rest] if rest.get("message") or rest.get("topic") else []
            if not records:
                del data["discordLeft"]
            write_json_atomic(registry_path(home), data)
    return rest


def take_away(home, record, message_text, topic_text=None):
    """Unpin the message of a record, and empty its topic when it is still there. The message stays in the channel.

    Without `topic_text` the topic is left alone. Returns (what is left of the record, the warnings, the ones of
    them that are a failure of `describe`). The caller holds the guide lock.
    """
    channel, warnings, failed, done = record["channel"], [], [], []

    def unpin():
        discord_request("DELETE", f"/channels/{channel}/messages/pins/{record['message']}", step=True)

    def empty():
        if discord_request("GET", f"/channels/{channel}", step=True).get("topic") == record["topic"]:
            discord_request("PATCH", f"/channels/{channel}", {"topic": ""}, step=True)

    try:
        for part, text, right, call in (("message", message_text, "Pin Messages", unpin),
                                        ("topic", topic_text, "Manage Channels", empty)):
            if not text or not record.get(part):
                continue
            try:
                call()
            except DiscordRefused as error:
                if error.status != 404:         # what is gone needs nothing
                    warnings.append(f"{text}: the bot needs the right {right}" if error.status == 403
                                    else f"{text}: {error.status}")
                    # A bot without Manage Channels is a normal setup, as in write_guide.
                    failed += warnings[-1:] if part == "message" or error.status != 403 else []
                    continue
            done.append(part)
    except ProjectsError as error:              # no token
        warnings.append(str(error))
        failed.append(str(error))
    return settle_left(home, record, *done), warnings, failed


def retire_guide(home, slug, record):
    """Take away what the project leaves in its channel. Returns the warnings."""
    if not record:
        return []
    return take_away(home, record, f"the message of {slug} was not unpinned",
                     f"the topic of the channel of {slug} was not emptied")[1]


def old_message(channel):
    """The start of a warning. It names no project: the one that left the message can be of another client."""
    return f"an old message in the channel {channel} was not unpinned"


# ---- clients --------------------------------------------------------------------------------

def check_client_fields(args, client):
    """Apply the options of `client add|set` to the entry (`none` clears a field)."""
    if args.name is not None:
        client["name"] = client["slug"] if args.name == "none" else _text(80, "name")(args.name)
    for attr, key, check in (("github_owner", "githubOwner", _pattern(GITHUB_LOGIN, "github owner", "a GitHub user or organisation name")),
                             ("discord_category", "discordCategory", check_channel),
                             ("data_dir", "dataDir", _text(500, "data dir"))):
        value = getattr(args, attr)
        if value is not None:
            client[key] = None if value == "none" else check(value)


def client_view(data, client):
    count = sum(1 for p in data["projects"] if p.get("client") == client["slug"])
    return {**client, "projects": count}


def cmd_client_list(home, args):
    data = load_registry(home)
    return {"clients": [client_view(data, c) for c in data["clients"]]}


def cmd_client_add(home, args):
    slug = check_name(args.slug, "client")
    with registry_lock(home):
        data = load_registry(home)
        if any(c.get("slug") == slug for c in data["clients"]):
            raise ProjectsError(f"client {slug!r} already exists")
        client = new_client(slug)
        check_client_fields(args, client)
        data["clients"].append(client)
        write_json_atomic(registry_path(home), data)
    return {"client": client_view(data, client)}


def cmd_client_set(home, args):
    if all(getattr(args, a) is None for a in ("name", "github_owner", "discord_category", "data_dir")):
        raise ProjectsError("nothing to change: give --name, --github-owner, --discord-category or --data-dir")
    with registry_lock(home):
        data = load_registry(home)
        client = find_client(data, check_name(args.slug, "client"))
        check_client_fields(args, client)
        write_json_atomic(registry_path(home), data)
    out = {"client": client_view(data, client)}
    if args.name is None:
        return out
    warnings = []
    for entry in data["projects"]:              # the topic of a channel has the name of the client
        if entry.get("client") == client["slug"] and entry.get("discordChannel") and owner_of(entry) == "local":
            try:
                warnings += describe_project(home, entry["slug"])[0]["warnings"]
            except ProjectsError as error:
                warnings.append(str(error))
    return add_warnings(out, list(dict.fromkeys(warnings)))     # a missing token has the same text for each project


def cmd_client_remove(home, args):
    with registry_lock(home):
        data = load_registry(home)
        client = find_client(data, check_name(args.slug, "client"))
        users = [p.get("slug") for p in data["projects"] if p.get("client") == client["slug"]]
        if users:
            raise ProjectsError(f"client {client['slug']!r} is still used by project {users[0]!r}"
                                + (f" and {len(users) - 1} more" if len(users) > 1 else ""))
        idea_users = [i.get("slug") for i in ideas_of(data) if i.get("client") == client["slug"]]
        if idea_users:
            raise ProjectsError(f"client {client['slug']!r} is still used by idea {idea_users[0]!r}"
                                + (f" and {len(idea_users) - 1} more" if len(idea_users) > 1 else ""))
        data["clients"] = [c for c in data["clients"] if c is not client]
        write_json_atomic(registry_path(home), data)
    return {"removed": client["slug"]}


# ---- spec review (contract 11.7) ------------------------------------------------------------
# Reads <clone>/docs/specs (the package of `project-planner`, rendered by render-spec.py) and writes
# one file there, review-comments.md, in the format render-spec.py's parser reads. Nothing here runs a
# script of the repository, commits or pushes. Every path is opened one segment at a time with
# O_NOFOLLOW from the clone, so a link at any level is refused and a swap between check and use cannot
# lead out of the folder.

SPEC_MAX_FILE = 8 * 1024 * 1024         # one file read or served
SPEC_MAX_INLINE = 12 * 1024 * 1024      # all assets inlined into one served page
SPEC_NAV = "ifp-spec-nav"
SPEC_STALE_SLACK = 2.0                  # render-spec.py stamps spec.md a few milliseconds after the pages
SPEC_TEXT_MAX = 8000
SPEC_REVIEW = "review-comments.md"
SPEC_OWNED_FILE = "spec-comments.json"  # in <home>/issue-flow/: which comments this tool added
SPEC_PAGE_ID = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]*$")
SPEC_IMAGES = {".png": "image/png", ".jpg": "image/jpeg", ".jpeg": "image/jpeg", ".gif": "image/gif",
               ".webp": "image/webp", ".svg": "image/svg+xml", ".ico": "image/x-icon", ".bmp": "image/bmp",
               ".avif": "image/avif"}
SPEC_HIDE_LAYER = ('<style id="ifp-spec-hide-review">#rv-drawer,#rv-toggle,.rv-add,.rv-comment'
                   "{display:none !important}body.rv-open .layout{padding-right:0 !important}</style>\n")
# A link to a section of the same page ("#id") is a navigation, and the sandboxed frame refuses it.
# This handler scrolls to the section instead. Links to other pages (data-ifp-path) are not touched.
SPEC_ANCHORS = ('<script id="ifp-spec-anchors">document.addEventListener(\'click\',function(e){var a=e.target&&e.target.closest?e.target.closest(\'a[href^="#"]\'):null;if(!a||a.hasAttribute(\'data-ifp-path\'))return;e.preventDefault();var id=a.getAttribute(\'href\').slice(1);try{id=decodeURIComponent(id)}catch(x){}var t=id?(document.getElementById(id)||document.getElementsByName(id)[0]):null;if(t&&t.scrollIntoView)t.scrollIntoView();else if(!id)window.scrollTo(0,0);},true);</script>\n')


class SpecMissing(ProjectsError):
    pass


def spec_parts(rel):
    """The segments of a path relative to docs/specs, or ProjectsError for one that is not acceptable."""
    if not isinstance(rel, str) or not rel or len(rel) > 400 or re.search(r"[\x00-\x1f\x7f\\]", rel):
        raise ProjectsError(f"spec path {rel!r} is not valid: give a path inside docs/specs with / as separator")
    if rel.startswith("/"):
        raise ProjectsError(f"spec path {rel!r} is not valid: it is absolute")
    parts = rel.split("/")
    if ".." in parts:
        raise ProjectsError(f"spec path {rel!r} is not valid: it has a parent segment (..)")
    parts = [p for p in parts if p not in ("", ".")]
    if not parts:
        raise ProjectsError(f"spec path {rel!r} is not valid: it names no file")
    return parts


def _spec_step(fd, name, directory, shown):
    flags = os.O_RDONLY | os.O_NOFOLLOW | os.O_CLOEXEC | (os.O_DIRECTORY if directory else os.O_NONBLOCK)
    try:
        return os.open(name, flags, dir_fd=fd)
    except OSError as error:
        try:
            info = os.stat(name, dir_fd=fd, follow_symlinks=False)
        except OSError:
            info = None
        if info is None:
            raise SpecMissing(f"no such file in docs/specs: {shown}")
        if stat.S_ISLNK(info.st_mode):
            raise ProjectsError(f"spec path {shown!r} is not valid: {name!r} is a symbolic link")
        if directory and not stat.S_ISDIR(info.st_mode):
            raise ProjectsError(f"spec path {shown!r} is not valid: {name!r} is not a directory")
        raise ProjectsError(f"spec path {shown!r} is not valid: cannot open {name!r}: {error.strerror}")


def spec_open(entry, parts, directory=False):
    """A file descriptor of docs/specs/<parts> (a directory with `directory`); the caller closes it."""
    root = entry.get("path")
    shown = "/".join(parts)
    try:
        fd = os.open(root, os.O_RDONLY | os.O_DIRECTORY | os.O_CLOEXEC) if root else None
    except OSError:
        fd = None
    if fd is None:
        raise SpecMissing(f"no such file in docs/specs: {shown} (the clone {root} cannot be opened)")
    names = ["docs", "specs", *parts]
    try:
        for index, name in enumerate(names):
            nxt = _spec_step(fd, name, directory or index < len(names) - 1, shown)
            os.close(fd)
            fd = nxt
        return fd
    except BaseException:
        os.close(fd)
        raise


def spec_read(entry, rel, limit=SPEC_MAX_FILE):
    """(bytes, stat) of one regular file of docs/specs, at most `limit` bytes. `rel` is a path, or its segments."""
    parts = rel if isinstance(rel, list) else spec_parts(rel)
    fd = spec_open(entry, parts)
    try:
        info = os.fstat(fd)
        if not stat.S_ISREG(info.st_mode):
            raise ProjectsError(f"spec path {rel!r} is not valid: it is not a regular file")
        if info.st_size > limit:
            raise ProjectsError(f"spec path {rel!r} is not valid: larger than {limit // (1024 * 1024)} MiB")
        with os.fdopen(os.dup(fd), "rb") as handle:
            data = handle.read(limit + 1)
        if len(data) > limit:
            raise ProjectsError(f"spec path {rel!r} is not valid: larger than {limit // (1024 * 1024)} MiB")
        return data, info
    finally:
        os.close(fd)


def spec_mtime(entry, rel):
    """The modification time of a regular file of docs/specs, or None when it is missing or refused."""
    try:
        fd = spec_open(entry, spec_parts(rel))
    except ProjectsError:
        return None
    try:
        info = os.fstat(fd)
        return info.st_mtime if stat.S_ISREG(info.st_mode) else None
    finally:
        os.close(fd)


# -- the package: pages, headings, freshness ---------------------------------------------------

def spec_front_matter(text):
    """Same parser as split_front_matter in render-spec.py: (dict, body)."""
    if not text.startswith("---"):
        return {}, text
    end = text.find("\n---", 3)
    if end == -1:
        return {}, text
    raw, body = text[3:end], text[end + 4:]
    meta, current_list = {}, None
    for line in raw.splitlines():
        stripped = line.split("#", 1)[0].rstrip()
        if not stripped.strip():
            continue
        item = re.match(r"\s+-\s*(.*)$", stripped)
        if item and current_list is not None:
            entry = item.group(1)
            kv = re.match(r"(\w[\w-]*):\s*(.*)$", entry)
            meta[current_list].append({kv.group(1): kv.group(2)} if kv else entry)
            continue
        cont = re.match(r"\s+(\w[\w-]*):\s*(.*)$", stripped)
        if cont and current_list is not None and meta[current_list]:
            last = meta[current_list][-1]
            if isinstance(last, dict):
                last[cont.group(1)] = cont.group(2)
            continue
        kv = re.match(r"(\w[\w-]*):\s*(.*)$", stripped)
        if kv:
            key, value = kv.group(1), kv.group(2)
            if value in ("", "[]"):
                meta[key] = []
                current_list = key if value == "" else None
            else:
                meta[key] = value.strip("\"'")
                current_list = None
    return meta, body


def spec_slugify(text):
    return re.sub(r"[^a-z0-9]+", "-", text.lower()).strip("-")


def spec_plain(text):
    """A heading's text without the inline markup render-spec.py turns into tags."""
    text = re.sub(r"`([^`]+)`", r"\1", text)
    text = re.sub(r"\*\*([^*]+)\*\*", r"\1", text)
    text = re.sub(r"(?<!\*)\*([^*\s][^*]*)\*(?!\*)", r"\1", text)
    return re.sub(r"\[([^\]]+)\]\(([^)\s]+)\)", r"\1", text).strip()


def spec_sections(body, prefix, demote, page_title):
    """[{id, title}] of the headings the review layer of a rendered page can attach a comment to.

    The ids are the ones render-spec.py gives its headings: `md_to_html` writes `<hN id="PREFIX + slugify(text)">`
    for every `#`-heading outside a code fence (N = hashes + `demote`, at most 6; PREFIX is empty on the index and
    `<id>-` on a feature or page), and the layer's own script sets `page-title` on the first h1 of <main>. The
    layer lists h1 to h4 that have an id; the first of two equal ids is the one `getElementById` finds."""
    out = [{"id": "page-title", "title": page_title}]
    seen = {"page-title"}
    lines = body.splitlines()
    i = 0
    while i < len(lines):
        line = lines[i]
        if re.match(r"```(\w*)\s*$", line):
            i += 1
            while i < len(lines) and not lines[i].startswith("```"):
                i += 1
            i += 1
            continue
        heading = re.match(r"(#{1,6})\s+(.*)$", line)
        if heading:
            text = heading.group(2).strip()
            sid = prefix + spec_slugify(text)
            if min(6, len(heading.group(1)) + demote) <= 4 and sid and sid not in seen:
                seen.add(sid)
                out.append({"id": sid, "title": spec_plain(text) or sid})
        i += 1
    return out


def _text_of(value, default):
    return value if isinstance(value, str) and value.strip() else default


def spec_entries(entry, meta, key, demote, warnings, mtimes):
    """The features or pages listed in the front matter, as render-spec.py's load_entries reads them."""
    out = []
    items = meta.get(key, [])
    for item in items if isinstance(items, list) else []:
        rel = item.get("file") if isinstance(item, dict) else None
        if not rel:
            continue
        try:
            data, info = spec_read(entry, rel)
        except SpecMissing:
            warnings.append(f"{key}: {rel} does not exist; skipped")
            continue
        except ProjectsError as error:
            warnings.append(f"{key}: {rel} skipped: {error}")
            continue
        mtimes.append(info.st_mtime)
        emeta, body = spec_front_matter(data.decode("utf-8", "replace"))
        eid = emeta.get("id") or item.get("id") or re.sub(
            r"[^a-z0-9-]+", "-", os.path.basename(rel).rsplit(".", 1)[0].lower())
        if not isinstance(eid, str):
            warnings.append(f"{key}: {rel} has an id that is not text; skipped")
            continue
        out.append((eid, rel, emeta, body))
    return out


def spec_load(entry):
    """The package of a project, or None without docs/specs/spec.md: front matter, pages with their
    sections, the markdown files' modification times, warnings."""
    try:
        data, info = spec_read(entry, "spec.md")
    except SpecMissing:
        return None
    warnings, mtimes = [], [info.st_mtime]
    meta, body = spec_front_matter(data.decode("utf-8", "replace"))
    name = _text_of(meta.get("name"), None)
    shown = name or "Project spec"
    pages = [{"path": "spec.html", "id": "index", "title": shown, "kind": "index",
              "sections": spec_sections(body, "", 0, shown)}]
    taken = {"index"}
    # the index, then the features, then the supplement pages (the order of the page list)
    for kind, key, demote, id_key, label in (("feature", "features", 1, "feature", "Feature: {}"),
                                              ("page", "pages", 0, "title", "{}")):
        for eid, rel, emeta, ebody in spec_entries(entry, meta, key, demote, warnings, mtimes):
            page_id = f"{kind}-{eid}"
            if page_id in taken:
                warnings.append(f"{key}: {rel} repeats the id {eid}; skipped")
                continue
            taken.add(page_id)
            title = _text_of(emeta.get(id_key), eid)
            pages.append({"path": f"html/{page_id}.html", "id": page_id, "kind": kind, "title": title,
                          "sections": spec_sections(ebody, eid + "-", demote, label.format(title))})
    for page in pages:
        page["rendered"] = spec_mtime(entry, page["path"]) is not None
    for mockup in spec_mockups(entry):
        pages.append({"path": f"mockups/{mockup}", "id": None, "title": mockup, "kind": "mockup",
                      "sections": [], "rendered": True})
    return {"meta": meta, "title": name, "status": _text_of(meta.get("status"), None), "pages": pages,
            "mtimes": mtimes, "warnings": warnings}


def spec_mockups(entry):
    try:
        fd = spec_open(entry, ["mockups"], directory=True)
    except ProjectsError:
        return []
    try:
        with os.scandir(fd) as scan:
            return sorted(e.name for e in scan if e.name.endswith(".html") and e.is_file(follow_symlinks=False))
    finally:
        os.close(fd)


def spec_stale(entry, package):
    """True when the rendered site is older than the markdown. render-spec.py writes spec.md (the
    `html_generated` stamp) a few milliseconds after the pages, so a markdown file counts as newer only
    by more than SPEC_STALE_SLACK seconds after the newest rendered page; a listed page that was never
    rendered counts too."""
    pages = [p for p in package["pages"] if p["kind"] != "mockup"]
    if not pages[0]["rendered"]:
        return False
    if not all(p["rendered"] for p in pages):
        return True
    newest = max(spec_mtime(entry, p["path"]) for p in pages)
    return any(m > newest + SPEC_STALE_SLACK for m in package["mtimes"])


# -- review-comments.md ------------------------------------------------------------------------

def parse_review(text):
    """The comments of review-comments.md as `load_review_comments` of render-spec.py reads them (same
    rules, tolerant: a `##` heading of another shape is a comment on the index), each with `start` and
    `end`, the character span of its block in `text`."""
    comments, current, position = [], None, 0
    for raw, line in zip(text.splitlines(True), text.splitlines()):
        start, position = position, position + len(raw)
        head = re.match(r"##\s*\[([^\]]+)\]\s*(\S*)\s*$", line)
        if head or line.startswith("## "):
            if current:
                current["end"] = start
                comments.append(current)
            current = ({"page": head.group(1).strip(), "section": head.group(2).strip(), "body": []} if head
                       else {"page": "index", "section": "", "body": [line[3:].strip()]})
            current.update(status="open", date="", start=start)
            continue
        if current is None:
            continue
        meta = re.match(r"(status|date):\s*(.*)$", line.strip())
        if meta and not current["body"]:
            current[meta.group(1)] = meta.group(2).strip()
            continue
        current["body"].append(line)
    if current:
        current["end"] = len(text)
        comments.append(current)
    for c in comments:
        c["body"] = "\n".join(c["body"]).strip()
    return [c for c in comments if c["body"]]


def spec_review_text(entry):
    """(bytes or None, text or None) of review-comments.md; ProjectsError when it cannot be read as text."""
    try:
        data, _ = spec_read(entry, SPEC_REVIEW)
    except SpecMissing:
        return None, None
    except ProjectsError as error:
        raise ProjectsError(f"{SPEC_REVIEW} cannot be read ({error}); it is not rewritten")
    try:
        text = data.decode("utf-8")
    except UnicodeDecodeError:
        raise ProjectsError(f"{SPEC_REVIEW} is not UTF-8 text; it is not rewritten")
    if "\x00" in text:
        raise ProjectsError(f"{SPEC_REVIEW} holds NUL characters and cannot be parsed; it is not rewritten")
    return data, text


def comment_ids(comments):
    """Each comment gets an id from its page, section, date and text (a repeat gets -2, -3 ...): the status
    is not part of it, so the PM resolving a comment keeps its id."""
    seen = {}
    for c in comments:
        base = "c-" + hashlib.sha1("\n".join((c["page"], c["section"], c["date"], c["body"])).encode("utf-8")).hexdigest()[:10]
        seen[base] = seen.get(base, 0) + 1
        c["id"] = base if seen[base] == 1 else f"{base}-{seen[base]}"
    return comments


def owned_path(home):
    return home / "issue-flow" / SPEC_OWNED_FILE


def load_owned(home, strict):
    """{slug: {comment id: {"author", "added"}}}: the comments this tool added. An unreadable file is
    empty for a read and an error for a write."""
    path = owned_path(home)
    if not path.exists():
        return {}
    try:
        data = read_json_object(path, "spec comments file")
        owned = data.get("projects", {})
        if not isinstance(owned, dict):
            raise ProjectsError(f"spec comments file {path}: 'projects' must be an object")
        return owned
    except ProjectsError:
        if strict:
            raise
        return {}


def save_owned(home, owned):
    write_json_atomic(owned_path(home), {"version": 1, "projects": owned})


def comment_view(c, owned):
    mine = owned.get(c["id"])
    view = {"id": c["id"], "page": c["page"], "section": c["section"],
            "status": "resolved" if c["status"] == "resolved" else "open", "date": c["date"], "body": c["body"],
            "removable": bool(mine) and c["status"] != "resolved"}
    if mine and mine.get("author"):
        view["author"] = mine["author"]
    return view


def spec_write(entry, name, data, previous):
    """Replace docs/specs/<name> atomically (a temporary file beside it, fsync, rename). `previous` is what
    was read earlier (None: the file was not there); a file that differs now is left alone."""
    dir_fd = _spec_dir(entry)
    try:
        try:
            current = spec_read(entry, name)[0]
        except SpecMissing:
            current = None
        if current != previous:
            raise ProjectsError(f"{name} changed while it was being written; nothing was written, try again")
        mode = 0o644
        if current is not None:
            mode = os.stat(name, dir_fd=dir_fd, follow_symlinks=False).st_mode & 0o777
        tmp = f".{name}.{os.getpid()}.{os.urandom(4).hex()}.tmp"
        out = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW | os.O_CLOEXEC, mode, dir_fd=dir_fd)
        try:
            with os.fdopen(out, "wb") as handle:
                handle.write(data)
                handle.flush()
                os.fsync(handle.fileno())
            os.chmod(tmp, mode, dir_fd=dir_fd)
            os.rename(tmp, name, src_dir_fd=dir_fd, dst_dir_fd=dir_fd)
        except BaseException:
            try:
                os.unlink(tmp, dir_fd=dir_fd)
            except OSError:
                pass
            raise
    finally:
        os.close(dir_fd)


def _spec_dir(entry):
    """A descriptor of docs/specs itself (reached without a link)."""
    root = entry.get("path")
    try:
        fd = os.open(root, os.O_RDONLY | os.O_DIRECTORY | os.O_CLOEXEC)
    except (OSError, TypeError):
        raise SpecMissing(f"the clone {root} cannot be opened")
    try:
        for name in ("docs", "specs"):
            nxt = _spec_step(fd, name, True, f"docs/{name}" if name == "specs" else name)
            os.close(fd)
            fd = nxt
        return fd
    except BaseException:
        os.close(fd)
        raise


# -- commands ----------------------------------------------------------------------------------

def spec_entry(home, slug, idea=False):
    """The registry entry whose `path` holds docs/specs: a project, or with `idea` an idea (its planning folder;
    contract 12.12). `specKey` names its comments in the spec comments file; an idea slug may equal a project slug."""
    data = load_registry(home)
    if idea:
        return dict(find_idea(data, check_name(slug, "slug")), specKey=f"idea:{slug}", specKind="idea")
    return find(data, slug)


def spec_key(entry):
    return entry.get("specKey") or entry["slug"]


def spec_state(home, entry):
    """The whole `spec show` answer."""
    none = {"exists": False, "status": None, "title": None, "rendered": False, "stale": False,
            "pages": [], "comments": [], "open": 0, "commentsError": None, "warnings": []}
    try:
        package = spec_load(entry)
    except ProjectsError as error:          # a link or an oversized spec.md: no spec to show, and why
        return dict(none, warnings=[f"docs/specs/spec.md cannot be used: {error}"])
    if package is None:
        return none
    comments, error = [], None
    try:
        _, text = spec_review_text(entry)
        if text is not None:
            owned = load_owned(home, strict=False).get(spec_key(entry), {})
            comments = [comment_view(c, owned) for c in comment_ids(parse_review(text))]
    except ProjectsError as problem:
        error = str(problem)
    pages = [{k: v for k, v in p.items()} for p in package["pages"]]
    return {"exists": True, "status": package["status"], "title": package["title"],
            "rendered": pages[0]["rendered"], "stale": spec_stale(entry, package), "pages": pages,
            "comments": comments, "open": sum(c["status"] == "open" for c in comments),
            "commentsError": error, "warnings": package["warnings"]}


def cmd_spec_show(home, args):
    return spec_state(home, spec_entry(home, args.slug, args.idea))


# The page: one rendered file as a document that stands alone.

def _attributes(raw):
    """[(name, value, start, end)] of the attributes of a start tag's text; each span includes the
    whitespace before the attribute."""
    match = re.match(r"<[A-Za-z][^\s/>]*", raw)
    found, position = [], match.end() if match else 0
    pattern = re.compile(r"""\s+([^\s"'<>/=]+)(?:\s*=\s*("[^"]*"|'[^']*'|[^\s"'=<>`]+))?""")
    while True:
        item = pattern.match(raw, position)
        if not item:
            return found
        value = item.group(2) or ""
        if value[:1] in ("'", '"'):
            value = value[1:-1]
        found.append((item.group(1).lower(), htmllib.unescape(value), item.start(), item.end()))
        position = item.end()


def _attribute(attrs, name):
    for item in attrs:
        if item[0] == name:
            return item
    return None


def _inside(doc_path, reference):
    """The path in the package a relative reference of the document at `doc_path` points to, or None
    for an absolute path, a URL with a scheme, a `#fragment`, a path that leaves the package, a directory."""
    ref = reference.strip()
    if (not ref or ref.startswith(("#", "/", "\\")) or re.match(r"[A-Za-z][A-Za-z0-9+.-]*:", ref)
            or re.search(r"[\x00-\x1f]", ref)):
        return None
    path = re.split(r"[?#]", ref, maxsplit=1)[0]
    if not path or path.endswith("/"):
        return None
    path = unquote(path)
    if "\\" in path or "\x00" in path:
        return None
    joined = posixpath.normpath(posixpath.join(posixpath.dirname(doc_path), path))
    if joined in (".", "..") or joined.startswith("../") or joined.startswith("/"):
        return None
    return joined


class _SpecScan(HTMLParser):
    """Finds the elements `spec_document` changes, with their exact character offsets."""

    def __init__(self, text):
        super().__init__(convert_charrefs=False)
        self.text = text
        self.starts = [0] + [m.end() for m in re.finditer("\n", text)]
        self.tags = []              # (start, end, name, raw) of a, img, link
        self.scripts = []           # (start, content start, content end, end, raw)
        self.head_close = self.head_open = self.html_open = self.doctype = None
        self._script = None

    def here(self):
        line, column = self.getpos()
        return self.starts[line - 1] + column

    def handle_decl(self, decl):
        if decl.lower().startswith("doctype"):
            self.doctype = self.text.find(">", self.here()) + 1

    def handle_startendtag(self, tag, attrs):
        if tag != "script":
            self.handle_starttag(tag, attrs)

    def handle_starttag(self, tag, attrs):
        start, raw = self.here(), self.get_starttag_text()
        if tag == "script":
            self._script = (start, start + len(raw), raw)
        elif tag in ("a", "img", "link"):
            self.tags.append((start, start + len(raw), tag, raw))
        elif tag == "head":
            self.head_open = start + len(raw)
        elif tag == "html":
            self.html_open = start + len(raw)

    def handle_endtag(self, tag):
        if tag == "script" and self._script:
            start, content, raw = self._script
            at = self.here()
            self.scripts.append((start, content, at, self.text.find(">", at) + 1, raw))
            self._script = None
        elif tag == "head" and self.head_close is None:
            self.head_close = self.here()


def _script_code(code):
    """Code safe inside <script>: `</script` and `<!--` cannot end or confuse it."""
    return re.sub(r"<!--", r"<\\!--", re.sub(r"</(?=script)", r"<\\/", code, flags=re.I))


def spec_document(text, doc_path, read_asset):
    """The page `text` (at `doc_path` in the package) as one document that stands alone.

    Changes, and only these: (1) a relative <script src>, <link rel=stylesheet href> and <img src> that points
    inside the package is replaced by its content (an image as a data: URL; at most SPEC_MAX_INLINE bytes
    together, an asset that does not fit, cannot be read or is refused stays as it was and is named in
    the warnings); (2) an <a href> that points to another file of the package becomes a link that
    posts {type: "ifp-spec-nav", path} to `parent` and does not navigate; (3) the script of the review layer of
    render-spec.py is removed and a style rule hides the layer. Returns (document, warnings).
    `read_asset(path)` returns the bytes of a file of the package or raises ProjectsError."""
    scan = _SpecScan(text)
    scan.feed(text)
    scan.close()
    edits, warnings, used = [], [], [0]

    def asset(reference, label):
        path = _inside(doc_path, reference)
        if path is None:
            return None, None
        try:
            return path, read_asset(path)
        except ProjectsError as error:
            warnings.append(f"{label} {reference}: left out ({error})")
            return path, None

    def fits(size, reference):
        if used[0] + size > SPEC_MAX_INLINE:
            warnings.append(f"{reference}: left out, inlining it would pass the {SPEC_MAX_INLINE // (1024 * 1024)} MiB "
                            "limit for inlined files")
            return False
        used[0] += size
        return True

    layer_removed = False
    for start, content_start, content_end, end, raw in scan.scripts:
        attrs = _attributes(raw)
        src = _attribute(attrs, "src")
        code = text[content_start:content_end]
        if src is None:
            if "spec-review:" in code and "rv-drawer" in code:
                edits.append((start, end, ""))
                layer_removed = True
            continue
        path, data = asset(src[1], "script")
        if data is None:
            continue
        try:
            body = _script_code(data.decode("utf-8"))
        except UnicodeDecodeError:
            warnings.append(f"script {src[1]}: left out (not UTF-8 text)")
            continue
        if fits(len(body), src[1]):
            edits.append((start, end, raw[:src[2]] + raw[src[3]:] + body + "</script>"))
    for start, end, tag, raw in scan.tags:
        attrs = _attributes(raw)
        if tag == "link":
            rel, href = _attribute(attrs, "rel"), _attribute(attrs, "href")
            if not (rel and href and "stylesheet" in rel[1].lower().split()):
                continue
            path, data = asset(href[1], "stylesheet")
            if data is None:
                continue
            try:
                css = data.decode("utf-8")
            except UnicodeDecodeError:
                warnings.append(f"stylesheet {href[1]}: left out (not UTF-8 text)")
                continue
            if re.search(r"</style", css, re.I):
                warnings.append(f"stylesheet {href[1]}: left out (it holds </style)")
                continue
            media = _attribute(attrs, "media")
            opening = "<style" + (f' media="{htmllib.escape(media[1], quote=True)}"' if media else "") + ">"
            if fits(len(css), href[1]):
                edits.append((start, end, opening + css + "</style>"))
        elif tag == "img":
            src = _attribute(attrs, "src")
            if not src:
                continue
            path, data = asset(src[1], "image")
            if data is None:
                continue
            mime = SPEC_IMAGES.get(posixpath.splitext(path)[1].lower())
            if not mime:
                warnings.append(f"image {src[1]}: left out (no known image type for its name)")
                continue
            if fits(4 * ((len(data) + 2) // 3), src[1]):
                uri = f"data:{mime};base64," + base64.b64encode(data).decode("ascii")
                edits.append((start, end, raw[:src[2]] + f' src="{uri}"' + raw[src[3]:]))
        else:
            href = _attribute(attrs, "href")
            path = _inside(doc_path, href[1]) if href else None
            if path is None:
                continue
            if _attribute(attrs, "onclick"):
                warnings.append(f"link {href[1]}: not rewritten (it has its own onclick)")
                continue
            message = json.dumps({"type": SPEC_NAV, "path": path}, separators=(",", ":"))
            click = htmllib.escape(f"parent.postMessage({message},'*');return false", quote=True)
            tail = "/>" if raw.endswith("/>") else ">"
            changed = raw[:href[2]] + ' href="#"' + raw[href[3]:-len(tail)] + \
                f' data-ifp-path="{htmllib.escape(path, quote=True)}" onclick="{click}"' + tail
            edits.append((start, end, changed))
    if layer_removed or "rv-embedded" in text or "rv-drawer" in text:
        if not layer_removed:
            warnings.append("the review layer of the page was not recognised; its script was not removed")
        place = next((p for p in (scan.head_close, scan.head_open, scan.html_open, scan.doctype) if p is not None), 0)
        edits.append((place, place, SPEC_HIDE_LAYER + SPEC_ANCHORS))
    out, position = [], 0
    for start, end, replacement in sorted(edits, key=lambda e: (e[0], e[1])):
        out.append(text[position:start])
        out.append(replacement)
        position = end
    out.append(text[position:])
    return "".join(out), warnings


def cmd_spec_page(home, args):
    entry = spec_entry(home, args.slug, args.idea)
    parts = spec_parts(args.path)
    rel = "/".join(parts)
    if not rel.endswith(".html"):
        raise ProjectsError(f"spec path {args.path!r} is not valid: only .html files are served")
    data, _ = spec_read(entry, rel)
    try:
        text = data.decode("utf-8")
    except UnicodeDecodeError:
        raise ProjectsError(f"spec path {args.path!r} is not valid: not UTF-8 text")
    document, warnings = spec_document(text, rel, lambda path: spec_read(entry, path)[0])
    return {"path": rel, "html": document, "warnings": warnings}


# Comments.

def spec_comment_text(text):
    text = (text or "").replace("\r\n", "\n").replace("\r", "\n").replace("\t", "    ").strip()
    if not text:
        raise ProjectsError("comment text is not valid: it is empty")
    if len(text) > SPEC_TEXT_MAX or ODD_CHARS.search(text):
        raise ProjectsError(f"comment text is not valid: at most {SPEC_TEXT_MAX} characters, no control characters")
    for line in text.split("\n"):
        if re.match(r"##(\s|\[|$)", line) or re.match(r"\s*(status|date):", line):
            raise ProjectsError("comment text is not valid: no line may start with '##', 'status:' or 'date:' "
                                f"(the file {SPEC_REVIEW} would read it as another block)")
    return text


def spec_block(page, section, date, text):
    return f"## [{page}]{(' ' + section) if section else ''}\nstatus: open\ndate: {date}\n{text}\n"


def need_spec_owner(home, args):
    """Refuse a spec write to a project that another machine owns. An idea has no owner."""
    if not args.idea:
        need_owner(find(load_registry(home), args.slug))


def cmd_spec_comment(home, args):
    entry = spec_entry(home, args.slug, args.idea)
    need_spec_owner(home, args)
    text = spec_comment_text(args.text)
    author = args.author
    if author is not None and (not author.strip() or len(author) > 80 or ODD_CHARS.search(author) or "\n" in author):
        raise ProjectsError("author is not valid: a line of text, at most 80 characters")
    package = spec_load(entry)
    if package is None:
        raise SpecMissing(f"{entry.get('specKind') or 'project'} {entry['slug']!r} has no docs/specs/spec.md")
    page = next((p for p in package["pages"] if p["id"] == args.page), None)
    if page is None or not SPEC_PAGE_ID.match(args.page or ""):
        ids = ", ".join(p["id"] for p in package["pages"] if p["id"] and SPEC_PAGE_ID.match(p["id"]))
        raise ProjectsError(f"page {args.page!r} is not valid: use one of {ids}")
    section = args.section or ""
    if section and section not in {s["id"] for s in page["sections"]}:
        raise ProjectsError(f"section {section!r} is not valid on page {args.page}: use one of "
                            f"{', '.join(s['id'] for s in page['sections'])}")
    date = datetime.datetime.now(datetime.timezone.utc).strftime("%Y-%m-%d")
    with registry_lock(home):
        need_spec_owner(home, args)     # again: `set --owner` can end while this command waits for the lock
        old, old_text = spec_review_text(entry)
        owned = load_owned(home, strict=True)
        block = spec_block(args.page, section, date, text).encode("utf-8")
        if old is None or not old.strip():
            new = (old or b"") + (b"" if old else b"# Review comments\n\n") + block
        else:
            new = old + (b"" if old.endswith(b"\n") else b"\n") + (b"" if old.endswith(b"\n\n") else b"\n") + block
        probe = comment_ids(parse_review(new.decode("utf-8")))
        added = probe[-1]
        if (added["page"], added["section"], added["body"], added["status"]) != (args.page, section, text, "open"):
            raise ProjectsError(f"the comment would not read back from {SPEC_REVIEW}; nothing was written")
        mine = owned.setdefault(spec_key(entry), {})
        mine[added["id"]] = {"author": author.strip() if author else None, "added": now()}
        save_owned(home, owned)
        try:
            spec_write(entry, SPEC_REVIEW, new, old)
        except BaseException:
            mine.pop(added["id"], None)
            if not mine:
                owned.pop(spec_key(entry), None)
            save_owned(home, owned)
            raise
        comments = [comment_view(c, mine) for c in probe]
    return {"comment": comments[-1], "open": sum(c["status"] == "open" for c in comments)}


def cmd_spec_comment_remove(home, args):
    entry = spec_entry(home, args.slug, args.idea)
    if not re.match(r"^c-[0-9a-f]{10}(-[0-9]+)?$", args.id or ""):
        raise ProjectsError(f"comment id {args.id!r} is not valid")
    with registry_lock(home):
        need_spec_owner(home, args)
        old, text = spec_review_text(entry)
        owned = load_owned(home, strict=True)
        mine = owned.get(spec_key(entry), {})
        comments = comment_ids(parse_review(text)) if text is not None else []
        target = next((c for c in comments if c["id"] == args.id), None)
        if target is None:
            raise SpecMissing(f"no comment with id {args.id} in {SPEC_REVIEW}")
        if target["status"] == "resolved":
            raise ProjectsError(f"comment {args.id} cannot be removed: it is resolved, only an open comment can be")
        if args.id not in mine:
            raise ProjectsError(f"comment {args.id} cannot be removed here: it was not added through this tool")
        new = (text[:target["start"]] + text[target["end"]:]).encode("utf-8")
        spec_write(entry, SPEC_REVIEW, new, old)
        mine.pop(args.id, None)
        if not mine:
            owned.pop(spec_key(entry), None)
        save_owned(home, owned)
        left = [c for c in comments if c is not target]
    return {"removed": args.id, "open": sum(c["status"] != "resolved" for c in left)}


# ---- the PM's conversation (contract 11.8) -----------------------------------------------------

def folder_key(text):
    return os.path.normpath(os.path.expanduser(text)) if isinstance(text, str) and text.strip() else None


def pm_session_pick(rows, entry):
    """The row of `sessions` (a dict) that is this project's conversation, or None.

    The rows are the candidates of pm_session_rows. A project with a Discord channel takes the latest
    `discord` session of that channel; else (also when the channel has none) the latest session whose
    cwd or git_repo_root is the project's folder. A session is out of a choice when the choice also
    holds a session that continues it."""
    def latest(candidates):
        # The activity does not decide between a session and its continuation: a late write can give the
        # ended session the later activity (contract 12.77).
        replaced = set().union(*(r["replaces"] for r in candidates))
        return max((r for r in candidates if r["id"] not in replaced),
                   key=lambda r: (r["activity"], r["started"], r["id"]), default=None)
    channel = entry.get("discordChannel")
    if channel:
        found = latest([r for r in rows if r["source"] == "discord" and str(r["chat_id"] or "") == str(channel)])
        if found:
            return found
    folder = folder_key(entry.get("path"))
    if folder:
        return latest([r for r in rows if folder in (folder_key(r["cwd"]), folder_key(r["git_repo_root"]))])
    return None


# The reasons with which Hermes ends a session that a reset replaces (contract 12.77).
PM_RESET_END_REASONS = ("session_reset", "session_switch", "idle", "daily", "suspended", "resume_pending_expired")
# The columns that say whether a session with a parent continues it.
PM_LINEAGE_COLUMNS = ("end_reason", "model_config", "created_source")


def pm_session_continues(row, parent_reason):
    """True when the session `row` continues its parent, which ended with `parent_reason`.

    A branch continues its parent only after a `session_switch`. False for a run of a delegated agent,
    any other branch, a tool session, and any other parent."""
    try:
        config = json.loads(row["model_config"] or "{}")
    except ValueError:
        config = {}
    if not isinstance(config, dict):
        config = {}
    parent = row["parent_session_id"]
    # A chat owns a session that a reset made or that the user switched to, whatever other marker it has.
    owned = config.get("_reset_from") or config.get("_chat_adopted")
    if not owned and (config.get("_delegate_from") or row["created_source"] == "subagent"):
        return False
    if row["source"] == "tool":
        return False
    if config.get("_branched_from") == parent:
        # `/branch` in a chat ends the parent and moves the chat to the branch (contract 12.86).
        # A parent that goes on, or that ended for another reason, leaves the branch a side conversation.
        return parent_reason == "session_switch"
    if parent_reason == "compression":
        # A compression copies model_config, so only a marker that names this parent makes a fork.
        return parent not in (config.get("_delegate_from"), config.get("_reset_from"))
    return parent_reason in PM_RESET_END_REASONS


def pm_session_candidates(stored):
    """The candidate rows from all rows of `sessions`, archived and hidden ones included.

    Each candidate gets `replaces`: the ids of the sessions that it continues, directly or through
    other sessions."""
    by_id = {r["id"]: r for r in stored}
    continued = {r["id"]: r["parent_session_id"] for r in stored
                 if r["parent_session_id"] in by_id
                 and pm_session_continues(r, by_id[r["parent_session_id"]]["end_reason"])}
    rows = []
    for r in stored:
        if r["archived"] or r["hidden"] or (r["parent_session_id"] and r["id"] not in continued):
            continue
        before, sid = [], r["id"]
        while sid in continued and continued[sid] not in before:
            sid = continued[sid]
            before.append(sid)
        rows.append(dict(r, replaces=set(before)))
    return rows


def pm_session_rows(db):
    """Candidate sessions of the PM profile's state.db, read through a read-only connection.

    (rows, warning). A missing file or table is ([], None); a database that stays busy for
    PM_SESSION_WAIT seconds, or cannot be read, is ([], <why>). Archived and hidden sessions are no
    candidates. A session with a parent is one only when it continues the parent. If the database
    lacks one of PM_LINEAGE_COLUMNS, no session with a parent is a candidate. Nothing is written, and
    each statement takes only a read lock, so the gateway is never blocked."""
    if not db.is_file():
        return [], None
    uri = "file:" + urllib.parse.quote(str(db)) + "?mode=ro"
    try:
        con = sqlite3.connect(uri, uri=True, timeout=PM_SESSION_WAIT)
    except sqlite3.Error as error:
        return [], f"{db} cannot be opened: {error}"
    try:
        columns = {r[1] for r in con.execute("PRAGMA table_info(sessions)")}
        # If one column is missing, the query reads all three as NULL. Then no child continues its parent.
        lineage = columns.issuperset(PM_LINEAGE_COLUMNS)
        cur = con.execute(
            "SELECT id, source, chat_id, cwd, git_repo_root, title, last_activity_at, started_at, "
            "parent_session_id, archived, hidden, "
            + (", ".join(PM_LINEAGE_COLUMNS) if lineage else "NULL, NULL, NULL") + " FROM sessions")
        stored = [{"id": str(r[0]), "source": r[1], "chat_id": r[2], "cwd": r[3], "git_repo_root": r[4], "title": r[5],
                   "last": r[6], "activity": r[6] if isinstance(r[6], (int, float)) else (r[7] if isinstance(r[7], (int, float)) else 0),
                   "started": r[7] if isinstance(r[7], (int, float)) else 0, "parent_session_id": r[8],
                   "archived": r[9], "hidden": r[10], "end_reason": r[11], "model_config": r[12],
                   "created_source": r[13]} for r in cur.fetchall()]
        return pm_session_candidates(stored), None
    except sqlite3.OperationalError as error:
        text = str(error)
        if "no such table" in text:
            return [], None
        if "locked" in text or "busy" in text:
            return [], f"{db.name} stayed busy for {PM_SESSION_WAIT:g} seconds; the conversation was not looked up"
        return [], f"{db.name} cannot be read: {text}"
    except sqlite3.Error as error:
        return [], f"{db.name} cannot be read: {error}"
    finally:
        con.close()


def cmd_pm_session(home, args):
    entry = find(load_registry(home), args.slug)
    _, settings = load_settings(home)
    profile = settings["pmProfile"]
    rows, warning = pm_session_rows(pm_profile_home(home, settings) / "state.db")
    row = pm_session_pick(rows, entry)
    out = {"session": None if row is None else {"id": row["id"], "title": row["title"], "source": row["source"],
                                                 "lastActivityAt": row["last"], "profile": profile}}
    if warning:
        out["warning"] = warning
    return out


# ---- commands -------------------------------------------------------------------------------

# skills/project-planner/scripts/plan-state.py has the same function, because it is installed with the skills and
# without this file. A test compares both.
def planning_problem(data):
    """What is wrong with the parsed planning.json, or None for a valid one."""
    if not isinstance(data, dict):
        return "it is not a JSON object"
    if type(data.get("version")) is not int or data["version"] != 1:
        return "version is not 1"
    if data.get("skill") not in ("project-planner", "project-inherit"):
        return "skill is not project-planner or project-inherit"
    if data.get("stage") not in ("survey", "interview", "writing", "review", "approved"):
        return "stage is not survey, interview, writing, review or approved"
    if "waitingFor" not in data or data["waitingFor"] not in (None, "answers", "approval"):
        return "waitingFor is not null, answers or approval"
    if not isinstance(data.get("questions"), list):
        return "questions is not a list"
    seen = set()
    for number, question in enumerate(data["questions"], 1):
        if not isinstance(question, dict):
            return f"question {number} of the list is not an object"
        name, answer = question.get("id"), question.get("answer")
        if not isinstance(name, str) or not re.fullmatch(r"Q[1-9][0-9]{0,8}", name):
            return f"question {number} of the list has no id such as Q1"
        if name in seen:
            return f"the id {name} is there twice"
        seen.add(name)
        if not isinstance(question.get("text"), str) or not question["text"].strip():
            return f"{name} has no text"
        if question.get("status") not in ("open", "answered", "assumed"):
            return f"the status of {name} is not open, answered or assumed"
        if question["status"] == "open":
            if "answer" not in question or answer is not None:
                return f"{name} is open, but its answer is not null"
        elif not isinstance(answer, str) or not answer.strip():
            return f"{name} is {question['status']}, but has no answer"
    commit = data.get("specCommit")
    if "specCommit" not in data or not (commit is None or isinstance(commit, str)
                                        and re.fullmatch(r"[0-9a-f]{40}|[0-9a-f]{64}", commit)):
        return "specCommit is not null or a full commit id"
    if not isinstance(data.get("next"), str) or " ".join(data["next"].splitlines()) != data["next"]:
        return "next is not one line of text"
    try:
        # strptime alone also takes a month or a day of one digit.
        if not re.fullmatch(r"\d{4}-\d\d-\d\dT\d\d:\d\d:\d\dZ", data.get("updatedAt")):
            raise ValueError
        datetime.datetime.strptime(data["updatedAt"], "%Y-%m-%dT%H:%M:%SZ")
    except (TypeError, ValueError):
        return "updatedAt is not a UTC time such as 2026-01-31T12:00:00Z"
    return None


def planning_state(entry):
    """`state.planning` (contract 12.37), or None for a missing file and for one that is not valid."""
    try:
        data = json.loads(spec_read(entry, "planning.json")[0].decode("utf-8"))
    except (ProjectsError, OSError, ValueError, RecursionError):
        return None
    if planning_problem(data):
        return None
    return {"skill": data["skill"], "stage": data["stage"], "waitingFor": data["waitingFor"],
            "openQuestions": sum(q["status"] == "open" for q in data["questions"])}


def project_state(entry, cards=None):
    """What the clone holds: git repository, .issue-flow.json, a file under docs/specs/, the state of a plan, open
    cards."""
    path = Path(entry["path"]) if entry.get("path") else None
    exists = bool(path) and is_git_repo(path)
    specs = path / "docs" / "specs" if path else None
    spec = bool(specs) and specs.is_dir() and any(
        f.is_file() and not f.name.startswith(".") for f in specs.rglob("*"))
    status = None
    if spec:
        try:
            status = _text_of(spec_front_matter((specs / "spec.md").read_text(encoding="utf-8", errors="replace"))[0]
                              .get("status"), None)
        except (OSError, ValueError, TypeError, AttributeError, IndexError, KeyError):
            status = None
    return {"exists": exists, "configured": bool(path) and (path / ".issue-flow.json").is_file(), "spec": spec,
            "specStatus": status, "planning": planning_state(entry),
            "openCards": None if cards is None else sum(n for status, n in cards.items() if status not in CLOSED_STATUSES)}


def with_state(entries):
    for entry in entries:
        entry["state"] = project_state(entry, entry.get("cards"))
    return entries


def cmd_list(home, args):
    entries = [dict(e, owner=owner_of(e), key=project_key(e)) for e in load_registry(home)["projects"]
               if not args.client or e.get("client") == args.client]
    if args.cards or args.parked:
        entries = with_cards(home, entries, args.parked, args.open)
    return {"projects": with_state(entries)}


def cmd_show(home, args):
    entry = dict(find(load_registry(home), args.slug))
    entry["owner"] = owner_of(entry)
    entry["cards"] = shown_cards(home, entry["board"])[0] if has_local_board(entry) else None
    entry["exists"] = is_git_repo(Path(entry.get("path", "")))
    received = read_record(home, entry["slug"], "received") if entry["owner"] == "local" else None
    if received and received.get("from"):
        entry["movedFrom"] = {"machine": received["from"], "at": received.get("at")}
    return {"project": with_state([entry])[0]}


def cmd_channel_prompt(home, args):
    entry = find(load_registry(home), args.slug)
    return {"slug": entry["slug"], "channel": entry.get("discordChannel"), "prompt": prompt_text(entry)}


def route_guild(settings):
    """(guild id or None, warning or None) for a route: the setting, else Discord's answer; with no
    token and no setting the route has no guild_id (it still matches by channel)."""
    if settings["discord"]["guildId"]:
        return settings["discord"]["guildId"], None
    if not discord_token(required=False):
        return None, ("the route has no guild_id: set discord.guildId, or give the bot token so that the "
                      "server can be found; the route matches by channel id alone")
    return discord_guild(settings)["id"], None


def default_dest(client, slug, settings):
    return absolute(str(Path(client.get("dataDir") or settings["dataDir"]) / client["slug"] / slug))


def cmd_add(home, args):
    slug, client_slug = check_name(args.slug, "slug"), check_name(args.client, "client")
    settings = load_settings(home)[1]
    board = check_board(args.board) if args.board else f"{settings['boardPrefix']}{slug}"
    if args.discord_channel and args.discord_create:
        raise ProjectsError("give --discord-channel or --discord-create, not both")
    if args.no_discord and (args.discord_channel or args.discord_create):
        raise ProjectsError(f"give {'--discord-channel' if args.discord_channel else '--discord-create'} or --no-discord, "
                            "not both")
    channel = check_channel(args.discord_channel) if args.discord_channel else None
    notify = check_notify(args.notify_target) if args.notify_target else (f"discord:{channel}" if channel else None)
    if sum(bool(x) for x in (args.path, args.clone, args.create_repo)) != 1:
        raise ProjectsError("give exactly one of --path and --clone (or --create-repo)")
    if args.dest and not (args.clone or args.create_repo):
        raise ProjectsError("--dest goes with --clone or --create-repo")
    if (args.visibility or args.description) and not args.create_repo:
        raise ProjectsError("--visibility and --description go with --create-repo")
    if args.discord_name and not args.discord_create:
        raise ProjectsError("--discord-name goes with --discord-create")
    visibility = _choice(VISIBILITIES, "visibility")(args.visibility or settings["github"]["visibility"])
    description = args.description
    if description is not None and (len(description) > 350 or ODD_CHARS.search(description) or "\n" in description):
        raise ProjectsError("description is not valid: one line, at most 350 characters")
    if args.discord_create:
        discord_token()                     # before anything is created
        channel_name(args.discord_name or slug)
    with registry_lock(home):
        data = load_registry(home)
        client = ensure_client(data, client_slug)
        if args.path:
            path = check_path_text(absolute(args.path))
        else:
            path = check_path_text(absolute(args.dest) if args.dest else default_dest(client, slug, settings))
        for other in data["projects"]:
            if other.get("slug") == slug:
                if owner_of(other) != "local":
                    raise ProjectsError(f"project {slug!r} already exists and is owned by machine {owner_of(other)!r}")
                raise ProjectsError(f"project {slug!r} already exists")
            if other.get("path") == str(path):
                raise ProjectsError(f"project {other.get('slug')!r} already uses the path {path}")
            if channel and other.get("discordChannel") == channel:
                raise ProjectsError(f"project {other.get('slug')!r} already uses discord channel {channel}")
        if channel or args.discord_create:
            need_pm_profile(home, settings)
        created = {"clone": False, "board": False, "channelPrompt": False, "repo": False,
                   "route": False, "freeResponse": False, "hermesProject": False}
        url = None
        if args.create_repo:
            owner, name = repo_owner_name(args.create_repo, client, settings)
            refuse_used_folder(path)
            url = create_github_repo(owner, name, visibility, description)
            created["repo"] = True
        try:
            if args.clone or url:
                created["clone"] = clone_repository(args.clone or url, path)
            guide = getattr(args, "guide", None)    # only a transfer: the message that the channel has already
            held = getattr(args, "held", None)      # only a transfer: the hold of the project
            result = finish_add(home, data, settings, slug, client, path, board, channel, notify, created,
                                None if channel or args.no_discord else args.discord_name or slug,
                                {**({"discordGuide": guide} if guide else {}), **({"hold": held} if held else {})},
                                not args.discord_create)
        except ProjectsError as error:
            if url:
                raise ProjectsError(f"{error}; the GitHub repository {owner}/{name} was created and is left as it is"
                                    f"{', with its clone at ' + str(path) if path.exists() else ''}: "
                                    f"run the command again with --clone {url} to continue")
            if args.clone:
                raise ProjectsError(f"{error}; the clone at {path} was left in place, "
                                    "run the same command again to continue")
            raise
    # Without the lock: the gateway has 30 seconds to answer, and the channel is some calls of Discord.
    # A transfer asks only after a changed route (12.180). Its step `take` gives `guide` to this command.
    add_gateway(home, result, result["created"],
                ask=not hasattr(args, "guide") and bool(result["project"]["discordChannel"]))
    if result["project"]["discordChannel"]:
        name_earlier_chats(home, settings, result)
    return start_project(home, result, "gateway" in result)


def refuse_used_folder(path):
    """Refuse a clone destination for a repository that does not exist yet, before the repository is made."""
    if path.exists() and not path.is_dir():
        raise ProjectsError(f"clone destination {path} exists and is not a directory")
    if path.is_dir() and any(path.iterdir()):
        raise ProjectsError(f"clone destination {path} exists and is not empty")


def finish_add(home, data, settings, slug, client, path, board, channel, notify, created, new_channel, more=None,
               optional=False):
    """The board, the local file, the channel, the entry and the Hermes project of a clone that is there.

    `more` holds further keys of the entry. The caller holds the registry lock, and `data` is written once.
    With `optional`, a failure of the channel `new_channel` is a warning, and the entry gets no channel.
    """
    forge = forge_of(path)
    created["board"] = ensure_board(home, board, path)
    guild, refused, given = None, None, notify
    warnings = []
    if new_channel:
        try:
            discord_token()
            need_pm_profile(home, settings)
            made = ensure_discord_channel(data, settings, new_channel, client=client["slug"])
            found = made["channel"]["id"]
            for other in data["projects"]:
                if other.get("discordChannel") == found:
                    raise ProjectsError(f"project {other.get('slug')!r} already uses discord channel {found}")
            # A channel that was found can belong to a project of another machine, which this registry does not have.
            # The look comes before the binding, so nothing is written there (contract 12.171).
            if not made["created"]["channel"]:
                look_before_binding(home, slug, made["channel"])
        # An answer that breaks off or that has a `Retry-After` of another form is no ProjectsError (contract 12.168).
        except (ProjectsError, ValueError, OSError, http.client.HTTPException) as error:
            if not optional:
                raise
            refused = str(error)
        else:
            channel, guild = found, made["guild"]["id"]
            created["channel"], created["category"] = made["created"]["channel"], made["created"]["category"]
            notify = notify or f"discord:{channel}"
    entry = {"slug": slug, "client": client["slug"], "path": str(path), "board": board, "forge": forge,
             "discordChannel": channel, "notifyTarget": notify, "addedAt": now(), "owner": "local", **(more or {})}
    write_local_file(path, board, notify, slug=slug, hold=entry.get("hold"))
    ensure_excluded(path)
    if channel:
        if guild is None:
            guild, warning = route_guild(settings)
            warnings += [warning] if warning else []
        try:
            created.update(bind_channel(home, settings, entry, guild))
        except ProjectsError as error:
            if not new_channel or not optional:
                raise
            refused, channel = str(error), None
            entry.update(discordChannel=None, notifyTarget=given)
            write_local_file(path, board, given, slug=slug, hold=entry.get("hold"))
    if refused:
        # A project with `sendTo` leaves this machine, and then `set` is refused here (contract 12.167).
        machine = (more or {}).get("sendTo")
        text = NO_CHANNEL_THERE if machine else NO_CHANNEL
        warnings.append(text.format(slug=slug, reason=refused, machine=machine))
    elif new_channel:
        entry["discordFirst"] = None        # a run that stops before the post leaves this for the next hand-off
    data["projects"].append(entry)
    write_json_atomic(registry_path(home), data)
    created["hermesProject"], project, warning = hermes_project(home, settings, slug, path, board)
    warnings += [warning] if warning else []
    if project:
        entry["hermesProject"] = project
        write_json_atomic(registry_path(home), data)
    out = {"project": entry, "created": created}
    if warnings:
        out["warnings"] = warnings
    return out


def note_ignored(home, data, entry):
    """Store `discordIgnored` for a channel that this script is about to put into the ignored ones.

    Returns True when this call stored it. The entry is written before config.yaml: when the run ends in between, it
    must still say who put the channel there. A channel that a person put there gets no `discordIgnored`.
    """
    channel = entry["discordChannel"]
    if entry.get("discordIgnored") or channel in free_ids(free_read(home, IGNORED_LIST), IGNORED_LIST):
        return False
    entry["discordIgnored"] = True
    write_json_atomic(registry_path(home), data)
    return True


def forget_ignored(home, data, entry):
    """Undo `note_ignored` after config.yaml could not be changed."""
    del entry["discordIgnored"]
    write_json_atomic(registry_path(home), data)


def ignore_channel(home, data, entry):
    """Put the channel of a project that leaves this machine into the ignored ones (contract 12.180).

    The bot of this machine then gives no answer there, from its next message on. The caller holds the registry lock.
    """
    noted = note_ignored(home, data, entry)
    if not entry.get("discordIgnored"):
        return
    try:
        free_change(home, entry["discordChannel"], True, IGNORED_LIST)
    except ProjectsError:
        if noted:
            forget_ignored(home, data, entry)
        raise


def change_owner(home, settings, data, entry, owner):
    """Give the project to `owner`. Returns (the output of `set`, what changed in config.yaml).

    The caller holds the registry lock, and it calls `add_gateway` without the lock. The channel is bound only on the
    owner, so another owner removes the three writes and `local` makes them again. This machine ignores a channel
    that it gave away (contract 12.88). This function writes the owner last: after a failure the old owner stays,
    and the same call completes the change.
    """
    check_machine(owner)
    channel = entry.get("discordChannel")
    path = Path(entry["path"])
    clone = is_git_repo(path)
    if clone and (path / LOCAL_FILE).exists():
        read_json_object(path / LOCAL_FILE, "local settings file")  # a bad file must stop before config.yaml changes
    warnings, change = [], {}
    if owner == "local" and channel:
        need_pm_profile(home, settings)
        guild, warning = route_guild(settings)
        warnings += [warning] if warning else []
        change = bind_channel(home, settings, entry, guild)
    elif channel:
        # The bot of this machine can be the one of the owner, and without a route it answers with the default profile.
        noted = note_ignored(home, data, entry)
        try:
            change = unbind_channel(home, entry["slug"], channel, ignore=True if entry.get("discordIgnored") else None)
        except ProjectsError:
            if noted:                           # config.yaml was put back
                forget_ignored(home, data, entry)
            raise
    if clone:
        write_local_file(path, entry["board"], entry.get("notifyTarget"), owner, entry["slug"], entry.get("hold"))
        ensure_excluded(path)
    entry["owner"] = owner
    entry.pop("sendTo", None)       # contract 12.35: a new owner ends the wait of a hand-off for its transfer
    write_json_atomic(registry_path(home), data)
    if owner != "local":
        forget_board_rows(home, entry["slug"])      # the next move to this machine notes its own rows
    if owner != "local" and owner not in {m["id"] for m in load_machines(home)}:
        warnings.append(f"no saved SSH machine {owner!r} on this host; its status cannot be read here")
    out = {"project": entry}
    if warnings:
        out["warnings"] = warnings
    return out, change


def check_hold_text(option, what, value, limit):
    """Refuse a text of a hold that is blank, too long or more than one line (contract 12.189)."""
    if not value.strip() or len(value) > limit or value.splitlines() != [value]:
        raise ProjectsError(f"{option} takes {what} of 1 to {limit} characters, with no line break")


def cmd_set(home, args):
    holds = args.hold is not None or args.release_hold
    others = (args.client, args.discord_channel, args.notify_target)
    if args.hold is not None and args.release_hold:
        raise ProjectsError("--hold and --release-hold exclude each other")
    if args.hold_by is not None and args.hold is None:
        raise ProjectsError("--hold-by goes with --hold")
    if args.owner is not None and (holds or any(o is not None for o in others)):
        raise ProjectsError("give --owner without other options")
    if args.owner is None and not holds and all(o is None for o in others):
        raise ProjectsError("nothing to change: give --client, --discord-channel or --notify-target")
    if args.hold is not None:
        check_hold_text("--hold", "a reason", args.hold, HOLD_REASON_MAX)
    if args.hold_by is not None:
        check_hold_text("--hold-by", "a name", args.hold_by, HOLD_BY_MAX)
    refuse_during_move(home, args.slug)
    return change_project(home, args)


def change_project(home, args):
    """Do the changes of `set` and return its output. The step `take` calls this under the lock of its own move."""
    settings = load_settings(home)[1]
    if args.owner is not None:
        with registry_lock(home):
            data = load_registry(home)
            entry = find(data, args.slug)
            was_away = owner_of(entry) != "local"
            out, change = change_owner(home, settings, data, entry, args.owner)
        add_gateway(home, out, change)
        return come_back(home, settings, out, was_away) if args.owner == "local" else out
    warnings, changes = [], []
    with guide_lock(home):
        with registry_lock(home):
            data = load_registry(home)
            entry = find(data, args.slug)
            need_owner(entry)
            new = dict(entry)
            if args.release_hold:
                # A card works unattended, and the hold is there to stop such work (contract 12.189).
                if in_a_card():
                    by = (entry.get("hold") or {}).get("by") or HOLD_BY
                    raise ProjectsError(CARD_RELEASE.format(args.slug, by))
                if new.pop("hold", None) is None and all(
                        o is None for o in (args.client, args.discord_channel, args.notify_target)):
                    return {"project": entry}
            if args.hold is not None:
                new["hold"] = {"reason": args.hold, "by": args.hold_by or HOLD_BY,
                               "since": (entry.get("hold") or {}).get("since") or now()}
            held_changed = new.get("hold") != entry.get("hold")
            if args.client is not None:
                new["client"] = check_name(args.client, "client")
                ensure_client(data, new["client"])
            old_channel = entry.get("discordChannel")
            channel = old_channel
            if args.discord_channel is not None:
                channel = None if args.discord_channel == "none" else check_channel(args.discord_channel)
                new["discordChannel"] = channel
                for other in data["projects"]:
                    if channel and other is not entry and other.get("discordChannel") == channel:
                        raise ProjectsError(f"project {other.get('slug')!r} already uses discord channel {channel}")
            old_guide, was_ignored = None, None
            if channel != old_channel:      # these keys are about the old channel
                new.pop("discordFirst", None)
                new.pop("discordStatus", None)
                new.pop("discordQuestions", None)
                new.pop("discordGuideOwn", None)
                old_guide, was_ignored = new.pop("discordGuide", None), new.pop("discordIgnored", None)
            if args.notify_target is not None:
                new["notifyTarget"] = None if args.notify_target == "none" else check_notify(args.notify_target)
            elif channel != old_channel and entry.get("notifyTarget") in (None, f"discord:{old_channel}"):
                new["notifyTarget"] = f"discord:{channel}" if channel else None   # followed the channel
            if channel:
                need_pm_profile(home, settings)
            if not is_git_repo(Path(new["path"])):
                raise ProjectsError(f"{new['path']} is not a git repository; the local settings file cannot be updated")

            def write_local():
                write_local_file(Path(new["path"]), new["board"], new.get("notifyTarget"), slug=new["slug"],
                                 hold=new.get("hold"))

            # `cards.py` reads this file. A hold goes in first and comes out last, so a run that fails stays held.
            if not args.release_hold:
                write_local()
            if args.hold is not None:
                # Stored before the channel: when the binding fails, the registry and the local file still agree.
                entry["hold"] = new["hold"]
                write_json_atomic(registry_path(home), data)
            ensure_excluded(Path(new["path"]))
            if channel:
                guild, warning = route_guild(settings)
                warnings += [warning] if warning else []
                changes.append(bind_channel(home, settings, new, guild))
            if old_channel and old_channel != channel:   # the route is one entry for the project: kept when rebound
                done = unbind_channel(home, new["slug"], old_channel, keep_route=bool(channel),
                                      ignore=False if was_ignored else None)
                changes.append(done)
            if args.discord_channel is not None and channel and not new.get("hermesProject"):
                project = hermes_project_id(home, settings, new["slug"], new["path"])
                new.update({"hermesProject": project} if project else {})
            if args.release_hold:
                write_local()
            entry.clear()
            entry.update(new)
            left = note_left(data, old_channel, old_guide)
            write_json_atomic(registry_path(home), data)
        warnings += retire_guide(home, new["slug"], left)
    # The same command again asks, too: an earlier run can have left the gateway with the old routes (contract 12.199).
    out = add_gateway(home, {"project": new}, *changes, ask=args.discord_channel is not None and bool(channel))
    if warnings:
        out["warnings"] = warnings
    if not channel or (args.discord_channel is None and args.client is None and not held_changed):
        return out
    if args.discord_channel is not None:
        (file_bound_chats if channel == old_channel else name_earlier_chats)(home, settings, out)
    return describe_bound(home, out)


# ---- a move between two machines (contract 12.23) --------------------------------------------
# One machine runs both halves. Each step is one function of TRANSFER_STEPS: the local half calls it, and
# the other half runs it over SSH as the internal command `transfer-step`. Each step is safe to repeat.

TRANSFER_SECONDS = 900       # one step on the other machine: it can clone or push a large repository
TRANSFER_REASON_MAX = 20000  # a refusal names every card it is about; this holds 1000 ids and the text around them
# The parts of the refusal for cards that Hermes can start, in their order (contract 12.187): the name of the part,
# a step that Hermes accepts, and the setting of the source that holds such a card when it is `false`.
STARTABLE = (
    ("running", "wait for them", None),
    ("ready", "block them", None),                  # `block` takes only a card in `running` or `ready`
    ("scheduled with a deadline",
     'take the deadline away as the README says under "Two machines", or archive them', None),
    ("triage", "set kanban.auto_decompose to false there", "kanban.auto_decompose"),
    ("review", "set kanban.review_dispatch to false there", "kanban.review_dispatch"),
    # Hermes moves a card in `todo` to `ready` when all of its parents are `done` or `archived`.
    ("todo", "archive them", None),
)
# Pull requests merge into these, and a push to them can start a deploy (contract 12.47 and 12.55).
SHARED_BRANCHES = ("main", "master", "dev", "develop", "development", "production", "prod", "live", "staging",
                   "stable", "release")
SHARED_PREFIX = "release/"
NEVER_SHARED = "a transfer never pushes a branch that pull requests merge into"
LEFT_FILES = 50
AGAIN = "run the same command again to continue"
MOVED = "Moved: this project now runs on machine '{}'. This card stays here as a record; do not run it."
# A `Moved:` comment of any machine (contract 12.177).
MOVED_MARK = re.compile(re.escape(MOVED).replace(re.escape("{}"), ".*"))
BACK = 'Back: this project runs on this machine again. The comment "Moved: ..." above no longer holds.'
NOT_SAID_BACK = "did not get the comment that the project is back"


def short_host_name():
    return socket.gethostname().split(".")[0].lower()


def url_without_user(url):
    """The remote URL without the user part of an http(s) URL, which can hold a password."""
    return re.sub(r"^(https?://)[^/]*@", r"\1", url, flags=re.I)


def git_text(path, *args):
    return run([git_bin(), "-C", str(path), *args]).stdout


def open_cards(home, board):
    """The cards of a local board that are not `done` or `archived`. Raises when the board cannot be read.

    A card has the key `scheduled_until` only when Hermes gives it. An older Hermes does not.
    """
    text = run(hermes_argv(home, "kanban", "--board", board, "list", "--json"), env=kanban_env(home)).stdout
    try:
        return [{"id": str(c["id"]), "status": str(c["status"]),
                 **({"scheduled_until": c["scheduled_until"]} if "scheduled_until" in c else {})}
                for c in json.loads(text) if c["status"] not in CLOSED_STATUSES]
    except (ValueError, KeyError, TypeError):
        raise ProjectsError(f"unexpected output from 'hermes kanban --board {board} list'")


def card_comments(home, board, card):
    text = run(hermes_argv(home, "kanban", "--board", board, "show", card, "--json"), env=kanban_env(home)).stdout
    try:
        return [str(c["body"]).strip() for c in json.loads(text)["comments"]]
    except (ValueError, KeyError, TypeError):
        raise ProjectsError(f"unexpected output from 'hermes kanban --board {board} show {card}'")


def add_comment(home, board, card, text):
    run(hermes_argv(home, "kanban", "--board", board, "comment", card, text), env=kanban_env(home))


def newest_mark(comments):
    """The newest `Moved:` or `Back:` comment of a card, or None. `comments` has the oldest one first."""
    return next((text for text in reversed(comments) if text == BACK or MOVED_MARK.fullmatch(text)), None)


def say_back(home, out):
    """Comment `BACK` on each open card whose newest mark is a `Moved:` comment, and return `out` (contract 12.177).

    Call it without a lock, after the entry is written. Each failure is a warning in `out`, so that the way back ends.
    `out` gets `commentedBack` only when a card got the comment. A board that is archived or that belongs to another
    folder gets no comment (contract 12.179).
    """
    board = out["project"]["board"]
    try:
        cards = open_cards(home, board)
    except ProjectsError as error:
        return add_warnings(out, [f"the cards of board {board} {NOT_SAID_BACK}: {error}"])

    def read(card):
        """(whether the card needs the comment, the failure of its read or None)."""
        try:
            return newest_mark(card_comments(home, board, card["id"])) not in (None, BACK), None
        except ProjectsError as error:
            return False, error

    # Each read starts `hermes` once, so the reads run side by side. The writes stay one after the other.
    with concurrent.futures.ThreadPoolExecutor(max_workers=KANBAN_JOBS) as pool:
        results = list(pool.map(read, cards))
    refused = None
    if any(needs for needs, _ in results):
        try:
            archived, folder = board_state(home, board, out["project"]["path"])
            if archived:
                refused = "the board is archived"
            elif folder:
                refused = f"the board belongs to another folder: {folder}"
        except ProjectsError as error:
            refused = str(error)
    done, warnings = [], []
    for card, (needs, failure) in zip(cards, results):
        try:
            if failure:
                raise failure
            if needs and not refused:
                add_comment(home, board, card["id"], BACK)
                done.append(card["id"])
        except ProjectsError as error:
            warnings.append(f"card {card['id']} {NOT_SAID_BACK}: {error}")
    if refused:
        warnings.append(f"the cards of board {board} {NOT_SAID_BACK}: {refused}")
    if done:
        out["commentedBack"] = done
    return add_warnings(out, warnings)


def origin_heads(path):
    """(default, heads): the default branch of `origin` or None, and {branch: commit}. It changes no ref."""
    default, heads = None, {}
    for line in git_text(path, "ls-remote", "--symref", "origin", "HEAD", "refs/heads/*").splitlines():
        value, _, ref = line.partition("\t")
        if ref == "HEAD" and value.startswith("ref: refs/heads/"):
            default = value[len("ref: refs/heads/"):]
        elif ref.startswith("refs/heads/"):
            heads[ref[len("refs/heads/"):]] = value
    return default, heads


def fetch_heads(path):
    """Download the commits of the branches of `origin`, for a comparison. It changes no ref.

    With --dry-run, git downloads them and writes no ref and no FETCH_HEAD.
    """
    git_text(path, "fetch", "--dry-run", "--quiet", "--no-tags", "--no-auto-gc", "--no-recurse-submodules", "origin",
             "+refs/heads/*:refs/remotes/origin/*")


def names_one_repository(one, other):
    """True when two remote URLs name the same host, owner and name (contract 12.59).

    HTTPS and SSH are equal here, and so are upper and lower case. A path has no host, so its text must be equal.
    """
    def key(url):
        found = remote_key(url.lower())
        # `remote_key` drops what follows `?`, so such a URL is compared as text.
        return found if found and "/" in found[1] and not re.search(r"[?#]", url) else None

    return one == other or key(one) is not None and key(one) == key(other)


def shown_address(url):
    """The remote URL without its user and password, up to the first `?` or `#` (contract 12.59 and 12.64)."""
    head = re.split(r"[?#]", url, maxsplit=1)[0]
    # An `@` after that place is a part of the query, or the end of a password that holds a `?` or a `#`. Then `head`
    # can hold the start of the password, so it is shown only when it is a host and a path and nothing else.
    if "@" in url[len(head):] and not re.match(r"[a-z][a-z0-9+.-]*://[^@:/]+(?::\d+)?/[^@/]+/[^@/]+/?$", head, re.I):
        return "***"
    # Up to the last `@`: a password can hold an `@` or a `/` that is not escaped.
    return re.sub(r"^(?:([a-z][a-z0-9+.-]*://).*@|[^@/]+@(?=[^:/]+:))", r"\1", head, flags=re.I)


def other_repository(who, reads, repository):
    """Why `who` must not be used for `owner/name` on GitHub, or None. `reads` is the address after `insteadOf`.

    `insteadOf` in the git configuration can send each read and each push to another repository (contract 12.64).
    """
    if names_one_repository(reads, clone_url(repository)):
        return None
    return (f"{who} reads another repository than {repository}: {shown_address(reads)}; "
            "look for insteadOf in the git configuration")


def other_address(path, repository):
    """Why a hand-off would use another repository than `owner/name`, or None. It writes nothing and opens no connection.

    A clone at `path` decides. Without one, git says which address it would clone.
    """
    reads = origin_url(path) if is_git_repo(path) else None
    if reads:
        return other_repository(f"the clone at {path}", reads, repository)
    # In `/`, so that the configuration of no repository counts.
    reads = run([git_bin(), "ls-remote", "--get-url", clone_url(repository)], cwd="/").stdout.strip()
    return other_repository("git", reads, repository)


def refuse_other_repository(path, repository):
    """Refuse a clone whose `origin` is not `owner/name` on GitHub (contract 12.64)."""
    reason = other_repository(f"the clone at {path}", origin_url(path) or "", repository)
    if reason:
        raise ProjectsError(reason)


def refuse_other_push_address(path):
    """Refuse a clone that pushes `origin` to another repository than it reads (contract 12.59).

    The visibility and the branches come from the fetch address, so they say nothing about another one.
    """
    reads = origin_url(path)
    # git applies `pushurl`, `insteadOf` and `pushInsteadOf` here, as in a push.
    for url in git_text(path, "remote", "get-url", "--push", "--all", "origin").splitlines():
        if reads is None or not names_one_repository(url, reads):
            raise ProjectsError(f"the clone at {path} pushes origin to another address than it reads: "
                                f"{shown_address(url)}; remove remote.origin.pushurl first")


def git_push(path, *args):
    """`git push` to `origin` with these arguments. The error names each ref that `origin` refused."""
    refuse_other_push_address(path)
    done = run([git_bin(), "-C", str(path), "push", *args], check=False)
    if done.returncode != 0:
        lines = [" ".join(line.split()) for line in done.stderr.splitlines() if line.strip()]
        refused = [line for line in lines if line.startswith("! ")]
        raise ProjectsError(scrub("git push failed: " + ("; ".join(refused) or (lines or ["no output"])[-1])))


def branches_to_push(path):
    """(names, commits): the local branches with commits that no branch of `origin` has, and every commit
    that `origin` has after a push of them.

    Raises when the default branch or a shared branch (SHARED_BRANCHES, SHARED_PREFIX) holds a commit that must
    not be pushed, or when a branch has diverged. It changes no ref.
    """
    default, origin = origin_heads(path)
    if default is None:
        raise ProjectsError(f"origin of {path} names no default branch")
    fetch_heads(path)
    known = sorted(set(origin.values()))
    local = {}
    for line in git_text(path, "for-each-ref", "--format=%(objectname) %(refname)", "refs/heads").splitlines():
        commit, _, ref = line.partition(" ")
        local[ref[len("refs/heads/"):]] = commit

    def missing(commit, there):
        return int(git_text(path, "rev-list", "--count", commit, "--not", *there))

    if default in local:
        ahead = missing(local[default], [origin[default]] if default in origin else [])
        if ahead:
            raise ProjectsError(f"branch {default} is ahead of origin/{default} by {ahead} commit(s); "
                                "a transfer never pushes the default branch")
    for name, commit in local.items():
        if name == default or not (name in SHARED_BRANCHES or name.startswith(SHARED_PREFIX)):
            continue
        there = origin.get(name)
        own = missing(commit, [there] if there else known)
        if own:
            state = (f"is ahead of origin/{name} by {own} commit(s)" if there
                     else f"is not on origin and holds {own} commit(s) that origin lacks")
            raise ProjectsError(f"branch {name} {state}; {NEVER_SHARED}")
    names = []
    for name, commit in local.items():
        there = origin.get(name)
        if name == default or commit == there:
            continue
        if there and missing(commit, [there]) and missing(there, [commit]):
            raise ProjectsError(f"branch {name} and origin/{name} have diverged; settle that first")
        if missing(commit, known):
            names.append(name)
    return names, known + [local[name] for name in names]


def left_in_worktrees(path, on_origin):
    """(dirty, detached, warnings): what a transfer leaves behind in the main checkout and each worktree."""
    trees = []
    for block in git_text(path, "worktree", "list", "--porcelain").split("\n\n"):
        fields = dict(line.partition(" ")[::2] for line in block.splitlines())
        if "worktree" in fields and not {"bare", "prunable"} & set(fields) and os.path.isdir(fields["worktree"]):
            trees.append(fields)
    folders = {tree["worktree"] for tree in trees}
    dirty, detached, warnings = [], [], []
    for tree in trees:
        folder = tree["worktree"]
        # Without the optional locks, `git status` does not write the index.
        text = run([git_bin(), "--no-optional-locks", "-C", folder, "status", "--porcelain", "-z", "--no-renames",
                    "--untracked-files=all"]).stdout
        files = [record[3:] for record in text.split("\0") if record]
        # git shows a worktree inside another one as an untracked folder.
        files = [name for name in files if os.path.join(folder, name).rstrip("/") not in folders]
        if files:
            dirty.append({"worktree": folder, "count": len(files), "files": files[:LEFT_FILES]})
        if len(files) > LEFT_FILES:
            warnings.append(f"{folder} has {len(files)} changed files; the list holds the first {LEFT_FILES}")
        if "detached" in tree and int(git_text(path, "rev-list", "--count", tree["HEAD"], "--not", *on_origin)):
            detached.append({"worktree": folder, "commit": tree["HEAD"]})
    return dirty, detached, warnings


def startable_part(card):
    """The name in `STARTABLE` for one card. A card that Hermes does not start gets None or a name that is not there."""
    if card["status"] != "scheduled":
        return card["status"]
    # A `scheduled` card without a deadline stays until `unblock`. Without the key, the deadline is not known.
    return None if card.get("scheduled_until", True) is None else "scheduled with a deadline"


def refuse_startable(home, board, cards, travels=False):
    """Raise when Hermes can still start one of the cards on this machine. The text names each of them.

    `cards` are the open cards of the board. When the board `travels`, a card in `todo` with an open parent is no
    reason: that parent holds the card on the target, too. A card that only the count of its failed runs holds is a
    reason then, because the export sets that count to 0 (contract 12.188).
    """
    parts = []
    held, counted = look_at_holds(home, board, cards) if travels else (set(), [])
    for name, step, setting in STARTABLE:
        ids = [card["id"] for card in cards if startable_part(card) == name and card["id"] not in held]
        # Hermes takes a missing setting as true. The setting is read only when a card needs it.
        if ids and (setting is None or config_get_json(home, setting)[1] is not False):
            parts.append(f"{name}: {', '.join(ids)} ({step})")
    if counted:
        parts.append(f"blocked after failed runs: {', '.join(counted)} (hold each one with 'hermes kanban --board {board} "
                     "schedule <card>', because the move resets the count of its failed runs)")
    if parts:
        raise ProjectsError(f"Hermes can start cards of board {board} on the source machine. " + ". ".join(parts))


# ---- the board of a project moves with it (contract 12.188) ----------------------------------
# `hermes kanban boards export` and `import` carry a board. Nothing here writes to the database of a board.

# Hermes puts a card in one of these states into `triage` when its workspace is a folder or a worktree.
LANDS_IN_TRIAGE = ("ready", "running", "todo", "scheduled")
# The two numbers of an export that depend on its options. The rest depends on the board only.
FILE_COUNTS = ("attachment_files", "log_files")
# A process that looked at the board before its folder moved can leave these empty files beside the marker.
BOARD_LOCKS = {"kanban.db.init.lock", "kanban.db.dispatch.lock"}
# The profiles whose verdict can name a `verdictFile`.
REPORTERS = ("if-auditor", "if-explorer")
REPORTS_STAY = ("the full reports of these cards stay on the source machine: {}. Hermes deletes such a file when nobody "
                "used it for 24 hours. Copy each one that you still need")
BOARD_CHANGED = "the board changed while it moved; run the same command again"
NEWER_BOARD = ("the board {!r} on the target got new rows after a move gave the project to that machine, so it was not "
               "replaced. If the source machine still owns the project, add --no-cards to keep that board")
ROWS_NOT_NOTED = "the rows of board {} were not noted, so a second move does not see new work on it: {}"
TOO_OLD_FOR_CARDS = "the cards stay on the source machine: the projects.py there is too old to carry them"


def board_cards(home, board):
    """All cards of a local board, also the ones that are `done` or `archived`. Raises when it cannot be read."""
    text = run(hermes_argv(home, "kanban", "--board", board, "list", "--archived", "--json"), env=kanban_env(home)).stdout
    try:
        return [{"id": str(c["id"]), "title": str(c.get("title") or ""), "status": str(c["status"]),
                 "assignee": c.get("assignee") or None, "workspace": c.get("workspace_kind"),
                 **({"scheduled_until": c["scheduled_until"]} if "scheduled_until" in c else {})}
                for c in json.loads(text)]
    except (ValueError, KeyError, TypeError, AttributeError):
        raise ProjectsError(f"unexpected output from 'hermes kanban --board {board} list'")


def only_open(cards):
    return [card for card in cards if card["status"] not in CLOSED_STATUSES]


def blocked_for_good(events):
    """True when Hermes keeps a blocked card without a look at the count of its failed runs.

    This is the rule of `_has_sticky_block` in `hermes_cli/kanban_db.py`. `events` has the oldest one first.
    """
    last = next((e["kind"] for e in reversed(events) if e["kind"] in ("blocked", "unblocked")), None)
    if last == "blocked":
        return True
    trip = next((e for e in reversed(events) if e["kind"] in ("gave_up", "unblocked")), None)
    return trip is not None and trip["kind"] == "gave_up" and (trip.get("payload") or {}).get("sticky") is True


def look_at_holds(home, board, cards):
    """(the cards in `todo` with a parent among the open `cards`, the blocked ones that an export sets free)."""
    def holds(card):
        text = run(hermes_argv(home, "kanban", "--board", board, "show", card["id"], "--json"),
                   env=kanban_env(home)).stdout
        try:
            shown = json.loads(text)
            return bool({str(parent) for parent in shown["parents"]} & known) if card["status"] == "todo" \
                else blocked_for_good(shown["events"])
        except (ValueError, KeyError, TypeError, AttributeError):
            raise ProjectsError(f"unexpected output from 'hermes kanban --board {board} show {card['id']}'")

    known, asked = {card["id"] for card in cards}, [card for card in cards if card["status"] in ("todo", "blocked")]
    with concurrent.futures.ThreadPoolExecutor(max_workers=KANBAN_JOBS) as pool:
        found = list(zip(asked, pool.map(holds, asked)))
    return ({card["id"] for card, held in found if held and card["status"] == "todo"},
            [card["id"] for card, held in found if not held and card["status"] == "blocked"])


def verdict_files(home, board, cards):
    """[(card, path)] of each full report of an auditor or explorer card that is a file of this machine (12.205).

    The path is the `verdictFile` of the last run, as `cards.py` reads it. It is in the scratch folder of a profile.
    """
    def report(card):
        text = run(hermes_argv(home, "kanban", "--board", board, "show", card["id"], "--json"),
                   env=kanban_env(home)).stdout
        try:
            runs = json.loads(text).get("runs") or []
            name = ((runs[-1].get("metadata") or {}) if runs else {}).get("verdictFile")
            return name if isinstance(name, str) and os.path.isabs(name) and os.path.isfile(name) else None
        except (ValueError, KeyError, TypeError, AttributeError):       # a verdict of another form names no file
            return None

    asked = [card for card in cards if card["assignee"] in REPORTERS]
    with concurrent.futures.ThreadPoolExecutor(max_workers=KANBAN_JOBS) as pool:
        return [(card["id"], name) for card, name in zip(asked, pool.map(report, asked)) if name]


def card_rows(cards):
    """The open cards for the output of a move. `lands` is the state that the import gives the card."""
    return [{"id": card["id"], "title": card["title"], "status": card["status"],
             "lands": "triage" if card["workspace"] in ("dir", "worktree") and card["status"] in LANDS_IN_TRIAGE
             else card["status"], "assignee": card["assignee"]} for card in only_open(cards)]


def target_checks(rows):
    """What the target must know of these cards: the ones that its settings could start, and the assignees."""
    return {"review": [row["id"] for row in rows if row["lands"] == "review"],
            "triage": [row["id"] for row in rows if row["lands"] == "triage"],
            "assignees": sorted({row["assignee"] for row in rows if row["assignee"]})}


def refuse_start_on_target(home, board, cards):
    """Raise when Hermes would start one of the cards here after the import. `cards` is from `target_checks`."""
    parts = []
    for name, setting in (("review", "kanban.review_dispatch"), ("triage", "kanban.auto_decompose")):
        if cards[name] and config_get_json(home, setting)[1] is not False:
            parts.append(f"{name}: {', '.join(cards[name])} (set {setting} to false there)")
    if parts:
        raise ProjectsError(f"Hermes would start cards of board {board} on the target machine. " + ". ".join(parts))


def missing_profiles(home, names):
    """The names that are no profile of this machine. Hermes keeps such a name on the card and starts nothing for it."""
    folder = hermes_root(home) / "profiles"
    return [name for name in names
            if name != "default" and not (PROFILE_NAME.match(name) and (folder / name).is_dir())]


def target_folder(home, entry, slug, client, dest):
    """The clone folder of the project on this machine, also before the step `take` makes it."""
    if entry is not None:
        return Path(entry["path"])
    if dest:
        return absolute(dest)
    found = ensure_client(load_registry(home), check_name(client, "client"))        # only in memory
    return default_dest(found, slug, load_settings(home)[1])


def boards_folder(home):
    return kanban_root(home) / "kanban" / "boards"


def retired_folders(home, board):
    """The folders of the retired boards of this name, the oldest one first. Hermes ends each name with the time."""
    found = []
    for path in (boards_folder(home) / "_archived").glob(f"{board}-*"):
        match = re.fullmatch(re.escape(board) + r"-(\d{9,})(?:-(\d{1,3}))?", path.name)
        if match:
            found.append((int(match[1]), int(match[2] or 0), str(path)))
    return [path for _, _, path in sorted(found)]


def retire_board(home, board):
    """Archive a local board with `boards rm`, which moves its whole folder. Returns the new folder, or None."""
    before = retired_folders(home, board)
    run(hermes_argv(home, "kanban", "boards", "rm", board), env=kanban_env(home))
    new = [path for path in retired_folders(home, board) if path not in before]
    return new[-1] if new else None


def board_is_retired(home, board):
    """True when a local board was archived. A `boards rm` that was killed can have left no marker of it."""
    meta = list_boards(home).get(board)
    if meta is None:
        return not (boards_folder(home) / board).exists() and bool(retired_folders(home, board))
    return bool(meta.get("archived"))


def is_marker(place):
    """True when the folder holds only what `boards rm` leaves at the old place of a board."""
    try:
        names = {path.name for path in place.iterdir()} - BOARD_LOCKS
        return names == {"board.json"} and json.loads(
            (place / "board.json").read_text(encoding="utf-8-sig")).get("archived") is True
    except (OSError, ValueError, AttributeError):
        return False


def board_note_path(home, slug):
    return home / "issue-flow" / f"retired-board-{slug}.json"


def read_board_note(home, slug):
    """[{"folder", "open"}]: the boards that a move to this machine retired, and their open cards.

    A move that stops after `boards rm` has only this file to say which cards the old board had.
    """
    try:
        rows = read_json_object(board_note_path(home, slug), "the note on the retired boards").get("retired")
    except ProjectsError:
        return []
    return [row for row in rows if isinstance(row, dict) and isinstance(row.get("open"), list)] \
        if isinstance(rows, list) else []


def forget_board_note(home, slug):
    # A note that stays only names an old board once more in a later move, so a failure stops nothing.
    with suppress(OSError):
        board_note_path(home, slug).unlink()


def board_rows_path(home, slug):
    return home / "issue-flow" / f"board-rows-{slug}.json"


def read_board_rows(home, slug):
    """The numbers of rows that the board had when a move brought the project here, or None without a note of them."""
    try:
        rows = read_json_object(board_rows_path(home, slug), "the note on the rows of the board").get("rows")
    except ProjectsError:
        return None
    return rows if isinstance(rows, dict) else None


def note_board_rows(home, slug, counts):
    rows = {key: value for key, value in counts.items() if key not in FILE_COUNTS}
    write_json_atomic(board_rows_path(home, slug), {"version": 1, "rows": rows})


def forget_board_rows(home, slug):
    # A note that stays can only refuse a board that `board-in` would replace.
    with suppress(OSError):
        board_rows_path(home, slug).unlink()


def refuse_newer_board(home, entry, incoming):
    """Raise when the board here got a row after a move gave the project to this machine (contract 12.205).

    Two machines can each call a move of one project. The later `board-in` then finds the board on which the new owner
    works. A move that stopped and runs again finds the rows that its first run left.
    """
    board = entry["board"]
    meta, known = list_boards(home).get(board), read_board_rows(home, entry["slug"])
    if owner_of(entry) != "local" or known is None or meta is None or meta.get("archived"):
        return
    found = export_board(home, board, "--no-attachments")[1]
    # A later Hermes can count one more table. That alone is no new row.
    if any(value != found.get(key, value) or incoming.get(key, value) < value for key, value in known.items()):
        raise ProjectsError(NEWER_BOARD.format(board))


def backup_of(home, slug, folder):
    """The newest backup of a clear (contract 12.191) that has the board of this folder, or None."""
    wanted = f"{os.path.basename(folder)}/kanban.db"
    for path in sorted((home / "issue-flow" / "backups").glob(f"{slug}-*.tar.gz"), reverse=True):
        # The slug `a` is also the start of the slug `a-b`.
        if not re.fullmatch(re.escape(slug) + r"-\d{8}T\d{6}Z\.tar\.gz", path.name):
            continue
        with suppress(tarfile.TarError, OSError, EOFError, zlib.error), tarfile.open(path, mode="r:gz") as archive:
            if any(member.name == wanted for member in archive):
                return str(path)
    return None


def old_boards(home, slug, note):
    """[{"folder", "backup", "open"}]: where each board of `note` is now.

    A clear can have deleted the folder since the note was written. Then `folder` is None, and `backup` is the archive
    that has the board, or None (contract 12.205).
    """
    boards = []
    for row in note:
        folder = row.get("folder")
        there = bool(folder) and os.path.isdir(folder)
        boards.append({"folder": folder if there else None,
                       "backup": backup_of(home, slug, folder) if folder and not there else None, "open": row["open"]})
    return boards


def not_arrived(boards, ids):
    """(the folder for `retired.target` or None, the `boards` with the open cards that are not in `ids`)."""
    left = [{**row, "open": [card for card in row["open"] if card not in ids]} for row in boards]
    left = [row for row in left if row["open"]]
    folders = [row["folder"] for row in (left or boards) if row["folder"]]
    return (folders[0 if left else -1] if folders else None), left


def place_of(row):
    """Where a retired board is, as the end of a sentence."""
    return f"is in {row['folder']}" if row["folder"] else f"is in the backup {row['backup']}" if row.get("backup") \
        else "is not there any more"


def board_file_command(home, file, *words):
    """The JSON object of `hermes kanban boards ...` for a board archive. No error names a temporary file or a token."""
    # Hermes makes its own temporary files below the folder of `file`, so they go away with it.
    env = dict(kanban_env(home), TMPDIR=str(file.parent))
    try:
        out = json.loads(run(hermes_argv(home, "kanban", "boards", *words, "--json"), env=env).stdout)
    except ValueError:
        out = None
    except ProjectsError as error:
        text = re.sub(re.escape(str(file.parent)) + r"[^\s'\":,;]*", "<temporary file>", str(error))
        raise ProjectsError(TOKENS.sub("***", SECRET_VALUES.sub(r"\1***", text)))
    if not isinstance(out, dict) or not isinstance(out.get("counts"), dict) or not isinstance(out["counts"].get("tasks"), int):
        raise ProjectsError(f"unexpected output from 'hermes kanban boards {words[0]}'")
    return out


def export_board(home, board, *options):
    """(the bytes of the archive, its counts) of a local board."""
    with tempfile.TemporaryDirectory(prefix="issue-flow-board-") as folder:
        file = Path(folder).resolve() / "board.tar.gz"
        counts = board_file_command(home, file, "export", board, "-o", str(file), *options)["counts"]
        return file.read_bytes(), counts


def step_board_out(home, request):
    """Give the board of the project as an archive. It changes nothing."""
    board = find(load_registry(home), request["slug"])["board"]
    data, counts = export_board(home, board)
    # The look comes after the export: a card that could start before it is then seen.
    cards = board_cards(home, board)
    refuse_startable(home, board, only_open(cards), travels=True)
    return {"archive": base64.b64encode(data).decode("ascii"), "sha256": hashlib.sha256(data).hexdigest(),
            "counts": counts, "open": card_rows(cards)}


def read_board_archive(board, text, sha256):
    """Return the archive bytes and the row counts after import. Refuse an incomplete or unreadable archive."""
    try:
        data = base64.b64decode(text, validate=True)
    except (ValueError, TypeError):
        data = b""
    if hashlib.sha256(data).hexdigest() != sha256:
        raise ProjectsError(f"the archive of board {board!r} did not arrive whole: it has another SHA-256")
    try:
        with tarfile.open(fileobj=io.BytesIO(data), mode="r:gz") as archive:
            members = {member.name.partition("/")[2]: member for member in archive if member.isfile()}
            if "kanban.db" in members:
                counts = json.load(archive.extractfile(members["manifest.json"]))["counts"]
                if isinstance(counts, dict) and all(type(n) is int and n >= 0 for n in counts.values()):
                    # Hermes adds one `imported` event per task. A kill can prevent us from reading its answer.
                    counts["task_events"] += counts["tasks"]
                    return data, counts
    except (tarfile.TarError, OSError, EOFError, zlib.error, KeyError, TypeError, ValueError):
        pass
    raise ProjectsError(f"the archive of board {board!r} cannot be read")


def finish_retirement(home, slug, board, meta):
    """Complete the note after a kill, before an import or a clear takes the folder away."""
    note = read_board_note(home, slug)
    if note and note[-1].get("folder") is None:
        folders = retired_folders(home, board)
        if (meta is None or meta.get("archived")) and folders:
            note[-1]["folder"] = folders[-1]
            write_json_atomic(board_note_path(home, slug), {"version": 1, "retired": note})
        else:
            note.pop()
    return note


def free_board_name(home, slug, board):
    """Retire a board of this name that is here, so that the import can take the name. Returns the note of this move."""
    place = boards_folder(home) / board
    meta = list_boards(home).get(board)
    note = finish_retirement(home, slug, board, meta)
    if meta is not None and not place.exists():
        raise ProjectsError(f"the folder of board {board!r} on the target is not {place}")
    if not place.exists():
        return note
    if not (meta or {}).get("archived"):
        # Without `board.json`, Hermes knows no such board: an import that was stopped left the folder.
        cards = open_cards(home, board) if meta is not None else []
        running = [card["id"] for card in cards if card["status"] == "running"]
        if running:         # its worker would lose the board
            raise ProjectsError(f"cards of the old board {board} run on the target: {', '.join(running)}; wait for them")
        note.append({"folder": None, "open": [card["id"] for card in cards]})
        write_json_atomic(board_note_path(home, slug), {"version": 1, "retired": note})
        note[-1]["folder"] = retire_board(home, board)
        write_json_atomic(board_note_path(home, slug), {"version": 1, "retired": note})
    # The one call that deletes. So the look at the folder itself stands directly before it.
    if not is_marker(place):
        raise ProjectsError(f"the folder {place} on the target holds more than the marker of an archived board; "
                            "nothing was deleted, so look at it and move it away")
    run(hermes_argv(home, "kanban", "boards", "rm", "--delete", board), env=kanban_env(home))
    return note


def step_board_in(home, request):
    """Import the board of the project under its own name. A board of this name that is here is retired first."""
    slug, board = check_name(request["slug"], "slug"), check_board(request["board"])
    entry = next((e for e in load_registry(home)["projects"] if e.get("slug") == slug), None)
    folder = board_state(home, board, target_folder(home, entry, slug, request["client"], request["dest"]))[1]
    if folder:
        raise ProjectsError(OTHER_FOLDER.format(board, folder))
    refuse_start_on_target(home, board, request["cards"])       # a card or a setting can have changed since `inspect`
    data, incoming = read_board_archive(board, request["archive"], request["sha256"])
    # With the lock of the registry, no step `take` of another move makes this machine the owner between the look and
    # the import.
    with registry_lock(home):
        entry = next((e for e in load_registry(home)["projects"] if e.get("slug") == slug), None)
        if entry is not None:
            refuse_newer_board(home, entry, incoming)
        note = free_board_name(home, slug, board)
        note_board_rows(home, slug, incoming)
        with tempfile.TemporaryDirectory(prefix="issue-flow-board-") as tmp:
            file = Path(tmp).resolve() / "board.tar.gz"
            file.write_bytes(data)
            out = board_file_command(home, file, "import", str(file), "--as", board)
        if out.get("board") == board:
            with suppress(OSError):         # the counts from the manifest stay if the second write fails
                note_board_rows(home, slug, out["counts"])
    boards = old_boards(home, slug, note)
    if out.get("board") != board or out["counts"]["tasks"] != request["tasks"]:
        old = next((row for row in boards if row["open"]), boards[-1] if boards else None)
        raise ProjectsError(f"Hermes imported board {board!r} as {out.get('board')!r} with {out['counts']['tasks']} of "
                            f"{request['tasks']} cards; "
                            + (f"the old board of the target {place_of(old)}" if old else "the target had no old board"))
    cards = board_cards(home, board)
    retired, left = not_arrived(boards, {card["id"] for card in cards})
    return {"cards": len(cards), "lands": {card["id"]: card["status"] for card in only_open(cards)},
            "noProfile": missing_profiles(home, request["cards"]["assignees"]), "retired": retired, "left": left}


def board_output(tasks, rows, lands, no_profile, source, target, left):
    """The key `board` of the output of a move."""
    return {"cards": tasks,
            "open": [{"id": row["id"], "title": row["title"], "status": row["status"],
                      "lands": lands.get(row["id"], row["lands"]), "assignee": row["assignee"],
                      "assigneeHere": row["assignee"] not in no_profile} for row in rows],
            "retired": {"source": source, "target": target}, "leftOnOldBoard": [card for row in left for card in row["open"]]}


def left_warnings(left):
    return [f"target: these open cards were only on the old board of the target: {', '.join(row['open'])}. "
            f"That board {place_of(row)}" for row in left]


HAND_OFF_KEYS = ("idea", "component")     # what a hand-off adds to an entry; a transfer keeps them
# A transfer keeps these too. They name the messages that are in the channel already, so no second one is posted.
TRANSFER_KEYS = (*HAND_OFF_KEYS, "discordGuide", "discordFirst", "discordStatus", "discordQuestions", "hold")
TAKEN_FIELDS = ("client", "discordChannel", "notifyTarget")     # `take` writes these over an entry of the target


def taken_values(entry):
    return {field: entry.get(field) or None for field in TAKEN_FIELDS}


def written_over(found, checked):
    """The list `replaces` (contract 12.95), from the answers of `inspect` of the source and of the target.

    An older projects.py gives no `values`. A target without an entry has none either.
    """
    new, old = found.get("values"), checked.get("values")
    if checked["done"] or not new or not old:       # `done`: the step `take` keeps the entry of the target
        return []
    return [{"field": field, "old": old[field], "new": new[field]} for field in TAKEN_FIELDS if old[field] != new[field]]


def inspect_source(home, request):
    slug, target = request["slug"], request["target"]
    entry = next((e for e in load_registry(home)["projects"] if e.get("slug") == slug), None)
    if entry is None:
        raise ProjectsError(f"no project with slug {slug!r} on the source machine")
    owner = owner_of(entry)
    if owner not in ("local", target):
        raise ProjectsError(f"project {slug!r} is not owned by the source machine; its owner there is {owner!r}")
    board, travels = entry["board"], request.get("cards") is True
    # An archived board is one that an earlier run of this move retired. `run_move` asks the target whether it is there.
    retired = board_is_retired(home, board)
    everything = board_cards(home, board) if travels and not retired else []
    cards = [] if retired else only_open(everything) if travels else open_cards(home, board)
    refuse_startable(home, board, cards, travels)
    path = Path(entry["path"])
    forge_of(path)                          # raises for a folder that is not a clone with an `origin`
    refuse_other_push_address(path)
    push, on_origin = branches_to_push(path)
    dirty, detached, warnings = left_in_worktrees(path, on_origin)
    reports = verdict_files(home, board, everything)
    if reports:
        warnings.append(REPORTS_STAY.format(", ".join(f"{card} ({name})" for card, name in reports)))
    return {"origin": url_without_user(origin_url(path)), "given": owner == target, "push": push,
            "project": {**{key: entry.get(key) for key in ("client", "board", "discordChannel", "notifyTarget")},
                        # Without a null: the first message that is not posted yet stays the work of this machine.
                        **{key: entry[key] for key in TRANSFER_KEYS if entry.get(key) is not None},
                        # Also as null: the target then takes away a hold that was released here (contract 12.189).
                        "hold": entry.get("hold")},
            "values": taken_values(entry), "key": project_key(entry),
            "keepsRecord": True,
            "carriesBoard": True, **({"boardRetired": True} if retired else {}),
            **({"cards": {"ids": [c["id"] for c in everything], "open": card_rows(cards)}} if travels else {}),
            "left": {"dirty": dirty, "detached": detached, "cards": [c["id"] for c in cards]}, "warnings": warnings}


def no_binding(home):
    """Why this machine cannot bind a channel, or None. It makes the edits of `bind_channel` only in memory."""
    probe = "1" * 18        # a channel id that no list has
    try:
        settings = load_settings(home)[1]
        need_pm_profile(home, settings)
        route_guild(settings)
        routes_get(home)
        text = read_config_text(config_file(home)) or ""
        edit_channel_prompt(text, probe, "x")
        if settings["discord"]["freeResponse"]:
            raw = free_read(home)
            free_ids(raw)
            if isinstance(raw, list):
                edit_free_list(text, probe, True)
    except (ProjectsError, ValueError, OSError, http.client.HTTPException) as error:
        return str(error)
    return None


def inspect_target(home, request):
    """{"done": whether an earlier transfer gave the project to this machine already, "keepsIdea": true, "values"}.

    `keepsIdea` says that the step `take` of this version stores `HAND_OFF_KEYS` (contract 12.35), and `keepsHold`
    that it stores `hold` (contract 12.189).
    `values` holds the `TAKEN_FIELDS` of the entry here (contract 12.95), and `hold` its hold or null. Both are
    missing without an entry.
    With `channel` in the request, `noChannel` is the reason why a channel cannot be bound here, or null (contract 12.168).
    `carriesBoard` and the other keys of `inspect_target_board` are of contract 12.188.
    """
    slug = request["slug"]
    entry = next((e for e in load_registry(home)["projects"] if e.get("slug") == slug), None)
    if entry is None:
        return {"done": False, "keepsIdea": True, "keepsHold": True, "keepsRecord": True,
                **({"noChannel": no_binding(home)} if request.get("channel") else {}),
                **inspect_target_board(home, request, None)}
    origin = origin_url(Path(entry["path"])) if is_git_repo(Path(entry["path"])) else None
    if origin:
        same = same_url(url_without_user(origin), request["origin"])
    else:
        forge = entry.get("forge") or {}
        same = (forge.get("owner"), forge.get("repo")) == owner_repo(request["origin"])
    if not same or entry.get("board") != request["board"]:
        raise ProjectsError(f"project {slug!r} on the target is another project")
    # The source gave the project away in an earlier transfer. Its registry does not know a later owner.
    if request["given"] and owner_of(entry) != "local":
        raise ProjectsError(f"project {slug!r} on the target is owned by {owner_of(entry)!r}; "
                            "the source gave it away before")
    return {"done": request["given"], "keepsIdea": True, "keepsHold": True, "keepsRecord": True,
            "values": taken_values(entry), "hold": entry.get("hold"), "runsHere": owner_of(entry) == "local",
            **inspect_target_board(home, request, entry)}


def inspect_target_board(home, request, entry):
    """What this target says about the board of the project (contract 12.188). It writes nothing.

    `oldOpen` holds the open cards of the board that a move would retire here, and `noProfile` the assignees that are
    no profile here. When the source retired its board already, `arrived` holds that board as it is here, or null.
    """
    out, cards = {"carriesBoard": True}, request.get("cards")
    done = entry is not None and request["given"]       # an earlier transfer is complete, so no board comes
    board = request.get("board")        # the hand-off looks at the target without one (contract 12.35)
    if request.get("boardRetired") is True:
        # Only a move that stopped in its step `release` leaves a retired board there and an owner here. With a note, a
        # complete move did not come to its step `back`.
        note, meta = read_board_note(home, request["slug"]), list_boards(home).get(board)
        out["arrived"] = None
        if (entry is not None and owner_of(entry) == "local" and meta is not None and not meta.get("archived")
                and (note or not done)):
            found = board_cards(home, board)
            rows = card_rows(found)
            retired, left = not_arrived(old_boards(home, request["slug"], note), {card["id"] for card in found})
            out["arrived"] = {"cards": len(found), "open": rows, "retired": retired, "left": left,
                              "noProfile": missing_profiles(home, target_checks(rows)["assignees"])}
    elif isinstance(cards, dict) and not done:
        refuse_start_on_target(home, board, cards)
        meta = list_boards(home).get(board)
        folder = target_folder(home, entry, request["slug"], cards["client"], cards["dest"])
        # The step `board-in` refuses a board of another folder. Its cards are of another project.
        shown = meta is not None and not meta.get("archived") and not other_workdir(meta, folder)
        out["oldOpen"] = [card["id"] for card in open_cards(home, board)] if shown else []
        out["noProfile"] = missing_profiles(home, cards["assignees"])
    return out


def step_inspect(home, request):
    return inspect_source(home, request) if request["side"] == "source" else inspect_target(home, request)


def step_push(home, request):
    path = Path(find(load_registry(home), request["slug"])["path"])
    names = branches_to_push(path)[0]
    if names:
        # A second run leaves out a branch whose commits are on another branch of origin. With --atomic, origin takes
        # all branches or none, so the next run finds the same list.
        git_push(path, "--atomic", "--no-follow-tags", "origin",
                 *(f"refs/heads/{name}:refs/heads/{name}" for name in names))
    return {"pushed": names}


def board_state(home, board, path):
    """(whether the board is archived, the other folder that it belongs to or None) for the folder `path`."""
    meta = list_boards(home).get(board) or {}
    return bool(meta.get("archived")), other_workdir(meta, path)


OTHER_FOLDER = "the board {!r} on the target belongs to another folder: {}"


def check_target_board(home, board, path):
    """Refuse a board that `ensure_board` would refuse. A transfer has no --board, so the text is another one."""
    archived, folder = board_state(home, board, path)
    if archived:
        raise ProjectsError(f"the board {board!r} on the target is archived; restore or delete it there first")
    if folder:
        raise ProjectsError(OTHER_FOLDER.format(board, folder))


def step_take(home, request):
    """Make this machine the owner: the steps of `add --clone`, or those of `set --owner local`.

    With `backLater` in the request, no card gets the `Back:` comment here. The caller runs the step `back`
    after the source is silent (contract 12.185).
    """
    slug, origin, dest, project = request["slug"], request["origin"], request["dest"], request["project"]
    later = request.get("backLater") is True
    channel, notify = project["discordChannel"], project["notifyTarget"]
    data = load_registry(home)
    entry = next((e for e in data["projects"] if e.get("slug") == slug), None)
    if entry is None:
        client = ensure_client(data, check_name(project["client"], "client"))
        check_target_board(home, project["board"],
                           absolute(dest) if dest else default_dest(client, slug, load_settings(home)[1]))
        argv = ["add", f"--slug={slug}", f"--client={project['client']}", f"--clone={origin}",
                f"--board={project['board']}"]
        argv += [f"{option}={value}" for option, value in
                 (("--dest", dest), ("--discord-channel", channel), ("--notify-target", notify)) if value]
        argv += [] if channel else ["--no-discord"]      # a move makes no channel (contract 12.168)
        parsed = build_parser().parse_args(argv)
        parsed.guide = project.get("discordGuide")
        parsed.held = project.get("hold")   # before the channel is bound, so that the first prompt has the hold
        out = cmd_add(home, parsed)
        if not out["created"]["clone"]:     # a clone of an earlier run lacks what the source pushed since
            git_text(out["project"]["path"], "fetch", "--quiet", "origin")
        if channel and not notify:          # `add` takes the channel as the notify target when none is given
            change_project(home, build_parser().parse_args(["set", f"--slug={slug}", "--notify-target=none"]))
        # `add` stores `discordGuide`. The other keys of the transfer are written here.
        kept = {key: project[key] for key in TRANSFER_KEYS if key not in ("discordGuide", "hold") and key in project}
        if kept:
            with registry_lock(home):
                data = load_registry(home)
                find(data, slug).update(kept)
                write_json_atomic(registry_path(home), data)
        if not later:
            say_back(home, out)             # a board of an earlier entry can be there
        return record_step(home, "received", "take", request, take_output(
            out, out["created"], rows_of_new_owner(home, slug, project["board"]), later))
    path = Path(entry["path"])
    check_target_board(home, entry["board"], path)
    warnings = []
    if dest and absolute(dest) != path:
        warnings.append(f"the project is at {path} already; --dest was not used")
    created = {"clone": clone_repository(origin, path), "board": False}
    git_text(path, "fetch", "--quiet", "origin")
    with registry_lock(home):
        data = load_registry(home)
        entry = find(data, slug)
        if request["keep"]:                 # after a complete transfer the entry of the target is the newer one
            project = dict(entry)
            channel, notify = entry.get("discordChannel"), entry.get("notifyTarget")
        elif (owner_of(entry) == "local" and "targetHold" in request
              and entry.get("hold") not in (request["targetHold"], project.get("hold"))):
            raise ProjectsError(HOLD_CHANGED)
        for other in data["projects"]:
            if channel and other is not entry and other.get("discordChannel") == channel:
                raise ProjectsError(f"project {other.get('slug')!r} already uses discord channel {channel}")
        created["board"] = ensure_board(home, entry["board"], path)
        old_channel, change = entry.get("discordChannel"), {}
        if old_channel and old_channel != channel:
            change = unbind_channel(home, slug, old_channel, keep_route=bool(channel),
                                    ignore=False if entry.get("discordIgnored") else None)
        if old_channel != channel:              # these keys are about the other channel
            entry.pop("discordFirst", None)
            entry.pop("discordGuide", None)
            entry.pop("discordStatus", None)
            entry.pop("discordQuestions", None)
            entry.pop("discordIgnored", None)
        ensure_client(data, check_name(project["client"], "client"))
        held = entry.get("hold")
        entry.update(client=project["client"], discordChannel=check_channel(channel) if channel else None,
                     notifyTarget=check_notify(notify) if notify else None,
                     **{key: project[key] for key in TRANSFER_KEYS if key in project})
        # A null says that the source released it. It counts only for an entry that was away: one that runs here
        # already can have a newer hold, from after a run that failed. An older source sends no key at all.
        if "hold" in project and project["hold"] is None and owner_of(entry) == "local":
            entry["hold"] = held
        if not entry.get("hold"):
            entry.pop("hold", None)
        elif is_git_repo(path):
            # `change_owner` binds the channel before it writes the local file, and `cards.py` reads that file.
            write_local_file(path, entry["board"], entry.get("notifyTarget"), owner_of(entry), slug, entry["hold"])
        settings = load_settings(home)[1]
        # A run before this one can have added the entry and stopped later. Then the channel can be new here.
        own = owner_of(entry) != "local" and old_channel == channel
        out, bound = change_owner(home, settings, data, entry, "local")
    add_gateway(home, out, change, bound)
    out = come_back(home, settings, out, own, comment=not later)
    warnings += rows_of_new_owner(home, slug, entry["board"])       # after the comments of `come_back`
    return record_step(home, "received", "take", request, take_output(out, created, warnings, later))


def rows_of_new_owner(home, slug, board):
    """Note the rows of the board when no step did it. Returns the warnings. A move without its board comes here."""
    if read_board_rows(home, slug) is not None:
        return []
    try:
        note_board_rows(home, slug, export_board(home, board, "--no-attachments")[1])
    except (ProjectsError, OSError) as error:
        return [ROWS_NOT_NOTED.format(board, os_reason(error) if isinstance(error, OSError) else error)]
    return []


def take_output(out, created, warnings, later):
    said = {"backLater": True} if later else {"commentedBack": out.get("commentedBack", [])}
    return {"target": {"path": out["project"]["path"], "board": out["project"]["board"], "created": created},
            **said, "gateway": out.get("gateway"), "warnings": warnings + out.get("warnings", [])}


def step_back(home, request):
    """Write the `Back:` comments of a transfer. It writes nothing in the registry (contract 12.185)."""
    out = say_back(home, {"project": find(load_registry(home), request["slug"])})
    forget_board_note(home, request["slug"])        # the move is complete, and the caller has what the note said
    return record_step(home, "received", "back", request,
                       {"commentedBack": out.get("commentedBack", []), "warnings": out.get("warnings", [])})


def refuse_changed_hold(entry, request):
    """Raise when the hold of the project is not the one that `inspect` of this move saw (contracts 12.189 and 12.205).

    The lock of a move is on the calling machine only, so this machine can set or release its hold during the move.
    """
    if "hold" in request and entry.get("hold") != request["hold"]:
        raise ProjectsError(HOLD_CHANGED)


def step_release(home, request):
    """Ignore the channel, retire the board or comment on its open cards, and give the project to the target.

    `counts` in the request is of the export that the target has: then the board moved, and it is retired here
    (contract 12.188). Without it, the cards stay and get the comment. The owner is written last.
    """
    slug, target = request["slug"], request["target"]
    board, text, commented = find(load_registry(home), slug)["board"], MOVED.format(target), []
    refuse_changed_hold(find(load_registry(home), slug), request)
    counts, retired = request.get("counts"), None
    travelled = isinstance(counts, dict)
    gone = board_is_retired(home, board)        # an earlier run stopped after `boards rm`
    cards = [] if gone else open_cards(home, board)
    refuse_startable(home, board, cards, travelled)     # a card can have started while the steps before this one ran
    if travelled and not gone:
        now_here = export_board(home, board, "--no-attachments")[1]
        if any(counts.get(key) != now_here.get(key) for key in {*counts, *now_here} - {*FILE_COUNTS}):
            raise ProjectsError(BOARD_CHANGED)
    # First the channel: the target answers there since `take`, and the comments of many cards need minutes.
    with registry_lock(home):
        data = load_registry(home)
        entry = find(data, slug)
        refuse_changed_hold(entry, request)     # the export before this can need minutes
        if entry.get("discordChannel"):
            ignore_channel(home, data, entry)
    for card in [] if travelled else cards:
        if newest_mark(card_comments(home, board, card["id"])) != text:
            add_comment(home, board, card["id"], text)
            commented.append(card["id"])
    if gone:
        retired = (retired_folders(home, board) or [None])[-1]
    elif travelled:
        retired = retire_board(home, board)
    with registry_lock(home):
        data = load_registry(home)
        # `set --hold` needs this lock too, and it refuses a project of another owner. So no hold is lost after this look.
        refuse_changed_hold(find(data, slug), request)
        out, change = change_owner(home, load_settings(home)[1], data, find(data, slug), target)
    forget_board_note(home, slug)
    add_gateway(home, out, change)
    said = {"commented": commented, **({"retired": retired} if gone or travelled else {}),
            "gateway": out.get("gateway"), "warnings": out.get("warnings", [])}
    return record_step(home, "given", "release", request, said,
                       {"retired": retired, "leftOnOldBoard": []} if retired else None)


# ---- the records of a move (contract 12.190) -------------------------------------------------
# Each machine keeps one record as the source (`given`) and one as the target (`received`). A record is for a
# reader. No step decides by it whether work is done: the registry and the board decide that.

RECORD_KINDS = ("given", "received")
RECORD_STEPS = ("take", "release", "back")
RECORD_TIME = re.compile(r"\d{4}-\d\d-\d\dT\d\d:\d\d:\d\dZ")
RECORD_RUN = re.compile(r"[0-9a-f]{16}")
NOT_WRITTEN = "the record of the move cannot be written: {}"
NOT_FINISHED = "{}: the record of the move was not finished there: {}"
COPY_FILES = "copy the files that git does not hold, such as .env"
RESTART_ITEM = "restart the gateway: {}"
BACKUP_ITEM = "look at the backup of the old board: {} cards are not on the new one"
OLD_BOARD_ITEM = "look at the old board: {} cards are not on the new one"


def record_path(home, slug, kind):
    return home / "issue-flow" / "transfers" / f"{slug}.{kind}.json"


def read_record(home, slug, kind):
    """The record of this kind, or None when no file can be read or it is of another project (contract 12.106)."""
    try:
        record = read_json_object(record_path(home, slug, kind), "the record of the move")
    except ProjectsError:
        return None
    return None if record.get("version") != 1 or of_another_project(home, slug, record) else record


def last_record(home, slug):
    """The newer one of the two records, or None."""
    found = []
    for kind in RECORD_KINDS:
        record = read_record(home, slug, kind)
        if not record:
            continue
        try:
            written = record_path(home, slug, kind).stat().st_mtime_ns
        except OSError:         # `remove` deleted it after the read
            continue
        # Two moves can end in one second. Then the time of the file decides.
        found.append((str(record.get("at")), written, record))
    return max(found, key=lambda row: row[:2])[2] if found else None


def matching(value, pattern):
    """`value` when it is a text that `pattern` allows, else None. A request comes from another machine."""
    return value if isinstance(value, str) and pattern.fullmatch(value) else None


def machine_name_of(value):
    """The name of a machine for a record, or None. A record never says `local`.

    A saved machine without an id has its host as the id, and that can be an IP address.
    """
    name = None if value == "local" else matching(value, MACHINE_ID)
    return name and record_text(name)


# As `SECRET_VALUES`, and also a name in quotes as in JSON, a value in quotes, and the word before a token in a header.
RECORD_SECRET = re.compile(
    r"(?i)((?:authorization|token|password|secret|api[_-]?key)[\"']?\s*[=:]\s*(?:(?:bearer|basic|bot|token)\s+)?"
    r"|bearer\s+)(?:\"[^\"]*\"|'[^']*'|\S+)")
DISCORD_TOKEN = re.compile(r"(?<![\w-])[\w-]{23,30}\.[\w-]{6,7}\.[\w-]{27,}")
# Words of letters with `_` between them. One word, or a digit, can be a credential in capitals.
VARIABLE_NAME = re.compile(r"[A-Z]+(?:_[A-Z]+)+")
# Two colons or more, with the zone of a link address. A word before it, as in `std::string`, is no address.
IPV6_FORM = re.compile(r"(?<!\w)[0-9a-fA-F.]*:[0-9a-fA-F.]*:[0-9a-fA-F.:]*(?:%[\w.-]*\w)?(?!\w)")
# Four numbers, also with a port behind them. Five numbers are no address.
IPV4_FORM = re.compile(r"(?<!\d)(?<!\d\.)(?:\d{1,3}\.){3}\d{1,3}(?!\.?\d)")


def hidden_address(match):
    """`<address>` for an IP address. A time looks alike, and it stays.

    A dot or a colon can follow the address in a sentence, so the longest part that is an address counts.
    """
    text = match.group(0)
    for end in range(len(text), len(text.rstrip(".:")) - 1, -1):
        try:
            ipaddress.ip_address(text[:end])
        except ValueError:
            continue
        return "<address>" + text[end:]
    return text


def record_text(text):
    """A text as a record keeps it: without a credential and without an IP address.

    The name of a variable, such as `DISCORD_BOT_TOKEN`, stays.
    """
    def hidden(match):
        value = match.group(0)[len(match.group(1)):]
        return match.group(0) if VARIABLE_NAME.fullmatch(value) else match.group(1) + "***"

    safe = DISCORD_TOKEN.sub("***", TOKENS.sub("***", RECORD_SECRET.sub(hidden, scrub(str(text)))))
    # SSH names the address that a host name led to, and no saved value holds it.
    for form in (IPV6_FORM, IPV4_FORM):      # IPv6 first: it can end in an IPv4 address
        safe = form.sub(hidden_address, safe)
    return safe


def write_record(home, kind, request, change, starts=False):
    """Write the record of `kind` after `change(record)` changed it.

    A record of an earlier run is replaced. A caller without a `run` starts a new one when `starts` is true.
    Raises OSError when the file cannot be written.
    """
    slug, run_id = request["slug"], matching(request.get("run"), RECORD_RUN)
    record = read_record(home, slug, kind)
    if record is None or record.get("run") != run_id or (run_id is None and starts):
        # A caller of an older version names no machine. This machine still knows its own name.
        names = {"given": (short_host_name(), request.get("target")), "received": (None, short_host_name())}[kind]
        record = {"version": 1, "slug": slug, "run": run_id,
                  "from": machine_name_of(request.get("from", names[0])),
                  "to": machine_name_of(request.get("to", names[1])),
                  "startedAt": matching(request.get("startedAt"), RECORD_TIME), "at": None, "state": "running",
                  "steps": {}, "warnings": [], "todo": [], "key": None}
    change(record)
    board = record.get("board")
    if isinstance(board, dict) and board.get("retired"):
        record["board"] = {**board, "retired": record_text(board["retired"])}
    record.update(at=now(), key=local_key(home, slug) or record["key"])
    write_json_atomic(record_path(home, slug, kind), record)


def merged_steps(record, request, own=None):
    """The end times of the steps: the ones that the caller told, then the ones that ran here."""
    told = request.get("steps") if isinstance(request.get("steps"), dict) else {}
    known = {**{step: matching(told.get(step), RECORD_TIME) for step in told}, **record["steps"]}
    if own:
        known[own] = now()
    return {step: known[step] for step in RECORD_STEPS if known.get(step)}


def record_step(home, kind, step, request, out, board=None):
    """Note in the record that `step` ran here. A failure is a warning in `out`, and the move goes on."""
    def change(record):
        record["steps"] = merged_steps(record, request, step)
        record["warnings"] += [record_text(text) for text in out["warnings"]]
        if board:
            record["board"] = board

    try:
        write_record(home, kind, request, change, starts=step != "back")     # `back` adds to the record of `take`
    except OSError as error:
        out["warnings"] = [*out["warnings"], NOT_WRITTEN.format(error.strerror)]
    return out


def step_note(home, request):
    """Finish the record of one side: the `todo` of the whole move, its warnings there, and the state `done`."""
    kind = {"source": "given", "target": "received"}.get(request.get("side"))
    if kind is None:
        raise ProjectsError("the request of the step `note` names no side")

    def change(record):
        record.update(state="done", steps=merged_steps(record, request),
                      todo=[{key: record_text(text) for key, text in item.items()} for item in request["todo"]],
                      warnings=[record_text(text) for text in request["warnings"]])
        if request.get("board"):
            record["board"] = request["board"]

    try:
        write_record(home, kind, request, change)
    except OSError as error:
        raise ProjectsError(NOT_WRITTEN.format(error.strerror))
    return {"warnings": []}


def move_todo(names, gateways, left):
    """What somebody still has to do after a move. `names` and `gateways` are by side.

    `left` has the retired boards of the target with a card that is not on the new one. Both records get the list, so
    no item has a path. A board that is not there any more gives no item, because nobody can look at it.
    """
    items = [{"machine": names[side], "who": "operator", "what": RESTART_ITEM.format(gateways[side]["command"])}
             for side in ("source", "target") if gateways[side]]
    items.append({"machine": names["source"], "who": "operator", "what": COPY_FILES})
    for item, key in ((OLD_BOARD_ITEM, "folder"), (BACKUP_ITEM, "backup")):
        cards = sum(len(row["open"]) for row in left if row.get(key))
        if cards:
            items.append({"machine": names["target"], "who": "agent", "what": item.format(cards)})
    return items


def without_address(text, machine):
    """`text` without the address and the key path of the saved machine. A record holds neither.

    Only a whole host name counts. `box` stays in `sandbox`, in `box-2` and in `box.example.net`.
    """
    if machine["key"]:
        text = text.replace(machine["key"], "<key>")
    for value in (ssh_address(machine), machine["host"]):
        text = re.sub(rf"(?i)(?<![\w-])(?<!\w\.){re.escape(value)}(?![\w-])(?!\.\w)", "<address>", text)
    return text


TRANSFER_STEPS = {"inspect": step_inspect, "push": step_push, "board-out": step_board_out, "board-in": step_board_in,
                  "take": step_take, "release": step_release, "back": step_back, "note": step_note}


def cmd_transfer_step(home, args):
    try:
        request = json.loads(args.request)
    except ValueError:
        request = None
    if not isinstance(request, dict):
        raise ProjectsError("--request is not a JSON object")
    if args.step == "board-in":
        request["archive"] = sys.stdin.read()       # it is too long for a command line
    # A shell of `ssh` often has no ~/.local/bin on its PATH.
    hermes = request.get("hermes") or (None if have_executable(hermes_bin()) else "~/.local/bin/hermes")
    if hermes:
        os.environ["ISSUE_FLOW_HERMES_BIN"] = os.path.expanduser(hermes) if hermes.startswith("~/") else hermes
    out = TRANSFER_STEPS[args.step](home, request)
    if args.step in ("take", "release"):        # the owner here is written, so an older move of this machine is over
        out["warnings"] = [*out["warnings"], *forget_ended_move(home, request["slug"])]
    return out


def too_old(machine):
    return ProjectsError(f"the projects.py on machine {machine['id']!r} is too old for a transfer; "
                         "install this version there first")


def saved_machine(home, machine_id):
    """The saved SSH machine of this id, which a transfer can name as an owner."""
    machine = next((m for m in transfer_machines(home) if m["id"] == machine_id), None)
    if machine is None:
        if any(m["id"] == machine_id for m in load_machines(home)):
            check_machine(machine_id)      # the machine is saved, so the message names its id as the reason
        raise ProjectsError(f"no saved SSH machine {machine_id!r} on this host")
    return machine


def remote_step(machine, step, request):
    """Run one step of a transfer with the installed projects.py of another machine. An `archive` goes through stdin."""
    archive = request.get("archive", "")
    request = json.dumps({**{key: value for key, value in request.items() if key != "archive"}, "hermes": machine["hermes"]})
    command = ('python3 "${HERMES_HOME:-$HOME/.hermes}/issue-flow/projects.py" transfer-step '
               f"{step} --request {shlex.quote(request)}")
    try:
        return ssh_json(machine, command, archive, timeout=TRANSFER_SECONDS, limit=TRANSFER_REASON_MAX)
    except RemoteError as error:
        text = str(error)
        if "invalid choice: 'transfer-step'" in text:
            raise too_old(machine)
        if text.startswith("projects.py: "):
            raise ProjectsError(text[len("projects.py: "):])
        raise ProjectsError(f"machine {machine['id']!r} gave no answer: {text}")


def cmd_transfer(home, args):
    slug = check_name(args.slug, "slug")
    if (args.to is None) == (args.source is None):
        raise ProjectsError("give exactly one of --to and --from")
    if args.as_name is not None and args.to is not None:
        raise ProjectsError("--as goes with --from")
    if args.run is not None and not args.go_on:
        raise ProjectsError("--run goes with --continue")
    other = args.source if args.to is None else args.to
    machine = saved_machine(home, other)

    def here(step, request):
        return TRANSFER_STEPS[step](home, request)

    def there(step, request):
        return remote_step(machine, step, request)

    if args.to is None:
        source, target, ends = there, here, (other, "local")
        if args.dest:       # stored for --continue, which can run in another folder
            args.dest = given_folder(args.dest)
    else:
        source, target, ends = here, there, ("local", other)
    # With --continue, the stored --as can be the name, so an older move decides about the default one.
    name = None if args.go_on and args.as_name is None else target_name(args)

    if args.dry_run:
        last_key = take_stored_options(home, args, slug, ends) if args.go_on else None
        return run_move(args, slug, source, target, ends, name or target_name(args), last_key,
                        lambda *_, **__: None, machine)
    with transfer_lock(home, slug):
        # With the lock, so that no other move changes the file now.
        last_key = take_stored_options(home, args, slug, ends) if args.go_on else None
        name = name or target_name(args)
        record = MoveRecord(home, slug, ends, args, last_key)
        try:
            out = run_move(args, slug, source, target, ends, name, last_key, record.enter, machine,
                           {key: record.data[key] for key in ("run", "startedAt")})
        except ProjectsError as error:
            record.write(state="failed", message=str(error).replace("\n", " "))
            raise
        here_is_source = args.source is None
        record.finish(out, "source" if here_is_source else "target", [LEFT_HERE.format(slug)] if here_is_source else [])
        return out


def target_name(args):
    """The name that the source stores as the new owner."""
    if args.to is not None:
        return check_machine(args.to)
    name = check_machine(short_host_name() if args.as_name is None else args.as_name)
    if name == "local":
        raise ProjectsError("the name 'local' means the machine itself; give another name with --as")
    return name


def given_folder(text):
    """A folder of this machine as it was given. A relative one gets the current folder in front."""
    return text if text.startswith(("/", "~")) else str(absolute(text))


def too_old_for_board(target):
    """True when the target answers and its projects.py cannot take a board.

    The empty slug is no project, so the answer only says what the version can do.
    """
    try:
        return target("inspect", {"side": "target", "slug": "", "origin": "", "board": "", "given": False}
                      ).get("carriesBoard") is not True
    except ProjectsError:       # the caller then shows the refusal of the source
        return False


def run_move(args, slug, source, target, ends, name, last_key, enter, machine, run_of=None):
    """Run the steps of a transfer and return its output.

    `last_key` is the key of the run whose options `args` has, when only the source can compare it, or None.
    `enter(step, side)` is called before each step. The second call also has the key of the project on the source.
    `run_of` holds `run` and `startedAt` of this run. A dry run has none, and it writes no record.
    """
    names = {"source": short_host_name() if ends[0] == "local" else ends[0], "target": name}
    # Each request names both machines and the run, for the records of the two sides (contract 12.190).
    move = {"from": names["source"], "to": names["target"], **run_of} if run_of else {}
    ran = {}        # the end time of each step that a record names
    enter("inspect", "source")
    ask = {"side": "source", "slug": slug, "target": name, **move}
    older_target = False
    try:
        found = source("inspect", ask if args.no_cards else {**ask, "cards": True})
    except ProjectsError:
        # The source can refuse a card for a board that moves only. With an older target, no board moves (12.205).
        if args.no_cards or not too_old_for_board(target):
            raise
        older_target, found = True, source("inspect", ask)
    # Before `enter` stores the new key: a next --continue must not take the options of the other project either.
    if last_key and is_key(found.get("key")) and found["key"] != last_key:
        raise ProjectsError(f"the last move of {slug} was of another project; run it again without --continue")
    enter("inspect", "target", found.get("key"))
    board, place = found["project"]["board"], {"client": found["project"]["client"], "dest": args.dest}
    # A source of an older version gives neither of the two. Then the cards stay there (contract 12.188).
    cards, retired = found.get("cards"), found.get("boardRetired") is True
    asked = {"boardRetired": True} if retired else {"cards": {**place, **target_checks(cards["open"])}} if cards else {}
    checked = target("inspect", {"side": "target", "slug": slug, "origin": found["origin"],
                                 "board": board, "given": found["given"], **asked, **move})
    arrived = checked.get("arrived")
    if retired and not checked["done"] and not arrived:
        raise ProjectsError(f"the board {board!r} on the source machine is archived, and the target machine does not have "
                            "its cards; restore it on the source machine first")
    carries = bool(cards) and not retired and not checked["done"] and checked.get("carriesBoard") is True
    warnings = [f"source: {text}" for text in found["warnings"]]
    if not (args.no_cards or retired or carries):
        if cards and any(card["status"] == "todo" for card in cards["open"]):
            # The source let these cards pass for a board that moves. They stay, so it must refuse them.
            enter("inspect", "source")
            source("inspect", ask)
        if not checked["done"]:
            warnings.append(f"{'target' if cards or older_target else 'source'}: {TOO_OLD_FOR_CARDS}")
    if carries or retired:
        found["left"]["cards"] = []
    out = {"slug": slug, "from": ends[0], "to": ends[1]}
    replaces = written_over(found, checked)     # before `take`, which changes the entry of the target
    sent_hold = found["project"].get("hold")
    if sent_hold and not checked.get("keepsHold"):
        held = sent_hold
        warnings.append(HOLD_NOT_MOVED)
    # A target that has the project keeps its own entry. So does one that runs it already, unless the source has a
    # hold. An older source says nothing, so the target keeps what it has.
    elif not checked["done"] and (sent_hold or ("hold" in found["project"] and not checked.get("runsHere"))):
        held = sent_hold
    else:
        held = checked.get("hold")

    def arrived_board(source_folder, target_folder):
        """The key `board` for a run that goes on after the source retired its board, or None."""
        return arrived and board_output(arrived["cards"], arrived["open"], {}, arrived["noProfile"], source_folder,
                                        target_folder, arrived["left"])

    if args.dry_run:
        moved = arrived_board(None, None)       # a dry run names no retired folder, also after a run that stopped
        if carries:
            here = set(cards["ids"])
            old = [card for card in checked["oldOpen"] if card not in here]
            moved = board_output(len(here), cards["open"], {}, checked["noProfile"], None, None, [{"open": old}])
            if old:
                warnings.append(f"target: these open cards are only on the old board of the target: {', '.join(old)}. "
                                "The move retires that board")
        return {**out, "dryRun": True, "pushed": found["push"], "board": moved, "left": found["left"],
                "replaces": replaces, "hold": held, "warnings": warnings}

    def do(step, side, where, request):
        shown = step.partition("-")[0]          # `board-out` and `board-in` are the two halves of the step `board`
        # After a run that stopped, the cards can be on the target already. Then this run sends no board.
        enter(shown, where, carries=not args.no_cards and bool(carries or arrived))
        try:
            out = side(step, {"slug": slug, **request, **move, **({"steps": dict(ran)} if ran else {})})
            if step in RECORD_STEPS:
                ran[step] = now()
            return out
        except (ProjectsError, OSError) as error:
            # These errors end with the words that follow here, or with the first of them.
            reason = str(error).removesuffix(f", {AGAIN}").removesuffix("; " + AGAIN.removesuffix(" to continue"))
            raise ProjectsError(f"step {shown} failed on the {where} machine: {reason}; {AGAIN}")

    pushed = do("push", source, "source", {})
    sent = landed = None
    if carries:
        sent = do("board-out", source, "source", {})
        landed = do("board-in", target, "target", {
            "board": board, **place, "sha256": sent["sha256"], "tasks": sent["counts"]["tasks"],
            "cards": target_checks(sent["open"]), "archive": sent.pop("archive")})
    left = (landed or arrived or {"left": []})["left"]
    warnings += left_warnings(left)
    taken = do("take", target, "target", {"origin": found["origin"], "project": found["project"], "dest": args.dest,
                                          "targetHold": checked.get("hold"), "keep": checked["done"], "backLater": True})
    # A run of an older source sends no `hold` to `inspect`, so there is nothing to compare then.
    seen = {"hold": found["project"]["hold"]} if "hold" in found["project"] else {}
    released = do("release", source, "source",
                  {"target": name, **seen, **({"counts": sent["counts"]} if sent else {})})
    moved = board_output(landed["cards"], sent["open"], landed["lands"], landed["noProfile"], released["retired"],
                         landed["retired"], landed["left"]) if sent else \
        arrived_board(released.get("retired"), arrived and arrived["retired"])
    # Only now is the source silent, so the `Back:` comments come here (contract 12.185). A target of an older
    # version wrote them in `take`, and it does not know the step `back`.
    short = {}      # a warning with a reason that this caller wrote, and the same one for the record of the side
    if taken.get("backLater") is True:
        # No call of `enter`: the move is complete, and the pages read `release` as its last step.
        try:
            back = target("back", {"slug": slug, **move, **({"steps": dict(ran)} if ran else {})})
            ran["back"] = now()
        except (ProjectsError, OSError) as error:
            said = f"the cards of board {board} {NOT_SAID_BACK}"
            back = {"commentedBack": [], "warnings": [f"{said}: {error}"]}
            # The reason can name a file of this machine, and the record of the target must not hold one.
            short[f"target: {said}: {error}"] = f"target: {said}"
    else:
        back = {"commentedBack": taken.get("commentedBack", []), "warnings": []}     # 12.177: older ones give none
    warnings += [f"target: {text}" for text in [*taken["warnings"], *back["warnings"]]]
    warnings += [f"source: {text}" for text in released["warnings"]]
    gateways = {"source": released["gateway"], "target": taken["gateway"]}
    todo = move_todo(names, gateways, left)
    unfinished = []
    for where, side, answer in (("source", source, found), ("target", target, checked)):
        if answer.get("keepsRecord") is not True:       # an older version has no step `note`
            continue
        mine = [without_address(short.get(text, text)[len(where) + 2:], machine)
                for text in warnings if text.startswith(f"{where}: ")]
        request = {"slug": slug, **move, "side": where, "steps": dict(ran), "todo": todo, "warnings": mine}
        if moved:       # each record has only the retired folder of its own machine
            request["board"] = {"retired": (moved["retired"] or {}).get(where),
                                "leftOnOldBoard": moved["leftOnOldBoard"]}
        # No call of `enter`: the move is complete, and the pages read `release` as its last step.
        try:
            side("note", request)
        except (ProjectsError, OSError) as error:
            unfinished.append(NOT_FINISHED.format(where, error))
    warnings += unfinished
    return {**out, "pushed": pushed["pushed"], "target": taken["target"], "commented": released["commented"],
            "commentedBack": back["commentedBack"], "board": moved,
            "left": found["left"], "replaces": replaces, "hold": held,
            "gateway": gateways, "warnings": warnings}


# ---- the state of a move, for the Projects page (contract 12.91) -----------------------------

MOVE_STOPPED = "the move stopped in this step; run it again to continue"
# Only these errors mean that there is no state file. `Path.exists` is also False for a file that it cannot reach.
NO_MOVE = (FileNotFoundError, NotADirectoryError)
MOVE_LOCK_TRIES = 20         # one second in all: `transfer-status` holds the lock for a moment when it looks


def move_path(home, slug):
    return home / "issue-flow" / "transfers" / f"{slug}.json"


def move_lock_path(home, slug):
    # Not in `transfers/`: when that folder cannot be written, the lock must still hold.
    return home / "issue-flow" / f"transfer-{slug}.lock"


@contextmanager
def transfer_lock(home, slug):
    """Refuse a second move of the project while one runs. The lock ends with the process, also a killed one."""
    path = move_lock_path(home, slug)
    path.parent.mkdir(parents=True, exist_ok=True)
    fd = os.open(str(path), os.O_RDWR | os.O_CREAT, 0o600)
    try:
        for tries_left in reversed(range(MOVE_LOCK_TRIES)):
            try:
                fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
                break
            except BlockingIOError:
                pass
            try:
                fcntl.flock(fd, fcntl.LOCK_SH | fcntl.LOCK_NB)      # works beside a reader, never beside a move
            except BlockingIOError:
                tries_left = 0
            if not tries_left:
                raise move_runs(slug)
            fcntl.flock(fd, fcntl.LOCK_UN)
            time.sleep(0.05)
        yield
    finally:
        os.close(fd)


def move_runs(slug):
    return ProjectsError(f"a transfer of project {slug!r} runs already")


def refuse_during_move(home, slug):
    """Refuse a command that a person gives while a move of the project runs on this machine (contract 12.95).

    This is only a look. The steps of the move must not call it: `flock` refuses a second open file, also in the
    process that holds the lock.
    """
    try:
        fd = os.open(str(move_lock_path(home, slug)), os.O_RDONLY)
    except OSError:         # a move makes this file first, so without it no move runs
        return
    try:
        fcntl.flock(fd, fcntl.LOCK_SH | fcntl.LOCK_NB)      # shared: a reader of the state is no move
    except BlockingIOError:
        raise move_runs(slug)
    finally:
        os.close(fd)


class MoveRecord:
    """The file that says which step of a move runs. A write that fails becomes a warning of the move."""

    def __init__(self, home, slug, ends, args, last_key):
        self.home = home
        self.path = move_path(home, slug)
        self.problem = None
        self.source_key = last_key      # until the source gives one, the options in `args` are of this project
        self.data = {"version": 1, "slug": slug, "from": ends[0], "to": ends[1], "state": "running",
                     "step": None, "side": None, "startedAt": now(), "at": None, "message": None, "result": None,
                     "key": None, "dest": args.dest, "as": args.as_name, "noCards": args.no_cards, "carriesBoard": False,
                     "run": secrets.token_hex(8)}       # two runs can start in one second (contract 12.106)

    def write(self, **changes):
        # A project that comes to this machine has no entry here before the step `take`. Then the key of the source counts.
        self.data.update(changes, at=now(), key=local_key(self.home, self.data["slug"]) or self.source_key)
        try:
            write_json_atomic(self.path, self.data)
        except OSError as error:
            self.problem = f"the state of the move cannot be written to {self.path}: {error.strerror}"

    def enter(self, step, side, key=None, carries=False):
        """Store the step before it runs. `carries` says that the board moves. No step before `push` knows it."""
        if is_key(key):
            self.source_key = key
        self.write(step=step, side=side, carriesBoard=carries)

    def finish(self, out, here, last=()):
        """Store the output of the move. `here` is the side of this machine, for the warning. `last` ends the warnings."""
        noted, warnings = self.problem, out["warnings"]
        out["warnings"] = [*warnings, *([f"{here}: {noted}"] if noted else []), *last]
        self.write(state="done", result=out)
        if self.problem and not noted:
            out["warnings"] = [*warnings, f"{here}: {self.problem}", *last]


def read_move(home, slug):
    """The stored state of the last move of the project, or None without a file."""
    try:
        return read_json_object(move_path(home, slug), "the state of the move")
    except ProjectsError as error:
        if isinstance(error.__context__, NO_MOVE):
            return None
        raise


def local_key(home, slug):
    """The key of the project of this slug in the registry here, or None."""
    try:
        return project_key(find(load_registry(home), slug))
    except ProjectsError:
        return None


def of_another_project(home, slug, stored):
    """True when the state file is of an earlier project with the same slug (contract 12.106).

    A file of an older version has no key, and a slug can have no entry here. Then nothing can be compared.
    """
    key = local_key(home, slug) if is_key(stored.get("key")) else None
    return key is not None and key != stored["key"]


def take_stored_options(home, args, slug, ends):
    """Give `args` the stored --dest, --as and --no-cards of a move with the same ends that failed or stopped.

    See contract 12.106 and 12.188. An option of the command line wins. The caller of a real move holds the lock, so
    `running` means `stopped` there.
    Returns the stored key when the project has no key here. Then only the source can say whether it is the same project.
    With --run, the command refuses when the file is not of that run. A caller without the lock can only look.
    """
    try:
        stored = (move_state if args.dry_run else read_move)(home, slug) or {}
    except ProjectsError:       # the move writes over a file that cannot be read
        stored = {}
    if args.run is not None and (stored.get("run") != args.run or of_another_project(home, slug, stored)):
        raise ProjectsError(f"another move of {slug} ran in the meantime, so nothing was moved")
    wanted = ("failed", "stopped") if args.dry_run else ("failed", "running")
    if (stored.get("state") not in wanted or (stored.get("from"), stored.get("to")) != ends
            or of_another_project(home, slug, stored)):
        return None
    if args.dest is None and isinstance(stored.get("dest"), str):
        args.dest = stored["dest"]
    if args.as_name is None and isinstance(stored.get("as"), str):
        args.as_name = stored["as"]
    # Before 12.188 a move always left both boards in place.
    args.no_cards = args.no_cards or stored.get("noCards", True) is True
    return stored["key"] if is_key(stored.get("key")) and local_key(home, slug) is None else None


def cmd_transfer_status(home, args):
    slug = check_name(args.slug, "slug")
    stored = move_state(home, slug)
    if stored is None or of_another_project(home, slug, stored):
        stored = {"slug": slug, "state": "none"}
    return {**stored, "last": last_record(home, slug)}


def move_state(home, slug):
    """The stored state of the last move, with `stopped` for one that nobody runs any more. None without a file."""
    stored = read_move(home, slug)
    if stored is None:
        return None
    if stored.get("state") != "running":
        return stored
    stopped = {"state": "stopped", "message": MOVE_STOPPED}
    try:
        fd = os.open(str(move_lock_path(home, slug)), os.O_RDONLY)
    except FileNotFoundError:
        return {**stored, **stopped}
    try:
        try:
            fcntl.flock(fd, fcntl.LOCK_SH | fcntl.LOCK_NB)      # shared: two readers do not see each other as a move
        except BlockingIOError:
            return stored
        # The move can have ended between the two looks. With the lock held here, no other one writes the file.
        stored = read_move(home, slug)
        return {**stored, **stopped} if stored and stored.get("state") == "running" else stored
    finally:
        os.close(fd)


# Runs on the other machine. It only reads, and only the slug, the owner and the key of an entry leave that machine. It
# reads the file itself, so the version of projects.py there does not matter.
REMOTE_PROJECTS = "\n\n".join([
    "import hashlib, json, os, re, subprocess\nfrom pathlib import Path\nfrom urllib.parse import urlsplit",
    f"AFTER_URL = {AFTER_URL!r}\n\n\nclass ProjectsError(Exception):\n    pass\n",
    *(inspect.getsource(part) for part in (scrub, git_bin, run, remote_host, remote_key, plain_url, origin_url,
                                           is_git_repo, project_key)),
    r'''
home = os.environ.get("HERMES_HOME") or os.path.expanduser("~/.hermes")
path = os.path.join(home, "issue-flow", "projects.json")
try:
    projects = []
    if os.path.exists(path):
        with open(path, encoding="utf-8") as handle:
            data = json.load(handle)
        if data["version"] != 1:
            raise ValueError
        projects = [{"slug": entry["slug"], "owned": (entry.get("owner") or "local") == "local",
                     "key": project_key(entry)} for entry in data["projects"]]
    print(json.dumps({"ok": True, "projects": projects}))
except Exception:
    print(json.dumps({"ok": False}))
'''])


def machine_projects(machine):
    """[{"slug", "owned", "key"}] of the registry of a saved machine. Raises RemoteError."""
    answer = remote_json(machine, REMOTE_PROJECTS, {})
    if answer.get("ok") is False:
        raise RemoteError("the registry of the machine cannot be read")
    rows = answer.get("projects")
    if not isinstance(rows, list) or not all(
            isinstance(row, dict) and isinstance(row.get("slug"), str) and NAME.match(row["slug"])
            and isinstance(row.get("owned"), bool) and (row.get("key") is None or is_key(row["key"])) for row in rows):
        raise RemoteError(NO_ANSWER)
    return [{"slug": row["slug"], "owned": row["owned"], "key": row.get("key")} for row in rows]


def cmd_machine_projects(home, args):
    machine = saved_machine(home, args.machine)
    out = {"machine": machine["id"], "ok": True, "projects": [], "error": None}
    try:
        out["projects"] = machine_projects(machine)
    except RemoteError as error:
        out.update(ok=False, error=str(error))
    return out


def forget_move(home, slug):
    """Delete the state of the last move of the project. Returns the warnings.

    After `remove`, the next project with this slug must not show it or continue it (contract 12.106).
    """
    try:
        move_path(home, slug).unlink()
    except NO_MOVE:
        pass
    except OSError as error:
        return [move_kept(error)]
    return []


def forget_records(home, slug):
    """Delete both records of the project. Returns the warnings."""
    warnings = []
    for kind in RECORD_KINDS:
        try:
            record_path(home, slug, kind).unlink()
        except NO_MOVE:
            pass
        except OSError as error:
            warnings.append(f"the record of the last move could not be deleted: {error.strerror}")
    return warnings


def move_kept(error):
    return f"the state of the last move could not be deleted: {error.strerror}"


def forget_ended_move(home, slug):
    """Delete the state of the last move after a step that the other machine called. Returns the warnings.

    The other machine moves the project now, so the page here must not continue an older move (contract 12.109).
    A move that runs on this machine keeps its file.
    """
    try:
        os.lstat(move_path(home, slug))     # without a state file, this makes no lock file
        # A new move makes a missing lock file and takes it, so this one must make it, too.
        fd = os.open(str(move_lock_path(home, slug)), os.O_RDONLY | os.O_CREAT, 0o600)
    except NO_MOVE:
        return []
    except OSError as error:
        return [move_kept(error)]
    try:
        # Shared: a move that starts now waits for the delete, as for a reader. It would be refused beside LOCK_EX.
        fcntl.flock(fd, fcntl.LOCK_SH | fcntl.LOCK_NB)
        return forget_move(home, slug)
    except BlockingIOError:
        return []
    finally:
        os.close(fd)


def cmd_remove(home, args):
    refuse_during_move(home, args.slug)
    archived, change = False, {}
    with guide_lock(home):
        with registry_lock(home):
            data = load_registry(home)
            entry = find(data, args.slug)
            need_owner(entry)
            if entry.get("discordChannel"):
                change = unbind_channel(home, entry["slug"], entry["discordChannel"],
                                        ignore=False if entry.get("discordIgnored") else None)
            if args.archive_board and entry.get("board"):
                meta = list_boards(home).get(entry["board"])
                if meta is not None and not meta.get("archived"):
                    run(hermes_argv(home, "kanban", "boards", "rm", entry["board"]), env=kanban_env(home))
                    archived = True
            data["projects"] = [e for e in data["projects"] if e is not entry]
            left = note_left(data, entry.get("discordChannel"), entry.get("discordGuide"))
            write_json_atomic(registry_path(home), data)
            forgotten = [*forget_move(home, entry["slug"]), *forget_records(home, entry["slug"])]
            forget_board_note(home, entry["slug"])
            forget_board_rows(home, entry["slug"])
        warnings = [*retire_guide(home, entry["slug"], left), *forgotten]
    out = add_gateway(home, {"removed": args.slug, "boardArchived": archived}, change)
    if warnings:
        out["warnings"] = warnings
    return out


# ---- what a move leaves on the source (contract 12.191) --------------------------------------
# `leftovers` only reads. `leftovers --clear` is the one command of this script that deletes the clone of a project, so
# each refusal comes before the first removal.

LEFT_HERE = "source: the clone and the old board are still here; projects.py leftovers --slug {} lists them"
KEPT = "nothing was removed: "
IGNORED = "ignored: "
CARD_CLEARS = "a card cannot clear the leftovers of {}; the operator does it in a normal session"
LINK = "{} is a link, and no link is followed"
CLEAR_MARK = ".issue-flow-clear"     # ends the name of a folder that a clear moved aside to delete it
# With one of these, each `git -C <clone>` would read another repository.
GIT_PLACES = ("GIT_DIR", "GIT_WORK_TREE", "GIT_COMMON_DIR", "GIT_INDEX_FILE", "GIT_OBJECT_DIRECTORY", "GIT_NAMESPACE")


def os_reason(error):
    return f"{error.filename}: {error.strerror}" if error.filename else str(error.strerror or error)


def is_there(path):
    """True when something is at this path, also a link. Each other error than `not there` is raised."""
    try:
        os.lstat(path)
    except NO_MOVE:
        return False
    return True


def is_real_folder(path):
    return os.path.isdir(path) and not os.path.islink(path)


def files_below(folder):
    """Each path below `folder` that is no folder. It follows no link. A folder that cannot be read raises OSError."""
    if not is_real_folder(folder):
        yield str(folder)
        return

    def stop(error):
        raise error

    for place, folders, files in os.walk(folder, onerror=stop):
        links = [name for name in folders if os.path.islink(os.path.join(place, name))]
        yield from (os.path.join(place, name) for name in (*files, *links))


def bytes_of(paths):
    return sum(os.lstat(path).st_size for path in paths)


def size_text(number):
    """A size for a person, such as `5 B`, `1.2 KB` and `72 MB`."""
    for unit in ("B", "KB", "MB", "GB"):
        if number < 1000 or unit == "GB":
            break
        number /= 1000
    return f"{number:.1f} {unit}" if unit != "B" and number < 10 else f"{number:.0f} {unit}"


def left_entry(data, slug):
    """The entry of a project that another machine owns."""
    entry = find(data, slug)
    if owner_of(entry) == "local":
        raise ProjectsError(f"{slug} runs on this machine; leftovers are of a project that moved away")
    return entry


def need_clone(entry):
    """True when the clone of the entry is at its path, False when nothing is there. Anything else is refused."""
    path, forge = entry["path"], entry.get("forge") or {}
    name = f"{forge.get('owner')}/{forge.get('repo')}"
    if not is_there(path):
        return False
    if os.path.islink(path):
        raise ProjectsError(LINK.format(path))
    # In a linked worktree and in a submodule, `.git` is a file, and the repository is somewhere else.
    if is_real_folder(os.path.join(path, ".git")):
        top, url = git_text(path, "rev-parse", "--show-toplevel").rstrip("\n"), origin_url(path)
        if os.path.realpath(top) == os.path.realpath(path) and url and "/".join(owner_repo(url)).lower() == name.lower():
            return True
    raise ProjectsError(f"{path} is no clone of {name}; look at it and move it away")


def clone_trees(path):
    """(the fields of the main checkout, the fields of each other worktree) from `git worktree list`."""
    text = run([git_bin(), "-C", str(path), "worktree", "list", "--porcelain"], errors="surrogateescape").stdout
    blocks = [dict(line.partition(" ")[::2] for line in block.splitlines()) for block in text.split("\n\n") if block.strip()]
    return blocks[0], blocks[1:]


def live_trees(path, trees):
    """The worktrees whose folder is there and belongs to the clone at `path`.

    git still names a worktree when another repository is in its folder now. So the `.git` file there must name the clone.
    """
    def belongs(folder):
        try:
            text = Path(folder, ".git").read_text(encoding="utf-8", errors="surrogateescape")
        except OSError:         # no file, or the `.git` folder of another clone
            return False
        own = os.path.join(folder, text.removeprefix("gitdir: ").strip())
        return os.path.realpath(os.path.dirname(own)) == os.path.realpath(os.path.join(path, ".git", "worktrees"))

    return [tree for tree in trees if "prunable" not in tree and belongs(tree["worktree"])]


def origin_state(path):
    """(the commits of the branches of `origin`, the objects of all its refs, None), or the reason as the third one.

    It asks `origin` itself. A remote-tracking branch can be of a branch that `origin` does not have any more.
    """
    try:
        refs = [line.partition("\t")[::2] for line in git_text(path, "ls-remote", "origin").splitlines()]
        fetch_heads(path)
    except ProjectsError as error:
        return [], set(), str(error)
    return sorted({commit for commit, ref in refs if ref.startswith("refs/heads/")}), {commit for commit, _ in refs}, None


def beside_trees(folder, trees):
    """What an ignored `folder` holds next to the worktrees in it. Without a worktree, it is the folder itself."""
    if not any(tree.startswith(folder + "/") for tree in trees):
        return [folder + "/"] if next(files_below(folder), None) else []
    found = []
    for name in sorted(os.listdir(folder)):
        place = os.path.join(folder, name)
        if is_real_folder(place):
            found += [] if place in trees else beside_trees(place, trees)
        else:
            found.append(place)
    return found


def tree_files(folder, trees, asides):
    """(the changed and untracked files, the ignored ones) of one worktree, without the other worktrees in it.

    An ignored folder counts one time. The local file of this script is left out, because the registry has its values.
    `asides` are folders that an earlier clear passed already and did not delete whole.
    """
    folder, changed, ignored = os.path.realpath(folder), [], []
    text = run([git_bin(), "--no-optional-locks", "-C", folder, "status", "--porcelain", "-z", "--no-renames",
                "--untracked-files=all", "--ignored=matching", "--ignore-submodules=none"], errors="surrogateescape").stdout
    for record in filter(None, text.split("\0")):
        name = record[3:]
        place = os.path.join(folder, name).rstrip("/")
        if place in trees or any((place + "/").startswith(aside + "/") for aside in asides):
            continue
        if not record.startswith("!! "):
            changed.append(name)
        elif name == LOCAL_FILE:
            continue
        elif name.endswith("/"):
            ignored += [found[len(folder) + 1:] for found in beside_trees(place, trees | asides)]
        else:
            ignored.append(name)
    return changed, ignored


def look_at_clone(path, out, asides):
    """Put what the clone holds into `out`.

    Returns (what no option removes, what --accept-loss removes, the reason why `origin` gave no answer or None).
    """
    heads, known, silent = origin_state(path)

    def only_here(commit):
        # A branch without a commit has only zeros.
        return commit.strip("0") != "" and int(git_text(path, "rev-list", "--count", "--max-count=1", commit, "--not", *heads)) > 0

    main, trees = clone_trees(path)
    live = live_trees(path, trees)
    folders = {os.path.realpath(tree["worktree"]) for tree in (main, *live)}
    kept, other = [], []
    for line in git_text(path, "for-each-ref", "--format=%(objectname) %(refname)").splitlines():
        commit, _, ref = line.partition(" ")
        if ref.startswith("refs/heads/"):
            name, pushed = ref[len("refs/heads/"):], not only_here(commit)
            out["branches"].append({"name": name, "commit": commit, "onOrigin": pushed})
            kept += [] if pushed else [f"commits on branch {name}"]
        elif ref == "refs/stash":
            out["stashes"] = 1      # its reflog can be away, and then `git stash list` is empty
        elif not ref.startswith("refs/remotes/") and commit not in known:
            target = run([git_bin(), "-C", str(path), "rev-parse", "--verify", "--quiet", ref + "^{commit}"],
                         check=False).stdout.strip()
            # An annotated tag is an object with a text of its own, also on a commit that `origin` has.
            other += [f"commits on ref {ref}"] if target != commit or only_here(target) else []
    kept += other
    kept += [f"commits of the detached worktree {tree['worktree']}" for tree in (main, *trees)
             if "detached" in tree and only_here(tree["HEAD"])]
    out["stashes"] = max(out["stashes"], len(git_text(path, "stash", "list").splitlines()))
    kept += [f"{out['stashes']} stashes"] if out["stashes"] else []
    loose = []
    for tree in (main, *live):
        folder = str(path) if tree is main else tree["worktree"]
        changed, ignored = tree_files(folder, folders, asides)
        kept += [f"{len(changed)} changed files in {folder}"] if changed else []
        loose += [f"{len(ignored)} ignored files in {folder}"] if ignored else []
        if tree is main:
            out["changed"] = [*changed, *(IGNORED + name for name in ignored)][:LEFT_FILES]
        else:
            branch = tree.get("branch")
            out["worktrees"].append({"path": folder, "branch": branch and branch.removeprefix("refs/heads/"),
                                     "changed": len(changed), "onOrigin": not only_here(tree["HEAD"])})
    out["clone"] = {"path": str(path), "bytes": bytes_of(files_below(path))}
    return kept, loose, silent


def count_cards(folder):
    """The number of all cards of a board folder, or None when its `kanban.db` cannot be read.

    It reads a copy: SQLite makes files beside a database in the write-ahead mode, also for a reader.
    """
    with tempfile.TemporaryDirectory(prefix="issue-flow-board-") as tmp:
        try:
            for name in ("kanban.db", "kanban.db-wal"):
                if is_there(os.path.join(folder, name)):
                    shutil.copyfile(os.path.join(folder, name), os.path.join(tmp, name))
            db = sqlite3.connect(os.path.join(tmp, "kanban.db"))
            try:
                return db.execute("SELECT count(*) FROM tasks").fetchone()[0]
            finally:
                db.close()
        except (OSError, sqlite3.Error):
            return None


def active_board(home, board):
    """The folder of the board when it still holds more than the marker of an archived board, or None."""
    place = boards_folder(home) / check_board(board)
    return str(place) if is_there(place) and not is_marker(place) else None


def look_at_leftovers(home, entry):
    """(the object that `leftovers` prints, whether it has something that no option removes, why `origin` is silent)."""
    out = {"slug": entry["slug"], "owner": owner_of(entry), "clone": None, "worktrees": [], "branches": [], "stashes": 0,
           "changed": [], "boards": [], "only": []}
    asides = {os.path.realpath(aside) for aside in read_clear_note(home, entry["slug"])}
    kept, loose, silent = look_at_clone(entry["path"], out, asides) if need_clone(entry) else ([], [], None)
    board = entry.get("board")
    active = active_board(home, board) if board else None
    for folder in [*(retired_folders(home, board) if board else []), *([active] if active else [])]:
        place, workspaces = os.path.join(folder, "workspaces"), []
        for card in sorted(os.listdir(place)) if is_real_folder(place) else []:
            files = list(files_below(os.path.join(place, card)))
            workspaces.append({"card": card, "bytes": bytes_of(files)})
            loose += [f"the workspace of card {card} ({size_text(workspaces[-1]['bytes'])})"] if files else []
        out["boards"].append({"path": folder, "bytes": bytes_of(files_below(folder)), "cards": count_cards(folder),
                              "workspaces": workspaces})
    out["only"] = kept + loose
    return add_warnings(out, [f"origin gave no answer, so no commit counts as on origin: {silent}"] if silent else []), \
        bool(kept), silent


def has_submodule(folder):
    """True when a submodule of this worktree has a repository. An old one keeps it in its own `.git` folder."""
    text = run([git_bin(), "-C", str(folder), "ls-files", "-s", "-z"], errors="surrogateescape").stdout
    return any(is_there(os.path.join(folder, row.partition("\t")[2], ".git")) for row in text.split("\0")
               if row.startswith("160000 "))


def clear_targets(home, data, entry, out):
    """(the worktrees, the clone or None, the board folders) that a clear removes. Raises for a path that is not safe."""
    path, board = entry["path"], entry.get("board")
    # A worktree can hold another one. So the inner one goes first.
    trees = sorted((tree["path"] for tree in out["worktrees"]), reverse=True)
    clone = path if out["clone"] else None
    active = active_board(home, board) if board else None
    if active:
        raise ProjectsError(f"{KEPT}the board {board} is still at {active}; archive it first: hermes kanban boards rm {board}")
    boards = [one["path"] for one in out["boards"]]
    for folder in (*trees, *boards):
        if not is_real_folder(folder):
            raise ProjectsError(KEPT + LINK.format(folder))
    others = [other for other in (*data["projects"], *ideas_of(data)) if other is not entry]
    for other in others:
        if board and other.get("board") == board:
            raise ProjectsError(f"{KEPT}the board {board} is also the one of {other.get('slug')}")
    if clone:
        for tree in clone_trees(path)[1]:
            if "locked" in tree:
                raise ProjectsError(f"{KEPT}the worktree {tree['worktree']} is locked; unlock it first: "
                                    f"git -C {path} worktree unlock {tree['worktree']}")
        # The commits of a submodule are in a repository of its own, and nothing above looked at it.
        git = Path(path, ".git")
        if (any(place.is_dir() and any(place.iterdir()) for place in (git / "modules", *git.glob("worktrees/*/modules")))
                or any(has_submodule(folder) for folder in (path, *trees))):
            raise ProjectsError(f"{KEPT}{path} has submodules, and their commits are not checked; remove the clone by hand")
        # A rebase or a merge with --autostash keeps the changed files in a commit that only a file of these names.
        if any(is_there(place / name) for place in (git, *git.glob("worktrees/*"))
               for name in ("rebase-merge", "rebase-apply", "MERGE_AUTOSTASH")):
            raise ProjectsError(f"{KEPT}{path} has a rebase or a merge that is not finished; finish it first")
    # A clone can be a folder above other things, such as the home folder of a person who keeps it in git.
    inside = [(str(home), "the Hermes home"), (str(boards_folder(home)), "the boards of Hermes"),
              (str(Path.home()), "the home folder of this user"), *((path, "the clone") for _ in [0] if clone),
              *((str(other["path"]), f"the folder of {other.get('slug')}") for other in others if other.get("path"))]
    for folder in (*trees, *([clone] if clone else [])):
        top = os.path.realpath(folder)
        for place, what in inside:
            if (folder, what) != (clone, "the clone") and (os.path.realpath(place) + "/").startswith(top + "/"):
                raise ProjectsError(f"{KEPT}{folder} holds {what}: {place}")
    return trees, clone, boards


def backup_files(boards):
    """{the name in the archive: the path} of the database and the attachments of each board folder."""
    found = {}
    for folder in boards:
        # The last cards can be only in the write-ahead log.
        places = [os.path.join(folder, name) for name in ("kanban.db", "kanban.db-wal")]
        attachments = os.path.join(folder, "attachments")
        files = [*filter(is_there, places), *(sorted(files_below(attachments)) if is_there(attachments) else [])]
        found.update((os.path.relpath(path, os.path.dirname(folder)), path) for path in files)
    return found


def file_mark(path):
    """The SHA-256 of a file, or the target of a link. Nothing else can be in the backup."""
    if os.path.islink(path):
        return "link: " + os.readlink(path)
    if not os.path.isfile(path):
        raise ProjectsError(f"{path} is no file")
    with open(path, "rb") as handle:
        return hashlib.file_digest(handle, "sha256").hexdigest()


def file_marks(files):
    return {name: file_mark(path) for name, path in files.items()}


def write_archive(handle, files):
    with tarfile.open(fileobj=handle, mode="w:gz") as archive:
        for name, path in files.items():
            archive.add(path, arcname=name, recursive=False)


def archive_marks(path):
    """{name: `file_mark`} of each file in the archive, as it is on the disk."""
    marks = {}
    with tarfile.open(path, mode="r:gz") as archive:
        for member in archive:
            marks[member.name] = "link: " + member.linkname if member.issym() else \
                hashlib.file_digest(archive.extractfile(member), "sha256").hexdigest()
    return marks


def backup_path(home, slug):
    return home / "issue-flow" / "backups" / f"{slug}-{time.strftime('%Y%m%dT%H%M%SZ', time.gmtime())}.tar.gz"


def write_backup(target, files):
    """Write the archive and compare it with the files. Returns their `file_marks`. After a failure, no archive is there."""
    part = target.with_name(target.name + ".part")
    mine = part
    try:
        before = file_marks(files)
        target.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
        if is_there(target):
            raise ProjectsError(f"{target} is there already")
        # Only this user reads it: the cards are in it.
        with open(os.open(part, os.O_WRONLY | os.O_CREAT | os.O_TRUNC | os.O_NOFOLLOW, 0o600), "wb") as handle:
            write_archive(handle, files)
            handle.flush()
            os.fsync(handle.fileno())
        try:
            marks = archive_marks(part)
        except (tarfile.TarError, EOFError, zlib.error) as error:
            raise ProjectsError(f"the archive cannot be read again: {error}")
        for name in sorted({*before, *marks}):
            if before.get(name) != marks.get(name):
                raise ProjectsError(f"{name} has another SHA-256 in the archive")
        os.rename(part, target)
        mine = target
        folder = os.open(target.parent, os.O_RDONLY)
        try:
            os.fsync(folder)        # without it, a crash of the machine can lose the new name
        finally:
            os.close(folder)
        return before
    except (ProjectsError, OSError) as error:
        with suppress(OSError):
            mine.unlink()
        # The name of the archive has the time, so a failure to write names only its folder.
        named = isinstance(error, OSError) and str(error.filename) == str(part)
        reason = f"{target.parent}: {error.strerror}" if named else os_reason(error) if isinstance(error, OSError) else error
        raise ProjectsError(f"{KEPT}the backup failed: {reason}")


def clear_note_path(home, slug):
    return home / "issue-flow" / f"clearing-{slug}.json"


def aside_of(path):
    return os.path.join(os.path.dirname(path), f".{os.path.basename(path)}{CLEAR_MARK}")


def read_clear_note(home, slug):
    """The folders that an earlier clear moved aside and did not delete whole."""
    try:
        rows = read_json_object(clear_note_path(home, slug), "the note of the clear").get("aside")
    except ProjectsError as error:
        if isinstance(error.__context__, NO_MOVE):
            return []
        raise
    # Only a name that `aside_of` makes. So a note that a person changed deletes no other folder.
    return [row for row in rows if isinstance(row, str) and os.path.isabs(row) and os.path.basename(row).startswith(".")
            and row.endswith(CLEAR_MARK) and is_there(row)] if isinstance(rows, list) else []


def remove_aside(home, slug, aside):
    """Delete a folder that a clear moved aside, and its row in the note."""
    shutil.rmtree(aside)            # it follows no link, and it refuses a link as its argument
    rest = read_clear_note(home, slug)
    if rest:
        write_json_atomic(clear_note_path(home, slug), {"version": 1, "aside": rest})
    else:
        clear_note_path(home, slug).unlink(missing_ok=True)


def remove_folder(home, slug, path):
    """Delete a folder that `clear_targets` passed.

    It gets another name first. A delete that stops in the middle then leaves no half clone at the path of the project,
    and the next run finds the rest by the note.
    """
    aside = aside_of(path)
    if not is_real_folder(path):
        raise ProjectsError(LINK.format(path) if is_there(path) else f"{path} is not there any more")
    if is_there(aside):
        raise ProjectsError(f"{aside} is in the way")
    write_json_atomic(clear_note_path(home, slug), {"version": 1, "aside": [*read_clear_note(home, slug), aside]})
    os.rename(path, aside)
    remove_aside(home, slug, aside)


def remove_tree(home, slug, clone, tree):
    """Remove one worktree with git, without force. git then refuses a change that came after the look."""
    try:
        run([git_bin(), "-C", clone, "worktree", "remove", tree])
    except ProjectsError:
        # After a file that it cannot delete, git forgets the worktree and leaves the rest of the folder.
        named = {os.path.realpath(one["worktree"]) for one in clone_trees(clone)[1]}
        if os.path.realpath(tree) in named or not is_there(tree):
            raise
        remove_folder(home, slug, tree)


def cmd_leftovers(home, args):
    slug = check_name(args.slug, "slug")
    if not args.clear and (args.dry_run or args.accept_loss):
        raise ProjectsError("--dry-run and --accept-loss go with --clear")
    if args.clear and not args.dry_run and in_a_card():
        raise ProjectsError(CARD_CLEARS.format(slug))
    for name in GIT_PLACES:
        os.environ.pop(name, None)
    data = load_registry(home)
    entry = left_entry(data, slug)
    try:
        if args.clear and not args.dry_run:
            with transfer_lock(home, slug):     # a move that brings the project back must not start now
                return clear_leftovers(home, slug, args.accept_loss)
        out = look_at_leftovers(home, entry)[0]
        rest = read_clear_note(home, slug)
        if not args.clear:
            return add_warnings(out, [f"an earlier clear stopped, and the rest of a folder is at {path}" for path in rest])
        trees, clone, boards = clear_targets(home, data, entry, out)
        files = backup_files(boards)
        return add_warnings({"slug": slug, "removes": [*rest, *trees, *([clone] if clone else []), *boards],
                             "backup": str(backup_path(home, slug)) if files else None, "only": out["only"]},
                            out.get("warnings", []))
    except OSError as error:
        raise ProjectsError(os_reason(error))


def same_leftovers(one, other):
    """True when two looks saw the same. The size of the clone can change: the look itself can download commits."""
    return {**one, "clone": bool(one["clone"])} == {**other, "clone": bool(other["clone"])}


def clear_leftovers(home, slug, accept_loss):
    """Remove the worktrees, the clone and the retired boards. The entry stays, so the project can come back."""
    data = load_registry(home)
    entry = left_entry(data, slug)
    out, kept, silent = look_at_leftovers(home, entry)
    trees, clone, boards = clear_targets(home, data, entry, out)
    if silent:
        raise ProjectsError(f"{KEPT}origin gave no answer, so no commit counts as on origin: {silent}")
    if out["only"] and (kept or not accept_loss):
        raise ProjectsError(f"{KEPT}these things are only on this machine: {'; '.join(out['only'])}")
    files = backup_files(boards)
    backup = backup_path(home, slug) if files else None
    marks = write_backup(backup, files) if backup else {}
    changed = f"{KEPT}the leftovers changed during the backup; run the same command again"
    if not same_leftovers(out, look_at_leftovers(home, entry)[0]):      # a backup can need minutes
        raise ProjectsError(changed)
    removed = []
    # With the lock of the registry, the other machine cannot make this one the owner between two removals.
    with registry_lock(home):
        if left_entry(load_registry(home), slug) != entry:
            raise ProjectsError(f"{KEPT}the entry of {slug} changed; run the same command again")
        if file_marks(backup_files(boards)) != marks:       # a changed row can leave each size and each number the same
            raise ProjectsError(changed)
        if boards and board_note_path(home, slug).exists():
            finish_retirement(home, slug, entry["board"], list_boards(home).get(entry["board"]))
        steps = [*((place, lambda place: remove_aside(home, slug, place)) for place in read_clear_note(home, slug)),
                 *((place, lambda place: remove_tree(home, slug, clone, place)) for place in trees),
                 *((place, lambda place: remove_folder(home, slug, place)) for place in ([clone] if clone else []) + boards)]
        for place, remove in steps:
            try:
                remove(place)
            except (ProjectsError, OSError) as error:
                reason = os_reason(error) if isinstance(error, OSError) else error
                raise ProjectsError(f"the clear stopped at {place}: {reason}; {AGAIN}")
            removed.append(place)
    return {"slug": slug, "removed": removed, "backup": str(backup) if backup else None, "only": out["only"]}


# ---- ideas and planning rooms (contract 12) --------------------------------------------------
# An idea is a registry entry, a planning folder (a git repository holding idea.md and, later, the spec
# package) and a Hermes group chat room. Every gateway call goes through scripts/room_client.py, over one
# Session (one connection) for the whole run (contract 12.11.3). Every step of `idea add` is safe to repeat.

IDEA_THREAD = "main"
IDEA_TEXT_MAX = 8000
IDEA_NOTES_MAX = 4096
IDEA_HANDLES = {"if-pm": ("pm", "PM"), "if-product": ("product", "Product"),
                "if-architect": ("architect", "Architect"),
                "if-architect-2": ("architect-2", "Architect 2"), "if-ux": ("ux", "UX"), "if-qa": ("qa", "QA"),
                "if-challenger": ("challenger", "Challenger")}
IDEA_OPTIONAL = ("if-product", "if-architect", "if-architect-2", "if-challenger")
CHALLENGER = "if-challenger"
INTERVIEW_PROFILE = "if-interviewer"
IDEA_NOTES = (
    "Idea: {name} (client {client}). Planning folder: {path}\n"
    "Every turn: run `cd {path}` first. A turn starts in another directory.\n"
    "Deliverable: the spec package in docs/specs/ of that folder, and docs/specs/repositories.json\n"
    "(one entry for each repository the plan needs: name, purpose, the feature files it owns,\n"
    "what it needs from the other repositories). One repository or several: decide it from the\n"
    "idea, and give the reason.\n"
    "One writer: only @{pm} writes files, in that folder only, and commits each change.\n"
    "Every other member reads and comments.\n"
    "Planning only: this room writes the plan and never builds. No code, no working prototype,\n"
    "no scaffold, no repository, no install, no deploy. A mockup is a rough static sketch (HTML\n"
    "and CSS, no script): enough to show the point, not a design to build against. A wish to build or to see something working is written into the plan as a\n"
    "requirement; building starts after the hand-off. A guard blocks everything else.\n"
    "To get an answer from a member, @mention it: a member gets another turn only when it is\n"
    "@mentioned. A handle wakes a member only when a space, a comma or the end of the line follows\n"
    "it: write \"@product please\", never \"@product:\" or \"@product.\". End a finding or a question\n"
    "for the lead with a last line that holds only `@{pm}`. Pass when you have nothing new.\n"
    "Process: Idea, then Clarifications and Review in turns, then Plan. A message that starts\n"
    "with \"[Planning process: ...]\" starts a stage and says what to do; do that and no more.\n"
    "The lead keeps the operator's question queue in questions.json; the operator answers on\n"
    "the Projects page. In the room the lead ends a closing message with every open question in\n"
    "full under the heading `## @user Questions for you (N)`. There is no clarify tool.\n"
    "Members: speak only when @mentioned, at most 200 words each time: a fact with its source,\n"
    "a conflict with an answer, a risk that changes the plan, or a question for the operator.\n"
    "A member may question another member by @mention where their areas meet; the lead closes the\n"
    "exchange. Several rounds are fine while they bring new facts or questions; then the lead closes.\n"
    "Positions: to disagree with a member or with an answer of the operator is not restating: say\n"
    "it, with the fact. A member that changes a position it gave names the new fact that defeats\n"
    "its earlier reason; that the operator or a member asked is not such a fact. The operator\n"
    "decides, and hears the case against first.\n"
    "Architects: when two are seated the lead names both on every architecture point; each says\n"
    "where it differs from the other, or what it checked.\n"
    "Challenger (when seated): it argues against what the room is about to record. The lead calls\n"
    "it before a closing message, and also before it writes a change to the scope or the\n"
    "repository layout that an operator message asked for; each challenge gets an outcome under\n"
    "\"## Challenges\" in open-questions.md.\n"
    "The lead keeps idea.md (the operator's own words) and the list of open questions in the\n"
    "planning folder. Approval of the plan is the operator's explicit word."
)
IDEA_PURPOSE = 'Turn the idea "{name}" of client {client} into an approved plan: a spec package and a repository layout.'
IDEA_MD = "# {name}\n\nClient: {client}\n\n## The operator's words\n\n"


def room_client():
    """scripts/room_client.py, from the directory of this file (the repository or the install)."""
    here = str(Path(__file__).resolve().parent)
    if here not in sys.path:
        sys.path.insert(0, here)
    keep, sys.dont_write_bytecode = sys.dont_write_bytecode, True
    try:
        import room_client as module
    except ImportError as error:
        raise ProjectsError(f"cannot load room_client.py from {here}: {error}")
    finally:
        sys.dont_write_bytecode = keep
    return module


_SESSION = None         # the one Session of this run, opened at the first gateway call (contract 12.11.3)
_TICKET = None          # (api_origin, ticket) read from stdin with --ticket-stdin, or None; never printed


def room_session(home):
    global _SESSION
    if _SESSION is None:
        _SESSION = room_client().Session(home, ticket=_TICKET)
    return _SESSION


def room_close():
    global _SESSION
    session, _SESSION = _SESSION, None
    if session is not None:
        session.close()


def read_ticket_line(stream):
    """The first line of `stream` as (origin, ticket), or None for a missing, empty or malformed line (no message)."""
    try:
        value = json.loads(stream.readline())
    except (ValueError, OSError):
        return None
    origin = value.get("origin") if isinstance(value, dict) else None
    ticket = value.get("ticket") if isinstance(value, dict) else None
    return (origin, ticket) if isinstance(origin, str) and origin and isinstance(ticket, str) and ticket else None


def room_rpc(home, method, params):
    """One call on the run's session; a RoomError is raised as it is."""
    return room_session(home).call(method, params)


def room_call(home, method, params):
    rooms = room_client()
    try:
        return room_rpc(home, method, params)
    except rooms.RoomError as error:
        raise ProjectsError(f"{method}: {error}")


def room_list(home):
    """Every room of groups.list, all pages. Raises RoomError."""
    rooms_found, params = [], {}
    for _ in range(1000):
        page = room_rpc(home, "groups.list", params)
        rooms_found.extend(r for r in page.get("rooms") or [] if isinstance(r, dict))
        following = page.get("next_offset")
        if isinstance(following, bool) or not isinstance(following, int) or following <= (params.get("offset") or 0):
            break
        params = {"offset": following}
    return rooms_found


def room_is_listed(home, room_id):
    """True or False from groups.list, or None when the list cannot be read."""
    rooms = room_client()
    try:
        return any(r.get("room_id") == room_id for r in room_list(home))
    except rooms.RoomError:
        return None


IDEA_ROOM_TRIES = 8


def idea_room_id(client, slug, number):
    return f"ifp-idea-{client}-{slug}" + (f"-r{number}" if number > 1 else "")


def idea_seq_of(entry):
    value = entry.get("roomSeq")
    return value if isinstance(value, int) and not isinstance(value, bool) and value >= 1 else 1


def create_idea_room(home, client, slug, name, members, first):
    """(room id, N, created) of the first free room id from sequence `first` (contract 12.11.4). An id that
    `groups.create` answers with 4001 and that `groups.list` does not list is retired for good: the next N."""
    rooms = room_client()
    room_id = None
    for number in range(first, first + IDEA_ROOM_TRIES):
        room_id = idea_room_id(client, slug, number)
        try:
            made = room_rpc(home, "groups.create", {"room_id": room_id, "name": name,
                                                    "members": [idea_member(m) for m in members]})
        except rooms.RoomError as error:
            if error.code != 4001:
                raise ProjectsError(f"groups.create: {error}")
            listed = room_is_listed(home, room_id)
            if listed is not False:
                raise ProjectsError(f"groups.create: {error}")
            continue
        return room_id, number, not (made.get("room") or {}).get("idempotent")
    raise ProjectsError(f"no free room id after {room_id}")


def ideas_of(data):
    ideas = data.setdefault("ideas", [])
    if not isinstance(ideas, list) or not all(isinstance(i, dict) for i in ideas):
        raise ProjectsError("registry: 'ideas' must be a list of objects")
    return ideas


def find_idea(data, slug):
    for entry in ideas_of(data):
        if entry.get("slug") == slug:
            return entry
    raise ProjectsError(f"no idea with slug {slug!r}")


def idea_member(profile):
    handle, display = IDEA_HANDLES.get(profile, (profile[3:] if profile.startswith("if-") and len(profile) > 3
                                                  else profile, profile))
    return {"member_id": profile, "profile": profile, "handle": handle, "display_name": display}


def idea_event_id(*parts):
    return "ifp-" + hashlib.sha256("\x1f".join(parts).encode("utf-8")).hexdigest()[:32]


def idea_members(option, pm):
    names = [m.strip() for m in option.split(",")] if option is not None else [pm, *IDEA_OPTIONAL]
    for name in names:
        check_name(name, "member")
    if len(set(names)) != len(names):
        raise ProjectsError("members must not repeat a profile")
    if not 2 <= len(names) <= 6:
        raise ProjectsError(f"a planning room has 2 to 6 members, not {len(names)}")
    if pm not in names:
        raise ProjectsError(f"the members must include the pmProfile {pm!r}, the lead of the room")
    return names


def idea_text(value, path, what, option, limit=IDEA_TEXT_MAX, empty=None):
    """The text of `--<option> TEXT` or `--<option>-file F`: 1 to `limit` characters, or None.

    `empty` replaces the refusal of an empty text.
    """
    if value is not None and path is not None:
        raise ProjectsError(f"give --{option} or --{option}-file, not both")
    if path is not None:
        try:
            value = Path(path).expanduser().read_text(encoding="utf-8")
        except (OSError, ValueError) as error:
            raise ProjectsError(f"cannot read {what} file {path}: {error}")
    if value is None:
        return None
    value = value.strip()
    if not value and empty:
        raise ProjectsError(empty)
    if not value or len(value) > limit:
        raise ProjectsError(f"{what} must be 1 to {limit} characters")
    return value


def idea_context(name, client, folder, pm):
    notes = IDEA_NOTES.format(name=name, client=client, path=folder, pm=idea_member(pm)["handle"])
    if len(notes.encode("utf-8")) > IDEA_NOTES_MAX:
        raise ProjectsError(f"the room notes are over {IDEA_NOTES_MAX} bytes (the folder path is too long)")
    return {"purpose": IDEA_PURPOSE.format(name=name, client=client), "notes": notes,
            "routing": "lead", "lead_member_id": pm}


def idea_commit(folder):
    run([git_bin(), "-C", str(folder), "add", "idea.md"])
    run([git_bin(), "-C", str(folder), "commit", "-q", "-m", "idea: start"])


def idea_commit_idea_md(folder, message):
    """Commit idea.md alone. The new HEAD, or None when there was nothing to commit (not an error)."""
    run([git_bin(), "-C", str(folder), "add", "--", "idea.md"])
    if run([git_bin(), "-C", str(folder), "diff", "--cached", "--quiet", "--", "idea.md"], check=False).returncode == 0:
        return None
    run([git_bin(), "-C", str(folder), "commit", "-q", "-m", message, "--", "idea.md"])
    return run([git_bin(), "-C", str(folder), "rev-parse", "HEAD"]).stdout.strip()


def idea_first_words(folder, name, client, kickoff):
    """`idea add --interview` with a kickoff: the kickoff goes into idea.md (contract 12.9) and is committed as
    `idea: first words`. Safe to repeat: an idea.md that holds the kickoff already is left alone."""
    path = folder / "idea.md"
    text = path.read_text(encoding="utf-8")
    if kickoff in text:
        return
    section = f"## The operator's first words ({datetime.date.today().isoformat()})\n\n{kickoff}\n"
    if text.strip() == IDEA_MD.format(name=name, client=client).strip():
        text = f"# {name}\n\n" + section
    else:
        text = text.rstrip("\n") + "\n\n" + section
    path.write_text(text, encoding="utf-8")
    idea_commit_idea_md(folder, "idea: first words")


def idea_folder(folder, name, client):
    """Step 3. True when the folder was created by this run."""
    if folder.exists() and not folder.is_dir():
        raise ProjectsError(f"planning folder {folder} exists and is not a folder")
    if folder.is_dir() and any(folder.iterdir()):
        if not (is_git_repo(folder) and (folder / "idea.md").is_file()):
            raise ProjectsError(f"planning folder {folder} is not empty and is not a git repository that holds idea.md")
        if run([git_bin(), "-C", str(folder), "rev-parse", "--verify", "-q", "HEAD"], check=False).returncode != 0:
            try:
                idea_commit(folder)             # a first run that stopped before its commit
            except ProjectsError as error:
                raise ProjectsError(f"{error}; the planning folder {folder} is in place, run the same command again")
        return False
    try:
        folder.mkdir(parents=True, exist_ok=True)
        run([git_bin(), "init", "-q", "-b", "main", str(folder)])
        (folder / "idea.md").write_text(IDEA_MD.format(name=name, client=client), encoding="utf-8")
        idea_commit(folder)
    except (OSError, ProjectsError) as error:
        raise ProjectsError(f"{error}; the planning folder {folder} is in place, run the same command again")
    return True


def layout_commits(folder):
    """The full ids of the commits of the folder that changed the layout and hold one, newest first (contract 12.61).

    Every ref counts, so also those of `keep_approved_commits`, and also a commit whose change a merge dropped.
    Raises ProjectsError when git fails.
    """
    where = f"docs/specs/{LAYOUT_FILE}"
    git = [git_bin(), *NO_REPLACE, "-C", str(folder)]
    # `.git/info/grafts` hides parents, and NO_REPLACE does not switch it off (contract 12.64).
    env = dict(os.environ, GIT_GRAFT_FILE=os.devnull)
    # Not `git log`: the config of the folder can change what it shows.
    changed = run([*git, "rev-list", "--all", "--full-history", "--date-order", "--", where], env=env).stdout.split()
    return [commit for commit in changed if run([*git, "ls-tree", commit, "--", where], env=env).stdout]


def keep_approved_commits(folder, commits):
    """Write one ref for each of these commits that the folder has (contract 12.64).

    `idea remove` deletes the list of the registry, and a rewritten history leaves the commits without a branch.
    Raises ProjectsError when git cannot write a ref.
    """
    for commit in commits:
        if (isinstance(commit, str) and FULL_COMMIT.fullmatch(commit)
                and run([git_bin(), *NO_REPLACE, "-C", str(folder), "cat-file", "-e", f"{commit}^{{commit}}"],
                        check=False).returncode == 0):
            # --no-deref: a symbolic ref of this name must not move a branch.
            git_text(folder, *NO_HOOKS, "update-ref", "--no-deref", f"{APPROVED_REFS}{commit}", commit)


def idea_set_context(home, room_id, context):
    """Set the room's context when it differs from `context`. True when it was set."""
    have = room_call(home, "groups.state", {"room_id": room_id}).get("context") or {}
    if not any(have.get(key) != value for key, value in context.items()):
        return False
    room_call(home, "groups.context", {
        "room_id": room_id, "event_id": idea_event_id(room_id, "context", context["purpose"], context["notes"],
                                                      context["routing"], context["lead_member_id"]),
        **context})
    return True


def cmd_idea_add(home, args):
    slug, client_slug = check_name(args.slug, "slug"), check_name(args.client, "client")
    name = _text(80, "name")(args.name) if args.name is not None else slug
    settings = load_settings(home)[1]
    pm = settings["pmProfile"]
    members = idea_members(args.members, pm)
    kickoff = idea_text(args.kickoff, args.kickoff_file, "kickoff", "kickoff")
    interview = bool(args.interview)
    with registry_lock(home):
        data = load_registry(home)
        if any(i.get("slug") == slug for i in ideas_of(data)):
            raise ProjectsError(f"idea {slug!r} already exists")
        client = ensure_client(data, client_slug)
    missing = [m for m in members + ([INTERVIEW_PROFILE] if interview and INTERVIEW_PROFILE not in members else [])
               if not (home / "profiles" / m).is_dir()]
    if missing:
        raise ProjectsError(f"no profile directory under {home / 'profiles'} for {', '.join(missing)}: "
                            "create the profiles with install.sh --create-profiles")
    folder = absolute(str(Path(client.get("dataDir") or settings["dataDir"]) / client_slug / "_planning" / slug))
    check_path_text(folder)
    room_name = f"{client['name']} / {name} planning"
    context = idea_context(name, client_slug, folder, pm)
    created = {"folder": False, "room": False, "kickoff": False}
    created["folder"] = idea_folder(folder, name, client_slug)
    try:
        try:
            # `idea remove` deleted what the registry knew of the earlier plans, and the folder still has them.
            earlier = [] if created["folder"] else layout_commits(folder)
        except ProjectsError:
            raise ProjectsError("the earlier plans cannot be read")
        if interview and kickoff is not None:
            try:
                idea_first_words(folder, name, client_slug, kickoff)
            except (OSError, UnicodeDecodeError, ProjectsError) as error:
                raise ProjectsError(str(error))
        caps = room_call(home, "groups.capabilities", {})
        seatable = caps.get("seatable_profiles") if isinstance(caps.get("seatable_profiles"), list) else []
        unserved = [m for m in members if m not in seatable]
        if unserved:
            raise ProjectsError(f"the gateway does not serve the profile(s) {', '.join(unserved)}: a running gateway "
                                "serves a new profile after its next profile rescan or a restart")
        room_id, room_seq, created["room"] = create_idea_room(home, client_slug, slug, room_name, members, 1)
        idea_set_context(home, room_id, context)
        if kickoff is not None and not interview:
            message = stage_idea_message(kickoff, idea_member(pm)["handle"])
            sent = room_call(home, "groups.send", {
                "room_id": room_id, "event_id": idea_event_id(room_id, "send", IDEA_THREAD, message),
                "payload": {"thread_id": IDEA_THREAD, "text": message}})
            created["kickoff"] = not (sent.get("event") or {}).get("idempotent")
        with registry_lock(home):
            data = load_registry(home)
            ideas = ideas_of(data)
            if any(i.get("slug") == slug for i in ideas):
                raise ProjectsError(f"idea {slug!r} already exists")
            ensure_client(data, client_slug)
            entry = {"slug": slug, "client": client_slug, "name": name, "path": str(folder), "room": room_id,
                     "roomSeq": room_seq, "roomName": room_name,
                     "members": members, "status": "planning", "stage": "interview" if interview else "idea",
                     "round": 0,
                     "projects": [], "createdAt": now(), **({"earlierLayouts": earlier} if earlier else {})}
            ideas.append(entry)
            write_json_atomic(registry_path(home), data)
    except ProjectsError as error:
        raise ProjectsError(f"{error}; the planning folder {folder} is in place, run the same command again")
    out = {"idea": entry, "created": created, "open": f"Webapp > Bots > {room_name}"}
    if interview:
        out["interview"] = idea_interview(home, entry)
    return out


def iso_time(value):
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    try:
        return datetime.datetime.fromtimestamp(value, datetime.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    except (OverflowError, OSError, ValueError):
        return None


def room_events(rooms, home, room_id, since=0):
    """(events oldest first, latest_seq): every page of groups.log after `since`. Raises RoomError."""
    events, latest = [], since
    for _ in range(100000):
        page = room_rpc(home, "groups.log", {"room_id": room_id, "since_seq": since})
        got = [e for e in page.get("events") or [] if isinstance(e, dict)]
        events.extend(got)
        if isinstance(page.get("latest_seq"), int):
            latest = page["latest_seq"]
        cursor = page.get("cursor")
        if not page.get("has_more") or not isinstance(cursor, int) or cursor <= since:
            break
        since = cursor
    events.sort(key=lambda e: e.get("seq") if isinstance(e.get("seq"), int) else 0)
    return events, latest


def event_text(event):
    text = (event.get("payload") or {}).get("text")
    return text if isinstance(text, str) else ""


MENTION = re.compile(r"@([A-Za-z0-9][A-Za-z0-9._:-]*)")


def idea_unwoken(entry, events, working, activity):
    """Handles, in member order, that the last member message after the last operator message named in a way the
    room does not wake (contract 12.11.5): `@product:` for the member `product`. [] unless the room is not
    working and its last activity after the last operator message is `settled`."""
    if working or activity != "settled":
        return []
    users = [n for n, e in enumerate(events) if e.get("kind") == "message.user"]
    after = events[users[-1] + 1:] if users else events
    spoken = [n for n, e in enumerate(after) if e.get("kind") == "message.member"]
    if not spoken:
        return []
    last = after[spoken[-1]]
    profiles = [m for m in entry.get("members") or [] if isinstance(m, str)]
    handles = {idea_member(m)["handle"].casefold(): m for m in profiles}
    author = (last.get("actor") or {}).get("id") or (last.get("payload") or {}).get("member_id")
    found = set()
    for match in MENTION.finditer(event_text(last)):
        text = match.group(1)
        trimmed = text.rstrip("._:-").casefold()
        if text.casefold() not in handles and trimmed in handles:
            found.add(handles[trimmed])
    posted = {(e.get("actor") or {}).get("id") or (e.get("payload") or {}).get("member_id")
              for e in after[spoken[-1] + 1:] if e.get("kind") == "message.member"}
    return [idea_member(m)["handle"] for m in profiles if m in found and m != author and m not in posted]


def idea_room_view(state, events, latest, entry=None):
    status = state.get("driver_status") if isinstance(state.get("driver_status"), dict) else {}
    working = bool(status.get("working"))
    pending = status.get("pending_actions")
    messages = [e for e in events if e.get("kind") in ("message.user", "message.member")]
    users = [n for n, e in enumerate(events) if e.get("kind") == "message.user"]
    after = events[users[-1] + 1:] if users else events
    activity = [(e.get("payload") or {}).get("status") for e in after if e.get("kind") == "room.activity"]
    members = [e for e in after if e.get("kind") == "message.member"]
    last_activity = activity[-1] if activity and activity[-1] in ("settled", "bounded") else None
    return {"working": working, "blocked": bool(status.get("blocked")),
            "pendingActions": len(pending) if isinstance(pending, list) else 0, "latestSeq": latest,
            "messages": len(messages),
            "lastActivity": last_activity,
            "waitingForOperator": not working and bool(members) and "@user" in event_text(members[-1]),
            "lastMessageAt": iso_time(messages[-1].get("created_at")) if messages else None,
            "unwoken": idea_unwoken(entry or {}, events, working, last_activity)}


def spec_status(data):
    """The `status` in the front matter of the bytes of a `spec.md`, or None."""
    try:
        return _text_of(spec_front_matter(data.decode("utf-8", "replace"))[0].get("status"), None)
    except (ValueError, TypeError, AttributeError):
        return None


def idea_folder_view(entry):
    folder = Path(entry.get("path") or "")
    specs = folder / "docs" / "specs"
    spec = specs / "spec.md"
    status, count = None, None
    if spec.is_file():
        try:
            status = spec_status(spec.read_bytes())
        except OSError:
            status = None
    try:
        listed = json.loads((specs / "repositories.json").read_text(encoding="utf-8"))
        if isinstance(listed, dict):
            listed = listed.get("repositories")
        count = len(listed) if isinstance(listed, list) else None
    except (OSError, ValueError, RecursionError):
        count = None
    return {"exists": bool(entry.get("path")) and folder.is_dir(), "spec": spec.is_file(), "specStatus": status,
            "repositories": count}


def idea_room_read_full(home, entry, probe=False):
    """(room view or None, events, warning or None, gone). A room that cannot be read: view None. With `probe`, a
    failed groups.state is followed by groups.list on the same session: the room is gone exactly when that call
    succeeds and does not list the id (contract 12.11.4); a gone room has no warning."""
    rooms = room_client()
    try:
        state = room_rpc(home, "groups.state", {"room_id": entry.get("room")})
        events, latest = room_events(rooms, home, entry.get("room"))
        return idea_room_view(state, events, latest, entry), events, None, False
    except rooms.RoomError as error:
        if probe and entry.get("room") and room_is_listed(home, entry.get("room")) is False:
            return None, [], None, True
        warning = f"idea {entry.get('slug')}: the planning room could not be read: {error}"
        if error.reason == "permission_denied":
            warning += " (the gateway does not know this room, or this connection may not read it)"
        return None, [], warning, False


def idea_room_read(home, entry):
    """(room view or None, events, warning or None). A room that cannot be read: view None."""
    room, events, warning, _ = idea_room_read_full(home, entry)
    return room, events, warning


def idea_state(home, entry):
    """(state, warning or None). A gateway that cannot be reached, or does not know the room: room null.
    `state.roomGone`: the gateway lists no such room (contract 12.11.4)."""
    room, _, warning, gone = idea_room_read_full(home, entry, probe=True)
    return {"folder": idea_folder_view(entry), "room": room, "roomGone": gone}, warning


def idea_plan_commit(folder, head="HEAD"):
    """The newest commit at or before `head` that changes something below docs/specs/, or None (contract 12.58).

    A commit of questions.json or idea.md alone does not change what the operator read.
    """
    if not is_git_repo(folder):
        return None
    logged = run([git_bin(), "-C", str(folder), "rev-list", "-1", head, "--", "docs/specs"], check=False)
    return logged.stdout.strip() or None if logged.returncode == 0 else None


def with_plan_commit(entry):
    """`entry` with `planCommit`. The registry does not store it."""
    # An entry without a path must not read the repository of the current directory.
    path = entry.get("path")
    return {**entry, "planCommit": idea_plan_commit(Path(path)) if path else None}


def cmd_idea_list(home, args):
    ideas = [with_plan_commit(i) for i in ideas_of(load_registry(home))
             if not args.client or i.get("client") == args.client]
    warnings = []
    if args.state:
        for entry in ideas:
            entry["state"], warning = idea_state(home, entry)
            if warning:
                warnings.append(warning)
    out = {"ideas": ideas}
    if warnings:
        out["warning"] = "; ".join(warnings)
    return out


def cmd_idea_show(home, args):
    entry = dict(find_idea(load_registry(home), args.slug))
    state, warning = idea_state(home, entry)
    room = state["room"]
    process = idea_process(entry, None if room is None else room["working"],
                           paused=room is not None and room["lastActivity"] == "bounded")
    if state["roomGone"]:
        process.update(waitingOn="you", action="restart")
    elif room is not None and room["unwoken"] and idea_stage_of(entry) in ("idea", "clarifications", "review", "plan"):
        process.update(waitingOn="you", action="wake")
        process.pop("canPlan", None)
    out = {"idea": with_plan_commit(entry), "state": state, "process": process}
    if idea_stage_of(entry) == "interview":
        out["interview"] = idea_interview(home, entry)
    if warning:
        out["warning"] = warning
    return out


def cmd_idea_say(home, args):
    entry = find_idea(load_registry(home), args.slug)
    text = idea_text(args.text, args.text_file, "text", "text")
    if text is None:
        raise ProjectsError("give --text or --text-file")
    sent = room_call(home, "groups.send", {
        "room_id": entry["room"], "event_id": "ifp-" + uuid.uuid4().hex,   # a repeated text is a new message
        "payload": {"thread_id": IDEA_THREAD, "text": text}})
    seq = (sent.get("event") or {}).get("seq")
    if not isinstance(seq, int):
        raise ProjectsError("groups.send: the gateway's reply has no event number")
    return {"slug": entry["slug"], "seq": seq}


def cmd_idea_log(home, args):
    if args.since < 0:
        raise ProjectsError("--since must be 0 or more")
    entry = find_idea(load_registry(home), args.slug)
    rooms = room_client()
    try:
        events, latest = room_events(rooms, home, entry["room"], args.since)
    except rooms.RoomError as error:
        raise ProjectsError(f"groups.log: {error}")
    messages = []
    for event in events:
        kind = event.get("kind")
        if kind not in ("message.user", "message.member"):
            continue
        who = "user" if kind == "message.user" else str((event.get("actor") or {}).get("id")
                                                        or (event.get("payload") or {}).get("member_id") or "member")
        messages.append({"seq": event.get("seq"), "from": who, "text": event_text(event),
                         "at": iso_time(event.get("created_at"))})
    return {"slug": entry["slug"], "messages": messages, "latestSeq": latest}


def idea_disband(home, room_id):
    """`groups.disband`. True when it succeeded; False when it failed and `groups.list` does not list the room (gone,
    which is not an error: the gateway answers `permission_denied` for a room it does not know, run live).
    A listed room, or a list that cannot be read, is an error."""
    rooms = room_client()
    try:
        room_rpc(home, "groups.disband", {"room_id": room_id})
        return True
    except rooms.RoomError as error:
        if room_is_listed(home, room_id) is not False:
            raise ProjectsError(f"groups.disband: {error}")
        return False


def cmd_idea_remove(home, args):
    entry = find_idea(load_registry(home), args.slug)
    disbanded = False
    if args.disband:
        disbanded = idea_disband(home, entry["room"])
    with registry_lock(home):
        data = load_registry(home)
        ideas = ideas_of(data)
        data["ideas"] = [i for i in ideas if i.get("slug") != entry["slug"]]
        write_json_atomic(registry_path(home), data)
    return {"removed": entry["slug"], "disbanded": disbanded, "folder": entry.get("path")}


class PartialFailure(ProjectsError):
    """A command that did part of its work: `out` is printed on stdout, then the error and exit 1."""

    def __init__(self, message, out):
        super().__init__(message)
        self.out = out


NOTIFY_MESSAGE_MAX = 1900
NOTIFY_EXCERPT_MAX = 600
NOTIFY_REASONS = {"waiting": "the planning team is waiting for your answer",
                  "unwoken": 'the lead named members that the room did not wake: use "Wake the team" on the Projects page',
                  "pending": "a command is waiting for your approval",
                  "bounded": "the discussion is paused at its limit: say Continue"}


def idea_needs_operator(room):
    """The reason key when the room waits for the operator, else None."""
    if room["working"]:
        return None
    if room["waitingForOperator"]:
        return "waiting"
    if room.get("unwoken"):
        return "unwoken"
    if room["pendingActions"] > 0:
        return "pending"
    if room["lastActivity"] == "bounded":
        return "bounded"
    return None


def last_member_text(events):
    """The text of the last member message after the last operator message, or ''."""
    users = [n for n, e in enumerate(events) if e.get("kind") == "message.user"]
    after = events[users[-1] + 1:] if users else events
    members = [e for e in after if e.get("kind") == "message.member"]
    return event_text(members[-1]).strip() if members else ""


def idea_notify_text(entry, reason, excerpt, user, machine):
    """The text for `ideas.notifyChannel`. One bot speaks for several roles there, so line 1 says who wrote it."""
    name = entry.get("roomName") or entry.get("room") or entry.get("slug")
    source = f"From the planning team of {name}" + (f", on {guide_name(machine)}" if machine else "")
    head = source + "\n" + (f"<@{user}> " if user else "") + f"**{name}**: {NOTIFY_REASONS[reason]}"
    tail = f"Open Webapp > Bots > {name}"
    if len(excerpt) > NOTIFY_EXCERPT_MAX:
        excerpt = excerpt[:NOTIFY_EXCERPT_MAX - 1].rstrip() + "…"

    def build(text):
        quote = "\n".join("> " + line for line in text.splitlines()) if text else ""
        return "\n".join(part for part in (head, quote, tail) if part)

    message = build(excerpt)
    while len(message) > NOTIFY_MESSAGE_MAX and excerpt:
        excerpt = excerpt[:max(0, len(excerpt) - (len(message) - NOTIFY_MESSAGE_MAX) - 1)].rstrip()
        excerpt = excerpt + "…" if excerpt else ""
        message = build(excerpt)
    return message[:NOTIFY_MESSAGE_MAX]


def cmd_idea_notify(home, args):
    settings = load_settings(home)[1]
    channel, user = settings["ideas"]["notifyChannel"], settings["ideas"]["notifyUser"]
    machine = machine_name(settings) if settings["discord"]["showPlace"] else None
    if channel is None:
        return {"notified": [], "checked": 0, "off": True}
    data = load_registry(home)
    if args.slug:
        entry = find_idea(data, args.slug)
        entries = [entry] if entry.get("status") == "planning" else []
        if not entries:
            raise ProjectsError(f"idea {args.slug!r} is {entry.get('status')!r}, not 'planning': nothing to check")
    else:
        entries = [e for e in ideas_of(data) if e.get("status") == "planning"]
    out = {"notified": [], "checked": len(entries), "skipped": [], "failed": []}
    for entry in entries:
        slug = entry.get("slug")
        room, events, warning = idea_room_read(home, entry)
        if room is None:
            out["skipped"].append({"slug": slug, "warning": warning})
            continue
        reason = idea_needs_operator(room)
        seen = entry.get("notifiedSeq")
        if reason is None or room["latestSeq"] <= (seen if isinstance(seen, int) and not isinstance(seen, bool) else 0):
            continue
        if args.dry_run:
            out["notified"].append(slug)
            continue
        payload = {"content": idea_notify_text(entry, reason, last_member_text(events), user, machine),
                   "allowed_mentions": {"parse": [], "users": [user] if user else []}}
        try:
            discord_request("POST", f"/channels/{channel}/messages", payload)
        except ProjectsError as error:
            out["failed"].append({"slug": slug, "error": str(error)})
            continue
        out["notified"].append(slug)
        with registry_lock(home):
            fresh = load_registry(home)
            for stored in ideas_of(fresh):
                if stored.get("slug") == slug:
                    stored["notifiedSeq"] = room["latestSeq"]
            write_json_atomic(registry_path(home), fresh)
    if args.dry_run:
        out["dryRun"] = True
    if out["failed"]:
        raise PartialFailure("; ".join(f"idea {f['slug']}: {f['error']}" for f in out["failed"]), out)
    return out


def idea_name_list(option, what):
    """The names of `--add` or `--remove` (comma separated), each one checked as a name."""
    if option is None:
        return []
    return [check_name(n.strip(), what) for n in option.split(",")]


def cmd_idea_members(home, args):
    """Change the roster of the idea's room and keep the room (contract 12.14.5)."""
    if args.add is None and args.remove is None:
        raise ProjectsError("give --add or --remove")
    add, remove = idea_name_list(args.add, "member"), idea_name_list(args.remove, "member")
    entry = dict(find_idea(load_registry(home), args.slug))
    if entry.get("status") != "planning":
        raise ProjectsError(f"idea {entry.get('slug')!r} is {entry.get('status')!r}, not 'planning'")
    stored = [m for m in entry.get("members") or [] if isinstance(m, str)]
    for name in remove:
        if name not in stored:
            raise ProjectsError(f"{name} is not a member of the room")
    for name in add:
        if name in stored:
            raise ProjectsError(f"{name} is a member already")
    both = [n for n in add if n in remove]
    if both:
        raise ProjectsError(f"{both[0]} is in --add and in --remove")
    pm = load_settings(home)[1]["pmProfile"]
    target = idea_members(",".join([*(m for m in stored if m not in remove), *add]), pm)
    missing = [m for m in add if not (home / "profiles" / m).is_dir()]
    if missing:
        raise ProjectsError(f"no profile directory under {home / 'profiles'} for {', '.join(missing)}: "
                            "create the profiles with install.sh --create-profiles")
    rooms = room_client()
    try:
        state = room_rpc(home, "groups.state", {"room_id": entry.get("room")})
    except rooms.RoomError as error:
        warning = f"idea {entry.get('slug')}: the planning room could not be read: {error}"
        if error.reason == "permission_denied":
            warning += " (the gateway does not know this room, or this connection may not read it)"
        raise ProjectsError(warning)
    status = state.get("driver_status") if isinstance(state.get("driver_status"), dict) else {}
    if status.get("working"):
        raise ProjectsError("the team is still working")
    room = state.get("room") if isinstance(state.get("room"), dict) else {}
    revision = room.get("revision")
    present = [m.get("member_id") for m in room.get("members") or [] if isinstance(m, dict)]
    if add:
        caps = room_call(home, "groups.capabilities", {})
        seatable = caps.get("seatable_profiles") if isinstance(caps.get("seatable_profiles"), list) else []
        unserved = [m for m in add if m not in seatable]
        if unserved:
            raise ProjectsError(f"the gateway does not serve the profile(s) {', '.join(unserved)}: a running gateway "
                                "serves a new profile after its next profile rescan or a restart")
    changed = present != target
    if changed:
        room_call(home, "groups.members.update", {
            "room_id": entry["room"], "expected_revision": revision,
            "event_id": idea_event_id(entry["room"], "members", str(revision), *target),
            "members": [idea_member(m) for m in target]})
    context = idea_context(entry.get("name") or entry["slug"], entry.get("client"), entry.get("path"), pm)
    context_changed = idea_set_context(home, entry["room"], context)
    with registry_lock(home):
        data = load_registry(home)
        for item in ideas_of(data):
            if item.get("slug") == entry["slug"]:
                item["members"] = target
        write_json_atomic(registry_path(home), data)
    return {"slug": entry["slug"], "members": target, "added": add, "removed": remove, "changed": changed,
            "contextChanged": context_changed}


def cmd_idea_context(home, args):
    entry = find_idea(load_registry(home), args.slug)
    pm = load_settings(home)[1]["pmProfile"]
    context = idea_context(entry.get("name") or entry["slug"], entry.get("client"), entry.get("path"), pm)
    return {"slug": entry["slug"], "changed": idea_set_context(home, entry["room"], context)}


# ---- the planning process: stages, the question queue (contract 12.8) -------------------------

IDEA_STAGES = ("interview", "idea", "clarifications", "review", "plan", "approved")
QUEUE_FILE = "questions.json"
QUEUE_ID = re.compile(r"Q[0-9]{1,4}")
QUEUE_STATUSES = ("open", "answered", "assumed", "withdrawn")
STAGE_IDEA_MESSAGE = (
    "[Planning process: stage Idea]\n"
    "The operator's idea, in their own words:\n\n"
    "{kickoff}\n\n"
    "@{pm} do this: 1. Add these words to idea.md. 2. Restate the idea in three sentences. 3. Ask the "
    "members, by @mention, for the questions that must be answered before a plan can be written. "
    "They may gather facts first, and you may ask follow-up rounds while a round brings new facts or "
    "questions: questions and facts only, no design. The members may question each other by @mention where their "
    "areas meet. 4. Write the question queue to questions.json: "
    "every question the operator must decide, grouped by subject, blocking questions first. There is no "
    "limit on the count: the operator answers them in a form. 5. Close with one short message: the "
    "restated idea, then every open question in full under the questions heading. Do not write a spec yet.")
STAGE_REVIEW_HEAD = ("[Planning process: stage Review, round {round}]\n"
                     "The operator answered {count} questions. The answers are in questions.json (commit {sha}):\n\n")
STAGE_REVIEW_TAIL = (
    "\n"
    "@{pm} do this: 1. Record the decisions in the plan files. 2. Open the review: @mention only the members "
    "whose area an answer touches, and name the answers. The team may take several rounds while a "
    "round gathers facts or produces questions for the operator: say what each further round is for, "
    "and stop when a round brings nothing new. 3. Close the review: update the plan files; add to "
    "questions.json each new question that the operator must decide, as many as the answers raise, and "
    "mark as blocking only those without which a plan cannot be written; a point the team can decide "
    "itself becomes an assumption with your choice, in open-questions.md. 4. Post one closing message of at most 200 words: what was decided, what "
    "changed, then every open question in full under the questions heading.")
STAGE_BRIEF_MESSAGE = (
    "[Planning process: stage Idea]\n"
    "The operator was interviewed about the idea. The operator's words and the brief are in idea.md "
    "(commit {sha}).\n\n"
    "@{pm} do this: 1. Read idea.md. Do not rewrite it. 2. Restate the idea in three sentences. 3. Ask the "
    "members, by @mention, to read idea.md and to give the questions that must be answered before a plan "
    "can be written. They may gather facts first, and you may ask follow-up rounds while a round brings "
    "new facts or questions: questions and facts only, no design. The members may question each other by "
    "@mention where their areas meet. Do not ask again what idea.md answers. "
    "4. Write the question queue to questions.json: every question the operator must decide, grouped by "
    "subject, blocking questions first. There is no limit on the count: the operator answers them in a "
    "form. 5. Close with one short message: the restated idea, then every open question in full under "
    "the questions heading. Do not write a spec yet.")
INTERVIEW_PROMPT = (
    "[Planning interview: {name}]\n"
    "Planning folder: {path}\n"
    "Interview me about this idea. Write what I say and the brief to idea.md in that folder. "
    "Do not plan, do not write a spec, do not build.")
STAGE_WAKE_MESSAGE = (
    "[Planning process: wake]\n"
    "{handles} the lead named you in the message above and the room did not wake you. Answer that message now, "
    "and end your reply as the room notes say.")
RESTART_PARAGRAPH = (
    "\nThis room replaces an earlier room. The planning folder holds the earlier work (questions.json, docs/specs). "
    "Read it first, keep what is still right, and do not ask the operator again what is answered there.")
INTERVIEW_REFUSAL = "the team has not started: finish the interview and start the team"
STAGE_REVISE_HEAD = ("[Planning process: stage Plan, revision round {round}]\n"
                     "The operator answered {count} questions about the plan. The answers are in questions.json "
                     "(commit {sha}):\n\n")
STAGE_REVISE_TAIL = (
    "\n"
    "@{pm} do this: 1. Record the decisions and revise the spec package and docs/specs/repositories.json. 2. Ask by "
    "@mention only the members whose area an answer touches, for objections that block the plan: one reply each. "
    "3. Add to questions.json each new question that the operator must decide, and commit; a point the team can "
    "decide itself becomes an assumption under \"Assumptions to approve\" in spec.md. 4. While a question is open, "
    "leave the spec status at draft and post every open question in full. When none is open, set the spec status to "
    "review, render spec.html and post what changed in at most 200 words. "
    "End with: \"Approve the plan on the Projects page, or tell me what to change.\"")
STAGE_PLAN_MESSAGE = (
    "[Planning process: stage Plan]\n"
    "The operator asked for the plan. {count} open questions were closed as assumptions (questions.json, status "
    "\"assumed\").\n\n"
    "@{pm} do this: 1. Finish the spec package and docs/specs/repositories.json from the decisions. List every assumption "
    "under \"Assumptions to approve\" in spec.md. 2. Ask each member once, by @mention, for objections that block the "
    "plan: one reply each, no new features. 3. Fix them, set the spec status to review, render spec.html and post the "
    "digest in at most 300 words: goals, the repositories with their features, the assumptions, what is out of scope. "
    "End with: \"Approve the plan on the Projects page, or tell me what to change.\"")
CHALLENGE = (
    "\n"
    "Challenge round: after the other members have answered and before your closing message, post one message "
    "that mentions the challenger alone (its handle is \"challenger\") and lists each decision you are about to "
    "record, the operator's answers among them, and each change to the scope or to the repository layout. The "
    "challenger answers once. Give each challenge an outcome under \"## Challenges\" in open-questions.md: held "
    "(with the fact that defeats the challenge), changed (what changed), or a question for the operator in "
    "questions.json. After the report, your closing message has the line \"Argued against:\" and one line for each "
    "challenge with its outcome; these lines are outside the word limit.")
AMEND_TEXT_MAX = 4000
STAGE_AMEND_MESSAGE = (
    "[Planning process: stage Plan, amendment {round}]\n"
    "The plan was approved{at}. The operator wants to change it:\n\n"
    "{text}\n\n"
    "@{pm} do this: 1. Revise the spec package and docs/specs/repositories.json for this change only, and add a line "
    "to the Changelog of spec.md. 2. Ask by @mention only the members whose area the change touches, for objections "
    "that block it: one reply each. 3. Add to questions.json each new question that the operator must decide, and "
    "commit. 4. Keep the name of each repository that is there. A repository that goes away stays in "
    "repositories.json with \"retired\": true. 5. While a question is open, leave the spec status at draft and post "
    "every open question in full. When none is open, set the spec status to review, render spec.html and post what "
    "changed in at most 200 words. End with: \"Approve the plan on the Projects page, or tell me what to change.\"")
STAGE_APPROVED_MESSAGE = ("[Planning process: stage Approved]\n"
                          "The operator approved the plan at commit {sha}. @{pm} do this: set the spec status to approved, "
                          "commit, and confirm in one line. No other member replies.")
QUEUE_MISSING = "there is no questions.json in the planning folder"
QUEUE_LONG = 1000        # why, an option's text and its because (contract 12.16; 300 before)
STAGE_QUEUE_FIX = ("\nThe file in the planning folder is not valid now: {problem}. Correct that and every other "
                   "entry that breaks the format; change no answer.")
STAGE_QUEUE_MESSAGE = ("[Planning process: question queue]\n"
                       "@{pm} do this: write every open question for the operator to questions.json in the format of the "
                       "skill's Team mode, blocking questions first, commit, and confirm with the count in one line. "
                       "No other member replies.")


def stage_idea_message(kickoff, pm):
    return STAGE_IDEA_MESSAGE.format(kickoff=kickoff, pm=pm)


def stage_review_message(round_number, answered, sha, note, pm, revise=False, challenger=False):
    """The REVIEW message, or with `revise` the plan revision message (contract 12.13). `answered`: [(question,
    answer)] in the order of the answers. Over 8000 characters the
    answer list is cut and a line `(N more: see questions.json)` closes it."""
    def one_line(text):
        return re.sub(r"\s*\n\s*", " ", text).strip()

    lines = []
    for question, answer in answered:
        parts = []
        option = next((o for o in question.get("options") or [] if o.get("key") == answer.get("option")), None)
        if answer.get("option") is not None:
            parts.append(f"({answer['option']}) {option['text'] if option else ''}")
        if answer.get("text") is not None:
            parts.append('"' + one_line(answer["text"]) + '"')
        lines.append(f"{question['id']} {one_line(question['text'])[:80]}: " + " | ".join(parts))
    head = (STAGE_REVISE_HEAD if revise else STAGE_REVIEW_HEAD).format(round=round_number, count=len(answered), sha=sha)
    tail = (f"Note from the operator: {note}\n" if note else "") + (STAGE_REVISE_TAIL if revise else STAGE_REVIEW_TAIL).format(pm=pm) \
        + (CHALLENGE if challenger else "")

    def build(shown):
        body = "\n".join(lines[:shown] + ([f"({len(lines) - shown} more: see questions.json)"] if shown < len(lines) else []))
        return head + body + ("\n" if body else "") + tail

    shown = len(lines)
    while shown > 0 and len(build(shown)) > IDEA_TEXT_MAX:
        shown -= 1
    return build(shown)


def parse_queue(text):
    """(data, None) for a valid question queue, else (None, the first problem found). Never repairs."""
    try:
        data = json.loads(text)
    except ValueError as error:
        return None, f"questions.json is not valid JSON: {error}"
    if not isinstance(data, dict):
        return None, "questions.json is not a JSON object"
    if data.get("version") != 1 or isinstance(data.get("version"), bool):
        return None, "questions.json: version must be 1"
    questions = data.get("questions")
    if not isinstance(questions, list):
        return None, "questions.json: questions must be a list"
    if len(questions) > 200:
        return None, f"questions.json: at most 200 questions, not {len(questions)}"

    def string(value, low, high):
        return isinstance(value, str) and low <= len(value) <= high

    seen = set()
    for n, q in enumerate(questions, 1):
        if not isinstance(q, dict):
            return None, f"questions.json: question {n} is not an object"
        qid = q.get("id")
        if not isinstance(qid, str) or not QUEUE_ID.fullmatch(qid):
            return None, f"questions.json: question {n} has an id that is not Q and 1 to 4 digits"
        if qid in seen:
            return None, f"questions.json: the id {qid} is used twice"
        seen.add(qid)
        for key, low, high in (("text", 1, 400), ("subject", 1, 40)):
            if not string(q.get(key), low, high):
                return None, f"questions.json: {qid} needs {key}: {low} to {high} characters"
        if "why" in q and not string(q["why"], 0, QUEUE_LONG):
            return None, f"questions.json: {qid} why must be at most {QUEUE_LONG} characters"
        if not isinstance(q.get("blocking"), bool):
            return None, f"questions.json: {qid} blocking must be true or false"
        options = q.get("options", [])
        if not isinstance(options, list) or len(options) > 6:
            return None, f"questions.json: {qid} options must be a list of at most 6"
        keys, recommended = set(), 0
        for o in options:
            if not isinstance(o, dict):
                return None, f"questions.json: {qid} has an option that is not an object"
            key = o.get("key")
            if not isinstance(key, str) or not re.fullmatch(r"[a-z]", key):
                return None, f"questions.json: {qid} has an option key that is not one lower-case letter"
            if key in keys:
                return None, f"questions.json: {qid} uses the option key {key} twice"
            keys.add(key)
            if not string(o.get("text"), 1, QUEUE_LONG):
                return None, f"questions.json: {qid} option {key} needs text: 1 to {QUEUE_LONG} characters"
            if "recommended" in o and not isinstance(o["recommended"], bool):
                return None, f"questions.json: {qid} option {key}: recommended must be true or false"
            recommended += 1 if o.get("recommended") else 0
            if "because" in o and not string(o["because"], 0, QUEUE_LONG):
                return None, f"questions.json: {qid} option {key}: because must be at most {QUEUE_LONG} characters"
        if recommended > 1:
            return None, f"questions.json: {qid} has more than one recommended option"
        if q.get("status") not in QUEUE_STATUSES:
            return None, f"questions.json: {qid} status must be one of {', '.join(QUEUE_STATUSES)}"
        if q["status"] in ("answered", "assumed") and not isinstance(q.get("answer"), dict):
            return None, f"questions.json: {qid} is {q['status']} and needs an answer object"
    return data, None


def idea_queue(entry):
    """(data, problem): the question queue of the planning folder. The working file when it exists (it is the
    newer one when it differs from the commit), else the committed file."""
    folder = Path(entry.get("path") or "")
    path = folder / QUEUE_FILE
    try:
        text = path.read_text(encoding="utf-8")
    except FileNotFoundError:
        text = None
    except (OSError, UnicodeDecodeError) as error:
        return None, f"questions.json cannot be read: {error}"
    if text is None and folder.is_dir() and is_git_repo(folder):
        shown = run([git_bin(), "-C", str(folder), "show", f"HEAD:{QUEUE_FILE}"], check=False)
        text = shown.stdout if shown.returncode == 0 else None
    if text is None:
        return None, QUEUE_MISSING
    return parse_queue(text)


def queue_open(data):
    """The open questions: blocking first, then by number."""
    found = [q for q in (data or {}).get("questions", []) if q.get("status") == "open"]
    return sorted(found, key=lambda q: (not q["blocking"], int(q["id"][1:])))


def idea_stage_of(entry):
    stage = entry.get("stage")
    return stage if stage in IDEA_STAGES else "idea"


def idea_round_of(entry):
    value = entry.get("round")
    return value if isinstance(value, int) and not isinstance(value, bool) and value >= 0 else 0


def idea_process(entry, working, queue=None, paused=False):
    """The derived state of the planning process. `working`: True or False, None when the room cannot be read.
    `paused`: the last room.activity after the last operator message is `bounded`; it adds `paused` and changes
    nothing else."""
    stored = idea_stage_of(entry)
    if stored == "interview":           # the room is not read, there is no queue yet, nothing is paused
        return {"stage": "interview", "round": 0, "waitingOn": "you", "action": "interview",
                "openQuestions": 0, "blockingOpen": 0, "queueProblem": None}
    data, problem = queue if queue is not None else idea_queue(entry)
    opened = queue_open(data)
    blocking = sum(1 for q in opened if q["blocking"])
    out = {"stage": stored, "round": idea_round_of(entry), "waitingOn": "nobody", "action": "none",
           "openQuestions": len(opened), "blockingOpen": blocking, "queueProblem": problem}
    if working is None:
        return out
    if working:
        out.update(waitingOn="team", action="wait")
    elif stored in ("idea", "clarifications", "review"):
        out["waitingOn"] = "you"
        if problem:
            out["action"] = "publish"
        elif opened:
            out.update(stage="clarifications", action="answer")
            if not blocking:
                out["canPlan"] = True
        else:
            out.update(stage="review", action="plan")
    elif stored == "plan":
        view = idea_folder_view(entry)
        if problem and problem != QUEUE_MISSING:    # a queue that cannot be read hides its questions (contract 12.16)
            out.update(waitingOn="you", action="publish")
        elif opened and not problem:        # the plan raised questions (contract 12.13): answer them, the stage stays
            out.update(waitingOn="you", action="answer")
        elif view["specStatus"] == "review" and view["repositories"] is not None:
            out.update(waitingOn="you", action="approve")
    elif entry.get("status") != "handed-off":      # after the hand-off nobody has to act (contract 12.33)
        out.update(waitingOn="you", action="hand-off")
    if paused and working is False:
        out["paused"] = True
    return out


def idea_working(home, entry):
    """(working, warning): one groups.state call. working None when the room cannot be read."""
    rooms = room_client()
    try:
        state = room_rpc(home, "groups.state", {"room_id": entry.get("room")})
    except rooms.RoomError as error:
        warning = f"idea {entry.get('slug')}: the planning room could not be read: {error}"
        if error.reason == "permission_denied":
            warning += " (the gateway does not know this room, or this connection may not read it)"
        return None, warning
    status = state.get("driver_status") if isinstance(state.get("driver_status"), dict) else {}
    return bool(status.get("working")), None


def idea_gate(home, entry, stages=None):
    """Refuse unless the idea is being planned, in one of `stages`, and the team is idle."""
    if entry.get("status") != "planning":
        raise ProjectsError(f"idea {entry.get('slug')!r} is {entry.get('status')!r}, not 'planning'")
    if idea_stage_of(entry) == "interview" and not (stages and "interview" in stages):
        raise ProjectsError(INTERVIEW_REFUSAL)
    if stages is not None and idea_stage_of(entry) not in stages:
        raise ProjectsError(f"idea {entry.get('slug')!r} is in stage {idea_stage_of(entry)!r}, "
                            f"not {' or '.join(repr(s) for s in stages)}")
    idea_idle(home, entry)


def idea_idle(home, entry):
    """Refuse while the team works, and when the room cannot be read."""
    working, warning = idea_working(home, entry)
    if working is None:
        raise ProjectsError(warning)
    if working:
        raise ProjectsError("the team is still working")


def idea_has_words(entry, text):
    """idea.md holds more than the header that `idea add` writes (contract 12.9: `ideaFile`)."""
    bare = IDEA_MD.format(name=entry.get("name"), client=entry.get("client")).strip()
    return bool(text.strip()) and text.strip() != bare


def idea_interview(home, entry):
    """The `interview` object of `idea show` (contract 12.9), for stage interview."""
    try:
        text = (Path(entry.get("path") or "") / "idea.md").read_text(encoding="utf-8", errors="replace")
    except OSError:
        text = ""
    return {"profile": INTERVIEW_PROFILE,
            "prompt": INTERVIEW_PROMPT.format(name=entry.get("name"), path=entry.get("path")),
            "ideaFile": idea_has_words(entry, text), "brief": any(line.rstrip() == "## Brief" for line in text.splitlines())}


def idea_head(folder):
    return run([git_bin(), "-C", str(folder), "rev-parse", "HEAD"]).stdout.strip()


def idea_commit_file(folder, message):
    """Commit questions.json alone. The new HEAD, or None when there was nothing to commit."""
    run([git_bin(), "-C", str(folder), "add", "--", QUEUE_FILE])
    if run([git_bin(), "-C", str(folder), "diff", "--cached", "--quiet", "--", QUEUE_FILE], check=False).returncode == 0:
        return None
    run([git_bin(), "-C", str(folder), "commit", "-q", "-m", message, "--", QUEUE_FILE])
    return idea_head(folder)


def idea_send(home, entry, event_id, text):
    sent = room_call(home, "groups.send", {"room_id": entry["room"], "event_id": event_id,
                                           "payload": {"thread_id": IDEA_THREAD, "text": text}})
    seq = (sent.get("event") or {}).get("seq")
    if not isinstance(seq, int) or isinstance(seq, bool):
        raise ProjectsError("groups.send: the gateway's reply has no event number")
    return seq


def idea_lead(home):
    return idea_member(load_settings(home)[1]["pmProfile"])["handle"]


def idea_store(home, slug, drop=(), **fields):
    """Write `fields` of one idea entry and remove the keys in `drop`. Call it inside registry_lock only."""
    data = load_registry(home)
    for stored in ideas_of(data):
        if stored.get("slug") == slug:
            stored.update(fields)
            for key in drop:
                stored.pop(key, None)
    write_json_atomic(registry_path(home), data)


def idea_valid_queue(entry):
    data, problem = idea_queue(entry)
    if problem:
        raise ProjectsError(f"the question queue has a problem: {problem}")
    return data


def cmd_idea_start(home, args):
    """End the interview: commit idea.md, post the IDEA-BRIEF message, stage `idea` (contract 12.9)."""
    pm = idea_lead(home)
    with registry_lock(home):
        entry = dict(find_idea(load_registry(home), args.slug))
        idea_gate(home, entry, ("interview",))
        folder = Path(entry["path"])
        try:
            empty = not idea_has_words(entry, (folder / "idea.md").read_text(encoding="utf-8", errors="replace"))
        except OSError:
            empty = True
        if empty:
            raise ProjectsError("idea.md is empty: hold the interview first, or write the idea into it")
        sha = idea_commit_idea_md(folder, "idea: brief") or idea_head(folder)
        message = STAGE_BRIEF_MESSAGE.format(sha=sha, pm=pm)
        if (folder / QUEUE_FILE).exists() or (folder / "docs" / "specs" / "spec.md").exists():
            message += RESTART_PARAGRAPH        # a restarted room: the folder holds the earlier work (12.11.7)
        try:
            seq = idea_send(home, entry, idea_event_id(entry["room"], "brief", message), message)
        except ProjectsError as error:
            raise ProjectsError(f"{error}; idea.md is committed in {folder} (commit {sha}) but the message to the "
                                "room was not posted: run the same command again")
        idea_store(home, entry["slug"], stage="idea")
    return {"slug": entry["slug"], "commit": sha, "seq": seq}


def cmd_idea_wake(home, args):
    """Wake the members that the lead named in a way the room does not wake (contract 12.11.6)."""
    entry = dict(find_idea(load_registry(home), args.slug))
    idea_gate(home, entry)
    room, _, warning = idea_room_read(home, entry)
    if room is None:
        raise ProjectsError(warning)
    if room["working"]:
        raise ProjectsError("the team is still working")
    woken = room["unwoken"]
    if not woken:
        raise ProjectsError("no member waits to be woken")
    message = STAGE_WAKE_MESSAGE.format(handles=" ".join(f"@{h}" for h in woken))
    seq = idea_send(home, entry, idea_event_id(entry["room"], "wake", str(room["latestSeq"])), message)
    return {"slug": entry["slug"], "woken": woken, "seq": seq}


def cmd_idea_restart(home, args):
    """Replace the room, keep the idea (contract 12.11.7). The planning folder is never touched.

    During an amendment the new room gets the AMEND message again, and the stage stays `plan` (contract 12.52).
    """
    entry = dict(find_idea(load_registry(home), args.slug))
    if entry.get("status") != "planning":
        raise ProjectsError(f"idea {entry.get('slug')!r} is {entry.get('status')!r}, not 'planning'")
    members = [m for m in entry.get("members") or [] if isinstance(m, str)]
    room_name = entry.get("roomName")
    if not members or not isinstance(room_name, str) or not room_name:
        raise ProjectsError(f"idea {entry.get('slug')!r} has no members or no roomName in the registry")
    pm = load_settings(home)[1]["pmProfile"]
    disbanded = idea_disband(home, entry["room"])
    caps = room_call(home, "groups.capabilities", {})
    seatable = caps.get("seatable_profiles") if isinstance(caps.get("seatable_profiles"), list) else []
    unserved = [m for m in members if m not in seatable]
    if unserved:
        raise ProjectsError(f"the gateway does not serve the profile(s) {', '.join(unserved)}: a running gateway "
                            "serves a new profile after its next profile rescan or a restart")
    room_id, room_seq, created = create_idea_room(home, entry["client"], entry["slug"], room_name, members,
                                                  idea_seq_of(entry) + 1)
    idea_set_context(home, room_id, idea_context(entry.get("name") or entry["slug"], entry.get("client"),
                                                 entry.get("path"), pm))
    amending = entry.get("amending")
    text = amending.get("text") if isinstance(amending, dict) else None     # an older entry has no text
    lead = idea_lead(home)
    with registry_lock(home):
        if text:
            # The post comes before the store. After a failed post the entry still names the old room, and the
            # next `idea restart` finds the new room and posts there.
            send_amendment(home, dict(entry, room=room_id), idea_round_of(entry), amending["commit"], text, lead)
            reached = {"stage": "plan"}
        else:
            reached = {"stage": "interview", "round": 0}
        idea_store(home, entry["slug"], drop=("notifiedSeq",), room=room_id, roomSeq=room_seq, **reached)
    return {"slug": entry["slug"], "room": room_id, "roomName": room_name, "roomSeq": room_seq,
            "disbanded": disbanded, "created": created, "stage": reached["stage"],
            "interview": None if text else idea_interview(home, entry)}


def cmd_idea_questions(home, args):
    entry = dict(find_idea(load_registry(home), args.slug))
    if idea_stage_of(entry) == "interview":
        raise ProjectsError(INTERVIEW_REFUSAL)
    pm = idea_lead(home)
    if args.request:
        idea_gate(home, entry)
        # random event id: asking again for the same queue is a new request, not a repeat
        problem = idea_queue(entry)[1]
        fix = STAGE_QUEUE_FIX.format(problem=problem) if problem and problem != QUEUE_MISSING else ""
        seq = idea_send(home, entry, "ifp-" + uuid.uuid4().hex, STAGE_QUEUE_MESSAGE.format(pm=pm) + fix)
        return {"slug": entry["slug"], "seq": seq}
    room, _, warning = idea_room_read(home, entry)     # the whole room: `paused` needs the log
    data, problem = idea_queue(entry)
    process = idea_process(entry, None if room is None else room["working"], (data, problem),
                           paused=room is not None and room["lastActivity"] == "bounded")
    out = {"slug": entry["slug"], "process": process,
           "questions": queue_open(data),
           "answered": sum(1 for q in (data or {}).get("questions", []) if q.get("status") == "answered"),
           "problem": problem}
    if warning:
        out["warning"] = warning
    return out


def cmd_idea_continue(home, args):
    """Give a discussion that stopped at its limit one more budget (groups.continue)."""
    entry = dict(find_idea(load_registry(home), args.slug))
    if idea_stage_of(entry) == "interview":
        raise ProjectsError(INTERVIEW_REFUSAL)
    room, events, warning = idea_room_read(home, entry)
    if room is None:
        raise ProjectsError(warning)
    if room["working"]:
        raise ProjectsError("the team is still working")
    users = [n for n, e in enumerate(events) if e.get("kind") == "message.user"]
    after = events[users[-1] + 1:] if users else events
    activity = [e for e in after if e.get("kind") == "room.activity"]
    last = activity[-1] if activity else None
    if last is None or (last.get("payload") or {}).get("status") != "bounded":
        raise ProjectsError("the team has not stopped at its discussion limit: nothing to continue")
    discussion = (last.get("payload") or {}).get("discussion_event_id")
    if not isinstance(discussion, str) or not discussion:
        raise ProjectsError("the room's last activity event has no discussion_event_id: nothing to continue")
    room_call(home, "groups.continue", {"room_id": entry["room"], "discussion_event_id": discussion})
    return {"slug": entry["slug"], "continued": True}


def read_answers(path):
    """The validated answers file: ([{id, option, text}], note or None)."""
    try:
        body = json.loads(Path(path).expanduser().read_text(encoding="utf-8"))
    except (OSError, ValueError) as error:
        raise ProjectsError(f"the answers file {path} is not valid: {error}")
    if not isinstance(body, dict) or not isinstance(body.get("answers"), list) or not 1 <= len(body["answers"]) <= 200:
        raise ProjectsError("the answers file is not valid: {\"answers\": [...]} with 1 to 200 answers")
    answers, seen = [], set()
    for item in body["answers"]:
        if not isinstance(item, dict) or not isinstance(item.get("id"), str) or not QUEUE_ID.fullmatch(item["id"]):
            raise ProjectsError("the answers file is not valid: each answer needs an id like Q12")
        if item["id"] in seen:
            raise ProjectsError(f"the answers file is not valid: {item['id']} is answered twice")
        seen.add(item["id"])
        option, text = item.get("option"), item.get("text")
        if option is not None and not (isinstance(option, str) and re.fullmatch(r"[a-z]", option)):
            raise ProjectsError(f"the answers file is not valid: {item['id']} option must be one letter or null")
        if text is not None:
            if not isinstance(text, str) or len(text.strip()) > 2000:
                raise ProjectsError(f"{item['id']} text must be 1 to 2000 characters")
            text = text.strip() or None
        if option is None and text is None:
            raise ProjectsError(f"{item['id']} needs an option or a text: the answer must be 1 to 2000 characters")
        answers.append({"id": item["id"], "option": option, "text": text})
    note = body.get("note")
    if note is not None:
        if not isinstance(note, str) or len(note.strip()) > 4000:
            raise ProjectsError("note must be 1 to 4000 characters")
        note = note.strip() or None
    return answers, note


def cmd_idea_answer(home, args):
    answers, note = read_answers(args.answers_file)
    pm = idea_lead(home)
    with registry_lock(home):
        entry = dict(find_idea(load_registry(home), args.slug))
        idea_gate(home, entry, ("idea", "clarifications", "review", "plan"))
        revise = idea_stage_of(entry) == "plan"         # questions the plan raised (contract 12.13)
        folder = Path(entry["path"])
        data = idea_valid_queue(entry)
        by_id = {q["id"]: q for q in data["questions"]}
        pending, recorded = [], []
        for answer in answers:
            question = by_id.get(answer["id"])
            if question is None:
                raise ProjectsError(f"{answer['id']} is not a question of questions.json")
            if answer["option"] is not None and answer["option"] not in [o["key"] for o in question.get("options") or []]:
                raise ProjectsError(f"{answer['id']} has no option {answer['option']!r}")
            if question["status"] == "open":
                pending.append(answer)
            elif (question["status"] == "answered" and question["answer"].get("option") == answer["option"]
                  and question["answer"].get("text") == answer["text"]):
                recorded.append(answer)         # written by an earlier run of this same command
            else:
                raise ProjectsError(f"{answer['id']} is not open: it is {question['status']}")
        number = idea_round_of(entry) + 1
        subject = f"answers: round {number}"
        if pending:
            at = now()
            for answer in pending:
                by_id[answer["id"]].update(status="answered",
                                           answer={"option": answer["option"], "text": answer["text"], "at": at})
            write_json_atomic(folder / QUEUE_FILE, data)
            sha = idea_commit_file(folder, subject)
            if sha is None:
                sha = idea_head(folder)
        else:
            found = run([git_bin(), "-C", str(folder), "log", "--format=%H%x09%s", "--fixed-strings",
                         f"--grep={subject}", "-n", "50", "--", QUEUE_FILE], check=False).stdout.splitlines()
            sha = next((line.split("\t")[0] for line in found if line.split("\t", 1)[-1] == subject), None)
            if sha is None:
                raise ProjectsError("no question of the answers file is open: nothing to answer")
        message = stage_review_message(number, [(by_id[a["id"]], by_id[a["id"]]["answer"]) for a in answers], sha, note, pm,
                                       revise=revise, challenger=CHALLENGER in (entry.get("members") or []))
        try:
            seq = idea_send(home, entry, idea_event_id(entry["room"], "review", message), message)
        except ProjectsError as error:
            raise ProjectsError(f"{error}; the answers are committed in {folder} (commit {sha}) but the message to the "
                                "room was not posted: run the same command again")
        idea_store(home, entry["slug"], stage="plan" if revise else "review", round=number)
    return {"slug": entry["slug"], "round": number, "answered": len(answers), "commit": sha, "seq": seq}


def cmd_idea_plan(home, args):
    pm = idea_lead(home)
    with registry_lock(home):
        entry = dict(find_idea(load_registry(home), args.slug))
        idea_gate(home, entry, ("idea", "clarifications", "review"))
        folder = Path(entry["path"])
        data = idea_valid_queue(entry)
        opened = queue_open(data)
        blocking = sum(1 for q in opened if q["blocking"])
        if blocking and not args.force:
            raise ProjectsError(f"{blocking} blocking question(s) are still open: --force assumes them as well")
        if opened:
            at = now()
            for question in opened:
                best = next((o["key"] for o in question.get("options") or [] if o.get("recommended")), None)
                question.update(status="assumed", answer={"option": best, "text": None, "at": at})
            write_json_atomic(folder / QUEUE_FILE, data)
            idea_commit_file(folder, "assumptions: plan")
        message = STAGE_PLAN_MESSAGE.format(count=len(opened), pm=pm) \
            + (CHALLENGE if CHALLENGER in (entry.get("members") or []) else "")
        try:
            seq = idea_send(home, entry, idea_event_id(entry["room"], "plan", str(idea_round_of(entry)), message), message)
        except ProjectsError as error:
            raise ProjectsError(f"{error}; the assumptions are committed in {folder} but the message to the room was "
                                "not posted: run the same command again")
        idea_store(home, entry["slug"], stage="plan")
    return {"slug": entry["slug"], "assumed": len(opened), "seq": seq}


def cmd_idea_approve(home, args):
    read = args.commit
    if read is not None:
        if not re.fullmatch(r"[0-9a-fA-F]{40,64}", read):
            raise ProjectsError("--commit is not valid: 40 to 64 hexadecimal characters")
        read = read.lower()
    pm = idea_lead(home)
    with registry_lock(home):
        entry = dict(find_idea(load_registry(home), args.slug))
        idea_gate(home, entry)
        process = idea_process(entry, False)
        if process["action"] != "approve":
            raise ProjectsError(f"the plan is not ready for approval: stage {process['stage']}, nothing to approve "
                                "(it needs docs/specs/spec.md with status review and a valid repositories.json)")
        folder = Path(entry["path"])
        # Read the head first: a commit that arrives during the checks must not become the approved one.
        sha = idea_head(folder)
        plan = None
        if read is not None:
            plan = idea_plan_commit(folder, sha)
            if plan is not None and plan != read:
                raise ProjectsError(f"the plan changed since you read it at {read[:7]}; it is at {plan[:7]} now, "
                                    "read it again")
        refuse_unapprovable(folder, sha)
        if read is not None and plan is None:
            # Without a plan in git, `refuse_unapprovable` names the files. So git failed, and nothing was compared.
            raise ProjectsError(f"the commit of the plan cannot be read in {folder}; run the same command again")
        # The commit that this approval replaces is not in the list yet when an older version stored it.
        listed = [*(entry.get("approvedCommits") or []), entry.get("approvedCommit"), sha]
        commits = [commit for commit in dict.fromkeys(listed) if commit]
        keep_approved_commits(folder, commits)
        message = STAGE_APPROVED_MESSAGE.format(sha=sha, pm=pm)
        seq = idea_send(home, entry, idea_event_id(entry["room"], "approved", message), message)
        idea_store(home, entry["slug"], drop=("amending",), stage="approved", status="approved", approvedCommit=sha,
                   approvedCommits=commits)
    return {"slug": entry["slug"], "commit": sha, "seq": seq}


def refuse_unapprovable(folder, commit):
    """Refuse a plan whose commit to approve does not hold the files that the operator read (contract 12.56).

    `git status` leaves out a file that the index marks as unchanged, so the content is compared, too (12.57).
    A feature file that no entry names is refused, too (12.64).
    """
    plan = read_plan(folder, commit)

    def on_disk(name):
        limit = max(SPEC_MAX_FILE, 2 * len(plan.get(name) or b""))      # with \r\n in place of each \n
        # git accepts names that `spec_parts` refuses.
        return spec_read({"path": str(folder)}, name.split("/"), limit)[0]

    def differs(name):
        try:
            return not same_text(on_disk(name), plan.get(name))
        except ProjectsError:           # not there, or no regular file
            return name in plan

    # Only the feature files are used, so no owner is asked for: the approval calls no `gh`.
    layout = read_layout(on_disk, lambda: "")[0]
    used = ["spec.md", LAYOUT_FILE, *(feature for entry in layout for feature in entry["features"]), *plan]
    # A change outside docs/specs is no part of the plan.
    changed = [path for path in uncommitted_files(folder) if path.startswith("docs/specs/")]
    refuse_uncommitted(list(dict.fromkeys(changed + [f"docs/specs/{name}" for name in used if differs(name)])))
    refuse_unnamed_files(plan)


def cmd_idea_amend(home, args):
    """Open an approved plan again: post the AMEND message, then go back to the stage `plan` (contract 12.33)."""
    pm = idea_lead(home)
    # A hand-off that runs would set the status `handed-off` over the amendment.
    with hand_off_lock(find_idea(load_registry(home), args.slug)), registry_lock(home):
        entry = dict(find_idea(load_registry(home), args.slug))
        status = entry.get("status")
        if status not in ("approved", "handed-off"):
            raise ProjectsError(f"idea {entry.get('slug')!r} is {status!r}; an amendment is for an approved plan")
        idea_idle(home, entry)
        text = idea_text(args.text, args.text_file, "the change", "text", AMEND_TEXT_MAX, "the change is empty")
        if text is None:
            raise ProjectsError("give --text or --text-file")
        number, sha = idea_round_of(entry) + 1, entry.get("approvedCommit")     # None in an incomplete entry
        # The round is stored after the post. So a second run after a failed store gives the same event id.
        seq = send_amendment(home, entry, number, sha, text, pm)
        # `idea restart` needs the text: the message goes away with the old room.
        idea_store(home, entry["slug"], status="planning", stage="plan", round=number,
                   amending={"commit": sha, "handedOff": status == "handed-off" or "handedOffCommit" in entry,
                             "text": text})
    return {"slug": entry["slug"], "round": number, "commit": sha, "seq": seq}


def send_amendment(home, entry, number, sha, text, pm):
    """Post the AMEND message (contract 12.33) to the room of `entry`. Returns the event number.

    The same call for the same room posts no second message.
    """
    message = STAGE_AMEND_MESSAGE.format(round=number, at=f" at commit {sha}" if sha else "", text=text, pm=pm) \
        + (CHALLENGE if CHALLENGER in (entry.get("members") or []) else "")
    return idea_send(home, entry, idea_event_id(entry["room"], "amend", str(number), message), message)


# ---- the layout of a plan and the dry run of its hand-off (contract 12.31) ------------------

LAYOUT_FILE = "repositories.json"      # in docs/specs of the planning folder
APPROVED_REFS = "refs/issue-flow/approved/"     # in the planning folder: one ref for each approved commit
FULL_COMMIT = re.compile(r"[0-9a-f]{40,64}")
LAYOUT_VISIBILITIES = {"private": "private", "internal": "internal", "public": "public", "mirrored": "private"}
LAYOUT_BRANCH_MODELS = ("trunk", "dev-and-live")
REPO_NOT_FOUND = "Could not resolve to a Repository"   # the text of `gh repo view` for a repository that is not there


def repository_name_ok(name):
    return bool(GITHUB_REPO.fullmatch(name)) and name not in (".", "..") and not name.endswith(".git")


def layout_repository(raw, label, default_owner, problems):
    """`owner/name` of one layout entry, or None after it added the reason to `problems`."""
    repository, owner, name = raw.get("repository"), raw.get("owner"), raw.get("name")
    if owner is not None and not (isinstance(owner, str) and GITHUB_LOGIN.fullmatch(owner)):
        problems.append(f'{label}: owner "{owner}" is not a GitHub user or organisation name')
        return None
    if repository is not None:
        head, _, tail = repository.partition("/") if isinstance(repository, str) else ("", "", "")
        if not (GITHUB_LOGIN.fullmatch(head) and repository_name_ok(tail)):
            problems.append(f'{label}: repository "{repository}" is not owner/name')
            return None
        # GitHub compares both names without case.
        if owner is not None and name is not None and repository.lower() != f"{owner}/{name}".lower():
            problems.append(f'{label}: repository is "{repository}", but owner and name give "{owner}/{name}"')
            return None
        return repository
    if not isinstance(name, str):
        return None                     # the missing name is a problem already
    if not repository_name_ok(name):
        problems.append(f'{label}: "{name}" is not a valid repository name')
        return None
    return f"{owner or default_owner()}/{name}"


def layout_features(read, raw, label, problems):
    """The feature files of one layout entry as paths below docs/specs. `read` is the one of `read_layout`."""
    features = [] if raw.get("features") is None else raw["features"]
    if not isinstance(features, list):
        problems.append(f"{label}: features is not a list")
        return []
    out = []
    for feature in features:
        try:
            path = "/".join(spec_parts(feature))
            path.encode("utf-8")        # a lone surrogate of the JSON names no file
        except (ProjectsError, UnicodeError):
            problems.append(f'{label}: features holds "{feature}", which is not a path below docs/specs')
            continue
        try:
            read(path)
        except ProjectsError:
            problems.append(f"{label}: docs/specs/{path} is not there")
            continue
        if path not in out:
            out.append(path)
    return out


def layout_needs(raw, label, names, problems):
    """The names of the entries that one layout entry needs."""
    needs = [] if raw.get("needs") is None else raw["needs"]
    if not isinstance(needs, list):
        problems.append(f"{label}: needs is not a list")
        return []
    out = []
    for item in needs:
        source = item.get("from") if isinstance(item, dict) else None
        if not isinstance(source, str) or not source:
            problems.append(f'{label}: needs has an item without "from"')
        elif source == raw.get("name"):
            problems.append(f'{label}: needs "{source}", which is this entry')
        elif source not in names:
            problems.append(f'{label}: needs "{source}", which is no entry')
        elif source not in out:
            out.append(source)
    return out


def layout_choice(raw, key, label, allowed, default, what, problems):
    value = default if raw.get(key) is None else raw[key]
    if isinstance(value, str) and value in allowed:
        return value
    problems.append(f'{label}: {key} "{value}" is not {what}')
    return default


def read_layout(read, default_owner):
    """Return (entries, problems) of docs/specs/repositories.json of a plan.

    `read(name)` gives the bytes of one file below docs/specs, or raises ProjectsError: SpecMissing when it is
    not there. So the caller decides between the files on disk and those of a commit.
    `default_owner()` gives the owner of an entry that names none; it is called at most once, and only
    then. An entry is {name, slug, repository, visibility, branchModel, features, needs, raw}; `raw` is the
    object of the file. With a problem the entries are not complete and no caller may use them. Nothing is
    written.
    """
    where = f"docs/specs/{LAYOUT_FILE}"
    try:
        data = json.loads(read(LAYOUT_FILE).decode("utf-8"))
    except SpecMissing:
        return [], [f"{where} is not there"]
    except ProjectsError as error:
        return [], [str(error)]
    except ValueError as error:
        return [], [f"{where} is not valid JSON: {error}"]
    except RecursionError:
        return [], [f"{where} is not valid JSON: it is nested too deeply"]
    # `idea approve` accepts a bare list too.
    listed = data.get("repositories") if isinstance(data, dict) else data
    if not isinstance(listed, list) or not listed:
        return [], [f"{where} names no repository"]
    names = {raw["name"] for raw in listed if isinstance(raw, dict) and isinstance(raw.get("name"), str)}
    owners = []

    def owner():
        if not owners:
            owners.append(default_owner())
        return owners[0]

    entries, problems, slugs, repositories = [], [], {}, {}
    for number, raw in enumerate(listed, 1):
        if not isinstance(raw, dict):
            problems.append(f"entry {number}: is not an object")
            continue
        name = raw.get("name")
        label, slug = f"entry {number}", None
        if not isinstance(name, str) or not name.strip():
            problems.append(f"{label}: has no name")
            name = None
        else:
            label, slug = name, spec_slugify(name)
            if not NAME.fullmatch(slug):
                problems.append(f"{label}: the name gives no valid project slug")
            elif slug in slugs:
                problems.append(f'{label}: the project slug "{slug}" is the slug of "{slugs[slug]}" too')
            else:
                slugs[slug] = name
        repository = layout_repository(dict(raw, name=name), label, owner, problems)
        if repository:
            first = repositories.setdefault(repository.lower(), label)
            if first != label:
                problems.append(f'{label}: the repository {repository} is the repository of "{first}" too')
        features = layout_features(read, raw, label, problems)
        needs = layout_needs(raw, label, names, problems)
        visibility = layout_choice(raw, "visibility", label, LAYOUT_VISIBILITIES, "private",
                                   "private, internal, public or mirrored", problems)
        branch_model = layout_choice(raw, "branch_model", label, LAYOUT_BRANCH_MODELS, "trunk",
                                     "trunk or dev-and-live", problems)
        retired = raw.get("retired", False)        # a repository that the plan no longer has (contract 12.33)
        if not isinstance(retired, bool):
            problems.append(f"{label}: retired is not true or false")
        entries.append({"name": name, "slug": slug, "repository": repository,
                        "visibility": LAYOUT_VISIBILITIES[visibility], "branchModel": branch_model,
                        "features": features, "needs": needs, "retired": retired is True, "raw": raw})
    return entries, problems


def load_layout(plan, default_owner):
    """The entries of the layout of `read_plan`, or ProjectsError that names every problem of the file."""
    def read(name):
        if plan.get(name) is None:
            raise SpecMissing(name)
        return plan[name]

    entries, problems = read_layout(read, default_owner)
    if problems:
        # The problems quote the file, which an agent writes: no credential and no control character.
        listed = ODD_CHARS.sub(" ", scrub("; ".join(problems)))
        raise ProjectsError(f"the repository layout has {len(problems)} "
                            f"problem{'' if len(problems) == 1 else 's'}: {listed}")
    return entries


def joined(words):
    return " and ".join([", ".join(words[:-1]), words[-1]]) if len(words) > 1 else "".join(words)


def entry_client(data, idea_client, owner, label):
    """Return (client, new) for the GitHub owner of one layout entry. `data` is not changed.

    `idea_client` is the slug of the idea's client; `label` names the entry in the error.
    Raises ProjectsError when several clients name the owner and none is the idea's.
    """
    wanted = owner.lower()
    named = [c for c in data["clients"] if str(c.get("githubOwner") or "").lower() == wanted]
    for client in named:
        if client.get("slug") == idea_client:
            return client, False
    if len(named) > 1:
        many = "both" if len(named) == 2 else "all"
        raise ProjectsError(f"{label}: the clients {joined([c['slug'] for c in named])} {many} name the GitHub "
                            f"owner {owner}; set one of them")
    if named:
        return named[0], False
    for client in data["clients"]:
        if client.get("slug") == wanted:
            return client, False
    return dict(new_client(wanted), githubOwner=owner), True


SEED_MESSAGE = "spec: seed from {slug} at {commit}"
SEED_NEXT = "Read docs/specs/program/, then finish the spec of this repository."
SEED_NEXT_ALONE = ("Finish the spec of this repository. The main plan is not here: ask the operator for what is "
                   "missing.")


def is_seed(message, slug):
    """True for the message of the seed commit that a hand-off of the idea `slug` makes."""
    return re.fullmatch(re.escape(SEED_MESSAGE.format(slug=slug, commit="")) + "[0-9a-f]{7}",
                        message.split("\n")[0]) is not None


def read_github(repository, *args):
    """The JSON of one `gh` call that reads `repository`. Raises ProjectsError with the reason of `gh`."""
    try:
        return json.loads(run_gh(list(args)))
    except RemoteError as error:
        raise ProjectsError(f"cannot read the repository {repository}: {error}")
    except ValueError:
        raise ProjectsError(f"cannot read the repository {repository}: gh gave no JSON")


def view_repository(repository):
    """Return (is empty, visibility) of a repository on GitHub.

    An unknown visibility is an error, because it decides who can read the plan (contract 12.54).
    """
    view = read_github(repository, "repo", "view", repository, "--json", "isEmpty,visibility")
    visibility = str(view.get("visibility") if isinstance(view, dict) else None).lower()
    if visibility not in VISIBILITIES:
        raise ProjectsError(f"cannot read the repository {repository}: gh gave no known visibility")
    return bool(view.get("isEmpty")), visibility


class Openness(NamedTuple):
    """Who can read a repository: `value` is one of VISIBILITIES. `by_layout`: the layout says more than GitHub."""
    value: str
    by_layout: bool

    @property
    def reason(self):
        return f"{'the layout says that ' * self.by_layout}the repository is {self.value}"


def openness(entry, visibility):
    """The more open one of the visibility on GitHub and the one of the layout entry (contract 12.57).

    A repository that the layout calls public becomes public one day, and its history with it. `entry` is None
    for a project without an entry. A visibility that is not known gives None.
    """
    if visibility is None:
        return None
    by_layout = entry is not None and VISIBILITIES.index(entry["visibility"]) > VISIBILITIES.index(visibility)
    return Openness(entry["visibility"] if by_layout else visibility, by_layout)


def had_private(data, layout, default_owner):
    """True when an earlier layout, given as bytes, has a private entry that left the plan (contract 12.59).

    An entry of `layout` with the same name and repository is the present decision of the operator. A layout that
    cannot be read counts as private.
    """
    def is_there(raw):
        same = [entry for entry in layout if entry["name"] == raw.get("name")]
        try:            # `default_owner` can ask `gh`
            repository = layout_repository(raw, "", default_owner, []) if same else None
        except ProjectsError:
            return False
        return repository is not None and any(entry["repository"].lower() == repository.lower() for entry in same)

    listed = layout_list(data)
    return not listed or any(
        not isinstance(raw, dict) or raw.get("visibility") not in ("internal", "public") and not is_there(raw)
        for raw in listed)


def earlier_layouts(idea):
    """The bytes of the layout at each earlier commit that the idea names. None for one that is not there.

    These are the commits that were approved or handed off, and those that `idea add` found (contract 12.61).
    """
    commits = [*(idea.get("approvedCommits") or []), idea.get("approvedCommit"), idea.get("handedOffCommit"),
               *(idea.get("copies") or {}).values(), *(idea.get("earlierLayouts") or [])]
    for commit in dict.fromkeys(commit for commit in commits if commit):
        # Another value, for example a branch, could name a commit that nobody approved.
        known = isinstance(commit, str) and FULL_COMMIT.fullmatch(commit)
        yield git_blob(idea["path"], f"{commit}:docs/specs/{LAYOUT_FILE}") if known else None


def has_private(data, idea, layout, default_owner):
    """True when the plan can tell of a private repository (contract 12.57, 12.59 and 12.61).

    Retired entries count, too: the plan still names their repositories. The visibility of a repository that has
    no entry any more is not known to the plan, so it counts as private. A private entry of an earlier plan counts
    without a project, too: other files of the plan can still tell of it.
    """
    projects = idea_projects(data, idea)
    known = {project.get("slug") for project in projects} | {entry["slug"] for entry in layout}
    names = {entry["name"] for entry in layout}
    return (any(entry["visibility"] == "private" for entry in layout)
            or any(not any(names_repository(project, entry["repository"]) for entry in layout) for project in projects)
            or any(name not in names for name in idea.get("copies") or {})
            or any(slug not in known for slug in idea.get("projects") or [])     # its project was removed
            or any(had_private(earlier, layout, default_owner) for earlier in earlier_layouts(idea)))


def gets_copy(who, private):
    """True when a repository of this openness gets the whole plan (contract 12.54). `private`: `has_private`.

    Each unknown value gives False.
    """
    return who is not None and (who.value == "private" or who.value == "internal" and not private)


def less_open(entry, who):
    """True when the layout gives the entry fewer readers than a repository of the openness `who` has."""
    return VISIBILITIES.index(entry["visibility"]) < VISIBILITIES.index(who.value)


def more_open(entry, visibility):
    """Why a repository of this visibility must not get the seed of the entry, or None.

    Its own files of the plan must not go where more people can read them than the layout says.
    """
    if VISIBILITIES.index(visibility) > VISIBILITIES.index(entry["visibility"]):
        return f"{entry['repository']} is {visibility}, but the layout says {entry['visibility']}"
    return None


def repository_state(repository, idea_slug):
    """Return (state, visibility) of a GitHub repository. The state is `create`, `empty` or `commits`. It only reads.

    `empty` is a repository without a commit, or with the one README commit that GitHub makes. It is also a
    repository with the seed of this idea among its newest 100 commits: a hand-off stopped before it made the
    project, and other commits can have come after the seed (contract 12.51).
    Raises ProjectsError when `gh` fails for another reason than a repository that is not there.
    """
    try:
        is_empty, visibility = view_repository(repository)
    except ProjectsError as error:
        if REPO_NOT_FOUND in str(error):
            return "create", None
        raise
    if is_empty:
        return "empty", visibility
    # `gh repo view` counts no commits, so the REST API reads them. Another branch can hold more work.
    commits = read_github(repository, "api", f"repos/{repository}/commits?per_page=100")
    if any(is_seed(commit.get("commit", {}).get("message", ""), idea_slug) for commit in commits):
        return "empty", visibility
    if len(commits) != 1 or len(read_github(repository, "api", f"repos/{repository}/branches?per_page=2")) != 1:
        return "commits", visibility
    files = [str(item.get("name")).lower() for item in read_github(repository, "api", f"repos/{repository}/contents")]
    # A README that a person pushed is work of that person. `web-flow` also commits each edit on the
    # GitHub web page, so the message is compared too.
    by_github = ((commits[0].get("committer") or {}).get("login") == "web-flow"
                 and commits[0].get("commit", {}).get("message", "").split("\n")[0] == "Initial commit")
    return "empty" if files == ["readme.md"] and by_github else "commits", visibility


def names_repository(project, repository):
    forge = project.get("forge") or {}
    return forge.get("type") == "github" and f"{forge.get('owner')}/{forge.get('repo')}".lower() == repository.lower()


def idea_projects(data, idea):
    """The registry entries of the projects that belong to the idea."""
    return [p for p in data["projects"]
            if p.get("slug") in (idea.get("projects") or []) or p.get("idea") == idea["slug"]]


def entry_project(data, idea, entry):
    """The project of the idea that names the repository of one layout entry, or None."""
    return next((p for p in idea_projects(data, idea) if names_repository(p, entry["repository"])), None)


def waits_for(project):
    """The machine that a project of this machine still has to go to, or None (contract 12.50)."""
    return project.get("sendTo") if owner_of(project) == "local" else None


def taken_by_another(data, entry, path):
    """Why the new project of one layout entry cannot have its slug, its path or its repository, or None."""
    for project in data["projects"]:
        if project.get("slug") == entry["slug"]:
            return f"the slug {entry['slug']!r} belongs to another project"
        if project.get("path") == path:
            return f"the path {path} belongs to the project {project.get('slug')!r}"
        if names_repository(project, entry["repository"]):
            return f"{entry['repository']} is the repository of the project {project.get('slug')!r}"
    return None


def entry_state(data, idea, entry, path):
    """Return (state, reason, path, visibility) of one layout entry that would get its clone at `path`.

    The visibility is the one on GitHub, or the one of the layout for a repository that is not there. It is
    None when nobody asked GitHub or GitHub gave no answer.
    """
    repository = entry["repository"]
    project = entry_project(data, idea, entry)
    if entry["retired"]:                    # no repository for it, and its project stays as it is
        return "retired", None, project and project.get("path"), None
    if project:
        try:
            visibility = view_repository(repository)[1]
        except ProjectsError as error:
            return "refused", str(error), project.get("path"), None
        reason = other_address(Path(project.get("path") or ""), repository)
        return ("refused" if reason else "project"), reason, project.get("path"), visibility
    state, visibility = repository_state(repository, idea["slug"])
    if state == "commits":
        return "refused", f"{repository} exists and has commits; it is not a project of this idea", path, visibility
    visibility = visibility or entry["visibility"]
    reason = (more_open(entry, visibility) or taken_by_another(data, entry, path)
              or other_address(Path(path), repository))
    return ("refused" if reason else state), reason, path, visibility


def hand_off_refusals(idea):
    """Refuse an idea whose plan cannot be handed off. Returns (planning folder, its newest commit, the plan there).

    Everything of the plan comes from this commit. The files on disk can be others: git does not list each
    change, and an agent can write between two reads (contract 12.57).
    """
    slug, folder = idea["slug"], Path(idea.get("path") or "")
    if idea.get("status") not in ("approved", "handed-off"):
        raise ProjectsError(f"idea {slug!r} is {idea.get('status')!r}; approve the plan first")
    if not is_git_repo(folder):
        raise ProjectsError(f"there is no planning folder at {folder}")
    commit = idea_head(folder)
    plan = read_plan(folder, commit)
    status = spec_status(plan.get("spec.md") or b"")
    if status != "approved":
        raise ProjectsError(f"the spec of idea {slug!r} has the status {status or 'none'!r}; "
                            "the lead has not confirmed the approval yet")
    refuse_uncommitted(uncommitted_files(folder))
    return folder, commit, plan


def comment_warnings(idea):
    """The warning about the open review comments of the plan, as a list (contract 12.52)."""
    try:
        text = spec_review_text(idea)[1]
    except ProjectsError as error:
        return [f"the open review comments of the plan cannot be counted: {error}"]
    count = sum(comment["status"] != "resolved" for comment in parse_review(text or ""))
    if not count:
        return []
    comments, them = ("comment", "it") if count == 1 else ("comments", "them")
    return [f"the plan has {count} open review {comments}; a hand-off does not use {them}; "
            f"send {them} to the team with \"Change the spec\""]


def uncommitted_files(folder):
    """The paths of the planning folder that differ from its newest commit, without the review comments."""
    # The planning agent writes the folder, so its config must not start a program here.
    # --no-optional-locks: a plain `git status` can write the index.
    listed = run([git_bin(), "--no-optional-locks", "-c", "core.fsmonitor=false", "-C", str(folder), "status",
                  "--porcelain", "-z", "--no-renames", "--untracked-files=all"]).stdout
    # The page writes the comments there. The hand-off reads the plan from the commit, so they change nothing.
    return [item[3:] for item in listed.split("\0") if item and item[3:] != f"docs/specs/{SPEC_REVIEW}"]


def refuse_uncommitted(changed):
    if changed:
        raise ProjectsError(f"the planning folder has uncommitted changes: {', '.join(changed)}")


def without_approval_keys(data):
    """The bytes of `spec.md` without the front matter lines that change at the approval (contract 12.54)."""
    text = data.decode("utf-8", "surrogateescape")
    head = text[:len(text) - len(spec_front_matter(text)[1])]
    return re.sub(r"(?m)^(?:status|approved|html_generated):.*\n", "", head) + text[len(head):]


def refuse_unapproved(idea, folder, plan):
    """Refuse a plan (as `read_plan` gives it) that differs from the approved one."""
    approved = idea.get("approvedCommit")
    known = isinstance(approved, str) and FULL_COMMIT.fullmatch(approved) and run(
        [git_bin(), "-C", str(folder), "cat-file", "-e", f"{approved}^{{commit}}"], check=False).returncode == 0
    if not known:
        raise ProjectsError(f"the approved commit of idea {idea['slug']!r} is not in the planning folder; "
                            "change the plan with idea amend and approve it again")
    before = read_plan(folder, approved)

    def differs(name):
        old, new = before.get(name), plan.get(name)
        if name == "spec.md" and old is not None and new is not None:
            return without_approval_keys(old) != without_approval_keys(new)
        return old != new

    changed = [ODD_CHARS.sub(" ", name) for name in sorted(before.keys() | plan.keys()) if differs(name)]
    if changed:
        raise ProjectsError(f"the plan changed after its approval at {approved[:7]}: {', '.join(changed)}; "
                            "approve the change with idea amend, or take it back")


NO_COPY = "{name}: {why}, so it gets no copy of the main plan"
NO_COPY_FILES = "; everyone who can read the repository can read these files of the plan: {files}"


def copy_warnings(entry, who, private):
    """The warning about a new repository that does not get the whole plan, as a list (contract 12.54)."""
    if gets_copy(who, private):
        return []
    files = NO_COPY_FILES.format(files=", ".join(entry["features"])) if entry["features"] else ""
    return [NO_COPY.format(name=entry["name"], why=who.reason) + files]


def look_at_plan(home, args):
    """Check the plan and find what a hand-off would do. It writes nothing.

    Returns (output of the dry run, {idea, settings, plan, layout, chosen, readers, private}). `chosen` are the
    entries that --only names, in the order of the output's `repositories`. `readers` has the openness of each.
    `private` is the answer of `has_private`.
    """
    settings = load_settings(home)[1]
    data = load_registry(home)
    idea = find_idea(data, args.slug)
    folder, commit, plan = hand_off_refusals(idea)
    own = next((c for c in data["clients"] if c.get("slug") == idea["client"]), None) or new_client(idea["client"])
    default_owner = cache(lambda: default_repo_owner(own, settings))        # it can ask `gh`
    layout = load_layout(plan, default_owner)
    if idea_head(folder) != commit:         # the lead can commit while this command reads the plan
        raise ProjectsError("the plan changed while it was read; run the same command again")
    refuse_unapproved(idea, folder, plan)
    refuse_unnamed_files(plan, ", and approve the change with idea amend")      # an older version approved such a plan
    private = has_private(data, idea, layout, default_owner)
    chosen = layout
    if args.only is not None:
        wanted = [name.strip() for name in args.only.split(",")]
        for name in wanted:
            if name not in [entry["name"] for entry in layout]:
                raise ProjectsError(f"no repository named {name} in the layout")
        chosen = [entry for entry in layout if entry["name"] in wanted]
    used = [feature for entry in layout if not entry["retired"] for feature in entry["features"]]
    # Every client before the first `gh` call: an unclear client stops the command early. A retired entry needs none.
    found = [(None, False) if entry["retired"] else
             entry_client(data, idea["client"], entry["repository"].split("/")[0], entry["name"]) for entry in chosen]
    clients, repositories, readers, warnings = {}, [], [], comment_warnings(idea)
    for entry, (client, new) in zip(chosen, found):
        if client:
            clients.setdefault(client["slug"], {"slug": client["slug"], "githubOwner": client.get("githubOwner"),
                                                "new": new})
        state, reason, path, visibility = entry_state(
            data, idea, entry, client and str(default_dest(client, entry["slug"], settings)))
        project = entry_project(data, idea, entry)
        who = openness(entry, visibility)
        readers.append(who)
        if state in ("create", "empty"):
            warnings += copy_warnings(entry, who, private)
        repositories.append({
            "name": entry["name"], "slug": entry["slug"], "repository": entry["repository"],
            "client": client["slug"] if client else project and project.get("client"), "path": path,
            "visibility": entry["visibility"],
            "branchModel": entry["branchModel"], "features": entry["features"],
            "sharedFeatures": [f for f in entry["features"] if used.count(f) > 1], "needs": entry["needs"],
            "neededBy": [other["name"] for other in layout
                         if not other["retired"] and entry["name"] in other["needs"]],
            "state": state, "reason": reason,
            "copy": None if entry["retired"] else gets_copy(who, private),
            "sendTo": waits_for(project) if project and not entry["retired"] else None})
    out = {"slug": idea["slug"], "commit": commit, "dryRun": True,
           "clients": list(clients.values()), "repositories": repositories, "warnings": warnings}
    return out, {"idea": idea, "settings": settings, "plan": plan, "layout": layout, "chosen": chosen,
                 "readers": readers, "private": private}


# ---- the writes of a hand-off (contract 12.32) -----------------------------------------------
# Each step sees by itself that it is done, so a run after a failure goes on at the step that failed. The registry
# lock is held for the client and for the registration of one entry, never for the whole run.

COPY_FOLDER = "docs/specs/program"      # the read-only copy of the main plan; hooks/planning-guard.py names it too
COPY_MESSAGE = "spec: main plan of {slug} at {commit} [skip ci]"
COPY_README = ('This is a read-only copy of the plan "{name}" at commit {commit}. Do not change it here. '
               'The plan is changed with "idea amend" on the machine that holds the idea.\n')
REMOVE_MESSAGE = "spec: remove the main plan of {slug}, {who} {visibility} [skip ci]"
COPY_REMOVED = "the copy of the main plan was removed, because {why}; its older commits still hold it"
SPEC_STAYS = ", and docs/specs/spec.md can still tell of the main plan, so read it"      # the end of COPY_REMOVED
COPY_ON_DEFAULT = "the branch {branch} still holds the copy of the main plan, and {why}; {action}"
NAMES_LEFT = ("docs/specs/ names a repository that fewer people can read: {names}; take the name out, the older "
              "commits still hold it")
SHARED_LINE = "Shared with: {names}. This repository builds only its own part."
SHARED_WITH_OTHERS = "Shared with other repositories of the plan. This repository builds only its own part."
OTHERS_LEFT_OUT = "- Others are not named here."
OLD_FILES_STAY = ("the repository has commits after its first plan, so docs/specs/spec.md and features/ stay as they "
                  "are; compare them with {where}")
RETIRED_STAYS = ("its repository is retired, so the project stays here; to move it: projects.py transfer --slug {slug} "
                 "--to {machine}")
NO_HOOKS = ("-c", "core.hooksPath=/dev/null")       # a hook of the repository must not run or stop a hand-off
# `git replace` gives other bytes for the same commit id, so the comparison with the approved commit would not see them.
NO_REPLACE = ("--no-replace-objects",)


@contextmanager
def hand_off_lock(idea):
    """Refuse a second hand-off of the idea while one runs: an advisory lock on the planning folder."""
    try:
        fd = os.open(idea.get("path") or "", os.O_RDONLY | os.O_DIRECTORY)
    except OSError:
        yield                       # hand_off_refusals names the missing folder
        return
    try:
        try:
            fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            raise ProjectsError(f"a hand-off of idea {idea['slug']!r} runs already")
        yield
    finally:
        os.close(fd)


def git_blob(path, name):
    """The bytes of one blob, or None when git does not find it."""
    result = subprocess.run([git_bin(), *NO_REPLACE, "-C", str(path), "cat-file", "blob", name], capture_output=True,
                            stdin=subprocess.DEVNULL)
    return result.stdout if result.returncode == 0 else None


def same_text(one, other):
    """True when two files are equal, or differ only in line ends: git can change these at a commit."""
    return one == other or None not in (one, other) and one.replace(b"\r\n", b"\n") == other.replace(b"\r\n", b"\n")


def layout_list(data):
    """The list of entries in the bytes of a layout, as the file has them. Empty when it cannot be read."""
    try:
        layout = json.loads(data or b"")
    except (ValueError, RecursionError):
        return []
    listed = layout.get("repositories") if isinstance(layout, dict) else layout
    return listed if isinstance(listed, list) else []


def layout_files(data):
    """The feature files that the bytes of a layout name, retired entries too. What cannot be read names none.

    `data` can be the layout of an older commit, so no file of the planning folder can check it.
    """
    found = set()
    for raw in layout_list(data):
        features = raw.get("features") if isinstance(raw, dict) else None
        for feature in features if isinstance(features, list) else []:
            try:
                found.add("/".join(spec_parts(feature)))
            except ProjectsError:
                pass
    return found


def spec_blobs(path, commit):
    """{path below docs/specs: blob} of one commit. A link and a submodule have None."""
    blobs = {}
    listed = run([git_bin(), *NO_REPLACE, "-C", str(path), "ls-tree", "-r", "-z", commit, "--", "docs/specs/"],
                 errors="surrogateescape").stdout
    for line in listed.split("\0"):
        info, _, name = line.partition("\t")
        if name:
            blobs[name[len("docs/specs/"):]] = info.split()[2] if info.startswith("100") else None
    return blobs


def read_plan(folder, commit):
    """{path below docs/specs: bytes} of the main plan at `commit`: what the copy and the seeds need.

    The layout of the same commit names the feature files. Links are left out: a link can point outside the plan.
    """
    blobs = {name: blob for name, blob in spec_blobs(folder, commit).items() if blob}
    layout = git_blob(folder, blobs[LAYOUT_FILE]) if LAYOUT_FILE in blobs else None
    used = {"spec.md", LAYOUT_FILE} | layout_files(layout)
    return {name: git_blob(folder, blob) for name, blob in blobs.items()
            if name in used or name.startswith(("features/", "pages/"))}


def refuse_unnamed_files(plan, ending=""):
    """Refuse a plan (as `read_plan` gives it) with a file below features/ that no entry of its layout names.

    The copy of the plan holds each file below features/. Nobody can say who may read such a file, and it can be the
    one of a private entry that was deleted before the first approval (contract 12.64).
    """
    named = layout_files(plan.get(LAYOUT_FILE))
    # A message is one line, and git accepts a file name with a line break.
    files = [ODD_CHARS.sub(" ", f"docs/specs/{name}").replace("\n", " ") for name in sorted(plan)
             if name.startswith("features/") and name not in named]
    if files:
        raise ProjectsError(f"no repository of the plan has these files: {', '.join(files)}; "
                            f"name each one in docs/specs/{LAYOUT_FILE}, or delete it{ending}")


def plan_copy(idea, commit, plan):
    """{path in the repository: bytes} of docs/specs/program/."""
    out = {f"{COPY_FOLDER}/{name}": data for name, data in plan.items()
           if name in ("spec.md", LAYOUT_FILE) or name.startswith(("features/", "pages/"))}
    readme = COPY_README.format(name=idea.get("name") or idea["slug"], commit=commit)
    out[f"{COPY_FOLDER}/README.md"] = readme.encode("utf-8")
    return out


def with_shared_line(data, line):
    """The feature file with `line` about the other repositories, after its front matter."""
    text = data.decode("utf-8", "surrogateescape")
    body = spec_front_matter(text)[1]
    head = text[:len(text) - len(body)]
    return ((head + "\n\n" if head else "").encode("utf-8", "surrogateescape") + line.encode("utf-8", "replace") + b"\n\n"
            + body.lstrip("\r\n").encode("utf-8", "surrogateescape"))


def main_terms(text):
    """The text of the section `## Terms` of the main spec, or an empty string."""
    out, inside, fenced = [], False, False
    for line in spec_front_matter(text)[1].splitlines():
        if line.startswith("```"):
            fenced = not fenced
        elif not fenced and re.match(r"#{1,2}\s", line):
            if inside:
                break
            inside = re.fullmatch(r"##\s+Terms\s*", line) is not None
            continue
        if inside:
            out.append(line)
    return "\n".join(out).strip()


def one_line(value):
    return " ".join(value.split()) if isinstance(value, str) else ""


def needs_lines(items, may_name):
    """The list of `(entry, what)` as Markdown, or `None.` It says when `may_name(entry)` leaves entries out."""
    lines = [f"- `{one_line(entry['name'])}` ({entry['repository']}): {one_line(what) or 'the plan does not say what.'}"
             for entry, what in items if may_name(entry)]
    return "\n".join(lines + [OTHERS_LEFT_OUT] * (len(lines) < len(items))) or "None."


def seed_spec(idea, commit, entry, layout, plan, features, copy, may_name):
    """The text of docs/specs/spec.md of a new repository. `features` is [(path below docs/specs, bytes)].

    Without `copy` the text gives nothing of the main plan but the entry itself. `may_name(other)` says which
    other entries it can name (contract 12.54).
    """
    raw, name, today = entry["raw"], one_line(entry["name"]), now()[:10]
    if copy:
        plan_name = idea.get("name") or idea["slug"]
        overview = (f'This repository is one part of the plan "{plan_name}". The main plan is in '
                    "[program/spec.md](program/spec.md).\nThat copy is read-only.")
        terms = main_terms(plan["spec.md"].decode("utf-8", "replace")) or "The main plan has no terms."
        source = f'the plan "{plan_name}"'
    else:
        overview = ("This repository is one part of a larger plan. The main plan is not in this repository, because "
                    "more people can read this repository than the plan.")
        terms = "The terms of the main plan are not copied. Add the terms that this repository needs."
        source = "the main plan"
    by_name = {other["name"]: other for other in layout}
    needs = [(by_name[item["from"]], item.get("what")) for item in raw.get("needs") or []]
    needed = [(other, item.get("what")) for other in layout if not other["retired"]
              for item in other["raw"].get("needs") or [] if item["from"] == entry["name"]]
    listed = ""
    for path, data in features:
        found = spec_front_matter(data.decode("utf-8", "replace"))[0].get("id")
        # Without an id, the id that render-spec.py takes from the file name.
        plain = re.sub(r"[^a-z0-9-]+", "-", posixpath.basename(path).rsplit(".", 1)[0].lower())
        listed += f"\n  - id: {_text_of(found, plain)}\n    file: {path}"
    stack = raw.get("stack").strip() if isinstance(raw.get("stack"), str) else ""
    return f"""---
name: {name if re.fullmatch(r"[A-Za-z][A-Za-z0-9 ._-]*", name) else json.dumps(name, ensure_ascii=False)}
slug: {entry["slug"]}
repo: {entry["repository"]}
status: draft
spec_version: 2
created: {today}
approved: null
html_generated: null
branch_model: {entry["branchModel"]}
visibility: {raw.get("visibility") or "private"}
parent: {{idea: {idea["slug"]}, commit: {commit}}}
features:{listed or " []"}
---

# {name}

## Overview

{one_line(raw.get("purpose")) or "The main plan names no purpose for this repository."}

{overview}

## Terms

{terms}

## Architecture & stack

{stack or "The main plan names no stack for this repository."}

## Needs from other repositories

{needs_lines(needs, may_name)}

## Needed by other repositories

{needs_lines(needed, may_name)}

## Changelog

- {today}: Seeded from {source} at commit {commit[:7]}.
"""


def seed_files(idea, commit, entry, layout, plan, who, private):
    """{path in the repository: bytes} of the seed commit of one entry. An error is a problem of the layout.

    `who` is the openness of the repository. It decides how much of the plan the seed can tell.
    """
    copy = gets_copy(who, private)

    def may_name(other):        # its readers must be able to see the other repository, too
        return copy or not less_open(other, who)

    def problem(text):
        name = entry["name"].encode("ascii", "backslashreplace").decode("ascii")
        return ProjectsError(f"the repository layout has 1 problem: {name}: {text}")

    features = {}
    for feature in entry["features"]:
        path = feature if feature.startswith("features/") else f"features/{feature}"
        if path in features:
            raise problem(f"two feature files get the path docs/specs/{path}")
        others = [other for other in layout
                  if other is not entry and not other["retired"] and feature in other["features"]]
        line = (SHARED_LINE.format(names=", ".join(one_line(other["name"]) for other in others))
                if all(map(may_name, others)) else SHARED_WITH_OTHERS)
        features[path] = with_shared_line(plan[feature], line) if others else plan[feature]
    out = {f"docs/specs/{path}": data for path, data in features.items()}
    try:
        out["docs/specs/spec.md"] = seed_spec(idea, commit, entry, layout, plan, list(features.items()), copy,
                                              may_name).encode("utf-8")
    except UnicodeEncodeError:      # JSON can hold half of a character
        raise problem("a text of the entry is not valid Unicode")
    out["docs/specs/planning.json"] = (json.dumps(seed_planning(copy), indent=2) + "\n").encode("utf-8")
    if copy:
        out.update(plan_copy(idea, commit, plan))
    return out


def seed_planning(copy):
    """The state of the plan of a new repository, in the form of contract 12.37. Nobody has finished its spec."""
    return {"version": 1, "skill": "project-planner", "stage": "survey", "waitingFor": None, "questions": [],
            "specCommit": None, "next": SEED_NEXT if copy else SEED_NEXT_ALONE, "updatedAt": now()}


def refuse_link(tree, name):
    """Refuse a path that goes through a symbolic link, or is one: a write would leave the worktree."""
    path = tree
    for part in name.split("/"):
        path = path / part
        if path.is_symlink():
            raise ProjectsError(f"{path.relative_to(tree)} is a symbolic link in the repository")


def write_new_files(tree, files):
    """Write each file that is not there yet. A file of the repository is never overwritten."""
    for name, data in files.items():
        refuse_link(tree, name)
        target = tree / name
        if not target.exists():
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_bytes(data)


def replace_folder(tree, folder, files):
    """Replace `folder` as a whole by `files`, so that a file that is gone from the plan is gone there too."""
    refuse_link(tree, folder)
    if (tree / folder).exists():
        shutil.rmtree(tree / folder)
    write_new_files(tree, files)


def need_commit(path, branch, commit):
    """Fetch the branch of `origin` when the clone does not have its commit yet."""
    if run([git_bin(), "-C", str(path), "cat-file", "-e", f"{commit}^{{commit}}"], check=False).returncode != 0:
        git_text(path, "fetch", "--quiet", "origin", f"refs/heads/{branch}")


def commit_and_push(path, branch, base, message, change):
    """Make one commit on `base` and push it to `branch` of `origin`. Returns the commit.

    `change(tree)` writes the files into a temporary worktree at `base` (None: a repository without a commit).
    The checkout, the index and the branches of the clone stay as they are. After a refused push nothing is
    left, so the next run makes the commit again.
    """
    for who in ("GIT_AUTHOR_IDENT", "GIT_COMMITTER_IDENT"):
        if run([git_bin(), "-C", str(path), "-c", "user.useConfigOnly=true", "var", who], check=False).returncode != 0:
            raise ProjectsError(f"the clone at {path} has no git identity; set user.name and user.email for git")
    # `git worktree add` needs a commit. This one has no file, no parent and no ref, and it is never pushed.
    start = base or git_text(path, "commit-tree", "-m", "empty", git_text(path, "mktree").strip()).strip()
    folder = Path(tempfile.mkdtemp(prefix="issue-flow-hand-off-"))
    tree = folder / "tree"
    try:
        git_text(path, *NO_HOOKS, "worktree", "add", "--quiet", "--detach", str(tree), start)
        change(tree)
        git_text(tree, "add", "--all", "--force", "--", "docs/specs")
        commit = git_text(tree, "commit-tree", *(("-p", base) if base else ()), "-m", message,
                          git_text(tree, "write-tree").strip()).strip()
        git_push(path, "--quiet", "--no-verify", "--no-follow-tags", "origin", f"{commit}:refs/heads/{branch}")
    finally:
        run([git_bin(), "-C", str(path), "worktree", "remove", "--force", str(tree)], check=False)
        shutil.rmtree(folder, ignore_errors=True)
    return commit


def refuse_own_work(path, branch, head):
    """Refuse a clone that could not go forward to the seed: it has commits or files that `origin` does not have.

    The check comes before the push. After it, each later run would stop at the same merge.
    """
    git = [git_bin(), "-C", str(path)]
    if run([*git, "symbolic-ref", "--short", "--quiet", "HEAD"], check=False).stdout.strip() != branch:
        return
    local = run([*git, "rev-parse", "--verify", "--quiet", "HEAD"], check=False).stdout.strip()
    ahead = local and (not head or run([*git, "merge-base", "--is-ancestor", local, head], check=False).returncode != 0)
    if ahead or git_text(path, "status", "--porcelain", "--untracked-files=all", "--", "docs/specs"):
        raise ProjectsError(f"the clone at {path} has work on {branch} that is not on origin; move it away first")


def has_copy(path, commit):
    """True when the commit of the clone holds docs/specs/program/."""
    return run([git_bin(), "-C", str(path), "cat-file", "-t", f"{commit}:{COPY_FOLDER}"],
               check=False).stdout.strip() == "tree"


def seeds_in(path, head, idea_slug):
    """(the first lines of all commit messages, those of the seeds of this idea) of one branch, newest first."""
    subjects = git_text(path, "log", "--format=%s", head).split("\n") if head else []
    return subjects, [subject for subject in subjects if is_seed(subject, idea_slug)]


def same_seed(path, head, files):
    """True when docs/specs/ of the commit equals `files` in everything but the dates of the run (contract 12.57)."""
    def undated(name, data):
        if name == "docs/specs/planning.json":
            return re.sub(rb'"updatedAt": "[^"]*"', b"", data)
        if name == "docs/specs/spec.md":
            data = re.sub(rb"\ncreated: [0-9-]+\n", b"\n", data, count=1)
            return re.sub(rb"\n- [0-9-]+(: Seeded from [^\n]*\n)\Z", rb"\n\1", data)
        return data

    blobs = {f"docs/specs/{name}": blob for name, blob in spec_blobs(path, head).items()}
    return blobs.keys() == files.keys() and all(
        blob and same_text(undated(name, git_blob(path, blob) or b""), undated(name, files[name]))
        for name, blob in blobs.items())


def seed_repository(path, idea_slug, commit, files):
    """Put the seed commit on the default branch of `origin`, then bring the clone to it.

    A seed that this run would make in another way is replaced only while it is the newest commit (contract 12.51
    and 12.57). Later commits can build on its files, so these files stay then.
    Returns (seeded before, old files stay, copy removed, spec stays): an earlier run pushed a seed; it is of an older
    plan and was kept, on this branch or on `dev`; the new seed took the copy of the main plan away; `dev` still has
    another spec than the new seed.
    """
    default, heads = origin_heads(path)
    if heads and default not in heads:
        raise ProjectsError(f"origin of {path} names no default branch")
    branch = default or git_text(path, "symbolic-ref", "--short", "HEAD").strip()
    head = heads.get(branch)
    if head:
        need_commit(path, branch, head)
    message = SEED_MESSAGE.format(slug=idea_slug, commit=commit[:7])
    subjects, seeds = seeds_in(path, head, idea_slug)
    alone, removed = f"{COPY_FOLDER}/README.md" not in files, False
    newest = bool(seeds) and is_seed(subjects[0], idea_slug)
    # A seed with the copy tells too much for a repository that must not have it any more (contract 12.54).
    stays = bool(seeds) and not newest and (seeds[0] != message or alone and has_copy(path, head))
    old = newest and not (seeds[0] == message and same_seed(path, head, files))
    if not seeds or old:
        refuse_own_work(path, branch, head)
        removed = old and alone and has_copy(path, head)
        head = commit_and_push(path, branch, head, message, lambda tree: (
            replace_folder(tree, "docs/specs", files) if old else write_new_files(tree, files)))
    current = run([git_bin(), "-C", str(path), "symbolic-ref", "--short", "--quiet", "HEAD"], check=False).stdout.strip()
    if current == branch:           # a clone that was there before can have another branch checked out
        git_text(path, *NO_HOOKS, "merge", "--quiet", "--ff-only", head)
    spec_stays = False
    if seeds and alone and branch != "dev" and "dev" in heads:
        # No copy goes to `dev`, so nothing but its own seed shows that its files are of an older plan.
        need_commit(path, "dev", heads["dev"])
        stays = stays or seeds_in(path, heads["dev"], idea_slug)[1][:1] != [message]
        spec_stays = "spec.md" in spec_blobs(path, heads["dev"]) and not same_seed(path, heads["dev"], files)
    return bool(seeds), stays, removed, spec_stays


def copy_on_default(path, default, heads, who):
    """The warning about the copy on the default branch of a repository with `dev`, as a list (contract 12.54).

    The run pushes only to `dev`. A merge of `dev` removes the folder only when their merge base has it.
    """
    if default not in heads or default == "dev" or "dev" not in heads:
        return []
    need_commit(path, default, heads[default])
    if not has_copy(path, heads[default]):
        return []
    base = run([git_bin(), "-C", str(path), "merge-base", heads[default], heads["dev"]], check=False).stdout.strip()
    action = f"merge dev into {default}" if base and has_copy(path, base) else f"remove {COPY_FOLDER}/ there"
    return [COPY_ON_DEFAULT.format(branch=default, why=who.reason, action=action)]


def names_left(path, entry, who, layout):
    """The warning about names of less open repositories in the spec of a repository, as a list (contract 12.57).

    It looks at the target branch on `origin`. The files belong to the people of the repository, so none changes.
    `entry` is the one of this repository, or None.
    """
    others = [other["repository"] for other in layout if other is not entry and less_open(other, who)]
    if not others:
        return []
    default, heads = origin_heads(path)
    branch = "dev" if "dev" in heads else default
    if branch not in heads:
        raise ProjectsError(f"origin of {path} names no default branch")
    need_commit(path, branch, heads[branch])
    text = "\n".join((git_blob(path, blob) or b"").decode("utf-8", "replace")
                     for name, blob in spec_blobs(path, heads[branch]).items()
                     if blob and (name == "spec.md" or name.startswith("features/")))
    found = [name for name in others if names_it(text, name)]
    return [NAMES_LEFT.format(names=", ".join(found))] if found else []


def names_it(text, repository):
    """True when the text has this `owner/name`, without case. `acme/vault` is not in `acme/vault-core`."""
    # A dot can end a sentence, or go on with another name (`acme/vault.js`). `.git` is no part of a name.
    return re.search(rf"(?<![a-z0-9-]){re.escape(repository)}(?!_*[a-z0-9-])(?!\.(?!git(?![a-z0-9_-]))[a-z0-9_-])",
                     text, re.I | re.A) is not None


def refuse_other_clone(project, entry, path):
    """Refuse the clone of a project when it reads another repository than the entry names (contract 12.64).

    Without an entry, the repository is the one of the registry. One that is not on GitHub is refused later.
    """
    known = project.get("forge") or {}
    if known.get("type") == "github":
        refuse_other_repository(path, entry["repository"] if entry else f"{known.get('owner')}/{known.get('repo')}")


def update_copy(project, entry, idea_slug, commit, copy, private):
    """Bring the copy of the main plan in one project to this commit, or remove it (contract 12.54).

    The visibility is read here, directly before the push. It is the one of the repository that `origin` names.
    `entry` is the one of the layout, or None.
    Returns (a commit was pushed, the copy was removed, warnings about the default branch, openness).
    """
    path = Path(project.get("path") or "")
    if not is_git_repo(path):
        raise ProjectsError(f"there is no clone at {path}")
    refuse_other_clone(project, entry, path)
    default, heads = origin_heads(path)
    branch = "dev" if "dev" in heads else default
    if branch not in heads:
        raise ProjectsError(f"origin of {path} names no default branch")
    head = heads[branch]
    need_commit(path, branch, head)
    forge = forge_of(path)
    if forge["type"] != "github":
        raise ProjectsError(f"cannot read the repository {forge['owner']}/{forge['repo']}: it is not on GitHub")
    who = openness(entry, view_repository(f"{forge['owner']}/{forge['repo']}")[1])
    if not gets_copy(who, private):
        # A failure after the push would lose the warning on the removal, so this comes first.
        left = copy_on_default(path, default, heads, who)
        if not has_copy(path, head):
            return False, False, left, who
        said = "the layout says" if who.by_layout else "this repository is"
        commit_and_push(path, branch, head, REMOVE_MESSAGE.format(slug=idea_slug, who=said, visibility=who.value),
                        lambda tree: replace_folder(tree, COPY_FOLDER, {}))
        return True, True, left, who
    readme = f"{COPY_FOLDER}/README.md"
    if git_blob(path, f"{head}:{readme}") == copy[readme]:
        return False, False, [], who
    commit_and_push(path, branch, head, COPY_MESSAGE.format(slug=idea_slug, commit=commit[:7]),
                    lambda tree: replace_folder(tree, COPY_FOLDER, copy))
    return True, False, [], who


def hand_off_client(home, idea, entry):
    """The client of one entry. A new client is written to the registry."""
    with registry_lock(home):
        data = load_registry(home)
        client, new = entry_client(data, idea["client"], entry["repository"].split("/")[0], entry["name"])
        if new:
            data["clients"].append(client)
            write_json_atomic(registry_path(home), data)
    return client


def clone_url(repository):
    return f"https://github.com/{repository}.git"


def check_receiver(settings, machine, entries, channel):
    """Ask the machine that gets the new projects, before the first write (contract 12.35).

    Raises ProjectsError when it gives no answer, is too old or has another project of the same slug.
    With `channel`, returns the reason why it cannot bind a channel, or None. An older version gives no reason.
    """
    # With nothing to make, an empty slug still proves that the machine answers and is new enough.
    asks = [{"slug": entry["slug"], "origin": clone_url(entry["repository"]),
             "board": f"{settings['boardPrefix']}{entry['slug']}"} for entry in entries] or [{"slug": ""}]
    reason = None
    for ask in asks:
        answer = remote_step(machine, "inspect", {"side": "target", "given": False, **ask,
                                                  **({"channel": True} if channel and entries else {})})
        if not answer.get("keepsIdea"):     # it would drop `idea` and `component` without a word
            raise too_old(machine)
        reason = reason or answer.get("noChannel")
    return f"on machine {machine['id']!r}: {reason}" if reason else None


def send_project(home, slug, machine_id):
    """Move one new project with the steps of `transfer --to`. Returns (the warnings, whether the target restarts)."""
    out = cmd_transfer(home, build_parser().parse_args(["transfer", f"--slug={slug}", f"--to={machine_id}"]))
    # The line on what is left is for a move that the operator called (contract 12.191). A hand-off moves a new project.
    return ([text for text in out["warnings"] if text != LEFT_HERE.format(slug)]
            + [f"{side}: {note['reason']}" for side, note in out["gateway"].items() if note],
            bool(out["gateway"]["target"]))


def record_copy(home, idea_slug, name, commit):
    """Store that the project of the entry `name` has the plan of `commit` on `origin`."""
    with registry_lock(home):
        data = load_registry(home)
        copies = find_idea(data, idea_slug).setdefault("copies", {})
        if copies.get(name) != commit:
            copies[name] = commit
            write_json_atomic(registry_path(home), data)


def end_wait(home, slug):
    """Remove `sendTo` of a project that waits for its transfer. Returns the machine, or None when it does not wait."""
    with registry_lock(home):
        data = load_registry(home)
        project = find(data, slug)
        machine = waits_for(project)
        if machine:
            del project["sendTo"]
            write_json_atomic(registry_path(home), data)
    return machine


def make_project(home, settings, idea, entry, state, layout, plan, commit, private, discord, no_channel, send_to, warn):
    """Make the client, the repository, the clone, the seed and the project of one entry.

    `private` is the answer of `has_private`.
    `discord` is `create`, `default` or None: a channel that must be made, one that can fail, or none (contract 12.168).
    `no_channel` is the reason why the machine `send_to` cannot bind one, or None.
    `send_to` is the machine that the project goes to next. The entry holds it until the transfer is complete.
    `warn(text)` keeps a warning that a later failure must not lose.
    Returns (warnings, openness of the repository at the push of the seed, path of the clone, whether the gateway needs a
    restart).
    """
    client = hand_off_client(home, idea, entry)
    slug, repository = entry["slug"], entry["repository"]
    path = check_path_text(default_dest(client, slug, settings))
    if state == "create":
        refuse_used_folder(path)
        create_github_repo(*repository.split("/"), entry["visibility"], None)
    if is_git_repo(path) and origin_url(path):      # `clone_repository` has another text for such a clone
        refuse_other_repository(path, repository)
    clone_repository(clone_url(repository), path)
    refuse_other_repository(path, repository)
    # The dry run can be old, and the clone takes time. So the visibility is read again before the push.
    visibility = view_repository(repository)[1]
    reason = more_open(entry, visibility)
    if reason:
        raise ProjectsError(reason)
    who = openness(entry, visibility)
    files = seed_files(idea, commit, entry, layout, plan, who, private)
    seeded_before, stays, seed_removed, spec_stays = seed_repository(path, idea["slug"], commit, files)
    if seed_removed:        # the next run finds no copy, so it cannot say this any more
        warn(COPY_REMOVED.format(why=who.reason) + (SPEC_STAYS if spec_stays else ""))
    with registry_lock(home):
        data = load_registry(home)
        reason = taken_by_another(data, entry, str(path))
        if reason:
            raise ProjectsError(reason)
        stored = find_idea(data, idea["slug"])
        slugs = stored.get("projects") or []        # a removed project can have left its slug here
        stored["projects"] = slugs if slug in slugs else [*slugs, slug]
        out = finish_add(home, data, settings, slug, find_client(data, client["slug"]), path,
                         f"{settings['boardPrefix']}{slug}", None, None, {}, slug if discord else None,
                         {"idea": idea["slug"], "component": entry["name"], **({"sendTo": send_to} if send_to else {})},
                         discord == "default")
    add_gateway(home, out, out["created"])
    # The next run finds the project, so it cannot say these any more.
    for text in ([NO_CHANNEL_THERE.format(slug=slug, reason=no_channel, machine=send_to)] if no_channel else []) + out.get(
            "warnings", []) + ([out["gateway"]["reason"]] if "gateway" in out else []):
        warn(text)
    # A new copy after an earlier seed means that the branch, which can be `dev`, still has the files of the older plan.
    removed, left, now_open = False, [], who
    if seeded_before:
        changed, removed, left, now_open = update_copy(out["project"], entry, idea["slug"], commit,
                                                       plan_copy(idea, commit, plan), private)
        stays = stays or changed and not removed
    where = f"{COPY_FOLDER}/" if gets_copy(who, private) else "the main plan"
    return (([OLD_FILES_STAY.format(where=where)] if stays else [])
            + ([COPY_REMOVED.format(why=now_open.reason) + SPEC_STAYS] if removed and not seed_removed else [])
            + left), who, path, "gateway" in out


class NoCloneHere(ProjectsError):
    """The project runs on another machine, and its clone here is gone. The hand-off goes on without it (12.205)."""


def need_clone_of_copy(project):
    """The clone here of a project that another machine owns. The copy of the plan is committed from it."""
    path, forge = Path(project.get("path") or ""), project.get("forge") or {}
    if not is_git_repo(path):
        url = clone_url(f"{forge.get('owner')}/{forge.get('repo')}")
        raise NoCloneHere(f"the project runs on {owner_of(project)!r} and has no clone here; make one with: "
                          f"git clone {shlex.quote(url)} {shlex.quote(str(path))}")
    return path


def close_hand_off(home, idea, layout, commit):
    """Write what the whole hand-off reached. Returns the idea as it is stored now."""
    with registry_lock(home):
        data = load_registry(home)
        stored = find_idea(data, idea["slug"])
        before = json.dumps(stored)
        slugs = stored.get("projects") or []
        stored["projects"] = slugs + [p["slug"] for p in idea_projects(data, stored) if p["slug"] not in slugs]
        copies = stored.get("copies") or {}

        def is_done(entry):
            # A run with `--only` can leave another project with the copy of an older plan (contract 12.35).
            project = entry_project(data, stored, entry)
            return project and not waits_for(project) and copies.get(entry["name"]) == commit

        if all(is_done(entry) for entry in layout if not entry["retired"]):
            stored.update(status="handed-off", handedOffCommit=commit)
        if json.dumps(stored) != before:
            write_json_atomic(registry_path(home), data)
    return stored


def cmd_idea_hand_off(home, args):
    if args.discord_create and args.no_discord:
        raise ProjectsError("give --discord-create or --no-discord, not both")
    if args.dry_run:
        return look_at_plan(home, args)[0]
    with hand_off_lock(find_idea(load_registry(home), args.slug)):
        return hand_off(home, args)


def hand_off(home, args):
    machine = None if args.machine == "local" else saved_machine(home, args.machine)
    look, found = look_at_plan(home, args)
    idea, settings, layout, commit = found["idea"], found["settings"], found["layout"], look["commit"]
    refused = [f"{r['name']}: {r['reason']}" for r in look["repositories"] if r["state"] == "refused"]
    if refused:
        raise ProjectsError("; ".join(refused))
    if args.discord_create:
        discord_token()             # before anything is created
        need_pm_profile(home, settings)
    plan = found["plan"]
    copy = plan_copy(idea, commit, plan)
    data = load_registry(home)
    work = [(entry["name"], entry, seen["state"], entry_project(data, idea, entry))
            for entry, seen in zip(found["chosen"], look["repositories"])]
    if args.only is None:           # an amended layout can leave out a repository that has a project
        # The key `idea` decides here. The slug of a removed project can belong to another repository now.
        work += [(project.get("component") or project["slug"], None, "project", project)
                 for project in idea_projects(data, idea) if project.get("idea") == idea["slug"]
                 and not any(names_repository(project, entry["repository"]) for entry in layout)]
    seen, private = {entry["name"]: who for entry, who in zip(found["chosen"], found["readers"])}, found["private"]
    for name, entry, state, _ in work:
        if state not in ("project", "retired"):
            seed_files(idea, commit, entry, layout, plan, seen[name], private)      # each error before the first write
    send_to = machine and machine["id"]
    discord, no_channel = None if args.no_discord else "create" if args.discord_create else "default", None
    if machine:
        no_channel = check_receiver(settings, machine, [entry for _, entry, state, _ in work
                                                        if state not in ("project", "retired")], discord == "default")
    if no_channel:                  # with a channel, the transfer to that machine would fail
        discord = None
    out = {"slug": idea["slug"], "commit": commit, "status": idea["status"], "done": [], "updated": [], "skipped": [],
           "failed": None, "projects": [], "warnings": look["warnings"], "handedOver": [],
           **({"machine": send_to, "moved": []} if machine else {})}

    def send(name, slug):
        warnings, restart = send_project(home, slug, send_to)
        # The target says the line for its own shell. The reader of this output is here (contract 12.169).
        here, there = GUIDE_ANOTHER.format(slug), GUIDE_ANOTHER_THERE.format(slug, send_to)
        out["warnings"] += [f"{name}: {text.replace(here, there)}" for text in warnings]
        out["moved"].append(name)
        return restart

    def start(name, slug, restart, again=False):
        said = start_project(home, {"project": find(load_registry(home), slug), "warnings": out["warnings"]}, restart, again)
        old = len(out["warnings"])
        out["warnings"] += [f"{name}: {text}" for text in said["warnings"][old:]]
        out["handedOver"].append(said["handedOver"])

    for name, entry, state, project in work:
        try:
            if state == "retired":
                # No later run sends the project of a retired entry, so its wait would never end (contract 12.51).
                waited = project and waits_for(project) and end_wait(home, project["slug"])
                if waited:
                    out["warnings"].append(f"{name}: {RETIRED_STAYS.format(slug=project['slug'], machine=waited)}")
                out["skipped"].append(name)
            elif state != "project":
                warnings, who, path, restart = make_project(
                    home, settings, idea, entry, state, layout, plan, commit, private, discord, no_channel, send_to,
                    lambda text, name=name: out["warnings"].append(f"{name}: {text}"))
                if who != seen[name]:       # the text of the dry run is not true any more
                    old = copy_warnings(entry, seen[name], private)
                    out["warnings"] = [text for text in out["warnings"] if text not in old]
                    out["warnings"] += copy_warnings(entry, who, private)
                out["warnings"] += [f"{name}: {text}" for text in warnings]
                out["warnings"] += [f"{name}: {text}" for text in names_left(path, entry, who, layout)]
                record_copy(home, idea["slug"], name, commit)
                if machine:
                    restart = send(name, entry["slug"])
                start(name, entry["slug"], restart)
                out["done"].append(name)
            else:
                if owner_of(project) != "local":    # the commit goes to the forge, so 12.20 does not refuse it
                    path = need_clone_of_copy(project)
                    refuse_other_clone(project, entry, path)        # before the fetch writes into the clone
                    git_text(path, "fetch", "--quiet", "origin")
                changed, removed, left, who = update_copy(project, entry, idea["slug"], commit, copy, private)
                if removed:
                    out["warnings"].append(f"{name}: {COPY_REMOVED.format(why=who.reason)}{SPEC_STAYS}")
                out["warnings"] += [f"{name}: {text}" for text in left]
                out["warnings"] += [f"{name}: {text}" for text in names_left(Path(project["path"]), entry, who, layout)]
                if entry:       # a repository that must not have the copy is up to date, too
                    record_copy(home, idea["slug"], name, commit)
                waits = waits_for(project)
                if waits and waits == send_to:      # an earlier run stopped in the transfer
                    restart = send(name, project["slug"])       # the answer of the target, as in the first run
                if waits == send_to if waits else waits_for_first(project):
                    if not waits:
                        # The earlier run wrote the route, and it can have stopped before it asked. So the own gateway
                        # is asked again. This machine cannot ask for a project that another machine owns already.
                        restart = owner_of(project) != "local" or routes_refused(home) is not None
                    start(name, project["slug"], restart, again=True)
                elif waits:
                    out["warnings"].append(f"{name}: the project was made for machine {waits!r} and is still here; "
                                           f"run the hand-off again with --machine {waits}, or keep it here with: "
                                           f"projects.py set --slug {project['slug']} --owner local")
                out["updated" if changed else "skipped"].append(name)
        except NoCloneHere as error:
            reason = ODD_CHARS.sub(" ", str(error)).replace("\n", " ")
            out.setdefault("leftOut", []).append({"name": name, "reason": reason})
        except (ProjectsError, OSError) as error:
            # A failed transfer ends with the words that the line below adds.
            reason = str(error).removesuffix(f"; {AGAIN}")
            out["failed"] = {"name": name, "reason": one_line(ODD_CHARS.sub(" ", scrub(reason)))}
            break
    stored = find_idea(load_registry(home), idea["slug"]) if out["failed"] else close_hand_off(home, idea, layout, commit)
    out.update(status=stored["status"], projects=stored.get("projects") or [])
    missed = [*out.get("leftOut", []), *([out["failed"]] if out["failed"] else [])]
    if missed:
        count = len(out["done"]) + len(out["updated"]) + len(out["skipped"])
        raise PartialFailure("; ".join(f"{one['name']}: {one['reason']}" for one in missed)
                             + f"; {count} of {len(work)} repositories are done; {AGAIN}", out)
    return out


# ---- a new version of issue-flow (contract 12.67) --------------------------------------------
# Hermes moves the checkout. `update` brings its commit into use with the `install.sh --update` of the checkout.

PLUGIN = "issue-flow"        # the folder below plugins/, and the name in the two files of Hermes
INSTALL_STOP = "install.sh: stopped, nothing was changed: "     # exit 3 of `install.sh --update` (contract 12.65)
INSTALL_RESTART = "Restart the gateway: "                       # in its last line on stdout
INSTALL_AT_WORK = "another run of install.sh is at work"        # its stop for a held lock
WAITS_FOR_INSTALL = ("issue-flow {} is on this machine and waits: " + INSTALL_AT_WORK
                     + ". It comes into use at the next quiet moment.")
INSTALL_LINE_MAX = 1000      # a stop can name each profile
IN_USE = "issue-flow {} is in use."
CARD_RUNS = ("issue-flow {} is here and not in use yet: the card {} on the board {} is running. "
             "It comes into use at the next quiet moment.")
BOARD_UNREAD = ("issue-flow {} is here and not in use yet: the board {} cannot be read. "
                "It comes into use at the next quiet moment.")
CARD_STARTED = "The card {} on the board {} started during the update; look at its result with care."
NEED_RESTART = ("Restart the gateway of this machine, and `hermes serve` or `hermes dashboard` when one runs: "
                "a plugin of issue-flow still runs the old version.")
INSTALL_OPEN = "OPEN: "         # a line on stdout for each point that needs a person (contract 12.71)
# What Hermes writes into its error log when it refuses an update of this plugin, and the reason in it (contract
# 12.196). The two values of the reason come from a plugin.yaml of `main`, so only the characters of a version pass.
REFUSED_UPDATE = f"auto-apply of {PLUGIN} not applied: "
NEEDS_HERMES = re.compile(r"requires hermes ([<>=!]{0,2}[0-9][0-9A-Za-z.,<>=! ]{0,40}), "
                          r"running ([0-9][0-9A-Za-z.+?]{0,30}) ")
WAITS_FOR_HERMES = "The update waits for a newer Hermes: it needs {}, and Hermes was {} at the last try."
RELOAD_PLUGINS = "issue-flow-reload-plugins"    # a command of the plugin issue-flow-projects (contract 12.181)
RELOAD_SECONDS = 90          # it asks the gateway to load the plugins of each home, one after the other
OVERSIGHT = "issue-flow-oversight"
# What a plugin cannot do in a process of its own (contract 12.198). The plugin writes the same sentence into the log.
PROJECTS_PLUGIN = "issue-flow-projects"
HOST_MODE = {
    PROJECTS_PLUGIN: ("issue-flow-projects gives a running gateway no new routes and no new plugin code while "
                      "plugins.isolation is host: run `hermes -p {} config set plugins.isolation in_process` and restart "
                      "the gateway."),
    CHANNELS_PLUGIN: ("issue-flow-channels makes no thread and files no chat while plugins.isolation is host: run "
                      "`hermes -p {} config set plugins.isolation in_process` and restart the gateway."),
}
NOT_LOADED = "The gateway did not load the plugins again: {}."
BOARD_GONE = "the board {} of the project {} is not there"
UNINSTALLED = ("issue-flow was uninstalled on this machine, and nothing is updated. "
               "Remove the plugin: hermes -p default plugins remove issue-flow")
# The line of the top `plugin.yaml` that names the version of issue-flow (contract 12.146).
VERSION_LINE = re.compile(r'^version: "([0-9]+\.[0-9]+\.[0-9]+)"$', re.MULTILINE)
# The name of a commit with its version. An older version of this script put the short commit alone into a text.
NAMED_COMMIT = re.compile(r"v[0-9]+\.[0-9]+\.[0-9]+ \(([0-9a-f]{7})\)")
# The texts for the Discord channels (contracts 12.68 and 12.80). Only the name of the commit is put into them. A
# reason comes from the output of another program and can name another project, so no channel gets it.
TELL_RESTART = ("issue-flow {} is in use on this machine. Please restart the gateway at a quiet moment: "
                "a plugin of issue-flow still runs the old version.")
TELL_NOT_IN_USE = {
    "stopped": ("issue-flow {} is on this machine and not in use. The version before stays in use. "
                "The Projects page has the reason."),
    "failed": ("issue-flow {} is on this machine and not in use. Some files can be new already. "
               "The Projects page has the reason."),
}
# A version that waits (contract 12.165). Only the channel of the project with this board gets the text, because a channel
# must not see the board of another project.
TELL_LONG_WAIT = ("issue-flow {} has waited on this machine for more than 12 hours, because a card runs on the board {} "
                  "each time. The version before stays in use. To bring the new one into use, start no card on this "
                  "machine for ten minutes.")
LONG_WAIT = 12 * 3600       # seconds
WATCH_STEP = 10             # seconds between two small looks: the shortest measured quiet moment had 9
WATCH_MAX = 3500            # seconds: the idle task runs again after one hour
# Where Hermes is on this machine and how it is managed: the names that Hermes itself keeps for a card
# (hermes_cli/kanban_worker_env.py:35-45), without the ones that name a home, a scratch folder or a board.
HOST_VARIABLES = ("HERMES_RUNTIME_DIR", "HERMES_INSTALL_ROOT", "HERMES_PYTHON_SRC_ROOT", "HERMES_DATA_DIR_SUFFIX",
                  "HERMES_HOME_MODE", "HERMES_MANAGED", "HERMES_MANAGED_DIR", "HERMES_CONTAINER", "HERMES_SKIP_CHMOD",
                  "HERMES_GATEWAY_LOCK_DIR", "HERMES_DISABLE_LAZY_INSTALLS", "HERMES_INSTALL_STATE_DIR")


def host_env(home):
    """The environment without the HERMES variables of a profile or a card, and with `home` as HERMES_HOME."""
    env = {key: value for key, value in os.environ.items()
           if key in HOST_VARIABLES or not key.startswith(("HERMES_", "_HERMES_"))}
    return dict(env, HERMES_HOME=str(home))


def look_env(home):
    """The environment of a look at the boards.

    In a card, `HERMES_KANBAN_DB` wins over `--board`, so each look would read the board of that card.
    `HERMES_KANBAN_HOME` stays, because it says where the boards of the machine are."""
    env = host_env(home)
    if "HERMES_KANBAN_HOME" in os.environ:
        env["HERMES_KANBAN_HOME"] = os.environ["HERMES_KANBAN_HOME"]
    return env


def running_cards(home, board):
    """The ids of the running cards of a board, or None when it cannot be read."""
    try:
        _, cards = local_cards(home, board, look_env(home))
    except ProjectsError:
        return None
    ids = [card["id"] for card in cards or () if card["status"] == "running"]
    return None if cards is None or not all(isinstance(card, str) for card in ids) else ids


def live_boards(home):
    """The names of the boards that Hermes has, or None when the list cannot be read.

    An archived board is not in the list. Its database is moved away, so no card can run on it (contract 12.72)."""
    try:
        boards = json.loads(run(hermes_argv(home, "kanban", "boards", "list", "--json"), env=look_env(home)).stdout)
        live = {board["slug"] for board in boards}
    except (ProjectsError, ValueError, KeyError, TypeError):
        return None
    return live or None         # Hermes always lists its board `default`, so an empty list is no answer


def look_at_boards(home, unread=True):
    """(the first running card in the order of the registry or None, the open points for boards that are gone).

    The card is {"board", "card"}. With `unread`, a board that cannot be read counts too, with `card` None."""
    boards = {}         # board: the first project that has it
    for entry in load_registry(home)["projects"]:
        if has_local_board(entry):
            boards.setdefault(entry["board"], entry.get("slug"))
    live = live_boards(home)
    # Hermes takes a board name in any case and lists it in lower case.
    gone = [board for board in boards if live is not None and board.strip().lower() not in live]
    points = [remote_reason(BOARD_GONE.format(board, boards[board]), None, INSTALL_LINE_MAX) for board in gone]
    there = [board for board in boards if board not in gone]
    with concurrent.futures.ThreadPoolExecutor(max_workers=KANBAN_JOBS) as pool:
        for board, cards in zip(there, list(pool.map(lambda b: running_cards(home, b), there))):
            if cards or (cards is None and unread):
                return {"board": board, "card": cards[0] if cards else None}, points
    return None, points


def read_quiet(path, kind=dict):
    """The JSON value of a file, or an empty `kind` when it is missing, cannot be read or has another type."""
    try:
        data = json.loads(path.read_text(encoding="utf-8-sig"))
    except (OSError, ValueError):
        return kind()
    return data if isinstance(data, kind) else kind()


def full_commit(value):
    return value if isinstance(value, str) and FULL_COMMIT.fullmatch(value) else None


def applied_commit(home):
    return full_commit(read_quiet(home / "issue-flow" / "applied.json").get("commit"))


def is_uninstalled(home):
    """Did `install.sh --uninstall` run here, with the tracked plugin still in place (contract 12.71)?"""
    return read_quiet(home / "issue-flow" / "applied.json").get("uninstalled") is True


def tracked_folder(home):
    return home / "plugins" / PLUGIN


def checkout_commit(home):
    """The commit of the tracked checkout, or None. A repository above the folder is never taken for it."""
    try:
        result = run([git_bin(), f"--git-dir={tracked_folder(home) / '.git'}", "rev-parse", "--verify",
                      "HEAD^{commit}"], check=False)
    except ProjectsError:
        return None
    return full_commit(result.stdout.strip()) if result.returncode == 0 else None


def plugin_version(text):
    """The version that the text of a top `plugin.yaml` names, or None (contract 12.146)."""
    found = VERSION_LINE.search(text)
    return found[1] if found else None


def commit_name(home, commit):
    """The name of a commit in a text: `v<version> (<short commit>)`, or the short commit alone (contract 12.146).

    The version is the one of this commit, because the version in use and the one of the checkout can differ."""
    short = commit[:7]
    try:
        result = run([git_bin(), f"--git-dir={tracked_folder(home) / '.git'}", "show", f"{commit}:plugin.yaml"],
                     check=False)
    except ProjectsError:
        return short
    version = plugin_version(result.stdout) if result.returncode == 0 else None
    return f"v{version} ({short})" if version else short


def same_notice(stored, text):
    """Are these two texts for a channel the same, apart from the version? (contract 12.146)"""
    return stored is not None and text is not None and NAMED_COMMIT.sub(r"\1", stored) == NAMED_COMMIT.sub(r"\1", text)


def by_hand_since(home, stored):
    """Did a run of `install.sh --all` by hand end after the result in `update.json`? No, when a time cannot be read.

    An `appliedAt` without a commit is of a run that did not end well (contract 12.65), so it does not count."""
    record = read_quiet(home / "issue-flow" / "applied.json")
    try:
        ended, at = (datetime.datetime.strptime(value, "%Y-%m-%dT%H:%M:%SZ")
                     for value in (record.get("appliedAt"), stored.get("at")))
    except (TypeError, ValueError):
        return False
    return full_commit(record.get("commit")) is not None and ended > at


IN_BETWEEN = ("waiting", "stopped", "failed")


def points_of(value):
    return [point for point in value if isinstance(point, str)] if isinstance(value, list) else []


def last_open(home, stored):
    """The open points of the last `applied` in `update.json`. A result in between has them in `openBefore`.

    After a run by hand there are none: its lines `OPEN: ` were in the terminal of the operator (contract 12.72)."""
    if by_hand_since(home, stored):
        return []
    return points_of(stored.get("openBefore") or (None if stored.get("state") in IN_BETWEEN else stored.get("open")))


def failed_open(home, stored):
    """The open points of the failed runs since the last run that ended well. A result in between has them in `open`
    (contract 12.90)."""
    return points_of(stored.get("open")) if stored.get("state") in IN_BETWEEN and not by_hand_since(home, stored) else []


def each_once(points):
    return list(dict.fromkeys(points))


def with_open(message, points):
    """The message with one more sentence for the open points, when there are some."""
    if not points:
        return message
    count = "1 point needs" if len(points) == 1 else f"{len(points)} points need"
    return f"{message} {count} a person: {'; '.join(points)}."


def seconds_since(at):
    """The seconds since a time in the form of `now()`, or None when it cannot be read."""
    try:
        then = datetime.datetime.strptime(at, "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=datetime.timezone.utc)
    except (TypeError, ValueError):
        return None
    return (datetime.datetime.now(datetime.timezone.utc) - then).total_seconds()


def waiting_since(stored, commit):
    """`waitingSince` of `update.json` when it is whole and of this commit, else None (contract 12.165)."""
    since = stored.get("waitingSince")
    whole = (isinstance(since, dict) and since.get("checkout") == commit and isinstance(since.get("told"), bool)
             and seconds_since(since.get("at")) is not None)
    return since if whole else None


def save_update(home, state, commit, message, restart=False, points=(), loaded=False):
    """Write `update.json`, but not for a `waiting` that says the same as before.

    `loaded` says that the gateway loaded the plugin files from the disk. It then has each earlier change, too.
    """
    path = home / "issue-flow" / "update.json"
    before, at = read_quiet(path), now()
    waits = waiting_since(before, commit)
    if (state == "waiting" and (before.get("state"), before.get("message")) == (state, message)
            and before.get("open", []) == list(points) and waits):
        return
    since = before.get("restartSince")
    data = {"version": 1, "at": at, "state": state, "checkout": commit, "message": message,
            "restartSince": at if restart else since if isinstance(since, str) and not loaded else None,
            "open": list(points)}
    # The version before can come back into use. Its open points are then true again.
    if state in IN_BETWEEN and last_open(home, before):
        data["openBefore"] = last_open(home, before)
    if state == "waiting":
        data["waitingSince"] = waits or {"checkout": commit, "at": at, "told": False}
    data.update({key: before[key] for key in ("told", "toTell") if key in before})
    write_json_atomic(path, data)


def update_result(home, state, commit, message, restart=False, points=(), loaded=False):
    points = each_once(points)
    if state not in IN_BETWEEN:         # the page shows the message of these three beside the points
        message = with_open(message, points)
    save_update(home, state, commit, message, restart, points, loaded)
    return {"state": state, "applied": applied_commit(home), "checkout": commit, "restart": restart,
            "message": message, "open": points}


class UpdateFailure(ProjectsError):
    """The result `failed` of an update, with the commit of the checkout or None."""

    def __init__(self, message, commit):
        super().__init__(message)
        self.commit = commit


def update_failure(home, commit, message, points):
    """Store the failure, and return the error to raise. Only its text for the terminal has the open points."""
    points = each_once(points)
    save_update(home, "failed", commit, message, points=points)
    return UpdateFailure(with_open(message + ".", points) if points else message, commit)


def waiting_result(home, commit, busy, points):
    """The result `waiting`. Its key `busy` is for `update_once`, which takes it out of the output."""
    name = commit_name(home, commit)
    out = update_result(home, "waiting", commit, CARD_RUNS.format(name, busy["card"], busy["board"])
                        if busy["card"] else BOARD_UNREAD.format(name, busy["board"]), points=points)
    return dict(out, busy=busy)


def run_installer(home):
    """(the finished `install.sh --update`, what the second look at the boards found or None)."""
    with tempfile.TemporaryDirectory(prefix="update-", dir=home / "issue-flow", ignore_cleanup_errors=True) as work:
        look, found = Path(work) / "look", Path(work) / "found.json"
        env = look_env(home)
        lines = ["#!/bin/sh"]
        if "HERMES_KANBAN_HOME" in env:         # install.sh does not get this variable
            lines.append("export HERMES_KANBAN_HOME=" + shlex.quote(env["HERMES_KANBAN_HOME"]))
        lines.append("exec " + shlex.join([sys.executable, os.path.abspath(__file__), "--hermes-home", str(home),
                                           "update-look", "--found", str(found)]))
        look.write_text("\n".join(lines) + "\n", encoding="utf-8")
        look.chmod(0o700)
        done = run(["bash", str(tracked_folder(home) / "install.sh"), "--update", "--before-write", str(look)],
                   cwd=home, env=host_env(home), check=False)
        return done, read_quiet(found) or None


def plugin_homes(home):
    """The homes whose plugins an update loads again (contract 12.181).

    They are the default profile, the PM profile, and each other profile that has the oversight plugin.
    """
    try:
        pm = load_settings(home)[1]["pmProfile"]
    except ProjectsError:
        pm = SETTINGS["pmProfile"][0]
    homes = [home, home / "profiles" / pm]
    for folder in sorted((home / "profiles").glob(f"*/plugins/{OVERSIGHT}")):
        profile = folder.parent.parent
        if folder.is_dir() and profile not in homes:
            homes.append(profile)
    return homes


def reload_refused(home):
    """Ask the running gateway to load the plugins again. Returns why it did not, or None (contract 12.181).

    Without a running gateway it is None, too: a gateway loads the files when it starts. It never raises.
    """
    answer, code = plugin_command(home, RELOAD_PLUGINS, *map(str, plugin_homes(home)), seconds=RELOAD_SECONDS)
    if code is None:
        return f"no answer in {RELOAD_SECONDS} seconds"
    answer = answer or {}
    if answer.get("reloaded") is True:
        return None
    reason, failed = answer.get("reason"), answer.get("failed")
    if isinstance(reason, str) and reason:
        return reason
    if isinstance(failed, str) and re.fullmatch(r"[A-Za-z_]{1,80}", failed):
        return f"it answered {failed}"
    return f"hermes ended with code {code}"


def cmd_update_look(home, args):
    """The second look, which `install.sh --update` runs directly before its first rename. Exit 1 stops it."""
    busy, _ = look_at_boards(home)
    if busy:
        write_json_atomic(Path(args.found), busy)
        raise ProjectsError(f"the board {busy['board']} has a running card or cannot be read")
    return {"busy": False}


def told_part(stored, key):
    """`told` or `toTell` of `update.json`. A missing or broken one has no text and no channel."""
    part = stored.get(key)
    if isinstance(part, dict) and isinstance(part.get("message"), str) and isinstance(part.get("channels"), list):
        return {"message": part["message"], "channels": part["channels"]}
    return {"message": None, "channels": []}


def save_told(path, told, to_tell):
    """Write the two keys into `update.json`, and only when one of them changed."""
    before = read_quiet(path)
    data = {key: value for key, value in before.items() if key not in ("told", "toTell")}
    data.update({key: part for key, part in (("told", told), ("toTell", to_tell)) if part["channels"]})
    if data != before:
        write_json_atomic(path, data)


def same_names(home, text):
    """A text of `install.sh` with `*` for the random part of the name of a temporary folder.

    With the random part, the same failure would be a new text at each run."""
    text = re.sub(r"\.issue-flow-install\.[A-Za-z0-9]{6}(?![A-Za-z0-9])", ".issue-flow-install.*", text)
    for flow in {str(home / "issue-flow"), os.path.realpath(home / "issue-flow")}:
        text = re.sub(rf"({re.escape(flow)}/update-)[a-z0-9_]{{8}}(?![a-z0-9_])", r"\1*", text)
    return text


def tell_channels(home, state, commit, applied=None, restart=False):
    """Post the text of this result in the channel of each project of this machine that has not got it yet
    (contract 12.68). Returns `notTold`: [{"slug", "error"}]. A channel that another project has taken gets no post
    and counts as told (contract 12.170).

    `current` and `waiting` have no text of their own. They only send the restart text of the version in use to the
    channels that a run before could not reach, because no `applied` follows for that version."""
    path = home / "issue-flow" / "update.json"
    stored = read_quiet(path)
    told, to_tell = told_part(stored, "told"), told_part(stored, "toTell")
    if state == "applied" and restart:
        told = told_part({}, "told")        # each restart is a new one, also when the text is the one of the last time
    in_use = commit if state == "applied" else applied
    text = TELL_RESTART.format(commit_name(home, in_use)) if in_use else None
    again = state in ("current", "waiting") and same_notice(to_tell["message"], text)
    if not (again or restart or state in TELL_NOT_IN_USE):
        save_told(path, told, {"message": None, "channels": []})
        return []
    try:
        data = load_registry(home)
    except ProjectsError as error:
        return [{"slug": None, "error": str(error)}]
    if state in TELL_NOT_IN_USE:
        text = TELL_NOT_IN_USE[state].format(commit_name(home, commit) if commit else "(unknown commit)")
    done = told["channels"] if same_notice(told["message"], text) else []
    channels = {}       # channel: the projects of this machine that have it
    for entry in data["projects"]:
        channel = entry.get("discordChannel")
        if (owner_of(entry) == "local" and isinstance(channel, str) and CHANNEL.fullmatch(channel)
                and channel not in done and (not again or channel in to_tell["channels"])):
            channels.setdefault(channel, []).append(entry)
    # Each step is stored at once, so a run that is killed between two posts neither loses a channel nor posts twice.
    waiting = list(channels)
    save_told(path, told, {"message": text, "channels": waiting})
    if not channels:
        return []
    try:
        discord_token()
    except ProjectsError as error:
        return [{"slug": None, "error": str(error)}]
    not_told = []
    for channel, entries in channels.items():
        error = look_and_post(home, entries, text)
        if error:
            not_told.append({"slug": entries[0].get("slug"), "error": error})
            continue
        done = [*done, channel]
        waiting.remove(channel)
        save_told(path, {"message": text, "channels": done}, {"message": text, "channels": waiting})
    return not_told


def post_notice(channel, text):
    """Post a text without a mention. Returns None, or the reason when Discord did not take it."""
    try:
        discord_request("POST", f"/channels/{channel}/messages", {"content": text, "allowed_mentions": {"parse": []}})
    except (ProjectsError, http.client.HTTPException, OSError, ValueError) as error:    # also an answer that breaks off
        return str(error)
    return None


def look_and_post(home, entries, text):
    """Post a text of `update --tell` in the channel of `entries`, after a look whose channel it is (contract 12.170).

    `entries` are the projects that the text is for, all with one channel. A channel whose topic names one of them is
    not taken. Returns None after a post and for a taken channel, else the reason. The next run can then try again.
    """
    try:
        if all(channel_is_taken(home, entry) for entry in entries):
            return None
    except DiscordRefused as error:
        return f"the channel was not read: {refused_right(error, 'View Channel')}"
    except ProjectsError as error:      # no token, or a registry that cannot be read
        return str(error)
    return post_notice(entries[0]["discordChannel"], text)


def tell_long_wait(home, commit, busy):
    """Post once for a commit that it waited too long, only in the channel of the project whose card runs (contract
    12.165). Returns `notTold`. Nothing is posted for a board that cannot be read: the text would not be true."""
    path = home / "issue-flow" / "update.json"
    since = waiting_since(read_quiet(path), commit)
    if not busy["card"] or not since or since["told"] or seconds_since(since["at"]) <= LONG_WAIT:
        return []
    for entry in load_registry(home)["projects"]:
        channel = entry.get("discordChannel")
        if (has_local_board(entry) and entry["board"] == busy["board"] and isinstance(channel, str)
                and CHANNEL.fullmatch(channel)):
            break
    else:
        return []
    error = look_and_post(home, [entry], TELL_LONG_WAIT.format(commit_name(home, commit), busy["board"]))
    if error:
        return [{"slug": entry.get("slug"), "error": error}]
    stored = read_quiet(path)
    if waiting_since(stored, commit):       # another run can have brought the version into use meanwhile
        write_json_atomic(path, dict(stored, waitingSince=dict(since, told=True)))
    return []


def cmd_update(home, args):
    parent, start = os.getppid(), time.monotonic()
    home = Path(os.path.abspath(home))
    if args.watch is not None:
        if not re.fullmatch(r"[0-9]{1,4}", args.watch) or not 1 <= int(args.watch) <= WATCH_MAX:
            raise ProjectsError(f"--watch must be a whole number of seconds from 1 to {WATCH_MAX}")
        if not args.tell:
            raise ProjectsError("--watch needs --tell")
    out = update_once(home, args.tell)
    if args.watch is None or out["state"] != "waiting":
        return out
    return watch(home, out, parent, start + int(args.watch))


def update_once(home, tell):
    """One try to bring the checkout into use. With `tell`, its messages for the channels and the pinned messages."""
    try:
        out = bring_into_use(home, tell)
    except UpdateFailure as error:
        missed = {}
        if tell:
            missed = missed_channels(tell_channels(home, "failed", error.commit), describe_changed(home))
        if missed:
            raise PartialFailure(str(error), missed)
        raise
    busy = out.pop("busy", None)
    # A try that met another run of install.sh is no result: that run tells what it did (contract 12.169).
    if out.pop("noResult", False) or not tell:
        return out
    not_told = tell_channels(home, out["state"], out["checkout"], out["applied"], out["restart"])
    if busy:
        not_told += tell_long_wait(home, out["checkout"], busy)
    return dict(out, **missed_channels(not_told, describe_changed(home)))


def missed_channels(not_told, not_described):
    """The keys of the output for what Discord did not take, each one only when there is something in it."""
    return {key: value for key, value in (("notTold", not_told), ("notDescribed", not_described)) if value}


def described_at_the_end(home, last):
    """The result of a watch that ends without a new run, after one more look at the pinned messages.

    Another run can have brought the version into use, maybe one without `--tell`."""
    if is_uninstalled(home) or not (tracked_folder(home) / "scripts" / "projects.py").is_file():
        return last
    out = {key: value for key, value in last.items() if key != "notDescribed"}
    out.update(missed_channels([], describe_changed(home)))
    return out


def board_is_gone(home, board):
    """Does the list of the boards of Hermes leave out this board (contract 12.72)? It reads only the files."""
    slug = str(board).strip().lower()
    try:
        if slug == "default" or env_names_boards(home):
            return False
        meta = kanban_root(home) / "kanban" / "boards" / slug / "board.json"
        return not meta.exists() or bool(json.loads(meta.read_text(encoding="utf-8-sig")).get("archived"))
    except (OSError, ValueError, AttributeError):
        return False


def boards_are_quiet(home):
    """The small look: does no card run on a board of this machine? It starts no process and writes nothing.

    What cannot be read counts as busy. A `True` only starts the looks of `update`, which decide."""
    try:
        boards = {entry["board"] for entry in load_registry(home)["projects"] if has_local_board(entry)}
    except ProjectsError:
        return False
    for board in boards:
        rows = board_file_rows(home, board)
        busy = any(row["status"] == "running" for row in rows) if rows is not None else not board_is_gone(home, board)
        if busy:
            return False
    return True


def watch_is_over(home, commit, parent, end):
    """Is there nothing left to wait for? Like the small look, it only reads files."""
    folder = tracked_folder(home)
    return (time.monotonic() >= end or os.getppid() != parent or is_uninstalled(home) or applied_commit(home) == commit
            or not (folder / ".git").exists() or not (folder / "scripts" / "projects.py").is_file())


def watch(home, last, parent, end):
    """Look for a quiet moment until `end`, and bring the version into use then (contract 12.165).

    `last` is the result `waiting` of the first try. Returns the result of the last try. When the watch ends without
    a new try, the last result can get or lose `notDescribed` (`described_at_the_end`)."""
    # In a card, these two make Hermes take the board of the card for each board. The looks of `update` drop them, too.
    for name in ("HERMES_KANBAN_DB", "HERMES_KANBAN_TASK"):
        os.environ.pop(name, None)
    while True:
        time.sleep(max(0, min(WATCH_STEP, end - time.monotonic())))
        if watch_is_over(home, last["checkout"], parent, end):
            return described_at_the_end(home, last)
        if not boards_are_quiet(home):
            continue
        try:
            # Two watches see the same quiet moment. Without this lock, the second one would say in each channel that the
            # version is not in use, because install.sh stops beside another run.
            with directory_lock(tracked_folder(home)):
                if not watch_is_over(home, last["checkout"], parent, end):
                    last = update_again(home)
        except OSError:         # the folder is gone
            return last
        if last["state"] != "waiting":
            return last


def update_again(home):
    """The output of `update --tell` of the checkout in a new process, because the checkout can have moved."""
    done = run([sys.executable, str(tracked_folder(home) / "scripts" / "projects.py"), "--hermes-home", str(home),
                "update", "--tell"], check=False)
    try:
        out = json.loads(done.stdout)
    except ValueError:
        out = None
    if done.returncode == 0 and isinstance(out, dict) and "state" in out:
        return out
    lines = done.stderr.strip().splitlines()
    reason = (lines[-1].removeprefix("projects.py: ") if lines else
              f"projects.py of the checkout ended with exit {done.returncode} and without a result")
    raise PartialFailure(reason, out) if out else ProjectsError(reason)


def bring_into_use(home, tell):
    """The output of `update`. A failure raises UpdateFailure.

    With `tell`, a try that meets another run of install.sh stores nothing and gives `noResult`."""
    commit, folder = checkout_commit(home), tracked_folder(home)
    if is_uninstalled(home):
        return update_result(home, "off", commit, UNINSTALLED)
    # Read before install.sh runs: after a good run, applied.json looks as after a run by hand.
    stored = read_quiet(home / "issue-flow" / "update.json")
    failed = failed_open(home, stored)
    if commit is None:
        raise update_failure(home, None, "there is no tracked install: " + (
            f"the commit of {folder} cannot be read" if folder.exists() else f"{folder} is missing"), failed)
    if applied_commit(home) == commit:
        return update_result(home, "current", commit, IN_USE.format(commit_name(home, commit)),
                             points=[*failed, *last_open(home, stored)])
    busy, _ = look_at_boards(home)
    if busy:
        return waiting_result(home, commit, busy, failed)
    registry_path(home).parent.mkdir(parents=True, exist_ok=True)
    done, busy = run_installer(home)
    stderr = same_names(home, done.stderr)
    stop = next((line for line in reversed(stderr.splitlines()) if line.startswith(INSTALL_STOP)), None)
    if done.returncode == 3 and busy:
        return waiting_result(home, commit, busy, failed)
    # A run by hand shows the stop to its operator. A run of the task must not tell the channels about it.
    if tell and done.returncode == 3 and stop == INSTALL_STOP + INSTALL_AT_WORK:
        return {"state": "waiting", "applied": applied_commit(home), "checkout": commit, "restart": False,
                "message": WAITS_FOR_INSTALL.format(commit_name(home, commit)), "open": each_once(failed),
                "noResult": True}
    if done.returncode == 3 and stop:
        reason = remote_reason(stop[len(INSTALL_STOP):], None, INSTALL_LINE_MAX)
        message = f"issue-flow {commit_name(home, commit)} is here and not in use: {reason}."
        return update_result(home, "stopped", commit, message, points=failed)
    lines = done.stdout.strip().splitlines() or [""]
    points = [remote_reason(same_names(home, line[len(INSTALL_OPEN):]), None, INSTALL_LINE_MAX)
              for line in lines if line.startswith(INSTALL_OPEN)]
    points = [*failed, *filter(None, points)]
    if done.returncode != 0:
        # The last line can end with a full stop, and it stands in the middle of this sentence.
        line = (remote_reason(stderr, None, INSTALL_LINE_MAX).removesuffix(".")
                or f"install.sh ended with exit {done.returncode}")
        raise update_failure(home, commit, f"issue-flow {commit_name(home, commit)} is not completely in place: "
                                           f"{line}; run projects.py update again", points)
    # Hermes can move the checkout before install.sh reads its commit. applied.json has the one that was installed.
    commit = applied_commit(home) or commit
    message = [IN_USE.format(commit_name(home, commit))]
    try:
        busy, gone = look_at_boards(home, unread=False)
    except ProjectsError:           # the files are in place, so a registry that cannot be read is no failure here
        busy, gone = None, []
    if busy:
        message.append(CARD_STARTED.format(busy["card"], busy["board"]))
    restart, loaded = INSTALL_RESTART in lines[-1], False
    if restart:
        # A run that is killed during the question leaves this note. The next run says `current` and keeps it (12.183).
        update_result(home, "applied", commit, " ".join([*message, NEED_RESTART]), restart, [*points, *gone])
        refused = reload_refused(home)
        if refused is None:
            restart, loaded = False, True
        else:
            message += [NOT_LOADED.format(refused), NEED_RESTART]
    return update_result(home, "applied", commit, " ".join(message), restart, [*points, *gone], loaded)


def main_state(home, record, commit):
    """(whether `main` is ahead, its commit) from the last update check of Hermes, or (None, None).

    A row counts only for the install record it was made for, as in `cached_git_updates` of Hermes."""
    checked = {"source": record.get("source"), "revision": commit, "pinned": False}
    for row in read_quiet(home / "plugin-update-checks" / "results.json", list):
        if (isinstance(row, dict) and row.get("name") == PLUGIN and row.get("class") == "git"
                and row.get("checked_install") == checked and isinstance(row.get("update_available"), bool)
                and full_commit(row.get("latest"))):
            return row["update_available"], row["latest"]
    return None, None


def names_isolation(home):
    """Whether config.yaml of this home or of the administrator has the word `isolation`. It starts no process."""
    for folder in (home, Path(os.environ.get("HERMES_MANAGED_DIR", "").strip() or "/etc/hermes")):
        try:
            if "isolation" in config_file(folder).read_text(encoding="utf-8", errors="replace"):
                return True
        except OSError:
            continue
    return False


def host_sentences(home):
    """One sentence for each plugin that Hermes runs in a process of its own and that does not work there (12.198).

    A configuration that cannot be read gives no sentence: `version` must still answer.
    """
    found = []
    try:
        places = {PROJECTS_PLUGIN: home, CHANNELS_PLUGIN: pm_profile_home(home, load_settings(home)[1])}
    except ProjectsError:
        places = {PROJECTS_PLUGIN: home}
    for plugin, place in places.items():
        if not names_isolation(place):      # the default is in_process, and most answers need no call of `hermes`
            continue
        try:
            plugins = config_get_json(place, "plugins")[1]
        except ProjectsError:
            continue
        if isinstance(plugins, dict) and str(plugins.get("isolation")).strip().lower() == "host" \
                and plugin in (plugins.get("enabled") or []):
            found.append(HOST_MODE[plugin].format("default" if place == home else place.name))
    return found


def waits_for_hermes(home, latest):
    """The sentence for an update to `latest` that Hermes refused because it is too old, else None (contract 12.196).

    Hermes keeps the refused commit in `auto-apply.json` and the reason only in its error log. Both are read, and
    nothing is asked of Hermes or of the network."""
    told = read_quiet(home / "plugin-update-checks" / "auto-apply.json").get(PLUGIN)
    if told != ["failed", latest]:
        return None
    for name in ("errors.log", "errors.log.1"):          # the newer file first: Hermes rotates the log
        try:
            lines = (home / "logs" / name).read_text(encoding="utf-8", errors="replace").splitlines()
        except OSError:
            continue
        for line in reversed(lines):
            if REFUSED_UPDATE in line:                   # the last refusal of this plugin decides
                found = NEEDS_HERMES.search(line)
                return WAITS_FOR_HERMES.format(found[1], found[2]) if found else None
    return None


def cmd_version(home, args):
    applied, commit = applied_commit(home), checkout_commit(home)
    pinned = ahead = latest = None
    message = [UNINSTALLED + "." if is_uninstalled(home) else IN_USE.format(commit_name(home, applied)) if applied
               else "The commit in use is not known."]
    if commit is None:
        message.append("There is no tracked install.")
    else:
        record = read_quiet(home / "plugins" / ".install-metadata.json").get(PLUGIN)
        if isinstance(record, dict):
            pinned = record.get("pinned") is True
            if not pinned:          # Hermes does not look for a pinned install
                ahead, latest = main_state(home, record, commit)
        if commit != applied:
            message.append(f"The checkout has {commit_name(home, commit)}, which is not in use yet.")
        if pinned:
            message.append("The install is pinned.")
        elif ahead is None:
            message.append("Hermes has not looked at main for this version yet.")
        else:
            message.append(f"main is ahead: {commit_name(home, latest)}." if ahead else "main is not ahead.")
            waits = waits_for_hermes(home, latest) if ahead else None
            if waits:
                message.append(waits)
    return {"applied": applied, "checkout": commit, "pinned": pinned, "mainAhead": ahead, "latest": latest,
            "message": " ".join([*message, *host_sentences(home)]),
            "update": read_quiet(home / "issue-flow" / "update.json") or None, "restartDue": restart_due(home)}


class Parser(argparse.ArgumentParser):
    def error(self, message):
        print(f"projects.py: {message}", file=sys.stderr)
        sys.exit(2)


def build_parser():
    parser = Parser(prog="projects.py", description=__doc__.splitlines()[0])
    parser.add_argument("--hermes-home", help="default $HERMES_HOME or ~/.hermes")
    parser.add_argument("--ticket-stdin", action="store_true",
                        help='read {"origin", "ticket"} from the first line of stdin: a gateway ticket from the caller')
    sub = parser.add_subparsers(dest="command", required=True, parser_class=Parser)

    def command(name, parent=None):
        p = (parent or sub).add_parser(name)
        p.add_argument("--hermes-home", default=argparse.SUPPRESS)
        p.add_argument("--ticket-stdin", action="store_true", default=argparse.SUPPRESS)
        return p

    def group(name):
        g = command(name)
        return g.add_subparsers(dest="action", required=True, parser_class=Parser)

    p = command("list")
    p.add_argument("--client")
    p.add_argument("--cards", action="store_true")
    p.add_argument("--open", action="store_true")
    p.add_argument("--parked", action="store_true")
    p = command("show")
    p.add_argument("--slug", required=True)
    p = command("add")
    p.add_argument("--slug", required=True)
    p.add_argument("--client", required=True)
    p.add_argument("--path")
    p.add_argument("--clone")
    p.add_argument("--create-repo")
    p.add_argument("--visibility")
    p.add_argument("--description")
    p.add_argument("--dest")
    p.add_argument("--board")
    p.add_argument("--discord-channel")
    p.add_argument("--discord-create", action="store_true")
    p.add_argument("--no-discord", action="store_true")
    p.add_argument("--discord-name")
    p.add_argument("--notify-target")
    p = command("set")
    p.add_argument("--slug", required=True)
    p.add_argument("--client")
    p.add_argument("--discord-channel")
    p.add_argument("--notify-target")
    p.add_argument("--owner")
    p.add_argument("--hold", metavar="REASON",
                   help="put the project on hold; the pinned message of the channel shows the reason")
    p.add_argument("--hold-by", metavar="NAME", help="who may release the hold; default: the operator")
    p.add_argument("--release-hold", action="store_true")
    p = command("transfer")
    p.add_argument("--slug", required=True)
    p.add_argument("--to")
    p.add_argument("--from", dest="source")
    p.add_argument("--dest")
    p.add_argument("--as", dest="as_name")
    p.add_argument("--no-cards", action="store_true")
    p.add_argument("--continue", dest="go_on", action="store_true")
    p.add_argument("--run")
    p.add_argument("--dry-run", action="store_true")
    p = command("transfer-step")
    p.add_argument("step", choices=TRANSFER_STEPS)
    p.add_argument("--request", required=True)
    p = command("transfer-status")
    p.add_argument("--slug", required=True)
    p = command("leftovers")
    p.add_argument("--slug", required=True)
    p.add_argument("--clear", action="store_true",
                   help="remove the worktrees, the clone and the retired boards, after a backup of the boards")
    p.add_argument("--dry-run", action="store_true", help="with --clear: print what it would remove")
    p.add_argument("--accept-loss", action="store_true",
                   help="with --clear: also remove ignored files and the workspaces of cards")
    p = command("machine-projects")
    p.add_argument("--machine", required=True)
    p = command("remove")
    p.add_argument("--slug", required=True)
    p.add_argument("--archive-board", action="store_true")
    command("machines")
    p = command("remote-status")
    p.add_argument("--slug", required=True)
    p.add_argument("--no-digest", action="store_true")
    p = command("digest")
    p.add_argument("--slug", required=True)
    g = group("parked")
    for name in ("show", "answer"):
        p = command(name, g)
        p.add_argument("--slug", required=True)
        p.add_argument("--card", required=True)
        if name == "answer":
            p.add_argument("--text-file", required=True)
    p = command("request")
    p.add_argument("--slug", required=True)
    p.add_argument("--title", required=True)
    p.add_argument("--text-file", required=True)
    p.add_argument("--from", dest="sender", default=REQUEST_SENDER)
    p = command("channel-prompt")
    p.add_argument("--slug", required=True)

    g = group("settings")
    command("get", g)
    p = command("set", g)
    p.add_argument("--key", action="append")
    p.add_argument("--value", action="append")

    g = group("client")
    command("list", g)
    for name in ("add", "set"):
        p = command(name, g)
        p.add_argument("--slug", required=True)
        p.add_argument("--name")
        p.add_argument("--github-owner")
        p.add_argument("--discord-category")
        p.add_argument("--data-dir")
    p = command("remove", g)
    p.add_argument("--slug", required=True)

    g = group("discord")
    command("channels", g)
    p = command("create-channel", g)
    p.add_argument("--name", required=True)
    p.add_argument("--category")
    p.add_argument("--client")
    p.add_argument("--topic")
    p = command("file-chats", g)
    p.add_argument("--slug", required=True)
    p = command("describe", g)
    which = p.add_mutually_exclusive_group(required=True)
    which.add_argument("--slug")
    which.add_argument("--all", action="store_true")
    p.add_argument("--force", action="store_true")
    for name in ("status", "ask", "answered"):
        p = command(name, g)
        p.add_argument("--slug", required=True)
        p.add_argument("--file", required=True)
        if name == "ask":
            p.add_argument("--mention")
        if name == "answered":
            p.add_argument("--message", required=True)

    g = group("github")
    command("owners", g)

    p = command("pm-session")
    p.add_argument("--slug", required=True)

    g = group("idea")
    p = command("add", g)
    p.add_argument("--client", required=True)
    p.add_argument("--slug", required=True)
    p.add_argument("--name")
    p.add_argument("--members")
    p.add_argument("--kickoff")
    p.add_argument("--kickoff-file")
    p.add_argument("--interview", action="store_true")
    p = command("list", g)
    p.add_argument("--client")
    p.add_argument("--state", action="store_true")
    p = command("show", g)
    p.add_argument("--slug", required=True)
    p = command("say", g)
    p.add_argument("--slug", required=True)
    p.add_argument("--text")
    p.add_argument("--text-file")
    p = command("log", g)
    p.add_argument("--slug", required=True)
    p.add_argument("--since", type=int, default=0)
    p = command("remove", g)
    p.add_argument("--slug", required=True)
    p.add_argument("--disband", action="store_true")
    p = command("notify", g)
    p.add_argument("--slug")
    p.add_argument("--dry-run", action="store_true")
    p = command("context", g)
    p.add_argument("--slug", required=True)
    p = command("members", g)
    p.add_argument("--slug", required=True)
    p.add_argument("--add")
    p.add_argument("--remove")
    p = command("questions", g)
    p.add_argument("--slug", required=True)
    p.add_argument("--request", action="store_true")
    p = command("answer", g)
    p.add_argument("--slug", required=True)
    p.add_argument("--answers-file", required=True)
    p = command("plan", g)
    p.add_argument("--slug", required=True)
    p.add_argument("--force", action="store_true")
    p = command("approve", g)
    p.add_argument("--slug", required=True)
    p.add_argument("--commit")
    p = command("amend", g)
    p.add_argument("--slug", required=True)
    p.add_argument("--text")
    p.add_argument("--text-file")
    p = command("hand-off", g)
    p.add_argument("--slug", required=True)
    p.add_argument("--dry-run", action="store_true")
    p.add_argument("--only")
    p.add_argument("--discord-create", action="store_true")
    p.add_argument("--no-discord", action="store_true")
    p.add_argument("--machine", default="local")
    p = command("continue", g)
    p.add_argument("--slug", required=True)
    p = command("start", g)
    p.add_argument("--slug", required=True)
    p = command("wake", g)
    p.add_argument("--slug", required=True)
    p = command("restart", g)
    p.add_argument("--slug", required=True)

    g = group("spec")
    p = command("show", g)
    p.add_argument("--slug", required=True)
    p.add_argument("--idea", action="store_true")
    p = command("page", g)
    p.add_argument("--slug", required=True)
    p.add_argument("--idea", action="store_true")
    p.add_argument("--path", required=True)
    p = command("comment", g)
    p.add_argument("--slug", required=True)
    p.add_argument("--idea", action="store_true")
    p.add_argument("--page", required=True)
    p.add_argument("--section")
    p.add_argument("--text", required=True)
    p.add_argument("--author")
    p = command("comment-remove", g)
    p.add_argument("--slug", required=True)
    p.add_argument("--idea", action="store_true")
    p.add_argument("--id", required=True)
    p = command("update")
    p.add_argument("--tell", action="store_true")
    p.add_argument("--watch")
    command("version")
    p = command("update-look")          # internal: `update` gives it to install.sh
    p.add_argument("--found", required=True)
    return parser


COMMANDS = {("pm-session", None): cmd_pm_session, ("list", None): cmd_list, ("show", None): cmd_show, ("add", None): cmd_add, ("set", None): cmd_set,
            ("remove", None): cmd_remove, ("channel-prompt", None): cmd_channel_prompt,
            ("transfer", None): cmd_transfer, ("transfer-step", None): cmd_transfer_step,
            ("transfer-status", None): cmd_transfer_status, ("machine-projects", None): cmd_machine_projects,
            ("leftovers", None): cmd_leftovers,
            ("machines", None): cmd_machines, ("remote-status", None): cmd_remote_status,
            ("digest", None): cmd_digest,
            ("parked", "show"): cmd_parked_show, ("parked", "answer"): cmd_parked_answer,
            ("request", None): cmd_request,
            ("update", None): cmd_update, ("update-look", None): cmd_update_look, ("version", None): cmd_version,
            ("settings", "get"): cmd_settings_get, ("settings", "set"): cmd_settings_set,
            ("client", "list"): cmd_client_list, ("client", "add"): cmd_client_add,
            ("client", "set"): cmd_client_set, ("client", "remove"): cmd_client_remove,
            ("discord", "channels"): cmd_discord_channels, ("discord", "create-channel"): cmd_discord_create_channel,
            ("discord", "file-chats"): cmd_discord_file_chats,
            ("discord", "describe"): cmd_discord_describe,
            ("discord", "status"): cmd_discord_status, ("discord", "ask"): cmd_discord_ask,
            ("discord", "answered"): cmd_discord_answered,
            ("github", "owners"): cmd_github_owners, ("spec", "show"): cmd_spec_show,
            ("spec", "page"): cmd_spec_page, ("spec", "comment"): cmd_spec_comment,
            ("spec", "comment-remove"): cmd_spec_comment_remove,
            ("idea", "add"): cmd_idea_add, ("idea", "list"): cmd_idea_list, ("idea", "show"): cmd_idea_show,
            ("idea", "say"): cmd_idea_say, ("idea", "log"): cmd_idea_log, ("idea", "remove"): cmd_idea_remove,
            ("idea", "notify"): cmd_idea_notify, ("idea", "context"): cmd_idea_context, ("idea", "members"): cmd_idea_members,
            ("idea", "questions"): cmd_idea_questions, ("idea", "answer"): cmd_idea_answer,
            ("idea", "plan"): cmd_idea_plan, ("idea", "approve"): cmd_idea_approve,
            ("idea", "continue"): cmd_idea_continue, ("idea", "hand-off"): cmd_idea_hand_off,
            ("idea", "amend"): cmd_idea_amend,
            ("idea", "start"): cmd_idea_start, ("idea", "wake"): cmd_idea_wake, ("idea", "restart"): cmd_idea_restart}


def main(argv=None):
    global _HOME, _TICKET
    args = build_parser().parse_args(argv)
    _TICKET = read_ticket_line(sys.stdin) if getattr(args, "ticket_stdin", False) else None
    try:
        _HOME = hermes_home(args.hermes_home)
        out = COMMANDS[(args.command, getattr(args, "action", None))](hermes_home(args.hermes_home), args)
    except ProjectsError as error:
        room_close()
        if isinstance(error, PartialFailure):
            print(json.dumps(error.out))
        print(f"projects.py: {error}".replace("\n", " "), file=sys.stderr)
        sys.exit(1)
    except BaseException:
        room_close()
        raise
    room_close()
    _TICKET = None
    print(json.dumps(out))


if __name__ == "__main__":
    main()
