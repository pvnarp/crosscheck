"""IAC-733 fix round 1: model and check command on the page, wider redaction, guard event limits."""
import os
import unittest

from crosscheck import ledger
from tests.test_dashboard import ev, only, step
from tests.test_loop import PASS_TEXT, Scenario

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def page_source():
    with open(os.path.join(ROOT, "ui", "index.mjs"), encoding="utf-8") as fh:
        return fh.read()


class PageFieldsTest(unittest.TestCase):
    def test_page_reads_step_model_and_labels_it_requested(self):
        src = page_source()
        self.assertIn("step.model", src)
        self.assertIn('"model " + show(step.model) + " (requested)"', src)

    def test_page_reads_the_gate_check_command(self):
        src = page_source()
        self.assertIn("step.check_command", src)
        self.assertIn("Check command: ", src)

    def test_fold_gives_the_page_both_fields(self):
        run = only(step("review", harness="codex", model="gpt-x", verdict="PASS"),
                   step("gate", harness="script", check_command="python3 -m unittest", exit_code=0))
        by = {s["step"]: s for s in run["steps"]}
        self.assertEqual(by["review"]["model"], "gpt-x")
        self.assertEqual(by["gate"]["check_command"], "python3 -m unittest")


class RedactionShapesTest(unittest.TestCase):
    AWS = "AKIA" + "ABCDEFGH12345678"
    AWS2 = "ASIA" + "ABCDEFGH12345678"
    SLACK = ["xox" + "b-1234-abcd", "xox" + "p-1234-abcd", "xox" + "a-1234-abcd",
             "xox" + "r-1234-abcd", "xox" + "s-1234-abcd"]

    def cases(self):
        yield "curl -u alice:hunter2 https://x.example", "hunter2"
        yield "curl --user alice:hunter2 https://x.example", "hunter2"
        yield "curl --user=alice:hunter2 https://x.example", "hunter2"
        yield "tool --password pw1 run", "pw1"
        yield "tool --password=pw1 run", "pw1"
        yield "tool --passwd pw2 run", "pw2"
        yield "tool --token tk3 run", "tk3"
        yield "tool --secret s4 run", "s4"
        yield "tool --secret=s4 run", "s4"
        yield "tool --api-key k5 run", "k5"
        yield "tool --api-key=k5 run", "k5"
        yield "git clone https://bob:p4ssw0rd@host.example/r.git", "p4ssw0rd"
        yield "use " + self.AWS + " now", self.AWS
        yield "use " + self.AWS2 + " now", self.AWS2
        for tok in self.SLACK:
            yield "use " + tok + " now", tok

    def test_redact_each_shape(self):
        for text, secret in self.cases():
            out = ledger.redact(text)
            self.assertNotIn(secret, out, text)
            self.assertIn("[REDACTED]", out, text)

    def test_guard_event_command_and_rule_are_redacted(self):
        for text, secret in self.cases():
            row = ledger._clean(ev("guard", step="build", decision="blocked", rule=text, command=text))
            self.assertNotIn(secret, row["command"], text)
            self.assertNotIn(secret, row["rule"], text)

    def test_findings_text_is_redacted(self):
        for text, secret in self.cases():
            row = ledger._clean(step("review", findings="see " + text))
            self.assertNotIn(secret, row["findings"], text)

    def test_ordinary_flags_and_text_stay(self):
        for text in ("python3 -m unittest -u", "ls -u", "--user", "tool --token --verbose",
                     "see http://host.example/path", "AKIA short", "-u user"):
            self.assertEqual(ledger.redact(text), text)


def guard_line(n):
    return "GUARD DENIED: rule" + str(n) + " | cmd" + str(n)


class RecordingScenario(Scenario):
    """A scenario whose ledger-append can fail for chosen events."""

    def __init__(self, fail=None, **kw):
        super().__init__(**kw)
        self.fail = fail

    def default_command(self, name, data, index):
        if name == "ledger-append" and self.fail is not None and self.fail(data):
            return {"ok": False}
        return super().default_command(name, data, index)


def guards(s):
    return [e for e in s.events if e["kind"] == "guard"]


class GuardEventsTest(unittest.TestCase):
    def test_caps_at_twenty_per_step_and_logs_the_rest(self):
        text = "\n".join(guard_line(i) for i in range(25))
        s = Scenario(builds=[text]).run()
        self.assertEqual(len(guards(s)), 20)
        self.assertTrue(any("5 more not recorded" in m for m in s.ctx.logs), s.ctx.logs)
        self.assertEqual(s.result["outcome"], "approved")

    def test_cap_is_per_step(self):
        text = "\n".join(guard_line(i) for i in range(21))
        s = Scenario(builds=[text], fixes=[text], reviews=["- x\nVERDICT: NEEDS_CHANGES", PASS_TEXT],
                     gates=[{"status": "passed", "exit_code": 0, "output_tail": "OK", "diff": "D"}] * 2).run()
        self.assertEqual(len(guards(s)), 40)

    def test_rule_and_command_are_cut_before_the_write(self):
        s = Scenario(builds=["GUARD DENIED: " + "r" * 900 + " | " + "c" * 900]).run()
        g = guards(s)[0]
        self.assertEqual(len(g["rule"]), 200)
        self.assertEqual(len(g["command"]), 300)

    def test_failed_guard_write_is_logged_and_the_run_continues(self):
        s = RecordingScenario(fail=lambda d: d["kind"] == "guard",
                              builds=[guard_line(1) + "\n" + guard_line(2)]).run()
        self.assertEqual(guards(s), [])
        self.assertEqual(s.result["outcome"], "approved")
        self.assertEqual(len([m for m in s.ctx.logs if "was not written" in m]), 2)

    def test_events_are_recorded_before_a_failed_step_write_ends_the_run(self):
        s = RecordingScenario(fail=lambda d: d["kind"] == "step" and d["step"] == "build",
                              builds=[guard_line(1)]).run()
        self.assertEqual(s.result["outcome"], "failed")
        self.assertEqual(s.result["reason"], "ledger_write")
        self.assertEqual(len(guards(s)), 1)

    def test_events_are_recorded_when_the_step_write_succeeds(self):
        s = Scenario(builds=[guard_line(1)]).run()
        kinds = [(e["kind"], e.get("step")) for e in s.events]
        self.assertLess(kinds.index(("guard", "build")), kinds.index(("step", "build")))

    def test_a_reply_that_is_not_text_is_handled(self):
        s = Scenario(builds=[{"note": guard_line(3)}]).run()
        self.assertEqual(s.result["outcome"], "approved")


class GuardLineMatchTest(unittest.TestCase):
    def test_placeholder_lines_are_ignored(self):
        text = "\n".join(["GUARD DENIED: <rule> | <the command>",
                          "GUARD DENIED: <rule> | rm x",
                          "GUARD DENIED: shell rule | <the command>",
                          guard_line(1)])
        s = Scenario(builds=[text]).run()
        self.assertEqual([g["rule"] for g in guards(s)], ["rule1"])

    def test_mark_must_start_the_line(self):
        text = "\n".join(["I wrote GUARD DENIED: r | c in my notes",
                          "> GUARD DENIED: quoted | c",
                          "Reply with GUARD DENIED: <rule> | <the command>",
                          "  " + guard_line(2)])
        s = Scenario(builds=[text]).run()
        self.assertEqual([g["rule"] for g in guards(s)], ["rule2"])


if __name__ == "__main__":
    unittest.main()
