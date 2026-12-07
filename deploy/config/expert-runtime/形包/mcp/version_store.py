#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""项目级版本库：commits / tree_entries / refs / events / gate_results。

本模块补齐 PRD v0.3-v0.5 的「版本层」缺口（P1-B1/B3/B4/B5/B6）以及
v0.6 的双哈希口径修复（V6-H1/H2 的服务端实现）：

- P1-B1：五张版本层表由 ensure_schema() 幂等创建；不建 merge_conflicts。
- P1-B3：tree_hash() 严格按 v0.5 §1.2 的 UTF-8 字节序规则计算。
- P1-B4：create_commit() 生成 commits + tree_entries + refs/HEAD；
          migrate 脚本把当前树写成初始 commit。
- P1-B5/B6：revert_last() 恢复目标 commit 的整棵树，并重建
          section_state / fact_locations / table_cell_locations / pid_ledger，
          最后用 tree_hash 和计数快照双重校验 file↔DB 一致。
- P2-C1：emit_event() 是写路径事件的统一入口，事件先落 events（commit_id 为空），
          下一次 checkpoint 再收编到新 commit，顺序固定为
          「事件 → 检查点 → gate_results」。
- P4-D1/D2：approval_report() 按节给出 approved / 有效判定 / 过期判定，
          所有哈希比较限定在同一 hash_scope 内（V6-H2）。

边界：模块内所有失败都写 评估/probe-gate.log，并返回/抛出可见错误；
      不吞异常，不静默降级。
