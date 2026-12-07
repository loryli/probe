<script setup lang="ts">
import { computed, onMounted, ref } from 'vue'
import AppIcon from '../components/AppIcon.vue'
import { interviewApi } from '../api/interviews'
import type { SessionSummary } from '../types'

const sessions = ref<SessionSummary[]>([])
const busy = ref(true)
const error = ref('')
const ongoing = computed(() => sessions.value.find(item => item.status !== 'completed'))
const recent = computed(() => sessions.value.filter(item => item.status === 'completed').slice(0, 3))
const date = (value: string) => new Date(value).toLocaleString('zh-CN', { month: 'numeric', day: 'numeric', hour: '2-digit', minute: '2-digit' })
async function load() {
  busy.value = true; error.value = ''
  try { sessions.value = (await interviewApi.list(0, 20)).items }
  catch (cause) { error.value = cause instanceof Error ? cause.message : '无法读取最近场次。' }
  finally { busy.value = false }
}
onMounted(load)
</script>

<template>
  <main class="content-page training-page">
    <section class="training-hero">
      <div class="hero-copy"><p class="eyebrow">YOUR PERSONAL INTERVIEW STUDIO</p><h1>下一次面试，<br /><em>从这一次练习开始。</em></h1><p class="lead">用真实的项目和自己的题库练习表达。选定范围，进入面试，再从每一轮回答中找到可以改进的地方。</p><div class="hero-actions"><RouterLink class="button button-primary" to="/prepare?experience=voice"><AppIcon name="mic" />开始语音面试</RouterLink><RouterLink class="button button-outline" to="/prepare?experience=text"><AppIcon name="text" />开始文字面试</RouterLink></div><p class="quiet-copy">先选择资料与时间，再检查本场计划。</p></div>
      <aside class="continue-panel">
        <p class="eyebrow">{{ ongoing ? 'CONTINUE YOUR SESSION' : 'A SPACE TO PRACTICE' }}</p>
        <div v-if="busy" class="empty-state compact" role="status"><span class="spinner"></span>正在读取最近练习</div>
        <div v-else-if="error" class="inline-error" role="alert">{{ error }}<button class="text-action" @click="load">重新读取</button></div>
        <template v-else-if="ongoing"><span class="status-chip chip-green">{{ ongoing.status === 'paused' ? '已暂停' : '进行中' }}</span><h2>{{ ongoing.direction || '模拟面试' }}</h2><p>已保存 {{ ongoing.answer_count }} 个回答<br />已推进 {{ ongoing.objective_done }} / {{ ongoing.objective_total }} 个目标</p><div class="progress-track"><span :style="{ width: `${ongoing.objective_total ? ongoing.objective_done / ongoing.objective_total * 100 : 0}%` }"></span></div><div class="hero-actions"><RouterLink class="button button-primary" :to="`/voice-interviews/${ongoing.id}`">用语音继续</RouterLink><RouterLink class="text-action" :to="`/interviews/${ongoing.id}`">用文字继续 →</RouterLink></div></template>
        <template v-else><span class="hero-symbol" aria-hidden="true"><AppIcon name="mic" /></span><h2>留一段时间，认真回答。</h2><p>可以只练题库，也可以围绕简历和项目进行模拟面试。</p><RouterLink class="text-action" to="/planner">复用已有计划 →</RouterLink></template>
      </aside>
    </section>
    <div class="home-columns">
      <section><header class="section-heading"><h2>最近复盘</h2><RouterLink class="text-action" to="/history">全部记录 →</RouterLink></header><RouterLink v-for="item in recent" :key="item.id" class="recent-row" :to="`/history/${item.id}`"><div><h3>{{ item.direction || '模拟面试' }}</h3><p>{{ date(item.created_at) }} · {{ item.answer_count }} 个回答 · {{ Math.floor(item.elapsed_sec / 60) }} 分钟</p></div><AppIcon name="arrow" /></RouterLink><div v-if="!busy && !error && !recent.length" class="empty-state compact"><h3>完成一场面试后，在这里回看。</h3><p>问答记录会保留，整场复盘由你明确点击生成。</p></div></section>
      <section><header class="section-heading"><h2>面试前的准备</h2></header><RouterLink class="preparation-link" to="/questions"><span class="topic-icon"><AppIcon name="book" /></span><div><h3>复习自己的题库</h3><p>先看问题，口头回答，再展开答案。</p></div><AppIcon name="arrow" /></RouterLink><RouterLink class="preparation-link" to="/materials"><span class="topic-icon"><AppIcon name="file" /></span><div><h3>整理简历与项目</h3><p>核对资料，让面试围绕真实经历展开。</p></div><AppIcon name="arrow" /></RouterLink><RouterLink class="preparation-link" to="/planner"><span class="topic-icon"><AppIcon name="history" /></span><div><h3>管理已有计划</h3><p>检查目标，复用已确认的资料范围。</p></div><AppIcon name="arrow" /></RouterLink></section>
    </div>
  </main>
</template>
