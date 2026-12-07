---
name: document-parsing-skill
description: "触发：把客户 PDF/Word/CSV/文本/批次目录解析成可检索、可定位的文本段并写入 materials 表。不适用：抽取实体/事实（entity-extraction / fact-extraction）、判断证据强弱（claim-evidence-binding）、改写原文。"
version: "2.0.0"
---

# Document Parsing Skill（SK-00）

把原始文件变成**带出处坐标的文本段**：`批次 → 文件 → 段号 → 原文`。本 skill 只产出 IR 并落库，不做实体、事实、判断或改写。

## 何时使用 / 不适用

- 使用：客户交来 PDF/Word/CSV/文本，或一个 `分批输入/<批次>/` 目录需要入库；需要把扫描件/PDF 转成可检索文本；需要为后续抽取建立 `materials` 段落台账。
- 不适用：从文本里抽事实/实体（走 fact-extraction / entity-extraction）；评价证据（走 claim-evidence-binding）；把项目描述"脑补"成解析结果。
- 误触发防护：**没有文件不动手**。只有项目名称、口头描述、聊天记录文字而没有可定位文件时，先索取文件，不生成 `materials` 行。

## 输入

| 输入 | 必填 | 来源/路径 | 校验 |
|---|---|---|---|
| 批次目录 | 是 | `分批输入/<批次>/` | 目录必须存在；文件后缀仅 `.md/.txt/.csv/.json/.docx` 直接入库 |
| 批次清单 | 否 | `分批输入/<批次>/清单.yaml` | 有则读 `说明` 字段写入 `batches.note` |
| 项目 id | 是 | `可研项目/<项目>/` | 目录可不存在，`报告上下文.db` 由工具新建 |
| 原始 PDF | 视情况 | 任意路径 | 必须有文字层；无文字层转 OCR，不得猜字 |
| 304 大纲 PDF | 仅建形包时 | `形包/输入/大纲-304.pdf` | 只走专用解析链，不进 `materials` |

**格式前置**：`ingest_batch.py` 原生只读 `.md/.txt/.csv/.json/.docx`。XLSX 先另存 CSV；PPTX 先导出文本；扫描件先 OCR 成 `.txt`。不要声称已解析未转换的格式。

## 工具与命令

| 工具/命令 | 参数 | 返回 | 失败 |
|---|---|---|---|
| `python3 gen/ingest_batch.py <批次> <项目>` | 批次名、项目 id | 打印 `✓ <批次>: N 文件｜M 段入库`；写 `batches`、`materials` | 无参数 rc=2；批次目录不存在 rc=1 |
| `node 形包/抽取/extract_pdf.mjs <in.pdf> <out.json> [pdfjsPath]` | PDF 入、JSON 出 | `{source,pages:[{page,lines:[{y,size,text}]}]}` 并打印页数/行数 | 无文字层时总行数 0；pdfjs 缺失时 import 失败 rc≠0 |
| `python3 形包/抽取/parse_outline.py` | 固定读 `形包/抽取/大纲-304.json`，写 `大纲-304.parsed.json` | 打印章/节/条目数 | 输入缺失 rc≠0；标题格式不匹配时条目为 0 |
| `python3 形包/抽取/extract_docx.py` | 固定读 `形包/输入/案例.docx`，写 `形包/抽取/案例.parsed.json` | 段落树 + 逐 run 颜色 + 表格锚点 + 批注 | 文件缺失/非 docx 时异常；lxml 缺失时 ImportError |
| `python3 gen/table_extract.py --project <项目> --json` | 项目 id | 重建 `table_rows`/`table_unclassified`，stdout 为 JSON 摘要 | 配置缺失 rc≠0；无表格时 0 行 |
| `sqlite3 可研项目/<项目>/报告上下文.db "<SQL>"` | 只读查询 | 行集 | 库不存在/表不存在时 stderr 非空 |

## 执行步骤

1. **冻结批次清单**：列出 `分批输入/<批次>/` 下所有文件。遇到不在支持后缀内的文件 → `E_UNSUPPORTED`：先转换，不要跳过装作已入库。
2. **PDF 先取文字层**：`node 形包/抽取/extract_pdf.mjs ...`。若输出 `0 页 / 0 行` → `E_NO_TEXT`：转 OCR 或向客户要可复制版；**禁止**用文件名/章节标题编造段落。
3. **DOCX 分流**：
   - 普通正文 → 交给 `ingest_batch.py`（python-docx 逐段）。
   - 需要保留四色语义/表格锚点/批注 → 先跑 `extract_docx.py`，把其段落按行整理成 `.txt` 再入 `materials`（专用解析 JSON 只作诊断，不替代 `materials`）。
