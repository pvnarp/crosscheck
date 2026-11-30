"""Gate step: run the check command, build the diff, list files, fingerprint.

Every git call goes through one runner shape, runner(args, cwd), which takes a
git argument list and the repo path and returns stdout text. It raises when
git is missing or exits non-zero. Tests inject a fake runner.
"""
import hashlib
import os
import re
import shlex
import signal
import stat
import subprocess
import sys
import tempfile
import time

TAIL_LINES = 200
DEFAULT_TIMEOUT = 600
_SKIP_DIRS = frozenset([".git", "local", ".crosscheck", "node_modules", "__pycache__"])
_MASK = "[REDACTED]"

_MASKS = [
    (re.compile(r"(?i)(authorization\s*:\s*)[^\r\n]+"), r"\1" + _MASK),
    (re.compile(r"(?i)\b(bearer\s+)[A-Za-z0-9._~+/=-]{8,}"), r"\1" + _MASK),
    (re.compile(r"\bsk-[A-Za-z0-9_-]{8,}"), _MASK),
    (re.compile(r"\bgh[pousr]_[A-Za-z0-9]{16,}"), _MASK),
    (re.compile(r"\bgithub_pat_[A-Za-z0-9_]{16,}"), _MASK),
    (re.compile(r"(?i)\b([\w.-]*(?:key|token|secret|passw(?:or)?d)[\w.-]*[\"']?\s*[:=]\s*[\"']?)"
                r"[A-Za-z0-9+/=_-]{20,}"), r"\1" + _MASK),
]


def _mask(text):
    """Mask credential-shaped strings. A safety net, not a guarantee.

    Private on purpose: the shared redact() belongs to ledger.py (task 8).
    """
    for pattern, repl in _MASKS:
        text = pattern.sub(repl, text)
    return text


def _tail(text):
    return "\n".join(text.splitlines()[-TAIL_LINES:])


def _decode(raw):
    if raw is None:
        return ""
    if isinstance(raw, str):
        return raw
    return raw.decode("utf-8", "replace")


_PR_SET_CHILD_SUBREAPER = 36
_PR_GET_CHILD_SUBREAPER = 37


def _prctl():
    if not sys.platform.startswith("linux"):
        return None
    try:
        import ctypes
        return ctypes.CDLL(None, use_errno=True).prctl
    except (OSError, AttributeError, ImportError):
        return None


def _set_subreaper(on):
    """Make orphaned descendants of the check reparent to this process (Linux).

    Returns the previous setting, or None when it cannot be changed.
    """
    prctl = _prctl()
    if prctl is None:
        return None
    import ctypes
    old = ctypes.c_int(0)
    if prctl(_PR_GET_CHILD_SUBREAPER, ctypes.byref(old), 0, 0, 0) != 0:
        return None
    if prctl(_PR_SET_CHILD_SUBREAPER, 1 if on else 0, 0, 0, 0) != 0:
        return None
    return old.value


def _process_table():
    """{pid: (ppid, state)} from /proc, or None where there is no /proc."""
    try:
        entries = os.listdir("/proc")
    except OSError:
        return None
    table = {}
    for entry in entries:
        if not entry.isdigit():
            continue
        try:
            with open("/proc/%s/stat" % entry, "rb") as fh:
                data = fh.read()
        except OSError:
            continue
        rest = data[data.rfind(b")") + 2:].split()
        if len(rest) < 2:
            continue
        table[int(entry)] = (int(rest[1]), rest[0])
    return table


