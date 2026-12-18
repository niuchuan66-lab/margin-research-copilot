<script setup lang="ts">
import { computed, defineAsyncComponent, onMounted, ref, watch } from 'vue'
import { useRouter } from 'vue-router'

import ScopeDetails from '@/components/ScopeDetails.vue'
import { readCsv, selectColumns, validNumber } from '@/lib/csv'
import CitationChip from '@/components/CitationChip.vue'
import { api } from '@/api/endpoints'
import { errorMessage } from '@/lib/format'
import { usePapersStore } from '@/stores/papers'
import type {
  ChartResponse,
  Citation,
  FigureResponse,
  OutlineResponse,
} from '@/types'

const ChartPreview = defineAsyncComponent(() => import('@/components/ChartPreview.vue'))
const MermaidBlock = defineAsyncComponent(() => import('@/components/MermaidBlock.vue'))

const SAMPLE_CSV = `year,accuracy,latency_ms,memory_mb
2023,0.81,120,1600
2024,0.85,110,1400
2025,0.88,95,1200
2026,0.90,88,1100
`

const papers = usePapersStore()
const router = useRouter()
const idea = ref('')
const outline = ref<OutlineResponse | null>(null)
const outlineLoading = ref(false)
const figureKind = ref<'mermaid' | 'graphviz' | 'tikz' | 'matplotlib'>('mermaid')
const figureSpec = ref('Idea -> Retrieval -> Grounded answer -> Citation check')
const figure = ref<FigureResponse | null>(null)
const figureLoading = ref(false)
const csvText = ref(SAMPLE_CSV)
const chartTitle = ref('Model quality')
const chartType = ref<'line' | 'bar' | 'radar' | 'radar3d'>('line')
const chart = ref<ChartResponse | null>(null)
const chartLoading = ref(false)
const showTable = ref(false)
const failure = ref('')
const exporting = ref(false)
const chartInput = ref<{ csv: string; title: string; kind: string } | null>(null)

onMounted(() => {
  void papers.fetchPapers()
})

async function generateOutline(): Promise<void> {
  if (!idea.value.trim()) {
    failure.value = '先写一句研究想法。'
    return
  }
  outlineLoading.value = true
  failure.value = ''
  try {
    outline.value = await api.writingOutline(
      idea.value.trim(),
      papers.selectedIds,
    )
  } catch (error) {
    failure.value = errorMessage(error)
  } finally {
    outlineLoading.value = false
  }
}

async function generateFigure(): Promise<void> {
  if (!figureSpec.value.trim()) {
    failure.value = '先描述要画的流程或结构。'
    return
  }
  figureLoading.value = true
  failure.value = ''
  try {
    figure.value = await api.figure(figureKind.value, figureSpec.value.trim())
  } catch (error) {
    failure.value = errorMessage(error)
  } finally {
    figureLoading.value = false
  }
}

