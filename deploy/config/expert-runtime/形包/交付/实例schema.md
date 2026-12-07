# 实例 schema（抽取专家产出，写作专家消费）

> 实例 = **与形包模板同构**的一份文件，块 id 一一对应，只是每块多了"取到了什么、从哪来、解析到什么程度"。
> 写作专家读实例，不再有第二份模板。

## 文件

```
项目/<项目id>/实例.yaml
```

## 结构

```yaml
meta:
  形包指纹: "<模板 meta.形包指纹>"   # 必须原样带回，用于对齐版本
  项目: "<项目名称>"
  抽取时间: "<ISO>"
  来源清单: ["任务书.docx", "红线图.pdf", "…"]

blocks:
  S-4.2-4:                          # key = 模板里的块记录 id
    block_id: B-S-4.2-4
    section: "4.2"
    title: "工程地质条件"
    resolution: filled              # filled | partial | not_found | conflict | not_applicable | blocked
    gaps: []                        # partial 时必填：还缺什么

    value: "场地地层为第四系冲洪积层，②层粉质黏土承载力特征值 120kPa"
    excerpt: "①素填土，厚 0.5–1.2m；②粉质黏土，承载力特征值 120kPa；③中砂…
              地下水埋深 3.2–4.0m；未发现不良地质作用。"   # 关键内容摘录，全而简洁
    sources:
      - {type: 勘察报告, title: "XX 岩土工程勘察报告（2024）", locator: "p12 §3.2"}
    confidence: medium              # high | medium | low

    calc:                           # 仅 mode=derive 的块需要
      resolved: true
      formula: "车位数 = 教职工数 ÷ 100 × 配建指标"   # 抽取侧查标准后确定的最终算式
      params_used:
        - {name: 教职工数, value: 84, unit: 人, source: "1.1 教职工编制定额"}
        - {name: 配建指标, value: "15", unit: 个/百人, source: "DB11/T 1813-2020 三类地区"}
      standard_clauses: ["DB11/T 1813-2020 4.2.3"]

    reason: ""                      # not_found / blocked / not_applicable 必填
```

## 五值的判定

| resolution | 何时用 | 必填 |
|---|---|---|
| `filled` | 取到并核过 | `value` + `sources` + **`excerpt`**；derive 型还要 `calc` |
| `partial` | 有内容但不全（如只有区域资料、缺本项目实测） | `value` + `sources` + `excerpt` + **`gaps[]`**（写明缺哪几项） |
| `not_found` | 查过没有 | `reason`（写明查了哪些资料） |
| `conflict` | 多来源互斥 | `candidates`（各值与来源）+ `reason` |
| `not_applicable` | 本项目不适用 | `reason`（依据条款或项目性质） |
| `blocked` | 依赖上游未完成 | `blocked_by`（上游块 id）+ `reason` |
| `partial` | 有部分依据 | 见上：`gaps[]` 必填 |

## 节级回执（可选）

有些节整节不适用（如涉海项目的用海条款），可为整节给一条回执，避免逐块悬空：

```yaml
sections:
  "4.3":
    resolution: not_applicable      # 仅支持 not_applicable / blocked
    reason: "本项目不涉及农用地转用、占补平衡与永久基本农田；相关条款不适用"
```

## 表块怎么给（rows）

表块在模板里是**一条记录**，但表体有多行。实例里在**该记录**下用 `rows` 承载，不另造块 id：

```yaml
S-7.1-4:
  resolution: conflict
  value: "投资估算存在三套互斥总额（23209.03 / 22652.79 / 16087.30 万元）"
  excerpt: "本项目总投资23209.03万元…本项目总投资22652.79万元…本项目总投资16087.30万元…"
  rows:
    - {工程或费用名称: 工程费用, 建筑工程费: 0, 安装工程费: 0, 设备购置费: 0, 其他费用: 0, 合计: 20491.64}
  candidates:                     # conflict 时列出互斥来源
    - {value: 23209.03, source: "7.1 正文 #337", note: "分项合计 23469.61，与总数差 260.58；预备费应 1118.22 实写 1105.19"}
    - {value: 22652.79, source: "7.1 推荐值 #337", note: "分项与 5% 预备费两项均校验通过"}
  reason: "三套总额互斥，需客户确认以哪套为准"
```

## standard 块怎么给

`mode=standard` 的块用 `standards` 字段（不要塞进 `value`）：

```yaml
S-6.2-1:
  resolution: filled
  value: "抗震设防按 8 度、0.20g 执行"
  standards:
    - {code: "GB 50011-2010", name: "建筑抗震设计规范", clause: "3.1.1", use: "设计基本地震加速度取值"}
```

## 非 filled 的 derive 块

`blocked` / `not_applicable` / `conflict` 的 derive 块**仍要给 `calc`**，但 `resolved: false`：
保留你确定的算式与 `params_used`（值可为 null），并写 `missing: [参数名]`。
这样下游知道"差哪几个数就能算"，也知道你打算怎么算。

## excerpt 的适用范围

`excerpt` 在 `filled` / `partial` / `conflict` 时必填（scalar 与纯数值块除外）；
`not_found` / `blocked` / `not_applicable` 只需 `reason`，不必造 excerpt。

## 关于 block_id

`blocks` 的 key 是**记录 id**（如 `S-4.1-5`），与模板一一对应、不多不少。
`block_id` 只表示归属（同一张表），**不是唯一键**；表体多行用该记录下的 `rows` 表达，**不要另造块 id**。

## forbid 的正确理解

`forbid` 约束的是**不得继承来源案例的数值与专有名称**，**不约束客户提供的新项目数据**。
客户给的值完全可以填进实例（`value`/`excerpt`），由写作阶段决定是否采用；
但要避免把案例项目的数字/机构名/地名当作新项目的数据。

## 硬规则

1. **块 id 必须与模板一一对应**，不多不少，不改写、不合并、不拆分。
2. `filled` 必须有 `sources`；**没有来源的结论一律不算 filled**。
3. `derive` 块必须 `calc.resolved: true`，且 `params_used` 覆盖模板 `calc.params` 里的每个参数。
4. **`excerpt` 是必填项，不是摘要**。要求：
   - **全**：覆盖该块的关键要素（数值、条件、结论、限定），不能只留一句结论；
   - **简**：1–5 句或 3–8 个要点，去冗余、去套话，不抄整段；
   - **可化用**：保留原文措辞与关键限定词（如"不得超过""按三类地区""以…为界"），供写作直接引用或泛化；
   - **不改写**：检索所得须是原始表述或原文摘译，不得自行归纳成自己的话。
   - 例外：`block_type=scalar`（名称/地点/编号这类单值）只需 `value`，不必 `excerpt`。
5. 形包指纹必须与模板一致；不一致说明版本错配，实例作废。
