<script setup lang="ts">
import { computed, onMounted, onBeforeUnmount, ref } from 'vue'
import { RouterLink, useRoute } from 'vue-router'

import { api } from '@/api/endpoints'
import type { HealthResponse } from '@/types'

const route = useRoute()

const health = ref<HealthResponse>()
const checking = ref(false)
const offline = ref(false)
const reasons: Record<string, string> = {
  auth: '模型授权异常', rate_limit: '模型限流', timeout: '模型超时',
  model_request: '模型请求被拒', transport: '模型连接失败', stream_interrupted: '生成中断',
}
const label = computed(() => {
  const h = health.value
  if (checking.value) return '正在检测模型…'
  if (offline.value) return '服务连接失败 · 重试'
  if (h?.llm_status === 'ready') return '模型可用'
  if (h?.llm_status === 'unavailable') return (reasons[h.llm_reason ?? ''] ?? '模型暂不可用') + ' · 原文摘录'
  if (h?.llm_status === 'unconfigured') return '未配置模型 · 原文摘录'
  return '检测模型'
})
let timer: number
async function refresh(deep = false) {
  if (checking.value) return
  checking.value = deep
  try {
    const result = await api.health(deep)
    if (deep || !checking.value) { health.value = result; offline.value = false }
  } catch { offline.value = true }
  finally { if (deep) checking.value = false }
}
onMounted(() => {
  void refresh()
  timer = window.setInterval(() => { if (!document.hidden) void refresh() }, 20000)
  window.addEventListener('margin:health', afterAnswer)
})
function afterAnswer() { void refresh() }
onBeforeUnmount(() => {
  clearInterval(timer)
  window.removeEventListener('margin:health', afterAnswer)
})

const nav = [
  { to: '/library', label: '书架' },
  { to: '/reader', label: '阅读' },
  { to: '/chat', label: '问答' },
  { to: '/discovery', label: '发现' },
  { to: '/graph', label: '图谱' },
  { to: '/writing', label: '写作' },
]

const currentTitle = computed(() => String(route.meta.title ?? 'Margin'))
</script>

<template>
  <div class="shell">
    <aside class="rail">
      <RouterLink class="brand" to="/library">
        <span class="brand-mark">M</span>
        <span>
          <span class="brand-name">Margin</span>
          <span class="brand-sub">科研助手</span>
        </span>
      </RouterLink>

      <nav class="rail-nav" aria-label="主导航">
        <RouterLink v-for="item in nav" :key="item.to" class="rail-link" :to="item.to">
          {{ item.label }}
        </RouterLink>
      </nav>

      <div class="rail-foot">
        <span class="rail-note">科研工作区</span>
        <span class="rail-version" v-if="health">v{{ health.version }}</span>
      </div>
    </aside>

    <div class="workspace">
      <header class="topbar">
        <div class="topbar-title">{{ currentTitle }}</div>
        <div class="topbar-actions">
          <button type="button" class="btn btn-ghost btn-small" :disabled="checking"
            :title="(health?.llm_model ?? '模型状态') + ' · 点击重新检测'" @click="refresh(true)">
            <span role="status">{{ label }}</span>
          </button>
          <RouterLink class="btn btn-ghost" to="/library">上传 PDF</RouterLink>
        </div>
      </header>

      <main class="surface">
        <slot />
      </main>
    </div>
  </div>
</template>
