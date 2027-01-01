#!/usr/bin/env python3
"""Read-only guard for the issue-flow checker profile (design section 4.4).

Registered as a Hermes *shell hook* on `pre_tool_call` (agent/shell_hooks.py):
  stdin  : one JSON object {hook_event_name, tool_name, tool_input, session_id, cwd, profile, extra}
  allow  : exit 0, no output
  block  : print {"action":"block","message":"..."} on stdout and exit 2 (Hermes honours either)
  failure: any input this script cannot parse, and any internal error, blocks (exit 2). Register the
           hook with `fail_closed: true` so a crash (exit 1) or a timeout blocks too.

Policy. The checker may read the worktree and run tests. It may write only inside a scratch
directory outside the worktree (`mktemp -d`, `$TMPDIR`, /tmp, /var/tmp). Blocked:
  * execute_code, skill_manage, delegate_task, cronjob_manage, and write_file/patch targets outside scratch;
  * browser_exec and browser_cdp, but not for if-verifier and if-explorer (contract 12.193);
  * process_manage with the action write or submit, and an interpreter that reads its program from stdin;
  * manage_connections with another action than status (contract 12.201). The Kanban tools stay open;
  * shell redirections and file-writing commands (rm, mv, cp, tee, sed -i, dd of=, tar x, ...)
    whose target is not provably inside scratch;
  * git: only an allowlist of read-only sub-commands (status, diff, log, show, ...) passes;
    commit, push, merge, rebase, reset, checkout, switch, restore, worktree add/remove, ... are denied;
  * gh/tea: only read verbs (view, list, diff, status, checks, watch) pass; `gh api`/`tea api`
    must be GET with no body fields;
  * curl/wget with a body or a non-GET method, and the PM's own forge/card scripts;
  * the `hermes` CLI: only `--version`, `version`, `... --help|-h` and
    `hermes kanban [--board B] show|list|runs` pass. A read-only role writes to the board only through
    its Kanban tools (kanban_comment, kanban_complete, kanban_block, ...), never through the CLI;
  * direct board/forge access that skips the CLIs: sqlite3, `python -m hermes...`, inline python
    that imports hermes_cli/sqlite3/urllib/requests/socket, ssh/nc/socat, kill, wrappers that run
    another command (flock, watch, parallel, su, busybox, ...).
When the working directory is not inside a git worktree (a Kanban scratch workspace, see
`evaluate`), writes are allowed only under the scratch roots, plus the card's own workspace when the
hook input identifies it (`task_workspace`).
The hook is not the shell of the command (contract 12.149). `$TMPDIR` is the directory of the card
(`card_tmpdir`), except in a call that goes into the background (`in_background`, contract 12.157).
A call with an `&` at its end can run in both ways, so both must pass (`background_readings`, contract 12.162).
`$PWD` is the directory that the guard follows, and `$OLDPWD` is unknown. A command may not leave
`TMPDIR` of its shell outside the scratch directory (`check_tmpdir`).
Best effort, not a sandbox: it cannot see what a test script or `python file.py` does, and it
treats inline interpreter code (`python -c ...`) heuristically. See docs in the module bottom.
"""

import json
import math
import os
import posixpath
import re
import shutil
import sys

BLOCK_EXIT = 2
PROFILE_HOME = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
ALWAYS_BLOCKED_TOOLS = {
    "execute_code": "execute_code runs arbitrary code that this guard cannot inspect",
    "skill_manage": "skill_manage writes skill files",
    "delegate_task": "delegate_task starts another agent that this guard may not check",
    "cronjob_manage": "cronjob_manage schedules work outside the card",
    "cronjob": "cronjob schedules work outside the card",
}
# The toolset of these tools is off on the platform `cli` only. A room on another machine gives a role the tools of
# the platform `api_server` (contract 12.193).
BROWSER_TOOLS = {
    "browser_exec": "browser_exec runs code this guard cannot inspect",
    "browser_cdp": "browser_cdp sends browser commands this guard cannot inspect",
}
BROWSER_ROLES = {"if-verifier", "if-explorer"}   # their runbooks work with the browser
# Hermes changes an old name to the new one before the hook runs. Both stay, because an older Hermes gives the old one.
PROCESS_TOOLS = {"process_manage", "process"}
PROCESS_INPUT = {"write", "submit"}
CONNECTION_TOOL = "manage_connections"   # connects accounts and installs MCP servers (contract 12.201)
GUARDED_TOOLS = ({"terminal", "write_file", "patch", CONNECTION_TOOL}
                 | set(ALWAYS_BLOCKED_TOOLS) | set(BROWSER_TOOLS) | PROCESS_TOOLS)
DOLLAR = "\ue000"   # a `$` that must not be expanded (single quotes, backslash)
UNKNOWN = "\ue001"  # a value this guard cannot compute (command substitution)
MAX_DEPTH = 8


class Block(Exception):
    pass


class ParseError(Block):
    pass


# --------------------------------------------------------------------------- tokenizer

class Word:
    __slots__ = ("text", "subs", "quoted")

    def __init__(self, text, subs, quoted):
        self.text, self.subs, self.quoted = text, subs, quoted

    def lit(self):
        return self.text.replace(DOLLAR, "$")

    def __repr__(self):
        return "Word(%r)" % self.text


class Redir:
    __slots__ = ("op", "target", "heredoc", "fd")

    def __init__(self, op, heredoc=None, fd=None):
        self.op, self.target, self.heredoc, self.fd = op, None, heredoc, fd   # `fd`: the digits before the operator


class Heredoc:
    __slots__ = ("delim", "expand", "strip_tabs", "body")

    def __init__(self, delim, expand, strip_tabs):
        self.delim, self.expand, self.strip_tabs, self.body = delim, expand, strip_tabs, ""


def scan_paren(s, i):
    """s[i-1] is '('. Return the index of the matching ')'. Quote aware."""
    depth = 1
    n = len(s)
    while i < n:
        c = s[i]
        if c == "\\":
            i += 2
            continue
        if c == "'":
            j = s.find("'", i + 1)
            if j < 0:
                raise ParseError("unterminated quote")
            i = j + 1
            continue
        if c == '"':
            i += 1
            while i < n and s[i] != '"':
                if s[i] == "\\":
                    i += 1
                elif s[i] == "$" and s[i + 1:i + 2] == "(":
                    i = scan_paren(s, i + 2)
                i += 1
            if i >= n:
                raise ParseError("unterminated quote")
            i += 1
            continue
        if c == "(":
            depth += 1
        elif c == ")":
            depth -= 1
            if depth == 0:
                return i
        i += 1
    raise ParseError("unbalanced parenthesis")


def subs_in_text(text):
    """Command substitutions inside a here-document body or a ${...} expansion."""
    out, i, n = [], 0, len(text)
    while i < n:
        c = text[i]
        if c == "\\":
            i += 2
        elif c == "$" and text[i + 1:i + 2] == "(":
            j = scan_paren(text, i + 2)
            out.append(text[i + 2:j])
            i = j + 1
        elif c == "`":
            j = i + 1
            while j < n and text[j] != "`":
                j += 2 if text[j] == "\\" else 1
            if j >= n:
                raise ParseError("unterminated backtick")
            out.append(text[i + 1:j].replace("\\`", "`"))
            i = j + 1
        else:
            i += 1
    return out


def read_dq(s, i):
    """s[i] == '"'. Return (text, subs, next index)."""
    buf, subs, n = [], [], len(s)
    i += 1
    while i < n:
        c = s[i]
        if c == '"':
            return "".join(buf), subs, i + 1
        if c == "\\":
            if i + 1 >= n:
                break
            nx = s[i + 1]
            if nx in '$`"\\':
                buf.append(DOLLAR if nx == "$" else nx)
            elif nx == "\n":
                pass
            else:
                buf.append("\\" + nx)
            i += 2
            continue
        if c == "$" and s[i + 1:i + 2] == "(":
            j = scan_paren(s, i + 2)
            subs.append(s[i + 2:j])
            buf.append(UNKNOWN)
            i = j + 1
            continue
        if c == "$" and s[i + 1:i + 2] == "{":
            j = s.find("}", i)
            if j < 0:
                raise ParseError("unterminated ${")
            raw = s[i:j + 1]
            subs.extend(subs_in_text(raw))
            buf.append(raw)
            i = j + 1
            continue
        if c == "`":
            j = i + 1
            while j < n and s[j] != "`":
                j += 2 if s[j] == "\\" else 1
            if j >= n:
                raise ParseError("unterminated backtick")
            subs.append(s[i + 1:j].replace("\\`", "`"))
            buf.append(UNKNOWN)
            i = j + 1
            continue
        buf.append(c)
        i += 1
    raise ParseError("unterminated double quote")


