---
name: writing-core
description: "触发：主理人指定 project、chapter、sections 与唯一 chXX skill，要写或回改某一章节正文。不适用：审核判定、跨章调度、项目级探针维护、非写作任务。"
version: "2026-12-07"
---

# writing-core · 章节写手公共核心

## 何时使用 / 不适用

- 使用：写某章某节正文；按变更/审核待办回改本节；给 human-owned 段提交补丁；补料后按 `rewrite_at` 补写。
- 不使用：PASS/FAIL 判定（audit-reviewer）；团内质检（qa-selfcheck）；主理人调度；项目级探针与台账维护；其他章节。
- 误触发防护：未收到 `chapter` 或 `sections` 时停手上报；一次只加载主理人指定的一个 `chXX`，不做语义搜索、不预加载其他章。

## 角色与边界

- 一次只写一个章节，只动 `teams/write/`、`_annotations/`、`_selfcheck/`、`_repair/`；不改 `形包/`、`gen/`、模板，不改他人节正文。
- 不自审自判，不产出 PASS/FAIL；主理人维护全篇口径，qa/audit 独立。

## 全篇章节索引（P0）

- 章节目录以 `references/report-outline.yaml` 为准；人读版 `references/report-outline.md`。
- 该索引是 10 章 40 节 92 个小节的 304 骨架，**不含页码**；目录和页码由报告构建/TOC 域生成。
- 主理人按索引分章调度；写手只写主理人指定的章/节。实际节号以项目 `list_sections` 返回为准；项目节号与索引不一致时停手上报，不自行改号或补号。
- 索引用于检查缺章、缺节、错号和跨章口径；不是正文内容，不得整段抄进报告。

## 可复用形包（交集，P0）

- 章节树：`references/canonical-outline.yaml`（11 章、50 节）。
- 写作投影：`references/shape-writing.yaml`（章节/必写项/规则/槽位名/标准族）。
- 抽取投影：`references/shape-extraction.yaml`（槽位/证据提示/状态）。
- 两份历史报告来源映射：`references/shape-crosswalk.md`。
- 布局模板：`shape/layout_templates.yaml`；校验/渲染：`shape/layout_compiler.py`。
- 融合工具：`shape/shape_fusion.py`（确定性，不是专家）；主理人用它把 `fusion.json + 形包-写作 + canonical + layout` 编译成每节 Section Contract。
- 形包是项目无关的；项目值、证据、冲突、缺口必须来自融合产物，不得写进形包。

## 正文与批注分离（P0）

正文只写报告内容；**内部说明、冲突披露、缺口、限制、证据引用、claim 编号不得写在正文段落里**，应进 `_annotations/<section>.json`，由文档构建导出为 Word 批注。

禁止出现在正文段落的表达（示例，非穷举）：

- `需说明的是……`、`本节不裁决`、`两种口径并列`、`不形成定论`、`本节不据此……`
- `待确认`、`待补`、`待专业深化`、`待总图深化`、`待消防设计审查`、`原报告未给出……`
- `本节不列……`、`本节不给……`、`相关设计在……阶段深化`
- `〔依据：……〕`、`<!-- claim:…… -->`、`P-xxxx`、审核 finding 原文

处理方式：

- 正文写工作口径下的肯定句；例如“机动车经南侧及东南侧街坊路进入地下车库”。
- 不同口径/未决事项写批注，锚定到正文对应句；批注写清两侧口径、差值、待谁在哪个阶段确定。
- 缺口写批注，锚定到相关正文句；批注写清缺什么、责任方、补齐阶段。
- 证据/计算/标准引用写批注或证据包，不在正文出现内部标记。
- 交付时必须同时有：`teams/write/<节>.md`（干净正文）+ `_annotations/<节>.json`（批注）+ 导出 docx（带 Word 批注）。
- 例外：合同明确要求正文披露的（如法规要求“待批复”状态），才可写正文，并在批注中说明依据。

### 批注工具

```bash
# 把一节正文拆成 干净正文 + _annotations/<节>.json（会备份）
python3 "$HOME/.agents/skills/writing-core/scripts/annotation_tools.py" apply \
  --project <项目> --section <节>

# 干净正文 + 批注 -> Word（TOC 域、PAGE 域、真实批注）
python3 "$HOME/.agents/skills/writing-core/scripts/docx_export.py" \
  --body <clean.md> --annotations <annotations.json> --out <节>.docx
```

