#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Deterministic verification engine (A5).

This module answers a narrow question: are the deterministic artifacts for one
report section structurally self-consistent?  It does **not** judge whether an
argument is true, complete, or well written; that remains the job of the
semantic audit.

Checks (all deterministic, stdlib only, no LLM, no network):

* ``CALC_RECOMPUTE``    -- every calculation is recomputed with
  ``calculation_engine.calculate`` and must match the recorded result.
* ``UNIT_CONSISTENT``   -- input/output units agree, or the recorded formula is
  an explicit, registered conversion.
* ``STANDARD_VERSION``  -- standards carry a version and every clause resolves
  to an existing clause in the declared standard source.
* ``CLAIM_SUPPORTED``   -- every supported/partial claim has at least one valid
  ``supported_by`` edge.
* ``GRAPH_INTEGRITY``   -- no dangling edges, no dependency cycles, no malformed
  nodes/edges.
* ``EVIDENCE_TRACE``    -- evidence/calculation/standard/assumption/section
  references resolve back to an artifact or source file.
* ``BODY_HASH``         -- the section body hash matches
  ``section_state.body_sha256`` in the report-context DB (when available).
* ``PROJECT_CONSISTENCY`` -- project/section ids and the body path agree across
  artifacts.

Failure semantics (see TASK/A5-VERIFICATION.md):

* missing required input -> ``CANNOT_AUDIT`` and the input is listed in
  ``missing``;
* recompute mismatch, unit conflict, dangling edge, cycle, unsupported claim,
  unresolved reference, or body-hash mismatch -> ``FAIL`` + ``blockers``;
* a failing check is never reported as ``PASS``;
* a malformed/partial audit never silently becomes ``PASS``.

