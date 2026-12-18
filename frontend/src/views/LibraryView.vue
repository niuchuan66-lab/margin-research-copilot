<script setup lang="ts">
import { computed, onMounted, ref } from 'vue'
import { RouterLink, useRouter } from 'vue-router'

import StatusTag from '@/components/StatusTag.vue'
import UploadDropzone from '@/components/UploadDropzone.vue'
import { matchesPaper } from '@/lib/scope'
import { errorMessage, formatDate } from '@/lib/format'
import { usePapersStore } from '@/stores/papers'

const store = usePapersStore()
const router = useRouter()
const busy = ref(false)
const uploadBatch = ref<{ name: string; state: string; error?: string }[]>([])
const resolvingDedup = ref(false)
const notice = ref('')
const failure = ref('')

const query = ref('')
const filter = ref('')
const checked = ref<string[]>([])
const visible = computed(() => store.papers.filter(p =>
  (!filter.value || filter.value === p.status) && matchesPaper(p, query.value)))
const readable = computed(() => visible.value.filter(p => p.status === 'ready').map(p => p.id))
const selection = computed(() => store.readyPapers.filter(p => checked.value.includes(p.id)).map(p => p.id))
function useSelection(path: string) {
  store.scope = selection.value
  void router.push(path)
}

const dedup = computed(() => store.lastDedup)
const dedupTitle = computed(() => dedup.value?.candidates[0]?.title ?? '已有论文')
const dedupPercent = computed(() => Math.round((dedup.value?.similarity ?? 0) * 100))

onMounted(() => {
  void store.fetchPapers()
})

async function handleFiles(files: File[]): Promise<void> {
  if (busy.value) return
  failure.value = ''
  notice.value = ''
  if (files.length > 20) {
    failure.value = '每批最多导入 20 篇 PDF，请分批选择。'
    return
  }
  uploadBatch.value = files.map((file) => ({ name: file.name, state: '等待导入' }))
  busy.value = true
  let succeeded = 0
  try {
    for (const [index, file] of files.entries()) {
      const item = uploadBatch.value[index]
      item.state = '正在上传'
      try {
        if (!file.name.toLowerCase().endsWith('.pdf')) throw new Error('只接受 PDF 文件')
        await store.uploadAndParse(file)
        item.state = '已加入解析队列'
        succeeded += 1
      } catch (error) {
        item.state = '导入失败'
        item.error = errorMessage(error)
      }
    }
    notice.value = `已提交 ${succeeded}/${files.length} 篇论文，解析进度见下方书架。`
  } finally {
    busy.value = false
  }
}

async function parse(paperId: string): Promise<void> {
  busy.value = true
  failure.value = ''
  try {
    await store.parsePaper(paperId)
    notice.value = '已开始解析'
  } catch (error) {
    failure.value = errorMessage(error)
  } finally {
    busy.value = false
  }
}

function actionLabel(action?: string): string {
  if (action === 'replace') {
    return '用较新版本覆盖'
  }
  if (action === 'keep') {
    return '保留库中较新版本'
  }
  return '人工确认版本'
}

function openPaper(paperId: string): void {
  void router.push(`/reader/${paperId}`)
}

async function handleDedup(action: 'replace' | 'keep'): Promise<void> {
  const candidate = store.lastDedup?.candidates[0]
  if (!candidate) {
    return
  }
  if (action === 'replace') {
    const title = candidate.title ?? candidate.paper_id
    if (!window.confirm(`将删除旧版《${title}》，保留刚解析的版本。继续？`)) {
      return
    }
  }
  resolvingDedup.value = true
  failure.value = ''
  try {
    const result = await store.resolveDedup(action, candidate.paper_id)
    notice.value =
      result.action === 'replace' ? '已用新版覆盖旧版' : '已保留两个版本'
  } catch (error) {
    failure.value = errorMessage(error)
  } finally {
    resolvingDedup.value = false
  }
}
</script>

