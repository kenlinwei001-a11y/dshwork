---
name: standard-regulation-extraction
description: "触发：把 GB/GB-T/建标/JGJ/DGJ 等标准、条例办法类法规、通知意见大纲类政策、发布公告转成跨项目复用的条款库；判型、选抽取器、评估抽取率、多源合并、入库校验。不适用：项目内稿件七道工序（走 knowledge-processing）、报告合规裁决、改写稿件、自我批准发布。"
version: "2.0.0"
---

# 标准 / 法规 / 政策抽取（规范性文件 → 公共标准库）

外部规范性文件是所有项目的设计依据，必须抽成跨项目复用的公共库，而不是塞进每个项目目录里重抽。

实测教训：某项目把 20 份外部文档放在项目内，900 段只抽出 22 条条款（2.4%），后续被迫在每个项目重抽，同一标准的 5 个来源各建一套重复节点。

## 目的与边界

- **产物**：跨项目公共条款库（标准号、条款号、原文、强制等级、来源、版本状态、标签）。
- **对报告与项目图谱只读**：不写 `teams/write/<sec>.md`，不改项目图谱，不改客户输入。
- **不裁决**：只给条款原文、效力等级与溯源状态，不判某个设计是否合规；合规判定由审核/设计方做。
- **不自我批准**：`validate_library` 全绿只是入库前置条件，不等于发布批准；发布须独立复核签字。
- **分工**：本 skill 管外部规范性文件 → 条款库；`knowledge-processing` 管项目内稿件七道工序。详见 `references/与其他skill的分工.md`。

## 何时使用 / 不适用

**用在这里**

- 收到 GB / GB-T / 建标 / JGJ / DGJ / 发改投资规 / 部委令 等规范性文件
- 需要判断「这份文件该按什么模式抽条款」
- 需要评估抽取率是否达标、多源同标准如何合并
- 要为多个项目建立共享的标准条款库

**不要在这里用**

- 项目内报告的章节写作、改写、润色 → 写作 skill
- 判断报告是否满足某条标准 → 审核专家按大纲与客户输入判，本 skill 只提供条款
- 把公告类硬拆成条款、把二手解读当原文 → 禁止
- 未经独立复核就把个人抽取结果标成 published → 禁止

**不适用输入**

- 图片型 PDF 无文字层且无 OCR：标 `pending_fetch`，不编造条款
- 转载站、二手解读、片段页：只能当线索，不得进公共库
- 同一份报告内部引用同一标准两个版本：登记为报告修复项，不在库里强行合并

## 输入

| 输入 | 必填 | 来源/路径 | 校验 |
|---|---|---|---|
| 规范性文件原文或切片 | 是 | `chunks.jsonl`，每段含 `id` / `text` | 文件 `shasum -a 256` 记录；空段跳过；段数 >0 |
| 文件元数据 | 是 | 标题、文号、`source_url`、抓取状态 | `source_url` 或 `doc_id` 至少一项 |
| 判型依据 | 是 | 文号格式、正文结构、强制性用语 | `basis` 非空，写清依据哪一行 |
| 项目所在地 | 否（建库/取条款时必填） | 项目城市或地区码 | 用于标准效力层级与抓取优先级 |
| 版本元数据 | 否 | `issue_date` / `effective_date` / `status` / `superseded_by` | 取不到写 `unknown`，不推测 |
| 现有公共库索引 | 否 | `standards.yaml` 与各标准 `clauses.yaml` | 多源合并前必须查重 |

## 工具与命令

所有确定性能力都在 `scripts/extractors.py`；下表函数均为该脚本已实现函数。

