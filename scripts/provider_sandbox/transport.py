"""Local operator transport candidate. C3.2A ships without an executable release window."""

from dataclasses import dataclass, field
from contextvars import ContextVar
from datetime import datetime, timezone
import getpass
import hashlib
import hmac
import json
from pathlib import Path
import re
import subprocess
import sys
import warnings
from uuid import UUID

from . import private_input
from scripts.provider_test.contracts import Checkout, ContractError, require
from scripts.provider_test.paystack import (
    HOST,
    MAX_BODY,
    checkout_payload,
    decode,
    matches,
)

CURL = Path("C:/Windows/System32/curl.exe")
CURL_SHA256 = "3345339164cf384eff527b6c3160fea8d849a4231ec6ca80513e3a739e505168"
READ = "transactions:read"
WRITE = "transactions:write"
STANDARD = "standard_test_exception"
RESTRICTED = "restricted_pair"
# Only the durable standard-key launcher binds one exact operation in this context.
_active_call = ContextVar("sandbox_call", default=None)


class UncertainExchange(ContractError):
    """The operator can reconcile only the previously reserved reference."""


STATES = (
    "success",
    "pending",
    "ongoing",
    "processing",
    "queued",
    "abandoned",
    "failed",
    "reversed",
)


@dataclass(frozen=True)
class Window:
    """Private operator manifest. Only fingerprints and synthetic durable claims."""

    run_id: UUID
    journal_dir: Path = field(repr=False)
    environment: str
    integration: str
    starts: int
    expires: int
    writer_digest: str = field(repr=False)
    reader_digest: str = field(repr=False)
    checkouts: tuple[Checkout, ...] = field(repr=False)
    credential_policy: str = RESTRICTED
    sealed_manifest: str | None = field(default=None, compare=False, repr=False)
    authority: object | None = field(default=None, repr=False)


# The private launcher binds the approved manifest for one process invocation.
APPROVED_WINDOW: Window | None = None


@dataclass(frozen=True)
class Exchange:
    http_status: int
    digest: str
    data: dict = field(repr=False)


def observation_receipt(window, duty, checkout, response):
    """Review-only, allowlisted output. Genuine provenance needs separate operator attestation."""
    require(
        duty in (READ, WRITE)
        and checkout in window.checkouts
        and response.http_status == 200
        and matches(r"[a-f0-9]{64}", response.digest),
        "invalid receipt binding",
    )
    receipt = {
        "protocol": "paystack_za_test_https_v1",
        "evidence_class": "unattested_observation",
        "run": str(window.run_id),
        "observed_utc": datetime.now(timezone.utc).isoformat(),
        "operation": "verify" if duty == READ else "initialize",
        "reference_digest": hashlib.sha256(
            checkout.reference.encode("ascii")
        ).hexdigest(),
        "http_status": response.http_status,
        "body_sha256": response.digest,
    }
    if duty == READ:
        state = response.data.get("state")
        require(state in STATES, "unknown receipt state")
        receipt["state"] = state
        for name in (
            "reference_matches",
            "merchant_reported",
            "merchant_matches",
            "payer_matches",
            "amount_matches",
            "currency_matches",
            "transaction_id_valid",
            "card_channel",
            "paid_at_valid",
        ):
            value = response.data.get(name)
            require(type(value) is bool, "invalid receipt projection")
            receipt[name] = value
        tx_digest = response.data.get("transaction_digest")
        require(
            tx_digest is None or matches(r"[a-f0-9]{64}", tx_digest),
            "invalid identity digest",
        )
        receipt["transaction_digest"] = tx_digest
    return receipt


def key_matches(w, duty, key):
    pattern = (
        r"sk_test_[A-Za-z0-9]{16,256}"
        if w.credential_policy == STANDARD
        else r"rk_test_[A-Za-z0-9_-]{1,256}"
    )
    expected = w.reader_digest if duty == READ else w.writer_digest
    return (
        matches(pattern, key)
        and not key.startswith(("rk_test_offline_", "sk_test_offline_"))
        and hmac.compare_digest(hashlib.sha256(key.encode()).hexdigest(), expected)
    )


def private_entry(duty):
    w = APPROVED_WINDOW
    if w is not None and w.credential_policy == STANDARD:
        title = (
            "2 of 2  ·  Paystack Test Secret Key"
            if duty == WRITE
            else "Verify checkout  ·  Paystack Test Secret Key"
        )
        error = ""
        while True:
            require(not stopped(w), "operator stop")
            key = private_input.prompt(
                title,
                "Use the full standard Test Secret Key from the approved Paystack "
                "vault entry, including sk_test_. This box checks it locally.",
                error,
            )
            if key_matches(w, duty, key):
                return key
            error = "That value does not match the approved test key. Paste the full key again."
            del key
    require(sys.stdin.isatty() and sys.stderr.isatty(), "private terminal required")
    with warnings.catch_warnings():
        warnings.simplefilter("error", getpass.GetPassWarning)
        return getpass.getpass(f"Private Paystack TEST {duty} key: ")


