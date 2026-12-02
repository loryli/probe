# 实时语音面试：技术调研与选型

调研日期：2026-12-01。调研代码基线：`7889db5`。状态：技术选型依据；2026-12-02 已编写 Step 01–02 实时识别适配、定稿持久化和恢复页面代码，但尚未执行迁移、调用供应商或实测，进度见 [Stepmap](STEPMAP.md)。

配套文档：[产品 PRD](PRD.md)、[Architecture](ARCHITECTURE.md)。原有 [06 文档](../06-语音面试交互与协议.md)继续描述已实现的分段语音能力；这里设计它的下一阶段。

## 1. 结论

采用 **实时 ASR → 现有 Interview Agent → 流式 TTS** 的级联方案。浏览器通过同源 WebSocket 与 FastAPI 交换语音事件；回答保存、下一题决策和状态恢复继续使用现有 HTTP / SSE。

| 层次 | 本轮首选 | 选择理由与边界 |
| --- | --- | --- |
| 实时识别 | 百炼 `qwen3-asr-flash-realtime` | 官方仍列为稳定版；中文及夹杂英文术语是本项目的主要使用场景；有明确的中间文本、最终文本和 VAD 事件。识别质量尚未实测 |
| 面试决策 | 现有可配置 Qwen 文本模型 | 保留冻结目标、开场、追问额度、引用校验与证据账本，不创建第二套面试官 |
| 语音合成 | 百炼 `cosyvoice-v3-flash`，系统音色 | 官方提供独立 WebSocket 流式接口，按字符估算费用直观；只读已保存的正式问题。音色以试听选择，不做声音复刻 |
| 浏览器音频 | Web Audio / AudioWorklet，PCM | 采集、持续重采样和播放队列在设备侧完成；不在 2 核 2G 服务器部署识别模型 |
| 后端连接 | FastAPI WebSocket + `websockets` asyncio 客户端 | 小范围适配两种供应商协议，避免同步 SDK 阻塞事件循环；新增依赖版本在实施时锁定，本轮不安装 |
| 备选路径 | 现有分段录音转写、浏览器朗读、文字回答 | 由用户选择降级；不在失败后自动重发音频产生另一笔调用 |

这不是已验证的质量排名。首选依据是现有代码适配成本、业务可控性和官方接口的明确程度；较新型号仍是可替换候选。没有验证用户账号的地域、权限、额度或 Workspace ID。

## 2. 代码现状与缺口

| 已读代码 | 当前事实 | 对本阶段的影响 |
| --- | --- | --- |
| `frontend/src/components/VoiceAnswer.vue` | MediaRecorder 收集整段；停止后转成 16 kHz WAV，再上传；支持候选编辑、回听、原录音重试 | 可保留为兼容入口；增加 timeslice 不能直接变成供应商需要的 PCM 实时流 |
| `frontend/src/composables/useQuestionPlayback.ts` | 手动调用浏览器 speechSynthesis，录音时停止播放 | 可做手动朗读备选；不是稳定音色的云端 TTS |
| `frontend/src/composables/useInterview.ts` | 处理回答草稿、保存确认、事件恢复、暂停和复盘 | 继续作为业务状态入口；语音层不能另行推进场次 |
| `interview/transcription.py` | 完整音频 Base64 请求 Chat Completions，`stream=False`；有幂等任务、30 分钟草稿 TTL | 不能只改为 `stream=True` 就得到实时识别；新流式生命周期与原 45 秒调用不同 |
| `interview/service.py`、`opening.py` | 回答先保存，再决策；项目面试先介绍；纯题库直接推进原题 | 语音模块复用这些规则 |
| `interview/streaming.py` | 业务生成任务与 SSE；中间通道在单进程内 | 首期保持单 worker；SSE 不是音频传输通道 |
| `frontend/vite.config.ts` | `/interviews` 为 HTTP 代理，未配置 `ws: true` | 实施时补开发代理，不重写 Origin |
| `deploy/Caddyfile` | HTTPS / Basic Auth；跨站写保护只列 POST、PUT、PATCH、DELETE | WebSocket 的 GET 握手需要独立 Origin 校验 |

