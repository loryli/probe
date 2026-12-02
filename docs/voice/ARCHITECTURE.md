# 实时语音面试 Architecture

日期：2026-12-01。设计代码基线：`7889db5`。状态：目标架构；2026-12-02 Step 01–04 已交付实时识别、定稿恢复、异常收束、清理和当前问题云端播报代码，待迁移与用户验收，S1 未验收。连续问答与自动流程未实现，实际进度见 [Stepmap](STEPMAP.md)。

关联：[技术选型](RESEARCH_AND_SELECTION.md)、[产品 PRD](PRD.md)。本文总体描述目标契约；当前已实现 WS 的 input / transcript / segment、心跳、input.status 与 input.restored，以及持久化表、草稿列表 / GET / DELETE、单 worker 遗留收束、定时清理和 S1 异常停止 / 人工恢复。Step 04 增加当前问题只读播放配置、playback 系列与 TTS；自动聆听和自动提交仍为后续设计。新增表迁移已交付，未实际执行；异常矩阵未运行。

## 1. 约束与架构决策

1. 面试业务只有一个权威：数据库中的场次与轮次，由现有 InterviewService 推进。
2. 新语音通道只负责当前正式问题的播放、当前回答的转写草稿；不能创建问题、改变目标或直接提交答案。
3. 前端把用户决定的最终文本送回既有 `/answers/stream`。实时识别和自动答完只是输入方式；服务端仍校验当前题、幂等键与场次状态。
4. 使用级联云端模型：Qwen3 ASR Realtime、现有 Qwen 文本模型、CosyVoice v3-flash。两个语音协议分别适配，绝不相互透传。
5. 首期单进程、单 worker、全局一条活跃语音工作台连接；不增加 Redis、消息中间件、独立媒体服务或新的 Agent。
6. 本期默认受控轮流说话。播放时不上行麦克风；手动打断立即停止本地音频，之后进入识别。说话自动打断不纳入首期保证。

## 2. 系统组件

```mermaid
flowchart LR
    subgraph Browser[Vue 浏览器工作台]
        UI[语音交互与字幕草稿]
        IN[AudioWorklet 采集与重采样]
        OUT[Web Audio 播放队列]
        FLOW[既有 useInterview]
    end
    subgraph App[FastAPI 单进程]
        WS[Voice WebSocket 协调]
        ASR[Qwen ASR 适配器]
        TTS[CosyVoice TTS 适配器]
        API[既有 HTTP 与 SSE]
        IS[InterviewService 与执行租约]
        BG[后台分析与复盘]
    end
    DB[(SQLite 或已配置 MySQL)]
    CLOUDASR[百炼实时识别]
    CLOUDTTS[百炼流式合成]
    LLM[现有文本 Qwen]
    IN -->|分块 PCM| WS
    UI <-->|同源 WSS 控制与字幕| WS
    WS -->|音频分块| OUT
    WS <--> ASR
    WS <--> TTS
    ASR <--> CLOUDASR
    TTS <--> CLOUDTTS
    UI -->|最终文本| FLOW
    FLOW <-->|提交 ack 与正式状态| API
    API --> IS
    IS <--> LLM
    IS --> DB
    WS -->|校验当前题与保存定稿草稿| DB
    API --> BG
    BG --> DB
```

### 2.1 源码落点建议

仅在实现相应功能时添加文件，不预建空模块：

