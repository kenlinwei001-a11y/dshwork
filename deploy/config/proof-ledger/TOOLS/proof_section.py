#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Seed a Proof-Carrying Ledger from an existing 5.3 section (read-only).

Reads `_applicability/5.3.json`, `_claim_graph/5.3.json` and the body; writes
only inside the supplied ledger directory.  This is a demonstration of the
runtime quality projection on real artifacts, not a replacement for the
production pipeline.
"""
import argparse
import json
import pathlib
import sys

HERE = pathlib.Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import proof_ledger as pl  # noqa: E402




def load(path):
    return json.loads(pathlib.Path(path).read_text(encoding="utf-8"))


def main(argv=None):
    parser = argparse.ArgumentParser()
    parser.add_argument("--project", required=True)
    parser.add_argument("--section", default="5.3")
    parser.add_argument("--ledger", required=True)
    args = parser.parse_args(argv)

    project = pathlib.Path(args.project).resolve()
    section = str(args.section)
    task = "T-" + section
    ledger = pl.Ledger(args.ledger)
    ledger.init()
    write = ledger.issue_capability("lead", task, section, "seeder", ["write"])
    commit = ledger.issue_capability("lead", task, section, "lead", ["commit"])
    audit = ledger.issue_capability("auditor", task, "*", "auditor", ["audit"])

    app = load(project / "_applicability" / (section + ".json"))
    graph = load(project / "_claim_graph" / (section + ".json"))
    body_path = project / "teams" / "write" / (section + ".md")
    body = body_path.read_text(encoding="utf-8") if body_path.is_file() else ""

    ledger._append("task.open", task, section, "seeder",
                   {"project": str(project), "body_sha256": None}, write)

    obligations = []
    for clause in app.get("clauses") or []:
        clause_no = clause.get("clause_no")
        if not clause_no:
            continue
        obligations.append({
            "id": "O-" + str(clause_no),
            "section": section,
            "required_questions": [clause.get("clause_text") or clause_no],
            "acceptable_evidence": ["P-id", "standard clause", "calculation", "gap"],
        })
    ledger._append("obligation.load", task, section, "seeder",
                   {"obligations": obligations}, write)

    attached = set()
    for item in app.get("evidence") or []:
        eid = item.get("id")
        if not eid or eid in attached:
            continue
        attached.add(eid)
        source = item.get("source")
        resolved = bool(source and (project / str(source)).is_file())
        ledger._append("evidence.attach", task, section, "seeder",
                       {"evidence_id": eid, "source": source,
                        "resolved": resolved}, write)

    # DB P-ids are real evidence too; attach them as resolved to the DB.
    db_path = project / "报告上下文.db"
    if db_path.is_file():
        import sqlite3
        conn = sqlite3.connect("file:%s?mode=ro" % db_path, uri=True)
        try:
            for (pid,) in conn.execute(
                    "select distinct pid from slots where pid is not null and trim(pid)!=''"):
                if pid in attached:
                    continue
                attached.add(pid)
                ledger._append("evidence.attach", task, section, "seeder",
                               {"evidence_id": pid, "source": "报告上下文.db",
                                "resolved": True}, write)
        finally:
            conn.close()

    calc_path = project / "_calculations" / (section + ".json")
    if calc_path.is_file():
        bundle = load(calc_path)
        records = [bundle] + list(bundle.get("related_calculations") or [])
        for record in records:
            cid = record.get("calculation_id")
            if cid:
                ledger._append("calc.verify", task, section, "seeder",
                               {"calc_id": cid, "status": record.get("status", "")},
                               write)

    for node in graph.get("nodes") or []:
        if node.get("type") != "claim":
            continue
        cid = str(node.get("id", "")).split(":", 1)[-1]
        if not cid:
            continue
        evidence_refs = [str(x).split(":", 1)[-1]
                         for x in (node.get("evidence_refs") or [])]
        calc_refs = [str(x).split(":", 1)[-1]
                     for x in (node.get("calculation_refs") or [])]
        standard_refs = [str(x) for x in (node.get("standard_refs") or [])]
        obligation_refs = []
        for ref in standard_refs:
            clause = str(ref).rsplit(":", 1)[-1]
            if clause:
                obligation_refs.append("O-" + clause)
        projection = ledger.project(task)
        ledger._append("claim.propose", task, section, "seeder", {
            "claim_id": cid,
            "text": node.get("label", ""),
            "status": node.get("status", "supported"),
            "reasoning": node.get("claim_kind", ""),
            "calculation_refs": calc_refs,
            "standard_refs": standard_refs,
        }, write, evidence_refs=evidence_refs,
            obligation_refs=obligation_refs,
            projection_hash=projection["projection_hash"])

    for item in app.get("conflicts") or []:
        cid = item.get("id")
        if cid:
            ledger._append("conflict.register", task, section, "seeder",
                           {"conflict_id": cid,
                            "disclosed": "不裁决" in body}, write)

    for item in app.get("pending") or []:
        gid = item.get("id")
        if gid:
            ledger._append("gap.register", task, section, "seeder",
                           {"gap_id": gid, "owner": item.get("owner", ""),
                            "stage": item.get("stage", ""),
                            "disclosed": "待补" in body or "待确认" in body}, write)

    result = ledger.audit(task, audit, "auditor")
    projection = ledger.project(task)
    print(json.dumps({
        "ok": True,
        "ledger": str(ledger.dir),
        "verdict": result["verdict"],
        "quality": projection["quality"],
        "proof_debt": projection["proof_debt"],
        "obligations": len(projection["obligations"]),
        "claims": len(projection["claims"]),
        "evidence": len(projection["evidence"]),
        "conflicts": len(projection["conflicts"]),
        "gaps": len(projection["gaps"]),
        "blockers": len(projection["blockers"]),
        "sample_blockers": projection["blockers"][:5],
    }, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    sys.exit(main())
