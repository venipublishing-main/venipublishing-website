"""Injected offline contract peer with an independently durable commit and response-loss switch."""

import hmac
import json
import sqlite3
from contextlib import closing
from datetime import datetime, timezone
from scripts.provider_test.paystack import HOST, Reply


def envelope(data):
    return Reply(200, json.dumps(dict(status=True, message="offline", data=data)).encode())


class Peer:
    def __init__(self, filename, write, read, integration):
        self.filename, self.write, self.read, self.integration = filename, write, read, integration
        self.lost = False
        self.submissions = 0
        with closing(sqlite3.connect(filename)) as con:
            con.execute(
                "create table if not exists payments(ref text primary key, observation text not null)"
            )
            con.commit()

    def exchange(self, req):
        assert req.verify_tls and not req.follow_redirects and req.timeout_seconds <= 3
        with closing(sqlite3.connect(self.filename)) as con:
            if req.method == "POST":
                assert req.url == HOST + "/transaction/initialize" and hmac.compare_digest(
                    req.bearer, self.write
                )
                p = json.loads(req.body)
                self.submissions += 1
                if con.execute("select 1 from payments where ref=?", (p["reference"],)).fetchone():
                    return Reply(409, b"")
                data = dict(
                    domain="test",
                    integration=self.integration,
                    currency=p["currency"],
                    reference=p["reference"],
                    amount=p["amount"],
                    customer={"email": p["email"]},
                    status="success",
                    id=9007199254740993
                    + con.execute("select count(*) from payments").fetchone()[0],
                    paid_at=datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
                )
                con.execute("insert into payments values(?,?)", (p["reference"], json.dumps(data)))
                con.commit()
                if self.lost:
                    self.lost = False
                    raise TimeoutError()
                return envelope(
                    dict(
                        reference=p["reference"],
                        access_code="offline",
                        authorization_url="https://checkout.paystack.com/offline",
                    )
                )
            prefix = HOST + "/transaction/verify/"
            assert (
                req.method == "GET"
                and req.url.startswith(prefix)
                and hmac.compare_digest(req.bearer, self.read)
            )
            row = con.execute(
                "select observation from payments where ref=?", (req.url[len(prefix) :],)
            ).fetchone()
            return envelope(json.loads(row[0])) if row else Reply(404, b"")

    def change(self, lookup_reference, **fields):
        with closing(sqlite3.connect(self.filename)) as con:
            data = json.loads(
                con.execute(
                    "select observation from payments where ref=?", (lookup_reference,)
                ).fetchone()[0]
            )
            con.execute(
                "update payments set observation=? where ref=?",
                (json.dumps(dict(data, **fields)), lookup_reference),
            )
            con.commit()
