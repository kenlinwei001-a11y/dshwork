#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""形包模板 MCP 兼容入口（聚合抽取侧 + 写作侧全部工具）。

历史调用方仍可按原方式使用：
    python3 形包/mcp/shape_server.py
    import shape_server as srv
    srv.add_conclusion(...) / srv.affected(...)

实际实现已拆到 _core.py；extract_server.py 与 write_server.py 分别只暴露
各自一侧的工具，这里保留全量工具与模块级函数，保证旧脚本不报错。
"""
import pathlib
import sys

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))
from _mcp import serve  # noqa: E402
from _core import *  # noqa: E402,F401,F403
from _core import (  # noqa: E402  兼容旧脚本对私有 helper 的引用
    ALL_TOOLS,
    _anchor,
    _chapter_of,
    _db,
    _ensure_schema,
    _gap_need_text,
    _kind,
    _pid,
    _status,
    dispatch,
    normalize_fact_key as _normalize_fact_key_impl,
)
import _probe  # noqa: E402  PID 探针适配层（第 2 路）


def normalize_fact_key(slot):
    """全局事实身份（12 位 sha1）；实现见 _core.normalize_fact_key。

    保留这个同名入口，是为了让写入路径（_core.write_slot）与迁移脚本
    （gen/migrate_fact_key.py）共用同一套规范化规则。
    """
    return _normalize_fact_key_impl(slot)


PROBE_TOOLS = [
    {"name": "pid_status",
     "description": "PID 探针状态：五类计数（filled/pending/missing/orphan/dangling）+ 本节明细 + 最近判据失败。成功调用会写入 probe_consults，作为 G-PROBE-CONSULT 的交稿前置证据。",
     "inputSchema": {"type": "object", "properties": {
         "project": {"type": "string"},
         "section": {"type": "string", "description": "可选：只看本节明细"}},
         "required": ["project"]}},
    {"name": "pid_missing",
     "description": "未完成清单：缺槽/有槽无值/悬空引用，每条带 evidence_hint（模板块 evidence，缺省退回 search_hints+inputs）与责任方建议。",
     "inputSchema": {"type": "object", "properties": {
         "project": {"type": "string"},
         "section": {"type": "string", "description": "可选：只看本节"},
         "limit": {"type": "integer", "description": "默认 50，最大 500"}},
         "required": ["project"]}},
    {"name": "pid_checkpoint",
     "description": "打 PID 检查点：调用 gen/pid_probe.py checkpoint，返回 run_id 与 diff 摘要；脚本未就绪时返回 ok=false 并写日志。",
     "inputSchema": {"type": "object", "properties": {
         "project": {"type": "string"},
         "note": {"type": "string", "description": "检查点说明，如「第5章 5.1 交稿」"}},
         "required": ["project", "note"]}},
    {"name": "pid_diff",
     "description": "检查点差分：value_changed 与 cited 分开列，并带关联节；可按 run_id / section 过滤。",
     "inputSchema": {"type": "object", "properties": {
         "project": {"type": "string"},
         "run_id": {"type": "string", "description": "可选：指定检查点"},
         "section": {"type": "string", "description": "可选：只看本节"}},
         "required": ["project"]}},
    {"name": "pid_log",
     "description": "PID 检查点历史（run_id / 时间 / note / 摘要）。",
     "inputSchema": {"type": "object", "properties": {
         "project": {"type": "string"},
         "limit": {"type": "integer", "description": "默认 20，最大 200"}},
         "required": ["project"]}},
    {"name": "version_checkpoint",
     "description": "版本层检查点：把当前工作树写成 commit、收编待提交事件并落 gate_results；返回 commit_id / tree_hash / events_absorbed / gate_results 数量。失败返回 ok=false 并写 评估/probe-gate.log。",
     "inputSchema": {"type": "object", "properties": {
         "project": {"type": "string"},
         "note": {"type": "string", "description": "检查点说明，如「第5章 5.1 交稿」"}},
         "required": ["project", "note"]}},
    {"name": "version_revert",
     "description": "版本层回滚：撤销最近一次变化（工作区脏则回到 HEAD，否则回退到 parent），写 revert commit 并做 file↔DB 计数核对；返回 ok / tree_hash / mismatches（原样回传）。失败返回 ok=false 并写日志。",
     "inputSchema": {"type": "object", "properties": {
         "project": {"type": "string"}},
         "required": ["project"]}},
    {"name": "version_log",
     "description": "版本层提交历史（只读）：最近 commits 的 id/parent/at/kind/message，tree_hash 只回前 12 位。",
     "inputSchema": {"type": "object", "properties": {
         "project": {"type": "string"},
         "limit": {"type": "integer", "description": "默认 20，最大 200"}},
         "required": ["project"]}},
]

TOOLS = ALL_TOOLS + PROBE_TOOLS             # 抽取 8 + 写作 25 + 探针 8 = 41 个


def dispatch_with_probe(name, arguments):
    """探针工具走 _probe（失败也返回 ok=false）；其余保持原分发。"""
    if name in _probe.PROBE_TOOL_NAMES:
        try:
            return _probe.call_tool(name, arguments or {})
        except Exception as exc:        # noqa: BLE001 - 工具不得把异常抛给 agent
            import _probe as _p
            _p.log_gate_failure(name, (arguments or {}).get("project"),
                                (arguments or {}).get("section"), "error",
                                f"{type(exc).__name__}: {exc}")
            return {"ok": False, "tool": name,
                    "error": f"{type(exc).__name__}: {exc}"}
    return dispatch(name, arguments)


if __name__ == "__main__":
    # _core._run_submit_gates 以相对路径读取「形包/判据注册表.yaml」；
    # MCP 宿主可能从任意 cwd 启动服务，这里在进程入口固定到工作区根目录，
    # 确保 G-PROBE-CONSULT / G-PROBE-CHECKPOINT 等 submit 门禁不会因 cwd 漂移而静默失效。
    import os as _os
    _os.chdir(str(pathlib.Path(__file__).resolve().parents[2]))
    serve("shape-package", "0.2.0", TOOLS, dispatch_with_probe)
