import { init, use } from 'echarts/core'
import { BarChart, GraphChart, LineChart, RadarChart } from 'echarts/charts'
import { GridComponent, LegendComponent, TooltipComponent } from 'echarts/components'
import { LabelLayout } from 'echarts/features'
import { CanvasRenderer } from 'echarts/renderers'

use([BarChart, GraphChart, LineChart, RadarChart, GridComponent, LegendComponent,
  TooltipComponent, LabelLayout, CanvasRenderer])

export { init }
export type ECharts = ReturnType<typeof init>
export type { EChartsOption } from 'echarts'
