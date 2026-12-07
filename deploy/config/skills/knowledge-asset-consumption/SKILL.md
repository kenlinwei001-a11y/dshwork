---
name: knowledge-asset-consumption
description: "触发：拿到打包好的知识资产（形包/语料包/本体包），需要按索引读包、沿引用链取数、区分形与值、校验悬空引用并避开已知缺陷。不适用：从原始文档建资产包（knowledge-processing）、生成新结论、把资产包里的数值当客户值使用。"
version: "2.0.0"
---

# 知识资产消费协议（Knowledge Asset Consumption）

资产包的价值在**形**（结构、规则、模板、门禁、索引），不在**值**。本 skill 只消费：读索引 → 按引用取数 → 形/值分流 → 悬空校验 → 缺陷避坑。**不生产资产，不继承数值。**

## 何时使用 / 不适用

- 使用：建图时借历史形包的结构；写作时取骨架/规则/写作提示；审计时对照门禁与缺陷清单；本体消费时查术语/条款/限值。
- 不适用：从零处理原始文档建包（走 knowledge-processing）；已编译图谱的推演写作（走 graph-deductive-writing-skill）；把资产包数值直接写进新项目。
- 误触发防护：只有"一个文件夹/一份 PDF"而没有索引与引用图时，不是资产包；先建索引，不要假装在读包。

## 输入

| 输入 | 必填 | 来源/路径 | 校验 |
|---|---|---|---|
| 资产包根目录 | 是 | `<asset-root>/` | 至少有 `FILE-INDEX.yaml` 或 `INDEX.yaml` |
| 文件索引 | 是 | `<asset-root>/FILE-INDEX.yaml` | 含 `files.*.primary_key/key_fields/referenced_by` 与 `reference_graph[]` |
| 本体工作区 | 消费本体时必填 | `<workspace>`（调用方传入，**无默认值**） | 目录存在且含 `.evoontology/` 或版本文件 |
| 项目库 | 比较值时必填 | `可研项目/<项目>/报告上下文.db` | `slots/materials` 可读 |
| 标准库 | 视情况 | `standards_library.search_standard/get_clause/get_param` | 返回带 code/clause |

**路径纪律**：workspace 与 asset-root 都由调用方显式传入；不同项目不得共用一个隐式默认路径。

## 工具与命令

| 工具/命令 | 参数 | 返回 | 失败 |
|---|---|---|---|
| `browse_semantics(workspace, query, kind, limit)` | workspace 必填；kind=term/mapping/relation/constraint/all；limit 1–6 | 相关术语/映射/关系/约束 | 缺 workspace → `workspace is required`；无命中返回空 |
| `resolve_semantics(workspace, mentions)` | mentions ≤5 | `{term,mappings,relations,constraints,evidence,coverage_status}` | 端点/映射解析失败逐条报 |
| `validate_semantics(workspace, version?)` | workspace；version 可省 | `{passed,errors}` | `passed=false` 列缺文件/坏 JSON/悬空引用 |
| `standards_library.search_standard(q)` | 关键词/标准号 | `{hits,count}` | count=0 时改关键词 |
| `get_clause(code, clause)` | 标准号+条款 | 条款原文 | `standard_not_found` / `clause_not_found` |
| `get_param(name, condition)` | 参数名+条件 | 值/单位/条款 | `available=false` |
| `shape_package.get_block(block)` / `list_blocks(chapter)` | 块 id / 章号 | 块定义/清单 | `block_not_found` |
| `python3 -c "<悬空引用断言>"` | 读 FILE-INDEX 做引用完整性检查 | 打印 `refs ok N` | AssertionError → rc=1 |

## 执行步骤

1. **读索引，不逐个读文件**：先读 `FILE-INDEX.yaml` 的 `files` 与 `reference_graph`；再读 `INDEX.yaml`。没有索引 → `E_NO_INDEX`，先建索引。
2. **校验悬空引用**：对每条 `reference_graph[].to.file`（排除 `(无)/(全部文件)`）断言目标存在；对 `rules_required` 逐个核对规则 id。悬空 → 别名映射或剔除并记入 `_unresolved`，不得静默。
3. **按任务取最小集**：写某节取该节模板；查规则取 `rules.<rule_id>`；查依赖取 `deps_required`；查事实归属取 `fact_source_map`；查标准依据取 `standard-registry`；查坑取 `known-defects`；查门禁取 `quality_gates`。
4. **形/值分流**：每个事实位标五类之一：
   - `HARD_INPUT`（客户必给）、`SOFT_INPUT`（客户可给但必须复算）、`RETRIEVABLE`（可检索，登记 source_url）、`DERIVED`（只能按规则算，缺输入阻塞）、`JUDGMENT`（须绑证据）。
   - 二维一起看：`source_type（谁给）× role（输入/中间量/推演结果）`。
5. **只取形**：引用只存 id/名称（rule_id、clause_id、gate_id、fact_key），不复制表达式/数值；能在别处找到的内容一律存引用。
6. **本体消费**：术语/条款/限值/门禁用 `browse_semantics` / `resolve_semantics`；每次调用带 workspace。`validate_semantics` 只查引用完整性，不校验 relation_type 取值，扩展关系不因此判错。
7. **数值污染检查**：任何来自资产包的值，若被写进新项目 → `E_ASSET_VALUE_LEAK`；值必须来自客户材料/标准/明确算式。
8. **缺陷避坑**：读 `known-defects`；对 `DF9` 类数字解析（如 `0.8→8`）做量级与回放抽查。
9. **写消费记录**：输出 `可研项目/<项目>/_extract/knowledge-assets.json`，记录读了哪些文件、取了哪些引用、悬空与未解析项。

