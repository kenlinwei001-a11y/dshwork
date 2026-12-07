#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""形包 MCP 的共用内核。

这里集中放三类东西：
1. 路径与模板缓存（PROJECTS / TPL / tpl()）；
2. 所有工具的底层实现（抽取侧、写作侧、术语关系与交付门禁）；
3. 两个服务共用的数据库 schema、校验与节包组装逻辑。

extract_server.py、write_server.py、shape_server.py 只做「工具声明 + 分发」，
不再各自复制实现，避免三份代码漂移。
"""
from __future__ import annotations

import collections
import csv
import datetime
import difflib
import hashlib
import json
import os
import pathlib
import re
import sqlite3
import subprocess
import sys
import traceback

import yaml

# ---------------------------------------------------------------- 路径解析
# 形包/mcp/_core.py → 形包/ → 工作区根目录
_HERE = pathlib.Path(__file__).resolve()
SHAPE_ROOT = _HERE.parent.parent
WS_ROOT = SHAPE_ROOT.parent


CODE_VERSION = "2026-12-04.1600"   # 代码版本：用于核对运行进程是否加载新代码

def _first_existing(cands):
    """按顺序返回第一个存在的路径；都不存在时返回最后一个候选。"""
    for p in cands:
        if p.exists():
            return p
    return cands[-1]


def _resolve_tpl():
    """模板路径：优先 SHAPE_PKG_ROOT，其次由 __file__ 向上推导。"""
    env = os.environ.get("SHAPE_PKG_ROOT")
    cands = []
    if env:
        r = pathlib.Path(env)
        # 兼容把 SHAPE_PKG_ROOT 指到「形包/」或工作区根目录两种写法
        cands += [r / "交付" / "形包模板.yaml", r / "形包" / "交付" / "形包模板.yaml"]
    cands.append(SHAPE_ROOT / "交付" / "形包模板.yaml")
    return _first_existing(cands)


def _resolve_projects():
    """项目库根目录：优先 SHAPE_PKG_PROJECTS，其次工作区根目录下的 可研项目/。"""
    env = os.environ.get("SHAPE_PKG_PROJECTS")
    if env:
        return pathlib.Path(env)
    return WS_ROOT / "可研项目"


TPL = _resolve_tpl()
PROJECTS = _resolve_projects()
PROJ = SHAPE_ROOT / "项目"          # 旧实例目录（仅兼容历史调用，新流程不再写实例 yaml）

RES = {"filled", "partial", "not_found", "conflict", "not_applicable", "blocked"}

# ---------------------------------------------------------------- 模板缓存
_TPL = None


def tpl():
    """模板只解析一次（约 580 KB，每次重解析会让 39 节扫描超时）。

    优先使用 libyaml 的 C 加载器（同 YAML 语义，约 10 倍速）；不可用时回退
    Pure Python SafeLoader。
    """
    global _TPL
    if _TPL is None:
        loader = getattr(yaml, "CSafeLoader", yaml.SafeLoader)
        with open(TPL, encoding="utf-8") as f:
            _TPL = yaml.load(f, Loader=loader)
    return _TPL


def all_blocks(t):
    """把模板展开成 {块 id: 块 + section}，便于按 id 取块。"""
    return {b["id"]: dict(b, section=sid)
            for sid, v in t["sections"].items() for b in v["blocks"]}


# ---------------------------------------------------------------- 旧实例兼容
def inst_path(project):
    return PROJ / project / "实例.yaml"


def load_inst(project):
    """兼容旧调用；实例层已取消，文件不存在时返回空形。"""
    p = inst_path(project)
    if not p.exists():
        return {"meta": {"形包指纹": tpl()["meta"]["形包指纹"], "项目": project}, "blocks": {}}
    with open(p, encoding="utf-8") as f:
        return yaml.safe_load(f)


def save_inst(project, inst):
    p = inst_path(project)
    p.parent.mkdir(parents=True, exist_ok=True)
    with open(p, "w", encoding="utf-8") as f:
        f.write(yaml.safe_dump(inst, allow_unicode=True, sort_keys=False, width=200))


# ---------------------------------------------------------------- 事实身份
_BRACKET_RE = re.compile(r"[（(【\[]([^（）()【】\[\]]*)[）)】\]]")
_TAIL_MARK_RE = re.compile(r"(?:（续）|\(续\)|续表|附表|表)$")


def normalize_fact_key(slot):
    # 含等号的括号是区分参数（如 k=0.55），不能当注释删掉
    _keep = []
    def _protect(m):
        _keep.append(m.group(0))
        return f"\x00{len(_keep)-1}\x00"
    slot = re.sub(r"[（(][^）)]*[=＝][^）)]*[）)]", _protect, str(slot))
    """把槽位名规范化为全局事实身份（12 位 sha1）。

    规范化规则（与节无关）：
    1. 去掉所有空白；
    2. 反复去掉中英文括号及其内容；
    3. 反复去掉尾部标记（（续）、续表、附表、表）；
    4. 去掉首尾标点后取 sha1 前 12 位。

    注意：这是「同一事实」的粗粒度身份，"用地统计表（4.1）" 与
    "用地统计表" 会归到同一个 fact_key，这正是跨节追踪需要的行为。
    """
    s = re.sub(r"\s+", "", str(slot or ""))
    # 括号可能嵌套，循环到不再变化为止
    prev = None
    while prev != s:
        prev = s
        s = _BRACKET_RE.sub("", s)
    # 尾部标记同样可能叠加（如「续表」）
    while True:
        nxt = _TAIL_MARK_RE.sub("", s)
        if nxt == s:
            break
        s = nxt
    s = s.strip("：:；;，,。./、-—_ ")
    if not s:
        return None
    return hashlib.sha1(s.encode("utf-8")).hexdigest()[:12]


def _pid(section, subject):
    """节内事实 id：保留历史口径，跨节追踪请用 fact_key。"""
    return "P-" + hashlib.sha1(f"{section}|{subject}".encode()).hexdigest()[:12]


def _chapter_of(section):
    """从节号解析章号，兼容 GAP-7.2 这类节。"""
    m = re.match(r"^(?:GAP-)?(\d+)", str(section or ""))
    return int(m.group(1)) if m else None


# ---------------------------------------------------------------- 数据库 schema
def _ensure_schema(c):
    """幂等建表 + 补列；所有入口在读写前都先调用它。"""
    c.executescript("""
    create table if not exists slots(section text, slot text, kind text, value text, unit text, pid text,
      formula text, derived_id text, cited text, rule_id text, reason text, gap_item text,
      gap_owner text, gap_stage text, scope text, trace text, status text);
    create table if not exists facts(section text, pid text, subject text, value text, unit text);
    create table if not exists fact_locations(pid text, chapter int, section text, para_idx int,
      char_off int, snippet text);
    create table if not exists snapshots(run_id text primary key, at text, fp text, project text,
      blocks_json text, note text);
    create table if not exists blanks(gap_id text, chapter text, section text, para_no integer,
      anchor text, need text, status text default 'open', value text, source text,
      raised_at text, closed_at text);
    create table if not exists blank_feedback(gap_id text, chapter text, section text, para_no integer,
      need text, status text default 'pending', raised_at text, handled_at text, action text);
    create table if not exists rev_tasks(
      id integer primary key autoincrement, section text, pid text, back_to text,
      level text, reason text, source text, status text default 'open',
      raised_at text, closed_at text, note text);
    create view if not exists v_open_rev as
      select section, count(*) as n from rev_tasks where status='open' group by section;
    create table if not exists table_rows(
      section text, block_id text, row_idx integer, cells text);
    create index if not exists idx_tr on table_rows(section, block_id);
    create table if not exists table_cell_locations(
        section text, block_id text, row_uid text, col_idx int, pid text, value text,
        snippet text, row_sha256 text, updated_at text);
    create index if not exists idx_tcl on table_cell_locations(section, pid);
    create view if not exists v_conflicts as
      select section, slot, value, reason from slots where status='conflict';
    create view if not exists v_slot_gaps as
      select section, slot, gap_item, gap_owner, gap_stage from slots where kind='缺口';
    create view if not exists v_section_facts as
      select section as 节, pid as 事实id, subject as 名称, value as 值, unit as 单位 from facts;
    """)
    # 按节快照表：仅 DB 模式创建；默认 YAML 模式保持旧 schema 不变。
    if _db_mode():
        c.executescript("""
        create table if not exists section_state(
          section text primary key,
          body_sha256 text,
          approved_sha256 text,
          last_actor text,
          updated_at text,
          approved_at text,
          reviewer text,
          approval_source text);
        create table if not exists section_paragraphs(
          section text, para_idx integer, anchor text, para_sha256 text,
          owner text, human_owned integer default 0, updated_at text,
          primary key(section, para_idx));
        create table if not exists section_preflight(
          section text primary key,
          body_sha256 text,
          checked_at text,
          open_tasks integer,
          body_stale integer);
        create index if not exists idx_sp_section_human
          on section_paragraphs(section, human_owned);
        create view if not exists v_section_stale as
          select section, body_sha256, approved_sha256,
                 case when coalesce(body_sha256,'') = coalesce(approved_sha256,'')
                      then 0 else 1 end as body_stale,
                 last_actor, updated_at
          from section_state;
        """)
    # slots：候选值 + 全局事实身份
    cols = {r[1] for r in c.execute("PRAGMA table_info(slots)")}
    if "candidates" not in cols:
        c.execute("alter table slots add column candidates text")
    if "fact_key" not in cols:
        c.execute("alter table slots add column fact_key text")
    if "derived_value" not in cols:
        c.execute("alter table slots add column derived_value text")

    # blanks：交付阻断标记
    bcols = {r[1] for r in c.execute("PRAGMA table_info(blanks)")}
    if "blocking" not in bcols:
        c.execute("alter table blanks add column blocking integer default 0")
    # 历史数据没有 blocking 列：G- 缺口按约定一律视为阻断交付
    c.execute("""update blanks set blocking=1
                 where gap_id like 'G-%' and coalesce(blocking,0)=0""")

    # conclusions：节级结论（旧表只有 chapter/claim/supports，补 section 与时间）
    c.execute("""create table if not exists conclusions(
      section text, chapter integer, claim text, supports text, created_at text)""")
    ccols = {r[1] for r in c.execute("PRAGMA table_info(conclusions)")}
    for col, decl in (("section", "text"), ("chapter", "integer"),
                      ("claim", "text"), ("supports", "text"), ("created_at", "text")):
        if col not in ccols:
            c.execute(f"alter table conclusions add column {col} {decl}")

    # deps：跨节参数依赖（parent=被依赖方，child=依赖方）
    c.executescript("""
    create table if not exists deps(
      id integer primary key autoincrement,
      parent text, child text, param_name text, from_raw text,
      section_from text, section_to text, status text,
      parent_title text, child_title text,
      block_id text, child_block_id text, match_note text, created_at text);
    create index if not exists idx_deps_parent on deps(parent);
    create index if not exists idx_deps_child on deps(child);
    create index if not exists idx_deps_section_to on deps(section_to);
    """)
    dcols = {r[1] for r in c.execute("PRAGMA table_info(deps)")}
    if "match_note" not in dcols:
        c.execute("alter table deps add column match_note text")

    # section_state：v0.5 §2.2 批准来源。补齐「legacy 已批准节无法识别」的缺口；
    # 旧库通过 ALTER 增量补列，不改动已有 approved_sha256 语义。
    if _db_mode():
        scols = {r[1] for r in c.execute("PRAGMA table_info(section_state)")}
        if "approval_source" not in scols:
            c.execute("alter table section_state add column approval_source text")

    # 版本层五表（P1-B1/B3/B4）：commits/tree_entries/refs/events/gate_results。
    # 由 version_store 统一建表；这里只做幂等挂载，保证所有 _db() 入口都能看到版本层。
    import version_store as _version_store_mod
    _version_store_mod.ensure_schema(c)

    # 迁移语句必须落盘；调用方无论后续是否写数据都不会回滚 schema
    c.commit()


def _db(project):
    """打开项目库并保证 schema 完整。"""
    p = PROJECTS / project / "报告上下文.db"
    p.parent.mkdir(parents=True, exist_ok=True)
    c = sqlite3.connect(p)
    _ensure_schema(c)
    return c


# ---------------------------------------------------------------- 抽取侧：块与标准
def list_blocks(chapter, project=None):
    t = tpl()
    inst = load_inst(project)["blocks"] if project else {}
    out = []
    for sid, v in t["sections"].items():
        if not sid.startswith(str(chapter)):
            continue
        for b in v["blocks"]:
            out.append({"id": b["id"], "title": b.get("title"), "mode": b.get("mode"),
                        "block_id": b.get("block_id"),
                        "resolution": (inst.get(b["id"]) or {}).get("resolution")})
    return {"chapter": chapter, "count": len(out), "blocks": out}


def get_block(bid):
    b = all_blocks(tpl()).get(bid)
    if not b:
        return {"error": "block_not_found", "block": bid}
    return b


def get_standards(section):
    t = tpl()
    sec = t["sections"].get(section)
    if not sec:
        return {"error": "section_not_found", "section": section}
    ids = sec.get("standards") or []
    reg = {x["id"]: x for x in (t["global"]["standards"] or [])}
    return {"section": section, "standards": [reg[i] for i in ids if i in reg],
            "standards_from": sec.get("standards_from"), "note": sec.get("standards_note")}


# ---------------------------------------------------------------- 校验与写入
def validate(tb, p):
    errs = []
    r = p.get("resolution")
    if r not in RES:
        errs.append(f"非法 resolution: {r}")
        return errs
    if r == "filled":
        if not p.get("value"):
            errs.append("filled 缺 value")
        if not (p.get("sources") or []):
            errs.append("filled 无 sources")
        if tb.get("block_type") != "scalar":
            ex = (p.get("excerpt") or "").strip()
            if not ex:
                errs.append("filled 缺 excerpt")
            elif len(ex) < 30:
                errs.append(f"excerpt 过短({len(ex)}字)")
            elif ex == (p.get("value") or "").strip():
                errs.append("excerpt 与 value 相同")
    if r == "conflict":
        cand = p.get("candidates") or []
        if len(cand) < 2:
            errs.append("conflict 必须给 ≥2 个 candidates（值 + 出处），否则无法两侧并列")
        for i, x in enumerate(cand):
            if not isinstance(x, dict) or not str(x.get("value") or "").strip():
                errs.append(f"candidates[{i}] 缺 value")
    if tb.get("mode") == "derive":
        c = p.get("calc") or {}
        if not c.get("resolved"):
            errs.append("derive 未解析计算")
        if not (c.get("formula") or "").strip():
            errs.append("derive 缺最终算式")
        need = [x["name"] for x in ((tb.get("calc") or {}).get("params") or [])]
        have = {x.get("name") for x in (c.get("params_used") or [])}
        lack = [n for n in need if n not in have]
        if lack:
            errs.append(f"参数未覆盖: {lack}")
    elif r == "partial":
        if not (p.get("gaps") or []):
            errs.append("partial 缺 gaps")
    elif r in ("not_found", "not_applicable", "blocked", "conflict"):
        if not p.get("reason"):
            errs.append(f"{r} 缺 reason")
    return errs


def _kind(tb, payload):
    st = payload.get("resolution")
    if st == "not_found":
        return "缺口"
    if st == "not_applicable":
        return "不适用"
    m = tb.get("mode")
    return {"derive": "推演", "retrieve": "检索"}.get(m, "值型")


def _status(payload):
    return {"filled": "filled", "partial": "filled", "conflict": "conflict",
            "not_found": "pending", "blocked": "pending", "not_applicable": "na"}.get(
        payload.get("resolution"), "pending")



STD_DIRS = [WS_ROOT / "基准" / "标准原文", WS_ROOT / "基准" / "政策原文"]


def _source_blobs(project):
    """允许成为数字来源的两类文本：客户材料、已落地的标准原文"""
    import sqlite3 as _sq
    mats = ""
    dbp = PROJECTS / project / "报告上下文.db"
    if dbp.exists():
        c = _sq.connect(dbp)
        try:
            mats = "\n".join(r[0] for r in c.execute("select text from materials"))
        except Exception:
            mats = ""
        c.close()
    std = ""
    for d in STD_DIRS:
        if d.exists():
            for f in d.glob("*.txt"):
                std += "\n" + f.read_text(encoding="utf-8", errors="ignore")
    return mats, std


def check_value_sourced(project, value, has_formula=False):
    """数字必须有来源：客户材料 / 标准原文 / 算式派生。返回未溯源数字列表。"""
    import re as _re
    if value is None:
        return []
    if has_formula:
        return []
    mats, std = _source_blobs(project)
    blob = mats + "\n" + std
    missing = []
    for n in _re.findall(r"\d+(?:\.\d+)?", str(value)):
        if len(n) >= 3 and n not in blob:
            missing.append(n)
    return missing


def write_slot(project, tb, payload):
    """抽取结果直接落 db::slots（不再写实例 yaml），同时写入全局 fact_key。"""
    # 来源闸门：数字必须来自 客户材料 / 标准原文 / 算式派生（防抄案例）
    calc0 = payload.get("calc") or {}
    if not calc0.get("formula"):
        miss = check_value_sourced(project, payload.get("value"))
        if miss:
            return {"ok": False, "error": "value_not_sourced",
                    "detail": f"这些数字在客户材料与标准原文中都找不到：{miss[:5]}；"
                              f"若为算式派生请填 calc.formula"}
    c = _db(project)
    sid = tb.get("section")
    slot = tb.get("title") or tb.get("name")
    # 保留完整旧行：值变更/删除事件必须能还原旧槽位（P2-C1 / revert）。
    old_payload = _slot_row_dict(c, sid, slot)
    old_pid = (old_payload or {}).get("pid")
    # write_slot 会删除该 pid 在全库的 fact_locations/facts 行并写一条摘要行；
    # 为了让 P1-B6 的 revert 精确回到原行数，事件必须带上被删行（仅变更实体，
    # 不是每版全量表），回滚时原样重建。
    old_fact_locations, old_fact = [], None
    if old_pid:
        old_fact_locations = [
            dict(zip(("pid", "chapter", "section", "para_idx", "char_off", "snippet"), r))
            for r in c.execute("select pid,chapter,section,para_idx,char_off,snippet "
                               "from fact_locations where pid=?", (old_pid,))]
        fr = c.execute("select section,pid,subject,value,unit from facts where pid=?",
                       (old_pid,)).fetchone()
        old_fact = (dict(zip(("section", "pid", "subject", "value", "unit"), fr))
                    if fr else None)
    kind, status = _kind(tb, payload), _status(payload)
    calc = payload.get("calc") or {}
    unit = next((p.get("unit") for p in (payload.get("params_used") or []) if p.get("unit")), "") or ""
    if not unit:
        for col in (tb.get("columns") or []):
            if col.get("unit") and col.get("source") == "derive":
                unit = col["unit"]
                break
    cited = "; ".join(f"{s.get('title','')}{(' ' + s['locator']) if s.get('locator') else ''}"
                      for s in (payload.get("sources") or []))
    pid = _pid(sid, slot) if payload.get("resolution") in ("filled", "partial", "conflict") else None
    fact_key = normalize_fact_key(slot)
    cand = payload.get("candidates") or []
    gaps = payload.get("gaps") or []
    rows = payload.get("rows") or []
    if rows:
        bid = tb.get("block_id") or tb.get("id")
        c.execute("delete from table_rows where section=? and block_id=?", (sid, bid))
        for i, r in enumerate(rows):
            c.execute("insert into table_rows(section,block_id,row_idx,cells) values(?,?,?,?)",
                      (sid, bid, i, json.dumps(r, ensure_ascii=False)))
    c.execute("delete from slots where section=? and slot=?", (sid, slot))
    c.execute("insert into slots(section,slot,kind,value,unit,pid,formula,derived_id,cited,rule_id,"
              "reason,gap_item,gap_owner,gap_stage,scope,trace,status,candidates,fact_key) "
              "values(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
              (sid, slot, kind, payload.get("value"), unit, pid, calc.get("formula"),
               calc.get("derived_id") or (f"DF-{pid}" if pid and calc else None), cited,
               None, payload.get("reason"),
               ((gaps[0] if gaps else (slot if kind == "缺口" else None))),
               "客户" if kind == "缺口" else None, "可研编制阶段" if kind == "缺口" else None,
               "; ".join(map(str, gaps)) or None, None, status,
               json.dumps(cand, ensure_ascii=False) if cand else None, fact_key))
    if pid:
        c.execute("delete from facts where pid=?", (pid,))
        c.execute("insert into facts values(?,?,?,?,?)",
                  (sid, pid, slot, str(payload.get("value") or ""), unit))
        c.execute("delete from fact_locations where pid=?", (pid,))
        c.execute("insert into fact_locations values(?,?,?,?,?,?)",
                  (pid, int(str(sid).split(".")[0]) if str(sid).split(".")[0].isdigit() else None,
                   sid, None, None, (payload.get("excerpt") or "")[:500]))
    # L1-B：旧 pid 与新 pid 不同（含新 pid=None）时，清掉旧 pid 的派生行。
    # P-id 内嵌 (section,slot)，正常只可能被本行引用；保守起见仍检查其它槽位行。
    cleanup = None
    if old_pid and old_pid != pid:
        refs = c.execute(
            "select count(*) from slots where pid=? and not (section=? and slot=?)",
            (old_pid, sid, slot)).fetchone()[0]
        if refs:
            cleanup = {"old_pid": old_pid, "skipped": "still_referenced_by_slots",
                       "refs": refs}
        else:
            nf = c.execute("delete from facts where pid=?", (old_pid,)).rowcount
            nl = c.execute("delete from fact_locations where pid=?", (old_pid,)).rowcount
            cleanup = {"old_pid": old_pid, "facts_deleted": nf,
                       "fact_locations_deleted": nl}
    # P2-C1：写路径事件（先于 checkpoint 落 events；commit_id 由检查点收编）。
    # 只对「值/状态/身份」变化发事件；来源引用变化不算值变更。
    new_payload = {"source": "slot",
                   "section": sid, "slot": slot, "kind": kind,
                   "value": payload.get("value"), "unit": unit, "pid": pid,
                   "formula": calc.get("formula"),
                   "derived_id": calc.get("derived_id") or (f"DF-{pid}" if pid and calc else None),
                   "cited": cited, "rule_id": None, "reason": payload.get("reason"),
                   "gap_item": ((gaps[0] if gaps else (slot if kind == "缺口" else None))),
                   "gap_owner": "客户" if kind == "缺口" else None,
                   "gap_stage": "可研编制阶段" if kind == "缺口" else None,
                   "scope": "; ".join(map(str, gaps)) or None, "trace": None,
                   "status": status,
                   "candidates": json.dumps(cand, ensure_ascii=False) if cand else None,
                   "fact_key": fact_key, "derived_value": None}
    if old_payload is not None:
        old_payload = dict(old_payload, source="slot",
                           _fact_locations=old_fact_locations, _fact=old_fact)
    old_hash = _slot_value_hash(old_payload)
    new_hash = _slot_value_hash(new_payload)
    version_events = []
    if old_pid and old_pid != pid:
        version_events.append(_version_emit_event(
            c, project, "pid", old_pid, "removed", old_hash=old_hash,
            new_hash=None, section=sid, note="槽位身份变化：旧 pid 被替换/删除",
            old_value_json=_json_or_none(old_payload)))
    if pid and pid != old_pid:
        version_events.append(_version_emit_event(
            c, project, "pid", pid, "created", old_hash=None, new_hash=new_hash,
            section=sid, note="新增槽位/事实身份",
            new_value_json=_json_or_none(new_payload)))
    elif old_pid and pid == old_pid:
        if old_hash != new_hash:
            version_events.append(_version_emit_event(
                c, project, "pid", pid, "value_changed",
                old_hash=old_hash, new_hash=new_hash, section=sid,
                note="槽位值/单位/口径变化",
                old_value_json=_json_or_none(old_payload),
                new_value_json=_json_or_none(new_payload)))
        elif (str((old_payload or {}).get("status") or "") != str(status or "")):
            version_events.append(_version_emit_event(
                c, project, "pid", pid, "state_changed",
                old_hash=old_hash, new_hash=new_hash, section=sid,
                note=f"槽位状态变化：{old_payload.get('status')}→{status}",
                old_value_json=_json_or_none(old_payload),
                new_value_json=_json_or_none(new_payload)))
    c.commit()
    c.close()
    result = {"ok": True, "block": tb.get("id"), "slot": slot, "kind": kind,
              "status": status, "pid": pid, "fact_key": fact_key,
              "version_events": version_events}
    if cleanup is not None:
        result["orphan_cleanup"] = cleanup
    return result


def _section_completion(project, section):
    """本节模板块的完成度：返回 (已填/适用块数, 块总数)。

    与 coverage() 相同的标题规范化匹配口径；同节同名块只认领一次。
    """
    sec = (tpl().get("sections") or {}).get(section) or {}
    blocks = sec.get("blocks") or []
    if not blocks:
        return 0, 0
    lookup = collections.defaultdict(list)
    for b in blocks:
        lookup[normalize_fact_key(b.get("title") or b.get("name"))].append(b.get("id"))
    c = _db(project)
    try:
        rows = list(c.execute("select slot,status from slots where section=?", (section,)))
    finally:
        c.close()
    done, claimed = set(), set()
    for slot, status in rows:
        for bid in lookup.get(normalize_fact_key(slot), []):
            if bid in claimed:
                continue
            claimed.add(bid)
            if status in ("filled", "na"):
                done.add(bid)
            break
    return len(done), len(blocks)


def _resolve_intake_target(project, fact):
    """intake facts 项 → (块定义, None)；失败返回 (None, error dict)。

    支持 block_id、模板块 id、slot 名；slot 名先查本节已登记槽位，
    再查模板唯一标题，不猜多义。
    """
    blocks = all_blocks(tpl())
    bid = fact.get("block_id") or fact.get("id")
    if bid:
        tb = blocks.get(bid) or next(
            (b for b in blocks.values() if b.get("block_id") == bid), None)
        if tb is None:
            return None, {"error": "block_not_found", "block_id": bid}
        return dict(tb), None

    slot = fact.get("slot") or fact.get("name")
    if not slot:
        return None, {"error": "slot_or_block_id_required"}
    section = fact.get("section")

    # 1) 已登记槽位优先：可处理模板里没有的槽，也能消除同名歧义。
    c = _db(project)
    if section:
        row = c.execute("select section from slots where section=? and slot=? limit 1",
                        (section, slot)).fetchone()
    else:
        rows = c.execute("select distinct section from slots where slot=?",
                         (slot,)).fetchall()
        row = rows[0] if len(rows) == 1 else None
        if len(rows) > 1:
            c.close()
            return None, {"error": "slot_ambiguous", "slot": slot,
                          "sections": sorted(r[0] for r in rows)}
    if row:
        sec = row[0]
        c.close()
        for b in (tpl()["sections"].get(sec) or {}).get("blocks") or []:
            if normalize_fact_key(b.get("title") or b.get("name")) == normalize_fact_key(slot):
                # 保留库里已登记的槽名（可能带「（4.1）」等后缀），避免写出重复槽。
                return dict(b, section=sec, title=slot, name=slot), None
        return {"id": f"DB-{sec}-{normalize_fact_key(slot)}", "title": slot,
                "name": slot, "section": sec, "block_type": "narrative",
                "mode": "retrieve"}, None
    c.close()

    # 2) 模板精确命中（id / block_id / 标题 / 名称）
    hits = [b for b in blocks.values()
            if slot in (b.get("title"), b.get("name"), b.get("id"), b.get("block_id"))]
    if section:
        hits = [b for b in hits if b.get("section") == section]
    if len(hits) == 1:
        return dict(hits[0]), None
    if len(hits) > 1:
        return None, {"error": "slot_ambiguous", "slot": slot,
                      "sections": sorted({b.get("section") for b in hits})}

    # 3) 规范化标题唯一命中
    nk = normalize_fact_key(slot)
    nhits = [b for b in blocks.values()
             if normalize_fact_key(b.get("title") or b.get("name")) == nk]
    if section:
        nhits = [b for b in nhits if b.get("section") == section]
    if len(nhits) == 1:
        return dict(nhits[0]), None
    if len(nhits) > 1:
        return None, {"error": "slot_ambiguous", "slot": slot,
                      "sections": sorted({b.get("section") for b in nhits})}
    return None, {"error": "slot_not_found", "slot": slot}


def _intake_payload(fact):
    value = fact.get("value")
    res = fact.get("resolution") or ("filled" if str(value or "").strip() else "not_found")
    p = {"resolution": res, "value": value,
         "excerpt": fact.get("excerpt") or "",
         "sources": fact.get("sources") or [],
         "rows": fact.get("rows") or []}
    for k in ("calc", "candidates", "gaps", "reason", "params_used", "unit"):
        if k in fact:
            p[k] = fact[k]
    return p



def _recalc_derived_slots(project, sections):
    """重算指定节的派生槽，写 derived_value（不覆盖 value）。返回变更清单。"""
    import ast as _ast, operator as _op
    OPS = {_ast.Add: _op.add, _ast.Sub: _op.sub, _ast.Mult: _op.mul,
           _ast.Div: _op.truediv, _ast.Mod: _op.mod, _ast.Pow: _op.pow,
           _ast.USub: _op.neg, _ast.UAdd: _op.pos}
    def ev(n):
        if isinstance(n, _ast.Expression): return ev(n.body)
        if isinstance(n, _ast.Constant) and isinstance(n.value, (int, float)): return n.value
        if isinstance(n, _ast.BinOp) and type(n.op) in OPS: return OPS[type(n.op)](ev(n.left), ev(n.right))
        if isinstance(n, _ast.UnaryOp) and type(n.op) in OPS: return OPS[type(n.op)](ev(n.operand))
        raise ValueError("non-arithmetic")
    def calc(expr, ref=None):
        e = (expr.replace("×", "*").replace("÷", "/").replace("（", "(").replace("）", ")")
                 .replace("＋", "+").replace("－", "-").replace("％", "%"))
        e = e.replace("%", "/100")
        cands = []
        for seg in re.split(r"[＝=≈|]", e):
            seg = re.sub(r"[^0-9.+\-*/()]", "", seg)
            if not seg or not re.search(r"\d", seg): continue
            try: cands.append(ev(_ast.parse(seg, mode="eval")))
            except Exception: continue
        if not cands: return None
        if ref:
            nums = [float(x) for x in re.findall(r"\d+(?:\.\d+)?", str(ref))]
            if nums:
                best = min(cands, key=lambda v: min(abs(v - n) for n in nums))
                if min(abs(best - n) for n in nums) <= max(1.0, 0.01*abs(best)): return best
        return cands[0]
    c = _db(project)
    cols = [r[1] for r in c.execute("pragma table_info(slots)")]
    if "derived_value" not in cols:
        c.execute("alter table slots add column derived_value text"); c.commit()
    out = []
    for sec in sections or []:
        for slot, val, formula in c.execute(
                "select slot, value, formula from slots where section=? and formula is not null and formula<>''",
                (sec,)):
            v = calc(formula, ref=val)
            if v is None: continue
            v = round(v, 2)
            c.execute("update slots set derived_value=? where section=? and slot=?", (str(v), sec, slot))
            out.append({"section": sec, "slot": slot, "derived_value": v})
    c.commit(); c.close()
    return out


def intake_batch(project, facts):
    """新料到达 → 批量写槽（复用 write_slot 来源闸门）→ 返回解锁队列。

    facts: [{slot|block_id, value, excerpt, sources, rows?}]
    输出只给队列，不自动重写正文。
    """
    facts = facts or []
    targets, errors = [], []
    for f in facts:
        if not isinstance(f, dict):
            errors.append({"error": "bad_fact", "detail": str(f)[:120]})
            continue
        tb, err = _resolve_intake_target(project, f)
        if err:
            errors.append({**err, "fact": f})
            continue
        targets.append((f, tb))

    sections = sorted({tb["section"] for _, tb in targets})
    before, before_done = {}, {}
    c = _db(project)
    for f, tb in targets:
        sec, slot = tb["section"], tb.get("title") or tb.get("name")
        before[(sec, slot)] = c.execute(
            "select status,value from slots where section=? and slot=? "
            "order by rowid desc limit 1", (sec, slot)).fetchone()
    c.close()
    for sec in sections:
        before_done[sec] = _section_completion(project, sec)[0]

    written = 0
    candidates = set()
    for f, tb in targets:
        sec, slot = tb["section"], tb.get("title") or tb.get("name")
        r = write_slot(project, tb, _intake_payload(f))
        if not r.get("ok"):
            errors.append({"section": sec, "slot": slot, "error": r.get("error"),
                           "detail": r.get("detail")})
            continue
        written += 1
        b = before.get((sec, slot))
        # 写前是「没有 / 空值 / pending」才可能算解锁
        if b is None or not b[1] or (b[0] or "") in ("", "pending"):
            candidates.add((sec, slot))

    c = _db(project)
    final = {}
    for sec, slot in before:
        final[(sec, slot)] = c.execute(
            "select status,value from slots where section=? and slot=? "
            "order by rowid desc limit 1", (sec, slot)).fetchone()
    c.close()

    newly_filled = [(sec, slot) for sec, slot in candidates
                    if (final.get((sec, slot)) or (None, None))[0] == "filled"]
    unlocked = []
    for sec in sorted({s for s, _ in newly_filled}):
        if _section_completion(project, sec)[0] > before_done.get(sec, 0):
            unlocked.append(sec)

    rewrite_at = []
    if unlocked:
        c = _db(project)
        q = ("select section,anchor from blanks where status='open' and section in (%s) "
             "order by section, para_no, gap_id" % ",".join("?" * len(unlocked)))
        rewrite_at = [{"section": r[0], "anchor": r[1]}
                      for r in c.execute(q, tuple(unlocked))]
        c.close()

    out = {"written": written, "unlocked_sections": unlocked, "rewrite_at": rewrite_at}
    if errors:
        out["errors"] = errors
    # P1-3：新料入库后重算受影响派生槽（只写 derived_value，不改叙述）
    recalc = _recalc_derived_slots(project, sections)
    out["recalc"] = recalc

    return out


def submit_block(project, bid, payload):
    tb = all_blocks(tpl()).get(bid)
    if not tb:
        return {"ok": False, "errors": ["block_not_found"]}
    errs = validate(tb, payload)
    if errs:
        return {"ok": False, "block": bid, "errors": errs}
    return write_slot(project, tb, payload)


def coverage(project):
    """覆盖率：按「节 + 规范化块标题」把 db 槽位对回模板块。

    历史实现直接拿 slot 名当块 id，导致 37 个已提交槽位统计成 0；
    这里改为节内规范化标题匹配，数据库里带「（4.1）」等后缀也能对上。
    """
    t = tpl()
    blocks = all_blocks(t)                       # 块 id → 块（含 section）
    lookup = collections.defaultdict(list)
    for bid, b in blocks.items():
        lookup[(b["section"], normalize_fact_key(b.get("title") or b.get("name")))].append(bid)

    dbp = PROJECTS / project / "报告上下文.db"
    inst = {}                                    # 块 id → resolution
    if dbp.exists():
        c = _db(project)
        for section, slot, status in c.execute("select section, slot, status from slots"):
            key = (section, normalize_fact_key(slot))
            cand = lookup.get(key)
            if not cand:
                continue                         # 对不上模板的槽位不影响块覆盖率
            bid = cand.pop(0)                    # 同节同名块只认领一次
            inst[bid] = {"resolution": {"filled": "filled", "conflict": "conflict",
                                        "na": "not_applicable", "pending": "not_found"}.get(status, status)}
        c.close()
    ids = list(blocks)
    cnt = collections.Counter((inst.get(i) or {}).get("resolution") or "unsubmitted" for i in ids)
    total = len(ids)
    done = sum(v for k, v in cnt.items() if k in ("filled", "not_applicable"))
    todo = [i for i in ids if i not in inst]
    blocked = [i for i in ids if (inst.get(i) or {}).get("resolution") == "blocked"]
    return {"total": total, "submitted": len(inst), "by_status": dict(cnt),
            "coverage": round(done / total, 4) if total else 0,
            "next": {"unsubmitted": todo[:10], "blocked": blocked[:10]}}


# ---------------------------------------------------------------- 写作侧：节清单与节包
RULES = [
    "数值后跟〔P-id〕，不裸写数字",
    "不编造单价/补偿/信用代码/运营成本",
    "达标与否交有资格主体判定",
    "缺口写「未提供（责任方；阶段）」，不推定",
    "不适用一句话带规则号，不展开",
    "只用给定的算式，没有就报缺",
    "冲突两侧并列，不裁决",
    "不写「符合相关规范」「详见相关章节」",
]


def list_sections(project, chapter):
    """章级 agent 入口：本章的节清单 + 进度，避免它越界到别的章。"""
    t = tpl()
    ch = str(chapter).lstrip("第").rstrip("章")
    secs = [sid for sid, sec in t["sections"].items() if str(sec["chapter"]) == ch]
    dbp = PROJECTS / project / "报告上下文.db"
    written, blanks = {}, {}
    if dbp.exists():
        c = _db(project)
        for sid in secs:
            n = c.execute("select count(*) from slots where section=?", (sid,)).fetchone()[0]
            written[sid] = n
        for r in c.execute("select section, count(*) from blanks where status='open' group by section"):
            blanks[r[0]] = r[1]
        c.close()
    return {
        "chapter": ch,
        "title": {int(k): v for k, v in (t.get("chapters") or {}).items()}.get(int(ch)) if ch.isdigit() else None,
        "sections": [{"section": sid, "title": t["sections"][sid]["title"],
                      "blocks": len(t["sections"][sid]["blocks"]),
                      "items_in_db": written.get(sid, 0),
                      "open_blanks": blanks.get(sid, 0),
                      "next": "get_section_pack" if written.get(sid, 0) == 0 or blanks.get(sid, 0) else "已可收口"}
                     for sid in secs],
        "scope": f"只写第 {ch} 章；别的章用 list_sections 换章号",
    }


_BUDGET = None


def _load_budget():
    global _BUDGET
    if _BUDGET is None:
        try:
            import yaml as _y
            f = ROOT / "基准" / "子章节字数.yaml"
            _BUDGET = (_y.safe_load(open(f, encoding="utf-8")) or {}).get("节", {})
        except Exception:
            _BUDGET = {}
    return _BUDGET


def _tables_for(project, section, sec):
    """按 block_id 去重返回表数据：一张表只出现一次，避免 N 个块重复携带整表"""
    import sqlite3 as _sq
    dbp = PROJECTS / project / "报告上下文.db"
    if not dbp.exists():
        return []
    c = _sq.connect(dbp)
    groups = {}
    for b in sec.get("blocks") or []:
        bid = b.get("block_id") or b.get("id")
        if bid not in groups:
            groups[bid] = {"b": bid, "columns": [x["name"] for x in (b.get("columns") or [])],
                           "covers": [], "rows": []}
        groups[bid]["covers"].append(b.get("title") or b.get("name"))
    out = []
    for bid, g in groups.items():
        raw_rows = [json.loads(r[0]) for r in c.execute(
            "select cells from table_rows where section=? and block_id=? order by row_idx", (section, bid))]
        # 行转数组（列名只出现一次），显著压缩包体
        cols = g["columns"]
        rows = [[str(r.get(cn, "")) for cn in cols] if isinstance(r, dict) else list(r) for r in raw_rows]
        if not rows and len(g["covers"]) > 1:
            continue                      # 无行数据的空表组不返回
        g["rows"] = rows
        g["filled"] = len(rows)
        g["row_cap"] = 200
        if len(rows) > g["row_cap"]:
            g["rows"] = rows[:g["row_cap"]]
            g["truncated"] = True
        out.append(g)
    # 兜底：模板表块 ID（B-S-...）与抽取 table_rows.block_id（B-x.y-Tn）
    # 不是同一命名空间。未匹配的 table_rows 不能被丢掉，否则节包 tables
    # 看起来全是空表，写手根本看不到可写数据。
    known = set(groups)
    for (bid,) in c.execute(
            "select distinct block_id from table_rows where section=? order by block_id",
            (section,)):
        if not bid or bid in known:
            continue
        raw_rows = [json.loads(r[0]) for r in c.execute(
            "select cells from table_rows where section=? and block_id=? order by row_idx",
            (section, bid))]
        if not raw_rows:
            continue
        first = raw_rows[0]
        cols = list(first.keys()) if isinstance(first, dict) else []
        rows = [[str(r.get(cn, "")) for cn in cols] if isinstance(r, dict) else list(r)
                for r in raw_rows]
        out.append({"b": bid, "columns": cols, "covers": [bid],
                    "rows": rows[:200], "filled": len(rows), "row_cap": 200,
                    "orphan_table_rows": True})
    c.close()
    return out


def _subsections_with_budget(section, sec):
    """子章节 + 案例字数配额（按顺序对齐；无基准时均分节目标）"""
    subs = sec.get("subsections") or []
    base = _load_budget().get(section) or []
    out = []
    for i, x in enumerate(subs[:12]):
        item = {"id": x["id"], "title": x["title"]}
        if i < len(base):
            item["target_chars"] = base[i]["chars"]
        out.append(item)
    return out


def get_section_pack(project, section):
    """一节所需的全部输入，紧凑结构，不给整章。"""
    t = tpl()
    sec = t["sections"].get(section)
    if not sec:
        return {"error": "section_not_found", "section": section}
    ch = sec["chapter"]
    # 套话压缩：把常见的模板后缀换成短标签，避免每块重复长句
    PREFIX = (r"^(带来源的检索综述|检索综述|叙述段落|论证段落|评价段落|描述段落|"
              r"一段叙述|一段评价|一段论证|表格)[：:]\s*")

    def short_shape(sh, title=""):
        sh = re.sub(r"[｜；;]?\s*篇幅基准[:：]?.*$", "", sh or "").strip()
        sh = re.sub(PREFIX, "", sh)
        if title and sh.startswith(title):
            sh = re.sub(r"^" + re.escape(title) + r"[；;：:]\s*", "", sh)
        parts = [x.strip() for x in sh.split("；") if x.strip()]
        if title:
            def is_title_seg(seg):
                core = re.sub(r"^[^：:]{1,12}[：:]\s*", "", seg).strip()
                return core == title or seg == title
            kept = [x for x in parts if not is_title_seg(x)]
            parts = kept or parts          # 全被过滤时保留原样，宁可啰嗦不可为空
        return "；".join(parts[:2])[:60]

    blocks, forbids = [], []
    for b in sec["blocks"]:
        m = re.search(r"约\s*(\d+)\s*字", b.get("shape") or "")
        for f in (b.get("forbid") or []):
            if f not in forbids:
                forbids.append(f)
        blocks.append({
            "b": b["id"], "t": b["title"], "type": b["block_type"],
            "shape": short_shape(b.get("shape"), b.get("title") or b.get("name") or ""),
            "words": int(m.group(1)) if m else None,
            "cols": [c["name"] for c in (b.get("columns") or [])][:8],
        })

    dbp = PROJECTS / project / "报告上下文.db"
    items, prior = [], []
    if dbp.exists():
        c = _db(project)
        for r in c.execute("""select slot, kind, value, pid, cited, reason, gap_item, status, formula, candidates
                             from slots where section=?""", (section,)):
            it = {"slot": r[0], "kind": r[1], "pid": r[3], "status": r[7]}
            if r[2]:
                it["value"] = r[2][:120]
            if r[4]:
                it["src"] = r[4][:40]
            if r[5]:
                it["note"] = r[5][:50]
            if r[8]:
                it["formula"] = r[8][:60]
            if r[9]:
                try:
                    cs = json.loads(r[9])
                    it["candidates"] = [{"v": str(x.get("value"))[:90],
                                         "src": "; ".join(f"{s.get('locator','')}" for s in (x.get("sources") or []))[:40],
                                         **({"note": x["note"][:70]} if x.get("note") else {})}
                                        for x in cs]
                except Exception:
                    pass
            items.append(it)
        # 前章结论 + 前章事实。conclusions 为空时，至少把更早节里
        # 带 P-id 的事实带进 prior，否则 5.1 这类节看不到跨节可引用值。
        try:
            for r in c.execute("""select chapter, section, claim from conclusions
                                  where chapter < ? or (chapter = ? and section <= ?)
                                  order by chapter, section, created_at limit 8""", (ch, ch, section)):
                prior.append(f"第{r[0]}章 {r[1]}：{(r[2] or '')[:60]}")
        except Exception:
            pass
        try:
            for psec, pslot, pvalue, ppid in c.execute(
                    """select section, slot, value, pid from slots
                       where pid is not null and pid<>'' and section < ?
                       order by section, slot limit 40""", (section,)):
                prior.append(f"第{psec}节 {pslot}={str(pvalue or '')[:60]}〔{ppid}〕")
        except Exception:
            pass
        c.close()
    # 本节已 filled 的事实清单：写作开工必读，避免对已有值写"未提供"（LOOP-3 批次性缺陷）
    filled_items = []
    try:
        _cf = _db(project)
        filled_items = [{"slot": r[0], "value": (r[1] or "")[:60], "pid": r[2]}
                        for r in _cf.execute(
                            "select slot,value,pid from slots where section=? and value is not null and trim(value)<>''",
                            (section,))]
        _cf.close()
    except Exception as _ef:
        _pid_probe_log_failure(project, "get_section_pack.filled_items", _ef, section)

    # 本节已 filled 的事实清单 + 同章跨节事实（写作开工必读，避免对已有值写"未提供"）
    filled_items, sibling_items = [], []
    try:
        _cf = _db(project)
        filled_items = [{"slot": r[0], "value": (r[1] or "")[:60], "pid": r[2]}
                        for r in _cf.execute("select slot,value,pid from slots where section=? "
                                             "and value is not null and trim(value)<>''", (section,))]
        sibling_items = [{"section": r[0], "slot": r[1], "value": (r[2] or "")[:50], "pid": r[3]}
                         for r in _cf.execute("select section,slot,value,pid from slots where section like ? "
                                              "and section<>? and value is not null and trim(value)<>'' limit 60",
                                              (str(ch) + ".%", section))]
        _cf.close()
    except Exception as _ef:
        _pid_probe_log_failure(project, "get_section_pack.filled_items", _ef, section)

    return {
        "section": section, "chapter": ch, "title": sec["title"],
        "clauses": [f"{x['id']} {x['text'][:110]}" for x in (sec.get("clauses") or [])][:8],
        "subsections": _subsections_with_budget(section, sec),
        "words": sum(b["words"] or 0 for b in blocks) or None,
        "blocks": blocks,
        "argument": ({"pattern": sec["argument"]["pattern"],
                      "steps": [[x["step"], ",".join(x["from_blocks"]), x.get("clause") or "", x["must_answer"]]
                                for x in sec["argument"]["steps"]],
                      "link": sec["argument"]["connection"]} if sec.get("argument") else None),
        "items": items,
        "filled_items": filled_items,
        "sibling_items": sibling_items,
        "filled_items": filled_items,
        "sibling_items": sibling_items,
        "tables": _tables_for(project, section, sec),
        "prior": prior,
        "forbid": forbids[:2],
    }


def render_section_md(pack):
    """把节包渲染成紧凑 md（离线用，不追求好看）。"""
    L = [f"# 节包 {pack['section']} {pack['title']}", "",
         "> 降级出口：MCP 可用时走 `get_section_pack`，本文件仅供离线或人工审阅。", ""]
    if pack.get("words"):
        L.append(f"**字数槽位**：约 {pack['words']} 字")
        L.append("")
    if pack.get("clauses"):
        L.append("## 法定要求（写透的依据）")
        L += [f"- {c}" for c in pack["clauses"]]
        L.append("")
    if pack.get("subsections"):
        L.append("## 子章节（按此顺序成段，不得重排）")
        L += [f"{i+1}. {x}" for i, x in enumerate(pack["subsections"])]
        L.append("")
    if pack.get("blocks"):
        L += ["## 形参数（每块写成什么样、多少字）", "", "| 块 | 类型 | 形态 | 字数 | 列 |", "|---|---|---|---|---|"]
        for b in pack["blocks"]:
            L.append(f"| {b['t']} | {b['type']} | {b['shape']} | {b['words'] or '—'} | {('、'.join(b['cols']) or '—')} |")
        L.append("")
    if pack.get("argument"):
        a = pack["argument"]
        L += [f"## 论证骨架（{a['pattern']}）", "", "| 步 | 取料块 | 法条 | 必须回答 |", "|---|---|---|---|"]
        L += [f"| {x[0]} | {x[1]} | {x[2] or '—'} | {x[3]} |" for x in a["steps"]]
        L += ["", f"> 衔接要求：{a['link']}", ""]
    if pack.get("items"):
        L += ["## 条目（值 / 推演 / 检索 / 缺口）", "", "| 槽 | 类别 | 内容 | P-id | 出处 | 状态 |", "|---|---|---|---|---|---|"]
        for it in pack["items"]:
            L.append(f"| {it['slot']} | {it['kind']} | {(it.get('value') or it.get('formula') or it.get('note') or '—')} | "
                     f"{it.get('pid') or '—'} | {it.get('src') or '—'} | {it.get('status')} |")
        L.append("")
    conf = [it for it in pack.get("items") or [] if it.get("candidates")]
    if conf:
        L += ["## 冲突候选（两侧并列，不裁决）", ""]
        for it in conf:
            L.append(f"**{it['slot']}**：{it.get('note') or it.get('value') or ''}")
            L.append("")
            L += ["| 候选值 | 出处 | 判定线索 |", "|---|---|---|"]
            for c in it["candidates"]:
                L.append(f"| {c['v']} | {c.get('src','—')} | {c.get('note','—')} |")
            L.append("")
    if pack.get("prior"):
        L += ["## 前章结论"] + [f"- {x}" for x in pack["prior"]] + [""]
    if pack.get("forbid"):
        L += ["## 禁写"] + [f"- {x}" for x in pack["forbid"]] + [""]
    if pack.get("rules"):
        L += ["## 禁令（写作时始终成立）"] + [f"{i+1}. {x}" for i, x in enumerate(pack["rules"])] + [""]
    return "\n".join(L)


def export_section_pack(project, section):
    """写出一份 md 快照；不依赖任何文件（值取自 db、形取自模板）。"""
    pack = get_section_pack(project, section)
    if pack.get("error"):
        return pack
    md = render_section_md(pack)
    d = PROJECTS / project / "节包-离线"
    d.mkdir(parents=True, exist_ok=True)
    f = d / f"节包-{section}.md"
    f.write_text(md, encoding="utf-8")
    return {"ok": True, "section": section, "file": str(f),
            "bytes": len(md.encode()), "lines": len(md.splitlines())}


# ---------------------------------------------------------------- 回改任务与冲突
def add_rev_task(project, section, reason, back_to="write", level="SYNC", pid=None, source="审核"):
    c = _db(project)
    cur = c.execute("""insert into rev_tasks(section,pid,back_to,level,reason,source,raised_at)
                       values(?,?,?,?,?,?,?)""",
                    (section, pid, back_to, level, reason, source,
                     datetime.datetime.now().isoformat(timespec="seconds")))
    c.commit()
    tid = cur.lastrowid
    c.close()
    return {"ok": True, "task_id": tid, "section": section, "back_to": back_to, "level": level}


def list_rev_tasks(project, section=None):
    dbp = PROJECTS / project / "报告上下文.db"
    if not dbp.exists():
        return {"tasks": [], "note": "db 不存在"}
    c = _db(project)
    q = """select id, section, back_to, level, reason, source, pid, raised_at
           from rev_tasks where status='open'"""
    args = ()
    if section:
        q += " and section=?"
        args = (section,)
    q += " order by section, id"
    rows = [{"task_id": r[0], "section": r[1], "back_to": r[2], "level": r[3],
             "reason": (r[4] or "")[:120], "source": r[5], "pid": r[6], "raised_at": r[7]}
            for r in c.execute(q, args)]
    c.close()
    return {"tasks": rows, "count": len(rows),
            "rule": "开工先处理 open 回改；SYNC 必改、REVIEW 送审、CAUSAL 核对"}


def close_rev_task(project, task_id, note=""):
    c = _db(project)
    c.execute("update rev_tasks set status='done', closed_at=?, note=? where id=?",
              (datetime.datetime.now().isoformat(timespec="seconds"), note, task_id))
    c.commit()
    n = c.total_changes
    c.close()
    return {"ok": bool(n), "task_id": task_id, "closed": bool(n)}


def get_conflicts(project, section):
    """冲突候选值：写作要「两侧并列 + 差额算清」，必须拿到结构化候选。"""
    dbp = PROJECTS / project / "报告上下文.db"
    if not dbp.exists():
        return {"section": section, "conflicts": [], "note": "db 不存在"}
    c = _db(project)
    out = []
    for r in c.execute("""select slot, value, reason, candidates, cited from slots
                          where section=? and status='conflict'""", (section,)):
        try:
            cand = json.loads(r[3]) if r[3] else []
        except Exception:
            cand = []
        out.append({"slot": r[0], "summary": (r[1] or "")[:160], "reason": (r[2] or "")[:160],
                    "candidates": cand, "sources": (r[4] or "")[:120],
                    "ready": len(cand) >= 2})
    c.close()
    return {"section": section, "conflicts": out,
            "rule": "两侧并列写；差额算清且口径闭合前不得选值；本节不裁决"}


def snapshot(project, note=""):
    c = _db(project)
    cur = c.execute("select * from slots order by section, slot")
    cols = [d[0] for d in cur.description]
    rows = [dict(zip(cols, r)) for r in cur]
    rid = datetime.datetime.now().strftime("run-%Y%m%d-%H%M%S")
    c.execute("insert into snapshots values(?,?,?,?,?,?)",
              (rid, datetime.datetime.now().isoformat(timespec="seconds"), "", project,
               json.dumps(rows, ensure_ascii=False), note))
    c.commit()
    c.close()
    return {"ok": True, "run_id": rid, "slots": len(rows)}


# ---------------------------------------------------------------- 留白（blanks）
# 待补标记上限从 60 放宽到 200：60 会静默漏登记长待补（5.3 曾 16 处正文 vs 15 条 blanks）
BLANK_PAT = re.compile(r"〔待补[:：]([^〕]{1,200})〕")
BLANK_PAT_STRICT = re.compile(r"〔待补[:：]([^〕]+)〕")   # 兜底：任何长度都算待补，用于校验是否漏登记


def _anchor(text):
    head = re.sub(r"\s+", "", text)[:40]
    return hashlib.sha1(head.encode()).hexdigest()[:12]


# ---------------------------------------------------------------- 正文读取 / 写后索引
# BODY 标记之间的内容才是正文；标记本身仍计入段号，保证 para_idx 与
# submit_draft 登记 blanks 时的 para_no 口径一致。
_BODY_MARK_RE = re.compile(r"<!--\s*BODY:START\s*-->(.*?)<!--\s*BODY:END\s*-->", re.S)
_BODY_START_RE = re.compile(r"<!--\s*BODY:START\s*-->")
_BODY_END_RE = re.compile(r"<!--\s*BODY:END\s*-->")

# 与 gen/score_restore.py 的 NUM 口径保持一致，并补上常见工程单位。
# 有单位才算「需要溯源的数字」；DN600、楼号、年份编号等不在此列。
_NUM_UNIT_RE = re.compile(
    r"(?<![\d.])(\d+(?:\.\d+)?)\s*"
    r"(万元|亿元|平方米|㎡|m²|公顷|MPa|kWh|kW|km|米|m|人|个|班|台|套|%|度|吨|年|月|天|层|处|项|座|间|℃|°|岁)"
)
_PID_CITE_RE = re.compile(r"〔(P-[0-9a-f]{6,})〕")
_CITED_REF_RE = re.compile(r"([^\s;；]+)#(\d+)")
_SENT_STOP = "。；"


def _write_dir(project):
    return PROJECTS / project / "teams" / "write"


def _section_body(text):
    """取正文区：有 BODY 标记取标记之间，否则整篇；去掉首尾换行。"""
    if not text:
        return ""
    m = _BODY_MARK_RE.search(text)
    body = m.group(1) if m else text
    return body.strip("\n")


def _body_sha256_text(text):
    return hashlib.sha256(_section_body(text).encode("utf-8")).hexdigest()[:16]


def _body_sha256(project, section):
    p = _write_dir(project) / f"{section}.md"
    if not p.exists():
        return None
    return _body_sha256_text(p.read_text(encoding="utf-8", errors="ignore"))


def _para_sha256_text(text):
    """段落规范化哈希：去空白后 sha256 前 16 位。

    与 body_sha256 区分：body 管整节快照，para 管段落级 human-owned 对齐。
    """
    norm = re.sub(r"\s+", "", str(text or "").strip())
    if not norm:
        return ""
    return hashlib.sha256(norm.encode("utf-8")).hexdigest()[:16]


def _body_paragraphs(text):
    """返回正文内容段（不含标题、表格、注释），段号与 fact_locations 一致。

    para_idx 按整篇非空行计数，BODY 标记本身也占段号；line_no 是 splitlines()
    的 0 基行号，供 patch 应用时精确改行。返回键：
    para_idx / line_no / text / anchor / para_sha256。
    """
    out = []
    idx = 0
    has_marks = bool(_BODY_MARK_RE.search(text or ""))
    in_body = not has_marks
    for line_no, line in enumerate((text or "").splitlines()):
        s = line.strip()
        if not s:
            continue
        idx += 1
        if _BODY_START_RE.search(s):
            in_body = True
            continue
        if _BODY_END_RE.search(s):
            in_body = False
            continue
        if not in_body:
            continue
        if s.startswith(("#", "|", "<!--")):
            continue                      # 标题/表格/注释不是正文段落
        out.append({"para_idx": idx, "line_no": line_no, "text": line,
                    "anchor": _anchor(line), "para_sha256": _para_sha256_text(line)})
    return out


def _numbered_body_lines(text):
    """兼容旧调用：返回 [(段号, 行文本)]。"""
    return [(p["para_idx"], p["text"]) for p in _body_paragraphs(text)]


def _sentence_of(line, start, end):
    """在一行内按中文句号/分号切句，返回包含 [start,end) 的句子及句首偏移。"""
    left = max(line.rfind(ch, 0, start) for ch in _SENT_STOP)
    left = left + 1 if left >= 0 else 0
    rights = [line.find(ch, end) for ch in _SENT_STOP]
    rights = [x for x in rights if x >= 0]
    right = min(rights) if rights else len(line)
    return line[left:right], left


def _pick_pid(sentence, num_start, num_end, base):
    """同一句内选离数字最近的 P-id；优先数字之后的引用。"""
    cites = [(m.start() + base, m.end() + base, m.group(1)) for m in _PID_CITE_RE.finditer(sentence)]
    if not cites:
        return None
    after = [c for c in cites if c[0] >= num_end]
    if after:
        return min(after, key=lambda c: c[0])[2]
    before = [c for c in cites if c[1] <= num_start]
    if before:
        return max(before, key=lambda c: c[1])[2]
    return cites[0][2]


# ---------------------------------------------------------------- 按节快照 / 段落状态
# P-id 对应的值上下文：编号 + 可选单位。P-id 引文先等长遮掉，避免把哈希里的
# 十六进制数字当成正文数值。
_VALUE_TOKEN_RE = re.compile(
    r"(?<![\d.])(\d+(?:\.\d+)?)\s*"
    r"(万元|亿元|平方米|㎡|m²|公顷|MPa|kWh|kW|km|米|m|人|个|班|台|套|%|度|吨|年|月|天|层|处|项|座|间|℃|°|岁)?"
)


def _pid_value_context(text):
    """返回 (pids, {pid: [(数值, 单位), ...]})；数值按同句最近 P-id 归属。"""
    text = text or ""
    masked = _PID_CITE_RE.sub(lambda m: " " * len(m.group(0)), text)
    pids = []
    ctx = collections.defaultdict(list)
    for m in _PID_CITE_RE.finditer(text):
        pid = m.group(1)
        pids.append(pid)
        sentence, sent_start = _sentence_of(text, m.start(), m.end())
        sent_masked = masked[sent_start:sent_start + len(sentence)]
        found = []
        for vm in _VALUE_TOKEN_RE.finditer(sent_masked):
            abs_start = sent_start + vm.start()
            abs_end = sent_start + vm.end()
            if _pick_pid(sentence, abs_start, abs_end, sent_start) == pid:
                found.append((vm.group(1), vm.group(2) or ""))
        if not found:
            # 同一句只有一个 P-id 时，句内数值都归它，避免因位置判断漏掉。
            sent_pids = {x.group(1) for x in _PID_CITE_RE.finditer(sentence)}
            if sent_pids == {pid}:
                found = [(vm.group(1), vm.group(2) or "")
                         for vm in _VALUE_TOKEN_RE.finditer(sent_masked)]
        ctx[pid].extend(found)
    for pid in list(ctx):
        ctx[pid] = list(dict.fromkeys(ctx[pid]))
    return pids, ctx


def classify_paragraph_change(old, new):
    """段落影响面分级。

    A = 值/单位/口径变化（才传播）；
    C = 仅引用集合变化（pids_added / pids_removed，只记 cited/uncited，不生成回改任务）；
    B = 无 P-id 变化的文本变化。
    """
    old = old or ""
    new = new or ""
    old_pids, old_ctx = _pid_value_context(old)
    new_pids, new_ctx = _pid_value_context(new)
    old_set, new_set = set(old_pids), set(new_pids)
    added = sorted(new_set - old_set)
    removed = sorted(old_set - new_set)
    value_changed = {}
    for pid in sorted(old_set & new_set):
        if old_ctx.get(pid, []) != new_ctx.get(pid, []):
            value_changed[pid] = {"old": old_ctx.get(pid, []),
                                  "new": new_ctx.get(pid, [])}
    if value_changed:
        reasons = []
        if added:
            reasons.append("新增 P-id：" + "、".join(added))
        if removed:
            reasons.append("删除 P-id：" + "、".join(removed))
        reasons.append("P-id 值/单位变化：" + "、".join(sorted(value_changed)))
        return {"class": "A", "changed_pids": sorted(value_changed),
                "pids_added": added, "pids_removed": removed,
                "value_changed": value_changed, "reasons": reasons}
    if added or removed:
        reasons = []
        if added:
            reasons.append("新增 P-id：" + "、".join(added))
        if removed:
            reasons.append("删除 P-id：" + "、".join(removed))
        return {"class": "C", "changed_pids": [], "pids_added": added,
                "pids_removed": removed, "value_changed": {},
                "reasons": reasons}
    return {"class": "B", "changed_pids": [], "pids_added": [], "pids_removed": [],
            "value_changed": {},
            "reasons": [] if old == new else ["无 P-id 值/单位变化"]}


def _now():
    return datetime.datetime.now().isoformat(timespec="seconds")


# ---------------------------------------------------------------- 版本层入口（P1/B3-B6）
# 解决「项目级版本库、探针、门禁」缺口的薄封装；实现在 version_store.py。
# 放在 _core 是为了让 gen/prd_acceptance.py 能直接 hasattr(_core, "tree_hash")。
def _version_store():
    """惰性加载 version_store，避免 _core ↔ version_store 循环导入。"""
    import version_store
    return version_store


def tree_hash(entries):
    """v0.5 §1.2 的 tree_hash；验收 P1-B3 直接调用本函数。"""
    return _version_store().tree_hash(entries)


# 兼容旧命名（验收器同时尝试 tree_hash / _tree_hash）。
_tree_hash = tree_hash


def version_checkpoint(project, message="checkpoint", author="system",
                       kind="checkpoint", meta=None):
    """版本层检查点：事件 → commit → gate_results（P1-B4/P4）。"""
    return _version_store().checkpoint_version(
        project, message=message, author=author, kind=kind, meta=meta)


def version_summary(project, include_dirty=False):
    """版本层摘要；供 pid_status / can_deliver 展示 HEAD 与 gate_results。"""
    return _version_store().version_summary(project, include_dirty=include_dirty)


def revert_last(project, author="owner", message="revert_last", force=False):
    """撤销最近一次变化并校验 file↔DB 一致（P1-B5/B6）。"""
    return _version_store().revert_last(
        project, author=author, message=message, force=force)


# 兼容验收器对 probe_revert_last 名称的探测。
def probe_revert_last(project, author="owner", message="revert_last"):
    return revert_last(project, author=author, message=message)


def approval_report(project):
    """逐节 approved / 有效判定 / 过期判定（P4-D1/D2，V6-H2 同口径）。"""
    return _version_store().approval_report(project)


def effective_verdict_summary(project):
    """A-EFFECTIVE-VERDICT 的机器可读摘要。"""
    rep = approval_report(project)
    return {"project": project, **rep.get("counts", {}),
            "stale_sections": [x.get("section")
                               for x in rep.get("stale_verdict_sections") or []],
            "failed_sections": [x.get("section")
                                for x in rep.get("failed_sections") or []],
            "unapproved_sections": [x.get("section")
                                    for x in rep.get("unapproved_sections") or []],
            "legacy_approved_sections": [x.get("section")
                                         for x in rep.get("legacy_approved_sections") or []]}


def _slot_value_hash(row):
    """与 gen/pid_probe.py::_value_hash 完全一致的槽位值哈希。

    统一口径后，write_slot 与 record_write 对同一次值变化会产生相同
    old/new hash，version events 才能安全去重。
    """
    if not row:
        return None
    value = str(row.get("value") if row.get("value") is not None else "").strip()
    unit = str(row.get("unit") if row.get("unit") is not None else "").strip()
    derived = str(row.get("derived_value")
                  if row.get("derived_value") is not None else "").strip()
    if not (value or derived):
        return None
    canon = json.dumps({"value": value, "unit": unit, "derived_value": derived},
                       ensure_ascii=False, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(canon.encode("utf-8")).hexdigest()


def _version_emit_event(c, project, entity_type, entity_id, event,
                        old_hash=None, new_hash=None, section=None, note=None,
                        old_value_json=None, new_value_json=None):
    """写版本层 events；失败写日志并返回可见错误，不影响调用方主流程。"""
    try:
        return {"ok": True, **dict(zip(
            ("event_id", "inserted"),
            _version_store().emit_event(
                c, entity_type, entity_id, event, old_hash=old_hash,
                new_hash=new_hash, section=section, note=note,
                old_value_json=old_value_json,
                new_value_json=new_value_json)))}
    except Exception as exc:  # noqa: BLE001 - 必须留痕并在返回值可见
        rec = _pid_probe_log_failure(project, "version_event", exc, section)
        return {"ok": False, "error": f"{type(exc).__name__}: {exc}",
                "logged": rec}


_SLOT_PAYLOAD_KEYS = ("section", "slot", "kind", "value", "unit", "pid",
                      "formula", "derived_id", "cited", "rule_id", "reason",
                      "gap_item", "gap_owner", "gap_stage", "scope", "trace",
                      "status", "candidates", "fact_key", "derived_value")


def _slot_row_dict(c, section, slot):
    """取槽位整行（供 write_slot 的事件 old_value_json 使用）。

    解决 P2-C1 缺口：只比较 old/new pid 无法还原值变更与删除前的完整槽位。
    """
    row = c.execute(
        "select " + ",".join(_SLOT_PAYLOAD_KEYS) +
        " from slots where section=? and slot=?", (section, slot)).fetchone()
    return dict(zip(_SLOT_PAYLOAD_KEYS, row)) if row else None


def _json_or_none(obj):
    if obj is None:
        return None
    return json.dumps(obj, ensure_ascii=False, sort_keys=True,
                      separators=(",", ":"))


_STATE_KEYS = ("section", "body_sha256", "approved_sha256", "last_actor",
               "updated_at", "approved_at", "reviewer")


def _section_state_row(c, section):
    row = c.execute(
        "select section, body_sha256, approved_sha256, last_actor, updated_at, "
        "approved_at, reviewer from section_state where section=?", (section,)
    ).fetchone()
    return dict(zip(_STATE_KEYS, row)) if row else None


def _set_section_state(c, section, body_sha256, actor, now=None):
    """只更新正文指纹与 last_actor；approved_* 由 approve_section 单独维护。"""
    now = now or _now()
    if _section_state_row(c, section):
        c.execute("update section_state set body_sha256=?, last_actor=?, updated_at=? "
                  "where section=?", (body_sha256, actor, now, section))
    else:
        c.execute("insert into section_state(section,body_sha256,approved_sha256,"
                  "last_actor,updated_at,approved_at,reviewer) values(?,?,?,?,?,?,?)",
                  (section, body_sha256, None, actor, now, None, None))


def _load_section_paragraphs(c, section):
    keys = ("para_idx", "anchor", "para_sha256", "owner", "human_owned", "updated_at")
    rows = c.execute("select para_idx,anchor,para_sha256,owner,human_owned,updated_at "
                     "from section_paragraphs where section=? order by para_idx",
                     (section,))
    return [dict(zip(keys, r)) for r in rows]


def _insert_after_line(old_paras, i1):
    """diff 的插入位置：返回 0 基行号，None 表示需按 BODY:START 解析。"""
    if not old_paras:
        return None
    if i1 <= 0:
        return (old_paras[0].get("line_no") or 0)
    if i1 >= len(old_paras):
        return (old_paras[-1].get("line_no") or 0) + 1
    return (old_paras[i1 - 1].get("line_no") or 0)


def _diff_paragraphs(old_paras, new_paras):
    """按段落哈希序列对齐，返回 (hunks, equal_pairs)。

    hunk: {action: replace|insert|delete, old: 段落或 None, new: 段落或 None,
           after_line: 仅 insert}
    """
    old_hashes = [p.get("para_sha256") or _para_sha256_text(p.get("text"))
                  for p in old_paras]
    new_hashes = [p.get("para_sha256") or _para_sha256_text(p.get("text"))
                  for p in new_paras]
    sm = difflib.SequenceMatcher(a=old_hashes, b=new_hashes, autojunk=False)
    hunks, equal_pairs = [], []
    for tag, i1, i2, j1, j2 in sm.get_opcodes():
        if tag == "equal":
            for k in range(i2 - i1):
                equal_pairs.append((old_paras[i1 + k], new_paras[j1 + k]))
            continue
        if tag == "replace":
            n = min(i2 - i1, j2 - j1)
            for k in range(n):
                hunks.append({"action": "replace", "old": old_paras[i1 + k],
                              "new": new_paras[j1 + k]})
            for k in range(n, i2 - i1):
                hunks.append({"action": "delete", "old": old_paras[i1 + k],
                              "new": None})
            for k in range(n, j2 - j1):
                hunks.append({"action": "insert", "old": None,
                              "new": new_paras[j1 + k],
                              "after_line": _insert_after_line(old_paras, i1)})
        elif tag == "insert":
            for k in range(j2 - j1):
                hunks.append({"action": "insert", "old": None,
                              "new": new_paras[j1 + k],
                              "after_line": _insert_after_line(old_paras, i1)})
        elif tag == "delete":
            for k in range(i2 - i1):
                hunks.append({"action": "delete", "old": old_paras[i1 + k],
                              "new": None})
    return hunks, equal_pairs


def _apply_hunks(old_text, hunks):
    """把选中的 hunk 应用到旧正文；未选中的段保持原样。"""
    lines = (old_text or "").splitlines()
    replace_at, delete_at = {}, set()
    inserts_after = collections.defaultdict(list)
    for h in hunks:
        action = h.get("action")
        if action in ("replace", "delete"):
            old = h.get("old") or {}
            line_no = old.get("line_no")
            if line_no is None:
                continue
            if action == "replace":
                replace_at[line_no] = (h.get("new") or {}).get("text", "")
            else:
                delete_at.add(line_no)
        elif action == "insert":
            after_line = h.get("after_line")
            if after_line is None:
                after_line = -1
                for i, line in enumerate(lines):
                    if _BODY_START_RE.search(line):
                        after_line = i
                        break
            inserts_after[after_line].append((h.get("new") or {}).get("text", ""))

    def _insert_block(texts, prev_line):
        block = []
        for text in texts:
            if block:
                block.append("")
            block.append(text)
        if block and prev_line is not None and prev_line.strip():
            block.insert(0, "")
        return block

    out = []
    out.extend(_insert_block(inserts_after.get(-1, []), None))
    for i, line in enumerate(lines):
        if i in replace_at:
            out.append(replace_at[i])
        elif i not in delete_at:
            out.append(line)
        if i in inserts_after:
            out.extend(_insert_block(inserts_after[i], lines[i]))
    if len(lines) in inserts_after:
        out.extend(_insert_block(inserts_after[len(lines)],
                                 lines[-1] if lines else None))
    final = "\n".join(out)
    if old_text.endswith("\n") and not final.endswith("\n"):
        final += "\n"
    return final


def _compose_edit_text(old_text, new_text):
    """允许 human-edit 只给正文片段；已有 BODY 标记时自动包回去。"""
    new_text = new_text or ""
    if _BODY_MARK_RE.search(new_text):
        return new_text if new_text.endswith("\n") else new_text + "\n"
    if _BODY_MARK_RE.search(old_text):
        return ("<!-- BODY:START -->\n" + new_text.strip("\n") +
                "\n<!-- BODY:END -->\n")
    return new_text


def _attach_old_paragraph_text(c, section, old_paras, old_text):
    """给 DB 段落补上旧正文，供 classify_paragraph_change 使用。

    section_paragraphs 按约定只存哈希/锚点，不存正文。正常人工改稿时旧正文
    还在文件里；外部编辑器已改过文件时，用本节旧 fact_locations 的 snippet
    作为值上下文回退。仍无法恢复的段保持空串（会偏向 A 类，宁可多报）。
    """
    file_map = {q["para_idx"]: q for q in _body_paragraphs(old_text)}
    hints = collections.defaultdict(list)
    for para_idx, snippet in c.execute(
            "select para_idx, snippet from fact_locations where section=? "
            "and snippet is not null and snippet<>''", (section,)):
        if snippet and snippet not in hints[para_idx]:
            hints[para_idx].append(snippet)
    for p in old_paras:
        para_idx = p.get("para_idx")
        cand = file_map.get(para_idx)
        if cand is not None:
            # patch 应用需要旧正文在当前文件中的行号；正常改稿时哈希一致。
            if p.get("line_no") is None:
                p["line_no"] = cand.get("line_no")
            if not p.get("text") and _para_sha256_text(cand["text"]) == p.get("para_sha256"):
                p["text"] = cand["text"]
        if not p.get("text") and hints.get(para_idx):
            p["text"] = " ".join(hints[para_idx])
    return old_paras


def _section_change_snapshot(c, section, old_text=""):
    """正文改写前，抓本节将被替换的派生行（P1-B6 revert 精确回滚用）。

    只抓「本次变更实体」的相关行，不是每次 commit 的全量表；用于让 revert
    不依赖可变的索引重建算法，保证 fact_locations/table_cell_locations/
    section_paragraphs/blanks 行数与内容回到改写前。
    同时记录 BODY 标记前后的原文（_file_prefix/_file_suffix），revert 可
    还原字节级文件，而不只是 BODY 区哈希。
    """
    def rows(sql, keys):
        return [dict(zip(keys, r)) for r in c.execute(sql, (section,))]

    state_cols = ("section", "body_sha256", "approved_sha256", "last_actor",
                  "updated_at", "approved_at", "reviewer", "approval_source")
    has_source = "approval_source" in {r[1] for r in c.execute(
        "PRAGMA table_info(section_state)")}
    state_sql = ("select " + ", ".join(state_cols) + " from section_state "
                 "where section=?")
    state_rows = rows(state_sql, state_cols) if has_source else [
        dict(zip(state_cols[:7], r)) for r in c.execute(
            "select " + ", ".join(state_cols[:7]) + " from section_state "
            "where section=?", (section,))]
    start_mark, end_mark = "<!-- BODY:START -->", "<!-- BODY:END -->"
    a = old_text.find(start_mark)
    b = old_text.find(end_mark)
    prefix = old_text[:a] if a >= 0 else ""
    suffix = old_text[b + len(end_mark):] if b >= 0 else ""
    return {
        "_file_prefix": prefix,
        "_file_suffix": suffix,
        "_fact_locations": rows(
            "select pid,chapter,section,para_idx,char_off,snippet "
            "from fact_locations where section=?",
            ("pid", "chapter", "section", "para_idx", "char_off", "snippet")),
        "_table_cell_locations": rows(
            "select section,block_id,row_uid,col_idx,pid,value,snippet,row_sha256,updated_at "
            "from table_cell_locations where section=?",
            ("section", "block_id", "row_uid", "col_idx", "pid", "value",
             "snippet", "row_sha256", "updated_at")),
        "_section_paragraphs": rows(
            "select section,para_idx,anchor,para_sha256,owner,human_owned,updated_at "
            "from section_paragraphs where section=?",
            ("section", "para_idx", "anchor", "para_sha256", "owner",
             "human_owned", "updated_at")),
        "_section_state": state_rows,
        "_blanks": rows(
            "select gap_id,chapter,section,para_no,anchor,need,status,value,source,"
            "raised_at,closed_at,blocking from blanks where section=?",
            ("gap_id", "chapter", "section", "para_no", "anchor", "need",
             "status", "value", "source", "raised_at", "closed_at", "blocking")),
    }


def _sync_section_write(project, section, final_text, actor="ai",
                        human_changes=False, old_paras=None, new_paras=None):
    """写盘并同步 section_state / section_paragraphs。

    human_changes=False：新增/修改段 owner=actor，human_owned=0；
    human_changes=True ：新增/修改段 owner='human'，human_owned=1。
    未变化段保留原 owner 与 human_owned。
    """
    d = _write_dir(project)
    d.mkdir(parents=True, exist_ok=True)
    fp = d / f"{section}.md"
    old_text = fp.read_text(encoding="utf-8", errors="ignore") if fp.exists() else ""
    c = _db(project)
    if old_paras is None:
        old_paras = _load_section_paragraphs(c, section)
        if not old_paras:
            old_paras = [dict(p, owner="ai", human_owned=0, updated_at=None)
                         for p in _body_paragraphs(old_text)]
    _attach_old_paragraph_text(c, section, old_paras, old_text)
    if new_paras is None:
        new_paras = _body_paragraphs(final_text)
    hunks, equal_pairs = _diff_paragraphs(old_paras, new_paras)
    now = _now()
    old_body_sha = _body_sha256_text(old_text) if old_text else None
    body_sha = _body_sha256_text(final_text)
    fp.write_text(final_text, encoding="utf-8")

    equal_map = {}
    for old, new in equal_pairs:
        equal_map[(new["para_idx"], new["para_sha256"])] = (
            old.get("owner") or "ai", int(old.get("human_owned") or 0),
            old.get("updated_at"))
    rows = []
    for np in new_paras:
        key = (np["para_idx"], np["para_sha256"])
        if key in equal_map:
            owner, human, upd = equal_map[key]
        elif human_changes:
            owner, human, upd = "human", 1, now
        else:
            owner, human, upd = actor, 0, now
        rows.append((section, np["para_idx"], np["anchor"], np["para_sha256"],
                     owner, human, upd))

    # 正文改写前的本节派生行快照；只有正文真的变了才抓（避免无谓开销）。
    snapshot = (_section_change_snapshot(c, section, old_text)
                if old_body_sha != body_sha else None)
    _set_section_state(c, section, body_sha, actor, now)
    c.execute("delete from section_paragraphs where section=?", (section,))
    c.executemany("insert into section_paragraphs(section,para_idx,anchor,para_sha256,"
                  "owner,human_owned,updated_at) values(?,?,?,?,?,?,?)", rows)
    # P2-C1：正文变化事件。值/引用事件由 write_slot / record_write 负责；
    # 这里只记「正文确实变了」，供 probe_history 与 revert 分类。
    # old_value_json 带本节旧派生行，revert 可精确恢复（P1-B6）。
    version_event = None
    if old_body_sha != body_sha:
        version_event = _version_emit_event(
            c, project, "section", section, "body_changed",
            old_hash=old_body_sha, new_hash=body_sha, section=section,
            note=f"{actor} 写入正文（{len(hunks)} 个段落 hunk）",
            old_value_json=_json_or_none(snapshot))
    c.commit()
    state = _section_state_row(c, section)
    c.close()
    return {"old_text": old_text, "new_text": final_text, "body_sha256": body_sha,
            "old_body_sha256": old_body_sha, "version_event": version_event,
            "old_snapshot": snapshot,
            "hunks": hunks, "equal_pairs": equal_pairs, "paragraph_rows": rows,
            "state": state, "now": now}


def _register_blanks(project, section, text, chapter):
    """交稿时登记留白；口径与旧 submit_draft 完全一致。"""
    c = _db(project)
    c.execute("delete from blanks where section=? and status='open'", (section,))
    c.execute("delete from blank_feedback where section=? and status='pending'",
              (section,))
    paras = [p for p in (text or "").split("\n") if p.strip()]
    n = 0
    seen = {}
    now = _now()
    for i, para in enumerate(paras, 1):
        _all_marks = BLANK_PAT_STRICT.findall(para)
        _handled = BLANK_PAT.findall(para)
        if len(_all_marks) != len(_handled):
            _pid_probe_log_failure(project, "blank_pattern_mismatch", Exception("blank length mismatch"), section)
        for m in BLANK_PAT.finditer(para):
            raw = m.group(1).strip()
            # 中文占位/无编号 → 唯一编号 W-<节>-<nn>，原文保留在 need
            if not re.match(r"^(G|W|AP)-[A-Za-z0-9]", raw):
                seen[section] = seen.get(section, 0) + 1
                gid, need_text = f"W-{section}-{seen[section]:02d}", raw
            else:
                gid, need_text = raw, raw
            blocking = 1 if gid.startswith("G-") else 0
            if gid.startswith("W-"):
                c.execute("""insert into blank_feedback(gap_id,chapter,section,para_no,
                             need,status,raised_at) values(?,?,?,?,?,'pending',?)""",
                          (gid, chapter, section, i, need_text, now))
            c.execute("""insert into blanks(gap_id,chapter,section,para_no,anchor,need,
                         status,raised_at,blocking) values(?,?,?,?,?,?,'open',?,?)""",
                      (gid, chapter, section, i, _anchor(para), need_text, now, blocking))
            n += 1
    c.commit()
    c.close()
    return n


def _impact_add_task(c, section, level, reason, pid=None, source="classify"):
    """同 section+level+reason 且 open 已存在则跳过。"""
    exists = c.execute("select id from rev_tasks where section=? and level=? and "
                       "reason=? and status='open' limit 1",
                       (section, level, reason)).fetchone()
    if exists:
        return None, exists[0]
    cur = c.execute("""insert into rev_tasks(section,pid,back_to,level,reason,source,raised_at)
                       values(?,?,?,?,?,?,?)""",
                    (section, pid, "write", level, reason, source, _now()))
    return cur.lastrowid, None


def _pid_factkey_1to1(c, pids):
    """L3: 只映射 1:1 的 pid↔fact_key；多 pid 的 fact_key 不猜。"""
    pids = [p for p in (pids or []) if p]
    if not pids:
        return {}
    q = ",".join("?" * len(pids))
    groups = collections.defaultdict(set)
    for pid, fk in c.execute(
            f"select pid,fact_key from slots where pid in ({q}) "
            "and fact_key is not null and fact_key<>''", pids):
        groups[fk].add(pid)
    fks = list(groups)
    if fks:
        fq = ",".join("?" * len(fks))
        # 关键：必须按全库判断这个 fact_key 是否只有一个 pid；
        # 只看本次请求的 pids 会把“普通教室”等多 pid 事实误判成 1:1。
        for pid, fk in c.execute(
                f"select pid,fact_key from slots where fact_key in ({fq}) "
                "and pid is not null and pid<>''", fks):
            groups[fk].add(pid)
    return {next(iter(ps)): fk for fk, ps in groups.items() if len(ps) == 1}


def _deps_sections_2hop(c, section, pids=None):
    """deps 上 2 层双向 BFS。

    pids 给定时只走"与变更 pid 相关"的边（param_name 命中 pid），
    并且不再把整张 derived 边表当作可达图——避免一行改动扫全篇。
    L3：额外把 1:1 fact_key 映射到的 resolved 模板边并入；多 pid 的
    fact_key（普通教室/建设用地两组）不并入，避免把标准和实际值合错。
    """
    if pids:
        like = " or ".join(["param_name like ?"] * len(pids))
        args = [f"%{p}%" for p in pids]
        rows = c.execute(
            f"select section_from, section_to from deps "
            f"where coalesce(section_from,'')<>'' and coalesce(section_to,'')<>'' "
            f"and ({like})", args).fetchall()
        edges = [(r[0], r[1]) for r in rows]
        fks = sorted(set(_pid_factkey_1to1(c, pids).values()))
        if fks:
            ph = ",".join("?" * len(fks))
            trows = c.execute(
                f"select section_from, section_to from deps "
                f"where status='resolved' "
                f"and coalesce(section_from,'')<>'' and coalesce(section_to,'')<>'' "
                f"and (parent in ({ph}) or child in ({ph}))",
                fks + fks).fetchall()
            edges += [(r[0], r[1]) for r in trows]
        edges = list(dict.fromkeys(edges))
    else:
        rows = c.execute(
            "select section_from, section_to from deps "
            "where coalesce(section_from,'')<>'' and coalesce(section_to,'')<>'' "
            "and status in ('resolved','derived')").fetchall()
        edges = [(r[0], r[1]) for r in rows]
    visited, frontier, hits = {section}, {section}, set()
    for _ in range(2):
        nxt = set()
        for a, b in edges:
            if a in frontier:
                nxt.add(b)
            if b in frontier:
                nxt.add(a)
        nxt -= visited
        hits |= nxt
        visited |= nxt
        frontier = nxt
        if not nxt:
            break
    return sorted(hits)

def _emit_impact_events(c, project, section, change_infos, a_pids):
    """P2-C1：把分类结果写成版本层事件。

    - C 类：pids_added → cited，pids_removed → uncited（不生成回改任务）；
    - A 类：正文值/单位/口径变化 → value_changed（source='body'，与槽位事件区分）。
    事件先落 events（commit_id=''），由下一次 checkpoint 收编。
    """
    c_added, c_removed, a_ctx = set(), set(), {}
    for ch in change_infos:
        cls = ch.get("classify") or {}
        level = ch.get("class") or cls.get("class")
        if level == "C":
            c_added.update(cls.get("pids_added") or [])
            c_removed.update(cls.get("pids_removed") or [])
        elif level == "A":
            for pid, vals in (cls.get("value_changed") or {}).items():
                a_ctx[pid] = vals
    results = []
    for pid in sorted(c_added):
        row = c.execute("select value,unit,derived_value from slots where pid=? limit 1",
                        (pid,)).fetchone()
        h = _slot_value_hash({"value": row[0], "unit": row[1],
                              "derived_value": row[2]}) if row else None
        results.append(_version_emit_event(
            c, project, "pid", pid, "cited", old_hash=h, new_hash=h,
            section=section, note="仅新增正文引用（不算值变更，不生成任务）"))
    for pid in sorted(c_removed):
        row = c.execute("select value,unit,derived_value from slots where pid=? limit 1",
                        (pid,)).fetchone()
        h = _slot_value_hash({"value": row[0], "unit": row[1],
                              "derived_value": row[2]}) if row else None
        results.append(_version_emit_event(
            c, project, "pid", pid, "uncited", old_hash=h, new_hash=h,
            section=section, note="移除正文引用（不生成任务）"))
    for pid in sorted(a_pids):
        vals = a_ctx.get(pid) or {}
        old_ctx = vals.get("old") if isinstance(vals, dict) else None
        new_ctx = vals.get("new") if isinstance(vals, dict) else None
        old_h = hashlib.sha256(_json_or_none(old_ctx).encode("utf-8")).hexdigest() \
            if old_ctx is not None else None
        new_h = hashlib.sha256(_json_or_none(new_ctx).encode("utf-8")).hexdigest() \
            if new_ctx is not None else None
        results.append(_version_emit_event(
            c, project, "pid", pid, "value_changed",
            old_hash=old_h, new_hash=new_h, section=section,
            note="正文值/单位/口径变化（A 类，触发传播）",
            old_value_json=_json_or_none({"source": "body", "pid": pid,
                                          "section": section, "context": old_ctx}),
            new_value_json=_json_or_none({"source": "body", "pid": pid,
                                          "section": section, "context": new_ctx})))
    return results


def _log_impact_tasks(project, section, change_infos):
    """按 D 段规则登记 SYNC / CAUSAL / REVIEW；返回新增与跳过明细。"""
    a_pids = set()
    has_b = False
    has_c = False
    for ch in change_infos:
        cls = ch.get("classify") or {}
        level = ch.get("class") or cls.get("class")
        if level == "A":
            a_pids.update(cls.get("changed_pids") or [])
        elif level == "B":
            has_b = True
        elif level == "C":
            has_c = True

    c = _db(project)

    # 值未变不得传播（2026-12-04）：只对"本次写入确实 value_changed"的 pid 生成任务
    def _really_changed(pid):
        try:
            row = c.execute("select event from pid_events where pid=? order by id desc limit 1", (pid,)).fetchone()
            return bool(row) and row[0] == "value_changed"
        except Exception:
            return True   # 查不到时保守放行，避免漏传播
    a_pids = {x for x in a_pids if _really_changed(x)}
    if not a_pids and not has_b:
        return {"class": "C" if has_c else "none", "rev_tasks": [], "skipped": []}
    events = _emit_impact_events(c, project, section, change_infos, a_pids)
    if not a_pids and not has_b:
        c.commit()
        c.close()
        return {"class": "C" if has_c else "none", "rev_tasks": [],
                "skipped": [], "events": events}

    tasks, skipped = [], []

    def add(sec, level, reason, pid=None):
        tid, existing = _impact_add_task(c, sec, level, reason, pid=pid)
        item = {"section": sec, "level": level, "reason": reason, "pid": pid}
        if tid is None:
            skipped.append({**item, "existing_task_id": existing})
        else:
            tasks.append({**item, "task_id": tid})

    sync_pids = collections.defaultdict(set)
    causal_pids = collections.defaultdict(set)
    for pid in sorted(a_pids):
        # 1) 其他节对同一 pid 的正文引用 → SYNC（按节合并，一条任务带 pid 列表）
        refs = [r[0] for r in c.execute(
            "select distinct section from fact_locations where pid=? and section<>? "
            "union select distinct section from table_cell_locations where pid=? and section<>? "
            "order by section", (pid, section, pid, section)) if r[0]]
        for sec in refs:
            sync_pids[sec].add(pid)
        # 2) deps：按当前 pid 单独查，按节合并一条 CAUSAL
        for sec in _deps_sections_2hop(c, section, pids=[pid]):
            if sec != section:
                causal_pids[sec].add(pid)
        # 3) slots.formula 直接引用该 pid 的派生槽位所在节
        formula_secs = [r[0] for r in c.execute(
            "select distinct section from slots where section<>? and formula is not null "
            "and formula<>'' and formula like ? order by section", (section, f"%{pid}%"))
            if r[0]]
        for sec in formula_secs:
            if sec != section:
                causal_pids[sec].add(pid)
    for sec in sorted(sync_pids):
        pids = ",".join(sorted(sync_pids[sec]))
        add(sec, "SYNC", "A 类事实变化：被修改事实被本节引用，需同步", pid=pids)
    for sec in sorted(causal_pids):
        if sec in sync_pids:
            continue
        pids = ",".join(sorted(causal_pids[sec]))
        add(sec, "CAUSAL", "A 类事实变化：经 deps/派生公式波及本节", pid=pids)
    # 4) B 类：当前节一条 REVIEW
    if has_b:
        add(section, "REVIEW", "B 类表述变化，请判断跨章一致性")

    c.commit()
    c.close()
    overall = "A" if a_pids else "B"
    return {"class": overall, "rev_tasks": tasks, "skipped": skipped,
            "events": events}


_CITE_OK = re.compile(
    r"〔\d{4}〕\s*\d+\s*号|京[\w一-龥]{0,6}〔\d{4}〕\d+号"      # 政策文号
    r"|GB\s?\d{4,5}|DB11/T\s?\d+|建标〔\d{4}〕\d+号"            # 标准号
    r"|批次-\d+#\d+"                                              # 材料定位
    r"|检索[·・]\s*来源")                                           # 检索来源标注
_DATE_ONLY = re.compile(
    r"^\d{4}\s*年(\d{1,2}\s*月)?(\d{1,2}\s*日)?$"      # 2025年 / 2025年1月
    r"|^\d{1,2}\s*月(\d{1,2}\s*日)?$"                    # 1月 / 1月1日
    r"|^\d+(?:\.\d+)+\s*[项节章节]?$")                    # 2.1 项 / 1.2 节（编号）


def _log_unsourced_review(project, section, unsourced):
    """正文有带单位数字但找不到已登记 P-id 时，登记一条 REVIEW。"""
    if not unsourced:
        return None
    reason = "正文存在无源数字，需补 P-id 引用或留白"
    c = _db(project)
    exists = c.execute("select id from rev_tasks where section=? and level='REVIEW' "
                       "and reason=? and status='open' limit 1",
                       (section, reason)).fetchone()
    if exists:
        c.close()
        return {"task_id": exists[0], "skipped": True,
                "count": len(unsourced)}
    note = "；".join(f"段{u['para_idx']} {u['number']}（{u['kind']}）"
                    for u in unsourced[:5])
    cur = c.execute("""insert into rev_tasks(section,pid,back_to,level,reason,source,
                       raised_at,note) values(?,?,?,?,?,?,?,?)""",
                    (section, None, "write", "REVIEW", reason,
                     "post_write_refresh", _now(), note))
    c.commit()
    tid = cur.lastrowid
    c.close()
    return {"task_id": tid, "skipped": False, "count": len(unsourced), "note": note}


def _paragraph_text_map(project, section):
    p = _write_dir(project) / f"{section}.md"
    if not p.exists():
        return {}
    return {q["para_idx"]: q["text"]
            for q in _body_paragraphs(p.read_text(encoding="utf-8", errors="ignore"))}


def _sync_human_owned_mirror(project, section, rows):
    """YAML 仅作人类可读镜像，不含 body_sha256，不参与任何判定。"""
    owned = [r for r in rows if int(r[5] or 0)]
    p = _human_owned_path(project, section)
    if not owned:
        if p.exists():
            try:
                p.unlink()
            except OSError:
                pass
        return None
    texts = _paragraph_text_map(project, section)
    entries = [{"anchor": r[2], "para_idx": r[1], "updated_at": r[6],
                "preview": _preview(texts.get(r[1], ""))} for r in owned]
    obj = {"section": section, "updated_at": _now(), "authoritative": False,
           "body_sha256": _body_sha256(project, section),
           "note": "只读镜像；判定以 DB section_state/section_paragraphs 为准",
           "anchors": [e["anchor"] for e in entries], "paragraphs": entries}
    return _save_human_owned(project, section, obj)


def _source_snippets_for_section(c, section):
    """从 slots.cited 的『批次-XX#段号』定位 materials 原文，返回 {pid: [text, ...]}。

    cite 里的 `#N` 是 materials.para_no；同一 pid 可能命中多行（供水/供电等）。
    材料表不存在时返回空，不影响数字索引本身。
    """
    out = collections.defaultdict(list)
    try:
        rows = list(c.execute(
            "select pid, cited from slots where pid is not null "
            "and cited is not null and cited<>''", ()))
        for pid, cited in rows:
            for batch, para in _CITED_REF_RE.findall(cited or ""):
                try:
                    para_no = int(para)
                except ValueError:
                    continue
                for (text,) in c.execute(
                        "select text from materials where batch_id=? and para_no=?",
                        (batch, para_no)):
                    if text and text not in out[pid]:
                        out[pid].append(text)
    except sqlite3.OperationalError:
        return {}
    return out


def _pick_snippet(candidates, token, number, fallback):
    """优先选包含「数字+单位」的源摘录，其次只含数字的，最后退回正文句。"""
    def _norm(x):
        return re.sub(r"\s+", "", x or "")

    for needle in (_norm(token), _norm(number)):
        if not needle:
            continue
        for s in candidates:
            if not s or needle not in _norm(s):
                continue
            if len(s) <= 500:
                return s
            i = s.find(number) if number and number in s else 0
            start = max(0, i - 150)
            return s[start:start + 500]
    return fallback



# ---------- 提交闸门：无源数字（2026-12-04） ----------
_NUM_UNIT_RE_G = re.compile(r"\d+(?:\.\d+)?\s*(?:万元|亿元|平方米|㎡|人|个|班|台|套|%|米|吨|间|层|个月)")

def scan_unsourced_numbers(project, text):
    """返回无源带单位数字清单。判定：句内有 P-id，或含算式(=/推算/合计/之和)，
    或含标准号/文号/材料定位（GB|DB11|〔20xx〕x号|批次-x#）→ 视为有源。"""
    db = _db(project)
    known = {r[0] for r in db.execute("select pid from slots where pid is not null")}
    db.close()
    out = []
    for line in (text or "").splitlines():
        st = line.strip()
        if not st or st.startswith(("#", "|", "<!--")):
            continue
        for m in _NUM_UNIT_RE_G.finditer(line):
            seg = line[max(0, m.start() - 60):m.end() + 60]
            if "〔P-" in seg:
                pid = re.search(r"〔(P-[0-9a-f]+)〕", seg)
                if pid and pid.group(1) in known:
                    continue
            if re.search(r"=\s*|推算|合计|之和|标准应设|校核值", seg):
                continue
            if re.search(r"GB\s?\d|DB11/?T?\s?\d|〔20\d{2}〕\s*\d+\s*号|批次-\d+#|表\s?\d+-\d+|检索·来源|检索来源|公报", seg):
                continue
            out.append({"number": m.group(0).strip(), "snippet": re.sub(r"\s+", " ", seg)[:120]})
    return out


