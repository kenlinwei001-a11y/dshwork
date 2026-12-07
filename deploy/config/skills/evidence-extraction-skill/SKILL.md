---
name: evidence-extraction-skill
description: "触发：为一条 Fact/Claim 找出处、页码、批次段号与逐字原文，产出 Evidence 记录。不适用：评价证据强弱或关系类别（claim-evidence-binding）、生成不存在的引用、改写原文。"
version: "2.0.0"
---

# Evidence Extraction Skill（SK-08）

给定一条 Fact/Claim，在客户材料、标准原文、政策原文中定位**可复核的原文片段**，并给出来源坐标：批次/文件/段号（或标准号/条款/页码）。本 skill 只回答"出处在哪、原文是什么"，不回答"这条结论对不对"。

## 何时使用 / 不适用

- 使用：给结论配原文；数字/条款找出处；跨文档定位同一表述；为 `submit_block` 准备 `excerpt` 与 `sources`；核对已有引用是否逐字命中。
- 不适用：判断 SUPPORT/PARTIAL_SUPPORT/CONTRADICT（走 claim-evidence-binding）；裁决冲突（走 conflict-detection）；没有原文时编造页码或"相近段落"。
- 误触发防护：目标是"预测/建议/判断"且原文没有对应事实陈述时，输出 `found=false`，不拿相邻段落冒充。

## 输入

| 输入 | 必填 | 来源/路径 | 校验 |
|---|---|---|---|
| 项目 id | 是 | `可研项目/<项目>/报告上下文.db` | `materials` 表可读且非空 |
| 目标 Fact/Claim | 是 | 上游 `_extract/facts.json` 或 `_extract/claims.json` | 至少有 `id` + 可检索的取值/关键词 |
| 客户材料 IR | 是 | `materials(id,batch_id,file,para_no,text)` | 每条证据必须能回指到一行 |
| 标准原文 | 视情况 | `基准/标准原文/*.txt`；`standards_library.get_clause` | 条款号必须真实存在 |
| 政策原文 | 视情况 | `基准/政策原文/*.txt` | 只能引用原文，不引用二手解读 |

**先决条件**：没有 Fact/Claim id、或没有 `materials` 行时不得开始；先回到 document-parsing。

## 工具与命令

| 工具/命令 | 参数 | 返回 | 失败 |
|---|---|---|---|
| `sqlite3 可研项目/<项目>/报告上下文.db "<SQL>"` | `materials` 查询（按关键词/数字/文件） | `id,batch_id,file,para_no,text` | 表不存在/库缺失：stderr 非空，先跑 document-parsing |
| `search_standard(q)` | 关键词/标准号 | `{hits:[{code,name,version,status}],count}` | 无命中时 `count=0`（不是错误，改关键词） |
| `get_clause(code, clause)` | 标准号 + 条款号 | `{code,name,version,clause,text,status}` | `standard_not_found` / `clause_not_found`（附可用条款列表） |
| `submit_block(project, block, payload)` | `payload.excerpt` + `payload.sources[]` | `{ok:true,pid,...,status}`，同时写 `fact_locations.snippet` | `filled 无 sources`、`filled 缺 excerpt`、`excerpt 过短(n字)`、`excerpt 与 value 相同`、`value_not_sourced` |
| `python3 gen/check_text_provenance.py --project <项目>` | 项目 id | 打印达标/违规；写 `评估/文本溯源-违规.md` | 有违规 rc=1 |
| `grep -F -- "<excerpt>" <源文件>` | 逐字片段 | 命中行 | 无命中即 `E_EXCERPT_MISMATCH` |

## 执行步骤

1. **拆目标**：从 Fact/Claim 取 `subject/predicate/value` 或关键词。丢掉泛词（"项目/建设/相关"），保留数字、单位、专名、条款号。
2. **查客户材料**：对每个检索词执行 `materials` SQL；候选按"同段同时命中 ≥2 个检索词"排序。记录 `batch_id/file/para_no/text`。
3. **查标准**：有标准号 → `search_standard` 锁定 code；知道条款 → `get_clause`。只引用 `text` 非空且 `status` 可用的条款；`clause_not_found` 时列出可用条款，不猜原文。
4. **查政策**：在 `基准/政策原文/*.txt` 中检索；记录文件名与行号（或字符偏移）。
5. **截取逐字片段**：按句号/分号边界取 1–5 句，长度 ≥30 字；保留限定词（"原则上/不超过/不低于/暂按"）。**不得改写、补词、换序**。
6. **自校验**：用 `grep -F` 对源文件或 `materials.text` 验证 excerpt 逐字命中；数字必须原样出现在片段中。
7. **落证据记录**：写 `可研项目/<项目>/_extract/evidence.json`。
8. **写穿到库**：需要绑定槽位时调用 `submit_block`，把同一 excerpt 放入 `payload.excerpt`，把 `{title,locator}` 放入 `payload.sources`。`fact_locations.snippet` 由工具落库（`para_idx/char_off` 目前为空，精确坐标保留在 `_extract/evidence.json`）。

