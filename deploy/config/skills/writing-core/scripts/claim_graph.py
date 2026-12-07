#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Claim dependency graph builder (A4).

Pure Python standard library.  No LLM, no network, no third-party packages.

The graph turns a report section into an argument network:

    claim -> evidence | calculation | standard | assumption
    claim -> section
    calculation -> evidence
    claim -> claim (derived_from)
    claim -> standard (references)

Inputs (read-only)
------------------
* applicability matrix: ``_applicability/<section>.json``
* calculation result bundle: ``_calculations/<section>.json``
* section body: ``ch5-e2e/teams/write/<section>.md`` (or ``section/<section>.md``)
* optional claim ledger: ``_claims/<section>.json``
* optional report-context SQLite DB, opened with ``mode=ro``

Output
------
``_claim_graph/<section>.json`` with ``nodes`` and ``edges``.  Build is
fail-closed: missing input, invalid artifact, dangling reference/edge, a
supported/partial claim without a support edge, or a claim dependency cycle
makes the CLI return 1 and leaves the output untouched.

CLI
---
    claim_graph.py build --project PROJECT --section 5.3 --out GRAPH.json
    claim_graph.py impact --graph GRAPH.json --node claim:C1 --json
    claim_graph.py validate --graph GRAPH.json

The claim graph does not judge whether a claim is true.  It records which
artifact supports it and which downstream artifacts must be revisited when an
input changes.
"""
import argparse
import hashlib
import importlib.util
import json
import os
import pathlib
import re
import sqlite3
import sys
from collections import Counter, defaultdict, deque

SCHEMA_VERSION = "1.0"
ARTIFACT_KIND = "claim_graph"
TOOL_VERSION = "1.0.0"

NODE_TYPES = ("claim", "evidence", "calculation", "standard", "assumption", "section")
EDGE_TYPES = ("supported_by", "about", "uses", "derived_from", "references")
CLAIM_STATUSES = ("supported", "partial", "gap", "conflict", "not_applicable")

EDGE_RULES = {
    "supported_by": ("claim", {"evidence", "calculation", "standard", "assumption"}),
    "about": ("claim", {"section"}),
    "uses": ("calculation", {"evidence"}),
    "derived_from": ("claim", {"claim"}),
    "references": ("claim", {"standard"}),
}

TYPE_ORDER = {t: i for i, t in enumerate(NODE_TYPES)}

GAP_MARKERS = (
    "待补", "未提供", "尚未提供", "未确认", "尚不能", "不能", "未识别", "未取得",
    "缺失", "待复核", "须复核", "待确认", "尚未", "无法", "未闭合",
    "不能最终确定", "需以", "须由", "未形成", "不能核定",
)
CONFLICT_MARKERS = (
    "两说并列", "两值并列", "并列", "不裁决", "另有", "两套", "两种表述",
    "两种口径", "旧口径", "两处", "重复裁决",
)
PARTIAL_MARKERS = (
    "暂用值", "工作值", "暂按", "暂定", "暂估", "不表示", "作为工程方案的设计条件",
    "以…为准", "作为…依据", "按…控制", "作为配套预留依据",
)

# Deterministic clause-relevance keywords.  A claim is linked to at most one
# applicability clause via the longest keyword match (most specific match wins).
ELEMENT_KEYWORDS = {
    "construction_standards": ["工程建设标准", "设计使用年限", "耐火等级", "防水等级", "抗震设防", "设计标准"],
    "general_layout": ["总平面", "工程总体布置", "总体布置", "出入口", "消防车道", "停车港湾", "场地竖向"],
    "buildings_and_systems": ["主要建（构）筑物", "建构筑物", "建筑结构", "结构体系", "基础形式", "给排水", "暖通", "电气", "弱电", "室外工程", "建（构）筑物"],
    "external_transport": ["外部运输", "运输方案", "吊装", "超限设备", "大件运输", "运输通道"],
    "utilities": ["公用工程", "市政", "给水", "排水", "供电", "燃气", "电信", "管线综合", "管线"],
    "other_facilities": ["其他配套设施", "配套设施", "室外工程", "道路", "绿化", "围墙", "大门", "运动场"],
    "land_use": ["土地利用", "总用地", "用地", "容积率", "建筑密度", "绿地率"],
    "underground_space": ["地下空间", "地下室", "地下车库", "地下"],
    "civil_air_defense": ["人防", "防护等级", "防护单元", "掩蔽"],
    "seismic": ["抗震", "地震", "设防烈度", "抗震等级", "阻尼器", "屈曲约束支撑", "隔震", "减隔震"],
    "flood_control": ["防洪", "排涝", "雨水排放", "场地竖向", "竖向设计"],
    "fire_emergency": ["消防", "防火", "灭火", "喷淋", "消火栓", "防排烟", "火灾报警"],
    "green_resilience": ["绿色建筑", "绿色建材", "超低能耗", "装配式", "韧性", "绿色"],
    "industry_characteristics": ["中学", "学校", "教育建筑", "学段"],
    "detail_requirements": ["细化", "工程方案有关内容"],
    "phasing": ["分期"],
    "major_technical_issues": ["重大技术问题", "专题论证", "专项论证", "大跨", "超长", "减隔震", "装配式"],
}

HEADING_RE = re.compile(r"^(#{1,6})\s+(.+?)\s*$")
SECTION_ID_RE = re.compile(r"^(\d+(?:\.\d+)*)\b")
CITATION_RE = re.compile(r"〔([^〕]+)〕")
EVIDENCE_TOKEN_RE = re.compile(
    r"^(?:P-[0-9A-Za-z]+|EV-[A-Za-z0-9_.:\-]+|批次-\d+#\d+|[A-Z][A-Z0-9]*-[A-Za-z0-9_.:\-]+)$"
)
STANDARD_NUMBER_RE = re.compile(
    r"(GB(?:/T)?\s*\d{4,5}(?:-\d{4})?|JGJ\s*\d+(?:-\d{4})?|DB\s*\d+[A-Za-z0-9./\-]*)"
)
STANDARD_CLAUSE_RE = re.compile(r"(附录[A-Za-z0-9.表\-]*|第\d+(?:\.\d+)*条)")


def err(code, where, message):
    return {"code": code, "where": where, "message": message}


def warn(code, where, message):
    return {"code": code, "where": where, "message": message}


def dedupe(items):
    """Stable de-duplication that also accepts unhashable dict items."""
    out = []
    seen = set()
    for item in items:
        try:
            key = ("hash", item)
            hash(item)
        except TypeError:
            key = ("json", json.dumps(item, ensure_ascii=False, sort_keys=True))
        if key not in seen:
            seen.add(key)
            out.append(item)
    return out


def _load_contracts():
    """Load the sibling artifact_contracts.py by path (same approach as A3)."""
    path = pathlib.Path(__file__).resolve().parent / "artifact_contracts.py"
    if not path.is_file():
        return None
    try:
        spec = importlib.util.spec_from_file_location("artifact_contracts", str(path))
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
        return module
    except Exception:  # pragma: no cover - defensive
        return None


def _rel(project, path):
    try:
        return str(pathlib.Path(path).resolve().relative_to(pathlib.Path(project).resolve()))
    except Exception:
        return str(path)


def _read_text(path, label, errors):
    if not path.is_file():
        errors.append(err("E_INPUT_MISSING", label, "missing input: %s" % path))
        return None
    try:
        return path.read_text(encoding="utf-8")
    except Exception as exc:
        errors.append(err("E_INPUT_INVALID", label, "%s: %s" % (path, exc)))
        return None


def _read_json(path, label, errors):
    if not path.is_file():
        errors.append(err("E_INPUT_MISSING", label, "missing input: %s" % path))
        return None
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except Exception as exc:
        errors.append(err("E_INPUT_INVALID", label, "%s: %s" % (path, exc)))
        return None


def _atomic_write_json(path, data):
    path = pathlib.Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(path.name + ".tmp")
    text = json.dumps(data, ensure_ascii=False, indent=2) + "\n"
    tmp.write_text(text, encoding="utf-8")
    os.replace(str(tmp), str(path))


def _number_in_text(text, value):
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return False
    if value in (0, 1):
        return False
    if isinstance(value, float):
        raw = repr(value)
        if raw.endswith(".0"):
            raw = raw[:-2]
    else:
        raw = str(value)
    pattern = r"(?<![\d.])" + re.escape(raw) + r"(?![\d.])"
    return re.search(pattern, text) is not None


def _num_key(value):
    try:
        return format(float(value), ".12g")
    except Exception:
        return str(value)


def split_sentences(text):
    """Split a paragraph into claim-sized fragments, merging tiny fragments."""
    text = text.replace("**", "")
    text = re.sub(r"\s+", " ", text).strip()
    if not text:
        return []
    parts = re.split(r"(?<=[。！？；])", text)
    merged = []
    for part in parts:
        part = part.strip()
        if not part:
            continue
        if len(part) < 8:
            continue
        if merged and len(part) < 12:
            merged[-1] += part
        else:
            merged.append(part)
    return merged


def extract_citations(text):
    """Return (evidence tokens, pending tokens, unparsed tokens)."""
    evidence, pending, unparsed = [], [], []
    for token in CITATION_RE.findall(text):
        token = token.strip()
        if not token:
            continue
        if "待补" in token or token.startswith("待确认"):
            pending.append(token)
            continue
        for part in re.split(r"[，,、;；]\s*", token):
            part = part.strip()
            if not part:
                continue
            if EVIDENCE_TOKEN_RE.match(part):
                evidence.append(part)
            else:
                unparsed.append(part)
    return dedupe(evidence), dedupe(pending), dedupe(unparsed)


def parse_body(text, target_section, body_rel, errors):
    """Parse headings and paragraphs; return (sections, paragraphs)."""
    cleaned = re.sub(r"<!--.*?-->", "", text, flags=re.S)
    sections = []
    seen_sections = set()
    paragraphs = []
    current = target_section
    buffer = []

    def flush():
        nonlocal buffer
        if buffer:
            paragraphs.append((current, " ".join(buffer)))
            buffer = []

    for raw in cleaned.splitlines():
        line = raw.strip()
        if not line:
            flush()
            continue
        match = HEADING_RE.match(line)
        if match:
            flush()
            title = match.group(2).strip()
            # Accept the form-package alias "GAP-9.3" in headings while keeping
            # the canonical outline id 9.3.
            title_for_id = re.sub(r"^GAP-", "", title)
            section_match = SECTION_ID_RE.match(title_for_id)
            if section_match:
                section_id = section_match.group(1)
                if section_id not in seen_sections:
                    seen_sections.add(section_id)
                    sections.append({
                        "id": section_id,
                        "label": title,
                        "level": len(match.group(1)),
                    })
                current = section_id
            else:
                current = target_section
            continue
        if line.startswith("|"):
            flush()
            paragraphs.append((current or target_section, line))
            continue
        buffer.append(line)
    flush()

    if target_section not in seen_sections:
        errors.append(err(
            "E_SECTION_MISSING", "body",
            "section %s not found in %s" % (target_section, body_rel),
        ))
    return sections, paragraphs


class DbReader:
    """Read-only report-context lookup.  Failure degrades to no enrichment."""

    def __init__(self, db_path, warnings):
        self.path = pathlib.Path(db_path) if db_path else None
        self.warnings = warnings
        self.cache = {}
        self.conn = None
        if not self.path:
            return
        if not self.path.is_file():
            warnings.append(warn("W_DB_MISSING", "db", "missing optional DB: %s" % self.path))
            return
        try:
            self.conn = sqlite3.connect("file:%s?mode=ro" % self.path, uri=True)
        except Exception as exc:
            warnings.append(warn("W_DB_UNREADABLE", "db", "%s: %s" % (self.path, exc)))
            self.conn = None

    def lookup(self, pid):
        if pid in self.cache:
            return self.cache[pid]
        info = None
        if self.conn is not None:
            try:
                row = self.conn.execute(
                    "select section, subject, value, unit from facts where pid=? limit 1",
                    (pid,),
                ).fetchone()
                if row:
                    info = {
                        "kind": "fact",
                        "section": row[0],
                        "subject": row[1],
                        "value": row[2],
                        "unit": row[3],
                    }
                else:
                    row = self.conn.execute(
                        "select section, slot, value, unit from slots where pid=? limit 1",
                        (pid,),
                    ).fetchone()
                    if row:
                        info = {
                            "kind": "slot",
                            "section": row[0],
                            "slot": row[1],
                            "value": row[2],
                            "unit": row[3],
                        }
            except sqlite3.Error as exc:
                self.warnings.append(warn("W_DB_UNREADABLE", "db", "%s: %s" % (self.path, exc)))
                self.conn = None
        self.cache[pid] = info
        return info

    def close(self):
        if self.conn is not None:
            try:
                self.conn.close()
            except Exception:
                pass
            self.conn = None


class EdgeSet:
    def __init__(self):
        self.items = []
        self.seen = set()

    def add(self, source, edge_type, target):
        key = (source, edge_type, target)
        if key in self.seen:
            return False
        self.seen.add(key)
        self.items.append({"from": source, "type": edge_type, "to": target})
        return True


class GraphBuilder:
    def __init__(self, project, section, paths, applicability, calculations, db_reader):
        self.project = pathlib.Path(project)
        self.section = section
        self.paths = paths
        self.applicability = applicability
        self.calculations = calculations
        self.db = db_reader
        self.errors = []
        self.warnings = []
        self.nodes = {}
        self.node_seq = {}
        self.edges = EdgeSet()
        self.sections = {}
        self.standard_clauses = []
        self.calc_infos = []
        self.pending_by_element = defaultdict(list)
        self.claim_records = []
        self.claim_counter = 0
        self.claims_doc = None
        self.paragraphs = []
        self.calculation_dependencies = {}
        self.project_id = ""
        self.as_of = ""
        self.app_rel = ""
        self.calc_rel = ""
        self.body_rel = ""
        self.claims_rel = ""

    # ------------------------------------------------------------------ nodes
    def add_node(self, node, merge=False):
        node_id = node["id"]
        if node_id in self.nodes:
            if merge:
                existing = self.nodes[node_id]
                refs = list(existing.get("source_refs") or []) + list(node.get("source_refs") or [])
                existing["source_refs"] = dedupe([r for r in refs if isinstance(r, str) and r])
                for key, value in node.items():
                    if key not in existing and value not in (None, "", []):
                        existing[key] = value
                return existing
            self.errors.append(err("E_NODE_DUP", node_id, "duplicate node id"))
            return self.nodes[node_id]
        self.node_seq[node_id] = len(self.node_seq)
        self.nodes[node_id] = node
        return node

    def ensure_section(self, section_id, source_refs):
        node_id = "section:" + section_id
        if node_id not in self.nodes:
            label = section_id
            for item in self.sections.values():
                if item["id"] == section_id:
                    label = item["label"]
                    break
            self.add_node({
                "id": node_id,
                "type": "section",
                "label": label,
                "source_refs": dedupe(list(source_refs) or [self.body_rel + "#" + section_id]),
            })
        return self.nodes[node_id]

    def ensure_evidence(self, ref, label, source_refs, evidence_kind):
        if ref.startswith("evidence:"):
            node_id = ref
        else:
            node_id = "evidence:" + ref
        return self.add_node({
            "id": node_id,
            "type": "evidence",
            "label": label,
            "source_refs": dedupe([r for r in source_refs if r]),
            "evidence_kind": evidence_kind,
        }, merge=True)

    def ensure_calculation(self, calc):
        calc_id = str(calc.get("calculation_id"))
        node_id = "calculation:" + calc_id
        substitution = calc.get("substitution") or calc.get("formula_id") or calc_id
        node = self.add_node({
            "id": node_id,
            "type": "calculation",
            "label": "%s: %s" % (calc.get("formula_id"), substitution),
            "source_refs": dedupe(
                [self.calc_rel + "#" + calc_id] + list(calc.get("source_refs") or [])
            ),
            "formula_id": calc.get("formula_id"),
            "status": calc.get("status"),
            "unit": calc.get("unit"),
            "output": calc.get("output"),
        }, merge=True)
        for inp in calc.get("inputs") or []:
            source_ref = inp.get("source_ref")
            if not isinstance(source_ref, str) or not source_ref.strip():
                continue
            digest = hashlib.sha1(source_ref.encode("utf-8")).hexdigest()[:12]
            evidence = self.ensure_evidence(
                "ref:" + digest,
                "source ref: " + source_ref,
                [source_ref],
                "source_ref",
            )
            self.edges.add(node_id, "uses", evidence["id"])
        return node

    # ------------------------------------------------------------- artifacts
    def load_applicability_nodes(self):
        doc = self.applicability
        self.project_id = str(doc.get("project_id") or "")
        self.as_of = str(doc.get("as_of") or "")
        standards = {}
        for item in doc.get("standards") or []:
            if isinstance(item, dict) and item.get("id"):
                standards[str(item["id"])] = item

        for index, ev in enumerate(doc.get("evidence") or []):
            if not isinstance(ev, dict) or not ev.get("id"):
                continue
            quote = ev.get("quote") or ev.get("locator") or ""
            label = "%s: %s" % (ev["id"], str(quote)[:180])
            self.ensure_evidence(
                str(ev["id"]),
                label,
                [self.app_rel + "#evidence[%d]" % index] + ([ev.get("source")] if ev.get("source") else []),
                "applicability_evidence",
            )

        for index, clause in enumerate(doc.get("clauses") or []):
            if not isinstance(clause, dict):
                continue
            standard_id = str(clause.get("standard_id") or "")
            clause_no = str(clause.get("clause_no") or "")
            standard = standards.get(standard_id, {})
            title = standard.get("title") or standard_id
            clause_text = clause.get("clause_text") or clause.get("element_key") or ""
            node_id = "standard:%s:%s" % (standard_id, clause_no)
            node = self.add_node({
                "id": node_id,
                "type": "standard",
                "label": ("%s %s %s" % (title, clause_no, clause_text)).strip(),
                "source_refs": dedupe(
                    [self.app_rel + "#clauses[%d]" % index]
                    + ([standard.get("source")] if standard.get("source") else [])
                ),
                "standard_id": standard_id,
                "clause_no": clause_no,
                "applicability": clause.get("applicability"),
                "element_key": clause.get("element_key"),
                "clause_text": clause_text,
            }, merge=True)
            keywords = ELEMENT_KEYWORDS.get(clause.get("element_key"), [])
            if not keywords:
                keywords = [clause_text] if clause_text else []
            self.standard_clauses.append({
                "id": node["id"],
                "clause_no": clause_no,
                "standard_id": standard_id,
                "element_key": clause.get("element_key"),
                "keywords": keywords,
            })

        for index, pending in enumerate(doc.get("pending") or []):
            if not isinstance(pending, dict) or not pending.get("id"):
                continue
            pending_id = str(pending["id"])
            node = self.add_node({
                "id": "assumption:" + pending_id,
                "type": "assumption",
                "label": str(pending.get("statement") or pending.get("reason") or pending_id)[:300],
                "source_refs": [self.app_rel + "#pending[%d]" % index],
                "assumption_kind": "applicability_pending",
                "status": pending.get("status"),
            }, merge=True)
            for clause_no in pending.get("affects") or []:
                for clause in self.standard_clauses:
                    if clause["clause_no"] == clause_no:
                        element = clause["element_key"]
                        if node["id"] not in self.pending_by_element[element]:
                            self.pending_by_element[element].append(node["id"])
                        break

    def load_calculations(self):
        doc = self.calculations
        calcs = []

        def collect(item, seen):
            if not isinstance(item, dict):
                return
            calc_id = item.get("calculation_id")
            if calc_id and calc_id in seen:
                return
            if calc_id:
                seen.add(calc_id)
            calcs.append(item)
            for child in item.get("related_calculations") or []:
                collect(child, seen)

        collect(doc, set())
        self.calc_infos = calcs
        for calc in calcs:
            self.ensure_calculation(calc)

    # ---------------------------------------------------------------- claims
    def next_claim_id(self):
        self.claim_counter += 1
        return "C%d" % self.claim_counter

    def body_evidence_label(self, token, sec_id):
        info = self.db.lookup(token) if self.db else None
        if info and info.get("kind") == "fact":
            subject = info.get("subject") or token
            value = info.get("value") or ""
            unit = info.get("unit") or ""
            return ("%s: %s%s" % (subject, value, unit))[:200]
        if info and info.get("kind") == "slot":
            slot = info.get("slot") or token
            value = info.get("value") or ""
            unit = info.get("unit") or ""
            return ("%s: %s%s" % (slot, value, unit))[:200]
        return "body citation: " + token

    def ensure_body_evidence(self, token, sec_id):
        return self.ensure_evidence(
            token,
            self.body_evidence_label(token, sec_id),
            [self.body_rel + "#" + sec_id],
            "body_citation",
        )

    def matched_standard_clause(self, text):
        best = None
        for clause in self.standard_clauses:
            for keyword in clause["keywords"]:
                if keyword and keyword in text:
                    score = len(keyword)
                    if best is None or score > best[0]:
                        best = (score, clause["id"])
        return best[1] if best else None

    def matched_elements(self, text):
        matched = []
        for clause in self.standard_clauses:
            for keyword in clause["keywords"]:
                if keyword and keyword in text:
                    matched.append(clause.get("element_key"))
                    break
        return dedupe([m for m in matched if m])

    def ensure_explicit_standards(self, text, sec_id):
        refs = []
        for match in STANDARD_NUMBER_RE.finditer(text):
            standard_id = re.sub(r"\s+", " ", match.group(1)).strip()
            tail = text[match.end():match.end() + 60]
            clause_match = STANDARD_CLAUSE_RE.search(tail)
            clause = clause_match.group(1) if clause_match else "全文"
            pre = text[max(0, match.start() - 40):match.start()]
            title_match = re.search(r"《([^》]+)》\s*$", pre)
            title = title_match.group(1) if title_match else ""
            edition_match = re.match(r"[（(](\d{4})年版[）)]", tail.strip())
            node_id = "standard:%s:%s" % (standard_id, clause)
            label = ("%s %s %s" % (title, standard_id, clause)).strip()
            self.add_node({
                "id": node_id,
                "type": "standard",
                "label": label,
                "source_refs": [self.body_rel + "#" + sec_id],
                "standard_id": standard_id,
                "clause_no": clause,
                "applicability": "cited_in_body",
                "edition": edition_match.group(1) + "年版" if edition_match else "",
            }, merge=True)
            refs.append(node_id)
        return dedupe(refs)

    def match_calculations(self, text):
        refs = []
        for calc in self.calc_infos:
            calc_id = str(calc.get("calculation_id"))
            if calc_id and calc_id in text:
                refs.append("calculation:" + calc_id)
            elif _number_in_text(text, calc.get("output")):
                refs.append("calculation:" + calc_id)
        return dedupe(refs)

    def classify_claim(self, text, has_support):
        if any(marker in text for marker in CONFLICT_MARKERS):
            return "conflict"
        if any(marker in text for marker in GAP_MARKERS):
            return "gap"
        if any(marker in text for marker in PARTIAL_MARKERS) and has_support:
            return "partial"
        if has_support:
            return "supported"
        return "gap"

    def derive_body_claim_records(self):
        records = []
        for para_index, (sec_id, paragraph) in enumerate(self.paragraphs):
            for sentence_index, sentence in enumerate(split_sentences(paragraph)):
                evidence_tokens, pending_tokens, unparsed = extract_citations(sentence)
                for token in unparsed:
                    self.warnings.append(warn(
                        "W_CITATION_UNPARSED", "body",
                        "unparsed citation token %r in %s" % (token, sec_id),
                    ))
                evidence_ids = []
                for token in evidence_tokens:
                    evidence_ids.append(self.ensure_body_evidence(token, sec_id)["id"])
                calc_refs = self.match_calculations(sentence)
                keyword_std = self.matched_standard_clause(sentence)
                standard_refs = [keyword_std] if keyword_std else []
                explicit_std = self.ensure_explicit_standards(sentence, sec_id)
                standard_refs = dedupe(standard_refs + explicit_std)
                has_support = bool(evidence_ids or calc_refs or explicit_std)
                status = self.classify_claim(sentence, has_support)

                assumption_refs = []
                if any(marker in sentence for marker in PARTIAL_MARKERS):
                    claim_id = self.next_claim_id()
                    assumption_id = "assumption:A-" + claim_id
                    self.add_node({
                        "id": assumption_id,
                        "type": "assumption",
                        "label": ("Provisional basis: " + sentence)[:300],
                        "source_refs": [self.body_rel + "#" + sec_id],
                        "assumption_kind": "body_provisional",
                    })
                    assumption_refs.append(assumption_id)
                else:
                    claim_id = self.next_claim_id()

                if status in {"partial", "gap", "conflict"}:
                    for element in self.matched_elements(sentence):
                        for pending_id in self.pending_by_element.get(element, [])[:1]:
                            assumption_refs.append(pending_id)

                records.append({
                    "id": "claim:" + claim_id,
                    "claim_id": claim_id,
                    "text": sentence,
                    "section_id": sec_id,
                    "status": status,
                    "evidence_refs": dedupe(evidence_ids),
                    "calculation_refs": calc_refs,
                    "standard_refs": standard_refs,
                    "standard_support_refs": explicit_std,
                    "assumption_refs": dedupe(assumption_refs),
                    "derived_from": [],
                    "source_refs": [self.body_rel + "#" + sec_id],
                    "claim_kind": "body",
                    "paragraph_index": para_index,
                    "sentence_index": sentence_index,
                })
        return records

    def ledger_claim_records(self):
        doc = self.claims_doc
        claims = doc.get("claims") if isinstance(doc, dict) else None
        if not isinstance(claims, list) or not claims:
            self.errors.append(err("E_CLAIMS_INVALID", "claims", "non-empty claims[] required"))
            return []
        ledger_project = doc.get("project_id")
        if ledger_project and self.project_id and str(ledger_project) != self.project_id:
            self.errors.append(err(
                "E_PROJECT_MISMATCH", "claims.project_id",
                "ledger project_id %s != applicability project_id %s" % (ledger_project, self.project_id),
            ))
        records = []
        seen = set()
        for index, claim in enumerate(claims):
            where = "claims[%d]" % index
            if not isinstance(claim, dict):
                self.errors.append(err("E_CLAIM_INVALID", where, "claim must be an object"))
                continue
            claim_id = claim.get("claim_id")
            if not isinstance(claim_id, str) or not claim_id.strip():
                self.errors.append(err("E_CLAIM_INVALID", where + ".claim_id", "non-empty string required"))
                continue
            claim_id = claim_id.strip()
            if claim_id.startswith("claim:"):
                claim_id = claim_id[len("claim:"):]
            if claim_id in seen:
                self.errors.append(err("E_CLAIM_DUP", where, "duplicate claim_id %s" % claim_id))
                continue
            seen.add(claim_id)
            text = claim.get("claim")
            if not isinstance(text, str) or not text.strip():
                self.errors.append(err("E_CLAIM_INVALID", where + ".claim", "non-empty string required"))
                continue
            section_id = claim.get("section")
            if not isinstance(section_id, str) or not section_id.strip():
                self.errors.append(err("E_CLAIM_INVALID", where + ".section", "non-empty string required"))
                continue
            section_id = section_id.strip()
            if not (section_id == self.section or section_id.startswith(self.section + ".")):
                self.errors.append(err(
                    "E_CLAIM_SECTION", where + ".section",
                    "claim section %s is outside target section %s" % (section_id, self.section),
                ))
            status = claim.get("status")
            if status not in CLAIM_STATUSES:
                self.errors.append(err("E_CLAIM_STATUS", where + ".status", "invalid status %r" % (status,)))
                continue
            arrays = {}
            valid = True
            for field in ("evidence_refs", "formula_refs", "standard_refs", "assumption_refs", "derived_from", "source_refs"):
                value = claim.get(field)
                if value is None:
                    arrays[field] = []
                elif isinstance(value, list) and all(isinstance(x, str) and x.strip() for x in value):
                    arrays[field] = list(value)
                else:
                    self.errors.append(err("E_CLAIM_INVALID", where + "." + field, "array of non-empty strings required"))
                    valid = False
            if not valid:
                continue
            records.append({
                "id": "claim:" + claim_id,
                "claim_id": claim_id,
                "text": text.strip(),
                "section_id": section_id,
                "status": status,
                "evidence_refs": arrays["evidence_refs"],
                "calculation_refs": arrays["formula_refs"],
                "standard_refs": arrays["standard_refs"],
                "standard_support_refs": arrays["standard_refs"],
                "assumption_refs": arrays["assumption_refs"],
                "derived_from": arrays["derived_from"],
                "source_refs": arrays["source_refs"] or [self.claims_rel + "#claims[%d]" % index],
                "claim_kind": "ledger",
            })
        # Keep synthetic calculation claims from colliding with ledger ids C1..Cn.
        for record in records:
            match = re.match(r"^C(\d+)$", record["claim_id"])
            if match:
                self.claim_counter = max(self.claim_counter, int(match.group(1)))
        return records

    def add_claim_records(self, records):
        added = []
        for record in records:
            node = self.add_node({
                "id": record["id"],
                "type": "claim",
                "label": record["text"],
                "source_refs": dedupe(record["source_refs"]),
                "status": record["status"],
                "section": record["section_id"],
                "claim_kind": record["claim_kind"],
            })
            if node is None:
                continue
            added.append(record)
        for record in added:
            self.attach_claim_refs(record)
        self.claim_records.extend(added)
        return added

    def resolve_evidence(self, raw):
        if raw.startswith("evidence:") and raw in self.nodes:
            return raw
        candidate = "evidence:" + raw
        if candidate in self.nodes:
            return candidate
        return None

    def resolve_calculation(self, raw):
        if raw.startswith("calculation:") and raw in self.nodes:
            return raw
        candidate = "calculation:" + raw
        if candidate in self.nodes:
            return candidate
        return None

    def resolve_standard(self, raw):
        if raw.startswith("standard:") and raw in self.nodes:
            return [raw]
        candidate = "standard:" + raw
        if candidate in self.nodes:
            return [candidate]
        matches = []
        for clause in self.standard_clauses:
            if clause["clause_no"] == raw or clause["standard_id"] == raw:
                matches.append(clause["id"])
        if matches:
            return dedupe(matches)
        return []

    def resolve_assumption(self, raw):
        if raw.startswith("assumption:") and raw in self.nodes:
            return raw
        candidate = "assumption:" + raw
        if candidate in self.nodes:
            return candidate
        return None

    def resolve_claim(self, raw):
        if raw.startswith("claim:") and raw in self.nodes:
            return raw
        candidate = "claim:" + raw
        if candidate in self.nodes:
            return candidate
        return None

    def attach_claim_refs(self, record):
        node = self.nodes[record["id"]]
        section_node = self.ensure_section(record["section_id"], record["source_refs"])
        self.edges.add(record["id"], "about", section_node["id"])

        resolved = {
            "evidence_refs": [],
            "calculation_refs": [],
            "standard_refs": [],
            "assumption_refs": [],
            "derived_from": [],
        }
        for index, raw in enumerate(record["evidence_refs"]):
            target = self.resolve_evidence(raw)
            if target is None:
                self.errors.append(err(
                    "E_DANGLING_REF", "%s.evidence_refs[%d]" % (record["id"], index),
                    "evidence node not found: %s" % raw,
                ))
                continue
            resolved["evidence_refs"].append(target)
            self.edges.add(record["id"], "supported_by", target)

        for index, raw in enumerate(record["calculation_refs"]):
            target = self.resolve_calculation(raw)
            if target is None:
                self.errors.append(err(
                    "E_DANGLING_REF", "%s.calculation_refs[%d]" % (record["id"], index),
                    "calculation node not found: %s" % raw,
                ))
                continue
            resolved["calculation_refs"].append(target)
            self.edges.add(record["id"], "supported_by", target)

        for index, raw in enumerate(record["standard_refs"]):
            targets = self.resolve_standard(raw)
            if not targets:
                self.errors.append(err(
                    "E_DANGLING_REF", "%s.standard_refs[%d]" % (record["id"], index),
                    "standard node not found: %s" % raw,
                ))
                continue
            for target in targets:
                resolved["standard_refs"].append(target)
                self.edges.add(record["id"], "references", target)
                if raw in record["standard_support_refs"]:
                    self.edges.add(record["id"], "supported_by", target)

        for index, raw in enumerate(record["standard_support_refs"]):
            if raw in record["standard_refs"]:
                continue
            targets = self.resolve_standard(raw)
            if not targets:
                self.errors.append(err(
                    "E_DANGLING_REF", "%s.standard_support_refs[%d]" % (record["id"], index),
                    "standard node not found: %s" % raw,
                ))
                continue
            for target in targets:
                resolved["standard_refs"].append(target)
                self.edges.add(record["id"], "supported_by", target)

        for index, raw in enumerate(record["assumption_refs"]):
            target = self.resolve_assumption(raw)
            if target is None:
                self.errors.append(err(
                    "E_DANGLING_REF", "%s.assumption_refs[%d]" % (record["id"], index),
                    "assumption node not found: %s" % raw,
                ))
                continue
            resolved["assumption_refs"].append(target)
            self.edges.add(record["id"], "supported_by", target)

        for index, raw in enumerate(record["derived_from"]):
            target = self.resolve_claim(raw)
            if target is None:
                self.errors.append(err(
                    "E_DANGLING_REF", "%s.derived_from[%d]" % (record["id"], index),
                    "claim node not found: %s" % raw,
                ))
                continue
            resolved["derived_from"].append(target)
            self.edges.add(record["id"], "derived_from", target)

        node["evidence_refs"] = dedupe(resolved["evidence_refs"])
        node["calculation_refs"] = dedupe(resolved["calculation_refs"])
        node["standard_refs"] = dedupe(resolved["standard_refs"])
        node["assumption_refs"] = dedupe(resolved["assumption_refs"])
        node["derived_from"] = dedupe(resolved["derived_from"])

    def add_calculation_claims(self):
        mapping = {}
        for calc in self.calc_infos:
            calc_id = str(calc.get("calculation_id"))
            claim_id = self.next_claim_id()
            mapping[calc_id] = "claim:" + claim_id
            section_id = self.section
            for ref in calc.get("source_refs") or []:
                if isinstance(ref, str) and "#" in ref:
                    anchor = ref.rsplit("#", 1)[1]
                    if anchor == self.section or anchor.startswith(self.section + "."):
                        section_id = anchor
                        break
            record = {
                "id": "claim:" + claim_id,
                "claim_id": claim_id,
                "text": "%s: %s" % (calc_id, calc.get("substitution") or calc.get("formula_id")),
                "section_id": section_id,
                "status": "supported",
                "evidence_refs": [],
                "calculation_refs": ["calculation:" + calc_id],
                "standard_refs": [],
                "standard_support_refs": [],
                "assumption_refs": [],
                "derived_from": [],
                "source_refs": dedupe(
                    [self.calc_rel + "#" + calc_id] + list(calc.get("source_refs") or [])
                ),
                "claim_kind": "calculation",
            }
            node = self.add_node({
                "id": record["id"],
                "type": "claim",
                "label": record["text"],
                "source_refs": record["source_refs"],
                "status": "supported",
                "section": section_id,
                "claim_kind": "calculation",
            })
            if node is not None:
                self.attach_claim_refs(record)
                self.claim_records.append(record)
        return mapping

    def add_calculation_dependencies(self, calc_claim_map):
        outputs = {}
        for calc in self.calc_infos:
            outputs[str(calc.get("calculation_id"))] = (
                _num_key(calc.get("output")), str(calc.get("unit") or "")
            )
        dependencies = {}
        for child in self.calc_infos:
            child_id = str(child.get("calculation_id"))
            for inp in child.get("inputs") or []:
                key = (_num_key(inp.get("value")), str(inp.get("unit") or ""))
                for parent_id, parent_key in outputs.items():
                    if parent_id == child_id:
                        continue
                    if key == parent_key:
                        dependencies[child_id] = parent_id
                        break
                if child_id in dependencies:
                    break
        # Input/output value matching can be mutual (e.g. total land includes
        # green area while green area is a percentage of total).  Keep the
        # dependency graph acyclic: when an edge would close a cycle, drop the
        # later, weaker direction instead of failing the whole build.
        def _reaches(edges, start, target):
            seen = set()
            stack = [start]
            while stack:
                node = stack.pop()
                if node == target:
                    return True
                if node in seen:
                    continue
                seen.add(node)
                parent = edges.get(node)
                if parent:
                    stack.append(parent)
            return False

        accepted = {}
        for child_id, parent_id in dependencies.items():
            if _reaches(accepted, parent_id, child_id):
                continue
            accepted[child_id] = parent_id
        dependencies = accepted

        for child_id, parent_id in dependencies.items():
            child_claim = calc_claim_map.get(child_id)
            parent_claim = calc_claim_map.get(parent_id)
            if child_claim and parent_claim and child_claim in self.nodes and parent_claim in self.nodes:
                self.edges.add(child_claim, "derived_from", parent_claim)
                self.nodes[child_claim]["derived_from"] = dedupe(
                    self.nodes[child_claim].get("derived_from", []) + [parent_claim]
                )
        for record in self.claim_records:
            if record.get("claim_kind") == "calculation":
                continue
            for calc_ref in record.get("calculation_refs") or []:
                calc_id = calc_ref.split(":", 1)[1] if ":" in calc_ref else calc_ref
                parent_id = dependencies.get(calc_id)
                parent_claim = calc_claim_map.get(parent_id)
                if parent_claim and parent_claim in self.nodes and parent_claim != record["id"]:
                    self.edges.add(record["id"], "derived_from", parent_claim)
                    self.nodes[record["id"]]["derived_from"] = dedupe(
                        self.nodes[record["id"]].get("derived_from", []) + [parent_claim]
                    )
        return dependencies

    # ------------------------------------------------------------------ build
    def build(self):
        self.app_rel = _rel(self.project, self.paths["applicability"])
        calc_path = self.paths.get("calculations")
        self.calc_rel = _rel(self.project, calc_path) if calc_path else ""
        if self.paths.get("body"):
            self.body_rel = _rel(self.project, self.paths["body"])
        if self.paths.get("claims"):
            self.claims_rel = _rel(self.project, self.paths["claims"])

        self.load_applicability_nodes()
        self.load_calculations()

        if self.paths.get("body"):
            body_text = _read_text(self.paths["body"], "body", self.errors)
            if body_text is None:
                return None
            sections, self.paragraphs = parse_body(
                body_text, self.section, self.body_rel, self.errors
            )
            self.sections = {item["id"]: item for item in sections}
            for item in sections:
                self.ensure_section(item["id"], [self.body_rel + "#" + item["id"]])
            self.ensure_section(self.section, [self.body_rel + "#" + self.section])
        else:
            self.paragraphs = []
            self.ensure_section(self.section, [self.claims_rel])

        if self.claims_doc is not None:
            records = self.ledger_claim_records()
        else:
            records = self.derive_body_claim_records()
        self.add_claim_records(records)
        calc_claim_map = self.add_calculation_claims()
        self.calculation_dependencies = self.add_calculation_dependencies(calc_claim_map)

        graph = {
            "schema_version": SCHEMA_VERSION,
            "artifact_kind": ARTIFACT_KIND,
            "project_id": self.project_id,
            "section": self.section,
            "as_of": self.as_of,
            "generated_by": {
                "tool": "claim_graph.py",
                "tool_version": TOOL_VERSION,
                "deterministic": True,
                "inputs": {
                    "applicability": self.app_rel,
                    "calculations": self.calc_rel,
                    "body": self.body_rel or None,
                    "claims": self.claims_rel or None,
                    "db": _rel(self.project, self.db.path) if self.db and self.db.path else None,
                },
                "claim_source": "ledger" if self.claims_doc is not None else "body",
            },
            "nodes": self._ordered_nodes(),
            "edges": self.edges.items,
        }
        return graph

    def _ordered_nodes(self):
        ordered = sorted(
            self.nodes.values(),
            key=lambda n: (TYPE_ORDER.get(n.get("type"), 99), self.node_seq.get(n.get("id"), 0)),
        )
        return ordered


# ---------------------------------------------------------------- validation
def _claim_ids(nodes):
    return [
        n["id"] for n in nodes
        if isinstance(n, dict) and n.get("type") == "claim" and isinstance(n.get("id"), str)
    ]


def _find_cycles(nodes, edges):
    claim_ids = set(_claim_ids(nodes))
    adjacency = defaultdict(list)
    for edge in edges:
        if not isinstance(edge, dict):
            continue
        if edge.get("type") == "derived_from" and edge.get("from") in claim_ids and edge.get("to") in claim_ids:
            adjacency[edge["from"]].append(edge["to"])
    color = {}
    stack = []
    cycles = []

    def visit(node):
        color[node] = 1
        stack.append(node)
        for target in adjacency.get(node, []):
            state = color.get(target, 0)
            if state == 0:
                visit(target)
            elif state == 1:
                index = stack.index(target)
                cycle = stack[index:] + [target]
                if cycle not in cycles:
                    cycles.append(cycle)
        stack.pop()
        color[node] = 2

    for claim_id in _claim_ids(nodes):
        if color.get(claim_id, 0) == 0:
            visit(claim_id)
    return cycles


def validate_graph_dict(graph):
    """Validate graph structure, references, support and cycles."""
    errors = []
    if not isinstance(graph, dict):
        return [err("E_GRAPH_INVALID", "graph", "must be an object")]
    if graph.get("artifact_kind") not in (None, ARTIFACT_KIND):
        errors.append(err("E_GRAPH_INVALID", "artifact_kind", "expected %r" % ARTIFACT_KIND))
    if graph.get("errors"):
        errors.append(err("E_GRAPH_INVALID", "errors", "graph carries build errors"))
    nodes = graph.get("nodes")
    edges = graph.get("edges")
    if not isinstance(nodes, list) or not nodes:
        errors.append(err("E_GRAPH_NODES", "nodes", "non-empty array required"))
        return errors
    if not isinstance(edges, list):
        errors.append(err("E_GRAPH_EDGES", "edges", "array required"))
        return errors

    node_by_id = {}
    for index, node in enumerate(nodes):
        where = "nodes[%d]" % index
        if not isinstance(node, dict):
            errors.append(err("E_NODE_INVALID", where, "node must be an object"))
            continue
        node_id = node.get("id")
        node_type = node.get("type")
        if not isinstance(node_id, str) or not node_id.strip():
            errors.append(err("E_NODE_INVALID", where + ".id", "non-empty string required"))
            continue
        if node_type not in NODE_TYPES:
            errors.append(err("E_NODE_TYPE", where + ".type", "unknown type %r" % (node_type,)))
            continue
        if not node_id.startswith(node_type + ":"):
            errors.append(err("E_NODE_TYPE", where + ".id", "id must start with %r" % (node_type + ":")))
        if not isinstance(node.get("label"), str) or not node["label"].strip():
            errors.append(err("E_NODE_INVALID", where + ".label", "non-empty string required"))
        refs = node.get("source_refs")
        if not isinstance(refs, list) or not refs or not all(isinstance(r, str) and r.strip() for r in refs):
            errors.append(err("E_NODE_INVALID", where + ".source_refs", "non-empty string array required"))
        if node_type == "claim":
            if node.get("status") not in CLAIM_STATUSES:
                errors.append(err("E_CLAIM_STATUS", where + ".status", "invalid claim status"))
        if node_id in node_by_id:
            errors.append(err("E_NODE_DUP", where, "duplicate node id %s" % node_id))
        node_by_id[node_id] = node

    support_count = defaultdict(int)
    about_count = defaultdict(int)
    for index, edge in enumerate(edges):
        where = "edges[%d]" % index
        if not isinstance(edge, dict):
            errors.append(err("E_EDGE_INVALID", where, "edge must be an object"))
            continue
        source = edge.get("from")
        edge_type = edge.get("type")
        target = edge.get("to")
        if not isinstance(source, str) or not isinstance(target, str) or not isinstance(edge_type, str):
            errors.append(err("E_EDGE_INVALID", where, "from/type/to strings required"))
            continue
        if edge_type not in EDGE_TYPES:
            errors.append(err("E_EDGE_TYPE", where, "unknown edge type %r" % edge_type))
            continue
        if source not in node_by_id or target not in node_by_id:
            errors.append(err(
                "E_DANGLING_EDGE", where,
                "edge endpoint missing: %s -> %s" % (source, target),
            ))
            continue
        source_type = node_by_id[source].get("type")
        target_type = node_by_id[target].get("type")
        expected_source, allowed_targets = EDGE_RULES[edge_type]
        if source_type != expected_source:
            errors.append(err(
                "E_EDGE_TYPE", where,
                "%s edge must start at %s, got %s" % (edge_type, expected_source, source_type),
            ))
        if target_type not in allowed_targets:
            errors.append(err(
                "E_EDGE_TARGET", where,
                "%s edge cannot target %s" % (edge_type, target_type),
            ))
        if edge_type == "supported_by":
            support_count[source] += 1
        if edge_type == "about":
            about_count[source] += 1

    for node in nodes:
        if not isinstance(node, dict) or node.get("type") != "claim":
            continue
        node_id = node.get("id")
        if node.get("status") in {"supported", "partial"} and support_count.get(node_id, 0) == 0:
            errors.append(err(
                "E_CLAIM_NO_SUPPORT", node_id,
                "supported/partial claim has no supported_by edge",
            ))
        if about_count.get(node_id, 0) == 0:
            errors.append(err(
                "E_CLAIM_NO_SECTION", node_id,
                "claim has no about->section edge",
            ))

    for cycle in _find_cycles(nodes, edges):
        errors.append(err(
            "E_CYCLE", cycle[0],
            "claim dependency cycle: %s" % " -> ".join(cycle),
        ))
    return errors


def graph_summary(graph):
    nodes = graph.get("nodes") or []
    edges = graph.get("edges") or []
    node_counts = Counter(n.get("type") for n in nodes if isinstance(n, dict))
    edge_counts = Counter(e.get("type") for e in edges if isinstance(e, dict))
    claim_status = Counter(
        n.get("status") for n in nodes if isinstance(n, dict) and n.get("type") == "claim"
    )
    support = defaultdict(int)
    for edge in edges:
        if isinstance(edge, dict) and edge.get("type") == "supported_by":
            support[edge.get("from")] += 1
    unsupported = [
        n.get("id") for n in nodes
        if isinstance(n, dict) and n.get("type") == "claim"
        and n.get("status") in {"supported", "partial"}
        and support.get(n.get("id"), 0) == 0
    ]
    dangling = []
    node_ids = {n.get("id") for n in nodes if isinstance(n, dict)}
    for edge in edges:
        if isinstance(edge, dict) and (edge.get("from") not in node_ids or edge.get("to") not in node_ids):
            dangling.append("%s->%s" % (edge.get("from"), edge.get("to")))
    return {
        "node_counts": {k: node_counts[k] for k in sorted(node_counts)},
        "edge_counts": {k: edge_counts[k] for k in sorted(edge_counts)},
        "claims_by_status": {k: claim_status[k] for k in sorted(claim_status)},
        "supported_claims_without_support": unsupported,
        "dangling_edges": dangling,
        "cycles": [" -> ".join(c) for c in _find_cycles(nodes, edges)],
    }


def _load_graph(path):
    try:
        return json.loads(pathlib.Path(path).read_text(encoding="utf-8"))
    except FileNotFoundError:
        return None
    except Exception:
        return None


# -------------------------------------------------------------------- impact
def impact_graph(graph, node_id):
    """Return downstream dependents of node_id.

    Impact follows *dependency* direction, not raw edge direction:

    * evidence     -> calculations that use it, claims supported by it
    * calculation  -> claims supported by it
    * standard     -> claims that reference or are supported by it
    * assumption   -> claims supported by it
    * claim        -> claims derived_from it, and the section it is about
    * section      -> no downstream dependents
    """
    nodes = {n["id"]: n for n in graph.get("nodes") or [] if isinstance(n, dict) and n.get("id")}
    if node_id not in nodes:
        return None, [err("E_NODE_NOT_FOUND", "node", "node not found: %s" % node_id)]
    incoming = defaultdict(list)
    outgoing = defaultdict(list)
    for edge in graph.get("edges") or []:
        if not isinstance(edge, dict):
            continue
        source = edge.get("from")
        target = edge.get("to")
        if source in nodes and target in nodes:
            outgoing[source].append(edge)
            incoming[target].append(edge)

    def dependents(current):
        node_type = nodes[current].get("type")
        result = []
        if node_type == "claim":
            for edge in outgoing.get(current, []):
                if edge.get("type") == "derived_from":
                    result.append(edge["to"])
                elif edge.get("type") == "about":
                    result.append(edge["to"])
        elif node_type == "calculation":
            for edge in incoming.get(current, []):
                if edge.get("type") == "supported_by" and nodes[edge["from"]].get("type") == "claim":
                    result.append(edge["from"])
        elif node_type == "evidence":
            for edge in incoming.get(current, []):
                if edge.get("type") == "supported_by" and nodes[edge["from"]].get("type") == "claim":
                    result.append(edge["from"])
                elif edge.get("type") == "uses" and nodes[edge["from"]].get("type") == "calculation":
                    result.append(edge["from"])
        elif node_type == "standard":
            for edge in incoming.get(current, []):
                if edge.get("type") in {"supported_by", "references"} and nodes[edge["from"]].get("type") == "claim":
                    result.append(edge["from"])
        elif node_type == "assumption":
            for edge in incoming.get(current, []):
                if edge.get("type") == "supported_by" and nodes[edge["from"]].get("type") == "claim":
                    result.append(edge["from"])
        return dedupe(result)

    direct = dependents(node_id)
    seen = {node_id}
    order = []
    predecessors = {}
    queue = deque(direct)
    for item in direct:
        predecessors[item] = node_id
    while queue:
        current = queue.popleft()
        if current in seen:
            continue
        seen.add(current)
        order.append(current)
        for target in dependents(current):
            if target not in seen and target not in predecessors:
                predecessors[target] = current
                queue.append(target)

    grouped = {node_type: [] for node_type in NODE_TYPES}
    for item in order:
        grouped[nodes[item].get("type")].append(item)
    counts = {node_type: len(grouped[node_type]) for node_type in NODE_TYPES}
    return {
        "schema_version": SCHEMA_VERSION,
        "node": node_id,
        "node_type": nodes[node_id].get("type"),
        "node_label": nodes[node_id].get("label"),
        "downstream": {
            "claims": grouped["claim"],
            "sections": grouped["section"],
            "calculations": grouped["calculation"],
            "evidence": grouped["evidence"],
            "standards": grouped["standard"],
            "assumptions": grouped["assumption"],
        },
        "impacted_claims": grouped["claim"],
        "impacted_sections": grouped["section"],
        "impacted_calculations": grouped["calculation"],
        "direct": direct,
        "paths": {item: predecessors.get(item) for item in order},
        "counts": counts,
    }, []


# ----------------------------------------------------------------------- CLI
def _resolve_path(project, explicit, candidates):
    if explicit:
        return pathlib.Path(explicit)
    for relative in candidates:
        candidate = pathlib.Path(project) / relative
        if candidate.is_file():
            return candidate
    return pathlib.Path(project) / candidates[0]


def _validate_applicability_crossrefs(doc, errors):
    evidence_ids = {
        e.get("id") for e in doc.get("evidence") or [] if isinstance(e, dict) and e.get("id")
    }
    clause_ids = {
        c.get("clause_no") for c in doc.get("clauses") or [] if isinstance(c, dict) and c.get("clause_no")
    }
    condition_ids = {
        c.get("id") for c in doc.get("conditions") or [] if isinstance(c, dict) and c.get("id")
    }
    conflict_ids = {
        c.get("id") for c in doc.get("conflicts") or [] if isinstance(c, dict) and c.get("id")
    }
    pending_ids = {
        c.get("id") for c in doc.get("pending") or [] if isinstance(c, dict) and c.get("id")
    }

    def check_refs(where, refs, known, kind):
        for index, ref in enumerate(refs or []):
            if ref not in known:
                errors.append(err(
                    "E_DANGLING_REF", "%s.%s_refs[%d]" % (where, kind, index),
                    "%s not found: %s" % (kind, ref),
                ))

    for index, clause in enumerate(doc.get("clauses") or []):
        if not isinstance(clause, dict):
            continue
        where = "applicability.clauses[%d]" % index
        check_refs(where, clause.get("evidence_refs"), evidence_ids, "evidence")
        check_refs(where, clause.get("condition_refs"), condition_ids, "condition")
        check_refs(where, clause.get("conflict_refs"), conflict_ids, "conflict")
        check_refs(where, clause.get("pending_refs"), pending_ids, "pending")
    for index, item in enumerate(doc.get("conditions") or []):
        if not isinstance(item, dict):
            continue
        where = "applicability.conditions[%d]" % index
        check_refs(where, item.get("evidence_refs"), evidence_ids, "evidence")
        check_refs(where, item.get("affects"), clause_ids, "clause")
        if item.get("pending_ref") and item["pending_ref"] not in pending_ids:
            errors.append(err("E_DANGLING_REF", where + ".pending_ref", "pending not found: %s" % item["pending_ref"]))
    for index, item in enumerate(doc.get("conflicts") or []):
        if not isinstance(item, dict):
            continue
        where = "applicability.conflicts[%d]" % index
        check_refs(where, item.get("evidence_refs"), evidence_ids, "evidence")
        check_refs(where, item.get("affects"), clause_ids, "clause")
    for index, item in enumerate(doc.get("pending") or []):
        if not isinstance(item, dict):
            continue
        where = "applicability.pending[%d]" % index
        check_refs(where, item.get("evidence_refs"), evidence_ids, "evidence")
        check_refs(where, item.get("affects"), clause_ids, "clause")
        if item.get("condition_ref") and item["condition_ref"] not in condition_ids:
            errors.append(err("E_DANGLING_REF", where + ".condition_ref", "condition not found: %s" % item["condition_ref"]))
    external = doc.get("external_transport")
    if isinstance(external, dict):
        check_refs("applicability.external_transport", external.get("evidence_refs"), evidence_ids, "evidence")
        check_refs("applicability.external_transport", external.get("condition_refs"), condition_ids, "condition")
        check_refs("applicability.external_transport", external.get("conflict_refs"), conflict_ids, "conflict")
        check_refs("applicability.external_transport", external.get("pending_refs"), pending_ids, "pending")
    top_refs = doc.get("evidence_refs") or []
    for index, ref in enumerate(top_refs):
        if ref not in evidence_ids:
            errors.append(err("E_DANGLING_REF", "applicability.evidence_refs[%d]" % index, "evidence not found: %s" % ref))


def _validate_calculations(doc, contracts, errors):
    calcs = []
    seen = set()

    def collect(item):
        if not isinstance(item, dict):
            errors.append(err("E_CALCULATION_INVALID", "calculations", "calculation must be an object"))
            return
        calc_id = item.get("calculation_id")
        if calc_id and calc_id in seen:
            errors.append(err("E_CALCULATION_DUP", "calculations", "duplicate calculation_id %s" % calc_id))
            return
        if calc_id:
            seen.add(calc_id)
        calcs.append(item)
        for child in item.get("related_calculations") or []:
            collect(child)

    collect(doc)
    if not calcs:
        errors.append(err("E_CALCULATION_INVALID", "calculations", "at least one calculation required"))
    for index, calc in enumerate(calcs):
        if contracts is None:
            errors.append(err("E_CONTRACT_MISSING", "artifact_contracts", "cannot load artifact_contracts.py"))
            continue
        for item in contracts.validate("calculation_result", calc):
            errors.append(err(
                "E_CALCULATION_INVALID",
                "calculations[%d].%s" % (index, item.get("where")),
                item.get("message"),
            ))
        if calc.get("status") != "ok":
            errors.append(err(
                "E_CALC_NOT_OK",
                "calculations[%d]" % index,
                "calculation %s status=%s" % (calc.get("calculation_id"), calc.get("status")),
            ))
    return calcs


def cmd_build(args):
    project = pathlib.Path(args.project)
    errors = []
    warnings = []
    contracts = _load_contracts()
    if contracts is None:
        errors.append(err("E_CONTRACT_MISSING", "artifact_contracts", "cannot load artifact_contracts.py"))

    applicability_path = _resolve_path(project, args.applicability, ["_applicability/%s.json" % args.section])
    if args.no_calculations:
        calculations_path = None
    else:
        calculations_path = _resolve_path(project, args.calculations, ["_calculations/%s.json" % args.section])
    body_path = _resolve_path(project, args.body, [
        "ch5-e2e/teams/write/%s.md" % args.section,
        "section/%s.md" % args.section,
        "body/%s.md" % args.section,
    ])
    if args.claims:
        claims_path = pathlib.Path(args.claims)
    else:
        default_claims = project / "_claims" / ("%s.json" % args.section)
        claims_path = default_claims if default_claims.is_file() else None
    if args.no_db:
        db_path = None
    elif args.db:
        db_path = pathlib.Path(args.db)
    else:
        db_path = project / "ch5-e2e" / "报告上下文.db"

    applicability = _read_json(applicability_path, "applicability", errors)
    calculations = None if calculations_path is None else _read_json(calculations_path, "calculations", errors)
    body_text = None
    if body_path.is_file():
        body_text = _read_text(body_path, "body", errors)
    elif claims_path is None:
        errors.append(err("E_INPUT_MISSING", "body", "missing input: %s" % body_path))
    claims_doc = None
    if claims_path is not None:
        claims_doc = _read_json(claims_path, "claims", errors)

    if applicability is not None and not isinstance(applicability, dict):
        errors.append(err("E_INPUT_INVALID", "applicability", "applicability matrix must be a JSON object"))
    if calculations is not None and not isinstance(calculations, dict):
        errors.append(err("E_INPUT_INVALID", "calculations", "calculation result must be a JSON object"))
    if errors:
        print(json.dumps({"ok": False, "errors": errors, "warnings": warnings}, ensure_ascii=False, indent=2))
        return 1

    if contracts is not None:
        for item in contracts.validate("applicability_matrix", applicability):
            errors.append(err(
                "E_APPLICABILITY_INVALID",
                "applicability.%s" % item.get("where"),
                item.get("message"),
            ))
    section_value = applicability.get("section")
    if section_value and str(section_value) != args.section:
        errors.append(err(
            "E_SECTION_MISMATCH", "applicability.section",
            "applicability section %s != requested %s" % (section_value, args.section),
        ))
    _validate_applicability_crossrefs(applicability, errors)
    if calculations is not None:
        _validate_calculations(calculations, contracts, errors)
    if errors:
        print(json.dumps({"ok": False, "errors": errors, "warnings": warnings}, ensure_ascii=False, indent=2))
        return 1

    db_reader = DbReader(db_path, warnings)
    paths = {
        "applicability": applicability_path,
        "calculations": calculations_path,
        "body": body_path if body_text is not None else None,
        "claims": claims_path,
    }
    try:
        builder = GraphBuilder(project, args.section, paths, applicability, calculations, db_reader)
        builder.claims_doc = claims_doc
        graph = builder.build()
        warnings.extend(builder.warnings)
        errors.extend(builder.errors)
    except Exception as exc:  # pragma: no cover - defensive
        db_reader.close()
        print(json.dumps({
            "ok": False,
            "errors": [err("E_INTERNAL", "build", "%s: %s" % (type(exc).__name__, exc))],
            "warnings": warnings,
        }, ensure_ascii=False, indent=2))
        return 1
    finally:
        db_reader.close()

    if graph is None or errors:
        print(json.dumps({"ok": False, "errors": errors, "warnings": warnings}, ensure_ascii=False, indent=2))
        return 1

    validation_errors = validate_graph_dict(graph)
    if validation_errors:
        print(json.dumps({
            "ok": False,
            "errors": errors + validation_errors,
            "warnings": warnings,
        }, ensure_ascii=False, indent=2))
        return 1

    graph["warnings"] = dedupe(warnings)
    graph["errors"] = []
    graph["summary"] = graph_summary(graph)
    _atomic_write_json(args.out, graph)

    if args.json:
        print(json.dumps(graph, ensure_ascii=False, indent=2))
    else:
        print(json.dumps({
            "ok": True,
            "out": str(args.out),
            "section": args.section,
            "nodes": len(graph["nodes"]),
            "edges": len(graph["edges"]),
            "summary": graph["summary"],
            "warnings": graph["warnings"],
        }, ensure_ascii=False, indent=2))
    return 0


def cmd_impact(args):
    graph = _load_graph(args.graph)
    if graph is None:
        print(json.dumps({
            "ok": False,
            "errors": [err("E_INPUT_MISSING", "graph", "missing or unreadable graph: %s" % args.graph)],
        }, ensure_ascii=False, indent=2))
        return 1
    validation_errors = validate_graph_dict(graph)
    if validation_errors:
        print(json.dumps({
            "ok": False,
            "errors": [err("E_GRAPH_INVALID", "graph", "graph failed validation before impact analysis")]
            + validation_errors,
        }, ensure_ascii=False, indent=2))
        return 1
    result, errors = impact_graph(graph, args.node)
    if errors:
        print(json.dumps({"ok": False, "errors": errors}, ensure_ascii=False, indent=2))
        return 1
    if args.json:
        print(json.dumps(result, ensure_ascii=False, indent=2))
    else:
        print("node: %s (%s)" % (result["node"], result["node_type"]))
        print("impacted claims: %s" % (", ".join(result["impacted_claims"]) or "-"))
        print("impacted sections: %s" % (", ".join(result["impacted_sections"]) or "-"))
        print("impacted calculations: %s" % (", ".join(result["impacted_calculations"]) or "-"))
    return 0


def cmd_validate(args):
    graph = _load_graph(args.graph)
    if graph is None:
        print(json.dumps({
            "ok": False,
            "errors": [err("E_INPUT_MISSING", "graph", "missing or unreadable graph: %s" % args.graph)],
        }, ensure_ascii=False, indent=2))
        return 1
    errors = validate_graph_dict(graph)
    result = {
        "ok": not errors,
        "errors": errors,
        "summary": graph_summary(graph) if not errors else None,
    }
    print(json.dumps(result, ensure_ascii=False, indent=2))
    return 0 if not errors else 1


def build_parser():
    parser = argparse.ArgumentParser(
        prog="claim_graph.py",
        description="Claim dependency graph builder (deterministic, fail-closed, no LLM).",
    )
    sub = parser.add_subparsers(dest="command", required=True)

    build = sub.add_parser("build", help="build a claim graph for one section")
    build.add_argument("--project", required=True, help="project root (BENCHMARK/PROJECT)")
    build.add_argument("--section", required=True, help="section id, e.g. 5.3")
    build.add_argument("--out", required=True, help="output graph JSON")
    build.add_argument("--applicability", help="override applicability matrix path")
    build.add_argument("--calculations", help="override calculation result path")
    build.add_argument("--no-calculations", action="store_true",
                       help="build without a calculation bundle (sections with no numeric calculations)")
    build.add_argument("--body", help="override section body path")
    build.add_argument("--claims", help="optional claim ledger path (default: _claims/<section>.json if present)")
    build.add_argument("--db", help="optional report-context SQLite path (read-only)")
    build.add_argument("--no-db", action="store_true", help="do not open the report-context DB")
    build.add_argument("--json", action="store_true", help="print the full graph to stdout")
    build.set_defaults(func=cmd_build)

    impact = sub.add_parser("impact", help="downstream impact analysis for one node")
    impact.add_argument("--graph", required=True)
    impact.add_argument("--node", required=True, help="node id, e.g. claim:C1 or evidence:EV-...")
    impact.add_argument("--json", action="store_true", help="print JSON")
    impact.set_defaults(func=cmd_impact)

    validate = sub.add_parser("validate", help="validate an existing claim graph")
    validate.add_argument("--graph", required=True)
    validate.add_argument("--json", action="store_true")
    validate.set_defaults(func=cmd_validate)
    return parser


def main(argv=None):
    parser = build_parser()
    args = parser.parse_args(argv)
    try:
        return args.func(args)
    except Exception as exc:  # pragma: no cover - defensive fail-closed path
        print(json.dumps({
            "ok": False,
            "errors": [err("E_INTERNAL", args.command, "%s: %s" % (type(exc).__name__, exc))],
        }, ensure_ascii=False, indent=2))
        return 1


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