# ---------- 判据挂载（2026-12-04）：按 形包/判据注册表.yaml 的 submit 级判据强制执行 ----------
_LAST_GATE_ADVISORIES = []


def _run_submit_gates(project, section, text):
    """返回 blocker 失败；advisory 写入 _LAST_GATE_ADVISORIES，不阻断。"""
    global _LAST_GATE_ADVISORIES
    _LAST_GATE_ADVISORIES = []
    import yaml as _y
    reg = pathlib.Path(__file__).resolve().parent.parent / "判据注册表.yaml"
    if not reg.exists():
        return []
    data = _y.safe_load(reg.read_text(encoding="utf-8")) or {}
    import _gates
    known = set()
    table_cell_count = None
    blank_count = None
    preflight = None
    ctx_error = None
    try:
        c = _db(project)
        known = {r[0] for r in c.execute("select pid from slots where pid is not null")}
        table_cell_count = c.execute(
            "select count(*) from table_cell_locations where section=?", (section,)).fetchone()[0]
        blank_count = c.execute(
            "select count(*) from blanks where section=? and status='open'", (section,)).fetchone()[0]
        row = c.execute("select body_sha256,checked_at,open_tasks,body_stale "
                        "from section_preflight where section=?", (section,)).fetchone()
        if row:
            preflight = {"body_sha256": row[0], "checked_at": row[1],
                         "open_tasks": row[2], "body_stale": row[3]}
        c.close()
    except Exception as exc:  # noqa: BLE001 - P1-2：门禁上下文失败不得静默
        rec = _pid_probe_log_failure(project, "_run_submit_gates.context", exc, section)
        ctx_error = {"gate": "SYS-GATE-CONTEXT", "level": "blocker",
                     "reason": "gate_context_load_failed",
                     "error": f"{type(exc).__name__}: {exc}",
                     "logged": rec,
                     "hint": "门禁上下文读取失败，按 fail-closed 拦截；查看 评估/probe-gate.log"}
    ctx = {"project": project,
           "section": section,
           "known_pids": known,
           "table_cell_count": table_cell_count,
           "blank_count": blank_count,
           "preflight": preflight,
           "submitted_sha256": _body_sha256_text(text),
           "scan_unsourced": lambda: scan_unsourced_numbers(project, text)}
    failed = []
    if ctx_error:
        failed.append(ctx_error)
    for g in data.get("gates") or []:
        if g.get("mount") != "submit":
            continue
        fn = getattr(_gates, str(g.get("impl", "")).split(".")[-1], None)
        if not fn:
            continue
        blocked, payload = fn(text, ctx)
        if blocked:
            rec = {"gate": g["id"], "name": g.get("name"),
                   "version": g.get("version"), "level": g.get("level"), **payload}
            if g.get("level") == "blocker":
                failed.append(rec)
            else:
                _LAST_GATE_ADVISORIES.append(rec)
    return failed