def tokenize(s):
    toks = []
    i, n = 0, len(s)
    buf, subs = [], []
    state = {"in": False, "q": False}
    pending = []

    def flush():
        if state["in"]:
            toks.append(Word("".join(buf), list(subs), state["q"]))
        del buf[:]
        del subs[:]
        state["in"] = False
        state["q"] = False

    def read_heredoc_delim(j):
        while j < n and s[j] in " \t":
            j += 1
        d, quoted = [], False
        while j < n and s[j] not in " \t\n;&|()<>":
            c = s[j]
            if c in "'\"":
                k = s.find(c, j + 1)
                if k < 0:
                    raise ParseError("unterminated quote in here-document delimiter")
                d.append(s[j + 1:k])
                j = k + 1
                quoted = True
            elif c == "\\":
                d.append(s[j + 1:j + 2])
                j += 2
                quoted = True
            else:
                d.append(c)
                j += 1
        if not d:
            raise ParseError("here-document without delimiter")
        return "".join(d), quoted, j

    while i < n:
        c = s[i]
        if c == "\\":
            if i + 1 >= n:
                raise ParseError("trailing backslash")
            nx = s[i + 1]
            if nx == "\n":
                i += 2
                continue
            buf.append(DOLLAR if nx == "$" else nx)
            state["in"] = state["q"] = True
            i += 2
            continue
        if c == "'":
            j = s.find("'", i + 1)
            if j < 0:
                raise ParseError("unterminated single quote")
            buf.append(s[i + 1:j].replace("$", DOLLAR))
            state["in"] = state["q"] = True
            i = j + 1
            continue
        if c == '"':
            t, sb, i = read_dq(s, i)
            buf.append(t)
            subs.extend(sb)
            state["in"] = state["q"] = True
            continue
        if c == "$" and s[i + 1:i + 2] == "'":
            j = i + 2
            while j < n and s[j] != "'":
                j += 2 if s[j] == "\\" else 1
            if j >= n:
                raise ParseError("unterminated $'...'")
            try:
                dec = s[i + 2:j].encode("latin-1", "backslashreplace").decode("unicode_escape")
            except Exception:
                dec = s[i + 2:j]
            buf.append(dec.replace("$", DOLLAR))
            state["in"] = state["q"] = True
            i = j + 1
            continue
        if c == "$" and s[i + 1:i + 2] == '"':
            t, sb, i = read_dq(s, i + 1)
            buf.append(t)
            subs.extend(sb)
            state["in"] = state["q"] = True
            continue
        if c == "$" and s[i + 1:i + 2] == "(":
            j = scan_paren(s, i + 2)
            subs.append(s[i + 2:j])
            buf.append(UNKNOWN)
            state["in"] = True
            i = j + 1
            continue
        if c == "$" and s[i + 1:i + 2] == "{":
            j = s.find("}", i)
            if j < 0:
                raise ParseError("unterminated ${")
            raw = s[i:j + 1]
            subs.extend(subs_in_text(raw))
            buf.append(raw)
            state["in"] = True
            i = j + 1
            continue
        if c == "`":
            j = i + 1
            while j < n and s[j] != "`":
                j += 2 if s[j] == "\\" else 1
            if j >= n:
                raise ParseError("unterminated backtick")
            subs.append(s[i + 1:j].replace("\\`", "`"))
            buf.append(UNKNOWN)
            state["in"] = True
            i = j + 1
            continue
        if c in " \t":
            flush()
            i += 1
            continue
        if c == "\n":
            flush()
            toks.append("\n")
            i += 1
            for hd in pending:
                lines = []
                while i < n:
                    j = s.find("\n", i)
                    line = s[i:] if j < 0 else s[i:j]
                    i = n if j < 0 else j + 1
                    cmp = line.lstrip("\t") if hd.strip_tabs else line
                    if cmp == hd.delim:
                        break
                    lines.append(line)
                hd.body = "\n".join(lines)
            del pending[:]
            continue
        if c == "#" and not state["in"]:
            j = s.find("\n", i)
            i = n if j < 0 else j
            continue
        if c in ";|&":
            nx = s[i + 1:i + 2]
            if c == "&" and nx == ">":
                flush()
                op = "&>>" if s[i:i + 3] == "&>>" else "&>"
                toks.append(Redir(op))
                i += len(op)
                continue
            flush()
            if c == ";":
                op = ";"
                i += 2 if nx in ";&" else 1
            elif c == "&":
                op = "&&" if nx == "&" else "&"
                i += 2 if nx == "&" else 1
            else:
                op = "||" if nx == "|" else "|"
                i += 2 if nx in "|&" else 1
            toks.append(op)
            continue
        if c in "()":
            flush()
            toks.append(c)
            i += 1
            continue
        if c in "<>":
            fd = None
            if state["in"] and not state["q"] and "".join(buf).isdigit():
                fd = "".join(buf)
                del buf[:]
                state["in"] = False
            else:
                flush()
            nx = s[i + 1:i + 2]
            if nx == "(":
                j = scan_paren(s, i + 2)
                toks.append(Word(UNKNOWN, [s[i + 2:j]], False))
                if c == ">":
                    toks.append("&")  # keep the next word out of this one
                i = j + 1
                continue
            if c == "<":
                if s[i:i + 3] == "<<<":
                    op = "<<<"
                elif s[i:i + 2] == "<<":
                    strip = s[i:i + 3] == "<<-"
                    op = "<<-" if strip else "<<"
                    delim, quoted, j = read_heredoc_delim(i + len(op))
                    hd = Heredoc(delim, not quoted, strip)
                    pending.append(hd)
                    toks.append(Redir(op, hd, fd))
                    i = j
                    continue
                elif nx == "&":
                    op = "<&"
                elif nx == ">":
                    op = "<>"
                else:
                    op = "<"
            else:
                op = ">" + (nx if nx in ">|&" else "")
            toks.append(Redir(op, fd=fd))
            i += len(op)
            continue
        buf.append(c)
        state["in"] = True
        i += 1
    flush()
    return toks


class Segment:
    __slots__ = ("words", "redirs", "sub")

    def __init__(self):
        self.words, self.redirs = [], []
        self.sub = False   # it runs in a subshell, so its assignments do not stay


def segments(toks):
    out, cur, waiting = [], Segment(), None
    depth, before, ended = 0, None, False
    for t in toks:
        if isinstance(t, Word):
            if waiting is not None:
                waiting.target = t
                waiting = None
            else:
                cur.words.append(t)
        elif isinstance(t, Redir):
            cur.redirs.append(t)
            waiting = None if t.heredoc is not None else t
        else:
            waiting = None
            if cur.words or cur.redirs:
                cur.sub = depth > 0 or before == "|" or t in ("|", "&")
                out.append(cur)
                ended = True
            cur = Segment()
            depth = max(0, depth + (t == "(") - (t == ")"))
            # A line break after `|` does not end the pipeline.
            if t != "\n" or ended:
                before, ended = t, False
    if cur.words or cur.redirs:
        cur.sub = depth > 0 or before == "|"
        out.append(cur)
    return out


# --------------------------------------------------------------------------- option helper

def split_opts(args, short_val=(), long_val=()):
    """-> (flags:set of short letters and long names, vals:dict name->[Word], pos:[Word])."""
    flags, vals, pos = set(), {}, []
    i, n = 0, len(args)
    while i < n:
        w = args[i]
        t = w.lit()
        if t == "--":
            pos.extend(args[i + 1:])
            break
        if t.startswith("--") and len(t) > 2:
            name, eq, val = t[2:].partition("=")
            flags.add(name)
            if eq:
                vals.setdefault(name, []).append(Word(val, [], True))
            elif name in long_val and i + 1 < n:
                vals.setdefault(name, []).append(args[i + 1])
                i += 1
        elif t.startswith("-") and len(t) > 1:
            j = 1
            while j < len(t):
                ch = t[j]
                flags.add(ch)
                if ch in short_val:
                    rest = t[j + 1:]
                    if rest:
                        vals.setdefault(ch, []).append(Word(rest, [], True))
                    elif i + 1 < n:
                        vals.setdefault(ch, []).append(args[i + 1])
                        i += 1
                    break
                j += 1
        else:
            pos.append(w)
        i += 1
    return flags, vals, pos


# --------------------------------------------------------------------------- state / paths

class State:
    def __init__(self, cwd, variables=None):
        self.cwd = cwd
        self.vars = dict(variables or {})
        self.find_scratch = False
        self.pinned_pwd = None   # (value,) when `$PWD` is not `cwd`
        self.tmpdir = None       # (shown, value) of the last TMPDIR assignment in the shell that stays

    def copy(self):
        s = State(self.cwd, self.vars)
        s.find_scratch = self.find_scratch
        s.pinned_pwd, s.tmpdir = self.pinned_pwd, self.tmpdir
        return s

    def pwd(self):
        return self.cwd if self.pinned_pwd is None else self.pinned_pwd[0]

    def below(self, directory):
        """A state whose relative paths start at `directory`. `$PWD` stays the directory of the shell."""
        s = self.copy()
        s.cwd, s.pinned_pwd, s.find_scratch = directory, (self.pwd(),), False
        return s


def real(p):
    try:
        return os.path.realpath(p)
    except Exception:
        return posixpath.normpath(p)


def inside(path, root):
    return path != root and path.startswith(root.rstrip("/") + "/")


ASSIGN = re.compile(r"^([A-Za-z_][A-Za-z0-9_]*)\+?=(.*)$", re.S)
VAR = re.compile(r"\$(?:([A-Za-z_][A-Za-z0-9_]*)|\{([A-Za-z_][A-Za-z0-9_]*)\})")
SAFE_DEVICES = {"/dev/null", "/dev/stdout", "/dev/stderr", "/dev/tty", "/dev/zero"}
OUTSIDE = "%s: %s is outside the scratch directory (the checker is read-only; write under `mktemp -d`)"
NOWHERE = "%s: cannot tell where %r points; use a literal path under the scratch directory"
# Builtins that keep their assignments in the shell that runs them.
EXPORTERS = ("export", "declare", "local", "readonly", "typeset")
# Words of the shell grammar that can stand in front of a command. `time` has options, so it is not here.
KEYWORDS = ("if", "then", "else", "elif", "do", "while", "until", "!", "{", "}", "fi", "done", "esac", "in",
            "coproc")


def split_start(words):
    """The assignments at the start of a command, the words from its name on, and whether an
    assignment stood behind a keyword.

    bash takes keywords and assignments in front of a name, so one pass for each kind leaves an
    assignment as the name, and no rule matches it."""
    words, assigns, keyword, behind = list(words), [], False, False
    while words:
        text = words[0].text
        if ASSIGN.match(text):
            assigns.append(words.pop(0))
            behind = behind or keyword
        elif text in KEYWORDS:
            words.pop(0)
            keyword = True
        elif text == "time":
            i = 1
            for option in ("-p", "--"):
                if i < len(words) and words[i].text == option:
                    i += 1
            # With another option it is the program `time`: `run_argv` removes it with its options.
            if i < len(words) and words[i].text.startswith("-"):
                break
            words, keyword = words[i:], True
        else:
            break
    return assigns, words, behind


def plain_builtin(words):
    """The words without a leading `command` or `builtin`, which run a builtin in the same shell."""
    while words and words[0].lit() in ("command", "builtin"):
        words = words[1:]
        while words and words[0].lit().startswith("-"):
            words = words[1:]
    return words


def builtin_assigns(words):
    """The variables that `read`, `printf -v`, `unset`, `for` or `select` change."""
    if not words:
        return set()
    name, args = words[0].lit(), [w.lit() for w in words[1:]]
    if name in ("for", "select"):
        return set(args[:1])
    if name in ("read", "unset"):
        return set(args)
    if name == "printf" and args and args[0].startswith("-v"):
        return {args[0][2:]} if args[0][2:] else set(args[1:2])
    return set()