<template>
  <section>
    <header class="page-head">
      <div>
        <h1 class="page-title">书架</h1>
        <p class="page-meta">
          {{ store.papers.length }} 篇 · {{ store.readyPapers.length }} 篇可读
        </p>
      </div>
      <RouterLink class="btn btn-ghost btn-small" to="/discovery">去发现新论文</RouterLink>
    </header>

    <UploadDropzone :busy="busy" @files="handleFiles" />
    <ul v-if="uploadBatch.length" class="upload-list" aria-live="polite">
      <li v-for="(item, index) in uploadBatch" :key="index">
        <span>{{ item.name }}</span>
        <span :class="{ 'error-line': item.error }">{{ item.state }}{{ item.error ? `：${item.error}` : '' }}</span>
      </li>
    </ul>

    <p role="status" v-if="notice" class="notice-line">{{ notice }}</p>
    <p role="alert" v-if="failure" class="error-line">{{ failure }}</p>

    <div v-if="dedup?.is_duplicate" class="dedup">
      <div>
        <strong>检测到重复论文</strong>
        <p class="muted">
          与《{{ dedupTitle }}》相似度 {{ dedupPercent }}%。建议：{{ actionLabel(dedup.action) }}。
        </p>
      </div>
      <div class="dedup-actions">
        <button
          class="btn btn-small"
          type="button"
          :disabled="resolvingDedup"
          @click="handleDedup('replace')"
        >
          用新版覆盖
        </button>
        <button
          class="btn btn-ghost btn-small"
          type="button"
          :disabled="resolvingDedup"
          @click="handleDedup('keep')"
        >
          保留两者
        </button>
        <button
          class="btn btn-ghost btn-small"
          type="button"
          :disabled="resolvingDedup"
          @click="store.dismissDedup()"
        >
          稍后处理
        </button>
      </div>
    </div>

    <div v-if="store.error" class="row error-line" role="alert">
      <span>书架更新失败，{{ store.error }}{{ store.papers.length ? '。当前显示上次结果。' : '' }}</span>
      <button class="btn btn-small" :disabled="store.loading" @click="store.fetchPapers()">重新加载</button>
    </div>
    <div v-if="store.papers.length" class="shelf-tools row">
      <input type="search" v-model="query" class="input" aria-label="搜索书架" placeholder="搜索标题、文件名、版本或解析器" />
      <select v-model="filter" class="select" aria-label="筛选解析状态">
        <option value="">全部状态</option>
        <option value="ready">可阅读</option>
        <option value="parsing">解析中</option>
        <option value="uploaded">待解析</option>
        <option value="failed">解析失败</option>
      </select>
      <span class="muted" role="status">匹配 {{ visible.length }} 篇</span>
      <button class="btn btn-ghost btn-small" :disabled="!readable.length" @click="checked = [...new Set([...selection, ...readable])]">选中匹配的可读论文</button>
    </div>
    <div v-if="selection.length" class="batch row">
      <strong>已选 {{ selection.length }} 篇</strong>
      <button class="btn btn-small" @click="useSelection('/chat')">对比问答</button>
      <button class="btn btn-small btn-ghost" @click="useSelection('/graph')">引用图谱</button>
      <button class="btn btn-small btn-ghost" @click="useSelection('/writing')">生成大纲</button>
      <button class="btn btn-small btn-ghost" @click="checked = []">清空选择</button>
    </div>
    <div v-if="store.loading && !store.papers.length" class="empty" role="status">正在读取书架…</div>
    <p v-else-if="!store.papers.length && !store.error" class="empty-hint">
      书架是空的。解析、问答、图谱都会从这一篇 PDF 开始。
    </p>
    <div v-else-if="store.papers.length && !visible.length" class="empty">
      <p>没有符合条件的论文。<button class="btn btn-small btn-ghost" @click="filter = ''; query = ''">重置筛选</button></p>
    </div>
    <div v-else-if="visible.length" class="table-wrap panel">
      <table class="table">
        <thead>
          <tr>
            <th>选择</th>
            <th>论文</th>
            <th>状态</th>
            <th>页数</th>
            <th>解析器</th>
            <th>加入时间</th>
            <th>操作</th>
          </tr>
        </thead>
        <tbody>
          <tr v-for="paper in visible" :key="paper.id" :class="{ chosen: selection.includes(paper.id) }">
            <td><input type="checkbox" :aria-label="'选择 ' + paper.filename" v-model="checked" :value="paper.id" :disabled="paper.status !== 'ready'" /></td>
            <td>
              <div class="paper-title">{{ paper.title ?? paper.filename }}</div>
              <div class="mono faint">{{ paper.filename }}</div>
            </td>
            <td>
              <div class="status-cell">
                <StatusTag :status="paper.status" />
                <p v-for="warning in paper.warnings ?? []" :key="warning" class="parse-warning">
                  {{ warning }}
                </p>
                <div
                  v-if="store.jobFor(paper.id) && store.jobFor(paper.id)?.status !== 'done'"
                  class="job"
                >
                  <div class="job-line mono">
                    {{ store.jobFor(paper.id)?.stage }} ·
                    {{ store.jobFor(paper.id)?.percent }}%
                  </div>
                  <div class="progress" role="progressbar" aria-label="解析进度" :aria-valuenow="store.jobFor(paper.id)?.percent">
                    <span :style="{ width: `${store.jobFor(paper.id)?.percent ?? 0}%` }"></span>
                  </div>
                  <div class="faint job-message">{{ store.jobFor(paper.id)?.message }}</div>
                </div>
              </div>
            </td>
            <td class="mono" data-label="页数">{{ paper.pages || '—' }}</td>
            <td class="mono" data-label="解析">{{ paper.parse_engine ?? '—' }}</td>
            <td class="mono" data-label="加入">{{ formatDate(paper.created_at) }}</td>
            <td>
              <button
                v-if="paper.status === 'ready'"
                class="btn btn-small"
                type="button"
                :aria-label="'阅读 ' + paper.filename"
                @click="openPaper(paper.id)"
              >
                阅读
              </button>
              <button
                v-else
                class="btn btn-ghost btn-small"
                type="button"
                :disabled="busy || paper.status === 'parsing' || store.isParsing(paper.id)"
                @click="parse(paper.id)"
              >
                解析
              </button>
            </td>
          </tr>
        </tbody>
      </table>
    </div>
  </section>
