<script setup lang="ts">
import { computed, nextTick, onBeforeUnmount, onMounted, ref, shallowRef, watch } from 'vue'
import { RouterLink, useRoute, useRouter } from 'vue-router'

import type { PageLayout } from '@/lib/pdfAlignment'
import type { ReadingPosition } from '@/lib/reading'
import StatusTag from '@/components/StatusTag.vue'
import AgentTrace from '@/components/AgentTrace.vue'
import BilingualPane from '@/components/BilingualPane.vue'
import CitationChip from '@/components/CitationChip.vue'
import PdfViewer from '@/components/PdfViewer.vue'
import { api } from '@/api/endpoints'
import { errorMessage, formatAnswer } from '@/lib/format'
import type {
  Block,
  Citation,
  DedupCandidate,
  OutlineItem,
  Paper,
  ReferenceItem,
  TranslatedBlock,
  TranslationJob,
  VersionChange,
  VersionDiffResponse,
} from '@/types'

const KIND_LABELS: Record<'added' | 'removed' | 'modified', string> = {
  added: '新增',
  modified: '改写',
  removed: '删除',
}
const DIFF_GROUP_ORDER = ['added', 'modified', 'removed'] as const

const route = useRoute()
const router = useRouter()
const anchorNotice = ref('')
const answerModel = ref('')
let documentRequest = 0
const paper = ref<Paper | null>(null)
const outline = ref<OutlineItem[]>([])
const references = ref<ReferenceItem[]>([])
const page = ref(1)
const linked = ref(true)
const layout = shallowRef<PageLayout>(new Map())
function updateLayout(number: number, next: PageLayout) {
  if (number === page.value) layout.value = next
}
const position = ref<ReadingPosition | null>(null)
function syncPosition(pos: ReadingPosition) {
  if (!linked.value || focusMode.value) return
  highlight.value = null
  page.value = pos.page
  position.value = pos
}
function clearLink() {
  position.value = null
  highlight.value = null
  anchorNotice.value = ''
}
function toggleLink() {
  clearLink()
  linked.value = !linked.value
}
const numPages = ref(0)
const highlight = ref<{
  bbox: number[]
  space: 'bottom-left' | 'top-left'
} | null>(null)
const question = ref('')
const answer = ref('')
const answerGrounded = ref(false)
const citations = ref<Citation[]>([])
const trace = ref<string[]>([])
const asking = ref(false)
const loading = ref(false)
const failure = ref('')
const missingReferences = computed(() => {
  const gaps = paper.value?.metadata.reference_gaps
  return Array.isArray(gaps) ? gaps.filter(Number.isInteger) : []
})
const rebuilding = ref(false)
const repairMessage = ref('')
const parseWarnings = computed(() => {
  const values = paper.value?.metadata.parse_warnings
  return Array.isArray(values) ? values.filter((v): v is string => typeof v === 'string') : []
})
const paperAuthors = computed(() => {
  const values = paper.value?.metadata.authors
  return Array.isArray(values) ? values.filter((v): v is string => typeof v === 'string').join('、') : ''
})
const paperInstitutions = computed(() => {
  const values = paper.value?.metadata.institutions
  return Array.isArray(values) ? values.filter((v): v is string => typeof v === 'string').join('；') : ''
})
const translations = ref<TranslatedBlock[]>([])
const translating = ref(false)
const targetLanguage = ref('zh-CN')
const wholeTranslation = ref<TranslationJob | null>(null)
const structureBusy = ref(false)
const citationReturn = ref<{ page: number; id: string } | null>(null)
let translationTimer: ReturnType<typeof setTimeout> | undefined
let translationRun = 0
const wholeTranslationActive = computed(() => ['queued', 'running'].includes(wholeTranslation.value?.status ?? ''))
const wholeTranslationLabel = computed(() => {
  const job = wholeTranslation.value
  if (!job) return ''
  const labels: Record<string, string> = { queued: '排队中', running: '翻译中', completed: '全文翻译完成', partial: '部分失败，可继续重试', cancelled: '已停止，可继续', failed: '翻译失败' }
  return `${labels[job.status]} · ${job.completed}/${job.total} 块`
})
const highlightRefId = ref('')
const versions = ref<DedupCandidate[]>([])
const diffOpen = ref(false)
const diffTarget = ref('')
const diff = ref<VersionDiffResponse | null>(null)
const diffLoading = ref(false)
const diffError = ref('')
const zoom = ref(1)
const focusMode = ref(false)
const assistantOpen = ref(false)
const assistantButton = ref<HTMLButtonElement>()
const dialog = ref<HTMLDialogElement>()
watch(assistantOpen, async open => {
  if (!open) dialog.value?.close()
  await nextTick()
  if (open && assistantOpen.value) {
    dialog.value?.showModal()
    dialog.value?.querySelector('textarea')?.focus()
  } else if (!open) {
    assistantButton.value?.focus({ preventScroll: true })
  }
})

const ZOOM_MIN = 0.5
const ZOOM_MAX = 4
const ZOOM_STEP = 0.25

function zoomIn(): void {
  zoom.value = Math.min(ZOOM_MAX, Math.round((zoom.value + ZOOM_STEP) * 100) / 100)
}

