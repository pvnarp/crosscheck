"""Guard: a PreToolUse hook that denies git writes, sign-in reads and writes outside the repo.

Exit 0 allows. Exit 2 denies, with a one-line reason on stderr. Any error exits 2.
The shell checks are pattern based. A command built at run time can evade them.
"""
import json
import os
import re
import shlex
import sys

if __package__ in (None, ""):
    sys.path[0] = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))

from crosscheck import repo  # noqa: E402

SHELL_TOOLS = {"shell", "execute_bash", "bash", "run_command", "control_bash_process"}
WRITE_TOOLS = {"write", "fs_write", "edit", "multiedit", "str_replace", "fs_append", "delete_file", "apply_patch"}
READ_TOOLS = {"fs_read", "read", "grep", "glob"}
PATH_KEYS = {"path", "file_path", "filepath", "paths", "file", "image_paths"}
CONTENT_KEYS = {"content", "file_text", "new_str", "old_str", "patch", "diff", "new_string", "old_string",
                "text", "contents"}
SIGNIN_RELS = (".claude/.credentials.json", ".codex/auth.json", ".local/share/kiro-cli")

HISTORY_WRITERS = {"commit", "push", "reset", "rebase", "merge", "cherry-pick", "revert", "am", "tag",
                   "update-ref", "commit-tree", "filter-branch", "replace", "notes"}
GIT_OPTS_WITH_ARG = {"-C", "-c", "--git-dir", "--work-tree", "--namespace", "--super-prefix", "--config-env"}
SHELLS = {"bash", "sh", "zsh", "dash", "ksh"}
SAFE_REDIRECT_TARGETS = {"/dev/null", "/dev/stdout", "/dev/stderr", "/dev/tty"}
REDIRECT_RE = re.compile(r"^(?:\d*|&)(?:>>|>\||>)(.*)$")
CLUSTER_RE = re.compile(r"^-[A-Za-z]+$")


class _Ctx:
    def __init__(self, root, home, branch, cwd):
        self.root = os.path.realpath(root)
        self.home = (home or "").rstrip("/")
        self.homes = {self.home, os.path.realpath(home).rstrip("/")} if home else set()
        self.branch = branch
        self.base = cwd if isinstance(cwd, str) and cwd else self.root


def _deny(rule, advice):
    return "guard %s: %s" % (rule, advice)


def _expand(text, home):
    text = text.replace("${HOME}", home).replace("$HOME", home)
    return re.sub(r"(^|[\s'\"=:])~(?=/|$)", lambda m: m.group(1) + home, text)


def _signin_hit(text, ctx):
    norm = re.sub(r"/{2,}", "/", _expand(text, ctx.home))
    candidates = [norm]
    for tok in re.split(r"[\s'\"=:;|&<>()`,]+", norm):
        if "/" in tok:
            candidates.append(os.path.normpath(tok))
    for home in ctx.homes:
        for rel in SIGNIN_RELS:
            target = home + "/" + rel
            if any(target in c for c in candidates):
                return True
    return False


def _signin_reason():
    return _deny("sign-in access", "sign-in files are off limits. Work only on files inside the repo.")


def _resolve(path, ctx):
    expanded = _expand(path, ctx.home)
    return os.path.realpath(os.path.join(ctx.base, expanded))


def _inside_root(real, ctx):
    return real == ctx.root or real.startswith(ctx.root + os.sep)


def _outside_reason(path):
    return _deny("write outside repo", "%s is outside the repo. Write only under the repo root." % path)


def _collect_paths(obj, out):
    if isinstance(obj, dict):
        for key, val in obj.items():
            k = str(key).lower()
            if k in CONTENT_KEYS:
                continue
            if k in PATH_KEYS:
                if isinstance(val, str):
                    out.append(val)
                elif isinstance(val, (list, dict)):
                    _collect_paths(val, out)
                    if isinstance(val, list):
                        out.extend(v for v in val if isinstance(v, str))
            elif isinstance(val, (dict, list)):
                _collect_paths(val, out)
    elif isinstance(obj, list):
        for item in obj:
            if isinstance(item, (dict, list)):
                _collect_paths(item, out)


# ---------------------------------------------------------------- shell

