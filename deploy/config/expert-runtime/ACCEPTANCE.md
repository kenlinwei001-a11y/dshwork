# 开箱安装验收（2026-12-07）

在临时 DSH_HOME 上执行完整安装：

```bash
bash deploy/scripts/install-local-config.sh /tmp/openbox-full /tmp/openbox-agents
```

结果：

- rc=0；
- 技能 67 个装入 agents；
- 专家 experts/preferences/revisions 装入；
- workflow-lite 15 个工作流装入；
- `expert-runtime` 装入 `/tmp/openbox-full/expert-runtime`；
- `gen/` 装入工作区根 `/tmp/openbox-full/gen`；
- 空白项目模板 `/tmp/openbox-full/可研项目/_template`；
- dsh 侧 `mcp_connector.json` 注册 `shape_package` / `standards_library`；
- profile bundles 加入 `workdsh-plugin-report-runtime`。

功能烟测：

```text
_core.list_blocks('5')            -> 188 blocks，首个 S-5.1-1
python3 gen/self_check.py 1.1 demo     -> rc=0
python3 gen/audit_precheck.py 1.1 demo -> rc=0
_core.section_status(demo,1.1)    -> ok
_core.submit_draft(demo,1.1,body) -> ok, body_sha256=019ab1a3eb348d0b
```

说明：临时 home 没有官方 `@deepseek-ai/dsh-tools`，直接 `node import` report-runtime
插件会缺 peer 依赖；真实部署由官方 DSH profile 提供。该插件已在 bundles 里，
重启后由宿主加载。

## 终验（2026-12-07 14:55）

在 `/tmp/openbox-final` 从零执行 `install-local-config.sh`：

```text
install rc=0
list_blocks('5')                 -> 188 blocks
gen/self_check.py 1.1 demo       -> rc=0
gen/audit_precheck.py 1.1 demo   -> rc=0
pid_status(demo, 1.1)            -> ok
section_status(demo, 1.1)        -> ok
submit_draft(demo, 1.1, body)    -> ok, body_sha256=019ab1a3eb348d0b
```

模板项目正文只有占位内容，self_check 报 C1 major 是写前预期，不是安装失败。