| 工具/命令 | 参数 | 返回 | 失败 |
|---|---|---|---|
| `scripts/extractors.py` 的 `detect_kind` | `chunks` | `intensity` / `article` / `gb` / `appendix` / `outline` / `notice` | 空 chunks → `E_INPUT_MISSING`；全不命中 → `notice`，须人工复核 |
| `scripts/extractors.py` 的 `extract` | `chunks`, `kind` | 条款列表；自动补 `id` 与 `effect_level` | 0 条 → `E_ZERO_CLAUSES`，先查模式不查原文 |
| `scripts/extractors.py` 的 `judge_quality` | `chunks`, `clauses` | `coverage_pct` / `short_pct` / `duplicate` / `pass` | 低于 profile 阈值 → `E_COVERAGE_LOW` |
| `scripts/extractors.py` 的 `code_from_url` | `url`, `text` | 标准号或空串 | 反推失败 → 标 `pending_fetch`，不编造 |
| `scripts/extractors.py` 的 `check_clause_ready` | 单条 clause | `ready` / `missing` / `action` | `ready=false` → `E_FIELD_MISSING` |
| `scripts/extractors.py` 的 `validate_library` | clause 列表 | `total` / `ready` / `pending` / `by_missing` | `pending>0` → 先处理，不得发布 |
| `scripts/extractors.py` 的 `check_relation_targets` | `relations`, `nodes` | `total` / `compliant` / `bad` | `bad>0` → `E_RELATION_TARGET` |
| `shasum -a 256` | 原文或切片文件 | 64 位十六进制摘要 | 文件缺失 → `E_INPUT_MISSING` |
| `python3 -m json.tool` | JSON 路径 | 格式化 JSON | rc≠0 → `E_SCHEMA` |

## 执行步骤

### 工序 1 · 判型

**契约**：`doc_type ∈ {standard, regulation, policy, notice}`；`basis` 非空。

**执行**：先跑 `detect_kind(chunks)` 得抽取器类型，再映射为文件类型：

| `detect_kind` | `doc_type` | 依据 |
|---|---|---|
| `intensity` / `gb` / `appendix` | `standard` | 数字条款、参数表、附录 |
| `article` | `regulation` | 「第 X 条」条文 |
| `outline` | `policy` | 中文序号大纲 |
| `notice` | `notice` | 发布公告 |

**门禁 R1 · 判型可复核**：`doc_type` 在四类内；`basis` 写清文号或正文依据。

**失败分支**：判型结果与正文明显不符 → 回读前 120 段，逐段统计命中；仍不定 → `E_TYPE_UNCERTAIN`，记 `pending_fetch`，不硬抽。

**代价（实测）**：把 chunks 拼成一整串再跑带 `^` 的正则，只会匹配开头一次，12 个标准全被判成 `notice`，抽取器全选错。`detect_kind` 已按逐段统计实现，禁止改成拼接后匹配。

---

### 工序 2 · 选抽取器

**契约**：`extractor ∈ {ex_gb, ex_intensity, ex_outline, ex_appendix, ex_article, ex_notice}`；`selection.why` 非空。

**执行**：抽取器按**文档范围**选，不按标准编号硬编码；同一个标准可以正文 + 附录 + 参数表多抽取器并存。`extract(chunks, kind=...)` 的 `kind` 取 `gb` / `intensity` / `outline` / `appendix` / `article` / `notice`；`kind="auto"` 时调用 `detect_kind`。

| 文档范围 | 抽取器 | `kind` |
|---|---|---|
| 数字条款正文 | `ex_gb` | `gb` |
| 烈度/限值参数表 | `ex_intensity` | `intensity` |
| 政策大纲目录 | `ex_outline` | `outline` |
| 附录条款 | `ex_appendix` | `appendix` |
| 法规条文 | `ex_article` | `article` |
| 发布公告（全文一条） | `ex_notice` | `notice` |

**门禁 R2 · 抽取器匹配**：抽取器与文档范围一致；一个文档允许多抽取器并存；`why` 写清依据。

**失败分支**：按标准编号硬编码导致漏附录/漏表 → `E_EXTRACTOR_MISMATCH`，重选并重抽；抽出的条款混入非目标章节 → 换抽取器，不手改条款冒充原文。

**代价（实测）**：GB50016 只抽正文、漏了表 5.1.1 与附录；建标 191 判成 `article`（实为 `appendix`，46 条里混了非附录内容）。

---

### 工序 3 · 抽取

**契约**：每条条款五项必填：`code` / `standard` / `clause_no` / `clause_text`（或 `table`）/ `source_url` 或 `doc_id`。

**执行**：`extract(chunks, kind)` 已产出 `clause`、`text`、`chunk`、`effect_level`。再补齐标准级字段：

- `code`：缺时用 `code_from_url(source_url, 标题或正文)` 反推
- `standard`：用文件标题或标准号映射全称
- `clause_no`：取抽取器的 `clause`
- `clause_text`：取 `text`；表格条款可用 `table` 替代
- `source_url` / `doc_id`：原样保留；都没有 → 不入库

