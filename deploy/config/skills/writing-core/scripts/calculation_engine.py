#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Deterministic calculation engine (A3).

Pure Python standard library. No LLM, no network, no third-party packages.

Design contract
---------------
* Analysis decides *what* to calculate and supplies ``formula_id``,
  ``inputs[]`` (name/value/unit/source_ref) and top-level ``source_refs``.
* This engine owns *how* the number is produced: every formula is registered
  explicitly, all inputs are validated before any arithmetic runs, and any
  missing / inconsistent / untraceable input makes the result ``blocked``.
* A blocked or errored result is never reported as ``ok``. The CLI exits 1
  unless ``status == "ok"``.

Registered formulas
-------------------
* Base: ``sum``, ``difference``, ``ratio``, ``percentage``, ``unit_convert``.
* Feasibility-study formulas (A11):

  - ``investment_total``: engineering cost + other cost + contingency, with
    every component in exactly the requested currency unit.
  - ``unit_cost``: total investment / gross floor area.  The requested output
    unit fixes an explicit compound unit (``元/m2``, ``万元/m2``, ``元/ha``,
    ``万元/ha``); inputs are converted only to those declared sub-units.
  - ``simple_payback``: total investment / annual net income, result in
    ``年``; both inputs must share one currency unit and net income > 0.
  - ``npv``: ``sum CF_t / (1+r)^t`` with a ``rate`` input in ``%`` and a
    contiguous cash-flow series ``cf_0 .. cf_n`` in one currency unit.
  - ``irr``: the discount rate where NPV = 0, solved by deterministic
    bisection over a contiguous ``cf_0 .. cf_n`` series.  Non-conventional
    (more than one sign change) or rootless series are ``blocked``.

No default value, default period, default rate, or implicit cash-flow year is
ever invented.  Missing years, inconsistent units, zero denominators and
rootless/ambiguous IRR problems are reported as ``blocked``.

Output shape follows ``TOOLS/artifact_contracts.py`` ``calculation_result``:

    schema_version, project_id, calculation_id, formula_id, inputs, unit,
    status (ok|blocked|error), output/substitution (ok only), errors,
    source_refs.

The engine never invents a default unit, default value, default source
reference, or an implicit unit conversion. Sums and differences require all
input units to be exactly equal to the result unit; ratio inputs must share
one unit; ``unit_convert`` only accepts units present in ``UNIT_FACTORS``;
``unit_cost`` converts currency/area inputs only into the sub-units explicitly
named by the requested compound output unit.
"""
import argparse
import hashlib
import importlib.util
import json
import math
import os
import pathlib
import sys
from dataclasses import dataclass
from decimal import Decimal, ROUND_HALF_UP, localcontext
from typing import Callable, Dict, List, Optional, Tuple


def _load_contracts():
    """Load the sibling artifact_contracts.py by path.

    Loading by path (instead of a plain import) keeps ``--out`` contract gating
    working when the CLI is invoked from another working directory, including
    ``python3 -I``. If the module cannot be loaded, the engine still calculates
    but refuses to write artifacts (fail-closed).
    """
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


_contracts = _load_contracts()

SCHEMA_VERSION = "1.0"
STATUS_OK = "ok"
STATUS_BLOCKED = "blocked"
STATUS_ERROR = "error"

# Deterministic rounding policy, part of each formula definition.
RATIO_QUANTUM = Decimal("0.000001")      # 6 decimal places
PERCENT_QUANTUM = Decimal("0.0001")      # 4 decimal places
MONEY_QUANTUM = Decimal("0.01")          # 2 decimal places (npv)
PAYBACK_QUANTUM = Decimal("0.0001")      # 4 decimal places (years)
IRR_QUANTUM = Decimal("0.0001")          # 4 decimal places (percent)
UNIT_COST_QUANTUM_YUAN = Decimal("0.01")       # 元/m2, 元/ha
UNIT_COST_QUANTUM_WAN = Decimal("0.000001")    # 万元/m2, 万元/ha
MAX_CASHFLOW_YEAR = 200                  # reject absurd/hostile year indexes

# unit_cost output unit -> (numerator currency, denominator area).
# The requested compound unit is the only conversion target the formula
# accepts; no unit is guessed from the inputs.
UNIT_COST_UNITS = {
    "元/m2": ("元", "m2"),
    "万元/m2": ("万元", "m2"),
    "元/ha": ("元", "ha"),
    "万元/ha": ("万元", "ha"),
}

# Exact unit registry. Conversion is only allowed inside one dimension.
# unit -> (dimension, factor to the dimension's canonical unit)
UNIT_FACTORS = {
    "m2": ("area", Decimal("1")),
    "ha": ("area", Decimal("10000")),
    "元": ("currency", Decimal("1")),
    "万元": ("currency", Decimal("10000")),
}


def _err(code, where, message):
    return {"code": code, "where": where, "message": message}


def _text(value):
    return isinstance(value, str) and bool(value.strip())


def _decimal(value):
    """Convert a JSON number to Decimal without guessing or parsing strings."""
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise ValueError("finite JSON number required")
    if isinstance(value, float) and not math.isfinite(value):
        raise ValueError("finite JSON number required")
    return Decimal(str(value))


def _fmt(dec):
    """Stable human-readable Decimal, no scientific notation, no trailing 0s."""
    if dec == dec.to_integral_value():
        return str(int(dec))
    return format(dec.normalize(), "f")


def _fmt_qty(value, unit):
    if _text(unit) and unit != "1":
        return f"{_fmt(value)} {unit}"
    return _fmt(value)


def _json_number(dec):
    if dec == dec.to_integral_value():
        return int(dec)
    as_float = float(dec)
    if not math.isfinite(as_float):
        raise ValueError("output is not a finite JSON number")
    return as_float


class _CalculationBlocked(Exception):
    """Raised by a compute function when the math has no admissible answer."""

    def __init__(self, code, where, message):
        super().__init__(message)
        self.code = code
        self.where = where
        self.message = message


def _dimension(unit):
    info = UNIT_FACTORS.get(unit) if _text(unit) else None
    return info[0] if info is not None else None


def _cf_year(name):
    """Return the year encoded in ``cf_<year>``, or None when malformed.

    Only canonical decimal names (``cf_0``, ``cf_1``, ...) are accepted:
    ``cf_01``, ``cf_-1``, ``cf_1.5`` and free-form names are rejected rather
    than guessed.
    """
    if not _text(name) or not name.startswith("cf_"):
        return None
    suffix = name[3:]
    if not suffix or not suffix.isdigit():
        return None
    if len(suffix) > 1 and suffix[0] == "0":
        return None
    year = int(suffix)
    if name != "cf_" + str(year):
        return None
    return year


def _cashflow_entries(records, allow_rate=False):
    """Split input records into (sorted cash flows, invalid names, oversize).

    Cash flows are ``(year, record)`` pairs.  Validation-only helper; compute
    helpers read values through the same naming rule.
    """
    cashflows = []
    invalid = []
    oversize = []
    for index, record in enumerate(records):
        name = record.get("name")
        if allow_rate and name == "rate":
            continue
        year = _cf_year(name)
        if year is None:
            if _text(name):
                invalid.append((index, name))
            continue
        if year > MAX_CASHFLOW_YEAR:
            oversize.append((index, name, year))
            continue
        cashflows.append((year, record))
    cashflows.sort(key=lambda item: item[0])
    return cashflows, invalid, oversize


def _missing_years(cashflows):
    years = {year for year, _ in cashflows}
    if not years:
        return [0]
    last = max(years)
    return [year for year in range(last + 1) if year not in years]


def _cashflow_values(records, values):
    """Return cash-flow values in ascending year order."""
    pairs = []
    for record in records:
        year = _cf_year(record.get("name"))
        value = values.get(record.get("name"))
        if year is not None and value is not None:
            pairs.append((year, value))
    pairs.sort(key=lambda item: item[0])
    return [value for _, value in pairs]


def _npv_decimal(cashflows, rate):
    """NPV = sum CF_t/(1+rate)^t, evaluated by Horner's rule."""
    total = cashflows[-1]
    one_plus = Decimal("1") + rate
    for cashflow in reversed(cashflows[:-1]):
        total = total / one_plus + cashflow
    return total


