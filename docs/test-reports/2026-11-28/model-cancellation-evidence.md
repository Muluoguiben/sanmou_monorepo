# 模型请求级取消与 Mac 断网：验收证据约定

日期：2026-11-28。适用范围是现有 `policy-service-v1`、项目 HTTP 网关和已固定的 SGLang 0.5.22 配置。本文定义后续验收需要保存什么；本轮本地模拟、源代码检查或这份约定都不表示云端验收通过。2026-10-29 的[云机回环异常结果](../2026-10-29/gateway-resilience-preparation.md)仍按其原始范围保留：协程取消和聚合负载回零，不能证明指定模型请求停止解码。

## 版本依据与请求关联

此前 native receipt 固定的 SGLang 源码为 `baa9befa381511cd4d56f83980951e5a45fffc6d`；评估其他版本必须重新核查，不把该版本静态行为套用于新版本。该版本的 [ChatCompletionRequest 接受 rid 字段](https://github.com/sgl-project/sglang/blob/baa9befa381511cd4d56f83980951e5a45fffc6d/python/sglang/srt/entrypoints/openai/protocol.py#L913-L914)，[chat 路径将其传给 GenerateReqInput](https://github.com/sgl-project/sglang/blob/baa9befa381511cd4d56f83980951e5a45fffc6d/python/sglang/srt/entrypoints/openai/serving_chat.py#L1201-L1231)。这是静态接线依据；本轮未重新运行该版本引擎。

后续使用一次性、固定宽度的随机 RID，例如 128 位随机值的 32 位小写十六进制；每次上游发送使用不同 RID，同一验收批内检查重复并拒绝重用。RID 不从用户、游戏资料或认证信息派生。固定版本的 [scheduler 用前缀匹配取消](https://github.com/sgl-project/sglang/blob/baa9befa381511cd4d56f83980951e5a45fffc6d/python/sglang/srt/managers/scheduler.py#L5070-L5083)：不得发送空 RID、短前缀或 `abort_all`；隔离运行时内也应验证其他活动 RID 不会与目标发生前缀匹配。固定长度与批内去重降低误匹配，跨批随机生成并非数学上的绝对唯一。

记录一条可复验的关联链：本轮运行标识、`invocation_id`、完整 `PolicyRequest` 的 SHA-256、manifest／native receipt 摘要、实际发送的 native HTTP 正文字节 SHA-256、RID、事件序号和来源。注入 RID 后的原生正文摘要单独计算，不能替换已有 `PolicyRequest` 或 manifest 哈希。只记录脱敏字段；不把 Bearer、私钥、运行时 token、用户截图或真实账号资料写进日志。`RID 已生成`、`HTTP 正文已发出`、`引擎实际接收/运行`是不同事件；重试或第二次 native 发送必须独立可见，不能用一次准备事件冒充实际发送。

## 引擎级取消如何判定

在用户授权的独占测试服务中，用合成长请求和独立可识别的 RID 收集以下材料；每条事件应注明来源、版本、顺序／时间和 RID，日志覆盖范围、丢失情况及摘要可独立核验：

1. **事前绑定**：固定权重、tokenizer、模板、采样、服务启动配置和实际代码版本；同时保存 PolicyRequest／manifest／receipt 与 native 正文的摘要、RID 映射。receipt 自报校验不替代现场进程、配置和版本检查。
2. **确实在运行**：保存能将目标 RID 与引擎接收、运行阶段关联的记录，再触发超时或断连。仅 HTTP 请求已发出、总负载上升、内存占用变化，不能单独证明目标 RID 进入了解码；请求提前自然结束时记为未覆盖。
3. **接收取消与终态分开**：保存目标 RID 的取消触发、网关／HTTP 层变化、引擎收到的取消事件，以及该 RID 在引擎中的明确终态、完成原因与资源清理记录。若连接已断开，不能假定终态仍会返回原客户端；需在授权的独占服务内采用可核查的请求级观测，记录观测方式与开销。不能将未捕获到事件写作已发生。
4. **停止解码的有界观察**：为目标 RID 保存具有连续调度序号的解码批次／输出事件，覆盖取消前、引擎终态及之后足够多次实际调度；在约定的观察窗内确认终态后目标 RID 不再进入解码批次。固定版本对运行中请求先设置 `to_finish`，仍可能再执行一次 decode forward，然后才进入清理；[相关调度逻辑](https://github.com/sgl-project/sglang/blob/baa9befa381511cd4d56f83980951e5a45fffc6d/python/sglang/srt/managers/scheduler.py#L5184-L5199)和[终态更新](https://github.com/sgl-project/sglang/blob/baa9befa381511cd4d56f83980951e5a45fffc6d/python/sglang/srt/managers/schedule_batch.py#L1762-L1769)说明为何单条 abort 日志不是停止解码的终态证明。观察窗只支持窗内结论，不扩大为无限期证明。
5. **对照与完整性**：同一模型配置下设置未取消的独立长请求作为对照，确认请求确实能继续解码并自然完成，观测器持续工作；保留各自完整 RID、事件顺序和来源。对照过早自然结束、目标与对照串 RID、监测未覆盖取消前运行阶段、终态原因不明或日志存在缺口时，结果为未确认，而不是通过。

`/v1/loads`、GPU 显存／进程和健康检查可作为整体空闲与恢复的辅助记录。它们不能替代 RID 级证据；同样，HTTP 200／504、网关计数、协程 `cancelled`、一次 `abort_request` 返回或 scheduler 的“收到 abort”记录也不能各自证明目标 RID 已停止解码。未满足上述材料前，保持 `engine_abort_verified=false`；不要把本机模拟写成真实 SGLang 结果。

## Mac 到云端的断链与恢复

未来真实跨机器实验应固定 Mac、专用隧道和云端运行时／模型标识，建立首次正常访问基线，然后：

1. 通过握手确认同一 invocation／request hash 对应的 native RID 已在云端进入运行，再只切断本轮测试自建转发器的现有双向连接。记录 Mac socket／隧道事件、云端网关断连事件与对应的后端结束事件；不通过更改全机网络或停止用户既有服务制造故障。
2. 在同一 adapter 生命周期内核验失败调用不发布工具提议、不隐式重发或重复派发；用量未知按原有预算合同保守结算，pending 最终清零。不能将这一生命周期内的去重扩大为跨进程 exactly-once。
3. 重建一条新的测试连接，确认原 invocation 的重复提交按现有合同被拒绝且上游计数不增加；再使用新的 invocation 发正常请求，核对响应、manifest 和预算。分别记录连接恢复与原请求终态。
4. Mac 与云端的 monotonic 时钟属于不同时间域，不能直接相减；用门禁／握手确定因果先后。要计算跨机耗时，应另存时钟同步方法和误差。真实游戏输入保持为 0。

本机可控 TCP 中继和合成后端只能检查客户端／网关在模拟链路上的行为；它们不是 SSH、互联网或两台真实设备的验收。下一次真实 GPU 及网络实验仍需单独明确授权；不得因此修改现有服务或删除用户运行时。
