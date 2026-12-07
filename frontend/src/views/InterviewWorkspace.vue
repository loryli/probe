<script setup lang="ts">
import { computed, nextTick, onBeforeUnmount, onMounted, ref, watch } from 'vue'
import VoiceInterviewStage from '../components/VoiceInterviewStage.vue'
import SessionTranscript from '../components/SessionTranscript.vue'
import SessionReport from '../components/SessionReport.vue'
import MarkdownText from '../components/MarkdownText.vue'
import ObjectiveProbePoints from '../components/ObjectiveProbePoints.vue'
import { useInterview } from '../composables/useInterview'
import { apiRequest } from '../api/common'

const props = withDefaults(defineProps<{ experience?: 'text' | 'voice'; review?: boolean }>(), { experience: 'text', review: false })
const isVoice = computed(() => props.experience === 'voice')
const interview = useInterview(props.review ? '/history' : isVoice.value ? '/voice-interviews' : '/interviews')
const voiceConfigured = computed(() => Boolean(interview.options.value?.voice_realtime_configured && interview.options.value?.voice_tts_configured))
const selectedPlan = computed(() => interview.availablePlans.value.find(plan => plan.id === interview.selectedPlan.value))
const reportMode = computed(() => props.review || interview.session.value?.status === 'completed')
const panel = ref<'' | 'history' | 'goals' | 'reference'>('')
const answerEditor = ref<HTMLTextAreaElement | null>(null)
const voiceStage = ref<InstanceType<typeof VoiceInterviewStage> | null>(null)
const now = ref(Date.now())
const observedAt = ref(Date.now())
let timer: number | undefined
watch(interview.session, () => { observedAt.value = Date.now() })
watch(() => interview.session.value?.status, (value) => {
  // 结束操作已确认放弃未提交语音；不要将已卸载麦克风的状态留在离开保护中。
  if (value === 'completed') interview.voiceDraftActive.value = false
})
const elapsed = computed(() => {
  const current = interview.session.value
  if (!current) return 0
  return current.elapsed_sec + (current.status === 'active' ? Math.max(0, Math.floor((now.value - observedAt.value) / 1000)) : 0)
})
const clock = computed(() => `${String(Math.floor(elapsed.value / 60)).padStart(2, '0')}:${String(elapsed.value % 60).padStart(2, '0')}`)
const done = computed(() => interview.session.value?.objectives.filter(item => ['covered', 'skipped'].includes(item.status)).length ?? 0)
const objective = computed(() => interview.session.value?.objectives.find(item => item.id === interview.currentQuestion.value?.objective_id))
const opening = computed(() => interview.session.value?.phase === 'self_introduction' || interview.session.value?.phase === 'project_introduction')
const stage = computed(() => interview.session.value?.phase === 'self_introduction' ? '自我介绍' : interview.session.value?.phase === 'project_introduction' ? '项目介绍' : '技术考察')
const statusText = (value: string) => (({ active: '进行中', paused: '已暂停', completed: '已结束', covered: '已推进', skipped: '已略过', pending: '待进入' } as Record<string, string>)[value] ?? value)
const status = computed(() => {
  if (interview.phase.value === 'saving') return '正在保存回答，请稍候…'
  if (interview.phase.value === 'streaming') return !interview.session.value?.answer_count ? '正在准备本场开场…' : interview.session.value.practice_mode === 'question_bank' ? '回答已保存，正在读取下一道原题…' : '回答已保存，面试官正在组织下一问…'
  if (interview.phase.value === 'recovering') return '正在读取本场状态，核对已保存的回答…'
  if (interview.phase.value === 'control') return '正在处理操作…'
  if (interview.session.value?.status === 'paused') return '面试已暂停；草稿保留在本页，恢复后继续回答。'
  return interview.session.value?.error_message || (interview.currentQuestion.value?.is_followup ? '结合上一轮回答继续追问' : '问题已就绪，按自己的思路回答。')
})
interface FrozenQuestion { id: string; question_text: string; standard_answer_text?: string | null; user_notes?: string | null }
const reference = ref<{ planId: string; questions: FrozenQuestion[] } | null>(null)
const referenceBusy = ref(false)
const referenceError = ref('')
const referenceQuestion = computed(() => reference.value && reference.value.planId === interview.session.value?.plan_id ? reference.value.questions.find(item => item.id === interview.currentQuestion.value?.question_id) : undefined)
async function readReference() {
  const planId = interview.session.value?.plan_id
  if (!planId || reference.value?.planId === planId || referenceBusy.value) return
  referenceBusy.value = true; referenceError.value = ''
  try {
    const result = await apiRequest<{ snapshot: { questions: FrozenQuestion[] } | null }>(`/interview-plans/${planId}`)
    reference.value = { planId, questions: result.snapshot?.questions ?? [] }
  } catch (cause) { referenceError.value = cause instanceof Error ? cause.message : '读取冻结参考答案失败。' }
  finally { referenceBusy.value = false }
}
function togglePanel(value: typeof panel.value) { panel.value = panel.value === value ? '' : value; if (panel.value === 'reference') void readReference() }
async function locate(sequence: number) {
  panel.value = 'history'
  await nextTick()
  const node = document.getElementById(`turn-${sequence}`)
  node?.scrollIntoView({ block: 'center', behavior: window.matchMedia('(prefers-reduced-motion: reduce)').matches ? 'auto' : 'smooth' })
  node?.focus({ preventScroll: true })
}
function locateEvidence(turnId: string) { const turn = interview.session.value?.turns.find(item => item.id === turnId); if (turn) void locate(turn.sequence) }
async function submitVoiceAnswer(turnId: string, text: string) {
  if (!interview.canAnswer.value || interview.currentQuestion.value?.id !== turnId) return false
  interview.answer.value = text
  await interview.submitAnswer()
  return !interview.error.value && interview.currentQuestion.value?.id !== turnId
}
function restoreAnswer() { interview.restoreAnswer(); if (isVoice.value && interview.answer.value.trim()) voiceStage.value?.openCorrection(); else void nextTick(() => answerEditor.value?.focus()) }
function keySubmit(event: KeyboardEvent) { if ((event.ctrlKey || event.metaKey) && event.key === 'Enter' && !event.isComposing) { event.preventDefault(); void interview.submitAnswer() } }
onMounted(() => { void interview.initialize(); timer = window.setInterval(() => { now.value = Date.now() }, 1000) })
onBeforeUnmount(() => window.clearInterval(timer))
</script>

