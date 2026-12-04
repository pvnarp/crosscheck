import hashlib
import hmac
import json
import os
import shutil
import tempfile
import threading
import unittest
import urllib.error
import urllib.request
from unittest import mock

from crosscheck import backend, ledger


def accept(headers, method, target, body):
    return True


def reject(headers, method, target, body):
    return False


def ev(kind, run_id="r1", task_id="1.1", **extra):
    row = {"schema": 1, "kind": kind, "run_id": run_id, "task_id": task_id}
    row.update(extra)
    return row


class BackendCase(unittest.TestCase):
    def setUp(self):
        self.tmp = os.path.realpath(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.tmp, True)
        self.path = os.path.join(self.tmp, ".crosscheck", "ledger.jsonl")

    def add(self, *events):
        for event in events:
            ledger.append(self.path, event)

    def get(self, target, verifier=accept, method="GET", headers=None, body=b""):
        status, payload, extra = backend.handle(
            method, target, headers or {}, body, self.path, verifier)
        return status, payload, extra


class HealthTest(BackendCase):
    def test_health_is_200_with_no_auth(self):
        status, payload, _ = self.get("/health", verifier=reject)
        self.assertEqual(status, 200)
        self.assertEqual(payload, {"ok": True})

    def test_health_does_not_call_the_verifier(self):
        calls = []

        def spy(*args):
            calls.append(args)
            return False

        status, _, _ = self.get("/health", verifier=spy)
        self.assertEqual(status, 200)
        self.assertEqual(calls, [])

    def test_health_ignores_a_query_string(self):
        self.assertEqual(self.get("/health?x=1", verifier=reject)[0], 200)


class LedgerListTest(BackendCase):
    def test_returns_the_folded_view_newest_first(self):
        self.add(ev("run_started", "r1", "1.1", task_title="first"),
                 ev("run_finished", "r1", "1.1", outcome="approved"),
                 ev("run_started", "r2", "1.2", task_title="second"),
                 ev("step", "r2", "1.2", step="build", round=1, harness="kiro", credits=1.5),
                 ev("step", "r2", "1.2", step="build", round=2, harness="kiro", credits=0.5))
        status, payload, _ = self.get("/api/ledger")
        self.assertEqual(status, 200)
        self.assertEqual([r["run_id"] for r in payload["runs"]], ["r2", "r1"])
        self.assertEqual(payload["runs"][0]["credits"], 2.0)
        self.assertEqual(payload["runs"][1]["outcome"], "approved")
        self.assertEqual(payload["skipped"], 0)

    def test_missing_ledger_gives_an_empty_list(self):
        status, payload, _ = self.get("/api/ledger")
        self.assertEqual(status, 200)
        self.assertEqual(payload, {"runs": [], "skipped": 0})

    def test_empty_ledger_gives_an_empty_list(self):
        os.makedirs(os.path.dirname(self.path))
        open(self.path, "wb").close()
        status, payload, _ = self.get("/api/ledger")
        self.assertEqual((status, payload["runs"]), (200, []))

    def test_rejecting_verifier_gives_401(self):
        self.add(ev("run_started"))
        status, payload, _ = self.get("/api/ledger", verifier=reject)
        self.assertEqual(status, 401)
        self.assertNotIn("runs", payload)

    def test_verifier_that_raises_gives_401(self):
        def boom(*args):
            raise RuntimeError("bad")

        self.assertEqual(self.get("/api/ledger", verifier=boom)[0], 401)

    def test_verifier_gets_headers_method_raw_target_and_body(self):
        seen = []

        def spy(headers, method, target, body):
            seen.append((headers, method, target, body))
            return True

        self.get("/api/ledger?a=b%20c", verifier=spy, headers={"X-KiroCrew-Proxy": "1:ab"})
        self.assertEqual(seen, [({"X-KiroCrew-Proxy": "1:ab"}, "GET", "/api/ledger?a=b%20c", b"")])

    def test_skipped_line_is_counted_and_never_echoed(self):
        self.add(ev("run_started", "r1", "1.1"))
        with open(self.path, "ab") as fh:
            fh.write(b'SECRET-MARKER not json\n{"schema": 9, "marker": "RAW-MARKER"}\n')
        status, payload, _ = self.get("/api/ledger")
        self.assertEqual((status, payload["skipped"]), (200, 2))
        text = json.dumps(payload)
        self.assertNotIn("SECRET-MARKER", text)
        self.assertNotIn("RAW-MARKER", text)


