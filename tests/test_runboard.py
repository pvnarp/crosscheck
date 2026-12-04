"""IAC-736: the run board page. Page text checks, and the pure functions run with node when it exists.

Requirements 15.1, 15.6, 15.8 and 15.14. The visual render is not tested here (task 15.9 checks it live)."""
import json
import os
import re
import shutil
import subprocess
import tempfile
import unittest

from crosscheck import ledger

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
PAGE = os.path.join(ROOT, "ui", "index.mjs")
FIXTURES = os.path.join(HERE, "fixtures")
NODE = shutil.which("node")

TOKENS = ("#111216", "#181a20", "#1f222a", "#2a2d36", "#e9e9ee", "#9a9caa", "#6d7080", "#a78bfa",
          "#4ade80", "#f5a524", "#f87171")


def folded_fixture_runs():
    events = []
    for name in ("ledger_take1.jsonl", "ledger_take2.jsonl"):
        events += ledger.read_events(os.path.join(FIXTURES, name))[0]
    return ledger.fold(events)["runs"]


class PageTextTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        with open(PAGE, encoding="utf-8") as fh:
            cls.text = fh.read()

    def test_header_text(self):
        self.assertIn("for Kiro Crew", self.text)
        self.assertIn("Kiro builds. Your tests gate it. A second model checks the diff. "
                      "Nothing ships until you approve.", self.text)

    def test_tile_labels_and_aria_pressed(self):
        for label in ("all runs", "needs your approval", "sent back to a human", "Kiro credits per run, avg"):
            self.assertIn(label, self.text)
        self.assertIn('"aria-pressed"', self.text)

    def test_visible_labels(self):
        for label in ("See the change before you approve", "Send back to Kiro", "Approve",
                      "You're the last step. Approving marks the task done.",
                      "Give this to Kiro as one more round", "Queued for Kiro, round ",
                      "How the loop ran, and ", "findings verbatim", "No runs yet.",
                      "Guard held. Kiro tried ", "before it ran.", "sent back to Kiro",
                      "Ready for approval", "Needs a human", "Reviewing", "Back to Kiro", "Approved"):
            self.assertIn(label, self.text)

    def test_mock_v3_tokens(self):
        for token in TOKENS:
            self.assertIn(token, self.text)

    def test_reduced_motion_and_phone_rules(self):
        self.assertIn("@media (prefers-reduced-motion: no-preference)", self.text)
        self.assertIn("@media (max-width:600px)", self.text)
        pulse = self.text.index("@keyframes cc-pulse")
        self.assertGreater(pulse, self.text.index("prefers-reduced-motion"))

    def test_posts_the_decision_route_and_nothing_remote(self):
        self.assertIn('"/api/decision"', self.text)
        self.assertIn('method: "POST"', self.text)
        self.assertEqual(len(re.findall(r"fetch\(", self.text)), 2)
        for bad in ("http://", "https://", "url(", "@import", "@font-face", "font-family:url", ".woff"):
            self.assertNotIn(bad, self.text)
        self.assertNotIn("innerHTML", self.text)

    def test_only_react_is_imported_and_the_default_export_is_the_component(self):
        self.assertEqual(re.findall(r'^import .* from "([^"]+)"', self.text, re.M), ["react"])
        self.assertIn("export default function", self.text)

    def test_the_pure_functions_are_exported_by_name(self):
        for name in ("filterRuns", "tileCounts", "disclosureLabel", "runName", "decisionBody"):
            self.assertRegex(self.text, r"export function %s\(" % name)

    def test_no_dash_characters(self):
        self.assertNotIn("\u2014", self.text)
        self.assertNotIn("\u2013", self.text)


