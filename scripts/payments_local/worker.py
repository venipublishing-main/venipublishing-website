"""Local adapter. Each db.call is one completed autocommit transaction, outside HTTP."""

import http.client
from contextlib import closing
import json
from uuid import UUID, uuid4


class DatabaseError(Exception):
    """A single database command failed and rolled back. No provider credentials are logged."""


class PostgresTransport:
    """Use an independently scoped DB-API connection per command. Commit and close before returning."""

    def __init__(self, connect, database_errors):
        self.connect = connect
        self.database_errors = database_errors

    def __call__(self, query):
        try:
            with closing(self.connect()) as conn:
                with closing(conn.cursor()) as cur:
                    cur.execute(query)
                    result = cur.fetchone()[0]
                conn.commit()
                return result
        except self.database_errors as exc:
            raise DatabaseError("payment database command failed") from exc


class Database:
    """Execute via a single-statement autocommit transport authenticated as the indicated role."""

    def __init__(self, merchant, worker_sql, ingress_sql):
        self.merchant = str(UUID(merchant))
        self.worker = worker_sql
        self.ingress = ingress_sql

    def call(self, name, *values):
        allowed = {
            "claim_dispatch",
            "work",
            "pending",
            "ack",
            "ingest",
            "apply_lookup",
            "defer",
            "statement",
            "reconcile",
        }
        if name not in allowed:
            raise ValueError("unknown operation")

        def arg(v):
            if type(v) is bool:
                return "true" if v else "false"
            if isinstance(v, bytes):
                return "decode('" + v.hex() + "','hex')"
            return "'" + str(UUID(v)) + "'"

        args = ",".join(arg(v) for v in (self.merchant, *values))
        fn = "veni_payment." + name + "(" + args + ")"
        query = (
            "select coalesce(jsonb_agg(to_jsonb(x)),'[]') from " + fn + " x"
            if name in {"work", "pending"}
            else "select " + fn
        )
        value = (self.ingress if name == "ingest" else self.worker)(query)
        if name in {
            "work",
            "pending",
            "apply_lookup",
            "statement",
            "reconcile",
            "claim_dispatch",
        }:
            return json.loads(value) if isinstance(value, str) else value
        return value

    def ingest(self, signed):
        return self.call("ingest", *decode_signed(signed))


def decode_signed(signed):
    if (
        set(signed) != {"raw", "signature"}
        or len(signed["raw"]) > 8192
        or len(signed["signature"]) != 64
    ):
        raise ValueError("invalid provider envelope")
    return bytes.fromhex(signed["raw"]), bytes.fromhex(signed["signature"])


class Worker:
    def __init__(self, db, port, transport_token, consume):
        self.db = db
        self.port = int(port)
        self.token = transport_token
        self.consume = (
            consume  # Idempotent local consumer, keyed by the persistent outbox ID.
        )

    def http(self, method, path, body=None):
        connection = http.client.HTTPConnection("127.0.0.1", self.port, timeout=2)
        try:
            connection.request(
                method,
                path,
                None if body is None else json.dumps(body),
                {
                    "Authorization": "Bearer " + self.token,
                    "Content-Type": "application/json",
                },
            )
            res = connection.getresponse()
            if res.status == 404 and method == "GET":
                return None
            if res.status != 200:
                raise OSError("simulated provider unavailable")
            data = res.read(16385)
            if len(data) > 16384:
                raise ValueError("oversized provider response")
            return json.loads(data)
        finally:
            connection.close()

    def dispatch(self, job):
        if job["topic"] in {"payment_recorded", "unapplied_allocated"}:
            self.consume(
                job["id"],
                {
                    "type": job["topic"],
                    "reference": job["reference"],
                    "outcome": job["outcome"],
                },
            )
            self.db.call("ack", job["id"])
            return
        claim = self.db.call("claim_dispatch", job["id"], str(uuid4()))
        if claim["mode"] == "done":
            return
        if claim["mode"] == "wait":
            self.db.call("defer", job["id"], False)
            return
        ref = str(UUID(claim["reference"]))
        delivered = self.http("GET", "/requests/" + ref)
        if delivered is None and claim["mode"] == "submit":
            delivered = self.http("POST", "/requests", claim["request"])
        if delivered is None:
            self.db.call("defer", job["id"], False)
            return
        for envelope in delivered if isinstance(delivered, list) else [delivered]:
            if not self.db.ingest(envelope):
                raise ValueError("notification rejected")
        # Only verified terminal evidence may acknowledge an authorised submission.

    def drain(self):
        errors = []
        for job in self.db.call("work"):
            try:
                self.dispatch(job)
            except (
                OSError,
                ValueError,
                http.client.HTTPException,
                DatabaseError,
            ) as err:
                self.db.call("defer", job["id"], False)
                errors.append(type(err).__name__)
        for row in self.db.call("pending"):
            try:
                lookup = self.http("GET", "/events/" + str(UUID(row["event_id"])))
                if lookup is None:
                    raise OSError("lookup unavailable")
                receipt = self.db.call(
                    "apply_lookup", row["delivery"], *decode_signed(lookup)
                )
                if receipt["status"].startswith("pending"):
                    self.db.call("defer", row["delivery"], True)
            except (
                OSError,
                ValueError,
                http.client.HTTPException,
                DatabaseError,
            ) as err:
                self.db.call("defer", row["delivery"], True)
                errors.append(type(err).__name__)
        return errors

    def reconcile(self):
        return self.db.call("statement", *decode_signed(self.http("GET", "/statement")))