4. **入库**：`python3 gen/ingest_batch.py <批次> <项目>`。工具按 `批次` 先删后插，重复执行幂等。
5. **表格单独结构化**：`python3 gen/table_extract.py --project <项目> --json`。表格行进 `table_rows`，不把整张表塞进一个 `materials` 段。
6. **核对计数**：批次文件数、`materials` 段数、每文件段数。任一文件 0 段 → `E_EMPTY_DOC`，回到第 2/3 步。
7. **交棒**：只在 `materials` 非空且每段有 `batch_id/file/para_no` 时，允许下游 evidence/fact 抽取。

## 输出

- 数据库：`可研项目/<项目>/报告上下文.db`
  - `batches(batch_id, received_at, files, note)`
  - `materials(id, batch_id, file, para_no, text, chars)`
- 可选诊断 JSON：`形包/抽取/大纲-304.parsed.json`、`形包/抽取/案例.parsed.json`
- 逻辑 schema：

```json
{
  "batch": {"batch_id": "批次-01", "received_at": "2026-12-05T10:00:00", "files": "任务书.md, 批复.docx", "note": "客户第一批"},
  "materials": [
    {"id": 1, "batch_id": "批次-01", "file": "任务书.md", "para_no": 1, "text": "项目名称：……", "chars": 18}
  ]
}
```

**成功样例**（rc=0）：

```text
✓ 批次-01: 3 文件｜70 段入库
   - 任务书.md
   - 批复.docx
   - 红线图说明.txt
```

**失败样例**（rc=1）：

```text
批次目录不存在：分批输入/批次-99
```

## 失败与修复

| 现象 | 错误码 | 修复动作 |
|---|---|---|
| 没传批次或项目 | `E_NO_ARGS`（rc=2） | 补 `python3 gen/ingest_batch.py <批次> <项目>` |
| 批次目录不存在 | `E_BATCH_DIR`（rc=1） | 核对目录名；新建空目录不等于有材料 |
| 后缀不支持被静默忽略 | `E_UNSUPPORTED` | XLSX→CSV、PPTX→文本、扫描件→OCR，再入库 |
| PDF 抽出 0 行 | `E_NO_TEXT` | OCR 或索取可复制版；禁止凭标题生成正文 |
| 某文件入库 0 段 | `E_EMPTY_DOC` | 检查是否空文件/加密/图片型；转换后重跑 |
| `materials` 表为空 | `E_NO_MATERIALS` | 下游 evidence/fact **必须停**；先解决入库 |
| 同批次重复入库 | 幂等 | `ingest_batch.py` 按 `batch_id` 先删后插；重跑即可 |
| 表格整段被当普通文本 | `E_TABLE_AS_PROSE` | 跑 `table_extract.py`；表行走 `table_rows` |

## 验证

```bash
# ① 段落计数（rc=0 且 count>0）
sqlite3 可研项目/<项目>/报告上下文.db "select count(*) from materials;"

# ② 逐文件段落数（rc=0；结果中每个文件都必须 count>0，且文件集合与 batches.files 一致）
sqlite3 可研项目/<项目>/报告上下文.db \
  "select batch_id,file,count(*) from materials group by batch_id,file order by batch_id,file;"

# ③ 闭环状态（rc=0，输出含「材料段落 N 段」）
python3 gen/loop_status.py <项目>
```

**fail-closed**：`materials` 总数为 0，或存在任何文件 0 段 → 本 skill 判定未完成；下游不得调用 `submit_block`。

## 例子

**好例**：客户给 `任务书.md`（26 段）+ `批复.docx`（38 段）+ `红线图说明.txt`（6 段），入库后 `materials` 70 行，`batches` 1 行；`loop_status.py` 显示「批次 1 个｜材料段落 70 段」。

**反例**：把一份扫描版 PDF 直接丢给 `ingest_batch.py` 得到 0 段，却在回执里写"已解析"。正确做法是 `E_NO_TEXT` + 索取可复制版/OCR，并把该文件列为缺口，而不是用目录标题伪造内容。
