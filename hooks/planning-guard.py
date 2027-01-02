#!/usr/bin/env python3
"""Planning guard for the lead (the PM) of an issue-flow planning room (contract 12.6).

Registered as a Hermes shell hook on `pre_tool_call` of the PM profile, wire format as
hooks/readonly-guard.py:
  stdin  : one JSON object {hook_event_name, tool_name, tool_input, session_id, cwd, profile, extra}
  allow  : exit 0, no output
  block  : print {"action":"block","message":"..."} on stdout and exit 2

1. Only a room turn is checked: the `sessions` row of <profile home>/state.db whose id is the
   payload's session_id has source `bot_room`. Another source, no row, no session_id or no
   state.db: only `write_file` and `patch` below docs/specs/program/ are blocked (contract 12.32),
   and every other call exits 0 at once (the PM's normal work is not this guard's business). A
   database that cannot be read after 3 tries blocks.
2. In a room turn: execute_code, skill_manage, delegate_task, cronjob_manage, browser_exec and browser_cdp are
   blocked, and process_manage with the action write or submit (contract 12.193). So are the board
   tools that change something, and manage_connections with another action than status (contract 12.201).
3. Writes (write_file, patch, and every write the engine finds in a terminal command) must land
   in a planning folder (the `ideas` of <Hermes home>/issue-flow/projects.json that are not
   handed off) at idea.md, open-questions.md, docs/specs/**.{md,json,html,css,svg,png,jpg,jpeg,
   gif,webp}, docs/specs/render-spec.py or docs/specs/assets/mermaid.min.js, or under a scratch
   root ($TMPDIR, /tmp, /var/tmp). Nothing under .git/ and nothing in docs/specs/program/.
4. An .html or .svg written by write_file/patch has no <script, javascript: or on...= handler.
5. terminal commands go through the engine of readonly-guard.py (loaded from this directory)
   with the planning differences: git add/commit/mv/rm/restore/init in a planning folder; build,
   install and deploy tools blocked whatever their arguments; python only for render-spec.py.
Standard library only. Best effort, not a sandbox (see the contract).

`--interview` (contract 12.10, the profile if-interviewer): the rules above apply to every session
of the profile whatever its source (no state.db read), with one difference: the only writable plan
file is idea.md at the root of a planning folder, no directory may be made, python runs nothing, and
of the git extras only add and commit are allowed. The block message names the interview. A failure
to run the guard blocks in this mode as well. Without the flag nothing here changes.
"""

import glob
import importlib.util
import json
import os
import posixpath
import re
import sqlite3
import subprocess
import sys
import time
import urllib.parse

sys.dont_write_bytecode = True   # loading the engine must not leave hooks/__pycache__ behind

BLOCK_EXIT = 2
HERE = os.path.dirname(os.path.abspath(__file__))
PROFILE_HOME = os.path.dirname(HERE)
ENGINE_FILE = "readonly-guard.py"

ROOM_SOURCE = "bot_room"
DB_TRIES = 3
DB_PAUSE = 0.3
DB_BUSY_TIMEOUT = 2.0

BLOCKED_TOOLS = {
    "execute_code": "execute_code runs code this guard cannot inspect",
    "skill_manage": "skill_manage writes skill files",
    "delegate_task": "delegate_task starts another agent outside the room's rules",
    "cronjob_manage": "cronjob_manage schedules work outside the room",
    "cronjob": "cronjob schedules work outside the room",   # the old name of cronjob_manage
    "browser_exec": "browser_exec runs code this guard cannot inspect",
    "browser_cdp": "browser_cdp sends browser commands this guard cannot inspect",
}
PROCESS_TOOLS = {"process_manage", "process"}   # `process` is the old name
CONNECTION_TOOL = "manage_connections"
CHECKED_TOOLS = {"terminal", "write_file", "patch", CONNECTION_TOOL} | PROCESS_TOOLS
# Contract 12.201. Each `kanban_*` tool of Hermes is in one of these two sets. A test with the real Hermes checks it.
BOARD_TOOLS = {   # blocked: they change a board, and a change can start a worker
    "kanban_create", "kanban_unblock", "kanban_link", "kanban_complete", "kanban_block", "kanban_comment",
    "kanban_request_review", "kanban_request_changes", "kanban_attach", "kanban_attach_url", "kanban_schedule",
    "kanban_heartbeat",
}
BOARD_READ_TOOLS = {"kanban_list", "kanban_show", "kanban_attachments"}

PLAN_FILES = {"idea.md", "open-questions.md", "questions.json", "docs/specs/render-spec.py", "docs/specs/assets/mermaid.min.js"}
SPEC_SUFFIXES = {".md", ".json", ".html", ".css", ".svg", ".png", ".jpg", ".jpeg", ".gif", ".webp"}
MARKUP_SUFFIXES = {".html", ".svg"}
SCRIPT_IN_MARKUP = re.compile(r"<script|javascript:|\son[a-z]+\s*=", re.I)

