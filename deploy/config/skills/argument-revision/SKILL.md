---
name: argument-revision
description: "可研正文的论证修订。触发：chapter-writer 写完一节后，需要检查每个核心段落是否服务 claim、claim 是否有证据和 warrant、是否存在 overclaim、是否删除条件/冲突。不适用：语言润色、事实改写、审核判定、文章润色。"
version: "1.0.0"
---

# Argument Revision · 可研论证修订

不是润色。不是改错别字。  
是检查正文是否真的完成了 `_argument/<section>.json` 里的论证。

## 何时使用 / 不适用

**使用**

- chapter-writer 完成初稿、`submit_draft` 之后
- 审核前需要做第二遍论证检查
- 某节被指出“有 P-id 但没论证”“结论大于证据”
- 需要补 warrant、降级 overclaim、恢复被删的冲突/条件

**不使用**

- 纯语言润色 → 不做；可删空话，但目的是保论证
- 改事实/数值/来源 → 交回 writer/audit
- 审核 PASS/FAIL → audit-reviewer
- 没有 `_argument/<section>.json` 的节 → 先做 argument-brief

## 输入

| 输入 | 必填 | 来源 | 校验 |
|---|---|---|---|
| `_argument/<section>.json` | 是 | argument-brief | validator PASS |
| 正文 | 是 | `teams/write/<section>.md` | 有 BODY 标记；body_sha 可计算 |
| 节包 | 是 | `get_section_pack` | 与 brief 的 legal/table 一致 |
| human-owned 清单 | 是 | `list_human_owned` | 有则不得直接覆盖 |
| 冲突/缺口 | 是 | `get_conflicts` / `list_blanks` | 与 brief 对账 |

## 工具与命令

| 工具/命令 | 参数 | 返回 | 失败 |
|---|---|---|---|
| `report_claim` | project, section, owner | 锁 | 已被占 → 停 |
| `section_status` | project, section | body_stale/human_owned/open tasks | 取不到 → 不提交 |
| `pid_status` | project, section | 探针状态 | 不可用 → 记录，不伪造 |
| `submit_draft` | project, section, text, chapter | 交稿结果 | `gate_failed` → 按 gates 修，不绕过 |
| `report_release` | project, section, owner | 释放锁 | 失败 → 记录 |
| `argument_check.py validate-revision` | revision json + body | rc | rc≠0 → 不得交差 |

## 执行步骤

1. `report_claim(project, section, owner="agent:<id>")`
2. `section_status` + `pid_status`；取不到 → release，停。
3. 读 brief、正文、节包、human-owned、冲突/缺口。
4. 逐 claim 检查：
   - 正文有没有段落服务它
   - evidence 是否真的在正文出现（P-id/表/来源）
   - warrant 是否写出来，还是只有“符合规范”
   - qualifier 是否保留了
   - 冲突是否两侧并列
   - status=partial/gap 是否被写成确定
   - allowed_conclusion 是否被越过
5. 只做 scoped 编辑：
   - 补 warrant 句（只能引用已有法规/标准/公式/来源，不得编）
   - 把 overclaim 降级为条件句/待判
   - 恢复被删的冲突/条件/待补
   - 删除不服务任何 claim 的空话段落（谨慎，保法定覆盖）
6. 不改：
   - 数值、单位、P-id 集合
   - 法定覆盖关键词
   - 冲突两侧的候选值
   - human-owned 段
7. 写盘后重新 `section_status`，再 `submit_draft`；失败按 gates 修。
8. 写 `_argument/<section>.revision.json`，**必须包含 claim → paragraph 映射**：

