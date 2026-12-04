"""Guard: a PreToolUse hook that denies git writes, sign-in reads and writes outside the repo.

The repo root is `--root DIR`, default the repo this script lives in. `--also-root DIR` (repeatable) adds
more allowed repo roots, so one hook can guard sibling repos. Each must be an absolute, existing directory,
else the guard fails closed.
Exit 0 allows. Exit 2 denies, with a one-line reason on stderr. Any error exits 2.
The event cwd is the base for relative tool paths. Nothing replaces it and no session is exempt: the owner
dropped the global hook and the session map (IAC-720, round 3), and the guard runs as a per-agent hook.
On a case-insensitive filesystem, sign-in paths and the roots compare after NFD, casefold, NFD (so long s,
the Kelvin sign and NFC against NFD spellings meet). On any filesystem, a path that exists is also compared
with each existing sign-in path by os.path.samefile, which catches hard links and any alias the filesystem
merges. For a path with a glob, the literal ancestors (every component before the first glob character) get
the same check, so `cache/*` through a symlink to a sign-in folder is denied.
Every path operand with a glob character is also expanded, component by component with os.scandir and
fnmatch, from the original operand and a literal base (a glob character in the cwd is not a pattern, `..`
goes through the real folder a wildcard matched, a dot name matches only a dot pattern, ** is not
recursive). Each match gets the same checks, so `ca*/fake.json`, `ca*/../kiro-cli/x` and `cached-*` are
denied when they reach a sign-in file. More than 1000 matches, more than 20000 directory entries listed or
more than 2 seconds of expansion is denied (Crew's default spec hook timeout is 30 seconds, and a call goes
through when a spec hook times out). One budget covers the whole guard call, every operand, segment and nested
shell together. Expansion runs only in a second pass, after every other check (git writes, sign-in literals,
writes outside the repo) has passed, so a trailing `git push` is denied without any expansion. A pattern that
cannot be expanded keeps the earlier decision.
Accepted cost (IAC-720 round 6): fnmatch does not model POSIX bracket syntax, so an operand holding a
character class `[[:alpha:]]`, an equivalence class `[[=a=]]` or a collating symbol `[[.x.]]` is denied, fail
closed. That also denies benign uses such as `cat docs/[[:upper:]]*.md`.
Accepted limit (owner decision, IAC-720 P3): the agent hook paths in the agent specs are single quoted, so an
install path that itself holds a single quote can break out of the quotes. Crew computes {APP_ROOT} and
{APP_DATA} from the app name (~/.kiro/crew/apps/crosscheck), so an agent cannot choose that path.
The shell checks are pattern based. A command built at run time can evade them.
Crew hands a stored hook a display title as the tool name (`Terminal`, `Replace in File`, `Creating s2.txt`),
while a per-agent hook sees the kiro-cli tool name (see docs/decisions.md). A title with spaces is judged by
its first word. A call whose input holds a non-empty string
`command` is analysed as a shell call whatever its tool name or title (IAC-724: Crew hands a spec hook a
KAS working-directory permission check named as a read, with the shell input). A shell tool call
(including `Terminal`)
with no command to read is denied. A title or tool name that writes files counts as a write tool, even when
it also holds a read word (`get_and_save` is a write). A tool the guard does not recognize, and that is not
a read, shell or write tool, is checked as a write when its input carries a path key. Reads of paths inside
the repo stay allowed. A write must name a target: a path in its input, else a path in its display title
(`Creating s2.txt`), else it is denied. A namespaced tool (`@server/tool`, `mcp__server__tool`) is not a
write by a write word in its name; it is checked as a write only when it carries a known path key, so a
namespaced tool that writes under another key is not caught. A tool input that is not an object, or a path
key whose value is null, empty, an empty list or not a string, is denied for every tool except a patch string.
Shell commands are first syntax checked with `bash -n`, which runs nothing. bash is required:
without it every shell call is denied.
"""
import fnmatch
import json
import os
import re
import shlex
import subprocess
import sys
import time
import unicodedata

if __package__ in (None, ""):
    sys.path[0] = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))

from crosscheck import repo  # noqa: E402

SHELL_TOOLS = {"shell", "execute_bash", "bash", "run_command", "control_bash_process", "exec_command",
               "shell_command", "local_shell", "run_shell_command", "execute_command", "terminal"}
WRITE_TOOLS = {"write", "fs_write", "edit", "multiedit", "str_replace", "fs_append", "delete_file", "apply_patch"}
WRITE_WORDS = ("write", "edit", "patch", "create", "creating", "delete", "deleting", "move", "moving",
               "rename", "renaming", "replace", "replacing", "append", "writing", "editing", "patching",
               "save", "saving")
READ_TOOLS = {"fs_read", "read", "grep", "glob"}
# A name made of these words reads. Used only to tell an unrecognized read tool from an unrecognized
# tool that carries a path.
READ_WORDS = {"read", "view", "open", "cat", "list", "ls", "search", "find", "show", "get", "grep", "glob",
              "head", "tail", "stat", "fetch", "reading", "viewing", "opening", "listing", "searching"}
NEEDS_PATH = {"fs_read", "read"}
PATH_KEYS = {"path", "file_path", "filepath", "paths", "file", "image_paths", "notebook_path"}
CONTENT_KEYS = {"content", "file_text", "new_str", "old_str", "patch", "diff", "new_string", "old_string",
                "text", "contents"}
SIGNIN_RELS = (".claude/.credentials.json", ".codex/auth.json", ".local/share/kiro-cli")

HISTORY_WRITERS = {"commit", "push", "reset", "rebase", "merge", "cherry-pick", "revert", "am", "tag",
                   "update-ref", "commit-tree", "filter-branch", "replace", "notes"}
