import os
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


class SmokeTest(unittest.TestCase):
    def test_module_file_exists(self):
        self.assertTrue(os.path.isfile(os.path.join(ROOT, "src", "wordfreq.py")))

    def test_module_imports_and_has_docstring(self):
        from src import wordfreq

        self.assertTrue(wordfreq.__doc__ and wordfreq.__doc__.strip())


if __name__ == "__main__":
    unittest.main()
