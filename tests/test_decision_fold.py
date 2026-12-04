"""IAC-736: decision events in the ledger fold, finding ids, and next-task reporting decisions.

Requirements 15.11, 15.12 and 15.13."""
import os
import unittest

from crosscheck import ledger
from tests.test_cli import CliTestBase, call

HERE = os.path.dirname(os.path.abspath(__file__))
FIXTURES = os.path.join(HERE, "fixtures")
AT = "2026-01-02T03:04:05Z"

ROUND1 = ("1. **[P2] Lowercasing first breaks a word.** At [src/a.py:16](src/a.py:16), the result is wrong. "
          "Requirements 1.1 and 1.2 need one token.\n\n"
          "2. **[P1] Numeric characters stay.** At src/a.py:8, one half stays in a word. "
          "Requirement 1.2 says letters and digits.")
ROUND2 = "- [P2] `src/a.py:18`: `isdecimal()` drops digits. This narrows requirement 1.2. Use `isdigit()`."


def ev(kind, run="r1", task="2", **kw):
    row = {"schema": 1, "kind": kind, "run_id": run, "task_id": task}
    row.update(kw)
    return row


def review(rnd, verdict, findings, run="r1", task="2"):
    return ev("step", run=run, task=task, step="review", round=rnd, harness="codex", status="done",
              verdict=verdict, findings=findings, credits=None)


def decision(action, run="r1", task="2", **kw):
    return ev("decision", run=run, task=task, action=action, at=AT, **kw)


def fold(*events):
    clean = [ledger._clean(e) for e in events]
    assert None not in clean, "an event was refused"
    return ledger.fold(clean)["runs"]


def one(*events):
    runs = fold(*events)
    assert len(runs) == 1
    return runs[0]


def stopped(*extra):
    return [ev("run_started"), review(1, "NEEDS_CHANGES", ROUND1), review(2, "NEEDS_CHANGES", ROUND2),
            ev("run_finished", outcome="needs_human", reason="needs_changes_round_2")] + list(extra)


def waiting(*extra):
    return [ev("run_started"), review(1, "PASS", "No findings.")] + list(extra)


class DecisionEventTests(unittest.TestCase):
    def test_decision_is_a_known_kind_with_new_fields(self):
        self.assertIn("decision", ledger.KINDS)
        for name in ("action", "finding_id", "at"):
            self.assertEqual(ledger.FIELDS[name], "short")

    def test_valid_events_are_kept_with_their_fields(self):
        row = ledger._clean(decision("give_to_kiro", finding_id="2.1"))
        self.assertEqual((row["action"], row["finding_id"], row["at"]), ("give_to_kiro", "2.1", AT))
        self.assertEqual(ledger._clean(decision("approve"))["action"], "approve")
        self.assertEqual(ledger._clean(decision("send_back"))["action"], "send_back")

    def test_unusable_decisions_are_refused(self):
        self.assertIsNone(ledger._clean(ev("decision", at=AT)))
        self.assertIsNone(ledger._clean(ev("decision", action="approve")))
        self.assertIsNone(ledger._clean(decision("merge")))
        self.assertIsNone(ledger._clean(decision("give_to_kiro")))

    def test_append_writes_one_decision_line(self):
        import tempfile
        with tempfile.TemporaryDirectory() as tmp:
            path = os.path.join(tmp, "l.jsonl")
            ledger.append(path, decision("approve"))
            events, skipped = ledger.read_events(path)
        self.assertEqual((len(events), skipped), (1, 0))
        self.assertEqual(events[0]["kind"], "decision")