def _split_segments(cmd):
    """Split on && || ; | newline & ( ) and backtick, outside quotes."""
    segs, cur, quote, i, n = [], [], None, 0, len(cmd)
    while i < n:
        c = cmd[i]
        if quote:
            cur.append(c)
            if c == "\\" and quote == '"' and i + 1 < n:
                cur.append(cmd[i + 1])
                i += 2
                continue
            if c == quote:
                quote = None
            i += 1
            continue
        if c == "\\" and i + 1 < n:
            cur.append(c)
            cur.append(cmd[i + 1])
            i += 2
            continue
        if c in "'\"":
            quote = c
            cur.append(c)
            i += 1
            continue
        if c == "&" and ((i > 0 and cmd[i - 1] in "<>") or (i + 1 < n and cmd[i + 1] == ">")):
            cur.append(c)
            i += 1
            continue
        if c in ";\n|&`()":
            segs.append("".join(cur))
            cur = []
            i += 1
            continue
        cur.append(c)
        i += 1
    segs.append("".join(cur))
    return [s for s in segs if s.strip()]


def _tokens(seg):
    try:
        return shlex.split(seg)
    except ValueError:
        return seg.split()


def _is_short_cluster_with(arg, letters):
    return bool(CLUSTER_RE.match(arg)) and any(ch in letters for ch in arg[1:])


def _check_git(args, ctx):
    i = 0
    while i < len(args):
        a = args[i]
        if a in GIT_OPTS_WITH_ARG:
            i += 2
        elif a.startswith("-"):
            i += 1
        else:
            break
    if i >= len(args):
        return None
    sub, rest = args[i], args[i + 1:]
    before_dd = rest[:rest.index("--")] if "--" in rest else rest

    if sub in HISTORY_WRITERS:
        return _deny("git write", "git %s is not allowed. Leave changes in the working tree; Claude Code commits." % sub)
    if sub == "stash" and not (rest and rest[0] in ("list", "show")):
        return _deny("git write", "git stash is not allowed except list and show.")
    if sub == "branch":
        for a in before_dd:
            if a in ("--delete", "--move", "--copy", "--force") or _is_short_cluster_with(a, "dDmMcCf"):
                return _deny("git write", "git branch %s changes branches and is not allowed." % a)
    if sub in ("checkout", "switch"):
        operands = []
        for a in rest:
            if a == "--":
                return _deny("branch switch", "git %s -- <path> is not allowed. Edit the file instead." % sub)
            if a == "-":
                operands.append(a)
            elif a.startswith("--"):
                if a.split("=")[0] in ("--orphan", "--detach", "--create", "--force-create", "--track"):
                    return _deny("branch switch", "git %s %s is not allowed. Stay on the current branch." % (sub, a))
            elif a.startswith("-"):
                if _is_short_cluster_with(a, "bBcCtd"):
                    return _deny("branch switch", "git %s %s is not allowed. Stay on the current branch." % (sub, a))
            else:
                operands.append(a)
        if operands:
            if ctx.branch is None:
                return _deny("branch switch", "the current branch cannot be read, so git %s is denied." % sub)
            if len(operands) > 1 or operands[0] != ctx.branch:
                return _deny("branch switch", "git %s %s leaves branch %s. Stay on it." % (sub, operands[0], ctx.branch))
    for a in before_dd:
        if a.startswith("--force") or _is_short_cluster_with(a, "f"):
            return _deny("force flag", "git %s with %s is not allowed. Do not force." % (sub, a))
    return None


def _check_redirect_target(target, ctx):
    if not target or target.startswith("&") or target in SAFE_REDIRECT_TARGETS:
        return None
    real = _resolve(target, ctx)
    if not _inside_root(real, ctx):
        return _outside_reason(target)
    return None


