"""Trusted store over a private, parameterised SQL transport scoped to one worker duty.

The caller supplies the fixed-principal connection operation. Each call must finish its
own READ COMMITTED transaction before returning. Ingress, verifier and dispatcher use
distinct connections; no provider secret or checkout bearer crosses this interface.
"""


class Database:
    def __init__(self, call):
        self.call = call

    def claim(self, integration, reference):
        return self.call("claim_checkout", integration, reference)

    def acknowledge_dispatch(self, integration, reference, outcome):
        self.call("record_dispatch", integration, reference, outcome)

    def notify(self, integration, reference, digest, kid, timestamp):
        self.call("notify", integration, reference, digest, kid, timestamp)

    def collected_references(self, integration, after, limit):
        return self.call("poll_collections", integration, after, limit)

    def notices(self, integration, reference):
        return self.call("notices", integration, reference)

    def acknowledge_notice(self, integration, reference, digest, event):
        self.call("ack_notice", integration, reference, digest, event)

    def record_adverse(self, observation):
        o = observation
        return self.call(
            "record_adverse",
            o.integration,
            o.reference,
            o.reported_integration,
            o.domain,
            o.reported_reference,
            o.transaction,
            o.payer,
            o.minor,
            o.currency,
            o.digest,
        )

    def persist(self, observation):
        o = observation
        return self.call(
            "verify_collection",
            o.integration,
            o.reference,
            o.transaction,
            o.payer,
            o.minor,
            "ZAR",
            "test",
            o.paid_at,
            o.digest,
        )


# SQL names, argument types and result cardinality are fixed by the private migration.
_COMMANDS = {
    "claim_checkout": ("text text", "one"),
    "record_dispatch": ("text text text", "one"),
    "verify_collection": ("text text text uuid int8 text text timestamptz text", "one"),
    "notify": ("text text text text int8", "one"),
    "notices": ("text text", "many"),
    "poll_collections": ("text text int4", "many"),
    "record_adverse": ("text text text text text text uuid int8 text text", "one"),
    "pending": ("text", "many"),
    "dispatch_work": ("text", "many"),
    "ack_notice": ("text text text uuid", "one"),
    "reserve_refund": ("text uuid uuid int8 uuid", "one"),
}


def postgres_store(connect):
    """Use a fresh dedicated psycopg connection per command; the caller owns credential custody."""

    def call(name, *args):
        types, cardinality = _COMMANDS[name]
        casts = types.split()
        if len(args) != len(casts):
            raise ValueError("invalid private command arity")
        fields = ",".join("%s::" + cast for cast in casts)
        with connect() as connection:
            with connection.cursor() as cursor:
                cursor.execute(
                    "select * from veni_provider_test." + name + "(" + fields + ")", args
                )
                rows = cursor.fetchall()
        if cardinality == "many":
            return [row[0] for row in rows]
        if len(rows) != 1:
            raise ValueError("invalid private command receipt")
        return rows[0][0]

    return Database(call)