GIT_OPTS_WITH_ARG = {"-C", "-c", "--git-dir", "--work-tree", "--namespace", "--super-prefix", "--config-env"}
VALUE_OPTS = {"--grep", "--author", "--committer", "-S", "-G", "-e", "--since", "--until", "--format",
              "--pretty"}
SHELLS = {"bash", "sh", "zsh", "dash", "ksh"}
SAFE_REDIRECT_TARGETS = {"/dev/null", "/dev/stdout", "/dev/stderr", "/dev/tty"}
CLUSTER_RE = re.compile(r"^-[A-Za-z]+$")
GLOB_CHARS = "*?["
POSIX_CLASS_RE = re.compile(r"\[[!^]?\]?[^\]]*\[[:=.]")
MAX_GLOB_MATCHES = 1000
# Expansion budgets. Crew's default spec hook timeout is 30 seconds (HOOK_TIMEOUT_DEFAULT in kiro_crew
# hooks.py, max 300) and the agent files set none. Past either budget the guard denies, well before the
# timeout, because Crew lets a call through when a spec hook times out.
MAX_GLOB_ENTRIES = 20000
GLOB_SECONDS = 2.0
# Short options whose value may be attached (git log -Sfoo): letters after them are the value, not flags.
VALUE_SHORT = "SGLOe"
ALT_REPO_OPTS = ("--git-dir", "--work-tree")
ALT_REPO_ENV = ("GIT_DIR=", "GIT_WORK_TREE=")
WORKDIR_KEYS = ("workdir", "cwd", "working_directory", "working_dir")
PATCH_KEYS = ("patch", "input", "diff")
KEYWORDS = {"if", "then", "else", "elif", "fi", "do", "done", "while", "until", "for", "!", "{", "}", "time"}
PREFIX_WORDS = {"env", "sudo", "exec", "command", "nohup", "time"}
HEREDOC_RE = re.compile(r"<<(-?)[ \t]*('[^']*'|\"[^\"]*\"|[^\s;|&<>()]+)")
PATCH_HEADER_RE = re.compile(r"^\*\*\* (?:Add File|Update File|Delete File|Move to): (.+)$", re.M)
MAX_DEPTH = 5


class _Malformed(Exception):
    pass


def fold_text(text):
    """Fold a path for a case-insensitive, normalization-insensitive filesystem (APFS on a Mac).

    NFD, then casefold, then NFD again, so long s (U+017F), the Kelvin sign (U+212A) and NFC against NFD
    spellings all meet. Used only when the filesystem probe says case-insensitive.
    """
    return unicodedata.normalize("NFD", unicodedata.normalize("NFD", text).casefold())


def _case_insensitive_fs(path):
    """True if the filesystem holding path ignores letter case (the Mac default volume).

    Probes the nearest existing parent: the same name with its case swapped must be the same file.
    Falls back to the platform default (darwin and win32 are case insensitive) when no name on the way
    up has a letter to swap. Never creates or opens a file.
    """
    probe = os.path.realpath(path) if path else os.sep
    while True:
        if os.path.lexists(probe):
            name = os.path.basename(probe)
            if name.swapcase() != name:
                alt = os.path.join(os.path.dirname(probe), name.swapcase())
                try:
                    return os.path.lexists(alt) and os.path.samefile(alt, probe)
                except OSError:
                    return False
        parent = os.path.dirname(probe)
        if parent == probe:
            return sys.platform in ("darwin", "win32")
        probe = parent


class _Ctx:
    def __init__(self, root, home, branch, cwd, extra_roots=()):
        self.root = os.path.realpath(root)
        try:
            self.roots = [self.root] + repo.extra_roots(extra_roots)
        except ValueError as exc:
            raise _Malformed(str(exc))
        self.home = (home or "").rstrip("/")
        self.homes = {self.home, os.path.realpath(home).rstrip("/")} if home else set()
        # Sign-in paths are compared in lower case on a case-insensitive filesystem, where .CODEX/AUTH.JSON
        # reaches .codex/auth.json. On a case-sensitive one the comparison stays exact.
        self.ignore_case = _case_insensitive_fs(home or self.root)
        self.branch = branch
        self.base = os.path.realpath(cwd) if isinstance(cwd, str) and cwd else self.root
        # One expansion budget per guard call, shared by every glob in it. Glob expansion is off until the
        # cheap checks have passed (see _decide), and the clock starts when it is switched on.
        self.expand = False
        self.deadline = None
        self.visited = 0
        self.max_entries = MAX_GLOB_ENTRIES
        self.seconds = GLOB_SECONDS

    def start_expansion(self):
        self.expand = True
        self.deadline = time.monotonic() + self.seconds

    def fold(self, text):
        return fold_text(text) if self.ignore_case else text


class _State:
    """Possible working directories while walking one shell command. None means unknown.

    A cd can fail or be skipped and the shell goes on, so the old directory stays possible: in
    alts for later commands, and in chain until the current && chain ends (commands joined to the
    cd by && run only if it succeeded).
    """

    def __init__(self, base):
        self.base = base
        self.alts = set()
        self.chain = set()
        self.changed = False

    def possible(self):
        return {self.base} | self.alts

    def copy(self):
        other = _State(self.base)
        other.alts, other.chain, other.changed = set(self.alts), set(self.chain), self.changed
        return other


def _end_chain(st):
    st.alts |= st.chain
    st.chain = set()
    st.alts.discard(st.base)


def _deny(rule, advice):
    return "guard %s: %s" % (rule, advice)


def _expand(text, home):
    text = text.replace("${HOME}", home).replace("$HOME", home)
    return re.sub(r"(^|[\s'\"=:])~(?=/|$)", lambda m: m.group(1) + home, text)


def _signin_targets(ctx):
    return [ctx.fold(home + "/" + rel) for home in ctx.homes for rel in SIGNIN_RELS]


