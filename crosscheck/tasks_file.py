"""Parse a spec's tasks.md and requirements.md, pick the open task, tick boxes."""
import os
import re
from collections import namedtuple

Task = namedtuple("Task", "id title state requirement_ids subtasks line")
Subtask = namedtuple("Subtask", "id title state line")
Requirement = namedtuple("Requirement", "id title story criteria")

_STATES = {" ": "open", "-": "in_progress", "x": "done"}

_TASK_RE = re.compile(r"^- \[(.)\] (\d+)\. (.*?)\s*$")
_SUB_RE = re.compile(r"^[ \t]+- \[(.)\] (\d+\.\d+) (.*?)\s*$")
# A citation is a whole line, not a mention inside other text.
_CITE_RE = re.compile(r"^\s*_Requirements:\s*([^_\n]*)_\s*$")
_FENCE_RE = re.compile(r"^\s*(`{3,}|~{3,})")
_REQ_ID_RE = re.compile(r"^\d+(\.\d+)?$")
_REQ_HEAD_RE = re.compile(r"^### Requirement (\d+):\s*(.*?)\s*$")
_CRIT_RE = re.compile(r"^(\d+)\.\s+(.*?)\s*$")
_STORY_PREFIX = "**User story:**"
_BOX_RE = re.compile(r"\[[ \-x]\]")


class UnknownRequirement(Exception):
    """A cited requirement or criterion id does not exist."""


class UnknownTask(Exception):
    """A top-level task id does not exist."""


class MissingSpecFile(Exception):
    """tasks.md or requirements.md is missing."""


class MalformedSpec(Exception):
    """A task or sub-task checkbox holds something other than a space, - or x."""


def _state(mark, number):
    if mark not in _STATES:
        raise MalformedSpec("line %d: checkbox [%s] is not [ ], [-] or [x]" % (number, mark))
    return _STATES[mark]


def _lines(text):
    return text.splitlines()


def parse_tasks(text):
    """Return a list of Task, one per top-level checkbox item."""
    tasks = []
    current = None
    fence = None
    for number, raw in enumerate(_lines(text), start=1):
        f = _FENCE_RE.match(raw)
        if fence is not None:
            # Inside a code fence nothing is a task, a sub-task or a citation.
            if f and f.group(1)[0] == fence[0] and len(f.group(1)) >= len(fence):
                fence = None
            if raw and not raw[0].isspace() and current is not None:
                tasks.append(current)
                current = None
            continue
        if f:
            fence = f.group(1)
            if raw and not raw[0].isspace() and current is not None:
                tasks.append(current)
                current = None
            continue
        m = _TASK_RE.match(raw)
        if m:
            if current is not None:
                tasks.append(current)
            current = {
                "id": m.group(2), "title": m.group(3), "state": _state(m.group(1), number),
                "ids": [], "subs": [], "line": number,
            }
            continue
        if current is None:
            continue
        if raw and not raw[0].isspace():
            # A non-indented line ends the task block (heading or prose).
            tasks.append(current)
            current = None
            continue
        s = _SUB_RE.match(raw)
        if s:
            current["subs"].append(Subtask(s.group(2), s.group(3), _state(s.group(1), number), number))
        c = _CITE_RE.search(raw)
        if c:
            for rid in c.group(1).split(","):
                rid = rid.strip()
                if rid and rid not in current["ids"]:
                    current["ids"].append(rid)
    if current is not None:
        tasks.append(current)
    return [Task(t["id"], t["title"], t["state"], t["ids"], t["subs"], t["line"]) for t in tasks]


def task_block(text, task):
    """The task's lines from tasks.md, verbatim: its own line, every sub-task with
    its detail lines, and its citations. The block ends where parse_tasks ends it,
    at the next line that is not indented. Trailing blank lines are dropped."""
    lines = text.splitlines(keepends=True)[task.line - 1:]
    block = lines[:1]
    for raw in lines[1:]:
        if raw.strip("\r\n") and not raw[0].isspace():
            break
        block.append(raw)
    while len(block) > 1 and not block[-1].strip():
        block.pop()
    # Line endings inside the block are kept as written; the last one is dropped.
    return "".join(block).rstrip("\r\n")


def next_open_task(tasks):
    """First task whose state is open, else None. In-progress and done are skipped."""
    for task in tasks:
        if task.state == "open":
            return task
    return None


