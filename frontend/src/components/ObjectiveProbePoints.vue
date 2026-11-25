<script setup lang="ts">
import type { ProbeAssessment, ProbePoint } from '../types'

const props = defineProps<{
  points: ProbePoint[]
  switchCondition?: string
  assessments?: ProbeAssessment[]
}>()
const emit = defineEmits<{ locate: [turnId: string] }>()
const assessment = (id: string) => props.assessments?.find((item) => item.point_id === id)
const labels = { covered: '模型判断充分 · 引用已定位', partial: '仍需补充', uncertain: '待核对' }
const depthLabels = { foundation: '基础概念', practice: '实际排查', tradeoff: '架构取舍', operations: '线上治理' }
function assessmentLabel(id: string) {
  const item = assessment(id)
  return item ? labels[item.status] : '尚无有效引用'
}
</script>

<template>
  <details v-if="points.length" class="objective-probes">
    <summary>考察点与切换条件 · {{ points.length }} 项</summary>
    <p v-if="assessments !== undefined" class="probe-note">本场临时证据；引用匹配不代表事实已核实，目标推进不等于技术达标。</p>
    <ul>
      <li v-for="point in points" :key="point.id">
        <strong>{{ point.aspect || point.description }}</strong>
        <span class="probe-label">{{ point.required ? '必填证据' : '辅助证据' }}<template v-if="point.depth"> · {{ depthLabels[point.depth] }}</template><template v-if="assessments !== undefined"> · {{ assessmentLabel(point.id) }}</template></span>
        <p v-if="point.expected_evidence" class="probe-note">证据要求 · {{ point.expected_evidence }}</p>
        <figure v-for="quote in assessment(point.id)?.evidence ?? []" :key="`${quote.turn_id}:${quote.quote}`">
          <blockquote>{{ quote.quote }}</blockquote>
          <figcaption><button type="button" @click="emit('locate', quote.turn_id)">查看对应回答 →</button></figcaption>
        </figure>
      </li>
    </ul>
    <p v-if="switchCondition" class="probe-note"><b>切换参考：</b>{{ switchCondition }}</p>
  </details>
</template>

<style scoped>
.objective-probes { margin-top: 12px; padding-top: 10px; border-top: 1px solid var(--line); font-size: 12px; line-height: 1.7; overflow-wrap: anywhere; }
summary { cursor: pointer; color: var(--ink); font-weight: 600; }
ul { margin: 10px 0; padding-left: 18px; }
li { margin: 10px 0; }
strong { font-size: inherit; color: var(--ink); }
.probe-label { display: block; color: var(--muted); }
.probe-note { margin: 8px 0; color: var(--muted); }
figure { margin: 8px 0; }
blockquote { margin: 0; padding-left: 10px; border-left: 2px solid var(--line-strong); white-space: pre-wrap; color: var(--ink-secondary); }
button { border: 0; background: transparent; padding: 4px 0; color: var(--accent-text); cursor: pointer; font: inherit; }
button:hover { text-decoration: underline; }
button:active { opacity: .7; }
summary:focus-visible, button:focus-visible { outline: 2px solid var(--accent-text); outline-offset: 3px; }
</style>
