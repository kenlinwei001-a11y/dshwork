---
name: provenance-binding-skill
description: "触发：需要给 Decision 建立可反向追溯的来源链，检查 Claim、Reasoning、Fact、Evidence、Sentence、Chunk、Document 之间的引用是否悬空。不适用：判断内容真假、补造来源、删除引用、改写正文、自我批准。只建链与验链。"
version: "2.0.0"
---

# Provenance Binding Skill

SK-16 · 只读审核能力。建立并核验来源链，使 Decision 可反向追溯到原文。

## 何时使用 / 不适用

**用在这里**

- 要给结论挂溯源链、检查引用是否悬空、验证决策能不能倒查到原文
- 要逐跳核对 Decision → Claim → Reasoning → Fact → Evidence → Sentence → Chunk → Document
- 要把悬空引用显式标记，交上游补齐

**不要在这里用**

- 判断内容真假、判断证据是否支持结论 → claim-validation / claim-evidence-binding
- 补造来源、猜 URL、用记忆填 document_id → 一律禁止
- 删除悬空引用或重新连链 → 写作/图谱维护方
- 批准报告通过 → 独立审核专家，且不得自评

**只读纪律**

- 只读上下游对象表、定位信息、待判正文与 criteria profile。
- 不写 `teams/write/<sec>.md`，不新增对象，不修改已有 id，不删除任何节点或边。
- 悬空引用只标记，不静默删除；修复由上游执行。

## 输入

| 输入 | 必填 | 来源/路径 | 校验 |
|---|---|---|---|
| 对象表 | 是 | Decision / Claim / Reasoning / Fact / Evidence / Sentence / Chunk / Document，含 `id` / `type` / `locator` | `id` 唯一；type 在八类内 |
| 引用关系表 | 是 | 调用方提供，含 `from_id` / `to_id` / `relation` | 两端 id 可解析或显式悬空 |
| 定位信息 | 是 | 每个对象带 `path` + `line` / `offset` / `section` | 细粒度对象必须有可回读位置 |
| 待判正文 | 是 | `teams/write/<sec>.md` 的 BODY 区间 | `shasum -a 256` 与 `artifact.body_sha256` 一致 |
| criteria profile | 是 | 由 `gov-feasibility-304` 提供，含 `rev` / `rules` / `blocker` | `profile` 与 `rev` 非空 |

## 工具与命令

| 工具/命令 | 参数 | 返回 | 失败 |
|---|---|---|---|
| `shasum -a 256` | 正文或来源文件路径 | 64 位十六进制摘要 | 文件缺失 → `E_INPUT_MISSING` |
| `python3 -m json.tool` | 草稿 JSON 路径 | 格式化 JSON | rc≠0 → `E_SCHEMA` |
| `validators/validator.py` 的 `validate(dict)` | 判定 dict | `{status, missing}` | `missing` 非空 → `E_SCHEMA` |
| `python3 corpus_pipeline/evo_eval_record.py` | `--section --body --evaluator --verdict --blockers --findings --criteria-rev` | 判定记录路径与 rc | rc≠0 → `E_WRITE_GATE`；禁止手写替代 |
| 逐跳回读（人工检查点） | 每跳 id + locator | 命中原文或悬空 | 回读不到 → `E_LOCATOR_MISSING`，不得猜 |

## 执行步骤

1. **冻结输入**：记录对象表、关系表、正文路径、`body_sha256`、`criteria.rev`。必填缺失 → `CANNOT_AUDIT`。
2. **独立性检查**：`evaluator.id` 不得为 self / lead / writer / author，也不得与 `manifest.writer` 同名。违反 → `E_INDEPENDENCE`，停止。
3. **建索引**：按 `id` 建对象索引，并校验 type 属于八类。重复 id → `E_DUPLICATE_ID`，停止。
4. **自顶向下走链**：从每个 Decision 出发，按 `Claim → Reasoning → Fact → Evidence → Sentence → Chunk → Document` 逐跳下行。允许跳过层，但必须记录实际跳过的层。
5. **逐跳验定位**：每跳目标对象必须存在，且有可回读 locator。存在但 locator 缺失 → `E_LOCATOR_MISSING`；目标不存在 → 记 `dangling`，写明期望 type 与已检索位置。
6. **闭环判定**：链到达 Document 且每跳可回读 → `fully_traced`；到 Chunk 或 Sentence 但无文档定位 → `partial`；任一跳悬空 → `dangling`。
7. **环检测**：同一 id 在一条链上重复出现 → 记 `E_CYCLE`，截断该链并保留已走路径，不擅自改图。
8. **覆盖统计**：`decisions` / `fully_traced` / `partial` / `dangling` 四项计数必须满足 `decisions = fully_traced + partial + dangling`。
9. **生成判定**：存在 blocker 级悬空（如 Decision 无任何完整链）→ `FAIL`；输入缺失 → `CANNOT_AUDIT`；否则 `PASS`。PASS 不表示引用完整，只表示未被 blocker 条件阻断。
10. **写判定**：走 `evo_eval_record.py`，保存 rc 与返回路径。rc≠0 → `E_WRITE_GATE`，修正后重跑。

## 输出

判定经 `evo_eval_record.py` 落库；草稿 JSON 只作为命令参数。完整 schema 如下：

