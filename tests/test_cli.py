import io
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import unittest

from crosscheck import cli

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))

TASKS = """# Plan

- [x] 1. Done task
  - [x] 1.1 Old work
    _Requirements: 1.1_

- [ ] 2. Open task
  - [ ] 2.1 Write tests
    _Requirements: 1.2, 2_
  - [ ] 2.2 Write code
    _Requirements: 2.1_

- [ ] 3. Later task
  - [ ] 3.1 More
    _Requirements: 1_
"""

REQS = """# Requirements

### Requirement 1: First

**User story:** As the owner, I want a first thing, so that it works.

#### Acceptance criteria

1. THE app SHALL do alpha.
2. THE app SHALL do beta.

### Requirement 2: Second

**User story:** As the owner, I want a second thing, so that it ships.

#### Acceptance criteria

1. THE app SHALL do gamma.
2. THE app SHALL do delta.
"""


def make_repo(path, head="ref: refs/heads/task-branch\n"):
    os.makedirs(os.path.join(path, ".git"), exist_ok=True)
    with open(os.path.join(path, ".git", "HEAD"), "w") as fh:
        fh.write(head)
    return path


def write(path, text):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w", encoding="utf-8", newline="") as fh:
        fh.write(text)


def read(path):
    with open(path, "r", encoding="utf-8", newline="") as fh:
        return fh.read()


def call(command, payload):
    """Run cli.main in process. Returns (exit code, parsed stdout)."""
    stdin = io.StringIO(payload if isinstance(payload, str) else json.dumps(payload))
    stdout = io.StringIO()
    code = cli.main([command], stdin=stdin, stdout=stdout)
    return code, json.loads(stdout.getvalue())


class CliTestBase(unittest.TestCase):
    def setUp(self):
        self.tmp = os.path.realpath(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.tmp, True)
        self.repo = make_repo(os.path.join(self.tmp, "repo"))
        self.spec = ".kiro/specs/demo"
        self.spec_dir = os.path.join(self.repo, self.spec)
        write(os.path.join(self.spec_dir, "tasks.md"), TASKS)
        write(os.path.join(self.spec_dir, "requirements.md"), REQS)

    def next_task(self, **extra):
        payload = {"repo": self.repo, "spec": self.spec}
        payload.update(extra)
        return call("next-task", payload)


