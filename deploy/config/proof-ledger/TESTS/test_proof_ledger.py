#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Tests for the Proof-Carrying Ledger (stdlib only)."""
import json
import pathlib
import sys
import tempfile

HERE = pathlib.Path(__file__).resolve()
sys.path.insert(0, str(HERE.parents[1] / "TOOLS"))
import proof_ledger as pl  # noqa: E402

checks = 0
fails = []


def chk(name, cond, detail=""):
    global checks
    checks += 1
    print("ASSERT %s: %s %s" % (name, "PASS" if cond else "FAIL", detail))
    if not cond:
        fails.append(name)


def expect_error(fn, code):
    try:
        fn()
    except pl.LedgerError as exc:
        return exc.code == code, exc.code
    except Exception as exc:  # noqa: BLE001
        return False, "%s: %s" % (type(exc).__name__, exc)
    return False, "no error"


def setup(root):
    ledger = pl.Ledger(root)
    ledger.init()
    write = ledger.issue_capability("lead", "T", "5.3", "writer", ["write"])
    commit = ledger.issue_capability("lead", "T", "5.3", "lead", ["commit"])
    audit = ledger.issue_capability("auditor", "T", "*", "auditor", ["audit"])
    return ledger, write, commit, audit


def happy_path(root):
    ledger, write, commit, audit = setup(root)
    ledger._append("task.open", "T", "5.3", "writer",
                   {"title": "test task"}, write)
    ledger._append("obligation.load", "T", "5.3", "writer",
                   {"obligations": [{"id": "O-1", "section": "5.3",
                                     "required_questions": ["q1"]}]}, write)
    ledger._append("evidence.attach", "T", "5.3", "writer",
                   {"evidence_id": "P-1", "source": "doc.md", "resolved": True},
                   write)
    projection = ledger.project("T")
    ledger._append("claim.propose", "T", "5.3", "writer",
                   {"claim_id": "C-1", "text": "q1 已论证", "status": "supported",
                    "reasoning": "because"},
                   write, evidence_refs=["P-1"], obligation_refs=["O-1"],
                   projection_hash=projection["projection_hash"])
    return ledger, write, commit, audit


def main():
    with tempfile.TemporaryDirectory(prefix="pcl-") as td:
        root = pathlib.Path(td)
        ledger, write, commit, audit = happy_path(root / "happy")
        gate = ledger.gate("T")
        chk("happy.gate", gate["ok"], gate)
        chk("happy.debt", gate["proof_debt"] == 0, gate)
        chk("happy.q", gate["quality"] == 1.0, gate)
        chk("happy.chain", ledger.verify_chain()["ok"], ledger.verify_chain())
        created = ledger.commit("T", "5.3", "lead", commit)
        chk("happy.commit", created["type"] == "commit", created["type"])
        audited = ledger.audit("T", audit, "auditor")
        chk("happy.audit", audited["verdict"] == "PASS", audited)
        chk("happy.audit_sig", bool(audited.get("signature")), audited)
        chk("happy.audit_event", ledger.verify_chain()["ok"], ledger.verify_chain())

        # checkpoint + recovery
        cp = ledger.checkpoint("T", audit, "auditor")
        ledger._append("challenge.raise", "T", "5.3", "writer",
                       {"challenge_id": "CH-1", "resolved": False}, write)
        rec = ledger.recover(cp["seq"])
        chk("recover.seq", rec["from_seq"] == cp["seq"], rec)
        chk("recover.replay", rec["replay_events"] == 1, rec)
        chk("recover.chain", ledger.verify_chain()["ok"], ledger.verify_chain())

        # tamper detection
        tampered = root / "tampered"
        ledger2, w2, c2, a2 = happy_path(tampered)
        lines = ledger2.path.read_text(encoding="utf-8").splitlines()
        event = json.loads(lines[1])
        event["payload"]["obligations"][0]["required_questions"] = ["tampered"]
        lines[1] = json.dumps(event, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
        ledger2.path.write_text("\n".join(lines) + "\n", encoding="utf-8")
        chk("tamper.chain", not ledger2.verify_chain()["ok"], ledger2.verify_chain())

        # no capability
        ledger3, w3, c3, a3 = setup(root / "nocap")
        ok, code = expect_error(
            lambda: ledger3._append("task.open", "T", "5.3", "writer", {}, "bad"),
            "E_CAP_INVALID")
        chk("cap.invalid", ok, code)

        # wrong task capability
        other = ledger3.issue_capability("lead", "OTHER", "5.3", "writer", ["write"])
        ok, code = expect_error(
            lambda: ledger3._append("task.open", "T", "5.3", "writer", {}, other),
            "E_CAP_TASK")
        chk("cap.task", ok, code)

        # stale projection
        ledger4, w4, c4, a4 = happy_path(root / "stale")
        stale = ledger4.project("T")["projection_hash"]
        ledger4._append("evidence.attach", "T", "5.3", "writer",
                        {"evidence_id": "P-2", "source": "doc.md", "resolved": True}, w4)
        ok, code = expect_error(
            lambda: ledger4._append("claim.propose", "T", "5.3", "writer",
                                    {"claim_id": "C-2", "text": "x", "status": "supported"},
                                    w4, evidence_refs=["P-2"], obligation_refs=["O-1"],
                                    projection_hash=stale),
            "E_PROJECTION_STALE")
        chk("projection.stale", ok, code)

        # debt blocks commit
        ledger5, w5, c5, a5 = setup(root / "debt")
        ledger5._append("obligation.load", "T", "5.3", "writer",
                        {"obligations": [{"id": "O-OPEN", "section": "5.3"}]}, w5)
        gate5 = ledger5.gate("T")
        chk("debt.gate", not gate5["ok"], gate5)
        ok, code = expect_error(lambda: ledger5.commit("T", "5.3", "lead", c5),
                                "E_GATE_BLOCKED")
        chk("debt.commit", ok, code)

        # audit requires auditor capability
        ledger6, w6, c6, a6 = happy_path(root / "auditcap")
        ledger6.commit("T", "5.3", "lead", c6)
        wrong = ledger6.issue_capability("lead", "T", "*", "writer", ["write"])
        ok, code = expect_error(lambda: ledger6.audit("T", wrong, "writer"),
                                "E_CAP_ACTION")
        chk("audit.cap", ok, code)
        unsigned = ledger6.audit("T")
        chk("audit.unsigned", "signature" not in unsigned, unsigned)

        # checkpoint tamper is detected
        ledger7, w7, c7, a7 = happy_path(root / "checkpoint-tamper")
        ledger7.commit("T", "5.3", "lead", c7)
        cp7 = ledger7.checkpoint("T", a7, "auditor")
        path = ledger7.checkpoint_dir / ("%06d.json" % cp7["seq"])
        changed = json.loads(path.read_text(encoding="utf-8"))
        changed["quality"] = 0.0
        path.write_text(json.dumps(changed), encoding="utf-8")
        ok, code = expect_error(lambda: ledger7.recover(cp7["seq"]),
                                "E_CHECKPOINT_SIGNATURE")
        chk("checkpoint.tamper", ok, code)

    print("asserts=%d fails=%d" % (checks, len(fails)))
    if fails:
        print("proof ledger: FAIL " + ",".join(fails))
        return 1
    print("proof ledger: PASS")
    return 0


if __name__ == "__main__":
    sys.exit(main())
