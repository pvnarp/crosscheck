"""Tests for workflows/crosscheck_loop.py, run against a fake ctx and a fake command runner.

The script is loaded by path, checked against a copy of Crew's workflow sandbox rules, then executed
with only the builtins the Crew runtime offers. No real git, no .git needed, no network, no kiro_crew.
"""
import ast
import asyncio
import builtins
import json
import os
import shutil
import tempfile
import unittest

from crosscheck import gate_step
from crosscheck import review as review_mod

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SCRIPT = os.path.join(ROOT, "workflows", "crosscheck_loop.py")

BANNED_NAMES = {"eval", "exec", "compile", "open", "input", "globals", "locals", "vars", "getattr",
                "setattr", "delattr", "breakpoint", "memoryview"}
BUILTIN_NAMES = ("abs all any bool dict enumerate filter float frozenset int isinstance issubclass "
                 "len list map max min range repr reversed round set sorted str sum tuple zip "
                 "Exception BaseException ValueError TypeError KeyError IndexError RuntimeError "
                 "StopIteration StopAsyncIteration ArithmeticError ZeroDivisionError AttributeError "
                 "LookupError AssertionError NotImplementedError OverflowError RecursionError "
                 "TimeoutError").split()
NOW = "2026-11-30T14:12:14Z"
RUN_ID = "run-20261130141214"


class BudgetExceeded(Exception):
    """Stands in for Crew's BudgetExceeded, which the sandbox does not export."""


def read_source():
    with open(SCRIPT, encoding="utf-8") as fh:
        return fh.read()


def sandbox_problems(source):
    """A copy of the Crew 0.13.1 sandbox rules the script must obey."""
    tree = ast.parse(source)
    problems = []
    for node in ast.walk(tree):
        if isinstance(node, (ast.Import, ast.ImportFrom)):
            problems.append("import")
        name = None
        if isinstance(node, ast.Name):
            name = node.id
        elif isinstance(node, ast.Attribute):
            name = node.attr
        if name is not None:
            if name.startswith("__") and name.endswith("__"):
                problems.append("dunder " + name)
            if name in BANNED_NAMES:
                problems.append("banned " + name)
    return problems


def load_namespace():
    source = read_source()
    safe = {n: getattr(builtins, n) for n in BUILTIN_NAMES}
    ns = {"__builtins__": safe}
    exec(compile(source, SCRIPT, "exec"), ns)
    return ns


class SandboxTest(unittest.TestCase):
    def test_source_obeys_sandbox_rules(self):
        self.assertEqual(sandbox_problems(read_source()), [])

    def test_meta_is_a_pure_literal(self):
        tree = ast.parse(read_source())
        metas = [n for n in tree.body if isinstance(n, ast.Assign)
                 and any(isinstance(t, ast.Name) and t.id == "META" for t in n.targets)]
        self.assertEqual(len(metas), 1)
        meta = ast.literal_eval(metas[0].value)
        self.assertEqual(meta["name"], "crosscheck-loop")
        self.assertTrue(isinstance(meta["description"], str) and meta["description"].strip())
        self.assertTrue(meta["phases"])

    def test_has_async_workflow_taking_ctx(self):
        tree = ast.parse(read_source())
        fns = [n for n in tree.body if isinstance(n, ast.AsyncFunctionDef) and n.name == "workflow"]
        self.assertEqual(len(fns), 1)
        self.assertEqual([a.arg for a in fns[0].args.args], ["ctx"])

    def test_source_has_no_dash_characters(self):
        text = read_source()
        self.assertNotIn("\u2014", text)
        self.assertNotIn("\u2013", text)

    def test_loads_with_only_the_runtime_builtins(self):
        ns = load_namespace()
        self.assertTrue(callable(ns["workflow"]))
        self.assertTrue(callable(ns["to_json"]))


class ToJsonTest(unittest.TestCase):
    def setUp(self):
        self.to_json = load_namespace()["to_json"]

    def roundtrip(self, value):
        text = self.to_json(value)
        self.assertIsInstance(text, str)
        self.assertNotIn("\n", text)
        self.assertEqual(json.loads(text), value)

    def test_quotes_and_backslashes(self):
        for s in ['a"b', "a\\b", '\\"', '"\\', "\\\\n", '{"k": "v"}']:
            self.roundtrip(s)

    def test_every_control_character(self):
        for i in range(32):
            self.roundtrip("x" + chr(i) + "y")
        self.roundtrip("".join(chr(i) for i in range(32)))

    def test_non_ascii_text(self):
        for s in ["caf\u00e9", "\u2603", "\U0001F600", "\u4e2d\u6587", "\u00a0", "\u007f"]:
            self.roundtrip(s)

    def test_hyphens(self):
        for s in ["--", "-", "a -- b - c", "---"]:
            self.roundtrip(s)

    def test_scalars(self):
        for v in [None, True, False, 0, 7, -3, 1.5, -2.25, 0.0, "", "plain"]:
            self.roundtrip(v)

    def test_containers_and_nesting(self):
        self.roundtrip({})
        self.roundtrip([])
        self.roundtrip({"a": [1, 2, {"b": None}], "c\"d": {"e\\": "f\ng"}, "t": True})
        self.roundtrip(["x", ["y", ["z"]], {"k": 1.5}])

    def test_a_task_dict(self):
        self.roundtrip({"task": {"id": "7", "text": "- [ ] 7. A\n  - [ ] 7.1 \"B\"\n", "n": [1, 2]},
                        "diff": "--- a\n+++ b\n@@ -1 +1 @@\n-x\\y\n+z\t\"w\"\n"})


