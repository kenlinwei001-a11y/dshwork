#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""File-mode human edit watcher.

Poll project teams/write/*.md; when a file changes and the section is not
owned by a fresh non-watcher lock, call _core.detect_human_edit(project, section).
This is the file-mode counterpart of editor events: actor is inferred as human
because AI must use submit_draft / propose_patch, not write files directly.

Usage:
  SHAPE_PKG_PROJECTS=... SHAPE_PKG_ROOT=... python3 watch_human_edits.py --project loop-c4
  ... --all --interval 2
"""
import argparse
import json
import os
import pathlib
import sys
import time

ROOT = pathlib.Path(__file__).resolve().parent


def projects_dir():
    return pathlib.Path(os.environ.get("SHAPE_PKG_PROJECTS", "可研项目"))


def shape_root():
    return pathlib.Path(os.environ.get("SHAPE_PKG_ROOT", "形包"))


def core():
    sr = shape_root()
    sys.path.insert(0, str(sr / "mcp"))
    import _core  # noqa: E402
    return _core


def lock_path(project, section):
    return project / ".locks" / (section.replace("/", "_") + ".lock")


def lock_owned_by_other(project, section, ttl=900):
    p = lock_path(project, section)
    if not p.exists():
        return False
    try:
        d = json.loads(p.read_text(encoding="utf-8"))
    except Exception:
        return True
    if d.get("owner") == "watcher":
        return False
    age = time.time() - float(d.get("at_epoch") or 0)
    return age <= ttl


def claim(project, section):
    p = lock_path(project, section)
    p.parent.mkdir(parents=True, exist_ok=True)
    try:
        fd = os.open(str(p), os.O_CREAT | os.O_EXCL | os.O_WRONLY)
    except FileExistsError:
        return False
    with os.fdopen(fd, "w", encoding="utf-8") as f:
        json.dump({"owner": "watcher", "section": section, "pid": os.getpid(),
                   "at_epoch": time.time(), "at": time.strftime("%Y-%m-%dT%H:%M:%S")}, f)
    return True


def release(project, section):
    p = lock_path(project, section)
    try:
        d = json.loads(p.read_text(encoding="utf-8"))
        if d.get("owner") == "watcher":
            p.unlink()
    except Exception:
        pass


def scan(project, seen, _core, force=False):
    out = []
    tw = project / "teams" / "write"
    if not tw.exists():
        return out
    # 只同步显式启用的项目，避免 watcher 扫到旧副本/别人正在写的项目。
    if not force and not (project / ".human_edit_watch").exists():
        return out
    for f in sorted(tw.glob("*.md")):
        sec = f.stem
        st = f.stat()
        key = (st.st_mtime_ns, st.st_size)
        if seen.get(sec) == key:
            continue
        if lock_owned_by_other(project, sec):
            seen[sec] = key
            out.append({"project": project.name, "section": sec, "skipped": "locked_by_other"})
            continue
        if not claim(project, sec):
            seen[sec] = key
            out.append({"project": project.name, "section": sec, "skipped": "lock_race"})
            continue
        try:
            r = _core.detect_human_edit(project.name, sec)
            out.append({"project": project.name, "section": sec, "result": {k: r.get(k) for k in
                        ("ok", "detected", "changed", "class", "body_sha256", "stale", "error")},
                        "rev_tasks": len(r.get("rev_tasks") or [])})
        finally:
            release(project, sec)
        seen[sec] = key
    return out


def main(argv):
    ap = argparse.ArgumentParser()
    ap.add_argument("--project", action="append", default=[])
    ap.add_argument("--all", action="store_true")
    ap.add_argument("--interval", type=float, default=2.0)
    ap.add_argument("--once", action="store_true")
    ap.add_argument("--force", action="store_true", help="scan explicit --project even without .human_edit_watch")
    args = ap.parse_args(argv[1:])
    _core = core()
    root = projects_dir()
    targets = [root / p for p in args.project] if args.project else []
    if args.all:
        targets = [p for p in root.iterdir() if (p / "teams" / "write").exists()]
    if not targets:
        print(json.dumps({"ok": False, "error": "no_projects"}, ensure_ascii=False))
        return 2
    seen = {}
    while True:
        batch = []
        for p in targets:
            batch += scan(p, seen, _core, force=args.force)
        if batch:
            print(json.dumps({"at": time.strftime("%Y-%m-%dT%H:%M:%S"), "events": batch},
                             ensure_ascii=False), flush=True)
        if args.once:
            return 0
        time.sleep(max(0.5, args.interval))


if __name__ == "__main__":
    sys.exit(main(sys.argv))