BUILD_COMMANDS = {
    "npm", "npx", "pnpm", "yarn", "bun", "deno", "node", "pip", "pip3", "pipx", "uv", "uvx", "poetry",
    "pipenv", "cargo", "go", "make", "cmake", "docker", "podman", "composer", "gem", "bundle", "dotnet",
    "mvn", "gradle", "terraform", "cdk", "sls", "serverless", "amplify", "aws", "sam", "vercel",
    "netlify", "wrangler", "flyctl",
}
PYTHON = re.compile(r"^(python|pypy)(\d+(\.\d+)*)?$")
GIT_EXTRA = {"add", "commit", "mv", "rm", "restore", "init"}
GIT_ENV_KEYS = ("GIT_DIR", "GIT_WORK_TREE", "GIT_INDEX_FILE", "GIT_OBJECT_DIRECTORY", "GIT_COMMON_DIR",
                "GIT_CONFIG", "GIT_CONFIG_GLOBAL", "GIT_CONFIG_SYSTEM", "GIT_CONFIG_COUNT",
                "GIT_EXEC_PATH", "GIT_TEMPLATE_DIR", "GIT_CEILING_DIRECTORIES")
# words that would point git (or its config) somewhere else: GIT_*=..., HOME=..., XDG_CONFIG_HOME=...
ENV_WORD = re.compile(r"^(GIT_[A-Za-z0-9_]*|HOME|XDG_CONFIG_HOME|CDPATH)(\+?=|$)")
PATTERN_CHARS = "*?["

MESSAGE = ("issue-flow planning guard: %s. A planning room writes the plan only (idea.md, "
           "open-questions.md, docs/specs/). It never builds: no code, no working prototype, no "
           "scaffold, no repository, no install, no deploy. Describe the behaviour in the spec; a "
           "mockup is static HTML and CSS with no script. Building starts after the hand-off.")
INTERVIEW_FLAG = "--interview"
# The copy of the main plan that `idea hand-off` puts into each project (contract 12.32).
COPY_BELOW = re.compile(r"(^|/)docs/specs/program(/|$)")
COPY_DIR = "docs/specs/program"
# The options of git that take the next word as their value: (short, long). `--pathspec-from-file` is
# one for each subcommand. A missing one hides that `git add -p -U 3` has no operand.
GIT_VALUES = {
    "add": ("U", ("chmod", "unified", "inter-hunk-context")),
    "commit": ("mFCctU", ("message", "file", "reuse-message", "reedit-message", "template", "author", "date",
                          "fixup", "squash", "trailer", "cleanup", "unified", "inter-hunk-context")),
    "restore": ("sU", ("source", "conflict", "unified", "inter-hunk-context")),
}
GIT_TIMEOUT = 3
COPY_REASON = "docs/specs/program/ is a read-only copy of the main plan; change the plan with idea amend"
INTERVIEW_PLAN_FILES = {"idea.md"}
INTERVIEW_GIT = {"add", "commit"}
INTERVIEW_MESSAGE = ("issue-flow planning guard: %s. An interview writes idea.md only. It never plans and "
                     "never builds.")


class DbError(Exception):
    pass


# --------------------------------------------------------------------------- 1. room turn

def session_source(profile_home, session_id):
    """`source` of the session row, or None (no state.db, no row). Raises DbError."""
    path = os.path.join(profile_home, "state.db")
    if not os.path.exists(path):
        return None
    uri = "file:%s?mode=ro" % urllib.parse.quote(path)
    last = None
    for attempt in range(DB_TRIES):
        if attempt:
            time.sleep(DB_PAUSE)
        try:
            con = sqlite3.connect(uri, uri=True, timeout=DB_BUSY_TIMEOUT)
            try:
                con.execute("PRAGMA busy_timeout = %d" % int(DB_BUSY_TIMEOUT * 1000))
                row = con.execute("SELECT source FROM sessions WHERE id = ?", (session_id,)).fetchone()
            finally:
                con.close()
            return None if row is None else row[0]
        except sqlite3.Error as exc:
            last = exc
    raise DbError("%s: %s" % (type(last).__name__, last))


# --------------------------------------------------------------------------- 3. planning folders

def hermes_home_of(profile_home):
    """Two levels above a profile home under profiles/; a profile home elsewhere is the Hermes home."""
    parent = os.path.dirname(profile_home)
    if os.path.basename(parent) == "profiles":
        return os.path.dirname(parent)
    return profile_home


def planning_folders(hermes_home):
    """Resolved paths of the ideas that are not handed off. No registry (or an unreadable one): []."""
    try:
        with open(os.path.join(hermes_home, "issue-flow", "projects.json"), encoding="utf-8") as fh:
            data = json.load(fh)
    except Exception:
        return []
    ideas = data.get("ideas") if isinstance(data, dict) else None
    out = []
    for idea in ideas if isinstance(ideas, list) else []:
        if not isinstance(idea, dict) or idea.get("status") == "handed-off":
            continue
        path = idea.get("path")
        if not isinstance(path, str) or not path.startswith("/"):
            continue
        p = os.path.realpath(path)
        if p != "/" and p not in out:
            out.append(p)
    return out


# --------------------------------------------------------------------------- engine

def load_engine():
    path = os.path.join(HERE, ENGINE_FILE)
    if not os.path.isfile(path):
        return None
    spec = importlib.util.spec_from_file_location("issue_flow_guard_engine", path)
    mod = importlib.util.module_from_spec(spec)
    dwb, sys.dont_write_bytecode = sys.dont_write_bytecode, True
    try:
        spec.loader.exec_module(mod)
    finally:
        sys.dont_write_bytecode = dwb
    return mod


