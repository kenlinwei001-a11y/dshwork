#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""report-runtime MVP (staging): project-level VCS + probe for report DB.

Not a live plugin yet. No publish. It writes only the target project DB and
the managed section/artifact files restored by revert_last.
"""
import argparse
import hashlib
import json
import os
import pathlib
import sqlite3
import sys
from datetime import datetime

SCHEMA = pathlib.Path(__file__).with_name("schema.sql")


def now():
    return datetime.now().isoformat(timespec="seconds")


def project_dir(arg):
    p = pathlib.Path(arg)
    if p.is_absolute():
        return p
    root = pathlib.Path(os.environ.get("SHAPE_PKG_PROJECTS", "可研项目"))
    return root / arg


def db_path(project):
    return project / "报告上下文.db"


def connect(project):
    db = sqlite3.connect(str(db_path(project)))
    db.executescript(SCHEMA.read_text(encoding="utf-8"))
    return db


def sha(text):
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def tree_hash(entries):
    lines = [f"{path}:{bh}\n" for path, bh in sorted(entries.items(), key=lambda kv: kv[0].encode("utf-8"))]
    return hashlib.sha256("".join(lines).encode("utf-8")).hexdigest()


def commit_id(parent, th, author, at, kind, message):
    raw = "\n".join([parent or "", th, author, at, kind, message or ""])
    return "c-" + hashlib.sha256(raw.encode("utf-8")).hexdigest()[:16]


def write_dir(project):
    return project / "teams" / "write"


def section_files(project):
    d = write_dir(project)
    return sorted(d.glob("*.md")) if d.exists() else []


# Pipeline artifacts that belong in the same version tree as section bodies.
# Project-side layout          -> version tree path
#   _argument/<name>.json      -> argument/<name>.json
#   _readiness/<name>.json     -> readiness/<name>.json
#   _closeout/<name>.json      -> closeout/<name>.json
#   _pipeline/<name>.json      -> pipeline/<name>.json
#   _applicability/<name>.json -> applicability/<name>.json
#   _calculations/<name>.json  -> calculations/<name>.json
#   _claim_graph/<name>.json   -> claim_graph/<name>.json
#   _verification/<name>.json  -> verification/<name>.json
#
# Every one of these dirs is opt-in: projects that do not have it produce no
# tree entry, so legacy projects keep the old sections-only behaviour.
ARTIFACT_DIRS = (
    ("_argument", "argument"),
    ("_readiness", "readiness"),
    ("_closeout", "closeout"),
    ("_pipeline", "pipeline"),
    ("_applicability", "applicability"),
    ("_calculations", "calculations"),
    ("_claim_graph", "claim_graph"),
    ("_verification", "verification"),
)


def artifact_files(project):
    """Return [(file, tree_path)] for the JSON artifacts under the managed dirs."""
    out = []
    for dirname, prefix in ARTIFACT_DIRS:
        d = project / dirname
        if not d.is_dir():
            continue
        for f in sorted(d.glob("*.json")):
            if f.is_file():
                out.append((f, f"{prefix}/{f.name}"))
    return out


def collect_entries(project):
    entries, contents = {}, {}
    for f in section_files(project):
        text = f.read_text(encoding="utf-8")
        bh = sha(text)
        entries[f"sections/{f.name}"] = bh
        contents[bh] = text
    for f, path in artifact_files(project):
        text = f.read_text(encoding="utf-8")
        bh = sha(text)
        entries[path] = bh
        contents[bh] = text
    # Empty managed dirs still carry intent (e.g. _readiness exists but no
    # section report yet). Version them as a marker so status/diff/revert do
    # not silently lose the directory. Older projects without these dirs are
    # unaffected.
    for dirname, prefix in ARTIFACT_DIRS:
        d = project / dirname
        if d.is_dir() and not any(f.is_file() for f in d.glob("*.json")):
            marker = f"{prefix}/"
            bh = sha("")
            entries[marker] = bh
            contents[bh] = ""
    return entries, contents


def entry_kind(path):
    if path.endswith("/"):
        return "dir"
    return "section" if path.startswith("sections/") else "artifact"


def restore_target(project, path):
    """Map a version-tree path back to its project file (or dir for markers)."""
    if path.endswith("/"):
        for dirname, prefix in ARTIFACT_DIRS:
            if path == prefix + "/":
                return project / dirname
        return None
    if path.startswith("sections/"):
        name = path.split("/", 1)[1]
        if not name or name in (".", "..") or "/" in name:
            return None
        return write_dir(project) / name
    for dirname, prefix in ARTIFACT_DIRS:
        if path.startswith(prefix + "/"):
            name = path.split("/", 1)[1]
            if not name or name in (".", "..") or "/" in name:
                return None
            return project / dirname / name
    return None


def managed_files(project):
    """Current managed paths -> [(path, file or None for dir markers)]."""
    out = [(f"sections/{f.name}", f) for f in section_files(project)]
    out += [(path, f) for f, path in artifact_files(project)]
    for dirname, prefix in ARTIFACT_DIRS:
        d = project / dirname
        if d.is_dir() and not any(f.is_file() for f in d.glob("*.json")):
            out.append((f"{prefix}/", None))
    return out


def head(db):
    row = db.execute("select commit_id from refs where name='head'").fetchone()
    return row[0] if row else None


def commit_row(db, cid):
    row = db.execute("select id,parent_id,tree_hash,author,at,kind,message from commits where id=?", (cid,)).fetchone()
    if not row:
        return None
    keys = ("id", "parent_id", "tree_hash", "author", "at", "kind", "message")
    return dict(zip(keys, row))


def checkpoint(project, message="checkpoint", author="architect", kind="checkpoint"):
    entries, contents = collect_entries(project)
    th = tree_hash(entries)
    parent = head_conn(project)
    at = now()
    cid = commit_id(parent, th, author, at, kind, message)
    db = connect(project)
    blob_cols = {r[1] for r in db.execute("PRAGMA table_info(blobs)")}
    for path, bh in entries.items():
        text = contents.get(bh, "")
        if "kind" in blob_cols:
            db.execute("insert or ignore into blobs(hash,kind,content,bytes) "
                       "values(?,?,?,?)",
                       (bh, entry_kind(path), text, len(text.encode("utf-8"))))
        else:
            db.execute("insert or ignore into blobs(hash,content) values(?,?)",
                       (bh, text))
    db.execute("insert or replace into commits(id,parent_id,tree_hash,author,at,kind,message) values(?,?,?,?,?,?,?)",
               (cid, parent, th, author, at, kind, message))
    for path, bh in entries.items():
        db.execute("insert or replace into tree_entries(commit_id,path,blob_hash) values(?,?,?)", (cid, path, bh))
    db.execute("insert or replace into refs(name,commit_id,updated_at) values('head',?,?)", (cid, at))
    db.commit()
    db.close()
    return {"ok": True, "commit": cid, "parent": parent, "tree_hash": th, "entries": len(entries)}


def head_conn(project):
    db = connect(project)
    h = head(db)
    db.close()
    return h


def entry_map(db, cid):
    return {r[0]: r[1] for r in db.execute("select path,blob_hash from tree_entries where commit_id=?", (cid,))}


def status(project):
    db = connect(project)
    h = head(db)
    if not h:
        db.close()
        return {"ok": True, "head": None, "dirty": [], "commits": 0}
    want = entry_map(db, h)
    have, _ = collect_entries(project)
    dirty = sorted(p for p in set(want) | set(have) if want.get(p) != have.get(p))
    n = db.execute("select count(*) from commits").fetchone()[0]
    c = commit_row(db, h)
    db.close()
    return {"ok": True, "head": h, "head_commit": c, "commits": n, "dirty": dirty}


def diff(project, a, b):
    db = connect(project)
    ea, eb = entry_map(db, a), entry_map(db, b)
    db.close()
    changed = sorted(p for p in set(ea) | set(eb) if ea.get(p) != eb.get(p))
    return {"ok": True, "from": a, "to": b,
            "added": sorted(set(eb) - set(ea)),
            "removed": sorted(set(ea) - set(eb)),
            "changed": [p for p in changed if p in ea and p in eb]}


def revert_last(project, author="architect"):
    db = connect(project)
    h = head(db)
    c = commit_row(db, h) if h else None
    if not c or not c.get("parent_id"):
        db.close()
        return {"ok": False, "error": "no_parent_commit", "head": h}
    target = c["parent_id"]
    tm = entry_map(db, target)
    restored, deleted = [], []
    # restore exact tree: sections + argument/readiness/closeout artifacts
    for path, bh in tm.items():
        dest = restore_target(project, path)
        if dest is None:
            continue
        if path.endswith("/"):
            dest.mkdir(parents=True, exist_ok=True)
            restored.append(str(dest))
            continue
        row = db.execute("select content from blobs where hash=?", (bh,)).fetchone()
        if row is None:
            db.close()
            return {"ok": False, "error": "blob_missing", "path": path, "blob": bh}
        dest.parent.mkdir(parents=True, exist_ok=True)
        dest.write_text(row[0], encoding="utf-8")
        restored.append(str(dest))
    # remove current managed files/dirs that are not in the target tree
    for path, f in managed_files(project):
        if path in tm:
            continue
        dest = restore_target(project, path)
        if dest is None:
            continue
        if path.endswith("/"):
            try:
                dest.rmdir()
                deleted.append(str(dest))
            except OSError:
                pass
        elif f is not None and f.exists():
            f.unlink()
            deleted.append(str(f))
    # Deleting the last *.json from an artifact dir leaves an empty directory.
    # If the target tree has no marker for it, remove the directory as well so
    # the tree stays exact and status does not report a spurious "<prefix>/"
    # marker after revert.
    for dirname, prefix in ARTIFACT_DIRS:
        d = project / dirname
        if not d.is_dir() or any(f.is_file() for f in d.glob("*.json")):
            continue
        if f"{prefix}/" in tm:
            continue
        try:
            d.rmdir()
            deleted.append(str(d))
        except OSError:
            pass
    at = now()
    th = tree_hash(tm)
    cid = commit_id(target, th, author, at, "revert", f"revert to {target}")
    db.execute("insert or replace into commits(id,parent_id,tree_hash,author,at,kind,message) values(?,?,?,?,?,?,?)",
               (cid, target, th, author, at, "revert", f"revert to {target}"))
    for path, bh in tm.items():
        db.execute("insert or replace into tree_entries(commit_id,path,blob_hash) values(?,?,?)", (cid, path, bh))
    db.execute("insert or replace into refs(name,commit_id,updated_at) values('head',?,?)", (cid, at))
    db.commit(); db.close()
    return {"ok": True, "revert_commit": cid, "target": target, "tree_hash": th,
            "restored": restored, "deleted": deleted}


def has_table(db, name):
    return db.execute("select 1 from sqlite_master where type='table' and name=?", (name,)).fetchone() is not None


def probe_status(project):
    db = connect(project)
    out = {"ok": True}
    if has_table(db, "pid_ledger"):
        out["pid_ledger"] = dict(db.execute("select state,count(*) from pid_ledger group by state").fetchall())
        out["pid_ledger_total"] = db.execute("select count(*) from pid_ledger").fetchone()[0]
    else:
        out["pid_ledger"] = {}
    if has_table(db, "pid_events"):
        out["pid_events"] = db.execute("select count(*) from pid_events").fetchone()[0]
    out["head"] = head(db)
    db.close()
    return out


def probe_missing(project):
    db = connect(project)
    if not has_table(db, "pid_ledger"):
        db.close()
        return {"ok": False, "error": "pid_ledger_missing"}
    rows = [dict(zip(("pid", "section", "slot", "evidence_hint"),
                     r)) for r in db.execute(
        "select pid,section,slot,evidence_hint from pid_ledger where state='missing' order by section,slot")]
    db.close()
    return {"ok": True, "count": len(rows), "items": rows}



def _section_key(name):
    import re as _re
    parts = _re.split(r"(\d+)", str(name))
    return tuple(int(x) if x.isdigit() else x for x in parts)


def _write_docx(sections, title, path):
    from docx import Document
    doc = Document()
    doc.add_heading(title, 0)
    for s in sections:
        doc.add_heading(str(s["section"]), level=1)
        for line in s["text"].splitlines():
            st = line.strip()
            if not st:
                continue
            if st.startswith("#"):
                doc.add_heading(st.lstrip("# ").strip(), level=2)
            else:
                doc.add_paragraph(st)
    doc.save(str(path))


def _write_pdf(sections, title, path):
    from reportlab.lib.pagesizes import A4
    from reportlab.lib.styles import getSampleStyleSheet, ParagraphStyle
    from reportlab.lib.units import mm
    from reportlab.pdfbase import pdfmetrics
    from reportlab.pdfbase.cidfonts import UnicodeCIDFont
    from reportlab.platypus import SimpleDocTemplate, Paragraph, Spacer
    from xml.sax.saxutils import escape
    pdfmetrics.registerFont(UnicodeCIDFont("STSong-Light"))
    styles = getSampleStyleSheet()
    normal = ParagraphStyle("cn", parent=styles["Normal"], fontName="STSong-Light", fontSize=10.5, leading=16)
    h1 = ParagraphStyle("h1cn", parent=normal, fontSize=16, leading=22, spaceAfter=8)
    h2 = ParagraphStyle("h2cn", parent=normal, fontSize=13, leading=18, spaceAfter=6)
    doc = SimpleDocTemplate(str(path), pagesize=A4, leftMargin=18*mm, rightMargin=18*mm,
                            topMargin=18*mm, bottomMargin=18*mm, title=title)
    flow = [Paragraph(escape(title), h1), Spacer(1, 6)]
    for s in sections:
        flow.append(Paragraph(escape(str(s["section"])), h2))
        for line in s["text"].splitlines():
            st = line.strip()
            if not st:
                continue
            if st.startswith("#"):
                flow.append(Paragraph(escape(st.lstrip("# ").strip()), h2))
            else:
                flow.append(Paragraph(escape(st), normal))
            flow.append(Spacer(1, 3))
    doc.build(flow)


def artifact_manifest(project):
    """Content hashes of every managed artifact (all ARTIFACT_DIRS).

    Flat map: {"argument/5.3.json": sha256, "pipeline/5.3.json": sha256, ...}
    Returns {} when none of the dirs/files exist (legacy projects).
    """
    out = {}
    for f, path in artifact_files(project):
        out[path] = sha(f.read_text(encoding="utf-8"))
    return out


def build_report(project, out_dir=None, title=None, formats=None):
    """Assemble sections/*.md into Markdown + optional DOCX/PDF + manifest.

    Read-only except build/; validates BODY markers, internal ids, P-id existence.
    Returns a reproducible manifest.
    """
    import re as _re
    db = connect(project)
    known = set()
    has_slots = False
    try:
        has_slots = db.execute(
            "select 1 from sqlite_master where type='table' and name='slots'").fetchone() is not None
        known = {r[0] for r in db.execute(
            "select pid from slots where pid is not null and pid<>''")}
    except sqlite3.Error:
        has_slots = False
    files = section_files(project)
    sections = []
    errors, warnings = [], []
    internal = _re.compile(r"\b(GAP-\d|S-\d+\.\d+-\d+|W-(?:GAP-)?\d+\.\d+-\d+|B-\d+\.\d+-T\d|AP-\d+\.\d+-\d+|C-\d+\.\d+-\d+)\b")
    pid_re = _re.compile(r"〔(P-[0-9a-f]{12})〕")
    for f in sorted(files, key=lambda p: _section_key(p.stem)):
        text = f.read_text(encoding="utf-8")
        m = _re.search(r"<!--\s*BODY:START\s*-->(.*?)<!--\s*BODY:END\s*-->", text, _re.S)
        if not m:
            errors.append(f"{f.name}: missing BODY markers")
            continue
        body = m.group(1).strip("\n")
        pids = sorted(set(pid_re.findall(body)))
        missing = [p for p in pids if known and p not in known]
        if pids and not has_slots:
            errors.append(f"{f.name}: slots table missing; cannot verify P-id")
        if missing:
            errors.append(f"{f.name}: unknown P-id {missing[:3]}")
        ids = internal.findall(body)
        if ids:
            errors.append(f"{f.name}: internal ids {ids[:3]}")
        blanks = len(_re.findall(r"〔待补", body))
        sections.append({"section": f.stem, "file": f.name,
                         "body_sha256": hashlib.sha256(body.encode("utf-8")).hexdigest(),
                         "chars": len(_re.sub(r"\s", "", body)), "pids": len(pids),
                         "blanks": blanks, "text": body})
    if not sections:
        db.close()
        return {"ok": False, "error": "no_sections", "errors": errors}
    out = pathlib.Path(out_dir) if out_dir else project / "build"
    out.mkdir(parents=True, exist_ok=True)
    name = title or project.name
    lines = [f"# {name}", ""]
    for s in sections:
        lines += [f"<!-- section:{s['section']} -->", s["text"].strip(), ""]
    (out / "report.md").write_text("\n".join(lines).rstrip() + "\n", encoding="utf-8")
    outputs = {"markdown": str(out / "report.md")}
    wanted = [x.strip().lower() for x in (formats or "md,docx,pdf").split(",") if x.strip()]
    if "docx" in wanted:
        try:
            _write_docx(sections, name, out / "report.docx")
            outputs["docx"] = str(out / "report.docx")
        except Exception as exc:  # noqa: BLE001
            warnings.append(f"docx build failed: {type(exc).__name__}: {exc}")
    if "pdf" in wanted:
        try:
            _write_pdf(sections, name, out / "report.pdf")
            outputs["pdf"] = str(out / "report.pdf")
        except Exception as exc:  # noqa: BLE001
            warnings.append(f"pdf build failed: {type(exc).__name__}: {exc}")
    artifacts = artifact_manifest(project)
    manifest = {
        "ok": not errors,
        "project": project.name,
        "title": name,
        "built_at": now(),
        "sections": [{k: s[k] for k in ("section", "file", "body_sha256", "chars", "pids", "blanks")}
                     for s in sections],
        "section_count": len(sections),
        "errors": errors,
        "warnings": warnings,
        "outputs": outputs,
        "artifacts": artifacts,
        "artifacts_count": len(artifacts),
        "artifacts_tree_hash": tree_hash(artifacts) if artifacts else "",
        "source": "teams/write/*.md",
    }
    (out / "manifest.json").write_text(json.dumps(manifest, ensure_ascii=False, indent=2), encoding="utf-8")
    db.close()
    return manifest

def _lock_path(project, section):
    d = project / ".locks"
    d.mkdir(parents=True, exist_ok=True)
    return d / (str(section).replace("/", "_") + ".lock")


def claim_section(project, section, owner, ttl=900):
    import os as _os
    import time as _time
    p = _lock_path(project, section)
    try:
        fd = _os.open(str(p), _os.O_CREAT | _os.O_EXCL | _os.O_WRONLY)
    except FileExistsError:
        try:
            old = json.loads(p.read_text(encoding="utf-8"))
        except Exception:
            old = {}
        age = _time.time() - float(old.get("at_epoch") or 0)
        if old.get("owner") != owner and age <= ttl:
            return {"ok": False, "error": "section_locked", "section": section,
                    "owner": old.get("owner"), "age_sec": int(age)}
        p.unlink(missing_ok=True)
        fd = _os.open(str(p), _os.O_CREAT | _os.O_EXCL | _os.O_WRONLY)
    at = _time.time()
    with _os.fdopen(fd, "w", encoding="utf-8") as f:
        json.dump({"section": section, "owner": owner, "pid": _os.getpid(),
                   "at": now(), "at_epoch": at}, f, ensure_ascii=False)
    return {"ok": True, "section": section, "owner": owner, "lock": str(p)}


def release_section(project, section, owner):
    p = _lock_path(project, section)
    if not p.exists():
        return {"ok": True, "section": section, "released": False}
    try:
        old = json.loads(p.read_text(encoding="utf-8"))
    except Exception:
        old = {}
    if old.get("owner") != owner:
        return {"ok": False, "error": "not_lock_owner", "section": section,
                "owner": old.get("owner")}
    p.unlink()
    return {"ok": True, "section": section, "released": True}


def main(argv):
    ap = argparse.ArgumentParser()
    ap.add_argument("project")
    sub = ap.add_subparsers(dest="cmd", required=True)
    s = sub.add_parser("checkpoint"); s.add_argument("--message", default="checkpoint"); s.add_argument("--author", default="architect")
    sub.add_parser("status")
    d = sub.add_parser("diff"); d.add_argument("from_id"); d.add_argument("to_id")
    sub.add_parser("revert-last")
    sub.add_parser("probe-status")
    sub.add_parser("probe-missing")
    b = sub.add_parser("build"); b.add_argument("--out", default=None); b.add_argument("--title", default=None); b.add_argument("--formats", default="md,docx,pdf")
    c = sub.add_parser("claim"); c.add_argument("section"); c.add_argument("--owner", required=True); c.add_argument("--ttl", type=int, default=900)
    r = sub.add_parser("release"); r.add_argument("section"); r.add_argument("--owner", required=True)
    args = ap.parse_args(argv[1:])
    p = project_dir(args.project)
    if args.cmd == "checkpoint":
        out = checkpoint(p, args.message, args.author)
    elif args.cmd == "status":
        out = status(p)
    elif args.cmd == "diff":
        out = diff(p, args.from_id, args.to_id)
    elif args.cmd == "revert-last":
        out = revert_last(p)
    elif args.cmd == "probe-status":
        out = probe_status(p)
    elif args.cmd == "probe-missing":
        out = probe_missing(p)
    elif args.cmd == "build":
        out = build_report(p, args.out, args.title, args.formats)
    elif args.cmd == "claim":
        out = claim_section(p, args.section, args.owner, args.ttl)
    elif args.cmd == "release":
        out = release_section(p, args.section, args.owner)
    else:
        out = {"ok": False, "error": "unknown"}
    print(json.dumps(out, ensure_ascii=False, indent=2))
    if args.cmd == "build" and not out.get("ok"):
        # Content validation errors stay in manifest.ok/errors.
        # New-style projects (any artifact dir exists) get rc=0 when the
        # report/manifest was produced: a legacy GAP section must not look
        # like a crashed build. Projects without artifact dirs keep the old
        # contract: content errors -> rc=1.
        artifacts_enabled = any((p / d).is_dir() for d, _ in ARTIFACT_DIRS)
        if artifacts_enabled:
            return 0 if (out.get("outputs") or {}).get("markdown") else 1
        return 1
    return 0 if out.get("ok") else 1


if __name__ == "__main__":
    sys.exit(main(sys.argv))