function zoomOut(): void {
  zoom.value = Math.max(ZOOM_MIN, Math.round((zoom.value - ZOOM_STEP) * 100) / 100)
}

function resetZoom(): void {
  zoom.value = 1
}

function toggleFocus(): void {
  clearLink()
  focusMode.value = !focusMode.value
  if (focusMode.value) {
    assistantOpen.value = false
  }
}

function onKeydown(event: KeyboardEvent): void {
  if (event.key === 'Escape' && assistantOpen.value) {
    assistantOpen.value = false
  }
}

const groupedChanges = computed(() => {
  const groups: Record<'added' | 'removed' | 'modified', VersionChange[]> = {
    added: [],
    removed: [],
    modified: [],
  }
  for (const change of diff.value?.changes ?? []) {
    groups[change.kind].push(change)
  }
  return groups
})

const paperId = computed(() => String(route.params.id ?? ''))
const pageBlocks = ref<Block[]>([])
let pageRequest = 0
let pageFetch: AbortController | undefined
const pageCache = new Map<number, Block[]>()
const pageFailure = ref('')
const jumpInput = ref<HTMLInputElement>()
function jumpPage() {
  const input = jumpInput.value
  if (!input) return
  if (input.reportValidity()) goTo(input.valueAsNumber)
  input.value = String(page.value)
}

async function load(): Promise<void> {
  const request = ++documentRequest
  assistantOpen.value = false
  ++pageRequest
  pageFetch?.abort()
  pageCache.clear()
  layout.value = new Map()
  pageFailure.value = ''
  pageBlocks.value = []
  paper.value = null
  outline.value = []
  references.value = []
  loading.value = false
  anchorNotice.value = ''
  repairMessage.value = ''
  numPages.value = 0
  question.value = ''
  answer.value = ''
  citations.value = []
  position.value = null
  highlight.value = null
  translationRun += 1
  clearTimeout(translationTimer)
  wholeTranslation.value = null
  citationReturn.value = null
  if (!paperId.value) {
    paper.value = null
    return
  }
  loading.value = true
  failure.value = ''
  try {
    const [detail, tree, refs] = await Promise.all([
      api.getPaper(paperId.value, false),
      api.readerOutline(paperId.value),
      api.readerReferences(paperId.value).catch(() => [] as ReferenceItem[]),
    ])
    if (request !== documentRequest) return
    paper.value = detail
    outline.value = tree
    references.value = refs
    versions.value = []
    diffOpen.value = false
    diffTarget.value = ''
    diff.value = null
    diffError.value = ''
    translations.value = []
    highlightRefId.value = ''
    zoom.value = 1
    focusMode.value = false
    assistantOpen.value = false
    const queryPage = Number(route.query.page)
    const target = Number.isInteger(queryPage) && queryPage > 0 ? Math.min(queryPage, detail.pages || 1) : 1
    navigate(target, typeof route.query.block === 'string' ? route.query.block : '')
    await loadPageBlocks()
    if (request === documentRequest) void loadVersions()
  } catch (error) {
    if (request === documentRequest) failure.value = errorMessage(error)
  } finally {
    if (request === documentRequest) {
      loading.value = false
      if (position.value) revealReader()
    }
  }
}

async function loadVersions(): Promise<void> {
  if (!paperId.value || paper.value?.status !== 'ready') {
    versions.value = []
    return
  }
  try {
    const id = paperId.value
    const result = await api.paperVersions(id)
    if (id === paperId.value) versions.value = result
  } catch {
    // Version lookup is optional and must not reset a newer document.
  }
}

async function loadPageBlocks(): Promise<void> {
  if (!paperId.value) {
    pageBlocks.value = []
    return
  }
  const request = ++pageRequest
  pageFetch?.abort()
  pageFetch = new AbortController()
  const { signal } = pageFetch
  const current = page.value
  const id = paperId.value
  pageFailure.value = ''
  const cachedText = api.translatedPage(id, current, targetLanguage.value, signal)
    .catch(() => [] as TranslatedBlock[])
  try {
    const blocks = pageCache.get(current) ?? await api.pageBlocks(id, current, signal)
    if (request !== pageRequest) return
    pageCache.delete(current)
    pageCache.set(current, blocks)
    if (pageCache.size > 8) pageCache.delete(pageCache.keys().next().value!)
    pageBlocks.value = blocks
    checkAnchor()
    const cached = await cachedText
    if (request === pageRequest && cached.length) mergeTranslations(cached)
  } catch (error) {
    if (request === pageRequest) {
      pageBlocks.value = []
      pageFailure.value = errorMessage(error)
    }
  }
}

onMounted(() => {
  window.addEventListener('keydown', onKeydown)
  void load()
})
onBeforeUnmount(() => {
  ++pageRequest
  ++documentRequest
  pageFetch?.abort()
  translationRun += 1
  clearTimeout(translationTimer)
  window.removeEventListener('keydown', onKeydown)
})
watch(() => [route.params.id, route.query.page, route.query.block], load)
watch(() => page.value, () => {
  layout.value = new Map()
  if (!loading.value) {
    pageBlocks.value = []
    void loadPageBlocks()
  }
})

