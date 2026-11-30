"""Private worker orchestration. Store methods return only after their transactions commit."""

from typing import Protocol
from uuid import UUID

from .contracts import Checkout, Observation, PendingLookup, ProviderAdapter, require


class Store(Protocol):
    def claim(self, integration: str, reference: str) -> dict: ...
    def acknowledge_dispatch(self, integration: str, reference: str, outcome: str) -> None: ...
    def notices(self, integration: str, reference: str) -> list[str]: ...
    def acknowledge_notice(
        self, integration: str, reference: str, digest: str, event: str
    ) -> None: ...
    def persist(self, observation: Observation) -> dict: ...


def dispatch(store: Store, provider: ProviderAdapter, integration: str, reference: str):
    require(provider.integration == integration, "wrong dispatch integration")
    job = store.claim(integration, reference)
    if job["mode"] in {"lookup", "stopped"}:
        return job["mode"], None
    require(job["mode"] == "submit" and job["reference"] == reference, "invalid durable checkout")
    url = provider.initialize(Checkout(reference, UUID(job["payer"]), job["minor"]))
    store.acknowledge_dispatch(integration, reference, "initialized" if url else "unknown")
    return ("initialized" if url else "lookup"), url


def recover(store: Store, provider: ProviderAdapter, integration: str, reference: str):
    require(provider.integration == integration, "wrong verifier integration")
    notices = store.notices(integration, reference)
    observation = provider.verify(reference)
    if isinstance(observation, PendingLookup):
        require(observation.reference == reference, "wrong lookup binding")
        return observation
    require(
        observation.reference == reference and observation.integration == integration,
        "wrong verified binding",
    )
    receipt = store.persist(observation)
    for digest in notices:
        store.acknowledge_notice(integration, reference, digest, receipt["event"])
    return receipt