class NextTaskTest(CliTestBase):
    def test_picks_first_open_task(self):
        code, out = self.next_task()
        self.assertEqual(code, 0)
        task = out["task"]
        self.assertEqual(task["id"], "2")
        self.assertEqual(task["title"], "Open task")
        self.assertEqual(task["subtask_ids"], ["2.1", "2.2"])
        self.assertEqual(task["requirement_ids"], ["1.2", "2", "2.1"])
        self.assertNotIn("outcome", out)

    def test_task_text_and_requirement_text(self):
        _, out = self.next_task()
        task = out["task"]
        self.assertIn("Open task", task["text"])
        self.assertIn("Write tests", task["text"])
        self.assertIn("do beta", task["requirement_text"])
        self.assertIn("do gamma", task["requirement_text"])
        self.assertIn("do delta", task["requirement_text"])
        self.assertNotIn("do alpha", task["requirement_text"])

    def test_output_reports_branch(self):
        _, out = self.next_task()
        self.assertEqual(out["branch"], "task-branch")

    def test_path_inside_repo_resolves_to_repo(self):
        deep = os.path.join(self.repo, "a", "b")
        os.makedirs(deep)
        code, out = call("next-task", {"repo": deep, "spec": self.spec})
        self.assertEqual(code, 0)
        self.assertEqual(out["task"]["id"], "2")

    def test_absolute_spec_path(self):
        code, out = call("next-task", {"repo": self.repo, "spec": self.spec_dir})
        self.assertEqual(code, 0)
        self.assertEqual(out["task"]["id"], "2")

    def test_all_done_is_no_open_task(self):
        write(os.path.join(self.spec_dir, "tasks.md"), "- [x] 1. A\n  - [x] 1.1 a\n")
        code, out = self.next_task()
        self.assertEqual(code, 0)
        self.assertEqual(out["outcome"], "no_open_task")
        self.assertNotIn("task", out)

    def test_protected_branch_is_wrong_branch(self):
        write(os.path.join(self.repo, ".git", "HEAD"), "ref: refs/heads/main\n")
        code, out = self.next_task()
        self.assertEqual(code, 0)
        self.assertEqual(out["outcome"], "wrong_branch")
        self.assertNotIn("task", out)

    def test_custom_protected_branches(self):
        code, out = self.next_task(protected_branches=["task-branch", "release"])
        self.assertEqual(out["outcome"], "wrong_branch")
        write(os.path.join(self.repo, ".git", "HEAD"), "ref: refs/heads/main\n")
        code, out = self.next_task(protected_branches=["release"])
        self.assertEqual(out["task"]["id"], "2")

    def test_unreadable_branch_is_wrong_branch(self):
        write(os.path.join(self.repo, ".git", "HEAD"), "0123456789abcdef0123456789abcdef01234567\n")
        code, out = self.next_task()
        self.assertEqual(code, 0)
        self.assertEqual(out["outcome"], "wrong_branch")

    def test_missing_head_is_wrong_branch(self):
        os.remove(os.path.join(self.repo, ".git", "HEAD"))
        code, out = self.next_task()
        self.assertEqual(out["outcome"], "wrong_branch")

    def test_missing_tasks_file_is_named_error(self):
        os.remove(os.path.join(self.spec_dir, "tasks.md"))
        code, out = self.next_task()
        self.assertEqual(code, 0)
        self.assertEqual(out["error"], "missing_spec_file")
        self.assertNotIn("task", out)

    def test_missing_requirements_file_is_named_error(self):
        os.remove(os.path.join(self.spec_dir, "requirements.md"))
        code, out = self.next_task()
        self.assertEqual(out["error"], "missing_spec_file")
        self.assertNotIn("task", out)

    def test_unknown_requirement_is_named_error(self):
        write(os.path.join(self.spec_dir, "tasks.md"),
              "- [ ] 1. A\n  - [ ] 1.1 a\n    _Requirements: 9.1_\n")
        code, out = self.next_task()
        self.assertEqual(code, 0)
        self.assertEqual(out["error"], "unknown_requirement")
        self.assertIn("9.1", out["message"])
        self.assertNotIn("task", out)

    def test_wrong_branch_wins_over_missing_spec(self):
        write(os.path.join(self.repo, ".git", "HEAD"), "ref: refs/heads/main\n")
        os.remove(os.path.join(self.spec_dir, "tasks.md"))
        code, out = self.next_task()
        self.assertEqual(out["outcome"], "wrong_branch")


class NestedRepoTest(unittest.TestCase):
    def setUp(self):
        self.tmp = os.path.realpath(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.tmp, True)
        self.spec = ".kiro/specs/demo"

    def build(self, outer_branch, inner_branch):
        outer = make_repo(os.path.join(self.tmp, "outer"),
                          "ref: refs/heads/%s\n" % outer_branch)
        inner = make_repo(os.path.join(outer, "sub", "inner"),
                          "ref: refs/heads/%s\n" % inner_branch)
        spec_dir = os.path.join(inner, self.spec)
        write(os.path.join(spec_dir, "tasks.md"), TASKS)
        write(os.path.join(spec_dir, "requirements.md"), REQS)
        inside = os.path.join(inner, "src", "pkg")
        os.makedirs(inside)
        return outer, inner, inside

    def test_inner_on_task_branch_outer_on_main(self):
        outer, inner, inside = self.build("main", "iac-700-tasks-parser")
        code, out = call("next-task", {"repo": inside, "spec": self.spec})
        self.assertEqual(code, 0)
        self.assertNotEqual(out.get("outcome"), "wrong_branch")
        self.assertEqual(out["branch"], "iac-700-tasks-parser")
        self.assertEqual(out["task"]["id"], "2")

    def test_inner_on_main_outer_on_task_branch(self):
        outer, inner, inside = self.build("iac-700-tasks-parser", "main")
        code, out = call("next-task", {"repo": inside, "spec": self.spec})
        self.assertEqual(code, 0)
        self.assertEqual(out["outcome"], "wrong_branch")
        self.assertNotIn("task", out)


