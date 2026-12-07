<script setup lang="ts">
import { ref, watch } from 'vue'

const props = defineProps<{ documentId: string; title?: string }>()
const url = ref('')
const error = ref('')
const loading = ref(false)
const retry = ref(0)
watch(() => [props.documentId, retry.value] as const, async ([id], _, cleanup) => {
  const controller = new AbortController()
  let current = true
  let objectUrl = ''
  cleanup(() => { current = false; controller.abort(); if (objectUrl) URL.revokeObjectURL(objectUrl) })
  url.value = ''; error.value = ''; loading.value = true
  try {
    const response = await fetch(`/materials/documents/${encodeURIComponent(id)}/file`, {
      headers: { Accept: 'application/pdf' }, signal: controller.signal,
    })
    if (!response.ok) throw new Error(`PDF 读取失败（${response.status}）。可下载原件后查看。`)
    const blob = await response.blob()
    if (!current) return
    objectUrl = URL.createObjectURL(new Blob([blob], { type: 'application/pdf' }))
    url.value = objectUrl
  } catch (cause) { if (current) error.value = cause instanceof Error ? cause.message : 'PDF 预览不可用。' }
  finally { if (current) loading.value = false }
}, { immediate: true })
</script>

<template>
  <div class="pdf-preview">
    <p v-if="loading" class="notice" role="status"><span class="spinner"></span> 正在读取 PDF 原件</p>
    <p v-else-if="error" class="inline-error" role="alert">{{ error }} <button class="text-action" @click="retry++">重新读取</button></p>
    <iframe v-else-if="url" :src="`${url}#toolbar=0`" :title="title || '原始 PDF 预览'"></iframe>
  </div>
</template>

<style scoped>
.pdf-preview { min-height: 160px; }
iframe { display: block; width: 100%; height: var(--pdf-preview-height, 65vh); min-height: 480px; border: 1px solid var(--line); border-radius: 7px; background: var(--surface-rail); }
</style>
