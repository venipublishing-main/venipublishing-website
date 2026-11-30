"""Offline transaction adapter. This module has no socket, HTTP client or credential loader."""

from dataclasses import dataclass, field
from datetime import datetime
import hashlib
import hmac
import json
import re
import time
from typing import Callable, Protocol
from uuid import UUID
from .contracts import (
    AdverseObservation,
    Checkout,
    ContractError,
    PendingLookup,
    Observation,
    require,
)

ENVIRONMENT = "provider_test"
HOST = "https://api.paystack.co"
MAX_BODY = 64 * 1024
MAX_MINOR = 10**12
REFERENCE = r"veni-[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}"
PENDING = {
    "abandoned",
    "failed",
    "pending",
    "ongoing",
    "processing",
    "queued",
    "reversed",
    "timeout",
}


def matches(pattern, value):
    return isinstance(value, str) and re.fullmatch(pattern, value, re.ASCII) is not None


def decimal_id(value):
    result = reported_id(value)
    require(result is not None, "invalid external identity")
    return result


def amount(value):
    require(type(value) is int and 0 < value <= MAX_MINOR, "invalid minor units")
    return value


def reported_id(value):
    if type(value) in (str, int) and matches(r"[1-9][0-9]{0,38}", str(value)):
        return str(value)
    return None


def reported_payer(customer):
    email = customer.get("email") if isinstance(customer, dict) else None
    if matches(r"[0-9a-f]{8}(-[0-9a-f]{4}){3}-[0-9a-f]{12}@example\.invalid", email):
        return UUID(email.split("@")[0])
    return None


def decode(raw):
    require(type(raw) is bytes and 0 < len(raw) <= MAX_BODY, "invalid message size")

    def pairs(items):
        result = {}
        for key, value in items:
            require(key not in result, "duplicate JSON field")
            result[key] = value
        return result

    def invalid(_):
        raise ContractError("invalid JSON number")

    try:
        obj = json.loads(raw.decode("utf-8"), object_pairs_hook=pairs, parse_constant=invalid)
    except (UnicodeError, ValueError, RecursionError):
        raise ContractError("invalid provider JSON") from None
    require(type(obj) is dict, "expected object")
    return obj


@dataclass(frozen=True)
class Grant:
    integration: str
    scope: str
    expires: int
    value: str = field(repr=False)
    environment: str = ENVIRONMENT

    def validate(self, integration, scope, now):
        require(
            self.integration == integration
            and self.environment == ENVIRONMENT
            and self.scope == scope
            and type(self.expires) is int
            and self.expires > now
            and matches(r"rk_test_offline_[a-f0-9]{32,64}", self.value),
            "invalid restricted fixture credential",
        )


@dataclass(frozen=True)
class WireRequest:
    method: str
    url: str
    bearer: str = field(repr=False)
    body: bytes | None = field(repr=False)
    verify_tls: bool = True
    follow_redirects: bool = False
    timeout_seconds: int = 3
    max_response_bytes: int = MAX_BODY


@dataclass(frozen=True)
class Reply:
    status: int
    body: bytes = field(repr=False)


class OfflinePeer(Protocol):
    def exchange(self, request: WireRequest) -> Reply: ...


def checkout_payload(checkout):
    require(
        matches(REFERENCE, checkout.reference) and isinstance(checkout.payer, UUID),
        "invalid checkout binding",
    )
    return dict(
        reference=checkout.reference,
        amount=amount(checkout.minor),
        currency="ZAR",
        email=f"{checkout.payer}@example.invalid",
        channels=["card"],
    )


