---
name: fact-extraction-skill
description: "触发：把可验证信息抽成 Subject-Predicate-Value-Time-Source 事实，并按块落库为槽位/事实。不适用：抽观点、预测、建议（claim-extraction）、判真伪（claim-validation）、证据关系分类（claim-evidence-binding）。"
version: "2.0.0"
---

# Fact Extraction Skill（SK-06）

把文本中的可验证信息抽成 **SPO 事实**（主体-谓词-取值-时点-来源），并通过 `submit_block` / `intake_batch` 写进项目库的 `slots`、`facts`、`fact_locations`。本 skill 只产出事实，不产出判断，也不裁决冲突。

## 何时使用 / 不适用

- 使用：从客户材料/标准原文抽数字、参数、编号、条件；把表格行结构化为事实；批量补料后落槽；为写作提供可引用的事实与出处。
- 不适用：有判断词的结论（走 claim-extraction）；判断真伪（走 claim-validation）；评价证据支持强度（走 claim-evidence-binding）；没有出处的估值/行业惯例填充。
- 误触发防护：句子里只有"应/必须/合理/必要/可能"而没有具体取值时，不当事实；先分流到 claim-extraction。

## 输入

| 输入 | 必填 | 来源/路径 | 校验 |
|---|---|---|---|
| 项目 id | 是 | `可研项目/<项目>/报告上下文.db` | `materials` 非空 |
| 段落/句子 IR | 是 | `materials(id,batch_id,file,para_no,text)` | 每段可回指 |
| 模板块定义 | 是 | `shape_package.get_block(block)` 或 `list_blocks(chapter)` | 有 `id/title/mode/block_type/columns` |
| 证据记录 | 是 | `_extract/evidence.json` | 每条事实有 `sources[]` + `excerpt` |
| 标准参数 | 视情况 | `search_standard` / `get_clause` / `get_param` | 条款/参数真实存在 |

## 工具与命令

| 工具/命令 | 参数 | 返回 | 失败 |
|---|---|---|---|
| `get_block(block)` | 块 id | 块定义（shape/inputs/search_hints/calc/columns/block_type/mode） | `block_not_found` |
| `submit_block(project, block, payload)` | `resolution/value/unit/sources/excerpt[/rows/calc/gaps]` | `{ok:true,slot,kind,status,pid,fact_key}`，写 slots/facts/fact_locations | `filled 缺 value`、`filled 无 sources`、`filled 缺 excerpt`、`excerpt 过短`、`excerpt 与 value 相同`、`value_not_sourced`、`partial 缺 gaps` |
| `intake_batch(project, facts[])` | 每项 `{slot\|block_id,value,excerpt,sources,rows?,calc?}` | `{written,unlocked_sections,rewrite_at,errors?,recalc}` | `block_not_found`、`slot_ambiguous`、`slot_not_found`、`slot_or_block_id_required`、`bad_fact`、`value_not_sourced` |
| `search_standard(q)` / `get_clause(code,clause)` | 关键词 / 标准号+条款 | 命中或条款原文 | `standard_not_found`、`clause_not_found` |
| `python3 gen/table_extract.py --project <项目> --json` | 项目 id | `table_rows` / `table_unclassified` | 无表时 0 行 |
| `python3 gen/extract_selfcheck.py <项目>` | 项目 id | `_extract/selfcheck.json`（X1/X2/X4/X5/X7） | 只出 findings，不回 rc；按 blocker 判定 |
| `python3 gen/guard_case_copy.py <项目>` | 项目 id | 疑似抄案例清单 | 有违规 rc=1；无材料 rc=2 |

## 执行步骤

1. **拿块契约**：`get_block(block)`。确认 `block_type`（scalar/table/narrative）与 `mode`（client/standard/derive/retrieve）。块 id 一一对应，不改不并。
2. **切句并分类**：对每段按句号/分号切句，先判 fact vs claim：
   - 有具体取值 + 无判断词 → fact；
   - 含"应/不应/必须" + 标准号 → fact，但 `evidence_kind=E2`（规范要求转述，不是本项目取值）；
   - 含"充分/合理/必要/可能/有利于/建议/预计" → 交 claim-extraction；
   - 主体-谓词-取值三元组不齐 → 不强行成立。
3. **抽 SPO**：`subject`、`predicate`、`value`（数字或字符串，如"二级"）、`time`（有就填）、`unit`。同一指标不同时点**不合并**。
4. **绑证据**：从 `_extract/evidence.json` 取 `sources[]` 与 `excerpt`；scalar 块可免 excerpt，非 scalar 必须 ≥30 字逐字原文。
5. **结构化表格**：表块用 `table_extract.py` 出 `table_rows`；提交 `payload.rows` 时列名必须与块 `columns` 一致（X6 检查）。
6. **落库**：单块走 `submit_block`；批量补料走 `intake_batch`。先查返回，再继续下一块。
7. **冲突不选值**：同一指标多个互斥取值 → `resolution=conflict` + `candidates[]`（≥2，各带 value/source），交 conflict-detection。
8. **改判不删节点**：已有节点从 judgment 改判为 fact 时，保留节点并标 `reclassified_from`；清掉 `claim_type='fact'` 残留，保留到 `reclassified_claim_type`。

