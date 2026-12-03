META = {
    "name": "crosscheck-loop",
    "description": "Crosscheck: build one spec task with Kiro, run the check command, review the diff "
                   "read only on another harness, fix once, and ask a person before ticking the task.",
    "phases": ["build", "gate 1", "review 1", "fix", "gate 2", "review 2", "approve", "overhead"],
}

# The Crew workflow sandbox allows no import, no class and no dunder name. This script is
# self-contained. Commands run as "python3 -m crosscheck.cli <name>" through a kiro step.

CONTROL = "\x00\x01\x02\x03\x04\x05\x06\x07\x08\x09\x0a\x0b\x0c\x0d\x0e\x0f" \
          "\x10\x11\x12\x13\x14\x15\x16\x17\x18\x19\x1a\x1b\x1c\x1d\x1e\x1f"
HEX = "0123456789abcdef"
DEFAULT_CHECK_COMMAND = "python3 -m unittest discover"
DIGITS = "0123456789"
BACKSLASH = "\\"
QUOTE = '"'


def to_json(value):
    """JSON text for a dict, list, str, int, float, bool or None, on one line."""
    if value is None:
        return "null"
    if value is True:
        return "true"
    if value is False:
        return "false"
    if isinstance(value, int):
        return str(value)
    if isinstance(value, float):
        return repr(value)
    if isinstance(value, dict):
        parts = []
        for key in value:
            parts.append(to_json(str(key)) + ":" + to_json(value[key]))
        return "{" + ",".join(parts) + "}"
    if isinstance(value, (list, tuple)):
        return "[" + ",".join([to_json(item) for item in value]) + "]"
    text = value if isinstance(value, str) else str(value)
    out = [QUOTE]
    for ch in text:
        pos = CONTROL.find(ch)
        if ch == QUOTE:
            out.append(BACKSLASH + QUOTE)
        elif ch == BACKSLASH:
            out.append(BACKSLASH + BACKSLASH)
        elif pos >= 0:
            out.append(BACKSLASH + "u00" + HEX[pos // 16] + HEX[pos % 16])
        else:
            out.append(ch)
    out.append(QUOTE)
    return "".join(out)


def diff_stats(diff):
    """(files, lines added, lines removed) from diff text. The header lines of each file, up to its
    first @@ line, are not counted, so a removed line that starts with two dashes still counts."""
    files = 0
    added = 0
    removed = 0
    in_header = False
    for line in diff.split("\n"):
        if line.startswith("diff --git "):
            files = files + 1
            in_header = True
        elif in_header:
            if line.startswith("@@"):
                in_header = False
        elif line.startswith("+"):
            added = added + 1
        elif line.startswith("-"):
            removed = removed + 1
    return files, added, removed


def end(outcome, reason):
    return RuntimeError(outcome + "|" + str(reason))


async def raw_cmd(st, name, data):
    """One command line through a kiro step. Returns (status, result): ok, budget or none."""
    body = dict(data)
    body["repo"] = st["repo"]
    prompt = ("Run this shell command from its working directory and reply with the JSON object "
              "it prints on stdout, unchanged. Do nothing else.\n"
              "python3 -m crosscheck.cli " + name + "\n"
              "Give it this JSON object on standard input, exactly as given:\n"
              + to_json(body) + "\n")
    # IAC-720: the app directory is not a fixed path. The workflow requires an app_dir argument and runs
    # every command step with it as cwd, because Crew 0.14.1 does not pin a step with no cwd to Crosscheck.
    res = None
    try:
        res = await st["ctx"].agent(prompt, label="cmd " + name, phase="overhead",
                                    schema={"type": "object"}, agent=st["command_agent"],
                                    backend="kiro", cwd=st["app_dir"])
    except Exception:
        return "budget", None
    if not isinstance(res, dict):
        return "none", None
    return "ok", res


async def event(st, kind, fields):
    row = {"schema": 1, "run_id": st["run_id"], "task_id": st["task_id"], "kind": kind}
    for key in fields:
        row[key] = fields[key]
    status, res = await raw_cmd(st, "ledger-append", row)
    if status != "ok" or res.get("ok") is not True:
        raise end("failed", "ledger_write")


async def step_event(st, step, harness, status, reason=None, extra=None):
    fields = {"step": step, "round": st["round"], "harness": harness, "model": None,
              "status": status, "started_at": None, "ended_at": None, "credits": None,
              "session_key": None, "reason": reason}
    if extra is not None:
        for key in extra:
            fields[key] = extra[key]
    await event(st, "step", fields)


async def cmd(st, name, data):
    status, res = await raw_cmd(st, name, data)
    if status == "ok" and "error" in res:
        # A command that prints {"error": ...} did not do its job.
        status = "none"
    if status == "ok":
        await step_event(st, "overhead", "kiro", "ok", None, {"command": name})
        return res
    reason = "budget_exceeded" if status == "budget" else "step_failed"
    await step_event(st, "overhead", "kiro", "failed", reason, {"command": name})
    raise end("failed", reason)


async def agent_call(st, prompt, label, backend, agent_name):
    """Returns (status, text): ok, budget or none."""
    try:
        res = await st["ctx"].agent(prompt, label=label, phase=label, agent=agent_name,
                                    backend=backend, cwd=st["repo"])
    except Exception:
        return "budget", None
    if res is None:
        return "none", None
    return "ok", res if isinstance(res, str) else str(res)


async def work_step(st, step, prompt, label):
    st["ctx"].phase(label)
    status, text = await agent_call(st, prompt, label, "kiro", st["builder_agent"])
    # Guard denials are recorded from any reply that came back, before the step's own event, so a
    # failed step or a failed step write does not lose them.
    if text is not None:
        await guard_events(st, step, text)
    if status != "ok":
        reason = "budget_exceeded" if status == "budget" else "step_failed"
        await step_event(st, step, "kiro", "failed", reason)
        raise end("failed", reason)
    await step_event(st, step, "kiro", "ok")
    return text


GUARD_MARK = "GUARD DENIED:"
MAX_GUARD_EVENTS = 20
GUARD_RULE_LIMIT = 200
GUARD_COMMAND_LIMIT = 300


async def guard_events(st, step, text):
    """When a worker reports guard denials, append one guard event per reported line.

    A worker reports one as a line "GUARD DENIED: <rule> | <command>", with the mark at the start of
    the line. A line that still has the template placeholders is ignored. At most MAX_GUARD_EVENTS
    are written per step and the rest are counted in one log line. Rule and command are cut before
    the write, and a failed write is logged and never ends the run. The ledger only holds what
    workers report, so it can miss a denial they did not mention."""
    written = 0
    extra = 0
    for line in str(text).splitlines():
        line = line.strip()
        if not line.startswith(GUARD_MARK):
            continue
        if line.find("<rule>") >= 0 or line.find("<the command>") >= 0:
            continue
        if written >= MAX_GUARD_EVENTS:
            extra = extra + 1
            continue
        parts = line[len(GUARD_MARK):].split("|", 1)
        rule = parts[0].strip()[:GUARD_RULE_LIMIT]
        command = parts[1].strip()[:GUARD_COMMAND_LIMIT] if len(parts) == 2 else ""
        written = written + 1
        try:
            await event(st, "guard", {"step": step, "round": st["round"], "decision": "blocked",
                                      "rule": rule or None, "command": command or None})
        except Exception:
            st["ctx"].log("guard event for step " + step + " was not written")
    if extra > 0:
        st["ctx"].log("guard events for step " + step + ": " + str(extra) + " more not recorded "
                      "(limit " + str(MAX_GUARD_EVENTS) + ")")


GUARD_NOTE = ("If the guard denies one of your tool calls, say so in your reply on its own line: "
              "GUARD DENIED: <rule> | <the command>. Do not work around the guard.\n\n")


def build_prompt(task):
    return ("Build this spec task in the repo you are working in. Follow the repo's steering and "
            "AGENTS.md. Write the tests first, see them fail, then write the code until they pass. "
            "Do not run git commit, push, reset or switch branches. Do not tick the task in tasks.md: "
            "Crosscheck ticks it after a person approves.\n" + GUARD_NOTE
            + "=== TASK ===\n" + task["text"] + "\n\n"
            "=== CITED REQUIREMENTS ===\n" + task["requirement_text"] + "\n")


def fix_prompt(task, gate, findings):
    if gate["status"] != "passed":
        why = ("The check command did not pass (status " + str(gate["status"]) + ", exit code "
               + str(gate.get("exit_code")) + "). Its output tail:\n" + str(gate.get("output_tail", "")))
    else:
        why = "The reviewer asked for changes. Its findings:\n" + findings
    return ("This is the one fix round for this task. Write a failing test first that shows the "
            "problem, then change the code until it passes. Do not run git commit, push, reset or "
            "switch branches. Do not tick the spec.\n" + GUARD_NOTE
            + "=== TASK ===\n" + task["text"] + "\n\n"
            "=== WHAT TO FIX ===\n" + why + "\n")


def follow_up_prompt(prompt, first):
    return (prompt + "\n\n=== YOUR FIRST REPLY ===\n" + first + "\n\n"
            "Your reply had no valid verdict line. Reply with your findings and finish with the "
            "last non-empty line exactly VERDICT: PASS or VERDICT: NEEDS_CHANGES, with nothing "
            "after it.\n")


async def review_once(st, prompt, label):
    """One isolated reviewer step with a fingerprint before and after. Returns the text."""
    st["ctx"].phase(label)
    before = await cmd(st, "fingerprint", {})
    status, text = await agent_call(st, prompt, label, st["reviewer"], st["reviewer_agent"])
    extra = {"verdict": None, "findings": "", "requirement_ids": st["task"]["requirement_ids"]}
    if status != "ok":
        reason = "budget_exceeded" if status == "budget" else "step_failed"
        await step_event(st, "review", st["reviewer"], "failed", reason, extra)
        raise end("failed", reason)
    after = await cmd(st, "fingerprint", {})
    if before.get("digest") != after.get("digest"):
        await step_event(st, "review", st["reviewer"], "failed", "tree_changed", extra)
        raise end("failed", "tree_changed")
    return text


async def review_round(st, gate):
    """Returns (verdict, findings) with verdict PASS or NEEDS_CHANGES, or ends the run."""
    task = st["task"]
    made = await cmd(st, "review-prompt", {"task": task, "diff": gate.get("diff", "")})
    prompt = made["prompt"]
    label = "review " + str(st["round"])
    text = await review_once(st, prompt, label)
    parsed = await cmd(st, "parse-verdict", {"text": text})
    verdict, findings = parsed["verdict"], parsed["findings"]
    if verdict == "none":
        await review_event(st, "none", findings)
        text = await review_once(st, follow_up_prompt(prompt, text), label + " follow-up")
        parsed = await cmd(st, "parse-verdict", {"text": text})
        verdict, findings = parsed["verdict"], parsed["findings"]
    await review_event(st, verdict, findings)
    if verdict == "none":
        raise end("needs_human", "no_verdict")
    return verdict, findings


async def review_event(st, verdict, findings):
    status = "no_verdict" if verdict == "none" else "ok"
    extra = {"verdict": verdict, "findings": findings,
             "requirement_ids": st["task"]["requirement_ids"]}
    await step_event(st, "review", st["reviewer"], status, None, extra)


async def loop(st):
    ctx = st["ctx"]
    a = ctx.args
    status, t = await raw_cmd(st, "next-task", {"spec": a["spec"]})
    if status != "ok":
        return {"outcome": "failed", "reason": "budget_exceeded" if status == "budget" else "step_failed",
                "run_id": st["run_id"], "task_id": None}
    if "outcome" in t or "error" in t:
        return t
    task = t["task"]
    st["task"] = task
    st["task_id"] = task["id"]
    st["repo"] = t["repo"]
    st["ready"] = True
    check_command = a.get("check_command") or DEFAULT_CHECK_COMMAND
    await event(st, "run_started", {"spec": a["spec"], "task_title": task["title"],
                                    "branch": t.get("branch"), "reviewer": st["reviewer"],
                                    "check_command": check_command})
    await step_event(st, "overhead", "kiro", "ok", None, {"command": "next-task"})

    await work_step(st, "build", build_prompt(task), "build")

    findings = ""
    verdict = None
    gate = None
    for rnd in (1, 2):
        st["round"] = rnd
        ctx.phase("gate " + str(rnd))
        gate = await cmd(st, "gate", {"check_command": check_command})
        gstatus = "ok" if gate["status"] == "passed" else "failed"
        if gate["status"] == "error":
            gstatus = "error"
        gate_extra = {"check_command": check_command, "exit_code": gate.get("exit_code"),
                      "output_tail": gate.get("output_tail", "")}
        if isinstance(gate.get("diff"), str) and gate["status"] != "error":
            stats = diff_stats(gate["diff"])
            gate_extra["diff_files"] = stats[0]
            gate_extra["lines_added"] = stats[1]
            gate_extra["lines_removed"] = stats[2]
        await step_event(st, "gate", "script", gstatus, gate.get("reason"), gate_extra)
        if gate["status"] == "error":
            raise end("failed", "gate_error")
        verdict = None
        if gate["status"] == "passed":
            verdict, findings = await review_round(st, gate)
            if verdict == "PASS":
                break
        if rnd == 2:
            raise end("needs_human", "round_2_not_clean")
        await work_step(st, "fix", fix_prompt(task, gate, findings), "fix")

    ctx.phase("approve")
    prompt = ("Approve task " + task["id"] + ": " + task["title"] + "?\n\n"
              "Gate result: " + gate["status"] + " (exit code " + str(gate.get("exit_code")) + ")\n"
              "Verdict: " + verdict + "\n"
              "Findings:\n" + findings + "\n\n"
              "Yes ticks the task and its sub-tasks in tasks.md. No leaves tasks.md unchanged.")
    try:
        approved = await ctx.approve(prompt)
    except Exception:
        raise end("needs_human", "approval_unavailable")
    decision = "approved" if approved else "rejected"
    await event(st, "approval", {"decision": decision, "by": "human"})
    if approved:
        await cmd(st, "mark-done", {"spec": a["spec"], "task_id": task["id"]})
    return decision, None


async def workflow(ctx):
    a = ctx.args
    digits = []
    for ch in ctx.now:
        if DIGITS.find(ch) >= 0:
            digits.append(ch)
    run_id = "run-" + "".join(digits)
    reviewer = a.get("reviewer", "codex")
    if reviewer == "claude" and a.get("claude_ok", False) is not True:
        ctx.log("reviewer claude is not allowed (claude_ok is false), using codex")
        reviewer = "codex"
    if reviewer != "codex" and reviewer != "claude":
        return {"outcome": "failed", "reason": "bad_reviewer", "run_id": run_id, "task_id": None}
    app_dir = a.get("app_dir", "")
    if not isinstance(app_dir, str) or app_dir.strip() == "":
        # Crew 0.14.1 does not pin a command step to Crosscheck when no cwd is given, so the conductor
        # must pass app_dir. End before any command runs.
        return {"outcome": "needs_human", "reason": "app_dir_required", "run_id": run_id,
                "task_id": None}
    st = {"ctx": ctx, "run_id": run_id, "task_id": None, "task": None, "ready": False,
          "repo": a.get("repo", ""), "round": 0, "reviewer": reviewer,
          "builder_agent": a.get("builder_agent", "kirocrew"),
          "command_agent": a.get("command_agent", "kirocrew"),
          "reviewer_agent": a.get("reviewer_agent", "default"),
          "app_dir": app_dir}
    try:
        out = await loop(st)
    except RuntimeError as exc:
        parts = str(exc).split("|")
        out = (parts[0], parts[1]) if len(parts) == 2 else ("failed", "internal")
    except Exception:
        # A reply without a field the loop reads (KeyError and the like) ends the run, never the
        # workflow itself.
        out = ("failed", "internal")
    if isinstance(out, dict):
        return out
    outcome, reason = out
    if st["ready"] and reason != "ledger_write":
        try:
            await event(st, "run_finished", {"outcome": outcome, "reason": reason})
        except RuntimeError:
            outcome, reason = "failed", "ledger_write"
    return {"outcome": outcome, "reason": reason, "run_id": run_id, "task_id": st["task_id"]}