```json
{
  "schema_version": "1.2.0",
  "project": "...",
  "section": "5.1",
  "before_sha256": "16位",
  "after_sha256": "16位",
  "p_id_before": 258,
  "p_id_after": 258,
  "p_id_set_equal": true,
  "legal_items_before": 8,
  "legal_items_after": 8,
  "legal_coverage_preserved": true,
  "human_owned_conflicts": [],
  "claims_checked": 5,
  "claims_supported": 4,
  "claims_partial": 1,
  "overclaims_fixed": 2,
  "conflicts_restored": 1,
  "submit_draft_ok": true,
  "section_status_after": "16位",
  "verdict": "revised",
  "claims": [
    {
      "claim_id": "C1",
      "status": "supported",
      "paragraph_anchors": [0, 2],
      "evidence_used": ["P-125bf49ec1f1"],
      "warrant_used": "304大纲与批复要求按办学规模确定建设内容",
      "deviations": []
    },
    {
      "claim_id": "C2",
      "status": "partial",
      "paragraph_anchors": ["total-plan"],
      "evidence_used": ["P-939a65a95dee"],
      "warrant_used": "校园总平面应结合功能分区、交通与消防组织",
      "deviations": ["总图深化与消防审查尚未完成，结论保留条件"]
    }
  ],
  "notes": []
}
```

`claims[]` 规则：

- `claim_id` 必须与 brief 一致且在本记录内唯一。
- `status`: `supported | partial | gap | conflict | not_applicable`。
- `supported` / `partial` 必须有非空 `paragraph_anchors`；没有锚点说明正文没有服务该 claim，不得交差。
- anchor 只能是 int（正文段落序号）或 string（稳定段落锚点名），不接受对象/空字符串。
- `evidence_used`、`warrant_used`、`deviations` 记录实际使用情况；偏离 brief 的必须写 `deviations`。
- 未映射 claim → validator 返回 `E_CLAIM_UNMAPPED`，不得进入 audit。

9. `report_release`
10. 跑 `argument_check.py validate-revision` + 回归。

## 输出

- 修订后的正文（通过 `submit_draft`，不是直接写文件）
- `_argument/<section>.revision.json`
- 修订报告：哪些 claim 补了 warrant、哪些 overclaim 降级、哪些冲突恢复

## 失败与修复

| 现象 | 错误码 | 修复动作 |
|---|---|---|
| 没有 argument brief | `E_BRIEF_MISSING` | 先做 brief，不得直接修订 |
| P-id 集合变化 | `E_PID_SET_CHANGED` | 回滚该改动；引用错误交 writer/audit |
| 改了事实/数值 | `E_FACT_CHANGED` | 回滚；revision 不改事实 |
| 删了法定覆盖关键词 | `E_LEGAL_COVERAGE_LOST` | 恢复；polish 不得删法定项 |
| 覆盖 human-owned | `E_HUMAN_OWNED` | 改走 `propose_patch` |
| 提交失败 | `E_SUBMIT_GATE` | 按 gates 修，不绕过 |
| 把 partial 写成 supported | `E_OVERCLAIM` | 降级为条件句/待判 |
| 删掉冲突/条件 | `E_QUALIFIER_LOST` | 恢复两侧/条件 |
| claim 没有正文锚点 | `E_CLAIM_UNMAPPED` | 补写服务该 claim 的段落，或把 status 降为 gap 并写明缺口 |
| claim_id 重复/缺失 | `E_SCHEMA` | 对齐 brief 的 claim_id，逐条唯一映射 |

## 验证

```bash
python3 $HOME/.agents/skills/writing-core/scripts/argument_check.py validate-revision \
  可研项目/<project>/_argument/<section>.revision.json \
  --body 可研项目/<project>/teams/write/<section>.md
```

fail-closed：

- `p_id_set_equal=false`
- `legal_coverage_preserved=false`
- `human_owned_conflicts` 非空
- `submit_draft_ok=false`
- `section_status_after != after_sha256`
- `claims` 为空，或 supported/partial 的 `paragraph_anchors` 为空（`E_CLAIM_UNMAPPED`）

→ 该节不得进入 audit。

## 例子

**好例**：

```text
原文：基底面积7200㎡，建筑密度30%，满足规划要求。
修订：基底面积存在7200㎡/30%与7642.54㎡/31.84%两套口径〔P-A〕〔P-B〕；
      本节不裁决，待规划条件与总图复核。不写“满足要求”。
```

**坏例**：

```text
原文：项目符合相关规范。
修订：项目符合《XX规范》第X条。
```

如果找不到具体条款，仍然不是好修订；应标 warrant 缺失/待补，不能编条款号。
