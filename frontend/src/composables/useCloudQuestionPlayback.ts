import { computed, onBeforeUnmount, onMounted, ref, watch } from 'vue'
import { apiRequest } from '../api/common'
import { PcmPlayback } from '../audio/pcmPlayback'

type Target = { sessionId: string; turnId: string; duplexId?: string }
type Info = { signature: string; cached: boolean; sample_rate: number }
type PlaybackEvent = {
  v: number; type: string; turn_id: string; connection_id: string; playback_id?: string
  format?: string; channels?: number; sample_rate?: number; cached?: boolean
  seq?: number; audio?: string; last_seq?: number; replay?: boolean; message?: string
}

export function useCloudQuestionPlayback(
  getTarget: () => Target | null, blocked: () => boolean,
  authorized: () => boolean = () => false,
) {
  const state = ref<'idle' | 'preparing' | 'connecting' | 'playing' | 'draining'>('idle')
  const active = computed(() => state.value !== 'idle')
  const error = ref('')
  const notice = ref('')
  const supported = Boolean(window.isSecureContext && window.AudioContext && window.WebSocket)
  let generation = 0
  let socket: WebSocket | null = null
  let context: AudioContext | null = null
  let player: PcmPlayback | null = null
  let timer: number | undefined
  let heartbeat: number | undefined
  let lastServer = 0
  let playbackId = ''
  let connectionId = ''
  let current: Target | null = null
  let receivedFinished = false
  let prepared: { key: string; result: Promise<{ info: Info } | { cause: unknown }> } | null = null

  function readInfo(target: Target) {
    return apiRequest<Info>(
      `/interviews/${target.sessionId}/voice-playback?turn_id=${encodeURIComponent(target.turnId)}`, undefined, 10_000,
    )
  }

  // 仅查询正式问题与缓存；不会启动合成。与 ASR 建连并行，结果只保留一题。
  function prefetch(target: Target) {
    if (!supported || !authorized()) return
    const key = `${target.sessionId}:${target.turnId}`
    if (prepared?.key === key) return
    prepared = { key, result: readInfo(target).then((info) => ({ info }), (cause: unknown) => ({ cause })) }
  }

  function closeAudio() {
    if (context) {
      context.onstatechange = null
      void context.close().catch(() => undefined)
      context = null
    }
  }
  function prepare() {
    context ??= new AudioContext()
    return context.resume()
  }

  function command(type: string, fields: Record<string, unknown> = {}) {
    if (socket?.readyState !== WebSocket.OPEN || !current) throw new Error('播放连接已中断。')
    socket.send(JSON.stringify({
      v: 1, type, event_id: crypto.randomUUID(), turn_id: current.turnId, playback_id: playbackId, ...fields,
    }))
  }

  function stop() {
    const wasActive = active.value
    generation++
    state.value = 'idle'
    if (wasActive) notice.value = '已停止播报，需要时请手动重新播放。'
    window.clearTimeout(timer)
    window.clearInterval(heartbeat)
    // 先清空本地待播节点，再关网络，避免旧音频继续播放。
    player?.cancel()
    player = null
    if (context) context.onstatechange = null
    if (!authorized()) closeAudio()
    const previous = socket
    socket = null
    if (previous) {
      previous.onopen = previous.onmessage = previous.onclose = previous.onerror = null
      if (previous.readyState === WebSocket.OPEN && current) {
        try { previous.send(JSON.stringify({
          v: 1, type: 'playback.stop', event_id: crypto.randomUUID(),
          turn_id: current.turnId, playback_id: playbackId,
        })) } catch { /* 断线时服务端按连接结束收束。 */ }
      }
      previous.close()
    }
    current = null
  }

  function fail(message: string) {
    stop()
    error.value = message
    notice.value = '可以使用设备朗读或直接看题作答；不会自动重试或开麦。'
  }

  async function toggle() {
    if (active.value) { stop(); notice.value = '已停止播报，可以开始回答。'; return }
    const target = getTarget()
    if (!supported || blocked() || !target) return
    const token = ++generation
    error.value = notice.value = ''
    state.value = 'preparing'
    current = target
    receivedFinished = false
    try {
      const audioContext = context ?? new AudioContext()
      context = audioContext
      timer = window.setTimeout(() => fail('播放准备超时，请检查浏览器权限或网络。'), 20_000)
      // 从用户点击立即解锁音频，后续 HTTP / WS 就绪不会自动获取播放权限。
      await audioContext.resume()
      if (token !== generation) return
      if (audioContext.state !== 'running') throw new Error('浏览器未允许音频播放。')
      const pending = prepared?.key === `${target.sessionId}:${target.turnId}` ? prepared : null
      prepared = null
      const result = pending ? await pending.result : { info: await readInfo(target) }
      if ('cause' in result) throw result.cause
      const info = result.info
      if (token !== generation || blocked() || getTarget()?.turnId !== target.turnId) return
      window.clearTimeout(timer)
      if (!info.cached && !authorized() && !window.confirm('本题没有可用的语音缓存。现在调用云端服务生成并播放本题，可能产生费用。继续吗？')) {
        stop()
        return
      }
      if (token !== generation) return
      if (document.hidden || audioContext.state !== 'running') throw new Error('设备或页面未处于可播放状态，请重新点击播放。')
      timer = window.setTimeout(() => fail('云端播放连接超时。'), 15_000)
      playbackId = crypto.randomUUID()
      connectionId = crypto.randomUUID()
      const url = new URL(`/interviews/${target.sessionId}/voice`, location.href)
      url.protocol = url.protocol === 'https:' ? 'wss:' : 'ws:'
      const query = new URLSearchParams({ turn_id: target.turnId, connection_id: connectionId, channel: 'playback' })
      if (target.duplexId) query.set('duplex_id', target.duplexId)
      url.search = query.toString()
      const channel = new WebSocket(url)
      socket = channel
      state.value = 'connecting'
      notice.value = info.cached ? '正在读取缓存语音。' : '正在生成本题语音，回答草稿保持不变。'
      audioContext.onstatechange = () => {
        if (token === generation && active.value && audioContext.state !== 'running') fail('设备音频已暂停，云端播报已停止。')
      }
      channel.onopen = () => {
        if (token !== generation) return
        try {
          command('playback.start', { signature: info.signature, allow_synthesis: !info.cached })
          lastServer = performance.now()
          heartbeat = window.setInterval(() => {
            if (performance.now() - lastServer > 25_000) { fail('语音服务长时间没有回应。'); return }
            try { command('ping') } catch { fail('播放连接已中断。') }
          }, 5_000)
        } catch { fail('未能开始云端播放。') }
      }
      channel.onmessage = (event: MessageEvent<string>) => {
        if (token !== generation || socket !== channel) return
        try {
          if (typeof event.data !== 'string' || event.data.length > 30_000) throw new Error('播放事件格式或大小无效。')
          const message = JSON.parse(event.data) as PlaybackEvent
          if (!message || message.v !== 1 || message.turn_id !== target.turnId || message.connection_id !== connectionId) return
          lastServer = performance.now()
          if (message.type === 'voice.error') { fail(message.message || '云端读题失败。'); return }
          if (message.playback_id !== playbackId) return
          if (message.type === 'playback.started') {
            if (player || message.format !== 'pcm16le' || message.channels !== 1
              || ![16000, 24000].includes(message.sample_rate ?? 0)) throw new Error('播放格式无效。')
            window.clearTimeout(timer)
            timer = window.setTimeout(() => fail('未收到可播放的音频。'), 15_000)
            player = new PcmPlayback(audioContext, message.sample_rate!,
              (seq) => {
                if (token !== generation) return
                try { command('playback.ack', { seq }) } catch { fail('播放进度未能确认。') }
              },
              (seq) => {
                if (token !== generation) return
                window.clearTimeout(timer)
                state.value = 'draining'
                notice.value = '设备已播放结束，正在确认完成。'
                try {
                  command('playback.drained', { last_seq: seq })
                  timer = window.setTimeout(() => fail('本地已播完，服务端完成状态未确认。'), 5_000)
                } catch { fail('设备已播完，连接状态未确认。') }
              })
          } else if (message.type === 'playback.audio') {
            if (!player || !Number.isInteger(message.seq) || !message.audio || message.audio.length > 10924) throw new Error('音频帧无效。')
            const binary = atob(message.audio)
            const bytes = Uint8Array.from(binary, (character) => character.charCodeAt(0))
            player.push(message.seq!, bytes)
            window.clearTimeout(timer)
            timer = window.setTimeout(() => fail('播放音频中断，请核对问题。'), 20_000)
            state.value = 'playing'
            notice.value = message.cached ? '正在播放缓存语音。' : '正在播放当前正式问题。'
          } else if (message.type === 'playback.finished') {
            if (!player || receivedFinished || !Number.isInteger(message.last_seq)) throw new Error('合成完成事件无效。')
            receivedFinished = true
            notice.value = '合成已完成，正在播放剩余音频。'
            player.finish(message.last_seq!)
          } else if (message.type === 'playback.ended') {
            if (!receivedFinished || state.value !== 'draining') throw new Error('播放完成状态无效。')
            stop()
            notice.value = '本题已播完，请手动开始回答。'
          } else if (message.type === 'playback.status' && message.replay) {
            stop()
            notice.value = '已读取原播放状态，没有重新合成或播放；如需重播请明确点击云端读题。'
          }
        } catch (cause) { fail(cause instanceof Error ? cause.message : '播放音频无法读取。') }
      }
      channel.onerror = () => { if (token === generation) fail('云端播放连接失败，请检查语音配置、来源或网络。') }
      channel.onclose = () => { if (token === generation) fail('云端播放连接中断，已停止本地待播音频。') }
    } catch (cause) {
      if (token === generation) fail(cause instanceof Error ? cause.message : '无法开始云端播放。')
    }
  }

  watch(() => `${getTarget()?.sessionId ?? ''}:${getTarget()?.turnId ?? ''}`, () => {
    stop()
    error.value = notice.value = ''
  }, { flush: 'sync' })
  watch(blocked, (value) => { if (value) stop() }, { flush: 'sync' })
  function hide() { if (document.hidden) stop() }
  function offline() { if (active.value) fail('网络已断开，已停止播放。') }
  onMounted(() => {
    document.addEventListener('visibilitychange', hide)
    window.addEventListener('pagehide', stop)
    window.addEventListener('offline', offline)
  })
  onBeforeUnmount(() => {
    prepared = null
    stop()
    closeAudio()
    document.removeEventListener('visibilitychange', hide)
    window.removeEventListener('pagehide', stop)
    window.removeEventListener('offline', offline)
  })
  return { supported, active, state, error, notice, toggle, stop, prepare, prefetch }
}
