"""Tests for crosscheck/gate_step.py (task 5.1). Written before the module.

Contract these tests fix (task 5.2 writes the code to match):

- run_check(repo, check_command, timeout=600) -> dict with `status`
  ("passed", "failed", "error"), `exit_code` (int, or None for a timeout or an
  error), `output_tail` (str, last 200 lines of stdout and stderr, redacted)
  and, for a timeout or an error, a non-empty `reason` string.
- build_diff(repo, runner) -> {"diff": str}, or {"error": "git_unavailable"}
  when the runner raises. runner(args, cwd) takes a git argument list and the
  repo path and returns stdout text. It raises on a non-zero exit.
- list_files(repo, runner) -> relative paths that exist. runner(args, cwd) is
  the same shape as for build_diff and returns the stdout of `git ls-files -co
  --exclude-standard -z`. A runner that raises means a tree walk that skips .git,
  local, .crosscheck, node_modules and __pycache__.
- fingerprint(repo, runner) -> a hex digest over that list: names and contents.

No test runs real git, the full suite or the repo's check command.
"""
import importlib
import json
import os
import shlex
import shutil
import sys
import tempfile
import time
import unittest
from unittest import mock


def _fake(*parts):
    """Build a credential-shaped string at run time, never written whole."""
    return "".join(parts)


def _listing(names):
    """What `git ls-files -z` prints: each name ends with a NUL."""
    return "".join(name + "\0" for name in names)


class GateTestCase(unittest.TestCase):
    def setUp(self):
        self.gate_step = importlib.import_module("crosscheck.gate_step")
        self.repo = os.path.realpath(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.repo, True)
        self.put(".git/HEAD", "ref: refs/heads/work\n")

    def put(self, rel, text="plain\n"):
        path = os.path.join(self.repo, rel)
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, "w", encoding="utf-8") as fh:
            fh.write(text)
        return path

    def command(self, script_name, source, *args):
        """Write a tiny script into the repo and return a check command for it."""
        self.put(script_name, source)
        return shlex.join([sys.executable, os.path.join(self.repo, script_name)] + list(args))