class LedgerTaskTest(BackendCase):
    def test_returns_only_that_tasks_runs(self):
        self.add(ev("run_started", "r1", "1.1"), ev("run_started", "r2", "1.2"),
                 ev("step", "r2", "1.2", step="gate", round=1, status="ok", exit_code=0))
        status, payload, _ = self.get("/api/ledger/1.2")
        self.assertEqual(status, 200)
        self.assertEqual(payload["task_id"], "1.2")
        self.assertEqual([r["run_id"] for r in payload["runs"]], ["r2"])
        self.assertEqual(payload["runs"][0]["gate"]["exit_code"], 0)

    def test_unknown_task_gives_404(self):
        self.add(ev("run_started", "r1", "1.1"))
        self.assertEqual(self.get("/api/ledger/9.9")[0], 404)

    def test_task_with_no_ledger_gives_404(self):
        self.assertEqual(self.get("/api/ledger/1.1")[0], 404)

    def test_bad_task_ids_give_404(self):
        self.add(ev("run_started", "r1", "1.1"))
        for bad in ("..", "a/b", "%2e%2e", "1.1%00", "x" * 200, "a b", "1.1/", "%2F"):
            with self.subTest(bad=bad):
                self.assertEqual(self.get("/api/ledger/" + bad)[0], 404)

    def test_rejecting_verifier_gives_401_before_lookup(self):
        self.add(ev("run_started", "r1", "1.1"))
        self.assertEqual(self.get("/api/ledger/1.1", verifier=reject)[0], 401)
        self.assertEqual(self.get("/api/ledger/9.9", verifier=reject)[0], 401)

    def test_skipped_line_is_not_echoed(self):
        self.add(ev("run_started", "r1", "1.1"))
        with open(self.path, "ab") as fh:
            fh.write(b"RAW-MARKER garbage\n")
        status, payload, _ = self.get("/api/ledger/1.1")
        self.assertEqual((status, payload["skipped"]), (200, 1))
        self.assertNotIn("RAW-MARKER", json.dumps(payload))


class MethodAndPathTest(BackendCase):
    def test_non_get_methods_give_405_with_allow(self):
        for method in ("POST", "PUT", "PATCH", "DELETE", "HEAD", "OPTIONS"):
            for target in ("/health", "/api/ledger", "/api/ledger/1.1"):
                with self.subTest(method=method, target=target):
                    status, _, extra = self.get(target, method=method)
                    self.assertEqual(status, 405)
                    self.assertEqual(extra.get("Allow"), "GET")

    def test_post_does_not_change_the_ledger(self):
        self.add(ev("run_started"))
        def read():
            with open(self.path, "rb") as fh:
                return fh.read()

        before = read()
        self.get("/api/ledger", method="POST", body=b'{"x": 1}')
        self.assertEqual(read(), before)

    def test_unknown_path_gives_404_when_signed_and_401_when_not(self):
        self.assertEqual(self.get("/nope")[0], 404)
        self.assertEqual(self.get("/nope", verifier=reject)[0], 401)