const table = computed(() => readCsv(csvText.value))
const xIndex = ref(0)
const metrics = ref<number[]>([])
const csvError = ref('')
const sourceFile = ref('')
const dragging = ref(false)
const fileInput = ref<HTMLInputElement>()
const scriptKind = ref('py')
const scriptNames: Record<string, string> = { py: 'Matplotlib', tex: 'TikZ / PGFPlots', mmd: 'Mermaid' }
const scriptCode = computed(() => chart.value?.scripts?.[scriptKind.value] ?? '')
let generation = 0
let fileRead = 0
watch(table, t => {
  const category = t.columns.findIndex((_, i) => !t.numeric.includes(i))
  xIndex.value = category >= 0 ? category : 0
  metrics.value = t.numeric.filter(i => i !== xIndex.value)
}, { immediate: true })
watch(xIndex, x => { metrics.value = metrics.value.filter(i => i !== x) })
watch([csvText, xIndex, metrics, chartTitle, chartType], () => {
  generation++
  chart.value = null
  chartInput.value = null
  chartLoading.value = false
  csvError.value = ''
})
const issues = computed(() => {
  const t = table.value
  if (t.error) return t.error
  const x = xIndex.value
  const bad = t.rows.findIndex(r => !r[x] || r[x].length > 120)
  if (bad !== -1) return '第 ' + (bad + 2) + ' 行类别为空或过长。'
  for (const i of metrics.value) {
    const row = t.rows.findIndex(r => !validNumber(r[i]))
    if (row !== -1) return '第 ' + (row + 2) + ' 行「' + t.columns[i] + '」含空值、非数值或单位。'
  }
  if (!metrics.value.length || metrics.value.length > 8) return '请选择 1 至 8 个数值指标。'
  if (chartType.value.startsWith('radar')) {
    if (metrics.value.length < 3) return '雷达图请选择至少 3 个指标。'
    if (t.rows.length > 20) return '雷达图最多绘制 20 组，请先筛选数据。'
    if (t.rows.some(r => metrics.value.some(i => Number(r[i].replaceAll(',', '')) < 0)))
      return '雷达图不支持负值，请改用折线图或柱状图。'
  }
  return ''
})
async function readFile(file?: File) {
  dragging.value = false
  if (!file) return
  const ticket = ++fileRead
  try {
    if (!/\.csv$/i.test(file.name)) throw new Error('请选择 .csv 文件。')
    if (file.size > 800000) throw new Error('文件过大，请先筛选至 200 行、20 万字符以内。')
    const bytes = await file.arrayBuffer()
    if (ticket !== fileRead) return
    let data: string
    try { data = new TextDecoder('utf-8', { fatal: true }).decode(bytes) }
    catch { data = new TextDecoder('gb18030', { fatal: true }).decode(bytes) }
    if (data.includes('\0')) throw new Error('请将文件另存为 UTF-8 CSV。')
    csvText.value = data
    sourceFile.value = file.name
    chartTitle.value = file.name.replace(/\.csv$/i, '').slice(0, 120)
    csvError.value = ''
  } catch (err) {
    if (ticket === fileRead) {
      csvText.value = ''
      sourceFile.value = ''
      await Promise.resolve()
      csvError.value = errorMessage(err)
    }
  }
  finally { if (fileInput.value) fileInput.value.value = '' }
}
function example() {
  fileRead++
  sourceFile.value = ''
  csvText.value = SAMPLE_CSV
  chartTitle.value = 'Model quality'
  csvError.value = ''
}
async function generateChart() {
  if (issues.value || chartLoading.value) return
  const ticket = ++generation
  const input = { csv: selectColumns(table.value, [xIndex.value, ...metrics.value]),
    title: chartTitle.value.trim() || 'Figure', kind: chartType.value }
  chartLoading.value = true
  csvError.value = ''
  try {
    const result = await api.chart(input.csv, input.title, input.kind)
    if (ticket !== generation) return
    chart.value = result
    scriptKind.value = 'py'
    chartInput.value = input
    showTable.value = false
  } catch (err) {
    if (ticket === generation) csvError.value = errorMessage(err)
  } finally { if (ticket === generation) chartLoading.value = false }
}

function saveFile(blob: Blob, filename: string): void {
  const url = URL.createObjectURL(blob)
  const link = document.createElement('a')
  link.href = url
  link.download = filename
  link.click()
  setTimeout(() => URL.revokeObjectURL(url), 1000)
}

function downloadChartSource() {
  saveFile(new Blob([scriptCode.value], { type: 'text/plain;charset=utf-8' }), 'figure.' + scriptKind.value)
}

function downloadCode(): void {
  if (!figure.value) return
  const extensions: Record<string, string> = { mermaid: 'mmd', graphviz: 'dot', tikz: 'tex', matplotlib: 'py' }
  saveFile(new Blob([figure.value.code], { type: 'text/plain;charset=utf-8' }), `figure.${extensions[figure.value.format] ?? 'txt'}`)
}

async function exportChart(format: string): Promise<void> {
  if (!chartInput.value || exporting.value) return
  exporting.value = true
  try {
    const input = chartInput.value
    saveFile(await api.exportChart(input.csv, input.title, input.kind, format), `figure.${format}`)
  } catch (error) { csvError.value = errorMessage(error) }
  finally { exporting.value = false }
}