def _canon_cells(cells):
    """规范化单元格：trim + 折叠空白，避免格式微调引起哈希变化。"""
    return [re.sub(r"\s+", " ", c).strip() for c in cells]


def _parse_tables(text):
    """返回 [(block_id, [cells...])]，block_id 按表序号 T1/T2…"""
    out, cur, seq = [], [], 0
    for line in (text or "").splitlines():
        st = line.strip()
        if st.startswith("|"):
            if re.match(r"^\|[\s\-:|]+\|$", st):
                continue
            cur.append(_canon_cells(st.strip("|").split("|")))
        else:
            if cur:
                seq += 1
                out.append((f"T{seq}", cur))
                cur = []
    if cur:
        seq += 1
        out.append((f"T{seq}", cur))
    return out


def _row_uid(table_key, cells):
    """L3: 用表头内容签名做表身份，不用 T# 表序号。

    T# 在插入/删除一张表时会整体移位，导致后续表所有 row_uid 变化；
    表头内容在同表不变时稳定。重复行仍由调用方的 occurrence 消歧。
    """
    import hashlib as _h
    return _h.sha256((table_key + "|" + "|".join(cells)).encode("utf-8")).hexdigest()[:16]


def _table_row_pid_resolver(c, section):
    """索引侧回填表格行 pid：正文表行不写〔P-…〕，pid 从抽取侧 slots 取。

    行与槽的对应不依赖 markdown 行号（行移动不应产生变化），只看行内容：
      1. 单元格与槽名完全相同；
      2. 规范化槽名与单元格相同（如“体育用地（m2）”对应“体育用地”）；
      3. 行内文字标签出现在槽位值中（如“建筑用地（基底）”对应“用地统计表”）；
      4. 无文字标签的数值行，数值组合唯一命中槽位值（如表 3-2）。
    多条槽位同时命中时不猜，返回 None，保持“无 pid 行 → REVIEW”的旧口径。
    """
    slots, seen = [], set()
    for slot, pid, value in c.execute(
            "select slot,pid,value from slots where section=? and pid is not null and pid<>'' "
            "order by rowid desc", (section,)):
        slot = str(slot or "")
        if not slot or slot in seen:
            continue
        seen.add(slot)
        slots.append((slot, pid, str(value or "")))
    if not slots:
        return lambda cells: None
    by_norm = collections.defaultdict(list)
    for slot, pid, _value in slots:
        key = normalize_fact_key(slot)
        if key:
            by_norm[key].append((slot, pid))

    def _one(cands):
        pids = {p for _s, p in cands}
        return next(iter(pids)) if len(pids) == 1 else None

    def resolve(cells):
        exact = [(s, p) for s, p, _v in slots if s in cells]
        if exact:
            return _one(exact)
        norm = []
        for cell in cells:
            key = normalize_fact_key(cell)
            if key:
                norm += by_norm.get(key, [])
        if norm:
            return _one(norm)
        labels = [x for x in cells if re.search(r"[一-龥]", x)]
        # 只取最长标签：表头里的“来源/参数/备注”等泛词会命中大量槽位值
        if labels and len(max(labels, key=len)) >= 4:
            label = max(labels, key=len)
            cand = [(s, p) for s, p, v in slots if label in v]
            if cand:
                return _one(cand)
        nums = re.findall(r"\d{3,}(?:\.\d+)?", "|".join(cells))
        if not nums:
            return None

        def _has_num(num, text):
            # 数字边界：避免 204 命中 20491.64
            return bool(re.search(r"(?<![\d.])" + re.escape(num) + r"(?![\d.])", text))

        cand = [(s, p, v) for s, p, v in slots if all(_has_num(n, v) for n in nums)]
        if len(cand) > 1:
            # 合计行也会包含各行数字；用“应设面积”锚定行首数值消歧
            anchored = [(s, p, v) for s, p, v in cand
                        if re.search(r"应设(?:建筑面积|面积)[^0-9]{0,2}"
                                     + re.escape(nums[0]) + r"(?![\d.])", v)]
            if len({p for _s, p, _v in anchored}) == 1:
                return anchored[0][1]
        return _one([(s, p) for s, p, _v in cand])

    return resolve


