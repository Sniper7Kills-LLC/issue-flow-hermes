"""Backend of the issue-flow-projects dashboard plugin, mounted at /api/plugins/issue-flow-projects/.

Every route calls `<hermes home>/issue-flow/projects.py` (or, for usage, the PM profile's
installed `usage.py`) as a subprocess with an argument list, and returns its JSON. A failing
script becomes an HTTP error whose detail is the script's one stderr line, and the warnings of the part that
is done when its output has some (contract 12.52). Input is validated
here with the script's own patterns first; nothing reaches a shell.

The four spec routes (contract 11.7: GET /projects/{slug}/spec, GET .../spec/page?path=, POST .../spec/comments,
DELETE .../spec/comments/{id}) map to `projects.py spec show|page|comment|comment-remove`.

One more route (contract 11.8): GET /projects/{slug}/pm-session maps to `projects.py pm-session` (the PM's conversation of the
project, read-only from the PM profile's state.db, or null).

One more route (contract 12.21): GET /projects/{slug}/remote maps to `projects.py remote-status` (the board of a project
that another machine owns, read over SSH, and its PM digest). With `digest=false` the digest is not read; GET
/projects/{slug}/digest maps to `digest`, which reads it alone (contract 12.99).

Two more (contract 12.22): GET /projects/{slug}/parked/{card} maps to `parked show`; POST
/projects/{slug}/parked/{card}/answer (body {"text": "..."}) maps to `parked answer`.

Four more (contract 12.91): POST /projects/{slug}/transfer (body {"to": id} or {"from": id}, "dryRun", "continue" and
"run") maps to `transfer`, with --dry-run unless the body says `"dryRun": false`, with --continue for `"continue": true`,
and with --run for the "run" that must stand beside it (contract 12.106); GET /projects/{slug}/transfer maps to `transfer-status`;
GET /machines/{machine}/projects maps to `machine-projects`; POST /projects/{slug}/owner (body {"owner": id}) maps to
`set --owner`.

Two more (contract 12.11: POST /ideas/{slug}/restart, POST /ideas/{slug}/wake) map to `idea restart|wake`; POST /ideas/{slug}/members
(contract 12.14.5, body {"add": [...], "remove": [...]}) maps to `idea members`. Every `idea` command
but `idea list` gets a gateway ticket from one kept `hermes gateway tickets --serve` child (class TicketServer) and receives it
as one JSON line on stdin with --ticket-stdin: a ticket is never on a command line, in the environment, in a log or in an error.

Four routes (contract 12.5: GET /ideas, GET /ideas/{slug}, POST /ideas, DELETE /ideas/{slug}) map to
`projects.py idea list|show|add|remove`. Five more (contract 12.8: GET /ideas/{slug}/questions, POST /ideas/{slug}/questions/request,
POST /ideas/{slug}/answers, POST /ideas/{slug}/plan, POST /ideas/{slug}/approve, POST /ideas/{slug}/continue) map to
`idea questions [--request]|answer|plan|approve|continue`. POST /ideas/{slug}/hand-off (contract 12.32) maps to
`idea hand-off [--only=...] [--dry-run|--discord-create|--no-discord] [--machine=...]`, and GET /machines (contract 12.35) to
`machines`. POST /ideas/{slug}/amend (contract 12.33) maps to
`idea amend --text-file=...`.

GET /version (contract 12.68) maps to `version` and adds `restart`: whether a `.py` file of this plugin changed on the disk
after this process loaded it.

The route logic is in plain functions (`list_projects`, `add_project`, ...) that raise
`PluginError`; the FastAPI `router` at the bottom is a thin layer over them. The handlers are
plain `def`, so Hermes runs them in a worker thread, not on its event loop.

Second transport (contract 12.15): the same routes over the gateway's plugin JSON-RPC, for the desktop half.
Hermes sends `ctx.rest` to the agent of the chat in focus, and that agent serves this backend only when the plugin
is enabled in its own profile; the registry belongs to the installation, not to an agent. `dispatch(method, path,
body)` runs a route of `router` without HTTP, and `rpc_call` / `rpc_wait` (registered by `../__init__.py` as
`plugin.issue-flow-projects.call` and `.wait`) run it in a thread and answer within JOB_WAIT seconds: a plugin RPC
must be short, and a route may take minutes.

Home: $ISSUE_FLOW_HERMES_HOME, else the home this plugin is installed in
(`<home>/plugins/<name>/dashboard/plugin_api.py`), else $HERMES_HOME, else ~/.hermes. A profile home
(`<root>/profiles/<name>`) that has no `issue-flow/projects.py` gives the root home that has one: there is one
registry for the installation. $ISSUE_FLOW_PROJECTS_SCRIPT overrides the path of projects.py.
"""

import atexit
import hashlib
import inspect
import json
import logging
import os
import queue
import re
import shutil
import subprocess
import sys
import tempfile
import threading
import time
import uuid
from pathlib import Path
from urllib.parse import parse_qsl, urlsplit

NAME = re.compile(r"^[a-z0-9][a-z0-9-]{0,40}$")
BOARD = re.compile(r"^[a-z0-9][a-z0-9_-]{0,63}$")
CHANNEL = re.compile(r"^[0-9]{17,20}$")
MACHINE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,63}\Z")
RUN = re.compile(r"^[0-9a-f]{16}\Z")     # one run of `transfer` (contract 12.106)
CONTROL = re.compile(r"[\x00-\x1f\x7f-\x9f\u2028\u2029\ufeff]")
LIST_TIMEOUT = 180       # `list --cards` starts `hermes` for each board whose file cannot answer (contract 12.98)
SCRIPT_TIMEOUT = 600     # add may clone a repository
USAGE_TIMEOUT = 600
IDEA_ADD_TIMEOUT = 180   # idea add makes five gateway connections
TICKET_WAIT = 10         # seconds to wait for one answer line of the ticket server (contract 12.11.9)
IDEA_KICKOFF_MAX = 8000
QUICK_TIMEOUT = 120      # settings, clients, one Discord or GitHub lookup
LEFTOVERS_TIMEOUT = 300  # The list asks origin about branches.
TRANSFER_LOOK_TIMEOUT = 2000     # a dry run: two reads, and projects.py gives the other machine 900 seconds for each
TRANSFER_TIMEOUT = 5400  # four calls of the other machine, 900 seconds for each, and time for the work here
# A step that failed (contract 12.23). The group is the side.
FAILED_STEP = re.compile(r"projects\.py: step (?:push|board|take|release) failed on the (source|target) machine: ")
# The refusals of a move (contract 12.23). `is too old` is not here: it stays a 502 (contract 12.35).
MOVE_REFUSED = re.compile(
    r"projects\.py: (a transfer of project '[^']*' runs already$|"
    r"another move of \S+ ran in the meantime, so nothing was moved$|"
    r"project '[^']*' is not owned by the source machine; |project '[^']*' on the target is (another project$|owned by )|"
    r"these cards are (running or can start|in review and Hermes can start them|"
    r"in todo and Hermes starts them when their parents are done): |"    # the texts of an older source
    r"Hermes can start cards of board \S+ on the source machine\. |"
    r"Hermes would start cards of board \S+ on the target machine\. |"
    r"the board '[^']*' on the source machine is archived, and the target machine does not have its cards; |"
    r"the clone at .* pushes origin to another address than it reads: |origin of .* names no default branch$|"
    r"branch \S+ (is ahead of origin/|is not on origin and holds |and origin/\S+ have diverged; ))")
COMMENT_PAGE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,99}$")
COMMENT_SECTION = re.compile(r"^[A-Za-z0-9._-]{1,200}$")
COMMENT_ID = re.compile(r"^c-[0-9a-f]{10}(-[0-9]+)?$")
CARD_ID = re.compile(r"^t_[0-9a-f]{4,32}\Z")
COMMIT = re.compile(r"^[0-9a-fA-F]{40,64}\Z")
TEXT_CONTROL = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f-\x9f\u2028\u2029\ufeff]")     # a comment may hold \n and \t
# The errors that `projects.py parked` writes itself (contract 12.22), and `no such task` of `hermes`.
PARKED_TEXT = re.compile(r"projects\.py: (machine '|card (id |t_[0-9a-f]+ is )|the answer |cannot read the answer file|"
                         r"the project has no board$|no such task: |no project with slug|no saved SSH machine)")
