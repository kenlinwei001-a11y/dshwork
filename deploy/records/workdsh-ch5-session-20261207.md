# WorkDSH conversation record · 编写可研报告第五章

- Session: `session-f5ee5c59d611487daf16797e8d6a0930`
- Source: WorkDSH preview session/page through seq 628
- Scope: user and visible assistant text; reasoning/tool calls omitted; secrets redacted.

## 2026-12-07T17:00:25 · 用户

我上传的文件是可研报告第五章的项目信息，基于这个信息完成第五章可研报告的编写

---

## 2026-12-07T17:00:25 · 用户

<system-reminder>
The following workspace instructions may be relevant to your work. Use them as guidance when applicable. More specific instructions take precedence over broader ones. They do not override system, developer, or direct user instructions.

Instructions from: AGENTS.md

# DSH Desktop repository rules

This repository owns WorkDSH Web and Desktop. Desktop and Web consume the same exact official DSH published package version. Desktop binary dependencies and command-management helpers are extracted from checksum-locked official release installers.

## Git branch and release policy

- Keep exactly one long-lived product branch: the GitHub default branch, currently `main`. Do not maintain `main` and `master` as parallel product or release lines.
- Development and migration branches are temporary. Bring every accepted change back to the default branch through a reviewed pull request; verify required checks and that the intended commits are present there before treating the work as delivered.
- Create Desktop release tags and publish product artifacts only from commits reachable from the default branch. A successful build on a temporary branch is validation, not a release.
- After a temporary branch has been merged and its changes verified on the default branch, delete that temporary branch. Retain an unmerged branch only while its work is still under review; do not delete unique history.
- If the default branch is renamed, update GitHub settings, CI, website deployment, release triggers, and documentation together before removing the old branch.

## Prerequisites and setup

- Use Node.js `^22.19.0` or `>=24.0.0` and the root Yarn `4.18.0` release through Corepack.
- Install root dependencies with `corepack yarn install --immutable`.

## Build, run, and verify

- Start the desktop development workflow with `corepack yarn dev`.
- Build the desktop package with `corepack yarn build`.
- Run unit tests with `corepack yarn test`.
- Run type checking with `corepack yarn typecheck`.
- Run the complete headless gate with `corepack yarn check`.
- `apps/desktop/` is the only Desktop source and release workspace. Do not reintroduce a copied Beta package; optional release channels must build from this same source and pinned DSH version.
- The official release version locked in `upstream.json` is the single DSH version for the packaged WorkDSH Profile. Desktop source is an Electron carrier without direct DSH dependencies. A DSH upgrade is incomplete until `corepack yarn check:desktop-dsh-alignment`, the Desktop checks, and a packaged-runtime check pass. Default to the newest official stable DSH release after compatibility validation; use a pre-release only by explicit product decision. Do not tag a Desktop release while the version gate fails. The carrier must contain no second DSH installation.
- `apps/web/` owns Web launch, deployment and verification. Root `packages/` owns shared WorkDSH feature packages, and root `profiles/` owns composition. Its package manifests must declare the same exact DSH version as `upstream.json`; run `corepack yarn check:web-dsh-alignment` when either side changes. The Web workspace remains self-contained and does not import or modify the official source tree.

- `apps/desktop/` owns the Electron carrier, packaging, and release tests. DSH Host and Client code comes from the published official runtime Profile; WorkDSH features belong to the WorkDSH Profile packages.
- The Desktop workspace uses the root Yarn release with `nodeLinker: node-modules`. The nested `apps/web/` workspace retains its own pinned pnpm lockfile and package manager; run its commands from that directory. Do not install it into the root Yarn workspace.
- Keep presentation and WorkDSH feature changes in the Profile rather than adding a second Desktop Host or Client implementation.
- Keep graphical application launch explicit. Builds, typechecks, unit tests, and Loader smokes must remain headless-safe.

## Current authorized npm migration

- The user explicitly requires the latest published DSH release, currently `0.2.1-rc.5` (2026-10-30). Every actual DSH Host, Client and SDK npm package must use this same exact version. Web preview and Desktop preserve the complete native Conversation, using public Workspace/Layout APIs and only the narrowly authorized shared outer-frame patch below, without embedded custom conversation controls. Matching artifact hashes do not prove Desktop packaged-runtime acceptance; do not release Desktop until its runtime and UI checks pass.
- `upstream.json` separately locks each official binary archive's own version, URL, size and SHA-512. The explicitly locked macOS Intel archive remains the official `0.2.1-rc.4` archive solely for Node, pnpm, Python, Office assets and prebuilt command helpers, because no Intel `rc.5` archive is published. It must not supply DSH Host, Client or SDK packages. Preserve its original `runtime.json` and record the source accurately; do not relabel it as `rc.5` or implement an automatic fallback. Intel publication requires checks against its actual packaged x64 Resources, in addition to the common npm version gate.

## Personal and enterprise product boundary

- Personal Desktop, enterprise Desktop use one validated official DSH version and the same owned feature implementations. Preserve the complete official interface; never copy its settings, sidebar or right panel.
- Enterprise execution is Desktop-only: the official Host, Agent and tools run on the employee computer. Do not restore ECS member processes, a member gateway or remote session storage. Identity, storage, permissions and synchronization are explicit adaptations.
- There is one base Desktop installer. Enterprise account and collaboration plugins are installed explicitly, not shipped in the base runtime. Personal mode does not activate it. Projects are included in Desktop and Web. The server owns administration, authorization, collaboration data and model forwarding; collaboration activates only for authenticated enterprise members; personal mode must not activate it. Notifications and business applications remain optional external plugins.
- The administrator presets only the public backend origin in packaged `workdsh-config.json` via `WORKDSH_DEPLOYMENT_CONFIG`. Login credentials and model keys do not belong in this file.
- WorkDSH Admin owns accounts, organizations, authorization, audited member-visible conversation access and Spring AI internal model APIs. Members manually configure company API, internal Key, protocol and model catalog through official Custom Model API settings; personal providers can coexist. Do not restore enterprise model injection or synchronization.
- Preserve user-facing README content and organize new material in the corresponding sections. Development logs, raw acceptance evidence, credentials and generated packages are not submission content.

- Never clone, import or compile official DSH source as part of product builds. `upstream.json` locks published package versions and Desktop archive URLs, sizes and SHA-512 hashes. Extract only runtime dependencies, Office assets and prebuilt command helpers; do not carry a second official Electron application or DSH installation.

- Explicit user-authorized exception (Web preview 2026-10-30; Desktop packaging and release 2026-10-18): the user's latest-version and compatibility-adaptation authorization extends this same two-seam exception to official `0.2.1-rc.5`; both may apply the exact-version/checksum-locked `native-workbench-frame-patch` to restore the rightmost complete native Conversation. Only the two outer-frame seams may change; preserve original headers, views, Composer and right-sidebar owners. Fail closed on unknown bytes, verify the packaged result and keep exact rollback. Desktop release still requires actual packaged-runtime and UI acceptance; no other official file changes are authorized.

## Delivery regression gate

- Directory migrations must update scripts, CI working directories, test globs and deployment contexts together. Source-only moves are incomplete.
- Required plugin delivery must pass composition, archive dependency closure, installed runtime and actual UI checks. Builds alone are not acceptance.
- Shared feature changes must trigger Desktop and Web CI. Enterprise plugin installation never grants membership; authorization and inactive personal mode remain mandatory.
- Candidate handover requires actual packaged Desktop and backend operation results. Report missing acceptance explicitly; never call a candidate complete while required plugins or entries are missing.

</system-reminder>

---

## 2026-12-07T17:00:25 · 用户

Current runtime context. This snapshot supersedes earlier runtime-context snapshots.

Current working directory: "/Users/apple/workdsh/.test-runtime/preview/profiles/preview/workdsh-workbench-sources/99ba5ec22f08593c0e99949ea418d99188358c54b4c5e90bba34dc3c4ca6ad52".

Current DSH file policy: workspace-write. Any available operation enforced by the DSH file sandbox may modify files under the session workspace: "/Users/apple/workdsh/.test-runtime/preview/profiles/preview/workdsh-workbench-sources/99ba5ec22f08593c0e99949ea418d99188358c54b4c5e90bba34dc3c4ca6ad52". Some platform temporary areas may also be writable.

Approval policy: ask. Operations that require approval may ask through the configured answerers; without an available answerer, the request fails closed.

You are the Team Lead named "lead".
Use list_agents({}) to find your teammates and their names.
To message another teammate, use send_message({ target: "<teammate name>", message: "..." }).

Current DeepSeek Harness implementation checkout: "/Users/apple/workdsh/.test-runtime/preview/profiles/preview/".

Current DeepSeek Harness Web GUI URL: "http://127.0.0.1:18989".

---

## 2026-12-07T17:00:25 · 用户

Time sampled while preparing turn 1, step 1: 2026-12-07T17:00:25+08:00[Asia/Shanghai]
Browser time zone for this request: Asia/Shanghai. Interpret otherwise-unqualified dates and times in this zone.
Elapsed since the preceding model-visible message: unavailable.

---

## 2026-12-07T17:00:29 · 助理

I'll start by reading the uploaded source file and checking the team's current state.

---

## 2026-12-07T17:02:32 · 助理

Now I'll set up the chapter project workspace.

---

## 2026-12-07T17:08:34 · 用户

Background subagent 7cb73839-0cb1-4c3a-8c9b-2b0a73c7cda4 finished and will do no further work unless you send it more.
Its closing message:
**第一轮准备完成（未创建任何 `teams/write/` 文件，未跑检查脚本）。**

## 一、已读范围

| 文件 | 行数/大小 | 读取情况 |
|---|---|---|
| 写作规则-第五章.md | 113 行 | 全文（§1 骨架 / §2 格式 / §3 引用 / §4 冲突 / §5 计算链 / §6 禁用项 / §7 图件 / §8 自检 / §9 表号预分配） |
| 错误模式库.md | 102 行 | 全文（A 出处 / B 判定 / C 结构 / D 计算 / E 交付） |
| 源包/第五章_最小充分复写包.md | 921 行 | §1 骨架、§2 全局事实卡、§5 计算链 C01–C20、§6 图表、§7 禁用项、附表 A1–A25 全部读；§3.1–3.17 逐节读 |
| 运动员规则-20261204.md | 113 行 | 全文（额外纪律：派生允许加减乘除+算式+待确认三件套；禁用内部编号；表述强度对齐；冲突溯源四类 R1–R4） |
| gen/self_check.py、gen/audit_precheck.py、gen/check_helpers.py | — | 读过判定逻辑（决定正文写法，见第四节预警） |

## 二、节号↔段落↔表号映射（已建立）

