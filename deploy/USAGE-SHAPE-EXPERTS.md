# WorkDSH Chat 模式使用流程

- 版本：2026-12-07
- 适用：政府投资类可研报告（教育/科研建筑）
- 当前形态：**4 个专家 + 1 个确定性融合工具**
  - 抽取专家
  - 写作专家团（主理人是团队内部角色，不是独立专家）
  - 审核专家
  - 形包制造专家
  - `shape_fusion.py`：融合工具，不是专家

---

## 0. 先准备项目文件夹

在桌面建客户项目信息：

```text
~/Desktop/可研-亮马J/
  00-形包/
  01-客户资料/
  02-fusion/
  03-contracts/
  04-正文/
  05-审核/
  06-交付/
```

把整套形包复制进去：

```bash
mkdir -p ~/Desktop/可研-亮马J/00-形包
cp ~/Desktop/形包-最新-2026-12-07/* ~/Desktop/可研-亮马J/00-形包/
```

`00-形包` 里应有：

```text
形包-抽取-最新.yaml
形包-写作-最新.yaml
形包-抽取-交集-最新.yaml
形包-写作-交集-最新.yaml
CANONICAL-OUTLINE-最新.yaml
layout_templates.yaml
layout_compiler.py
shape_fusion.py
reference_pack.py
reference-handoff.yaml
goal-contract.yaml
gap-request.yaml
gap-closure.yaml
```

> 抽取阶段只用 `形包-抽取-最新.yaml`；`layout_templates.yaml` 到融合/写作阶段才用。

---

## 1. 抽取专家对话

### 操作

1. 新开一个 WorkDSH 对话；
2. 选择/召唤：**政府类投资可研项目客户信息输入抽取专家**；
3. 附件添加：
   - `00-形包/形包-抽取-最新.yaml`
   - `01-客户资料/` 里的客户资料
4. 输入：

```text
你是抽取专家。项目根目录：
/Users/apple/Desktop/可研-亮马J

任务：
1. 按 00-形包/形包-抽取-最新.yaml 的槽位逐槽抽取 01-客户资料。
2. 每槽输出 value / unit / source / excerpt / status。
3. status 只能是 filled / partial / conflict / gap / na / blocked。
4. 客户项目事实不得用 web 代替；公开标准/政策/公开数据可以检索，但必须抓原文。
5. 缺口写清缺什么、责任方、补齐阶段；冲突列 candidates，不裁决。
6. 输出 02-fusion/fusion.json，并给我覆盖率与 blocking gap 清单。
7. 不写正文、不做 PASS/FAIL。
```

### 检查

- `02-fusion/fusion.json` 是否生成；
- 是否有“空白但没状态”的槽；
- blocking gap 有多少；
- 冲突是否两侧并列。

**这一步不要给**：写作形包、layout_templates、审核判据、历史报告。

---

## 2. 写作团主理人做融合

新开一个对话，选择/召唤：

**政府投资类可研报告写作专家团**。

> 写作团主理人是这个团队的主代理，不是独立专家。  
> 融合由主理人调用 `shape_fusion.py` 完成。

### 附件添加

- `02-fusion/fusion.json`
- `00-形包/形包-写作-最新.yaml`
- `00-形包/形包-抽取-最新.yaml`
- `00-形包/CANONICAL-OUTLINE-最新.yaml`
- `00-形包/layout_templates.yaml`
- `00-形包/shape_fusion.py`（如果 chat 不能执行本地脚本）

### 输入

```text
你是写作团主理人。先不要写正文，先做融合。

请执行：
python3 "$HOME/.agents/skills/writing-core/shape/shape_fusion.py" build \
  --fusion /Users/apple/Desktop/可研-亮马J/02-fusion/fusion.json \
  --shape /Users/apple/Desktop/可研-亮马J/00-形包/形包-写作-最新.yaml \
  --extract-shape /Users/apple/Desktop/可研-亮马J/00-形包/形包-抽取-最新.yaml \
  --canonical /Users/apple/Desktop/可研-亮马J/00-形包/CANONICAL-OUTLINE-最新.yaml \
  --layout /Users/apple/Desktop/可研-亮马J/00-形包/layout_templates.yaml \
  --out /Users/apple/Desktop/可研-亮马J/03-contracts

然后把 03-contracts/index.json 的摘要发我：
- ready=true 的节
- ready=false 的节
- 每个 blocked 节缺什么
```

### 如果 chat 不能执行 bash

在本机终端运行同一段命令，然后把 `03-contracts/` 附给写作团。

### 检查

- `03-contracts/index.json` 是否生成；
- `ready=true` 才能进入写作；
- `ready=false` 的节，把 blocking gaps 发回抽取专家补齐，不要硬写。

---

## 3. 可选：参考历史报告

### 客户没选

告诉写作团：

```text
本次不使用历史报告，只用 Section Contract + 融合事实写作。
```

### 客户选了

优先使用 `reference_index_address`（向量库 + 章节索引 + 子章节索引）：
写作团先按节标题/canonical_section 查章节，再在选中章节内按子章节标题查片段。

如果只有单份报告包，也可以用 `reference_report_address`：

