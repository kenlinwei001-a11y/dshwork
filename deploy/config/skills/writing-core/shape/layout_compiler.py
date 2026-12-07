#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Compile and check the writing-side layout shape.

The legal shape says *what must be said*; this layout shape says *what form it
must take*.  It is project-agnostic: values come from a fusion artifact, never
from this file.

Commands:
  validate
  compile --template design_general --values values.json [--section 5.2.1]
  render  --contract contract.json
  check   --contract contract.json --markdown section.md
"""
from __future__ import annotations

import argparse
import json
import pathlib
import re
import sys

try:
    import yaml
except Exception as exc:  # pragma: no cover
    raise SystemExit("PyYAML is required: %s" % exc)

HERE = pathlib.Path(__file__).resolve().parent
DEFAULT = HERE / "layout_templates.yaml"
LAYOUTS = {"numbered_list", "narrative", "standard_list", "table"}


def load(path=None):
    return yaml.safe_load(pathlib.Path(path or DEFAULT).read_text(encoding="utf-8"))


def validate_template(t):
    errors = []
    if not t.get("title"):
        errors.append("missing title")
    blocks = t.get("blocks") or []
    if not blocks:
        errors.append("no blocks")
    seen_no, seen_key = set(), set()
    for b in blocks:
        no = str(b.get("block_no", b.get("no")))
        key = b.get("key")
        if no in seen_no:
            errors.append("duplicate block no %s" % no)
        if key in seen_key:
            errors.append("duplicate block key %s" % key)
        seen_no.add(no); seen_key.add(key)
        if not b.get("title"):
            errors.append("block %s missing title" % no)
        layout = b.get("layout")
        if layout not in LAYOUTS:
            errors.append("block %s unknown layout %s" % (no, layout))
        if layout == "numbered_list":
            items = b.get("items") or []
            if not items:
                errors.append("block %s numbered_list has no items" % no)
            inos, ilabels = set(), set()
            for it in items:
                ino = str(it.get("item_no", it.get("no")))
                if ino in inos:
                    errors.append("block %s duplicate item no %s" % (no, ino))
                inos.add(ino)
                if not it.get("label"):
                    errors.append("block %s item %s missing label" % (no, ino))
                if not it.get("value_key"):
                    errors.append("block %s item %s missing value_key" % (no, ino))
                if it.get("label") in ilabels:
                    errors.append("block %s duplicate label %s" % (no, it.get("label")))
                ilabels.add(it.get("label"))
        elif layout == "narrative":
            if not b.get("required_points"):
                errors.append("block %s narrative has no required_points" % no)
        elif layout == "standard_list":
            if not b.get("fields"):
                errors.append("block %s standard_list has no fields" % no)
            if not b.get("value_key"):
                errors.append("block %s standard_list has no value_key" % no)
        elif layout == "table":
            if not b.get("columns"):
                errors.append("block %s table has no columns" % no)
            if not b.get("rows_key"):
                errors.append("block %s table has no rows_key" % no)
    return errors


def validate_all(data):
    results = {}
    for name, t in (data.get("templates") or {}).items():
        results[name] = validate_template(t)
    return results


def _val(values, key):
    v = values.get(key)
    if isinstance(v, str):
        return v.strip()
    return v


def compile_contract(template_name, values, section_id=None, data=None):
    data = data or load()
    t = (data.get("templates") or {}).get(template_name)
    if not t:
        raise KeyError("template not found: %s" % template_name)
    errors = validate_template(t)
    if errors:
        raise ValueError("invalid template: " + "; ".join(errors))
    blocks = []
    for b in t["blocks"]:
        out = {"block_no": str(b.get("block_no", b.get("no"))), "key": b["key"], "title": b["title"],
               "layout": b["layout"]}
        layout = b["layout"]
        if layout == "numbered_list":
            items = []
            for it in b["items"]:
                v = _val(values, it["value_key"])
                filled = v not in (None, "", [], {})
                items.append({
                    "item_no": str(it.get("item_no", it.get("no"))), "label": it["label"],
                    "value_key": it["value_key"],
                    "value": v if filled else "",
                    "status": "filled" if filled else "gap",
                    "required": bool(it.get("required", True)),
                })
            out["items"] = items
            out["status"] = "filled" if all(i["status"] == "filled" for i in items) else "gap"
        elif layout == "narrative":
            v = _val(values, b["key"])
            out["value"] = v or ""
            out["required_points"] = b["required_points"]
            out["status"] = "filled" if v else "gap"
        elif layout == "standard_list":
            rows = _val(values, b["value_key"]) or []
            out["fields"] = b["fields"]
            out["items"] = rows
            out["status"] = "filled" if rows else "gap"
        elif layout == "table":
            rows = _val(values, b["rows_key"]) or []
            out["columns"] = b["columns"]
            out["rows"] = rows
            out["status"] = "filled" if rows else "gap"
        blocks.append(out)
    return {
        "schema_version": "1.0",
        "template": template_name,
        "section_id": section_id or t.get("section_id"),
        "title": t["title"],
        "render_policy": "verbatim_structure",
        "blocks": blocks,
    }


def render_markdown(contract):
    lines = []
    sid = contract.get("section_id") or ""
    lines += [f"## {sid} {contract.get('title') or ''}".rstrip(), ""]
    for b in contract.get("blocks") or []:
        no = b.get("block_no", b.get("no"))
        lines.append(f"### {no}. {b.get('title')}" if str(no).isdigit()
                     else f"### {no} {b.get('title')}")
        lines.append("")
        layout = b.get("layout")
        if layout == "numbered_list":
            for it in b.get("items") or []:
                val = it.get("value") or "〔待补〕"
                lines.append(f"（{it.get('item_no', it.get('no'))}）{it['label']}：{val}")
            lines.append("")
        elif layout == "narrative":
            lines += [(b.get("value") or "〔待补〕"), ""]
        elif layout == "standard_list":
            for i, row in enumerate(b.get("items") or [], 1):
                if isinstance(row, dict):
                    text = "；".join(str(row.get(f, "")) for f in b.get("fields") or [])
                else:
                    text = str(row)
                lines.append(f"（{i}）{text}")
            lines.append("")
        elif layout == "table":
            cols = b.get("columns") or []
            lines.append("| " + " | ".join(cols) + " |")
            lines.append("|" + "---|" * len(cols))
            for row in b.get("rows") or []:
                cells = row if isinstance(row, list) else [row.get(c, "") for c in cols]
                lines.append("| " + " | ".join(str(c) for c in cells) + " |")
            lines.append("")
    return "\n".join(lines).rstrip() + "\n"


def _sections(markdown):
    """Return list of (heading, body) at ### level."""
    out = []
    cur = None
    buf = []
    for line in markdown.splitlines():
        if line.startswith("### "):
            if cur is not None:
                out.append((cur, "\n".join(buf)))
            cur = line[4:].strip()
            buf = []
        elif cur is not None:
            buf.append(line)
    if cur is not None:
        out.append((cur, "\n".join(buf)))
    return out


