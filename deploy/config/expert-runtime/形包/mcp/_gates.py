#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""判据实现（供 submit_draft 挂载）。每条返回 (blocked: bool, payload: dict)。"""
import datetime
import hashlib
import json
import os
import pathlib
import re

_NUM_UNIT = re.compile(r"\d+(?:\.\d+)?\s*(?:万元|亿元|平方米|㎡|人|个|班|台|套|%|米|吨|间|层|个月)")
_INTERNAL = re.compile(r"\b(GAP-\d|S-\d+\.\d+-\d+|W-(?:GAP-)?\d+\.\d+-\d+|B-\d+\.\d+-T\d|AP-\d+\.\d+-\d+|C-\d+\.\d+-\d+)\b")

def check_body_markers(text, ctx=None):
    ok = ("<!-- BODY:START -->" in (text or "")) and ("<!-- BODY:END -->" in (text or ""))
    return (not ok), {"missing": "BODY:START/END" if not ok else None}

def check_internal_ids(text, ctx=None):
    hits = _INTERNAL.findall(text or "")
    return bool(hits), {"hits": hits[:10], "count": len(hits)}

def check_pid_exists(text, ctx=None):
    known = (ctx or {}).get("known_pids") or set()
    pids = set(re.findall(r"〔(P-[0-9a-f]+)〕", text or ""))
    miss = [p for p in pids if p not in known]
    return bool(miss), {"missing_pids": miss[:10], "count": len(miss)}

def check_unsourced(text, ctx=None):
    fn = (ctx or {}).get("scan_unsourced")
    if not fn:
        return False, {}
    items = fn()
    return bool(items), {"items": items[:10], "count": len(items)}

def check_blank_sync(text, ctx=None):
    marks = len(re.findall(r"〔待补", text or ""))
    reg = (ctx or {}).get("blank_count")
    if reg is None:
        return False, {}
    return (marks != reg), {"marks": marks, "registered": reg}


def check_table_indexed(text, ctx=None):
    """有 markdown 表行但索引为空 → 提示重建（advisory）。"""
    import re as _re
    rows = [l for l in (text or "").splitlines()
            if l.strip().startswith("|") and not _re.match(r"^\|[\s\-:|]+\|$", l.strip())]
    idx = (ctx or {}).get("table_cell_count")
    if rows and idx is not None and idx == 0:
        return True, {"table_rows": len(rows), "indexed_cells": 0}
    return False, {}


def check_l2_preflight(text, ctx=None):
    """submit 前必须调用 section_status，且提交正文与状态调用时的文件正文一致。"""
    ctx = ctx or {}
    pre = ctx.get("preflight")
    submitted = ctx.get("submitted_sha256")
    if not pre:
        return True, {"reason": "missing_section_status",
                      "hint": "先调用 section_status(project, section)，再 submit_draft"}
    if pre.get("body_sha256") != submitted:
        return True, {"reason": "body_changed_since_section_status",
                      "expected": pre.get("body_sha256"), "actual": submitted,
                      "hint": "正文在 section_status 后变了；重新调用 section_status 再交稿"}
    checked = pre.get("checked_at")
    try:
        age = (datetime.datetime.now() - datetime.datetime.fromisoformat(checked)).total_seconds()
        if age > 3600:
            return True, {"reason": "stale_section_status", "age_sec": int(age),
                          "hint": "section_status 超过 1 小时；重新查看后再交稿"}
    except Exception as exc:            # noqa: BLE001 - 不得静默：写日志并 fail-closed
        import _probe as _pr
        project, section, _why = _probe_ctx(ctx)
        _pr.log_gate_failure("G-L2-PREFLIGHT", project, section, "error",
                             f"checked_at 非法 {checked!r}: "
                             f"{type(exc).__name__}: {exc}")
        return True, {"reason": "preflight_time_invalid",
                      "checked_at": checked,
                      "hint": "section_status 时间戳非法；重新调用 section_status 再交稿"}
    return False, {}