INLINE_CODE = re.compile(
    r"(\.write\(|write_text|write_bytes|writeFile|appendFile|createWriteStream|"
    r"fs\.(?:rm|unlink|rename|copy|mkdir|rmdir|write)|shutil\.|"
    r"os\.(?:remove|unlink|rename|rmdir|removedirs|system|popen|mkdir|makedirs|chmod|replace|truncate|exec\w*|spawn\w*)|"
    r"subprocess|child_process|\bsystem\s*\(|\bunlink\b|\bexec\s*\(|"
    r"sqlite3|hermes_cli|hermes_state|kanban_db|urllib|http\.client|httplib|requests|httpx|aiohttp|"
    r"\bsocket\b|XMLHttpRequest|\bfetch\s*\(|https?\.(?:request|get)\b|net\.connect|"
    r"open\s*\([^)]*['\"][^'\"]*[wax+][^'\"]*['\"]|"
    r"\bgit\s+(?:commit|push|merge|rebase|reset|checkout|switch|restore|add|tag|branch|worktree)\b|"
    r"\b(?:gh|tea)\s+(?:api|pr|issue|issues|pulls|release))"
)

WRITE_SCRIPTS = {"forge.py", "cards.py", "worktree.py", "state_cas.py"}
SHELLS = {"sh", "bash", "zsh", "dash", "ksh", "ash", "fish"}
INTERPRETERS = {"node": "e", "nodejs": "e", "perl": "e", "ruby": "e", "php": "r", "lua": "e"}
PYTHON = re.compile(r"^(python|pypy)(\d+(\.\d+)*)?$")
# The options that say where an interpreter gets its program (contract 12.193). `value` takes the next word, `attached`
# only the rest of its own word. `program` gives the program, `info` prints something and ends, `prompt` reads stdin.
PROGRAM_OPTIONS = {
    "python": {"value": "WX", "program": "cm", "info": "Vh?", "prompt": "i", "long_value": ("--check-hash-based-pycs",)},
    "node": {"value": "rC", "program": "ep", "info": "vh", "prompt": "i", "long_prompt": ("--interactive",),
             "long_value": ("--require", "--import", "--loader", "--experimental-loader", "--conditions"),
             "long_program": ("--eval", "--print", "--test", "--run"), "file": "r",
             "long_file": ("--require", "--import", "--loader", "--experimental-loader")},
    "perl": {"value": "I", "attached": "MmiFDlx0C", "program": "eE", "info": "vVh?"},
    "ruby": {"value": "rICE", "attached": "KWTxi0F", "program": "e", "info": "vh", "file": "r"},
    "php": {"value": "cdz", "program": "rflswSBRFE", "info": "vimh?", "prompt": "a", "long_prompt": ("--interactive",),
            "long_program": ("--run", "--file", "--process-file", "--syntax-check", "--server", "--ini"), "file": "fF",
            "long_file": ("--file", "--process-file")},
    "lua": {"value": "l", "program": "e", "info": "v", "prompt": "i"},
}
STDIN_MODULES = {"code", "asyncio", "pdb"}   # `python -m` with one of them runs the Python text that it reads


def is_stdin(path, cwd):
    """True when the script `path` of an interpreter is stdin. A relative path starts at `cwd`, or at `/` without one.

    The parts of the path count, because each process has its own name for the file in the folder `proc`.
    """
    if path == "-":
        return True
    # The last part stays as it is: the real path of stdin is a pipe or a terminal of this guard.
    folder, name = posixpath.split(posixpath.join(cwd or "/", path))
    parts = real(folder).strip("/").split("/") + [name]
    return parts in (["dev", "stdin"], ["dev", "fd", "0"]) or (parts[0] == "proc" and parts[-2:] == ["fd", "0"])


BASH_LONG = {"debug", "debugger", "dump-po-strings", "dump-strings", "help", "init-file", "login", "noediting", "noprofile",
             "norc", "posix", "pretty-print", "rcfile", "restricted", "verbose", "version"}


def shell_arguments(name, words):
    """The options of the shell `name` as (`-c`, `-s`, the words after the options, the files of `--rcfile`).

    An option with a value takes the next word, so that word is no script (contract 12.200).
    """
    code = from_stdin = False
    rcfiles = []
    i = 0
    while i < len(words):
        t = words[i]
        if t in ("-", "--"):
            i += 1
            break
        if t.startswith("-") and name in ("bash", "sh") and t[1:] in BASH_LONG:
            t = "-" + t   # bash takes a long option with one dash, too
        if t.startswith("--"):
            option, eq, value = t.partition("=")
            i += 1
            if option in ("--rcfile", "--init-file"):
                if not eq:
                    value = words[i] if i < len(words) else ""
                    i += 1
                rcfiles.append(value)
            continue
        if len(t) < 2 or t[0] not in "-+":
            break
        i += 1
        for k, letter in enumerate(t[1:], 2):
            if letter == "c":
                code = True
            elif letter == "s":
                from_stdin = True
            elif letter == "o" and name == "zsh" and t[k:]:
                break   # the rest of the word is the name of the option
            elif letter == "o" or letter == "O" and name in ("bash", "sh"):
                i += 1
    return code, from_stdin, words[i:], rcfiles


# The options of `xargs` (contract 12.200). A short option of `XARGS_ATTACHED` takes only the rest of its own word.
XARGS_VALUE = "adEILnPs"
XARGS_ATTACHED = "iel"
XARGS_LONG_VALUE = ("arg-file", "delimiter", "max-args", "max-chars", "max-procs", "process-slot-var")
XARGS_LONG = XARGS_LONG_VALUE + ("replace", "eof", "max-lines", "null", "no-run-if-empty", "verbose", "interactive", "exit",
                                 "open-tty", "show-limits", "help", "version")


def xargs_options(words):
    """(the index of the command of `xargs`, the texts that `xargs` replaces in it). `words` are `Word` objects."""
    i, replaced = 1, []
    while i < len(words):
        t = words[i].lit()
        if not t.startswith("-"):
            break
        i += 1
        if t == "--":
            break
        if t.startswith("--"):
            name, eq, value = t[2:].partition("=")
            # GNU takes each start of a long name that only one option has.
            names = [name] if name in XARGS_LONG else [n for n in XARGS_LONG if n.startswith(name)]
            if names == ["replace"]:
                replaced.append(value or "{}")
            elif len(names) == 1 and names[0] in XARGS_LONG_VALUE and not eq:
                i += 1
            continue
        for k, letter in enumerate(t[1:], 2):
            if letter in XARGS_VALUE:
                value = t[k:]
                if not value and i < len(words):
                    value = words[i].lit()
                    i += 1
                if letter == "I":
                    replaced.append(value)
                break
            if letter in XARGS_ATTACHED:
                if letter == "i":
                    replaced.append(t[k:] or "{}")
                break
    return i, replaced


# `bun` and `deno` (contract 12.200). `file` options load a file, `value` options take the next word.
JS_RUNTIMES = {
    "bun": {"info": ("-v", "--version", "--revision", "-h", "--help"), "program": ("-e", "--eval", "-p", "--print"),
            "file": ("-r", "--preload", "--require", "--import"), "value": ("--cwd",)},
    "deno": {"info": ("-V", "--version", "-h", "--help"), "program": (), "file": (), "value": ("-L", "--log-level")},
}


def runtime_from_stdin(name, words, cwd):
    """True when `bun` or `deno` opens a prompt or reads its program from stdin with these arguments."""
    options = JS_RUNTIMES[name]
    operands = []
    program = False
    i = 0
    while i < len(words):
        t = words[i]
        i += 1
        if t.startswith("-") and t not in ("-", "--"):
            option, eq, value = t.partition("=")
            if option in options["info"]:
                program = True
            elif option in options["program"] or t[:2] in options["program"]:
                program = True
                i += 0 if eq or len(option) > 2 and t[:2] in options["program"] else 1
            elif option in options["file"] or option in options["value"]:
                if not eq:
                    value = words[i] if i < len(words) else ""
                    i += 1
                if option in options["file"] and value and is_stdin(value, cwd):
                    return True
        elif t != "--":
            operands.append(t)
            if operands != ["run"]:
                break   # the words after the file or the subcommand belong to it
    if not operands:
        return not program
    return operands[0] == "repl" or is_stdin(operands[-1], cwd)


def program_from_stdin(name, words, cwd):
    """True when the interpreter `name` reads its program from stdin with these arguments in the directory `cwd`."""
    options = PROGRAM_OPTIONS[name]
    program = info = False
    script = None
    i = 0
    while i < len(words):
        t = words[i]
        i += 1
        if t == "--":
            script = words[i] if i < len(words) else None
            break
        if not t.startswith("-") or t == "-":
            script = t
            break
        if t.startswith("--"):
            option, eq, value = t.partition("=")
            if option in options.get("long_file", ()):
                value = value if eq else (words[i] if i < len(words) else "")
                if value and is_stdin(value, cwd):
                    return True
            if option in options.get("long_prompt", ()):
                return True
            if option == "--version" or option.startswith("--help"):
                info = True
            elif option in options.get("long_program", ()):
                program = True
                i += 0 if eq else 1
            elif option in options.get("long_value", ()):
                i += 0 if eq else 1
            continue
        for k, letter in enumerate(t[1:], 2):
            if letter in options.get("prompt", ""):
                return True
            if letter in options.get("attached", ""):
                break
            if letter in options["info"]:
                info = True
            elif letter in options["program"] or letter in options["value"]:
                value = t[k:] or (words[i] if i < len(words) else "")
                i += 0 if t[k:] else 1
                # `php -f=<file>` is the file without the `=`.
                if letter in options.get("file", "") and value and is_stdin(value[value.startswith("="):], cwd):
                    return True
                if letter in options["program"]:
                    program = True
                    if name == "python":   # the words after it belong to the program
                        return letter == "m" and value in STDIN_MODULES
                break
    return is_stdin(script, cwd) if script else not (program or info)