class RunCheckTest(GateTestCase):
    def run_check(self, command, timeout=30):
        return self.gate_step.run_check(self.repo, command, timeout=timeout)

    def test_exit_zero_is_passed(self):
        cmd = self.command("ok.py", "print('all good')\n")
        result = self.run_check(cmd)
        self.assertEqual(result["status"], "passed")
        self.assertEqual(result["exit_code"], 0)
        self.assertIn("all good", result["output_tail"])

    def test_non_zero_exit_is_failed_and_keeps_stderr(self):
        cmd = self.command("bad.py", "import sys\nprint('boom', file=sys.stderr)\nsys.exit(3)\n")
        result = self.run_check(cmd)
        self.assertEqual(result["status"], "failed")
        self.assertEqual(result["exit_code"], 3)
        self.assertIn("boom", result["output_tail"])

    def test_runs_from_the_repo_root(self):
        cmd = self.command("cwd.py", "import os\nprint(os.path.realpath(os.getcwd()))\n")
        result = self.run_check(cmd)
        self.assertEqual(result["output_tail"].strip(), self.repo)

    def test_timeout_is_failed_with_a_reason(self):
        cmd = self.command("slow.py", "import time\ntime.sleep(30)\n")
        start = time.monotonic()
        result = self.run_check(cmd, timeout=1)
        self.assertLess(time.monotonic() - start, 15)
        self.assertEqual(result["status"], "failed")
        self.assertIsNone(result["exit_code"])
        self.assertIn("timeout", result["reason"].lower())

    def test_unstartable_command_is_error_with_a_reason(self):
        missing = os.path.join(self.repo, "no-such-program-xyz")
        result = self.run_check(shlex.join([missing, "--flag"]))
        self.assertEqual(result["status"], "error")
        self.assertIsNone(result["exit_code"])
        self.assertTrue(result["reason"])

    def test_output_tail_keeps_only_the_last_200_lines(self):
        cmd = self.command("many.py", "for i in range(300):\n    print('line %d' % i)\n")
        result = self.run_check(cmd)
        lines = result["output_tail"].splitlines()
        self.assertEqual(len(lines), 200)
        self.assertEqual(lines[-1], "line 299")
        self.assertEqual(lines[0], "line 100")

    def test_short_output_is_kept_whole(self):
        cmd = self.command("few.py", "print('a')\nprint('b')\n")
        result = self.run_check(cmd)
        self.assertEqual(result["output_tail"].splitlines(), ["a", "b"])

    def test_credential_shapes_are_masked_but_plain_text_stays(self):
        gh = _fake("gh", "p_", "a" * 36)
        pat = _fake("github", "_pat_", "B" * 40)
        sk = _fake("sk", "-", "Zy9" * 10)
        bearer = _fake("Bearer ", "q1" * 20)
        auth = _fake("Authorization: ", "Basic ", "dXNlcjpwYXNzd29yZA" * 2)
        tok = _fake("token", "=", "0123456789abcdef" * 3)
        pwd = _fake("password", ": ", "QUJDREVGR0hJSktMTU5PUA" * 2)
        source = (
            "import sys\n"
            "for a in sys.argv[1:5]:\n"
            "    print('out ' + a)\n"
            "for a in sys.argv[5:]:\n"
            "    print('err ' + a, file=sys.stderr)\n"
            "print('tests passed in 0.5s')\n"
            "print('token count: 3')\n"
        )
        cmd = self.command("secrets.py", source, gh, pat, sk, bearer, auth, tok, pwd)
        tail = self.run_check(cmd)["output_tail"]
        for secret in (gh, pat, sk, "q1" * 20, "dXNlcjpwYXNzd29yZA" * 2,
                       "0123456789abcdef" * 3, "QUJDREVGR0hJSktMTU5PUA" * 2,
                       "a" * 36, "B" * 40):
            self.assertNotIn(secret, tail)
        self.assertIn("tests passed in 0.5s", tail)
        self.assertIn("token count: 3", tail)

    def test_child_sees_only_path_home_and_bytecode_flag(self):
        source = "import json, os\nprint(json.dumps(dict(os.environ)))\n"
        cmd = self.command("env.py", source)
        leaked = _fake("CROSSCHECK_", "LEAK")
        with mock.patch.dict(os.environ, {leaked: "x", "SOME_SECRET": "y"}):
            parent_path = os.environ.get("PATH", "")
            parent_home = os.environ.get("HOME", "")
            result = self.run_check(cmd)
        seen = json.loads(result["output_tail"])
        # Python may add LC_CTYPE to itself when it starts in the C locale.
        seen.pop("LC_CTYPE", None)
        self.assertEqual(sorted(seen), ["HOME", "PATH", "PYTHONDONTWRITEBYTECODE"])
        self.assertEqual(seen["PATH"], parent_path)
        self.assertEqual(seen["PYTHONDONTWRITEBYTECODE"], "1")
        self.assertNotEqual(seen["HOME"], parent_home)
        self.assertTrue(os.path.isabs(seen["HOME"]))
        self.assertNotEqual(os.path.realpath(seen["HOME"]), self.repo)

    def test_child_home_is_a_real_directory_while_it_runs(self):
        source = "import os\nprint(os.path.isdir(os.environ['HOME']))\n"
        cmd = self.command("home.py", source)
        self.assertEqual(self.run_check(cmd)["output_tail"].strip(), "True")

    def test_no_shell_so_a_semicolon_is_one_argument(self):
        cmd = self.command("argv.py", "import sys\nprint(repr(sys.argv[1:]))\n",
                           "one;two", "&&", "echo hacked")
        result = self.run_check(cmd)
        self.assertIn("'one;two'", result["output_tail"])
        self.assertEqual(result["status"], "passed")

    def test_unquoted_semicolon_is_not_a_command_separator(self):
        self.put("argv2.py", "import sys\nprint(repr(sys.argv[1:]))\n")
        script = os.path.join(self.repo, "argv2.py")
        cmd = "%s %s one;echo hacked" % (shlex.quote(sys.executable), shlex.quote(script))
        result = self.run_check(cmd)
        self.assertEqual(result["status"], "passed")
        self.assertIn("one;echo", result["output_tail"])
        self.assertIn("hacked", result["output_tail"])
        self.assertEqual(result["output_tail"].count("hacked"), 1)


class BuildDiffTest(GateTestCase):
    def make_runner(self, tracked_diff="", untracked=(), fail=None):
        calls = []

        def runner(args, cwd):
            calls.append((list(args), cwd))
            if fail is not None:
                raise fail
            if args[:2] == ["git", "diff"]:
                return tracked_diff
            if args[:2] == ["git", "ls-files"] and "--others" in args:
                sep = "\0" if "-z" in args else "\n"
                return "".join(name + sep for name in untracked)
            raise AssertionError("unexpected git command: %r" % (args,))

        runner.calls = calls
        return runner

    def test_tracked_changes_come_from_git_diff_head(self):
        tracked = ("diff --git a/a.py b/a.py\n--- a/a.py\n+++ b/a.py\n"
                   "@@ -1 +1 @@\n-old\n+new\n")
        runner = self.make_runner(tracked_diff=tracked)
        result = self.gate_step.build_diff(self.repo, runner)
        self.assertNotIn("error", result)
        self.assertIn("+new", result["diff"])
        self.assertIn("-old", result["diff"])
        diff_calls = [c for c in runner.calls if c[0][:2] == ["git", "diff"]]
        self.assertEqual(len(diff_calls), 1)
        self.assertIn("HEAD", diff_calls[0][0])

    def test_untracked_file_is_rendered_as_an_added_file(self):
        self.put("sub/new.txt", "hello\nworld\n")
        runner = self.make_runner(untracked=["sub/new.txt"])
        result = self.gate_step.build_diff(self.repo, runner)
        diff = result["diff"]
        self.assertIn("sub/new.txt", diff)
        self.assertIn("/dev/null", diff)
        self.assertIn("+hello", diff)
        self.assertIn("+world", diff)

    def test_tracked_and_untracked_appear_together(self):
        self.put("new.txt", "fresh\n")
        runner = self.make_runner(tracked_diff="diff --git a/a b/a\n+tracked-change\n",
                                  untracked=["new.txt"])
        diff = self.gate_step.build_diff(self.repo, runner)["diff"]
        self.assertIn("+tracked-change", diff)
        self.assertIn("+fresh", diff)

    def test_commands_are_read_only_and_run_in_the_repo(self):
        runner = self.make_runner()
        self.gate_step.build_diff(self.repo, runner)
        self.assertTrue(runner.calls)
        for args, cwd in runner.calls:
            self.assertEqual(args[0], "git")
            self.assertIn(args[1], ("diff", "ls-files"))
            self.assertEqual(os.path.realpath(cwd), self.repo)

    def test_empty_change_gives_an_empty_diff(self):
        result = self.gate_step.build_diff(self.repo, self.make_runner())
        self.assertEqual(result["diff"].strip(), "")

    def test_runner_that_raises_gives_git_unavailable(self):
        runner = self.make_runner(fail=FileNotFoundError("git"))
        self.assertEqual(self.gate_step.build_diff(self.repo, runner),
                         {"error": "git_unavailable"})

    def test_runner_that_exits_non_zero_gives_git_unavailable(self):
        import subprocess
        runner = self.make_runner(fail=subprocess.CalledProcessError(128, ["git"]))
        self.assertEqual(self.gate_step.build_diff(self.repo, runner),
                         {"error": "git_unavailable"})


