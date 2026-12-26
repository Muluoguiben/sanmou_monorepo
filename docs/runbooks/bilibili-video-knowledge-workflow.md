# 从 B 站攻略整理三谋待审知识

[提取 Skill](../../.agents/skills/bilibili-video-knowledge-workflow/SKILL.md)提供单视频采集命令和验收条件。只处理用户指定的视频。若只要摘要，可直接利用已有证据，无需启动采集或知识发布。游戏操作示范、动作标注和训练集划分走各自流程。

## 选择输入

- 有本地证据包时，优先使用下方离线命令。将 `BUNDLE` 设为证据包绝对路径，`WORKSPACE` 设为独立空目录的绝对路径。使用已安装项目依赖的 Python，从仓库根目录运行。
- 需要联网时，按提取 Skill 使用 URL 或 BVID。采集脚本会读取 `packages/qa-agent/.env`。按需在环境中提供 `BILIBILI_COOKIE`，不要将凭据写入命令、材料、聊天或日志。
- 采集器从 URL 提取 BVID，用视频元数据返回的 CID 取证。不能靠 URL 的 `?p=` 保证选择特定分 P。目标与实际分 P 不符或无法核实时，停止归因，改用已核实的该分 P 证据包。

```bash
: "${BUNDLE:?}" "${WORKSPACE:?}"
PYTHONPATH=packages/qa-agent/src:packages/sanmou-common/src python3 -m qa_agent.app.run_video_pipeline \
  --input "$BUNDLE" --workspace "$WORKSPACE" --extractor heuristic
```

## 核实来源

先核对 `view/conclusion/get` 的字幕块，再检查字幕目录和正文。缺字幕时采集脚本可尝试本地 ASR，依赖 `faster-whisper` 等运行条件。拒绝错轨字幕。仅有标题或简介时，明确标注证据不足。AI 摘要、同音纠错和视觉识别均需回看对应片段核实。

## 可选的画面补充

字幕稀少且用户允许抽帧及外部模型处理时，才启用下列选项。准备 `ffmpeg` 或 `imageio-ffmpeg`，按实际需要在环境中配置登录态和模型凭据。画面和文本可能传给模型并产生费用。

```bash
: "${VIDEO_REF:?}" "${WORKSPACE:?}"
WITH_FRAMES=1 ENRICH_FRAMES=1 FRAME_INTERVAL=30 FRAME_MAX_COUNT=10 FRAMES_PER_SEGMENT=3 \
  scripts/bilibili_video_knowledge_workflow.sh "$VIDEO_REF" "$WORKSPACE" openai
```

| 变量 | 脚本默认值 | 作用 |
|---|---|---|
| `WITH_FRAMES` | 0 | 采集时抽取视频帧 |
| `FRAME_INTERVAL` | 30 | 两帧间隔的秒数 |
| `FRAME_MAX_COUNT` | 10 | 每个视频最多采集的帧数 |
| `ENRICH_FRAMES` | 0 | 用视觉模型补充已有片段 |
| `FRAMES_PER_SEGMENT` | 3 | 每个片段最多提交的帧数 |

检查 `vision_stats` 和实际帧引用。下载、解码或识别失败时，只报告已取得的证据。

## 交付和回归

按[提取验收条件](../../.agents/skills/bilibili-video-knowledge-workflow/SKILL.md)核对待审产物和摘要。报告 BVID、分 P、赛季、阵容、战法、机制、适用条件和时间戳，标明缺证字段。战斗规则候选保留在提取文件中，不混入阵容、武将和战法的暂存列表。需要逐条核对时进入[只读审核](../../.agents/skills/sanmou-qa-knowledge-review/SKILL.md)。本流程到待审为止。

修改流程后，用仓库样本离线复验。测试覆盖机器提取停在待审、默认发布器跳过未审条目，以及战斗候选保留在提取文件中。

```bash
PYTHONPATH=packages/qa-agent/src:packages/sanmou-common/src python3 -m unittest discover \
  -s packages/qa-agent/tests -p 'test_run_video_pipeline_cli.py' -v
```