VISIBILITIES = ("private", "internal", "public")
SETTING_KEYS = ("dataDir", "pmProfile", "boardPrefix", "github.owner", "github.visibility", "discord.guildId",
                "discord.freeResponse", "ideas.notifyChannel", "ideas.notifyUser")


class PluginError(Exception):
    def __init__(self, status, detail):
        super().__init__(detail)
        self.status = status
        self.detail = detail


# ---- where things are ----------------------------------------------------------------------

def registry_home(home):
    """`home`, or the root home when `home` is a profile of it (<root>/profiles/<name>) without the registry
    script while the root has it: an agent's own copy of the plugin, or a request Hermes runs for another agent,
    reads the one registry of the installation."""
    home = Path(home)
    if (home / "issue-flow" / "projects.py").is_file() or home.parent.name != "profiles":
        return home
    root = home.parent.parent
    return root if (root / "issue-flow" / "projects.py").is_file() else home


def hermes_home():
    if os.environ.get("ISSUE_FLOW_HERMES_HOME"):
        return Path(os.environ["ISSUE_FLOW_HERMES_HOME"]).expanduser()
    here = Path(__file__).resolve()
    if len(here.parents) > 3 and here.parents[2].name == "plugins" and here.parent.name == "dashboard":
        home = registry_home(here.parents[3])
        if (home / "issue-flow" / "projects.py").is_file():
            return home             # installed: <home>/plugins/<name>/dashboard/ beside <home>/issue-flow/
    return registry_home(Path(os.environ.get("HERMES_HOME") or Path.home() / ".hermes").expanduser())


def projects_script(home):
    return Path(os.environ.get("ISSUE_FLOW_PROJECTS_SCRIPT") or home / "issue-flow" / "projects.py")


def usage_script(home, profile="if-pm"):
    return home / "profiles" / profile / "skills" / "issue-flow-pm" / "scripts" / "usage.py"


def child_env():
    """The environment for the script. When `hermes` is not on PATH, the one next to this Python
    (the Hermes virtual environment) is named in ISSUE_FLOW_HERMES_BIN."""
    env = dict(os.environ)
    if not env.get("ISSUE_FLOW_HERMES_BIN") and not shutil.which("hermes", path=env.get("PATH")):
        beside = Path(sys.executable).parent / "hermes" if sys.executable else None
        if beside and beside.is_file():
            env["ISSUE_FLOW_HERMES_BIN"] = str(beside)
    return env


# ---- running the scripts -------------------------------------------------------------------

def status_for(message):
    # First, because the reason of the other machine can hold any words.
    if re.match(r"projects\.py: machine '[^']*' did not answer: ", message):
        return 502
    # The digest alone (contract 12.99). The reason of `gh` can hold any words, too.
    if message.startswith("projects.py: no digest: "):
        return 409 if message.startswith("projects.py: no digest: the forge is ") else 502
    # A hand-off to another machine (contract 12.35) asks it before the first write. Its reason can hold any words.
    if re.match(r"projects\.py: (machine '[^']*' gave no answer: |the projects\.py on machine '[^']*' is too old )",
                message):
        return 502
    # Before the other rules: the reason of a step and the path of a clone can hold any words. The route of the move
    # knows which side is the other machine, and it makes a 502 of a step that failed there.
    if FAILED_STEP.match(message):
        return 500
    if MOVE_REFUSED.match(message):
        return 409
    # The hand-off (contracts 12.31 and 12.32). A reason of `git` or `gh` and a layout can hold any words, too.
    if re.search(r"; \d+ of \d+ repositories are done; run the same command again to continue$", message):
        return 500
    if re.match(r"projects\.py: (idea '[^']*' is '[^']*'; approve the plan first$|there is no planning folder at |"
                r"the spec of idea '|the planning folder has uncommitted changes: |the repository layout has \d+ problem|"
                r"a hand-off of idea '[^']*' runs already$|the plan changed while it was read; |"
                r"the plan changed after its approval at |the plan changed since you read it at |"
                r"the approved commit of idea '|"
                # The names of the files can hold any words (contract 12.64).
                r"no repository of the plan has these files: )", message) or re.search(
                r": the clients .* name the GitHub owner |exists and has commits; it is not a project of this idea|"
                r": \S+ is (the repository of the project '|\w+, but the layout says )|"
                r": (git|the clone at .*) reads another repository than \S+: |"
                r": the slug '[^']*' belongs to another project|: the path .* belongs to the project '", message):
        return 409
    if re.match(r"projects\.py: no repository named .* in the layout$", message):
        return 400
    # With the name of an entry in front, a run refused the project of that entry (contract 12.54).
    if re.match(r"projects\.py: (.+: )?cannot read the repository \S+/\S+: ", message):
        return 502
    if re.match(r"projects\.py: card t_[0-9a-f]+ is (not a parked card|\S+; it waits for no answer)$", message):
        return 409
    if message == "projects.py: the project has no board":
        return 409
    if re.match(r"projects\.py: the answer (is empty$|has )", message):
        return 400
    if re.match(r"projects\.py: no such task: ", message):
        return 404
    if "no project with slug" in message or "no client with slug" in message:
        return 404
    if "no idea with slug" in message:
        return 404
    if re.search(r"no such file in docs/specs|has no docs/specs/spec\.md|no comment with id", message):
        return 404
    if re.search(r"not rewritten|cannot be removed|changed while it was being written", message):
        return 409
    if "already exists" in message or "already uses" in message or "is still used" in message:
        return 409
    if "is owned by machine" in message or "is owned by this machine" in message:
        return 409
    if "no saved SSH machine" in message:
        return 503
    if re.search(r"the team is still working|the question queue has a problem|is not ready for approval|"
                 r"blocking question\(s\) are still open|is in stage|is not open:|no question of the answers file|"
                 r"not 'planning'|has not stopped at its discussion limit|has no discussion_event_id|"
                 r"the team has not started|idea\.md is empty|no member waits to be woken|"
                 r"an amendment is for an approved plan", message):
        return 409
    if re.search(r"is not valid|the change is empty|give exactly one|nothing to change|--dest goes with|must not start|unknown setting|"
                 r"each --key|not both|goes with --|has no letter or digit|is not a category|repository (name|owner)|"
                 r"members must|a planning room has|must be 1 to|is not a question of|has no option|needs an option",
                 message):
        return 400
    if re.search(r"planning folder .* is not empty|exists and is not a folder", message):
        return 409
    if "Manage Channels permission" in message:
        return 403
    if "rate limiting" in message:
        return 429
    if "the planning room could not be read" in message:
        return 502
    if re.search(r"no Discord bot token|gh is not installed|not installed at|no profile directory under|"
                 r"the gateway does not serve", message):
        return 503
    if re.search(r"rejected the bot token|cannot reach Discord|may not read this server", message):
        return 502
    return 500


def run_script(script, args, timeout, label="projects.py", stdin_text=None):
    """`stdin_text`: one line for the script's stdin (the ticket line); without it stdin is /dev/null."""
    if not script.is_file():
        raise PluginError(503, f"{label} is not installed at {script}; run install.sh --dashboard-plugin")
    argv = [sys.executable or "python3", str(script), *args]
    feed = {"input": stdin_text} if stdin_text is not None else {"stdin": subprocess.DEVNULL}
    try:
        result = subprocess.run(argv, capture_output=True, text=True, timeout=timeout, env=child_env(), **feed)
    except subprocess.TimeoutExpired:
        raise PluginError(504, f"{label} did not finish in {timeout} seconds")
    except OSError as error:
        raise PluginError(500, f"cannot run {label}: {error}")
    if result.returncode != 0:
        lines = (result.stderr.strip() or result.stdout.strip()).splitlines()
        message = lines[-1] if lines else f"{label} exited with {result.returncode}"
        # The status comes from the line alone: a warning can hold any words.
        raise PluginError(status_for(message), message + done_warnings(result.stdout))
    try:
        return json.loads(result.stdout)
    except ValueError:
        raise PluginError(500, f"{label} printed output that is not JSON")


