#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""写作侧 MCP：节清单/节包/交稿/留白/回改/结论/波及/交付门禁/缺口清单。

实现全部在 _core.py；本文件只做白名单过滤，防止写作 agent 误调抽取侧工具。
"""
import pathlib
import sys

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))
from _mcp import serve  # noqa: E402
from _core import WRITE_TOOLS, dispatch as _dispatch  # noqa: E402

TOOLS = WRITE_TOOLS                         # 写作侧 25 个工具
_ALLOWED = {t["name"] for t in TOOLS}


def dispatch(name, arguments):
    """只放行写作侧工具；其它名字直接报错。"""
    if name not in _ALLOWED:
        raise ValueError(f"write_server 不提供工具 {name}")
    return _dispatch(name, arguments)


if __name__ == "__main__":
    serve("shape-write", "0.2.0", TOOLS, dispatch)
