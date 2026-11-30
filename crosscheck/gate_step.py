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
import subprocess
import tempfile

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
    (re.compile(r"(?i)\b([\w.-]*(?:key|token|secret|passw(?:or)?d)[\w.-]*\s*[:=]\s*[\"']?)"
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
            try:
                raw, _ = proc.communicate(timeout=5)
            except subprocess.TimeoutExpired:
                raw = b""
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


def _render_added(repo, name):
    path = os.path.join(repo, name)
    head = ["diff --git a/%s b/%s" % (name, name), "new file mode 100644"]
    try:
        with open(path, "rb") as fh:
            data = fh.read()
    except OSError:
        return "\n".join(head + ["(file could not be read)"]) + "\n"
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

    Returns {"diff": text}, or {"error": "git_unavailable"} when git fails.
    """
    try:
        tracked = runner(["git", "diff", "HEAD"], repo)
        untracked = _split_z(runner(["git", "ls-files", "--others", "--exclude-standard", "-z"],
                                    repo))
    except Exception:
        return {"error": "git_unavailable"}
    parts = [tracked] if tracked else []
    if parts and not tracked.endswith("\n"):
        parts[0] += "\n"
    parts += [_render_added(repo, name) for name in untracked]
    return {"diff": "".join(parts)}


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
        if name not in seen and os.path.isfile(os.path.join(repo, name)):
            seen.add(name)
            kept.append(name)
    return kept


def fingerprint(repo, runner=_git_runner):
    """Hex digest over the names and contents of list_files(repo, runner)."""
    digest = hashlib.sha256()
    for name in sorted(list_files(repo, runner)):
        try:
            with open(os.path.join(repo, name), "rb") as fh:
                inner = hashlib.sha256(fh.read()).hexdigest()
        except OSError:
            inner = "unreadable"
        encoded = name.encode("utf-8", "surrogateescape")
        digest.update(b"%d:" % len(encoded) + encoded + inner.encode("ascii") + b"\n")
    return digest.hexdigest()
