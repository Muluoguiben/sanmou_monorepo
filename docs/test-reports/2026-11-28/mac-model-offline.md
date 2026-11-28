# Mac 模型工程：请求关联与断网恢复的本地准备

日期：2026-11-28。基线为 `a7de282b8244deeddddb4dde005542a16e0420f3`；截至本批开始，本地 `master`、本地 `origin/master` 和远端主干一致。此前 `fa128be` 的 A100 网关验收和 Mac／Colab 双轮记录继续沿用，没有重跑。

本批聚焦请求级取消与跨机器断网的验收准备，使用本机 CPU、回环网络和合成数据。没有申请付费 GPU、连接或改动现有云服务、操作游戏或删除运行时。结果不能代替真实 SGLang 或 Mac／云机器断网验收。

## 本批变更与验证

- [网关异常探针](../../../scripts/model-serving/gateway_resilience_probe.py)在测试探针自己的 SGLang HTTP 请求中生成固定长度的 32 位随机 RID，并记录 invocation、实际 PolicyRequest SHA-256、manifest SHA-256、原 native 正文 SHA-256、注入 RID 后最终发送正文 SHA-256 及各阶段事件。新增记录使用 `gateway-resilience-probe-v2`，此前 v1 原件不变。它不改变生产网关／模型协议和训练合同；生成或发送 RID 不能证明引擎接收了该 RID。
- [异常探针测试](../../../packages/pioneer-agent/tests/test_gateway_resilience_probe.py)使用本地真实 socket 和合成 HTTP 服务，核对 RID 与正文长度／摘要及取消链路；同时覆盖重复或不匹配调用、重试和认证信息不进入事件等反例。本地模拟中的连接关闭或取消不证明真实模型停止解码。
- [断链与恢复测试](../../../packages/pioneer-agent/tests/test_policy_tunnel_disconnect.py)将实际 `PolicyServiceAdapter` 和 HTTP 网关接到本机可控双向 TCP 中继、合成后端：请求进入后切断测试连接，检查同一 adapter 内原 invocation 不被隐式重试或重复派发、失败不产生提议、未知用量按预算合同结算且 pending 清零；恢复中继后以新 invocation 验证请求恢复。该测试没有改变 Mac 的系统网络，不能代替真实 SSH、互联网或两台机器间的断网验证。
- 主管最终相关组合回归 **78/78 通过**，包括中继异常退出时的监听器清理、保留原异常和取消传播；代码和测试经独立复核。这些是本地模拟与自动化结果。基线 `a7de282` 对应的 [CI 41777081399](https://github.com/Muluoguiben/sanmou_monorepo/actions/runs/41777081399) 是本批之前的历史通过记录，不能代替本批 CI。
- 本批代码提交 [`5e1aa5a`](https://github.com/Muluoguiben/sanmou_monorepo/commit/5e1aa5a9ad0330ca057f5cfc8d03bd164fbc3353) 的 [CI 46147944728](https://github.com/Muluoguiben/sanmou_monorepo/actions/runs/46147944728) 四项作业全部通过，包括三包 Python 和 Windows API／Electron。这一流水线是离线回归，不改变本批真实云端验收边界。

复现组合回归（在仓库根目录，Python 环境需安装项目依赖）：

```bash
PYTHONPATH=packages/pioneer-agent/src:packages/sanmou-common/src:packages/pioneer-agent/tests \
python3 -m unittest test_policy_http test_policy_service test_policy_gateway \
  test_gateway_resilience_probe test_policy_tunnel_disconnect -v
```

## 仍需的证据

- 在用户另行明确授权的独占云测试中，核对固定 SGLang 版本／实际服务及 native 请求，证明服务端实际接收并处理了与 invocation 精确绑定的 RID，再采集目标请求的引擎终态与有界后续解码事件。总负载归零、HTTP 状态、发送 RID 或协程取消不能单独证明指定 RID 已停止解码；本批保持引擎取消未验证。
- 在真实 Mac 和云端之间，经专用 SSH／转发链路验证断链、原调用去重、预算结算、新连接及新 invocation 恢复；用握手建立跨机因果顺序，不能直接相减不同机器的 monotonic 时间。真实 GPU、真实跨机网络、Windows 工具与训练均未由本批验证。
- 具体前置约束、固定 SGLang 源码依据、对照与证据缺口见[请求级取消及断网证据约定](model-cancellation-evidence.md)；现有调用和预算边界见[策略服务接口](../../contracts/policy-service-v1.md)。