def _solve_irr(cashflows):
    """Deterministic bisection for a one-sign-change cash-flow series.

    Validation has already rejected series without a positive/negative sign
    change and series with more than one sign change (ambiguous multiple
    IRRs).  For a one-sign-change series a unique root exists in
    ``(-100%, +infinity)``; the bracket high end is expanded by doubling.
    """
    low = Decimal("-0.999999")
    high = Decimal("1")
    f_low = _npv_decimal(cashflows, low)
    f_high = _npv_decimal(cashflows, high)
    if f_low == 0:
        return low
    if f_high == 0:
        return high
    # Approach -100% first: a root may sit below the initial -99.9999% bound.
    for _ in range(60):
        if (f_low < 0) != (f_high < 0):
            break
        # Keep the gap above 10^-30 so the 50-digit context can represent
        # 1 + low without rounding it to zero.
        gap = Decimal("1") + low
        if gap <= Decimal("1e-30"):
            break
        low = Decimal("-1") + gap / Decimal("1000")
        f_low = _npv_decimal(cashflows, low)
        if f_low == 0:
            return low
    # Then expand the high end by doubling until the sign flips.
    expansions = 0
    while (f_low < 0) == (f_high < 0):
        high *= 2
        f_high = _npv_decimal(cashflows, high)
        expansions += 1
        if f_high == 0:
            return high
        if expansions > 200:
            raise _CalculationBlocked(
                "E_IRR_NO_SOLUTION",
                "inputs",
                "no sign change found in the (-100%, expanding rate) bracket",
            )
    for _ in range(300):
        mid = (low + high) / 2
        if mid == low or mid == high:
            break
        f_mid = _npv_decimal(cashflows, mid)
        if f_mid == 0:
            return mid
        if (f_low < 0) != (f_mid < 0):
            high = mid
            f_high = f_mid
        else:
            low = mid
            f_low = f_mid
        if high - low <= Decimal("1e-14"):
            break
    root = (low + high) / 2
    scale = sum((abs(cashflow) for cashflow in cashflows), Decimal("0")) + Decimal("1")
    if abs(_npv_decimal(cashflows, root)) > scale * Decimal("1e-12") + Decimal("1e-9"):
        raise _CalculationBlocked(
            "E_IRR_NO_SOLUTION", "inputs", "bisection failed to converge to NPV=0"
        )
    return root


# ---------------------------------------------------------------------------
# Formula implementations
# ---------------------------------------------------------------------------

def _compute_sum(records, values, unit):
    total = Decimal("0")
    parts = []
    for rec in records:
        value = values[rec["name"]]
        total += value
        parts.append(_fmt_qty(value, rec.get("unit")))
    return total, " + ".join(parts) + f" = {_fmt_qty(total, unit)}"


def _compute_difference(records, values, unit):
    a = values["minuend"]
    b = values["subtrahend"]
    return a - b, f"{_fmt_qty(a, unit)} - {_fmt_qty(b, unit)} = {_fmt_qty(a - b, unit)}"


def _operand(records, values, name):
    rec = next(r for r in records if r["name"] == name)
    return values[name], rec.get("unit")


def _compute_ratio(records, values, unit):
    numerator, n_unit = _operand(records, values, "numerator")
    denominator, d_unit = _operand(records, values, "denominator")
    with localcontext() as ctx:
        ctx.prec = 50
        raw = numerator / denominator
        rounded = raw.quantize(RATIO_QUANTUM, rounding=ROUND_HALF_UP)
        exact = (rounded * denominator == numerator)
    substitution = (
        f"{_fmt_qty(numerator, n_unit)} ÷ {_fmt_qty(denominator, d_unit)} "
        f"= {_fmt(rounded)}"
    )
    if not exact:
        substitution += " (rounded half-up to 6 dp)"
    return rounded, substitution


def _compute_percentage(records, values, unit):
    numerator, n_unit = _operand(records, values, "numerator")
    denominator, d_unit = _operand(records, values, "denominator")
    with localcontext() as ctx:
        ctx.prec = 50
        raw = numerator / denominator * 100
        rounded = raw.quantize(PERCENT_QUANTUM, rounding=ROUND_HALF_UP)
        exact = (rounded / 100 * denominator == numerator)
    substitution = (
        f"{_fmt_qty(numerator, n_unit)} ÷ {_fmt_qty(denominator, d_unit)} × 100 "
        f"= {_fmt(rounded)}%"
    )
    if not exact:
        substitution += " (rounded half-up to 4 dp)"
    return rounded, substitution