class MarkDoneTest(CliTestBase):
    def mark(self, task_id="2", **extra):
        payload = {"repo": self.repo, "spec": self.spec, "task_id": task_id}
        payload.update(extra)
        return call("mark-done", payload)

    def test_ticks_task_and_subtasks_in_file(self):
        code, out = self.mark()
        self.assertEqual(code, 0)
        self.assertEqual(out["ticked"], ["2", "2.1", "2.2"])
        new = read(os.path.join(self.spec_dir, "tasks.md"))
        self.assertIn("- [x] 2. Open task", new)
        self.assertIn("  - [x] 2.1 Write tests", new)
        self.assertIn("  - [x] 2.2 Write code", new)
        self.assertIn("- [ ] 3. Later task", new)
        old_lines, new_lines = TASKS.split("\n"), new.split("\n")
        self.assertEqual(len(old_lines), len(new_lines))
        changed = [i for i in range(len(old_lines)) if old_lines[i] != new_lines[i]]
        self.assertEqual(len(changed), 3)

    def test_requirements_file_is_untouched(self):
        self.mark()
        self.assertEqual(read(os.path.join(self.spec_dir, "requirements.md")), REQS)

    def test_already_done_task_ticks_nothing_and_leaves_file(self):
        code, out = self.mark("1")
        self.assertEqual(code, 0)
        self.assertEqual(out["ticked"], [])
        self.assertEqual(read(os.path.join(self.spec_dir, "tasks.md")), TASKS)

    def test_second_call_ticks_nothing(self):
        self.mark()
        after_first = read(os.path.join(self.spec_dir, "tasks.md"))
        code, out = self.mark()
        self.assertEqual(out["ticked"], [])
        self.assertEqual(read(os.path.join(self.spec_dir, "tasks.md")), after_first)

    def test_crlf_file_keeps_line_endings(self):
        crlf = TASKS.replace("\n", "\r\n")
        write(os.path.join(self.spec_dir, "tasks.md"), crlf)
        self.mark()
        new = read(os.path.join(self.spec_dir, "tasks.md"))
        self.assertEqual(new.count("\r\n"), crlf.count("\r\n"))
        self.assertEqual(new.count("\n"), crlf.count("\n"))

    def test_unknown_task_is_named_error_and_file_unchanged(self):
        code, out = self.mark("9")
        self.assertEqual(code, 0)
        self.assertEqual(out["error"], "unknown_task")
        self.assertEqual(read(os.path.join(self.spec_dir, "tasks.md")), TASKS)

    def test_missing_tasks_file_is_named_error(self):
        os.remove(os.path.join(self.spec_dir, "tasks.md"))
        code, out = self.mark()
        self.assertEqual(code, 0)
        self.assertEqual(out["error"], "missing_spec_file")

    def test_path_inside_repo_is_resolved(self):
        deep = os.path.join(self.repo, "x")
        os.makedirs(deep)
        code, out = call("mark-done", {"repo": deep, "spec": self.spec, "task_id": "2"})
        self.assertEqual(out["ticked"], ["2", "2.1", "2.2"])

    def test_nested_repo_ticks_inner_spec(self):
        outer = make_repo(os.path.join(self.tmp, "outer"))
        inner = make_repo(os.path.join(outer, "inner"))
        outer_spec = os.path.join(outer, self.spec)
        inner_spec = os.path.join(inner, self.spec)
        for d in (outer_spec, inner_spec):
            write(os.path.join(d, "tasks.md"), TASKS)
            write(os.path.join(d, "requirements.md"), REQS)
        call("mark-done", {"repo": inner, "spec": self.spec, "task_id": "2"})
        self.assertIn("- [x] 2.", read(os.path.join(inner_spec, "tasks.md")))
        self.assertEqual(read(os.path.join(outer_spec, "tasks.md")), TASKS)


def _has_git_ancestor(path):
    cur = os.path.abspath(path)
    while True:
        if os.path.exists(os.path.join(cur, ".git")):
            return True
        parent = os.path.dirname(cur)
        if parent == cur:
            return False
        cur = parent


