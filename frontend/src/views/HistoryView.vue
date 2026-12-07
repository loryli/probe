<script setup lang="ts">
import { computed, onMounted, ref } from 'vue'
import { interviewApi } from '../api/interviews'
import type { SessionSummary } from '../types'

const sessions = ref<SessionSummary[]>([])
const total = ref(0)
const offset = ref(0)
const limit = 20
const busy = ref(false)
const deleting = ref(false)
const error = ref('')
const selected = ref<string[]>([])
const search = ref('')
const status = ref('')
const visible = computed(() => sessions.value.filter(item => (!status.value || item.status === status.value) && item.direction.toLocaleLowerCase().includes(search.value.toLocaleLowerCase())))
const selectable = computed(() => visible.value.filter(item => item.status !== 'active'))
const allSelected = computed(() => selectable.value.length > 0 && selectable.value.every(item => selected.value.includes(item.id)))
const label = (value: string) => (({ active: '进行中', paused: '已暂停', completed: '已结束' } as Record<string, string>)[value] ?? value)
const date = (value: string) => new Date(value).toLocaleString('zh-CN', { month: 'numeric', day: 'numeric', hour: '2-digit', minute: '2-digit' })
async function load(next = offset.value) {
  if (busy.value) return
  busy.value = true; error.value = ''
  try {
    let page = await interviewApi.list(next, limit)
    if (!page.items.length && next > 0) page = await interviewApi.list(Math.max(0, Math.floor((page.total - 1) / limit) * limit), limit)
    sessions.value = page.items; total.value = page.total; offset.value = page.offset; selected.value = []
  } catch (cause) { error.value = cause instanceof Error ? cause.message : '读取历史失败。' }
  finally { busy.value = false }
}
async function remove() {
  if (!selected.value.length || busy.value || deleting.value) return
  if (!window.confirm(`永久删除所选 ${selected.value.length} 场记录？问答、逐轮分析、记忆证据和复盘将一起删除，不可恢复。已确认计划保留。`)) return
  deleting.value = true; error.value = ''
  try { await interviewApi.remove([...selected.value]); await load() }
  catch (cause) { error.value = cause instanceof Error ? cause.message : '删除失败，选择保留。' }
  finally { deleting.value = false }
}
onMounted(() => load())
</script>

<template>
  <main class="content-page history-page">
    <header class="page-heading"><div><p class="eyebrow">LOOK BACK, MOVE FORWARD</p><h1>历史复盘</h1><p class="heading-intro">回看真实回答与依据，继续尚未完成的练习。</p></div><RouterLink class="button button-primary" to="/">开始新面试 →</RouterLink></header>
    <section class="history-panel">
      <div class="history-toolbar"><input v-model="search" class="input-control" type="search" aria-label="搜索本页场次" placeholder="搜索本页面试名称" :disabled="deleting" /><select v-model="status" class="input-control" aria-label="筛选本页状态" :disabled="deleting"><option value="">本页全部状态</option><option value="active">进行中</option><option value="paused">已暂停</option><option value="completed">已结束</option></select><button class="button button-outline" :disabled="busy || deleting" @click="load()">刷新</button><button class="button button-outline danger-action" :disabled="!selected.length || busy || deleting" @click="remove">{{ deleting ? '删除中…' : `删除所选${selected.length ? `（${selected.length}）` : ''}` }}</button></div>
      <p v-if="error" class="inline-error" role="alert">{{ error }}</p>
      <p v-if="busy" class="notice" role="status"><span class="spinner"></span> 正在读取场次</p>
      <table class="history-table" :inert="deleting || undefined"><thead><tr><th><input type="checkbox" aria-label="全选本页可删除场次" :disabled="busy || !selectable.length" :checked="allSelected" @change="selected = allSelected ? [] : selectable.map(item => item.id)" /></th><th>面试</th><th>时间</th><th>用时 / 回答</th><th>状态</th><th>操作</th></tr></thead><tbody><tr v-for="item in visible" :key="item.id"><td><input v-model="selected" type="checkbox" :value="item.id" :disabled="busy || item.status === 'active'" :aria-label="`选择 ${item.direction || '模拟面试'}`" /></td><td><RouterLink :to="`/history/${item.id}`"><strong>{{ item.direction || '模拟面试' }}</strong></RouterLink><small>{{ item.mode === 'model' ? '模型面试' : '规则练习' }} · {{ item.objective_done }} / {{ item.objective_total }} 个目标已推进</small></td><td>{{ date(item.created_at) }}</td><td>{{ Math.floor(item.elapsed_sec / 60) }} 分钟 · {{ item.answer_count }} 个回答</td><td><span class="status-chip" :class="item.status === 'completed' ? 'chip-muted' : 'chip-green'">{{ label(item.status) }}</span></td><td><RouterLink v-if="item.status === 'completed'" class="text-action" :to="`/history/${item.id}`">查看复盘 →</RouterLink><template v-else><RouterLink class="text-action" :to="`/voice-interviews/${item.id}`">语音继续</RouterLink><RouterLink class="text-action" :to="`/interviews/${item.id}`">文字继续</RouterLink></template></td></tr></tbody></table>
      <div v-if="!busy && !error && !visible.length" class="empty-state"><h2>{{ sessions.length ? '本页没有匹配的场次。' : '还没有面试记录。' }}</h2><p>{{ sessions.length ? '清除搜索或切换状态，再查看其他分页。' : '从训练首页开始一场面试，保存的问答会出现在这里。' }}</p></div>
      <footer class="list-pagination"><button class="button button-outline button-small" :disabled="busy || deleting || !offset" @click="load(offset - limit)">← 上一页</button><span>第 {{ Math.floor(offset / limit) + 1 }} / {{ Math.max(1, Math.ceil(total / limit)) }} 页 · 共 {{ total }} 场</span><button class="button button-outline button-small" :disabled="busy || deleting || offset + limit >= total" @click="load(offset + limit)">下一页 →</button></footer>
      <p class="quiet-copy">场次可通过文字或语音继续；当前接口未记录独立的输入方式，不按方式推断或筛选历史。</p>
    </section>
  </main>
</template>
