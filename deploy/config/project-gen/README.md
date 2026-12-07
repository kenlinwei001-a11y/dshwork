# 项目级 gen 工具存档

这里放 `可研项目/<项目>/gen/` 需要的三个脚本：

- `self_check.py`
- `audit_precheck.py`
- `check_helpers.py`

它们不是 skill，也不是 deploy/config 自动安装项。新项目或同事的部署里没有 `gen/` 时，
团队写作流程的 qa/audit 步骤会报 `gen/self_check.py: No such file`。

安装到某个工作区根（其下应有 `可研项目/`）：

```bash
bash deploy/scripts/install-project-gen.sh /path/to/工作区根
```

脚本默认不覆盖已有的 `gen/*.py`；确认要覆盖加 `--force`。