def _analyze_shell(cmd, ctx, depth=0):
    if depth > 5:
        return None
    for seg in _split_segments(cmd):
        toks = _tokens(seg)
        if not toks:
            continue
        for idx, t in enumerate(toks):
            base = os.path.basename(t)
            if base in SHELLS:
                for j in range(idx + 1, len(toks) - 1):
                    if toks[j] == "-c" or (CLUSTER_RE.match(toks[j]) and toks[j].endswith("c")):
                        reason = _analyze_shell(toks[j + 1], ctx, depth + 1)
                        if reason:
                            return reason
                        break
            elif t == "eval" and idx + 1 < len(toks):
                reason = _analyze_shell(" ".join(toks[idx + 1:]), ctx, depth + 1)
                if reason:
                    return reason
        git_idx = next((k for k, t in enumerate(toks) if os.path.basename(t) == "git"), None)
        if git_idx is not None:
            reason = _check_git(toks[git_idx + 1:], ctx)
            if reason:
                return reason
        k = 0
        while k < len(toks):
            t = toks[k]
            m = REDIRECT_RE.match(t)
            if m:
                target = m.group(1)
                if not target and k + 1 < len(toks):
                    target = toks[k + 1]
                    k += 1
                reason = _check_redirect_target(target, ctx)
                if reason:
                    return reason
            elif os.path.basename(t) == "tee":
                for a in toks[k + 1:]:
                    if a.startswith("-") or REDIRECT_RE.match(a):
                        continue
                    reason = _check_redirect_target(a, ctx)
                    if reason:
                        return reason
            k += 1
    return None


# ---------------------------------------------------------------- decide

def _tool_name(event):
    name = event.get("tool_name") or event.get("toolName") or event.get("tool") or ""
    if not isinstance(name, str):
        return ""
    return name.strip().split("/")[-1].lower()


def decide(event, root, home, current_branch):
    """Return (allow, reason)."""
    if not isinstance(event, dict):
        return False, _deny("input", "the hook input is not a JSON object.")
    name = _tool_name(event)
    tool_input = event.get("tool_input", event.get("toolInput", event.get("input")))
    if not isinstance(tool_input, dict):
        tool_input = {}
    ctx = _Ctx(root, home, current_branch, event.get("cwd"))

    if name in SHELL_TOOLS:
        cmd = tool_input.get("command", tool_input.get("cmd", ""))
        if isinstance(cmd, list):
            cmd = " ".join(str(c) for c in cmd)
        if not isinstance(cmd, str):
            cmd = ""
        if _signin_hit(cmd, ctx):
            return False, _signin_reason()
        reason = _analyze_shell(cmd, ctx)
        if reason:
            return False, reason
        return True, ""

    if name in READ_TOOLS or name in WRITE_TOOLS:
        paths = []
        _collect_paths(tool_input, paths)
        for p in paths:
            if _signin_hit(p, ctx) or _signin_hit(_resolve(p, ctx), ctx):
                return False, _signin_reason()
            if name in WRITE_TOOLS and not _inside_root(_resolve(p, ctx), ctx):
                return False, _outside_reason(p)
    return True, ""


# ---------------------------------------------------------------- entry point

def _trace(path, event):
    try:
        keys = sorted(event.get("tool_input", {}).keys()) if isinstance(event.get("tool_input"), dict) else []
        line = json.dumps({"tool": event.get("tool_name"), "keys": keys})
        with open(path, "a", encoding="utf-8") as fh:
            fh.write(line + "\n")
    except Exception:
        pass


def _arg(argv, flag, default):
    if flag in argv:
        i = argv.index(flag)
        if i + 1 < len(argv):
            return argv[i + 1]
        raise ValueError("%s needs a value" % flag)
    return default


def main(argv=None, stdin=None, stderr=None):
    argv = list(sys.argv[1:] if argv is None else argv)
    stdin = stdin or sys.stdin
    stderr = stderr or sys.stderr
    try:
        root = _arg(argv, "--root", "/work/crosscheck")
        home = _arg(argv, "--home", os.path.expanduser("~"))
        trace = _arg(argv, "--trace-keys", None)
        text = stdin.read()
        if not text.strip():
            raise ValueError("empty input")
        event = json.loads(text)
        if not isinstance(event, dict):
            raise ValueError("input is not a JSON object")
        if trace:
            _trace(trace, event)
        cwd = event.get("cwd")
        found = repo.find_repo(cwd if isinstance(cwd, str) and cwd else root, root)
        allow, reason = decide(event, root, home, repo.read_branch(found))
    except Exception as exc:
        stderr.write("guard error: %s. Denied (fail closed).\n" % str(exc).replace("\n", " "))
        return 2
    if allow:
        return 0
    stderr.write(reason.replace("\n", " ") + "\n")
    return 2


if __name__ == "__main__":
    sys.exit(main())
