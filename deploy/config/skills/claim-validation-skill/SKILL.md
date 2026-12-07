---
name: claim-validation-skill
description: "触发：已有 Claim、证据与相关事实，需要判断结论站不站得住、时间口径是否自洽、事实依赖是否闭合、推理是否完整、语义是否过宽或越界。不适用：改写 Claim、裁决冲突、写正文、自我批准。只读审核，不改稿。"
version: "2.0.0"
---

# Claim Validation Skill

SK-12 · 只读审核能力。输出问题、位置与依据，不产出改写。

## 何时使用 / 不适用

**用在这里**

- 已有 Claim、支撑证据、相关事实（含时间口径），要逐条判「站不站得住」
- 要检查跨时点比较是否标注了时间口径
- 要检查数值/论断是否绑定事实节点，或有「算式派生 + 输入」
- 要找出「所有/均/不低于/等于」等量词造成的语义过宽或越界

**不要在这里用**

- 改写 Claim 文本、润色、补写 → 写作 skill
- 判定两个冲突值哪个对 → 由 conflict-detection 登记待审，交人工裁决
- 从原始文档重新抽取事实 → 抽取组 skill
- 批准报告通过、覆盖 blocker、替代独立复核 → 审核专家，且不得自评

**只读纪律**

- 只读客户输入、待判正文、历史同节、大纲原文、大纲说明；不读解析侧交付包、交接包、模板、其他节正文。
- 不写 `teams/write/<sec>.md`，不改图谱，不删除任何对象，不新增来源。
- 本 skill 只报告问题与修复方向，修复由写作方执行。

## 输入

| 输入 | 必填 | 来源/路径 | 校验 |
|---|---|---|---|
| 待判 Claim 集 | 是 | 调用方提供，含 `claim_id` / `text` / `locator` | `claim_id` 唯一；每条有 locator |
| 候选证据集 | 是 | 客户输入或证据表，含 `evidence_id` / `path` / `locator` | 缺 locator → `E_LOCATOR_MISSING` |
| 相关事实与时间口径 | 是 | 客户输入节点或行，含 `fact_id` / `as_of` | 跨时点比较必须有 `as_of` |
| 待判正文 | 是 | `teams/write/<sec>.md` 的 BODY 区间 | `shasum -a 256` 与 `artifact.body_sha256` 一致 |
| criteria profile | 是 | 由 `gov-feasibility-304` 提供，含 `rev` / `rules` / `blocker` | `profile` 与 `rev` 非空 |
| 历史报告同节 | 否 | 调用方指明，只比形与文体 | 不得用于判事实真伪 |
| 304 大纲与说明原文 | 是（仅大纲符合性项） | 调用方提供原文路径 | 原文非空；不得用模板或骨架替代 |

## 工具与命令

| 工具/命令 | 参数 | 返回 | 失败 |
|---|---|---|---|
| `shasum -a 256` | 正文路径 | 64 位十六进制摘要 | 文件缺失 → `E_INPUT_MISSING`；不一致 → `E_BODY_HASH_MISMATCH` |
| `python3 -m json.tool` | 草稿 JSON 路径 | 格式化 JSON | rc≠0 → `E_SCHEMA` |
| `validators/validator.py` 的 `validate(dict)` | 判定 dict | `{status, missing}` | `missing` 非空 → `E_SCHEMA` |
| `python3 corpus_pipeline/evo_eval_record.py` | `--section --body --evaluator --verdict --blockers --findings --criteria-rev` | 判定记录路径与 rc | rc≠0 → `E_WRITE_GATE`；禁止手写判定记录替代 |
| 最小复算（手算或调用方脚本） | 输入值 + 算式 | 实算结果 | 无输入或无算式 → 记 `cannot_audit`，不猜值 |

说明：`validators/validator.py` 当前只强制校验 `project_id` / `document_id` / `version_id` 三项；完整判定字段由本 skill 的「验证」断言补齐。不得因此跳过完整断言。

## 执行步骤

1. **冻结输入**：记录各输入路径、`section`、`body_sha256`、`criteria.rev`。任一必填缺失 → 输出 `CANNOT_AUDIT` 并列出 `missing`，不得继续判 PASS。
2. **独立性检查**：`evaluator.id` 不得为 self / lead / writer / author，也不得与 `manifest.writer` 同名；写入 `independence_attested: true`。违反 → `E_INDEPENDENCE`，停止。
3. **建 Claim 清单**：逐条登记 `claim_id`、原文、locator。无 locator → 记 major `E_LOCATOR_MISSING`，该项不得判 PASS。
4. **证据支持**：逐条映射证据。无证据 → 该条 `R4/P1` 判 fail；结论性 Claim 无证据按 blocker，一般陈述按 major。只有标题或摘要 → 记 INSUFFICIENT，不拔高为 SUPPORT。
5. **时间一致性**：比较 Claim 的 `as_of` 与事实时间口径。跨时点未标 → fail；同一事实两个时点混用 → blocker。时点未知 → 该项 `cannot_audit`，记 `E_TIME_SCOPE_UNKNOWN`。
6. **事实依赖与数值绑定**：每个数值要么绑定事实节点，要么标「算式派生（算式 + 输入值）」。出现他项目真值、编造值 → blocker。无法回溯 → `E_BASIS_MISSING`。
7. **推理完整性**：每条「关系」结论必须给出推演路径（节点→规则→输出，或节点→引用节）。只写「文字看起来一致」→ major。路径断在缺失节点 → 记 dangling major，不补造。
8. **语义范围**：量词、范围、比较级逐条对照依据原文。把局部事实写成法定要求、把行业惯例写成规范要求 → blocker；表述过宽但仍可收敛 → major。此项为人工检查点，必须贴出依据句原文。
9. **汇总判定**：有 blocker → `FAIL`；输入缺失 → `CANNOT_AUDIT`；否则 `PASS`。PASS 时 blockers 必须为空。
10. **写判定**：走 `evo_eval_record.py`，保存命令、rc 与返回路径。rc≠0 → `E_WRITE_GATE`，修正参数或内容后重跑，禁止手改记录。

