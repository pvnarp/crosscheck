import json
import os
import posixpath
import re
import shutil
import subprocess
import tempfile
import unittest
from pathlib import PureWindowsPath
from unittest import mock

from crosscheck.gate_step import list_files

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
EM = "\u2014"
EN = "\u2013"
# IAC-720: the owner made the root configurable, so the agent hook commands are relative to the session
# cwd (the Crosscheck workspace) instead of the fixed /work/crosscheck path. Only the expectation changed.
STOP_CMD = "python3 '{APP_ROOT}/crosscheck/stop_hook.py' --root '{APP_DATA}'"
GUARD_CMD = ("python3 '{APP_ROOT}/crosscheck/guard.py' --root '/Users/pvnarp/Documents/Projects/crosscheck'"
             " --also-root '/Users/pvnarp/Documents/Projects/hackathon-kiroween-2026'")
AGENT_FILES = [
    "agents/crosscheck-builder.json",
    "agents/crosscheck-reviewer.json",
    "agents/crosscheck-conductor.json",
]
WRITE_OR_SHELL = {
    "fs_write", "write", "Write", "Edit", "str_replace", "fs_append",
    "delete_file", "apply_patch", "shell", "execute_bash", "Bash",
    "run_command", "control_bash_process",
}


def dash_hits(root, names):
    """Names whose text holds a dash. A file that exists but cannot be read is
    reported too, so a read error never counts as a clean scan."""
    hits = []
    for name in names:
        path = os.path.join(root, name)
        try:
            with open(path, "rb") as fh:
                text = fh.read().decode("utf-8", "ignore")
        except OSError:
            if os.path.exists(path):
                hits.append(name)
            continue
        if EM in text or EN in text:
            hits.append(name)
    return hits


REVIEWER_TOOLS = ["fs_read", "glob", "grep"]


def reviewer_tool_problems(tools):
    """Task 3.3: the reviewer's tools are exactly fs_read, grep and glob."""
    if not isinstance(tools, list):
        return ["tools is not a list"]
    problems = ["%s is not allowed" % t for t in tools if t not in REVIEWER_TOOLS]
    problems += ["%s is missing" % t for t in REVIEWER_TOOLS if t not in tools]
    return problems


UI_ENTRY_LISTS = (
    ("contributes", "sessionControls", "entryPoint"),
    ("contributes", "panelTabs", "entry"),
    ("contributes", "linkPreviews", "entry"),
    ("contributes", "messageActions", "entry"),
    ("contributes", "linkOpen", "entry"),
    ("contributes", "composerActions", "entry"),
    ("contributes", "selectionActions", "entry"),
    ("desktop", "windows", "entry"),
)


def declared_paths(app):
    """Every path-bearing value in app.json as (base, label, value), plus shape problems.

    Per the Crew 0.14.0 manifest reference, base "" is the repo root and base "ui" is
    the ui/ directory. A value that is not a string is kept so the caller can report it."""
    found, shape = [], []

    def section(container, key, label):
        value = container.get(key) if isinstance(container, dict) else None
        if value is None:
            return {}
        if not isinstance(value, dict):
            shape.append("%s is not an object" % label)
            return {}
        return value

    def items(container, key, label):
        value = container.get(key)
        if value is None:
            return []
        if not isinstance(value, list):
            shape.append("%s is not a list" % label)
            return []
        return value

    def scalar(base, container, key, label):
        if container.get(key) is not None:
            found.append((base, label, container[key]))

    def objects(base, container, key, label, fields):
        for i, item in enumerate(items(container, key, label)):
            if not isinstance(item, dict):
                shape.append("%s[%d] is not an object" % (label, i))
                continue
            for field in fields:
                scalar(base, item, field, "%s[%d].%s" % (label, i, field))

    for key in ("agents", "skills", "sops", "screenshots", "screenshotsDark"):
        for i, value in enumerate(items(app, key, key)):
            found.append(("", "%s[%d]" % (key, i), value))
    for key in ("iconPath", "iconPathDark", "heroImage", "heroImageDark",
                "heroImageDetail", "heroImageDetailDark"):
        scalar("", app, key, key)
    scalar("", section(app, "backend", "backend"), "entryPoint", "backend.entryPoint")
    ui = section(app, "ui", "ui")
    scalar("ui", ui, "entry", "ui.entry")
    scalar("ui", ui, "startup", "ui.startup")
    scalar("ui", section(ui, "loading", "ui.loading"), "logo", "ui.loading.logo")
    objects("ui", ui, "pages", "ui.pages", ("entryPoint", "iconUrl", "iconInactiveUrl"))
    for outer, key, field in UI_ENTRY_LISTS:
        objects("ui", section(app, outer, outer), key, "%s.%s" % (outer, key), (field,))
    return found, shape