def done_warnings(output):
    """The warnings in the output of a script that failed, as the end of the detail (contract 12.52), or ''."""
    try:
        warnings = json.loads(output).get("warnings")
    except (ValueError, AttributeError):    # no JSON, or no object
        return ""
    return f" Warnings of the part that is done: {'; '.join(map(str, warnings))}" \
        if isinstance(warnings, list) and warnings else ""


# ---- the ticket server (contract 12.11.9) --------------------------------------------------

class TicketServer:
    """One kept child `hermes gateway tickets --serve`. `take()` gives {"origin", "ticket"} or None; on any failure the child
    is ended and the next `take()` starts a new one. The ticket is a credential: it is only returned, never logged."""

    def __init__(self, wait=TICKET_WAIT):
        self.wait = wait
        self.lock = threading.Lock()
        self.child = None
        self.lines = None
        self.origin = None
        self.counter = 0

    def _start(self):
        env = child_env()
        home = hermes_home()
        env["HERMES_HOME"] = str(home)
        # With the default home, `hermes` takes the profile of `hermes profile use` without `-p default` (12.182).
        path = home.resolve() if ".." in home.parts else home
        profile = [] if path.parent.name == "profiles" else ["-p", "default"]
        argv = [env.get("ISSUE_FLOW_HERMES_BIN") or "hermes", *profile, "gateway", "tickets", "--serve"]
        # its own stdin pipe: the child ends when this process ends (the pipe closes)
        child = subprocess.Popen(argv, stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                                 text=True, env=env)
        lines = queue.Queue()

        def read():
            try:
                for line in child.stdout:
                    lines.put(line)
            except (OSError, ValueError):
                pass
            lines.put(None)         # end of output

        threading.Thread(target=read, daemon=True, name="ifp-ticket-reader").start()
        self.child, self.lines, self.origin = child, lines, None
        atexit.register(self.close)

    def close(self):
        """End the child (safe to repeat)."""
        child, self.child, self.lines, self.origin = self.child, None, None, None
        if child is None:
            return
        for stream in (child.stdin,):
            try:
                stream.close()
            except (OSError, ValueError):
                pass
        try:
            child.wait(timeout=0.5)         # it ends by itself when its stdin closes
        except (OSError, subprocess.TimeoutExpired):
            pass
        try:
            child.terminate()
            child.wait(timeout=2)
        except (OSError, subprocess.TimeoutExpired):
            try:
                child.kill()
                child.wait(timeout=2)
            except (OSError, subprocess.TimeoutExpired):
                pass
        try:
            child.stdout.close()
        except (OSError, ValueError):
            pass

    def take(self):
        with self.lock:
            try:
                return self._take()
            except Exception:       # any failure: no ticket, and no detail that could hold one
                self.close()
                return None

    def _take(self):
        if self.child is not None and self.child.poll() is not None:
            self.close()
        if self.child is None:
            self._start()
        self.counter += 1
        number = self.counter
        self.child.stdin.write(json.dumps({"id": number, "purpose": "interactive"}) + "\n")
        self.child.stdin.flush()
        deadline = time.monotonic() + self.wait
        while True:
            try:
                line = self.lines.get(timeout=max(0.0, deadline - time.monotonic()))
            except queue.Empty:
                raise TimeoutError("no answer")
            if line is None:
                raise EOFError("end of output")
            try:
                item = json.loads(line)
            except ValueError:
                continue
            if not isinstance(item, dict):
                continue
            if item.get("type") == "hello":
                endpoint = item.get("endpoint")
                origin = endpoint.get("api_origin") if isinstance(endpoint, dict) else None
                if isinstance(origin, str) and origin:
                    self.origin = origin
            elif item.get("type") == "error":
                raise RuntimeError("error line")
            elif item.get("id") == number:
                ticket = item.get("ticket")
                if item.get("ok") is not True or not isinstance(ticket, str) or not ticket or not self.origin:
                    raise RuntimeError("refused")
                return {"origin": self.origin, "ticket": ticket}


TICKETS = TicketServer()


def projects_cli(args, timeout=SCRIPT_TIMEOUT):
    home = hermes_home()
    head, feed = ["--hermes-home", str(home)], None
    if len(args) > 1 and args[0] == "idea" and args[1] != "list":
        ticket = TICKETS.take()
        if ticket is not None:
            head.append("--ticket-stdin")
            feed = json.dumps({"origin": ticket["origin"], "ticket": ticket["ticket"]}) + "\n"
    return run_script(projects_script(home), [*head, *args], timeout, stdin_text=feed)


# ---- validation ----------------------------------------------------------------------------

def need_name(value, what, pattern=NAME):
    if not isinstance(value, str) or not pattern.match(value):
        raise PluginError(400, f"{what} {value!r} is not valid")
    return value


def optional_text(body, key, limit=2000):
    value = body.get(key)
    if value is None or value == "":
        return None
    if not isinstance(value, str) or len(value) > limit or CONTROL.search(value) or "\n" in value:
        raise PluginError(400, f"{key} is not valid")
    return value


def need_body(body):
    if not isinstance(body, dict):
        raise PluginError(400, "the request body must be a JSON object")
    return body


# ---- the routes' logic ---------------------------------------------------------------------

def list_projects(cards=True, client=None, include_open=False):
    args = ["list"]
    if client is not None:
        args += ["--client", need_name(client, "client")]
    if cards:
        args.append("--cards")
        if include_open:
            args.append("--open")
    return projects_cli(args, LIST_TIMEOUT)


def get_project(slug):
    return projects_cli(["show", "--slug", need_name(slug, "slug")], LIST_TIMEOUT)


def get_remote(slug, digest=True):
    """GET /projects/{slug}/remote (contract 12.21): the board and the digest of a project owned elsewhere."""
    args = ["remote-status", "--slug", need_name(slug, "slug")]
    return projects_cli(args if digest else [*args, "--no-digest"], QUICK_TIMEOUT)


def get_digest(slug):
    """GET /projects/{slug}/digest (contract 12.99): the PM digest of a project, for every owner."""
    return projects_cli(["digest", "--slug", need_name(slug, "slug")], QUICK_TIMEOUT)


def parked_arguments(action, slug, card):
    return ["parked", action, "--slug", need_name(slug, "slug"), "--card", need_name(card, "card id", CARD_ID)]


def parked_cli(slug, args):
    """Run a `parked` command. A failed `hermes` of another machine is a 502 (contract 12.45)."""
    try:
        return projects_cli(args, QUICK_TIMEOUT)
    except PluginError as error:
        # The line of `hermes` can hold any words, so every line that projects.py does not write itself counts.
        if not error.detail.startswith("projects.py: ") or PARKED_TEXT.match(error.detail):
            raise
        try:
            owner = get_project(slug)["project"]["owner"]
        except PluginError:
            raise error
        if owner == "local":
            raise error
        raise PluginError(502, error.detail)


def get_parked(slug, card):
    """GET /projects/{slug}/parked/{card} (contract 12.22): one parked card of a project, from the machine that owns it."""
    return parked_cli(slug, parked_arguments("show", slug, card))