class RunDecisionTests(unittest.TestCase):
    def test_approve_gives_approved_green_and_approval_by_you(self):
        run = one(*waiting(decision("approve")))
        self.assertEqual((run["state"], run["tone"]), ("approved", "green"))
        self.assertEqual(run["approval"]["decision"], "approved")
        self.assertEqual(run["approval"]["by"], "you")
        self.assertEqual(run["decision"]["action"], "approve")

    def test_send_back_gives_back_to_kiro_amber(self):
        run = one(*waiting(decision("send_back")))
        self.assertEqual((run["state"], run["tone"]), ("back to kiro", "amber"))
        self.assertEqual(run["decision"]["action"], "send_back")

    def test_no_decision_means_decision_is_none_and_state_is_as_before(self):
        run = one(*waiting())
        self.assertIsNone(run["decision"])
        self.assertEqual((run["state"], run["tone"]), ("awaiting approval", "neutral"))

    def test_a_decision_is_not_a_step(self):
        run = one(*waiting(decision("approve")))
        self.assertEqual([s["step"] for s in run["steps"]], ["review"])

    def test_a_decision_for_an_unknown_run_makes_no_run(self):
        self.assertEqual(fold(decision("approve", run="ghost")), [])

    def test_a_finished_run_keeps_its_outcome(self):
        run = one(*waiting(ev("run_finished", outcome="failed"), decision("approve")))
        self.assertEqual(run["state"], "failed")

    def test_give_to_kiro_does_not_change_the_state(self):
        run = one(*stopped(decision("give_to_kiro", finding_id="2.1")))
        self.assertEqual((run["state"], run["tone"]), ("needs_human", "amber"))
        self.assertIsNone(run["decision"])

    def test_old_fixtures_fold_as_before(self):
        events, skipped = [], 0
        for name in ("ledger_take1.jsonl", "ledger_take2.jsonl"):
            got, bad = ledger.read_events(os.path.join(FIXTURES, name))
            events += got
            skipped += bad
        runs = ledger.fold(events, skipped)["runs"]
        self.assertEqual(skipped, 0)
        self.assertEqual([(r["state"], r["tone"]) for r in runs],
                         [("needs_human", "amber"), ("awaiting approval", "neutral")])
        self.assertTrue(all(r["decision"] is None for r in runs))


class FindingTests(unittest.TestCase):
    def test_ids_are_round_dot_position_and_text_is_verbatim(self):
        run = one(*stopped())
        self.assertEqual([f["id"] for f in run["findings"]], ["1.1", "1.2", "2.1"])
        self.assertEqual([f["round"] for f in run["findings"]], [1, 1, 2])
        self.assertIn("Lowercasing first breaks a word", run["findings"][0]["text"])
        self.assertIn("isdecimal()", run["findings"][2]["text"])

    def test_severity_file_line_and_requirements_are_read_from_the_text(self):
        first, second, third = one(*stopped())["findings"]
        self.assertEqual((first["severity"], first["file_line"]), ("P2", "src/a.py:16"))
        self.assertEqual(first["requirement_ids"], ["1.1", "1.2"])
        self.assertEqual((second["severity"], second["file_line"]), ("P1", "src/a.py:8"))
        self.assertEqual(second["requirement_ids"], ["1.2"])
        self.assertEqual((third["severity"], third["file_line"]), ("P2", "src/a.py:18"))
        self.assertEqual(third["requirement_ids"], ["1.2"])

    def test_missing_details_are_none_or_empty(self):
        run = one(ev("run_started"), review(1, "NEEDS_CHANGES", "- the code is wrong"))
        finding = run["findings"][0]
        self.assertEqual((finding["severity"], finding["file_line"], finding["requirement_ids"]),
                         (None, None, []))

    def test_text_without_list_markers_is_one_finding(self):
        run = one(ev("run_started"), review(1, "NEEDS_CHANGES", "It is wrong.\nIt is very wrong."))
        self.assertEqual(len(run["findings"]), 1)
        self.assertIn("very wrong", run["findings"][0]["text"])

    def test_a_pass_review_has_no_findings(self):
        self.assertEqual(one(*waiting())["findings"], [])

    def test_a_run_with_no_review_has_no_findings(self):
        self.assertEqual(one(ev("run_started"))["findings"], [])

    def test_findings_the_next_round_no_longer_reports_are_fixed(self):
        first, second, third = one(*stopped())["findings"]
        self.assertEqual((first["open"], first["fixed"]), (False, True))
        self.assertEqual((second["open"], second["fixed"]), (False, True))
        self.assertEqual((third["open"], third["fixed"]), (True, False))

    def test_a_finding_the_next_round_repeats_stays_open(self):
        run = one(ev("run_started"), review(1, "NEEDS_CHANGES", ROUND2), review(2, "NEEDS_CHANGES", ROUND2))
        self.assertEqual([(f["id"], f["open"]) for f in run["findings"]], [("1.1", True), ("2.1", True)])

    def test_a_later_pass_fixes_every_earlier_finding(self):
        run = one(ev("run_started"), review(1, "NEEDS_CHANGES", ROUND1), review(2, "PASS", "No findings."))
        self.assertTrue(all(f["fixed"] and not f["open"] for f in run["findings"]))

    def test_the_last_round_is_open(self):
        run = one(ev("run_started"), review(1, "NEEDS_CHANGES", ROUND1))
        self.assertTrue(all(f["open"] for f in run["findings"]))

    def test_queued_finding_is_marked_with_the_next_round(self):
        run = one(*stopped(decision("give_to_kiro", finding_id="2.1")))
        by_id = {f["id"]: f for f in run["findings"]}
        self.assertEqual((by_id["2.1"]["queued"], by_id["2.1"]["open"], by_id["2.1"]["queued_round"]),
                         (True, False, 3))
        self.assertEqual((by_id["1.1"]["queued"], by_id["1.1"]["queued_round"]), (False, None))

    def test_a_decision_for_an_unknown_finding_changes_nothing(self):
        run = one(*stopped(decision("give_to_kiro", finding_id="9.9")))
        self.assertFalse(any(f["queued"] for f in run["findings"]))