每条入库前跑 `check_clause_ready(clause)`；`ready=false` 按 `missing` 补齐，确实取不到标 `trace_status: pending_fetch`。

**门禁 R3 · 条款五项必填**：`check_clause_ready` 全为 `ready=true`，或有明确的 `pending_fetch` 记录。

**失败分支**：缺标准号 → 从 URL 反推；缺原文 → 标 `pending_fetch`，不编造；两者都缺 → `E_FIELD_MISSING`，不入库。

**代价（实测）**：69 个条款节点 `standard` 字段 0/69 全空；42 条文献名被截断（GB5 / DGJ0 / 建标 / 〔2023〕）。从原文恢复 24 条，标 `recovery_basis: 从原文恢复（非编造）`。

---

### 工序 4 · 质量评估

**契约**：`coverage`、`short_pct`、`duplicate` 三项；`threshold` 来自 profile 或项目约定。

**执行**：跑 `judge_quality(chunks, clauses)`。脚本内置硬下限为 `coverage_pct >= 10`、`short_pct < 5`、`duplicate == 0`；本 skill 的 R4 采用更严的 profile 阈值（完整标准正文默认 `coverage >= 60%`；公告类按整篇一条豁免）。

**门禁 R4 · 三条硬指标**：覆盖率达到 profile 阈值；无过短条款；无同号重复。

**失败分支**：覆盖率低先怀疑抽取模式，不怀疑原文；换抽取器后仍低于阈值 → `E_COVERAGE_LOW`，标 `pending_fetch` 并回查目录/章节号估算应抽条数，不得虚报达标。

**代价（实测）**：建标 191 抽 46 条混入非附录内容，覆盖率虚高实为抽取器错位；8 个标准多源合并后同号重复。

---

### 工序 5 · 多源合并

**契约**：`keep` / `drop` / `merge_basis` 三项；`merge_basis` 写清保留哪一份的依据（更完整/更权威/更晚）。

**执行**：同一 `code + clause_no` 去重，保留 `clause_text` 最长的一份（最完整），把其他来源 URL 并入 `sources`；被丢弃的来源记入 `drop`。合并脚本由调用方实现；本 skill 只定判据，参考已给规则。

**门禁 R5 · 合并留痕**：每条合并结果带 `merge_basis`；被丢弃的源可回查。

**失败分支**：合并后仍报同号重复 → `E_MERGE_NO_TRACE`，补 `sources` 与 `drop` 后重跑；无留痕的合并视为未完成。

**代价（实测）**：多源合并后 8 个标准报「有重复条款」，去重时没留痕，无法复核保留的是哪份。

---

### 工序 6 · 打标与溯源

**契约**：`primary_tag` + `tags[]`（`domain` / `topic` / `code`）；`trace_status ∈ {full, pending_fetch}`。

**执行**：按 `references/细则.md` 的打标规则执行，顺序不可换：

1. 标准编号定域（最可靠）
2. 关键词定 `topic`
3. 量纲兜底（数值节点）

标签体系与检索函数未随 `scripts/extractors.py` 交付；由调用方按参考实现并自测，本 skill 不声称已有 `tag_query` 命令。

**门禁 R6 · 标签溯源闭环**：每条有 `primary_tag` + `tags`；`source_url` 或 `doc_id` 非空；`trace_status` 在枚举内。

**失败分支**：无标签 → `E_TAG_MISSING`，该条款不得进入按主题检索的库；无来源 → `E_TRACE_MISSING`，标 `pending_fetch`，不得补 URL。

**代价（实测）**：无标签时 42 个主题只能靠关键词 grep；无 `source_url` 无法区分「没抓」与「抓了但空」；把风荷载体型系数误挂到抗震标准，整章映射必然错。

---

### 工序 7 · 入库校验与发布

**契约**：每个标准有 `code` / `name` / `version` / `clauses` / `status`；`status ∈ {draft, validated, published}`。

**执行**：跑 `validate_library(clauses, standard_code, standard_name)` 得 `total` / `ready` / `pending` / `by_missing`；跑 `check_relation_targets(relations, nodes)` 确认 `bounded_by` 指向带 `code` + `clause_no` 的条款节点。

**门禁 R7 · 条款溯源闭环**：`pending == 0`；所有 `bounded_by` 目标合规；发布前有独立复核记录。