def answer_parked(slug, card, body):
    """POST /projects/{slug}/parked/{card}/answer (contract 12.22), body {"text": "..."}."""
    args = parked_arguments("answer", slug, card)
    body = need_body(body)
    unknown = set(body) - {"text"}
    if unknown:
        raise PluginError(400, f"unknown field {sorted(unknown)[0]!r}")
    try:
        data = body["text"].encode("utf-8")
    except (KeyError, AttributeError, UnicodeEncodeError):
        raise PluginError(400, "text is not valid")
    # The text goes to the script in a file that only this process can read. The script checks the text.
    handle, path = tempfile.mkstemp(prefix="ifp-parked-", suffix=".txt")
    try:
        with os.fdopen(handle, "wb") as out:
            out.write(data)
        return parked_cli(slug, [*args, f"--text-file={path}"])
    finally:
        try:
            os.unlink(path)
        except OSError:
            pass


def need_no_discord(body, other):
    """Whether `noDiscord` is set (contract 12.168). `other` is the field of the body that asks for a channel, or None."""
    value = body.get("noDiscord", False)
    if not isinstance(value, bool):
        raise PluginError(400, "noDiscord is not valid: true or false")
    if value and other:
        raise PluginError(400, f"give {other} or noDiscord, not both")
    return value


def add_project(body):
    body = need_body(body)
    args = ["add", "--slug", need_name(body.get("slug"), "slug"),
            "--client", need_name(body.get("client"), "client")]
    path, clone = optional_text(body, "path"), optional_text(body, "clone")
    create = optional_text(body, "createRepo", 300)
    if sum(bool(x) for x in (path, clone, create)) != 1:
        raise PluginError(400, "give exactly one of path and clone (or createRepo)")
    if path:
        args += ["--path", path]
    elif clone:
        if clone.startswith("-"):
            raise PluginError(400, "clone URL must not start with '-'")
        args += ["--clone", clone]
    else:
        args.append(f"--create-repo={create}")
    dest = optional_text(body, "dest")
    if dest and not (clone or create):
        raise PluginError(400, "dest goes with clone or createRepo")
    if dest:
        args += ["--dest", dest]
    visibility, description = optional_text(body, "visibility", 20), optional_text(body, "description", 350)
    if (visibility or description) and not create:
        raise PluginError(400, "visibility and description go with createRepo")
    if visibility:
        if visibility not in VISIBILITIES:
            raise PluginError(400, f"visibility {visibility!r} is not valid: use private, internal or public")
        args += ["--visibility", visibility]
    if description:
        args.append(f"--description={description}")
    if optional_text(body, "board"):
        args += ["--board", need_name(body["board"], "board", BOARD)]
    channel = optional_text(body, "discordChannel")
    create_channel = body.get("discordCreate")
    if create_channel is not None and not isinstance(create_channel, bool):
        raise PluginError(400, "discordCreate is not valid: true or false")
    if channel and create_channel:
        raise PluginError(400, "give discordChannel or discordCreate, not both")
    if need_no_discord(body, "discordChannel" if channel else "discordCreate" if create_channel else None):
        args.append("--no-discord")
    if channel:
        args += ["--discord-channel", need_name(channel, "discord channel", CHANNEL)]
    if create_channel:
        args.append("--discord-create")
    discord_name = optional_text(body, "discordName", 100)
    if discord_name and not create_channel:
        raise PluginError(400, "discordName goes with discordCreate")
    if discord_name:
        args.append(f"--discord-name={discord_name}")
    if optional_text(body, "notifyTarget"):
        args += ["--notify-target", body["notifyTarget"]]
    return projects_cli(args)


def patch_project(slug, body):
    body = need_body(body)
    args = ["set", "--slug", need_name(slug, "slug")]
    unknown = set(body) - {"client", "discordChannel", "notifyTarget"}
    if unknown:
        raise PluginError(400, f"unknown field {sorted(unknown)[0]!r}")
    if "client" in body:
        args += ["--client", need_name(body["client"], "client")]
    for key, flag, pattern in (("discordChannel", "--discord-channel", CHANNEL),
                               ("notifyTarget", "--notify-target", None)):
        if key in body:
            value = optional_text(body, key)
            if value is None:
                value = "none"
            elif pattern is not None:
                need_name(value, key, pattern)
            args += [flag, value]
    if len(args) == 3:
        raise PluginError(400, "nothing to change: give client, discordChannel or notifyTarget")
    return projects_cli(args)


def delete_project(slug, archive_board=False):
    args = ["remove", "--slug", need_name(slug, "slug")]
    if archive_board:
        args.append("--archive-board")
    return projects_cli(args)


def project_usage(slug):
    home = hermes_home()
    project = get_project(slug)["project"]
    owner = project["owner"]
    if owner != "local":       # the board here is the old one; the text is the refusal of contract 12.20
        raise PluginError(409, f"projects.py: project {slug!r} is owned by machine {owner!r}; change it on that machine")
    board = project.get("board")
    if not board:
        raise PluginError(404, f"project {slug!r} has no board")
    profile = get_settings()["settings"]["pmProfile"]       # the profile whose installed usage.py is used
    return run_script(usage_script(home, profile), ["--board", board, "--hermes-home", str(home)], USAGE_TIMEOUT,
                      label="usage.py")


def settings_arguments(body):
    """`--key K --value=V` pairs from {key: value}; nested `github`, `discord` and `ideas` objects are flattened.
    A null value resets the key."""
    flat = {}
    for key, value in need_body(body).items():
        if key in ("github", "discord", "ideas") and isinstance(value, dict):
            flat.update({f"{key}.{inner}": v for inner, v in value.items()})
        else:
            flat[key] = value
    if not flat:
        raise PluginError(400, "nothing to change: give at least one setting")
    args = []
    for key, value in flat.items():
        if key not in SETTING_KEYS:
            raise PluginError(400, f"unknown setting {key!r}")
        if value is None:
            text = "null"
        elif isinstance(value, bool):
            text = "true" if value else "false"
        elif isinstance(value, str) and value and len(value) <= 500 and not CONTROL.search(value):
            text = value
        else:
            raise PluginError(400, f"setting {key} is not valid")
        args += ["--key", key, f"--value={text}"]
    return args


def get_settings():
    return projects_cli(["settings", "get"], QUICK_TIMEOUT)


def put_settings(body):
    return projects_cli(["settings", "set", *settings_arguments(body)], QUICK_TIMEOUT)


def client_arguments(body, clearing):
    """The option flags of `client add|set`. With `clearing`, an empty value or null clears a field."""
    args = []
    for key, flag, pattern in (("name", "--name", None), ("githubOwner", "--github-owner", None),
                               ("discordCategory", "--discord-category", CHANNEL), ("dataDir", "--data-dir", None)):
        if key not in body:
            continue
        value = optional_text(body, key, 500 if key == "dataDir" else 80)
        if value is None:
            if not clearing:
                continue
            value = "none"
        elif pattern is not None:
            need_name(value, key, pattern)
        args.append(f"{flag}={value}")
    return args


def list_clients_full():
    return projects_cli(["client", "list"], QUICK_TIMEOUT)


def add_client(body):
    body = need_body(body)
    args = ["client", "add", "--slug", need_name(body.get("slug"), "slug")]
    return projects_cli([*args, *client_arguments(body, clearing=False)], QUICK_TIMEOUT)


def patch_client(slug, body):
    body = need_body(body)
    unknown = set(body) - {"name", "githubOwner", "discordCategory", "dataDir"}
    if unknown:
        raise PluginError(400, f"unknown field {sorted(unknown)[0]!r}")
    args = client_arguments(body, clearing=True)
    if not args:
        raise PluginError(400, "nothing to change: give name, githubOwner, discordCategory or dataDir")
    return projects_cli(["client", "set", "--slug", need_name(slug, "slug"), *args], QUICK_TIMEOUT)


def delete_client(slug):
    return projects_cli(["client", "remove", "--slug", need_name(slug, "slug")], QUICK_TIMEOUT)


def discord_channels():
    return projects_cli(["discord", "channels"], QUICK_TIMEOUT)