# Commands that run another command or reach the forge/board by a path this guard does not parse.
BLOCKED_COMMANDS = {
    "sqlite3": "sqlite3 can write the Kanban database directly",
    "parallel": "parallel runs commands this guard cannot inspect",
    "nsenter": "nsenter runs a command in another namespace", "unshare": "unshare runs a command in a namespace",
    "chroot": "chroot runs a command this guard cannot inspect", "strace": "strace runs a command this guard cannot inspect",
    "ltrace": "ltrace runs a command this guard cannot inspect", "gdb": "gdb can run commands",
    "systemd-run": "systemd-run runs a command outside the guard", "watch": "watch runs a command this guard cannot inspect",
    "su": "su runs a command this guard cannot inspect", "runuser": "runuser runs a command this guard cannot inspect",
    "busybox": "busybox runs applets this guard cannot inspect", "script": "script runs a command this guard cannot inspect",
    "expect": "expect runs commands this guard cannot inspect", "at": "at schedules a command", "batch": "batch schedules a command",
    "crontab": "crontab schedules a command", "ssh": "ssh reaches another host", "scp": "scp writes to another host",
    "sftp": "sftp writes to another host", "nc": "nc opens network connections", "ncat": "ncat opens network connections",
    "netcat": "netcat opens network connections", "socat": "socat opens network connections", "telnet": "telnet opens network connections",
    "kill": "kill can stop the dispatcher or other workers", "pkill": "pkill can stop the dispatcher or other workers",
    "killall": "killall can stop the dispatcher or other workers", "systemctl": "systemctl controls services",
    "service": "service controls services", "split": "split writes files into the current directory",
    "csplit": "csplit writes files into the current directory", "rename": "rename moves files", "cpio": "cpio writes files",
    "ar": "ar writes archives", "7z": "7z writes files", "7za": "7za writes files", "7zr": "7zr writes files", "pax": "pax writes files",
}
SCRIPT_RUNNERS = {"uv", "uvx", "pipx", "poetry", "pipenv", "npx", "pnpm", "yarn", "bun", "deno"}
EDITORS = {"vi", "vim", "nvim", "nano", "emacs", "ed", "ex", "pico", "micro", "joe", "sed-edit"}

ALL_WRITERS = {
    "rm": ((), ()), "rmdir": ((), ()), "mv": ("tS", ("target-directory", "suffix")),
    "touch": ("dtr", ("date", "reference")), "mkdir": ("m", ("mode",)),
    "truncate": ("sr", ("size", "reference")), "shred": ("n", ("iterations",)), "unlink": ((), ()),
    "tee": ((), ()), "mkfifo": ("m", ("mode",)), "sponge": ((), ()),
    "fallocate": ("lon", ("length", "offset")), "chattr": ((), ()), "setfacl": ("mMxX", ()),
    "mknod": ("m", ("mode",)),
}
OWNER_WRITERS = {"chmod", "chown", "chgrp"}   # first positional is the mode / owner
DEST_WRITERS = {"cp": "tS", "ln": "tS", "install": "tmogS", "rsync": ""}


