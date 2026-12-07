#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Agent-facing proof ledger helper.

Commands:
  seed   --project P --section S [--ledger DIR] [--mode observe|warn|block]
  append --project P --section S --claims FILE [--ledger DIR] [--actor A]
  gate   --project P --section S [--ledger DIR]
  status --project P --section S [--ledger DIR]

The claims file is a JSON array (or {"claims": [...]}) of:
  {claim_id, claim, obligation_refs, evidence_refs, calculation_refs,
   standard_refs, status, reasoning, text_span}
"""
import argparse
import json
import pathlib
import sqlite3
import subprocess
import sys

HERE = pathlib.Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import proof_ledger as pl  # noqa: E402
import proof_section  # noqa: E402


def ledger_dir(project, explicit=None):
    return pathlib.Path(explicit) if explicit else pathlib.Path(project) / ".proof-ledger"


def ensure_mode(directory, mode):
    path = pathlib.Path(directory) / "mode"
    if mode:
        path.write_text(mode.strip() + "\n", encoding="utf-8")
    return path.read_text(encoding="utf-8").strip() if path.is_file() else "observe"


def evidence_refs(claim):
    return [str(x).split(":", 1)[-1] for x in (claim.get("evidence_refs") or [])]


def load_claims(path):
    data = json.loads(pathlib.Path(path).read_text(encoding="utf-8"))
    if isinstance(data, dict):
        data = data.get("claims") or []
    if not isinstance(data, list):
        raise SystemExit("claims file must be a JSON array")
    return data


def append_claims(project, section, claims_path, directory, actor):
    project = pathlib.Path(project).resolve()
    ledger = pl.Ledger(directory)
    ledger.init()
    task = "T-" + section
    cap = ledger.issue_capability("lead", task, section, actor, ["write"], ttl=8 * 3600)
    already = {e["payload"].get("evidence_id")
               for e in ledger.events() if e.get("type") == "evidence.attach"}
    db_path = project / "报告上下文.db"
    known_pids = set()
    if db_path.is_file():
        conn = sqlite3.connect("file:%s?mode=ro" % db_path, uri=True)
        try:
            known_pids = {r[0] for r in conn.execute(
                "select distinct pid from slots where pid is not null and trim(pid)!=''")}
        finally:
            conn.close()

    appended = 0
    for claim in load_claims(claims_path):
        refs = evidence_refs(claim)
        for ref in refs:
            if ref in already:
                continue
            if ref in known_pids:
                ledger._append("evidence.attach", task, section, actor,
                               {"evidence_id": ref, "source": "报告上下文.db",
                                "resolved": True}, cap)
                already.add(ref)
        projection = ledger.project(task)
        ledger._append(
            "claim.propose", task, section, actor,
            {"claim_id": claim.get("claim_id"),
             "text": claim.get("claim") or claim.get("text") or "",
             "status": claim.get("status", "supported"),
             "reasoning": claim.get("reasoning", ""),
             "calculation_refs": claim.get("calculation_refs") or [],
             "standard_refs": claim.get("standard_refs") or []},
            cap,
            evidence_refs=refs,
            obligation_refs=claim.get("obligation_refs") or [],
            projection_hash=projection["projection_hash"])
        appended += 1
    gate = ledger.gate(task)
    print(json.dumps({"ok": True, "appended": appended, "gate": gate},
                     ensure_ascii=False, indent=2))
    return 0


def main(argv=None):
    parser = argparse.ArgumentParser()
    sub = parser.add_subparsers(dest="command", required=True)
    p = sub.add_parser("seed")
    p.add_argument("--project", required=True); p.add_argument("--section", required=True)
    p.add_argument("--ledger"); p.add_argument("--mode", choices=["observe", "warn", "block"])
    p = sub.add_parser("append")
    p.add_argument("--project", required=True); p.add_argument("--section", required=True)
    p.add_argument("--claims", required=True); p.add_argument("--ledger")
    p.add_argument("--actor", default="chapter-writer")
    p = sub.add_parser("gate")
    p.add_argument("--project", required=True); p.add_argument("--section", required=True)
    p.add_argument("--ledger")
    p = sub.add_parser("status")
    p.add_argument("--project", required=True); p.add_argument("--section", required=True)
    p.add_argument("--ledger")
    args = parser.parse_args(argv)

    directory = ledger_dir(args.project, getattr(args, "ledger", None))
    if args.command == "seed":
        rc = proof_section.main([
            "--project", args.project, "--section", args.section,
            "--ledger", str(directory),
        ])
        ensure_mode(directory, args.mode)
        return rc
    if args.command == "append":
        return append_claims(args.project, args.section, args.claims,
                             directory, args.actor)
    ledger = pl.Ledger(directory)
    task = "T-" + args.section
    if args.command == "gate":
        result = ledger.gate(task)
        print(json.dumps(result, ensure_ascii=False, indent=2))
        return 0 if result.get("ok") else 1
    if args.command == "status":
        projection = ledger.project(task)
        print(json.dumps({"ok": True, "task": task,
                          "proof_debt": projection["proof_debt"],
                          "quality": projection["quality"],
                          "gate_pass": projection["gate_pass"],
                          "blockers": projection["blockers"][:20]},
                         ensure_ascii=False, indent=2))
        return 0
    return 2


if __name__ == "__main__":
    sys.exit(main())