def create_discord_channel(body):
    body = need_body(body)
    name = optional_text(body, "name", 100)
    if not name:
        raise PluginError(400, "name is not valid")
    args = ["discord", "create-channel", f"--name={name}"]
    client, category = optional_text(body, "client"), optional_text(body, "category")
    if client and category:
        raise PluginError(400, "give client or category, not both")
    if client:
        args += ["--client", need_name(client, "client")]
    if category:
        args += ["--category", need_name(category, "category", CHANNEL)]
    topic = optional_text(body, "topic", 1024)
    if topic:
        args.append(f"--topic={topic}")
    return projects_cli(args, QUICK_TIMEOUT)


def github_owners():
    return projects_cli(["github", "owners"], QUICK_TIMEOUT)


# ---- the PM's conversation (contract 11.8) ------------------------------------------------

def get_pm_session(slug):
    # the script waits at most 2 s for a busy state.db; the rest is the start of the interpreter
    return projects_cli(["pm-session", "--slug", need_name(slug, "slug")], QUICK_TIMEOUT)


# ---- spec review (contract 11.7): the four routes map to `projects.py spec ...` ------------

def spec_of(idea):
    """`--idea` reads the package of an idea's planning folder (contract 12.12)."""
    return ["--idea"] if idea else []


def get_spec(slug, idea=False):
    return projects_cli(["spec", "show", "--slug", need_name(slug, "slug"), *spec_of(idea)], QUICK_TIMEOUT)


def get_spec_page(slug, path, idea=False):
    if not isinstance(path, str) or not path or len(path) > 400 or CONTROL.search(path):
        raise PluginError(400, f"path {path!r} is not valid")
    return projects_cli(["spec", "page", "--slug", need_name(slug, "slug"), *spec_of(idea), f"--path={path}"], QUICK_TIMEOUT)


def add_spec_comment(slug, body, idea=False):
    body = need_body(body)
    unknown = set(body) - {"page", "section", "text", "author"}
    if unknown:
        raise PluginError(400, f"unknown field {sorted(unknown)[0]!r}")
    slug = need_name(slug, "slug")
    page = need_name(body.get("page"), "page", COMMENT_PAGE)
    args = ["spec", "comment", "--slug", slug, *spec_of(idea), "--page", page]
    section = body.get("section")
    if section not in (None, ""):
        args += ["--section", need_name(section, "section", COMMENT_SECTION)]
    text = body.get("text")
    if not isinstance(text, str) or not text.strip() or len(text) > 8000 or TEXT_CONTROL.search(text):
        raise PluginError(400, "text is not valid: 1 to 8000 characters, no control characters")
    args.append(f"--text={text}")
    author = body.get("author")
    if author not in (None, ""):
        if not isinstance(author, str) or len(author) > 80 or CONTROL.search(author):
            raise PluginError(400, "author is not valid")
        args.append(f"--author={author}")
    return projects_cli(args, QUICK_TIMEOUT)


def delete_spec_comment(slug, comment_id, idea=False):
    return projects_cli(["spec", "comment-remove", "--slug", need_name(slug, "slug"), *spec_of(idea), "--id",
                         need_name(comment_id, "comment id", COMMENT_ID)], QUICK_TIMEOUT)


# ---- ideas and planning rooms (contract 12.5) ------------------------------------------------

def list_ideas():
    return projects_cli(["idea", "list"], QUICK_TIMEOUT)         # no room state: that read is slow


def get_idea(slug):
    return projects_cli(["idea", "show", "--slug", need_name(slug, "slug")], QUICK_TIMEOUT)


def add_idea(body):
    body = need_body(body)
    args = ["idea", "add", "--client", need_name(body.get("client"), "client"),
            "--slug", need_name(body.get("slug"), "slug")]
    name = optional_text(body, "name", 80)
    if name is not None:
        name = name.strip()
        if name:
            args.append(f"--name={name}")
    members = body.get("members")
    if members is not None:
        if not isinstance(members, list) or not 2 <= len(members) <= 6:
            raise PluginError(400, "members is not valid: a list of 2 to 6 profile names")
        for member in members:
            need_name(member, "member")
        if len(set(members)) != len(members):
            raise PluginError(400, "members is not valid: a profile is named twice")
        args.append("--members=" + ",".join(members))
    interview = body.get("interview", False)
    if interview is None:
        interview = False
    if not isinstance(interview, bool):
        raise PluginError(400, "interview is not valid: true or false")
    kickoff = body.get("kickoff")
    if interview and (kickoff is None or (isinstance(kickoff, str) and not kickoff.strip())):
        kickoff = None                      # with the interview the kickoff is optional; an empty one is absent
    elif not isinstance(kickoff, str) or TEXT_CONTROL.search(kickoff) or not kickoff.strip() \
            or len(kickoff.strip()) > IDEA_KICKOFF_MAX:
        raise PluginError(400, f"kickoff is not valid: 1 to {IDEA_KICKOFF_MAX} characters, no control characters")
    if interview:
        args.append("--interview")
    if kickoff is None:
        return projects_cli(args, IDEA_ADD_TIMEOUT)
    # The text goes to the script in a file that only this process can read, never on the command line.
    handle, path = tempfile.mkstemp(prefix="ifp-kickoff-", suffix=".txt")
    try:
        with os.fdopen(handle, "w", encoding="utf-8", newline="") as out:
            out.write(kickoff)
        return projects_cli([*args, f"--kickoff-file={path}"], IDEA_ADD_TIMEOUT)
    finally:
        try:
            os.unlink(path)
        except OSError:
            pass


def delete_idea(slug, disband=False):
    args = ["idea", "remove", "--slug", need_name(slug, "slug")]
    if disband:
        args.append("--disband")
    return projects_cli(args, QUICK_TIMEOUT)


IDEA_ANSWERS_MAX = 200
QUESTION_ID = re.compile(r"^Q[0-9]{1,4}$")
OPTION_KEY = re.compile(r"^[a-z]$")


def get_idea_questions(slug):
    return projects_cli(["idea", "questions", "--slug", need_name(slug, "slug")], QUICK_TIMEOUT)


def request_idea_questions(slug):
    return projects_cli(["idea", "questions", "--slug", need_name(slug, "slug"), "--request"], IDEA_ADD_TIMEOUT)


def check_answers(body):
    """The answers object of 12.8, checked before any script runs (the script checks it again, against the queue)."""
    body = need_body(body)
    answers = body.get("answers")
    if not isinstance(answers, list) or not 1 <= len(answers) <= IDEA_ANSWERS_MAX:
        raise PluginError(400, f"answers is not valid: a list of 1 to {IDEA_ANSWERS_MAX} answers")
    for item in answers:
        if not isinstance(item, dict) or not isinstance(item.get("id"), str) or not QUESTION_ID.match(item["id"]):
            raise PluginError(400, "answers is not valid: each answer needs an id like Q12")
        option, text = item.get("option"), item.get("text")
        if option is not None and (not isinstance(option, str) or not OPTION_KEY.match(option)):
            raise PluginError(400, f"answers is not valid: the option of {item['id']} is one lower-case letter or null")
        if text is not None and (not isinstance(text, str) or TEXT_CONTROL.search(text) or len(text.strip()) > 2000):
            raise PluginError(400, f"answers is not valid: the text of {item['id']} is at most 2000 characters")
        if option is None and not (isinstance(text, str) and text.strip()):
            raise PluginError(400, f"answers is not valid: {item['id']} needs an option or a text")
    ids = [item["id"] for item in answers]
    if len(set(ids)) != len(ids):
        raise PluginError(400, "answers is not valid: a question is answered twice")
    note = body.get("note")
    if note is not None and (not isinstance(note, str) or TEXT_CONTROL.search(note) or len(note.strip()) > 4000):
        raise PluginError(400, "note is not valid: at most 4000 characters")
    return {"answers": [{"id": i["id"], "option": i.get("option"), "text": i.get("text")} for i in answers],
            "note": note}


