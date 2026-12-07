---
name: report-closeout
description: "可研章节/全篇交付后的收尾。触发：完成一章或全篇、准备进入下一项目/下一轮时，需要归档证据、记录 claim 状态、未裁决冲突、缺失 warrant、审批意见、对比上次同类项目、检查 skill/工具腐化。不适用：写正文、审核判定、改数据、发布。"
version: "1.0.0"
---

# Report Closeout · 可研项目收尾

不写正文，不改数据，不判定。  
它把一次可研任务的**论证决策和经验**留下来。

## 何时使用 / 不适用

**使用**

- 一章完成、audit/approve 后
- 全篇 build/交付后
- 项目暂停/放弃，需要记录原因
- 发现重复问题、旧 skill/旧工具/旧节号腐化

**不使用**

- 正文未完成、未 checkpoint
- 需要改正文/改判定
- 文章发布归档（本 skill 不处理公众号/Notion）
- 每节都做（默认章/全篇；只有人改/blocker/收口节才做节级）

## 输入

| 输入 | 必填 | 来源 | 校验 |
|---|---|---|---|
| project / scope | 是 | 调用方 | section/chapter/report |
| checkpoint | 全篇必填 | `report_status` | 真实 commit id |
| build | 全篇必填 | `report_build` | manifest/outputs |
| `_argument` / `_readiness` | 章必填 | 项目目录 | 存在且 validator PASS |
| audit/approve 状态 | 章/全篇 | evaluations/section_state | 无则 status 不得 complete |
| 未解决 findings | 是 | self_check/audit_precheck/audit | blocker/major 未闭环要记录 |
| 上次同类 closeout | 否 | `_closeout/_report.json` 或调用方指定 | 用于对比复盘 |

## 工具与命令

| 工具/命令 | 参数 | 返回 | 失败 |
|---|---|---|---|
| `report_status` | project | HEAD/commits | 无 HEAD → needs_followup |
| `report_build` | project | outputs/errors | build 失败 → needs_followup |
| `argument_check.py` | brief/revision | rc | 失败 → closeout blocked |
| `readiness_check.py` | readiness | rc | 失败 → closeout blocked |
| 文件读取 | `_selfcheck`/`_audit`/`_closeout` | findings/旧复盘 | 缺失 → 记缺口 |

## 执行步骤

1. 确认 scope 和状态：`complete|needs_followup|blocked`。
2. 读 checkpoint/build/argument/readiness/audit/未闭环 findings。
3. 记录 claim 状态：
   - supported / partial / gap / conflict / not_applicable
   - 哪些结论被降级/禁止
   - 哪些 warrant 缺失
4. 记录未裁决冲突、假设、客户确认项、责任方/阶段。
5. 对比复盘：
   - 这次和上次同类项目有什么不同？
   - 上次 closeout 的改进这次验证了吗？
   - 哪些问题重复出现？
6. 技能腐化检查：
   - agent 是否绕过某个 skill？
   - 工具/路径/字段是否变化？
   - 用户是否纠正了 skill 假设？
   - 旧节号/旧描述/旧工具表是否还在？
7. 写 `_closeout/<chapter>.json` 或 `_closeout/_report.json`。
8. 跑 `closeout_check.py validate`；rc≠0 → 修。

## 输出

```json
{
  "schema_version": "1.0.0",
  "project": "ch5-e2e",
  "scope": "chapter",
  "chapter": "5",
  "status": "complete",
  "checkpoint": "c-...",
  "build": {"ok": true, "errors": []},
  "claims": [
    {"claim_id": "C1", "status": "supported", "allowed_conclusion": "..."},
    {"claim_id": "C2", "status": "partial", "missing_warrant": "..."}
  ],
  "unresolved": {
    "conflicts": [],
    "gaps": [],
    "assumptions": [],
    "client_confirmations": []
  },
  "contrastive": {
    "previous_task": "...",
    "difference": "...",
    "previous_improvement_verified": true,
    "repeat_patterns": []
  },
  "staleness": [
    {"skill": "ch05-scheme", "signal": "旧节号仍在", "action": "record|fix|none"}
  ],
  "memory_decisions": [
    {"target": "docs|skill|local-memory", "decision": "...", "reason": "..."}
  ],
  "next_actions": [],
  "created_at": "ISO-8601",
  "created_by": "agent:<id>"
}
```

规则：

- `status=complete` 必须有 checkpoint；全篇必须有 build.ok
- 有 blocker/重大未闭环 → needs_followup/blocked
- `staleness` 每条必须有 skill/signal/action
- closeout 不改正文；只写 `_closeout/` 和可选 archive
- 对比复盘不得只写“总体顺利”，必须有 previous/difference/repeat_patterns

## 失败与修复

| 现象 | 错误码 | 修复动作 |
|---|---|---|
| complete 但无 checkpoint | `E_CHECKPOINT_MISSING` | 先 report_checkpoint 或改 needs_followup |
| 全篇 build 失败 | `E_BUILD_FAILED` | 记录错误，不得 complete |
| claim 状态缺失 | `E_CLAIM_MISSING` | 回 brief/revision 取 claim 清单 |
| 冲突未记录 | `E_CONFLICT_UNRECORDED` | 从 get_conflicts/readiness 补 |
| 无对比复盘 | `E_CONTRASTIVE_MISSING` | 找上次同类 closeout 或写“首次无基线” |
| 腐化信号无 action | `E_STALENESS_ACTION` | 记 record/fix/none |
| 想改正文 | `E_EDIT_FORBIDDEN` | closeout 不改正文 |

## 验证

```bash
python3 $HOME/.agents/skills/writing-core/scripts/closeout_check.py validate <closeout.json>
```

fail-closed：

- complete 无 checkpoint
- 全篇 build 失败
- claims 为空
- 无 contrastive
- staleness 缺 action
- 出现正文修改声明

## 例子

**好例**：

```text
scope=chapter 5
status=needs_followup
checkpoint=c-...
claims: C1 supported, C2 partial（warrant 缺失）
unresolved.conflicts: 基底面积 7200 vs 7642.54
contrastive.previous_task: 上一学校项目
difference: 本次新增地源热泵
repeat_patterns: ["P-id 不足在 5.2 重复出现"]
staleness: [{"skill":"ch05-scheme","signal":"仍写旧 GAP 节号","action":"fix"}]
next_actions: ["补 5.2 P-id", "核对基底面积", "修 ch05 节号"]
```

**坏例**：

```text
status=complete
claims=[]
contrastive={}
staleness=[]
```

问题：无 claim、无复盘、无腐化检查；helper 必须拒绝。
