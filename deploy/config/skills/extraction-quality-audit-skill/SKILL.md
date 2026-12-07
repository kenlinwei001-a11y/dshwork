---
name: extraction-quality-audit-skill
description: "触发：已有抽取结果与图谱，需要审计结构完整性、证据覆盖、关系合法性、跨项目污染与孤立节点，并输出分级问题清单。不适用：修复数据、补抽、改图、裁决冲突、自我批准。只审计，不改数据。"
version: "2.0.0"
---

# Extraction Quality Audit Skill

SK-17 · 只读审计能力。只出问题清单与证据，不修复、不补抽、不改图。

## 何时使用 / 不适用

**用在这里**

- 已有抽取结果与图谱（节点/关系可全量遍历），要检查结构完整性
- 要回答「有没有漏证据或悬空关系」「有没有跨项目串数据」「孤儿节点要不要处理」
- 要在报缺前做假缺复核，避免把正常结构报成缺
- 要给每条问题附严重度、位置与已检索证据

**不要在这里用**

- 修复数据、补抽、改关系、删孤儿 → 抽取/图谱维护方
- 判断两条冲突哪个对 → conflict-detection 只登记待审
- 判断正文结论是否成立 → claim-validation
- 批准报告通过 → 独立审核专家，且不得自评

**只读纪律**

- 只读抽取结果、图谱、契约、来源文档与 criteria profile。
- 不写 `teams/write/<sec>.md`，不改节点/关系，不删除孤儿，不补抽。
- 只输出问题清单、严重度、位置与修复方向。

## 输入

| 输入 | 必填 | 来源/路径 | 校验 |
|---|---|---|---|
| 抽取结果 | 是 | 节点/事实/条款 JSONL 或 YAML，含 `id` / `type` / `project_id` | `id` 唯一；字段满足契约 |
| 图谱关系 | 是 | 关系表，含 `from` / `to` / `type` / `payload` | 两端可解析或显式悬空 |
| 来源文档 | 是 | 客户输入原稿与切片清单，含 `doc_id` / `sha256` | `shasum -a 256` 与清单一致 |
| 契约与 schema | 是 | 抽取契约、字段别名表、域表 | 版本号非空 |
| 待判正文 | 否（审正文时必填） | `teams/write/<sec>.md` 的 BODY 区间 | `shasum -a 256` 与 `artifact.body_sha256` 一致 |
| criteria profile | 是 | 由 `gov-feasibility-304` 提供，含 `rev` / 阈值 / blocker | `profile` 与 `rev` 非空 |

## 工具与命令

| 工具/命令 | 参数 | 返回 | 失败 |
|---|---|---|---|
| `shasum -a 256` | 正文或来源文档路径 | 64 位十六进制摘要 | 文件缺失 → `E_INPUT_MISSING` |
| `python3 -m json.tool` | 草稿 JSON 路径 | 格式化 JSON | rc≠0 → `E_SCHEMA` |
| `validators/validator.py` 的 `validate(dict)` | 审计 dict | `{status, missing}` | `missing` 非空 → `E_SCHEMA` |
| `python3 corpus_pipeline/evo_eval_record.py` | 审核专家写判定时使用 | 判定记录路径与 rc | rc≠0 → `E_WRITE_GATE` |
| 参考中的检索 CLI（条件可用） | 见 `references/门禁与案例.md` | 节点/原文检索结果 | 命令不存在 → 不假装跑过，改用人工四问并留 `searched` |

说明：`references/门禁与案例.md` 里的 `kp_toolkit` 命令是参考中的建议实现。执行前先用 `python3 -m kp_toolkit.cli --help` 确认存在；不存在就按本 skill 的人工四问与图谱遍历执行，不得编造运行结果。

## 执行步骤

