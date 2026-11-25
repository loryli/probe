<script setup lang="ts">
import { computed } from 'vue'

interface SourceSnapshot {
  projects: Array<{
    id: string
    name: string
    facts: Array<{ id: string; content: string; evidence_quote?: string | null }>
  }>
  questions: Array<{ id: string; question_text: string; content_version?: number }>
}

const props = defineProps<{
  factIds: string[]
  questionIds: string[]
  queueIds?: string[] | null
  snapshot: SourceSnapshot | null
  resumeVersion: number | null
}>()

// 只解析当前计划内的快照，不用最新资料补齐历史引用。
const facts = computed(() => props.factIds.map((id) => {
  for (const project of props.snapshot?.projects ?? []) {
    const fact = project.facts.find((item) => item.id === id)
    if (fact) return { id, project, fact }
  }
  return { id, project: null, fact: null }
}))
const questions = computed(() => props.questionIds.map((id) => ({
  id,
  question: props.snapshot?.questions.find((item) => item.id === id) ?? null,
  queueIndex: props.queueIds?.indexOf(id) ?? -1,
})))
</script>

<template>
  <details class="objective-sources">
    <summary>查看目标依据 · {{ factIds.length }} 条项目事实 / {{ questionIds.length }} 道原题<template v-if="queueIds">（安排 {{ queueIds.length }} 道）</template></summary>
    <p class="sources-note">以下内容来自生成这份计划时保存的资料。引用存在不代表它与目标一定相关，请结合原文核对。</p>
    <p v-if="!factIds.length && !questionIds.length" class="sources-note">此目标未记录具体引用。</p>
    <article v-for="item in facts" :key="`fact:${item.id}`" class="source-entry">
      <template v-if="item.fact && item.project">
        <strong>{{ item.project.name }}<span v-if="resumeVersion"> · 简历 v{{ resumeVersion }}</span></strong>
        <p class="source-text">{{ item.fact.content }}</p>
        <details v-if="item.fact.evidence_quote" class="source-quote">
          <summary>简历原文依据</summary>
          <blockquote>{{ item.fact.evidence_quote }}</blockquote>
        </details>
        <p v-else class="sources-note">此快照未保存原文引用，请结合项目事实核对。</p>
      </template>
      <p v-else class="source-missing">计划快照中缺少该项目事实，无法展示原文。引用：{{ item.id }}</p>
    </article>
    <article v-for="(item, index) in questions" :key="`question:${item.id}`" class="source-entry">
      <template v-if="item.question">
        <strong>题库原题 {{ index + 1 }}<span v-if="item.question.content_version"> · v{{ item.question.content_version }}</span><span v-if="queueIds"> · {{ item.queueIndex >= 0 ? `安排为本目标第 ${item.queueIndex + 1} 道原题` : '仅作候选' }}</span></strong>
        <p v-if="item.question.question_text" class="source-text">{{ item.question.question_text }}</p>
        <p v-else class="source-missing">此历史快照未保存完整题干，无法展示原文。</p>
      </template>
      <p v-else class="source-missing">计划快照中缺少该题目，无法展示原文。引用：{{ item.id }}</p>
    </article>
  </details>
</template>

<style scoped>
.objective-sources { margin-top: 12px; border-top: 1px solid var(--line); padding-top: 10px; font-size: 13px; line-height: 1.7; overflow-wrap: anywhere; }
summary { cursor: pointer; color: var(--ink-secondary); }
summary:focus-visible { outline: 2px solid var(--accent-text); outline-offset: 3px; }
.sources-note { color: var(--muted); font-size: 12px; margin: 8px 0; }
.source-entry { padding: 12px 0; border-bottom: 1px solid var(--line); }
.source-entry:last-child { border-bottom: 0; }
.source-entry strong { color: var(--ink); }
.source-entry strong span { color: var(--muted); font-weight: 400; }
.source-text, blockquote { white-space: pre-wrap; overflow-wrap: anywhere; margin: 8px 0; }
.source-text { color: var(--ink-secondary); }
.source-quote { font-size: 12px; }
blockquote { border-left: 2px solid var(--line-strong); padding-left: 12px; color: var(--muted); }
.source-missing { color: var(--danger); margin: 8px 0; }
</style>