Output follows ``TOOLS/artifact_contracts.py`` ``verification_result``.
"""
import argparse
import collections
import hashlib
import importlib.util
import json
import math
import os
import pathlib
import re
import sqlite3
import sys
from decimal import Decimal

SCHEMA_VERSION = "1.0"
TOOL_NAME = "verification_engine.py"
TOOL_VERSION = "1.0.0"

CHECK_IDS = (
    "CALC_RECOMPUTE",
    "UNIT_CONSISTENT",
    "STANDARD_VERSION",
    "CLAIM_SUPPORTED",
    "GRAPH_INTEGRITY",
    "EVIDENCE_TRACE",
    "BODY_HASH",
    "PROJECT_CONSISTENCY",
)

NODE_TYPES = ("claim", "evidence", "calculation", "standard", "assumption", "section")
EDGE_TYPES = ("supported_by", "about", "uses", "derived_from", "references")
EDGE_RULES = {
    "supported_by": ("claim", {"evidence", "calculation", "standard", "assumption"}),
    "about": ("claim", {"section"}),
    "uses": ("calculation", {"evidence"}),
    "derived_from": ("claim", {"claim"}),
    "references": ("claim", {"standard"}),
}
CLAIM_STATUSES = ("supported", "partial", "gap", "conflict", "not_applicable")
APPLICABILITY_VALUES = {"applicable", "excluded", "conditional", "unknown"}
EVIDENCE_KINDS = {"document", "web", "standard", "calculation", "client", "table", "other"}

BODY_RE = re.compile(r"<!--\s*BODY:START\s*-->(.*?)<!--\s*BODY:END\s*-->", re.S)
HEADING_RE = re.compile(r"^#{1,6}\s+(.+?)\s*$", re.M)
YEAR_RE = re.compile(r"(\d{4})")

MAX_BLOCKERS_PER_CHECK = 50


# ---------------------------------------------------------------------------
# module loading (kept path-based so ``python3 -I`` and foreign cwd work)
# ---------------------------------------------------------------------------

def _load_module(name, filename):
    path = pathlib.Path(__file__).resolve().parent / filename
    if not path.is_file():
        return None
    try:
        spec = importlib.util.spec_from_file_location(name, str(path))
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
        return module
    except Exception:  # pragma: no cover - defensive
        return None


CALC_ENGINE = _load_module("verification_calculation_engine", "calculation_engine.py")
CONTRACTS = _load_module("verification_artifact_contracts", "artifact_contracts.py")


# ---------------------------------------------------------------------------
# small helpers
# ---------------------------------------------------------------------------

def _text(value):
    return isinstance(value, str) and bool(value.strip())


def _rel(project, path):
    try:
        return pathlib.Path(path).resolve().relative_to(pathlib.Path(project).resolve()).as_posix()
    except ValueError:
        return pathlib.Path(path).as_posix()


def _norm_ws(value):
    return re.sub(r"\s+", "", value or "")


def _blocker(check, code, where, message):
    return {"check": check, "code": code, "where": str(where), "message": str(message)}


def _cap(items, limit=MAX_BLOCKERS_PER_CHECK):
    if len(items) <= limit:
        return list(items)
    extra = len(items) - limit
    trimmed = list(items[:limit])
    trimmed.append({
        "check": trimmed[0]["check"] if trimmed else "INTERNAL",
        "code": "E_TRUNCATED",
        "where": "",
        "message": "%d further blockers omitted" % extra,
    })
    return trimmed


def _check(check_id, status, detail, location, blockers=None):
    return {
        "id": check_id,
        "status": status,
        "detail": str(detail),
        "location": str(location),
        "_blockers": _cap(blockers or []),
    }


def _decimal(value):
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise ValueError("finite JSON number required")
    if isinstance(value, float) and not math.isfinite(value):
        raise ValueError("finite JSON number required")
    return Decimal(str(value))


def _number_equal(left, right):
    try:
        return _decimal(left) == _decimal(right)
    except (TypeError, ValueError):
        return False


def _json_load(path):
    return json.loads(pathlib.Path(path).read_text(encoding="utf-8"))


def _load_input(path, project, input_name, missing):
    rel = _rel(project, path)
    if not pathlib.Path(path).is_file():
        missing.append({
            "input": input_name,
            "path": rel,
            "code": "E_INPUT_MISSING",
            "message": "required input missing",
        })
        return None
    try:
        data = _json_load(path)
    except Exception as exc:
        missing.append({
            "input": input_name,
            "path": rel,
            "code": "E_INPUT_INVALID",
            "message": "invalid JSON: %s: %s" % (type(exc).__name__, exc),
        })
        return None
    if not isinstance(data, dict):
        missing.append({
            "input": input_name,
            "path": rel,
            "code": "E_INPUT_INVALID",
            "message": "top-level JSON must be an object",
        })
        return None
    return data


def _load_body(path, project, missing):
    if not pathlib.Path(path).is_file():
        missing.append({
            "input": "body",
            "path": _rel(project, path),
            "code": "E_INPUT_MISSING",
            "message": "required input missing",
        })
        return None
    try:
        return pathlib.Path(path).read_text(encoding="utf-8")
    except Exception as exc:
        missing.append({
            "input": "body",
            "path": _rel(project, path),
            "code": "E_INPUT_INVALID",
            "message": "cannot read UTF-8 body: %s: %s" % (type(exc).__name__, exc),
        })
        return None


def _resolve_path(project, value, default):
    if _text(value):
        path = pathlib.Path(value)
        return path if path.is_absolute() else pathlib.Path(project) / path
    return default


def _body_path(project, section, explicit, graph):
    if _text(explicit):
        path = pathlib.Path(explicit)
        return path if path.is_absolute() else pathlib.Path(project) / path
    default = pathlib.Path(project) / "ch5-e2e" / "teams" / "write" / ("%s.md" % section)
    # The canonical section body wins when it exists.  The graph's recorded
    # body path is metadata to be checked by PROJECT_CONSISTENCY, and is used
    # only as a fallback for projects that keep bodies elsewhere.
    if default.is_file():
        return default
    if isinstance(graph, dict):
        generated = graph.get("generated_by")
        if isinstance(generated, dict):
            inputs = generated.get("inputs")
            if isinstance(inputs, dict) and _text(inputs.get("body")):
                path = pathlib.Path(inputs["body"])
                return path if path.is_absolute() else pathlib.Path(project) / path
    return default


def _body_digest(text):
    match = BODY_RE.search(text or "")
    if match:
        body = match.group(1).strip("\n")
        scope = "body:BODY:START..BODY:END,strip_newlines,sha256[:16]"
        marked = True
    else:
        body = (text or "").strip("\n")
        scope = "file:whole,strip_newlines,sha256[:16]"
        marked = False
    full = hashlib.sha256(body.encode("utf-8")).hexdigest()
    return {
        "body": body,
        "full": full,
        "short": full[:16],
        "file_full": hashlib.sha256((text or "").encode("utf-8")).hexdigest(),
        "scope": scope,
        "markers": marked,
    }


def _db_section_hash(db_path, section):
    """Read ``section_state.body_sha256`` in read-only mode."""
    if db_path is None:
        return None, "no db configured"
    path = pathlib.Path(db_path)
    if not path.is_file():
        return None, "db missing"
    try:
        conn = sqlite3.connect("file:%s?mode=ro" % path, uri=True)
        try:
            row = conn.execute(
                "select body_sha256 from section_state where section=?", (section,)
            ).fetchone()
        finally:
            conn.close()
    except sqlite3.Error as exc:
        return None, "db unreadable: %s" % exc
    if not row or not isinstance(row[0], str) or not row[0].strip():
        return None, "no section_state.body_sha256 for %s" % section
    return row[0].strip(), None


def _source_text_for_quote(path):
    """Mirror build_applicability.source_text_for_quote for quote checks."""
    path = pathlib.Path(path)
    if path.suffix.lower() == ".json":
        data = _json_load(path)
        if isinstance(data, dict) and isinstance(data.get("pages"), list):
            return "".join(
                line.get("text", "")
                for page in data["pages"]
                for line in page.get("lines", [])
            )
        return json.dumps(data, ensure_ascii=False)
    return path.read_text(encoding="utf-8", errors="ignore")


def _heading_exists(text, anchor):
    if not isinstance(text, str) or not _text(anchor):
        return False
    pattern = r"^#{1,6}\s+%s(?:\s|$)" % re.escape(anchor)
    if re.search(pattern, text, re.M):
        return True
    return anchor in text


def _find_section(data, section_id):
    if not isinstance(data, dict):
        return None
    for chapter in data.get("chapters") or []:
        if not isinstance(chapter, dict):
            continue
        for section in chapter.get("sections") or []:
            if isinstance(section, dict) and section.get("id") == section_id:
                return section
    # Chapter-level outline entries (e.g. 304 chapter 11) carry one text clause
    # and no sub-sections; mirror the applicability builder's synthetic view.
    for chapter in data.get("chapters") or []:
        if not isinstance(chapter, dict):
            continue
        if chapter.get("no") is None or str(chapter.get("no")) != str(section_id):
            continue
        text = str(chapter.get("text") or chapter.get("title") or "").strip()
        if not text:
            return None
        return {
            "id": str(section_id),
            "title": str(chapter.get("title") or ""),
            "clauses": [text],
        }
    return None


def _calc_records(bundle, check_id="CALC_RECOMPUTE"):
    """Return (records, blockers) for a calculation_result bundle."""
    blockers = []
    records = []
    if not isinstance(bundle, dict):
        return records, [_blocker(check_id, "E_CALC_INVALID", "bundle", "not an object")]
    if _text(bundle.get("calculation_id")):
        records.append(bundle)
    else:
        blockers.append(_blocker(check_id, "E_CALC_INVALID", "calculation_id", "missing"))
    related = bundle.get("related_calculations")
    if related is None:
        related = []
    if not isinstance(related, list):
        blockers.append(_blocker(check_id, "E_CALC_INVALID", "related_calculations", "must be an array"))
    else:
        for index, item in enumerate(related):
            if not isinstance(item, dict) or not _text(item.get("calculation_id")):
                blockers.append(_blocker(
                    check_id, "E_CALC_INVALID", "related_calculations[%d]" % index,
                    "calculation object with calculation_id required",
                ))
            else:
                records.append(item)
    seen = set()
    for record in records:
        calc_id = record.get("calculation_id")
        if calc_id in seen:
            blockers.append(_blocker(
                check_id, "E_CALC_DUP", calc_id, "duplicate calculation_id",
            ))
        seen.add(calc_id)
    return records, blockers


def _node_map(graph):
    nodes = graph.get("nodes") if isinstance(graph, dict) else []
    if not isinstance(nodes, list):
        return {}
    return {
        node.get("id"): node
        for node in nodes
        if isinstance(node, dict) and _text(node.get("id"))
    }


def _find_cycles(nodes, edges):
    """Return claim ``derived_from`` cycles as node-id lists."""
    claim_ids = [
        node.get("id") for node in nodes
        if isinstance(node, dict) and node.get("type") == "claim" and _text(node.get("id"))
    ]
    claim_set = set(claim_ids)
    adjacency = collections.defaultdict(list)
    for edge in edges:
        if not isinstance(edge, dict):
            continue
        if edge.get("type") != "derived_from":
            continue
        source = edge.get("from")
        target = edge.get("to")
        if source in claim_set and target in claim_set:
            adjacency[source].append(target)

    color = {claim_id: 0 for claim_id in claim_ids}
    cycles = []
    for root in claim_ids:
        if color.get(root, 0) != 0:
            continue
        color[root] = 1
        path = [root]
        stack = [(root, iter(adjacency.get(root, [])))]
        while stack:
            node, iterator = stack[-1]
            try:
                target = next(iterator)
            except StopIteration:
                color[node] = 2
                stack.pop()
                path.pop()
                continue
            state = color.get(target, 0)
            if state == 0:
                color[target] = 1
                path.append(target)
                stack.append((target, iter(adjacency.get(target, []))))
            elif state == 1:
                index = path.index(target)
                cycle = path[index:] + [target]
                if cycle not in cycles:
                    cycles.append(cycle)
    return cycles


# ---------------------------------------------------------------------------
# checks
# ---------------------------------------------------------------------------

def check_calc_recompute(bundle, graph, location):
    if CALC_ENGINE is None:
        return _check("CALC_RECOMPUTE", "not_applicable",
                      "calculation_engine.py unavailable", location)
    if not isinstance(bundle, dict):
        return _check("CALC_RECOMPUTE", "not_applicable",
                      "calculations unavailable", location)
    records, blockers = _calc_records(bundle)
    if not records and not blockers:
        blockers.append(_blocker("CALC_RECOMPUTE", "E_CALC_EMPTY", location, "no calculations"))

    node_by_id = _node_map(graph) if isinstance(graph, dict) else {}
    matched_output = 0
    matched_substitution = 0
    matched_status = 0
    recomputed_count = 0

    for record in records:
        calc_id = record.get("calculation_id")
        request = {
            key: record.get(key)
            for key in ("project_id", "formula_id", "inputs", "unit", "source_refs")
        }
        request["calculation_id"] = calc_id
        try:
            recomputed = CALC_ENGINE.calculate(request)
        except Exception as exc:  # pragma: no cover - engine is defensive itself
            blockers.append(_blocker(
                "CALC_RECOMPUTE", "E_RECOMPUTE_INTERNAL", calc_id,
                "%s: %s" % (type(exc).__name__, exc),
            ))
            continue
        recomputed_count += 1
        recorded_status = record.get("status")
        new_status = recomputed.get("status")
        if recorded_status not in {"ok", "blocked", "error"}:
            blockers.append(_blocker(
                "CALC_RECOMPUTE", "E_RECOMPUTE_STATUS", calc_id,
                "recorded status %r is invalid" % (recorded_status,),
            ))
            continue
        if recorded_status != new_status:
            blockers.append(_blocker(
                "CALC_RECOMPUTE", "E_RECOMPUTE_STATUS", calc_id,
                "recorded status %r, recomputed %r" % (recorded_status, new_status),
            ))
            continue
        matched_status += 1

        if recorded_status == "ok":
            if not _number_equal(record.get("output"), recomputed.get("output")):
                blockers.append(_blocker(
                    "CALC_RECOMPUTE", "E_RECOMPUTE_OUTPUT", calc_id,
                    "recorded output %r, recomputed %r"
                    % (record.get("output"), recomputed.get("output")),
                ))
            else:
                matched_output += 1
            if record.get("substitution") != recomputed.get("substitution"):
                blockers.append(_blocker(
                    "CALC_RECOMPUTE", "E_RECOMPUTE_SUBSTITUTION", calc_id,
                    "recorded substitution differs from deterministic recomputation",
                ))
            else:
                matched_substitution += 1
        else:
            recorded_codes = sorted(
                item.get("code") for item in (record.get("errors") or [])
                if isinstance(item, dict)
            )
            new_codes = sorted(
                item.get("code") for item in (recomputed.get("errors") or [])
                if isinstance(item, dict)
            )
            if recorded_codes != new_codes:
                blockers.append(_blocker(
                    "CALC_RECOMPUTE", "E_RECOMPUTE_ERRORS", calc_id,
                    "recorded error codes %r, recomputed %r" % (recorded_codes, new_codes),
                ))

        node = node_by_id.get("calculation:%s" % calc_id)
        if node is not None:
            if (node.get("output") is not None or record.get("output") is not None) and (
                not _number_equal(node.get("output"), record.get("output"))
            ):
                blockers.append(_blocker(
                    "CALC_RECOMPUTE", "E_CALC_NODE_MISMATCH", calc_id,
                    "graph node output %r != calculation output %r"
                    % (node.get("output"), record.get("output")),
                ))
            if node.get("unit") != record.get("unit"):
                blockers.append(_blocker(
                    "CALC_RECOMPUTE", "E_CALC_NODE_MISMATCH", calc_id,
                    "graph node unit %r != calculation unit %r"
                    % (node.get("unit"), record.get("unit")),
                ))
            if node.get("status") != record.get("status"):
                blockers.append(_blocker(
                    "CALC_RECOMPUTE", "E_CALC_NODE_MISMATCH", calc_id,
                    "graph node status %r != calculation status %r"
                    % (node.get("status"), record.get("status")),
                ))

    status = "pass" if not blockers else "fail"
    detail = (
        "%d calculations; recomputed=%d; status match=%d; output match=%d; "
        "substitution match=%d; problems=%d"
        % (len(records), recomputed_count, matched_status, matched_output,
           matched_substitution, len(blockers))
    )
    return _check("CALC_RECOMPUTE", status, detail, location, blockers)


def check_unit_consistent(bundle, graph, location):
    if CALC_ENGINE is None:
        return _check("UNIT_CONSISTENT", "not_applicable",
                      "calculation_engine.py unavailable", location)
    if not isinstance(bundle, dict):
        return _check("UNIT_CONSISTENT", "not_applicable",
                      "calculations unavailable", location)
    records, blockers = _calc_records(bundle, "UNIT_CONSISTENT")
    if not records and not blockers:
        blockers.append(_blocker("UNIT_CONSISTENT", "E_CALC_EMPTY", location, "no calculations"))
    node_by_id = _node_map(graph) if isinstance(graph, dict) else {}
    categories = collections.Counter()

    for record in records:
        calc_id = record.get("calculation_id")
        formula_id = record.get("formula_id")
        formula = CALC_ENGINE.FORMULAS.get(formula_id) if _text(formula_id) else None
        if formula is None:
            blockers.append(_blocker(
                "UNIT_CONSISTENT", "E_UNIT_FORMULA", calc_id,
                "unknown formula_id %r" % (formula_id,),
            ))
            continue
        categories[formula.category] += 1
        unit = record.get("unit")
        if not _text(unit):
            blockers.append(_blocker("UNIT_CONSISTENT", "E_UNIT_RESULT_MISSING", calc_id,
                                     "result unit missing"))
        inputs = record.get("inputs")
        if not isinstance(inputs, list) or not inputs:
            blockers.append(_blocker("UNIT_CONSISTENT", "E_UNIT_INPUTS", calc_id,
                                     "inputs array required"))
            continue
        units = []
        for index, item in enumerate(inputs):
            where = "%s.inputs[%d]" % (calc_id, index)
            if not isinstance(item, dict):
                blockers.append(_blocker("UNIT_CONSISTENT", "E_UNIT_INPUT_SHAPE", where,
                                         "input must be an object"))
                continue
            if not _text(item.get("name")):
                blockers.append(_blocker("UNIT_CONSISTENT", "E_UNIT_INPUT_NAME", where,
                                         "input name required"))
            input_unit = item.get("unit")
            if not _text(input_unit):
                blockers.append(_blocker("UNIT_CONSISTENT", "E_UNIT_INPUT_MISSING", where,
                                         "input unit required"))
                continue
            units.append(input_unit)

        if not _text(unit):
            continue

        if formula.category == "sum":
            for index, input_unit in enumerate(units):
                if input_unit != unit:
                    blockers.append(_blocker(
                        "UNIT_CONSISTENT", "E_UNIT_MISMATCH",
                        "%s.inputs[%d].unit" % (calc_id, index),
                        "input unit %r != result unit %r; no implicit conversion"
                        % (input_unit, unit),
                    ))
        elif formula.category in {"ratio", "percentage"}:
            if len(set(units)) > 1:
                blockers.append(_blocker(
                    "UNIT_CONSISTENT", "E_UNIT_MISMATCH", calc_id,
                    "ratio inputs must share exactly one unit; got %r" % (sorted(set(units)),),
                ))
            expected = formula.output_unit
            if expected is not None and unit != expected:
                blockers.append(_blocker(
                    "UNIT_CONSISTENT", "E_UNIT_MISMATCH", calc_id,
                    "formula %s requires result unit %r, got %r"
                    % (formula_id, expected, unit),
                ))
        elif formula.category == "unit_convert":
            if len(inputs) != 1:
                blockers.append(_blocker(
                    "UNIT_CONSISTENT", "E_UNIT_CONVERT_ARITY", calc_id,
                    "unit_convert requires exactly one input",
                ))
            elif units:
                source_info = CALC_ENGINE.UNIT_FACTORS.get(units[0])
                target_info = CALC_ENGINE.UNIT_FACTORS.get(unit)
                if source_info is None:
                    blockers.append(_blocker(
                        "UNIT_CONSISTENT", "E_UNIT_UNSUPPORTED", calc_id,
                        "unsupported source unit %r" % (units[0],),
                    ))
                if target_info is None:
                    blockers.append(_blocker(
                        "UNIT_CONSISTENT", "E_UNIT_UNSUPPORTED", calc_id,
                        "unsupported result unit %r" % (unit,),
                    ))
                if source_info is not None and target_info is not None and source_info[0] != target_info[0]:
                    blockers.append(_blocker(
                        "UNIT_CONSISTENT", "E_UNIT_DIMENSION", calc_id,
                        "cannot convert %s (%s) to %s (%s)"
                        % (units[0], source_info[0], unit, target_info[0]),
                    ))
        elif formula.category == "investment":
            # investment_total is a same-unit sum: no implicit conversion.
            for index, input_unit in enumerate(units):
                if input_unit != unit:
                    blockers.append(_blocker(
                        "UNIT_CONSISTENT", "E_UNIT_MISMATCH",
                        "%s.inputs[%d].unit" % (calc_id, index),
                        "input unit %r != result unit %r; no implicit conversion"
                        % (input_unit, unit),
                    ))
        elif formula.category == "unit_cost":
            if unit not in CALC_ENGINE.UNIT_COST_UNITS:
                blockers.append(_blocker(
                    "UNIT_CONSISTENT", "E_UNIT_UNSUPPORTED", calc_id,
                    "unsupported unit_cost result unit %r; supported: %s"
                    % (unit, ", ".join(sorted(CALC_ENGINE.UNIT_COST_UNITS))),
                ))
            expectations = {
                "total_investment": "currency",
                "gross_floor_area": "area",
            }
            for index, item in enumerate(inputs):
                if not isinstance(item, dict):
                    continue
                name = item.get("name")
                if name not in expectations:
                    continue
                input_unit = item.get("unit")
                if not _text(input_unit):
                    continue
                info = CALC_ENGINE.UNIT_FACTORS.get(input_unit)
                if info is None:
                    blockers.append(_blocker(
                        "UNIT_CONSISTENT", "E_UNIT_UNSUPPORTED",
                        "%s.inputs[%d].unit" % (calc_id, index),
                        "unsupported unit %r" % (input_unit,),
                    ))
                elif info[0] != expectations[name]:
                    blockers.append(_blocker(
                        "UNIT_CONSISTENT", "E_UNIT_MISMATCH",
                        "%s.inputs[%d].unit" % (calc_id, index),
                        "%s requires a %s unit, got %r"
                        % (name, expectations[name], input_unit),
                    ))
        elif formula.category == "payback":
            if formula.output_unit is not None and unit != formula.output_unit:
                blockers.append(_blocker(
                    "UNIT_CONSISTENT", "E_UNIT_MISMATCH", calc_id,
                    "formula %s requires result unit %r, got %r"
                    % (formula_id, formula.output_unit, unit),
                ))
            if len(set(units)) > 1:
                blockers.append(_blocker(
                    "UNIT_CONSISTENT", "E_UNIT_MISMATCH", calc_id,
                    "payback inputs must share exactly one unit; got %r"
                    % (sorted(set(units)),),
                ))
            for index, input_unit in enumerate(units):
                info = CALC_ENGINE.UNIT_FACTORS.get(input_unit)
                if info is None:
                    blockers.append(_blocker(
                        "UNIT_CONSISTENT", "E_UNIT_UNSUPPORTED",
                        "%s.inputs[%d].unit" % (calc_id, index),
                        "unsupported unit %r" % (input_unit,),
                    ))
                elif info[0] != "currency":
                    blockers.append(_blocker(
                        "UNIT_CONSISTENT", "E_UNIT_MISMATCH",
                        "%s.inputs[%d].unit" % (calc_id, index),
                        "simple_payback requires currency inputs, got %r" % (input_unit,),
                    ))
        elif formula.category == "dcf":
            if formula_id == "npv":
                result_info = CALC_ENGINE.UNIT_FACTORS.get(unit)
                if result_info is None or result_info[0] != "currency":
                    blockers.append(_blocker(
                        "UNIT_CONSISTENT", "E_UNIT_MISMATCH", calc_id,
                        "npv result unit must be a currency unit, got %r" % (unit,),
                    ))
                for index, item in enumerate(inputs):
                    if not isinstance(item, dict):
                        continue
                    name = str(item.get("name") or "")
                    input_unit = item.get("unit")
                    if not _text(input_unit):
                        continue
                    where = "%s.inputs[%d].unit" % (calc_id, index)
                    if name == "rate":
                        if input_unit != "%":
                            blockers.append(_blocker(
                                "UNIT_CONSISTENT", "E_UNIT_MISMATCH", where,
                                "npv rate must use unit '%%', got %r" % (input_unit,),
                            ))
                    elif name.startswith("cf_"):
                        if input_unit != unit:
                            blockers.append(_blocker(
                                "UNIT_CONSISTENT", "E_UNIT_MISMATCH", where,
                                "cash flow unit %r != result unit %r; no implicit conversion"
                                % (input_unit, unit),
                            ))
            else:  # irr
                if formula.output_unit is not None and unit != formula.output_unit:
                    blockers.append(_blocker(
                        "UNIT_CONSISTENT", "E_UNIT_MISMATCH", calc_id,
                        "formula %s requires result unit %r, got %r"
                        % (formula_id, formula.output_unit, unit),
                    ))
                cash_units = []
                for index, item in enumerate(inputs):
                    if not isinstance(item, dict):
                        continue
                    input_unit = item.get("unit")
                    if not _text(input_unit):
                        continue
                    info = CALC_ENGINE.UNIT_FACTORS.get(input_unit)
                    where = "%s.inputs[%d].unit" % (calc_id, index)
                    if info is None:
                        blockers.append(_blocker(
                            "UNIT_CONSISTENT", "E_UNIT_UNSUPPORTED", where,
                            "unsupported unit %r" % (input_unit,),
                        ))
                    elif info[0] != "currency":
                        blockers.append(_blocker(
                            "UNIT_CONSISTENT", "E_UNIT_MISMATCH", where,
                            "irr cash flows must use a currency unit, got %r" % (input_unit,),
                        ))
                    else:
                        cash_units.append(input_unit)
                if len(set(cash_units)) > 1:
                    blockers.append(_blocker(
                        "UNIT_CONSISTENT", "E_UNIT_MISMATCH", calc_id,
                        "irr cash flows must share exactly one currency unit; got %r"
                        % (sorted(set(cash_units)),),
                    ))
        elif formula.category in {"multiply", "divide"}:
            # Product/quotient formulas record each factor's unit but do not
            # derive a dimensional unit.  The result unit is request-supplied;
            # the generic checks above already require every input/result unit.
            pass
        elif formula.category == "percentage_of":
            percent_record = next(
                (item for item in inputs if isinstance(item, dict)
                 and item.get("name") == "percent"), None)
            if percent_record is not None and percent_record.get("unit") != "%":
                blockers.append(_blocker(
                    "UNIT_CONSISTENT", "E_UNIT_MISMATCH", calc_id,
                    "percent_of requires percent input unit '%%', got %r"
                    % (percent_record.get("unit"),),
                ))
            base_record = next(
                (item for item in inputs if isinstance(item, dict)
                 and item.get("name") == "base"), None)
            if base_record is not None and _text(base_record.get("unit")):
                if base_record.get("unit") != unit:
                    blockers.append(_blocker(
                        "UNIT_CONSISTENT", "E_UNIT_MISMATCH", calc_id,
                        "percent_of result unit %r != base unit %r"
                        % (unit, base_record.get("unit")),
                    ))
        else:  # pragma: no cover - future formula categories must be handled
            blockers.append(_blocker(
                "UNIT_CONSISTENT", "E_UNIT_CATEGORY", calc_id,
                "unhandled formula category %r" % (formula.category,),
            ))

        node = node_by_id.get("calculation:%s" % calc_id)
        if node is not None and node.get("unit") != unit:
            blockers.append(_blocker(
                "UNIT_CONSISTENT", "E_UNIT_NODE_MISMATCH", calc_id,
                "graph node unit %r != calculation unit %r" % (node.get("unit"), unit),
            ))

    status = "pass" if not blockers else "fail"
    detail = "%d calculations; categories=%s; problems=%d" % (
        len(records),
        ",".join("%s:%d" % (key, categories[key]) for key in sorted(categories)) or "none",
        len(blockers),
    )
    return _check("UNIT_CONSISTENT", status, detail, location, blockers)


def check_standard_version(applicability, project, location):
    if not isinstance(applicability, dict):
        return _check("STANDARD_VERSION", "not_applicable", "applicability unavailable", location)
    blockers = []
    standards = applicability.get("standards")
    clauses = applicability.get("clauses")
    if not isinstance(standards, list) or not standards:
        blockers.append(_blocker("STANDARD_VERSION", "E_STANDARD_LIST", "standards",
                                 "non-empty standards array required"))
        standards = []
    if not isinstance(clauses, list) or not clauses:
        blockers.append(_blocker("STANDARD_VERSION", "E_CLAUSE_LIST", "clauses",
                                 "non-empty clauses array required"))
        clauses = []

    standard_by_id = {}
    json_cache = {}
    for index, standard in enumerate(standards):
        where = "standards[%d]" % index
        if not isinstance(standard, dict):
            blockers.append(_blocker("STANDARD_VERSION", "E_STANDARD", where, "must be an object"))
            continue
        standard_id = standard.get("id")
        version = standard.get("version")
        if not _text(standard_id):
            blockers.append(_blocker("STANDARD_VERSION", "E_STANDARD", where + ".id", "id required"))
            continue
        if standard_id in standard_by_id:
            blockers.append(_blocker("STANDARD_VERSION", "E_STANDARD_DUP", where,
                                     "duplicate standard id %r" % standard_id))
        if not _text(version):
            blockers.append(_blocker("STANDARD_VERSION", "E_STANDARD_VERSION",
                                     where + ".version", "version required"))
        source = standard.get("source")
        if not _text(source):
            # A standard entry may omit source when every clause carries its
            # own locator.source.  Clause-level verification below is then the
            # authority; the version field is still checked above.
            standard_by_id[standard_id] = standard
            continue
        source_path = pathlib.Path(source)
        if not source_path.is_absolute():
            source_path = pathlib.Path(project) / source_path
        if not source_path.is_file():
            blockers.append(_blocker("STANDARD_VERSION", "E_STANDARD_SOURCE", source,
                                     "standard source missing"))
            standard_by_id[standard_id] = standard
            continue
        source_text = ""
        try:
            if source_path.suffix.lower() == ".json":
                data = json_cache.get(source_path)
                if data is None:
                    data = _json_load(source_path)
                    json_cache[source_path] = data
                if isinstance(data, dict) and isinstance(data.get("pages"), list):
                    source_text = "".join(
                        line.get("text", "")
                        for page in data["pages"]
                        for line in page.get("lines", [])
                    )
                else:
                    source_text = json.dumps(data, ensure_ascii=False)
            else:
                source_text = source_path.read_text(encoding="utf-8", errors="ignore")
        except Exception as exc:
            blockers.append(_blocker("STANDARD_VERSION", "E_STANDARD_SOURCE", source,
                                     "cannot read standard source: %s" % exc))
            standard_by_id[standard_id] = standard
            continue
        if _text(version):
            year = YEAR_RE.search(version)
            if year:
                haystack = "%s\n%s" % (standard.get("title") or "", source_text)
                if year.group(1) not in haystack:
                    blockers.append(_blocker(
                        "STANDARD_VERSION", "E_STANDARD_VERSION", where + ".version",
                        "version %r is not evidenced by the standard title/source" % version,
                    ))
        standard_by_id[standard_id] = standard

    seen_clause_nos = set()
    verified_clauses = 0
    for index, clause in enumerate(clauses):
        where = "clauses[%d]" % index
        if not isinstance(clause, dict):
            blockers.append(_blocker("STANDARD_VERSION", "E_CLAUSE", where, "must be an object"))
            continue
        standard_id = clause.get("standard_id")
        clause_no = clause.get("clause_no")
        if not _text(standard_id) or standard_id not in standard_by_id:
            blockers.append(_blocker("STANDARD_VERSION", "E_CLAUSE", where + ".standard_id",
                                     "unknown standard_id %r" % (standard_id,)))
            continue
        if not _text(clause_no):
            blockers.append(_blocker("STANDARD_VERSION", "E_CLAUSE", where + ".clause_no",
                                     "clause_no required"))
            continue
        if clause_no in seen_clause_nos:
            blockers.append(_blocker("STANDARD_VERSION", "E_CLAUSE_DUP", where,
                                     "duplicate clause_no %r" % clause_no))
        seen_clause_nos.add(clause_no)
        if clause.get("applicability") not in APPLICABILITY_VALUES:
            blockers.append(_blocker("STANDARD_VERSION", "E_CLAUSE", where + ".applicability",
                                     "invalid applicability %r" % (clause.get("applicability"),)))

        standard = standard_by_id.get(standard_id) or {}
        locator = clause.get("locator")
        source = None
        data = None
        section_id = None
        clause_index = None
        element_index = None
        if isinstance(locator, dict):
            source = locator.get("source") or standard.get("source")
            section_id = locator.get("section")
            clause_index = locator.get("clause_index")
            element_index = locator.get("element_index")
        if _text(source):
            source_path = pathlib.Path(source)
            if not source_path.is_absolute():
                source_path = pathlib.Path(project) / source_path
            if source_path.suffix.lower() == ".json":
                try:
                    data = json_cache.get(source_path)
                    if data is None:
                        data = _json_load(source_path)
                        json_cache[source_path] = data
                except Exception as exc:
                    blockers.append(_blocker("STANDARD_VERSION", "E_CLAUSE_SOURCE", where,
                                             "cannot read clause source: %s" % exc))
                    continue
            else:
                try:
                    data = source_path.read_text(encoding="utf-8", errors="ignore")
                except Exception as exc:
                    blockers.append(_blocker("STANDARD_VERSION", "E_CLAUSE_SOURCE", where,
                                             "cannot read clause source: %s" % exc))
                    continue
        else:
            blockers.append(_blocker("STANDARD_VERSION", "E_CLAUSE_SOURCE", where,
                                     "no standard source to verify clause existence"))
            continue

        section = _find_section(data, section_id) if isinstance(data, dict) else None
        if section is None:
            structured = isinstance(data, dict) and isinstance(data.get("chapters"), list)
            if structured or _text(section_id):
                # The locator names a section that the standard source does not
                # contain; do not silently degrade to a text search.
                blockers.append(_blocker(
                    "STANDARD_VERSION", "E_CLAUSE_MISSING", where,
                    "section %r not found in standard source %r" % (section_id, source),
                ))
                continue
            # Generic fallback for a non-structured source: search the source
            # text for the clause id and text.
            haystack = data if isinstance(data, str) else json.dumps(data, ensure_ascii=False)
            if _norm_ws(clause_no) not in _norm_ws(haystack) or (
                _text(clause.get("clause_text"))
                and _norm_ws(clause.get("clause_text")) not in _norm_ws(haystack)
            ):
                blockers.append(_blocker(
                    "STANDARD_VERSION", "E_CLAUSE_MISSING", where,
                    "clause %r not found in standard source %r" % (clause_no, source),
                ))
                continue
            verified_clauses += 1
            continue

        source_clauses = section.get("clauses") if isinstance(section, dict) else None
        if not isinstance(source_clauses, list):
            source_clauses = []
        if not isinstance(clause_index, int) or isinstance(clause_index, bool) or not (
            1 <= clause_index <= len(source_clauses)
        ):
            blockers.append(_blocker(
                "STANDARD_VERSION", "E_CLAUSE_LOCATOR", where,
                "clause_index %r outside 1..%d" % (clause_index, len(source_clauses)),
            ))
            continue
        if not isinstance(element_index, int) or isinstance(element_index, bool) or element_index < 1:
            blockers.append(_blocker(
                "STANDARD_VERSION", "E_CLAUSE_LOCATOR", where,
                "element_index %r must be a positive integer" % (element_index,),
            ))
            continue

        parsed_text = source_clauses[clause_index - 1]
        if _text(clause.get("source_clause_text")) and (
            _norm_ws(clause.get("source_clause_text")) != _norm_ws(parsed_text)
        ):
            blockers.append(_blocker(
                "STANDARD_VERSION", "E_CLAUSE_TEXT", where,
                "source_clause_text does not match %s clauses[%d]"
                % (section_id, clause_index - 1),
            ))
        if _text(clause.get("clause_text")) and (
            _norm_ws(clause.get("clause_text")) not in _norm_ws(parsed_text)
        ):
            blockers.append(_blocker(
                "STANDARD_VERSION", "E_CLAUSE_TEXT", where,
                "clause_text %r not present in source clause" % (clause.get("clause_text"),),
            ))
        if clause.get("clause_no_kind") == "derived_locator":
            expected_clause_no = "%s#%d.%d" % (section_id, clause_index, element_index)
            if clause_no != expected_clause_no:
                blockers.append(_blocker(
                    "STANDARD_VERSION", "E_CLAUSE_LOCATOR", where + ".clause_no",
                    "expected %r from locator, got %r" % (expected_clause_no, clause_no),
                ))
        if _text(clause.get("source_clause_no")):
            expected_source_no = "%s#%d" % (section_id, clause_index)
            if clause.get("source_clause_no") != expected_source_no:
                blockers.append(_blocker(
                    "STANDARD_VERSION", "E_CLAUSE_LOCATOR", where + ".source_clause_no",
                    "expected %r from locator, got %r"
                    % (expected_source_no, clause.get("source_clause_no")),
                ))
        verified_clauses += 1

    status = "pass" if not blockers else "fail"
    detail = "%d standards; %d/%d clauses resolved in declared sources; problems=%d" % (
        len(standards), verified_clauses, len(clauses), len(blockers),
    )
    return _check("STANDARD_VERSION", status, detail, location, blockers)


def check_claim_supported(graph, location):
    if not isinstance(graph, dict):
        return _check("CLAIM_SUPPORTED", "not_applicable", "claim graph unavailable", location)
    blockers = []
    nodes = graph.get("nodes")
    edges = graph.get("edges")
    if not isinstance(nodes, list) or not isinstance(edges, list):
        return _check("CLAIM_SUPPORTED", "fail",
                      "graph nodes/edges arrays required",
                      location,
                      [_blocker("CLAIM_SUPPORTED", "E_GRAPH_SHAPE", location,
                                "nodes and edges arrays required")])
    node_by_id = {
        node.get("id"): node for node in nodes
        if isinstance(node, dict) and _text(node.get("id"))
    }
    claims = [
        node for node in nodes
        if isinstance(node, dict) and node.get("type") == "claim"
    ]
    if not claims:
        blockers.append(_blocker("CLAIM_SUPPORTED", "E_NO_CLAIMS", location,
                                 "no claim nodes in graph"))
    valid_support = collections.defaultdict(int)
    for edge in edges:
        if not isinstance(edge, dict) or edge.get("type") != "supported_by":
            continue
        source = edge.get("from")
        target = node_by_id.get(edge.get("to"))
        if source in node_by_id and isinstance(target, dict) and target.get("type") in {
            "evidence", "calculation", "standard", "assumption"
        }:
            valid_support[source] += 1

    supported_count = 0
    partial_count = 0
    unsupported = []
    for claim in claims:
        claim_id = claim.get("id")
        status = claim.get("status")
        if status not in CLAIM_STATUSES:
            blockers.append(_blocker("CLAIM_SUPPORTED", "E_CLAIM_STATUS", claim_id,
                                     "invalid status %r" % (status,)))
            continue
        if status == "supported":
            supported_count += 1
        elif status == "partial":
            partial_count += 1
        if status in {"supported", "partial"} and valid_support.get(claim_id, 0) == 0:
            unsupported.append(claim_id)
            blockers.append(_blocker(
                "CLAIM_SUPPORTED", "E_CLAIM_NO_SUPPORT", claim_id,
                "supported/partial claim has no valid supported_by edge",
            ))

    status = "pass" if not blockers else "fail"
    detail = "%d claims (supported=%d, partial=%d); without support=%d; problems=%d" % (
        len(claims), supported_count, partial_count, len(unsupported), len(blockers),
    )
    return _check("CLAIM_SUPPORTED", status, detail, location, blockers)


def check_graph_integrity(graph, location):
    if not isinstance(graph, dict):
        return _check("GRAPH_INTEGRITY", "not_applicable", "claim graph unavailable", location)
    blockers = []
    nodes = graph.get("nodes")
    edges = graph.get("edges")
    if not isinstance(nodes, list) or not nodes:
        blockers.append(_blocker("GRAPH_INTEGRITY", "E_GRAPH_NODES", "nodes",
                                 "non-empty nodes array required"))
        nodes = []
    if not isinstance(edges, list):
        blockers.append(_blocker("GRAPH_INTEGRITY", "E_GRAPH_EDGES", "edges",
                                 "edges array required"))
        edges = []
    if graph.get("errors"):
        blockers.append(_blocker("GRAPH_INTEGRITY", "E_GRAPH_BUILD_ERRORS", location,
                                 "graph carries build errors"))

    node_by_id = {}
    for index, node in enumerate(nodes):
        where = "nodes[%d]" % index
        if not isinstance(node, dict):
            blockers.append(_blocker("GRAPH_INTEGRITY", "E_NODE_INVALID", where,
                                     "node must be an object"))
            continue
        node_id = node.get("id")
        node_type = node.get("type")
        if not _text(node_id):
            blockers.append(_blocker("GRAPH_INTEGRITY", "E_NODE_INVALID", where + ".id",
                                     "non-empty string required"))
            continue
        if node_type not in NODE_TYPES:
            blockers.append(_blocker("GRAPH_INTEGRITY", "E_NODE_TYPE", where + ".type",
                                     "unknown type %r" % (node_type,)))
            continue
        if not node_id.startswith(node_type + ":"):
            blockers.append(_blocker("GRAPH_INTEGRITY", "E_NODE_TYPE", where + ".id",
                                     "id must start with %r" % (node_type + ":")))
        if not _text(node.get("label")):
            blockers.append(_blocker("GRAPH_INTEGRITY", "E_NODE_INVALID", where + ".label",
                                     "non-empty label required"))
        refs = node.get("source_refs")
        if not isinstance(refs, list) or not refs or not all(_text(ref) for ref in refs):
            blockers.append(_blocker("GRAPH_INTEGRITY", "E_NODE_INVALID", where + ".source_refs",
                                     "non-empty string array required"))
        if node_type == "claim" and node.get("status") not in CLAIM_STATUSES:
            blockers.append(_blocker("GRAPH_INTEGRITY", "E_CLAIM_STATUS", where + ".status",
                                     "invalid claim status %r" % (node.get("status"),)))
        if node_id in node_by_id:
            blockers.append(_blocker("GRAPH_INTEGRITY", "E_NODE_DUP", where,
                                     "duplicate node id %s" % node_id))
        node_by_id[node_id] = node

    dangling = []
    about_count = collections.defaultdict(int)
    for index, edge in enumerate(edges):
        where = "edges[%d]" % index
        if not isinstance(edge, dict):
            blockers.append(_blocker("GRAPH_INTEGRITY", "E_EDGE_INVALID", where,
                                     "edge must be an object"))
            continue
        source = edge.get("from")
        edge_type = edge.get("type")
        target = edge.get("to")
        if not (_text(source) and _text(target) and _text(edge_type)):
            blockers.append(_blocker("GRAPH_INTEGRITY", "E_EDGE_INVALID", where,
                                     "from/type/to strings required"))
            continue
        if edge_type not in EDGE_RULES:
            blockers.append(_blocker("GRAPH_INTEGRITY", "E_EDGE_TYPE", where,
                                     "unknown edge type %r" % (edge_type,)))
            continue
        if source not in node_by_id or target not in node_by_id:
            dangling.append("%s->%s" % (source, target))
            blockers.append(_blocker("GRAPH_INTEGRITY", "E_DANGLING_EDGE", where,
                                     "edge endpoint missing: %s -> %s" % (source, target)))
            continue
        expected_source, allowed_targets = EDGE_RULES[edge_type]
        source_type = node_by_id[source].get("type")
        target_type = node_by_id[target].get("type")
        if source_type != expected_source:
            blockers.append(_blocker(
                "GRAPH_INTEGRITY", "E_EDGE_SOURCE", where,
                "%s edge must start at %s, got %s" % (edge_type, expected_source, source_type),
            ))
        if target_type not in allowed_targets:
            blockers.append(_blocker(
                "GRAPH_INTEGRITY", "E_EDGE_TARGET", where,
                "%s edge cannot target %s" % (edge_type, target_type),
            ))
        if edge_type == "about":
            about_count[source] += 1

    for node in nodes:
        if not isinstance(node, dict) or node.get("type") != "claim":
            continue
        node_id = node.get("id")
        if about_count.get(node_id, 0) == 0:
            blockers.append(_blocker("GRAPH_INTEGRITY", "E_CLAIM_NO_SECTION", node_id,
                                     "claim has no about->section edge"))

    cycles = _find_cycles(nodes, edges)
    for cycle in cycles:
        blockers.append(_blocker("GRAPH_INTEGRITY", "E_CYCLE", cycle[0],
                                 "claim dependency cycle: %s" % " -> ".join(cycle)))

    status = "pass" if not blockers else "fail"
    detail = "%d nodes; %d edges; dangling=%d; cycles=%d; structural problems=%d" % (
        len(nodes), len(edges), len(dangling), len(cycles), len(blockers),
    )
    return _check("GRAPH_INTEGRITY", status, detail, location, blockers)


class RefResolver:
    """Resolve artifact source refs such as ``path#anchor`` (read-only)."""

    def __init__(self, project):
        self.project = pathlib.Path(project)
        self.json_cache = {}
        self.text_cache = {}

    def _path(self, value):
        path = pathlib.Path(value)
        return path if path.is_absolute() else self.project / path

    def _load_json(self, path):
        if path not in self.json_cache:
            self.json_cache[path] = _json_load(path)
        return self.json_cache[path]

    def _load_text(self, path):
        if path not in self.text_cache:
            self.text_cache[path] = path.read_text(encoding="utf-8", errors="ignore")
        return self.text_cache[path]

    def resolve(self, ref):
        if not _text(ref):
            return False, "empty reference"
        path_part, marker, anchor = ref.partition("#")
        if not _text(path_part):
            return False, "empty path"
        path = self._path(path_part)
        if not path.is_file():
            return False, "missing file %s" % path_part
        if not marker:
            if path.suffix.lower() == ".json":
                try:
                    self._load_json(path)
                except Exception as exc:
                    return False, "invalid JSON %s: %s" % (path_part, exc)
            return True, ""
        if path.suffix.lower() == ".md":
            text = self._load_text(path)
            if _heading_exists(text, anchor):
                return True, ""
            return False, "anchor %r not found in %s" % (anchor, path_part)
        if path.suffix.lower() == ".json":
            try:
                data = self._load_json(path)
            except Exception as exc:
                return False, "invalid JSON %s: %s" % (path_part, exc)
            if self._json_anchor_ok(data, anchor):
                return True, ""
            return False, "anchor %r not found in %s" % (anchor, path_part)
        if path.suffix.lower() == ".db":
            return True, ""
        return True, ""

    @staticmethod
    def _json_anchor_ok(data, anchor):
        if not isinstance(data, dict):
            return False
        match = re.match(r"^([A-Za-z_][A-Za-z0-9_]*)\[(\d+)\]$", anchor)
        if match:
            value = data.get(match.group(1))
            if not isinstance(value, list):
                return False
            return int(match.group(2)) < len(value)
        match = re.match(r"^([A-Za-z_][A-Za-z0-9_]*)$", anchor)
        if match:
            return match.group(1) in data
        # Calculation bundles use the calculation id as the anchor.
        if data.get("calculation_id") == anchor:
            return True
        related = data.get("related_calculations")
        if isinstance(related, list):
            return any(
                isinstance(item, dict) and item.get("calculation_id") == anchor
                for item in related
            )
        return False


