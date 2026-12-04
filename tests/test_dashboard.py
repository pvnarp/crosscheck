"""IAC-733: the run dashboard. Ledger fold of real runs, the new ledger fields, and the page text."""
import json
import os
import re
import tempfile
import unittest

from crosscheck import ledger
from tests.test_cli import call, make_repo
from tests.test_loop import GATE_OK, NEXT_TASK, Scenario, load_namespace

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
FIXTURES = os.path.join(HERE, "fixtures")
NOW = "2026-01-02T03:04:05Z"


def fixture_runs(*names):
    events, skipped = [], 0
    for name in names:
        got, bad = ledger.read_events(os.path.join(FIXTURES, name))
        events += got
        skipped += bad
    return ledger.fold(events, skipped)


def ev(kind, run="r1", task="1", **kw):
    row = {"schema": 1, "kind": kind, "run_id": run, "task_id": task}
    row.update(kw)
    return row


def step(name="build", rnd=1, run="r1", **kw):
    row = {"harness": "kiro", "status": "ok", "credits": None}
    row.update(kw)
    return ev("step", run=run, step=name, round=rnd, **row)


def only(*events):
    folded = ledger.fold([ledger._clean(e) for e in events])
    assert len(folded["runs"]) == 1
    return folded["runs"][0]


class FixtureFoldTests(unittest.TestCase):
    def test_fixtures_have_no_host_path(self):
        for name in os.listdir(FIXTURES):
            with open(os.path.join(FIXTURES, name), encoding="utf-8") as fh:
                text = fh.read()
            self.assertNotIn("/Users/", text)
            self.assertNotIn("pvnarp", text)

    def test_take1_ended_needs_human_after_two_needs_changes(self):
        folded = fixture_runs("ledger_take1.jsonl")
        self.assertEqual(folded["skipped"], 0)
        run = folded["runs"][0]
        self.assertEqual(run["run_id"], "run-12-1-e2e")
        self.assertEqual((run["outcome"], run["state"], run["tone"]), ("needs_human", "needs_human", "amber"))
        self.assertEqual(run["reason"], "needs_changes_round_2")
        reviews = [s for s in run["steps"] if s["step"] == "review"]
        self.assertEqual([r["verdict"] for r in reviews], ["NEEDS_CHANGES", "NEEDS_CHANGES"])
        self.assertIn("[P2] Lowercasing", reviews[0]["findings"])
        self.assertIn("isdecimal()", reviews[1]["findings"])
        self.assertIsNone(run["credits"])
        self.assertIsNone(run["label"])
        self.assertEqual(run["guard"], [])

    def test_take1_old_ledger_has_no_counts_or_diff(self):
        run = fixture_runs("ledger_take1.jsonl")["runs"][0]
        self.assertIsNone(run["diff"])
        gates = [s for s in run["steps"] if s["step"] == "gate"]
        self.assertEqual(len(gates), 2)
        for gate in gates:
            self.assertIsNone(gate["tests"])
            self.assertEqual(gate["exit_code"], 0)
        self.assertIsNone(run["gate"]["tests"])

    def test_take2_paused_at_approval_is_awaiting_approval(self):
        run = fixture_runs("ledger_take2.jsonl")["runs"][0]
        self.assertEqual(run["run_id"], "run-12-1-e2e-take2")
        self.assertIsNone(run["outcome"])
        self.assertEqual((run["state"], run["tone"]), ("awaiting approval", "neutral"))
        self.assertEqual(run["verdict"]["verdict"], "PASS")
        self.assertEqual(run["gate"]["tests"], {"ran": 9, "result": "ok", "failures": 0, "errors": 0})

    def test_both_fixtures_fold_as_two_runs(self):
        runs = fixture_runs("ledger_take1.jsonl", "ledger_take2.jsonl")["runs"]
        self.assertEqual([r["run_id"] for r in runs], ["run-12-1-e2e", "run-12-1-e2e-take2"])