def _stop_leftovers(root_pid, before):
    """Kill every process the check left behind, then reap what reparented to us.

    Covers children that left the check's process group or session. With the
    subreaper set, an orphaned grandchild reparents to this process, so it is
    found as one of our children that did not exist before the check started.
    """
    me = os.getpid()
    for _ in range(50):
        table = _process_table()
        if table is None:
            return
        children = {}
        for pid, (ppid, _state) in table.items():
            children.setdefault(ppid, []).append(pid)
        # The check counts as a root only while it is still our child (alive or
        # an unreaped zombie). Once reaped, its pid may belong to another process.
        roots = [p for p in children.get(me, ()) if p not in before]
        found, todo = set(), list(roots)
        while todo:
            pid = todo.pop()
            for child in children.get(pid, ()):
                if child not in found:
                    found.add(child)
                    todo.append(child)
        found.update(p for p in roots if p in table)
        live = [p for p in found if table.get(p, (0, b"Z"))[1] != b"Z"]
        if not live:
            break
        for pid in live:
            try:
                os.kill(pid, signal.SIGKILL)
            except OSError:
                pass
        time.sleep(0.02)
    for pid, (ppid, _state) in (_process_table() or {}).items():
        if ppid == me and pid != root_pid and pid not in before:
            try:
                os.waitpid(pid, os.WNOHANG)
            except (ChildProcessError, OSError):
                pass


def _our_children():
    me = os.getpid()
    return {pid for pid, (ppid, _s) in (_process_table() or {}).items() if ppid == me}


def run_check(repo, check_command, timeout=DEFAULT_TIMEOUT):
    """Run the check command with no shell, a scrubbed environment and a temp HOME.

    Returns {status, exit_code, output_tail} and, for a timeout or an error, a
    reason. `passed` is exit 0, `failed` is non-zero or a timeout, `error` means
    the process could not be started.
    """
    try:
        argv = shlex.split(check_command)
    except (ValueError, AttributeError) as exc:
        return {"status": "error", "exit_code": None, "output_tail": "",
                "reason": "bad_command: %s" % exc}
    if not argv:
        return {"status": "error", "exit_code": None, "output_tail": "",
                "reason": "bad_command: empty command"}
    before = _our_children()
    old_subreaper = _set_subreaper(True)
    try:
        return _run(repo, argv, timeout, before)
    finally:
        if old_subreaper is not None:
            _set_subreaper(bool(old_subreaper))


def _run(repo, argv, timeout, before):
    with tempfile.TemporaryDirectory(prefix="crosscheck-home-") as home:
        env = {
            "PATH": os.environ.get("PATH", os.defpath),
            "HOME": home,
            "PYTHONDONTWRITEBYTECODE": "1",
        }
        try:
            proc = subprocess.Popen(
                argv, cwd=repo, env=env, shell=False, stdin=subprocess.DEVNULL,
                stdout=subprocess.PIPE, stderr=subprocess.STDOUT, start_new_session=True)
        except (OSError, ValueError) as exc:
            return {"status": "error", "exit_code": None, "output_tail": "",
                    "reason": _mask("%s: %s" % (type(exc).__name__, exc))}
        timed_out = False
        try:
            raw, _ = proc.communicate(timeout=timeout)
        except subprocess.TimeoutExpired:
            timed_out = True
            try:
                os.killpg(proc.pid, signal.SIGKILL)
            except OSError:
                proc.kill()
            _stop_leftovers(proc.pid, before)
            try:
                raw, _ = proc.communicate(timeout=5)
            except subprocess.TimeoutExpired:
                raw = b""
        # Nothing the check started may keep running after the gate step returns.
        _stop_leftovers(proc.pid, before)
    result = {
        "status": "failed" if timed_out or proc.returncode != 0 else "passed",
        "exit_code": None if timed_out else proc.returncode,
        "output_tail": _mask(_tail(_decode(raw))),
    }
    if timed_out:
        result["reason"] = "timeout after %s seconds" % timeout
    return result


def _git_runner(args, cwd):
    done = subprocess.run(args, cwd=cwd, stdin=subprocess.DEVNULL, capture_output=True,
                          check=True, env=dict(os.environ, GIT_OPTIONAL_LOCKS="0"))
    return done.stdout.decode("utf-8", "surrogateescape")


def _split_z(text):
    return [name for name in text.split("\0") if name]


def _git_mode(path):
    """The mode git would record: 120000, 100755 or 100644. Never follows a link."""
    st = os.lstat(path)
    if stat.S_ISLNK(st.st_mode):
        return "120000"
    return "100755" if st.st_mode & stat.S_IXUSR else "100644"