class ProxySignatureTest(unittest.TestCase):
    SECRET = "s3cret"

    def sign(self, ts, method="GET", target="/api/ledger", body=b"", secret=None):
        msg = "%s:%s:%s:%s" % (ts, method, target, hashlib.sha256(body).hexdigest())
        mac = hmac.new((secret or self.SECRET).encode(), msg.encode(), hashlib.sha256).hexdigest()
        return "%s:%s" % (ts, mac)

    def check(self, header, now=1000, **kw):
        args = dict(method="GET", target="/api/ledger", body=b"")
        args.update(kw)
        return backend.verify_hmac(header, secret=self.SECRET, now=now, **args)

    def test_valid_signature_passes(self):
        self.assertTrue(self.check(self.sign(1000)))

    def test_inside_the_window_passes_and_outside_fails(self):
        self.assertTrue(self.check(self.sign(940)))
        self.assertTrue(self.check(self.sign(1060)))
        self.assertFalse(self.check(self.sign(939)))
        self.assertFalse(self.check(self.sign(1061)))

    def test_wrong_secret_method_target_or_body_fail(self):
        self.assertFalse(self.check(self.sign(1000, secret="other")))
        self.assertFalse(self.check(self.sign(1000, method="POST")))
        self.assertFalse(self.check(self.sign(1000, target="/api/other")))
        self.assertFalse(self.check(self.sign(1000, body=b"x")))

    def test_malformed_headers_fail_closed(self):
        for header in ("", None, "nocolon", "abc:def", ":", "1000:", "1000:zz", "1000:" + "0" * 64):
            with self.subTest(header=header):
                self.assertFalse(self.check(header))

    def test_empty_secret_fails_closed(self):
        header = self.sign(1000, secret="")
        self.assertFalse(backend.verify_hmac(header, secret="", now=1000, method="GET",
                                             target="/api/ledger", body=b""))

    def test_default_verifier_uses_crews_helper_when_importable(self):
        calls = []

        def fake(header, *, method, target, body, secret=None, now=None):
            calls.append((header, method, target, body))
            return True

        mod = mock.Mock(verify_proxy_request=fake)
        with mock.patch.dict("sys.modules", {"kiro_crew": mock.Mock(), "kiro_crew.apps": mock.Mock(),
                                             "kiro_crew.apps.proxy_auth": mod}):
            verify = backend.default_verifier()
            ok = verify({"x-kirocrew-proxy": "1:ab"}, "GET", "/api/ledger", b"")
        self.assertTrue(ok)
        self.assertEqual(calls, [("1:ab", "GET", "/api/ledger", b"")])

    def test_default_verifier_falls_back_to_hmac_when_crew_is_absent(self):
        with mock.patch.dict("sys.modules", {"kiro_crew": None, "kiro_crew.apps": None,
                                             "kiro_crew.apps.proxy_auth": None}):
            verify = backend.default_verifier(secret=self.SECRET)
            header = self.sign(int(backend.time.time()))
            self.assertTrue(verify({"X-KiroCrew-Proxy": header}, "GET", "/api/ledger", b""))
            self.assertFalse(verify({}, "GET", "/api/ledger", b""))

    def test_default_verifier_without_any_secret_rejects(self):
        with mock.patch.dict("sys.modules", {"kiro_crew": None, "kiro_crew.apps": None,
                                             "kiro_crew.apps.proxy_auth": None}), \
                mock.patch.dict(os.environ, {}, clear=True):
            verify = backend.default_verifier()
            self.assertFalse(verify({"X-KiroCrew-Proxy": self.sign(1, secret="")},
                                    "GET", "/api/ledger", b""))


class ConfigTest(unittest.TestCase):
    def test_ledger_path_comes_from_the_environment(self):
        self.assertEqual(backend.ledger_path({"CROSSCHECK_LEDGER": "/tmp/x.jsonl"}), "/tmp/x.jsonl")

    def test_ledger_path_default(self):
        # IAC-720: the default follows the repo the module lives in, not the fixed /work/crosscheck path.
        # Only the expected value changed.
        repo_root = os.path.dirname(os.path.dirname(os.path.realpath(__file__)))
        self.assertEqual(backend.ledger_path({}), os.path.join(repo_root, ".crosscheck", "ledger.jsonl"))

    def test_port_comes_from_port_env_and_bad_values_raise(self):
        self.assertEqual(backend.port_from({"PORT": "5123"}), 5123)
        for bad in ({}, {"PORT": ""}, {"PORT": "x"}, {"PORT": "0"}, {"PORT": "70000"}):
            with self.subTest(env=bad):
                with self.assertRaises(ValueError):
                    backend.port_from(bad)


