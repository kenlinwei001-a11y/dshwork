#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""PID 探针：给「事实身份(pid)」建立台账、变更历史和检查点。

为什么要有它
------------
可研写作按节纵向切分，pid 却是跨节的横向实体：某一节新增/修改/删除了一个
事实引用，其他节不一定知道。本脚本像软件项目的 git 一样，把 pid 的
值(value_hash)、引用节(cited_sections) 和状态(filled/pending/missing/orphan/
dangling) 固化成可对账的快照，并在 checkpoint 时给出「值变更 / 新增引用 /
减少引用 / 新增 pid / 消失 pid」的明确区分。

三张表（落在项目库 报告上下文.db）
---------------------------------
pid_ledger(pid PK, section, slot, state, value_hash, value_snapshot,
           evidence_hint, cited_sections, first_seen, last_seen, updated_at)
pid_events(id, pid, event, old_hash, new_hash, section, run_id, at, note)
runs(id, at, trigger, note, summary_json, sha256)

关键判定
--------
* 同一 pid 的 value_hash 变化 → value_changed（算值变更，才应触发 SYNC）
* 仅 cited_sections 增加 → cited（不算值变更，不触发 SYNC）
* 仅 cited_sections 减少 → uncited
* 账本里新出现/消失的 pid → created / removed

状态口径
--------
账本 state 单值、互斥，优先级：dangling > missing > pending > orphan > filled
  dangling  正文引用但 slots 无此 pid
  missing   模板块应有、但 slots 无对应槽
  pending   槽存在但无值
  orphan    有值但正文未引用
  filled    有值且正文至少一处引用
对外计数同时给出「四账口径」：有值 = filled + orphan（orphan 与 filled 重叠），
因此 B 实有 = 有值 + pending，A 应有 = 有值 + pending + missing，
C 被引用 = B − orphan，D 悬空 = dangling。与 gen/pid_reconcile.py 的四账同口径。

证据线索
--------
experimental 模板 形包/交付/形包模板.yaml 未携带 evidence 字段；本脚本优先从
形包/形包.yaml（同一 429 块的增强源）读取 evidence，读不到时在 missing 输出中
退回模板块 search_hints + inputs，并标明 evidence_from，避免把「没有线索」误当
「没有找到」。

用法
----
  python3 gen/pid_probe.py status   [--project P] [--json]
  python3 gen/pid_probe.py missing  [--project P] [--limit 50] [--state missing] [--json]
  python3 gen/pid_probe.py checkpoint --note "第5章 5.1 交稿" [--project P] [--json]
  python3 gen/pid_probe.py diff [run_id] [run_id2] [--project P] [--section 10.1] [--json]
  python3 gen/pid_probe.py log      [--project P] [--limit 20] [--json]

