import io
import json
import os
import shutil
import tempfile
import unittest

from crosscheck import cli
from crosscheck import tasks_file

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SAMPLE = os.path.join(ROOT, "examples", "sample")
SPEC = ".kiro/specs/wordfreq"


def run_next_task(repo):
    stdin = io.StringIO(json.dumps({"repo": repo, "spec": SPEC}))
    stdout = io.StringIO()
    code = cli.main(["next-task"], stdin=stdin, stdout=stdout)
    return code, json.loads(stdout.getvalue())


class SampleTest(unittest.TestCase):
    def setUp(self):
        tmp = os.path.realpath(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, tmp, True)
        self.copy = os.path.join(tmp, "sample")
        shutil.copytree(SAMPLE, self.copy)
        os.makedirs(os.path.join(self.copy, ".git"))
        with open(os.path.join(self.copy, ".git", "HEAD"), "w") as fh:
            fh.write("ref: refs/heads/iac-1-wordfreq\n")

    def test_first_task_is_open(self):
        code, out = run_next_task(self.copy)
        self.assertEqual(code, 0)
        self.assertNotIn("error", out)
        self.assertEqual(out["branch"], "iac-1-wordfreq")
        self.assertEqual(out["task"]["id"], "1")
        self.assertTrue(out["task"]["requirement_ids"])
        self.assertTrue(out["task"]["requirement_text"])

    def test_every_cited_requirement_exists(self):
        spec = os.path.join(self.copy, SPEC)
        tasks_text, reqs_text = tasks_file.read_spec(spec)
        tasks = tasks_file.parse_tasks(tasks_text)
        self.assertEqual([t.id for t in tasks], ["1", "2", "3"])
        reqs = tasks_file.parse_requirements(reqs_text)
        self.assertTrue(reqs)
        for task in tasks:
            self.assertTrue(task.requirement_ids, "task %s cites nothing" % task.id)
            tasks_file.requirement_text(reqs, task.requirement_ids)

    def test_spec_has_three_files(self):
        for name in ("requirements.md", "design.md", "tasks.md"):
            self.assertTrue(os.path.isfile(os.path.join(SAMPLE, SPEC, name)), name)

    def test_gitignore_lists_run_files(self):
        with open(os.path.join(SAMPLE, ".gitignore"), encoding="utf-8") as fh:
            lines = [line.strip() for line in fh]
        for entry in (".crosscheck/", ".claude/settings.local.json", "__pycache__/"):
            self.assertIn(entry, lines)

    def test_examples_is_not_a_package(self):
        # Root discover must not import the sample's own tests. It only descends into
        # packages, so neither examples/ nor examples/sample/ may hold an __init__.py.
        # The sample's own tests/ needs one so its own discover finds them.
        for folder in (os.path.join(ROOT, "examples"), SAMPLE, os.path.join(SAMPLE, "src")):
            self.assertFalse(os.path.exists(os.path.join(folder, "__init__.py")), folder)
        self.assertTrue(os.path.isfile(os.path.join(SAMPLE, "tests", "__init__.py")))


if __name__ == "__main__":
    unittest.main()