def post_idea_answers(slug, body):
    slug = need_name(slug, "slug")
    checked = check_answers(body)
    # The answers go to the script in a file that only this process can read, as the kickoff does.
    handle, path = tempfile.mkstemp(prefix="ifp-answers-", suffix=".json")
    try:
        with os.fdopen(handle, "w", encoding="utf-8") as out:
            json.dump(checked, out, ensure_ascii=False)
        return projects_cli(["idea", "answer", "--slug", slug, f"--answers-file={path}"], IDEA_ADD_TIMEOUT)
    finally:
        try:
            os.unlink(path)
        except OSError:
            pass


def plan_idea(slug, body=None):
    slug = need_name(slug, "slug")
    force = False
    if body is not None:
        force = need_body(body).get("force", False)
        if not isinstance(force, bool):
            raise PluginError(400, "force is not valid: true or false")
    return projects_cli(["idea", "plan", "--slug", slug, *(["--force"] if force else [])], IDEA_ADD_TIMEOUT)


def approve_idea(slug, body=None):
    """POST /ideas/{slug}/approve (contract 12.58), body {"commit"}: the plan commit that the operator read."""
    slug = need_name(slug, "slug")
    commit = body.get("commit") if isinstance(body, dict) else None
    if not isinstance(commit, str) or not COMMIT.match(commit):
        raise PluginError(422, "commit is not valid: 40 to 64 hexadecimal characters")
    return projects_cli(["idea", "approve", "--slug", slug, "--commit", commit], IDEA_ADD_TIMEOUT)


IDEA_AMEND_MAX = 4000


def amend_idea(slug, body):
    """POST /ideas/{slug}/amend (contract 12.33), body {"text"}: `idea amend` with the text in a file."""
    slug, body = need_name(slug, "slug"), need_body(body)
    unknown = set(body) - {"text"}
    if unknown:
        raise PluginError(400, f"unknown field {sorted(unknown)[0]!r}")
    text = body.get("text")
    # A surrogate (U+D800 to U+DFFF) cannot be written as UTF-8.
    if not isinstance(text, str) or TEXT_CONTROL.search(text) or not 1 <= len(text.strip()) <= IDEA_AMEND_MAX \
            or any("\ud800" <= char <= "\udfff" for char in text):
        raise PluginError(400, f"text is not valid: 1 to {IDEA_AMEND_MAX} characters, no control characters")
    # The text goes to the script in a file that only this process can read, as the kickoff does.
    handle, path = tempfile.mkstemp(prefix="ifp-amend-", suffix=".txt")
    try:
        with os.fdopen(handle, "w", encoding="utf-8", newline="") as out:
            out.write(text)
        return projects_cli(["idea", "amend", "--slug", slug, f"--text-file={path}"], IDEA_ADD_TIMEOUT)
    finally:
        try:
            os.unlink(path)
        except OSError:
            pass


def hand_off_idea(slug, body):
    """POST /ideas/{slug}/hand-off (contracts 12.32 and 12.35), body {"dryRun": bool, "only": [names],
    "discordCreate": bool, "noDiscord": bool, "machine": id}.

    A real run gets the time limit of `add` for each entry, and twice that with another machine. Without
    `only`, a dry run counts the entries first.
    """
    slug, body = need_name(slug, "slug"), need_body(body)
    unknown = set(body) - {"dryRun", "only", "discordCreate", "noDiscord", "machine"}
    if unknown:
        raise PluginError(400, f"unknown field {sorted(unknown)[0]!r}")
    flags = {}
    for key in ("dryRun", "discordCreate"):
        flags[key] = body.get(key, False)
        if not isinstance(flags[key], bool):   # null too: it must not start a real run
            raise PluginError(400, f"{key} is not valid: true or false")
    no_discord = need_no_discord(body, "discordCreate" if flags["discordCreate"] else None)
    args, only = ["idea", "hand-off", "--slug", slug], body.get("only")
    if "only" in body:
        if not isinstance(only, list) or not only or not all(
                isinstance(name, str) and name.strip() and len(name) <= 200 and "," not in name
                and not CONTROL.search(name) for name in only):
            raise PluginError(400, "only is not valid: a list of repository names of the layout")
        args.append("--only=" + ",".join(only))
    machine = body.get("machine", "local")
    if "machine" in body:
        need_name(machine, "machine", MACHINE)
    if flags["dryRun"]:
        return projects_cli([*args, "--dry-run"])
    count = len(only) if only else len(projects_cli([*args, "--dry-run"])["repositories"])
    if flags["discordCreate"]:
        args.append("--discord-create")
    if no_discord:
        args.append("--no-discord")
    if machine != "local":
        args.append(f"--machine={machine}")
        count *= 2              # each entry is made here and then moved
    return projects_cli(args, SCRIPT_TIMEOUT * count)


def list_machines():
    return projects_cli(["machines"], QUICK_TIMEOUT)


# ---- a move between two machines (contract 12.91) ----------------------------------------------

def need_fields(body, *names):
    body = need_body(body)
    unknown = set(body) - set(names)
    if unknown:
        raise PluginError(400, f"unknown field {sorted(unknown)[0]!r}")
    return body


def change_hold(slug, body):
    slug, body = need_name(slug, "slug"), need_fields(body, "reason", "release")
    reason = body.get("reason")
    if len(body) == 1 and body.get("release") is True:
        options = ["--release-hold"]
    elif (len(body) == 1 and isinstance(reason, str) and reason.strip() and len(reason) <= 300
          and reason.splitlines() == [reason] and "\0" not in reason):
        options = ["--hold=" + reason] if reason.startswith("-") else ["--hold", reason]
    else:
        raise PluginError(400, "give a reason or release: true")
    return projects_cli(["set", "--slug", slug, *options])


def get_leftovers(slug):
    return projects_cli(["leftovers", "--slug", need_name(slug, "slug")], LEFTOVERS_TIMEOUT)


def transfer_project(slug, body):
    """POST /projects/{slug}/transfer, body {"to": id} or {"from": id}, "dryRun", "continue" and "run" (contract 12.106).

    Only `"dryRun": false` moves."""
    slug, body = need_name(slug, "slug"), need_fields(body, "to", "from", "dryRun", "continue", "run")
    dry_run, go_on = body.get("dryRun", True), body.get("continue", False)
    for name, value in (("dryRun", dry_run), ("continue", go_on)):
        if not isinstance(value, bool):
            raise PluginError(400, f"{name} is not valid: true or false")
    if ("to" in body) == ("from" in body):
        raise PluginError(400, "give exactly one of to and from")
    if "run" in body and not go_on:
        raise PluginError(400, "run goes with continue")
    if go_on and "run" not in body:
        # Without it, the command could take the options of a run that the operator did not see.
        raise PluginError(400, "continue needs run")
    way = "to" if "to" in body else "from"
    args = ["transfer", "--slug", slug, f"--{way}", need_name(body[way], way, MACHINE)]
    if go_on:
        args += ["--continue", "--run", need_name(body["run"], "run", RUN)]
    if dry_run:
        return projects_cli([*args, "--dry-run"], TRANSFER_LOOK_TIMEOUT)
    try:
        return projects_cli(args, TRANSFER_TIMEOUT)
    except PluginError as error:
        failed = FAILED_STEP.match(error.detail)
        if failed and failed.group(1) == ("target" if way == "to" else "source"):
            raise PluginError(502, error.detail)        # the side of the other machine
        raise


def get_transfer(slug):
    """GET /projects/{slug}/transfer: the state of the last move of the project."""
    return projects_cli(["transfer-status", "--slug", need_name(slug, "slug")], QUICK_TIMEOUT)


def machine_projects(machine):
    """GET /machines/{machine}/projects: the slugs in the registry of a saved machine."""
    return projects_cli(["machine-projects", "--machine", need_name(machine, "machine", MACHINE)], QUICK_TIMEOUT)


def set_project_owner(slug, body):
    """POST /projects/{slug}/owner, body {"owner": id}: name another machine as the owner."""
    slug, body = need_name(slug, "slug"), need_fields(body, "owner")
    owner = need_name(body.get("owner"), "owner", MACHINE)
    if owner == "local":        # this would bind the channel here, and two machines would own the project
        raise PluginError(400, "owner 'local' is not valid: name another machine")
    return projects_cli(["set", "--slug", slug, "--owner", owner])


