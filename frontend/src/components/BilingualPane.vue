<script setup lang="ts">
import { computed, nextTick, onBeforeUnmount, onMounted, ref, watch } from 'vue'

import type { PageLayout } from '@/lib/pdfAlignment'
import { containsFraction, localFraction, readingLine, targetScroll, positionAt, useScrollLink, type ReadingPosition } from '@/lib/reading'
import type { Block, TranslatedBlock } from '@/types'
import StructuredBlock from './StructuredBlock.vue'
import { API_BASE } from '@/api/client'

interface TranslateResult {
  translation: string | null
  status: string
}

interface GroupBlock {
  id: string
  combined?: boolean
  hasTranslation?: boolean
  from?: number
  to?: number
  text: string
  translation: string | null
  status: string
  kind: string
  latex?: string | null
  cells?: string[][] | null
  extractionMethod?: string | null
}

interface Group {
  page: number
  blocks: GroupBlock[]
}

interface CitationPart {
  type: 'text' | 'ref'
  value: string
  index: number | string | null
}

interface HoverState {
  key: string
  x: number
  y: number
  text: string
  result: TranslateResult | null
  loading: boolean
}

const props = defineProps<{
  paperId: string
  layout: PageLayout
  linked: boolean
  position: ReadingPosition | null
  referenceLabels?: string[]
  page: number
  blocks: Block[]
  translations: TranslatedBlock[]
  translating: boolean
  translateText: (text: string) => Promise<TranslateResult>
}>()

const emit = defineEmits<{
  'translate-page': []
  position: [ReadingPosition]
  'jump-reference': [index: number | string, page: number, blockId: string]
}>()

function hashText(text: string): string {
  let hash = 5381
  for (let i = 0; i < text.length; i += 1) {
    hash = ((hash << 5) + hash + text.charCodeAt(i)) | 0
  }
  return `h${(hash >>> 0).toString(36)}${text.length}`
}

const hoverCache = new Map<string, TranslateResult>()

const translatedByPage = computed(() => {
  const map = new Map<number, TranslatedBlock[]>()
  for (const item of props.translations) {
    if (item.page == null) {
      continue
    }
    const list = map.get(item.page) ?? []
    list.push(item)
    map.set(item.page, list)
  }
  return map
})

const groups = computed<Group[]>(() => {
  const result: Group[] = []
  const kindById = new Map(props.blocks.map((block) => [block.id, block.kind]))
  const structureById = new Map(props.blocks.map((block) => [block.id, block]))
  for (const [pageNumber, items] of translatedByPage.value) {
    result.push({
      page: pageNumber,
      blocks: items.map((item) => ({
        id: item.block_id,
        text: item.source,
        translation: item.translation,
        status: item.status,
        kind: kindById.get(item.block_id) ?? '',
        latex: structureById.get(item.block_id)?.latex,
        cells: structureById.get(item.block_id)?.cells,
        extractionMethod: structureById.get(item.block_id)?.extraction_method,
      })),
    })
  }
  if (props.blocks.length) {
    const current = result.find((group) => group.page === props.page)
    if (!current) {
      result.push({
        page: props.page,
        blocks: props.blocks.map((block) => ({
          id: block.id,
          text: block.text,
          translation: null,
          status: '',
          kind: block.kind,
          latex: block.latex,
          cells: block.cells,
          extractionMethod: block.extraction_method,
        })),
      })
    } else {
      const known = new Set(current.blocks.map((block) => block.id))
      for (const block of props.blocks) {
        if (!known.has(block.id)) {
          current.blocks.push({
            id: block.id,
            text: block.text,
            translation: null,
            status: '',
            kind: block.kind,
            latex: block.latex,
            cells: block.cells,
            extractionMethod: block.extraction_method,
          })
        }
      }
    }
  }
  const order = new Map(props.blocks.map((block, i) => [block.id, i]))
  result.find(group => group.page === props.page)?.blocks.sort(
    (a, b) => (order.get(a.id) ?? Infinity) - (order.get(b.id) ?? Infinity),
  )
  const current = result.find(group => group.page === props.page)
  if (current) {
    current.blocks = current.blocks.flatMap<GroupBlock>(block => {
      const parts = props.layout.get(block.id)
      if (!parts?.length) return [block]
      if (parts.length === 1) return [{ ...block, text: parts[0].text }]
      const rows: GroupBlock[] = parts.map(({ text, from, to }) => ({
        ...block, text, from, to, translation: null, hasTranslation: !!block.translation,
      }))
      // A stored translation can cover multiple visual paragraphs.
      if (block.translation) rows.push({ ...block, combined: true })
      return rows
    })
  }
  result.sort((a, b) => a.page - b.page)
  return result
})

