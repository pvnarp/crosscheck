"""Review-fix tests for the ledger (PR 14). Fake credentials are built from pieces."""
import json
import os
import tempfile
import unittest

from crosscheck import ledger
from tests import test_ledger as tl
from tests.test_cli import call, make_repo

NOW = tl.NOW


def strict_loads(line):
    """json.loads that refuses NaN and Infinity, as a strict reader would."""
    def refuse(name):
        raise ValueError("non-finite constant " + name)
    return json.loads(line, parse_constant=refuse)


class NonFiniteCreditsTests(tl.LedgerCase):
    def test_append_refuses_non_finite_and_negative_step_credits(self):
        for bad in (float("inf"), float("-inf"), float("nan"), -1, -0.5):
            with self.assertRaises(ValueError, msg=repr(bad)):
                ledger.append(self.path, tl.step(credits=bad), now=NOW)
        self.assertFalse(os.path.exists(self.path))

    def test_set_credits_refuses_non_finite_and_negative(self):
        for bad in (float("inf"), float("-inf"), float("nan"), -1):
            with self.assertRaises(ValueError, msg=repr(bad)):
                ledger.set_credits(self.path, "r1", "8", "build", 1, bad, now=NOW)
        self.assertFalse(os.path.exists(self.path))

    def test_every_written_line_is_strict_json(self):
        self.put(tl.started(), tl.step(credits=1.5))
        ledger.set_credits(self.path, "r1", "8", "build", 1, 2, now=NOW)
        for line in self.lines():
            strict_loads(line)

    def test_a_non_finite_line_already_on_disk_is_skipped_and_changes_no_total(self):
        self.put(tl.started(), tl.step(credits=5))
        with open(self.path, "a", encoding="utf-8") as fh:
            fh.write('{"schema": 1, "kind": "credits", "run_id": "r1", "task_id": "8", '
                     '"step": "build", "round": 1, "credits": Infinity}\n')
        events, skipped = ledger.read_events(self.path)
        view = ledger.fold(events, skipped)
        self.assertEqual(view["skipped"], 1)
        self.assertEqual(view["runs"][0]["credits"], 5)


class CliNonFiniteCreditsTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.repo = make_repo(os.path.join(tmp.name, "repo"))
        self.path = os.path.join(self.repo, ".crosscheck", "ledger.jsonl")

    def test_ledger_credits_refuses_infinity_and_nan(self):
        base = {"repo": self.repo, "run_id": "r1", "task_id": "8", "step": "build", "round": 1}
        for text in ("Infinity", "-Infinity", "NaN"):
            raw = json.dumps(base)[:-1] + ', "credits": ' + text + "}"
            code, out = call("ledger-credits", raw)
            self.assertEqual((code, out["error"]), (1, "bad_input"), text)
        self.assertFalse(os.path.exists(self.path))

    def test_ledger_append_refuses_non_finite_and_negative_credits(self):
        base = {"repo": self.repo, "schema": 1, "kind": "step", "run_id": "r1", "task_id": "8",
                "step": "build", "round": 1}
        for text in ("Infinity", "-Infinity", "NaN", "-1"):
            raw = json.dumps(base)[:-1] + ', "credits": ' + text + "}"
            code, out = call("ledger-append", raw)
            self.assertEqual((code, out["error"]), (1, "bad_input"), text)
        self.assertFalse(os.path.exists(self.path))


