---
name: reasoning-extraction-skill
description: "触发：识别原文中的公式、规则、多步推导与中间结论，形成 Reasoning 节点及输入/输出依赖，并落到推导块的 calc。不适用：抽取结论 Claim（claim-extraction）、生成原文没有的新推导、给缺失步骤补默认值。"
version: "2.0.0"
---

# Reasoning Extraction Skill（SK-10）

把原文里的**推导过程**还原为结构化 Reasoning：公式、规则、步骤、参数、输入输出依赖。推导必须来自原文或模板 `calc` 契约；缺失步骤标 GAP/blocked，不替作者合理化。

## 何时使用 / 不适用

- 使用：把"按…计算/由此可得"的推导抽出来；整理公式与参数；还原中间量到最终值的链路；为 `mode=derive` 的块提交 `calc`。
- 不适用：抽判断性结论（走 claim-extraction）；生成新推导或补公式；标准参数拿不到时用行业经验值代替。
- 误触发防护：原文只有结论没有过程 → 不反推公式；只登记"推导不可复原"为 GAP/blocked。

## 输入

| 输入 | 必填 | 来源/路径 | 校验 |
|---|---|---|---|
| 项目 id | 是 | `可研项目/<项目>/报告上下文.db` | 可读 |
| 推导块定义 | 是 | `shape_package.get_block(block)` | `mode=derive`，含 `calc.params/formula_type/formula_desc` |
| 原文推导段 | 是 | `materials(...)` 或标准/政策原文 | 每步可回指到原文 |
| 标准参数 | 视情况 | `standards_library.get_param(name, condition)` | `available=true` 且带 `unit/clause` |
| 标准条款 | 视情况 | `standards_library.get_clause(code, clause)` | 条款原文存在 |
| 依赖图 | 视情况 | `gen/build_deps.py` 生成的 `deps` 表 | 无环 |

## 工具与命令

| 工具/命令 | 参数 | 返回 | 失败 |
|---|---|---|---|
| `get_block(block)` | 块 id | `calc.params[]`（name/kind/unit/from/query）、`formula_type/formula_desc` | `block_not_found` |
| `get_param(name, condition)` | 参数名（可带适用条件） | `{available:true,name,value,unit,condition,clause,code,standard}` | `available=false` + `reason`（未收录/缺条件） |
| `get_clause(code, clause)` | 标准号+条款 | 条款原文 | `standard_not_found`、`clause_not_found` |
| `submit_block(project, block, payload)` | `resolution="filled"`，`calc={resolved,formula,params_used,derived_id?}` | `{ok:true,status,pid,derived_id,formula}` | `derive 未解析计算`、`derive 缺最终算式`、`参数未覆盖: [...]`、`value_not_sourced` |
| `python3 gen/build_deps.py <项目>` | 项目 id | 重建 `deps`（幂等） | 匹配不到时 `unresolved`，不猜 |
| `python3 gen/check_deps.py <项目>` | 项目 id | 解析率、unresolved、环 | 有环或 `deps` 表缺失 rc=1 |
| `python3 gen/extract_selfcheck.py <项目>` | 项目 id | X1（派生值豁免）/X5 | 只出 findings |

## 执行步骤

1. **取块契约**：`get_block` 读 `calc.params` 与 `formula_desc`。确认哪些参数是 `kind=project`（来自项目槽）、`kind=standard/coefficient`（必须走 `get_param`）。
2. **定位推导段**：在 `materials`/原文中找公式、规则、步骤句；记录出处。找不到过程 → `E_NO_PROCESS`，不反推。
3. **逐参数取数**：
   - `project` 参数 → 从已落库槽位取；没有 → `blocked`（缺哪个参数写清）。
   - `standard/coefficient` 参数 → `get_param`；`available=false` → `blocked`，**不得用默认值/行业惯例**。
4. **立式**：按原文/模板的 `formula_type` 写最终算式；每一步标明输入、运算符、输出，保持单位一致（如"每百人"指标注意 ÷100）。
5. **算中间量**：中间步骤可为数值；最终输出必须能从原文公式复算。原文缺步骤 → 标 `GAP`，不补。
6. **写依赖**：`build_deps.py` 从模板 `params.from` 建 `deps`；再跑 `check_deps.py` 确认无环。
7. **提交块**：`submit_block` 传 `calc={resolved:true,formula,params_used:[{name,value,unit,clause?,code?}]}`，`payload.value` 为最终值，`sources` 为公式出处/依据。
8. **复核**：`check_deps.py` rc=0；`submit_block` 返回 `ok=true`；`extract_selfcheck` 无 X1 误报（有 `calc.formula` 派生豁免）。

