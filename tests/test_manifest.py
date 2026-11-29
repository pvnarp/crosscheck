import json
import os
import shutil
import subprocess
import tempfile
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
EM = "\u2014"
EN = "\u2013"
GUARD_CMD = "python3 /work/crosscheck/crosscheck/guard.py"
STOP_CMD = "python3 /work/crosscheck/crosscheck/stop_hook.py"
AGENT_FILES = [
    "agents/crosscheck-builder.json",
    "agents/crosscheck-reviewer.json",
    "agents/crosscheck-conductor.json",
]
SKIP_DIRS = {".git", "local", ".crosscheck", "node_modules", "__pycache__"}
WRITE_OR_SHELL = {
    "fs_write", "write", "Write", "Edit", "str_replace", "fs_append",
    "delete_file", "apply_patch", "shell", "execute_bash", "Bash",
    "run_command", "control_bash_process",
}


def _git_runner(root):
    out = subprocess.run(
        ["git", "ls-files", "-co", "--exclude-standard"],
        cwd=root, capture_output=True, text=True, check=True,
    ).stdout
    return [line for line in out.split("\n") if line]


def _walk(root):
    found = []
    for base, dirs, files in os.walk(root):
        dirs[:] = [d for d in dirs if d not in SKIP_DIRS]
        for name in files:
            found.append(os.path.relpath(os.path.join(base, name), root))
    return found


def list_files(root, runner=_git_runner):
    """Files git tracks or would add. Falls back to a tree walk if git fails.

    Same contract as gate_step.list_files (task 5.2). Replace this helper
    with that function when it exists. Paths that no longer exist are skipped.
    """
    try:
        names = list(runner(root))
    except Exception:
        names = _walk(root)
    return [n for n in names if os.path.isfile(os.path.join(root, n))]


def dash_hits(root, names):
    hits = []
    for name in names:
        try:
            with open(os.path.join(root, name), "rb") as fh:
                text = fh.read().decode("utf-8", "ignore")
        except OSError:
            continue
        if EM in text or EN in text:
            hits.append(name)
    return hits


def load_json(rel):
    with open(os.path.join(ROOT, rel), encoding="utf-8") as fh:
        return json.load(fh)


def hook_commands(agent, event):
    entries = (agent.get("hooks") or {}).get(event) or []
    return [e.get("command") for e in entries if isinstance(e, dict)]


class ManifestTest(unittest.TestCase):
    def test_app_json_has_required_fields(self):
        app = load_json("app.json")
        for key in ("name", "version", "displayName", "description"):
            self.assertIsInstance(app.get(key), str, key)
            self.assertTrue(app[key].strip(), key)

    def test_app_json_leaves_out_backend_and_ui_entry(self):
        app = load_json("app.json")
        self.assertNotIn("backend", app)
        self.assertNotIn("entry", app.get("ui") or {})

    def test_every_named_path_exists(self):
        app = load_json("app.json")
        paths = []
        for key in ("agents", "skills", "sops"):
            paths.extend(app.get(key) or [])
        self.assertTrue(set(AGENT_FILES) <= set(app.get("agents") or []))
        for rel in paths:
            self.assertTrue(os.path.exists(os.path.join(ROOT, rel)), rel)


class AgentTest(unittest.TestCase):
    def agents(self):
        return {rel: load_json(rel) for rel in AGENT_FILES}

    def test_three_agents_parse_as_json_objects(self):
        for rel, agent in self.agents().items():
            self.assertIsInstance(agent, dict, rel)

    def test_reviewer_is_read_only(self):
        tools = load_json("agents/crosscheck-reviewer.json").get("tools")
        self.assertIsInstance(tools, list)
        self.assertTrue(tools)
        for tool in tools:
            self.assertNotIn(tool, WRITE_OR_SHELL)
            self.assertFalse(tool.startswith("@kirocrew-core"), tool)

    def test_builder_tools(self):
        tools = load_json("agents/crosscheck-builder.json").get("tools")
        self.assertEqual(
            sorted(tools),
            sorted(["fs_read", "fs_write", "execute_bash", "grep", "glob"]),
        )

    def test_conductor_mounts_dashboard(self):
        tools = load_json("agents/crosscheck-conductor.json").get("tools")
        self.assertIn("@kirocrew-dashboard", tools)

    def test_every_agent_has_guard_as_pretooluse_hook(self):
        for rel, agent in self.agents().items():
            entries = (agent.get("hooks") or {}).get("preToolUse") or []
            self.assertIn(GUARD_CMD, hook_commands(agent, "preToolUse"), rel)
            for entry in entries:
                if entry.get("command") == GUARD_CMD:
                    self.assertEqual(entry.get("matcher"), "*", rel)

    def test_reviewer_has_stop_hook(self):
        agent = load_json("agents/crosscheck-reviewer.json")
        self.assertIn(STOP_CMD, hook_commands(agent, "stop"))

    def test_builder_has_no_stop_hook(self):
        agent = load_json("agents/crosscheck-builder.json")
        self.assertEqual(hook_commands(agent, "stop"), [])
        self.assertNotIn("stop", agent.get("hooks") or {})


class FileListTest(unittest.TestCase):
    def setUp(self):
        self.tmp = os.path.realpath(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.tmp, True)

    def put(self, rel, text="plain\n"):
        path = os.path.join(self.tmp, rel)
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, "w", encoding="utf-8") as fh:
            fh.write(text)

    def test_runner_list_is_used_and_missing_paths_skipped(self):
        self.put("a.txt")
        self.put("local/x.md", "a " + EM + " b")
        names = list_files(self.tmp, runner=lambda root: ["a.txt", "gone.txt"])
        self.assertEqual(names, ["a.txt"])

    def test_runner_list_reports_dash_file(self):
        self.put("a.txt", "x " + EN + " y")
        self.put("b.txt")
        names = list_files(self.tmp, runner=lambda root: ["a.txt", "b.txt"])
        self.assertEqual(dash_hits(self.tmp, names), ["a.txt"])

    def test_walk_fallback_skips_local_and_other_dirs(self):
        self.put("ok.txt")
        self.put("sub/y.py", "fine\n")
        self.put("local/x.md", "a " + EM + " b")
        self.put(".crosscheck/n.md", EM)
        self.put("node_modules/p/i.js", EN)
        self.put(".git/config", EM)

        def broken(root):
            raise OSError("git is not available")

        names = sorted(list_files(self.tmp, runner=broken))
        self.assertEqual(names, ["ok.txt", os.path.join("sub", "y.py")])
        self.assertEqual(dash_hits(self.tmp, names), [])

    def test_walk_fallback_still_finds_dash_outside_skipped_dirs(self):
        self.put("doc.md", "a " + EM + " b")
        self.put("local/x.md", "a " + EM + " b")

        def broken(root):
            raise OSError("no git")

        names = list_files(self.tmp, runner=broken)
        self.assertEqual(dash_hits(self.tmp, names), ["doc.md"])


class DashTest(unittest.TestCase):
    def test_no_file_in_the_file_list_has_a_dash(self):
        names = list_files(ROOT)
        self.assertTrue(names)
        self.assertEqual(dash_hits(ROOT, names), [])


if __name__ == "__main__":
    unittest.main()
