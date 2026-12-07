#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Build A7 `_pipeline/<section>.json` manifests for every section with a body.

Generic, project-agnostic rollout helper:
  * discovers section bodies from ``teams/write/<section>.md``;
  * sections with no ``_calculations/*.requests.json`` (and no prebuilt
    ``_calculations/<section>.json``) are run with ``--allow-no-calculation``;
  * sections with calculations are run normally, so real calculation errors
    are not hidden;
  * only reads the body/DB and writes pipeline artifacts.

Usage:
    python3 rollout_pipeline.py --project <project-root>
        [--db 报告上下文.db] [--body-dir teams/write] [--out-dir _pipeline]
        [--sections 5.3,7.1] [--summary <path>] [--no-allow-no-calculation]
"""
import argparse
import json
import pathlib
import re
import subprocess
import sys

HERE = pathlib.Path(__file__).resolve().parent
PIPELINE = HERE / "production_pipeline.py"
SECTION_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,63}$")


def natural_key(value):
    return [int(part) if part.isdigit() else part for part in re.split(r"(\d+)", value)]


def outline_section_ids(project):
    path = project / "standards" / "大纲-304.parsed.json"
    ids = set()
    if not path.is_file():
        return ids
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except Exception:
        return ids

    def walk(value):
        if isinstance(value, dict):
            section_id = value.get("id")
            if isinstance(section_id, str) and section_id:
                ids.add(section_id)
            for item in value.values():
                walk(item)
        elif isinstance(value, list):
            for item in value:
                walk(item)

    walk(data)
    return ids


def pipeline_section_id(body_section, outline_ids):
    """Map body aliases such as GAP-6.4 to the canonical outline id 6.4."""
    if body_section.startswith("GAP-"):
        canonical = body_section[4:]
        if canonical in outline_ids:
            return canonical
    return body_section


def discover_sections(project, body_dir):
    root = project / body_dir
    sections = []
    if not root.is_dir():
        return sections
    for path in sorted(root.glob("*.md"), key=lambda p: natural_key(p.stem)):
        name = path.stem
        if name.endswith(".bak") or name.startswith("_"):
            continue
        if not SECTION_RE.fullmatch(name):
            continue
        sections.append(name)
    return sections


def has_calculation_inputs(project, section):
    calc_dir = project / "_calculations"
    return (
        (calc_dir / ("%s.requests.json" % section)).is_file()
        or (calc_dir / ("%s.json" % section)).is_file()
    )


def run_one(project, section, body_section, db, body_dir, out_dir, allow_no_calc):
    out_path = project / out_dir / ("%s.json" % section)
    body_path = project / body_dir / ("%s.md" % body_section)
    allow = allow_no_calc and not has_calculation_inputs(project, section)
    command = [
        sys.executable or "python3",
        str(PIPELINE),
        "run",
        "--project", str(project),
        "--section", section,
        "--out", str(out_path),
        "--body", str(body_path.relative_to(project)),
        "--db", db,
    ]
    if allow:
        command.append("--allow-no-calculation")
    result = subprocess.run(
        command, cwd=str(project), capture_output=True, text=True, timeout=300
    )
    manifest = None
    if out_path.is_file():
        try:
            manifest = json.loads(out_path.read_text(encoding="utf-8"))
        except Exception:
            manifest = None
    verification = (manifest or {}).get("verification") or {}
    return {
        "section": section,
        "body_section": body_section,
        "allow_no_calculation": allow,
        "rc": result.returncode,
        "ready_for_writing": (manifest or {}).get("ready_for_writing"),
        "verdict": verification.get("verdict"),
        "blockers": [
            {"code": item.get("code"), "message": item.get("message")}
            for item in (manifest or {}).get("blockers") or []
        ],
        "stdout": (result.stdout or "")[-500:],
        "stderr": (result.stderr or "")[-500:],
        "manifest": str(out_path),
    }


def main(argv=None):
    parser = argparse.ArgumentParser(description="A7 pipeline rollout for every section body")
    parser.add_argument("--project", required=True, help="project root")
    parser.add_argument("--db", default="报告上下文.db", help="report-context DB (read-only)")
    parser.add_argument("--body-dir", default="teams/write", help="body directory")
    parser.add_argument("--out-dir", default="_pipeline", help="manifest directory")
    parser.add_argument("--sections", help="comma-separated section ids (default: discover)")
    parser.add_argument("--summary", help="summary JSON path (default: <out-dir>/rollout.json)")
    parser.add_argument("--no-allow-no-calculation", action="store_true",
                        help="require a calculation bundle for every section")
    args = parser.parse_args(argv)

    project = pathlib.Path(args.project).resolve()
    if not (project / "project_profile.json").is_file():
        print(json.dumps({"ok": False, "error": "project_profile.json missing"}, ensure_ascii=False))
        return 2
    if args.sections:
        sections = [item.strip() for item in args.sections.split(",") if item.strip()]
    else:
        sections = discover_sections(project, args.body_dir)
    out_dir = project / args.out_dir
    out_dir.mkdir(parents=True, exist_ok=True)
    outline_ids = outline_section_ids(project)

    results = []
    for body_section in sections:
        section = pipeline_section_id(body_section, outline_ids)
        try:
            results.append(run_one(
                project, section, body_section, args.db, args.body_dir, args.out_dir,
                allow_no_calc=not args.no_allow_no_calculation,
            ))
        except Exception as exc:
            results.append({
                "section": section, "body_section": body_section,
                "rc": 2, "ready_for_writing": False,
                "verdict": None, "blockers": [{"code": "E_EXCEPTION",
                                                "message": "%s: %s" % (type(exc).__name__, exc)}],
                "manifest": str(out_dir / ("%s.json" % section)),
            })

    summary = {
        "ok": all(item.get("rc") == 0 and item.get("ready_for_writing") is True
                  and item.get("verdict") == "PASS" for item in results),
        "project": str(project),
        "sections": len(results),
        "passed": sum(1 for item in results
                      if item.get("rc") == 0 and item.get("verdict") == "PASS"),
        "failed": [item["section"] for item in results
                   if not (item.get("rc") == 0 and item.get("verdict") == "PASS")],
        "results": results,
    }
    summary_path = pathlib.Path(args.summary) if args.summary else out_dir / "rollout.json"
    summary_path.parent.mkdir(parents=True, exist_ok=True)
    summary_path.write_text(json.dumps(summary, ensure_ascii=False, indent=2), encoding="utf-8")
    print(json.dumps({
        "ok": summary["ok"], "sections": summary["sections"],
        "passed": summary["passed"], "failed": summary["failed"],
        "summary": str(summary_path),
    }, ensure_ascii=False, indent=2))
    return 0 if summary["ok"] else 1


if __name__ == "__main__":
    sys.exit(main())
