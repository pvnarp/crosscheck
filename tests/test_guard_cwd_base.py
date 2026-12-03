"""IAC-720 review fix round 3, items 1 and 4: the session map and --only-in-roots are gone.

The owner dropped the global hook and the session map. The guard has no `--only-in-roots` and no
`--session-map`, so nothing replaces the event cwd and nothing exempts a session. Regression tests for the
review findings that came from that design: a relative sign-in read with the event cwd at a home stays denied,
and a broken `.git` file grants nothing. Every path is a fake home or a temp dir.
"""
import inspect
import io
import json
import os
import shutil
import tempfile
import unittest

from crosscheck import guard, install_guard

KEY = "dashboard:chat-1"


class Base(unittest.TestCase):
    def setUp(self):
        self.tmp = os.path.realpath(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.tmp, True)
        self.root = os.path.join(self.tmp, "root")
        self.other = os.path.join(self.tmp, "other")
        self.home = os.path.join(self.tmp, "home")
        for d in (self.root, self.other, os.path.join(self.home, ".codex")):
            os.makedirs(d)
        with open(os.path.join(self.home, ".codex", "auth.json"), "w") as fh:
            fh.write("fake")
        self.map_path = os.path.join(self.tmp, "session_map.json")

    def write_map(self, cwd):
        with open(self.map_path, "w") as fh:
            json.dump({KEY: {"sid": "s", "cwd": cwd}}, fh)

    def run_guard(self, event, *flags):
        err = io.StringIO()
        argv = ["--root", self.root, "--home", self.home] + list(flags)
        code = guard.main(argv, stdin=io.StringIO(json.dumps(event)), stderr=err)
        return code, err.getvalue()


class FlagsGoneTest(Base):
    def test_only_in_roots_with_a_session_map_exempts_nothing(self):
        self.write_map(self.other)
        event = {"tool_name": "execute_bash", "tool_input": {"command": "git push"}, "cwd": "/",
                 "session_key": KEY}
        code, err = self.run_guard(event, "--only-in-roots", "--session-map", self.map_path)
        self.assertEqual(code, 2, err)
        self.assertIn("git", err)

    def test_a_session_map_does_not_replace_the_event_cwd(self):
        self.write_map(self.root)
        event = {"tool_name": "fs_write", "tool_input": {"path": "a.txt", "content": "x"}, "cwd": self.other,
                 "session_key": KEY}
        code, err = self.run_guard(event, "--session-map", self.map_path)
        self.assertEqual(code, 2, err)

    def test_guard_has_no_session_code(self):
        for name in ("_session_cwd", "_exempt_session", "_git_common_dir", "_path_in_roots"):
            self.assertFalse(hasattr(guard, name), name)

    def test_install_guard_takes_only_also_roots(self):
        self.assertEqual(list(inspect.signature(install_guard.entry).parameters), ["also_roots"])
        self.assertEqual(list(inspect.signature(install_guard.install).parameters), ["path", "also_roots"])
        self.assertFalse(hasattr(install_guard, "default_session_map"))
        command = install_guard.entry([self.other])["command"]
        self.assertNotIn("--only-in-roots", command)
        self.assertNotIn("--session-map", command)


class SignInBaseTest(Base):
    def read(self, rel, cwd, **extra):
        event = {"tool_name": "fs_read", "tool_input": {"path": rel}, "cwd": cwd}
        event.update(extra)
        return event

    def test_relative_read_with_the_event_cwd_at_a_home_is_denied(self):
        code, err = self.run_guard(self.read(".codex/auth.json", self.home))
        self.assertEqual(code, 2, err)
        self.assertIn("sign-in", err)

    def test_a_map_naming_a_root_cwd_does_not_hide_the_denial(self):
        self.write_map(self.root)
        code, err = self.run_guard(self.read(".codex/auth.json", self.home, session_key=KEY),
                                   "--session-map", self.map_path)
        self.assertEqual(code, 2, err)

    def test_shell_relative_read_with_the_event_cwd_at_a_home_is_denied(self):
        event = {"tool_name": "execute_bash", "tool_input": {"command": "cat .codex/auth.json"},
                 "cwd": self.home}
        self.assertEqual(self.run_guard(event)[0], 2)


class BrokenGitFileTest(Base):
    def broken(self, text="gitdir: /nonexistent/path\n"):
        folder = os.path.join(self.tmp, "broken")
        os.makedirs(folder)
        with open(os.path.join(folder, ".git"), "w") as fh:
            fh.write(text)
        return folder

    def test_a_broken_gitdir_file_grants_nothing(self):
        folder = self.broken()
        self.write_map(folder)
        for event in (
            {"tool_name": "execute_bash", "tool_input": {"command": "git push"}, "cwd": folder},
            {"tool_name": "execute_bash", "tool_input": {"command": "git commit -m x"}, "cwd": "/",
             "session_key": KEY},
            {"tool_name": "fs_write", "tool_input": {"path": os.path.join(folder, "a"), "content": "x"},
             "cwd": folder},
        ):
            with self.subTest(event=event["tool_input"]):
                for flags in ((), ("--only-in-roots", "--session-map", self.map_path)):
                    code, err = self.run_guard(event, *flags)
                    self.assertEqual(code, 2, err)

    def test_a_gitdir_pointing_at_nothing_inside_a_root_grants_nothing_either(self):
        folder = self.broken("gitdir: %s\n" % os.path.join(self.root, ".git", "worktrees", "gone"))
        event = {"tool_name": "execute_bash", "tool_input": {"command": "git push"}, "cwd": folder}
        self.assertEqual(self.run_guard(event)[0], 2)


if __name__ == "__main__":
    unittest.main()
