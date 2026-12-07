---
name: entity-extraction-skill
description: "触发：从文本中抽取企业、项目、基地、设施、产线、客户、材料、供应商、标准等实体及逐字 mention 位置。不适用：同名消歧/别名合并（entity-resolution）、本体类型归属（ontology-resolution）、推断文中未出现的实体。"
version: "2.0.0"
---

# Entity Extraction Skill（SK-03）

从已解析的段落中抽取**实体 mention**：实体名、类型、在原文中的位置。输出是"候选清单"，不是"唯一实体表"——同名合并留给 entity-resolution。

## 何时使用 / 不适用

- 使用：列出文中出现的单位/项目/设施/材料/供应商；为事实抽取建立 subject 词典；为定性冲突（项目名称、学校类型、用地性质等）准备独立槽位候选。
- 不适用：判断"这两个名字是不是同一家"（走 entity-resolution）；判定实体本体类型（走 ontology-resolution）；把常识或行业名单补进文本。
- 误触发防护：只有实体清单没有原文定位时，不算完成；每个实体至少一条逐字 mention。

## 输入

| 输入 | 必填 | 来源/路径 | 校验 |
|---|---|---|---|
| 项目 id | 是 | `可研项目/<项目>/报告上下文.db` | `materials` 非空 |
| 文本段 | 是 | `materials(id,batch_id,file,para_no,text)` | 每条 mention 能回指到行 |
| 目标块契约 | 视情况 | `shape_package.get_block(block)` | 需要按块 `columns/inputs` 对齐实体类型时 |
| 实体类型表 | 是 | 下列固定枚举 | 不允许自定义类型名 |

**类型枚举**（只许这些值）：`org`、`project`、`site`、`facility`、`line`、`customer`、`material`、`supplier`、`standard`、`person`、`other`。

## 工具与命令

| 工具/命令 | 参数 | 返回 | 失败 |
|---|---|---|---|
| `sqlite3 可研项目/<项目>/报告上下文.db "<SQL>"` | `materials` 只读查询 | 段落行 | 表缺失/库缺失：先跑 document-parsing |
| `get_block(block)` | 块 id | 块定义（`columns/inputs/block_type`） | `block_not_found` |
| `list_blocks(chapter)` | 章号 | 本章块清单 | 章号为空时 `count=0` |
| `python3 -c "<schema 断言>"` | 读 `_extract/entities.json` 做结构与逐字校验 | 打印 `entities ok N` | AssertionError → rc=1 |

本 skill **不写数据库**；输出 `_extract/entities.json`，由 entity-resolution 消费，再由 fact-extraction 使用。

## 执行步骤

1. **取文本范围**：按目标章/节从 `materials` 取段落；记录 `batch_id/file/para_no`。
2. **按枚举识型**：机构/客户/供应商→`org/customer/supplier`；项目名→`project`；场地/基地→`site`；建筑/车间/产线→`facility/line`；材料设备→`material`；标准号→`standard`。
3. **抓逐字 mention**：记录 `text`（必须与原文完全一致）、`source`、`char_span.start/end`。同一实体在文中多次出现 → 多条 mention，不合并。
4. **不推断**：原文只写"某局/某公司"时，实体名就是"某局/某公司"，不得补成具体单位。
5. **别名不合并**：看到"XX建设投资集团"与"XX集团"分别建实体，`aliases_hint` 可留线索，但 `canonical` 不在这里定。
6. **定性字段单独列**：项目名称、学校类型、办学性质、用地性质、用途等出现多值时，分别建实体候选并标 `qualitative=true`，供 conflict-detection 建独立冲突槽。
7. **写文件并自检**：写 `_extract/entities.json`，跑 schema 断言。

## 输出

- 文件：`可研项目/<项目>/_extract/entities.json`

```json
{
  "entities": [
    {
      "id": "ENT-0001",
      "name": "某某建设投资集团有限公司",
      "type": "org",
      "qualitative": false,
      "mentions": [
        {
          "text": "某某建设投资集团有限公司",
          "source": {"batch_id": "批次-01", "file": "任务书.md", "para_no": 3},
          "char_span": {"start": 12, "end": 26}
        }
      ],
      "aliases_hint": ["某某集团"]
    }
  ],
  "stats": {"entities": 1, "mentions": 1}
}
```

**成功样例**：`python3 -c` 断言输出 `entities ok 24`（rc=0）。

**失败样例**：某实体 `mentions=[]` 或 `name` 在其 mention 文本中找不到 → 断言失败（rc=1），该实体作废重抽。

## 失败与修复

| 现象 | 错误码 | 修复动作 |
|---|---|---|
| 实体没有 mention | `E_EMPTY_MENTION` | 回原文补逐字片段；补不到就删实体 |
| mention 无 source/span | `E_NO_SPAN` | 补 `source` 与 `char_span`；不接受"大概在第几页" |
| 类型不在枚举 | `E_UNKNOWN_TYPE` | 改用枚举值；确实无法归类用 `other` 并写 reason |
| 实体名原文没有 | `E_INVENTED_ENTITY` | 删除；原文写什么就抽什么 |
| id 重复 | `E_DUPLICATE_ID` | 重新编号，id 全局唯一 |
| 把别名合并成一个 | `E_ALIAS_MERGED` | 拆回两个实体，留 `aliases_hint`，交 entity-resolution |
| 定性多值被并进长文本 | `E_QUALITATIVE_MERGED` | 每个定性维度独立实体候选，`qualitative=true` |

## 验证

```bash
# 结构 + 逐字校验（rc=0，输出 entities ok N）
python3 -c "
import json
d=json.load(open('可研项目/<项目>/_extract/entities.json'))
es=d['entities']
assert es, 'empty'
assert len({e['id'] for e in es})==len(es), 'duplicate id'
for e in es:
    assert e.get('name') and e.get('type') in {'org','project','site','facility','line','customer','material','supplier','standard','person','other'}, e
    assert e.get('mentions'), e
    for m in e['mentions']:
        assert m.get('source') and m.get('char_span') is not None, e
        assert e['name'] in m['text'], (e['id'], m['text'])
print('entities ok', len(es))
"
```

**fail-closed**：任一实体名不在其 mention 文本中、或 mention 缺 source/span → 整批退回；不允许把未定位实体交给 entity-resolution。

## 例子

**好例**：`任务书.md` 第 3 段"建设单位为某某建设投资集团有限公司"→ `ENT-0001`（type=org，mention 原文逐字，source=批次-01/任务书.md#3）。同段"项目名称为某某学校新建工程"→ `ENT-0002`（type=project，qualitative=true）。

**反例**：原文只写"由区教委引进"，却把实体写成具体学校名。正确做法是实体名保持"区教委"，不补专名；确实需要具体主体时列为缺口，交客户确认。
