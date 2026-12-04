"""Backend for the Crosscheck page.

GET routes: /health (no auth), /api/ledger, /api/ledger/<task>. One POST route: /api/decision, which
appends one decision event to the ledger and nothing else (IAC-736). Every route but /health checks
the gateway's X-KiroCrew-Proxy signature first. The server binds 127.0.0.1 on the PORT the gateway
assigns. Run as `python3 crosscheck/backend.py`.
"""
import hashlib
import hmac
import http.server
import json
import os
import re
import sys
import threading
import time
from urllib.parse import unquote

if __package__ in (None, ""):
    # Started as a script by the gateway: put the app root on the path so `crosscheck` imports.
    sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from crosscheck import ledger, repo  # noqa: E402

DEFAULT_LEDGER = os.path.join(repo.default_root(), ".crosscheck", "ledger.jsonl")
PROXY_HEADER = "X-KiroCrew-Proxy"
MAX_SKEW = 60
MAX_BODY = 65536
MAX_DECISION_BODY = 4096
_TASK_ID = re.compile(r"^[A-Za-z0-9._-]{1,64}$")


def ledger_path(env=None):
    env = os.environ if env is None else env
    return env.get("CROSSCHECK_LEDGER") or DEFAULT_LEDGER


LEDGERS_FILE_MAX_BYTES = 64 * 1024
LEDGERS_MAX_PATHS = 50
_APP_NAME = re.compile(r"^[A-Za-z0-9._-]{1,64}$")


def _listed_paths(env):
    """Absolute paths from <KIROCREW_HOME>/apps/<KIROCREW_APP_NAME>/data/ledgers.txt, or []."""
    home = env.get("KIROCREW_HOME")
    name = env.get("KIROCREW_APP_NAME")
    if not home or not name or name in (".", "..") or not _APP_NAME.match(name):
        return []
    listing = os.path.join(home, "apps", name, "data", "ledgers.txt")
    try:
        with open(listing, "rb") as fh:
            data = fh.read(LEDGERS_FILE_MAX_BYTES)
    except OSError:
        return []
    paths = []
    for line in data.decode("utf-8", "replace").splitlines():
        line = line.strip()
        if not line or line.startswith("#") or not os.path.isabs(line):
            continue
        paths.append(line)
        if len(paths) >= LEDGERS_MAX_PATHS:
            break
    return paths


def ledger_paths(env=None):
    """The ledger files to read: CROSSCHECK_LEDGER, else the paths listed in the app data folder's
    ledgers.txt, else the default. Read on every call, so a new line needs no restart."""
    env = os.environ if env is None else env
    explicit = env.get("CROSSCHECK_LEDGER")
    if explicit:
        return [explicit]
    return _listed_paths(env) or [DEFAULT_LEDGER]


def _read_all(path):
    paths = [path] if isinstance(path, str) else list(path)
    events, skipped = [], 0
    for one in paths:
        got, bad = ledger.read_events(one)
        events.extend(got)
        skipped += bad
    return events, skipped


def port_from(env=None):
    env = os.environ if env is None else env
    port = int(env.get("PORT", ""))
    if not 1 <= port <= 65535:
        raise ValueError("PORT out of range")
    return port


def verify_hmac(header, *, method, target, body, secret, now=None):
    """The documented X-KiroCrew-Proxy check: HMAC-SHA256 over ts:method:target:sha256(body), in a
    60 second window, compared in constant time. Fails closed on anything malformed."""
    if not secret or not isinstance(header, str) or header.count(":") != 1:
        return False
    stamp, given = header.split(":")
    if not stamp.isascii() or not stamp.isdigit() or len(stamp) > 12 or not given:
        return False
    now = time.time() if now is None else now
    if abs(now - int(stamp)) > MAX_SKEW:
        return False
    digest = hashlib.sha256(body or b"").hexdigest()
    message = "%s:%s:%s:%s" % (stamp, method, target, digest)
    expected = hmac.new(secret.encode("utf-8"), message.encode("utf-8"), hashlib.sha256).hexdigest()
    return hmac.compare_digest(expected.encode("ascii"), given.encode("utf-8", "replace"))


def _header(headers, name):
    """Case-insensitive header lookup for a dict or an http.client message."""
    try:
        value = headers.get(name)
        if value is not None:
            return value
        for key in headers.keys():
            if key.lower() == name.lower():
                return headers[key]
    except (AttributeError, TypeError):
        pass
    return ""


