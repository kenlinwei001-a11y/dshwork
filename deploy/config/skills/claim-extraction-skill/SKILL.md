---
name: claim-extraction-skill
description: "触发：识别判断、结论、风险、预测、因果与建议等 Claim，并建立 Claim→Fact/Claim 依赖。不适用：判定真伪（claim-validation）、定位原文出处（evidence-extraction）、把有具体取值的陈述算成 Claim。"
version: "2.0.0"
---

# Claim Extraction Skill（SK-07）

识别文本中的**判断性陈述**：结论、风险、预测、因果、建议、评价，并记录它们依赖哪些事实/中间结论。本 skill 只识别与建依赖，不判真伪、不配证据、不改写原文。

## 何时使用 / 不适用

- 使用：从可研正文/说明中挑出结论与风险；区分事实与观点；整理"因为…所以…"的推理链；写节级结论到 `conclusions` 表。
- 不适用：判断 Claim 是否成立（走 claim-validation）；为 Claim 找原文（走 evidence-extraction）；评价证据关系（走 claim-evidence-binding）；把带具体数字/条款的陈述当 Claim。
- 误触发防护：句子有明确取值且无判断词 → 归 fact，不归 Claim；引述他人观点必须标 `attributed_to`，不算作者 Claim。

## 输入

| 输入 | 必填 | 来源/路径 | 校验 |
|---|---|---|---|
| 项目 id | 是 | `可研项目/<项目>/报告上下文.db` | 可读 |
| 句子/段落 | 是 | `materials(id,batch_id,file,para_no,text)` | 可回指 |
| 事实清单 | 视情况 | `_extract/facts.json` | Claim 的 `depends_on` 只能引用真实 fact/claim id |
| 既有结论 | 视情况 | `list_conclusions(project, chapter)` | 避免同节重复结论 |

## 工具与命令

| 工具/命令 | 参数 | 返回 | 失败 |
|---|---|---|---|
| `add_conclusion(project, section, claim)` | 节号 + 结论文本（建议 ≤120 字） | `{ok:true,section,chapter,claim,replaced}`；同节覆盖、重复提交幂等 | `claim_empty`；>120 字给 `warning` |
| `list_conclusions(project, chapter)` | 章号（可 `4`/`第4章`/`4.1`） | `{count,conclusions[]}` | 章号无法解析时返回全量 |
| `sqlite3 可研项目/<项目>/报告上下文.db "<SQL>"` | 读取段落/既有槽位 | 行集 | 库缺失时先跑抽取前置 |
| `python3 -c "<Claim schema 断言>"` | 检查 `_extract/claims.json` | 打印 `claims ok N` | AssertionError → rc=1 |

## 执行步骤

1. **切句**：按句号/分号切；保留原句与出处（`source.batch_id/file/para_no`）。
2. **分类**：按判断词与结构定类型：
   - 结论 `conclusion`：总结性判断（"本项目可行/必要/合理"）；
   - 风险 `risk`：不确定性/不利后果（"存在…风险/可能延误"）；
   - 预测 `prediction`：未来状态（"预计…/将…"）；
   - 因果 `causal`：A 导致/有利于 B；
   - 建议 `recommendation`：应/建议/宜；
   - 评价 `evaluation`：充分/合理/必要/可行等评价词。
3. **排除事实**：有具体取值 + 无判断词 → 不抽 Claim，记 `route_to=fact-extraction`。
4. **归属**：引述句（"专家认为/批复指出"）写 `attributed_to`；未署名的作者判断才归本报告。
5. **建依赖**：`depends_on` 只填已存在的 fact/claim id；没有上游就留空，不猜。
6. **写文件**：`_extract/claims.json` 保存全量 Claim。
7. **节级结论**：每个需要给写作用的节，选**一条**主结论调 `add_conclusion`；同节再交会覆盖，先确认旧结论已废弃。
8. **自检**：跑 schema 断言 + `list_conclusions` 核对条数与文本。

