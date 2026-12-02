#!/usr/bin/env python3
"""Registry of issue-flow projects: one clone, one Kanban board and one Discord channel each.

    projects.py [--hermes-home DIR] list [--client C] [--cards]
    projects.py [--hermes-home DIR] show --slug S
    projects.py [--hermes-home DIR] add --slug S --client C (--path DIR | --clone URL [--dest DIR])
                                        [--board B] [--discord-channel ID] [--notify-target T]
    projects.py [--hermes-home DIR] set --slug S [--client C] [--discord-channel ID|none]
                                        [--notify-target T|none]
    projects.py [--hermes-home DIR] remove --slug S [--archive-board]
    projects.py [--hermes-home DIR] channel-prompt --slug S

The registry is `<hermes home>/issue-flow/projects.json` (home: --hermes-home, else
$HERMES_HOME, else ~/.hermes). It is local to the machine. Writes are atomic and keep keys this
script does not know. A Discord channel is bound to a project by setting
`discord.channel_prompts.<channel id>` in the `if-pm` profile's config.yaml with
a direct text edit of that one mapping (the `hermes config set` CLI cannot store the text;
see the comment above `edit_channel_prompt`), read back through `hermes config get`.
`remove` never deletes the clone. This script never creates labels, never writes
`.issue-flow.json` and never starts a PM.

Success: exit 0 and one JSON object on one line. Failure: exit 1 and one line on stderr that
starts with `projects.py: `. Executables: $ISSUE_FLOW_HERMES_BIN, $ISSUE_FLOW_GH_BIN,
$ISSUE_FLOW_GIT_BIN (default `hermes`, `gh`, `git`).
"""

import argparse
import concurrent.futures
import datetime
import fcntl
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
from contextlib import contextmanager
from pathlib import Path
from urllib.parse import urlsplit

NAME = re.compile(r"^[a-z0-9][a-z0-9-]{0,40}$")
BOARD_NAME = re.compile(r"^[a-z0-9][a-z0-9_-]{0,63}$")   # Hermes: 1-64 chars, lowercase, - and _
CHANNEL = re.compile(r"^[0-9]{17,20}$")                    # a Discord snowflake
LOCAL_FILE = ".issue-flow.hermes.local.json"
PM_PROFILE = "if-pm"
KANBAN_JOBS = 6
PROMPT = (
    'This channel is the issue-flow project "{slug}" of client "{client}".\n'
    "Repository: {path}. Kanban board: {board}. Forge: {type} {owner}/{repo}.\n"
    "You are the PM of this project in this channel. Before any other action in a session, run\n"
    "`cd {path}` in the terminal and load the skill `issue-flow-pm`. Work only on this\n"
    "repository in this channel. Do not act on another project's repository or board from here."
)


class ProjectsError(Exception):
    pass


# ---- process helpers ------------------------------------------------------------------------

def scrub(text):
    """Hide credentials in a URL (`https://user:token@host`) before the text is printed."""
    return re.sub(r"(://)[^/@\s]+@", r"\1***@", text)


def hermes_bin():
    return os.environ.get("ISSUE_FLOW_HERMES_BIN") or "hermes"


def gh_bin():
    return os.environ.get("ISSUE_FLOW_GH_BIN") or "gh"


def git_bin():
    return os.environ.get("ISSUE_FLOW_GIT_BIN") or "git"


def run(argv, cwd=None, env=None, check=True):
    """Run an argument list; return the CompletedProcess. With check, a nonzero exit raises."""
    try:
        result = subprocess.run(argv, cwd=str(cwd) if cwd else None, env=env, capture_output=True,
                                text=True, stdin=subprocess.DEVNULL)
    except OSError as error:
        raise ProjectsError(scrub(f"cannot run {argv[0]}: {error}"))
    if check and result.returncode != 0:
        detail = (result.stderr.strip() or result.stdout.strip()).splitlines()
        raise ProjectsError(scrub(f"{' '.join(argv[:3])} failed: {detail[-1] if detail else 'no output'}"))
    return result


def have_executable(name):
    return (os.path.isfile(name) and os.access(name, os.X_OK)) if os.sep in name \
        else shutil.which(name) is not None


# ---- homes, registry ------------------------------------------------------------------------

def hermes_home(option):
    return Path(option or os.environ.get("HERMES_HOME") or Path.home() / ".hermes").expanduser()


def registry_path(home):
    return home / "issue-flow" / "projects.json"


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
        return {"version": 1, "projects": []}
    data = read_json_object(path, "registry")
    if data.get("version") != 1:
        raise ProjectsError(f"registry {path} has version {data.get('version')!r}; this script reads version 1")
    if not isinstance(data.get("projects"), list) or not all(isinstance(p, dict) for p in data["projects"]):
        raise ProjectsError(f"registry {path}: 'projects' must be a list of objects")
    return data


