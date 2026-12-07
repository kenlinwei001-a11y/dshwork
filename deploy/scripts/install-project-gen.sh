#!/usr/bin/env bash
# 把存档的 gen 脚本安装到一个可研项目根目录（项目根下应有 teams/write/）。
# 用法：bash deploy/scripts/install-project-gen.sh <项目根> [--force]
set -euo pipefail

HERE="$(cd "$(dirname "$0")/.." && pwd)"
SRC="$HERE/config/project-gen/gen"
PROJECT="${1:-}"
FORCE="${2:-}"

if [ -z "$PROJECT" ] || [ ! -d "$PROJECT" ]; then
  echo "用法：bash deploy/scripts/install-project-gen.sh <项目根> [--force]" >&2
  exit 2
fi

DEST="$PROJECT/gen"
mkdir -p "$DEST"
for f in self_check.py audit_precheck.py check_helpers.py; do
  if [ -f "$DEST/$f" ] && [ "$FORCE" != "--force" ]; then
    echo "  skip  $DEST/${f}（已存在；覆盖加 --force）"
    continue
  fi
  cp -p "$SRC/$f" "$DEST/$f"
  echo "  install $DEST/${f}"
done
chmod +x "$DEST/self_check.py" "$DEST/audit_precheck.py" 2>/dev/null || true
echo "完成。项目：$PROJECT"