def norm_name(cmd):
    """`pip3.11` -> `pip`, `node18` -> `node`: a version suffix does not hide a program."""
    m = re.match(r"^(.*?[A-Za-z_-])[\d.]+$", cmd)
    return m.group(1) if m else cmd


def strip_opts_table():
    """Wrapper option tables for the strict view: name -> (flags, options with a value, refused)."""
    return {
        "env": ({"-i", "--ignore-environment", "-0", "--null", "-v", "--debug", "-"}, {"-u", "--unset"},
                {"-S", "--split-string", "-C", "--chdir"}),
        "sudo": ({"-E", "-H", "-n", "-k", "-K", "-b", "-P", "-S", "-A", "-B", "-N", "--preserve-env",
                  "--set-home", "--non-interactive", "--background", "--stdin", "--askpass", "--bell",
                  "--preserve-groups", "--reset-timestamp", "--remove-timestamp"},
                 {"-u", "-g", "-h", "-p", "-r", "-t", "-T", "-U", "-C", "--user", "--group", "--host",
                  "--prompt", "--role", "--type", "--command-timeout", "--other-user", "--close-from"},
                 {"-s", "-i", "-D", "-R", "-e", "-l", "-v", "--shell", "--login", "--chdir", "--chroot",
                  "--edit", "--list", "--validate"}),
        "doas": ({"-n"}, {"-u"}, {"-s", "-C", "-L"}),
        "command": ({"-p"}, set(), set()),
        "builtin": (set(), set(), set()),
        "exec": ({"-c", "-l"}, {"-a"}, set()),
        "nohup": (set(), set(), set()),
        "setsid": ({"-c", "-f", "-w", "--ctty", "--fork", "--wait"}, set(), set()),
        "unbuffer": ({"-p"}, set(), set()),
        "time": ({"-p", "-v", "-a", "-q", "--portability", "--verbose", "--append", "--quiet"},
                 {"-f", "--format", "-o", "--output"}, set()),
        "chronic": ({"-e", "-v"}, set(), set()),
        "nice": (set(), {"-n", "--adjustment"}, set()),
        "ionice": ({"-t", "--ignore"}, {"-c", "-n", "--class", "--classdata"}, {"-p", "-P", "-u", "--pid",
                                                                              "--pgid", "--uid"}),
        "stdbuf": (set(), {"-i", "-o", "-e", "--input", "--output", "--error"}, set()),
        "timeout": ({"--foreground", "--preserve-status", "-v", "--verbose"},
                    {"-s", "-k", "--signal", "--kill-after"}, set()),
        "taskset": ({"-a", "--all-tasks", "-c", "--cpu-list"}, set(), {"-p", "--pid"}),
        "chrt": ({"-a", "-b", "-d", "-f", "-i", "-o", "-r", "-R", "-v", "-m", "--all-tasks", "--batch",
                  "--deadline", "--fifo", "--idle", "--other", "--rr", "--reset-on-fork", "--verbose", "--max"},
                 {"-T", "-P", "-D", "--sched-runtime", "--sched-period", "--sched-deadline"}, {"-p", "--pid"}),
        "xargs": ({"-0", "-r", "-t", "-p", "-x", "-o", "-i", "-e", "-l", "--null", "--no-run-if-empty",
                   "--verbose", "--interactive", "--exit", "--open-tty"},
                  {"-I", "-n", "-P", "-d", "-a", "-E", "-s", "-L", "--max-args", "--max-procs", "--delimiter",
                   "--arg-file", "--eof", "--max-chars", "--max-lines", "--replace", "--process-slot-var"},
                  set()),
        "flock": ({"-s", "-x", "-u", "-n", "-o", "-F", "-e", "--shared", "--exclusive", "--unlock", "--nonblock",
                   "--close", "--no-fork", "--verbose"},
                  {"-w", "-E", "--timeout", "--wait", "--conflict-exit-code"}, set()),
    }


