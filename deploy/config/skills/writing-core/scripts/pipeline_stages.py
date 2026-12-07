#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Stage implementations for the section-level writing pipeline.

Design goals:
- Deterministic gates first (C1-C6).
- QA and audit are independent, read-only views over the argument.
- The renderer only projects an already-audited argument into prose.
- The default gate set is deliberately small; detailed checks are optional.

This module deliberately has no third-party dependencies.
"""
from __future__ import annotations

import hashlib
import json
import pathlib
import re
import sqlite3
from dataclasses import dataclass, field

from pipeline_store import canon, now_iso, sha256_bytes


CORE_CHECKS = ("C1", "C2", "C3", "C4", "C5", "C6")
BLOCKING = {"blocker", "major"}

NUMBER_RE = re.compile(r"\d+(?:\.\d+)?")
STANDARD_RE = re.compile(r"(?:GB(?:/T)?|DB\d*)\s*\d+(?:\.\d+)?")
CITATION_RE = re.compile(r"〔(?:依据|来源)[:：][^〕]*〕")
CLAIM_MARK_RE = re.compile(r"<!--\s*claim:([^\s>]+)\s*-->")


def norm_text(text: str) -> str:
    return re.sub(r"\s+", "", text or "")


def chinese_chars(text: str) -> int:
    return len(re.findall(r"[一-鿿]", text or ""))


def extract_numbers(text: str) -> set[str]:
    text = CITATION_RE.sub("", text or "")
    return set(NUMBER_RE.findall(text))


def extract_standards(text: str) -> set[str]:
    return {re.sub(r"\s+", "", s) for s in STANDARD_RE.findall(text or "")}


# ---------------------------------------------------------------------------
# Contracts and context
# ---------------------------------------------------------------------------

def contract_from_argument(raw: dict, section: str, title: str = None) -> dict:
    return {
        "schema_version": "2.0",
        "section_id": section,
        "title": title or raw.get("title") or section,
        "decision_question": raw.get("decision_question") or "",
        "review_authority": raw.get("review_authority") or "",
        "required_legal_items": raw.get("required_legal_items") or [],
        "acceptance_criteria": raw.get("acceptance_criteria") or [],
        "prohibited_conclusions": raw.get("prohibited_conclusions") or [],
        "min_chars": int(raw.get("min_chars") or 0),
        "max_chars": int(raw.get("max_chars") or 100000),
        "gap_owner_default": raw.get("gap_owner_default") or "待确认",
        "gap_stage_default": raw.get("gap_stage_default") or "后续阶段",
    }


@dataclass
class Context:
    project: pathlib.Path
    section: str
    contract: dict
    source_texts: list
    shared_facts: dict = field(default_factory=dict)
    numbering: dict = field(default_factory=dict)
    glossary: dict = field(default_factory=dict)
    ruleset: dict = field(default_factory=dict)
    calc_index: dict = field(default_factory=dict)
    evidence: "EvidenceIndex" = None


class EvidenceIndex:
    """Resolve a quote to a source reference.

    We accept exact (whitespace-insensitive) quote matches in the source pack
    or in the project's `materials` table.  This is intentionally strict: a
    citation that cannot be located is a C1 blocker, not a warning.
    """

    def __init__(self, source_texts, db_path=None):
        self.sources = []
        for text in source_texts or []:
            if text:
                self.sources.append(norm_text(text))
        self.db_rows = []
        if db_path and pathlib.Path(db_path).is_file():
            try:
                conn = sqlite3.connect("file:%s?mode=ro" % db_path, uri=True)
                try:
                    for row in conn.execute("select id, text from materials"):
                        if row[1]:
                            self.db_rows.append((str(row[0]), norm_text(row[1])))
                finally:
                    conn.close()
            except Exception:
                self.db_rows = []
        self.catalog = {}

    def resolve(self, quote: str, where: str = "") -> str | None:
        q = norm_text(quote)
        if len(q) < 4:
            return None
        for idx, source in enumerate(self.sources):
            if q in source:
                ref = "EV:SRC:%02d:%s" % (idx, sha256_bytes(q.encode("utf-8"))[:10])
                self.catalog[ref] = {"quote": quote, "where": where,
                                     "source": "source_pack"}
                return ref
        for mid, text in self.db_rows:
            if q in text:
                ref = "EV:DB:%s:%s" % (mid, sha256_bytes(q.encode("utf-8"))[:10])
                self.catalog[ref] = {"quote": quote, "where": where,
                                     "source": "materials", "material_id": mid}
                return ref
        return None


def source_texts_from_config(project: pathlib.Path, config: dict) -> list:
    rel = (config.get("chapter") or {}).get("source_manifest")
    if not rel:
        return []
    path = (project / rel).resolve()
    if path.is_file():
        return [path.read_text(encoding="utf-8", errors="ignore")]
    if path.is_dir():
        out = []
        for p in sorted(path.glob("**/*")):
            if p.is_file() and p.suffix.lower() in (".md", ".txt", ".csv"):
                out.append(p.read_text(encoding="utf-8", errors="ignore"))
        return out
    return []


def load_shared_facts(project: pathlib.Path, config: dict) -> dict:
    rel = (config.get("chapter") or {}).get("shared_facts")
    if rel:
        path = (project / rel).resolve()
        if path.is_file():
            try:
                return json.loads(path.read_text(encoding="utf-8"))
            except Exception:
                return {}
    return {}


def load_numbering(project: pathlib.Path, config: dict) -> dict:
    rel = (config.get("chapter") or {}).get("numbering")
    if rel:
        path = (project / rel).resolve()
        if path.is_file():
            try:
                return json.loads(path.read_text(encoding="utf-8"))
            except Exception:
                return {}
    return {}


def load_glossary(project: pathlib.Path, config: dict) -> dict:
    rel = (config.get("chapter") or {}).get("glossary")
    if rel:
        path = (project / rel).resolve()
        if path.is_file():
            try:
                return json.loads(path.read_text(encoding="utf-8"))
            except Exception:
                return {}
    return {}


def load_calc_index(project: pathlib.Path, section: str) -> dict:
    path = project / "_calculations" / f"{section}.json"
    out = {}
    if not path.is_file():
        return out
    try:
        bundle = json.loads(path.read_text(encoding="utf-8"))
    except Exception:
        return out
    records = [bundle] + list(bundle.get("related_calculations") or [])
    for record in records:
        cid = record.get("calculation_id")
        if cid:
            out[str(cid)] = record
    return out


def build_context(project, section, contract, config) -> Context:
    db_path = project / "报告上下文.db"
    ev = EvidenceIndex(source_texts_from_config(project, config), db_path)
    return Context(
        project=project,
        section=section,
        contract=contract,
        source_texts=[],
        shared_facts=load_shared_facts(project, config),
        numbering=load_numbering(project, config),
        glossary=load_glossary(project, config),
        ruleset=config.get("pipeline") or {},
        calc_index=load_calc_index(project, section),
        evidence=ev,
    )


# ---------------------------------------------------------------------------
# Argument normalization
# ---------------------------------------------------------------------------

def _has_disclosure(text: str) -> bool:
    t = text or ""
    return any(k in t for k in ("并列", "不裁决", "待统一", "以…为准",
                                "以...为准", "待确认", "不构成", "仅"))


def normalize_argument(raw: dict, ctx: Context) -> dict:
    raw_claims = raw.get("claims") or []
    by_id = {}
    for idx, c in enumerate(raw_claims, 1):
        cid = str(c.get("claim_id") or c.get("id") or f"C{idx}")
        by_id[cid] = c

    obligations = []
    obligation_gaps = []
    claim_obligations = {}
    for item in ctx.contract.get("required_legal_items") or []:
        item_name = item.get("item") or item.get("name") or ""
        mapped = [str(x) for x in (item.get("mapped_claim_ids") or [])]
        status = item.get("status") or ("covered" if mapped else "open")
        gap_disclosed = (not mapped) and status in (
            "gap", "open", "pending", "not_applicable", "n/a", "待补")
        oid = "O-" + str(len(obligations) + 1)
        obligations.append({
            "obligation_id": oid,
            "item": item_name,
            "status": status,
            "basis": item.get("basis") or item.get("source") or "",
            "mapped_claim_ids": mapped,
            "covered": bool(mapped) and status in ("covered", "pass", "ok"),
            "gap_disclosed": gap_disclosed,
        })
        if gap_disclosed:
            obligation_gaps.append({
                "gap_id": "GAP-" + oid,
                "obligation_id": oid,
                "claim_id": None,
                "statement": f"{item_name}：{item.get('basis') or '待补'}",
                "owner": item.get("owner") or ctx.contract.get("gap_owner_default") or "待确认",
                "stage": item.get("stage") or ctx.contract.get("gap_stage_default") or "后续阶段",
                "disclosed": True,
            })
        for cid in mapped:
            claim_obligations.setdefault(cid, []).append(oid)

    claims = []
    conflicts = []
    gaps = []
    for idx, (cid, c) in enumerate(by_id.items(), 1):
        statement = str(c.get("statement") or c.get("claim") or c.get("text") or "")
        status_raw = str(c.get("status") or "supported")
        evidence_items = c.get("evidence") or []
        evidence_refs = []
        unresolved = []
        for e in evidence_items:
            quote = str(e.get("quote") or e.get("text") or "")
            where = str(e.get("where") or e.get("source") or "")
            ref = ctx.evidence.resolve(quote, where)
            if ref:
                if ref not in evidence_refs:
                    evidence_refs.append(ref)
            else:
                unresolved.append({"where": where, "quote": quote[:160],
                                   "reason": "quote_not_found"})
        calc_refs = [str(x) for x in (c.get("calculation_refs") or [])]
        standard_refs = [str(x) for x in (c.get("standard_refs") or [])]
        warrant = c.get("warrant") or {}
        allowed = str(c.get("allowed_conclusion") or c.get("conclusion") or "")
        qualifier = str(c.get("qualifier") or "")
        disclosure = str(c.get("disclosure") or "")
        values = [str(x) for x in (c.get("conflicts") or [])]

        if values:
            status = "conflict"
        elif status_raw in ("supported", "pass", "ok"):
            status = "supported"
        elif status_raw in ("partial", "gap", "pending", "open"):
            status = "partial"
        elif status_raw in ("unsupported", "fail"):
            status = "unsupported"
        else:
            status = "supported" if (evidence_refs or calc_refs or warrant) else "unsupported"
        if status in ("supported", "partial") and not (evidence_refs or calc_refs or warrant):
            status = "unsupported"

        claim = {
            "claim_id": cid,
            "statement": statement,
            "claim_type": c.get("claim_type") or "fact",
            "status": status,
            "source_status": status_raw,
            "obligation_refs": claim_obligations.get(cid, []),
            "evidence_refs": evidence_refs,
            "evidence_unresolved": unresolved,
            "calculation_refs": calc_refs,
            "standard_refs": standard_refs,
            "warrant": warrant,
            "allowed_conclusion": allowed,
            "qualifier": qualifier,
            "disclosure": disclosure,
            "depends_on": [str(x) for x in (c.get("depends_on") or [])],
            "conflict_values": values,
        }
        claims.append(claim)

        if values:
            disp = disclosure or qualifier or allowed
            conflicts.append({
                "conflict_id": "CF-" + cid,
                "claim_id": cid,
                "values": values,
                "evidence_refs": evidence_refs,
                "disclosure": disp,
                "disclosed": bool(disp and _has_disclosure(disp)),
            })
        if status in ("partial", "gap") or (status_raw in ("partial", "gap") and not values):
            gaps.append({
                "gap_id": "GAP-" + cid,
                "claim_id": cid,
                "statement": qualifier or disclosure or allowed or "部分内容待补充",
                "owner": c.get("owner") or ctx.contract.get("gap_owner_default") or "待确认",
                "stage": c.get("stage") or ctx.contract.get("gap_stage_default") or "后续阶段",
                "disclosed": bool(qualifier or disclosure or "待" in (statement + allowed)),
            })

    covered = sum(1 for o in obligations if o["covered"])
    return {
        "schema_version": "2.0",
        "section_id": ctx.section,
        "title": ctx.contract.get("title") or ctx.section,
        "decision_question": ctx.contract.get("decision_question") or "",
        "claims": claims,
        "obligations": obligations,
        "conflicts": conflicts,
        "gaps": gaps + obligation_gaps,
        "coverage": {
            "required": len(obligations),
            "covered": covered,
            "gap_disclosed": len(obligation_gaps),
        },
        "created_at": now_iso(),
    }


# ---------------------------------------------------------------------------
# Deterministic gates
# ---------------------------------------------------------------------------

def _finding(core, code, severity, message, claim_id=None, detail=None):
    return {"core": core, "code": code, "severity": severity,
            "claim_id": claim_id, "message": message,
            "detail": detail or ""}


def _verdict(findings):
    blockers = [f for f in findings if f.get("severity") in BLOCKING]
    return "fail" if blockers else "pass", blockers


def machine_a(arg: dict, ctx: Context) -> dict:
    findings = []
    claims = arg.get("claims") or []

    # basic schema
    if not arg.get("section_id"):
        findings.append(_finding("C1", "E_SCHEMA", "blocker", "缺少 section_id"))
    seen = set()
    for c in claims:
        cid = c.get("claim_id")
        if not cid:
            findings.append(_finding("C1", "E_CLAIM_ID", "blocker", "claim 缺少 claim_id"))
            continue
        if cid in seen:
            findings.append(_finding("C1", "E_CLAIM_ID", "blocker",
                                     f"claim_id 重复：{cid}", cid))
        seen.add(cid)
        status = c.get("status")
        # C1 traceability
        if c.get("evidence_unresolved"):
            for item in c["evidence_unresolved"]:
                findings.append(_finding(
                    "C1", "E_EVIDENCE_MISSING", "blocker",
                    "证据引文在源包/材料库中找不到",
                    cid, {"where": item.get("where"),
                          "quote": item.get("quote")}))
        for ref in c.get("calculation_refs") or []:
            rec = ctx.calc_index.get(ref)
            if rec is None:
                findings.append(_finding("C1", "E_CALC_MISSING", "blocker",
                                         f"计算记录不存在：{ref}", cid))
            elif str(rec.get("status") or "").lower() not in ("pass", "ok", "success"):
                findings.append(_finding("C1", "E_CALC_FAILED", "blocker",
                                         f"计算记录未通过：{ref}", cid))
        # C2 support
        if status in ("supported", "partial"):
            if not (c.get("evidence_refs") or c.get("calculation_refs")
                    or c.get("warrant")):
                findings.append(_finding(
                    "C2", "E_UNSUPPORTED", "blocker",
                    "supported/partial claim 没有证据、计算或授权依据", cid))
        # C5 no invention / no unsupported
        if status == "unsupported":
            findings.append(_finding(
                "C5", "E_UNSUPPORTED_CLAIM", "blocker",
                "claim 为 unsupported，不能进入正文", cid))
        # C6 glossary
        banned = (ctx.glossary or {}).get("banned_terms") or []
        for term in banned:
            if term and str(term) in str(c.get("statement") or ""):
                findings.append(_finding("C6", "E_TERM_DRIFT", "blocker",
                                         f"使用了禁用术语：{term}", cid))

    # C3 coverage
    for o in arg.get("obligations") or []:
        if o.get("covered") or o.get("gap_disclosed"):
            continue
        # A gap may cover an open obligation; the gap itself is checked
        # for owner/stage below.  Without any gap, it is a coverage hole.
        related = [g for g in (arg.get("gaps") or [])
                   if o.get("item") and o.get("item") in (g.get("statement") or "")]
        if not related:
            findings.append(_finding(
                "C3", "E_OBLIGATION_GAP", "blocker",
                f"合同问题未覆盖：{o.get('item')}",
                detail={"obligation": o}))

    # C4 conflict disclosure
    for cf in arg.get("conflicts") or []:
        if not cf.get("disclosed"):
            findings.append(_finding(
                "C4", "E_CONFLICT_UNDISCLOSED", "blocker",
                "冲突已登记但没有披露/不裁决表述",
                cf.get("claim_id"), cf.get("values")))

    # C6 shared facts / numbering (lightweight, only when configured)
    numbering = ctx.numbering or {}
    if numbering.get("tables"):
        allowed = set(str(x) for x in numbering["tables"])
        for c in claims:
            for ref in c.get("table_refs") or []:
                if str(ref) not in allowed:
                    findings.append(_finding("C6", "E_NUMBER_UNRESERVED", "blocker",
                                             f"表号未登记：{ref}", c.get("claim_id")))
    verdict, blockers = _verdict(findings)
    return {"verdict": verdict, "findings": findings,
            "blockers": blockers, "checked_at": now_iso()}


def qa_a(arg: dict, ctx: Context) -> dict:
    findings = []
    for c in arg.get("claims") or []:
        cid = c.get("claim_id")
        if c.get("status") == "partial" and not (c.get("qualifier") or c.get("disclosure")):
            findings.append(_finding("C3", "E_PARTIAL_UNDISCLOSED", "major",
                                     "partial claim 没有限定/披露", cid))
        if not c.get("allowed_conclusion"):
            findings.append(_finding("C2", "E_NO_ALLOWED_CONCLUSION", "minor",
                                     "claim 没有写明允许形成的结论", cid))
    for o in arg.get("obligations") or []:
        if not o.get("covered") and not o.get("gap_disclosed"):
            findings.append(_finding("C3", "E_OBLIGATION_GAP", "blocker",
                                     f"合同问题未覆盖：{o.get('item')}",
                                     detail={"obligation": o}))
    verdict, blockers = _verdict(findings)
    return {"verdict": verdict, "findings": findings,
            "blockers": blockers, "checked_at": now_iso()}


def _signature(payload) -> str:
    return "sha256:" + sha256_bytes(canon(payload))


def audit_a(arg: dict, ctx: Context) -> dict:
    findings = []
    for c in arg.get("claims") or []:
        cid = c.get("claim_id")
        status = c.get("status")
        # C2: evidence must actually exist for supported/partial claims.
        if status in ("supported", "partial"):
            quotes = [x for x in (c.get("evidence_unresolved") or [])]
            if quotes:
                findings.append(_finding("C2", "E_EVIDENCE_UNRESOLVED", "blocker",
                                         "审计：存在无法定位的证据", cid, quotes))
            if not (c.get("evidence_refs") or c.get("calculation_refs")
                    or c.get("warrant")):
                findings.append(_finding("C2", "E_NO_SUPPORT", "blocker",
                                         "审计：结论没有支撑", cid))
        # C4: conflicts must be disclosed.
        if status == "conflict" and not c.get("conflict_values"):
            findings.append(_finding("C4", "E_CONFLICT_EMPTY", "major",
                                     "审计：冲突 claim 没有并列口径", cid))
        # C5: unsupported claim cannot pass.
        if status == "unsupported":
            findings.append(_finding("C5", "E_UNSUPPORTED_CLAIM", "blocker",
                                     "审计：unsupported claim", cid))
    for cf in arg.get("conflicts") or []:
        if not cf.get("disclosed"):
            findings.append(_finding("C4", "E_CONFLICT_UNDISCLOSED", "blocker",
                                     "审计：冲突未披露", cf.get("claim_id")))
    verdict, blockers = _verdict(findings)
    payload = {"section": ctx.section, "verdict": verdict,
               "findings": findings, "checked_at": now_iso()}
    return {**payload, "signature": _signature(payload)}


# ---------------------------------------------------------------------------
# Repair (small, local, never invents evidence)
# ---------------------------------------------------------------------------

def repair_argument(arg: dict, findings: list, ctx: Context) -> tuple:
    changed = []
    for f in findings:
        cid = f.get("claim_id")
        if not cid:
            continue
        claim = next((c for c in arg.get("claims") or []
                      if c.get("claim_id") == cid), None)
        if not claim:
            continue
        code = f.get("code")
        if code in ("E_CONFLICT_UNDISCLOSED", "E_CONFLICT_EMPTY"):
            if not claim.get("disclosure"):
                claim["disclosure"] = "本节不裁决，相关口径并列，具体以深化/批复为准。"
                changed.append({"claim_id": cid, "action": "add_disclosure"})
            for cf in arg.get("conflicts") or []:
                if cf.get("claim_id") == cid:
                    cf["disclosure"] = claim["disclosure"]
                    cf["disclosed"] = True
        elif code == "E_PARTIAL_UNDISCLOSED":
            if not claim.get("qualifier"):
                claim["qualifier"] = "限定：以现有资料为限，待后续确认。"
                changed.append({"claim_id": cid, "action": "add_qualifier"})
    return arg, changed


# ---------------------------------------------------------------------------
# Renderer and prose gates
# ---------------------------------------------------------------------------

def render_template(arg: dict, ctx: Context) -> tuple:
    """A deterministic renderer used by the MVP / fixture mode.

    It is intentionally plain: one claim per paragraph, with a machine-readable
    claim marker and a citation.  A real LLM renderer can replace this without
    changing the gate contract.
    """
    lines = [f"## {ctx.section} {ctx.contract.get('title') or ''}".rstrip(), ""]
    if arg.get("decision_question"):
        lines += [f"> 本节论证问题：{arg['decision_question']}", ""]
    for c in arg.get("claims") or []:
        cid = c.get("claim_id")
        text = c.get("statement") or ""
        if c.get("status") == "conflict":
            vals = "、".join(c.get("conflict_values") or [])
            text += f"（冲突口径：{vals}；本节不裁决。）"
        if c.get("qualifier"):
            text += f"（限定：{c['qualifier']}）"
        elif c.get("status") == "partial":
            text += "（待补：以现有资料为限。）"
        if c.get("evidence_refs") or c.get("calculation_refs"):
            where = ""
            for ref in (c.get("evidence_refs") or [])[:1]:
                where = ctx.evidence.catalog.get(ref, {}).get("where", "")
            if not where and c.get("calculation_refs"):
                where = "计算记录 " + "、".join(c["calculation_refs"])
            text += f"〔依据：{where or '源包'}〕"
        lines += [f"<!-- claim:{cid} -->", text, ""]
    draft = "\n".join(lines).rstrip() + "\n"
    render_map = parse_render_map(draft)
    return draft, render_map


def parse_render_map(draft: str) -> dict:
    paragraphs = []
    pending = None
    for raw in (draft or "").splitlines():
        m = CLAIM_MARK_RE.search(raw or "")
        if m:
            pending = m.group(1)
            continue
        if not raw.strip():
            pending = None
            continue
        if raw.lstrip().startswith(("#", ">")):
            pending = None
            continue
        if pending:
            paragraphs.append({
                "para_id": f"P{len(paragraphs) + 1}",
                "claim_ids": [pending],
                "text": raw.strip(),
                "text_sha256": sha256_bytes(norm_text(raw).encode("utf-8")),
            })
            pending = None
    return {"paragraphs": paragraphs}


def _paragraphs_from_draft(draft: str) -> list:
    out = []
    pending = None
    for raw in (draft or "").splitlines():
        m = CLAIM_MARK_RE.search(raw or "")
        if m:
            pending = m.group(1)
            continue
        if not raw.strip():
            pending = None
            continue
        if raw.lstrip().startswith(("#", ">")):
            pending = None
            continue
        if pending:
            out.append({"claim_ids": [pending], "text": raw.strip()})
            pending = None
    return out


def machine_b(arg: dict, draft: str, render_map: dict, ctx: Context) -> dict:
    findings = []
    paras = _paragraphs_from_draft(draft)
    mapped_ids = []
    for p in paras:
        mapped_ids.extend(p["claim_ids"])
    claim_ids = [c.get("claim_id") for c in (arg.get("claims") or [])]
    for cid in claim_ids:
        if cid not in mapped_ids:
            findings.append(_finding("C2", "E_CLAIM_COVERAGE", "blocker",
                                     "claim 未渲染进正文", cid))
    for cid in mapped_ids:
        if cid not in claim_ids:
            findings.append(_finding("C2", "E_CLAIM_COVERAGE", "blocker",
                                     f"正文出现未知 claim：{cid}", cid))

    allowed_numbers = set()
    allowed_standards = set()
    for c in arg.get("claims") or []:
        for key in ("statement", "allowed_conclusion", "qualifier",
                    "disclosure"):
            allowed_numbers |= extract_numbers(c.get(key) or "")
            allowed_standards |= extract_standards(c.get(key) or "")
        for e in c.get("warrant") or []:
            pass
        for val in c.get("conflict_values") or []:
            allowed_numbers |= extract_numbers(str(val))
    for fact in (ctx.shared_facts or {}).values():
        if isinstance(fact, dict):
            allowed_numbers |= extract_numbers(str(fact.get("value") or ""))
            allowed_standards |= extract_standards(str(fact.get("value") or ""))

    for p in paras:
        text = p["text"]
        numbers = extract_numbers(text)
        for num in numbers:
            if num not in allowed_numbers:
                findings.append(_finding(
                    "C1", "E_NUMBER_UNSOURCED", "blocker",
                    f"正文数字无来源：{num}", p["claim_ids"][0],
                    {"text": text[:200]}))
        standards = extract_standards(text)
        for std in standards:
            if std not in allowed_standards:
                findings.append(_finding(
                    "C5", "E_STANDARD_NEW", "blocker",
                    f"正文出现未登记标准：{std}", p["claim_ids"][0]))
        claim = next((c for c in arg.get("claims") or []
                      if c.get("claim_id") == p["claim_ids"][0]), {})
        if (claim.get("evidence_refs") or claim.get("calculation_refs")) \
                and not CITATION_RE.search(text):
            findings.append(_finding(
                "C1", "E_CITATION_MISSING", "blocker",
                "有证据/计算的 claim 段落没有引用标记",
                p["claim_ids"][0]))
        banned = (ctx.glossary or {}).get("banned_terms") or []
        for term in banned:
            if term and str(term) in text:
                findings.append(_finding("C6", "E_TERM_DRIFT", "blocker",
                                         f"正文使用禁用术语：{term}",
                                         p["claim_ids"][0]))

    body_chars = chinese_chars(draft)
    min_chars = int(ctx.contract.get("min_chars") or 0)
    max_chars = int(ctx.contract.get("max_chars") or 0)
    if min_chars and body_chars < min_chars:
        findings.append(_finding("C7", "E_LENGTH", "advisory",
                                 f"正文 {body_chars} 字，低于 {min_chars}"))
    if max_chars and body_chars > max_chars:
        findings.append(_finding("C7", "E_LENGTH", "advisory",
                                 f"正文 {body_chars} 字，高于 {max_chars}"))

    # render_map must match actual paragraphs
    map_paras = (render_map or {}).get("paragraphs") or []
    if len(map_paras) != len(paras):
        findings.append(_finding("C2", "E_RENDER_MAP", "blocker",
                                 "render_map 段落数与正文不一致"))
    for a, b in zip(map_paras, paras):
        if sha256_bytes(norm_text(b["text"]).encode("utf-8")) != a.get("text_sha256"):
            findings.append(_finding("C2", "E_RENDER_MAP", "blocker",
                                     "render_map 段落 hash 与正文不一致",
                                     b["claim_ids"][0]))

    verdict, blockers = _verdict(findings)
    return {"verdict": verdict, "findings": findings,
            "blockers": blockers, "checked_at": now_iso(),
            "body_chars": body_chars}


def qa_b(draft: str, render_map: dict, ctx: Context) -> dict:
    findings = []
    if not draft.strip():
        findings.append(_finding("C7", "E_EMPTY_DRAFT", "blocker",
                                 "正文为空"))
    if not any(line.startswith("# ") for line in draft.splitlines()):
        findings.append(_finding("C7", "E_NO_TITLE", "advisory",
                                 "正文缺少一级标题"))
    for marker in ("待补", "待确认", "待统一"):
        if marker in draft:
            findings.append(_finding("C3", "E_DISCLOSURE", "advisory",
                                     f"正文含披露标记：{marker}"))
    verdict, blockers = _verdict(findings)
    return {"verdict": verdict, "findings": findings,
            "blockers": blockers, "checked_at": now_iso()}


# ---------------------------------------------------------------------------
# Publish gate and proof debt
# ---------------------------------------------------------------------------

def proof_debt(arg: dict) -> dict:
    claims = arg.get("claims") or []
    unsupported = [c["claim_id"] for c in claims
                   if c.get("status") == "unsupported"]
    conflicts = [c["conflict_id"] for c in (arg.get("conflicts") or [])
                 if not c.get("disclosed")]
    gaps = [g["gap_id"] for g in (arg.get("gaps") or [])
            if not (g.get("owner") and g.get("stage"))]
    debt = len(unsupported) + len(conflicts) + len(gaps)
    return {"debt": debt, "unsupported": unsupported,
            "undisclosed_conflicts": conflicts, "ownerless_gaps": gaps}


def publish_gate(machine_a_result, qa_result, audit_result, machine_b_result,
                 qa_b_result, arg) -> dict:
    blockers = []
    if machine_a_result.get("verdict") != "pass":
        blockers.append("machine_a")
    if qa_result.get("verdict") != "pass":
        blockers.append("qa_a")
    if audit_result.get("verdict") != "pass":
        blockers.append("audit_a")
    if not str(audit_result.get("signature") or "").startswith("sha256:"):
        blockers.append("audit_signature")
    if machine_b_result.get("verdict") != "pass":
        blockers.append("machine_b")
    debt = proof_debt(arg)
    if debt["debt"]:
        blockers.append("proof_debt")
    # QA-B is advisory by default; it never blocks.
    return {"ok": not blockers, "blockers": blockers, "proof_debt": debt}
