"""IAC-720 review fix round 2, item 1: --only-in-roots is scoped by the session cwd from Crew's session map.

A stored Crew hook gets the gateway's cwd in its event, not the session's. So the exemption needs the
session_key and a session map (`--session-map`, a JSON object keyed by session_key whose values hold the
session's absolute "cwd"). Every map here is a fake file in a temp dir. Fail closed on anything unusable.
"""
import io
import json
import os
import shutil
import tempfile
import unittest
from unittest import mock

from crosscheck import guard, install_guard

KEY = "dashboard:chat-1-1796264594"


class SessionBase(unittest.TestCase):
    def setUp(self):
        self.tmp = os.path.realpath(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.tmp, True)
        self.root = os.path.join(self.tmp, "root")
        self.extra = os.path.join(self.tmp, "extra")
        self.other = os.path.join(self.tmp, "other")
        self.home = os.path.join(self.tmp, "home")
        for d in (self.root, self.extra, self.other, self.home):
            os.makedirs(d)
        self.map_path = os.path.join(self.tmp, "session_map.json")

    def write_map(self, data):
        with open(self.map_path, "w") as fh:
            json.dump(data, fh)

    def map_with(self, cwd, key=KEY):
        self.write_map({key: {"sid": "s", "provider": "kas", "cwd": cwd}})

    def run_guard(self, event, *flags, session_map="default"):
        err = io.StringIO()
        argv = ["--root", self.root, "--also-root", self.extra, "--home", self.home] + list(flags)
        if session_map == "default":
            session_map = self.map_path
        if session_map is not None:
            argv += ["--session-map", session_map]
        code = guard.main(argv, stdin=io.StringIO(json.dumps(event)), stderr=err)
        return code, err.getvalue()

    def push(self, event_cwd="/", key=KEY):
        event = {"tool_name": "execute_bash", "tool_input": {"command": "git push"}}
        if event_cwd is not None:
            event["cwd"] = event_cwd
        if key is not None:
            event["session_key"] = key
        return event

    def write(self, path, event_cwd="/", key=KEY):
        event = {"tool_name": "fs_write", "tool_input": {"path": path, "content": "x"}}
        if event_cwd is not None:
            event["cwd"] = event_cwd
        if key is not None:
            event["session_key"] = key
        return event

    def make_worktree(self, common_root, name="wt"):
        """A worktree placed in self.tmp whose .git file points into common_root/.git, like git worktree add."""
        gitdir = os.path.join(common_root, ".git", "worktrees", name)
        os.makedirs(gitdir, exist_ok=True)
        with open(os.path.join(gitdir, "commondir"), "w") as fh:
            fh.write("../..\n")
        wt = os.path.join(self.tmp, "elsewhere-" + name)
        os.makedirs(wt)
        with open(os.path.join(wt, ".git"), "w") as fh:
            fh.write("gitdir: %s\n" % gitdir)
        return wt


