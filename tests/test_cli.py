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
from crosscheck import review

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


import shlex  # noqa: E402
from unittest import mock  # noqa: E402  (used by the gate and fingerprint tests)


class FakeGit:
    """Stands in for the git runner, runner(args, cwd). Runs no real git.

    `diff` answers with a marker naming the cwd. `ls-files -co` lists the files
    under cwd, the way git would: not .git, not a nested repo, and not `ignored`
    when the command asks for `--exclude-standard`.
    """

    def __init__(self, fail=None, ignored=()):
        self.calls = []
        self.fail = fail
        self.ignored = set(ignored)

    def __call__(self, args, cwd):
        self.calls.append((list(args), cwd))
        if self.fail is not None:
            raise self.fail
        if args[:2] == ["git", "diff"]:
            return "diff-marker for %s\n" % cwd
        if "--others" in args:
            return ""
        if args[:2] == ["git", "ls-files"]:
            return "".join(name + "\0" for name in self.listing(cwd, "--exclude-standard" in args))
        raise AssertionError("unexpected git command: %r" % (args,))

    def listing(self, cwd, exclude=True):
        names = []
        for base, dirs, files in os.walk(cwd):
            dirs[:] = [d for d in dirs if d != ".git"
                       and not os.path.exists(os.path.join(base, d, ".git"))]
            for name in files:
                rel = os.path.relpath(os.path.join(base, name), cwd)
                if not (exclude and rel in self.ignored):
                    names.append(rel)
        return sorted(names)


class GateCliBase(CliTestBase):
    def use_git(self, fake):
        patcher = mock.patch.object(cli, "GIT_RUNNER", fake)
        patcher.start()
        self.addCleanup(patcher.stop)
        return fake

    def in_dir(self, path):
        old = os.getcwd()
        os.chdir(path)
        self.addCleanup(os.chdir, old)

    def script(self, name, source, repo=None):
        """Write a tiny script in the repo and return its check command."""
        path = os.path.join(repo or self.repo, name)
        write(path, source)
        return " ".join([shlex.quote(sys.executable), shlex.quote(path)])

    def lone_dir(self):
        lone = os.path.join(self.tmp, "lone")
        os.makedirs(lone)
        if _has_git_ancestor(lone):
            self.skipTest("the temp dir sits inside a git repo")
        return lone


