"""Local-only protocol vectors. Running this process forbids socket construction."""

import hmac
import json
import secrets
import sys
from dataclasses import replace
from pathlib import Path
from uuid import uuid4
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
from scripts.provider_test.paystack import (
    Checkout,
    ContractError,
    Grant,
    HOST,
    MAX_BODY,
    MAX_MINOR,
    PENDING,
    PaystackOffline,
    Reply,
    SigningKey,
    Webhook,
    provision_offline,
)
from scripts.provider_test.paystack import refund_observation, checkout_payload


class Stub:
    reply = None

    def exchange(self, req):
        assert (
            req.url.startswith(HOST + "/transaction/")
            and req.verify_tls
            and not req.follow_redirects
        )
        assert req.bearer not in repr(req) and req.max_response_bytes == MAX_BODY
        return self.reply


now = 1800000000


def key():
    return "rk_test_offline_" + secrets.token_hex(16)


def refused(label, fn):
    try:
        fn()
    except ContractError as e:
        assert all(secret not in str(e) for secret in secrets_used)
    else:
        raise AssertionError(label)
    checks.append(label)


checks = []
peer = Stub()
w, r = (
    Grant("31", "transactions:write", now + 1, key()),
    Grant("31", "transactions:read", now + 1, key()),
)
secrets_used = [w.value, r.value]
send, verify = [PaystackOffline("31", g, peer, lambda: now) for g in (w, r)]
c = Checkout("veni-" + str(uuid4()), uuid4(), 50000)


def reply(d):
    return Reply(200, json.dumps(dict(status=True, message="fixture", data=d)).encode())