class Guard:
    def __init__(self, cwd, scratch_roots, worktree=None, environ=None):
        self.environ = os.environ if environ is None else environ
        self.cwd = cwd
        self.roots = []
        for r in scratch_roots:
            rr = real(r)
            if rr not in self.roots and rr != "/":
                self.roots.append(rr)
        self.worktree = worktree

    # -- paths
    def expand(self, text, st):
        """Expand $VAR in text. Return None when a value is unknown."""
        if UNKNOWN in text:
            return None
        bad = []

        def rep(m):
            name = m.group(1) or m.group(2)
            # The hook is not the shell of the command: its own PWD and OLDPWD say nothing about it.
            if name == "OLDPWD":
                v = None
            elif name == "PWD":
                v = None if name in st.vars else st.pwd()
            elif name in st.vars:
                v = st.vars[name]
            else:
                v = self.environ.get(name)
            if v is None or UNKNOWN in v:
                bad.append(name)
                return ""
            return v.replace("$", DOLLAR)
        out = VAR.sub(rep, text)
        if bad or "$" in out and re.search(r"\$[\{A-Za-z_0-9@*#?!$-]", out):
            return None
        return out.replace(DOLLAR, "$")

    def resolve(self, word, st):
        """Absolute real path of a path word, or None when it cannot be known."""
        t = word.text if isinstance(word, Word) else word
        if t == "{}" and st.find_scratch and self.roots:
            return self.roots[0] + "/__find__"
        t = self.expand(t, st)
        if t is None or t == "":
            return None
        if "{" in t and "," in t:
            return None  # brace expansion: cannot tell where it lands
        if t == "~" or t.startswith("~/"):
            t = os.path.expanduser(t)
        elif t.startswith("~"):
            return None
        if not t.startswith("/"):
            if st.cwd is None:
                return None
            t = st.cwd.rstrip("/") + "/" + t
        return real(t)

    def in_scratch(self, p):
        if self.worktree and (p == self.worktree or inside(p, self.worktree)):
            return False
        return any(inside(p, r) for r in self.roots)

    def need_scratch(self, word, st, what):
        t = word.lit() if isinstance(word, Word) else word
        if t in SAFE_DEVICES or re.match(r"^/dev/fd/\d+$", t):
            return
        p = self.resolve(word, st)
        if p is None:
            raise Block(NOWHERE % (what, t))
        if not self.in_scratch(p):
            raise Block(OUTSIDE % (what, p))

    def check_tmpdir(self, st):
        """Raise Block when the command leaves `TMPDIR` of its shell outside the scratch directory.

        A later command reads the value from the shell, and this guard cannot see it there."""
        if st.tmpdir is None:
            return
        shown, value = st.tmpdir
        p = None
        # A relative value points to another place after each `cd`.
        if UNKNOWN not in value and value.startswith(("/", "~")):
            p = self.resolve(value.replace("$", DOLLAR), st)
        if p is None:
            raise Block(NOWHERE % ("TMPDIR", shown))
        in_worktree = self.worktree and (p == self.worktree or inside(p, self.worktree))
        if not (self.in_scratch(p) or p in self.roots and not in_worktree):
            raise Block(OUTSIDE % ("TMPDIR", p))

    # -- driver
    def analyze_text(self, text, st, depth=0):
        if depth > MAX_DEPTH:
            raise Block("shell nesting too deep to inspect")
        for seg in segments(tokenize(text)):
            self.analyze_seg(seg, st, depth)

    def analyze_seg(self, seg, st, depth):
        # redirections
        for r in seg.redirs:
            if r.heredoc is not None:
                if r.heredoc.expand:
                    for inner in subs_in_text(r.heredoc.body):
                        self.analyze_text(inner, st.copy(), depth + 1)
                continue
            tgt = r.target
            if tgt is None:
                raise ParseError("redirection without a target")
            for inner in tgt.subs:
                self.analyze_text(inner, st.copy(), depth + 1)
            if r.op in (">", ">>", ">|", "&>", "&>>", "<>"):
                self.need_scratch(tgt, st, "redirection %s" % r.op)
            elif r.op == ">&":
                if not re.match(r"^(\d+|-)$", tgt.lit()):
                    self.need_scratch(tgt, st, "redirection >&")
        for w in seg.words:
            for inner in w.subs:
                self.analyze_text(inner, st.copy(), depth + 1)
        assigns, words, behind = split_start(seg.words)
        self.note_builtin(seg, plain_builtin(words), st)
        if words and words[0].text in ("for", "case", "select", "function"):
            return
        self.note_assigns(seg, assigns, words, st, behind)
        if not words:
            if seg.redirs and any(r.heredoc for r in seg.redirs):
                pass
            return
        self.run_argv(words, st, depth, seg)

    def note_builtin(self, seg, words, st):
        names = builtin_assigns(words)
        if "PWD" in names:
            st.vars["PWD"] = UNKNOWN
        if "TMPDIR" in names and words[0].lit() != "unset" and not seg.sub:
            st.tmpdir = ("$TMPDIR", UNKNOWN)

    def note_assigns(self, seg, assigns, words, st, behind=False):
        """Keep what the assignments of one command leave in the shell.

        `behind` says that an assignment stood behind a keyword. Such a command can be a part of a
        group or a condition that the guard does not follow, so only `TMPDIR` and `PWD` change."""
        persist = not behind and (not words or words[0].text in EXPORTERS)
        rest = plain_builtin(words)
        if rest and rest[0].text not in EXPORTERS:
            return
        for a in assigns + [w for w in rest[1:] if ASSIGN.match(w.text)]:
            m = ASSIGN.match(a.text)
            name, val = m.group(1), m.group(2)
            if val == UNKNOWN and len(a.subs) == 1 and self.is_mktemp(a.subs[0]) and self.roots:
                value = self.roots[0] + "/__mktemp__"
            else:
                ex = self.expand(val, st)
                value = ex if ex is not None else UNKNOWN
            stays = name == "TMPDIR" and not seg.sub
            if a.text.startswith("TMPDIR+="):
                old = self.expand("$TMPDIR", st)
                value = UNKNOWN if old is None or value == UNKNOWN else old + value
            if stays:
                st.tmpdir = (val.replace(UNKNOWN, "$(...)").replace(DOLLAR, "$"), value)
            if persist or stays:
                st.vars[name] = value
            elif name == "PWD":
                st.vars[name] = UNKNOWN

    def is_mktemp(self, inner):
        try:
            segs = segments(tokenize(inner))
        except Block:
            return False
        return (len(segs) == 1 and segs[0].words and
                posixpath.basename(segs[0].words[0].lit()) == "mktemp")

    # -- command dispatch
    def run_argv(self, words, st, depth, seg=None, xargs=False):
        # strip wrappers
        replaced = []   # the texts that `xargs` replaces in the command
        while words:
            head = words[0]
            if UNKNOWN in head.text or (head.text.startswith("$") and not head.quoted):
                exp = self.expand(head.text, st)
                if exp is None:
                    raise Block("command name %r is computed at run time; cannot inspect" % head.lit())
                words = [Word(exp, [], True)] + words[1:]
                head = words[0]
            name = posixpath.basename(head.lit())
            if name == "env":
                i = 1
                while i < len(words):
                    t = words[i].lit()
                    if t in ("-u", "-C", "-S", "--chdir", "--unset", "--split-string"):
                        i += 2
                    elif t.startswith("-") or ASSIGN.match(t):
                        i += 1
                    else:
                        break
                words = words[i:]
            elif name in ("sudo", "doas"):
                i = 1
                while i < len(words) and words[i].lit().startswith("-"):
                    i += 2 if words[i].lit() in ("-u", "-g", "-C", "-D", "-h", "-p", "-r", "-t", "-T", "-U") else 1
                words = words[i:]
            elif name in ("command", "builtin", "exec", "nohup", "setsid", "unbuffer", "time", "chronic"):
                i = 1
                while i < len(words) and words[i].lit().startswith("-"):
                    if name == "command" and words[i].lit() in ("-v", "-V"):
                        return  # `command -v NAME` only looks NAME up
                    i += 1
                words = words[i:]
            elif name == "flock":
                i = 1
                while i < len(words) and words[i].lit().startswith("-"):
                    i += 2 if words[i].lit() in ("-w", "-E", "--timeout", "--wait", "--conflict-exit-code") else 1
                rest = words[i + 1:]  # words[i] is the lock file or descriptor
                if rest and rest[0].lit() in ("-c", "--command"):
                    if len(rest) > 1:
                        self.analyze_text(rest[1].lit(), st.copy(), depth + 1)
                    return
                words = rest
            elif name in ("nice", "ionice", "stdbuf", "timeout", "taskset", "chrt"):
                i = 1
                takes = {"nice": ("-n",), "ionice": ("-c", "-n", "-p"), "stdbuf": (),
                         "timeout": ("-s", "-k", "--signal", "--kill-after"), "taskset": (), "chrt": ()}[name]
                while i < len(words) and words[i].lit().startswith("-"):
                    i += 2 if words[i].lit() in takes else 1
                if name in ("timeout", "taskset", "chrt") and i < len(words):
                    i += 1  # DURATION / MASK / PRIORITY
                words = words[i:]
            elif name == "xargs":
                xargs = True
                i, more = xargs_options(words)
                replaced += more
                words = words[i:]
            else:
                break
        if not words:
            return
        cmd = posixpath.basename(words[0].lit())
        args = words[1:]
        argt = [a.lit() for a in args]
        self.check_command(cmd, words, st, seg)
        if cmd == "hermes" or cmd.startswith("hermes-") or self.resolves_to_hermes(words[0], st):
            return self.run_hermes(args)
        if cmd in BLOCKED_COMMANDS:
            raise Block("%s: %s" % (cmd, BLOCKED_COMMANDS[cmd]))
        self.check_write_scripts(cmd, args)

        if cmd == "eval":
            return self.run_in_this_shell(" ".join(argt), st, depth, seg)
        if cmd in ("source", "."):
            return self.run_source(argt, st, depth, seg)
        if cmd in SHELLS:
            self.run_shell(cmd, args, st, depth, seg, xargs, replaced)
            return
        if cmd in JS_RUNTIMES:
            return self.run_runtime(cmd, argt, st, seg, xargs)
        if cmd == "cd":
            i = 0
            while i < len(argt) and argt[i] in ("-L", "-P", "-e", "-@", "--"):
                i += 1
                if argt[i - 1] == "--":
                    break
            st.cwd = self.resolve(args[i], st) if i < len(args) and argt[i] != "-" else None
            st.vars.pop("PWD", None)   # `cd` sets PWD again
            return
        if cmd in ("pushd", "popd"):
            st.cwd = None
            return
        if cmd == "git":
            return self.run_git(args, st)
        if cmd == "gh":
            return self.run_gh(args)
        if cmd == "tea":
            return self.run_tea(args)
        if cmd in ("mktemp",):
            return self.run_mktemp(args, st)
        if cmd in ALL_WRITERS:
            sv, lv = ALL_WRITERS[cmd]
            fl, vals, pos = split_opts(args, sv, lv)
            if xargs:
                raise Block("%s under xargs: its targets come from stdin and cannot be checked" % cmd)
            for k in ("t", "target-directory"):
                pos = pos + vals.get(k, [])
            for p in pos:
                self.need_scratch(p, st, cmd)
            return
        if cmd in OWNER_WRITERS:
            fl, vals, pos = split_opts(args, (), ("reference",))
            if xargs:
                raise Block("%s under xargs cannot be checked" % cmd)
            if "reference" not in fl:
                pos = pos[1:]
            for p in pos:
                self.need_scratch(p, st, cmd)
            return
        if cmd in DEST_WRITERS:
            fl, vals, pos = split_opts(args, DEST_WRITERS[cmd], ("target-directory", "suffix"))
            if xargs:
                raise Block("%s under xargs cannot be checked" % cmd)
            if cmd == "install" and "d" in fl:
                targets = pos
            else:
                targets = vals.get("t", []) + vals.get("target-directory", [])
                if not targets and pos:
                    targets = [pos[-1]]
            if cmd == "rsync" and ("delete" in fl or "remove-source-files" in fl):
                targets = targets + pos
            for p in targets:
                self.need_scratch(p, st, cmd)
            return
        if cmd in ("awk", "gawk", "mawk", "nawk"):
            for t in argt:
                if re.search(r"system\s*\(|print[^;}]*>|printf[^;}]*>|\|\s*&?\s*\"|\"\s*\||getline\s*<|@include|inplace", t):
                    raise Block("awk program that writes a file or runs a command")
            return
        if cmd in ("sort", "shuf"):
            fl, vals, pos = split_opts(args, "otTSk", ("output", "field-separator", "key", "buffer-size", "temporary-directory"))
            for w in vals.get("o", []) + vals.get("output", []):
                self.need_scratch(w, st, cmd + " -o")
            return
        if cmd == "uniq":
            fl, vals, pos = split_opts(args, "fswcDu", ())
            if len(pos) > 1:
                self.need_scratch(pos[1], st, "uniq output file")
            return
        if cmd == "openssl":
            for k, t in enumerate(argt):
                if t in ("-out", "-keyout") and k + 1 < len(argt):
                    self.need_scratch(args[k + 1], st, "openssl " + t)
            return
        if cmd == "zip":
            fl, vals, pos = split_opts(args, "bnztPOFpx", ())
            if pos:
                self.need_scratch(pos[0], st, "zip archive")
            return
        if cmd == "dd":
            for t in argt:
                if t.startswith("of="):
                    self.need_scratch(Word(t[3:], [], True), st, "dd of=")
            return
        if cmd == "sed":
            return self.run_sed(args, st)
        if cmd in INTERPRETERS or cmd.startswith("python") or cmd == "pypy" or cmd == "pypy3":
            return self.run_interp(cmd, args, st, seg, xargs)
        if cmd == "find":
            return self.run_find(args, st, depth)
        if cmd == "tar":
            return self.run_tar(args, st)
        if cmd == "unzip":
            fl, vals, pos = split_opts(args, "dxPC", ())
            if fl & set("lpZt"):
                return
            if "d" not in vals:
                raise Block("unzip without -d <scratch dir> would extract into the current directory")
            self.need_scratch(vals["d"][0], st, "unzip -d")
            return
        if cmd in ("gzip", "gunzip", "bzip2", "bunzip2", "xz", "unxz", "zstd", "unzstd", "lz4"):
            fl, vals, pos = split_opts(args, "SsbZ", ("suffix",))
            if fl & set("ctl") or fl & {"stdout", "to-stdout", "test", "list"}:
                return
            for p in pos:
                self.need_scratch(p, st, cmd + " (in place)")
            return
        if cmd == "patch":
            if not ({"dry-run", "check"} & set(split_opts(args, "pdioFrVBYzD", ())[0])):
                raise Block("patch edits files; use `git apply --check` is also blocked: the checker is read-only")
            return
        if cmd in EDITORS:
            raise Block("%s is an editor; the checker is read-only" % cmd)
        if cmd == "curl":
            return self.run_curl(args, st)
        if cmd == "wget":
            return self.run_wget(args, st)

    def check_command(self, cmd, words, st, seg):
        """Extension point (contract 12.6): called for every command once its wrappers are
        removed, before the rules below. `cmd` is the program's base name, `words` the command
        and its arguments. A subclass may raise Block; it cannot allow anything the rules below
        block. The read-only guard adds nothing here."""
        return None

    def check_write_scripts(self, cmd, args):
        """The PM's own forge/card scripts write to the forge or to Kanban; `python -m hermes...`
        is the hermes CLI by another name."""
        runner = cmd.startswith("python") or cmd.startswith("pypy") or cmd in SHELLS or cmd in SCRIPT_RUNNERS
        cands = [cmd]
        if runner:
            cands += [posixpath.basename(a.lit()) for a in args]
        for cand in cands:
            if cand in WRITE_SCRIPTS:
                raise Block("%s writes to the forge or to Kanban; the checker must not run it" % cand)
        if runner:
            t = [a.lit() for a in args]
            for k, x in enumerate(t):
                mod = t[k + 1] if x == "-m" and k + 1 < len(t) else (x[2:] if x.startswith("-m") and len(x) > 2 else "")
                if mod.startswith(("hermes", "kanban")) or posixpath.basename(x) in ("hermes", "hermes_cli"):
                    raise Block("%s runs the hermes CLI or its code; only `hermes kanban show|list|runs` is allowed" % cmd)

    # -- hermes CLI
    def resolves_to_hermes(self, head, st):
        """A command whose path (or PATH lookup, or symlink target) is the hermes launcher."""
        t = head.lit()
        try:
            if "/" in t:
                found = t if t.startswith("/") or st.cwd is None else posixpath.join(st.cwd, t)
            else:
                found = shutil.which(t, path=self.environ.get("PATH"))
            base = posixpath.basename(real(found)) if found else ""
            return base == "hermes" or base.startswith("hermes-")
        except Exception:
            return False

    HERMES_READ = {"show", "list", "runs"}

    def run_hermes(self, args):
        t = [a.lit() for a in args]
        if t in (["--version"], ["version"]):
            return
        if t and t[-1] in ("--help", "-h"):
            return
        if t and t[0] == "kanban":
            i = 1
            if i < len(t) and t[i] == "--board" and i + 1 < len(t):
                i += 2
            elif i < len(t) and t[i].startswith("--board=") and len(t[i]) > 8:
                i += 1
            if i < len(t) and t[i] in self.HERMES_READ:
                return
            raise Block("hermes kanban %s is blocked: a read-only role writes to the board only through "
                        "its Kanban tools (the CLI allows show, list, runs)" % (t[i] if i < len(t) else ""))
        raise Block("hermes %s is blocked: only `hermes --version`, `--help` and `hermes kanban "
                    "[--board B] show|list|runs` are allowed" % (t[0] if t else ""))

    # -- shells and interpreters
    SHELL_STDIN = "a shell reading commands from stdin cannot be inspected"

    def run_in_this_shell(self, text, st, depth, seg):
        """Check a text that the shell of the command runs itself, as with `eval`."""
        inner = st.copy()
        self.analyze_text(text, inner, depth + 1)
        # The guard does not follow the text for relative paths, so it cannot name `$PWD` after it.
        if inner.cwd != st.cwd or "PWD" in inner.vars:
            st.vars["PWD"] = UNKNOWN
        if seg is not None and not seg.sub:
            st.tmpdir = inner.tmpdir

    def fed_texts(self, seg):
        """(the texts of the here-documents and here-strings of a command, True when one of them is its stdin)."""
        if seg is None:
            return [], False
        texts, stdin = [], False
        for r in seg.redirs:
            if r.heredoc is not None and r.heredoc.body:
                texts.append(r.heredoc.body)
            elif r.op == "<<<" and r.target is not None:
                texts.append(r.target.lit())
            else:
                continue
            stdin = stdin or r.fd in (None, "0")
        return texts, stdin

    def run_source(self, argt, st, depth, seg):
        """`source` and `.` with stdin as the file run the text of stdin (contract 12.200)."""
        i = 0
        while i < len(argt) and len(argt[i]) > 1 and argt[i].startswith("-"):
            i += 2 if argt[i] == "-p" else 1
            if argt[i - 1] == "--":
                break
        if i >= len(argt) or not is_stdin(argt[i], st.cwd):
            return
        texts, fed = self.fed_texts(seg)
        if not fed:
            raise Block(self.SHELL_STDIN)
        for text in texts:
            self.run_in_this_shell(text, st, depth, seg)

    def run_shell(self, name, args, st, depth, seg, xargs=False, replaced=()):
        fl, vals, pos = split_opts(args, "o", ())
        cflag = any(isinstance(a, Word) and re.match(r"^-[A-Za-z]*c[A-Za-z]*$", a.lit()) for a in args)
        code, from_stdin, operands, rcfiles = shell_arguments(name, [a.lit() for a in args])
        # `xargs` appends words after the last one, and it puts them in place of the text of `-I`.
        if xargs and code and (not operands or any(r and r in operands[0] for r in replaced)):
            raise Block("a shell that gets its commands from xargs cannot be inspected")
        if code:
            stdin = not operands
        else:
            stdin = from_stdin or not operands or is_stdin(operands[0], st.cwd)
        stdin = stdin or any(f and is_stdin(f, st.cwd) for f in rcfiles)
        if code and operands:
            self.analyze_text(operands[0], st.copy(), depth + 1)
        elif cflag and pos:
            self.analyze_text(pos[0].lit(), st.copy(), depth + 1)
        if (code and operands or cflag and pos) and not stdin:
            return
        texts, fed = self.fed_texts(seg)
        for text in texts:
            self.analyze_text(text, st.copy(), depth + 1)
        if stdin and not fed:
            raise Block(self.SHELL_STDIN)
        if pos and posixpath.basename(pos[0].lit()) in WRITE_SCRIPTS:
            raise Block("%s writes to the forge or to Kanban; the checker must not run it" % pos[0].lit())

    def program_texts(self, seg):
        """(the texts to check, the text of stdin) of the here-documents and here-strings of a program."""
        texts, stdin = [], ""
        for r in seg.redirs if seg is not None else []:
            if r.op.startswith("<"):
                stdin = ""   # the last one counts
            if r.heredoc is not None and r.heredoc.body:
                stdin = r.heredoc.body
            elif r.op == "<<<" and r.target is not None and UNKNOWN not in r.target.text:
                stdin = r.target.lit()
            if stdin:
                texts.append(stdin)
        return texts, stdin

    def check_inline_code(self, cmd, texts):
        for c in texts:
            m = INLINE_CODE.search(c)
            if m:
                raise Block("inline %s code that writes files or runs commands (%r); put a read-only check in the test command instead" % (cmd, m.group(0)))

    def run_runtime(self, cmd, argt, st, seg, xargs=False):
        texts, stdin = self.program_texts(seg)
        self.check_inline_code(cmd, texts)
        if not stdin and not xargs and runtime_from_stdin(cmd, argt, st.cwd):
            raise Block("%s reading its program from stdin cannot be inspected" % cmd)

    def run_interp(self, cmd, args, st, seg, xargs=False):
        codeflags = {"python": "c", "node": "e", "nodejs": "e", "perl": "e", "ruby": "e", "php": "r", "lua": "e"}
        base = "python" if (cmd.startswith("python") or cmd.startswith("pypy")) else cmd
        flag = codeflags.get(base)
        code = []
        i = 0
        while i < len(args):
            t = args[i].lit()
            if t == "--":
                break
            if t.startswith("-") and not t.startswith("--"):
                letters = t[1:]
                if flag in letters or (cmd == "perl" and set(letters) & set("eE")) or (base == "node" and letters in ("p",)):
                    if i + 1 < len(args):
                        code.append(args[i + 1].lit())
                    i += 1
            elif t in ("--eval", "--print", "--command"):
                if i + 1 < len(args):
                    code.append(args[i + 1].lit())
                i += 1
            elif not t.startswith("-"):
                break
            i += 1
        texts, stdin = self.program_texts(seg)
        self.check_inline_code(cmd, code + texts)
        name = "node" if cmd == "nodejs" else base
        known = name in PROGRAM_OPTIONS and (base != "python" or PYTHON.match(cmd))
        # Under xargs, more arguments follow, and the program gets no stdin.
        if known and not stdin and not xargs and program_from_stdin(name, [a.lit() for a in args], st.cwd):
            raise Block("%s reading its program from stdin cannot be inspected" % cmd)
        if cmd == "perl":
            fl, vals, pos = split_opts(args, "eEIiMmlxCV", ())
            if "i" in fl:
                files = pos if ({"e", "E"} & fl) else pos[1:]
                for p in files:
                    self.need_scratch(p, st, "perl -i")

    def run_sed(self, args, st):
        fl, vals, pos = split_opts(args, "efl", ("expression", "file", "line-length"))
        scripts = [w.lit() for k in ("e", "expression") for w in vals.get(k, [])]
        has_script_opt = bool({"e", "f", "expression", "file"} & set(fl))
        if not has_script_opt and pos:
            scripts.append(pos[0].lit())
        for sc in scripts:
            if re.search(r"(?:^|[;\n{}/ ])\s*[wW]\s+[^\s;]", sc) or re.search(r"(^|[;\n{}])\s*e\b", sc):
                raise Block("sed script writes a file or runs a command (w/e)")
        if "i" in fl or any(f.startswith("in-place") for f in fl):
            files = pos if has_script_opt else pos[1:]
            for p in files:
                self.need_scratch(p, st, "sed -i")

    def run_find(self, args, st, depth):
        texts = [a.lit() for a in args]
        starts = []
        for a in args:
            t = a.lit()
            if t.startswith("-") or t in ("(", "!", ")"):
                break
            starts.append(a)
        bad = ("-delete", "-fprint", "-fprint0", "-fprintf", "-fls")
        for t in texts:
            if t in bad:
                raise Block("find %s modifies files" % t)
        scratch_starts = bool(starts)
        for s in starts:
            p = self.resolve(s, st)
            if p is None or not self.in_scratch(p):
                scratch_starts = False
        i = 0
        while i < len(args):
            if texts[i] in ("-exec", "-execdir", "-ok", "-okdir"):
                j = i + 1
                sub = []
                while j < len(args) and not (texts[j] in (";", "+") and (args[j].quoted)):
                    sub.append(args[j])
                    j += 1
                if j >= len(args):
                    raise ParseError("find -exec without terminator")
                s2 = st.copy()
                s2.find_scratch = scratch_starts
                if sub:
                    self.run_argv(sub, s2, depth + 1, None, xargs=False)
                i = j
            i += 1

    def run_tar(self, args, st):
        fl, vals, pos = split_opts(args, "fCIT", ("file", "directory", "to-command", "use-compress-program"))
        if args and not args[0].lit().startswith("-"):
            letters = set(args[0].lit())
            fl |= letters
            pos = pos[1:] if pos and pos[0] is args[0] else pos
            # old style: `tar xf FILE`: the first value belongs to f
            if "f" in letters and pos:
                vals.setdefault("f", []).append(pos[0])
                pos = pos[1:]
        if "to-command" in fl or "use-compress-program" in fl or "I" in fl:
            raise Block("tar option runs an external command")
        extract = bool({"x", "extract", "get"} & fl)
        create = bool({"c", "create", "r", "append", "u", "update"} & fl)
        if extract:
            d = vals.get("C", []) + vals.get("directory", [])
            if not d:
                raise Block("tar extract without -C <scratch dir> would write into the current directory")
            self.need_scratch(d[-1], st, "tar -C")
        elif create:
            f = vals.get("f", []) + vals.get("file", [])
            if not f:
                raise Block("tar create without -f")
            if f[-1].lit() != "-":
                self.need_scratch(f[-1], st, "tar -f")

    def run_mktemp(self, args, st):
        fl, vals, pos = split_opts(args, "p", ("tmpdir", "suffix"))
        dirs = vals.get("p", []) + vals.get("tmpdir", [])
        for d in dirs:
            self.need_scratch(d, st, "mktemp -p")
        tmpflag = bool({"t", "tmpdir"} & fl)
        for tpl in pos:
            if not dirs and not tmpflag:
                self.need_scratch(tpl, st, "mktemp template")

    def run_curl(self, args, st):
        fl, vals, pos = split_opts(args, "XdFTouDcHAebwmKxyYrtzECQPUhV".replace("V", ""),
                                   ("request", "data", "data-ascii", "data-binary", "data-raw", "data-urlencode",
                                    "form", "form-string", "upload-file", "output", "dump-header", "cookie-jar",
                                    "json", "output-dir", "trace", "trace-ascii", "stderr", "config", "url-query"))
        for m in vals.get("X", []) + vals.get("request", []):
            if m.lit().upper() not in ("GET", "HEAD"):
                raise Block("curl -X %s is a write to a remote service" % m.lit())
        if {"d", "F", "T", "json", "upload-file", "form", "form-string", "K", "config"} & set(fl) or \
                any(f.startswith("data") for f in fl):
            raise Block("curl with a request body, upload or config file")
        if {"O", "J", "remote-name", "remote-name-all", "remote-header-name"} & set(fl):
            raise Block("curl -O/-J writes into the current directory; use -o <scratch path>")
        for k in ("o", "output", "D", "dump-header", "c", "cookie-jar", "trace", "trace-ascii", "stderr", "output-dir"):
            for w in vals.get(k, []):
                if w.lit() != "-":
                    self.need_scratch(w, st, "curl -" + k)

    def run_wget(self, args, st):
        fl, vals, pos = split_opts(args, "OPoaeTtwUiBIXQ", ("output-document", "directory-prefix", "output-file",
                                                           "append-output", "post-data", "post-file", "method",
                                                           "body-data", "body-file"))
        if {"post-data", "post-file", "method", "body-data", "body-file"} & set(fl):
            raise Block("wget with a request body or explicit method")
        paths = vals.get("O", []) + vals.get("output-document", [])
        dirs = vals.get("P", []) + vals.get("directory-prefix", [])
        logs = vals.get("o", []) + vals.get("a", []) + vals.get("output-file", []) + vals.get("append-output", [])
        if "spider" not in fl and not paths and not dirs:
            raise Block("wget writes into the current directory; use -O <scratch path> or -O -")
        for w in paths:
            if w.lit() != "-":
                self.need_scratch(w, st, "wget -O")
        for w in dirs + logs:
            self.need_scratch(w, st, "wget")

    # -- git
    GIT_READ = {
        "status", "diff", "log", "show", "rev-parse", "rev-list", "ls-files", "ls-tree", "cat-file", "blame",
        "annotate", "grep", "describe", "name-rev", "merge-base", "show-ref", "for-each-ref", "shortlog",
        "whatchanged", "diff-tree", "diff-index", "diff-files", "ls-remote", "check-ignore", "check-attr",
        "count-objects", "var", "version", "help", "show-branch", "range-diff", "cherry", "verify-commit",
        "verify-tag", "fsck", "patch-id", "get-tar-commit-id", "stripspace", "column", "grep", "fetch",
        "archive", "format-patch", "merge-tree", "ls-remote", "unpack-file", "rerere-status",
    }

    def git_allows(self, global_opts, sub, rest, st):
        """Extension point (contract 12.6): asked only for a git sub-command that is NOT on the
        read-only list, just before it is blocked. True lets it run; the subclass then owns every
        check of that command (its global options `global_opts`, e.g. `-C <dir>`, and its
        arguments `rest`). It may also raise Block. The read-only guard allows nothing more."""
        return False

    def run_git(self, args, st):
        i, n = 0, len(args)
        while i < n:
            t = args[i].lit()
            if t in ("-C", "--git-dir", "--work-tree", "--namespace", "--super-prefix", "--config-env"):
                i += 2
            elif t == "-c" or t.startswith("-c") and len(t) > 2 and "=" in t and not t.startswith("--"):
                kv = args[i + 1].lit() if t == "-c" and i + 1 < n else t[2:]
                key = kv.split("=", 1)[0].lower()
                if re.match(r"^(alias\.|core\.|include|credential\.|filter\.|diff\.external|pager\.|"
                            r"gpg\.|http\.|url\.|protocol\.|uploadpack\.|receive\.|safe\.)", key):
                    raise Block("git -c %s can run commands or redirect git" % key)
                i += 2 if t == "-c" else 1
            elif t.startswith("-") and t != "-":
                i += 1
            else:
                break
        if i >= n:
            return
        sub = args[i].lit()
        rest = args[i + 1:]
        rt = [a.lit() for a in rest]
        if sub not in self.GIT_READ and sub not in ("branch", "tag", "remote", "config", "stash", "worktree",
                                                     "reflog", "notes", "submodule"):
            if self.git_allows(args[:i], sub, rest, st):
                return
            raise Block("git %s is not on the read-only list (git state changes are blocked)" % sub)
        if any(t == "--output" or t.startswith("--output=") or t == "-o" and sub in ("diff", "log", "show") for t in rt):
            raise Block("git %s --output writes a file" % sub)
        if sub == "grep" and any(t.startswith("-O") or t == "--open-files-in-pager" or t.startswith("--open-files-in-pager=") for t in rt):
            raise Block("git grep -O runs a program")
        if sub == "fetch" and any(":" in t for t in rt):
            raise Block("git fetch with a refspec can overwrite a local ref")
        if sub == "format-patch" and "--stdout" not in rt:
            raise Block("git format-patch writes files; pass --stdout")
        if sub == "archive" and any(t in ("-o",) or t.startswith("--output") for t in rt):
            raise Block("git archive -o writes a file; pipe it to tar -C <scratch> instead")
        if sub == "branch":
            flags = {t for t in rt if t.startswith("-")}
            writers = {"-d", "-D", "-m", "-M", "-c", "-C", "-f", "--delete", "--move", "--copy", "--force", "-u",
                       "--set-upstream-to", "--unset-upstream", "--edit-description", "-t", "--track", "--no-track",
                       "--create-reflog", "--recurse-submodules"}
            for f in flags:
                if f in writers or f.startswith("--set-upstream-to=") or re.match(r"^-[a-zA-Z]*[dDmMcCfut]", f) and not f.startswith("--") and not re.match(r"^-[avrilq]+$", f):
                    raise Block("git branch %s changes branches" % f)
            listy = {"--list", "-l", "--contains", "--no-contains", "--merged", "--no-merged", "--points-at"}
            if [t for t in rt if not t.startswith("-")] and not (flags & listy):
                raise Block("git branch <name> creates a branch")
        elif sub == "tag":
            writers = {"-a", "-s", "-u", "-d", "-f", "-m", "-F", "-e", "--delete", "--force", "--sign",
                       "--annotate", "--create-reflog", "--local-user", "--message", "--file", "--edit"}
            flags = {t for t in rt if t.startswith("-")}
            if flags & writers:
                raise Block("git tag changes tags")
            listy = {"-l", "--list", "--contains", "--no-contains", "--points-at", "--merged", "--no-merged", "-v", "--verify"}
            if [t for t in rt if not t.startswith("-")] and not (flags & listy):
                raise Block("git tag <name> creates a tag")
        elif sub == "remote":
            words = [t for t in rt if not t.startswith("-")]
            if words and words[0] not in ("show", "get-url"):
                raise Block("git remote %s changes remotes" % words[0])
        elif sub == "config":
            readers = {"--get", "--get-all", "--get-regexp", "--get-urlmatch", "--list", "-l", "get", "list"}
            writers = {"--add", "--unset", "--unset-all", "--replace-all", "--edit", "-e", "--rename-section",
                       "--remove-section", "set", "unset", "edit", "rename-section", "remove-section"}
            if set(rt) & writers or not set(rt) & readers:
                raise Block("git config is allowed only to read")
        elif sub == "stash":
            if not rt or rt[0] not in ("list", "show"):
                raise Block("git stash changes the stash or the worktree")
        elif sub == "worktree":
            if not rt or rt[0] != "list":
                raise Block("git worktree %s changes worktrees" % (rt[0] if rt else ""))
        elif sub == "reflog":
            if rt and rt[0] not in ("show", "exists") and not rt[0].startswith("-"):
                raise Block("git reflog %s rewrites the reflog" % rt[0])
        elif sub == "notes":
            if not rt or rt[0] not in ("list", "show"):
                raise Block("git notes changes notes")
        elif sub == "submodule":
            if not rt or rt[0] not in ("status", "summary"):
                raise Block("git submodule changes submodules")

    # -- forge CLIs
    GH_VERBS = {"view", "list", "ls", "diff", "status", "checks", "watch", "get", "search"}

    def _api_check(self, tool, args):
        t = [a.lit() for a in args]
        method = None
        has_body = False
        for k, x in enumerate(t):
            lx = x.lower()
            if x in ("-X", "--method") and k + 1 < len(t):
                method = t[k + 1].upper()
            elif x.startswith("--method="):
                method = x.split("=", 1)[1].upper()
            elif x.startswith("-X") and len(x) > 2:
                method = x[2:].lstrip("=").upper()
            elif x in ("-f", "-F", "--field", "--raw-field", "--input", "-d", "--data") or \
                    re.match(r"^(-[fFd].+|--(field|raw-field|input|data)=.*)$", x):
                has_body = True
            if "mutation" in lx:
                raise Block("%s api: GraphQL mutation" % tool)
            if "method-override" in lx:
                raise Block("%s api: method override header" % tool)
        if method is not None and method != "GET":
            raise Block("%s api with method %s is a forge write" % (tool, method))
        if method is None and has_body:
            raise Block("%s api with body fields implies POST; a forge write" % tool)

    def run_gh(self, args):
        t = [a.lit() for a in args]
        pos, i = [], 0
        while i < len(t):
            if t[i] in ("-R", "--repo", "--hostname"):
                i += 2
                continue
            if t[i].startswith("-"):
                i += 1
                continue
            pos.append(t[i])
            i += 1
        if "api" in pos[:1]:
            return self._api_check("gh", args[1:] if t and t[0] == "api" else [a for a in args if a.lit() != "api"])
        if not pos:
            return
        group = pos[0]
        if group in ("search", "status", "browse", "help", "version", "completion"):
            return
        verb = pos[1] if len(pos) > 1 else None
        if verb is None:
            if any(x in ("--help", "-h") for x in t):
                return
            raise Block("gh %s without a read verb" % group)
        if group in ("auth",) and verb == "status":
            return
        if verb in self.GH_VERBS:
            return
        raise Block("gh %s %s is not a read verb (forge writes are blocked)" % (group, verb))

    TEA_VERBS = {"list", "ls", "view", "details", "show"}

    def run_tea(self, args):
        t = [a.lit() for a in args]
        pos, i = [], 0
        while i < len(t):
            if t[i] in ("-l", "--login", "-r", "--repo", "-o", "--output", "-f", "--fields") and t[i] != "-f":
                i += 2
                continue
            if t[i].startswith("-"):
                i += 1
                continue
            pos.append(t[i])
            i += 1
        if not pos:
            return
        group = pos[0]
        if group == "api":
            return self._api_check("tea", args)
        if group in ("open", "o", "whoami", "help", "version") and len(pos) == 1:
            return
        read_groups = ("issues", "issue", "i", "pulls", "pull", "pr", "releases", "release", "r",
                       "labels", "label", "milestones", "milestone", "ms", "repos", "repo", "branches",
                       "branch", "b", "times", "t", "organizations", "organization", "org", "logins",
                       "login", "notifications", "notification", "n")
        if group not in read_groups:
            raise Block("tea %s is not a read command" % group)
        if len(pos) == 1:
            return
        verb = pos[1]
        if verb in self.TEA_VERBS or re.match(r"^#?\d+$", verb):
            return
        raise Block("tea %s %s is not a read verb (forge writes are blocked)" % (group, verb))