class RedactPatternTests(unittest.TestCase):
    """The patterns design.md names: Authorization or Bearer values, sk-, ghp_, github_pat_
    prefixes, and long base64 or hex runs after key, token, secret or password."""

    BLOB = "dXNl" "cjpw" "YXNz" "d29y" "ZDEy" "MzQ1"
    LONG = "A1b2" "C3d4" "E5f6" "G7h8" "I9j0"

    def test_authorization_basic_value_is_masked(self):
        out = ledger.redact("Authorization: Basic " + self.BLOB + " done")
        self.assertNotIn(self.BLOB, out)
        self.assertIn("Basic", out)
        self.assertIn("done", out)

    def test_authorization_without_a_scheme_is_masked(self):
        out = ledger.redact("Authorization: " + self.LONG)
        self.assertNotIn(self.LONG, out)

    def test_api_key_value_is_masked(self):
        out = ledger.redact("api_key=" + self.LONG + " next")
        self.assertNotIn(self.LONG, out)
        self.assertIn("next", out)

    def test_json_token_value_is_masked(self):
        out = ledger.redact('{"token": "' + self.LONG + '", "ok": true}')
        self.assertNotIn(self.LONG, out)
        self.assertIn('"ok": true', out)

    def test_secret_and_password_values_are_masked(self):
        for name in ("secret", "password", "Password"):
            out = ledger.redact(name + "=" + self.LONG)
            self.assertNotIn(self.LONG, out, name)

    def test_short_values_and_plain_words_are_left_alone(self):
        text = "password reset flow ok, key=short, secret sauce"
        self.assertEqual(ledger.redact(text), text)

    def test_masked_before_it_is_stored(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        path = os.path.join(tmp.name, "ledger.jsonl")
        ledger.append(path, tl.step(output_tail="Authorization: Basic " + self.BLOB), now=NOW)
        with open(path, "r", encoding="utf-8") as fh:
            self.assertNotIn(self.BLOB, fh.read())


class RequiredFieldTests(tl.LedgerCase):
    def raw(self, row):
        os.makedirs(os.path.dirname(self.path), exist_ok=True)
        with open(self.path, "a", encoding="utf-8") as fh:
            fh.write(json.dumps(row) + "\n")

    def test_append_refuses_a_step_without_its_required_fields(self):
        for kw in ({"step": None}, {"step": ""}, {"step": 5}, {"round": None}, {"round": "1"},
                   {"round": True}, {"round": -1}):
            with self.assertRaises(ValueError, msg=repr(kw)):
                ledger.append(self.path, tl.step(**kw), now=NOW)
        ev = tl.step()
        del ev["step"]
        with self.assertRaises(ValueError):
            ledger.append(self.path, ev, now=NOW)
        ev = tl.step()
        del ev["round"]
        with self.assertRaises(ValueError):
            ledger.append(self.path, ev, now=NOW)
        self.assertFalse(os.path.exists(self.path))

    def test_append_refuses_approval_and_finish_without_their_fields(self):
        for ev in (dict(tl.approval(), decision=None), dict(tl.approval(), decision=""),
                   dict(tl.finished(), outcome=None), dict(tl.finished(), outcome=3)):
            with self.assertRaises(ValueError):
                ledger.append(self.path, ev, now=NOW)
        self.assertFalse(os.path.exists(self.path))

    def test_a_bad_credits_correction_is_skipped_and_the_total_stays(self):
        self.put(tl.started(), tl.step(name="build", credits=5))
        self.raw({"schema": 1, "kind": "credits", "run_id": "r1", "task_id": "8", "step": "build",
                  "round": 1, "credits": "invalid"})
        events, skipped = ledger.read_events(self.path)
        view = ledger.fold(events, skipped)
        self.assertEqual(view["skipped"], 1)
        self.assertEqual(view["runs"][0]["credits"], 5)

    def test_credits_line_needs_step_round_and_a_number(self):
        for row in ({"step": "build", "round": 1}, {"step": "build", "round": 1, "credits": None},
                    {"step": "build", "round": 1, "credits": True},
                    {"step": "build", "round": 1, "credits": -2},
                    {"round": 1, "credits": 1}, {"step": "build", "credits": 1}):
            with self.assertRaises(ValueError, msg=repr(row)):
                ledger.append(self.path, dict({"schema": 1, "kind": "credits", "run_id": "r1",
                                               "task_id": "8"}, **row), now=NOW)

    def test_rows_missing_required_fields_on_disk_are_skipped_and_counted(self):
        self.put(tl.started(), tl.step(name="build", credits=2))
        base = {"schema": 1, "run_id": "r1", "task_id": "8"}
        self.raw(dict(base, kind="step", round=1))
        self.raw(dict(base, kind="step", step="gate"))
        self.raw(dict(base, kind="step", step="gate", round="1"))
        self.raw(dict(base, kind="approval"))
        self.raw(dict(base, kind="run_finished"))
        events, skipped = ledger.read_events(self.path)
        view = ledger.fold(events, skipped)
        self.assertEqual(view["skipped"], 5)
        run = view["runs"][0]
        self.assertEqual(len(run["steps"]), 1)
        self.assertIsNone(run["approval"])
        self.assertIsNone(run["outcome"])
        self.assertEqual(run["credits"], 2)


class UnterminatedTailTests(tl.LedgerCase):
    def test_a_new_event_after_a_partial_line_stays_readable(self):
        os.makedirs(os.path.dirname(self.path))
        with open(self.path, "wb") as fh:
            fh.write(b'{"schema": 1, "kind": "ste')
        ledger.append(self.path, tl.started(), now=NOW)
        events, skipped = ledger.read_events(self.path)
        self.assertEqual([e["kind"] for e in events], ["run_started"])
        self.assertEqual(skipped, 1)

    def test_no_blank_line_is_added_when_the_file_ends_with_a_newline(self):
        self.put(tl.started())
        self.put(tl.step())
        self.assertEqual(len(self.lines()), 2)
        with open(self.path, "rb") as fh:
            self.assertNotIn(b"\n\n", fh.read())

    def test_appending_to_an_empty_file_adds_no_leading_newline(self):
        os.makedirs(os.path.dirname(self.path))
        open(self.path, "wb").close()
        self.put(tl.started())
        with open(self.path, "rb") as fh:
            self.assertFalse(fh.read().startswith(b"\n"))


class LastRoundSummaryTests(tl.LedgerCase):
    def fold(self):
        events, skipped = ledger.read_events(self.path)
        return ledger.fold(events, skipped)

    def test_a_failed_round_two_gate_clears_the_round_one_verdict(self):
        self.put(tl.started(),
                 tl.step(name="gate", rnd=1, harness="script", status="ok", exit_code=0),
                 tl.step(name="review", rnd=1, harness="codex", verdict="NEEDS_CHANGES",
                         findings="f1"),
                 tl.step(name="fix", rnd=1),
                 tl.step(name="gate", rnd=2, harness="script", status="failed", exit_code=1))
        run = self.fold()["runs"][0]
        self.assertEqual(run["gate"]["round"], 2)
        self.assertEqual(run["gate"]["status"], "failed")
        self.assertIsNone(run["verdict"])

    def test_a_round_two_review_replaces_the_round_one_verdict(self):
        self.put(tl.started(),
                 tl.step(name="review", rnd=1, harness="codex", verdict="NEEDS_CHANGES"),
                 tl.step(name="gate", rnd=2, harness="script", status="ok", exit_code=0),
                 tl.step(name="review", rnd=2, harness="codex", verdict="PASS"))
        run = self.fold()["runs"][0]
        self.assertEqual(run["verdict"]["verdict"], "PASS")
        self.assertEqual(run["verdict"]["round"], 2)

    def test_the_verdict_stays_within_its_own_round(self):
        self.put(tl.started(),
                 tl.step(name="gate", rnd=1, harness="script", status="ok", exit_code=0),
                 tl.step(name="review", rnd=1, harness="codex", verdict="PASS"),
                 tl.step(name="fix", rnd=1))
        run = self.fold()["runs"][0]
        self.assertEqual(run["verdict"]["verdict"], "PASS")


class FindingsBoundaryTests(tl.LedgerCase):
    """Finding 6, narrow boundary: findings stays a string (design.md), but a string that parses as a
    JSON object or array, such as a serialized chat, is refused on append and skipped on read."""

    CHAT = json.dumps([{"role": "user", "content": "build task 8"},
                       {"role": "assistant", "content": "done, here is the diff"}])

    def raw(self, row):
        os.makedirs(os.path.dirname(self.path), exist_ok=True)
        with open(self.path, "a", encoding="utf-8") as fh:
            fh.write(json.dumps(row) + "\n")

    def test_append_refuses_a_serialized_chat_in_findings(self):
        for text in (self.CHAT, "  " + self.CHAT + "\n", json.dumps({"messages": ["a"]}), "[]", "{}"):
            with self.assertRaises(ValueError, msg=text[:40]):
                ledger.append(self.path, tl.step(name="review", verdict="PASS", findings=text),
                              now=NOW)
        self.assertFalse(os.path.exists(self.path))

    def test_a_serialized_chat_row_on_disk_is_skipped_and_counted(self):
        self.put(tl.started(), tl.step(name="build", credits=2))
        self.raw(dict(tl.step(name="review", verdict="PASS", credits=7), findings=self.CHAT))
        events, skipped = ledger.read_events(self.path)
        view = ledger.fold(events, skipped)
        self.assertEqual(view["skipped"], 1)
        run = view["runs"][0]
        self.assertIsNone(run["verdict"])
        self.assertEqual(run["credits"], 2)
        self.assertNotIn("assistant", json.dumps(view))

    def test_cli_append_refuses_a_serialized_chat_in_findings(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        repo = make_repo(os.path.join(tmp.name, "repo"))
        code, out = call("ledger-append", dict(tl.step(name="review", findings=self.CHAT), repo=repo))
        self.assertEqual((code, out["error"]), (1, "bad_input"))
        self.assertFalse(os.path.exists(os.path.join(repo, ".crosscheck", "ledger.jsonl")))

    def test_plain_findings_text_is_still_stored(self):
        for text in ("Two issues: ledger.py line 3 and cli.py line 9.", "42", '"quoted"', "null",
                     "see [link] and {braces} in prose", ""):
            ledger.append(self.path, tl.step(name="review", findings=text), now=NOW)
        stored = [json.loads(line)["findings"] for line in self.lines()]
        self.assertEqual(stored[0], "Two issues: ledger.py line 3 and cli.py line 9.")
        self.assertEqual(len(stored), 6)


if __name__ == "__main__":
    unittest.main()
