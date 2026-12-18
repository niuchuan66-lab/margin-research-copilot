<script setup lang="ts">
import PaperScope from '@/components/PaperScope.vue'
import { usePapersStore } from '@/stores/papers'

const papers = usePapersStore()
</script>

<template>
  <details class="panel scope-details" :open="!!papers.error">
    <summary>文献范围 · {{ papers.selectedIds.length }}/{{ papers.readyPapers.length }} 篇
      <span class="muted">更改后同步用于问答、图谱和大纲</span>
    </summary>
    <PaperScope />
  </details>
</template>
<style scoped>
.scope-details { margin-bottom: 14px; }
summary { padding: 12px 14px; font-size: 14px; cursor: pointer; }
summary span { font-size: 12px; margin-left: 8px; }
:deep(.picker-list) { display: grid; grid-template-columns: repeat(auto-fit, minmax(min(260px, 100%), 1fr)); }
</style>
