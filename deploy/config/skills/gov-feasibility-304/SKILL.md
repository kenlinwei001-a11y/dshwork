---
name: gov-feasibility-304
description: "通用政府投资类可研的 304-2023 法定基准与审核口径。触发：需要读大纲/说明、判法定覆盖、抽取与审核共用 criteria profile、把领域包挂到通用基准上。不适用：具体领域条文（由领域扩展提供）、写正文、替代独立审核。"
version: "1.0.0"
---

# gov-feasibility-304 · 通用政府投资可研基准

只提供 **304 号文通用大纲与说明** 的读取、覆盖判据和 criteria profile；不写正文，不裁决，不替代独立审核。领域 skill（如高校科研用房）通过 `extends: gov-feasibility-304` 追加领域条文，不得复制通用规则。

## 何时使用 / 不适用

**使用**

- 抽取/审核需要确认本节在 304 大纲中的法定位置与应覆盖项
- 需要把 `criteria.profile` 固定为 `gov-feasibility-304` + `rev`
- 需要把领域包挂到通用基准，避免领域包冒充通用标准

**不使用**

- 具体领域（高校科研用房/实验室）的建标、学科面积等条文 → 领域扩展
- 写正文 → writing-core/chXX
- 出 PASS/FAIL 判定 → 独立审核专家
- 修改大纲/说明原文

## 输入

| 输入 | 必填 | 来源/路径 | 校验 |
|---|---|---|---|
| 304 大纲原文 | 是 | `standards/发改投资规2023-304号-可研通用大纲.md` | 文件非空；`shasum -a 256` 记录 |
| 304 大纲说明 | 是 | `standards/发改投资规2023-304号-大纲说明.md` | 文件非空；`shasum -a 256` 记录 |
| 目标章节/节号 | 是 | 调用方传入 `section` | 能在大纲中定位；定位不到 → `E_SECTION_NOT_FOUND` |
| 领域扩展（可选） | 否 | `extends` 的领域 skill | 只能追加，不得覆盖通用 blocker |
| 待判正文 | 审核时必填 | `teams/write/<sec>.md` BODY | hash 与 artifact 一致 |

## 工具与命令

| 工具/命令 | 参数 | 返回 | 失败 |
|---|---|---|---|
| `shasum -a 256` | 大纲/说明/正文路径 | 64 位摘要 | 文件缺失 → `E_INPUT_MISSING` |
| `python3 skills/verify_legal_coverage.py --strict` | 项目根 | 覆盖检查结果 | rc≠0 → `E_COVERAGE` |
| `python3 scripts/verify_index.py` | `STAGING-writing-core` | 章节/sections/hash 校验 | rc≠0 → `E_INDEX` |
| `python3 corpus_pipeline/evo_eval_record.py` | 判定参数 | 判定记录 | rc≠0 → `E_WRITE_GATE` |

## 执行步骤

1. 冻结大纲/说明 hash 与 `criteria.rev`；缺失则 `CANNOT_AUDIT`。
2. 按 `section` 从大纲读出“本节应覆盖项”，不得拿模板、骨架、历史报告代替大纲。
3. 若领域扩展存在，先应用通用规则，再追加 `extends` 条文；领域条文不得降低通用 blocker。
4. 产出 criteria profile：

```json
{
  "profile": "gov-feasibility-304",
  "rev": "R1-R7+P1-P6@v2",
  "outline_sha256": "...",
  "explanation_sha256": "...",
  "covers": ["..."],
  "blockers": ["..."],
  "domain_extension": "none | <skill-name>@<version>"
}
```

5. 交审核/抽取使用；不改写原文，不写报告结论。

## 输出

- criteria profile JSON（路径由调用方指定）
- 覆盖项清单与 blocker 清单
- 领域扩展声明（若有）
- 不输出正文、不输出 verdict

## 失败与修复

| 现象 | 错误码 | 修复动作 |
|---|---|---|
| 大纲/说明缺失 | `E_INPUT_MISSING` | 停，补原文；不得用记忆替代 |
| 节号定位不到 | `E_SECTION_NOT_FOUND` | 核对大纲版本与节号；不猜 |
| 覆盖检查失败 | `E_COVERAGE` | 按 `verify_legal_coverage.py` 的缺失项补 skill/项目配置 |
| 领域包覆盖通用 blocker | `E_DOMAIN_OVERRIDE` | 拒绝；领域只能追加 |
| 用历史报告代替大纲 | `E_WRONG_BASIS` | 删除该依据，回大纲原文 |
| 判定写入失败 | `E_WRITE_GATE` | 修正参数/内容后重跑，禁止手改记录 |

## 验证

```bash
shasum -a 256 standards/发改投资规2023-304号-可研通用大纲.md
python3 skills/verify_legal_coverage.py --strict
python3 scripts/verify_index.py
```

fail-closed：任一 hash 缺失、节号定位不到、领域包覆盖通用 blocker → 不产出 criteria profile。

## 例子

- 好例：审核 4.2 时，从大纲读出选址/要素保障覆盖项，profile 记录两侧 hash，领域扩展 `none`。
- 坏例：拿一份历史可研的章节标题代替大纲，或让高校科研用房领域包覆盖“法定节缺失”通用 blocker。
- 边界例：节号只存在于领域扩展、不在通用大纲 → 标记 `domain_only`，不得算通用法定节。
