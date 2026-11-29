"""Guard: a PreToolUse hook that denies git writes, sign-in reads and writes outside the repo.

Exit 0 allows. Exit 2 denies, with a one-line reason on stderr. Any error exits 2.
The shell checks are pattern based. A command built at run time can evade them.
"""
import fnmatch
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
WRITE_WORDS = ("write", "edit", "patch", "create", "delete", "move", "rename")
READ_TOOLS = {"fs_read", "read", "grep", "glob"}
PATH_KEYS = {"path", "file_path", "filepath", "paths", "file", "image_paths", "notebook_path"}
CONTENT_KEYS = {"content", "file_text", "new_str", "old_str", "patch", "diff", "new_string", "old_string",
                "text", "contents"}
SIGNIN_RELS = (".claude/.credentials.json", ".codex/auth.json", ".local/share/kiro-cli")

HISTORY_WRITERS = {"commit", "push", "reset", "rebase", "merge", "cherry-pick", "revert", "am", "tag",
                   "update-ref", "commit-tree", "filter-branch", "replace", "notes"}
GIT_OPTS_WITH_ARG = {"-C", "-c", "--git-dir", "--work-tree", "--namespace", "--super-prefix", "--config-env"}
FORCE_SUBS = {"push", "branch", "checkout", "switch", "clean", "reset", "tag", "worktree", "rm", "mv", "add",
              "fetch", "submodule"}
VALUE_OPTS = {"--grep", "--author", "--committer", "-S", "-G", "-e", "--since", "--until", "--format",
              "--pretty"}
SHELLS = {"bash", "sh", "zsh", "dash", "ksh"}
SAFE_REDIRECT_TARGETS = {"/dev/null", "/dev/stdout", "/dev/stderr", "/dev/tty"}
CLUSTER_RE = re.compile(r"^-[A-Za-z]+$")
GLOB_CHARS = "*?["


class _Malformed(Exception):
    pass


class _Ctx:
    def __init__(self, root, home, branch, cwd):
        self.root = os.path.realpath(root)
        self.home = (home or "").rstrip("/")
        self.homes = {self.home, os.path.realpath(home).rstrip("/")} if home else set()
        self.branch = branch
        self.base = os.path.realpath(cwd) if isinstance(cwd, str) and cwd else self.root


class _State:
    """Working directory while walking one shell command. base None means unknown."""

    def __init__(self, base):
        self.base = base
        self.changed = False

    def copy(self):
        other = _State(self.base)
        other.changed = self.changed
        return other


def _deny(rule, advice):
    return "guard %s: %s" % (rule, advice)


def _expand(text, home):
    text = text.replace("${HOME}", home).replace("$HOME", home)
    return re.sub(r"(^|[\s'\"=:])~(?=/|$)", lambda m: m.group(1) + home, text)


def _signin_targets(ctx):
    return [home + "/" + rel for home in ctx.homes for rel in SIGNIN_RELS]


def _signin_hit(text, ctx):
    norm = re.sub(r"/{2,}", "/", _expand(text, ctx.home))
    candidates = [norm]
    for tok in re.split(r"[\s'\"=:;|&<>()`,]+", norm):
        if "/" in tok:
            candidates.append(os.path.normpath(tok))
    return any(t in c for t in _signin_targets(ctx) for c in candidates)


def _signin_path(path, ctx):
    """True if an absolute, expanded path is, is inside, or could glob to a sign-in file."""
    path = os.path.normpath(path)
    variants = {path}
    if not any(ch in path for ch in GLOB_CHARS):
        variants.add(os.path.realpath(path))
    for t in _signin_targets(ctx):
        for p in variants:
            if p == t or p.startswith(t + "/"):
                return True
            if any(ch in p for ch in GLOB_CHARS) and (fnmatch.fnmatchcase(t, p) or fnmatch.fnmatchcase(t + "/x", p)):
                return True
    return False


def _signin_token(tok, st, ctx):
    for part in re.split(r"[<>|&]+", tok):
        cands = [part]
        if "=" in part:
            cands.append(part.split("=", 1)[1])
        for c in cands:
            if not c or c.startswith("-"):
                continue
            e = _expand(c, ctx.home)
            if "$" in e:
                continue
            if os.path.isabs(e):
                p = e
            elif st.base is not None:
                p = os.path.join(st.base, e)
            else:
                continue
            if _signin_path(p, ctx):
                return True
    return False


def _signin_reason():
    return _deny("sign-in access", "sign-in files are off limits. Work only on files inside the repo.")


def _resolve(path, base, ctx):
    """Resolve a path against base. None when it is relative and base is unknown."""
    expanded = _expand(path, ctx.home)
    if not os.path.isabs(expanded):
        if base is None:
            return None
        expanded = os.path.join(base, expanded)
    return os.path.realpath(expanded)


def _inside_root(real, ctx):
    return real == ctx.root or real.startswith(ctx.root + os.sep)


def _outside_reason(path):
    return _deny("write outside repo", "%s is outside the repo. Write only under the repo root." % path)