function onLoaded(total: number): void {
  numPages.value = total
  if (page.value > total) {
    page.value = total
  }
}

function revealReader() {
  void nextTick(() => {
    document.querySelector('.pdf-toolbar')?.scrollIntoView({ block: 'start' })
  })
}

function checkAnchor() {
  const pos = position.value
  if (pos?.source !== 'navigation' || pos.page !== page.value) return
  const block = pageBlocks.value.find(b => b.id === pos.id)
  anchorNotice.value = block?.bbox || highlight.value ? ''
    : block ? '该段落缺少版面坐标，已定位到对照文本。' : '未找到原段落，已定位到对应页。'
}

function navigate(target: number, id = '', fallback: typeof highlight.value = null) {
  const next = Math.min(Math.max(target, 1), numPages.value || target)
  const same = page.value === next
  page.value = next
  anchorNotice.value = ''
  position.value = id ? { id, page: next, fraction: 0, source: 'navigation' } : null
  highlight.value = fallback
  if (!loading.value) {
    if (same) checkAnchor()
    revealReader()
  }
}

function goTo(target: number) { navigate(target) }
function chooseOutline(item: OutlineItem) { navigate(item.page, item.block_id) }
function selectCitation(citation: Citation) {
  assistantOpen.value = false
  navigate(citation.page, citation.block_id,
    citation.bbox ? { bbox: citation.bbox, space: citation.bbox_space } : null)
}
function selectReference(item: ReferenceItem) {
  if (item.page) navigate(item.page, item.block_id)
}

async function ask(): Promise<void> {
  const text = question.value.trim()
  if (!text || !paperId.value || asking.value) {
    return
  }
  asking.value = true
  failure.value = ''
  try {
    const response = await api.ask(text, [paperId.value])
    answerModel.value = response.model
    answer.value = response.answer
    answerGrounded.value = response.grounded
    citations.value = response.citations
    trace.value = response.trace
  } catch (error) {
    failure.value = errorMessage(error)
  } finally {
    asking.value = false
  }
}

async function translateTextForHover(
  text: string,
): Promise<{ translation: string | null; status: string }> {
  const result = await api.translateText(text, targetLanguage.value)
  return { translation: result.translation, status: result.status }
}

async function translatePage(): Promise<void> {
  if (!paperId.value || translating.value) {
    return
  }
  const blocks = pageBlocks.value
  if (!blocks.length) {
    return
  }
  const run = translationRun
  translating.value = true
  failure.value = ''
  try {
    const results = await api.translate(
      paperId.value,
      blocks.map((block) => block.id),
      targetLanguage.value,
    )
    if (run === translationRun) mergeTranslations(results)
  } catch (error) {
    if (run === translationRun) failure.value = errorMessage(error)
  } finally {
    translating.value = false
  }
}

function mergeTranslations(values: TranslatedBlock[]): void {
  const ids = new Set(values.map((b) => b.block_id))
  const merged = [...translations.value.filter((b) => !ids.has(b.block_id)), ...values]
  // Older translations are available via the per-page server cache.
  const keep = new Set([page.value, ...merged.map(b => b.page).reverse()])
  const recent = new Set([...keep].slice(0, 5))
  translations.value = merged.filter(b => recent.has(b.page))
}

async function pollTranslation(): Promise<void> {
  const job = wholeTranslation.value
  if (!job) return
  const run = translationRun
  try {
    const result = await api.translationJob(job.id, page.value)
    if (run !== translationRun) return
    wholeTranslation.value = result
    mergeTranslations(result.blocks ?? [])
    if (result.error) failure.value = result.error
    if (['queued', 'running'].includes(result.status)) {
      translationTimer = setTimeout(() => { void pollTranslation() }, 2000)
    }
  } catch (error) {
    if (run === translationRun) {
      failure.value = errorMessage(error)
      translationTimer = setTimeout(() => { void pollTranslation() }, 5000)
    }
  }
}

async function translateWhole(): Promise<void> {
  if (!paperId.value || wholeTranslationActive.value) return
  failure.value = ''
  try {
    const run = translationRun
    const job = await api.translateWhole(paperId.value, targetLanguage.value)
    if (run !== translationRun) return
    wholeTranslation.value = job
    clearTimeout(translationTimer)
    await pollTranslation()
  } catch (error) { failure.value = errorMessage(error) }
}

async function stopTranslation(): Promise<void> {
  if (!wholeTranslation.value) return
  clearTimeout(translationTimer)
  try { wholeTranslation.value = await api.cancelTranslation(wholeTranslation.value.id) }
  catch (error) { failure.value = errorMessage(error) }
}

function changeLanguage(): void {
  translations.value = []
  wholeTranslation.value = null
  translationRun += 1
  clearTimeout(translationTimer)
  void loadPageBlocks()
}

async function recognizePage(): Promise<void> {
  if (structureBusy.value) return
  structureBusy.value = true
  failure.value = ''
  try {
    const request = pageRequest
    const id = paperId.value
    const current = page.value
    const result = await api.enrichPage(id, current)
    if (id !== paperId.value) return
    pageCache.delete(current)
    if (request === pageRequest) pageBlocks.value = result.blocks
    if (paper.value) paper.value.metadata = result.metadata
    const refs = await api.readerReferences(id)
    if (id === paperId.value) references.value = refs
  } catch (error) { failure.value = errorMessage(error) }
  finally { structureBusy.value = false }
}


