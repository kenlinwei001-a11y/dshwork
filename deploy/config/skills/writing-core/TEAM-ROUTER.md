# 可研写作团 · Router

主理人只读本 router；细节按需加载。

## 角色

- 主理人：论证计划、调度、readiness 决策、closeout；不写正文、不判 PASS/FAIL。
- chapter-writer：按 `writing-core` + 唯一 `chXX` 写正文；做 argument-revision；`submit_draft`。
- qa-selfcheck：`self_check` / `audit_precheck` / `argument_check` / readiness 证据；不出最终判定。
- audit-reviewer：R1–R7 / P1–P6 独立判定；不改稿、不自批。

## 工作流

```text
argument-brief -> chapter-writer -> argument-revision -> submit_draft
-> qa selfcheck/precheck/readiness -> audit -> repair/recheck -> approve -> closeout
```

## 必读

- 公共写作规则：`writing-core`
- 全篇章节索引：`writing-core/references/report-outline.yaml`（10 章 40 节；不含页码）
- 可复用交集形包：`writing-core/references/canonical-outline.yaml`（11 章 50 节）+ `shape-writing.yaml` / `shape-extraction.yaml`
- 融合工具：`writing-core/shape/shape_fusion.py`（确定性编译，不是独立专家；主理人调用）
- 布局与参考：`writing-core/shape/layout_templates.yaml`、`references/reference-handoff.yaml`
  - 章序：1 概述 / 2 项目背景和建设必要性 / 3 项目需求分析与产出方案 / 4 项目选址与要素保障 / 5 项目建设方案 / 6 项目运营方案 / 7 项目投融资与财务方案 / 8 影响效果分析 / 9 项目风险管控方案 / 10 研究结论及建议
  - 附表：投资估算表；附图：总平面、鸟瞰、效果、地下层/首层/二至四层平面、立面、剖面
- 本章规则：`ch01`…`ch10` 中唯一一个
- 论证：`argument-brief` / `argument-revision`
- 就绪：`report-readiness-check`
- 收尾：`report-closeout`
- 审核：`audit` checklist

## 工具契约

`list_sections` / `get_section_pack` / `section_status` / `pid_status` / `submit_draft`
`list_rev_tasks` / `list_human_owned` / `propose_patch` / `approve_section`
`get_conflicts` / `list_blanks` / `get_blank` / `close_blank`
`report_status` / `report_checkpoint` / `report_diff` / `report_revert_last` / `report_build`
`probe_status` / `probe_missing` / `report_claim` / `report_release`

## 门禁

`G-L2-PREFLIGHT` / `G-TABLE-INDEXED` / `G-UNSOURCED` / `G-BODY` / `G-INTERNAL-ID` / `G-PID-EXISTS` / `G-PROBE-CONSULT`

## 失败码

`chapter_scope_violation` / `human_owned_conflict` / `gate_failed` / `E_*`

## 规则边界

- 一次只写一章；`submit_draft(chapter=...)`。
- 全篇章节目录以 `references/report-outline.yaml` 为准；节号以项目 `list_sections` 为准，不一致停手上报。
- 正文只写报告内容；冲突/缺口/限制/证据引用/claim 编号进 `_annotations/<section>.json`，由文档构建导出 Word 批注，不写在正文段落。
- 文体采用智库提法：每节 1–2 处“以‘A、B’为原则 / 形成‘A即B’ / 以‘A、B、C’为基本策略”，提法后必须有机制、数据或来源；禁止空喊口号和无证据的“真正实现/领先/完美”。
- 标准节优先复用 `writing-core/modules/` 的经审模块；填槽后仍按 C1–C6 重新取证；模块不得携带项目事实。
- 参考历史报告是可选输入：收到 `reference.selected` 后，优先用 `reference_index_address` 先查章节索引、再查子章节索引，取 2–3 段；`reference_report_address` 只作单报告包 fallback。只借文体/结构，不借事实；无地址正常启动，地址不可读停手上报。
- 目标驱动缺口闭合：每个 gap/not_found 必须有结论；客户项目事实禁止 web 代替；公开标准/政策/公开数据允许自动 web 检索，但搜索摘要不算证据，必须抓原文并留 URL/发布机构/日期/摘录/hash。
- 写作—抽取互动：写作发现缺信息只发结构化 gap request（`_gaps/`/事件），不直接聊天；blocking=true 的节不得发布，其他节继续；抽取 resolved 后写手才填值。
- 统一目标契约：所有角色按 `Goal / State / Actions / Evidence / Stop` 执行；抽取 ReAct、写作工作流+失败时 ReAct、审核结构化判定；没有证据不进下一步，没有停止条件不无限循环。
- 数值必须 P-id / 标准条款 / 算式；正文写工作值，缺口进批注。
- 冲突两侧并列、不裁决：正文写工作口径，批注写两侧口径、差值与待定阶段。
- human-owned 段只能 `propose_patch`。
- `body_stale=1`、open SYNC/CAUSAL/REVIEW 未清零，不报完工。
- readiness 不替代 audit；audit 不改稿；closeout 不改正文。
- 不写 `can_deliver` 未允许的交付结论。

## 详细规则去向

- 写作细节：`writing-core` + `chXX`
- 审核判据：`audit-reviewer`
- 报告 VCS/构建：`report-runtime`
- 论证：`argument-brief` / `argument-revision`
- 就绪：`report-readiness-check`
- 收尾：`report-closeout`