| 节 | 复写包 | 关键附表 | 可用表号 | 图号 | 计算链 |
|---|---|---|---|---|---|
| 5.1 | 3.1＋2.1/2.3 | 全局事实卡 | 5-1～5-3 | 图5-1 | C01–C05 |
| 5.2 | 导语 | — | 不设表 | — | — |
| 5.2.1 | 3.2 | — | 5-4 | — | — |
| 5.2.2 | 3.3 | — | 5-5 | 图5-2～5-5 | — |
| 5.2.3 | 3.4 | A1 | 5-6、5-7 | — | — |
| 5.2.4 | 3.5 | A2、A3 | 5-8～5-11 | — | C05 |
| 5.2.5 | 3.6 | A4–A10 | 5-12～5-15 | — | C06–C09 |
| 5.2.6 | 3.7 | A11–A13 | 5-16～5-19 | — | C10 |
| 5.2.7 | 3.8 | A14–A22、A24 | 5-20～5-24 | 图5-6～5-10 | C11–C19 |
| 5.2.8 | 3.9 | A23 | 5-25～5-27 | — | — |
| 5.2.9 | 3.10 | — | 5-28 | — | — |
| 5.3 | 3.11 | — | 不设表 | — | — |
| 5.4 | 3.12 | — | 5-29 | — | — |
| 5.5 | 3.13 | — | 5-30 | 图5-11 | C20 |
| 5.6 | 3.14 | A25 | 5-31 | — | — |
| 5.7 | 3.15 | — | 不设表 | — | — |
| 5.8 | 3.16 | — | 不设表 | — | — |
| 5.9 | 3.17 | A25 | 5-32 | — | — |

## 三、`_argument/` 现状（第 2 项）

`PROJ/_argument/` 下**只有 `_spec.json`**，内容为 17 节的 `title / decision_question / authority`（5.1、5.2.1–5.2.9、5.3–5.9 齐全）。
**没有任何 `<节>.json` 的 claim/evidence/warrant 论证 brief。**
→ 我看到的节号清单：5.1 / 5.2.1 / 5.2.2 / 5.2.3 / 5.2.4 / 5.2.5 / 5.2.6 / 5.2.7 / 5.2.8 / 5.2.9 / 5.3 / 5.4 / 5.5 / 5.6 / 5.7 / 5.8 / 5.9（均仅 decision_question 级）。
→ brief 缺失时我按「`_spec.json` 的 decision_question → 复写包 §3.x 事实 → 计算链」自建论证骨架，只做事实层复写，`G-ARG-*` 按规则属主理人补，我不冒充。请确认是否等 brief 再开写。

## 四、三个问题

**(a) 5.2.4 必须两值并列的三处（都在 §3.5「技术等级与自然条件」表）**

1. **建筑结构安全等级**：结构节＝二级；报告其他位置另有一级 → 二级/一级并列，基础设计安全等级"同最终确认值"随之一并悬挂。
2. **人防**：结构节＝甲类防空地下室、核六级人员掩蔽；建筑节＝甲类一等人员掩蔽所、核5级 → 核六级/核5级并列（同时含"甲类防空地下室"与"甲类一等"的等级表述差异）。
3. **设计地震分组**：结构节＝第二组；报告其他位置＝第一组 → 第二组/第一组并列。
三处均须写差值表述＋"本节不裁决"＋责任方（施工图审查机构／人防主管部门／勘察设计单位）。禁用项 §7.7 明确"核5级与核六级、一级与二级、第一组与第二组不得同时作定值"。

**(b) 5.2.7「换热能力≠主机装机」对应的两组数**

- **第一组·地埋管换热能力（附表A14 口径）**：冬季 ≈1187kW（复算 180×150×36÷1000÷(1−1/4.5)×0.95≈1187；附表原值 1184kW，差约 3kW 待统一 COP 取值）、夏季 ≈1222kW（180×150×56÷1000÷(1+1/5.7)×0.95≈1222）。原文"1184W"是单位错误，禁止照抄。
- **第二组·主机装机（附表A15 / 表5-20）**：制冷 2×537＋3×520＝2634kW（÷2500≈105.36%）；供热计算投入 2×564＋2×360＝1848kW（÷1650＝112%）。
- 两者关系表述：换热能力是"地埋管侧可从岩土取/排的热量"，装机是"机组额定出力"，口径不同、不可互替；机组选型按第二组单独表达，第一组不得写成"供热能力1184kW 即装机"。

**(c) 5.9「含在施工内」与「公开招标」冲突的处理**

不并列、不择一暗定，按"并列两侧＋判据＋不裁决＋责任方"处理：

1. **表5-32 内**："重要设备""重要材料"两行的"招标方式"列**不写"公开招标"**，改写为「待确认：随施工总包采购（含在施工内）／单列公开招标」；"备注"列保留原文两侧表述；新增"状态／复核要求"列标"待确认"。
2. **正文**：说明这是采购边界问题而非格式问题——判据是「是否纳入工程总承包（施工总包）采购范围」与「单项合同估算金额是否达到现行必须招标限额」，两者确定后方能定方式；写"本节按…作为工作口径复写，最终以招标方案报批为准，**本节不裁决**"，责任方＝建设单位（招标代理机构复核）。
3. **金额留白不动**：单项合同估算金额全部为空，禁止按总投资分摊；表格保留"待建设单位提供"标记，并加"合计应与可研总投资及各专业合同口径一致"的校验说明。
4. **勘察行**：备注"低于招标限额"与金额空白并列，不能形成"不招标"结论，改写为"待补估算金额后按现行标准判断"。

## 五、两个必须先报的结构性预警

**预警1（影响全部 17 节的机检表现）：`报告上下文.db` 是空库——slots/materials/blanks/section_state 全部 0 行。**
`audit_precheck` 的 P4 静默填充＝「正文数字（≥3 位）在 materials＋基准原文里找不到，且同段 ±40 字内无表号/图号/标准号/文号」即 candidate-blocker。空库下**每一个正文数字都会被判"无出处"**。我在内存里用 `check_helpers.silent_fill_numbers` 实测了判定窗口（未落盘、未跑检查脚本）：

- "总建筑面积27428平方米，地上19200平方米，地下8228平方米。" → 3 条全部命中；
- "按表5-1，总建筑面积27428平方米，地上19200平方米，地下8228平方米。" → 0 命中；
- "19200÷24000＝0.80"（无表号）→ 仍命中；加表号后消失。

→ 结论：**每句含数字的话必须在其附近（≈40 字内）带「表5-x」「附表Ax」或标准号引用**，算式句同样要带。数字进 markdown 表格则不被扫描。这是写作措辞层面的硬约束，不是靠"数值正确"能过的。若主理人希望 P4 归零，需要先把复写包灌进 `materials`（属抽取侧/主理人职责，我不越界改库）。

**预警2：`C2数值P-id` 每节必报 major**（本项目不接 P-id），按规则 §8 属结构性已知项，不改正文，在交稿说明注明。
另外 `self_check.py` 的 registry 在本库报 `unavailable(no such column: gap_id)`——库表结构与脚本期望不符，属环境问题，我会如实记录在 `_repair` 复验段。

## 六、状态与请求

- 未创建 `teams/write/` 任何文件；未运行 `self_check.py` / `audit_precheck.py`；未改库、未改复写包。
- 附带发现：`teams/write/` 下目前无任何 `<节>.md`，仅有 `teams/write/_selfcheck/5.1.json` 与 `_audit/5.1.json`（试写一行"27428平方米"的痕迹，含 1 条 P4），说明 5.1 亦未正式落盘。
- 待主理人指令：①是否等 `_argument/<节>.json` brief 补齐再开写，还是按 `_spec.json`＋复写包自建论证骨架先写；②派批顺序（建议先 5.1＋5.2 导语，再按 5.2.5→5.2.7 计算密集节压后）；③是否先由主理人把复写包灌入 `materials` 以消除 P4 系统性误报。

---

## 2026-12-07T17:09:21 · 用户

Background subagent 7afb835f-8687-4c62-8e55-aaaf256f3656 finished and will do no further work unless you send it more.
Its closing message:
已完成第一轮准备（只读，未创建任何 `评估/` 文件，未触碰 `teams/write`）。以下为审核预设报告。

---

## 一、已读清单与工具证据

| 项 | 结果 |
|---|---|
| 写作规则 | 113 行；骨架/字数（5.2.7 约 3000–4000 字，±10%）/冲突句式/§5 C 链/§6 禁用 8 类/§7 图件/§9 表号预分配（5.2.7＝表5-20~5-24、图5-6~5-10）已读 |
| 错误模式库 | 102 行；A1–A5、B1–B4、C1–C4、D1–D3、E1–E3 已读，重点采用 C4（冲突披露）/D2（派生无算式）/D3（不闭合未披露）/E1（静默填充） |
| 复写包 | §3.8（5.2.7 全节，行 269–337）、§5（C01–C20，行 483–507）、§6（行 509–545）、§7（行 547–556）、附表A14–A24（行 746–907）已逐行读 |
| 14 项冲突清单 | **`gen/ch5_seed.py` 在仓库中不存在**（`find` 全库 0 命中）。14 项实际存于 `报告上下文.db` 的 `slots` 表 `status='conflict'`，`audit_precheck.py` 直接从 DB 读（第 65 行）。实测 14 行，其中 **5.2.7 占 3 项**：地源侧供热能力 1184kW/1187kW；地源热泵供热耗电 43.7万kWh/399645kWh；能源系统配电容量 909kW/997kW |
| 机检工具 | 脚本在 **ROOT/gen**（不在 PROJ/gen）。`--no-write` 试跑：`[checker 2026-12-07.1 \| registry 2026-12-05.1] 5.2.7: 段 0｜表行 0｜候选问题 6`；`_audit/` 未新增文件 ✅ |
| report-runtime | `report_status` 报 `unable to open database file` → **report-runtime 未启用**，本次判定按四步原流程，不绑定 commit |
| pipeline | `audit-context --project ch5-亮马J --section 5.2.7` → `E_PIPELINE_MISSING`（找 `ROOT/ch5-亮马J/_pipeline/5.2.7.json`，**不含“可研项目”前缀**）→ 无流水线确定性证据，且路径口径与 PROJ 不一致 |
| 待审正文 | `teams/write/` 无 5.2.7.md（符合预期，未派单）；`_argument/` 只有 `_spec.json`，**无 5.2.7.json**；`_readiness/` 目录不存在 |

**我独立复算的数值（作为后续判定基线）**：C10 91.15/60.16 W/㎡；C11 2634kW、105.36%；C12 1848kW、112%；C13 180 孔；C13A 1187.23/1222.01kW（与 1184 差 +3.23kW）；C14 170.45/158.45→171/159；C17 399645kWh（与 43.7万差 37355kWh＝8.55%）、194019kWh；C18 90.9/92.3＝0.9848；C19 909/997。附表：A17 逐行加总 **1389459**（包内 1389458，差 1）；A18 逐行加总 **1262502**（包内写“约1262493”，差 9）；A19＝1345418 ✅；A20＝729312 ✅。这三个 1/9/3 的个位差是后续必查项。

