<script setup lang="ts">
import { computed, nextTick, onBeforeUnmount, onMounted, ref, watch } from 'vue'
import { useRealtimeVoice } from '../composables/useRealtimeVoice'
import { useCloudQuestionPlayback } from '../composables/useCloudQuestionPlayback'
import AppIcon from './AppIcon.vue'
import { preparePcmCapture } from '../audio/pcmCapture'

const props = defineProps<{
  sessionId: string; turnId: string; answer: string; disabled: boolean
  ttsConfigured?: boolean
  submitAnswer?: (turnId: string, text: string) => Promise<boolean>
}>()
const emit = defineEmits<{
  apply: [text: string]
  'microphone-active': [active: boolean]
  'draft-active': [active: boolean]
  'edit-text': []
  fallback: []
  preserve: [turnId: string, text: string]
}>()
const duplexId = crypto.randomUUID()
const turnId = ref(props.turnId)
const continuous = ref(false)
const thinking = ref(false)
const silenceDelay = ref(2500)
const awaitingNext = ref(false)
const conversationNotice = ref('')
let lastStartedTurn = ''
let playedTurn = ''
let submitIntent = false
let silenceTimer: number | undefined
let disposed = false
let captureContext: AudioContext | null = null
function captureAudio() { return captureContext ??= new AudioContext() }
const voice = useRealtimeVoice(
  () => ({ sessionId: props.sessionId, turnId: turnId.value }), () => props.disabled,
  { duplexId, preserve: (id, text) => emit('preserve', id, text), audioContext: captureAudio },
)
const playback = useCloudQuestionPlayback(() => props.disabled || !continuous.value
  || voice.phase.value !== 'recording' ? null
  : { sessionId: props.sessionId, turnId: turnId.value, duplexId }, () => false, () => continuous.value)
watch(voice.microphoneActive, (active) => emit('microphone-active', active), { flush: 'sync' })
watch(voice.draftActive, (active) => emit('draft-active', active), { flush: 'sync' })
const merged = computed(() => props.answer.trim()
  ? `${props.answer}\n\n${voice.candidate.value}` : voice.candidate.value)
const canUse = computed(() => !props.disabled && !voice.active.value
  && !voice.recoveryBusy.value
  && Boolean(voice.candidate.value.trim()) && merged.value.length <= 8000)
const clock = computed(() => `${Math.floor(voice.seconds.value / 60)}:${String(voice.seconds.value % 60).padStart(2, '0')}`)
const voiceStatus = computed(() => {
  if (playback.active.value) return '面试官正在说话'
  if (awaitingNext.value) return '正在保存回答并衔接下一问'
  if (voice.phase.value === 'recording') return thinking.value ? '继续思考，准备好再答完' : '正在听你回答'
  return ({ idle: '准备好后，开始对话', permission: '等待麦克风授权', connecting: '正在连接语音服务', finishing: '正在收尾识别', review: '核对识别文字', interrupted: '语音已中断，文字仍可核对' } as Record<string, string>)[voice.phase.value] ?? '语音准备中'
})
const answerHint = computed(() => thinking.value ? '自动答完已暂停，点击恢复或手动答完。'
  : silenceDelay.value === 0 ? '当前只手动答完；回答结束后点击「我答完了」。'
    : `识别服务报告停顿后等待 ${silenceDelay.value / 1000} 秒再收尾；需要更多时间时，选择继续思考。`)

function useDraft() {
  stopConversation()
  if (!canUse.value) return false
  if (voice.phase.value === 'interrupted'
    && !window.confirm('识别中断，文字可能不完整。使用当前已定稿文字到回答框，之后手工核对？')) return false
  emit('apply', merged.value)
  voice.applied()
  return true
}
async function supplement() {
  stopConversation()
  if (props.disabled || voice.active.value || voice.recoveryBusy.value) return
  if (voice.candidate.value.trim()) {
    if (!useDraft()) return
  } else voice.reset()
  await voice.start()
}
async function resumeConversation() {
  if (props.disabled || voice.active.value || voice.recoveryBusy.value || awaitingNext.value) return
  if (voice.candidate.value.trim()) {
    if (!useDraft()) return
    // 等父组件接收已有文字，后续识别再追加，避免恢复对话时覆盖前半段回答。
    await nextTick()
  } else {
    if (voice.unfinished.value.trim()
      && !window.confirm('这次只有未定稿字幕，继续会清除本页预览。需要保留时请先停止语音并手工核对补充。确认继续？')) return
    voice.reset()
  }
  await begin()
}
function editText() {
  stopConversation()
  voice.stopForText()
  emit('edit-text')
}
function useFallback() {
  stopConversation()
  voice.stopForText()
  emit('fallback')
}
function discard() {
  if (voice.draftActive.value && !window.confirm('停止识别并丢弃这次识别的本页文字与服务端定稿？回答框中的文字不受影响。')) return
  stopConversation()
  void voice.discardDraft()
}
function discardSaved(id: string) {
  if (window.confirm('丢弃这份服务端语音定稿？回答框中的文字不受影响。')) void voice.discardDraft(id)
}

