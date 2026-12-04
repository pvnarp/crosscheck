"""IAC-736: POST /api/decision. Requirements 15.9, 15.10 and 15.11."""
import hashlib
import hmac
import json
import os
import threading
import unittest
import urllib.error
import urllib.request

from crosscheck import backend, ledger
from tests.test_backend import BackendCase, accept, reject

SECRET = "s3cret"
TWO = ("1. **[P2] First problem.** At src/a.py:3, one thing is wrong. Requirement 1.1.\n\n"
       "2. **[P1] Second problem.** At src/a.py:9, another thing is wrong.")


def ev(kind, run="r1", task="2", **kw):
    row = {"schema": 1, "kind": kind, "run_id": run, "task_id": task}
    row.update(kw)
    return row


def review(rnd, verdict, findings, run="r1"):
    return ev("step", run=run, step="review", round=rnd, harness="codex", status="done",
              verdict=verdict, findings=findings)


def signer(secret=SECRET):
    """A verifier that checks the real HMAC over method, target and body."""
    def verify(headers, method, target, body):
        return backend.verify_hmac(headers.get("X-KiroCrew-Proxy"), method=method, target=target,
                                   body=body, secret=secret)
    return verify


def sign(body, method="POST", target="/api/decision", secret=SECRET):
    import time
    stamp = str(int(time.time()))
    msg = "%s:%s:%s:%s" % (stamp, method, target, hashlib.sha256(body).hexdigest())
    return stamp + ":" + hmac.new(secret.encode(), msg.encode(), hashlib.sha256).hexdigest()


class DecisionCase(BackendCase):
    def post(self, payload, verifier=accept, target="/api/decision", method="POST", headers=None):
        body = payload if isinstance(payload, bytes) else json.dumps(payload).encode("utf-8")
        return backend.handle(method, target, headers or {}, body, self.path, verifier)

    def lines(self):
        try:
            with open(self.path, "rb") as fh:
                return [l for l in fh.read().split(b"\n") if l.strip()]
        except OSError:
            return []

    def events(self):
        return ledger.read_events(self.path)[0]

    def waiting(self, run="r1"):
        self.add(ev("run_started", run), review(1, "PASS", "No findings.", run))

    def stopped(self, run="r1", findings=TWO):
        self.add(ev("run_started", run), review(1, "NEEDS_CHANGES", findings, run),
                 ev("run_finished", run, outcome="needs_human", reason="needs_changes_round_1"))


class AcceptedTest(DecisionCase):
    def test_approve_writes_one_decision_event(self):
        self.waiting()
        before = len(self.lines())
        status, payload, _ = self.post({"run_id": "r1", "action": "approve"})
        self.assertEqual(status, 200)
        self.assertEqual(payload["ok"], True)
        self.assertEqual(len(self.lines()), before + 1)
        last = self.events()[-1]
        self.assertEqual((last["kind"], last["run_id"], last["task_id"], last["action"]),
                         ("decision", "r1", "2", "approve"))
        self.assertRegex(last["at"], r"^\d{4}-\d\d-\d\dT\d\d:\d\d:\d\dZ$")
        self.assertNotIn("finding_id", last)

    def test_the_task_id_comes_from_the_run_not_the_request(self):
        self.waiting()
        self.assertEqual(self.post({"run_id": "r1", "action": "send_back"})[0], 200)
        self.assertEqual(self.events()[-1]["task_id"], "2")

    def test_send_back_is_allowed_for_a_waiting_run(self):
        self.waiting()
        self.assertEqual(self.post({"run_id": "r1", "action": "send_back"})[0], 200)
        self.assertEqual(self.events()[-1]["action"], "send_back")

    def test_give_to_kiro_is_allowed_for_an_open_finding_of_a_stopped_run(self):
        self.stopped()
        status, _, _ = self.post({"run_id": "r1", "action": "give_to_kiro", "finding_id": "1.2"})
        self.assertEqual(status, 200)
        last = self.events()[-1]
        self.assertEqual((last["action"], last["finding_id"]), ("give_to_kiro", "1.2"))

    def test_a_second_finding_can_be_given_after_the_first(self):
        self.stopped()
        self.assertEqual(self.post({"run_id": "r1", "action": "give_to_kiro", "finding_id": "1.1"})[0], 200)
        self.assertEqual(self.post({"run_id": "r1", "action": "give_to_kiro", "finding_id": "1.2"})[0], 200)

    def test_the_folded_view_shows_the_decision(self):
        self.waiting()
        self.post({"run_id": "r1", "action": "approve"})
        runs = backend.handle("GET", "/api/ledger", {}, b"", self.path, accept)[1]["runs"]
        self.assertEqual((runs[0]["state"], runs[0]["tone"]), ("approved", "green"))

    def test_the_run_is_found_in_any_listed_ledger_and_written_there(self):
        other = os.path.join(self.tmp, "other", "ledger.jsonl")
        ledger.append(other, ev("run_started", "r5", "4"))
        ledger.append(other, review(1, "PASS", "No findings.", "r5"))
        self.waiting("r1")
        body = json.dumps({"run_id": "r5", "action": "approve"}).encode()
        status, _, _ = backend.handle("POST", "/api/decision", {}, body, [self.path, other], accept)
        self.assertEqual(status, 200)
        self.assertEqual(ledger.read_events(other)[0][-1]["kind"], "decision")
        self.assertNotIn("decision", [e["kind"] for e in self.events()])

    def test_a_body_padded_to_the_cap_is_accepted(self):
        self.waiting()
        body = json.dumps({"run_id": "r1", "action": "approve"}).encode()
        body += b" " * (backend.MAX_DECISION_BODY - len(body))
        self.assertEqual(len(body), 4096)
        self.assertEqual(self.post(body)[0], 200)


