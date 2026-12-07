<script setup lang="ts">
import type { useInterview } from '../composables/useInterview'
import type { InterviewTurn } from '../types'
const props = defineProps<{ interview: ReturnType<typeof useInterview> }>()
function objectiveFor(turn: InterviewTurn) { return props.interview.session.value?.objectives.find(item => item.id === turn.objective_id) }
const accuracyText = (value?: string) => (({ accurate: '基本准确', plausible_incomplete: '方向合理但不完整', incorrect: '存在技术问题', uncertain: '暂无法判断' } as Record<string, string>)[value ?? ''] ?? '分析完成')
const coverageText = (value: string) => (({ covered: '已覆盖', partial: '部分覆盖', missing: '未覆盖', uncertain: '待确认' } as Record<string, string>)[value] ?? value)
const memoryStatusText = (value: string) => (({ pending: '待确认', confirmed: '已确认', rejected: '已忽略' } as Record<string, string>)[value] ?? value)
function retryTurnAnalysis(turnId: string) { const job = props.interview.analysisFor(turnId); if (job) void props.interview.retryAnalysis(job.id) }
</script>
<template>
  <div v-if="interview.session.value" class="transcript-content">
            <article v-for="turn in interview.session.value.turns" :id="`turn-${turn.sequence}`" :key="turn.id" tabindex="-1" class="turn-row" :class="`turn-${turn.role}`">
              <div v-if="turn.role === 'interviewer'" class="turn-avatar interviewer-avatar">面</div>
              <div class="turn-content">
                <div class="turn-meta"><span>{{ turn.role === 'interviewer' ? '面试官' : '你的回答' }}</span><span>第 {{ turn.sequence }} 轮</span><span v-if="turn.role === 'interviewer' && turn.is_followup" class="followup-tag">追问</span><span v-if="turn.role === 'candidate' && turn.answered" class="saved-tag">已保存</span></div>
                <p class="turn-text">{{ turn.text }}</p>
                <div v-if="turn.stage === 'self_introduction' || turn.stage === 'project_introduction'" class="turn-source">{{ turn.stage === 'self_introduction' ? '开场 · 自我介绍' : '开场 · 项目介绍' }}</div><div v-else-if="turn.role === 'interviewer' && objectiveFor(turn)" class="turn-source">{{ objectiveFor(turn)?.source === 'project' ? '项目事实' : '个人题库' }} <span>·</span> {{ objectiveFor(turn)?.topic }}</div>
                <div v-if="turn.role === 'candidate' && turn.decision?.observation" class="turn-observation">本轮观察：{{ turn.decision.observation }}</div>
                <div v-if="turn.decision?.coverage_note" class="turn-observation">{{ turn.decision.coverage_note }}</div>
                <div v-if="turn.role === 'candidate' && interview.analysisFor(turn.id)" class="turn-analysis">
                  <div v-if="['pending', 'running'].includes(interview.analysisFor(turn.id)?.status ?? '') && !interview.analysisFor(turn.id)?.retryable" class="analysis-running"><span class="spinner"></span><span>逐轮分析进行中，不影响下一题</span></div>
                  <div v-else-if="interview.analysisFor(turn.id)?.status === 'failed' || interview.analysisFor(turn.id)?.retryable" class="analysis-failed"><span>{{ interview.analysisFor(turn.id)?.error_message || '逐轮分析未完成' }}</span><button v-if="interview.analysisFor(turn.id)?.retryable" type="button" :disabled="interview.analysisBusyIds.value.includes(interview.analysisFor(turn.id)?.id ?? '')" @click="retryTurnAnalysis(turn.id)">{{ interview.analysisBusyIds.value.includes(interview.analysisFor(turn.id)?.id ?? '') ? '正在重试…' : '重试分析' }}</button></div>
                  <details v-else-if="interview.analysisFor(turn.id)?.result" class="analysis-result">
                    <summary><span>逐轮分析</span><strong>{{ accuracyText(interview.analysisFor(turn.id)?.result?.technical_accuracy.label) }}</strong></summary>
                    <div class="analysis-result-body">
                      <p>{{ interview.analysisFor(turn.id)?.result?.technical_accuracy.reason }}</p>
                      <div v-if="interview.analysisFor(turn.id)?.result?.knowledge_points.length" class="analysis-topics"><span v-for="item in interview.analysisFor(turn.id)?.result?.knowledge_points" :key="`${item.topic}-${item.coverage}`">{{ item.topic }} · {{ coverageText(item.coverage) }}</span></div>
                      <ul v-if="interview.analysisFor(turn.id)?.result?.observations.length"><li v-for="item in interview.analysisFor(turn.id)?.result?.observations" :key="`${item.type}-${item.statement}`"><strong>{{ item.topic }}</strong>：{{ item.statement }}<blockquote v-for="evidence in item.evidence" :key="evidence.quote">“{{ evidence.quote }}”</blockquote></li></ul>
                      <p v-if="interview.analysisFor(turn.id)?.result?.warnings.length" class="analysis-warning">{{ interview.analysisFor(turn.id)?.result?.warnings.join('；') }}</p>
                      <section v-if="interview.analysisFor(turn.id)?.memory_candidates.length" class="memory-candidates" aria-label="结构化记忆候选">
                        <h4>记忆证据候选</h4>
                        <p>只有你确认的证据才会保留为长期记忆；单条证据不代表能力定论。</p>
                        <article v-for="item in interview.analysisFor(turn.id)?.memory_candidates" :key="item.id" class="memory-candidate">
                          <div><strong>{{ item.topic_key }}</strong><span :class="`memory-${item.status}`">{{ memoryStatusText(item.status) }}</span></div>
                          <p>{{ item.statement }}</p>
                          <div class="memory-actions">
                            <button type="button" :disabled="interview.memoryBusyIds.value.includes(item.id) || item.status === 'confirmed'" @click="interview.updateMemoryCandidate(item.id, 'confirmed', item.revision)">确认保留</button>
                            <button type="button" :disabled="interview.memoryBusyIds.value.includes(item.id) || item.status === 'rejected'" @click="interview.updateMemoryCandidate(item.id, 'rejected', item.revision)">忽略</button>
                          </div>
                        </article>
                      </section>
                    </div>
                  </details>
                </div>
              </div>
              <div v-if="turn.role === 'candidate'" class="turn-avatar candidate-avatar">我</div>
            </article>

    <p v-if="!interview.session.value.turns.length" class="quiet-copy">尚无已保存的问答记录。</p>
  </div>
</template>