def make_guard_class(E):
    """The planning guard: the read-only engine with the differences of contract 12.6, rule 6."""
    WRAPS = strip_opts_table()
    POSITIONALS = {"timeout": 1, "taskset": 1, "chrt": 1}

    class PlanningGuard(E.Guard):
        def __init__(self, cwd, scratch_roots, environ, folders, interview=False):
            E.Guard.__init__(self, cwd, scratch_roots, None, environ)
            self.interview = interview
            self.under_xargs = False   # git gets more operands from stdin
            self.folders = sorted(folders, key=len, reverse=True)   # innermost folder decides

        # ------------------------------------------------------------ rule 4: write targets
        def folder_of(self, p):
            for f in self.folders:
                if p == f or E.inside(p, f):
                    return f
            return None

        def plan_target(self, p, what, directory=False):
            """None when p may be written, else the reason."""
            if not self.interview and COPY_BELOW.search(p):
                return "%s: %s" % (what, COPY_REASON)
            f = self.folder_of(p)
            if f is None:
                if self.in_scratch(p):
                    return None
                if not self.folders:
                    return "%s: %s is not in a planning folder (no planning idea is registered)" % (what, p)
                return "%s: %s is outside the planning folder" % (what, p)
            rel = "." if p == f else posixpath.relpath(p, f)
            if ".git" in rel.split("/"):
                return "%s: %s is under .git/ (git writes there itself; nothing else does)" % (what, p)
            if self.interview:
                if directory:
                    return "%s: an interview makes no directory (%s)" % (what, rel)
                if os.path.isdir(p):
                    return "%s: %s is a directory; name the file" % (what, p)
                if rel not in INTERVIEW_PLAN_FILES:
                    return "%s: %s may not be written (an interview writes idea.md only)" % (what, rel)
                try:
                    if os.path.isfile(p) and os.stat(p).st_nlink > 1:
                        return "%s: %s has other hard links outside this path" % (what, p)
                except OSError:
                    pass
                return None
            if directory:
                if rel in (".", "docs", "docs/specs") or rel.startswith("docs/specs/"):
                    return None
                return "%s: the directory %s is not on the way to docs/specs/" % (what, rel)
            if os.path.isdir(p):
                return "%s: %s is a directory; name the file" % (what, p)
            ok = rel in PLAN_FILES or (rel.startswith("docs/specs/")
                                       and posixpath.splitext(rel)[1].lower() in SPEC_SUFFIXES)
            if not ok:
                return ("%s: %s may not be written (only idea.md, open-questions.md and docs/specs/ files "
                        "of type %s)" % (what, rel, ", ".join(sorted(SPEC_SUFFIXES))))
            try:
                if os.path.isfile(p) and os.stat(p).st_nlink > 1:
                    return "%s: %s has other hard links outside this path" % (what, p)
            except OSError:
                pass
            return None

        def need_scratch(self, word, st, what):
            t = word.lit() if isinstance(word, E.Word) else word
            if t in E.SAFE_DEVICES or re.match(r"^/dev/fd/\d+$", t):
                return
            if any(c in t for c in PATTERN_CHARS):
                raise E.Block("%s: the target %r is a pattern; name one file" % (what, t))
            p = self.resolve(word, st)
            if p is None:
                raise E.Block("%s: cannot tell where %r points; use a literal absolute path" % (what, t))
            reason = self.plan_target(p, what, directory=what in ("mkdir", "rmdir"))
            if reason:
                raise E.Block(reason)

        # ------------------------------------------------------------ shell structure
        def analyze_text(self, text, st, depth=0):
            if depth > E.MAX_DEPTH:
                raise E.Block("shell nesting too deep to inspect")
            toks = E.tokenize(text)
            items = []
            cur, waiting, prev, pd, cur_pd = E.Segment(), None, None, 0, 0
            for k, t in enumerate(toks):
                if isinstance(t, E.Word):
                    if waiting is not None:
                        waiting.target = t
                        waiting = None
                    else:
                        if not cur.words and not cur.redirs:
                            cur_pd = pd
                        cur.words.append(t)
                elif isinstance(t, E.Redir):
                    if not cur.words and not cur.redirs:
                        cur_pd = pd
                    cur.redirs.append(t)
                    waiting = None if t.heredoc is not None else t
                else:
                    waiting = None
                    if t == ")" and k >= 2 and toks[k - 1] == "(" and isinstance(toks[k - 2], E.Word):
                        raise E.Block("a shell function definition can rename a command; not in a planning room")
                    if cur.words or cur.redirs:
                        items.append((cur, prev, t, cur_pd))
                        cur = E.Segment()
                    if t == "(":
                        pd += 1
                    elif t == ")":
                        pd -= 1
                    prev = t
            if cur.words or cur.redirs:
                items.append((cur, prev, None, cur_pd))
            for seg, before_op, after_op, spd in items:
                if seg.words and seg.words[0].lit() == "function":
                    raise E.Block("a shell function definition can rename a command; not in a planning room")
                before = st.cwd
                self.analyze_seg(seg, st, depth)
                if st.cwd != before and not self.trusted_cd(seg, before_op, after_op, spd, st):
                    st.cwd = None   # a cd in a subshell, a pipeline or a condition: the directory is unknown

        def trusted_cd(self, seg, before_op, after_op, spd, st):
            if spd != 0 or before_op not in (None, ";", "\n") or after_op not in (None, ";", "\n", "&&"):
                return False
            if seg.redirs or len(seg.words) != 2 or seg.words[0].lit() != "cd" or seg.words[0].quoted:
                return False
            if st.cwd is None or not os.path.isdir(st.cwd):
                return False
            target = self.expand(seg.words[1].text, st) or ""
            if not target.startswith(("/", "~")) and ("CDPATH" in st.vars or self.environ.get("CDPATH")):
                return False
            return True

        def analyze_seg(self, seg, st, depth):
            for w in seg.words:
                for cand in (w.lit(), self.expand(w.text, st) or ""):
                    if ENV_WORD.match(cand):
                        raise E.Block("%r: setting GIT_*, HOME, XDG_CONFIG_HOME or CDPATH can point git or cd "
                                      "elsewhere; not in a planning room" % w.lit())
            return E.Guard.analyze_seg(self, seg, st, depth)

        # ------------------------------------------------------------ wrappers, strict view
        def run_argv(self, words, st, depth, seg=None, xargs=False):
            rest, xa = self.strict_strip(words, st)
            if rest is not None and len(rest) < len(words):
                # the engine strips wrappers leniently; analyse the command a strict parse finds too
                self.under_xargs = xargs or xa
                E.Guard.run_argv(self, rest, st.copy(), depth + 1, seg, xargs or xa)
            self.under_xargs = xargs
            return E.Guard.run_argv(self, words, st, depth, seg, xargs)

        def strict_strip(self, words, st):
            """(the command a wrapper chain runs, xargs seen) or (None, _) when nothing runs or the
            head is computed (the engine decides those). Raises Block on an option it cannot read."""
            xa = False
            words = list(words)
            while words:
                head = words[0]
                if E.UNKNOWN in head.text or (head.text.startswith("$") and not head.quoted):
                    exp = self.expand(head.text, st)
                    if exp is None:
                        return None, xa
                    words = [E.Word(exp, [], True)] + words[1:]
                name = posixpath.basename(words[0].lit())
                if name not in WRAPS:
                    return words, xa
                flags, vals, refused = WRAPS[name]
                xa = xa or name == "xargs"
                i = 1
                while i < len(words):
                    t = words[i].lit()
                    if t == "--":
                        i += 1
                        break
                    if name in ("env", "sudo") and E.ASSIGN.match(t):
                        i += 1
                        continue
                    if name == "nice" and re.match(r"^-\d+$", t):
                        i += 1
                        continue
                    if not t.startswith("-") or t == "-" and name != "env":
                        break
                    opt, eq, val = t.partition("=") if t.startswith("--") else (t, "", "")
                    if name == "command" and opt in ("-v", "-V"):
                        return None, xa
                    if opt in refused or (not t.startswith("--") and len(t) > 2
                                          and any("-" + c in refused for c in t[1:2])):
                        raise E.Block("%s %s: cannot follow which command runs where; not in a planning room"
                                      % (name, t))
                    if opt in flags and not eq:
                        i += 1
                        continue
                    if opt in vals:
                        value = val if eq else (words[i + 1].lit() if i + 1 < len(words) else "")
                        if name == "time" and opt in ("-o", "--output"):
                            self.need_scratch(E.Word(value, [], True), st, "time -o")
                        i += 1 if eq else 2
                        continue
                    if not t.startswith("--") and len(t) > 2:
                        # a cluster such as -iv, -n10, -oL, -I{}, -cuser
                        letter = "-" + t[1]
                        if letter in vals:
                            if name == "time" and letter == "-o":
                                self.need_scratch(E.Word(t[2:], [], True), st, "time -o")
                            i += 1
                            continue
                        if all("-" + c in flags for c in t[1:]):
                            i += 1
                            continue
                        if name == "xargs" and letter in ("-i", "-e", "-l"):
                            i += 1
                            continue
                    raise E.Block("%s %s: an option this guard cannot read; cannot tell which command runs"
                                  % (name, t))
                for _ in range(POSITIONALS.get(name, 0)):
                    i += 1
                if name == "flock":
                    if i < len(words) and not re.match(r"^\d+$", words[i].lit()):
                        self.need_scratch(words[i], st, "flock lock file")
                    i += 1
                    if i < len(words) and words[i].lit() in ("-c", "--command"):
                        return None, xa   # the engine analyses the command text
                words = words[i:]
            return None, xa

        # ------------------------------------------------------------ commands
        def check_command(self, cmd, words, st, seg):
            head = words[0].lit()
            if any(c in head for c in PATTERN_CHARS) or ("{" in head and ("," in head or ".." in head)):
                raise E.Block("the command name %r is a pattern; cannot tell which program runs" % head)
            if cmd in BUILD_COMMANDS or norm_name(cmd) in BUILD_COMMANDS:
                raise E.Block("%s is blocked whatever its arguments: a planning room never builds, installs "
                              "or deploys" % cmd)
            args = words[1:]
            argt = [a.lit() for a in args]
            if cmd == "enable" or (cmd == "hash" and any(a.startswith("-") and "p" in a for a in argt)) or \
                    (cmd == "alias" and any("=" in a for a in argt)):
                raise E.Block("%s can rename a command; not in a planning room" % cmd)
            if cmd == "find" and any(a in ("-execdir", "-okdir") for a in argt):
                raise E.Block("find -execdir runs a command in directories this guard cannot follow")
            if self.interview and PYTHON.match(cmd):
                raise E.Block("%s is blocked in an interview: it runs nothing" % cmd)
            if PYTHON.match(cmd):
                self.check_python(cmd, args, st)
            if cmd in ("cp", "mv", "ln", "install", "rsync"):
                self.check_tree_copy(cmd, args, st)

        def check_python(self, cmd, args, st):
            i, script = 0, None
            while i < len(args):
                t = args[i].lit()
                if t in ("-W", "-X"):
                    i += 2
                    continue
                if re.match(r"^-[WX].", t) or re.match(r"^-[BEIOSbqsuv]+$", t):
                    i += 1
                    continue
                if t.startswith("-"):
                    raise E.Block("%s %s: python runs only docs/specs/render-spec.py of a planning folder" % (cmd, t))
                script = args[i]
                break
            if script is None:
                raise E.Block("%s without docs/specs/render-spec.py: python runs only that script of a planning "
                              "folder (no inline code, no stdin)" % cmd)
            p = self.resolve(script, st)
            allowed = {posixpath.join(f, "docs/specs/render-spec.py") for f in self.folders}
            if p is None or p not in allowed:
                raise E.Block("%s %s: python runs only docs/specs/render-spec.py of a planning folder"
                              % (cmd, script.lit()))

        def check_tree_copy(self, cmd, args, st):
            """A directory copied, moved or linked into a planning folder brings files of any name."""
            if cmd == "mv":
                sv, lv = E.ALL_WRITERS["mv"]
            else:
                sv, lv = E.DEST_WRITERS[cmd], ("target-directory", "suffix")
            fl, vals, pos = E.split_opts(args, sv, lv)
            targets = vals.get("t", []) + vals.get("target-directory", [])
            sources = list(pos)
            if not targets and pos:
                targets, sources = [pos[-1]], pos[:-1]
            into = False
            for w in targets:
                p = self.resolve(w, st)
                if p is None or self.folder_of(p):
                    into = True
            if not into:
                return
            if cmd == "rsync" or {"r", "R", "a", "recursive", "archive"} & fl:
                raise E.Block("%s: a recursive copy into a planning folder; copy single files" % cmd)
            for w in sources:
                p = self.resolve(w, st)
                if p is None or any(c in w.lit() for c in PATTERN_CHARS) or os.path.isdir(p):
                    raise E.Block("%s: %s is a directory or a pattern; into a planning folder only single "
                                  "named files go" % (cmd, w.lit()))

        # ------------------------------------------------------------ git
        def git_allows(self, global_opts, sub, rest, st):
            if sub not in GIT_EXTRA:
                return False
            if self.interview and sub not in INTERVIEW_GIT:
                raise E.Block("git %s is not allowed in an interview (only add and commit in a planning folder)" % sub)
            for k in GIT_ENV_KEYS:
                if self.environ.get(k):
                    raise E.Block("git %s: %s is set in the environment" % (sub, k))
            d = st.cwd
            i, g = 0, [w.lit() for w in global_opts]
            while i < len(g):
                t = g[i]
                if t == "-C" and i + 1 < len(g):
                    d = None if d is None else self.resolve(global_opts[i + 1], st.below(d))
                    i += 2
                elif t == "-c" or (t.startswith("-c") and not t.startswith("--")):
                    kv = g[i + 1] if t == "-c" and i + 1 < len(g) else t[2:]
                    if kv.split("=", 1)[0].lower() not in ("user.name", "user.email"):
                        raise E.Block("git -c %s with git %s; only user.name and user.email may be set"
                                      % (kv.split("=", 1)[0], sub))
                    i += 2 if t == "-c" else 1
                elif t in ("--no-pager", "-P", "--no-optional-locks"):
                    i += 1
                else:
                    raise E.Block("git %s with git %s is not allowed in a planning room" % (t, sub))
            if d is None:
                raise E.Block("git %s: cannot tell which directory it runs in; `cd <planning folder> && git ...`"
                              % sub)
            rt = [w.lit() for w in rest]
            if sub == "init":
                pos, j = [], 0
                while j < len(rt):
                    t = rt[j]
                    if t in ("-q", "--quiet"):
                        j += 1
                    elif t in ("-b", "--initial-branch"):
                        j += 2
                    elif t.startswith("--initial-branch=") or (t.startswith("-b") and len(t) > 2):
                        j += 1
                    elif t.startswith("-"):
                        raise E.Block("git init %s is not allowed in a planning room" % t)
                    else:
                        pos.append(rest[j])
                        j += 1
                if len(pos) > 1:
                    raise E.Block("git init with more than one directory")
                target = self.resolve(pos[0], st.below(d)) if pos else d
                if target not in self.folders:
                    raise E.Block("git init runs only in a planning folder (no new repository)")
                return True
            root = self.repo_root(d)
            if root is None or root not in self.folders:
                raise E.Block("git %s runs only in the repository of a planning folder (here: %s)"
                              % (sub, root or d))
            if not self.interview and self.git_touches_copy(sub, rest, st.below(d), root):
                raise E.Block("git %s: %s" % (sub, COPY_REASON))
            if sub == "mv":
                gst = st.below(d)
                fl, vals, pos = E.split_opts(rest, (), ())
                for w in pos:
                    self.need_scratch(w, gst, "git mv")
            return True

        def git_touches_copy(self, sub, rest, st, root):
            """True when `git <sub>` can change docs/specs/program/ in the worktree or the index (contract 12.32).

            An operand at or below the copy always counts. An operand that holds it, or that cannot be read,
            counts only when there is a copy, so that `git add -A` works in a folder without one.
            """
            operands, whole, tree = self.git_operands(sub, rest, st)
            for word in operands:
                for path, partial in self.pathspec_paths(word, st, root):
                    if path is None:
                        whole = True
                    elif COPY_BELOW.search(path):
                        return True
                    else:
                        copy = posixpath.join(root, COPY_DIR) + "/"
                        whole = whole or copy.startswith(path if partial else path.rstrip("/") + "/")
            return whole and self.has_copy(root, tree)

        def git_operands(self, sub, rest, st):
            """(operand words, True when the command takes the whole tree, the tree that `restore` reads).

            An operand None is one that cannot be read. The tree is None for the index.
            """
            short_values, long_values = GIT_VALUES.get(sub, ("", ()))
            long_values += ("pathspec-from-file",)
            operands, flags, source = [None] if self.under_xargs else [], set(), None
            i = 0
            while i < len(rest):
                word, i = rest[i], i + 1
                text = self.expand(word.text, st)
                if text is None or (text != word.lit() and re.search(r"\s", text)):
                    operands.append(None)   # the shell can make options and paths of it
                elif text in ("--", "--end-of-options"):
                    operands.extend(rest[i:])
                    break
                elif text.startswith("--"):
                    name, eq, value = text[2:].partition("=")
                    # git takes each unique start of a long option
                    full = next((o for o in long_values if o.startswith(name)), None)
                    if full and not eq:
                        value, i = self.expand(rest[i].text, st) if i < len(rest) else None, i + 1
                    if full == "source":
                        source = value or E.UNKNOWN
                    flags.update([full] if full else [o for o in ("all", "patch", "interactive", "staged")
                                                      if o.startswith(name)])
                elif text.startswith("-") and len(text) > 1:
                    for k, letter in enumerate(text[1:], 2):
                        if letter in short_values:
                            value = text[k:]
                            if not value:
                                value, i = self.expand(rest[i].text, st) if i < len(rest) else None, i + 1
                            if letter == "s":
                                source = value or E.UNKNOWN
                            break
                        if sub == "commit" and letter in "Su":   # the rest is the value of -S or -u
                            break
                        flags.add(letter)
                else:
                    operands.append(word)
            # A plain `git commit` records the index and does not change it.
            wide = sub != "commit" or bool(flags & {"a", "all", "p", "patch", "interactive"})
            whole = "pathspec-from-file" in flags or (wide and not operands)
            return operands, whole, source or ("HEAD" if sub == "restore" and flags & {"S", "staged"} else None)

        def pathspec_paths(self, word, st, root):
            """[(absolute path, True when it is only the start of the names)] of an operand; path None: unknown."""
            unknown = [(None, False)]
            text = None if word is None else self.expand(word.text, st)
            if not text or "{}" in text or ("{" in text and ("," in text or ".." in text)):
                return unknown
            base = st.cwd
            if text.startswith(":"):
                if not text.startswith(":/") or text[2:3] in ("!", "^", ":", "("):
                    return unknown   # other pathspec magic
                base, text = root, text[2:]
            elif text.startswith("~"):
                return [(self.resolve(word, st), False)]
            full = posixpath.join(base, text)
            at = re.search(r"[*?\[\\]", full)
            if at is None:
                return [(posixpath.normpath(full), False), (E.real(full), False)]
            found = [] if word.quoted or base != st.cwd else glob.glob(full, recursive=True)
            if found:   # the shell gives git these names
                return [(p, False) for name in found for p in (posixpath.normpath(name), E.real(name))]
            head, start = posixpath.split(full[:at.start()])
            head = posixpath.normpath(head)
            return [(head, False)] if COPY_BELOW.search(head) else [(head.rstrip("/") + "/" + start, True)]

        def has_copy(self, root, tree):
            """True when the worktree, the index or the tree has docs/specs/program. A failure of git counts as yes."""
            if os.path.lexists(os.path.join(root, COPY_DIR)):
                return True
            reads = [["ls-files", "--", COPY_DIR]]
            if tree is not None:
                if E.UNKNOWN in tree or tree.startswith("-"):
                    return True
                reads.append(["ls-tree", "--name-only", tree, "--", COPY_DIR])
            for args in reads:
                try:
                    r = subprocess.run(["git", "-c", "core.fsmonitor=false", *args], cwd=root, env=dict(self.environ),
                                       stdin=subprocess.DEVNULL, capture_output=True, timeout=GIT_TIMEOUT)
                except (OSError, subprocess.SubprocessError):
                    return True
                if r.returncode or r.stdout:
                    return True
            return False

        @staticmethod
        def repo_root(d):
            p = d
            while True:
                g = os.path.join(p, ".git")
                if os.path.lexists(g):
                    return p if os.path.isdir(g) and not os.path.islink(g) else None
                parent = os.path.dirname(p)
                if parent == p:
                    return None
                p = parent

    return PlanningGuard