class GateCommandTest(GateCliBase):
    def setUp(self):
        super().setUp()
        self.git = self.use_git(FakeGit())

    def gate(self, command, **extra):
        payload = {"repo": self.repo, "check_command": command}
        payload.update(extra)
        return call("gate", payload)

    def test_passing_check_has_the_table_fields(self):
        code, out = self.gate(self.script("ok.py", "print('all good')\n"))
        self.assertEqual(code, 0)
        self.assertEqual(set(out), {"status", "exit_code", "output_tail", "diff"})
        self.assertEqual(out["status"], "passed")
        self.assertEqual(out["exit_code"], 0)
        self.assertIn("all good", out["output_tail"])
        self.assertIn("diff-marker", out["diff"])

    def test_failing_check_is_failed_with_its_exit_code(self):
        code, out = self.gate(self.script(
            "bad.py", "import sys\nprint('nope', file=sys.stderr)\nsys.exit(2)\n"))
        self.assertEqual(code, 0)
        self.assertEqual(out["status"], "failed")
        self.assertEqual(out["exit_code"], 2)
        self.assertIn("nope", out["output_tail"])

    def test_timeout_field_is_used(self):
        code, out = self.gate(self.script("slow.py", "import time\ntime.sleep(30)\n"),
                              timeout=1)
        self.assertEqual(code, 0)
        self.assertEqual(out["status"], "failed")
        self.assertIsNone(out["exit_code"])
        self.assertIn("timeout", out["reason"].lower())

    def test_unstartable_command_is_error_with_a_reason(self):
        code, out = self.gate(os.path.join(self.repo, "no-such-program-xyz"))
        self.assertEqual(code, 0)
        self.assertEqual(out["status"], "error")
        self.assertIsNone(out["exit_code"])
        self.assertTrue(out["reason"])

    def test_git_unavailable_makes_the_gate_an_error(self):
        self.use_git(FakeGit(fail=FileNotFoundError("git")))
        code, out = self.gate(self.script("ok.py", "print('fine')\n"))
        self.assertEqual(code, 0)
        self.assertEqual(out["status"], "error")
        self.assertEqual(out["reason"], "git_unavailable")
        self.assertEqual(out["diff"], "")

    def test_diff_and_check_cover_the_given_repo(self):
        cmd = self.script("cwd.py", "import os\nprint(os.path.realpath(os.getcwd()))\n")
        sub = os.path.join(self.repo, "a", "b")
        os.makedirs(sub)
        code, out = call("gate", {"repo": sub, "check_command": cmd})
        self.assertEqual(code, 0)
        self.assertEqual(out["output_tail"].strip(), self.repo)
        self.assertTrue(self.git.calls)
        for args, cwd in self.git.calls:
            self.assertEqual(cwd, self.repo)

    def test_no_repo_uses_the_current_directory(self):
        cmd = self.script("cwd.py", "import os\nprint(os.path.realpath(os.getcwd()))\n")
        deep = os.path.join(self.repo, "a")
        os.makedirs(deep)
        self.in_dir(deep)
        code, out = call("gate", {"check_command": cmd})
        self.assertEqual(code, 0)
        self.assertEqual(out["output_tail"].strip(), self.repo)

    def test_repo_not_found_is_a_named_error_with_exit_zero(self):
        lone = self.lone_dir()
        code, out = call("gate", {"repo": lone, "check_command": sys.executable})
        self.assertEqual(code, 0)
        self.assertEqual(out["error"], "repo_not_found")
        self.assertNotIn("status", out)
        self.assertEqual(self.git.calls, [])

    def test_no_repo_and_cwd_outside_any_repo_is_repo_not_found(self):
        self.in_dir(self.lone_dir())
        code, out = call("gate", {"check_command": sys.executable})
        self.assertEqual(code, 0)
        self.assertEqual(out["error"], "repo_not_found")

    def test_missing_check_command_is_a_usage_error(self):
        code, out = call("gate", {"repo": self.repo})
        self.assertEqual(code, 1)
        self.assertEqual(out, {"error": "missing_field", "field": "check_command"})

    def test_bad_field_types_are_usage_errors(self):
        for payload in ({"check_command": 5}, {"check_command": ""},
                        {"check_command": "x", "timeout": "10"},
                        {"check_command": "x", "timeout": 0},
                        {"check_command": "x", "timeout": -3},
                        {"check_command": "x", "timeout": True},
                        {"check_command": "x", "repo": 5}):
            code, out = call("gate", dict(payload, repo=payload.get("repo", self.repo)))
            self.assertEqual(code, 1, payload)
            self.assertEqual(out["error"], "bad_input", payload)