1. **冻结输入**：登记抽取物、关系表、来源文档、`sha256`、契约版本、`criteria.rev`。必填缺失 → `CANNOT_AUDIT`。
2. **独立性检查**：`evaluator.id` 不得为 self / lead / writer / author，也不得与 `manifest.writer` 同名。违反 → `E_INDEPENDENCE`，停止。
3. **结构完整性**：检查必填字段、id 唯一、类型合法、契约版本一致。缺字段按字段别名表判定（`clause_no`/`clause`、`clause_text`/`text` 等）；不认别名就报缺 → `E_ALIAS_MISSED`。
4. **证据覆盖**：每个事实/条款/Claim 是否有证据或来源定位；缺证据先走第 6 步四问，确认是真缺才入 `gaps`。
5. **关系合法性**：两端存在、类型合法、有 `link_basis`；高度数节点按参考阈值抽查（≤20 正常，21–40 抽查前 5 条，>40 逐一查），无 `link_basis` 占比 >50% 记 `universal_parent`。
6. **假缺四问（每条缺必须留 `searched`）**：
   - ① 节点真的不存在？精确 / 包含 / 去标点归一，三种都搜过
   - ② 原文真的没有？纯文本 / Markdown 表格 / 表格注 / 跨节引用，四种载体都搜过
   - ③ 绑对了节点吗？量纲、章节、最长匹配都校验过
   - ④ 设计上就不该有？描述性事实、表内单价、备查条款可归 `ok_structural`
7. **缺与孤儿分账**：`gaps` 只放「该有的数据没有」；`orphans` 只放「节点没有边」。两类分开存、分开报，不得加总成一个数。
8. **孤儿分类**：每条分 `ok_structural` / `needs_relation` / `needs_value`；`needs_action = needs_relation + needs_value`，这是唯一需要人处理的数量。
9. **跨项目污染**：节点 `project_id` 与本次项目不一致、出现他项目真值或他项目名称 → blocker；仅元数据缺失 → major。
10. **改动同步**：抽查声明与实现、生成器与产物、共用口径是否一致（见参考「改动影响面」）。不同步 → major。
11. **分级汇总**：blocker / major / minor；每条的 `location` 指向节点 id、关系 id、来源文件行或正文段落。生成判定：有 blocker → `FAIL`；输入缺失 → `CANNOT_AUDIT`；否则 `PASS`。
12. **写判定**：在审核专家链路中走 `evo_eval_record.py`，保存 rc 与返回路径；rc≠0 → `E_WRITE_GATE`。本 skill 不直接改任何数据。

## 输出

审计草稿 JSON（作为审核专家的 `--findings` 输入）：

```json
{
  "schema_version": "2.0.0",
  "skill_id": "SK-17",
  "skill_name": "extraction-quality-audit-skill",
  "project_id": "PROJ-001",
  "document_id": "DOC-001",
  "version_id": "V3",
  "evaluator": {"id": "reviewer-2", "role": "independent-auditor", "independence_attested": true},
  "artifact": {
    "path": "teams/write/ch02-background.md",
    "section": "ch02-background",
    "body_sha256": "9e0f1a2b3c4d5e6f708192a3b4c5d6e7f8091a2b3c4d5e6f708192a3b4c5d6e7"
  },
  "criteria": {"profile": "gov-feasibility-304", "rev": "R1-R7+P1-P6@v2"},
  "verdict": "FAIL",
  "metrics": {
    "structure": {"checked": 1303, "missing_required": 0},
    "evidence_coverage": {"checked": 411, "covered": 406, "gaps": 5},
    "relation_legality": {"checked": 688, "bad_endpoint": 0, "universal_parent": 1},
    "cross_project_contamination": {"checked": 1303, "hits": 1},
    "orphans": {"total": 140, "ok_structural": 136, "needs_relation": 3, "needs_value": 1, "needs_action": 4}
  },
  "gaps": [
    {
      "id": "G-001",
      "missing": "增容后变压器容量",
      "severity": "major",
      "why_real": "① 节点表三方式无 ② 原文 §6.5.2 只有原容量 2×1000kVA ③ 非表格值 ④ 是数值依赖",
      "searched": ["nodes: 精确+包含+归一", "chunks: 增容|变压器|kVA", "tables: §6.5.2 全部"],
      "location": {"source": "inputs/electrical.md", "section": "6.5.2"},
      "conclusion": "真缺",
      "fix_direction": "向客户补要增容后容量；不得用行业惯例补值"
    }
  ],
  "orphans": [
    {"id": "ND-设备-015", "category": "ok_structural", "reason": "设备参数在 value 字段内，天然不需要边"}
  ],
  "false_gap_audit": {"reported": 1496, "real_action_needed": 15, "false_rate": 0.99},
  "cannot_audit": [],
  "read_only_attestation": {"edited_data": false, "edited_report": false, "self_approved": false}
}
```

**好例输出**：每条 gap 带 `why_real` 与 `searched`；孤儿单列并分 `ok_structural` / `needs_relation` / `needs_value`；`needs_action` 单独报。