"""
from __future__ import annotations

import datetime
import hashlib
import json
import os
import pathlib
import re
import sqlite3
import sys
import traceback

import _core

EMPTY_TREE_SHA256 = "e3b0c44298fc1c149afbf4c8996fb92427ae41e4649b934ca495991b7852b855"
LOG_PATH = _core.WS_ROOT / "评估" / "probe-gate.log"

# 版本层表名（P1-B1）：验收只认这五张；merge_conflicts 按 v0.4 §6 明确不建。
VERSION_TABLES = ("commits", "tree_entries", "refs", "events", "gate_results")


# ---------------------------------------------------------------- 基础工具
def now_iso():
    """版本层统一时间：ISO-8601 秒级（v0.5 §1.3）。"""
    return datetime.datetime.now().isoformat(timespec="seconds")


def log_failure(project, context, exc=None, section=None, detail=None, outcome="error"):
    """版本层失败日志：文件 + probe_gate_failures（存在才写）。绝不抛异常。

    解决 P1-2 静默失败缺口：任何 except 都必须留下可查证据。
    """
    at = now_iso()
    if detail is None:
        detail = (f"{type(exc).__name__}: {exc}" if exc is not None
                  else "unknown error")
    rec = {"at": at, "gate": context, "project": project, "section": section,
           "outcome": outcome, "detail": str(detail)[:4000]}
    try:
        LOG_PATH.parent.mkdir(parents=True, exist_ok=True)
        with open(LOG_PATH, "a", encoding="utf-8") as f:
            f.write(json.dumps(rec, ensure_ascii=False) + "\n")
    except Exception as exc2:  # noqa: BLE001 - 最后兜底到 stderr
        sys.stderr.write(f"[version_store] cannot write {LOG_PATH}: {exc2}\n")
    try:
        dbp = _core.PROJECTS / str(project) / "报告上下文.db"
        if project and dbp.exists():
            conn = sqlite3.connect(str(dbp))
            try:
                if conn.execute("select 1 from sqlite_master where type='table' "
                                "and name='probe_gate_failures'").fetchone():
                    conn.execute(
                        "insert into probe_gate_failures(gate,project,section,outcome,detail,at) "
                        "values(?,?,?,?,?,?)",
                        (context, str(project), section, outcome,
                         str(detail)[:4000], at))
                    conn.commit()
            finally:
                conn.close()
    except Exception as exc3:  # noqa: BLE001 - 文件日志已写，这里只补充
        rec["db_log_error"] = f"{type(exc3).__name__}: {exc3}"
    return rec


def canonical_json(obj):
    """v0.5 §1.1 的 canonical JSON：UTF-8、无 BOM、键排序、紧凑分隔符。"""
    return json.dumps(obj, ensure_ascii=False, sort_keys=True, separators=(",", ":"))


def body_region(text):
    """取文件 BODY 区原文（不 trim），用于 blob_hash 与 revert 回写。

    与 _core._section_body 的区别：后者 strip 换行供 body_sha256 使用；
    这里保留原换行，符合 v0.5 §1.1「按文件 BODY 区原文，不做 trim」。
    """
    text = text or ""
    start_mark = "<!-- BODY:START -->"
    end_mark = "<!-- BODY:END -->"
    a, b = text.find(start_mark), text.find(end_mark)
    if a >= 0 and b >= 0 and b >= a:
        return text[a + len(start_mark):b]
    return text


def compose_section_file(body, prefix="", suffix="\n"):
    """把 BODY 区原文还原成带标记的章节文件（revert 用）。

    prefix/suffix 来自 body_changed 事件快照，用于还原原文件的标记前后内容
    （多数文件是空 prefix + 换行 suffix）；缺省时给出最常见的格式。
    """
    return prefix + "<!-- BODY:START -->" + body + "<!-- BODY:END -->" + suffix


def sha256_text(text):
    return hashlib.sha256((text or "").encode("utf-8")).hexdigest()


def blob_hash(content):
    """blob_hash = sha256(content_bytes)，UTF-8 无 BOM（v0.5 §1.1）。"""
    return sha256_text(content)


def tree_hash(entries):
    """tree_hash（v0.5 §1.2）：path:blob_hash + LF，按 UTF-8 字节序排序。

    兼容三种输入：[(path, hash)]、[{path, blob_hash}]、{path: hash}。
    空树返回 sha256(b"") 常量。
    """
    pairs = _entry_pairs(entries)
    lines = [f"{path}:{h}\n" for path, h in pairs]
    lines.sort(key=lambda s: s.encode("utf-8"))
    return hashlib.sha256("".join(lines).encode("utf-8")).hexdigest()


def _entry_pairs(entries):
    """把各种 entry 形态归一为 [(path, blob_hash)]。"""
    out = []
    if isinstance(entries, dict):
        items = entries.items()
    else:
        items = entries or []
    for item in items:
        if isinstance(item, dict):
            path = item.get("path")
            h = item.get("blob_hash") or item.get("hash")
        else:
            path, h = item[0], item[1]
        if path is None or h is None:
            continue
        out.append((str(path).replace("\\", "/").lstrip("./"), str(h)))
    return out


def make_commit_id(parent_id, th, author, at, kind, message):
    """commit_id（v0.5 §1.3）：c- + sha256(六字段 LF 连接)[:16]。"""
    raw = "\n".join([str(parent_id or ""), str(th), str(author), str(at),
                     str(kind), str(message or "")])
    return "c-" + hashlib.sha256(raw.encode("utf-8")).hexdigest()[:16]


# ---------------------------------------------------------------- schema
def ensure_schema(conn):
    """幂等创建版本层五表 + blobs（P1-B1）。

    解决「有当前态索引、没有 commit 链」的缺口；不触碰旧 snapshots 表
    （P1-B2），也不创建 merge_conflicts（v0.4 §6）。
    """
    conn.executescript("""
    -- P1-B1：内容寻址对象。按 v0.4 §7 只存不可重建内容：
    -- 章节 BODY、模板快照、materials 指纹。
    create table if not exists blobs(
      hash text primary key,
      kind text not null,
      content text not null,
      bytes integer);

    -- P1-B1/B4：提交图。commit_id 由 v0.5 §1.3 公式生成。
    create table if not exists commits(
      id text primary key,
      parent_id text,
      tree_hash text not null,
      author text not null,
      at text not null,
      kind text not null,
      message text,
      meta_json text);
    create index if not exists idx_commits_parent on commits(parent_id);
    create index if not exists idx_commits_at on commits(at);

    -- P1-B1/B3：全树快照。path 例：sections/3.1.md、template/形包模板.json。
    create table if not exists tree_entries(
      commit_id text not null,
      path text not null,
      blob_hash text not null,
      primary key(commit_id, path));
    create index if not exists idx_tree_entries_blob on tree_entries(blob_hash);

    -- P1-B4：引用。HEAD 指向最新 commit；approved 是可选发布 tag。
    create table if not exists refs(
      name text primary key,
      commit_id text not null,
      updated_at text not null);

    -- P2-C1：append-only 事件流。commit_id='' 表示「已发生、待下次 checkpoint 收编」；
    -- old_value_json/new_value_json 只对 value_changed/created/removed/state_changed
    -- 存变更前后值（v0.4 §7），供 diff/revert 使用；reverted_by 标记已被回滚。
    create table if not exists events(
      id integer primary key autoincrement,
      commit_id text not null default '',
      entity_type text not null,
      entity_id text not null,
      event text not null,
      old_hash text,
      new_hash text,
      section text,
      at text not null,
      note text,
      old_value_json text,
      new_value_json text,
      reverted_by text);
    create index if not exists idx_events_commit on events(commit_id);
    create index if not exists idx_events_entity on events(entity_type, entity_id);
    create index if not exists idx_events_pending on events(reverted_by);

    -- P4：门禁结果。checkpoint 在 commit 之后写，保证「事件→检查点→gate_results」。
    create table if not exists gate_results(
      id integer primary key autoincrement,
      commit_id text not null,
      gate_id text not null,
      level text not null,
      status text not null,
      payload_json text,
      at text not null);
    create index if not exists idx_gate_results_commit on gate_results(commit_id);
    """)
    # 旧库可能已有 events（例如手工建表）：补列，避免写入报列不存在。
    cols = {r[1] for r in conn.execute("PRAGMA table_info(events)")}
    for col, decl in (("old_value_json", "text"), ("new_value_json", "text"),
                      ("reverted_by", "text")):
        if col not in cols:
            conn.execute(f"alter table events add column {col} {decl}")


# ---------------------------------------------------------------- 树构建
def _section_dir(project):
    return _core.PROJECTS / str(project) / "teams" / "write"


def _insert_blob(conn, kind, content):
    """写入内容寻址 blob；同一 hash 复用（不重复存）。返回 blob_hash。"""
    h = blob_hash(content)
    conn.execute(
        "insert into blobs(hash,kind,content,bytes) values(?,?,?,?) "
        "on conflict(hash) do update set kind=excluded.kind, "
        "content=excluded.content, bytes=excluded.bytes",
        (h, kind, content, len((content or "").encode("utf-8"))))
    return h


def _template_blob():
    """模板快照：canonical JSON；解决「模板会变、历史 commit 需要冻结」。"""
    t = _core.tpl()
    return canonical_json(t)


def _material_fingerprints(conn, project=None):
    """materials 只存指纹（v0.4 §7）：sha256(batch_id + para_no + text)。

    不存材料全文；用于证明某次 commit 看到的是哪一版材料。
    读取失败不静默：写 probe-gate.log，并把错误写进指纹 JSON。
    """
    try:
        rows = list(conn.execute(
            "select id,batch_id,file,para_no,coalesce(text,'') from materials order by id"))
    except sqlite3.Error as exc:
        rec = log_failure(project, "version_store.materials", exc)
        return canonical_json({"error": f"{type(exc).__name__}: {exc}",
                               "logged": rec})
    items = []
    for mid, batch_id, file, para_no, text in rows:
        raw = f"{batch_id or ''}\n{para_no if para_no is not None else ''}\n{text or ''}"
        items.append({"id": mid, "batch_id": batch_id, "file": file,
                      "para_no": para_no,
                      "sha256": hashlib.sha256(raw.encode("utf-8")).hexdigest()})
    return canonical_json(items)


def build_tree(project, conn=None):
    """构建当前工作树：sections/*.md + 模板快照 + materials 指纹。

    返回 [{"path","blob_hash","kind","content"}]，并把内容写入 blobs。
    """
    own = conn is None
    conn = conn or _core._db(project)
    try:
        entries = []
        write_dir = _section_dir(project)
        if write_dir.exists():
            for p in sorted(write_dir.glob("*.md")):
                if p.name.startswith("."):
                    continue
                text = p.read_text(encoding="utf-8", errors="ignore")
                body = body_region(text)
                h = _insert_blob(conn, "section", body)
                entries.append({"path": f"sections/{p.stem}.md", "blob_hash": h,
                                "kind": "section", "content": body})
        tpl_content = _template_blob()
        th = _insert_blob(conn, "template", tpl_content)
        entries.append({"path": "template/形包模板.json", "blob_hash": th,
                        "kind": "template", "content": tpl_content})
        mat_content = _material_fingerprints(conn, project)
        mh = _insert_blob(conn, "materials", mat_content)
        entries.append({"path": "materials/fingerprints.json", "blob_hash": mh,
                        "kind": "materials", "content": mat_content})
        entries.sort(key=lambda x: x["path"].encode("utf-8"))
        if own:
            conn.commit()
        return entries
    except Exception:
        if own:
            conn.rollback()
        raise
    finally:
        if own:
            conn.close()


def _commit_tree_entries(conn, commit_id):
    rows = conn.execute(
        "select path, blob_hash from tree_entries where commit_id=? order by path",
        (commit_id,)).fetchall()
    return [{"path": r[0], "blob_hash": r[1]} for r in rows]


def diff_trees(old_entries, new_entries):
    """两棵树的路径差异；用于 revert 前判断工作树是否 dirty。"""
    old = {e["path"]: e["blob_hash"] for e in old_entries}
    new = {e["path"]: e["blob_hash"] for e in new_entries}
    paths = sorted(set(old) | set(new), key=lambda s: s.encode("utf-8"))
    out = []
    for path in paths:
        if old.get(path) == new.get(path):
            continue
        kind = ("added" if path not in old else
                "removed" if path not in new else "changed")
        out.append({"path": path, "kind": kind,
                    "old_hash": old.get(path), "new_hash": new.get(path)})
    return out


# ---------------------------------------------------------------- commit / checkpoint
def _commit_row(conn, commit_id):
    r = conn.execute(
        "select id,parent_id,tree_hash,author,at,kind,message,meta_json "
        "from commits where id=?", (commit_id,)).fetchone()
    if not r:
        return None
    return {"id": r[0], "parent_id": r[1], "tree_hash": r[2], "author": r[3],
            "at": r[4], "kind": r[5], "message": r[6], "meta": _json_or(r[7], {})}


def _json_or(text, default):
    try:
        return json.loads(text) if text else default
    except Exception as exc:  # noqa: BLE001 - 坏 JSON 可见但不阻断读取
        log_failure(None, "version_store.json", exc, detail=f"坏 JSON: {str(text)[:200]}")
        return default


def head_commit(conn):
    """读取 refs/HEAD 指向的 commit；返回 dict 或 None。"""
    r = conn.execute("select commit_id from refs where name='HEAD'").fetchone()
    if not r:
        return None
    return _commit_row(conn, r[0])


def snapshot_counts(conn, project):
    """检查点计数快照：供 revert 后做 file/DB 一致性核对（P1-B6）。

    只存计数与 body_sha 映射，不存 slots/facts/表格全量（v0.4 §7）。
    """
    errors = []

    def one(sql, args=()):
        try:
            return int(conn.execute(sql, args).fetchone()[0])
        except sqlite3.Error as exc:
            rec = log_failure(project, "version_store.snapshot_counts", exc,
                              detail=f"{sql}: {type(exc).__name__}: {exc}")
            errors.append({"sql": sql, "error": f"{type(exc).__name__}: {exc}",
                           "logged": rec})
            return None

    states = {}
    try:
        for state, n in conn.execute(
                "select state,count(*) from pid_ledger group by state"):
            states[state] = int(n)
    except sqlite3.Error as exc:
        rec = log_failure(project, "version_store.snapshot_counts.pid_states", exc)
        errors.append({"sql": "pid_ledger states",
                       "error": f"{type(exc).__name__}: {exc}",
                       "logged": rec})
    body = {}
    write_dir = _section_dir(project)
    if write_dir.exists():
        for p in sorted(write_dir.glob("*.md")):
            if p.name.startswith("."):
                continue
            body[p.stem] = _core._body_sha256_text(
                p.read_text(encoding="utf-8", errors="ignore"))
    return {
        "slots": one("select count(*) from slots"),
        "facts": one("select count(*) from facts"),
        "fact_locations": one("select count(*) from fact_locations"),
        "table_cell_locations": one("select count(*) from table_cell_locations"),
        "blanks": one("select count(*) from blanks"),
        "rev_tasks": one("select count(*) from rev_tasks"),
        "pid_ledger": one("select count(*) from pid_ledger"),
        "pid_ledger_states": states,
        "body_sha256": body,
        "errors": errors,
    }


def create_commit(project, conn, kind, message, author="system", meta=None,
                  parent_id=None):
    """写入一个 commit（不含 commit 后的 gate_results）。

    解决 P1-B4「初始 commit 与 HEAD」：commits/tree_entries/refs 同步写，
    refs/HEAD 永远指向最新 commit。
    """
    entries = build_tree(project, conn)
    th = tree_hash(entries)
    head = head_commit(conn)
    parent = parent_id if parent_id is not None else (head or {}).get("id")
    at = now_iso()
    cid = make_commit_id(parent, th, author, at, kind, message)
    # 同一秒、同一树、同一 message 的重复 checkpoint：加序号避免主键冲突。
    if conn.execute("select 1 from commits where id=?", (cid,)).fetchone():
        base = message
        n = 1
        while conn.execute("select 1 from commits where id=?", (cid,)).fetchone():
            n += 1
            message = f"{base} #{n}"
            cid = make_commit_id(parent, th, author, at, kind, message)
    meta = dict(meta or {})
    meta.setdefault("tree_entries", len(entries))
    conn.execute(
        "insert into commits(id,parent_id,tree_hash,author,at,kind,message,meta_json) "
        "values(?,?,?,?,?,?,?,?)",
        (cid, parent, th, author, at, kind, message,
         canonical_json(meta)))
    conn.executemany(
        "insert into tree_entries(commit_id,path,blob_hash) values(?,?,?)",
        [(cid, e["path"], e["blob_hash"]) for e in entries])
    conn.execute(
        "insert into refs(name,commit_id,updated_at) values('HEAD',?,?) "
        "on conflict(name) do update set commit_id=excluded.commit_id, "
        "updated_at=excluded.updated_at",
        (cid, at))
    return {"id": cid, "parent_id": parent, "tree_hash": th, "at": at,
            "kind": kind, "message": message, "author": author,
            "entries": entries, "meta": meta}


def _registry_gates():
    """读判据注册表；读不到时记录失败并返回空表（gate_results 仍会写 error）。"""
    try:
        import yaml
        p = _core.WS_ROOT / "形包" / "判据注册表.yaml"
        data = yaml.safe_load(p.read_text(encoding="utf-8")) or {}
        return {g.get("id"): g for g in (data.get("gates") or []) if g.get("id")}
    except Exception as exc:  # noqa: BLE001 - 写日志，由调用方写 error gate
        log_failure(None, "version_store.registry", exc)
        return {}


def _compute_gate_results(project, commit_id):
    """在 commit 之后计算项目级门禁结果（P4）。

    - A-PID-RECONCILE：四账是否自洽、悬空是否为 0；
    - A-EFFECTIVE-VERDICT：同口径判定的有效/过期数；
    - G-WORDCOUNT：按要求保持 advisory。
    单个判据异常不会静默：写日志并落一条 status='error' 的 gate_result。
    """
    reg = _registry_gates()
    out = []

    def add(gate_id, status, payload):
        g = reg.get(gate_id) or {}
        out.append({"gate_id": gate_id,
                    "level": g.get("level") or "advisory",
                    "status": status,
                    "payload": payload})

    # 1) 四账
    try:
        import _probe
        st = _probe._local_status(project)
        accounts = st.get("accounts") or {}
        counts = st.get("counts") or {}
        consistent = accounts.get("consistent") or {}
        ok = bool(consistent) and all(bool(v) for v in consistent.values()) \
            and int(counts.get("dangling", 0)) == 0
        add("A-PID-RECONCILE", "pass" if ok else "fail",
            {"counts": counts, "consistent": consistent,
             "equations": accounts.get("equations")})
    except Exception as exc:  # noqa: BLE001 - 写日志并落 error
        log_failure(project, "version_store.gate.A-PID-RECONCILE", exc)
        add("A-PID-RECONCILE", "error",
            {"error": f"{type(exc).__name__}: {exc}",
             "log": str(LOG_PATH)})

    # 2) 有效判定（同口径比较，V6-H2）
    # 一个节只有在「最新判定 PASS + 判定哈希匹配当前正文 + approved == body」
    # 时才算有效。旧实现只看 stale PASS，漏掉 FAIL/未审/批准过期，导致
    # 「已判 FAIL 且 approved≠body」仍报 pass。
    try:
        rep = approval_report(project)
        stale = rep.get("stale_verdict_sections") or []
        failed = rep.get("failed_sections") or []
        unaudited = rep.get("unaudited_sections") or []
        unapproved = [
            item for item in rep.get("unapproved_sections") or []
            if item.get("reason") in ("approval_stale", "never_approved")
        ]
        bad = stale + failed + unaudited + unapproved
        add("A-EFFECTIVE-VERDICT", "pass" if not bad else "fail",
            {"stale": len(stale), "failed": len(failed),
             "unaudited": len(unaudited), "unapproved": len(unapproved),
             "valid": len(rep.get("valid_verdict_sections") or []),
             "stale_sections": [x.get("section") for x in stale[:20]],
             "failed_sections": [x.get("section") for x in failed[:20]],
             "unaudited_sections": [x.get("section") for x in unaudited[:20]],
             "unapproved_sections": [x.get("section") for x in unapproved[:20]]})
    except Exception as exc:  # noqa: BLE001
        log_failure(project, "version_store.gate.A-EFFECTIVE-VERDICT", exc)
        add("A-EFFECTIVE-VERDICT", "error",
            {"error": f"{type(exc).__name__}: {exc}", "log": str(LOG_PATH)})

    # 3) 字数判据按 PRD v0.3 §7.2 先 advisory，只观察不阻断。
    add("G-WORDCOUNT", "advisory",
        {"note": "v0.3 §7.2：G-WORDCOUNT advisory 起步；缺料/法定补齐豁免"})
    return out


def _write_gate_results(project, conn, commit_id, rows):
    at = now_iso()
    for r in rows:
        conn.execute(
            "insert into gate_results(commit_id,gate_id,level,status,payload_json,at) "
            "values(?,?,?,?,?,?)",
            (commit_id, r["gate_id"], r["level"], r["status"],
             canonical_json(r.get("payload") or {}), at))
    conn.commit()
    return len(rows)


def checkpoint_version(project, message="checkpoint", author="system",
                       kind="checkpoint", meta=None):
    """版本层检查点：构建树 → 写 commit → 收编事件 → 写 gate_results。

    顺序固定为「事件（already pending）→ 检查点 → gate_results」，
    兑现 PRD v0.3 §6.2 与用户补充的验收顺序要求。
    """
    conn = _core._db(project)
    try:
        counts = snapshot_counts(conn, project)
        meta_all = dict(meta or {})
        meta_all.setdefault("counts", counts)
        commit = create_commit(project, conn, kind, message, author=author,
                               meta=meta_all)
        # 事件先于检查点发生，这里由检查点收编；已回滚事件不再收编。
        cur = conn.execute(
            "update events set commit_id=? where coalesce(commit_id,'')='' "
            "and reverted_by is null", (commit["id"],))
        absorbed = cur.rowcount
        conn.commit()
        # commit 落盘之后才跑 gate（顺序：事件 → 检查点 → gate_results）。
        gate_rows = _compute_gate_results(project, commit["id"])
        n = _write_gate_results(project, conn, commit["id"], gate_rows)
        return {"ok": True, "project": project, "commit_id": commit["id"],
                "parent_id": commit["parent_id"], "tree_hash": commit["tree_hash"],
                "kind": kind, "at": commit["at"], "message": message,
                "events_absorbed": int(absorbed), "gate_results": n,
                "gates": [{k: g[k] for k in ("gate_id", "level", "status")}
                          for g in gate_rows],
                "counts": counts}
    except Exception as exc:  # noqa: BLE001 - 检查点失败可见
        conn.rollback()
        rec = log_failure(project, "version_store.checkpoint", exc,
                          detail=traceback.format_exc(limit=6))
        return {"ok": False, "project": project,
                "error": f"{type(exc).__name__}: {exc}",
                "log": str(LOG_PATH), "logged": rec}
    finally:
        conn.close()


# ---------------------------------------------------------------- 事件
def emit_event(conn, entity_type, entity_id, event, old_hash=None, new_hash=None,
               section=None, note=None, old_value_json=None, new_value_json=None,
               at=None, commit_id=""):
    """写一条 append-only 事件（P2-C1）。

    幂等：同一待提交事件（commit_id=''）按 entity/event/hash/section 去重，
    避免 write_slot 与 record_write 对同一次值变化各写一条。
    返回 (event_id, inserted)。
    """
    at = at or now_iso()
    if commit_id is None:
        commit_id = ""
    existing = conn.execute(
        "select id from events where coalesce(commit_id,'')=? and entity_type=? "
        "and entity_id=? and event=? and coalesce(old_hash,'')=coalesce(?,'') "
        "and coalesce(new_hash,'')=coalesce(?,'') "
        "and coalesce(section,'')=coalesce(?,'') and reverted_by is null limit 1",
        (commit_id, entity_type, entity_id, event, old_hash, new_hash, section)
    ).fetchone()
    if existing:
        return existing[0], False
    cur = conn.execute(
        "insert into events(commit_id,entity_type,entity_id,event,old_hash,new_hash,"
        "section,at,note,old_value_json,new_value_json) "
        "values(?,?,?,?,?,?,?,?,?,?,?)",
        (commit_id, entity_type, entity_id, event, old_hash, new_hash, section,
         at, note, old_value_json, new_value_json))
    return cur.lastrowid, True


def pending_events(conn):
    rows = conn.execute(
        "select id,commit_id,entity_type,entity_id,event,old_hash,new_hash,section,"
        "at,note,old_value_json,new_value_json,reverted_by "
        "from events where coalesce(commit_id,'')='' and reverted_by is null "
        "order by id").fetchall()
    return [_event_dict(r) for r in rows]


def _event_dict(r):
    keys = ("id", "commit_id", "entity_type", "entity_id", "event", "old_hash",
            "new_hash", "section", "at", "note", "old_value_json",
            "new_value_json", "reverted_by")
    return dict(zip(keys, r))


def events_for_commit(conn, commit_id):
    rows = conn.execute(
        "select id,commit_id,entity_type,entity_id,event,old_hash,new_hash,section,"
        "at,note,old_value_json,new_value_json,reverted_by "
        "from events where commit_id=? and reverted_by is null order by id",
        (commit_id,)).fetchall()
    return [_event_dict(r) for r in rows]


# ---------------------------------------------------------------- 判定 / 批准
def _natural_key(s):
    return [int(x) if x.isdigit() else x
            for x in re.split(r"(\d+)", str(s))]


def _eval_status(row, current_body, current_file):
    """在同一 hash_scope 内比较判定哈希与当前正文（V6-H2）。

    - scope='file'      → file_sha256（缺列时用历史 body_sha256，64 位整文件哈希）
    - scope='body'      → body_sha256（16 位 BODY 区哈希）
    - scope='body+file' → 两者都必须一致
    绝不跨口径比较；未知 scope 视为 stale 并显式返回。
    """
    verdict = (row.get("verdict") or "").upper()
    if verdict != "PASS":
        return "fail" if verdict else "unaudited"
    scope = row.get("hash_scope")
    body_hash = row.get("body_sha256")
    file_hash = row.get("file_sha256")
    if not scope:
        # 历史行没有 scope：64 位按整文件解释，16 位按 BODY 解释。
        scope = "file" if len(str(body_hash or "")) == 64 else "body"
    if scope == "file":
        ev_hash = file_hash or body_hash
        return "valid" if ev_hash and ev_hash == current_file else "stale"
    if scope == "body":
        return "valid" if body_hash and body_hash == current_body else "stale"
    if scope == "body+file":
        ok = (body_hash == current_body
              and (not file_hash or file_hash == current_file))
        return "valid" if ok else "stale"
    return "stale"


def approval_report(project):
    """逐节批准/判定报告（P4-D1/D2，v0.5 §2）。

    返回：
      unapproved_sections   —— approved 不存在或 approved != 当前正文的节
      stale_verdict_sections—— 最新 PASS 判定哈希与当前正文不一致的节
      failed_sections       —— 最新判定为 FAIL 的节（旧实现漏记，导致门禁假通过）
      valid_verdict_sections—— 最新 PASS 判定仍有效的节
      legacy_approved_sections—— approved==body 但没有 audit_pass/owner_override 来源的节
      unaudited_sections    —— 没有判定的节
    """
    conn = _core._db(project)
    try:
        state_cols = {r[1] for r in conn.execute("PRAGMA table_info(section_state)")}
        has_source = "approval_source" in state_cols
        states = {}
        for r in conn.execute(
                "select section,body_sha256,approved_sha256,approved_at,reviewer"
                + (",approval_source" if has_source else ",NULL")
                + " from section_state"):
            states[r[0]] = {"body_sha256": r[1], "approved_sha256": r[2],
                            "approved_at": r[3], "reviewer": r[4],
                            "approval_source": r[5]}
        evals = {}
        eval_cols = {r[1] for r in conn.execute("PRAGMA table_info(evaluations)")}
        if eval_cols:
            sel = ("select id,section,verdict,body_sha256,at"
                   + (",file_sha256" if "file_sha256" in eval_cols else ",NULL")
                   + (",hash_scope" if "hash_scope" in eval_cols else ",NULL")
                   + (",commit_id" if "commit_id" in eval_cols else ",NULL")
                   + " from evaluations order by id")
            for r in conn.execute(sel):
                evals[r[1]] = {"id": r[0], "section": r[1], "verdict": r[2],
                               "body_sha256": r[3], "at": r[4],
                               "file_sha256": r[5], "hash_scope": r[6],
                               "commit_id": r[7]}
    finally:
        conn.close()

    write_dir = _section_dir(project)
    sections = sorted(states, key=_natural_key)
    if write_dir.exists():
        for p in write_dir.glob("*.md"):
            if p.stem not in states and not p.name.startswith("."):
                sections.append(p.stem)
                states.setdefault(p.stem, {"body_sha256": None,
                                           "approved_sha256": None,
                                           "approved_at": None, "reviewer": None,
                                           "approval_source": None})
    sections = sorted(set(sections), key=_natural_key)

    unapproved, stale, valid, legacy, unaudited, approved, failed = [], [], [], [], [], [], []
    for sec in sections:
        p = write_dir / f"{sec}.md"
        if not p.exists():
            unapproved.append({"section": sec, "reason": "no_body",
                               "approved_sha256": None, "body_sha256": None})
            continue
        text = p.read_text(encoding="utf-8", errors="ignore")
        current_body = _core._body_sha256_text(text)
        current_file = hashlib.sha256(text.encode("utf-8")).hexdigest()
        st = states.get(sec) or {}
        ev = evals.get(sec)
        status = _eval_status(ev, current_body, current_file) if ev else "unaudited"
        rec = {"section": sec, "body_sha256": current_body,
               "file_sha256": current_file,
               "approved_sha256": st.get("approved_sha256"),
               "approved_at": st.get("approved_at"),
               "reviewer": st.get("reviewer"),
               "approval_source": st.get("approval_source"),
               "evaluation_status": status}
        if ev:
            rec.update({"verdict": ev.get("verdict"),
                        "evaluation_id": ev.get("id"),
                        "evaluation_hash_scope": ev.get("hash_scope") or (
                            "file" if len(str(ev.get("body_sha256") or "")) == 64
                            else "body"),
                        "evaluation_body_sha256": ev.get("body_sha256"),
                        "evaluation_file_sha256": ev.get("file_sha256"),
                        "evaluation_at": ev.get("at"),
                        "evaluation_commit_id": ev.get("commit_id")})
        if status == "stale":
            stale.append(dict(rec, reason="verdict_hash_mismatch"))
        elif status == "fail":
            failed.append(dict(rec, reason="latest_verdict_fail"))
        elif status == "valid":
            valid.append(dict(rec))
        elif status == "unaudited":
            unaudited.append(dict(rec))
        # 批准状态
        approved_hash = st.get("approved_sha256")
        source = st.get("approval_source")
        if not approved_hash:
            unapproved.append(dict(rec, reason="never_approved"))
        elif approved_hash != current_body:
            unapproved.append(dict(rec, reason="approval_stale"))
        elif source in ("audit_pass", "owner_override"):
            approved.append(dict(rec))
        else:
            # v0.5 §2.3：approved==body 但没有判定绑定 → legacy approved。
            legacy.append(dict(rec, legacy_needs_review=True))
    return {
        "sections": sections,
        "unapproved_sections": unapproved,
        "stale_verdict_sections": stale,
        "failed_sections": failed,
        "valid_verdict_sections": valid,
        "legacy_approved_sections": legacy,
        "approved_sections": approved,
        "unaudited_sections": unaudited,
        "counts": {
            "sections": len(sections),
            "approved": len(approved),
            "legacy_approved": len(legacy),
            "unapproved": len(unapproved),
            "stale_verdict": len(stale),
            "failed": len(failed),
            "valid_verdict": len(valid),
            "unaudited": len(unaudited),
        },
    }


# ---------------------------------------------------------------- 摘要
def version_summary(project, include_dirty=False):
    """给 pid_status / can_deliver 的版本层摘要；失败写日志并返回 error 可见。"""
    try:
        conn = _core._db(project)
        try:
            head = head_commit(conn)
            n = int(conn.execute("select count(*) from commits").fetchone()[0])
            gates = []
            if head:
                for r in conn.execute(
                        "select gate_id,level,status,at from gate_results "
                        "where commit_id=? order by id desc limit 20",
                        (head["id"],)):
                    gates.append({"gate_id": r[0], "level": r[1],
                                  "status": r[2], "at": r[3]})
            out = {"ok": True, "project": project, "commits": n,
                   "head": head, "gate_results": gates}
            if include_dirty:
                work = build_tree(project, conn)
                dirty = diff_trees(_commit_tree_entries(conn, head["id"]), work) \
                    if head else [{"path": e["path"], "kind": "untracked"}
                                  for e in work]
                out["dirty_paths"] = dirty
                out["working_tree_hash"] = tree_hash(work)
            return out
        finally:
            conn.close()
    except Exception as exc:  # noqa: BLE001 - 探针失败必须可见
        rec = log_failure(project, "version_store.summary", exc)
        return {"ok": False, "project": project,
                "error": f"{type(exc).__name__}: {exc}",
                "log": str(LOG_PATH), "logged": rec}


# ---------------------------------------------------------------- revert
def _slot_payload(row):
    """把 slots 行转成 revert 可完整重建的 JSON 载荷。"""
    if not row:
        return None
    keys = ("section", "slot", "kind", "value", "unit", "formula", "derived_id",
            "cited", "rule_id", "reason", "gap_item", "gap_owner", "gap_stage",
            "scope", "trace", "status", "candidates", "fact_key", "derived_value")
    return {k: row.get(k) for k in keys}


def _get_blob(conn, h):
    r = conn.execute("select content from blobs where hash=?", (h,)).fetchone()
    return r[0] if r else None


def _write_section(project, section, body, prefix="", suffix="\n"):
    d = _section_dir(project)
    d.mkdir(parents=True, exist_ok=True)
    p = d / f"{section}.md"
    p.write_text(compose_section_file(body, prefix=prefix, suffix=suffix),
                 encoding="utf-8")
    return p


def _restore_slots_from_events(conn, evs):
    """按事件逆序恢复 slots；返回 (applied, errors)。

    - value_changed / state_changed：用 old_value_json 恢复值/状态；
    - created：删除该事件新增的槽位；
    - removed：按 old_value_json 重建槽位。
    引用事件（cited/uncited/body_changed）不直接改 slots，由正文回写覆盖。
    """
    applied, errors = 0, []
    for ev in sorted(evs, key=lambda x: x["id"], reverse=True):
        if ev.get("entity_type") != "pid":
            continue
        etype = ev.get("event")
        if etype in ("cited", "uncited", "body_changed"):
            continue
        pid = ev.get("entity_id")
        try:
            old = json.loads(ev.get("old_value_json") or "null")
            new = json.loads(ev.get("new_value_json") or "null")
        except Exception as exc:  # noqa: BLE001 - 坏事件必须可见
            errors.append({"event_id": ev.get("id"), "error": f"坏 JSON: {exc}"})
            continue
        if etype == "created":
            conn.execute("delete from slots where pid=?", (pid,))
            _restore_fact_rows(conn, pid, {})
            applied += 1
            continue
        if not isinstance(old, dict):
            errors.append({"event_id": ev.get("id"),
                           "error": f"{etype} 缺 old_value_json"})
            continue
        # 正文值变化事件（source='body'）只用于 history/diff，不直接改 slots；
        # 槽位恢复只认 source='slot'/'ledger'（或历史无 source 的事件）。
        if old.get("source") == "body":
            continue
        if etype == "removed":
            conn.execute("delete from slots where pid=?", (pid,))
            _insert_slot_payload(conn, pid, old)
            _restore_fact_rows(conn, pid, old)
            applied += 1
            continue
        if etype in ("value_changed", "state_changed"):
            cur = conn.execute("update slots set value=?,unit=?,formula=?,"
                               "derived_value=?,status=? where pid=?",
                               (old.get("value"), old.get("unit"),
                                old.get("formula"), old.get("derived_value"),
                                old.get("status"), pid))
            if cur.rowcount == 0:
                _insert_slot_payload(conn, pid, old)
            _restore_fact_rows(conn, pid, old)
            applied += 1
    return applied, errors


def _restore_fact_rows(conn, pid, data):
    """恢复 write_slot 删除的 facts/fact_locations 行（P1-B6 精确行数）。

    data 来自事件 old_value_json 的 _fact_locations/_fact 字段；没有该字段时
    只清空该 pid 行（created 事件），不猜造数据。
    """
    conn.execute("delete from fact_locations where pid=?", (pid,))
    for row in data.get("_fact_locations") or []:
        conn.execute(
            "insert into fact_locations(pid,chapter,section,para_idx,char_off,snippet) "
            "values(?,?,?,?,?,?)",
            (row.get("pid") or pid, row.get("chapter"), row.get("section"),
             row.get("para_idx"), row.get("char_off"), row.get("snippet")))
    conn.execute("delete from facts where pid=?", (pid,))
    fact = data.get("_fact")
    if isinstance(fact, dict):
        conn.execute(
            "insert into facts(section,pid,subject,value,unit) values(?,?,?,?,?)",
            (fact.get("section"), fact.get("pid") or pid,
             fact.get("subject"), fact.get("value"), fact.get("unit")))


def _insert_slot_payload(conn, pid, data):
    section = data.get("section")
    slot = data.get("slot")
    kind = data.get("kind")
    fact_key = data.get("fact_key")
    if fact_key is None and slot:
        try:
            fact_key = _core.normalize_fact_key(slot)
        except Exception as exc:  # noqa: BLE001 - 失败必须留痕，不静默丢事实身份
            log_failure(None, "version_store.fact_key", exc,
                        detail=f"slot={slot!r}")
            fact_key = None
    conn.execute(
        "insert into slots(section,slot,kind,value,unit,pid,formula,derived_id,"
        "cited,rule_id,reason,gap_item,gap_owner,gap_stage,scope,trace,status,"
        "candidates,fact_key,derived_value) "
        "values(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
        (section, slot, kind, data.get("value"), data.get("unit"), pid,
         data.get("formula"), data.get("derived_id"), data.get("cited"),
         data.get("rule_id"), data.get("reason"), data.get("gap_item"),
         data.get("gap_owner"), data.get("gap_stage"), data.get("scope"),
         data.get("trace"), data.get("status"), data.get("candidates"),
         fact_key, data.get("derived_value")))


def _restore_section_snapshot(conn, section, snap, body_sha):
    """按 body_changed 事件的 old_value_json 精确恢复本节派生行（P1-B6）。

    不依赖可变的索引重建算法：fact_locations/table_cell_locations/
    section_paragraphs/blanks 逐行回到改写前；section_state 保留旧批准字段，
    body_sha256 用恢复后文件重新计算，保证 file↔DB 一致。
    """
    if not isinstance(snap, dict):
        return False
    mapping = (
        ("fact_locations",
         ("pid", "chapter", "section", "para_idx", "char_off", "snippet")),
        ("table_cell_locations",
         ("section", "block_id", "row_uid", "col_idx", "pid", "value",
          "snippet", "row_sha256", "updated_at")),
        ("section_paragraphs",
         ("section", "para_idx", "anchor", "para_sha256", "owner",
          "human_owned", "updated_at")),
        ("blanks",
         ("gap_id", "chapter", "section", "para_no", "anchor", "need",
          "status", "value", "source", "raised_at", "closed_at", "blocking")),
    )
    for table, cols in mapping:
        conn.execute(f"delete from {table} where section=?", (section,))
        rows = snap.get("_" + table) or []
        if rows:
            conn.executemany(
                f"insert into {table}({','.join(cols)}) "
                f"values({','.join('?' * len(cols))})",
                [tuple(r.get(c) for c in cols) for r in rows])
    state = (snap.get("_section_state") or [None])[0]
    conn.execute("delete from section_state where section=?", (section,))
    if isinstance(state, dict):
        conn.execute(
            "insert into section_state(section,body_sha256,approved_sha256,"
            "last_actor,updated_at,approved_at,reviewer,approval_source) "
            "values(?,?,?,?,?,?,?,?)",
            (section, body_sha, state.get("approved_sha256"),
             state.get("last_actor"), state.get("updated_at"),
             state.get("approved_at"), state.get("reviewer"),
             state.get("approval_source")))
    else:
        conn.execute(
            "insert into section_state(section,body_sha256,approved_sha256,"
            "last_actor,updated_at) values(?,?,?,?,?)",
            (section, body_sha, None, "revert", now_iso()))
    return True


def _rebuild_section_state(conn, project, section, text):
    """revert 后重建 section_state / section_paragraphs（P1-B6）。"""
    body_sha = _core._body_sha256_text(text)
    now = now_iso()
    row = conn.execute("select 1 from section_state where section=?",
                       (section,)).fetchone()
    if row:
        conn.execute("update section_state set body_sha256=?,last_actor=?,updated_at=? "
                     "where section=?", (body_sha, "revert", now, section))
    else:
        conn.execute("insert into section_state(section,body_sha256,approved_sha256,"
                     "last_actor,updated_at,approved_at,reviewer) "
                     "values(?,?,?,?,?,?,?)",
                     (section, body_sha, None, "revert", now, None, None))
    paras = _core._body_paragraphs(text)
    conn.execute("delete from section_paragraphs where section=?", (section,))
    conn.executemany(
        "insert into section_paragraphs(section,para_idx,anchor,para_sha256,"
        "owner,human_owned,updated_at) values(?,?,?,?,?,?,?)",
        [(section, p["para_idx"], p["anchor"], p["para_sha256"],
          "revert", 0, now) for p in paras])
    return body_sha


def revert_last(project, author="owner", message="revert_last", force=False):
    """撤销最近一次变化（P1-B5/B6）。

    语义：
      1. 工作树有未提交变化 → 目标 = 当前 HEAD（回到最后一次检查点）；
      2. 工作树干净且有 parent → 目标 = HEAD 的 parent；
      3. 无 HEAD / 无 parent 且工作树干净 → 返回可见错误。
    恢复后写一个 kind='revert' 的 commit，并核对：
      - 新 HEAD.tree_hash == 目标 commit.tree_hash；
      - section_state.body_sha256 == 文件 BODY 哈希；
      - fact_locations / table_cell_locations / pid_ledger 计数 == 目标快照。
    """
    conn = _core._db(project)
    try:
        head = head_commit(conn)
        if not head:
            return {"ok": False, "error": "no_head_commit", "project": project,
                    "hint": "先运行 python3 gen/pid_probe.py checkpoint 建立初始 commit"}
        work = build_tree(project, conn)
        head_entries = _commit_tree_entries(conn, head["id"])
        dirty = diff_trees(head_entries, work)
        pending = pending_events(conn)
        # 未提交的正文变化或 DB 事件都算“工作区脏”：先撤销到 HEAD；
        # 两者都没有时才回退 HEAD → parent。
        if dirty or pending:
            mode = "working_to_head"
            target = head
            target_entries = head_entries
            undone = pending
        else:
            if not head.get("parent_id"):
                return {"ok": False, "error": "no_parent_commit",
                        "project": project, "head": head["id"],
                        "hint": "HEAD 没有父 commit；先用 checkpoint 产生两次提交"}
            target = _commit_row(conn, head["parent_id"])
            if not target:
                return {"ok": False, "error": "parent_commit_missing",
                        "project": project, "parent": head["parent_id"]}
            mode = "head_to_parent"
            target_entries = _commit_tree_entries(conn, target["id"])
            undone = events_for_commit(conn, head["id"])

        target_map = {e["path"]: e["blob_hash"] for e in target_entries}
        work_map = {e["path"]: e["blob_hash"] for e in work}
        # 取每个节最早一条 body_changed 事件的旧派生行快照（同一次撤销内多写时，
        # 最早的那份才是撤销前状态）。
        body_snapshots = {}
        for ev in sorted(undone, key=lambda x: x["id"]):
            if ev.get("entity_type") != "section" or ev.get("event") != "body_changed":
                continue
            sec = str(ev.get("section"))
            if sec in body_snapshots:
                continue
            try:
                snap = json.loads(ev.get("old_value_json") or "null")
            except (TypeError, ValueError) as exc:
                log_failure(project, "version_store.revert.snapshot", exc,
                            section=sec,
                            detail=f"body_changed 事件 {ev.get('id')} 快照损坏，"
                                   f"退回索引重建: {exc}")
                snap = None
            if isinstance(snap, dict):
                body_snapshots[sec] = snap
        affected, backups = set(), {}
        # 1) 回写章节文件（先备份，失败可整体还原）
        for path in sorted(set(target_map) | set(work_map),
                           key=lambda s: s.encode("utf-8")):
            if not path.startswith("sections/") or target_map.get(path) == work_map.get(path):
                continue
            sec = path[len("sections/"):-len(".md")]
            fp = _section_dir(project) / f"{sec}.md"
            if fp.exists():
                backups[fp] = fp.read_text(encoding="utf-8", errors="ignore")
            if path in target_map:
                body = _get_blob(conn, target_map[path])
                if body is None:
                    raise ValueError(f"blob 缺失：{path} -> {target_map[path]}")
                snap = body_snapshots.get(sec) or {}
                _write_section(project, sec, body,
                               prefix=snap.get("_file_prefix", ""),
                               suffix=snap.get("_file_suffix", "\n"))
            else:
                # 目标树没有该节：删除工作文件（只在副本/回滚语义下发生）。
                if fp.exists():
                    fp.unlink()
            affected.add(sec)
        # 2) 恢复受影响节的派生行：有 body_changed 快照就精确逐行恢复，
        #    否则退回重建（兼容旧事件）。仅值变化的节不重建 section_state，
        #    避免误清 human_owned 标记。
        restored_exact = set()
        for sec in sorted(affected, key=_natural_key):
            fp = _section_dir(project) / f"{sec}.md"
            text = fp.read_text(encoding="utf-8", errors="ignore") if fp.exists() else ""
            body_sha = _core._body_sha256_text(text)
            if sec in body_snapshots and _restore_section_snapshot(
                    conn, sec, body_snapshots[sec], body_sha):
                restored_exact.add(sec)
            else:
                _rebuild_section_state(conn, project, sec, text)
        # 3) 反向应用事件，恢复 slots 及事件里保存的原始 fact 行。
        #    放在正文快照之后：若同一次提交里先 write_slot 再改正文，
        #    body_changed 快照可能已包含写后的 fact 行，槽位事件必须最后覆盖。
        applied, ev_errors = _restore_slots_from_events(conn, undone)
        conn.commit()
    except Exception as exc:  # noqa: BLE001 - 回滚失败必须可见
        conn.rollback()
        rec = log_failure(project, "version_store.revert_last", exc,
                          detail=traceback.format_exc(limit=8))
        return {"ok": False, "project": project,
                "error": f"{type(exc).__name__}: {exc}",
                "log": str(LOG_PATH), "logged": rec}
    finally:
        conn.close()

    # 4) 仅对「没有精确快照」的正文变更节退回重建索引；精确快照已把
    #    fact_locations/table_cell_locations 行恢复，不再重建（重建算法漂移
    #    会改变行数，反而破坏 P1-B6）。pid_ledger 最后统一由 record_write 更新。
    event_sections = {str(ev.get("section")) for ev in undone
                      if ev.get("entity_type") == "pid" and ev.get("section")}
    affected_index = set(affected) - restored_exact
    refresh, refresh_errors = {}, []
    for sec in sorted(affected_index, key=_natural_key):
        r = _core.post_write_refresh(project, sec)
        refresh[sec] = {"ok": r.get("ok"), "rows": r.get("rows"),
                        "error": r.get("error")}
        if not r.get("ok"):
            refresh_errors.append({"section": sec, "error": r.get("error"),
                                   "log": r.get("log")})
    try:
        ledger = _core._pid_probe_module().record_write(project)
    except Exception as exc:  # noqa: BLE001
        rec = log_failure(project, "version_store.revert.ledger", exc)
        ledger = {"ok": False, "error": f"{type(exc).__name__}: {exc}",
                  "logged": rec}
        refresh_errors.append({"section": None, "error": ledger["error"]})

    # 5) 写 revert commit：tree 应等于目标 commit，parent 仍指向被撤销的 HEAD。
    meta = {"mode": mode, "reverted_commit": head["id"],
            "target_commit": target["id"],
            "target_counts": target.get("meta", {}).get("counts"),
            "events_reverted": len(undone), "slots_restored": applied,
            "event_sections": sorted(event_sections, key=_natural_key),
            "event_errors": ev_errors}
    ids = [e["id"] for e in undone]
    # working_to_head 模式下被撤销事件 commit_id=''，必须先打标记，避免被
    # revert commit 的 checkpoint 误收编；成功后再改成真正的 revert commit id。
    if mode == "working_to_head" and ids:
        try:
            cmark = _core._db(project)
            try:
                cmark.executemany(
                    "update events set reverted_by='__pending_revert__' where id=?",
                    [(i,) for i in ids])
                cmark.commit()
            finally:
                cmark.close()
        except Exception as exc:  # noqa: BLE001 - 标记失败必须可见
            rec = log_failure(project, "version_store.revert.premark", exc)
            return {"ok": False, "project": project, "mode": mode,
                    "error": f"revert_premark_failed: {type(exc).__name__}: {exc}",
                    "logged": rec}
    cp = checkpoint_version(project, message=message, author=author,
                            kind="revert", meta=meta)
    if not cp.get("ok"):
        # 检查点失败：清掉临时标记，保持事件仍可被下次检查点/回滚处理。
        try:
            cun = _core._db(project)
            try:
                cun.execute("update events set reverted_by=null "
                            "where reverted_by='__pending_revert__'")
                cun.commit()
            finally:
                cun.close()
        except Exception as exc:  # noqa: BLE001
            log_failure(project, "version_store.revert.premark_reset", exc)
        return {"ok": False, "project": project, "mode": mode,
                "error": "revert_commit_failed", "checkpoint": cp}
    revert_cid = cp["commit_id"]
    # 6) 标记被撤销事件（含工作区未提交事件），避免被后续 checkpoint 误收编。
    try:
        conn = _core._db(project)
        try:
            if ids:
                conn.executemany("update events set reverted_by=? where id=?",
                                 [(revert_cid, i) for i in ids])
            conn.execute("update events set reverted_by=? "
                         "where reverted_by='__pending_revert__'", (revert_cid,))
            conn.commit()
        finally:
            conn.close()
    except Exception as exc:  # noqa: BLE001
        rec = log_failure(project, "version_store.revert.mark", exc)

    # 7) 一致性核对
    checks = _verify_revert(project, target, revert_cid)
    if refresh_errors:
        checks["errors"].extend(refresh_errors)
    if ev_errors:
        checks["errors"].extend([{"event_error": e} for e in ev_errors])
    ok = bool(checks.get("tree_hash_ok")) and not checks.get("mismatches") \
        and not checks.get("errors")
    return {"ok": ok, "project": project, "mode": mode,
            "target_commit": target["id"], "revert_commit": revert_cid,
            "tree_hash": checks.get("tree_hash"),
            "target_tree_hash": target["tree_hash"],
            "events_reverted": len(undone), "slots_restored": applied,
            "event_errors": ev_errors,
            "refresh": refresh, "ledger": ledger, "checks": checks,
            "gate_results": cp.get("gates")}


def _verify_revert(project, target, revert_cid):
    """revert 后的 file↔DB 一致性核对（P1-B6）。返回可读的 checks 明细。"""
    conn = _core._db(project)
    try:
        new_head = _commit_row(conn, revert_cid)
        new_entries = _commit_tree_entries(conn, revert_cid)
        th = tree_hash(new_entries)
        target_counts = (target.get("meta") or {}).get("counts") or {}
        now_counts = snapshot_counts(conn, project)
        mismatches, informational = [], []
        # PRD v0.5 §4.1 的硬性一致性项 + 槽位/事实行数；blanks/rev_tasks 会因
        # 重建索引产生合理副作用，只作信息项，不判失败。
        for key in ("fact_locations", "table_cell_locations", "slots", "facts",
                    "pid_ledger"):
            want = target_counts.get(key)
            if want is None:
                continue
            have = now_counts.get(key)
            if want != have:
                mismatches.append({"count": key, "target": want, "now": have})
        for key in ("blanks", "rev_tasks"):
            want = target_counts.get(key)
            if want is not None and want != now_counts.get(key):
                informational.append({"count": key, "target": want,
                                      "now": now_counts.get(key),
                                      "note": "重建索引可能新增 REVIEW 任务，不纳入 P1-B6 硬判"})
        want_states = target_counts.get("pid_ledger_states") or {}
        have_states = now_counts.get("pid_ledger_states") or {}
        if want_states and dict(want_states) != dict(have_states):
            mismatches.append({"count": "pid_ledger_states",
                               "target": want_states, "now": have_states})
        body_bad = []
        for sec, want in (target_counts.get("body_sha256") or {}).items():
            now = _core._body_sha256(project, sec)
            if now != want:
                body_bad.append({"section": sec, "target": want, "now": now})
        return {"tree_hash": th, "target_tree_hash": target.get("tree_hash"),
                "tree_hash_ok": th == target.get("tree_hash"),
                "commit": new_head, "counts": now_counts,
                "mismatches": mismatches, "informational": informational,
                "body_sha_mismatches": body_bad,
                "errors": []}
    except Exception as exc:  # noqa: BLE001
        rec = log_failure(project, "version_store.revert.verify", exc)
        return {"tree_hash": None, "target_tree_hash": target.get("tree_hash"),
                "tree_hash_ok": False, "mismatches": [],
                "errors": [{"error": f"{type(exc).__name__}: {exc}",
                            "logged": rec}]}
    finally:
        conn.close()
