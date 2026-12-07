---
name: conflict-detection-skill
description: "触发：同一事实位出现多来源或多版本值，需要检测数字、时间、实体、Claim 与版本冲突，输出带双方出处的待审清单。不适用：拍板选一个值、改写正文、静默去重、自我批准。只登记待审，不裁决。"
version: "2.0.0"
---

# Conflict Detection Skill

SK-13 · 只读审核能力。检测冲突并输出 `pending_review`，绝不自动裁决。

## 何时使用 / 不适用

**用在这里**

- 同一指标、同一实体或同一论断有多个来源或多个版本
- 要回答「前后数字对不上」「不同版本之间有矛盾」「列出所有待审冲突」
- 要把两侧值、出处、差异点登记成可复核清单，交人工裁决

**不要在这里用**

- 拍板选一个值、写「采用 1500」→ 人工或评审裁决
- 改写正文、删掉一侧、静默去重 → 写作方执行
- 判断某条证据是否支持结论 → claim-evidence-binding
- 批准报告通过 → 独立审核专家，且不得自评

**只读纪律**

- 只读客户输入、待判正文、候选冲突数据与 criteria profile。
- 不写 `teams/write/<sec>.md`，不改图谱，不删除、不合并、不覆盖任何一侧。
- `chosen_value` 必须为 `null`；`adjudicated` 必须为 `false`。

## 输入

| 输入 | 必填 | 来源/路径 | 校验 |
|---|---|---|---|
| 可比数据 | 是 | 客户输入或证据表，含 `subject` / `metric` / `value` / `unit` / `time_scope` / `source` | 至少一侧有 locator；单位可归一 |
| Claim 集 | 是 | 调用方提供，含 `claim_id` / `text` / `locator` | 每条可定位 |
| 待判正文 | 是 | `teams/write/<sec>.md` 的 BODY 区间 | `shasum -a 256` 与 `artifact.body_sha256` 一致 |
| criteria profile | 是 | 由 `gov-feasibility-304` 提供，含 `rev` / `rules` / `blocker` | `profile` 与 `rev` 非空 |
| 版本元数据 | 否 | 标准或文件清单，含 `effective_date` / `status` / `superseded_by` | 版本冲突必须带日期或状态 |

## 工具与命令

| 工具/命令 | 参数 | 返回 | 失败 |
|---|---|---|---|
| `shasum -a 256` | 正文路径 | 64 位十六进制摘要 | 文件缺失 → `E_INPUT_MISSING` |
| `python3 -m json.tool` | 草稿 JSON 路径 | 格式化 JSON | rc≠0 → `E_SCHEMA` |
| `validators/validator.py` 的 `validate(dict)` | 判定 dict | `{status, missing}` | `missing` 非空 → `E_SCHEMA` |
| `python3 corpus_pipeline/evo_eval_record.py` | `--section --body --evaluator --verdict --blockers --findings --criteria-rev` | 判定记录路径与 rc | rc≠0 → `E_WRITE_GATE`；禁止手写替代 |
| 单位与时间归一（人工检查点） | 两侧值 + 单位 + 时点 | 归一后的比较结果 | 无法归一 → 记 `time_scope_unknown`，不判冲突真伪 |

## 执行步骤

1. **冻结输入**：登记数据源、正文路径、`body_sha256`、`criteria.rev`。必填缺失 → `CANNOT_AUDIT`。
2. **独立性检查**：`evaluator.id` 不得为 self / lead / writer / author，也不得与 `manifest.writer` 同名。违反 → `E_INDEPENDENCE`，停止。
3. **建事实位键**：用 `subject + metric + unit + time_scope + entity_id` 聚合；键不完整 → 记 `E_FACT_KEY_INCOMPLETE`，不得强行比较。
4. **数字冲突**：先做单位、量纲、小数位与口径归一，再比较；差异超出登记容差 → 生成 conflict。归一前不得判「不一致」。
5. **时间冲突**：区分 `time_scope` 不同与真冲突。同一事实位在不同时点的值不同，默认不是冲突；写成同一时点或未标时点 → 记 `E_TIME_SCOPE_UNKNOWN` 并转待审。
6. **实体冲突**：同名不同 id、别名指向不同对象、简称指代不清 → 生成 entity conflict，列出候选 id 与依据，不合并实体。
7. **Claim 冲突**：两条 Claim 在同一事实位上互斥（A 与非 A、数值区间不交、范围相反）→ 生成 conflict；仅措辞不同不报。
8. **版本冲突**：同一标准的版本、生效日期、替代关系矛盾 → 生成 version conflict；必须带 `effective_date` 或 `status` 依据。
9. **建待审条目**：每条 conflict 必须有 `sides[]`（≥2 侧）、每侧 `source` + `locator` + `value`、`difference`、`status: pending_review`、`chosen_value: null`、`adjudicated: false`、`triage_note`。
10. **输出判定**：存在未披露的 blocker 级冲突 → `FAIL`；输入缺失 → `CANNOT_AUDIT`；否则 `PASS`（PASS 表示已全部登记，不表示冲突已解决）。走 `evo_eval_record.py` 写判定，rc≠0 → `E_WRITE_GATE`。

## 输出

判定经 `evo_eval_record.py` 落库；草稿 JSON 只作为命令参数。完整 schema 如下：