## 输出

- 数据库：`slots(section,slot,kind,value,unit,pid,formula,cited,status,candidates,...)`、`facts(section,pid,subject,value,unit)`、`fact_locations(pid,...,snippet)`
- 中间记录：`可研项目/<项目>/_extract/facts.json`

```json
{
  "items": [
    {
      "id": "FACT-0007",
      "section": "1.1",
      "block_id": "S-1.1-3",
      "subject": "项目总投资",
      "predicate": "为",
      "value": 11800,
      "unit": "万元",
      "time": "2026-11",
      "kind": "fact",
      "evidence_kind": "E1",
      "sources": [{"title": "批复", "locator": "批次-01/批复.docx 第14段"}],
      "excerpt": "项目总投资为11800万元，其中工程费用9200万元。"
    },
    {
      "id": "FACT-0012",
      "section": "4.2",
      "block_id": "S-4.2-6",
      "subject": "无障碍电梯候梯厅深度",
      "predicate": "不应小于",
      "value": "1.8",
      "unit": "m",
      "kind": "fact",
      "evidence_kind": "E2",
      "sources": [{"title": "GB 50763-2012", "locator": "第3.0.4条"}],
      "excerpt": "……"
    }
  ]
}
```

**成功样例**：`submit_block` 返回 `{"ok":true,"slot":"项目总投资","status":"filled","pid":"P-…","fact_key":"…"}`。

**失败样例**：`{"ok":false,"errors":["filled 无 sources"]}` 或 `{"ok":false,"error":"value_not_sourced","detail":"这些数字在客户材料与标准原文中都找不到：[11800]"}`。

## 失败与修复

| 现象 | 错误码 | 修复动作 |
|---|---|---|
| 判断句被当事实 | `E_JUDGMENT_AS_FACT` | 有判断词 → 交 claim-extraction；不要写进 `facts` |
| 规范要求写成项目取值 | `E2_MISLABEL` | `evidence_kind=E2`，来源写标准号/条款；不写"本项目采用" |
| 填了 filled 但没值 | `filled 缺 value` | 补 value；拿不到就 `not_found`/`blocked` |
| 没来源 | `filled 无 sources` | 补 `{title,locator}`；找不到就标缺口 |
| 非 scalar 无摘录 | `filled 缺 excerpt` | 补 1–5 句逐字原文 |
| 摘录太短/等于值 | `excerpt 过短` / `excerpt 与 value 相同` | 扩到完整句，换含值的原文句 |
| 数字无源 | `value_not_sourced` | 定位客户材料/标准原文；派生值改走 reasoning-extraction |
| 批量项对不上块 | `block_not_found` / `slot_not_found` | 用 `get_block` 的 id/title 核对；不要造槽名 |
| 同名槽多节歧义 | `slot_ambiguous` | 补 `section` 或 `block_id` 消歧 |
| partial 没列缺项 | `partial 缺 gaps` | 补 `gaps[]`，写清缺哪几项 |
| 改判后校验报错 | `claim_type='fact'` 残留 | 清 `claim_type`，移到 `reclassified_claim_type`，保留节点 |

## 验证

```bash
# ① 来源闸门：有违规 rc=1（疑似抄案例数字）
python3 gen/guard_case_copy.py <项目>

# ② 抽取自查：rc=0；检查 _extract/selfcheck.json 中 X1值可溯源/X5重复槽 无 major 项
python3 gen/extract_selfcheck.py <项目>

# ③ 块覆盖：MCP coverage(project) 的 by_status 中 filled/conflict 块数应与已提交块一致
```

**fail-closed**：`guard_case_copy.py` rc≠0；或 selfcheck 出现 `X1值可溯源`/`X4定性冲突` 的 blocker/major；或 filled 槽无 `cited` → 本批事实不得交给写作侧。

## 例子

**好例**：`批复.docx` 第 14 段"项目总投资为11800万元"→ `FACT-0007`（subject=项目总投资，value=11800，unit=万元，sources=批复/第14段，excerpt 逐字），`submit_block` 成功并生成 pid。

**反例**：`GB 50763` 规定"候梯厅深度不应小于1.8m"，把 1.8 写成"本项目候梯厅深度"并标 E1。正确做法是标 E2（规范转述），项目实际值另找设计图纸；没有就 blocked。