</template>

<style scoped>
.shelf-tools, .batch { margin-top: 16px; flex-wrap: wrap; font-size: 13px; }
.shelf-tools .input { flex: 1 1 260px; }
.shelf-tools select { width: auto; }
.batch { background: var(--paper-2); padding: 10px 14px; border-left: 3px solid var(--petrol); }
.chosen { background: #edf5f2; }
input[type=checkbox] { width: 17px; height: 17px; cursor: pointer; accent-color: var(--petrol); }

.upload-list { margin: 12px 0; padding: 0; list-style: none; font-size: 12px; }
.upload-list li { display: flex; justify-content: space-between; gap: 16px; padding: 4px 0; }
.parse-warning { max-width: 260px; color: var(--oxblood); font-size: 12px; }

.notice-line {
  margin-top: 10px;
  color: var(--petrol);
  font-size: 13px;
}

.error-line {
  margin-top: 10px;
  color: var(--oxblood);
  font-size: 13px;
}

.dedup {
  display: flex;
  align-items: flex-start;
  justify-content: space-between;
  gap: 16px;
  margin-top: 16px;
  padding: 12px 14px;
  border: 1px solid rgba(122, 46, 53, 0.35);
  border-left: 3px solid var(--oxblood);
  background: rgba(122, 46, 53, 0.04);
}

.dedup strong {
  font-family: var(--font-serif);
  font-size: 15px;
}

.dedup p {
  margin-top: 3px;
  font-size: 13px;
}

.dedup-actions {
  display: flex;
  flex-wrap: wrap;
  justify-content: flex-end;
  gap: 6px;
}

.table-wrap {
  margin-top: 20px;
  overflow: auto;
}

.empty-hint {
  margin-top: 16px;
  color: var(--ink-3);
  font-size: 13px;
}

.paper-title {
  max-width: 520px;
  font-family: var(--font-serif);
  font-size: 15px;
}

.status-cell {
  display: flex;
  align-items: flex-start;
  flex-direction: column;
  gap: 6px;
  min-width: 150px;
}

.job {
  width: 100%;
  display: flex;
  flex-direction: column;
  gap: 3px;
}

.job-line {
  color: var(--ink-3);
  font-size: 10px;
}

.progress {
  height: 4px;
  overflow: hidden;
  border-radius: 2px;
  background: var(--rule-soft);
}

.progress span {
  display: block;
  height: 100%;
  background: var(--petrol);
  transition: width 240ms ease;
}

.job-message {
  font-size: 11px;
  line-height: 1.4;
}
@media (min-width: 1151px) {
  .table td:nth-child(2) { max-width: 450px; overflow-wrap: anywhere; }
  .table td[data-label] { white-space: nowrap; }
  .status-cell { min-width: 78px; }
}
@media (max-width: 1150px) {
  .table, tbody { display: block; }
  thead { position: absolute; width: 1px; height: 1px; clip-path: inset(50%); overflow: hidden; }
  .table tr {
    display: grid;
    grid-template-columns: 26px minmax(0,1fr) auto;
    gap: 7px 8px;
    align-items: center;
    padding: 13px 10px;
    border-bottom: 1px solid var(--rule);
  }
  .table td { border: 0; padding: 0; min-width: 0; overflow-wrap: anywhere; }
  td:nth-child(1) { grid-column: 1; grid-row: 1; }
  td:nth-child(2) { grid-column: 2 / 4; grid-row: 1; }
  td:nth-child(3) { grid-column: 2; grid-row: 2; }
  td:nth-child(7) { grid-column: 3; grid-row: 2; }
  td[data-label] { grid-column: 2 / 4; color: var(--ink-2); }
  td[data-label]::before { content: attr(data-label) "  "; font-family: var(--font-sans); }
  .status-cell { align-items: flex-start; min-width: 0; }
  .paper-title { font-size: 16px; line-height: 1.35; margin-bottom: 4px; }
  .dedup, .upload-list li { flex-wrap: wrap; }
}
@media (max-width: 680px) {
  .shelf-tools .input { flex-basis: 100%; }
  .shelf-tools { gap: 8px; }
  .shelf-tools button { margin-left: auto; flex-shrink: 0; }
}
</style>
