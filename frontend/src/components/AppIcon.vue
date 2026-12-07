<script setup lang="ts">
defineProps<{ name: string }>()
const paths: Record<string, string> = {
  home: 'M3 10l9-7 9 7v10H4V10m5 10v-7h6v7',
  book: 'M12 5v16M3 4h5l4 2 4-2h5v15h-5l-4 2-4-2H3z',
  file: 'M6 3h9l4 4v14H6zM14 3v6h5M9 13h7m-7 4h7',
  history: 'M3 11a9 9 0 119 10M3 4v7h7m2-5v6l4 2',
  mic: 'M9 5a3 3 0 016 0v7a3 3 0 01-6 0zm-3 6v1a6 6 0 0012 0v-1m-6 7v4m-4 0h8',
  text: 'M4 4h16v13H9l-5 4zm4 5h8m-8 4h5',
  arrow: 'M5 12h14m-6-6 6 6-6 6',
  back: 'M19 12H5m6-6-6 6 6 6',
  close: 'M6 6l12 12M18 6L6 18',
  play: 'M8 4l13 8-13 8z',
  check: 'M5 12l4 4L20 5',
}
</script>

<template><svg class="app-icon" viewBox="0 0 24 24" aria-hidden="true"><path :d="paths[name] || paths.file" /></svg></template>