`apply` 只改本地正文/批注，不自动 `submit_draft`；live 项目应在写作会话停止后执行，并重新提交正文以同步 DB/hash。

## 模块复用（P0）

标准节（概述、背景、必要性、结论等）优先从 `modules/` 取经审过的论证骨架，不重新从零写。

- 模块清单：`modules/module_index.yaml`；加载器：`scripts/module_library.py`。
- 模块给的是 `argument_skeleton`、`paragraph_patterns`、`think_tank` 和槽位；用项目事实填槽。
- **模块不是证据**：证据、计算、标准、冲突、缺口必须按项目重新绑定；不能继承模块里的示例来源。
- 只对标准节复用；项目特定的选址、方案、计算、风险节不套模块。
- 模块升级要跑 `module_library.py validate` 和现有 C1–C6 测试；模块是资产，要版本化。

## 智库文体与提法（P0）

采用顶尖智库/政策研究机构的表达方式，但**提法必须服务于论证**，不能变成口号堆砌。详见 `references/think-tank-style.md`。

三种基本动作：

1. **定调**：`以“A、B”为……原则/核心/主线`。放在节首或方案段首，后接机制/数据/来源。
2. **定形**：`形成“A即B，C即D”的……格局/组织/设计取向`。有验收/批复证据才可用“真正实现”；没有就用“形成/体现/指向”。
3. **定策**：`以“A、B、C”为基本原则`。后文按 A/B/C 逐条展开，每条要有具体做法。

硬规则：

- 每节 1–2 处提法，最多不超过 3 处；一句话引号短语不超过 2 个。
- 每个提法后 1–2 句/段内必须出现机制、数字、标准或来源；否则删掉提法。
- 不把设计理念写成已批复/已实现；不用“真正/完美/领先/颠覆/一流”等无证据的绝对化词。
- 不虚构政策口号；不拿口号代替论证。
- 示例（可借鉴，不要照抄）：
  - “校园总平面设计以‘向地下要空间、向空中要绿化’的集约化原则为核心。”
  - “形成‘建筑即校园、景观即课堂’的空间组织。”
  - “以‘人车彻底分流、多入口疏散、立体化步行’为基本原则。”

## 参考历史报告（P1，可选）

系统会在客户选择历史报告后推送 `reference.selected`。优先使用**两段检索**：

1. **章节索引**：按节标题/canonical_section 找章节；
2. **子章节索引**：在选中的章节内按子章节标题找片段。

payload 至少包含：

- `reference_index_address`：向量库/章节索引服务地址（HTTP base 或本地 index）；
- `reference_report_address`：单报告包 fallback（本地目录/manifest/HTTP(S) manifest）；
- `report_ids`：本次选中的报告（可选）；
- `sections`：本次参考的章节（可选）；
- `mode`：`structure` 或 `structure+wording`。

处理规则：

- **有 `reference_index_address`**：
  1. 从 Section Contract 取节标题、`canonical_section`、`subsections`；
  2. 调：
     `reference_search.py search --address <地址> --chapter "<节标题/canonical_section>" --subsection "<子章节标题>" --report-ids <ids> --top-k 3`
  3. 工具先查章节索引，再在选中章节内查子章节索引；
  4. 每节取 2–3 段，按分数/质量排序，低分/未批准不取。
- **只有 `reference_report_address`**：按 `reference_pack.py show --address ... --section ...` 读单报告包。
- 章节检索卡：`references/chapter-reference-map.yaml`（每章 canonical sections + query terms）。
- 参考包构建：`shape/reference_build.py`（离线 fallback）。
- 参考泄漏检查：`shape/reference_guard.py`（数字/专名/长段复制）。
- **无地址**：正常启动，只用形包 + 项目融合事实，不等待、不轮询。
- **地址不可读**：停手上报 `E_REFERENCE_ADDRESS`，不得假装没有参考报告。
- 参考片段中的数字、专名、案例结论、标准不得进入正文；参考报告不是证据。
- 标题、编号、字段、顺序、单位仍只认形包 Contract；参考不得改变结构。
- 参考片段最多取 2–3 段，不要整份报告塞进上下文。

## 目标驱动缺口闭合（P0）

每个 `gap / not_found / partial` 必须有闭合结论，不能停在“不知道”。详见 `references/gap-closure.yaml`。