# --------------------------------------------------------------------------- entry points

def find_worktree(cwd):
    p = cwd
    while True:
        if os.path.exists(os.path.join(p, ".git")):
            return real(p)
        parent = os.path.dirname(p)
        if parent == p:
            return None
        p = parent


def card_id(payload):
    """The card id that the hook input names, or None."""
    extra = payload.get("extra")
    tid = extra.get("kanban_task_id") if isinstance(extra, dict) else None
    if not isinstance(tid, str) or not re.match(r"^[A-Za-z0-9][A-Za-z0-9_.-]*$", tid) or tid in (".", ".."):
        return None
    return tid


def card_tmpdir(payload, environ):
    """The directory that the startup command of the card sets as `TMPDIR`, or None (contract 12.43).

    The value stays in the shell of the card. The environment of the hook still has the root of the profile."""
    tid = card_id(payload)
    board, root = environ.get("HERMES_KANBAN_BOARD"), environ.get("TMPDIR")
    if not (tid and board and root):
        return None
    path = posixpath.join(root, "card-%s-%s" % (board, tid))
    return path if os.path.isdir(path) else None


def seconds(value):
    """The number that Hermes reads from `value`, or None when it is no number (contract 12.159)."""
    if isinstance(value, (int, float)):
        return value
    if not isinstance(value, str):
        return None
    # Hermes reads a whole number with `int`. `float` makes a number of more than 308 digits infinite (contract 12.162).
    try:
        return int(value)
    except ValueError:
        pass
    try:
        number = float(value)
    except ValueError:
        return None
    return number if math.isfinite(number) else None