const translatedPages = computed(() => translatedByPage.value.size)

const KIND_LABELS: Record<string, string> = {
  table: '表格',
  formula: '公式',
  figure_caption: '图注',
}

function kindLabel(kind: string): string {
  return KIND_LABELS[kind] ?? ''
}

function citationParts(text: string): CitationPart[] {
  const parts: CitationPart[] = []
  const pattern = /\[(\d+|(?=[A-Za-z0-9+._-]*\d)[A-Za-z][A-Za-z0-9+._-]{1,24})\]/g
  let last = 0
  let match: RegExpExecArray | null
  while ((match = pattern.exec(text)) !== null) {
    if (match.index > last) {
      parts.push({ type: 'text', value: text.slice(last, match.index), index: null })
    }
    const known = !props.referenceLabels || props.referenceLabels.includes(match[1] ?? '')
    const label = match[1] ?? ''
    parts.push({ type: known ? 'ref' : 'text', value: match[0], index: known ? (/^\d+$/.test(label) ? Number(label) : label) : null })
    last = match.index + match[0].length
  }
  if (last < text.length) {
    parts.push({ type: 'text', value: text.slice(last), index: null })
  }
  return parts.length ? parts : [{ type: 'text', value: text, index: null }]
}

// ---------- 页级 / 块级同步滚动 ----------

const listRef = ref<HTMLDivElement | null>(null)
function selectPassage(event: MouseEvent | KeyboardEvent, block: GroupBlock, page: number) {
  if (!props.linked || (event.target as Element).closest('button, a')) return
  if (event instanceof MouseEvent && window.getSelection()?.toString().trim()) return
  const rect = (event.currentTarget as HTMLElement).getBoundingClientRect()
  const from = block.from ?? 0
  const to = block.to ?? 1
  const ratio = event instanceof MouseEvent ? Math.max(0, Math.min(.999, (event.clientY - rect.top) / rect.height)) : 0.5
  // Focus and click can queue a scroll from before this explicit selection.
  if (listRef.value) scrollLink.move(listRef.value, listRef.value.scrollTop)
  emit('position', { id: block.id, page, fraction: from + (to - from) * ratio,
    source: 'text', combined: block.combined })
}

watch(() => props.linked, () => scrollLink.cancel(), { flush: 'sync' })
watch(() => props.position, pos => {
  if (pos?.source === 'navigation') scrollLink.cancel()
}, { flush: 'sync' })
const scrollLink = useScrollLink(() => {
  const el = listRef.value
  if (!el || !props.linked) return
  const y = el.getBoundingClientRect().top + readingLine(el) - el.scrollTop
  const spans = Array.from(el.querySelectorAll<HTMLElement>('[data-block]'), (item) => {
    const bounds = item.getBoundingClientRect()
    return { id: item.dataset.block!, page: Number(item.dataset.number),
      from: Number(item.dataset.from ?? 0), to: Number(item.dataset.to ?? 1),
      combined: item.hasAttribute('data-combined'),
      top: bounds.top, height: bounds.height }
  })
  const pos = positionAt(spans, y, 'text')
  if (pos) emit('position', pos)
})

function follow() {
  const el = listRef.value
  const pos = props.position
  if (!el || pos?.source === 'text' || (!props.linked && pos?.source !== 'navigation')) return
  const item = pos
    ? Array.from(el.querySelectorAll<HTMLElement>('[data-block="' + CSS.escape(pos.id) + '"]'))
        .find(b => containsFraction({ from: Number(b.dataset.from ?? 0), to: Number(b.dataset.to ?? 1) }, pos.fraction))
    : el.querySelector<HTMLElement>('[data-page="' + props.page + '"]')
  if (!item) {
    // The destination page may still be loading. Ignore pending scroll events
    // from the source link until its block is replaced.
    scrollLink.move(el, el.scrollTop)
    return
  }
  const bounds = item.getBoundingClientRect()
  const top = el.scrollTop + bounds.top - el.getBoundingClientRect().top
  const fraction = pos ? localFraction({
    from: Number(item.dataset.from ?? 0), to: Number(item.dataset.to ?? 1),
  }, pos.fraction) : 0
  scrollLink.move(el, pos ? targetScroll(el, top + fraction * bounds.height,
    pos.source === 'navigation') : top - 10)
}

