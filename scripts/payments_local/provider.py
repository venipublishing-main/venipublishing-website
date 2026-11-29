"""Loopback-only synthetic merchant. SQLite commits provider facts independently of PostgreSQL."""

import hashlib
import hmac
import json
import re
import sqlite3
from contextlib import closing
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from threading import Thread
from uuid import UUID, uuid4


def encode(value):
    return json.dumps(value, sort_keys=True, separators=(",", ":")).encode()


def identifier(value):
    if str(UUID(str(value))) != value:
        raise ValueError("UUID required")
    return value


class Simulator:
    def __init__(self, file, merchant, webhook_key, lookup_key, transport_token):
        self.file = file
        self.merchant = identifier(merchant)
        self.keys = {
            "notify": webhook_key,
            "lookup": lookup_key,
            "statement": lookup_key,
        }
        self.token = transport_token
        self.next_response = "success"
        with closing(self.connect()) as db:
            db.executescript("""
              create table if not exists merchant_identity(singleton integer primary key check(singleton=1), merchant text not null, keys_digest text not null);
              create table if not exists requests(reference text primary key, payload blob not null,event text not null);
              create table if not exists events(id text primary key, payload blob not null);
              create table if not exists consumed(id text primary key);
            """)

            fingerprint = hashlib.sha256(webhook_key + lookup_key).hexdigest()
            with db:
                db.execute(
                    "insert or ignore into merchant_identity values(1,?,?)",
                    (merchant, fingerprint),
                )
                if db.execute(
                    "select merchant,keys_digest from merchant_identity"
                ).fetchone() != (merchant, fingerprint):
                    raise ValueError(
                        "simulator store belongs to another merchant or key revision"
                    )

    def connect(self):
        return sqlite3.connect(self.file, timeout=5)

    def signed(self, purpose, value):
        raw = encode(value)
        signature = hmac.digest(
            self.keys[purpose], purpose.encode() + b":" + raw, "sha256"
        )
        return {"raw": raw.hex(), "signature": signature.hex()}

    def notify(self, event, delivery=None):
        return self.signed(
            "notify",
            {
                "merchant": self.merchant,
                "environment": "local_simulator",
                "delivery": delivery or event,
                "event": event,
            },
        )

    def record(self, payload):
        """Fixture control for externally originated or revised provider observations."""
        if set(payload) != {
            "event",
            "economic",
            "reference",
            "merchant",
            "environment",
            "kind",
            "amount",
            "currency",
            "status",
            "payer",
            "source",
        }:
            raise ValueError("unsupported fixture fields")
        for key in ("event", "economic", "reference", "merchant"):
            identifier(payload[key])
        for key in ("payer", "source"):
            if payload[key] is not None:
                identifier(payload[key])
        if (
            payload["merchant"] != self.merchant
            or payload["environment"] != "local_simulator"
            or payload["kind"]
            not in {"capture", "fee", "settlement", "refund", "dispute"}
            or payload["status"] not in {"confirmed", "pending", "declined"}
            or type(payload["amount"]) is not int
            or not 0 < payload["amount"] <= 10**12
            or not re.fullmatch("[A-Z]{3}", payload["currency"])
        ):
            raise ValueError("invalid local fixture")
        with closing(self.connect()) as db, db:
            db.execute("begin immediate")
            previous = db.execute(
                "select payload from events where id=?", (payload["event"],)
            ).fetchone()
            if (
                previous
                and json.loads(previous[0])["status"] == "declined"
                and encode(payload) != previous[0]
            ):
                raise ValueError("definitive provider decline")
            issued = db.execute(
                "select e.payload from requests r join events e on e.id=r.event where r.reference=?",
                (payload["reference"],),
            ).fetchone()
            if issued:
                terminal = json.loads(issued[0])
                if (
                    terminal["kind"] == payload["kind"]
                    and terminal["status"] == "declined"
                    and payload["status"] != "declined"
                ):
                    raise ValueError("definitive provider decline")
            db.execute(
                "insert into events values(?,?) on conflict(id) do update set payload=excluded.payload",
                (identifier(payload["event"]), encode(payload)),
            )
        return self.notify(payload["event"])

    def event(self, key):
        with closing(self.connect()) as db:
            row = db.execute("select payload from events where id=?", (key,)).fetchone()
        return json.loads(row[0]) if row else None

    def submit(self, request):
        if set(request) != {
            "merchant",
            "environment",
            "reference",
            "payer",
            "kind",
            "source",
            "amount",
            "currency",
        }:
            raise ValueError("invalid request shape")
        if (
            request["merchant"] != self.merchant
            or request["environment"] != "local_simulator"
        ):
            raise ValueError("request merchant or environment mismatch")
        ref = identifier(request["reference"])
        identifier(request["payer"])
        if request["kind"] == "refund":
            identifier(request["source"])
        elif request["kind"] != "capture" or request["source"] is not None:
            raise ValueError("unsupported kind")
        if (
            type(request["amount"]) is not int
            or not 0 < request["amount"] <= 10**12
            or request["currency"] != "ZAR"
        ):
            raise ValueError("invalid consideration")
        with closing(self.connect()) as db, db:
            db.execute("begin immediate")
            row = db.execute(
                "select payload,event from requests where reference=?", (ref,)
            ).fetchone()
            if row:
                if row[0] != encode(request):
                    raise ValueError("reference conflict")
                return self.notify(row[1]), "success"
            mode, self.next_response = self.next_response, "success"
            if mode not in {
                "success",
                "declined",
                "delayed",
                "ambiguous",
                "duplicate",
                "malformed",
                "timeout",
            }:
                raise ValueError("unknown simulation")
            event = str(uuid4())
            payload = dict(
                request,
                merchant=self.merchant,
                environment="local_simulator",
                economic=str(uuid4()),
                event=event,
                status={"declined": "declined", "delayed": "pending"}.get(
                    mode, "confirmed"
                ),
            )
            db.execute(
                "insert into requests values(?,?,?)", (ref, encode(request), event)
            )
            db.execute("insert into events values(?,?)", (event, encode(payload)))
        return self.notify(event), mode

    def statement(self):
        with closing(self.connect()) as db:
            seen = {}
            for (raw,) in db.execute("select payload from events order by rowid"):
                p = json.loads(raw)
                if (
                    p["status"] == "confirmed"
                    and p["merchant"] == self.merchant
                    and p["environment"] == "local_simulator"
                ):
                    seen[p["economic"]] = {
                        k: p[k] for k in ("economic", "kind", "amount", "currency")
                    }
        return self.signed(
            "statement",
            dict(
                merchant=self.merchant,
                environment="local_simulator",
                statement=str(uuid4()),
                lines=list(seen.values()),
            ),
        )

    def start(self):
        sim = self

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *args):
                pass

            def reply(self, status, value):
                body = encode(value)
                self.send_response(status)
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

            def allowed(self):
                if hmac.compare_digest(
                    self.headers.get("Authorization", ""), "Bearer " + sim.token
                ):
                    return True
                self.reply(403, {})
                return False

            def do_GET(self):
                if not self.allowed():
                    return
                if self.path == "/statement":
                    self.reply(200, sim.statement())
                    return
                try:
                    _, resource, key = self.path.split("/")
                    identifier(key)
                    if resource == "requests":
                        with closing(sim.connect()) as db:
                            row = db.execute(
                                "select event from requests where reference=?", (key,)
                            ).fetchone()
                        self.reply(200, sim.notify(row[0])) if row else self.reply(
                            404, {}
                        )
                    elif resource == "events":
                        value = sim.event(key)
                        self.reply(
                            200, sim.signed("lookup", value)
                        ) if value else self.reply(404, {})
                    else:
                        self.reply(404, {})
                except ValueError:
                    self.reply(400, {})

            def do_POST(self):
                if not self.allowed():
                    return
                try:
                    size = int(self.headers.get("Content-Length", "0"))
                    if self.path != "/requests" or not 0 < size <= 1024:
                        self.reply(400, {})
                        return
                    response, mode = sim.submit(json.loads(self.rfile.read(size)))
                    if mode == "ambiguous":
                        self.reply(503, {})
                        return
                    if mode == "timeout":
                        self.close_connection = True
                        return
                    if mode == "malformed":
                        self.reply(200, {"raw": "00"})
                        return
                    self.reply(
                        200, [response, response] if mode == "duplicate" else response
                    )
                except (ValueError, TypeError, KeyError):
                    self.reply(400, {})

        self.server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.thread = Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()
        return self.server.server_port

    def stop(self):
        self.server.shutdown()
        self.thread.join()
        self.server.server_close()