class PaystackOffline:
    def __init__(
        self,
        integration: str,
        grant: Grant,
        peer: OfflinePeer,
        clock: Callable[[], float] = time.time,
    ):
        self.integration = decimal_id(integration)
        self.grant, self.peer, self.clock = grant, peer, clock

    def _request(self, method, path, body=None):
        write = method == "POST" and path == "/transaction/initialize"
        read = (
            method == "GET" and matches(r"/transaction/verify/" + REFERENCE, path) and body is None
        )
        require(write or read, "unapproved operation")
        if write:
            data = decode(body)
            email = data.get("email")
            require(matches(r"[0-9a-f-]{36}@example\.invalid", email), "invalid checkout fields")
            try:
                payer = UUID(email.split("@")[0])
            except ValueError:
                raise ContractError("invalid checkout payer") from None
            expected = checkout_payload(Checkout(data.get("reference"), payer, data.get("amount")))
            require(data == expected, "unapproved checkout fields")
        require(isinstance(self.grant, Grant), "missing restricted credential")
        self.grant.validate(
            self.integration, "transactions:write" if write else "transactions:read", self.clock()
        )
        request = WireRequest(method, HOST + path, self.grant.value, body)
        try:
            reply = self.peer.exchange(request)
        except (OSError, TimeoutError):
            return None
        except Exception:
            raise ContractError("offline exchange failed") from None
        require(
            isinstance(reply, Reply)
            and type(reply.status) is int
            and type(reply.body) is bytes
            and len(reply.body) <= MAX_BODY,
            "invalid transport reply",
        )
        if reply.status in (404, 409, 408, 429) or 500 <= reply.status <= 599:
            return None
        require(reply.status == 200, "provider request rejected")
        envelope = decode(reply.body)
        require(
            envelope.get("status") is True
            and type(envelope.get("data")) is dict
            and type(envelope.get("message")) is str,
            "invalid success envelope",
        )
        return envelope["data"], hashlib.sha256(reply.body).hexdigest()

    def initialize(self, checkout):
        payload = checkout_payload(checkout)
        result = self._request("POST", "/transaction/initialize", json.dumps(payload).encode())
        if result is None:
            return None
        data, _ = result
        code = data.get("access_code")
        require(
            data.get("reference") == checkout.reference
            and matches(r"[A-Za-z0-9_-]{1,128}", code)
            and data.get("authorization_url") == "https://checkout.paystack.com/" + code,
            "invalid checkout reply",
        )
        return data["authorization_url"]

    def verify(self, reference):
        require(matches(REFERENCE, reference), "invalid lookup reference")
        result = self._request("GET", "/transaction/verify/" + reference)
        if result is None:
            return PendingLookup(reference, "unresolved", "no_authoritative_result")
        data, digest = result
        if data.get("status") == "reversed":
            minor = data.get("amount")
            return AdverseObservation(
                self.integration,
                reference,
                digest,
                reported_id(data.get("integration")),
                data["domain"] if data.get("domain") in ("test", "live") else None,
                data["reference"] if matches(REFERENCE, data.get("reference")) else None,
                reported_id(data.get("id")),
                reported_payer(data.get("customer")),
                minor if type(minor) is int and 0 < minor <= MAX_MINOR else None,
                data["currency"] if matches(r"[A-Z]{3}", data.get("currency")) else None,
            )
        require(
            data.get("domain") == "test"
            and decimal_id(data.get("integration")) == self.integration
            and data.get("reference") == reference
            and data.get("currency") == "ZAR",
            "wrong verification scope",
        )
        state = data.get("status")
        require(
            isinstance(state, str) and (state in PENDING or state == "success"),
            "unknown transaction state",
        )
        if state != "success":
            if state in {"pending", "ongoing", "processing", "queued"}:
                outcome = "provider_pending"
            else:
                outcome = "unresolved"
            return PendingLookup(reference, outcome, state, digest)
        tx = decimal_id(data.get("id"))
        minor = amount(data.get("amount"))
        customer = data.get("customer")
        require(
            type(customer) is dict and type(customer.get("email")) is str,
            "missing customer evidence",
        )
        payer = reported_payer(customer)
        paid = data.get("paid_at")
        require(
            matches(r"\d{4}-\d\d-\d\dT\d\d:\d\d:\d\d(?:\.\d{1,6})?Z", paid), "invalid payment time"
        )
        try:
            datetime.fromisoformat(paid)
        except ValueError:
            raise ContractError("invalid payment time") from None
        return Observation(self.integration, reference, tx, minor, payer, digest, paid)


@dataclass(frozen=True)
class SigningKey:
    integration: str
    kid: str
    value: bytes = field(repr=False)
    valid_from: int
    expires: int