def _add_path_value(val, out):
    if isinstance(val, str):
        out.append(val)
    elif isinstance(val, list):
        for item in val:
            if isinstance(item, str):
                out.append(item)
            elif isinstance(item, dict):
                _collect_paths(item, out)
            else:
                raise _Malformed("a path value is not a string")
    elif isinstance(val, dict):
        _collect_paths(val, out)
    else:
        raise _Malformed("a path value is not a string or list of strings")


def _collect_paths(obj, out):
    if isinstance(obj, dict):
        for key, val in obj.items():
            k = str(key).lower()
            if k in CONTENT_KEYS:
                continue
            if k in PATH_KEYS:
                _add_path_value(val, out)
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
        if c == "|" and i > 0 and cmd[i - 1] == ">":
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


def _unquote(word):
    try:
        parts = shlex.split(word)
    except ValueError:
        return word
    return parts[0] if parts else ""


def _redirect_targets(seg):
    """Targets of > >> >| &> found anywhere outside quotes. Fd duplications such as 2>&1 are skipped."""
    out, i, n, quote = [], 0, len(seg), None
    while i < n:
        c = seg[i]
        if quote:
            if c == "\\" and quote == '"' and i + 1 < n:
                i += 2
                continue
            if c == quote:
                quote = None
            i += 1
            continue
        if c == "\\":
            i += 2
            continue
        if c in "'\"":
            quote = c
            i += 1
            continue
        if c != ">":
            i += 1
            continue
        j = i + 1
        if j < n and seg[j] in ">|":
            j += 1
        if j < n and seg[j] == "&":
            m = re.match(r"\d+-?|-", seg[j + 1:])
            if m:
                i = j + 1 + m.end()
                continue
            j += 1
        while j < n and seg[j] in " \t":
            j += 1
        k, q = j, None
        while k < n:
            ch = seg[k]
            if q:
                if ch == "\\" and q == '"' and k + 1 < n:
                    k += 2
                    continue
                if ch == q:
                    q = None
                k += 1
                continue
            if ch == "\\":
                k += 2
                continue
            if ch in "'\"":
                q = ch
                k += 1
                continue
            if ch in " \t<>":
                break
            k += 1
        target = _unquote(seg[j:k])
        if target:
            out.append(target)
        i = max(k, i + 1)
    return out


def _is_short_cluster_with(arg, letters):
    return bool(CLUSTER_RE.match(arg)) and any(ch in letters for ch in arg[1:])


def _is_short_f(arg):
    return _is_short_cluster_with(arg, "f")


def _force_flag(sub, args):
    prev = None
    for a in args:
        if a.startswith("--force"):
            return a
        if sub in FORCE_SUBS:
            if _is_short_f(a):
                return a
        elif sub != "grep" and prev not in VALUE_OPTS and _is_short_f(a):
            return a
        prev = a
    return None


def _join_dir(base, target, ctx):
    """Directory reached by target from base. None when it cannot be known."""
    e = _expand(target, ctx.home)
    if e == "-" or any(ch in e for ch in "$`" + GLOB_CHARS):
        return None
    if os.path.isabs(e):
        return os.path.realpath(e)
    if base is None:
        return None
    return os.path.realpath(os.path.join(base, e))


def _check_git(args, ctx, st):
    dirs, i = [], 0
    while i < len(args):
        a = args[i]
        if a in GIT_OPTS_WITH_ARG:
            if a == "-C" and i + 1 < len(args):
                dirs.append(args[i + 1])
            i += 2
        elif a.startswith("-"):
            if a.startswith("-C") and len(a) > 2:
                dirs.append(a[2:])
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
        gbase = st.base
        for d in dirs:
            gbase = _join_dir(gbase, d, ctx)
        if gbase is None:
            return _deny("branch switch", "the directory for git %s is not known, so it is denied." % sub)
        if dirs or st.changed:
            branch = repo.read_branch(repo.find_repo(gbase, ctx.root))
        else:
            branch = ctx.branch
        if branch is None:
            return _deny("branch switch", "the current branch cannot be read, so git %s is denied." % sub)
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
                if a[1] in "bBcCtd" or _is_short_cluster_with(a, "bBcCtd"):
                    return _deny("branch switch", "git %s %s is not allowed. Stay on the current branch." % (sub, a))
            else:
                operands.append(a)
        if operands and (len(operands) > 1 or operands[0] != branch):
            return _deny("branch switch", "git %s %s leaves branch %s. Stay on it." % (sub, operands[0], branch))
    flag = _force_flag(sub, before_dd)
    if flag:
        return _deny("force flag", "git %s with %s is not allowed. Do not force." % (sub, flag))
    return None


def _check_write_target(target, st, ctx):
    if not target or target in SAFE_REDIRECT_TARGETS:
        return None
    expanded = _expand(target, ctx.home)
    if "$" in expanded or "`" in expanded:
        return _deny("write outside repo", "the target %s cannot be resolved. Use a plain path inside the repo." % target)
    real = _resolve(expanded, st.base, ctx)
    if real is None:
        return _deny("write outside repo", "the directory is unknown after cd, so %s cannot be checked. Use an absolute path inside the repo." % target)
    if not _inside_root(real, ctx):
        return _outside_reason(target)
    return None


