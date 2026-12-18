<script setup lang="ts">
import { alignPage, type PageLayout } from '@/lib/pdfAlignment'
import { containsFraction, localFraction, readingLine, targetScroll, positionAt, useScrollLink, type ReadingPosition, type Span } from '@/lib/reading'
import type { Block } from '@/types'
import * as pdfjsLib from 'pdfjs-dist'
import type { PDFDocumentProxy, PDFPageProxy } from 'pdfjs-dist'
import type { TextItem } from 'pdfjs-dist/types/src/display/api'
import workerUrl from 'pdfjs-dist/build/pdf.worker.min.mjs?url'
import { onBeforeUnmount, onMounted, ref, watch } from 'vue'

pdfjsLib.GlobalWorkerOptions.workerSrc = workerUrl

interface Highlight {
  bbox: number[]
  space: 'bottom-left' | 'top-left'
}

const props = withDefaults(
  defineProps<{
    url: string
    blocks: Block[]
    linked: boolean
    position: ReadingPosition | null
    page?: number
    zoom?: number
    highlight?: Highlight | null
  }>(),
  { page: 1, zoom: 1, highlight: null },
)

const emit = defineEmits<{ loaded: [number]; layout: [page: number, layout: PageLayout]; position: [ReadingPosition] }>()
const shellRef = ref<HTMLDivElement | null>(null)
const canvasRef = ref<HTMLCanvasElement | null>(null)
const state = ref<'loading' | 'ready' | 'error'>('loading')
const error = ref('')
const highlightStyle = ref<Record<string, string> | null>(null)

let pdf: PDFDocumentProxy | null = null
let renderTask: { cancel: () => void; promise: Promise<unknown> } | null = null
let resizeObserver: ResizeObserver | null = null
let renderToken = 0
let documentToken = 0
let loadingTask: ReturnType<typeof pdfjsLib.getDocument> | null = null
let previousPage: PDFPageProxy | null = null
let textItems: Promise<TextItem[]> | undefined
let pageLayout: PageLayout = new Map()
let alignedBlocks: Block[] | null = null
let pointerX: number | undefined
let resizeFrame = 0
let lastWidth = 0
let highlightContext: { page: number; items: TextItem[]; view: number[]; viewport: {
  convertToViewportRectangle: (rect: number[]) => number[]
} } | null = null

async function load(): Promise<void> {
  const version = ++documentToken
  ++renderToken
  renderTask?.cancel()
  previousPage = null
  textItems = undefined
  alignedBlocks = null
  pdf = null
  highlightStyle.value = null
  state.value = 'loading'
  highlightContext = null
  error.value = ''
  try {
    const old = loadingTask
    loadingTask = null
    await old?.destroy()
    if (version !== documentToken) return
    loadingTask = pdfjsLib.getDocument({ url: props.url, disableStream: true,
      disableAutoFetch: true, rangeChunkSize: 256 * 1024 })
    const doc = await loadingTask.promise
    if (version !== documentToken) return
    pdf = doc
    emit('loaded', pdf.numPages)
    await render()
  } catch (cause) {
    if (version !== documentToken) return
    state.value = 'error'
    error.value = cause instanceof Error ? cause.message : String(cause)
  }
}

function shellWidth(): number {
  const shell = shellRef.value
  const padding = 32
  return shell ? Math.max(shell.clientWidth - padding, 240) : 640
}

async function render(reason: 'page' | 'zoom' | 'resize' = 'page'): Promise<void> {
  if (!pdf || !canvasRef.value) {
    return
  }
  const token = ++renderToken
  renderTask?.cancel()
  if (reason === 'page') {
    scrollLink.cancel()
    pointerX = undefined
    highlightStyle.value = null
    highlightContext = null
  }
  try {
    const pageNumber = Math.min(Math.max(props.page, 1), pdf.numPages)
    const page: PDFPageProxy = await pdf.getPage(pageNumber)
    if (token !== renderToken) {
      return
    }
    const baseViewport = page.getViewport({ scale: 1 })
    const fitScale = shellWidth() / baseViewport.width
    const cssViewport = page.getViewport({ scale: fitScale * props.zoom })
    // Bound the RGBA backing buffer to ~32 MiB, independently of CSS zoom.
    const ratio = Math.min(window.devicePixelRatio || 1, 2,
      Math.sqrt(8_000_000 / (cssViewport.width * cssViewport.height)),
      8192 / Math.max(cssViewport.width, cssViewport.height))
    const deviceViewport = page.getViewport({ scale: fitScale * props.zoom * ratio })

    const canvas = canvasRef.value
    const context = canvas.getContext('2d')
    if (!context) {
      throw new Error('当前浏览器不支持 Canvas 2D')
    }
    canvas.width = Math.floor(deviceViewport.width)
    canvas.height = Math.floor(deviceViewport.height)
    canvas.style.width = `${Math.floor(cssViewport.width)}px`
    canvas.style.height = `${Math.floor(cssViewport.height)}px`

    if (previousPage !== page || !textItems) {
      previousPage?.cleanup()
      previousPage = page
      alignedBlocks = null
      textItems = page.getTextContent()
        .then(content => content.items.filter((item): item is TextItem => 'str' in item))
        .catch(() => [])
    }
    renderTask = page.render({ canvasContext: context, viewport: deviceViewport })
    const [, items] = await Promise.all([renderTask.promise, textItems])
    if (token !== renderToken) {
      return
    }
    highlightContext = { page: pageNumber, items, view: page.view, viewport: cssViewport }
    rebuildSpans()
    if (reason === 'page' && shellRef.value) scrollLink.move(shellRef.value, 0)
    follow(true)
    state.value = 'ready'
    if (reason === 'resize') {
      lastWidth = shellWidth()
    }
  } catch (cause) {
    if (cause instanceof Error && cause.name === 'RenderingCancelledException') {
      return
    }
    if (token !== renderToken) {
      return
    }
    state.value = 'error'
    error.value = cause instanceof Error ? cause.message : String(cause)
  }
}

