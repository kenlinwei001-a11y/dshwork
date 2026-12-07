#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""抽取侧 MCP：只暴露「按块取、按块交、标准、快照、反馈、覆盖率」8 个工具。

实现全部在 _core.py；本文件只做白名单过滤，防止抽取 agent 误调写作侧工具。
"""
import pathlib
import sys

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))
from _mcp import serve  # noqa: E402
from _core import EXTRACT_TOOLS, dispatch as _dispatch  # noqa: E402

TOOLS = EXTRACT_TOOLS                       # 抽取侧 8 个工具
_ALLOWED = {t["name"] for t in TOOLS}


def dispatch(name, arguments):
    """只放行抽取侧工具；其它名字直接报错，避免跨侧误用。"""
    if name not in _ALLOWED:
        raise ValueError(f"extract_server 不提供工具 {name}")
    return _dispatch(name, arguments)


if __name__ == "__main__":
    serve("shape-extract", "0.2.0", TOOLS, dispatch)