class ExemptionTest(SessionBase):
    def test_flag_absent_changes_nothing(self):
        self.map_with(self.other)
        self.assertEqual(self.run_guard(self.push(self.other))[0], 2)
        self.assertEqual(self.run_guard(self.push(self.other), session_map=None)[0], 2)
        self.assertEqual(self.run_guard(self.write(os.path.join(self.other, "a"), self.other))[0], 2)
        self.assertEqual(self.run_guard(self.write(os.path.join(self.root, "a"), self.other))[0], 0)

    def test_key_in_map_with_cwd_outside_roots_is_exempt(self):
        self.map_with(self.other)
        self.assertEqual(self.run_guard(self.push(), "--only-in-roots")[0], 0)
        self.assertEqual(self.run_guard(self.write(os.path.join(self.other, "a")), "--only-in-roots")[0], 0)

    def test_session_cwd_inside_a_root_stays_guarded(self):
        for cwd in (self.root, self.extra, os.path.join(self.root, "sub")):
            os.makedirs(cwd, exist_ok=True)
            self.map_with(cwd)
            with self.subTest(cwd=cwd):
                self.assertEqual(self.run_guard(self.push(), "--only-in-roots")[0], 2)
                outside = self.write(os.path.join(self.other, "a"))
                self.assertEqual(self.run_guard(outside, "--only-in-roots")[0], 2)
                inside = self.write(os.path.join(self.extra, "a"))
                self.assertEqual(self.run_guard(inside, "--only-in-roots")[0], 0)

    def test_the_event_cwd_never_exempts(self):
        # The gateway cwd of a stored hook is not the session cwd, so an event cwd outside the roots
        # grants nothing, with or without a session key.
        self.map_with(self.root)
        self.assertEqual(self.run_guard(self.push(self.other), "--only-in-roots")[0], 2)
        self.assertEqual(self.run_guard(self.push("/", key=None), "--only-in-roots")[0], 2)
        self.assertEqual(self.run_guard(self.push(self.other, key=None), "--only-in-roots")[0], 2)
        self.assertEqual(self.run_guard(self.push(None, key=None), "--only-in-roots")[0], 2)

    def test_without_a_session_map_the_flag_never_exempts(self):
        self.map_with(self.other)
        self.assertEqual(self.run_guard(self.push(self.other), "--only-in-roots", session_map=None)[0], 2)
        self.assertEqual(self.run_guard(self.push("/"), "--only-in-roots", session_map=None)[0], 2)

    def test_worktree_elsewhere_pointing_into_a_root_stays_guarded(self):
        for common in (self.root, self.extra):
            wt = self.make_worktree(common, name=os.path.basename(common))
            self.map_with(wt)
            with self.subTest(common=common):
                code, err = self.run_guard(self.push(), "--only-in-roots")
                self.assertEqual(code, 2)
                self.assertIn("git", err)

    def test_worktree_without_a_commondir_file_inside_a_root_stays_guarded(self):
        gitdir = os.path.join(self.root, ".git", "worktrees", "w2")
        os.makedirs(gitdir)
        wt = os.path.join(self.tmp, "wt2")
        os.makedirs(wt)
        with open(os.path.join(wt, ".git"), "w") as fh:
            fh.write("gitdir: %s\n" % gitdir)
        self.map_with(wt)
        self.assertEqual(self.run_guard(self.push(), "--only-in-roots")[0], 2)

    def test_relative_gitdir_in_the_git_file_is_followed(self):
        self.make_worktree(self.root, name="rel")
        wt = os.path.join(self.tmp, "elsewhere-rel")
        with open(os.path.join(wt, ".git"), "w") as fh:
            fh.write("gitdir: %s\n" % os.path.relpath(os.path.join(self.root, ".git", "worktrees", "rel"), wt))
        self.map_with(wt)
        self.assertEqual(self.run_guard(self.push(), "--only-in-roots")[0], 2)

    def test_worktree_of_an_unrelated_repo_is_exempt(self):
        unrelated = os.path.join(self.tmp, "unrelated")
        wt = self.make_worktree(unrelated)
        self.map_with(wt)
        self.assertEqual(self.run_guard(self.push(), "--only-in-roots")[0], 0)

    def test_separate_checkout_outside_the_roots_is_exempt(self):
        os.makedirs(os.path.join(self.other, ".git"))
        self.map_with(self.other)
        self.assertEqual(self.run_guard(self.push(), "--only-in-roots")[0], 0)

    def test_checkout_nested_below_a_git_folder_in_a_root_stays_guarded(self):
        nested = os.path.join(self.root, "deep", "dir")
        os.makedirs(nested)
        self.map_with(nested)
        self.assertEqual(self.run_guard(self.push(), "--only-in-roots")[0], 2)

    def test_unreadable_git_file_stays_guarded(self):
        wt = os.path.join(self.tmp, "broken")
        os.makedirs(wt)
        with open(os.path.join(wt, ".git"), "w") as fh:
            fh.write("not a gitdir line\n")
        self.map_with(wt)
        self.assertEqual(self.run_guard(self.push(), "--only-in-roots")[0], 2)

    def test_symlink_session_cwd_into_a_root_counts_as_inside(self):
        link = os.path.join(self.other, "link")
        os.symlink(self.root, link)
        self.map_with(link)
        self.assertEqual(self.run_guard(self.push(), "--only-in-roots")[0], 2)

    def test_prefix_collision_counts_as_outside(self):
        lookalike = self.root + "c"
        os.makedirs(lookalike)
        self.map_with(lookalike)
        self.assertEqual(self.run_guard(self.push(), "--only-in-roots")[0], 0)

    def test_case_and_unicode_spelling_of_a_root_counts_as_inside_when_case_insensitive(self):
        alias = os.path.join(self.tmp, "ROOT")
        os.makedirs(alias)
        self.map_with(alias)
        with mock.patch.object(guard, "_case_insensitive_fs", return_value=True):
            self.assertEqual(self.run_guard(self.push(), "--only-in-roots")[0], 2)
        with mock.patch.object(guard, "_case_insensitive_fs", return_value=False):
            self.assertEqual(self.run_guard(self.push(), "--only-in-roots")[0], 0)

    def test_long_s_spelling_of_a_root_counts_as_inside_when_case_insensitive(self):
        root = os.path.join(self.tmp, "assets")
        os.makedirs(root)
        lookalike = os.path.join(self.tmp, "a\u017f\u017fets")
        os.makedirs(lookalike)
        self.map_with(lookalike)
        argv = ["--root", root, "--home", self.home, "--only-in-roots", "--session-map", self.map_path]
        with mock.patch.object(guard, "_case_insensitive_fs", return_value=True):
            err = io.StringIO()
            code = guard.main(argv, stdin=io.StringIO(json.dumps(self.push())), stderr=err)
        self.assertEqual(code, 2)
        with mock.patch.object(guard, "_case_insensitive_fs", return_value=False):
            code = guard.main(argv, stdin=io.StringIO(json.dumps(self.push())), stderr=io.StringIO())
        self.assertEqual(code, 0)


