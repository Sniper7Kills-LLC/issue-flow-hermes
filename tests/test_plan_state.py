"""Tests for skills/project-planner/scripts/plan-state.py (contract 12.37).

The script runs as a program against a temporary directory. No test uses a network.
"""

import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
SCRIPT = ROOT / "skills" / "project-planner" / "scripts" / "plan-state.py"
SHA = "0123456789abcdef0123456789abcdef01234567"
CHANGED = "The spec changed after this state was written."
NOT_VALID = "plan-state.py: docs/specs/planning.json is not valid: "
IMPOSSIBLE_TIME = "2026-13-40T25:61:00Z"  # It has the right shape, but no calendar has it.


def state(**changes):
    """A valid state at the stage review: two answered questions, one open question."""
    return dict({
        "version": 1, "skill": "project-planner", "stage": "review", "waitingFor": "approval",
        "questions": [
            {"id": "Q1", "text": "Who uses it?", "status": "answered", "answer": "Shop owners in Zürich."},
            {"id": "Q2", "text": "Which database?", "status": "answered", "answer": "SQLite, because one shop is small."},
            {"id": "Q3", "text": "Must it work offline?\nSome shops have no network.", "status": "open", "answer": None}],
        "specCommit": None, "next": "Ask the operator to approve or revise the spec.",
        "updatedAt": "2026-01-31T12:00:00Z"}, **changes)


def question(**changes):
    return [dict({"id": "Q1", "text": "T", "status": "open", "answer": None}, **changes)]


def without(key):
    return {k: v for k, v in state().items() if k != key}


# (the text of the file, the problem). tests/test_projects.py reads the same list for `state.planning`.
INVALID = [
    ("", "it is not JSON"),
    ("{", "it is not JSON"),
    ("[" * 200000, "it is not JSON"),
    ("[]", "it is not a JSON object"),
    (json.dumps(state(version=2)), "version is not 1"),
    (json.dumps(state(version=True)), "version is not 1"),
    (json.dumps(state(skill="other")), "skill is not project-planner or project-inherit"),
    (json.dumps(state(stage="done")), "stage is not survey, interview, writing, review or approved"),
    (json.dumps(state(stage=["review"])), "stage is not survey, interview, writing, review or approved"),
    (json.dumps(state(waitingFor="nothing")), "waitingFor is not null, answers or approval"),
    (json.dumps(without("waitingFor")), "waitingFor is not null, answers or approval"),
    (json.dumps(state(questions={})), "questions is not a list"),
    (json.dumps(state(questions=["T"])), "question 1 of the list is not an object"),
    (json.dumps(state(questions=question(id="1"))), "question 1 of the list has no id such as Q1"),
    (json.dumps(state(questions=question() * 2)), "the id Q1 is there twice"),
    (json.dumps(state(questions=question(text=" "))), "Q1 has no text"),
    (json.dumps(state(questions=question(status="closed"))), "the status of Q1 is not open, answered or assumed"),
    (json.dumps(state(questions=question(answer="A"))), "Q1 is open, but its answer is not null"),
    (json.dumps(state(questions=question(status="answered"))), "Q1 is answered, but has no answer"),
    (json.dumps(state(questions=question(status="assumed", answer=""))), "Q1 is assumed, but has no answer"),
    (json.dumps(state(specCommit="abc")), "specCommit is not null or a full commit id"),
    (json.dumps(without("specCommit")), "specCommit is not null or a full commit id"),
    (json.dumps(state(next=None)), "next is not one line of text"),
    (json.dumps(state(next="a\nb")), "next is not one line of text"),
    (json.dumps(state(updatedAt="today")), "updatedAt is not a UTC time such as 2026-01-31T12:00:00Z"),
    (json.dumps(state(updatedAt="2026-1-31T12:00:00Z")), "updatedAt is not a UTC time such as 2026-01-31T12:00:00Z"),
    (json.dumps(state(updatedAt=IMPOSSIBLE_TIME)), "updatedAt is not a UTC time such as 2026-01-31T12:00:00Z"),
    (json.dumps(state(updatedAt="2026-02-29T12:00:00Z")), "updatedAt is not a UTC time such as 2026-01-31T12:00:00Z"),
]