```json
{
  "schema_version": "2.0.0",
  "skill_id": "SK-16",
  "skill_name": "provenance-binding-skill",
  "project_id": "PROJ-001",
  "document_id": "DOC-001",
  "version_id": "V3",
  "evaluator": {"id": "reviewer-2", "role": "independent-auditor", "independence_attested": true},
  "artifact": {
    "path": "teams/write/ch09-risk.md",
    "section": "ch09-risk",
    "body_sha256": "c1d3e5f708192a3b4c5d6e7f8091a2b3c4d5e6f708192a3b4c5d6e7f8091a2b3"
  },
  "criteria": {"profile": "gov-feasibility-304", "rev": "R1-R7+P1-P6@v2"},
  "verdict": "FAIL",
  "coverage": {"decisions": 5, "fully_traced": 3, "partial": 1, "dangling": 1},
  "chains": [
    {
      "decision_id": "D-02",
      "path": ["D-02", "C-03", "R-02", "F-11", "E-05", "S-009", "CH-004", "DOC-001"],
      "skipped_levels": [],
      "status": "fully_traced",
      "hops": [
        {"from": "D-02", "to": "C-03", "relation": "based_on", "to_locator": {"path": "teams/write/ch09-risk.md", "paragraph": 2, "line": 14}},
        {"from": "C-03", "to": "R-02", "relation": "derived_from", "to_locator": {"path": "reasoning.jsonl", "id": "R-02"}},
        {"from": "E-05", "to": "S-009", "relation": "quotes", "to_locator": {"path": "customer-input/chunk-004.jsonl", "offset": 120}}
      ]
    }
  ],
  "dangling": [
    {
      "from_id": "D-04",
      "expected_type": "Claim",
      "searched": ["claims.jsonl: id 精确匹配", "claims.jsonl: 包含匹配", "正文引用列表"],
      "action": "mark_dangling",
      "deleted": false
    }
  ],
  "cannot_audit": [],
  "read_only_attestation": {"edited_report": false, "adjudicated_conflict": false, "self_approved": false}
}
```

**好例输出**：每跳有 `from` / `to` / `relation` / `to_locator`；悬空条目写明期望类型、检索位置、`deleted: false`。

**失败输出示例**：把 D-04 的 Document 填成「某官网首页」或直接删除该 Decision。前者是补造来源，后者是静默删除，均违规。

## 失败与修复

| 现象 | 错误码 | 修复动作 |
|---|---|---|
| 对象表、关系表或正文缺失 | `E_INPUT_MISSING` | 输出 `CANNOT_AUDIT`，列出缺失项 |
| evaluator 自评或与作者同名 | `E_INDEPENDENCE` | 拒绝出判定，换独立 evaluator |
| 对象 id 重复 | `E_DUPLICATE_ID` | 停止走链，要求上游去重；不得任选一个 |
| 目标对象存在但无 locator | `E_LOCATOR_MISSING` | 标 `partial` 或悬空，要求补 locator；不得猜位置 |
| 目标对象不存在 | `E_DANGLING` | 记 dangling + searched + expected_type；保留不删 |
| 链上出现环 | `E_CYCLE` | 截断该链并记录已走路径，交上游修图 |
| 想补 URL、document_id 或来源 | `E_FABRICATED_SOURCE` | 禁止；只能标悬空并写清缺什么 |
| 想删除悬空节点 | `E_DELETE_FORBIDDEN` | 保留并标记；删除由图谱维护方审批后执行 |
| 判定 JSON 缺字段 | `E_SCHEMA` | 按 schema 修正后重跑 |

## 验证

```bash
# 1) 正文哈希：rc=0，且等于 artifact.body_sha256
shasum -a 256 teams/write/<sec>.md

# 2) JSON 合法：rc=0
python3 -m json.tool <draft.json> >/dev/null

# 3) 契约断言：rc=0 才算过
python3 - "<draft.json>" <<'PY'
import json, re, sys
d = json.load(open(sys.argv[1]))
errs = []
if d.get("verdict") not in ("PASS", "FAIL", "CANNOT_AUDIT"): errs.append("verdict")
if not re.fullmatch(r"[0-9a-f]{64}", str(d.get("artifact", {}).get("body_sha256", ""))): errs.append("body_sha256")
if d.get("read_only_attestation", {}).get("edited_report") is not False: errs.append("edited_report")
if d.get("read_only_attestation", {}).get("self_approved") is not False: errs.append("self_approved")
cov = d.get("coverage", {})
if cov.get("decisions") != sum(cov.get(k, 0) for k in ("fully_traced", "partial", "dangling")):
    errs.append("coverage_sum")
for ch in d.get("chains", []):
    if ch.get("status") == "fully_traced" and not str(ch.get("path", [])[-1]).startswith("DOC"):
        errs.append("full_chain_without_document")
    for hop in ch.get("hops", []):
        if not hop.get("from") or not hop.get("to") or not hop.get("to_locator"):
            errs.append("hop_without_locator")
for x in d.get("dangling", []):
    if x.get("deleted") is not False or not x.get("searched"):
        errs.append("dangling_not_marked")
print("PASS" if not errs else "FAIL:" + ",".join(sorted(set(errs))))
sys.exit(0 if not errs else 1)
PY
```

fail-closed 条件：

- `coverage.decisions` 不等于三类之和 → 失败
- `fully_traced` 链的末端不是 Document → 失败
- 任一 hop 缺 `from` / `to` / `to_locator` → 失败
- 悬空条目 `deleted` 非 `false` 或无 `searched` → 失败
- `body_sha256` 不是 64 位十六进制 → 失败

## 例子

**好例**：Decision D-02 一路回读到 `DOC-001` 的章节与行号；D-04 的 Claim 在 claims 表中三路检索仍不存在，记 dangling，写清 `expected_type`、`searched`、`deleted: false`。

**反例**：为了让覆盖率好看，把 D-04 的链尾填成「客户提供」或直接删掉 D-04；或把「同节出现过类似句子」当成溯源命中。前者是造链，后者是假链。

## 变更记录

- 2.0.0：按契约模板补齐触发/输入/工具/步骤/输出/失败/验证/例子；加入悬空只标不删、`body_sha256` 位置绑定与链路闭合断言。