以上是静态阅读结论，不代表本轮运行验收。历史文档中的测试或延迟数字不计作本轮证据。

## 3. 架构路线比较

| 路线 | 优点 | 本项目的代价 | 选择 |
| --- | --- | --- | --- |
| 分段 ASR + 文本模型 + 浏览器朗读 | 现有实现可复用 | 停录后才开始识别，操作多；设备音色差异大 | 保留备选 |
| 实时 ASR + 文本 Agent + 流式 TTS | 可实时出字幕、连续问答；服务端完全控制提问与保存 | 需要音频队列、轮次结束控制；总延迟仍包含文本模型决策 | **主路线** |
| Qwen Omni / Audio Realtime 端到端 | 原生音频对话、自动轮替和打断能力，集成度高 | 原生自动响应可能先于现有配额校验和落库；若只让它朗读已保存问题，其端到端优势下降 | 保留后续实验 |
| 豆包实时语音端到端 | 官方有实时语音对话与打断协议 | 新供应商接入、账户与协议；同样要重新约束业务决策 | 对照候选 |
| 自托管 ASR / TTS | 自主控制推理和资料处理 | 占用有限服务器资源，还要维护模型、推理服务和延迟 | 本期不选 |
| 浏览器 SpeechRecognition | 接入表面简单 | 官方标为有限可用；平台识别服务和行为不统一 | 不作主路径 |

