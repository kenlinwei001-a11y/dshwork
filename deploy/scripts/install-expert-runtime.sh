#!/usr/bin/env bash
# 安装可研专家运行时（shape_package / standards_library / 项目模板 / report-runtime）。
# 用法：bash deploy/scripts/install-expert-runtime.sh [DSH_HOME] [AGENTS_HOME]
set -euo pipefail

HERE="$(cd "$(dirname "$0")/.." && pwd)"
REPO="$(cd "$HERE/.." && pwd)"
SRC="$HERE/config/expert-runtime"
DSH_HOME="${1:-$HOME/workdsh/.test-runtime/preview}"
AGENTS_HOME="${2:-$HOME/.agents}"
RUNTIME="$DSH_HOME/expert-runtime"
PROJECTS="$DSH_HOME/可研项目"
PROFILE="$DSH_HOME/profiles/preview"

if [ ! -d "$SRC" ]; then echo "缺少 $SRC" >&2; exit 1; fi
if [ ! -d "$DSH_HOME" ]; then echo "DSH_HOME 不存在：$DSH_HOME" >&2; exit 1; fi
mkdir -p "$RUNTIME" "$PROJECTS"

echo "== 1/4 复制运行时 =="
rm -rf "$RUNTIME/形包" "$RUNTIME/gen" "$RUNTIME/plugins"
cp -R "$SRC/形包" "$RUNTIME/形包"
cp -R "$SRC/gen" "$RUNTIME/gen"
cp -R "$SRC/plugins" "$RUNTIME/plugins"
# 清掉缓存/数据目录
find "$RUNTIME" -type d -name '__pycache__' -prune -exec rm -rf {} + 2>/dev/null || true
rm -rf "$RUNTIME/plugins/workdsh-plugin-report-runtime/可研项目" 2>/dev/null || true
find "$RUNTIME" -name '.DS_Store' -delete 2>/dev/null || true
echo "  -> $RUNTIME"

echo "== 2/4 项目模板 =="
if [ ! -d "$PROJECTS/_template" ]; then
  cp -R "$SRC/可研项目/_template" "$PROJECTS/_template"
  echo "  -> $PROJECTS/_template"
else
  echo "  已存在，保留：$PROJECTS/_template"
fi
# 团队脚本在“工作区根”的 gen/ 下运行（ROOT=工作区，项目在 ROOT/可研项目/<名>）。
mkdir -p "$DSH_HOME/gen"
for f in self_check.py audit_precheck.py check_helpers.py section_state.py pid_probe.py; do
  if [ ! -f "$DSH_HOME/gen/$f" ]; then cp -p "$RUNTIME/gen/$f" "$DSH_HOME/gen/$f"; fi
done
chmod +x "$DSH_HOME/gen/self_check.py" "$DSH_HOME/gen/audit_precheck.py" 2>/dev/null || true
# 让工作区根的 gen 与项目都找得到形包：稳定软链（不覆盖真实目录）。
if [ ! -e "$DSH_HOME/形包" ]; then
  ln -s "$RUNTIME/形包" "$DSH_HOME/形包"
fi

echo "== 3/4 注册 MCP 连接器 =="
python3 - "$DSH_HOME" "$RUNTIME" "$PROJECTS" <<'PY'
import json, pathlib, sys, time
home, runtime, projects = sys.argv[1:4]
p = pathlib.Path(home) / "storages" / "mcp_connector.json"
if p.is_file():
    data = json.loads(p.read_text(encoding="utf-8"))
else:
    data = {"unit": {"name": "mcp_connector", "version": 1}, "global": None,
            "tables": {"connections": {}, "grants": {}, "catalog": {},
                       "snapshots": {}, "governance": {},
                       "connection_scopes": {}, "tool_catalog": {}}}
tables = data.setdefault("tables", {})
conns = tables.setdefault("connections", {})
now = int(time.time() * 1000)
def entry(key, title, server, script):
    return {
        "key": key, "connectorId": "__custom__", "kind": "manual", "name": title,
        "transport": "stdio", "command": "python3",
        "args": [str(pathlib.Path(runtime) / "形包" / "mcp" / script)],
        "env": {
            "SHAPE_PKG_ROOT": str(pathlib.Path(runtime) / "形包"),
            "SHAPE_PKG_PROJECTS": str(projects),
            "PID_PROBE_SCRIPT": str(pathlib.Path(runtime) / "gen" / "pid_probe.py"),
        },
        "cwd": str(pathlib.Path(runtime) / "形包"),
        "serverName": server, "headers": {}, "enabled": True,
        "injectionMode": "always", "createdAt": now, "updatedAt": now,
    }
conns["custom-shape_package"] = entry(
    "custom-shape_package", "形包模板服务", "shape_package", "shape_server.py")
conns["custom-standards_library"] = entry(
    "custom-standards_library", "标准库服务", "standards_library", "standards_server.py")
p.parent.mkdir(parents=True, exist_ok=True)
p.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
print("  ->", p)
PY

echo "== 4/4 安装 report-runtime 插件 =="
if [ -d "$PROFILE" ]; then
  mkdir -p "$PROFILE/node_modules"
  rm -rf "$PROFILE/node_modules/workdsh-plugin-report-runtime"
  cp -R "$RUNTIME/plugins/workdsh-plugin-report-runtime" "$PROFILE/node_modules/"
  python3 - "$PROFILE" <<'PY'
import json, pathlib, sys
p = pathlib.Path(sys.argv[1]) / "package.json"
data = json.loads(p.read_text(encoding="utf-8"))
bundles = data.setdefault("dsh", {}).setdefault("profile", {}).setdefault("bundles", [])
if "workdsh-plugin-report-runtime" not in bundles:
    bundles.append("workdsh-plugin-report-runtime")
    p.write_text(json.dumps(data, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print("  -> bundle 已加入", p)
else:
    print("  -> bundle 已存在", p)
PY
else
  echo "  警告：未找到 $PROFILE，report-runtime 插件未安装" >&2
fi

cat <<EOF

安装完成。下一步：
  1. 重启服务：bash deploy/scripts/restart-preview.sh
  2. 复制项目模板：cp -R "$PROJECTS/_template" "$PROJECTS/<项目名>"
  3. 编辑项目名下的 project_profile.json（模板为 project_profile.template.json）
  4. 配 API Key；在 MCP 页面确认 shape_package / standards_library 已连接。
EOF