def _compute_multiply(records, values, unit):
    """Product of all factors; units are recorded, not algebraically derived."""
    total = Decimal("1")
    parts = []
    for record in records:
        value = values[record["name"]]
        total *= value
        parts.append(_fmt_qty(value, record.get("unit")))
    return total, " × ".join(parts) + f" = {_fmt_qty(total, unit)}"


def _compute_divide(records, values, unit):
    numerator, n_unit = _operand(records, values, "numerator")
    denominator, d_unit = _operand(records, values, "denominator")
    if denominator == 0:
        raise _CalculationBlocked(
            "E_DENOMINATOR_ZERO", "inputs.denominator",
            "denominator must not be zero",
        )
    with localcontext() as ctx:
        ctx.prec = 50
        raw = numerator / denominator
        rounded = raw.quantize(RATIO_QUANTUM, rounding=ROUND_HALF_UP)
        exact = (rounded * denominator == numerator)
    substitution = (
        f"{_fmt_qty(numerator, n_unit)} ÷ {_fmt_qty(denominator, d_unit)} "
        f"= {_fmt_qty(rounded, unit)}"
    )
    if not exact:
        substitution += " (rounded half-up to 6 dp)"
    return rounded, substitution


def _compute_percent_of(records, values, unit):
    base, b_unit = _operand(records, values, "base")
    percent, _p_unit = _operand(records, values, "percent")
    with localcontext() as ctx:
        ctx.prec = 50
        raw = base * percent / Decimal("100")
        rounded = raw.quantize(RATIO_QUANTUM, rounding=ROUND_HALF_UP)
        exact = (rounded * Decimal("100") == base * percent)
    substitution = (
        f"{_fmt_qty(base, b_unit)} × {_fmt(percent)}% = {_fmt_qty(rounded, unit)}"
    )
    if not exact:
        substitution += " (rounded half-up to 6 dp)"
    return rounded, substitution


def _compute_unit_convert(records, values, unit):
    value = values["value"]
    source = records[0]["unit"]
    _, src_factor = UNIT_FACTORS[source]
    _, dst_factor = UNIT_FACTORS[unit]
    with localcontext() as ctx:
        ctx.prec = 50
        output = value * src_factor / dst_factor
        if src_factor >= dst_factor:
            factor = src_factor / dst_factor
            substitution = f"{_fmt(value)} {source} × {_fmt(factor)} = {_fmt(output)} {unit}"
        else:
            factor = dst_factor / src_factor
            substitution = f"{_fmt(value)} {source} ÷ {_fmt(factor)} = {_fmt(output)} {unit}"
    return output, substitution


def _compute_investment_total(records, values, unit):
    parts = []
    with localcontext() as ctx:
        ctx.prec = 50
        total = Decimal("0")
        for name in ("engineering_cost", "other_cost", "contingency"):
            record = next(item for item in records if item["name"] == name)
            value = values[name]
            total += value
            parts.append(_fmt_qty(value, record.get("unit")))
    return total, " + ".join(parts) + f" = {_fmt_qty(total, unit)}"


def _compute_unit_cost(records, values, unit):
    investment_record = next(item for item in records if item["name"] == "total_investment")
    area_record = next(item for item in records if item["name"] == "gross_floor_area")
    target_currency, target_area = UNIT_COST_UNITS[unit]
    investment = values["total_investment"]
    area = values["gross_floor_area"]
    with localcontext() as ctx:
        ctx.prec = 50
        investment_target = (
            investment
            * UNIT_FACTORS[investment_record["unit"]][1]
            / UNIT_FACTORS[target_currency][1]
        )
        area_target = (
            area * UNIT_FACTORS[area_record["unit"]][1] / UNIT_FACTORS[target_area][1]
        )
        raw = investment_target / area_target
        quantum = (
            UNIT_COST_QUANTUM_YUAN
            if target_currency == "元"
            else UNIT_COST_QUANTUM_WAN
        )
        rounded = raw.quantize(quantum, rounding=ROUND_HALF_UP)
        exact = rounded == raw
    numerator = _fmt_qty(investment, investment_record.get("unit"))
    if investment_record.get("unit") != target_currency:
        numerator += f" (= {_fmt_qty(investment_target, target_currency)})"
    denominator = _fmt_qty(area, area_record.get("unit"))
    if area_record.get("unit") != target_area:
        denominator += f" (= {_fmt_qty(area_target, target_area)})"
    substitution = f"{numerator} ÷ {denominator} = {_fmt_qty(rounded, unit)}"
    if not exact:
        places = "2 dp" if target_currency == "元" else "6 dp"
        substitution += f" (rounded half-up to {places})"
    return rounded, substitution


def _compute_simple_payback(records, values, unit):
    investment_record = next(item for item in records if item["name"] == "total_investment")
    income_record = next(item for item in records if item["name"] == "annual_net_income")
    investment = values["total_investment"]
    income = values["annual_net_income"]
    with localcontext() as ctx:
        ctx.prec = 50
        raw = investment / income
        rounded = raw.quantize(PAYBACK_QUANTUM, rounding=ROUND_HALF_UP)
        exact = rounded == raw
    substitution = (
        f"{_fmt_qty(investment, investment_record.get('unit'))} ÷ "
        f"{_fmt_qty(income, income_record.get('unit'))} = {_fmt_qty(rounded, unit)}"
    )
    if not exact:
        substitution += " (rounded half-up to 4 dp)"
    return rounded, substitution