**失败输出示例**：`{"missing": ["x"], "why_real": "看起来没有"}` —— 没有 `searched`，属于假缺，禁止入账。

## 失败与修复

| 现象 | 错误码 | 修复动作 |
|---|---|---|
| 抽取物、关系表或来源文档缺失 | `E_INPUT_MISSING` | 输出 `CANNOT_AUDIT`，列出缺失项 |
| evaluator 自评或与作者同名 | `E_INDEPENDENCE` | 拒绝出判定，换独立 evaluator |
| 字段别名未识别就报缺 | `E_ALIAS_MISSED` | 按别名表重查；确认后再入 `gaps` |
| gap 没有 `searched` | `E_GAP_WITHOUT_SEARCHED` | 退回四问；补齐三种节点检索与四种载体检索后才可入账 |
| 把孤儿当缺 | `E_MISCLASSIFIED_ORPHAN` | 移入 `orphans` 并按 `ok_structural` 分类；不得计入缺口数 |
| `needs_action` 与两类之和不符 | `E_ORPHAN_COUNT_MISMATCH` | 重算 `needs_action = needs_relation + needs_value` |
| 想直接改节点/补抽/删孤儿 | `E_FIX_FORBIDDEN` | 只给 `fix_direction`；修复由抽取/图谱维护方执行 |
| 跨项目真值出现 | `E_CROSS_PROJECT` | blocker，位置与来源写清；不得静默替换 |
| 判定 JSON 缺字段 | `E_SCHEMA` | 按 schema 修正后重跑 |

## 验证

```bash
# 1) 来源与正文哈希：rc=0，且与清单/artifact.body_sha256 一致
shasum -a 256 teams/write/<sec>.md inputs/<source>.md

# 2) JSON 合法：rc=0
python3 -m json.tool <audit.json> >/dev/null

# 3) 契约断言：rc=0 才算过
python3 - "<audit.json>" <<'PY'
import json, re, sys
d = json.load(open(sys.argv[1]))
errs = []
if d.get("verdict") not in ("PASS", "FAIL", "CANNOT_AUDIT"): errs.append("verdict")
if not re.fullmatch(r"[0-9a-f]{64}", str(d.get("artifact", {}).get("body_sha256", ""))): errs.append("body_sha256")
if d.get("read_only_attestation", {}).get("edited_data") is not False: errs.append("edited_data")
if d.get("read_only_attestation", {}).get("self_approved") is not False: errs.append("self_approved")
for g in d.get("gaps", []):
    if not g.get("searched"): errs.append("gap_without_searched")
    if not g.get("location"): errs.append("gap_without_location")
o = d.get("metrics", {}).get("orphans", {})
if o.get("needs_action") != o.get("needs_relation", 0) + o.get("needs_value", 0):
    errs.append("orphan_needs_action")
if "gaps" not in d or "orphans" not in d: errs.append("gap_orphan_not_separated")
print("PASS" if not errs else "FAIL:" + ",".join(sorted(set(errs))))
sys.exit(0 if not errs else 1)
PY
```

fail-closed 条件：

- 任一 gap 缺 `searched` 或 `location` → 失败
- `needs_action ≠ needs_relation + needs_value` → 失败
- `gaps` 与 `orphans` 未分账 → 失败
- 把孤儿计入缺口数 → 失败
- 任一跨项目真值（`cross_project_contamination.hits > 0`）→ 只能 `FAIL`
- `body_sha256` 不是 64 位十六进制 → 失败

人工检查点：报缺后抽查 3 条，逐条回答四问并贴检索命令；抽中假缺则整份缺口头条作废，重跑。

## 例子

**好例**：报「增容后变压器容量」缺失，写清节点三方式检索、原文 §6.5.2 只有原容量、非表格值、是数值依赖，`searched` 三项齐全，结论「真缺」，修复方向是向客户补要。孤儿 140 个单列，其中 `ok_structural` 136，`needs_action` 4。

**反例**：累计报 1,896 个「缺」，其中把 1,010 个孤儿、48 个未过滤的模糊引用、75 个 `False` 被当缺失的字段全算进去；复核后真需处理仅 15 条，假缺率 99%。报数时只报总数、不分 gap / orphan，整份审计失去可信度。

## 变更记录

- 2.0.0：按契约模板补齐触发/输入/工具/步骤/输出/失败/验证/例子；加入假缺四问 `searched` 强制、gap/orphan 分账、`body_sha256` 位置绑定与 fail-closed 断言。
