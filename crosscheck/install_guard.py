"""Add the Crosscheck guard to the Crew Hooks page file, idempotently.

Usage: python3 -m crosscheck.install_guard [--hooks-file PATH]
"""
import json
import os
import sys
import tempfile

NAME = "crosscheck-guard"
ENTRY = {
    "name": NAME,
    "event": "PreToolUse",
    "matcher": "*",
    "timeout": 10,
    "command": "python3 /work/crosscheck/crosscheck/guard.py",
}


class _BadConstant(ValueError):
    pass


def _reject_constant(name):
    raise _BadConstant("%s is not valid JSON" % name)


def default_path():
    return os.path.join(os.path.expanduser("~"), ".kiro", "crew", "hooks.json")


def install(path):
    """Write the entry. Raise ValueError if the file exists and is not usable."""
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
    data["hooks"].append(dict(ENTRY))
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
    if "--hooks-file" in argv:
        i = argv.index("--hooks-file")
        if i + 1 >= len(argv):
            sys.stderr.write("--hooks-file needs a path\n")
            return 2
        path = argv[i + 1]
    try:
        install(path)
    except (ValueError, OSError) as exc:
        sys.stderr.write("install_guard: %s. Nothing changed.\n" % exc)
        return 1
    sys.stdout.write("crosscheck-guard installed in %s\n" % path)
    return 0


if __name__ == "__main__":
    sys.exit(main())