class ServerTest(BackendCase):
    def start(self, verifier):
        server = backend.make_server(0, self.path, verifier)
        self.addCleanup(server.server_close)
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        self.addCleanup(thread.join, 5)
        self.addCleanup(server.shutdown)
        self.assertEqual(server.server_address[0], "127.0.0.1")
        return "http://127.0.0.1:%d" % server.server_address[1]

    def request(self, url, method="GET", data=None):
        req = urllib.request.Request(url, method=method, data=data)
        try:
            with urllib.request.urlopen(req, timeout=5) as resp:
                return resp.status, resp.read(), resp.headers
        except urllib.error.HTTPError as err:
            return err.code, err.read(), err.headers

    def test_serves_json_over_http(self):
        self.add(ev("run_started", "r1", "1.1", task_title="t"))
        base = self.start(accept)
        status, body, headers = self.request(base + "/api/ledger")
        self.assertEqual(status, 200)
        self.assertEqual(headers["Content-Type"], "application/json")
        self.assertEqual(json.loads(body)["runs"][0]["run_id"], "r1")

    def test_health_401_and_405_over_http(self):
        base = self.start(reject)
        self.assertEqual(self.request(base + "/health")[0], 200)
        self.assertEqual(self.request(base + "/api/ledger")[0], 401)
        status, _, headers = self.request(base + "/api/ledger", method="POST", data=b"{}")
        self.assertEqual((status, headers["Allow"]), (405, "GET"))

    def test_http_verifier_sees_the_raw_target(self):
        seen = []

        def spy(headers, method, target, body):
            seen.append((headers.get("X-KiroCrew-Proxy"), method, target))
            return True

        base = self.start(spy)
        req = urllib.request.Request(base + "/api/ledger?q=a%20b", headers={"X-KiroCrew-Proxy": "1:ab"})
        urllib.request.urlopen(req, timeout=5).read()
        self.assertEqual(seen, [("1:ab", "GET", "/api/ledger?q=a%20b")])


