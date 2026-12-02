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
}>()
const voice = useRealtimeVoice(
  () => ({ sessionId: props.sessionId, turnId: props.turnId }), () => props.disabled,
)
watch(voice.microphoneActive, (active) => emit('microphone-active', active), { flush: 'sync' })
watch(voice.draftActive, (active) => emit('draft-active', active), { flush: 'sync' })
const merged = computed(() => props.answer.trim()
  ? `${props.answer}\n\n${voice.candidate.value}` : voice.candidate.value)
const canUse = computed(() => !props.disabled && !voice.active.value
  && Boolean(voice.candidate.value.trim()) && merged.value.length <= 8000)
const clock = computed(() => `${Math.floor(voice.seconds.value / 60)}:${String(voice.seconds.value % 60).padStart(2, '0')}`)

function useDraft() {
  if (!canUse.value) return
  if (voice.phase.value === 'interrupted'
    && !window.confirm('识别中断，文字可能不完整。使用当前已定稿文字到回答框，之后手工核对？')) return
  emit('apply', merged.value)
  voice.reset()
}
function discard() {
  if (voice.draftActive.value && !window.confirm('停止识别并丢弃本页实时语音草稿？')) return
  voice.reset()
}
</script>

<template>
  <section class="realtime-voice" aria-label="实时语音字幕">
    <div class="voice-controls">
      <button v-if="voice.phase.value === 'idle'" class="button button-outline button-small"
        type="button" :disabled="disabled || !voice.supported" @click="voice.start">开始实时识别</button>
      <button v-if="voice.phase.value === 'recording'" class="button button-primary button-small"
        type="button" @click="voice.finish()">我答完了，核对文字</button>
      <span v-if="voice.phase.value === 'recording'" class="voice-recording-time">{{ clock }} / 3:00</span>
      <meter v-if="voice.phase.value === 'recording'" min="0" max="1" :value="voice.level.value" aria-label="麦克风输入音量"></meter>
      <span v-if="voice.active.value && voice.phase.value !== 'recording'" class="spinner" aria-hidden="true"></span>
      <button v-if="voice.draftActive.value" class="text-action" type="button" @click="discard">取消并丢弃</button>
    </div>
    <p class="realtime-notice" role="status">{{ voice.notice.value || (!voice.supported
      ? '实时字幕需要安全地址和支持 AudioWorklet 的浏览器，可继续用分段录音或打字。'
      : '边说边显示字幕。音频发送到已配置的百炼服务；本批草稿仅保留在当前页面，刷新会丢失。') }}</p>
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
        <span>使用后仍需提交；原有回答不会自动覆盖。</span></div>
    </template>
  </section>
</template>