class SignatureTest(DecisionCase):
    def test_a_signed_request_is_accepted(self):
        self.waiting()
        body = json.dumps({"run_id": "r1", "action": "approve"}).encode()
        status, _, _ = self.post(body, verifier=signer(), headers={"X-KiroCrew-Proxy": sign(body)})
        self.assertEqual(status, 200)

    def test_no_signature_or_a_bad_one_gives_401_and_writes_nothing(self):
        self.waiting()
        before = self.lines()
        body = json.dumps({"run_id": "r1", "action": "approve"}).encode()
        for headers in ({}, {"X-KiroCrew-Proxy": "1:ab"}, {"X-KiroCrew-Proxy": sign(body, secret="x")}):
            with self.subTest(headers=headers):
                self.assertEqual(self.post(body, verifier=signer(), headers=headers)[0], 401)
        self.assertEqual(self.post(body, verifier=reject)[0], 401)
        self.assertEqual(self.lines(), before)

    def test_a_signature_for_another_body_or_method_or_target_fails(self):
        self.waiting()
        body = json.dumps({"run_id": "r1", "action": "approve"}).encode()
        other = json.dumps({"run_id": "r1", "action": "send_back"}).encode()
        for header in (sign(other), sign(body, method="GET"), sign(body, target="/api/ledger")):
            self.assertEqual(self.post(body, verifier=signer(), headers={"X-KiroCrew-Proxy": header})[0], 401)

    def test_a_verifier_that_raises_gives_401(self):
        self.waiting()

        def boom(*args):
            raise RuntimeError("bad")

        self.assertEqual(self.post({"run_id": "r1", "action": "approve"}, verifier=boom)[0], 401)

    def test_the_signature_is_checked_before_the_body_is_read(self):
        self.assertEqual(self.post(b"not json", verifier=reject)[0], 401)
        self.assertEqual(self.post(b"x" * 5000, verifier=reject)[0], 401)