# ---- the version in use (contract 12.68) -------------------------------------------------------

def python_files():
    """{path in the plugin: checksum} of each `.py` file on the disk now. None stands for one that cannot be read."""
    root, found = Path(__file__).resolve().parent.parent, {}
    for path in root.rglob("*.py"):
        try:
            found[path.relative_to(root).as_posix()] = hashlib.sha256(path.read_bytes()).hexdigest()
        except OSError:
            found[path.relative_to(root).as_posix()] = None
    return found


LOADED = python_files()     # at the load of this module; ../__init__.py sets its own checksum in the RPC copy


def get_version():
    """GET /version: the object of `projects.py version`, and whether this process runs an older code than the disk has.

    The HTTP routes and the RPC methods have a copy of this module each. Each copy answers for itself."""
    return {**projects_cli(["version"], QUICK_TIMEOUT), "restart": python_files() != LOADED}


def start_idea(slug):
    return projects_cli(["idea", "start", "--slug", need_name(slug, "slug")], IDEA_ADD_TIMEOUT)


def continue_idea(slug):
    return projects_cli(["idea", "continue", "--slug", need_name(slug, "slug")], IDEA_ADD_TIMEOUT)


def restart_idea(slug):
    return projects_cli(["idea", "restart", "--slug", need_name(slug, "slug")], IDEA_ADD_TIMEOUT)


def wake_idea(slug):
    return projects_cli(["idea", "wake", "--slug", need_name(slug, "slug")], IDEA_ADD_TIMEOUT)


def members_idea(slug, body):
    """POST /ideas/{slug}/members (contract 12.14.5): `add` and `remove` are lists of profile names, each optional,
    at least one name in all."""
    slug = need_name(slug, "slug")
    body = need_body(body)
    args = ["idea", "members", "--slug", slug]
    given = 0
    for key in ("add", "remove"):
        names = body.get(key)
        if names is None:
            continue
        if not isinstance(names, list):
            raise PluginError(400, f"{key} is not valid: a list of profile names")
        for name in names:
            need_name(name, key)
        if names:
            args.append(f"--{key}=" + ",".join(names))
        given += len(names)
    if not given:
        raise PluginError(400, "add or remove is not valid: name at least one profile")
    return projects_cli(args, IDEA_ADD_TIMEOUT)


def list_clients():
    projects = list_projects(cards=False)["projects"]
    return {"clients": sorted({p.get("client") for p in projects if p.get("client")})}


# ---- FastAPI layer -------------------------------------------------------------------------

try:
    from fastapi import APIRouter, HTTPException
except ImportError:      # the route functions above stay importable (the tests call them)
    APIRouter = None
    router = None
else:
    router = APIRouter()

    def _call(function, *args, **kwargs):
        try:
            return function(*args, **kwargs)
        except PluginError as error:
            raise HTTPException(status_code=error.status, detail=error.detail)

    @router.get("/projects")
    def route_list(cards: bool = True, client: str = None, open: bool = False):
        return _call(list_projects, cards, client, open)

    @router.get("/clients")
    def route_clients():
        return _call(list_clients)

    @router.get("/clients/full")
    def route_clients_full():
        return _call(list_clients_full)

    @router.post("/clients")
    def route_client_add(body: dict):
        return _call(add_client, body)

    @router.patch("/clients/{slug}")
    def route_client_patch(slug: str, body: dict):
        return _call(patch_client, slug, body)

    @router.delete("/clients/{slug}")
    def route_client_delete(slug: str):
        return _call(delete_client, slug)

    @router.get("/settings")
    def route_settings():
        return _call(get_settings)

    @router.put("/settings")
    def route_settings_put(body: dict):
        return _call(put_settings, body)

    @router.get("/discord/channels")
    def route_discord_channels():
        return _call(discord_channels)

    @router.post("/discord/channels")
    def route_discord_create(body: dict):
        return _call(create_discord_channel, body)

    @router.get("/machines")
    def route_machines():
        return _call(list_machines)

    @router.get("/machines/{machine}/projects")
    def route_machine_projects(machine: str):
        return _call(machine_projects, machine)

    @router.post("/projects/{slug}/hold")
    def route_hold(slug: str, body: dict):
        return _call(change_hold, slug, body)

    @router.get("/projects/{slug}/leftovers")
    def route_leftovers(slug: str):
        return _call(get_leftovers, slug)

    @router.get("/projects/{slug}/transfer")
    def route_transfer_status(slug: str):
        return _call(get_transfer, slug)

    @router.post("/projects/{slug}/transfer")
    def route_transfer(slug: str, body: dict):
        return _call(transfer_project, slug, body)

    @router.post("/projects/{slug}/owner")
    def route_owner(slug: str, body: dict):
        return _call(set_project_owner, slug, body)

    @router.get("/version")
    def route_version():
        return _call(get_version)

    @router.get("/github/owners")
    def route_github_owners():
        return _call(github_owners)

    @router.get("/ideas")
    def route_ideas():
        return _call(list_ideas)

    @router.get("/ideas/{slug}")
    def route_idea(slug: str):
        return _call(get_idea, slug)

    @router.post("/ideas")
    def route_idea_add(body: dict):
        return _call(add_idea, body)

    @router.delete("/ideas/{slug}")
    def route_idea_delete(slug: str, disband: bool = False):
        return _call(delete_idea, slug, disband)

    @router.get("/ideas/{slug}/questions")
    def route_idea_questions(slug: str):
        return _call(get_idea_questions, slug)

    @router.post("/ideas/{slug}/questions/request")
    def route_idea_questions_request(slug: str):
        return _call(request_idea_questions, slug)

    @router.post("/ideas/{slug}/answers")
    def route_idea_answers(slug: str, body: dict):
        return _call(post_idea_answers, slug, body)

    @router.post("/ideas/{slug}/plan")
    def route_idea_plan(slug: str, body: dict = None):
        return _call(plan_idea, slug, body)

    @router.post("/ideas/{slug}/approve")
    def route_idea_approve(slug: str, body: dict = None):
        return _call(approve_idea, slug, body)

    @router.post("/ideas/{slug}/amend")
    def route_idea_amend(slug: str, body: dict):
        return _call(amend_idea, slug, body)

    @router.post("/ideas/{slug}/hand-off")
    def route_idea_hand_off(slug: str, body: dict):
        return _call(hand_off_idea, slug, body)

    @router.post("/ideas/{slug}/start")
    def route_idea_start(slug: str):
        return _call(start_idea, slug)

    @router.post("/ideas/{slug}/continue")
    def route_idea_continue(slug: str):
        return _call(continue_idea, slug)

    @router.post("/ideas/{slug}/restart")
    def route_idea_restart(slug: str):
        return _call(restart_idea, slug)

    @router.post("/ideas/{slug}/wake")
    def route_idea_wake(slug: str):
        return _call(wake_idea, slug)

    @router.post("/ideas/{slug}/members")
    def route_idea_members(slug: str, body: dict):
        return _call(members_idea, slug, body)

    @router.get("/projects/{slug}")
    def route_get(slug: str):
        return _call(get_project, slug)

    @router.post("/projects")
    def route_add(body: dict):
        return _call(add_project, body)

    @router.patch("/projects/{slug}")
    def route_patch(slug: str, body: dict):
        return _call(patch_project, slug, body)

    @router.delete("/projects/{slug}")
    def route_delete(slug: str, archive_board: bool = False):
        return _call(delete_project, slug, archive_board)

    @router.get("/ideas/{slug}/spec")
    def route_idea_spec(slug: str):
        return _call(get_spec, slug, True)

    @router.get("/ideas/{slug}/spec/page")
    def route_idea_spec_page(slug: str, path: str):
        return _call(get_spec_page, slug, path, True)

    @router.post("/ideas/{slug}/spec/comments")
    def route_idea_spec_comment(slug: str, body: dict):
        return _call(add_spec_comment, slug, body, True)

    @router.delete("/ideas/{slug}/spec/comments/{comment_id}")
    def route_idea_spec_comment_delete(slug: str, comment_id: str):
        return _call(delete_spec_comment, slug, comment_id, True)

    @router.get("/projects/{slug}/remote")
    def route_remote(slug: str, digest: bool = True):
        return _call(get_remote, slug, digest)

    @router.get("/projects/{slug}/digest")
    def route_digest(slug: str):
        return _call(get_digest, slug)

    @router.get("/projects/{slug}/parked/{card}")
    def route_parked(slug: str, card: str):
        return _call(get_parked, slug, card)

    @router.post("/projects/{slug}/parked/{card}/answer")
    def route_parked_answer(slug: str, card: str, body: dict):
        return _call(answer_parked, slug, card, body)

    @router.get("/projects/{slug}/usage")
    def route_usage(slug: str):
        return _call(project_usage, slug)

    @router.get("/projects/{slug}/pm-session")
    def route_pm_session(slug: str):
        return _call(get_pm_session, slug)

    @router.get("/projects/{slug}/spec")
    def route_spec(slug: str):
        return _call(get_spec, slug)

    @router.get("/projects/{slug}/spec/page")
    def route_spec_page(slug: str, path: str):
        return _call(get_spec_page, slug, path)

    @router.post("/projects/{slug}/spec/comments")
    def route_spec_comment(slug: str, body: dict):
        return _call(add_spec_comment, slug, body)

    @router.delete("/projects/{slug}/spec/comments/{comment_id}")
    def route_spec_comment_delete(slug: str, comment_id: str):
        return _call(delete_spec_comment, slug, comment_id)


