"""Use the accepted committed-claim dispatcher. External verification is observation-only."""

from dataclasses import dataclass, field
from datetime import datetime, timezone
import hashlib
import json
import os

from scripts.provider_test.contracts import require
from scripts.provider_test.worker import dispatch
from . import transport


def _write_new(path, record):
    with path.open("x", encoding="utf-8") as file:
        json.dump(record, file, sort_keys=True)
        file.flush()
        os.fsync(file.fileno())


def _capture(duty, checkout, key):
    w, _ = transport.validate_claim(duty, checkout)
    if w.credential_policy == transport.STANDARD:
        require(
            transport._active_call.get() == (w, duty, checkout),
            "durable launcher required",
        )
    root = w.journal_dir.resolve(strict=True)
    require(
        root.is_dir()
        and root.name == str(w.run_id)
        and not root.drive.startswith("//")
        and not root.drive.startswith(chr(92) * 2)
        and not any((p / ".git").exists() for p in (root, *root.parents)),
        "private run directory required",
    )
    ref_hash = hashlib.sha256(checkout.reference.encode("ascii")).hexdigest()
    write = duty == transport.WRITE
    operation = "initialize" if write else "verify"
    # Exclusive creation consumes a slot even if the operator or process stops.
    # Restarting or simultaneous local callers cannot spend the slot twice.
    for number in range(1, 2 if write else 5):
        stem = f"{ref_hash}-{operation}-{number}"
        attempt = {
            "run": str(w.run_id),
            "operation": operation,
            "reference_digest": ref_hash,
            "attempt": number,
            "started_utc": datetime.now(timezone.utc).isoformat(),
        }
        try:
            _write_new(root / (stem + ".attempt.json"), attempt)
            break
        except FileExistsError:
            continue
    else:
        raise transport.ContractError("case call budget exhausted")
    try:
        response = transport._exchange(duty, checkout, key=key)
    except transport.ContractError as exc:
        record = {"outcome": "unresolved", "reason": str(exc)}
        detail = getattr(exc, "provider_detail", None)
        if detail:
            record["provider_error"] = detail
        _write_new(root / (stem + ".error.json"), record)
        raise
    receipt = transport.observation_receipt(w, duty, checkout, response)
    _write_new(root / (stem + ".receipt.json"), receipt)
    return response, receipt


@dataclass(frozen=True)
class _Writer:
    integration: str
    key: str | None = field(repr=False)

    def initialize(self, checkout):
        response, _ = _capture(transport.WRITE, checkout, self.key)
        return response.data["authorization_url"]


def _approved(integration, reference):
    w = transport.APPROVED_WINDOW
    require(w is not None and w.integration == integration, "no approved integration")
    claims = [c for c in w.checkouts if c.reference == reference]
    require(len(claims) == 1, "reference not in approved window")
    return claims[0]


def dispatch_once(store, integration, reference, *, key=None):
    """Use only a dedicated disposable store. A transport or receipt failure leaves the claim consumed."""
    claim = _approved(integration, reference)
    w, _ = transport.validate_claim(transport.WRITE, claim)
    if w.credential_policy == transport.STANDARD:
        require(
            transport._active_call.get() == (w, transport.WRITE, claim),
            "durable launcher required",
        )
    return dispatch(store, _Writer(integration, key), integration, reference)


def observe_once(integration, reference, *, key=None):
    claim = _approved(integration, reference)
    _, receipt = _capture(transport.READ, claim, key)
    return receipt