TASK = {
    "id": "7",
    "title": "Workflow script and conductor fallback",
    "text": "- [ ] 7. Workflow script and conductor fallback\n  - [ ] 7.1 Write tests first\n"
            "  - [ ] 7.2 Write the script\n  - [ ] 7.3 Finish the prompt\n",
    "requirement_ids": ["2.1", "4.1"],
    "requirement_text": "Requirement 2: Build the task\n2.1 WHEN a task is selected, build it.",
    "subtask_ids": ["7.1", "7.2", "7.3"],
}
NEXT_TASK = {"branch": "iac-703", "repo": "/r", "task": TASK}
GATE_OK = {"status": "passed", "exit_code": 0, "output_tail": "OK", "diff": "DIFF-1"}
GATE_BAD = {"status": "failed", "exit_code": 1, "output_tail": "FAIL: test_x", "diff": ""}
PASS_TEXT = "No findings, one nit in a.py line 3.\nVERDICT: PASS"
NC_TEXT = "- a.py line 3: off by one\nVERDICT: NEEDS_CHANGES"
NO_VERDICT = "I looked at it and it seems fine."


def pick(seq, index):
    return seq[min(index, len(seq) - 1)]


class FakeCtx:
    def __init__(self, scenario):
        self.s = scenario
        self.args = dict(scenario.args)
        self.now = NOW
        self.calls = []
        self.phases = []
        self.logs = []
        self.approvals = []
        self.counts = {}

    def phase(self, name):
        self.phases.append(name)

    def log(self, message, *rest, **kw):
        self.logs.append(str(message))

    async def approve(self, prompt, *rest, **kw):
        self.approvals.append(prompt)
        self.calls.append({"kind": "approve", "name": "approve", "prompt": prompt, "kw": kw})
        if isinstance(self.s.approve, Exception):
            raise self.s.approve
        return self.s.approve

    async def agent(self, prompt, **kw):
        label = kw["label"]
        if label.startswith("cmd "):
            return self.command(label[4:], prompt, kw)
        kind = label.split()[0]
        call = {"kind": kind, "name": label, "prompt": prompt, "kw": kw}
        self.calls.append(call)
        index = self.counts.get(kind, 0)
        self.counts[kind] = index + 1
        seq = {"build": self.s.builds, "fix": self.s.fixes, "review": self.s.reviews}[kind]
        reply = pick(seq, index)
        if kind == "review" and self.s.on_review is not None:
            self.s.on_review(index)
        if isinstance(reply, Exception):
            raise reply
        return reply

    def command(self, name, prompt, kw):
        lines = [x for x in prompt.split("\n") if x.startswith("{")]
        data = json.loads(lines[-1]) if lines else None
        call = {"kind": "cmd", "name": name, "prompt": prompt, "kw": kw, "input": data}
        self.calls.append(call)
        index = self.counts.get("cmd:" + name, 0)
        self.counts["cmd:" + name] = index + 1
        override = self.s.overrides.get(name)
        if override is not None:
            return override(data, index)
        return self.s.default_command(name, data, index)


class Scenario:
    def __init__(self, **kw):
        self.args = {"repo": "/r/sub", "spec": ".kiro/specs/crosscheck",
                     "check_command": "python3 -m unittest", "app_dir": "/app"}
        self.args.update(kw.pop("args", {}))
        self.next_task = kw.pop("next_task", NEXT_TASK)
        self.gates = kw.pop("gates", [GATE_OK])
        self.builds = kw.pop("builds", ["built"])
        self.fixes = kw.pop("fixes", ["fixed"])
        self.reviews = kw.pop("reviews", [PASS_TEXT])
        self.fps = kw.pop("fps", ["d1"])
        self.approve = kw.pop("approve", True)
        self.overrides = kw.pop("overrides", {})
        self.on_review = kw.pop("on_review", None)
        assert not kw, kw
        self.events = []
        self.ctx = None
        self.result = None

    def default_command(self, name, data, index):
        if name == "next-task":
            return self.next_task
        if name == "gate":
            return pick(self.gates, index)
        if name == "fingerprint":
            fp = self.fps(index) if callable(self.fps) else pick(self.fps, index)
            return {"digest": fp}
        if name == "review-prompt":
            return {"prompt": "REVIEW-PROMPT\n" + data["diff"]}
        if name == "parse-verdict":
            verdict, findings = review_mod.parse_verdict(data["text"])
            return {"verdict": verdict, "findings": findings}
        if name == "mark-done":
            return {"ticked": ["7", "7.1", "7.2", "7.3"]}
        if name == "ledger-append":
            self.events.append({k: v for k, v in data.items() if k != "repo"})
            return {"ok": True}
        raise AssertionError("unexpected command " + name)

    def run(self):
        ns = load_namespace()
        self.ctx = FakeCtx(self)
        self.result = asyncio.run(ns["workflow"](self.ctx))
        return self

    # views
    def of(self, kind):
        return [c for c in self.ctx.calls if c["kind"] == kind]

    def cmds(self, name):
        return [c for c in self.ctx.calls if c["kind"] == "cmd" and c["name"] == name]

    def order(self):
        """Chronological tokens, without ledger-append and the two pure parsing commands."""
        skip = ("cmd:ledger-append", "cmd:review-prompt", "cmd:parse-verdict")
        toks = [c["kind"] if c["kind"] != "cmd" else "cmd:" + c["name"] for c in self.ctx.calls]
        return [t for t in toks if t not in skip]

    def steps(self, step):
        return [e for e in self.events if e["kind"] == "step" and e["step"] == step]