| 位置 | 职责 |
| --- | --- |
| `frontend/src/components/RealtimeVoicePanel.vue`（新增） | 连续模式状态、字幕、答完、重播、切文字；不复制业务状态机 |
| `frontend/src/composables/useRealtimeVoice.ts`（新增） | 绑定当前题、连接、事件去重、草稿合并和资源释放 |
| `frontend/src/audio/` 中必要的 worklet 与音频工具（新增） | 实际采样率转换、PCM 打包和有界播放，不放业务规则 |
| `frontend/src/views/InterviewWorkspace.vue`（扩展） | 选择交互方式、挂载面板、统一麦克风与播放互斥 |
| `frontend/src/composables/useInterview.ts`（复用为主） | 继续拥有回答提交、保存确认、状态恢复、暂停结束；增加最小的“定稿提交”接缝 |
| `interview/voice.py`（新增协调模块） | 一条连接的生命周期、权限 / 状态核对、调用适配器、草稿写入、限流与取消 |
| `interview/voice_providers.py`（新增） | 两个小型异步客户端，隐藏 ASR 与 TTS 的事件差异；不做通用插件系统 |
| `interview/router.py`、`schemas.py`（扩展） | 路由和严格事件契约；WebSocket 异常需单独映射，不能依赖 HTTP 异常处理器 |
| `interview/models.py` 与一份新迁移 | 最小实时草稿记录，保留已有分段转写表含义 |
| `main.py` lifespan（扩展） | 关闭活跃连接与供应商任务，再关闭数据库 |
| `frontend/vite.config.ts`、`deploy/Caddyfile`（扩展） | WS 开发代理、生产认证与来源约束 |

保留 `VoiceAnswer.vue`、`transcription.py`、`useQuestionPlayback.ts` 的兼容入口。现有分段转写 45 秒调用上限 / 65 秒运行判定不能直接套到持续 180 秒的实时采集。

## 3. 状态分层

业务层继续使用现有 active / paused / completed，以及 self_introduction / project_introduction / technical 等阶段。语音层不增加一种业务上的“语音场次状态”。

```mermaid
stateDiagram-v2
    [*] --> ready
    ready --> connecting: 点击开始或继续语音
    connecting --> speaking: 播放正式问题
    connecting --> listening: 明确开始回答
    speaking --> listening: 播放完且已授权自动聆听
    speaking --> listening: 手动打断并回答
    listening --> thinking: 点击继续思考
    thinking --> listening: 点击继续回答
    listening --> finalizing: 手动答完或自动倒计时完成
    finalizing --> reviewing: 手动核对模式或结果有缺口
    finalizing --> submitting: 连续模式且结果完整
    reviewing --> listening: 明确补录
    reviewing --> submitting: 确认提交
    submitting --> deciding: 收到保存 ack
    deciding --> ready: 收到正式下一问
    connecting --> interrupted: 连接失败
    listening --> interrupted: 断网或设备异常
    finalizing --> interrupted: 尾句超时
    interrupted --> reviewing: 保留可核对文字
    ready --> paused: 暂停
    speaking --> paused: 暂停
    listening --> paused: 暂停
    paused --> ready: 用户恢复并回读状态
    ready --> closed: 结束或离开
    deciding --> closed: 场次结束
```

图中是主要转换；任何状态都响应结束、离开或服务端场次失效并进入清理。临时停播、暂停、网络异常均不等于丢弃草稿。`submitting` / `deciding` 的权威状态来自 useInterview，而不是语音面板自己的推测。

所有异步回调核对 `(session_id, turn_id, connection_id, attempt_id / playback_id, generation)`。切题、换场次或取消后 generation 失效；旧回调只清理旧资源，不更新新题 UI。

## 4. 实时识别与回答提交时序

```mermaid
sequenceDiagram
    participant U as 用户
    participant B as 浏览器
    participant V as FastAPI 语音通道
    participant A as 云端 ASR
    participant D as 数据库
    participant I as 既有答案 API 与 InterviewService
    U->>B: 开始回答
    B->>V: input.start(attempt_id, 当前 turn_id)
    V->>D: 校验当前题，原子创建 attempt
    V->>A: 建立连接并配置 VAD
    A-->>V: 配置确认
    V-->>B: input.ready
    loop 每约 100 ms
        B->>V: input.audio(seq, PCM Base64)
        V->>A: append
        A-->>V: 预览或某段定稿
        V-->>B: transcript.preview / segment.final
        V->>D: 仅定稿段有界持久化
    end
    U->>B: 我答完了
    B->>V: input.finish(last_seq)
    V->>A: session.finish（VAD 模式不发 commit）
    A-->>V: 尾句完成与 session.finished
    V->>D: ready + 完整定稿
    V-->>B: input.finalized
    B->>I: 既有 answers/stream(final_text, request_id, turn_id)
    I->>D: 保存回答与幂等分析任务
    I-->>B: ack：已保存
    I->>I: 既有目标、追问与配额决策
    I->>D: 保存正式下一问
    I-->>B: SSE state：正式问题
    B->>V: 新题建立新连接并请求读题
```