## 输出

- 文件：`可研项目/<项目>/_extract/claims.json`
- 数据库副作用：`conclusions(section, chapter, claim, supports, created_at)`，由 `add_conclusion` 写入。

```json
{
  "claims": [
    {
      "id": "CLM-0003",
      "section": "1.2",
      "claim_type": "conclusion",
      "text": "本项目建设是必要的。",
      "attributed_to": null,
      "depends_on": ["FACT-0007", "FACT-0012"],
      "source": {"batch_id": "批次-02", "file": "可研说明.md", "para_no": 18},
      "excerpt": "本项目建设是必要的。"
    },
    {
      "id": "CLM-0009",
      "section": "9.1",
      "claim_type": "risk",
      "text": "施工期可能对周边交通造成短时影响。",
      "attributed_to": "设计单位",
      "depends_on": [],
      "source": {"batch_id": "批次-02", "file": "会议纪要.md", "para_no": 7},
      "excerpt": "设计单位认为，施工期可能对周边交通造成短时影响。"
    }
  ],
  "routes": [{"section": "1.1", "text": "总投资为11800万元", "route_to": "fact-extraction"}]
}
```

**成功样例**：`add_conclusion(project, "1.2", "本项目建设是必要的。")` 返回 `{"ok":true,"replaced":0}`；`list_conclusions` 能读到。

**失败样例**：`add_conclusion(project, "1.2", "")` → `{"ok":false,"error":"claim_empty"}`。

## 失败与修复

| 现象 | 错误码 | 修复动作 |
|---|---|---|
| 空结论 | `claim_empty` | 补文本；没有结论就不写 |
| 事实被当 Claim | `E_FACT_AS_CLAIM` | 有具体取值/无判断词 → 路由到 fact-extraction |
| 引述未标归属 | `E_UNATTRIBUTED_QUOTE` | 补 `attributed_to`；归属不明就标"未署名"，不当作者结论 |
| 依赖指向不存在的 id | `E_UNKNOWN_DEPENDENCY` | 只引用真实 id；先跑 fact/claim extraction |
| 同节多条主结论互相覆盖 | `E_CONCLUSION_OVERWRITE` | 每节只留一条主结论；其余进 `claims.json` |
| 结论超过 120 字 | `warning` | 压缩为一句判断；细节留给正文 |
| 原文被改写 | `E_CLAIM_REWRITTEN` | `text` 用原句；如需概括另存 `summary`，不替换原文 |

## 验证

```bash
# ① schema 断言（rc=0，输出 claims ok N）
python3 -c "
import json
d=json.load(open('可研项目/<项目>/_extract/claims.json'))
cs=d['claims']
assert cs, 'empty'
ids={c['id'] for c in cs}
assert len(ids)==len(cs), 'dup id'
for c in cs:
    assert c.get('claim_type') in {'conclusion','risk','prediction','causal','recommendation','evaluation'}, c
    assert c.get('text') and c.get('source'), c
    assert all(x in ids or x.startswith('FACT-') for x in c.get('depends_on',[])), c
print('claims ok', len(cs))
"

# ② 节级结论已落库（rc=0，count>0）
# MCP: list_conclusions(project=\"<项目>\", chapter=\"<章>\" )
```

**fail-closed**：Claim 无 `source`、依赖悬空、或 `add_conclusion` 返回 `claim_empty` → 本节不得进入证据绑定。

## 例子

**好例**：原文"项目建成后可新增学位 1080 个，能够缓解片区入学压力，因此本项目建设是必要的。"→ 前两句中有具体取值，归 fact；"本项目建设是必要的"归 Claim（conclusion），`depends_on` 指向两个 fact id。

**反例**：把"总投资 11800 万元"识别成 Claim（因为句子里有"为"）。正确做法是归 fact；Claim 只留判断性表述。
