---
name: sanmou-record-replay
description: 按用户指定录制 Windows 三谋玩家演示，或离线检查已有会话、标注、回放计划和留出评测。与 Advisor 样例回放分开。
---

# 玩家演示录制与离线回放

只执行用户要求的阶段。检查已有材料时从离线检查开始，不启动客户端或录制器。以下命令从仓库根目录运行。完整参数见[录制手册](../../../docs/runbooks/windows-record-replay.md)。

## 现场录制

先读[游戏安全检查](../sanmou-computer-use-safety/SKILL.md)和[客户端观察](../sanmou-client-control/SKILL.md)。由玩家手动前置唯一的可见游戏窗口，避开账号、聊天、凭据与其他窗口。只录一个明确的操作，购买、攻击、弃地、转移、登录等高风险操作在最终确认前停止。

在 Windows 的 WSL 环境运行。独立录制器通过 `python.exe` 观察玩家输入和画面，不发送输入、不提权、不启动网络服务。动作示范要求至少一个被接受的输入事件，避免把画面变化当作玩家动作。

```bash
PYTHONPATH=packages/pioneer-agent/src:packages/sanmou-common/src \
  python3 -m pioneer_agent.app.record_replay record \
  --workflow-name map-filter-apply --duration-seconds 60 --min-input-events 1
```

可用 `Ctrl+Shift+F12`、`Ctrl+C`、时长限制或会话目录中的空 `STOP` 文件停止。窗口隐藏、切换、替换或几何信息失效时停止验收。原始会话保留在 `%LOCALAPPDATA%\SanmouRecordReplay\sessions`，隐私审核前不复制到样例、评测、知识库或 Git。

## 离线检查与编译

将 `SESSION` 设为已有会话目录。按[录制格式](references/recording-schema.md)核对窗口、事件、帧、忽略项、错误、哈希与隐私状态。仅在必要时查看最少的关键帧或局部区域。

```bash
: "${SESSION:?}"
PYTHONPATH=packages/pioneer-agent/src:packages/sanmou-common/src python3 -m pioneer_agent.app.record_replay inspect "$SESSION"
PYTHONPATH=packages/pioneer-agent/src:packages/sanmou-common/src python3 -m pioneer_agent.app.record_replay validate "$SESSION"
```

仅在严格校验和人工隐私复核通过、用户要求编译时运行 `compile`。使用 `replay` 只查看离线计划，禁止实机回放。不要修改原始证据、推断单次演示的因果关系或按记录坐标执行。

```bash
: "${SESSION:?}"
PYTHONPATH=packages/pioneer-agent/src:packages/sanmou-common/src python3 -m pioneer_agent.app.record_replay compile "$SESSION"
```

```bash
: "${SESSION:?}"
PYTHONPATH=packages/pioneer-agent/src:packages/sanmou-common/src python3 -m pioneer_agent.app.record_replay replay "$SESSION"
```

检查 `compiled/` 中的动作候选（`review_status=pending_review`）、离线计划（`live_dispatch_allowed=false`）和编译报告。三者均为 `execution_authority=none`。检查[技能草稿](references/draft-skill-template.md)与会话的事件哈希是否一致。草稿不能自动安装、发布知识或充当实机派发证据。

## 需要进一步审核时

- [标注](references/annotation-schema.md)使用独立文件，绑定原始清单和事件哈希、逐帧隐私审核与语义证据。中间页面变化只记观察。
- [单批审计](references/dataset-registry-schema.md)核对样本来源、审核绑定和批内去重。[跨批审计](references/corpus-catalog-schema.md)只证明指定目录内的泄漏检查、视觉近重复检查与来源关系。不得导出图像指纹。
- [留出评测](references/holdout-eval-protocol.md)将预测与答案隔离。开发侧只处理无标签提交和签名汇总，答案与私钥留在独立评测端。
- [晋级规则](references/promotion-policy.md)要求多样本、反例、独立验证、恢复方案和人工审核。覆盖数达标不自动授予执行权。

按所做阶段报告会话标识、停止原因、事件和帧计数、校验结果、候选数量、隐私审核状态及未通过的条件。避免在报告中附带原始画面和身份信息。
