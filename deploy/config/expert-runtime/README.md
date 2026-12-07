# 可研专家运行时（开箱包）

包含让抽取专家与写作团真正跑起来的运行时资产：

- `形包/mcp/`：`shape_package` 与 `standards_library` MCP 服务；
- `形包/交付/形包模板.yaml`：学校类可研形包模板（I1 输入）；
- `形包/判据注册表.yaml`、`形包/mcp/标准库.json`；
- `gen/pid_probe.py`、`section_state.py`、`self_check.py`、`audit_precheck.py`、`check_helpers.py`；
- `可研项目/_template/`：空项目模板（DB schema、standards、gen、teams/write）；
- `plugins/workdsh-plugin-report-runtime/`：报告 VCS 插件包。

安装：

```bash
bash deploy/scripts/install-expert-runtime.sh [DSH_HOME] [AGENTS_HOME]
```

安装器会：
1. 复制运行时到 `$DSH_HOME/expert-runtime`；
2. 在 `$DSH_HOME/可研项目/_template` 放空白项目模板；
3. 在 dsh 侧 `mcp_connector.json` 注册 `shape_package` / `standards_library`
   （指向 `$DSH_HOME/expert-runtime/形包/mcp`，设置 `SHAPE_PKG_PROJECTS`）；
4. 把 `workdsh-plugin-report-runtime` 装进 profile node_modules 并加入 bundles。

装完重启服务。模板不含客户数据；新项目从 `_template` 复制。
