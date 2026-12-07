#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Reusable section-module library.

A module is a pre-reviewed argument skeleton, not boilerplate prose.  It
contains slots, claim roles, paragraph patterns and think-tank formulations.
Project-specific facts, evidence and calculations must still be bound by the
writer/auditor.

Commands:
  list
  show --module overview
  validate
  render --module overview --facts facts.json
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
DEFAULT_ROOT = HERE.parent / "modules"


def load_index(root=None):
    root = pathlib.Path(root) if root else DEFAULT_ROOT
    data = yaml.safe_load((root / "module_index.yaml").read_text(encoding="utf-8"))
    return data, root


def load_module(module_id, root=None):
    index, root = load_index(root)
    entry = next((m for m in index.get("modules") or []
                  if m.get("id") == module_id), None)
    if not entry:
        raise KeyError("module not found: %s" % module_id)
    module = yaml.safe_load((root / entry["file"]).read_text(encoding="utf-8"))
    module["_file"] = entry["file"]
    return module


def _format(value, facts):
    if isinstance(value, str):
        return value.format_map(facts)
    if isinstance(value, list):
        return [_format(x, facts) for x in value]
    if isinstance(value, dict):
        return {k: _format(v, facts) for k, v in value.items()}
    return value


def _placeholders(text):
    return set(re.findall(r"\{([A-Za-z_][A-Za-z0-9_]*)\}", text or ""))


def validate_module(module):
    errors = []
    for key in ("id", "chapter", "title", "slots", "argument_skeleton"):
        if key not in module:
            errors.append("missing %s" % key)
    slots = set((module.get("slots") or {}).keys())
    ids = set()
    for claim in module.get("argument_skeleton") or []:
        cid = claim.get("claim_id")
        if not cid:
            errors.append("claim without claim_id")
        elif cid in ids:
            errors.append("duplicate claim_id %s" % cid)
        ids.add(cid)
        for ph in _placeholders(claim.get("claim") or ""):
            if ph not in slots:
                errors.append("%s uses undeclared slot %s" % (cid, ph))
        if not claim.get("role"):
            errors.append("%s missing role" % cid)
    for field in ("paragraph_patterns", "think_tank"):
        for text in module.get(field) or []:
            for ph in _placeholders(text):
                if ph not in slots:
                    errors.append("%s uses undeclared slot %s" % (field, ph))
    return errors


def render_module(module, facts):
    errors = validate_module(module)
    if errors:
        raise ValueError("invalid module: " + "; ".join(errors))
    missing = [k for k in (module.get("slots") or {}) if k not in facts]
    if missing:
        raise KeyError("missing facts: " + ", ".join(missing))
    skeleton = _format(module.get("argument_skeleton") or [], facts)
    claims = []
    for item in skeleton:
        claims.append({
            "claim_id": item["claim_id"],
            "role": item.get("role"),
            "statement": item.get("claim"),
            "support": item.get("support") or [],
            "status": "supported",  # evidence binding is a later stage
            "module_id": module["id"],
        })
    return {
        "schema_version": "1.0",
        "module_id": module["id"],
        "title": module.get("title"),
        "claims": claims,
        "paragraph_patterns": _format(module.get("paragraph_patterns") or [], facts),
        "think_tank": _format(module.get("think_tank") or [], facts),
    }


def main(argv=None):
    parser = argparse.ArgumentParser()
    sub = parser.add_subparsers(dest="cmd", required=True)
    sub.add_parser("list")
    p = sub.add_parser("show"); p.add_argument("--module", required=True)
    sub.add_parser("validate")
    p = sub.add_parser("render")
    p.add_argument("--module", required=True)
    p.add_argument("--facts", required=True)
    args = parser.parse_args(argv)

    if args.cmd == "list":
        index, root = load_index()
        print(json.dumps(index, ensure_ascii=False, indent=2))
        return 0
    if args.cmd == "show":
        print(json.dumps(load_module(args.module), ensure_ascii=False, indent=2))
        return 0
    if args.cmd == "validate":
        index, root = load_index()
        results = {}
        for entry in index.get("modules") or []:
            module = load_module(entry["id"], root)
            results[entry["id"]] = validate_module(module)
        ok = all(not v for v in results.values())
        print(json.dumps({"ok": ok, "results": results}, ensure_ascii=False,
                         indent=2))
        return 0 if ok else 1
    if args.cmd == "render":
        module = load_module(args.module)
        facts = json.loads(pathlib.Path(args.facts).read_text(encoding="utf-8"))
        print(json.dumps(render_module(module, facts), ensure_ascii=False,
                         indent=2))
        return 0
    return 2


if __name__ == "__main__":
    sys.exit(main())