```text
reference_index_address：
http://127.0.0.1:PORT/reference

或单报告包地址：
/Users/apple/Desktop/可研-亮马J/07-参考报告

只按 canonical_section 读取 2–3 段参考；
只借文体、段落节奏、结构；
不借数字、专名、案例结论、证据；
参考报告不能改变标题、编号、字段、顺序、单位。
```

参考报告不是证据，不能替代 P-id/源包/计算。

---

## 4. 写作团写正文

仍在写作团对话里：

```text
按 03-contracts 里的 Section Contract 写作。

先写 5.2.1、5.2.2、5.2.3 三节，一节一节来。
每节：
1. 按 contract 的 layout 写；
2. 数字/事实绑融合结果里的来源或计算；
3. 冲突/缺口/限制/证据引用进 _annotations，不写在正文；
4. 缺信息发 gap request，不要自己编、不要用参考报告事实；
5. 写完给我：正文路径、批注路径、blocking gap、自查结果。

输出到：
/Users/apple/Desktop/可研-亮马J/04-正文/
```

### 缺信息时

要求写作团输出标准 gap request：

```text
gap_id / section / slot_id / need / why / source_class / blocking / attempted
```

把它发到抽取专家对话，补齐后回写作团继续。

---

## 5. 审核专家对话

新开一个对话，选择/召唤：

**政府投资类可研报告审核专家**。

### 附件添加

- 客户资料；
- `04-正文/5.2.1.md`、`5.2.2.md`、`5.2.3.md`；
- `04-正文/_annotations` 对应批注；
- `03-contracts/5.2.1.json` 等；
- 可选参考报告包。

### 输入

```text
按 R1–R10 + P1–P7 审核 5.2.1–5.2.3。
你只判不改：
- R8 形包/布局合规
- R9 正文/批注分离
- R10 参考报告不越界
- P7 参考使用合规
输出 PASS/FAIL/cannot_audit + blockers + findings。
```

### 如果 FAIL

把 findings 发回写作团：

```text
按审核 findings 做局部返修，只改命中 claim/段落；
修完重跑机检和复审。
```

---

## 6. 交付

让写作团或发布者导出：

```text
把 ready 且审核 PASS 的节导出 docx：
正文干净、Word 批注、TOC/PAGE 域；
blocked 节单独列卡点，不混入成品。
输出到：
/Users/apple/Desktop/可研-亮马J/06-交付/
```

也可以直接跑：

```bash
python3 "$HOME/.agents/skills/writing-core/scripts/docx_export.py" \
  --body 04-正文/5.2.1.md \
  --annotations 04-正文/_annotations/5.2.1.json \
  --out 06-交付/5.2.1.docx
```

---

## 7. 文件 × 步骤 × 给谁

| 文件 | 步骤 | 给谁 | 用途 |
|---|---|---|---|
| `形包-抽取-最新.yaml` | 1 | 抽取专家 | 槽位任务清单 |
| `形包-写作-最新.yaml` | 2、4 | 主理人、写手 | 章节/条款/规则/布局 |
| `CANONICAL-OUTLINE-最新.yaml` | 2、3 | 主理人、参考库索引器 | 节号/别名/映射 |
| `layout_templates.yaml` | 2、4 | 主理人、写手 | 布局模板 |
| `shape_fusion.py` | 2 | 主理人 | 生成 Section Contract |
| `fusion.json` | 2 | 主理人 | 填槽结果 |
| `Section Contract` | 4–6 | 写手、QA、审核 | 本节写什么/怎么排 |
| `reference-handoff.yaml` | 3 | 主理人、写作团 | 参考报告地址契约 |
| `reference_pack.py` | 3、4 | 写作团 | 按 section 读参考包 |
| `reference_guard.py` | 4–6 | 写手、QA、审核 | 参考泄漏/复制检查 |
| `goal-contract.yaml` | 0、1、4、6 | 三角色 | Goal/State/Actions/Evidence/Stop |
| `gap-request.yaml` | 4 | 写手、抽取专家 | 结构化缺口请求 |
| `gap-closure.yaml` | 1、4 | 抽取专家、写手 | 缺口闭合/web 规则 |
| `_annotations/<节>.json` | 4–6 | QA、审核、发布 | Word 批注源 |
| `teams/write/<节>.md` | 4–6 | QA、审核、发布 | 干净正文 |
| `docx` | 6 | 客户 | 交付版 |

---

## 8. 三个不要

1. **不要把 `形包-抽取` 给写作团**；写作团只用 `形包-写作` + Section Contract。
2. **不要把 `fusion.json` 直接当合同给写手**；先让主理人跑 `shape_fusion.py` 生成 contracts。
3. **不要让写手用参考报告补事实**；参考只借文体，不借数字、专名、结论。

---

## 9. 最短路径

```text
新对话 1：抽取专家
  形包-抽取 + 客户资料 → fusion.json

新对话 2：写作团
  fusion.json + 形包-写作 + canonical + layout
  → shape_fusion.py → contracts
  → 可选参考报告
  → 写正文 + 批注
  → 缺信息 → gap request → 抽取专家

新对话 3：审核专家
  正文 + contracts + 客户资料 + 可选参考
  → PASS/FAIL

写作团 → docx / 交付
```