@unittest.skipUnless(NODE, "node is not installed here, so the page's pure functions were not run")
class PureFunctionTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.mkdtemp()
        cls.addClassCleanup(shutil.rmtree, cls.tmp, True)
        react = os.path.join(cls.tmp, "node_modules", "react")
        os.makedirs(react)
        with open(os.path.join(react, "package.json"), "w") as fh:
            fh.write('{"name":"react","type":"module","main":"index.js"}')
        with open(os.path.join(react, "index.js"), "w") as fh:
            fh.write("export const createElement=()=>null;export const useState=(v)=>[v,()=>{}];"
                     "export const useEffect=()=>{};export const useCallback=(f)=>f;")
        shutil.copy(PAGE, os.path.join(cls.tmp, "page.mjs"))
        runs = os.path.join(cls.tmp, "runs.json")
        with open(runs, "w") as fh:
            json.dump(folded_fixture_runs(), fh)
        cls.runs_path = runs

    def run_js(self, body):
        script = os.path.join(self.tmp, "t.mjs")
        with open(script, "w") as fh:
            fh.write('import * as page from "./page.mjs";\nimport fs from "node:fs";\n'
                     'const runs = JSON.parse(fs.readFileSync(process.argv[2], "utf8"));\n'
                     "const out = (() => {" + body + "})();\nconsole.log(JSON.stringify(out));\n")
        done = subprocess.run([NODE, script, self.runs_path], capture_output=True, text=True, timeout=60,
                              cwd=self.tmp)
        self.assertEqual(done.returncode, 0, done.stderr)
        return json.loads(done.stdout)

    def test_module_loads_and_default_export_is_a_function(self):
        self.assertEqual(self.run_js("return typeof page.default;"), "function")

    def test_filter_runs(self):
        got = self.run_js("""
          const names = (t) => page.filterRuns(runs, t).map((r) => r.run_id);
          return { all: names("all"), approval: names("approval"), human: names("human"),
                   odd: names("zzz"), none: page.filterRuns(null, "all"), counts: page.tileCounts(runs) };""")
        self.assertEqual(got["all"], ["run-12-1-e2e", "run-12-1-e2e-take2"])
        self.assertEqual(got["approval"], ["run-12-1-e2e-take2"])
        self.assertEqual(got["human"], ["run-12-1-e2e"])
        self.assertEqual(got["odd"], got["all"])
        self.assertEqual(got["none"], [])
        self.assertEqual(got["counts"], {"all": 2, "approval": 1, "human": 1})

    def test_disclosure_label(self):
        self.assertEqual(self.run_js('return [page.disclosureLabel(false), page.disclosureLabel(true)];'),
                         ["Show", "Hide"])

    def test_run_name(self):
        got = self.run_js("""return [page.runName({label: "take 3", run_id: "x"}), page.runName({label: "Take 12", run_id: "x"}),
          page.runName({label: "odd label", run_id: "run-9"}), page.runName({run_id: "run-9"})];""")
        self.assertEqual(got, ["Take 3", "Take 12", "run-9", "run-9"])

    def test_decision_body(self):
        got = self.run_js("""return [page.decisionBody("r1", "approve", "1.1"), page.decisionBody("r1", "send_back"),
          page.decisionBody("r1", "give_to_kiro", "2.1")];""")
        self.assertEqual(got, [{"run_id": "r1", "action": "approve"}, {"run_id": "r1", "action": "send_back"},
                               {"run_id": "r1", "action": "give_to_kiro", "finding_id": "2.1"}])

    def test_the_loop_picture_uses_the_real_steps_of_the_stopped_run(self):
        got = self.run_js("return [page.loopNodes(runs[0]), page.loopNodes(runs[1])];")
        self.assertEqual(got[0], ["Build", "Gate", "Codex", "Fix + Gate", "Codex", "Stopped"])
        self.assertNotIn("Stopped", got[1])

    def test_track_has_four_cells_and_outcome_replaces_approval_when_stopped(self):
        got = self.run_js("return [page.trackCells(runs[0]).map((c) => c.name), page.trackCells(runs[1]).map((c) => c.name),"
                          " page.trackCells(runs[1])[3].value];")
        self.assertEqual(got[0], ["Build", "Gate", "Review", "Outcome"])
        self.assertEqual(got[1], ["Build", "Gate", "Review", "Approval"])
        self.assertEqual(got[2], "Waiting for you")

    def test_badges(self):
        got = self.run_js("return runs.map((r) => page.badgeFor(r).text);")
        self.assertEqual(got, ["Needs a human", "Ready for approval"])

    def test_newest_guard_is_null_without_guard_events_and_picks_the_latest_blocked(self):
        got = self.run_js("""
          const g = (decision, ts, command) => ({ decision, ts, command });
          return [page.newestGuard(runs), page.newestGuard([{ guard: [g("blocked", "2026-01-01T10:00:00Z", "a"),
            g("allowed", "2026-01-01T12:00:00Z", "b")] }, { guard: [g("blocked", "2026-01-01T11:00:00Z", "c")] }]).command];""")
        self.assertEqual(got, [None, "c"])


if __name__ == "__main__":
    unittest.main()
