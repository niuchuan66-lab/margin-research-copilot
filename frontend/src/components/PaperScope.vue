<script setup lang="ts">
import { computed, ref } from 'vue'
import { matchesPaper } from '@/lib/scope'
import { usePapersStore } from '@/stores/papers'

const papers = usePapersStore()
const query = ref('')
const filtered = computed(() => papers.readyPapers.filter(p => matchesPaper(p, query.value)))
const selected = computed(() => new Set(papers.selectedIds))
function toggle(id: string) {
  const next = new Set(selected.value)
  if (next.has(id)) next.delete(id)
  else next.add(id)
  papers.scope = [...next]
}
</script>

<template>
  <section class="scope" aria-label="选取论文">
    <div class="scope-controls stack">
      <input class="input" v-model="query" type="search" aria-label="搜索可读论文" placeholder="标题、文件名或版本号" />
      <div class="row">
        <button type="button" class="btn btn-small btn-ghost" @click="papers.scope = null">全部</button>
        <button type="button" class="btn btn-small btn-ghost" :disabled="!filtered.length"
          @click="papers.scope = filtered.map(p => p.id)">仅选匹配项</button>
        <button type="button" class="btn btn-small btn-ghost" @click="papers.scope = []">清空</button>
      </div>
      <p class="faint" role="status">匹配 {{ filtered.length }} 篇 · 已选 {{ selected.size }} 篇</p>
    </div>
    <div v-if="papers.error" class="scope-info" role="alert">
      {{ papers.error }} <button type="button" class="btn btn-small" @click="papers.fetchPapers()">重新加载</button>
    </div>
    <div class="picker-list">
      <button v-for="p in filtered" :key="p.id" type="button" class="picker-item"
        :class="{ selected: selected.has(p.id) }" :aria-pressed="selected.has(p.id)"
        :title="(p.title ?? '') + ' · ' + p.filename" @click="toggle(p.id)">
        <span aria-hidden="true" class="tick">{{ selected.has(p.id) ? '✓' : '' }}</span>
        <span class="paper-label">
          <strong>{{ p.title || p.filename }}</strong>
          <small>{{ p.filename }} · {{ p.pages }} 页</small>
        </span>
      </button>
      <p v-if="!filtered.length && !papers.error" class="scope-info">
        {{ papers.loading ? '正在加载…' : papers.readyPapers.length ? '未匹配到论文，请换个关键词。' : '暂无可读论文，请先导入 PDF。' }}
      </p>
    </div>
  </section>
</template>

<style scoped>
.scope { font-size: 13px; min-width: 0; }
.scope-controls, .scope-info { padding: 10px; gap: 8px; }
.scope-controls .row { gap: 5px; flex-wrap: wrap; }
.scope-controls button { padding-inline: 8px; }
.picker-list { max-height: min(49vh, 480px); overflow: auto; overscroll-behavior: contain; }
.picker-item {
  display: grid; grid-template-columns: 16px minmax(0, 1fr); gap: 8px;
  width: 100%; padding: 10px; border: none; border-top: 1px solid var(--rule-soft);
  text-align: left; background: transparent;
}
.picker-item.selected { background: #eef5f2; }
.picker-item:hover { background: var(--paper-2); }
.picker-item:focus-visible { outline-offset: -3px; }
.tick { width: 16px; height: 16px; line-height: 14px; border: 1px solid var(--ink-3); text-align: center; margin-top: 2px; border-radius: 3px; }
.selected .tick { background: var(--petrol); color: white; border-color: var(--petrol); }
.paper-label { min-width: 0; }
.paper-label strong { display: -webkit-box; -webkit-line-clamp: 2; -webkit-box-orient: vertical; overflow: hidden; overflow-wrap: anywhere; }
.paper-label small { display: block; font-size: 12px; color: var(--ink-2); overflow-wrap: anywhere; }
@media (max-width: 900px) { .picker-list { max-height: 25vh; } }
</style>