watch(groups, follow, { flush: 'post' })
watch(() => props.position, pos => { if (pos) follow() }, { flush: 'post' })
onMounted(() => { void nextTick(follow) })
onBeforeUnmount(() => { cancelHover(); keepHover() })

// ---------- 悬停翻译（500ms + 缓存） ----------

const hover = ref<HoverState | null>(null)
let hoverTimer: number | null = null
let closeTimer: number | null = null

function startHover(event: MouseEvent, block: GroupBlock): void {
  if (block.translation || block.hasTranslation) {
    return
  }
  hoverTimer = window.setTimeout(() => {
    void requestHover(hashText(block.text), block.text, event.clientX, event.clientY)
  }, 500)
}

function cancelHover(): void {
  if (hoverTimer !== null) {
    window.clearTimeout(hoverTimer)
    hoverTimer = null
  }
  scheduleClose()
}

function scheduleClose(): void {
  if (closeTimer !== null) {
    window.clearTimeout(closeTimer)
  }
  closeTimer = window.setTimeout(() => {
    hover.value = null
  }, 250)
}

function keepHover(): void {
  if (closeTimer !== null) {
    window.clearTimeout(closeTimer)
    closeTimer = null
  }
}

async function requestHover(
  key: string,
  text: string,
  x: number,
  y: number,
): Promise<void> {
  const cached = hoverCache.get(key)
  if (cached) {
    hover.value = { key, x, y, text, result: cached, loading: false }
    return
  }
  hover.value = { key, x, y, text, result: null, loading: true }
  try {
    const result = await props.translateText(text)
    if (hoverCache.size >= 80) hoverCache.delete(hoverCache.keys().next().value!)
    hoverCache.set(key, result)
    if (hover.value?.key === key) {
      hover.value = { key, x, y, text, result, loading: false }
    }
  } catch {
    if (hover.value?.key === key) {
      hover.value = {
        key,
        x,
        y,
        text,
        result: { translation: null, status: 'error' },
        loading: false,
      }
    }
  }
}

function retryHover(): void {
  const current = hover.value
  if (!current) {
    return
  }
  hoverCache.delete(current.key)
  void requestHover(current.key, current.text, current.x, current.y)
}

// ---------- 局部翻译（选中 / 粘贴文本） ----------

const selectionText = ref('')
const selectionTranslation = ref('')
const selectionStatus = ref('')
const translatingSelection = ref(false)

function captureSelection(): void {
  const selected = window.getSelection()?.toString().trim() ?? ''
  if (selected.length >= 2 && selected.length <= 1200) {
    selectionText.value = selected
  }
}

async function translateSelection(): Promise<void> {
  const text = selectionText.value.trim()
  if (!text || translatingSelection.value) {
    return
  }
  translatingSelection.value = true
  selectionStatus.value = ''
  selectionTranslation.value = ''
  try {
    const result = await props.translateText(text)
    selectionTranslation.value = result.translation ?? ''
    selectionStatus.value = result.status
  } catch (error) {
    selectionStatus.value = error instanceof Error ? error.message : String(error)
  } finally {
    translatingSelection.value = false
  }
}
</script>

