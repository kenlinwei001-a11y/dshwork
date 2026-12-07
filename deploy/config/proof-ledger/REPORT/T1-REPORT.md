# T1 · Proof-Carrying Ledger 报告

## 结论

五项能力已经收敛为一个内核：**追加式证明账本**。

- 独立审计：`audit()` 重放账本、重算债务、用 auditor 密钥签 `audit.sign`；
- 上下文管理：`project(task)` 只返回义务/证据/未闭合 claim，返回 `projection_hash`；
- 权限与门禁：HMAC capability；write/commit/audit 分权；`commit` 要求 proof debt=0；
- 质量评测：`proof_debt` + `Q` + 维度数据，全部确定性计算；
- 失败恢复：签名 checkpoint + 验链 + replay + pending。

## 测试

```text
python3 TESTS/test_proof_ledger.py
asserts=20 fails=0
proof ledger: PASS
```

覆盖：哈希链篡改、无效/错任务 capability、过期 projection、债务阻断 commit、
auditor 分权、checkpoint 篡改、恢复重放。

```text
python3 ACCEPT/a1.py
110 / 110 True
```

## 5.3 真实 seed

用现有 `_applicability/5.3.json` + `_claim_graph/5.3.json` + DB + body 只读生成：

```text
events=629
obligations=17
claims=159
evidence=448
conflicts=5
gaps=8
proof_debt=14.5
quality=0.92328
gate=FAIL
audit verdict=FAIL（独立审计，不写 live）
```

阻断项主要是：

- 3 个正文批次引用（批次-02#43 等）未在账本 attach；
- 8 个 pending 缺口没有 owner/stage；
- 6 个义务 open/partial（部分 claim 只有标准引用、缺可解析证据）。

这正是 runtime 评测应有的效果：不是等写完再人工审，而是账本当场告诉你
“哪条义务还没被证明”。

## 边界

- 本 T1 完成的是账本内核与真实 5.3 的只读 seed；**尚未**把 `submit_draft` 硬接到
  账本门禁，也尚未让 chapter-writer 每段实时 append。
- capability/审计签名是本地 HMAC，不是跨组织非对称签名。
- 质量分覆盖可追溯性/覆盖/一致性，不覆盖“论证是否有说服力”；后者需要
  challenge/red-team 事件。
- 5.3 seed 是“把既有产物倒进账本”，不是 live writer 的实时行为。

## 下一阶段（LOOP-2）

1. `submit_draft` 前强制 `proof_ledger gate`；debt>0 直接拒绝；
2. chapter-writer 每段 append claim/evidence；
3. 39 节 baseline proof_vector + 变异召回 100%；
4. 审计签名改非对称或独立服务；
5. 接 workflow-lite 的任务投影（只发 `project(task)`，不发聊天记录）。
