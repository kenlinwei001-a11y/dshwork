# workdsh-plugin-report-runtime（staging shell）

WorkDSH **host-only** 插件壳，给 report-runtime 的 Python MVP 注册 6 个 agent 工具。
不带右栏面板、不带 HTTP 路由、不装 live、不改 profile。

## 文件

```text
dist/index.js                 # 宿主入口：defineTool + ctx.tools.register
runtime/report_runtime.py     # MVP Python runtime 的包内副本（含 revert-last --author）
runtime/schema.sql            # commits/blobs/tree_entries/refs/events/gate_results
cordis.patch.yml              # bundle patch：insert workdsh-report-runtime
package.json                  # dsh.bundle.patch -> cordis.patch.yml
```

## 工具

| 工具 | 参数 | 作用 | 写? |
|---|---|---|---|
| `report_status` | `project` | HEAD / commits / dirty sections | 否 |
| `report_checkpoint` | `project`, `message?`, `author?` | 将 `teams/write/*.md` 快照成 commit/tree/blobs | 是（项目 DB） |
| `report_diff` | `project`, `from_id`, `to_id` | 两个 commit 的节级增删改 | 否 |
| `report_revert_last` | `project`, `confirm=true`, `author?` | 恢复 HEAD 的 parent 树并生成 revert commit | 是（项目 DB + 正文文件） |
| `probe_status` | `project` | `pid_ledger` 状态计数、`pid_events` 数、HEAD | 否 |
| `probe_missing` | `project`, `limit?` | `pid_ledger` 中 `state='missing'` 的清单 + `evidence_hint` | 否 |

所有工具返回统一形状：

```json
{ "ok": true, "summary": "...", "data": { "...": "Python 原始返回" } }
```

失败返回 `ok=false` + `error`，不抛异常给会话。

## 运行时解析

1. `REPORT_RUNTIME_SCRIPT`：显式指定 `report_runtime.py` 绝对路径。
2. `<plugin>/runtime/report_runtime.py`：安装后的包内路径。
3. `<plugin>/../report_runtime.py`：staging MVP 布局。

Python 解释器：`REPORT_RUNTIME_PYTHON` > `PYTHON` > `python3`。

项目解析：
- `project` 为绝对路径：直接使用。
- `project` 为项目名：Python 用 `SHAPE_PKG_PROJECTS` 解析；插件会把
  `REPORT_RUNTIME_PROJECTS` 映射到该环境变量。

可选环境变量：

```text
REPORT_RUNTIME_SCRIPT=/abs/path/report_runtime.py
REPORT_RUNTIME_PYTHON=/usr/bin/python3
REPORT_RUNTIME_PROJECTS=/abs/path/to/可研项目
REPORT_RUNTIME_CWD=/abs/path/to/working/dir
```

## 安装（未执行）

这里只写步骤，本轮**没有安装、没有改 profile、没有重启**。

```bash
# 0) 目标：一个隔离 profile，不动 preview
PROFILE_HOME=/path/to/isolated-dsh-home
PROFILE_NAME=report-lab
PKG=/Users/apple/workdsh-loops/LOOP-20261204-02-writing-core/PLUGIN-report-runtime/workdsh-plugin-report-runtime

# 1) 复制包
mkdir -p "$PROFILE_HOME/profiles/$PROFILE_NAME/node_modules"
cp -R "$PKG" "$PROFILE_HOME/profiles/$PROFILE_NAME/node_modules/workdsh-plugin-report-runtime"

# 2) profile package.json：
#    dependencies 加 "workdsh-plugin-report-runtime": "0.1.0"
#    dsh.profile.bundles 末尾追加 "workdsh-plugin-report-runtime"
#    （手工编辑或用 dsh plugin add；本机 pnpm/dsh add 的坑见部署台账）

# 3) 启动/重启隔离 profile
DSH_HOME="$PROFILE_HOME" dsh --profile "$PROFILE_NAME"
```

验收：

1. 启动日志出现 `report-runtime` 工具注册（或至少无 `tool registration failed`）。
2. 新会话里 6 个工具可列出。
3. 用 `project=/abs/path/to/可研项目/loop-51-ab` 调 `report_status`：
   初始应为 `head=null, commits=0, dirty=[]`。
4. `report_checkpoint` 后 `report_status` 的 `head` 非空、`dirty=[]`。
5. `probe_status` 返回 `pid_ledger_total` 与 live `loop-将台乡` 的 429 行口径一致
   （B 副本的 DB 是复制来的）。
6. `report_revert_last` 只在临时副本上测，且必须带 `confirm=true`。

## 安全边界

- 不注册路由，不监听端口，不写 WorkDSH 存储。
- `report_checkpoint`/`report_revert_last` 只写目标项目的 `报告上下文.db`
  和 `teams/write/*.md`；`report_revert_last` 会删除不在 parent tree 的节文件。
- `report_revert_last` 强制 `confirm=true`；没有 checkpoint 时不要用。
- 不参与 `submit_draft` 门禁；本插件只是工具壳，不改现有 10 章专家。
- 不把 `pid_*` 探针写进全局章节技能；工具只给显式调用它的会话/团队。