<template>
  <div class="panel bilingual-pane">
    <div class="panel-head">
      <span class="panel-title">双语对照</span>
      <span class="mono faint">最近译文 {{ translatedPages }} 页</span>
    </div>
    <div class="bilingual-body">
      <details class="selection-box">
        <summary class="selection-summary">局部翻译（选中或粘贴文本）</summary>
        <div class="stack">
          <div class="row">
            <input aria-label="局部翻译原文" v-model="selectionText" class="input" placeholder="粘贴一段原文" />
            <button
              class="btn btn-small"
              type="button"
              :disabled="translatingSelection || !selectionText.trim()"
              @click="translateSelection"
            >
              {{ translatingSelection ? '翻译中…' : '翻译' }}
            </button>
          </div>
          <p v-if="selectionTranslation" class="bilingual-target">
            {{ selectionTranslation }}
          </p>
          <p v-else-if="selectionStatus" class="faint">
            {{
              selectionStatus === 'not_configured'
                ? '当前未配置 LLM，无法翻译。'
                : selectionStatus
            }}
          </p>
        </div>
      </details>
      <div ref="listRef" class="bilingual-list" tabindex="0" role="region" aria-label="双语对照段落" @mouseup="captureSelection" @scroll.passive="scrollLink.scroll">
        <section
          v-for="group in groups"
          :key="group.page"
          class="bilingual-group"
          :data-page="group.page"
        >
          <h4 class="group-title">p.{{ group.page }}</h4>
          <div
            v-for="block in group.blocks"
            :key="block.id + '-' + (block.combined ? 'translation' : block.from ?? 0)"
            :data-combined="block.combined || undefined"
            :data-from="block.from" :data-to="block.to"
            :tabindex="linked ? 0 : undefined"
            @click="selectPassage($event, block, group.page)"
            @keydown.enter.self.prevent="selectPassage($event, block, group.page)"
            :data-block="block.id" :data-number="group.page"
            :data-active="(linked || position?.source === 'navigation') && position?.page === group.page &&
              position.id === block.id && Boolean(position.combined) === Boolean(block.combined) && containsFraction(block, position.fraction) || undefined"
            :class="['bilingual-block', block.kind ? `kind-${block.kind}` : '']"
          >
            <span v-if="kindLabel(block.kind)" class="kind-tag">{{ kindLabel(block.kind) }}</span>
            <small v-if="block.combined" class="muted">以上各段合并译文</small>
            <p v-else
              class="bilingual-source"
              @mouseenter="startHover($event, block)"
              @mouseleave="cancelHover"
            >
              <template v-for="(part, partIndex) in citationParts(block.text)" :key="partIndex">
                <button
                  v-if="part.type === 'ref' && part.index !== null"
                  class="cite-ref"
                  type="button"
                  @click="emit('jump-reference', part.index, group.page, block.id)"
                >
                  {{ part.value }}
                </button>
                <span v-else>{{ part.value }}</span>
              </template>
            </p>
            <StructuredBlock :latex="block.latex" :cells="block.cells" />
            <img v-if="block.kind === 'figure_caption' && block.extractionMethod === 'page-image'"
              :src="`${API_BASE}/reader/${paperId}/blocks/${block.id}/image`"
              :alt="block.text" loading="lazy" style="max-width:100%;height:auto" />
            <p v-if="block.translation" class="bilingual-target">{{ block.translation }}</p>
            <p v-else-if="block.status === 'error'" class="bilingual-failed">
              <span class="mono">翻译失败</span>
              <button class="btn btn-ghost btn-small" type="button" @click="emit('translate-page')">
                重试
              </button>
            </p>
            <p v-else-if="block.status === 'not_configured'" class="faint mono">
              未配置 LLM
            </p>
          </div>
        </section>
        <p v-if="!groups.length" class="faint bilingual-empty">本页没有可显示的文本块</p>
      </div>
      <div class="bilingual-foot">
        <button
          class="btn btn-small"
          type="button"
          :disabled="translating || !blocks.length"
          @click="emit('translate-page')"
        >
          {{ translating ? '翻译中…' : `翻译第 ${page} 页` }}
        </button>
      </div>
    </div>

    <div
      v-if="hover"
      class="hover-popover"
      :style="{ left: `${hover.x + 14}px`, top: `${hover.y + 14}px` }"
      @mouseenter="keepHover"
      @mouseleave="scheduleClose"
    >
      <p v-if="hover.loading" class="faint mono">翻译中…</p>
      <template v-else-if="hover.result">
        <p v-if="hover.result.translation" class="hover-text">
          {{ hover.result.translation }}
        </p>
        <p v-else class="hover-failed">
          {{
            hover.result.status === 'not_configured'
              ? '当前未配置 LLM，无法翻译。'
              : '翻译失败。'
          }}
          <button class="btn btn-ghost btn-small" type="button" @click="retryHover">
            重试
          </button>
        </p>
      </template>
    </div>
  </div>