def _signin_hit(text, ctx):
    norm = ctx.fold(re.sub(r"/{2,}", "/", _expand(text, ctx.home)))
    candidates = [norm]
    for tok in re.split(r"[\s'\"=:;|&<>()`,]+", norm):
        if "/" in tok:
            candidates.append(os.path.normpath(tok))
    return any(t in c for t in _signin_targets(ctx) for c in candidates)


def _literal_prefix(path):
    """The components of path before the first one that holds a glob character. Unchanged without a glob."""
    if not any(ch in path for ch in GLOB_CHARS):
        return path
    kept = []
    for part in path.split("/"):
        if any(ch in part for ch in GLOB_CHARS):
            break
        kept.append(part)
    prefix = "/".join(kept)
    return prefix or ("/" if path.startswith("/") else ".")


def _same_file_as_signin(path, ctx, literal=False):
    """True if path, or a folder above it, is the same file as an existing sign-in path (os.path.samefile).

    Catches any alias the filesystem itself merges: a hard link, or a spelling the folding missed. Only
    stats paths. A path with a NUL is skipped. A path with a glob character is judged by its literal
    ancestors, every component before the first glob character: `cache/*` is checked as `cache`, so a glob
    through an alias of a sign-in folder is denied. literal=True skips that trimming, for a path that
    is already a glob match (a file may be named `a*`).
    """
    if "\0" in path:
        return False
    if not literal:
        path = _literal_prefix(path)
    protected = []
    for home in ctx.homes:
        for rel in SIGNIN_RELS:
            target = home + "/" + rel
            if os.path.lexists(target):
                protected.append(target)
    if not protected:
        return False
    probe = path
    while True:
        if os.path.lexists(probe):
            for target in protected:
                try:
                    if os.path.samefile(probe, target):
                        return True
                except OSError:
                    continue
        parent = os.path.dirname(probe)
        if parent == probe:
            return False
        probe = parent


def _expand_operand(operand, base, ctx):
    """Expand a glob operand the way the shell does, component by component, and return the matches.

    operand is the original text (never normalized). A relative operand starts at base, which stays
    literal: a glob character in the base folder is not a pattern. A `..` component is kept as a name, so
    the filesystem resolves it through the real, possibly symlinked, folder a wildcard matched. A dot name
    matches only a pattern part that starts with a dot, and ** acts as *. Each entry listed counts against
    one budget for the whole guard call (ctx: MAX_GLOB_ENTRIES entries and GLOB_SECONDS seconds, shared by
    every operand, segment and nested shell); more than MAX_GLOB_MATCHES matches or the budget spent is
    denied (fail closed). A folder that cannot be listed is skipped.
    """
    shown = operand if os.path.isabs(operand) else os.path.join(base or "", operand)

    def too_many():
        return _Malformed("the globs in this command need more than %d directory entries or %s seconds to "
                          "expand (at %s), too many to check" % (ctx.max_entries, ctx.seconds, shown))

    parts = [p for p in operand.split("/") if p not in ("", ".")]
    frontier = ["/" if os.path.isabs(operand) else (base or ".")]
    for index, part in enumerate(parts):
        last = index == len(parts) - 1
        nxt = []
        for cur in frontier:
            if not any(ch in part for ch in GLOB_CHARS):
                nxt.append(os.path.join(cur, part))
                continue
            try:
                entries = os.scandir(cur)
            except (OSError, ValueError):
                continue
            with entries:
                for entry in entries:
                    ctx.visited += 1
                    if ctx.visited > ctx.max_entries or time.monotonic() > ctx.deadline:
                        raise too_many()
                    name = entry.name
                    if name.startswith(".") and not part.startswith("."):
                        continue
                    if not fnmatch.fnmatchcase(name, part):
                        continue
                    try:
                        if not last and not entry.is_dir():
                            continue
                    except OSError:
                        continue
                    nxt.append(os.path.join(cur, name))
                    if len(nxt) > MAX_GLOB_MATCHES:
                        raise _Malformed("the glob %s matches more than %d paths, too many to check"
                                         % (shown, MAX_GLOB_MATCHES))
        frontier = nxt
    return [p for p in frontier if os.path.lexists(p)]


def _glob_matches_signin(operand, base, ctx):
    """Expand a glob operand (see _expand_operand) and check each match as a sign-in path.

    A pattern that cannot be expanded keeps the earlier decision.
    """
    if "\0" in operand or (base and "\0" in base) or not ctx.expand:
        return False
    for match in _expand_operand(operand, base, ctx):
        if _same_file_as_signin(match, ctx, literal=True):
            return True
        folded = {ctx.fold(os.path.normpath(match)), ctx.fold(os.path.realpath(match))}
        for t in _signin_targets(ctx):
            if any(p == t or p.startswith(t + "/") for p in folded):
                return True
    return False


def _signin_path(operand, ctx, base=None):
    """True if an expanded path operand is, is inside, or could glob to a sign-in file.

    A relative operand is read against base, which stays literal. The operand is not normalized before
    it is expanded or probed: `..` after a symlink goes through the real folder, as the shell does.
    """
    has_glob = any(ch in operand for ch in GLOB_CHARS)
    if has_glob and POSIX_CLASS_RE.search(operand):
        raise _Malformed("the operand %s has a POSIX character class or collating bracket expression "
                         "([:, [= or [.), which the guard cannot expand, so it is denied" % operand)
    full = operand if os.path.isabs(operand) else os.path.join(base or "", operand)
    lit = _literal_prefix(operand)
    lit_full = lit if os.path.isabs(lit) else os.path.join(base or "", lit)
    if _same_file_as_signin(lit_full, ctx, literal=True):
        return True
    if has_glob:
        # A glob: its literal ancestors still resolve through symlinks, and must not be a sign-in path.
        variants = {os.path.normpath(full), os.path.realpath(lit_full)}
    else:
        variants = {os.path.normpath(full), os.path.realpath(full)}
    variants = {ctx.fold(p) for p in variants}
    for t in _signin_targets(ctx):
        for p in variants:
            if p == t or p.startswith(t + "/"):
                return True
            if has_glob and (fnmatch.fnmatchcase(t, p) or fnmatch.fnmatchcase(t + "/x", p)):
                return True
    if has_glob and _glob_matches_signin(operand, base, ctx):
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
                # The directory is a variable: judge the part after it as a relative path.
                if _signin_tail(re.sub(r"^.*\$(\{\w*\}|\w*)", "", e), ctx):
                    return True
                continue
            if os.path.isabs(e):
                if _signin_path(e, ctx):
                    return True
                continue
            for b in st.possible():
                if b is None:
                    if _signin_tail(e, ctx):
                        return True
                elif _signin_path(e, ctx, b):
                    return True
    return False


