import os
import shutil
import tempfile
import unittest

from crosscheck import tasks_file

HERE = os.path.dirname(os.path.abspath(__file__))
SPEC_DIR = os.path.join(os.path.dirname(HERE), ".kiro", "specs", "crosscheck")

TASKS = """# Implementation plan: Demo

Intro text that is not a task.

- [x] 1. First done task
  - [x] 1.1 Write the tests
    _Requirements: 1.1_
  - [x] 1.2 Write the code
    _Requirements: 1.2_

- [-] 2. Task in progress
  - [x] 2.1 Part one
  - [ ] 2.2 Part two
    _Requirements: 2_

- [ ] 3. The open task
  - [ ] 3.1 Write tests first
    Some detail text.
    _Requirements: 1.1, 2_
  - [ ] 3.2 Write the code
    _Requirements: 2.1, 1.2_

- [ ] 4. A later open task
  - [ ] 4.1 Only sub-task
    _Requirements: 1_
"""

REQS = """# Requirements: Demo

## Requirements

### Requirement 1: Pick things

**User story:** As the owner, I want things picked, so that work is clear.

#### Acceptance criteria

1. WHEN a run starts, THE app SHALL pick the first open task.
2. IF nothing is open, THEN THE app SHALL stop
   and report it.

### Requirement 2: Build things

**User story:** As the owner, I want things built, so that I can ship.

#### Acceptance criteria

1. THE app SHALL build the task.
2. THE app SHALL run the tests.
"""


def ids(items):
    return [i.id for i in items]


class ParseTasksTest(unittest.TestCase):
    def test_top_level_tasks_and_states(self):
        tasks = tasks_file.parse_tasks(TASKS)
        self.assertEqual([t.id for t in tasks], ["1", "2", "3", "4"])
        self.assertEqual([t.state for t in tasks], ["done", "in_progress", "open", "open"])
        self.assertEqual(tasks[2].title, "The open task")

    def test_subtask_ids(self):
        tasks = tasks_file.parse_tasks(TASKS)
        self.assertEqual(ids(tasks[0].subtasks), ["1.1", "1.2"])
        self.assertEqual(ids(tasks[2].subtasks), ["3.1", "3.2"])
        self.assertEqual(ids(tasks[3].subtasks), ["4.1"])

    def test_requirement_ids_whole_and_criterion(self):
        tasks = tasks_file.parse_tasks(TASKS)
        self.assertEqual(tasks[2].requirement_ids, ["1.1", "2", "2.1", "1.2"])
        self.assertEqual(tasks[1].requirement_ids, ["2"])
        self.assertEqual(tasks[3].requirement_ids, ["1"])

    def test_requirement_ids_are_not_duplicated(self):
        text = "- [ ] 1. T\n  - [ ] 1.1 A\n    _Requirements: 1.1, 2_\n  - [ ] 1.2 B\n    _Requirements: 2, 1.1_\n"
        task = tasks_file.parse_tasks(text)[0]
        self.assertEqual(task.requirement_ids, ["1.1", "2"])

    def test_line_numbers_are_one_based(self):
        tasks = tasks_file.parse_tasks(TASKS)
        lines = TASKS.split("\n")
        for t in tasks:
            self.assertTrue(lines[t.line - 1].startswith("- ["))
            self.assertIn(t.title, lines[t.line - 1])

    def test_text_without_tasks(self):
        self.assertEqual(tasks_file.parse_tasks("# Nothing here\n"), [])
        self.assertEqual(tasks_file.parse_tasks(""), [])


class NextOpenTaskTest(unittest.TestCase):
    def test_first_open_task_skips_done_and_in_progress(self):
        task = tasks_file.next_open_task(tasks_file.parse_tasks(TASKS))
        self.assertEqual(task.id, "3")

    def test_all_done_returns_none(self):
        text = "- [x] 1. A\n  - [x] 1.1 a\n- [x] 2. B\n"
        self.assertIsNone(tasks_file.next_open_task(tasks_file.parse_tasks(text)))

    def test_only_in_progress_returns_none(self):
        text = "- [x] 1. A\n- [-] 2. B\n"
        self.assertIsNone(tasks_file.next_open_task(tasks_file.parse_tasks(text)))

    def test_empty_list_returns_none(self):
        self.assertIsNone(tasks_file.next_open_task([]))


