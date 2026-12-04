"""IAC-738: path display. The repo root found from a .git folder above a finding's path, and the home
folder shown as ~. Display only: the ledger text is never changed."""
import json
import os
import shutil
import subprocess
import tempfile
import unittest
from unittest import mock

from crosscheck import backend, ledger

HERE = os.path.dirname(os.path.abspath(__file__))
PAGE = os.path.join(os.path.dirname(HERE), "ui", "index.mjs")
NODE = shutil.which("node")


def events_with_findings(run_id, findings):
    base = {"schema": 1, "run_id": run_id, "task_id": "1"}
    return [dict(base, kind="run_started", spec="s", task_title="t", branch="b", reviewer="codex",
                 check_command="c"),
            dict(base, kind="step", step="review", round=1, status="done", verdict="NEEDS_CHANGES",
                 findings=findings),
            dict(base, kind="run_finished", outcome="needs_human")]


class RepoRootFromFindingsTests(unittest.TestCase):
    def setUp(self):
        self.tmp = os.path.realpath(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.tmp, True)

    def roots(self, ledger_path):
        status, payload, _ = backend.handle("GET", "/api/ledger", {}, b"", [ledger_path], lambda *a: True)
        self.assertEqual(status, 200)
        return {r["run_id"]: r["repo_root"] for r in payload["runs"]}

    def write(self, path, events):
        for e in events:
            ledger.append(path, e)

    def test_a_git_folder_above_a_finding_path_gives_the_root(self):
        repo = os.path.join(self.tmp, "sample")
        os.makedirs(os.path.join(repo, "src"))
        os.makedirs(os.path.join(repo, ".git"))
        text = "1. [P2] [src/a.py:16](%s/src/a.py:16): wrong" % repo
        path = os.path.join(self.tmp, "archive", "take1", "ledger.jsonl")
        self.write(path, events_with_findings("r1", text))
        self.assertEqual(self.roots(path), {"r1": repo})

    def test_a_git_file_counts_as_a_git_entry(self):
        repo = os.path.join(self.tmp, "wt")
        os.makedirs(os.path.join(repo, "src"))
        with open(os.path.join(repo, ".git"), "w") as fh:
            fh.write("gitdir: elsewhere\n")
        path = os.path.join(self.tmp, "a", "ledger.jsonl")
        self.write(path, events_with_findings("r1", "- %s/src/a.py:3: bad" % repo))
        self.assertEqual(self.roots(path), {"r1": repo})

    def test_the_crosscheck_folder_rule_comes_first(self):
        repo = os.path.join(self.tmp, "repo")
        other = os.path.join(self.tmp, "other")
        os.makedirs(os.path.join(other, ".git"))
        path = os.path.join(repo, ".crosscheck", "ledger.jsonl")
        self.write(path, events_with_findings("r1", "- %s/src/a.py:3: bad" % other))
        self.assertEqual(self.roots(path), {"r1": repo})

    def test_no_git_folder_or_no_path_gives_none(self):
        # The temp folder holds no .git entry, so the walk finds none below the real filesystem root
        # unless the machine's temp folder sits inside a repo; the path used here does not exist.
        path = os.path.join(self.tmp, "a", "ledger.jsonl")
        self.write(path, events_with_findings("r1", "- no path here: bad"))
        self.assertEqual(self.roots(path), {"r1": None})

    def test_the_ledger_file_is_not_changed(self):
        repo = os.path.join(self.tmp, "sample")
        os.makedirs(os.path.join(repo, ".git"))
        path = os.path.join(self.tmp, "a", "ledger.jsonl")
        self.write(path, events_with_findings("r1", "- %s/src/a.py:3: bad" % repo))
        with open(path, "rb") as fh:
            before = fh.read()
        self.roots(path)
        with open(path, "rb") as fh:
            self.assertEqual(fh.read(), before)

    def test_runs_carry_the_home_folder(self):
        path = os.path.join(self.tmp, "a", "ledger.jsonl")
        self.write(path, events_with_findings("r1", "- bad"))
        with mock.patch.dict(os.environ, {"HOME": "/home/someone"}):
            runs, _ = backend._fold_all([path])
        self.assertEqual(runs[0]["home"], "/home/someone")


@unittest.skipUnless(NODE, "node is not installed here, so the page's pure functions were not run")
class PathDisplayPageTests(unittest.TestCase):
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

    def run_js(self, body):
        script = os.path.join(self.tmp, "t.mjs")
        with open(script, "w") as fh:
            fh.write('import * as page from "./page.mjs";\nconst out = (() => {' + body
                     + "})();\nconsole.log(JSON.stringify(out));\n")
        done = subprocess.run([NODE, script], capture_output=True, text=True, timeout=60, cwd=self.tmp)
        self.assertEqual(done.returncode, 0, done.stderr)
        return json.loads(done.stdout)

    def test_take1_finding_link_reads_repo_relative(self):
        got = self.run_js("""const run = { repo_root: "/Users/me/p/crosscheck/.crosscheck/e2e/sample", home: "/Users/me" };
          return page.tidy("1. [src/wordfreq.py:16](/Users/me/p/crosscheck/.crosscheck/e2e/sample/src/wordfreq.py:16) bad", run);""")
        self.assertEqual(got, "1. [src/wordfreq.py:16](src/wordfreq.py:16) bad")

    def test_the_guard_rule_path_shows_the_home_folder_as_tilde(self):
        got = self.run_js("""const run = { repo_root: null, home: "/Users/me" };
          return [page.tidy('rule deny shell matching "python3 *" in /Users/me/.kiro/settings/permissions.yaml', run),
            page.tidy("see /Users/me2/x and /opt/Users/me/y and /Users/me/", run),
            page.tildePaths("/Users/me/a", null), page.tildePaths("/Users/me/a", ""),
            page.tidy("/Users/me/.kiro/x", { repo_root: "/Users/me", home: "/Users/me" })];""")
        self.assertEqual(got[0], 'rule deny shell matching "python3 *" in ~/.kiro/settings/permissions.yaml')
        self.assertEqual(got[1], "see /Users/me2/x and /opt/Users/me/y and ~/")
        self.assertEqual(got[2:4], ["/Users/me/a", "/Users/me/a"])
        self.assertEqual(got[4], ".kiro/x")


if __name__ == "__main__":
    unittest.main()
