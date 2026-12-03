"""Add the Crosscheck guard to the Crew Hooks page file, idempotently.

Usage: python3 -m crosscheck.install_guard [--hooks-file PATH] [--also-root DIR]... [--only-in-roots]
       [--session-map PATH]
--only-in-roots always adds --session-map (default <home>/.kiro/crew/session_map.json).
"""
import json
import os
import shlex
import sys
import tempfile

NAME = "crosscheck-guard"


def default_session_map():
    return os.path.join(os.path.expanduser("~"), ".kiro", "crew", "session_map.json")


def entry(also_roots=(), only_in_roots=False, session_map=None):
    """The hook entry. The command holds the absolute path of the guard.py this checkout ships with (IAC-720).

    Each also root (an absolute, existing directory) is added as --also-root, so one hook can guard
    sibling repos. only_in_roots adds --only-in-roots, which exempts a session only when the session map
    says its cwd is outside every root. The scope needs the map, so --only-in-roots always comes with
    --session-map: the given absolute path, else <home>/.kiro/crew/session_map.json. A session_map given
    without only_in_roots is added too (it only changes the base for relative paths).
    """
    from crosscheck import repo

    if session_map is not None and not os.path.isabs(session_map):
        raise ValueError("--session-map must be an absolute path, got %r" % session_map)
    guard = os.path.join(os.path.dirname(os.path.realpath(__file__)), "guard.py")
    command = "python3 " + shlex.quote(guard)
    for root in repo.extra_roots(also_roots):
        command += " --also-root " + shlex.quote(root)
    if only_in_roots:
        command += " --only-in-roots"
        session_map = session_map or default_session_map()
    if session_map is not None:
        command += " --session-map " + shlex.quote(session_map)
    return {
        "name": NAME,
        "event": "PreToolUse",
        "matcher": "*",
        "timeout": 10,
        "command": command,
    }


class _BadConstant(ValueError):
    pass


def _reject_constant(name):
    raise _BadConstant("%s is not valid JSON" % name)


def default_path():
    return os.path.join(os.path.expanduser("~"), ".kiro", "crew", "hooks.json")


def install(path, also_roots=(), only_in_roots=False, session_map=None):
    """Write the entry. Raise ValueError if the file exists and is not usable, or an also root is bad."""
    new_entry = entry(also_roots, only_in_roots, session_map)
    data = {"hooks": []}
    if os.path.exists(path):
        with open(path, "r", encoding="utf-8") as fh:
            try:
                data = json.load(fh, parse_constant=_reject_constant)
            except (json.JSONDecodeError, _BadConstant) as exc:
                raise ValueError("%s is not valid JSON (%s)" % (path, exc))
        if not isinstance(data, dict):
            raise ValueError("%s does not hold a JSON object" % path)
        if "hooks" not in data:
            data["hooks"] = []
        if not isinstance(data["hooks"], list):
            raise ValueError("%s: 'hooks' is not a list" % path)
    data["hooks"] = [h for h in data["hooks"] if not (isinstance(h, dict) and h.get("name") == NAME)]
    data["hooks"].append(new_entry)
    folder = os.path.dirname(os.path.abspath(path))
    os.makedirs(folder, exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=folder, prefix=".hooks-", suffix=".tmp")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            json.dump(data, fh, indent=2)
            fh.write("\n")
        os.replace(tmp, path)
    except Exception:
        if os.path.exists(tmp):
            os.remove(tmp)
        raise


def main(argv=None):
    argv = list(sys.argv[1:] if argv is None else argv)
    path = default_path()
    also_roots = []
    only_in_roots = False
    session_map = None
    i = 0
    while i < len(argv):
        if argv[i] == "--only-in-roots":
            only_in_roots = True
            i += 1
        elif argv[i] in ("--hooks-file", "--also-root", "--session-map"):
            if i + 1 >= len(argv):
                sys.stderr.write("%s needs a value\n" % argv[i])
                return 2
            if argv[i] == "--hooks-file":
                path = argv[i + 1]
            elif argv[i] == "--session-map":
                session_map = argv[i + 1]
            else:
                also_roots.append(argv[i + 1])
            i += 2
        else:
            i += 1
    try:
        install(path, also_roots, only_in_roots, session_map)
    except (ValueError, OSError) as exc:
        sys.stderr.write("install_guard: %s. Nothing changed.\n" % exc)
        return 1
    sys.stdout.write("crosscheck-guard installed in %s\n" % path)
    return 0


if __name__ == "__main__":
    sys.exit(main())