def _collect_claim_refs(node):
    expected = {
        "evidence_refs": "evidence",
        "formula_refs": "calculation",
        "standard_refs": "standard",
        "assumption_refs": "assumption",
        "calculation_refs": "calculation",
        "derived_from": "claim",
    }
    refs = []
    for field, target_type in expected.items():
        value = node.get(field)
        if value is None:
            continue
        if not isinstance(value, list):
            refs.append((field, None, target_type))
            continue
        for index, ref in enumerate(value):
            refs.append(("%s[%d]" % (field, index), ref, target_type))
    return refs


def check_evidence_trace(applicability, calculations, graph, body_text, body_rel, project, location):
    if applicability is None and calculations is None and graph is None:
        return _check("EVIDENCE_TRACE", "not_applicable", "no evidence-bearing inputs available",
                      location)
    blockers = []
    resolver = RefResolver(project)
    counts = collections.Counter()
    skipped = []
    skip_prefixes = []
    if applicability is None:
        skip_prefixes.append("_applicability/")
    if calculations is None:
        skip_prefixes.append("_calculations/")
    skip_body = body_text is None

    # -- applicability ------------------------------------------------------
    app_evidence_ids = set()
    app_clause_nos = set()
    app_pending_ids = set()
    app_condition_ids = set()
    app_conflict_ids = set()
    if isinstance(applicability, dict):
        evidence = applicability.get("evidence")
        if not isinstance(evidence, list):
            evidence = []
            blockers.append(_blocker("EVIDENCE_TRACE", "E_EVIDENCE_LIST", "evidence",
                                     "evidence array required"))
        for index, item in enumerate(evidence):
            where = "evidence[%d]" % index
            if not isinstance(item, dict) or not _text(item.get("id")):
                blockers.append(_blocker("EVIDENCE_TRACE", "E_EVIDENCE_INVALID", where,
                                         "evidence object with id required"))
                continue
            evidence_id = item.get("id")
            if evidence_id in app_evidence_ids:
                blockers.append(_blocker("EVIDENCE_TRACE", "E_EVIDENCE_DUP", where,
                                         "duplicate evidence id %r" % evidence_id))
            app_evidence_ids.add(evidence_id)
            counts["app_evidence"] += 1
            if item.get("kind") not in EVIDENCE_KINDS:
                blockers.append(_blocker("EVIDENCE_TRACE", "E_EVIDENCE_KIND", where + ".kind",
                                         "invalid kind %r" % (item.get("kind"),)))
            source = item.get("source")
            if not _text(source):
                blockers.append(_blocker("EVIDENCE_TRACE", "E_EVIDENCE_SOURCE", where + ".source",
                                         "source required"))
            else:
                source_path = pathlib.Path(source)
                if not source_path.is_absolute():
                    source_path = pathlib.Path(project) / source_path
                if not source_path.is_file():
                    blockers.append(_blocker("EVIDENCE_TRACE", "E_EVIDENCE_SOURCE", source,
                                             "evidence source missing"))
                else:
                    counts["app_sources"] += 1
                    quote = item.get("quote")
                    if _text(quote):
                        try:
                            source_text = _source_text_for_quote(source_path)
                        except Exception as exc:
                            blockers.append(_blocker(
                                "EVIDENCE_TRACE", "E_EVIDENCE_SOURCE", source,
                                "cannot read evidence source: %s" % exc,
                            ))
                        else:
                            counts["app_quotes"] += 1
                            if _norm_ws(quote) not in _norm_ws(source_text):
                                blockers.append(_blocker(
                                    "EVIDENCE_TRACE", "E_EVIDENCE_QUOTE", evidence_id,
                                    "quote not found in %s" % source,
                                ))
            if not _text(item.get("locator")):
                blockers.append(_blocker("EVIDENCE_TRACE", "E_EVIDENCE_LOCATOR", where + ".locator",
                                         "locator required"))

        listed_refs = applicability.get("evidence_refs")
        if not isinstance(listed_refs, list) or not listed_refs:
            blockers.append(_blocker("EVIDENCE_TRACE", "E_EVIDENCE_REFS", "evidence_refs",
                                     "non-empty evidence_refs array required"))
        else:
            for index, ref in enumerate(listed_refs):
                counts["app_refs"] += 1
                if ref not in app_evidence_ids:
                    blockers.append(_blocker(
                        "EVIDENCE_TRACE", "E_EVIDENCE_REF", "evidence_refs[%d]" % index,
                        "unknown evidence id %r" % (ref,),
                    ))

        for clause in applicability.get("clauses") or []:
            if isinstance(clause, dict) and _text(clause.get("clause_no")):
                app_clause_nos.add(clause["clause_no"])
        for item in applicability.get("pending") or []:
            if isinstance(item, dict) and _text(item.get("id")):
                app_pending_ids.add(item["id"])
        for item in applicability.get("conditions") or []:
            if isinstance(item, dict) and _text(item.get("id")):
                app_condition_ids.add(item["id"])
        for item in applicability.get("conflicts") or []:
            if isinstance(item, dict) and _text(item.get("id")):
                app_conflict_ids.add(item["id"])

        def _check_ref_list(owner, where, field, known, code):
            value = owner.get(field) if isinstance(owner, dict) else None
            if value is None:
                return
            if not isinstance(value, list):
                blockers.append(_blocker("EVIDENCE_TRACE", "E_REF_SHAPE", where + "." + field,
                                         "array required"))
                return
            for index, ref in enumerate(value):
                counts["app_xrefs"] += 1
                if ref not in known:
                    blockers.append(_blocker(
                        "EVIDENCE_TRACE", code, "%s.%s[%d]" % (where, field, index),
                        "unknown reference %r" % (ref,),
                    ))

        def _check_affects(owner, where):
            value = owner.get("affects") if isinstance(owner, dict) else None
            if value is None:
                return
            if not isinstance(value, list):
                blockers.append(_blocker("EVIDENCE_TRACE", "E_REF_SHAPE", where + ".affects",
                                         "array required"))
                return
            for index, ref in enumerate(value):
                counts["app_affects"] += 1
                if ref not in app_clause_nos:
                    blockers.append(_blocker(
                        "EVIDENCE_TRACE", "E_CLAUSE_REF", "%s.affects[%d]" % (where, index),
                        "unknown clause_no %r" % (ref,),
                    ))

        sections = (
            ("clauses", applicability.get("clauses") or []),
            ("conditions", applicability.get("conditions") or []),
            ("conflicts", applicability.get("conflicts") or []),
            ("pending", applicability.get("pending") or []),
        )
        for label, items in sections:
            for index, item in enumerate(items):
                if not isinstance(item, dict):
                    continue
                where = "%s[%d]" % (label, index)
                _check_ref_list(item, where, "evidence_refs", app_evidence_ids, "E_EVIDENCE_REF")
                _check_ref_list(item, where, "condition_refs", app_condition_ids, "E_CONDITION_REF")
                _check_ref_list(item, where, "conflict_refs", app_conflict_ids, "E_CONFLICT_REF")
                _check_ref_list(item, where, "pending_refs", app_pending_ids, "E_PENDING_REF")
                for field, known, code in (
                    ("pending_ref", app_pending_ids, "E_PENDING_REF"),
                    ("condition_ref", app_condition_ids, "E_CONDITION_REF"),
                ):
                    value = item.get(field)
                    if value is not None:
                        counts["app_xrefs"] += 1
                        if value not in known:
                            blockers.append(_blocker(
                                "EVIDENCE_TRACE", code, where + "." + field,
                                "unknown reference %r" % (value,),
                            ))
                _check_affects(item, where)

        external = applicability.get("external_transport")
        if isinstance(external, dict):
            for field, known, code in (
                ("evidence_refs", app_evidence_ids, "E_EVIDENCE_REF"),
                ("condition_refs", app_condition_ids, "E_CONDITION_REF"),
                ("conflict_refs", app_conflict_ids, "E_CONFLICT_REF"),
                ("pending_refs", app_pending_ids, "E_PENDING_REF"),
            ):
                _check_ref_list(external, "external_transport", field, known, code)
    else:
        skipped.append("applicability")

    # -- calculations -------------------------------------------------------
    calc_ids = set()
    if isinstance(calculations, dict):
        records, _shape = _calc_records(calculations)
        for record in records:
            calc_id = record.get("calculation_id")
            calc_ids.add(calc_id)
            declared = record.get("source_refs")
            declared_set = set()
            if not isinstance(declared, list) or not declared:
                blockers.append(_blocker("EVIDENCE_TRACE", "E_CALC_SOURCE_REFS", calc_id,
                                         "non-empty source_refs required"))
            else:
                for index, ref in enumerate(declared):
                    counts["calc_refs"] += 1
                    ok, why = resolver.resolve(ref)
                    if not ok:
                        blockers.append(_blocker(
                            "EVIDENCE_TRACE", "E_SOURCE_REF", "%s.source_refs[%d]" % (calc_id, index),
                            "%s: %s" % (ref, why),
                        ))
                    elif _text(ref):
                        declared_set.add(ref)
            inputs = record.get("inputs")
            if isinstance(inputs, list):
                for index, item in enumerate(inputs):
                    if not isinstance(item, dict):
                        continue
                    ref = item.get("source_ref")
                    counts["calc_input_refs"] += 1
                    ok, why = resolver.resolve(ref)
                    if not ok:
                        blockers.append(_blocker(
                            "EVIDENCE_TRACE", "E_SOURCE_REF",
                            "%s.inputs[%d].source_ref" % (calc_id, index),
                            "%s: %s" % (ref, why),
                        ))
                    elif declared_set and ref not in declared_set:
                        blockers.append(_blocker(
                            "EVIDENCE_TRACE", "E_SOURCE_REF_UNDECLARED",
                            "%s.inputs[%d].source_ref" % (calc_id, index),
                            "input source_ref %r is not listed in top-level source_refs" % (ref,),
                        ))
    else:
        skipped.append("calculations")

    # -- claim graph --------------------------------------------------------
    if isinstance(graph, dict):
        nodes = graph.get("nodes")
        if not isinstance(nodes, list):
            nodes = []
            blockers.append(_blocker("EVIDENCE_TRACE", "E_GRAPH_SHAPE", location,
                                     "nodes array required"))
        node_by_id = {
            node.get("id"): node for node in nodes
            if isinstance(node, dict) and _text(node.get("id"))
        }
        for node in nodes:
            if not isinstance(node, dict):
                continue
            if node.get("type") == "claim":
                for field, ref, target_type in _collect_claim_refs(node):
                    counts["claim_refs"] += 1
                    if not _text(ref):
                        blockers.append(_blocker(
                            "EVIDENCE_TRACE", "E_CLAIM_REF", "%s.%s" % (node.get("id"), field),
                            "reference must be a non-empty string",
                        ))
                        continue
                    target = node_by_id.get(ref)
                    if target is None:
                        blockers.append(_blocker(
                            "EVIDENCE_TRACE", "E_CLAIM_REF", "%s.%s" % (node.get("id"), field),
                            "unresolved reference %r" % (ref,),
                        ))
                    elif target.get("type") != target_type:
                        blockers.append(_blocker(
                            "EVIDENCE_TRACE", "E_CLAIM_REF", "%s.%s" % (node.get("id"), field),
                            "reference %r has type %r, expected %r"
                            % (ref, target.get("type"), target_type),
                        ))

            refs = node.get("source_refs")
            if isinstance(refs, list):
                for index, ref in enumerate(refs):
                    if _text(ref) and (
                        any(ref.startswith(prefix) for prefix in skip_prefixes)
                        or (skip_body and ref.partition("#")[0] == body_rel)
                    ):
                        counts["skipped_refs"] += 1
                        continue
                    counts["node_source_refs"] += 1
                    ok, why = resolver.resolve(ref)
                    if not ok:
                        blockers.append(_blocker(
                            "EVIDENCE_TRACE", "E_SOURCE_REF",
                            "%s.source_refs[%d]" % (node.get("id"), index),
                            "%s: %s" % (ref, why),
                        ))

            node_type = node.get("type")
            node_id = node.get("id")
            if node_type == "evidence":
                kind = node.get("evidence_kind")
                suffix = node_id.split(":", 1)[1] if isinstance(node_id, str) and ":" in node_id else ""
                counts["evidence_nodes"] += 1
                if kind == "body_citation":
                    if body_text is not None:
                        counts["body_tokens"] += 1
                        if suffix and suffix not in body_text:
                            blockers.append(_blocker(
                                "EVIDENCE_TRACE", "E_BODY_TOKEN", node_id,
                                "body citation token %r not found in %s" % (suffix, body_rel),
                            ))
                elif kind == "applicability_evidence":
                    if applicability is not None:
                        counts["app_evidence_nodes"] += 1
                        if suffix not in app_evidence_ids:
                            blockers.append(_blocker(
                                "EVIDENCE_TRACE", "E_EVIDENCE_REF", node_id,
                                "evidence %r not present in applicability" % (suffix,),
                            ))
                elif kind == "source_ref":
                    pass
                else:
                    blockers.append(_blocker("EVIDENCE_TRACE", "E_EVIDENCE_KIND", node_id,
                                             "unknown evidence_kind %r" % (kind,)))
            elif node_type == "calculation":
                calc_id = node_id.split(":", 1)[1] if isinstance(node_id, str) and ":" in node_id else ""
                counts["calc_nodes"] += 1
                if calc_ids and calc_id not in calc_ids:
                    blockers.append(_blocker("EVIDENCE_TRACE", "E_CALC_REF", node_id,
                                             "calculation %r not present in calculation artifact"
                                             % (calc_id,)))
                if isinstance(calculations, dict):
                    records, _shape = _calc_records(calculations)
                    record = next(
                        (item for item in records if item.get("calculation_id") == calc_id), None
                    )
                    if record is not None:
                        if node.get("unit") != record.get("unit"):
                            blockers.append(_blocker("EVIDENCE_TRACE", "E_CALC_REF", node_id,
                                                     "graph unit differs from calculation unit"))
                        if node.get("status") != record.get("status"):
                            blockers.append(_blocker("EVIDENCE_TRACE", "E_CALC_REF", node_id,
                                                     "graph status differs from calculation status"))
                        if (node.get("output") is not None or record.get("output") is not None) and (
                            not _number_equal(node.get("output"), record.get("output"))
                        ):
                            blockers.append(_blocker("EVIDENCE_TRACE", "E_CALC_REF", node_id,
                                                     "graph output differs from calculation output"))
            elif node_type == "standard":
                counts["standard_nodes"] += 1
                if applicability is not None and node.get("standard_id") in {
                    item.get("id") for item in (applicability.get("standards") or [])
                    if isinstance(item, dict)
                }:
                    key = (node.get("standard_id"), node.get("clause_no"))
                    known = {
                        (item.get("standard_id"), item.get("clause_no"))
                        for item in (applicability.get("clauses") or [])
                        if isinstance(item, dict)
                    }
                    if key not in known:
                        blockers.append(_blocker(
                            "EVIDENCE_TRACE", "E_STANDARD_REF", node_id,
                            "standard clause %r not present in applicability" % (key,),
                        ))
            elif node_type == "assumption":
                counts["assumption_nodes"] += 1
                if node.get("assumption_kind") == "applicability_pending":
                    suffix = node_id.split(":", 1)[1] if isinstance(node_id, str) and ":" in node_id else ""
                    if applicability is not None and suffix not in app_pending_ids:
                        blockers.append(_blocker(
                            "EVIDENCE_TRACE", "E_PENDING_REF", node_id,
                            "pending %r not present in applicability" % (suffix,),
                        ))
            elif node_type == "section":
                suffix = node_id.split(":", 1)[1] if isinstance(node_id, str) and ":" in node_id else ""
                counts["section_nodes"] += 1
                if body_text is not None and suffix and not _heading_exists(body_text, suffix):
                    blockers.append(_blocker("EVIDENCE_TRACE", "E_SECTION_REF", node_id,
                                             "section heading %r not found in %s"
                                             % (suffix, body_rel)))

        if calc_ids:
            existing = {
                node.get("id") for node in nodes
                if isinstance(node, dict) and node.get("type") == "calculation"
            }
            for calc_id in sorted(calc_ids):
                counts["calc_coverage"] += 1
                if "calculation:%s" % calc_id not in existing:
                    blockers.append(_blocker(
                        "EVIDENCE_TRACE", "E_CALC_REF", calc_id,
                        "calculation has no node in the claim graph",
                    ))
    else:
        skipped.append("claim_graph")

    if body_text is None:
        skipped.append("body")
    status = "fail" if blockers else ("not_applicable" if skipped else "pass")
    detail = (
        "applicability evidence=%d (sources=%d, quotes=%d, refs=%d, xrefs=%d); "
        "calculation source_refs=%d, input_refs=%d; graph source_refs=%d, "
        "skipped_refs=%d, evidence_nodes=%d, claim_refs=%d, body_tokens=%d; "
        "unresolved/problems=%d"
        % (
            counts["app_evidence"], counts["app_sources"], counts["app_quotes"],
            counts["app_refs"], counts["app_xrefs"] + counts["app_affects"],
            counts["calc_refs"], counts["calc_input_refs"], counts["node_source_refs"],
            counts["skipped_refs"], counts["evidence_nodes"], counts["claim_refs"],
            counts["body_tokens"], len(blockers),
        )
    )
    if skipped:
        detail += "; skipped=" + ",".join(skipped)
    return _check("EVIDENCE_TRACE", status, detail, location, blockers)