S1 在 finalized 后进入人工核对再提交。S2 的“我答完了”预先记录一次明确的提交意图，收齐定稿后自动调用同一个提交函数；如果最终化不完整，撤销提交意图、进入核对。用户在按钮锁定前编辑、暂停、取消或换题，也撤销自动意图。

只有用户答完或已授权的自动答完能产生提交意图；采集到达 180 秒、页面隐藏、暂停和设备异常只能收束采集，不创建该意图。同题多次补录按明确的追加顺序合并，已有人工文字由用户决定是否一并提交。

先停止继续采集，发送最后一帧并等待本地发送队列排空，再发 finish。接收 seq 确认只代表本服务接收，不代表供应商已识别；上游 append 没有逐块确认，不能宣称端到端可精确续传。最终化有独立超时，到期保留已确认段并标记 interrupted，绝不以已有前缀冒充完整识别。

## 5. 新语音契约草案

### 5.1 连接范围

新增 `WS /interviews/{session_id}/voice?turn_id={id}&connection_id={uuid}`。连接固定当前问题，不跨题复用；一题可在明确操作后依次创建多个采集 attempt，追加为同一个最终回答。场次控制、答案、报告继续使用现有接口。

连接建立本身不调用供应商。通过鉴权、严格 Origin、场次状态校验与并发限额后接受；收到合法 `input.start` 或 `playback.start` 才允许付费调用。客户端不能传模型名、供应商地址、任意待朗读文本或系统提示。

同一场次已有连接时拒绝第二条，不自动踢走旧设备。正常结束 / 超时后释放占用；进程内登记与单 worker 部署相配套，不把它宣传为分布式互斥。

每次 start / finish / playback 请求都重新核对当前题与场次。正常控制请求成功后通知本进程语音协调器取消对应资源；来自另一页面的变更另用约一秒一次的短查询发现，不依赖旧连接自觉停止。暂停后允许收束已经发送音频并保存原题草稿，但禁止自动提交或继续上传；答案入口仍以实时业务状态拒绝旧题提交。

### 5.2 应用层事件

首期浏览器与本服务统一使用 JSON 文本帧，音频为 Base64，以减少自定义二进制封包、元信息对齐与晚到音频的问题。约三分之一带宽开销换取较小实现范围；不代表供应商 TTS 也使用 JSON 音频，上游二进制由适配器转封装。

公共字段包括 `v: 1`、`type`、`event_id`、`turn_id`；连接已绑定 session 与 connection，服务端响应带回 connection_id。涉及识别的消息带 attempt_id，涉及播放的消息带 playback_id。Pydantic 禁止未知控制字段、限制字符串长度和枚举。

| 方向 | 事件 | 作用 |
| --- | --- | --- |
| 客户端 → 服务端 | `input.start` | 客户端生成 attempt_id；请求开始一次采集，不提交回答 |
| 服务端 → 客户端 | `input.ready` | 上游配置已确认，之后才发送音频 |
| 服务端 → 客户端 | `input.restored` | 重放已有 attempt，返回 draft 对象后关闭连接；不调用供应商，客户端不发送音频 |
| 客户端 → 服务端 | `input.audio` | attempt_id、递增 seq、PCM Base64；服务端验证解码大小和顺序 |
| 服务端 → 客户端 | `input.received` | 累计已接收 seq，合并发送用于排查与 finish 核对；不是供应商确认 |
| 服务端 → 客户端 | `input.speech_started` / `input.speech_stopped` | 当前 attempt 的语音活动，供字幕和自动答完控制；不是一轮回答的完成事件 |
| 服务端 → 客户端 | `transcript.preview` | segment_id、revision、整段 preview；替换同段，不能累计拼接重复前缀 |
| 服务端 → 客户端 | `segment.final` | 同段最终文字及顺序；以段 ID 去重替换，持久化成功后再标为可恢复 |
| 客户端 → 服务端 | `input.finish` | last_seq 与停止原因；停止上行并收尾，不保存面试答案 |
| 服务端 → 客户端 | `input.finalized` | 完整文本、状态 ready；只有收到上游最终完成并成功保存才发送 |
| 客户端 → 服务端 | `input.cancel` | 放弃本次继续识别、释放上游；已发生调用不能撤销费用 |
| 客户端 → 服务端 | `playback.start` | 请求朗读当前正式问题，附 playback_id；文本由服务端读取 |
| 服务端 → 客户端 | `playback.started` / `playback.audio` / `playback.finished` | 已知音频格式、递增 seq、音频数据与合成完成；合成完成不代表设备播完 |
| 客户端 → 服务端 | `playback.stop` / `playback.drained` | 停止 / 本地已播完。drained 只驱动语音交互，不推进业务 |
| 客户端 → 服务端 | `playback.ack` | Step 04 新增：设备按序播完音频块后确认累计 seq；限制服务端继续发送，不视为面试回答 |
| 服务端 → 客户端 | `playback.status` / `playback.ended` | 重放只读原播放状态；ended 确认收到本地 drained，不触发录音 |
| 双向 | `ping` / `pong` | 应用存活，不能替代麦克风或音频健康检查 |
| 服务端 → 客户端 | `voice.error` / `voice.closed` | 稳定错误码、是否保留草稿、可用动作；不透出供应商原始异常 |