def ok_flow(**kw):
    return Scenario(**kw).run()


class FlowTest(unittest.TestCase):
    def test_clean_pass_in_round_1(self):
        s = Scenario().run()
        self.assertEqual(s.result, {"outcome": "approved", "reason": None, "run_id": RUN_ID,
                                    "task_id": "7"})
        self.assertEqual(s.order(), ["cmd:next-task", "build", "cmd:gate", "cmd:fingerprint",
                                     "review", "cmd:fingerprint", "approve", "cmd:mark-done"])
        self.assertEqual(len(s.of("fix")), 0)
        done = s.cmds("mark-done")
        self.assertEqual(len(done), 1)
        self.assertEqual(done[0]["input"]["task_id"], "7")
        self.assertEqual(done[0]["input"]["repo"], "/r")
        self.assertEqual(done[0]["input"]["spec"], ".kiro/specs/crosscheck")

    def test_approval_prompt_shows_task_gate_verdict_and_findings(self):
        s = Scenario().run()
        self.assertEqual(len(s.ctx.approvals), 1)
        text = s.ctx.approvals[0]
        for part in (TASK["title"], "passed", "PASS", "one nit in a.py line 3"):
            self.assertIn(part, text)

    def test_repo_comes_from_next_task_output(self):
        s = Scenario().run()
        first = s.cmds("next-task")[0]["input"]
        self.assertEqual(first["repo"], "/r/sub")
        self.assertEqual(first["spec"], ".kiro/specs/crosscheck")
        for call in s.ctx.calls[1:]:
            if call["kind"] == "cmd" and call["name"] != "ledger-append":
                self.assertEqual(call["input"]["repo"], "/r", call["name"])
            if call["kind"] in ("build", "fix", "review"):
                self.assertEqual(call["kw"]["cwd"], "/r", call["kind"])
        self.assertEqual(s.cmds("gate")[0]["input"]["check_command"], "python3 -m unittest")

    def test_builder_step_uses_kiro_and_the_task_text(self):
        s = Scenario().run()
        build = s.of("build")
        self.assertEqual(len(build), 1)
        self.assertEqual(build[0]["kw"]["backend"], "kiro")
        self.assertEqual(build[0]["kw"]["agent"], "kirocrew")
        self.assertIn(TASK["text"], build[0]["prompt"])

    def test_review_step_uses_reviewer_argument_isolated(self):
        s = Scenario().run()
        review = s.of("review")[0]
        self.assertEqual(review["kw"]["backend"], "codex")
        self.assertEqual(review["kw"]["agent"], "default")
        self.assertIsNone(review["kw"].get("session"))
        self.assertEqual(review["prompt"], "REVIEW-PROMPT\nDIFF-1")
        rp = s.cmds("review-prompt")[0]["input"]
        self.assertEqual(rp["task"], TASK)
        self.assertEqual(rp["diff"], "DIFF-1")
        self.assertEqual(s.cmds("parse-verdict")[0]["input"]["text"], PASS_TEXT)

    def test_agent_names_come_from_args(self):
        s = Scenario(args={"builder_agent": "b1", "command_agent": "c1",
                           "reviewer_agent": "r1"}).run()
        self.assertEqual(s.of("build")[0]["kw"]["agent"], "b1")
        self.assertEqual(s.of("review")[0]["kw"]["agent"], "r1")
        for call in s.ctx.calls:
            if call["kind"] == "cmd":
                self.assertEqual(call["kw"]["agent"], "c1")

    def test_command_steps_are_overhead_kiro_steps(self):
        s = Scenario().run()
        cmds = [c for c in s.ctx.calls if c["kind"] == "cmd"]
        self.assertTrue(cmds)
        for call in cmds:
            self.assertEqual(call["kw"]["agent"], "kirocrew")
            self.assertEqual(call["kw"]["backend"], "kiro")
            self.assertEqual(call["kw"]["phase"], "overhead")
            self.assertEqual(call["kw"]["schema"], {"type": "object"})
            self.assertEqual(call["kw"]["label"], "cmd " + call["name"])
            self.assertIn("python3 -m crosscheck.cli " + call["name"], call["prompt"])
            self.assertIsInstance(call["input"], dict)

    def test_reviewer_claude_is_replaced_when_claude_ok_is_false(self):
        for args in ({"reviewer": "claude"}, {"reviewer": "claude", "claude_ok": False}):
            s = Scenario(args=args).run()
            self.assertEqual(s.of("review")[0]["kw"]["backend"], "codex")
            self.assertTrue(any("claude" in m and "codex" in m for m in s.ctx.logs), s.ctx.logs)
            self.assertEqual(s.result["outcome"], "approved")
            started = [e for e in s.events if e["kind"] == "run_started"][0]
            self.assertEqual(started["reviewer"], "codex")

    def test_reviewer_claude_is_kept_when_claude_ok_is_true(self):
        s = Scenario(args={"reviewer": "claude", "claude_ok": True}).run()
        self.assertEqual(s.of("review")[0]["kw"]["backend"], "claude")

    def test_reviewer_codex_is_kept(self):
        s = Scenario(args={"reviewer": "codex", "claude_ok": True}).run()
        self.assertEqual(s.of("review")[0]["kw"]["backend"], "codex")

    def test_other_reviewer_values_end_before_any_worker(self):
        for value in ("kiro", "gpt", ""):
            s = Scenario(args={"reviewer": value}).run()
            self.assertEqual(s.result["outcome"], "failed", value)
            self.assertEqual(s.result["reason"], "bad_reviewer", value)
            for kind in ("build", "fix", "review", "approve"):
                self.assertEqual(s.of(kind), [], value)
            self.assertEqual(s.cmds("mark-done"), [])

    def test_needs_changes_then_fix_then_pass(self):
        s = Scenario(reviews=[NC_TEXT, PASS_TEXT], gates=[GATE_OK, GATE_OK]).run()
        self.assertEqual(s.result["outcome"], "approved")
        self.assertEqual(s.order(), [
            "cmd:next-task", "build", "cmd:gate", "cmd:fingerprint", "review", "cmd:fingerprint",
            "fix", "cmd:gate", "cmd:fingerprint", "review", "cmd:fingerprint", "approve",
            "cmd:mark-done"])
        fix = s.of("fix")
        self.assertEqual(len(fix), 1)
        self.assertEqual(fix[0]["kw"]["backend"], "kiro")
        self.assertEqual(fix[0]["kw"]["agent"], "kirocrew")
        self.assertEqual(fix[0]["kw"]["cwd"], "/r")
        self.assertIn("a.py line 3: off by one", fix[0]["prompt"])
        self.assertIn("failing test first", fix[0]["prompt"])

    def test_gate_fail_then_fix_then_pass_has_no_reviewer_in_round_1(self):
        s = Scenario(gates=[GATE_BAD, GATE_OK]).run()
        self.assertEqual(s.result["outcome"], "approved")
        self.assertEqual(s.order(), [
            "cmd:next-task", "build", "cmd:gate", "fix", "cmd:gate", "cmd:fingerprint", "review",
            "cmd:fingerprint", "approve", "cmd:mark-done"])
        fix = s.of("fix")[0]
        self.assertIn("FAIL: test_x", fix["prompt"])
        self.assertIn("failing test first", fix["prompt"])
        self.assertEqual(fix["kw"]["backend"], "kiro")

    def test_round_2_not_clean_ends_needs_human_with_no_approval(self):
        cases = {
            "nc then nc": dict(reviews=[NC_TEXT, NC_TEXT], gates=[GATE_OK, GATE_OK]),
            "gate fail twice": dict(gates=[GATE_BAD, GATE_BAD]),
            "nc then gate fail": dict(reviews=[NC_TEXT], gates=[GATE_OK, GATE_BAD]),
            "gate fail then nc": dict(reviews=[NC_TEXT], gates=[GATE_BAD, GATE_OK]),
        }
        for name, kw in cases.items():
            s = Scenario(**kw).run()
            self.assertEqual(s.result["outcome"], "needs_human", name)
            self.assertEqual(len(s.of("fix")), 1, name)
            self.assertEqual(s.of("approve"), [], name)
            self.assertEqual(s.cmds("mark-done"), [], name)
            self.assertEqual(len(s.cmds("gate")), 2, name)

    def test_never_more_than_one_fix_step(self):
        s = Scenario(reviews=[NC_TEXT], gates=[GATE_BAD], builds=["b"], fixes=["f"]).run()
        self.assertEqual(len(s.of("fix")), 1)
        self.assertEqual(len(s.of("build")), 1)

    def test_approval_false_ends_rejected_and_ticks_nothing(self):
        s = Scenario(approve=False).run()
        self.assertEqual(s.result["outcome"], "rejected")
        self.assertEqual(s.cmds("mark-done"), [])
        self.assertEqual(len(s.of("approve")), 1)
        approvals = [e for e in s.events if e["kind"] == "approval"]
        self.assertEqual([(e["decision"], e["by"]) for e in approvals], [("rejected", "human")])

    def test_approval_true_ticks_once_and_records_it(self):
        s = Scenario(approve=True).run()
        self.assertEqual(len(s.cmds("mark-done")), 1)
        approvals = [e for e in s.events if e["kind"] == "approval"]
        self.assertEqual([(e["decision"], e["by"]) for e in approvals], [("approved", "human")])
        kinds = [e["kind"] for e in s.events]
        self.assertLess(kinds.index("approval"), kinds.index("run_finished"))

    def test_approval_not_wired_ends_needs_human(self):
        s = Scenario(approve=RuntimeError("no approval port")).run()
        self.assertEqual(s.result["outcome"], "needs_human")
        self.assertEqual(s.result["reason"], "approval_unavailable")
        self.assertEqual(s.cmds("mark-done"), [])

    def test_next_task_outcome_or_error_is_returned_as_is_with_no_ledger(self):
        for reply in ({"outcome": "no_open_task", "branch": "b", "repo": "/r"},
                      {"outcome": "wrong_branch", "branch": "main", "repo": "/r"},
                      {"error": "missing_spec_file", "message": "x"}):
            s = Scenario(next_task=reply).run()
            self.assertEqual(s.result, reply)
            self.assertEqual(s.events, [])
            for kind in ("build", "fix", "review", "approve"):
                self.assertEqual(s.of(kind), [])


