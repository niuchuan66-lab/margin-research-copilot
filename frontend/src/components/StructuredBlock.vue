<script setup lang="ts">
import { computed } from 'vue'
import katex from 'katex'
import 'katex/dist/katex.min.css'

const props = defineProps<{ latex?: string | null; cells?: string[][] | null }>()
const formula = computed(() => props.latex
  ? katex.renderToString(props.latex, { displayMode: true, throwOnError: false, trust: false, maxExpand: 1000 })
  : '')
</script>

<template>
  <div v-if="formula" class="structured-formula" v-html="formula" />
  <div v-if="cells?.length" class="structured-table">
    <table><tbody>
      <tr v-for="(row, index) in cells" :key="index">
        <td v-for="(cell, column) in row" :key="column">{{ cell }}</td>
      </tr>
    </tbody></table>
  </div>
</template>

<style scoped>
.structured-formula,.structured-table{max-width:100%;overflow:auto;margin:10px 0}
table{border-collapse:collapse;font-size:13px;width:100%}
td{padding:7px 10px;border:1px solid var(--line,#ddd);white-space:pre-wrap;min-width:70px}
tr:first-child{font-weight:600;background:var(--paper-2,#f5f5f2)}
</style>