@contextmanager
def registry_lock(home):
    """Serialise read-modify-write of the registry: an advisory lock on its directory."""
    directory = registry_path(home).parent
    directory.mkdir(parents=True, exist_ok=True)
    fd = os.open(str(directory), os.O_RDONLY)
    try:
        fcntl.flock(fd, fcntl.LOCK_EX)
        yield
    finally:
        os.close(fd)


def find(data, slug):
    for entry in data["projects"]:
        if entry.get("slug") == slug:
            return entry
    raise ProjectsError(f"no project with slug {slug!r}")


def now():
    return datetime.datetime.now(datetime.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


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


# ---- git and forge --------------------------------------------------------------------------

def remote_host(url):
    url = url.strip()
    match = re.match(r"^[a-z][a-z0-9+.-]*://(?:[^@/]*@)?(\[[^\]]+\]|[^:/]+)", url, re.I)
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


def same_url(a, b):
    def norm(u):
        u = u.strip().rstrip("/")
        return u[:-4] if u.endswith(".git") else u
    return norm(a) == norm(b)


def clone_repository(url, dest):
    """Clone url into dest. Returns True when it cloned, False when dest already holds that clone."""
    if dest.exists():
        if not dest.is_dir():
            raise ProjectsError(f"clone destination {dest} exists and is not a directory")
        if any(dest.iterdir()):
            existing = origin_url(dest) if is_git_repo(dest) else None
            if existing and same_url(existing, url):
                return False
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


def list_boards(home):
    out = run([hermes_bin(), "kanban", "boards", "list", "--all", "--json"], env=kanban_env(home)).stdout
    try:
        boards = json.loads(out)
        return {b["slug"]: b for b in boards}
    except (ValueError, KeyError, TypeError) as error:
        raise ProjectsError(f"unexpected output from 'hermes kanban boards list': {error}")


def ensure_board(home, board, path):
    """Create the board when missing; its default workdir is the clone. Returns True when created."""
    boards = list_boards(home)
    created = False
    meta = boards.get(board)
    if meta is None:
        run([hermes_bin(), "kanban", "boards", "create", board], env=kanban_env(home))
        created = True
    elif meta.get("archived"):
        raise ProjectsError(f"board {board!r} exists and is archived; choose another --board")
    workdir = (meta or {}).get("default_workdir")
    if workdir and not created and os.path.abspath(workdir) != str(path):
        raise ProjectsError(f"board {board!r} exists with default workdir {workdir}, not {path}; "
                            "choose another --board")
    if created or workdir != str(path):
        run([hermes_bin(), "kanban", "boards", "set-default-workdir", board, str(path)], env=kanban_env(home))
    return created


def card_counts(home, board):
    """{status: count} from `hermes kanban --board B list --json`; None when it cannot be read."""
    result = run([hermes_bin(), "kanban", "--board", board, "list", "--json"], env=kanban_env(home),
                 check=False)
    if result.returncode != 0:
        return None
    try:
        tasks = json.loads(result.stdout)
        counts = {}
        for task in tasks:
            status = str(task["status"])
            counts[status] = counts.get(status, 0) + 1
        return counts
    except (ValueError, KeyError, TypeError):
        return None


def with_cards(home, entries):
    entries = [dict(e) for e in entries]
    with concurrent.futures.ThreadPoolExecutor(max_workers=KANBAN_JOBS) as pool:
        results = list(pool.map(lambda e: card_counts(home, e.get("board")) if e.get("board") else None,
                                entries))
    for entry, cards in zip(entries, results):
        entry["cards"] = cards
    return entries


# ---- the local file in the clone ------------------------------------------------------------

def write_local_file(path, board, notify):
    """Set `board` and `notifyTarget` (removed when None) in <path>/.issue-flow.hermes.local.json."""
    target = path / LOCAL_FILE
    data = read_json_object(target, "local settings file") if target.exists() else {}
    wanted = dict(data)
    wanted["board"] = board
    if notify:
        wanted["notifyTarget"] = notify
    else:
        wanted.pop("notifyTarget", None)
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


# ---- Discord channel prompt -----------------------------------------------------------------

def profile_home(home):
    return home / "profiles" / PM_PROFILE


def prompt_key(channel):
    return f"discord.channel_prompts.{channel}"


def config_env(home):
    return dict(os.environ, HERMES_HOME=str(profile_home(home)))


def prompt_text(entry):
    forge = entry.get("forge") or {}
    return PROMPT.format(slug=entry["slug"], client=entry["client"], path=entry["path"],
                         board=entry["board"], type=forge.get("type"), owner=forge.get("owner"),
                         repo=forge.get("repo"))


def prompt_get(home, channel):
    """The channel's prompt as the real YAML reader sees it (`hermes config get`), or None."""
    result = run([hermes_bin(), "config", "get", prompt_key(channel)], env=config_env(home), check=False)
    if result.returncode == 0:
        return result.stdout.rstrip("\n")
    if "not set" in (result.stdout + result.stderr):
        return None
    raise ProjectsError(scrub(f"hermes config get {prompt_key(channel)} failed: "
                              f"{(result.stderr or result.stdout).strip() or result.returncode}"))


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


def change_prompt(home, channel, value):
    """Edit the if-pm config.yaml and read the result back; put the old text back on a mismatch."""
    if not profile_home(home).is_dir():
        raise ProjectsError(f"profile {PM_PROFILE} not found at {profile_home(home)}; install the profiles first")
    config = profile_home(home) / "config.yaml"
    try:
        old = config.read_text(encoding="utf-8") if config.exists() else ""
    except (OSError, UnicodeDecodeError) as error:
        raise ProjectsError(f"cannot read {config}: {error}")
    new = edit_channel_prompt(old, channel, value)
    if new == old:
        return False
    write_text_atomic(config, new)
    try:
        ok = prompt_get(home, channel) == value
    except ProjectsError:
        ok = False
    if not ok:
        if old or config.exists():
            write_text_atomic(config, old)
        raise ProjectsError(f"{config} did not read back as written for channel {channel}; "
                            "the file was put back as it was")
    return True


def prompt_set(home, channel, text):
    """Set the channel prompt; True when written, False when it already has exactly this text."""
    if ODD_CHARS.search(text):
        raise ProjectsError("the prompt would hold a control character; refusing to write it to config.yaml")
    if not profile_home(home).is_dir():
        raise ProjectsError(f"profile {PM_PROFILE} not found at {profile_home(home)}; install the profiles first")
    if prompt_get(home, channel) == text:
        return False
    return change_prompt(home, channel, text)


def prompt_remove(home, channel):
    """Remove the channel prompt; True when there was one."""
    if not profile_home(home).is_dir():
        return False
    return change_prompt(home, channel, None)


# ---- commands -------------------------------------------------------------------------------

def cmd_list(home, args):
    entries = [e for e in load_registry(home)["projects"] if not args.client or e.get("client") == args.client]
    return {"projects": with_cards(home, entries) if args.cards else entries}


def cmd_show(home, args):
    entry = dict(find(load_registry(home), args.slug))
    entry["cards"] = card_counts(home, entry["board"]) if entry.get("board") else None
    entry["exists"] = is_git_repo(Path(entry.get("path", "")))
    return {"project": entry}


def cmd_channel_prompt(home, args):
    entry = find(load_registry(home), args.slug)
    return {"slug": entry["slug"], "channel": entry.get("discordChannel"), "prompt": prompt_text(entry)}


def cmd_add(home, args):
    slug, client = check_name(args.slug, "slug"), check_name(args.client, "client")
    board = check_board(args.board) if args.board else f"if-{slug}"
    channel = check_channel(args.discord_channel) if args.discord_channel else None
    notify = check_notify(args.notify_target) if args.notify_target else (f"discord:{channel}" if channel else None)
    if bool(args.path) == bool(args.clone):
        raise ProjectsError("give exactly one of --path and --clone")
    if args.dest and not args.clone:
        raise ProjectsError("--dest goes with --clone")
    if args.path:
        path = check_path_text(absolute(args.path))
    else:
        path = check_path_text(absolute(args.dest) if args.dest
                               else Path.home() / "src" / client / slug)
    with registry_lock(home):
        data = load_registry(home)
        for other in data["projects"]:
            if other.get("slug") == slug:
                raise ProjectsError(f"project {slug!r} already exists")
            if other.get("path") == str(path):
                raise ProjectsError(f"project {other.get('slug')!r} already uses the path {path}")
            if channel and other.get("discordChannel") == channel:
                raise ProjectsError(f"project {other.get('slug')!r} already uses discord channel {channel}")
        if channel and not profile_home(home).is_dir():
            raise ProjectsError(f"profile {PM_PROFILE} not found at {profile_home(home)}; install the profiles first")
        created = {"clone": False, "board": False, "channelPrompt": False}
        if args.clone:
            created["clone"] = clone_repository(args.clone, path)
        try:
            entry = finish_add(home, data, slug, client, path, board, channel, notify, created)
        except ProjectsError as error:
            if args.clone:
                raise ProjectsError(f"{error}; the clone at {path} was left in place, "
                                    "run the same command again to continue")
            raise
    return {"project": entry, "created": created}


def finish_add(home, data, slug, client, path, board, channel, notify, created):
    forge = forge_of(path)
    entry = {"slug": slug, "client": client, "path": str(path), "board": board, "forge": forge,
             "discordChannel": channel, "notifyTarget": notify, "addedAt": now()}
    created["board"] = ensure_board(home, board, path)
    write_local_file(path, board, notify)
    ensure_excluded(path)
    if channel:
        created["channelPrompt"] = prompt_set(home, channel, prompt_text(entry))
    data["projects"].append(entry)
    write_json_atomic(registry_path(home), data)
    return entry


def cmd_set(home, args):
    if args.client is None and args.discord_channel is None and args.notify_target is None:
        raise ProjectsError("nothing to change: give --client, --discord-channel or --notify-target")
    with registry_lock(home):
        data = load_registry(home)
        entry = find(data, args.slug)
        new = dict(entry)
        if args.client is not None:
            new["client"] = check_name(args.client, "client")
        old_channel = entry.get("discordChannel")
        channel = old_channel
        if args.discord_channel is not None:
            channel = None if args.discord_channel == "none" else check_channel(args.discord_channel)
            new["discordChannel"] = channel
            for other in data["projects"]:
                if channel and other is not entry and other.get("discordChannel") == channel:
                    raise ProjectsError(f"project {other.get('slug')!r} already uses discord channel {channel}")
        if args.notify_target is not None:
            new["notifyTarget"] = None if args.notify_target == "none" else check_notify(args.notify_target)
        elif channel != old_channel and entry.get("notifyTarget") in (None, f"discord:{old_channel}"):
            new["notifyTarget"] = f"discord:{channel}" if channel else None   # followed the channel
        if channel and not profile_home(home).is_dir():
            raise ProjectsError(f"profile {PM_PROFILE} not found at {profile_home(home)}; install the profiles first")
        if not is_git_repo(Path(new["path"])):
            raise ProjectsError(f"{new['path']} is not a git repository; the local settings file cannot be updated")
        write_local_file(Path(new["path"]), new["board"], new.get("notifyTarget"))
        ensure_excluded(Path(new["path"]))
        if channel:
            prompt_set(home, channel, prompt_text(new))
        if old_channel and old_channel != channel:
            prompt_remove(home, old_channel)
        entry.clear()
        entry.update(new)
        write_json_atomic(registry_path(home), data)
    return {"project": new}


def cmd_remove(home, args):
    archived = False
    with registry_lock(home):
        data = load_registry(home)
        entry = find(data, args.slug)
        if entry.get("discordChannel"):
            prompt_remove(home, entry["discordChannel"])
        if args.archive_board and entry.get("board"):
            meta = list_boards(home).get(entry["board"])
            if meta is not None and not meta.get("archived"):
                run([hermes_bin(), "kanban", "boards", "rm", entry["board"]], env=kanban_env(home))
                archived = True
        data["projects"] = [e for e in data["projects"] if e is not entry]
        write_json_atomic(registry_path(home), data)
    return {"removed": args.slug, "boardArchived": archived}


class Parser(argparse.ArgumentParser):
    def error(self, message):
        print(f"projects.py: {message}", file=sys.stderr)
        sys.exit(2)


def build_parser():
    parser = Parser(prog="projects.py", description=__doc__.splitlines()[0])
    parser.add_argument("--hermes-home", help="default $HERMES_HOME or ~/.hermes")
    sub = parser.add_subparsers(dest="command", required=True, parser_class=Parser)

    def command(name):
        p = sub.add_parser(name)
        p.add_argument("--hermes-home", default=argparse.SUPPRESS)
        return p

    p = command("list")
    p.add_argument("--client")
    p.add_argument("--cards", action="store_true")
    p = command("show")
    p.add_argument("--slug", required=True)
    p = command("add")
    p.add_argument("--slug", required=True)
    p.add_argument("--client", required=True)
    p.add_argument("--path")
    p.add_argument("--clone")
    p.add_argument("--dest")
    p.add_argument("--board")
    p.add_argument("--discord-channel")
    p.add_argument("--notify-target")
    p = command("set")
    p.add_argument("--slug", required=True)
    p.add_argument("--client")
    p.add_argument("--discord-channel")
    p.add_argument("--notify-target")
    p = command("remove")
    p.add_argument("--slug", required=True)
    p.add_argument("--archive-board", action="store_true")
    p = command("channel-prompt")
    p.add_argument("--slug", required=True)
    return parser


COMMANDS = {"list": cmd_list, "show": cmd_show, "add": cmd_add, "set": cmd_set,
            "remove": cmd_remove, "channel-prompt": cmd_channel_prompt}


def main(argv=None):
    args = build_parser().parse_args(argv)
    try:
        out = COMMANDS[args.command](hermes_home(args.hermes_home), args)
    except ProjectsError as error:
        print(f"projects.py: {error}".replace("\n", " "), file=sys.stderr)
        sys.exit(1)
    print(json.dumps(out))


if __name__ == "__main__":
    main()
