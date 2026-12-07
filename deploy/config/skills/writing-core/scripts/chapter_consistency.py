#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Incremental chapter-level consistency checks.

This is intentionally small: table/figure numbering, cross references,
duplicate paragraphs, glossary terms.  It reports conflicts; it does not
rewrite sections.  The scheduler can requeue only the affected sections.
"""
from __future__ import annotations

import json
import pathlib
import re

from pipeline_store import read_json

TABLE_RE = re.compile(r"表\s*5\s*[-—–]\s*(\d+)")
FIGURE_RE = re.compile(r"图\s*5\s*[-—–]\s*(\d+)")
SECTION_REF_RE = re.compile(r"(?<![\d.])(5\.\d+(?:\.\d+)?)(?![\d.])")


def _norm(text: str) -> str:
    return "".join((text or "").split())


def check(store, plan: dict, current: dict) -> dict:
    section_ids = [s["section_id"] for s in plan.get("sections") or []]
    known = set(section_ids)
    drafts = {}
    for sid, state in (current.get("sections") or {}).items():
        if state.get("state") not in ("published", "prose_gate", "ready"):
            continue
        version = state.get("version")
        draft = store.read_artifact(sid, "draft", version, "md")
        if draft:
            drafts[sid] = draft

    conflicts = []
    tables = {}
    figures = {}
    paragraphs = {}
    refs = []
    for sid, text in drafts.items():
        for num in TABLE_RE.findall(text):
            tables.setdefault(num, []).append(sid)
        for num in FIGURE_RE.findall(text):
            figures.setdefault(num, []).append(sid)
        for ref in SECTION_REF_RE.findall(text):
            refs.append({"section": sid, "ref": ref})
        for block in re.split(r"\n\s*\n", text):
            block = block.strip()
            if block.startswith(("#", ">", "<!--")):
                continue
            key = _norm(block)
            if len(key) >= 20:
                paragraphs.setdefault(key, []).append(sid)

    for num, owners in sorted(tables.items()):
        if len(set(owners)) > 1:
            conflicts.append({
                "type": "table_number_duplicate",
                "value": "表5-" + num,
                "sections": sorted(set(owners)),
            })
    for num, owners in sorted(figures.items()):
        if len(set(owners)) > 1:
            conflicts.append({
                "type": "figure_number_duplicate",
                "value": "图5-" + num,
                "sections": sorted(set(owners)),
            })
    for item in refs:
        ref = item["ref"]
        if ref not in known and ref.replace(".", "") not in {
                x.replace(".", "") for x in known}:
            # A reference to a parent section (5.2) is acceptable if any
            # 5.2.x section exists; otherwise it is unresolved.
            if not any(x.startswith(ref + ".") for x in known):
                conflicts.append({
                    "type": "section_ref_unresolved",
                    "section": item["section"],
                    "value": ref,
                })
    for key, owners in paragraphs.items():
        if len(set(owners)) > 1:
            conflicts.append({
                "type": "duplicate_paragraph",
                "sections": sorted(set(owners)),
                "sample": key[:80],
            })

    # glossary (if the plan points at one)
    glossary_path = plan.get("glossary_ref")
    banned = []
    if glossary_path:
        data = read_json(store.project / glossary_path, {}) or {}
        banned = data.get("banned_terms") or []
    for sid, text in drafts.items():
        for term in banned:
            if term and str(term) in text:
                conflicts.append({
                    "type": "glossary_violation",
                    "section": sid,
                    "value": str(term),
                })

    result = {
        "ok": not conflicts,
        "sections_checked": sorted(drafts.keys()),
        "conflicts": conflicts,
        "stats": {
            "tables": len(tables),
            "figures": len(figures),
            "paragraphs": len(paragraphs),
            "section_refs": len(refs),
        },
    }
    return result
