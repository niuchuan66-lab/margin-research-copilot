<script setup lang="ts">
import { computed, defineAsyncComponent, nextTick, onMounted, ref, watch } from 'vue'
import { RouterLink, useRoute, useRouter } from 'vue-router'

import AgentTrace from '@/components/AgentTrace.vue'
import CitationChip from '@/components/CitationChip.vue'
import PaperScope from '@/components/PaperScope.vue'

import { formatAnswer } from '@/lib/format'
import { useChatStore } from '@/stores/chat'
import { usePapersStore } from '@/stores/papers'
import type { Citation } from '@/types'

const ChartPreview = defineAsyncComponent(() => import('@/components/ChartPreview.vue'))
const papers = usePapersStore()
const chat = useChatStore()
const router = useRouter()
const route = useRoute()
const wide = window.matchMedia('(min-width: 901px)').matches
const draft = ref('')

const selectedCount = computed(() => papers.selectedIds.length)
const canSend = computed(() => !chat.streaming && !!draft.value.trim() &&
  (selectedCount.value > 0 || (chat.agentMode && !papers.readyPapers.length && !papers.error && !papers.loading)))
const messages = ref<HTMLElement>()
const following = ref(true)
function trackScroll() {
  const el = messages.value
  if (el) following.value = el.scrollHeight - el.clientHeight - el.scrollTop < 48
}
watch(() => {
  const last = chat.messages.at(-1)
  return [last?.id, last?.content, last?.pending, last?.citations.length]
}, () => {
  if (messages.value && following.value) messages.value.scrollTop = messages.value.scrollHeight
}, { flush: 'post' })
function onEnter(event: KeyboardEvent) {
  if (event.isComposing || event.keyCode === 229) return
  event.preventDefault()
  send()
}

onMounted(async () => {
  const target = route.query.returnTo
  if (typeof target === 'string') {
    await nextTick()
    requestAnimationFrame(() => {
      const item = document.getElementById(target)
      if (!item?.classList.contains('citation')) return
      item.focus({ preventScroll: true })
      item.scrollIntoView({ block: 'center' })
    })
  }
  await papers.fetchPapers()
})

function send(): void {
  if (!canSend.value) return
  following.value = true
  const text = draft.value
  draft.value = ''
  void chat.ask(text)
}

function openCitation(citation: Citation, returnTo: string): void {
  void router.push({
    path: `/reader/${citation.paper_id}`,
    query: { page: String(citation.page), block: citation.block_id, from: "chat", returnTo },
  })
}
</script>

<template>
  <section>
    <header class="page-head">
      <div>
        <h1 class="page-title">问答</h1>
        <p class="page-meta">
          已选 {{ selectedCount }} 篇 · 回答必须带原文页码与片段
        </p>
      </div>
      <button class="btn btn-ghost btn-small" type="button" @click="chat.clear()">
        清空对话
      </button>
    </header>

    <div class="chat-layout">
      <details class="panel paper-picker" :open="wide">
        <summary class="panel-head">
          <span class="panel-title">检索范围 · {{ selectedCount }} 篇</span>
          <span class="mono faint">同步图谱和大纲</span>
        </summary>
        <PaperScope />
      </details>

      <div class="chat-main">
        <div v-if="!chat.messages.length" class="empty chat-empty">
          <div>
            <p class="empty-title">问一个能被原文回答的问题</p>
            <p class="muted">
              试试“BERT 与 Transformer Encoder 的承袭关系是什么？”
              或“训练用了多少块 GPU？”
            </p>

          </div>
        </div>

        <div v-else ref="messages" class="message-list" @scroll.passive="trackScroll">
          <article
            v-for="message in chat.messages"
            :key="message.id"
            class="message"
            :class="message.role"
          >
            <div class="message-role mono">
              {{ message.role === 'user' ? '你' : 'Margin' }}
              <span v-if="message.model" class="faint">· {{ message.model }}</span>
            </div>
            <p v-if="message.pending" class="muted" role="status">{{ message.stage }}…</p>
            <p v-if="message.content" class="message-content" v-html="formatAnswer(message.content)"></p>
            <div v-if="message.incomplete && message.request" class="retry stack" role="alert">
              <span>{{ message.stage }}。{{ message.content ? '上方仅为部分回答，尚未核验。' : '' }}</span>
              <button v-if="!message.agent" type="button" class="btn btn-ghost btn-small"
                :disabled="chat.streaming || !message.request.ids.every(id => papers.readyPapers.some(p => p.id === id))"
                @click="following = true; chat.ask(message.request.question, message.request.ids, false)">
                按原范围重试（{{ message.request.ids.length }} 篇）
              </button>
              <button v-else class="btn btn-ghost btn-small" type="button" :disabled="!!draft || chat.streaming"
                @click="draft = message.request.question; chat.setAgentMode(true)">
                恢复问题，核对已执行工具后再提交
              </button>
            </div>
            <p v-else-if="message.role === 'assistant' && !message.pending && (!message.agent || message.citations.length)" class="faint" role="status">
              {{ message.model === 'extractive-fallback' ? '原文摘录' : (message.grounded ? '证据检查通过' : '证据检查未全部通过，请结合原文核对') }}
            </p>
            <div v-if="message.citations.length" class="citation-list">
              <CitationChip
                v-for="(citation, index) in message.citations"
                :id="'cite-' + message.id + '-' + index"
                :key="`${citation.paper_id}-${citation.block_id}`"
                :citation="citation"
                @select="openCitation(citation, 'cite-' + message.id + '-' + index)"
              />
            </div>
            <div v-if="message.artifacts.length" class="artifact-list">
              <template v-for="(artifact, index) in message.artifacts" :key="index">
                <div v-if="artifact.kind === 'chart'" style="width:100%">
                  <img v-if="artifact.preview_png" :src="`data:image/png;base64,${artifact.preview_png}`" :alt="artifact.label" style="max-width:100%" />
                  <ChartPreview v-else-if="artifact.option" :option="artifact.option" />
                  <p>{{ artifact.caption }}</p>
                </div>
                <RouterLink v-else class="artifact-link" :to="artifact.paper_id ? `/reader/${artifact.paper_id}` : '/library'">{{ artifact.label }}</RouterLink>
              </template>
            </div>
            <AgentTrace :trace="message.trace" />
          </article>
        </div>

        <form class="composer panel" @submit.prevent="send">
          <textarea
            v-model="draft"
            class="textarea"
            rows="2"
            :placeholder="
              chat.agentMode
                ? 'Agent 模式：可直接说「下载这篇 arXiv 论文」「帮我画个雷达图」…'
                : '问一个具体问题，越具体越容易定位到原文…'
            "
            aria-label="输入问题，Shift 加回车换行"
            @keydown.enter.exact="onEnter"
          ></textarea>
          <div class="composer-row">
            <div class="mode-toggle" role="group" aria-label="回答模式">
              <button
                class="mode-btn"
                :aria-pressed="!chat.agentMode" :class="{ active: !chat.agentMode }"
                type="button"
                @click="chat.setAgentMode(false)"
              >
                快速问答
              </button>
              <button
                class="mode-btn"
                :aria-pressed="chat.agentMode" :class="{ active: chat.agentMode }"
                type="button"
                @click="chat.setAgentMode(true)"
              >
                Agent 模式
              </button>
            </div>
            <span class="faint mono">
              {{ selectedCount ? `检索 ${selectedCount} 篇` : chat.agentMode && !papers.readyPapers.length ? '仅使用工具' : '请先选择论文' }}
            </span>
            <button v-if="chat.streaming" class="btn btn-ghost" type="button" @click="chat.stop()">
              停止生成
            </button>
            <button
              v-else
              class="btn"
              type="submit"
              :disabled="!canSend"
            >
              提问
            </button>
          </div>
        </form>

      </div>
    </div>
  </section>
