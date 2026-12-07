# 可研项目模板（空白）

复制本目录为 `可研项目/<项目名>/` 后：

1. 跑 `python3 gen/self_check.py <节> <项目名>` 前，先建 `teams/write/<节>.md`。
2. 抽取专家用 `shape_package` 填 `报告上下文.db`，写作团用同一 DB 写正文。
3. 把 `project_profile.template.json` 复制为 `project_profile.json`，填写项目画像。
4. `standards/` 已有 304 大纲与说明；写作侧脚本在工作区根的 `gen/`（由 install-expert-runtime.sh 安装），不在项目目录里。
5. `报告上下文.db` 已建空 schema（无数据）。

注意：模板不含任何客户项目数据；项目名、地区、指标等必须由抽取/客户资料产生。