def named_paths(app):
    """Every file path app.json names, as a path from the repo root. Paths that the
    manifest reference resolves against ui/ get a "ui" prefix. Non-strings are left out
    here and reported by path_problems."""
    return [os.path.join(base, v) if base else v
            for base, _, v in declared_paths(app)[0] if isinstance(v, str)]


def missing_paths(root, app):
    return [p for p in named_paths(app) if not os.path.exists(os.path.join(root, p))]


def path_problems(root, app):
    """Task 10.1: every path app.json names is a string, relative, free of ".."
    segments, not empty or the repo root, stays inside the repo and exists. A
    "workflows" key is also a problem, since the manifest leaves it out."""
    problems = []
    if "workflows" in app:
        problems.append("app.json has a workflows key")
    found, shape = declared_paths(app)
    problems.extend(shape)
    real_root = os.path.realpath(root)
    for base, label, value in found:
        if not isinstance(value, str):
            problems.append("%s is not a string" % label)
            continue
        if value == "" or posixpath.normpath(value.replace("\\", "/")) == ".":
            problems.append("%s is empty or the repo root" % label)
            continue
        win = PureWindowsPath(value)
        if (os.path.isabs(value) or value.startswith("~") or value.startswith("\\")
                or win.drive or win.root):
            problems.append("%s is not relative" % value)
            continue
        if "\0" in value:
            problems.append("%r has a NUL byte" % value)
            continue
        if ".." in re.split(r"[\\/]", value):
            problems.append("%s has a .. segment" % value)
            continue
        p = os.path.join(base, value) if base else value
        full = os.path.realpath(os.path.join(root, p))
        if os.path.commonpath([real_root, full]) != real_root:
            problems.append("%s is outside the repo" % p)
        elif not os.path.exists(full):
            problems.append("%s does not exist" % p)
    return problems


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

    def test_ui_entry_is_relative_to_ui_and_exists(self):
        entry = (load_json("app.json").get("ui") or {}).get("entry")
        self.assertEqual(entry, "index.mjs")
        self.assertFalse(os.path.isabs(entry))
        self.assertNotIn("..", entry.split("/"))
        self.assertTrue(os.path.isfile(os.path.join(ROOT, "ui", entry)))
        self.assertIn(os.path.join("ui", entry), named_paths(load_json("app.json")))

    def test_ui_module_default_exports_a_react_component_by_text(self):
        # The Crew host renders the default export as a React component; it never calls mount().
        with open(os.path.join(ROOT, "ui", "index.mjs"), encoding="utf-8") as fh:
            text = fh.read()
        self.assertRegex(text, r"(?m)^export default function \w+\(|^export \{[^}]*\bas default\b")
        self.assertRegex(text, r"(?m)^import \{[^}]*\bcreateElement as h\b[^}]*\} from \"react\";")
        self.assertNotRegex(text, r"(?m)^export (async )?function mount\(")
        for banned in ("dangerouslySetInnerHTML", "innerHTML", "outerHTML", "insertAdjacentHTML"):
            self.assertNotIn(banned, text)
        self.assertIn("requested", text)
        self.assertIn("/api/ledger", text)

    def test_backend_entry_point_exists_and_is_declared_as_designed(self):
        backend = load_json("app.json").get("backend")
        self.assertIsInstance(backend, dict)
        self.assertEqual(backend.get("entryPoint"), "crosscheck/backend.py")
        self.assertTrue(os.path.isfile(os.path.join(ROOT, backend["entryPoint"])))
        self.assertEqual(backend.get("port"), "auto")
        self.assertEqual(backend.get("healthCheck"), "/health")
        self.assertEqual(backend.get("type"), "python")
        self.assertNotIn("signedPrincipal", backend)
        self.assertNotIn("webOrigin", backend)

    def test_backend_entry_point_is_in_the_checked_paths(self):
        self.assertIn("crosscheck/backend.py", named_paths(load_json("app.json")))

    def test_every_named_path_exists(self):
        app = load_json("app.json")
        self.assertTrue(set(AGENT_FILES) <= set(app.get("agents") or []))
        self.assertEqual(missing_paths(ROOT, app), [])


