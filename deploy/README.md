# deploy/ — 本地部署的补丁与模板

这个目录存在的理由：**本机部署里那些"只在本地、一升级就没"的改动，必须在这里有可重放的来源**，否则换机器、重装、升级之后就会静默失效——那是隐患，不是配置。

> Windows 用户用 Web 浏览模式时，推荐走 [WINDOWS-WSL.md](WINDOWS-WSL.md) 的 WSL2 方案：
> 应用、技能、MCP、semantica 都跑在 WSL 里，Windows 浏览器访问 `127.0.0.1:18989`。
>
> 专家预设不要手工编辑；发布、迁移、恢复后请跑 `node deploy/scripts/check-expert-presets.mjs`，
> 具体规则见 [EXPERT-PRESET-INTEGRITY.md](EXPERT-PRESET-INTEGRITY.md)。
>
> 审计事件按时间归档：默认保留 30 天，旧事件按月归档；见 [AUDIT-RETENTION.md](AUDIT-RETENTION.md)。


## 一键部署入口（按平台选一个）

| 平台 | 入口 | 服务方式 | 说明 |
| --- | --- | --- | --- |
| Windows（WSL2） | `deploy/bootstrap-windows.ps1` | nohup（WSL 内） | 浏览器访问 127.0.0.1:18989；见 `deploy/BOOTSTRAP-WINDOWS.md` |
| Linux 服务器 | `deploy/bootstrap-linux.sh` | systemd（`workdsh-preview`） | 支持反代/直连；见 `deploy/SERVER-LINUX.md` |
| Docker | `deploy/docker/docker-compose.yml` | 容器 + 数据卷 | 见 `deploy/docker/README.md` |
| macOS 本机 | `deploy/scripts/setup-all.sh` | launchd | 原有流程 |

三者都共用同一份存档（`deploy/config/`）与同一套安装脚本，装完数量一致。
Web 预览的 `preview:install` 会随安装一并启用 `dshmarket`、`@cocofhu/skillhub` 与 `@xiaoso/dsh-workflow-lite`（轻量工作流），无需手动装插件。
改了专家或技能后，推送前跑 `bash deploy/scripts/export-local-config.sh` 刷新存档。
## 目录内容

| 路径 | 是什么 | 什么时候用 |
| --- | --- | --- |
| `patches/semantica-0.7.0-graph-analytics.patch` | 修 semantica 0.7.0 `get_graph_analytics` 的三个上游 bug | 装/升级 semantica 后 |
| `patches/dsh-mcp-connector-hide-sidebar-entry.patch` | 让 `dsh-mcp-connector` 不再往左侧栏塞「MCP连接器」入口 | **每次插件升级后** |
| `patches/workflow-lite/` | 给「轻量工作流」加左侧导航与右侧面板入口；`write_node` 的 `rule` 支持纯文本/对象（幂等 Node 补丁） | 每次重装/升级 `@xiaoso/dsh-workflow-lite` 后（reapply 会自动跑） |
| `scripts/install-mcp-servers.sh` | 装 MCP 服务端程序包（playwright / filesystem / sequential-thinking） | 新机器（不跑则这两条 MCP 连不上） |
| `scripts/install-semantica-mcp.sh` | 建 venv + 装 semantica + 打补丁 + 生成连接器定义 | 新机器 / 升级 semantica |
| `scripts/install-local-config.sh` | 把 `config/` 装进部署（技能/专家/MCP/预设/workflow-lite），并改写写死的路径 | 新机器、配置有更新后 |
| `scripts/install-project-gen.sh` | 把工作区根的 `gen/` 工具（self_check / audit_precheck / check_helpers）装到工作区 | 新建/导入工作区后 |
| `scripts/install-expert-runtime.sh` | 装 shape_package / standards_library MCP、空白项目模板、report-runtime 插件 | 新机器（通常由 install-local-config.sh 自动调用） |
| `scripts/export-session.sh` / `import-session.sh` | 会话（含产出文档）的导出与导入 | 交接会话时 |
| `scripts/check-expert-presets.mjs` | 巡检专家预设与冻结修订是否逐字符/逐字节一致（防 `experts/package-drift`） | 发布/迁移/恢复专家后 |
| `scripts/archive-audit-events.py` | 按时间归档审计事件（默认保留 30 天，旧事件按月打包） | 审计文件数增长时 / 每日自动 |
| `scripts/restart-preview.sh` | 稳妥重启预览，等待端口并打印本次启动的访问 URL | 更新、重建或重启后 |
| `scripts/doctor.sh` | 一键巡检服务、文件句柄、数据量、专家预设和最近启动错误 | 启动前 / 定期 / 异常时 |
| `scripts/reapply-local-patches.sh` | 重打"会被升级冲掉"的补丁（dsh-mcp-connector 侧栏、workflow-lite 导航/面板/rule 宽容；可重复执行） | `dsh plugin add/update` 或重装 profile 后 |
| `config/` | 技能 / 专家 / MCP 连接器 / Agent 预设 / workflow-lite 工作流 / 项目 gen / 专家运行时（形包 MCP、空白项目、report-runtime）的**存档** | 由 `install-local-config.sh`（项目 gen 可用 `install-project-gen.sh`）安装 |
| `mcp-servers/` | MCP 服务端程序包的 `package.json` + `package-lock.json` | 由 `install-mcp-servers.sh` 使用 |
| `connectors/*.json` | MCP 连接器定义（部署里登记用） | 重建部署时 |
| `launchd/com.workdsh.preview.plist.template` | launchd 服务模板（含 `KeepAlive`，进程挂了会自动拉起） | 新机器 |