class Base(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="plan-state-test-")).resolve()
        self.addCleanup(shutil.rmtree, self.tmp)
        self.clone = self.tmp / "clone"
        self.clone.mkdir()
        self.file = self.clone / "docs" / "specs" / "planning.json"
        # A temporary directory inside a repository must not lend that repository to the clone.
        self.env = dict(os.environ, GIT_CEILING_DIRECTORIES=str(self.tmp))

    def run_script(self, *args, cwd=None):
        return subprocess.run([sys.executable, "-B", str(SCRIPT), *args], capture_output=True, text=True,
                              cwd=str(cwd or self.clone), env=self.env)

    def ok(self, *args, cwd=None):
        r = self.run_script(*args, cwd=cwd)
        self.assertEqual((r.returncode, r.stderr), (0, ""))
        self.assertEqual(r.stdout.count("\n"), 1, r.stdout)
        return json.loads(r.stdout)

    def fails(self, *args, text, code=1):
        r = self.run_script(*args)
        self.assertEqual((r.returncode, r.stdout, r.stderr), (code, "", text + "\n"))

    def write(self, data):
        self.file.parent.mkdir(parents=True, exist_ok=True)
        self.file.write_text(data if isinstance(data, str) else json.dumps(data), encoding="utf-8")

    def stored(self, **expected):
        """Assert the whole file, with a time of the right form in updatedAt."""
        data = json.loads(self.file.read_text(encoding="utf-8"))
        self.assertRegex(data["updatedAt"], r"^\d{4}-\d\d-\d\dT\d\d:\d\d:\d\dZ$")
        self.assertEqual(data, dict(expected, updatedAt=data["updatedAt"]))
        self.assertEqual([p.name for p in self.file.parent.iterdir()], ["planning.json"], "no temporary file is left")
        return data

    def resume(self):
        out = self.ok("resume")
        self.assertEqual(list(out), ["text"])
        return out["text"]


class Commands(Base):
    def test_the_whole_file_after_each_command(self):
        self.assertEqual(self.ok("show"), {"state": None})
        self.assertFalse(self.file.parent.exists(), "show writes nothing")

        out = self.ok("set", "--stage", "survey", "--skill", "project-inherit")
        want = {"version": 1, "skill": "project-inherit", "stage": "survey", "waitingFor": None, "questions": [],
                "specCommit": None, "next": ""}
        self.assertEqual(out, self.stored(**want))

        out = self.ok("set", "--stage", "interview", "--waiting-for", "answers", "--next", "Ask Q1.",
                      "--spec-commit", SHA, "--skill", "project-planner")
        want.update(skill="project-planner", stage="interview", waitingFor="answers", next="Ask Q1.", specCommit=SHA)
        self.assertEqual(out, self.stored(**want))

        self.assertEqual(self.ok("ask", "--text", "Who is it for, \"Zürich\"?"), {"id": "Q1"})
        want["questions"].append({"id": "Q1", "text": "Who is it for, \"Zürich\"?", "status": "open", "answer": None})
        self.stored(**want)

        self.assertEqual(self.ok("ask", "--text", "Which database?"), {"id": "Q2"})
        want["questions"].append({"id": "Q2", "text": "Which database?", "status": "open", "answer": None})
        self.stored(**want)

        self.assertEqual(self.ok("answer", "--id", "Q1", "--text", "The shop's owner."),
                         {"id": "Q1", "status": "answered"})
        want["questions"][0].update(status="answered", answer="The shop's owner.")
        self.stored(**want)

        self.assertEqual(self.ok("answer", "--id", "Q2", "--text", "SQLite", "--assumed"),
                         {"id": "Q2", "status": "assumed"})
        want["questions"][1].update(status="assumed", answer="SQLite")
        self.stored(**want)

        # An option that is not given keeps its value.
        out = self.ok("set", "--stage", "writing")
        want.update(stage="writing")
        self.assertEqual(out, self.stored(**want))

        out = self.ok("set", "--stage", "review", "--waiting-for", "nothing", "--spec-commit", "none")
        want.update(stage="review", waitingFor=None, specCommit=None)
        self.assertEqual(out, self.stored(**want))

        before = self.file.read_bytes()
        self.assertEqual(self.ok("show"), json.loads(before))
        self.resume()
        self.assertEqual(self.file.read_bytes(), before, "show and resume write nothing")

    def test_a_second_answer_replaces_the_first(self):
        for status in ("assumed", "answered"):
            with self.subTest(first=status):
                self.write(state(questions=question(status=status, answer="SQLite")))
                self.ok("answer", "--id", "Q1", "--text", "Postgres")
                self.stored(**state(questions=question(status="answered", answer="Postgres")))

    def test_ask_never_uses_an_id_again_and_an_unknown_key_stays(self):
        self.write(state(questions=question(id="Q7"), extra=1))
        self.assertEqual(self.ok("ask", "--text", "New?"), {"id": "Q8"})
        self.stored(**state(questions=question(id="Q7") + question(id="Q8", text="New?"), extra=1))

    def test_path_names_the_clone(self):
        other = self.tmp / "elsewhere"
        other.mkdir()
        path = ("--path", str(self.clone))
        self.ok("set", *path, "--stage", "survey", "--skill", "project-planner", cwd=other)
        self.assertEqual(self.ok("ask", *path, "--text", "T", cwd=other), {"id": "Q1"})
        self.ok("answer", *path, "--id", "Q1", "--text", "A", cwd=other)
        self.assertEqual(self.ok("show", *path, cwd=other), json.loads(self.file.read_text()))
        self.assertIn("Answer: A", self.ok("resume", *path, cwd=other)["text"])
        self.assertEqual(list(other.iterdir()), [])

    def test_calls_at_the_same_time_lose_no_question(self):
        self.write(state(questions=[]))
        calls = [subprocess.Popen([sys.executable, "-B", str(SCRIPT), "ask", "--text", f"T{n}"], cwd=self.clone,
                                  stdout=subprocess.PIPE, text=True) for n in range(12)]
        ids = {json.loads(c.communicate()[0])["id"] for c in calls}
        self.assertEqual(ids, {f"Q{n}" for n in range(1, 13)})
        self.assertEqual({q["text"] for q in json.loads(self.file.read_text())["questions"]},
                         {f"T{n}" for n in range(12)})


