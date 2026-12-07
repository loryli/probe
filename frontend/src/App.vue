<script setup lang="ts">
import { computed } from 'vue'
import { useRoute } from 'vue-router'
import AppIcon from './components/AppIcon.vue'

const route = useRoute()
const focus = computed(() => Boolean(route.meta.focus))
const sections = [
  { to: '/', label: '面试训练', icon: 'home', key: 'training' },
  { to: '/questions', label: '题库复习', icon: 'book', key: 'questions' },
  { to: '/materials', label: '个人资料', icon: 'file', key: 'materials' },
  { to: '/history', label: '历史复盘', icon: 'history', key: 'history' },
]
const section = computed(() => sections.find(item => item.key === route.meta.section) ?? sections[0])
</script>

<template>
  <div class="studio-shell" :class="{ 'studio-focus': focus }">
    <aside v-if="!focus" class="app-sidebar">
      <RouterLink class="brand" to="/"><span class="brand-mark">练</span><span>练习场</span></RouterLink>
      <p class="sidebar-caption">个人训练工作台</p>
      <nav class="app-nav" aria-label="主导航">
        <RouterLink v-for="item in sections" :key="item.to" :to="item.to" :class="{ active: section?.key === item.key }" :aria-current="section?.key === item.key ? 'page' : undefined"><AppIcon :name="item.icon" />{{ item.label }}</RouterLink>
      </nav>
      <div class="sidebar-foot"><span class="workspace-avatar">L</span><div>个人工作区<small>准备 · 面试 · 复盘</small></div></div>
    </aside>
    <div class="app-workspace">
      <header v-if="!focus" class="app-topbar"><div><span>工作台</span><span class="breadcrumb-divider">/</span><span>{{ route.meta.title || section?.label }}</span></div><RouterLink class="text-action" to="/planner">已有计划 <AppIcon name="arrow" /></RouterLink></header>
      <RouterView :key="String(route.meta.workspaceKey ?? 'default')" />
    </div>
  </div>
</template>
