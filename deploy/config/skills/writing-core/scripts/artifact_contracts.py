#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Artifact contracts for the feasibility-writing architecture.

These are deliberately small, stdlib-only validators. They define the
hand-off shape between Domain / Analysis / Calculation / Writing / Verification.
They do not judge whether the content is true.

Contract semantics (see CONTRACTS/README.md):

* ``req()`` only checks that a field is *present*. Presence and emptiness are
  different things: an explicit ``[]`` is a value, not a missing field. Only
  fields whose contract says "empty is meaningful" accept it.
* Non-emptiness is enforced separately and explicitly, via
  ``arr(..., min_len=1)`` / ``obj()`` / ``text()``.
* ``pending`` must always be written out; ``[]`` means "nothing pending".
* ``blockers`` must always be written out; ``[]`` is expected for PASS.
"""
import argparse
import json
import pathlib
import sys

KINDS = {
    "project_profile",
    "applicability_matrix",
    "claim_ledger",
    "evidence_ledger",
    "calculation_result",
    "verification_result",
    "report_content_contract",
}


def err(code, where, message):
    return {"code": code, "where": where, "message": message}


def req(d, e, fields, prefix=""):
    """Require key presence only.

    An explicit empty list/object/string is not reported here: validators for
    the specific field decide whether an empty value is acceptable. ``None``
    is treated as absent because JSON null carries no value.
    """
    for f in fields:
        if f not in d or d[f] is None:
            e.append(err("E_FIELD_MISSING", prefix + f, "required"))


def arr(d, e, field, prefix="", min_len=0):
    """Field must be an array; ``min_len=0`` explicitly allows ``[]``."""
    v = d.get(field)
    if not isinstance(v, list) or len(v) < min_len:
        e.append(err("E_SCHEMA", prefix + field, "must be array" + (f" len>={min_len}" if min_len else "")))
        return []
    return v


def obj(d, e, field, prefix=""):
    v = d.get(field)
    if not isinstance(v, dict) or not v:
        e.append(err("E_SCHEMA", prefix + field, "must be non-empty object"))
        return {}
    return v


def text(d, e, field, prefix=""):
    """When present, a text field must be a non-empty string.

    Absence is reported by ``req()``; this helper only judges the value, so an
    empty string is E_SCHEMA (bad value) rather than E_FIELD_MISSING.
    """
    if field not in d or d[field] is None:
        return
    v = d[field]
    if not isinstance(v, str) or not v.strip():
        e.append(err("E_SCHEMA", prefix + field, "must be non-empty string"))


def validate_project_profile(d):
    e = []
    req(d, e, ["schema_version", "project_id", "name", "project_type", "region", "stage", "key_attributes", "source_refs"])
    for f in ("schema_version", "project_id", "name", "project_type", "region", "stage"):
        text(d, e, f)
    obj(d, e, "key_attributes")
    arr(d, e, "source_refs", min_len=1)
    if d.get("confidence") is not None and not (0 <= float(d["confidence"]) <= 1):
        e.append(err("E_SCHEMA", "confidence", "0..1"))
    return e


def validate_applicability(d):
    e = []
    # exclusions / conditions / conflicts may legitimately be []; they still
    # must be present. standards / clauses / evidence_refs remain non-empty.
    req(d, e, ["schema_version", "project_id", "report_type", "as_of", "standards", "clauses", "exclusions", "conditions", "conflicts", "evidence_refs"])
    for f in ("schema_version", "project_id", "report_type", "as_of"):
        text(d, e, f)
    standards = arr(d, e, "standards", min_len=1)
    for i, x in enumerate(standards):
        w = f"standards[{i}]"
        if not isinstance(x, dict) or not x.get("id") or not x.get("version"):
            e.append(err("E_STANDARD", w, "id/version required"))
    clauses = arr(d, e, "clauses", min_len=1)
    for i, x in enumerate(clauses):
        w = f"clauses[{i}]"
        if not isinstance(x, dict) or not x.get("standard_id") or not x.get("clause_no"):
            e.append(err("E_CLAUSE", w, "standard_id/clause_no required"))
        if x.get("applicability") not in {"applicable", "excluded", "conditional", "unknown"}:
            e.append(err("E_CLAUSE", w, "invalid applicability"))
    arr(d, e, "exclusions")
    arr(d, e, "conditions")
    arr(d, e, "conflicts")
    arr(d, e, "evidence_refs", min_len=1)
    # pending is a required, explicit field: [] means "nothing pending".
    if "pending" not in d or d["pending"] is None:
        e.append(err("E_PENDING_MISSING", "pending", "must be explicit; use [] if none"))
    else:
        arr(d, e, "pending")
    return e


def validate_claim_ledger(d):
    e = []
    req(d, e, ["schema_version", "project_id", "claims"])
    text(d, e, "schema_version")
    text(d, e, "project_id")
    claims = arr(d, e, "claims", min_len=1)
    seen = set()
    for i, c in enumerate(claims):
        w = f"claims[{i}]"
        if not isinstance(c, dict):
            e.append(err("E_SCHEMA", w, "object")); continue
        req(c, e, ["claim_id", "claim", "section", "status", "allowed_conclusion"], w + ".")
        for f in ("claim_id", "claim", "section", "allowed_conclusion"):
            text(c, e, f, w + ".")
        cid = c.get("claim_id")
        if cid in seen:
            e.append(err("E_CLAIM_DUP", w, "duplicate claim_id"))
        seen.add(cid)
        if c.get("status") not in {"supported", "partial", "gap", "conflict", "not_applicable"}:
            e.append(err("E_CLAIM_STATUS", w, "invalid status"))
        if c.get("status") in {"supported", "partial"} and not (c.get("evidence_refs") or c.get("formula_refs") or c.get("standard_refs")):
            e.append(err("E_CLAIM_NO_BASIS", w, "supported/partial needs evidence/formula/standard ref"))
        for k in ("evidence_refs", "formula_refs", "standard_refs", "assumption_refs"):
            if k in c and not isinstance(c[k], list):
                e.append(err("E_SCHEMA", w + "." + k, "array"))
    return e


def validate_evidence_ledger(d):
    e = []
    req(d, e, ["schema_version", "project_id", "evidence"])
    text(d, e, "schema_version")
    text(d, e, "project_id")
    ev = arr(d, e, "evidence", min_len=1)
    seen = set()
    for i, x in enumerate(ev):
        w = f"evidence[{i}]"
        if not isinstance(x, dict):
            e.append(err("E_SCHEMA", w, "object")); continue
        req(x, e, ["evidence_id", "kind", "source", "locator"], w + ".")
        for f in ("evidence_id", "source", "locator"):
            text(x, e, f, w + ".")
        if x.get("evidence_id") in seen:
            e.append(err("E_EVIDENCE_DUP", w, "duplicate evidence_id"))
        seen.add(x.get("evidence_id"))
        if x.get("kind") not in {"document", "web", "standard", "calculation", "client", "table", "other"}:
            e.append(err("E_EVIDENCE_KIND", w, "invalid kind"))
    return e


def validate_calculation_result(d):
    e = []
    req(d, e, ["schema_version", "project_id", "calculation_id", "formula_id", "inputs", "unit", "status", "source_refs"])
    for f in ("schema_version", "project_id", "calculation_id", "formula_id", "unit"):
        text(d, e, f)
    inputs = arr(d, e, "inputs", min_len=1)
    for i, x in enumerate(inputs):
        if not isinstance(x, dict) or "name" not in x or "value" not in x:
            e.append(err("E_SCHEMA", f"inputs[{i}]", "name/value required"))
    if d.get("status") not in {"ok", "blocked", "error"}:
        e.append(err("E_CALC_STATUS", "status", "invalid"))
    if d.get("status") == "ok":
        req(d, e, ["output", "substitution"])
        text(d, e, "substitution")
        if "output" in d and not isinstance(d["output"], (int, float)):
            e.append(err("E_SCHEMA", "output", "number required when ok"))
    else:
        if not d.get("errors"):
            e.append(err("E_CALC_ERRORS", "errors", "blocked/error needs errors"))
    arr(d, e, "source_refs", min_len=1)
    return e


def validate_verification_result(d):
    e = []
    # blockers is a required, explicit field: [] is expected for PASS.
    req(d, e, ["schema_version", "project_id", "target", "checks", "verdict", "blockers"])
    for f in ("schema_version", "project_id", "target"):
        text(d, e, f)
    checks = arr(d, e, "checks", min_len=1)
    for i, x in enumerate(checks):
        if not isinstance(x, dict) or not x.get("id") or x.get("status") not in {"pass", "fail", "not_applicable"}:
            e.append(err("E_VERIFY_CHECK", f"checks[{i}]", "id/status required"))
    if d.get("verdict") not in {"PASS", "FAIL", "CANNOT_AUDIT"}:
        e.append(err("E_VERIFY_VERDICT", "verdict", "invalid"))
    blockers = arr(d, e, "blockers")
    if d.get("verdict") == "PASS" and blockers:
        e.append(err("E_VERIFY_PASS_BLOCKER", "blockers", "PASS with blockers"))
    if d.get("verdict") == "FAIL" and not blockers:
        e.append(err("E_VERIFY_FAIL_NO_BLOCKER", "blockers", "FAIL needs blocker"))
    return e


def validate_report_content_contract(d):
    e = []
    # standard_refs / calculation_refs may legitimately be []; they still must
    # be present. required_questions / claim_refs / acceptance stay non-empty.
    req(d, e, ["schema_version", "project_id", "section", "objective", "required_questions", "claim_refs", "standard_refs", "calculation_refs", "acceptance"])
    for f in ("schema_version", "project_id", "section", "objective"):
        text(d, e, f)
    arr(d, e, "required_questions", min_len=1)
    arr(d, e, "claim_refs", min_len=1)
    arr(d, e, "standard_refs")
    arr(d, e, "calculation_refs")
    arr(d, e, "acceptance", min_len=1)
    return e


VALIDATORS = {
    "project_profile": validate_project_profile,
    "applicability_matrix": validate_applicability,
    "claim_ledger": validate_claim_ledger,
    "evidence_ledger": validate_evidence_ledger,
    "calculation_result": validate_calculation_result,
    "verification_result": validate_verification_result,
    "report_content_contract": validate_report_content_contract,
}


def validate(kind, data):
    if kind not in VALIDATORS:
        return [err("E_KIND", "kind", f"unknown kind {kind}")]
    return VALIDATORS[kind](data)


def main(argv):
    ap = argparse.ArgumentParser()
    ap.add_argument("kind", choices=sorted(KINDS))
    ap.add_argument("path")
    a = ap.parse_args(argv)
    try:
        d = json.loads(pathlib.Path(a.path).read_text(encoding="utf-8"))
    except Exception as exc:
        out = {"ok": False, "errors": [err("E_SCHEMA", "file", str(exc))]}
    else:
        errors = validate(a.kind, d)
        out = {"ok": not errors, "errors": errors}
    print(json.dumps(out, ensure_ascii=False, indent=2))
    return 0 if out["ok"] else 1


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
