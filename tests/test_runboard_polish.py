"""IAC-738: run board polish (Requirement 16). Fold and backend checks, and the page's pure functions run
with node when it exists. The visual render is not tested here."""
import json
import os
import re
import shutil
import subprocess
import tempfile
import unittest

from crosscheck import backend, ledger

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
PAGE = os.path.join(ROOT, "ui", "index.mjs")
FIXTURES = os.path.join(HERE, "fixtures")
NODE = shutil.which("node")


def read_fixture(name):
    return ledger.read_events(os.path.join(FIXTURES, name))[0]


def fold_events(events):
    return ledger.fold(events)["runs"]


def decision(run_id, action, finding_id=None):
    row = {"schema": 1, "kind": "decision", "run_id": run_id, "task_id": "1", "action": action,
           "at": "2026-12-04T15:00:00Z"}
    if finding_id:
        row["finding_id"] = finding_id
    return row


def by_id(runs, run_id):
    return next(r for r in runs if r["run_id"] == run_id)


def polish_runs():
    t1, t2, t4 = (read_fixture(n) for n in ("ledger_take1.jsonl", "ledger_take2.jsonl", "ledger_take4.jsonl"))
    out = {
        "t1": by_id(fold_events(t1), "run-12-1-e2e"),
        "t1q": by_id(fold_events(t1 + [decision("run-12-1-e2e", "give_to_kiro", "2.1")]), "run-12-1-e2e"),
        "t2": by_id(fold_events(t2), "run-12-1-e2e-take2"),
        "t4": by_id(fold_events(t4), "run-take4"),
        "t4approved": by_id(fold_events(t4 + [decision("run-take4", "approve")]), "run-take4"),
        "t2approved": by_id(fold_events(t2 + [decision("run-12-1-e2e-take2", "approve")]),
                            "run-12-1-e2e-take2"),
    }
    out["t4"]["repo_root"] = "/work/sample"
    return out


class PolishFoldTests(unittest.TestCase):
    """Items 1, 2 and 4 on the fold and the backend."""

    def test_item1_approval_unavailable_after_a_pass_is_ready_for_approval(self):
        run = polish_runs()["t4"]
        self.assertEqual(run["state"], "awaiting approval")
        self.assertEqual(run["outcome"], "needs_human")  # the ledger's words are kept
        self.assertEqual(run["reason"], "approval_unavailable")

    def test_item1_a_failed_review_stays_needs_human(self):
        self.assertEqual(polish_runs()["t1"]["state"], "needs_human")
        events = [dict(e) for e in read_fixture("ledger_take4.jsonl")]
        for e in events:
            if e.get("verdict") == "PASS":
                e["verdict"], e["findings"] = "NEEDS_CHANGES", "- [P2] src/a.py:1: still wrong"
        self.assertEqual(fold_events(events)[0]["state"], "needs_human")

    def test_item1_another_reason_stays_needs_human(self):
        events = [dict(e) for e in read_fixture("ledger_take4.jsonl")]
        for e in events:
            if e["kind"] == "run_finished":
                e["reason"] = "app_dir_required"
        self.assertEqual(fold_events(events)[0]["state"], "needs_human")

    def test_item1_a_decision_changes_the_ready_run_and_the_fold_writes_nothing(self):
        self.assertEqual(polish_runs()["t4approved"]["state"], "approved")
        before = read_fixture("ledger_take4.jsonl")
        fold_events(before)
        self.assertEqual(before, read_fixture("ledger_take4.jsonl"))

    def test_item1_the_decision_route_accepts_approve_for_the_ready_run_once(self):
        tmp = os.path.realpath(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, tmp, True)
        path = os.path.join(tmp, ".crosscheck", "ledger.jsonl")
        for e in read_fixture("ledger_take4.jsonl"):
            ledger.append(path, e)
        body = json.dumps({"run_id": "run-take4", "action": "approve"}).encode()
        self.assertEqual(backend.decide(body, path)[0], 200)
        self.assertEqual(backend.decide(body, path)[0], 409)

    def test_item2_the_backend_adds_repo_root_from_the_ledger_folder(self):
        tmp = os.path.realpath(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, tmp, True)
        path = os.path.join(tmp, "repo", ".crosscheck", "ledger.jsonl")
        other = os.path.join(tmp, "elsewhere", "ledger.jsonl")
        for e in read_fixture("ledger_take4.jsonl"):
            ledger.append(path, e)
        for e in read_fixture("ledger_take2.jsonl"):
            ledger.append(other, e)
        status, payload, _ = backend.handle("GET", "/api/ledger", {}, b"", [path, other],
                                            lambda *a: True)
        self.assertEqual(status, 200)
        roots = {r["run_id"]: r["repo_root"] for r in payload["runs"]}
        self.assertEqual(roots, {"run-take4": os.path.join(tmp, "repo"), "run-12-1-e2e-take2": None})

    def test_item2_the_ledger_text_stays_verbatim(self):
        finding = polish_runs()["t4"]["findings"][0]
        self.assertIn("/work/sample/src/wordfreq.py:17", finding["text"])
        self.assertEqual(finding["file_line"], "/work/sample/src/wordfreq.py:17")

    def test_item4_take1_findings_are_open_until_a_give_to_kiro_decision(self):
        runs = polish_runs()
        last = [f for f in runs["t1"]["findings"] if f["round"] == 2][0]
        self.assertTrue(last["open"] and not last["queued"])
        queued = [f for f in runs["t1q"]["findings"] if f["round"] == 2][0]
        self.assertTrue(queued["queued"])
        self.assertEqual(queued["queued_round"], 3)