class RequirementsTest(unittest.TestCase):
    def test_parse_requirements(self):
        reqs = tasks_file.parse_requirements(REQS)
        self.assertEqual(sorted(reqs), ["1", "2"])
        self.assertEqual(reqs["1"].title, "Pick things")
        self.assertIn("I want things picked", reqs["1"].story)
        self.assertEqual(sorted(reqs["1"].criteria), ["1", "2"])
        self.assertIn("pick the first open task", reqs["1"].criteria["1"])

    def test_wrapped_criterion_is_joined(self):
        reqs = tasks_file.parse_requirements(REQS)
        self.assertIn("stop", reqs["1"].criteria["2"])
        self.assertIn("report it", reqs["1"].criteria["2"])

    def test_whole_requirement_text(self):
        reqs = tasks_file.parse_requirements(REQS)
        text = tasks_file.requirement_text(reqs, ["2"])
        self.assertIn("I want things built", text)
        self.assertIn("build the task", text)
        self.assertIn("run the tests", text)
        self.assertNotIn("pick the first open task", text)

    def test_cited_criterion_only(self):
        reqs = tasks_file.parse_requirements(REQS)
        text = tasks_file.requirement_text(reqs, ["1.1"])
        self.assertIn("pick the first open task", text)
        self.assertNotIn("report it", text)

    def test_multiple_ids_keep_order(self):
        reqs = tasks_file.parse_requirements(REQS)
        text = tasks_file.requirement_text(reqs, ["2.2", "1.1"])
        self.assertLess(text.index("run the tests"), text.index("pick the first open task"))

    def test_unknown_requirement_raises(self):
        reqs = tasks_file.parse_requirements(REQS)
        with self.assertRaises(tasks_file.UnknownRequirement):
            tasks_file.requirement_text(reqs, ["9"])

    def test_unknown_criterion_raises(self):
        reqs = tasks_file.parse_requirements(REQS)
        with self.assertRaises(tasks_file.UnknownRequirement):
            tasks_file.requirement_text(reqs, ["1.7"])

    def test_unknown_id_error_names_the_id(self):
        reqs = tasks_file.parse_requirements(REQS)
        with self.assertRaises(tasks_file.UnknownRequirement) as cm:
            tasks_file.requirement_text(reqs, ["1.1", "5.2"])
        self.assertIn("5.2", str(cm.exception))


class ReadSpecTest(unittest.TestCase):
    def setUp(self):
        self.tmp = os.path.realpath(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.tmp, True)

    def write(self, name, text):
        with open(os.path.join(self.tmp, name), "w", encoding="utf-8") as fh:
            fh.write(text)

    def test_reads_both_files(self):
        self.write("tasks.md", TASKS)
        self.write("requirements.md", REQS)
        tasks_text, reqs_text = tasks_file.read_spec(self.tmp)
        self.assertEqual(tasks_text, TASKS)
        self.assertEqual(reqs_text, REQS)

    def test_missing_tasks_file(self):
        self.write("requirements.md", REQS)
        with self.assertRaises(tasks_file.MissingSpecFile) as cm:
            tasks_file.read_spec(self.tmp)
        self.assertIn("tasks.md", str(cm.exception))

    def test_missing_requirements_file(self):
        self.write("tasks.md", TASKS)
        with self.assertRaises(tasks_file.MissingSpecFile) as cm:
            tasks_file.read_spec(self.tmp)
        self.assertIn("requirements.md", str(cm.exception))

    def test_missing_folder(self):
        with self.assertRaises(tasks_file.MissingSpecFile):
            tasks_file.read_spec(os.path.join(self.tmp, "nope"))


