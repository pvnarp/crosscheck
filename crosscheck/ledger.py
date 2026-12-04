"""The ledger: an append-only file of JSON lines, one per event.

append writes one sanitized line, read_events reads them back and counts the lines it cannot use,
fold turns the events into one view per run. Only the fields in FIELDS are ever stored, and no field
can hold anything but a short value, a capped text, or a list of short ids, so a transcript has no
place to go. Text is redacted and then truncated before it is written.
"""
import json
import math
import os
import re
import time

SCHEMA = 1
KINDS = ("run_started", "step", "approval", "run_finished", "credits", "guard", "decision")
GUARD_DECISIONS = ("allowed", "blocked")
DECISION_ACTIONS = ("approve", "send_back", "give_to_kiro")
TEXT_LIMIT = 4000
SHORT_LIMIT = 300
MAX_IDS = 50

# Field name -> value kind: "short" (str, SHORT_LIMIT), "text" (str, TEXT_LIMIT), "int", "num",
# "ids" (list of short str).
FIELDS = {
    "spec": "short", "task_title": "short", "branch": "short", "reviewer": "short",
    "check_command": "short", "step": "short", "round": "int", "harness": "short",
    "model": "short", "status": "short", "started_at": "short", "ended_at": "short",
    "credits": "num", "session_key": "short", "reason": "short", "command": "short",
    "exit_code": "int", "output_tail": "text", "verdict": "short", "findings": "text",
    "requirement_ids": "ids", "decision": "short", "by": "short", "outcome": "short",
    # IAC-733: a run label, a guard event's rule, and the diff numbers of a gate step.
    "label": "short", "rule": "short", "diff_files": "count", "lines_added": "count",
    "lines_removed": "count",
    # IAC-736: a person's decision on a run or one finding.
    "action": "short", "finding_id": "short", "at": "short",
}

_SECRETS = [
    (re.compile(r"(?i)\bBearer\s+[A-Za-z0-9._~+/=-]+"), "Bearer [REDACTED]"),
    (re.compile(r"\bsk-[A-Za-z0-9_-]+"), "[REDACTED]"),
    (re.compile(r"\bghp_[A-Za-z0-9_]+"), "[REDACTED]"),
    (re.compile(r"\bgithub_pat_[A-Za-z0-9_]+"), "[REDACTED]"),
    (re.compile(r"(?i)token=\S+"), "token=[REDACTED]"),
    # IAC-733: command and rule text. The explicit flags have no minimum length.
    (re.compile(r"(?<![\w-])(-u|--user)(\s+|=)[^\s:]+:\S+"), r"\1\2[REDACTED]"),
    (re.compile(r"(?i)(--(?:password|passwd|token|secret|api-key))(\s+|=)(?!-)\S+"), r"\1\2[REDACTED]"),
    (re.compile(r"(\b[A-Za-z][A-Za-z0-9+.-]*://)[^\s/@:]+:[^\s/@]+@"), r"\1[REDACTED]@"),
    (re.compile(r"\b(?:AKIA|ASIA)[A-Z0-9]{16}\b"), "[REDACTED]"),
    (re.compile(r"\bxox[bpars]-[A-Za-z0-9-]+"), "[REDACTED]"),
    # design.md, Ledger line: an Authorization value (any scheme, or none), and a long base64 or hex
    # run (16 or more characters) after key, token, secret or password.
    (re.compile(r"(?i)(\bAuthorization\s*:\s*(?:[A-Za-z][A-Za-z0-9_-]*\s+)?)[^\s'\"]+"),
     r"\1[REDACTED]"),
    (re.compile(r"(?i)(\b[A-Za-z0-9_]*(?:key|token|secret|password)[\"']?\s*[:=]\s*[\"']?)"
                r"[A-Za-z0-9+/=_.-]{16,}"), r"\1[REDACTED]"),
]