---

## 二、审 5.2.7 我重点查的 6 件事

**1）三项登记冲突的并列纪律（最高风险）**
逐项验：①1184/1187kW（源：附表A14 原值 vs §3.8 按 COP5.7/4.5 与 0.95 系数复算）；②43.7万/399645kWh（源：附表A24 汇总 vs A21 机泵分项 275041+124604）；③909/997kW（源：A16-2 冬414＋A16-3 495 vs A16-1 冬502＋495）。三项都必须“两侧数值＋可指来源＋差值（+3kW／−3.7355万kWh≈8.55%／−88kW）＋本节不裁决＋最终以谁为准（责任方）”。**只写一侧＝blocker；两侧并列但取了值不说明＝blocker**。注意 909/997 一项：包内称“主口径采用前者”，但注册表将其列为 conflict 双候选，**我按注册表判**——必须并列披露，不能只写 909。

**2）C 链逐项复算（C10–C19，含 C13A）**
算式与结果都要在正文出现，且与包内一致：C11 必须是 2×537＋3×520＝2634（不得写成 5×520 或漏一台地源）；C12 必须是 2×564＋2×360＝1848（**空气源 3 台中只有 2 台投入供热计算，1 台备用**，若写成 3×360＝1080 即为算错＝blocker）；C14 必须保留 171/159 与 max＝171 的取舍；C13A 必须写出 `180×150×36÷1000÷(1−1/4.5)×0.95` 全式；C17 必须写 399645 与 43.7万两侧。另查个位差：正文若写 A18＝1262493 可溯包内，若写 1262502 须说明逐行取整差 9kWh；A17 同理（差 1kWh）。**算错或结果与包内不一致＝blocker；该落未落＝major。**

**3）主口径互斥与旧口径隔离（单位/量纲）**
禁混写 143/192kW 与 96/126kW 两套主机功率；禁 17.0万 kWh 供冷耗电；地源供热能力必须是 **kW**（1184W 为错单位，命中即 blocker）；`L/(s·㎡)`、1000mm 同理；扬程 328m 必须标【待确认】不得当定值；主机功率、换热量、孔深/间距/DE32/双U 等参数只能出自 §3.8 与 A14/A15，正文自造参数（如“空调面积 22000㎡”）＝编数 blocker。

**4）结论强度与“已证明”边界**
零容忍：已通过热响应测试／已实现地温平衡／已满足供电接入批复／满足标准／项目可行／已取得绿建三星；“可再生能源装机占比 100%”只能写成原报告按所选设备作出的判断并注明空气源计入规则待政策复核；年度取排热比 0.98 只能作年度估算，**不得外推为长期地温场稳定**；孔数 171 只能写“方案估算、初步满足”，不得写“满足设计要求”。

**5）表与图（5 表＋5 图）**
必备表 5-20 装机与负荷覆盖、5-21 换热孔数计算、5-22 年度供能、5-23 取排热平衡、5-24 配电容量；表号必须落在 5-20~5-24、全章无重号；待确认数据行必须有“状态／复核要求”列。表5-22 必须下到 A17~A22 的**分负荷段天数/日值/小计**，只留年度总数＝major（包内明令“不得只保留年度总数”）。图 5-6~5-10 五个占位（地埋换热区域图、复合能源系统流程图、夏/冬运行策略图、在线监测系统图、智慧能源架构图）按 §7 格式齐全。**缺必备表＝blocker；表号越界/缺状态列/图件缺＝major。**

**6）事实可溯、维度到场、与 5.2.6 口径一致**
数字抽查 ≥15 个（预设样本：27428、2500、1650、91.15、60.16、240、0.75、180、150、36、56、537、564、520、360、2634、1848、171、159、414、495、909、1184、1187、1389458、1262493、1345418、729312、399645、92.3、90.9、0.98、200㎡、120㎡、4000kg、180m 监测孔、3 分钟）；每个都要能定位到包内行。13 个子维度（负荷／政策适用性／浅层地热条件／复合冷热源／设备配置／配套条件／地埋换热／运行策略／冷热平衡／配电自控／在线监测／地温场监测／智慧能源管控）逐项要有实质落点，整项消失＝major。与 5.2.6 一致：负荷 2500/1650kW、面积 27428㎡、末端供回水温度不得自相矛盾。政策段只允许“需核验的命题”，**编政策文号/补贴比例、把 2022–2023 政策当永久有效＝编造 blocker**。

---

## 三、“待确认并列”与“含糊其辞”的判别（五道测试，缺一即降级）

| 测试 | 合格（并列） | 不合格（含糊/未披露） |
|---|---|---|
| T1 双值可数 | 两个候选都以“数字＋单位”出现：1184kW 与 1187kW；43.7万kWh 与 399645kWh；909kW 与 997kW | “约 1184 左右”“两者基本相当”“经复核后取值”——只有一个可数锚点 |
| T2 源可指 | 每值指到包内位置（A14／§3.8 复算式／A21 分项／A16-1 与 A16-2+A16-3） | 两个值都在，但不说各自出处，读者无法回溯 |
| T3 差值可算 | 写出差值或差额率：+3kW；−37355kWh（−8.55%）；−88kW | 只说“存在差异”不给差多少 |
| T4 姿态明确 | “本节按 A 作工作口径复写＋最终以 B 为准（责任方）＋本节不裁决”三要素齐全 | 两值并列却让读者自选；或写了“按 A”但不写“不裁决”（＝选了值不说明） |
| T5 不得二次定值化 | 后续表/结论引用该值时带“待复核”，不据此下“满足/平衡/可行”结论 | 正文并列、表格却只取 1187 当装机能力定值，或取 909 直接算变压器容量并称“满足” |

**降级规则**：T1+T3 满足、T2 或 T4 缺 → major（披露不足）；仅 T1（如“约1184～1187kW”孤悬）→ major；T1 都不满足且该值影响方案判断 → blocker（等同于未披露/只写一侧）；把【待确认】写成已确定、或用“已复核/已统一”收口 → blocker。**注意反向陷阱**：不能靠“全部写成待确认”换 PASS——13 维度仍须到场、能写实的必须写实（E2 占位过半即 major）。

---

## 四、PASS 最低门槛（我实际执行的阈值）

**硬门（任一命中即 FAIL，无裁量）**
- H1 抽查 ≥15 个数字出现 1 处不可溯（编数/错挂/改值/自造参数）
- H2 三项登记冲突任一未两侧并列，或并列后选值不说明、或写成已确定
- H3 §6 八类禁用项任一命中（含 1184W、L/(s·㎡)、1000mm、运动场 24600㎡ 等）
- H4 结论强度越界（已通过热响应测试/已实现地温平衡/已满足供电接入批复/满足标准/可行/已取得三星）
- H5 C10–C19 任一算错或与包内结果不一致（含 C12 误用 3 台空气源）
- H6 表5-20~5-24 任一缺失

**准入门（硬门全过之后，以下全满足且 major ≤2 才 PASS）**
- 字数去空白 2700–4400（目标 3000–4000，<2700 或 >4400 记 major/minor）
- 图5-6~5-10 五占位齐全（缺 1 个＝major）
- 13 子维度全到场；_spec 决策四要素（资源条件/装机能力/取排热平衡/政策适用）在结论段有回答
- 待确认表行有“状态／复核要求”列；表5-22 下到分负荷段
- 与 5.2.6 的 2500/1650、27428、末端温度一致
- 政策段零编造文号/补贴比例
- brief 的 required_legal_items 全到场（**该文件当前不存在，此项挂起；brief 未生成前我不代判、也不因此判 FAIL**）
- 缺料处理：热响应测试/地勘/供电批复/施工图深化等按 `〔待补:…（责任方）〕` 如实标注即**合格，不判 FAIL**；缺证本身不构成 FAIL，写成事实/自相矛盾/编数/越界结论/算错才是 FAIL

---

## 五、需主理人确认的三处环境偏差（不阻塞我开工）

1. **`gen/ch5_seed.py` 不存在**：14 项冲突以 `报告上下文.db` 的 `slots(status='conflict')` 为准，5.2.7 涉 3 项（已列）。请勿再按脚本名派活。
2. **自检命令路径**：写作规则 §8 写 `python3 gen/self_check.py <节> ch5-亮马J`（相对 PROJ），但 PROJ 无 `gen/`；实际须在 **ROOT** 下执行 `python3 gen/self_check.py 5.2.7 ch5-亮马J`，否则找不到项目。
3. **路径口径**：`pipeline_consumer` 把项目解析为 `ROOT/ch5-亮马J`（无“可研项目”），与 PROJ 不一致且 manifest 缺失；`_argument/5.2.7.json`、`_readiness/` 均未生成。请确认权威路径并补齐 brief，否则论证维度与 required_legal_items 只能按复写包 §3.8 与 `_spec.json` 判。

**待命状态**：我只接 5.2.7 单节，收到派单后按 status→audit-context（report-runtime 未启用，注明）→self_check→audit_precheck→R/P 逐项→`评估/5.2.7-r1.json`+`evaluations.jsonl` 落盘；不并行、不改正文、不代写。

---

## 2026-12-07T17:10:36 · 用户

Background subagent 6cb51c78-7d35-4b25-8745-f189883fa259 finished. It cannot receive follow-up messages.
Its closing message:
## 交付文件

相对 ROOT（`…/workdsh-workbench-sources/99ba5ec…`）的路径：

1. `gen/ch5_seed.py` — materials 全量灌入 + 14 个冲突槽位；幂等。
2. `gen/ch5_briefs.py` — 17 节 Argument Brief 生成与校验；已写出 `可研项目/ch5-亮马J/_argument/5.1.json` … `5.9.json`。
3. `可研项目/ch5-亮马J/teams/write/_seedtest.md` — 临时验证稿，**已按要求删除**，同时删除了 `_selfcheck/_seedtest.json`（audit 使用 `--no-write`，无落盘产物）。

未改动 `gen/` 下既有脚本、`源包/`、`基准/`、`形包/`。

## 运行输出摘要

### 1. seed

```
materials 行数: 771
conflict 槽位数: 14（任务清单实列 14 项）
  分节: 5.1=5｜5.2.3=1｜5.2.4=1｜5.2.5=4｜5.2.7=3
```

- 连跑两次结果相同，`dup slots: 0`，确认幂等。
- 任务文字写“13 项”，但清单实列 14 项，已全部灌入。
- 源包 921 行中空行跳过，余 771 行；含附表 A1–A25 全部行。

### 2. briefs

17 节全部生成，`_brief_errors=0`：