class Refusals(Base):
    WRITES = (("set", "--stage", "writing", "--skill", "project-planner"), ("ask", "--text", "T"),
              ("answer", "--id", "Q1", "--text", "A"))

    def test_an_invalid_file_gives_the_problem_and_is_never_overwritten(self):
        for text, problem in INVALID:
            self.write(text)
            for command in (("show",), ("resume",)) + self.WRITES:
                with self.subTest(problem=problem, command=command[0]):
                    self.fails(*command, text=NOT_VALID + problem)
                    self.assertEqual(self.file.read_text(encoding="utf-8"), text)
        self.assertEqual([p.name for p in self.file.parent.iterdir()], ["planning.json"])

    def test_bytes_that_are_not_utf8_and_a_link_are_not_valid(self):
        self.write("")
        self.file.write_bytes(b'{"a": "\xff"}')
        self.fails("ask", "--text", "T", text=NOT_VALID + "it is not JSON")
        self.file.unlink()
        target = self.tmp / "target.json"
        target.write_text(json.dumps(state()))
        self.file.symlink_to(target)
        for command in (("show",),) + self.WRITES:
            self.fails(*command, text=NOT_VALID + "it is not a regular file")
        self.assertTrue(self.file.is_symlink())
        self.assertEqual(json.loads(target.read_text()), state())

    def test_a_command_without_a_file(self):
        self.fails("set", "--stage", "survey", text="plan-state.py: there is no docs/specs/planning.json; give --skill")
        missing = "plan-state.py: there is no docs/specs/planning.json; run set first"
        self.fails("ask", "--text", "T", text=missing)
        self.fails("answer", "--id", "Q1", "--text", "A", text=missing)
        self.assertEqual(list(self.clone.iterdir()), [])
        self.fails("show", "--path", "gone", text="plan-state.py: no such directory: gone")

    def test_wrong_values_change_nothing(self):
        self.write(state())
        before = self.file.read_bytes()
        self.fails("answer", "--id", "Q9", "--text", "A", text="plan-state.py: no question Q9 in docs/specs/planning.json")
        self.fails("ask", "--text", " ", text="plan-state.py: --text is empty")
        self.fails("answer", "--id", "Q3", "--text", "", text="plan-state.py: --text is empty")
        self.fails("ask", "--text", b"\xff", text="plan-state.py: --text is not UTF-8 text")
        self.fails("set", "--stage", "review", "--next", "a\nb", text="plan-state.py: --next is not one line of text")
        self.fails("set", "--stage", "review", "--next", "", text="plan-state.py: --next is empty")
        self.fails("set", "--stage", "review", "--spec-commit", "abc",
                   text="plan-state.py: --spec-commit is not a full commit id or none")
        r = self.run_script("set", "--stage", "done")
        self.assertEqual((r.returncode, r.stdout, r.stderr.count("\n")), (2, "", 1))
        self.assertTrue(r.stderr.startswith("plan-state.py: argument --stage: invalid choice: 'done'"), r.stderr)
        self.assertEqual(self.file.read_bytes(), before)


