---
name: claim-evidence-binding-skill
description: "触发：已有 Claim 与候选证据，需要判定每条证据与结论的关系是 SUPPORT、PARTIAL_SUPPORT、CONTRADICT、CONTEXT 还是 INSUFFICIENT，并标出支持强度与位置。不适用：最终裁决冲突、改写 Claim、补造证据、自我批准。只读审核。"
version: "2.0.0"
---

# Claim Evidence Binding Skill

SK-09 · 只读审核能力。判定「证据—结论」关系类别，不做最终裁决。

## 何时使用 / 不适用

**用在这里**

- 已有 Claim 与候选证据列表，要逐对判定关系类别
- 要回答「这条结论有没有证据支持」「证据和说法是否矛盾」
- 要标出支持强度、证据位置与理由，供后续审核引用

**不要在这里用**

- 决定冲突中哪个值对 → conflict-detection 只登记待审，人工裁决
- 改写 Claim 或证据原文 → 写作/抽取 skill
- 用标题、摘要或关键词命中代替读证据 → 一律 INSUFFICIENT
- 批准报告通过或覆盖 blocker → 独立审核专家，且不得自评

**只读纪律**

- 只读客户输入、候选证据、待判正文与 criteria profile；不读解析侧交付包。
- 不写 `teams/write/<sec>.md`，不新增证据，不删除证据，不修改 Claim。
- 只输出关系判定与理由；修复由写作方执行。

## 输入

| 输入 | 必填 | 来源/路径 | 校验 |
|---|---|---|---|
| Claim 集 | 是 | 调用方提供，含 `claim_id` / `text` / `locator` | `claim_id` 唯一且可定位 |
| 候选证据集 | 是 | 客户输入或证据表，含 `evidence_id` / `path` / `locator` / `text` | 证据正文非空；仅标题/摘要 → 记 INSUFFICIENT |
| 待判正文 | 是 | `teams/write/<sec>.md` 的 BODY 区间 | `shasum -a 256` 与 `artifact.body_sha256` 一致 |
| criteria profile | 是 | 由 `gov-feasibility-304` 提供，含 `rev` / `rules` / `blocker` | `profile` 与 `rev` 非空 |
| 证据检索记录 | 是 | 调用方或审核方提供 `searched[]` | 每个 Claim 至少一条「找过但没有」的证据 |

## 工具与命令

| 工具/命令 | 参数 | 返回 | 失败 |
|---|---|---|---|
| `shasum -a 256` | 正文或证据文件路径 | 64 位十六进制摘要 | 文件缺失 → `E_INPUT_MISSING` |
| `python3 -m json.tool` | 草稿 JSON 路径 | 格式化 JSON | rc≠0 → `E_SCHEMA` |
| `validators/validator.py` 的 `validate(dict)` | 判定 dict | `{status, missing}` | `missing` 非空 → `E_SCHEMA` |
| `python3 corpus_pipeline/evo_eval_record.py` | `--section --body --evaluator --verdict --blockers --findings --criteria-rev` | 判定记录路径与 rc | rc≠0 → `E_WRITE_GATE`；禁止手写替代 |
| 全量阅读（人工检查点） | 证据正文与 locator | 关系判定与理由 | 只读标题/摘要 → `E_EVIDENCE_TRUNCATED` |

说明：`validators/validator.py` 当前只强制校验 `project_id` / `document_id` / `version_id` 三项；完整字段由「验证」断言补齐。

## 执行步骤

1. **冻结输入**：登记 Claim、证据、正文路径、`body_sha256`、`criteria.rev`。必填缺失 → `CANNOT_AUDIT`，列出缺失项。
2. **独立性检查**：`evaluator.id` 不得为 self / lead / writer / author，也不得与 `manifest.writer` 同名。违反 → `E_INDEPENDENCE`，停止。
3. **枚举关系对**：每个 Claim 至少生成一条 binding；可一对多。无候选证据 → 生成 `relation=INSUFFICIENT`、`searched=[]` 的记录，不得省略。
4. **读全证据**：必须读到证据正文与 locator。只有标题、摘要、检索片段 → `INSUFFICIENT`，并记 `E_EVIDENCE_TRUNCATED`。
5. **判关系类别**：按下列判据逐对判定，理由必须引用证据原文与 Claim 原文：
   - `SUPPORT`：证据直接支持 Claim 的命题与范围，无附加条件
   - `PARTIAL_SUPPORT`：只支持部分、限定条件或较弱表述
   - `CONTRADICT`：证据与 Claim 在数值、事实或范围上冲突
   - `CONTEXT`：相关背景，不构成支持或反对
   - `INSUFFICIENT`：证据缺失、不可读、不可定位或只到摘要层
6. **强度标注**：`strength` 只能取 `direct` / `partial` / `none` / `contradicts` / `context_only`，并与 relation 对齐：SUPPORT→direct，PARTIAL_SUPPORT→partial，INSUFFICIENT→none，CONTRADICT→contradicts，CONTEXT→context_only。
7. **矛盾移交**：判为 `CONTRADICT` 的条目同时生成 conflict candidate（`status: pending_review`），交 conflict-detection；本 skill 不选值。
8. **覆盖检查**：`unbound_claims` 必须列出所有没有 SUPPORT/PARTIAL_SUPPORT 的 Claim；结论性 Claim 只有 INSUFFICIENT → blocker，一般陈述 → major。
9. **生成判定**：有 blocker → `FAIL`；输入缺失 → `CANNOT_AUDIT`；否则 `PASS`。PASS 时 blockers 必须为空。
10. **写判定**：走 `evo_eval_record.py`，保存 rc 与返回路径。rc≠0 → `E_WRITE_GATE`，修正后重跑。