## 为什么这些补丁非打不可

**semantica 0.7.0 的三个硬 bug**（不修则 `get_graph_analytics` 必坏）：

1. `kg/centrality_calculator.py` 与 `kg/community_detector.py` 把 `graph.nodes`（字典属性）当函数调 → `'dict' object is not callable`
2. `mcp_server/__init__.py` 把 PageRank 的嵌套返回 `{centrality, rankings}` 当扁平结构排序 → `'<' not supported between 'dict' and 'list'`
3. 同文件：`edge_count` 读的是不存在的属性（恒 0）、`community_count` 数的是字典键个数（恒 4）——**不报错但数字是错的**

**`dsh-mcp-connector` 的侧栏入口**：插件支持的开关读的是设置命名空间 `mcp-connector`，而该命名空间在 dsh 0.2.0 下不被服务 ⇒ 客户端取不到值、按代码回落到"显示"。所以只能改包内默认值。

**「轻量工作流」的导航/面板入口**：原版插件只提供画布主体；本机的 `deploy/patches/workflow-lite/` 补丁给它加左侧导航入口和右侧面板 tab。补丁改的是 `node_modules/@xiaoso/dsh-workflow-lite/lib/client.js`，重装或升级插件后会消失；`reapply-local-patches.sh` 会幂等重打，bootstrap 新机器时也会自动跑。
同一目录下的 `patch-workflow-lite-rule.mjs` 修改 `lib/index.mjs`：`write_node` 的 `outputs[].rule` 继续接受纯文本，并新增 `rule_object`（对象）由插件转成文本，避免模型把 JSON 塞进字符串导致工具参数坏掉。

## 一条必须记住的规则

**同一个 `serverName` 只能出现在一处连接器存储里。** 本机有两套：

- `storages/workdsh_connectors/definitions/` —— 「专家·技能·连接器」→「连接器」页读这份
- `storages/mcp_connector.json` —— 「MCP连接器」弹窗（dsh 插件）读这份

两套都会真正拉起进程；同名同现 ⇒ 后注册的那个报 `serverName "X" is already in use`，且"谁赢"不确定（改了一份配置可能不生效）。新增 MCP 时先两边各查一遍。

## 复现一个完整部署的步骤

