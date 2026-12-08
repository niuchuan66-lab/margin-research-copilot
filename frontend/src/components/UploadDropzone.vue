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
      class="sr-only"
      type="file"
      multiple
      accept="application/pdf"
      :disabled="busy"
      @change="pick"
    />
    <span class="drop-title">{{ busy ? '正在导入…' : '把 PDF 放到这里' }}</span>
    <span class="drop-note">支持批量 PDF（每批最多 20 篇），解析后可检索、问答与建图谱</span>
  </label>
</template>

<style scoped>
.dropzone {
  display: grid;
  place-items: center;
  gap: 4px;
  min-height: 150px;
  border: 1px dashed var(--rule);
  border-radius: var(--radius);
  background: var(--surface);
  cursor: pointer;
  transition: border-color 160ms ease, background 160ms ease;
}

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