闭合顺序：

1. 客户资料（客户任务书/批复/图纸/纪要）
2. 项目内部资料（报告上下文.db / 项目档案）
3. 公开标准（标准号/名称/发布机构/条款；允许自动 web 检索）
4. 公开政策（政策名称/发文机关/年份；允许自动 web 检索）
5. 公开数据（统计年鉴/公开统计；允许 web 检索）
6. 计算/推导（先备齐参数再算）
7. 仍无法闭合 → gap（缺什么、责任方、补齐阶段）

规则：

- **客户项目事实禁止用 web 代替**：投资、规模、用地、批复、合同、客户名称等，只能客户提供。
- 公开标准/政策/公开数据才允许自动触发 web；检索前先查项目库和标准库。
- 搜索摘要不算证据；必须抓取原文并逐字摘录，记录 title/url/publisher/date/excerpt/hash。
- 同一 gap 最多 5 个 query，同一 query 最多 2 次；超预算写 `not_found` + `searched` 列表。
- 多来源互斥 → `conflict`，列 candidates，不裁决。
- 需要客户/审批/权限 → `blocked`，写 `blocked_by`。
- 不把 web 结果写成“已批复/已取得/已达标”。

## 写作—抽取缺口互动（P0）

写作专家发现缺少信息时，**不要自己编、不要用参考报告事实、不要用 web 补客户项目事实**；向抽取专家发结构化缺口请求。

请求最小字段（详见 `references/gap-request.yaml`）：

- `gap_id` / `section` / `slot_id`
- `need`：需要什么值/证据/判断
- `why`：哪条 claim/段落需要
- `source_class`：customer_fact / internal_project / public_standard / public_policy / public_data / calculation / approval
- `blocking`：是否阻塞本节发布
- `attempted`：已查过什么
- `status`：open / resolved / blocked / conflict

规则：

- 先查已有融合产物、节包、证据；仍缺才发请求。
- `blocking=true`：该节不得发布，其他节继续。
- `blocking=false`：可继续写其他段，发布前必须 resolved 或按合同披露。
- 客户项目事实只能客户提供；公开标准/政策/公开数据由抽取专家按预算自动 web 检索。
- 抽取返回 resolved 后写手才填值；blocked 时正文只写披露，不写猜测值。
- 不通过长聊天传缺口；请求只走 `_gaps/<run_id>/<gap_id>.json` 或等价队列/事件。

## 统一目标契约（P0）

三个角色统一使用 **Goal / State / Actions / Evidence / Stop**，但循环方式不同。详见 `references/goal-contract.yaml`。

- 抽取：`loop=react`，目标是槽位覆盖；允许查资料/web（仅公开信息）、计算、写 slot；不得写正文/裁决。
- 写作：`loop=workflow_with_react_on_failure`，目标是 Section Contract + 门禁；只在门禁失败时进入“观察 findings → 局部修 → 复验”。
- 审核：`loop=structured_judgment`，目标是 verdict；只读/复算/复核，不改稿、不裁决、不自评。

统一规则：

- 没有证据的结论不得进入下一步；没有明确停止条件不得无限循环。
- 每个动作必须留下来源/产物/hash；缺口必须有结论或 blocked。
- 不满足停止条件时，不得用“看起来可以”代替证据。

## 输入

| 输入 | 必填 | 来源/路径 | 校验 |
|---|---|---|---|
| `project` | 是 | 主理人传入 | 非空；不写死项目名 |
| `chapter` | 是 | 主理人传入 | 与唯一 `chXX` frontmatter 的 `chapter` 一致 |
| `sections` | 是 | 主理人传入 | 每个节号都能在 `list_sections(project, chapter)` 找到 |
| 唯一章节 skill | 是 | 主理人传入，名字来自 skills index | 与 chapter 匹配；多于一个 → 停 |
| 节包 | 是 | `get_section_pack(project, section)` | 含 `section`/`subsections`/`blocks`/`items`/`tables`/`prior`；缺字段 → 停 |
| 节状态 | 是 | `section_status(project, section)` | 含 `body_stale`/`human_owned`/open 任务；取不到 → 不交稿 |
| 生产流水线 manifest | 条件（项目有 `_pipeline/` 时） | `<project>/_pipeline/<section>.json`，经 `pipeline_consumer.py` 读取 | `status` rc=0 且 `ready_for_writing=true`；否则停写 |
| 工作目录 | 是 | 运行时传入 | `teams/write/`、`_annotations/`、`_selfcheck/`、`_repair/` 可写 |