class RepoDefaultTest(CliTestBase):
    """Review fixes (IAC-700): no fixed default root, cwd when repo is left out."""

    def in_dir(self, path):
        old = os.getcwd()
        os.chdir(path)
        self.addCleanup(os.chdir, old)

    def test_no_repo_uses_current_directory(self):
        deep = os.path.join(self.repo, "a")
        os.makedirs(deep)
        self.in_dir(deep)
        code, out = call("next-task", {"spec": self.spec})
        self.assertEqual(code, 0)
        self.assertEqual(out["repo"], self.repo)
        self.assertEqual(out["task"]["id"], "2")

    def test_no_repo_found_is_named_error(self):
        lone = os.path.join(self.tmp, "lone")
        os.makedirs(lone)
        if _has_git_ancestor(lone):
            self.skipTest("the temp dir sits inside a git repo")
        code, out = call("next-task", {"repo": lone, "spec": self.spec})
        self.assertEqual(code, 0)
        self.assertEqual(out["error"], "repo_not_found")
        self.assertNotIn("task", out)
        code, out = call("mark-done", {"repo": lone, "spec": self.spec, "task_id": "2"})
        self.assertEqual(code, 0)
        self.assertEqual(out["error"], "repo_not_found")

    def test_no_repo_and_cwd_outside_any_repo_is_named_error(self):
        lone = os.path.join(self.tmp, "lone")
        os.makedirs(lone)
        if _has_git_ancestor(lone):
            self.skipTest("the temp dir sits inside a git repo")
        self.in_dir(lone)
        code, out = call("next-task", {"spec": self.spec})
        self.assertEqual(code, 0)
        self.assertEqual(out["error"], "repo_not_found")


DETAIL_TASKS = """# Plan

- [ ] 5. Gate step
  - [ ] 5.1 Write tests first: the check passes, the
    check fails, and the command
    cannot start.
    _Requirements: 1.1_
  - [ ] 5.2 Write `gate_step.py` and the
    `gate` command.
    _Requirements: 1.2_

- [ ] 6. Next
  - [ ] 6.1 Later
"""


class TaskTextTest(CliTestBase):
    """Review fix (IAC-700): task.text carries each sub-task's detail lines."""

    def test_task_text_keeps_sub_task_detail_lines(self):
        write(os.path.join(self.spec_dir, "tasks.md"), DETAIL_TASKS)
        code, out = self.next_task()
        self.assertEqual(code, 0)
        text = out["task"]["text"]
        self.assertIn("check fails, and the command", text)
        self.assertIn("cannot start.", text)
        self.assertIn("`gate` command.", text)
        self.assertNotIn("6.1 Later", text)
        self.assertNotIn("Next", text)

    def test_this_spec_task_text_is_whole(self):
        real = os.path.join(ROOT, ".kiro", "specs", "crosscheck")
        with open(os.path.join(real, "tasks.md"), encoding="utf-8") as fh:
            tasks_text = fh.read()
        with open(os.path.join(real, "requirements.md"), encoding="utf-8") as fh:
            reqs_text = fh.read()
        write(os.path.join(self.spec_dir, "tasks.md"), tasks_text)
        write(os.path.join(self.spec_dir, "requirements.md"), reqs_text)
        for line in tasks_text.splitlines():
            if line.startswith("- [ ] "):
                first_open = line
                break
        else:
            self.skipTest("this spec has no open task")
        code, out = self.next_task()
        self.assertEqual(code, 0)
        text = out["task"]["text"]
        # The block runs from the task's line to the next top-level line,
        # without trailing blank lines. Compare it whole, in order.
        start = tasks_text.index(first_open + "\n")
        end_match = re.compile(r"^\S", re.M).search(tasks_text, start + len(first_open) + 1)
        end = end_match.start() if end_match else len(tasks_text)
        expected = tasks_text[start:end].rstrip("\n")
        self.assertEqual(text, expected)
        self.assertGreater(text.count("\n"), 2)

    def test_malformed_checkbox_is_named_error(self):
        write(os.path.join(self.spec_dir, "tasks.md"), "- [?] 1. Broken\n- [ ] 2. Later\n")
        code, out = self.next_task()
        self.assertEqual(code, 0)
        self.assertEqual(out["error"], "malformed_spec")
        self.assertNotIn("task", out)
        code, out = call("mark-done", {"repo": self.repo, "spec": self.spec, "task_id": "2"})
        self.assertEqual(code, 0)
        self.assertEqual(out["error"], "malformed_spec")
        self.assertEqual(read(os.path.join(self.spec_dir, "tasks.md")), "- [?] 1. Broken\n- [ ] 2. Later\n")

    def test_invalid_requirement_id_is_named_error(self):
        write(os.path.join(self.spec_dir, "tasks.md"), "- [ ] 1. Task\n  - [ ] 1.1 Sub\n    _Requirements: 1._\n")
        code, out = self.next_task()
        self.assertEqual(code, 0)
        self.assertEqual(out["error"], "unknown_requirement")