def redact(text, limit=TEXT_LIMIT):
    """Mask credential-shaped strings, then cut to limit characters. Non-strings give None."""
    if not isinstance(text, str):
        return None
    for pattern, repl in _SECRETS:
        text = pattern.sub(repl, text)
    return text[:limit]


def _is_num(value):
    return isinstance(value, (int, float)) and not isinstance(value, bool)


def _credits_ok(value):
    """A credit reading: a finite number, not negative."""
    return _is_num(value) and math.isfinite(value) and value >= 0


def _is_str(value):
    return isinstance(value, str) and value != ""


def _is_round(value):
    return isinstance(value, int) and not isinstance(value, bool) and value >= 0


def _is_structured(text):
    """True when text parses as a JSON object or array, the shape of a serialized chat."""
    try:
        return isinstance(json.loads(text), (dict, list))
    except (ValueError, RecursionError):
        return False


def _required_ok(event):
    """Check the fields a kind cannot do without (design.md, Ledger line)."""
    kind = event["kind"]
    if isinstance(event.get("findings"), str) and _is_structured(event["findings"]):
        return False
    if kind == "step":
        return _is_str(event.get("step")) and _is_round(event.get("round"))
    if kind == "credits":
        return (_is_str(event.get("step")) and _is_round(event.get("round"))
                and _credits_ok(event.get("credits")))
    if kind == "approval":
        return _is_str(event.get("decision"))
    if kind == "run_finished":
        return _is_str(event.get("outcome")) and _optional_credits_ok(event)
    if kind == "guard":
        return _is_str(event.get("step")) and event.get("decision") in GUARD_DECISIONS
    if kind == "decision":
        if event.get("action") not in DECISION_ACTIONS or not _is_str(event.get("at")):
            return False
        return event["action"] != "give_to_kiro" or _is_str(event.get("finding_id"))
    return True


def _optional_credits_ok(event):
    return "credits" not in event or event["credits"] is None or _credits_ok(event["credits"])


def _value(kind, value):
    if kind == "short":
        return redact(value, SHORT_LIMIT)
    if kind == "text":
        return redact(value, TEXT_LIMIT)
    if kind == "int":
        return value if isinstance(value, int) and not isinstance(value, bool) else None
    if kind == "count":
        return value if isinstance(value, int) and not isinstance(value, bool) and value >= 0 else None
    if kind == "num":
        return value if _is_num(value) else None
    if not isinstance(value, list):
        return None
    return [redact(v, SHORT_LIMIT) for v in value[:MAX_IDS] if isinstance(v, str)]


def _clean(event):
    """The event reduced to known fields, or None when it is not a usable ledger event."""
    if not isinstance(event, dict) or event.get("schema") != SCHEMA or event.get("kind") not in KINDS:
        return None
    for key in ("run_id", "task_id"):
        if not isinstance(event.get(key), str) or event[key] == "":
            return None
    if not _required_ok(event):
        return None
    if event["kind"] == "step" and _is_num(event.get("credits")) and not _credits_ok(event["credits"]):
        return None
    out = {"schema": SCHEMA, "kind": event["kind"],
           "run_id": redact(event["run_id"], SHORT_LIMIT), "task_id": redact(event["task_id"], SHORT_LIMIT)}
    for name, kind in FIELDS.items():
        if name in event:
            out[name] = _value(kind, event[name])
    if event["kind"] == "step":
        out.setdefault("credits", None)
    if isinstance(event.get("ts"), str):
        out["ts"] = redact(event["ts"], SHORT_LIMIT)
    return out


def _now():
    return time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())


