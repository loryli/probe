<script setup lang="ts">
import { computed, onBeforeUnmount, onMounted, ref, watch } from 'vue'
import { useRoute } from 'vue-router'
import AppDialog from '../components/AppDialog.vue'
import MarkdownText from '../components/MarkdownText.vue'
import { questionApi, type Question, type QuestionScope } from '../api/questions'

const route = useRoute()
const items = ref<Question[]>([])
const index = ref(0)
const revealed = ref(false)
const directoryOpen = ref(false)
const busy = ref(false)
const error = ref('')
const category = ref('')
const total = ref(0)
const complete = ref(false)
const question = computed(() => items.value[index.value])
const scope = computed<QuestionScope>(() => ({ category: String(route.query.category ?? ''), search: String(route.query.search ?? ''), active: String(route.query.active ?? ''), order: route.query.order === 'updated' ? 'updated' : 'source' }))
const back = computed(() => ({ path: '/questions', query: { ...route.query, question: question.value?.id } }))
let generation = 0
async function load() {
  const token = ++generation
  busy.value = true; error.value = ''; items.value = []; index.value = 0; complete.value = false
  try {
    const [page, categories] = await Promise.all([questionApi.list(scope.value), questionApi.categories()])
    if (token !== generation) return
    total.value = page.total
    items.value = page.items
    category.value = scope.value.category === 'none' ? '未分类' : categories.items.find(item => item.id === scope.value.category)?.name || '全部题目'
  } catch (cause) { if (token === generation) error.value = cause instanceof Error ? cause.message : '读取复习范围失败。' }
  finally { if (token === generation) busy.value = false }
}
async function go(next: number) {
  if (busy.value || next < 0) return
  if (next >= total.value) { complete.value = true; return }
  if (next >= items.value.length) {
    busy.value = true; error.value = ''
    const token = generation
    try {
      const page = await questionApi.list(scope.value, items.value.length)
      if (token !== generation) return
      total.value = page.total
      items.value.push(...page.items)
      if (!items.value[next]) { error.value = '题库范围已经变化，请重新读取后复习。'; return }
    } catch (cause) { error.value = cause instanceof Error ? cause.message : '下一组题目读取失败，当前题保留。'; return }
    finally { if (token === generation) busy.value = false }
  }
  index.value = next; revealed.value = false; complete.value = false
  window.scrollTo({ top: 0 })
}
function keydown(event: KeyboardEvent) {
  if (directoryOpen.value || busy.value || complete.value || !question.value || event.altKey || event.ctrlKey || event.metaKey || event.isComposing) return
  if ((event.target as HTMLElement).closest('input, textarea, select, button, a, [contenteditable="true"], dialog')) return
  if (event.code === 'Space') { event.preventDefault(); revealed.value = !revealed.value }
  if (event.key === 'ArrowRight') { event.preventDefault(); void go(index.value + 1) }
  if (event.key === 'ArrowLeft') { event.preventDefault(); void go(index.value - 1) }
}
watch(scope, load)
onMounted(() => { void load(); window.addEventListener('keydown', keydown) })
onBeforeUnmount(() => { generation++; window.removeEventListener('keydown', keydown) })
</script>

<template>
  <main class="review-page">
    <header class="focus-bar"><RouterLink class="text-action" :to="back">← 返回题库</RouterLink><span>{{ category }}<template v-if="scope.search"> · 搜索「{{ scope.search }}」</template></span><button class="button button-outline button-small" :disabled="!items.length" @click="directoryOpen = true">题目目录</button></header>
    <div class="review-body">
      <p v-if="error" class="inline-error" role="alert">{{ error }} <button class="text-action" @click="load">重新读取范围</button></p>
      <div v-if="busy && !question" class="empty-state" role="status"><span class="spinner"></span>正在读取题目</div>
      <section v-else-if="complete" class="empty-state"><p class="eyebrow">END OF THIS RANGE</p><h1>这一组题已经浏览完了。</h1><p>可以重新浏览，或返回题库选择其他范围。</p><div class="hero-actions"><button class="button button-primary" @click="go(0)">重新浏览</button><RouterLink class="button button-outline" :to="back">返回题库</RouterLink></div></section>
      <template v-else-if="question"><div class="review-meta"><span class="eyebrow">QUESTION {{ String(index + 1).padStart(2, '0') }} / {{ total }}</span><span class="quiet-copy">自行口头回答后，再展开答案</span></div><h1 class="review-title"><MarkdownText inline :text="question.question_text" /></h1>
        <div v-if="!revealed" class="answer-cover"><p>先尝试用自己的语言回答。</p><button class="button button-primary" @click="revealed = true">展开我的答案 <kbd>Space</kbd></button><small>不录音，不评分，也不保存复习进度。</small></div>
        <section v-else class="review-answer"><header class="section-heading"><h2>我的答案</h2><button class="text-action" @click="revealed = false">收起答案</button></header><MarkdownText v-if="question.standard_answer_text" :text="question.standard_answer_text" /><div v-else class="notice"><p>这道题尚未填写答案。</p><RouterLink class="text-action" :to="back">返回题库补充 →</RouterLink></div><details v-if="question.user_notes" class="review-notes"><summary>复习笔记</summary><MarkdownText :text="question.user_notes" /></details></section>
        <footer class="review-navigation"><button class="button button-outline" :disabled="index === 0 || busy" @click="go(index - 1)">← 上一题</button><span>{{ index + 1 }} / {{ total }}<small>左右键切换题目</small></span><button class="button button-primary" :disabled="busy" @click="go(index + 1)">{{ busy ? '读取中…' : index + 1 === total ? '完成本组' : '下一题 →' }}</button></footer><p class="quiet-copy review-order-note">{{ scope.order === 'updated' ? '按最近更新时间复习；可返回题库切换为文档原顺序。' : '按文档原顺序复习；新导入批次在前，每批保留原文题序，手工题按创建时间排列。' }}</p>
      </template>
      <div v-else-if="!busy && !error" class="empty-state"><h2>当前范围没有题目。</h2><RouterLink class="button button-outline" :to="back">返回选择范围</RouterLink></div>
    </div>
    <AppDialog v-model:open="directoryOpen" title="本次复习目录"><p class="quiet-copy">已读取 {{ items.length }} / {{ total }} 道；继续翻题会按需读取后续题目。</p><button v-for="(item, n) in items" :key="item.id" class="directory-item" :class="{ active: n === index }" @click="go(n); directoryOpen = false"><span>{{ String(n + 1).padStart(2, '0') }}</span>{{ item.question_text }}</button></AppDialog>
  </main>
</template>
