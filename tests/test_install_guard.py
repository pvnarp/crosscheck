import contextlib
import io
import json
import os
import shlex
import shutil
import tempfile
import unittest

from crosscheck import install_guard

# IAC-720: the owner made the root configurable. The installed command now holds the absolute path of the
# guard.py this checkout ships with, not the fixed /work/crosscheck path. Only the expectation changed.
COMMAND = "python3 " + shlex.quote(os.path.join(
    os.path.realpath(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))), "crosscheck", "guard.py"))


class InstallGuardTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.tmp, True)
        self.path = os.path.join(self.tmp, "sub", "hooks.json")

    def run_main(self, argv):
        with contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()):
            return install_guard.main(argv)

    def write(self, text):
        os.makedirs(os.path.dirname(self.path), exist_ok=True)
        with open(self.path, "w") as fh:
            fh.write(text)

    def load(self):
        with open(self.path) as fh:
            return json.load(fh)

    def guard_entries(self, data):
        return [h for h in data["hooks"] if h.get("name") == "crosscheck-guard"]

    def test_missing_file_is_created(self):
        self.assertEqual(self.run_main(["--hooks-file", self.path]), 0)
        entries = self.guard_entries(self.load())
        self.assertEqual(len(entries), 1)
        e = entries[0]
        self.assertEqual(e["event"], "PreToolUse")
        self.assertEqual(e["matcher"], "*")
        self.assertEqual(e["timeout"], 10)
        self.assertEqual(e["command"], COMMAND)

    def test_existing_entries_kept(self):
        other = {"name": "other", "event": "Stop", "command": "true"}
        self.write(json.dumps({"hooks": [other], "extra": 1}))
        self.run_main(["--hooks-file", self.path])
        data = self.load()
        self.assertIn(other, data["hooks"])
        self.assertEqual(data["extra"], 1)
        self.assertEqual(len(self.guard_entries(data)), 1)

    def test_same_name_entry_replaced(self):
        self.write(json.dumps({"hooks": [{"name": "crosscheck-guard", "event": "Old", "command": "x"}]}))
        self.run_main(["--hooks-file", self.path])
        entries = self.guard_entries(self.load())
        self.assertEqual(len(entries), 1)
        self.assertEqual(entries[0]["command"], COMMAND)
        self.assertEqual(entries[0]["event"], "PreToolUse")

    def test_invalid_json_refused_and_untouched(self):
        self.write("{not json")
        self.assertNotEqual(self.run_main(["--hooks-file", self.path]), 0)
        with open(self.path) as fh:
            self.assertEqual(fh.read(), "{not json")

    def test_wrong_shape_refused_and_untouched(self):
        self.write('{"hooks": "nope"}')
        self.assertNotEqual(self.run_main(["--hooks-file", self.path]), 0)
        with open(self.path) as fh:
            self.assertEqual(fh.read(), '{"hooks": "nope"}')

    def test_non_standard_json_constants_refused_and_untouched(self):
        for text in ['{"hooks": [], "timeout": NaN}', '{"hooks": [], "x": Infinity}', '{"hooks": [], "x": -Infinity}']:
            with self.subTest(text=text):
                self.write(text)
                self.assertNotEqual(self.run_main(["--hooks-file", self.path]), 0)
                with open(self.path) as fh:
                    self.assertEqual(fh.read(), text)

    def test_run_twice_gives_one_entry(self):
        self.run_main(["--hooks-file", self.path])
        self.run_main(["--hooks-file", self.path])
        self.assertEqual(len(self.guard_entries(self.load())), 1)


if __name__ == "__main__":
    unittest.main()
