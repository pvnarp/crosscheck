"""IAC-720 review fix round 3, item 2: the reviewer stop hook quotes the rendered paths with single quotes.

Crew renders an app's agent JSON in this order (kiro_crew/apps/agent_template_values.py): each placeholder is
replaced in the JSON text by its value, JSON-escaped (json.dumps minus the outer quotes), and only then is the
text decoded with json.loads. The decoded command runs as `/bin/sh -c <command>`
(kiro_crew/hook_runtime/script_hooks.py). `render_agent` mirrors that order. Single quotes keep a space, $VAR,
$(cmd) and a backtick in a rendered path literal. A single quote in a path breaks the sh syntax, so the hook
exits non-zero and gives no verdict block (a limit, covered below).
"""
import json
import os
import shutil
import subprocess
import tempfile
import unittest

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))

# Names with characters the shell treats specially. Each one is a single folder name under a temp dir.
SPECIAL_NAMES = {
    "space": "installed app",
    "dollar_var": "app $CROSSCHECK_R3_UNSET x",
    "command_sub": "app $(touch PWNED) x",
    "backtick": "app `touch PWNED` x",
}


def json_escape(value):
    return json.dumps(value)[1:-1]


def render_agent(rel, app_root, app_data):
    """Substitute JSON-escaped values into the agent's JSON text, then decode it, as Crew does."""
    with open(os.path.join(REPO, rel), encoding="utf-8") as fh:
        text = fh.read()
    text = text.replace("{APP_ROOT}", json_escape(app_root)).replace("{APP_DATA}", json_escape(app_data))
    return json.loads(text)


def run_sh(command, stdin_text, cwd):
    env = dict(os.environ, PYTHONDONTWRITEBYTECODE="1")
    return subprocess.run(["/bin/sh", "-c", command], input=stdin_text.encode(), capture_output=True,
                          timeout=30, cwd=cwd, env=env)


class StopHookQuotingTest(unittest.TestCase):
    def run_case(self, root_name, data_name):
        tmp = os.path.realpath(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, tmp, True)
        app_root, app_data = os.path.join(tmp, root_name), os.path.join(tmp, data_name)
        shutil.copytree(os.path.join(REPO, "crosscheck"), os.path.join(app_root, "crosscheck"),
                        ignore=shutil.ignore_patterns("__pycache__"))
        os.makedirs(app_data)
        agent = render_agent("agents/crosscheck-reviewer.json", app_root, app_data)
        command = agent["hooks"]["stop"][0]["command"]
        event = {"hook_event_name": "Stop", "session_key": "s1", "assistant_text": "no verdict here"}
        return run_sh(command, json.dumps(event), tmp), tmp, app_root, app_data

    def check(self, root_name, data_name):
        proc, tmp, app_root, app_data = self.run_case(root_name, data_name)
        self.assertEqual(proc.returncode, 0, proc.stderr)
        self.assertEqual(json.loads(proc.stdout.decode())["decision"], "block")
        self.assertEqual(len(os.listdir(os.path.join(app_data, ".crosscheck", "stop-count"))), 1)
        self.assertFalse(os.path.exists(os.path.join(app_root, ".crosscheck")))
        self.assertFalse(os.path.exists(os.path.join(tmp, "PWNED")))

    def test_plain_paths(self):
        self.check("installed", "data")

    def test_special_characters_in_app_root(self):
        for label, name in SPECIAL_NAMES.items():
            with self.subTest(label=label):
                self.check(name, "data")

    def test_special_characters_in_app_data(self):
        for label, name in SPECIAL_NAMES.items():
            with self.subTest(label=label):
                self.check("installed", name)

    def test_special_characters_in_both(self):
        for label, name in SPECIAL_NAMES.items():
            with self.subTest(label=label):
                self.check(name, name + " data")

    def test_a_backslash_survives_the_json_round_trip(self):
        self.check("installed\\app", "data")

    def test_a_single_quote_breaks_the_syntax_and_gives_no_verdict_block(self):
        # The limit of single quoting: a path holding ' cannot be quoted. sh exits non-zero before python
        # runs, so the stop hook gives no verdict block and counts nothing.
        for where in ("root", "data"):
            with self.subTest(where=where):
                root_name, data_name = ("it's", "data") if where == "root" else ("installed", "it's")
                proc, tmp, app_root, app_data = self.run_case(root_name, data_name)
                self.assertNotEqual(proc.returncode, 0)
                self.assertEqual(proc.stdout, b"")
                self.assertFalse(os.path.exists(os.path.join(app_data, ".crosscheck")))


if __name__ == "__main__":
    unittest.main()