## 输出

- 数据库：`slots.formula`、`slots.derived_id`、`slots.value`；`deps` 表（parent/child/param_name/section_from/section_to/status）。
- 中间记录：`可研项目/<项目>/_extract/reasoning.json`

```json
{
  "reasonings": [
    {
      "id": "RSN-0004",
      "section": "1.1",
      "block_id": "S-1.1-10",
      "rule_id": "T01",
      "formula_type": "整除取整",
      "formula": "班级数 = ceil(招生人数 / 每班人数上限)",
      "params_used": [
        {"name": "招生人数", "value": 1080, "unit": "人", "source": "project", "section": "1.1"},
        {"name": "每班人数", "value": 50, "unit": "人/班", "source": "standard", "code": "标准号", "clause": "条款号"}
      ],
      "steps": [
        {"no": 1, "expr": "1080 / 50", "result": 21.6},
        {"no": 2, "expr": "ceil(21.6)", "result": 22}
      ],
      "input_refs": ["P-…"],
      "output_ref": "P-…",
      "gaps": []
    }
  ]
}
```

**成功样例**：`submit_block` 返回 `{"ok":true,"status":"filled","pid":"P-…","formula":"班级数 = ceil(1080/50)"}`，`check_deps.py` rc=0。

**失败样例**：`{"ok":false,"errors":["参数未覆盖: [每班人数]"]}` 或 `{"ok":false,"errors":["derive 缺最终算式"]}`。

## 失败与修复

| 现象 | 错误码 | 修复动作 |
|---|---|---|
| 原文没有推导过程 | `E_NO_PROCESS` | 只登记结论；不反推；确需推导的块标 blocked |
| 标准参数未收录 | `available=false` | `blocked` + 写清缺哪个参数；禁止默认值 |
| 参数适用条件不匹配 | `available=false`（reason） | 补 `condition` 重查；仍不匹配就换条款或 blocked |
| 推导未解析 | `derive 未解析计算` | 补 `calc.resolved=true` 与完整 `params_used` |
| 缺最终算式 | `derive 缺最终算式` | 写最终 `formula`，不是中间式子 |
| 参数没覆盖完 | `参数未覆盖: [...]` | 逐个补 `params_used`；项目参数先落槽 |
| 用了默认值 | `E_PARAM_DEFAULTED` | 删除默认值；改 blocked |
| 补了原文没有的步骤 | `E_STEP_INVENTED` | 删除；标 GAP 或 blocked |
| 依赖成环 | `E_DEP_CYCLE`（rc=1） | 回到 `params.from` 修正指向；环不消除不得交稿 |
| 派生值挂错槽 | `E_WRONG_PID` | 派生值只写 derived_id/对应槽；不改客户槽 |

## 验证

```bash
# ① 依赖图无环（rc=0）
python3 gen/check_deps.py <项目>

# ② 依赖重建（幂等，rc=0）
python3 gen/build_deps.py <项目>

# ③ 抽取自查（rc=0；_extract/selfcheck.json 的 X1 对带 calc.formula 的派生槽不应报未溯源）
python3 gen/extract_selfcheck.py <项目>
```

**fail-closed**：任一 derive 块无 `calc.formula` 或 `params_used` 不覆盖模板参数 → 该块不得标 filled；参数 `available=false` 而仍提交值 → 整块退回 blocked。

## 例子

**好例**：模板要求"班级数 = 按招生人数与每班人数上限测算"。`get_param("完全中学每班学生数上限")` 返回 50 人/班（带条款）；项目槽招生人数 1080；算式 `ceil(1080/50)=22`；`params_used` 两条齐全；`submit_block` 成功。

**反例**：`get_param("每班人数")` 返回 `available=false`，却按"经验值 45"算出 24 个班并标 filled。正确做法是 `blocked`，reason 写"每班人数标准参数未收录，需标准库补充或客户提供"，不编参数。
