#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Argument Brief / Revision validator.

Only validates structure and safety; it does not judge whether the argument is true.
"""
import argparse
import hashlib
import json
import pathlib
import re
import sys

BODY_RE = re.compile(r"<!--\s*BODY:START\s*-->(.*?)<!--\s*BODY:END\s*-->", re.S)
HEX16 = re.compile(r"^[0-9a-f]{16}$")
CLAIM_TYPES = {"necessity", "demand", "site", "scheme", "financial", "risk",
               "impact", "conclusion", "description"}


def body_sha(text):
    m = BODY_RE.search(text or "")
    body = (m.group(1) if m else text or "").strip("\n")
    return hashlib.sha256(body.encode("utf-8")).hexdigest()[:16]


def load(path):
    return json.loads(pathlib.Path(path).read_text(encoding="utf-8"))


def err(code, msg, where=""):
    return {"code": code, "message": msg, "where": where}


def brief(data):
    e = []
    required = ["schema_version", "project", "chapter", "section",
                "decision_question", "review_authority", "required_legal_items",
                "claims", "prohibited_conclusions", "acceptance_criteria",
                "created_at", "created_by"]
    for k in required:
        if k not in data or data.get(k) in (None, "", [], {}):
            e.append(err("E_FIELD_MISSING", f"missing {k}", k))
    claims = data.get("claims") or []
    if not isinstance(claims, list) or not claims:
        e.append(err("E_SCHEMA", "claims must be a non-empty array", "claims"))
        claims = []
    ids = set()
    for i, c in enumerate(claims):
        w = f"claims[{i}]"
        if not isinstance(c, dict):
            e.append(err("E_SCHEMA", "claim must be object", w)); continue
        cid = str(c.get("claim_id") or "").strip()
        if not cid:
            e.append(err("E_FIELD_MISSING", "claim_id missing", w))
        elif cid in ids:
            e.append(err("E_SCHEMA", f"duplicate claim_id {cid}", w))
        else:
            ids.add(cid)
        if not str(c.get("claim") or "").strip():
            e.append(err("E_FIELD_MISSING", "claim missing", w))
        if c.get("claim_type") not in CLAIM_TYPES:
            e.append(err("E_SCHEMA", f"invalid claim_type {c.get('claim_type')}", w))
        status = c.get("status")
        if status not in {"supported", "partial", "gap", "conflict", "not_applicable"}:
            e.append(err("E_SCHEMA", f"invalid status {status}", w))
        evidence = c.get("evidence") or []
        warrant = c.get("warrant") or {}
        if status in {"supported", "partial", "conflict"} and not evidence:
            e.append(err("E_EVIDENCE_MISSING", "evidence required", w))
        if status in {"supported", "partial"}:
            if not isinstance(warrant, dict) or not str(warrant.get("statement") or "").strip():
                e.append(err("E_WARRANT_MISSING", "warrant.statement required", w))
            if not isinstance(warrant, dict) or not str(warrant.get("source") or "").strip():
                e.append(err("E_WARRANT_MISSING", "warrant.source required", w))
        if status == "conflict" and not (c.get("conflicts") or []):
            e.append(err("E_CONFLICT_MISSING", "conflicts required for status=conflict", w))
        if not str(c.get("allowed_conclusion") or "").strip():
            e.append(err("E_FIELD_MISSING", "allowed_conclusion missing", w))
        if status == "partial" and not str(c.get("qualifier") or "").strip():
            e.append(err("E_FIELD_MISSING", "partial claim needs qualifier", w))
    legal = data.get("required_legal_items") or []
    if not legal:
        e.append(err("E_FIELD_MISSING", "required_legal_items empty", "required_legal_items"))
    for i, x in enumerate(legal):
        w = f"required_legal_items[{i}]"
        if not isinstance(x, dict):
            e.append(err("E_SCHEMA", "legal item must be object", w)); continue
        if not str(x.get("item") or "").strip():
            e.append(err("E_FIELD_MISSING", "legal item missing", w))
        if not str(x.get("source") or "").strip():
            e.append(err("E_LEGAL_SOURCE", "legal item source missing", w))
        st = x.get("status")
        if st not in {"covered", "gap", "not_applicable"}:
            e.append(err("E_SCHEMA", f"invalid legal status {st}", w))
        mapped = x.get("mapped_claim_ids") or []
        if st == "covered" and not mapped:
            e.append(err("E_LEGAL_UNMAPPED", "covered legal item has no mapped claim", w))
        for cid in mapped:
            if cid not in ids:
                e.append(err("E_LEGAL_UNMAPPED", f"mapped claim {cid} not found", w))
    if not data.get("prohibited_conclusions"):
        e.append(err("E_FIELD_MISSING", "prohibited_conclusions empty", "prohibited_conclusions"))
    # hardcoded path guard
    raw = json.dumps(data, ensure_ascii=False)
    if "/Users/apple" in raw:
        e.append(err("E_HARDCODED_PATH", "absolute user path in argument brief"))
    return e


def revision(data, body_text):
    e = []
    required = ["schema_version", "project", "section", "before_sha256",
                "after_sha256", "p_id_before", "p_id_after", "p_id_set_equal",
                "legal_items_before", "legal_items_after", "legal_coverage_preserved",
                "human_owned_conflicts", "submit_draft_ok", "section_status_after",
                "verdict", "claims"]
    for k in required:
        if k not in data:
            e.append(err("E_FIELD_MISSING", f"missing {k}", k))
    for k in ("before_sha256", "after_sha256", "section_status_after"):
        v = str(data.get(k) or "")
        if not HEX16.match(v):
            e.append(err("E_SCHEMA", f"{k} must be 16 hex", k))
    if data.get("p_id_set_equal") is not True:
        e.append(err("E_PID_SET_CHANGED", "p_id_set_equal must be true", "p_id_set_equal"))
    if data.get("legal_coverage_preserved") is not True:
        e.append(err("E_LEGAL_COVERAGE_LOST", "legal_coverage_preserved must be true",
                     "legal_coverage_preserved"))
    if data.get("human_owned_conflicts"):
        e.append(err("E_HUMAN_OWNED", "human_owned_conflicts must be empty",
                     "human_owned_conflicts"))
    if data.get("submit_draft_ok") is not True:
        e.append(err("E_SUBMIT_GATE", "submit_draft_ok must be true", "submit_draft_ok"))
    if data.get("after_sha256") != data.get("section_status_after"):
        e.append(err("E_BODY_HASH_MISMATCH",
                     "section_status_after must equal after_sha256", "section_status_after"))
    if data.get("verdict") not in {"revised", "no_change", "blocked"}:
        e.append(err("E_VERDICT_INVALID", "invalid verdict", "verdict"))
    claims = data.get("claims") or []
    if not isinstance(claims, list) or not claims:
        e.append(err("E_CLAIM_MISSING", "claims mapping required", "claims"))
        claims = []
    seen = set()
    for i, c in enumerate(claims):
        w = f"claims[{i}]"
        if not isinstance(c, dict):
            e.append(err("E_SCHEMA", "claim mapping must be object", w)); continue
        cid = str(c.get("claim_id") or "").strip()
        if not cid:
            e.append(err("E_FIELD_MISSING", "claim_id missing", w))
        elif cid in seen:
            e.append(err("E_SCHEMA", f"duplicate claim_id {cid}", w))
        else:
            seen.add(cid)
        st = c.get("status")
        if st not in {"supported", "partial", "gap", "conflict", "not_applicable"}:
            e.append(err("E_SCHEMA", f"invalid claim status {st}", w))
        anchors = c.get("paragraph_anchors")
        if anchors is None:
            anchors = []
        if not isinstance(anchors, list):
            e.append(err("E_SCHEMA", "paragraph_anchors must be an array", w))
            anchors = []
        if st in {"supported", "partial"} and not anchors:
            e.append(err("E_CLAIM_UNMAPPED", "supported/partial claim needs paragraph_anchors", w))
        for a in anchors:
            # bool is an int subclass in Python; reject it explicitly.
            if isinstance(a, bool) or not isinstance(a, (int, str)):
                e.append(err("E_SCHEMA", "paragraph_anchor must be int/string", w))
            elif isinstance(a, str) and not a.strip():
                e.append(err("E_SCHEMA", "paragraph_anchor must not be empty", w))
        for key in ("evidence_used", "deviations"):
            if key in c and not isinstance(c.get(key), list):
                e.append(err("E_SCHEMA", f"{key} must be an array", w))
        if "warrant_used" in c and not isinstance(c.get("warrant_used"), str):
            e.append(err("E_SCHEMA", "warrant_used must be a string", w))
    if body_text is not None:
        actual = body_sha(body_text)
        if data.get("after_sha256") != actual:
            e.append(err("E_BODY_HASH_MISMATCH",
                         f"after_sha256={data.get('after_sha256')} actual={actual}", "after_sha256"))
    return e


def main(argv):
    ap = argparse.ArgumentParser()
    sub = ap.add_subparsers(dest="cmd", required=True)
    b = sub.add_parser("validate-brief"); b.add_argument("path")
    r = sub.add_parser("validate-revision"); r.add_argument("path"); r.add_argument("--body")
    a = ap.parse_args(argv)
    try:
        data = load(a.path)
    except Exception as exc:
        print(json.dumps({"ok": False, "errors": [err("E_SCHEMA", str(exc))]},
                         ensure_ascii=False, indent=2)); return 1
    if a.cmd == "validate-brief":
        errors = brief(data)
    else:
        body = pathlib.Path(a.body).read_text(encoding="utf-8") if a.body else None
        errors = revision(data, body)
    print(json.dumps({"ok": not errors, "errors": errors}, ensure_ascii=False, indent=2))
    return 0 if not errors else 1


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
