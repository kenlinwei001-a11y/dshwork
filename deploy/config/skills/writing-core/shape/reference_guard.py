#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Guard against case-fact leakage when using reference reports.

A reference may inform style and structure; it must not donate numbers,
proper names or long copied passages.  This is a post-generation gate.
"""
from __future__ import annotations

import argparse
import json
import pathlib
import re
import sys

NUM_RE = re.compile(r"\d+(?:\.\d+)?")


def extract_numbers(text):
    return set(NUM_RE.findall(text or ""))


def collect_allowed(facts):
    """Facts may be a dict of values or {'numbers': [...], 'terms': [...]}"""
    nums, terms = set(), set()
    if isinstance(facts, dict):
        if "numbers" in facts:
            nums |= {str(x) for x in facts.get("numbers") or []}
        if "terms" in facts:
            terms |= {str(x) for x in facts.get("terms") or []}
        for v in facts.values():
            if isinstance(v, (str, int, float)):
                nums |= extract_numbers(str(v))
    elif isinstance(facts, list):
        for v in facts:
            nums |= extract_numbers(str(v))
    return nums, terms


def longest_common_substring(a, b):
    a = a or ""
    b = b or ""
    if not a or not b:
        return ""
    # Dynamic programming on characters; chunks are short enough.
    prev = [0] * (len(b) + 1)
    best_len = 0
    best_end = 0
    for i, ca in enumerate(a, 1):
        cur = [0] * (len(b) + 1)
        for j, cb in enumerate(b, 1):
            if ca == cb:
                cur[j] = prev[j - 1] + 1
                if cur[j] > best_len:
                    best_len = cur[j]
                    best_end = i
        prev = cur
    return a[best_end - best_len:best_end]


def check(text, references, facts=None, forbidden_terms=None,
          min_copy=30):
    facts = facts or {}
    allowed_nums, allowed_terms = collect_allowed(facts)
    forbidden = set(forbidden_terms or [])
    ref_text = "\n".join((r.get("text") or "") for r in references)
    ref_nums = extract_numbers(ref_text)
    findings = []

    for num in extract_numbers(text):
        if num in ref_nums and num not in allowed_nums:
            findings.append({"code": "E_REFERENCE_NUMBER", "severity": "blocker",
                             "value": num,
                             "message": "数字只出现在参考报告中，未在项目事实中授权"})
    for term in forbidden:
        if term and term in (text or ""):
            findings.append({"code": "E_REFERENCE_TERM", "severity": "blocker",
                             "value": term,
                             "message": "参考报告的专名/禁词进入正文"})
    common = longest_common_substring(text or "", ref_text)
    if len(common) >= int(min_copy):
        findings.append({"code": "E_REFERENCE_COPY", "severity": "blocker",
                         "value": common[:80],
                         "length": len(common),
                         "message": "与参考报告存在长段逐字重合"})
    return {"ok": not any(f["severity"] == "blocker" for f in findings),
            "findings": findings}


def main(argv=None):
    parser = argparse.ArgumentParser()
    parser.add_argument("--text", required=True)
    parser.add_argument("--chunks",
                        help="reference_chunks.jsonl or a JSON list")
    parser.add_argument("--address", help="reference pack directory/manifest")
    parser.add_argument("--section", help="section id when using --address")
    parser.add_argument("--facts")
    parser.add_argument("--forbidden")
    parser.add_argument("--min-copy", type=int, default=30)
    args = parser.parse_args(argv)
    text = pathlib.Path(args.text).read_text(encoding="utf-8")
    if args.address:
        if not args.section:
            print(json.dumps({"ok": False, "error": "--section is required with --address"},
                             ensure_ascii=False))
            return 2
        sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))
        import reference_pack
        pack = reference_pack.section(args.address, args.section)
        refs = [{"text": s.get("text") or ""} for s in (pack.get("snippets") or [])]
    elif args.chunks:
        p = pathlib.Path(args.chunks)
        if p.suffix == ".jsonl":
            refs = [json.loads(x) for x in p.read_text(encoding="utf-8").splitlines()
                    if x.strip()]
        else:
            refs = json.loads(p.read_text(encoding="utf-8"))
    else:
        print(json.dumps({"ok": False, "error": "provide --chunks or --address"},
                         ensure_ascii=False))
        return 2
    facts = {}
    if args.facts:
        facts = json.loads(pathlib.Path(args.facts).read_text(encoding="utf-8"))
    forbidden = args.forbidden.split(",") if args.forbidden else []
    res = check(text, refs, facts, forbidden, args.min_copy)
    print(json.dumps(res, ensure_ascii=False, indent=2))
    return 0 if res["ok"] else 1


if __name__ == "__main__":
    sys.exit(main())