def check_body_hash(body_info, db_hash, db_error, db_rel, body_rel, location):
    if body_info is None:
        return _check("BODY_HASH", "not_applicable", "body unavailable", location)
    if db_hash is None:
        return _check(
            "BODY_HASH", "not_applicable",
            "body_sha256=%s computed; no section_state artifact to compare (%s)"
            % (body_info["short"], db_error),
            "%s; %s" % (body_rel, db_rel),
        )
    recorded = db_hash.strip().lower()
    full = body_info["full"].lower()
    short = body_info["short"].lower()
    if len(recorded) == 64:
        matched = recorded == full
    elif len(recorded) == 16:
        matched = recorded == short
    else:
        matched = full.startswith(recorded) or short.startswith(recorded)
    if matched:
        return _check(
            "BODY_HASH", "pass",
            "body_sha256=%s matches section_state.body_sha256=%s (%s)"
            % (short, recorded, body_info["scope"]),
            "%s; %s" % (body_rel, db_rel),
        )
    return _check(
        "BODY_HASH", "fail",
        "body_sha256=%s does not match section_state.body_sha256=%s (%s)"
        % (short, recorded, body_info["scope"]),
        "%s; %s" % (body_rel, db_rel),
        [_blocker("BODY_HASH", "E_BODY_HASH_MISMATCH", body_rel,
                  "computed %s (full %s), artifact %s" % (short, full, recorded))],
    )