class AgentTest(unittest.TestCase):
    def agents(self):
        return {rel: load_json(rel) for rel in AGENT_FILES}

    def test_three_agents_parse_as_json_objects(self):
        for rel, agent in self.agents().items():
            self.assertIsInstance(agent, dict, rel)

    def test_reviewer_is_read_only(self):
        tools = load_json("agents/crosscheck-reviewer.json").get("tools")
        self.assertEqual(reviewer_tool_problems(tools), [])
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

    def test_every_agent_has_the_pretooluse_guard(self):
        # Review fix round 3 (IAC-720): the owner put the guard back as per-agent hooks with explicit roots.
        for rel, agent in self.agents().items():
            self.assertEqual(hook_commands(agent, "preToolUse"), [GUARD_CMD], rel)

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
        names = list_files(self.tmp, runner=lambda args, cwd: "a.txt\0gone.txt\0")
        self.assertEqual(names, ["a.txt"])

    def test_runner_list_reports_dash_file(self):
        self.put("a.txt", "x " + EN + " y")
        self.put("b.txt")
        names = list_files(self.tmp, runner=lambda args, cwd: "a.txt\0b.txt\0")
        self.assertEqual(dash_hits(self.tmp, names), ["a.txt"])

    def test_walk_fallback_skips_local_and_other_dirs(self):
        self.put("ok.txt")
        self.put("sub/y.py", "fine\n")
        self.put("local/x.md", "a " + EM + " b")
        self.put(".crosscheck/n.md", EM)
        self.put("node_modules/p/i.js", EN)
        self.put(".git/config", EM)

        def broken(args, cwd):
            raise OSError("git is not available")

        names = sorted(list_files(self.tmp, runner=broken))
        self.assertEqual(names, ["ok.txt", os.path.join("sub", "y.py")])
        self.assertEqual(dash_hits(self.tmp, names), [])

    def test_walk_fallback_still_finds_dash_outside_skipped_dirs(self):
        self.put("doc.md", "a " + EM + " b")
        self.put("local/x.md", "a " + EM + " b")

        def broken(args, cwd):
            raise OSError("no git")

        names = list_files(self.tmp, runner=broken)
        self.assertEqual(dash_hits(self.tmp, names), ["doc.md"])


