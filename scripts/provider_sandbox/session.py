"""One private, serialised, crash-durable standard-key test window."""

from contextlib import contextmanager
from hashlib import sha256
import json
import msvcrt
import os
import sqlite3
import time

from . import continuation, private_input, transport as t
from .dispatch import dispatch_once, observe_once
from scripts.provider_test.contracts import require

CASES = ("success", "failed", "abandoned")


def prepare(w, pin):
    root = w.journal_dir
    require(
        w.credential_policy == t.STANDARD
        and {p.name for p in root.iterdir()} == {"window.json"},
        "fresh private run required",
    )
    # The permanent exclusive marker prevents reinitialisation after interruption.
    with (root / "run.lock").open("xb") as marker:
        marker.write(b"1")
        marker.flush()
        os.fsync(marker.fileno())
    with _locked(w.authority.directory if w.authority else root):
        state = dict(
            pin=pin,
            phase="open",
            last_time=w.starts,
            busy=None,
            cases=[dict(post=False, reads=0, outcome=None, tx=None) for _ in w.checkouts],
        )
        db = continuation.connection(w.authority) if w.authority else sqlite3.connect(root / "run.sqlite")
        try:
            if w.authority:
                require(not t.stopped(w), "continuation stopped")
                require(db.execute("update registration set binding=? where id=1 and binding is null",
                                   (pin,)).rowcount == 1, "successor already prepared")
                state["retired"] = dict(case="A",reserved=1,reads=0,outcome=None,disposition="interrupted")
                state["plan"] = continuation.PLAN
                state["receipts"] = {}
            else:
                db.execute("create table control (id integer primary key check (id=1), state text not null)")
            db.execute("insert into control values (1,?)", (json.dumps(state),))
            db.commit()
        finally:
            db.close()


@contextmanager
def _locked(root):
    with (root / "run.lock").open("r+b") as lock:
        try:
            msvcrt.locking(lock.fileno(), msvcrt.LK_NBLCK, 1)
        except OSError:
            raise t.ContractError("another run command is active") from None
        try:
            yield
        finally:
            lock.seek(0)
            msvcrt.locking(lock.fileno(), msvcrt.LK_UNLCK, 1)


def _result(state, index, receipt):
    current = state["cases"][index]
    observed = receipt["state"]
    tx = receipt["transaction_digest"]
    checks = (
        "merchant_matches",
        "reference_matches",
        "payer_matches",
        "amount_matches",
        "currency_matches",
        "card_channel",
        "transaction_id_valid",
    )
    if not all(receipt[k] for k in checks) or (
        observed == "success" and not receipt["paid_at_valid"]
    ):
        return "binding discrepancy"
    if current["tx"] not in (None, tx) or any(
        c["tx"] == tx for i, c in enumerate(state["cases"]) if i != index
    ):
        return "transaction identity discrepancy"
    current["tx"] = tx
    if observed == "reversed" or (
        current["outcome"] and current["outcome"] != observed
    ):
        return "adverse or contradictory observation"
    if observed in CASES:
        if observed != CASES[index]:
            return "unexpected case outcome"
        current["outcome"] = observed
    if all(c["outcome"] for c in state["cases"]):
        return "completed"
    if current["reads"] >= 4 and not current["outcome"]:
        return "unresolved lookup budget exhausted"
    return "open"


def stop(root):
    try:
        with (root / "STOP").open("xb") as marker:
            marker.flush()
            os.fsync(marker.fileno())
    except FileExistsError:
        pass


def _seal(root, state):
    require(state["phase"] != "open", "stop or finish the window before sealing")
    files = {
        p.name: sha256(p.read_bytes()).hexdigest()
        for p in sorted(root.glob("*.json"))
        if p.name != "closeout.json"
    }
    body = json.dumps(
        dict(evidence_class="unattested_observation", control=state, files=files),
        sort_keys=True,
        separators=(",", ":"),
    ).encode()
    target = root / "closeout.json"
    try:
        with target.open("xb") as f:
            f.write(body)
            f.flush()
            os.fsync(f.fileno())
    except FileExistsError:
        require(target.read_bytes() == body, "sealed evidence differs")
    return "sealed " + sha256(body).hexdigest()