```bash
# 0. 环境：Node >=22、npm、python3.11（semantica 要求 >=3.10,<3.14，系统自带的 3.9 不行）
git clone <repo> && cd <repo>

# 1. 交付包本体（建 venv、装依赖、装 6 个 skill）
bash knowledge/setup.sh

# 2. MCP 服务端程序包（playwright / filesystem）—— 不跑这步，那两条 MCP 连不上
bash deploy/scripts/install-mcp-servers.sh

# 3. semantica MCP（建 venv + 装包 + 打上游 bug 补丁）
bash deploy/scripts/install-semantica-mcp.sh

# 4. 把存档的配置装进部署：技能 / 专家 / MCP 连接器 / Agent 预设 / workflow-lite 工作流
#    —— 只克隆不跑这步，系统里看不到这些内容（deploy/config/ 只是存档，不会自动生效）
bash deploy/scripts/install-local-config.sh [DSH_HOME] [DSH_AGENTS_HOME]
#    会改写存档里写死的原作者路径；装完告警哪些 MCP 的命令不存在

# 5. 会话（可选，看你要交接哪几条）
bash deploy/scripts/import-session.sh "会话记录/2026-10-13-可研报告处理为资产域并打包"

# 6. 服务：按 deploy/launchd/*.template 填好路径后放进 ~/Library/LaunchAgents/

# 7. 每次插件升级后
bash deploy/scripts/reapply-local-patches.sh
```

### 同事还需要自己做的（不随仓库走）

- **模型 API Key**：`<DSH_HOME>/.credentials.yaml` 里的 `DEEPSEEK_API_KEY` 是**本机凭据，不入库**。
  对方要配自己的 key，否则 LLM 不通（界面上会弹「添加一个 API Key」）。这是**故意的**。
- **只带了 3 条会话**：本机共有 90+ 条，仓库里只导出了可研相关那几条。
- **项目正文/DB 不在 deploy/config**：`可研项目/<项目>/teams/write/`、`报告上下文.db`、`project_profile.json`、`_pipeline/` 是项目数据，不随配置存档走；需要时用 `export-session.sh`/项目拷贝交接。
- **项目 gen 脚本在工作区根**：`gen/self_check.py`、`gen/audit_precheck.py`、`gen/check_helpers.py` 要放在工作区根（其下有 `可研项目/`），不是项目目录；跑 `bash deploy/scripts/install-project-gen.sh <工作区根>`。没装时写作团的 qa/audit 会报文件不存在。
- **install-local-config.sh 报「命令不存在」时**，就是对应 MCP 的依赖没装——按上面的 2/3 步补。

## 关于 deploy/config/

这里是**存档**，不是安装好的配置。三个必须知道的点：

- **必须跑 `install-local-config.sh` 才会生效**——文件在仓库里 ≠ 系统里有。
- 存档里含原作者机器的绝对路径（`/Users/apple/...`），安装脚本会按下列规则改写：
  `.../Desktop/workdsh`→ 当前仓库根、`.../workdsh/.test-runtime/preview`→ 目标 DSH_HOME、
  `.../.venvs/semantica`→ 本机 venv、`.../workdsh-mcp-servers`→ `$MCP_SERVERS_ROOT`。
- `experts/bindings/` **不安装**：那是按会话 ID 绑定的状态，换机器后对应会话不存在。
  `plugin-manifest/` **也不安装**：里面的 package.json 写的是本机缓存 tarball 的绝对路径，
  属于安装产物，应由 `preview:install` 流程重新生成。
- `workflow-lite/` 会由 `install-local-config.sh` 装进 `<DSH_HOME>/workflow-lite/workflows/`；
  目标已有同名工作流时跳过，不覆盖。插件自带的「新工作流」起始模板不进存档。

### 会话记录（`../会话记录/`）是归档，不是可导入的会话

放进去的是原始 JSONL 文本。应用的会话列表读的是 `<DSH_HOME>/sessions/`，
所以**它们不会自动出现在界面的会话列表里**——要恢复某条会话上屏，需按应用格式放回
`<DSH_HOME>/sessions/<项目>/session-<id>/`（正文 `session.v4.jsonl.zstd`）
并在 `storages/session_projcache/sessions/` 补对应元数据；两者的 cwd 字段还需改成本机路径。
