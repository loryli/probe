# 全双工语音面试：技术选择

更新：2026-12-04。用户要求以及时性、准确性和最少实现完成全双工语音面试。本次重新核对代码与官方文档；没有调用真实供应商。

## 选择

继续使用 `qwen3-asr-flash-realtime → 现有 Interview Agent → cosyvoice-v3-flash`。全双工由麦克风与播放器同时工作实现：ASR 检测用户开始说话后取消当前 TTS，回答仍经过原有保存与决策流程。

现有代码已具备识别、播放、定稿和保存；最小改动是解除同页面 ASR / TTS 互斥，并在现有语音面板完成打断和自动轮替。不替换前端框架，不增加数据库表或基础设施。

| 部分 | 保留的选择 | 必要理由 |
| --- | --- | --- |
| 输入 | Qwen 实时 ASR、16 kHz PCM、服务端 VAD | 实时字幕、定稿和说话事件已接入 |
| 决策 | 现有可配置文本 Interview Agent | 保留原题、计划冻结、有限追问和先保存后决策 |
| 输出 | CosyVoice PCM 流 | 只播已经保存的问题，复用有界队列与取消 |
| 浏览器 | AudioWorklet、Web Audio、echoCancellation | 同时采集与播放；效果受设备与浏览器影响 |
| 传输 | 原同源 WS 路径，每页输入 / 输出各一条；既有 HTTP / SSE | 可独立取消音频，不重写业务 API |

## 为什么暂不替换为原生音频模型

Qwen Omni Realtime 官方接口具备输入音频、音频输出与取消响应机制，是可替代候选。接入它作为第二个面试决策者，需要重新处理原题完整性、追问额度与保存时序；仅用于朗读已保存问题又会重复现有能力。当前选型优先复用已有工程，这是工程取舍，不代表级联延迟优于原生音频模型。

若实测的主要瓶颈确实来自级联或现有决策，再评估替换；不得未实测就承诺当前实现已达到自然对话速度。

## 当前必须验证的风险

1. 服务端 VAD 检测包含网络往返，用户开口到停播的时间尚未实测。
2. 扬声器回声可能导致误打断、误转写；先用耳机验证，再验收目标手机和扬声器。
3. 静音不能可靠表示任意长思考；保留「继续思考」与手动答完。
4. 下一问仍经过原有文本决策和落库，其耗时不能靠缩短音频分块消除。

## 官方依据

- [Qwen ASR 服务端事件](https://help.aliyun.com/zh/model-studio/qwen-asr-realtime-server-events)：speech_started / speech_stopped、中间转写与 completed 定稿。
- [Qwen ASR 客户端事件](https://help.aliyun.com/zh/model-studio/qwen-asr-realtime-client-events)：append 与 session.finish。
- [CosyVoice WebSocket](https://help.aliyun.com/zh/model-studio/cosyvoice-websocket-api)：独立合成协议与音频流。
- [Qwen Omni Realtime](https://help.aliyun.com/zh/model-studio/realtime)：原生音频交互及 response.cancel 候选方案。

运行配置见根 README；产品、实现和验收分别见 [PRD](PRD.md)、[Architecture](ARCHITECTURE.md)、[Stepmap](STEPMAP.md)。