class NestedGateTest(GateCliBase):
    """A repo nested inside another is its own repo: its diff covers only itself."""

    def setUp(self):
        super().setUp()
        self.outer = make_repo(os.path.join(self.tmp, "outer"), "ref: refs/heads/main\n")
        self.inner = make_repo(os.path.join(self.outer, "sub", "inner"),
                               "ref: refs/heads/work\n")
        write(os.path.join(self.outer, "outer.txt"), "outer\n")
        write(os.path.join(self.inner, "inner.txt"), "inner\n")
        self.inside = os.path.join(self.inner, "src", "pkg")
        os.makedirs(self.inside)
        self.git = self.use_git(FakeGit())

    def test_gate_diff_covers_only_the_inner_repo(self):
        cmd = self.script("ok.py", "print('ok')\n", repo=self.inner)
        code, out = call("gate", {"repo": self.inside, "check_command": cmd})
        self.assertEqual(code, 0)
        self.assertEqual(out["status"], "passed")
        self.assertIn(self.inner, out["diff"])
        self.assertNotIn(self.outer + "\n", out["diff"])
        self.assertTrue(self.git.calls)
        for args, cwd in self.git.calls:
            self.assertEqual(cwd, self.inner)

    def test_fingerprint_covers_only_the_inner_repo(self):
        def digest():
            code, out = call("fingerprint", {"repo": self.inside})
            self.assertEqual(code, 0)
            return out["digest"]

        before = digest()
        write(os.path.join(self.outer, "outer.txt"), "changed outside\n")
        write(os.path.join(self.outer, "new-outer.txt"), "more\n")
        self.assertEqual(digest(), before)
        write(os.path.join(self.inner, "inner.txt"), "changed inside\n")
        self.assertNotEqual(digest(), before)
        for args, cwd in self.git.calls:
            self.assertEqual(cwd, self.inner)

    def test_inner_repo_check_runs_at_the_inner_root(self):
        cmd = self.script("cwd.py", "import os\nprint(os.path.realpath(os.getcwd()))\n",
                          repo=self.inner)
        code, out = call("gate", {"repo": self.inside, "check_command": cmd})
        self.assertEqual(out["output_tail"].strip(), self.inner)


class FingerprintCommandTest(GateCliBase):
    def setUp(self):
        super().setUp()
        self.git = self.use_git(FakeGit(ignored=[os.path.join(".claude", "settings.local.json")]))

    def digest(self, **extra):
        payload = {"repo": self.repo}
        payload.update(extra)
        code, out = call("fingerprint", payload)
        self.assertEqual(code, 0)
        return out

    def test_output_is_one_digest_field(self):
        out = self.digest()
        self.assertEqual(set(out), {"digest"})
        self.assertRegex(out["digest"], r"^[0-9a-f]{64}$")

    def test_stable_when_nothing_changes(self):
        self.assertEqual(self.digest(), self.digest())

    def test_changes_when_a_tracked_file_or_a_new_file_changes(self):
        before = self.digest()["digest"]
        write(os.path.join(self.repo, ".kiro", "specs", "demo", "tasks.md"), TASKS + "\n")
        after_edit = self.digest()["digest"]
        self.assertNotEqual(after_edit, before)
        write(os.path.join(self.repo, "brand_new.py"), "print(1)\n")
        self.assertNotEqual(self.digest()["digest"], after_edit)

    def test_git_ignored_file_does_not_change_it(self):
        before = self.digest()["digest"]
        write(os.path.join(self.repo, ".claude", "settings.local.json"), "{}\n")
        self.assertEqual(self.digest()["digest"], before)

    def test_no_repo_uses_the_current_directory(self):
        explicit = self.digest()["digest"]
        deep = os.path.join(self.repo, "a")
        os.makedirs(deep)
        self.in_dir(deep)
        code, out = call("fingerprint", {})
        self.assertEqual(code, 0)
        self.assertEqual(out["digest"], explicit)

    def test_repo_not_found_is_a_named_error_with_exit_zero(self):
        code, out = call("fingerprint", {"repo": self.lone_dir()})
        self.assertEqual(code, 0)
        self.assertEqual(out["error"], "repo_not_found")
        self.assertNotIn("digest", out)

    def test_bad_repo_type_is_a_usage_error(self):
        code, out = call("fingerprint", {"repo": 5})
        self.assertEqual(code, 1)
        self.assertEqual(out["error"], "bad_input")


@unittest.skipUnless(shutil.which("git"), "needs git")
class NoCommitsGateTest(CliTestBase):
    """A repo with no commits yet still gets a diff (IAC-701 review)."""

    def test_passing_check_on_a_repo_with_no_commits_is_passed_with_a_diff(self):
        repo = os.path.realpath(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, repo, True)
        subprocess.run(["git", "init", "-q", repo], check=True, capture_output=True)
        write(os.path.join(repo, "new.txt"), "first file\n")
        code, out = call("gate", {"repo": repo, "check_command": shlex.join([sys.executable, "-c", "pass"])})
        self.assertEqual(code, 0)
        self.assertEqual(out["status"], "passed", out)
        self.assertIn("+first file", out["diff"])