def _signin_tail(rel, ctx):
    """With the directory unknown, True if a relative path could name a sign-in file: some run of
    its parts is the tail of a sign-in path, such as auth.json, .codex/auth.json or kiro-cli."""
    comps = [ctx.fold(x) for x in os.path.normpath(rel.lstrip("/")).split("/") if x not in ("", ".", "..")]
    tails = set()
    for r in SIGNIN_RELS:
        parts = r.split("/")
        tails.update(ctx.fold("/".join(parts[k:])) for k in range(len(parts)))
    for start in range(len(comps)):
        for end in range(start + 1, len(comps) + 1):
            head = "/".join(comps[start:end])
            if head.strip("*?/") and any(fnmatch.fnmatchcase(t, head) for t in tails):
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
    """True if real is inside the root or one of the extra allowed roots (IAC-720)."""
    return any(real == r or real.startswith(r + os.sep) for r in ctx.roots)


def _outside_reason(path):
    return _deny("write outside repo", "%s is outside the repo. Write only under the repo root." % path)


def _add_path_value(val, out, strict):
    if isinstance(val, str):
        out.append(val)
    elif isinstance(val, list):
        for item in val:
            if isinstance(item, str):
                out.append(item)
            elif isinstance(item, dict):
                before = len(out)
                _collect_paths(item, out, strict)
                if strict and len(out) == before:
                    raise _Malformed("a path list item names no path")
            elif strict:
                raise _Malformed("a path value is not a string")
    elif isinstance(val, dict):
        before = len(out)
        _collect_paths(val, out, strict)
        if strict and len(out) == before:
            raise _Malformed("a path value names no path")
    elif strict:
        raise _Malformed("a path value is not a string or list of strings")
    if strict and isinstance(val, list) and not val:
        raise _Malformed("a path list is empty")


def _collect_paths(obj, out, strict=True):
    """Collect path values. strict raises on a path key holding something other than strings."""
    if isinstance(obj, dict):
        for key, val in obj.items():
            k = str(key).lower()
            if k in CONTENT_KEYS:
                continue
            if k in PATH_KEYS:
                _add_path_value(val, out, strict)
            elif isinstance(val, (dict, list)):
                _collect_paths(val, out, strict)
    elif isinstance(obj, list):
        for item in obj:
            if isinstance(item, (dict, list)):
                _collect_paths(item, out, strict)


def _patch_paths(text):
    """Destinations named by apply_patch headers. File content lines are not read."""
    return [p.strip() for p in PATCH_HEADER_RE.findall(text)]


# ---------------------------------------------------------------- shell

def _quoted_sub_end(cmd, i):
    """cmd[i:] starts after "$(" inside double quotes. Return the index of the matching ")"."""
    depth, quote, n = 1, None, len(cmd)
    while i < n:
        c = cmd[i]
        if quote == "'":
            if c == "'":
                quote = None
        elif c == "\\":
            i += 1
        elif quote == '"':
            if c == '"':
                quote = None
            elif c == "$" and i + 1 < n and cmd[i + 1] == "(":
                depth += 1
                i += 1
        elif c in "'\"":
            quote = c
        elif c == "(":
            depth += 1
        elif c == ")":
            depth -= 1
            if depth == 0:
                return i
        i += 1
    return n


def _body_subs(body):
    """Command substitutions in an unquoted heredoc body, which the shell expands."""
    subs, i, n = [], 0, len(body)
    while i < n:
        c = body[i]
        if c == "\\":
            i += 2
            continue
        if body.startswith("$(", i):
            end = _quoted_sub_end(body, i + 2)
            subs.append(body[i + 2:end])
            i = end + 1
            continue
        if c == "`":
            end = body.find("`", i + 1)
            end = n if end < 0 else end
            subs.append(body[i + 1:end])
            i = end + 1
            continue
        i += 1
    return subs


def _command_words(line):
    """The command word of each simple command on a line, skipping keywords and VAR=value."""
    words = []
    for piece in re.split(r"&&|\|\||[|;&()]", line):
        ws = piece.split()
        while ws and (ws[0] in KEYWORDS or ws[0] in PREFIX_WORDS or re.match(r"^\w+=", ws[0])):
            ws.pop(0)
        if ws:
            words.append(os.path.basename(ws[0]))
    return words


