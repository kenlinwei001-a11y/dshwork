#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Proof-Carrying Ledger (PCL).

One append-only, hash-chained event log is the single substrate for:
  * independent audit       -> replay + auditor signature
  * context management      -> project(task) returns a bounded projection
  * permissions and gates   -> HMAC capability tokens + commit predicate
  * quality evaluation      -> proof debt / Q computed from events
  * failure recovery        -> signed checkpoints + replay

Stdlib only.  No network, no LLM.
"""
import argparse
import base64
import hashlib
import hmac
import json
import os
import pathlib
import secrets
import sys
import time

GENESIS = "0" * 64
SCHEMA_VERSION = "1.0"
WRITE_TYPES = {
    "task.open", "obligation.load", "evidence.attach", "claim.propose",
    "calc.verify", "conflict.register", "gap.register", "challenge.raise",
}
COMMIT_TYPES = {"commit"}
AUDIT_TYPES = {"audit.sign"}
ALL_TYPES = WRITE_TYPES | COMMIT_TYPES | AUDIT_TYPES


def _canon(value):
    return json.dumps(value, ensure_ascii=False, sort_keys=True,
                      separators=(",", ":"))


def _sha(text):
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def _b64(raw):
    return base64.urlsafe_b64encode(raw).decode("ascii").rstrip("=")


def _unb64(text):
    pad = "=" * (-len(text) % 4)
    return base64.urlsafe_b64decode((text + pad).encode("ascii"))


def _sign(secret, payload):
    return hmac.new(secret.encode("utf-8"), _canon(payload).encode("utf-8"),
                    hashlib.sha256).hexdigest()


class LedgerError(Exception):
    def __init__(self, code, message, detail=None):
        super().__init__(message)
        self.code = code
        self.message = message
        self.detail = detail or {}


class Ledger:
    def __init__(self, directory):
        self.dir = pathlib.Path(directory)
        self.path = self.dir / "ledger.jsonl"
        self.keys_path = self.dir / "keys.json"
        self.checkpoint_dir = self.dir / "checkpoints"

    # ------------------------------------------------------------------ keys
    def init(self):
        self.dir.mkdir(parents=True, exist_ok=True)
        self.checkpoint_dir.mkdir(parents=True, exist_ok=True)
        if not self.keys_path.is_file():
            keys = {"lead": secrets.token_hex(32),
                    "auditor": secrets.token_hex(32)}
            self.keys_path.write_text(json.dumps(keys), encoding="utf-8")
            try:
                os.chmod(self.keys_path, 0o600)
            except OSError:
                pass
        self.path.touch(exist_ok=True)
        return {"ok": True, "dir": str(self.dir)}

    def keys(self):
        if not self.keys_path.is_file():
            raise LedgerError("E_LEDGER_UNINITIALIZED", "run init first",
                              {"dir": str(self.dir)})
        return json.loads(self.keys_path.read_text(encoding="utf-8"))

    # ------------------------------------------------------------ capability
    def issue_capability(self, role, task, section, actor, actions, ttl=3600):
        keys = self.keys()
        if role not in keys:
            raise LedgerError("E_ROLE_UNKNOWN", "unknown role %r" % role)
        if isinstance(actions, str):
            actions = [actions]
        body = {
            "role": role, "task": str(task), "section": str(section),
            "actor": str(actor), "actions": sorted(set(actions)),
            "exp": int(time.time()) + int(ttl),
            "nonce": secrets.token_hex(8),
        }
        raw = _canon(body).encode("utf-8")
        token = _b64(raw) + "." + _sign(keys[role], body)
        return token

    def verify_capability(self, token, task, section, action, actor=None):
        try:
            encoded, signature = str(token).split(".", 1)
            body = json.loads(_unb64(encoded).decode("utf-8"))
        except Exception as exc:
            raise LedgerError("E_CAP_INVALID", "malformed capability: %s" % exc)
        role = body.get("role")
        keys = self.keys()
        if role not in keys:
            raise LedgerError("E_CAP_ROLE", "unknown capability role %r" % role)
        if not hmac.compare_digest(_sign(keys[role], body), signature):
            raise LedgerError("E_CAP_SIGNATURE", "capability signature mismatch")
        if int(body.get("exp", 0)) < int(time.time()):
            raise LedgerError("E_CAP_EXPIRED", "capability expired")
        if str(body.get("task")) != str(task):
            raise LedgerError("E_CAP_TASK", "capability task mismatch")
        if str(body.get("section")) != str(section) and body.get("section") != "*":
            raise LedgerError("E_CAP_SECTION", "capability section mismatch")
        if action not in (body.get("actions") or []):
            raise LedgerError("E_CAP_ACTION", "capability lacks action %r" % action)
        if actor is not None and str(body.get("actor")) != str(actor):
            raise LedgerError("E_CAP_ACTOR", "capability actor mismatch")
        return body

    # --------------------------------------------------------------- events
    def events(self):
        if not self.path.is_file():
            return []
        out = []
        for line in self.path.read_text(encoding="utf-8").splitlines():
            line = line.strip()
            if line:
                out.append(json.loads(line))
        return out

    def last(self):
        events = self.events()
        return events[-1] if events else None

    def verify_chain(self):
        errors = []
        prev = GENESIS
        for index, event in enumerate(self.events(), 1):
            body = {k: v for k, v in event.items() if k != "hash"}
            expected = _sha(_canon({"prev_hash": event.get("prev_hash"),
                                    "event": body}))
            if event.get("seq") != index:
                errors.append({"seq": index, "code": "E_SEQ",
                               "message": "expected seq %d" % index})
            if event.get("prev_hash") != prev:
                errors.append({"seq": index, "code": "E_PREV_HASH",
                               "message": "prev_hash mismatch"})
            if event.get("hash") != expected:
                errors.append({"seq": index, "code": "E_HASH",
                               "message": "event hash mismatch"})
            prev = event.get("hash")
        return {"ok": not errors, "events": len(self.events()), "errors": errors}

    def _append(self, event_type, task, section, actor, payload, capability,
                evidence_refs=None, obligation_refs=None,
                projection_hash=None):
        if event_type not in ALL_TYPES:
            raise LedgerError("E_EVENT_TYPE", "unknown event type %r" % event_type)
        if event_type in WRITE_TYPES:
            self.verify_capability(capability, task, section, "write", actor)
        elif event_type in COMMIT_TYPES:
            self.verify_capability(capability, task, section, "commit", actor)
        elif event_type in AUDIT_TYPES:
            self.verify_capability(capability, task, section, "audit", actor)

        if event_type in {"claim.propose", "commit"}:
            current = self.project(task)["projection_hash"]
            if not projection_hash:
                raise LedgerError("E_PROJECTION_REQUIRED",
                                  "projection_hash required for %s" % event_type)
            if projection_hash != current:
                raise LedgerError("E_PROJECTION_STALE",
                                  "projection_hash is stale; re-project first",
                                  {"expected": current,
                                   "provided": projection_hash})

        events = self.events()
        prev = events[-1]["hash"] if events else GENESIS
        body = {
            "schema_version": SCHEMA_VERSION,
            "seq": len(events) + 1,
            "ts": time.strftime("%Y-%m-%dT%H:%M:%S%z"),
            "task_id": str(task),
            "section": str(section),
            "actor": str(actor),
            "type": event_type,
            "payload": payload or {},
            "evidence_refs": sorted(set(evidence_refs or [])),
            "obligation_refs": sorted(set(obligation_refs or [])),
            "projection_hash": projection_hash,
            "prev_hash": prev,
        }
        event = dict(body)
        event["hash"] = _sha(_canon({"prev_hash": prev, "event": body}))
        with self.path.open("a", encoding="utf-8") as fh:
            fh.write(_canon(event) + "\n")
        return event

    # ------------------------------------------------------------ projections
    def project(self, task):
        events = [e for e in self.events() if e.get("task_id") == str(task)]
        obligations = {}
        claims = {}
        evidence = {}
        calcs = {}
        conflicts = {}
        gaps = {}
        challenges = {}
        commits = []
        audits = []
        for event in events:
            payload = event.get("payload") or {}
            event_type = event.get("type")
            if event_type == "obligation.load":
                for item in payload.get("obligations") or []:
                    oid = item.get("id")
                    if oid:
                        obligations[oid] = {
                            "id": oid,
                            "section": item.get("section", event.get("section")),
                            "required_questions": item.get("required_questions") or [],
                            "acceptable_evidence": item.get("acceptable_evidence") or [],
                            "status": "open",
                        }
            elif event_type == "evidence.attach":
                eid = payload.get("evidence_id")
                if eid:
                    evidence[eid] = {
                        "id": eid,
                        "source": payload.get("source"),
                        "resolved": bool(payload.get("resolved")),
                    }
            elif event_type == "calc.verify":
                cid = payload.get("calc_id")
                if cid:
                    calcs[cid] = {"id": cid, "status": payload.get("status")}
            elif event_type == "claim.propose":
                cid = payload.get("claim_id")
                if cid:
                    claims[cid] = {
                        "id": cid,
                        "text": payload.get("text", ""),
                        "status": payload.get("status", "supported"),
                        "evidence_refs": event.get("evidence_refs") or [],
                        "obligation_refs": event.get("obligation_refs") or [],
                        "calculation_refs": payload.get("calculation_refs") or [],
                        "standard_refs": payload.get("standard_refs") or [],
                        "gap_refs": payload.get("gap_refs") or [],
                        "reasoning": payload.get("reasoning", ""),
                    }
            elif event_type == "conflict.register":
                cid = payload.get("conflict_id")
                if cid:
                    conflicts[cid] = {"id": cid,
                                      "disclosed": bool(payload.get("disclosed"))}
            elif event_type == "gap.register":
                gid = payload.get("gap_id")
                if gid:
                    gaps[gid] = {
                        "id": gid, "owner": payload.get("owner", ""),
                        "stage": payload.get("stage", ""),
                        "disclosed": bool(payload.get("disclosed")),
                    }
            elif event_type == "challenge.raise":
                cid = payload.get("challenge_id")
                if cid:
                    challenges[cid] = {"id": cid,
                                       "resolved": bool(payload.get("resolved"))}
            elif event_type == "commit":
                commits.append(event)
            elif event_type == "audit.sign":
                audits.append(event)

        blockers = []
        # claims: supported requires a resolvable support edge
        for claim in claims.values():
            supports = (claim["evidence_refs"] + claim["calculation_refs"]
                        + claim["standard_refs"])
            if claim["status"] == "supported" and not supports:
                blockers.append({"code": "E_CLAIM_UNSUPPORTED",
                                 "where": claim["id"],
                                 "message": "supported claim has no evidence/calc/standard"})
            for ref in claim["evidence_refs"]:
                item = evidence.get(ref)
                if item is None:
                    blockers.append({"code": "E_EVIDENCE_UNKNOWN", "where": ref,
                                     "message": "evidence not attached in ledger"})
                elif not item["resolved"]:
                    blockers.append({"code": "E_EVIDENCE_UNRESOLVED", "where": ref,
                                     "message": "evidence source unresolved"})
            for ref in claim["calculation_refs"]:
                item = calcs.get(ref)
                if item is None or item.get("status") != "ok":
                    blockers.append({"code": "E_CALC_UNVERIFIED", "where": ref,
                                     "message": "calculation not verified ok"})

        # obligations: discharged by a supported claim carrying the obligation ref
        for obligation in obligations.values():
            related = [c for c in claims.values()
                       if obligation["id"] in c["obligation_refs"]]
            if any(c["status"] == "supported" for c in related):
                supported = [c for c in related if c["status"] == "supported"]
                if all(any(r in evidence and evidence[r]["resolved"]
                           for r in c["evidence_refs"]) or c["calculation_refs"]
                       or c["standard_refs"] for c in supported):
                    obligation["status"] = "discharged"
                else:
                    obligation["status"] = "partial"
            elif related:
                obligation["status"] = "partial"
            else:
                obligation["status"] = "open"

        for conflict in conflicts.values():
            if not conflict["disclosed"]:
                blockers.append({"code": "E_CONFLICT_UNDISCLOSED",
                                 "where": conflict["id"],
                                 "message": "conflict not disclosed"})
        for gap in gaps.values():
            if not gap["owner"] or not gap["stage"]:
                blockers.append({"code": "E_GAP_OWNER_STAGE", "where": gap["id"],
                                 "message": "gap needs owner and stage"})
            if not gap["disclosed"]:
                blockers.append({"code": "E_GAP_UNDISCLOSED", "where": gap["id"],
                                 "message": "gap not disclosed"})
        for challenge in challenges.values():
            if not challenge["resolved"]:
                blockers.append({"code": "E_CHALLENGE_UNRESOLVED",
                                 "where": challenge["id"],
                                 "message": "challenge not resolved"})
        for obligation in obligations.values():
            if obligation["status"] == "open":
                blockers.append({"code": "E_OBLIGATION_OPEN",
                                 "where": obligation["id"],
                                 "message": "obligation has no claim"})
            elif obligation["status"] == "partial":
                blockers.append({"code": "E_OBLIGATION_PARTIAL",
                                 "where": obligation["id"],
                                 "message": "obligation only partially supported"})

        debt = 0
        debt += sum(1 for o in obligations.values() if o["status"] == "open")
        debt += sum(0.5 for o in obligations.values() if o["status"] == "partial")
        debt += sum(1 for c in claims.values()
                    if c["status"] == "supported"
                    and not (c["evidence_refs"] or c["calculation_refs"]
                             or c["standard_refs"]))
        debt += sum(1 for c in claims.values() if c["status"] == "partial")
        debt += sum(1 for e in evidence.values() if not e["resolved"])
        debt += sum(1 for c in conflicts.values() if not c["disclosed"])
        debt += sum(1 for g in gaps.values()
                    if not g["owner"] or not g["stage"] or not g["disclosed"])
        debt += sum(1 for c in challenges.values() if not c["resolved"])
        denominator = (len(obligations) + len(claims) + len(conflicts)
                       + len(gaps) + len(challenges))
        if denominator == 0:
            blockers.append({"code": "E_NO_OBLIGATIONS", "where": task,
                             "message": "load at least one obligation"})
        quality = max(0.0, 1.0 - (debt / denominator)) if denominator else 0.0
        projection = {
            "task": str(task),
            "last_seq": events[-1]["seq"] if events else 0,
            "obligations": sorted(obligations.values(), key=lambda x: x["id"]),
            "claims": sorted(claims.values(), key=lambda x: x["id"]),
            "evidence": sorted(evidence.values(), key=lambda x: x["id"]),
            "calculations": sorted(calcs.values(), key=lambda x: x["id"]),
            "conflicts": sorted(conflicts.values(), key=lambda x: x["id"]),
            "gaps": sorted(gaps.values(), key=lambda x: x["id"]),
            "challenges": sorted(challenges.values(), key=lambda x: x["id"]),
            "proof_debt": round(debt, 4),
            "quality": round(quality, 6),
            "gate_pass": not blockers,
            "blockers": blockers,
            "commits": len(commits),
            "audits": len(audits),
        }
        projection["projection_hash"] = _sha(_canon(projection))
        return projection

    def gate(self, task):
        projection = self.project(task)
        return {
            "ok": projection["gate_pass"],
            "task": str(task),
            "projection_hash": projection["projection_hash"],
            "proof_debt": projection["proof_debt"],
            "quality": projection["quality"],
            "blockers": projection["blockers"],
        }

    def commit(self, task, section, actor, capability):
        projection = self.project(task)
        if not projection["gate_pass"]:
            raise LedgerError("E_GATE_BLOCKED", "proof debt is not zero",
                              {"blockers": projection["blockers"],
                               "proof_debt": projection["proof_debt"]})
        return self._append(
            "commit", task, section, actor,
            {"projection_hash": projection["projection_hash"],
             "proof_debt": projection["proof_debt"],
             "quality": projection["quality"]},
            capability, projection_hash=projection["projection_hash"],
        )

    def audit(self, task, capability=None, actor="auditor"):
        chain = self.verify_chain()
        if not chain["ok"]:
            raise LedgerError("E_CHAIN_INVALID", "ledger hash chain invalid",
                              chain)
        projection = self.project(task)
        verdict = "PASS" if projection["gate_pass"] and projection["commits"] else "FAIL"
        result = {
            "ok": verdict == "PASS",
            "task": str(task),
            "audited_seq": projection["last_seq"],
            "projection_hash": projection["projection_hash"],
            "proof_debt": projection["proof_debt"],
            "quality": projection["quality"],
            "verdict": verdict,
            "blockers": projection["blockers"],
        }
        if capability is not None:
            keys = self.keys()
            result["signature"] = _sign(keys["auditor"], result)
            self._append(
                "audit.sign", task, "*", actor,
                result, capability,
            )
        return result

    def checkpoint(self, task, capability, actor="auditor"):
        projection = self.project(task)
        last = self.last()
        payload = {
            "task": str(task),
            "seq": projection["last_seq"],
            "event_hash": last["hash"] if last else GENESIS,
            "projection_hash": projection["projection_hash"],
            "proof_debt": projection["proof_debt"],
            "quality": projection["quality"],
            "ts": time.strftime("%Y-%m-%dT%H:%M:%S%z"),
        }
        self.verify_capability(capability, task, "*", "audit", actor)
        payload["signature"] = _sign(self.keys()["auditor"], payload)
        self.checkpoint_dir.mkdir(parents=True, exist_ok=True)
        path = self.checkpoint_dir / ("%06d.json" % payload["seq"])
        path.write_text(json.dumps(payload, ensure_ascii=False, indent=2),
                        encoding="utf-8")
        return payload

    def recover(self, checkpoint_seq=None):
        chain = self.verify_chain()
        if not chain["ok"]:
            raise LedgerError("E_CHAIN_INVALID", "ledger hash chain invalid",
                              chain)
        events = self.events()
        points = sorted(self.checkpoint_dir.glob("*.json")) if self.checkpoint_dir.is_dir() else []
        chosen = None
        for path in points:
            try:
                item = json.loads(path.read_text(encoding="utf-8"))
            except Exception:
                continue
            if checkpoint_seq is not None and int(item.get("seq", 0)) > int(checkpoint_seq):
                continue
            if chosen is None or int(item.get("seq", 0)) > int(chosen.get("seq", 0)):
                chosen = item
        if chosen:
            provided = chosen.get("signature")
            unsigned = {k: v for k, v in chosen.items() if k != "signature"}
            expected = _sign(self.keys()["auditor"], unsigned)
            if not provided or not hmac.compare_digest(provided, expected):
                raise LedgerError("E_CHECKPOINT_SIGNATURE",
                                  "checkpoint signature mismatch")
            seq = int(chosen.get("seq", 0))
            if seq:
                event = next((e for e in events if int(e.get("seq", 0)) == seq), None)
                if event is None or event.get("hash") != chosen.get("event_hash"):
                    raise LedgerError("E_CHECKPOINT_HASH",
                                      "checkpoint event hash mismatch")
        start = int(chosen.get("seq", 0)) if chosen else 0
        replay = [e for e in events if int(e.get("seq", 0)) > start]
        return {
            "ok": True,
            "checkpoint": chosen,
            "from_seq": start,
            "to_seq": events[-1]["seq"] if events else 0,
            "replay_events": len(replay),
            "projections": sorted({e.get("task_id") for e in replay}),
        }


# ---------------------------------------------------------------------------
# CLI
# ---------------------------------------------------------------------------

def _print(value):
    print(json.dumps(value, ensure_ascii=False, indent=2))
    return 0 if (not isinstance(value, dict) or value.get("ok", True)) else 1


def _load_payload(text):
    if not text:
        return {}
    value = json.loads(text)
    if not isinstance(value, dict):
        raise SystemExit("payload must be a JSON object")
    return value


def main(argv=None):
    parser = argparse.ArgumentParser(description="Proof-Carrying Ledger")
    sub = parser.add_subparsers(dest="command", required=True)

    p = sub.add_parser("init"); p.add_argument("--dir", required=True)
    p = sub.add_parser("issue-cap")
    p.add_argument("--dir", required=True); p.add_argument("--role", required=True)
    p.add_argument("--task", required=True); p.add_argument("--section", required=True)
    p.add_argument("--actor", required=True); p.add_argument("--actions", required=True)
    p.add_argument("--ttl", type=int, default=3600)
    p = sub.add_parser("append")
    p.add_argument("--dir", required=True); p.add_argument("--task", required=True)
    p.add_argument("--section", required=True); p.add_argument("--actor", required=True)
    p.add_argument("--type", required=True, choices=sorted(ALL_TYPES))
    p.add_argument("--cap", required=True); p.add_argument("--payload", default="{}")
    p.add_argument("--evidence-ref", action="append", default=[])
    p.add_argument("--obligation-ref", action="append", default=[])
    p.add_argument("--projection-hash")
    p = sub.add_parser("project")
    p.add_argument("--dir", required=True); p.add_argument("--task", required=True)
    p = sub.add_parser("gate")
    p.add_argument("--dir", required=True); p.add_argument("--task", required=True)
    p = sub.add_parser("commit")
    p.add_argument("--dir", required=True); p.add_argument("--task", required=True)
    p.add_argument("--section", required=True); p.add_argument("--actor", default="lead")
    p.add_argument("--cap", required=True)
    p = sub.add_parser("audit")
    p.add_argument("--dir", required=True); p.add_argument("--task", required=True)
    p.add_argument("--cap"); p.add_argument("--actor", default="auditor")
    p = sub.add_parser("checkpoint")
    p.add_argument("--dir", required=True); p.add_argument("--task", required=True)
    p.add_argument("--cap", required=True); p.add_argument("--actor", default="auditor")
    p = sub.add_parser("recover")
    p.add_argument("--dir", required=True); p.add_argument("--seq", type=int)
    p = sub.add_parser("verify")
    p.add_argument("--dir", required=True)
    p = sub.add_parser("metrics")
    p.add_argument("--dir", required=True); p.add_argument("--task", required=True)

    args = parser.parse_args(argv)
    try:
        ledger = Ledger(args.dir)
        if args.command == "init":
            return _print(ledger.init())
        if args.command == "issue-cap":
            token = ledger.issue_capability(
                args.role, args.task, args.section, args.actor,
                [x for x in args.actions.split(",") if x], args.ttl)
            return _print({"ok": True, "capability": token})
        if args.command == "append":
            event = ledger._append(
                args.type, args.task, args.section, args.actor,
                _load_payload(args.payload), args.cap,
                evidence_refs=args.evidence_ref,
                obligation_refs=args.obligation_ref,
                projection_hash=args.projection_hash)
            return _print({"ok": True, "event": event})
        if args.command == "project":
            return _print(ledger.project(args.task))
        if args.command == "gate":
            return _print(ledger.gate(args.task))
        if args.command == "commit":
            return _print({"ok": True, "event": ledger.commit(
                args.task, args.section, args.actor, args.cap)})
        if args.command == "audit":
            return _print(ledger.audit(args.task, args.cap, args.actor))
        if args.command == "checkpoint":
            return _print(ledger.checkpoint(args.task, args.cap, args.actor))
        if args.command == "recover":
            return _print(ledger.recover(args.seq))
        if args.command == "verify":
            return _print(ledger.verify_chain())
        if args.command == "metrics":
            p = ledger.project(args.task)
            return _print({"ok": True, "task": args.task,
                           "quality": p["quality"], "proof_debt": p["proof_debt"],
                           "gate_pass": p["gate_pass"],
                           "blockers": p["blockers"]})
    except LedgerError as exc:
        return _print({"ok": False, "error_code": exc.code,
                       "error": exc.message, "detail": exc.detail})
    return 2


if __name__ == "__main__":
    sys.exit(main())