def _table_block_pid_map(c, section):
    """DB table_rows 的块行签名 + 块级槽位 pid，用于 markdown 表 ↔ 块对齐。

    返回 (rows_by_block, pid_by_block)。块内行级槽位多于一个时不设块级回退
    （例如 3.1 的 77 行各有 pid，不能整表共用一个 pid）。
    """
    rows_by_block = collections.defaultdict(list)
    for bid, cells_json in c.execute(
            "select block_id,cells from table_rows where section=? "
            "order by block_id,row_idx", (section,)):
        try:
            raw = json.loads(cells_json)
        except Exception:
            continue
        vals = raw.values() if isinstance(raw, dict) else raw
        sig = frozenset(x for x in _canon_cells([str(v) for v in vals]) if x)
        rows_by_block[bid].append(sig)
    if not rows_by_block:
        return {}, {}
    sec_tpl = (tpl().get("sections") or {}).get(section) or {}
    title_to_block = collections.defaultdict(set)
    for b in sec_tpl.get("blocks") or []:
        title = b.get("title") or b.get("name")
        bid = b.get("block_id") or b.get("id")
        if title and bid:
            title_to_block[title].add(bid)
    pids_by_block = collections.defaultdict(set)
    for slot, pid in c.execute(
            "select slot,pid from slots where section=? and pid is not null and pid<>''",
            (section,)):
        for bid in title_to_block.get(slot, ()):
            pids_by_block[bid].add(pid)
    block_pid = {bid: next(iter(pids)) for bid, pids in pids_by_block.items()
                 if len(pids) == 1}
    return rows_by_block, block_pid