# --------------------------------------------------------------------------- evaluate

def markup_text_problem(texts):
    for text in texts:
        m = SCRIPT_IN_MARKUP.search(text)
        if m:
            return m.group(0).strip()
    return None


def added_lines(body):
    return [line[1:] for line in body.splitlines() if line.startswith("+") and not line.startswith("+++")]


def room_rules(payload, environ, roots, profile_home, interview=False):
    tool = payload.get("tool_name")
    if not isinstance(tool, str) or not tool:
        return "hook input has no tool_name"
    if tool in BLOCKED_TOOLS:
        return "%s is blocked in a planning room: %s" % (tool, BLOCKED_TOOLS[tool])
    if tool in BOARD_TOOLS:
        return "%s changes a board, and a planning room starts no work" % tool
    if tool not in CHECKED_TOOLS:
        return None
    args = payload.get("tool_input")
    if not isinstance(args, dict):
        return "tool_input missing or not an object for %s" % tool
    E = load_engine()
    if E is None:
        return "the guard engine %s is missing beside planning-guard.py" % ENGINE_FILE
    if tool in PROCESS_TOOLS:
        return E.process_input(tool, args)
    if tool == CONNECTION_TOOL:
        return E.connection_change(args)
    folders = planning_folders(hermes_home_of(profile_home))
    cwd = payload.get("cwd")
    cwd = E.real(cwd) if isinstance(cwd, str) and cwd.startswith("/") else None
    start = cwd
    wd = args.get("workdir")
    if tool == "terminal" and isinstance(wd, str) and wd:
        start = E.real(wd) if wd.startswith("/") else (E.real(posixpath.join(cwd, wd)) if cwd else None)
    rts = E.scratch_roots(environ) if roots is None else list(roots)
    g = make_guard_class(E)(start, rts, environ, folders, interview)
    try:
        if tool in ("write_file", "patch"):
            paths = E.patch_paths(args)
            if not paths:
                return "%s without a path that can be checked" % tool
            st = E.State(start)
            markup = False
            for p in paths:
                w = E.Word(p.replace("$", E.DOLLAR), [], True)   # a tool path is literal
                g.need_scratch(w, st, tool)
                resolved = g.resolve(w, st) or ""
                for q in (p, resolved):
                    if posixpath.splitext(q)[1].lower() in MARKUP_SUFFIXES:
                        markup = True
            if markup:
                texts = []
                for key in ("content", "new_string"):
                    v = args.get(key)
                    if isinstance(v, str):
                        texts.append(" " + v)
                    elif v is not None:
                        return "%s: %s is not text" % (tool, key)
                body = args.get("patch")
                if isinstance(body, str):
                    texts.extend(" " + line for line in added_lines(body))
                if tool == "write_file" and not isinstance(args.get("content"), str):
                    return "write_file of an .html or .svg file without text content"
                bad = markup_text_problem(texts)
                if bad:
                    return ("%s: an .html or .svg file may not contain %r (no <script, no javascript:, no "
                            "on...= event handler)" % (tool, bad))
            return None
        cmd = args.get("command")
        if not isinstance(cmd, str):
            return "terminal call without a command string"
        g.analyze_text(cmd, E.State(start))
        return None
    except E.Block as exc:
        return str(exc)
    except RecursionError:
        return "command too deeply nested to inspect"


