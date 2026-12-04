"""Command line: one JSON object on stdin, one JSON object on stdout.

Exit 0 means the command ran; the result may carry an outcome or a named error
(for example a missing spec file). Exit 1 means a usage or internal error and
prints {"error": "<code>"}.
"""
import json
import math
import os
import sys

from crosscheck import gate_step
from crosscheck import ledger
from crosscheck import repo as repo_mod
from crosscheck import review
from crosscheck import tasks_file


class CliError(Exception):
    """Usage or internal error: exit 1 with {"error": code, ...}."""

    def __init__(self, code, **extra):
        super().__init__(code)
        self.payload = dict([("error", code)] + list(extra.items()))


class RepoNotFound(Exception):
    """No directory at or above the given path holds a .git."""


def _field(data, name, kind, default=None, required=True):
    if name not in data:
        if required:
            raise CliError("missing_field", field=name)
        return default
    value = data[name]
    if kind == "str":
        ok = isinstance(value, str) and value != ""
    elif kind == "num":
        ok = isinstance(value, (int, float)) and not isinstance(value, bool) and value > 0
    elif kind == "int":
        ok = isinstance(value, int) and not isinstance(value, bool) and value >= 0
    elif kind == "credits":
        ok = (isinstance(value, (int, float)) and not isinstance(value, bool)
              and math.isfinite(value) and value >= 0)
    else:
        ok = isinstance(value, list) and all(isinstance(v, str) for v in value)
    if not ok:
        raise CliError("bad_input", field=name)
    return value


def _fields(data):
    """Read repo and spec. repo is optional and defaults to the current directory."""
    path = _field(data, "repo", "str", required=False)
    spec = _field(data, "spec", "str")
    return path, spec


def _locate(path, spec):
    """Return (found repo dir, absolute spec dir). Raises RepoNotFound."""
    found = repo_mod.find_repo(path if path is not None else os.getcwd(), None)
    if found is None:
        raise RepoNotFound()
    spec_dir = spec if os.path.isabs(spec) else os.path.join(found, spec)
    return found, spec_dir


_REPO_NOT_FOUND = {"error": "repo_not_found", "message": "no .git at or above the repo path"}


def next_task(data):
    path, spec = _fields(data)
    protected = _field(data, "protected_branches", "list", ["main"], required=False)
    try:
        found, spec_dir = _locate(path, spec)
    except RepoNotFound:
        return dict(_REPO_NOT_FOUND)
    branch = repo_mod.read_branch(found)
    if branch is None or branch in protected:
        return {"outcome": "wrong_branch", "branch": branch, "repo": found}
    try:
        tasks_text, reqs_text = tasks_file.read_spec(spec_dir)
        task = tasks_file.next_open_task(tasks_file.parse_tasks(tasks_text))
        if task is None:
            return {"outcome": "no_open_task", "branch": branch, "repo": found}
        reqs = tasks_file.parse_requirements(reqs_text)
        req_text = tasks_file.requirement_text(reqs, task.requirement_ids)
    except tasks_file.MissingSpecFile as exc:
        return {"error": "missing_spec_file", "message": str(exc)}
    except tasks_file.MalformedSpec as exc:
        return {"error": "malformed_spec", "message": str(exc)}
    except tasks_file.UnknownRequirement as exc:
        return {"error": "unknown_requirement", "message": str(exc)}
    out = {
        "branch": branch,
        "repo": found,
        "task": {
            "id": task.id,
            "title": task.title,
            "text": tasks_file.task_block(tasks_text, task),
            "requirement_ids": list(task.requirement_ids),
            "requirement_text": req_text,
            "subtask_ids": [s.id for s in task.subtasks],
        },
    }
    # IAC-736: a person's decision on the newest run of this task, read from the ledger.
    events, _ = ledger.read_events(os.path.join(found, ".crosscheck", "ledger.jsonl"))
    runs = [r for r in ledger.fold(events)["runs"] if r["task_id"] == task.id]
    newest = runs[-1] if runs else None
    queued = [f for f in (newest["findings"] if newest else []) if f["queued"]]
    if newest and newest["decision"] and newest["decision"]["action"] == "approve":
        return {"outcome": "done", "task_id": task.id, "run_id": newest["run_id"],
                "branch": branch, "repo": found}
    if newest and (queued or (newest["decision"] and newest["decision"]["action"] == "send_back")):
        out["run_id"] = newest["run_id"]
        out["decision"] = "give_to_kiro" if queued else "send_back"
        out["queued_findings"] = [{k: f[k] for k in ("id", "text", "severity", "file_line", "requirement_ids")}
                                  for f in queued]
    return out


