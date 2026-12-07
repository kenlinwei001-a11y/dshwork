#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""PID 探针 MCP 适配层（第 2 路实现，第 1 路 pid_probe.py 未就绪时按接口约定工作）。

职责：
  1. 为 shape_server 暴露 8 个探针工具：pid_status / pid_missing / pid_checkpoint /
     pid_diff / pid_log，以及版本层 version_checkpoint / version_revert / version_log。
  2. 记录 agent 的探针咨询（probe_consults）与判据失败（probe_gate_failures），
     供 _gates.G-PROBE-CONSULT / G-PROBE-CHECKPOINT 与 pid_status 可见性使用。
  3. 只读 pid_ledger / pid_events / runs（第 1 路所有）；本模块不写这三张表，
     检查点/差分/历史一律调用 gen/pid_probe.py；脚本缺失时返回 ok=false 并留日志。
     版本层工具只调用 _core.version_checkpoint / _core.revert_last，不复制其逻辑；
     version_log 只读 commits 表。

边界：所有对外函数都不得抛异常；失败一律返回 {"ok": false, "error": ...} 并写日志。
"""
from __future__ import annotations

import collections
import datetime
import hashlib
import json
import os
import pathlib
import re
import sqlite3
import subprocess
import sys
import traceback

import _core

CONSULT_TTL_SECONDS = 3600
PROBE_TOOL_NAMES = {"pid_status", "pid_missing", "pid_checkpoint", "pid_diff",
                    "pid_log", "version_checkpoint", "version_revert",
                    "version_log"}
VERSION_TOOL_NAMES = {"version_checkpoint", "version_revert", "version_log"}

LOG_PATH = _core.WS_ROOT / "评估" / "probe-gate.log"
_PID_RE = re.compile(r"〔(P-[0-9a-f]+)〕")


# ---------------------------------------------------------------- 基础
def _now_iso():
    return datetime.datetime.now().isoformat(timespec="seconds")


def _is_empty(value):
    return value is None or str(value).strip() == ""


def _table_names(conn):
    return {r[0] for r in conn.execute(
        "select name from sqlite_master where type in ('table','view')")}


def _table_columns(conn, table):
    try:
        return {r[1] for r in conn.execute(f"PRAGMA table_info({table})")}
    except Exception:
        return set()


def _ensure_probe_schema(conn):
    """只建本路自己的两张表；三张 pid_* 表归第 1 路。"""
    conn.executescript("""
    create table if not exists probe_consults(
      id integer primary key autoincrement,
      kind text not null,
      project text not null,
      section text,
      at text not null,
      detail text);
    create index if not exists idx_probe_consults
      on probe_consults(project, kind, at);
    create table if not exists probe_gate_failures(
      id integer primary key autoincrement,
      gate text not null,
      project text,
      section text,
      outcome text,
      detail text,
      at text not null);
    create index if not exists idx_probe_gate_failures
      on probe_gate_failures(project, at);
    create table if not exists probe_snapshots(
      run_id text primary key,
      project text not null,
      at text not null,
      note text,
      snapshot_json text,
      summary_json text);
    create index if not exists idx_probe_snapshots
      on probe_snapshots(project, at);
    create table if not exists probe_events(
      id integer primary key autoincrement,
      run_id text,
      project text not null,
      section text,
      pid text,
      event_type text,
      old_value text,
      new_value text,
      at text not null);
    create index if not exists idx_probe_events
      on probe_events(project, run_id, section);
    """)
    conn.commit()


_READY_DBS = set()


def _connect(project):
    """首次连接跑 _core/_probe schema；之后直接 sqlite3 连接，避免每次重放 DDL。"""
    db_path = _core.PROJECTS / project / "报告上下文.db"
    if project not in _READY_DBS or not db_path.exists():
        conn = _core._db(project)      # 复用 _core 的 schema / 项目路径解析
        _ensure_probe_schema(conn)
        _READY_DBS.add(project)
        return conn
    conn = sqlite3.connect(db_path)
    if conn.execute("select 1 from sqlite_master where type='table' "
                    "and name='slots'").fetchone():
        return conn
    conn.close()                        # 库被重建：重跑 schema
    conn = _core._db(project)
    _ensure_probe_schema(conn)
    _READY_DBS.add(project)
    return conn


# ---------------------------------------------------------------- 日志（禁止 except: pass）
def log_gate_failure(gate, project, section, outcome, detail):
    """把判据/脚本失败同时写入项目库与文件日志；本身绝不抛异常。"""
    at = _now_iso()
    rec = {"at": at, "gate": gate, "project": project,
           "section": section, "outcome": outcome, "detail": str(detail)[:4000]}
    stored = False
    if project:
        try:
            conn = _connect(project)
            conn.execute(
                "insert into probe_gate_failures(gate,project,section,outcome,detail,at) "
                "values(?,?,?,?,?,?)",
                (gate, project, section, outcome, str(detail)[:4000], at))
            conn.commit()
            conn.close()
            stored = True
        except Exception as exc:        # noqa: BLE001 - 必须记录，不得静默
            rec["store_error"] = f"{type(exc).__name__}: {exc}"
    try:
        LOG_PATH.parent.mkdir(parents=True, exist_ok=True)
        with open(LOG_PATH, "a", encoding="utf-8") as f:
            f.write(json.dumps(rec, ensure_ascii=False) + "\n")
    except Exception as exc:            # noqa: BLE001 - 最后兜底到 stderr
        sys.stderr.write(f"[probe] cannot write {LOG_PATH}: {exc}\n")
    return rec


def record_consult(project, kind, section=None, detail=None):
    """记录一次成功的探针调用（G-PROBE-CONSULT 只认 pid_status）。"""
    at = _now_iso()
    section = str(section).strip() if section is not None else None
    try:
        conn = _connect(project)
        conn.execute(
            "insert into probe_consults(kind,project,section,at,detail) values(?,?,?,?,?)",
            (kind, project, section, at,
             json.dumps(detail, ensure_ascii=False) if detail is not None else None))
        conn.commit()
        conn.close()
        return at
    except Exception as exc:            # noqa: BLE001
        log_gate_failure("probe_consult_record", project, section, "error",
                         f"{type(exc).__name__}: {exc}")
        return None


def last_consult(project, kind="pid_status", section=None):
    conn = _connect(project)
    try:
        if section:
            # 只认本节咨询：项目级 pid_status（section 为空）不能替代 pid_status(project, section)
            row = conn.execute(
                "select at from probe_consults where project=? and kind=? "
                "and section=? order by id desc limit 1",
                (project, kind, str(section).strip())).fetchone()
        else:
            row = conn.execute(
                "select at from probe_consults where project=? and kind=? "
                "order by id desc limit 1", (project, kind)).fetchone()
        return row[0] if row else None
    finally:
        conn.close()


def recent_gate_failures(project, limit=20):
    try:
        conn = _connect(project)
        names = _table_names(conn)
        if "probe_gate_failures" not in names:
            conn.close()
            return []
        rows = conn.execute(
            "select gate,section,outcome,detail,at from probe_gate_failures "
            "where project=? order by id desc limit ?", (project, int(limit))).fetchall()
        conn.close()
        return [{"gate": r[0], "section": r[1], "outcome": r[2],
                 "detail": r[3], "at": r[4]} for r in rows]
    except Exception as exc:            # noqa: BLE001
        log_gate_failure("probe_read_failures", project, None, "error",
                         f"{type(exc).__name__}: {exc}")
        return [{"gate": "probe_read_failures", "outcome": "error",
                 "detail": f"{type(exc).__name__}: {exc}", "at": _now_iso()}]


def _file_log_tail(limit=5):
    try:
        if not LOG_PATH.exists():
            return []
        lines = LOG_PATH.read_text(encoding="utf-8").splitlines()[-limit:]
        out = []
        for line in lines:
            try:
                out.append(json.loads(line))
            except Exception:
                out.append({"raw": line[:500]})
        return out
    except Exception as exc:            # noqa: BLE001
        return [{"error": f"{type(exc).__name__}: {exc}", "path": str(LOG_PATH)}]


def probe_health(project=None):
    script = _core.WS_ROOT / "gen" / "pid_probe.py"
    health = {
        "probe_script": str(script),
        "probe_script_ready": script.is_file(),
        "log_file": str(LOG_PATH),
        "tables": {},
    }
    if project:
        try:
            conn = _connect(project)
            names = _table_names(conn)
            conn.close()
            for t in ("pid_ledger", "pid_events", "runs",
                      "probe_consults", "probe_gate_failures"):
                health["tables"][t] = t in names
        except Exception as exc:        # noqa: BLE001
            health["tables_error"] = f"{type(exc).__name__}: {exc}"
    return health


# ---------------------------------------------------------------- 直接读四账（与 gen/pid_reconcile.py 同口径）
def _body_refs(project):
    """{节号: set(pid)}；与 pid_reconcile 一样扫描 teams/write/*.md。"""
    refs = {}
    write_dir = _core._write_dir(project)
    if not write_dir.exists():
        return refs
    for path in sorted(write_dir.glob("*.md")):
        try:
            text = path.read_text(encoding="utf-8")
        except Exception as exc:        # noqa: BLE001
            log_gate_failure("pid_status", project, path.stem, "error",
                             f"读取正文失败: {type(exc).__name__}: {exc}")
            text = ""
        refs[path.stem] = set(_PID_RE.findall(text))
    return refs


def _slot_rows(project):
    conn = _connect(project)
    try:
        return conn.execute(
            "select section,slot,pid,value,status from slots order by section,slot").fetchall()
    finally:
        conn.close()


def _template_sections():
    t = _core.tpl()
    return t, (t.get("sections") or {})


# ---------------------------------------------------------------- 本地账本（与 gen/pid_probe.py 五态同口径，供热路径使用）
_EVIDENCE_CACHE = {"map": None, "source": None, "errors": []}


def _norm_text(value):
    return str(value if value is not None else "").strip()


def _value_hash_row(row):
    """与 gen/pid_probe.py::_value_hash 完全一致的 value_hash。"""
    if not row:
        return None
    value = _norm_text(row.get("value"))
    unit = _norm_text(row.get("unit"))
    derived = _norm_text(row.get("derived_value"))
    if not (value or derived):
        return None
    canon = json.dumps({"value": value, "unit": unit, "derived_value": derived},
                       ensure_ascii=False, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(canon.encode("utf-8")).hexdigest()


def _slot_rows_full(project):
    conn = _connect(project)
    try:
        cur = conn.execute(
            "select rowid as _rowid, section, slot, pid, value, unit, "
            "derived_value, fact_key, status from slots order by rowid")
        keys = [d[0] for d in cur.description]
        return [dict(zip(keys, r)) for r in cur.fetchall()]
    finally:
        conn.close()


def _evidence_map():
    """evidence_hint 来源：活动模板块 > 形包/形包.yaml > 形包/形包-v2.yaml。"""
    if _EVIDENCE_CACHE["map"] is not None:
        return (_EVIDENCE_CACHE["map"], _EVIDENCE_CACHE["source"],
                _EVIDENCE_CACHE["errors"])
    by_id, errors = {}, []
    source = None
    for path in (_core.WS_ROOT / "形包" / "形包.yaml",
                 _core.WS_ROOT / "形包" / "形包-v2.yaml"):
        try:
            import yaml
            text = path.read_text(encoding="utf-8")
            if hasattr(yaml, "CSafeLoader"):
                data = yaml.load(text, Loader=yaml.CSafeLoader) or {}
            else:
                data = yaml.safe_load(text) or {}
            for sid, sec in (data.get("sections") or {}).items():
                for slot in sec.get("slots") or []:
                    ev = slot.get("evidence")
                    if not ev:
                        continue
                    title = _norm_text(slot.get("title") or slot.get("name"))
                    by_id[slot.get("id")] = str(ev)
                    by_id[(sid, title)] = str(ev)
            if by_id:
                source = str(path)
                break
        except Exception as exc:        # noqa: BLE001 - 记录并继续下一个候选
            errors.append({"path": str(path),
                           "error": f"{type(exc).__name__}: {exc}"})
            log_gate_failure("pid_missing", None, None, "error",
                             f"读取 evidence 源失败 {path}: {type(exc).__name__}: {exc}")
    _, sections = _template_sections()
    for sid, sec in sections.items():
        for block in sec.get("blocks") or []:
            ev = block.get("evidence")
            if ev:
                by_id[block.get("block_id") or block.get("id")] = str(ev)
                by_id[(sid, _norm_text(block.get("title") or block.get("name")))] = str(ev)
    _EVIDENCE_CACHE.update({"map": by_id, "source": source, "errors": errors})
    return by_id, source, errors


def _fallback_hint_local(block):
    if not block:
        return ""
    parts = []
    if block.get("search_hints"):
        parts.append("检索线索：" + "；".join(
            str(x) for x in block["search_hints"][:4]))
    if block.get("inputs"):
        parts.append("所需输入：" + "；".join(
            str(x) for x in block["inputs"][:4]))
    return " / ".join(parts)


def _responsibility_local(block, state):
    if state == "dangling":
        return "写作（改挂正确 pid 或删除引用）+ 抽取（补槽）"
    if state == "orphan":
        return "写作（决定引用；不引用需在 _repair 说明）"
    if state == "pending":
        return "抽取（补值）；若为缺口则写作侧留白"
    mode = str((block or {}).get("mode") or "")
    if mode == "standard":
        return "抽取（标准/条款）"
    if mode == "client":
        return "客户/抽取（补料）"
    if mode == "retrieve":
        return "抽取（检索）"
    if mode == "derive":
        return "写作（算式复算）"
    return "抽取（补槽/补块）"


def _block_for_local(section, slot=None, block_id=None):
    _, sections = _template_sections()
    blocks = (sections.get(section) or {}).get("blocks") or []
    if block_id:
        for block in blocks:
            if (block.get("block_id") or block.get("id")) == block_id:
                return block
    target = _norm_text(slot)
    for block in blocks:
        if _norm_text(block.get("title") or block.get("name")) == target:
            return block
    return None


def _local_ledger(project):
    """按模板块建账，五态互斥：dangling > missing > pending > orphan > filled。"""
    _, sections = _template_sections()
    rows = _slot_rows_full(project)
    refs = _body_refs(project)
    cited_by_pid = collections.defaultdict(set)
    for sec, pids in refs.items():
        for pid in pids:
            cited_by_pid[pid].add(sec)

    slot_by_key, slot_by_pid = {}, {}
    for row in rows:
        pid = _norm_text(row.get("pid"))
        slot_by_key[(row.get("section"), _norm_text(row.get("slot")))] = row
        if pid:
            slot_by_pid[pid] = row

    ledger = {}
    used = set()
    template_states = collections.Counter()
    template_axes = collections.Counter()
    for sid, sec in sections.items():
        for block in sec.get("blocks") or []:
            title = _norm_text(block.get("title") or block.get("name"))
            block_id = block.get("block_id") or block.get("id")
            row = slot_by_key.get((sid, title))
            expected_pid = _core._pid(sid, title)
            if row is None:
                row = slot_by_pid.get(expected_pid)
            if row is not None and row["_rowid"] in used:
                row = None
            if row is not None:
                used.add(row["_rowid"])
            pid = _norm_text((row or {}).get("pid")) or expected_pid
            if pid in ledger:
                log_gate_failure("pid_status", project, sid, "error",
                                 f"重复 pid: {pid}（块 {block_id}）")
                continue
            cited = sorted(cited_by_pid.get(pid, ()))
            present = row is not None
            has_value = present and bool(
                _norm_text(row.get("value")) or _norm_text(row.get("derived_value")))
            # v0.4 §5：state 由三轴派生；state 保留五态兼容标签。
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
            elif not present and cited:
                axis_state, state = "dangling", "dangling"
            else:
                axis_state, state = "missing", "missing"
            template_states[state] += 1
            template_axes[axis_state] += 1
            ledger[pid] = {
                "pid": pid, "section": sid, "slot": title, "block_id": block_id,
                "mode": block.get("mode"), "state": state,
                "axis_state": axis_state, "has_slot": has_slot,
                "has_value": has_value_i, "has_citation": has_citation,
                "value_hash": _value_hash_row(row) if row else None,
                "cited_sections": cited, "in_slots": present,
            }

    for row in rows:
        pid = _norm_text(row.get("pid"))
        if not pid or row["_rowid"] in used or pid in ledger:
            continue
        cited = sorted(cited_by_pid.get(pid, ()))
        has_value = bool(_norm_text(row.get("value"))
                         or _norm_text(row.get("derived_value")))
        if not has_value and not cited:
            axis_state, state = "empty", "pending"
        elif not has_value and cited:
            axis_state, state = "pending_cited", "pending"
        elif has_value and not cited:
            axis_state, state = "orphan", "orphan"
        else:
            axis_state, state = "filled", "filled"
        ledger[pid] = {
            "pid": pid, "section": row.get("section"),
            "slot": row.get("slot"), "block_id": None, "mode": None,
            "state": state, "axis_state": axis_state,
            "has_slot": 1, "has_value": 1 if has_value else 0,
            "has_citation": 1 if cited else 0,
            "value_hash": _value_hash_row(row),
            "cited_sections": cited, "in_slots": True,
        }

    for pid in sorted(set(cited_by_pid) - set(slot_by_pid)):
        if pid in ledger:
            continue
        cited = sorted(cited_by_pid[pid])
        ledger[pid] = {
            "pid": pid, "section": cited[0] if cited else None,
            "slot": None, "block_id": None, "mode": None,
            "state": "dangling", "axis_state": "dangling",
            "has_slot": 0, "has_value": 0, "has_citation": 1,
            "value_hash": None,
            "cited_sections": cited, "in_slots": False,
        }

    return {
        "rows": ledger,
        "refs": refs,
        "sections": sections,
        "state_counts": collections.Counter(r["state"] for r in ledger.values()),
        "axis_counts": collections.Counter(r["axis_state"] for r in ledger.values()),
        "template_states": template_states,
        "template_axes": template_axes,
        "slot_pids": set(slot_by_pid),
        "all_cited": set(cited_by_pid),
    }


def _local_status(project, section=None):
    L = _local_ledger(project)
    counts_raw = L["state_counts"]
    template = L["template_states"]
    slot_pids, all_cited = L["slot_pids"], L["all_cited"]
    counts = {k: int(counts_raw.get(k, 0))
              for k in ("filled", "pending", "missing", "orphan", "dangling")}
    axis_counts = {k: int(v) for k, v in (L.get("axis_counts") or {}).items()}
    filled_value = counts_raw.get("filled", 0) + counts_raw.get("orphan", 0)
    pending = counts_raw.get("pending", 0)
    missing = counts_raw.get("missing", 0)
    dangling = len(all_cited - slot_pids)
    A = sum(len((sec or {}).get("blocks") or [])
            for sec in L["sections"].values())
    B = len(slot_pids)
    C = len(all_cited)
    orphan = len(slot_pids - all_cited)
    tfv = template.get("filled", 0) + template.get("orphan", 0)
    tp = template.get("pending", 0)
    tm = template.get("missing", 0)
    td = template.get("dangling", 0)
    A_check = sum(template.values())
    accounts = {
        "A_应有_模板块": A, "B_实有_带pid槽": B,
        "C_正文引用": C, "D_悬空": dangling,
        "filled_有值且引用": counts["filled"],
        "orphan_有值未引用": orphan,
        "pending_有槽无值": pending,
        "missing_应有缺槽": missing,
        "filled_value_有值合计": filled_value,
        "B_eq_filled_value_plus_pending": filled_value + pending == B,
        "A_eq_filled_value_pending_missing": tfv + tp + tm + td == A,
        "C_eq_B_minus_orphan": B - orphan == C,
        "equations": {
            "A = 有值 + 待值 + 缺槽 + 悬空(模板)": f"{A} = {tfv} + {tp} + {tm} + {td}",
            "B = 有值 + 待值": f"{B} = {filled_value} + {pending}",
            "C = B - 未引用": f"{C} = {B} - {orphan}",
            "D = 悬空": f"{dangling} = {dangling}",
        },
        "consistent": {
            "A": A_check == A and (tfv + tp + tm + td) == A,
            "B": filled_value + pending == B,
            "C": (B - orphan == C) if dangling == 0 else (C - dangling + orphan == B),
            "D": counts_raw.get("dangling", 0) == dangling,
        },
        "axis_counts": axis_counts,
        "note": "与 gen/pid_probe.py build_ledger 同口径的五态互斥账；"
                "A=filled+orphan+pending+missing，B=filled+orphan+pending，"
                "C=B-orphan，D=dangling。与 gen/pid_reconcile.py 四账一致。"
                "state 为兼容标签，axis_counts 给出 v0.4 三轴派生态。",
    }

    per = collections.defaultdict(collections.Counter)
    for row in L["rows"].values():
        per[row.get("section")][row["state"]] += 1
    details = []
    for sid, sec in L["sections"].items():
        c = per.get(sid, collections.Counter())
        details.append({
            "section": sid, "title": sec.get("title"),
            "blocks": len(sec.get("blocks") or []),
            "slot_rows": sum(1 for r in L["rows"].values()
                             if r.get("section") == sid and r.get("in_slots")),
            "pids": c.get("filled", 0) + c.get("orphan", 0) + c.get("pending", 0),
            "filled": c.get("filled", 0),
            "pending": c.get("pending", 0),
            "missing": c.get("missing", 0),
            "orphan": c.get("orphan", 0),
            "orphan_local": c.get("orphan", 0),
            "dangling": c.get("dangling", 0),
            "cited": len(L["refs"].get(sid) or []),
        })
    known = set(L["sections"])
    for sid in sorted(set(per) - known):
        c = per[sid]
        details.append({
            "section": sid, "title": None, "blocks": 0,
            "slot_rows": sum(1 for r in L["rows"].values()
                             if r.get("section") == sid and r.get("in_slots")),
            "pids": c.get("filled", 0) + c.get("orphan", 0) + c.get("pending", 0),
            "filled": c.get("filled", 0), "pending": c.get("pending", 0),
            "missing": c.get("missing", 0), "orphan": c.get("orphan", 0),
            "orphan_local": c.get("orphan", 0), "dangling": c.get("dangling", 0),
            "cited": len(L["refs"].get(sid) or []),
        })
    if section:
        details = [d for d in details if str(d["section"]) == str(section)]
        if not details:
            details = [{"section": str(section), "found": False, "title": None,
                        "blocks": 0, "slot_rows": 0, "pids": 0, "filled": 0,
                        "pending": 0, "missing": 0, "orphan": 0,
                        "orphan_local": 0, "dangling": 0, "cited": 0}]
    return {"counts": counts, "axis_counts": axis_counts, "accounts": accounts,
            "sections": details, "ledger": L}


def pid_missing(project, limit=50, section=None):
    L = _local_ledger(project)
    evidence_by_id, evidence_source, evidence_errors = _evidence_map()
    state_order = {"dangling": 0, "missing": 1, "pending": 2, "orphan": 3}
    items, no_evidence = [], []
    for pid, row in L["rows"].items():
        if row["state"] == "filled":
            continue
        if section and str(row.get("section")) != str(section):
            continue
        block = _block_for_local(row.get("section"), row.get("slot"),
                                 row.get("block_id"))
        ev = (evidence_by_id.get(row.get("block_id"))
              or evidence_by_id.get((row.get("section"),
                                     _norm_text(row.get("slot")))) or "")
        fallback = _fallback_hint_local(block)
        item = {
            "section": row.get("section"), "block_id": row.get("block_id"),
            "slot": row.get("slot"), "pid": pid, "state": row["state"],
            "mode": row.get("mode"), "evidence_hint": ev,
            "evidence_from": ("template.evidence" if ev else
                              ("search_hints+inputs" if fallback else "unavailable")),
            "fallback_hint": fallback,
            "responsibility": _responsibility_local(block, row["state"]),
            "cited_sections": row.get("cited_sections") or [],
            "reason": row["state"],
        }
        items.append(item)
        if row["state"] == "missing" and not ev:
            no_evidence.append(item)
    items.sort(key=lambda x: (state_order.get(x["state"], 9),
                              str(x.get("section") or ""), str(x.get("slot") or "")))
    no_evidence.sort(key=lambda x: (str(x.get("section") or ""),
                                    str(x.get("slot") or "")))
    try:
        limit = max(1, min(int(limit or 50), 500))
    except Exception:
        limit = 50
    return {
        "ok": True, "tool": "pid_missing", "project": project,
        "section": section, "total": len(items),
        "returned": len(items[:limit]), "items": items[:limit],
        "no_evidence_total": len(no_evidence),
        "source": "local_ledger",
        "evidence_source": evidence_source,
        "evidence_errors": evidence_errors,
        "note": "evidence_hint 优先取模板块 evidence（形包.yaml 增强源）；"
                "缺省退回 search_hints+inputs，并标 evidence_from。",
    }


def _uncheckpointed_from_ledger(project, ledger, section=None):
    """读 runs.summary_json 的 ledger 快照，与当前账本比 value_hash（快，无子进程）。"""
    conn = _connect(project)
    try:
        names = _table_names(conn)
        if "runs" not in names:
            return None
        row = conn.execute(
            "select id,at,summary_json from runs order by id desc limit 1").fetchone()
    finally:
        conn.close()
    if not row:
        return {"available": True, "count": 0, "baseline_missing": True,
                "last_run": None, "source": "runs_snapshot"}
    try:
        prev = (json.loads(row[2] or "{}").get("ledger") or {})
    except Exception as exc:            # noqa: BLE001
        log_gate_failure("G-PROBE-CHECKPOINT", project, section, "error",
                         f"runs.summary_json 解析失败: {type(exc).__name__}: {exc}")
        return {"available": False, "count": 0,
                "detail": "runs.summary_json 解析失败"}
    changed = []
    for pid, item in (ledger or {}).get("rows", {}).items():
        old = prev.get(pid)
        if not old:
            continue
        if section:
            related = {str(item.get("section"))}
            related |= {str(x) for x in (item.get("cited_sections") or [])}
            related |= {str(x) for x in (old.get("cited_sections") or [])}
            if str(section) not in related:
                continue
        if old.get("value_hash") != item.get("value_hash"):
            changed.append(pid)
    return {"available": True, "count": len(changed),
            "pids": changed[:20], "last_run": row[0], "at": row[1],
            "source": "runs_snapshot"}


# ---------------------------------------------------------------- 工具：pid_status
def pid_status(project, section=None):
    at = _now_iso()
    local = _local_status(project, section)
    # evidence 映射只在 pid_missing 首次调用时解析；status 不为此付 YAML 解析成本
    evidence_source = _EVIDENCE_CACHE.get("source")
    evidence_errors = _EVIDENCE_CACHE.get("errors") or []
    # 版本层摘要：HEAD / commit 数 / gate_results；失败必须可见（P1-2）。
    try:
        version = _core.version_summary(project)
    except Exception as exc:            # noqa: BLE001 - 探针不得静默
        rec = log_gate_failure("pid_status.version", project, section, "error",
                               f"{type(exc).__name__}: {exc}")
        version = {"ok": False, "error": f"{type(exc).__name__}: {exc}",
                   "logged": rec}
    result = {
        "ok": True, "tool": "pid_status", "project": project,
        "section": section, "at": at,
        "source": "local_ledger",
        "counts": local["counts"],
        "axis_counts": local.get("axis_counts") or {},
        "accounts": local["accounts"],
        "sections": local["sections"],
        "version": version,
        "uncheckpointed": _uncheckpointed_from_ledger(
            project, local["ledger"], section),
        "gate_failures": recent_gate_failures(project),
        "probe_status_failures": _file_log_tail(10),
        "probe_health": probe_health(project),
        "evidence_source": evidence_source,
        "evidence_errors": evidence_errors,
        "cli_error": None,
    }
    # 联调/抽查：PID_PROBE_STATUS_CLI=1 时额外跑第 1 路 CLI 对账，不影响主返回
    if os.environ.get("PID_PROBE_STATUS_CLI") == "1":
        cli_data, cli_err = _run_cli("status", project, {"section": section})
        if cli_data and cli_data.get("ok"):
            result["cli_crosscheck"] = {
                "state_counts": cli_data.get("state_counts"),
                "accounts": cli_data.get("accounts"),
            }
        else:
            result["cli_crosscheck"] = {"error": cli_err}
            if cli_err and cli_err.get("error") != "probe_not_ready":
                log_gate_failure("pid_status", project, section, "error",
                                 json.dumps(cli_err, ensure_ascii=False))
    recorded = record_consult(project, "pid_status", section)
    result["consult_recorded"] = bool(recorded)
    result["consulted_at"] = recorded
    if not recorded:
        result["probe_errors"] = recent_gate_failures(project, limit=3)
    return result


# ---------------------------------------------------------------- 工具：pid_missing
# ---------------------------------------------------------------- 第 1 路 CLI 适配
def _probe_script():
    """探针脚本：允许 PID_PROBE_SCRIPT 覆盖（联调/故障注入用），默认 gen/pid_probe.py。"""
    override = os.environ.get("PID_PROBE_SCRIPT")
    path = pathlib.Path(override).expanduser() if override else (
        _core.WS_ROOT / "gen" / "pid_probe.py")
    return path if path.is_file() else None


def _extract_json(text):
    text = (text or "").strip()
    if not text:
        return None
    try:
        return json.loads(text)
    except Exception as exc:            # noqa: BLE001 - 非纯 JSON；继续尝试截取
        parse_error = exc
    start, end = text.find("{"), text.rfind("}")
    if 0 <= start < end:
        try:
            return json.loads(text[start:end + 1])
        except Exception:               # noqa: BLE001
            return None
    start, end = text.find("["), text.rfind("]")
    if 0 <= start < end:
        try:
            return json.loads(text[start:end + 1])
        except Exception:               # noqa: BLE001
            return None
    return None


def _run_cli(command, project, options=None, timeout=120):
    """调用 gen/pid_probe.py。返回 (data, error)。脚本未就绪 → error=probe_not_ready。"""
    script = _probe_script()
    if not script:
        return None, {
            "error": "probe_not_ready",
            "detail": "gen/pid_probe.py 不存在；探针脚本由第 1 路交付，MCP 工具已就绪等待联调",
            "expected_path": str(_core.WS_ROOT / "gen" / "pid_probe.py"),
        }
    optargs = []
    for key, val in (options or {}).items():
        if val is None:
            continue
        optargs += ["--" + str(key).replace("_", "-"), str(val)]
    base = [sys.executable, str(script), command]
    variants = [
        base + ["--project", str(project), "--json"] + optargs,
        base + [str(project), "--json"] + optargs,
        base + ["--json", "--project", str(project)] + optargs,
    ]
    last = None
    for argv in variants:
        try:
            proc = subprocess.run(argv, cwd=str(_core.WS_ROOT),
                                  capture_output=True, text=True, timeout=timeout)
        except Exception as exc:        # noqa: BLE001
            last = {"error": "probe_exec_failed",
                    "detail": f"{type(exc).__name__}: {exc}", "argv": argv}
            continue
        if proc.returncode != 0:
            msg = (proc.stderr or "") + (proc.stdout or "")
            last = {"error": "probe_cli_failed",
                    "returncode": proc.returncode,
                    "stderr": (proc.stderr or "")[-4000:],
                    "stdout": (proc.stdout or "")[-4000:],
                    "argv": argv}
            if ("unrecognized arguments" in msg or "invalid choice" in msg
                    or "the following arguments are required" in msg
                    or proc.returncode == 2):
                continue                # CLI 形态不符，换下一种入参形态
            break
        data = _extract_json(proc.stdout)
        if data is None:
            last = {"error": "probe_bad_output",
                    "detail": "gen/pid_probe.py 未输出可解析 JSON",
                    "stdout": (proc.stdout or "")[-4000:],
                    "stderr": (proc.stderr or "")[-1000:],
                    "argv": argv}
            continue
        return data, None
    return None, last or {"error": "probe_unknown"}


def _split_events(events):
    value_changed, cited = [], []
    for ev in events or []:
        if not isinstance(ev, dict):
            continue
        kind = str(ev.get("event_type") or ev.get("event") or ev.get("kind")
                   or ev.get("type") or ev.get("change_type") or "").lower()
        old, new = ev.get("old_value"), ev.get("new_value")
        old_hash, new_hash = ev.get("old_hash"), ev.get("new_hash")
        is_value = ("value" in kind or "change" in kind
                    or (old is not None and new is not None and str(old) != str(new))
                    or (old_hash is not None and new_hash is not None
                        and str(old_hash) != str(new_hash)))
        is_cite = ("cite" in kind or "reference" in kind or kind in {"ref", "cited"})
        if is_cite and not is_value:
            cited.append(ev)
        elif is_value:
            value_changed.append(ev)
        elif ev.get("pid"):
            cited.append(ev)
    return value_changed, cited


def _normalize_diff(project, data):
    """把第 1 路 CLI 的返回统一成 value_changed / cited 两组（带关联节）。"""
    if isinstance(data, list):
        value_changed, cited = _split_events(data)
        summary = {}
    elif isinstance(data, dict):
        value_changed = (data.get("value_changed") or data.get("value_changes")
                         or data.get("changed") or [])
        cited = (data.get("cited") or data.get("new_citations")
                 or data.get("references") or data.get("added_citations") or [])
        if not value_changed and not cited:
            value_changed, cited = _split_events(
                data.get("events") or data.get("items") or data.get("changes") or [])
        summary = {k: v for k, v in data.items()
                   if k not in {"value_changed", "value_changes", "changed",
                                "cited", "new_citations", "references",
                                "added_citations", "events", "items", "changes"}}
    else:
        return [], [], {"raw": data}

    def _enrich(items):
        out = []
        for ev in items or []:
            if not isinstance(ev, dict):
                out.append({"raw": ev})
                continue
            item = dict(ev)
            if not item.get("section"):
                item["section"] = item.get("sec") or item.get("section_id")
            if not item.get("section") and item.get("pid"):
                try:
                    conn = _connect(project)
                    row = conn.execute(
                        "select section,slot from slots where pid=? limit 1",
                        (item["pid"],)).fetchone()
                    conn.close()
                    if row:
                        item["section"], item.setdefault("slot", row[1])
                except Exception as exc:  # noqa: BLE001
                    log_gate_failure("pid_diff", project, None, "error",
                                     f"补全事件关联节失败: {type(exc).__name__}: {exc}")
            out.append(item)
        return out

    return _enrich(value_changed), _enrich(cited), summary


# ---------------------------------------------------------------- 本地回退（第 1 路脚本未就绪时）
# 只写本路自己的 probe_snapshots / probe_events，不碰 pid_ledger / pid_events / runs。
def _fallback_snapshot(project):
    conn = _connect(project)
    try:
        rows = conn.execute(
            "select section,slot,pid,value,status from slots").fetchall()
    finally:
        conn.close()
    values = {}
    for sec, slot, pid, value, status in rows:
        if pid:
            values[pid] = {"section": sec, "slot": slot,
                           "value": "" if value is None else str(value)}
    refs = {sec: sorted(pids) for sec, pids in _body_refs(project).items()}
    return {"values": values, "refs": refs}


def _summarize_events(events):
    value_changed, cited, uncited = [], [], []
    for sec, pid, typ, old, new in events:
        item = {"section": sec, "pid": pid, "event_type": typ,
                "old_value": old, "new_value": new}
        if typ.startswith("value"):
            value_changed.append(item)
        elif typ == "cited":
            cited.append(item)
        else:
            uncited.append(item)
    return {"value_changed": value_changed, "cited": cited, "uncited": uncited,
            "counts": {"value_changed": len(value_changed),
                       "cited": len(cited), "uncited": len(uncited)}}


def _fallback_checkpoint(project, note):
    at = _now_iso()
    run_id = "RUN-" + hashlib.sha1(
        f"{project}|{at}|{note}".encode("utf-8")).hexdigest()[:12]
    cur = _fallback_snapshot(project)
    conn = _connect(project)
    try:
        prev = conn.execute(
            "select run_id,snapshot_json,at from probe_snapshots "
            "where project=? order by at desc, rowid desc limit 1",
            (project,)).fetchone()
    finally:
        conn.close()

    events = []
    if prev and prev[1]:
        try:
            old = json.loads(prev[1])
        except Exception as exc:        # noqa: BLE001
            log_gate_failure("pid_checkpoint", project, None, "error",
                             f"旧快照 JSON 损坏: {type(exc).__name__}: {exc}")
            old = {"values": {}, "refs": {}}
        old_values = old.get("values") or {}
        for pid, val in cur["values"].items():
            old_val = old_values.get(pid)
            if old_val is None:
                events.append((val["section"], pid, "value_changed",
                               None, val["value"]))
            elif str(old_val.get("value") or "") != str(val.get("value") or ""):
                events.append((val["section"], pid, "value_changed",
                               old_val.get("value"), val["value"]))
        for pid, old_val in old_values.items():
            if pid not in cur["values"]:
                events.append((old_val.get("section"), pid, "value_removed",
                               old_val.get("value"), None))
        old_refs = old.get("refs") or {}
        for sec, pids in cur["refs"].items():
            for pid in sorted(set(pids) - set(old_refs.get(sec) or [])):
                events.append((sec, pid, "cited", None, None))
        for sec, pids in old_refs.items():
            for pid in sorted(set(pids) - set(cur["refs"].get(sec) or [])):
                events.append((sec, pid, "uncited", None, None))

    summary = _summarize_events(events)
    conn = _connect(project)
    try:
        conn.executemany(
            "insert into probe_events(run_id,project,section,pid,event_type,"
            "old_value,new_value,at) values(?,?,?,?,?,?,?,?)",
            [(run_id, project, sec, pid, typ, old, new, at)
             for sec, pid, typ, old, new in events])
        conn.execute(
            "insert into probe_snapshots(run_id,project,at,note,snapshot_json,"
            "summary_json) values(?,?,?,?,?,?)",
            (run_id, project, at, note, json.dumps(cur, ensure_ascii=False),
             json.dumps(summary, ensure_ascii=False)))
        conn.commit()
    finally:
        conn.close()
    return {"ok": True, "tool": "pid_checkpoint", "project": project,
            "run_id": run_id, "note": note, "diff": summary,
            "from_run_id": prev[0] if prev else None,
            "source": "probe_snapshots_fallback",
            "consulted_at": record_consult(project, "pid_checkpoint", None,
                                           {"run_id": run_id, "note": note})}


def _fallback_diff(project, run_id=None, section=None):
    conn = _connect(project)
    try:
        if not run_id:
            row = conn.execute(
                "select run_id from probe_snapshots where project=? "
                "order by at desc, rowid desc limit 1", (project,)).fetchone()
            run_id = row[0] if row else None
        if not run_id:
            return {"ok": True, "tool": "pid_diff", "project": project,
                    "run_id": None, "section": section,
                    "value_changed": [], "cited": [], "uncited": [],
                    "counts": {"value_changed": 0, "cited": 0, "uncited": 0},
                    "source": "probe_snapshots_fallback",
                    "note": "尚无检查点"}
        sql = ("select section,pid,event_type,old_value,new_value,at,run_id "
               "from probe_events where project=? and run_id=?")
        args = [project, run_id]
        if section:
            sql += " and section=?"
            args.append(str(section))
        cur = conn.execute(sql + " order by id", args)
        keys = [d[0] for d in cur.description]
        rows = [dict(zip(keys, r)) for r in cur.fetchall()]
    finally:
        conn.close()
    grouped = {"value_changed": [], "cited": [], "uncited": []}
    for row in rows:
        item = {"section": row.get("section"), "pid": row.get("pid"),
                "event_type": row.get("event_type"),
                "old_value": row.get("old_value"),
                "new_value": row.get("new_value"),
                "at": row.get("at"), "run_id": row.get("run_id")}
        typ = str(row.get("event_type") or "")
        if typ.startswith("value"):
            grouped["value_changed"].append(item)
        elif typ == "cited":
            grouped["cited"].append(item)
        else:
            grouped["uncited"].append(item)
    grouped["counts"] = {"value_changed": len(grouped["value_changed"]),
                         "cited": len(grouped["cited"]),
                         "uncited": len(grouped["uncited"])}
    return {"ok": True, "tool": "pid_diff", "project": project,
            "run_id": run_id, "section": section,
            "value_changed": grouped["value_changed"],
            "cited": grouped["cited"], "uncited": grouped["uncited"],
            "counts": grouped["counts"],
            "source": "probe_snapshots_fallback",
            "consulted_at": record_consult(project, "pid_diff", section)}


def _fallback_log(project, limit=20):
    conn = _connect(project)
    try:
        rows = conn.execute(
            "select run_id,at,note,summary_json from probe_snapshots "
            "where project=? order by at desc, rowid desc limit ?",
            (project, int(limit))).fetchall()
    finally:
        conn.close()
    out = []
    for run_id, at, note, summary in rows:
        try:
            summary_obj = json.loads(summary) if summary else {}
        except Exception:               # noqa: BLE001
            summary_obj = {"raw": summary}
        out.append({"run_id": run_id, "at": at, "note": note,
                    "summary": summary_obj})
    return {"ok": True, "tool": "pid_log", "project": project,
            "runs": out, "count": len(out), "source": "probe_snapshots_fallback"}


def _fallback_uncheckpointed(project, section):
    conn = _connect(project)
    try:
        row = conn.execute(
            "select snapshot_json,at from probe_snapshots where project=? "
            "order by at desc, rowid desc limit 1", (project,)).fetchone()
    finally:
        conn.close()
    if not row:
        return {"available": True, "count": 0,
                "detail": "尚无检查点基线；先 pid_checkpoint 建立基线",
                "source": "probe_snapshots_fallback"}
    try:
        old = json.loads(row[0])
    except Exception as exc:            # noqa: BLE001
        log_gate_failure("G-PROBE-CHECKPOINT", project, section, "error",
                         f"快照 JSON 损坏: {type(exc).__name__}: {exc}")
        return {"available": False, "count": 0, "detail": "快照 JSON 损坏"}
    old_values = old.get("values") or {}
    cur = _fallback_snapshot(project)
    changed = []
    for pid, val in cur["values"].items():
        if section and str(val.get("section")) != str(section):
            continue
        old_val = old_values.get(pid)
        if old_val is None or str(old_val.get("value") or "") != str(val.get("value") or ""):
            changed.append(pid)
    return {"available": True, "count": len(changed),
            "pids": changed[:20], "last_run_at": row[1],
            "source": "probe_snapshots_fallback"}


# ---------------------------------------------------------------- 工具：pid_checkpoint / pid_diff / pid_log
def pid_checkpoint(project, note):
    data, err = _run_cli("checkpoint", project, {"note": note})
    if err:
        if err.get("error") == "probe_not_ready":
            # 第 1 路脚本未就绪：用本路快照表回退，接口与返回结构保持一致
            return _fallback_checkpoint(project, note)
        log_gate_failure("pid_checkpoint", project, None, "error",
                         json.dumps(err, ensure_ascii=False))
        return {"ok": False, "tool": "pid_checkpoint", "project": project, **err}
    run_id = (data.get("run_id") or data.get("id")
              or (data.get("run") or {}).get("run_id"))
    diff = data.get("diff") or data.get("summary")
    if diff is None:
        diff = {k: v for k, v in data.items()
                if k not in {"ok", "run_id", "id", "run", "note", "project", "at"}}
    at = record_consult(project, "pid_checkpoint", None,
                        {"run_id": run_id, "note": note})
    return {"ok": True, "tool": "pid_checkpoint", "project": project,
            "run_id": run_id, "note": note, "diff": diff,
            "source": "gen/pid_probe.py", "consulted_at": at, "raw": data}


def _event_matches_section(item, section):
    """事件与某节的关联：来源节、受影响节、新增/减少引用节任一命中。"""
    if not section:
        return True
    target = str(section)
    if str(item.get("section")) == target:
        return True
    for key in ("sections_added", "sections_removed",
                "sections_total", "cited_sections"):
        if target in [str(x) for x in (item.get(key) or [])]:
            return True
    for aff in item.get("affected_sections") or []:
        if isinstance(aff, dict) and str(aff.get("section")) == target:
            return True
    return False


def pid_diff(project, run_id=None, section=None):
    opts = {"run_id": run_id, "section": section}
    data, err = _run_cli("diff", project, opts)
    if err:
        if err.get("error") == "probe_not_ready":
            return _fallback_diff(project, run_id, section)
        log_gate_failure("pid_diff", project, section, "error",
                         json.dumps(err, ensure_ascii=False))
        return {"ok": False, "tool": "pid_diff", "project": project, **err}
    value_changed, cited, summary = _normalize_diff(project, data)
    extras = {}
    if isinstance(data, dict):
        for key in ("uncited", "created", "removed", "state_changed"):
            extras[key] = data.get(key) or []
    if section:
        value_changed = [x for x in value_changed
                         if _event_matches_section(x, section)]
        cited = [x for x in cited if _event_matches_section(x, section)]
        for key in list(extras):
            extras[key] = [x for x in extras[key]
                           if _event_matches_section(x, section)]
    at = record_consult(project, "pid_diff", section)
    return {
        "ok": True,
        "tool": "pid_diff",
        "project": project,
        "run_id": run_id,
        "section": section,
        "value_changed": value_changed,
        "cited": cited,
        **extras,
        "counts": {"value_changed": len(value_changed), "cited": len(cited)},
        "summary": summary,
        "source": "gen/pid_probe.py",
        "consulted_at": at,
    }


def pid_log(project, limit=20):
    try:
        limit = max(1, min(int(limit or 20), 200))
    except Exception:
        limit = 20
    data, err = _run_cli("log", project, {"limit": limit})
    if err:
        if err.get("error") == "probe_not_ready":
            return _fallback_log(project, limit)
        log_gate_failure("pid_log", project, None, "error",
                         json.dumps(err, ensure_ascii=False))
        return {"ok": False, "tool": "pid_log", "project": project, **err}
    runs = data.get("runs") if isinstance(data, dict) else data
    if runs is None and isinstance(data, dict):
        runs = [data]
    return {"ok": True, "tool": "pid_log", "project": project,
            "runs": runs or [], "count": len(runs or []),
            "source": "gen/pid_probe.py", "raw": data}


# ---------------------------------------------------------------- 工具：版本层 checkpoint / revert / log
def version_checkpoint(project, note):
    """版本层检查点：只调用 _core.version_checkpoint，不复制实现。

    返回 commit_id / tree_hash / events_absorbed / gate_results 数量；
    任何失败都返回 ok=false 并写 评估/probe-gate.log。
    """
    try:
        res = _core.version_checkpoint(project, message=str(note))
    except Exception as exc:            # noqa: BLE001 - 必须留痕并可见
        log_gate_failure("version_checkpoint", project, None, "error",
                         traceback.format_exc(limit=5))
        return {"ok": False, "tool": "version_checkpoint", "project": project,
                "error": f"{type(exc).__name__}: {exc}"}
    if not res.get("ok"):
        log_gate_failure("version_checkpoint", project, None, "error",
                         json.dumps(res, ensure_ascii=False, default=str))
        return {"ok": False, "tool": "version_checkpoint", "project": project,
                "error": res.get("error") or "version_checkpoint_failed",
                "detail": res}
    return {"ok": True, "tool": "version_checkpoint", "project": project,
            "note": str(note), "commit_id": res.get("commit_id"),
            "parent_id": res.get("parent_id"), "tree_hash": res.get("tree_hash"),
            "at": res.get("at"), "events_absorbed": res.get("events_absorbed"),
            "gate_results": res.get("gate_results"), "gates": res.get("gates"),
            "counts": res.get("counts")}


def version_revert(project):
    """版本层回滚：只调用 _core.revert_last。

    返回 ok / tree_hash / 计数校验结果；checks.mismatches 与
    body_sha_mismatches 原样回传（不得吞掉）。失败写 评估/probe-gate.log。
    """
    try:
        res = _core.revert_last(project)
    except Exception as exc:            # noqa: BLE001 - 必须留痕并可见
        log_gate_failure("version_revert", project, None, "error",
                         traceback.format_exc(limit=5))
        return {"ok": False, "tool": "version_revert", "project": project,
                "error": f"{type(exc).__name__}: {exc}"}
    checks = res.get("checks") or {}
    out = {"ok": bool(res.get("ok")), "tool": "version_revert",
           "project": project, "mode": res.get("mode"),
           "target_commit": res.get("target_commit"),
           "revert_commit": res.get("revert_commit"),
           "tree_hash": res.get("tree_hash"),
           "target_tree_hash": res.get("target_tree_hash"),
           "events_reverted": res.get("events_reverted"),
           "slots_restored": res.get("slots_restored"),
           "mismatches": checks.get("mismatches") or [],
           "body_sha_mismatches": checks.get("body_sha_mismatches") or [],
           "checks": checks,
           "event_errors": res.get("event_errors") or [],
           "refresh": res.get("refresh") or {},
           "ledger": res.get("ledger") or {}}
    if not out["ok"]:
        out["error"] = res.get("error") or "version_revert_failed"
        out["detail"] = res
        log_gate_failure("version_revert", project, None, "error",
                         json.dumps(out, ensure_ascii=False, default=str))
    return out


def version_log(project, limit=20):
    """版本层提交历史（只读）：最近 commits，tree_hash 只回前 12 位。"""
    try:
        limit = max(1, min(int(limit or 20), 200))
    except Exception:
        limit = 20
    db_path = _core.PROJECTS / str(project) / "报告上下文.db"
    if not db_path.exists():
        log_gate_failure("version_log", project, None, "error",
                         f"project_not_found: {db_path}")
        return {"ok": False, "tool": "version_log", "project": project,
                "error": "project_not_found"}
    try:
        conn = _core._db(project)
        try:
            rows = conn.execute(
                "select id,parent_id,at,kind,message,tree_hash from commits "
                "order by at desc, rowid desc limit ?", (limit,)).fetchall()
        finally:
            conn.close()
    except Exception as exc:            # noqa: BLE001 - 只读失败也必须留痕
        log_gate_failure("version_log", project, None, "error",
                         traceback.format_exc(limit=5))
        return {"ok": False, "tool": "version_log", "project": project,
                "error": f"{type(exc).__name__}: {exc}"}
    commits = [{"id": r[0], "parent": r[1], "at": r[2], "kind": r[3],
                "message": r[4], "tree_hash": (r[5] or "")[:12]}
               for r in rows]
    return {"ok": True, "tool": "version_log", "project": project,
            "commits": commits, "count": len(commits), "limit": limit}


# ---------------------------------------------------------------- 检查点咨询（advisory 判据用）
def uncheckpointed_value_changes(project, section):
    """本节自上次 checkpoint 以来是否有 value_changed 事件。

    热路径：读 runs.summary_json 的上次检查点账本，与当前本地账本比 value_hash（无子进程）。
    文件快照不存在或解析失败时，再调用 gen/pid_probe.py diff / pid_events / probe_snapshots。
    """
    try:
        local = _local_ledger(project)
        fast = _uncheckpointed_from_ledger(project, local, section)
        if fast is not None and fast.get("available"):
            return fast
    except Exception as exc:            # noqa: BLE001 - 记录后走慢路径
        log_gate_failure("G-PROBE-CHECKPOINT", project, section, "error",
                         f"本地账本比对失败: {type(exc).__name__}: {exc}")
    data, err = _run_cli("diff", project, {"section": section})
    if data and data.get("ok"):
        changed = data.get("value_changed") or []
        pids = []
        for ev in changed:
            pid = ev.get("pid") if isinstance(ev, dict) else None
            if pid and pid not in pids:
                pids.append(pid)
        return {"available": True, "count": len(changed),
                "pids": pids[:20], "counts": data.get("counts"),
                "last_run": data.get("from_run"),
                "source": "gen/pid_probe.py"}
    if err and err.get("error") != "probe_not_ready":
        log_gate_failure("G-PROBE-CHECKPOINT", project, section, "error",
                         json.dumps(err, ensure_ascii=False))
        return {"available": False, "count": 0,
                "error": str(err.get("error") or "probe_cli_failed")[:200],
                "detail": str(err.get("detail") or err.get("stderr") or "")[:500],
                "source": "gen/pid_probe.py"}

    conn = _connect(project)
    try:
        names = _table_names(conn)
        if "pid_events" not in names:
            # 第 1 路未建表：直接用本路检查点快照比较当前 slots 值
            return _fallback_uncheckpointed(project, section)
        cols = _table_columns(conn, "pid_events")
        type_col = next((c for c in ("event", "event_type", "kind", "type",
                                     "change_type") if c in cols), None)
        section_col = "section" if "section" in cols else None
        run_col = "run_id" if "run_id" in cols else None
        at_col = "at" if "at" in cols else ("created_at" if "created_at" in cols else None)
        pid_col = "pid" if "pid" in cols else None
        old_col = next((c for c in ("old_value", "old_hash") if c in cols), None)
        new_col = next((c for c in ("new_value", "new_hash") if c in cols), None)

        last_run_at = None
        if "runs" in names:
            rcols = _table_columns(conn, "runs")
            rat = "at" if "at" in rcols else ("created_at" if "created_at" in rcols else None)
            if rat:
                if "project" in rcols:
                    row = conn.execute(
                        f"select max({rat}) from runs where project=?",
                        (project,)).fetchone()
                else:
                    row = conn.execute(f"select max({rat}) from runs").fetchone()
                last_run_at = row[0] if row else None

        where, args = [], []
        if "project" in cols:
            where.append("project=?")
            args.append(project)
        if section_col:
            where.append(f"{section_col}=?")
            args.append(str(section))
        sql = "select * from pid_events"
        if where:
            sql += " where " + " and ".join(where)
        cur = conn.execute(sql, args)
        keys = [d[0] for d in cur.description]
        events = [dict(zip(keys, r)) for r in cur.fetchall()]
    finally:
        conn.close()

    pending = []
    for ev in events:
        kind = str(ev.get(type_col) or "").lower() if type_col else ""
        old = ev.get(old_col) if old_col else None
        new = ev.get(new_col) if new_col else None
        is_value = ("value" in kind or "change" in kind
                    or (old is not None and new is not None and str(old) != str(new)))
        if not is_value:
            continue
        if run_col and ev.get(run_col):
            # 已归属某次 checkpoint：只有晚于最近 run 的才算未登记
            if not (at_col and last_run_at and str(ev.get(at_col) or "") > str(last_run_at)):
                continue
        pending.append(ev.get(pid_col) if pid_col else ev.get("pid"))
    return {"available": True, "count": len(pending),
            "pids": [p for p in pending[:20] if p],
            "last_run_at": last_run_at}


# ---------------------------------------------------------------- MCP 分发入口
def call_tool(name, args):
    """所有工具的统一入口：失败返回 {ok:false}，绝不把异常抛给 agent。"""
    args = args or {}
    project = args.get("project")
    section = args.get("section")
    try:
        if name not in PROBE_TOOL_NAMES:
            return {"ok": False, "error": f"unknown_probe_tool:{name}"}
        if not project:
            if name in VERSION_TOOL_NAMES:
                log_gate_failure(name, project, section, "error",
                                 "missing_argument:project")
            return {"ok": False, "tool": name,
                    "error": "missing_argument:project"}
        if name == "pid_status":
            return pid_status(project, section)
        if name == "pid_missing":
            return pid_missing(project, args.get("limit", 50), section)
        if name == "pid_checkpoint":
            note = args.get("note")
            if note is None or str(note).strip() == "":
                return {"ok": False, "error": "missing_argument:note"}
            return pid_checkpoint(project, str(note))
        if name == "pid_diff":
            return pid_diff(project, args.get("run_id"), section)
        if name == "pid_log":
            return pid_log(project, args.get("limit", 20))
        if name == "version_checkpoint":
            note = args.get("note")
            if note is None or str(note).strip() == "":
                log_gate_failure("version_checkpoint", project, section, "error",
                                 "missing_argument:note")
                return {"ok": False, "tool": "version_checkpoint",
                        "project": project, "error": "missing_argument:note"}
            return version_checkpoint(project, str(note))
        if name == "version_revert":
            return version_revert(project)
        if name == "version_log":
            return version_log(project, args.get("limit", 20))
        return {"ok": False, "error": f"unhandled_probe_tool:{name}"}
    except Exception as exc:            # noqa: BLE001 - 统一兜底，写日志并可见
        detail = traceback.format_exc(limit=5)
        log_gate_failure(name, project, section, "error", detail)
        return {"ok": False, "tool": name, "project": project,
                "error": f"{type(exc).__name__}: {exc}",
                "hint": "查看 评估/probe-gate.log 或 pid_status.probe_health"}