class ReviewFindingTest(unittest.TestCase):
    """Regression tests for the task 3 review findings (IAC-699)."""

    def setUp(self):
        self.tmp = os.path.realpath(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.tmp, True)

    def put(self, rel, text="plain\n"):
        path = os.path.join(self.tmp, rel)
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, "w", encoding="utf-8") as fh:
            fh.write(text)

    def test_reviewer_tools_must_be_exactly_the_read_only_three(self):
        self.assertEqual(reviewer_tool_problems(["fs_read", "grep", "glob"]), [])
        self.assertEqual(reviewer_tool_problems(["glob", "fs_read", "grep"]), [])
        for extra in ("@kirocrew-dashboard", "web_fetch", "use_aws", "@kirocrew-core/x"):
            self.assertTrue(reviewer_tool_problems(["fs_read", "grep", "glob", extra]), extra)
        self.assertTrue(reviewer_tool_problems(["fs_read", "grep"]))

    @unittest.skipUnless(shutil.which("git"), "git is not available")
    def test_git_list_keeps_a_name_git_would_quote(self):
        subprocess.run(["git", "init", "-q", self.tmp], check=True, capture_output=True)
        self.put("plain.md")
        self.put("tab\tname.md", "a " + EM + " b")
        names = list_files(self.tmp)
        self.assertIn("tab\tname.md", names)
        self.assertEqual(dash_hits(self.tmp, names), ["tab\tname.md"])

    def test_unreadable_listed_file_is_reported(self):
        self.put("ok.md")
        self.put("locked.md", "a " + EM + " b")
        real_open = open

        def fake_open(path, *args, **kwargs):
            if os.path.basename(str(path)) == "locked.md":
                raise PermissionError(13, "Permission denied", path)
            return real_open(path, *args, **kwargs)

        with mock.patch("builtins.open", fake_open):
            hits = dash_hits(self.tmp, ["ok.md", "locked.md"])
        self.assertEqual(hits, ["locked.md"])

    def test_named_paths_include_page_and_icon_files(self):
        app = {
            "agents": ["agents/a.json"],
            "iconPath": "assets/icon.png",
            "ui": {"entry": "dist/index.mjs",
                   "pages": [{"route": "/apps/x", "entryPoint": "dist/page.mjs",
                              "iconUrl": "img/on.svg", "iconInactiveUrl": "img/off.svg"}]},
        }
        self.assertEqual(sorted(named_paths(app)), sorted([
            "agents/a.json", "assets/icon.png", os.path.join("ui", "dist/index.mjs"),
            os.path.join("ui", "dist/page.mjs"), os.path.join("ui", "img/on.svg"),
            os.path.join("ui", "img/off.svg"),
        ]))

    def test_missing_page_entry_point_is_reported(self):
        self.put("agents/a.json", "{}")
        app = {"agents": ["agents/a.json"],
               "ui": {"pages": [{"route": "/apps/x", "entryPoint": "dist/page.mjs"}]}}
        self.assertEqual(missing_paths(self.tmp, app), [os.path.join("ui", "dist/page.mjs")])