<template>
  <main class="interview-page" :class="{ 'voice-interview-page': isVoice, 'report-page': reportMode }">
    <header class="focus-bar">
      <RouterLink class="text-action" :to="reportMode ? '/history' : '/'">← {{ reportMode ? '历史复盘' : '返回工作台' }}</RouterLink>
      <div class="focus-session-title"><strong>{{ interview.session.value?.direction || (isVoice ? '准备语音面试' : '准备文字面试') }}</strong><small v-if="interview.session.value">{{ statusText(interview.session.value.status) }} · {{ isVoice && !reportMode ? '语音' : reportMode ? '面试记录' : '文字' }}</small></div>
      <div v-if="interview.session.value" class="session-header-actions"><template v-if="!reportMode"><span class="session-clock">{{ clock }}</span><button class="button button-quiet button-small" :disabled="interview.isLocked.value" @click="interview.control(interview.session.value.status === 'paused' ? 'resume' : 'pause')">{{ interview.session.value.status === 'paused' ? '恢复面试' : '暂停' }}</button><button class="button button-end button-small" :disabled="interview.isLocked.value" @click="interview.control('end')">结束面试</button></template><button class="button button-outline button-small" :disabled="interview.isLocked.value" @click="interview.refresh">读取状态</button></div>
    </header>
    <div v-if="interview.pageBusy.value && !interview.session.value" class="empty-state" role="status"><span class="spinner"></span>正在准备工作区</div>
    <section v-else-if="!interview.session.value" class="session-start">
      <p class="eyebrow">READY WHEN YOU ARE</p><h1>{{ isVoice ? '听题，开口回答。' : '整理思路，写清依据。' }}</h1><p class="quiet-copy">使用已确认计划开始；新计划可以从准备流程创建。</p>
      <template v-if="interview.availablePlans.value.length"><label class="editor-label" for="plan-choice">本次训练计划</label><select id="plan-choice" v-model="interview.selectedPlan.value" class="select-control"><option v-for="plan in interview.availablePlans.value" :key="plan.id" :value="plan.id">{{ plan.direction || '模拟面试' }} · {{ plan.duration_minutes }} 分钟 · {{ plan.practice_mode === 'question_bank' ? '题库原题' : '简历项目' }}</option></select><div v-if="selectedPlan" class="start-plan-summary"><span>资料版本与题目已随计划冻结</span><strong>{{ selectedPlan.objective_count }} 个目标 · {{ selectedPlan.duration_minutes }} 分钟参考时长</strong></div><label class="editor-label" for="interview-mode">{{ selectedPlan?.practice_mode === 'question_bank' ? '回答分析' : '面试方式' }}</label><select id="interview-mode" v-model="interview.mode.value" class="select-control"><option value="model">{{ selectedPlan?.practice_mode === 'question_bank' ? '原题练习 + 独立 AI 分析' : 'AI 动态面试' }}</option><option value="rule">{{ selectedPlan?.practice_mode === 'question_bank' ? '仅练原题' : '规则练习' }}</option></select><p v-if="isVoice && !voiceConfigured" class="inline-error">实时识别与云端播报尚未同时配置，完成配置后刷新页面。</p><button class="button button-primary" :disabled="interview.pageBusy.value || (isVoice && !voiceConfigured)" @click="interview.start">{{ interview.pageBusy.value ? '正在创建场次…' : '开始本场面试 →' }}</button></template>
      <div v-else class="notice">尚无已确认计划。先选择范围、生成并确认计划，再进入面试。</div><RouterLink class="text-action" :to="{ path: '/prepare', query: { experience } }">创建新的面试计划 →</RouterLink>
    </section>
    <div v-else-if="reportMode" class="session-review-body">
      <header class="report-heading"><p class="eyebrow">SESSION REVIEW</p><h1>{{ interview.session.value.direction || '本场面试' }}</h1><p>{{ new Date(interview.session.value.started_at).toLocaleString('zh-CN') }} · {{ interview.session.value.answer_count }} 个回答 · 有效用时 {{ Math.floor(interview.session.value.elapsed_sec / 60) }} 分钟</p><div v-if="interview.session.value.status !== 'completed'" class="notice">本场尚未结束，可查看已保存问答。<RouterLink class="text-action" :to="`/voice-interviews/${interview.session.value.id}`">用语音继续 →</RouterLink><RouterLink class="text-action" :to="`/interviews/${interview.session.value.id}`">用文字继续 →</RouterLink></div></header>
      <SessionReport v-if="interview.session.value.status === 'completed'" :interview="interview" @locate="locate" />
      <details v-if="interview.preservedAnswer.value" class="preserved-answer" open><summary>本页保留的未提交文字</summary><p>{{ interview.preservedAnswer.value.question }}</p><pre>{{ interview.preservedAnswer.value.text }}</pre><button class="text-action" @click="interview.preservedAnswer.value = null">丢弃这份未提交文字</button></details>
      <h2 class="review-transcript-title">逐轮回看与记忆证据</h2><p class="quiet-copy">记忆候选须由你确认。单轮证据不代表能力定论。</p>
      <p v-if="interview.analysisError.value" class="inline-error">{{ interview.analysisError.value }} <button class="text-action" @click="interview.loadAnalyses(interview.session.value.id)">重新读取分析</button></p>
      <SessionTranscript :interview="interview" />
    </div>
    <div v-else class="focus-workspace" :class="{ 'with-panel': panel }">
      <section class="interview-main">
        <div class="interview-progress"><span>{{ stage }}<template v-if="interview.currentQuestion.value?.is_followup"> · 追问</template></span><span>{{ done }} / {{ interview.session.value.objectives.length }} 目标已推进 · {{ interview.session.value.answer_count }} 个回答</span></div>
        <p class="session-status" role="status" aria-live="polite">{{ status }}</p>
        <div v-if="interview.session.value.error_code || (!interview.currentQuestion.value && !interview.isLocked.value)" class="inline-error"><span>{{ interview.session.value.error_message || '尚未取得下一问。' }}</span><button class="text-action" :disabled="interview.isLocked.value" @click="interview.refresh">先读取状态</button><button class="text-action" :disabled="interview.isLocked.value" @click="interview.retry">重试生成下一步</button></div>
        <VoiceInterviewStage v-if="isVoice" ref="voiceStage" :key="interview.session.value.id" :session="interview.session.value" :answer="interview.answer.value" :can-answer="interview.canAnswer.value" :realtime-configured="Boolean(interview.options.value?.voice_realtime_configured)" :tts-configured="Boolean(interview.options.value?.voice_tts_configured)" :segment-configured="Boolean(interview.options.value?.voice_transcription_configured)" :submit-answer="submitVoiceAnswer" @update:answer="interview.answer.value = $event" @draft-active="interview.voiceDraftActive.value = $event" />
        <template v-else>
          <section class="current-question"><p class="eyebrow">{{ opening ? 'INTERVIEW OPENING' : objective?.source === 'project' ? 'PROJECT QUESTION' : 'QUESTION BANK' }}</p><h1>{{ interview.currentQuestion.value?.text || '正在准备下一问…' }}</h1><p v-if="objective">{{ objective.topic }}</p></section>
          <p v-if="interview.liveText.value" class="streaming-question" role="status">{{ interview.liveText.value }}<span class="spinner"></span></p>
          <form class="answer-composer" @submit.prevent="interview.submitAnswer()"><div class="composer-label"><label for="answer-draft">你的回答</label><span>{{ interview.answer.value.length.toLocaleString() }} / 8,000</span></div><textarea id="answer-draft" ref="answerEditor" v-model="interview.answer.value" :disabled="!interview.canAnswer.value" maxlength="8000" rows="8" placeholder="从结论开始，再说清依据、选择和结果…" @keydown="keySubmit"></textarea><footer class="composer-footer"><span>提交后先保存回答，再生成下一问 <kbd>Ctrl ↵</kbd></span><button class="button button-primary" :disabled="!interview.canAnswer.value || !interview.answer.value.trim()">{{ interview.phase.value === 'saving' ? '保存中…' : '提交回答 ↑' }}</button></footer></form>
        </template>
        <details v-if="interview.preservedAnswer.value" class="preserved-answer" open><summary>保留的未提交草稿</summary><p>{{ interview.preservedAnswer.value.question }}</p><pre>{{ interview.preservedAnswer.value.text }}</pre><button class="text-action" :disabled="!interview.canAnswer.value" @click="restoreAnswer">载入当前回答框</button></details>
        <nav class="auxiliary-controls" aria-label="面试辅助信息"><button class="button button-quiet button-small" :aria-pressed="panel === 'reference'" @click="togglePanel('reference')">参考答案与笔记</button><button class="button button-quiet button-small" :aria-pressed="panel === 'goals'" @click="togglePanel('goals')">考察目标与知识点</button><button class="button button-quiet button-small" :aria-pressed="panel === 'history'" @click="togglePanel('history')">历史对话 · {{ interview.session.value.answer_count }}</button><button class="text-action" :disabled="interview.isLocked.value || interview.session.value.status !== 'active'" @click="interview.control('skip')">{{ opening ? '跳过介绍' : '跳过当前目标' }}</button></nav>
        <p class="quiet-copy timing-note">参考 {{ Math.floor(interview.session.value.duration_target_sec / 60) }} 分钟 · 暂停不计时 · 到时继续，不自动结束</p>
      </section>
      <aside v-if="panel" class="interview-assist"><header class="section-heading"><h2>{{ panel === 'history' ? '历史对话与分析' : panel === 'goals' ? '本场考察目标' : '个人参考资料' }}</h2><button class="icon-button" aria-label="关闭辅助面板" @click="panel = ''">×</button></header>
        <template v-if="panel === 'history'"><p v-if="interview.analysisError.value" class="inline-error">{{ interview.analysisError.value }} <button class="text-action" @click="interview.loadAnalyses(interview.session.value.id)">重新读取</button></p><SessionTranscript :interview="interview" /></template>
        <template v-else-if="panel === 'goals'"><article v-for="item in interview.session.value.objectives" :key="item.id" class="assist-objective"><div><span class="status-chip chip-green">{{ statusText(item.status) }}</span><span class="quiet-copy">{{ Math.floor(item.elapsed_sec / 60) }} / {{ Math.floor(item.time_budget_sec / 60) }} 分钟参考</span></div><h3>{{ item.topic }}</h3><ObjectiveProbePoints :points="item.probe_points ?? []" :switch-condition="item.switch_condition" :assessments="item.point_assessments ?? []" @locate="locateEvidence" /></article></template>
        <template v-else><p class="quiet-copy">来自本场冻结的计划资料，不读取后来修改的题库答案。</p><p v-if="referenceBusy" role="status"><span class="spinner"></span> 正在读取参考资料</p><p v-else-if="referenceError" class="inline-error">{{ referenceError }} <button class="text-action" @click="readReference">重新读取</button></p><template v-else-if="referenceQuestion"><h3>{{ referenceQuestion.question_text }}</h3><MarkdownText v-if="referenceQuestion.standard_answer_text" :text="referenceQuestion.standard_answer_text" /><p v-else class="quiet-copy">本场快照没有保存该题的参考答案。</p><details v-if="referenceQuestion.user_notes"><summary>我的笔记</summary><MarkdownText :text="referenceQuestion.user_notes" /></details></template><p v-else class="notice">当前为介绍或项目动态提问，没有对应的题库标准答案。可查看考察目标与本场证据。</p></template>
      </aside>
    </div>
    <div v-if="interview.error.value" class="toast toast-error" role="alert"><span>{{ interview.error.value }}</span><button aria-label="关闭提示" @click="interview.error.value = ''">×</button></div>
  </main>
</template>