class VerdictTest(unittest.TestCase):
    def test_no_verdict_gets_one_follow_up_then_needs_human(self):
        s = Scenario(reviews=[NO_VERDICT, "Still no line."]).run()
        self.assertEqual(s.result["outcome"], "needs_human")
        reviews = s.of("review")
        self.assertEqual(len(reviews), 2)
        self.assertEqual(s.of("fix"), [])
        self.assertEqual(s.of("approve"), [])
        self.assertEqual(s.cmds("mark-done"), [])
        self.assertEqual(len(s.cmds("fingerprint")), 4)
        follow = reviews[1]
        self.assertEqual(follow["kw"]["backend"], "codex")
        self.assertIsNone(follow["kw"].get("session"))
        self.assertIn("REVIEW-PROMPT\nDIFF-1", follow["prompt"])
        self.assertIn(NO_VERDICT, follow["prompt"])
        self.assertLess(follow["prompt"].index("REVIEW-PROMPT"), follow["prompt"].index(NO_VERDICT))
        self.assertIn("VERDICT: PASS", follow["prompt"])
        last = s.steps("review")[-1]
        self.assertEqual(last["verdict"], "none")
        self.assertEqual(last["status"], "no_verdict")

    def test_follow_up_with_a_verdict_goes_on_as_normal(self):
        s = Scenario(reviews=[NO_VERDICT, PASS_TEXT]).run()
        self.assertEqual(s.result["outcome"], "approved")
        self.assertEqual(len(s.of("review")), 2)
        self.assertEqual(len(s.of("approve")), 1)
        self.assertEqual(len(s.of("fix")), 0)

    def test_follow_up_with_needs_changes_leads_to_the_one_fix(self):
        s = Scenario(reviews=[NO_VERDICT, NC_TEXT, PASS_TEXT], gates=[GATE_OK, GATE_OK]).run()
        self.assertEqual(s.result["outcome"], "approved")
        self.assertEqual(len(s.of("fix")), 1)
        self.assertEqual(len(s.of("review")), 3)

    def test_missing_verdict_is_never_a_pass(self):
        s = Scenario(reviews=[NO_VERDICT, "VERDICT: pass"]).run()
        self.assertEqual(s.result["outcome"], "needs_human")
        self.assertEqual(s.of("approve"), [])

    def test_no_verdict_in_round_2_ends_needs_human(self):
        s = Scenario(reviews=[NC_TEXT, NO_VERDICT, NO_VERDICT], gates=[GATE_OK, GATE_OK]).run()
        self.assertEqual(s.result["outcome"], "needs_human")
        self.assertEqual(len(s.of("fix")), 1)
        self.assertEqual(s.of("approve"), [])


