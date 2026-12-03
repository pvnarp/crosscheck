"""IAC-720 review fix round 2, item 3: the reviewer stop hook quotes the rendered paths.

Crew runs a stored or agent hook command as `/bin/sh -c <command>` (kiro_crew/hook_runtime/script_hooks.py,
run_script_hook), so the command is split by the shell and each rendered path needs shell quotes.
Crew renders the placeholders as json.dumps minus the outer quotes. This test renders the same way.
"""
import json
import os
import shutil
import subprocess
import tempfile
import unittest

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def render(command, app_root, app_data):
    def sub(value):
        return json.dumps(value)[1:-1]
    return command.replace("{APP_ROOT}", sub(app_root)).replace("{APP_DATA}", sub(app_data))


class StopHookQuotingTest(unittest.TestCase):
    def command(self):
        with open(os.path.join(REPO, "agents", "crosscheck-reviewer.json"), encoding="utf-8") as fh:
            return json.load(fh)["hooks"]["stop"][0]["command"]

    def run_case(self, root_name, data_name):
        tmp = os.path.realpath(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, tmp, True)
        app_root, app_data = os.path.join(tmp, root_name), os.path.join(tmp, data_name)
        shutil.copytree(os.path.join(REPO, "crosscheck"), os.path.join(app_root, "crosscheck"),
                        ignore=shutil.ignore_patterns("__pycache__"))
        os.makedirs(app_data)
        event = {"hook_event_name": "Stop", "session_key": "s1", "assistant_text": "no verdict here"}
        env = dict(os.environ, PYTHONDONTWRITEBYTECODE="1")
        proc = subprocess.run(["/bin/sh", "-c", render(self.command(), app_root, app_data)],
                              input=json.dumps(event).encode(), capture_output=True, timeout=30,
                              cwd=tmp, env=env)
        return proc, app_root, app_data

    def check(self, root_name, data_name):
        proc, app_root, app_data = self.run_case(root_name, data_name)
        self.assertEqual(proc.returncode, 0, proc.stderr)
        self.assertEqual(json.loads(proc.stdout.decode())["decision"], "block")
        self.assertEqual(len(os.listdir(os.path.join(app_data, ".crosscheck", "stop-count"))), 1)
        self.assertFalse(os.path.exists(os.path.join(app_root, ".crosscheck")))

    def test_plain_paths(self):
        self.check("installed", "data")

    def test_space_in_app_root(self):
        self.check("installed app", "data")

    def test_space_in_app_data(self):
        self.check("installed", "data dir")

    def test_space_in_both(self):
        self.check("installed app", "data dir")


if __name__ == "__main__":
    unittest.main()