function jumpReference(index: number | string, sourcePage?: number, blockId?: string): void {
  const item = references.value.find((ref) => typeof index === 'number' ? ref.index === index : ref.label === index)
  if (!item) {
    return
  }
  citationReturn.value = { page: sourcePage ?? page.value, id: blockId ?? '' }
  const referenceId = item.reference_id ?? item.block_id
  highlightRefId.value = referenceId
  window.setTimeout(() => {
    if (highlightRefId.value === referenceId) {
      highlightRefId.value = ''
    }
  }, 1800)
  const element = document.getElementById(`ref-${referenceId}`)
  const list = element?.closest<HTMLElement>('.ref-list')
  if (element && list) {
    list.scrollTop += element.getBoundingClientRect().top - list.getBoundingClientRect().top - 8
  }
  selectReference(item)
}

async function rebuildReferences(): Promise<void> {
  if (rebuilding.value) return
  const id = paperId.value
  rebuilding.value = true
  repairMessage.value = ''
  try {
    const result = await api.rebuildReferences(id)
    const refs = await api.readerReferences(id)
    if (id !== paperId.value || !paper.value) return
    references.value = refs
    paper.value.metadata.reference_gaps = result.gaps
    pageCache.clear()
    repairMessage.value = '已核对 ' + result.count + ' 条参考文献' +
      (result.repairs.length ? '，其中 ' + result.repairs.length + ' 条来自局部 OCR，请对照原文。' : '。')
    await loadPageBlocks()
  } catch (error) { failure.value = errorMessage(error) }
  finally { rebuilding.value = false }
}

function returnToCitation(): void {
  if (!citationReturn.value) return
  navigate(citationReturn.value.page, citationReturn.value.id)
  citationReturn.value = null
}

function openDiffPanel(): void {
  diffOpen.value = !diffOpen.value
  if (diffOpen.value) {
    if (!versions.value.some((item) => item.paper_id === diffTarget.value)) {
      diffTarget.value = versions.value[0]?.paper_id ?? ''
      diff.value = null
      diffError.value = ''
    }
  } else {
    diff.value = null
    diffError.value = ''
  }
}

async function runDiff(): Promise<void> {
  if (!paperId.value || !diffTarget.value || diffLoading.value) {
    return
  }
  diffLoading.value = true
  diffError.value = ''
  try {
    diff.value = await api.paperDiff(paperId.value, diffTarget.value)
  } catch (error) {
    diff.value = null
    diffError.value = errorMessage(error)
  } finally {
    diffLoading.value = false
  }
}

function selectChange(change: VersionChange): void {
  if (change.new_page != null) {
    navigate(change.new_page, change.new_block_id ?? '',
      !change.new_block_id && change.new_bbox ? { bbox: change.new_bbox, space: 'bottom-left' } : null)
  } else if (diff.value && change.old_page) {
    void router.push({ path: '/reader/' + diff.value.old_id, query: {
      page: change.old_page, block: change.old_block_id, from: 'diff',
    } })
  }
}

function trimmedChangeText(change: VersionChange): string {
  const text = (change.new_text ?? change.old_text ?? '')
    .replace(/\s+/g, ' ')
    .trim()
  return text.length > 120 ? `${text.slice(0, 120)}…` : text
}
</script>