def _compute_npv(records, values, unit):
    rate_percent = values["rate"]
    rate = rate_percent / Decimal("100")
    cashflows = _cashflow_values(records, values)
    with localcontext() as ctx:
        ctx.prec = 50
        raw = _npv_decimal(cashflows, rate)
        rounded = raw.quantize(MONEY_QUANTUM, rounding=ROUND_HALF_UP)
        exact = rounded == raw
    if rate_percent >= 0:
        base = f"1+{_fmt(rate_percent)}%"
    else:
        base = f"1-{_fmt(-rate_percent)}%"
    terms = [_fmt_qty(cashflows[0], unit)]
    for year in range(1, len(cashflows)):
        terms.append(f"{_fmt_qty(cashflows[year], unit)} ÷ ({base})^{year}")
    substitution = " + ".join(terms) + f" = {_fmt_qty(rounded, unit)}"
    if not exact:
        substitution += " (rounded half-up to 2 dp)"
    return rounded, substitution


def _compute_irr(records, values, unit):
    cashflows = _cashflow_values(records, values)
    with localcontext() as ctx:
        ctx.prec = 50
        root = _solve_irr(cashflows)
        percent = root * Decimal("100")
        rounded = percent.quantize(IRR_QUANTUM, rounding=ROUND_HALF_UP)
    if rounded <= Decimal("-100"):
        raise _CalculationBlocked(
            "E_IRR_OUT_OF_RANGE",
            "inputs",
            "IRR is too close to -100% to report at 4 decimal places",
        )
    substitution = (
        f"IRR = {_fmt(rounded)}% "
        "(NPV=0 solved by bisection; rounded half-up to 4 dp)"
    )
    return rounded, substitution


# ---------------------------------------------------------------------------
# Formula-specific validation
# ---------------------------------------------------------------------------

def _validate_investment_total(records, values, unit, errors):
    if _text(unit) and _dimension(unit) != "currency":
        errors.append(
            _err("E_UNIT_MISMATCH", "unit", "investment_total requires a currency result unit")
        )
    for index, record in enumerate(records):
        input_unit = record.get("unit")
        if _text(unit) and _text(input_unit) and input_unit != unit:
            errors.append(
                _err(
                    "E_UNIT_MISMATCH",
                    f"inputs[{index}].unit",
                    f"input unit {input_unit!r} != result unit {unit!r}; no implicit conversion",
                )
            )
        value = values.get(record.get("name"))
        if value is not None and value < 0:
            errors.append(
                _err(
                    "E_INPUT_NEGATIVE",
                    f"inputs[{index}].value",
                    "investment cost components must not be negative",
                )
            )


def _validate_unit_cost(records, values, unit, errors):
    if not _text(unit):
        return
    if unit not in UNIT_COST_UNITS:
        errors.append(
            _err(
                "E_UNIT_UNSUPPORTED",
                "unit",
                f"unsupported unit_cost unit {unit!r}; supported: {', '.join(UNIT_COST_UNITS)}",
            )
        )
        return
    expectations = {
        "total_investment": "currency",
        "gross_floor_area": "area",
    }
    for index, record in enumerate(records):
        name = record.get("name")
        if name not in expectations:
            continue
        input_unit = record.get("unit")
        if not _text(input_unit):
            continue
        info = UNIT_FACTORS.get(input_unit)
        if info is None:
            errors.append(
                _err(
                    "E_UNIT_UNSUPPORTED",
                    f"inputs[{index}].unit",
                    f"unsupported unit {input_unit!r}; supported: {', '.join(sorted(UNIT_FACTORS))}",
                )
            )
        elif info[0] != expectations[name]:
            errors.append(
                _err(
                    "E_UNIT_CONVERSION_UNSUPPORTED",
                    f"inputs[{index}].unit",
                    f"{name} requires a {expectations[name]} unit, got {input_unit!r} ({info[0]})",
                )
            )
    investment = values.get("total_investment")
    if investment is not None and investment < 0:
        errors.append(
            _err("E_INPUT_NEGATIVE", "inputs.total_investment", "total investment must not be negative")
        )
    area = values.get("gross_floor_area")
    if area is not None:
        if area == 0:
            errors.append(
                _err("E_DENOMINATOR_ZERO", "inputs.gross_floor_area", "gross floor area must not be zero")
            )
        elif area < 0:
            errors.append(
                _err("E_INPUT_NEGATIVE", "inputs.gross_floor_area", "gross floor area must not be negative")
            )


def _validate_multiply(records, values, unit, errors):
    if len(records) < 2:
        errors.append(
            _err("E_INPUT_COUNT", "inputs", "multiply requires at least two factors")
        )


def _validate_divide(records, values, unit, errors):
    denominator = values.get("denominator")
    if denominator is None:
        return
    if denominator == 0:
        errors.append(
            _err("E_DENOMINATOR_ZERO", "inputs.denominator", "denominator must not be zero")
        )


def _validate_percent_of(records, values, unit, errors):
    percent_record = next((item for item in records if item.get("name") == "percent"), None)
    if percent_record is not None:
        if percent_record.get("unit") != "%":
            errors.append(
                _err("E_UNIT_MISMATCH", "inputs.percent.unit", "percent must use unit '%'")
            )
    base_record = next((item for item in records if item.get("name") == "base"), None)
    if base_record is not None and _text(unit):
        base_unit = base_record.get("unit")
        if _text(base_unit) and base_unit != unit:
            errors.append(
                _err(
                    "E_UNIT_MISMATCH",
                    "unit",
                    f"percent_of result unit {unit!r} != base unit {base_unit!r}",
                )
            )


def _validate_simple_payback(records, values, unit, errors):
    units = []
    for index, record in enumerate(records):
        input_unit = record.get("unit")
        if not _text(input_unit):
            continue
        units.append(input_unit)
        info = UNIT_FACTORS.get(input_unit)
        if info is None:
            errors.append(
                _err(
                    "E_UNIT_UNSUPPORTED",
                    f"inputs[{index}].unit",
                    f"unsupported unit {input_unit!r}; supported: {', '.join(sorted(UNIT_FACTORS))}",
                )
            )
        elif info[0] != "currency":
            errors.append(
                _err(
                    "E_UNIT_MISMATCH",
                    f"inputs[{index}].unit",
                    "simple_payback requires currency inputs",
                )
            )
    if len(set(units)) > 1:
        errors.append(
            _err(
                "E_UNIT_MISMATCH",
                "inputs",
                "total_investment and annual_net_income must share exactly one currency unit",
            )
        )
    investment = values.get("total_investment")
    if investment is not None and investment < 0:
        errors.append(
            _err("E_INPUT_NEGATIVE", "inputs.total_investment", "total investment must not be negative")
        )
    income = values.get("annual_net_income")
    if income is not None:
        if income == 0:
            errors.append(
                _err("E_DENOMINATOR_ZERO", "inputs.annual_net_income", "annual net income must not be zero")
            )
        elif income < 0:
            errors.append(
                _err(
                    "E_DENOMINATOR_NEGATIVE",
                    "inputs.annual_net_income",
                    "annual net income must be positive for a payback period",
                )
            )


