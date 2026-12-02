"""Read-only backend for the Crosscheck page.

Routes (GET only): /health (no auth), /api/ledger, /api/ledger/<task>. Every route but /health
checks the gateway's X-KiroCrew-Proxy signature first. The server binds 127.0.0.1 on the PORT the
gateway assigns and never writes. Run as `python3 crosscheck/backend.py`.
"""
import hashlib
import hmac
import http.server
import json
import os
import re
import sys
import time
from urllib.parse import unquote

if __package__ in (None, ""):
    # Started as a script by the gateway: put the app root on the path so `crosscheck` imports.
    sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from crosscheck import ledger  # noqa: E402

DEFAULT_LEDGER = "/work/crosscheck/.crosscheck/ledger.jsonl"
PROXY_HEADER = "X-KiroCrew-Proxy"
MAX_SKEW = 60
_TASK_ID = re.compile(r"^[A-Za-z0-9._-]{1,64}$")


def ledger_path(env=None):
    env = os.environ if env is None else env
    return env.get("CROSSCHECK_LEDGER") or DEFAULT_LEDGER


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


def handle(method, target, headers, body, path, verifier):
    """(status, payload, extra headers) for one request. Never raises for a bad request."""
    if method != "GET":
        return 405, {"error": "method_not_allowed"}, {"Allow": "GET"}
    route = target.split("?", 1)[0]
    if route == "/health":
        return 200, {"ok": True}, {}
    try:
        allowed = bool(verifier(headers, method, target, body))
    except Exception:
        allowed = False
    if not allowed:
        return 401, {"error": "unauthorized"}, {}
    if route == "/api/ledger":
        events, skipped = ledger.read_events(path)
        runs = ledger.fold(events)["runs"]
        return 200, {"runs": list(reversed(runs)), "skipped": skipped}, {}
    if route.startswith("/api/ledger/"):
        task = _task_id(route[len("/api/ledger/"):])
        if task is None:
            return 404, {"error": "not_found"}, {}
        events, skipped = ledger.read_events(path)
        runs = [r for r in ledger.fold(events)["runs"] if r["task_id"] == task]
        if not runs:
            return 404, {"error": "not_found"}, {}
        return 200, {"task_id": task, "runs": list(reversed(runs)), "skipped": skipped}, {}
    return 404, {"error": "not_found"}, {}


def make_server(port, path, verifier):
    class Handler(http.server.BaseHTTPRequestHandler):
        def _serve(self):
            length = self.headers.get("Content-Length", "0")
            body = b""
            if length.isdigit() and 0 < int(length) <= 65536:
                body = self.rfile.read(int(length))
            status, payload, extra = handle(self.command, self.path, self.headers, body, path, verifier)
            data = json.dumps(payload).encode("utf-8")
            self.send_response(status)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(data)))
            for name, value in extra.items():
                self.send_header(name, value)
            self.end_headers()
            if self.command != "HEAD":
                self.wfile.write(data)

        do_GET = do_POST = do_PUT = do_PATCH = do_DELETE = do_HEAD = do_OPTIONS = _serve

        def log_message(self, *args):
            pass

    return http.server.ThreadingHTTPServer(("127.0.0.1", port), Handler)


def main():
    server = make_server(port_from(), ledger_path(), default_verifier())
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        server.server_close()


if __name__ == "__main__":
    main()
