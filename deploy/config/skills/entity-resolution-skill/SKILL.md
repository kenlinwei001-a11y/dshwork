---
name: entity-resolution-skill
description: "触发：判断两个名称/提及是否同一实体，合并同义词、别名、简称与跨文档重复，输出 SAME / NOT_SAME / AMBIGUOUS。不适用：新增实体（entity-extraction）、判定实体类型（ontology-resolution）、证据不足时硬合并。"
version: "2.0.0"
---

# Entity Resolution Skill（SK-11）

对 entity-extraction 产出的 mention 做**身份判定**：SAME（同一实体）、NOT_SAME（不同实体）、AMBIGUOUS（证据不足，暂不合并）。只合并，不新增，不改写原文。

## 何时使用 / 不适用

- 使用：同一单位在不同文件出现全称/简称；跨文档重复；主体有统一信用代码/地址/电话可核对；需要给出 canonical 实体供事实归属。
- 不适用：从原文抽新实体（走 entity-extraction）；判类型（走 ontology-resolution）；只凭名称相似就合并。
- 误触发防护：只有"看起来像"而没有可核对证据 → 必须 AMBIGUOUS；不得为了让图更干净而合并。

## 输入

| 输入 | 必填 | 来源/路径 | 校验 |
|---|---|---|---|
| 实体清单 | 是 | `可研项目/<项目>/_extract/entities.json` | 每个实体有 id/name/type/mentions |
| mention 原文 | 是 | 同上 `mentions[].text/source` | 逐字可回指 |
| 权威标识 | 视情况 | `materials` 中的统一社会信用代码、注册地址、法人、电话 | 原值逐字，不改写 |
| 客户确认 | 视情况 | 客户答复/盖章文件 | 有则优先于推断 |

## 工具与命令

| 工具/命令 | 参数 | 返回 | 失败 |
|---|---|---|---|
| `sqlite3 可研项目/<项目>/报告上下文.db "<SQL>"` | 在 `materials` 中核对信用代码/地址/电话/全称 | 命中段落 | 无命中 → 无权威标识，只能 AMBIGUOUS |
| `python3 -c "<身份判定断言>"` | 检查 `entities.resolved.json` 的簇结构与证据 | 打印 `resolution ok N` | AssertionError → rc=1 |

本 skill **不写数据库、不调用 MCP**；输出 `_extract/entities.resolved.json`。

## 执行步骤

1. **建候选对**：按名称规范化（去空白、全半角、括号注释）分组；同组进入判定，不同组不强行拉对。
2. **查硬证据**（按优先级）：
   - 统一社会信用代码相同 → SAME；
   - 注册地址 + 法人 + 名称高度一致 → SAME；
   - 原文明确写"以下简称/又称/即" → SAME；
   - 信用代码/地址/法人互相冲突 → NOT_SAME。
3. **查软证据**：简称与全称的包含关系、同一落款/印章描述、同一项目上下文。软证据只能支持 SAME，不能单独定 SAME。
4. **判三级**：
   - SAME：≥1 条硬证据，或客户书面确认；
   - NOT_SAME：存在互斥硬标识；
   - AMBIGUOUS：只有名称相似/上下文相邻。
5. **合并簇**：SAME 簇给 `cluster_id` 与 `canonical_name`（取客户材料中最正式的全称）；保留全部 `member_ids` 与 mention。
6. **不覆盖原文**：每个成员的原 name/mentions 原样保留；`canonical_name` 只作为簇标签。
7. **写文件并自检**：写 `_extract/entities.resolved.json`，跑断言。

## 输出

- 文件：`可研项目/<项目>/_extract/entities.resolved.json`

```json
{
  "clusters": [
    {
      "cluster_id": "CL-001",
      "decision": "SAME",
      "canonical_name": "某某建设投资集团有限公司",
      "member_ids": ["ENT-0001", "ENT-0007"],
      "evidence": [
        {"kind": "credit_code", "value": "9111XXXXXXXXXXXXXX", "source": {"file": "营业执照.txt", "para_no": 2}},
        {"kind": "text_definition", "value": "以下简称某某集团", "source": {"file": "任务书.md", "para_no": 5}}
      ],
      "reason": "信用代码一致且原文明确简称"
    },
    {
      "cluster_id": "CL-002",
      "decision": "AMBIGUOUS",
      "canonical_name": null,
      "member_ids": ["ENT-0012", "ENT-0018"],
      "evidence": [{"kind": "name_similarity", "value": "共有4字", "source": {"file": "会议纪要.md", "para_no": 9}}],
      "reason": "仅名称相似，无信用代码/地址/简称定义"
    }
  ]
}
```

**成功样例**：`resolution ok 6`（rc=0），SAME 簇 2 个、AMBIGUOUS 簇 1 个、NOT_SAME 对 3 个。

**失败样例**：SAME 簇只有一个 member，或成员无任何 mention → 断言失败，退回。

## 失败与修复

| 现象 | 错误码 | 修复动作 |
|---|---|---|
| 引用了不存在的实体 id | `E_UNKNOWN_ENTITY_ID` | 回 entities.json 核对；不造 id |
| 没有证据就 SAME | `E_MERGE_WITHOUT_EVIDENCE` | 改 AMBIGUOUS；或补信用代码/地址/简称定义 |
| 同一 id 出现在多个 SAME 簇 | `E_ID_COLLISION` | 合并簇或拆分；一个实体只能归一个 SAME 簇 |
| 互斥标识仍判 SAME | `E_IDENTIFIER_CONFLICT` | 改 NOT_SAME，并记录冲突标识 |
| AMBIGUOUS 被写进 canonical | `E_AMBIGUOUS_AS_SAME` | AMBIGUOUS 簇 `canonical_name=null`，成员保持独立 |
| 合并后改了原文 mention | `E_MENTION_REWRITTEN` | 恢复逐字原文；只加簇标签，不改 mention |
| 简称包含关系当硬证据 | `E_SOFT_AS_HARD` | 降级为软证据；仍需硬证据或客户确认 |

## 验证

```bash
# rc=0，输出 resolution ok N
python3 -c "
import json
d=json.load(open('可研项目/<项目>/_extract/entities.resolved.json'))
ids=set()
for c in d['clusters']:
    assert c['decision'] in {'SAME','NOT_SAME','AMBIGUOUS'}, c
    assert c.get('member_ids'), c
    assert len(set(c['member_ids']))==len(c['member_ids']), 'dup member'
    if c['decision']=='SAME':
        assert len(c['member_ids'])>=2 and c.get('canonical_name'), c
        assert c.get('evidence'), c
    if c['decision']=='AMBIGUOUS':
        assert c.get('canonical_name') is None, c
    for i in c['member_ids']:
        assert i not in ids, 'id in multiple clusters'
        ids.add(i)
print('resolution ok', len(d['clusters']))
"
```

**fail-closed**：任一 SAME 簇无硬证据、任一 AMBIGUOUS 簇被当作 canonical、或同一 id 跨簇 → 整批退回；不许把不确定合并交给下游。

## 例子

**好例**："某某建设投资集团有限公司"（营业执照）与"某某集团"（会议纪要，原文写"以下简称某某集团"）→ SAME；证据是信用代码 + 简称定义，canonical 用全称，两个 mention 都保留。

**反例**："某某区教育局"与"某某区教育委员会"名称相近，但无信用代码/地址/简称定义 → 判 AMBIGUOUS，不合并。硬合并会让后续事实归属到错误主体。