def append(path, event, now=None):
    """Write one line for event, with a ts stamped here. Raises ValueError for an unusable event."""
    row = _clean(event)
    if row is None:
        raise ValueError("not a ledger event")
    row["ts"] = now if now is not None else _now()
    folder = os.path.dirname(path)
    if folder:
        os.makedirs(folder, exist_ok=True)
    line = json.dumps(row, ensure_ascii=True, allow_nan=False) + "\n"
    with open(path, "ab") as fh:
        # A crash can leave a partial last line with no newline. Start this event on a new line so
        # it stays readable; the partial line is skipped and counted when the file is read.
        if os.path.getsize(path) > 0:
            with open(path, "rb") as probe:
                probe.seek(-1, os.SEEK_END)
                if probe.read(1) != b"\n":
                    fh.write(b"\n")
        fh.write(line.encode("utf-8"))
    return row


def set_credits(path, run_id, task_id, step, rnd, credits, now=None):
    """Append a credits line that sets the credits of one step (step name and round)."""
    return append(path, {"schema": SCHEMA, "kind": "credits", "run_id": run_id, "task_id": task_id,
                         "step": step, "round": rnd, "credits": credits}, now=now)


def read_events(path):
    """(events, skipped). Lines that cannot be parsed or are not ledger events are counted."""
    try:
        with open(path, "rb") as fh:
            data = fh.read()
    except OSError:
        return [], 0
    events, skipped = [], 0
    for raw in data.split(b"\n"):
        if raw.strip() == b"":
            continue
        try:
            row = _clean(json.loads(raw.decode("utf-8")))
        except (ValueError, RecursionError):
            row = None
        if row is None:
            skipped += 1
        else:
            events.append(row)
    return events, skipped


_RUN_KEYS = ("spec", "task_title", "branch", "reviewer", "check_command")
_STEP_KEYS = ("step", "round", "harness", "model", "status", "started_at", "ended_at", "credits",
              "session_key", "reason", "command", "check_command", "exit_code", "output_tail",
              "verdict", "findings", "requirement_ids", "ts", "diff_files", "lines_added",
              "lines_removed")

_RAN = re.compile(r"\bRan (\d+) tests?\b")
_FAILED = re.compile(r"\bFAILED\s*\(([^)]*)\)")
_OK = re.compile(r"\bOK\b")
_COUNT = re.compile(r"\b(failures|errors)=(\d+)")

# Outcome -> chip tone. Anything else (rejected, no_open_task, wrong_branch) is neutral.
_TONES = {"approved": "green", "passed": "green", "needs_human": "amber", "failed": "red"}


def parse_test_counts(output_tail):
    """Parse a unittest summary from a gate output tail: {"ran", "result", "failures", "errors"}
    or None when no "Ran N tests" line is there. result is "ok", "failed" or None."""
    if not isinstance(output_tail, str):
        return None
    ran = None
    for ran in _RAN.finditer(output_tail):
        pass
    if ran is None:
        return None
    rest = output_tail[ran.end():]
    failed = _FAILED.search(rest)
    counts = {"failures": 0, "errors": 0}
    if failed:
        for name, num in _COUNT.findall(failed.group(1)):
            counts[name] = int(num)
        result = "failed"
    else:
        result = "ok" if _OK.search(rest) else None
    return {"ran": int(ran.group(1)), "result": result, "failures": counts["failures"],
            "errors": counts["errors"]}



_MARKER = re.compile(r"^ ?(?:\d{1,3}[.)]|[-*\u2022])\s+")
_SEVERITY = re.compile(r"\[(P\d|critical|high|medium|low|info|nit|blocker|major|minor)\]", re.I)
_FILE_LINE = re.compile(r"([A-Za-z0-9_./\\-]+\.[A-Za-z][A-Za-z0-9]*:\d+)")
_REQ_PHRASE = re.compile(r"[Rr]equirements?\s+(\d+(?:\.\d+)*(?:\s*(?:,|and|or|&)\s*\d+(?:\.\d+)*)*)")
_REQ_ID = re.compile(r"\d+(?:\.\d+)*")


