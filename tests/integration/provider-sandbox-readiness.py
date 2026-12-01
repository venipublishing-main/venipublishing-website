"""Offline C3.2A tests. Real TLS tests rewrite only the fixed origin to loopback."""

from contextlib import ExitStack
from dataclasses import replace
from hashlib import sha256
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
from pathlib import Path
import secrets
import ssl
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from unittest.mock import Mock, patch
from uuid import uuid4

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
from scripts.provider_sandbox import transport as t
from scripts.provider_sandbox import window as binding
from scripts.provider_sandbox.dispatch import dispatch_once, observe_once

REAL_RUN = subprocess.run


class Boundary(unittest.TestCase):
    def setUp(self):
        self.stack = ExitStack()
        self.addCleanup(self.stack.close)
        self.claim = t.Checkout("veni-" + str(uuid4()), uuid4(), 1000)
        self.keys = {d: "rk_test_" + secrets.token_hex(24) for d in (t.READ, t.WRITE)}

        def digest(duty):
            return sha256(self.keys[duty].encode()).hexdigest()

        run_id = uuid4()
        root = Path(self.stack.enter_context(tempfile.TemporaryDirectory())) / str(
            run_id
        )
        root.mkdir()
        self.window = t.Window(
            run_id,
            root,
            "paystack_za_test",
            "17",
            int(time.time()),
            int(time.time()) + 600,
            digest(t.WRITE),
            digest(t.READ),
            (self.claim,),
        )
        self.entry = self.stack.enter_context(
            patch.object(t, "private_entry", side_effect=self.keys.get)
        )
        self.launch = self.stack.enter_context(patch.object(t.subprocess, "run"))

    def authorize_fixture(self):
        self.stack.enter_context(patch.object(t, "APPROVED_WINDOW", self.window))

    def test_private_manifest_binding(self):
        path = self.window.journal_dir / "window.json"
        with self.assertRaisesRegex(t.ContractError, "no authorised"):
            binding.bind(path)
        doc = dict(
            run_id=str(self.window.run_id),
            environment=self.window.environment,
            starts=self.window.starts,
            expires=self.window.expires,
            integration="17",
            reader_digest=self.window.reader_digest,
            writer_digest=self.window.writer_digest,
            claims=[
                dict(
                    reference=self.claim.reference,
                    payer=str(self.claim.payer),
                    minor=1000,
                )
            ],
        )
        path.write_text(json.dumps(doc), encoding="utf-8")
        with (
            patch.object(binding, "APPROVED_MANIFEST_SHA256", "a" * 64),
            self.assertRaises(t.ContractError),
        ):
            binding.bind(path)
        with (
            patch.object(t, "APPROVED_WINDOW", None),
            patch.object(
                binding,
                "APPROVED_MANIFEST_SHA256",
                sha256(path.read_bytes()).hexdigest(),
            ),
        ):
            binding.bind(path)
            self.assertEqual(t.APPROVED_WINDOW, self.window)
        self.entry.assert_not_called()
        self.launch.assert_not_called()

    def test_durable_claim_lookup_and_restart(self):
        self.authorize_fixture()
        store = Mock()
        store.claim.side_effect = [
            dict(
                mode="submit",
                reference=self.claim.reference,
                payer=str(self.claim.payer),
                minor=1000,
            ),
            dict(mode="lookup"),
        ]
        root = self.window.journal_dir
        self.launch.side_effect = subprocess.TimeoutExpired("curl", 10)
        with self.assertRaises(t.ContractError):
            dispatch_once(store, "17", self.claim.reference)
        self.assertEqual(
            dispatch_once(store, "17", self.claim.reference),
            ("lookup", None),
        )
        self.assertEqual(self.launch.call_count, 1)
        self.assertEqual(len(list(root.glob("*.error.json"))), 1)
        store.acknowledge_dispatch.assert_not_called()
        self.launch.side_effect = None
        raw = b'{"status":true,"message":"ok","data":{"domain":"test","status":"reversed"}}'
        self.launch.return_value = subprocess.CompletedProcess(
            [], 0, raw + b"\n200|application/json"
        )
        observed = observe_once("17", self.claim.reference)
        self.assertEqual(
            json.loads(next(root.glob("*.receipt.json")).read_text()), observed
        )
        for _ in range(3):
            observe_once("17", self.claim.reference)
        with self.assertRaisesRegex(t.ContractError, "budget exhausted"):
            observe_once("17", self.claim.reference)
        self.assertEqual(self.launch.call_count, 5)
        self.assertEqual(observed["state"], "reversed")
        self.assertFalse(observed["merchant_matches"])
        self.assertEqual(observed["body_sha256"], sha256(raw).hexdigest())
        store.persist.assert_not_called()
        store.record_adverse.assert_not_called()

    def test_closed_and_bad_policy_before_private_entry(self):
        for w in (
            None,
            replace(self.window, environment="live"),
            replace(self.window, expires=1),
            replace(self.window, starts=int(time.time()) + 300),
            replace(self.window, expires=self.window.starts + 3601),
            replace(self.window, reader_digest=self.window.writer_digest),
            replace(self.window, checkouts=()),
            replace(self.window, integration=""),
        ):
            with (
                patch.object(t, "APPROVED_WINDOW", w),
                self.assertRaises(t.ContractError),
            ):
                t._exchange(t.READ, self.claim)
        self.entry.assert_not_called()
        self.launch.assert_not_called()

    def test_role_reference_minor_binding(self):
        self.authorize_fixture()
        for duty, claim in (
            ("refunds:write", self.claim),
            (t.READ, replace(self.claim, minor=1)),
            (t.WRITE, replace(self.claim, reference="../verify")),
            (t.WRITE, replace(self.claim, payer=uuid4())),
        ):
            with self.assertRaises(t.ContractError):
                t._exchange(duty, claim)
        self.entry.assert_not_called()

    def test_wrong_key_fails_before_launch(self):
        self.authorize_fixture()
        for key in (
            "",
            "sk_live_example",
            "sk_test_example",
            "rk_test_offline_example",
            "rk_test_foo\r\nmore",
            self.keys[t.WRITE],
        ):
            self.entry.side_effect = lambda duty: key
            with self.assertRaises(t.ContractError):
                t._exchange(t.READ, self.claim)
        self.launch.assert_not_called()

    def test_response_and_redaction(self):
        self.authorize_fixture()

        def respond(data, status=200, mime="application/json"):
            raw = json.dumps(dict(status=True, message="ok", data=data)).encode()
            self.launch.return_value = subprocess.CompletedProcess(
                [], 0, raw + f"\n{status}|{mime}".encode()
            )

        data = dict(
            status="success",
            domain="test",
            reference=self.claim.reference,
            id=2**64 - 1,
            currency="ZAR",
            channel="card",
            amount=1000,
            customer={"email": f"{self.claim.payer}@example.invalid"},
            authorization={"authorization_code": "private-marker"},
        )
        respond(data)
        result = t._exchange(t.READ, self.claim)
        self.assertFalse(result.data["merchant_matches"])
        self.assertTrue(result.data["transaction_id_valid"])
        self.assertNotIn("private-marker", str(result.data))
        receipt = t.observation_receipt(self.window, t.READ, self.claim, result)
        self.assertEqual(receipt["evidence_class"], "unattested_observation")
        self.assertFalse(receipt["paid_at_valid"])
        self.assertNotIn(str(self.claim.payer), str(receipt))
        respond(dict(data, integration=17, id=2**64, amount=True))
        result = t._exchange(t.READ, self.claim)
        self.assertTrue(result.data["merchant_matches"])
        self.assertFalse(result.data["amount_matches"])
        self.assertFalse(result.data["transaction_id_valid"])
        for status in (301, 307, 400, 401, 403, 404, 409, 429, 500):
            respond(data, status)
            with self.assertRaisesRegex(t.ContractError, str(status)):
                t._exchange(t.READ, self.claim)
        for changed in (dict(data, domain="live"), dict(data, status="other")):
            respond(changed)
            with self.assertRaises(t.ContractError):
                t._exchange(t.READ, self.claim)
        respond(data, mime="text/html")
        with self.assertRaises(t.ContractError):
            t._exchange(t.READ, self.claim)
        for raw in (b'{"status":true,"status":false}', b"x" * (t.MAX_BODY + 1), b"bad"):
            self.launch.return_value = subprocess.CompletedProcess(
                [], 0, raw + b"\n200|application/json"
            )
            with self.assertRaises(t.ContractError):
                t._exchange(t.READ, self.claim)
        respond(
            dict(
                reference=self.claim.reference,
                access_code="abc",
                authorization_url="https://example.invalid/abc",
            )
        )
        with self.assertRaises(t.ContractError):
            t._exchange(t.WRITE, self.claim)
        self.launch.side_effect = subprocess.TimeoutExpired("curl", 10)
        with self.assertRaises(t.ContractError):
            t._exchange(t.WRITE, self.claim)

    def test_loopback_tls(self):
        self.authorize_fixture()
        openssl = Path("C:/Program Files/Git/usr/bin/openssl.exe")
        with tempfile.TemporaryDirectory() as directory:
            p = Path(directory)
            cert, key = p / "localhost.pem", p / "localhost.key"
            REAL_RUN(
                [
                    str(openssl),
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
                    str(key),
                    "-out",
                    str(cert),
                ],
                check=True,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
            )
            seen = []
            redirect = False
            claim, keys = self.claim, self.keys

            class Peer(BaseHTTPRequestHandler):
                def log_message(self, *args):
                    pass

                def do_POST(self):
                    body = json.loads(
                        self.rfile.read(int(self.headers["Content-Length"]))
                    )
                    seen.append(
                        (
                            self.command,
                            self.path,
                            self.headers.get("Authorization")
                            == "Bearer " + keys[t.WRITE],
                            body == dict(t.checkout_payload(claim), amount="1000"),
                        )
                    )
                    data = dict(
                        reference=claim.reference,
                        access_code="local",
                        authorization_url="https://checkout.paystack.com/local",
                    )
                    body = json.dumps(
                        dict(status=True, message="ok", data=data)
                    ).encode()
                    self.send_response(200)
                    self.send_header("Content-Type", "application/json")
                    self.send_header("Content-Length", str(len(body)))
                    self.end_headers()
                    self.wfile.write(body)

                def do_GET(self):
                    seen.append(
                        (
                            self.command,
                            self.path,
                            self.headers.get("Authorization")
                            == "Bearer " + keys[t.READ],
                            True,
                        )
                    )
                    if not redirect:
                        data = dict(
                            domain="test",
                            status="success",
                            amount=1000,
                            reference=claim.reference,
                            currency="ZAR",
                            integration=17,
                            id=2**63 + 17,
                            channel="card",
                            customer={"email": f"{claim.payer}@example.invalid"},
                            paid_at="2026-12-01T10:00:00Z",
                        )
                        body = json.dumps(
                            dict(status=True, message="verified", data=data)
                        ).encode()
                        self.send_response(200)
                        self.send_header("Content-Type", "application/json")
                        self.send_header("Content-Length", str(len(body)))
                        self.end_headers()
                        self.wfile.write(body)
                        return
                    self.send_response(307)
                    self.send_header("Location", "/forbidden")
                    self.send_header("Content-Length", "0")
                    self.end_headers()

            server = ThreadingHTTPServer(("127.0.0.1", 0), Peer)
            ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
            ctx.load_cert_chain(cert, key)
            server.socket = ctx.wrap_socket(server.socket, server_side=True)
            thread = threading.Thread(target=server.serve_forever)
            thread.start()
            trust = False
            hostname = "localhost"

            def local_only(args, **kwargs):
                args = list(args)
                self.assertEqual(args[1], "--disable")
                self.assertTrue(all(v not in str(args) for v in keys.values()))
                self.assertEqual(kwargs["env"], {"SystemRoot": "C:\\Windows"})
                index = args.index("--url") + 1
                original = args[index]
                self.assertIn(
                    original,
                    [
                        t.HOST + "/transaction/initialize",
                        t.HOST + "/transaction/verify/" + claim.reference,
                    ],
                )
                args[index] = original.replace(
                    t.HOST, f"https://{hostname}:{server.server_port}"
                )
                if trust:
                    args.extend(["--cacert", str(cert)])
                task = REAL_RUN(args, **kwargs)
                if trust and hostname == "localhost":
                    self.assertEqual(task.returncode, 0, "loopback TLS client exit")
                return task

            self.launch.side_effect = local_only
            try:
                with self.assertRaises(t.ContractError):
                    t._exchange(t.WRITE, claim)
                self.assertEqual(seen, [])
                trust = True
                hostname = "127.0.0.1"
                with self.assertRaises(t.ContractError):
                    t._exchange(t.WRITE, claim)
                self.assertEqual(seen, [])
                hostname = "localhost"
                result = t._exchange(t.WRITE, claim)
                self.assertEqual(
                    result.data["authorization_url"],
                    "https://checkout.paystack.com/local",
                )
                self.assertNotIn(
                    "checkout.paystack.com",
                    str(t.observation_receipt(self.window, t.WRITE, claim, result)),
                )
                receipt = observe_once("17", claim.reference)
                self.assertEqual(receipt["state"], "success")
                for name in (
                    "merchant_matches",
                    "reference_matches",
                    "amount_matches",
                    "currency_matches",
                    "payer_matches",
                    "paid_at_valid",
                    "transaction_id_valid",
                    "card_channel",
                ):
                    self.assertTrue(receipt[name], name)
                redirect = True
                with self.assertRaisesRegex(t.ContractError, "307"):
                    t._exchange(t.READ, claim)
                self.assertEqual(
                    seen,
                    [
                        ("POST", "/transaction/initialize", True, True),
                        ("GET", "/transaction/verify/" + claim.reference, True, True),
                        ("GET", "/transaction/verify/" + claim.reference, True, True),
                    ],
                )
            finally:
                server.shutdown()
                server.server_close()
                thread.join()


if __name__ == "__main__":
    unittest.main(verbosity=2)