def in_background(args, environ):
    """True when `background` or `timeout` starts the `terminal` call in the background (contract 12.157).

    Such a command does not get the values that an earlier call exported."""
    try:
        limit = int(environ.get("TERMINAL_MAX_FOREGROUND_TIMEOUT", ""))
    except ValueError:
        limit = 600
    # Hermes changes only the texts `true` and `false` to a boolean, after the hook ran. It keeps each other value and asks
    # `if not background`, so a text such as `no` starts the command in the background (contract 12.161).
    background = args.get("background")
    if isinstance(background, str) and background.strip().lower() == "false":
        background = False
    timeout = seconds(args.get("timeout"))
    return bool(background or timeout is not None and timeout > limit)


def background_readings(args, environ):
    """The ways in which Hermes can run the `terminal` call: False in the foreground, True in the background.

    The `&` at the end of a command can be a `\\&` or a part of a comment, and the command then runs in the foreground.
    So such a command has both readings, the foreground first (contract 12.162)."""
    if in_background(args, environ):
        return (True,)
    command = args["command"].rstrip()
    if command.endswith("&") and not command.endswith("&&"):
        return (False, True)
    return (False,)


def task_workspace(cwd, payload, environ):
    """The card's own Kanban scratch workspace, or None.

    Hermes runs a dispatched worker with cwd = `<board root>/workspaces/<task id>`
    (hermes_cli/kanban_db_workspace.py:801-802; default board `<root>/kanban/workspaces/<id>`,
    other boards `<root>/kanban/boards/<slug>/workspaces/<id>`, kanban_db.py:569-573) and the hook
    payload carries `extra.kanban_task_id` (agent/shell_hooks.py:96-110, empty unless this is
    the dispatcher-owned worker). Both must agree: cwd's last component is that id, its parent is
    `workspaces`, and that sits in the board layout (or HERMES_KANBAN_WORKSPACES_ROOT).
    """
    tid = card_id(payload)
    if tid is None or posixpath.basename(cwd) != tid:
        return None
    parent = posixpath.dirname(cwd)
    if posixpath.basename(parent) != "workspaces":
        return None
    pin = environ.get("HERMES_KANBAN_WORKSPACES_ROOT", "").strip()
    grand = posixpath.dirname(parent)
    ok = (pin and real(os.path.expanduser(pin)) == parent) \
        or posixpath.basename(grand) == "kanban" \
        or (posixpath.basename(posixpath.dirname(grand)) == "boards"
            and posixpath.basename(posixpath.dirname(posixpath.dirname(grand))) == "kanban")
    return cwd if ok else None