class FailClosedTest(SessionBase):
    def guarded(self, event=None, session_map="default"):
        event = event or self.push()
        self.assertEqual(self.run_guard(event, "--only-in-roots", session_map=session_map)[0], 2)

    def test_missing_session_key(self):
        self.map_with(self.other)
        self.guarded(self.push(key=None))

    def test_key_not_a_string(self):
        self.map_with(self.other)
        for key in (7, None, ["a"], {"a": 1}, ""):
            with self.subTest(key=key):
                event = self.push(key=None)
                event["session_key"] = key
                self.guarded(event)

    def test_unknown_key(self):
        self.map_with(self.other, key="dashboard:other-1")
        self.guarded()

    def test_missing_map_file(self):
        self.guarded(session_map=os.path.join(self.tmp, "no-such.json"))

    def test_malformed_map(self):
        for text in ("", "not json", "[]", "null", '{"%s": "x"}' % KEY, '{"%s": null}' % KEY,
                     '{"%s": []}' % KEY, '{"%s": {"sid": "s"}}' % KEY, '{"%s": NaN}' % KEY):
            with open(self.map_path, "w") as fh:
                fh.write(text)
            with self.subTest(text=text):
                self.guarded()

    def test_map_is_a_directory(self):
        os.makedirs(os.path.join(self.tmp, "mapdir"))
        self.guarded(session_map=os.path.join(self.tmp, "mapdir"))

    def test_relative_session_map_option(self):
        self.map_with(self.other)
        self.guarded(session_map="session_map.json")

    def test_option_without_a_value(self):
        err = io.StringIO()
        argv = ["--root", self.root, "--only-in-roots", "--session-map"]
        self.assertEqual(guard.main(argv, stdin=io.StringIO(json.dumps(self.push())), stderr=err), 2)

    def test_relative_map_cwd(self):
        for cwd in (".", "crosscheck", "..", "other", ""):
            self.map_with(cwd)
            with self.subTest(cwd=cwd):
                self.guarded()

    def test_nonabsolute_map_cwd_that_exists_relative_to_the_hook_process(self):
        # Even a relative name that happens to exist from the hook's own cwd never exempts.
        old = os.getcwd()
        os.chdir(self.tmp)
        self.addCleanup(os.chdir, old)
        self.map_with("other")
        self.guarded()

    def test_nonexistent_map_cwd(self):
        self.map_with(os.path.join(self.tmp, "does-not-exist"))
        self.guarded()

    def test_map_cwd_is_a_file(self):
        path = os.path.join(self.tmp, "afile")
        with open(path, "w") as fh:
            fh.write("x")
        self.map_with(path)
        self.guarded()

    def test_map_cwd_not_a_string_or_with_nul(self):
        for cwd in (7, None, ["/x"], {"a": 1}, self.other + "\0x"):
            self.map_with(cwd)
            with self.subTest(cwd=cwd):
                self.guarded()

    def test_map_cwd_mode_000(self):
        locked = os.path.join(self.tmp, "locked")
        os.makedirs(locked)
        os.chmod(locked, 0)
        self.addCleanup(os.chmod, locked, 0o700)
        self.map_with(locked)
        # Root bypasses mode bits, so the traversal check is also forced to say no.
        with mock.patch.object(guard.os, "access", return_value=False):
            self.guarded()
        if os.geteuid() != 0:
            self.guarded()

    def test_a_good_entry_still_exempts_after_the_bad_ones(self):
        self.map_with(self.other)
        self.assertEqual(self.run_guard(self.push(), "--only-in-roots")[0], 0)