## 输出

- 文件：`可研项目/<项目>/_extract/evidence.json`
- 数据库副作用：`fact_locations(pid, chapter, section, para_idx, char_off, snippet)`，其中 `snippet` = 提交的 excerpt 前 500 字。

```json
{
  "items": [
    {
      "id": "EV-0001",
      "target_id": "FACT-0007",
      "source_kind": "material",
      "source": {"file": "批复.docx", "batch_id": "批次-01", "para_no": 14},
      "locator": "批次-01/批复.docx 第14段",
      "excerpt": "项目总投资为11800万元，其中工程费用9200万元，工程建设其他费用1800万元。",
      "char_span": {"start": 0, "end": 38},
      "found": true
    },
    {
      "id": "EV-0002",
      "target_id": "FACT-0011",
      "source_kind": "standard",
      "source": {"code": "GB 50016-2014", "clause": "5.1.1"},
      "locator": "GB 50016-2014 第5.1.1条",
      "excerpt": "……",
      "found": true
    }
  ],
  "missing": [
    {"target_id": "CLAIM-0003", "searched_scope": ["materials", "基准/标准原文"], "reason": "原文无对应陈述"}
  ]
}
```

**成功样例**：`EV-0001` 的 excerpt 能 `grep -F` 命中 `批复.docx` 对应段落；`submit_block` 返回 `ok=true` 且 `pid` 非空。

**失败样例**：

```json
{"target_id": "CLAIM-0003", "found": false, "reason": "查过 materials 全部批次与标准原文，无对应陈述"}
```

## 失败与修复

| 现象 | 错误码 | 修复动作 |
|---|---|---|
| 没有目标 id | `E_NO_TARGET` | 先跑 fact/claim extraction，拿到稳定 id |
| 目标在材料中查不到 | `E_NOT_FOUND` | 记录 `searched_scope` 与关键词；转缺口/待客户，不编引用 |
| 标准号不存在 | `standard_not_found` | 用 `search_standard` 纠正编号；仍无则标缺口 |
| 条款不存在 | `clause_not_found` | 从返回的 `available` 里选真实条款，或改引用层级 |
| excerpt 少于 30 字 | `excerpt 过短` | 扩到完整句，补上下文限定词 |
| excerpt 与 value 相同 | `excerpt 与 value 相同` | 换成含该值的原文句，而不是只抄值 |
| excerpt 不是逐字原文 | `E_EXCERPT_MISMATCH` | 重新从源文本复制；禁止同义改写 |
| 提交时无 sources | `filled 无 sources` | 补 `[{title,locator}]`；来源不能为空 |
| 数字在材料中找不到 | `value_not_sourced` | 定位真正来源；若为算式派生，改走 reasoning-extraction 填 `calc.formula` |
| 找到多个互斥表述 | `E_MULTI_CANDIDATE` | 全部保留为证据，交 conflict-detection；本 skill 不选一个 |

## 验证

```bash
# ① 逐字命中：对每条 found=true 的 excerpt 做 -F 检索（rc=0 且每条至少 1 行）
grep -F -- "<excerpt>" "<源文件或 基准/标准原文/对应文件>"

# ② 全库文本溯源：rc=0 表示无未命中段
python3 gen/check_text_provenance.py --project <项目>

# ③ 抽取自查中的摘录项：rc=0；随后检查 _extract/selfcheck.json 中无 X3摘录逐字 信号
python3 gen/extract_selfcheck.py <项目>
```

**fail-closed**：任一 `found=true` 的 excerpt 无法逐字命中，或 `check_text_provenance.py` rc=1 → 本批证据全部退回重做；禁止把"相近段落"标成同一出处。

## 例子

**好例**：Claim"项目总投资 11,800 万元"→ SQL 搜 `11800` 命中 `批次-02/可研修改说明.md` 第 9 段；excerpt 原文为"项目总投资11800万元（含暂列金额600万元）"；`sources` 写 `批次-02/可研修改说明.md 第9段`；`grep -F` 命中。

**反例**：Claim"本项目建设是必要的"→ 原文只有"项目建成后可缓解学位压力"，却把后一句当 SUPPORT 证据。正确做法是 `found=false`（没有对"必要性"的直接陈述），交 claim-evidence-binding 判 INSUFFICIENT，而不是硬配一段。