interface PdfSpan extends Span { left: number; width: number }
let spans: PdfSpan[] = []
function rebuildSpans() {
  const ctx = highlightContext
  spans = []
  if (!ctx || ctx.page !== props.page) return
  if (alignedBlocks !== props.blocks) {
    pageLayout = alignPage(props.blocks, ctx.items)
    alignedBlocks = props.blocks
    emit('layout', ctx.page, pageLayout)
  }
  const seen = new Set<string>()
  const shared = new Set<string>()
  for (const block of props.blocks) {
    if (!block.bbox) continue
    const key = block.bbox.join(',')
    if (seen.has(key)) shared.add(key)
    seen.add(key)
  }
  for (const block of props.blocks) {
    if (block.page !== ctx.page) continue
    const { id, page, bbox, bbox_space } = block
    const parts = pageLayout.get(id)
    if (parts) {
      for (const { bbox, from, to } of parts) {
        const rect = rectangle(ctx.view, ctx.viewport, { bbox, space: 'bottom-left' })
        spans.push({ ...rect, id, page, from, to })
      }
    } else if (bbox?.length === 4 && !shared.has(bbox.join(','))) {
      // OCR, formulas, headings and tables keep their own parser coordinates.
      const rect = rectangle(ctx.view, ctx.viewport, { bbox, space: bbox_space })
      spans.push({ ...rect, id, page })
    }
  }
}

function trackPointer(event: MouseEvent | TouchEvent) {
  const x = 'touches' in event ? event.touches[0]?.clientX : event.clientX
  const canvas = canvasRef.value
  if (canvas && x != null) pointerX = x - canvas.getBoundingClientRect().left
}

function pick(event: MouseEvent) {
  const canvas = canvasRef.value
  if (!canvas || !props.linked || highlightContext?.page !== props.page) return
  trackPointer(event)
  const y = event.clientY - canvas.getBoundingClientRect().top
  const pos = positionAt(spans, y, 'pdf', pointerX, true)
  if (!pos) return
  if (shellRef.value) scrollLink.move(shellRef.value, shellRef.value.scrollTop)
  emit('position', pos)
}

watch(() => props.linked, enabled => {
  scrollLink.cancel()
  pointerX = undefined
  if (!enabled) highlightStyle.value = null
}, { flush: 'sync' })

watch(() => props.position, pos => {
  if (pos?.source === 'navigation') scrollLink.cancel()
}, { flush: 'sync' })
const scrollLink = useScrollLink(() => {
  const el = shellRef.value
  if (!el || !props.linked || highlightContext?.page !== props.page) return
  const y = readingLine(el) - 16
  const center = el.scrollWidth > el.clientWidth + 30 ? el.scrollLeft + el.clientWidth / 2 - 16 : undefined
  const pos = positionAt(spans, y, 'pdf', pointerX ?? center)
  if (pos) emit('position', pos)
})

