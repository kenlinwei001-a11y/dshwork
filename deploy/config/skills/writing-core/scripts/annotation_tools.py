#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Move internal notes out of report prose and into annotations.

Why: the report body should read as a report.  Conflict disclosures, gaps,
limitations and evidence markers are internal notes; in Word they belong in
comments (批注), not in body paragraphs.

Commands:
  extract --input section.md --section 5.2.2 --out-body clean.md \
          --out-annotations annotations.json [--dry-run]
  apply   --project P --section 5.2.2 [--no-backup]

The extractor is conservative: it removes whole note paragraphs and trailing
note sentences, keeps the substantive sentences, and anchors each annotation
to a surviving sentence (or the nearest heading).
"""
from __future__ import annotations

import argparse
import hashlib
import json
import pathlib
import re
import sys
from datetime import datetime

BODY_START = "<!-- BODY:START -->"
BODY_END = "<!-- BODY:END -->"

STARTERS = (
    "需说明的是", "需说明", "说明：", "注：", "上述为", "本节不",
    "原报告未给出", "消防车道的宽度", "须按现行规范核算后确定",
)

STRONG_MARKERS = (
    "本节不裁决", "本节不作", "本节不", "不裁决", "两种口径并列", "两侧并列", "并列、本节",
    "不形成定论", "本节不据此", "原报告未给出", "本节不给出",
    "本节不列", "本节不给", "相关设计在", "上述为拟定原则",
    "待总图深化", "待专业深化", "待初步设计", "待消防设计审查",
    "待统计", "待补", "待确认", "具体以",
)

WEAK_MARKERS = ("并列", "相差", "差值", "不闭合", "须复核", "待定")


def sha(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def split_sentences(paragraph: str) -> list:
    """Split on Chinese sentence enders, keeping the delimiter."""
    parts = re.findall(r"[^。！？；]+[。！？；]?", paragraph)
    return [p for p in parts if p.strip()]


def is_note_sentence(sentence: str) -> bool:
    s = sentence.strip()
    if not s:
        return False
    if s.startswith(STARTERS):
        return True
    if "待确认" in s:
        return True
    score = sum(1 for m in STRONG_MARKERS if m in s)
    score += sum(1 for m in WEAK_MARKERS if m in s)
    return score >= 2 or (score >= 1 and ("本节" in s or "原报告" in s))


def note_type(text: str) -> str:
    if any(k in text for k in ("不裁决", "两种口径", "两侧并列", "并列",
                                "相差", "差值", "不闭合")):
        return "conflict"
    if any(k in text for k in ("待补", "待确认", "原报告未给出", "未给出",
                                "待统计", "待定")):
        return "gap"
    if any(k in text for k in ("本节不列", "本节不给")):
        return "scope"
    if any(k in text for k in ("待专业深化", "待总图深化", "待消防设计审查",
                                "待初步设计", "不形成定论", "具体以",
                                "须按现行规范", "相关设计在", "本节不据此")):
        return "limitation"
    return "note"


def keywords(text: str) -> list:
    vocab = ["机动车", "消防车道", "景观", "管线", "绿化", "植物",
             "建筑密度", "绿地率", "容积率", "用水", "排水", "隔油池",
             "耐火", "抗震", "结构", "电气", "暖通", "停车", "出入口"]
    return [v for v in vocab if v in text]


def choose_anchor(comment: str, candidates: list) -> str:
    keys = keywords(comment)
    for para in reversed(candidates):
        for sent in split_sentences(para):
            if keys and any(k in sent for k in keys):
                return sent.strip()
    if candidates:
        sents = split_sentences(candidates[-1])
        if sents:
            return sents[-1].strip()
    return ""


def _clean_kept(parts: list) -> str:
    text = "".join(parts).strip()
    text = re.sub(r"[；，：]+$", "。", text)
    return text


def _is_special_block(block: str) -> bool:
    s = block.lstrip()
    return (s.startswith("#") or s.startswith("|") or
            s.startswith("<!--") or s.startswith("【图件待补") or
            s.startswith("资料来源：") or s.startswith("图内必须表达：") or
            s.startswith("禁止事项："))


def extract(body_text: str, section: str = "") -> tuple:
    """Return (clean_body, annotations)."""
    # Keep a heading immediately after the BODY marker as its own block.
    body_text = body_text.replace(BODY_START + "\n", BODY_START + "\n\n")
    body_text = body_text.replace("\n" + BODY_END, "\n\n" + BODY_END)
    annotations = []
    clean_blocks = []
    body_paragraphs = []
    current_heading = ""

    raw_blocks = re.split(r"\n\s*\n", body_text.strip("\n"))
    for block in raw_blocks:
        block = block.strip("\n")
        if not block.strip():
            continue
        if block.strip() == BODY_START or block.strip() == BODY_END:
            clean_blocks.append(block)
            continue
        if block.lstrip().startswith("#"):
            current_heading = block.lstrip("# ").strip()
            clean_blocks.append(block)
            body_paragraphs.append(block)
            continue
        if block.lstrip().startswith("【图件待补"):
            ann = {
                "annotation_id": f"AN-{section}-{len(annotations)+1:03d}",
                "type": "figure",
                "anchor_quote": current_heading,
                "anchor_kind": "heading",
                "comment": block.strip(),
                "author": "编写组",
                "initials": "BZ",
                "severity": "info",
            }
            annotations.append(ann)
            continue
        if block.lstrip().startswith("资料来源：") or \
                block.lstrip().startswith("图内必须表达：") or \
                block.lstrip().startswith("禁止事项："):
            # These lines belong to the preceding figure note; append.
            if annotations and annotations[-1]["type"] == "figure":
                annotations[-1]["comment"] += "\n" + block.strip()
            continue
        if block.lstrip().startswith("|"):
            clean_blocks.append(block)
            body_paragraphs.append(block)
            continue
        if block.lstrip().startswith("<!--"):
            continue

        sentences = split_sentences(block)
        notes = [s for s in sentences if is_note_sentence(s)]
        keep = [s for s in sentences if not is_note_sentence(s)]
        if not notes:
            clean_blocks.append(block)
            body_paragraphs.append(block)
            continue
        note_text = "".join(notes).strip()
        # Anchor: surviving sentence first, else nearest previous body paragraph.
        kept_text = _clean_kept(keep) if keep else ""
        if keep:
            anchor = kept_text
            if len(anchor) > 120:
                # use the sentence mentioning a keyword from the comment
                anchor = choose_anchor(note_text, [kept_text]) or anchor
        else:
            anchor = choose_anchor(note_text, body_paragraphs)
        if kept_text:
            clean_blocks.append(kept_text)
        annotations.append({
            "annotation_id": f"AN-{section}-{len(annotations)+1:03d}",
            "type": note_type(note_text),
            "anchor_quote": anchor,
            "anchor_kind": "sentence" if anchor else "heading",
            "comment": note_text,
            "author": "编写组",
            "initials": "BZ",
            "severity": "info",
        })
        if kept_text:
            body_paragraphs.append(kept_text)

    clean_body = "\n\n".join(clean_blocks).strip() + "\n"
    return clean_body, {
        "schema_version": "1.0",
        "section": section,
        "generated_at": datetime.now().astimezone().isoformat(timespec="seconds"),
        "source_body_sha256": sha(body_text),
        "clean_body_sha256": sha(clean_body),
        "annotations": annotations,
    }


def write_outputs(clean_body, data, out_body, out_annotations):
    out_body = pathlib.Path(out_body)
    out_annotations = pathlib.Path(out_annotations)
    out_body.parent.mkdir(parents=True, exist_ok=True)
    out_annotations.parent.mkdir(parents=True, exist_ok=True)
    out_body.write_text(clean_body, encoding="utf-8")
    out_annotations.write_text(json.dumps(data, ensure_ascii=False, indent=2) + "\n",
                               encoding="utf-8")


def apply_project(project, section, backup=True):
    project = pathlib.Path(project).resolve()
    body_path = project / "teams" / "write" / f"{section}.md"
    if not body_path.is_file():
        raise SystemExit("body not found: %s" % body_path)
    body = body_path.read_text(encoding="utf-8")
    clean, data = extract(body, section)
    ann_path = project / "_annotations" / f"{section}.json"
    if backup:
        bak = body_path.with_suffix(body_path.suffix + ".bak." +
                                    datetime.now().strftime("%Y%m%d%H%M%S"))
        bak.write_text(body, encoding="utf-8")
    body_path.write_text(clean, encoding="utf-8")
    ann_path.parent.mkdir(parents=True, exist_ok=True)
    ann_path.write_text(json.dumps(data, ensure_ascii=False, indent=2) + "\n",
                        encoding="utf-8")
    return {"ok": True, "body": str(body_path), "annotations": str(ann_path),
            "removed": len(data["annotations"]),
            "clean_chars": len(clean)}


def main(argv=None):
    parser = argparse.ArgumentParser()
    sub = parser.add_subparsers(dest="cmd", required=True)
    p = sub.add_parser("extract")
    p.add_argument("--input", required=True)
    p.add_argument("--section", default="")
    p.add_argument("--out-body", required=True)
    p.add_argument("--out-annotations", required=True)
    p = sub.add_parser("apply")
    p.add_argument("--project", required=True)
    p.add_argument("--section", required=True)
    p.add_argument("--no-backup", action="store_true")
    args = parser.parse_args(argv)

    if args.cmd == "extract":
        text = pathlib.Path(args.input).read_text(encoding="utf-8")
        clean, data = extract(text, args.section or pathlib.Path(args.input).stem)
        write_outputs(clean, data, args.out_body, args.out_annotations)
        print(json.dumps({"ok": True, "annotations": len(data["annotations"]),
                          "out_body": args.out_body,
                          "out_annotations": args.out_annotations},
                         ensure_ascii=False, indent=2))
        return 0
    if args.cmd == "apply":
        out = apply_project(args.project, args.section,
                            backup=not args.no_backup)
        print(json.dumps(out, ensure_ascii=False, indent=2))
        return 0
    return 2


if __name__ == "__main__":
    sys.exit(main())