def _render_added(repo, name):
    path = os.path.join(repo, name)
    try:
        mode = _git_mode(path)
        if mode == "120000":
            # Like git, show the link's own text, never the file it points to.
            data = os.fsencode(os.readlink(path))
        else:
            with open(path, "rb") as fh:
                data = fh.read()
    except OSError:
        return "\n".join(["diff --git a/%s b/%s" % (name, name),
                          "(file could not be read)"]) + "\n"
    head = ["diff --git a/%s b/%s" % (name, name), "new file mode %s" % mode]
    if b"\0" in data:
        return "\n".join(head + ["Binary files /dev/null and b/%s differ" % name]) + "\n"
    text = data.decode("utf-8", "replace")
    lines = text.split("\n")
    no_newline = not text.endswith("\n")
    if not no_newline:
        lines.pop()
    head += ["--- /dev/null", "+++ b/%s" % name]
    if not lines:
        return "\n".join(head) + "\n"
    head.append("@@ -0,0 +1,%d @@" % len(lines))
    body = ["+" + line for line in lines]
    if no_newline:
        body.append("\\ No newline at end of file")
    return "\n".join(head + body) + "\n"


def build_diff(repo, runner=_git_runner):
    """`git diff HEAD` plus each untracked file as an added file. Read only.

    A repo with no commits yet is diffed against the empty tree, so staged
    files show as added. Returns {"diff": text}, or {"error": "git_unavailable"}
    when git fails.
    """
    try:
        try:
            tracked = runner(["git", "diff", "HEAD"], repo)
        except Exception:
            tracked = _diff_without_head(repo, runner)
        untracked = _split_z(runner(["git", "ls-files", "--others", "--exclude-standard", "-z"],
                                    repo))
    except Exception:
        return {"error": "git_unavailable"}
    parts = [tracked] if tracked else []
    if parts and not tracked.endswith("\n"):
        parts[0] += "\n"
    parts += [_render_added(repo, name) for name in untracked]
    return {"diff": "".join(parts)}


def _diff_without_head(repo, runner):
    """`git diff` against the empty tree, only when HEAD has no commit yet."""
    try:
        runner(["git", "rev-parse", "--verify", "--quiet", "HEAD"], repo)
    except Exception:
        # No HEAD commit, or git is not usable here. hash-object without -w
        # writes nothing; if git is unusable, the diff below raises.
        empty = runner(["git", "hash-object", "-t", "tree", "/dev/null"], repo).strip()
        return runner(["git", "diff", empty], repo)
    raise RuntimeError("HEAD exists but git diff HEAD failed")


def _walk(repo):
    found = []
    for base, dirs, files in os.walk(repo):
        dirs[:] = [d for d in dirs if d not in _SKIP_DIRS]
        for name in files:
            found.append(os.path.relpath(os.path.join(base, name), repo))
    return found


def list_files(repo, runner=_git_runner):
    """Files git tracks or would add, that exist. Walks the tree if git fails."""
    try:
        names = _split_z(runner(["git", "ls-files", "-co", "--exclude-standard", "-z"], repo))
    except Exception:
        names = _walk(repo)
    seen, kept = set(), []
    for name in names:
        path = os.path.join(repo, name)
        if name not in seen and (os.path.islink(path) or os.path.isfile(path)):
            seen.add(name)
            kept.append(name)
    return kept


def fingerprint(repo, runner=_git_runner):
    """Hex digest over the names, git modes and contents of list_files(repo, runner).

    A symlink counts by its own text, not the file it points to.
    """
    digest = hashlib.sha256()
    for name in sorted(list_files(repo, runner)):
        path = os.path.join(repo, name)
        try:
            mode = _git_mode(path)
            if mode == "120000":
                data = os.fsencode(os.readlink(path))
            else:
                with open(path, "rb") as fh:
                    data = fh.read()
            inner = mode + ":" + hashlib.sha256(data).hexdigest()
        except OSError:
            inner = "unreadable"
        encoded = name.encode("utf-8", "surrogateescape")
        digest.update(b"%d:" % len(encoded) + encoded + inner.encode("ascii") + b"\n")
    return digest.hexdigest()
