# Proof-Carrying Ledger（runtime 评测原型）

独立账本内核：追加式哈希链 + capability + proof debt + 独立审计 + checkpoint/recover。

- `TOOLS/proof_ledger.py`：账本内核与 CLI；
- `TOOLS/proof_section.py`：从现有 applicability/claim_graph/DB 只读 seed；
- `TOOLS/proof_log.py`：agent 用 seed/append/gate/status；
- `TESTS/`：账本测试 + 变异自检；
- `ACCEPT/a1.py`：验收（130/130）；
- `REPORT/`：T1/T2 报告。

live 接线在 `skills/writing-core/scripts/` 与 `形包/mcp/_core.py`：
项目出现 `.proof-ledger/` 时，`submit_draft` 按 `observe/warn/block` 检查 proof debt。
本目录只是原型与测试存档，不由 install-local-config 安装。
