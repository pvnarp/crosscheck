"""IAC-720 review fix round 1: case-insensitive sign-in checks.

The --only-in-roots tests of round 1 judged the scope by the event cwd. The owner reversed that in round 2
(a stored Crew hook gets the gateway cwd), so they moved to tests/test_guard_session.py, which uses the
session map. Every test here uses a fake home and temp dirs. No test opens a real credential file.
"""
import os
import shutil
import tempfile
import unittest
from unittest import mock

from crosscheck import guard

SIGNIN_SPELLINGS = (".codex/auth.json", ".claude/.credentials.json", ".local/share/kiro-cli")


def upper(rel):
    return rel.upper()


def mixed(rel):
    return "/".join(part[:1].upper() + part[1:] for part in rel.split("/"))


class Base(unittest.TestCase):
    def setUp(self):
        self.tmp = os.path.realpath(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.tmp, True)
        self.root = os.path.join(self.tmp, "root")
        self.home = os.path.join(self.tmp, "home")
        os.makedirs(self.root)
        os.makedirs(self.home)

    def decide(self, event):
        return guard.decide(event, self.root, self.home, "main")


class CaseInsensitiveSigninTest(Base):
    def read(self, path):
        return {"tool_name": "fs_read", "tool_input": {"path": path}}

    def shell(self, cmd):
        return {"tool_name": "execute_bash", "tool_input": {"command": cmd}}

    def spellings(self, fold):
        for rel in SIGNIN_SPELLINGS:
            yield fold(rel)

    def test_case_variants_denied_on_a_case_insensitive_filesystem(self):
        with mock.patch.object(guard, "_case_insensitive_fs", return_value=True):
            for fold in (upper, mixed):
                for rel in self.spellings(fold):
                    path = os.path.join(self.home, rel)
                    with self.subTest(rel=rel, via="read"):
                        self.assertFalse(self.decide(self.read(path))[0])
                    with self.subTest(rel=rel, via="shell"):
                        self.assertFalse(self.decide(self.shell("cat " + path))[0])
                    with self.subTest(rel=rel, via="tilde"):
                        self.assertFalse(self.decide(self.shell("cat ~/" + rel))[0])
                    with self.subTest(rel=rel, via="relative"):
                        event = self.shell("cat " + rel)
                        event["cwd"] = self.home
                        self.assertFalse(self.decide(event)[0])
                    with self.subTest(rel=rel, via="unknown dir"):
                        event = self.shell("cd $UNKNOWN && cat " + rel)
                        self.assertFalse(self.decide(event)[0])

    def test_case_variants_allowed_as_unrelated_paths_when_case_sensitive(self):
        with mock.patch.object(guard, "_case_insensitive_fs", return_value=False):
            for rel in self.spellings(upper):
                path = os.path.join(self.home, rel)
                with self.subTest(rel=rel, via="read"):
                    self.assertTrue(self.decide(self.read(path))[0])
                with self.subTest(rel=rel, via="shell"):
                    self.assertTrue(self.decide(self.shell("cat " + path))[0])

    def test_original_spellings_denied_in_both_modes(self):
        for insensitive in (True, False):
            with mock.patch.object(guard, "_case_insensitive_fs", return_value=insensitive):
                for rel in SIGNIN_SPELLINGS:
                    path = os.path.join(self.home, rel)
                    with self.subTest(insensitive=insensitive, rel=rel):
                        self.assertFalse(self.decide(self.read(path))[0])
                        self.assertFalse(self.decide(self.shell("cat " + path))[0])
                        self.assertFalse(self.decide(self.shell("cat ~/" + rel))[0])

    def test_glob_spelling_with_other_case_denied_when_insensitive(self):
        with mock.patch.object(guard, "_case_insensitive_fs", return_value=True):
            event = self.shell("cat " + os.path.join(self.home, ".CODEX", "*"))
            self.assertFalse(self.decide(event)[0])

    def test_detector_matches_the_real_filesystem_of_a_temp_dir(self):
        probe = os.path.join(self.tmp, "Probe")
        with open(probe, "w") as fh:
            fh.write("x")
        expected = os.path.exists(os.path.join(self.tmp, "pROBE"))
        self.assertEqual(guard._case_insensitive_fs(self.home), expected)

    def test_detector_probes_the_nearest_existing_parent(self):
        missing = os.path.join(self.home, "no", "such", "dir")
        self.assertEqual(guard._case_insensitive_fs(missing), guard._case_insensitive_fs(self.home))


if __name__ == "__main__":
    unittest.main()
