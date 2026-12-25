"""Tests for rules that live only in the text of a skill (docs/phase2-contract.md, 12.28).

No script enforces these rules, so a lost sentence changes each run and nothing else shows it.
"""

import re
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
SKILLS = ROOT / "skills"
POINTER = "*Unattended run*"


def flat(text):
    """Return `text` with each run of white space as one space, so a line break hides nothing."""
    return re.sub(r"\s+", " ", text)


def read(name):
    return (SKILLS / name).read_text(encoding="utf-8")


def between(text, start, end):
    """Return the text from the line `start` up to the next line that starts with `end`."""
    begin = text.index("\n" + start) + 1
    return text[begin:text.index("\n" + end, begin)]


def blocks(text):
    """Split at empty lines and at list items, so that one block holds one rule."""
    return [flat(b) for b in re.split(r"\n\s*\n|\n(?=\s*(?:[-*]|\d+[a-z]?\.) )", text)]


class TextCase(unittest.TestCase):
    def assert_rules(self, text, rules):
        text = flat(text)
        for rule in rules:
            with self.subTest(rule=rule):
                self.assertIn(rule, text)


class PmUnattendedTest(TextCase):
    @classmethod
    def setUpClass(cls):
        cls.skill = read("issue-flow-pm/SKILL.md")

    def test_the_section_has_its_five_points(self):
        section = between(self.skill, "## Unattended run", "## ")
        self.assertEqual(re.findall(r"^(\d)\. \*\*(.+?)\*\*", section, re.M | re.S), [
            ("1", "Do not ask, and do not end the turn to wait."),
            ("2", "A refused command stays refused."),
            ("3", "`delegate_task` answers in the same turn, and its budget is small."),
            ("4", "Who decides."),
            ("5", "The run instructions can change while the run works."),
        ])
        self.assert_rules(section, [
            "Never call `clarify`: nobody answers it. An ended turn does not resume.",
            "Wait for cards with `cards.py wait` in the foreground (Stage C, contract 12.25).",
            "Write a file with `write_file` or `patch`. Put logic in a script file, and run it with "
            "a plain `bash <file>` or `python3 <file>`.",
            "Write the report with the file tool, because a shell command that quotes a refused "
            "command is refused, too.",
            "Use it for the batch review first (Stage C2 step 2), and then for the cross-check of a "
            "batch with shared files (Stage B step 4). Do the rest yourself.",
            "record the decision with its reason on the issue, add the label `decided:pm`",
            'list it in the next digest under "Decided by the PM"',
            "Park it as a card `OPS: <step>`.",
            "Park it as a card `WILL: <decision>`.",
            "Park it as a card `AIBOX: <task>`.",
            "A parked card is `blocked` from its creation and has no assignee.",
            "a reader with no other context can run it or decide it",
            "List the board directly before each create.",
            'hermes kanban --board <slug> create "OPS: <step>" --initial-status blocked --body-file <file>',
            "Without them, each point of kind A that this skill gives to the operator stays parked",
            "When the kickoff text names a file, read that file again at each digest.",
        ])

    def test_the_named_places_carry_their_rule(self):
        for start, end, rules in [
            ("12. **State recovery.**", "---", [
                "**After a machine restart**, look for three more things.",
                "A card that Hermes blocked with `gave_up`",
                "A check worktree with no live card",
                "A file of your own with size 0",
            ]),
            ("## Stage A0", "## Stage A ", [
                "**Sweep by content, not by login.** Agents share a login",
                "Read the new comments of the parked cards, too, also when the card is `done`",
            ]),
            ("**How an event reaches you.**", "Read each event in this order:", [
                "In an unattended run (*Unattended run*) an ended turn does not resume",
                "In an unattended run the result comes back in the same call (*Unattended run* point 3).",
            ]),
            ("### C1", "### C2", [
                "**Read `notesForPM` first, on every outcome.**",
                "When it holds a security claim, reproduce that claim before anything else of this card.",
            ]),
        ]:
            with self.subTest(place=start):
                self.assert_rules(between(self.skill, start, end), rules)

    def test_each_rule_that_uses_clarify_points_at_the_section(self):
        rest = self.skill.replace(between(self.skill, "## Unattended run", "## "), "")
        found = [b for b in blocks(rest) if "`clarify`" in b]
        self.assertGreaterEqual(len(found), 5)
        for block in found:
            with self.subTest(block=block[:80]):
                self.assertIn(POINTER, block)

    def test_no_sentence_says_that_a_child_resumes_an_unattended_session(self):
        self.assertNotIn("resume a session with no operator", flat(self.skill))

    def test_the_sweep_reference_does_not_filter_by_login(self):
        text = flat(read("issue-flow-pm/references/collaboration.md"))
        self.assertIn("Sweep by content, not by login: agents share a login.", text)
        self.assertNotIn("Skip comments and label changes that your own login made", text)


class WorkerUnattendedTest(TextCase):
    def test_the_six_rules(self):
        self.assert_rules(read("issue-flow-worker/SKILL.md"), [
            "**A refused command stays refused.** Never reach the same result another way, also not "
            "for your own temporary file: leave the file and name it in `notesForPM`.",
            "**A proof deletes nothing.** Make a new directory with `mktemp -d` inside your scratch "
            "directory, and leave it there.",
            "**`execute_code` and inline interpreter code are refused in a headless run**",
            "Edit files with `patch` and `write_file`.",
            "**When `patch` fails twice on the same place, read the file again.** Then write the "
            "whole function or the whole file.",
            "**Never end a run with a question in plain text.** Nobody can answer it, and Hermes "
            "counts the run as crashed. Return `checkpoint`, `needs-feedback` or `blocked`.",
            "**In a card comment, write a pull request as `#34`, never as a full URL.**",
        ])


class CheckerUnattendedTest(TextCase):
    def test_the_rules_on_time_limits_refused_commands_and_proofs(self):
        self.assert_rules(read("issue-flow-checker/SKILL.md"), [
            "**When a test fails with a time limit, run that test again alone.**",
            "The evidence reports both runs. A test that passes alone does not contradict the "
            "criterion. A test that fails again does.",
            "**A refused command stays refused.** Never reach the same result another way.",
            "**A proof deletes nothing.** Make a new directory with `mktemp -d` inside your scratch "
            "directory, and leave it there.",
        ])


if __name__ == "__main__":
    unittest.main()
