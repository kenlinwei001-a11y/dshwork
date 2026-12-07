# DOD · Proof-Carrying Ledger

1. 追加式账本：事件哈希链；篡改可检测。
2. capability token：写/commit/audit 分权；无 token 写入被拒。
3. 上下文投影：`project(task)` 只返回义务/证据/未闭合 claim，不返回聊天历史；projection_hash 过期被拒。
4. 质量评测：proof debt + Q + 维度分，全部从账本确定性计算。
5. 独立审计：auditor 用独立密钥重放并签 `audit.sign`；写手无法伪造。
6. 失败恢复：checkpoint + recover 验链、重建投影、列出 pending。
7. 5.3 只读 seed：能从现有 applicability/claim_graph 生成账本报告，不写 live。
8. 测试覆盖：哈希篡改、无权限、过期上下文、债务阻断、审计签名、恢复。