<template>
  <section v-if="!paperId" class="empty">
    <div>
      <h1 class="empty-title">还没有选择论文</h1>
      <p class="muted">从书架选择一篇已解析的论文，或导入新的 PDF。</p>
      <RouterLink class="btn" to="/library">去书架</RouterLink>
    </div>
  </section>

  <section v-else>
    <header class="page-head">
      <div>
        <RouterLink class="mono faint" to="/library">← 书架</RouterLink>
        <h1 class="page-title">{{ paper?.title || paper?.filename || (loading ? '加载中…' : '无法打开论文') }}</h1>
        <p v-if="paperAuthors" class="page-meta">{{ paperAuthors }}</p>
        <p v-if="paperInstitutions" class="page-meta">{{ paperInstitutions }}</p>
        <p class="page-meta">
          {{ paper?.filename }} · {{ paper?.pages || 0 }} 页 ·
          {{ paper?.parse_engine ?? '未解析' }}
        </p>
      </div>
      <StatusTag v-if="paper" :status="paper.status" />
    </header>

    <p v-if="failure" class="error-line" role="alert">{{ failure }}
      <button v-if="!paper" class="btn btn-small" @click="load">重新加载</button>
    </p>
    <div class="panel reading-actions">
      <div class="row">
        <select v-model="targetLanguage" class="select" aria-label="译文语言" :disabled="wholeTranslationActive" @change="changeLanguage">
          <option value="zh-CN">译为中文</option><option value="en">译为学术英文</option>
        </select>
        <button class="btn btn-small" :disabled="wholeTranslationActive || !paper" @click="translateWhole">
          {{ wholeTranslation && wholeTranslation.status !== 'completed' ? '继续全文翻译' : '翻译全文' }}
        </button>
        <button v-if="wholeTranslationActive" class="btn btn-ghost btn-small" @click="stopTranslation">停止</button>
        <span v-if="wholeTranslation" class="faint" role="status">{{ wholeTranslationLabel }}</span>
        <template v-if="wholeTranslation?.status === 'completed'">
          <a class="btn btn-ghost btn-small" :href="api.translationExportUrl(wholeTranslation.id, 'markdown')">导出 Markdown</a>
          <a class="btn btn-ghost btn-small" :href="api.translationExportUrl(wholeTranslation.id, 'html')">导出双语 HTML</a>
        </template>
        <button class="btn btn-ghost btn-small" :disabled="structureBusy" @click="recognizePage">
          {{ structureBusy ? '识别中…' : '识别本页公式 / 表格' }}
        </button>

      </div>
      <p class="faint">译文自动保存，可停止后继续；公式、代码和参考文献保留原文。图像识别结果请对照原页核对。</p>
    </div>
    <p v-if="missingReferences.length" role="status" class="error-line">
      参考文献编号缺失 {{ missingReferences.slice(0, 12).join('、') }}，识别结果待核对。
      <button class="btn btn-ghost btn-small" :disabled="rebuilding" @click="rebuildReferences">{{ rebuilding ? '正在复查原页…' : '复查缺号' }}</button>
    </p>
    <p v-if="repairMessage" role="status">{{ repairMessage }}</p>
    <p v-for="warning in parseWarnings" :key="warning" class="error-line">{{ warning }}</p>
    <div v-if="loading" class="empty" role="status">正在打开论文…</div>

    <div v-else-if="paper" class="reader-grid" :class="{ 'is-focus': focusMode }">
      <aside class="panel reader-outline">
        <div class="panel-head">
          <span class="panel-title">目录</span>
          <span class="mono faint">{{ outline.length }}</span>
        </div>
        <div class="outline-list">
          <button
            v-for="item in outline"
            :key="item.block_id"
            class="outline-item"
            :aria-current="position?.id === item.block_id ? 'location' : undefined"
            type="button"
            :style="{ paddingLeft: `${10 + (item.level - 1) * 10}px` }"
            @click="chooseOutline(item)"
          >
            <span>{{ item.title }}</span>
            <span class="mono faint">p.{{ item.page }}</span>
          </button>
          <p v-if="!outline.length" class="faint outline-empty">解析后显示标题树</p>
        </div>
        <div class="panel-head ref-head">
          <span class="panel-title">参考文献</span>
          <span class="mono faint">{{ references.length }}</span>
          <button class="btn btn-ghost btn-small" :disabled="rebuilding" @click="rebuildReferences">{{ rebuilding ? '核对中…' : '重建条目' }}</button>
        </div>
        <div class="outline-list ref-list">
          <button
            v-for="item in references"
            :id="`ref-${item.reference_id ?? item.block_id}`"
            :key="item.reference_id ?? item.block_id"
            class="outline-item ref-item"
            :class="{ 'ref-flash': highlightRefId === (item.reference_id ?? item.block_id) }"
            type="button"
            :disabled="!item.page"
            @click="selectReference(item)"
          >
            <span class="mono faint ref-index">{{ item.label ?? item.index ?? '·' }}</span>
            <span class="ref-text">{{ item.text }}</span>
            <span v-if="item.page" class="mono faint">p.{{ item.page }}</span>
          </button>
          <p v-if="!references.length" class="faint outline-empty">
            解析后显示参考文献
          </p>
        </div>
      </aside>

      <div class="pdf-column">
        <p v-if="pageFailure" class="error-line" role="alert">第 {{ page }} 页对照文本加载失败。{{ pageFailure }}
          <button class="btn btn-small" @click="loadPageBlocks">重试本页</button>
        </p>
        <div class="pdf-toolbar">
          <RouterLink v-if="route.query.from === 'chat'" class="btn btn-small"
            :to="{ path: '/chat', query: { returnTo: route.query.returnTo } }">返回问答</RouterLink>
          <button v-if="route.query.from === 'diff'" class="btn btn-small" @click="router.back()">返回新版</button>
          <button v-if="citationReturn" class="btn btn-small" @click="returnToCitation">返回引用处</button>
          <span v-if="anchorNotice" role="status" class="muted">{{ anchorNotice }}</span>
          <div class="row">
            <button
              class="btn btn-ghost btn-small"
              type="button"
              :disabled="page <= 1"
              @click="goTo(page - 1)"
            >
              上一页
            </button>
            <form class="pager mono" @submit.prevent="jumpPage">
              <input ref="jumpInput" class="input" type="number" required min="1"
                :max="numPages || paper?.pages || undefined" aria-label="跳转页码" title="输入页码后回车跳转"
                :value="page" @change="jumpPage" /> / {{ numPages || paper?.pages || '—' }}
            </form>
            <button
              class="btn btn-ghost btn-small"
              type="button"
              :disabled="numPages > 0 && page >= numPages"
              @click="goTo(page + 1)"
            >
              下一页
            </button>
          </div>
          <div class="zoom-group" role="group" aria-label="PDF 缩放">
            <button
              class="btn btn-ghost btn-small zoom-btn"
              type="button"
              aria-label="缩小"
              title="缩小"
              :disabled="zoom <= ZOOM_MIN"
              @click="zoomOut"
            >
              −
            </button>
            <span class="mono zoom-value" title="相对于「适应宽度」的缩放比例">
              {{ Math.round(zoom * 100) }}%
            </span>
            <button
              class="btn btn-ghost btn-small zoom-btn"
              type="button"
              aria-label="放大"
              title="放大"
              :disabled="zoom >= ZOOM_MAX"
              @click="zoomIn"
            >
              +
            </button>
            <button
              class="btn btn-ghost btn-small"
              type="button"
              :disabled="zoom === 1"
              @click="resetZoom"
            >
              适应宽度
            </button>
          </div>
          <div class="row">
            <button
              class="btn btn-ghost btn-small"
              v-if="!focusMode" :aria-pressed="linked" title="开启后，可滚动或点击两侧段落互相定位。关闭会清除高亮。" :class="{ 'btn-active': linked }"
              @click="toggleLink"
            >{{ linked ? '段落联动已开' : '段落联动已关' }}</button>
            <button class="btn btn-ghost btn-small"
              :class="{ 'btn-active': focusMode }"
              type="button"
              @click="toggleFocus"
            >
              {{ focusMode ? '退出专注' : '专注原文' }}
            </button>
            <button
              v-if="versions.length"
              class="btn btn-ghost btn-small"
              type="button"
              @click="openDiffPanel"
            >
              {{ diffOpen ? '收起版本差异' : '版本差异' }}
            </button>
          </div>
        </div>

        <div class="reader-main">
          <div class="panel pdf-panel">
            <PdfViewer
              v-if="paper"
              :url="api.paperFileUrl(paper.id)"
              :page="page"
              :zoom="zoom"
              :highlight="highlight"
              :blocks="pageBlocks" :linked="linked && !focusMode" :position="position"
              @position="syncPosition"
              @layout="updateLayout"
              @loaded="onLoaded"
            />
          </div>
          <BilingualPane
            :key="paperId + targetLanguage"
            :paper-id="paperId"
            :layout="layout"
            :reference-labels="references.map(r => r.label ?? String(r.index ?? ''))"
            :page="page"
            :blocks="pageBlocks"
            :translations="translations"
            :translating="translating"
            :translate-text="translateTextForHover"
            @translate-page="translatePage"
            :linked="linked && !focusMode" :position="position"
            @position="syncPosition"
            @jump-reference="jumpReference"
          />
        </div>

        <div v-if="diffOpen" class="panel diff-panel">
          <div class="panel-head">
            <span class="panel-title">版本差异</span>
            <span v-if="diff" class="mono faint">
              相似度 {{ (diff.similarity * 100).toFixed(1) }}% ·
              {{ diff.changes.length }} 处变化
            </span>
          </div>
          <div class="panel-body stack">
            <div class="row">
              <select aria-label="选择对比版本" v-model="diffTarget" class="input diff-select">
                <option
                  v-for="candidate in versions"
                  :key="candidate.paper_id"
                  :value="candidate.paper_id"
                >
                  {{ candidate.title ?? candidate.paper_id }}（相似度
                  {{ (candidate.similarity * 100).toFixed(0) }}%）
                </option>
              </select>
              <button
                class="btn btn-small"
                type="button"
                :disabled="diffLoading || !diffTarget"
                @click="runDiff"
              >
                {{ diffLoading ? '对比中…' : '开始对比' }}
              </button>
            </div>
            <p v-if="diffError" class="error-line">{{ diffError }}</p>
            <div v-if="diff" class="stack">
              <p class="diff-summary">{{ diff.summary }}</p>
              <details
                v-for="kind in DIFF_GROUP_ORDER"
                :key="kind"
                class="diff-group"
                :open="kind !== 'removed'"
              >
                <summary class="diff-group-head">
                  {{ KIND_LABELS[kind] }}
                  <span class="mono faint">{{ groupedChanges[kind].length }}</span>
                </summary>
                <div class="diff-group-body">
                  <button
                    v-for="(change, index) in groupedChanges[kind]"
                    :key="index"
                    class="diff-item"
                    type="button"
                    :disabled="change.new_page == null && change.old_page == null"
                    @click="selectChange(change)"
                  >
                    <span class="mono faint diff-page">
                      {{
                        change.new_page != null
                          ? `p.${change.new_page}`
                          : change.old_page != null
                            ? `旧版 p.${change.old_page}`
                            : '—'
                      }}
                    </span>
                    <span class="diff-text">{{ trimmedChangeText(change) }}</span>
                  </button>
                  <p v-if="!groupedChanges[kind].length" class="faint diff-empty">
                    无
                  </p>
                </div>
              </details>
            </div>
          </div>
        </div>
      </div>

    </div>

    <Teleport to="body">
      <button
        ref="assistantButton"
        v-show="!assistantOpen && !focusMode"
        aria-haspopup="dialog"
        class="assistant-tab"
        type="button"
        aria-controls="reader-assistant"
        aria-label="打开论文问答"
        @click="assistantOpen = true"
      >
        <span class="assistant-tab-label">问论文</span>
        <span class="assistant-tab-dot" aria-hidden="true"></span>
      </button>

      <dialog
        ref="dialog"
        @cancel.prevent="assistantOpen = false"
        @click.self="assistantOpen = false"
        id="reader-assistant"
        class="panel reader-assistant"
        aria-label="论文问答"
      >
        <div class="panel-head">
          <span class="panel-title">问这篇论文</span>
          <span class="row">
            <span class="mono faint">RAG</span>
            <button class="btn btn-ghost btn-small" type="button" @click="assistantOpen = false">
              收起
            </button>
          </span>
        </div>
        <div class="panel-body stack">
          <form class="stack" @submit.prevent="ask">
            <textarea
              aria-label="向当前论文提问"
              v-model="question"
              class="textarea"
              rows="3"
              placeholder="例如：作者用了多少块 GPU？β₁/β₂ 设为多少？"
            ></textarea>
            <button class="btn" type="submit" :disabled="asking || !question.trim()">
              {{ asking ? '检索中…' : '提问' }}
            </button>
          </form>

          <div v-if="answer" class="answer-block">
            <p class="faint">{{ answerModel === 'extractive-fallback' ? '原文摘录' : answerGrounded ? '证据检查通过' : '证据检查未全部通过，请核对原文' }}</p>
            <p class="answer-text" v-html="formatAnswer(answer)"></p>
            <div v-if="citations.length" class="citation-list">
              <CitationChip
                v-for="citation in citations"
                :key="`${citation.paper_id}-${citation.block_id}`"
                :citation="citation"
                @select="selectCitation"
              />
            </div>
            <AgentTrace :trace="trace" />
          </div>
          <p v-else class="faint">
            回答会带页码与原文片段，点击引用可跳回 PDF。
          </p>
        </div>
      </dialog>
    </Teleport>
  </section>