def check_project_consistency(applicability, calculations, graph, body_text, section,
                              body_rel, graph_body_rel, body_overridden, location):
    if applicability is None and calculations is None and graph is None:
        return _check("PROJECT_CONSISTENCY", "not_applicable",
                      "no artifacts available", location)
    blockers = []
    project_ids = []
    for label, doc in (("applicability", applicability),
                       ("calculations", calculations),
                       ("claim_graph", graph)):
        if isinstance(doc, dict) and _text(doc.get("project_id")):
            project_ids.append((label, doc["project_id"]))
        elif doc is not None:
            blockers.append(_blocker("PROJECT_CONSISTENCY", "E_PROJECT_ID", label,
                                     "project_id missing"))
    distinct = {value for _label, value in project_ids}
    if len(distinct) > 1:
        blockers.append(_blocker(
            "PROJECT_CONSISTENCY", "E_PROJECT_MISMATCH", location,
            "project_id mismatch: %s" % ", ".join("%s=%s" % (label, value) for label, value in project_ids),
        ))
    if isinstance(applicability, dict) and _text(applicability.get("section")) and (
        applicability.get("section") != section
    ):
        blockers.append(_blocker(
            "PROJECT_CONSISTENCY", "E_SECTION_MISMATCH", "_applicability/%s.json" % section,
            "applicability section %r != requested %r"
            % (applicability.get("section"), section),
        ))
    if isinstance(graph, dict) and _text(graph.get("section")) and graph.get("section") != section:
        blockers.append(_blocker(
            "PROJECT_CONSISTENCY", "E_SECTION_MISMATCH", "_claim_graph/%s.json" % section,
            "claim graph section %r != requested %r" % (graph.get("section"), section),
        ))
    if isinstance(graph, dict):
        node_by_id = _node_map(graph)
        if "section:%s" % section not in node_by_id:
            blockers.append(_blocker(
                "PROJECT_CONSISTENCY", "E_SECTION_NODE", "_claim_graph/%s.json" % section,
                "graph has no section:%s node" % section,
            ))
    if body_text is not None and not _heading_exists(body_text, section):
        blockers.append(_blocker(
            "PROJECT_CONSISTENCY", "E_SECTION_MISSING", body_rel,
            "section heading %r not found in body" % section,
        ))
    if not body_overridden and graph_body_rel and body_rel and graph_body_rel != body_rel:
        blockers.append(_blocker(
            "PROJECT_CONSISTENCY", "E_BODY_PATH_MISMATCH", body_rel,
            "claim graph body %r != resolved body %r" % (graph_body_rel, body_rel),
        ))
    status = "pass" if not blockers else "fail"
    detail = "project ids=%s; section=%s; problems=%d" % (
        ",".join("%s=%s" % item for item in project_ids) or "none", section, len(blockers),
    )
    return _check("PROJECT_CONSISTENCY", status, detail, location, blockers)


