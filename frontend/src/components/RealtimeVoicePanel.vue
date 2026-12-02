<script setup lang="ts">
import { computed, watch } from 'vue'
import { useRealtimeVoice } from '../composables/useRealtimeVoice'

const props = defineProps<{
  sessionId: string; turnId: string; answer: string; disabled: boolean
}>()
const emit = defineEmits<{
  apply: [text: string]
  'microphone-active': [active: boolean]
  'draft-active': [active: boolean]
  'edit-text': []
  fallback: []
}>()
const voice = useRealtimeVoice(
  () => ({ sessionId: props.sessionId, turnId: props.turnId }), () => props.disabled,
)
watch(voice.microphoneActive, (active) => emit('microphone-active', active), { flush: 'sync' })
watch(voice.draftActive, (active) => emit('draft-active', active), { flush: 'sync' })
const merged = computed(() => props.answer.trim()
  ? `${props.answer}\n\n${voice.candidate.value}` : voice.candidate.value)
const canUse = computed(() => !props.disabled && !voice.active.value
  && !voice.recoveryBusy.value
  && Boolean(voice.candidate.value.trim()) && merged.value.length <= 8000)
const clock = computed(() => `${Math.floor(voice.seconds.value / 60)}:${String(voice.seconds.value % 60).padStart(2, '0')}`)

function useDraft() {
  if (!canUse.value) return false
  if (voice.phase.value === 'interrupted'
    && !window.confirm('识别中断，文字可能不完整。使用当前已定稿文字到回答框，之后手工核对？')) return false
  emit('apply', merged.value)
  voice.applied()
  return true
}
async function supplement() {
  if (props.disabled || voice.active.value || voice.recoveryBusy.value) return
  if (voice.candidate.value.trim()) {
    if (!useDraft()) return
  } else voice.reset()
  await voice.start()
}
function editText() {
  voice.stopForText()
  emit('edit-text')
}
function useFallback() {
  voice.stopForText()
  emit('fallback')
}
function discard() {
  if (voice.draftActive.value && !window.confirm('停止识别并丢弃这次识别的本页文字与服务端定稿？回答框中的文字不受影响。')) return
  void voice.discardDraft()
}
function discardSaved(id: string) {
  if (window.confirm('丢弃这份服务端语音定稿？回答框中的文字不受影响。')) void voice.discardDraft(id)
}
</script>

<template>
  <section class="realtime-voice" aria-label="实时语音字幕">
    <div class="voice-controls">
      <button v-if="voice.phase.value === 'idle'" class="button button-outline button-small"
        type="button" :disabled="disabled || !voice.supported || voice.recoveryBusy.value" @click="voice.start">{{ answer.trim() ? '补录一段' : '开始实时识别' }}</button>
      <button v-if="voice.phase.value === 'recording'" class="button button-primary button-small"
        type="button" @click="voice.finish()">我答完了，核对文字</button>
      <span v-if="voice.phase.value === 'recording'" class="voice-recording-time">{{ clock }} / 3:00</span>
      <meter v-if="voice.phase.value === 'recording'" min="0" max="1" :value="voice.level.value" aria-label="麦克风输入音量"></meter>
      <span v-if="voice.active.value && voice.phase.value !== 'recording'" class="spinner" aria-hidden="true"></span>
      <button v-if="voice.draftActive.value" class="text-action" type="button" :disabled="voice.recoveryBusy.value" @click="discard">取消并丢弃</button>
    </div>
    <p class="realtime-notice" role="status">{{ voice.notice.value || (!voice.supported
      ? '实时字幕需要安全地址和支持 AudioWorklet 的浏览器，可继续用分段录音或打字。'
      : '音频发送到已配置的百炼服务；成功保存的定稿保留 30 分钟。刷新可恢复定稿，人工修改、录音和未定稿字幕无法恢复。') }}</p>
    <div class="realtime-recovery">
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
    </div>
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