class FramingTest(BackendCase):
    start = ServerTest.start

    def raw(self, base, head, body=b""):
        import socket
        host, port = base[len("http://"):].split(":")
        with socket.create_connection((host, int(port)), timeout=5) as sock:
            sock.sendall(head.encode("ascii") + body)
            chunks = []
            while True:
                try:
                    data = sock.recv(65536)
                except (ConnectionResetError, socket.timeout):
                    break
                if not data:
                    break
                chunks.append(data)
        text = b"".join(chunks).decode("latin-1")
        line = text.split("\r\n", 1)[0]
        return int(line.split()[1]), text

    def test_oversized_body_is_413_and_never_verified_as_empty(self):
        calls = []

        def spy(headers, method, target, body):
            calls.append(body)
            return True

        base = self.start(spy)
        size = 65537
        head = "GET /api/ledger HTTP/1.1\r\nHost: x\r\nContent-Length: %d\r\n\r\n" % size
        status, _ = self.raw(base, head, b"a" * size)
        self.assertEqual(status, 413)
        self.assertEqual(calls, [])

    def test_body_at_the_limit_reaches_the_verifier_intact(self):
        calls = []

        def spy(headers, method, target, body):
            calls.append(len(body))
            return True

        base = self.start(spy)
        head = "GET /api/ledger HTTP/1.1\r\nHost: x\r\nContent-Length: 65536\r\n\r\n"
        status, _ = self.raw(base, head, b"a" * 65536)
        self.assertEqual((status, calls), (200, [65536]))

    def test_chunked_transfer_encoding_is_rejected_before_verification(self):
        calls = []

        def spy(headers, method, target, body):
            calls.append(body)
            return True

        base = self.start(spy)
        head = ("GET /api/ledger HTTP/1.1\r\nHost: x\r\nTransfer-Encoding: chunked\r\n\r\n"
                "3\r\nabc\r\n0\r\n\r\n")
        status, _ = self.raw(base, head)
        self.assertEqual(status, 400)
        self.assertEqual(calls, [])

    def test_bad_content_length_is_rejected_before_verification(self):
        calls = []

        def spy(headers, method, target, body):
            calls.append(body)
            return True

        base = self.start(spy)
        for value in ("-1", "abc", "1.5", "", "+5", "5, 5"):
            with self.subTest(value=value):
                head = "GET /api/ledger HTTP/1.1\r\nHost: x\r\nContent-Length: %s\r\n\r\n" % value
                self.assertEqual(self.raw(base, head)[0], 400)
        self.assertEqual(calls, [])

    def test_duplicate_content_length_is_rejected(self):
        base = self.start(accept)
        head = ("GET /api/ledger HTTP/1.1\r\nHost: x\r\nContent-Length: 1\r\n"
                "Content-Length: 2\r\n\r\nab")
        self.assertEqual(self.raw(base, head, b"")[0], 400)

    def test_plain_get_without_content_length_still_works(self):
        base = self.start(accept)
        self.assertEqual(self.raw(base, "GET /api/ledger HTTP/1.1\r\nHost: x\r\n\r\n")[0], 200)

    def test_every_non_get_method_gives_405_with_allow_over_http(self):
        base = self.start(accept)
        for method in ("POST", "PUT", "PATCH", "DELETE", "OPTIONS", "TRACE", "CONNECT", "PROPFIND"):
            with self.subTest(method=method):
                target = "example.com:80" if method == "CONNECT" else "/api/ledger"
                status, text = self.raw(
                    base, "%s %s HTTP/1.1\r\nHost: x\r\n\r\n" % (method, target))
                self.assertEqual(status, 405)
                self.assertIn("Allow: GET", text)

    def test_head_gives_405_with_allow_and_no_body(self):
        base = self.start(accept)
        status, text = self.raw(base, "HEAD /api/ledger HTTP/1.1\r\nHost: x\r\n\r\n")
        self.assertEqual(status, 405)
        self.assertIn("Allow: GET", text)
        self.assertTrue(text.endswith("\r\n\r\n"))


class ScriptTest(unittest.TestCase):
    def test_runs_as_a_script_and_answers_health(self):
        import socket
        import subprocess
        import sys
        import time
        sock = socket.socket()
        sock.bind(("127.0.0.1", 0))
        port = sock.getsockname()[1]
        sock.close()
        script = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
                              "crosscheck", "backend.py")
        env = {"PATH": os.environ.get("PATH", ""), "PORT": str(port), "PYTHONDONTWRITEBYTECODE": "1"}
        proc = subprocess.Popen([sys.executable, script], env=env, cwd=tempfile.gettempdir(),
                                stdout=subprocess.DEVNULL, stderr=subprocess.PIPE)
        self.addCleanup(proc.stderr.close)
        self.addCleanup(proc.wait, 5)
        self.addCleanup(proc.terminate)
        status = None
        for _ in range(50):
            if proc.poll() is not None:
                self.fail("exited early: %s" % proc.stderr.read().decode())
            try:
                with urllib.request.urlopen("http://127.0.0.1:%d/health" % port, timeout=1) as resp:
                    status = resp.status
                break
            except OSError:
                time.sleep(0.1)
        self.assertEqual(status, 200)
        with self.assertRaises(urllib.error.HTTPError) as ctx:
            urllib.request.urlopen("http://127.0.0.1:%d/api/ledger" % port, timeout=2)
        self.assertEqual(ctx.exception.code, 401)


