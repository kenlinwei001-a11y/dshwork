#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Two-stage historical-report retrieval.

Stage 1: chapter index by chapter/section name.
Stage 2: subsection index by subsection name within the selected chapter.

The production backend may implement vector search; this client speaks a small
HTTP contract.  A local JSON/JSONL index is supported as a deterministic
fallback and for tests.

HTTP contract:
  POST {base}/search/chapter
    {"query": "...", "report_ids": [...], "top_k": 3}
  POST {base}/search/subsection
    {"chapter_id": "...", "query": "...", "report_ids": [...], "top_k": 3}
"""
from __future__ import annotations

import argparse
import json
import math
import pathlib
import re
import sys
import urllib.parse
import urllib.request
from collections import Counter

ROOT = pathlib.Path(__file__).resolve().parent
DEFAULT = ROOT / "reference_index.json"


def tokens(text: str) -> list:
    out = []
    for run in re.findall(r"[一-鿿]+|[a-z0-9]+", (text or "").lower()):
        if re.match(r"[一-鿿]", run):
            out.extend(list(run))
            out.extend(run[i:i + 2] for i in range(len(run) - 1))
        else:
            out.append(run)
    return out


def bm25(query: str, docs: list) -> list:
    if not docs:
        return []
    q = tokens(query)
    doc_tokens = [tokens(d) for d in docs]
    avg = sum(len(d) for d in doc_tokens) / max(1, len(doc_tokens))
    df = Counter()
    for d in doc_tokens:
        for t in set(d):
            df[t] += 1
    n = len(docs)
    k1, b = 1.5, 0.75
    scores = []
    for i, d in enumerate(doc_tokens):
        tf = Counter(d)
        score = 0.0
        for t in q:
            if t not in tf:
                continue
            idf = math.log(1 + (n - df[t] + 0.5) / (df[t] + 0.5))
            score += idf * (tf[t] * (k1 + 1) /
                            (tf[t] + k1 * (1 - b + b * len(d) / max(1, avg))))
        scores.append((score, i))
    scores.sort(reverse=True)
    return scores


def _load_local(address):
    p = pathlib.Path(address).expanduser()
    if p.is_dir():
        p = p / "reference_index.json"
    if not p.is_file():
        raise RuntimeError("reference index not found: %s" % p)
    if p.suffix == ".jsonl":
        chunks = [json.loads(x) for x in p.read_text(encoding="utf-8").splitlines()
                  if x.strip()]
        chapters = {}
        for c in chunks:
            path = c.get("heading_path") or []
            chapter_title = c.get("chapter_title") or (path[0] if path else "")
            section_title = c.get("section_title") or (path[1] if len(path) > 1 else chapter_title)
            sub = c.get("subsection_title") or (path[-1] if path else "")
            key = c.get("canonical_section") or section_title
            ch = chapters.setdefault(key, {"chapter_id": key, "titles": [chapter_title, section_title],
                                           "canonical_section": c.get("canonical_section"),
                                           "subsections": {}})
            ss = ch["subsections"].setdefault(sub or section_title,
                                              {"subsection_id": sub or section_title,
                                               "titles": [sub or section_title],
                                               "chunks": []})
            ss["chunks"].append({"chunk_id": c.get("chunk_id"), "text": c.get("text") or "",
                                 "heading_path": path, "report_id": c.get("report_id"),
                                 "score": 0.0})
        return {"chapters": list(chapters.values()), "_path": str(p)}
    data = json.loads(p.read_text(encoding="utf-8"))
    data["_path"] = str(p)
    return data


def _chapter_score(query, chapters):
    docs = [" ".join(c.get("titles") or [c.get("title") or c.get("chapter_id", "")])
            for c in chapters]
    ranked = bm25(query, docs)
    out = []
    for score, idx in ranked:
        c = dict(chapters[idx])
        c["score"] = round(score, 4)
        out.append(c)
    return out


def _subsection_score(query, subsections, top_k):
    docs = [" ".join(s.get("titles") or [s.get("title") or s.get("subsection_id", "")])
            + " " + " ".join((ch.get("text") or "")[:500] for ch in (s.get("chunks") or []))
            for s in subsections]
    ranked = bm25(query, docs)
    out = []
    for score, idx in ranked[:top_k]:
        if score <= 0:
            continue
        s = dict(subsections[idx])
        s["score"] = round(score, 4)
        for ch in s.get("chunks") or []:
            ch = dict(ch)
            ch["score"] = s["score"]
            out.append(ch)
    return out[:top_k]


def _post(url, payload):
    req = urllib.request.Request(
        url, data=json.dumps(payload, ensure_ascii=False).encode("utf-8"),
        headers={"content-type": "application/json", "user-agent": "workdsh-reference-search/1.0"},
        method="POST")
    with urllib.request.urlopen(req, timeout=20) as resp:
        return json.loads(resp.read().decode("utf-8"))


def _remote_search(address, chapter, subsection, report_ids, top_k, chapter_top_k):
    base = address.rstrip("/")
    ch = _post(base + "/search/chapter", {
        "query": chapter, "report_ids": report_ids, "top_k": chapter_top_k})
    chapters = ch.get("chapters") or []
    if not chapters:
        return {"ok": True, "stage1": [], "stage2": [], "results": []}
    best = chapters[0]
    if not subsection:
        return {"ok": True, "stage1": chapters, "stage2": [], "results": []}
    ss = _post(base + "/search/subsection", {
        "chapter_id": best.get("chapter_id"),
        "query": subsection,
        "report_ids": report_ids,
        "top_k": top_k})
    return {"ok": True, "stage1": chapters, "stage2": ss.get("subsections") or [],
            "results": ss.get("subsections") or []}


def search(address, chapter, subsection="", report_ids=None, top_k=3,
           chapter_top_k=3):
    if str(address).startswith(("http://", "https://")):
        return _remote_search(address, chapter, subsection, report_ids or [],
                              top_k, chapter_top_k)
    data = _load_local(address)
    chapters = _chapter_score(chapter, data.get("chapters") or [])
    if not chapters:
        return {"ok": True, "stage1": [], "stage2": [], "results": []}
    best = chapters[0]
    if not subsection:
        return {"ok": True, "stage1": chapters[:chapter_top_k], "stage2": [], "results": []}
    subs = _subsection_score(subsection, best.get("subsections") or [], top_k)
    # Remove bulky chunk text from stage1 for readability.
    stage1 = [{k: v for k, v in c.items() if k != "subsections"}
              for c in chapters[:chapter_top_k]]
    return {"ok": True, "stage1": stage1, "stage2": subs, "results": subs}


def main(argv=None):
    p = argparse.ArgumentParser()
    sub = p.add_subparsers(dest="cmd", required=True)
    s = sub.add_parser("search")
    s.add_argument("--address", required=True,
                   help="HTTP base URL, reference_index.json, or reference_chunks.jsonl")
    s.add_argument("--chapter", required=True, help="chapter/section name")
    s.add_argument("--subsection", default="", help="subsection name")
    s.add_argument("--report-ids", default="")
    s.add_argument("--top-k", type=int, default=3)
    s.add_argument("--chapter-top-k", type=int, default=3)
    args = p.parse_args(argv)
    ids = [x.strip() for x in args.report_ids.split(",") if x.strip()] if args.report_ids else []
    try:
        out = search(args.address, args.chapter, args.subsection, ids,
                     args.top_k, args.chapter_top_k)
    except Exception as exc:
        print(json.dumps({"ok": False, "error": str(exc)}, ensure_ascii=False))
        return 1
    print(json.dumps(out, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    sys.exit(main())
