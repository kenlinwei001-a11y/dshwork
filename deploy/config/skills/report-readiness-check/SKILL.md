---
name: report-readiness-check
description: "可研报告送审/交付前的就绪检查。触发：某节或全篇准备交 audit/交付，需要确认论证、法定项、证据、表格、冲突、审批和构建包是否完整。不适用：替代 audit 判定、语言润色、写正文、单独批准。"
version: "1.0.0"
---

# Report Readiness Check · 可研交付就绪检查

它回答：

```text
这份材料是否完整到可以送 audit / 交付？
```

它不回答：

```text
论证是否成立？项目是否可行？是否批准？
```

这两类仍由 audit-reviewer 和人负责。

## 何时使用 / 不适用

**使用**

- 某节写完、polish 完，准备送 audit 前：`mode=pre_audit`
- audit 通过、准备交付/打包前：`mode=pre_delivery`
- 全篇 build 后，检查交付包
- 需要判断“还缺什么材料”而不是“结论对不对”

**不使用**

- 替 audit 出 PASS/FAIL
- 改正文
- 编造法定项/证据
- 语言润色
- 批准项目

## 输入

| 输入 | 必填 | 来源 | 校验 |
|---|---|---|---|
| project / section / scope | 是 | 调用方 | section 或 report |
| `_argument/<section>.json` | 是 | argument-brief | validator PASS |
| `_argument/<section>.revision.json` | 是 | argument-revision | validator PASS |
| 正文 | 是 | `teams/write/<section>.md` | BODY 标记；hash 可计算 |
| 节包/法定覆盖 | 是 | `get_section_pack` / `chapter-legal-coverage.yaml` | 与 brief 的 legal_items 对账 |
| 冲突/缺口 | 是 | `get_conflicts` / `list_blanks` | 有则进 readiness checks |
| 探针状态 | 是 | `pid_status` | 不可用 → 记录，不伪造 |
| audit 有效判定 | pre_delivery 必填 | evaluations/audit | 无有效 verdict → BLOCKED |
| 构建 | 全篇必填 | `report_build` | manifest/outputs 存在 |

## 工具与命令

| 工具/命令 | 参数 | 返回 | 失败 |
|---|---|---|---|
| `section_status` | project, section | body/hash/open tasks | 取不到 → BLOCKED |
| `pid_status` | project, section | 探针状态 | 不可用 → 记录 |
| `get_conflicts` | section | 冲突 | 有冲突未披露 → BLOCKED |
| `list_blanks` | project | 缺口 | 缺口无责任方/阶段 → NEEDS_FIXES |
| `$HOME/.agents/skills/writing-core/scripts/argument_check.py` | validate-brief/revision | rc | rc≠0 → BLOCKED |
| `report_build` | project | manifest/outputs | 失败 → BLOCKED |
| `audit` 有效判定 | evaluations | verdict | 无 → pre_delivery BLOCKED |

## 执行步骤

1. 确认 `mode=pre_audit|pre_delivery` 与 `scope=section|report`。
2. 计算当前 BODY hash；与 `section_status`/revision 记录对账。
3. 校验 `_argument` brief 和 revision；rc≠0 → BLOCKED。
4. 法定项对账：每个 covered 项有 mapped claim；gap/not_applicable 有理由。
5. 证据对账：每个 supported/partial claim 有 evidence + warrant；partial 有 qualifier。
6. 数值/表格对账：P-id、无源数字、表格索引、冲突披露。
7. 缺口对账：gap 有责任方/阶段；不得静默。
8. 交付对账：
   - pre_audit：是否具备送审材料
   - pre_delivery：是否有有效 audit verdict/approve；build/manifest 是否存在
9. 写 `_readiness/<section>.json` 或 `_readiness/_report.json`。
10. 跑 `readiness_check.py validate`；rc≠0 → 修。

## 输出

```json
{
  "schema_version": "1.0.0",
  "project": "ch5-e2e",
  "scope": "section",
  "section": "5.1",
  "mode": "pre_audit",
  "verdict": "READY_FOR_AUDIT",
  "body_sha256": "16位",
  "checks": [
    {"id": "R-ARG", "status": "pass", "detail": ""},
    {"id": "R-LEGAL", "status": "pass", "detail": ""},
    {"id": "R-EVIDENCE", "status": "pass", "detail": ""},
    {"id": "R-PID", "status": "pass", "detail": ""},
    {"id": "R-TABLE", "status": "pass", "detail": ""},
    {"id": "R-CONFLICT", "status": "pass", "detail": ""},
    {"id": "R-GAP", "status": "pass", "detail": ""},
    {"id": "R-DELIVERY", "status": "not_applicable", "detail": "pre_audit"}
  ],
  "must_fix": [],
  "nice_to_have": [],
  "handoff": "audit",
  "created_at": "ISO-8601",
  "created_by": "agent:<id>"
}
```

Verdict：

- `pre_audit`: `READY_FOR_AUDIT | NEEDS_FIXES | BLOCKED`
- `pre_delivery`: `READY | NEEDS_FIXES | BLOCKED`
- 任一 check=fail 必须进 must_fix；must_fix 非空不能 READY
- pre_delivery 无有效 audit/approve → BLOCKED
- 不得输出 PASS/FAIL 作为项目判定

## 失败与修复

| 现象 | 错误码 | 修复动作 |
|---|---|---|
| 无 argument brief/revision | `E_ARG_MISSING` | 先补 brief/revision；不得送审 |
| 法定项未映射 | `E_LEGAL_UNMAPPED` | 建 claim 或标 gap |
| 数值无 P-id | `E_PID_MISSING` | 补 P-id/来源或标待补 |
| 表格未索引 | `E_TABLE_MISSING` | 落表并重建索引 |
| 冲突未披露 | `E_CONFLICT_MISSING` | 两侧并列，不裁决 |
| 缺口无责任方 | `E_GAP_OWNER_MISSING` | 补责任方/阶段 |
| 无 audit 判定 | `E_AUDIT_MISSING` | pre_delivery 不得 READY |
| build 失败 | `E_BUILD_FAILED` | 修 build 错误，不忽略 |

## 验证

```bash
python3 $HOME/.agents/skills/writing-core/scripts/argument_check.py validate-brief <brief.json>
python3 $HOME/.agents/skills/writing-core/scripts/argument_check.py validate-revision <revision.json> --body <section.md>
python3 $HOME/.agents/skills/writing-core/scripts/readiness_check.py validate <readiness.json>
```

fail-closed：

- brief/revision rc≠0
- body hash 不一致
- 法定项未映射
- pre_delivery 无有效 audit
- build 失败

## 例子

**好例（pre_audit）**：

```text
verdict=READY_FOR_AUDIT
checks: R-ARG pass, R-LEGAL pass, R-EVIDENCE pass, R-PID pass,
        R-TABLE pass, R-CONFLICT not_applicable, R-GAP pass,
        R-DELIVERY not_applicable
must_fix=[]
handoff=audit
```

**坏例**：

```text
verdict=READY
must_fix=[]
但 5.2 还有 82 个数字缺 P-id
```

问题：READY 与 must_fix/证据事实矛盾；helper 必须拒绝。