</template>

<style scoped>
.chat-layout {
  display: grid;
  grid-template-columns: 272px minmax(0, 1fr);
  gap: 16px;
  align-items: start;
}

.paper-picker summary::after { content: '展开'; font-size: 12px; color: var(--petrol); }
.paper-picker[open] summary::after { content: '收起'; }
.paper-picker summary { gap: 6px; }
.paper-picker {
  position: sticky;
  top: 76px;
  max-height: calc(100vh - 100px);
  overflow: auto;
}

.retry { color: var(--oxblood); align-items: flex-start; font-size: 13px; gap: 6px; }
.composer-row { flex-wrap: wrap; }
.message { overflow-wrap: anywhere; }

.chat-main {
  display: flex;
  flex-direction: column;
  gap: 14px;
  min-width: 0;
}

.chat-empty {
  min-height: 320px;
}

.message-list {
  display: flex;
  flex-direction: column;
  gap: 18px;
  min-height: 320px;
  max-height: 56vh;
  padding-right: 6px;
  overflow: auto;
}

.message {
  padding-bottom: 16px;
  border-bottom: 1px solid var(--rule-soft);
}

.message:last-child {
  border-bottom: none;
}

.message-role {
  margin-bottom: 6px;
  color: var(--ink-3);
}

.message.user .message-content {
  color: var(--ink-2);
}

.message.assistant .message-content {
  font-family: var(--font-serif);
  font-size: 15px;
  line-height: 1.8;
  white-space: pre-wrap;
}

.citation-list {
  display: flex;
  flex-direction: column;
  gap: 6px;
  margin: 10px 0;
}

.artifact-list {
  display: flex;
  flex-wrap: wrap;
  gap: 8px;
  margin: 10px 0;
}

.artifact-link {
  padding: 4px 10px;
  border: 1px solid var(--rule-soft);
  border-radius: 14px;
  color: var(--ink-2);
  font-size: 12px;
  text-decoration: none;
}

.artifact-link:hover {
  border-color: var(--oxblood);
  color: var(--oxblood);
}

.mode-toggle {
  display: inline-flex;
  padding: 2px;
  border: 1px solid var(--rule-soft);
  border-radius: 16px;
  background: var(--paper-2);
}

.mode-btn {
  padding: 3px 12px;
  border: none;
  border-radius: 13px;
  background: transparent;
  color: var(--ink-3);
  font-size: 12px;
  cursor: pointer;
}

.mode-btn.active {
  background: var(--paper);
  color: var(--ink);
  box-shadow: 0 1px 2px rgba(0, 0, 0, 0.08);
}

.composer {
  padding: 12px;
}

.composer-row {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 12px;
  margin-top: 8px;
}


@media (max-width: 900px) {
  .chat-empty { min-height: 150px; }
  .chat-layout {
    grid-template-columns: minmax(0,1fr);
  }

  .paper-picker {
    position: static;
    max-height: none;
  }
}
</style>