# ---------- PID 探针判据（2026-12-04，第 2 路） ----------
def _probe_ctx(ctx=None):
    """取 submit 的 project/section。

    _core._run_submit_gates(project, section, text) 调判据时只传 (text, ctx)，
    ctx 目前不含 project/section；这里先认 ctx，再向上找 _run_submit_gates 栈帧。
    不改 _core.py 的前提下，这是唯一稳定来源。
    """
    ctx = ctx or {}
    if ctx.get("project") and ctx.get("section"):
        return str(ctx["project"]), str(ctx["section"]), None
    try:
        import inspect
        frame = inspect.currentframe()
        while frame is not None:
            loc = frame.f_locals
            if (loc.get("project") and loc.get("section") and "text" in loc):
                return str(loc["project"]), str(loc["section"]), None
            frame = frame.f_back
        return None, None, "project/section 不在 submit 调用栈"
    except Exception as exc:            # noqa: BLE001 - 由调用方写日志
        return None, None, f"{type(exc).__name__}: {exc}"


def _consult_age_seconds(at):
    stamp = datetime.datetime.fromisoformat(str(at))
    now = (datetime.datetime.now(stamp.tzinfo) if stamp.tzinfo
           else datetime.datetime.now())
    return (now - stamp).total_seconds()


def check_probe_consult(text, ctx=None):
    """G-PROBE-CONSULT（blocker）：交稿前 1 小时内必须调用过 pid_status(project, section)。

    咨询记录由 MCP 工具 pid_status 成功返回时写入 probe_consults。
    任何检查失败都写 probe_gate_failures / 评估/probe-gate.log，并在 pid_status 可见；
    检查本身失败时 fail-closed（拦截），不允许静默放行。
    """
    import _probe

    project, section, why = _probe_ctx(ctx)
    if not project or not section:
        _probe.log_gate_failure("G-PROBE-CONSULT", project, section, "error",
                                f"无法解析提交上下文: {why}")
        return True, {"reason": "probe_context_missing",
                      "detail": why,
                      "hint": "无法确认 pid_status 咨询记录，按 fail-closed 拦截"}
    try:
        consulted_at = _probe.last_consult(project, "pid_status", section)
    except Exception as exc:            # noqa: BLE001 - 写日志后拦截
        _probe.log_gate_failure("G-PROBE-CONSULT", project, section, "error",
                                f"读取 probe_consults 失败: {type(exc).__name__}: {exc}")
        return True, {"reason": "probe_check_error",
                      "error": f"{type(exc).__name__}: {exc}",
                      "hint": "检查器故障按 fail-closed 拦截；修复后重查 pid_status"}
    if not consulted_at:
        return True, {"reason": "missing_pid_status_consult",
                      "project": project, "section": section,
                      "hint": "交稿前 1 小时内先调用 pid_status(project, section)，"
                              "看本节 missing/orphan/dangling 后再交稿"}
    try:
        age = _consult_age_seconds(consulted_at)
    except Exception as exc:            # noqa: BLE001
        _probe.log_gate_failure("G-PROBE-CONSULT", project, section, "error",
                                f"咨询时间格式非法 {consulted_at!r}: {type(exc).__name__}: {exc}")
        return True, {"reason": "probe_consult_time_invalid",
                      "consulted_at": consulted_at}
    if age > 3600:
        return True, {"reason": "stale_pid_status_consult",
                      "consulted_at": consulted_at, "age_sec": int(age),
                      "hint": "pid_status 已超过 1 小时；重新调用 pid_status 后再交稿"}
    return False, {"consulted_at": consulted_at, "age_sec": int(age)}


def check_probe_checkpoint(text, ctx=None):
    """G-PROBE-CHECKPOINT（advisory）：本节自上次 checkpoint 以来有 value_changed 事件
    却未打检查点时提示。advisory 不阻断 submit，结果写入 probe_gate_failures，
    在 pid_status.gate_failures 中可见。"""
    import _probe

    project, section, why = _probe_ctx(ctx)
    if not project or not section:
        _probe.log_gate_failure("G-PROBE-CHECKPOINT", project, section, "error",
                                f"无法解析提交上下文: {why}")
        return False, {"reason": "probe_context_missing", "detail": why}
    try:
        info = _probe.uncheckpointed_value_changes(project, section)
    except Exception as exc:            # noqa: BLE001 - 写日志，不抛给 submit
        _probe.log_gate_failure("G-PROBE-CHECKPOINT", project, section, "error",
                                f"检查值变更失败: {type(exc).__name__}: {exc}")
        return False, {"reason": "probe_check_error",
                       "error": f"{type(exc).__name__}: {exc}"}
    if not info.get("available", True):
        return False, {"reason": "probe_ledger_unavailable", **info}
    if info.get("count", 0) > 0:
        payload = {"reason": "uncheckpointed_value_changes",
                   "section": section, **info,
                   "hint": "本节有未打检查点的值变更；pid_checkpoint 后再交稿"}
        _probe.log_gate_failure("G-PROBE-CHECKPOINT", project, section,
                                "advisory", str(payload))
        return True, payload
    return False, info


