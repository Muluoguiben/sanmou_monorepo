---
name: sanmou-qa-knowledge-review
description: 只读检查三谋 QA 暂存条目、原始武将或战法批次及已有知识库中的证据、字段和赛季冲突。用于知识审核和入库前核对。
---

# 只读核对三谋知识

按输入选择检查方式。以下命令在仓库根目录运行。

- 暂存 YAML 是列表。用 `qa_agent.ingestion.loader.load_staging_entries` 校验，逐条比对 `metadata`、`entry` 与原始证据。视频候选还需对照同批次的证据时间段和原文。
- 武将或战法原始批次包含 `domain` 和 `records`。将 `RAW_BATCH` 设为原始文件绝对路径，仅预览规范化结果。输出是知识条目，缺少人工审核记录，不能用作已审暂存文件。

```bash
: "${RAW_BATCH:?}"
PYTHONPATH=packages/qa-agent/src:packages/sanmou-common/src python3 -m qa_agent.app.normalize_ingestion --input "$RAW_BATCH"
```

检查同名异版、赛季、阵营、兵种、别名与数值。已有正式条目可用 `qa_agent.app.query lookup_topic` 作对照。查询命中本身不能证实新候选。

按条目报告 ID、来源、证据位置、当前审核状态、冲突和缺失字段。标明建议采纳、暂缓或拒绝及理由。保留原始材料与审核状态，不修改暂存文件、不写库、不自动发起发布。如需发布，用户可另行指定 `$sanmou-qa-knowledge-publish`。
