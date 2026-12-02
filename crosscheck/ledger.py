"""The ledger: an append-only file of JSON lines, one per event.

append writes one sanitized line, read_events reads them back and counts the lines it cannot use,
fold turns the events into one view per run. Only the fields in FIELDS are ever stored, and no field
can hold anything but a short value, a capped text, or a list of short ids, so a transcript has no
place to go. Text is redacted and then truncated before it is written.
"""
import json
import os
import re
import time

SCHEMA = 1
KINDS = ("run_started", "step", "approval", "run_finished", "credits")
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
}

_SECRETS = [
    (re.compile(r"(?i)\bBearer\s+[A-Za-z0-9._~+/=-]+"), "Bearer [REDACTED]"),
    (re.compile(r"\bsk-[A-Za-z0-9_-]+"), "[REDACTED]"),
    (re.compile(r"\bghp_[A-Za-z0-9_]+"), "[REDACTED]"),
    (re.compile(r"\bgithub_pat_[A-Za-z0-9_]+"), "[REDACTED]"),
    (re.compile(r"(?i)token=\S+"), "token=[REDACTED]"),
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


def _value(kind, value):
    if kind == "short":
        return redact(value, SHORT_LIMIT)
    if kind == "text":
        return redact(value, TEXT_LIMIT)
    if kind == "int":
        return value if isinstance(value, int) and not isinstance(value, bool) else None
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
    with open(path, "a", encoding="utf-8") as fh:
        fh.write(json.dumps(row, ensure_ascii=True) + "\n")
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
              "verdict", "findings", "requirement_ids", "ts")


def fold(events, skipped=0):
    """One view per run, in first-seen order: {"runs": [...], "skipped": n}."""
    runs, by_id = [], {}
    for ev in events:
        run = by_id.get(ev["run_id"])
        if run is None and ev["kind"] == "credits":
            continue
        if run is None:
            run = {"run_id": ev["run_id"], "task_id": ev["task_id"], "steps": [], "gate": None,
                   "verdict": None, "approval": None, "outcome": None, "reason": None,
                   "credits": None}
            for key in _RUN_KEYS:
                run[key] = None
            by_id[ev["run_id"]] = run
            runs.append(run)
        kind = ev["kind"]
        if kind == "run_started":
            for key in _RUN_KEYS:
                run[key] = ev.get(key)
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
        elif kind == "run_finished":
            run["outcome"] = ev.get("outcome")
            run["reason"] = ev.get("reason")
    for run in runs:
        for st in run["steps"]:
            if st["step"] == "gate":
                run["gate"] = {k: st[k] for k in ("round", "status", "check_command", "exit_code",
                                                  "output_tail", "reason")}
            elif st["step"] == "review":
                run["verdict"] = {k: st[k] for k in ("round", "status", "verdict", "findings",
                                                     "requirement_ids", "harness", "model")}
        given = [st["credits"] for st in run["steps"] if st["credits"] is not None]
        run["credits"] = sum(given) if given else None
    return {"runs": runs, "skipped": skipped}