```json
{
  "schema_version": "2.0.0",
  "skill_id": "SK-13",
  "skill_name": "conflict-detection-skill",
  "project_id": "PROJ-001",
  "document_id": "DOC-001",
  "version_id": "V3",
  "evaluator": {"id": "reviewer-2", "role": "independent-auditor", "independence_attested": true},
  "artifact": {
    "path": "teams/write/ch07-finance.md",
    "section": "ch07-finance",
    "body_sha256": "5a7b9c1d3e5f708192a3b4c5d6e7f8091a2b3c4d5e6f708192a3b4c5d6e7f809"
  },
  "criteria": {"profile": "gov-feasibility-304", "rev": "R1-R7+P1-P6@v2"},
  "verdict": "FAIL",
  "counts": {"slots_checked": 26, "conflicts": 1, "blocked_undisclosed": 1},
  "conflicts": [
    {
      "id": "CF-001",
      "type": "number",
      "fact_key": {"subject": "项目总投资", "metric": "总投资", "unit": "万元", "time_scope": "2025 年估算", "entity_id": "PROJ-001"},
      "sides": [
        {"source": "inputs/investment-estimate.md", "locator": "表 3 第 2 行", "value": "12,000", "unit": "万元"},
        {"source": "teams/write/ch07-finance.md", "locator": "第 4 段第 2 表", "value": "15,000", "unit": "万元"}
      ],
      "difference": "相差 3,000 万元（25%）",
      "status": "pending_review",
      "chosen_value": null,
      "adjudicated": false,
      "triage_note": "两侧均有出处；不得在审核阶段选值，交人工裁决。"
    }
  ],
  "cannot_audit": [],
  "read_only_attestation": {"edited_report": false, "adjudicated_conflict": false, "self_approved": false}
}
```

**好例输出**：每条冲突两侧都有 source + locator + value，`chosen_value` 为 `null`，`status` 为 `pending_review`，`triage_note` 说明为何不能自动裁决。

**失败输出示例**：`{"winner": "15,000", "reason": "正文较新"}` —— 这是裁决，不是检测；必须删除 `winner`，改为 `chosen_value: null` + `pending_review`。

## 失败与修复

| 现象 | 错误码 | 修复动作 |
|---|---|---|
| 正文、数据源或版本元数据缺失 | `E_INPUT_MISSING` | 输出 `CANNOT_AUDIT`，列出缺失项 |
| evaluator 自评或与作者同名 | `E_INDEPENDENCE` | 拒绝出判定，换独立 evaluator |
| 事实位缺 subject/metric/unit/time_scope | `E_FACT_KEY_INCOMPLETE` | 补键后比较；补不齐记 `cannot_audit` |
| 单位或口径未归一就报冲突 | `E_UNIT_UNNORMALIZED` | 先归一；归不了记待核，不判不一致 |
| 时点不同被当成冲突 | `E_TIME_SCOPE_UNKNOWN` | 标为不同时点或待审，不得当同一事实位 |
| 只有一侧有出处 | `E_ONE_SIDED_CONFLICT` | 补另一侧 locator；补不到记 `cannot_audit` |
| 同一冲突重复登记 | `E_DUPLICATE_CONFLICT` | 按 fact_key + 两侧 locator 去重，保留一条 |
| 想填采用值或删一侧 | `E_ADJUDICATION_FORBIDDEN` | 保持 `chosen_value: null`；删除即违规 |
| 判定 JSON 缺字段 | `E_SCHEMA` | 按 schema 修正后重跑 |

## 验证

```bash
# 1) 正文哈希：rc=0，且等于 artifact.body_sha256
shasum -a 256 teams/write/<sec>.md

# 2) JSON 合法：rc=0
python3 -m json.tool <draft.json> >/dev/null

# 3) 契约断言：rc=0 才算过
python3 - "<draft.json>" <<'PY'
import json, re, sys
d = json.load(open(sys.argv[1]))
TYPES = {"number", "time", "entity", "claim", "version"}
errs = []
if d.get("verdict") not in ("PASS", "FAIL", "CANNOT_AUDIT"): errs.append("verdict")
if not re.fullmatch(r"[0-9a-f]{64}", str(d.get("artifact", {}).get("body_sha256", ""))): errs.append("body_sha256")
if d.get("read_only_attestation", {}).get("adjudicated_conflict") is not False: errs.append("adjudicated_conflict")
if d.get("read_only_attestation", {}).get("self_approved") is not False: errs.append("self_approved")
for c in d.get("conflicts", []):
    if c.get("type") not in TYPES: errs.append("type")
    if c.get("status") != "pending_review": errs.append("status")
    if c.get("chosen_value") is not None: errs.append("chosen_value")
    if c.get("adjudicated") is not False: errs.append("adjudicated")
    sides = c.get("sides", [])
    if len(sides) < 2: errs.append("sides_lt_2")
    for s in sides:
        if not s.get("source") or not s.get("locator"): errs.append("side_without_location")
print("PASS" if not errs else "FAIL:" + ",".join(sorted(set(errs))))
sys.exit(0 if not errs else 1)
PY
```

fail-closed 条件：

- 任一冲突 `chosen_value` 非 `null` → 失败
- 任一冲突 `adjudicated` 非 `false` 或 `status` 不是 `pending_review` → 失败
- 冲突少于两侧，或任一侧缺 source/locator → 失败
- `body_sha256` 不是 64 位十六进制 → 失败
- `verdict=PASS` 但仍有未登记的 blocker 级冲突 → 失败

## 例子

**好例**：投资估算表写 12,000 万元，正文写 15,000 万元，时点同为 2025 年估算。登记 `CF-001`，两侧出处与差异写清，`pending_review`，不选值。

**反例**：写「正文更详细，采用 15,000 万元，删除 12,000」；或把「2024 年实际」与「2025 年估算」当成同一事实位的冲突。前者越权裁决，后者是假冲突，都会破坏审核公信力。

## 变更记录

- 2.0.0：按契约模板补齐触发/输入/工具/步骤/输出/失败/验证/例子；加入 `pending_review`、`chosen_value: null`、`body_sha256` 位置绑定与 fail-closed 断言。
