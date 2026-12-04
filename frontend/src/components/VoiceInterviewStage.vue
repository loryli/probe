<script setup lang="ts">
import { computed, nextTick, onBeforeUnmount, onMounted, ref } from 'vue'
import RealtimeVoicePanel from './RealtimeVoicePanel.vue'
import VoiceAnswer from './VoiceAnswer.vue'
import { useQuestionPlayback } from '../composables/useQuestionPlayback'
import { useCloudQuestionPlayback } from '../composables/useCloudQuestionPlayback'
import type { InterviewSession } from '../types'

const props = defineProps<{
  session: InterviewSession
  answer: string
  canAnswer: boolean
  realtimeConfigured: boolean
  ttsConfigured: boolean
  segmentConfigured: boolean
  submitAnswer: (turnId: string, text: string) => Promise<boolean>
}>()
const emit = defineEmits<{
  'update:answer': [text: string]
  'draft-active': [active: boolean]
}>()
const realtimePanel = ref<InstanceType<typeof RealtimeVoicePanel> | null>(null)
const editor = ref<HTMLTextAreaElement | null>(null)
const correctionOpen = ref(false)
const inputMode = ref<'realtime' | 'segment'>('realtime')
const microphoneActive = ref(false)
const recordingPreviewActive = ref(false)
const currentDraftActive = ref(false)
const preservedDrafts = ref<{ turnId: string; question: string; text: string }[]>([])
const question = computed(() => props.session.current_turn)
let disposed = false
const cloudPlayback = useCloudQuestionPlayback(() => props.canAnswer && question.value && props.ttsConfigured
  ? { sessionId: props.session.id, turnId: question.value.id } : null,
() => microphoneActive.value || recordingPreviewActive.value)
const playback = useQuestionPlayback(() => props.canAnswer && question.value
  ? { key: `${props.session.id}:${question.value.id}`, text: question.value.text } : null,
() => microphoneActive.value || recordingPreviewActive.value || cloudPlayback.active.value)

function draftChanged(active: boolean) {
  currentDraftActive.value = active
  if (!disposed) emit('draft-active', active || preservedDrafts.value.length > 0)
}
function preserveDraft(turnId: string, text: string) {
  if (disposed) return
  const previous = preservedDrafts.value.find((item) => item.turnId === turnId)
  if (previous) previous.text = text
  else preservedDrafts.value.push({ turnId, text,
    question: props.session.turns.find((turn) => turn.id === turnId)?.text || '旧问题',
  })
  draftChanged(currentDraftActive.value)
}
function discardDraft(index: number) {
  if (!window.confirm('丢弃这份旧问题的未提交语音文字？')) return
  preservedDrafts.value.splice(index, 1)
  draftChanged(currentDraftActive.value)
}
function openCorrection() {
  realtimePanel.value?.stop()
  correctionOpen.value = true
  void nextTick(() => editor.value?.focus())
}
function applyDraft(text: string) {
  if (!props.canAnswer) return
  emit('update:answer', text)
  openCorrection()
}
function switchInput(mode: 'realtime' | 'segment') {
  if (inputMode.value === mode) return
  if (currentDraftActive.value && !window.confirm('切换会停止当前录音。请先核对未使用的识别文字；分段录音的本地音频会随面板关闭而清除。继续切换吗？')) return
  realtimePanel.value?.stop()
  microphoneActive.value = false
  draftChanged(false)
  inputMode.value = mode
}
async function submitCorrection() {
  if (!question.value || !props.canAnswer || !props.answer.trim() || microphoneActive.value) return
  const submitted = await props.submitAnswer(question.value.id, props.answer)
  if (submitted) correctionOpen.value = false
}
async function submitVoiceAnswer(turnId: string, text: string) {
  if (question.value?.id !== turnId) {
    preserveDraft(turnId, text)
    return false
  }
  const submitted = await props.submitAnswer(turnId, text)
  if (!submitted && props.answer.trim()) openCorrection()
  return submitted
}
defineExpose({ openCorrection })
onMounted(() => draftChanged(false))
onBeforeUnmount(() => { disposed = true })
</script>

