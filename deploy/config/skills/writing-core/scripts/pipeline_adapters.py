#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Pluggable stage adapters.

Default modes are deterministic and dependency-free:
  argument = fixture (project/_argument/<section>.json)
  qa/audit = rule  (the small C1-C6 gate set)
  render   = template

A real LLM/WorkDSH worker can be plugged in without changing the scheduler:

  "pipeline": {
    "adapters": {
      "argument": "command",
      "argument_command": ["python3", "/path/to/agent.py", "--stage", "argument"],
      "qa": "command",
      "qa_command": [...],
      "audit": "command",
      "audit_command": [...],
      "render": "command",
      "render_command": [...]
    }
  }

Protocol: the command receives one JSON object on stdin and must print one
JSON object on stdout.  stderr is for logs.  No shell is used.
"""
from __future__ import annotations

import json
import pathlib
import shlex
import subprocess
from datetime import datetime

import pipeline_stages as stages


class AdapterError(RuntimeError):
    pass


THINK_TANK_STYLE = """采用智库文体：每个专业节先定调（以“A、B”为……原则/核心），再按 A/B/C 逐条展开机制、数据、标准或来源，最后用一句话落锤（形成“……”的总体格局）。每节 1–2 处提法，禁止空喊口号；没有证据时用“形成/体现/指向”，不用“真正实现/完美/领先”。提法必须能在后文兑现，否则删掉。"""

CORE_QUESTIONS = {
    "C1": "每个数字、标准、事实性断言都能指到来源或算式吗？",
    "C2": "每个结论都有至少一条证据/计算/授权依据吗？",
    "C3": "合同要求回答的问题都答了吗？没答的登记 gap（owner/stage）了吗？",
    "C4": "材料冲突都并列披露、不擅自裁决了吗？",
    "C5": "有没有编事实、编标准、编审批/结论，或超出源包授权？",
    "C6": "共享数字、术语、表/图编号与章登记表一致吗？",
}


def _mode(config: dict, name: str, default: str) -> str:
    return str(((config.get("pipeline") or {}).get("adapters") or {})
               .get(name) or default)


def _command(config: dict, name: str):
    return ((config.get("pipeline") or {}).get("adapters") or {}).get(name)


def _run(command, payload: dict, project: pathlib.Path,
         timeout: int = 900) -> dict:
    if not command:
        raise AdapterError("adapter command is not configured")
    if isinstance(command, str):
        cmd = shlex.split(command)
    elif isinstance(command, (list, tuple)):
        cmd = [str(x) for x in command]
    else:
        raise AdapterError("adapter command must be a string or list")
    proc = subprocess.run(
        cmd, input=json.dumps(payload, ensure_ascii=False),
        capture_output=True, text=True, timeout=timeout,
        cwd=str(project),
    )
    if proc.returncode != 0:
        raise AdapterError(
            "adapter command failed rc=%s stderr=%s" %
            (proc.returncode, (proc.stderr or "")[-2000:]))
    text = (proc.stdout or "").strip()
    try:
        return json.loads(text)
    except Exception:
        # Permit a command that logs a few lines before the JSON object.
        for line in reversed(text.splitlines()):
            line = line.strip()
            if line.startswith("{"):
                try:
                    return json.loads(line)
                except Exception:
                    continue
    raise AdapterError("adapter did not return a JSON object: %s" % text[-1000:])


def argument_source(project: pathlib.Path, section: str, contract: dict,
                    config: dict) -> dict:
    mode = _mode(config, "argument", "fixture")
    if mode == "fixture":
        rel = ((config.get("pipeline") or {}).get("fixture_argument_path")
               or "_argument/{section}.json")
        path = (project / rel.format(section=section)).resolve()
        if not path.is_file():
            raise AdapterError("argument fixture not found: %s" % path)
        raw = json.loads(path.read_text(encoding="utf-8"))
        if isinstance(raw, dict) and isinstance(raw.get("argument"), dict):
            raw = raw["argument"]
        return raw
    if mode == "command":
        payload = {
            "stage": "argument",
            "project": str(project),
            "section": section,
            "contract": contract,
            "source_manifest": (config.get("chapter") or {}).get("source_manifest"),
            "shared_facts": (config.get("chapter") or {}).get("shared_facts"),
            "numbering": (config.get("chapter") or {}).get("numbering"),
            "glossary": (config.get("chapter") or {}).get("glossary"),
            "core_questions": CORE_QUESTIONS,
            "ruleset": config.get("pipeline") or {},
        }
        out = _run(_command(config, "argument_command"), payload, project)
        if isinstance(out, dict) and isinstance(out.get("argument"), dict):
            out = out["argument"]
        if not isinstance(out, dict) or "claims" not in out:
            raise AdapterError("argument adapter returned no claims")
        return out
    raise AdapterError("unknown argument adapter: %s" % mode)


def qa_stage(arg: dict, ctx, config: dict) -> dict:
    mode = _mode(config, "qa", "rule")
    if mode == "rule":
        return stages.qa_a(arg, ctx)
    if mode == "command":
        payload = {
            "stage": "qa", "project": str(ctx.project),
            "section": ctx.section, "contract": ctx.contract,
            "argument": arg, "core_questions": CORE_QUESTIONS,
            "ruleset": ctx.ruleset,
        }
        out = _run(_command(config, "qa_command"), payload, ctx.project)
        if not isinstance(out, dict) or "verdict" not in out:
            raise AdapterError("qa adapter returned invalid result")
        out.setdefault("findings", [])
        return out
    raise AdapterError("unknown qa adapter: %s" % mode)


def audit_stage(arg: dict, ctx, config: dict, variant: str = None) -> dict:
    mode = _mode(config, "audit", "rule")
    if mode == "rule":
        return stages.audit_a(arg, ctx)
    if mode == "command":
        payload = {
            "stage": "audit", "project": str(ctx.project),
            "section": ctx.section, "contract": ctx.contract,
            "argument": arg, "core_questions": CORE_QUESTIONS,
            "audit_variant": variant or "A",
            "ruleset": ctx.ruleset,
        }
        out = _run(_command(config, "audit_command"), payload, ctx.project)
        if not isinstance(out, dict) or "verdict" not in out:
            raise AdapterError("audit adapter returned invalid result")
        out.setdefault("findings", [])
        if not str(out.get("signature") or "").startswith("sha256:"):
            payload_sig = {k: out.get(k) for k in
                           ("section", "verdict", "findings")}
            out["signature"] = "sha256:" + stages.sha256_bytes(
                stages.canon(payload_sig))
        return out
    raise AdapterError("unknown audit adapter: %s" % mode)


def render_stage(arg: dict, ctx, config: dict) -> tuple:
    mode = _mode(config, "render", "template")
    if mode == "template":
        return stages.render_template(arg, ctx)
    if mode == "command":
        payload = {
            "stage": "render", "project": str(ctx.project),
            "section": ctx.section, "contract": ctx.contract,
            "argument": arg, "core_questions": CORE_QUESTIONS,
            "style": (ctx.ruleset or {}).get("style") or {},
            "style_guide": THINK_TANK_STYLE,
            "ruleset": ctx.ruleset,
        }
        out = _run(_command(config, "render_command"), payload, ctx.project)
        if not isinstance(out, dict) or not isinstance(out.get("draft"), str):
            raise AdapterError("render adapter returned no draft")
        draft = out["draft"]
        rmap = out.get("render_map")
        if not isinstance(rmap, dict):
            rmap = stages.parse_render_map(draft)
        return draft, rmap
    raise AdapterError("unknown render adapter: %s" % mode)
