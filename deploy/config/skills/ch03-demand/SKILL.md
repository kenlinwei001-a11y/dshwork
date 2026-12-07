---
name: ch03-demand
description: "触发：主理人指定 writing-core + 本章，写/改第 3 章（需求分析与产出方案）某节。不适用：其他章、审核判定、跨章调度。"
chapter: "3"
sections: ["3.1", "3.2", "3.3"]
requires: [writing-core]
version: "2026-12-05"
structure: standard
---

# ch03-demand · 第 3 章 项目需求分析与产出方案

公共规则（P-id、交稿门禁、文件位置、失败表）见 writing-core；本章只写特有内容。

## 何时使用 / 不适用

- 使用：写 §3.1 需求分析、§3.2 建设内容和规模、§3.3 项目产出方案。
- 不使用：其他章；审核判定；先定规模再补需求的写法；自造规模公式。

## 输入

| 输入 | 必填 | 来源/路径 | 校验 |
|---|---|---|---|
| 本章每节节包 | 是 | `get_section_pack(project, "<节号>")` | `section` 属于第 3 章；`subsections` 非空 |
| 现状供给与基线 | 是 | 客户材料、公开统计、节包 `items` | 有年份、口径、出处；无出处 → 报缺 |
| 需求预测口径 | 是 | 节包 `items` / 客户材料 | 预测方法与参数来源明确；无来源 → 不写预测值 |
| 规模链条 | 是 | 节包 `items[].formula` | 每一环都有算式；断环 → 停在该环报缺 |
| 建设内容清单 | 是 | 节包 `items` / 客户材料 | 内容逐项可核，不与规模混写 |
| 第 6 章绩效口径 | §3.3 时必填 | 节包 `prior` / 第 6 章交付稿 | 产出指标与绩效指标可勾稽 |

## 工具与命令

| 工具/命令 | 参数 | 返回 | 失败分支 |
|---|---|---|---|
| `list_sections` | `project, "3"` | 第 3 章节清单 | 节号不符 → 停，核对 chapter |
| `get_section_pack` | `project, section` | 本节输入、`items[].formula`、`tables[]` | 缺 `items[].formula` → 对应环报缺，不自算 |
| `coverage` | `project, section` | 本节槽位完成度 | 有未覆盖槽位 → 补写或报缺 |
| `get_conflicts` | `section` | 冲突候选与出处 | 有冲突 → 两侧并列，不裁决 |
| `submit_draft` | `project, section, text, chapter="3"` | 交稿结果 | `chapter_scope_violation` → 停 |
| `python3 gen/self_check.py` | `<节> <项目>` | C1–C12 findings | rc≠0 → 修命中项 |

## 执行步骤

1. `list_sections(project, "3")` 确认三节；逐节 `get_section_pack`。取不到 → 停报。
2. 写 3.1：现状供给/基线 → 需求预测 → 缺口；三步成立之前不写 3.2 的规模。
3. 写 3.2：先列建设内容清单，再按规模链条逐环套 `items[].formula`；断在哪环就停在哪环报缺。
4. 写 3.3：交付内容、服务对象、达到水平；与第 6 章绩效指标勾稽；不自行新增指标。
5. 表块按 `blocks[].cols` 逐列填；非空表不得整节省略、不得合并列或改列名。
6. 自查 → `submit_draft(..., chapter="3")`；失败按 writing-core 失败表处理。

## 法定覆盖项

- §3.1 需求分析：现状供给与基线、需求预测、缺口；必须在 §3.2 之前成立，不得先定规模再补需求。
- §3.2 建设内容和规模：建设内容清单 + 规模指标；规模链条（如学位 → 班数 → 面积 → 投资）逐环只用节包 `items[].formula`，断在哪环就停在哪环并报缺。
- §3.3 项目产出方案：项目建成后交付什么、服务谁、达到什么水平；与第 6 章绩效管理方案勾稽。

## 论证骨架

- §3.3 合理性型（4 步）：产出 → 服务对象 → 水平/标准 → 与绩效指标的勾稽；按节包 `argument` 执行。
- §3.1 / §3.2 按节包 `argument`；节包未给骨架时，3.1 用「供给—需求—缺口」，3.2 用「内容—链条—值」。

## 本章禁令

- 不得颠倒顺序：需求分析未成立前不得写定建设规模。
- 推演不得自造公式；缺 `items[].formula` 就报缺，不得用其他口径凑数。
- 表块按 `blocks[].cols` 逐列填；不得合并列、不得改列名、不得整节省略非空表。

## 输出

- 文件同 writing-core：`teams/write/<节号>.md`、`_selfcheck/<节号>.json`、`_repair/<节号>.md`。
- 3.2 输出必须同时有「建设内容清单」和「规模链条逐环值」；每环标 P-id 或 `〔待补〕`。
- 判定行：

```
CH03-OK sections=<n> filled=<n> pids=<n> blanks=<n>
CH03-FAIL at=<节号> reason=<原因>
```

- 成功示例：`CH03-OK sections=3 filled=3 pids=26 blanks=2`
- 失败示例：`CH03-FAIL at=3.2 reason=规模链条第 2 环无算式`

## 失败与修复

| 现象 | 错误码 | 修复动作 |
|---|---|---|
| 先写规模后补需求 | —（顺序错误） | 退回 3.1，待供给/需求/缺口成立后再写 3.2 |
| 规模链条断环 | —（节包缺 formula） | 停在断环报缺，登记责任方与时点；不用其他口径补 |
| 非空表被省略 | `G-TABLE-INDEXED` | 按 `blocks[].cols` 补表并重建索引 |
| 自造公式 | —（越界计算） | 删除自算值，只用节包算式 |
| 提交被拒 | `chapter_scope_violation` | 核对节归属 |

## 验证

在项目根执行：

1. `python3 gen/self_check.py <节> <项目>` → rc=0。
2. `python3 gen/audit_precheck.py <节> <项目>` → rc=0。
3. `coverage(project, section)` 返回无未覆盖槽位；非空表数量与正文表数量一致。
4. 人工检查点：3.1 三步在 3.2 之前成立；3.2 每环都有算式或缺口标记；3.3 与第 6 章指标可勾稽。

fail-closed：3.1 未成立就出现规模值、链条断环却出现后续值、非空表缺失 → 不 submit。

## 例子

- 好例（3.2）：`按节包「学位→班额→班数→面积」链条：学位 <值> 个〔P-000101〕 → 班数 <值> 个〔P-000102〕 → 建筑面积 <值> 平方米〔P-000103〕，每环参数均带 P-id。`
- 坏例（3.2）：`参照同类项目经验，建筑面积按每生 XX 平方米估算。`——自造口径、无算式、无 P-id。
- 边界例：链条只有「学位→班数」，没有「班数→面积」→ 只写到班数，面积写 `〔待补:W-3.2-nn〕`，不乘经验指标。

## 参考检索（可选）

- 按 `writing-core` 的“参考历史报告”执行。
- 本章 canonical sections 与 query terms 见 `writing-core/references/chapter-reference-map.yaml` 中本章条目。
- 只借文体/结构，不借事实、数字、专名、结论、标准；参考不得改变 Section Contract 的标题、编号、字段、顺序、单位。
