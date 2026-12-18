<script setup lang="ts">
import { ref, onErrorCaptured, watch } from 'vue'
import { RouterView, useRoute } from 'vue-router'

import AppShell from '@/layouts/AppShell.vue'

const route = useRoute()
const failed = ref(false)
watch(() => route.fullPath, () => { failed.value = false })
onErrorCaptured((error) => {
  console.error(error)
  failed.value = true
  return false
})
</script>

<template>
  <AppShell>
    <div v-if="failed" class="empty" role="alert">
      <div class="stack">
        <p>当前页面未能正常显示，你可以重试或通过导航切换页面。</p>
        <button type="button" class="btn" @click="failed = false">重新打开当前页</button>
      </div>
    </div>
    <RouterView v-else />
  </AppShell>
</template>
