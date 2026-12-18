<script setup lang="ts">
import { computed, nextTick, onMounted, onBeforeUnmount, ref, watch } from 'vue'
import { RouterLink, useRoute, useRouter } from 'vue-router'

import { api } from '@/api/endpoints'
import type { HealthResponse } from '@/types'

const route = useRoute()
const router = useRouter()
const main = ref<HTMLElement>()
function skip() {
  main.value?.focus({ preventScroll: true })
  main.value?.scrollIntoView({block:'start'})
}
async function upload() {
  if (route.name !== 'library') {
    await router.push('/library')
    await nextTick()
  }
  const picker = document.querySelector<HTMLInputElement>('#pdf-upload')
  picker?.focus()
  picker?.click()
}
watch(() => route.fullPath, async (_, previous) => {
  document.title = (route.meta.title || '科研助手') + ' · Margin'
  if (!previous || route.query.returnTo) return
  await nextTick()
  main.value?.focus({ preventScroll: true })
}, { immediate: true })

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
  { to: '/library', label: '书架', icon: 'M4 4h4v16H4z M10 4h3v16h-3z M15 5l3-1 3 15-3 1z' },
  { to: '/reader', label: '阅读', icon: 'M12 6Q7 3 2 5v14q5-2 10 1 5-3 10-1V5q-5-2-10 1v14' },
  { to: '/chat', label: '问答', icon: 'M5 4h14q2 0 2 2v10q0 2-2 2H9l-5 3v-3q-1 0-1-2V6q0-2 2-2M7 9h10M7 13h6' },
  { to: '/discovery', label: '发现', icon: 'M21 12a9 9 0 1 1-18 0 9 9 0 1 1 18 0M16 8l-6 2-2 6 6-2z' },
  { to: '/graph', label: '图谱', icon: 'M11 6a3 3 0 1 1-6 0 3 3 0 1 1 6 0M9 18a3 3 0 1 1-6 0 3 3 0 1 1 6 0M21 13a3 3 0 1 1-6 0 3 3 0 1 1 6 0M7 9l-1 6m3 2 6-3m-5-6 5 3' },
  { to: '/writing', label: '写作', icon: 'M4 20l1-5L17 3l4 4L9 19z M14 6l4 4 M14 20h7' },
]

const currentTitle = computed(() => String(route.meta.title ?? 'Margin'))
</script>

<template>
  <div class="shell">
    <a class="skip" href="#main" @click.prevent="skip">跳到主要内容</a>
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
          <svg width="18" height="18" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.7" stroke-linejoin="round" stroke-linecap="round" aria-hidden="true"><path :d="item.icon"/></svg>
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
        <div class="topbar-title"><span class="mobile-brand">Margin</span><span class="desktop-title">{{ currentTitle }}</span></div>
        <div class="topbar-actions">
          <button type="button" class="btn btn-ghost btn-small" :disabled="checking"
            :title="(health?.llm_model ?? '模型状态') + ' · 点击重新检测'" @click="refresh(true)">
            <span v-if="health?.llm_status === 'ready' && !offline" class="status-dot"></span>
            <span role="status">{{ label }}</span>
          </button>
          <button class="btn" type="button" @click="upload">上传 PDF</button>
        </div>
      </header>

      <main id="main" ref="main" class="surface" tabindex="-1">
        <slot />
      </main>
    </div>
  </div>
</template>
