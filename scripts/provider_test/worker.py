"""Private worker orchestration. Store methods return only after their transactions commit."""

from typing import Protocol
from uuid import UUID

from .contracts import (
    AdverseObservation,
    Checkout,
    Observation,
    PendingLookup,
    ProviderAdapter,
    require,
)


class Store(Protocol):
    def claim(self, integration: str, reference: str) -> dict: ...
    def acknowledge_dispatch(self, integration: str, reference: str, outcome: str) -> None: ...
    def collected_references(
        self, integration: str, after: str | None, limit: int
    ) -> list[str]: ...
    def notices(self, integration: str, reference: str) -> list[str]: ...
    def acknowledge_notice(
        self, integration: str, reference: str, digest: str, event: str
    ) -> None: ...
    def record_adverse(self, observation: AdverseObservation) -> dict: ...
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
    if isinstance(observation, AdverseObservation):
        return store.record_adverse(observation)
    receipt = store.persist(observation)
    for digest in notices:
        store.acknowledge_notice(integration, reference, digest, receipt["event"])
    return receipt


def poll_collections(
    store: Store,
    provider: ProviderAdapter,
    integration: str,
    after: str | None = None,
    limit: int = 50,
):
    """Scan one page. Advance only after the whole page returns; restart at None for a new sweep."""
    require(provider.integration == integration, "wrong polling integration")
    require(type(limit) is int and 1 <= limit <= 200, "invalid polling page size")
    references = store.collected_references(integration, after, limit)
    outcomes = [recover(store, provider, integration, reference) for reference in references]
    return (references[-1] if len(references) == limit else None), outcomes
