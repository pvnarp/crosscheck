"""Tests for crosscheck/stop_hook.py, run as a subprocess like the guard tests.

The script reads one Stop event as JSON on stdin and takes `--root DIR` (IAC-720: the default is the repo the
script lives in, no longer the fixed /work/crosscheck).
It keeps a block count under <root>/.crosscheck/stop-count/, in a file named by the SHA-256 hex digest
of the session_key. Every test passes --root to a temp dir.
"""
import hashlib
import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest

HOOK_PY = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "crosscheck", "stop_hook.py")
BLOCK = {"decision": "block",
         "reason": "End your review with the line VERDICT: PASS or VERDICT: NEEDS_CHANGES."}
GOOD = "- a.py: fine\nVERDICT: PASS"
BAD = "I looked at it and it seems fine."


def digest(key):
    return hashlib.sha256(key.encode("utf-8")).hexdigest()


class Base(unittest.TestCase):
    def setUp(self):
        self.tmp = os.path.realpath(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.tmp, True)
        self.root = os.path.join(self.tmp, "root")
        os.makedirs(self.root)
        self.counts = os.path.join(self.root, ".crosscheck", "stop-count")

    def run_hook(self, stdin, root=None, extra=None):
        if not isinstance(stdin, (str, bytes)):
            stdin = json.dumps(stdin)
        if isinstance(stdin, str):
            stdin = stdin.encode("utf-8")
        args = [sys.executable, HOOK_PY, "--root", self.root if root is None else root] + (extra or [])
        return subprocess.run(args, input=stdin, capture_output=True, timeout=30)

    def event(self, text=GOOD, key="s1", field="assistant_text"):
        return {"hook_event_name": "Stop", "session_key": key, field: text}

    def assert_silent_exit0(self, proc):
        self.assertEqual(proc.returncode, 0, proc.stderr)
        self.assertEqual(proc.stdout, b"")

    def assert_blocks(self, proc):
        self.assertEqual(proc.returncode, 0, proc.stderr)
        self.assertEqual(json.loads(proc.stdout.decode("utf-8")), BLOCK)

    def all_files_under(self, top):
        out = []
        for d, _, names in os.walk(top):
            out.extend(os.path.join(d, n) for n in names)
        return out


class VerdictTest(Base):
    def test_pass_exits_0_with_no_output(self):
        self.assert_silent_exit0(self.run_hook(self.event(GOOD)))

    def test_needs_changes_exits_0_with_no_output(self):
        self.assert_silent_exit0(self.run_hook(self.event("x\nVERDICT: NEEDS_CHANGES\n\n")))

    def test_trailing_blank_lines_and_spaces_are_fine(self):
        self.assert_silent_exit0(self.run_hook(self.event("x\nVERDICT: PASS   \n\n  \n")))

    def test_missing_verdict_prints_the_block_json(self):
        self.assert_blocks(self.run_hook(self.event(BAD)))

    def test_block_output_is_one_json_object_on_stdout_and_stderr_is_empty(self):
        proc = self.run_hook(self.event(BAD))
        self.assertEqual(proc.stderr, b"")
        self.assertEqual(set(json.loads(proc.stdout)), {"decision", "reason"})

    def test_empty_text_is_blocked(self):
        self.assert_blocks(self.run_hook(self.event("")))

    def test_verdict_in_the_middle_is_blocked(self):
        self.assert_blocks(self.run_hook(self.event("VERDICT: PASS\nand then more")))

    def test_lowercase_and_extra_words_are_blocked(self):
        for text in ["verdict: pass", "VERDICT: PASS please", "VERDICT: FAIL"]:
            with self.subTest(text=text):
                self.assert_blocks(self.run_hook(self.event(text, key="k-" + text)))

    def test_a_pass_writes_no_count(self):
        self.run_hook(self.event(GOOD))
        self.assertEqual(self.all_files_under(self.root), [])


class FieldNameTest(Base):
    def test_reads_assistant_text(self):
        self.assert_silent_exit0(self.run_hook(self.event(GOOD, field="assistant_text")))
        self.assert_blocks(self.run_hook(self.event(BAD, key="s2", field="assistant_text")))

    def test_falls_back_to_assistant_response(self):
        self.assert_silent_exit0(self.run_hook(self.event(GOOD, field="assistant_response")))
        self.assert_blocks(self.run_hook(self.event(BAD, key="s2", field="assistant_response")))

    def test_assistant_text_wins_when_both_are_present(self):
        ev = self.event(GOOD)
        ev["assistant_response"] = BAD
        self.assert_silent_exit0(self.run_hook(ev))
        ev = self.event(BAD, key="s2")
        ev["assistant_response"] = GOOD
        self.assert_blocks(self.run_hook(ev))

    def test_extra_event_fields_are_ignored(self):
        ev = self.event(BAD)
        ev.update({"cwd": "/somewhere", "stop_hook_active": True, "hook_continuation_count": 5})
        self.assert_blocks(self.run_hook(ev))


