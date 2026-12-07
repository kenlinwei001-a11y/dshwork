#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Build a reference pack for the writing team from a historical report.

The system normally pushes a reference pack address.  This builder is the
deterministic fallback/verification tool:

  report.docx/md + canonical outline -> reference_pack.json + sections/*.md

Chunks are sliced by heading (H1-H4), mapped to canonical sections, and
combined per canonical section.  It never writes project facts or prose.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import pathlib
import re
import sys

try:
    import docx
    import yaml
except Exception as exc:  # pragma: no cover
    raise SystemExit("python-docx and PyYAML are required: %s" % exc)

HEAD_RE = re.compile(r"^(?:Heading|标题)\s*([1-6])$")


def norm(text):
    t = re.sub(r"^\s*[0-9一二三四五六七八九十]+(?:[.．、]\s*[0-9]+)*[、.．\s]*", "", text or "")
    t = re.sub(r"[\s“”\"'‘’（）()《》<>：:；;，,。.\-—–_/]+", "", t)
    return t


def canonical_index(canonical):
    out = {}
    for ch in canonical.get("chapters") or []:
        for sec in ch.get("sections") or []:
            for label in [sec.get("title")] + list(sec.get("aliases") or []):
                k = norm(label)
                if k:
                    out.setdefault(k, str(sec["id"]))
    return out


def table_text(table):
    rows = []
    for row in table.rows:
        cells = [c.text.strip().replace("\n", " ") for c in row.cells]
        if any(cells):
            rows.append("| " + " | ".join(cells) + " |")
    return "\n".join(rows)


def parse_docx(path):
    doc = docx.Document(str(path))
    blocks = []
    stack = []
    cur = None
    for child in doc.element.body.iterchildren():
        tag = child.tag.split("}")[-1]
        if tag == "p":
            par = docx.text.paragraph.Paragraph(child, doc)
            text = par.text.strip()
            if not text:
                continue
            m = HEAD_RE.match(par.style.name)
            if m:
                level = int(m.group(1))
                while stack and stack[-1][0] >= level:
                    stack.pop()
                stack.append((level, text))
                cur = tuple(stack)
                blocks.append(("heading", level, text, list(stack)))
            else:
                if cur:
                    blocks.append(("text", 0, text, list(stack)))
        elif tag == "tbl" and cur:
            txt = table_text(docx.table.Table(child, doc))
            if txt:
                blocks.append(("text", 0, "[TABLE]\n" + txt, list(stack)))
    return blocks


def parse_md(path):
    blocks = []
    stack = []
    for line in pathlib.Path(path).read_text(encoding="utf-8").splitlines():
        m = re.match(r"^(#{1,4})\s+(.*)$", line.strip())
        if m:
            level = len(m.group(1))
            text = m.group(2).strip()
            while stack and stack[-1][0] >= level:
                stack.pop()
            stack.append((level, text))
            blocks.append(("heading", level, text, list(stack)))
        elif line.strip():
            blocks.append(("text", 0, line.strip(), list(stack)))
    return blocks


def build(report_path, canonical_path, out_dir, report_id=None, title=None,
          section_map=None):
    report = pathlib.Path(report_path).resolve()
    canonical = yaml.safe_load(pathlib.Path(canonical_path).read_text(encoding="utf-8"))
    cidx = canonical_index(canonical)
    section_map = section_map or {}
    blocks = parse_docx(report) if report.suffix.lower() == ".docx" else parse_md(report)

    # Group text by canonical section, using nearest H1/H2.
    groups = {}
    current = None
    path_titles = []
    for kind, level, text, stack in blocks:
        if kind == "heading":
            path_titles = [t for _, t in stack]
            current = None
            for lvl, t in reversed(stack):
                if lvl <= 2:
                    current = cidx.get(norm(t)) or section_map.get(str(t))
                    if current:
                        break
            if not current:
                current = cidx.get(norm(text))
            continue
        if not current:
            continue
        groups.setdefault(current, []).append((path_titles, text))

    out = pathlib.Path(out_dir)
    (out / "sections").mkdir(parents=True, exist_ok=True)
    sections = {}
    for sec, items in groups.items():
        parts = []
        for path_titles, text in items:
            head = " / ".join(path_titles)
            if head:
                parts.append(f"## {head}\n\n{text}")
            else:
                parts.append(text)
        body = "\n\n".join(parts).strip() + "\n"
        safe = re.sub(r"[^0-9A-Za-z_.-]+", "_", sec)
        rel = f"sections/{safe}.md"
        (out / rel).write_text(body, encoding="utf-8")
        sections[sec] = {
            "canonical_section": sec,
            "title": sec,
            "path": rel,
            "sha256": hashlib.sha256(body.encode("utf-8")).hexdigest(),
        }
    manifest = {
        "schema_version": "1.0",
        "report_id": report_id or report.stem,
        "title": title or report.stem,
        "source_file": report.name,
        "source_sha256": hashlib.sha256(report.read_bytes()).hexdigest(),
        "sections": sections,
        "aliases": section_map,
    }
    (out / "reference_pack.json").write_text(
        json.dumps(manifest, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8")
    return {"ok": True, "out": str(out), "sections": len(sections),
            "report_id": manifest["report_id"]}


def main(argv=None):
    p = argparse.ArgumentParser()
    p.add_argument("--report", required=True)
    p.add_argument("--canonical", required=True)
    p.add_argument("--out", required=True)
    p.add_argument("--report-id")
    p.add_argument("--title")
    p.add_argument("--section-map")
    args = p.parse_args(argv)
    section_map = {}
    if args.section_map:
        section_map = json.loads(pathlib.Path(args.section_map).read_text(encoding="utf-8"))
    print(json.dumps(build(args.report, args.canonical, args.out,
                           args.report_id, args.title, section_map),
                     ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    sys.exit(main())
