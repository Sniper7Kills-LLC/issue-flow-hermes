#!/usr/bin/env python3
"""The state of a plan, kept in docs/specs/planning.json of the clone (contract 12.37).

    plan-state.py show   [--path DIR]
    plan-state.py set    [--path DIR] --stage survey|interview|writing|review|approved
                         [--waiting-for answers|approval|nothing] [--next TEXT]
                         [--spec-commit SHA|none] [--skill project-planner|project-inherit]
    plan-state.py ask    [--path DIR] --text TEXT
    plan-state.py answer [--path DIR] --id Q1 --text TEXT [--assumed]
    plan-state.py resume [--path DIR]

DIR is the root of the clone, by default the current directory. The skills project-planner and
project-inherit use this script when they work without a planning room. A hand-off writes the first
file into a new repository (contract 12.52). After the first file, this script is the only writer,
so a new session can go on with the plan of another one. When another machine owns the project,
only show and resume run (contract 12.51).

Success: exit 0 and one JSON object on one line. Failure: exit 1 (2 for a wrong option) and one line
on stderr that starts with `plan-state.py: `. The git executable is $ISSUE_FLOW_GIT_BIN, by default `git`.
"""

import argparse
import datetime
import fcntl
import json
import os
import re
import stat
import subprocess
import sys
import tempfile
from contextlib import contextmanager
from pathlib import Path

FILE = "docs/specs/planning.json"
LOCAL_FILE = ".issue-flow.hermes.local.json"
READ_COMMANDS = ("show", "resume")      # they also run on a machine that does not own the project
SKILLS = ("project-planner", "project-inherit")
STAGES = ("survey", "interview", "writing", "review", "approved")
WAITING = ("answers", "approval")
STAGE_TEXT = {
    "survey": "The skill {skill} looks at the repository before it asks the operator.",
    "interview": "The skill {skill} asks the operator questions.",
    "writing": "The skill {skill} writes the spec.",
    "review": "The spec of the skill {skill} is ready. The operator approves or revises it.",
    "approved": "The operator approved the spec of the skill {skill}. This plan is finished.",
}
WAITING_TEXT = {
    None: "The plan waits for nothing.",
    "answers": "The plan waits for the answers of the operator.",
    "approval": "The plan waits for the approval of the operator.",
}


class PlanError(Exception):
    pass


# scripts/projects.py has the same function, because it is installed without the skills. A test compares both.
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


def root_of(args):
    root = Path(args.path)
    if not root.is_dir():
        raise PlanError(f"no such directory: {root}")
    return root


def need_owner(root):
    """Refuse a write when the local settings file names another machine as the owner (contract 12.51)."""
    try:
        data = json.loads((root / LOCAL_FILE).read_text(encoding="utf-8"))
    except FileNotFoundError:
        return
    except OSError as error:
        raise PlanError(f"cannot read {LOCAL_FILE}: {error.strerror}")
    except ValueError:
        raise PlanError(f"cannot read {LOCAL_FILE}: it is not JSON")
    owner = data.get("owner") if isinstance(data, dict) else None
    if owner and owner != "local":
        # The words of cards.py (contract 12.20), so that the operator reads one text for one fact.
        raise PlanError(f"owner: this project is owned by machine {owner!r}; run its cards there")


def load(root):
    """The state, or None without a file. A file that is not valid raises PlanError."""
    path = root / FILE
    try:
        if not stat.S_ISREG(path.lstat().st_mode):
            raise PlanError(f"{FILE} is not valid: it is not a regular file")
        data = json.loads(path.read_text(encoding="utf-8"))
    except (FileNotFoundError, NotADirectoryError):
        return None
    except OSError as error:
        raise PlanError(f"cannot read {FILE}: {error.strerror}")
    except (ValueError, RecursionError):
        raise PlanError(f"{FILE} is not valid: it is not JSON")
    problem = planning_problem(data)
    if problem:
        raise PlanError(f"{FILE} is not valid: {problem}")
    return data


