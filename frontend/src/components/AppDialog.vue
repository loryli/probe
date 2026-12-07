<script setup lang="ts">
import { nextTick, onBeforeUnmount, ref, watch } from 'vue'

const props = defineProps<{ open: boolean; title: string; wide?: boolean; locked?: boolean }>()
const emit = defineEmits<{ 'update:open': [open: boolean] }>()
const dialog = ref<HTMLDialogElement | null>(null)
const titleId = `dialog-${crypto.randomUUID()}`
let trigger: HTMLElement | null = null
watch(() => props.open, async (open) => {
  await nextTick()
  if (open && !dialog.value?.open) {
    trigger = document.activeElement as HTMLElement | null
    dialog.value?.showModal()
  } else if (!open && dialog.value?.open) dialog.value.close()
}, { immediate: true })
function close() { if (!props.locked) emit('update:open', false) }
function closed() { emit('update:open', false); trigger?.focus() }
onBeforeUnmount(() => dialog.value?.close())
</script>

<template>
  <dialog ref="dialog" class="app-dialog" :class="{ 'dialog-wide': wide }" :aria-labelledby="titleId" @cancel.prevent="close" @close="closed" @click.self="close">
    <header class="dialog-head"><h2 :id="titleId">{{ title }}</h2><button class="icon-button" :disabled="locked" aria-label="关闭弹窗" @click="close">×</button></header>
    <div class="dialog-body"><slot /></div>
    <footer v-if="$slots.footer" class="dialog-foot"><slot name="footer" /></footer>
  </dialog>
</template>
