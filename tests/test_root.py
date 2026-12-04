"""IAC-720: the Crosscheck root is configurable, not hard-coded to /work/crosscheck.

The default root is the repo the scripts live in (the parent of the crosscheck/ package folder, resolved
with realpath). Several tests copy the package into a temp dir and run it there, so they prove the
default follows the script and not a fixed path. No test reads a real home, sign-in file or network.
"""
import json
import os
import shlex
import shutil
import subprocess
import sys
import tempfile
import unittest

REPO = os.path.realpath(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
AGENT_FILES = ("agents/crosscheck-builder.json", "agents/crosscheck-conductor.json",
               "agents/crosscheck-reviewer.json")
LITERAL = "/work/" + "crosscheck"


def write_event(path):
    return {"tool_name": "fs_write", "tool_input": {"path": path, "content": "x"}}


class Base(unittest.TestCase):
    def setUp(self):
        self.tmp = os.path.realpath(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.tmp, True)
        self.app = os.path.join(self.tmp, "app")
        shutil.copytree(os.path.join(REPO, "crosscheck"), os.path.join(self.app, "crosscheck"),
                        ignore=shutil.ignore_patterns("__pycache__"))
        self.home = os.path.join(self.tmp, "home")
        self.sibling = os.path.join(self.tmp, "sibling")
        self.third = os.path.join(self.tmp, "third")
        for d in (self.home, self.sibling, self.third):
            os.makedirs(d)

    def run_script(self, name, stdin, *args, cwd=None):
        script = os.path.join(self.app, "crosscheck", name)
        env = dict(os.environ, PYTHONDONTWRITEBYTECODE="1")
        return subprocess.run([sys.executable, script] + list(args), input=json.dumps(stdin).encode(),
                              capture_output=True, timeout=30, cwd=cwd or self.tmp, env=env)

    def guard(self, event, *args):
        return self.run_script("guard.py", event, "--home", self.home, *args)


class GuardRootTest(Base):
    def test_default_root_is_the_repo_the_script_lives_in(self):
        inside = os.path.join(self.app, "a.txt")
        outside = os.path.join(self.third, "a.txt")
        self.assertEqual(self.guard(write_event(inside)).returncode, 0)
        self.assertEqual(self.guard(write_event(outside)).returncode, 2)

    def test_default_root_follows_a_symlinked_script_location(self):
        link = os.path.join(self.tmp, "link")
        os.symlink(self.app, link)
        script = os.path.join(link, "crosscheck", "guard.py")
        env = dict(os.environ, PYTHONDONTWRITEBYTECODE="1")
        ok = subprocess.run([sys.executable, script, "--home", self.home],
                            input=json.dumps(write_event(os.path.join(self.app, "b.txt"))).encode(),
                            capture_output=True, timeout=30, cwd=self.tmp, env=env)
        self.assertEqual(ok.returncode, 0, ok.stderr)

    def test_root_flag_overrides_the_default(self):
        args = ("--root", self.sibling)
        self.assertEqual(self.guard(write_event(os.path.join(self.sibling, "a.txt")), *args).returncode, 0)
        denied = self.guard(write_event(os.path.join(self.app, "a.txt")), *args)
        self.assertEqual(denied.returncode, 2)
        self.assertIn(b"outside", denied.stderr)

    def test_also_root_allows_a_sibling_and_denies_a_third_path(self):
        args = ("--also-root", self.sibling)
        for root, code in ((self.app, 0), (self.sibling, 0), (self.third, 2)):
            with self.subTest(root=root):
                self.assertEqual(self.guard(write_event(os.path.join(root, "a.txt")), *args).returncode, code)

    def test_also_root_is_repeatable(self):
        args = ("--also-root", self.sibling, "--also-root", self.third)
        self.assertEqual(self.guard(write_event(os.path.join(self.third, "a.txt")), *args).returncode, 0)

    def test_also_root_does_not_open_a_parent_or_a_prefix_sibling(self):
        args = ("--also-root", self.sibling)
        lookalike = self.sibling + "-other"
        os.makedirs(lookalike)
        for path in (lookalike, self.tmp, os.path.join(self.sibling, "..", "third")):
            with self.subTest(path=path):
                self.assertEqual(self.guard(write_event(os.path.join(path, "a.txt")), *args).returncode, 2)

    def test_also_root_covers_shell_writes_and_keeps_git_rules(self):
        args = ("--also-root", self.sibling)
        redirect = {"tool_name": "execute_bash",
                    "tool_input": {"command": "echo x > %s/o.txt" % shlex.quote(self.sibling)}}
        elsewhere = {"tool_name": "execute_bash",
                     "tool_input": {"command": "echo x > %s/o.txt" % shlex.quote(self.third)}}
        commit = {"tool_name": "execute_bash", "cwd": self.sibling,
                  "tool_input": {"command": "git commit -m x"}}
        self.assertEqual(self.guard(redirect, *args).returncode, 0)
        self.assertEqual(self.guard(elsewhere, *args).returncode, 2)
        self.assertEqual(self.guard(commit, *args).returncode, 2)

    def test_also_root_does_not_open_sign_in_files(self):
        os.makedirs(os.path.join(self.home, ".codex"))
        args = ("--also-root", self.sibling)
        event = {"tool_name": "fs_read", "tool_input": {"path": os.path.join(self.home, ".codex", "auth.json")}}
        self.assertEqual(self.guard(event, *args).returncode, 2)

    def test_bad_extra_roots_fail_closed(self):
        a_file = os.path.join(self.tmp, "file.txt")
        with open(a_file, "w") as fh:
            fh.write("x")
        bad = ("relative/dir", os.path.join(self.tmp, "missing"), a_file, "/", "")
        good_event = write_event(os.path.join(self.app, "a.txt"))
        for value in bad:
            with self.subTest(value=value):
                proc = self.guard(good_event, "--also-root", value)
                self.assertEqual(proc.returncode, 2)
                self.assertIn(b"also-root", proc.stderr)

    def test_also_root_without_a_value_fails_closed(self):
        proc = self.guard(write_event(os.path.join(self.app, "a.txt")), "--also-root")
        self.assertEqual(proc.returncode, 2)


class StopHookRootTest(Base):
    def test_default_root_is_the_repo_the_script_lives_in(self):
        event = {"hook_event_name": "Stop", "session_key": "s1", "assistant_text": "no verdict here"}
        proc = self.run_script("stop_hook.py", event)
        self.assertEqual(proc.returncode, 0, proc.stderr)
        self.assertEqual(json.loads(proc.stdout.decode())["decision"], "block")
        counts = os.path.join(self.app, ".crosscheck", "stop-count")
        self.assertEqual(len(os.listdir(counts)), 1)

    def test_root_flag_overrides_the_default(self):
        event = {"hook_event_name": "Stop", "session_key": "s1", "assistant_text": "no verdict here"}
        self.run_script("stop_hook.py", event, "--root", self.sibling)
        self.assertEqual(len(os.listdir(os.path.join(self.sibling, ".crosscheck", "stop-count"))), 1)
        self.assertFalse(os.path.exists(os.path.join(self.app, ".crosscheck")))


class BackendRootTest(Base):
    def ledger_default(self):
        code = "from crosscheck import backend; print(backend.ledger_path({}))"
        proc = subprocess.run([sys.executable, "-c", code], capture_output=True, timeout=30, cwd=self.app,
                              env=dict(os.environ, PYTHONDONTWRITEBYTECODE="1", PYTHONPATH=self.app))
        self.assertEqual(proc.returncode, 0, proc.stderr)
        return proc.stdout.decode().strip()

    def test_ledger_default_follows_the_repo_the_module_lives_in(self):
        self.assertEqual(self.ledger_default(), os.path.join(self.app, ".crosscheck", "ledger.jsonl"))

    def test_ledger_default_in_this_checkout(self):
        from crosscheck import backend
        self.assertEqual(backend.ledger_path({}), os.path.join(REPO, ".crosscheck", "ledger.jsonl"))

    def test_environment_override_keeps_priority(self):
        from crosscheck import backend
        self.assertEqual(backend.ledger_path({"CROSSCHECK_LEDGER": "/tmp/x.jsonl"}), "/tmp/x.jsonl")


class InstallGuardRootTest(Base):
    def install(self, hooks):
        env = dict(os.environ, PYTHONDONTWRITEBYTECODE="1")
        return subprocess.run([sys.executable, "-m", "crosscheck.install_guard", "--hooks-file", hooks],
                              capture_output=True, timeout=30, cwd=self.app, env=env)

    def entries(self, hooks):
        with open(hooks) as fh:
            return [h for h in json.load(fh)["hooks"] if h.get("name") == "crosscheck-guard"]

    def test_command_holds_the_absolute_guard_path_it_ships_with(self):
        hooks = os.path.join(self.tmp, "hooks.json")
        proc = self.install(hooks)
        self.assertEqual(proc.returncode, 0, proc.stderr)
        expected = "python3 " + shlex.quote(os.path.join(self.app, "crosscheck", "guard.py"))
        self.assertEqual(self.entries(hooks)[0]["command"], expected)

    def test_command_in_this_checkout(self):
        from crosscheck import install_guard
        expected = "python3 " + shlex.quote(os.path.join(REPO, "crosscheck", "guard.py"))
        self.assertEqual(install_guard.entry()["command"], expected)

    def test_also_root_is_added_to_the_command_and_a_bad_one_changes_nothing(self):
        hooks = os.path.join(self.tmp, "hooks.json")
        env = dict(os.environ, PYTHONDONTWRITEBYTECODE="1")
        base = [sys.executable, "-m", "crosscheck.install_guard", "--hooks-file", hooks]
        proc = subprocess.run(base + ["--also-root", self.sibling], capture_output=True, timeout=30,
                              cwd=self.app, env=env)
        self.assertEqual(proc.returncode, 0, proc.stderr)
        self.assertTrue(self.entries(hooks)[0]["command"].endswith(" --also-root " + shlex.quote(self.sibling)))
        with open(hooks) as fh:
            before = fh.read()
        bad = subprocess.run(base + ["--also-root", "relative"], capture_output=True, timeout=30,
                             cwd=self.app, env=env)
        self.assertEqual(bad.returncode, 1)
        with open(hooks) as fh:
            self.assertEqual(fh.read(), before)

    def test_install_twice_is_idempotent(self):
        hooks = os.path.join(self.tmp, "hooks.json")
        self.install(hooks)
        with open(hooks) as fh:
            first = fh.read()
        self.install(hooks)
        with open(hooks) as fh:
            self.assertEqual(fh.read(), first)
        self.assertEqual(len(self.entries(hooks)), 1)


class WorkflowRootTest(unittest.TestCase):
    def cmd_calls(self, scenario):
        return [c for c in scenario.ctx.calls if c["kind"] == "cmd"]

    def test_missing_or_empty_app_dir_ends_needs_human_before_any_command(self):
        from tests.test_loop import Scenario
        for how in ("missing", "empty", "blank", "none"):
            with self.subTest(how=how):
                s = Scenario()
                if how == "missing":
                    s.args.pop("app_dir")
                else:
                    s.args["app_dir"] = {"empty": "", "blank": "   ", "none": None}[how]
                s.run()
                self.assertEqual(s.result["outcome"], "needs_human")
                self.assertEqual(s.result["reason"], "app_dir_required")
                self.assertEqual(s.ctx.calls, [])
                self.assertEqual(s.events, [])

    def test_app_dir_argument_is_the_command_cwd(self):
        from tests.test_loop import Scenario
        s = Scenario(args={"app_dir": "/some/app"}).run()
        for call in self.cmd_calls(s):
            self.assertEqual(call["kw"]["cwd"], "/some/app", call["name"])

    def test_workflow_source_has_no_fixed_root(self):
        with open(os.path.join(REPO, "workflows", "crosscheck_loop.py"), encoding="utf-8") as fh:
            self.assertNotIn(LITERAL, fh.read())


class AgentFilesRootTest(unittest.TestCase):
    def load(self, rel):
        with open(os.path.join(REPO, rel), encoding="utf-8") as fh:
            text = fh.read()
        return text, json.loads(text)

    def test_no_agent_file_holds_the_fixed_root(self):
        for rel in AGENT_FILES:
            with self.subTest(rel=rel):
                text, _ = self.load(rel)
                self.assertNotIn(LITERAL, text)

    def hook_commands(self, agent):
        return [h["command"] for group in agent.get("hooks", {}).values() for h in group]

    def test_every_hook_command_runs_the_installed_script(self):
        for rel in AGENT_FILES:
            with self.subTest(rel=rel):
                text, agent = self.load(rel)
                for command in self.hook_commands(agent):
                    self.assertTrue(command.startswith("python3 '{APP_ROOT}/"), command)
                    self.assertNotIn("/work/", command)
                    self.assertNotIn("python3 crosscheck/", command)
                # The only owner paths in an agent file are the two explicit guard roots.
                self.assertEqual(text.count("/Users/"), 2)

    def test_every_agent_has_a_guard_hook_with_explicit_roots(self):
        for rel in AGENT_FILES:
            with self.subTest(rel=rel):
                _, agent = self.load(rel)
                commands = [h["command"] for h in agent["hooks"]["preToolUse"]]
                self.assertEqual(len(commands), 1)
                self.assertIn("/crosscheck/guard.py' --root '/Users/", commands[0])
                self.assertIn(" --also-root '/Users/", commands[0])

    def test_reviewer_stop_hook_uses_the_installed_script_and_the_app_data_root(self):
        _, reviewer = self.load("agents/crosscheck-reviewer.json")
        self.assertEqual([h["command"] for h in reviewer["hooks"]["stop"]],
                         ["python3 '{APP_ROOT}/crosscheck/stop_hook.py' --root '{APP_DATA}'"])

    def run_stop_hook(self, app_root, app_data, cwd):
        _, reviewer = self.load("agents/crosscheck-reviewer.json")
        command = reviewer["hooks"]["stop"][0]["command"]
        command = command.replace("{APP_ROOT}", app_root).replace("{APP_DATA}", app_data)
        event = {"hook_event_name": "Stop", "session_key": "s1", "assistant_text": "no verdict here"}
        env = dict(os.environ, PYTHONDONTWRITEBYTECODE="1")
        return subprocess.run(shlex.split(command.replace("python3", sys.executable, 1)),
                              input=json.dumps(event).encode(), capture_output=True, timeout=30, cwd=cwd,
                              env=env)

    def test_stop_hook_counts_under_app_data_and_ignores_a_script_in_the_session_cwd(self):
        tmp = os.path.realpath(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, tmp, True)
        app_root, app_data, target = (os.path.join(tmp, n) for n in ("installed", "data", "target"))
        shutil.copytree(os.path.join(REPO, "crosscheck"), os.path.join(app_root, "crosscheck"),
                        ignore=shutil.ignore_patterns("__pycache__"))
        os.makedirs(os.path.join(target, "crosscheck"))
        os.makedirs(app_data)
        marker = os.path.join(target, "ran")
        with open(os.path.join(target, "crosscheck", "stop_hook.py"), "w") as fh:
            fh.write("open(%r, 'w').close()\n" % marker)
        proc = self.run_stop_hook(app_root, app_data, target)
        self.assertEqual(proc.returncode, 0, proc.stderr)
        self.assertEqual(json.loads(proc.stdout.decode())["decision"], "block")
        self.assertFalse(os.path.exists(marker))
        self.assertEqual(len(os.listdir(os.path.join(app_data, ".crosscheck", "stop-count"))), 1)
        self.assertFalse(os.path.exists(os.path.join(app_root, ".crosscheck")))
        self.assertFalse(os.path.exists(os.path.join(target, ".crosscheck")))


if __name__ == "__main__":
    unittest.main()