def default_verifier(secret=None):
    """verify(headers, method, target, body) -> bool. Uses Crew's verify_proxy_request when the
    kiro_crew package can be imported, else the same check in verify_hmac keyed by
    KIROCREW_PROXY_SECRET. No secret means every request is refused."""
    try:
        from kiro_crew.apps.proxy_auth import verify_proxy_request
    except ImportError:
        verify_proxy_request = None

    def verify(headers, method, target, body):
        header = _header(headers, PROXY_HEADER)
        if verify_proxy_request is not None:
            return bool(verify_proxy_request(header, method=method, target=target, body=body))
        key = secret if secret is not None else os.environ.get("KIROCREW_PROXY_SECRET", "")
        return verify_hmac(header, method=method, target=target, body=body, secret=key)

    return verify


def _task_id(raw):
    task = unquote(raw)
    return task if _TASK_ID.match(task) else None


_FINDING_ID = re.compile(r"^\d{1,4}\.\d{1,4}$")
_DECISION_FIELDS = ("run_id", "action", "finding_id")
_WRITE_LOCK = threading.Lock()


def _now_iso():
    return time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())


def _find_run(paths, run_id):
    """(ledger path, folded run) for the first ledger file that holds run_id, else (None, None)."""
    for one in ([paths] if isinstance(paths, str) else list(paths)):
        events, _ = ledger.read_events(one)
        for run in ledger.fold(events)["runs"]:
            if run["run_id"] == run_id:
                return one, run
    return None, None


def decide(body, path):
    """Validate and record one decision. (status, payload)."""
    if len(body) > MAX_DECISION_BODY:
        return 413, {"error": "body_too_large"}
    try:
        data = json.loads(body.decode("utf-8"))
    except (ValueError, RecursionError):
        return 400, {"error": "bad_json"}
    if not isinstance(data, dict) or any(k not in _DECISION_FIELDS for k in data):
        return 400, {"error": "bad_body"}
    run_id, action, finding = data.get("run_id"), data.get("action"), data.get("finding_id")
    if not isinstance(run_id, str) or not run_id or len(run_id) > ledger.SHORT_LIMIT:
        return 400, {"error": "bad_run_id"}
    if action not in ledger.DECISION_ACTIONS:
        return 400, {"error": "bad_action"}
    if action == "give_to_kiro":
        if not isinstance(finding, str) or not _FINDING_ID.match(finding):
            return 400, {"error": "bad_finding_id"}
    elif "finding_id" in data:
        return 400, {"error": "bad_finding_id"}
    with _WRITE_LOCK:
        where, run = _find_run(path, run_id)
        if run is None:
            return 404, {"error": "unknown_run"}
        if action == "give_to_kiro":
            ok = run["outcome"] == "needs_human" and any(
                f["id"] == finding and f["open"] for f in run["findings"])
        else:
            ok = run["state"] == "awaiting approval" and run["decision"] is None
        if not ok:
            return 409, {"error": "state_does_not_allow_it"}
        event = {"schema": ledger.SCHEMA, "kind": "decision", "run_id": run["run_id"],
                 "task_id": run["task_id"], "action": action, "at": _now_iso()}
        if action == "give_to_kiro":
            event["finding_id"] = finding
        try:
            ledger.append(where, event)
        except (OSError, ValueError):
            return 500, {"error": "write_failed"}
    return 200, {"ok": True, "run_id": run_id, "action": action}


def _root_of(one):
    """The repo a ledger file belongs to: the folder that holds its .crosscheck folder, else None."""
    folder = os.path.dirname(os.path.abspath(one))
    if os.path.basename(folder) == ".crosscheck":
        return os.path.dirname(folder)
    return None


_ABS_PATH = re.compile(r"(?<![A-Za-z0-9_.~/-])(/[A-Za-z0-9_.@+-]+(?:/[A-Za-z0-9_.@+-]+)*)")


def _git_root_above(path):
    """The nearest folder at or above path that holds a .git entry (exists check only), else None."""
    folder = os.path.dirname(path)
    while True:
        if os.path.exists(os.path.join(folder, ".git")):
            return folder
        parent = os.path.dirname(folder)
        if parent == folder:
            return None
        folder = parent


def _root_from_findings(run):
    """Fallback repo root: walk up from each absolute path in the run's findings to a .git folder."""
    texts = [st.get("findings") for st in run["steps"]]
    for item in run["findings"]:
        texts.extend((item.get("file_line"), item.get("text")))
    for text in texts:
        if not isinstance(text, str):
            continue
        for found in _ABS_PATH.findall(text):
            root = _git_root_above(found)
            if root:
                return root
    return None