def _validate_cashflow_shape(cashflows, invalid, oversize, errors):
    if invalid or oversize:
        return
    missing = _missing_years(cashflows)
    if missing:
        errors.append(
            _err(
                "E_CASHFLOW_YEAR_GAP",
                "inputs",
                f"cash flow years must be contiguous from 0; missing: {missing}",
            )
        )
    if len(cashflows) < 2:
        errors.append(
            _err(
                "E_CASHFLOW_INSUFFICIENT",
                "inputs",
                "at least two cash flow years (cf_0 and cf_1) are required",
            )
        )


def _validate_npv(records, values, unit, errors):
    names = [record.get("name") for record in records]
    if "rate" not in names:
        errors.append(_err("E_INPUT_MISSING_REQUIRED", "inputs", "required input 'rate' missing"))
    cashflows, invalid, oversize = _cashflow_entries(records, allow_rate=True)
    for index, name in invalid:
        errors.append(
            _err(
                "E_INPUT_UNEXPECTED",
                f"inputs[{index}].name",
                f"unexpected input {name!r}; npv accepts 'rate' and contiguous 'cf_0'..'cf_n'",
            )
        )
    for index, name, year in oversize:
        errors.append(
            _err(
                "E_CASHFLOW_YEAR_OUT_OF_RANGE",
                f"inputs[{index}].name",
                f"cash flow year {year} in {name!r} exceeds maximum {MAX_CASHFLOW_YEAR}",
            )
        )
    rate_record = next((item for item in records if item.get("name") == "rate"), None)
    if rate_record is not None:
        if rate_record.get("unit") != "%":
            errors.append(
                _err("E_UNIT_MISMATCH", "inputs.rate.unit", "npv rate must be expressed with unit '%'")
            )
        rate = values.get("rate")
        if rate is not None and rate <= Decimal("-100"):
            errors.append(
                _err("E_RATE_INVALID", "inputs.rate.value", "discount rate must be greater than -100%")
            )
    if _text(unit):
        if _dimension(unit) != "currency":
            errors.append(_err("E_UNIT_MISMATCH", "unit", "npv result unit must be a currency unit"))
        for year, record in cashflows:
            input_unit = record.get("unit")
            if _text(input_unit) and input_unit != unit:
                errors.append(
                    _err(
                        "E_UNIT_MISMATCH",
                        f"inputs.cf_{year}.unit",
                        f"cash flow unit {input_unit!r} != result unit {unit!r}; no implicit conversion",
                    )
                )
    _validate_cashflow_shape(cashflows, invalid, oversize, errors)


def _validate_irr(records, values, unit, errors):
    cashflows, invalid, oversize = _cashflow_entries(records, allow_rate=False)
    for index, name in invalid:
        errors.append(
            _err(
                "E_INPUT_UNEXPECTED",
                f"inputs[{index}].name",
                f"unexpected input {name!r}; irr accepts only contiguous 'cf_0'..'cf_n'",
            )
        )
    for index, name, year in oversize:
        errors.append(
            _err(
                "E_CASHFLOW_YEAR_OUT_OF_RANGE",
                f"inputs[{index}].name",
                f"cash flow year {year} in {name!r} exceeds maximum {MAX_CASHFLOW_YEAR}",
            )
        )
    units = set()
    for year, record in cashflows:
        input_unit = record.get("unit")
        if not _text(input_unit):
            continue
        info = UNIT_FACTORS.get(input_unit)
        if info is None:
            errors.append(
                _err(
                    "E_UNIT_UNSUPPORTED",
                    f"inputs.cf_{year}.unit",
                    f"unsupported unit {input_unit!r}; supported: {', '.join(sorted(UNIT_FACTORS))}",
                )
            )
            continue
        if info[0] != "currency":
            errors.append(
                _err(
                    "E_UNIT_MISMATCH",
                    f"inputs.cf_{year}.unit",
                    "irr cash flows must use a currency unit",
                )
            )
        units.add(input_unit)
    if len(units) > 1:
        errors.append(
            _err("E_UNIT_MISMATCH", "inputs", "irr cash flows must share exactly one currency unit")
        )
    _validate_cashflow_shape(cashflows, invalid, oversize, errors)
    if invalid or oversize:
        return
    series = [values.get(record.get("name")) for _, record in cashflows]
    if any(value is None for value in series):
        return
    signs = [1 if value > 0 else -1 if value < 0 else 0 for value in series]
    nonzero = [sign for sign in signs if sign]
    changes = sum(1 for left, right in zip(nonzero, nonzero[1:]) if left != right)
    if changes == 0:
        errors.append(
            _err(
                "E_IRR_NO_SOLUTION",
                "inputs",
                "cash flows have no positive/negative sign change; NPV=0 has no solution",
            )
        )
    elif changes > 1:
        errors.append(
            _err(
                "E_IRR_MULTIPLE_ROOTS",
                "inputs",
                "cash flows change sign more than once; IRR is ambiguous",
            )
        )


@dataclass(frozen=True)
class Formula:
    formula_id: str
    category: str                 # sum | ratio | unit_convert | investment | ...
    description: str
    input_names: Optional[Tuple[str, ...]]  # None = variadic
    output_unit: Optional[str]    # None = supplied by the request
    compute: Callable[[List[dict], Dict[str, Decimal], str], Tuple[Decimal, str]]
    validate: Optional[Callable[[List[dict], Dict[str, Decimal], str, List[dict]], None]] = None