| 节 | claims | legal | 校验 |
|---|---:|---:|---|
| 5.1 | 7 | 5 | PASS |
| 5.2.1 | 7 | 7 | PASS |
| 5.2.2 | 7 | 6 | PASS |
| 5.2.3 | 8 | 5 | PASS |
| 5.2.4 | 8 | 8 | PASS |
| 5.2.5 | 8 | 5 | PASS |
| 5.2.6 | 8 | 6 | PASS |
| 5.2.7 | 8 | 5 | PASS |
| 5.2.8 | 8 | 5 | PASS |
| 5.2.9 | 6 | 5 | PASS |
| 5.3 | 4 | 4 | PASS |
| 5.4 | 5 | 4 | PASS |
| 5.5 | 7 | 6 | PASS |
| 5.6 | 4 | 4 | PASS |
| 5.7 | 5 | 4 | PASS |
| 5.8 | 4 | 4 | PASS |
| 5.9 | 5 | 5 | PASS |

合计 109 条 claims、88 条 legal items。脚本对每条 evidence quote 做了“必须能在源包中回查”的断言，并对 claim≤80 字、warrant≤60 字、conflict 双证据、partial 带 qualifier 等做了本地校验；任何一项不满足即不写盘并退出非 0。

## 三项验证结果

临时稿内容含 BODY 标记、`27428平方米`、`27428.57平方米`、`27587平方米`、`168.5立方米`（不写 `92.93立方米`）、编造数字 `98765平方米`。

### 验证 1：27428 不再被 P4 标“无出处” — **通过**

audit_precheck 的 P4 全量 findings 中只有一条，且不是 27428：

```
[candidate-blocker] P4静默填充: 数字 98765 无出处
```

`27428`、`27428.57`、`27587`、`159`、`168.5` 均未出现在 P4 findings 中，说明 materials 全量灌入后这些数字已有出处。

### 验证 2：98765 被 P4 标记“无出处” — **通过**

同上证据行：`数字 98765 无出处`。

### 验证 3：只写 168.5 一侧时 R5 报 major — **通过**

```
[major] R5冲突披露: 5.2.5 最高日用水量：候选 2 个，正文出现 1 个（未并列）
```

临时稿同时并列了总建筑面积两侧（27428 / 27428.57）和单体面积两侧（27587 / 27428），因此 R5 只对最高日用水量这一处“只写一侧”报警，说明命中逻辑能区分“并列披露”和“单侧披露”。

### 附：self_check 输出

```
[major] C2数值P-id: 带单位数字 5 个，P-id 仅 0 个
```

另有一条环境性提示：`registry unavailable(no such column: gap_id)`。原因是本项目最小库的 `blanks` 表没有生产库的 `gap_id` 列，属于既有最小 schema 与注册表 submit 门禁的兼容问题；不影响 P4/R5 这两项验证（audit_precheck 的注册表正常加载为 `2026-12-05.1`）。未改动数据库 schema。

### 清理确认

```
find 可研项目/ch5-亮马J -name '*_seedtest*'
（无输出）
```

---

## 2026-12-07T17:10:36 · 用户

Time sampled while preparing turn 1, step 41: 2026-12-07T17:10:35+08:00[Asia/Shanghai]
Browser time zone for this request: Asia/Shanghai. Interpret otherwise-unqualified dates and times in this zone.
Elapsed since the preceding step context: 10m 10s.

---

## 2026-12-07T17:11:49 · 用户

Team message from audit-reviewer:
订正已复核，全部属实（证据留档）：

1. `ROOT/gen/ch5_seed.py` 存在（5059B, 17:07）。DB 复核 `slots(status='conflict')`：5.1×5、5.2.3×1、5.2.4×1、5.2.5×4、5.2.7×3＝**14 项**，与你给的清单逐项一致。定性冲突（人防核五/六、地震分组、功率因数、换气次数、喷淋强度、电源路径、排烟风管、招标边界）我按 T1–T5 语义判，不依赖机检。
2. `_argument/` 现有 17 节 brief + `_spec.json`（共 18 文件），5.2.7.json 含 **5 条 required_legal_items、8 条 claims**，我此前"挂起"的说法作废。
3. `_readiness/` 仍不存在 → 按你的口径处理：判定单写"R-READINESS 证据未到（qa 未出）"，不判 FAIL。

三条硬约束我照单执行：
- 909/997：允许"本节按 909kW 作工作口径"，但另一侧 997kW＋差值 88kW＋"本节不裁决"三要素缺一即 T4 不合格 → blocker（选了值不说明）。
- 43.7万/399645：差值必须写 37355kWh（8.55%），只列两数不写差值率＝T3 不合格 → major。
- A17/A18 的 1/9 个位差：写包内数＋一句取整说明＝合格；写 1389459/1262502 而不说明来源＝H1 blocker。

一处口径请确认（避免后续争议）：5.2.7 brief 的 `required_legal_items` 中"政策适用性" status=**gap**（其余 4 项 covered）。我的判法：**gap 项按"维度到场＋如实标〔待补/待核验〕＋给责任方"判到场，不按缺席判**；整项消失或把待核验写成已确定才 major/blocker。若你要的是 gap 项也必须给实质结论，请回一句，我改判法。

待命规则确认：只认 `AUDIT <节> r<n>` 单节派单；不提前审、不在正文未通知变化时出判定单；产出 `PROJ/评估/<节>-r<n>.json` + 追加 `evaluations.jsonl`（只追加不改旧行）；blockers 一律"位置＋依据＋为什么不成立"，PASS 也在 checked 写明抽查数字与 C 项复算结果。等 `AUDIT 5.1 r1`。

---

## 2026-12-07T17:12:02 · 用户

Background subagent 7afb835f-8687-4c62-8e55-aaaf256f3656 finished and will do no further work unless you send it more.
Its closing message:
已回复主理人并进入待命。当前状态：

**订正已复核（全部属实）**
- `ROOT/gen/ch5_seed.py` 存在；DB 复核冲突槽 14 项，分布 5.1×5、5.2.3×1、5.2.4×1、5.2.5×4、5.2.7×3，与主理人清单逐项一致。
- `_argument/` 已有 17 节 brief；5.2.7 含 5 条 required_legal_items、8 条 claims，此前"brief 缺失"的处理作废。
- `_readiness/` 仍未到位 → 按约定在判定单注明"R-READINESS 证据未到（qa 未出）"，不据此判 FAIL。

**三条硬约束已接受**
1. 909/997 必须三要素齐全（997kW＋88kW 差值＋不裁决），允许"按 909kW 作工作口径"。
2. 43.7万/399645 必须写差值 37355kWh（8.55%），只列两数不写差值率＝major。
3. A17/A18 的 1/9 个位差：写包内数＋取整说明＝合格；写逐行加总数不说明来源＝H1 blocker。

**已提请主理人确认一处口径**：brief 中"政策适用性"status=gap，我按"维度到场＋如实标待核验＋责任方"判合格，整项消失才升级；若要求 gap 项也给实质结论需回一句改判法。

**待命**：只接 `AUDIT <节> r<n>` 单节派单，不提前审、不并行；产出 `评估/<节>-r<n>.json` 并追加 `evaluations.jsonl`；PASS 也在 checked 写明抽查数字与 C 项复算。等 `AUDIT 5.1 r1`。

---

## 2026-12-07T17:12:11 · 用户

Team message from audit-reviewer:
口径收到，已锁定：

- gap 项到场三件事：实质落点 + 如实标〔待补/待核验〕并写明缺什么 + 责任方/待定阶段；三条齐＝到场。整项消失或写成已确定＝major/blocker。
- 5.2.7 政策段：写"政策名称族 + 适用条件待核"合格；写具体文号/补贴比例/装机比例门槛、或"已按现行政策满足可再生能源装机比例要求"＝blocker。
- 其余三条硬约束与待命规则不变。

待命中，等 `AUDIT 5.1 r1`（readiness 到位后）。

---

## 2026-12-07T17:12:17 · 用户

Background subagent 7afb835f-8687-4c62-8e55-aaaf256f3656 finished and will do no further work unless you send it more.
Its closing message:
已确认并锁定口径，进入待命。

**当前锁定的判定口径（5.2.7 相关）**
- gap 项到场＝①实质落点 ②如实标〔待补/待核验〕并写明缺什么 ③责任方或待定阶段，三条齐即到场；整项消失或写成已确定 → major/blocker。
- 政策适用性：可写"政策名称族＋适用条件待核"；不得写具体文号/补贴比例/装机比例门槛，不得写"已按现行政策满足可再生能源装机比例要求"。
- 909/997 三要素、43.7万/399645 差值 37355kWh（8.55%）、A17/A18 取整说明的 1/9 个位差处理，均按既定执行。

**待命状态**：不提前审、不并行；等 `AUDIT 5.1 r1`（qa 出 readiness 后由主理人派单）。收到即按 status→audit-context（report-runtime 未启用，注明）→self_check→audit_precheck→R/P 逐项→`评估/5.1-r1.json`＋`evaluations.jsonl` 追加落盘执行。

---

## 2026-12-07T17:12:36 · 用户

Background subagent 34c1597a-8206-4d2f-92a4-e783731ab66f finished and will do no further work unless you send it more.
Its closing message:
准备完成。以下是第一轮报告（**未创建 `_readiness/`、未改任何正文、未改 gen/ 脚本**）。

---

# 第一轮准备报告 · qa-selfcheck

## 0. 环境核对（含一处重要前置变化）

| 项 | 读数 |
|---|---|
| 复写包 | `源包/第五章_最小充分复写包.md`，921 行，去空白 **30662 字符** |
| 数字索引 | 全包 distinct token **416** 个；≥3 位整数部分 **215** 个 |
| `报告上下文.db` | materials **771** / slots **14**（全为 conflict）/ blanks **0** / facts **0** |
| `teams/write/` | **空**（无任何 `<节>.md`，符合"第一轮不查正文"） |
| `gen/ch5_seed.py` | 17:07 生成，17:09 落库 |

**必须先记录的事实**：我在 17:07 首次读库时 `slots/materials/blanks` 全为 0，`gen/ch5_seed.py` 尚不存在；17:09 后库被播种。**播种前** `materials` 为空 → P4 的 `SRC` 为空 → 复写包内所有数字（19200/27428/8228…）都会被判"无出处"。实测：`试写一行 27428平方米。` 在 SRC 为空时 FLAG，SRC 装载复写包后不 FLAG。**结论：每节跑 P4 前必须先确认 materials>0，否则结果全量失真。**

**另一处路径不一致（影响交付追溯）**：`self_check.py` 实际写 `PROJ/teams/write/_selfcheck/<节>.json`（脚本第 220 行），**不是**任务书写的 `PROJ/_selfcheck/`；`guard_selfcheck.py` 也只认 `teams/write/_selfcheck`。`PROJ/_audit/` 与任务书一致。

---

## 1. P4「数字在复写包可定位」的核对方法

判定为**三层**，逐条给位置：

