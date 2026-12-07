#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Read the reference-report pack pushed by the system.

The system owns report selection, storage and permissions.  The writing team
only receives an address (a directory or a manifest file) and reads the
section-aligned text for style/structure reference.

Manifest (reference_pack.json):
{
  "schema_version": "1.0",
  "report_id": "report-...",
  "title": "...",
  "sections": {
    "5.2.1": {"canonical_section": "5.1", "title": "...", "path": "sections/5.2.1.md"}
  }
}
"""
from __future__ import annotations

import argparse
import json
import pathlib
import sys


class ReferencePackError(RuntimeError):
    pass


def _manifest_path(address):
    p = pathlib.Path(address).expanduser()
    if p.is_dir():
        p = p / "reference_pack.json"
    return p.resolve()


def load(address):
    p = _manifest_path(address)
    if not p.is_file():
        raise ReferencePackError("E_REFERENCE_ADDRESS: manifest not found: %s" % p)
    data = json.loads(p.read_text(encoding="utf-8"))
    if not isinstance(data, dict) or not isinstance(data.get("sections"), dict):
        raise ReferencePackError("E_REFERENCE_ADDRESS: invalid manifest")
    data["_base"] = str(p.parent)
    return data


def _safe_path(base, rel):
    root = pathlib.Path(base).resolve()
    target = (root / rel).resolve()
    if root != target and root not in target.parents:
        raise ReferencePackError("E_REFERENCE_ADDRESS: path escapes pack")
    return target


def section(address, section_id, max_chars=3000):
    data = load(address)
    entry = (data.get("sections") or {}).get(str(section_id))
    if not entry:
        # Allow canonical-section fallback (e.g. 5.2.1 -> 5.1).
        for k, v in (data.get("sections") or {}).items():
            if str(v.get("canonical_section")) == str(section_id):
                entry = v
                break
    if not entry:
        return {"ok": True, "report_id": data.get("report_id"),
                "section": section_id, "snippets": [],
                "note": "no section in reference pack"}
    path = _safe_path(data["_base"], entry.get("path") or "")
    text = path.read_text(encoding="utf-8") if path.is_file() else ""
    text = text[:max_chars]
    return {
        "ok": True,
        "report_id": data.get("report_id"),
        "report_title": data.get("title"),
        "section": section_id,
        "canonical_section": entry.get("canonical_section"),
        "title": entry.get("title"),
        "snippets": [{"path": str(path), "text": text}] if text else [],
        "note": "" if text else "section file empty/missing",
    }


def main(argv=None):
    parser = argparse.ArgumentParser()
    sub = parser.add_subparsers(dest="cmd", required=True)
    p = sub.add_parser("show")
    p.add_argument("--address", required=True)
    p.add_argument("--section", required=True)
    p.add_argument("--max-chars", type=int, default=3000)
    args = parser.parse_args(argv)
    try:
        out = section(args.address, args.section, args.max_chars)
    except ReferencePackError as exc:
        print(json.dumps({"ok": False, "error": str(exc)}, ensure_ascii=False,
                         indent=2))
        return 1
    print(json.dumps(out, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    sys.exit(main())
