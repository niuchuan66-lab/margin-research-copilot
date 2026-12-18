<script setup lang="ts">
import { computed, onMounted, ref, shallowRef, watch } from 'vue'
import { RouterLink } from 'vue-router'

import ScopeDetails from '@/components/ScopeDetails.vue'
import GraphCanvas from '@/components/GraphCanvas.vue'
import { api } from '@/api/endpoints'
import { neighborhood } from '@/lib/graph'
import { errorMessage } from '@/lib/format'
import { usePapersStore } from '@/stores/papers'
import type { FutureWorkItem, GraphResponse } from '@/types'

const papers = usePapersStore()
const graph = shallowRef<GraphResponse | null>(null)
const builtIds = ref('')
const stale = computed(() => !!graph.value && builtIds.value !== papers.selectedIds.join(','))
const focus = ref('')
const query = ref('')
const canvas = ref<InstanceType<typeof GraphCanvas>>()
const localOnly = ref(false)
const available = computed(() => graph.value?.nodes.filter(n => !localOnly.value || !n.id.startsWith('ref:')) ?? [])
const matches = computed(() => available.value.filter(n => n.title.toLowerCase().includes(query.value.trim().toLowerCase())))
const selected = computed(() => available.value.find(n => n.id === focus.value))
const connections = computed(() => {
  const edges = graph.value?.edges ?? []
  return neighborhood(available.value, localOnly.value
    ? edges.filter(e => !e.target.startsWith('ref:') && !e.source.startsWith('ref:')) : edges, focus.value)
})
function inspect(id = '') {
  focus.value = id
  query.value = ''
  if (id.startsWith('ref:')) localOnly.value = false
}
watch(localOnly, enabled => {
  if (enabled && focus.value.startsWith('ref:')) inspect()
})
const survey = ref('')
const futureWork = ref<FutureWorkItem[]>([])
const loading = ref(false)
const surveying = ref(false)
const validated = ref(false)
const checked = ref(false)
const futureLoading = ref(false)
const hideAddressed = ref(true)
const visibleFutureWork = computed(() => futureWork.value.filter(item => !hideAddressed.value || item.validation_status !== 'addressed'))
const directionLabels: Record<string, string> = {
  not_checked: '尚未核查后续研究', addressed: '已有后续解决证据', partial: '已有部分进展',
  unconfirmed: '未发现直接解决证据', unavailable: '暂无法核查',
}
const failure = ref('')

const cornerstones = computed(
  () =>
    graph.value?.nodes
      .filter((node) => node.is_cornerstone)
      .sort((left, right) => right.centrality - left.centrality) ?? [],
)

onMounted(() => {
  void papers.fetchPapers()
})

async function build(): Promise<void> {
  const ids = papers.selectedIds
  if (!ids.length) {
    failure.value = '书架里还没有已解析的论文。'
    return
  }
  loading.value = true
  failure.value = ''
  try {
    graph.value = await api.buildGraph(ids)
    builtIds.value = ids.join(',')
    inspect()
    localOnly.value = false
    checked.value = false
    survey.value = ''
    futureWork.value = []
  } catch (error) {
    failure.value = errorMessage(error)
  } finally {
    loading.value = false
  }
}

async function generateSurvey(): Promise<void> {
  if (!graph.value) {
    return
  }
  surveying.value = true
  failure.value = ''
  try {
    const result = await api.survey(graph.value.graph_id)
    survey.value = result.markdown
  } catch (error) {
    failure.value = errorMessage(error)
  } finally {
    surveying.value = false
  }
}

async function generateFutureWork(validate = false): Promise<void> {
  if (!graph.value) {
    return
  }
  futureLoading.value = true
  validated.value = validate
  failure.value = ''
  try {
    const result = await api.futureWork(graph.value.graph_id, validate)
    futureWork.value = result.items
    checked.value = true
  } catch (error) {
    failure.value = errorMessage(error)
  } finally {
    futureLoading.value = false
  }
}
</script>

