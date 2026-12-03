"""IAC-720 review fix round 3, item 2: each Crosscheck agent carries a preToolUse guard hook.

The owner's decision of 2026-12-02 (evening) put the guard back as per-agent hooks that run the installed copy
with explicit roots. The roots are the owner's Mac paths, so another machine must edit them. The hook command
is single quoted so a space, $VAR, $(cmd) or backtick in the installed path stays literal. Rendering mirrors
Crew: JSON-escaped values go into the JSON text, then json.loads, then `/bin/sh -c`.
Every path here is a temp dir. No test reads a real home or sign-in file.
"""
import json
import os
import shutil
import tempfile
import unittest

from tests.test_stop_hook_quoting import REPO, SPECIAL_NAMES, render_agent, run_sh

AGENT_FILES = ("agents/crosscheck-builder.json", "agents/crosscheck-conductor.json",
               "agents/crosscheck-reviewer.json")
CROSSCHECK_ROOT = "/Users/pvnarp/Documents/Projects/crosscheck"
COLDSPOT_ROOT = "/Users/pvnarp/Documents/Projects/hackathon-kiroween-2026"
GUARD_CMD = ("python3 '{APP_ROOT}/crosscheck/guard.py' --root '%s' --also-root '%s'"
             % (CROSSCHECK_ROOT, COLDSPOT_ROOT))


def load(rel):
    with open(os.path.join(REPO, rel), encoding="utf-8") as fh:
        return json.load(fh)


class AgentGuardHookTest(unittest.TestCase):
    def test_every_agent_has_exactly_the_guard_pretooluse_hook(self):
        for rel in AGENT_FILES:
            with self.subTest(rel=rel):
                entries = load(rel)["hooks"]["preToolUse"]
                self.assertEqual(len(entries), 1)
                self.assertEqual(entries[0]["command"], GUARD_CMD)
                self.assertEqual(entries[0].get("matcher"), "*")

    def test_every_hook_command_starts_with_the_installed_copy_and_holds_no_relative_or_work_path(self):
        for rel in AGENT_FILES:
            agent = load(rel)
            for event, entries in agent["hooks"].items():
                for entry in entries:
                    command = entry["command"]
                    with self.subTest(rel=rel, event=event):
                        self.assertTrue(command.startswith("python3 '{APP_ROOT}/"), command)
                        self.assertNotIn("/work", command)
                        self.assertNotIn("python3 crosscheck/", command)
                        self.assertNotIn("python3 ./", command)
                        self.assertNotIn('"', command)

    def test_the_only_literal_roots_are_the_two_owner_paths(self):
        for rel in AGENT_FILES:
            with open(os.path.join(REPO, rel), encoding="utf-8") as fh:
                text = fh.read()
            with self.subTest(rel=rel):
                self.assertEqual(text.count("/Users/"), 2)
                self.assertIn("'%s'" % CROSSCHECK_ROOT, text)
                self.assertIn("'%s'" % COLDSPOT_ROOT, text)

    def test_reviewer_keeps_its_single_quoted_stop_hook(self):
        stop = load("agents/crosscheck-reviewer.json")["hooks"]["stop"]
        self.assertEqual([e["command"] for e in stop],
                         ["python3 '{APP_ROOT}/crosscheck/stop_hook.py' --root '{APP_DATA}'"])


class GuardHookRunTest(unittest.TestCase):
    """Run the rendered hook through /bin/sh -c with the two owner roots swapped for temp dirs."""

    def setUp(self):
        self.tmp = os.path.realpath(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.tmp, True)
        self.root = os.path.join(self.tmp, "root")
        self.cold = os.path.join(self.tmp, "cold")
        self.outside = os.path.join(self.tmp, "outside")
        for d in (self.root, self.cold, self.outside):
            os.makedirs(d)

    def command(self, rel, app_name):
        app_root = os.path.join(self.tmp, app_name)
        if not os.path.isdir(app_root):
            shutil.copytree(os.path.join(REPO, "crosscheck"), os.path.join(app_root, "crosscheck"),
                            ignore=shutil.ignore_patterns("__pycache__"))
        agent = render_agent(rel, app_root, os.path.join(self.tmp, "data"))
        command = agent["hooks"]["preToolUse"][0]["command"]
        # The roots are the owner's Mac paths. Swap them for temp dirs, quotes included, to run here.
        return (command.replace("'%s'" % CROSSCHECK_ROOT, "'%s'" % self.root)
                .replace("'%s'" % COLDSPOT_ROOT, "'%s'" % self.cold))

    def write_event(self, path):
        return json.dumps({"tool_name": "fs_write", "tool_input": {"path": path, "content": "x"},
                           "cwd": self.root})

    def push_event(self):
        return json.dumps({"tool_name": "execute_bash", "tool_input": {"command": "git push"},
                           "cwd": self.root})

    def check_runs_the_real_guard(self, rel, app_name):
        command = self.command(rel, app_name)
        inside = run_sh(command, self.write_event(os.path.join(self.root, "a.txt")), self.tmp)
        self.assertEqual(inside.returncode, 0, inside.stderr)
        sibling = run_sh(command, self.write_event(os.path.join(self.cold, "a.txt")), self.tmp)
        self.assertEqual(sibling.returncode, 0, sibling.stderr)
        outside = run_sh(command, self.write_event(os.path.join(self.outside, "a.txt")), self.tmp)
        self.assertEqual(outside.returncode, 2)
        self.assertIn("outside the repo", outside.stderr.decode())
        push = run_sh(command, self.push_event(), self.tmp)
        self.assertEqual(push.returncode, 2)
        self.assertFalse(os.path.exists(os.path.join(self.tmp, "PWNED")))

    def test_each_agent_hook_runs_the_guard_with_both_roots(self):
        for rel in AGENT_FILES:
            with self.subTest(rel=rel):
                self.check_runs_the_real_guard(rel, "installed")

    def test_special_characters_in_app_root_stay_literal(self):
        for rel in AGENT_FILES:
            for label, name in SPECIAL_NAMES.items():
                with self.subTest(rel=rel, label=label):
                    self.check_runs_the_real_guard(rel, name)

    def test_a_single_quote_in_app_root_fails_closed(self):
        for rel in AGENT_FILES:
            with self.subTest(rel=rel):
                command = self.command(rel, "it's")
                for event in (self.write_event(os.path.join(self.root, "a.txt")), self.push_event()):
                    proc = run_sh(command, event, self.tmp)
                    self.assertNotEqual(proc.returncode, 0)
                    self.assertEqual(proc.stdout, b"")


if __name__ == "__main__":
    unittest.main()