class StateTests(unittest.TestCase):
    def state(self, *events):
        run = only(ev("run_started"), *events)
        return run["state"], run["tone"]

    def test_finished_outcomes(self):
        for outcome, tone in (("approved", "green"), ("passed", "green"), ("needs_human", "amber"),
                              ("failed", "red"), ("rejected", "neutral"), ("wrong_branch", "neutral")):
            self.assertEqual(self.state(ev("run_finished", outcome=outcome)), (outcome, tone))

    def test_no_finish_with_last_verdict_pass_awaits_approval(self):
        got = self.state(step("review", verdict="PASS", findings="ok"))
        self.assertEqual(got, ("awaiting approval", "neutral"))

    def test_no_finish_with_other_verdict_is_in_progress(self):
        self.assertEqual(self.state(), ("in progress", "neutral"))
        self.assertEqual(self.state(step("review", verdict="NEEDS_CHANGES")), ("in progress", "neutral"))
        self.assertEqual(self.state(step("gate", exit_code=0)), ("in progress", "neutral"))

    def test_a_pass_in_round_1_does_not_count_after_round_2_starts(self):
        got = self.state(step("review", rnd=1, verdict="PASS"), step("fix", rnd=2))
        self.assertEqual(got, ("in progress", "neutral"))

    def test_label_comes_from_run_started(self):
        run = only(ev("run_started", label="take 3"))
        self.assertEqual(run["label"], "take 3")
        self.assertIsNone(only(ev("run_started"))["label"])


class GateCountTests(unittest.TestCase):
    def test_passing_summary(self):
        got = ledger.parse_test_counts("....\n" + "-" * 70 + "\nRan 12 tests in 0.041s\n\nOK")
        self.assertEqual(got, {"ran": 12, "result": "ok", "failures": 0, "errors": 0})

    def test_failing_summary(self):
        text = "Ran 10 tests in 1.2s\n\nFAILED (failures=2, errors=1)"
        self.assertEqual(ledger.parse_test_counts(text),
                         {"ran": 10, "result": "failed", "failures": 2, "errors": 1})

    def test_errors_only_and_skips(self):
        self.assertEqual(ledger.parse_test_counts("Ran 3 tests in 1s\n\nFAILED (errors=3)")["failures"], 0)
        self.assertEqual(ledger.parse_test_counts("Ran 1 test in 0s\n\nOK (skipped=1)")["ran"], 1)

    def test_last_summary_wins(self):
        text = "Ran 2 tests in 0s\n\nFAILED (failures=1)\nRan 5 tests in 0s\n\nOK"
        self.assertEqual(ledger.parse_test_counts(text)["ran"], 5)
        self.assertEqual(ledger.parse_test_counts(text)["result"], "ok")

    def test_absent_counts_give_none(self):
        for text in (None, "", "no summary here", 7, "OK"):
            self.assertIsNone(ledger.parse_test_counts(text))

    def test_counts_without_a_result_line(self):
        self.assertEqual(ledger.parse_test_counts("Ran 4 tests in 0s")["result"], None)

    def test_fold_puts_counts_on_each_gate_step(self):
        run = only(ev("run_started"),
                   step("gate", 1, exit_code=1, output_tail="Ran 4 tests in 0s\n\nFAILED (failures=1)"),
                   step("gate", 2, exit_code=0, output_tail="Ran 4 tests in 0s\n\nOK"))
        self.assertEqual([s["tests"]["result"] for s in run["steps"]], ["failed", "ok"])
        self.assertEqual(run["gate"]["tests"]["result"], "ok")


