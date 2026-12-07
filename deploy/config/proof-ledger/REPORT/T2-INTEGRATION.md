# T2 · Runtime 接线（P0）

## 已完成

1. `submit_draft` 增加 proof gate：
   - 项目存在 `.proof-ledger/ledger.jsonl` 时才启用；
   - `.proof-ledger/mode` = `observe` / `warn` / `block`；
   - `block` 且 debt>0 → 返回 `proof_gate_failed`，不写正文；
   - `warn` 且 debt>0 → 正常提交，附 `PROOF-LEDGER` advisory；
   - `observe` 只记录，不改变交稿。
2. `proof_ledger.py`、`proof_section.py`、`proof_log.py` 已进
   `writing-core/scripts`（live + deploy config）。
3. `writing-core/SKILL.md` 增加 Runtime proof ledger 协议：
   - 开工 `seed`；
   - 每子节写 `_proof/<节>-claims.json` 并 `append`；
   - 交稿前 `gate`；
   - claim 必须带 evidence/calc/standard/gap。
4. 团队 revision 已重发为 `rev-e03bc5fa611d`，preset
   `wd-exp-expert-f48bfcb333a4-15610508843d`。
5. 远端提交 `d6adcde2d2`。

## 实测（临时 openbox 项目）

```text
proof_log seed --mode observe
submit_draft -> ok=True
mode=warn  -> submit ok=True, gate_advisories +1
mode=block -> submit ok=False, error=proof_gate_failed, proof_debt=14.5
proof_log append (runtime claim) -> debt 14.5 -> 13.5, Q 0.92328 -> 0.928947
```

说明：gate 在 `submit_draft` 写正文之前执行；block 模式不会覆盖正文。

## 未完成

- live 项目尚未 seed `.proof-ledger`，也未重启 preview 服务，所以当前 live
  的 shape server 仍运行旧 `_core`；下次重启后才会启用 gate。
- chapter-writer 的 LLM 还没有在真实会话里按协议写 `_proof` claims；
  目前只验证了 CLI 与 gate 行为。
- 39 节 baseline、变异召回、workflow 上下文投影仍是下一阶段。

## live observe seed（2026-12-07 15:23）

- 已对 live `loop-将台乡` 的 5.3 / 7.1 生成 `.proof-ledger`，mode=`observe`；
- seed 前后 `报告上下文.db`、`teams/write/5.3.md`、`7.1.md` 哈希一致；
- 当前 running shape server 仍是旧 `_core`，需下次重启后才执行 observe gate。

## 变异测试（评测器自检）

`TESTS/test_mutations.py`：5/5 PASS

- claim supported 但无支持边；
- evidence resolved=false；
- conflict disclosed=false；
- gap 缺 owner/stage；
- calc status=failed。

验收：`ACCEPT/a1.py` -> **130 / 130 True**。
