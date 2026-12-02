import { computed, onBeforeUnmount, onMounted, ref, watch } from 'vue'
import { createPcmCapture } from '../audio/pcmCapture'
import type { PcmCapture } from '../audio/pcmCapture'
import { voiceApi } from '../api/voice'
import type { VoiceDraft } from '../api/voice'

type Phase = 'idle' | 'permission' | 'connecting' | 'recording' | 'finishing' | 'review' | 'interrupted'
type Segment = { preview: string; final?: string }
type VoiceEvent = {
  v: number; type: string; connection_id: string; turn_id: string; attempt_id: string
  segment_id?: string; segment_order?: string[]; text?: string; message?: string; reason?: string
  draft?: VoiceDraft
}

export function useRealtimeVoice(
  target: () => { sessionId: string; turnId: string },
  disabled: () => boolean,
) {
  const phase = ref<Phase>('idle')
  const candidate = ref('')
  const notice = ref('')
  const seconds = ref(0)
  const level = ref(0)
  const segments = ref<Record<string, Segment>>({})
  const order = ref<string[]>([])
  const recoverable = ref<VoiceDraft[]>([])
  const recoveryBusy = ref(false)
  const recoveryNotice = ref('')
  const handledAttempts = new Set<string>()
  let disposed = false
  let recoveryGeneration = 0
  const supported = Boolean(window.isSecureContext && navigator.mediaDevices?.getUserMedia
    && window.AudioContext && window.AudioWorkletNode && window.WebSocket)
  const liveText = computed(() => order.value.map((id) => {
    const item = segments.value[id]
    return item?.final ?? item?.preview ?? ''
  }).filter(Boolean).join('\n'))
  const unfinished = computed(() => order.value.map((id) => {
    const item = segments.value[id]
    return item?.final === undefined ? item?.preview ?? '' : ''
  }).filter(Boolean).join('\n'))
  const active = computed(() => ['permission', 'connecting', 'recording', 'finishing'].includes(phase.value))
  const microphoneActive = ref(false)
  const draftActive = computed(() => phase.value !== 'idle')
  let generation = 0
  let socket: WebSocket | null = null
  let context: AudioContext | null = null
  let stream: MediaStream | null = null
  let capture: PcmCapture | null = null
  let seq = 0
  let attemptId = ''
  let connectionId = ''
  let recordingTimer: number | undefined
  let heartbeat: number | undefined
  let finalTimer: number | undefined
  let connectTimer: number | undefined
  let rejectReady: ((error: Error) => void) | null = null

  function finalText() {
    return order.value.map((id) => segments.value[id]?.final ?? '').filter(Boolean).join('\n')
  }

  async function loadDrafts() {
    const token = ++recoveryGeneration
    const current = target()
    recoveryBusy.value = true
    recoveryNotice.value = ''
    try {
      const result = await voiceApi.list(current.sessionId, current.turnId)
      if (disposed || token !== recoveryGeneration || current.turnId !== target().turnId) return
      recoverable.value = result.items.filter((item) => !handledAttempts.has(item.attempt_id))
      if (!recoverable.value.length) recoveryNotice.value = '没有可恢复的定稿。人工修改和未定稿字幕不在恢复范围内。'
    } catch (error) {
      if (!disposed && token === recoveryGeneration) recoveryNotice.value = error instanceof Error
        ? error.message : '读取语音草稿失败，可以手动重新读取。'
    } finally {
      if (!disposed && token === recoveryGeneration) recoveryBusy.value = false
    }
  }

  function installDraft(draft: VoiceDraft) {
    if (!draft.is_current || draft.turn_id !== target().turnId
      || ['expired', 'cancelled'].includes(draft.status)) {
      recoveryNotice.value = '草稿已过期、已丢弃或不属于当前题，未载入文字。'
      return false
    }
    if (['capturing', 'finalizing'].includes(draft.status)) {
      recoveryNotice.value = '原录音仍在运行，请先在原页面停止，再读取定稿。'
      return false
    }
    attemptId = draft.attempt_id
    segments.value = Object.fromEntries(draft.segments.map((item) => [item.segment_id, {
      preview: '', final: item.text,
    }]))
    order.value = draft.segments.map((item) => item.segment_id)
    candidate.value = draft.transcript
    phase.value = draft.status === 'ready' ? 'review' : 'interrupted'
    notice.value = draft.status === 'ready'
      ? '已恢复服务端定稿，请核对后使用。人工修改不会从服务器恢复，回答尚未提交。'
      : '录音已中断，仅恢复成功保存的定稿；尾句可能缺失，请核对或补录。'
    return true
  }

  async function restoreDraft(id: string) {
    if (phase.value !== 'idle' || recoveryBusy.value) return
    const token = ++recoveryGeneration
    const current = target()
    recoveryBusy.value = true
    try {
      const draft = await voiceApi.get(current.sessionId, id)
      if (disposed || token !== recoveryGeneration || phase.value !== 'idle') return
      installDraft(draft)
    } catch (error) {
      if (!disposed && token === recoveryGeneration) recoveryNotice.value = error instanceof Error
        ? error.message : '读取语音定稿失败。'
    } finally {
      if (!disposed && token === recoveryGeneration) recoveryBusy.value = false
    }
  }

  async function discardDraft(id = attemptId) {
    const current = target()
    // 先释放麦克风，数据库失败也不继续录音；失败时保留可重新读取的入口。
    if (id === attemptId) reset()
    recoveryBusy.value = true
    try {
      await voiceApi.discard(current.sessionId, id)
      if (disposed) return
      handledAttempts.add(id)
      recoverable.value = recoverable.value.filter((item) => item.attempt_id !== id)
      recoveryNotice.value = '已丢弃这次识别的服务端定稿。'
    } catch (error) {
      if (!disposed) recoveryNotice.value = error instanceof Error
        ? `本页已停止；服务端丢弃结果尚未确认。${error.message}` : '服务端丢弃未确认，请重新读取。'
    } finally {
      if (!disposed) recoveryBusy.value = false
    }
  }

  function applied() {
    if (attemptId) handledAttempts.add(attemptId)
    recoverable.value = recoverable.value.filter((item) => item.attempt_id !== attemptId)
    reset()
    notice.value = '文字已放入回答框，仍需提交回答。可继续录制下一段并明确追加；原始定稿保留至到期。'
  }

  function command(type: string, fields: Record<string, unknown> = {}) {
    if (socket?.readyState !== WebSocket.OPEN) throw new Error('语音连接已断开，请核对本页字幕。')
    socket.send(JSON.stringify({
      v: 1, type, event_id: crypto.randomUUID(), turn_id: target().turnId,
      attempt_id: attemptId, ...fields,
    }))
  }

  function stopMicrophone() {
    stream?.getTracks().forEach((track) => track.stop())
    stream = null
    microphoneActive.value = false
    level.value = 0
    window.clearInterval(recordingTimer)
  }

  function release() {
    stopMicrophone()
    window.clearInterval(heartbeat)
    window.clearTimeout(finalTimer)
    window.clearTimeout(connectTimer)
    rejectReady?.(new Error('本次语音已停止。'))
    rejectReady = null
    const previousCapture = capture
    capture = null
    void previousCapture?.stop().catch(() => undefined)
    const previousContext = context
    context = null
    void previousContext?.close().catch(() => undefined)
    const previousSocket = socket
    socket = null
    if (previousSocket) {
      previousSocket.onopen = previousSocket.onmessage = previousSocket.onerror = previousSocket.onclose = null
      previousSocket.close()
    }
  }

  function interrupt(message: string) {
    if (phase.value === 'idle' || phase.value === 'review' || phase.value === 'interrupted') return
    generation++
    candidate.value = finalText()
    phase.value = 'interrupted'
    notice.value = message
    release()
  }

  function reset() {
    generation++
    phase.value = 'idle'
    release()
    candidate.value = ''
    notice.value = ''
    segments.value = {}
    order.value = []
    seconds.value = 0
  }

  function sendChunk(bytes: Uint8Array, inputLevel: number, token: number) {
    if (token !== generation || !['recording', 'finishing'].includes(phase.value)) return
    level.value = Math.min(1, inputLevel * 5)
    if (!socket || socket.readyState !== WebSocket.OPEN || socket.bufferedAmount > 128_000) {
      interrupt('网络发送积压，录音已停止。请核对已定稿文字，不会自动重连或提交。')
      return
    }
    let binary = ''
    for (const byte of bytes) binary += String.fromCharCode(byte)
    try {
      command('input.audio', { seq: ++seq, audio: btoa(binary) })
    } catch {
      interrupt('音频未能发送，已定稿文字仍保留在本页。')
    }
  }

  async function finish(reason: 'user' | 'limit' | 'pause' | 'hidden' = 'user') {
    if (phase.value !== 'recording') return
    const token = generation
    phase.value = 'finishing'
    notice.value = '正在收齐最后一句，回答尚未提交。'
    window.clearInterval(recordingTimer)
    try {
      const currentCapture = capture
      capture = null
      await currentCapture?.stop()
      stopMicrophone()
      if (token !== generation) return
      command('input.finish', { last_seq: seq, reason })
      finalTimer = window.setTimeout(() => interrupt('尾句识别未完成，请核对已定稿文字。'), 10_000)
    } catch (error) {
      if (token === generation) interrupt(error instanceof Error ? error.message : '录音收尾失败。')
    }
  }

  async function start() {
    if (!supported || disabled() || phase.value !== 'idle' || recoveryBusy.value) return
    const token = ++generation
    phase.value = 'permission'
    notice.value = '等待麦克风权限…'
    seq = 0
    attemptId = crypto.randomUUID()
    connectionId = crypto.randomUUID()
    const current = target()
    try {
      const audioContext = new AudioContext()
      context = audioContext
      await audioContext.resume()
      const mic = await navigator.mediaDevices.getUserMedia({ audio: {
        channelCount: 1, echoCancellation: true, noiseSuppression: true,
      } })
      if (token !== generation || disabled()) {
        mic.getTracks().forEach((track) => track.stop())
        return
      }
      stream = mic
      microphoneActive.value = true
      phase.value = 'connecting'
      notice.value = '正在连接实时识别…'
      const url = new URL(`/interviews/${current.sessionId}/voice`, window.location.href)
      url.protocol = url.protocol === 'https:' ? 'wss:' : 'ws:'
      url.search = new URLSearchParams({ turn_id: current.turnId, connection_id: connectionId }).toString()
      const channel = new WebSocket(url)
      socket = channel
      await new Promise<void>((resolve, reject) => {
        rejectReady = reject
        connectTimer = window.setTimeout(() => interrupt('实时识别连接超时，可重录或改用分段转写。'), 15_000)
        channel.onopen = () => {
          if (token !== generation) return
          try { command('input.start') } catch { interrupt('未能开始实时识别。') }
        }
        channel.onmessage = (event: MessageEvent<string>) => {
          if (token !== generation || socket !== channel) return
          let message: VoiceEvent
          try { message = JSON.parse(event.data) as VoiceEvent } catch {
            interrupt('语音事件无法读取，录音已停止。')
            return
          }
          if (!message || typeof message !== 'object') {
            interrupt('语音事件格式无效，录音已停止。')
            return
          }
          if (message.v !== 1 || message.turn_id !== current.turnId || message.connection_id !== connectionId) return
          if (message.type === 'voice.error') {
            interrupt(message.message || '实时识别失败，请核对字幕。')
            return
          }
          if (message.attempt_id !== attemptId) return
          if (message.type === 'input.restored' && message.draft) {
            generation++
            release()
            phase.value = 'idle'
            installDraft(message.draft)
          } else if (message.type === 'input.ready') {
            window.clearTimeout(connectTimer)
            rejectReady = null
            resolve()
          } else if (['transcript.preview', 'segment.final'].includes(message.type)) {
            if (!message.segment_id || typeof message.text !== 'string' || message.text.length > 8000) {
              interrupt('识别文本不符合要求，请核对已有文字。')
              return
            }
            const id = message.segment_id
            const previous = segments.value[id]
            const final = message.type === 'segment.final'
            if (previous?.final !== undefined && !final) return
            segments.value = { ...segments.value, [id]: final
              ? { preview: '', final: message.text } : { preview: message.text } }
            if (message.segment_order) order.value = message.segment_order
          } else if (message.type === 'input.finalized') {
            if (typeof message.text !== 'string' || !message.text.trim() || message.text.length > 8000) {
              interrupt('未得到完整可用的文字，请核对已定稿段落。')
              return
            }
            candidate.value = message.text
            phase.value = 'review'
            notice.value = message.reason === 'limit'
              ? '已达单次 3 分钟上限；核对后可追加到回答，面试没有结束。'
              : '识别完成，核对后使用到回答框，仍需点击提交回答。'
            generation++
            release()
          }
        }
        channel.onerror = () => interrupt('实时语音连接失败，请检查配置、来源或网络。')
        channel.onclose = () => interrupt('实时语音连接已断开，已定稿文字保留在本页。')
      })
      if (token !== generation || disabled()) return
      heartbeat = window.setInterval(() => {
        try { command('ping') } catch { interrupt('语音连接中断，请核对字幕。') }
      }, 15_000)
      const recording = await createPcmCapture(
        audioContext, mic, (bytes, inputLevel) => sendChunk(bytes, inputLevel, token),
        () => void finish('limit'), () => interrupt('浏览器音频处理中断，请核对字幕。'),
      )
      if (token !== generation || disabled()) {
        await recording.stop()
        return
      }
      capture = recording
      phase.value = 'recording'
      notice.value = '正在聆听，文字仅为草稿，尚未保存为回答。'
      const started = performance.now()
      recordingTimer = window.setInterval(() => {
        seconds.value = Math.min(180, Math.floor((performance.now() - started) / 1000))
        if (seconds.value >= 180) void finish('limit')
      }, 250)
    } catch (error) {
      if (token !== generation) return
      interrupt(error instanceof DOMException && error.name === 'NotAllowedError'
        ? '未获得麦克风权限，可允许后重录或继续打字。'
        : error instanceof Error ? error.message : '无法开始实时识别。')
    }
  }

  function stopWhenHidden() {
    if (document.hidden) interrupt('页面已离开前台，录音已停止。请核对字幕后再继续。')
  }
  function pageExit() { reset() }
  watch(disabled, (value) => {
    if (value) interrupt('作答状态已变化，录音已停止；已定稿文字保留在本页。')
  }, { flush: 'sync' })
  onMounted(() => {
    void loadDrafts()
    document.addEventListener('visibilitychange', stopWhenHidden)
    window.addEventListener('pagehide', pageExit)
  })
  onBeforeUnmount(() => {
    disposed = true
    recoveryGeneration++
    document.removeEventListener('visibilitychange', stopWhenHidden)
    window.removeEventListener('pagehide', pageExit)
    reset()
  })

  return {
    phase, candidate, notice, seconds, level, supported, liveText, unfinished,
    active, microphoneActive, draftActive, start, finish, reset,
    recoverable, recoveryBusy, recoveryNotice, loadDrafts, restoreDraft, discardDraft, applied,
  }
}