class TreeTest(unittest.TestCase):
    def tree_scenario(self, effect, **kw):
        tmp = os.path.realpath(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, tmp, True)
        with open(os.path.join(tmp, "a.py"), "w", encoding="utf-8") as fh:
            fh.write("x = 1\n")

        def runner(args, cwd):
            names = []
            for base, dirs, files in os.walk(tmp):
                dirs[:] = [d for d in dirs if d != ".claude"]
                for f in files:
                    names.append(os.path.relpath(os.path.join(base, f), tmp))
            return "\0".join(names) + "\0"

        def fingerprint(data, index):
            return {"digest": gate_step.fingerprint(tmp, runner)}

        return Scenario(overrides={"fingerprint": fingerprint},
                        on_review=lambda index: effect(tmp, index), **kw)

    def test_changed_tracked_file_discards_the_review(self):
        def effect(tmp, index):
            with open(os.path.join(tmp, "a.py"), "a", encoding="utf-8") as fh:
                fh.write("x = 2\n")
        s = self.tree_scenario(effect).run()
        self.assertEqual(s.result["outcome"], "failed")
        self.assertEqual(s.result["reason"], "tree_changed")
        self.assertEqual(s.cmds("parse-verdict"), [])
        self.assertEqual(s.of("approve"), [])
        self.assertEqual(s.of("fix"), [])
        self.assertEqual(s.cmds("mark-done"), [])
        review = s.steps("review")[-1]
        self.assertEqual(review["status"], "failed")
        self.assertEqual(review["reason"], "tree_changed")

    def test_new_untracked_file_discards_the_review(self):
        def effect(tmp, index):
            with open(os.path.join(tmp, "new.py"), "w", encoding="utf-8") as fh:
                fh.write("y = 1\n")
        s = self.tree_scenario(effect).run()
        self.assertEqual(s.result["reason"], "tree_changed")

    def test_change_during_the_follow_up_discards_it(self):
        def effect(tmp, index):
            if index == 1:
                with open(os.path.join(tmp, "a.py"), "a", encoding="utf-8") as fh:
                    fh.write("z\n")
        s = self.tree_scenario(effect, reviews=[NO_VERDICT, PASS_TEXT]).run()
        self.assertEqual(s.result["outcome"], "failed")
        self.assertEqual(s.result["reason"], "tree_changed")
        self.assertEqual(s.of("approve"), [])

    def test_change_during_round_2_review_ends_failed(self):
        def effect(tmp, index):
            if index == 1:
                with open(os.path.join(tmp, "a.py"), "a", encoding="utf-8") as fh:
                    fh.write("z\n")
        s = self.tree_scenario(effect, reviews=[NC_TEXT, PASS_TEXT], gates=[GATE_OK, GATE_OK]).run()
        self.assertEqual(s.result["outcome"], "failed")
        self.assertEqual(s.result["reason"], "tree_changed")
        self.assertEqual(s.of("approve"), [])

    def test_harness_local_ignored_file_keeps_the_review(self):
        def effect(tmp, index):
            os.makedirs(os.path.join(tmp, ".claude"), exist_ok=True)
            with open(os.path.join(tmp, ".claude", "settings.local.json"), "w",
                      encoding="utf-8") as fh:
                fh.write("{}")
        s = self.tree_scenario(effect, args={"reviewer": "claude", "claude_ok": True}).run()
        self.assertEqual(s.result["outcome"], "approved")
        self.assertEqual(len(s.cmds("parse-verdict")), 1)
        self.assertEqual(len(s.of("approve")), 1)
        digests = [c for c in s.cmds("fingerprint")]
        self.assertEqual(len(digests), 2)

    def test_fingerprint_is_taken_before_and_after_the_review(self):
        s = Scenario().run()
        toks = s.order()
        i = toks.index("review")
        self.assertEqual(toks[i - 1], "cmd:fingerprint")
        self.assertEqual(toks[i + 1], "cmd:fingerprint")