<template>
  <section>
    <header class="page-head">
      <div>
        <h1 class="page-title">图谱</h1>
        <p class="page-meta">局部引用网络 · NetworkX PageRank · 基石节点</p>
      </div>
      <button class="btn" type="button" :disabled="loading || futureLoading || surveying || !papers.selectedIds.length" @click="build">
        {{ loading ? '计算中…' : graph ? '重新构建' : '构建图谱' }}
      </button>
    </header>

    <ScopeDetails />
    <p v-if="failure" role="alert" class="error-line">{{ failure }}</p>

    <div v-if="!graph" class="empty">
      <div>
        <p class="empty-title">把书架里的论文连起来</p>
        <p class="muted">
          解析至少一篇论文后构建图谱；引用边来自 References，未入库的引用会作为灰色节点出现。
        </p>
        <RouterLink class="btn" to="/library">去书架</RouterLink>
      </div>
    </div>

    <template v-else>
      <p v-if="stale" role="status" class="error-line">文献范围已更改。下方仍为上次结果，请重新构建图谱。</p>
      <div class="summary panel">
        <div>
          <strong>{{ graph.summary }}</strong>

        </div>
        <div class="row">
          <button class="btn btn-ghost btn-small" type="button" :disabled="stale || loading || surveying" @click="generateSurvey">
            {{ surveying ? '生成中…' : '生成综述草稿' }}
          </button>
          <button
            class="btn btn-ghost btn-small"
            type="button"
            :disabled="stale || loading || futureLoading"
            @click="generateFutureWork(false)"
          >
            {{ futureLoading && !validated ? '提取中…' : '提取未来方向' }}
          </button>
          <button class="btn btn-ghost btn-small" :disabled="stale || loading || futureLoading" @click="generateFutureWork(true)">
            {{ futureLoading && validated ? '核查中…' : '核查后续研究' }}
          </button>
        </div>
      </div>

      <div class="graph-layout">
        <div class="panel graph-panel">
          <div class="panel-head">
            <span class="panel-title">引用网络</span>
            <span class="mono faint" role="status">当前 {{ connections.nodes.length }} 个节点 · {{ connections.edges.length }} 条边</span>
          </div>
          <div class="graph-tools row">
            <input class="input" type="search" aria-label="搜索图谱节点" placeholder="搜索节点，回车聚焦首条" v-model="query"
              @keydown.enter="!$event.isComposing && matches.length && inspect(matches[0].id)" />
            <label><input type="checkbox" v-model="localOnly" /> 仅库内</label>
            <button class="btn btn-ghost btn-small" @click="inspect(); localOnly = false; canvas?.reset()">重置视图</button>
          </div>
          <div v-if="query.trim()" class="results">
            <p role="status">匹配 {{ matches.length }} 个节点</p>
            <button v-for="n in matches" :key="n.id" class="node-link" @click="inspect(n.id)">
              {{ n.title }} · {{ n.year || '年份未知' }} · 被引 {{ n.citations }}
            </button>
          </div>
          <GraphCanvas ref="canvas" :nodes="connections.nodes" :edges="connections.edges" :focus="focus" @select="inspect" />
          <p class="legend muted">箭头指向被引用的论文，红边标出基石。可拖动、缩放，或通过搜索和列表查看相邻论文。</p>
        </div>

        <aside class="panel cornerstone-panel">
          <section v-if="selected" class="node-detail stack">
            <strong role="status">{{ selected.title }}</strong>
            <p>被引 {{ selected.citations }} 次 · 中心度 {{ selected.centrality }}</p>
            <div class="row">
              <RouterLink v-if="!focus.startsWith('ref:')" class="btn btn-small" :to="'/reader/' + focus">阅读原文</RouterLink>
              <button class="btn btn-small btn-ghost" @click="inspect()">取消聚焦</button>
            </div>
            <details v-for="group in [{name:'引用了它',items:connections.citing},{name:'它引用了',items:connections.cited}]" :key="group.name">
              <summary>{{ group.name }}（{{ group.items.length }}）</summary>
              <button v-for="n in group.items" :key="n.id" class="node-link" @click="inspect(n.id)">{{ n.title }}</button>
            </details>
          </section>
          <div class="panel-head">
            <span class="panel-title">基石节点</span>
            <span class="mono faint">{{ cornerstones.length }}</span>
          </div>
          <div class="table-wrap">
            <table class="table">
              <thead>
                <tr>
                  <th>论文</th>
                  <th>被引</th>
                  <th>中心度</th>
                </tr>
              </thead>
              <tbody>
                <tr v-for="node in cornerstones" :key="node.id">
                  <td>
                    <button class="node-title node-link" @click="inspect(node.id)">{{ node.title }}</button>
                    <div class="mono faint">{{ node.year ?? '年份未明确' }}</div>
                  </td>
                  <td class="mono">{{ node.citations }}</td>
                  <td class="mono">{{ node.centrality }}</td>
                </tr>
                <tr v-if="!cornerstones.length">
                  <td colspan="3" class="faint">还没有足够的引用边。</td>
                </tr>
              </tbody>
            </table>
          </div>
        </aside>
      </div>

      <div v-if="survey" class="panel survey-panel">
        <div class="panel-head">
          <span class="panel-title">综述草稿</span>
          <span class="mono faint">需人工核对</span>
        </div>
        <pre class="survey-text">{{ survey }}</pre>
      </div>
      <p v-if="checked && !futureWork.length" class="empty" role="status">所选论文未提取到有原文支持的未来方向，可扩大范围后再试。</p>
      <div v-if="futureWork.length" class="panel survey-panel">
        <div class="panel-head">
          <span class="panel-title">未来方向</span>
          <label class="faint"><input v-model="hideAddressed" type="checkbox" /> 隐藏已有解决证据的方向</label>
        </div>
        <div class="future-list">
          <p class="faint">依据检索到的后续论文摘要核查；“未发现”仍需进一步查证。已核查 {{ futureWork.filter(i => i.checked_at).length }} 条。</p>
          <p v-if="!visibleFutureWork.length" role="status">所有方向已隐藏，取消勾选可查看核查证据。</p>
          <article v-for="item in visibleFutureWork" :key="`${item.paper_id}-${item.page}-${item.idea}`" class="future-item">
            <div class="row">
              <RouterLink :to="{path:'/reader/' + item.paper_id,query:{page:item.page}}">{{ item.paper_title ?? item.paper_id }}</RouterLink>
              <span class="mono faint">p.{{ item.page }} · {{ item.year ?? '年份未明确' }}</span>
            </div>
            <p class="muted">{{ item.evidence }}</p>
            <p class="faint">{{ directionLabels[item.validation_status ?? 'not_checked'] }}<template v-if="item.validation_reason"> · {{ item.validation_reason }}</template></p>
            <blockquote v-for="work in item.later_evidence ?? []" :key="work.title">
              <a :href="work.url ?? undefined" target="_blank" rel="noreferrer">{{ work.title }}（{{ work.year }}）</a>
              <p>{{ work.quote }}</p><small>{{ work.reason }}</small>
            </blockquote>
          </article>
        </div>
      </div>
    </template>
  </section>