class DiffAndCreditsTests(unittest.TestCase):
    def test_latest_gate_numbers_win(self):
        run = only(ev("run_started"),
                   step("gate", 1, diff_files=2, lines_added=10, lines_removed=1),
                   step("gate", 2, diff_files=3, lines_added=15, lines_removed=4))
        self.assertEqual(run["diff"], {"files": 3, "added": 15, "removed": 4})

    def test_old_gate_has_no_diff(self):
        run = only(ev("run_started"), step("gate", 1, exit_code=0))
        self.assertIsNone(run["diff"])

    def test_zero_is_a_recorded_number(self):
        run = only(ev("run_started"), step("gate", 1, diff_files=0, lines_added=0, lines_removed=0))
        self.assertEqual(run["diff"], {"files": 0, "added": 0, "removed": 0})

    def test_credits_sum_steps_and_run_level(self):
        run = only(ev("run_started"), step("build", credits=1.5), step("review", credits=2),
                   step("gate"), ev("run_finished", outcome="approved", credits=0.5))
        self.assertEqual(run["credits"], 4)
        self.assertEqual(run["run_credits"], 0.5)

    def test_credits_none_when_nothing_known(self):
        run = only(ev("run_started"), step("build"), ev("run_finished", outcome="failed"))
        self.assertIsNone(run["credits"])
        self.assertIsNone(run["run_credits"])

    def test_run_level_credits_alone_count(self):
        run = only(ev("run_started"), step("build"), ev("run_finished", outcome="failed", credits=3))
        self.assertEqual(run["credits"], 3)

    def test_credits_line_still_sets_a_step(self):
        events = [ledger._clean(e) for e in (ev("run_started"), step("build"),
                                             ev("credits", step="build", round=1, credits=2.5))]
        self.assertEqual(ledger.fold(events)["runs"][0]["credits"], 2.5)

    def test_bad_run_level_credits_are_refused(self):
        for bad in (-1, float("nan"), "3", True):
            self.assertIsNone(ledger._clean(ev("run_finished", outcome="failed", credits=bad)))


class GuardEventTests(unittest.TestCase):
    def test_guard_events_fold_in_order_per_run(self):
        run = only(ev("run_started"),
                   ev("guard", step="build", round=1, decision="blocked", rule="git write",
                      command="git commit -m x"),
                   ev("guard", step="fix", round=2, decision="allowed", rule="write", command="ls"))
        self.assertEqual([g["decision"] for g in run["guard"]], ["blocked", "allowed"])
        self.assertEqual(run["guard"][0]["rule"], "git write")
        self.assertEqual(run["guard"][0]["command"], "git commit -m x")
        self.assertEqual(run["guard"][1]["step"], "fix")

    def test_guard_event_needs_a_step_and_a_known_decision(self):
        self.assertIsNone(ledger._clean(ev("guard", decision="blocked")))
        self.assertIsNone(ledger._clean(ev("guard", step="build", decision="maybe")))
        self.assertIsNone(ledger._clean(ev("guard", step="build")))
        self.assertIsNotNone(ledger._clean(ev("guard", step="build", decision="allowed")))

    def test_guard_is_not_a_step(self):
        run = only(ev("run_started"), ev("guard", step="build", decision="blocked"))
        self.assertEqual(run["steps"], [])

    def test_fixtures_have_no_guard_events(self):
        for run in fixture_runs("ledger_take1.jsonl", "ledger_take2.jsonl")["runs"]:
            self.assertEqual(run["guard"], [])


class LedgerAppendTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.repo = make_repo(os.path.join(tmp.name, "repo"))
        self.path = os.path.join(self.repo, ".crosscheck", "ledger.jsonl")

    def rows(self):
        with open(self.path, encoding="utf-8") as fh:
            return [json.loads(line) for line in fh.read().splitlines()]

    def test_cli_accepts_guard_kind_and_redacts_it(self):
        secret = "Bearer abcdef0123456789abcdef"
        code, out = call("ledger-append", dict(
            ev("guard", step="build", round=1, decision="blocked", rule="sign-in access",
               command="curl -H 'Authorization: " + secret + "' x " + "y" * 600), repo=self.repo))
        self.assertEqual((code, out), (0, {"ok": True}))
        row = self.rows()[0]
        self.assertEqual(row["kind"], "guard")
        self.assertNotIn("abcdef0123456789", row["command"])
        self.assertLessEqual(len(row["command"]), ledger.SHORT_LIMIT)
        self.assertEqual((row["decision"], row["rule"], row["step"]), ("blocked", "sign-in access", "build"))

    def test_cli_rejects_a_guard_event_with_a_bad_decision(self):
        code, out = call("ledger-append", dict(ev("guard", step="build", decision="x"), repo=self.repo))
        self.assertEqual((code, out["error"]), (1, "bad_input"))
        self.assertFalse(os.path.exists(self.path))

    def test_cli_stores_gate_diff_fields_and_label(self):
        call("ledger-append", dict(ev("run_started", label="take 4 token=abcdefghijklmnopqrstuvwxyz"),
                                   repo=self.repo))
        call("ledger-append", dict(step("gate", diff_files=3, lines_added=20, lines_removed=5),
                                   repo=self.repo))
        rows = self.rows()
        self.assertNotIn("abcdefghijklmnopqrstuvwxyz", rows[0]["label"])
        self.assertEqual((rows[1]["diff_files"], rows[1]["lines_added"], rows[1]["lines_removed"]),
                         (3, 20, 5))

    def test_diff_numbers_must_be_non_negative_whole_numbers(self):
        row = ledger._clean(step("gate", diff_files=-1, lines_added="9", lines_removed=2.5))
        self.assertIsNone(row["diff_files"])
        self.assertIsNone(row["lines_added"])
        self.assertIsNone(row["lines_removed"])

    def test_run_finished_stores_credits(self):
        call("ledger-append", dict(ev("run_finished", outcome="approved", credits=1.25), repo=self.repo))
        self.assertEqual(self.rows()[0]["credits"], 1.25)

    def test_old_lines_without_new_fields_still_fold(self):
        old = [ev("run_started", spec="s", task_title="T", branch="b", reviewer="codex",
                  check_command="c"), step("build"), step("gate", exit_code=0),
               ev("run_finished", outcome="approved")]
        for row in old:
            ledger.append(self.path, row, now=NOW)
        events, skipped = ledger.read_events(self.path)
        run = ledger.fold(events, skipped)["runs"][0]
        self.assertEqual(skipped, 0)
        self.assertEqual((run["state"], run["tone"]), ("approved", "green"))
        self.assertIsNone(run["diff"])
        self.assertEqual(run["guard"], [])
        self.assertIsNone(run["label"])


class WorkflowEventTests(unittest.TestCase):
    def test_gate_step_records_diff_numbers(self):
        diff = ("diff --git a/a.py b/a.py\n--- a/a.py\n+++ b/a.py\n@@ -1,2 +1,3 @@\n x\n-old\n-- dashes\n"
                "+new\n+more\ndiff --git a/b.py b/b.py\nnew file mode 100644\n--- /dev/null\n+++ b/b.py\n"
                "@@ -0,0 +1,1 @@\n+one\n")
        gate = dict(GATE_OK, diff=diff)
        s = Scenario(gates=[gate]).run()
        rec = s.steps("gate")[0]
        self.assertEqual((rec["diff_files"], rec["lines_added"], rec["lines_removed"]), (2, 3, 2))

    def test_empty_diff_records_zeros(self):
        s = Scenario(gates=[dict(GATE_OK, diff="")]).run()
        rec = s.steps("gate")[0]
        self.assertEqual((rec["diff_files"], rec["lines_added"], rec["lines_removed"]), (0, 0, 0))

    def test_a_reported_guard_denial_appends_one_guard_event(self):
        text = "built it\nGUARD DENIED: git write | git commit -m wip\nGUARD DENIED: sign-in access | cat x"
        s = Scenario(builds=[text]).run()
        guards = [e for e in s.events if e["kind"] == "guard"]
        self.assertEqual(len(guards), 2)
        self.assertEqual((guards[0]["step"], guards[0]["decision"], guards[0]["rule"],
                          guards[0]["command"]), ("build", "blocked", "git write", "git commit -m wip"))
        self.assertEqual(guards[1]["rule"], "sign-in access")
        self.assertTrue(all(ledger._clean(dict(g)) is not None for g in guards))

    def test_no_report_means_no_guard_event(self):
        s = Scenario().run()
        self.assertEqual([e for e in s.events if e["kind"] == "guard"], [])

    def test_the_worker_prompts_ask_for_the_denial_line(self):
        ns = load_namespace()
        self.assertIn("GUARD DENIED:", ns["build_prompt"](NEXT_TASK["task"]))
        self.assertIn("GUARD DENIED:", ns["fix_prompt"](NEXT_TASK["task"], GATE_OK, ""))

    def test_conductor_prompt_mentions_guard_events(self):
        with open(os.path.join(ROOT, "agents", "crosscheck-conductor.json"), encoding="utf-8") as fh:
            prompt = json.load(fh)["prompt"]
        self.assertIn("kind guard", prompt)