def copy_rule(payload):
    """COPY_REASON for a `write_file` or `patch` below docs/specs/program/ outside a room turn, else None.

    Every other call is allowed. An error allows the call too: the PM's normal work must not stop here.
    """
    args = payload.get("tool_input")
    if payload.get("tool_name") not in ("write_file", "patch") or not isinstance(args, dict):
        return None
    try:
        engine = load_engine()
        cwd = payload.get("cwd")
        for path in engine.patch_paths(args) if engine else []:
            full = os.path.join(cwd if isinstance(cwd, str) else "", os.path.expanduser(path))
            if COPY_BELOW.search(posixpath.normpath(full)) or COPY_BELOW.search(os.path.realpath(full)):
                return COPY_REASON
    except Exception:
        pass
    return None


def evaluate(payload, environ=None, roots=None, profile_home=None, interview=False):
    """None to allow, else the block reason. interview: every session is checked (contract 12.10)."""
    environ = os.environ if environ is None else environ
    profile_home = PROFILE_HOME if profile_home is None else profile_home
    if not isinstance(payload, dict):
        return "hook input is not a JSON object"
    if interview:
        try:
            return room_rules(payload, environ, roots, profile_home, True)
        except Exception as exc:  # fail closed
            return "guard error (%s: %s)" % (type(exc).__name__, exc)
    sid = payload.get("session_id")
    if not isinstance(sid, str) or not sid:
        return copy_rule(payload)
    try:
        source = session_source(profile_home, sid)
    except DbError as exc:
        return ("the session database %s cannot be read (%s), so this guard cannot tell whether this is a "
                "planning room turn" % (os.path.join(profile_home, "state.db"), exc))
    except Exception as exc:
        return "guard error reading the session database (%s: %s)" % (type(exc).__name__, exc)
    if source != ROOM_SOURCE:
        return copy_rule(payload)
    try:
        return room_rules(payload, environ, roots, profile_home)
    except Exception as exc:  # fail closed inside a room turn
        return "guard error (%s: %s)" % (type(exc).__name__, exc)


def main(argv=None):
    interview = INTERVIEW_FLAG in (sys.argv[1:] if argv is None else argv)
    try:
        payload = json.loads(sys.stdin.read())
    except Exception as exc:
        reason = "unreadable hook input (%s)" % type(exc).__name__
    else:
        try:
            reason = evaluate(payload, interview=interview)
        except Exception as exc:  # interview mode fails closed on any error
            if not interview:
                raise
            reason = "guard error (%s: %s)" % (type(exc).__name__, exc)
    if reason is None:
        return 0
    # Outside a room the text about planning rooms would be wrong.
    message = reason if reason == COPY_REASON else (INTERVIEW_MESSAGE if interview else MESSAGE) % reason
    sys.stdout.write(json.dumps({"action": "block", "message": message}) + "\n")
    sys.stderr.write(message + "\n")
    return BLOCK_EXIT


if __name__ == "__main__":
    sys.exit(main())