function openCitation(citation: Citation): void {
  void router.push({
    path: `/reader/${citation.paper_id}`,
    query: { page: String(citation.page), block: citation.block_id },
  })
}
</script>

<template>
  <section>
    <header class="page-head">
      <div>
        <h1 class="page-title">写作</h1>
        <p class="page-meta">
          大纲、图脚本、CSV 出图；References 只从书架取
        </p>
      </div>
      <span class="tag">引用来自书架</span>
    </header>

    <p v-if="failure" role="alert" class="error-line">{{ failure }}</p>

    <div class="writing-grid">
      <div class="stack">
        <div class="panel">
          <div class="panel-head">
            <span class="panel-title">从想法到大纲</span>
            <span class="mono faint">引用来自已选论文</span>
          </div>
          <div class="panel-body stack">
            <ScopeDetails />
            <textarea
              aria-label="研究想法"
              v-model="idea"
              class="textarea"
              rows="4"
              placeholder="例如：把 citation graph 的 PageRank 用作 RAG 重排信号，验证是否降低跨文献问答的幻觉率。"
            ></textarea>
            <button class="btn" type="button" :disabled="outlineLoading || !papers.selectedIds.length" @click="generateOutline">
              {{ outlineLoading ? '生成中…' : '生成大纲' }}
            </button>
          </div>
        </div>

        <div v-if="outline" class="panel">
          <div class="panel-head">
            <span class="panel-title">{{ outline.title }}</span>
            <span class="mono faint">{{ outline.sections.length }} 节</span>
          </div>
          <div class="panel-body stack">
            <section
              v-for="section in outline.sections"
              :key="section.heading"
              class="outline-section"
            >
              <h2 class="outline-heading">{{ section.heading }}</h2>
              <p class="outline-intent">{{ section.intent }}</p>
              <div v-if="section.citations.length" class="citation-list">
                <CitationChip
                  v-for="citation in section.citations.slice(0, 3)"
                  :key="`${citation.paper_id}-${citation.block_id}`"
                  :citation="citation"
                  @select="openCitation"
                />
              </div>
            </section>
            <div class="hairline"></div>
            <div>
              <h3 class="outline-heading">References</h3>
              <ol class="reference-list">
                <li v-for="reference in outline.references.slice(0, 30)" :key="reference.id">
                  {{ reference.title ?? reference.raw ?? '未命名条目' }}
                  <span v-if="reference.year" class="faint">({{ reference.year }})</span>
                </li>
              </ol>
            </div>
          </div>
        </div>
      </div>

      <div class="stack">
        <div class="panel">
          <div class="panel-head">
            <span class="panel-title">拓扑图脚本</span>
            <span class="mono faint">{{ figureKind }}</span>
          </div>
          <div class="panel-body stack">
            <select v-model="figureKind" class="select" aria-label="图形类型">
              <option value="mermaid">Mermaid</option>
              <option value="graphviz">Graphviz</option>
              <option value="tikz">TikZ</option>
              <option value="matplotlib">Matplotlib 脚本</option>
            </select>
            <textarea aria-label="图形结构描述" v-model="figureSpec" class="textarea" rows="3"></textarea>
            <button class="btn btn-ghost" type="button" :disabled="figureLoading" @click="generateFigure">
              {{ figureLoading ? '生成中…' : '生成图脚本' }}
            </button>
            <MermaidBlock
              v-if="figure && figure.format === 'mermaid'"
              :code="figure.code"
            />
            <pre v-else-if="figure" class="code-block">{{ figure.code }}</pre>
            <button v-if="figure" class="btn btn-ghost btn-small" @click="downloadCode">下载脚本</button>
          </div>
        </div>

        <div class="panel">
          <div class="panel-head">
            <span class="panel-title">CSV 出图</span>
            <span class="mono muted">预览 · 制图 · 源码</span>
          </div>
          <div class="panel-body stack">
            <button class="csv-drop" type="button" :class="{ over: dragging }"
              @click="fileInput?.click()" @dragover.prevent="dragging = true"
              @dragleave="dragging = false" @drop.prevent="readFile($event.dataTransfer?.files[0])">
              <strong>{{ sourceFile || '选择或拖入 CSV 文件' }}</strong>
              <span>UTF-8 / GB18030 · 最多 200 行 · 仅提交选中的列</span>
            </button>
            <input hidden ref="fileInput" type="file" accept=".csv,text/csv" aria-label="上传 CSV"
              @change="readFile(fileInput?.files?.[0])" />
            <details class="raw-csv">
              <summary>粘贴或编辑原始数据</summary>
              <textarea v-model="csvText" class="textarea code-textarea" rows="6" aria-label="CSV 原始数据"
                @input="sourceFile = ''; fileRead++"></textarea>
            </details>
            <template v-if="!table.error">
              <div class="row"><strong>{{ table.rows.length }} 行 · {{ table.columns.length }} 列</strong>
                <span class="muted">预览前 {{ Math.min(4,table.rows.length) }} 行</span>
              </div>
              <div class="table-wrap panel">
                <table class="table" aria-label="数据预览">
                  <thead><tr><th v-for="c in table.columns" :key="c">{{ c }}</th></tr></thead>
                  <tbody><tr v-for="(row, i) in table.rows.slice(0,4)" :key="i">
                    <td v-for="(value, j) in row" :key="j">{{ value || '（空）' }}</td>
                  </tr></tbody>
                </table>
              </div>
              <label>横轴 / 类别
                <select v-model="xIndex" class="select" aria-label="横轴 / 类别">
                  <option v-for="(col,i) in table.columns" :key="i" :value="i">{{ col }}</option>
                </select>
              </label>
              <fieldset class="metric-list"><legend>纵轴 / 指标</legend>
                <template v-for="(col,i) in table.columns" :key="i">
                  <label v-if="i !== xIndex">
                    <input type="checkbox" v-model="metrics" :value="i" />{{ col }}
                    <span v-if="!table.numeric.includes(i)">（含非数值）</span>
                  </label>
                </template>
              </fieldset>
            </template>
            <p class="muted">生成图注时，模型可收到图标题、指标概况和首末行。请勿提交敏感数据。</p>
            <input v-model="chartTitle" class="input" aria-label="图标题" placeholder="图标题" maxlength="180" />
            <select v-model="chartType" class="select" aria-label="图表类型">
              <option value="line">折线图</option>
              <option value="bar">柱状图</option>
              <option value="radar">雷达图</option>
              <option value="radar3d">三维雷达图</option>
            </select>
            <p v-if="issues || csvError" role="alert" class="error-line">{{ csvError || issues }}</p>
            <div class="row">
              <button class="btn" type="button" :disabled="chartLoading || !!issues" @click="generateChart">
                {{ chartLoading ? '生成中…' : '生成图表' }}
              </button>
              <button class="btn btn-ghost btn-small" type="button" @click="example">
                载入示例
              </button>
            </div>

            <template v-if="chart">
              <img v-if="chart.preview_png" :src="`data:image/png;base64,${chart.preview_png}`" alt="三维雷达图" style="max-width:100%;height:auto" />
              <ChartPreview v-else :option="chart.option" />
              <p class="caption">{{ chart.caption }}</p>
              <div class="row">
                <button v-for="format in ['png', 'svg', 'pdf']" :key="format" class="btn btn-ghost btn-small" :disabled="exporting" @click="exportChart(format)">导出 {{ format.toUpperCase() }}</button>
              </div>
              <p class="muted">PNG 为 300 DPI。折线和柱状图导出时分指标展示，雷达图按列最大绝对值归一化。</p>
              <div v-if="scriptCode" class="source-panel stack">
                <strong>复现图表</strong>
                <div class="row">
                  <select class="select" v-model="scriptKind" aria-label="绘图脚本格式">
                    <option v-for="(_, ext) in chart.scripts" :key="ext" :value="ext">{{ scriptNames[ext] }}</option>
                  </select>
                  <button type="button" class="btn btn-small" @click="downloadChartSource">下载 .{{ scriptKind }}</button>
                </div>
                <details><summary>查看源码</summary><pre class="code-block">{{ scriptCode }}</pre></details>
                <MermaidBlock v-if="scriptKind === 'mmd'" :code="scriptCode" />
                <span class="muted" v-if="scriptKind === 'tex'">使用 XeLaTeX 编译，需安装 ctex 与 PGFPlots。</span>
                <span class="muted" v-else-if="scriptKind === 'py'">脚本内嵌所选数据，需 Python 3.11+ 和 Matplotlib。中文标签需本地中文字体。</span>
              </div>
              <button class="btn btn-ghost btn-small" type="button" @click="showTable = !showTable">
                {{ showTable ? '隐藏数据表' : '查看数据表' }}
              </button>
              <div v-if="showTable" class="table-wrap panel">
                <table class="table">
                  <thead>
                    <tr>
                      <th v-for="column in chart.columns" :key="column">{{ column }}</th>
                    </tr>
                  </thead>
                  <tbody>
                    <tr v-for="(row, index) in chart.rows" :key="index">
                      <td v-for="column in chart.columns" :key="column" class="mono">
                        {{ row[column] }}
                      </td>
                    </tr>
                  </tbody>
                </table>
              </div>
            </template>
          </div>
        </div>
      </div>
    </div>
  </section>