class OtherOwner(Base):
    """A project that another machine owns (contract 12.51)."""

    REFUSAL = "plan-state.py: owner: this project is owned by machine 'thebeast'; run its cards there"
    WRITES = (("set", "--stage", "writing"), ("set", "--stage", "survey", "--skill", "project-planner"),
              ("ask", "--text", "T"), ("answer", "--id", "Q3", "--text", "Yes."),
              ("answer", "--id", "Q3", "--text", "Yes.", "--assumed"))

    def local(self, text):
        (self.clone / ".issue-flow.hermes.local.json").write_text(text)

    def test_each_command_that_writes_is_refused_and_the_others_read(self):
        self.write(state())
        shown, resumed, before = self.ok("show"), self.resume(), self.file.read_bytes()
        self.local('{"board": "if-x", "owner": "thebeast"}')
        for command in self.WRITES:
            with self.subTest(command=command):
                self.fails(*command, text=self.REFUSAL)
        self.assertEqual(self.file.read_bytes(), before)
        self.assertEqual((self.ok("show"), self.resume()), (shown, resumed))

    def test_nothing_is_made_in_a_clone_without_a_state(self):
        self.local('{"owner": "thebeast"}')
        r = self.run_script("set", "--path", str(self.clone), "--stage", "survey", "--skill", "project-planner",
                            cwd=self.tmp)
        self.assertEqual((r.returncode, r.stdout, r.stderr), (1, "", self.REFUSAL + "\n"))
        self.assertFalse((self.clone / "docs").exists())

    def test_the_owner_local_and_no_owner_write(self):
        self.write(state())
        for text in ('{"owner": "local"}', '{"board": "if-x"}', '{"owner": null}', "[]"):
            with self.subTest(local=text):
                self.local(text)
                self.ok("set", "--stage", "writing")

    def test_a_local_file_that_cannot_be_read_stops_a_write(self):
        self.write(state())
        before = self.file.read_bytes()
        self.local("{")
        self.fails("ask", "--text", "T", text="plan-state.py: cannot read .issue-flow.hermes.local.json: it is not JSON")
        self.assertEqual(self.file.read_bytes(), before)


class Resume(Base):
    def test_no_file(self):
        self.assertEqual(self.resume(), "There is no docs/specs/planning.json. No plan was started here.")

    def test_a_new_session_gets_every_fact_from_the_file_alone(self):
        self.write(state())
        self.assertEqual(self.resume(), "\n".join([
            "The plan is at the stage review. The spec of the skill project-planner is ready. "
            "The operator approves or revises it.",
            "The plan waits for the approval of the operator.",
            "Open questions: 1.",
            "Q3: Must it work offline?",
            "Some shops have no network.",
            "Answers so far: 2. Do not ask these questions again.",
            "Q1: Who uses it?",
            "Answer: Shop owners in Zürich.",
            "Q2: Which database?",
            "Answer: SQLite, because one shop is small.",
            "Next step: Ask the operator to approve or revise the spec.",
            "This state was written at 2026-01-31T12:00:00Z."]))

    def test_an_assumed_answer_is_named_as_assumed(self):
        self.write(state(questions=question(status="assumed", answer="SQLite")))
        self.assertEqual(self.resume(), "\n".join([
            "The plan is at the stage review. The spec of the skill project-planner is ready. "
            "The operator approves or revises it.",
            "The plan waits for the approval of the operator.",
            "Open questions: 0.",
            "Answers so far: 1. Do not ask these questions again.",
            "Q1: T",
            "Assumed answer: SQLite",
            "Next step: Ask the operator to approve or revise the spec.",
            "This state was written at 2026-01-31T12:00:00Z."]))

    def test_the_whole_text_of_each_other_stage(self):
        for stage, waiting, first, second in (
                ("survey", None, "The skill project-inherit looks at the repository before it asks the operator.",
                 "The plan waits for nothing."),
                ("interview", "answers", "The skill project-inherit asks the operator questions.",
                 "The plan waits for the answers of the operator."),
                ("writing", None, "The skill project-inherit writes the spec.", "The plan waits for nothing."),
                ("approved", None, "The operator approved the spec of the skill project-inherit. "
                                   "This plan is finished.", "The plan waits for nothing.")):
            with self.subTest(stage=stage):
                self.write(state(stage=stage, waitingFor=waiting, skill="project-inherit", questions=[], next=""))
                self.assertEqual(self.resume(), "\n".join([
                    f"The plan is at the stage {stage}. {first}", second, "Open questions: 0.", "Answers so far: 0.",
                    "The next step is not recorded.", "This state was written at 2026-01-31T12:00:00Z."]))