class MarkDoneTest(unittest.TestCase):
    def test_ticks_task_and_its_subtasks_only(self):
        out = tasks_file.mark_done(TASKS, "3")
        old, new = TASKS.split("\n"), out.split("\n")
        self.assertEqual(len(old), len(new))
        changed = [i for i in range(len(old)) if old[i] != new[i]]
        self.assertEqual(len(changed), 3)
        self.assertEqual(new[changed[0]], "- [x] 3. The open task")
        self.assertEqual(new[changed[1]], "  - [x] 3.1 Write tests first")
        self.assertEqual(new[changed[2]], "  - [x] 3.2 Write the code")

    def test_other_tasks_and_bytes_unchanged(self):
        out = tasks_file.mark_done(TASKS, "3")
        self.assertIn("- [-] 2. Task in progress", out)
        self.assertIn("  - [ ] 2.2 Part two", out)
        self.assertIn("- [ ] 4. A later open task", out)
        self.assertIn("  - [ ] 4.1 Only sub-task", out)
        self.assertIn("    Some detail text.\n", out)
        self.assertIn("    _Requirements: 1.1, 2_\n", out)
        self.assertTrue(out.endswith("\n"))

    def test_in_progress_task_and_subtasks_become_done(self):
        out = tasks_file.mark_done(TASKS, "2")
        self.assertIn("- [x] 2. Task in progress", out)
        self.assertIn("  - [x] 2.1 Part one", out)
        self.assertIn("  - [x] 2.2 Part two", out)
        self.assertIn("- [ ] 3. The open task", out)

    def test_already_done_task_is_unchanged(self):
        self.assertEqual(tasks_file.mark_done(TASKS, "1"), TASKS)

    def test_marking_twice_is_the_same_as_once(self):
        once = tasks_file.mark_done(TASKS, "3")
        self.assertEqual(tasks_file.mark_done(once, "3"), once)

    def test_crlf_line_endings_are_kept(self):
        text = TASKS.replace("\n", "\r\n")
        out = tasks_file.mark_done(text, "3")
        self.assertEqual(out.count("\r\n"), text.count("\r\n"))
        self.assertIn("- [x] 3. The open task\r\n", out)

    def test_unknown_task_id_raises(self):
        with self.assertRaises(tasks_file.UnknownTask):
            tasks_file.mark_done(TASKS, "9")

    def test_subtask_id_is_not_a_task_id(self):
        with self.assertRaises(tasks_file.UnknownTask):
            tasks_file.mark_done(TASKS, "3.1")

    def test_ticked_ids_are_reported(self):
        self.assertEqual(tasks_file.ticked_ids(TASKS, "3"), ["3", "3.1", "3.2"])
        self.assertEqual(tasks_file.ticked_ids(TASKS, "2"), ["2", "2.1", "2.2"])
        self.assertEqual(tasks_file.ticked_ids(TASKS, "1"), [])


class OwnSpecTest(unittest.TestCase):
    """Parses this repo's own spec files and checks every cited id exists."""

    def read(self, name):
        with open(os.path.join(SPEC_DIR, name), "r", encoding="utf-8") as fh:
            return fh.read()

    def test_every_cited_requirement_exists(self):
        tasks = tasks_file.parse_tasks(self.read("tasks.md"))
        reqs = tasks_file.parse_requirements(self.read("requirements.md"))
        self.assertGreaterEqual(len(tasks), 13)
        self.assertGreaterEqual(len(reqs), 14)
        cited = 0
        for task in tasks:
            for rid in task.requirement_ids:
                cited += 1
                try:
                    tasks_file.requirement_text(reqs, [rid])
                except tasks_file.UnknownRequirement as exc:
                    self.fail("task %s cites %s: %s" % (task.id, rid, exc))
                num = rid.split(".")[0]
                self.assertIn(num, reqs)
                if "." in rid:
                    self.assertIn(rid.split(".")[1], reqs[num].criteria)
        self.assertGreater(cited, 30)

    def test_every_task_has_subtasks_and_a_title(self):
        tasks = tasks_file.parse_tasks(self.read("tasks.md"))
        for task in tasks:
            self.assertTrue(task.title, task.id)
            self.assertTrue(task.subtasks, task.id)
            for sub in task.subtasks:
                self.assertTrue(sub.id.startswith(task.id + "."), sub.id)

    def test_every_requirement_has_story_and_criteria(self):
        reqs = tasks_file.parse_requirements(self.read("requirements.md"))
        for rid, req in reqs.items():
            self.assertTrue(req.story, rid)
            self.assertTrue(req.criteria, rid)

    def test_next_open_task_is_a_real_task(self):
        tasks = tasks_file.parse_tasks(self.read("tasks.md"))
        task = tasks_file.next_open_task(tasks)
        if task is not None:
            self.assertEqual(task.state, "open")
            self.assertEqual(task, [t for t in tasks if t.state == "open"][0])