</template>

<style scoped>
.csv-drop, .source-panel, .metric-list {
  min-width: 0; padding: 14px; border: 1px solid var(--rule); background: var(--paper); font-size: 13px;
}
.csv-drop { display: grid; gap: 6px; border-style: dashed; padding: 22px; overflow-wrap: anywhere; }
.csv-drop span, .metric-list span { color: var(--ink-2); font-size: 12px; }
.csv-drop:hover, .csv-drop.over { background: var(--paper-2); border-color: var(--petrol); }
.metric-list { display: flex; flex-wrap: wrap; gap: 10px; }
.metric-list label { display: flex; align-items: center; gap: 4px; overflow-wrap: anywhere; }
.source-panel select { width: auto; flex: 1; }
.source-panel pre { max-height: 300px; overflow: auto; overflow-wrap: anywhere; }
.table-wrap { max-width: 100%; }
.table th { color: var(--ink-2); font-size: 12px; }
summary { cursor: pointer; color: var(--petrol); font-size: 13px; }

.error-line {
  margin-bottom: 12px;
  color: var(--oxblood);
  font-size: 13px;
}

.writing-grid {
  display: grid;
  grid-template-columns: minmax(0, 1fr) minmax(0, 1fr);
  gap: 16px;
  align-items: start;
}