def scratch_roots(environ):
    roots = []
    for v in (environ.get("TMPDIR"), "/tmp", "/var/tmp"):
        if v:
            roots.append(v)
    roots.extend(r for r in environ.get("ISSUE_FLOW_GUARD_SCRATCH", "").split(":") if r)
    return roots


def patch_paths(args):
    paths = []
    if isinstance(args.get("path"), str) and args["path"]:
        paths.append(args["path"])
    body = args.get("patch")
    if isinstance(body, str):
        for m in re.finditer(r"^\*\*\* (?:Update|Add|Delete) File:\s*(.+?)\s*$|^\*\*\* Move to:\s*(.+?)\s*$",
                             body, re.M):
            paths.append(m.group(1) or m.group(2))
        for m in re.finditer(r"^(?:---|\+\+\+) (?:[ab]/)?(\S+)", body, re.M):
            if m.group(1) != "/dev/null":
                paths.append(m.group(1))
    return paths


def process_input(tool, args):
    """The reason to block a `process_manage` call that sends input to a running program, else None."""
    action = args.get("action")
    if action in PROCESS_INPUT:
        return "%s %s sends input to a program that this guard cannot inspect" % (tool, action)
    return None


def connection_change(args):
    """The reason to block a `manage_connections` call that changes an account or a server, else None."""
    # Hermes reads the action in this way, so a missing action is `status` (tools/connectors/tool.py).
    action = str(args.get("action") or "status").strip().lower()
    if action != "status":
        return "%s %s changes the accounts or servers of this machine" % (CONNECTION_TOOL, action)
    return None


def evaluate(payload, environ=None, roots=None, profile_home=None):
    """Return a block reason (str) or None to allow. Raises nothing but returns a reason on error."""
    environ = os.environ if environ is None else environ
    try:
        if not isinstance(payload, dict):
            return "hook input is not a JSON object"
        tool = payload.get("tool_name")
        if not isinstance(tool, str) or not tool:
            return "hook input has no tool_name"
        if tool not in GUARDED_TOOLS:
            return None
        if tool in ALWAYS_BLOCKED_TOOLS:
            return "%s is blocked on a read-only role: %s" % (tool, ALWAYS_BLOCKED_TOOLS[tool])
        if tool in BROWSER_TOOLS:
            if os.path.basename(PROFILE_HOME if profile_home is None else profile_home) in BROWSER_ROLES:
                return None
            return "%s is blocked on a read-only role: %s" % (tool, BROWSER_TOOLS[tool])
        args = payload.get("tool_input")
        if not isinstance(args, dict):
            return "tool_input missing or not an object for %s" % tool
        if tool in PROCESS_TOOLS:
            return process_input(tool, args)
        if tool == CONNECTION_TOOL:
            return connection_change(args)
        cwd = payload.get("cwd")
        if not isinstance(cwd, str) or not cwd:
            cwd = os.getcwd()
        cwd = real(cwd)
        wd = args.get("workdir")
        start = real(wd) if tool == "terminal" and isinstance(wd, str) and wd.startswith("/") else cwd
        rts = scratch_roots(environ) if roots is None else list(roots)
        worktree = find_worktree(cwd)
        # No git worktree at the working directory: a Kanban scratch workspace, a tmp dir or
        # any plain directory. Nothing is a worktree to exclude; a write is allowed only
        # under a scratch root. A cwd inside a scratch root is covered by that root, a cwd
        # outside every root gets no write access at all. The one addition is the card's
        # own scratch workspace, when the hook input identifies it (it may even sit below a
        # git repository that contains the Hermes home; a .git in the workspace itself wins).
        if worktree is None or worktree != cwd:
            ws = task_workspace(cwd, payload, environ)
            if ws:
                rts = rts + [ws]
                worktree = None
        if tool in ("write_file", "patch"):
            paths = patch_paths(args)
            if not paths:
                return "%s without a path that can be checked" % tool
            g = Guard(start, rts, worktree, environ)
            st = State(start)
            for p in paths:
                g.need_scratch(Word(p, [], True), st, tool)
            return None
        cmd = args.get("command")
        if not isinstance(cmd, str):
            return "terminal call without a command string"
        # The first refusal ends the call. A new Guard and a new State keep nothing of the reading before.
        for background in background_readings(args, environ):
            g = Guard(start, rts, worktree, environ)
            card = None if background else card_tmpdir(payload, environ)
            st = State(start, {"TMPDIR": card} if card else None)
            g.analyze_text(cmd, st)
            g.check_tmpdir(st)
        return None
    except Block as exc:
        return str(exc)
    except RecursionError:
        return "command too deeply nested to inspect"
    except Exception as exc:  # fail closed
        return "guard error (%s: %s)" % (type(exc).__name__, exc)


def main():
    try:
        raw = sys.stdin.read()
        payload = json.loads(raw)
    except Exception as exc:
        reason = "unreadable hook input (%s)" % type(exc).__name__
    else:
        reason = evaluate(payload)
    if reason is None:
        return 0
    message = ("issue-flow read-only guard: %s. The checker never writes to the worktree, git or the forge; "
               "write scratch files only under the directory from `mktemp -d`." % reason)
    sys.stdout.write(json.dumps({"action": "block", "message": message}) + "\n")
    sys.stderr.write(message + "\n")
    return BLOCK_EXIT


if __name__ == "__main__":
    sys.exit(main())