def check_wordcount(text, ctx=None):
    """字数判据：目标 = 案例对应节字数；区间 90%–110%。
    >110% → blocker（写作超长，需压缩或给出超长依据）
    <90% 且 待补少（<3 处）→ blocker（材料在却写薄）
    <90% 且 待补≥3 → 不拦（缺料，记合理不足）
    """
    import re as _re
    ctx = ctx or {}
    target = ctx.get("word_target")
    if not target:
        return False, {}
    body = _re.sub(r"〔[^〕]*〕", "", text or "")
    keep = [l for l in body.splitlines()
            if l.strip() and not l.lstrip().startswith(("#", "|", "<!--"))]
    mine = len(_re.sub(r"\s", "", "".join(keep)))
    ratio = mine / target
    blanks = len(_re.findall(r"〔待补", text or ""))
    if 0.9 <= ratio <= 1.1:
        return False, {"ratio": round(ratio, 3)}
    if ratio > 1.1:
        return True, {"reason": "over_length", "ratio": round(ratio, 3), "mine": mine, "target": target,
                      "hint": "压回 110% 以内；若因法定项必须超长，写明依据并申请改判"}
    if blanks < 3:
        return True, {"reason": "under_length_no_gap", "ratio": round(ratio, 3), "mine": mine,
                      "target": target, "blanks": blanks,
                      "hint": "材料并不缺但写得薄：补齐；若确无材料，登记〔待补〕后再交稿"}
    return False, {"ratio": round(ratio, 3), "note": "缺料导致的合理不足"}


# ---------- 论证产物判据（2026-12-05，P3，先 advisory） ----------
# 设计约束：
#   - 只在项目显式创建 _argument/ 或 _readiness/ 时启用；旧项目没有这些目录
#     → 返回 skipped，不改变既有 submit_draft 行为。
#   - 注册表 level=advisory 时不阻断交稿；未来升 blocker 只改注册表级别。
#   - 判据自身不抛异常：检查故障返回 blocked=True + gate_error，由
#     _run_submit_gates 的 level 规则决定是否阻断（advisory 不阻断）。
_BRIEF_CLAIM_TYPES = {"necessity", "demand", "site", "scheme", "financial",
                      "risk", "impact", "conclusion", "description"}
_CLAIM_STATUSES = {"supported", "partial", "gap", "conflict", "not_applicable"}
_LEGAL_STATUSES = {"covered", "gap", "not_applicable"}
_HEX16 = re.compile(r"^[0-9a-f]{16}$")
_BODY_RE = re.compile(r"<!--\s*BODY:START\s*-->(.*?)<!--\s*BODY:END\s*-->", re.S)
_READINESS_IDS = ["R-ARG", "R-LEGAL", "R-EVIDENCE", "R-PID",
                  "R-TABLE", "R-CONFLICT", "R-GAP", "R-DELIVERY"]


def _arg_err(code, message, where=""):
    return {"code": code, "message": message, "where": where}


def _arg_project_path(ctx=None):
    """Resolve submit ctx["project"] to a project directory without touching live."""
    ctx = ctx or {}
    direct = ctx.get("project_path")
    if direct:
        return pathlib.Path(str(direct))
    name = str(ctx.get("project") or "").strip()
    if not name:
        return None
    p = pathlib.Path(name)
    if p.is_absolute():
        return p
    env = os.environ.get("SHAPE_PKG_PROJECTS")
    root = (pathlib.Path(env) if env else
            pathlib.Path(__file__).resolve().parent.parent.parent / "可研项目")
    return root / name


def _arg_safe_component(value):
    s = str(value or "").strip()
    if not s or s in {".", ".."} or "/" in s or "\\" in s:
        return None
    return s