Qwen 官方当前同时列出 Omni、Audio Realtime 及独立 ASR / TTS 的多条协议路线；不能把一种模型的事件或 WebRTC 能力用于另一种模型。[Realtime 概述](https://www.alibabacloud.com/help/en/model-studio/realtime-api-overview)、[Omni 接入](https://www.alibabacloud.com/help/en/model-studio/omni-realtime-api)。豆包当前也有新旧两种实时接口，协议不能混用。[豆包接入必读](https://docs.volcengine.com/docs/doubao-voice/access-must-read?lang=zh)。浏览器识别兼容性依据：[SpeechRecognition](https://developer.mozilla.org/en-US/docs/Web/API/SpeechRecognition)。

**工程判断**：本产品的价值在于按资料和目标考察，而不是自由闲聊。现阶段保留一个决策者，比另建一个可直接说话的音频面试官更容易保障原题、追问与历史一致性。级联方案的延迟风险需要单独验收，不能用“实时识别”掩盖下一题仍需数秒生成。

## 4. ASR 选型细节

### 4.1 首选及替代项

官方实时识别指南目前仍列 `qwen3-asr-flash-realtime` 为稳定版，并列出新 `qwen-audio-3.1-asr-flash-streaming`、Fun-ASR-Realtime 等系列。前者为 JSON 中的 Base64 音频，其他系列存在不同的二进制流与参数体系。[实时识别指南](https://help.aliyun.com/zh/model-studio/real-time-speech-recognition-user-guide)。

优先实现一个 Qwen3 ASR 适配器。若技术词或口音识别不理想，再用相同样本比较 Qwen-Audio-ASR-Streaming / Fun-ASR。它们的热词与上下文能力可作为更换理由，但不能把其参数直接传入 Qwen3 ASR。[准确率优化](https://help.aliyun.cn/zh/model-studio/improve-asr-accuracy)、[Qwen-Audio-ASR / Fun-ASR SDK](https://help.aliyun.com/zh/model-studio/realtime-websocket-python-sdk-qwen-audio-asr-fun-asr)。

### 4.2 已核实的协议约束

- Qwen3 ASR 客户端配置使用 `input_audio_format: pcm`、16,000 Hz；音频通过 append 事件发送。采用服务端 VAD 做分句；其结束事件不能直接触发面试回答提交。
- VAD 模式不发送手动 commit；停止作答时发送 `session.finish`，等待尾句结果和 `session.finished`，再关闭上游。直接断开可能丢最后一段。
- 中间识别为同一 item 的 `text + stash` 快照，应替换预览；最终 `completed.transcript` 才固化该段，不能将每次预览重复追加。
- 官方案例内有 `pcm16` 及其他模型遗留字段示例；实现按对应客户端字段表、实际 `session.updated` 及选定模型核对，不能复制整段示例后假定兼容。

依据：[客户端事件](https://help.aliyun.com/zh/model-studio/qwen-asr-realtime-client-events)、[服务端事件](https://help.aliyun.com/zh/model-studio/qwen-asr-realtime-server-events)、[交互流程](https://help.aliyun.com/zh/model-studio/qwen-asr-realtime-interaction-process)。

不使用 ASR 情绪标签评价能力；不调用另一个模型“修正”技术词；不以标准答案替换识别结果。术语错字留给用户核对。

## 5. TTS 与播放选型

CosyVoice 使用独立 `/api-ws/v1/inference` 协议：开启任务、等待 task-started、发送文本、finish-task、接收音频到 task-finished。同任务使用同一 task_id。它与 Qwen ASR 的 session / input_audio_buffer 事件不是同一套协议。[WebSocket 接入](https://help.aliyun.com/zh/model-studio/cosyvoice-websocket-api)。

本期选择系统音色，输出 PCM / 24 kHz / 单声道，通过 Web Audio 排队播放。格式与采样率依据：[客户端参数](https://help.aliyun.com/zh/model-studio/cosyvoice-client-events)；任务完成与错误依据：[服务端事件](https://help.aliyun.com/zh/model-studio/cosyvoice-server-events)。PCM 位宽、字节序和选定音色输出需在实施接入时核对，不能按 ASR 格式反推。

当前官方通用指南推荐 Qwen-Audio-TTS，并提供 CosyVoice；价格页还列有 CosyVoice 3.5。它们是后续同句试听候选，本轮不宣称 v3-flash 音质或速度最优。首选 v3-flash 是为了使用明确的独立协议、可控成本和较小接入范围。[实时合成指南](https://help.aliyun.com/zh/model-studio/realtime-tts-user-guide)。

首次进入必须有“开始语音面试”的点击来请求权限和激活 AudioContext；移动端仍可能阻止后续播放，必须处理失败并提供“点击播放”。[自动播放限制](https://developer.mozilla.org/en-US/docs/Web/Media/Guides/Autoplay)、[AudioContext.resume](https://developer.mozilla.org/en-US/docs/Web/API/AudioContext/resume)。

## 6. WebSocket、WebRTC 与浏览器采集

本期选择同源 WSS：应用服务已是 FastAPI，主要为一对一、轮流说话，没有多人媒体转发需求；可以与既有 HTTP / SSE 并存。WebRTC / RTC / AOQ 在弱网及全双工场景值得再评估，但不为首期引入媒体服务器、TURN 或平台 SDK。

浏览器用 AudioWorklet 处理连续音频。真实 AudioContext 可能以 44.1 / 48 kHz 运行，要做跨块连续重采样及单声道混音，不把 `getUserMedia` 的采样率请求当成已经满足的事实。AudioWorklet 和麦克风需要安全上下文。[AudioWorklet](https://developer.mozilla.org/en-US/docs/Web/API/AudioWorklet)、[getUserMedia](https://developer.mozilla.org/en-US/docs/Web/API/MediaDevices/getUserMedia)。

原生 WebSocket 没有自动应用层背压；要检查 bufferedAmount 并限制缓存，网络落后时停止采集并保留草稿，不无限排队。[WebSocket](https://developer.mozilla.org/en-US/docs/Web/API/WebSocket)、[bufferedAmount](https://developer.mozilla.org/en-US/docs/Web/API/WebSocket/bufferedAmount)。

后端直接使用异步 WebSocket 客户端；关闭隐式代理与自动重连，除非显式配置；同一连接只有一个接收循环。依赖接口、Python 3.11 兼容性和 Uvicorn 的 WebSocket 支持在实施时一起锁定，不能依赖本机偶然已有的传递依赖。[websockets asyncio](https://websockets.readthedocs.io/en/stable/reference/asyncio/client.html)、[FastAPI WebSocket](https://fastapi.tiangolo.com/advanced/websockets/)。

## 7. 成本与小服务器

以下为调研时官方北京地域按量原价，非账号报价；不计免费额度、优惠、税费及未来调价：

| 项目 | 调研价格 | 估算口径 |
| --- | --- | --- |
| Qwen3 ASR Realtime | 0.00033 元 / 输入音频秒 | 以实际发送的音频估算，不能只算有文字的秒数 |
| CosyVoice v3-flash | 1 元 / 万计费字符 | 官方口径下一个汉字算 2 个字符，其他字符通常算 1 个 |

例：一场总长 30 分钟，实际发送 20 分钟音频、合成 2,000 个汉字，语音部分约 `1200 × 0.00033 + 4000 / 10000 × 1 = 0.796 元`。尚不含标点等计费字符、重复合成、原录音重试、文本决策、分析和复盘。若上行保持整场 30 分钟，ASR 估算变为 0.594 元。最终以供应商账单和实际 usage 为准。[官方价格](https://help.aliyun.com/zh/model-studio/model-pricing)。

2 核 2G 的初期定位是认证、音频转发、数据库与现有业务，不承担模型推理。16 kHz PCM16 单声道上行约 32 KB/s，3 分钟约 5.76 MB；Base64 约增加三分之一。若 TTS 使用 24 kHz PCM16 单声道，下行约 48 KB/s；这些是编码计算，不是容量测试。

首期建议全局同时只允许一场活跃语音连接，单 worker，有限缓存；原音频不写服务器磁盘。本期不增加 Redis，不因语音接入切换 MySQL；朋友并发使用前另做身份隔离和容量方案，共享 Basic Auth 不构成多用户产品。

## 8. 接入前必须解决与可延后事项

| 类型 | 事项 | 处理 |
| --- | --- | --- |
| 联调前置 | 账号的模型开通、地域、Workspace 与 WSS 地址匹配 | 实施时从控制台核对，不在聊天中发送密钥 |
| 手机前置 | 浏览器信任的 HTTPS、麦克风权限、播放激活 | IP 地址并非绝对不可用，但必须有受信任且匹配的证书；不承诺忽略证书告警即可录音 |
| 产品待确认 | 自动判定答完、自动提交默认是否开启 | 推荐先默认手动答完；连续播报与自动开麦单独取得本场授权；详细见 PRD |
| 发布前置 | 中文技术词、停顿、长回答、手机兼容性、总延迟 | 使用用户样本进行小范围验收，不宣称已通过 |
| 可延后 | 音色偏好、速度细调、热词供应商替换 | 配置化，不阻塞首条链路 |
| 可延后 | WebRTC、纯语音打断、声音复刻、自托管、多用户 | 有实际问题与数据后再投入 |

## 9. 后续验证计划（本轮未执行）

准备约 12 段匿名化样本，覆盖自我介绍、项目长答、SQL / RAG / LangGraph / BM25 / Qwen、数字百分比、2–5 秒思考停顿、口音与噪声。先比较文字错误和术语错误，再记录首个字幕、尾句定稿、下一问首声和费用；不要只试听一句“你好”。端到端候选若参与对比，也必须遵守相同计划、题目和不泄露答案的边界。

用户按仓库约定启动后验收；技术调研没有发送录音、简历或付费模型请求。2026-12-02 实现批次交付了 Step 01 代码，仍未启动服务、安装依赖、运行测试 / 构建 / 检查或真实语音调用，实际交付见 Stepmap。
