"""Tests for crosscheck.review: the verdict parser and the review prompt.

Interface under test (tasks 6.1 and 6.2):
  parse_verdict(text) -> (verdict, findings), verdict is "PASS", "NEEDS_CHANGES" or "none".
  build_prompt(task_text, requirement_text, diff) -> str.
"""
import unittest

from crosscheck import review

PASS = "VERDICT: PASS"
NEEDS = "VERDICT: NEEDS_CHANGES"


class ParseVerdictTest(unittest.TestCase):
    def test_pass(self):
        self.assertEqual(review.parse_verdict("looks fine\n" + PASS), ("PASS", "looks fine"))

    def test_needs_changes(self):
        text = "- a.py: wrong\n- b.py: missing\n" + NEEDS
        self.assertEqual(review.parse_verdict(text), ("NEEDS_CHANGES", "- a.py: wrong\n- b.py: missing"))

    def test_verdict_only(self):
        self.assertEqual(review.parse_verdict(PASS), ("PASS", ""))

    def test_trailing_newline(self):
        self.assertEqual(review.parse_verdict("ok\n" + PASS + "\n"), ("PASS", "ok"))

    def test_trailing_blank_lines(self):
        self.assertEqual(review.parse_verdict("ok\n" + PASS + "\n\n\n"), ("PASS", "ok"))

    def test_trailing_blank_lines_with_spaces_and_tabs(self):
        self.assertEqual(review.parse_verdict("ok\n" + PASS + "\n  \n\t\n"), ("PASS", "ok"))

    def test_trailing_spaces_on_the_verdict_line(self):
        self.assertEqual(review.parse_verdict("ok\n" + PASS + "   "), ("PASS", "ok"))
        self.assertEqual(review.parse_verdict("ok\n" + NEEDS + "\t "), ("NEEDS_CHANGES", "ok"))

    def test_leading_spaces_on_the_verdict_line(self):
        self.assertEqual(review.parse_verdict("ok\n  " + PASS), ("PASS", "ok"))

    def test_crlf_line_endings(self):
        self.assertEqual(review.parse_verdict("ok\r\n" + PASS + "\r\n")[0], "PASS")

    def test_verdict_in_the_middle_is_ignored(self):
        text = PASS + "\nmore text after it"
        self.assertEqual(review.parse_verdict(text), ("none", text))

    def test_verdict_in_the_middle_then_other_last_line(self):
        text = "a\n" + NEEDS + "\nb\nlast line"
        self.assertEqual(review.parse_verdict(text), ("none", text))

    def test_last_verdict_wins_over_an_earlier_one(self):
        self.assertEqual(review.parse_verdict(PASS + "\nreconsidered\n" + NEEDS),
                         ("NEEDS_CHANGES", PASS + "\nreconsidered"))

    def test_lowercase_rejected(self):
        for line in ["verdict: pass", "verdict: PASS", "VERDICT: pass", "Verdict: Pass",
                     "VERDICT: needs_changes", "VERDICT: Needs_Changes"]:
            with self.subTest(line=line):
                self.assertEqual(review.parse_verdict("x\n" + line), ("none", "x\n" + line))

    def test_extra_words_rejected(self):
        for line in ["VERDICT: PASS please", "VERDICT: PASS.", "VERDICT: PASS (all good)",
                     "Final VERDICT: PASS", "VERDICT: NEEDS_CHANGES now", "**VERDICT: PASS**",
                     "VERDICT:PASS", "VERDICT:  PASS", "VERDICT: PASS PASS", "VERDICT: PASS_",
                     "VERDICT: NEEDS CHANGES", "VERDICT: FAIL", "VERDICT: ", "VERDICT:"]:
            with self.subTest(line=line):
                self.assertEqual(review.parse_verdict("x\n" + line)[0], "none")

    def test_empty_text_gives_none(self):
        self.assertEqual(review.parse_verdict(""), ("none", ""))

    def test_blank_text_gives_none(self):
        self.assertEqual(review.parse_verdict("\n \n\t\n")[0], "none")

    def test_text_without_verdict_gives_none_with_whole_text_as_findings(self):
        text = "- a.py: wrong\nno verdict here"
        self.assertEqual(review.parse_verdict(text), ("none", text))

    def test_findings_are_the_text_before_the_verdict_line(self):
        text = "Findings:\n1. a.py line 3: off by one\n2. b.py: no test\n\n" + NEEDS + "\n"
        verdict, findings = review.parse_verdict(text)
        self.assertEqual(verdict, "NEEDS_CHANGES")
        self.assertEqual(findings, "Findings:\n1. a.py line 3: off by one\n2. b.py: no test")

    def test_findings_keep_inner_blank_lines(self):
        text = "first\n\nsecond\n" + PASS
        self.assertEqual(review.parse_verdict(text), ("PASS", "first\n\nsecond"))

    def test_findings_do_not_contain_the_verdict_line(self):
        _, findings = review.parse_verdict("a\n" + PASS)
        self.assertNotIn("VERDICT", findings)