class LedgerPathsTest(unittest.TestCase):
    def setUp(self):
        self.tmp = os.path.realpath(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.tmp, True)
        self.home = os.path.join(self.tmp, "crew")
        self.data = os.path.join(self.home, "apps", "crosscheck", "data")
        os.makedirs(self.data)
        self.env = {"KIROCREW_HOME": self.home, "KIROCREW_APP_NAME": "crosscheck"}

    def listing(self, text):
        with open(os.path.join(self.data, "ledgers.txt"), "w") as fh:
            fh.write(text)

    def test_explicit_env_wins_over_the_listing(self):
        self.listing("/a/ledger.jsonl\n")
        self.env["CROSSCHECK_LEDGER"] = "/x/l.jsonl"
        self.assertEqual(backend.ledger_paths(self.env), ["/x/l.jsonl"])

    def test_empty_explicit_env_is_ignored(self):
        self.listing("/a/ledger.jsonl\n")
        self.env["CROSSCHECK_LEDGER"] = ""
        self.assertEqual(backend.ledger_paths(self.env), ["/a/ledger.jsonl"])

    def test_listing_is_used_in_order(self):
        self.listing("/a/ledger.jsonl\n/b/ledger.jsonl\n")
        self.assertEqual(backend.ledger_paths(self.env), ["/a/ledger.jsonl", "/b/ledger.jsonl"])

    def test_default_when_nothing_else(self):
        self.assertEqual(backend.ledger_paths({}), [backend.DEFAULT_LEDGER])
        self.assertEqual(backend.ledger_paths(self.env), [backend.DEFAULT_LEDGER])

    def test_default_when_listing_has_no_usable_line(self):
        self.listing("# nothing\n\nrelative/path\n")
        self.assertEqual(backend.ledger_paths(self.env), [backend.DEFAULT_LEDGER])

    def test_comments_blanks_and_relative_paths_are_skipped(self):
        self.listing("# note\n\n   \nrel/ledger.jsonl\n  /a/l.jsonl  \n#/b/l.jsonl\n/c/l.jsonl")
        self.assertEqual(backend.ledger_paths(self.env), ["/a/l.jsonl", "/c/l.jsonl"])

    def test_at_most_50_paths(self):
        self.listing("".join("/r/%d/l.jsonl\n" % i for i in range(80)))
        paths = backend.ledger_paths(self.env)
        self.assertEqual(len(paths), 50)
        self.assertEqual(paths[-1], "/r/49/l.jsonl")

    def test_file_is_capped_at_64_kib(self):
        line = "/r/" + "x" * 1000 + "/l.jsonl\n"
        self.listing(line * 100)
        paths = backend.ledger_paths(self.env)
        self.assertLessEqual(len(paths) * len(line), 64 * 1024)
        self.assertGreater(len(paths), 0)

    def test_bad_app_names_fall_back_to_the_default(self):
        self.listing("/a/l.jsonl\n")
        for name in ("a/b", "..", ".", "", "x" * 65, "a b"):
            self.env["KIROCREW_APP_NAME"] = name
            self.assertEqual(backend.ledger_paths(self.env), [backend.DEFAULT_LEDGER], name)

    def test_listing_is_read_on_every_call(self):
        self.listing("/a/l.jsonl\n")
        self.assertEqual(backend.ledger_paths(self.env), ["/a/l.jsonl"])
        self.listing("/a/l.jsonl\n/b/l.jsonl\n")
        self.assertEqual(backend.ledger_paths(self.env), ["/a/l.jsonl", "/b/l.jsonl"])

    def test_ledger_path_is_unchanged(self):
        self.listing("/a/l.jsonl\n")
        self.assertEqual(backend.ledger_path(self.env), backend.DEFAULT_LEDGER)
        self.assertEqual(backend.ledger_path({"CROSSCHECK_LEDGER": "/z"}), "/z")


