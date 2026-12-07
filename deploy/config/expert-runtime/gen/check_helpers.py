#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Shared deterministic helpers for gen/self_check.py and gen/audit_precheck.py.

Kept separate so the two scripts cannot drift on:
  * gate severity mapping (advisory must stay advisory);
  * conflict-candidate token extraction (short values such as 2年/5年 must work);
  * citation regexes (GB/T, JGJ, DB11/T, tables/figures);
  * section-reference detection (5.1.5 must not be treated as an unsourced number).
"""
import re

# ---------------------------------------------------------------------------
# registry gates
# ---------------------------------------------------------------------------

def gate_severity(level, blocker_label="blocker", candidate_label=None):
    """Map a registry gate level to a finding level.

    A gate's declared level is authoritative: only `blocker` may become a
    blocker/candidate-blocker; `major` stays major; everything else (including
    `advisory` and `hint`) stays advisory.  The old code folded every
    non-blocker gate into major/candidate-blocker.
    """
    value = str(level or "advisory").strip().lower()
    if value == "blocker":
        return candidate_label or blocker_label
    if value == "major":
        return "major"
    return "advisory"


# ---------------------------------------------------------------------------
# citations
# ---------------------------------------------------------------------------

# A standard / document citation that excuses the number in the same segment.
CITE_RE = re.compile(
    r"〔P-[0-9a-f]+〕"
    r"|〔\d{4}〕\s*\d+\s*号"
    r"|[一-龥]{0,10}〔\d{4}〕\d+号"
    r"|(?:GB(?:/T)?|GBJ|JGJ|CJJ|CJ/T|DB\d+(?:/T)?|T/CECS|ISO|IEC|建标|建办标)"
    r"\s?\d{2,6}(?:\s*[-—–]\s*\d{4})?"
    r"|批次-\d+#\d+"
    r"|(?:附)?表\s?[A-Z]?\d+(?:[-—–]\d+)?"
    r"|图\s?\d+(?:[-—–]\d+)?"
)


# ---------------------------------------------------------------------------
# section references
# ---------------------------------------------------------------------------

# Number-like token with at least one dot: 5.1, 5.1.5, 5.3.3.7, 31.84.
# Bounded so 27428.57 is not split into a fake section reference.
SECTION_TOKEN_RE = re.compile(r"(?<![\d.])\d{1,2}(?:\.\d{1,3}){1,3}(?![\d.])")

SECTION_BEFORE_RE = re.compile(r"(?:见|第|按|在|依|据|如|查|参见|详见|见第|依照)\s*$")
SECTION_AFTER_RE = re.compile(r"^\s*(?:节|条|款|章|表|图|项|目|式)")


def section_ref_spans(text):
    """Return [(start, end)] spans that are section/table-style references.

    A token with two or more dots (5.1.5) is always a section reference.  A
    one-dot token (5.1) counts only when a cue word/character is adjacent.
    Decimals such as 31.84% are therefore not swallowed.
    """
    spans = []
    if not isinstance(text, str) or not text:
        return spans
    for match in SECTION_TOKEN_RE.finditer(text):
        token = match.group(0)
        dots = token.count(".")
        before = text[max(0, match.start() - 12):match.start()]
        after = text[match.end():match.end() + 4]
        boundary_before = match.start() == 0 or text[match.start() - 1] in "。；，、：（）【】 \n\t"
        # 5.1已按专业提取 / 5.1对应小节: one-dot ref at a sentence boundary
        # followed by Chinese text.  Ratios (0.8、) and percentages (31.84%)
        # do not match because the next character is punctuation/unit.
        at_sentence_ref = (
            dots == 1
            and boundary_before
            and bool(re.match(r"^[一-龥]", after))
        )
        if dots >= 2 or SECTION_BEFORE_RE.search(before) or SECTION_AFTER_RE.search(after) or at_sentence_ref:
            spans.append((match.start(), match.end()))
    return spans


def overlaps(spans, start, end):
    return any(start < span_end and end > span_start for span_start, span_end in spans)


# ---------------------------------------------------------------------------
# P4 silent-fill scan
# ---------------------------------------------------------------------------

PLAIN_QTY_RE = re.compile(r"\d+(?:\.\d+)?")


def silent_fill_numbers(paras, source_text):
    """Return [(number, segment)] for numbers with no evident source/citation.

    Section references are removed by span, not by an accidental `v in source`
    hit.  Citations are recognized by CITE_RE (GB/T, JGJ, tables, doc numbers).
    """
    findings = []
    for para in paras:
        ref_spans = section_ref_spans(para)
        for match in PLAIN_QTY_RE.finditer(para):
            value = match.group(0)
            if len(value) < 3:
                continue
            if overlaps(ref_spans, match.start(), match.end()):
                continue
            if value in source_text:
                continue
            segment = para[max(0, match.start() - 40):match.end() + 40]
            if CITE_RE.search(segment):
                continue
            if re.match(r"^(19|20)\d{2}$", value):
                continue
            if re.match(rf"{re.escape(value)}\s*号", segment) or "大纲" in segment or "规范" in segment:
                continue
            if "=" in segment or "推算" in segment or "合计" in segment or "之和" in segment:
                continue
            findings.append((value, segment))
    return findings


# ---------------------------------------------------------------------------
# conflict candidates
# ---------------------------------------------------------------------------

# Longest units first, so 个月 wins over 个 and 立方米 wins over 米.
_UNITS = sorted(
    (
        "个月", "立方米", "平方米", "m³", "m3", "m2", "㎡", "万元", "亿元",
        "kWh", "kW", "元", "%", "年", "人", "个", "班", "台", "套", "米",
        "m", "吨", "间", "层",
    ),
    key=len,
    reverse=True,
)
UNIT_TOKEN_RE = re.compile(
    r"(?<![\d.])(\d+(?:\.\d+)?)\s*(%s)(?![\d])" % "|".join(re.escape(unit) for unit in _UNITS)
)
PLAIN_NUMBER_RE = re.compile(r"(?<![\d.])\d+(?:\.\d+)?(?![\d.])")
YEAR_RE = re.compile(r"^(?:19|20)\d{2}$")


def normalize_ws(value):
    return re.sub(r"\s+", "", value or "")


def conflict_tokens(candidates):
    """One representative token per candidate side.

    Prefer a value carrying a unit (`2年`, `5年`, `840m³`, `30%`), which fixes
    the old `len(number) >= 3` filter that discarded short values.  Plain
    numbers without a unit must be at least 3 digits to avoid matching random
    prose numbers; if no such number exists, that side is left to semantic
    review instead of producing a false machine finding.
    """
    tokens = []
    for candidate in candidates or []:
        value = candidate.get("value") if isinstance(candidate, dict) else candidate
        text = normalize_ws(str(value))
        if not text:
            continue
        unit_match = UNIT_TOKEN_RE.search(text)
        if unit_match:
            token = unit_match.group(1) + unit_match.group(2)
        else:
            numbers = [n for n in PLAIN_NUMBER_RE.findall(text) if not YEAR_RE.match(n)]
            numbers = [n for n in numbers if len(n) >= 3]
            if not numbers:
                continue
            token = numbers[0]
        if token not in tokens:
            tokens.append(token)
    return tokens


def conflict_hit(token, body):
    """Boundary match of a token in whitespace-normalized body text.

    If the candidate token carries a unit (7642.54㎡) but the body writes the
    number without that unit (7642.54÷24000), fall back to the bare number when
    it is at least 3 digits.  Short unit-less numbers are not used as fallbacks
    because "2" would match unrelated prose.
    """
    token = normalize_ws(token)
    if not token:
        return False
    body_norm = normalize_ws(body)
    pattern = r"(?<![\d.])" + re.escape(token) + r"(?![\d.])"
    if re.search(pattern, body_norm) is not None:
        return True
    match = re.match(r"^(\d+(?:\.\d+)?)(.+)$", token)
    if match and len(match.group(1)) >= 3:
        bare = r"(?<![\d.])" + re.escape(match.group(1)) + r"(?![\d.])"
        return re.search(bare, body_norm) is not None
    return False


def conflict_hit_count(candidates, body):
    tokens = conflict_tokens(candidates)
    return sum(1 for token in tokens if conflict_hit(token, body)), len(tokens)
