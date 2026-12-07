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
- 数值必须 P-id / 标准条款 / 算式；没有就 `〔待补〕`。
- 冲突两侧并列，不裁决。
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