class FailureTest(unittest.TestCase):
    def test_builder_none_ends_failed(self):
        s = Scenario(builds=[None]).run()
        self.assertEqual(s.result["outcome"], "failed")
        self.assertEqual(s.cmds("gate"), [])
        self.assertEqual(s.of("review"), [])
        build = s.steps("build")
        self.assertEqual([e["status"] for e in build], ["failed"])

    def test_fix_none_ends_failed(self):
        s = Scenario(gates=[GATE_BAD], fixes=[None]).run()
        self.assertEqual(s.result["outcome"], "failed")
        self.assertEqual(len(s.cmds("gate")), 1)
        self.assertEqual(s.of("approve"), [])

    def test_reviewer_none_ends_failed(self):
        s = Scenario(reviews=[None]).run()
        self.assertEqual(s.result["outcome"], "failed")
        self.assertEqual(s.of("approve"), [])
        self.assertEqual([e["status"] for e in s.steps("review")], ["failed"])

    def test_budget_exceeded_in_any_agent_step_ends_failed(self):
        cases = {
            "build": dict(builds=[BudgetExceeded("b")]),
            "fix": dict(gates=[GATE_BAD], fixes=[BudgetExceeded("b")]),
            "review": dict(reviews=[BudgetExceeded("b")]),
            "follow-up": dict(reviews=[NO_VERDICT, BudgetExceeded("b")]),
        }
        for name, kw in cases.items():
            s = Scenario(**kw).run()
            self.assertEqual(s.result["outcome"], "failed", name)
            self.assertEqual(s.result["reason"], "budget_exceeded", name)
            self.assertEqual(s.of("approve"), [], name)
            self.assertEqual(s.cmds("mark-done"), [], name)
            failed = [e for e in s.events if e["kind"] == "step" and e["status"] == "failed"]
            self.assertTrue(any(e.get("reason") == "budget_exceeded" for e in failed), name)

    def test_budget_exceeded_in_a_command_step_ends_failed(self):
        def boom(data, index):
            raise BudgetExceeded("gate")
        s = Scenario(overrides={"gate": boom}).run()
        self.assertEqual(s.result["outcome"], "failed")
        self.assertEqual(s.result["reason"], "budget_exceeded")
        self.assertEqual(s.of("review"), [])

    def test_command_step_returning_none_ends_failed(self):
        s = Scenario(overrides={"gate": lambda data, index: None}).run()
        self.assertEqual(s.result["outcome"], "failed")
        self.assertEqual(s.of("review"), [])
        self.assertEqual(s.of("approve"), [])

    def test_failed_ledger_append_ends_failed_with_ledger_write(self):
        def bad(kind):
            def handler(data, index):
                if index != 3:
                    return {"ok": True}
                if kind == "none":
                    return None
                if kind == "raise":
                    raise RuntimeError("disk full")
                return {"ok": False}
            return handler
        for kind in ("none", "raise", "not ok"):
            s = Scenario(overrides={"ledger-append": bad(kind)}).run()
            self.assertEqual(s.result["outcome"], "failed", kind)
            self.assertEqual(s.result["reason"], "ledger_write", kind)
            self.assertEqual(s.of("approve"), [], kind)
            self.assertEqual(s.cmds("mark-done"), [], kind)

    def test_failed_first_ledger_line_starts_no_worker(self):
        s = Scenario(overrides={"ledger-append": lambda d, i: {"ok": False}}).run()
        self.assertEqual(s.result["reason"], "ledger_write")
        self.assertEqual(s.of("build"), [])


