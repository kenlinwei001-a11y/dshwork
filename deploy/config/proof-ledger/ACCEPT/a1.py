#!/usr/bin/env python3
# -*- coding: utf-8 -*-
import hashlib
import json
import pathlib
import subprocess
import sys
import tempfile

LOOP = pathlib.Path(__file__).resolve().parents[1]
TOOL = LOOP / "TOOLS" / "proof_ledger.py"
SEED = LOOP / "TOOLS" / "seed_53.py"
TEST = LOOP / "TESTS" / "test_proof_ledger.py"
MUT = LOOP / "TESTS" / "test_mutations.py"
LIVE = pathlib.Path(
    "/Users/apple/workdsh/.test-runtime/preview/profiles/preview/"
    "workdsh-workbench-sources/99ba5ec22f08593c0e99949ea418d99188358c54b4c5e90bba34dc3c4ca6ad52/"
    "可研项目/loop-将台乡"
)
checks = []


def add(name, ok, detail="", points=0):
    checks.append({"id": name, "ok": bool(ok), "detail": str(detail)[:600],
                   "points": points})


def run(args):
    proc = subprocess.run([sys.executable] + [str(a) for a in args],
                          capture_output=True, text=True)
    return proc.returncode, (proc.stdout or "") + (proc.stderr or "")


def sha(path):
    return hashlib.sha256(pathlib.Path(path).read_bytes()).hexdigest()


def main():
    rc, out = run([TEST])
    add("A1.tests", rc == 0 and "proof ledger: PASS" in out, out[-1500:], 60)
    rc, out = run([MUT])
    add("A1.mutations", rc == 0 and "mutation checks: PASS" in out, out[-1500:], 20)

    before = {p: sha(LIVE / p) for p in ("报告上下文.db", "teams/write/5.3.md")}
    with tempfile.TemporaryDirectory(prefix="pcl-accept-") as td:
        ledger_dir = pathlib.Path(td) / "ledger"
        rc, out = run([SEED, "--project", LIVE, "--ledger", ledger_dir])
        add("A1.seed_rc", rc == 0, out[-1000:], 10)
        try:
            seeded = json.loads(out)
        except Exception:
            seeded = {}
        add("A1.seed_obligations", seeded.get("obligations", 0) > 0,
            seeded.get("obligations"), 5)
        add("A1.seed_q", 0 <= float(seeded.get("quality", -1)) <= 1,
            seeded.get("quality"), 5)
        rc, verify = run([TOOL, "verify", "--dir", ledger_dir])
        add("A1.chain", rc == 0 and '"ok": true' in verify, verify[-400:], 10)
        rc, gate = run([TOOL, "gate", "--dir", ledger_dir, "--task", "T-5.3"])
        gate_data = json.loads(gate) if gate.strip().startswith("{") else {}
        add("A1.gate_blocks_debt", rc != 0 and gate_data.get("ok") is False,
            gate[-400:], 5)
        rc, audit = run([TOOL, "audit", "--dir", ledger_dir, "--task", "T-5.3"])
        audit_data = json.loads(audit) if audit.strip().startswith("{") else {}
        add("A1.audit_independent", audit_data.get("verdict") in ("PASS", "FAIL"),
            audit_data.get("verdict"), 5)
    after = {p: sha(LIVE / p) for p in ("报告上下文.db", "teams/write/5.3.md")}
    add("A1.no_live_write", before == after,
        [str(p) for p in before if before[p] != after[p]], 10)

    score = sum(c["points"] for c in checks if c["ok"])
    total = sum(c["points"] for c in checks)
    result = {"score": score, "total": total, "ok": score == total,
              "checks": checks}
    (LOOP / "ACCEPT" / "a1-score.json").write_text(
        json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8")
    print(json.dumps(result, ensure_ascii=False, indent=2))
    return 0 if result["ok"] else 1


if __name__ == "__main__":
    sys.exit(main())