def operate(w, pin, action, index=None, *, credentials=None):
    require(
        w is t.APPROVED_WINDOW and w.credential_policy == t.STANDARD,
        "exception window required",
    )
    require(
        action in ("status", "stop", "seal", "initialize", "verify"),
        "unknown run command",
    )
    root = w.journal_dir
    if action == "stop":
        stop(root)
        return "operator stop", None
    with _locked(w.authority.directory if w.authority else root):
        db = continuation.connection(w.authority) if w.authority else sqlite3.connect((root / "run.sqlite").as_uri() + "?mode=rw", uri=True)
        try:
            row = db.execute("select state from control where id=1").fetchone()
            require(row is not None, "window has not been prepared")
            s = json.loads(row[0])
            if w.authority:
                require(db.execute("select binding from registration").fetchone() == (pin,), "successor is pinned")
                require(all(sha256(continuation.contents(root/name)).hexdigest() == value
                            for name,value in s["receipts"].items()), "successor receipt history differs")
            require(
                s["pin"] == pin
                and sha256((root / "window.json").read_bytes()).hexdigest()
                == w.sealed_manifest,
                "sealed run differs",
            )

            def save():
                if w.authority:
                    evidence = {p.name: sha256(continuation.contents(p)).hexdigest()
                        for p in root.glob("*.json") if p.name not in ("window.json","closeout.json")}
                    require(all(evidence.get(k) == v for k,v in s["receipts"].items()),
                            "successor receipt history changed")
                    s["receipts"] = evidence
                db.execute("update control set state=? where id=1", (json.dumps(s),))
                db.commit()

            now = int(time.time())
            if s["phase"] == "open":
                if t.stopped(w):
                    s["phase"] = "operator stop"
                elif not w.starts <= now < w.expires or now < s["last_time"]:
                    s["phase"] = "window expired or clock changed"
                elif s["busy"] is not None:
                    # A lost verify result may already have shown a hard discrepancy.
                    # An interrupted initializer is lookup-only on the original reference.
                    previous, case = s["busy"]
                    if w.authority:
                        s["phase"] = "interrupted continuation requires review"
                    elif previous == "verify":
                        s["phase"] = "interrupted verification requires review"
                    else:
                        digest = sha256(
                            w.checkouts[case].reference.encode("ascii")
                        ).hexdigest()
                        if (root / (digest + "-initialize-1.error.json")).exists():
                            s["phase"] = "interrupted dispatch error requires review"
                    s["busy"] = None
                s["last_time"] = now
                save()
            if action == "seal":
                return _seal(root, s), None
            if action == "status":
                return s["phase"], None
            require(s["phase"] == "open", "run stopped")
            require(type(index) is int and 0 <= index < len(w.checkouts), "invalid case")
            require(
                all(c["outcome"] for c in s["cases"][:index]), "earlier case unresolved"
            )
            require(
                not any(c["post"] for c in s["cases"][index + 1 :]),
                "case already closed",
            )
            current = s["cases"][index]
            claim = w.checkouts[index]
            duty = t.WRITE if action == "initialize" else t.READ
            t.validate_claim(duty, claim)
            if action == "initialize":
                require(not current["post"], "initialization already reserved")
            else:
                require(
                    current["post"] and current["reads"] < 4,
                    "verification outside case budget",
                )
            # A corrected paste or Cancel never consumes a provider allowance.
            # Keep the per-run lock, but no SQL transaction, while the operator types.
            try:
                store, key = credentials(duty)
                require((store is not None) == (action == "initialize"), "wrong duty")
                require(t.key_matches(w, duty, key), "test credential binding differs")
                require(not t.stopped(w), "operator stop")
                require(int(time.time()) >= s["last_time"], "clock changed")
                require(
                    sha256((root / "window.json").read_bytes()).hexdigest()
                    == w.sealed_manifest,
                    "manifest changed during entry",
                )
                t.validate_claim(duty, claim)
            except private_input.EntryCancelled:
                raise
            except Exception:
                s["phase"] = "credential check stopped; review required"
                save()
                raise
            if action == "initialize":
                current["post"] = True
            else:
                current["reads"] += 1
            s["last_time"] = int(time.time())
            s["busy"] = [action, index]
            save()  # Reservation still precedes the SQL claim and any provider call.
            token = t._active_call.set((w, duty, claim))
            try:
                if action == "initialize":
                    result, link = dispatch_once(
                        store, w.integration, claim.reference, key=key
                    )
                    if result == "stopped":
                        s["phase"] = "dispatch denied"
                else:
                    receipt = observe_once(w.integration, claim.reference, key=key)
                    s["phase"] = _result(s, index, receipt)
                    result, link = receipt["state"], None
            except t.UncertainExchange:
                if current["reads"] >= 4:
                    s["phase"] = "unresolved lookup budget exhausted"
                # No POST can be repeated and the next case cannot start.
                if current["outcome"]:
                    s["phase"] = "unresolved terminal replay"
                s["busy"] = None
                save()
                raise
            except Exception:
                s.update(phase="operation failed; review required", busy=None)
                save()
                raise
            finally:
                t._active_call.reset(token)
            s["busy"] = None
            save()
            return (result if s["phase"] == "open" else s["phase"]), link
        finally:
            db.close()
