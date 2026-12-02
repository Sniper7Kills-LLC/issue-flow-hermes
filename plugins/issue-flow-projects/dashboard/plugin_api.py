"""Backend of the issue-flow-projects dashboard plugin, mounted at /api/plugins/issue-flow-projects/.

Every route calls `<hermes home>/issue-flow/projects.py` (or, for usage, the if-pm profile's
installed `usage.py`) as a subprocess with an argument list, and returns its JSON. A failing
script becomes an HTTP error whose detail is the script's one stderr line. Input is validated
here with the script's own patterns first; nothing reaches a shell.

The route logic is in plain functions (`list_projects`, `add_project`, ...) that raise
`PluginError`; the FastAPI `router` at the bottom is a thin layer over them. The handlers are
plain `def`, so Hermes runs them in a worker thread, not on its event loop.

Home: $ISSUE_FLOW_HERMES_HOME, else the home this plugin is installed in
(`<home>/plugins/<name>/dashboard/plugin_api.py`), else $HERMES_HOME, else ~/.hermes.
$ISSUE_FLOW_PROJECTS_SCRIPT overrides the path of projects.py.
"""

import json
import os
import re
import shutil
import subprocess
import sys
from pathlib import Path

NAME = re.compile(r"^[a-z0-9][a-z0-9-]{0,40}$")
BOARD = re.compile(r"^[a-z0-9][a-z0-9_-]{0,63}$")
CHANNEL = re.compile(r"^[0-9]{17,20}$")
CONTROL = re.compile(r"[\x00-\x1f\x7f-\x9f\u2028\u2029\ufeff]")
LIST_TIMEOUT = 180       # `list --cards` starts `hermes` once for each board
SCRIPT_TIMEOUT = 600     # add may clone a repository
USAGE_TIMEOUT = 600


class PluginError(Exception):
    def __init__(self, status, detail):
        super().__init__(detail)
        self.status = status
        self.detail = detail


# ---- where things are ----------------------------------------------------------------------

def hermes_home():
    if os.environ.get("ISSUE_FLOW_HERMES_HOME"):
        return Path(os.environ["ISSUE_FLOW_HERMES_HOME"]).expanduser()
    here = Path(__file__).resolve()
    if len(here.parents) > 3 and here.parents[2].name == "plugins" and here.parent.name == "dashboard" \
            and (here.parents[3] / "issue-flow" / "projects.py").is_file():
        return here.parents[3]      # installed: <home>/plugins/<name>/dashboard/ beside <home>/issue-flow/
    return Path(os.environ.get("HERMES_HOME") or Path.home() / ".hermes").expanduser()


def projects_script(home):
    return Path(os.environ.get("ISSUE_FLOW_PROJECTS_SCRIPT") or home / "issue-flow" / "projects.py")


def usage_script(home):
    return home / "profiles" / "if-pm" / "skills" / "issue-flow-pm" / "scripts" / "usage.py"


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
    if "no project with slug" in message:
        return 404
    if "already exists" in message or "already uses" in message:
        return 409
    if re.search(r"is not valid|give exactly one|nothing to change|--dest goes with|must not start", message):
        return 400
    return 500


def run_script(script, args, timeout, label="projects.py"):
    if not script.is_file():
        raise PluginError(503, f"{label} is not installed at {script}; run install.sh --dashboard-plugin")
    argv = [sys.executable or "python3", str(script), *args]
    try:
        result = subprocess.run(argv, capture_output=True, text=True, timeout=timeout,
                                stdin=subprocess.DEVNULL, env=child_env())
    except subprocess.TimeoutExpired:
        raise PluginError(504, f"{label} did not finish in {timeout} seconds")
    except OSError as error:
        raise PluginError(500, f"cannot run {label}: {error}")
    if result.returncode != 0:
        lines = (result.stderr.strip() or result.stdout.strip()).splitlines()
        message = lines[-1] if lines else f"{label} exited with {result.returncode}"
        raise PluginError(status_for(message), message)
    try:
        return json.loads(result.stdout)
    except ValueError:
        raise PluginError(500, f"{label} printed output that is not JSON")


def projects_cli(args, timeout=SCRIPT_TIMEOUT):
    home = hermes_home()
    return run_script(projects_script(home), ["--hermes-home", str(home), *args], timeout)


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

def list_projects(cards=True, client=None):
    args = ["list"]
    if client is not None:
        args += ["--client", need_name(client, "client")]
    if cards:
        args.append("--cards")
    return projects_cli(args, LIST_TIMEOUT)


def get_project(slug):
    return projects_cli(["show", "--slug", need_name(slug, "slug")], LIST_TIMEOUT)


def add_project(body):
    body = need_body(body)
    args = ["add", "--slug", need_name(body.get("slug"), "slug"),
            "--client", need_name(body.get("client"), "client")]
    path, clone = optional_text(body, "path"), optional_text(body, "clone")
    if bool(path) == bool(clone):
        raise PluginError(400, "give exactly one of path and clone")
    if path:
        args += ["--path", path]
    else:
        if clone.startswith("-"):
            raise PluginError(400, "clone URL must not start with '-'")
        args += ["--clone", clone]
        dest = optional_text(body, "dest")
        if dest:
            args += ["--dest", dest]
    if optional_text(body, "dest") and not clone:
        raise PluginError(400, "dest goes with clone")
    if optional_text(body, "board"):
        args += ["--board", need_name(body["board"], "board", BOARD)]
    if optional_text(body, "discordChannel"):
        args += ["--discord-channel", need_name(body["discordChannel"], "discord channel", CHANNEL)]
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
    board = project.get("board")
    if not board:
        raise PluginError(404, f"project {slug!r} has no board")
    return run_script(usage_script(home), ["--board", board, "--hermes-home", str(home)], USAGE_TIMEOUT,
                      label="usage.py")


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
    def route_list(cards: bool = True, client: str = None):
        return _call(list_projects, cards, client)

    @router.get("/clients")
    def route_clients():
        return _call(list_clients)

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

    @router.get("/projects/{slug}/usage")
    def route_usage(slug: str):
        return _call(project_usage, slug)