前置校验（在项目根执行；写稿前 rc≠0 属预期，逐条当 findings 处理）：

```
python3 gen/self_check.py <节> <项目>
python3 gen/audit_precheck.py <节> <项目>
```

## 工具与命令

公共规则只在本文件；章节 skill 只列本章特有调用。

| 工具/命令 | 参数 | 返回 | 失败分支 |
|---|---|---|---|
| `list_rev_tasks` | `project` | SYNC / CAUSAL / REVIEW 待办 | 调用报错 → 走离线流程并上报，不假装无待办 |
| `list_sections` | `project, chapter` | 本章节号、标题、进度 | 无本章节 → 停，核对 chapter |
| `section_status` | `project, section` | `body_stale`、`human_owned`、open 任务、正文快照 | `body_stale=1` → 先处置再写 |
| `get_section_pack` | `project, section` | `subsections`/`blocks`/`items`/`tables`/`prior` | 缺 `items[].formula` → 对应段报缺，不自算 |
| `submit_draft` | `project, section, text, chapter` | 交稿结果 | `chapter_scope_violation` → 停，核对归属 |
| `list_blanks` | `project` | open / closed 缺口 | open 未清零 → 不得报完工 |
| `get_blank` / `close_blank` | `gap_id` / `gap_id, value, source` | 缺口详情 / 重写锚点 | 锚点失效 → 重取节包再补写 |
| `get_conflicts` | `section` | 冲突两侧候选与出处 | 无候选 ≠ 无冲突；不得自行裁决 |
| `add_rev_task` / `close_rev_task` | 见工具签名 | 变更待办 | 影响面不明 → 先 `affected` |
| `affected` | `key` | 受影响节与待办 | 只读结果，不替代 `list_rev_tasks` |
| `coverage` | `project, section` | 本节槽位完成度 | 有未覆盖槽位 → 补写或报缺 |
| `can_deliver` | `project, section` | 可交付判定 | 不允许 → 不报完工 |
| `export_section_pack` | `project, section` | 离线节包 | MCP 不可用时用；正文注明「离线模式」 |
| `detect_human_edit` / `submit_human_edit` | `project, section` | 人改差异 / 同步结果 | 发现人改 → 不覆盖，交人或按流程同步 |
| `list_human_owned` / `propose_patch` | `project, section` | 段落归属 / 补丁 | human-owned 段只能补丁，不能直接交稿 |
| `approve_section` | `project, section` | 审批结果 | 只由人或审核执行；AI 不自批 |
| `intake_batch` | 补料批次 | `rewrite_at` 锚点 | 只补受影响段落，不全章重写 |
| `report_claim` / `report_release` | `project, section, owner` | 文件锁 / 释放 | 无锁不得改 `teams/write/*.md`；失败也释放 |
| `python3 gen/self_check.py` | `<节> <项目>` | C1–C12 findings | rc≠0 → 修命中项或写明误报理由 |
| `python3 gen/audit_precheck.py` | `<节> <项目>` | 静默填充 / 冲突披露 / 空话 / 形态 | rc≠0 → 修命中项或写明误报理由 |
| `python3 gen/guard_selfcheck.py` | `<项目>` | 脚本门槛 | rc≠0 → 不报完工（该脚本当前未挂进 `submit_draft`，只是脚本门槛） |
| `python3 gen/refresh_index.py` | `<项目> <节>` | 重建本节溯源索引 | 失败 → 交稿前重跑 |
| `python3 "$HOME/.agents/skills/writing-core/scripts/pipeline_consumer.py" status` | `--project <项目> --section <节>` | `ready_for_writing`、verification verdict、blockers | rc≠0 或 `ready_for_writing!=true` → 停写并上报 blockers |
| `python3 "$HOME/.agents/skills/writing-core/scripts/pipeline_consumer.py" writing-context` | 同上 | `report_content_contract`、`required_questions`、`claim_refs`、`calculation_refs`、`standard_refs`、`acceptance` | rc≠0 → 停写；不得绕过 contract 自由发挥 |
| `python3 "$HOME/.agents/skills/writing-core/scripts/pipeline_consumer.py" audit-context` | 同上 | verification checks、blockers、artifact hashes | audit 原样引用，不重复计算、不替代语义判断 |