class SessionCwdBaseTest(SessionBase):
    def test_relative_tool_path_resolves_against_the_map_cwd(self):
        self.map_with(self.root)
        inside = self.write("sub/a.txt", event_cwd="/")
        self.assertEqual(self.run_guard(inside, "--only-in-roots")[0], 0)
        escaping = self.write("../escaped.txt", event_cwd="/")
        self.assertEqual(self.run_guard(escaping, "--only-in-roots")[0], 2)
        # The same call with no map resolves against the event cwd and is denied.
        self.assertEqual(self.run_guard(inside, "--only-in-roots", session_map=None)[0], 2)

    def test_map_cwd_replaces_the_event_cwd_even_without_the_scope_flag(self):
        self.map_with(self.root)
        inside = self.write("a.txt", event_cwd=self.other)
        self.assertEqual(self.run_guard(inside)[0], 0)

    def test_relative_sign_in_path_resolves_against_the_map_cwd(self):
        os.makedirs(os.path.join(self.home, ".codex"))
        self.map_with(self.home)
        event = {"tool_name": "fs_read", "tool_input": {"path": ".codex/auth.json"}, "cwd": "/",
                 "session_key": KEY}
        self.assertEqual(self.run_guard(event)[0], 2)

    def test_exempt_session_is_not_checked_even_for_a_relative_path(self):
        self.map_with(self.other)
        self.assertEqual(self.run_guard(self.write("a.txt"), "--only-in-roots")[0], 0)


class InstallGuardTest(SessionBase):
    def test_only_in_roots_adds_the_default_session_map(self):
        with mock.patch.dict(os.environ, {"HOME": self.home}):
            command = install_guard.entry([self.extra], only_in_roots=True)["command"]
        expected = os.path.join(self.home, ".kiro", "crew", "session_map.json")
        self.assertTrue(command.endswith(" --also-root %s --only-in-roots --session-map %s"
                                         % (self.extra, expected)), command)

    def test_explicit_session_map_is_used(self):
        command = install_guard.entry([self.extra], True, self.map_path)["command"]
        self.assertTrue(command.endswith(" --only-in-roots --session-map %s" % self.map_path), command)

    def test_relative_session_map_is_refused(self):
        with self.assertRaises(ValueError):
            install_guard.entry([], True, "session_map.json")

    def test_plain_entry_has_neither_flag(self):
        command = install_guard.entry([self.extra])["command"]
        self.assertNotIn("--only-in-roots", command)
        self.assertNotIn("--session-map", command)

    def test_cli_flags(self):
        hooks = os.path.join(self.tmp, "hooks.json")
        code = install_guard.main(["--hooks-file", hooks, "--also-root", self.extra, "--only-in-roots",
                                   "--session-map", self.map_path])
        self.assertEqual(code, 0)
        with open(hooks) as fh:
            command = json.load(fh)["hooks"][0]["command"]
        self.assertTrue(command.startswith("python3 "), command)
        self.assertTrue(command.endswith("--only-in-roots --session-map %s" % self.map_path), command)

    def test_cli_default_session_map(self):
        hooks = os.path.join(self.tmp, "hooks.json")
        with mock.patch.dict(os.environ, {"HOME": self.home}):
            code = install_guard.main(["--hooks-file", hooks, "--also-root", self.extra, "--only-in-roots"])
        self.assertEqual(code, 0)
        with open(hooks) as fh:
            command = json.load(fh)["hooks"][0]["command"]
        self.assertTrue(command.endswith("--session-map %s"
                                         % os.path.join(self.home, ".kiro", "crew", "session_map.json")), command)


if __name__ == "__main__":
    unittest.main()
