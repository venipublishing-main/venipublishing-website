"""Synthetic Windows continuation tests. Provider transport is injected for every operation."""
from contextlib import closing
from hashlib import sha256
import json
from pathlib import Path
import runpy
import shutil
import sqlite3
import subprocess
import sys
import time
import unittest
from unittest.mock import patch
from uuid import uuid4

REPO=Path(__file__).resolve().parents[2]
sys.path.insert(0,str(REPO))
from scripts.provider_sandbox import continuation as ct, launch, private_input, session, transport as t
base=runpy.run_path(str(Path(__file__).with_name("provider-sandbox-exception.py")))

REAL_RUN=base["REAL_RUN"]


def put(path, obj):
    path.parent.mkdir(exist_ok=True,parents=True)
    path.write_text(json.dumps(obj),encoding="utf8")


class Continuation(unittest.TestCase):
    def setUp(self):
        f=self.f=base["Experiment"]()
        f.setUp()
        self.addCleanup(f.doCleanups)
        f.claims = [dict(claim,payer=f.claims[0]["payer"]) for claim in f.claims]
        f.doc["claims"]=f.claims
        f.seal()
        f.start()
        f.store.claim.side_effect=RuntimeError("fixture stopped before SQL")
        with self.assertRaises(RuntimeError):
            f.command("initialize","A")
        f.command("stop"); f.command("seal")
        self.old=f.root
        w=f.doc.copy()
        folder=f.base/"successor-01"/"setup"
        inv=[str(uuid4()) for _ in range(3)]
        proposal=dict(run=f.root.name,book=f.approval["book"],integration=w["integration"],case_invoices=inv)
        put(folder/"proposed-binding.json",proposal)
        pin=sha256((folder/"proposed-binding.json").read_bytes()).hexdigest()
        put(folder/"independent-binding-decision.json",dict(decision="approved",reference=ct.APPROVAL,proposal_sha256=pin))
        put(f.base/"setup/owner-custody.json",dict(integration=w["integration"],digest=w["standard_digest"]))
        new=str(uuid4()); self.oldclaims=list(f.claims)
        m=self.m=dict(plan=ct.PLAN,approval=ct.APPROVAL,predecessor=f.root.name,successor=new,
            seal=sha256((f.root/"closeout.json").read_bytes()).hexdigest(),book=f.approval["book"],
            integration=w["integration"],credential_digest=w["standard_digest"],db_port=f.approval["db_port"],
            invoices=inv[1:],payer=f.claims[0]["payer"],proof=ct.PROOF.copy(),fixture_sha256="e"*64,
            proposal_sha256=pin,build=f.approval["commit"])
        put(folder.parent/"pre-admission-fixture/manifest.json",dict(archive_sha256=m["fixture_sha256"],
            run=m["predecessor"],entries=25,invoices=3,receivable_minor=3000,checkout_references=0))
        put(f.base/"s01-continuation-preparation/verification.json",dict(successor=new,book=m["book"],
            payer=m["payer"],invoices=m["invoices"],db_port=m["db_port"],seal=m["seal"],
            archive_sha256=m["fixture_sha256"],proposal_sha256=pin,proof=ct.PROOF,verified_inputs=25,
            opening_receivable_minor=3000,eligible_references=0,restored=True))
        ct.provision(f.base,m)
        self.authority=f.base/ct.DIRECTORY
        f.root=f.base/"runs"/new;f.root.mkdir()
        f.claims=[dict(reference="veni-"+str(uuid4()),payer=m["payer"],minor=1000) for _ in range(2)]
        token=ct.digest((self.authority/"mandate.json").read_bytes())
        f.doc.update(claims=f.claims,run_id=new,continuation=token)
        f.approval.update(decision="readiness_only",run_id=new,continuation=token)
        f.seal(); f.calls.clear()
        f.store.claim.side_effect=lambda integration,ref:dict(mode="submit",**next(c for c in f.claims if c["reference"]==ref))

    def action(self,op,slot=None):
        f=self.f
        f.index=ct.LABELS.index(slot) if slot in ct.LABELS else 0
        return launch.main([op,slot] if slot else [op])

    def ready(self):
        self.action("preflight"); self.action("prepare")
        self.f.approval["decision"]="authorised_external_test";self.f.seal()

    def state(self):
        with closing(sqlite3.connect(self.authority/"experiment.sqlite")) as db:
            return json.loads(db.execute("select state from control").fetchone()[0])

    def test_revised_sequence_terminal_seal_and_eight_reads(self):
        self.ready()
        with self.assertRaises(t.ContractError):self.action("initialize","DECLINE")
        for slot,outcome in zip(ct.LABELS,("success","failed")):
            self.assertEqual(self.action("initialize",slot),"initialized")
            with self.assertRaises(t.ContractError):self.action("initialize",slot)
            for _ in range(3):
                self.f.result="pending"
                self.assertEqual(self.action("verify",slot),"pending")
            self.f.result=outcome
            self.assertEqual(self.action("verify",slot),outcome if slot=="SUCCESS" else "completed")
            with self.assertRaises(t.ContractError):self.action("verify",slot)
        state=self.state()
        self.assertIsNone(state["retired"]["outcome"])
        self.assertEqual(1+sum(c["post"] for c in state["cases"]),3)
        self.assertEqual(sum(c["reads"] for c in state["cases"]),8)
        self.assertEqual(self.action("seal"),self.action("seal"))

    def test_wrong_plan_scope_proof_and_seal(self):
        for name,v in (("plan","other"),("seal","a"*64),("book",str(uuid4())),("integration","19"),
                       ("credential_digest","1"*64),("proof",{}),("invoices",self.m["invoices"][::-1])):
            with self.subTest(name=name), self.assertRaises(t.ContractError):ct.inspect(self.f.base,dict(self.m,**{name:v}))
        (self.old/"ambiguous.attempt.json").write_text("{}")
        with self.assertRaises(t.ContractError):self.action("prepare")
        self.assertFalse(self.f.calls)

    def test_missing_evidence_or_experiment_file_never_recreates_budget(self):
        proof=self.f.base/"s01-continuation-preparation/verification.json"
        proof.rename(proof.with_suffix(".saved"))
        with self.assertRaises(FileNotFoundError):self.action("prepare")
        proof.with_suffix(".saved").rename(proof)
        (self.authority/"experiment.sqlite").unlink()
        with self.assertRaises(FileNotFoundError):self.action("prepare")
        self.assertFalse((self.authority/"experiment.sqlite").exists())

    def test_duplicate_successor_and_ordinary_fallback_denied(self):
        with self.assertRaises(FileExistsError):ct.provision(self.f.base,self.m)
        self.ready()
        self.f.approval["run_id"]=str(uuid4());self.f.seal()
        with self.assertRaises(t.ContractError):self.action("prepare")
        del self.f.approval["continuation"]
        with self.assertRaises(t.ContractError):self.action("prepare")
        with patch.object(launch,"S01_ROOT",self.f.base):
            self.authority.rename(self.authority.with_name("offline"))
            with self.assertRaises(FileNotFoundError):self.action("prepare")

    def test_retired_refs_old_labels_extra_slots_and_expiry_denied(self):
        for label in "ABC":
            with self.assertRaises(t.ContractError):self.action("initialize",label)
        self.f.doc["claims"]=[self.oldclaims[0],self.f.claims[1]];self.f.seal()
        with self.assertRaises(t.ContractError):self.action("prepare")
        self.f.doc["claims"]=self.f.claims+[self.oldclaims[2]];self.f.seal()
        with self.assertRaises(t.ContractError):self.action("prepare")
        self.f.doc.update(claims=self.f.claims,starts=int(time.time())-100,expires=int(time.time())-1);self.f.seal()
        with self.assertRaises(t.ContractError):self.action("prepare")

    def test_unreleased_cancel_retry_and_withdrawal(self):
        self.action("prepare")
        with self.assertRaises(t.ContractError):self.action("initialize","SUCCESS")
        self.f.approval["decision"]="authorised_external_test";self.f.seal()
        self.f.entry.side_effect=private_input.EntryCancelled()
        with self.assertRaises(private_input.EntryCancelled):self.action("initialize","SUCCESS")
        self.assertFalse(self.state()["cases"][0]["post"])
        def withdraw(duty):
            self.f.approval["decision"]="readiness_only";self.f.seal()
            return self.f.key
        self.f.entry.side_effect=withdraw
        with self.assertRaises(t.ContractError):self.action("initialize","SUCCESS")
        self.assertFalse(self.state()["cases"][0]["post"])

    def test_wrong_key_and_stop_before_reservation(self):
        self.ready()
        def interrupted(duty):
            self.action_stop()
            return self.f.key
        self.f.entry.side_effect=interrupted
        with self.assertRaises(t.ContractError):self.action("initialize","SUCCESS")
        self.assertFalse(self.state()["cases"][0]["post"])
        self.assertFalse(self.f.calls)

    def action_stop(self):
        # Stop is independent of the held operation lock.
        launch.main(["stop"])

    def test_wrong_credential_fails_closed(self):
        self.ready();self.f.entry.return_value="wrong"
        with self.assertRaises(t.ContractError):self.action("initialize","SUCCESS")
        self.assertFalse(self.state()["cases"][0]["post"])
        self.assertFalse(self.f.calls)

    def test_run_restore_cannot_refund_slot_or_erase_stop(self):
        self.ready()
        backup=self.f.base/"run-copy";shutil.copytree(self.f.root,backup)
        self.action("initialize","SUCCESS")
        self.action("stop")
        shutil.rmtree(self.f.root);shutil.copytree(backup,self.f.root)
        with self.assertRaises((OSError,t.ContractError)):self.action("initialize","SUCCESS")
        self.assertTrue(self.state()["cases"][0]["post"])
        self.assertTrue((self.authority/"STOP").exists())
        (self.f.root/"run.lock").unlink()
        with self.assertRaises(t.ContractError):self.action("prepare")
        self.assertEqual(len(self.f.calls),1)

    def test_crash_after_reservation_remains_consumed(self):
        self.ready()
        def interrupt(*args):
            self.assertTrue(self.state()["cases"][0]["post"])
            raise KeyboardInterrupt()
        self.f.store.claim.side_effect=interrupt
        with self.assertRaises(KeyboardInterrupt):self.action("initialize","SUCCESS")
        self.assertEqual(self.action("status"),"interrupted continuation requires review")
        for label in ct.LABELS:
            with self.assertRaises(t.ContractError):self.action("initialize",label)
        self.assertFalse(self.f.calls)

    def test_second_process_denied_at_external_budget_lock(self):
        self.ready()
        def contender(duty):
            code = """import sys
from pathlib import Path
sys.path.insert(0,sys.argv[1])
from scripts.provider_sandbox import launch
from scripts.provider_test.contracts import ContractError
launch.ROOT=Path(sys.argv[2]); launch.check_build=lambda _:None
try: launch.main(['initialize','SUCCESS'])
except ContractError as e: sys.exit(0 if str(e)=='another run command is active' else 3)
sys.exit(2)"""
            result=REAL_RUN([sys.executable,"-IB","-c",code,str(REPO),str(self.f.base)],capture_output=True,timeout=10)
            self.assertEqual(result.returncode,0)
            return self.f.key
        self.f.entry.side_effect=contender
        self.action("initialize","SUCCESS")
        self.assertEqual(self.f.calls,[("POST",0)])

    def test_absent_merchant_stops_before_decline(self):
        self.ready();self.action("initialize","SUCCESS")
        self.f.modify={"integration":None}
        self.assertEqual(self.action("verify","SUCCESS"),"binding discrepancy")
        with self.assertRaises(t.ContractError):self.action("initialize","DECLINE")

    def test_exhausted_pending_lookups_never_unlock_decline(self):
        self.ready()
        self.action("initialize","SUCCESS")
        self.f.result="pending"
        for _ in range(3):
            self.assertEqual(self.action("verify","SUCCESS"),"pending")
        self.assertEqual(self.action("verify","SUCCESS"),"unresolved lookup budget exhausted")
        for action,slot in (("verify","SUCCESS"),("initialize","DECLINE")):
            with self.assertRaises(t.ContractError):self.action(action,slot)
        self.assertEqual(self.state()["cases"][0]["reads"],4)

    def test_receipt_rollback_without_stop_cannot_authorize_new_request(self):
        self.ready()
        self.action("initialize","SUCCESS")
        self.action("verify","SUCCESS")
        next(self.f.root.glob("*.receipt.json")).unlink()
        with self.assertRaises((FileNotFoundError,t.ContractError)):self.action("initialize","DECLINE")
        self.assertFalse(self.state()["cases"][1]["post"])

    def test_exact_invoice_checks_and_stale_admissions(self):
        from types import SimpleNamespace
        from unittest.mock import Mock
        from scripts.provider_test.contracts import Checkout
        from uuid import UUID
        conn=Mock()
        claims=tuple(Checkout(x["reference"],UUID(x["payer"]),1000) for x in self.f.claims)
        window=SimpleNamespace(checkouts=claims,authority=SimpleNamespace(mandate=self.m),
            integration=self.m["integration"],expires=self.f.doc["expires"])
        conn.execute.return_value.fetchone.return_value=(True,)
        ct.check_invoices(conn,window)
        pairs=[call.args[1][:2] for call in conn.execute.call_args_list]
        self.assertEqual(pairs,list(zip([c.reference for c in claims],self.m["invoices"])))
        conn.execute.return_value.fetchone.return_value=(False,)
        with self.assertRaises(t.ContractError):ct.check_invoices(conn,window)


if __name__=="__main__":
    unittest.main(verbosity=2)
