#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Validate and display the unified Goal/State/Actions/Evidence/Stop contract."""
from __future__ import annotations

import argparse
import json
import pathlib
import sys

try:
    import yaml
except Exception as exc:  # pragma: no cover
    raise SystemExit("PyYAML is required: %s" % exc)

HERE = pathlib.Path(__file__).resolve().parent
DEFAULT = HERE.parent / "references" / "goal-contract.yaml"
REQUIRED = ("goal", "state", "actions", "evidence", "stop")


def load(path=None):
    return yaml.safe_load(pathlib.Path(path or DEFAULT).read_text(encoding="utf-8"))


def validate_role(role, data):
    errors = []
    if not data.get("loop"):
        errors.append("missing loop")
    for field in REQUIRED:
        if not isinstance(data.get(field), dict):
            errors.append("missing %s" % field)
    goal = data.get("goal") or {}
    for key in ("objective", "success", "failure"):
        if not goal.get(key):
            errors.append("goal.%s missing" % key)
    state = data.get("state") or {}
    for key in ("inputs", "artifacts"):
        if not state.get(key):
            errors.append("state.%s missing" % key)
    actions = data.get("actions") or {}
    for key in ("allowed", "forbidden"):
        if not actions.get(key):
            errors.append("actions.%s missing" % key)
    evidence = data.get("evidence") or {}
    if not evidence.get("required"):
        errors.append("evidence.required missing")
    if not evidence.get("rule"):
        errors.append("evidence.rule missing")
    stop = data.get("stop") or {}
    for key in ("success", "failure", "budget", "escalation"):
        if not stop.get(key):
            errors.append("stop.%s missing" % key)
    return errors


def validate(data):
    results = {}
    for role, body in (data.get("roles") or {}).items():
        results[role] = validate_role(role, body)
    return results


def main(argv=None):
    parser = argparse.ArgumentParser()
    sub = parser.add_subparsers(dest="cmd", required=True)
    sub.add_parser("validate")
    p = sub.add_parser("show")
    p.add_argument("--role", required=True)
    args = parser.parse_args(argv)
    data = load()
    if args.cmd == "validate":
        results = validate(data)
        ok = all(not v for v in results.values())
        print(json.dumps({"ok": ok, "results": results}, ensure_ascii=False,
                         indent=2))
        return 0 if ok else 1
    if args.cmd == "show":
        role = (data.get("roles") or {}).get(args.role)
        if not role:
            print(json.dumps({"ok": False, "error": "role not found"},
                             ensure_ascii=False))
            return 1
        print(json.dumps({"ok": True, "role": args.role, "contract": role},
                         ensure_ascii=False, indent=2))
        return 0
    return 2


if __name__ == "__main__":
    sys.exit(main())
