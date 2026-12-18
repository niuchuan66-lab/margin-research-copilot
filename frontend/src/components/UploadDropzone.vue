<script setup lang="ts">
import { ref } from 'vue'

const props = defineProps<{ busy?: boolean }>()
const emit = defineEmits<{ files: [File[]] }>()
const dragging = ref(false)

function pick(event: Event): void {
  const input = event.target as HTMLInputElement
  const files = Array.from(input.files ?? [])
  if (files.length && !props.busy) emit('files', files)
  input.value = ''
}

function drop(event: DragEvent): void {
  dragging.value = false
  const files = Array.from(event.dataTransfer?.files ?? [])
  if (files.length && !props.busy) emit('files', files)
}
</script>

<template>
  <label
    class="dropzone"
    :class="{ dragging, busy }"
    @dragover.prevent="dragging = true"
    @dragleave.prevent="dragging = false"
    @drop.prevent="drop"
  >
    <input
      id="pdf-upload"
      aria-label="上传 PDF 文件，支持多选"
      class="sr-only"
      type="file"
      multiple
      accept=".pdf,application/pdf"
      :disabled="busy"
      @change="pick"
    />
    <svg width="25" height="25" stroke="currentColor" stroke-width="1.6" fill="none" viewBox="0 0 24 24" aria-hidden="true">
      <path d="M12 16V3m-5 5 5-5 5 5M3 14v5q0 2 2 2h14q2 0 2-2v-5" stroke-linecap="round" stroke-linejoin="round"/>
    </svg>
    <span class="drop-title">{{ busy ? '正在导入…' : '点击选择或拖放 PDF' }}</span>
    <span class="drop-note">每批最多 20 篇，解析后可检索、问答与构建图谱</span>
  </label>
</template>

<style scoped>
.dropzone {
  display: grid;
  place-items: center;
  align-content: center;
  padding: 16px;
  color: var(--petrol);
  text-align: center;
  gap: 4px;
  min-height: 132px;
  border: 1px dashed #85a5a0;
  border-radius: var(--radius);
  background: var(--surface);
  cursor: pointer;
  transition: border-color 160ms ease, background 160ms ease;
}

.dropzone:focus-within { outline: 3px solid var(--petrol); outline-offset: 3px; }
.dropzone:hover,
.dropzone.dragging {
  border-color: var(--oxblood);
  background: var(--paper-2);
}

.dropzone.busy {
  cursor: progress;
  opacity: 0.7;
}

.drop-title {
  font-family: var(--font-serif);
  font-size: 20px;
}

.drop-note {
  color: var(--ink-3);
  font-size: 12px;
}
</style>