function stopConversation() {
  continuous.value = false
  submitIntent = false
  window.clearTimeout(silenceTimer)
  playback.stop()
  if (captureContext) {
    captureContext.onstatechange = null
    void captureContext.close().catch(() => undefined)
    captureContext = null
  }
}
function stopVoice() {
  stopConversation()
  voice.stopForText()
}
defineExpose({ stop: stopVoice })
async function begin() {
  if (!props.ttsConfigured || !props.submitAnswer) { await voice.start(); return }
  if (props.disabled || voice.draftActive.value || awaitingNext.value) return
  if (!window.confirm(`开始本场语音面试：同时收音与读题，说话会打断播报；${silenceDelay.value === 0 ? '由你点击「我答完了」提交回答' : '停顿后自动提交回答，点击「继续思考」可暂停自动答完'}。识别、读题与面试模型可能计费，异常后不会自动重试。建议先使用耳机。`)) return
  continuous.value = true
  thinking.value = false
  lastStartedTurn = ''
  playedTurn = ''
  conversationNotice.value = '正在准备；语音开始后可直接说话。'
  // 在这次明确点击内解锁两个音频上下文，后续轮次复用，避免等待下一题时丢失播放权限。
  try {
    const preparedCapture = captureAudio()
    void Promise.all([preparedCapture.resume(), preparePcmCapture(preparedCapture), playback.prepare()]).catch(() => {
      if (continuous.value && captureContext === preparedCapture) {
        stopVoice(); conversationNotice.value = '浏览器未允许音频，请重新点击开始。'
      }
    })
  } catch { stopVoice(); conversationNotice.value = '无法初始化设备音频，可以继续用文字作答。'; return }
  if (disposed || !continuous.value || props.disabled) return
  await startTurn()
}
async function startTurn() {
  if (disposed || document.hidden || !continuous.value || props.disabled || awaitingNext.value
    || !turnId.value || lastStartedTurn === turnId.value || voice.draftActive.value) return
  lastStartedTurn = turnId.value
  thinking.value = false
  playback.prefetch({ sessionId: props.sessionId, turnId: turnId.value })
  await voice.start()
}
function finishAnswer() {
  if (voice.phase.value !== 'recording') return
  window.clearTimeout(silenceTimer)
  if (continuous.value) submitIntent = true
  playback.stop()
  void voice.finish()
}
function toggleThinking() {
  thinking.value = !thinking.value
  window.clearTimeout(silenceTimer)
  conversationNotice.value = thinking.value ? '继续思考，当前不会自动提交；仍可说话或点击「我答完了」。' : '已恢复停顿后自动答完。'
}
watch(() => props.turnId, (id) => { if (id) turnId.value = id }, { flush: 'sync' })
watch(voice.speaking, (value) => {
  if (value) {
    window.clearTimeout(silenceTimer)
    playback.stop()
    conversationNotice.value = '正在听你回答。'
  }
}, { flush: 'sync' })
watch([voice.phase, voice.speaking, voice.liveText, thinking, silenceDelay, playback.active], () => {
  window.clearTimeout(silenceTimer)
  if (!continuous.value || voice.phase.value !== 'recording') return
  if (playedTurn !== turnId.value) {
    playedTurn = turnId.value
    if (!voice.heardSpeech.value) void playback.toggle()
  }
  if (voice.heardSpeech.value && voice.liveText.value.trim() && !voice.speaking.value
    && !thinking.value && silenceDelay.value > 0 && !playback.active.value) {
    silenceTimer = window.setTimeout(finishAnswer, silenceDelay.value)
  }
})
watch(voice.phase, async (phase) => {
  if (phase === 'interrupted') { stopConversation(); return }
  if (phase !== 'review' || !continuous.value) return
  if (!submitIntent || voice.finishReason.value === 'limit' || !canUse.value || !props.submitAnswer) {
    stopConversation()
    return
  }
  submitIntent = false
  const id = turnId.value
  const text = merged.value
  awaitingNext.value = true
  voice.applied()
  conversationNotice.value = '正在保存回答并等待下一问；麦克风已停止。'
  try {
    const ok = await props.submitAnswer(id, text)
    if (disposed) return
    if (!ok) {
      stopConversation()
      conversationNotice.value = '本轮状态需要核对，请读取场次或使用文字入口；不会自动重提回答。'
    }
  } catch {
    stopConversation()
    conversationNotice.value = '提交未确认，请读取本场状态并核对回答框中的文字。'
  } finally {
    awaitingNext.value = false
    await nextTick()
    if (!disposed) void startTurn()
  }
})
watch(() => props.disabled, (value) => {
  if (value && !awaitingNext.value) stopConversation()
  if (!value) void nextTick(startTurn)
}, { flush: 'sync' })
watch(turnId, () => { void nextTick(startTurn) })
watch(() => props.answer, () => {
  if (continuous.value && !awaitingNext.value) {
    stopVoice()
    conversationNotice.value = '已停止自动语音，保留识别文字；请核对并提交回答框中的最终文字。'
  }
}, { flush: 'sync' })
watch(playback.error, (message) => { if (message && continuous.value) stopVoice() })
function hidden() { if (document.hidden) stopVoice() }
onMounted(() => {
  document.addEventListener('visibilitychange', hidden)
  window.addEventListener('pagehide', stopVoice)
  window.addEventListener('offline', stopVoice)
})
onBeforeUnmount(() => {
  disposed = true
  stopConversation()
  document.removeEventListener('visibilitychange', hidden)
  window.removeEventListener('pagehide', stopVoice)
  window.removeEventListener('offline', stopVoice)
})
</script>

