---
name: bilibili-video-knowledge-workflow
description: 用户点名从三谋 B 站攻略提取带时间戳的证据和 QA 待审候选时使用。普通摘要、操作录像训练集和知识发布另行处理。
---

# 从攻略提取待审候选

先确认视频和分 P。已有证据包时按[操作手册](../../../docs/runbooks/bilibili-video-knowledge-workflow.md)离线处理。需要联网采集时，在仓库根目录将 `VIDEO_REF` 设为指定 URL 或 BVID，`WORKSPACE` 设为本次独立空目录的绝对路径。仅在用户授权的范围内使用登录态或外部模型。

```bash
: "${VIDEO_REF:?}" "${WORKSPACE:?}"
WITH_FRAMES=0 ENRICH_FRAMES=0 scripts/bilibili_video_knowledge_workflow.sh "$VIDEO_REF" "$WORKSPACE" heuristic
```

联网采集会生成 `bilibili-bundle.yaml`。离线模式直接读取指定的证据包。核对两种模式都会生成的 `video-evidence.yaml`、`video-knowledge.yaml` 和 `video-staging-pending.yaml`。最后一份包含待审阵容、武将和战法。战斗规则候选只留在 `video-knowledge.yaml`。末尾摘要应有 `review_required=true`、`knowledge_root=null`，`bucket_stats` 与 `query_results` 均为空。

核实来源和时间戳，剔除错轨字幕。区分视频原话、模型推断和证据缺口。只有元数据或候选为空时如实说明。到待审为止，不标记为审核通过，不写入或查询候选库，不自动进入发布流程。
