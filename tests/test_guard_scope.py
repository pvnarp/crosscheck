"""IAC-720 review fix round 1: case-insensitive sign-in checks and the --only-in-roots flag.

Every test uses a fake home and temp dirs. No test opens a real credential file.
"""
import io
import json
import os
import shutil
import tempfile
import unittest
from unittest import mock

from crosscheck import guard, install_guard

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


class OnlyInRootsTest(Base):
    def setUp(self):
        super().setUp()
        self.extra = os.path.join(self.tmp, "extra")
        self.other = os.path.join(self.tmp, "other")
        os.makedirs(self.extra)
        os.makedirs(self.other)

    def run_guard(self, event, *flags):
        err = io.StringIO()
        argv = ["--root", self.root, "--also-root", self.extra, "--home", self.home] + list(flags)
        code = guard.main(argv, stdin=io.StringIO(json.dumps(event)), stderr=err)
        return code, err.getvalue()

    def push(self, cwd):
        event = {"tool_name": "execute_bash", "tool_input": {"command": "git push"}}
        if cwd is not None:
            event["cwd"] = cwd
        return event

    def write(self, path, cwd):
        event = {"tool_name": "fs_write", "tool_input": {"path": path, "content": "x"}}
        if cwd is not None:
            event["cwd"] = cwd
        return event

    def test_flag_absent_changes_nothing(self):
        self.assertEqual(self.run_guard(self.push(self.other))[0], 2)
        self.assertEqual(self.run_guard(self.write(os.path.join(self.other, "a"), self.other))[0], 2)
        self.assertEqual(self.run_guard(self.write(os.path.join(self.root, "a"), self.other))[0], 0)

    def test_cwd_outside_all_roots_is_allowed_with_the_flag(self):
        # This documents the cost: a session outside the roots is not guarded, even into a root.
        self.assertEqual(self.run_guard(self.push(self.other), "--only-in-roots")[0], 0)
        self.assertEqual(self.run_guard(self.write(os.path.join(self.root, "a"), self.other),
                                        "--only-in-roots")[0], 0)
        self.assertEqual(self.run_guard(self.write(os.path.join(self.other, "a"), self.other),
                                        "--only-in-roots")[0], 0)

    def test_cwd_inside_a_root_is_guarded_with_the_flag(self):
        for cwd in (self.root, self.extra, os.path.join(self.root, "sub")):
            os.makedirs(cwd, exist_ok=True)
            with self.subTest(cwd=cwd):
                self.assertEqual(self.run_guard(self.push(cwd), "--only-in-roots")[0], 2)
                outside = self.write(os.path.join(self.other, "a"), cwd)
                self.assertEqual(self.run_guard(outside, "--only-in-roots")[0], 2)
                inside = self.write(os.path.join(self.extra, "a"), cwd)
                self.assertEqual(self.run_guard(inside, "--only-in-roots")[0], 0)

    def test_missing_cwd_is_still_guarded(self):
        self.assertEqual(self.run_guard(self.push(None), "--only-in-roots")[0], 2)
        self.assertEqual(self.run_guard(self.write(os.path.join(self.other, "a"), None),
                                        "--only-in-roots")[0], 2)

    def test_unusable_cwd_is_still_guarded(self):
        for cwd in ("", "   ", 7, os.path.join(self.tmp, "does-not-exist")):
            with self.subTest(cwd=cwd):
                self.assertEqual(self.run_guard(self.push(cwd), "--only-in-roots")[0], 2)

    def test_symlink_cwd_into_a_root_counts_as_inside(self):
        link = os.path.join(self.other, "link")
        os.symlink(self.root, link)
        self.assertEqual(self.run_guard(self.push(link), "--only-in-roots")[0], 2)

    def test_prefix_collision_counts_as_outside(self):
        lookalike = self.root + "c"
        os.makedirs(lookalike)
        self.assertEqual(self.run_guard(self.push(lookalike), "--only-in-roots")[0], 0)

    def test_dotdot_cwd_that_leaves_the_root_counts_as_outside(self):
        escaped = os.path.join(self.root, "..", "other")
        self.assertEqual(self.run_guard(self.push(escaped), "--only-in-roots")[0], 0)

    def test_bad_also_root_still_fails_closed_with_the_flag(self):
        err = io.StringIO()
        argv = ["--root", self.root, "--also-root", "relative", "--only-in-roots"]
        event = self.push(self.other)
        self.assertEqual(guard.main(argv, stdin=io.StringIO(json.dumps(event)), stderr=err), 2)

    def test_malformed_input_is_still_denied_with_the_flag(self):
        err = io.StringIO()
        argv = ["--root", self.root, "--only-in-roots"]
        self.assertEqual(guard.main(argv, stdin=io.StringIO("not json"), stderr=err), 2)

    def test_install_guard_adds_the_flag_after_the_also_roots(self):
        command = install_guard.entry([self.extra], only_in_roots=True)["command"]
        self.assertTrue(command.endswith(" --also-root %s --only-in-roots" % self.extra), command)
        plain = install_guard.entry([self.extra])["command"]
        self.assertNotIn("--only-in-roots", plain)

    def test_install_guard_cli_flag(self):
        hooks = os.path.join(self.tmp, "hooks.json")
        code = install_guard.main(["--hooks-file", hooks, "--also-root", self.extra, "--only-in-roots"])
        self.assertEqual(code, 0)
        with open(hooks) as fh:
            command = json.load(fh)["hooks"][0]["command"]
        self.assertTrue(command.endswith("--only-in-roots"), command)
        self.assertTrue(command.startswith("python3 "), command)


if __name__ == "__main__":
    unittest.main()