REVIEW_REQS = """### Requirement 1: One

**User story:** As the owner, I want one thing.

#### Acceptance criteria

1. THE app SHALL do one.
"""


class ReviewFindingTest(unittest.TestCase):
    """Regression tests for the task 4 Codex review findings (IAC-700)."""

    def test_task_inside_a_code_fence_is_not_a_task(self):
        text = ("# Plan\n\n```md\n- [ ] 9. Example\n  - [ ] 9.1 Example sub\n```\n\n"
                "- [ ] 1. Real\n  - [ ] 1.1 Real sub\n")
        tasks = tasks_file.parse_tasks(text)
        self.assertEqual([t.id for t in tasks], ["1"])
        self.assertEqual(tasks_file.next_open_task(tasks).id, "1")
        self.assertEqual(tasks_file.mark_done(text, "1"),
                         text.replace("- [ ] 1. Real", "- [x] 1. Real").replace("- [ ] 1.1", "- [x] 1.1"))
        with self.assertRaises(tasks_file.UnknownTask):
            tasks_file.mark_done(text, "9")

    def test_tilde_fence_is_skipped_too(self):
        text = "~~~\n- [ ] 9. Example\n~~~\n- [ ] 1. Real\n"
        self.assertEqual([t.id for t in tasks_file.parse_tasks(text)], ["1"])

    def test_malformed_checkbox_is_an_error(self):
        for bad in ("- [?] 1. Broken\n- [ ] 2. Later\n",
                    "- [X] 1. Upper\n- [ ] 2. Later\n",
                    "- [ ] 1. Fine\n  - [?] 1.1 Broken sub\n- [ ] 2. Later\n"):
            with self.assertRaises(tasks_file.MalformedSpec, msg=bad):
                tasks_file.parse_tasks(bad)

    def test_inline_citation_text_is_not_a_citation(self):
        text = "- [ ] 1. Task\n  - [ ] 1.1 Document the literal `_Requirements: 99_` here\n"
        task = tasks_file.parse_tasks(text)[0]
        self.assertEqual(task.requirement_ids, [])

    def test_citation_line_is_still_read(self):
        text = "- [ ] 1. Task\n  - [ ] 1.1 Sub\n    _Requirements: 1.1, 2_\n"
        self.assertEqual(tasks_file.parse_tasks(text)[0].requirement_ids, ["1.1", "2"])

    def test_invalid_requirement_id_is_unknown(self):
        reqs = tasks_file.parse_requirements(REVIEW_REQS)
        for bad in ("1.", ".1", "1.1.1", "a", "1.x", " "):
            with self.assertRaises(tasks_file.UnknownRequirement, msg=repr(bad)):
                tasks_file.requirement_text(reqs, [bad])
        self.assertIn("do one", tasks_file.requirement_text(reqs, ["1"]))
        self.assertIn("do one", tasks_file.requirement_text(reqs, ["1.1"]))

    def test_task_block_keeps_line_endings(self):
        text = "- [ ] 1. First\r\n  - [ ] 1.1 Sub\r\n    more\r\n\r\n- [ ] 2. Next\r\n"
        task = tasks_file.parse_tasks(text)[0]
        self.assertEqual(tasks_file.task_block(text, task), "- [ ] 1. First\r\n  - [ ] 1.1 Sub\r\n    more")
        text = "- [ ] 1. First\r\n  - [ ] 1.1 Sub"
        task = tasks_file.parse_tasks(text)[0]
        self.assertEqual(tasks_file.task_block(text, task), "- [ ] 1. First\r\n  - [ ] 1.1 Sub")


if __name__ == "__main__":
    unittest.main()