class ReviewPromptCommandTest(unittest.TestCase):
    TASK = {"id": "9", "title": "Frob", "text": "- [ ] 9. Frobnicate the widget",
            "requirement_ids": ["9.1"], "requirement_text": "9.1 THE app SHALL frobnicate.",
            "subtask_ids": []}
    DIFF = "diff --git a/w.py b/w.py\n+def frob(): pass\n"

    def review(self, **overrides):
        payload = {"task": dict(self.TASK), "diff": self.DIFF}
        payload.update(overrides)
        return call("review-prompt", payload)

    def test_output_is_one_prompt_field(self):
        code, out = self.review()
        self.assertEqual(code, 0)
        self.assertEqual(set(out), {"prompt"})
        self.assertIsInstance(out["prompt"], str)

    def test_prompt_holds_task_text_requirement_text_and_diff(self):
        _, out = self.review()
        self.assertIn(self.TASK["text"], out["prompt"])
        self.assertIn(self.TASK["requirement_text"], out["prompt"])
        self.assertIn(self.DIFF, out["prompt"])

    def test_prompt_holds_both_verdict_strings_and_read_only(self):
        _, out = self.review()
        self.assertIn("VERDICT: PASS", out["prompt"])
        self.assertIn("VERDICT: NEEDS_CHANGES", out["prompt"])
        self.assertIn("read only", out["prompt"].lower())

    def test_other_task_fields_are_not_in_the_prompt(self):
        task = dict(self.TASK, title="UNIQUE-TITLE-MARKER", id="UNIQUE-ID-MARKER")
        _, out = self.review(task=task)
        self.assertNotIn("UNIQUE-TITLE-MARKER", out["prompt"])
        self.assertNotIn("UNIQUE-ID-MARKER", out["prompt"])

    def test_prompt_is_built_from_text_requirement_text_and_diff_only(self):
        task = dict(self.TASK, subtask_ids=["9.1", "9.2"], requirement_ids=["9.9"], extra="x")
        _, out = self.review(task=task)
        self.assertEqual(out["prompt"],
                         review.build_prompt(self.TASK["text"], self.TASK["requirement_text"], self.DIFF))

    def test_task_with_only_text_and_requirement_text_is_enough(self):
        task = {"text": "the task", "requirement_text": "the reqs"}
        code, out = self.review(task=task)
        self.assertEqual(code, 0)
        self.assertIn("the task", out["prompt"])

    def test_empty_diff_is_allowed(self):
        code, out = self.review(diff="")
        self.assertEqual(code, 0)
        self.assertIn("prompt", out)

    def test_task_not_an_object_is_a_usage_error(self):
        for task in ["text", 5, None, ["text"], True]:
            with self.subTest(task=task):
                code, out = self.review(task=task)
                self.assertEqual(code, 1)
                self.assertEqual(out["error"], "bad_input")

    def test_task_lacking_text_or_requirement_text_is_a_usage_error(self):
        for missing in ["text", "requirement_text"]:
            with self.subTest(missing=missing):
                task = {k: v for k, v in self.TASK.items() if k != missing}
                code, out = self.review(task=task)
                self.assertEqual(code, 1)
                self.assertIn(out["error"], {"bad_input", "missing_field"})

    def test_task_text_fields_not_strings_are_a_usage_error(self):
        for field in ["text", "requirement_text"]:
            for value in [None, 5, ["x"]]:
                with self.subTest(field=field, value=value):
                    code, out = self.review(task=dict(self.TASK, **{field: value}))
                    self.assertEqual(code, 1)
                    self.assertEqual(out["error"], "bad_input")

    def test_missing_task_is_a_usage_error(self):
        code, out = call("review-prompt", {"diff": self.DIFF})
        self.assertEqual(code, 1)
        self.assertEqual(out, {"error": "missing_field", "field": "task"})

    def test_missing_or_non_string_diff_is_a_usage_error(self):
        code, out = call("review-prompt", {"task": dict(self.TASK)})
        self.assertEqual(code, 1)
        self.assertEqual(out, {"error": "missing_field", "field": "diff"})
        for diff in [None, 5, ["x"]]:
            with self.subTest(diff=diff):
                code, out = self.review(diff=diff)
                self.assertEqual(code, 1)
                self.assertEqual(out["error"], "bad_input")

    def test_cited_output_of_next_task_works_unchanged(self):
        # The loop passes the task object from next-task straight through.
        tmp = os.path.realpath(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, tmp, True)
        repo = make_repo(os.path.join(tmp, "repo"))
        write(os.path.join(repo, ".kiro", "specs", "demo", "tasks.md"), TASKS)
        write(os.path.join(repo, ".kiro", "specs", "demo", "requirements.md"), REQS)
        code, nxt = call("next-task", {"repo": repo, "spec": ".kiro/specs/demo"})
        self.assertEqual(code, 0)
        code, out = self.review(task=nxt["task"])
        self.assertEqual(code, 0)
        self.assertIn(nxt["task"]["text"], out["prompt"])
        self.assertNotIn(repo, out["prompt"])
        self.assertNotIn("task-branch", out["prompt"])