## 输出

- 文件：`可研项目/<项目>/_extract/knowledge-assets.json`
- 本体侧副作用：只读调用，不改版本；需要改本体时交 evoontology 的版本/演化工具。

```json
{
  "asset_root": "<asset-root>",
  "index_version": "2023.1",
  "files_read": ["FILE-INDEX.yaml", "INDEX.yaml", "functions/derivation_templates.yaml"],
  "references": [
    {"no": 6, "from": "fact_source_map.facts[].cross_check_rules[]", "to": "derivation_templates.rules.R-总投资", "how": "中间量必须用规则复算校验", "resolved": true}
  ],
  "dangling": [
    {"no": 9, "to": "rules.R-总建筑面积", "action": "alias→R-建筑面积构成"}
  ],
  "values_used": [
    {"field": "项目总投资", "value": "11800", "provenance": "customer", "source": "批次-01/批复.docx 第14段"}
  ],
  "ontology": {"workspace": "<workspace>", "browsed": ["总投资"], "validated": {"passed": true, "errors": []}}
}
```

**成功样例**：`refs ok 10`（rc=0），`validate_semantics` 返回 `{"passed":true,"errors":[]}`，`values_used` 每项 `provenance=customer/standard/calc`，无 `asset`。

**失败样例**：`{"passed":false,"errors":["relation target not found: ..."]}` 或消费记录中出现 `{"provenance":"asset","value":"…"}` → 值污染，整批退回。

## 失败与修复

| 现象 | 错误码 | 修复动作 |
|---|---|---|
| 没有索引 | `E_NO_INDEX` | 先建 `FILE-INDEX.yaml`；不要逐文件盲读 |
| 引用目标不存在 | `E_DANGLING_REF` | 别名映射或剔除，记入 `_unresolved`；不得静默 |
| 主键查不到规则 | `E_UNKNOWN_RULE_ID` | 核对 `primary_key`；仍无则从 `rules_required` 移除并登记 |
| 缺 workspace | `workspace is required` | 显式传入 `<workspace>`；不要依赖默认 store |
| 本体校验失败 | `E_VALIDATE_FAILED` | 修缺文件/坏 JSON/悬空端点后重跑；版本不动 |
| 从资产包抄了值 | `E_ASSET_VALUE_LEAK` | 改为客户/标准/算式来源；拿不到就标缺口 |
| 把值当形存进模板 | `E_VALUE_IN_SHAPE` | 只存 id/引用；表达式与数值留在定义文件 |
| 数字解析丢点/进错位 | `DF9` 类 | 量级抽查 + `provided≠recomputed` 回放登记待审 |
| 两个包的值混算 | `E_CROSS_ASSET_MIX` | 禁止跨包混算，即使字段名相同 |
| 悬空引用被忽略 | `E_DANGLING_IGNORED` | 悬空必须显式登记；零悬空才可宣布读完 |

## 验证

```bash
# ① 悬空引用零容忍（rc=0，输出 refs ok N）
python3 -c "
import yaml
idx=yaml.safe_load(open('<asset-root>/FILE-INDEX.yaml'))
files=set((idx.get('files') or {}).keys())
bad=[]
for r in idx.get('reference_graph') or []:
    t=(r.get('to') or {}).get('file')
    if t and t not in ('(无)','(全部文件)') and t not in files:
        bad.append(r.get('no'))
assert not bad, f'dangling: {bad}'
print('refs ok', len(idx.get('reference_graph') or []))
"

# ② 本体引用完整性（MCP: validate_semantics(workspace=<workspace>) 返回 passed=true）
# ③ 值污染检查（rc=0；values_used 中不得出现 provenance=asset）
python3 -c "
import json
d=json.load(open('可研项目/<项目>/_extract/knowledge-assets.json'))
leak=[x for x in d.get('values_used',[]) if x.get('provenance')=='asset']
assert not leak, leak
print('values ok', len(d.get('values_used',[])))
"
```

**fail-closed**：悬空引用未登记、`validate_semantics.passed=false`、或存在 `provenance=asset` 的值 → 不允许把资产内容交给写作/审计；先修引用与值来源。

## 例子

**好例**：读 `FILE-INDEX.yaml` 发现 `reference_graph #6` 指向 `derivation_templates.rules.R-总投资`；按 id 取规则，用 `deps_required` 取上游两条事实；新项目值从客户材料取，规则只提供算式；`validate_semantics` 通过；消费记录零悬空。

**反例**：看到资产包案例里"总投资 15000 万元"顺眼，直接写进新项目。正确做法是 `E_ASSET_VALUE_LEAK`：资产包只借结构，数值必须来自本项目客户材料；拿不到就标 blocked/缺口。

## 详细协议（已下沉）

| 文件 | 讲什么 | 何时读 |
|---|---|---|
| `references/标准引用链.md` | 三层库（L1 标准/L2 函数/L3 因果）+ 四类引用 | 引用标准或查限值时 |
| `references/分片检索.md` | 分片键 + 倒排 + 依赖闭包；不可分片时必须显式降级 | 按需取数时 |
| `references/口径冲突判定.md` | 口径差异 vs 计算错误；三级置信度 | 两个数不等时 |
| `references/evoontology-mcp.md` | evoontology 工具、扩展关系、已知坑 | 消费本体时 |

> 注：`references/分片检索.md`、`references/口径冲突判定.md` 中提到的 `corpus_pipeline.*` 是资产包自带模块；**当前工作区未部署时不得声称已执行**，降级为文件读取并登记 `data_mode=full_fallback`。