class UsageErrorTest(unittest.TestCase):
    def test_unknown_command(self):
        code, out = call("frobnicate", {})
        self.assertEqual(code, 1)
        self.assertEqual(out, {"error": "unknown_command"})

    def test_no_command(self):
        stdout = io.StringIO()
        code = cli.main([], stdin=io.StringIO("{}"), stdout=stdout)
        self.assertEqual(code, 1)
        self.assertEqual(json.loads(stdout.getvalue()), {"error": "usage"})

    def test_bad_json(self):
        code, out = call("next-task", "{not json")
        self.assertEqual(code, 1)
        self.assertEqual(out, {"error": "bad_json"})

    def test_empty_input(self):
        code, out = call("next-task", "")
        self.assertEqual(code, 1)
        self.assertEqual(out["error"], "bad_json")

    def test_input_not_an_object(self):
        code, out = call("next-task", "[1, 2]")
        self.assertEqual(code, 1)
        self.assertEqual(out, {"error": "bad_input"})

    def test_missing_field(self):
        code, out = call("next-task", {"repo": "/x"})
        self.assertEqual(code, 1)
        self.assertEqual(out, {"error": "missing_field", "field": "spec"})
        code, out = call("mark-done", {"repo": "/x", "spec": "s"})
        self.assertEqual(code, 1)
        self.assertEqual(out, {"error": "missing_field", "field": "task_id"})

    def test_wrong_field_type(self):
        code, out = call("next-task", {"repo": 5, "spec": "s"})
        self.assertEqual(code, 1)
        self.assertEqual(out["error"], "bad_input")
        code, out = call("next-task", {"repo": "/x", "spec": "s", "protected_branches": "main"})
        self.assertEqual(code, 1)
        self.assertEqual(out["error"], "bad_input")

    def test_output_is_one_json_object_line(self):
        stdout = io.StringIO()
        cli.main(["frobnicate"], stdin=io.StringIO("{}"), stdout=stdout)
        text = stdout.getvalue()
        self.assertTrue(text.endswith("\n"))
        self.assertEqual(text.count("\n"), 1)


class SubprocessTest(CliTestBase):
    def run_cli(self, args, payload):
        env = {"PATH": os.environ.get("PATH", ""), "PYTHONDONTWRITEBYTECODE": "1"}
        return subprocess.run(
            [sys.executable, "-m", "crosscheck.cli"] + args,
            input=payload, capture_output=True, text=True, cwd=ROOT, env=env, timeout=60,
        )

    def test_next_task_exit_zero_and_json(self):
        p = self.run_cli(["next-task"], json.dumps({"repo": self.repo, "spec": self.spec}))
        self.assertEqual(p.returncode, 0, p.stderr)
        self.assertEqual(json.loads(p.stdout)["task"]["id"], "2")

    def test_wrong_branch_still_exit_zero(self):
        write(os.path.join(self.repo, ".git", "HEAD"), "ref: refs/heads/main\n")
        p = self.run_cli(["next-task"], json.dumps({"repo": self.repo, "spec": self.spec}))
        self.assertEqual(p.returncode, 0, p.stderr)
        self.assertEqual(json.loads(p.stdout)["outcome"], "wrong_branch")

    def test_mark_done_exit_zero_and_file_changed(self):
        payload = json.dumps({"repo": self.repo, "spec": self.spec, "task_id": "2"})
        p = self.run_cli(["mark-done"], payload)
        self.assertEqual(p.returncode, 0, p.stderr)
        self.assertEqual(json.loads(p.stdout)["ticked"], ["2", "2.1", "2.2"])
        self.assertIn("- [x] 2. Open task", read(os.path.join(self.spec_dir, "tasks.md")))

    def test_unknown_command_exit_one(self):
        p = self.run_cli(["nope"], "{}")
        self.assertEqual(p.returncode, 1)
        self.assertEqual(json.loads(p.stdout), {"error": "unknown_command"})

    def test_bad_json_exit_one(self):
        p = self.run_cli(["next-task"], "not json")
        self.assertEqual(p.returncode, 1)
        self.assertEqual(json.loads(p.stdout), {"error": "bad_json"})

    def test_missing_field_exit_one(self):
        p = self.run_cli(["mark-done"], json.dumps({"repo": self.repo}))
        self.assertEqual(p.returncode, 1)
        self.assertEqual(json.loads(p.stdout)["error"], "missing_field")


if __name__ == "__main__":
    unittest.main()