def _split_items(cmd):
    """Split a command into ("seg", text), ("op", op) and ("sub", text) items, outside quotes.

    Ops are ; newline && || | & ( ) and backtick; "$(" is reported as "(". A command substitution
    inside double quotes is reported as a "sub" item, since the shell still runs it.
    """
    items, cur, quote, i, n = [], [], None, 0, len(cmd)
    heredocs, line_start = [], 0

    def flush():
        if "".join(cur).strip():
            items.append(("seg", "".join(cur)))
        del cur[:]

    while i < n:
        c = cmd[i]
        if quote:
            cur.append(c)
            if quote == '"' and c == "\\" and i + 1 < n:
                cur.append(cmd[i + 1])
                i += 2
                continue
            if quote == '"' and c == "$" and i + 1 < n and cmd[i + 1] == "(":
                end = _quoted_sub_end(cmd, i + 2)
                items.append(("sub", cmd[i + 2:end]))
                cur.append(cmd[i + 1:end + 1])
                i = end + 1
                continue
            if quote == '"' and c == "`":
                end = cmd.find("`", i + 1)
                end = n if end < 0 else end
                items.append(("sub", cmd[i + 1:end]))
                cur.append(cmd[i + 1:end + 1])
                i = end + 1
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
        if c == "#" and (i == 0 or cmd[i - 1] in " \t\n;&|()"):
            while i < n and cmd[i] != "\n":
                i += 1
            continue
        if cmd.startswith("<<<", i):
            cur.append("<<<")
            i += 3
            continue
        if cmd.startswith("<<", i):
            m = HEREDOC_RE.match(cmd, i)
            if m:
                word = m.group(2)
                is_code = bool(set(_command_words(cmd[line_start:i])) & (SHELLS | {"eval"}))
                quoted = any(q in word for q in "'\"\\")
                heredocs.append((word.replace("'", "").replace('"', "").replace("\\", ""), bool(m.group(1)),
                                 is_code, quoted))
                cur.append(m.group(0))
                i = m.end()
                continue
        if c == "\n":
            pos = i + 1
            for delim, strip_tabs, is_code, quoted in heredocs:
                body = []
                while pos < n:
                    nl = cmd.find("\n", pos)
                    nl = n if nl < 0 else nl
                    text = cmd[pos:nl]
                    pos = nl + 1
                    if (text.lstrip("\t") if strip_tabs else text) == delim:
                        break
                    body.append(text)
                if is_code:
                    items.append(("sub", "\n".join(body)))
                elif not quoted:
                    items.extend(("sub", sub) for sub in _body_subs("\n".join(body)))
            heredocs = []
            line_start = pos
            text = "".join(cur).split()
            continuing = (items and items[-1][0] == "op" and items[-1][1] in ("&&", "||", "|") and not text) \
                or (text and text[-1] == "{")
            if continuing:
                cur.append(" ")
            else:
                flush()
                items.append(("op", "\n"))
            i = pos
            continue
        two = cmd[i:i + 2]
        if two in ("&&", "||"):
            flush()
            items.append(("op", two))
            i += 2
            continue
        if two == "$(":
            flush()
            items.append(("op", "("))
            i += 2
            continue
        if c in ";\n|&`()":
            flush()
            items.append(("op", c))
            i += 1
            continue
        cur.append(c)
        i += 1
    flush()
    if items and items[-1][0] == "op" and items[-1][1] in ("&&", "||", "|"):
        raise _Malformed("the command ends with %s and is incomplete" % items[-1][1])
    return items


def _tokens(seg):
    try:
        return shlex.split(seg)
    except ValueError as exc:
        raise _Malformed("the command cannot be parsed (%s)" % exc)


def _unquote(word):
    try:
        parts = shlex.split(word)
    except ValueError:
        return word
    return parts[0] if parts else ""


def _cut_start(seg, i):
    """Start of the redirect operator at seg[i], including a leading &, < (for <>) or fd number."""
    if i > 0 and seg[i - 1] in "&<":
        return i - 1
    t = i
    while t > 0 and seg[t - 1].isdigit():
        t -= 1
    return t if t < i and (t == 0 or seg[t - 1] in " \t") else i


def _word_end(seg, k):
    """Index just past the shell word starting at seg[k]."""
    n, q = len(seg), None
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
    return k


def _scan_redirects(seg):
    """Find > >> >| &> <> redirects anywhere outside quotes, and strip < << <<< input redirects.

    Return (targets, stripped): the write target words, and the segment with every redirect
    removed, so that `git push>log` and `git push<in` read as `git push`. Fd duplications such as
    2>&1 have no target.
    """
    out, cuts, i, n, quote = [], [], 0, len(seg), None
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
        if c == "<":
            j = i + 1
            while j < n and seg[j] == "<" and j - i < 3:
                j += 1
            if j < n and seg[j] == ">":
                i = j
                continue
            if j < n and seg[j] == "&":
                m = re.match(r"\d+-?|-", seg[j + 1:])
                end = j + 1 + (m.end() if m else 0)
                cuts.append((_cut_start(seg, i), end))
                i = end
                continue
            while j < n and seg[j] in " \t":
                j += 1
            k = _word_end(seg, j)
            cuts.append((_cut_start(seg, i), k))
            i = max(k, i + 1)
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
                cuts.append((_cut_start(seg, i), j + 1 + m.end()))
                i = j + 1 + m.end()
                continue
            j += 1
        while j < n and seg[j] in " \t":
            j += 1
        k = _word_end(seg, j)
        target = _unquote(seg[j:k])
        if not target:
            raise _Malformed("a redirect has no target")
        out.append(target)
        cuts.append((_cut_start(seg, i), k))
        i = max(k, i + 1)
    stripped, last = [], 0
    for a, b in cuts:
        stripped.append(seg[last:a])
        stripped.append(" ")
        last = max(last, b)
    stripped.append(seg[last:])
    return out, "".join(stripped)


def _is_short_cluster_with(arg, letters):
    return bool(CLUSTER_RE.match(arg)) and any(ch in letters for ch in arg[1:])


def _is_short_f(arg):
    """True for a short-option cluster holding -f, ignoring letters after a value option (-Sfoo)."""
    if not CLUSTER_RE.match(arg):
        return False
    for ch in arg[1:]:
        if ch == "f":
            return True
        if ch in VALUE_SHORT:
            return False
    return False