function follow(force = false) {
  const el = shellRef.value
  const ctx = highlightContext
  if (!el || !ctx || ctx.page !== props.page) return
  const pos = props.position
  if (!props.linked && pos?.source !== 'navigation') {
    highlightStyle.value = null
    return
  }
  const span = spans.find(b => b.id === pos?.id && b.page === pos.page && containsFraction(b, pos.fraction))
  const rect = span ?? (props.highlight?.bbox.length === 4
    ? rectangle(ctx.view, ctx.viewport, props.highlight) : undefined)
  highlightStyle.value = rect ? {
    top: rect.top + 'px', left: rect.left + 'px',
    height: rect.height + 'px', width: rect.width + 'px',
  } : null
  if (!rect || (!force && pos?.source === 'pdf')) return
  if (pos?.source === 'navigation' || pos?.source === 'text') {
    const x = rect.left + 16
    if (x < el.scrollLeft || x + rect.width > el.scrollLeft + el.clientWidth) {
      el.scrollLeft = Math.max(0, x - 32)
    }
  }
  const y = 16 + rect.top + (span && pos ? localFraction(span, pos.fraction) : 0) * rect.height
  scrollLink.move(el, targetScroll(el, y, !pos || pos.source === 'navigation'))
}

function rectangle(
  pageView: number[],
  viewport: { convertToViewportRectangle: (rect: number[]) => number[] },
  highlight: Highlight,
) {
  const [x0, y0, x1, y1] = highlight.bbox
  let pdfY0 = y0
  let pdfY1 = y1
  if (highlight.space === 'top-left') {
    const height = pageView[3] - pageView[1]
    pdfY0 = height - y0
    pdfY1 = height - y1
  }
  const rect = viewport.convertToViewportRectangle([x0, pdfY0, x1, pdfY1])
  const left = Math.min(rect[0], rect[2])
  const top = Math.min(rect[1], rect[3])
  const width = Math.abs(rect[2] - rect[0])
  const height = Math.abs(rect[3] - rect[1])
  return { left, top, width, height }
}

onMounted(() => {
  void load()
  const shell = shellRef.value
  if (shell && typeof ResizeObserver !== 'undefined') {
    lastWidth = shellWidth()
    resizeObserver = new ResizeObserver(() => {
      const width = shellWidth()
      if (state.value === 'ready' && Math.abs(width - lastWidth) >= 2) {
        lastWidth = width
        cancelAnimationFrame(resizeFrame)
        resizeFrame = requestAnimationFrame(() => void render('resize'))
      }
    })
    resizeObserver.observe(shell)
  }
})

onBeforeUnmount(() => {
  renderToken += 1
  renderTask?.cancel()
  resizeObserver?.disconnect()
  ++documentToken
  cancelAnimationFrame(resizeFrame)
  void loadingTask?.destroy()
  pdf = null
  previousPage = null
})

watch(() => props.url, load)
watch(() => props.page, () => void render('page'))
watch(() => props.zoom, () => void render('zoom'))
watch(() => props.blocks, () => { rebuildSpans(); follow() }, { flush: 'post' })
watch(() => [props.highlight, props.position], () => follow(), { flush: 'post' })
</script>

<template>
  <div ref="shellRef" class="pdf-shell" tabindex="0" role="region" :aria-label="`PDF 原文，第 ${page} 页`" @scroll.passive="scrollLink.scroll"
    @wheel.passive="trackPointer" @touchstart.passive="trackPointer"
    @pointerleave="pointerX = undefined" @keydown="pointerX = undefined">
    <div v-if="state === 'loading'" class="pdf-status">正在渲染 PDF…</div>
    <div v-else-if="state === 'error'" class="pdf-status pdf-error">
      <div role="alert">{{ error || 'PDF 加载失败' }} <button class="btn btn-small" @click="load">重新加载 PDF</button></div>
    </div>
    <div v-show="state !== 'error'" class="pdf-page">
      <canvas ref="canvasRef" class="pdf-canvas" :class="{ linkable: linked }" @click="pick" aria-label="PDF 页面"></canvas>
      <div v-if="highlightStyle" class="pdf-highlight" :style="highlightStyle"></div>
    </div>
  </div>
</template>

<style scoped>
.pdf-shell {
  position: relative;
  display: block;
  min-height: 420px;
  max-height: 80vh;
  padding: 16px;
  background: var(--paper-2);
  overflow: auto;
  scrollbar-gutter: stable;
  overflow-anchor: none;
}

.pdf-page {
  position: relative;
  width: max-content;
  margin: 0 auto;
  line-height: 0;
  box-shadow: 0 1px 3px rgba(29, 36, 32, 0.12);
}

.pdf-canvas {
  display: block;
  background: #fff;
}

.linkable { cursor: pointer; }
.pdf-highlight {
  position: absolute;
  border: 1px solid rgba(122, 46, 53, 0.55);
  background: rgba(232, 199, 122, 0.32);
  pointer-events: none;
}

.pdf-status {
  position: absolute;
  inset: 16px;
  display: grid;
  place-items: center;
  color: var(--ink-3);
  font-size: 13px;
}

.pdf-error {
  color: var(--oxblood);
}
</style>
