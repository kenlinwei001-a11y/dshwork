#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""审核前置机检（可机械判的部分，不依赖任何人）。
只出证据与候选 blocker，不做最终判定——判定属审核专家。
用法：python3 gen/audit_precheck.py <节> [项目] [--no-write] [--out <path>]

项目可写裸名 `loop-将台乡`，也可写 `可研项目/loop-将台乡` 或绝对路径；
--no-write 用于只读演练；--out 指定输出路径。
"""
import json, os, pathlib, re, sqlite3, sys

from check_helpers import (
    conflict_hit,
    conflict_tokens,
    gate_severity,
    silent_fill_numbers,
)

ROOT = pathlib.Path(__file__).resolve().parent.parent
_raw = [a for a in sys.argv[1:] if not a.startswith("--")]
_out_override = None
if "--out" in sys.argv:
    _i = sys.argv.index("--out")
    if _i + 1 < len(sys.argv):
        _out_override = sys.argv[_i + 1]
        _raw = [a for a in _raw if a != _out_override]
NO_WRITE = "--no-write" in sys.argv
if not _raw:
    print("用法：python3 gen/audit_precheck.py <节> [项目] [--no-write] [--out <path>]")
    raise SystemExit(2)
sec = _raw[0]
proj_arg = _raw[1] if len(_raw) > 1 else "loop-将台乡"
# Accept both a project name and 可研项目/<name> / absolute path.
proj = pathlib.Path(proj_arg).name if any(sep in proj_arg for sep in ("/", "\\")) else proj_arg
W = ROOT / "可研项目" / proj / "teams" / "write" / f"{sec}.md"
db = sqlite3.connect(ROOT / "可研项目" / proj / "报告上下文.db")

def _shape_root():
    """Locate the shape package in project, env, or sibling expert-runtime."""
    env = os.environ.get("SHAPE_PKG_ROOT")
    if env:
        p = pathlib.Path(env)
        if (p / "mcp").is_dir():
            return p
        if (p / "形包" / "mcp").is_dir():
            return p / "形包"
    for p in (ROOT / "形包", ROOT / "expert-runtime" / "形包",
              ROOT.parent.parent / "expert-runtime" / "形包"):
        if (p / "mcp").is_dir():
            return p
    return ROOT / "形包"

VERSION = "2026-12-07.1"

def _conflict_check(db, body):
    """值命中法：不依赖 pid。
    对全库每个 conflict 槽取候选值 token，统计正文命中数：
      >=2 → 已并列，不报；==1 → 只写一侧(major)；==0 → 未提及，不报

    Tokens prefer value+unit (2年/5年/840m³/30%), so short values are not
    discarded by a length filter; unit-less numbers still need >=3 digits.
    """
    import json as _j
    res = []
    for sec, slot, cand in db.execute("select section, slot, candidates from slots where status='conflict'"):
        try:
            cs = _j.loads(cand) if cand else []
        except Exception:
            cs = []
        toks = conflict_tokens(cs)
        # 定性冲突（候选中无数值 token）不交机检：语义匹配误报率高，交审核判
        if len(toks) < 2:
            continue
        hit = sum(1 for t in toks if conflict_hit(t, body))
        if 0 < hit < 2:
            res.append((f"{sec} {slot}", hit, len(toks)))
    return res
txt = W.read_text(encoding="utf-8") if W.exists() else ""
body = re.sub(r"〔[^〕]*〕", "", txt)
mats = " ".join(r[0] for r in db.execute("select text from materials"))
std = ""
for d in (ROOT/"基准/标准原文", ROOT/"基准/政策原文"):
    if d.exists():
        std += " ".join(f.read_text(encoding="utf-8", errors="ignore") for f in d.glob("*.txt"))
SRC = mats + " " + std
out = {"section": sec, "checker_version": VERSION, "findings": []}


def add(check, level, detail, where=""):
    out["findings"].append({"check": check, "level": level, "detail": detail, "where": where})

# R1 形态：段落数/表格数
paras = [l for l in txt.splitlines() if l.strip() and not l.lstrip().startswith(("#", "|", "<!--"))]
tbl_rows = [l for l in txt.splitlines() if l.strip().startswith("|") and not re.match(r"^\|[\s\-:|]+\|$", l.strip())]
out["paras"] = len(paras); out["table_rows"] = len(tbl_rows)

# P4 静默填充：正文数字既不在材料/原文，也没有 P-id/文号/材料定位
# silent_fill_numbers: section refs are removed by span (not by an accidental
# SRC hit); CITE covers GB/T, GB, JGJ, CJJ, DB11/T, 建标, tables/figures and
# doc numbers.
for v, seg in silent_fill_numbers(paras, SRC):
    add("P4静默填充", "candidate-blocker", f"数字 {v} 无出处", seg[:50])

# R5 冲突披露：库内 conflict 槽位，本节是否提到"不裁决"
# 值命中法（不依赖 pid；两侧都在则不报）
import json as _json0
for _desc, _hit, _tot in _conflict_check(db, body):
    lvl = "candidate-blocker" if _hit == 0 else "major"
    add("R5冲突披露", lvl, f"{_desc}：候选 {_tot} 个，正文出现 {_hit} 个（未并列）")
own = [r[0] for r in db.execute("select slot from slots where section=? and status='conflict'", (sec,))]
out["conflict_slots_own"] = own
out["conflict_refs"] = [d for d, h, t in _conflict_check(db, body)]

# R6 空话
for w in ("符合相关规范", "详见相关章节", "具有十分重要的意义", "取得显著成效"):
    if w in body:
        add("R6空话", "minor", f"出现空话：{w}")

# BODY 标记
if "<!-- BODY:START -->" not in txt or "<!-- BODY:END -->" not in txt:
    add("R1形态", "major", "缺 BODY:START/END 标记")

# 待补是否整节（已登记 blanks 的缺料型留白不计入“整节待补”）
marks = len(re.findall(r"〔待补", txt))
try:
    registered = db.execute(
        "select count(*) from blanks where section=? and status='open'", (sec,)
    ).fetchone()[0]
except Exception:
    registered = 0
unregistered = max(0, marks - registered)
if paras and unregistered >= len(paras):
    add("P4静默填充", "major",
        f"待补 {marks} 处 ≥ 正文段 {len(paras)}，其中 {unregistered} 处未在 blanks 登记，疑整节待补")

out["registry_version"] = "unavailable"
try:
    import yaml as _y2, sys as _s2
    _s2.path.insert(0, str(_shape_root() / "mcp"))
    import _gates as _g2
    _reg2 = _y2.safe_load((_shape_root() / "判据注册表.yaml").read_text(encoding="utf-8")) or {}
    _known2 = {r[0] for r in db.execute("select pid from slots where pid is not null")}
    out["registry_version"] = _reg2.get("version", "?")
    for _g in _reg2.get("gates") or []:
        if _g.get("mount") != "submit":
            continue
        # G-L2-PREFLIGHT is a submit-time workflow state gate; audit_precheck has
        # no section_preflight/submitted_sha256 context, so skip it here.
        if _g.get("id") in ("G-L2-PREFLIGHT", "G-PROBE-CONSULT",
                           "G-PROBE-CHECKPOINT"):
            continue
        _fn2 = getattr(_g2, str(_g.get("impl", "")).split(".")[-1], None)
        if not _fn2:
            continue
        _b, _p = _fn2(txt, {"known_pids": _known2})
        if _b:
            add("提交门禁 " + _g["id"], gate_severity(_g.get("level"), candidate_label="candidate-blocker"),
                str({k: v for k, v in _p.items()})[:140])
except Exception:
    out["registry_version"] = "unavailable"

# Single write after every finding (including registry gates) is collected.
# The old code wrote before the gate loop, so _audit/<sec>.json silently
# dropped every gate finding.  --no-write keeps read-only drills truly read-only;
# --out redirects the artifact without touching the baseline path.
if not NO_WRITE:
    if _out_override:
        target = pathlib.Path(_out_override)
    else:
        d = ROOT/"可研项目"/proj/"_audit"
        d.mkdir(parents=True, exist_ok=True)
        target = d / f"{sec}.json"
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(json.dumps(out, ensure_ascii=False, indent=1), encoding="utf-8")
print(f"[checker {VERSION} | registry {out.get('registry_version','?')}] {sec}: 段 {out['paras']}｜表行 {out['table_rows']}｜候选问题 {len(out['findings'])}")
for f in out["findings"][:8]:
    print(f"  [{f['level']}] {f['check']}: {f['detail']}")