## 输出

判定通过 `evo_eval_record.py` 写入；本地草稿 JSON 只作为 `--blockers` / `--findings` 参数，不作为交付物。完整 schema 如下：

```json
{
  "schema_version": "2.0.0",
  "skill_id": "SK-12",
  "skill_name": "claim-validation-skill",
  "project_id": "PROJ-001",
  "document_id": "DOC-001",
  "version_id": "V3",
  "evaluator": {"id": "reviewer-2", "role": "independent-auditor", "independence_attested": true},
  "artifact": {
    "path": "teams/write/ch04-site.md",
    "section": "ch04-site",
    "body_sha256": "3f2c9a1d4b5e6f708192a3b4c5d6e7f8091a2b3c4d5e6f708192a3b4c5d6e7f8"
  },
  "criteria": {"profile": "gov-feasibility-304", "rev": "R1-R7+P1-P6@v2"},
  "verdict": "FAIL",
  "counts": {"claims_checked": 12, "failed": 1, "blockers": 1},
  "findings": [
    {
      "id": "F-001",
      "criterion": "R4",
      "severity": "blocker",
      "status": "fail",
      "claim_id": "C-07",
      "location": {"section": "ch04-site", "paragraph": 5, "line": 63, "quote": "场地北侧挡土墙高度约 6m"},
      "basis": {"source": "customer_input", "path": "inputs/site-survey.md", "line": 18, "quote": "挡土墙高度未见实测记录"},
      "message": "正文给出具体高度 6m，客户输入无此值，属静默填充。",
      "fix_direction": "改为显式缺值或由客户补充实测值；不得保留具体数。"
    }
  ],
  "cannot_audit": [],
  "read_only_attestation": {"edited_report": false, "adjudicated_conflict": false, "self_approved": false}
}
```

## 失败与修复

| 现象 | 错误码 | 修复动作 |
|---|---|---|
| 正文、客户输入或大纲缺失 | `E_INPUT_MISSING` | 输出 `CANNOT_AUDIT`，列出缺失路径；不得用模板或记忆补齐 |
| evaluator 是作者或与本轮写作同名 | `E_INDEPENDENCE` | 拒绝出判定，要求换独立 evaluator |
| 判定前后正文哈希变化 | `E_BODY_HASH_MISMATCH` | 从步骤 1 重跑；旧判定作废 |
| Claim/证据没有 locator | `E_LOCATOR_MISSING` | 记 major；补 locator 后重判，不得只写「总体良好」 |
| 判定 JSON 缺字段或格式错 | `E_SCHEMA` | 按输出 schema 修正后重跑 |
| 写判定脚本 rc≠0 | `E_WRITE_GATE` | 修正参数或 blockers；禁止手改落库文件 |
| 找不到依据句 | `E_BASIS_MISSING` | 该项记 `cannot_audit`，不判 PASS，不编依据 |
| 想替冲突选值 | `E_ADJUDICATION_FORBIDDEN` | 转 conflict-detection，只登记待审 |
| 想直接改正文 | `E_EDIT_FORBIDDEN` | 只给 `fix_direction`，交写作方修改 |

## 验证

```bash
# 1) 正文哈希：rc=0，且结果等于 artifact.body_sha256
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
if d.get("verdict") == "PASS" and any(f.get("severity") == "blocker" for f in d.get("findings", [])): errs.append("pass_with_blocker")
for f in d.get("findings", []):
    if not f.get("location") or not f.get("basis"): errs.append("finding_without_location_or_basis")
print("PASS" if not errs else "FAIL:" + ",".join(errs))
sys.exit(0 if not errs else 1)
PY
```

fail-closed 条件：

- `body_sha256` 不是 64 位十六进制 → 失败
- `verdict=PASS` 但 findings 里有 blocker → 失败
- 任一 finding 缺 `location` 或 `basis` → 失败
- `edited_report` / `self_approved` 不为 `false` → 失败
- 任一必填输入缺失 → 只能是 `CANNOT_AUDIT`，不得 PASS

## 例子

**好例**：Claim 写「场地北侧挡土墙高度约 6m」，客户输入只有「未见实测记录」。输出 blocker，`location` 指向第 5 段第 63 行，`basis` 指向客户输入第 18 行，`fix_direction` 要求改缺值或补测。判定 `FAIL`。

**反例**：只写「共检查 12 条，总体良好，建议通过」，没有 claim_id、没有行号、没有依据；或把「客户没记录」解释成「可引用行业惯例 6m」。前者无法复核，后者是编造，直接 blocker。

## 变更记录

- 2.0.0：按契约模板补齐触发/输入/工具/步骤/输出/失败/验证/例子；加入只读纪律、`body_sha256` 位置绑定与 fail-closed 断言。