def _arg_gate_ctx(ctx, dirname):
    """(project, section, stop) — stop is a ready (blocked, payload) when skip/fail."""
    project = _arg_project_path(ctx)
    section = _arg_safe_component((ctx or {}).get("section"))
    if project is None or section is None:
        return None, None, (True, {
            "reason": "gate_context_missing",
            "hint": "缺少 project/section，无法定位论证产物；按 fail-closed 记录",
        })
    d = project / dirname
    if not d.is_dir():
        return project, section, (False, {
            "skipped": True,
            "reason": dirname + "_not_enabled",
            "hint": "项目未创建 " + dirname + "/，本判据跳过（兼容旧项目）",
        })
    return project, section, None


def _arg_read_json(path):
    return json.loads(path.read_text(encoding="utf-8"))


def _arg_body_text(project, section):
    p = project / "teams" / "write" / (section + ".md")
    return p.read_text(encoding="utf-8") if p.exists() else None


def _arg_body_sha16(text):
    m = _BODY_RE.search(text or "")
    body = (m.group(1) if m else text or "").strip("\n")
    return hashlib.sha256(body.encode("utf-8")).hexdigest()[:16]


def _brief_errors(data):
    """Mirror writing-core/scripts/argument_check.py::brief (structure only)."""
    e = []
    if not isinstance(data, dict):
        return [_arg_err("E_SCHEMA", "brief must be object")]
    required = ["schema_version", "project", "chapter", "section",
                "decision_question", "review_authority", "required_legal_items",
                "claims", "prohibited_conclusions", "acceptance_criteria",
                "created_at", "created_by"]
    for k in required:
        if k not in data or data.get(k) in (None, "", [], {}):
            e.append(_arg_err("E_FIELD_MISSING", "missing " + k, k))
    claims = data.get("claims") or []
    if not isinstance(claims, list) or not claims:
        e.append(_arg_err("E_SCHEMA", "claims must be a non-empty array", "claims"))
        claims = []
    ids = set()
    for i, c in enumerate(claims):
        w = "claims[%d]" % i
        if not isinstance(c, dict):
            e.append(_arg_err("E_SCHEMA", "claim must be object", w)); continue
        cid = str(c.get("claim_id") or "").strip()
        if not cid:
            e.append(_arg_err("E_FIELD_MISSING", "claim_id missing", w))
        elif cid in ids:
            e.append(_arg_err("E_SCHEMA", "duplicate claim_id " + cid, w))
        else:
            ids.add(cid)
        if not str(c.get("claim") or "").strip():
            e.append(_arg_err("E_FIELD_MISSING", "claim missing", w))
        if c.get("claim_type") not in _BRIEF_CLAIM_TYPES:
            e.append(_arg_err("E_SCHEMA", "invalid claim_type %s" % c.get("claim_type"), w))
        status = c.get("status")
        if status not in _CLAIM_STATUSES:
            e.append(_arg_err("E_SCHEMA", "invalid status %s" % status, w))
        evidence = c.get("evidence") or []
        warrant = c.get("warrant") or {}
        if status in {"supported", "partial", "conflict"} and not evidence:
            e.append(_arg_err("E_EVIDENCE_MISSING", "evidence required", w))
        if status in {"supported", "partial"}:
            if not isinstance(warrant, dict) or not str(warrant.get("statement") or "").strip():
                e.append(_arg_err("E_WARRANT_MISSING", "warrant.statement required", w))
            if not isinstance(warrant, dict) or not str(warrant.get("source") or "").strip():
                e.append(_arg_err("E_WARRANT_MISSING", "warrant.source required", w))
        if status == "conflict" and not (c.get("conflicts") or []):
            e.append(_arg_err("E_CONFLICT_MISSING", "conflicts required for status=conflict", w))
        if not str(c.get("allowed_conclusion") or "").strip():
            e.append(_arg_err("E_FIELD_MISSING", "allowed_conclusion missing", w))
        if status == "partial" and not str(c.get("qualifier") or "").strip():
            e.append(_arg_err("E_FIELD_MISSING", "partial claim needs qualifier", w))
    legal = data.get("required_legal_items") or []
    if not legal:
        e.append(_arg_err("E_FIELD_MISSING", "required_legal_items empty", "required_legal_items"))
    for i, x in enumerate(legal):
        w = "required_legal_items[%d]" % i
        if not isinstance(x, dict):
            e.append(_arg_err("E_SCHEMA", "legal item must be object", w)); continue
        if not str(x.get("item") or "").strip():
            e.append(_arg_err("E_FIELD_MISSING", "legal item missing", w))
        if not str(x.get("source") or "").strip():
            e.append(_arg_err("E_LEGAL_SOURCE", "legal item source missing", w))
        st = x.get("status")
        if st not in _LEGAL_STATUSES:
            e.append(_arg_err("E_SCHEMA", "invalid legal status %s" % st, w))
        mapped = x.get("mapped_claim_ids") or []
        if st == "covered" and not mapped:
            e.append(_arg_err("E_LEGAL_UNMAPPED", "covered legal item has no mapped claim", w))
        for cid in mapped:
            if cid not in ids:
                e.append(_arg_err("E_LEGAL_UNMAPPED", "mapped claim %s not found" % cid, w))
    if not data.get("prohibited_conclusions"):
        e.append(_arg_err("E_FIELD_MISSING", "prohibited_conclusions empty",
                          "prohibited_conclusions"))
    raw = json.dumps(data, ensure_ascii=False)
    if "/Users/apple" in raw:
        e.append(_arg_err("E_HARDCODED_PATH", "absolute user path in argument brief"))
    return e