<template>
  <section class="voice-stage" aria-label="语音面试工作区">
    <template v-if="session.status !== 'completed'">
    <div class="voice-current-question">
      <p class="eyebrow">{{ question?.is_followup ? 'FOLLOW-UP · 追问' : 'CURRENT QUESTION · 当前问题' }}</p>
      <h2 v-if="question">{{ question.text }}</h2>
      <h2 v-else>{{ session.status === 'paused' ? '面试已暂停' : '正在准备下一问…' }}</h2>
      <p class="voice-stage-hint">使用耳机听题，直接说话回答。播报期间也可以开口打断。</p>
    </div>

    <RealtimeVoicePanel v-if="inputMode === 'realtime' && realtimeConfigured"
      ref="realtimePanel" :session-id="session.id" :turn-id="question?.id ?? ''"
      :answer="answer" :disabled="!canAnswer || cloudPlayback.active.value || playback.state.value !== 'idle' || recordingPreviewActive" :tts-configured="ttsConfigured"
      :submit-answer="submitVoiceAnswer" @apply="applyDraft" @preserve="preserveDraft"
      @draft-active="draftChanged" @microphone-active="microphoneActive = $event"
      @edit-text="openCorrection" @fallback="switchInput('segment')" />
    <p v-if="!realtimeConfigured || !ttsConfigured" class="voice-configuration-note" role="status">
      {{ !realtimeConfigured ? '实时语音识别尚未配置。' : '' }}{{ !ttsConfigured ? '云端播报尚未配置。' : '' }}
      完整语音面试需要同时启用识别与播报；已有场次仍可核对文字或使用已配置的分段录音。
    </p>

    <section v-if="inputMode === 'segment' && question" class="voice-backup" aria-label="分段录音备用方式">
      <div class="voice-controls"><strong>分段录音</strong>
        <button v-if="realtimeConfigured" class="text-action" type="button" :disabled="!canAnswer" @click="switchInput('realtime')">返回实时语音</button>
      </div>
      <VoiceAnswer :key="`${session.id}:${question.id}`" :session-id="session.id" :turn-id="question.id"
        :answer="answer" :disabled="!canAnswer || cloudPlayback.active.value || playback.state.value !== 'idle'" :configured="segmentConfigured"
        @draft-active="draftChanged" @microphone-active="microphoneActive = $event"
        @preview-active="recordingPreviewActive = $event" @apply="applyDraft" />
    </section>
    <div class="voice-controls voice-backup-actions">
      <button v-if="!realtimeConfigured && inputMode !== 'segment'" class="text-action" type="button" :disabled="!canAnswer" @click="switchInput('segment')">使用分段录音</button>
      <button class="text-action" type="button" :disabled="!canAnswer || microphoneActive" @click="openCorrection">核对或补充回答文字</button>
    </div>
    <details class="voice-playback-tools">
      <summary>备用读题方式</summary>
      <div class="voice-controls">
        <button v-if="ttsConfigured && cloudPlayback.supported" class="text-action" type="button"
          :disabled="!canAnswer || microphoneActive || recordingPreviewActive" @click="cloudPlayback.toggle">{{ cloudPlayback.active.value ? '停止云端播报' : '单独云端读题' }}</button>
        <button v-if="playback.supported" class="text-action" type="button"
          :disabled="!canAnswer || microphoneActive || recordingPreviewActive || cloudPlayback.active.value" @click="playback.toggle">{{ playback.state.value === 'idle' ? '设备朗读' : '停止设备朗读' }}</button>
      </div>
      <p v-if="cloudPlayback.error.value || playback.error.value" class="playback-notice" role="alert">{{ cloudPlayback.error.value || playback.error.value }}</p>
      <p v-if="cloudPlayback.notice.value" class="realtime-notice" role="status">{{ cloudPlayback.notice.value }}</p>
    </details>
    <form v-if="correctionOpen && question" class="voice-correction" @submit.prevent="submitCorrection">
      <label for="voice-answer-correction">本题待提交文字</label>
      <textarea id="voice-answer-correction" ref="editor" :value="answer" rows="5" maxlength="8000"
        :disabled="!canAnswer || microphoneActive" placeholder="识别文字可载入这里核对；也可以手工补充。"
        @input="emit('update:answer', ($event.target as HTMLTextAreaElement).value)"></textarea>
      <div class="composer-footer"><span>{{ answer.length.toLocaleString() }} / 8,000 · 核对后手动提交</span>
        <button class="button button-primary" type="submit" :disabled="!canAnswer || microphoneActive || !answer.trim()">提交回答</button>
      </div>
    </form>
    </template>
    <details v-for="(draft, index) in preservedDrafts" :key="draft.turnId" class="preserved-answer" open>
      <summary>保留的未提交语音草稿</summary><p>{{ draft.question }}</p><pre>{{ draft.text }}</pre>
      <button class="text-action" type="button" @click="discardDraft(index)">丢弃这份草稿</button>
    </details>
  </section>
</template>
