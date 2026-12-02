import json
import os
import tempfile
import unittest

from crosscheck import ledger

EM = "\u2014"
EN = "\u2013"
NOW = "2026-01-02T03:04:05Z"


def step(run="r1", task="8", name="build", rnd=1, **kw):
    ev = {"schema": 1, "kind": "step", "run_id": run, "task_id": task, "step": name, "round": rnd,
          "harness": "kiro", "model": None, "status": "ok", "started_at": None, "ended_at": None,
          "credits": None}
    ev.update(kw)
    return ev


def started(run="r1", task="8"):
    return {"schema": 1, "kind": "run_started", "run_id": run, "task_id": task, "spec": "s",
            "task_title": "Ledger store", "branch": "b", "reviewer": "codex", "check_command": "c"}


def approval(run="r1", task="8", decision="approved"):
    return {"schema": 1, "kind": "approval", "run_id": run, "task_id": task, "decision": decision,
            "by": "human"}


def finished(run="r1", task="8", outcome="approved", reason=None):
    return {"schema": 1, "kind": "run_finished", "run_id": run, "task_id": task, "outcome": outcome,
            "reason": reason}


class LedgerCase(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.dir = tmp.name
        self.path = os.path.join(self.dir, ".crosscheck", "ledger.jsonl")

    def lines(self):
        with open(self.path, "r", encoding="utf-8") as fh:
            return fh.read().splitlines()

    def put(self, *events):
        for ev in events:
            ledger.append(self.path, ev, now=NOW)


class AppendTests(LedgerCase):
    def test_append_creates_folder_and_writes_one_valid_line(self):
        self.assertFalse(os.path.exists(os.path.dirname(self.path)))
        ledger.append(self.path, started(), now=NOW)
        lines = self.lines()
        self.assertEqual(len(lines), 1)
        row = json.loads(lines[0])
        self.assertEqual(row["kind"], "run_started")
        self.assertEqual(row["run_id"], "r1")

    def test_second_append_adds_a_line(self):
        self.put(started(), step())
        self.assertEqual(len(self.lines()), 2)

    def test_every_line_has_ts(self):
        self.put(started(), step(), approval(), finished())
        for line in self.lines():
            self.assertEqual(json.loads(line)["ts"], NOW)

    def test_ts_defaults_to_utc_now(self):
        ledger.append(self.path, started())
        ts = json.loads(self.lines()[0])["ts"]
        self.assertRegex(ts, r"^\d{4}-\d\d-\d\dT\d\d:\d\d:\d\dZ$")

    def test_caller_cannot_set_ts(self):
        ev = started()
        ev["ts"] = "1999-01-01T00:00:00Z"
        ledger.append(self.path, ev, now=NOW)
        self.assertEqual(json.loads(self.lines()[0])["ts"], NOW)

    def test_step_records_name_round_harness_model_status_times_credits(self):
        ev = step(name="review", rnd=2, harness="codex", model="m1", status="ok",
                  started_at="2026-01-01T00:00:00Z", ended_at="2026-01-01T00:01:00Z")
        ledger.append(self.path, ev, now=NOW)
        row = json.loads(self.lines()[0])
        for key, want in [("step", "review"), ("round", 2), ("harness", "codex"), ("model", "m1"),
                          ("status", "ok"), ("started_at", "2026-01-01T00:00:00Z"),
                          ("ended_at", "2026-01-01T00:01:00Z")]:
            self.assertEqual(row[key], want)
        self.assertIn("credits", row)
        self.assertIsNone(row["credits"])

    def test_gate_step_records_command_exit_code_and_tail(self):
        ledger.append(self.path, step(name="gate", harness="script", check_command="python3 -m x",
                                      exit_code=1, output_tail="boom"), now=NOW)
        row = json.loads(self.lines()[0])
        self.assertEqual((row["check_command"], row["exit_code"], row["output_tail"]),
                         ("python3 -m x", 1, "boom"))

    def test_review_step_records_verdict_findings_and_requirements(self):
        ledger.append(self.path, step(name="review", harness="codex", verdict="PASS",
                                      findings="fine", requirement_ids=["9.1", "9.2"]), now=NOW)
        row = json.loads(self.lines()[0])
        self.assertEqual((row["verdict"], row["findings"], row["requirement_ids"]),
                         ("PASS", "fine", ["9.1", "9.2"]))

    def test_unknown_fields_are_dropped(self):
        ev = started()
        ev["secret_extra"] = "x"
        ev["messages"] = [{"role": "user", "content": "hi"}]
        ledger.append(self.path, ev, now=NOW)
        row = json.loads(self.lines()[0])
        self.assertNotIn("secret_extra", row)
        self.assertNotIn("messages", row)

    def test_transcript_fields_are_dropped(self):
        for name in ("transcript", "chat", "conversation", "prompt", "response", "token", "auth"):
            ev = step(**{name: "text"})
            ledger.append(self.path, ev, now=NOW)
        for line in self.lines():
            row = json.loads(line)
            for name in ("transcript", "chat", "conversation", "prompt", "response", "token", "auth"):
                self.assertNotIn(name, row)

    def test_non_scalar_values_cannot_smuggle_a_transcript(self):
        ledger.append(self.path, step(findings=[{"role": "user", "content": "hi"}],
                                      model={"a": "b"}, output_tail=["x"],
                                      requirement_ids=[{"a": 1}, "9.1"]), now=NOW)
        row = json.loads(self.lines()[0])
        self.assertIsNone(row["findings"])
        self.assertIsNone(row["model"])
        self.assertIsNone(row["output_tail"])
        self.assertEqual(row["requirement_ids"], ["9.1"])

    def test_long_text_is_truncated(self):
        ledger.append(self.path, step(findings="a" * 100000), now=NOW)
        row = json.loads(self.lines()[0])
        self.assertLessEqual(len(row["findings"]), ledger.TEXT_LIMIT)
        self.assertGreater(len(row["findings"]), 0)

    def test_stored_text_is_redacted(self):
        ledger.append(self.path, step(output_tail="Authorization: Bearer abc123DEF456ghi"), now=NOW)
        raw = self.lines()[0]
        self.assertNotIn("abc123DEF456ghi", raw)

    def test_bad_events_are_refused_and_write_nothing(self):
        for bad in (None, [], "x", {}, {"kind": "step"},
                    dict(started(), kind="other"), dict(started(), schema=2),
                    dict(started(), run_id=""), dict(started(), task_id=5),
                    dict(started(), run_id=None)):
            with self.assertRaises(ValueError):
                ledger.append(self.path, bad, now=NOW)
        self.assertFalse(os.path.exists(self.path))

    def test_run_started_may_have_null_task_id_is_refused(self):
        with self.assertRaises(ValueError):
            ledger.append(self.path, dict(started(), task_id=None), now=NOW)

    def test_output_has_no_em_or_en_dash_escapes_issue(self):
        # Text is stored as given; the module source itself must not contain dashes.
        with open(ledger.__file__, "r", encoding="utf-8") as fh:
            src = fh.read()
        self.assertNotIn(EM, src)
        self.assertNotIn(EN, src)


class RedactTests(unittest.TestCase):
    def test_masks_bearer(self):
        out = ledger.redact("curl -H 'Authorization: Bearer abcDEF123.xyz-456' url")
        self.assertNotIn("abcDEF123", out)
        self.assertIn("Bearer", out)

    def test_masks_sk(self):
        out = ledger.redact("key sk-ABCdef1234567890xyz here")
        self.assertNotIn("ABCdef1234567890xyz", out)
        self.assertIn("here", out)

    def test_masks_ghp(self):
        out = ledger.redact("gh" "p_abcdefghijklmnopqrstuvwxyz0123456789 end")
        self.assertNotIn("abcdefghijklmnop", out)
        self.assertIn("end", out)

    def test_masks_github_pat(self):
        out = ledger.redact("github" "_pat_11ABCDEFG0abcdefghijkl_mnopqrstuv end")
        self.assertNotIn("11ABCDEFG0", out)
        self.assertIn("end", out)

    def test_masks_token_equals(self):
        out = ledger.redact("run --token=s3cr3tvalue123 now")
        self.assertNotIn("s3cr3tvalue123", out)
        self.assertIn("now", out)
        out = ledger.redact("TOKEN=abc999")
        self.assertNotIn("abc999", out)

    def test_plain_text_is_unchanged(self):
        self.assertEqual(ledger.redact("tests pass: 12 ok"), "tests pass: 12 ok")

    def test_truncates_to_limit(self):
        self.assertEqual(len(ledger.redact("x" * 50, limit=10)), 10)
        self.assertEqual(ledger.redact("abc", limit=10), "abc")

    def test_redacts_before_truncating(self):
        text = "a" * 5 + " ghp_" + "b" * 40
        out = ledger.redact(text, limit=20)
        self.assertNotIn("bbbbb", out)

    def test_non_string_returns_none(self):
        self.assertIsNone(ledger.redact(5))
        self.assertIsNone(ledger.redact(None))


class FoldTests(LedgerCase):
    def fold(self):
        events, skipped = ledger.read_events(self.path)
        return ledger.fold(events, skipped)

    def test_missing_file_is_empty(self):
        self.assertEqual(ledger.read_events(self.path), ([], 0))
        self.assertEqual(ledger.fold([], 0), {"runs": [], "skipped": 0})

    def test_steps_in_order(self):
        self.put(started(), step(name="build"), step(name="gate", rnd=1), step(name="review", rnd=1))
        run = self.fold()["runs"][0]
        self.assertEqual([s["step"] for s in run["steps"]], ["build", "gate", "review"])
        self.assertEqual(run["run_id"], "r1")
        self.assertEqual(run["task_id"], "8")
        self.assertEqual(run["task_title"], "Ledger store")

    def test_last_round_gate_and_verdict(self):
        self.put(started(),
                 step(name="gate", rnd=1, harness="script", status="failed", exit_code=1, output_tail="a"),
                 step(name="fix", rnd=1),
                 step(name="gate", rnd=2, harness="script", status="ok", exit_code=0, output_tail="b"),
                 step(name="review", rnd=2, harness="codex", verdict="NEEDS_CHANGES", findings="f1"),
                 step(name="review", rnd=2, harness="codex", verdict="PASS", findings="f2",
                      requirement_ids=["9.1"]))
        run = self.fold()["runs"][0]
        self.assertEqual(run["gate"]["round"], 2)
        self.assertEqual(run["gate"]["exit_code"], 0)
        self.assertEqual(run["gate"]["output_tail"], "b")
        self.assertEqual(run["verdict"]["verdict"], "PASS")
        self.assertEqual(run["verdict"]["findings"], "f2")
        self.assertEqual(run["verdict"]["requirement_ids"], ["9.1"])

    def test_no_gate_or_verdict_is_none(self):
        self.put(started(), step())
        run = self.fold()["runs"][0]
        self.assertIsNone(run["gate"])
        self.assertIsNone(run["verdict"])
        self.assertIsNone(run["approval"])
        self.assertIsNone(run["outcome"])

    def test_approval_and_outcome(self):
        self.put(started(), approval(decision="rejected"), finished(outcome="rejected"))
        run = self.fold()["runs"][0]
        self.assertEqual(run["approval"]["decision"], "rejected")
        self.assertEqual(run["outcome"], "rejected")

    def test_outcome_reason(self):
        self.put(started(), finished(outcome="needs_human", reason="round_2_not_clean"))
        run = self.fold()["runs"][0]
        self.assertEqual((run["outcome"], run["reason"]), ("needs_human", "round_2_not_clean"))

    def test_credits_are_summed_and_null_is_not(self):
        self.put(started(), step(name="build", credits=1.5), step(name="fix", credits=None),
                 step(name="review", credits=2))
        run = self.fold()["runs"][0]
        self.assertEqual(run["credits"], 3.5)
        self.assertEqual(run["steps"][1]["credits"], None)

    def test_credits_none_when_no_step_has_credits(self):
        self.put(started(), step())
        self.assertIsNone(self.fold()["runs"][0]["credits"])

    def test_credits_line_overrides_step_credits(self):
        self.put(started(), step(name="build", credits=1), step(name="review", credits=None))
        ledger.set_credits(self.path, "r1", "8", "build", 1, 4, now=NOW)
        ledger.set_credits(self.path, "r1", "8", "review", 1, 2.5, now=NOW)
        run = self.fold()["runs"][0]
        self.assertEqual([s["credits"] for s in run["steps"]], [4, 2.5])
        self.assertEqual(run["credits"], 6.5)

    def test_later_credits_line_wins(self):
        self.put(started(), step(name="build"))
        ledger.set_credits(self.path, "r1", "8", "build", 1, 4, now=NOW)
        ledger.set_credits(self.path, "r1", "8", "build", 1, 5, now=NOW)
        self.assertEqual(self.fold()["runs"][0]["credits"], 5)

    def test_credits_line_does_not_add_a_step(self):
        self.put(started(), step(name="build"))
        ledger.set_credits(self.path, "r1", "8", "build", 1, 4, now=NOW)
        self.assertEqual(len(self.fold()["runs"][0]["steps"]), 1)

    def test_credits_line_for_other_round_or_run_is_ignored(self):
        self.put(started(), step(name="build", rnd=1), started("r2"), step("r2", name="build"))
        ledger.set_credits(self.path, "r1", "8", "build", 2, 9, now=NOW)
        ledger.set_credits(self.path, "r3", "8", "build", 1, 9, now=NOW)
        runs = self.fold()["runs"]
        self.assertEqual([r["credits"] for r in runs], [None, None])

    def test_runs_stay_apart_in_first_seen_order(self):
        self.put(started("r1"), started("r2", "9"), step("r1"), step("r2", "9"), finished("r2", "9"))
        runs = self.fold()["runs"]
        self.assertEqual([r["run_id"] for r in runs], ["r1", "r2"])
        self.assertEqual(len(runs[0]["steps"]), 1)
        self.assertEqual(runs[1]["outcome"], "approved")

    def test_unparseable_and_wrong_schema_lines_are_skipped_and_counted(self):
        self.put(started())
        with open(self.path, "a", encoding="utf-8") as fh:
            fh.write("not json\n")
            fh.write("[1, 2]\n")
            fh.write(json.dumps({"schema": 2, "kind": "step", "run_id": "r1", "task_id": "8"}) + "\n")
            fh.write(json.dumps({"schema": 1, "kind": "bogus", "run_id": "r1", "task_id": "8"}) + "\n")
            fh.write(json.dumps({"schema": 1, "kind": "step", "task_id": "8"}) + "\n")
            fh.write("\n")
            fh.write("{\"truncated\": \n")
        self.put(step())
        view = self.fold()
        self.assertEqual(view["skipped"], 6)
        self.assertEqual(len(view["runs"][0]["steps"]), 1)

    def test_invalid_utf8_line_is_skipped(self):
        self.put(started())
        with open(self.path, "ab") as fh:
            fh.write(b"\xff\xfe\n")
        self.put(step())
        view = self.fold()
        self.assertEqual(view["skipped"], 1)
        self.assertEqual(len(view["runs"][0]["steps"]), 1)

    def test_folded_view_has_no_unknown_fields(self):
        with open(os.path.join(self.dir, "x.jsonl"), "w", encoding="utf-8") as fh:
            fh.write(json.dumps(dict(step(), transcript="long chat", messages=["a"])) + "\n")
        events, skipped = ledger.read_events(os.path.join(self.dir, "x.jsonl"))
        text = json.dumps(ledger.fold(events, skipped))
        self.assertNotIn("long chat", text)
        self.assertNotIn("transcript", text)


if __name__ == "__main__":
    unittest.main()