class ParseVerdictCommandTest(unittest.TestCase):
    def parse(self, text):
        return call("parse-verdict", {"text": text})

    def test_pass(self):
        code, out = self.parse("- fine\nVERDICT: PASS\n")
        self.assertEqual(code, 0)
        self.assertEqual(out, {"verdict": "PASS", "findings": "- fine"})

    def test_needs_changes(self):
        code, out = self.parse("- a.py: wrong\n- b.py: missing\nVERDICT: NEEDS_CHANGES")
        self.assertEqual(code, 0)
        self.assertEqual(out, {"verdict": "NEEDS_CHANGES", "findings": "- a.py: wrong\n- b.py: missing"})

    def test_none_keeps_the_whole_text_as_findings(self):
        text = "VERDICT: PASS\nbut then more text"
        code, out = self.parse(text)
        self.assertEqual(code, 0)
        self.assertEqual(out, {"verdict": "none", "findings": text})

    def test_lowercase_is_none(self):
        code, out = self.parse("x\nverdict: pass")
        self.assertEqual(code, 0)
        self.assertEqual(out["verdict"], "none")

    def test_empty_string_is_none(self):
        code, out = self.parse("")
        self.assertEqual(code, 0)
        self.assertEqual(out, {"verdict": "none", "findings": ""})

    def test_output_fields_are_verdict_and_findings(self):
        _, out = self.parse("x\nVERDICT: PASS")
        self.assertEqual(set(out), {"verdict", "findings"})

    def test_text_not_a_string_is_a_usage_error(self):
        for text in [None, 5, ["VERDICT: PASS"], {"a": 1}, True]:
            with self.subTest(text=text):
                code, out = self.parse(text)
                self.assertEqual(code, 1)
                self.assertEqual(out["error"], "bad_input")

    def test_missing_text_is_a_usage_error(self):
        code, out = call("parse-verdict", {})
        self.assertEqual(code, 1)
        self.assertEqual(out, {"error": "missing_field", "field": "text"})

    def test_subprocess_round_trip(self):
        root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
        proc = subprocess.run([sys.executable, "-m", "crosscheck.cli", "parse-verdict"], cwd=root,
                              input=json.dumps({"text": "ok\nVERDICT: PASS"}).encode("utf-8"),
                              capture_output=True, timeout=30)
        self.assertEqual(proc.returncode, 0, proc.stderr)
        self.assertEqual(json.loads(proc.stdout), {"verdict": "PASS", "findings": "ok"})


if __name__ == "__main__":
    unittest.main()