.outline-section {
  padding-bottom: 12px;
  border-bottom: 1px solid var(--rule-soft);
}

.outline-section:last-of-type {
  border-bottom: none;
}

.outline-heading {
  font-size: 16px;
}

.outline-intent {
  margin-top: 4px;
  color: var(--ink-2);
  font-size: 12px;
  line-height: 1.6;
}

.citation-list {
  display: flex;
  flex-direction: column;
  gap: 6px;
  margin-top: 8px;
}

.reference-list {
  margin: 8px 0 0;
  padding-left: 20px;
  color: var(--ink-2);
  font-family: var(--font-serif);
  font-size: 12px;
  line-height: 1.7;
}

.code-block,
.code-textarea {
  font-family: var(--font-mono);
  font-size: 11px;
  line-height: 1.65;
}

.code-block {
  margin: 0;
  padding: 12px;
  overflow: auto;
  border: 1px solid var(--rule-soft);
  background: var(--paper-2);
  white-space: pre-wrap;
}

.caption {
  color: var(--ink-2);
  font-family: var(--font-serif);
  font-size: 12px;
  line-height: 1.6;
}

.table-wrap {
  margin-top: 8px;
  overflow: auto;
}

@media (max-width: 1100px) {
  .writing-grid {
    grid-template-columns: 1fr;
  }
}
</style>
