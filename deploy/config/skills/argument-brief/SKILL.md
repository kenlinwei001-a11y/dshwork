---
name: argument-brief
description: "可研报告节级论证计划。触发：写/改某一节前，需要先固定这一节要证明什么、用什么证据、依据什么规则、在什么条件下成立、允许得出什么结论。不适用：写正文、语言润色、审核判定、文章选题。"
version: "1.0.0"
---

# Argument Brief · 可研节级论证计划

可研报告不是文章。写正文前先把**论证**定下来：

```text
要证明什么 → 证据 → 依据 → 成立条件 → 反证/冲突 → 允许结论
```

本 skill 只产出 `_argument/<section>.json`，不写正文、不做判定。

## 何时使用 / 不适用

**使用**

- 主理人准备派某节写作任务前
- 某节要重写、改结论、补证据
- 审核发现 claim 没有 warrant / 结论越界
- 需要把节包、法定覆盖、冲突、缺口固定成可检查的论证计划

**不使用**

- 写正文 → chapter-writer
- 语言润色 → argument-revision（只做论证修订）
- 审核判定 → audit-reviewer
- 文章选题/角度 → 不属于可研场景
- 客户材料还没到时，不得用本 skill 编造事实

## 输入

| 输入 | 必填 | 来源 | 校验 |
|---|---|---|---|
| project / chapter / section | 是 | 主理人 | section 能在 `list_sections(project, chapter)` 找到 |
| 节包 | 是 | `get_section_pack(project, section)` | 含 `clauses` / `subsections` / `blocks` / `items` / `tables` / `prior` |
| 法定覆盖 | 是 | `chapter-legal-coverage.yaml` 对应节 | 取不到时写 `not_applicable` 并注明原因，不得跳过 |
| 冲突 | 是 | `get_conflicts(section)` | 有冲突必须进 claims.conflicts |
| 缺口 | 是 | `list_blanks(project)` / `get_blank` | 每条带责任方/阶段 |
| 材料/P-id | 是 | 客户批次、`slots`、`fact_locations` | 证据必须能回指；没有就写 gap |
| 本章已有正文 | 否 | `teams/write/<section>.md` | 改稿时用于识别已有 claim；不得把旧正文当唯一事实源 |

## 工具与命令

| 工具/命令 | 参数 | 返回 | 失败 |
|---|---|---|---|
| `list_sections` | project, chapter | 本章节清单 | 节号不存在 → 停 |
| `get_section_pack` | project, section | clauses/subsections/blocks/items/tables/prior | 缺字段 → 停，不凭记忆补 |
| `get_conflicts` | section | 冲突候选 | 有冲突 → 写入 claims.conflicts，不裁决 |
| `list_blanks` / `get_blank` | project / gap_id | 缺口与责任方 | 缺口必须进 known_gaps |
| `report_status` / `probe_status` | project / section | 版本/探针状态 | 工具不可用 → 记录，不伪造 |

## 执行步骤

1. 用 `list_sections` 确认 section 属于 chapter；不存在 → 停。
2. 调 `get_section_pack`，把 `clauses`、`tables`、`items`、`prior` 取全；字段缺失 → 停。
3. 从 `chapter-legal-coverage.yaml` 取本节法定项；取不到 → 该项标 `not_applicable` 并写原因。
4. 调 `get_conflicts`；有冲突 → 进入相关 claim 的 `conflicts`，并写“两侧并列，不裁决”。
5. 调 `list_blanks`；缺料 → 进 `known_gaps`，带责任方/阶段。
6. 建 claims：
   - 每条 claim 只回答一个判断
   - 每条 claim 至少一条 evidence，或显式 status=gap/not_applicable
   - 每条 supported/partial claim 必须有 warrant（法规/标准/公式/方法）
   - 有反证/冲突必须写
   - 写 `allowed_conclusion`，明确“允许写到什么程度”
7. 把每个法定项映射到 claim_id；映射不到 → 该项 status=gap，不得静默丢。
8. 写 `_argument/<section>.json`。
9. 跑 `python3 $HOME/.agents/skills/writing-core/scripts/argument_check.py validate-brief <file>`；rc≠0 → 修，不得交差。

## 输出

路径：

```text
可研项目/<project>/_argument/<section>.json
```

Schema：见 `PRD-WRITING-PIPELINE.md` 第 15.1 节。关键字段：

- `decision_question`
- `review_authority`
- `required_legal_items[].mapped_claim_ids`
- `claims[].claim/evidence/warrant/qualifier/conflicts/status/allowed_conclusion`
- `prohibited_conclusions`
- `acceptance_criteria`

成功示例：

```json
{
  "claim_id": "C1",
  "claim": "项目按24班完全中学主口径实施",
  "claim_type": "demand",
  "evidence": [{"kind": "P-id", "ref": "P-125bf49ec1f1", "supports": "建设规模"}],
  "warrant": {"type": "legal", "statement": "304大纲及批复要求按办学规模确定建设内容", "source": "304大纲/批复"},
  "qualifier": "以办学批复和最终确认学段为前提",
  "conflicts": [],
  "status": "supported",
  "allowed_conclusion": "可写主口径与规模，不得写成已取得最终批复"
}
```

失败示例：

```json
{
  "claim": "项目可行",
  "evidence": [],
  "warrant": {"type": "none", "statement": "符合相关规范", "source": ""},
  "status": "supported",
  "allowed_conclusion": "项目可行"
}
```

问题：无证据、无有效 warrant、结论越界；helper 必须拒绝。

## 失败与修复

| 现象 | 错误码 | 修复动作 |
|---|---|---|
| 节号不在本章 | `E_SECTION_MISMATCH` | 重取 list_sections；不要猜 |
| 法定项无法取 | `E_LEGAL_SOURCE` | 标记 not_applicable + 原因，或补齐 coverage；不得写假项 |
| claim 无 evidence | `E_EVIDENCE_MISSING` | 补 P-id/材料/标准/算式，或 status=gap |
| supported claim 无 warrant | `E_WARRANT_MISSING` | 补法规/标准/公式/方法；不能写“符合规范” |
| 法定项没有映射 claim | `E_LEGAL_UNMAPPED` | 建 claim 或标 gap；不得静默丢 |
| 有冲突但未披露 | `E_CONFLICT_MISSING` | 写入 conflicts，两侧并列，不裁决 |
| 结论越界 | `E_CONCLUSION_OVERREACH` | 改写 allowed_conclusion；不得写“可行/达标” |

## 验证

```bash
python3 $HOME/.agents/skills/writing-core/scripts/argument_check.py validate-brief \
  可研项目/<project>/_argument/<section>.json
```

fail-closed：

- `claims` 为空
- 法定项未映射
- supported claim 无证据或无 warrant
- 有冲突未披露
- 出现绝对用户路径、项目专属旧编号

→ 不得进入写作。

## 例子

**好例**：5.3 基底面积冲突。

```text
claim: 基底面积/建筑密度存在两套口径
evidence: 7200㎡/30%（P-A）；7642.54㎡/31.84%（P-B）
warrant: 同一事实位出现两个候选值时必须并列披露（304/审核规则）
conflicts: 两个候选值
status: conflict
allowed_conclusion: 只写“存在两套口径、本节不裁决”，不得选一个值
```

**坏例**：

```text
claim: 基底面积7200㎡
evidence: 7200
warrant: 符合规范
allowed_conclusion: 建筑密度30%，满足要求
```

问题：单侧取值、无来源、用空话代替 warrant、越界判达标。
