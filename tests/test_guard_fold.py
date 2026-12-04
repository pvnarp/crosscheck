"""IAC-720 review fix round 2, item 2: Unicode aliases of sign-in paths on a case-insensitive filesystem.

A fake home holds every path. No test opens a real credential file. The case-insensitive probe is
patched, so the tests behave the same on a Linux container and on a Mac.
"""
import os
import shutil
import tempfile
import unicodedata
import unittest
from unittest import mock

from crosscheck import guard

ALIASES = (
    ".codex/auth.j\u017fon",
    ".claude/.credential\u017f.json",
    ".local/\u017fhare/kiro-cli",
    ".local/share/\u212airo-cli",
    ".CODEX/AUTH.JSON",
)


class FoldBase(unittest.TestCase):
    def setUp(self):
        self.tmp = os.path.realpath(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.tmp, True)
        self.root = os.path.join(self.tmp, "root")
        self.home = os.path.join(self.tmp, "home")
        os.makedirs(self.root)
        os.makedirs(self.home)

    def decide(self, event, home=None):
        return guard.decide(event, self.root, home or self.home, "main")

    def read(self, path):
        return {"tool_name": "fs_read", "tool_input": {"path": path}}

    def shell(self, cmd):
        return {"tool_name": "execute_bash", "tool_input": {"command": cmd}}


class UnicodeFoldTest(FoldBase):
    def test_aliases_denied_when_case_insensitive(self):
        with mock.patch.object(guard, "_case_insensitive_fs", return_value=True):
            for rel in ALIASES:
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

    def test_aliases_stay_distinct_when_case_sensitive(self):
        with mock.patch.object(guard, "_case_insensitive_fs", return_value=False):
            for rel in ALIASES:
                path = os.path.join(self.home, rel)
                with self.subTest(rel=rel):
                    self.assertTrue(self.decide(self.read(path))[0])
                    self.assertTrue(self.decide(self.shell("cat " + path))[0])

    def test_nfc_and_nfd_spellings_of_the_home_match(self):
        name = "h\u00f6me"
        nfc_home = os.path.join(self.tmp, unicodedata.normalize("NFC", name))
        nfd_home = os.path.join(self.tmp, unicodedata.normalize("NFD", name))
        os.makedirs(nfc_home)
        with mock.patch.object(guard, "_case_insensitive_fs", return_value=True):
            for ctx_home, cand_home in ((nfc_home, nfd_home), (nfd_home, nfc_home)):
                path = os.path.join(cand_home, ".codex", "auth.json")
                with self.subTest(home=ctx_home == nfc_home):
                    self.assertFalse(self.decide(self.read(path), home=ctx_home)[0])
                    self.assertFalse(self.decide(self.shell("cat " + path), home=ctx_home)[0])

    def test_nfc_and_nfd_spellings_are_distinct_when_case_sensitive(self):
        name = "h\u00f6me"
        nfc_home = os.path.join(self.tmp, unicodedata.normalize("NFC", name))
        nfd_home = os.path.join(self.tmp, unicodedata.normalize("NFD", name))
        os.makedirs(nfc_home)
        with mock.patch.object(guard, "_case_insensitive_fs", return_value=False):
            path = os.path.join(nfd_home, ".codex", "auth.json")
            self.assertTrue(self.decide(self.read(path), home=nfc_home)[0])


class SameFileTest(FoldBase):
    def make_fake_signin(self):
        path = os.path.join(self.home, ".codex", "auth.json")
        os.makedirs(os.path.dirname(path))
        with open(path, "w") as fh:
            fh.write("fake")
        return path

    def test_hard_link_alias_is_denied(self):
        target = self.make_fake_signin()
        alias = os.path.join(self.tmp, "elsewhere.txt")
        os.link(target, alias)
        for insensitive in (False, True):
            with mock.patch.object(guard, "_case_insensitive_fs", return_value=insensitive):
                with self.subTest(insensitive=insensitive):
                    self.assertFalse(self.decide(self.read(alias))[0])
                    self.assertFalse(self.decide(self.shell("cat " + alias))[0])

    def test_symlink_alias_is_denied(self):
        target = self.make_fake_signin()
        alias = os.path.join(self.tmp, "link.txt")
        os.symlink(target, alias)
        self.assertFalse(self.decide(self.read(alias))[0])
        self.assertFalse(self.decide(self.shell("cat " + alias))[0])

    def test_an_unrelated_file_is_still_allowed(self):
        self.make_fake_signin()
        other = os.path.join(self.tmp, "plain.txt")
        with open(other, "w") as fh:
            fh.write("x")
        self.assertTrue(self.decide(self.read(other))[0])
        self.assertTrue(self.decide(self.shell("cat " + other))[0])

    def test_a_directory_alias_of_the_kiro_folder_is_denied(self):
        folder = os.path.join(self.home, ".local", "share", "kiro-cli")
        os.makedirs(folder)
        alias = os.path.join(self.tmp, "kd")
        os.symlink(folder, alias)
        self.assertFalse(self.decide(self.read(os.path.join(alias, "x")))[0])


if __name__ == "__main__":
    unittest.main()
