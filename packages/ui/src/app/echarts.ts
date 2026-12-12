/**
 * The parts of Apache ECharts (Apache-2.0) that DataChart uses, so the bundle holds only those. Loaded on demand
 * (`import("./echarts")`): a page without a chart never downloads it.
 */
import { BarChart, LineChart, PieChart } from "echarts/charts"
import { DataZoomComponent, GridComponent, LegendComponent, TooltipComponent } from "echarts/components"
import * as echarts from "echarts/core"
import { LabelLayout, UniversalTransition } from "echarts/features"
import { CanvasRenderer } from "echarts/renderers"

echarts.use([
  BarChart,
  LineChart,
  PieChart,
  GridComponent,
  TooltipComponent,
  LegendComponent,
  DataZoomComponent,
  LabelLayout,
  UniversalTransition,
  CanvasRenderer,
])

export { echarts }
