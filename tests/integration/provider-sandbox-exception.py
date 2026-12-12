"""Local-only standard-key launcher rehearsal. All provider exchanges are injected or loopback."""

from contextlib import ExitStack
from hashlib import sha256
import json
from pathlib import Path
import secrets
import ssl
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import subprocess
import sys
import tempfile
import time
import unittest
from unittest.mock import Mock, patch
from uuid import uuid4

REPO = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO))
from scripts.provider_sandbox import launch, private_input, session, transport as t
from scripts.provider_sandbox.dispatch import dispatch_once, observe_once

REAL_RUN = subprocess.run
REAL_ENTRY = t.private_entry


class Experiment(unittest.TestCase):
    def setUp(self):
        self.stack = ExitStack()
        self.addCleanup(self.stack.close)
        base = Path(self.stack.enter_context(tempfile.TemporaryDirectory())).resolve()
        self.root = base / "runs" / str(uuid4())
        self.root.mkdir(parents=True)
        self.key = "sk_test_" + secrets.token_hex(20)
        self.claims = [
            dict(reference="veni-" + str(uuid4()), payer=str(uuid4()), minor=1000)
            for _ in "ABC"
        ]
        self.doc = dict(
            environment="paystack_za_test",
            integration="17",
            starts=int(time.time()) - 1,
            expires=int(time.time()) + 300,
            run_id=self.root.name,
            credential_policy=t.STANDARD,
            standard_digest=sha256(self.key.encode()).hexdigest(),
            claims=self.claims,
        )
        self.approval = dict(
            decision="readiness_only",
            commit="a" * 40,
            book=str(uuid4()),
            run_id=self.root.name,
            db_port=59993,
        )
        self.base = base
        self.seal()
        self.stack.enter_context(patch.object(launch, "ROOT", base))
        self.stack.enter_context(patch.object(launch, "check_build"))
        self.store = Mock()

        def claim(integration, ref):
            row = next(x for x in self.claims if x["reference"] == ref)
            return dict(mode="submit", **row)

        self.store.claim.side_effect = claim
        self.factory = self.stack.enter_context(
            patch.object(launch, "dispatch_store", return_value=self.store)
        )
        self.entry = self.stack.enter_context(
            patch.object(t, "private_entry", return_value=self.key)
        )
        self.stack.enter_context(patch.object(launch, "private_checkout"))
        self.result = "success"
        self.modify = {}
        self.calls = []
        self.client = self.stack.enter_context(
            patch.object(t.subprocess, "run", side_effect=self.exchange)
        )
        self.index = 0

    def seal(self):
        b = json.dumps(self.doc).encode()
        (self.root / "window.json").write_bytes(b)
        self.approval["manifest_sha256"] = sha256(b).hexdigest()
        (self.base / "approval.json").write_text(json.dumps(self.approval))

    def command(self, action, case=None):
        self.index = "ABC".index(case) if case else 0
        return launch.main([action] if case is None else [action, case])

    def start(self):
        self.assertIn("preflight passed", self.command("preflight"))
        self.assertIn("prepared", self.command("prepare"))
        self.approval["decision"] = "authorised_external_test"
        self.seal()

    def exchange(self, args, **kwargs):
        c = self.claims[self.index]
        method = args[args.index("--request") + 1]
        url = args[args.index("--url") + 1]
        self.assertEqual(
            url,
            t.HOST
            + (
                "/transaction/initialize"
                if method == "POST"
                else "/transaction/verify/" + c["reference"]
            ),
        )
        self.assertNotIn(self.key, str(args) + str(kwargs["env"]))
        self.assertIn(("Bearer " + self.key).encode(), kwargs["input"])
        self.calls.append((method, self.index))
        if method == "POST":
            data = dict(
                reference=c["reference"],
                access_code="local",
                authorization_url="https://checkout.paystack.com/local",
            )
        else:
            data = dict(
                id=self.index + 1,
                domain="test",
                integration=17,
                status=self.result,
                reference=c["reference"],
                currency="ZAR",
                amount=1000,
                channel="card",
                customer={"email": c["payer"] + "@example.invalid"},
                paid_at="2026-12-01T08:00:00Z",
            )
            data.update(self.modify)
        raw = json.dumps(dict(status=True, message="ok", data=data)).encode()
        return subprocess.CompletedProcess([], 0, raw + b"\n200|application/json")

    def test_three_cases_and_closed_replay(self):
        self.start()
        for case, outcome in zip("ABC", session.CASES):
            self.result = outcome
            self.assertEqual(self.command("initialize", case), "initialized")
            with self.assertRaises(t.ContractError):
                self.command("initialize", case)
            self.assertEqual(
                self.command("verify", case), outcome if case != "C" else "completed"
            )
        with self.assertRaises(t.ContractError):
            self.command("verify", "C")
        self.assertEqual(self.store.claim.call_count, 3)
        self.assertEqual(self.store.acknowledge_dispatch.call_count, 3)
        self.assertEqual(self.factory.call_count, 3)
        self.assertEqual(self.command("status"), "completed")
        seal = self.command("seal")
        self.assertEqual(seal, self.command("seal"))
        self.assertEqual(
            seal,
            "sealed " + sha256((self.root / "closeout.json").read_bytes()).hexdigest(),
        )
        self.assertEqual(len(self.calls), 6)
        for p in self.root.iterdir():
            self.assertNotIn(self.key.encode(), p.read_bytes())
            self.assertNotIn(b"checkout.paystack.com", p.read_bytes())

    def test_unreleased_or_wrong_duty_never_submits(self):
        self.command("prepare")
        with self.assertRaises(t.ContractError):
            self.command("initialize", "A")
        self.entry.assert_not_called()
        self.assertFalse(self.calls)
        from scripts.provider_sandbox.window import bind

        bind(
            self.root / "window.json", expected_digest=self.approval["manifest_sha256"]
        )
        self.addCleanup(setattr, t, "APPROVED_WINDOW", None)
        w = t.APPROVED_WINDOW
        with self.assertRaises(t.ContractError):
            dispatch_once(self.store, "17", w.checkouts[0].reference)
        with self.assertRaises(t.ContractError):
            observe_once("17", w.checkouts[0].reference)
        with self.assertRaises(t.ContractError):
            t._exchange(t.WRITE, w.checkouts[0])
        self.store.claim.assert_not_called()
        self.entry.assert_not_called()

    def test_pin_and_private_database_binding(self):
        self.start()
        self.approval["db_port"] += 1
        self.seal()
        with self.assertRaises(t.ContractError):
            self.command("initialize", "A")
        self.approval["db_port"] -= 1
        self.seal()
        (self.root / "window.json").write_bytes(b"{}")
        with self.assertRaises(t.ContractError):
            self.command("initialize", "A")
        self.factory.assert_not_called()
        self.entry.assert_not_called()

    def test_exception_requires_three_exact_r10_claims(self):
        self.doc["claims"] = self.claims[:2]
        self.seal()
        with self.assertRaises(t.ContractError):
            self.command("preflight")
        self.doc["claims"] = self.claims
        self.claims[2]["minor"] = 999
        self.seal()
        with self.assertRaises(t.ContractError):
            self.command("preflight")
        self.entry.assert_not_called()
        self.client.assert_not_called()

    def test_seal_detects_changed_receipt(self):
        self.start()
        self.command("initialize", "A")
        self.command("stop")
        self.assertTrue(self.command("seal").startswith("sealed "))
        next(self.root.glob("*.receipt.json")).write_text("{}")
        with self.assertRaises(t.ContractError):
            self.command("seal")

    def test_ambiguous_initialization_and_lookup_budget(self):
        self.start()
        self.client.side_effect = subprocess.TimeoutExpired("curl", 10)
        with self.assertRaises(t.UncertainExchange):
            self.command("initialize", "A")
        with self.assertRaises(t.ContractError):
            self.command("initialize", "B")
        with self.assertRaises(t.ContractError):
            self.command("initialize", "A")
        self.client.side_effect = self.exchange
        self.result = "pending"
        for _ in range(3):
            self.assertEqual(self.command("verify", "A"), "pending")
        self.assertEqual(
            self.command("verify", "A"), "unresolved lookup budget exhausted"
        )
        with self.assertRaises(t.ContractError):
            self.command("verify", "A")
        self.assertEqual(self.client.call_count, 5)
        self.assertEqual(self.store.claim.call_count, 1)

    def test_missing_merchant_persists_global_stop(self):
        self.start()
        self.command("initialize", "A")
        self.modify = {"integration": None}
        self.assertEqual(self.command("verify", "A"), "binding discrepancy")
        saved = json.loads(next(self.root.glob("*verify*.receipt.json")).read_bytes())
        self.assertFalse(saved["merchant_matches"])
        self.assertFalse(saved["merchant_reported"])
        self.assertEqual(saved["evidence_class"], "unattested_observation")
        with self.assertRaises(t.ContractError):
            self.command("verify", "A")
        with self.assertRaises(t.ContractError):
            self.command("initialize", "B")
        self.assertEqual(self.client.call_count, 2)

    def test_reference_identity_continuity(self):
        self.start()
        self.command("initialize", "A")
        self.command("verify", "A")
        self.command("initialize", "B")
        self.result = "failed"
        self.modify = {"id": 1}
        self.assertEqual(
            self.command("verify", "B"), "transaction identity discrepancy"
        )

    def test_adverse_observation_stops(self):
        self.start()
        self.command("initialize", "A")
        self.result = "reversed"
        self.assertEqual(
            self.command("verify", "A"), "adverse or contradictory observation"
        )
        self.assertEqual(self.command("status"), "adverse or contradictory observation")

    def test_clock_and_stop_survive_restart(self):
        self.start()
        with patch.object(session.time, "time", return_value=self.doc["expires"] + 1):
            with self.assertRaises(t.ContractError):
                self.command("initialize", "A")
        self.assertIn("expired", self.command("status"))
        self.assertEqual(self.command("stop"), "operator stop")
        self.entry.assert_not_called()

    def test_stop_during_private_entry(self):
        self.start()

        def stopped(duty):
            session.stop(self.root)
            return self.key

        self.entry.side_effect = stopped
        with self.assertRaises(t.ContractError):
            self.command("initialize", "A")
        self.client.assert_not_called()
        self.assertTrue((self.root / "STOP").is_file())
        with self.assertRaises(t.ContractError):
            self.command("verify", "A")

    def test_credentials_fail_closed(self):
        self.start()
        self.entry.return_value = "sk_live_" + secrets.token_hex(20)
        with self.assertRaises(t.ContractError):
            self.command("initialize", "A")
        self.client.assert_not_called()
        self.assertIn("review required", self.command("status"))

    def test_correct_key_before_reservation_for_both_duties(self):
        self.start()
        self.entry.side_effect = REAL_ENTRY
        for command in ("initialize", "verify"):
            def enter(title, instruction, error):
                self.assertIn("Paystack Test Secret Key", title)
                self.assertIn("sk_test_", instruction)
                self.assertEqual(len(self.calls), int(command == "verify"))
                self.assertFalse(list(self.root.glob(f"*-{command}-*.attempt.json")))
                if not error:
                    return "sk_test_" + secrets.token_hex(20)
                self.assertNotIn(self.key, error)
                return self.key

            with patch.object(private_input, "prompt", side_effect=enter) as dialog:
                self.command(command, "A")
                self.assertEqual(dialog.call_count, 2)
        self.assertEqual(self.calls, [("POST", 0), ("GET", 0)])
        self.assertEqual(self.store.claim.call_count, 1)
        self.assertEqual(self.factory.call_count, 1)

    def test_cancel_then_retry_preserves_all_slots(self):
        self.start()
        for prompt in (self.factory, self.entry):
            prompt.side_effect = private_input.EntryCancelled()
            with self.assertRaises(private_input.EntryCancelled):
                self.command("initialize", "A")
            prompt.side_effect = None
        self.store.claim.assert_not_called()
        self.assertFalse(list(self.root.glob("*.attempt.json")))
        self.assertEqual(self.command("initialize", "A"), "initialized")
        self.entry.side_effect = private_input.EntryCancelled()
        with self.assertRaises(private_input.EntryCancelled):
            self.command("verify", "A")
        self.entry.side_effect = None
        self.result = "pending"
        for _ in range(3):
            self.assertEqual(self.command("verify", "A"), "pending")
        self.assertEqual(self.command("verify", "A"), "unresolved lookup budget exhausted")
        self.assertEqual(self.calls, [("POST", 0)] + [("GET", 0)] * 4)

    def test_release_withdrawn_during_entry_blocks_claim(self):
        self.start()

        def withdraw(duty):
            self.approval["decision"] = "readiness_only"
            self.seal()
            return self.key

        self.entry.side_effect = withdraw
        with self.assertRaises(t.ContractError):
            self.command("initialize", "A")
        self.store.claim.assert_not_called()
        self.assertFalse(list(self.root.glob("*.attempt.json")))
        self.client.assert_not_called()

    def test_masked_paste_and_cancel(self):
        import tkinter as tk
        from tkinter import ttk

        def exercise(window):
            window.withdraw()
            panel, = window.winfo_children()
            entry, = (w for w in panel.winfo_children() if isinstance(w, ttk.Entry))
            self.assertTrue(entry.cget("show"))
            self.assertFalse(int(entry.cget("exportselection")))
            buttons = {
                b.cget("text"): b
                for parent in [panel, *panel.winfo_children()]
                for b in parent.winfo_children() if isinstance(b, ttk.Button)
            }
            # Inject a fake selection in this interpreter only. Never touch the OS clipboard.
            self.assertIn("GetSelection", window.tk.call("info", "body", "ttk::entry::Paste"))
            window.tk.call("rename", "::tk::GetSelection", "::tk::unusedSelection")
            window.tk.call("proc", "::tk::GetSelection", "args", "return $::synthetic")
            window.tk.setvar("synthetic", self.key)
            entry.insert(0, "wrong")
            buttons["Paste"].invoke()
            self.assertEqual(entry.get(), self.key)
            entry.delete(0, "end")
            self.assertIn("<Control-Key-v>", window.event_info("<<Paste>>"))
            entry.event_generate("<<Paste>>")
            self.assertEqual(entry.get(), self.key)
            buttons[choice].invoke()

        with (
            patch.object(sys.stdin, "isatty", return_value=True),
            patch.object(sys.stderr, "isatty", return_value=True),
            patch.object(tk.Tk, "mainloop", exercise),
        ):
            choice = "Check entry"
            self.assertEqual(launch._db_password(), self.key)
            choice = "Cancel"
            with self.assertRaises(private_input.EntryCancelled):
                launch._db_password()

    def test_crashed_verification_held_across_processes(self):
        self.start()
        self.command("initialize", "A")
        self.client.side_effect = KeyboardInterrupt
        with self.assertRaises(KeyboardInterrupt):
            self.command("verify", "A")
        self.assertIn("interrupted verification", self.command("status"))
        self.assertEqual(len(list(self.root.glob("*verify*.attempt.json"))), 1)
        with self.assertRaises(t.ContractError):
            self.command("initialize", "B")

    def test_rejection_receipt_and_seal(self):
        self.start()
        body = dict(status=False, code="invalid_params", type="validation_error",
                    message="Invalid Email Address Passed", meta={"next_step": self.key},
                    data={"customer": self.claims[0]["payer"]})
        self.client.side_effect = lambda *args, **kw: subprocess.CompletedProcess(
            [], 0, json.dumps(body).encode() + b"\n400|application/json; charset=utf-8")
        with self.assertRaises(t.ContractError):
            self.command("initialize", "A")
        error_file, = self.root.glob("*.error.json")
        receipt = json.loads(error_file.read_bytes())
        self.assertEqual(receipt, {
            "outcome": "unresolved", "reason": "provider HTTP 400; reconcile original reference",
            "provider_error": {"code": "invalid_params", "type": "validation_error",
                               "message": "Invalid email address"}})
        self.assertEqual(self.command("status"), "operation failed; review required")
        with self.assertRaises(t.ContractError):
            self.command("initialize", "A")
        self.assertEqual(self.client.call_count, 1)
        self.store.acknowledge_dispatch.assert_not_called()
        self.assertEqual(self.command("seal"), self.command("seal"))
        self.assertFalse(list(self.root.glob("*.receipt.json")))

    def test_only_public_error_literals_leave_transport(self):
        for bad in (self.key, self.claims[0]["reference"], "customer@example.invalid",
                    "https://example.invalid/private", "tok_" + "a" * 40):
            body = json.dumps(dict(status=False, code=bad, type=bad,
                                   message="Invalid email address passed: " + bad,
                                   meta={"next_step":bad})).encode()
            self.assertEqual(t.safe_error_detail(body, b"application/json"),
                             {"message":"[redacted]"})
        for body, mime in ((b"<html>", b"text/html"), (b"{}", b"application/json"),
                           (b'{"status":false,"code":{},"message":[]}', b"application/json"),
                           (b'{"status":true,"code":"invalid_params"}', b"application/json"),
                           (b'{"status":false,"status":false}', b"application/json"),
                           (b"x" * 8193, b"application/json"), (b"\xff", b"application/json")):
            self.assertEqual(t.safe_error_detail(body, mime), {})

    def test_verify_404_remains_unresolved(self):
        self.start()
        self.command("initialize", "A")
        self.client.side_effect = lambda *args, **kw: subprocess.CompletedProcess(
            [], 0, b'{"status":false,"message":"Transaction reference not found"}\n404|application/json')
        with self.assertRaises(t.UncertainExchange):
            self.command("verify", "A")
        receipt = json.loads(next(self.root.glob("*.error.json")).read_bytes())
        self.assertEqual(receipt["outcome"], "unresolved")
        self.assertEqual(receipt["provider_error"], {"message":"Reference not found"})
        self.assertEqual(self.command("status"), "open")

    def test_standard_key_over_loopback_tls(self):
        self.start()
        cert, key = self.base / "tls.crt", self.base / "tls.key"
        REAL_RUN(
            [
                "C:/Program Files/Git/usr/bin/openssl.exe",
                "req",
                "-x509",
                "-newkey",
                "rsa:2048",
                "-nodes",
                "-days",
                "1",
                "-subj",
                "/CN=localhost",
                "-addext",
                "subjectAltName=DNS:localhost",
                "-keyout",
                key,
                "-out",
                cert,
            ],
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            check=True,
        )
        owner = self
        seen = []

        class Peer(BaseHTTPRequestHandler):
            def log_message(self, *args):
                pass

            def serve(self):
                init = self.command == "POST"
                claim = owner.claims[0]
                correct = self.headers.get("Authorization") == "Bearer " + owner.key
                if init:
                    body = json.loads(
                        self.rfile.read(int(self.headers["Content-Length"]))
                    )
                    correct = (
                        correct
                        and self.headers.get("Content-Type") == "application/json"
                        and body == {"amount": "1000", "reference": claim["reference"],
                                     "email": claim["payer"] + "@example.invalid",
                                     "currency": "ZAR", "channels": ["card"]}
                    )
                    data = dict(
                        reference=claim["reference"],
                        access_code="local",
                        authorization_url="https://checkout.paystack.com/local",
                    )
                else:
                    data = dict(
                        id=19,
                        domain="test",
                        status="success",
                        currency="ZAR",
                        amount=1000,
                        reference=claim["reference"],
                        channel="card",
                        integration=17,
                        customer=dict(email=claim["payer"] + "@example.invalid"),
                        paid_at="2026-12-01T08:00:00Z",
                    )
                seen.append((self.command, self.path, correct))
                response = json.dumps(
                    dict(status=True, message="ok", data=data)
                ).encode()
                self.send_response(200)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(response)))
                self.end_headers()
                self.wfile.write(response)

            do_POST = serve
            do_GET = serve

        with ThreadingHTTPServer(("127.0.0.1", 0), Peer) as server:
            ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
            ctx.load_cert_chain(cert, key)
            server.socket = ctx.wrap_socket(server.socket, server_side=True)
            thread = threading.Thread(target=server.serve_forever)
            thread.start()

            def loopback(args, **kwargs):
                args = list(args)
                i = args.index("--url") + 1
                self.assertIn(
                    args[i],
                    (
                        t.HOST + "/transaction/initialize",
                        t.HOST + "/transaction/verify/" + self.claims[0]["reference"],
                    ),
                )
                args[i] = args[i].replace(
                    t.HOST, f"https://localhost:{server.server_port}"
                )
                return REAL_RUN(
                    args
                    + [
                        "--cacert",
                        str(cert),
                        "--resolve",
                        f"localhost:{server.server_port}:127.0.0.1",
                    ],
                    **kwargs,
                )

            self.client.side_effect = loopback
            try:
                self.assertEqual(self.command("initialize", "A"), "initialized")
                self.assertEqual(self.command("verify", "A"), "success")
            finally:
                server.shutdown()
                thread.join()
        self.assertEqual(
            seen,
            [
                ("POST", "/transaction/initialize", True),
                ("GET", "/transaction/verify/" + self.claims[0]["reference"], True),
            ],
        )

    def test_competing_process_cannot_reserve(self):
        self.start()
        with session._locked(self.root):
            code = (
                "import sys;sys.path.insert(0,sys.argv[1]);from pathlib import Path;"
                "from scripts.provider_sandbox.session import _locked;"
                "from scripts.provider_test.contracts import ContractError\n"
                "try:\n with _locked(Path(sys.argv[2])): sys.exit(2)\n"
                "except ContractError: sys.exit(0)"
            )
            blocked = REAL_RUN(
                [sys.executable, "-IB", "-c", code, str(REPO), str(self.root)],
                check=False,
            )
            self.assertEqual(blocked.returncode, 0)
        self.assertEqual(self.command("initialize", "A"), "initialized")
        self.assertEqual(len(list(self.root.glob("*.attempt.json"))), 1)


if __name__ == "__main__":
    unittest.main(verbosity=2)
