<script setup lang="ts">
import * as echarts from '@/lib/charts'
import { nextTick, onBeforeUnmount, onMounted, ref, watch } from 'vue'

import { ringPositions } from '@/lib/graph'
import type { GraphEdge, GraphNode } from '@/types'

const props = defineProps<{ nodes: GraphNode[]; edges: GraphEdge[]; focus: string }>()
const emit = defineEmits<{ select: [id: string] }>()
const reduced = window.matchMedia('(prefers-reduced-motion: reduce)')
const container = ref<HTMLDivElement | null>(null)
let chart: echarts.ECharts | null = null
let observer: ResizeObserver | null = null

function escapeHtml(value: string): string {
  return value
    .replaceAll('&', '&amp;')
    .replaceAll('<', '&lt;')
    .replaceAll('>', '&gt;')
    .replaceAll('"', '&quot;')
}

function render(): void {
  if (!chart) {
    return
  }
  const dense = props.nodes.length > 70
  const fixed = dense || reduced.matches
  const points = fixed ? ringPositions(props.nodes, props.focus) : null
  const top = new Set(props.nodes.filter(n => n.is_cornerstone)
    .sort((a,b) => b.centrality - a.centrality).slice(0, dense ? 4 : 8).map(n => n.id))
  const chartNodes = props.nodes.map((node) => {
    const isReferenceOnly = node.id.startsWith('ref:')
    return {
      id: node.id,
      ...points?.get(node.id),
      name: node.title,
      value: node.citations,
      category: isReferenceOnly ? 1 : 0,
      symbolSize: node.id === props.focus ? 30 :
        dense ? (isReferenceOnly ? 5 : 11) + Math.min(7, node.citations) :
        10 + Math.min(24, Math.sqrt(Math.max(0, node.centrality)) * 125 + node.citations),
      label: { show: node.id === props.focus || top.has(node.id),
        backgroundColor: 'rgba(252,252,251,0.92)', padding: [2, 3], borderRadius: 2 },
      itemStyle: node.is_cornerstone
        ? { borderColor: '#7A2E35', borderWidth: 2 }
        : undefined,
      meta: node,
    }
  })
  const chartEdges = props.edges.map((edge) => ({
    source: edge.source,
    target: edge.target,
  }))

  chart.setOption(
    {
      backgroundColor: 'transparent',
      animation: !fixed,
      color: ['#24605e', '#91999e'],
      tooltip: {
        confine: true, extraCssText: 'max-width: 260px; white-space: normal; overflow-wrap: anywhere;',
        backgroundColor: '#FCFCFB',
        borderColor: '#D8D4C8',
        textStyle: { color: '#1D2420', fontSize: 12 },
        formatter: (params: { data?: { meta?: GraphNode } }) => {
          const meta = params.data?.meta
          if (!meta) {
            return ''
          }
          return [
            `<strong>${escapeHtml(meta.title)}</strong>`,
            `年份：${meta.year ?? '未明确'}`,
            `被引：${meta.citations}`,
            `中心度：${meta.centrality}`,
          ].join('<br/>')
        },
      },
      legend: {
        selectedMode: false,
        data: ['库内论文', '引用文献'],
        bottom: 0,
        icon: 'roundRect',
        itemWidth: 10,
        itemHeight: 10,
        textStyle: { color: '#5A625C', fontSize: 11 },
      },
      series: [
        {
          type: 'graph',
          layout: fixed ? 'none' : 'force',
          labelLayout: { hideOverlap: true },
          scaleLimit: { min: 0.35, max: 6 },
          roam: true,
          draggable: true,
          categories: [{ name: '库内论文' }, { name: '引用文献' }],
          data: chartNodes,
          links: chartEdges,
          force: { repulsion: 200, edgeLength: [60, 130], gravity: 0.08 },
          lineStyle: { color: '#869991', opacity: dense ? 0.3 : 0.65, width: 1, curveness: 0.08 },
          edgeSymbol: ['none', 'arrow'],
          edgeSymbolSize: 6,
          label: {
            position: 'right',
            color: '#1D2420',
            fontSize: 11,
            formatter: (params: { name?: string }) => {
              const name = params.name ?? ''
              return name.length > 20 ? `${name.slice(0, 18)}…` : name
            },
          },
          emphasis: { focus: 'adjacency', lineStyle: { color: '#7a2e35', width: 2, opacity: 1 } },
        },
      ],
    } as echarts.EChartsOption,
    true,
  )
}

onMounted(async () => {
  await nextTick()
  if (!container.value) {
    return
  }
  chart = echarts.init(container.value, undefined, { renderer: 'canvas' })
  chart.on('click', { dataType: 'node' }, event => {
    const node = props.nodes[event.dataIndex]
    if (node) emit('select', node.id)
  })
  reduced.addEventListener('change', render)
  render()
  observer = new ResizeObserver(() => chart?.resize())
  observer.observe(container.value)
})

onBeforeUnmount(() => {
  reduced.removeEventListener('change', render)
  observer?.disconnect()
  chart?.dispose()
  chart = null
})

watch(() => [props.nodes, props.edges, props.focus], render)
defineExpose({ reset: render })
</script>

<template>
  <div ref="container" class="graph-canvas" role="img" aria-label="引用关系图谱"></div>
</template>

<style scoped>
.graph-canvas {
  width: 100%;
  height: clamp(330px, 57vh, 620px);
}
</style>