def _apply_cd(toks, st, ctx):
    cmd = toks[0]
    if cmd == "popd":
        st.base, st.changed = None, True
        return
    args = [t for t in toks[1:] if t == "-" or not t.startswith("-")]
    st.changed = True
    if not args:
        st.base = os.path.realpath(ctx.home) if ctx.home else None
        return
    st.base = _join_dir(st.base, args[0], ctx)


def _analyze_shell(cmd, ctx, st, depth=0):
    if depth > 5:
        return None
    for seg in _split_segments(cmd):
        toks = _tokens(seg)
        if not toks:
            continue
        for idx, t in enumerate(toks):
            if os.path.basename(t) in SHELLS:
                for j in range(idx + 1, len(toks) - 1):
                    if toks[j] == "-c" or (CLUSTER_RE.match(toks[j]) and toks[j].endswith("c")):
                        reason = _analyze_shell(toks[j + 1], ctx, st.copy(), depth + 1)
                        if reason:
                            return reason
                        break
            elif t == "eval" and idx + 1 < len(toks):
                reason = _analyze_shell(" ".join(toks[idx + 1:]), ctx, st.copy(), depth + 1)
                if reason:
                    return reason
        for t in toks:
            if _signin_token(t, st, ctx):
                return _signin_reason()
        git_idx = next((k for k, t in enumerate(toks) if os.path.basename(t) == "git"), None)
        if git_idx is not None:
            reason = _check_git(toks[git_idx + 1:], ctx, st)
            if reason:
                return reason
        for target in _redirect_targets(seg):
            reason = _check_write_target(target, st, ctx)
            if reason:
                return reason
        for k, t in enumerate(toks):
            if os.path.basename(t) == "tee":
                for a in toks[k + 1:]:
                    if a.startswith("-") or ">" in a or "<" in a:
                        continue
                    reason = _check_write_target(a, st, ctx)
                    if reason:
                        return reason
                break
        if toks[0] in ("cd", "pushd", "popd"):
            _apply_cd(toks, st, ctx)
    return None


# ---------------------------------------------------------------- decide

def _tool_name(event):
    name = event.get("tool_name", event.get("toolName", event.get("tool")))
    if not isinstance(name, str) or not name.strip():
        raise _Malformed("the tool name is missing or not a string")
    return name.strip().split("/")[-1].split("__")[-1].lower()


def _tool_input(event):
    for key in ("tool_input", "toolInput", "input"):
        if key in event:
            return event[key]
    return None


def _command_of(tool_input):
    """Return the command string, or None when absent. Raise on a wrong type."""
    if not isinstance(tool_input, dict):
        return None
    for key in ("command", "cmd"):
        if key in tool_input:
            val = tool_input[key]
            if isinstance(val, str):
                return val
            if isinstance(val, list) and all(isinstance(v, str) for v in val):
                return " ".join(shlex.quote(v) for v in val)
            raise _Malformed("the command is not a string or list of strings")
    return None


def _decide(event, root, home, current_branch):
    name = _tool_name(event)
    tool_input = _tool_input(event)
    ctx = _Ctx(root, home, current_branch, event.get("cwd"))
    is_shell_name = name in SHELL_TOOLS
    is_write = name in WRITE_TOOLS or any(w in name for w in WRITE_WORDS)
    is_pathy = is_write or name in READ_TOOLS

    cmd = None
    if is_shell_name:
        cmd = _command_of(tool_input)
        if cmd is None:
            raise _Malformed("the shell command is missing")
    elif isinstance(tool_input, dict):
        try:
            cmd = _command_of(tool_input)
        except _Malformed:
            cmd = None
    if cmd is not None:
        if _signin_hit(cmd, ctx):
            return False, _signin_reason()
        reason = _analyze_shell(cmd, ctx, _State(ctx.base))
        if reason:
            return False, reason

    if is_pathy:
        if not isinstance(tool_input, dict):
            raise _Malformed("the tool input is missing")
        paths = []
        _collect_paths(tool_input, paths)
        for p in paths:
            resolved = _resolve(p, ctx.base, ctx)
            if _signin_hit(p, ctx) or _signin_hit(resolved, ctx) or _signin_token(p, _State(ctx.base), ctx):
                return False, _signin_reason()
            if is_write and not _inside_root(resolved, ctx):
                return False, _outside_reason(p)
    return True, ""


def decide(event, root, home, current_branch):
    """Return (allow, reason)."""
    if not isinstance(event, dict):
        return False, _deny("input", "the hook input is not a JSON object.")
    try:
        return _decide(event, root, home, current_branch)
    except _Malformed as exc:
        return False, _deny("input", "%s." % exc)


# ---------------------------------------------------------------- entry point

def _trace(path, event):
    tool_input = event.get("tool_input")
    keys = sorted(str(k) for k in tool_input.keys()) if isinstance(tool_input, dict) else []
    line = json.dumps({"tool": event.get("tool_name"), "keys": keys})
    with open(path, "a", encoding="utf-8") as fh:
        fh.write(line + "\n")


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