def _split_findings(text):
    """The findings of one review, one string each. Lines that start with a list marker (1. or - or *)
    start a finding. Text with no marker is one finding."""
    lines = text.split("\n")
    starts = [i for i, line in enumerate(lines) if _MARKER.match(line)]
    if not starts:
        return [text.strip()] if text.strip() else []
    items = []
    for n, start in enumerate(starts):
        end = starts[n + 1] if n + 1 < len(starts) else len(lines)
        body = [_MARKER.sub("", lines[start], 1)] + lines[start + 1:end]
        item = "\n".join(body).strip()
        if item:
            items.append(item)
    return items


def _finding(rnd, number, text):
    sev = _SEVERITY.search(text)
    where = _FILE_LINE.search(text)
    reqs = []
    for phrase in _REQ_PHRASE.findall(text):
        for rid in _REQ_ID.findall(phrase):
            if rid not in reqs:
                reqs.append(rid)
    return {"id": "%d.%d" % (rnd, number), "round": rnd, "text": text,
            "severity": sev.group(1).upper() if sev else None,
            "file_line": where.group(1) if where else None, "requirement_ids": reqs,
            "open": True, "fixed": False, "queued": False, "queued_round": None}


def _same_finding(a, b):
    if a["file_line"] is not None and a["file_line"] == b["file_line"]:
        return True
    norm = lambda t: re.sub(r"[^a-z0-9]+", " ", t.lower()).strip()  # noqa: E731
    return norm(a["text"]) == norm(b["text"])


def _run_findings(steps):
    """Findings of every review step, with ids <round>.<n>. A finding is fixed when a later round's
    review does not report it again (matched by file:line or by text)."""
    reviews, counts = [], {}
    for st in steps:
        if st["step"] != "review":
            continue
        found = []
        if st["verdict"] == "NEEDS_CHANGES" and isinstance(st["findings"], str) and st["round"] is not None:
            for text in _split_findings(st["findings"]):
                counts[st["round"]] = counts.get(st["round"], 0) + 1
                found.append(_finding(st["round"], counts[st["round"]], text))
        reviews.append((st["round"], found))
    for i, (rnd, found) in enumerate(reviews):
        later = next((f for r, f in reviews[i + 1:] if rnd is not None and r is not None and r > rnd), None)
        if later is None:
            continue
        for item in found:
            if not any(_same_finding(item, other) for other in later):
                item["open"], item["fixed"] = False, True
    return [item for _, found in reviews for item in found]


def _apply_decisions(run, decisions):
    """Fold a run's decision events (in file order) into run["decision"], its findings and its state."""
    rounds = [st["round"] for st in run["steps"] if st["round"] is not None]
    for dec in decisions:
        action = dec["action"]
        if action == "give_to_kiro":
            for item in run["findings"]:
                if item["id"] == dec.get("finding_id") and not item["queued"]:
                    item["queued"], item["open"] = True, False
                    item["queued_round"] = (max(rounds) if rounds else 0) + 1
        elif run["decision"] is None:
            run["decision"] = {"action": action, "at": dec.get("at"), "ts": dec.get("ts")}
    chosen = run["decision"]
    if chosen and (run["outcome"] is None or _approval_ready(run)):
        if chosen["action"] == "approve":
            run["state"], run["tone"] = "approved", "green"
            run["approval"] = {"decision": "approved", "by": "you", "ts": chosen["ts"]}
        else:
            run["state"], run["tone"] = "back to kiro", "amber"


def _approval_ready(run):
    """IAC-738: a run that ended needs_human only because the headless workflow could not call
    ctx.approve (reason approval_unavailable), after a last review that passed. A person can still
    approve it, so it reads as awaiting approval. The ledger keeps the outcome as written."""
    verdict = run["verdict"]
    return (run["outcome"] == "needs_human" and run["reason"] == "approval_unavailable"
            and bool(verdict) and verdict.get("verdict") == "PASS")