<template>
  <section class="realtime-voice" aria-label="语音面试">
    <div class="voice-status-display" :class="{ moving: playback.active.value || (voice.phase.value === 'recording' && voice.speaking.value) }" role="status" aria-live="polite">
      <span class="voice-orb" aria-hidden="true"><AppIcon name="mic" /></span>
      <span class="voice-indicator" aria-hidden="true"><i></i><i></i><i></i><i></i><i></i><i></i><i></i></span>
      <h3>{{ voiceStatus }}</h3><p>{{ playback.active.value ? '麦克风同时开启，可以直接开口打断。' : conversationNotice || answerHint }}</p>
    </div>
    <div class="voice-controls">
      <button v-if="voice.phase.value === 'idle'" class="button button-outline button-small"
        type="button" :disabled="disabled || !voice.supported || voice.recoveryBusy.value || awaitingNext" @click="begin">{{ ttsConfigured ? '开始语音面试' : '开始实时识别' }}</button>
      <button v-if="voice.phase.value === 'recording'" class="button button-primary button-small"
        type="button" @click="finishAnswer">{{ continuous ? '我答完了' : '我答完了，核对文字' }}</button>
      <button v-if="continuous && voice.phase.value === 'recording'" class="text-action" type="button" @click="toggleThinking">{{ thinking ? '恢复自动答完' : '继续思考' }}</button>
      <button v-if="continuous" class="text-action" type="button" @click="stopVoice">停止本场语音</button>
      <span v-if="voice.phase.value === 'recording'" class="voice-recording-time">{{ clock }} / 3:00</span>
      <meter v-if="voice.phase.value === 'recording'" min="0" max="1" :value="voice.level.value" aria-label="麦克风输入音量"></meter>
      <span v-if="voice.active.value && voice.phase.value !== 'recording'" class="spinner" aria-hidden="true"></span>
      <button v-if="voice.draftActive.value" class="text-action" type="button" :disabled="voice.recoveryBusy.value" @click="discard">取消并丢弃</button>
    </div>
    <label v-if="ttsConfigured" class="voice-answer-pace">
      答完等待
      <select v-model.number="silenceDelay" :disabled="awaitingNext || voice.phase.value === 'finishing'">
        <option :value="1500">快速 · 停顿 1.5 秒</option>
        <option :value="2500">自然 · 停顿 2.5 秒</option>
        <option :value="4000">从容 · 停顿 4 秒</option>
        <option :value="0">只手动答完</option>
      </select>
      <span>从识别服务报告停顿后计算；思考时可随时暂停自动答完。</span>
    </label>
    <p v-if="conversationNotice || playback.active.value || playback.error.value" class="realtime-notice" role="status">{{ playback.error.value || (playback.active.value ? '面试官正在说话，麦克风同时开启；可直接说话打断。' : conversationNotice) }}</p>
    <p v-if="voice.notice.value || !voice.supported" class="realtime-notice" role="status">{{ voice.notice.value || (!voice.supported
      ? '实时字幕需要安全地址和支持 AudioWorklet 的浏览器，可继续用分段录音或打字。'
      : '音频发送到已配置的百炼服务；成功保存的定稿保留 30 分钟。刷新可恢复定稿，人工修改、录音和未定稿字幕无法恢复。') }}</p>
    <details class="voice-technical-details"><summary>识别说明与定稿恢复</summary><p class="quiet-copy">音频发送到已配置的百炼服务。成功保存的定稿保留 30 分钟；本地录音、未定稿字幕和人工修改无法通过刷新恢复。</p>
    <details class="realtime-recovery"><summary>恢复已保存的语音定稿</summary>
      <div class="voice-controls">
        <button class="text-action" type="button" :disabled="voice.active.value || voice.recoveryBusy.value"
          @click="voice.loadDrafts">{{ voice.recoveryBusy.value ? '读取草稿中…' : '读取同题已保存定稿' }}</button>
        <span>读取不调用模型，不开麦，不提交回答。</span>
      </div>
      <p v-if="voice.recoveryNotice.value" class="realtime-notice" role="status">{{ voice.recoveryNotice.value }}</p>
      <ul v-if="voice.recoverable.value.length" class="realtime-draft-list" aria-label="同题语音定稿">
        <li v-for="draft in voice.recoverable.value" :key="draft.attempt_id">
          <div><strong>{{ new Date(draft.created_at).toLocaleTimeString('zh-CN') }}</strong>
            · {{ draft.status === 'ready' ? '完整定稿' : ['capturing', 'finalizing'].includes(draft.status) ? '原录音运行中' : '中断定稿' }}
            · {{ draft.transcript.length }} 字 · {{ new Date(draft.expires_at).toLocaleTimeString('zh-CN') }} 到期</div>
          <div class="voice-controls">
            <button class="text-action" type="button"
              :disabled="voice.active.value || voice.recoveryBusy.value" @click="voice.restoreDraft(draft.attempt_id)">载入核对</button>
            <button class="text-action" type="button" :disabled="voice.active.value || voice.recoveryBusy.value"
              @click="discardSaved(draft.attempt_id)">丢弃</button>
          </div>
        </li>
      </ul>
    </details>
    </details>
    <pre v-if="voice.active.value && voice.liveText.value" class="realtime-transcript" aria-label="实时字幕预览">{{ voice.liveText.value }}</pre>
    <template v-if="voice.phase.value === 'review' || voice.phase.value === 'interrupted'">
      <label :for="`live-draft-${turnId}`">{{ voice.phase.value === 'interrupted' ? '已定稿文字（可能不完整）' : '核对识别文字' }}</label>
      <textarea :id="`live-draft-${turnId}`" v-model="voice.candidate.value" rows="4" maxlength="8000"
        :disabled="disabled" aria-label="实时识别草稿"></textarea>
      <details v-if="voice.phase.value === 'interrupted' && voice.unfinished.value" class="realtime-unfinished">
        <summary>尚未定稿的片段，仅供核对</summary><pre>{{ voice.unfinished.value }}</pre>
      </details>
      <p v-if="merged.length > 8000" class="realtime-notice" role="alert">追加后超过 8,000 字，请先整理文字。</p>
      <div class="voice-controls"><button class="button button-outline button-small" type="button"
        :disabled="!canUse" @click="useDraft">{{ answer.trim() ? '追加到回答框' : '使用到回答框' }}</button>
        <span>使用后仍需提交；需要补录时，先使用这段文字，再开始下一段。</span></div>
      <div class="voice-controls">
        <button v-if="ttsConfigured && submitAnswer" class="button button-primary button-small" type="button"
          :disabled="disabled || voice.recoveryBusy.value || awaitingNext || (Boolean(voice.candidate.value.trim()) && !canUse)"
          @click="resumeConversation">{{ voice.candidate.value.trim() ? '保留本段并继续语音面试' : '继续语音面试' }}</button>
        <button v-if="voice.phase.value === 'interrupted'" class="text-action" type="button"
          :disabled="voice.recoveryBusy.value" @click="voice.readCurrentDraft">重新读取本次定稿</button>
        <button class="text-action" type="button" :disabled="disabled || voice.recoveryBusy.value || (Boolean(voice.candidate.value.trim()) && !canUse)"
          @click="supplement">{{ voice.candidate.value.trim() ? '使用本段并补录' : '重新录一段' }}</button>
      </div>
      <p v-if="voice.errorCode.value" class="realtime-notice">中断标识：{{ voice.errorCode.value }}。读取草稿不重新识别；手动补录会新建识别调用。</p>
    </template>
    <div class="voice-controls realtime-alternatives">
      <button class="text-action" type="button" :disabled="disabled || voice.recoveryBusy.value" @click="editText">停止语音，继续打字</button>
      <button class="text-action" type="button" :disabled="disabled || voice.recoveryBusy.value" @click="useFallback">改用分段录音</button>
    </div>
  </section>
</template>