失败不静默：所有异常都会写 评估/probe-gate.log，并在 `status` 的「最近失败」中显示。
"""
from __future__ import annotations

import argparse
import collections
import datetime
import hashlib
import json
import os
import pathlib
import re
import sqlite3
import sys
import traceback

ROOT = pathlib.Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "形包" / "mcp"))
import _core  # noqa: E402

PID_RE = re.compile(r"〔(P-[0-9a-f]+)〕")
LOG_PATH = pathlib.Path(os.environ.get(
    "PID_PROBE_LOG", str(ROOT / "评估" / "probe-gate.log")))
SCHEMA_VERSION = "2026-12-04.1800"
DEFAULT_PROJECT = os.environ.get("SHAPE_PKG_PROJECT", "loop-将台乡")

STATE_ORDER = ("dangling", "missing", "pending", "orphan", "filled")
STATE_PRIORITY = {s: i for i, s in enumerate(STATE_ORDER)}
CTX = {"project": None, "db": None, "section": None}


# ---------------------------------------------------------------- 小工具
def now_iso():
    """微秒级时间戳：连续两次 checkpoint 也不会得到相同的 at/sha256。"""
    return datetime.datetime.now().isoformat(timespec="microseconds")


def _norm(value):
    return str(value if value is not None else "").strip()


def _project_db(project=None, db_path=None):
    if db_path:
        return pathlib.Path(db_path)
    project = project or DEFAULT_PROJECT
    return _core.PROJECTS / project / "报告上下文.db"


def connect(project=None, db_path=None):
    p = _project_db(project, db_path)
    p.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(str(p))
    conn.row_factory = sqlite3.Row
    return conn


def ensure_schema(conn):
    """只建本探针的三张表；不触碰 slots/facts/rev_tasks 等既有表。"""
    conn.executescript("""
    create table if not exists pid_ledger(
      pid text primary key,
      section text,
      slot text,
      state text,
      value_hash text,
      value_snapshot text,
      evidence_hint text,
      cited_sections text,
      first_seen text,
      last_seen text,
      updated_at text,
      has_slot integer,
      has_value integer,
      has_citation integer,
      axis_state text);
    create index if not exists idx_pid_ledger_state on pid_ledger(state);
    create index if not exists idx_pid_ledger_section on pid_ledger(section);

    create table if not exists pid_events(
      id integer primary key autoincrement,
      pid text,
      event text,
      old_hash text,
      new_hash text,
      section text,
      run_id integer,
      at text,
      note text,
      old_value_json text,
      new_value_json text);
    create index if not exists idx_pid_events_pid on pid_events(pid);
    create index if not exists idx_pid_events_run on pid_events(run_id);

    create table if not exists runs(
      id integer primary key autoincrement,
      at text,
      trigger text,
      note text,
      summary_json text,
      sha256 text);
    """)
    # v0.4 §5 三轴增量列：旧库通过 ALTER 补齐，绝不重建表。
    lcols = _table_columns(conn, "pid_ledger")
    for col, decl in (("has_slot", "integer"), ("has_value", "integer"),
                      ("has_citation", "integer"), ("axis_state", "text")):
        if col not in lcols:
            conn.execute(f"alter table pid_ledger add column {col} {decl}")
    ecols = _table_columns(conn, "pid_events")
    for col, decl in (("old_value_json", "text"), ("new_value_json", "text")):
        if col not in ecols:
            conn.execute(f"alter table pid_events add column {col} {decl}")
    # P2-C1：版本层 events 是唯一新事件流；pid_events 保留为兼容投影。
    try:
        import version_store
        version_store.ensure_schema(conn)
    except Exception as exc:  # noqa: BLE001 - 事件表缺失必须留痕
        log_failure("pid_probe.version_schema", exc)
    conn.commit()


def _table_exists(conn, name):
    return conn.execute(
        "select 1 from sqlite_master where type in ('table','view') and name=?",
        (name,)).fetchone() is not None


def _table_columns(conn, name):
    try:
        return {r[1] for r in conn.execute(f"PRAGMA table_info({name})")}
    except sqlite3.Error:
        return set()


# ---------------------------------------------------------------- 失败日志（禁止静默）
def log_failure(context, exc=None, project=None, section=None, db_path=None,
                outcome="error", detail=None):
    """把失败写文件日志，并在 probe_gate_failures 表存在时同时落库。

    本函数自身绝不抛异常：最后兜底是 stderr。
    """
    at = now_iso()
    project = project if project is not None else CTX.get("project")
    section = section if section is not None else CTX.get("section")
    if detail is None:
        detail = (f"{type(exc).__name__}: {exc}" if exc is not None
                  else "unknown error")
    rec = {"at": at, "gate": context, "project": project,
           "section": section, "outcome": outcome, "detail": str(detail)[:4000]}
    # 1) 文件日志（固定位置，status 会读）
    try:
        LOG_PATH.parent.mkdir(parents=True, exist_ok=True)
        with open(LOG_PATH, "a", encoding="utf-8") as f:
            f.write(json.dumps(rec, ensure_ascii=False) + "\n")
    except Exception as exc2:  # noqa: BLE001 - 最后兜底到 stderr
        sys.stderr.write(f"[pid_probe] cannot write {LOG_PATH}: {exc2}\n")
    # 2) 兼容既有 probe_gate_failures 表（存在才写，不新建）
    try:
        dbp = _project_db(project, db_path)
        if dbp.exists():
            conn = sqlite3.connect(str(dbp))
            try:
                if _table_exists(conn, "probe_gate_failures"):
                    conn.execute(
                        "insert into probe_gate_failures(gate,project,section,outcome,detail,at) "
                        "values(?,?,?,?,?,?)",
                        (context, project, section, outcome, str(detail)[:4000], at))
                    conn.commit()
            finally:
                conn.close()
    except Exception as exc3:  # noqa: BLE001 - 已写文件日志，这里只补充
        rec["db_log_error"] = f"{type(exc3).__name__}: {exc3}"
    return rec


# ---------------------------------------------------------------- 模板 / 证据
_TPL_CACHE = {"t": None, "blocks": None}
_EVIDENCE_CACHE = {"map": None, "source": None, "errors": []}


def _template_and_blocks():
    if _TPL_CACHE["t"] is None:
        t = _core.tpl()
        blocks = []
        for sid, sec in (t.get("sections") or {}).items():
            for b in sec.get("blocks") or []:
                blocks.append({
                    "section": sid,
                    "block": b,
                    "block_id": b.get("id") or b.get("block_id"),
                    "title": b.get("title") or b.get("name") or "",
                    "mode": b.get("mode"),
                })
        _TPL_CACHE["t"] = t
        _TPL_CACHE["blocks"] = blocks
    return _TPL_CACHE["t"], _TPL_CACHE["blocks"]


def _evidence_map():
    """返回 (by_block_id, by_section_title, source, errors)。

    优先级：活动模板块自带 evidence > 形包/形包.yaml > 形包/形包-v2.yaml。
    活动模板 形包/交付/形包模板.yaml 目前不含 evidence；增强源 形包/形包.yaml
    与活动模板的 429 个块 id 完全对齐（427 个有 evidence，2 个为空）。
    """
    if _EVIDENCE_CACHE["map"] is not None:
        return (_EVIDENCE_CACHE["map"], _EVIDENCE_CACHE["source"],
                _EVIDENCE_CACHE["errors"])
    by_id, by_key, errors = {}, {}, []
    candidates = [ROOT / "形包" / "形包.yaml", ROOT / "形包" / "形包-v2.yaml"]
    source = None
    for path in candidates:
        try:
            import yaml
            loader = getattr(yaml, "CSafeLoader", yaml.SafeLoader)
            data = yaml.load(path.read_text(encoding="utf-8"), Loader=loader) or {}
            for sid, sec in (data.get("sections") or {}).items():
                for s in sec.get("slots") or []:
                    ev = s.get("evidence")
                    if ev:
                        key = (sid, s.get("title") or s.get("name") or "")
                        by_id[s.get("id")] = str(ev)
                        by_id[key] = str(ev)
                        by_key[key] = str(ev)
            if by_id:
                source = str(path)
                break
        except Exception as exc:  # noqa: BLE001 - 记录后继续下一个候选
            errors.append({"path": str(path),
                           "error": f"{type(exc).__name__}: {exc}"})
    # 活动模板自带 evidence（未来版本可能补上）优先
    _, blocks = _template_and_blocks()
    for item in blocks:
        ev = item["block"].get("evidence")
        if ev:
            key = (item["section"], item["title"])
            by_id[item["block_id"]] = str(ev)
            by_id[key] = str(ev)
            by_key[key] = str(ev)
    _EVIDENCE_CACHE.update({"map": by_id, "source": source, "errors": errors})
    return by_id, source, errors


def _block_for(section, slot=None, block_id=None):
    _, blocks = _template_and_blocks()
    if block_id:
        for item in blocks:
            if item["block_id"] == block_id:
                return item
    for item in blocks:
        if item["section"] == section and item["title"] == (slot or ""):
            return item
    return None


def _fallback_hint(item):
    """evidence 缺失时，从模板块 search_hints + inputs 合成可执行线索。"""
    if not item:
        return ""
    b = item["block"]
    parts = []
    if b.get("search_hints"):
        parts.append("检索线索：" + "；".join(str(x) for x in b["search_hints"][:4]))
    if b.get("inputs"):
        parts.append("所需输入：" + "；".join(str(x) for x in b["inputs"][:4]))
    return " / ".join(parts)


def _responsibility(item, state):
    if state == "dangling":
        return "写作（改挂正确 pid 或删除引用）+ 抽取（补槽）"
    if state == "orphan":
        return "写作（决定引用；不引用需在 _repair 说明）"
    if state == "pending":
        return "抽取（补值）；若为缺口则写作侧留白"
    mode = str((item or {}).get("mode") or "")
    if mode == "standard":
        return "抽取（标准/条款）"
    if mode == "client":
        return "客户/抽取（补料）"
    if mode == "retrieve":
        return "抽取（检索）"
    if mode == "derive":
        return "写作（算式复算）"
    return "抽取（补槽/补块）"


# ---------------------------------------------------------------- 正文引用
def _body_refs(project, db_path=None):
    """{节号: set(pid)}；与 gen/pid_reconcile.py 一样只扫 teams/write/*.md 顶层。"""
    refs = {}
    write_dir = _core._write_dir(project) if project else None
    if not write_dir or not write_dir.exists():
        return refs
    for path in sorted(write_dir.glob("*.md")):
        try:
            text = path.read_text(encoding="utf-8")
        except Exception as exc:  # noqa: BLE001 - 读失败必须可见
            log_failure("pid_probe.read_body", exc, project=project,
                        section=path.stem, db_path=db_path)
            continue
        refs[path.stem] = set(PID_RE.findall(text))
    return refs


# ---------------------------------------------------------------- 账本构建
def _slot_rows(conn):
    try:
        return [dict(r) for r in conn.execute(
            "select rowid as _rowid, section, slot, pid, value, unit, formula, "
            "derived_id, cited, status, fact_key, derived_value from slots "
            "order by rowid")]
    except sqlite3.Error as exc:
        log_failure("pid_probe.read_slots", exc, db_path=None)
        return []


def _value_hash(value, unit, derived_value):
    if not (_norm(value) or _norm(derived_value)):
        return None
    canon = json.dumps({"value": _norm(value), "unit": _norm(unit),
                        "derived_value": _norm(derived_value)},
                       ensure_ascii=False, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(canon.encode("utf-8")).hexdigest()


def _value_snapshot(row):
    if not row:
        return None
    return json.dumps({
        "value": row.get("value"),
        "unit": row.get("unit"),
        "derived_value": row.get("derived_value"),
        "formula": row.get("formula"),
        "status": row.get("status"),
    }, ensure_ascii=False, sort_keys=True, separators=(",", ":"))


def _has_value(row):
    return bool(row and (_norm(row.get("value")) or _norm(row.get("derived_value"))))


def _parse_snapshot(text):
    if not text:
        return None
    try:
        return json.loads(text)
    except (TypeError, ValueError):
        return {"raw": text}


def _snapshot_text(snapshot):
    """value_snapshot → 人读文本（value 2168㎡ / derived 2169㎡）。"""
    data = _parse_snapshot(snapshot)
    if not data:
        return "（无值）"
    if isinstance(data, dict) and "value" in data:
        bits = []
        if data.get("value") not in (None, ""):
            bits.append(str(data.get("value")))
        if data.get("unit"):
            if bits:
                bits[-1] = bits[-1] + str(data["unit"])
            else:
                bits.append(str(data["unit"]))
        if data.get("derived_value") not in (None, ""):
            bits.append("派生=" + str(data["derived_value"]))
        return "；".join(bits) if bits else "（无值）"
    return str(data)


def _section_order():
    t, _ = _template_and_blocks()
    return {sid: i for i, sid in enumerate((t.get("sections") or {}).keys())}


def _sec_sort_key(sid):
    order = _section_order()
    if sid in order:
        return (0, order[sid], "")
    m = re.match(r"^(GAP-)?(\d+)(?:\.(\d+))?(?:\.(\d+))?", str(sid or ""))
    if m:
        return (1, tuple(int(x) if x else 0 for x in m.groups()[1:]), str(sid))
    return (2, (), str(sid))


def build_ledger(project, conn, db_path=None):
    """从 模板块 + slots + 正文引用 重建当前账本（不写库）。"""
    t, blocks = _template_and_blocks()
    evidence_by_id, evidence_source, evidence_errors = _evidence_map()
    refs = _body_refs(project, db_path=db_path)
    cited_by_pid = collections.defaultdict(set)
    for sec, pids in refs.items():
        for pid in pids:
            cited_by_pid[pid].add(sec)
    all_cited = set(cited_by_pid)

    slot_rows = _slot_rows(conn)
    slot_by_key, slot_by_pid = {}, {}
    for r in slot_rows:
        pid = _norm(r.get("pid"))
        slot_by_key[(r.get("section"), _norm(r.get("slot")))] = r
        if pid:
            slot_by_pid[pid] = r

    ledger = {}
    used_rowids = set()
    template_states = collections.Counter()
    for item in blocks:
        sid, title = item["section"], item["title"]
        bid = item["block_id"]
        row = slot_by_key.get((sid, _norm(title)))
        expected_pid = _core._pid(sid, title)
        if row is None:
            # 允许槽位名变化但 pid 仍指向同一模板块的兼容路径
            row = slot_by_pid.get(expected_pid)
        if row is not None and row["_rowid"] in used_rowids:
            row = None
        if row is not None:
            used_rowids.add(row["_rowid"])
        pid = _norm(row.get("pid")) if row is not None else expected_pid
        if pid in ledger:
            log_failure("pid_probe.duplicate_pid", project=project, section=sid,
                        db_path=db_path,
                        detail=f"模板块 {bid} 与已有账本行冲突：{pid}（{title}）; 保留首行")
            continue
        cited = sorted(cited_by_pid.get(pid, []), key=_sec_sort_key)
        present = row is not None
        has_value = present and _has_value(row)
        # v0.4 §5：三轴派生 state；state 保留五态兼容标签。
        has_slot = 1 if present else 0
        has_value_i = 1 if has_value else 0
        has_citation = 1 if cited else 0
        if present and not has_value and not cited:
            axis_state, state = "empty", "pending"
        elif present and not has_value and cited:
            axis_state, state = "pending_cited", "pending"
        elif present and has_value and not cited:
            axis_state, state = "orphan", "orphan"
        elif present and has_value and cited:
            axis_state, state = "filled", "filled"
        elif pid in all_cited:
            axis_state, state = "dangling", "dangling"
        else:
            axis_state, state = "missing", "missing"
        ledger[pid] = {
            "pid": pid,
            "section": sid,
            "slot": title,
            "state": state,
            "axis_state": axis_state,
            "has_slot": has_slot,
            "has_value": has_value_i,
            "has_citation": has_citation,
            "value_hash": _value_hash(row.get("value"), row.get("unit"),
                                      row.get("derived_value")) if row else None,
            "value_snapshot": _value_snapshot(row),
            "evidence_hint": evidence_by_id.get(bid)
                             or evidence_by_id.get((sid, title)) or "",
            "cited_sections": cited,
            "fact_key": (row or {}).get("fact_key") or _core.normalize_fact_key(title),
            "block_id": bid,
            "mode": item.get("mode"),
            "in_slots": present,
            "_slot_status": (row or {}).get("status"),
            "_rowid": (row or {}).get("_rowid"),
        }
        template_states[state] += 1

    # slots 里存在、但模板没有对应块的额外槽位
    for r in slot_rows:
        pid = _norm(r.get("pid"))
        if not pid or r["_rowid"] in used_rowids or pid in ledger:
            continue
        cited = sorted(cited_by_pid.get(pid, []), key=_sec_sort_key)
        if not _has_value(r) and not cited:
            axis_state, state = "empty", "pending"
        elif not _has_value(r) and cited:
            axis_state, state = "pending_cited", "pending"
        elif not cited:
            axis_state, state = "orphan", "orphan"
        else:
            axis_state, state = "filled", "filled"
        ledger[pid] = {
            "pid": pid, "section": r.get("section"), "slot": r.get("slot"),
            "state": state, "axis_state": axis_state,
            "has_slot": 1, "has_value": 1 if _has_value(r) else 0,
            "has_citation": 1 if cited else 0,
            "value_hash": _value_hash(r.get("value"), r.get("unit"),
                                      r.get("derived_value")),
            "value_snapshot": _value_snapshot(r),
            "evidence_hint": "",
            "cited_sections": cited,
            "fact_key": r.get("fact_key") or _core.normalize_fact_key(r.get("slot")),
            "block_id": None, "mode": None, "in_slots": True,
            "_slot_status": r.get("status"), "_rowid": r["_rowid"],
        }

    # 正文引用、但 slots 与模板都没有的悬空 pid
    for pid in sorted(all_cited - set(slot_by_pid), key=_sec_sort_key):
        if pid in ledger:
            continue
        secs = sorted(cited_by_pid.get(pid, []), key=_sec_sort_key)
        ledger[pid] = {
            "pid": pid, "section": secs[0] if secs else None, "slot": None,
            "state": "dangling", "axis_state": "dangling",
            "has_slot": 0, "has_value": 0, "has_citation": 1,
            "value_hash": None, "value_snapshot": None,
            "evidence_hint": "",
            "cited_sections": secs,
            "fact_key": None, "block_id": None, "mode": None,
            "in_slots": False, "_slot_status": None, "_rowid": None,
        }

    # 保留 first_seen
    existing = {}
    if _table_exists(conn, "pid_ledger"):
        for r in conn.execute("select pid, first_seen from pid_ledger"):
            existing[r["pid"]] = r["first_seen"]
    stamp = now_iso()
    for row in ledger.values():
        row["first_seen"] = existing.get(row["pid"]) or stamp
        row["last_seen"] = stamp
        row["updated_at"] = stamp

    slot_pids = set(slot_by_pid)
    dangling_refs = all_cited - slot_pids
    state_counts = collections.Counter(r["state"] for r in ledger.values())
    axis_counts = collections.Counter(r.get("axis_state") or r["state"]
                                      for r in ledger.values())
    filled_value = state_counts["filled"] + state_counts["orphan"]
    pending = state_counts["pending"]
    missing = state_counts["missing"]
    dangling = len(dangling_refs)
    A = len(blocks)
    B = len(slot_pids)
    C = len(all_cited)
    orphan = len(slot_pids - all_cited)
    # A 的等式只用模板块对应的账本行，避免把模板外的额外槽位算进应有数
    template_filled_value = (template_states["filled"]
                             + template_states["orphan"])
    template_pending = template_states["pending"]
    template_missing = template_states["missing"]
    template_dangling = template_states["dangling"]
    A_check = sum(template_states.values())
    return {
        "rows": ledger,
        "sections": t.get("sections") or {},
        "refs": refs,
        "state_counts": dict(state_counts),
        "axis_counts": dict(axis_counts),
        "accounts": {
            "A": A, "B": B, "C": C, "D": dangling,
            "filled_value": filled_value, "pending": pending,
            "missing": missing, "orphan": orphan,
            "A_check": A_check,
            "B_check": filled_value + pending,
            "C_in_slots": C - dangling,
            "orphan_check": B - (C - dangling),
            "equations": {
                "A = 有值 + 待值 + 缺槽 + 悬空(模板)":
                    f"{A} = {template_filled_value} + {template_pending} + "
                    f"{template_missing} + {template_dangling}",
                "B = 有值 + 待值": f"{B} = {filled_value} + {pending}",
                ("C = B - 未引用" + (" + 悬空" if dangling else "")):
                    f"{C} = {B} - {orphan}" + (f" + {dangling}" if dangling else ""),
                "D = 悬空": f"{dangling} = {dangling}",
            },
            "consistent": {
                "A": A_check == A and (template_filled_value + template_pending
                                       + template_missing + template_dangling) == A,
                "B": filled_value + pending == B,
                "C": (B - orphan == C) if dangling == 0 else
                     (C - dangling + orphan == B),
                "D": state_counts["dangling"] == dangling,
            },
        },
        "evidence_source": evidence_source,
        "evidence_errors": evidence_errors,
        "generated_at": stamp,
    }


def compact_snapshot(ledger):
    """可持久化到 runs.summary_json 的紧凑快照（不含时间戳）。"""
    out = {}
    for pid, row in sorted(ledger["rows"].items()):
        out[pid] = {
            "section": row.get("section"),
            "slot": row.get("slot"),
            "state": row.get("state"),
            "value_hash": row.get("value_hash"),
            "value_snapshot": row.get("value_snapshot"),
            "cited_sections": list(row.get("cited_sections") or []),
            "block_id": row.get("block_id"),
        }
    return out


# ---------------------------------------------------------------- 差异
def diff_snapshots(prev, cur):
    """比较两份 compact 快照，严格区分值变更与引用变化。"""
    changes = {
        "value_changed": [], "cited": [], "uncited": [],
        "created": [], "removed": [], "state_changed": [],
    }
    for pid in sorted(set(prev) | set(cur)):
        old, new = prev.get(pid), cur.get(pid)
        if old is None and new is not None:
            changes["created"].append({
                "pid": pid, "section": new.get("section"), "slot": new.get("slot"),
                "state": new.get("state"), "new_hash": new.get("value_hash"),
                "new_value": new.get("value_snapshot"),
                "cited_sections": new.get("cited_sections") or [],
                "event_type": "created",
            })
            continue
        if new is None and old is not None:
            changes["removed"].append({
                "pid": pid, "section": old.get("section"), "slot": old.get("slot"),
                "state": old.get("state"), "old_hash": old.get("value_hash"),
                "old_value": old.get("value_snapshot"),
                "cited_sections": old.get("cited_sections") or [],
                "event_type": "removed",
            })
            continue
        old_hash, new_hash = old.get("value_hash"), new.get("value_hash")
        old_cited = set(old.get("cited_sections") or [])
        new_cited = set(new.get("cited_sections") or [])
        added = sorted(new_cited - old_cited, key=_sec_sort_key)
        removed = sorted(old_cited - new_cited, key=_sec_sort_key)
        value_changed = old_hash != new_hash
        if value_changed:
            changes["value_changed"].append({
                "pid": pid, "section": new.get("section") or old.get("section"),
                "slot": new.get("slot") or old.get("slot"),
                "old_hash": old_hash, "new_hash": new_hash,
                "old_state": old.get("state"), "new_state": new.get("state"),
                "old_value": old.get("value_snapshot"),
                "new_value": new.get("value_snapshot"),
                "cited_sections": sorted(new_cited, key=_sec_sort_key),
                "event_type": "value_changed",
            })
        if added:
            changes["cited"].append({
                "pid": pid, "section": new.get("section") or old.get("section"),
                "slot": new.get("slot") or old.get("slot"),
                "sections_added": added,
                "sections_total": sorted(new_cited, key=_sec_sort_key),
                "value_hash": new_hash,
                "old_value": old.get("value_snapshot"),
                "new_value": new.get("value_snapshot"),
                "event_type": "cited",
            })
        if removed:
            changes["uncited"].append({
                "pid": pid, "section": new.get("section") or old.get("section"),
                "slot": new.get("slot") or old.get("slot"),
                "sections_removed": removed,
                "sections_total": sorted(new_cited, key=_sec_sort_key),
                "value_hash": new_hash,
                "old_value": old.get("value_snapshot"),
                "new_value": new.get("value_snapshot"),
                "event_type": "uncited",
            })
        if old.get("state") != new.get("state") and not value_changed \
                and not added and not removed:
            changes["state_changed"].append({
                "pid": pid, "section": new.get("section") or old.get("section"),
                "slot": new.get("slot") or old.get("slot"),
                "old_state": old.get("state"), "new_state": new.get("state"),
                "old_hash": old_hash, "new_hash": new_hash,
                "old_value": old.get("value_snapshot"),
                "new_value": new.get("value_snapshot"),
                "event_type": "state_changed",
            })
    return changes


def diff_counts(changes):
    return {k: len(v) for k, v in changes.items()}


def changed_pid_count(changes):
    pids = set()
    for items in changes.values():
        for item in items:
            if item.get("pid"):
                pids.add(item["pid"])
    return len(pids)


# ---------------------------------------------------------------- 影响面
def impact_sections(conn, pid, origin, fact_key, cited_sections):
    """值变更应通知的节：来源节 + 正文引用节 + deps/派生公式波及节。"""
    reasons = collections.OrderedDict()
    if origin:
        reasons[str(origin)] = "来源节"
    for sec in cited_sections or []:
        reasons.setdefault(str(sec), "正文引用")
    # deps：1:1 fact_key 的 resolved 边 + 直接命中 pid 的边
    try:
        if fact_key:
            rows = conn.execute(
                "select section_from, section_to from deps "
                "where status in ('resolved','derived') "
                "and (parent=? or child=?)", (fact_key, fact_key)).fetchall()
            for r in rows:
                for sec in (r[0], r[1]):
                    if sec:
                        reasons.setdefault(str(sec), "deps")
        rows = conn.execute(
            "select section_from, section_to from deps "
            "where status in ('resolved','derived') "
            "and (param_name like ? or parent like ? or child like ?)",
            (f"%{pid}%", f"%{pid}%", f"%{pid}%")).fetchall()
        for r in rows:
            for sec in (r[0], r[1]):
                if sec:
                    reasons.setdefault(str(sec), "deps")
    except sqlite3.Error as exc:
        log_failure("pid_probe.impact_deps", exc, section=origin)
    # 派生公式直接引用该 pid 的节
    try:
        for r in conn.execute(
                "select distinct section from slots where formula is not null "
                "and formula<>'' and formula like ?", (f"%{pid}%",)):
            if r[0]:
                reasons.setdefault(str(r[0]), "派生公式")
    except sqlite3.Error as exc:
        log_failure("pid_probe.impact_formula", exc, section=origin)
    # 与 _core._deps_sections_2hop 同口径的 2 跳（只走与 pid 相关的边）
    try:
        if origin:
            c = conn
            for sec in _core._deps_sections_2hop(c, origin, pids=[pid]):
                reasons.setdefault(str(sec), "deps 2 跳")
    except Exception as exc:  # noqa: BLE001 - 影响面失败只记录，不影响检查点
        log_failure("pid_probe.impact_2hop", exc, section=origin)
    ordered = sorted(reasons, key=_sec_sort_key)
    return [{"section": s, "reason": reasons[s]} for s in ordered]


def _enrich_affected(conn, changes):
    for key in ("value_changed", "created"):
        for item in changes.get(key) or []:
            origin = item.get("section")
            fact_key = None
            try:
                row = conn.execute("select fact_key from slots where pid=? limit 1",
                                   (item.get("pid"),)).fetchone()
                fact_key = row[0] if row else None
            except sqlite3.Error as exc:
                log_failure("pid_probe.fact_key", exc, section=origin)
            item["affected_sections"] = impact_sections(
                conn, item.get("pid"), origin, fact_key,
                item.get("cited_sections") or [])
    return changes


# ---------------------------------------------------------------- 事件 / 落库
def _emit_event(conn, pid, event, old_hash, new_hash, section, note, at,
                run_id=None, old_value_json=None, new_value_json=None):
    if run_id is None:
        existing = conn.execute(
            "select id from pid_events where pid=? and event=? "
            "and coalesce(section,'')=coalesce(?,'') "
            "and coalesce(old_hash,'')=coalesce(?,'') "
            "and coalesce(new_hash,'')=coalesce(?,'') "
            "and run_id is null limit 1",
            (pid, event, section, old_hash, new_hash)).fetchone()
        if existing:
            return existing[0], False
    cur = conn.execute(
        "insert into pid_events(pid,event,old_hash,new_hash,section,run_id,at,note,"
        "old_value_json,new_value_json) values(?,?,?,?,?,?,?,?,?,?)",
        (pid, event, old_hash, new_hash, section, run_id, at, note,
         old_value_json, new_value_json))
    # 新代码统一写 events，再投影到 pid_events（PRD v0.3 §5.2）。
    try:
        import version_store
        version_store.emit_event(
            conn, "pid", pid, event, old_hash=old_hash, new_hash=new_hash,
            section=section, note=note, old_value_json=old_value_json,
            new_value_json=new_value_json, at=at, commit_id="")
    except Exception as exc:  # noqa: BLE001 - 双写失败必须可见
        log_failure("pid_probe.version_event", exc, section=section,
                    detail=f"{event} {pid}: {type(exc).__name__}: {exc}")
    return cur.lastrowid, True


def _value_payload(value_text, item):
    """把 compact snapshot 的 value_snapshot 扩成可还原的槽位载荷。"""
    try:
        data = json.loads(value_text) if value_text else {}
    except (TypeError, ValueError):
        data = {"raw": value_text}
    if not isinstance(data, dict):
        data = {"raw": data}
    data.setdefault("source", "ledger")
    data.setdefault("section", item.get("section"))
    data.setdefault("slot", item.get("slot"))
    data.setdefault("pid", item.get("pid"))
    return json.dumps(data, ensure_ascii=False, sort_keys=True,
                      separators=(",", ":"))


def _events_from_changes(conn, changes, at, run_id=None):
    """把 diff 结果写成事件；返回 (inserted, reused, details)。"""
    inserted = reused = 0
    details = []
    for item in changes.get("created") or []:
        tid, new = _emit_event(conn, item["pid"], "created", None,
                               item.get("new_hash"), item.get("section"),
                               "新增事实身份（账本新出现）", at, run_id,
                               new_value_json=_value_payload(item.get("new_value"), item))
        inserted += int(new); reused += int(not new)
        details.append({"pid": item["pid"], "event": "created", "id": tid})
    for item in changes.get("removed") or []:
        tid, new = _emit_event(conn, item["pid"], "removed", item.get("old_hash"),
                               None, item.get("section"),
                               "事实身份从账本消失（槽位删除）", at, run_id,
                               old_value_json=_value_payload(item.get("old_value"), item))
        inserted += int(new); reused += int(not new)
        details.append({"pid": item["pid"], "event": "removed", "id": tid})
    for item in changes.get("value_changed") or []:
        note = (f"值变更：{_snapshot_text(item.get('old_value'))} → "
                f"{_snapshot_text(item.get('new_value'))}；"
                f"状态 {item.get('old_state')}→{item.get('new_state')}")
        tid, new = _emit_event(conn, item["pid"], "value_changed",
                               item.get("old_hash"), item.get("new_hash"),
                               item.get("section"), note, at, run_id,
                               old_value_json=_value_payload(item.get("old_value"), item),
                               new_value_json=_value_payload(item.get("new_value"), item))
        inserted += int(new); reused += int(not new)
        details.append({"pid": item["pid"], "event": "value_changed", "id": tid})
    for item in changes.get("cited") or []:
        for sec in item.get("sections_added") or []:
            tid, new = _emit_event(
                conn, item["pid"], "cited", item.get("value_hash"),
                item.get("value_hash"), sec, f"新增正文引用（{sec}）", at, run_id)
            inserted += int(new); reused += int(not new)
            details.append({"pid": item["pid"], "event": "cited",
                            "section": sec, "id": tid})
    for item in changes.get("uncited") or []:
        for sec in item.get("sections_removed") or []:
            tid, new = _emit_event(
                conn, item["pid"], "uncited", item.get("value_hash"),
                item.get("value_hash"), sec, f"移除正文引用（{sec}）", at, run_id)
            inserted += int(new); reused += int(not new)
            details.append({"pid": item["pid"], "event": "uncited",
                            "section": sec, "id": tid})
    for item in changes.get("state_changed") or []:
        old_state, new_state = item.get("old_state"), item.get("new_state")
        if old_state in ("missing", "dangling") and new_state in (
                "pending", "filled", "orphan"):
            event = "created"
            note = f"槽位落地：{old_state}→{new_state}"
        elif old_state in ("pending", "filled", "orphan") and new_state in (
                "missing", "dangling"):
            event = "removed"
            note = f"槽位移除：{old_state}→{new_state}"
        else:
            continue
        tid, new = _emit_event(conn, item["pid"], event, item.get("old_hash"),
                               item.get("new_hash"), item.get("section"),
                               note, at, run_id,
                               old_value_json=_value_payload(item.get("old_value"), item),
                               new_value_json=_value_payload(item.get("new_value"), item))
        inserted += int(new); reused += int(not new)
        details.append({"pid": item["pid"], "event": event, "id": tid})
    return inserted, reused, details


def upsert_ledger(conn, ledger, at):
    rows = []
    for pid, r in ledger["rows"].items():
        rows.append((
            pid, r.get("section"), r.get("slot"), r.get("state"),
            r.get("value_hash"), r.get("value_snapshot"),
            r.get("evidence_hint") or "",
            ",".join(r.get("cited_sections") or []),
            r.get("first_seen") or at, at, at,
            int(r.get("has_slot") or 0), int(r.get("has_value") or 0),
            int(r.get("has_citation") or 0), r.get("axis_state") or r.get("state"),
        ))
    conn.executemany(
        """insert into pid_ledger(pid,section,slot,state,value_hash,value_snapshot,
             evidence_hint,cited_sections,first_seen,last_seen,updated_at,
             has_slot,has_value,has_citation,axis_state)
           values(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)
           on conflict(pid) do update set
             section=excluded.section, slot=excluded.slot, state=excluded.state,
             value_hash=excluded.value_hash, value_snapshot=excluded.value_snapshot,
             evidence_hint=excluded.evidence_hint, cited_sections=excluded.cited_sections,
             first_seen=coalesce(pid_ledger.first_seen, excluded.first_seen),
             last_seen=excluded.last_seen, updated_at=excluded.updated_at,
             has_slot=excluded.has_slot, has_value=excluded.has_value,
             has_citation=excluded.has_citation, axis_state=excluded.axis_state""",
        rows)
    stale = [pid for pid in
             (r["pid"] for r in conn.execute("select pid from pid_ledger"))
             if pid not in ledger["rows"]]
    if stale:
        conn.executemany("delete from pid_ledger where pid=?", [(p,) for p in stale])
    conn.commit()
    return {"upserted": len(rows), "deleted": len(stale)}


def _compact_from_db(conn):
    out = {}
    if not _table_exists(conn, "pid_ledger"):
        return out
    for r in conn.execute(
            "select pid,section,slot,state,value_hash,value_snapshot,cited_sections "
            "from pid_ledger"):
        out[r["pid"]] = {
            "section": r["section"], "slot": r["slot"], "state": r["state"],
            "value_hash": r["value_hash"], "value_snapshot": r["value_snapshot"],
            "cited_sections": [x for x in (r["cited_sections"] or "").split(",") if x],
            "block_id": None,
        }
    return out


def _last_run(conn):
    if not _table_exists(conn, "runs"):
        return None
    r = conn.execute("select * from runs order by id desc limit 1").fetchone()
    return dict(r) if r else None


def _run_summary(run):
    if not run:
        return {}
    try:
        return json.loads(run.get("summary_json") or "{}")
    except (TypeError, ValueError) as exc:
        log_failure("pid_probe.read_run", exc,
                    detail=f"run {run.get('id')} summary_json 无法解析")
        return {}


def _run_snapshot(run):
    return _run_summary(run).get("ledger") or {}


def _ledger_digest(compact):
    payload = json.dumps(compact, ensure_ascii=False, sort_keys=True,
                         separators=(",", ":"))
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()


def _sha256_run(run_id, at, trigger, note, summary):
    payload = json.dumps({"id": run_id, "at": at, "trigger": trigger,
                          "note": note, "summary": summary},
                         ensure_ascii=False, sort_keys=True,
                         separators=(",", ":"))
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()


# ---------------------------------------------------------------- 写后记账（post_write_refresh 调用）
def record_write(project, section=None, db_path=None):
    """post_write_refresh 成功后更新 pid_ledger 并写本节事件。

    绝不抛异常：失败返回 {"ok": false, "error": ..., "log": ...}。
    """
    try:
        conn = connect(project, db_path)
        try:
            ensure_schema(conn)
            ledger = build_ledger(project, conn, db_path=db_path)
            has_runs = (_table_exists(conn, "runs")
                        and conn.execute("select count(*) from runs").fetchone()[0] > 0)
            old = _compact_from_db(conn)
            at = now_iso()
            if not old and not has_runs:
                # 第一次写发生在首次 checkpoint 之前：静默建账，避免把 429 个
                # 模板块都记成 created。
                upsert_ledger(conn, ledger, at)
                return {"ok": True, "seeded": True, "events": 0,
                        "section": section, "ledger_rows": len(ledger["rows"]),
                        "note": "首次建账（无基线前不产生事件）"}
            changes = diff_snapshots(old, compact_snapshot(ledger))
            inserted, reused, details = _events_from_changes(
                conn, changes, at, run_id=None)
            upsert = upsert_ledger(conn, ledger, at)
            conn.commit()
            return {
                "ok": True, "seeded": False, "section": section,
                "events": inserted, "events_reused": reused,
                "counts": diff_counts(changes),
                "changed_pids": changed_pid_count(changes),
                "event_details": details,
                "ledger": upsert,
            }
        finally:
            conn.close()
    except Exception as exc:  # noqa: BLE001 - 写后记账不得影响交稿
        rec = log_failure("pid_probe.record_write", exc, project=project,
                          section=section, db_path=db_path)
        return {"ok": False, "section": section,
                "error": f"{type(exc).__name__}: {exc}",
                "log": str(LOG_PATH), "logged": rec}


def uncheckpointed_summary(project, db_path=None):
    """自上次 checkpoint 以来未登记的 pid 变更（供 can_deliver 提示）。"""
    try:
        conn = connect(project, db_path)
        try:
            if not _table_exists(conn, "runs") or not _table_exists(conn, "pid_ledger"):
                return {"available": False, "count": 0,
                        "detail": "pid_ledger/runs 表尚未建立；先运行 checkpoint 建立基线"}
            last = _last_run(conn)
            if last is None:
                return {"available": True, "count": 0, "baseline_missing": True,
                        "detail": "尚未建立 pid 检查点基线"}
            ledger = build_ledger(project, conn, db_path=db_path)
            changes = diff_snapshots(_run_snapshot(last), compact_snapshot(ledger))
            counts = diff_counts(changes)
            return {
                "available": True,
                "count": changed_pid_count(changes),
                "counts": counts,
                "last_run": {"id": last.get("id"), "at": last.get("at"),
                             "note": last.get("note"), "sha256": last.get("sha256")},
                "detail": "自上次 checkpoint 以来有 "
                          f"{changed_pid_count(changes)} 处 pid 变更未打检查点",
            }
        finally:
            conn.close()
    except Exception as exc:  # noqa: BLE001 - 由调用方决定如何提示
        log_failure("pid_probe.uncheckpointed", exc, project=project,
                    db_path=db_path)
        return {"available": False, "count": 0,
                "error": f"{type(exc).__name__}: {exc}", "log": str(LOG_PATH)}


# ---------------------------------------------------------------- checkpoint
def checkpoint(project, note="manual", trigger="manual", db_path=None):
    conn = connect(project, db_path)
    try:
        ensure_schema(conn)
        ledger = build_ledger(project, conn, db_path=db_path)
        compact = compact_snapshot(ledger)
        last = _last_run(conn)
        last_summary = _run_summary(last) if last else {}
        prev = last_summary.get("ledger") or {}
        baseline = last is None
        if last is not None and "ledger" not in last_summary:
            # 旧检查点没有完整 ledger 快照：按重新基线处理，避免把全部 pid
            # 误记成 created。
            baseline = True
            note = (note + "（上次 run 无 ledger 快照，按重新基线）").strip()
        changes = {k: [] for k in
                   ("value_changed", "cited", "uncited", "created",
                    "removed", "state_changed")} if baseline else \
            diff_snapshots(prev, compact)
        _enrich_affected(conn, changes)
        at = now_iso()
        next_id = (conn.execute("select coalesce(max(id),0)+1 from runs")
                   .fetchone()[0])
        counts = diff_counts(changes)
        accounts = ledger["accounts"]
        summary = {
            "project": project,
            "baseline": baseline,
            "counts": {
                "template_blocks": accounts["A"],
                "slots_with_pid": accounts["B"],
                "cited_pids": accounts["C"],
                "dangling": accounts["D"],
                "filled_value": accounts["filled_value"],
                "pending": accounts["pending"],
                "missing": accounts["missing"],
                "orphan": accounts["orphan"],
                "states": ledger["state_counts"],
            },
            "accounts": accounts,
            "changes": counts,
            "changed_pids": changed_pid_count(changes),
            "ledger_digest": _ledger_digest(compact),
            "ledger": compact,
        }
        # 1) 先写事件（run_id 暂空），兑现「事件先于检查点、检查点收编事件」
        inserted = reused = 0
        event_details = []
        if not baseline:
            inserted, reused, event_details = _events_from_changes(
                conn, changes, at, run_id=None)
        # 2) 写 runs 行
        sha = _sha256_run(next_id, at, trigger, note, summary)
        conn.execute(
            "insert into runs(id,at,trigger,note,summary_json,sha256) "
            "values(?,?,?,?,?,?)",
            (next_id, at, trigger, note,
             json.dumps(summary, ensure_ascii=False, sort_keys=True),
             sha))
        # 3) 把未归属的事件收编到本次 run
        conn.execute("update pid_events set run_id=? where run_id is null",
                     (next_id,))
        # 4) 账本落到当前状态
        upsert = upsert_ledger(conn, ledger, at)
        conn.commit()
        # 5) 版本层检查点：事件已在上方落库，这里收编为 commit 后再写 gate_results。
        #    顺序固定「事件 → 检查点 → gate_results」（P1-B4 / P2-C1）。
        version = _core.version_checkpoint(
            project, message=note, author="pid_probe", kind="pid_checkpoint",
            meta={"run_id": next_id, "trigger": trigger,
                  "pid_counts": counts, "baseline": baseline})
        out = {
            "ok": True, "run_id": next_id, "id": next_id,
            "at": at, "trigger": trigger, "note": note,
            "baseline": baseline,
            "summary": summary,
            "diff": changes,
            "counts": counts,
            "changed_pids": changed_pid_count(changes),
            "events": {"inserted": inserted, "reused": reused,
                       "details": event_details},
            "ledger": upsert,
            "sha256": sha,
            "ledger_digest": summary["ledger_digest"],
            "version": version,
        }
        if not version.get("ok"):
            out["warnings"] = [{"gate": "version_checkpoint",
                                "error": version.get("error"),
                                "log": version.get("log")}]
        return out
    finally:
        conn.close()


# ---------------------------------------------------------------- diff
def _load_run(conn, run_id):
    if not _table_exists(conn, "runs"):
        return None
    r = conn.execute("select * from runs where id=?", (int(run_id),)).fetchone()
    return dict(r) if r else None


def diff(project, run_id=None, run_id2=None, section=None, db_path=None):
    conn = connect(project, db_path)
    try:
        ensure_schema(conn)
        if run_id2 is not None:
            base_run = _load_run(conn, run_id)
            target_run = _load_run(conn, run_id2)
            if base_run is None or target_run is None:
                raise ValueError(f"run 不存在：{run_id} / {run_id2}")
            prev = _run_snapshot(base_run)
            cur = _run_snapshot(target_run)
            from_run, to_run = base_run["id"], target_run["id"]
        elif run_id is not None:
            target_run = _load_run(conn, run_id)
            if target_run is None:
                raise ValueError(f"run 不存在：{run_id}")
            prev_run = conn.execute(
                "select * from runs where id<? order by id desc limit 1",
                (int(run_id),)).fetchone()
            prev = _run_snapshot(dict(prev_run)) if prev_run else {}
            cur = _run_snapshot(target_run)
            from_run = prev_run["id"] if prev_run else None
            to_run = target_run["id"]
        else:
            last = _last_run(conn)
            prev = _run_snapshot(last) if last else {}
            ledger = build_ledger(project, conn, db_path=db_path)
            cur = compact_snapshot(ledger)
            from_run = last["id"] if last else None
            to_run = "working"
        changes = diff_snapshots(prev, cur)
        _enrich_affected(conn, changes)
        if section is not None:
            section = str(section)
            def _hit(item):
                if str(item.get("section")) == section:
                    return True
                for aff in item.get("affected_sections") or []:
                    if str(aff.get("section")) == section:
                        return True
                if section in (item.get("sections_added") or []):
                    return True
                if section in (item.get("sections_removed") or []):
                    return True
                return False
            for k in list(changes):
                changes[k] = [x for x in changes[k] if _hit(x)]
        counts = diff_counts(changes)
        return {
            "ok": True, "project": project,
            "from_run": from_run, "to_run": to_run,
            "run_id": run_id if run_id is not None else to_run,
            "section": section,
            "value_changed": changes["value_changed"],
            "cited": changes["cited"],
            "uncited": changes["uncited"],
            "created": changes["created"],
            "removed": changes["removed"],
            "state_changed": changes["state_changed"],
            "counts": counts,
            "changed_pids": changed_pid_count(changes),
            "summary": {"from_run": from_run, "to_run": to_run,
                        "counts": counts},
        }
    finally:
        conn.close()


# ---------------------------------------------------------------- status / missing / log
def _recent_failures(project, db_path=None, limit=10):
    out = []
    try:
        if LOG_PATH.exists():
            for line in LOG_PATH.read_text(encoding="utf-8").splitlines()[-limit:]:
                try:
                    rec = json.loads(line)
                except ValueError:
                    rec = {"raw": line[:500]}
                if not project or rec.get("project") in (None, project):
                    out.append(rec)
    except Exception as exc:  # noqa: BLE001 - 读取日志失败本身要可见
        out.append({"error": f"{type(exc).__name__}: {exc}", "path": str(LOG_PATH)})
    try:
        conn = connect(project, db_path)
        try:
            if _table_exists(conn, "probe_gate_failures"):
                cols = _table_columns(conn, "probe_gate_failures")
                if "project" in cols:
                    rows = conn.execute(
                        "select gate,section,outcome,detail,at from probe_gate_failures "
                        "where project=? order by id desc limit ?",
                        (project, int(limit))).fetchall()
                else:
                    rows = conn.execute(
                        "select gate,section,outcome,detail,at from probe_gate_failures "
                        "order by id desc limit ?", (int(limit),)).fetchall()
                for r in rows:
                    out.append({"at": r["at"], "gate": r["gate"],
                                "section": r["section"], "outcome": r["outcome"],
                                "detail": r["detail"], "source": "probe_gate_failures"})
        finally:
            conn.close()
    except Exception as exc:  # noqa: BLE001
        out.append({"error": f"读取 probe_gate_failures 失败: "
                             f"{type(exc).__name__}: {exc}"})
    # 去重（同一秒同 gate/detail 的文件与库记录）
    seen, uniq = set(), []
    for rec in out:
        key = (rec.get("at"), rec.get("gate"), rec.get("detail"))
        if key in seen:
            continue
        seen.add(key)
        uniq.append(rec)
    return uniq[-limit:]


def status(project, section=None, db_path=None):
    conn = connect(project, db_path)
    try:
        ensure_schema(conn)
        ledger = build_ledger(project, conn, db_path=db_path)
        last = _last_run(conn)
        changes = None
        if last is not None:
            changes = diff_snapshots(_run_snapshot(last), compact_snapshot(ledger))
        per_section = collections.defaultdict(lambda: collections.Counter())
        for r in ledger["rows"].values():
            per_section[r.get("section")][r["state"]] += 1
        sections = []
        t_sections = ledger["sections"]
        for sid in t_sections:
            c = per_section.get(sid, collections.Counter())
            sections.append({
                "section": sid,
                "title": (t_sections.get(sid) or {}).get("title"),
                "blocks": len((t_sections.get(sid) or {}).get("blocks") or []),
                "filled": c.get("filled", 0),
                "orphan": c.get("orphan", 0),
                "has_value": c.get("filled", 0) + c.get("orphan", 0),
                "pending": c.get("pending", 0),
                "missing": c.get("missing", 0),
                "dangling": c.get("dangling", 0),
                "cited_in_body": len(ledger["refs"].get(sid) or []),
            })
        extra = sorted(set(per_section) - set(t_sections), key=_sec_sort_key)
        for sid in extra:
            c = per_section[sid]
            sections.append({
                "section": sid, "title": None, "blocks": 0,
                "filled": c.get("filled", 0), "orphan": c.get("orphan", 0),
                "has_value": c.get("filled", 0) + c.get("orphan", 0),
                "pending": c.get("pending", 0), "missing": c.get("missing", 0),
                "dangling": c.get("dangling", 0),
                "cited_in_body": len(ledger["refs"].get(sid) or []),
            })
        no_evidence = [
            {"pid": r["pid"], "section": r.get("section"), "slot": r.get("slot"),
             "block_id": r.get("block_id"), "state": r.get("state"),
             "fallback_hint": _fallback_hint(_block_for(
                 r.get("section"), r.get("slot"), r.get("block_id")))}
            for r in ledger["rows"].values()
            if r.get("state") == "missing" and not r.get("evidence_hint")
        ]
        no_evidence.sort(key=lambda x: (_sec_sort_key(x["section"]), x["slot"] or ""))
        uncheckpointed = None
        if last is not None:
            uncheckpointed = {
                "count": changed_pid_count(changes),
                "counts": diff_counts(changes),
            }
        return {
            "ok": True, "project": project, "section": section,
            "generated_at": ledger["generated_at"],
            "db": str(_project_db(project, db_path)),
            "state_counts": ledger["state_counts"],
            "axis_counts": ledger.get("axis_counts") or {},
            "accounts": ledger["accounts"],
            "version": _core.version_summary(project),
            "sections": sections,
            "last_run": ({"id": last.get("id"), "at": last.get("at"),
                          "trigger": last.get("trigger"), "note": last.get("note"),
                          "sha256": last.get("sha256")} if last else None),
            "uncheckpointed": uncheckpointed,
            "no_evidence": no_evidence,
            "evidence_source": ledger["evidence_source"],
            "evidence_errors": ledger["evidence_errors"],
            "failures": _recent_failures(project, db_path),
        }
    finally:
        conn.close()


def missing(project, limit=50, section=None, state_filter=None, db_path=None):
    conn = connect(project, db_path)
    try:
        ensure_schema(conn)
        ledger = build_ledger(project, conn, db_path=db_path)
        items, no_evidence = [], []
        for r in ledger["rows"].values():
            if r.get("state") == "filled":
                continue
            if section is not None and str(r.get("section")) != str(section):
                continue
            if state_filter and r.get("state") != state_filter:
                continue
            item = _block_for(r.get("section"), r.get("slot"), r.get("block_id"))
            fallback = _fallback_hint(item)
            evidence = r.get("evidence_hint") or ""
            evidence_from = ("template.evidence" if evidence
                             else ("search_hints+inputs" if fallback
                                   else "unavailable"))
            if r.get("state") == "dangling" and not evidence:
                evidence = "正文引用的 pid 不在 slots；核对引用或先补槽"
                evidence_from = "body_reference"
            entry = {
                "section": r.get("section"),
                "block_id": r.get("block_id"),
                "slot": r.get("slot"),
                "pid": r.get("pid"),
                "state": r.get("state"),
                "mode": r.get("mode"),
                "evidence_hint": evidence,
                "evidence_from": evidence_from,
                "fallback_hint": fallback,
                "responsibility": _responsibility(item, r.get("state")),
                "cited_sections": r.get("cited_sections") or [],
            }
            items.append(entry)
            if r.get("state") == "missing" and not evidence:
                no_evidence.append(entry)
        items.sort(key=lambda x: (STATE_PRIORITY.get(x["state"], 9),
                                  _sec_sort_key(x["section"]),
                                  x["slot"] or ""))
        no_evidence.sort(key=lambda x: (_sec_sort_key(x["section"]), x["slot"] or ""))
        try:
            limit = max(1, min(int(limit or 50), 500))
        except (TypeError, ValueError):
            limit = 50
        return {
            "ok": True, "project": project, "section": section,
            "state": state_filter,
            "total": len(items), "returned": len(items[:limit]),
            "items": items[:limit],
            "no_evidence_total": len(no_evidence),
            "no_evidence": no_evidence[:limit],
            "note": "evidence_hint 优先取模板块 evidence；模板缺该字段时 "
                    "fallback_hint 退回 search_hints+inputs，并标 evidence_from。",
        }
    finally:
        conn.close()


def log(project, limit=20, db_path=None):
    conn = connect(project, db_path)
    try:
        ensure_schema(conn)
        try:
            limit = max(1, min(int(limit or 20), 200))
        except (TypeError, ValueError):
            limit = 20
        rows = []
        for r in conn.execute("select * from runs order by id desc limit ?", (limit,)):
            try:
                summary = json.loads(r["summary_json"] or "{}")
            except (TypeError, ValueError) as exc:
                log_failure("pid_probe.log_parse", exc,
                            project=project, detail=f"run {r['id']} 解析失败")
                summary = {}
            rows.append({
                "run_id": r["id"], "id": r["id"], "at": r["at"],
                "trigger": r["trigger"], "note": r["note"],
                "sha256": r["sha256"],
                "baseline": summary.get("baseline"),
                "counts": summary.get("counts"),
                "changes": summary.get("changes"),
                "changed_pids": summary.get("changed_pids"),
                "ledger_digest": summary.get("ledger_digest"),
                "summary": summary,
            })
        return {"ok": True, "project": project, "runs": rows, "count": len(rows)}
    finally:
        conn.close()


# ---------------------------------------------------------------- 人读输出
STATE_LABEL = {
    "filled": "filled  （有值且已引用）",
    "orphan": "orphan  （有值但正文未引用）",
    "pending": "pending （槽存在但无值）",
    "missing": "missing （应有块但无槽）",
    "dangling": "dangling（正文引用但库无）",
}


def _print_status(data):
    acc = data["accounts"]
    sc = data["state_counts"]
    print(f"=== PID 探针状态 · {data['project']} ===")
    print(f"数据库: {data['db']}")
    lr = data.get("last_run")
    if lr:
        print(f"最近检查点: run #{lr['id']} · {lr['at']} · {lr['trigger']} · {lr['note']}")
    else:
        print("最近检查点: 无（尚未建立基线）")
    print(f"模板证据源: {data.get('evidence_source') or '（未找到 evidence 源）'}")
    print()
    print("【五类状态 · 账本单值互斥】")
    print(f"  filled   {sc.get('filled', 0):5d}  （有值且已引用）")
    print(f"  orphan   {sc.get('orphan', 0):5d}  （有值但正文未引用；与 filled 合计=有值）")
    print(f"  pending  {sc.get('pending', 0):5d}  （槽存在但无值）")
    print(f"  missing  {sc.get('missing', 0):5d}  （模板块应有但无槽）")
    print(f"  dangling {sc.get('dangling', 0):5d}  （正文引用但库无）")
    print(f"  合计     {sum(sc.values()):5d}")
    print()
    print("【四账核对（与 gen/pid_reconcile.py 同口径）】")
    print(f"  A 应有（模板块）      {acc['A']:5d}")
    print(f"  B 实有（带 pid 槽）   {acc['B']:5d} = 有值 {acc['filled_value']} + 待值 {acc['pending']}")
    print(f"  C 正文引用            {acc['C']:5d}")
    print(f"  D 悬空引用            {acc['D']:5d}")
    for label, expr in acc["equations"].items():
        mark = "✓" if acc["consistent"].get(label.split(" ")[0], True) else "✗"
        print(f"  核对 {label}: {expr} {mark}")
    print(f"  四账一致: {acc['consistent']}")
    print()
    print("【按节分布】")
    print(f"  {'节':10s} {'块':>4s} {'有值':>5s} {'未引用':>5s} {'待值':>5s} "
          f"{'缺槽':>5s} {'悬空':>5s} {'正文引用':>6s}")
    for s in data["sections"]:
        if not any((s["blocks"], s["has_value"], s["pending"], s["missing"],
                    s["dangling"])):
            continue
        print(f"  {str(s['section']):10s} {s['blocks']:4d} {s['has_value']:5d} "
              f"{s['orphan']:5d} {s['pending']:5d} {s['missing']:5d} "
              f"{s['dangling']:5d} {s['cited_in_body']:6d}")
    print()
    if data.get("uncheckpointed"):
        u = data["uncheckpointed"]
        print(f"【未打检查点】{u['count']} 个 pid 有变更 "
              f"({', '.join(f'{k}={v}' for k, v in u['counts'].items() if v) or '无'})")
    if data.get("no_evidence"):
        print(f"【模板未给 evidence 的 missing 块】{len(data['no_evidence'])} 个")
        for x in data["no_evidence"][:10]:
            print(f"  {x['section']:9s} {x['slot']}  {x['block_id'] or ''}")
            if x.get("fallback_hint"):
                print(f"      fallback: {x['fallback_hint']}")
    if data.get("evidence_errors"):
        print("【evidence 源加载失败】")
        for e in data["evidence_errors"]:
            print(f"  {e['path']}: {e['error']}")
    failures = data.get("failures") or []
    if failures:
        print(f"【最近失败/告警】{len(failures)} 条（详见 {LOG_PATH}）")
        for f in failures[-5:]:
            print(f"  {f.get('at')} [{f.get('gate')}] {f.get('outcome') or ''} "
                  f"{str(f.get('detail'))[:160]}")
    else:
        print("【最近失败/告警】无")


def _print_missing(data):
    print(f"=== PID 未完成清单 · {data['project']} ===")
    print(f"共 {data['total']} 条，显示前 {data['returned']} 条"
          + (f"（节 {data['section']}）" if data.get("section") else ""))
    print()
    for i, it in enumerate(data["items"], 1):
        print(f"{i:3d}. [{it['state']:8s}] {it['section']} · {it['slot'] or '（无槽）'}"
              f"  pid={it['pid'] or '—'}")
        print(f"     责任方: {it['responsibility']}")
        if it.get("evidence_hint"):
            print(f"     evidence_hint（从哪找）: {it['evidence_hint']}")
        elif it.get("fallback_hint"):
            print(f"     evidence_hint 空；退回线索: {it['fallback_hint']}")
        else:
            print("     evidence_hint 空；模板也未给检索线索 → 需人工补")
    print()
    if data.get("no_evidence"):
        print(f"【模板未给查找线索（evidence 为空且 missing）】"
              f"{data['no_evidence_total']} 条")
        for it in data["no_evidence"]:
            print(f"  - {it['section']} · {it['slot']} ({it['block_id'] or '—'})")
            if it.get("fallback_hint"):
                print(f"      模板其它线索: {it['fallback_hint']}")
            else:
                print("      无任何线索，需人工补模板块 evidence")


def _print_checkpoint(data):
    print(f"检查点 run #{data['run_id']} · {data['at']} · "
          f"{data['trigger']} · {data['note']}")
    if data.get("baseline"):
        print("本次为基线：建立账本，不产生 pid 变更事件。")
    counts = data.get("counts") or {}
    print(f"账本 {data['summary']['counts']['template_blocks']} 块 / "
          f"实有 {data['summary']['counts']['slots_with_pid']} 槽 / "
          f"引用 {data['summary']['counts']['cited_pids']} pid / "
          f"悬空 {data['summary']['counts']['dangling']}")
    if not data.get("baseline"):
        vc = data["diff"]["value_changed"]
        cited = data["diff"]["cited"]
        uncited = data["diff"]["uncited"]
        created = data["diff"]["created"]
        removed = data["diff"]["removed"]
        changed = data["diff"]["state_changed"]
        total = (len(vc) + len(cited) + len(uncited) + len(created)
                 + len(removed) + len(changed))
        if total == 0:
            print("无变更（值、引用、状态均与上次检查点一致）。")
        else:
            print(f"变更: 值变更 {len(vc)} · 新增引用 {len(cited)} · "
                  f"减少引用 {len(uncited)} · 新增 pid {len(created)} · "
                  f"消失 pid {len(removed)} · 状态变化 {len(changed)}")
        for item in vc:
            print(f"\n  [value_changed] {item['pid']} · {item['section']} · {item['slot']}")
            print(f"    旧值: {_snapshot_text(item.get('old_value'))}")
            print(f"    新值: {_snapshot_text(item.get('new_value'))}")
            aff = item.get("affected_sections") or []
            print("    关联节: " + ("、".join(
                f"{a['section']}({a['reason']})" for a in aff) or "（无）"))
        for item in cited:
            print(f"\n  [cited] {item['pid']} · {item['section']} · {item['slot']}")
            print(f"    新增引用节: {'、'.join(item['sections_added'])}"
                  "  ← 只增加引用，不算值变更，不触发 SYNC")
        for item in uncited:
            print(f"\n  [uncited] {item['pid']} · {item['section']} · {item['slot']}")
            print(f"    移除引用节: {'、'.join(item['sections_removed'])}"
                  "  ← 只减少引用，不算值变更")
        for item in created:
            print(f"  [created] {item['pid']} · {item['section']} · {item['slot']}")
        for item in removed:
            print(f"  [removed] {item['pid']} · {item.get('section')} · {item.get('slot')}")
        for item in changed:
            print(f"  [state_changed] {item['pid']} {item['old_state']}→"
                  f"{item['new_state']} · {item['section']}")
    print(f"\nledger_digest: {data['ledger_digest']}")
    print(f"runs.sha256:   {data['sha256']}")
    print(f"事件: 新写 {data['events']['inserted']} 条，复用未归属 "
          f"{data['events']['reused']} 条")


def _print_diff(data):
    print(f"=== PID 差分 · {data['project']} ===")
    print(f"{data.get('from_run')} → {data.get('to_run')}"
          + (f"（只看节 {data['section']}）" if data.get("section") else ""))
    c = data["counts"]
    print(f"值变更 {c.get('value_changed', 0)} · 新增引用 {c.get('cited', 0)} · "
          f"减少引用 {c.get('uncited', 0)} · 新增 pid {c.get('created', 0)} · "
          f"消失 pid {c.get('removed', 0)} · 状态变化 {c.get('state_changed', 0)}")
    if not any(c.values()):
        print("无变更。")
        return
    for item in data["value_changed"]:
        print(f"\n[value_changed] {item['pid']} · {item['section']} · {item['slot']}")
        print(f"  旧值: {_snapshot_text(item.get('old_value'))}")
        print(f"  新值: {_snapshot_text(item.get('new_value'))}")
        aff = item.get("affected_sections") or []
        print("  关联节: " + ("、".join(
            f"{a['section']}({a['reason']})" for a in aff) or "（无）"))
    for item in data["cited"]:
        print(f"\n[cited] {item['pid']} · {item['section']} · {item['slot']}")
        print(f"  新增引用节: {'、'.join(item['sections_added'])}"
              "  ← 不算值变更，不触发 SYNC")
    for item in data["uncited"]:
        print(f"\n[uncited] {item['pid']} · {item['section']} · {item['slot']}")
        print(f"  移除引用节: {'、'.join(item['sections_removed'])}")
    for item in data["created"]:
        print(f"\n[created] {item['pid']} · {item.get('section')} · {item.get('slot')}")
    for item in data["removed"]:
        print(f"\n[removed] {item['pid']} · {item.get('section')} · {item.get('slot')}")
    for item in data["state_changed"]:
        print(f"\n[state_changed] {item['pid']} {item['old_state']}→"
              f"{item['new_state']} · {item['section']}")


def _print_log(data):
    print(f"=== PID 检查点历史 · {data['project']} ===")
    if not data["runs"]:
        print("（无检查点）")
        return
    print(f"{'run':>4}  {'at':26s}  {'trigger':9s}  {'changed':>7s}  {'sha256':16s}  note")
    for r in data["runs"]:
        ch = r.get("changes") or {}
        n = sum(v for v in ch.values() if isinstance(v, int))
        print(f"{r['run_id']:4d}  {str(r['at']):26s}  {str(r.get('trigger')):9s}  "
              f"{n:7d}  {str(r.get('sha256'))[:16]:16s}  {r.get('note')}")
        if r.get("baseline"):
            print("        基线（无事件）")
        elif ch:
            print("        值变更 {value_changed} · 新增引用 {cited} · 减少引用 {uncited} · "
                  "新增 {created} · 消失 {removed}".format(**{
                      k: ch.get(k, 0) for k in
                      ("value_changed", "cited", "uncited", "created", "removed")}))


# ---------------------------------------------------------------- CLI
def _common_options():
    p = argparse.ArgumentParser(add_help=False)
    p.add_argument("--project", default=argparse.SUPPRESS,
                   help=f"项目 id（默认 {DEFAULT_PROJECT}）")
    p.add_argument("--db", default=argparse.SUPPRESS,
                   help="直接指定 报告上下文.db 路径（默认按项目推导）")
    p.add_argument("--json", action="store_true", default=argparse.SUPPRESS,
                   help="只输出 JSON")
    return p


def _parser():
    common = _common_options()
    ap = argparse.ArgumentParser(
        description="PID 探针：事实身份台账 / 变更历史 / 检查点",
        parents=[common])
    sub = ap.add_subparsers(dest="command", required=True)

    p = sub.add_parser("status", parents=[common], help="五类状态 + 按节分布")
    p.add_argument("--section", default=None, help="只看某节")

    p = sub.add_parser("missing", parents=[common], help="未完成清单（带 evidence_hint）")
    p.add_argument("--limit", type=int, default=50)
    p.add_argument("--section", default=None)
    p.add_argument("--state", default=None,
                   choices=["missing", "pending", "orphan", "dangling"])

    p = sub.add_parser("checkpoint", parents=[common], help="打一次检查点")
    p.add_argument("--note", default="manual", help="检查点说明")
    p.add_argument("--trigger", default="manual", help="触发来源，默认 manual")

    p = sub.add_parser("diff", parents=[common], help="检查点/工作区差分")
    p.add_argument("run_id", nargs="?", default=None, help="指定 run（默认工作区 vs 上次）")
    p.add_argument("run_id2", nargs="?", default=None, help="可选：第二个 run（A B 区间）")
    p.add_argument("--run-id", dest="run_id_opt", default=None,
                   help="与位置参数等价；_probe.py 适配器用")
    p.add_argument("--section", default=None, help="只看某节")

    p = sub.add_parser("log", parents=[common], help="检查点历史")
    p.add_argument("--limit", type=int, default=20)

    # P1-B5：Phase 1 最小回滚。revert_last 恢复目标 commit 的整棵树并核对
    # file/DB 一致；有未提交改动时回到 HEAD，否则回到 HEAD 的 parent。
    p = sub.add_parser("revert_last", parents=[common],
                       help="撤销最近一次变化（生成 revert commit）")
    p.add_argument("--author", default="owner")
    p.add_argument("--note", default="revert_last")
    p.add_argument("--force", action="store_true",
                   help="兼容参数；当前实现始终按工作树是否 dirty 选择目标")
    return ap


def main(argv=None):
    ap = _parser()
    args = ap.parse_args(argv)
    project = getattr(args, "project", None) or DEFAULT_PROJECT
    db_path = getattr(args, "db", None)
    as_json = bool(getattr(args, "json", False))
    CTX.update({"project": project, "db": db_path, "section": getattr(args, "section", None)})
    try:
        if args.command == "status":
            data = status(project, getattr(args, "section", None), db_path)
            if as_json:
                print(json.dumps(data, ensure_ascii=False, default=str))
            else:
                _print_status(data)
        elif args.command == "missing":
            data = missing(project, getattr(args, "limit", 50),
                           getattr(args, "section", None),
                           getattr(args, "state", None), db_path)
            if as_json:
                print(json.dumps(data, ensure_ascii=False, default=str))
            else:
                _print_missing(data)
        elif args.command == "checkpoint":
            data = checkpoint(project, getattr(args, "note", "manual"),
                              getattr(args, "trigger", "manual"), db_path)
            if as_json:
                print(json.dumps(data, ensure_ascii=False, default=str))
            else:
                _print_checkpoint(data)
        elif args.command == "diff":
            run_id = getattr(args, "run_id_opt", None) or getattr(args, "run_id", None)
            run_id2 = getattr(args, "run_id2", None)
            if run_id_opt := getattr(args, "run_id_opt", None):
                run_id = run_id_opt
                if getattr(args, "run_id", None) is not None and run_id2 is None:
                    run_id2 = getattr(args, "run_id", None)
            if run_id is not None:
                run_id = int(run_id)
            if run_id2 is not None:
                run_id2 = int(run_id2)
            data = diff(project, run_id, run_id2,
                        getattr(args, "section", None), db_path)
            if as_json:
                print(json.dumps(data, ensure_ascii=False, default=str))
            else:
                _print_diff(data)
        elif args.command == "log":
            data = log(project, getattr(args, "limit", 20), db_path)
            if as_json:
                print(json.dumps(data, ensure_ascii=False, default=str))
            else:
                _print_log(data)
        elif args.command in ("revert_last", "revert-last"):
            data = _core.revert_last(
                project, author=getattr(args, "author", "owner"),
                message=getattr(args, "note", "revert_last"),
                force=bool(getattr(args, "force", False)))
            if as_json:
                print(json.dumps(data, ensure_ascii=False, default=str))
            else:
                print(f"=== revert_last · {project} ===")
                print(f"ok={data.get('ok')} mode={data.get('mode')} "
                      f"target={data.get('target_commit')} "
                      f"revert={data.get('revert_commit')}")
                if not data.get("ok"):
                    print(f"error: {data.get('error')}")
                    print(json.dumps(data.get("checks") or {}, ensure_ascii=False))
                else:
                    print(f"tree_hash={data.get('tree_hash')}")
        else:
            raise ValueError(f"未知命令：{args.command}")
    except Exception as exc:  # noqa: BLE001 - 顶层兜底，写日志后非零退出
        rec = log_failure(f"pid_probe.{args.command}", exc, project=project,
                          section=getattr(args, "section", None), db_path=db_path)
        if as_json:
            print(json.dumps({"ok": False, "project": project,
                              "command": args.command,
                              "error": f"{type(exc).__name__}: {exc}",
                              "log": str(LOG_PATH), "logged": rec},
                             ensure_ascii=False))
        else:
            sys.stderr.write(f"[pid_probe] {type(exc).__name__}: {exc}\n")
            if os.environ.get("PID_PROBE_TRACE"):
                sys.stderr.write(traceback.format_exc())
            sys.stderr.write(f"已写日志：{LOG_PATH}\n")
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
