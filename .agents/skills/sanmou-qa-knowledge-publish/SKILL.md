---
name: sanmou-qa-knowledge-publish
description: 仅在用户明确要求发布时，将人工审核通过且本次获准的三谋 QA 暂存条目写入指定知识库，并核对写入结果。
---

# 发布已审核的三谋知识

先核对用户指定的批次、获准条目和目标库。若只要求审核、来源缺失、仍在暂停发布范围内或授权范围不清，停止写入并报告原因。不要把原始批次或模型抽取结果转为已审状态。

使用 `qa_agent.ingestion.loader.load_staging_entries` 检查暂存 YAML。命令会一次处理文件中所有 `metadata.review_status` 为 `reviewed` 的条目。逐条核对人工审核依据、来源与获准范围。存在超范围的已审条目时，先取得仅含获准条目的已审批次。未审核条目保持原状。没有合格条目时直接报告零条。

在仓库根目录，将 `REVIEWED_STAGING` 和 `KB_ROOT` 分别设为已核对的暂存文件和目标库的绝对路径。先确认目标库路径，再记录已有变更。按 ID 和 `topic + domain + entry_kind` 两种条件检查目标库的匹配项。发布器会沿用已有 ID，分类变化还可能移动条目。若匹配异常、将覆盖他人的修改或超出授权范围，先停止并报告。仅使用默认审核过滤。

```bash
: "${REVIEWED_STAGING:?}" "${KB_ROOT:?}"
PYTHONPATH=packages/qa-agent/src:packages/sanmou-common/src python3 -m qa_agent.app.publish_staging --input "$REVIEWED_STAGING" --knowledge-dir "$KB_ROOT"
```

核对 `published_entries`、`skipped_entries`、`bucket_stats` 和文件差异。按本次主题和领域从同一库读回，检查实际 ID、内容与来源。更新旧条目可能不会增加新增计数。

```bash
: "${TOPIC:?}" "${DOMAIN:?}" "${KB_ROOT:?}"
PYTHONPATH=packages/qa-agent/src:packages/sanmou-common/src python3 -m qa_agent.app.query lookup_topic "$TOPIC" --domain "$DOMAIN" --sources-dir "$KB_ROOT"
```

报告目标库、实际写入、跳过和读回结果。写入报错或读回不符时停止，列出已发生的变更与待核对项，避免盲目重试。