def _fold_all(path):
    """(runs, skipped). Each run also carries repo_root and home (display only, never written to a
    ledger). repo_root comes from the ledger's .crosscheck folder, else from a .git folder above an
    absolute path in the run's findings."""
    paths = [path] if isinstance(path, str) else list(path)
    events, skipped, roots = [], 0, {}
    for one in paths:
        got, bad = ledger.read_events(one)
        events.extend(got)
        skipped += bad
        root = _root_of(one)
        for ev in got:
            roots.setdefault(ev["run_id"], root)
    runs = ledger.fold(events)["runs"]
    for run in runs:
        run["repo_root"] = roots.get(run["run_id"]) or _root_from_findings(run)
        run["home"] = os.path.expanduser("~")
    return runs, skipped


def handle(method, target, headers, body, path, verifier):
    """(status, payload, extra headers) for one request. Never raises for a bad request."""
    route = target.split("?", 1)[0]
    if route == "/api/decision":
        if method != "POST":
            return 405, {"error": "method_not_allowed"}, {"Allow": "POST"}
        try:
            allowed = bool(verifier(headers, method, target, body))
        except Exception:
            allowed = False
        if not allowed:
            return 401, {"error": "unauthorized"}, {}
        status, payload = decide(body, path)
        return status, payload, {}
    if method != "GET":
        return 405, {"error": "method_not_allowed"}, {"Allow": "GET"}
    if route == "/health":
        return 200, {"ok": True}, {}
    try:
        allowed = bool(verifier(headers, method, target, body))
    except Exception:
        allowed = False
    if not allowed:
        return 401, {"error": "unauthorized"}, {}
    if route == "/api/ledger":
        runs, skipped = _fold_all(path)
        return 200, {"runs": list(reversed(runs)), "skipped": skipped}, {}
    if route.startswith("/api/ledger/"):
        task = _task_id(route[len("/api/ledger/"):])
        if task is None:
            return 404, {"error": "not_found"}, {}
        runs, skipped = _fold_all(path)
        runs = [r for r in runs if r["task_id"] == task]
        if not runs:
            return 404, {"error": "not_found"}, {}
        return 200, {"task_id": task, "runs": list(reversed(runs)), "skipped": skipped}, {}
    return 404, {"error": "not_found"}, {}


def make_server(port, path, verifier):
    # path: a str, a list of paths, or a callable returning either (called on every request).
    class Handler(http.server.BaseHTTPRequestHandler):
        def _refuse(self, status, error):
            data = json.dumps({"error": error}).encode("utf-8")
            self.close_connection = True
            self.send_response(status)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(data)))
            self.send_header("Connection", "close")
            self.end_headers()
            if self.command != "HEAD":
                self.wfile.write(data)

        def _serve(self):
            # The body is bound into the signature, so refuse anything we cannot read exactly.
            if self.headers.get("Transfer-Encoding") is not None:
                return self._refuse(400, "unsupported_transfer_encoding")
            lengths = self.headers.get_all("Content-Length") or []
            body = b""
            if lengths:
                length = lengths[0]
                if len(lengths) > 1 or not (length.isascii() and length.isdigit()):
                    return self._refuse(400, "bad_content_length")
                if int(length) > MAX_BODY:
                    return self._refuse(413, "body_too_large")
                body = self.rfile.read(int(length))
            where = path() if callable(path) else path
            status, payload, extra = handle(self.command, self.path, self.headers, body, where, verifier)
            data = json.dumps(payload).encode("utf-8")
            self.send_response(status)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(data)))
            for name, value in extra.items():
                self.send_header(name, value)
            self.end_headers()
            if self.command != "HEAD":
                self.wfile.write(data)

        def __getattr__(self, name):
            # Any other method (TRACE, CONNECT, WebDAV verbs) gets the same 405 as POST.
            if name.startswith("do_"):
                return self._serve
            raise AttributeError(name)

        do_GET = do_POST = do_PUT = do_PATCH = do_DELETE = do_HEAD = do_OPTIONS = _serve

        def log_message(self, *args):
            pass

    return http.server.ThreadingHTTPServer(("127.0.0.1", port), Handler)


def main():
    server = make_server(port_from(), ledger_paths, default_verifier())
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        server.server_close()


if __name__ == "__main__":
    main()