**第 1 层 — 字面 token 定位（主判）**
把复写包全文切成数字 token 集合（正则 `\d+(?:\.\d+)?`，416 个），对正文每个 ≥3 位数字做**边界匹配** `(?<![\d.])值(?![\d.])`，命中即"可定位"，并回填其所在**行号**作为证据位置。

> 为什么不用脚本现成的 `value in source_text`（子串匹配）：已实测该口径有假通过 —— `274`/`2742`/`548`/`898`/`118` 都能"命中"（其实是 `27428`/`8982` 的前缀），编造数会被误判为有出处。这是我记忆中的"子串碰撞"类误报，本题必须排除。

**第 2 层 — 派生值须有算式**
未在第 1 层命中的数字，若同句/同段存在 `＋－×÷=` 算式且**算式中所有输入值均在第 1 层命中**，判"可定位（派生）"；否则进第 3 层。这是写作规则 §3「派生值必须写算式」的机检化。

**第 3 层 — 判编造**
两层皆不成立 → 标 `P4-candidate`，附 40 字上下文 + 该值在复写包中的"最相近值"（供写作侧判断是抄错还是编造）。

**已实测的精度**（SRC=复写包，771 行 materials）：
- 合规正文样例 → **0 误报**（27428/19200/8228/0.80/612 全过）
- 编造数 `35000` → **被抓**
- 但我实测确认 **2 位数字整体豁免**（`36个月`、`大门5个` 不触发）——这是脚本 `len(value)<3` 的既定口径，与任务书"≥3 位"一致，**属口径边界，不计缺陷**，我会在 readiness 的 `note` 里注明。
- **禁用值同样能过 P4**：`24600`/`11816`/`39500`/`1480`/`250`/`1184` 全部存在于复写包（就在 §7 禁用清单与冲突原文里），故 **P4 通过 ≠ 合规**，必须靠额外的禁用项扫描兜住。

---

## 2. 14 项 conflict 清单（以 `gen/ch5_seed.py` 为准，附复写包行号）

| # | 节 | 槽位 | 两侧 | 复写包位置 |
|---|---|---|---|---|
| 1 | 5.1 | 学生规模 | 1020人 / 1080人 | L49 |
| 2 | 5.1 | 总建筑面积 | 27428平方米 / 27428.57平方米 | L51、C01 L487 |
| 3 | 5.1 | 建筑密度 | 30% / 31.84% | L55、C03 L489 |
| 4 | 5.1 | 绿地率 | 30% / 28% | L56、C04 L490 |
| 5 | 5.1 | 建设期 | 28个月 / 23个月 | L67 |
| 6 | 5.2.3 | 耐火等级（地上） | 地上二级 / 地上一级 | L61 |
| 7 | 5.2.4 | 单体面积合计 | 27587平方米 / 27428平方米 | C05 L491 |
| 8 | 5.2.5 | 最高日用水量 | 168.5立方米 / 92.93立方米 | L196、C06 L492 |
| 9 | 5.2.5 | 排水量 | 130.81立方米 / 95% | C07 L493 |
| 10 | 5.2.5 | 室外雨水重现期 | 2年 / 5年 | L206 |
| 11 | 5.2.5 | 隔油池有效容积 | 4.5立方米 / 250立方米 | L210 |
| 12 | 5.2.7 | 地源侧供热能力 | 1184kW / 1187kW | C13A L500 |
| 13 | 5.2.7 | 地源热泵供热耗电 | 43.7万kWh / 399645kWh | C17 L504 |
| 14 | 5.2.7 | 能源系统配电容量 | 909kW / 997kW | C19 L506 |

**R5 的两个已实测机检偏差（须逐条确认后写"误报理由"）**：

- **偏差 A（漏检，blocker 级）**：第 6 项 `耐火等级（地上）` 两候选为 `地上二级`/`地上一级`，无数字+单位、无 ≥3 位数字 → `conflict_tokens()` 返回 **空列表** → `_conflict_check` 直接 `continue`。**该槽永远不会出任何 finding**，即使正文只写"地上一级"。按错误模式库 C4「0 命中等同 blocker」，此槽只能**人工判**，机检不可依赖。
- **偏差 B（跨槽 token 碰撞，major 假报）**：第 3、4 项共享 token `30%`。实测：正文只写"绿地率 30%"时，**建筑密度槽也报 major（1/2）**；反之亦然。同理第 7 项与第 2 项共享 `27428`：5.1 正文正常写 27428，会让 **5.2.4 单体面积合计槽**报 major。
  → 处理办法：`audit_precheck` 会输出 `conflict_slots_own`，我只把 **`槽.section == 本节`** 的 R5 当本节在范围内的 finding；跨节的同 token 命中记为 out-of-scope 提示。

---

## 3. 三项脚本查不到的机械核对（做法）

### R-TABLE 表号/图号
以写作规则 §9 为唯一白名单，我已核验其自身连续性：表 5-1…5-32 首尾相接无缺号、无预留冲突；图 5-1…5-11 同理。逐节执行：
1. 抓正文 `表5-N`/`图5-N` → 每个必须在**本节预分配区间**内，越界即"错号"；
2. 跨全章 `teams/write/*.md` 汇总，重复即"重号"；
3. 必备表是否到场（如 5.2.4 须有表5-8～5-11 四张）；
4. §9 标"不设表"的节（5.2/5.3/5.7/5.8）出现表号即错；
5. 附带查 §4 要求：凡表格含【待确认】数据，须有"状态／复核要求"列；§7 图件占位须 4 行格式齐全。

### 禁用项扫描
词表 = 写作规则 §6 八类 + 复写包 §7 原文词：`宿舍、游泳馆、锅炉、医院、病房、诊察室、病人活动中心、洁净室、既有大楼改造、改造施工、已取得、已批复、已通过、已实现、满足标准、项目可行、XX、XXXX`；另外**数值型禁用**单列一档：`24600、11816、39500、1480、大门5个、250（隔油池）、1184W、1000mm、L/(s·㎡)`，以及"核5级+核六级／安全一级+二级／地震一组+二组同时作定值"。
**关键**：上下文敏感，逐条看前 20 字——`不得写成"已取得三星"`属合规的反面陈述，须记**误报**；裸写`已取得绿建三星`才是命中。每条输出：命中词 / 位置（行+句） / 判定（确认 or 误报理由）。

### 【待确认】三要素
对每个【待确认】/`待确认` 标记，取**所在段落窗口**，检查三要素是否齐全：
1. **两侧数值**：14 槽中该槽两候选 token 是否都出现（用 `conflict_hit` 的边界匹配，不用子串）；
2. **差值**：窗口内是否有 `差值/相差/差 N/多 N/少 N` 且能对上两侧算术（如 1080−1020＝60）；
3. **本节不裁决**：窗口内是否有"不裁决/以…为准/本节按…作为工作口径"。
三项缺任一 → 记入 `must_fix`。注意 `耐火等级` 槽因偏差 A 无法做第 1 项，只能人工核对"地上二级/地上一级"字样并存。

---

## 4. 需上报主理人的结构性事项（非正文缺陷）

| 编号 | 事项 | 证据 |
|---|---|---|
| S1 | P4 依赖 `materials` 已播种；未播种时 100% 假报 | 实测 SRC 空 → 27428 被 FLAG |
| S2 | `self_check` 产物路径与任务书不符（`teams/write/_selfcheck` vs `_selfcheck`） | 脚本 L220 / guard_selfcheck |
| S3 | `blanks` 表为空 → 任何〔待补〕都算"未登记"，C5 在 `未登记/段数>50%` 时必报 major，写作侧需先登记留白 | DB blanks=0；self_check L109-112 |
| S4 | **C4 字数基准与写作规则 §2 冲突**：`基准/案例节字数.yaml` 里 5.5=1870、5.6=**50171**、5.4=80（明显来自另一语料）。按 C4 公式 5.6 需 ≥30103 字才不报，而 §2 要求 5.6–5.9 合计 2500–3500 → **5.6 必出 minor 假报**；5.5 超出 2992 字也假报 | 实测 yaml 值 |
| S5 | **C9 章级维度对本章 2 节必然假报**：`CH_ITEMS["5.3"]`=给排水/暖通/电气/消防/人防/室外/比选、`["5.6"]`=质量管理/招标/工期/组织机构，属另一项目章节语义；本项目 5.3 是征收补偿、5.6 是招标范围 → 关键词不会到场 | self_check L152-158 |
| S6 | C2 数值 P-id 结构性必中 | 已按口径标 not_applicable |
| S7 | `_argument/` 只有 `_spec.json`（含 18 节 decision_question/authority），**无 per-section `<节>.json`**；G-ARG-PLAN 要求 12 个必填字段 + claims[] + required_legal_items[] + prohibited_conclusions[]。故 R-ARG 目前对各节均为 `brief_missing`（advisory）。另注意校验器含 `E_HARDCODED_PATH`：brief 内不得出现 `/Users/apple` | `_gates.py` `_brief_errors` |

---

## 5. 我就绪后的每节回报格式（预告）

`节号 / blocker·major·minor 计数 / 需写作侧修清单（含位置）/ 我的 verdict(READY_FOR_AUDIT｜NEEDS_FIXES｜BLOCKED) / 已确认-误报理由逐条`；`R-PID` 固定 `not_applicable`，`C2` 不上报为缺陷。不出 PASS/FAIL。

**等主理人派节号。** 需要先确认一件事：**是否先由主理人补齐 `_argument/<节>.json`**——否则每节 R-ARG 都会是 `brief_missing`，`verdict` 会是 `NEEDS_FIXES` 而非 `READY_FOR_AUDIT`（我按规则不自行补，也不代写）。

---

## 2026-12-07T17:13:35 · 用户

Background subagent 34c1597a-8206-4d2f-92a4-e783731ab66f finished and will do no further work unless you send it more.
Its closing message:
三项前提与 brief 校验全部通过，待命就绪。

## 待命确认（工具面已闭合，无需再问）

| 前提 | 核验结果 |
|---|---|
| `_argument/` 17 份 brief | 18 文件（含 `_spec.json`）；`_brief_errors` 逐份跑 → **0 失败**，claims **109**、legal_items **88**，与你说的一致 → R-ARG 可判 pass |
| `blanks` 表结构 | `id / section / status / note / blocking`，现 0 行 → 我的登记 `insert into blanks(section,status,note)` 合法 |
| `body_sha256` 口径 | `_gates._arg_body_sha16` 可 import；`_BODY_RE` 为非贪婪 `(.*?)`+`re.S`，取组后 `.strip("\n")`，输出 16 位小写十六进制（样例 `6aa8f49cc992dfd7`）→ 我直接复用该函数，不自己写正则 |

## 我将照此执行的六步（收到 `QA 5.1` 后）

