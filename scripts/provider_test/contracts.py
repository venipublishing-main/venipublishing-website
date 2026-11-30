"""Provider-independent checkout, lookup and verified financial evidence."""

from dataclasses import dataclass
from typing import Protocol
from uuid import UUID


class ContractError(ValueError):
    """Messages are static and contain no provider payload, token or email."""


def require(condition, message):
    if not condition:
        raise ContractError(message)


@dataclass(frozen=True)
class Checkout:
    reference: str
    payer: UUID
    minor: int


@dataclass(frozen=True)
class Observation:
    integration: str
    reference: str
    transaction: str
    minor: int
    payer: UUID | None
    digest: str
    paid_at: str


@dataclass(frozen=True)
class PendingLookup:
    reference: str
    state: str
    reason: str
    digest: str | None = None


class ProviderAdapter(Protocol):
    integration: str

    def initialize(self, checkout: Checkout) -> str | None: ...
    def verify(self, reference: str) -> Observation | PendingLookup: ...