# ---------------------------------------------------------------------------
# public API
# ---------------------------------------------------------------------------

def verify(project, section="5.3", *, applicability=None, calculations=None,
           claim_graph=None, body=None, db=None, use_db=True,
           allow_no_calculations=False):
    """Run all deterministic checks and return a verification_result dict."""
    project_path = pathlib.Path(project)
    missing = []

    if CALC_ENGINE is None:
        missing.append({
            "input": "calculation_engine",
            "path": "TOOLS/calculation_engine.py",
            "code": "E_INPUT_MISSING",
            "message": "calculation engine unavailable",
        })

    app_path = _resolve_path(
        project, applicability, project_path / "_applicability" / ("%s.json" % section)
    )
    calc_path = _resolve_path(
        project, calculations, project_path / "_calculations" / ("%s.json" % section)
    )
    graph_path = _resolve_path(
        project, claim_graph, project_path / "_claim_graph" / ("%s.json" % section)
    )

    app_data = _load_input(app_path, project_path, "applicability", missing)
    calc_data = (
        None if allow_no_calculations
        else _load_input(calc_path, project_path, "calculations", missing)
    )
    graph_data = _load_input(graph_path, project_path, "claim_graph", missing)

    body_path = _body_path(project_path, section, body, graph_data)
    body_text = _load_body(body_path, project_path, missing)
    body_info = _body_digest(body_text) if body_text is not None else None

    db_path = None
    if use_db:
        db_path = _resolve_path(
            project, db, project_path / "ch5-e2e" / "报告上下文.db"
        )
    db_hash, db_error = _db_section_hash(db_path, section) if use_db else (None, "db disabled")
    db_rel = _rel(project_path, db_path) if db_path is not None else ""

    graph_body_rel = ""
    if isinstance(graph_data, dict):
        generated = graph_data.get("generated_by")
        if isinstance(generated, dict) and isinstance(generated.get("inputs"), dict):
            value = generated["inputs"].get("body")
            if _text(value):
                graph_body_path = pathlib.Path(value)
                if not graph_body_path.is_absolute():
                    graph_body_path = project_path / graph_body_path
                graph_body_rel = _rel(project_path, graph_body_path)

    body_rel = _rel(project_path, body_path)
    checks = [
        check_calc_recompute(calc_data, graph_data, _rel(project_path, calc_path)),
        check_unit_consistent(calc_data, graph_data, _rel(project_path, calc_path)),
        check_standard_version(app_data, project_path, _rel(project_path, app_path)),
        check_claim_supported(graph_data, _rel(project_path, graph_path)),
        check_graph_integrity(graph_data, _rel(project_path, graph_path)),
        check_evidence_trace(
            app_data, calc_data, graph_data, body_text, body_rel, project_path,
            "%s; %s" % (_rel(project_path, app_path), _rel(project_path, graph_path)),
        ),
        check_body_hash(
            body_info, db_hash, db_error, db_rel, body_rel,
            "%s; %s" % (body_rel, db_rel),
        ),
        check_project_consistency(
            app_data, calc_data, graph_data, body_text, section, body_rel,
            graph_body_rel, _text(body), _rel(project_path, graph_path),
        ),
    ]

    blockers = []
    for check in checks:
        blockers.extend(check.pop("_blockers"))
    for item in missing:
        blockers.append(_blocker(
            "INPUT", item["code"], item["path"],
            "%s: %s" % (item["input"], item["message"]),
        ))

    # Dependent reference failures caused solely by an absent required input
    # are already represented by the INPUT blocker; keep the list actionable.
    missing_paths = {item["path"] for item in missing if item.get("path")}
    if missing_paths:
        dependent_codes = {"E_SOURCE_REF", "E_SOURCE_REF_UNDECLARED", "E_EVIDENCE_SOURCE"}
        blockers = [
            item for item in blockers
            if not (
                item.get("code") in dependent_codes
                and any(
                    path in (item.get("where", "") + " " + item.get("message", ""))
                    for path in missing_paths
                )
            )
        ]

    failed = [check for check in checks if check["status"] == "fail"]
    if missing:
        # Missing required input dominates: dependent checks may also fail
        # because the input is absent, but the correct verdict is "cannot
        # audit" rather than a content FAIL.
        verdict = "CANNOT_AUDIT"
    elif failed:
        verdict = "FAIL"
    elif any(check["status"] == "pass" for check in checks):
        verdict = "PASS"
    else:
        verdict = "CANNOT_AUDIT"

    if verdict == "PASS":
        blockers = []
    elif verdict == "FAIL" and not blockers:
        blockers = [_blocker("VERIFY", "E_VERIFY_FAIL_NO_BLOCKER", section,
                             "a check failed but produced no blocker")]
    blockers.sort(key=lambda item: (
        item.get("check", ""), item.get("code", ""),
        item.get("where", ""), item.get("message", ""),
    ))
    missing.sort(key=lambda item: (item.get("input", ""), item.get("path", ""), item.get("code", "")))

    project_id = "UNKNOWN"
    for doc in (app_data, calc_data, graph_data):
        if isinstance(doc, dict) and _text(doc.get("project_id")):
            project_id = doc["project_id"]
            break

    result = {
        "schema_version": SCHEMA_VERSION,
        "project_id": project_id,
        "target": "section:%s" % section,
        "checks": checks,
        "verdict": verdict,
        "blockers": blockers,
        "missing": missing,
        "generated_by": {
            "tool": TOOL_NAME,
            "tool_version": TOOL_VERSION,
            "deterministic": True,
            "inputs": {
                "applicability": _rel(project_path, app_path),
                "calculations": _rel(project_path, calc_path),
                "claim_graph": _rel(project_path, graph_path),
                "body": body_rel,
                "db": db_rel,
            },
        },
        "notes": [
            "Deterministic structural verification only; it does not judge whether the argument is valid or complete.",
            "The report-context DB is opened with mode=ro and is never written.",
        ],
    }
    if body_info is not None:
        # ``hash_scope`` follows the existing evaluations vocabulary
        # ("body+file"); the exact byte recipe is kept in ``hash_scope_detail``.
        result["hash_scope"] = "body+file"
        result["hash_scope_detail"] = (
            "%s; file:whole-file,sha256[64]" % body_info["scope"]
        )
        result["body_sha256"] = body_info["short"]
        result["body_sha256_full"] = body_info["full"]
        result["file_sha256"] = body_info["file_full"]
        result["body_path"] = body_rel
        if db_hash is not None:
            result["section_state_body_sha256"] = db_hash
    return result