</template>

<style scoped>
.pager { display: flex; align-items: center; gap: 5px; white-space: nowrap; }
.pager input { width: 68px; padding: 4px 5px; }

.error-line {
  margin-bottom: 12px;
  color: var(--oxblood);
  font-size: 13px;
}

.reader-grid {
  display: grid;
  grid-template-columns: 200px minmax(0, 1fr);
  gap: 16px;
  align-items: start;
}

.reader-outline {
  position: sticky;
  top: 76px;
  max-height: calc(100vh - 100px);
  overflow: auto;
}

.outline-list {
  padding: 6px 0;
}

.outline-item {
  display: flex;
  justify-content: space-between;
  gap: 10px;
  width: 100%;
  padding: 7px 10px;
  border: none;
  border-left: 2px solid transparent;
  background: transparent;
  color: var(--ink-2);
  font-size: 12px;
  text-align: left;
}

.outline-item[aria-current], .outline-item:hover {
  border-left-color: var(--petrol);
  background: var(--paper-2);
  color: var(--ink);
}

.outline-empty {
  padding: 12px;
  font-size: 12px;
}

.ref-head {
  margin-top: 10px;
  border-top: 1px solid var(--line, #e6e8e2);
}

.ref-list {
  max-height: 260px;
  overflow: auto;
}

.ref-item {
  align-items: flex-start;
}

.ref-index {
  min-width: 22px;
}

.ref-text {
  flex: 1;
  display: -webkit-box;
  overflow: hidden;
  -webkit-box-orient: vertical;
  -webkit-line-clamp: 2;
  line-height: 1.45;
}

.pdf-column {
  min-width: 0;
}

.pdf-toolbar {
  scroll-margin-top: 66px;
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  justify-content: space-between;
  gap: 8px 12px;
  margin-bottom: 8px;
}

.zoom-group {
  display: flex;
  align-items: center;
  gap: 6px;
}

.zoom-btn {
  min-width: 30px;
  padding: 2px 6px;
  font-size: 16px;
  line-height: 1.2;
}

.zoom-value {
  min-width: 44px;
  color: var(--ink-3);
  text-align: center;
}

.btn-active {
  border-color: var(--petrol);
  background: var(--paper-2);
  color: var(--ink);
}

.reader-grid.is-focus {
  grid-template-columns: minmax(0, 1fr);
}

.reader-grid.is-focus .reader-outline,
.reader-grid.is-focus .reader-main > .bilingual-pane {
  display: none;
}

.reader-grid.is-focus .pdf-panel {
  flex: 1;
}

.reader-main {
  display: flex;
  align-items: stretch;
  gap: 12px;
  min-width: 0;
}

.pdf-panel {
  flex: 1 1 auto;
  min-width: 0;
  overflow: hidden;
}

.reader-main > .bilingual-pane {
  flex: 0 0 360px;
  width: 360px;
  min-width: 0;
}

.assistant-tab {
  position: fixed;
  top: 50%;
  right: 0;
  z-index: 45;
  display: flex;
  flex-direction: column;
  align-items: center;
  gap: 8px;
  padding: 14px 10px;
  border: 1px solid var(--ink);
  border-right: none;
  border-radius: 8px 0 0 8px;
  background: var(--ink);
  color: var(--paper);
  font-size: 13px;
  transform: translateY(-50%);
  cursor: pointer;
  box-shadow: -2px 2px 10px rgba(29, 36, 32, 0.16);
  transition: background 160ms ease, border-color 160ms ease;
}

.assistant-tab:hover {
  border-color: var(--oxblood);
  background: var(--oxblood);
}

.assistant-tab-label {
  writing-mode: vertical-rl;
  letter-spacing: 0.18em;
}

.assistant-tab-dot {
  width: 6px;
  height: 6px;
  border-radius: 50%;
  background: var(--petrol);
}

.reader-assistant::backdrop { background: rgba(29,36,32,.25); }
.reader-assistant:not([open]) { display: none; }

.reader-assistant {
  position: fixed;
  padding: 0;
  margin: 0;
  left: auto;
  height: calc(100dvh - 88px);
  color: var(--ink);
  top: 72px;
  right: 16px;
  bottom: 16px;
  z-index: 55;
  display: flex;
  flex-direction: column;
  width: min(400px, calc(100vw - 32px));
  overflow: hidden;
  border-radius: 10px;
  box-shadow: 0 18px 46px rgba(29, 36, 32, 0.22);
  animation: assistant-in 180ms ease both;
}

.reader-assistant .panel-head {
  flex: none;
}

.reader-assistant .panel-body {
  flex: 1;
  min-height: 0;
  overflow: auto;
}

@keyframes assistant-in {
  from {
    opacity: 0;
    transform: translateX(16px);
  }

  to {
    opacity: 1;
    transform: translateX(0);
  }
}

.ref-flash {
  animation: ref-flash 1.8s ease;
}

@keyframes ref-flash {
  0% {
    background: rgba(232, 199, 122, 0.55);
  }

  100% {
    background: transparent;
  }
}

.diff-panel {
  margin-top: 12px;
}

.diff-select {
  flex: 1;
  min-width: 0;
}

.diff-summary {
  padding: 10px 12px;
  border: 1px solid var(--line, #e6e8e2);
  border-radius: 6px;
  background: var(--paper-2, #faf9f5);
  color: var(--ink-2);
  font-size: 12px;
  line-height: 1.7;
  white-space: pre-wrap;
}

.diff-group {
  border: 1px solid var(--line, #e6e8e2);
  border-radius: 6px;
  overflow: hidden;
}

.diff-group + .diff-group {
  margin-top: 8px;
}

.diff-group-head {
  display: flex;
  justify-content: space-between;
  gap: 10px;
  padding: 8px 12px;
  background: var(--paper-2, #faf9f5);
  color: var(--ink);
  font-size: 13px;
  cursor: pointer;
  list-style: none;
}

.diff-group-head::-webkit-details-marker {
  display: none;
}

.diff-group-body {
  max-height: 240px;
  overflow: auto;
  padding: 4px;
}

.diff-item {
  display: flex;
  gap: 8px;
  width: 100%;
  padding: 6px 8px;
  border: none;
  background: transparent;
  color: var(--ink-2);
  font-size: 12px;
  text-align: left;
}

.diff-item:hover:not(:disabled) {
  background: var(--paper-2, #faf9f5);
  color: var(--ink);
}

.diff-item:disabled {
  opacity: 0.55;
  cursor: default;
}

.diff-page {
  flex: none;
  min-width: 30px;
}

.diff-text {
  display: -webkit-box;
  overflow: hidden;
  -webkit-box-orient: vertical;
  -webkit-line-clamp: 2;
  line-height: 1.5;
}

.diff-empty {
  padding: 8px;
  font-size: 12px;
}

.answer-block {
  display: flex;
  flex-direction: column;
  gap: 10px;
}

.answer-text {
  font-family: var(--font-serif);
  font-size: 14px;
  line-height: 1.75;
  white-space: pre-wrap;
}

.citation-list {
  display: flex;
  flex-direction: column;
  gap: 6px;
}

@media (max-width: 1100px) {
  .reader-main {
    flex-direction: column;
  }

  .reader-main > .bilingual-pane {
    flex: none;
    width: auto;
    max-height: none;
  }
}

@media (max-width: 900px) {

  .reader-assistant {
    top: 64px;
    right: 12px;
    bottom: 12px;
    left: 12px;
    width: auto;
  }
}

@media (max-width: 860px) {
  .reader-grid {
    grid-template-columns: 1fr;
  }

  .reader-outline {
    position: static;
    max-height: 220px;
  }
}
</style>

<style scoped>
.pdf-toolbar .row, .zoom-group { flex-wrap: wrap; }
.pager { flex: none; }
@media(max-width: 680px) {
  .reader-grid { grid-template-columns: minmax(0,1fr); }
  .reader-main > .bilingual-pane { width: 100%; }
  .pdf-toolbar .row { gap: 6px; }
  .assistant-tab { top: auto; bottom: 10px; right: 10px; padding: 9px 12px; border-radius: 6px; }
  .assistant-tab-label { writing-mode: horizontal-tb; }
  .assistant-tab-dot { display: none; }
  .outline-item span:first-child { overflow-wrap: anywhere; }
}

.reading-actions{padding:12px;margin-bottom:16px}.reading-actions .row{flex-wrap:wrap;gap:8px}.reading-actions p{font-size:12px;margin:8px 0 0}
</style>