class CountTest(Base):
    def test_third_attempt_in_one_session_prints_nothing(self):
        ev = self.event(BAD, key="same")
        self.assert_blocks(self.run_hook(ev))
        self.assert_blocks(self.run_hook(ev))
        self.assert_silent_exit0(self.run_hook(ev))
        self.assert_silent_exit0(self.run_hook(ev))

    def test_sessions_are_counted_separately(self):
        a, b = self.event(BAD, key="a"), self.event(BAD, key="b")
        self.assert_blocks(self.run_hook(a))
        self.assert_blocks(self.run_hook(a))
        self.assert_silent_exit0(self.run_hook(a))
        self.assert_blocks(self.run_hook(b))
        self.assert_blocks(self.run_hook(b))
        self.assert_silent_exit0(self.run_hook(b))

    def test_a_valid_verdict_between_blocks_does_not_reset_or_spend_the_count(self):
        bad = self.event(BAD, key="m")
        self.assert_blocks(self.run_hook(bad))
        self.assert_silent_exit0(self.run_hook(self.event(GOOD, key="m")))
        self.assert_blocks(self.run_hook(bad))
        self.assert_silent_exit0(self.run_hook(bad))

    def test_count_file_is_named_by_the_sha256_of_the_session_key(self):
        self.run_hook(self.event(BAD, key="abc"))
        self.assertEqual(os.listdir(self.counts), [digest("abc")])

    def test_count_state_lives_only_under_root_crosscheck_stop_count(self):
        self.run_hook(self.event(BAD, key="abc"))
        files = self.all_files_under(self.tmp)
        self.assertTrue(files)
        for f in files:
            self.assertTrue(f.startswith(self.counts + os.sep), f)

    def test_a_key_with_slashes_and_dot_dot_stays_inside_the_count_dir(self):
        key = "../../../escape/../x"
        ev = self.event(BAD, key=key)
        self.assert_blocks(self.run_hook(ev))
        self.assert_blocks(self.run_hook(ev))
        self.assert_silent_exit0(self.run_hook(ev))
        self.assertEqual(os.listdir(self.counts), [digest(key)])
        for f in self.all_files_under(self.tmp):
            self.assertTrue(f.startswith(self.counts + os.sep), f)
        self.assertEqual(os.listdir(self.tmp), ["root"])
        self.assertEqual(os.listdir(self.root), [".crosscheck"])

    def test_an_absolute_path_key_stays_inside_the_count_dir(self):
        outside = os.path.join(self.tmp, "outside-target")
        ev = self.event(BAD, key=outside)
        self.assert_blocks(self.run_hook(ev))
        self.assertFalse(os.path.exists(outside))
        self.assertEqual(os.listdir(self.counts), [digest(outside)])

    def test_keys_that_differ_only_by_a_slash_are_counted_apart(self):
        a, b = self.event(BAD, key="a/b"), self.event(BAD, key="a_b")
        self.assert_blocks(self.run_hook(a))
        self.assert_blocks(self.run_hook(a))
        self.assert_blocks(self.run_hook(b))
        self.assertEqual(len(os.listdir(self.counts)), 2)

    def test_unicode_session_key(self):
        ev = self.event(BAD, key="s\u00e9ssion-\u4f1a")
        self.assert_blocks(self.run_hook(ev))
        self.assertEqual(os.listdir(self.counts), [digest("s\u00e9ssion-\u4f1a")])

    def test_root_defaults_are_not_used_when_root_is_given(self):
        # Every run in this module passes --root; the default must not be touched. Nothing is written
        # outside the temp root.
        self.run_hook(self.event(BAD, key="d"))
        self.assertEqual(os.listdir(self.tmp), ["root"])