class SpecChanged(Base):
    def git(self, *args):
        r = subprocess.run(["git", "-c", "user.name=T", "-c", "user.email=t@example.invalid", "-c",
                            "commit.gpgsign=false", *args], cwd=self.clone, env=self.env, capture_output=True, text=True)
        self.assertEqual(r.returncode, 0, r.stderr)
        return r.stdout.strip()

    def commit(self, name, text):
        path = self.clone / "docs" / "specs" / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text)
        self.git("add", "docs/specs/" + name)
        self.git("commit", "-q", "-m", name)
        return self.git("rev-parse", "HEAD")

    def changed(self):
        lines = self.resume().split("\n")
        self.assertRegex(lines[-2] if lines[-1] == CHANGED else lines[-1], "^This state was written at ")
        return lines[-1] == CHANGED

    def test_the_sentence_is_there_exactly_when_the_last_commit_of_the_spec_differs(self):
        self.write(state())
        self.assertFalse(self.changed(), "no repository and no commit id")
        self.git("init", "-q")
        self.assertFalse(self.changed(), "a repository without a commit")
        first = self.commit("spec.md", "one")
        self.assertTrue(self.changed(), "the spec has its first commit, and the state names none")
        self.ok("set", "--stage", "review", "--spec-commit", first)
        self.assertFalse(self.changed())
        self.commit("planning.json", self.file.read_text())
        self.assertFalse(self.changed(), "a commit of another file")
        second = self.commit("spec.md", "two")
        self.assertTrue(self.changed())
        self.ok("set", "--stage", "review")
        self.assertTrue(self.changed(), "set without --spec-commit keeps the old id")
        self.ok("set", "--stage", "review", "--spec-commit", second)
        self.assertFalse(self.changed())
        self.ok("set", "--stage", "review", "--spec-commit", SHA)
        self.assertTrue(self.changed())


class Skills(unittest.TestCase):
    """The skills call the script at the steps that change the state."""

    def text(self, skill):
        return (ROOT / "skills" / skill / "SKILL.md").read_text(encoding="utf-8")

    def phases(self, skill):
        """The text of each `## Phase n` part, by number."""
        parts = re.split(r"^## ", self.text(skill), flags=re.M)
        return {p[len("Phase ")]: p for p in parts if p.startswith("Phase ")}

    def test_both_skills_begin_with_resume_and_record_each_stage(self):
        for skill, stages in (
                ("project-planner", {"0": "survey", "1": "interview", "2": "writing", "4": "review"}),
                ("project-inherit", {"0": "survey", "2": "interview", "3": "writing", "4": "review"})):
            phases = self.phases(skill)
            with self.subTest(skill=skill):
                first = re.search(r"plan-state\.py\"? (\w+)", phases["0"])
                self.assertEqual(first.group(1), "resume")
                for number, stage in stages.items():
                    self.assertRegex(phases[number], r"plan-state\.py\"? set --stage " + stage)
                interview = phases["1" if skill == "project-planner" else "2"]
                self.assertRegex(interview, r"plan-state\.py\"? ask --text")
                self.assertRegex(interview, r"plan-state\.py\"? answer --id")
                self.assertRegex(phases["4"], r"plan-state\.py\"? set --stage approved")
                self.assertIn("Never ask an answered question again.", self.text(skill))

    def test_each_call_in_a_skill_is_accepted_by_the_script(self):
        for skill in ("project-planner", "project-inherit"):
            calls = re.findall(r"^ *python3 \S*plan-state\.py\"? (.+)$", self.text(skill), flags=re.M)
            self.assertGreaterEqual(len(calls), 7, skill)
            with tempfile.TemporaryDirectory() as clone:
                run = lambda line: subprocess.run(
                    ["bash", "-c", f'"$0" -B "$1" {line}', sys.executable, str(SCRIPT)], cwd=clone,
                    env=dict(os.environ, GIT_CEILING_DIRECTORIES=clone), capture_output=True, text=True)
                run("set --stage survey --skill project-planner")
                run("ask --text T")
                for call in calls:
                    call = call.replace("<sha>", SHA).replace("<SHA or none>", "none")
                    with self.subTest(skill=skill, call=call):
                        r = run(call)
                        self.assertEqual((r.returncode, r.stderr), (0, ""))

    def test_a_planning_room_uses_its_own_queue(self):
        team = self.text("project-planner").split("## Team mode")[1]
        self.assertIn("A room uses `questions.json` in place of `docs/specs/planning.json`.", " ".join(team.split()))


if __name__ == "__main__":
    unittest.main()
