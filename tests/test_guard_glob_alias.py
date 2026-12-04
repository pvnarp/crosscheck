"""IAC-720 review fix round 3, item 3: a glob under an alias of a sign-in folder is denied.

A fake home holds the sign-in folder, and an in-root symlink `cache` points at it. `cat cache/fake.json` was
denied but `cat cache/*` was not, because the same-file check skipped any path holding a glob character.
The literal ancestors of a globbed path (every component before the first glob character) are now checked.
Limit: only those ancestors are checked. A glob in the first component, or a glob that expands into a sign-in
folder from a plain parent (`ca*`), is judged by the older fnmatch rule, not by the filesystem.
No test opens a real credential file.
"""
import os
import shutil
import tempfile
import unittest
from unittest import mock

from crosscheck import guard


class GlobAliasTest(unittest.TestCase):
    def setUp(self):
        self.tmp = os.path.realpath(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.tmp, True)
        self.root = os.path.join(self.tmp, "root")
        self.home = os.path.join(self.tmp, "home")
        self.signin = os.path.join(self.home, ".local", "share", "kiro-cli")
        os.makedirs(self.root)
        os.makedirs(self.signin)
        with open(os.path.join(self.signin, "fake.json"), "w") as fh:
            fh.write("fake")
        os.symlink(self.signin, os.path.join(self.root, "cache"))
        os.makedirs(os.path.join(self.root, "plain"))
        with open(os.path.join(self.root, "plain", "fake.json"), "w") as fh:
            fh.write("ok")

    def shell(self, cmd, cwd=None):
        event = {"tool_name": "execute_bash", "tool_input": {"command": cmd}}
        if cwd:
            event["cwd"] = cwd
        return guard.decide(event, self.root, self.home, "main")

    def test_literal_path_through_the_alias_is_denied(self):
        self.assertFalse(self.shell("cat cache/fake.json", self.root)[0])

    def test_globs_under_the_alias_are_denied(self):
        for tail in ("*", "?ake.json", "[f]ake.json", "fake.*", "f*e.json"):
            for prefix in ("cache/", "./cache/", os.path.join(self.root, "cache") + "/"):
                with self.subTest(glob=prefix + tail):
                    self.assertFalse(self.shell("cat " + prefix + tail, self.root)[0])

    def test_globs_under_the_alias_are_denied_for_a_read_tool(self):
        for tail in ("*", "?ake.json", "[f]ake.json"):
            event = {"tool_name": "fs_read", "tool_input": {"path": os.path.join(self.root, "cache", tail)}}
            with self.subTest(glob=tail):
                self.assertFalse(guard.decide(event, self.root, self.home, "main")[0])

    def test_globs_under_the_alias_are_denied_when_case_insensitive(self):
        with mock.patch.object(guard, "_case_insensitive_fs", return_value=True):
            for tail in ("*", "?ake.json", "[f]ake.json"):
                with self.subTest(glob=tail):
                    self.assertFalse(self.shell("cat cache/" + tail, self.root)[0])

    def test_a_plain_glob_elsewhere_is_still_allowed(self):
        for cmd in ("cat plain/*", "cat plain/?ake.json", "cat plain/[f]ake.json", "ls *.txt", "cat p*/fake.json"):
            with self.subTest(cmd=cmd):
                self.assertTrue(self.shell(cmd, self.root)[0])

    def test_a_glob_in_the_first_component_is_allowed_when_it_reaches_no_sign_in_folder(self):
        self.assertTrue(self.shell("cat */fake.json", os.path.join(self.root, "plain"))[0])

    def test_ancestor_helper(self):
        ctx = guard._Ctx(self.root, self.home, "main", self.root)
        self.assertTrue(guard._same_file_as_signin(os.path.join(self.root, "cache", "*"), ctx))
        self.assertTrue(guard._same_file_as_signin(os.path.join(self.root, "cache", "a*", "b"), ctx))
        self.assertFalse(guard._same_file_as_signin(os.path.join(self.root, "plain", "*"), ctx))
        self.assertFalse(guard._same_file_as_signin(os.path.join(self.root, "*"), ctx))


if __name__ == "__main__":
    unittest.main()