FORMULAS = {
    "sum": Formula(
        formula_id="sum",
        category="sum",
        description="同单位数值求和（面积、金额等）",
        input_names=None,
        output_unit=None,
        compute=_compute_sum,
    ),
    "difference": Formula(
        formula_id="difference",
        category="sum",
        description="同单位数值求差（闭合差、差额）",
        input_names=("minuend", "subtrahend"),
        output_unit=None,
        compute=_compute_difference,
    ),
    "ratio": Formula(
        formula_id="ratio",
        category="ratio",
        description="两个同单位数值之比，输出无量纲比值（6 位小数）",
        input_names=("numerator", "denominator"),
        output_unit="1",
        compute=_compute_ratio,
    ),
    "percentage": Formula(
        formula_id="percentage",
        category="ratio",
        description="两个同单位数值之比换算为百分比（4 位小数）",
        input_names=("numerator", "denominator"),
        output_unit="%",
        compute=_compute_percentage,
    ),
    "unit_convert": Formula(
        formula_id="unit_convert",
        category="unit_convert",
        description="注册单位之间的确定性换算（m2↔ha，万元↔元）",
        input_names=("value",),
        output_unit=None,
        compute=_compute_unit_convert,
    ),
    "multiply": Formula(
        formula_id="multiply",
        category="multiply",
        description="多个因子连乘（因子单位记录，不做隐式换算；结果单位由请求给出）",
        input_names=None,
        output_unit=None,
        compute=_compute_multiply,
        validate=_validate_multiply,
    ),
    "divide": Formula(
        formula_id="divide",
        category="divide",
        description="两数相除（结果单位由请求给出，例如 1728㎡÷40㎡/个=43.2 个）",
        input_names=("numerator", "denominator"),
        output_unit=None,
        compute=_compute_divide,
        validate=_validate_divide,
    ),
    "percent_of": Formula(
        formula_id="percent_of",
        category="percentage_of",
        description="按百分比取基数的一部分（base×percent/100，percent 单位必须是 %）",
        input_names=("base", "percent"),
        output_unit=None,
        compute=_compute_percent_of,
        validate=_validate_percent_of,
    ),
    "investment_total": Formula(
        formula_id="investment_total",
        category="investment",
        description="建设投资合计：工程费 + 其他费 + 预备费（同币种单位）",
        input_names=("engineering_cost", "other_cost", "contingency"),
        output_unit=None,
        compute=_compute_investment_total,
        validate=_validate_investment_total,
    ),
    "unit_cost": Formula(
        formula_id="unit_cost",
        category="unit_cost",
        description="单位造价：总投资 ÷ 建筑面积（输出元/m2、万元/m2、元/ha 或 万元/ha）",
        input_names=("total_investment", "gross_floor_area"),
        output_unit=None,
        compute=_compute_unit_cost,
        validate=_validate_unit_cost,
    ),
    "simple_payback": Formula(
        formula_id="simple_payback",
        category="payback",
        description="静态投资回收期：总投资 ÷ 年净收益（年，4 位小数）",
        input_names=("total_investment", "annual_net_income"),
        output_unit="年",
        compute=_compute_simple_payback,
        validate=_validate_simple_payback,
    ),
    "npv": Formula(
        formula_id="npv",
        category="dcf",
        description="财务净现值：∑ CF_t/(1+r)^t，rate 以 % 表示，现金流 cf_0..cf_n 连续",
        input_names=None,
        output_unit=None,
        compute=_compute_npv,
        validate=_validate_npv,
    ),
    "irr": Formula(
        formula_id="irr",
        category="dcf",
        description="财务内部收益率：NPV=0 的折现率（二分迭代，% 4 位小数）",
        input_names=None,
        output_unit="%",
        compute=_compute_irr,
        validate=_validate_irr,
    ),
}


def formula_catalog():
    catalog = []
    for formula in FORMULAS.values():
        catalog.append(
            {
                "formula_id": formula.formula_id,
                "category": formula.category,
                "description": formula.description,
                "inputs": list(formula.input_names) if formula.input_names else "variadic",
                "output_unit": formula.output_unit,
            }
        )
    return catalog


# ---------------------------------------------------------------------------
# Validation (fail-closed: every problem blocks the calculation)
# ---------------------------------------------------------------------------

def _derive_calculation_id(request):
    basis = {key: request.get(key) for key in ("formula_id", "inputs", "unit", "source_refs")}
    blob = json.dumps(basis, ensure_ascii=False, sort_keys=True, separators=(",", ":"), default=str)
    return "CALC-" + hashlib.sha256(blob.encode("utf-8")).hexdigest()[:12]


def _validate_source_refs(raw, errors):
    """Return (output_list, declared_set, is_fully_valid)."""
    if not isinstance(raw, list) or not raw:
        errors.append(_err("E_SOURCE_REFS_MISSING", "source_refs", "non-empty array required"))
        return raw if isinstance(raw, list) else [], set(), False
    declared = set()
    valid = True
    for i, ref in enumerate(raw):
        if not _text(ref):
            errors.append(_err("E_SOURCE_REFS_INVALID", f"source_refs[{i}]", "non-empty string required"))
            valid = False
        else:
            declared.add(ref)
    return raw, declared, valid


def _validate_inputs(raw_inputs, declared_refs, refs_valid, errors):
    """Return (json_safe_records, name->Decimal values)."""
    records = []
    values = {}
    if not isinstance(raw_inputs, list) or not raw_inputs:
        errors.append(_err("E_INPUTS_MISSING", "inputs", "non-empty array required"))
        return records, values

    seen = set()
    for i, raw in enumerate(raw_inputs):
        where = f"inputs[{i}]"
        if not isinstance(raw, dict):
            errors.append(_err("E_INPUT_SHAPE", where, "input must be an object"))
            continue

        name = raw.get("name")
        record = {"name": name if _text(name) else "", "value": raw.get("value")}
        if "unit" in raw:
            record["unit"] = raw["unit"]
        if "source_ref" in raw:
            record["source_ref"] = raw["source_ref"]
        records.append(record)

        if not _text(name):
            errors.append(_err("E_INPUT_NAME_MISSING", where + ".name", "non-empty string required"))
        else:
            if name in seen:
                errors.append(_err("E_INPUT_DUP", where + ".name", f"duplicate input name {name!r}"))
            seen.add(name)

        if "value" not in raw or raw["value"] is None:
            errors.append(_err("E_INPUT_VALUE_MISSING", where + ".value", "value required"))
        else:
            try:
                value = _decimal(raw["value"])
            except (TypeError, ValueError):
                errors.append(_err("E_INPUT_VALUE_INVALID", where + ".value", "finite JSON number required"))
            else:
                if _text(name):
                    values[name] = value

        unit = raw.get("unit")
        if not _text(unit):
            errors.append(_err("E_INPUT_UNIT_MISSING", where + ".unit", "non-empty unit required"))

        source_ref = raw.get("source_ref")
        if not _text(source_ref):
            errors.append(_err("E_INPUT_SOURCE_REF_MISSING", where + ".source_ref", "non-empty source_ref required"))
        elif refs_valid and source_ref not in declared_refs:
            errors.append(
                _err(
                    "E_SOURCE_REF_UNDECLARED",
                    where + ".source_ref",
                    f"input source_ref {source_ref!r} is not listed in top-level source_refs",
                )
            )
    return records, values