class ManifestPathCheckTest(unittest.TestCase):
    """Task 10.1, automated part: app.json sits at the repo root and every path
    it names is relative and exists. The live install is not covered here."""

    def setUp(self):
        self.tmp = os.path.realpath(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.tmp, True)

    def put(self, rel, text="{}\n"):
        path = os.path.join(self.tmp, rel)
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, "w", encoding="utf-8") as fh:
            fh.write(text)

    def test_app_json_is_at_the_repo_root(self):
        self.assertTrue(os.path.isfile(os.path.join(ROOT, "app.json")))

    def test_real_manifest_has_no_path_problems(self):
        self.assertEqual(path_problems(ROOT, load_json("app.json")), [])

    def test_real_manifest_has_no_workflows_key(self):
        self.assertNotIn("workflows", load_json("app.json"))

    def test_good_manifest_copy_passes(self):
        self.put("agents/a.json")
        self.put("ui/page.mjs", "")
        app = {"agents": ["agents/a.json"],
               "ui": {"pages": [{"route": "/apps/x", "entryPoint": "page.mjs"}]}}
        self.assertEqual(path_problems(self.tmp, app), [])

    def test_missing_path_is_reported(self):
        app = {"agents": ["agents/gone.json"]}
        problems = path_problems(self.tmp, app)
        self.assertEqual(len(problems), 1)
        self.assertIn("agents/gone.json", problems[0])
        self.assertIn("does not exist", problems[0])

    def test_absolute_path_is_reported_even_when_the_file_exists(self):
        self.put("agents/a.json")
        absolute = os.path.join(self.tmp, "agents", "a.json")
        problems = path_problems(self.tmp, {"agents": [absolute]})
        self.assertEqual(len(problems), 1)
        self.assertIn("not relative", problems[0])

    def test_home_relative_path_is_reported(self):
        problems = path_problems(self.tmp, {"agents": ["~/a.json"]})
        self.assertTrue(any("not relative" in p for p in problems))

    def test_path_that_leaves_the_repo_is_reported(self):
        # A unique parent holds both the repo fixture and the outside file, so
        # nothing is written into the shared temp dir.
        parent = os.path.realpath(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, parent, True)
        repo = os.path.join(parent, "repo")
        os.makedirs(os.path.join(repo, "agents"))
        for rel in (os.path.join(repo, "agents", "a.json"), os.path.join(parent, "outside.json")):
            with open(rel, "w", encoding="utf-8") as fh:
                fh.write("{}")
        problems = path_problems(repo, {"agents": ["../outside.json"]})
        self.assertTrue(any(".. segment" in p for p in problems), problems)

    @unittest.skipUnless(hasattr(os, "symlink"), "symlinks are not available")
    def test_symlink_that_leaves_the_repo_is_reported(self):
        parent = os.path.realpath(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, parent, True)
        repo = os.path.join(parent, "repo")
        os.makedirs(os.path.join(repo, "agents"))
        with open(os.path.join(parent, "outside.json"), "w", encoding="utf-8") as fh:
            fh.write("{}")
        try:
            os.symlink(os.path.join(parent, "outside.json"), os.path.join(repo, "agents", "link.json"))
        except OSError:
            self.skipTest("cannot create a symlink here")
        problems = path_problems(repo, {"agents": ["agents/link.json"]})
        self.assertTrue(any("outside the repo" in p for p in problems), problems)

    def test_ui_startup_and_loading_logo_are_checked_relative_to_ui(self):
        app = {"ui": {"startup": "boot.mjs", "loading": {"layout": "page", "logo": "img/logo.svg"}}}
        problems = path_problems(self.tmp, app)
        self.assertEqual(len(problems), 2, problems)
        self.assertTrue(any("ui/boot.mjs" in p and "does not exist" in p for p in problems))
        self.assertTrue(any("ui/img/logo.svg" in p and "does not exist" in p for p in problems))
        self.put("ui/boot.mjs", "")
        self.put("ui/img/logo.svg", "")
        self.assertEqual(path_problems(self.tmp, app), [])

    def test_every_path_bearing_field_is_named_with_its_base(self):
        entry = lambda name: {"id": "x", "entry": name}  # noqa: E731
        app = {
            "agents": ["agents/a.json"], "skills": ["skills/s"], "sops": ["sops/p.md"],
            "iconPath": "assets/i.png", "iconPathDark": "assets/d.png",
            "heroImage": "ui/h1.svg", "heroImageDark": "ui/h2.svg",
            "heroImageDetail": "ui/h3.svg", "heroImageDetailDark": "ui/h4.svg",
            "screenshots": ["ui/s1.png"], "screenshotsDark": ["ui/s2.png"],
            "backend": {"entryPoint": "backend/server.py"},
            "ui": {
                "entry": "e.mjs", "startup": "st.mjs", "loading": {"logo": "lg.svg"},
                "pages": [{"entryPoint": "p.mjs", "iconUrl": "on.svg", "iconInactiveUrl": "off.svg"}],
            },
            "contributes": {
                "sessionControls": [{"id": "c", "entryPoint": "sc.mjs"}],
                "panelTabs": [entry("pt.mjs")], "linkPreviews": [entry("lp.mjs")],
                "messageActions": [entry("ma.mjs")], "linkOpen": [entry("lo.mjs")],
                "composerActions": [entry("ca.mjs")], "selectionActions": [entry("sa.mjs")],
            },
            "desktop": {"windows": [entry("w.mjs")]},
        }
        ui = lambda name: os.path.join("ui", name)  # noqa: E731
        expected = [
            "agents/a.json", "skills/s", "sops/p.md", "assets/i.png", "assets/d.png",
            "ui/h1.svg", "ui/h2.svg", "ui/h3.svg", "ui/h4.svg", "ui/s1.png", "ui/s2.png",
            "backend/server.py",
        ] + [ui(n) for n in (
            "e.mjs", "st.mjs", "lg.svg", "p.mjs", "on.svg", "off.svg", "sc.mjs", "pt.mjs",
            "lp.mjs", "ma.mjs", "lo.mjs", "ca.mjs", "sa.mjs", "w.mjs")]
        self.assertEqual(sorted(named_paths(app)), sorted(expected))

    def test_inner_dotdot_segment_is_reported_even_when_it_normalizes_inside(self):
        self.put("agents/crosscheck-builder.json")
        for bad in ("agents/../agents/crosscheck-builder.json",
                    "agents\\..\\agents\\crosscheck-builder.json"):
            problems = path_problems(self.tmp, {"agents": [bad]})
            self.assertTrue(any(".. segment" in p for p in problems), (bad, problems))
        problems = path_problems(self.tmp, {"ui": {"entry": "../ui/x.mjs"}})
        self.assertTrue(any(".. segment" in p for p in problems), problems)

    def test_double_dot_inside_a_file_name_is_not_a_segment(self):
        self.put("agents/a..b.json")
        self.assertEqual(path_problems(self.tmp, {"agents": ["agents/a..b.json"]}), [])

    def test_non_string_entries_are_reported(self):
        cases = [
            {"agents": [123]},
            {"agents": [None]},
            {"agents": "agents/a.json"},
            {"iconPath": 5},
            {"iconPathDark": ["x"]},
            {"ui": {"entry": 7}},
            {"ui": {"startup": {}}},
            {"ui": {"loading": {"logo": 3}}},
            {"ui": {"pages": ["page"]}},
            {"ui": {"pages": [{"entryPoint": 7}]}},
            {"ui": {"pages": "x"}},
            {"contributes": {"panelTabs": [5]}},
        ]
        for app in cases:
            problems = path_problems(self.tmp, app)
            self.assertTrue(problems, app)

    def test_empty_and_dot_paths_are_reported(self):
        self.put("agents/a.json")
        self.put("ui/p.mjs", "")
        cases = [
            {"agents": [""]}, {"agents": ["."]}, {"agents": ["./"]}, {"agents": ["./."]},
            {"iconPath": ""}, {"ui": {"entry": ""}}, {"ui": {"entry": "."}},
        ]
        for app in cases:
            problems = path_problems(self.tmp, app)
            self.assertTrue(any("empty or the repo root" in p for p in problems), (app, problems))
        self.assertEqual(path_problems(self.tmp, {"agents": ["agents/./a.json"]}), [])

    def test_windows_drive_and_root_paths_are_reported_even_when_a_file_has_that_name(self):
        # Crew 0.14.0 refuses any path with a Windows drive or root (PureWindowsPath
        # drive or root). On Linux these are ordinary file names, so make them exist.
        cases = ["C:/agents/a.json", "C:a.json", "c:\\agents\\a.json", "/agents/a.json",
                 "\\agents\\a.json", "\\\\host\\share\\a.json"]
        for bad in cases:
            self.put(bad.replace("\\", "/").lstrip("/") if bad[0] in "/\\" else bad)
            problems = path_problems(self.tmp, {"agents": [bad]})
            self.assertTrue(any("not relative" in p for p in problems), (bad, problems))
        problems = path_problems(self.tmp, {"ui": {"entry": "C:a.json"}})
        self.assertTrue(any("not relative" in p for p in problems), problems)

    def test_nul_byte_path_is_reported_not_raised(self):
        self.put("agents/a.json")
        for app in ({"agents": ["agents/a.json\0x"]}, {"ui": {"entry": "a\0b.mjs"}}):
            problems = path_problems(self.tmp, app)
            self.assertTrue(problems, app)

    def test_workflows_key_is_reported(self):
        self.put("agents/a.json")
        app = {"agents": ["agents/a.json"], "workflows": ["workflows/x.py"]}
        problems = path_problems(self.tmp, app)
        self.assertTrue(any("workflows" in p for p in problems))