def _force_flag(sub, args):
    """The first force flag, skipping words that a value option such as --grep or -e consumes."""
    prev = None
    for a in args:
        if prev in VALUE_OPTS:
            prev = None
            continue
        if a.startswith("--force") or (sub != "grep" and _is_short_f(a)):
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


def _check_git(args, ctx, st, prefix=()):
    dirs, i = [], 0
    alt_repo = any(t.startswith(ALT_REPO_ENV) for t in prefix)
    while i < len(args):
        a = args[i]
        if a in ALT_REPO_OPTS or a.startswith(tuple(o + "=" for o in ALT_REPO_OPTS)):
            alt_repo = True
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
        return _deny("git write", "git %s is not allowed. Git writes belong to the PR flow, not to Crew workers. Leave changes in the working tree." % sub)
    if sub == "stash" and not (rest and rest[0] in ("list", "show")):
        return _deny("git write", "git stash is not allowed except list and show.")
    if sub == "branch":
        for a in before_dd:
            if a in ("--delete", "--move", "--copy", "--force") or _is_short_cluster_with(a, "dDmMcCf"):
                return _deny("git write", "git branch %s changes branches and is not allowed." % a)
    if sub in ("checkout", "switch"):
        if alt_repo:
            return _deny("branch switch", "git %s with --git-dir, --work-tree, GIT_DIR or GIT_WORK_TREE is not allowed." % sub)
        branches = set()
        for gbase in st.possible():
            for d in dirs:
                gbase = _join_dir(gbase, d, ctx)
            if gbase is None:
                return _deny("branch switch", "the directory for git %s is not known, so it is denied." % sub)
            if dirs or st.changed:
                branches.add(repo.read_branch(repo.find_repo(gbase, ctx.root)))
            else:
                branches.add(ctx.branch)
        if None in branches or len(branches) != 1:
            return _deny("branch switch", "the current branch cannot be read for certain, so git %s is denied." % sub)
        branch = branches.pop()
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
    """A write target must be inside the repo from every directory the shell may be in."""
    if not target or target in SAFE_REDIRECT_TARGETS:
        return None
    expanded = _expand(target, ctx.home)
    if "$" in expanded or "`" in expanded:
        return _deny("write outside repo", "the target %s cannot be resolved. Use a plain path inside the repo." % target)
    for b in st.possible():
        real = _resolve(expanded, b, ctx)
        if real is None:
            return _deny("write outside repo", "the folder for the write to %s depends on an earlier cd that may fail, so it cannot be checked. Join the cd to the write with && or use an absolute path inside the repo." % target)
        if not _inside_root(real, ctx):
            return _outside_reason(target)
    return None


def _apply_cd(toks, st, ctx, prev_op, certain=False):
    """Move every possible directory. A directory outside the repo becomes unknown.

    prev_op "||" means the cd may be skipped while later commands still run. certain means a
    failed cd stops the shell (cd x || exit).
    """
    old = st.possible()
    st.changed = True
    if toks[0] == "popd":
        target = None
    else:
        args = [t for t in toks[1:] if t == "-" or not t.startswith("-")]
        target = args[0] if args else (ctx.home or None)

    def move(b):
        if target is None:
            return None
        d = _join_dir(b, target, ctx)
        return d if d is not None and _inside_root(d, ctx) else None

    st.base, moved = move(st.base), {move(a) for a in st.alts}
    if certain:
        st.alts = moved
    elif prev_op == "||":
        st.alts = moved | old
    else:
        st.chain |= old
        st.alts = moved
    st.alts.discard(st.base)


def _env_chdir(toks):
    """The directory `env -C DIR` or `env --chdir=DIR` starts its command in, or None."""
    for k, t in enumerate(toks):
        if os.path.basename(t) != "env":
            continue
        rest = toks[k + 1:]
        for j, a in enumerate(rest):
            if a in ("-C", "--chdir"):
                return rest[j + 1] if j + 1 < len(rest) else ""
            if a.startswith("--chdir="):
                return a[len("--chdir="):]
            if a.startswith("-C"):
                return a[2:]
            if not a.startswith("-") and not re.match(r"^\w+=", a):
                break
    return None


def _strip_cd_prefix(toks):
    """Drop words before a cd that still run it in this shell: keywords, builtin, command, VAR=x.

    Returns the last keyword dropped, or None.
    """
    keyword = None
    while toks and (toks[0] in KEYWORDS or toks[0] in ("builtin", "command") or re.match(r"^\w+=", toks[0])):
        word = toks.pop(0)
        if word in KEYWORDS:
            keyword = word
    return keyword


def _analyze_segment(seg, ctx, st, depth):
    raw = _tokens(seg)
    if not raw:
        return None
    targets, stripped = _scan_redirects(seg)
    toks = _tokens(stripped) or raw
    chdir = _env_chdir(toks)
    if chdir is not None:
        # The child command runs in that directory; this shell's own redirects do not move.
        outer, st = st, st.copy()
        _apply_cd(["cd", chdir] if chdir else ["popd"], st, ctx, None, certain=True)
    else:
        outer = st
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
    for t in raw:
        if _signin_token(t, st, ctx):
            return _signin_reason()
    git_idx = next((k for k, t in enumerate(toks) if os.path.basename(t) == "git"), None)
    if git_idx is not None:
        reason = _check_git(toks[git_idx + 1:], ctx, st, toks[:git_idx])
        if reason:
            return reason
    for target in targets:
        reason = _check_write_target(target, outer, ctx)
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
    return None