def _validate_formula(formula, records, values, unit, errors):
    names = [record["name"] for record in records if _text(record.get("name"))]

    if formula.input_names is not None:
        for required in formula.input_names:
            if required not in names:
                errors.append(
                    _err("E_INPUT_MISSING_REQUIRED", "inputs", f"required input {required!r} missing")
                )
        allowed = set(formula.input_names)
        for i, name in enumerate(names):
            if name not in allowed:
                errors.append(
                    _err("E_INPUT_UNEXPECTED", f"inputs[{i}].name", f"unexpected input {name!r}")
                )

    if not _text(unit):
        return

    if formula.output_unit is not None and unit != formula.output_unit:
        errors.append(
            _err(
                "E_UNIT_MISMATCH",
                "unit",
                f"formula {formula.formula_id} requires output unit {formula.output_unit!r}",
            )
        )

    if formula.category == "sum":
        for i, record in enumerate(records):
            input_unit = record.get("unit")
            if _text(input_unit) and input_unit != unit:
                errors.append(
                    _err(
                        "E_UNIT_MISMATCH",
                        f"inputs[{i}].unit",
                        f"input unit {input_unit!r} != result unit {unit!r}; no implicit conversion",
                    )
                )
    elif formula.category == "ratio":
        units = [record.get("unit") for record in records if _text(record.get("unit"))]
        if len(set(units)) > 1:
            errors.append(
                _err("E_UNIT_MISMATCH", "inputs", "ratio inputs must share exactly one unit")
            )
    elif formula.category == "unit_convert":
        if len(records) == 1:
            source = records[0].get("unit")
            source_info = UNIT_FACTORS.get(source) if _text(source) else None
            target_info = UNIT_FACTORS.get(unit)
            if _text(source) and source_info is None:
                errors.append(
                    _err(
                        "E_UNIT_UNSUPPORTED",
                        "inputs[0].unit",
                        f"unsupported unit {source!r}; supported: {', '.join(sorted(UNIT_FACTORS))}",
                    )
                )
            if target_info is None:
                errors.append(
                    _err(
                        "E_UNIT_UNSUPPORTED",
                        "unit",
                        f"unsupported unit {unit!r}; supported: {', '.join(sorted(UNIT_FACTORS))}",
                    )
                )
            if source_info is not None and target_info is not None and source_info[0] != target_info[0]:
                errors.append(
                    _err(
                        "E_UNIT_CONVERSION_UNSUPPORTED",
                        "unit",
                        f"cannot convert {source!r} ({source_info[0]}) to {unit!r} ({target_info[0]})",
                    )
                )

    if formula.formula_id in ("ratio", "percentage"):
        denominator = values.get("denominator")
        if denominator is not None and denominator == 0:
            errors.append(
                _err("E_DENOMINATOR_ZERO", "inputs.denominator", "denominator must not be zero")
            )

    if formula.validate is not None:
        formula.validate(records, values, unit, errors)


# ---------------------------------------------------------------------------
# Public calculation API
# ---------------------------------------------------------------------------

def calculate(request):
    """Calculate one formula request. Returns a calculation_result artifact."""
    errors = []

    if not isinstance(request, dict):
        request = {}
        errors.append(_err("E_REQUEST_INVALID", "request", "request must be a JSON object"))

    project_id = request.get("project_id")
    if not _text(project_id):
        errors.append(_err("E_PROJECT_ID_MISSING", "project_id", "non-empty string required"))

    formula_id = request.get("formula_id")
    formula = None
    if not _text(formula_id):
        errors.append(_err("E_FORMULA_MISSING", "formula_id", "non-empty string required"))
    elif formula_id not in FORMULAS:
        errors.append(
            _err(
                "E_FORMULA_UNKNOWN",
                "formula_id",
                f"unknown formula_id {formula_id!r}; known: {', '.join(FORMULAS)}",
            )
        )
    else:
        formula = FORMULAS[formula_id]

    unit = request.get("unit")
    if not _text(unit):
        errors.append(_err("E_UNIT_MISSING", "unit", "non-empty result unit required"))

    source_refs, declared_refs, refs_valid = _validate_source_refs(request.get("source_refs"), errors)
    records, values = _validate_inputs(request.get("inputs"), declared_refs, refs_valid, errors)

    if formula is not None:
        _validate_formula(formula, records, values, unit, errors)

    supplied_id = request.get("calculation_id")
    if supplied_id is None:
        calculation_id = _derive_calculation_id(request)
    elif not _text(supplied_id):
        errors.append(
            _err("E_CALCULATION_ID_INVALID", "calculation_id", "non-empty string required when supplied")
        )
        calculation_id = _derive_calculation_id(request)
    else:
        calculation_id = supplied_id

    status = STATUS_BLOCKED if errors else STATUS_OK
    output = None
    substitution = None
    if not errors:
        try:
            output, substitution = formula.compute(records, values, unit)
            output = _json_number(output)
        except _CalculationBlocked as exc:  # no admissible mathematical answer -> blocked
            status = STATUS_BLOCKED
            errors.append(_err(exc.code, exc.where, exc.message))
        except Exception as exc:  # unexpected internal failure -> error, never ok
            status = STATUS_ERROR
            errors.append(_err("E_INTERNAL", "calculate", f"{type(exc).__name__}: {exc}"))

    result = {
        "schema_version": SCHEMA_VERSION,
        "project_id": project_id if _text(project_id) else "",
        "calculation_id": calculation_id,
        "formula_id": formula_id if _text(formula_id) else "",
        "inputs": records,
        "unit": unit if _text(unit) else "",
        "status": status,
    }
    if status == STATUS_OK:
        result["output"] = output
        result["substitution"] = substitution
    result["errors"] = errors
    result["source_refs"] = source_refs
    return result