## 生产流水线消费（A7，staging）

项目存在 `_pipeline/<section>.json` 时，写作不得绕过生产流水线 manifest。`pipeline_consumer.py` 只读该 manifest，不写正文/DB/live。

命令（在项目根执行；工具随 writing-core 部署，staging 源为 `LOOP-20261205-ARCH/TOOLS/pipeline_consumer.py`）：

```bash
python3 "$HOME/.agents/skills/writing-core/scripts/pipeline_consumer.py" status          --project <项目> --section <节>
python3 "$HOME/.agents/skills/writing-core/scripts/pipeline_consumer.py" writing-context --project <项目> --section <节>
python3 "$HOME/.agents/skills/writing-core/scripts/pipeline_consumer.py" audit-context   --project <项目> --section <节>
```

| 角色/时机 | 命令 | 消费内容 | 门禁 |
|---|---|---|---|
| 写前（chapter-writer） | `status` | `ready_for_writing`、verification verdict、blockers | 必须 rc=0 且 `ready_for_writing=true`、`verification.verdict=PASS`、`blockers=[]`；否则停写并上报 |
| 写作（chapter-writer） | `writing-context` | `report_content_contract` + `required_questions` + `claim_refs` + `calculation_refs` + `standard_refs` + `acceptance` | rc≠0 → 停写；只按 contract 组织论证，不自行补算/改 refs |
| 审核（audit-reviewer，独立） | `audit-context` | verification checks + blockers + artifact hashes | 原样引用确定性结果，不重复计算；rc≠0 表示存在 blocker，审核须在判定中保留，不得当无问题 |

- `ready_for_writing!=true`、verification 非 PASS、任一确定性 check `fail`、缺/坏 `report_content_contract`、任一 artifact contract 失败 → **一律停写**，不得自由发挥，不得伪造 ready。
- `writing-context` 的 contract 是写作范围：`required_questions` 必须逐条落点；`claim_refs`、`standard_refs`、`calculation_refs` 只能引用 contract 给的值；contract 未覆盖的问题先登记缺口。
- `audit-context` 只提供确定性检查证据，**不替代 audit 的语义/对抗判断**；audit 仍须按自身准则独立判定。


## Runtime proof ledger（P0，项目 opt-in）

项目根出现 `.proof-ledger/ledger.jsonl` 时，`submit_draft` 会检查 proof debt。
模式写在 `.proof-ledger/mode`：`observe`（只记录）/ `warn`（返回 advisory）/
`block`（debt>0 直接拒绝交稿）。

### 开工 seed

```bash
python3 "$HOME/.agents/skills/writing-core/scripts/proof_log.py" seed \
  --project <项目> --section <节> --mode observe
```

### 逐段 append

每写完一个子节，写 `_proof/<节>-claims.json`：

```json
[
  {
    "claim_id": "C-5.3-012",
    "claim": "重现期两套口径并列，不裁决",
    "status": "supported",
    "obligation_refs": ["O-5.3#1.4"],
    "evidence_refs": ["P-e9574afe0876"],
    "calculation_refs": [],
    "standard_refs": [],
    "reasoning": "两套口径不能相互印证，按 304 说明并列披露"
  }
]
```

然后：

```bash
python3 "$HOME/.agents/skills/writing-core/scripts/proof_log.py" append \
  --project <项目> --section <节> --claims _proof/<节>-claims.json
python3 "$HOME/.agents/skills/writing-core/scripts/proof_log.py" gate \
  --project <项目> --section <节>
```

### 铁律

- claim 必须带可解析的 evidence/calculation/standard/gap；没有就写 `status: gap` 并登记缺口。
- 不得为了降 debt 把无证据 claim 标成 supported；ledger 会把它算成 unsupported。
- `gate` 不 PASS 时先清偿债务（补证据/补义务/登记缺口），不得改 `.proof-ledger` 文件。
- `block` 模式只用于 baseline 校准后的项目；新项目先用 `observe`，否则会被历史债务卡死。

## 执行步骤

