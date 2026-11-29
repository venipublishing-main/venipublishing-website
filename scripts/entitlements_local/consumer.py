"""Drain one batch using a book-scoped principal and an autocommitting SQL transport."""

import json
from uuid import UUID


def consume_batch(query, book):
    book = str(UUID(book))
    jobs = json.loads(
        query(
            f"select coalesce(json_agg(job), '[]')::text from veni_entitlement.pending('{book}')"
        )
    )
    # Each job commits independently. Restart rediscovers outstanding work after failure.
    return [
        json.loads(
            query(f"select veni_entitlement.consume('{book}','{UUID(job)}')::text")
        )
        for job in jobs
    ]