def run():
    # Independent Node crypto SHA-512 vector. Preserve the space before "data".
    fixed_raw = b'{"event":"charge.success", "data":{"domain":"test","integration":31,"reference":"veni-00000000-0000-4000-8000-000000000031"}}'
    fixed_mac = (
        "2f67fd0f33acf10f45d6f0b2b510ff270b350eac8f6c03a73662577762069c75"
        "b0313d500d45eb903379632832db63f25d49ac074b0a4688b4f9f8741a6529d3"
    )
    fixed_hook = Webhook(
        "31",
        [SigningKey("31", "whk_vector", b"whsec_offline_" + b"00" * 16, 0, now + 1)],
        lambda *a: None,
        lambda: now,
    )
    assert (
        fixed_hook.accept(
            [("Paystack-Signature", "t=1800000000,v1=whk_vector:" + fixed_mac)], fixed_raw
        )
        == 200
    )
    peer.reply = reply(
        dict(
            reference=c.reference,
            access_code="abc",
            authorization_url="https://checkout.paystack.com/abc",
        )
    )
    assert send.initialize(c) == "https://checkout.paystack.com/abc"
    for name, g in dict(
        missing=None,
        live=replace(w, environment="live"),
        other=replace(w, integration="32"),
        master=replace(w, value="not-a-restricted-key"),
        expired=replace(w, expires=now),
        wrong_duty=r,
    ).items():
        refused(name, lambda: PaystackOffline("31", g, peer, lambda: now).initialize(c))
    for method, path in [
        ("POST", "/refund"),
        ("POST", "http://api.paystack.co/transaction/initialize"),
        ("GET", "/transaction/verify/../x"),
    ]:
        refused("endpoint " + method + path, lambda: send._request(method, path))
    for field, v in [
        ("amount", True),
        ("currency", "USD"),
        ("channels", ["debit_order"]),
        ("subaccount", "x"),
        ("email", "synthetic@example.com"),
    ]:
        refused(
            "request " + field,
            lambda: send._request(
                "POST",
                "/transaction/initialize",
                json.dumps(dict(checkout_payload(c), **{field: v})).encode(),
            ),
        )
    for url in [
        "http://checkout.paystack.com/abc",
        "https://checkout.paystack.com.evil.invalid/abc",
        "https://checkout.paystack.com/abc?next=other",
    ]:
        peer.reply = reply(dict(reference=c.reference, access_code="abc", authorization_url=url))
        refused("redirect", lambda: send.initialize(c))
    data = dict(
        reference=c.reference,
        status="success",
        id=9007199254740993,
        amount=50000,
        domain="test",
        currency="ZAR",
        integration=31,
        customer={"email": checkout_payload(c)["email"]},
        paid_at="2026-01-10T10:22:00Z",
    )
    peer.reply = reply(data)
    assert verify.verify(c.reference).transaction == "9007199254740993"
    for field, v in [
        ("id", 1.0),
        ("id", "01"),
        ("id", 10**39),
        ("reference", "other"),
        ("domain", "live"),
        ("currency", "GBP"),
        ("amount", 0),
        ("amount", True),
        ("amount", MAX_MINOR + 1),
        ("integration", 32),
        ("customer", None),
        ("paid_at", "2026-13-99T12:00:00Z"),
        ("status", "unknown"),
    ]:
        peer.reply = reply(dict(data, **{field: v}))
        refused("evidence " + field, lambda: verify.verify(c.reference))
    for state in sorted(PENDING):
        peer.reply = reply(dict(data, status=state))
        if state == "reversed":
            adverse = verify.verify(c.reference)
            assert (adverse.transaction, adverse.minor, adverse.payer) == (
                str(data["id"]),
                data["amount"],
                c.payer,
            )
            continue
        assert verify.verify(c.reference).state == (
            "provider_pending"
            if state in {"pending", "ongoing", "processing", "queued"}
            else "unresolved"
        )
    for status in (404, 409, 408, 429, 503):
        peer.reply = Reply(status, b"")
        assert send.initialize(c) is None
    for invalid in (
        b'{"status":true,"status":false}',
        b'{"status":false,"message":"x","data":{}}',
        bytes([255]),
        bytes(MAX_BODY + 1),
    ):
        peer.reply = Reply(200, invalid)
        refused("envelope", lambda: verify.verify(c.reference))
    raw = json.dumps(
        dict(
            event="charge.success", data=dict(domain="test", integration=31, reference=c.reference)
        )
    ).encode()
    keys = [
        SigningKey(
            "31",
            "whk_" + i,
            ("whsec_offline_" + secrets.token_hex(16)).encode(),
            now - 500,
            now + 100,
        )
        for i in ("current", "next")
    ]
    refused(
        "shared read/write key",
        lambda: provision_offline(
            "31", w, replace(r, value=w.value), keys, peer, lambda *a: None, lambda: now
        ),
    )
    refused(
        "foreign signing configuration", lambda: Webhook(32, keys, lambda *a: None, lambda: now)
    )
    inbox = set()
    hook = Webhook(31, keys, lambda m, r, d, k, t: inbox.add((m, r, d)), lambda: now)

    def sign(k, t, body):
        return (
            "v1="
            + k.kid
            + ":"
            + hmac.digest(k.value, str(t).encode() + b"." + body, "sha512").hex()
        )

    def header(t, body, ks=keys):
        return [("Paystack-Signature", ",".join(["t=" + str(t), *[sign(k, t, body) for k in ks]]))]

    for n, ks in [(now, keys), (now + 1, keys[1:]), (now - 300, keys[:1])]:
        assert hook.accept(header(n, raw, ks), raw) == 200
    assert len(inbox) == 1
    hs = header(now, raw)
    for name, headers, body in [
        ("missing", [], raw),
        ("legacy", [("X-Paystack-Signature", hs[0][1])], raw),
        ("old", header(now - 301, raw), raw),
        ("future", header(now + 301, raw), raw),
        ("tamper", hs, raw + b" "),
        ("duplicate header", hs + hs, raw),
        ("duplicate t", [(hs[0][0], hs[0][1] + ",t=" + str(now))], raw),
        ("duplicate kid", [(hs[0][0], hs[0][1] + "," + sign(keys[0], now, raw))], raw),
        ("unsigned", [("Paystack-Signature", "t=" + str(now))], raw),
        ("large", hs, bytes(MAX_BODY + 1)),
        ("malformed", header(now, b'{"x":1,"x":2}'), b'{"x":1,"x":2}'),
    ]:
        refused("signature " + name, lambda: hook.accept(headers, body))
    refused(
        "expired signing key",
        lambda: Webhook(31, [replace(keys[0], expires=now)], lambda *a: None, lambda: now).accept(
            header(now, raw, keys[:1]), raw
        ),
    )
    for label, payload in [
        ("live notification", dict(domain="live", integration=31, reference=c.reference)),
        ("foreign integration", dict(domain="test", integration=32, reference=c.reference)),
        ("invalid wakeup reference", dict(domain="test", integration=31, reference="../")),
    ]:
        body = json.dumps({"event": "charge.success", "data": payload}).encode()
        refused(label, lambda: hook.accept(header(now, body), body))
    forged = replace(keys[0], value=("whsec_offline_" + secrets.token_hex(24)).encode())
    refused("forged authenticated payload", lambda: hook.accept(header(now, raw, [forged]), raw))
    renamed = replace(keys[0], kid="whk_unprovisioned")
    refused("unprovisioned key id", lambda: hook.accept(header(now, raw, [renamed]), raw))
    refused(
        "pre-rotation signing time",
        lambda: Webhook(
            "31", [replace(keys[0], valid_from=now)], lambda *a: None, lambda: now
        ).accept(header(now - 1, raw, keys[:1]), raw),
    )
    refused("missing signing secret", lambda: Webhook(31, None, lambda *a: None, lambda: now))
    refused("invalid header field", lambda: hook.accept([(None, "value"), *hs], raw))
    refused("excessive headers", lambda: hook.accept([("X-Fixture", "")] * 64 + hs, raw))
    for http_status in (301, 302, 403):
        peer.reply = Reply(http_status, b"")
        refused("unexpected HTTP status " + str(http_status), lambda: verify.verify(c.reference))
    failed = Webhook(31, keys, lambda *a: (_ for _ in ()).throw(OSError()), lambda: now)
    try:
        failed.accept(hs, raw)
    except OSError:
        pass
    else:
        raise AssertionError("undurable acknowledgement")
    expected = dict(
        reference="refund-" + str(uuid4()), transaction="9123", integration="31", minor=200
    )
    d = dict(
        refund_reference=expected["reference"].upper(),
        transaction=9123,
        integration=31,
        domain="test",
        amount=200,
        currency="ZAR",
    )
    for state, outcome in [
        ("processing", "reserved"),
        ("needs-attention", "reserved"),
        ("pending", "reserved"),
        ("processed", "provider_processed_review"),
        ("failed", "definitive_evidence_review"),
    ]:
        assert refund_observation(expected, dict(d, status=state)) == outcome
    for field, v in [
        ("amount", 201),
        ("domain", "live"),
        ("transaction", 9124),
        ("refund_reference", "other-ref"),
        ("status", "unknown"),
    ]:
        refused("refund " + field, lambda: refund_observation(expected, dict(d, **{field: v})))


with patch("socket.socket", side_effect=AssertionError("external transport forbidden")) as sockets:
    run()
    assert sockets.call_count == 0
print(
    json.dumps(
        dict(
            result="PASS",
            denials=len(checks),
            checks=checks,
            socket_calls=0,
            independent_node_mac_vector=True,
            rotation=True,
            refund_states=5,
            lossless_id="9007199254740993",
        )
    )
)