class RouteAndMethodTest(DecisionCase):
    def test_other_methods_on_the_decision_route_give_405_with_allow_post(self):
        for method in ("GET", "PUT", "PATCH", "DELETE", "HEAD", "OPTIONS"):
            with self.subTest(method=method):
                status, _, extra = self.post({"run_id": "r1", "action": "approve"}, method=method)
                self.assertEqual((status, extra.get("Allow")), (405, "POST"))

    def test_post_to_any_other_route_is_still_405_allow_get(self):
        for target in ("/health", "/api/ledger", "/api/ledger/2", "/api/decision/x", "/nope"):
            with self.subTest(target=target):
                status, _, extra = self.post({"run_id": "r1", "action": "approve"}, target=target)
                self.assertEqual((status, extra.get("Allow")), (405, "GET"))

    def test_a_query_string_on_the_route_is_still_the_route(self):
        self.waiting()
        self.assertEqual(self.post({"run_id": "r1", "action": "approve"},
                                   target="/api/decision?x=1")[0], 200)

    def test_get_routes_are_unchanged(self):
        self.waiting()
        self.assertEqual(backend.handle("GET", "/api/ledger", {}, b"", self.path, accept)[0], 200)
        self.assertEqual(backend.handle("GET", "/health", {}, b"", self.path, reject)[0], 200)


class ValidationTest(DecisionCase):
    def setUp(self):
        super().setUp()
        self.waiting()
        self.before = self.lines()

    def refused(self, payload, code):
        status, payload, _ = self.post(payload)
        self.assertEqual(status, code, payload)
        self.assertEqual(self.lines(), self.before)

    def test_a_body_over_the_cap_gives_413(self):
        self.refused(b" " * 4097, 413)
        body = json.dumps({"run_id": "r1", "action": "approve", "pad": "x" * 5000}).encode()
        self.refused(body, 413)

    def test_bad_json_gives_400(self):
        for body in (b"", b"{", b"not json", b"\xff\xfe", b"[1]", b'"approve"', b"null", b"5"):
            with self.subTest(body=body):
                self.refused(body, 400)

    def test_unknown_fields_give_400(self):
        self.refused({"run_id": "r1", "action": "approve", "extra": 1}, 400)
        self.refused({"run_id": "r1", "action": "approve", "task_id": "9"}, 400)

    def test_missing_or_wrong_typed_fields_give_400(self):
        for payload in ({}, {"run_id": "r1"}, {"action": "approve"}, {"run_id": 1, "action": "approve"},
                        {"run_id": "", "action": "approve"}, {"run_id": "r1", "action": 5},
                        {"run_id": ["r1"], "action": "approve"}):
            with self.subTest(payload=payload):
                self.refused(payload, 400)

    def test_an_unknown_action_gives_400(self):
        for action in ("merge", "Approve", "reject", "", "approve "):
            with self.subTest(action=action):
                self.refused({"run_id": "r1", "action": action}, 400)

    def test_finding_id_only_goes_with_give_to_kiro(self):
        self.refused({"run_id": "r1", "action": "approve", "finding_id": "1.1"}, 400)
        self.refused({"run_id": "r1", "action": "send_back", "finding_id": "1.1"}, 400)
        self.refused({"run_id": "r1", "action": "give_to_kiro"}, 400)

    def test_a_bad_finding_id_gives_400(self):
        for bad in ("x", "1", "1.1.1", "../1", "1.a", 11, None, ""):
            with self.subTest(bad=bad):
                self.refused({"run_id": "r1", "action": "give_to_kiro", "finding_id": bad}, 400)

    def test_an_unknown_run_gives_404(self):
        self.refused({"run_id": "ghost", "action": "approve"}, 404)

    def test_no_ledger_at_all_gives_404(self):
        os.remove(self.path)
        status, _, _ = self.post({"run_id": "r1", "action": "approve"})
        self.assertEqual(status, 404)


