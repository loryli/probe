# 全双工语音面试 Architecture

更新：2026-12-08。当前方案：同时收音和播报，沿用既有面试业务。替代旧分层计划与播放 / 录音互斥设计。代码已调整，尚未运行验证。

## 最小结构

```mermaid
flowchart LR
    MIC[麦克风与 AudioWorklet] -->|PCM / input WS| ASR[Qwen 实时 ASR]
    ASR -->|预览、定稿、VAD| PANEL[RealtimeVoicePanel]
    PANEL -->|说话时取消| PLAY[PCM 播放队列]
    PANEL -->|完整文本 / 既有提交| AGENT[保存回答 → Interview Agent → 保存问题]
    AGENT -->|正式问题 / playback WS| TTS[CosyVoice]
    TTS -->|PCM| PLAY
    PLAY --> SPEAKER[扬声器或耳机]
```

没有新 Agent、消息队列、Redis、音频数据库或新表。录音输入与音频输出使用同一个现有 WS 路径的两个连接，各自取消；HTTP / SSE 继续负责回答保存、决策和场次恢复。

## 连接与生命周期

路径：`/interviews/{session_id}/voice?turn_id=...&connection_id=...`。

- 新客户端声明 `channel=input|playback`，第一条命令必须匹配 `input.start|playback.start`。
- 全双工页面为两个连接传同一个随机 `duplex_id`，仅保存在页面内存。同一场次和页面允许各一条输入、输出；其他页面、场次及同类重复连接拒绝。
- 未声明 duplex_id 的旧客户端继续独占。进程只运行一个 worker；收尾中的任务也有总数上限，不能无限积累。
- Origin、认证网关、当前题、帧大小、序号和现有时长限制继续生效。页面标识只负责并发归组，不替代认证。
- 定稿或播放结束先释放业务通道，再收束上游和 socket，避免下一轮被旧连接清理占用。取消合成可能已经产生费用。

复用既有事件：`input.start/audio/finish/cancel`、`input.speech_started/stopped`、`transcript.preview`、`segment.final`、`input.finalized`；播放仍用 `playback.start/audio/ack/finished/drained/ended/stop`。不为全双工新增第二套事件协议。

## 前端职责

Vue Router 分别提供 `/interviews/:sessionId?` 与 `/voice-interviews/:sessionId?`。两者复用 `InterviewWorkspace.vue` 的计划选择、场次控制、历史和复盘；路由 props 明确传入 text / voice，App 按工作区类型区分组件生命周期。切换类型时销毁原工作区，关闭录音、播报和原订阅，不沿用上一页的音频授权。API 路径仍为 `/interviews/...`。

`VoiceInterviewStage.vue` 管理语音专用中央区域：当前问题、实时面板、折叠的备用读题、文字修正和未提交语音草稿。文字工作区不挂载录音与播报组件。`useInterview(basePath)` 仅让新建、历史和删除后的页面导航留在当前工作区；回答、revision、幂等及复盘使用同一套 API。

`RealtimeVoicePanel.vue` 只协调本场授权、说话打断、停顿收尾和下一题衔接，复用：

- `useRealtimeVoice.ts`：识别与定稿、错误停止、数据库恢复。
- `useCloudQuestionPlayback.ts`：读正式问题、流式播放、取消与完整缓存。
- `useInterview.ts`：回答幂等提交、保存 ack、SSE 和失败恢复。

面板按场次挂载；等待下一问时即使 current_turn 暂时为空也保持挂载。题 ID 更新时旧语音候选先交给工作台单独保留，再重置识别。旧 finish 回调先检查 generation，不能关闭新录音的麦克风。

开始按钮内解锁并保留收音、播放 AudioContext，后续轮次复用。每轮识别正常结束后关闭麦克风和上游 ASR；正式下一题就绪后才开始该题识别，并同时读题。回读相同题目或 state 不重复启动。最近场次列表更新不阻塞下一问。

2026-12-08：采集 worklet 的加载 Promise 按 AudioContext 放入 WeakMap，同一上下文只加载一次，开始点击时提前加载；失败移除缓存，后续明确启动可重新准备。每题 ASR 建连时并行读取现有读题元信息接口，只保留一题的 Promise；这次查询不调用合成服务。ASR 准备好后播放复用查询结果，查询失败不自动重试；WS 服务端仍校验问题签名与当前题，缓存过期时沿用既有确认规则。实际采集和合成开始时点、回答保存与决策顺序不变。

## 打断与答完

1. ASR ready 后开始上行，随后读题；收音在整个播报期间保持开启，使用浏览器 echoCancellation。
2. 收到 `input.speech_started` 立即清空当前播放队列并取消合成；本轮 ASR 不关闭，保留用户打断开头。
3. 收到停止说话、字幕非空且播报停止后经过前端额外等待，或用户点「我答完了」，才建立一次提交意图；再次说话取消等待。前端等待可选 1.5 / 2.5 / 4 秒，默认 2.5 秒，也可只手动答完；字幕、播报状态或设置变化会取消旧计时并重新判断。「继续思考」关闭自动答完。
4. flush 最后音频，发送 session.finish，等待全部定稿与 session.finished；完整结果才能经现有提交函数保存。180 秒上限、异常、人工修改撤销自动意图。
5. 只有保存并得到正式下一题后自动继续。异常返回人工核对；不自动重发回答、重连 ASR 或重新合成。

检测打断依赖服务端 VAD 往返时间，当前没有额外的本地 VAD 模型或原生音频推理。回声误触发、长思考误答完及下一问生成耗时都必须真人验收，不能把接通接口称为低延迟达标。

## 保留的必要保护

定稿继续保存在 `InterviewVoiceAttempt`，30 分钟 TTL、幂等 ID、每分钟清理和迁移 `0016_interview_voice_attempt` 不变。只读恢复和草稿丢弃不调用模型；人工编辑与原录音不提供跨刷新恢复。

2026-12-04 防御性代码精简：同一录音是否已启动统一由数据库唯一键判断，移除重复的进程内录音 ID 字典及其半小时累计次数限制。实时 PCM 只经当前 WS 连续发送，不重传；服务端保留连续序号、帧格式、发送速率和时长校验，删除逐帧哈希与页面未使用的 `input.received` 回执。重复、缺失或乱序帧直接中断，不静默跳过。TTS 的进度确认用于限制待播队列，播放标识用于避免重复合成，两者继续保留。

TTS 只读数据库当前问题；沿用最多 2,000 字、120 秒音频、10 MiB / 8 项 / 30 分钟完整缓存、12 块发送窗口、4 秒浏览器队列。本场授权涵盖正常下一题合成；独立读题和重启后的新语音流程仍需明确点击，不自动重试失败调用。

暂停、后台、断网或设备异常终止自动流程和音频资源。用户主动恢复后读取现有状态；未使用的旧题语音文字保留在工作台，不自动并入新题。日志只含关联 ID、阶段、错误码与计时，不含正文或密钥。

验收集中在 [Stepmap](STEPMAP.md)，运行配置集中在[根 README](../../README.md)。