以 attempt_id、playback_id 和单调序号处理重复命令；同 attempt 的 start / finish 重放只返回原状态，不能重开模型。input.audio 相同 seq 且内容不一致视为协议冲突；缺序、格式异常或超限终止采集并保留已有段，不自动补传旧音频。单连接串行接收，另一协程读取供应商事件，一个发送队列向浏览器发消息，避免并发写帧交错。

供应商 item 在创建 / 提交时确定段顺序，结合 previous_item_id 排序，不能按“最终识别先返回哪段”排序。每段预览 revision 递增，重复 final 不追加；所有已知段完成且收到 session.finished 后才给出完整 finalized。任一段失败则保留成功段并标记不完整。

Step 02 已新增只读 `GET /interviews/{session_id}/voice-drafts/{attempt_id}`，返回已定稿段、状态、错误和 expires_at；同题发现入口为 `GET /interviews/{session_id}/voice-drafts?turn_id=...`，最多返回最近 20 条有效记录。不触发重连、识别或答案提交。外场次 attempt 返回 404；过期、已丢弃或非当前题不返回正文。`DELETE /interviews/{session_id}/voice-drafts/{attempt_id}` 丢弃正文并保留幂等记录，迟到写入不允许复活。Step 03 新增可选 turn_id 查询参数：记录尚未创建时校验当前题，写入 cancelled 标识，避免取消与 start 竞争导致草稿复活。WebSocket 不自动出现在 OpenAPI，以本文与代码维护；HTTP 定义按原约定重新导入 Apifox。

### 5.3 供应商映射

| 本服务动作 | ASR 适配 | TTS 适配 |
| --- | --- | --- |
| 初始化 | 独立 realtime WSS + model，session.update，确认配置 | 独立 inference WSS，run-task，等待 task-started |
| 输入 | PCM Base64 → input_audio_buffer.append | 服务端保存的正式问题 → continue-task |
| 输出 | text/stash → preview；completed → segment.final | 二进制音频 → 有 playback_id 的 playback.audio |
| 正常结束 | VAD 模式 session.finish → session.finished | finish-task → task-finished；继续收完尾音 |
| 取消或断线 | 关闭当前上游，明确当前文本可能不全 | 关闭任务 / 连接，丢弃晚到音频；不改变问题 |