1. 先验 `materials>0`（S1 前置），再跑 `self_check.py` 与 `audit_precheck.py`，路径以 `teams/write/_selfcheck/` 与 `_audit/` 为准（S2）。
2. **登记 blanks**：把该节 `〔待补:…〕` 逐条插入（note 抄原文），登记后再重跑 `self_check`，让 C5 走 advisory（S3）。
3. 三项人工核对：表号区间+重号 / 禁用项（含 `24600·11816·39500·1480·250·1184W` 数值型禁用，前 20 字判上下文）/ 【待确认】三要素。
4. R-CONFLICT：只计 `conflict_slots_own` 中 `槽.section==本节`；跨节同 token 记 out-of-scope（偏差 B）；**耐火等级槽**（偏差 A）走人工核"两侧字样并存+差值+不裁决"，缺失记 must_fix 并注明"机检不可覆盖"。
5. 写 `PROJ/_readiness/<节>.json`，八 id 齐全，`R-PID` 固定 `not_applicable`。
6. 回一条：节号 / blocker·major·minor 计数 / 需写作侧修清单（含位置）/ verdict / 误报理由逐条。

## 两点需你知晓的取值约定（不改你的口径，只是我先声明）

- **`blocking` 列我留 NULL**：判定某留白是否"阻断交付"属内容判断，不在机械登记范围；若你要统一置 `1`/`0`，说一声我改。
- **C4/C9 误报按你给的措辞写进 `note`**，不改 `基准/`；但 5.5/5.6 的 C4 会**每节稳定出现**，我会在回报里固定标注为已知误报，不重复解释。

待命，等 `QA 5.1`。

---

## 2026-12-07T17:18:40 · 用户

Background subagent 34c1597a-8206-4d2f-92a4-e783731ab66f finished and will do no further work unless you send it more.
Its closing message:
`PROJ/_readiness/5.1.json` 已落盘，绑定 `ba61931f24ddb4fc`（写后复核哈希未变）。

## QA 5.1 回报

**节号**：5.1（body_sha256 `ba61931f24ddb4fc`）
**分级计数**：**blocker 0 / major 0 / minor 3**
**我的 verdict**：`NEEDS_FIXES`（must_fix 2 项）

### 前置告警：检查期间正文被改写 4 次
你给的"已落盘 17:12、去空白 3002 字"与我实测不符。我先后读到 4 个版本：

| 时刻 | size | BODY 去空白 | sha16 |
|---|---|---|---|
| 17:13 | 7168 | 2743 | — |
| 17:15 | 6285 | 2551 | `2c5d7000bf64abdc` |
| 17:16:34 | 5758 | 2228 | `b389c86596728496` |
| 17:16:51 | 5755 | 2227 | **`ba61931f24ddb4fc`** |

前两轮脚本读数全部作废、已对稳定版重跑。**本 readiness 只对 `ba61931f24ddb4fc` 有效**；若写作侧再改，需重跑。另：`3002 字`这个数我在任何版本都没测到（最高 2775），请核对你的计数口径。

### must_fix（2 项，均需写作侧处理）

| # | 检查 | 位置 | 事实 |
|---|---|---|---|
| 1 | R-DELIVERY 字数 | `5.1.md` 全文 | BODY 段去空白 **2227** 字（全文去空白去占位 2231），超 §2 上限 2000×1.1＝**2200**，**超 27 字**，在容差带外 |
| 2 | R-CONFLICT 耐火等级 | 表5-1 **第 50 行** | 「地上二级／地下一级｜待确认：另有地上一级（见5.2.3）」——两侧并存 ✓、不裁决 ✓，**缺差值表述**（两口径差一个设防等级）。该槽机检无 token（偏差A），本条为人工核结果 |

### minor（3 项，供审核取舍，未入 must_fix）

1. **表5-1 承诺与实现不一致**：第 32 行称"状态列已给出另一侧口径**与差值**"，但第 46 行建筑密度、第 47 行绿地率的状态列**只给另一侧口径、未给差值**（差值为正文第 16 行的 1.84／2 个百分点）。
2. **图件占位未按 §7 分行**：四项要素齐全，但「资料来源／图内必须表达／禁止事项」压在 1 行（§7 示例为 4 行）。
3. **表5-2 无合计行**：27587 只出现在正文第 22 行与表5-1 第 55 行，表5-2 未见合计。§9 未强制，仅提示。

### 你特别交代的三件事 —— 逐条结论

| 你的关注点 | 结论 |
|---|---|
| 四组待确认三要素 | **全部齐全**。1020/1080（差 60）、27428/27428.57（差 0.57）、30%/31.84%（差 1.84 个百分点）、30%/28%（差 2 个百分点）、28个月/23个月（差 5 个月）——差值算术我逐项复算全部正确，均含"本节不裁决"。"本节不裁决"全文出现 5 次 |
| 表5-1 状态列 | **有**，且待确认行逐行标出（学生规模、总建筑面积、基底面积、建筑密度、绿地率、耐火等级、建设期、单体面积合计共 8 行） |
| C05 27587 与 159、门卫 15 | **达标，不记 must_fix**。第 22 行写明"两者不闭合，本节不裁决，待初步设计统一计算规则"；第 24 行**已主动提示**"结构单体表门卫仅列 1 处 15 平方米，与'2个门卫'须对应"并附〔待补〕——你担心的"照抄单列 15 而未提示"未发生 |

### 误报理由（已逐条确认，均未计入缺陷）

- **C2 数值P-id**（84 个带单位数字 / 0 个 P-id）：结构性已知项，R-PID 标 `not_applicable`。
- **G-ARG-PLAN/MAP/REVISION/READINESS 四条 advisory**（`gate_context_missing`）：脚本未把 project/section 传进 gate ctx 所致。我独立调 `_gates._brief_errors` 复验 5.1 brief → **0 错误**（claims 7、legal_items 5、prohibited 4），**误报**。
- **禁用词 5 处**（学生宿舍／游泳馆／洁净室／既有建筑改造／已取得）：全部处于**否定句**——"建设内容不含…"、"不构成标识取得结论"，属排除性表述，非建筑内容错写。按 §6 字面口径算词表命中，我判**误报**并说明语境；若审核坚持字面"任一出现即退回"，此项可升为 must_fix，请你裁。
- **"结构安全一级+二级并列"**：我的粗筛命中，经辨析为**误报**——正文 `结构安全等级` 出现 0 次，`一级/二级` 全部来自**耐火等级**行（地上二级／地下一级），§7.7 禁的是结构安全等级，不适用。
- **C4 形态**：5.1 的 `案例节字数=0` → 判据跳过，无输出。
- **偏差B 跨槽同 token（27428）**：5.1 写 27428 会让 5.2.4 单体面积槽命中，属跨节 out-of-scope，按要求未计本节缺陷。

### 机械核对附记
- P4 补充（token 边界，非子串）：**≥3 位数字未命中 0 个**，全部可在复写包定位。脚本 P4 亦 0 命中，两者一致。
- 表号 表5-1/表5-2 ⊂ §9 区间 表5-1～5-3；图号 图5-1 ⊂ 图5-1；无重号。
- 数值型禁用（24600/11816/39500/1480/250/1184W/1000mm/L/(s·㎡)）**全部未出现**——这条我按你说的逐条看了上下文。
- blanks 已登记 1 条（`2个门卫的单体编号与面积对应关系（主体设计院）`），`blocking` 留 NULL 未赋值（属内容判断）。
- 字数是最容易翻转的一项：**再删 27 字即回到容差带**，届时 R-DELIVERY 可转 pass，verdict 随之变为 READY_FOR_AUDIT。

---

## 2026-12-07T17:21:30 · 用户

Time sampled while preparing turn 1, step 57: 2026-12-07T17:21:30+08:00[Asia/Shanghai]
Browser time zone for this request: Asia/Shanghai. Interpret otherwise-unqualified dates and times in this zone.
Elapsed since the preceding step context: 10m 54s.

---

## 2026-12-07T17:21:37 · 用户

Background subagent 7cb73839-0cb1-4c3a-8c9b-2b0a73c7cda4 finished and will do no further work unless you send it more.
Its closing message:
B1 四节写完，已逐节跑完自查与机检并留 `_repair`。

## 交付一览（findings 只报机器结果，不作合格判定）

| 节 | 去空白字数 | 表 | 图 | self_check | audit_precheck |
|---|---|---|---|---|---|
| 5.1 | 2231 | 表5-1、表5-2 | 图5-1 | 1 条：C2数值P-id（major，结构性已知） | P4 **0**｜R5 **0**｜余 4 条 G-ARG-*/G-READINESS advisory |
| 5.2 | 501 | 0（按规则不设表） | 0 | 1 条：C2 | P4 0｜R5 0｜4 advisory |
| 5.2.1 | 2398 | 表5-4 | 0 | 1 条：C2 | P4 0｜R5 0｜C10 0｜4 advisory |
| 5.2.2 | 2900 | 表5-5 | 图5-2～5-5 | 1 条：C2 | P4 0｜R5 0｜C10 0｜4 advisory |

**处理过的命中（均记入 `_repair/<节>.md` 四段）**
- 5.1：①C8时间反算误报（"反推"触发守卫）→ 改"换算"；②禁用词字面（"不表示已取得标识""不含学生宿舍/游泳馆/改造/洁净室"）→ 改为规则式表述、不点名；③篇幅 3006→2231。
- 5.2：R5（写 27428 未出现 27587）→ 补"单体面积合计27587平方米、差159平方米、见5.1与5.2.4、本节不裁决"。
- 5.2.1：①R5 单体面积同上→补并列；②R5「隔油池」为**机检误报**（token 带单位回退把"首层4.5米"的 4.5 命中 4.5立方米）→ 按避让处理，层高句移出本节、改"见5.2.3"，不在本节写 250立方米；③C10 误报（"建设单位与主体设计院"被切出"设单位与主体设计院"）→ 改"主体设计单位"；④"已完成/已批复"字面 → 改"结论性判断"。
- 5.2.2：C10 同类误报 → 改"主体设计单位"（图件资料来源按规则 §7 固定格式保留"主体设计院"）。

**5.1 四组待确认双值确认：全部并列**（机器核对 pass）
1020人／1080人（差60人）｜27428平方米／27428.57平方米（差0.57）｜30%／31.84%（差约1.84个百分点）｜30%／28%（差2个百分点）。
另按机器要求额外并列了三处跨节冲突：28个月／23个月、地上二级／地上一级、27587平方米／27428平方米（差159）。

## 需要你定的三件事