def _state(run):
    """(state, tone) for a run: its outcome when finished, else awaiting approval or in progress."""
    if _approval_ready(run):
        return "awaiting approval", "neutral"
    outcome = run["outcome"]
    if outcome:
        return outcome, _TONES.get(outcome, "neutral")
    verdict = run["verdict"]
    if verdict and verdict.get("verdict") == "PASS":
        return "awaiting approval", "neutral"
    return "in progress", "neutral"


def fold(events, skipped=0):
    """One view per run, in first-seen order: {"runs": [...], "skipped": n}.

    Beyond the ledger fields, each run carries what the dashboard needs, all derived here so the
    backend stays read only: label, run_credits, state and tone (the chip), diff (the latest gate's
    diff numbers, or None), guard (the run's guard events) and tests on each gate step."""
    runs, by_id, decisions = [], {}, {}
    for ev in events:
        run = by_id.get(ev["run_id"])
        if run is None and ev["kind"] in ("credits", "decision"):
            continue
        if run is None:
            run = {"run_id": ev["run_id"], "task_id": ev["task_id"], "steps": [], "gate": None,
                   "verdict": None, "approval": None, "outcome": None, "reason": None,
                   "credits": None, "label": None, "run_credits": None, "guard": [],
                   "diff": None, "state": None, "tone": None, "decision": None, "findings": []}
            for key in _RUN_KEYS:
                run[key] = None
            by_id[ev["run_id"]] = run
            runs.append(run)
        kind = ev["kind"]
        if kind == "run_started":
            for key in _RUN_KEYS:
                run[key] = ev.get(key)
            run["label"] = ev.get("label")
            run["started_at"] = ev.get("ts")
        elif kind == "step":
            run["steps"].append({k: ev.get(k) for k in _STEP_KEYS})
        elif kind == "credits":
            for st in reversed(run["steps"]):
                if st["step"] == ev.get("step") and st["round"] == ev.get("round"):
                    st["credits"] = ev.get("credits")
                    break
        elif kind == "approval":
            run["approval"] = {"decision": ev.get("decision"), "by": ev.get("by"), "ts": ev.get("ts")}
        elif kind == "decision":
            decisions.setdefault(ev["run_id"], []).append(
                {k: ev.get(k) for k in ("action", "finding_id", "at", "ts")})
        elif kind == "guard":
            run["guard"].append({k: ev.get(k) for k in ("step", "round", "decision", "rule", "command",
                                                        "ts")})
        elif kind == "run_finished":
            run["outcome"] = ev.get("outcome")
            run["reason"] = ev.get("reason")
            if _is_num(ev.get("credits")):
                run["run_credits"] = ev["credits"]
    for run in runs:
        current = None
        for st in run["steps"]:
            rnd = st["round"]
            if rnd is not None and (current is None or rnd > current):
                if current is not None:
                    run["verdict"] = None  # a new round started: the old verdict is not the last round's
                current = rnd
            if st["step"] == "gate":
                st["tests"] = parse_test_counts(st["output_tail"])
                run["gate"] = {k: st[k] for k in ("round", "status", "check_command", "exit_code",
                                                  "output_tail", "reason")}
                run["gate"]["tests"] = st["tests"]
                run["diff"] = None
                if st["diff_files"] is not None and st["lines_added"] is not None \
                        and st["lines_removed"] is not None:
                    run["diff"] = {"files": st["diff_files"], "added": st["lines_added"],
                                   "removed": st["lines_removed"]}
            elif st["step"] == "review":
                run["verdict"] = {k: st[k] for k in ("round", "status", "verdict", "findings",
                                                     "requirement_ids", "harness", "model")}
        given = [st["credits"] for st in run["steps"] if st["credits"] is not None]
        if run["run_credits"] is not None:
            given.append(run["run_credits"])
        run["credits"] = sum(given) if given else None
        run["state"], run["tone"] = _state(run)
        run["findings"] = _run_findings(run["steps"])
        _apply_decisions(run, decisions.get(run["run_id"], []))
    return {"runs": runs, "skipped": skipped}