def parse_requirements(text):
    """Return {"1": Requirement(id, title, story, criteria={"1": text})}."""
    reqs = {}
    cur = None
    mode = None
    last_crit = None
    for raw in _lines(text):
        m = _REQ_HEAD_RE.match(raw)
        if m:
            cur = {"id": m.group(1), "title": m.group(2), "story": [], "criteria": {}}
            reqs[cur["id"]] = cur
            mode = None
            last_crit = None
            continue
        if cur is None:
            continue
        if raw.startswith("#"):
            mode = "criteria" if raw.strip().lower() == "#### acceptance criteria" else None
            last_crit = None
            continue
        stripped = raw.strip()
        if raw.startswith(_STORY_PREFIX):
            mode = "story"
            cur["story"] = [raw[len(_STORY_PREFIX):].strip()]
            continue
        if not stripped:
            if mode == "story":
                mode = None
            last_crit = None
            continue
        if mode == "story":
            cur["story"].append(stripped)
        elif mode == "criteria":
            c = _CRIT_RE.match(raw)
            if c and not raw[0].isspace():
                last_crit = c.group(1)
                cur["criteria"][last_crit] = c.group(2)
            elif last_crit is not None:
                cur["criteria"][last_crit] += " " + stripped
    return {k: Requirement(v["id"], v["title"], " ".join(v["story"]), v["criteria"])
            for k, v in reqs.items()}


def requirement_text(reqs, ids):
    """Story and cited criteria for ids ("N" is all of N, "N.M" is one criterion).

    Output follows the order ids first name each requirement. Raises
    UnknownRequirement, naming the id, when a requirement or criterion is missing.
    """
    order = []
    picked = {}
    for rid in ids:
        if not isinstance(rid, str) or not _REQ_ID_RE.match(rid):
            raise UnknownRequirement("invalid requirement id: %r" % (rid,))
        num, _, crit = rid.partition(".")
        req = reqs.get(num)
        if req is None:
            raise UnknownRequirement("unknown requirement id: %s" % rid)
        if crit and crit not in req.criteria:
            raise UnknownRequirement("unknown criterion id: %s" % rid)
        if num not in picked:
            picked[num] = []
            order.append(num)
        wanted = [crit] if crit else list(req.criteria)
        for c in wanted:
            if c not in picked[num]:
                picked[num].append(c)
    blocks = []
    for num in order:
        req = reqs[num]
        out = ["Requirement %s: %s" % (num, req.title)]
        if req.story:
            out.append("User story: " + req.story)
        for c in picked[num]:
            out.append("%s.%s %s" % (num, c, req.criteria[c]))
        blocks.append("\n".join(out))
    return "\n\n".join(blocks)


def read_spec(spec_dir):
    """Return (tasks_text, requirements_text) from a spec folder."""
    texts = []
    for name in ("tasks.md", "requirements.md"):
        path = os.path.join(spec_dir, name)
        try:
            with open(path, "r", encoding="utf-8", newline="") as fh:
                texts.append(fh.read())
        except (OSError, UnicodeDecodeError) as exc:
            raise MissingSpecFile("cannot read %s: %s" % (name, exc.__class__.__name__))
    return texts[0], texts[1]


def _targets(text, task_id):
    """Line numbers (1-based) of boxes mark_done would change, with their ids."""
    task = None
    for t in parse_tasks(text):
        if t.id == task_id:
            task = t
            break
    if task is None:
        raise UnknownTask("unknown task id: %s" % task_id)
    if task.state == "done":
        return []
    return [(task.id, task.line)] + [(sub.id, sub.line) for sub in task.subtasks]


def ticked_ids(text, task_id):
    """Ids of the task and its sub-tasks that mark_done leaves ticked. Empty for a done task."""
    return [i for i, _ in _targets(text, task_id)]


def mark_done(text, task_id):
    """Return text with the task's box and its sub-task boxes set to [x]; nothing else changes."""
    targets = {n for _, n in _targets(text, task_id)}
    if not targets:
        return text
    out = []
    for number, raw in enumerate(text.splitlines(keepends=True), start=1):
        if number in targets:
            raw = _BOX_RE.sub("[x]", raw, count=1)
        out.append(raw)
    return "".join(out)