@unittest.skipUnless(NODE, "node is not installed here, so the page's pure functions were not run")
class PolishPageTests(unittest.TestCase):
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
        cls.runs_path = os.path.join(cls.tmp, "runs.json")
        with open(cls.runs_path, "w") as fh:
            json.dump(polish_runs(), fh)
        with open(PAGE, encoding="utf-8") as fh:
            cls.text = fh.read()

    def run_js(self, body):
        script = os.path.join(self.tmp, "t.mjs")
        with open(script, "w") as fh:
            fh.write('import * as page from "./page.mjs";\nimport fs from "node:fs";\n'
                     'const R = JSON.parse(fs.readFileSync(process.argv[2], "utf8"));\n'
                     "const out = (() => {" + body + "})();\nconsole.log(JSON.stringify(out));\n")
        done = subprocess.run([NODE, script, self.runs_path], capture_output=True, text=True, timeout=60,
                              cwd=self.tmp)
        self.assertEqual(done.returncode, 0, done.stderr)
        return json.loads(done.stdout)

    # item 1
    def test_item1_take4_reads_like_take2(self):
        got = self.run_js("""return { badge: page.badgeFor(R.t4).text, sentence: page.verdictSentence(R.t4),
          sentence2: page.verdictSentence(R.t2), ready: page.isReady(R.t4),
          cells: page.trackCells(R.t4).map((c) => c.name + ":" + c.value) };""")
        self.assertEqual(got["badge"], "Ready for approval")
        self.assertEqual(got["sentence"], got["sentence2"])
        self.assertTrue(got["ready"])
        self.assertEqual(got["cells"][3], "Approval:Waiting for you")

    def test_item1_the_wording_follows_the_outcome_reason(self):
        got = self.run_js("""return [page.verdictSentence(R.t1),
          page.verdictSentence({ state: "needs_human", outcome: "needs_human", reason: "app_dir_required", verdict: null }),
          page.badgeFor(R.t1).text, page.filterRuns([R.t1, R.t4], "human").map((r) => r.run_id)];""")
        self.assertEqual(got[0], "The review still found problems after the one fix round. A person has to decide.")
        self.assertEqual(got[1], "The run stopped (app dir required). A person has to decide.")
        self.assertEqual(got[2], "Needs a human")
        self.assertEqual(got[3], ["run-12-1-e2e"])

    # item 2
    def test_item2_paths_are_shown_relative_to_the_repo(self):
        got = self.run_js("""const f = R.t4.findings[0];
          return [page.relPaths(f.file_line, R.t4.repo_root), page.relPaths(f.text, R.t4.repo_root),
            page.relPaths("a [x.py:1](/work/sample/x.py:1) and /work/sample2/y.py:2 and /other/work/sample/z.py:3", "/work/sample/"),
            page.relPaths("/work/sample/a.py:1", null), page.relPaths("/work/sample/a.py:1", "")];""")
        self.assertEqual(got[0], "src/wordfreq.py:17")
        self.assertEqual(got[1], "[P2] `src/wordfreq.py:17`: `isdecimal()` excludes digits like `x`, "
                                 "breaking requirement 1.2.")
        self.assertEqual(got[2], "a [x.py:1](x.py:1) and /work/sample2/y.py:2 and /other/work/sample/z.py:3")
        self.assertEqual(got[3:], ["/work/sample/a.py:1", "/work/sample/a.py:1"])

    # item 3
    def test_item3_take4_draws_the_arc_with_the_count_from_the_data(self):
        got = self.run_js("""return { t4: page.sentBack(R.t4), t1: page.sentBack(R.t1), t2: page.sentBack(R.t2),
          nodes: page.loopNodes(R.t4), plural: [page.plural(1, "finding", "findings"), page.plural(2, "finding", "findings")] };""")
        self.assertEqual((got["t4"], got["t1"], got["t2"]), (1, 2, 0))
        self.assertEqual(got["nodes"], ["Build", "Gate", "Codex", "Fix + Gate", "Codex", "Approval"])
        self.assertEqual(got["plural"], ["1 finding", "2 findings"])

    # item 4
    def test_item4_open_findings_of_a_stopped_run_are_not_sent(self):
        got = self.run_js("""const last = (r) => r.findings.filter((f) => f.round === 2)[0];
          return [page.findingState(last(R.t1), 2), page.findingState(last(R.t1q), 2),
                  page.findingState(R.t1.findings[0], 2)];""")
        self.assertEqual(got, ["not sent, run stopped at round 2", "queued for Kiro", "fixed"])

    def test_item4_the_queued_button_text_stays_for_a_real_decision(self):
        self.assertIn('"Queued for Kiro, round "', self.text)
        self.assertIn("finding.queued", self.text)

    # item 5
    def test_item5_plurals_in_every_count_label(self):
        self.assertIn('count === 1 ? " finding verbatim" : " findings verbatim"', self.text)
        self.assertIn('plural(overhead.length, "command step", "command steps")', self.text)
        got = self.run_js("return [page.plural(1, 'ledger line', 'ledger lines'), "
                          "page.plural(3, 'ledger line', 'ledger lines')];")
        self.assertEqual(got, ["1 ledger line", "3 ledger lines"])

    def test_item5_rounds_are_numbered_like_the_other_runs(self):
        got = self.run_js("""const show = (r) => r.steps.filter((s) => s.step !== "overhead")
            .map((s) => s.step + ":" + page.displayRound(s, r.steps));
          return [show(R.t4), show(R.t1)];""")
        self.assertEqual(got[0], ["build:1", "gate:1", "review:1", "fix:2", "gate:2", "review:2"])
        self.assertEqual(got[1], ["build:1", "gate:1", "review:1", "fix:2", "gate:2", "review:2"])
        self.assertNotIn('"Fix round"', self.text)

    def test_item5_credits_not_recorded_shows_once_per_run(self):
        got = self.run_js("return [R.t4.steps.map(page.stepCreditsText), page.stepCreditsText({ credits: 1.5 })];")
        self.assertEqual(set(got[0]), {None})
        self.assertEqual(got[1], "1.5 Kiro credits")
        self.assertEqual(len(re.findall(r"creditsText\(run\.credits\)", self.text)), 1)

    def test_item5_the_credits_tile_reads_honestly(self):
        got = self.run_js("return [page.creditsTile([R.t1, R.t4]), page.creditsTile([{ credits: 2 }, { credits: 4 }])];")
        self.assertEqual(got[0], {"value": None, "label": "Kiro credits: not recorded"})
        self.assertEqual(got[1], {"value": "3", "label": "Kiro credits per run, avg"})

    # item 6
    def test_item6_the_approval_count_is_the_number_of_ready_cards(self):
        got = self.run_js("""const runs = [R.t1, R.t2, R.t4];
          return { tile: page.tileCounts(runs).approval, cards: runs.filter(page.isReady).length,
            shown: page.filterRuns(runs, "approval").map((r) => r.run_id),
            afterApprove: page.tileCounts([R.t1, R.t2approved, R.t4]).approval,
            both: page.tileCounts([R.t1, R.t2approved, R.t4approved]).approval };""")
        self.assertEqual(got["tile"], 2)
        self.assertEqual(got["cards"], 2)
        self.assertEqual(got["shown"], ["run-12-1-e2e-take2", "run-take4"])
        self.assertEqual(got["afterApprove"], 1)
        self.assertEqual(got["both"], 0)

    def test_item6_the_page_uses_one_test_for_tile_badge_and_bar(self):
        self.assertIn("const waiting = isReady(run);", self.text)
        self.assertIn("all.filter(isReady)", self.text)

    def test_item6_the_state_follows_the_ledger_on_each_fold(self):
        events = read_fixture("ledger_take2.jsonl")
        self.assertEqual(fold_events(events)[0]["state"], "awaiting approval")
        self.assertEqual(fold_events(events + [decision("run-12-1-e2e-take2", "approve")])[0]["state"], "approved")
        self.assertEqual(fold_events(events)[0]["state"], "awaiting approval")


class PolishTextTests(unittest.TestCase):
    def test_no_dash_characters_in_the_page_or_the_fixture(self):
        for path in (PAGE, os.path.join(FIXTURES, "ledger_take4.jsonl")):
            with open(path, encoding="utf-8") as fh:
                text = fh.read()
            self.assertNotIn("\u2014", text)
            self.assertNotIn("\u2013", text)


if __name__ == "__main__":
    unittest.main()
