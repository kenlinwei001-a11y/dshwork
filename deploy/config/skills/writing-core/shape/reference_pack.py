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
import urllib.parse
import urllib.request


class ReferencePackError(RuntimeError):
    pass


def _is_remote(address):
    return str(address).startswith(("http://", "https://"))


def _fetch_text(url, max_bytes=2_000_000):
    req = urllib.request.Request(str(url), headers={"User-Agent": "workdsh-reference-pack/1.0"})
    with urllib.request.urlopen(req, timeout=20) as resp:
        data = resp.read(max_bytes + 1)
    if len(data) > max_bytes:
        raise ReferencePackError("E_REFERENCE_ADDRESS: remote section too large")
    return data.decode("utf-8", errors="replace")


def _manifest_path(address):
    p = pathlib.Path(address).expanduser()
    if p.is_dir():
        p = p / "reference_pack.json"
    return p.resolve()


def load(address):
    raw = str(address)
    if _is_remote(raw):
        try:
            data = json.loads(_fetch_text(raw))
        except Exception as exc:
            raise ReferencePackError("E_REFERENCE_ADDRESS: manifest fetch failed: %s" % exc)
        data["_base"] = raw.rsplit("/", 1)[0] + "/"
        data["_remote"] = True
    else:
        p = _manifest_path(raw)
        if not p.is_file():
            raise ReferencePackError("E_REFERENCE_ADDRESS: manifest not found: %s" % p)
        data = json.loads(p.read_text(encoding="utf-8"))
        data["_base"] = str(p.parent)
        data["_remote"] = False
    if not isinstance(data, dict) or not isinstance(data.get("sections"), dict):
        raise ReferencePackError("E_REFERENCE_ADDRESS: invalid manifest")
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
        alias = (data.get("aliases") or {}).get(str(section_id))
        if alias:
            entry = (data.get("sections") or {}).get(str(alias))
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
    if data.get("_remote"):
        path = urllib.parse.urljoin(data["_base"], entry.get("path") or "")
        try:
            text = _fetch_text(path)
        except Exception:
            text = ""
    else:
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