def build_bundle(spec):
    """Build a calculation_result bundle: primary result + related_calculations.

    Returns ``(bundle, problems)``. ``bundle`` is None and ``problems`` is a
    non-empty list unless every component is ``ok`` and contract-valid.
    """
    if not isinstance(spec, dict):
        raise ValueError("bundle request must be a JSON object")
    project_id = spec.get("project_id")
    if not _text(project_id):
        raise ValueError("bundle project_id must be a non-empty string")
    primary = spec.get("primary")
    if not isinstance(primary, dict):
        raise ValueError("bundle primary must be a JSON object")
    related = spec.get("related", [])
    if related is None:
        related = []
    if not isinstance(related, list):
        raise ValueError("bundle related must be an array")

    def _prepared(item):
        if not isinstance(item, dict):
            return item
        prepared = dict(item)
        if prepared.get("project_id") is None:
            prepared["project_id"] = project_id
        return prepared

    primary_result = calculate(_prepared(primary))
    related_results = [calculate(_prepared(item)) for item in related]
    all_results = [primary_result] + related_results

    problems = []
    for result in all_results:
        if result.get("project_id") != project_id:
            problems.append(
                _err(
                    "E_PROJECT_ID_MISMATCH",
                    result.get("calculation_id", ""),
                    f"result project_id {result.get('project_id')!r} != bundle project_id {project_id!r}",
                )
            )
        if result.get("status") != STATUS_OK:
            problems.append(
                _err(
                    "E_CALCULATION_BLOCKED",
                    result.get("calculation_id", ""),
                    f"component status is {result.get('status')!r}",
                )
            )
        contract_errors = _contract_errors(result)
        if contract_errors:
            problems.append(
                _err(
                    "E_CONTRACT",
                    result.get("calculation_id", ""),
                    f"component fails calculation_result contract: {contract_errors}",
                )
            )

    if problems:
        return None, problems

    bundle = dict(primary_result)
    bundle["related_calculations"] = related_results
    bundle_contract_errors = _contract_errors(bundle)
    if bundle_contract_errors:
        return None, [
            _err(
                "E_CONTRACT",
                bundle.get("calculation_id", ""),
                f"bundle fails calculation_result contract: {bundle_contract_errors}",
            )
        ]
    return bundle, []


def _contract_errors(result):
    if _contracts is None:
        return [_err("E_CONTRACT_MODULE_MISSING", "artifact_contracts", "cannot import artifact_contracts")]
    return _contracts.validate("calculation_result", result)


# ---------------------------------------------------------------------------
# CLI
# ---------------------------------------------------------------------------

def _read_json(path):
    return json.loads(pathlib.Path(path).read_text(encoding="utf-8"))


def _write_json(path, data):
    target = pathlib.Path(path)
    target.parent.mkdir(parents=True, exist_ok=True)
    temporary = target.with_name(target.name + ".tmp")
    try:
        temporary.write_text(
            json.dumps(data, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
        )
        os.replace(str(temporary), str(target))
    finally:
        if temporary.exists():
            temporary.unlink()


def _print_json(data):
    print(json.dumps(data, ensure_ascii=False, indent=2))


def main(argv=None):
    parser = argparse.ArgumentParser(
        prog="calculation_engine.py",
        description="Deterministic, fail-closed calculation engine (no LLM).",
    )
    subparsers = parser.add_subparsers(dest="command")

    formulas_parser = subparsers.add_parser("formulas", help="list registered formulas")
    formulas_parser.add_argument("--json", action="store_true", help="print JSON instead of lines")

    run_parser = subparsers.add_parser("run", help="calculate one request JSON")
    run_parser.add_argument("--request", required=True, help="request JSON path")
    run_parser.add_argument("--out", help="write the calculation_result artifact here")

    bundle_parser = subparsers.add_parser(
        "build-bundle", help="calculate primary + related requests into one artifact"
    )
    bundle_parser.add_argument("--requests", required=True, help="bundle request JSON path")
    bundle_parser.add_argument("--out", required=True, help="output artifact path")

    args = parser.parse_args(argv)
    if args.command is None:
        parser.print_help()
        return 0

    if args.command == "formulas":
        catalog = formula_catalog()
        if args.json:
            _print_json(catalog)
        else:
            for item in catalog:
                inputs = item["inputs"]
                inputs = ",".join(inputs) if isinstance(inputs, list) else inputs
                unit = item["output_unit"] or "request"
                print(f"{item['formula_id']}\t{item['category']}\tinputs={inputs}\tunit={unit}\t{item['description']}")
        return 0

    if args.command == "run":
        try:
            request = _read_json(args.request)
        except Exception as exc:
            _print_json({"ok": False, "error_code": "E_REQUEST_INVALID", "error": str(exc)})
            return 1
        result = calculate(request)
        _print_json(result)
        exit_code = 0 if result["status"] == STATUS_OK else 1
        if args.out:
            contract_errors = _contract_errors(result)
            if contract_errors:
                sys.stderr.write(
                    json.dumps(
                        {"ok": False, "error_code": "E_CONTRACT", "errors": contract_errors},
                        ensure_ascii=False,
                    )
                    + "\n"
                )
                return 1
            _write_json(args.out, result)
        return exit_code

    if args.command == "build-bundle":
        try:
            spec = _read_json(args.requests)
            bundle, problems = build_bundle(spec)
        except Exception as exc:
            _print_json({"ok": False, "error_code": "E_REQUEST_INVALID", "error": str(exc)})
            return 1
        if problems:
            _print_json(
                {
                    "ok": False,
                    "error_code": "E_BUNDLE_BLOCKED",
                    "errors": problems,
                }
            )
            return 1
        _write_json(args.out, bundle)
        _print_json(bundle)
        return 0

    parser.error(f"unknown command {args.command!r}")
    return 2


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
