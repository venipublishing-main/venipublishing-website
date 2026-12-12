"""Private C3.2B manifest binding. The C3.2A distribution has no authorised manifest."""

from hashlib import sha256
from pathlib import Path
from uuid import UUID

from scripts.provider_test.contracts import Checkout, ContractError, require
from scripts.provider_test.paystack import decode, matches
from . import transport

APPROVED_MANIFEST_SHA256 = None


def bind(path: Path, *, expected_digest=None, check_clock=True, lineage=None):
    """The operator pins the expected digest independently in their approved private launcher."""
    pin = APPROVED_MANIFEST_SHA256 if expected_digest is None else expected_digest
    require(
        transport.APPROVED_WINDOW is None and matches(r"[a-f0-9]{64}", pin),
        "no authorised private manifest",
    )
    path = path.resolve(strict=True)
    require(
        path.name == "window.json"
        and path.is_file()
        and not path.drive.startswith(chr(92) * 2)
        and not any((p / ".git").exists() for p in path.parents),
        "private local manifest required",
    )
    with path.open("rb") as file:
        raw = file.read(16385)
    require(
        len(raw) <= 16384 and sha256(raw).hexdigest() == pin,
        "manifest digest differs",
    )
    doc = decode(raw)
    standard = doc.get("credential_policy") == transport.STANDARD
    credentials = (
        {"credential_policy", "standard_digest"}
        if standard
        else {"reader_digest", "writer_digest"}
    )
    require(
        set(doc)
        == {
            "environment",
            "integration",
            "run_id",
            "starts",
            "expires",
            "claims",
        }
        | credentials | ({"continuation"} if lineage else set())
        and type(doc["starts"]) is int
        and type(doc["expires"]) is int
        and type(doc["claims"]) is list
        and 1 <= len(doc["claims"]) <= 3,
        "invalid manifest",
    )
    if lineage:
        from .continuation import check_manifest
        require(standard, "continuation requires standard custody")
        check_manifest(*lineage, doc)
    try:
        require(
            all(
                isinstance(row, dict) and set(row) == {"reference", "payer", "minor"}
                for row in doc["claims"]
            ),
            "invalid manifest claims",
        )
        run_id = UUID(doc["run_id"])
        claims = tuple(
            Checkout(row["reference"], UUID(row["payer"]), row["minor"])
            for row in doc["claims"]
        )
    except (TypeError, ValueError, AttributeError):
        raise ContractError("invalid private claim identifiers") from None
    require(path.parent.name == str(run_id), "wrong evidence directory")
    transport.APPROVED_WINDOW = transport.Window(
        run_id,
        path.parent,
        doc["environment"],
        doc["integration"],
        doc["starts"],
        doc["expires"],
        doc["standard_digest"] if standard else doc["writer_digest"],
        doc["standard_digest"] if standard else doc["reader_digest"],
        claims,
        transport.STANDARD if standard else transport.RESTRICTED,
        pin,
        lineage[0] if lineage else None,
    )
    try:
        for claim in claims:
            transport.validate_claim(transport.READ, claim, check_clock=check_clock)
    except BaseException:
        transport.APPROVED_WINDOW = None
        raise