def _claim_mapping_errors(data):
    """Mirror the claims[] half of argument_check.py::revision."""
    e = []
    if not isinstance(data, dict):
        return [_arg_err("E_SCHEMA", "revision must be object")]
    claims = data.get("claims")
    if not isinstance(claims, list) or not claims:
        return [_arg_err("E_CLAIM_MISSING", "claims mapping required", "claims")]
    seen = set()
    for i, c in enumerate(claims):
        w = "claims[%d]" % i
        if not isinstance(c, dict):
            e.append(_arg_err("E_SCHEMA", "claim mapping must be object", w)); continue
        cid = str(c.get("claim_id") or "").strip()
        if not cid:
            e.append(_arg_err("E_FIELD_MISSING", "claim_id missing", w))
        elif cid in seen:
            e.append(_arg_err("E_SCHEMA", "duplicate claim_id " + cid, w))
        else:
            seen.add(cid)
        st = c.get("status")
        if st not in _CLAIM_STATUSES:
            e.append(_arg_err("E_SCHEMA", "invalid claim status %s" % st, w))
        anchors = c.get("paragraph_anchors")
        if anchors is None:
            anchors = []
        if not isinstance(anchors, list):
            e.append(_arg_err("E_SCHEMA", "paragraph_anchors must be an array", w))
            anchors = []
        if st in {"supported", "partial"} and not anchors:
            e.append(_arg_err("E_CLAIM_UNMAPPED",
                              "supported/partial claim needs paragraph_anchors", w))
        for a in anchors:
            if isinstance(a, bool) or not isinstance(a, (int, str)):
                e.append(_arg_err("E_SCHEMA", "paragraph_anchor must be int/string", w))
            elif isinstance(a, str) and not a.strip():
                e.append(_arg_err("E_SCHEMA", "paragraph_anchor must not be empty", w))
    return e


def _revision_errors(data, body_text):
    """Mirror writing-core/scripts/argument_check.py::revision."""
    e = []
    if not isinstance(data, dict):
        return [_arg_err("E_SCHEMA", "revision must be object")]
    required = ["schema_version", "project", "section", "before_sha256",
                "after_sha256", "p_id_before", "p_id_after", "p_id_set_equal",
                "legal_items_before", "legal_items_after", "legal_coverage_preserved",
                "human_owned_conflicts", "submit_draft_ok", "section_status_after",
                "verdict", "claims"]
    for k in required:
        if k not in data:
            e.append(_arg_err("E_FIELD_MISSING", "missing " + k, k))
    for k in ("before_sha256", "after_sha256", "section_status_after"):
        if not _HEX16.match(str(data.get(k) or "")):
            e.append(_arg_err("E_SCHEMA", k + " must be 16 hex", k))
    if data.get("p_id_set_equal") is not True:
        e.append(_arg_err("E_PID_SET_CHANGED", "p_id_set_equal must be true",
                          "p_id_set_equal"))
    if data.get("legal_coverage_preserved") is not True:
        e.append(_arg_err("E_LEGAL_COVERAGE_LOST",
                          "legal_coverage_preserved must be true",
                          "legal_coverage_preserved"))
    if data.get("human_owned_conflicts"):
        e.append(_arg_err("E_HUMAN_OWNED", "human_owned_conflicts must be empty",
                          "human_owned_conflicts"))
    if data.get("submit_draft_ok") is not True:
        e.append(_arg_err("E_SUBMIT_GATE", "submit_draft_ok must be true",
                          "submit_draft_ok"))
    if data.get("after_sha256") != data.get("section_status_after"):
        e.append(_arg_err("E_BODY_HASH_MISMATCH",
                          "section_status_after must equal after_sha256",
                          "section_status_after"))
    if data.get("verdict") not in {"revised", "no_change", "blocked"}:
        e.append(_arg_err("E_VERDICT_INVALID", "invalid verdict", "verdict"))
    e.extend(_claim_mapping_errors(data))
    if body_text is not None:
        actual = _arg_body_sha16(body_text)
        if str(data.get("after_sha256") or "") != actual:
            e.append(_arg_err("E_BODY_HASH_MISMATCH",
                              "after_sha256=%s actual=%s"
                              % (data.get("after_sha256"), actual),
                              "after_sha256"))
    return e