def _analyze_shell(cmd, ctx, st, depth=0):
    """Walk one shell command. ( ), $( ) and backticks run in a subshell, so a cd inside them
    does not carry over. A cd in a pipeline or in the background leaves the directory unknown."""
    if depth > MAX_DEPTH:
        return _deny("nesting", "the command nests shells more than %d deep, so it cannot be checked." % MAX_DEPTH)
    items = _split_items(cmd)
    stack, in_backtick = [], False
    for idx, (kind, val) in enumerate(items):
        if kind == "op":
            if val == "(" or (val == "`" and not in_backtick):
                stack.append(st)
                st = st.copy()
                in_backtick = in_backtick or val == "`"
            elif val == ")" or val == "`":
                if val == "`":
                    in_backtick = False
                if stack:
                    st = stack.pop()
            elif val in (";", "\n", "||", "&"):
                _end_chain(st)
            continue
        if kind == "sub":
            reason = _analyze_shell(val, ctx, st.copy(), depth + 1)
            if reason:
                return reason
            continue
        reason = _analyze_segment(val, ctx, st, depth)
        if reason:
            return reason
        toks = _tokens(val)
        keyword = _strip_cd_prefix(toks)
        if toks and toks[0] in ("cd", "pushd", "popd"):
            prev_op = items[idx - 1][1] if idx > 0 and items[idx - 1][0] == "op" else None
            next_op = items[idx + 1][1] if idx + 1 < len(items) and items[idx + 1][0] == "op" else None
            after = _tokens(items[idx + 2][1]) if idx + 2 < len(items) and items[idx + 2][0] == "seg" else []
            certain = next_op == "||" and bool(after) and after[0] == "exit"
            if prev_op == "|" or next_op in ("|", "&"):
                st.base, st.changed = None, True
            elif keyword in ("then", "else", "elif", "do"):
                # Inside if or a loop the cd may not run, or may run more than once.
                _apply_cd(toks, st, ctx, "||")
                if keyword == "do" and not os.path.isabs(_expand(toks[1] if len(toks) > 1 else "/", ctx.home)):
                    st.base = None
            else:
                _apply_cd(toks, st, ctx, prev_op, certain)
    return None


# ---------------------------------------------------------------- decide

def _tool_name(event):
    name = event.get("tool_name", event.get("toolName", event.get("tool")))
    if not isinstance(name, str) or not name.strip():
        raise _Malformed("the tool name is missing or not a string")
    stripped = name.strip()
    if re.search(r"\s", stripped):
        # A display title such as "Replace in File" or "Read file '/a/b'": the first word says what it does.
        short = stripped.split()[0].lower()
    else:
        short = stripped.split("/")[-1].split("__")[-1].lower()
    if not short:
        raise _Malformed("the tool name %r has no tool part" % name)
    return short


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
                if not val or not val[0].strip():
                    raise _Malformed("the command list is empty or has no program")
                return " ".join(shlex.quote(v) for v in val)
            raise _Malformed("the command is not a string or list of strings")
    return None


def _start_state(tool_input, ctx):
    """Shell state at the start of a command: the event cwd, or the tool's own workdir key."""
    st = _State(ctx.base)
    if isinstance(tool_input, dict):
        for key in WORKDIR_KEYS:
            if key in tool_input:
                val = tool_input[key]
                if not isinstance(val, str) or not val.strip():
                    raise _Malformed("the %s value is not a usable path" % key)
                st.base, st.changed = _join_dir(st.base, val, ctx), True
                break
    return st


_TITLE_PATH_RE = re.compile(r"/|\.\w")


def _is_namespaced(event):
    """True for a tool name with a server part, such as `@kirocrew-dashboard/session_create` or `mcp__a__b`.

    A display title (a name with spaces) is never namespaced, even when it holds a path.
    """
    name = event.get("tool_name", event.get("toolName", event.get("tool")))
    if not isinstance(name, str):
        return False
    stripped = name.strip()
    return not re.search(r"\s", stripped) and ("/" in stripped or "__" in stripped)


def _title_paths(event):
    """Path-like words after the first word of a display title, such as s2.txt in "Creating s2.txt".

    A word counts only if it holds a slash or a dot before a letter or digit, so "Replace in File"
    names no path.
    """
    name = event.get("tool_name", event.get("toolName", event.get("tool")))
    parts = name.strip().split(None, 1) if isinstance(name, str) else []
    if len(parts) < 2:
        return []
    words = (w.strip("'\"`,;:()[]") for w in parts[1].split())
    return [w for w in words if w and _TITLE_PATH_RE.search(w)]


def _tool_paths(name, tool_input, is_write, is_pathy, title_paths=(), has_cmd=False):
    """Paths the tool names. Every path value must be readable; a write must name a target.

    A call with a non-empty command string is a shell call (IAC-724), so a read that names no file is
    allowed. A write still needs a target, from its input or its display title.
    """
    paths = []
    if not is_pathy:
        if not isinstance(tool_input, dict):
            raise _Malformed("the tool input is not an object, so the guard cannot read it")
        _collect_paths(tool_input, paths)
        if any(not p.strip() for p in paths):
            raise _Malformed("a path is empty")
        return paths
    if isinstance(tool_input, str) and is_write:
        paths = _patch_paths(tool_input)
        if not paths:
            raise _Malformed("the patch names no file")
        return paths
    if not isinstance(tool_input, dict):
        raise _Malformed("the tool input is missing")
    _collect_paths(tool_input, paths)
    if is_write:
        for key in PATCH_KEYS:
            if isinstance(tool_input.get(key), str):
                paths.extend(_patch_paths(tool_input[key]))
    if name in NEEDS_PATH and not paths and not has_cmd:
        raise _Malformed("the read names no file")
    if any(not p.strip() for p in paths):
        raise _Malformed("a path is empty")
    if is_write and not paths:
        # No path in the input: fall back to a path named in the display title, else deny.
        paths = list(title_paths)
        if not paths:
            raise _Malformed("the guard could not read a target path for this write, so it cannot be checked")
    return paths


def _reject_constant(name):
    raise ValueError("%s is not valid JSON" % name)