class NextTaskDecisionTests(CliTestBase):
    def put(self, *events):
        path = os.path.join(self.repo, ".crosscheck", "ledger.jsonl")
        for event in events:
            ledger.append(path, event)

    def test_no_ledger_gives_the_plain_work_item(self):
        code, out = self.next_task()
        self.assertEqual(code, 0)
        self.assertEqual(out["task"]["id"], "2")
        for key in ("decision", "queued_findings", "run_id"):
            self.assertNotIn(key, out)

    def test_an_approve_decision_reports_done(self):
        self.put(*waiting(decision("approve")))
        code, out = self.next_task()
        self.assertEqual(code, 0)
        self.assertEqual((out["outcome"], out["task_id"], out["run_id"]), ("done", "2", "r1"))
        self.assertEqual(out["branch"], "task-branch")
        self.assertNotIn("task", out)

    def test_a_send_back_decision_is_the_work_item_with_no_queued_findings(self):
        self.put(*waiting(decision("send_back")))
        _, out = self.next_task()
        self.assertEqual(out["task"]["id"], "2")
        self.assertEqual((out["decision"], out["run_id"], out["queued_findings"]), ("send_back", "r1", []))

    def test_a_queued_finding_is_attached_with_text_id_and_requirements(self):
        self.put(*stopped(decision("give_to_kiro", finding_id="2.1")))
        _, out = self.next_task()
        self.assertEqual(out["task"]["id"], "2")
        self.assertEqual(out["decision"], "give_to_kiro")
        self.assertEqual(len(out["queued_findings"]), 1)
        got = out["queued_findings"][0]
        self.assertEqual((got["id"], got["severity"], got["file_line"], got["requirement_ids"]),
                         ("2.1", "P2", "src/a.py:18", ["1.2"]))
        self.assertIn("isdecimal()", got["text"])

    def test_a_stopped_run_with_no_decision_is_the_plain_work_item(self):
        self.put(*stopped())
        _, out = self.next_task()
        self.assertEqual(out["task"]["id"], "2")
        self.assertNotIn("queued_findings", out)

    def test_a_newer_run_without_a_decision_replaces_the_old_one(self):
        self.put(*waiting(decision("send_back")))
        self.put(ev("run_started", run="r2"))
        _, out = self.next_task()
        self.assertEqual(out["task"]["id"], "2")
        self.assertNotIn("queued_findings", out)

    def test_a_decision_on_another_task_is_ignored(self):
        self.put(ev("run_started", run="x", task="5"), review(1, "PASS", "No findings.", run="x", task="5"),
                 decision("approve", run="x", task="5"))
        self.assertEqual(self.next_task()[1]["task"]["id"], "2")

    def test_unreadable_ledger_lines_do_not_break_next_task(self):
        path = os.path.join(self.repo, ".crosscheck", "ledger.jsonl")
        os.makedirs(os.path.dirname(path))
        with open(path, "w") as fh:
            fh.write("not json\n")
        self.assertEqual(self.next_task()[1]["task"]["id"], "2")

    def test_no_new_subcommand(self):
        from crosscheck import cli
        self.assertEqual(sorted(cli.COMMANDS), sorted(
            ["next-task", "mark-done", "gate", "fingerprint", "review-prompt", "parse-verdict",
             "ledger-append", "ledger-credits"]))
        code, out = call("decide", {})
        self.assertEqual((code, out["error"]), (1, "unknown_command"))


if __name__ == "__main__":
    unittest.main()
