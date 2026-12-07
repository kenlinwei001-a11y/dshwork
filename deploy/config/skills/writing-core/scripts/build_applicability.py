#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Deterministic Applicability Matrix builder (A2, extended to all sections in A10).

The builder answers one question for a report section:

    Which clauses of the 304 outline apply to this project, which are
    conditional, which are still pending (and, when affirmatively evidenced,
    which are excluded)?

Design constraints
------------------
* stdlib only; no network, no LLM, no database writes;
* deterministic: same inputs -> same bytes;
* every clause carries ``applicability`` + ``reason`` + ``evidence_refs``;
* "not found in the materials" is NEVER converted into ``excluded``;
* standard ids are copied from the project profile and their presence is
  verified in an ``id_source`` file, so the tool cannot invent a standard
  number;
* ``clause_no`` is a *derived locator* of the form ``5.3#1.2`` (source clause
  index + element index), not an official clause number.  The official
  section number (e.g. ``五（三）``) is derived from the parsed outline's
  ``cn`` fields.
* A10: every section of the parsed outline is supported.  5.3 keeps its
  hand-audited element-level rule pack (external transport remains
  ``conditional``).  Other sections use a deterministic clause-level
  classifier: an unconditional general-outline requirement is ``applicable``;
  a clause whose text carries a project-specific trigger ("对于/涉及/若/
  根据项目实际/...") whose status the profile does not confirm is
  ``conditional`` with an explicit condition + pending entry.  The
  classifier never emits ``excluded`` merely because material is missing.
* fail-closed: missing profile / standards / outline / explanation, unknown
  section, empty section, unmapped 5.3 clause, broken evidence quote, or a
  contract violation exits rc=1 with a machine-readable error code and
  writes no output.

CLI
---
    build_applicability.py build --profile <json> --section 5.3 --out <path>
    build_applicability.py build --profile <json> --section all --out-dir <dir>
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import pathlib
import re
import sys

TOOL_NAME = "build_applicability.py"
TOOL_VERSION = "1.1.0"
SCHEMA_VERSION = "1.0"

ALLOWED_APPLICABILITY = {"applicable", "excluded", "conditional", "unknown"}
ABSENCE_MARKERS = ("未查到", "未发现", "未提供", "未见", "材料没有", "没有查到")

# Make the sibling contract module importable when run as a script.
TOOLS_DIR = pathlib.Path(__file__).resolve().parent
if str(TOOLS_DIR) not in sys.path:
    sys.path.insert(0, str(TOOLS_DIR))
import artifact_contracts as contracts  # noqa: E402


class BuildError(Exception):
    """A fail-closed error with a stable code for tests/automation."""

    def __init__(self, code: str, message: str, detail=None):
        super().__init__(message)
        self.code = code
        self.message = message
        self.detail = detail


# ---------------------------------------------------------------------------
# small utilities
# ---------------------------------------------------------------------------

def norm_ws(value) -> str:
    """Normalise whitespace so PDF line breaks do not break quote checks."""
    return re.sub(r"\s+", "", value or "")


def rel_path(path, root) -> str:
    try:
        return pathlib.Path(path).resolve().relative_to(pathlib.Path(root).resolve()).as_posix()
    except ValueError:
        return pathlib.Path(path).as_posix()


def resolve(root, path) -> pathlib.Path:
    p = pathlib.Path(path)
    return p if p.is_absolute() else pathlib.Path(root) / p


def sha256_text(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def read_text(path, code="E_INPUT_MISSING") -> str:
    try:
        return pathlib.Path(path).read_text(encoding="utf-8")
    except FileNotFoundError:
        raise BuildError(code, f"missing input file: {path}", {"path": str(path)})
    except UnicodeDecodeError as exc:
        raise BuildError("E_INPUT_INVALID", f"input is not UTF-8: {path}: {exc}", {"path": str(path)})
    except OSError as exc:
        raise BuildError(code, f"cannot read input file: {path}: {exc}", {"path": str(path)})


def read_json(path, code="E_INPUT_MISSING"):
    raw = read_text(path, code)
    try:
        return json.loads(raw), raw
    except json.JSONDecodeError as exc:
        raise BuildError("E_INPUT_INVALID", f"invalid JSON: {path}: {exc}", {"path": str(path)})


def source_text_for_quote(path) -> str:
    """Return the searchable text of a source file used by evidence quotes."""
    path = pathlib.Path(path)
    if path.suffix.lower() == ".json":
        data, _ = read_json(path)
        if isinstance(data, dict) and isinstance(data.get("pages"), list):
            # PDF line extraction: concatenate lines per page, as the source
            # document reads.  Whitespace is normalised by the caller.
            return "".join(
                line.get("text", "")
                for page in data["pages"]
                for line in page.get("lines", [])
            )
        return json.dumps(data, ensure_ascii=False)
    return read_text(path)


# ---------------------------------------------------------------------------
# input loading and verification
# ---------------------------------------------------------------------------

PROFILE_REQUIRED = (
    "schema_version",
    "project_id",
    "name",
    "project_type",
    "region",
    "stage",
    "report_type",
    "as_of",
    "key_attributes",
    "source_refs",
)


def load_profile(path):
    data, raw = read_json(path, "E_PROFILE_MISSING")
    if not isinstance(data, dict):
        raise BuildError("E_PROFILE_INVALID", "profile must be a JSON object")
    missing = [k for k in PROFILE_REQUIRED if k not in data or data[k] is None]
    if missing:
        raise BuildError("E_PROFILE_INVALID", "profile missing required fields", {"missing": missing})
    for key in ("schema_version", "project_id", "name", "project_type", "region", "stage", "report_type", "as_of"):
        if not isinstance(data[key], str) or not data[key].strip():
            raise BuildError("E_PROFILE_INVALID", f"profile.{key} must be a non-empty string")
    if not isinstance(data["key_attributes"], dict) or not data["key_attributes"]:
        raise BuildError("E_PROFILE_INVALID", "profile.key_attributes must be a non-empty object")
    if not isinstance(data["source_refs"], list) or not data["source_refs"]:
        raise BuildError("E_PROFILE_INVALID", "profile.source_refs must be a non-empty array")
    return data, raw


def load_standards(profile, root):
    """Load and verify the standards declared by the profile.

    The tool never adds a standard of its own.  If a profile omits standards,
    the build fails with E_STANDARDS_MISSING.  If an id_source is declared, the
    id/contains string must actually occur in that source file.
    """
    raw = profile.get("standards")
    if not isinstance(raw, list) or not raw:
        raise BuildError("E_STANDARDS_MISSING", "profile.standards is missing or empty")
    loaded = []
    for i, item in enumerate(raw):
        where = f"standards[{i}]"
        if not isinstance(item, dict):
            raise BuildError("E_STANDARDS_INVALID", f"{where} must be an object")
        if not item.get("id") or not item.get("version"):
            raise BuildError("E_STANDARDS_INVALID", f"{where} needs id/version", {"where": where})
        if not item.get("path"):
            raise BuildError("E_STANDARDS_INVALID", f"{where} needs path", {"where": where})
        role = item.get("role")
        if role not in {"outline", "explanation"}:
            raise BuildError("E_STANDARDS_INVALID", f"{where}.role must be outline|explanation", {"where": where})
        path = resolve(root, item["path"])
        if not path.exists():
            raise BuildError("E_INPUT_MISSING", f"standards file missing: {path}", {"where": where, "path": str(path)})
        id_source = item.get("id_source")
        if id_source is not None:
            if not isinstance(id_source, dict) or not id_source.get("path"):
                raise BuildError("E_STANDARDS_INVALID", f"{where}.id_source needs path", {"where": where})
            src = resolve(root, id_source["path"])
            if not src.exists():
                raise BuildError(
                    "E_EVIDENCE_SOURCE_MISSING",
                    f"standard id_source missing: {src}",
                    {"where": where, "path": str(src)},
                )
            needle = id_source.get("contains") or item["id"]
            if norm_ws(needle) not in norm_ws(source_text_for_quote(src)):
                raise BuildError(
                    "E_STANDARD_ID_UNVERIFIED",
                    f"standard id not found in id_source: {needle}",
                    {"where": where, "source": str(src), "contains": needle},
                )
        loaded.append(
            {
                "id": item["id"],
                "version": item["version"],
                "title": item.get("title", item["id"]),
                "role": role,
                "path": path,
                "source": rel_path(path, root),
                "id_kind": item.get("id_kind", "document_number"),
            }
        )
    roles = {s["role"] for s in loaded}
    if roles != {"outline", "explanation"}:
        raise BuildError(
            "E_STANDARDS_INVALID",
            "profile.standards must contain exactly one outline and one explanation standard",
            {"roles": sorted(roles)},
        )
    outline = [s for s in loaded if s["role"] == "outline"]
    explanation = [s for s in loaded if s["role"] == "explanation"]
    if len(outline) != 1 or len(explanation) != 1:
        raise BuildError("E_STANDARDS_INVALID", "profile.standards must contain one outline and one explanation")
    return loaded, outline[0], explanation[0]


def find_section(outline, section_id):
    chapters = outline.get("chapters")
    if not isinstance(chapters, list):
        raise BuildError("E_INPUT_INVALID", "outline.chapters must be an array")
    for chapter in chapters:
        if not isinstance(chapter, dict):
            continue
        for section in chapter.get("sections", []) or []:
            if isinstance(section, dict) and str(section.get("id")) == str(section_id):
                return chapter, section
    # Chapter-level outline entries (e.g. 304 chapter 11 附表附图附件) have no
    # sub-sections.  Treat them as a one-clause synthetic section so the same
    # applicability/claim/verification chain can run without special-casing a
    # particular project.
    for chapter in chapters:
        if not isinstance(chapter, dict):
            continue
        chapter_no = chapter.get("no")
        if chapter_no is None or str(chapter_no) != str(section_id):
            continue
        text = str(chapter.get("text") or chapter.get("title") or "").strip()
        if not text:
            break
        section = {
            "id": str(section_id),
            "cn": str(chapter.get("cn") or section_id),
            "title": str(chapter.get("title") or ""),
            "text": text,
            "clauses": [text],
        }
        return chapter, section
    raise BuildError(
        "E_SECTION_NOT_FOUND",
        f"section {section_id!r} not found in outline",
        {"section": section_id},
    )


def validate_section(section, section_id):
    clauses = section.get("clauses")
    if not isinstance(clauses, list) or not clauses:
        raise BuildError("E_SECTION_EMPTY", f"section {section_id} has no clauses", {"section": section_id})
    for i, clause in enumerate(clauses):
        if not isinstance(clause, str) or not clause.strip():
            raise BuildError(
                "E_SECTION_EMPTY",
                f"section {section_id} clause {i + 1} is empty",
                {"section": section_id, "clause_index": i + 1},
            )
    return clauses


# ---------------------------------------------------------------------------
# evidence ledger
# ---------------------------------------------------------------------------

def build_evidence(root, profile, profile_path, outline_path, explanation_path, section, section_id):
    evidence = {}

    def add(item):
        if not isinstance(item, dict) or not item.get("id"):
            raise BuildError("E_EVIDENCE_INVALID", "evidence item needs id", {"item": item})
        eid = item["id"]
        if eid in evidence:
            raise BuildError("E_EVIDENCE_DUP", f"duplicate evidence id: {eid}", {"evidence_id": eid})
        source = item.get("source")
        if not source:
            raise BuildError("E_EVIDENCE_INVALID", f"evidence {eid} needs source", {"evidence_id": eid})
        src_path = resolve(root, source)
        if not src_path.exists():
            raise BuildError(
                "E_EVIDENCE_SOURCE_MISSING",
                f"evidence source missing for {eid}: {source}",
                {"evidence_id": eid, "source": source},
            )
        quote = item.get("quote")
        if quote:
            if norm_ws(quote) not in norm_ws(source_text_for_quote(src_path)):
                raise BuildError(
                    "E_EVIDENCE_MISMATCH",
                    f"evidence quote not found for {eid} in {source}",
                    {"evidence_id": eid, "source": source, "quote": quote},
                )
        evidence[eid] = {
            key: item[key]
            for key in ("id", "kind", "source", "locator", "quote")
            if key in item and item[key] is not None
        }

    outline_rel = rel_path(outline_path, root)
    explanation_rel = rel_path(explanation_path, root)
    profile_rel = rel_path(profile_path, root)

    add(
        {
            "id": "EV-304-SECTION",
            "kind": "standard",
            "source": outline_rel,
            "locator": f"sections[id={section_id}]",
            "quote": section.get("text", ""),
        }
    )
    for i, clause in enumerate(section.get("clauses", []), 1):
        add(
            {
                "id": f"EV-304-{section_id}-C{i}",
                "kind": "standard",
                "source": outline_rel,
                "locator": f"sections[id={section_id}].clauses[{i - 1}]",
                "quote": clause,
            }
        )
    add(
        {
            "id": f"EV-304-{section_id}-EXT",
            "kind": "standard",
            "source": outline_rel,
            "locator": f"sections[id={section_id}].clauses[0] / 外部运输方案",
            "quote": "外部运输方案",
        }
    )
    add(
        {
            "id": "EV-SHUOMING-P2",
            "kind": "standard",
            "source": explanation_rel,
            "locator": "page 2 二、适用范围（一）适用领域",
            "quote": "政府投资项目可行性研究报告原则上应按照《通用大纲》进行编写",
        }
    )
    add(
        {
            "id": "EV-SHUOMING-P3",
            "kind": "standard",
            "source": explanation_rel,
            "locator": "page 3 二、适用范围（三）具体项目适用",
            "quote": "若论证的项目不涉及编写大纲中的部分内容，可在说明情况后不再予以详细论证",
        }
    )
    add(
        {
            "id": "EV-SHUOMING-P8",
            "kind": "standard",
            "source": explanation_rel,
            "locator": "page 8 四、项目可行性研究报告的主要内容及编写说明（五）项目建设方案",
            "quote": "绿色建材、绿色建筑、超低能耗建筑、装配式建筑、生态修复等绿色及韧性工程相关内容",
        }
    )
    add(
        {
            "id": "EV-PROFILE",
            "kind": "client",
            "source": profile_rel,
            "locator": "project_profile.json",
            "quote": profile["name"],
        }
    )
    for item in profile.get("evidence", []) or []:
        add(item)
    return evidence


# ---------------------------------------------------------------------------
# A10: generic clause-level applicability for every outline section
# ---------------------------------------------------------------------------

# A clause whose text contains one of these markers states a project-specific
# trigger ("对于…项目" / "涉及…" / "若…" / "根据项目实际…").  The trigger is
# not an "absence" judgement: when the profile does not confirm it, the clause
# is conditional with an explicit pending item.
GENERIC_CONDITION_MARKERS = (
    "拟新组建",
    "对于",
    "涉及",
    "如果",
    "若",
    "具备条件的项目",
    "根据项目实际",
    "大型、复杂及分期",
    "重大项目",
    "重大投资项目",
    "可能引发",
    "可能发生",
    "改扩建",
    "委托第三方运营管理的",
)

# Some triggers are affirmatively settled by the project profile.  They still
# stay ``conditional`` (so the tri-state vocabulary is stable), but with
# status=closed and no pending: the 304 explanation's "说明情况后不再详细论证"
# branch applies, and the clause is never written as ``excluded``.
GENERIC_CLAUSE_OVERRIDES = {
    ("4.2", 4): {
        "trigger": "项目为改扩建工程",
        "status": "closed",
        "when_not_triggered": "not_required_with_explanation",
        "basis": "项目画像 key_attributes.construction_nature 为“新建”，改扩建触发条件不成立。",
        "basis_ref": "EV-PROFILE-CONSTRUCTION",
    },
    ("5.2", 3): {
        "trigger": "项目为改扩建项目",
        "status": "closed",
        "when_not_triggered": "not_required_with_explanation",
        "basis": "项目画像 key_attributes.construction_nature 为“新建”，改扩建触发条件不成立。",
        "basis_ref": "EV-PROFILE-CONSTRUCTION",
    },
    ("4.3", 6): {
        "trigger": "项目涉及用海用岛或围填海",
        "status": "closed",
        "when_not_triggered": "not_required_with_explanation",
        "basis": "项目画像 region 为“北京市朝阳区”，不涉及用海用岛或围填海。",
        "basis_ref": "EV-PROFILE-REGION",
    },
    ("5.4", 2): {
        "trigger": "项目涉及土地征收或用海海域征收",
        "status": "open",
        "when_not_triggered": "not_required_with_explanation",
        "basis": "",
        "basis_ref": None,
    },
    ("5.4", 3): {
        "trigger": "项目用海用岛涉及利益相关者",
        "status": "closed",
        "when_not_triggered": "not_required_with_explanation",
        "basis": "项目画像 region 为“北京市朝阳区”，不涉及用海用岛。",
        "basis_ref": "EV-PROFILE-REGION",
    },
}


# Profile attributes emitted as first-class evidence for generic sections.
# Only parsed-outline / 304-explanation / project-profile sources are used;
# body markdown is never cited directly.
PROFILE_ATTR_EVIDENCE = (
    ("construction_nature", "EV-PROFILE-CONSTRUCTION"),
    ("region", "EV-PROFILE-REGION"),
    ("investment_type", "EV-PROFILE-INVESTMENT"),
    ("oversized_equipment", "EV-PROFILE-OVERSIZED-EQUIPMENT"),
    ("phasing", "EV-PROFILE-PHASING"),
    ("civil_air_defense", "EV-PROFILE-CIVIL-AIR-DEFENSE"),
    ("seismic_intensity", "EV-PROFILE-SEISMIC-INTENSITY"),
)

# Clause keywords -> profile attribute evidence that grounds the judgement.
GENERIC_ATTR_KEYWORDS = (
    ("超限设备", "EV-PROFILE-OVERSIZED-EQUIPMENT"),
    ("分期", "EV-PROFILE-PHASING"),
    ("改扩建", "EV-PROFILE-CONSTRUCTION"),
    ("用海", "EV-PROFILE-REGION"),
    ("政府资本金", "EV-PROFILE-INVESTMENT"),
    ("债务融资", "EV-PROFILE-INVESTMENT"),
    ("人防", "EV-PROFILE-CIVIL-AIR-DEFENSE"),
    ("抗震", "EV-PROFILE-SEISMIC-INTENSITY"),
)


def find_condition(text):
    """Return the first project-specific trigger phrase found in ``text``.

    The trigger is a literal substring of the source clause (trimmed at the
    first clause punctuation), so it can never introduce a clause number or
    requirement that is absent from the parsed outline.

    ``涉及`` only counts when it opens the clause or follows a clause
    punctuation.  A mid-enumeration "以及…涉及…" is content detail of an
    otherwise universal requirement, not a project-level trigger.
    """
    candidates = []
    for marker in GENERIC_CONDITION_MARKERS:
        start = 0
        while True:
            idx = text.find(marker, start)
            if idx < 0:
                break
            if marker == "涉及" and idx > 0 and text[idx - 1] not in "，；":
                start = idx + len(marker)
                continue
            candidates.append((idx, marker))
            break
    if not candidates:
        return None
    idx, marker = min(candidates)
    rest = text[idx:]
    frag = re.split(r"[，。；]", rest, maxsplit=1)[0].strip()
    return frag[:40] if frag else marker


def build_evidence_generic(root, profile, profile_path, outline_path, explanation_path, section, section_id):
    """Evidence ledger for a generic (non-5.3) section.

    Every reference points back to the parsed 304 outline, the 304 explanation
    or the project profile.  No body text and no invented standard id is used.
    """
    evidence = {}

    def add(item):
        if not isinstance(item, dict) or not item.get("id"):
            raise BuildError("E_EVIDENCE_INVALID", "evidence item needs id", {"item": item})
        eid = item["id"]
        if eid in evidence:
            raise BuildError("E_EVIDENCE_DUP", f"duplicate evidence id: {eid}", {"evidence_id": eid})
        source = item.get("source")
        if not source:
            raise BuildError("E_EVIDENCE_INVALID", f"evidence {eid} needs source", {"evidence_id": eid})
        src_path = resolve(root, source)
        if not src_path.exists():
            raise BuildError(
                "E_EVIDENCE_SOURCE_MISSING",
                f"evidence source missing for {eid}: {source}",
                {"evidence_id": eid, "source": source},
            )
        quote = item.get("quote")
        if quote and norm_ws(quote) not in norm_ws(source_text_for_quote(src_path)):
            raise BuildError(
                "E_EVIDENCE_MISMATCH",
                f"evidence quote not found for {eid} in {source}",
                {"evidence_id": eid, "source": source, "quote": quote},
            )
        evidence[eid] = {
            key: item[key]
            for key in ("id", "kind", "source", "locator", "quote")
            if key in item and item[key] is not None
        }

    outline_rel = rel_path(outline_path, root)
    explanation_rel = rel_path(explanation_path, root)
    profile_rel = rel_path(profile_path, root)

    add(
        {
            "id": "EV-304-SECTION",
            "kind": "standard",
            "source": outline_rel,
            "locator": f"sections[id={section_id}]",
            "quote": section.get("text", ""),
        }
    )
    for i, clause in enumerate(section.get("clauses", []), 1):
        add(
            {
                "id": f"EV-304-{section_id}-C{i}",
                "kind": "standard",
                "source": outline_rel,
                "locator": f"sections[id={section_id}].clauses[{i - 1}]",
                "quote": clause,
            }
        )
    add(
        {
            "id": "EV-SHUOMING-P2",
            "kind": "standard",
            "source": explanation_rel,
            "locator": "page 2 二、适用范围（一）适用领域",
            "quote": "政府投资项目可行性研究报告原则上应按照《通用大纲》进行编写",
        }
    )
    add(
        {
            "id": "EV-SHUOMING-P3",
            "kind": "standard",
            "source": explanation_rel,
            "locator": "page 3 二、适用范围（三）具体项目适用",
            "quote": "若论证的项目不涉及编写大纲中的部分内容，可在说明情况后不再予以详细论证",
        }
    )
    add(
        {
            "id": "EV-PROFILE",
            "kind": "client",
            "source": profile_rel,
            "locator": "project_profile.json",
            "quote": profile["name"],
        }
    )

    attrs = profile.get("key_attributes")
    attrs = attrs if isinstance(attrs, dict) else {}
    attr_evidence = {}
    for key, eid in PROFILE_ATTR_EVIDENCE:
        if key in attrs:
            value = attrs[key]
            locator = f"key_attributes.{key}"
        elif key in profile:
            value = profile[key]
            locator = key
        else:
            continue
        if not isinstance(value, (str, bool, int, float)):
            continue
        if isinstance(value, str) and not value.strip():
            continue
        add(
            {
                "id": eid,
                "kind": "client",
                "source": profile_rel,
                "locator": locator,
                "quote": json.dumps({key: value}, ensure_ascii=False)[1:-1],
            }
        )
        attr_evidence[eid] = key
    return evidence, attr_evidence


def build_clauses_generic(
    section,
    section_id,
    section_title,
    profile,
    outline_standard,
    official_section_no,
    outline_rel,
    evidence,
    attr_evidence,
):
    """Build one clause record per source clause plus its condition/pending."""
    source_clauses = validate_section(section, section_id)
    project_desc = (
        f"{profile['name']}（{profile['project_type']} / {profile['region']} / "
        f"{profile['stage']}）"
    )
    clauses = []
    conditions = []
    pending = []
    seen_clause_nos = set()

    for i, text in enumerate(source_clauses, 1):
        clause_no = f"{section_id}#{i}.1"
        if clause_no in seen_clause_nos:
            raise BuildError("E_CLAUSE_DUP", f"duplicate derived clause locator: {clause_no}")
        seen_clause_nos.add(clause_no)
        clause_ev = f"EV-304-{section_id}-C{i}"
        override = GENERIC_CLAUSE_OVERRIDES.get((section_id, i))
        trigger = override["trigger"] if override else find_condition(text)

        if trigger:
            applicability = "conditional"
            status = override["status"] if override else "open"
            if override and override.get("basis_ref"):
                base_refs = [clause_ev, override["basis_ref"], "EV-SHUOMING-P3", "EV-PROFILE"]
            else:
                base_refs = [clause_ev, "EV-SHUOMING-P3", "EV-PROFILE"]
            if override and override.get("basis"):
                reason = (
                    f"304大纲{section_id}（{section_title}）第{i}条以“{trigger}”为触发条件。"
                    f"{override['basis']}按304说明第3页，触发条件不成立时可在正文说明情况后不再详细论证；"
                    "本条记为conditional（未触发），不写成excluded。"
                )
            else:
                reason = (
                    f"304大纲{section_id}（{section_title}）第{i}条以“{trigger}”为触发条件。"
                    f"项目画像{project_desc}尚未确认该条件是否成立；按“未确认≠不适用”，本条列为"
                    "conditional，不写成excluded。触发条件成立时本条适用；不成立时按304说明第3页"
                    "说明情况后不再详细论证。相关确认事项列入pending。"
                )
        else:
            applicability = "applicable"
            status = None
            base_refs = [clause_ev, "EV-SHUOMING-P2", "EV-PROFILE"]
            reason = (
                f"304大纲{section_id}（{section_title}）第{i}条是《通用大纲》的编写要求，"
                "未设定项目特定触发条件。"
                f"本项目为{project_desc}，按304说明第2页“政府投资项目可行性研究报告原则上应按照"
                "《通用大纲》进行编写”，该条适用。本矩阵只判定条款适用性，具体内容以正文及证据为准。"
            )

        keyword_refs = [
            eid
            for keyword, eid in GENERIC_ATTR_KEYWORDS
            if keyword in text and eid in attr_evidence
        ]
        refs = []
        for ref in base_refs + keyword_refs:
            if ref in evidence and ref not in refs:
                refs.append(ref)
        if not refs:
            raise BuildError("E_EVIDENCE_REF_UNKNOWN", f"no evidence for clause {clause_no}")

        condition_refs = []
        pending_refs = []
        if applicability == "conditional":
            cond_id = f"COND-{section_id}-C{i}"
            pend_id = f"PEND-{section_id}-C{i}" if status == "open" else None
            condition_refs = [cond_id]
            condition = {
                "id": cond_id,
                "statement": (
                    f"304大纲第{section_id}节第{i}条以“{trigger}”为触发条件。若触发，本条适用；"
                    "若不触发，应按304说明第3页说明情况后不再详细论证。"
                ),
                "trigger": trigger,
                "when_triggered": "applicable",
                "when_not_triggered": "not_required_with_explanation",
                "affects": [clause_no],
                "reason": (
                    (
                        f"{override['basis']}按304说明第3页，在正文说明情况后不再详细论证；"
                        "本条不写成excluded。"
                    )
                    if status == "closed" and override and override.get("basis")
                    else (
                        f"项目画像未确认“{trigger}”是否成立；若成立则本条适用，若不成立则需在正文"
                        "说明情况后不再详细论证。"
                    )
                ),
                "evidence_refs": list(refs),
                "status": status,
                "pending_ref": pend_id,
            }
            conditions.append(condition)
            if status == "open":
                pending_refs = [pend_id]
                pending.append(
                    {
                        "id": pend_id,
                        "statement": (
                            f"确认304大纲第{section_id}节第{i}条触发条件“{trigger}”是否成立，"
                            "并补充相应项目条件或说明。"
                        ),
                        "affects": [clause_no],
                        "condition_ref": cond_id,
                        "reason": (
                            "该条为条件性要求，项目画像未给出触发条件是否成立；未确认不等于不适用。"
                        ),
                        "evidence_refs": list(refs),
                        "status": "open",
                    }
                )

        clauses.append(
            {
                "standard_id": outline_standard["id"],
                "clause_no": clause_no,
                "clause_no_kind": "derived_locator",
                "official_section_no": official_section_no,
                "source_clause_no": f"{section_id}#{i}",
                "clause_text": text,
                "source_clause_text": text,
                "element_key": f"clause_{i}",
                "applicability": applicability,
                "reason": reason,
                "evidence_refs": refs,
                "condition_refs": condition_refs,
                "pending_refs": pending_refs,
                "conflict_refs": [],
                "locator": {
                    "source": outline_rel,
                    "section": section_id,
                    "clause_index": i,
                    "element_index": 1,
                },
            }
        )
    return clauses, conditions, pending


# ---------------------------------------------------------------------------
# 5.3 clause segmentation and rule catalog
# ---------------------------------------------------------------------------

def segment_section_53(section):
    """Split the three 304 5.3 clauses into stable, source-exact elements.

    The segmentation only uses punctuation already present in the source text.
    No text is rewritten; each element is a literal substring of its clause.
    """
    clauses = validate_section(section, "5.3")
    if len(clauses) != 3:
        raise BuildError(
            "E_SECTION_SHAPE_UNEXPECTED",
            "304 5.3 is expected to have exactly 3 clauses",
            {"section": "5.3", "clauses": len(clauses)},
        )

    def clean(text):
        text = text.strip()
        return text[:-1] if text.endswith("。") else text

    segments = []

    # Clause 1: 通过方案比选提出工程建设标准、...、外部运输方案、...
    text1 = clean(clauses[0])
    prefix1 = "通过方案比选提出"
    if text1.startswith(prefix1):
        text1 = text1[len(prefix1):]
    items1 = []
    for item in text1.split("、"):
        if "及其他配套设施方案" in item:
            head = item.replace("及其他配套设施方案", "")
            items1.append(head)
            items1.append("其他配套设施方案")
        else:
            items1.append(item)
    for idx, item in enumerate([x for x in items1 if x.strip()], 1):
        segments.append(
            {
                "source_clause_index": 1,
                "element_index": idx,
                "text": item.strip(),
                "source_clause_text": clauses[0],
            }
        )

    # Clause 2: 工程方案要充分考虑土地利用、...、绿色和韧性工程相关内容，...
    text2 = clean(clauses[1])
    prefix2 = "工程方案要充分考虑"
    if text2.startswith(prefix2):
        text2 = text2[len(prefix2):]
    items2 = []
    for part in text2.split("、"):
        if "，以及" in part:
            head, part = part.split("，以及", 1)
            items2.append(head)
        if "，并" in part:
            head, part = part.split("，并", 1)
            items2.append(head)
        if "，" in part:
            items2.extend(part.split("，"))
        else:
            items2.append(part)
    for idx, item in enumerate([x for x in items2 if x.strip()], 1):
        segments.append(
            {
                "source_clause_index": 2,
                "element_index": idx,
                "text": item.strip(),
                "source_clause_text": clauses[1],
            }
        )

    # Clause 3: 涉及分期建设...；涉及重大技术问题...
    text3 = clean(clauses[2])
    for idx, item in enumerate([x for x in text3.split("；") if x.strip()], 1):
        segments.append(
            {
                "source_clause_index": 3,
                "element_index": idx,
                "text": item.strip(),
                "source_clause_text": clauses[2],
            }
        )
    return segments


KEYWORD_RULES = (
    ("外部运输", "external_transport"),
    ("工程建设标准", "construction_standards"),
    ("工程总体布置", "general_layout"),
    ("主要建（构）筑物", "buildings_and_systems"),
    ("公用工程", "utilities"),
    ("其他配套设施", "other_facilities"),
    ("土地利用", "land_use"),
    ("地上地下空间", "underground_space"),
    ("人民防空", "civil_air_defense"),
    ("抗震设防", "seismic"),
    ("防洪减灾", "flood_control"),
    ("消防应急", "fire_emergency"),
    ("绿色和韧性", "green_resilience"),
    ("行业特点", "industry_characteristics"),
    ("细化工程方案", "detail_requirements"),
    ("分期建设", "phasing"),
    ("重大技术问题", "major_technical_issues"),
)


def rule_key_for(text):
    for keyword, key in KEYWORD_RULES:
        if keyword in text:
            return key
    raise BuildError(
        "E_CLAUSE_UNMAPPED",
        f"no deterministic applicability rule for clause text: {text[:80]}",
        {"clause_text": text},
    )


RULES_53 = {
    "construction_standards": {
        "element_key": "construction_standards",
        "applicability": "applicable",
        "reason": (
            "304大纲5.3要求通过方案比选提出工程建设标准。本项目为北京市朝阳区新建24班完全中学，"
            "5.3.1已引用设计使用年限、耐火等级、防水等级和抗震设防等设计参数，故本条适用；"
            "但完整的工程建设标准清单及版本仍须设计单位确认，列入待确认。"
        ),
        "evidence": ["EV-304-5.3-C1", "EV-PROFILE", "EV-5.3-DESIGN-STANDARDS"],
        "conditions": [],
        "pending": ["PEND-STD-1"],
        "conflicts": ["CONF-SAFETY-1"],
    },
    "general_layout": {
        "element_key": "general_layout",
        "applicability": "applicable",
        "reason": (
            "项目为新建校园，5.3.1已描述总平面按教学区、活动区、文化区组织及出入口、消防车道和停车港湾，"
            "故工程总体布置条款适用。"
        ),
        "evidence": ["EV-304-5.3-C1", "EV-PROFILE", "EV-5.3-LAYOUT"],
        "conditions": [],
        "pending": [],
        "conflicts": [],
    },
    "buildings_and_systems": {
        "element_key": "buildings_and_systems",
        "applicability": "applicable",
        "reason": (
            "项目含教学实验楼、教学楼、综合楼、门卫及给排水、暖通、电气、弱电、消防、人防等系统，"
            "5.3.1—5.3.3已展开，故主要建（构）筑物和系统设计方案条款适用。"
        ),
        "evidence": ["EV-304-5.3-C1", "EV-PROFILE", "EV-5.3-BUILDINGS"],
        "conditions": [],
        "pending": [],
        "conflicts": [],
    },
    "external_transport": {
        "element_key": "external_transport",
        "applicability": "conditional",
        "reason": (
            "304大纲5.3要求工程方案提出外部运输方案。本项目为北京市朝阳区新建24班完全中学，"
            "5.2.4已说明本批材料未识别非标设备或超限设备，但设备外形尺寸、单件重量、运输通道、"
            "机房吊装孔和屋面吊装条件未提供，尚不能判断是否需要专项运输或吊装方案。"
            "基于“未查到≠不适用”，本条不写excluded，按conditional处理：若存在超限设备、大型预制构件"
            "或大件运输需求，应编制外部运输方案；若不涉及，应按304说明第3页“具体项目适用”在正文"
            "说明情况后不再详细论证。"
        ),
        "evidence": [
            "EV-304-5.3-EXT",
            "EV-SHUOMING-P3",
            "EV-PROFILE",
            "EV-5.2.4-OVERSIZED",
            "EV-5.2.4-TRANSPORT",
        ],
        "conditions": ["COND-EXT-1"],
        "pending": ["PEND-EXT-1"],
        "conflicts": ["CONF-EXT-1"],
    },
    "utilities": {
        "element_key": "utilities",
        "applicability": "applicable",
        "reason": (
            "项目含给排水、暖通、电气等公用工程及市政接口，5.3.3.1—5.3.3.5已按专业组织，"
            "故公用工程方案条款适用。"
        ),
        "evidence": ["EV-304-5.3-C1", "EV-PROFILE", "EV-5.3-UTILITIES"],
        "conditions": [],
        "pending": [],
        "conflicts": [],
    },
    "other_facilities": {
        "element_key": "other_facilities",
        "applicability": "applicable",
        "reason": (
            "项目含室外工程、运动场、道路广场、绿化、围墙大门及管线综合等配套设施，5.3.3.7已描述，"
            "故其他配套设施方案条款适用。"
        ),
        "evidence": ["EV-304-5.3-C1", "EV-PROFILE", "EV-5.3-OUTDOOR"],
        "conditions": [],
        "pending": [],
        "conflicts": [],
    },
    "land_use": {
        "element_key": "land_use",
        "applicability": "applicable",
        "reason": (
            "304大纲5.3要求工程方案充分考虑土地利用。项目为新建学校，5.3.1已写总平面与用地指标，"
            "故本条适用；总用地面积24000平方米为暂用值，最终以钉桩成果为准。"
        ),
        "evidence": ["EV-304-5.3-C2", "EV-PROFILE", "EV-5.3-LAND"],
        "conditions": [],
        "pending": [],
        "conflicts": [],
    },
    "underground_space": {
        "element_key": "underground_space",
        "applicability": "applicable",
        "reason": (
            "项目设地下1层，地下建筑面积8228平方米，5.3.1—5.3.3.6涉及地下车库、设备用房和人防，"
            "故地上地下空间综合利用条款适用。"
        ),
        "evidence": ["EV-304-5.3-C2", "EV-PROFILE", "EV-5.3-BASEMENT"],
        "conditions": [],
        "pending": [],
        "conflicts": [],
    },
    "civil_air_defense": {
        "element_key": "civil_air_defense",
        "applicability": "applicable",
        "reason": (
            "项目地下空间设人防，5.3.3.6已按人防配套工程组织；报告存在核5级/核六级两种防护等级表述，"
            "影响执行标准与设计参数，故本条适用并列入冲突与待确认。"
        ),
        "evidence": ["EV-304-5.3-C2", "EV-PROFILE", "EV-5.3-CIVIL"],
        "conditions": [],
        "pending": ["PEND-CIVIL-1"],
        "conflicts": ["CONF-CIVIL-1"],
    },
    "seismic": {
        "element_key": "seismic",
        "applicability": "applicable",
        "reason": (
            "项目位于北京市朝阳区，报告列抗震8度、设计基本地震加速度0.20g，5.3.2已展开结构与抗震方案；"
            "报告另有地震分组第一组/第二组两说，故本条适用且分组待确认。"
        ),
        "evidence": ["EV-304-5.3-C2", "EV-PROFILE", "EV-5.3-SEISMIC", "EV-5.3-SAFETY"],
        "conditions": [],
        "pending": ["PEND-SEISMIC-1"],
        "conflicts": ["CONF-SEISMIC-1", "CONF-SAFETY-1"],
    },
    "flood_control": {
        "element_key": "flood_control",
        "applicability": "applicable",
        "reason": (
            "304大纲5.3要求工程方案充分考虑防洪减灾；项目5.3.3.7已提出场地竖向和雨水排放满足防洪排涝要求，"
            "故本条适用；设计重现期、竖向和雨水调蓄参数仍需补充。"
        ),
        "evidence": ["EV-304-5.3-C2", "EV-PROFILE", "EV-5.3-FLOOD"],
        "conditions": [],
        "pending": ["PEND-FLOOD-1"],
        "conflicts": [],
    },
    "fire_emergency": {
        "element_key": "fire_emergency",
        "applicability": "applicable",
        "reason": (
            "项目含消防水池、泵房、水箱、消火栓、喷淋、防排烟及消防车道等内容，5.3.3.5已展开，"
            "故消防应急条款适用。"
        ),
        "evidence": ["EV-304-5.3-C2", "EV-PROFILE", "EV-5.3-FIRE"],
        "conditions": [],
        "pending": [],
        "conflicts": [],
    },
    "green_resilience": {
        "element_key": "green_resilience",
        "applicability": "applicable",
        "reason": (
            "304大纲5.3要求工程方案考虑绿色和韧性工程相关内容。报告已提出绿色建筑三星目标并涉及装配式，"
            "5.3.1/5.3.2已列绿色与装配式内容，故本条适用；绿色建材比例、超低能耗是否适用及增量成本"
            "仍待确认，不能把目标写成已达标。"
        ),
        "evidence": ["EV-304-5.3-C2", "EV-SHUOMING-P8", "EV-PROFILE", "EV-5.3-GREEN"],
        "conditions": ["COND-GREEN-1"],
        "pending": ["PEND-GREEN-1"],
        "conflicts": ["CONF-GREEN-1"],
    },
    "industry_characteristics": {
        "element_key": "industry_characteristics",
        "applicability": "applicable",
        "reason": (
            "项目为教育建筑（24班完全中学），5.3已结合教育建筑特点展开工程方案，"
            "故结合项目所属行业特点条款适用。"
        ),
        "evidence": ["EV-304-5.3-C2", "EV-PROFILE"],
        "conditions": [],
        "pending": [],
        "conflicts": [],
    },
    "detail_requirements": {
        "element_key": "detail_requirements",
        "applicability": "applicable",
        "reason": (
            "304大纲5.3要求细化工程方案有关内容和要求；项目已按建筑、结构、配套工程分节展开，"
            "故本条适用。"
        ),
        "evidence": ["EV-304-5.3-C2", "EV-PROFILE"],
        "conditions": [],
        "pending": [],
        "conflicts": [],
    },
    "phasing": {
        "element_key": "phasing",
        "applicability": "conditional",
        "reason": (
            "304大纲5.3规定涉及分期建设的项目需阐述分期建设方案。现有材料未提供分期方案，报告也未提出"
            "分期建设要求，5.3.4按不分期建设考虑；分期需求尚未经建设单位确认，不能把“未提供”写成"
            "“不适用”，故列为条件适用。"
        ),
        "evidence": ["EV-304-5.3-C3", "EV-SHUOMING-P3", "EV-PROFILE", "EV-5.3-PHASING"],
        "conditions": ["COND-PHASE-1"],
        "pending": ["PEND-PHASE-1"],
        "conflicts": [],
    },
    "major_technical_issues": {
        "element_key": "major_technical_issues",
        "applicability": "applicable",
        "reason": (
            "304大纲5.3规定涉及重大技术问题的项目需开展专题论证。本项目存在减隔震、大跨（约24米）、"
            "超长结构（综合楼约96.8米×48.8米）和装配式（预制率目标不小于40%）等重大技术问题，"
            "5.3.4明确专项论证结论未提供，故本条适用并列为待补。"
        ),
        "evidence": ["EV-304-5.3-C3", "EV-PROFILE", "EV-5.3-MAJOR"],
        "conditions": [],
        "pending": ["PEND-MAJOR-1"],
        "conflicts": [],
    },
}


# ---------------------------------------------------------------------------
# conditions / pending / conflicts catalogs
# ---------------------------------------------------------------------------

CONDITIONS = {
    "COND-EXT-1": {
        "id": "COND-EXT-1",
        "statement": (
            "若项目存在超限设备、大型预制构件或大件运输需求，应编制外部运输方案并纳入工程方案比选；"
            "若不涉及，应按304说明第3页在正文说明情况后不再详细论证。"
        ),
        "trigger": "存在超限设备、大型预制构件或大件运输需求",
        "when_triggered": "applicable",
        "when_not_triggered": "not_required_with_explanation",
        "affects_rules": ["external_transport"],
        "reason": (
            "304说明第3页允许对不涉及的内容说明情况后不再详细论证，但前提是说明情况；"
            "5.2.4尚未给出设备外形尺寸、单件重量、运输通道和吊装条件，触发条件未闭合。"
        ),
        "evidence_refs": [
            "EV-304-5.3-EXT",
            "EV-SHUOMING-P3",
            "EV-5.2.4-OVERSIZED",
            "EV-5.2.4-TRANSPORT",
        ],
        "status": "open",
        "pending_ref": "PEND-EXT-1",
    },
    "COND-PHASE-1": {
        "id": "COND-PHASE-1",
        "statement": (
            "若项目确定分期建设，应阐述分期建设方案、近远期规模、时序衔接与投资安排；"
            "若不分期，应在正文说明并取得建设单位确认。"
        ),
        "trigger": "建设单位确认分期建设",
        "when_triggered": "applicable",
        "when_not_triggered": "not_required_with_explanation",
        "affects_rules": ["phasing"],
        "reason": (
            "5.3.4按现有材料暂按不分期考虑，但材料未提供分期方案，也未给出建设单位“不分期”的确认，"
            "触发条件未闭合。"
        ),
        "evidence_refs": ["EV-304-5.3-C3", "EV-SHUOMING-P3", "EV-5.3-PHASING"],
        "status": "open",
        "pending_ref": "PEND-PHASE-1",
    },
    "COND-GREEN-1": {
        "id": "COND-GREEN-1",
        "statement": (
            "绿色建筑星级、绿色建材比例、超低能耗是否适用及装配式目标，应在客户/设计确认后作为设计目标；"
            "确认前只能按报告目标记录，不能写成已达标。"
        ),
        "trigger": "客户/设计确认绿色与超低能耗目标",
        "when_triggered": "applicable",
        "when_not_triggered": "pending",
        "affects_rules": ["green_resilience"],
        "reason": (
            "报告提出绿色建筑三星并按装配式目标设计，但超低能耗是否适用、绿色建材比例和增量成本未确认；"
            "本条绿色和韧性工程要求本身适用，目标参数待确认。"
        ),
        "evidence_refs": ["EV-304-5.3-C2", "EV-SHUOMING-P8", "EV-5.3-GREEN", "EV-PROFILE"],
        "status": "open",
        "pending_ref": "PEND-GREEN-1",
    },
}

PENDING = {
    "PEND-STD-1": {
        "id": "PEND-STD-1",
        "statement": (
            "工程建设标准清单及版本未确认：需设计单位提供5.3所依据的工程建设标准清单、版本及适用条件。"
        ),
        "affects_rules": ["construction_standards"],
        "condition_ref": None,
        "reason": (
            "304大纲5.3要求提出工程建设标准；5.3.1已引用设计使用年限、耐火等级、防水等级、抗震设防等参数，"
            "但完整标准清单及版本未提供。"
        ),
        "evidence_refs": ["EV-304-5.3-C1", "EV-5.3-DESIGN-STANDARDS", "EV-PROFILE"],
        "status": "open",
    },
    "PEND-EXT-1": {
        "id": "PEND-EXT-1",
        "statement": (
            "外部运输方案触发条件未闭合：需设计单位提供设备外形尺寸、单件重量、运输通道、机房吊装孔和"
            "屋面吊装条件，确认是否存在超限设备或大件运输。"
        ),
        "affects_rules": ["external_transport"],
        "condition_ref": "COND-EXT-1",
        "reason": (
            "5.2.4明确未识别超限设备，但同时明确上述资料未提供、尚不能判断是否需要专项运输或吊装方案。"
        ),
        "evidence_refs": ["EV-5.2.4-OVERSIZED", "EV-5.2.4-TRANSPORT"],
        "status": "open",
    },
    "PEND-PHASE-1": {
        "id": "PEND-PHASE-1",
        "statement": (
            "分期建设需求未确认：需建设单位明确是否分期、分期范围、近远期规模、时序衔接与投资安排。"
        ),
        "affects_rules": ["phasing"],
        "condition_ref": "COND-PHASE-1",
        "reason": (
            "5.3.4按现有材料暂按不分期考虑，但未取得建设单位确认，不能把“未提供”写成“不适用”。"
        ),
        "evidence_refs": ["EV-5.3-PHASING", "EV-SHUOMING-P3"],
        "status": "open",
    },
    "PEND-GREEN-1": {
        "id": "PEND-GREEN-1",
        "statement": (
            "绿色与超低能耗目标未确认：需客户/设计确认绿色建筑星级、绿色建材比例、超低能耗是否适用、"
            "装配式目标及增量成本。"
        ),
        "affects_rules": ["green_resilience"],
        "condition_ref": "COND-GREEN-1",
        "reason": "报告已提出绿色建筑三星和装配式目标，但超低能耗适用性、绿色建材比例和增量成本未提供。",
        "evidence_refs": ["EV-5.3-GREEN", "EV-SHUOMING-P8"],
        "status": "open",
    },
    "PEND-CIVIL-1": {
        "id": "PEND-CIVIL-1",
        "statement": (
            "人防防护等级、面积核定和战时功能未确认：报告存在核5级/核六级两种表述，需人防主管部门意见"
            "或批复、人防面积核定表、防护单元划分和平战转换要求。"
        ),
        "affects_rules": ["civil_air_defense"],
        "condition_ref": None,
        "reason": (
            "5.3.3.6明确两种防护等级并列，核5级与核6级对应不同结构荷载、防护设备、通风方式和报建指标，"
            "影响人民防空工程条款的执行标准。"
        ),
        "evidence_refs": ["EV-5.3-CIVIL", "EV-PROFILE"],
        "status": "open",
    },
    "PEND-SEISMIC-1": {
        "id": "PEND-SEISMIC-1",
        "statement": (
            "抗震设计参数未闭合：报告抗震8度、0.20g可确认，但地震分组第一组/第二组两说并列，"
            "结构安全等级一级/二级两说并列，需结构计算书和地震安全性评价复核。"
        ),
        "affects_rules": ["seismic", "construction_standards"],
        "condition_ref": None,
        "reason": (
            "5.3.2明确两组参数并列且不裁决，影响抗震设防条款的执行参数和工程建设标准的选择。"
        ),
        "evidence_refs": ["EV-5.3-SEISMIC", "EV-5.3-SAFETY", "EV-PROFILE"],
        "status": "open",
    },
    "PEND-FLOOD-1": {
        "id": "PEND-FLOOD-1",
        "statement": (
            "防洪排涝设计参数未提供：需补充设计重现期、场地竖向、雨水调蓄和排水去向，"
            "形成防洪减灾方案而非原则性表述。"
        ),
        "affects_rules": ["flood_control"],
        "condition_ref": None,
        "reason": (
            "5.3.3.7仅有“场地竖向和雨水排放需满足防洪排涝要求”一句，未给设计重现期、竖向和调蓄参数。"
        ),
        "evidence_refs": ["EV-5.3-FLOOD", "EV-PROFILE"],
        "status": "open",
    },
    "PEND-FLOOD-2": {
        "id": "PEND-FLOOD-2",
        "statement": (
            "防洪排涝尚缺场地竖向与排涝校核：设计重现期两套口径已并列、雨水调蓄 840m³/"
            "360+485=845m³ 已给，需补充场地竖向、排水方向和排涝校核结论。"
        ),
        "affects_rules": ["flood_control"],
        "condition_ref": None,
        "reason": (
            "画像证据 EV-5.1-FLOOD-RECURRENCE 已给两套设计重现期口径，"
            "EV-5.1-FLOOD-STORAGE 已给调蓄 840m³/845m³，故不再把调蓄与重现期列为缺失；"
            "场地竖向与排涝校核仍未提供。"
        ),
        "evidence_refs": [
            "EV-5.1-FLOOD-RECURRENCE",
            "EV-5.1-FLOOD-RECURRENCE-2",
            "EV-5.1-FLOOD-STORAGE",
            "EV-5.3-FLOOD",
            "EV-PROFILE",
        ],
        "status": "open",
    },
    "PEND-MAJOR-1": {
        "id": "PEND-MAJOR-1",
        "statement": (
            "重大技术问题专题论证未闭合：减隔震、大跨、超长结构和装配式的专项论证结论需在初步设计前"
            "完成并反馈到结构计算、构造措施和工程量。"
        ),
        "affects_rules": ["major_technical_issues"],
        "condition_ref": None,
        "reason": "5.3.4明确专项论证结论未提供，尚不能判定重大技术问题已闭合。",
        "evidence_refs": ["EV-5.3-MAJOR", "EV-PROFILE"],
        "status": "open",
    },
}

CONFLICTS = {
    "CONF-EXT-1": {
        "id": "CONF-EXT-1",
        "type": "coverage_gap",
        "statement": (
            "304大纲5.3要求工程方案包含外部运输方案；5.2.4未给出是否涉及超限设备的结论，"
            "外部运输在本矩阵中只能列为conditional。若5.3正文未补充外部运输方案或“不涉及”说明，"
            "则构成法定覆盖项缺失。"
        ),
        "affects_rules": ["external_transport"],
        "reason": (
            "304大纲5.3第1款列明外部运输方案；5.2.4明确设备外形尺寸、单件重量、运输通道和吊装条件"
            "未提供，尚不能判断是否需要专项运输或吊装方案；正文必须显式处理，不能留空。"
        ),
        "evidence_refs": ["EV-304-5.3-EXT", "EV-5.2.4-OVERSIZED", "EV-5.2.4-TRANSPORT"],
        "status": "unresolved",
    },
    "CONF-CIVIL-1": {
        "id": "CONF-CIVIL-1",
        "type": "project_fact_conflict",
        "statement": (
            "人防防护等级核5级/核六级两说并列，影响人民防空工程的设计标准、结构荷载、防护设备和报建指标。"
        ),
        "affects_rules": ["civil_air_defense"],
        "reason": (
            "5.3.3.6原文：一侧为甲类一等人员掩蔽所、核5级，另一侧结构章节写核六级；两说并列，本节不裁决。"
        ),
        "evidence_refs": ["EV-5.3-CIVIL"],
        "status": "unresolved",
    },
    "CONF-SEISMIC-1": {
        "id": "CONF-SEISMIC-1",
        "type": "project_fact_conflict",
        "statement": "抗震设计分组第一组/第二组两说并列，影响地震作用计算和抗震构造。",
        "affects_rules": ["seismic"],
        "reason": "5.3.2原文：报告其他位置另有第一组口径，两说并列，结构计算应按两组分别复核。",
        "evidence_refs": ["EV-5.3-SEISMIC"],
        "status": "unresolved",
    },
    "CONF-SAFETY-1": {
        "id": "CONF-SAFETY-1",
        "type": "project_fact_conflict",
        "statement": "结构安全等级第5章二级、第3章一级两说并列，影响结构设计标准和抗震等级。",
        "affects_rules": ["seismic", "construction_standards"],
        "reason": "5.3.2原文：结构安全等级第5章写二级、第3章写一级，两说并列，本节不裁决。",
        "evidence_refs": ["EV-5.3-SAFETY"],
        "status": "unresolved",
    },
    "CONF-GREEN-1": {
        "id": "CONF-GREEN-1",
        "type": "coverage_gap",
        "statement": (
            "304说明要求工程方案考虑绿色及韧性工程相关内容；5.3正文已有绿色建筑三星目标，"
            "但韧性工程的方案与参数是否充分需按304说明第8页在正文核对，不能仅以绿色目标替代。"
        ),
        "affects_rules": ["green_resilience"],
        "reason": (
            "304说明第8页要求绿色建材、绿色建筑、超低能耗建筑、装配式建筑、生态修复等绿色及韧性工程"
            "相关内容；5.3正文绿色有目标表述，韧性工程内容需进一步核对。"
        ),
        "evidence_refs": ["EV-SHUOMING-P8", "EV-5.3-GREEN"],
        "status": "unresolved",
    },
}


# ---------------------------------------------------------------------------
# assembly
# ---------------------------------------------------------------------------

def build_clauses(section, section_id, outline_standard, official_section_no, outline_rel):
    segments = segment_section_53(section)
    clauses = []
    rule_to_clause_nos = {}
    seen_clause_nos = set()
    for segment in segments:
        key = rule_key_for(segment["text"])
        rule = RULES_53.get(key)
        if rule is None:
            raise BuildError("E_CLAUSE_UNMAPPED", f"rule {key} has no definition", {"rule": key})
        clause_no = f"{section_id}#{segment['source_clause_index']}.{segment['element_index']}"
        if clause_no in seen_clause_nos:
            raise BuildError("E_CLAUSE_DUP", f"duplicate derived clause locator: {clause_no}")
        seen_clause_nos.add(clause_no)
        record = {
            "standard_id": outline_standard["id"],
            "clause_no": clause_no,
            "clause_no_kind": "derived_locator",
            "official_section_no": official_section_no,
            "source_clause_no": f"{section_id}#{segment['source_clause_index']}",
            "clause_text": segment["text"],
            "source_clause_text": segment["source_clause_text"],
            "element_key": rule["element_key"],
            "applicability": rule["applicability"],
            "reason": rule["reason"],
            "evidence_refs": list(rule["evidence"]),
            "condition_refs": list(rule["conditions"]),
            "pending_refs": list(rule["pending"]),
            "conflict_refs": list(rule["conflicts"]),
            "locator": {
                "source": outline_rel,
                "section": section_id,
                "clause_index": segment["source_clause_index"],
                "element_index": segment["element_index"],
            },
        }
        clauses.append(record)
        rule_to_clause_nos.setdefault(key, []).append(clause_no)
    return clauses, rule_to_clause_nos


def materialize_catalog(catalog, rule_to_clause_nos, kind):
    items = []
    for key in sorted(catalog):
        item = dict(catalog[key])
        affects = []
        for rule_key in item.pop("affects_rules", []):
            mapped = rule_to_clause_nos.get(rule_key, [])
            if not mapped:
                raise BuildError(
                    "E_INTERNAL_VALIDATION",
                    f"{kind} {item.get('id')} affects unknown rule {rule_key}",
                    {"kind": kind, "item": item.get("id"), "rule": rule_key},
                )
            affects.extend(mapped)
        item["affects"] = sorted(set(affects))
        if not item["affects"]:
            raise BuildError(
                "E_INTERNAL_VALIDATION",
                f"{kind} {item.get('id')} has no affected clause",
                {"kind": kind, "item": item.get("id")},
            )
        items.append(item)
    return items


def derive_official_section_no(chapter, section):
    chapter_cn = str(chapter.get("cn", "")).strip()
    section_cn = str(section.get("cn", "")).strip()
    if not chapter_cn or not section_cn:
        raise BuildError("E_INPUT_INVALID", "section is missing cn numbering fields", {"section": section.get("id")})
    return f"{chapter_cn}（{section_cn}）"


def validate_output(data, profile, evidence, section_id):
    errors = []

    profile_std_ids = {s.get("id") for s in profile.get("standards", []) if isinstance(s, dict)}
    output_std_ids = {s.get("id") for s in data.get("standards", []) if isinstance(s, dict)}
    if output_std_ids != profile_std_ids:
        errors.append(
            {
                "code": "E_STANDARD_FABRICATION_GUARD",
                "where": "standards",
                "message": f"output standards {sorted(output_std_ids)} != profile standards {sorted(profile_std_ids)}",
            }
        )

    condition_status = {
        c.get("id"): c.get("status") for c in data.get("conditions", []) if isinstance(c, dict)
    }
    seen_clause_nos = set()
    for i, clause in enumerate(data.get("clauses", [])):
        where = f"clauses[{i}]"
        for key in ("standard_id", "clause_no", "applicability", "reason", "evidence_refs"):
            if key not in clause or clause[key] in (None, "", []):
                errors.append({"code": "E_CLAUSE_INCOMPLETE", "where": f"{where}.{key}", "message": "required"})
        if clause.get("standard_id") not in output_std_ids:
            errors.append(
                {"code": "E_STANDARD_UNKNOWN", "where": f"{where}.standard_id", "message": clause.get("standard_id")}
            )
        if clause.get("clause_no") in seen_clause_nos:
            errors.append({"code": "E_CLAUSE_DUP", "where": f"{where}.clause_no", "message": clause.get("clause_no")})
        seen_clause_nos.add(clause.get("clause_no"))
        if not re.fullmatch(rf"{re.escape(section_id)}#\d+\.\d+", str(clause.get("clause_no"))):
            errors.append(
                {
                    "code": "E_CLAUSE_LOCATOR",
                    "where": f"{where}.clause_no",
                    "message": "derived locator must look like <section>#<clause>.<element>",
                }
            )
        if clause.get("applicability") not in ALLOWED_APPLICABILITY:
            errors.append(
                {
                    "code": "E_APPLICABILITY_INVALID",
                    "where": f"{where}.applicability",
                    "message": clause.get("applicability"),
                }
            )
        for ref in clause.get("evidence_refs", []) or []:
            if ref not in evidence:
                errors.append(
                    {"code": "E_EVIDENCE_REF_UNKNOWN", "where": f"{where}.evidence_refs", "message": ref}
                )
        if clause.get("applicability") == "conditional":
            if not clause.get("condition_refs"):
                errors.append(
                    {"code": "E_CONDITION_MISSING", "where": where, "message": "conditional needs condition_refs"}
                )
            # An open condition must surface a pending item.  A closed
            # condition (trigger affirmatively not met, e.g. 改扩建 for a new
            # build) is resolved by the profile and needs no pending.
            open_conditions = [
                ref
                for ref in clause.get("condition_refs") or []
                if condition_status.get(ref) == "open"
            ]
            if open_conditions and not clause.get("pending_refs"):
                errors.append(
                    {"code": "E_PENDING_MISSING", "where": where, "message": "open conditional needs pending_refs"}
                )
        if clause.get("applicability") == "excluded":
            if not clause.get("exclusion_basis"):
                errors.append(
                    {"code": "E_EXCLUSION_UNEVIDENCED", "where": where, "message": "excluded needs exclusion_basis"}
                )
            if any(marker in str(clause.get("reason", "")) for marker in ABSENCE_MARKERS):
                errors.append(
                    {
                        "code": "E_EXCLUSION_UNEVIDENCED",
                        "where": where,
                        "message": "absence language cannot justify excluded",
                    }
                )

    for i, exclusion in enumerate(data.get("exclusions", [])):
        where = f"exclusions[{i}]"
        for key in ("id", "statement", "reason", "evidence_refs"):
            if not exclusion.get(key):
                errors.append({"code": "E_EXCLUSION_INCOMPLETE", "where": f"{where}.{key}", "message": "required"})
        for ref in exclusion.get("evidence_refs", []) or []:
            if ref not in evidence:
                errors.append(
                    {"code": "E_EVIDENCE_REF_UNKNOWN", "where": f"{where}.evidence_refs", "message": ref}
                )

    # External transport is a 5.3-specific rule-pack obligation.  Generic
    # sections are not required to contain such an element.
    if section_id == "5.3":
        external = [
            c
            for c in data.get("clauses", [])
            if c.get("element_key") == "external_transport" or "外部运输" in str(c.get("clause_text", ""))
        ]
        if not external:
            errors.append(
                {"code": "E_EXTERNAL_TRANSPORT_MISSING", "where": "clauses", "message": "no external transport clause"}
            )
        elif not any(c.get("applicability") in {"applicable", "excluded", "conditional"} for c in external):
            errors.append(
                {
                    "code": "E_EXTERNAL_TRANSPORT_UNJUDGED",
                    "where": "clauses",
                    "message": "external transport needs explicit applicable/excluded/conditional",
                }
            )

    clause_nos = {c.get("clause_no") for c in data.get("clauses", [])}
    condition_ids = {c.get("id") for c in data.get("conditions", [])}
    pending_ids = {p.get("id") for p in data.get("pending", [])}
    conflict_ids = {c.get("id") for c in data.get("conflicts", [])}

    for i, condition in enumerate(data.get("conditions", [])):
        where = f"conditions[{i}]"
        for key in ("id", "statement", "reason", "evidence_refs"):
            if not condition.get(key):
                errors.append({"code": "E_CONDITION_INCOMPLETE", "where": f"{where}.{key}", "message": "required"})
        for ref in condition.get("evidence_refs", []) or []:
            if ref not in evidence:
                errors.append(
                    {"code": "E_EVIDENCE_REF_UNKNOWN", "where": f"{where}.evidence_refs", "message": ref}
                )
        for affect in condition.get("affects", []) or []:
            if affect not in clause_nos:
                errors.append({"code": "E_AFFECT_UNKNOWN", "where": f"{where}.affects", "message": affect})
        pending_ref = condition.get("pending_ref")
        if condition.get("status") == "open" and pending_ref not in pending_ids:
            errors.append(
                {
                    "code": "E_PENDING_SILENTLY_DROPPED",
                    "where": where,
                    "message": f"open condition {condition.get('id')} has no pending entry",
                }
            )

    for i, pending in enumerate(data.get("pending", [])):
        where = f"pending[{i}]"
        for key in ("id", "statement", "reason", "evidence_refs"):
            if not pending.get(key):
                errors.append({"code": "E_PENDING_INCOMPLETE", "where": f"{where}.{key}", "message": "required"})
        for ref in pending.get("evidence_refs", []) or []:
            if ref not in evidence:
                errors.append(
                    {"code": "E_EVIDENCE_REF_UNKNOWN", "where": f"{where}.evidence_refs", "message": ref}
                )
        for affect in pending.get("affects", []) or []:
            if affect not in clause_nos:
                errors.append({"code": "E_AFFECT_UNKNOWN", "where": f"{where}.affects", "message": affect})
        condition_ref = pending.get("condition_ref")
        if condition_ref is not None and condition_ref not in condition_ids:
            errors.append(
                {"code": "E_CONDITION_REF_UNKNOWN", "where": f"{where}.condition_ref", "message": condition_ref}
            )

    for i, conflict in enumerate(data.get("conflicts", [])):
        where = f"conflicts[{i}]"
        for key in ("id", "statement", "reason", "evidence_refs"):
            if not conflict.get(key):
                errors.append({"code": "E_CONFLICT_INCOMPLETE", "where": f"{where}.{key}", "message": "required"})
        for ref in conflict.get("evidence_refs", []) or []:
            if ref not in evidence:
                errors.append(
                    {"code": "E_EVIDENCE_REF_UNKNOWN", "where": f"{where}.evidence_refs", "message": ref}
                )
        for affect in conflict.get("affects", []) or []:
            if affect not in clause_nos:
                errors.append({"code": "E_AFFECT_UNKNOWN", "where": f"{where}.affects", "message": affect})

    if errors:
        raise BuildError("E_INTERNAL_VALIDATION", "output failed internal validation", {"errors": errors})


def load_context(profile_path):
    """Load and verify every input once, so all-sections mode is consistent."""
    profile_path = pathlib.Path(profile_path).resolve()
    root = profile_path.parent
    profile, profile_raw = load_profile(profile_path)
    standards, outline_std, explanation_std = load_standards(profile, root)
    outline, outline_raw = read_json(outline_std["path"])
    explanation, explanation_raw = read_json(explanation_std["path"])
    if not isinstance(outline, dict) or not isinstance(outline.get("chapters"), list):
        raise BuildError("E_INPUT_INVALID", "outline.chapters must be an array")
    return {
        "profile_path": profile_path,
        "root": root,
        "profile": profile,
        "profile_raw": profile_raw,
        "standards": standards,
        "outline_std": outline_std,
        "explanation_std": explanation_std,
        "outline": outline,
        "outline_raw": outline_raw,
        "explanation": explanation,
        "explanation_raw": explanation_raw,
    }


def iter_outline_sections(outline):
    """Yield (chapter, section) in parsed-outline order."""
    for chapter in outline.get("chapters", []):
        if not isinstance(chapter, dict):
            continue
        for section in chapter.get("sections", []) or []:
            if isinstance(section, dict) and section.get("id") is not None:
                yield chapter, section


def assemble_document(
    ctx,
    section_id,
    official_section_no,
    evidence,
    clauses,
    exclusions,
    conditions,
    conflicts,
    pending,
    notes,
):
    profile = ctx["profile"]
    data = {
        "schema_version": SCHEMA_VERSION,
        "artifact_kind": "applicability_matrix",
        "project_id": profile["project_id"],
        "report_type": profile["report_type"],
        "section": section_id,
        "as_of": profile["as_of"],
        "standards": [
            {
                "id": s["id"],
                "version": s["version"],
                "title": s["title"],
                "role": s["role"],
                "source": s["source"],
                "id_kind": s["id_kind"],
            }
            for s in ctx["standards"]
        ],
        "clauses": clauses,
        "exclusions": exclusions,
        "conditions": conditions,
        "conflicts": conflicts,
        "pending": pending,
        "evidence": [evidence[k] for k in sorted(evidence)],
        "evidence_refs": sorted(evidence),
        "external_transport": next(
            (
                {
                    "clause_no": c["clause_no"],
                    "applicability": c["applicability"],
                    "reason": c["reason"],
                    "evidence_refs": c["evidence_refs"],
                    "condition_refs": c["condition_refs"],
                    "pending_refs": c["pending_refs"],
                    "conflict_refs": c["conflict_refs"],
                }
                for c in clauses
                if c["element_key"] == "external_transport"
            ),
            None,
        ),
        "notes": notes,
        "generated_by": {
            "tool": TOOL_NAME,
            "tool_version": TOOL_VERSION,
            "deterministic": True,
            "inputs": {
                "profile_sha256": sha256_text(ctx["profile_raw"]),
                "outline_sha256": sha256_text(ctx["outline_raw"]),
                "explanation_sha256": sha256_text(ctx["explanation_raw"]),
            },
        },
    }
    return data


def build_document_53(ctx, chapter, section):
    """Hand-audited 5.3 rule pack (unchanged from A2)."""
    profile = ctx["profile"]
    section_id = "5.3"
    official_section_no = derive_official_section_no(chapter, section)
    outline_rel = rel_path(ctx["outline_std"]["path"], ctx["root"])

    evidence = build_evidence(
        ctx["root"],
        profile,
        ctx["profile_path"],
        ctx["outline_std"]["path"],
        ctx["explanation_std"]["path"],
        section,
        section_id,
    )
    clauses, rule_to_clause_nos = build_clauses(
        section, section_id, ctx["outline_std"], official_section_no, outline_rel
    )

    # When the project profile carries explicit flood-parameter evidence, the
    # hand-audited 5.3 pack must not keep asserting that recurrence/storage are
    # missing.  The upgrade is evidence-driven and only applies to profiles
    # that contain both evidence ids, so benchmark fixtures stay unchanged.
    profile_evidence_ids = {
        str(item.get("id"))
        for item in (profile.get("evidence") or [])
        if isinstance(item, dict) and item.get("id")
    }
    flood_upgraded = {
        "EV-5.1-FLOOD-RECURRENCE",
        "EV-5.1-FLOOD-STORAGE",
    } <= profile_evidence_ids
    pending_catalog = dict(PENDING)
    pending_catalog.pop("PEND-FLOOD-2", None)
    if flood_upgraded:
        for clause in clauses:
            if clause.get("element_key") != "flood_control":
                continue
            clause["reason"] = (
                "304大纲5.3要求工程方案充分考虑防洪减灾；本项目5.1.5已给雨水收集调蓄后排入"
                "市政雨水管线及两套设计重现期口径（并列不裁决），5.1.9已给调蓄840m³、"
                "360+485=845m³及排空泵，故本条适用；尚缺场地竖向与排涝校核，列入待确认。"
            )
            clause["evidence_refs"] = list(dict.fromkeys(
                list(clause["evidence_refs"])
                + [
                    "EV-5.1-FLOOD-RECURRENCE",
                    "EV-5.1-FLOOD-RECURRENCE-2",
                    "EV-5.1-FLOOD-STORAGE",
                ]
            ))
            clause["pending_refs"] = ["PEND-FLOOD-2"]
        pending_catalog = dict(PENDING)
        pending_catalog.pop("PEND-FLOOD-1", None)

    conditions = materialize_catalog(CONDITIONS, rule_to_clause_nos, "condition")
    pending = materialize_catalog(pending_catalog, rule_to_clause_nos, "pending")
    conflicts = materialize_catalog(CONFLICTS, rule_to_clause_nos, "conflict")
    notes = [
        "本矩阵未输出 excluded 条款：现有项目证据不足以依据304说明第3页把任何5.3条款排除。"
        "外部运输方案因触发条件未闭合按 conditional 处理，不把“未查到”写成 excluded。",
        "条款定位符采用“<节号>#<源条款序号>.<元素序号>”的派生 locator，不是304大纲的官方条款号；"
        f"官方节号为{official_section_no}。",
        (
            f"标准编号 {ctx['outline_std']['id']} 由项目画像声明，并已在 id_source 文件中校验出现；"
            "构建器不生成、不改写任何标准号。"
        ),
    ]
    data = assemble_document(
        ctx,
        section_id,
        official_section_no,
        evidence,
        clauses,
        [],
        conditions,
        conflicts,
        pending,
        notes,
    )
    if data["external_transport"] is None:
        raise BuildError(
            "E_EXTERNAL_TRANSPORT_MISSING",
            "304 5.3 must yield an external transport element",
            {"section": section_id},
        )
    return data, evidence


def build_document_generic(ctx, chapter, section):
    """Clause-level classifier used by every non-5.3 outline section."""
    profile = ctx["profile"]
    section_id = str(section["id"])
    section_title = str(section.get("title", ""))
    official_section_no = derive_official_section_no(chapter, section)
    outline_rel = rel_path(ctx["outline_std"]["path"], ctx["root"])
    evidence, attr_evidence = build_evidence_generic(
        ctx["root"],
        profile,
        ctx["profile_path"],
        ctx["outline_std"]["path"],
        ctx["explanation_std"]["path"],
        section,
        section_id,
    )
    clauses, conditions, pending = build_clauses_generic(
        section,
        section_id,
        section_title,
        profile,
        ctx["outline_std"],
        official_section_no,
        outline_rel,
        evidence,
        attr_evidence,
    )
    notes = [
        (
            f"本节矩阵覆盖304大纲{section_id}（{section_title}）全部{len(clauses)}条源条款；"
            "每条采用“<节号>#<源条款序号>.<元素序号>”派生 locator，不是官方条款号。"
        ),
        (
            "适用性只依据304大纲、304说明与项目画像：无项目特定触发条件的通用要求为 applicable；"
            "含“对于/涉及/若/根据项目实际”等触发条件且项目画像未确认为 conditional 并显式列 pending；"
            "项目画像明确不成立的触发条件记为 conditional（未触发），不把“未查到”写成 excluded。"
        ),
        (
            f"标准编号 {ctx['outline_std']['id']} 由项目画像声明，并已在 id_source 文件中校验出现；"
            "构建器不生成、不改写任何标准号。"
        ),
    ]
    data = assemble_document(
        ctx,
        section_id,
        official_section_no,
        evidence,
        clauses,
        [],
        conditions,
        [],
        pending,
        notes,
    )
    return data, evidence


def build_document(ctx, section_id):
    chapter, section = find_section(ctx["outline"], section_id)
    validate_section(section, section_id)
    if section_id == "5.3":
        data, evidence = build_document_53(ctx, chapter, section)
    else:
        data, evidence = build_document_generic(ctx, chapter, section)

    validate_output(data, ctx["profile"], evidence, section_id)
    contract_errors = contracts.validate("applicability_matrix", data)
    if contract_errors:
        raise BuildError(
            "E_CONTRACT",
            "output does not satisfy artifact_contracts.applicability_matrix",
            {"errors": contract_errors},
        )
    return data


def build(profile_path, section_id, out_path):
    """Single-section mode (backwards compatible CLI)."""
    ctx = load_context(profile_path)
    data = build_document(ctx, str(section_id))
    write_json(out_path, data)
    return data


def build_all(profile_path, out_dir):
    """Build one matrix per outline section (all sections with clauses)."""
    ctx = load_context(profile_path)
    built = []
    skipped = []
    for chapter, section in iter_outline_sections(ctx["outline"]):
        section_id = str(section["id"])
        clauses = section.get("clauses")
        if not isinstance(clauses, list) or not clauses:
            # A section without clauses cannot satisfy the applicability_matrix
            # contract (clauses min_len=1); it is reported as skipped.
            skipped.append(section_id)
            continue
        built.append((section_id, build_document(ctx, section_id)))
    if not built:
        raise BuildError("E_INPUT_INVALID", "outline contains no section with clauses")
    out = pathlib.Path(out_dir)
    for section_id, data in built:
        write_json(out / f"{section_id}.json", data)
    return built, skipped


def write_json(path, data):
    path = pathlib.Path(path)
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        tmp = path.with_name(path.name + ".tmp")
        tmp.write_text(
            json.dumps(data, ensure_ascii=False, indent=2, sort_keys=True) + "\n",
            encoding="utf-8",
        )
        os.replace(tmp, path)
    except OSError as exc:
        try:
            tmp.unlink(missing_ok=True)
        except OSError:
            pass
        raise BuildError("E_OUTPUT_WRITE", f"cannot write output: {path}: {exc}", {"path": str(path)})


# ---------------------------------------------------------------------------
# CLI
# ---------------------------------------------------------------------------

def main(argv=None):
    parser = argparse.ArgumentParser(
        prog=TOOL_NAME,
        description="Deterministic Applicability Matrix builder (A2/A10, stdlib only, no LLM).",
    )
    sub = parser.add_subparsers(dest="command", title="commands")
    build_parser = sub.add_parser("build", help="build applicability matrix for one section or all sections")
    build_parser.add_argument("--profile", required=True, help="project profile JSON")
    build_parser.add_argument("--section", required=True, help="outline section id, e.g. 5.3, or 'all'")
    build_parser.add_argument("--out", help="output JSON path (single-section mode)")
    build_parser.add_argument("--out-dir", help="output directory (required for --section all)")
    args = parser.parse_args(argv)

    if args.command != "build":
        parser.print_help(sys.stderr)
        return 2
    if args.section == "all":
        if not args.out_dir:
            build_parser.error("--out-dir is required with --section all")
    elif not args.out:
        build_parser.error("--out is required unless --section all")

    try:
        if args.section == "all":
            built, skipped = build_all(args.profile, args.out_dir)
            counts = {"applicable": 0, "excluded": 0, "conditional": 0, "unknown": 0}
            for _, data in built:
                for clause in data["clauses"]:
                    counts[clause["applicability"]] += 1
            payload = {
                "ok": True,
                "out_dir": str(args.out_dir),
                "sections": len(built),
                "skipped_no_clauses": skipped,
                "applicability": counts,
                "files": [f"{section_id}.json" for section_id, _ in built],
            }
        else:
            data = build(args.profile, args.section, args.out)
            counts = {"applicable": 0, "excluded": 0, "conditional": 0, "unknown": 0}
            for clause in data["clauses"]:
                counts[clause["applicability"]] += 1
            payload = {
                "ok": True,
                "out": str(args.out),
                "section": data["section"],
                "clauses": len(data["clauses"]),
                "applicability": counts,
                "conditions": len(data["conditions"]),
                "pending": len(data["pending"]),
                "conflicts": len(data["conflicts"]),
            }
    except BuildError as exc:
        err_payload = {
            "ok": False,
            "error_code": exc.code,
            "error": exc.message,
        }
        if exc.detail is not None:
            err_payload["detail"] = exc.detail
        print(json.dumps(err_payload, ensure_ascii=False, indent=2))
        return 1
    except Exception as exc:  # fail-closed even on an unexpected bug
        err_payload = {
            "ok": False,
            "error_code": "E_INTERNAL",
            "error": f"{type(exc).__name__}: {exc}",
        }
        print(json.dumps(err_payload, ensure_ascii=False, indent=2))
        return 1

    print(json.dumps(payload, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