STEP_NAMES = {"build", "gate", "review", "fix", "overhead"}
HARNESSES = {"kiro", "codex", "claude", "script"}
STATUSES = {"ok", "failed", "error", "skipped", "no_verdict"}
STEP_KEYS = {"kind", "schema", "run_id", "task_id", "step", "round", "harness", "model", "status",
             "started_at", "ended_at", "credits", "session_key"}


class LedgerTest(unittest.TestCase):
    def check_events(self, s):
        events = s.events
        self.assertTrue(events)
        for e in events:
            self.assertEqual(e["schema"], 1)
            self.assertNotIn("ts", e)
            self.assertEqual(e["run_id"], RUN_ID)
            self.assertEqual(e["task_id"], "7")
            self.assertIn(e["kind"], {"run_started", "step", "approval", "run_finished"})
        first, last = events[0], events[-1]
        self.assertEqual(first["kind"], "run_started")
        self.assertEqual(first["spec"], ".kiro/specs/crosscheck")
        self.assertEqual(first["task_title"], TASK["title"])
        self.assertEqual(first["branch"], "iac-703")
        self.assertEqual(first["reviewer"], "codex")
        self.assertEqual(first["check_command"], "python3 -m unittest")
        self.assertEqual(last["kind"], "run_finished")
        self.assertEqual(last["outcome"], s.result["outcome"])
        self.assertEqual(last["reason"], s.result["reason"])
        self.assertEqual([e["kind"] for e in events].count("run_started"), 1)
        self.assertEqual([e["kind"] for e in events].count("run_finished"), 1)
        for e in events:
            if e["kind"] != "step":
                continue
            self.assertTrue(STEP_KEYS <= set(e), sorted(STEP_KEYS - set(e)))
            self.assertIn(e["step"], STEP_NAMES)
            self.assertIn(e["harness"], HARNESSES)
            self.assertIn(e["status"], STATUSES)
            self.assertIsInstance(e["round"], int)
            for key in ("started_at", "ended_at", "credits"):
                self.assertIsNone(e[key], key)
            self.assertTrue(e["model"] is None or isinstance(e["model"], str))
            self.assertTrue(e["session_key"] is None or isinstance(e["session_key"], str))
            if e["step"] == "build" or e["step"] == "fix":
                self.assertEqual(e["harness"], "kiro")
            if e["step"] == "overhead":
                self.assertEqual(e["harness"], "kiro")
            if e["step"] == "gate":
                self.assertEqual(e["harness"], "script")
                for key in ("check_command", "exit_code", "output_tail"):
                    self.assertIn(key, e)
                self.assertIn(e["round"], (1, 2))
            if e["step"] == "review":
                self.assertEqual(e["harness"], "codex")
                for key in ("verdict", "findings", "requirement_ids", "reason"):
                    self.assertIn(key, e)
                self.assertEqual(e["requirement_ids"], TASK["requirement_ids"])
                self.assertIn(e["round"], (1, 2))
        for e in events:
            if e["kind"] == "approval":
                self.assertIn(e["decision"], ("approved", "rejected"))
                self.assertEqual(e["by"], "human")
        overhead = [e for e in events if e["kind"] == "step" and e["step"] == "overhead"]
        non_ledger = [c for c in s.ctx.calls if c["kind"] == "cmd" and c["name"] != "ledger-append"]
        self.assertEqual(len(overhead), len(non_ledger))
        self.assertEqual(sum(1 for e in overhead if e["round"] == 0), 1)

    def test_events_in_a_clean_pass(self):
        s = Scenario().run()
        self.check_events(s)
        self.assertEqual([e["kind"] for e in s.events if e["kind"] != "step"],
                         ["run_started", "approval", "run_finished"])
        review = s.steps("review")[0]
        self.assertEqual((review["verdict"], review["status"], review["round"]), ("PASS", "ok", 1))
        self.assertEqual(review["findings"], "No findings, one nit in a.py line 3.")
        gate = s.steps("gate")[0]
        self.assertEqual((gate["status"], gate["exit_code"], gate["round"]), ("ok", 0, 1))

    def test_events_with_one_fix(self):
        s = Scenario(reviews=[NC_TEXT, PASS_TEXT], gates=[GATE_OK, GATE_OK]).run()
        self.check_events(s)
        work = [(e["step"], e["round"]) for e in s.events
                if e["kind"] == "step" and e["step"] != "overhead"]
        self.assertEqual([w[0] for w in work],
                         ["build", "gate", "review", "fix", "gate", "review"])
        self.assertEqual([w[1] for w in work if w[0] in ("gate", "review")], [1, 1, 2, 2])
        self.assertEqual(s.steps("review")[0]["verdict"], "NEEDS_CHANGES")

    def test_failed_gate_event_records_the_failure(self):
        s = Scenario(gates=[GATE_BAD, GATE_OK]).run()
        self.check_events(s)
        gate = s.steps("gate")[0]
        self.assertEqual(gate["status"], "failed")
        self.assertEqual(gate["exit_code"], 1)
        self.assertEqual(gate["output_tail"], "FAIL: test_x")

    def test_events_when_the_run_ends_needs_human_or_rejected(self):
        for kw in (dict(reviews=[NC_TEXT, NC_TEXT], gates=[GATE_OK, GATE_OK]),
                   dict(reviews=[NO_VERDICT, NO_VERDICT]), dict(approve=False)):
            s = Scenario(**kw).run()
            self.check_events(s)

    def test_every_event_is_sent_through_the_ledger_append_command(self):
        s = Scenario().run()
        appends = s.cmds("ledger-append")
        self.assertEqual(len(appends), len(s.events))
        for call in appends:
            self.assertEqual(call["kw"]["phase"], "overhead")
            self.assertIn("python3 -m crosscheck.cli ledger-append", call["prompt"])

    def test_no_credits_events_are_written(self):
        s = Scenario().run()
        self.assertEqual(s.cmds("ledger-credits"), [])
        self.assertNotIn("credits", [e["kind"] for e in s.events])