def _readiness_errors(data, body_sha=None):
    """Mirror P1 readiness_check.py plus the pre_audit deliverability verdict."""
    e = []
    if not isinstance(data, dict):
        return [_arg_err("E_SCHEMA", "readiness must be object")]
    required = ["schema_version", "project", "scope", "mode", "verdict",
                "body_sha256", "checks", "must_fix", "handoff"]
    for k in required:
        if k not in data:
            e.append(_arg_err("E_FIELD_MISSING", "missing " + k, k))
    if data.get("scope") not in ("section", "report"):
        e.append(_arg_err("E_SCHEMA", "scope", "scope"))
    mode = data.get("mode")
    if mode not in ("pre_audit", "pre_delivery"):
        e.append(_arg_err("E_SCHEMA", "mode", "mode"))
    if mode != "pre_audit":
        e.append(_arg_err("E_MODE_NOT_PRE_AUDIT",
                          "G-READINESS only accepts mode=pre_audit", "mode"))
    allowed = {"pre_audit": {"READY_FOR_AUDIT", "NEEDS_FIXES", "BLOCKED"},
               "pre_delivery": {"READY", "NEEDS_FIXES", "BLOCKED"}}
    verdict = data.get("verdict")
    if verdict not in allowed.get(mode, set()):
        e.append(_arg_err("E_VERDICT_INVALID", "verdict", "verdict"))
    elif verdict != "READY_FOR_AUDIT":
        e.append(_arg_err("E_READINESS_NOT_READY",
                          "pre_audit 可交要求 verdict=READY_FOR_AUDIT，实际 %s" % verdict,
                          "verdict"))
    if not _HEX16.match(str(data.get("body_sha256") or "")):
        e.append(_arg_err("E_BODY_HASH_MISMATCH", "body_sha256 must be 16 hex",
                          "body_sha256"))
    checks = data.get("checks") or []
    if not isinstance(checks, list) or not checks:
        e.append(_arg_err("E_SCHEMA", "checks", "checks"))
        checks = []
    ids = {x.get("id") for x in checks if isinstance(x, dict)}
    for missing in [x for x in _READINESS_IDS if x not in ids]:
        e.append(_arg_err("E_FIELD_MISSING", "check:" + missing, "checks"))
    for x in checks:
        if not isinstance(x, dict) or x.get("status") not in (
                "pass", "fail", "not_applicable"):
            e.append(_arg_err("E_SCHEMA", "check status", "checks"))
    fails = [x.get("id") for x in checks
             if isinstance(x, dict) and x.get("status") == "fail"]
    must_fix = data.get("must_fix") or []
    if fails and not must_fix:
        e.append(_arg_err("E_MUST_FIX_INCONSISTENT", "fail without must_fix",
                          "must_fix"))
    if must_fix and verdict in ("READY", "READY_FOR_AUDIT"):
        e.append(_arg_err("E_MUST_FIX_INCONSISTENT", "ready with must_fix",
                          "must_fix"))
    if body_sha and str(data.get("body_sha256") or "") != body_sha:
        e.append(_arg_err("E_BODY_HASH_MISMATCH",
                          "readiness body_sha256 != current BODY hash",
                          "body_sha256"))
    return e