def hex_to_rgb(value):
    return tuple(int(value[i:i + 2], 16) / 255 for i in (1, 3, 5))


def luminance(value):
    parts = []
    for c in hex_to_rgb(value):
        parts.append(c / 12.92 if c <= 0.03928 else ((c + 0.055) / 1.055) ** 2.4)
    return 0.2126 * parts[0] + 0.7152 * parts[1] + 0.0722 * parts[2]


def contrast(a, b):
    hi, lo = sorted((luminance(a), luminance(b)), reverse=True)
    return (hi + 0.05) / (lo + 0.05)


class PageTextTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        with open(os.path.join(ROOT, "ui", "index.mjs"), encoding="utf-8") as fh:
            cls.text = fh.read()
        marker = "@media (prefers-color-scheme: dark)"
        head, _, tail = cls.text.partition(marker)
        cls.light = dict(re.findall(r"--cc-([a-z-]+):(#[0-9a-fA-F]{6})", head))
        cls.dark = dict(re.findall(r"--cc-([a-z-]+):(#[0-9a-fA-F]{6})", tail.split("}}", 1)[0]))

    def test_default_export_and_createelement_from_react(self):
        self.assertIn("export default function", self.text)
        self.assertRegex(self.text, r'import \{[^}]*createElement as h[^}]*\} from "react"')

    def test_no_raw_html_and_no_imports_beyond_react(self):
        self.assertNotIn("innerHTML", self.text)
        self.assertNotIn("dangerouslySetInnerHTML", self.text)
        self.assertEqual(re.findall(r'^import .* from "([^"]+)"', self.text, re.M), ["react"])

    def test_card_header_is_a_button_with_aria_expanded(self):
        self.assertIn('"aria-expanded"', self.text)
        self.assertIn('"aria-controls"', self.text)
        self.assertIn('h("button"', self.text)

    def test_both_color_schemes_and_accent_defined_once(self):
        self.assertIn("prefers-color-scheme: dark", self.text)
        self.assertIn("color-scheme:light dark", self.text)
        self.assertEqual(self.text.count("#7c3aed"), 1)
        self.assertEqual(self.text.count("--cc-accent:"), 2)  # light once, dark once

    def test_branding_and_empty_state(self):
        self.assertIn('"Crosscheck"', self.text)
        self.assertIn("for Kiro Crew", self.text)
        self.assertIn("No runs yet.", self.text)
        self.assertIn("none recorded", self.text)
        self.assertIn("credits not recorded", self.text)

    def test_no_dash_characters_and_no_remote_assets(self):
        self.assertNotIn("\u2014", self.text)
        self.assertNotIn("\u2013", self.text)
        self.assertNotIn("http://", self.text)
        self.assertNotIn("https://", self.text)
        self.assertNotIn("url(", self.text)
        self.assertNotIn("@import", self.text)

    def test_palettes_have_the_same_names(self):
        self.assertTrue(self.dark)
        self.assertEqual(set(self.light), set(self.dark))

    def test_text_contrast_is_at_least_aa_in_both_schemes(self):
        pairs = [("fg", "bg"), ("fg", "card"), ("muted", "bg"), ("muted", "card"), ("accent", "bg"),
                 ("accent", "card"), ("pre-fg", "pre-bg"), ("red-text", "bg"), ("red-text", "card")]
        for tone in ("green", "amber", "red", "neutral"):
            pairs.append(("chip-%s-fg" % tone, "chip-%s-bg" % tone))
        for name, palette in (("light", self.light), ("dark", self.dark)):
            for fg, bg in pairs:
                self.assertIn(fg, palette, name)
                self.assertIn(bg, palette, name)
                self.assertGreaterEqual(contrast(palette[fg], palette[bg]), 4.5, "%s %s on %s" % (name, fg, bg))


if __name__ == "__main__":
    unittest.main()
