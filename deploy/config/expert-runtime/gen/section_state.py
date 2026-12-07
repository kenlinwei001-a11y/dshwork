#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""按节快照 / human-owned / 影响面分级的 CLI 入口。

用法：
  python3 gen/section_state.py status <项目id> <节号>
  python3 gen/section_state.py detect <项目id> <节号>
  python3 gen/section_state.py approve <项目id> <节号> <reviewer> [note]
  python3 gen/section_state.py human-edit <项目id> <节号> <文本文件>
  python3 gen/section_state.py propose <项目id> <节号> <文本文件>
  python3 gen/section_state.py accept <项目id> <节号> <patch.json>
      [--accept h1,h2] [--reviewer X] [--note N] [--rewrite-human-owned]
  python3 gen/section_state.py submit <项目id> <节号> <文本文件>
      [--actor ai] [--chapter 4] [--base-sha X] [--rewrite-human-owned]
  python3 gen/section_state.py list-human-owned <项目id> [节号]
  python3 gen/section_state.py migrate [项目id]
"""
import argparse
import json
import os
import pathlib
import sys

ROOT = pathlib.Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "形包" / "mcp"))
# 本 CLI 是 DB 快照入口；默认 YAML 合同仍由 shape_server/human_edit 保持。
os.environ.setdefault("WORKDSH_HUMAN_OWNED_MODE", "db")
import shape_server as s  # noqa: E402
import _core as core  # noqa: E402


def _print(obj):
    print(json.dumps(obj, ensure_ascii=False, indent=2))
    return 0 if obj.get("ok") else 1


def main():
    ap = argparse.ArgumentParser(description="按节快照 / human-owned / 影响面分级")
    sub = ap.add_subparsers(dest="cmd", required=True)

    p = sub.add_parser("status"); p.add_argument("project"); p.add_argument("section")
    p = sub.add_parser("detect"); p.add_argument("project"); p.add_argument("section")
    p = sub.add_parser("approve"); p.add_argument("project"); p.add_argument("section")
    p.add_argument("reviewer"); p.add_argument("note", nargs="?", default="")
    p = sub.add_parser("human-edit"); p.add_argument("project"); p.add_argument("section")
    p.add_argument("file")
    p = sub.add_parser("propose"); p.add_argument("project"); p.add_argument("section")
    p.add_argument("file")
    p = sub.add_parser("accept"); p.add_argument("project"); p.add_argument("section")
    p.add_argument("patch")
    p.add_argument("--accept", default="")
    p.add_argument("--reviewer", default=None)
    p.add_argument("--note", default="")
    p.add_argument("--rewrite-human-owned", action="store_true")
    p.add_argument("--base-sha", default=None)
    p = sub.add_parser("submit"); p.add_argument("project"); p.add_argument("section")
    p.add_argument("file")
    p.add_argument("--actor", default="ai")
    p.add_argument("--chapter", default=None)
    p.add_argument("--base-sha", default=None)
    p.add_argument("--rewrite-human-owned", action="store_true")
    p = sub.add_parser("list-human-owned"); p.add_argument("project")
    p.add_argument("section", nargs="?", default=None)
    p = sub.add_parser("migrate"); p.add_argument("project", nargs="?",
                                                  default="loop-将台乡")

    a = ap.parse_args()
    if a.cmd == "status":
        return _print(s.section_status(a.project, a.section))
    if a.cmd == "detect":
        return _print(s.detect_human_edit(a.project, a.section))
    if a.cmd == "approve":
        return _print(s.approve_section(a.project, a.section, a.reviewer, a.note))
    if a.cmd == "human-edit":
        text = pathlib.Path(a.file).read_text(encoding="utf-8")
        return _print(s.submit_human_edit(a.project, a.section, text=text))
    if a.cmd == "propose":
        text = pathlib.Path(a.file).read_text(encoding="utf-8")
        return _print(s.propose_patch(a.project, a.section, text=text))
    if a.cmd == "accept":
        patch = json.loads(pathlib.Path(a.patch).read_text(encoding="utf-8"))
        hunks = patch.get("hunks") if isinstance(patch, dict) else patch
        accept = [x.strip() for x in a.accept.split(",") if x.strip()] or None
        return _print(s.accept_patch(
            a.project, a.section, hunks, accept, reviewer=a.reviewer,
            note=a.note, rewrite_human_owned=a.rewrite_human_owned,
            base_sha256=a.base_sha))
    if a.cmd == "submit":
        text = pathlib.Path(a.file).read_text(encoding="utf-8")
        return _print(s.submit_draft(
            a.project, a.section, text, chapter=a.chapter, actor=a.actor,
            base_sha256=a.base_sha,
            rewrite_human_owned=a.rewrite_human_owned))
    if a.cmd == "list-human-owned":
        return _print(s.list_human_owned(a.project, a.section))
    if a.cmd == "migrate":
        import migrate_section_state
        return _print(migrate_section_state.migrate(a.project))
    return 2


if __name__ == "__main__":
    sys.exit(main())