def check_arg_plan(text, ctx=None):
    """G-ARG-PLAN（advisory）：Argument Brief 存在且 validator PASS。"""
    try:
        project, section, stop = _arg_gate_ctx(ctx, "_argument")
        if stop is not None:
            return stop
        path = project / "_argument" / (section + ".json")
        if not path.exists():
            return True, {"reason": "brief_missing", "path": str(path),
                          "hint": "先由主理人产出 _argument/<section>.json"}
        try:
            data = _arg_read_json(path)
        except Exception as exc:  # noqa: BLE001
            return True, {"reason": "brief_invalid_json", "path": str(path),
                          "error": "%s: %s" % (type(exc).__name__, exc)}
        errors = _brief_errors(data)
        if errors:
            return True, {"reason": "brief_validator_failed", "path": str(path),
                          "errors": errors[:20]}
        return False, {"gate": "G-ARG-PLAN", "path": str(path), "errors": []}
    except Exception as exc:  # noqa: BLE001 - 判据故障不得打断 submit
        return True, {"reason": "gate_error", "gate": "G-ARG-PLAN",
                      "error": "%s: %s" % (type(exc).__name__, exc)}


def check_arg_map(text, ctx=None):
    """G-ARG-MAP（advisory）：revision 记录有 claim → paragraph 映射。"""
    try:
        project, section, stop = _arg_gate_ctx(ctx, "_argument")
        if stop is not None:
            return stop
        path = project / "_argument" / (section + ".revision.json")
        if not path.exists():
            return True, {"reason": "revision_missing", "path": str(path),
                          "hint": "先做 argument-revision 并写 claims[] 映射"}
        try:
            data = _arg_read_json(path)
        except Exception as exc:  # noqa: BLE001
            return True, {"reason": "revision_invalid_json", "path": str(path),
                          "error": "%s: %s" % (type(exc).__name__, exc)}
        errors = _claim_mapping_errors(data)
        if errors:
            return True, {"reason": "claim_mapping_failed", "path": str(path),
                          "errors": errors[:20]}
        return False, {"gate": "G-ARG-MAP", "path": str(path), "errors": []}
    except Exception as exc:  # noqa: BLE001
        return True, {"reason": "gate_error", "gate": "G-ARG-MAP",
                      "error": "%s: %s" % (type(exc).__name__, exc)}


def check_arg_revision(text, ctx=None):
    """G-ARG-REVISION（advisory）：revision validator PASS。"""
    try:
        project, section, stop = _arg_gate_ctx(ctx, "_argument")
        if stop is not None:
            return stop
        path = project / "_argument" / (section + ".revision.json")
        if not path.exists():
            return True, {"reason": "revision_missing", "path": str(path)}
        try:
            data = _arg_read_json(path)
        except Exception as exc:  # noqa: BLE001
            return True, {"reason": "revision_invalid_json", "path": str(path),
                          "error": "%s: %s" % (type(exc).__name__, exc)}
        errors = _revision_errors(data, _arg_body_text(project, section))
        if errors:
            return True, {"reason": "revision_validator_failed", "path": str(path),
                          "errors": errors[:20]}
        return False, {"gate": "G-ARG-REVISION", "path": str(path), "errors": []}
    except Exception as exc:  # noqa: BLE001
        return True, {"reason": "gate_error", "gate": "G-ARG-REVISION",
                      "error": "%s: %s" % (type(exc).__name__, exc)}


def check_readiness(text, ctx=None):
    """G-READINESS（advisory）：readiness 存在且 pre_audit 可交。"""
    try:
        project, section, stop = _arg_gate_ctx(ctx, "_readiness")
        if stop is not None:
            return stop
        d = project / "_readiness"
        path = d / (section + ".json")
        is_report = False
        if not path.exists():
            path = d / "_report.json"
            is_report = True
        if not path.exists():
            return True, {"reason": "readiness_missing",
                          "path": str(d / (section + ".json"))}
        try:
            data = _arg_read_json(path)
        except Exception as exc:  # noqa: BLE001
            return True, {"reason": "readiness_invalid_json", "path": str(path),
                          "error": "%s: %s" % (type(exc).__name__, exc)}
        body_sha = None
        if not is_report:
            body = _arg_body_text(project, section)
            if body is not None:
                body_sha = _arg_body_sha16(body)
        errors = _readiness_errors(data, body_sha)
        if errors:
            return True, {"reason": "readiness_not_ready", "path": str(path),
                          "errors": errors[:20]}
        return False, {"gate": "G-READINESS", "path": str(path), "errors": []}
    except Exception as exc:  # noqa: BLE001
        return True, {"reason": "gate_error", "gate": "G-READINESS",
                      "error": "%s: %s" % (type(exc).__name__, exc)}


