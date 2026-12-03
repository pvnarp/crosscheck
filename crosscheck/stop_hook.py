"""Stop hook for the reviewer agent.

Reads one Stop event as JSON on stdin. If the last non-empty line of the reviewer's text is not a
verdict line, prints a block decision asking for it, at most twice per session_key. Every other
case exits 0 with no output. The hook fails open: input it cannot use, or any error reading or
writing the count file, never blocks a stop.

Usage: python3 stop_hook.py [--root DIR]   (DIR defaults to the repo this script lives in)
"""
import hashlib
import json
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

MAX_BLOCKS = 2
REASON = "End your review with the line VERDICT: PASS or VERDICT: NEEDS_CHANGES."


def _root(argv):
    from crosscheck import repo

    for i, arg in enumerate(argv):
        if arg == "--root" and i + 1 < len(argv):
            return argv[i + 1]
        if arg.startswith("--root="):
            return arg[len("--root="):]
    return repo.default_root()


def _event_text(event):
    key = event.get("session_key")
    if not isinstance(key, str) or key == "":
        return None, None
    name = "assistant_text" if "assistant_text" in event else "assistant_response"
    text = event.get(name)
    if not isinstance(text, str):
        return None, None
    return key, text


def _take_block(root, key):
    """Count one block for key. True if it is allowed (fewer than MAX_BLOCKS so far)."""
    folder = os.path.join(root, ".crosscheck", "stop-count")
    os.makedirs(folder, exist_ok=True)
    # A linked .crosscheck or stop-count folder would put the count outside
    # <root>/.crosscheck/stop-count/, so it counts as unusable state.
    if os.path.realpath(folder) != os.path.join(os.path.realpath(root), ".crosscheck",
                                                "stop-count"):
        return False
    path = os.path.join(folder, hashlib.sha256(key.encode("utf-8")).hexdigest())
    # O_NOFOLLOW: a link at the count path is refused, never read or written through.
    fd = os.open(path, os.O_RDWR | os.O_CREAT | os.O_NOFOLLOW, 0o644)
    with os.fdopen(fd, "r+", encoding="ascii") as fh:
        data = fh.read().strip()
        count = int(data) if data else 0
        if not 0 <= count < MAX_BLOCKS:
            return False
        fh.seek(0)
        fh.truncate()
        fh.write(str(count + 1))
    return True


def run(argv, raw):
    """Return the text to print, or None for no output. Never raises."""
    try:
        from crosscheck import review

        event = json.loads(raw.decode("utf-8"))
        if not isinstance(event, dict):
            return None
        key, text = _event_text(event)
        if key is None:
            return None
        if review.parse_verdict(text)[0] != "none":
            return None
        if not _take_block(_root(argv), key):
            return None
        return json.dumps({"decision": "block", "reason": REASON}) + "\n"
    except Exception:
        return None


def main():
    try:
        raw = sys.stdin.buffer.read()
    except Exception:
        return 0
    out = run(sys.argv[1:], raw)
    if out is not None:
        try:
            sys.stdout.write(out)
            sys.stdout.flush()
        except Exception:
            pass
    return 0


if __name__ == "__main__":
    sys.exit(main())