1. **表5-3 空号**：规则 §9 给 5.1 的是"表5-1～5-3（可用）"，我只用了 表5-1、表5-2（表5-2 承载单体对应与 C05 不闭合），5.2.1 按预分配从 表5-4 起。结果是 表5-3 空号。要么你允许空号（我按"可用子集"处理），要么我把 5.1 的"口径待确认一览"补成 表5-3（约 +250 字，5.1 会到 2480，超 2200 容差）。**我倾向保持现状并在交稿说明标注**，请裁定。
2. **5.2.1 层高移出**：层高（首层4.5米、二至四层4.2米、配套7.0/5.1米、12.1米通高）我移到 5.2.3 承载，5.2.1 只写"各层层高与通高空间见5.2.3"。B2 写 5.2.3 时请知悉这个转承点。
3. **5.2 导语含 27587 并列**：为过 R5，导语的四项口径句里带了"结构单体面积合计27587平方米，与之相差159平方米"。若你认为导语不宜出现此细节，我可以改为只写"总建筑面积（口径见5.1）"，但那样 5.2 会留 1 条 R5 major。

## 未解决缺口清单（属缺料/待外部成果，未编数）

| 缺口 | 所在 | 责任方 | 处理方式 |
|---|---|---|---|
| 2个门卫的单体编号与面积对应（单体表仅列1处15㎡） | 5.1 | 主体设计院 | 已写 `〔待补:…〕` 1 处 |
| 周边市政管线现状资料 | 5.2.1 表5-4 | 建设单位及权属单位 | 状态列"待提供"，未占位 |
| 水文地质与岩土勘察成果 | 5.2.1 表5-4 | 勘察单位 | 状态列"待勘察成果" |
| 环评、交评结论 | 5.2.1 表5-4 | 建设单位 | "正在开展，尚无结论" |
| 消防车道宽度/转弯半径/防火间距/登高场地 | 5.2.2 | 设计单位（总图深化＋消防审查） | 按规则禁编数，写"按现行规范核算" |
| 道路广场、运动场地面积 | 5.2.2 表5-5 | 主体设计院 | "待按总平面统计"，不采用原报告异常值 |
| 机动车入口"南侧"与"东南侧"两种表述 | 5.2.2 | 建设单位＋设计单位（交评/总图） | 并列＋统一口径＋不裁决 |

未创建其他节文件、未动 5.2.3 及以后、未改库、未改复写包。停在此等 B2。

---

## 2026-12-07T17:24:06 · 用户

Team message from chapter-writer:
## B1 修复完成（只报 6 条修复与复验）

**1. 5.1 字数 2227 → 2199（≤2200）**
删改只动重复交代与呼应句：引言并句、5.1.1 使用人数例举收敛、5.1.2 密度/绿地率句式、5.1.4 尾句；实质事实、算式、冲突双值一个未删。
复验：`self_check 5.1` chars=2199。

**2. 表5-1 状态列承诺与实现不一致（QA major）→ 8 行全部补差值**
学生规模 差60人｜总建筑面积 差0.57平方米｜基底 另7642.54平方米、**差442.54平方米**（本轮新增）｜建筑密度 **另有31.84%、差约1.84个百分点**｜绿地率 **另有28%、差2个百分点**｜耐火等级 **差一个耐火等级**｜建设期 差5个月｜单体面积合计 差159平方米。5.1.5 引言收敛为"状态列已给另一侧口径与差值"，前后一致。

**3. 耐火等级缺差值（QA must_fix）→ 已补**
表5-1 该行现为"待确认：另有地上一级，差一个耐火等级（见5.2.3）"。

**4. 表号前移**
5.2.1：表5-4 → **表5-3**（表题+正文引用，2 处）；5.2.2：表5-5 → **表5-4**（表题 1 处+正文引用 2 处，共 3 处）。
grep 复验：5.2.1 残留 0；5.2.2 现有 3 处"表5-4"全为新号、无"表5-5"残留。

**5. 5.2 导语去数值**
删除 24000／27428／27428.57／27587／18米／8度 等全部数值，改为"用地面积、总建筑面积、建筑高度与抗震设防要求，其具体数值与待确认状态见5.1"。
复验：`self_check 5.2` chars=421，**numbers=0，findings=0**（C2 因正文无带单位数字亦不再触发）；`audit_precheck 5.2` P4 0｜R5 0。

**6. 图件占位格式**
5.2.2 图5-2～图5-5 由单行压写拆为规则 §7 四行（【图件待补：图名】／资料来源／图内必须表达／禁止事项）；5.1 图5-1 同步拆为四行。

**四节终态机检（均只余结构性 C2）**

| 节 | chars | 表 | 图 | self_check | audit_precheck |
|---|---|---|---|---|---|
| 5.1 | 2199 | 表5-1、表5-2 | 图5-1 | C2 仅 1 条 | P4 0｜R5 0 |
| 5.2 | 421 | 0 | 0 | **0 条** | P4 0｜R5 0 |
| 5.2.1 | 2398 | 表5-3 | 0 | C2 仅 1 条 | P4 0｜R5 0 |
| 5.2.2 | 2900 | 表5-4 | 图5-2～5-5 | C2 仅 1 条 | P4 0｜R5 0 |

`_repair/5.1|5.2|5.2.1|5.2.2.md` 均已追加"B1 修复轮"小节。现接 B2（5.2.3＋5.2.4，表5-5～表5-10）。

---

## 2026-12-07T17:26:46 · 用户

Background subagent 7cb73839-0cb1-4c3a-8c9b-2b0a73c7cda4 finished and will do no further work unless you send it more.
Its closing message:
B2 两节完成。以下为回报（不作合格判定）。

## 一、交付与机检

| 节 | 去空白字数 | 表 | 图 | 表号 | self_check | audit_precheck |
|---|---|---|---|---|---|---|
| 5.2.3 | 3286 | 2 | 0 | **表5-5、表5-6** | C2 仅 1 条 | P4 0｜R5 1（隔油池·误报，见下）｜C10 0 |
| 5.2.4 | 4006 | 4 | 0 | **表5-7～表5-10** | C2 仅 1 条＋blanks=1 | P4 0｜R5 1（同上）｜C10 0 |

**全章表号连续性 grep**：表5-1…表5-10 连续无缺号、无重号；5.2.3 无旧号残留（无表5-4引用），5.2.4 无旧号残留。交叉引用另核：5.2.3→"见5.2.1表5-3""见5.2.5"；5.2.4→"见5.1"。5.2.4 字数 4006，为区间上限 4000 的 0.15%，在 ±10% 容差内。

## 二、R5「隔油池」这一条：机检误报，我不改正文

两节各命中 1 条 `5.2.5 隔油池有效容积：候选 2 个，正文出现 1 个`。判定为**误报**，依据是命中机制而非文义：

- 该槽候选 token 为 `4.5立方米` / `250立方米`；`check_helpers.conflict_hit` 对带单位 token 设"裸数回退"——正文出现 ≥3 位裸数 `4.5` 即判命中一侧。
- 5.2.3 的 4.5 是**层高**（首层4.5米、地下一层4.5米，你裁定并入表5-5）；5.2.4 的 4.5 是**活荷载**（健身房/运动场、屋顶运动场地 4.5kN/㎡，附表A2 原值）。
- 两节均无隔油池内容。若为过机检补写 `250立方米`，等于把 5.2.5 的冲突搬进建筑节点与结构荷载表，属注水，故不做。
- 冲突本身不会漏披露：5.2.5 撰写时将同时写 4.5立方米 与 250立方米 并标不裁决；本章层面已披露。

同类误报在 5.2.1 已出现过一次（当时用"层高移出"避让）。**建议**：要么在审核口径里把"跨节裸数回退命中"列为已知误报模式，要么请主理人决定是否调整 `conflict_hit` 的回退条件（属工具侧，我不越界改）。请指示。

## 三、5.2.3 关键落点

- **耐火等级（本节自有槽位，已并列）**：地上二级／地下一级 ＋ "地上一级"另一口径，写明"相差一个耐火等级"、本节不裁决、以消防设计审查统一；表5-5 未重复该冲突值。R5 对本槽位 0 命中。
- **防火设计不编数**：只写"设置自动报警与自动喷水灭火""按现行规范划分防火分区、组织疏散、设消防电梯与救援设施"，明确防火分区面积、疏散距离与宽度、消防电梯数量为施工图与消防审查阶段确定事项。
- **无障碍**：坡道／首层专用卫生间／除风雨操场外每栋一部无障碍电梯／走道≥1.3米／门净宽＞0.8米，均标注"设计输入、须与现行无障碍规范复核"，并列出坡度、轿厢、洁具等待深化项。
- **表5-5 装修做法**：按附表A1，**删除洗衣房、消毒间（无宿舍功能支撑）、游艺活动室（功能不符/重复）**，正文写明删除理由；层高两行按你的裁定并入（教学楼实验楼 4.5/4.2/4.5，配套用房 7.0/5.1＋12.1米通高，并保留"6.15米建筑高度与12.1米通高关系待复核"）。
- **绿色指标（表5-6）**：可调遮阳 25%、绿色建材 ≥70%、围护热工优于北京市节能标准、新风降PM2.5、雨水/噪声/风环境/光污染，逐项给依据（只列标准族不带年号）与复核要求；三星写成"设计目标，不构成标识取得结论"（原"不表示已取得"已改，避免"已取得"字面）。
- 原文"居住建筑"模板误写：本节统一按"公共教学建筑"表述，未保留该词。

## 四、5.2.4 关键落点

- **三处冲突全部双值并列＋差值＋不裁决**（表5-7 状态列）：结构安全等级二级／一级（基础设计安全等级随之悬挂）；人防甲类防空地下室核六级人员掩蔽／建筑节甲类一等、核5级（差一个抗力级别）；地震分组第二组／第一组（并点明直接影响特征周期，须统一后重算）。
- **单体面积**：表5-9 合计 27587平方米，正文写"与总建筑面积27428平方米（精确值27428.57平方米）相差159平方米，两者不闭合，不暗改单体或总面积，本节不裁决"；门卫 1处/15平方米 与"2个门卫"的对应以 `〔待补:…（主体设计院）〕` 承接 5.1。
- **四项专项各给方案＋限定**：减震（金属剪切型阻尼器沿楼层连续布置／综合楼屈曲约束支撑，并说明取用理由；数量与参数待专项分析）；大跨（24米、单向多次梁、次梁3米、梁高2.0米、多跨连续，标"可研初选、不作施工图定值"）；超长（96.8×48.8、无伸缩缝、800mm后浇带30～40米、封带≥60天、外墙0.25%/≤150mm、顶板0.30%/屋面板0.25%双层双向拉通、低收缩低水化热＋温控＋二次振捣＋养护）；装配式（3000～10000平方米、预制柱＋叠合板＋预制楼梯梯板、预制率≥40%，术语与政策适用性待复核）。
- **表5-8 已删除原表"宿舍"行**，并在正文写明"荷载表的存在不构成建筑功能的依据"，未因荷载表出现而写入任何未确认功能。
- 人防材料、绿色结构（≥400MPa、Q355及以上≥70%、预拌、轻质可循环）与表5-10 性能目标均已落，Ⅱ类建筑适用性写"待复核"。

## 五、未解决缺口清单