</template>

<style scoped>
.summary, .row { flex-wrap: wrap; }
.cornerstone-panel th, .cornerstone-panel .mono { white-space: nowrap; }
@media(max-width: 520px) { .table td, .table th { padding: 8px 5px; } }
.graph-tools, .results, .legend, .node-detail { font-size: 13px; padding: 10px 14px; }
.graph-tools .input { flex: 1 1 180px; }
.results { max-height: 200px; overflow: auto; }
.node-detail { background: var(--paper-2); gap: 8px; overflow-wrap: anywhere; }
summary { cursor: pointer; }
.node-link { display: block; background: transparent; padding: 4px 0; text-align: left; color: var(--petrol); border: 0; text-decoration: underline; text-underline-offset: 3px; overflow-wrap: anywhere; }
.node-link:hover { color: var(--oxblood); }

.error-line {
  margin-bottom: 12px;
  color: var(--oxblood);
  font-size: 13px;
}

.summary {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 16px;
  padding: 12px 14px;
  margin-bottom: 14px;
}

.summary strong {
  font-family: var(--font-serif);
  font-weight: 600;
}

.summary p {
  margin-top: 4px;
}

.graph-layout {
  display: grid;
  grid-template-columns: minmax(0, 1fr) 340px;
  gap: 14px;
  align-items: start;
}

.graph-panel {
  overflow: hidden;
}

.cornerstone-panel {
  max-height: 560px;
  overflow: auto;
}

.table-wrap {
  overflow: auto;
}

.node-title {
  max-width: 240px;
  font-family: var(--font-serif);
  font-size: 13px;
  line-height: 1.4;
}

.survey-panel {
  margin-top: 14px;
}

.future-list {
  display: grid;
  gap: 12px;
  padding: 14px 16px;
}

.future-item {
  padding: 10px 12px;
  border: 1px solid var(--line, #e6e8e2);
  border-radius: 6px;
  background: var(--paper-2, #faf9f5);
}

.future-item p {
  margin: 6px 0 0;
  font-size: 13px;
  line-height: 1.6;
}

.survey-text {
  margin: 0;
  padding: 16px;
  overflow: auto;
  color: var(--ink-2);
  font-family: var(--font-mono);
  font-size: 12px;
  line-height: 1.8;
  white-space: pre-wrap;
}

@media (max-width: 1100px) {
  .graph-layout {
    grid-template-columns: 1fr;
  }

  .cornerstone-panel {
    max-height: none;
  }
}
</style>