class ListFilesTest(GateTestCase):
    @staticmethod
    def broken(args, cwd):
        raise OSError("git is not available")

    def test_runner_list_is_used_and_missing_paths_skipped(self):
        self.put("a.txt")
        self.put("local/x.md")
        names = self.gate_step.list_files(
            self.repo, lambda args, cwd: _listing(["a.txt", "gone.txt"]))
        self.assertEqual(names, ["a.txt"])

    def test_runner_gets_the_repo_path(self):
        seen = []

        def runner(args, cwd):
            seen.append(cwd)
            return ""

        self.gate_step.list_files(self.repo, runner)
        self.assertEqual(seen, [self.repo])

    def test_name_with_a_tab_survives(self):
        self.put("tab\tname.md")
        names = self.gate_step.list_files(
            self.repo, lambda args, cwd: _listing(["tab\tname.md"]))
        self.assertEqual(names, ["tab\tname.md"])

    def test_walk_fallback_skips_the_named_folders(self):
        self.put("ok.txt")
        self.put("sub/y.py")
        self.put("local/x.md")
        self.put(".crosscheck/n.md")
        self.put("node_modules/p/i.js")
        self.put("sub/__pycache__/y.pyc")
        self.put(".git/config")
        names = sorted(self.gate_step.list_files(self.repo, self.broken))
        self.assertEqual(names, ["ok.txt", os.path.join("sub", "y.py")])

    def test_walk_fallback_keeps_files_outside_the_skipped_folders(self):
        self.put("doc.md")
        self.put(".claude/settings.json")
        names = sorted(self.gate_step.list_files(self.repo, self.broken))
        self.assertEqual(names, [os.path.join(".claude", "settings.json"), "doc.md"])


class FingerprintTest(GateTestCase):
    def setUp(self):
        super().setUp()
        self.put("a.py", "print(1)\n")
        self.put("b.py", "print(2)\n")
        self.listed = ["a.py", "b.py"]

    def runner(self, args, cwd):
        return _listing(self.listed)

    def digest(self):
        return self.gate_step.fingerprint(self.repo, self.runner)

    def test_digest_is_a_string_and_stable_when_nothing_changes(self):
        first = self.digest()
        self.assertIsInstance(first, str)
        self.assertTrue(first)
        self.assertEqual(self.digest(), first)

    def test_digest_changes_when_a_tracked_file_changes(self):
        before = self.digest()
        self.put("a.py", "print(1000)\n")
        self.assertNotEqual(self.digest(), before)

    def test_digest_changes_when_a_new_non_ignored_file_appears(self):
        before = self.digest()
        self.put("c.py", "print(3)\n")
        self.listed.append("c.py")
        self.assertNotEqual(self.digest(), before)

    def test_digest_changes_when_a_listed_file_is_deleted(self):
        before = self.digest()
        os.remove(os.path.join(self.repo, "b.py"))
        self.assertNotEqual(self.digest(), before)

    def test_digest_ignores_a_git_ignored_file_the_runner_does_not_list(self):
        before = self.digest()
        self.put(".claude/settings.local.json", "{}\n")
        self.assertEqual(self.digest(), before)

    def test_digest_uses_the_tree_walk_when_the_runner_raises(self):
        def broken(args, cwd):
            raise OSError("no git")

        before = self.gate_step.fingerprint(self.repo, broken)
        self.put("local/ignored.md", "x\n")
        self.assertEqual(self.gate_step.fingerprint(self.repo, broken), before)
        self.put("new.py", "print(4)\n")
        self.assertNotEqual(self.gate_step.fingerprint(self.repo, broken), before)


if __name__ == "__main__":
    unittest.main()
