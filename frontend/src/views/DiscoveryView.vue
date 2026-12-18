<script setup lang="ts">
import { onMounted, ref } from 'vue'

import { api } from '@/api/endpoints'
import { errorMessage } from '@/lib/format'
import { usePapersStore } from '@/stores/papers'
import type { DiscoveryHit, TopicSubscription, ReferenceResolution } from '@/types'

const papers = usePapersStore()
const query = ref('retrieval augmented generation')
const source = ref<'arxiv' | 'openalex'>('arxiv')
const hits = ref<DiscoveryHit[]>([])
const loading = ref(false)
const failure = ref('')
const notice = ref('')
const subscriptions = ref<TopicSubscription[]>([])
const intervalHours = ref(24)
const referencePaper = ref('')
const referenceResults = ref<ReferenceResolution[]>([])
const importing = ref<Record<string, boolean>>({})
const votes = ref<Record<string, number>>({})
let userId = ''
try {
  const stored = localStorage.getItem('margin-discovery-user') ?? ''
  userId = /^[A-Za-z0-9_-]{1,64}$/.test(stored) ? stored : crypto.randomUUID()
  localStorage.setItem('margin-discovery-user', userId)
} catch {
  userId = Array.from(crypto.getRandomValues(new Uint8Array(16)), b => b.toString(16).padStart(2, '0')).join('')
  notice.value = '浏览器禁用了本地存储，重新进入此页后无法恢复追踪记录。'
}
const searched = ref(false)

onMounted(async () => {
  await papers.fetchPapers()
  referencePaper.value = papers.readyPapers[0]?.id ?? ''
  try { subscriptions.value = await api.subscriptions(userId) }
  catch (error) { failure.value = errorMessage(error) }
})

async function search(): Promise<void> {
  if (!query.value.trim()) {
    return
  }
  loading.value = true
  failure.value = ''
  try {
    searched.value = true
    hits.value = []
    referenceResults.value = []
    hits.value = await api.discovery(query.value.trim(), source.value, 10)
  } catch (error) {
    failure.value = errorMessage(error)
  } finally {
    loading.value = false
  }
}

async function recommend(): Promise<void> {
  const ids = papers.readyPapers.map((paper) => paper.id)
  if (!ids.length) {
    failure.value = '书架里还没有已解析的论文，先上传几篇再做推荐。'
    return
  }
  loading.value = true
  failure.value = ''
  try {
    searched.value = true
    hits.value = []
    referenceResults.value = []
    hits.value = await api.recommend(ids, 8, userId)
  } catch (error) {
    failure.value = errorMessage(error)
  } finally {
    loading.value = false
  }
}

async function importHit(hit: DiscoveryHit): Promise<void> {
  importing.value[hit.title] = true
  failure.value = ''
  try {
    const result = await api.importDiscovery(hit)
    notice.value = result.summary
    await papers.fetchPapers()
  } catch (error) { failure.value = errorMessage(error) }
  finally { importing.value[hit.title] = false }
}

async function vote(hit: DiscoveryHit, value: number): Promise<void> {
  const next = votes.value[hit.title] === value ? 0 : value
  try { await api.discoveryFeedback(userId, hit.title, next); votes.value[hit.title] = next }
  catch (error) { failure.value = errorMessage(error) }
}

async function subscribe(): Promise<void> {
  if (!query.value.trim()) return
  try {
    await api.subscribeTopic(userId, query.value.trim(), intervalHours.value)
    subscriptions.value = await api.subscriptions(userId)
    notice.value = '已追踪此主题，将按周期更新，也可立即刷新。'
  } catch (error) { failure.value = errorMessage(error) }
}

async function refreshTopic(item: TopicSubscription): Promise<void> {
  loading.value = true
  failure.value = ''
  searched.value = true
  try {
    const result = await api.refreshTopic(item.id, userId)
    subscriptions.value = subscriptions.value.map(s => s.id === result.id ? result : s)
    hits.value = result.results
    if (result.error) failure.value = result.error
  } catch (error) { failure.value = errorMessage(error) }
  finally { loading.value = false }
}

async function cancelTopic(id: string): Promise<void> {
  try { await api.deleteTopic(id, userId); subscriptions.value = subscriptions.value.filter(s => s.id !== id) }
  catch (error) { failure.value = errorMessage(error) }
}

async function resolveReferences(): Promise<void> {
  if (!referencePaper.value) return
  loading.value = true
  failure.value = ''
  try {
    searched.value = true
    const result = await api.resolveReferences(referencePaper.value)
    referenceResults.value = result.items
    hits.value = result.items.flatMap(r => r.hit ? [r.hit] : [])
    notice.value = `已按正文引用依据筛选，暂不下钻 ${result.filtered_without_body_evidence} 条未定位到正文引用的文献。`
  } catch (error) { failure.value = errorMessage(error) }
  finally { loading.value = false }
}
</script>