class DashTest(unittest.TestCase):
    def test_no_file_in_the_file_list_has_a_dash(self):
        names = list_files(ROOT)
        self.assertTrue(names)
        self.assertEqual(dash_hits(ROOT, names), [])


CLI_COMMANDS = ["next-task", "gate", "fingerprint", "review-prompt", "parse-verdict", "mark-done",
                "ledger-append", "ledger-credits"]
OLD_RULES = [
    "never commit, push or merge",
    "only after the person clearly says yes",
    "never pass message to session_create",
    "use since",
    "python3 -m crosscheck.cli",
    "only the task, the cited requirements and the diff, never the builder chat",
    "verdict: pass",
    "verdict: needs_changes",
    "never a pass",
    "one fix round per task",
    "needs_human",
    "say only what ran",
    "name the limits",
    "experimental",
    "always name both agent and backend",
]


class ConductorPromptTest(unittest.TestCase):
    """Task 7.3: the fallback prompt matches the final command names."""

    def prompt(self):
        return load_json("agents/crosscheck-conductor.json")["prompt"]

    def test_prompt_names_the_session_tools_agent_and_backend(self):
        text = self.prompt()
        for word in ("session_create", "session_send", "session_read_message", "agent", "backend"):
            self.assertIn(word, text)

    def test_prompt_names_all_eight_cli_commands(self):
        text = self.prompt()
        for name in CLI_COMMANDS:
            self.assertIn(name, text)

    def test_prompt_names_the_conductor_mode_agent_and_says_others_may_be_recorded(self):
        text = self.prompt()
        self.assertIn("`default`", text)
        self.assertIn("install task may record others", text)

    def test_prompt_keeps_every_earlier_rule(self):
        text = self.prompt().lower()
        for phrase in OLD_RULES:
            self.assertIn(phrase, text)

    def test_prompt_has_no_dash_characters(self):
        text = self.prompt()
        self.assertNotIn(EM, text)
        self.assertNotIn(EN, text)