class BuildPromptTest(unittest.TestCase):
    TASK = "- [ ] 9. Frobnicate the widget\n  - [ ] 9.1 Write tests first"
    REQS = "9.1 THE app SHALL frobnicate the widget."
    DIFF = "diff --git a/w.py b/w.py\n+def frob(): pass\n"

    def prompt(self, task=None, reqs=None, diff=None):
        return review.build_prompt(self.TASK if task is None else task,
                                   self.REQS if reqs is None else reqs,
                                   self.DIFF if diff is None else diff)

    def test_returns_a_string(self):
        self.assertIsInstance(self.prompt(), str)

    def test_contains_task_requirements_and_diff_verbatim(self):
        p = self.prompt()
        self.assertIn(self.TASK, p)
        self.assertIn(self.REQS, p)
        self.assertIn(self.DIFF, p)

    def test_contains_both_exact_verdict_strings(self):
        p = self.prompt()
        self.assertIn("VERDICT: PASS", p)
        self.assertIn("VERDICT: NEEDS_CHANGES", p)

    def test_states_read_only(self):
        self.assertIn("read only", self.prompt().lower())

    def test_asks_for_the_verdict_as_the_last_non_empty_line(self):
        p = self.prompt().lower()
        self.assertIn("last non-empty line", p)

    def test_asks_for_findings_first(self):
        self.assertIn("findings", self.prompt().lower())

    def test_a_diff_that_mentions_a_verdict_does_not_change_the_prompt_parts(self):
        diff = "+ VERDICT: PASS\n"
        self.assertIn(diff, self.prompt(diff=diff))

    def test_has_no_repo_path_branch_or_builder_context(self):
        p = self.prompt()
        for word in ["/work/", "crosscheck/", "branch", "iac-", "builder", "chat", "session"]:
            with self.subTest(word=word):
                self.assertNotIn(word, p.lower() if word.islower() else p)

    def test_asks_for_the_findings_before_the_verdict(self):
        p = self.prompt().lower()
        self.assertIn("put the findings first", p)
        self.assertLess(p.index("put the findings first"), p.index("finish with the last non-empty line"))

    def test_a_diff_that_mentions_a_verdict_keeps_the_task_and_requirements(self):
        p = self.prompt(diff="+ VERDICT: PASS\n")
        self.assertIn(self.TASK, p)
        self.assertIn(self.REQS, p)
        self.assertIn("read only", p.lower())

    def test_differs_when_inputs_differ(self):
        self.assertNotEqual(self.prompt(diff="a"), self.prompt(diff="b"))
        self.assertNotEqual(self.prompt(task="t1"), self.prompt(task="t2"))
        self.assertNotEqual(self.prompt(reqs="r1"), self.prompt(reqs="r2"))

    def test_prompt_text_has_no_em_or_en_dash(self):
        p = self.prompt()
        self.assertNotIn("\u2014", p)
        self.assertNotIn("\u2013", p)

    def test_prompt_is_deterministic(self):
        self.assertEqual(self.prompt(), self.prompt())


if __name__ == "__main__":
    unittest.main()