**失败分支**：`pending>0` → `E_FIELD_MISSING`，逐条按 `by_missing` 补；关系目标缺标准号 → `E_RELATION_TARGET`，改为指向真实条款节点；无独立复核 → `E_NOT_APPROVED`，只能停在 `validated`。

**代价（实测）**：入库前不校验，69 个条款 `standard` 全空也能进库；`bounded_by` 指向泛化条款节点，架空真实条款。

## 输出

产物是公共条款库与限值表，不写报告正文。条款库条目 schema：

```json
{
  "schema_version": "2.0.0",
  "skill_name": "standard-regulation-extraction",
  "doc": {
    "doc_id": "DOC-STD-001",
    "title": "《建筑设计防火规范》",
    "doc_type": "standard",
    "source_url": "https://example.invalid/gb50016-2014",
    "source_sha256": "7c9e2a4b6d8f0a1c3e5f708192a3b4c5d6e7f8091a2b3c4d5e6f708192a3b4c5"
  },
  "selection": {"extractor": "ex_gb", "kind": "gb", "doc_scope": "正文条款", "why": "数字条款正文，附录另用 ex_appendix"},
  "clauses": [
    {
      "id": "SC-GB50016-2014-001",
      "code": "GB50016-2014",
      "standard": "《建筑设计防火规范》",
      "clause_no": "5.1.1",
      "clause_text": "建筑分类应符合下列规定……",
      "effect_level": "A（强制性）",
      "source_url": "https://example.invalid/gb50016-2014",
      "source_sha256": "7c9e2a4b6d8f0a1c3e5f708192a3b4c5d6e7f8091a2b3c4d5e6f708192a3b4c5",
      "locator": {"chunk_id": "c-0042", "offset": 0},
      "trace_status": "full",
      "merge_basis": null
    }
  ],
  "quality": {"coverage_pct": 72.5, "short_pct": 0.0, "duplicate": 0, "threshold": 60, "pass": true},
  "library": {"total": 152, "ready": 152, "pending": 0, "by_missing": {}},
  "read_only_attestation": {"edited_report": false, "adjudicated_compliance": false, "self_approved": false}
}
```

**绑定规则**：每条条款必须带 `source_sha256` + `clause_no` + `source_url`（或 `doc_id`），位置精确到 chunk。审核场景引用条款时，这三项随引用一起给；**本 skill 不替代审核专家对报告正文的 `body_sha256` 绑定**。

**limit 表**：除条款原文外，产出可直接被规则消费的限值表：

```yaml
standards:
  "GB50189-2015":
    clauses:
      "4.2.1": {title: 外墙传热系数限值, value: 0.45, unit: "W/(㎡·K)", status: 已录入}
      "4.2.2": {title: 外窗传热系数限值, value: null, unit: "W/(㎡·K)", status: 待抽取, source: 需规范原件}
```

规则通过 `{limit@标准号#条款}` 引用；`value: null` 时规则必须输出 `undefined` 并注明「标准条款待抽取」，**不得用行业惯例补值**。验收：形包/规则里出现的每个 limit 引用，在 limit 表中都有条目（已录入或待抽取）。

## 失败与修复

| 现象 | 错误码 | 修复动作 |
|---|---|---|
| 原文/切片缺失或为空 | `E_INPUT_MISSING` | 停止，补文件或标 `pending_fetch` |
| 判型结果与正文明显不符 | `E_TYPE_UNCERTAIN` | 回读前 120 段逐段统计；仍不定则人工判型并留 `basis` |
| 抽取器与文档范围不一致 | `E_EXTRACTOR_MISMATCH` | 重选抽取器并重抽；不得手改条款冒充原文 |
| 抽出 0 条或覆盖率过低 | `E_ZERO_CLAUSES` / `E_COVERAGE_LOW` | 先换抽取器；再回查应抽条数；不虚报达标 |
| 条款五项必填缺失 | `E_FIELD_MISSING` | 缺号从 URL 反推；缺原文标 `pending_fetch`；两者都缺不入库 |
| 多源合并无留痕 | `E_MERGE_NO_TRACE` | 补 `sources` / `drop` / `merge_basis` 后重跑 |
| 条款无标签 | `E_TAG_MISSING` | 按参考规则补 `primary_tag` / `tags`；补不了标 pending |
| 无来源定位 | `E_TRACE_MISSING` | `source_url` 或 `doc_id` 非空；不得补造 URL |
| `bounded_by` 指向泛化节点 | `E_RELATION_TARGET` | 改指真实条款节点（带 `code` + `clause_no`） |
| 未经独立复核对发布 | `E_NOT_APPROVED` | 停在 `validated`，交独立复核签字 |
| JSON/条款库格式错 | `E_SCHEMA` | 按 schema 修正后重跑 |