def mark_done(data):
    path, spec = _fields(data)
    task_id = _field(data, "task_id", "str")
    try:
        _, spec_dir = _locate(path, spec)
    except RepoNotFound:
        return dict(_REPO_NOT_FOUND)
    path = os.path.join(spec_dir, "tasks.md")
    try:
        with open(path, "r", encoding="utf-8", newline="") as fh:
            text = fh.read()
    except (OSError, UnicodeDecodeError):
        return {"error": "missing_spec_file", "message": "cannot read tasks.md"}
    try:
        ticked = tasks_file.ticked_ids(text, task_id)
        new_text = tasks_file.mark_done(text, task_id)
    except tasks_file.UnknownTask as exc:
        return {"error": "unknown_task", "message": str(exc)}
    except tasks_file.MalformedSpec as exc:
        return {"error": "malformed_spec", "message": str(exc)}
    if new_text != text:
        try:
            with open(path, "w", encoding="utf-8", newline="") as fh:
                fh.write(new_text)
        except OSError:
            raise CliError("write_failed")
    return {"ticked": ticked}


# The git runner for the gate and fingerprint commands, runner(args, cwd).
# Tests replace it with a fake so that no real git runs.
GIT_RUNNER = gate_step._git_runner


def _repo_for(data):
    """The repo a command works on: `repo` (or the current directory), via find_repo."""
    path = _field(data, "repo", "str", required=False)
    found = repo_mod.find_repo(path if path is not None else os.getcwd(), None)
    if found is None:
        raise RepoNotFound()
    return found


def gate(data):
    command = _field(data, "check_command", "str")
    timeout = _field(data, "timeout", "num", gate_step.DEFAULT_TIMEOUT, required=False)
    try:
        found = _repo_for(data)
    except RepoNotFound:
        return dict(_REPO_NOT_FOUND)
    result = gate_step.run_check(found, command, timeout=timeout)
    out = {"status": result["status"], "exit_code": result["exit_code"],
           "output_tail": result["output_tail"], "diff": ""}
    if "reason" in result:
        out["reason"] = result["reason"]
    diff = gate_step.build_diff(found, GIT_RUNNER)
    if "diff" in diff:
        out["diff"] = diff["diff"]
    elif out["status"] == "passed":
        # The reviewer needs the diff, so a passed check without one is an error.
        out["status"] = "error"
        out["reason"] = diff["error"]
    return out


def fingerprint(data):
    try:
        found = _repo_for(data)
    except RepoNotFound:
        return dict(_REPO_NOT_FOUND)
    return {"digest": gate_step.fingerprint(found, GIT_RUNNER)}


def _text_field(data, name):
    """A required string field. Unlike _field, the empty string is allowed."""
    if name not in data:
        raise CliError("missing_field", field=name)
    if not isinstance(data[name], str):
        raise CliError("bad_input", field=name)
    return data[name]


def review_prompt(data):
    if "task" not in data:
        raise CliError("missing_field", field="task")
    task = data["task"]
    if not isinstance(task, dict):
        raise CliError("bad_input", field="task")
    text = _text_field(task, "text")
    requirement_text = _text_field(task, "requirement_text")
    diff = _text_field(data, "diff")
    return {"prompt": review.build_prompt(text, requirement_text, diff)}


def parse_verdict(data):
    verdict, findings = review.parse_verdict(_text_field(data, "text"))
    return {"verdict": verdict, "findings": findings}


def _ledger_path(data):
    return os.path.join(_repo_for(data), ".crosscheck", "ledger.jsonl")


def ledger_append(data):
    row = {k: v for k, v in data.items() if k != "repo"}
    try:
        path = _ledger_path(data)
    except RepoNotFound:
        return dict(_REPO_NOT_FOUND)
    try:
        ledger.append(path, row)
    except ValueError:
        raise CliError("bad_input")
    except OSError:
        raise CliError("write_failed")
    return {"ok": True}


def ledger_credits(data):
    run_id = _field(data, "run_id", "str")
    task_id = _field(data, "task_id", "str")
    step = _field(data, "step", "str")
    rnd = _field(data, "round", "int")
    credits = _field(data, "credits", "credits")
    try:
        path = _ledger_path(data)
    except RepoNotFound:
        return dict(_REPO_NOT_FOUND)
    try:
        ledger.set_credits(path, run_id, task_id, step, rnd, credits)
    except ValueError:
        raise CliError("bad_input")
    except OSError:
        raise CliError("write_failed")
    return {"ok": True}


COMMANDS = {"next-task": next_task, "mark-done": mark_done, "gate": gate,
            "fingerprint": fingerprint, "review-prompt": review_prompt,
            "parse-verdict": parse_verdict, "ledger-append": ledger_append,
            "ledger-credits": ledger_credits}


def main(argv=None, stdin=None, stdout=None):
    argv = sys.argv[1:] if argv is None else argv
    stdin = sys.stdin if stdin is None else stdin
    stdout = sys.stdout if stdout is None else stdout
    try:
        if len(argv) != 1:
            raise CliError("usage")
        handler = COMMANDS.get(argv[0])
        if handler is None:
            raise CliError("unknown_command")
        try:
            data = json.loads(stdin.read())
        except ValueError:
            raise CliError("bad_json")
        if not isinstance(data, dict):
            raise CliError("bad_input")
        result, code = handler(data), 0
    except CliError as exc:
        result, code = exc.payload, 1
    except Exception:
        result, code = {"error": "internal"}, 1
    stdout.write(json.dumps(result) + "\n")
    stdout.flush()
    return code


if __name__ == "__main__":
    sys.exit(main())