def contract_errors(result):
    if CONTRACTS is None:
        return []
    return CONTRACTS.validate("verification_result", result)


# ---------------------------------------------------------------------------
# CLI
# ---------------------------------------------------------------------------

def _write_json(path, data):
    target = pathlib.Path(path)
    target.parent.mkdir(parents=True, exist_ok=True)
    temporary = target.with_name(target.name + ".tmp")
    try:
        temporary.write_text(
            json.dumps(data, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
        )
        os.replace(str(temporary), str(target))
    finally:
        if temporary.exists():
            temporary.unlink()


def _print_json(data):
    print(json.dumps(data, ensure_ascii=False, indent=2))


def build_parser():
    parser = argparse.ArgumentParser(
        prog="verification_engine.py",
        description="Deterministic verification engine (no LLM, no network, read-only).",
    )
    sub = parser.add_subparsers(dest="command")

    verify_parser = sub.add_parser("verify", help="verify one section")
    verify_parser.add_argument("--project", required=True,
                               help="project root (BENCHMARK/PROJECT copy)")
    verify_parser.add_argument("--section", default="5.3", help="section id (default: 5.3)")
    verify_parser.add_argument("--out", help="output verification_result JSON "
                                             "(default: <project>/_verification/<section>.json)")
    verify_parser.add_argument("--applicability", help="override applicability path")
    verify_parser.add_argument("--calculations", help="override calculation result path")
    verify_parser.add_argument("--no-calculations", action="store_true",
                               help="section has no calculation bundle; CALC/UNIT become not_applicable")
    verify_parser.add_argument("--claim-graph", dest="claim_graph",
                               help="override claim graph path")
    verify_parser.add_argument("--body", help="override section body path")
    verify_parser.add_argument("--db", help="override report-context SQLite path")
    verify_parser.add_argument("--no-db", action="store_true",
                               help="do not read the report-context DB")
    verify_parser.add_argument("--json", action="store_true",
                               help="print the full result JSON (default)")
    return parser


def main(argv=None):
    parser = build_parser()
    args = parser.parse_args(argv)
    if args.command is None:
        parser.print_help()
        return 0
    if args.command != "verify":  # pragma: no cover - argparse prevents this
        parser.error("unknown command %r" % (args.command,))
    try:
        result = verify(
            args.project,
            args.section,
            applicability=args.applicability,
            calculations=args.calculations,
            claim_graph=args.claim_graph,
            body=args.body,
            db=args.db,
            use_db=not args.no_db,
            allow_no_calculations=args.no_calculations,
        )
        errors = contract_errors(result)
        if errors:
            _print_json({"ok": False, "errors": errors})
            return 2
        out_path = args.out
        if not _text(out_path):
            out_path = pathlib.Path(args.project) / "_verification" / ("%s.json" % args.section)
        _write_json(out_path, result)
        _print_json(result)
        return 0 if result["verdict"] == "PASS" else 1
    except Exception as exc:  # pragma: no cover - defensive fail-closed path
        _print_json({
            "ok": False,
            "error_code": "E_INTERNAL",
            "error": "%s: %s" % (type(exc).__name__, exc),
        })
        return 2


if __name__ == "__main__":
    sys.exit(main())