class StateTest(DecisionCase):
    def refused(self, payload):
        before = self.lines()
        status, _, _ = self.post(payload)
        self.assertEqual(status, 409, payload)
        self.assertEqual(self.lines(), before)

    def test_approve_and_send_back_need_a_run_waiting_for_approval(self):
        self.add(ev("run_started", "run"))                       # in progress
        self.add(ev("run_started", "bad"), review(1, "NEEDS_CHANGES", TWO, "bad"))  # round failed
        self.stopped("stop")
        self.add(ev("run_started", "fin"), review(1, "PASS", "ok", "fin"),
                 ev("run_finished", "fin", outcome="approved"))
        for run in ("run", "bad", "stop", "fin"):
            for action in ("approve", "send_back"):
                with self.subTest(run=run, action=action):
                    self.refused({"run_id": run, "action": action})

    def test_give_to_kiro_needs_a_stopped_run(self):
        self.waiting("wait")
        self.add(ev("run_started", "run"), review(1, "NEEDS_CHANGES", TWO, "run"))
        self.refused({"run_id": "wait", "action": "give_to_kiro", "finding_id": "1.1"})
        self.refused({"run_id": "run", "action": "give_to_kiro", "finding_id": "1.1"})

    def test_give_to_kiro_needs_an_open_finding(self):
        self.add(ev("run_started", "r1"), review(1, "NEEDS_CHANGES", TWO),
                 review(2, "NEEDS_CHANGES", "- [P2] `src/a.py:9`: Second problem. Another thing is wrong."),
                 ev("run_finished", outcome="needs_human"))
        # Round 2 reports only the finding at src/a.py:9, so 1.1 is fixed and 2.1 is open.
        self.refused({"run_id": "r1", "action": "give_to_kiro", "finding_id": "1.1"})
        self.refused({"run_id": "r1", "action": "give_to_kiro", "finding_id": "9.9"})
        self.assertEqual(self.post({"run_id": "r1", "action": "give_to_kiro", "finding_id": "2.1"})[0], 200)

    def test_a_second_decision_on_a_run_gives_409_and_writes_nothing(self):
        self.waiting()
        self.assertEqual(self.post({"run_id": "r1", "action": "approve"})[0], 200)
        for action in ("approve", "send_back"):
            self.refused({"run_id": "r1", "action": action})

    def test_send_back_then_approve_gives_409(self):
        self.waiting()
        self.assertEqual(self.post({"run_id": "r1", "action": "send_back"})[0], 200)
        self.refused({"run_id": "r1", "action": "approve"})

    def test_a_second_decision_on_the_same_finding_gives_409(self):
        self.stopped()
        self.assertEqual(self.post({"run_id": "r1", "action": "give_to_kiro", "finding_id": "1.1"})[0], 200)
        self.refused({"run_id": "r1", "action": "give_to_kiro", "finding_id": "1.1"})

    def test_two_requests_at_once_write_one_event(self):
        self.waiting()
        results = []

        def go():
            results.append(self.post({"run_id": "r1", "action": "approve"})[0])

        threads = [threading.Thread(target=go) for _ in range(8)]
        for t in threads:
            t.start()
        for t in threads:
            t.join(10)
        self.assertEqual(sorted(results), [200] + [409] * 7)
        self.assertEqual(len([e for e in self.events() if e["kind"] == "decision"]), 1)


class ServerTest(DecisionCase):
    def start(self, verifier):
        server = backend.make_server(0, self.path, verifier)
        self.addCleanup(server.server_close)
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        self.addCleanup(thread.join, 5)
        self.addCleanup(server.shutdown)
        return "http://127.0.0.1:%d" % server.server_address[1]

    def send(self, url, body, method="POST"):
        req = urllib.request.Request(url, method=method, data=body)
        try:
            with urllib.request.urlopen(req, timeout=5) as resp:
                return resp.status, json.loads(resp.read()), resp.headers
        except urllib.error.HTTPError as err:
            return err.code, json.loads(err.read()), err.headers

    def test_a_post_over_http_records_the_decision(self):
        self.waiting()
        base = self.start(accept)
        status, payload, _ = self.send(base + "/api/decision",
                                       json.dumps({"run_id": "r1", "action": "approve"}).encode())
        self.assertEqual((status, payload["ok"]), (200, True))
        self.assertEqual(self.events()[-1]["action"], "approve")
        status, payload, _ = self.send(base + "/api/decision",
                                       json.dumps({"run_id": "r1", "action": "approve"}).encode())
        self.assertEqual(status, 409)

    def test_over_http_a_rejected_signature_gives_401_and_a_get_gives_405(self):
        self.waiting()
        base = self.start(reject)
        self.assertEqual(self.send(base + "/api/decision", b'{"run_id": "r1", "action": "approve"}')[0], 401)
        status, _, headers = self.send(base + "/api/decision", None, method="GET")
        self.assertEqual((status, headers["Allow"]), (405, "POST"))
        self.assertEqual(len(self.events()), 2)


if __name__ == "__main__":
    unittest.main()
