#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Build a .docx with clean body text and real Word comments.

Requirements: python-docx >= 1.2 (comments API).

Input:
  --body        clean Markdown (no internal notes)
  --annotations annotations.json from annotation_tools.py
  --out         output .docx
  --title       optional document title (default: first H1)

The body parser understands headings, paragraphs and pipe tables.  A TOC field
and PAGE field in the footer are inserted; Word updates them on open/print
(right-click -> Update Field if needed).
"""
from __future__ import annotations

import argparse
import json
import pathlib
import re
import sys
from datetime import datetime

try:
    from docx import Document
    from docx.enum.text import WD_ALIGN_PARAGRAPH
    from docx.oxml import OxmlElement
    from docx.oxml.ns import qn
    from docx.shared import Pt
except Exception as exc:  # pragma: no cover
    raise SystemExit("python-docx is required: %s" % exc)


BODY_START = "<!-- BODY:START -->"
BODY_END = "<!-- BODY:END -->"


def _set_cn_font(run, name="宋体", size=None):
    run.font.name = name
    run._element.rPr.rFonts.set(qn("w:eastAsia"), name)
    if size:
        run.font.size = Pt(size)


def _add_field(paragraph, instr: str, placeholder: str = ""):
    fld = OxmlElement("w:fldSimple")
    fld.set(qn("w:instr"), instr)
    run = OxmlElement("w:r")
    text = OxmlElement("w:t")
    text.text = placeholder
    run.append(text)
    fld.append(run)
    paragraph._p.append(fld)


def _add_page_number_footer(section):
    footer = section.footer
    p = footer.paragraphs[0] if footer.paragraphs else footer.add_paragraph()
    p.alignment = WD_ALIGN_PARAGRAPH.CENTER
    run = p.add_run()
    fld_begin = OxmlElement("w:fldChar")
    fld_begin.set(qn("w:fldCharType"), "begin")
    instr = OxmlElement("w:instrText")
    instr.set(qn("xml:space"), "preserve")
    instr.text = "PAGE"
    fld_end = OxmlElement("w:fldChar")
    fld_end.set(qn("w:fldCharType"), "end")
    run._r.append(fld_begin)
    run._r.append(instr)
    run._r.append(fld_end)


def _parse_table(lines):
    rows = []
    for i, line in enumerate(lines):
        cells = [c.strip() for c in line.strip().strip("|").split("|")]
        if i == 1 and all(re.fullmatch(r":?-{3,}:?", c or "") for c in cells):
            continue
        rows.append(cells)
    return rows


def _add_table(doc, rows):
    if not rows:
        return
    cols = max(len(r) for r in rows)
    table = doc.add_table(rows=len(rows), cols=cols)
    table.style = "Table Grid"
    for r_idx, row in enumerate(rows):
        for c_idx in range(cols):
            cell = table.cell(r_idx, c_idx)
            cell.text = row[c_idx] if c_idx < len(row) else ""
            for p in cell.paragraphs:
                for run in p.runs:
                    _set_cn_font(run, size=9)
                    if r_idx == 0:
                        run.bold = True
    doc.add_paragraph()


def _split_paragraph(doc, text):
    p = doc.add_paragraph()
    run = p.add_run(text)
    _set_cn_font(run, size=10.5)
    return p


def _find_and_comment(doc, quote: str, comment: str, author: str,
                      initials: str) -> bool:
    if not quote:
        return False
    candidates = [quote, quote.rstrip("。；，"), quote[:60]]
    for q in candidates:
        if not q:
            continue
        for p in doc.paragraphs:
            text = p.text
            idx = text.find(q)
            if idx < 0:
                continue
            # Our generated paragraphs use one run; split it so the comment
            # anchors exactly on the quoted sentence.
            if not p.runs:
                p.add_run(text)
            # Rebuild paragraph runs around the anchor.
            if len(p.runs) == 1:
                full = p.runs[0].text
                p.runs[0].text = full[:idx]
                anchor_run = p.add_run(full[idx:idx + len(q)])
                _set_cn_font(anchor_run)
                if full[idx + len(q):]:
                    tail = p.add_run(full[idx + len(q):])
                    _set_cn_font(tail)
            else:
                anchor_run = p.add_run(q)
            doc.add_comment(anchor_run, comment, author=author,
                            initials=initials)
            return True
    # Table cells
    for table in doc.tables:
        for row in table.rows:
            for cell in row.cells:
                for p in cell.paragraphs:
                    idx = p.text.find(quote)
                    if idx >= 0:
                        if not p.runs:
                            p.add_run(p.text)
                        full = p.runs[0].text
                        p.runs[0].text = full[:idx]
                        anchor_run = p.add_run(full[idx:idx + len(quote)])
                        if full[idx + len(quote):]:
                            p.add_run(full[idx + len(quote):])
                        doc.add_comment(anchor_run, comment,
                                        author=author, initials=initials)
                        return True
    return False


def build(body_path, annotations_path, out_path, title=None):
    body = pathlib.Path(body_path).read_text(encoding="utf-8")
    ann_data = json.loads(pathlib.Path(annotations_path).read_text(encoding="utf-8"))
    doc = Document()

    # Basic page setup / fonts
    style = doc.styles["Normal"]
    style.font.name = "宋体"
    style._element.rPr.rFonts.set(qn("w:eastAsia"), "宋体")
    style.font.size = Pt(10.5)

    # Title + TOC field
    if title:
        h = doc.add_heading(title, level=0)
        for r in h.runs:
            _set_cn_font(r, size=18)
    toc_p = doc.add_paragraph()
    _add_field(toc_p, 'TOC \\o "1-3" \\h \\z \\u',
               "目录（在 Word 中右键“更新域”）")
    doc.add_page_break()

    lines = body.splitlines()
    i = 0
    while i < len(lines):
        line = lines[i]
        stripped = line.strip()
        if not stripped or stripped in (BODY_START, BODY_END):
            i += 1
            continue
        if stripped.startswith("|"):
            block = []
            while i < len(lines) and lines[i].strip().startswith("|"):
                block.append(lines[i])
                i += 1
            _add_table(doc, _parse_table(block))
            continue
        m = re.match(r"^(#{1,6})\s+(.*)$", stripped)
        if m:
            level = min(len(m.group(1)), 6)
            h = doc.add_heading(m.group(2).strip(), level=level)
            for r in h.runs:
                _set_cn_font(r, size=max(11, 18 - level * 2))
            i += 1
            continue
        _split_paragraph(doc, stripped)
        i += 1

    _add_page_number_footer(doc.sections[0])

    missing = []
    for ann in ann_data.get("annotations") or []:
        ok = _find_and_comment(doc, ann.get("anchor_quote") or "",
                               ann.get("comment") or "",
                               ann.get("author") or "编写组",
                               ann.get("initials") or "BZ")
        if not ok:
            missing.append(ann.get("annotation_id"))

    out_path = pathlib.Path(out_path)
    out_path.parent.mkdir(parents=True, exist_ok=True)
    doc.save(out_path)
    return {
        "ok": True,
        "out": str(out_path),
        "annotations": len(ann_data.get("annotations") or []),
        "comments_written": len(ann_data.get("annotations") or []) - len(missing),
        "missing_anchors": missing,
        "generated_at": datetime.now().astimezone().isoformat(timespec="seconds"),
    }


def main(argv=None):
    parser = argparse.ArgumentParser()
    parser.add_argument("--body", required=True)
    parser.add_argument("--annotations", required=True)
    parser.add_argument("--out", required=True)
    parser.add_argument("--title")
    args = parser.parse_args(argv)
    print(json.dumps(build(args.body, args.annotations, args.out, args.title),
                     ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    sys.exit(main())