## 输出

判定经 `evo_eval_record.py` 落库；草稿 JSON 只作为命令参数。完整 schema 如下：

```json
{
  "schema_version": "2.0.0",
  "skill_id": "SK-09",
  "skill_name": "claim-evidence-binding-skill",
  "project_id": "PROJ-001",
  "document_id": "DOC-001",
  "version_id": "V3",
  "evaluator": {"id": "reviewer-2", "role": "independent-auditor", "independence_attested": true},
  "artifact": {
    "path": "teams/write/ch03-demand.md",
    "section": "ch03-demand",
    "body_sha256": "8d4e2f6a0b1c3d5e7f9012345678abcd9e0f1a2b3c4d5e6f708192a3b4c5d6e7"
  },
  "criteria": {"profile": "gov-feasibility-304", "rev": "R1-R7+P1-P6@v2"},
  "verdict": "FAIL",
  "counts": {"claims_checked": 8, "bindings": 11, "blockers": 1},
  "bindings": [
    {
      "id": "B-003",
      "claim_id": "C-04",
      "evidence_id": "E-11",
      "relation": "CONTRADICT",
      "strength": "contradicts",
      "rationale": "Claim 写在校生 12,000 人；证据表写 2024 年在校生 9,800 人。",
      "claim_location": {"section": "ch03-demand", "paragraph": 2, "line": 18},
      "evidence_location": {"path": "inputs/edu-stats.md", "line": 44, "quote": "2024 年在校生 9,800 人"},
      "conflict_candidate": {"status": "pending_review", "adjudicated": false}
    }
  ],
  "unbound_claims": [],
  "cannot_audit": [],
  "read_only_attestation": {"edited_report": false, "adjudicated_conflict": false, "self_approved": false}
}
```

**好例输出**：每条 binding 都有 Claim 位置、证据位置、证据原文、判定理由；`CONTRADICT` 只生成待审候选，不填「哪个对」。

**失败输出示例**：`{"relation": "SUPPORT", "rationale": "标题提到同一指标"}` —— 只有标题、无正文、无 locator，必须改为 `INSUFFICIENT`。

## 失败与修复

| 现象 | 错误码 | 修复动作 |
|---|---|---|
| Claim、证据或正文缺失 | `E_INPUT_MISSING` | 输出 `CANNOT_AUDIT`，列出缺失路径 |
| evaluator 与作者同名或自评 | `E_INDEPENDENCE` | 拒绝出判定，换独立 evaluator |
| 证据只有标题/摘要/检索片段 | `E_EVIDENCE_TRUNCATED` | 判 `INSUFFICIENT`，列出已检索位置，不拔高 |
| 证据无 locator | `E_LOCATOR_MISSING` | 判 `INSUFFICIENT` 并记 major；补 locator 后重判 |
| 同一对出现两个互斥关系 | `E_AMBIGUOUS_RELATION` | 取更保守关系（INSUFFICIENT 或 CONTEXT）并写明理由；不得择高 |
| 想替冲突选值 | `E_ADJUDICATION_FORBIDDEN` | 只留在 `conflict_candidate.pending_review`，交 conflict-detection |
| 判定 JSON 缺字段或枚举越界 | `E_SCHEMA` | 按 schema 修正；relation/strength 只能取枚举值 |
| 写判定脚本 rc≠0 | `E_WRITE_GATE` | 修正参数后重跑；禁止手改落库文件 |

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
REL = {"SUPPORT", "PARTIAL_SUPPORT", "CONTRADICT", "CONTEXT", "INSUFFICIENT"}
STR = {"direct", "partial", "none", "contradicts", "context_only"}
errs = []
if d.get("verdict") not in ("PASS", "FAIL", "CANNOT_AUDIT"): errs.append("verdict")
if not re.fullmatch(r"[0-9a-f]{64}", str(d.get("artifact", {}).get("body_sha256", ""))): errs.append("body_sha256")
if d.get("read_only_attestation", {}).get("self_approved") is not False: errs.append("self_approved")
for b in d.get("bindings", []):
    if b.get("relation") not in REL: errs.append("relation")
    if b.get("strength") not in STR: errs.append("strength")
    if not b.get("claim_location") or not b.get("evidence_location"): errs.append("binding_without_location")
    if b.get("relation") == "CONTRADICT" and b.get("conflict_candidate", {}).get("adjudicated") is not False: errs.append("adjudicated")
if d.get("unbound_claims") is None: errs.append("unbound_claims")
print("PASS" if not errs else "FAIL:" + ",".join(sorted(set(errs))))
sys.exit(0 if not errs else 1)
PY
```

fail-closed 条件：

- `relation` 或 `strength` 越界 → 失败
- 任一 binding 缺 Claim 或证据位置 → 失败
- `CONTRADICT` 带 `adjudicated: true` → 失败
- `body_sha256` 非 64 位十六进制 → 失败
- `verdict=PASS` 且存在 blocker 或 `unbound_claims` 非空 → 失败

## 例子

**好例**：Claim「2024 年在校生 12,000 人」对证据「2024 年在校生 9,800 人」。判 `CONTRADICT`，两侧位置与原文都写清，只生成 `pending_review` 冲突候选，不选值。

**反例**：证据标题是《学校基本情况》，正文没读到，就判 `SUPPORT`；或为了让结论通过，把「部分年份」的证据标成 `direct`。前者是假支持，后者是拔高，二者都会污染后续审核。

## 变更记录

- 2.0.0：按契约模板补齐触发/输入/工具/步骤/输出/失败/验证/例子；加入只读纪律、`body_sha256` 位置绑定与关系枚举断言。