class Webhook:
    def __init__(self, integration, keys, commit_inbox, clock=time.time):
        self.integration = decimal_id(integration)
        require(
            isinstance(keys, (list, tuple))
            and 1 <= len(keys) <= 4
            and all(isinstance(k, SigningKey) and isinstance(k.kid, str) for k in keys),
            "invalid signing key set",
        )
        self.keys = {k.kid: k for k in keys}
        require(
            0 < len(self.keys) == len(keys) <= 4
            and all(
                k.integration == self.integration
                and matches(r"whk_[a-zA-Z0-9]{1,64}", k.kid)
                and type(k.value) is bytes
                and re.fullmatch(rb"whsec_offline_[a-f0-9]{32,64}", k.value)
                and type(k.valid_from) is int
                and type(k.expires) is int
                and k.valid_from < k.expires
                for k in keys
            ),
            "invalid offline signing configuration",
        )
        self.commit_inbox, self.clock = commit_inbox, clock

    def accept(self, headers, raw):
        require(type(raw) is bytes and 0 < len(raw) <= MAX_BODY, "invalid webhook size")
        require(
            isinstance(headers, (list, tuple))
            and len(headers) <= 64
            and all(
                isinstance(pair, (list, tuple))
                and len(pair) == 2
                and isinstance(pair[0], str)
                and 0 < len(pair[0]) <= 128
                and isinstance(pair[1], str)
                and len(pair[1]) <= 4096
                for pair in headers
            ),
            "invalid webhook headers",
        )
        values = [v for k, v in headers if k.lower() == "paystack-signature"]
        require(
            len(values) == 1 and isinstance(values[0], str) and len(values[0]) <= 2048,
            "invalid signature header",
        )
        stamps, macs = [], {}
        for part in values[0].split(","):
            key, sep, value = part.strip().partition("=")
            require(sep and key and value, "malformed signature field")
            if key == "t":
                stamps.append(value)
            elif key == "v1":
                kid, _, sig = value.partition(":")
                require(
                    matches(r"whk_[A-Za-z0-9]{1,64}", kid)
                    and kid not in macs
                    and matches(r"[a-f0-9]{128}", sig),
                    "malformed v1",
                )
                macs[kid] = sig
        now = int(self.clock())
        require(
            len(stamps) == 1
            and matches(r"[1-9][0-9]{0,11}", stamps[0])
            and abs(now - int(stamps[0])) <= 300
            and 1 <= len(macs) <= 4,
            "invalid signature time or count",
        )
        signed = stamps[0].encode("ascii") + b"." + raw
        for kid, signature in macs.items():
            key = self.keys.get(kid)
            if (
                key
                and key.valid_from <= now < key.expires
                and key.valid_from <= int(stamps[0]) < key.expires
                and hmac.compare_digest(hmac.digest(key.value, signed, "sha512").hex(), signature)
            ):
                break
        else:
            raise ContractError("unauthenticated notification")
        event = decode(raw)
        data = event.get("data")
        require(
            event.get("event") == "charge.success"
            and type(data) is dict
            and data.get("domain") == "test"
            and matches(REFERENCE, data.get("reference")),
            "unsupported notification",
        )
        if "integration" in data:
            require(decimal_id(data["integration"]) == self.integration, "wrong integration")
        self.commit_inbox(
            self.integration,
            data["reference"],
            hashlib.sha256(raw).hexdigest(),
            kid,
            int(stamps[0]),
        )
        return 200


def provision_offline(
    integration, writer, reader, signing_keys, peer, commit_inbox, clock=time.time
):
    """Provision once, then hand each worker only its own capability and private DB connection."""
    integration = decimal_id(integration)
    for grant, scope in ((writer, "transactions:write"), (reader, "transactions:read")):
        require(isinstance(grant, Grant), "missing restricted credential")
        grant.validate(integration, scope, clock())
    require(
        not hmac.compare_digest(writer.value, reader.value),
        "restricted credentials must be distinct",
    )
    ingress = Webhook(integration, signing_keys, commit_inbox, clock)
    return (
        PaystackOffline(integration, writer, peer, clock),
        PaystackOffline(integration, reader, peer, clock),
        ingress,
    )


def refund_observation(reservation, data):
    """Describe a simulated status. This observation never posts or releases a reservation."""
    ref = data.get("refund_reference")
    require(
        matches(r"[A-Za-z0-9-]{8,64}", ref)
        and ref.lower() == reservation["reference"]
        and decimal_id(data.get("transaction")) == reservation["transaction"]
        and data.get("domain") == "test"
        and decimal_id(data.get("integration")) == reservation["integration"]
        and data.get("currency") == "ZAR"
        and amount(data.get("amount")) == reservation["minor"],
        "refund binding mismatch",
    )
    state = data.get("status")
    require(
        isinstance(state, str)
        and state in {"pending", "processing", "needs-attention", "failed", "processed"},
        "unknown refund status",
    )
    if state == "processed":
        return "provider_processed_review"
    if state == "failed":
        return "definitive_evidence_review"
    return "reserved"
