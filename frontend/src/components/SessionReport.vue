<script setup lang="ts">
import { ref } from 'vue'
import type { useInterview } from '../composables/useInterview'
defineProps<{ interview: ReturnType<typeof useInterview> }>()
const emit = defineEmits<{ locate: [sequence: number] }>()
const expanded = ref(true)
</script>
<template>
  <section v-if="interview.session.value" class="report-area" aria-label="整场复盘">
            <div v-if="interview.reportBusy.value" class="report-loading"><span class="spinner"></span>{{ interview.phase.value === 'report' ? '正在生成本场复盘，已保存的问答不受影响。' : '正在读取已保存的复盘…' }}</div>
            <template v-else-if="interview.report.value?.report">
              <button class="report-toggle" type="button" :aria-expanded="expanded" @click="expanded = !expanded"><span><b>本场复盘</b><small>{{ interview.report.value.source === 'model' ? '模型分析' : '规则统计' }}</small></span><span>{{ interview.report.value.source === 'rule' ? '参与统计 · 未评估能力' : interview.report.value.report.overall === 'solid' ? '进展稳固' : interview.report.value.report.overall === 'weak' ? '需要加强' : '部分达成' }}</span><i>{{ expanded ? '−' : '+' }}</i></button>
              <div v-if="expanded" class="report-content"><p>{{ interview.report.value.report.summary }}</p><div v-for="evaluation in interview.report.value.report.evaluations" :key="evaluation.objective_id" class="evaluation"><div class="evaluation-heading"><strong>{{ interview.session.value.objectives.find((item) => item.id === evaluation.objective_id)?.topic || evaluation.objective_id }}</strong><span>{{ interview.report.value.source === 'rule' ? (evaluation.turn_sequences.length ? '已作答 · 未评估' : '未作答') : evaluation.status === 'covered' ? '已覆盖' : evaluation.status === 'partial' ? '部分覆盖' : '未覆盖' }}</span></div><p>{{ evaluation.comment }}</p><div v-if="evaluation.turn_sequences.length" class="evidence-links">依据 <button v-for="sequence in evaluation.turn_sequences" :key="sequence" type="button" @click="emit('locate', sequence)">回答 {{ sequence }}</button></div></div><div v-if="interview.report.value.report.risks.length" class="suggestions"><strong>复盘限制</strong><ul><li v-for="risk in interview.report.value.report.risks" :key="risk">{{ risk }}</li></ul></div><div v-if="interview.report.value.report.suggestions.length" class="suggestions"><strong>下一步练习</strong><ul><li v-for="item in interview.report.value.report.suggestions" :key="item">{{ item }}</li></ul></div></div>
            </template>
            <div v-else class="report-prompt"><div><strong>{{ interview.report.value?.status === 'failed' ? '复盘生成失败' : '整场复盘' }}</strong><p>{{ interview.report.value?.error_message || '面试已结束。生成复盘查看目标覆盖、回答依据和下一步练习建议。' }}</p></div><button class="button button-primary" type="button" :disabled="interview.reportBusy.value" @click="interview.generateReport()">生成复盘 <span aria-hidden="true">↗</span></button></div>
  </section>
</template>