class FailOpenTest(Base):
    def test_not_json(self):
        for raw in [b"", b"not json", b"{", b"\xff\xfe\x00", b"   "]:
            with self.subTest(raw=raw):
                self.assert_silent_exit0(self.run_hook(raw))

    def test_json_but_not_an_object(self):
        for raw in ["[]", "null", "5", '"text"', "true", '["VERDICT: PASS"]']:
            with self.subTest(raw=raw):
                self.assert_silent_exit0(self.run_hook(raw))

    def test_no_session_key(self):
        self.assert_silent_exit0(self.run_hook({"assistant_text": BAD}))

    def test_session_key_not_a_non_empty_string(self):
        for key in [None, 5, ["a"], {"a": 1}, True, ""]:
            with self.subTest(key=key):
                self.assert_silent_exit0(self.run_hook({"session_key": key, "assistant_text": BAD}))

    def test_no_text_field(self):
        self.assert_silent_exit0(self.run_hook({"session_key": "s"}))

    def test_text_field_not_a_string(self):
        for val in [None, 5, ["VERDICT: PASS"], {"a": 1}, True]:
            with self.subTest(val=val):
                self.assert_silent_exit0(self.run_hook({"session_key": "s", "assistant_text": val}))
                self.assert_silent_exit0(self.run_hook({"session_key": "s", "assistant_response": val}))

    def test_bad_input_writes_nothing(self):
        for raw in ["not json", "[]", {"assistant_text": BAD}, {"session_key": "s"}]:
            self.run_hook(raw)
        self.assertEqual(self.all_files_under(self.root), [])

    def test_unwritable_count_dir_fails_open(self):
        # <root>/.crosscheck is a file, so the count dir cannot be made.
        with open(os.path.join(self.root, ".crosscheck"), "w") as fh:
            fh.write("in the way")
        self.assert_silent_exit0(self.run_hook(self.event(BAD)))

    def test_unreadable_count_file_fails_open(self):
        # The count file path is a directory, so it can be neither read nor written as a file.
        os.makedirs(os.path.join(self.counts, digest("s1")))
        self.assert_silent_exit0(self.run_hook(self.event(BAD, key="s1")))

    def test_garbage_in_the_count_file_fails_open(self):
        os.makedirs(self.counts)
        with open(os.path.join(self.counts, digest("s1")), "wb") as fh:
            fh.write(b"\xff\x00 not a number")
        self.assert_silent_exit0(self.run_hook(self.event(BAD, key="s1")))

    def test_a_negative_count_fails_open_and_is_left_alone(self):
        os.makedirs(self.counts)
        path = os.path.join(self.counts, digest("s1"))
        with open(path, "w") as fh:
            fh.write("-1")
        for _ in range(3):
            self.assert_silent_exit0(self.run_hook(self.event(BAD, key="s1")))
        with open(path) as fh:
            self.assertEqual(fh.read(), "-1")

    def test_a_count_above_the_limit_fails_open(self):
        os.makedirs(self.counts)
        with open(os.path.join(self.counts, digest("s1")), "w") as fh:
            fh.write("7")
        self.assert_silent_exit0(self.run_hook(self.event(BAD, key="s1")))

    def test_a_linked_count_file_is_not_followed(self):
        outside = os.path.join(self.tmp, "outside.txt")
        with open(outside, "w") as fh:
            fh.write("0")
        os.makedirs(self.counts)
        os.symlink(outside, os.path.join(self.counts, digest("s1")))
        self.assert_silent_exit0(self.run_hook(self.event(BAD, key="s1")))
        with open(outside) as fh:
            self.assertEqual(fh.read(), "0")

    def test_a_new_linked_count_file_is_not_created_through_the_link(self):
        outside = os.path.join(self.tmp, "elsewhere", "made.txt")
        os.makedirs(os.path.dirname(outside))
        os.makedirs(self.counts)
        os.symlink(outside, os.path.join(self.counts, digest("s1")))
        self.assert_silent_exit0(self.run_hook(self.event(BAD, key="s1")))
        self.assertFalse(os.path.exists(outside))

    def test_a_linked_count_dir_is_not_written_through(self):
        outside = os.path.join(self.tmp, "outside-dir")
        os.makedirs(outside)
        os.makedirs(os.path.join(self.root, ".crosscheck"))
        os.symlink(outside, self.counts)
        self.assert_silent_exit0(self.run_hook(self.event(BAD, key="s1")))
        self.assertEqual(os.listdir(outside), [])

    def test_a_linked_crosscheck_dir_is_not_written_through(self):
        outside = os.path.join(self.tmp, "outside-state")
        os.makedirs(outside)
        os.symlink(outside, os.path.join(self.root, ".crosscheck"))
        self.assert_silent_exit0(self.run_hook(self.event(BAD, key="s1")))
        self.assertEqual(self.all_files_under(outside), [])

    def test_a_pass_has_empty_stderr_too(self):
        proc = self.run_hook(self.event(GOOD))
        self.assertEqual((proc.returncode, proc.stdout, proc.stderr), (0, b"", b""))

    def test_the_count_is_written_under_the_given_root(self):
        self.assert_blocks(self.run_hook(self.event(BAD, key="s1")))
        with open(os.path.join(self.counts, digest("s1"))) as fh:
            self.assertEqual(fh.read(), "1")

    def test_missing_root_directory_still_exits_0(self):
        proc = self.run_hook(self.event(BAD), root=os.path.join(self.tmp, "does", "not", "exist"))
        self.assertEqual(proc.returncode, 0, proc.stderr)

    def test_unknown_arguments_still_exit_0_with_no_output(self):
        self.assert_silent_exit0(self.run_hook(self.event(GOOD), extra=["--nope"]))


if __name__ == "__main__":
    unittest.main()