具体字段依据[ASR 客户端](https://help.aliyun.com/zh/model-studio/qwen-asr-realtime-client-events)、[ASR 服务端](https://help.aliyun.com/zh/model-studio/qwen-asr-realtime-server-events)、[ASR 收尾流程](https://help.aliyun.com/zh/model-studio/qwen-asr-realtime-interaction-process)与 [TTS WebSocket](https://help.aliyun.com/zh/model-studio/cosyvoice-websocket-api)。实现前核对选定型号和地域，不将旧示例混入新协议。

## 6. 音频与轮替

### 6.1 输入与播放

- 输入推荐 16 kHz、单声道、PCM signed 16-bit little-endian，约 100 ms 一块（约 3,200 字节）；从实际设备采样率连续重采样，跨块保留滤波 / 相位状态，避免简单跳点造成失真。
- 采集请求 echoCancellation / noiseSuppression，但支持与效果取决于设备；不承诺仅靠这些设置就能全双工无回声。无原生兼容时进入既有分段流程，不静默使用另一识别服务。
- 播放推荐 24 kHz PCM，最终位宽 / 字节序以所选 TTS 输出确认。播放使用自己的时钟和可取消队列；不逐块调用只接受完整文件的解码流程。
- 播完事件以本地队列真正耗尽为准，不能在供应商 task-finished 就自动开麦，否则尾音可能进入识别。
- 开始人工编辑、回听原录音、浏览器备用读题、云端播放与麦克风采集统一互斥；清理时停止 AudioBufferSource / worklet 队列，不只取消网络。

### 6.2 自动答完属于应用控制

ASR VAD 只拆分一份回答内的句子。应用结合最近 speech_started / speech_stopped、输入音量、pending 段和前台状态，判断是否出现“可能答完”。建议初值与 PRD 一致：800 ms 分句，2.5 秒结束候选，2 秒可取消倒计时。

必须有非空最终段、无未完成片段、无掉音、未编辑 / 思考 / 暂停；再说话就取消候选。服务端 VAD 事件抵达较晚或时间不确定时宁可回到手动答完；不因前端计时器触发就提交半句。自动流程只从本场明确开启后生效。

## 7. 持久化与恢复

### 7.1 最小新增记录

建议新增一张 `InterviewVoiceAttempt` 表，用于识别尝试与已定稿草稿。它不是新的面试轮次、通用任务平台或音频资产库。

| 字段组 | 建议内容 |
| --- | --- |
| 身份 | id（客户端 attempt UUID）、session_id、turn_id，外键随场次删除 |
| 生命周期 | connecting / capturing / finalizing / ready / interrupted / failed / expired；created_at、updated_at、expires_at |
| 定稿 | 有序 segments JSON（段 ID、索引、定稿文字），最终拼接 transcript，总长 ≤ 8,000 字 |
| 运行保护 | owner_token、last_received_seq；token 仅服务端使用，旧任务条件更新不得覆盖新状态 |
| 诊断 | 稳定 error_code、是否完整；可记录模型与参数版本，不记录密钥、音频和预览正文 |

开始前短事务创建唯一 id，重复 id 核对归属后只读原任务；音频调用不持有事务。定稿按段短事务条件更新，检查 owner 与有效状态；中间预览留内存，不每 100 ms 写数据库。TTL 建议从尝试创建起 30 分钟，过期清除草稿正文并保留轻量幂等记录到场次删除；定时轻量清理与读取时清理结合，不继续宣称“到期立即消失”却只被动清理。

现有 `InterviewTranscription` 继续管理完整 WAV 的分段任务，不改变其状态、45 秒超时和音频哈希幂等语义。Step 02 已交付 `InterviewVoiceAttempt` 与 `0016_interview_voice_attempt` 迁移：实际状态为 capturing / finalizing / ready / interrupted / cancelled / expired；有序定稿 JSON 用于拼接 transcript，不重复存两份正文；owner_token 用于条件写入，音频序号校验仍在连接内维护。只读接口将不存在于本进程存活集合的运行 owner 显示为 interrupted，不自动调用模型；退出时尽力收束。

Step 03 在 lifespan 对外接收请求前将遗留实时运行记录写为 interrupted，错误码 voice_process_restarted；只限单 worker。随后每 60 秒按到期顺序分批清空正文，实时与分段各最多 200 条，保留 ID。关闭实时语音开关也维护草稿；数据库故障只记录脱敏提示，不自动迁移或识别。读取到期立即屏蔽正文，清理存在调度、积压和故障延迟。语音握手、客户端读取、供应商处理与状态守卫共用有界生命周期，错误后取消并回收其他协程；未就绪音频不接收。

进程启动后将没有本进程存活 owner 的遗留运行尝试收束为 interrupted，保留定稿；应用 lifespan 退出时同样取消连接并尽力收束。此恢复策略依赖单 worker，扩为多进程前必须重新设计 owner 存活判断，不能直接沿用“本进程找不到就失效”。

### 7.2 恢复保证与限制

| 情况 | 保证 | 不保证 |
| --- | --- | --- |
| 当前页断线 | 保留已收到定稿，预览单独提示；只读恢复成功写入的部分 | 无缝续传供应商输入缓存、实时原音频重试；原音频重试目前仅在旧分段入口 |
| 刷新 | 先读取原场次，再按已知 attempt_id 读取有效定稿 | 原始录音、未定稿片段、本页人工编辑的恢复 |
| 服务器重启 | 已提交答案与已保存定稿保留；过期运行尝试标记 interrupted | 恢复原云端连接、自动重新识别或播报 |
| 当前题变化 | 原 attempt 不应用于新题；提供复制或明确追加选择 | 静默把旧答发给新题 |
| 提交结果未知 | 现有 GET / SSE 与同 request_id 核对 | 根据音频已识别就推测回答已保存 |

浏览器最多在 sessionStorage 记录 attempt ID 与题 ID，不用它保存全文代替数据库。读取 interrupted 草稿不会付费。补录使用新 attempt_id；明确重识别原音频会新建一次尝试并提示可能重复计费，不能重用原 attempt 假装没有发生新调用。

### 7.3 TTS 去重范围

同连接 playback_id 重放只回原状态。服务端进程内按 `(session_id, turn_id, text_hash, model, voice, format)` 合并正在合成的请求，并有界缓存已生成音频；重播优先本页 / 服务缓存。

客户端重复收到 state 不自动播放。刷新、重连、缓存失效或服务重启后不会后台合成；用户明确重播时可能产生新费用。此处不承诺跨进程 exactly-once，也不为 TTS 新建持久化音频库。中断播放先停止本地，再取消网络和服务任务；已生成音频可能已计费。

**Step 04 实际实现**：`GET /interviews/{session_id}/voice-playback?turn_id=...` 只读当前已保存的面试官问题，返回 signature / cached / sample_rate。播放使用现有 WS，`playback.start` 包含 playback_id、signature、allow_synthesis，不接受正文。缓存未命中且没有显式 allow_synthesis 时拒绝合成；前端在未命中时提示可能计费并确认。配置、问题和指纹不一致也拒绝。

完整音频缓存最多 10 MiB、8 项，TTL 30 分钟；播放标识最多 256 个，进程内保留 30 分钟。同标识只回状态，显式重播新建标识并优先复用完整缓存；部分音频不缓存。全局一条连接覆盖 ASR 与 TTS，第二页返回占用提示，尚未实现多监听者共享合成流。进程重启清除音频缓存和播放标识。

上游独立 inference WSS 先 run-task 并等待 task-started，之后发送当前问题、finish-task，继续读取音频直至 task-finished。依据 [CosyVoice 接入文档](https://help.aliyun.com/zh/model-studio/cosyvoice-websocket-api)、[客户端事件](https://help.aliyun.com/zh/model-studio/cosyvoice-client-events)及[服务端事件](https://help.aliyun.com/zh/model-studio/cosyvoice-server-events)。实现不调用 SDK 或增加依赖，现有 websockets 负责传输；供应商日志关闭，不记录问题正文和音频。

浏览器将 PCM16 LE 单声道转换为 AudioBuffer，以 [AudioBufferSourceNode](https://developer.mozilla.org/en-US/docs/Web/API/AudioBufferSourceNode) 的 ended 事件确认顺序；合成完成后等待全部节点结束，再发 drained。服务端最多 12 块未确认音频，浏览器排队最多 4 秒。配置允许 16 / 24 kHz，实际格式与设备播放仍待验收。项目限制问题最多 2,000 字符、音频最多 120 秒；超限不会截改问题。暂停、切题、后台、断网、音频挂起和手动停止均取消本次播放，不自动继续。

## 8. 资源、并发与计费边界

以下为首期保护建议，实施时集中配置并随试用调整：

| 资源 | 建议边界 |
| --- | --- |
| 活跃语音工作台 | 全局 1 条连接；同场不并发采集 / 云端播放 |
| 单次采集 | 180 秒；到时收尾保留，不自动提交；同题可显式补录 |
| 单块上行 | 目标 100 ms，解码后最高 16 KiB；限制 JSON 总帧、每秒帧数和 Base64 解码前长度 |
| 未发送上行 | 约 3 秒音频预算；达到阈值即停止，不悄悄丢块继续自动提交 |
| 建连 / 收尾 | 初值分别 10 秒 / 5 秒；超时失败可见，不无限等待 |
| 连接存活 | 心跳约 15 秒，约 45 秒无响应断开；无活动准备态约 60 秒释放 |
| 输出缓存 | 单连接队列与全局缓存分别有界；全局 TTS 缓存建议 ≤ 10 MiB、TTL ≤ 30 分钟 |
| 本页音频 | 只保留当前未使用草稿的有限采集，建议最多两段；超过先提示核对 / 丢弃，不无限拼接 |

序列化与解码在限长后进行；控制事件也限速，不能仅限制原 PCM 大小。接收、供应商发送、供应商接收、浏览器发送分离为有界队列；供应商或客户端任一失败，取消关联协程并收束到同一终态。播放队列积压不能积累到无界 AudioBuffer；超限停播并显示文字备选，不能丢掉中间音频后假报播放完整。

ASR 只在确实聆听时存在，思考长停顿可主动停止并显式继续；决策等待、暂停和后台关闭上游。TTS 只合成当前正式问题，不预生成未来问题。云端握手或收发失败后不自动重连付费会话；连接库的无限重连迭代器不能直接作为业务恢复策略。

2 核 2G 可作为单人转发方案的起点，但不是容量保证。复用 SQLite 与当前单 worker；不要同时在小服务器做整份 OCR 等重 CPU / 内存工作而承诺语音稳定。朋友并发、多个 worker 和账号隔离需要独立设计，到时再决定共享任务 / 连接协调与数据库，不在此提前增加 Redis。

## 9. 安全与部署

- 公网仅暴露网关 HTTPS / WSS，后端继续回环监听；同一个认证策略覆盖新 WS 路径及草稿 GET。Origin 校验不能代替身份认证。
- 现有 Caddy 的跨站写规则未覆盖 GET Upgrade。后端在 accept 前做精确 Origin 白名单，拒绝缺失、null、其他网站；同时由网关保护握手。生产来源按明确配置，不从不可信 Host / Forwarded 直接拼白名单。
- 开发允许明确的 Vite `http://127.0.0.1:5173` 等来源，代理补 `ws: true`，不启用 rewriteWsOrigin 来掩盖来源。[Vite 代理文档](https://vite.dev/config/server-options.html#server-proxy)。
- Caddy reverse_proxy 支持 WebSocket 升级；仍需核对实际网关的认证与连接超时，不增配模型请求重试。[Caddy reverse_proxy](https://caddyserver.com/docs/caddyfile/directives/reverse_proxy)。
- 长期百炼密钥始终在后端；不写 URL、浏览器包、日志、sessionStorage，也不从客户端接收供应商 URL。配置 URL 只允许受信任 WSS 主机与预期路径，防止变成任意代理。
- 手机需可信 HTTPS 证书和安全上下文。普通 `http://公网IP` 不能作为录音发布方案；IP + HTTPS 是否可用取决于证书与浏览器信任，不能仅看页面能打开。
- 共享 Basic Auth 仍为个人部署保护，不提供朋友之间的资料隔离；本期不新增朋友账号或开放公共试用。
- 只记录阶段耗时、字节数、attempt / playback 标识、错误码与供应商用量；供应商错误文本需归一化，禁止正文和密钥进入日志。

## 10. 配置设计

保留现有 `INTERVIEW_QWEN_MODEL`、`INTERVIEW_QWEN_BASE_URL`、`INTERVIEW_QWEN_ASR_MODEL` 含义，避免把旧分段 ASR 配置变成实时配置。建议新增：

| 建议变量 | 用途 / 默认建议 |
| --- | --- |
| `INTERVIEW_VOICE_ENABLED` | 默认关闭，新链路独立启用 |
| `INTERVIEW_VOICE_ASR_MODEL` | `qwen3-asr-flash-realtime` |
| `INTERVIEW_VOICE_ASR_WS_URL` | 对应地域 realtime WSS；显式配置，不从 HTTP base_url 字符串替换 |
| `INTERVIEW_VOICE_TTS_MODEL` | `cosyvoice-v3-flash` |
| `INTERVIEW_VOICE_TTS_WS_URL` | 对应地域 inference WSS |
| `INTERVIEW_VOICE_TTS_VOICE` | 调研示例 `longanyang`，待试听后确认 |
| `INTERVIEW_VOICE_ALLOWED_ORIGINS` | 明确的环境来源列表 |
| `INTERVIEW_VOICE_MAX_CONNECTIONS` | 首期 1 |

同地域、同业务空间且权限满足时可复用现有 Qwen API Key；不能假设已有文本密钥天然有全部语音权限。自动读题、自动聆听、自动答完是本场 UI 选择，不通过服务端偷偷开启。采集帧长、超时、大小限制实现时归为少量常量 / 设置，不为每个 UI 状态引入配置项。

官方当前推荐业务空间专属地址，形如 `wss://{WorkspaceId}.cn-beijing.maas.aliyuncs.com/api-ws/v1/realtime?model=...` 与 `/api-ws/v1/inference`；账号地域和模型服务须匹配。旧公共地址是否继续适用于用户账号，实施时核对，不在文档中承诺。[ASR 接入](https://help.aliyun.com/zh/model-studio/qwen-asr-realtime-interaction-process)、[TTS 接入](https://help.aliyun.com/zh/model-studio/cosyvoice-websocket-api)。

## 11. 延迟拆分与观测

不能用一个“响应耗时”覆盖整个链路。按同一关联标识记录时间点：采集开始、首次 preview、停止采集、ASR 最终完成、提交开始、保存 ack、正式问题落库、TTS 首块、本地首声、播放耗尽。客户端与服务端分别用单调时钟算本地时段，不直接相减未同步时钟。

`停止回答 → 下一问首声 = ASR 尾句收束 + 提交与保存 + 文本决策与落库 + TTS 首块与缓冲启动`。自动答完还包括静音阈值与倒计时，应另列，不能从体验总延迟中隐藏。实时识别只能减少停录后的整体转写等待，不能保证文本 Agent 变快。

目标值与场景见 PRD；历史样本中出现的 6–8 秒文本决策只是风险提示，不作为本轮模型实测。若决策为瓶颈，先测上下文、输出与请求阶段；不要移除来源校验、提前播放未验证片段或改成双面试官来追数字。

## 12. 分批实施与回退

| 批次 | 必要改动 | 用户可验收出口 |
| --- | --- | --- |
| S1 | ASR 适配、WS、实时字幕、最小草稿表、代理与 Origin 保护 | 听写一份完整技术回答，停录后尾句完整，可编辑提交并正常下一题；重启不自动收费 |
| S2 | TTS 适配、播放队列、受控自动聆听、一次答完提交、缓存去重与打断 | 连续完成介绍与多轮追问；纯题库原题不变；异常可暂停并切文字 |
| S3 | 自动答完判定、倒计时、思考状态与指标 | 长停顿不会频繁误提交，自动与手动可自由切换 |

每批同时交付前端和后端；只在实际需要时增加模块和迁移。回退通过关闭新语音入口，恢复原分段录音 / 浏览器手动朗读 / 文字；不能删除已保存的语音定稿或历史回答，不能让旧接口依赖新开关。

建议后续验收围绕段替换与去重、尾句完整、断线与收费边界、SSE 回读、暂停 revision、旧连接失效、播放取消、180 秒补录、手机前台恢复。2026-12-02 已交付 Step 01–04，持久化与恢复范围以本文件 7.1 的实际实现说明为准，手动云端播报以 7.3 为准。人工编辑和实时音频不持久化，自动播报 / 开麦 / 提交未实现。没有运行测试 / 构建 / 浏览器验证或迁移，也未操作线上服务器。