class MultiLedgerTest(unittest.TestCase):
    def setUp(self):
        self.tmp = os.path.realpath(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.tmp, True)

    def call(self, paths, target="/api/ledger"):
        return backend.handle("GET", target, {}, b"", paths, accept)

    def test_runs_from_two_files_are_merged(self):
        one = os.path.join(self.tmp, "a", "ledger.jsonl")
        two = os.path.join(self.tmp, "b", "ledger.jsonl")
        ledger.append(one, ev("run_started", "r1", "1.1"))
        ledger.append(two, ev("run_started", "r2", "2.1"))
        status, payload, _ = self.call([one, two])
        self.assertEqual(status, 200)
        self.assertEqual([r["run_id"] for r in payload["runs"]], ["r2", "r1"])
        status, payload, _ = self.call([one, two], "/api/ledger/2.1")
        self.assertEqual(status, 200)
        self.assertEqual([r["run_id"] for r in payload["runs"]], ["r2"])

    def test_skipped_lines_are_summed(self):
        one = os.path.join(self.tmp, "a.jsonl")
        two = os.path.join(self.tmp, "b.jsonl")
        for path in (one, two):
            with open(path, "w") as fh:
                fh.write("not json\n")
        self.assertEqual(self.call([one, two])[1]["skipped"], 2)

    def test_a_list_of_missing_files_gives_the_empty_result(self):
        missing = [os.path.join(self.tmp, "no", "a.jsonl"), os.path.join(self.tmp, "no", "b.jsonl")]
        status, payload, _ = self.call(missing)
        self.assertEqual((status, payload), (200, {"runs": [], "skipped": 0}))

    def test_a_missing_file_does_not_hide_a_present_one(self):
        one = os.path.join(self.tmp, "a.jsonl")
        ledger.append(one, ev("run_started", "r1", "1.1"))
        payload = self.call([os.path.join(self.tmp, "gone.jsonl"), one])[1]
        self.assertEqual([r["run_id"] for r in payload["runs"]], ["r1"])

    def test_a_new_listed_path_shows_up_between_two_calls(self):
        data = os.path.join(self.tmp, "crew", "apps", "crosscheck", "data")
        os.makedirs(data)
        env = {"KIROCREW_HOME": os.path.join(self.tmp, "crew"), "KIROCREW_APP_NAME": "crosscheck"}
        one = os.path.join(self.tmp, "a.jsonl")
        two = os.path.join(self.tmp, "b.jsonl")
        ledger.append(one, ev("run_started", "r1", "1.1"))
        ledger.append(two, ev("run_started", "r2", "2.1"))
        listing = os.path.join(data, "ledgers.txt")
        with open(listing, "w") as fh:
            fh.write(one + "\n")
        self.assertEqual(len(self.call(backend.ledger_paths(env))[1]["runs"]), 1)
        with open(listing, "a") as fh:
            fh.write(two + "\n")
        self.assertEqual(len(self.call(backend.ledger_paths(env))[1]["runs"]), 2)

    def test_the_server_resolves_paths_on_every_request(self):
        one = os.path.join(self.tmp, "a.jsonl")
        two = os.path.join(self.tmp, "b.jsonl")
        ledger.append(one, ev("run_started", "r1", "1.1"))
        ledger.append(two, ev("run_started", "r2", "2.1"))
        current = [one]
        server = backend.make_server(0, lambda: list(current), accept)
        self.addCleanup(server.server_close)
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        self.addCleanup(server.shutdown)
        url = "http://127.0.0.1:%d/api/ledger" % server.server_address[1]
        with urllib.request.urlopen(url, timeout=5) as resp:
            self.assertEqual(len(json.load(resp)["runs"]), 1)
        current.append(two)
        with urllib.request.urlopen(url, timeout=5) as resp:
            self.assertEqual(len(json.load(resp)["runs"]), 2)


if __name__ == "__main__":
    unittest.main()