def _syntax_check(cmd):
    """Deny any shell syntax error. bash -n reads the command and runs nothing."""
    try:
        proc = subprocess.run(["bash", "-n", "-c", cmd], stdin=subprocess.DEVNULL, capture_output=True,
                              text=True, timeout=5)
    except (OSError, subprocess.SubprocessError) as exc:
        raise _Malformed("the shell syntax could not be checked (%s)" % exc)
    if proc.returncode != 0:
        first = (proc.stderr.strip().splitlines() or ["syntax error"])[0]
        raise _Malformed("the command has a shell syntax error: %s" % first)


def _decide(event, root, home, current_branch, extra_roots=()):
    name = _tool_name(event)
    tool_input = _tool_input(event)
    cwd = event.get("cwd")
    if cwd is not None and (not isinstance(cwd, str) or not cwd.strip()):
        raise _Malformed("the event cwd is not a usable path")
    ctx = _Ctx(root, home, current_branch, event.get("cwd"), extra_roots)
    # Two passes. The first runs every check except glob expansion (git writes, sign-in literals, writes
    # outside the repo, for every segment). Only when nothing is denied does the second pass expand globs,
    # under one budget for the whole call.
    allow, reason = _check(event, name, tool_input, ctx)
    if not allow:
        return allow, reason
    ctx.start_expansion()
    return _check(event, name, tool_input, ctx)


def _check(event, name, tool_input, ctx):
    is_shell_name = name in SHELL_TOOLS
    has_write_word = any(w in name for w in WRITE_WORDS)
    # A namespaced tool (`@server/tool`, `mcp__server__tool`) is not a write by its name alone: it is checked
    # as a write only when it carries a path key, like any unrecognized tool.
    is_write = name in WRITE_TOOLS or (has_write_word and not _is_namespaced(event))
    is_pathy = is_write or name in READ_TOOLS

    cmd = _command_of(tool_input)
    if is_shell_name and (cmd is None or not cmd.strip()):
        raise _Malformed("the guard could not read the command: the shell call has none, or it is empty")
    if cmd is not None:
        _syntax_check(cmd)
        if _signin_hit(cmd, ctx):
            return False, _signin_reason()
        reason = _analyze_shell(cmd, ctx, _start_state(tool_input, ctx))
        if reason:
            return False, reason

    paths = _tool_paths(name, tool_input, is_write, is_pathy, _title_paths(event),
                        has_cmd=cmd is not None and bool(cmd.strip()))
    is_read = name in READ_TOOLS or bool(set(re.split(r"[^a-z0-9]+", name)) & READ_WORDS)
    # A write word wins over a read word. An unrecognized tool (not shell, write or read) that carries a
    # path is checked as a write.
    check_write = is_write or (bool(paths) and not is_pathy and not is_shell_name
                               and (has_write_word or not is_read))
    for p in paths:
        resolved = _resolve(p, ctx.base, ctx)
        if _signin_hit(p, ctx) or _signin_hit(resolved, ctx) or _signin_token(p, _State(ctx.base), ctx):
            return False, _signin_reason()
        if check_write and not _inside_root(resolved, ctx):
            return False, _outside_reason(p)
    return True, ""


def decide(event, root, home, current_branch, extra_roots=()):
    """Return (allow, reason). extra_roots are more repo roots where writes are allowed (--also-root)."""
    if not isinstance(event, dict):
        return False, _deny("input", "the hook input is not a JSON object.")
    try:
        return _decide(event, root, home, current_branch, extra_roots)
    except _Malformed as exc:
        return False, _deny("input", "%s." % exc)


# ---------------------------------------------------------------- entry point

def _trace(path, event):
    tool_input = event.get("tool_input")
    keys = sorted(str(k) for k in tool_input.keys()) if isinstance(tool_input, dict) else []
    has_command = isinstance(tool_input, dict) and isinstance(tool_input.get("command"), str) \
        and bool(tool_input["command"].strip())
    line = json.dumps({"tool": event.get("tool_name"), "keys": keys, "has_command": has_command})
    with open(path, "a", encoding="utf-8") as fh:
        fh.write(line + "\n")


def _arg(argv, flag, default):
    if flag in argv:
        i = argv.index(flag)
        if i + 1 < len(argv):
            return argv[i + 1]
        raise ValueError("%s needs a value" % flag)
    return default


def _args_all(argv, flag):
    """Every value of a repeatable flag, in order."""
    out = []
    for i, tok in enumerate(argv):
        if tok == flag:
            if i + 1 >= len(argv):
                raise ValueError("%s needs a value" % flag)
            out.append(argv[i + 1])
    return out


def main(argv=None, stdin=None, stderr=None):
    argv = list(sys.argv[1:] if argv is None else argv)
    stdin = stdin or sys.stdin
    stderr = stderr or sys.stderr
    try:
        root = _arg(argv, "--root", repo.default_root())
        extra = repo.extra_roots(_args_all(argv, "--also-root"))
        home = _arg(argv, "--home", os.path.expanduser("~"))
        trace = _arg(argv, "--trace-keys", None)
        text = stdin.read()
        if not text.strip():
            raise ValueError("empty input")
        event = json.loads(text, parse_constant=_reject_constant)
        if not isinstance(event, dict):
            raise ValueError("input is not a JSON object")
        if trace:
            _trace(trace, event)
        cwd = event.get("cwd")
        found = repo.find_repo(cwd if isinstance(cwd, str) and cwd else root, root)
        allow, reason = decide(event, root, home, repo.read_branch(found), extra)
    except Exception as exc:
        stderr.write("guard error: %s. Denied (fail closed).\n" % str(exc).replace("\n", " "))
        return 2
    if allow:
        return 0
    stderr.write(reason.replace("\n", " ") + "\n")
    return 2


if __name__ == "__main__":
    sys.exit(main())