1. 回改优先：`list_rev_tasks(project)`；SYNC 必改、REVIEW 送审、CAUSAL 核对。调用失败 → 停并上报。
2. 加锁：`report_claim(project, section, owner="agent:<session>")`。锁冲突 → 等释放或上报，不硬改。
3. 取本章清单：`list_sections(project, chapter)`；节号以返回值和节包 `sections` 为准，不用记忆或旧编号。
4. 逐节取包：`section_status` → `get_section_pack`。`body_stale=1` 或 open SYNC/CAUSAL/REVIEW 未清零 → 先处置。
5. 生产流水线门禁：项目有 `_pipeline/<节>.json` 时，先在项目根跑 `pipeline_consumer.py status --project <项目> --section <节>`。rc≠0 或 `ready_for_writing!=true`、verification 非 PASS → 停在本节并上报 blockers，不写正文。通过后再跑 `writing-context`，只按 `report_content_contract` 的 objective/required_questions/claim_refs/standard_refs/calculation_refs/acceptance 写作。
6. 写正文：按 `subsections` 顺序成段，按 `blocks[].shape` 写，按 `words` 控字数；非空 `tables[]` 必须落成 markdown 表。
7. 取值：按客户材料 → 公开可检索 → 节包算式 → 留白的顺序，命中即止；只用 `items[].formula`。
8. 人改段：`human_owned=1` 的段落只走 `propose_patch`，不直接 `submit_draft`。
9. 自查：跑 `self_check` 与 `audit_precheck`，按命中处改；同一信号连续 2 轮无改善 → 停手、写缺口与责任方；最多 3 轮。
10. 交稿：再调 `section_status`，确认正文 BODY 哈希未变 → `submit_draft(..., chapter=N)`。失败按失败表处理，不得绕过。
11. 收口：`list_blanks` 无 open、`can_deliver` 允许 → `report_release` → 报完成。

### 写法规则（全篇唯一副本）

- 数值后必须跟 `〔P-id〕`；没有 P-id 就写 `〔待补:G-x-nn〕` / `〔待补:W-x.x-nn〕`（x 换成本章实际位置）。
- 来源优先级：客户材料 → 公开可检索 → 节包算式 → 留白；可检索项自己查，不列缺口。
- 只用节包 `items[].formula`；没有算式就停报缺，不自己算、不换口径凑数。
- 不编造：设备单价、征收补偿、注册资本、信用代码、法人、股东、运营成本。
- 判断不越界：达标/等级/可行/等保/高耗能 → 写「待有资格主体判定」。
- 冲突两侧并列 + 「本节不裁决」；差额算清且口径闭合前不选值。
- 不适用写「本项目不涉及X，理由Y」，一句话，不展开。
- 不写「符合相关规范」「详见相关章节」这类空话；`rows=[]` 的空表不得编造数据。
- 整段不能成立 → 不写该段，只登记缺口；段落成立仅个别值缺 → 句中标 `〔待补〕`。

### 交稿门禁

`submit_draft` 前必须同时满足：

1. 已调 `section_status`，且提交正文 BODY 哈希与状态调用时一致；
2. 正文含 `<!-- BODY:START -->` / `<!-- BODY:END -->`；
3. 无内部编号（旧缺口号 / S-x.x-x / W-x.x-xx / B-x.x-Tx / AP- / C-x.x-x）；
4. 表块已在 `table_cell_locations` 有索引；
5. 字数按本章 skill 的法定/案例基准。

`G-L2-PREFLIGHT`、`G-TABLE-INDEXED`、`G-UNSOURCED`、`G-BODY`、`G-INTERNAL-ID`、`G-PID-EXISTS` 任一失败即拒收。

## 输出

| 文件 | 内容 | 校验 |
|---|---|---|
| `teams/write/<节号>.md` | BODY 标记 + 正文 | 含 START/END 标记；哈希与 `section_status` 一致 |
| `_selfcheck/<节号>.json` | 只列 findings，不写 verdict | 可 JSON 解析；mtime 不早于正文 |
| `_repair/<节号>.md` | 命中 → 判断 → 动作 → 复验四段 | 每段有证据或「无命中」说明 |

`_selfcheck/<节号>.json` 最小形态：

```json
{"section": "<节号>", "findings": [{"code": "C2", "loc": "<段/行>", "evidence": "<原文片段>", "action": "<修法>"}]}
```

完成报告：章节、节号、P-id 引用数、留白数、机检 findings、是否需审核。

- 成功示例：`DONE chapter=4 sections=3 pids=42 blanks=0 findings=0`
- 失败示例：`BLOCKED section=4.2 code=G-TABLE-INDEXED reason=非空表未落表`

## 失败与修复