</template>

<style scoped>
.bilingual-pane {
  display: flex;
  flex-direction: column;
  max-height: 80vh;
  overflow: hidden;
}

.bilingual-body {
  display: flex;
  flex-direction: column;
  flex: 1;
  min-height: 0;
}

.selection-box {
  padding: 8px 12px;
  border-bottom: 1px solid var(--rule-soft);
  font-size: 12px;
}

.selection-summary {
  color: var(--ink-3);
  cursor: pointer;
}

.bilingual-list {
  flex: 1;
  min-height: 120px;
  padding: 10px 12px;
  overflow: auto;
  overflow-anchor: none;
}

.bilingual-group + .bilingual-group {
  margin-top: 16px;
}

.group-title {
  margin: 0 0 6px;
  color: var(--ink-3);
  font-family: var(--font-mono);
  font-size: 11px;
  font-weight: 500;
}

.bilingual-block {
  padding: 6px 8px;
  border-bottom: 1px solid var(--rule-soft);
}

.bilingual-block[tabindex]:hover { background: var(--paper-2); cursor: pointer; }
.bilingual-block[tabindex]:focus-visible { outline-offset: -2px; }
.bilingual-block[data-active], .bilingual-block[data-active]:hover {
  background: #f5ecd5;
  box-shadow: inset 3px 0 var(--highlight);
  padding-inline: 8px;
}

.bilingual-block:last-child {
  border-bottom: none;
}

.kind-table {
  padding-left: 8px;
  border-left: 2px solid var(--series-2);
  background: rgba(235, 104, 52, 0.06);
}

.kind-formula {
  padding-left: 8px;
  border-left: 2px solid var(--series-3);
  background: rgba(98, 80, 214, 0.05);
}

.kind-figure_caption {
  padding-left: 8px;
  border-left: 2px solid var(--petrol);
  background: rgba(47, 93, 98, 0.05);
}

.kind-table .bilingual-source,
.kind-formula .bilingual-source {
  font-family: var(--font-mono);
  font-size: 11px;
}

.kind-table .bilingual-source {
  white-space: pre-line;
}

.kind-tag {
  display: inline-block;
  margin-bottom: 4px;
  padding: 1px 6px;
  border: 1px solid var(--rule-soft);
  border-radius: 999px;
  color: var(--ink-3);
  font-family: var(--font-mono);
  font-size: 10px;
  letter-spacing: 0.04em;
}

.bilingual-source {
  margin: 0;
  color: var(--ink-2);
  font-family: var(--font-serif);
  font-size: 12px;
  line-height: 1.6;
}

.bilingual-target {
  margin: 5px 0 0;
  color: var(--ink);
  font-size: 13px;
  line-height: 1.7;
}

.bilingual-failed {
  display: flex;
  align-items: center;
  gap: 10px;
  margin: 5px 0 0;
  color: var(--oxblood);
  font-size: 12px;
}

.bilingual-empty {
  padding: 12px;
  font-size: 12px;
}

.bilingual-foot {
  display: flex;
  justify-content: flex-end;
  padding: 10px 12px;
  border-top: 1px solid var(--rule-soft);
}

.cite-ref {
  padding: 0 3px;
  border: none;
  background: transparent;
  color: var(--petrol);
  font-family: var(--font-mono);
  font-size: 11px;
  cursor: pointer;
  vertical-align: baseline;
}

.cite-ref:hover {
  color: var(--oxblood);
  text-decoration: underline;
}

.hover-popover {
  position: fixed;
  z-index: 40;
  max-width: 340px;
  padding: 10px 12px;
  border: 1px solid var(--rule-soft);
  border-radius: 8px;
  background: var(--paper);
  box-shadow: 0 6px 20px rgba(29, 36, 32, 0.14);
  font-size: 13px;
}

.hover-text {
  margin: 0;
  line-height: 1.7;
}

.hover-failed {
  display: flex;
  align-items: center;
  gap: 10px;
  margin: 0;
  color: var(--oxblood);
  font-size: 12px;
}
</style>