# ---- the second transport: plugin JSON-RPC (contract 12.15) ---------------------------------

LOG = logging.getLogger("issue-flow-projects")
METHODS = ("GET", "POST", "PUT", "PATCH", "DELETE")
JOB_WAIT = 20            # seconds one RPC waits for its route: a plugin RPC holds a gateway worker
JOB_KEEP = 900           # seconds a finished answer nobody fetched is kept
JOB_ID = re.compile(r"^[0-9a-f]{32}$")
TRUE_WORDS, FALSE_WORDS = ("1", "true", "on", "yes"), ("0", "false", "off", "no")
_PATTERNS = {}


def _pattern(template):
    """`/projects/{slug}/spec` as a regular expression; a parameter is one path segment."""
    if template not in _PATTERNS:
        parts = re.split(r"\{([A-Za-z_][A-Za-z0-9_]*)\}", template)
        text = "".join(re.escape(part) if index % 2 == 0 else f"(?P<{part}>[^/]+)" for index, part in enumerate(parts))
        _PATTERNS[template] = re.compile("^" + text + "$")
    return _PATTERNS[template]


def _arguments(endpoint, found, query, body):
    """The keyword arguments of a route function, as FastAPI gives them: path parameters, `body` (the JSON
    object), every other parameter from the query string. Raises PluginError(422) for what FastAPI refuses."""
    out = dict(found)
    for name, parameter in inspect.signature(endpoint).parameters.items():
        if name in out:
            continue
        required = parameter.default is inspect.Parameter.empty
        if name == "body":
            if isinstance(body, dict):
                out[name] = body
            elif body is None and not required:
                out[name] = parameter.default
            else:
                raise PluginError(422, "body: a JSON object is required")
        elif name in query:
            value = query[name]
            if parameter.annotation is bool:
                if value.lower() not in TRUE_WORDS + FALSE_WORDS:
                    raise PluginError(422, f"{name}: not a boolean")
                value = value.lower() in TRUE_WORDS
            out[name] = value
        elif required:
            raise PluginError(422, f"{name}: field required")
    return out


def dispatch(method, path, body=None):
    """Run the route of `router` for `method` and `path` (with its query string) without HTTP. Gives
    (status, JSON value): 200 and the route's answer, or the status and {"detail": ...} of its error."""
    if router is None:
        return 503, {"detail": "fastapi is not installed: the routes are not built"}
    url = urlsplit(path)
    query = dict(parse_qsl(url.query, keep_blank_values=True))
    known = False
    for route in router.routes:
        found = _pattern(route.path).match(url.path)
        if not found:
            continue
        known = True
        if method not in (route.methods or ()):
            continue
        try:
            return 200, route.endpoint(**_arguments(route.endpoint, found.groupdict(), query, body))
        except PluginError as error:
            return error.status, {"detail": error.detail}
        except HTTPException as error:
            return error.status_code, {"detail": error.detail}
        except Exception as error:       # the answer of this call only; the detail may hold a path, never a credential
            LOG.warning("%s %s failed", method, url.path, exc_info=True)
            return 500, {"detail": f"{type(error).__name__}: the route failed (see the gateway log)"}
    return (405, {"detail": "Method Not Allowed"}) if known else (404, {"detail": "Not Found"})


class Jobs:
    """Routes that run in their own thread. `start` gives an id; `wait` gives {"done": False, "job": id} while the
    route runs and {"done": True, "status", "body"} once, then forgets the job."""

    def __init__(self, run=None, keep=JOB_KEEP):
        self.run = run or dispatch
        self.keep = keep
        self.lock = threading.Lock()
        self.items = {}

    def _forget_old(self, now):
        for key in [k for k, job in self.items.items() if job["ended"] is not None and now - job["ended"] > self.keep]:
            del self.items[key]

    def start(self, method, path, body):
        job = {"done": threading.Event(), "answer": None, "ended": None}
        key = uuid.uuid4().hex

        def work():
            try:
                status, value = self.run(method, path, body)
                json.dumps(value, allow_nan=False)      # what cannot be sent is this route's error, not a lost answer
            except Exception as error:
                status, value = 500, {"detail": f"{type(error).__name__}: the route gave no JSON answer"}
            job["answer"], job["ended"] = {"done": True, "status": status, "body": value}, time.monotonic()
            job["done"].set()

        with self.lock:
            self._forget_old(time.monotonic())
            self.items[key] = job
        threading.Thread(target=work, daemon=True, name="ifp-route").start()
        return key

    def wait(self, key, seconds):
        with self.lock:
            job = self.items.get(key)
        if job is None:
            return {"done": True, "status": 410,
                    "body": {"detail": "the answer of this request is gone (the gateway restarted, or it was "
                                       "fetched already); reload the page to see what it did"}}
        if not job["done"].wait(max(0.0, min(float(seconds), JOB_WAIT))):
            return {"done": False, "job": key}
        with self.lock:
            self.items.pop(key, None)
        return job["answer"]


JOBS = Jobs()


def _seconds(params):
    value = params.get("wait", JOB_WAIT)
    return value if isinstance(value, (int, float)) and not isinstance(value, bool) else JOB_WAIT


def rpc_call(params, **_context):
    """`plugin.issue-flow-projects.call` {method, path, body?, wait?}: start the route, wait at most JOB_WAIT
    seconds. A request that is not valid is answered as a 400 of the route, in the same shape."""
    params = params if isinstance(params, dict) else {}
    method, path, body = params.get("method"), params.get("path"), params.get("body")
    if method not in METHODS or not isinstance(path, str) or not path.startswith("/") or len(path) > 2000 \
            or not (body is None or isinstance(body, dict)):
        return {"done": True, "status": 400, "body": {"detail": "call is not valid: give method, path and an optional body object"}}
    return JOBS.wait(JOBS.start(method, path, body), _seconds(params))


def rpc_wait(params, **_context):
    """`plugin.issue-flow-projects.wait` {job, wait?}: the answer of a route `call` left running."""
    params = params if isinstance(params, dict) else {}
    key = params.get("job")
    if not isinstance(key, str) or not JOB_ID.match(key):
        return {"done": True, "status": 400, "body": {"detail": "wait is not valid: give the job of a call"}}
    return JOBS.wait(key, _seconds(params))
