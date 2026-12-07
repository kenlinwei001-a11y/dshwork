#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""写作侧自查（只出 findings，不出 verdict）。运动员交稿前必须跑，产物落 _selfcheck/<节>.json。
用法：python3 gen/self_check.py <节> [项目]
"""
import json, os, pathlib, re, sqlite3, sys, yaml

from check_helpers import conflict_hit_count, gate_severity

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

ROOT = pathlib.Path(__file__).resolve().parent.parent
sec = sys.argv[1]
proj_arg = sys.argv[2] if len(sys.argv) > 2 else "loop-将台乡"
# Accept both a project name and 可研项目/<name> / absolute path.
proj = pathlib.Path(proj_arg).name if any(sep in proj_arg for sep in ("/", "\\")) else proj_arg
W = ROOT / "可研项目" / proj / "teams" / "write" / f"{sec}.md"
db = sqlite3.connect(ROOT / "可研项目" / proj / "报告上下文.db")
txt = W.read_text(encoding="utf-8") if W.exists() else ""
body = re.sub(r"〔[^〕]*〕", "", txt)
f = []

# C1 法定覆盖项（按 304 原文，关键字命中）
LEGAL = {
 "1.1": ["绩效目标", "建设工期", "投资规模", "资金来源", "技术经济指标"],
 "2.3": ["战略", "政策", "经济社会发展", "履职", "时机"],
 "8.3": ["地质灾害", "防洪", "水土流失", "土地复垦", "生物多样性", "敏感区"],
 "10.1": ["建设必要性", "要素保障", "工程可行", "运营有效", "财务合理", "影响可持续", "风险可控"],
}
for kw in LEGAL.get(sec, []):
    if kw not in body:
        f.append({"check": "C1法定覆盖", "level": "major", "detail": f"缺法定项：{kw}"})

# C2 数字与 P-id
nums = re.findall(r"\d+(?:\.\d+)?\s*(?:万元|亿元|平方米|㎡|人|个|班|台|套|%|米|m|kW|kWh|吨|间|层)", body)
pids = re.findall(r"〔P-[0-9a-f]+〕", txt)
if nums and len(pids) < len(nums) * 0.6:
    f.append({"check": "C2数值P-id", "level": "major",
              "detail": f"带单位数字 {len(nums)} 个，P-id 仅 {len(pids)} 个"})

# C12 冲突披露（与 audit_precheck R5 同逻辑，供写作侧自查）
import json as _j
_pids_txt = re.findall(r"〔(P-[0-9a-f]+)〕", txt)
for _pid in set(_pids_txt):
    _row = db.execute("select section, slot, candidates from slots where pid=? and status='conflict'", (_pid,)).fetchone()
    if not _row: continue
    _sec, _slot, _cand = _row
    try: _cs = _j.loads(_cand) if _cand else []
    except Exception: _cs = []
    _hit, _total = conflict_hit_count(_cs, body)
    if _total < 2:
        continue
    if _hit < 2 and "不裁决" not in body:
        # 严重度只出 major：是否构成 blocker 由审核判定（避免自查与审核两套口径）
        f.append({"check": "C12冲突披露", "level": "major",
                  "detail": f"{_sec} {_slot}：候选 {_total} 个，正文只出现 {_hit} 个"})

# C11 P-id 引用错值：pid 紧邻的数值必须出现在该 pid 的槽位值里
_pid_val = {r[0]: (r[1] or "") for r in db.execute("select pid, value from slots where pid is not null")}
for _m in re.finditer(r"(\d+(?:\.\d+)?)[^\d〔。；]{0,12}〔(P-[0-9a-f]+)〕", body and txt):
    _num, _pid = _m.group(1), _m.group(2)
    _val = _pid_val.get(_pid, "")
    _has_unit = re.match(r"[^\d〔。；]{0,6}(万元|亿元|平方米|㎡|人|个|班|台|套|%|米|吨|间|层|个月)", txt[_m.end():_m.end()+8])
    if _val and (len(_num) >= 4 or _has_unit) and _num not in _val:
        f.append({"check": "C11引用错值", "level": "major",
                  "detail": f"{_num} 挂在 {_pid} 名下，但该槽位值为「{_val[:30]}」"})

# C3 引用可回查（pid 是否在库；文号是否有原文）
known = {r[0] for r in db.execute("select pid from slots where pid is not null")}
bad = [p for p in pids if p.strip("〔〕") not in known]
if bad:
    f.append({"check": "C3引用真值", "level": "blocker", "detail": f"pid 不在库：{bad[:3]}"})
docs = [], 
pol = " ".join(p.name for p in (ROOT/"基准/政策原文").glob("*.txt")) if (ROOT/"基准/政策原文").exists() else ""
for wh in re.findall(r"京[\w一-龥]{0,6}〔\d{4}〕\d+号", body):
    core = wh.split("〔")[0]
    if core not in pol:
        f.append({"check": "C3引用真值", "level": "major", "detail": f"文号无原文：{wh}"})

# C4 形态（字数/表行/待补比例）
try:
    case = (yaml.safe_load(open(ROOT/"基准/案例节字数.yaml", encoding="utf-8")) or {}).get("字数", {}).get(sec, 0)
except Exception:
    case = 0
chars = len(re.sub(r"\s", "", body))
if case >= 500 and not (0.6*case <= chars <= 1.6*case):
    f.append({"check": "C4形态", "level": "minor", "detail": f"字数 {chars} vs 案例 {case}"})
marks = len(re.findall(r"〔待补", txt))
paras = len([l for l in txt.splitlines() if l.strip() and not l.lstrip().startswith(("#","|","<!--"))])
try:
    registered = db.execute(
        "select count(*) from blanks where section=? and status='open'", (sec,)
    ).fetchone()[0]
except Exception:
    registered = 0
unregistered = max(0, marks - registered)
if paras and unregistered / max(paras, 1) > 0.5:
    f.append({"check": "C5占位比例", "level": "major",
              "detail": f"待补 {marks} 处 / 正文段 {paras} 段 > 50%，其中 {unregistered} 处未在 blanks 登记"})
elif paras and marks / max(paras, 1) > 0.5:
    f.append({"check": "C5占位比例", "level": "advisory",
              "detail": f"待补 {marks} 处 / 正文段 {paras} 段 > 50%，但 {registered} 处已在 blanks 登记为缺料型，仅提示"})

# —— 以下由 判据注册表 的 submit 级判据接管（唯一实现处：形包/mcp/_gates.py）——
import sys as _sys
_sys.path.insert(0, str(_shape_root() / "mcp"))
CODE_VERSION = "?"
try:
    import _gates, _core, yaml as _yaml
    CODE_VERSION = getattr(_core, "CODE_VERSION", "?")
    _reg = _yaml.safe_load((_shape_root() / "判据注册表.yaml").read_text(encoding="utf-8")) or {}
    _known = {r[0] for r in db.execute("select pid from slots where pid is not null")}
    _ctx = {"known_pids": _known, "blank_count": None,
            "scan_unsourced": lambda: _core.scan_unsourced_numbers(proj, txt)}
    for _g in _reg.get("gates") or []:
        if _g.get("mount") != "submit":
            continue
        # Submit-time workflow state gate; self_check has no preflight context.
        if _g.get("id") in ("G-L2-PREFLIGHT", "G-PROBE-CONSULT",
                           "G-PROBE-CHECKPOINT"):
            continue
        _fn = getattr(_gates, str(_g.get("impl", "")).split(".")[-1], None)
        if not _fn:
            continue
        _blocked, _payload = _fn(txt, _ctx)
        if _blocked:
            f.append({"check": _g["id"] + " " + _g.get("name", ""),
                      "level": gate_severity(_g.get("level")),
                      "detail": str({k: v for k, v in _payload.items() if k != "scan_unsourced"})[:160]})
    REGISTRY_VERSION = _reg.get("version", "?")
except Exception as _e:
    REGISTRY_VERSION = f"unavailable({_e})"

# C6 内部编号（保留为提示，与 G-INTERNAL-ID 同源）
for m in re.findall(r"\b(GAP-\d|S-\d+\.\d+-\d+|W-\d+\.\d+-\d+|B-\d+\.\d+-T\d)\b", body):
    f.append({"check": "C6内部编号", "level": "minor", "detail": f"正文出现内部标识：{m}"})

# C9 章级法定维度（审核反复抓：4.2 缺施工条件/生活配套/公共服务；8.3 缺四项影响）
CH_ITEMS = {
 "4.2": ["施工条件", "生活配套", "公共服务"],
 "8.3": ["地质灾害", "防洪", "水土流失", "土地复垦"],
 "5.3": ["给排水", "暖通", "电气", "消防", "人防", "室外", "比选"],
 "7.1": ["分年度", "投资计划", "估算依据"],
 "5.6": ["质量管理", "招标", "工期", "组织机构"],
}
for kw in CH_ITEMS.get(sec, []):
    if kw not in body:
        f.append({"check": "C9章级维度", "level": "major", "detail": f"缺章级法定维度：{kw}"})

# C10 出处强度：专有名词（站/局/院/中心/学校/公司）若不在材料与标准政策原文中，视为出处拔高
# 只查"机构/站点型"专名（泛称学校/公司误报太多，不再纳入）
_org = set(re.findall(r"[\u4e00-\u9fa5]{2,6}(?:观象台|气象局|水务局|统计局|规划院|设计院|研究院|设计研究中心)", body))
_src = " ".join(r[0] for r in db.execute("select text from materials"))
for d_ in (ROOT/"基准/标准原文", ROOT/"基准/政策原文"):
    if d_.exists():
        _src += " ".join(x.read_text(encoding="utf-8", errors="ignore") for x in d_.glob("*.txt"))
_BAD_HEAD = ("的", "为", "与", "和", "或", "等", "及", "本", "该", "现状", "项目", "上述", "相关", "要求", "范围内")
_org = {o for o in _org if len(o) >= 4 and not o.startswith(_BAD_HEAD)}
for o in _org:
    if o not in _src:
        f.append({"check": "C10出处强度", "level": "major", "detail": f"专有名称无出处：{o}"})

# C8 时间反算（审核抓过：23 个月反推出错误开工时点）
import datetime as _dt
def _ym(s_):
    m = re.match(r"(20\d{2})\s*年\s*(\d{1,2})\s*月", s_)
    return (int(m.group(1)), int(m.group(2))) if m else None
def _minus(y, mth, months):
    tot = y*12 + (mth-1) - months
    return tot//12, tot % 12 + 1
# 同句内"建成/完工"与"开工"时点差 vs 文中 N 个月，必须自洽
for _s in re.split(r"[。；\n]", body):
    if ("建成" in _s or "完工" in _s) and "开工" in _s:
        ds = re.findall(r"(20\d{2})\s*年\s*(\d{1,2})\s*月", _s)
        ns = [int(x) for x in re.findall(r"(\d{2,3})\s*个月", body)]  # 月数常在前一句，取全文
        if len(ds) >= 2 and ns:
            a = int(ds[0][0])*12 + int(ds[0][1]); b = int(ds[-1][0])*12 + int(ds[-1][1])
            gap = abs(b - a)
            if all(abs(gap - n) > 1 for n in ns):
                f.append({"check": "C8时间反算", "level": "major",
                          "detail": f"句中时点差 {gap} 个月，与所写 {ns} 个月不符：{_s[:60]}"})
# 凡出现"反推/倒推"即要求人工核对
for _m in re.finditer(r"[^。；\n]{0,40}(反推|倒推)[^。；\n]{0,60}", body):
    if any(w in _m.group(0) for w in ("不能反推", "不可反推", "不得反推", "不能倒推", "不可倒推", "不得以此倒推")):
        continue
    f.append({"check": "C8时间反算", "level": "major",
              "detail": f"含反推表述，须人工核对时点：{_m.group(0)[:60]}"})
if False and "个月" in body:
    for mm in re.finditer(r"(20\d{2})\s*年\s*(\d{1,2})\s*月[^。；]{0,40}?(\d{2,3})\s*个月", body):
        y, mth, n = int(mm.group(1)), int(mm.group(2)), int(mm.group(3))
        yy, mm2 = _minus(y, mth, n)
        if (yy, mm2) < (2020, 1) or (yy, mm2) > (2030, 12):
            f.append({"check": "C8时间反算", "level": "major",
                      "detail": f"{y}-{mth} 前推 {n} 个月得 {yy}-{mm2}，超出合理区间，请人工核对"})
        else:
            f.append({"check": "C8时间反算", "level": "minor",
                      "detail": f"{y}-{mth} 前推 {n} 个月 = {yy}-{mm2}，请核对正文表述是否为此值"})

# C7 表述强度
for pat, note in (("必要性成立", "不得写确定性结论"), ("项目属", "应写「报告称」"),
                  (r"新增\s*\d+\s*个学位", "未扣减现状容量不得写新增")):
    if re.search(pat, body):
        f.append({"check": "C7表述强度", "level": "minor", "detail": note})

out = {"section": sec, "registry_version": REGISTRY_VERSION, "chars": chars, "case_chars": case, "numbers": len(nums),
       "pids": len(pids), "blanks": marks, "findings": f}
d = ROOT/"可研项目"/proj/"teams"/"write"/"_selfcheck"; d.mkdir(parents=True, exist_ok=True)
(d/f"{sec}.json").write_text(json.dumps(out, ensure_ascii=False, indent=1), encoding="utf-8")
print(f"[code {globals().get('CODE_VERSION', '?')}]", end=" "); print(f"[registry {out.get('registry_version','?')}]", end=" ")
print(json.dumps({k: out[k] for k in ("section","chars","numbers","pids","blanks")}, ensure_ascii=False),
      f"findings={len(f)}")
for x in f: print(f"  [{x['level']}] {x['check']}: {x['detail']}")