<template>
  <section>
    <header class="page-head">
      <div>
        <h1 class="page-title">发现</h1>
        <p class="page-meta">检索、参考文献下钻、主题追踪与个性化推荐</p>
      </div>
      <button
        class="btn btn-ghost btn-small"
        type="button"
        :disabled="loading"
        @click="recommend"
      >
        按书架推荐
      </button>
    </header>

    <form class="search-bar panel" @submit.prevent="search">
      <input aria-label="检索主题、论文名或关键词" v-model="query" class="input" placeholder="主题、论文名或关键词" />
      <select v-model="source" class="select source-select" aria-label="数据源">
        <option value="arxiv">arXiv</option>
        <option value="openalex">OpenAlex</option>
      </select>
      <button class="btn" type="submit" :disabled="loading || !query.trim()">
        {{ loading ? '检索中…' : '检索' }}
      </button>
    </form>

    <div class="panel discovery-controls stack">
      <div class="row">
        <select v-model="intervalHours" class="select" aria-label="追踪周期">
          <option :value="12">每 12 小时</option><option :value="24">每天</option><option :value="48">每两天</option>
        </select>
        <button class="btn btn-ghost btn-small" @click="subscribe">追踪当前主题</button>
        <select v-model="referencePaper" class="select reference-select" aria-label="参考文献来源论文">
          <option value="">选择来源论文</option>
          <option v-for="paper in papers.readyPapers" :key="paper.id" :value="paper.id">{{ paper.title ?? paper.filename }}{{ paper.title ? " · " + paper.filename : "" }}</option>
        </select>
        <button class="btn btn-ghost btn-small" :disabled="loading || !referencePaper" @click="resolveReferences">从参考文献检索</button>
      </div>
      <div v-for="item in subscriptions" :key="item.id" class="row tracked-topic">
        <strong>{{ item.query }}</strong><span class="faint">每 {{ item.interval_hours }} 小时 · {{ item.results.length }} 条结果</span>
        <button class="btn btn-ghost btn-small" :disabled="loading" @click="refreshTopic(item)">立即刷新</button>
        <button class="btn btn-ghost btn-small" @click="hits = item.results; searched = true; failure = item.error ?? ''">查看结果</button>
        <button class="btn btn-ghost btn-small" @click="cancelTopic(item.id)">取消追踪</button>
      </div>
      <details v-if="referenceResults.length"><summary>参考文献匹配详情</summary>
        <p v-for="item in referenceResults" :key="item.index">[{{ item.label ?? item.index }}] {{ item.title }} · 正文提及 {{ item.body_mentions }} 处 · {{ item.status === 'resolved' ? '已匹配' : '待核对或暂不可用' }}</p>
      </details>
    </div>
    <p v-if="notice" class="faint" role="status">{{ notice }}</p>

    <p v-if="failure" role="alert" class="error-line">{{ failure }}</p>
    <div v-if="loading" role="status" class="empty">正在检索学术源…</div>
    <div v-else-if="!hits.length && !failure && searched" class="empty" role="status">未找到匹配的论文，请尝试其他关键词或切换学术源。</div>
    <div v-else-if="!hits.length && !failure" class="empty">
      <div>
        <p class="empty-title">输入一个主题开始</p>
        <p class="muted">找到论文后可直接入库；喜欢或不感兴趣的反馈会用于后续推荐。</p>
      </div>
    </div>

    <div v-else class="hit-list">
      <article v-for="hit in hits" :key="`${hit.source}-${hit.title}`" class="hit panel">
        <div class="hit-head">
          <h2 class="hit-title">{{ hit.title }}</h2>
          <span class="tag">{{ hit.source }}</span>
        </div>
        <p class="hit-meta mono">
          {{ hit.authors.slice(0, 4).join('、') || '作者未明确' }} ·
          {{ hit.year ?? '年份未明确' }}
        </p>
        <p v-if="hit.abstract" class="hit-abstract">{{ hit.abstract }}</p>
        <div class="hit-actions">
          <button class="btn btn-small" :disabled="importing[hit.title]" @click="importHit(hit)">{{ importing[hit.title] ? '入库中…' : '下载并入库' }}</button>
          <button class="btn btn-ghost btn-small" :aria-pressed="votes[hit.title] === 1" @click="vote(hit, 1)">喜欢</button>
          <button class="btn btn-ghost btn-small" :aria-pressed="votes[hit.title] === -1" @click="vote(hit, -1)">不感兴趣</button>
          <a v-if="hit.url" class="btn btn-ghost btn-small" :href="hit.url" target="_blank" rel="noreferrer">
            打开原文
          </a>
          <a v-if="hit.github_url" class="btn btn-ghost btn-small" :href="hit.github_url" target="_blank" rel="noreferrer">
            GitHub
          </a>
          <span v-if="hit.reason" class="faint mono">{{ hit.reason }}</span>
        </div>
      </article>
    </div>
  </section>
</template>

<style scoped>
.discovery-controls{padding:12px;margin-top:12px}.discovery-controls .row{flex-wrap:wrap;gap:8px}.reference-select{max-width:380px}.tracked-topic{border-top:1px solid var(--line);padding-top:8px}
.search-bar {
  display: grid;
  grid-template-columns: minmax(0, 1fr) 140px auto;
  gap: 8px;
  padding: 10px;
}

.source-select {
  width: 100%;
}

.error-line {
  margin-top: 12px;
  color: var(--oxblood);
  font-size: 13px;
}

.hit-list {
  display: flex;
  flex-direction: column;
  gap: 12px;
  margin-top: 18px;
}

.hit {
  padding: 16px;
}

.hit-head {
  display: flex;
  align-items: flex-start;
  justify-content: space-between;
  gap: 12px;
}

.hit-title {
  font-size: 19px;
  line-height: 1.35;
}

.hit-meta {
  margin-top: 5px;
  color: var(--ink-3);
}

.hit-abstract {
  margin-top: 10px;
  color: var(--ink-2);
  font-family: var(--font-serif);
  font-size: 13px;
  line-height: 1.7;
}

.hit-actions {
  display: flex;
  align-items: center;
  gap: 8px;
  margin-top: 12px;
}

@media (max-width: 700px) {
  .search-bar {
    grid-template-columns: 1fr;
  }
}
</style>