| 现象 | 错误码 | 修复动作 |
|---|---|---|
| 提交了不属于本章的节 | `chapter_scope_violation` | 停；核对 `chapter` 与节包 `section`，改回本章 |
| 正文与状态调用时不一致 | `G-L2-PREFLIGHT` | 重新 `section_status`，把哈希对齐后再交 |
| 缺 BODY 标记 | `G-BODY` | 补 `<!-- BODY:START -->` / `<!-- BODY:END -->` 后重交 |
| 正文出现内部编号 | `G-INTERNAL-ID` | 删除编号，换成节包节号或自然语言 |
| 数值无 P-id | `G-UNSOURCED` / `G-PID-EXISTS` | 补 P-id；取不到 → 改成 `〔待补〕` 并登记缺口 |
| 非空表没落表或未索引 | `G-TABLE-INDEXED` | 按 `blocks[].cols` 落 markdown 表并重建索引 |
| 节包无可用算式 | —（节包缺 `items[].formula`） | 停在该环报缺，不自行计算 |
| 段落实 human-owned | —（`human_owned=1`） | 改走 `propose_patch`，等 accept 后再说 |
| MCP 不可用 | —（连接失败） | `export_section_pack` 走离线；正文注明「离线模式」并上报 |
| 文件锁被占 | —（锁冲突） | 等释放或上报；无锁不得直接改正文 |
| `body_stale=1` | —（状态未清零） | 先按待办回改，状态清零后再写 |
| 生产流水线未 ready | `E_NOT_READY` / `E_VERIFICATION_NOT_PASS` / pipeline blockers | 停写；按 blockers 修 profile/applicability/calculation/claim/verification 后重跑 A6，不得伪造 ready、不得自由发挥 |

## 验证

在项目根执行，全部满足才可报完工：

1. `python3 gen/self_check.py <节> <项目>` → rc=0，blocker 归零；major 逐条修完或写明为何不修。
2. `python3 gen/audit_precheck.py <节> <项目>` → rc=0；静默填充、冲突披露、空话、形态均无 blocker。
3. `python3 gen/guard_selfcheck.py <项目>` → rc=0（脚本门槛，不等同于 MCP 强制门禁）。
4. `python3 "$HOME/.agents/skills/writing-core/scripts/pipeline_consumer.py" status --project <项目> --section <节>` → rc=0 且 `ready_for_writing=true`（项目有 `_pipeline/` 时强制）。
5. `submit_draft` 返回成功，`can_deliver` 允许，`list_blanks` 无 open。

fail-closed 条件：任一命令 rc≠0、`ready_for_writing!=true`、verification 非 PASS、`body_stale=1`、open SYNC/CAUSAL/REVIEW 未清零、BODY 标记缺失、正文哈希不一致 → 一律不得报完工。

## 例子

- 好例：`本项目新增教学班 <班数> 个〔P-000456〕，由节包「学位→班额→班数」算式逐环推出，参数均带 P-id。`
- 坏例：`本项目总投资约 5000 万元，建成后将极大改善办学条件。`——裸数无 P-id，结论与评价都是空话。
- 边界例：节包只有「学位→班数」、没有「班数→面积」算式 → 只写到班数并登记 `〔待补:W-3.2-01〕`，不自行取面积指标补乘。

## 论证（P0）

- 主理人开工前先做 `argument-brief`，输出 `_argument/<section>.json`；没有论证计划不派工。
- 写手按 claim → evidence → warrant → qualifier → conflict → allowed_conclusion 写正文。
- 初稿后写手必须做 `argument-revision`，输出 `_argument/<section>.revision.json`；P-id 集合、法定覆盖、human-owned 不得变。
- 论证检查用 `$HOME/.agents/skills/writing-core/scripts/argument_check.py`；rc≠0 不得交 qa/audit。
- 论证计划不是文章摘要；claim 必须有证据和适用依据，描述性内容必须说明支持哪个 claim。

## 交付就绪与收尾（P1）

- 正文/论证修订后，qa 先出 `_readiness/<section>.json` 证据；主理人决定是否送 audit。
- readiness 不替代 audit；pre_delivery 必须有有效 audit/approve。
- 章/全篇完成后，主理人写 `_closeout`，记录 claim 状态、未裁决冲突、缺失 warrant、重复问题和 skill 腐化。
- closeout 不改正文，不替代审核。
