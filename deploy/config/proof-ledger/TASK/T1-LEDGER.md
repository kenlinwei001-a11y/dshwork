# T1 · Proof-Carrying Ledger 核心

交付 `TOOLS/proof_ledger.py`：

- 事件 append、哈希链、projection、capability、gate、commit、audit、checkpoint、recover、metrics。
- 只用 stdlib。
- 事件类型：task.open/obligation.load/evidence.attach/claim.propose/calc.verify/conflict.register/gap.register/challenge.raise/commit/audit.sign。
- capability 分 lead（write/commit）与 auditor（audit/checkpoint）。
- claim.propose、commit 必须带当前 projection_hash；过期拒绝。
- gate：proof debt=0 才允许 commit。
- audit：重放账本，重算 debt/Q，用 auditor 密钥签 audit.sign。
- recover：验 checkpoint 签名、重放后续、列出 pending。
- 5.3 seed：只读现有 applicability/claim_graph/body，生成账本报告，不写 live。

测试 `TESTS/test_proof_ledger.py` 覆盖 DOD 第 8 条。