## 验证

在 skill 目录下运行（`scripts/` 为相对路径）。先跑对 `scripts/extractors.py` 的自测；rc=0 才算脚本可用：

```bash
python3 - <<'PY'
import sys
sys.path.insert(0, "scripts")
from extractors import (detect_kind, extract, judge_quality, check_clause_ready,
                        validate_library, check_relation_targets, code_from_url)

chunks = [
    {"id": "c1", "text": "5.1.1 建筑分类应符合下列规定。"},
    {"id": "c2", "text": "5.1.2 民用建筑应根据其建筑高度分类。"},
    {"id": "c3", "text": "5.1.3 建筑设计应符合本规范要求。"},
]
assert detect_kind(chunks) == "gb", detect_kind(chunks)
clauses = extract(chunks, kind="gb")
assert len(clauses) == 3, len(clauses)
assert all(c.get("effect_level") for c in clauses)
quality = judge_quality(chunks, clauses)
assert quality["coverage_pct"] == 100.0, quality
assert quality["duplicate"] == 0, quality

good = {"code": "GB50016-2014", "standard": "《建筑设计防火规范》",
        "clause_no": "5.1.1", "clause_text": "建筑分类应符合下列规定。",
        "source_url": "https://example.invalid/gb50016"}
assert check_clause_ready(good)["ready"] is True
bad = dict(good); bad.pop("standard")
assert check_clause_ready(bad)["ready"] is False
lib = validate_library([good, bad])
assert (lib["total"], lib["ready"], lib["pending"]) == (2, 1, 1), lib

rels = [{"type": "bounded_by", "from": "N1", "to": "SC1"}]
nodes = {"SC1": {"code": "GB50016-2014", "clause_no": "5.1.1"}}
assert check_relation_targets(rels, nodes)["compliant"] == 1
assert code_from_url(".../gb50016-2014.pdf") == "GB50016-2014"
print("PASS: extractors self-test rc=0")
PY
```

再对本次产物做 fail-closed 断言：

- 每条条款 `check_clause_ready` 为 `true`，或明确标 `pending_fetch` 且 `missing` 列出
- `quality.coverage_pct >= profile.threshold`（公告类按整篇一条豁免）
- `quality.duplicate == 0`
- 每条条款 `source_sha256` 为 64 位十六进制，`clause_no` 非空
- `library.pending == 0` 才允许进入 `validated`；`published` 还须独立复核记录
- 任一 `bounded_by` 目标缺 `code` 或 `clause_no` → 失败

## 例子

**好例**：GB50016-2014 正文用 `ex_gb`、附录用 `ex_appendix`、表 5.1.1 用 `ex_intensity`，三条并存。每条条款有 `code` / `standard` / `clause_no` / `clause_text` / `source_url` / `source_sha256`，`effect_level` 按「必须/严禁/应/宜」分级，`trace_status: full`；多源同号保留最长原文并记录 `drop`。

**反例**：20 份外部文档、900 段只抽 22 条（2.4%），69 个条款节点 `standard` 全空，文献名截断成「GB5」「DGJ0」「建标」；同一标准 5 个来源各建一套重复节点；公告类硬按「第 X 条」抽得 0 条。这些都会导致下游 `bounded_by` 查不到标准，或把废止版本当现行依据。

## 资源导航

- `references/细则.md` — 公共库结构、强制分级、打标规则、待抓清单、版本策略
- `references/工序7-入库校验与发布.md` — 入库校验与发布细节
- `references/与其他skill的分工.md` — 与 knowledge-processing、写作 skill 的边界
- `references/标准效力层级.md` — 国标/行标/地标/团标抓取优先级
- `scripts/extractors.py` — 确定性抽取器与入库校验函数

## 变更记录

- 2.0.0：按契约模板补齐输入/工具/步骤/输出/失败/验证/例子；把未交付的伪函数表述改为 `scripts/extractors.py` 真实函数；加入只读、不裁决、不自我批准与 `source_sha256` 位置绑定。