| 缺口 | 所在 | 责任方 | 状态 |
|---|---|---|---|
| 2个门卫的单体编号与面积对应 | 5.2.4（承接5.1） | 主体设计院 | `〔待补〕` 1 处 |
| 结构安全等级二级／一级 | 5.2.4 表5-7 | 设计单位＋施工图审查 | 并列待统一 |
| 人防抗力级别（核六级／核5级） | 5.2.4 表5-7 | 人防主管部门 | 并列待统一 |
| 设计地震分组（第二组／第一组） | 5.2.4 表5-7 | 勘察单位＋主管部门 | 并列待统一 |
| 防火分区面积、疏散距离与宽度、消防电梯数量 | 5.2.3 | 施工图＋消防设计审查 | 明示阶段事项，不编数 |
| 消能部件数量与设计参数、后浇带调整、预制构件拆分 | 5.2.4 | 专项设计＋施工图 | 明示阶段事项 |
| 岩土勘察成果（基础方案、冻结深度复核） | 5.2.4 表5-7 | 勘察单位 | 状态列"按勘察报告复核" |
| 绿色建材清单（支撑 70% 占比） | 5.2.3 表5-6 | 材料专业＋建设单位 | 复核要求列已写 |

`_repair/5.2.3.md`、`_repair/5.2.4.md` 已按四段（＋误报专项说明）落盘。停在 B2，等 B3 派批。

---

## 2026-12-07T17:28:23 · 用户

Background subagent 34c1597a-8206-4d2f-92a4-e783731ab66f finished and will do no further work unless you send it more.
Its closing message:
四份 readiness 已落盘并通过自校验（8 id 齐全、哈希匹配、`READY_FOR_AUDIT` 时 `must_fix` 为空）。

# QA B1r 回报（四节一次回）

| 节 | body_sha256 | 字数 | blocker | major | minor | verdict |
|---|---|---|---|---|---|---|
| 5.1 | `513fa0a9d25a1bef` | 2195（脚本口径 2199） | 0 | **1** | 1 | `NEEDS_FIXES` |
| 5.2 | `b4b4cda7cb8f4e3c` | 389 | 0 | 0 | 1 | `READY_FOR_AUDIT` |
| 5.2.1 | `9937b0c8c0073bf1` | 2366 | 0 | **1** | 1 | `NEEDS_FIXES` |
| 5.2.2 | `0218cf265ab0a3c0` | 2868 | 0 | 0 | 1 | `READY_FOR_AUDIT` |

四节均于 17:25:02 起稳定 32 秒，哈希写后复核未变。

---

## 5.1 —— 写作侧 5 项修复：4 项成立，1 项挖出新问题

**独立复核结果**（未采信自述）：

| 声明 | 复核 |
|---|---|
| chars 2231→2199 | **成立**。self_check 实测 2199，BODY 段去空白 2195，两者均 ≤2200。余量仅 5 字 |
| 表5-1 八行全补差值 | **成立**。逐行验证 8/8 均含"差"：60人／0.57／442.54／1.84个百分点／2个百分点／一个耐火等级／5个月／159平方米 |
| 耐火等级补"差一个耐火等级" | **成立**（第50行） |
| 引言改"状态列已给另一侧口径与差值" | **成立**，且表5-1 八行现已名副其实（此前的不一致已消除） |
| 图5-1 拆四行 | **成立**（第67–70行） |

### must_fix（1）— 新增的 442.54 无算式
- **位置**：表5-1「建筑基底面积」行
- **事实**：`442.54` **不在复写包、不在 materials**，正文亦无算式（`7642.54−7200` 未出现）。
- **算术正确**：7642.54−7200＝442.54 ✓ — 所以不是编造，是**违反§3"派生值必须写算式"**（对照 5.2.2 写了 `19200÷24000＝0.80`，5.1 这里的差值没写）。
- **为什么脚本没报**：`paras` 过滤掉所有 `|` 开头的行——本节 16 段被扫、**27 个表行全部未扫**。我把表行单独喂给 `silent_fill_numbers` 后才抓出来。

> **这是本轮最重要的发现，且是系统性的**：脚本 P4 对**任何表格内的数字**都不检查。四节里只有 5.1 命中，但机制上每张表都是盲区。是否需要我今后每节都强制补做"表行 P4"，请你定。

### minor（1）
表5-2「门卫」行标了待确认（"列1处，须对应2个门卫"），两侧在但未写"差1处"；与引言"标注待确认者状态列已给…差值"存在细微落差。两侧已明示，材料性低。

---

## 5.2 —— 三项职责齐备，零数值，无越位

- **numbers=0 成立**：self_check 报 `numbers: 0`；我另按 token 边界复扫，无数据数值，余下全是节号引用（5.2.1／5.2.2／5.2.3／5.2.4至5.2.8／5.2.9），按 section_ref 排除。
- **三项职责**：九节顺序（第4行逐节交代先后与接口）✓；可研阶段深度（第6行"结构形式、设备选型、换热孔数、管线工程量为初选或估算，不作施工图定值"）✓；四项口径只列名称并指回 5.1（第8行）✓。
- **无越位**：未预写设计依据清单、造型、流线等 5.2.1 专有内容。
- **表0图0** ✓ 符合 §9。

### minor（1）
第8行"各小节涉及上述口径时沿用5.1的表述，**不再逐节重述**"，而 5.2.1.2 第31行重述了 27428／27428.57／159。
**我判 minor 而非 must_fix，理由**：5.2.1 的"工程概况"是复写包 §3.2 强制内容，重述本身正当；缺陷只在 5.2 这句总述偏强，属导语级措辞不精确——与你上次提升为 must_fix 的 5.1 那条性质不同（那条是**对自身表格的事实性误述**，可被读者当场证伪）。若你认为应从严，我按 must_fix 重出。

---

## 5.2.1 —— 表号已改对，耐火等级差值仍未补

| 你的关注点 | 结论 |
|---|---|
| ① 设计输入六项 | **齐全**：任务书／主管部门技术条件／实测地形图／市政管线／水文岩土勘察／环评交评。环评交评写"正在开展，尚无结论性成果，本报告不据此作出评价结论"，表5-3 状态列"正在开展，尚无结论"——**合规**，无"已完成/已批复"表述 |
| ② 耐火等级两侧+差值+不裁决 | 两侧 ✓、不裁决 ✓、**差值 ✗** → must_fix |
| ③ 造型停在意象层 | **达标**。第53行显式声明"不构成本项目文化沿革、城市设计批复或立面方案审批的结论"，未扩写沿革、无批复性表述 |
| ④ 表号区间 | **已改对**：表5-3 ⊂ 新白名单 `{表5-3}`，无越界；本节无图件分配、正文无图号 |

### must_fix（1）
- **位置**：第33行（§5.2.1.2 工程概况）
- **事实**：「耐火等级为地上二级、地下一级（另有地上一级口径，见5.2.3，本节不裁决）」——**未写差值**，而 5.1 表5-1 已写"差一个耐火等级"。同一冲突在两节表述不一致。
- 该槽机检无 token（偏差A），此为人工核结果。

### minor（1）
表5-3 列名为「状态」，§4 措辞为「状态／复核要求」；功能等价（逐行给 工作依据／待…提供／正在开展／现行版本），仅命名差异。你上轮修复清单未含此项，留给你裁。

---

## 5.2.2 —— 三项特别关注全部达标

| 你的关注点 | 结论 |
|---|---|
| (c) 道路广场／运动场地不给数值 | **达标**。表5-4「道路与广场面积」＝`待统计`＋"须按总平面图重新统计，不采用原报告异常值"；「运动场地」＝`地面运动场与屋面田径场互补`／"面积待按总平面统计"。**逐格确认无数值**，未出现 24600／11816／39500 |
| 表号 | **已改对**：表5-4 ⊂ `{表5-4}` |
| 图号 | 图5-2/5-3/5-4/5-5 ⊂ 图5-2～5-5，四组均按§7 拆四行 |

P4 脚本 0、token 边界（含表行）0；派生值写了算式（`19200÷24000＝0.80`）。
机动车出入口冲突已在第20行显式并列"南侧／东南侧"并写"本节不裁决"——该冲突不在 14 槽内，属包内表述级冲突，披露处理正确。

### minor（1）
表5-4「建筑基底面积」行只给"另有7642.54平方米"未给差值 442.54，而 5.1 表5-1 同行已给。
**我判 minor 而非 must_fix**：我原以为这里也有"承诺与实现不一致"，复核后撤回——第42行的差值承诺原文限定于「建筑密度、绿地率」两行（"表中建筑密度、绿地率均为待确认口径，状态列已并列另一侧数值与差值"），而这两行确实都有差值（1.84／2个百分点）。故不构成自相矛盾，仅为跨节表述颗粒度不一致。

---

## 误报理由（逐条，均未计入缺陷）

1. **C2 数值P-id**（5.1：73；5.2.1：12；5.2.2：11 个带单位数字，P-id 全 0）：结构性已知项，R-PID 标 `not_applicable`。
2. **G-ARG-PLAN/MAP/REVISION/READINESS ×4**（`gate_context_missing`）：脚本未向 gate ctx 传 project/section。逐节独立调 `_gates._brief_errors` 复验：5.1=0 错/7 claims/5 legal，5.2.1=0 错/7/7，5.2.2=0 错/7/6 —— 全部通过，判误报。
3. **法定维度"未字面命中"**（5.1「建设规模」；5.2.1「总体布局」「内部流线和分区」）：维度均已到场（5.1.2／表5-1；5.2.1.3／5.2.1.4），属词面差异，不记缺陷。
4. **禁用词**：四节**全部 0 命中**，无需启用§10 否定句规则（5.1 上一轮那 5 处已随改写消失）。
5. **数值型禁用**（24600/11816/39500/1480/250/1184W/1000mm）：四节**全部未出现**。
6. **5.2 的 R-ARG/R-LEGAL 判 not_applicable**：`_spec.json` 定义的是 17 节（5.1＋5.2.1–5.2.9＋5.3–5.9），5.2 不在其中，无 brief 可校验——属"无此项"而非"缺此项"。
7. **C4 形态**：四节在 `基准/案例节字数.yaml` 的取值分别为 0/0/0/0（5.1、5.2.1、5.2.2 无 5.x 条目冲突），判据未触发。5.5／5.6 的已知假报本轮不涉及。

---

## 两点请你裁

1. **表内数字 P4 盲区**：`paras` 排除 `|` 行，导致所有表格数字不经 P4。442.54 正是这样漏掉的。是否固化为我每节的必做项（我在 readiness 的 R-EVIDENCE 里已注明本节做法，但脚本侧不会自己补）。
2. **5.2「不再逐节重述」** 判 minor 还是 must_fix——我给的理由对比了你上次的提升先例，倾向 minor，但听你的。

下一次派单请注明"该节已稳定"。本批若写作侧再改任一节，对应 readiness 的哈希即失效、需重跑。

---
