import os
import shutil
import subprocess
import tempfile
import unittest

SCRIPT = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "local-ci", "app-test.sh")

PASSING = "import unittest\n\n\nclass T(unittest.TestCase):\n    def test_ok(self):\n        self.assertTrue(True)\n"
FAILING = "import unittest\n\n\nclass T(unittest.TestCase):\n    def test_bad(self):\n        self.assertTrue(False)\n"


class AppTestScriptTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.tmp, True)
        os.makedirs(os.path.join(self.tmp, "local-ci"))
        shutil.copy(SCRIPT, os.path.join(self.tmp, "local-ci", "app-test.sh"))

    def add_test(self, body):
        tests = os.path.join(self.tmp, "tests")
        os.makedirs(tests, exist_ok=True)
        open(os.path.join(tests, "__init__.py"), "w").close()
        with open(os.path.join(tests, "test_sample.py"), "w") as fh:
            fh.write(body)

    def run_script(self):
        return subprocess.run(["bash", os.path.join(self.tmp, "local-ci", "app-test.sh")],
                              cwd=tempfile.gettempdir(), capture_output=True, text=True, timeout=120)

    def test_failing_test_exits_non_zero(self):
        self.add_test(FAILING)
        self.assertNotEqual(self.run_script().returncode, 0)

    def test_no_tests_exits_non_zero(self):
        self.assertNotEqual(self.run_script().returncode, 0)

    def test_passing_test_exits_zero(self):
        self.add_test(PASSING)
        result = self.run_script()
        self.assertEqual(result.returncode, 0, result.stderr)


if __name__ == "__main__":
    unittest.main()
