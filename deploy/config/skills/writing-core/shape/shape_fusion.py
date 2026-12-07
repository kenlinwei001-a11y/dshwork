#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Deterministic fusion: extraction output + writing shape -> Section Contracts.

This is a tool, not an expert.  It never calls an LLM and never writes prose.

Inputs:
  --fusion         fusion.json from the extraction expert
  --shape          ../../形包-写作-交集.yaml (writing projection)
  --extract-shape  ../../形包-抽取-交集.yaml (slot metadata)
  --canonical      ../../CANONICAL-OUTLINE.yaml (aliases / section map)
  --layout         layout_templates.yaml
  --out            contracts directory

Output:
  contracts/<project-section>.json
  contracts/index.json
"""
from __future__ import annotations

import argparse
import hashlib
import json
import pathlib
import re
import sys

try:
    import yaml
except Exception as exc:  # pragma: no cover
    raise SystemExit("PyYAML is required: %s" % exc)


def _load(path):
    return yaml.safe_load(pathlib.Path(path).read_text(encoding="utf-8"))


def norm(text):
    t = re.sub(r"^\s*[0-9一二三四五六七八九十]+(?:[.．、]\s*[0-9]+)*[、.．\s]*", "", text or "")
    t = re.sub(r"[\s“”\"'‘’（）()《》<>：:；;，,。.\-—–_/]+", "", t)
    return t


def canon_hash(obj):
    return hashlib.sha256(json.dumps(obj, ensure_ascii=False, sort_keys=True,
                                     separators=(",", ":")).encode("utf-8")).hexdigest()


def load_fusion(path):
    data = json.loads(pathlib.Path(path).read_text(encoding="utf-8"))
    sections = {}
    slots = []
    if isinstance(data.get("slots"), list):
        for s in data["slots"]:
            sec = str(s.get("section") or s.get("section_id") or "unknown")
            sections.setdefault(sec, []).append(s)
        return sections
    raw = data.get("sections") or {}
    if isinstance(raw, dict):
        for sec, body in raw.items():
            sections[str(sec)] = {
                "title": (body or {}).get("title") if isinstance(body, dict) else "",
                "shape_sections": (body or {}).get("shape_sections") if isinstance(body, dict) else None,
                "canonical_section": (body or {}).get("canonical_section") if isinstance(body, dict) else None,
                "slots": (body or {}).get("slots") or [] if isinstance(body, dict) else [],
            }
    elif isinstance(raw, list):
        for body in raw:
            sec = str(body.get("section") or body.get("section_id") or "unknown")
            sections.setdefault(sec, []).append(body)
    return sections


def section_match(sec_id, title, writing_sections, canonical):
    by_id = {str(s["id"]): s for s in writing_sections}
    if str(sec_id) in by_id:
        return by_id[str(sec_id)]
    nt = norm(title)
    for s in writing_sections:
        for label in [s.get("title")] + list(s.get("aliases") or []):
            if nt and nt == norm(label):
                return s
    # canonical aliases as fallback; return a synthetic section
    for ch in (canonical.get("chapters") or []):
        for sec in ch.get("sections") or []:
            for label in [sec.get("title")] + list(sec.get("aliases") or []):
                if nt and nt == norm(label):
                    return {"id": sec["id"], "title": sec.get("title"),
                            "aliases": sec.get("aliases") or []}
    return None


def _slot_index(fusion_sec):
    out = {}
    for s in fusion_sec.get("slots") or []:
        sid = s.get("slot_id") or s.get("id")
        if sid:
            out[str(sid)] = s
        name = s.get("name")
        if name:
            out.setdefault("name:" + norm(name), s)
    return out


def _status(slot):
    st = str(slot.get("status") or "gap").lower()
    if st in ("not_found", "missing", "open", ""):
        return "gap"
    if st in ("filled", "partial", "conflict", "gap", "na", "blocked"):
        return st
    return "gap"


def build(fusion_path, shape_path, extract_shape_path, canonical_path,
          layout_path, out_dir, section_map=None):
    fusion = load_fusion(fusion_path)
    shape = _load(shape_path)
    extract = _load(extract_shape_path)
    canonical = _load(canonical_path)
    layouts = _load(layout_path)
    section_map = section_map or {}

    writing_sections = shape.get("sections") or []
    clauses = shape.get("clauses") or []
    rules = shape.get("rules") or []
    standards = shape.get("standards") or {}
    ref_policy = shape.get("reference_policy") or {}
    extract_slots = {str(s["id"]): s for s in extract.get("slots") or []}
    extract_by_section = {}
    for s in extract.get("slots") or []:
        extract_by_section.setdefault(str(s.get("section")), []).append(s)

    layout_map = {
        "5.1": "design_general",
        "5.2": "site_plan",
        "5.3": "architecture",
    }

    out = pathlib.Path(out_dir)
    out.mkdir(parents=True, exist_ok=True)
    index = []
    for project_sec, body in fusion.items():
        title = (body or {}).get("title") if isinstance(body, dict) else ""
        sec = section_match(project_sec, title, writing_sections, canonical)
        canonical_sec = (body or {}).get("canonical_section") if isinstance(body, dict) else None
        shape_sections = (body or {}).get("shape_sections") if isinstance(body, dict) else None
        if not shape_sections:
            shape_sections = [canonical_sec or (sec or {}).get("id") or project_sec]
        shape_sections = [str(x) for x in shape_sections if x]
        if not canonical_sec:
            canonical_sec = shape_sections[0] if shape_sections else None

        contract_clauses = []
        for c in clauses:
            if str(c.get("section")) in shape_sections:
                contract_clauses.append(c)

        contract_slots = []
        matched = set()
        f_idx = _slot_index(body if isinstance(body, dict) else {})
        for shape_sec in shape_sections:
            for es in extract_by_section.get(shape_sec, []):
                sid = str(es["id"])
                fs = f_idx.get(sid) or f_idx.get("name:" + norm(es.get("name")))
                if fs:
                    matched.add(id(fs))
                st = _status(fs or {})
                value = (fs or {}).get("value")
                required = bool(es.get("required", True))
                blocking = bool((fs or {}).get("blocking"))
                if required and st in ("gap", "blocked"):
                    blocking = True
                contract_slots.append({
                    "slot_id": sid,
                    "shape_section": shape_sec,
                    "name": es.get("name"),
                    "kind": es.get("kind"),
                    "unit": es.get("unit"),
                    "required": required,
                    "value": value if value is not None else "",
                    "status": st,
                    "source": (fs or {}).get("source") or "",
                    "excerpt": (fs or {}).get("excerpt") or "",
                    "blocking": blocking,
                    "owner": (fs or {}).get("owner") or "",
                    "stage": (fs or {}).get("stage") or "",
                })
        extras = []
        for fs in (body.get("slots") or [] if isinstance(body, dict) else []):
            if id(fs) not in matched:
                extras.append(fs)

        open_gaps = [s for s in contract_slots
                     if s["status"] in ("gap", "blocked") or not s["value"]]
        blocking = [s for s in open_gaps if s["blocking"]]
        template_names = []
        for shape_sec in shape_sections:
            t = layout_map.get(shape_sec)
            if t and t not in template_names:
                template_names.append(t)
        contract = {
            "schema_version": "1.0",
            "section_id": project_sec,
            "title": title or (sec or {}).get("title") or "",
            "canonical_section": canonical_sec,
            "shape_sections": shape_sections,
            "shape_ref": str(pathlib.Path(shape_path).resolve()),
            "shape_sha256": canon_hash(shape),
            "clauses": contract_clauses,
            "rules": rules,
            "standards": standards,
            "slots": contract_slots,
            "open_gaps": open_gaps,
            "blocking_gaps": blocking,
            "extra_slots": extras,
            "layout_templates": template_names,
            "reference_policy": ref_policy,
            "ready": len(blocking) == 0 and bool(contract_clauses),
        }
        contract["contract_sha256"] = canon_hash(contract)
        safe = re.sub(r"[^0-9A-Za-z_.-]+", "_", project_sec)
        (out / f"{safe}.json").write_text(
            json.dumps(contract, ensure_ascii=False, indent=2) + "\n",
            encoding="utf-8")
        index.append({
            "section_id": project_sec,
            "title": contract["title"],
            "canonical_section": canonical_sec,
            "ready": contract["ready"],
            "slots": len(contract_slots),
            "blocking_gaps": len(blocking),
            "layout_templates": template_names,
            "file": f"{safe}.json",
        })
    index.sort(key=lambda x: [int(p) if p.isdigit() else p
                              for p in re.split(r"[.~]", x["section_id"])])
    summary = {
        "schema_version": "1.0",
        "bridge": "deterministic-tool",
        "sections": len(index),
        "ready": sum(1 for x in index if x["ready"]),
        "blocked": sum(1 for x in index if not x["ready"]),
        "items": index,
    }
    (out / "index.json").write_text(
        json.dumps(summary, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8")
    return summary


def validate_contract(path):
    c = json.loads(pathlib.Path(path).read_text(encoding="utf-8"))
    errors = []
    for key in ("section_id", "canonical_section", "shape_sections", "clauses",
                "slots", "ready", "contract_sha256"):
        if key not in c:
            errors.append("missing %s" % key)
    for s in c.get("slots") or []:
        if s.get("status") not in ("filled", "partial", "conflict", "gap", "na", "blocked"):
            errors.append("bad status %s" % s.get("slot_id"))
    if c.get("ready") and c.get("blocking_gaps"):
        errors.append("ready with blocking gaps")
    return errors


def main(argv=None):
    parser = argparse.ArgumentParser()
    sub = parser.add_subparsers(dest="cmd", required=True)
    p = sub.add_parser("build")
    p.add_argument("--fusion", required=True)
    p.add_argument("--shape", required=True)
    p.add_argument("--extract-shape", required=True)
    p.add_argument("--canonical", required=True)
    p.add_argument("--layout", required=True)
    p.add_argument("--out", required=True)
    p.add_argument("--section-map")
    p = sub.add_parser("validate")
    p.add_argument("--dir", required=True)
    args = parser.parse_args(argv)
    if args.cmd == "build":
        section_map = {}
        if args.section_map:
            section_map = json.loads(pathlib.Path(args.section_map).read_text())
        summary = build(args.fusion, args.shape, args.extract_shape,
                        args.canonical, args.layout, args.out, section_map)
        print(json.dumps(summary, ensure_ascii=False, indent=2))
        return 0 if summary["blocked"] == 0 else 1
    if args.cmd == "validate":
        errors = {}
        for p in pathlib.Path(args.dir).glob("*.json"):
            if p.name == "index.json":
                continue
            e = validate_contract(p)
            if e:
                errors[p.name] = e
        print(json.dumps({"ok": not errors, "errors": errors},
                         ensure_ascii=False, indent=2))
        return 0 if not errors else 1
    return 2


if __name__ == "__main__":
    sys.exit(main())