def _index_table_cells(project, section, text):
    """P0-2：表格单元格进入索引。身份=(block_id,row_uid,col_idx)，row_uid 含重复序号。

    单元格自带的〔P-…〕优先；没有标记时用 _table_row_pid_resolver 从 slots 回填
    行级 pid，使表格数值变化能生成 SYNC/CAUSAL，而不是只能落 REVIEW。
    """
    import datetime as _dt
    c = _db(project)
    c.execute("delete from table_cell_locations where section=?", (section,))
    now = _dt.datetime.now().isoformat(timespec="seconds")
    resolve_row_pid = _table_row_pid_resolver(c, section)
    db_block_rows, db_block_pid = _table_block_pid_map(c, section)
    seen = {}
    n_rows = 0
    for tbl_id, rows in _parse_tables(text):
        table_key = "|".join(rows[0]) if rows else tbl_id
        # 表注是说明表，不对应事实；只保留格子自带的标记 pid
        is_note = bool(rows) and "表注" in rows[0]
        # 用表行内容对齐到抽取侧 table_rows 的块；无行级 pid 时回退块级 pid
        sigs = [frozenset(x for x in cells if x) for cells in rows[1:]]
        best_bid, best_hits = None, 0
        for bid, db_sigs in db_block_rows.items():
            hits = sum(1 for sig in sigs if sig in db_sigs)
            if hits > best_hits:
                best_bid, best_hits = bid, hits
        fallback_pid = None
        if not is_note and best_bid and best_hits >= max(1, len(sigs) // 2):
            fallback_pid = db_block_pid.get(best_bid)
        for row_i, cells in enumerate(rows):
            n_rows += 1
            uid = _row_uid(table_key, cells)
            occ = seen.get(uid, 0) + 1
            seen[uid] = occ
            row_uid = f"{uid}#{occ}"
            # 第一行是表头，不对应任何事实；只保留格子自带的标记 pid
            row_pid = resolve_row_pid(cells) if row_i and not is_note else None
            if row_pid is None and row_i and not is_note:
                row_pid = fallback_pid
            for col_idx, cell in enumerate(cells):
                pids = re.findall(r"〔(P-[0-9a-f]+)〕", cell)
                nums = re.findall(r"\d+(?:\.\d+)?", cell)
                if not pids and not cell.strip():
                    continue
                c.execute("""insert into table_cell_locations
                    (section, block_id, row_uid, col_idx, pid, value, snippet, row_sha256, updated_at)
                    values(?,?,?,?,?,?,?,?,?)""",
                          (section, tbl_id, row_uid, col_idx,
                           (pids[0] if pids else row_pid),
                           (nums[0] if nums else None),
                           cell[:80], uid, now))
    c.commit(); c.close()
    return n_rows


def _table_snapshot(project, section):
    """返回 {row_uid: set(pids)}，用于写前快照。"""
    c = _db(project)
    snap = {}
    for uid, pid in c.execute(
            "select distinct row_uid, pid from table_cell_locations where section=?", (section,)):
        snap.setdefault(uid, set())
        if pid:
            snap[uid].add(pid)
    c.close()
    return snap


def _table_diff_from(project, section, text):
    """用多重集比较新旧表行；返回 (changed_pids, nopid_rows)。"""
    import hashlib as _h
    from collections import Counter
    old = _table_snapshot(project, section)
    old_cnt, new_cnt, new_pids = Counter(), Counter(), {}
    seen = {}
    for block_id, rows in _parse_tables(text):
        table_key = "|".join(rows[0]) if rows else block_id
        for cells in rows:
            uid = _row_uid(table_key, cells)
            occ = seen.get(uid, 0) + 1
            seen[uid] = occ
            key = f"{uid}#{occ}"
            new_cnt[key] += 1
            new_pids[key] = set(re.findall(r"〔(P-[0-9a-f]+)〕", "|".join(cells)))
    old_cnt = Counter({k: 1 for k in old})
    removed = list((old_cnt - new_cnt).elements())
    added = list((new_cnt - old_cnt).elements())
    pids, nopid = set(), []
    for k in removed:
        pids |= old.get(k, set())
        if not old.get(k):
            nopid.append(k)
    for k in added:
        pids |= new_pids.get(k, set())
        if not new_pids.get(k):
            nopid.append(k)
    return sorted(pids), nopid



def _table_change_pids(*a, **k):
    """DEPRECATED：row_idx 时代的旧实现，已由 _table_diff_from 取代，勿再接回。"""
    raise DeprecationWarning("use _table_diff_from")

# ---------------------------------------------------------------- PID 探针接入
_PID_PROBE_MOD = None


def _pid_probe_module():
    """惰性加载 gen/pid_probe.py（第 1 路 CLI），避免 _core ↔ pid_probe 循环导入。"""
    global _PID_PROBE_MOD
    if _PID_PROBE_MOD is not None:
        return _PID_PROBE_MOD
    import importlib.util
    p = WS_ROOT / "gen" / "pid_probe.py"
    if not p.exists():
        raise FileNotFoundError(f"pid_probe.py 不存在：{p}")
    name = "workdsh_pid_probe"
    spec = importlib.util.spec_from_file_location(name, p)
    if spec is None or spec.loader is None:
        raise ImportError(f"无法加载 pid_probe.py：{p}")
    mod = importlib.util.module_from_spec(spec)
    sys.modules[name] = mod
    spec.loader.exec_module(mod)
    _PID_PROBE_MOD = mod
    return mod


def _pid_probe_log_failure(project, context, exc, section=None):
    """写后探针失败不得影响交稿，但必须留痕（文件 + 可选的 probe_gate_failures）。"""
    at = datetime.datetime.now().isoformat(timespec="seconds")
    detail = f"{type(exc).__name__}: {exc}"
    if os.environ.get("PID_PROBE_TRACE"):
        detail += "\n" + traceback.format_exc(limit=8)
    log_path = pathlib.Path(os.environ.get(
        "PID_PROBE_LOG", str(WS_ROOT / "评估" / "probe-gate.log")))
    rec = {"at": at, "gate": context, "project": project,
           "section": section, "outcome": "error", "detail": detail[:4000]}
    try:
        log_path.parent.mkdir(parents=True, exist_ok=True)
        with open(log_path, "a", encoding="utf-8") as f:
            f.write(json.dumps(rec, ensure_ascii=False) + "\n")
    except Exception as exc2:  # noqa: BLE001 - 最后兜底到 stderr
        sys.stderr.write(f"[pid_probe] cannot write {log_path}: {exc2}\n")
    try:
        dbp = PROJECTS / project / "报告上下文.db"
        if dbp.exists():
            con = sqlite3.connect(str(dbp))
            try:
                if con.execute(
                        "select 1 from sqlite_master where type='table' "
                        "and name='probe_gate_failures'").fetchone():
                    con.execute(
                        "insert into probe_gate_failures(gate,project,section,outcome,detail,at) "
                        "values(?,?,?,?,?,?)",
                        (context, project, section, "error", detail[:4000], at))
                    con.commit()
            finally:
                con.close()
    except Exception as exc3:  # noqa: BLE001 - 已写文件日志，这里只补充
        rec["db_log_error"] = f"{type(exc3).__name__}: {exc3}"
    return rec


def _pid_probe_after_write(project, section):
    """post_write_refresh 成功后：更新 pid_ledger 并写本节事件。"""
    try:
        return _pid_probe_module().record_write(project, section)
    except Exception as exc:  # noqa: BLE001 - 记账失败不得影响交稿
        rec = _pid_probe_log_failure(project, "pid_probe.after_write", exc, section)
        return {"ok": False, "section": section,
                "error": f"{type(exc).__name__}: {exc}", "logged": rec}


def _pid_probe_uncheckpointed(project):
    """自上次 checkpoint 以来未登记的 pid 变更（提示型，不阻断交付）。"""
    try:
        return _pid_probe_module().uncheckpointed_summary(project)
    except Exception as exc:  # noqa: BLE001 - 门禁提示失败要可见
        rec = _pid_probe_log_failure(project, "can_deliver.pid_probe", exc)
        return {"available": False, "count": 0,
                "error": f"{type(exc).__name__}: {exc}", "logged": rec}


def post_write_refresh(project, section):
    """写后索引刷新：只重建本节 fact_locations 与表格单元格索引，不整库重扫。

    - 从 teams/write/<节>.md 的 BODY 区解析「带单位数字 + 同句 P-id」；
    - 只索引 slots 里本节已登记的 pid；匹配不到的数字不写，保持「无源」可见；
    - snippet 优先用 slots.cited → materials 的源摘录（沿用现有 fact_locations 口径），
      找不到含该数字的源摘录时退回正文所在句；
    - 先 delete 本节、再 insert，重复调用行数不变。
    """
    dbp = PROJECTS / project / "报告上下文.db"
    p = _write_dir(project) / f"{section}.md"
    if not p.exists():
        return {"ok": False, "skipped": True, "section": section,
                "error": "section_file_not_found", "file": str(p)}
    if not dbp.exists():
        return {"ok": False, "skipped": True, "section": section,
                "error": "project_db_not_found"}
    c = None
    text = ""
    try:
        text = p.read_text(encoding="utf-8", errors="ignore")
        chapter = _chapter_of(section)
        c = _db(project)
        # 本节自有 pid + 全库任意已登记 pid（跨节引用也要建索引，否则 SYNC 永远找不到下游）
        own_pids = {r[0] for r in c.execute(
            "select distinct pid from slots where section=? and pid is not null and pid<>''",
            (section,))}
        all_pids = {r[0] for r in c.execute(
            "select distinct pid from slots where pid is not null and pid<>''")}
        registered = own_pids | all_pids
        before = c.execute("select count(*) from fact_locations where section=?",
                           (section,)).fetchone()[0]
        # 旧 snippet 可能是 write_slot 写入的源摘录，也可能是上一次刷新的正文句；
        # 源摘录取自 slots.cited → materials，优先于旧值。
        old_by_pid = collections.defaultdict(list)
        for _pid, _snip in c.execute(
                "select pid, snippet from fact_locations where section=? "
                "and snippet is not null and snippet<>''", (section,)):
            if _snip and _snip not in old_by_pid[_pid]:
                old_by_pid[_pid].append(_snip)
        src_by_pid = _source_snippets_for_section(c, section)
        c.execute("delete from fact_locations where section=?", (section,))

        rows = []
        matched, unmatched_pids = set(), set()
        total_numbers = 0
        skipped_numbers = 0
        unsourced = []
        for para_idx, line in _numbered_body_lines(text):
            s = line.strip()
            if s.startswith(("#", "|", "<!--")):
                continue                      # 标题/表格/注释不按正文数字索引
            for m in _NUM_UNIT_RE.finditer(line):
                total_numbers += 1
                sentence, sent_start = _sentence_of(line, m.start(), m.end())
                pid = _pick_pid(sentence, m.start(), m.end(), sent_start)
                if not pid:
                    skipped_numbers += 1      # 无 P-id：不写，保持无源可见
                    unsourced.append({"para_idx": para_idx, "number": m.group(0).strip(),
                                      "kind": "no_pid",
                                      "snippet": re.sub(r"\s+", " ", sentence.strip())[:160]})
                    continue
                if pid not in registered:
                    skipped_numbers += 1      # 全库都查不到该 pid：不写
                    unmatched_pids.add(pid)
                    unsourced.append({"para_idx": para_idx, "number": m.group(0).strip(),
                                      "kind": f"pid_not_registered:{pid}",
                                      "snippet": re.sub(r"\s+", " ", sentence.strip())[:160]})
                    continue
                matched.add(pid)
                body_snip = re.sub(r"\s+", " ", sentence.strip())[:500]
                candidates = list(src_by_pid.get(pid) or []) + list(old_by_pid.get(pid) or [])
                snippet = _pick_snippet(candidates, m.group(0).strip(), m.group(1), body_snip)
                rows.append((pid, chapter, section, para_idx, m.start(), snippet))

        if rows:
            c.executemany("insert into fact_locations(pid,chapter,section,para_idx,char_off,snippet) "
                          "values(?,?,?,?,?,?)", rows)
        c.commit()
        after = c.execute("select count(*) from fact_locations where section=?",
                          (section,)).fetchone()[0]
        c.close()
        # 过滤：同句有政策/标准文号、材料定位、检索来源，或纯日期/编号 → 不算无源
        unsourced = [u for u in unsourced
                     if not (_CITE_OK.search(u.get("snippet") or "")
                             or _DATE_ONLY.match((u.get("number") or "").strip())
                             or re.match(r"^\d+(?:\.\d+)+", (u.get("number") or "").strip()))]
        review = (_log_unsourced_review(project, section, unsourced)
                  if _db_mode() else None)
        _index_table_cells(project, section, text)   # 成功路径也必须刷新表索引
        # P2-C1：索引刷新事件（成功路径本身也写版本层事件，供 checkpoint 收编）。
        version_event = {"ok": False, "error": "not_attempted"}
        try:
            c3 = _db(project)
            try:
                version_event = _version_emit_event(
                    c3, project, "index", section, "refreshed",
                    old_hash=None, new_hash=_body_sha256_text(text),
                    section=section,
                    note=(f"fact_locations {before}->{after}; "
                          f"matched_pids={len(matched)}; "
                          f"unsourced_numbers={len(unsourced)}"))
                c3.commit()
            finally:
                c3.close()
        except Exception as exc:  # noqa: BLE001 - 事件写失败必须可见
            rec = _pid_probe_log_failure(
                project, "post_write_refresh.version_event", exc, section)
            version_event = {"ok": False,
                             "error": f"{type(exc).__name__}: {exc}",
                             "logged": rec}
        # PID 探针：更新账本 + 本节事件；失败只记日志，不影响交稿
        probe = _pid_probe_after_write(project, section)
        return {"ok": True, "section": section, "rows_before": before, "rows": after,
                "matched_pids": sorted(matched), "unmatched_pids": sorted(unmatched_pids),
                "numbers": total_numbers, "skipped_numbers": skipped_numbers,
                "unsourced_numbers": len(unsourced), "review_task": review,
                "pid_probe": probe, "version_event": version_event,
                "file": str(p)}
    except Exception as exc:  # noqa: BLE001  刷新失败不得影响交稿
        rec = _pid_probe_log_failure(project, "post_write_refresh", exc, section)
        if c is not None:
            try:
                c.close()
            except Exception as exc2:  # noqa: BLE001 - 关闭失败也要留痕
                _pid_probe_log_failure(project, "post_write_refresh.close",
                                       exc2, section)
        try:
            _index_table_cells(project, section, text)
        except Exception as exc3:  # noqa: BLE001 - 索引失败也要留痕
            _pid_probe_log_failure(project, "post_write_refresh.table_index",
                                   exc3, section)
        return {"ok": False, "section": section,
                "error": f"{type(exc).__name__}: {exc}",
                "error_logged": True, "log": str(
                    os.environ.get("PID_PROBE_LOG",
                                   str(WS_ROOT / "评估" / "probe-gate.log"))),
                "logged": rec}


# ---------------------------------------------------------------- 人工改稿（human-owned）
def _human_owned_path(project, section):
    return _write_dir(project) / ".human_owned" / f"{section}.yaml"


def _load_human_owned(project, section):
    p = _human_owned_path(project, section)
    if not p.exists():
        return None
    try:
        y = yaml.safe_load(p.read_text(encoding="utf-8")) or {}
    except Exception:
        return None
    if not isinstance(y, dict):
        return None
    return y


def _save_human_owned(project, section, obj):
    p = _human_owned_path(project, section)
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(yaml.safe_dump(obj, allow_unicode=True, sort_keys=False, width=200),
                encoding="utf-8")
    return p


def _truthy(v):
    if isinstance(v, bool):
        return v
    return str(v).strip().lower() in ("1", "true", "yes", "y", "on")


def _human_owned_mode():
    """DB 为唯一权威（section_state/section_paragraphs）；yaml 仅作只读导出。
    可用 WORKDSH_HUMAN_OWNED_MODE=yaml 临时回退（不推荐，会产生双口径）。"""
    return os.environ.get("WORKDSH_HUMAN_OWNED_MODE", "db").strip().lower()


def _db_mode():
    return _human_owned_mode() == "db"


def _db_mode_required(fn):
    return {"ok": False, "error": "db_mode_required", "function": fn,
            "hint": "设置 WORKDSH_HUMAN_OWNED_MODE=db 后使用按节 DB 快照"}


def _preview(text, n=80):
    return re.sub(r"\s+", " ", str(text or "").strip())[:n]


def _change_infos_from_hunks(hunks):
    """把 diff hunk 转成带影响面分级的变更明细。"""
    out = []
    for h in hunks or []:
        old, new = h.get("old"), h.get("new")
        old_text = old.get("text", "") if old else ""
        new_text = new.get("text", "") if new else ""
        cls = classify_paragraph_change(old_text, new_text)
        src = new or old or {}
        out.append({
            "action": h.get("action"),
            "para_idx": src.get("para_idx"),
            "anchor": src.get("anchor"),
            "old_para_idx": old.get("para_idx") if old else None,
            "new_para_idx": new.get("para_idx") if new else None,
            "old_anchor": old.get("anchor") if old else None,
            "new_anchor": new.get("anchor") if new else None,
            "preview": _preview(new_text if new else old_text),
            "old_preview": _preview(old_text) if old else "",
            "new_preview": _preview(new_text) if new else "",
            "old_text": old_text,
            "new_text": new_text,
            "human_owned_before": bool(int(old.get("human_owned") or 0)) if old else False,
            "class": cls["class"],
            "changed_pids": cls["changed_pids"],
            "classify": cls,
        })
    return out


def _overall_class(changes):
    counts = collections.Counter(c.get("class") for c in changes)
    if counts.get("A"):
        return "A", dict(counts)
    if counts.get("B"):
        return "B", dict(counts)
    if counts.get("C"):
        return "C", dict(counts)
    return "none", dict(counts)


def _refresh_status(project, section):
    try:
        r = post_write_refresh(project, section)
        if r.get("ok"):
            return "ok"
        if r.get("skipped"):
            return "skipped"
        return "error:" + str(r.get("error"))
    except Exception as exc:  # noqa: BLE001
        return f"error:{type(exc).__name__}: {exc}"


def _read_edit_source(project, text, path):
    if text is None and path:
        p = pathlib.Path(path)
        if not p.is_absolute():
            cand = PROJECTS / project / p
            p = cand if cand.exists() else p
        if not p.exists():
            return None, {"ok": False, "error": "file_not_found", "path": str(p)}
        text = p.read_text(encoding="utf-8")
    if text is None:
        return None, {"ok": False, "error": "text_required",
                      "detail": "text 或 path 至少给一个"}
    return text, None


# ---------------------------------------------------------------- YAML 兼容模式（默认）
# 以下实现保留旧合同：.human_owned/<节>.yaml 的 body_sha256 是判定源，
# submit_draft 遇到人工改稿返回 human_owned_section。仅在非 DB 模式调用。

def _human_edit_legacy(project, section, new_text):
    """人工改稿：写回 <节>.md，记录 human-owned 段落锚点与正文指纹。

    仅在正文确有差异时写 .human_owned/<节>.yaml；不改任何 db schema。
    """
    new_text = new_text or ""
    d = _write_dir(project)
    p = d / f"{section}.md"
    old_text = p.read_text(encoding="utf-8", errors="ignore") if p.exists() else ""

    # 允许直接给正文片段（无 BODY 标记）；已有标记时自动包回去。
    if _BODY_MARK_RE.search(new_text):
        final_text = new_text if new_text.endswith("\n") else new_text + "\n"
    elif _BODY_MARK_RE.search(old_text):
        final_text = ("<!-- BODY:START -->\n" + new_text.strip("\n") +
                      "\n<!-- BODY:END -->\n")
    else:
        final_text = new_text

    old_numbered = [(i, l) for i, l in _numbered_body_lines(old_text)
                    if not l.strip().startswith(("#", "|", "<!--"))]
    new_numbered = [(i, l) for i, l in _numbered_body_lines(final_text)
                    if not l.strip().startswith(("#", "|", "<!--"))]
    old_lines = [l for _, l in old_numbered]
    new_lines = [l for _, l in new_numbered]
    new_idx = [i for i, _ in new_numbered]

    changed = []
    sm = difflib.SequenceMatcher(a=old_lines, b=new_lines, autojunk=False)
    for tag, i1, i2, j1, j2 in sm.get_opcodes():
        if tag == "equal":
            continue
        if tag in ("replace", "insert"):
            for k in range(j2 - j1):
                j = j1 + k
                item = {"action": "replace" if (tag == "replace" and k < (i2 - i1)) else "insert",
                        "para_idx": new_idx[j], "anchor": _anchor(new_lines[j]),
                        "preview": _preview(new_lines[j])}
                if tag == "replace" and k < (i2 - i1):
                    item["old_anchor"] = _anchor(old_lines[i1 + k])
                changed.append(item)
            for k in range(j2 - j1, i2 - i1):
                item = {"action": "delete", "para_idx": old_numbered[i1 + k][0],
                        "anchor": _anchor(old_lines[i1 + k]),
                        "preview": _preview(old_lines[i1 + k])}
                changed.append(item)
        elif tag == "delete":
            for k in range(i2 - i1):
                item = {"action": "delete", "para_idx": old_numbered[i1 + k][0],
                        "anchor": _anchor(old_lines[i1 + k]),
                        "preview": _preview(old_lines[i1 + k])}
                changed.append(item)

    file_changed = final_text != old_text
    if not changed and not file_changed:
        return {"ok": True, "section": section, "changed": 0,
                "changed_paragraphs": [], "file": str(p),
                "note": "与新文本无差异，未记录 human_owned"}

    d.mkdir(parents=True, exist_ok=True)
    p.write_text(final_text, encoding="utf-8")

    sha = _body_sha256_text(final_text)
    now = datetime.datetime.now().isoformat(timespec="seconds")
    if changed:
        obj = _load_human_owned(project, section) or {}
        entries = {e.get("anchor"): e for e in (obj.get("paragraphs") or [])
                   if isinstance(e, dict) and e.get("anchor")}
        for ch in changed:
            # 同一段再次人工改写：旧锚点已被新文本取代，不再列入当前 human-owned。
            if ch.get("old_anchor") and ch["old_anchor"] != ch["anchor"]:
                entries.pop(ch["old_anchor"], None)
            e = entries.get(ch["anchor"], {})
            e.update({"anchor": ch["anchor"], "action": ch["action"],
                      "para_idx": ch["para_idx"], "updated_at": now,
                      "preview": ch["preview"]})
            if ch.get("old_anchor"):
                e["old_anchor"] = ch["old_anchor"]
            entries[ch["anchor"]] = e
        # 只保留当前正文里仍存在的锚点（delete 记录除外），避免历史死锚点堆积。
        current_anchors = {_anchor(l) for _, l in new_numbered}
        entries = {a: e for a, e in entries.items()
                   if a in current_anchors or e.get("action") == "delete"}
        paragraphs = sorted(entries.values(),
                            key=lambda e: (e.get("para_idx") is None,
                                           e.get("para_idx") or 0,
                                           e.get("anchor") or ""))
        obj = {"section": section, "human_owned": True, "body_sha256": sha,
               "updated_at": now,
               "anchors": [e["anchor"] for e in paragraphs],
               "paragraphs": paragraphs}
        _save_human_owned(project, section, obj)

    refresh = "skipped"
    try:
        r = post_write_refresh(project, section)
        refresh = "ok" if r.get("ok") else ("skipped" if r.get("skipped")
                                            else "error:" + str(r.get("error")))
    except Exception as exc:  # noqa: BLE001
        refresh = f"error:{type(exc).__name__}: {exc}"

    return {"ok": True, "section": section, "changed": len(changed),
            "changed_paragraphs": changed, "body_sha256": sha,
            "file": str(p), "human_owned": bool(changed),
            "human_owned_file": str(_human_owned_path(project, section)) if changed else None,
            "refresh": refresh}


def _list_human_owned_legacy(project, section=None):
    """只读：列出被人工改过的段落锚点（无需 db，不写任何文件）。"""
    hdir = _write_dir(project) / ".human_owned"
    paths = ([hdir / f"{section}.yaml"] if section else sorted(hdir.glob("*.yaml")))
    out = []
    for p in paths:
        if not p.exists():
            continue
        try:
            y = yaml.safe_load(p.read_text(encoding="utf-8")) or {}
        except Exception:
            continue
        if not isinstance(y, dict):
            continue
        sec = str(y.get("section") or p.stem)
        paras = y.get("paragraphs") or [{"anchor": a, "action": "replace"}
                                        for a in (y.get("anchors") or [])]
        for e in paras:
            if not isinstance(e, dict) or not e.get("anchor"):
                continue
            out.append({"section": sec, "anchor": e.get("anchor"),
                        "para_idx": e.get("para_idx"), "action": e.get("action"),
                        "updated_at": e.get("updated_at"),
                        "preview": e.get("preview")})
    by_sec = collections.defaultdict(list)
    for x in out:
        by_sec[x["section"]].append(x)
    return {"project": project, "count": len(out), "anchors": out,
            "sections": {s: {"count": len(v),
                             "body_sha256": (_load_human_owned(project, s) or {}).get("body_sha256"),
                             "updated_at": (_load_human_owned(project, s) or {}).get("updated_at")}
                         for s, v in by_sec.items()}}


def _submit_draft_legacy(project, section, text, chapter=None, allow_overwrite=False):
    """交稿即登记留白：以段落锚点而非行号，正文改动后仍可定位。

    G- 缺口默认阻断交付（blocking=1），W- 缺口默认不阻断（blocking=0）。
    """
    # GAP-8.5 这类节号，章号取 GAP- 之后、点号之前
    sec_ch = re.sub(r"^GAP-", "", str(section)).split(".")[0]
    if chapter is not None and sec_ch != re.sub(r"\D", "", str(chapter))[:2]:
        return {"ok": False, "error": "chapter_scope_violation",
                "detail": f"本节属于第 {str(section).split('.')[0]} 章，与本章 agent 的 {chapter} 不符"}
    chapter = sec_ch

    # 人工改稿保护：存在 .human_owned/<节>.yaml 时默认拒绝覆盖。
    ho = _human_owned_path(project, section)
    if ho.exists() and not _truthy(allow_overwrite):
        return {"ok": False, "error": "human_owned_section",
                "detail": f"{section} 存在人工修改记录（{ho.name}）；"
                          f"如确认覆盖请传 allow_overwrite=true"}

    c = _db(project)
    c.execute("delete from blanks where section=? and status='open'", (section,))
    c.execute("delete from blank_feedback where section=? and status='pending'", (section,))
    paras = [p for p in text.split("\n") if p.strip()]
    n = 0
    seen = {}
    for i, para in enumerate(paras, 1):
        for m in BLANK_PAT.finditer(para):
            raw = m.group(1).strip()
            # 中文占位/无编号 → 生成唯一编号 W-<节>-<nn>，原文保留在 need
            if not re.match(r"^(G|W|AP)-[A-Za-z0-9]", raw):
                seen[section] = seen.get(section, 0) + 1
                gid, need_text = f"W-{section}-{seen[section]:02d}", raw
            else:
                gid, need_text = raw, raw
            blocking = 1 if gid.startswith("G-") else 0
            if gid.startswith("W-"):
                c.execute("""insert into blank_feedback(gap_id,chapter,section,para_no,need,status,raised_at)
                             values(?,?,?,?,?,'pending',?)""",
                          (gid, chapter, section, i, need_text,
                           datetime.datetime.now().isoformat(timespec="seconds")))
            c.execute("""insert into blanks(gap_id,chapter,section,para_no,anchor,need,status,raised_at,blocking)
                         values(?,?,?,?,?,?,'open',?,?)""",
                      (gid, chapter, section, i, _anchor(para), need_text,
                       datetime.datetime.now().isoformat(timespec="seconds"), blocking))
            n += 1
    c.commit()
    d = _write_dir(project)
    d.mkdir(parents=True, exist_ok=True)
    (d / f"{section}.md").write_text(text, encoding="utf-8")
    c.close()

    out = {"ok": True, "section": section, "blanks_registered": n,
           "file": str((d / f"{section}.md").relative_to(PROJECTS / project))}
    if ho.exists() and _truthy(allow_overwrite):
        out["overwrote_human_edits"] = True
    # 写后索引刷新：失败只记入 refresh，不影响交稿结果。
    try:
        r = post_write_refresh(project, section)
        if r.get("ok"):
            out["refresh"] = "ok"
        elif r.get("skipped"):
            out["refresh"] = "skipped"
        else:
            out["refresh"] = "error:" + str(r.get("error"))
    except Exception as exc:  # noqa: BLE001
        out["refresh"] = f"error:{type(exc).__name__}: {exc}"
    return out


def human_edit(project, section, new_text):
    """兼容入口：YAML 模式走旧合同；DB 模式走按节快照。"""
    if not _db_mode():
        return _human_edit_legacy(project, section, new_text)
    return submit_human_edit(project, section, text=new_text)


def submit_human_edit(project, section, text=None, path=None, base_sha256=None):
    """人工改稿：对齐段落 → 变化段 owner='human'/human_owned=1 → 写盘 →
    更新 state/段落 → 重建索引 → 按影响面登记 rev_tasks。"""
    text, err = _read_edit_source(project, text, path)
    if err:
        return err
    if not _db_mode():
        r = _human_edit_legacy(project, section, text)
        r["mode"] = "yaml"
        return r
    d = _write_dir(project)
    d.mkdir(parents=True, exist_ok=True)
    fp = d / f"{section}.md"
    old_text = fp.read_text(encoding="utf-8", errors="ignore") if fp.exists() else ""
    c = _db(project)
    state = _section_state_row(c, section)
    current_sha = (state or {}).get("body_sha256") or _body_sha256_text(old_text)
    c.close()
    if base_sha256 and base_sha256 != current_sha:
        return {"ok": False, "error": "stale_write", "section": section,
                "base_sha256": base_sha256, "current_sha256": current_sha}

    final_text = _compose_edit_text(old_text, text)
    _tbl_pids, _tbl_nopid = _table_diff_from(project, section, final_text)  # 写盘前比较表格行

    res = _sync_section_write(project, section, final_text, actor="human",
                              human_changes=True)
    changes = _change_infos_from_hunks(res["hunks"])
    if _tbl_pids:
        changes.append({"class": "A", "classify": {"class": "A", "changed_pids": _tbl_pids}, "action": "table_cell_change"})
    elif _tbl_nopid:
        changes.append({"class": "B", "classify": {"class": "B"}, "action": "table_cell_change_nopid"})

    # 不能拿“已经写回文件的 final_text”和 old_text 比：detect_human_edit 调用时
    # 文件已经被改过，old_text 就是新文本。必须和 DB 里记录的旧 body_sha 比。
    file_changed = current_sha != res["body_sha256"]
    if not changes and not file_changed:
        state = res["state"]
        return {"ok": True, "section": section, "changed": 0, "changes": [],
                "class": "none", "classes": {}, "rev_tasks": [], "skipped_tasks": [],
                "body_sha256": res["body_sha256"],
                "stale": state.get("approved_sha256") != res["body_sha256"],
                "refresh": "skipped", "note": "与新文本无差异"}

    _sync_human_owned_mirror(project, section, res["paragraph_rows"])
    if file_changed and not changes:
        # 标题/表格/富媒体块不在 section_paragraphs 里：没有段落级 diff，
        # 但文件确实被人改过。用节级 human-owned 镜像保护，避免 AI 静默覆盖。
        _save_human_owned(project, section, {
            "section": section, "authoritative": False,
            "body_sha256": res["body_sha256"],
            "note": "section-level human edit (heading/table/rich block)",
            "anchors": [],
        })
        state = res["state"]
        return {"ok": True, "section": section, "changed": 1, "changes": [],
                "class": "human_section", "classes": {"human_section": 1},
                "human_section": True,
                "rev_tasks": [], "skipped_tasks": [],
                "body_sha256": res["body_sha256"],
                "stale": state.get("approved_sha256") != res["body_sha256"],
                "refresh": "section_human_owned", "file": str(fp)}
    refresh = _refresh_status(project, section)
    impact = (_log_impact_tasks(project, section, changes) if changes else
              {"class": "none", "rev_tasks": [], "skipped": []})
    state = res["state"]
    overall, classes = _overall_class(changes)
    if not changes:
        overall = "none"
    return {"ok": True, "section": section, "changed": len(changes),
            "changes": changes, "class": overall, "classes": classes,
            "rev_tasks": impact["rev_tasks"], "skipped_tasks": impact["skipped"],
            "body_sha256": res["body_sha256"],
            "stale": state.get("approved_sha256") != res["body_sha256"],
            "refresh": refresh,
            "impact": {"class": impact.get("class"), "created": len(impact.get("rev_tasks") or []),
                       "skipped": len(impact.get("skipped") or []),
                       "tasks": impact.get("rev_tasks") or []}, "file": str(fp)}


def detect_human_edit(project, section):
    """哈希比对：文件正文与 section_state 不一致时自动走 submit_human_edit。"""
    if not _db_mode():
        fp = _write_dir(project) / f"{section}.md"
        if not fp.exists():
            return {"ok": False, "error": "section_file_not_found",
                    "section": section, "file": str(fp)}
        current = _body_sha256_text(
            fp.read_text(encoding="utf-8", errors="ignore"))
        recorded = (_load_human_owned(project, section) or {}).get("body_sha256")
        if recorded == current:
            return {"ok": True, "section": section, "changed": 0,
                    "detected": False, "body_sha256": current, "note": "无变化"}
        r = _human_edit_legacy(
            project, section,
            fp.read_text(encoding="utf-8", errors="ignore"))
        r["detected"] = True
        r["mode"] = "yaml"
        return r
    fp = _write_dir(project) / f"{section}.md"
    if not fp.exists():
        return {"ok": False, "error": "section_file_not_found", "section": section,
                "file": str(fp)}
    text = fp.read_text(encoding="utf-8", errors="ignore")
    current = _body_sha256_text(text)
    c = _db(project)
    state = _section_state_row(c, section)
    c.close()
    if not state:
        return {"ok": False, "error": "no_baseline", "section": section,
                "current_sha256": current,
                "hint": "先运行 gen/migrate_section_state.py 建基线"}
    if state.get("body_sha256") == current:
        return {"ok": True, "section": section, "changed": 0, "detected": False,
                "body_sha256": current, "note": "无变化"}
    r = submit_human_edit(project, section, text=text)
    r["detected"] = True
    r["previous_sha256"] = state.get("body_sha256")
    return r


def approve_section(project, section, reviewer, note="", source=None):
    """审批本节（v0.5 §2.2 + v0.6 同口径规则）。

    只有「最新 PASS 判定在其自身 hash_scope 内与当前正文一致」才允许
    audit_pass 批准；否则必须由 Owner 显式 source='owner_override'，
    或沿用历史 approved==body 的 'legacy'。绝不跨 file/body 口径比较。
    """
    if not _db_mode():
        return _db_mode_required("approve_section")
    reviewer = str(reviewer or "").strip()
    if not reviewer:
        return {"ok": False, "error": "reviewer_required", "section": section}
    c = _db(project)
    # 批准即表示"当前正文已被确认"，清除 body_stale（body_sha 与 preflight 一致时）
    try:
        c.execute("update section_preflight set body_stale=0 where section=? and body_sha256=?", (section, current))
        c.commit()
    except Exception as _e:
        _pid_probe_log_failure(project, "approve_section.clear_stale", _e, section)
    state = _section_state_row(c, section)
    current = _body_sha256(project, section)
    if state:
        if current is not None and state.get("body_sha256") != current:
            c.close()
            return {"ok": False, "error": "body_changed_since_state",
                    "section": section, "state_sha256": state.get("body_sha256"),
                    "current_sha256": current,
                    "hint": "先 detect_human_edit 或 submit_draft"}
        body = state.get("body_sha256") or current
    else:
        body = current
    if not body:
        c.close()
        return {"ok": False, "error": "body_not_found", "section": section}
    # V6-H2：读取同口径判定结果；source 显式覆盖时仍记录来源。
    approval_source = None
    report_item = None
    try:
        rep = approval_report(project)
        report_item = next((x for x in
                            (rep.get("valid_verdict_sections") or [])
                            + (rep.get("stale_verdict_sections") or [])
                            + (rep.get("unaudited_sections") or [])
                            if str(x.get("section")) == str(section)), None)
        eval_status = (report_item or {}).get("evaluation_status")
    except Exception as exc:  # noqa: BLE001 - 判定读取失败必须可见且 fail-closed
        rec = _pid_probe_log_failure(project, "approve_section.verdict", exc, section)
        c.close()
        return {"ok": False, "error": "verdict_check_failed", "section": section,
                "detail": f"{type(exc).__name__}: {exc}", "logged": rec,
                "hint": "无法确认判定有效性，按 fail-closed 拒绝批准"}
    if source in ("owner_override", "legacy"):
        approval_source = source
    elif eval_status == "valid":
        approval_source = "audit_pass"
    else:
        c.close()
        return {"ok": False, "error": "evaluation_required", "section": section,
                "evaluation_status": eval_status,
                "evaluation_hash_scope": (report_item or {}).get("evaluation_hash_scope"),
                "evaluation_body_sha256": (report_item or {}).get("evaluation_body_sha256"),
                "evaluation_file_sha256": (report_item or {}).get("evaluation_file_sha256"),
                "current_body_sha256": body,
                "hint": "先完成一次 PASS 审核（同口径哈希一致），"
                        "或由 Owner 传 source='owner_override' 显式批准"}
    now = _now()
    if state:
        c.execute("update section_state set approved_sha256=?, approved_at=?, "
                  "reviewer=?, approval_source=? where section=?",
                  (body, now, reviewer, approval_source, section))
    else:
        c.execute("insert into section_state(section,body_sha256,approved_sha256,"
                  "last_actor,updated_at,approved_at,reviewer,approval_source) "
                  "values(?,?,?,?,?,?,?,?)",
                  (section, body, body, "human", now, now, reviewer,
                   approval_source))
    cur = c.execute("update rev_tasks set status='done', closed_at=?, note=? "
                    "where section=? and level='REVIEW' and status='open'",
                    (now, note or f"approved by {reviewer}", section))
    closed = cur.rowcount
    c.commit()
    state = _section_state_row(c, section)
    c.close()
    # P1-B4：批准也是一次 commit（PRD v0.3 §6.1 / v0.5 §2.2）。
    version = version_checkpoint(
        project, message=f"批准 {section}（{approval_source}）",
        author=reviewer, kind="approve",
        meta={"section": section, "approval_source": approval_source})
    return {"ok": True, "section": section, "body_sha256": body,
            "approved_sha256": body, "approved_at": now, "reviewer": reviewer,
            "approval_source": approval_source, "body_stale": False,
            "closed_review_tasks": closed,
            "last_actor": (state or {}).get("last_actor"),
            "version": version}


def approve_batch(project, sections, reviewer, note="", source="owner_override"):
    """批量批准（v0.5 §2.3）：Owner 一键确认 legacy 节，或对已有效判定的节批量批准。

    逐节复用 approve_section，保证批准前同样做同口径判定检查；
    失败节原样返回，不因一节失败而静默跳过其余节。
    """
    results = []
    for sec in sections or []:
        results.append(approve_section(project, sec, reviewer, note=note,
                                       source=source))
    return {"ok": all(r.get("ok") for r in results),
            "reviewer": reviewer, "source": source,
            "approved": [r.get("section") for r in results if r.get("ok")],
            "failed": [{"section": r.get("section"), "error": r.get("error")}
                       for r in results if not r.get("ok")],
            "results": results}


def section_status(project, section):
    """只读：哈希/复审状态、段落 owner 统计、open 任务。"""
    if not _db_mode():
        return _db_mode_required("section_status")
    c = _db(project)
    state = _section_state_row(c, section)
    paras = _load_section_paragraphs(c, section)
    tasks = [dict(zip(("task_id", "level", "reason", "pid", "back_to",
                       "status", "raised_at"), r))
             for r in c.execute("select id,level,reason,pid,back_to,status,raised_at "
                                "from rev_tasks where section=? and status='open' "
                                "order by id", (section,))]
    c.close()
    texts = _paragraph_text_map(project, section)
    for p in paras:
        p["preview"] = _preview(texts.get(p["para_idx"], ""))
    owners = collections.Counter(p.get("owner") or "" for p in paras)
    by_level = collections.Counter(t["level"] for t in tasks)
    file_sha = _body_sha256(project, section)
    if state:
        body = state.get("body_sha256")
        approved = state.get("approved_sha256")
        stale = body != approved
    else:
        body, approved, stale = file_sha, None, True
    checked_at = _now()
    preflight_error = None
    try:
        c2 = _db(project)
        c2.execute("delete from section_preflight where section=?", (section,))
        c2.execute("insert into section_preflight(section,body_sha256,checked_at,open_tasks,body_stale) "
                   "values(?,?,?,?,?)",
                   (section, file_sha, checked_at, len(tasks), 1 if stale else 0))
        c2.commit()
        c2.close()
    except Exception as exc:  # noqa: BLE001 - P1-2：preflight 写失败必须可见
        rec = _pid_probe_log_failure(project, "section_status.preflight", exc, section)
        preflight_error = {"error": f"{type(exc).__name__}: {exc}",
                           "logged": rec,
                           "hint": "section_preflight 写入失败；G-L2-PREFLIGHT 会 fail-closed"}
    return {"ok": True, "section": section, "body_sha256": body,
            "preflight_error": preflight_error,
            "file_sha256": file_sha, "approved_sha256": approved,
            "body_stale": stale,
            "last_actor": (state or {}).get("last_actor"),
            "updated_at": (state or {}).get("updated_at"),
            "approved_at": (state or {}).get("approved_at"),
            "reviewer": (state or {}).get("reviewer"),
            "paragraphs": {"total": len(paras),
                           "human_owned": sum(1 for p in paras
                                              if int(p.get("human_owned") or 0)),
                           "by_owner": dict(owners)},
            "human_owned_paragraphs": [p for p in paras
                                       if int(p.get("human_owned") or 0)],
            "open_tasks": {"total": len(tasks), "by_level": dict(by_level),
                           "tasks": tasks},
            "note": None if state else "section_state 不存在；请先跑基线迁移"}


def _build_patch(project, section, final_text):
    fp = _write_dir(project) / f"{section}.md"
    old_text = fp.read_text(encoding="utf-8", errors="ignore") if fp.exists() else ""
    c = _db(project)
    old_paras = _load_section_paragraphs(c, section)
    if not old_paras:
        old_paras = [dict(p, owner="ai", human_owned=0, updated_at=None)
                     for p in _body_paragraphs(old_text)]
    _attach_old_paragraph_text(c, section, old_paras, old_text)
    c.close()
    new_paras = _body_paragraphs(final_text)
    hunks, _ = _diff_paragraphs(old_paras, new_paras)
    out = []
    for i, h in enumerate(hunks, 1):
        old, new = h.get("old"), h.get("new")
        old_text_p = old.get("text", "") if old else ""
        new_text_p = new.get("text", "") if new else ""
        cls = classify_paragraph_change(old_text_p, new_text_p)
        src = new or old or {}
        out.append({
            "hunk_id": f"h{i}", "action": h["action"],
            "para_idx": src.get("para_idx"), "anchor": src.get("anchor"),
            "old": old, "new": new,
            "old_para_idx": old.get("para_idx") if old else None,
            "new_para_idx": new.get("para_idx") if new else None,
            "old_anchor": old.get("anchor") if old else None,
            "new_anchor": new.get("anchor") if new else None,
            "old_preview": _preview(old_text_p) if old else "",
            "new_preview": _preview(new_text_p) if new else "",
            "old_text": old_text_p, "new_text": new_text_p,
            "human_owned": bool(int(old.get("human_owned") or 0)) if old else False,
            "class": cls["class"], "changed_pids": cls["changed_pids"],
            "after_line": h.get("after_line"),
        })
    patch_id = hashlib.sha256(
        json.dumps(out, sort_keys=True, ensure_ascii=False).encode("utf-8")
    ).hexdigest()[:12]
    return {"ok": True, "section": section,
            "base_sha256": _body_sha256_text(old_text),
            "body_sha256": _body_sha256_text(final_text),
            "patch_id": patch_id, "hunks": out, "count": len(out),
            "note": "未落库；accept_patch 只应用接受段"}


def propose_patch(project, section, text=None, path=None):
    """逐段 diff，不写库、不写文件；human_owned 段明确标注。"""
    if not _db_mode():
        return _db_mode_required("propose_patch")
    text, err = _read_edit_source(project, text, path)
    if err:
        return err
    fp = _write_dir(project) / f"{section}.md"
    old_text = fp.read_text(encoding="utf-8", errors="ignore") if fp.exists() else ""
    return _build_patch(project, section, _compose_edit_text(old_text, text))


def accept_patch(project, section, hunks=None, accept=None, text=None, path=None,
                 reviewer=None, note="", rewrite_human_owned=False,
                 base_sha256=None):
    """只应用 accept 指定的 hunk；覆盖人改段必须 rewrite_human_owned+reviewer。"""
    if not _db_mode():
        return _db_mode_required("accept_patch")
    if hunks is None:
        prop = propose_patch(project, section, text=text, path=path)
        if not prop.get("ok"):
            return prop
        hunks = prop["hunks"]
        base_sha256 = base_sha256 or prop.get("base_sha256")
    elif isinstance(hunks, dict):
        hunks = hunks.get("hunks") or []
    hunks = list(hunks or [])
    if base_sha256:
        current = _body_sha256(project, section)
        if current != base_sha256:
            return {"ok": False, "error": "stale_write", "section": section,
                    "base_sha256": base_sha256, "current_sha256": current}
    if accept:
        wanted = {str(x) for x in accept}
        selected = [h for i, h in enumerate(hunks)
                    if str(h.get("hunk_id")) in wanted or str(i) in wanted]
    else:
        selected = list(hunks)
    if not selected:
        return {"ok": False, "error": "no_hunks_selected", "section": section}
    conflicts = []
    for h in selected:
        if h.get("human_owned") and h.get("action") in ("replace", "delete"):
            conflicts.append({"hunk_id": h.get("hunk_id"),
                              "action": h.get("action"),
                              "para_idx": h.get("old_para_idx"),
                              "old_preview": h.get("old_preview"),
                              "new_preview": h.get("new_preview")})
    if conflicts and not rewrite_human_owned:
        return {"ok": False, "error": "human_owned_conflict", "section": section,
                "conflicts": conflicts}
    if rewrite_human_owned and not str(reviewer or "").strip():
        return {"ok": False, "error": "reviewer_required", "section": section,
                "detail": "rewrite_human_owned=True 必须带 reviewer"}

    fp = _write_dir(project) / f"{section}.md"
    old_text = fp.read_text(encoding="utf-8", errors="ignore") if fp.exists() else ""
    final_text = _apply_hunks(old_text, selected)
    _tbl_pids, _tbl_nopid = _table_diff_from(project, section, final_text)  # 写盘前比较表格行
    res = _sync_section_write(project, section, final_text, actor="human",
                              human_changes=True)
    changes = _change_infos_from_hunks(res["hunks"])
    if _tbl_pids:
        changes.append({"class": "A", "classify": {"class": "A", "changed_pids": _tbl_pids},
                        "action": "table_cell_change"})
    elif _tbl_nopid:
        changes.append({"class": "B", "classify": {"class": "B"}, "action": "table_cell_change_nopid"})
    _sync_human_owned_mirror(project, section, res["paragraph_rows"])
    refresh = _refresh_status(project, section)
    impact = (_log_impact_tasks(project, section, changes) if changes else
              {"class": "none", "rev_tasks": [], "skipped": []})
    audit_task_id = None
    if rewrite_human_owned:
        c = _db(project)
        now = _now()
        cur = c.execute(
            """insert into rev_tasks(section,pid,back_to,level,reason,source,
               status,raised_at,closed_at,note) values(?,?,?,?,?,?,?,?,?,?)""",
            (section, None, "write", "REVIEW", "接受补丁覆盖人工段落",
             "accept_patch", "done", now, now,
             f"reviewer={reviewer}; {note}".strip()))
        c.commit()
        audit_task_id = cur.lastrowid
        c.close()
    state = res["state"]
    selected_ids = {h.get("hunk_id") for h in selected}
    overall, classes = _overall_class(changes)
    if not changes:
        overall = "none"
    return {"ok": True, "section": section,
            "applied": [h.get("hunk_id") for h in selected],
            "skipped": [h.get("hunk_id") for h in hunks
                        if h.get("hunk_id") not in selected_ids],
            "changed": len(changes), "changes": changes,
            "class": overall, "classes": classes,
            "rev_tasks": impact["rev_tasks"], "skipped_tasks": impact["skipped"],
            "body_sha256": res["body_sha256"],
            "stale": state.get("approved_sha256") != res["body_sha256"],
            "refresh": refresh,
            "impact": {"class": impact.get("class"), "created": len(impact.get("rev_tasks") or []),
                       "skipped": len(impact.get("skipped") or []),
                       "tasks": impact.get("rev_tasks") or []}, "audit_task_id": audit_task_id}


def list_human_owned(project, section=None):
    """只读：从 section_paragraphs 列出 human_owned=1 的段落（DB 为唯一来源）。"""
    if not _db_mode():
        return _list_human_owned_legacy(project, section)
    dbp = PROJECTS / project / "报告上下文.db"
    if not dbp.exists():
        return {"project": project, "count": 0, "anchors": [], "sections": {}}
    c = _db(project)
    q = ("select section,para_idx,anchor,para_sha256,owner,human_owned,updated_at "
         "from section_paragraphs where human_owned=1")
    args = ()
    if section:
        q += " and section=?"
        args = (section,)
    q += " order by section, para_idx"
    keys = ("section", "para_idx", "anchor", "para_sha256", "owner",
            "human_owned", "updated_at")
    rows = [dict(zip(keys, r)) for r in c.execute(q, args)]
    states = {}
    for r in c.execute("select section,body_sha256,approved_sha256,last_actor,"
                       "updated_at,approved_at,reviewer from section_state"):
        states[r[0]] = dict(zip(_STATE_KEYS, r))
    c.close()
    by_sec = collections.defaultdict(list)
    for x in rows:
        by_sec[x["section"]].append(x)
    sections = {}
    for sec, items in by_sec.items():
        texts = _paragraph_text_map(project, sec)
        for x in items:
            x["preview"] = _preview(texts.get(x["para_idx"], ""))
        st = states.get(sec) or {}
        sections[sec] = {
            "count": len(items),
            "body_sha256": st.get("body_sha256"),
            "approved_sha256": st.get("approved_sha256"),
            "body_stale": ((st.get("body_sha256") != st.get("approved_sha256"))
                           if st else None),
            "updated_at": st.get("updated_at"),
        }
    return {"project": project, "count": len(rows), "anchors": rows,
            "sections": sections}



def _proof_gate_check(project, section):
    """Optional proof-ledger pre-submit gate.

    A project opts in by creating `.proof-ledger/ledger.jsonl`.  The mode file
    (`.proof-ledger/mode`) is observe|warn|block; missing mode defaults to
    observe so installing the ledger cannot break existing writers.
    """
    ledger_dir = PROJECTS / str(project) / ".proof-ledger"
    if not (ledger_dir / "ledger.jsonl").is_file():
        return None
    try:
        mode = (ledger_dir / "mode").read_text(encoding="utf-8").strip() or "observe"
    except Exception:
        mode = "observe"
    script = pathlib.Path.home() / ".agents" / "skills" / "writing-core" / "scripts" / "proof_ledger.py"
    if not script.is_file():
        return {"mode": mode, "advisory": "proof ledger tool missing"}
    task = "T-" + str(section)
    try:
        proc = subprocess.run(
            [sys.executable, str(script), "gate", "--dir", str(ledger_dir), "--task", task],
            capture_output=True, text=True, timeout=60)
        data = json.loads((proc.stdout or "").strip() or "{}")
    except Exception as exc:
        data = {"ok": False, "error": "%s: %s" % (type(exc).__name__, exc)}
        proc = None
    ok = bool(data.get("ok"))
    if mode == "block" and not ok:
        return {"mode": mode, "block": True, "result": data}
    if mode == "warn" and not ok:
        return {"mode": mode, "advisory": "proof ledger debt: %s" % data.get("proof_debt"), "result": data}
    return {"mode": mode, "ok": ok, "result": data}

def submit_draft(project, section, text, chapter=None, actor="ai", base_sha256=None,
                 rewrite_human_owned=False, allow_overwrite=None, allow_unsourced=False):
    """交稿：章号校验 → base_sha256 检查 → 段落对齐（人改段冲突）→ 写盘 →
    更新 section_state/section_paragraphs → 登记留白 → 重建 fact_locations。

    allow_overwrite 是旧参数，等价于 rewrite_human_owned=True，仅为兼容保留。
    allow_unsourced=True 可跳过"无源数字"闸门（仅限确认无误的极端情形，会记入日志）。
    """
    ho = _load_human_owned(project, section)
    if (ho and not rewrite_human_owned
            and not (ho.get("paragraphs") or ho.get("anchors"))):
        return {"ok": False, "error": "human_owned_section", "section": section,
                "detail": "本节有节级人工修改（标题/表格/富媒体块）；先 propose_patch，"
                          "或由人/审核显式 rewrite_human_owned=True",
                "human_owned_file": str(_human_owned_path(project, section))}
    _failed = _run_submit_gates(project, section, text)
    _advisories = list(_LAST_GATE_ADVISORIES)
    _proof = _proof_gate_check(project, section)
    if _proof and _proof.get("block"):
        return {"ok": False, "error": "proof_gate_failed", "section": section,
                "proof": _proof.get("result") or {},
                "hint": "清偿 proof debt 或把 .proof-ledger/mode 改为 observe/warn"}
    if _proof and _proof.get("advisory"):
        _advisories.append({"gate": "PROOF-LEDGER", "level": "advisory",
                            "reason": _proof.get("advisory"),
                            "proof": _proof.get("result") or {}})
    if allow_unsourced:
        _failed = [f for f in _failed if f.get("gate") != "G-UNSOURCED"]
    if _failed:
        return {"ok": False, "error": "gate_failed", "section": section,
                "registry_version": "形包/判据注册表.yaml",
                "gates": _failed, "gate_advisories": _advisories,
                "hint": "按 gates 逐条修复；无源数字补 P-id/条款/算式或改〔待补〕；L2 前置检查需先 section_status"}
    if not _db_mode():
        legacy_allow = allow_overwrite
        if isinstance(actor, bool):
            legacy_allow = actor
        elif legacy_allow is None:
            legacy_allow = rewrite_human_owned
        return _submit_draft_legacy(project, section, text, chapter,
                                    bool(legacy_allow))
    # 兼容旧的第 5 个位置参数 allow_overwrite=True
    if isinstance(actor, bool):
        if allow_overwrite is None:
            allow_overwrite = actor
        actor = "ai"
    if allow_overwrite is not None and not rewrite_human_owned:
        rewrite_human_owned = _truthy(allow_overwrite)

    # GAP-8.5 这类节号，章号取 GAP- 之后、点号之前
    sec_ch = re.sub(r"^GAP-", "", str(section)).split(".")[0]
    if chapter is not None and sec_ch != re.sub(r"\D", "", str(chapter))[:2]:
        _un = scan_unsourced_numbers(project, text) if not kwargs.get("allow_unsourced") else []
        if _un:
            return {"ok": False, "error": "unsourced_numbers", "section": section,
                    "count": len(_un), "items": _un[:10],
                    "hint": "补 P-id / 标准条款号 / 算式，或改〔待补〕；确需提交用 allow_unsourced=True"}
        return {"ok": False, "error": "chapter_scope_violation",
                "detail": f"本节属于第 {str(section).split('.')[0]} 章，与本章 agent 的 {chapter} 不符"}
    chapter = sec_ch

    c = _db(project)
    state = _section_state_row(c, section)
    current_sha = ((state or {}).get("body_sha256")
                   or _body_sha256(project, section))
    if base_sha256 and base_sha256 != current_sha:
        c.close()
        return {"ok": False, "error": "stale_write", "section": section,
                "base_sha256": base_sha256, "current_sha256": current_sha}

    fp = _write_dir(project) / f"{section}.md"
    old_text = fp.read_text(encoding="utf-8", errors="ignore") if fp.exists() else ""
    old_paras = _load_section_paragraphs(c, section)
    if not old_paras:
        old_paras = [dict(p, owner="ai", human_owned=0, updated_at=None)
                     for p in _body_paragraphs(old_text)]
    _attach_old_paragraph_text(c, section, old_paras, old_text)
    new_paras = _body_paragraphs(text)
    hunks, equal_pairs = _diff_paragraphs(old_paras, new_paras)
    c.close()

    human_kept = sum(1 for old, _ in equal_pairs
                     if int(old.get("human_owned") or 0))
    conflicts = []
    for h in hunks:
        old = h.get("old")
        if (old and int(old.get("human_owned") or 0)
                and h.get("action") in ("replace", "delete")):
            conflicts.append({
                "action": h.get("action"),
                "para_idx": old.get("para_idx"),
                "anchor": old.get("anchor"),
                "old_preview": _preview(old.get("text")),
                "new_preview": _preview((h.get("new") or {}).get("text")),
            })
    if conflicts and not rewrite_human_owned:
        return {"ok": False, "error": "human_owned_conflict", "section": section,
                "conflicts": conflicts, "base_sha256": current_sha,
                "hint": "传 rewrite_human_owned=true 才会覆盖人改段"}

    res = _sync_section_write(project, section, text, actor=actor,
                              human_changes=False, old_paras=old_paras,
                              new_paras=new_paras)
    n = _register_blanks(project, section, text, chapter)
    _tbl_pids, _tbl_nopid = _table_diff_from(project, section, text)   # 重建索引前快照比较
    refresh = _refresh_status(project, section)
    # P0-1：AI 交稿同样要传播影响面（可验证：返回 created 计数）
    impact = {'class': 'none', 'rev_tasks': [], 'skipped': []}
    try:
        _changes = _change_infos_from_hunks(res.get('hunks') or [])
        if _tbl_pids:
            _changes.append({"class": "A", "classify": {"class": "A", "changed_pids": _tbl_pids},
                             "action": "table_cell_change"})
        elif _tbl_nopid:
            _changes.append({"class": "B", "classify": {"class": "B"}, "action": "table_cell_change_nopid"})
        if _changes:
            impact = _log_impact_tasks(project, section, _changes)
    except Exception as _e:
        impact = {'class': 'error', 'error': str(_e), 'rev_tasks': [], 'skipped': []}

    state = res["state"]
    stale = state.get("approved_sha256") != res["body_sha256"]
    out = {'impact': {'class': impact.get('class'), 'created': len(impact.get('rev_tasks') or []), 'skipped': len(impact.get('skipped') or []), 'tasks': impact.get('rev_tasks') or []},"ok": True, "section": section, "actor": actor,
           "blanks_registered": n, "body_sha256": res["body_sha256"],
           "stale": stale, "human_owned_kept": human_kept,
           "gate_advisories": _advisories,
           "file": str((_write_dir(project) / f"{section}.md")
                       .relative_to(PROJECTS / project)),
           "refresh": refresh}
    if conflicts:
        out["rewrote_human_owned"] = len(conflicts)
    if allow_overwrite is not None and _truthy(allow_overwrite):
        out["overwrote_human_edits"] = bool(conflicts)
    return out


def list_feedback(project):
    """写作侧 W- 缺口的回流队列：抽取侧据此补块或补料。"""
    c = _db(project)
    rows = [dict(zip(("gap_id", "chapter", "section", "para_no", "status", "action"), r))
            for r in c.execute("""select gap_id,chapter,section,para_no,status,action
                                  from blank_feedback where status='pending' order by section,para_no""")]
    c.close()
    by_sec = {}
    for r in rows:
        by_sec.setdefault(r["section"], []).append(r)
    return {"count": len(rows), "by_section": by_sec,
            "hint": "逐条判断：能补块的补块（形包侧），能补料的出缺口卡片（客户侧）"}


def resolve_feedback(project, gap_id, action, note=""):
    """抽取侧处理后回写：pending → handled。"""
    c = _db(project)
    cur = c.execute("""update blank_feedback set status='handled', handled_at=?, action=?
                       where gap_id=? and status='pending'""",
                    (datetime.datetime.now().isoformat(timespec="seconds"),
                     f"{action}{('：' + note) if note else ''}", gap_id))
    c.commit()
    left = c.execute("select count(*) from blank_feedback where status='pending'").fetchone()[0]
    c.close()
    return {"ok": cur.rowcount > 0, "gap_id": gap_id, "action": action, "pending_left": left}


def list_blanks(project, chapter=None, section=None):
    c = _db(project)
    q = ("select gap_id,chapter,section,para_no,anchor,status,need,blocking "
         "from blanks where status='open'")
    args = []
    if chapter:
        q += " and chapter=?"
        args.append(chapter)
    if section:
        q += " and section=?"
        args.append(section)
    rows = [dict(zip(("gap_id", "chapter", "section", "para_no", "anchor", "status",
                      "need", "blocking"), r))
            for r in c.execute(q, args)]
    c.close()
    return {"count": len(rows), "blanks": rows}


def get_blank(project, gap_id):
    c = _db(project)
    rows = [dict(zip(("gap_id", "chapter", "section", "para_no", "anchor", "status",
                      "value", "source", "need", "blocking"), r))
            for r in c.execute("""select gap_id,chapter,section,para_no,anchor,status,value,source,need,blocking
                                  from blanks where gap_id=?""", (gap_id,))]
    c.close()
    return {"gap_id": gap_id, "count": len(rows), "instances": rows}


def close_blank(project, gap_id, value, source="", blocking=None):
    """关闭留白；blocking 可选更新，便于客户回填后解除阻断。"""
    c = _db(project)
    now = datetime.datetime.now().isoformat(timespec="seconds")
    if blocking is None:
        c.execute("""update blanks set status='closed', value=?, source=?,
                     closed_at=? where gap_id=? and status='open'""",
                  (value, source, now, gap_id))
    else:
        c.execute("""update blanks set status='closed', value=?, source=?,
                     closed_at=?, blocking=? where gap_id=? and status='open'""",
                  (value, source, now, 1 if blocking else 0, gap_id))
    c.commit()
    if gap_id.startswith("W-"):
        c.execute("""update blank_feedback set status='withdrawn', handled_at=?,
                     action='写作侧自行补齐' where gap_id=? and status='pending'""",
                  (now, gap_id))
        c.commit()
    rows = list(c.execute("select section,para_no,anchor from blanks where gap_id=?", (gap_id,)))
    c.close()
    return {"ok": True, "gap_id": gap_id,
            "rewrite_at": [{"section": r[0], "para_no": r[1], "anchor": r[2]} for r in rows]}


# ---------------------------------------------------------------- 结论（conclusions）
def add_conclusion(project, section, claim):
    """写一条节级结论；同 section 覆盖，重复提交幂等。"""
    claim = str(claim or "").strip()
    if not claim:
        return {"ok": False, "error": "claim_empty"}
    t = tpl()
    sec = t["sections"].get(section)
    ch = sec.get("chapter") if sec else _chapter_of(section)
    c = _db(project)
    old = c.execute("select count(*) from conclusions where section=?", (section,)).fetchone()[0]
    c.execute("delete from conclusions where section=?", (section,))
    c.execute("insert into conclusions(section,chapter,claim,supports,created_at) values(?,?,?,?,?)",
              (section, ch, claim, None, datetime.datetime.now().isoformat(timespec="seconds")))
    c.commit()
    c.close()
    out = {"ok": True, "section": section, "chapter": ch, "claim": claim, "replaced": old}
    if len(claim) > 120:
        out["warning"] = f"claim {len(claim)} 字，建议 ≤120 字"
    return out


def list_conclusions(project, chapter=None):
    """读结论；chapter 可传 4、"第4章" 或 "4.1"（按章过滤）。"""
    c = _db(project)
    q = "select section, chapter, claim, created_at from conclusions"
    args = ()
    if chapter is not None:
        ch = _chapter_of(str(chapter).lstrip("第").rstrip("章"))
        if ch is not None:
            q += " where chapter=?"
            args = (ch,)
    q += " order by chapter, section"
    rows = [{"section": r[0], "chapter": r[1], "claim": r[2], "created_at": r[3]}
            for r in c.execute(q, args)]
    c.close()
    return {"count": len(rows), "conclusions": rows}


# ---------------------------------------------------------------- 依赖图（deps）
def _load_deps(c):
    """读出依赖边，按参数名/节号分组后供 affected 使用。"""
    cols = ("parent", "child", "param_name", "from_raw", "section_from", "section_to",
            "status", "parent_title", "child_title")
    rows = []
    for r in c.execute(f"select {','.join(cols)} from deps"):
        rows.append(dict(zip(cols, r)))
    return rows


def _display_fact(edge_list, fact):
    """给 fact_key 找一个人读的名字（优先依赖边里的标题）。"""
    if not fact:
        return "（未解析）"
    for e in edge_list:
        if e.get("parent") == fact and e.get("parent_title"):
            return e["parent_title"]
        if e.get("child") == fact and e.get("child_title"):
            return e["child_title"]
    # 再从模板标题反查
    for sid, sec in tpl()["sections"].items():
        for b in sec["blocks"]:
            if normalize_fact_key(b.get("title") or b.get("name")) == fact:
                return b.get("title") or b.get("name") or fact
    return fact


def _resolve_affected_key(project, key):
    """把 affected 的 key 解析成「节 / fact_key / 参数边」之一。"""
    key = str(key or "").strip()
    t = tpl()
    if key in t["sections"]:
        return {"kind": "section", "section": key}

    c = _db(project)
    edges_all = _load_deps(c)
    # 1) slots 里已登记的 fact_key
    row = c.execute("select fact_key from slots where fact_key=? limit 1", (key,)).fetchone()
    if row:
        c.close()
        return {"kind": "fact", "fact": key}
    # 2) deps 里出现过的 fact_key（即使该节还没交稿也能追踪）
    if any(e.get("status") == "resolved" and key in (e.get("parent"), e.get("child"))
           for e in edges_all):
        c.close()
        return {"kind": "fact", "fact": key}
    # 3) 数据库里的 slot 名
    row = c.execute("select slot, fact_key from slots where slot=? order by section limit 1", (key,)).fetchone()
    if row:
        c.close()
        return {"kind": "fact", "fact": row[1] or normalize_fact_key(row[0])}
    c.close()

    # 4) 模板块 id / 标题 / 名称（精确）
    hits = [(sid, b) for sid, sec in t["sections"].items() for b in sec["blocks"]
            if key in (b.get("id"), b.get("title"), b.get("name"))]
    if len(hits) == 1:
        sid, b = hits[0]
        return {"kind": "fact", "fact": normalize_fact_key(b.get("title") or b.get("name")),
                "section": sid}
    # 5) 规范化标题唯一命中（不猜多义）
    nk = normalize_fact_key(key)
    nhits = [(sid, b) for sid, sec in t["sections"].items() for b in sec["blocks"]
             if normalize_fact_key(b.get("title") or b.get("name")) == nk]
    if len(nhits) == 1:
        sid, b = nhits[0]
        return {"kind": "fact", "fact": nk, "section": sid}

    # 6) 依赖参数名 / 原始 from 文本
    edges = [e for e in edges_all if key in (e.get("param_name"), e.get("from_raw"))]
    if edges:
        return {"kind": "edge", "edges": edges}
    return {"kind": "unknown", "key": key}


def _sections_for_fact(c, fact):
    """同一 fact_key 在 slots / facts / fact_locations 里出现过的节。"""
    if not fact:
        return set()
    secs = {r[0] for r in c.execute("select distinct section from slots where fact_key=?", (fact,)) if r[0]}
    pids = {r[0] for r in c.execute("select distinct pid from slots where fact_key=? and pid is not null", (fact,))}
    for pid, subject in c.execute("select pid, subject from facts"):
        if normalize_fact_key(subject) == fact:
            pids.add(pid)
    if pids:
        q = "select distinct section from fact_locations where pid in (%s)" % ",".join("?" * len(pids))
        secs |= {r[0] for r in c.execute(q, tuple(pids)) if r[0]}
    return secs


def affected(project, key, autolog=False):
    """从 key 出发，沿 deps 做 2 层双向 BFS，并合并 fact_locations 的引用节。

    key 可为 fact_key、slot 名、节号；也接受 params 里的参数名（如「教职工数」）。
    """
    c = _db(project)
    edges = _load_deps(c)
    resolved_edges = [e for e in edges if e.get("status") == "resolved" and e.get("parent") and e.get("child")]
    root = _resolve_affected_key(project, key)

    downstream, upstream = [], []
    down_seen, up_seen = {}, {}

    def section_of_fact(fact):
        for e in edges:
            if e.get("child") == fact and e.get("section_to"):
                return e["section_to"]
            if e.get("parent") == fact and e.get("section_from"):
                return e["section_from"]
        return None

    def push_down(fact, path):
        if fact in down_seen:
            return
        down_seen[fact] = path
        downstream.append({"section": section_of_fact(fact), "fact": _display_fact(edges, fact),
                           "fact_key": fact, "path": path})

    def push_up(fact, path):
        if fact in up_seen:
            return
        up_seen[fact] = path
        upstream.append({"section": section_of_fact(fact), "fact": _display_fact(edges, fact),
                         "fact_key": fact, "path": path})

    # BFS：depth 表示已经走过的依赖跳数，最多 2 跳
    def walk(start, down_depth=0, up_depth=0, start_path=None):
        base = list(start_path) if start_path else [_display_fact(edges, start)]
        dq = collections.deque([(start, base, down_depth)])
        uq = collections.deque([(start, list(base), up_depth)])
        # 下游方向
        while dq:
            node, path, d = dq.popleft()
            if d >= 2:
                continue
            for e in resolved_edges:
                if e["parent"] == node:
                    nxt = e["child"]
                    np = path + [_display_fact(edges, nxt)]
                    if nxt not in down_seen:
                        push_down(nxt, np)
                        dq.append((nxt, np, d + 1))
        # 上游方向
        while uq:
            node, path, d = uq.popleft()
            if d >= 2:
                continue
            for e in resolved_edges:
                if e["child"] == node:
                    nxt = e["parent"]
                    np = path + [_display_fact(edges, nxt)]
                    if nxt not in up_seen:
                        push_up(nxt, np)
                        uq.append((nxt, np, d + 1))

    start_facts = []
    if root["kind"] == "fact":
        start_facts = [root["fact"]]
        # 根事实本身不算「受影响」，只用于防环
        for f in start_facts:
            base = [_display_fact(edges, f)]
            down_seen[f] = base
            up_seen[f] = list(base)
        for f in start_facts:
            walk(f, 0, 0, [_display_fact(edges, f)])
    elif root["kind"] == "edge":
        # 先把种子节点放进去，保证 path 从用户给的 key 开始
        for e in root["edges"]:
            if e.get("status") != "resolved":
                continue
            p, ch = e.get("parent"), e.get("child")
            if ch:
                push_down(ch, [str(key), _display_fact(edges, ch)])
            if p:
                push_up(p, [str(key), _display_fact(edges, p)])
        for e in root["edges"]:
            if e.get("status") != "resolved":
                continue
            p, ch = e.get("parent"), e.get("child")
            if p:
                walk(p, 0, 1, [str(key), _display_fact(edges, p)])
            if ch:
                walk(ch, 1, 0, [str(key), _display_fact(edges, ch)])
    elif root["kind"] == "section":
        sec = root["section"]
        for e in resolved_edges:
            if e.get("section_to") == sec and e.get("child"):
                push_down(e["child"], [_display_fact(edges, e["child"])])
                walk(e["child"], 0, 0)
            if e.get("section_from") == sec and e.get("parent"):
                push_up(e["parent"], [_display_fact(edges, e["parent"])])
                walk(e["parent"], 0, 0)

    # fact_locations / slots 的同事实引用节
    sections = set()
    for item in downstream + upstream:
        if item.get("section"):
            sections.add(item["section"])
    for f in set(list(down_seen) + list(up_seen) + start_facts):
        sections |= _sections_for_fact(c, f)
    sections = sorted(sections)

    # 未解析依赖：与本次波及的节相关的前 20 条
    unresolved = []
    for e in edges:
        if e.get("status") != "unresolved":
            continue
        if (e.get("section_to") in sections or e.get("section_from") in sections
                or e.get("section_to") == (root.get("section"))):
            unresolved.append({"from_raw": e.get("from_raw"), "param_name": e.get("param_name"),
                               "section_to": e.get("section_to"), "section_from": e.get("section_from")})
    unresolved = unresolved[:20]

    c.close()

    # 自动登记 CAUSAL 回改任务（同 section+reason 已 open 则跳过）
    logged, skipped = [], []
    if autolog:
        root_label = key
        for item in downstream + upstream:
            sec = item.get("section")
            if not sec:
                continue
            reason = f"上游参数变更：{root_label} → {item['fact']}"
            c2 = _db(project)
            exists = c2.execute("""select 1 from rev_tasks where section=? and reason=? and status='open'
                                   limit 1""", (sec, reason)).fetchone()
            c2.close()
            if exists:
                skipped.append({"section": sec, "reason": reason})
                continue
            r = add_rev_task(project, sec, reason, level="CAUSAL", source="affected")
            logged.append({"section": sec, "task_id": r.get("task_id"), "reason": reason})

    return {"root": key, "root_kind": root["kind"],
            "downstream": downstream, "upstream": upstream,
            "sections": sections, "unresolved": unresolved,
            "logged": logged, "skipped": skipped}


# ---------------------------------------------------------------- 缺口清单导出/回填
def _gap_need_text(need, gap_id):
    """现有 12 行 need 存的是 gap_id 本身，导出时不要复制脏数据。"""
    need = (need or "").strip()
    if not need or need == gap_id:
        return "（未描述，需抽取侧补充）"
    return need


def export_gaps_xlsx(project):
    """导出缺口清单 CSV（UTF-8-SIG，Excel 可直接打开）。

    函数名保留 export_gaps_xlsx 以兼容调用；当前固定产出 CSV，不依赖 openpyxl。
    """
    c = _db(project)
    rows = list(c.execute("""select gap_id,chapter,section,para_no,need,status,value,source,blocking
                             from blanks order by section, para_no, gap_id"""))
    c.close()
    out = PROJECTS / project / "缺口清单.csv"
    out.parent.mkdir(parents=True, exist_ok=True)
    with open(out, "w", encoding="utf-8-sig", newline="") as f:
        w = csv.writer(f)
        w.writerow(["编号", "章节", "缺什么", "责任方", "需要时点", "是否阻断", "客户答复", "附件路径"])
        for r in rows:
            gid, chapter, section, para_no, need, status, value, source, blocking = r
            owner = "客户" if str(gid).startswith("G-") else "抽取侧"
            w.writerow([gid, section or chapter, _gap_need_text(need, gid),
                        owner, "可研编制阶段", "是" if blocking else "否",
                        value or "", source or ""])
    open_n = sum(1 for r in rows if r[5] == "open")
    return {"ok": True, "file": str(out), "rows": len(rows), "open": open_n,
            "blocking_open": sum(1 for r in rows if r[5] == "open" and r[8]),
            "columns": ["编号", "章节", "缺什么", "责任方", "需要时点", "是否阻断", "客户答复", "附件路径"]}


def _resolve_input_path(project, path):
    p = pathlib.Path(path)
    if p.is_absolute():
        return p
    for base in (PROJECTS / project, WS_ROOT, pathlib.Path.cwd()):
        cand = base / p
        if cand.exists():
            return cand
    return PROJECTS / project / p


def import_gap_answers(project, path):
    """读回填后的缺口 CSV：有「客户答复」的行关闭留白，无答复的保持 open。"""
    p = _resolve_input_path(project, path)
    if not p.exists():
        return {"ok": False, "error": "file_not_found", "path": str(p)}
    c = _db(project)
    existing = {r[0] for r in c.execute("select gap_id from blanks")}
    c.close()
    total = answered = kept = 0
    closed, not_found = [], []
    with open(p, encoding="utf-8-sig", newline="") as f:
        for row in csv.DictReader(f):
            total += 1
            gid = (row.get("编号") or "").strip()
            answer = (row.get("客户答复") or "").strip()
            attach = (row.get("附件路径") or "").strip()
            if not gid:
                continue
            if not answer:
                kept += 1
                continue
            answered += 1
            if gid not in existing:
                not_found.append(gid)
                continue
            close_blank(project, gid, answer, attach)
            closed.append(gid)
    return {"ok": True, "file": str(p), "total": total, "answered": answered,
            "closed": len(closed), "kept_open": kept, "not_found": not_found}


# ---------------------------------------------------------------- 交付门禁
NEXT_ACTION = {
    "rev_task": ("按 level 处置回改任务（SYNC 必改 / REVIEW 送审 / CAUSAL 核对），改后复审",
                 "submit_draft + close_rev_task"),
    "rev_task_causal": ("核对受波及节结论是否仍成立，必要时重写该节", "submit_draft"),
    "rev_task_review": ("送审该节，审核通过后关闭任务", "close_rev_task"),
    "blank": ("向客户/设计单位补齐材料，用 intake_batch 导入后按 rewrite_at 重写",
              "intake_batch"),
    "body_stale": ("正文已变但未复审：先跑审核再交付", "eval_record + approve_section"),
    "conflict": ("冲突两侧并列后交主管部门裁决，不自行选值", "get_conflicts"),
}


def can_deliver(project):
    """判断项目能否交付：覆盖、回改、冲突候选、阻断缺口 + 人工改稿失效/ SYNC 分类。"""
    t = tpl()
    blockers = []
    hints = []      # 提示型：不参与 ok 判定，避免影响既有交付门禁
    dbp = PROJECTS / project / "报告上下文.db"

    # 1) 每章已完成节数 vs 总数（已完成 = 正文已交）
    write_dir = _write_dir(project)
    written = {p.stem for p in write_dir.glob("*.md")} if write_dir.exists() else set()
    # 已交 = 文件存在 且 正文有实质内容（≥200 字）且 该节槽位覆盖 ≥ 块数
    dbq = _db(project)
    covered = {r[0]: r[1] for r in dbq.execute("select section, count(*) from slots group by section")}
    # 已在 pid_ledger 登记为 missing 的块，也算"已记账"（有事实身份，只是无值）
    try:
        for _s2, _n2 in dbq.execute("select section, count(*) from pid_ledger where state='missing' group by section"):
            covered[_s2] = covered.get(_s2, 0) + _n2
    except Exception:
        pass
    dbq.close()
    real, thin_slots, never_written = set(), set(), set()
    for sid in written:
        f = write_dir / f"{sid}.md"
        _txt = re.sub(r"<[^>]+>", "", f.read_text(encoding="utf-8", errors="ignore")).strip()
        if len(re.sub(r"\s", "", _txt)) < 200:
            never_written.add(sid)
            continue
        # 覆盖判定只看"值型块"：图件/论证/叙述块不需要事实槽位（2026-12-04 修正）
        _blocks = t["sections"].get(sid, {}).get("blocks") or []
        _val = [b for b in _blocks if (b.get("block_type") in ("table", "scalar"))
                or (b.get("mode") in ("client", "standard", "derive", "retrieve"))]
        if covered.get(sid, 0) < len(_val):
            thin_slots.add(sid)          # 正文已写，但抽取槽位不足
            continue
        real.add(sid)
    written = real
    by_ch = collections.defaultdict(lambda: [0, 0])
    for sid, sec in t["sections"].items():
        ch = str(sec.get("chapter"))
        by_ch[ch][1] += 1
        if sid in written:
            by_ch[ch][0] += 1
    for ch in sorted(by_ch, key=lambda x: int(x) if str(x).isdigit() else 999):
        done, total = by_ch[ch]
        if done < total:
            _secs = [sid for sid, sec in t["sections"].items() if str(sec.get("chapter")) == ch]
            _thin = [x for x in _secs if x in thin_slots]
            _none = [x for x in _secs if x not in written]
            blockers.append({"type": "coverage",
                             "detail": f"第 {ch} 章已完成 {done}/{total} 节",
                             "sections": (_thin + _none)[:6],
                             "thin_slots": _thin[:6],
                             "never_written": _none[:6],
                             "action": ("正文已写但抽取槽位不足→补齐槽位；未写→补正文"
                                        if _thin else "补齐正文并提交审批"),
                             "next_tool": "submit_block" if _thin else "submit_draft"})

    if dbp.exists():
        c = _db(project)
        # 2) 未关闭回改任务
        n_rev = c.execute("select count(*) from rev_tasks where status='open'").fetchone()[0]
        if n_rev:
            blockers.append({"type": "rev_task", "detail": f"open 回改任务 {n_rev} 条"})
        # 2b) 按 level 分组：SYNC / CAUSAL / REVIEW 各自计数
        for lvl, btype in (("SYNC", "rev_task_sync"),
                           ("CAUSAL", "rev_task_causal"),
                           ("REVIEW", "rev_task_review")):
            rows = list(c.execute(
                "select id, section from rev_tasks where status='open' and level=? "
                "order by section, id", (lvl,)))
            if rows:
                refs = "、".join(f"{r[1]}#{r[0]}" for r in rows[:8])
                blockers.append({"type": btype,
                                 "detail": f"open {lvl} 回改任务 {len(rows)} 条：{refs}"})
        # 2c) 兼容旧 blocker 名：SYNC 必改项仍单列
        sync_rows = list(c.execute(
            "select id, section from rev_tasks where status='open' and level='SYNC' "
            "order by section, id"))
        if sync_rows:
            refs = "、".join(f"{r[1]}#{r[0]}" for r in sync_rows[:8])
            blockers.append({"type": "unclosed_rev",
                             "detail": f"open SYNC 回改任务 {len(sync_rows)} 条：{refs}"})
        # 3) 冲突缺候选
        bad_conf = []
        for sec, slot, cand in c.execute("""select section, slot, candidates from slots
                                            where status='conflict'"""):
            try:
                cs = json.loads(cand) if cand else []
            except Exception:
                cs = []
            if len(cs) < 2:
                bad_conf.append(f"{sec} {slot}")
        if bad_conf:
            blockers.append({"type": "conflict",
                             "detail": f"冲突缺候选 {len(bad_conf)} 条：{'、'.join(bad_conf[:5])}"})
        # 4) 阻断型未闭合缺口
        rows = list(c.execute("""select gap_id, section, need from blanks
                                 where status='open' and coalesce(blocking,0)=1"""))
        if rows:
            gids = "、".join(r[0] for r in rows[:8])
            blockers.append({"type": "blank",
                             "detail": f"阻断型未闭合缺口 {len(rows)} 条：{gids}"})
        # 5) DB 模式：按节正文快照 body_sha256 ≠ approved_sha256
        if _db_mode():
            stale_rows = list(c.execute(
                "select section from v_section_stale where body_stale=1 "
                "order by section"))
            if stale_rows:
                secs = "、".join(r[0] for r in stale_rows[:5])
                blockers.append({"type": "body_stale",
                                 "detail": f"正文快照未复审 {len(stale_rows)} 节：{secs}"})
        c.close()

    # 5b) YAML 模式：沿用 .human_owned YAML 的 body_sha256 判定
    if not _db_mode():
        hdir = write_dir / ".human_owned"
        stale = []
        if hdir.exists():
            for hp in sorted(hdir.glob("*.yaml")):
                try:
                    hy = yaml.safe_load(hp.read_text(encoding="utf-8")) or {}
                except Exception:
                    stale.append(f"{hp.stem}(yaml_unreadable)")
                    continue
                if not isinstance(hy, dict):
                    stale.append(f"{hp.stem}(yaml_invalid)")
                    continue
                sec = str(hy.get("section") or hp.stem)
                recorded = hy.get("body_sha256")
                current = _body_sha256(project, sec)
                if not recorded or recorded != current:
                    stale.append(sec)
        if stale:
            blockers.append({"type": "body_stale",
                             "detail": f"人工改稿后正文已变化、尚未复审 {len(stale)} 节："
                                       f"{'、'.join(stale[:8])}"})

    # 提示型 PID 检查点提醒（不阻断交付，不进入 blockers）
    probe_hint = _pid_probe_uncheckpointed(project)
    if probe_hint.get("error"):
        hints.append({"type": "pid_probe_error", "level": "hint",
                      "detail": f"PID 探针不可用：{probe_hint.get('error')}",
                      "log": probe_hint.get("logged")})
    elif probe_hint.get("baseline_missing"):
        hints.append({"type": "pid_checkpoint", "level": "hint",
                      "detail": "尚未建立 pid 检查点基线；"
                                "运行 python3 gen/pid_probe.py checkpoint --note 基线",
                      "next_tool": "pid_checkpoint"})
    elif probe_hint.get("count", 0) > 0:
        pc = probe_hint.get("counts") or {}
        detail_bits = " / ".join(
            f"{k} {pc.get(k, 0)}" for k in
            ("value_changed", "cited", "uncited", "created", "removed")
            if pc.get(k))
        last = probe_hint.get("last_run") or {}
        hints.append({
            "type": "pid_checkpoint", "level": "hint",
            "detail": f"自上次 checkpoint 以来有 {probe_hint['count']} 处 pid "
                      f"变更未打检查点（{detail_bits or '见 pid_probe diff'}；"
                      f"最近 run #{last.get('id')} {last.get('at')}）",
            "counts": pc,
            "last_run": last,
            "next_tool": "pid_checkpoint",
            "action": "运行 python3 gen/pid_probe.py checkpoint --note '<阶段>'",
        })
    # P4-D1/D2：逐节 approved + 有效判定（同口径，V6-H2）
    approval = {"unapproved_sections": [], "stale_verdict_sections": [],
                "valid_verdict_sections": [], "legacy_approved_sections": [],
                "approved_sections": [], "unaudited_sections": [],
                "counts": {}}
    try:
        approval = approval_report(project)
        if approval.get("unapproved_sections"):
            secs = [x.get("section") for x in approval["unapproved_sections"]]
            blockers.append({
                "type": "unapproved_section",
                "detail": f"未批准/批准已失效 {len(secs)} 节："
                          f"{'、'.join(str(s) for s in secs[:10])}",
                "sections": secs,
                "counts": approval.get("counts")})
        if approval.get("stale_verdict_sections"):
            secs = [x.get("section") for x in approval["stale_verdict_sections"]]
            blockers.append({
                "type": "stale_verdict",
                "detail": f"判定已过期 {len(secs)} 节（同口径哈希不符）："
                          f"{'、'.join(str(s) for s in secs[:10])}",
                "sections": secs})
        if approval.get("unaudited_sections"):
            secs = [x.get("section") for x in approval["unaudited_sections"]]
            blockers.append({
                "type": "unaudited_section",
                "detail": f"从未审核 {len(secs)} 节："
                          f"{'、'.join(str(s) for s in secs[:10])}",
                "sections": secs})
    except Exception as exc:  # noqa: BLE001 - P1-2：门禁失败必须可见
        rec = _pid_probe_log_failure(project, "can_deliver.approval", exc)
        blockers.append({"type": "approval_check_error",
                         "detail": f"批准/判定核对失败：{type(exc).__name__}: {exc}",
                         "logged": rec, "log": str(WS_ROOT / "评估" / "probe-gate.log")})

    # P4-D3：四账缺口进入交付门禁（A-PID-RECONCILE）
    pid_counts = {}
    pid_accounts = {}
    try:
        import _probe as _probe_mod
        pid_status_local = _probe_mod._local_status(project)
        pid_counts = pid_status_local.get("counts") or {}
        pid_accounts = pid_status_local.get("accounts") or {}
        if int(pid_counts.get("dangling", 0)) > 0:
            blockers.append({"type": "pid_dangling",
                             "detail": f"正文引用了库内不存在的 pid {pid_counts['dangling']} 个",
                             "counts": pid_counts,
                             "next_tool": "pid_missing"})
        if int(pid_counts.get("missing", 0)) > 0:
            # 归因判定（2026-12-04）：合理缺口只登记不阻断；欠账才阻断
            _legit = _backlog = _unknown = None
            try:
                import json as _json2, subprocess as _sp2, sys as _s5
                _base2 = PROJECTS.parent
                _gp = _sp2.run([_s5.executable, str(_base2 / "gen" / "gap_attribution.py"),
                                "--project", project, "--json"],
                               cwd=str(_base2), capture_output=True, text=True, timeout=180)
                _gj = _json2.loads((_gp.stdout or "{}").strip().splitlines()[-1])
                _legit, _backlog, _unknown = _gj.get("legit"), _gj.get("backlog"), _gj.get("unknown")
            except Exception:
                pass
            if _backlog:
                blockers.append({"type": "pid_backlog",
                                 "detail": f"可补欠账 {_backlog} 条（其中缺槽 {pid_counts['missing']} 块）",
                                 "action": "按 评估/缺口归因.md 的『欠账』行补槽", "next_tool": "pid_missing"})
            if _legit:
                hints.append({"level": "hint", "type": "pid_legit_gap",
                              "detail": f"合理缺口 {_legit} 条（缺料/缺标准/待确认），已登记不阻断",
                              "action": "保持留白并跟催材料"})
            if _unknown:
                hints.append({"level": "hint", "type": "pid_unknown_gap",
                              "detail": f"线索不足 {_unknown} 条，需人工判性质",
                              "action": "见 评估/缺口归因.md"})
        if int(pid_counts.get("orphan", 0)) > 0:
            blockers.append({"type": "pid_unused",
                             "detail": f"有值但正文未引用 {pid_counts['orphan']} 个 pid",
                             "counts": pid_counts,
                             "next_tool": "pid_status"})
    except Exception as exc:  # noqa: BLE001 - 探针失败 fail-visible
        rec = _pid_probe_log_failure(project, "can_deliver.pid_reconcile", exc)
        blockers.append({"type": "pid_probe_error",
                         "detail": f"四账探针不可用：{type(exc).__name__}: {exc}",
                         "logged": rec,
                         "log": str(WS_ROOT / "评估" / "probe-gate.log")})

    # P4：最新 commit 的 blocker 级 gate_results 全绿才能交付（v0.3 §7.3-5）
    version_info = {"ok": False, "error": "not_checked"}
    try:
        version_info = version_summary(project)
        head = version_info.get("head") or {}
        failed = [g for g in (version_info.get("gate_results") or [])
                  if g.get("level") == "blocker" and g.get("status") == "fail"]
        if failed:
            blockers.append({
                "type": "gate_result",
                "detail": "最新 commit 的 blocker 级判据未通过："
                          + "、".join(f"{g['gate_id']}" for g in failed[:8]),
                "commit_id": head.get("id"), "gates": failed})
    except Exception as exc:  # noqa: BLE001
        rec = _pid_probe_log_failure(project, "can_deliver.version", exc)
        version_info = {"ok": False, "error": f"{type(exc).__name__}: {exc}",
                        "logged": rec}

    for b in blockers:
        act = NEXT_ACTION.get(b.get("type"))
        if act and "action" not in b:
            b["action"], b["next_tool"] = act
    return {"ok": not blockers, "blockers": blockers, "hints": hints,
            "unapproved_sections": approval.get("unapproved_sections") or [],
            "stale_verdict_sections": approval.get("stale_verdict_sections") or [],
            "valid_verdict_sections": approval.get("valid_verdict_sections") or [],
            "legacy_approved_sections": approval.get("legacy_approved_sections") or [],
            "approved_sections": approval.get("approved_sections") or [],
            "unaudited_sections": approval.get("unaudited_sections") or [],
            "approval_counts": approval.get("counts") or {},
            "pid_accounts": pid_accounts,
            "pid_counts": pid_counts,
            "version": version_info,
            "summary": {"written_sections": len(written),
                        "total_sections": len(t["sections"])}}


# ---------------------------------------------------------------- 工具声明
EXTRACT_TOOLS = [
    {"name": "list_blocks", "description": "按章列出块（含 mode、当前是否已回执）",
     "inputSchema": {"type": "object", "properties": {"chapter": {"type": "string"}, "project": {"type": "string"}},
                     "required": ["chapter"]}},
    {"name": "get_block", "description": "取单块完整定义（shape/inputs/search_hints/calc/forbid）",
     "inputSchema": {"type": "object", "properties": {"block": {"type": "string"}}, "required": ["block"]}},
    {"name": "get_standards", "description": "取某节应引用的标准",
     "inputSchema": {"type": "object", "properties": {"section": {"type": "string"}}, "required": ["section"]}},
    {"name": "submit_block", "description": "提交一个块的抽取结果（提交即校验）",
     "inputSchema": {"type": "object", "properties": {
         "project": {"type": "string"}, "block": {"type": "string"}, "payload": {"type": "object"}},
         "required": ["project", "block", "payload"]}},
    {"name": "snapshot", "description": "把当前 db 里的全部槽位固化为一条运行快照（可 diff / 可回放）",
     "inputSchema": {"type": "object", "properties": {
         "project": {"type": "string"}, "note": {"type": "string"}}, "required": ["project"]}},
    {"name": "list_feedback", "description": "抽取侧取回：写作侧新发现的 W- 缺口，需要补块或补料",
     "inputSchema": {"type": "object", "properties": {"project": {"type": "string"}},
                     "required": ["project"]}},
    {"name": "resolve_feedback", "description": "抽取侧处理完一条 W- 缺口：标记补块/补料/不适用",
     "inputSchema": {"type": "object", "properties": {
         "project": {"type": "string"}, "gap_id": {"type": "string"},
         "action": {"type": "string", "description": "补块 | 补料 | 不适用"},
         "note": {"type": "string"}}, "required": ["project", "gap_id", "action"]}},
    {"name": "coverage", "description": "返回覆盖率、状态分布与下一步动作",
     "inputSchema": {"type": "object", "properties": {"project": {"type": "string"}}, "required": ["project"]}},
]

WRITE_TOOLS = [
    {"name": "list_sections", "description": "章级 agent 的入口：本章有哪些节、各自状态（未交/已交/留白数）",
     "inputSchema": {"type": "object", "properties": {"project": {"type": "string"}, "chapter": {"type": "string"}},
                     "required": ["project", "chapter"]}},
    {"name": "get_section_pack", "description": "一节的写作输入包：条款/子章节/形参数/骨架/条目/前章结论/禁令，一次给全",
     "inputSchema": {"type": "object", "properties": {"project": {"type": "string"}, "section": {"type": "string"}},
                     "required": ["project", "section"]}},
    {"name": "export_section_pack", "description": "降级出口：把某一节的输入包导出成 md 快照（MCP 不可用或人工审阅时用）",
     "inputSchema": {"type": "object", "properties": {"project": {"type": "string"}, "section": {"type": "string"}},
                     "required": ["project", "section"]}},
    {"name": "submit_draft", "description": "交稿：章号/base_sha256 校验、段落对齐、写盘、更新按节快照并重建索引；人改段冲突时返回 human_owned_conflict",
     "inputSchema": {"type": "object", "properties": {
         "project": {"type": "string"}, "section": {"type": "string"}, "text": {"type": "string"},
         "chapter": {"type": "string", "description": "可选：本章 agent 的章号，用于越界拦截"},
         "actor": {"type": "string", "description": "写入者，默认 ai"},
         "base_sha256": {"type": "string", "description": "可选：期望的当前正文快照，不一致返回 stale_write"},
         "rewrite_human_owned": {"type": "boolean", "description": "可选：允许覆盖 human_owned 段"},
         "allow_overwrite": {"type": "boolean", "description": "旧参数，等价 rewrite_human_owned=true"}},
         "required": ["project", "section", "text"]}},
    {"name": "list_human_owned", "description": "列出 section_paragraphs 中 human_owned=1 的段落（DB 为唯一来源）",
     "inputSchema": {"type": "object", "properties": {
         "project": {"type": "string"}, "section": {"type": "string"}},
         "required": ["project"]}},
    {"name": "submit_human_edit", "description": "人工改稿：变化段记 human_owned，更新快照/索引并生成 SYNC/CAUSAL/REVIEW",
     "inputSchema": {"type": "object", "properties": {
         "project": {"type": "string"}, "section": {"type": "string"},
         "text": {"type": "string", "description": "完整正文或正文片段"},
         "path": {"type": "string", "description": "也可从文件读取"},
         "base_sha256": {"type": "string", "description": "可选：期望的当前正文快照"}},
         "required": ["project", "section"]}},
    {"name": "detect_human_edit", "description": "比对文件正文与 section_state；有变化则自动登记人工改稿",
     "inputSchema": {"type": "object", "properties": {
         "project": {"type": "string"}, "section": {"type": "string"}},
         "required": ["project", "section"]}},
    {"name": "approve_section", "description": "审批本节：approved_sha256=body_sha256，关闭本节 open REVIEW 任务",
     "inputSchema": {"type": "object", "properties": {
         "project": {"type": "string"}, "section": {"type": "string"},
         "reviewer": {"type": "string"}, "note": {"type": "string"}},
         "required": ["project", "section", "reviewer"]}},
    {"name": "section_status", "description": "节状态：哈希/stale、段落 owner 统计、open 任务",
     "inputSchema": {"type": "object", "properties": {
         "project": {"type": "string"}, "section": {"type": "string"}},
         "required": ["project", "section"]}},
    {"name": "propose_patch", "description": "逐段 diff（不落库）：返回 hunk、A/B 分级与 human_owned 标记",
     "inputSchema": {"type": "object", "properties": {
         "project": {"type": "string"}, "section": {"type": "string"},
         "text": {"type": "string"}, "path": {"type": "string"}},
         "required": ["project", "section"]}},
    {"name": "accept_patch", "description": "只应用 accept 指定的 hunk；覆盖人改段必须 rewrite_human_owned+reviewer 并写 rev_tasks.note",
     "inputSchema": {"type": "object", "properties": {
         "project": {"type": "string"}, "section": {"type": "string"},
         "hunks": {"type": "array", "items": {"type": "object"},
                   "description": "propose_patch 返回的 hunks；不传则用 text/path 现算"},
         "accept": {"type": "array", "items": {"type": "string"},
                    "description": "要接受的 hunk_id 或下标；不传=全部"},
         "text": {"type": "string"}, "path": {"type": "string"},
         "reviewer": {"type": "string"}, "note": {"type": "string"},
         "rewrite_human_owned": {"type": "boolean"},
         "base_sha256": {"type": "string"}},
         "required": ["project", "section"]}},
    {"name": "intake_batch", "description": "新料批量写槽（复用 write_slot 来源闸门），返回解锁节与需重写段落锚点；不自动重写正文",
     "inputSchema": {"type": "object", "properties": {
         "project": {"type": "string"},
         "facts": {"type": "array", "items": {"type": "object"},
                   "description": "[{slot|block_id, value, excerpt, sources, rows?}]"}},
         "required": ["project", "facts"]}},
    {"name": "list_blanks", "description": "列出某章/某节未闭合的留白",
     "inputSchema": {"type": "object", "properties": {
         "project": {"type": "string"}, "chapter": {"type": "string"}, "section": {"type": "string"}},
         "required": ["project"]}},
    {"name": "get_blank", "description": "取单个留白：位置锚点与现状，供只重写该段",
     "inputSchema": {"type": "object", "properties": {
         "project": {"type": "string"}, "gap_id": {"type": "string"}}, "required": ["project", "gap_id"]}},
    {"name": "close_blank", "description": "关闭留白：登记补料值与来源，返回需重写的段落锚点",
     "inputSchema": {"type": "object", "properties": {
         "project": {"type": "string"}, "gap_id": {"type": "string"},
         "value": {"type": "string"}, "source": {"type": "string"},
         "blocking": {"type": "boolean", "description": "可选：更新是否阻断交付"}},
         "required": ["project", "gap_id", "value"]}},
    {"name": "get_conflicts", "description": "本节冲突的结构化候选值（≥2 个值+出处+说明），供两侧并列",
     "inputSchema": {"type": "object", "properties": {"project": {"type": "string"}, "section": {"type": "string"}},
                     "required": ["project", "section"]}},
    {"name": "list_rev_tasks", "description": "取回改任务（写作开工先查；不传 section 则全项目）",
     "inputSchema": {"type": "object", "properties": {"project": {"type": "string"}, "section": {"type": "string"}},
                     "required": ["project"]}},
    {"name": "add_rev_task", "description": "登记回改任务（审核 blocker / 客户改数 / 变更波及）",
     "inputSchema": {"type": "object", "properties": {
         "project": {"type": "string"}, "section": {"type": "string"}, "reason": {"type": "string"},
         "back_to": {"type": "string", "enum": ["write", "extract"]},
         "level": {"type": "string", "enum": ["SYNC", "REVIEW", "CAUSAL"]},
         "pid": {"type": "string"}, "source": {"type": "string"}},
         "required": ["project", "section", "reason"]}},
    {"name": "close_rev_task", "description": "关闭回改任务（附处理说明）",
     "inputSchema": {"type": "object", "properties": {
         "project": {"type": "string"}, "task_id": {"type": "integer"},
         "note": {"type": "string"}}, "required": ["project", "task_id"]}},
    {"name": "add_conclusion", "description": "写一条节级结论（同 section 覆盖，重复提交幂等）",
     "inputSchema": {"type": "object", "properties": {
         "project": {"type": "string"}, "section": {"type": "string"}, "claim": {"type": "string"}},
         "required": ["project", "section", "claim"]}},
    {"name": "list_conclusions", "description": "读结论，可按章过滤",
     "inputSchema": {"type": "object", "properties": {
         "project": {"type": "string"}, "chapter": {"type": "string"}}, "required": ["project"]}},
    {"name": "affected", "description": "沿 deps 做 2 层双向 BFS，列出受影响的上下游节；autolog 可登记 CAUSAL 回改",
     "inputSchema": {"type": "object", "properties": {
         "project": {"type": "string"}, "key": {"type": "string"},
         "autolog": {"type": "boolean", "default": False}},
         "required": ["project", "key"]}},
    {"name": "can_deliver", "description": "交付门禁：覆盖/回改/冲突候选/阻断缺口四类检查",
     "inputSchema": {"type": "object", "properties": {"project": {"type": "string"}}, "required": ["project"]}},
    {"name": "export_gaps_xlsx", "description": "导出缺口清单 CSV（UTF-8-SIG）",
     "inputSchema": {"type": "object", "properties": {"project": {"type": "string"}}, "required": ["project"]}},
    {"name": "import_gap_answers", "description": "读回填后的缺口 CSV：有客户答复的行关闭留白",
     "inputSchema": {"type": "object", "properties": {
         "project": {"type": "string"}, "path": {"type": "string"}},
         "required": ["project", "path"]}},
]

ALL_TOOLS = EXTRACT_TOOLS + WRITE_TOOLS


# ---------------------------------------------------------------- 统一分发
def dispatch(name, a):
    """按工具名分发；两个子服务会先按自己的白名单过滤，shape_server 则全量放行。"""
    if name == "list_blocks":
        return list_blocks(a["chapter"], a.get("project"))
    if name == "get_block":
        return get_block(a["block"])
    if name == "get_standards":
        return get_standards(a["section"])
    if name == "submit_block":
        return submit_block(a["project"], a["block"], a.get("payload") or {})
    if name == "snapshot":
        return snapshot(a["project"], a.get("note", ""))
    if name == "list_feedback":
        return list_feedback(a["project"])
    if name == "resolve_feedback":
        return resolve_feedback(a["project"], a["gap_id"], a["action"], a.get("note", ""))
    if name == "coverage":
        return coverage(a["project"])
    if name == "list_sections":
        return list_sections(a["project"], a["chapter"])
    if name == "get_section_pack":
        return get_section_pack(a["project"], a["section"])
    if name == "export_section_pack":
        return export_section_pack(a["project"], a["section"])
    if name == "submit_draft":
        return submit_draft(a["project"], a["section"], a["text"], a.get("chapter"),
                            a.get("actor", "ai"), a.get("base_sha256"),
                            bool(a.get("rewrite_human_owned", False)),
                            a.get("allow_overwrite"))
    if name == "list_human_owned":
        return list_human_owned(a["project"], a.get("section"))
    if name == "submit_human_edit":
        return submit_human_edit(a["project"], a["section"], a.get("text"),
                                 a.get("path"), a.get("base_sha256"))
    if name == "detect_human_edit":
        return detect_human_edit(a["project"], a["section"])
    if name == "approve_section":
        return approve_section(a["project"], a["section"], a.get("reviewer", ""),
                               a.get("note", ""))
    if name == "section_status":
        return section_status(a["project"], a["section"])
    if name == "propose_patch":
        return propose_patch(a["project"], a["section"], a.get("text"),
                             a.get("path"))
    if name == "accept_patch":
        return accept_patch(a["project"], a["section"], a.get("hunks"),
                            a.get("accept"), a.get("text"), a.get("path"),
                            a.get("reviewer"), a.get("note", ""),
                            bool(a.get("rewrite_human_owned", False)),
                            a.get("base_sha256"))
    if name == "intake_batch":
        return intake_batch(a["project"], a.get("facts") or [])
    if name == "list_blanks":
        return list_blanks(a["project"], a.get("chapter"), a.get("section"))
    if name == "get_blank":
        return get_blank(a["project"], a["gap_id"])
    if name == "close_blank":
        return close_blank(a["project"], a["gap_id"], a["value"], a.get("source", ""),
                           a.get("blocking"))
    if name == "get_conflicts":
        return get_conflicts(a["project"], a["section"])
    if name == "list_rev_tasks":
        return list_rev_tasks(a["project"], a.get("section"))
    if name == "add_rev_task":
        return add_rev_task(a["project"], a["section"], a["reason"], a.get("back_to", "write"),
                            a.get("level", "SYNC"), a.get("pid"), a.get("source", "审核"))
    if name == "close_rev_task":
        return close_rev_task(a["project"], int(a["task_id"]), a.get("note", ""))
    if name == "add_conclusion":
        return add_conclusion(a["project"], a["section"], a["claim"])
    if name == "list_conclusions":
        return list_conclusions(a["project"], a.get("chapter"))
    if name == "affected":
        return affected(a["project"], a["key"], bool(a.get("autolog", False)))
    if name == "can_deliver":
        return can_deliver(a["project"])
    if name == "export_gaps_xlsx":
        return export_gaps_xlsx(a["project"])
    if name == "import_gap_answers":
        return import_gap_answers(a["project"], a["path"])
    raise ValueError(f"unknown tool {name}")
