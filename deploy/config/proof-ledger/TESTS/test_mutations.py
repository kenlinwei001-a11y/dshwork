#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Evaluator self-test: mutations the proof ledger must catch."""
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


def fresh(root):
    ledger = pl.Ledger(root)
    ledger.init()
    w = ledger.issue_capability("lead", "T", "5.3", "w", ["write"])
    c = ledger.issue_capability("lead", "T", "5.3", "l", ["commit"])
    return ledger, w, c


def base(ledger, w):
    ledger._append("obligation.load", "T", "5.3", "w",
                   {"obligations": [{"id": "O-1", "section": "5.3"}]}, w)
    ledger._append("evidence.attach", "T", "5.3", "w",
                   {"evidence_id": "P-1", "source": "x", "resolved": True}, w)
    p = ledger.project("T")
    ledger._append("claim.propose", "T", "5.3", "w",
                   {"claim_id": "C-1", "text": "x", "status": "supported"},
                   w, evidence_refs=["P-1"], obligation_refs=["O-1"],
                   projection_hash=p["projection_hash"])


def codes(result):
    return {b["code"] for b in result.get("blockers") or []}


def main():
    with tempfile.TemporaryDirectory(prefix="pcl-mut-") as td:
        root = pathlib.Path(td)

        l, w, c = fresh(root / "claim-no-support")
        l._append("obligation.load", "T", "5.3", "w",
                  {"obligations": [{"id": "O-1", "section": "5.3"}]}, w)
        p = l.project("T")
        l._append("claim.propose", "T", "5.3", "w",
                  {"claim_id": "C-1", "text": "x", "status": "supported"},
                  w, obligation_refs=["O-1"], projection_hash=p["projection_hash"])
        chk("mut.claim_no_support", "E_CLAIM_UNSUPPORTED" in codes(l.gate("T")),
            l.gate("T"))

        l, w, c = fresh(root / "evidence-unresolved")
        base(l, w)
        # append a second claim with an unresolved evidence ref
        p = l.project("T")
        l._append("evidence.attach", "T", "5.3", "w",
                  {"evidence_id": "P-2", "source": "x", "resolved": False}, w)
        p = l.project("T")
        l._append("claim.propose", "T", "5.3", "w",
                  {"claim_id": "C-2", "text": "y", "status": "supported"},
                  w, evidence_refs=["P-2"], obligation_refs=["O-1"],
                  projection_hash=p["projection_hash"])
        chk("mut.evidence_unresolved", "E_EVIDENCE_UNRESOLVED" in codes(l.gate("T")),
            l.gate("T"))

        l, w, c = fresh(root / "conflict")
        l._append("obligation.load", "T", "5.3", "w",
                  {"obligations": [{"id": "O-1", "section": "5.3"}]}, w)
        l._append("conflict.register", "T", "5.3", "w",
                  {"conflict_id": "CF-1", "disclosed": False}, w)
        chk("mut.conflict", "E_CONFLICT_UNDISCLOSED" in codes(l.gate("T")),
            l.gate("T"))

        l, w, c = fresh(root / "gap")
        l._append("obligation.load", "T", "5.3", "w",
                  {"obligations": [{"id": "O-1", "section": "5.3"}]}, w)
        l._append("gap.register", "T", "5.3", "w",
                  {"gap_id": "G-1", "owner": "", "stage": "", "disclosed": True}, w)
        chk("mut.gap", "E_GAP_OWNER_STAGE" in codes(l.gate("T")), l.gate("T"))

        l, w, c = fresh(root / "calc")
        l._append("obligation.load", "T", "5.3", "w",
                  {"obligations": [{"id": "O-1", "section": "5.3"}]}, w)
        l._append("calc.verify", "T", "5.3", "w",
                  {"calc_id": "CALC-1", "status": "failed"}, w)
        p = l.project("T")
        l._append("claim.propose", "T", "5.3", "w",
                  {"claim_id": "C-1", "text": "x", "status": "supported",
                   "calculation_refs": ["CALC-1"]},
                  w, obligation_refs=["O-1"], projection_hash=p["projection_hash"])
        chk("mut.calc", "E_CALC_UNVERIFIED" in codes(l.gate("T")), l.gate("T"))

    print("asserts=%d fails=%d" % (checks, len(fails)))
    if fails:
        print("mutation checks: FAIL " + ",".join(fails))
        return 1
    print("mutation checks: PASS")
    return 0


if __name__ == "__main__":
    sys.exit(main())