def validate_claim(duty, checkout, *, check_clock=True):
    w = APPROVED_WINDOW
    now = int(datetime.now(timezone.utc).timestamp())
    require(
        w is not None
        and isinstance(w.run_id, UUID)
        and w.environment == "paystack_za_test"
        and type(w.starts) is int
        and type(w.expires) is int
        and w.starts < w.expires <= w.starts + 3600
        and (not check_clock or w.starts <= now < w.expires),
        "external sandbox window closed",
    )
    require(
        matches(r"[1-9][0-9]{0,38}", w.integration)
        and matches(r"[a-f0-9]{64}", w.writer_digest)
        and matches(r"[a-f0-9]{64}", w.reader_digest)
        and (
            (w.credential_policy == RESTRICTED and w.writer_digest != w.reader_digest)
            or (
                w.credential_policy == STANDARD
                and w.writer_digest == w.reader_digest
                and len(w.checkouts) == (2 if w.authority else 3)
            )
        ),
        "invalid key bindings",
    )
    require(
        duty in (READ, WRITE)
        and type(checkout) is Checkout
        and 1 <= len(w.checkouts) <= 3
        and checkout in w.checkouts
        and len({c.reference for c in w.checkouts}) == len(w.checkouts),
        "operation outside approved claims",
    )
    payload = checkout_payload(checkout)
    require(checkout.minor == 1000, "sandbox case amount differs")
    require(
        CURL.is_file() and hashlib.sha256(CURL.read_bytes()).hexdigest() == CURL_SHA256,
        "review local TLS binary",
    )
    return w, payload


def stopped(w):
    return (w.journal_dir / "STOP").exists() or bool(w.authority and (w.authority.directory / "STOP").exists())


# Only these public diagnostic literals may cross the provider response boundary.
_ERROR_CODES = frozenset({
    "missing_params", "invalid_params", "invalid_email", "invalid_amount",
    "invalid_key", "duplicate_reference", "currency_not_supported",
})
_ERROR_TYPES = frozenset({"validation_error", "api_error", "processor_error"})
_ERROR_MESSAGES = {
    "invalid email address passed": "Invalid email address",
    "email address is required": "Email address required",
    "email is not allowed to be empty": "Email address required",
    "invalid amount sent": "Invalid amount",
    "you must specify a valid amount": "Invalid amount",
    "currency not supported by merchant": "Unsupported merchant currency",
    "invalid merchant selected": "Invalid merchant",
    "integration has been deactivated": "Integration deactivated",
    "duplicate transaction reference": "Duplicate reference",
    "invalid character in transaction reference": "Invalid reference characters",
    "transaction reference not found": "Reference not found",
}


def safe_error_detail(body, mime):
    detail = {}
    if mime.split(b";", 1)[0].strip().lower() != b"application/json" or len(body) > 8192:
        return detail
    try:
        envelope = decode(body)
    except ContractError:
        return detail
    if envelope.get("status") is not False:
        return detail
    for field, allowed in (("code", _ERROR_CODES), ("type", _ERROR_TYPES)):
        value = envelope.get(field)
        if type(value) is str and value in allowed:
            detail[field] = value
    message = envelope.get("message")
    if type(message) is str:
        # Never retain values appended to a message, arbitrary strings, meta or data.
        text = _ERROR_MESSAGES.get(message.strip().lower().rstrip("."))
        detail["message"] = text if text else "[redacted]"
    return detail