def check_markdown(contract, markdown):
    findings = []
    sections = _sections(markdown)
    section_map = {}
    for h, body in sections:
        # Normalize "1. 设计依据" / "1.设计依据" / "① 防火设计"
        key = re.sub(r"^[0-9０-９①-⑳]+[.．\s]*", "", h).strip()
        section_map.setdefault(key, body)
        section_map.setdefault(h.strip(), body)
    for b in contract.get("blocks") or []:
        title = b.get("title")
        body = section_map.get(title)
        if body is None:
            findings.append({"code": "E_LAYOUT_MISSING_BLOCK", "block": title,
                             "severity": "blocker"})
            continue
        if b.get("layout") == "numbered_list":
            found = re.findall(r"^（?([0-9０-９]+)）?[.．、]?\s*([^：:\n]{1,30})[：:]",
                               body, re.M)
            expected = [(str(i.get("item_no", i.get("no"))), i["label"]) for i in b.get("items") or []]
            found_norm = [(str(n), lab.strip()) for n, lab in found]
            for no, label in expected:
                if (no, label) not in found_norm:
                    findings.append({"code": "E_LAYOUT_ITEM", "block": title,
                                     "item": no, "label": label,
                                     "severity": "blocker"})
            if len(found_norm) != len(expected):
                findings.append({"code": "E_LAYOUT_COUNT", "block": title,
                                 "expected": len(expected), "actual": len(found_norm),
                                 "severity": "blocker"})
        elif b.get("layout") == "narrative":
            for point in b.get("required_points") or []:
                if point not in body:
                    findings.append({"code": "E_LAYOUT_POINT", "block": title,
                                     "point": point, "severity": "advisory"})
        elif b.get("layout") == "standard_list":
            if not body.strip():
                findings.append({"code": "E_LAYOUT_STANDARD_EMPTY", "block": title,
                                 "severity": "blocker"})
        elif b.get("layout") == "table":
            cols = b.get("columns") or []
            if cols and not all(c in body for c in cols):
                findings.append({"code": "E_LAYOUT_TABLE", "block": title,
                                 "severity": "blocker"})
    return {"ok": not any(f["severity"] == "blocker" for f in findings),
            "findings": findings}


def main(argv=None):
    parser = argparse.ArgumentParser()
    sub = parser.add_subparsers(dest="cmd", required=True)
    sub.add_parser("validate")
    p = sub.add_parser("compile")
    p.add_argument("--template", required=True)
    p.add_argument("--values", required=True)
    p.add_argument("--section")
    p.add_argument("--out")
    p = sub.add_parser("render")
    p.add_argument("--contract", required=True)
    p.add_argument("--out")
    p = sub.add_parser("check")
    p.add_argument("--contract", required=True)
    p.add_argument("--markdown", required=True)
    args = parser.parse_args(argv)

    if args.cmd == "validate":
        res = validate_all(load())
        ok = all(not v for v in res.values())
        print(json.dumps({"ok": ok, "results": res}, ensure_ascii=False, indent=2))
        return 0 if ok else 1
    if args.cmd == "compile":
        values = json.loads(pathlib.Path(args.values).read_text(encoding="utf-8"))
        contract = compile_contract(args.template, values, args.section)
        text = json.dumps(contract, ensure_ascii=False, indent=2) + "\n"
        if args.out:
            pathlib.Path(args.out).write_text(text, encoding="utf-8")
        print(text)
        return 0
    if args.cmd == "render":
        contract = json.loads(pathlib.Path(args.contract).read_text(encoding="utf-8"))
        text = render_markdown(contract)
        if args.out:
            pathlib.Path(args.out).write_text(text, encoding="utf-8")
        print(text)
        return 0
    if args.cmd == "check":
        contract = json.loads(pathlib.Path(args.contract).read_text(encoding="utf-8"))
        markdown = pathlib.Path(args.markdown).read_text(encoding="utf-8")
        res = check_markdown(contract, markdown)
        print(json.dumps(res, ensure_ascii=False, indent=2))
        return 0 if res["ok"] else 1
    return 2


if __name__ == "__main__":
    sys.exit(main())