def check_contradiction(text, ctx=None):
    """G-CONTRADICTION：正文写"未提供/未获取/待补"，但库内该节已有 filled 值且指向同一事项 → 拦。
    判定用字符二元组重合（句 vs 槽名）≥0.5 且槽名长度≥4，避免"学位需求/位需求"这类误配。
    """
    import re as _re, sqlite3 as _sq, pathlib as _pl
    ctx = ctx or {}
    project, section = ctx.get("project"), ctx.get("section")
    if not project or not section:
        return False, {}
    db = _pl.Path(__file__).resolve().parent.parent.parent / "可研项目" / project / "报告上下文.db"
    if not db.exists():
        return False, {}
    try:
        c = _sq.connect(db)
        rows = c.execute("select slot, value from slots where section=? and value is not null and trim(value)<>''",
                         (section,)).fetchall()
        c.close()
    except Exception:
        return False, {}
    if not rows:
        return False, {}
    def grams(x):
        x = _re.sub(r"[\s（）()、，。；：]", "", x or "")
        return {x[i:i+2] for i in range(len(x)-1)} if len(x) > 1 else set()
    NEG = _re.compile(r"未提供|未获取|未取得|尚未提供|暂未提供")
    hits = []
    for sent in _re.split(r"(?<=[。；])", text or ""):
        if not NEG.search(sent):
            continue
        sg = grams(sent)
        for slot, val in rows:
            name = _re.sub(r"^(本项目|项目)", "", slot or "")
            if len(name) < 4:
                continue
            ng = grams(name)
            if not ng:
                continue
            score = len(sg & ng) / len(ng)
            if score >= 0.5:
                hits.append({"slot": slot, "value": (val or "")[:40],
                             "sentence": sent.strip()[:60], "score": round(score, 2)})
                break
    if hits:
        return True, {"reason": "contradicts_filled_slot", "section": section,
                      "hits": hits[:6],
                      "hint": "库内已有值（见 hits），不得写『未提供』；应引用 pid 或并列"}
    return False, {}


def check_value_stated(text, ctx=None):
    """G-VALUE-STATED（blocker）：本节有值槽位的主数值必须真的出现在正文（不是只挂 pid）。
    豁免：_repair/<节>.md 里写了该槽位名 + "不适用"。
    这是把「批次补料后正文仍写未提供」变成机器可拦的门禁。
    """
    import re as _re, sqlite3 as _sq, pathlib as _pl
    project, section, _why = _probe_ctx(ctx)
    if not project or not section:
        return False, {}
    base = _pl.Path(__file__).resolve().parent.parent.parent
    db = base / "可研项目" / project / "报告上下文.db"
    if not db.exists():
        return False, {}
    repair = base / "可研项目" / project / "teams" / "write" / "_repair" / f"{section}.md"
    exempt_text = repair.read_text(encoding="utf-8") if repair.exists() else ""
    try:
        c = _sq.connect(db)
        rows = c.execute("select slot, value, pid from slots where section=? and value is not null "
                         "and trim(value)<>''", (section,)).fetchall()
        c.close()
    except Exception:
        return False, {}
    SCALAR = _re.compile(r"面积|数量|人数|学位|班数|宽度|高度|长度|容量|比例|率|造价|单价|费用|投资|工期|层数|孔数|车位|需求|配置|规模")
    missing = []
    for slot, val, pid in rows:
        # 只对"标量型"槽位判：槽名像指标，且值不长（≤60 字），避免把描述型长文本当数值槽
        # 复合型长文本（≥2 个分号列举）跳过；其余按槽名指标词判定
        if not SCALAR.search(slot or "") or (val or "").count("；") >= 2:
            continue
        nums = [n for n in _re.findall(r"\d+(?:\.\d+)?", val or "") if len(n.replace(".", "")) >= 2]
        if not nums:
            continue
        main = max(nums, key=len)
        if main in (text or ""):
            continue
        if slot and slot in exempt_text and "不适用" in exempt_text:
            continue
        missing.append({"slot": slot, "main_value": main, "pid": pid})
    if missing:
        return True, {"reason": "value_in_slot_not_in_text", "section": section,
                      "missing": missing[:8],
                      "hint": "库内值未写进正文：补数值并挂 pid；确不属本节则在 _repair/<节>.md 写『<槽位> 不适用：理由』"}
    return False, {}