def error_reply(data, index):
    return {"error": "internal"}


class CommandErrorTest(unittest.TestCase):
    """Codex review round 1: a command that prints {"error": ...} is a failed step, never a result."""

    def assert_failed_run(self, s, name, reason="step_failed"):
        self.assertEqual(s.result["outcome"], "failed", name)
        self.assertEqual(s.result["reason"], reason, name)
        finished = [e for e in s.events if e["kind"] == "run_finished"]
        self.assertEqual([(e["outcome"], e["reason"]) for e in finished], [("failed", reason)], name)

    def test_failed_fingerprints_end_failed_before_approval(self):
        s = Scenario(overrides={"fingerprint": error_reply}).run()
        self.assert_failed_run(s, "fingerprint")
        self.assertEqual(s.of("approve"), [])
        self.assertEqual(s.cmds("mark-done"), [])

    def test_failed_second_fingerprint_ends_failed_before_approval(self):
        def second_fails(data, index):
            return {"digest": "d1"} if index == 0 else {"error": "internal"}
        s = Scenario(overrides={"fingerprint": second_fails}).run()
        self.assert_failed_run(s, "fingerprint")
        self.assertEqual(s.of("approve"), [])

    def test_failed_mark_done_keeps_the_approval_and_ends_failed(self):
        s = Scenario(overrides={"mark-done": lambda d, i: {"error": "unknown_task"}}).run()
        self.assert_failed_run(s, "mark-done")
        approvals = [e for e in s.events if e["kind"] == "approval"]
        self.assertEqual([e["decision"] for e in approvals], ["approved"])

    def test_error_from_any_command_ends_failed_and_is_recorded(self):
        for name in ("gate", "review-prompt", "parse-verdict"):
            s = Scenario(overrides={name: error_reply}).run()
            self.assert_failed_run(s, name)
            self.assertEqual(s.of("approve"), [], name)
            failed = [e for e in s.events if e["kind"] == "step" and e["status"] == "failed"
                      and e.get("command") == name]
            self.assertEqual(len(failed), 1, name)
            self.assertEqual(failed[0]["reason"], "step_failed", name)

    def test_a_reply_missing_a_field_ends_failed_internal_without_raising(self):
        cases = {"gate": {"exit_code": 0}, "review-prompt": {"text": "x"},
                 "parse-verdict": {"findings": ""}}
        for name, reply in cases.items():
            s = Scenario(overrides={name: lambda d, i, r=reply: dict(r)}).run()
            self.assert_failed_run(s, name, reason="internal")
            self.assertEqual(s.of("approve"), [], name)


class CheckCommandDefaultTest(unittest.TestCase):
    """Codex review round 1: the glossary's default check command is used when none is given."""

    def test_missing_check_command_uses_the_default(self):
        s = Scenario()
        del s.args["check_command"]
        s.run()
        self.assertEqual(s.result["outcome"], "approved")
        default = "python3 -m unittest discover"
        self.assertEqual(s.events[0]["check_command"], default)
        self.assertEqual([c["input"]["check_command"] for c in s.cmds("gate")], [default])


class NoClassTest(unittest.TestCase):
    """Codex review round 1: the Crew sandbox allows no class statement."""

    def test_source_has_no_class_statement(self):
        tree = ast.parse(read_source())
        self.assertEqual([n.name for n in ast.walk(tree) if isinstance(n, ast.ClassDef)], [])


if __name__ == "__main__":
    unittest.main()
