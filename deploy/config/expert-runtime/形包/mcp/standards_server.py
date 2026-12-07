#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""标准库 MCP：search_standard / get_clause / get_param。只返回库中可追溯的值。"""
import json
import pathlib
import re
import sys

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))
from _mcp import serve  # noqa: E402

LIB = pathlib.Path(__file__).resolve().parent / "标准库.json"
DATA = json.loads(LIB.read_text(encoding="utf-8"))

TOOLS = [
    {"name": "search_standard", "description": "按关键词检索标准（名称/编号）",
     "inputSchema": {"type": "object", "properties": {"q": {"type": "string"}}, "required": ["q"]}},
    {"name": "get_clause", "description": "取某标准某条款原文",
     "inputSchema": {"type": "object", "properties": {"code": {"type": "string"}, "clause": {"type": "string"}},
                     "required": ["code", "clause"]}},
    {"name": "get_param", "description": "按参数名与适用条件取参数值（带单位与条款）；库里没有则 available=false",
     "inputSchema": {"type": "object", "properties": {"name": {"type": "string"}, "condition": {"type": "string"}},
                     "required": ["name"]}},
]


def search(q):
    q = (q or "").strip()
    hits = [{"code": s["code"], "name": s["name"], "version": s["version"], "status": s["status"]}
            for s in DATA["standards"] if q in s["code"] or q in s["name"]]
    return {"hits": hits, "count": len(hits)}


def clause(code, cno):
    for s in DATA["standards"]:
        if s["code"] == code or code in s["name"]:
            txt = (s.get("clauses") or {}).get(cno)
            if txt:
                return {"code": s["code"], "name": s["name"], "version": s["version"],
                        "clause": cno, "text": txt, "status": s["status"]}
            return {"error": "clause_not_found", "code": s["code"], "clause": cno,
                    "available": (s.get("clauses") or {}).keys()}
    return {"error": "standard_not_found", "code": code}


def canon(name):
    """别名归一：'折现率' -> '社会折现率'"""
    if not name:
        return name
    al = DATA.get("aliases") or {}
    if name in al:
        return al[name]
    for k, v in al.items():
        if k in name:
            return v
    return name


def param(name, condition=""):
    name = canon(name)
    for s in DATA["standards"]:
        for p in s.get("params") or []:
            if p["name"] == name or (name and (name in p["name"] or p["name"] in name)):
                ok = True
                if condition and p.get("condition"):
                    ok = any(tok in p["condition"] for tok in re.split(r"[/、,，]", condition) if tok)
                    ok = ok or condition in p["condition"] or p["condition"] in condition
                return {"available": True, "name": p["name"], "value": p["value"], "unit": p["unit"],
                        "condition": p.get("condition"), "clause": p.get("clause"),
                        "code": s["code"], "standard": s["name"], "version": s["version"],
                        "condition_matched": ok}
    for u in DATA.get("unavailable") or []:
        if name and name in u["name"]:
            return {"available": False, "name": u["name"], "reason": u["reason"]}
    return {"available": False, "name": name, "reason": "标准库未收录该参数"}


def dispatch(name, args):
    if name == "search_standard":
        return search(args.get("q"))
    if name == "get_clause":
        return clause(args.get("code"), args.get("clause"))
    if name == "get_param":
        return param(args.get("name"), args.get("condition", ""))
    raise ValueError(f"unknown tool {name}")


if __name__ == "__main__":
    serve("standards-library", "0.1.0", TOOLS, dispatch)
