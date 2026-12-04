import json
import os
import re
import tempfile
import unittest

from crosscheck import ledger
from tests.test_cli import call, make_repo

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def event(**kw):
    ev = {"schema": 1, "kind": "step", "run_id": "r1", "task_id": "8", "step": "build", "round": 1,
          "harness": "kiro", "model": None, "status": "ok", "credits": None}
    ev.update(kw)
    return ev


class CliLedgerTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.repo = make_repo(os.path.join(tmp.name, "repo"))
        self.path = os.path.join(self.repo, ".crosscheck", "ledger.jsonl")

    def append(self, **kw):
        return call("ledger-append", dict(event(**kw), repo=self.repo))

    def rows(self):
        with open(self.path, "r", encoding="utf-8") as fh:
            return [json.loads(line) for line in fh.read().splitlines()]

    def test_append_returns_ok_and_writes_one_line_with_ts(self):
        code, out = self.append()
        self.assertEqual((code, out), (0, {"ok": True}))
        rows = self.rows()
        self.assertEqual(len(rows), 1)
        self.assertRegex(rows[0]["ts"], r"^\d{4}-\d\d-\d\dT\d\d:\d\d:\d\dZ$")

    def test_repo_key_is_not_stored(self):
        self.append()
        self.assertNotIn("repo", self.rows()[0])

    def test_repo_may_be_a_path_inside_the_repo(self):
        sub = os.path.join(self.repo, "a", "b")
        os.makedirs(sub)
        code, out = call("ledger-append", dict(event(), repo=sub))
        self.assertEqual(out, {"ok": True})
        self.assertTrue(os.path.exists(self.path))

    def test_repo_not_found(self):
        with tempfile.TemporaryDirectory() as empty:
            code, out = call("ledger-append", dict(event(), repo=empty))
        self.assertEqual(code, 0)
        self.assertEqual(out["error"], "repo_not_found")

    def test_bad_event_is_a_named_error_and_writes_nothing(self):
        code, out = self.append(kind="nonsense")
        self.assertEqual(code, 1)
        self.assertEqual(out["error"], "bad_input")
        self.assertFalse(os.path.exists(self.path))

    def test_secret_in_event_is_redacted(self):
        self.append(output_tail="token=hunter2hunter2")
        self.assertNotIn("hunter2hunter2", json.dumps(self.rows()))

    def test_credits_command_sets_credits_seen_by_fold(self):
        self.append()
        code, out = call("ledger-credits", {"repo": self.repo, "run_id": "r1", "task_id": "8",
                                            "step": "build", "round": 1, "credits": 3.5})
        self.assertEqual((code, out), (0, {"ok": True}))
        events, skipped = ledger.read_events(self.path)
        run = ledger.fold(events, skipped)["runs"][0]
        self.assertEqual(run["credits"], 3.5)
        self.assertEqual(skipped, 0)

    def test_credits_lines_have_ts(self):
        call("ledger-credits", {"repo": self.repo, "run_id": "r1", "task_id": "8", "step": "build",
                                "round": 1, "credits": 1})
        self.assertIn("ts", self.rows()[0])

    def test_credits_bad_input(self):
        base = {"repo": self.repo, "run_id": "r1", "task_id": "8", "step": "build", "round": 1,
                "credits": 1}
        for name in ("run_id", "task_id", "step", "round", "credits"):
            data = dict(base)
            del data[name]
            code, out = call("ledger-credits", data)
            self.assertEqual((code, out["error"], out["field"]), (1, "missing_field", name))
        for name, bad in (("credits", "x"), ("credits", True), ("credits", -1), ("round", "1"),
                          ("round", True), ("step", ""), ("run_id", 5)):
            code, out = call("ledger-credits", dict(base, **{name: bad}))
            self.assertEqual((code, out["error"]), (1, "bad_input"), (name, bad))
        self.assertFalse(os.path.exists(self.path))

    def test_credits_zero_is_allowed(self):
        code, out = call("ledger-credits", {"repo": self.repo, "run_id": "r1", "task_id": "8",
                                            "step": "build", "round": 1, "credits": 0})
        self.assertEqual(out, {"ok": True})

    def test_credits_repo_not_found(self):
        with tempfile.TemporaryDirectory() as empty:
            code, out = call("ledger-credits", {"repo": empty, "run_id": "r1", "task_id": "8",
                                                "step": "build", "round": 1, "credits": 1})
        self.assertEqual(out["error"], "repo_not_found")


class GitignoreTests(unittest.TestCase):
    def lines(self):
        with open(os.path.join(ROOT, ".gitignore"), "r", encoding="utf-8") as fh:
            return [ln.strip() for ln in fh.read().splitlines()]

    def test_runtime_ledger_and_local_settings_are_ignored(self):
        self.assertIn(".crosscheck/", self.lines())
        self.assertIn(".claude/settings.local.json", self.lines())

    def test_kiro_is_not_ignored(self):
        for ln in self.lines():
            self.assertFalse(re.match(r"^/?\.kiro(/|\*|$)", ln), ln)


if __name__ == "__main__":
    unittest.main()