def _exchange(duty, checkout, *, key=None):
    w, payload = validate_claim(duty, checkout)
    standard = w.credential_policy == STANDARD
    if standard:
        require(_active_call.get() == (w, duty, checkout), "durable launcher required")
    if standard:
        require(not stopped(w), "operator stop")
    if not standard:
        key = private_entry(duty)
    require(key_matches(w, duty, key), "test credential binding differs")
    # Fixed HTTPS origin, no proxy, curlrc, user-provided URLs, redirects or retry.
    # Schannel uses Windows certificate/hostname validation. Start with a clean
    # child environment so inherited proxy, trust overrides and TLS key logs are absent.
    method = "POST" if duty == WRITE else "GET"
    path = (
        "/transaction/initialize"
        if duty == WRITE
        else "/transaction/verify/" + checkout.reference
    )
    args = [
        str(CURL),
        "--disable",
        "--silent",
        "--proto",
        "=https",
        "--tlsv1.2",
        "--http1.1",
        "--noproxy",
        "*",
        "--max-redirs",
        "0",
        "--retry",
        "0",
        "--connect-timeout",
        "3",
        "--max-time",
        "8",
        "--max-filesize",
        str(MAX_BODY),
        "--request",
        method,
        "--url",
        HOST + path,
        "--write-out",
        r"\n%{http_code}|%{content_type}",
        "--config",
        "-",
    ]
    # Bearer and body enter curl only on its private stdin. Fixed JSON fields,
    # UUID-derived email and ASCII-only restricted key exclude config directives.
    config = 'header = "Authorization: Bearer ' + key + '"\n'
    if duty == WRITE:
        payload["amount"] = str(checkout.minor)
        config += 'header = "Content-Type: application/json"\n'
        config += (
            "data-raw = "
            + json.dumps(json.dumps(payload, separators=(",", ":")))
            + "\n"
        )
    require(
        w.starts <= int(datetime.now(timezone.utc).timestamp()) < w.expires,
        "window expired",
    )
    if standard:
        require(not stopped(w), "operator stop")
    try:
        result = subprocess.run(
            args,
            input=config.encode("ascii"),
            stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL,
            env={"SystemRoot": "C:\\Windows"},
            timeout=10,
            check=False,
        )
    except subprocess.TimeoutExpired:
        raise UncertainExchange("timeout; reconcile original reference") from None
    except OSError:
        raise ContractError(
            "transport unavailable; reconcile original reference"
        ) from None
    if result.returncode == 28:
        raise UncertainExchange("timeout; reconcile original reference")
    require(result.returncode == 0, "transport uncertain; reconcile original reference")
    body, sep, trailer = result.stdout.rpartition(b"\n")
    require(sep and len(body) <= MAX_BODY, "invalid response framing")
    status, sep, mime = trailer.partition(b"|")
    require(sep and re.fullmatch(rb"[1-5][0-9]{2}", status), "invalid response status")
    if status != b"200":
        if duty == READ and status == b"404":
            error = UncertainExchange("provider HTTP 404; original reference unresolved")
        else:
            error = ContractError(f"provider HTTP {status.decode()}; reconcile original reference")
        if status.startswith((b"4", b"5")):
            error.provider_detail = safe_error_detail(body, mime)
        raise error
    require(
        mime.split(b";", 1)[0].strip().lower() == b"application/json",
        "unexpected media type",
    )
    envelope = decode(body)
    require(
        envelope.get("status") is True
        and type(envelope.get("message")) is str
        and type(envelope.get("data")) is dict,
        "invalid provider envelope",
    )
    data = envelope["data"]
    if duty == WRITE:
        code = data.get("access_code")
        require(
            matches(r"[A-Za-z0-9_-]{1,128}", code)
            and data.get("reference") == checkout.reference
            and data.get("authorization_url")
            == "https://checkout.paystack.com/" + code,
            "checkout binding differs",
        )
        data = {"authorization_url": data["authorization_url"]}
    else:
        # Never return raw authorization instruments, customer contact data or logs.
        # This is observation-only. Missing merchant proof cannot authorize posting.
        require(data.get("domain") == "test", "provider environment differs")
        state = data.get("status")
        require(state in STATES, "unknown provider status")
        customer = data.get("customer")
        tx = data.get("id")
        valid_id = (
            type(tx) in (str, int)
            and matches(r"[1-9][0-9]{0,19}", str(tx))
            and int(tx) < 2**64
        )
        paid = data.get("paid_at")
        valid_time = matches(
            r"[0-9]{4}-[0-9]{2}-[0-9]{2}T[0-9]{2}:[0-9]{2}:[0-9]{2}(?:\.[0-9]{1,6})?Z",
            paid,
        )
        if valid_time:
            try:
                datetime.fromisoformat(paid)
            except ValueError:
                valid_time = False
        data = {
            "state": state,
            "reference_matches": data.get("reference") == checkout.reference,
            "merchant_reported": data.get("integration") is not None,
            "merchant_matches": type(data.get("integration")) in (int, str)
            and str(data["integration"]) == w.integration,
            "payer_matches": isinstance(customer, dict)
            and customer.get("email") == payload["email"],
            "amount_matches": type(data.get("amount")) is int
            and data["amount"] == checkout.minor,
            "currency_matches": data.get("currency") == "ZAR",
            "transaction_id_valid": bool(valid_id),
            "card_channel": data.get("channel") == "card",
            "paid_at_valid": valid_time,
            "transaction_digest": hashlib.sha256(
                f"{w.run_id}/{w.integration}/{tx}".encode("ascii")
            ).hexdigest()
            if valid_id
            else None,
        }
    return Exchange(200, hashlib.sha256(body).hexdigest(), data)