def save(root, data):
    """Write a temporary file in the same directory and rename it, so that a reader never sees half a file."""
    data["updatedAt"] = datetime.datetime.now(datetime.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    path = root / FILE
    # The leading dot keeps a temporary file out of `state.spec` of projects.py.
    handle, tmp = tempfile.mkstemp(prefix=".planning.json.", suffix=".tmp", dir=path.parent)
    try:
        with os.fdopen(handle, "w", encoding="utf-8") as out:
            json.dump(data, out, indent=2, ensure_ascii=False)
            out.write("\n")
            out.flush()
            os.fsync(out.fileno())
        os.chmod(tmp, 0o644)
        os.replace(tmp, path)
    except BaseException:
        os.unlink(tmp)
        raise


@contextmanager
def locked(root):
    """Hold the lock of docs/specs. A session can start several calls at once, and none may lose a question."""
    fd = os.open((root / FILE).parent, os.O_RDONLY | os.O_DIRECTORY)
    try:
        fcntl.flock(fd, fcntl.LOCK_EX)
        yield
    finally:
        os.close(fd)


def check_text(value, option):
    try:
        value.encode("utf-8")
    except UnicodeEncodeError:
        raise PlanError(f"{option} is not UTF-8 text")
    if not value.strip():
        raise PlanError(f"{option} is empty")
    return value.strip()


def last_spec_commit(root):
    """The last commit that changed docs/specs/spec.md, or None: no commit has it, or this is no repository."""
    try:
        result = subprocess.run([os.environ.get("ISSUE_FLOW_GIT_BIN") or "git", "-C", str(root), "log", "-1",
                                 "--format=%H", "--", "docs/specs/spec.md"],
                                capture_output=True, text=True, stdin=subprocess.DEVNULL)
    except OSError:
        return None
    return result.stdout.strip() or None if result.returncode == 0 else None


# ---- commands -------------------------------------------------------------------------------

def cmd_show(args):
    return load(root_of(args)) or {"state": None}


def cmd_set(args):
    root = root_of(args)
    changes = {"stage": args.stage}
    if args.skill:
        changes["skill"] = args.skill
    if args.waiting_for:
        changes["waitingFor"] = None if args.waiting_for == "nothing" else args.waiting_for
    if args.next is not None:
        changes["next"] = check_text(args.next, "--next")
        if len(changes["next"].splitlines()) > 1:
            raise PlanError("--next is not one line of text")
    if args.spec_commit is not None:
        if args.spec_commit != "none" and not re.fullmatch(r"[0-9a-f]{40}|[0-9a-f]{64}", args.spec_commit):
            raise PlanError("--spec-commit is not a full commit id or none")
        changes["specCommit"] = None if args.spec_commit == "none" else args.spec_commit
    if load(root) is None and not args.skill:
        raise PlanError(f"there is no {FILE}; give --skill")
    (root / FILE).parent.mkdir(parents=True, exist_ok=True)
    with locked(root):
        data = load(root) or {"version": 1, "skill": args.skill, "stage": args.stage, "waitingFor": None,
                              "questions": [], "specCommit": None, "next": ""}
        data.update(changes)
        save(root, data)
    return data


@contextmanager
def existing(root):
    """The state under the lock, for a command that needs a file; the caller changes it, and it is saved."""
    missing = PlanError(f"there is no {FILE}; run set first")
    if load(root) is None:
        raise missing
    with locked(root):
        data = load(root)
        if data is None:
            raise missing
        yield data
        save(root, data)


def cmd_ask(args):
    text = check_text(args.text, "--text")
    with existing(root_of(args)) as data:
        name = f"Q{max((int(q['id'][1:]) for q in data['questions']), default=0) + 1}"
        data["questions"].append({"id": name, "text": text, "status": "open", "answer": None})
    return {"id": name}


def cmd_answer(args):
    text = check_text(args.text, "--text")
    with existing(root_of(args)) as data:
        question = next((q for q in data["questions"] if q["id"] == args.id), None)
        if question is None:
            raise PlanError(f"no question {args.id} in {FILE}")
        question.update(status="assumed" if args.assumed else "answered", answer=text)
    return {"id": args.id, "status": question["status"]}


def cmd_resume(args):
    root = root_of(args)
    data = load(root)
    if data is None:
        return {"text": f"There is no {FILE}. No plan was started here."}
    waiting = [q for q in data["questions"] if q["status"] == "open"]
    settled = [q for q in data["questions"] if q["status"] != "open"]
    lines = [f"The plan is at the stage {data['stage']}. {STAGE_TEXT[data['stage']].format(skill=data['skill'])}",
             WAITING_TEXT[data["waitingFor"]],
             f"Open questions: {len(waiting)}."]
    lines += [f"{q['id']}: {q['text']}" for q in waiting]
    lines.append(f"Answers so far: {len(settled)}." + (" Do not ask these questions again." if settled else ""))
    for q in settled:
        lines += [f"{q['id']}: {q['text']}",
                  f"{'Answer' if q['status'] == 'answered' else 'Assumed answer'}: {q['answer']}"]
    lines.append(f"Next step: {data['next']}" if data["next"] else "The next step is not recorded.")
    lines.append(f"This state was written at {data['updatedAt']}.")
    if last_spec_commit(root) != data["specCommit"]:
        lines.append("The spec changed after this state was written.")
    return {"text": "\n".join(lines)}


class Parser(argparse.ArgumentParser):
    def error(self, message):
        print(f"plan-state.py: {message}", file=sys.stderr)
        sys.exit(2)


def build_parser():
    parser = Parser(prog="plan-state.py", description=__doc__.splitlines()[0])
    commands = parser.add_subparsers(dest="command", required=True)

    def command(name, function):
        p = commands.add_parser(name)
        p.add_argument("--path", default=".", help="root of the clone, default: the current directory")
        p.set_defaults(function=function)
        return p

    command("show", cmd_show)
    p = command("set", cmd_set)
    p.add_argument("--stage", required=True, choices=STAGES)
    p.add_argument("--waiting-for", choices=WAITING + ("nothing",))
    p.add_argument("--next")
    p.add_argument("--spec-commit")
    p.add_argument("--skill", choices=SKILLS)
    p = command("ask", cmd_ask)
    p.add_argument("--text", required=True)
    p = command("answer", cmd_answer)
    p.add_argument("--id", required=True)
    p.add_argument("--text", required=True)
    p.add_argument("--assumed", action="store_true")
    command("resume", cmd_resume)
    return parser


def main(argv=None):
    args = build_parser().parse_args(argv)
    try:
        if args.command not in READ_COMMANDS:
            need_owner(root_of(args))
        out = args.function(args)
    except PlanError as error:
        print(f"plan-state.py: {error}".replace("\n", " "), file=sys.stderr)
        sys.exit(1)
    except OSError as error:
        print(f"plan-state.py: cannot write {FILE}: {error.strerror}", file=sys.stderr)
        sys.exit(1)
    print(json.dumps(out))


if __name__ == "__main__":
    main()