class ConductorOrderTest(unittest.TestCase):
    """Codex review round 1: the fallback runs the same loop as the saved workflow."""

    def sequence(self):
        text = load_json("agents/crosscheck-conductor.json")["prompt"]
        self.assertIn("Sequence:", text)
        return text.split("Sequence:", 1)[1]

    def steps(self):
        return [line for line in self.sequence().split("\n") if line[:1].isdigit()]

    def test_next_task_runs_before_any_worker_starts(self):
        steps = self.steps()
        self.assertIn("next-task", steps[0])
        self.assertNotIn("session_create", steps[0])
        self.assertIn("no worker", steps[0].lower())
        for word in ("outcome", "error"):
            self.assertIn(word, steps[0])

    def test_follow_up_review_is_fingerprinted_too(self):
        follow = [s for s in self.steps() if "follow-up" in s]
        self.assertEqual(len(follow), 1)
        self.assertIn("fingerprint", follow[0])
        self.assertIn("tree_changed", follow[0])

    def test_every_command_input_names_repo(self):
        text = load_json("agents/crosscheck-conductor.json")["prompt"]
        for name in CLI_COMMANDS:
            lines = [x for x in text.split("\n") if x.startswith("- " + name + ":")]
            self.assertEqual(len(lines), 1, name)
            self.assertIn("repo", lines[0], name)

    def test_a_command_error_ends_the_run(self):
        text = self.sequence().lower()
        self.assertIn("a command that prints an error", text)


if __name__ == "__main__":
    unittest.main()
