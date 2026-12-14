import { useEffect, useRef, useState } from "react"
import {
  ChartArea,
  ChartBar,
  ChartColumn,
  ChartColumnStacked,
  ChartLine,
  ChartPie,
  Donut,
  Download,
  Table2,
} from "lucide-react"

import { cn } from "../lib/utils"

type ECharts = typeof import("./echarts").echarts
type Chart = ReturnType<ECharts["init"]>

export type ChartKind = "bar" | "horizontal_bar" | "stacked_bar" | "line" | "area" | "pie" | "donut"

/** A chart's data: one value per label in each series (null: no value) */
export interface ChartData {
  kind: ChartKind
  title?: string
  labels: string[]
  series: { name: string; values: (number | null)[] }[]
  unit?: string
  /** groups left out (only the top ones are drawn) */
  more?: number
}

const KINDS: { kind: ChartKind; label: string; icon: typeof ChartColumn }[] = [
  { kind: "bar", label: "Bar", icon: ChartColumn },
  { kind: "horizontal_bar", label: "Horizontal bar", icon: ChartBar },
  { kind: "stacked_bar", label: "Stacked bar", icon: ChartColumnStacked },
  { kind: "line", label: "Line", icon: ChartLine },
  { kind: "area", label: "Area", icon: ChartArea },
  { kind: "pie", label: "Pie", icon: ChartPie },
  { kind: "donut", label: "Donut", icon: Donut },
]

const compact = new Intl.NumberFormat(undefined, { notation: "compact", maximumFractionDigits: 1 })
const fmt = (v: number | null | undefined) =>
  v == null ? "–" : v.toLocaleString(undefined, { maximumFractionDigits: 2 })
const short = (s: string, n: number) => (s.length > n ? `${s.slice(0, Math.max(1, n - 1))}…` : s)

/** The kinds that suit the data: a pie needs one series of values that aren't negative, a stack two series. */
export function chartKinds(data: Pick<ChartData, "series">): ChartKind[] {
  const one = data.series.length === 1
  const negative = data.series.some((s) => s.values.some((v) => (v ?? 0) < 0))
  return KINDS.map((k) => k.kind).filter((k) =>
    k === "pie" || k === "donut" ? one && !negative : k === "stacked_bar" ? !one : true,
  )
}

// ------------------------------------------------------------ the theme's colors, as the canvas needs them
interface Theme {
  text: string
  muted: string
  border: string
  card: string
  font: string
  palette: [number, number, number][]
}

/** a CSS color (the theme uses oklch) as RGB: painted on a 1×1 canvas and read back */
function rgbOf(css: string, ctx: CanvasRenderingContext2D): [number, number, number, number] {
  ctx.clearRect(0, 0, 1, 1)
  ctx.fillStyle = "#000"
  ctx.fillStyle = css
  ctx.fillRect(0, 0, 1, 1)
  const [r, g, b, a] = ctx.getImageData(0, 0, 1, 1).data
  return [r, g, b, a / 255] // keeps a translucent color's alpha (dark mode's borders are white at 10%)
}

function readTheme(el: HTMLElement): Theme {
  const style = getComputedStyle(el)
  const ctx = document.createElement("canvas").getContext("2d", { willReadFrequently: true })!
  const rgb = (name: string) => {
    const [r, g, b, a] = rgbOf(style.getPropertyValue(name).trim() || "#888", ctx)
    return `rgba(${r}, ${g}, ${b}, ${a.toFixed(3)})`
  }
  return {
    text: rgb("--foreground"),
    muted: rgb("--muted-foreground"),
    border: rgb("--border"),
    card: rgb("--card"),
    font: style.fontFamily,
    palette: Array.from({ length: 8 }, (_, i) => {
      const [r, g, b] = rgbOf(style.getPropertyValue(`--chart-${i + 1}`).trim() || "#888", ctx)
      return [r, g, b] as [number, number, number]
    }),
  }
}

const rgba = ([r, g, b]: [number, number, number], a = 1) => `rgba(${r}, ${g}, ${b}, ${a})`

/** the theme again whenever light and dark switch */
function useTheme(ref: React.RefObject<HTMLElement | null>) {
  const [theme, setTheme] = useState<Theme | null>(null)
  useEffect(() => {
    const read = () => ref.current && setTheme(readTheme(ref.current))
    read()
    const mo = new MutationObserver(read)
    mo.observe(document.documentElement, { attributes: true, attributeFilter: ["class", "style"] })
    return () => mo.disconnect()
  }, [ref])
  return theme
}

let loading: Promise<ECharts> | null = null
const loadECharts = () => (loading ??= import("./echarts").then((m) => m.echarts))

// ------------------------------------------------------------ the options for each kind
function heightOf(kind: ChartKind, n: number) {
  if (kind === "horizontal_bar") return Math.max(200, n * 30 + 50)
  if (kind === "pie" || kind === "donut") return n > 8 ? 320 : 280
  return 260
}

function optionFor(e: ECharts, data: ChartData, kind: ChartKind, t: Theme) {
  const n = data.labels.length
  const many = data.series.length > 1
  const unit = data.unit ? ` ${data.unit}` : ""
  const color = (i: number) => t.palette[i % t.palette.length]
  const tooltip = {
    backgroundColor: t.card,
    borderColor: t.border,
    borderWidth: 1,
    padding: [8, 10],
    textStyle: { color: t.text, fontFamily: t.font, fontSize: 12 },
    extraCssText: "border-radius: 8px; box-shadow: 0 8px 24px rgba(0,0,0,.12);",
    valueFormatter: (v: unknown) => (typeof v === "number" ? `${fmt(v)}${unit}` : "–"),
  }
  const base = {
    animationDuration: 700,
    animationDurationUpdate: 500,
    animationEasing: "cubicOut" as const,
    textStyle: { fontFamily: t.font },
  }

  if (kind === "pie" || kind === "donut") {
    const values = data.series[0]?.values ?? []
    const labels = n <= 8
    return {
      ...base,
      tooltip: { ...tooltip, trigger: "item", valueFormatter: undefined, formatter: "{b}: {c} ({d}%)" },
      legend: labels
        ? { show: false }
        : {
            type: "scroll",
            bottom: 0,
            icon: "roundRect",
            itemWidth: 10,
            itemHeight: 10,
            textStyle: { color: t.muted },
          },
      series: [
        {
          id: "main",
          type: "pie",
          name: data.series[0]?.name,
          radius: kind === "donut" ? ["50%", "76%"] : ["0%", "76%"],
          center: ["50%", labels ? "50%" : "45%"],
          padAngle: 1.5,
          minAngle: 2,
          universalTransition: true,
          itemStyle: { borderRadius: kind === "donut" ? 6 : 4, borderColor: t.card, borderWidth: 2 },
          label: labels
            ? {
                color: t.text,
                fontSize: 11,
                formatter: (p: { name: string; percent: number }) =>
                  `{name|${short(p.name, 14)}}\n{pct|${p.percent.toFixed(p.percent < 10 ? 1 : 0)}%}`,
                rich: {
                  name: { color: t.muted, fontSize: 11, lineHeight: 15 },
                  pct: { fontWeight: 600, fontSize: 12 },
                },
              }
            : { show: false },
          labelLine: { smooth: 0.2, length: 8, length2: 10, lineStyle: { color: t.border } },
          emphasis: {
            scale: true,
            scaleSize: 6,
            itemStyle: { shadowBlur: 16, shadowColor: "rgba(0,0,0,.18)" },
          },
          data: data.labels.map((name, i) => ({
            name,
            value: Math.max(0, values[i] ?? 0),
            itemStyle: {
              color: new e.graphic.LinearGradient(0, 0, 1, 1, [
                { offset: 0, color: rgba(color(i)) },
                { offset: 1, color: rgba(color(i), 0.78) },
              ]),
            },
          })),
        },
      ],
    }
  }

  const horizontal = kind === "horizontal_bar"
  const bars = kind === "bar" || kind === "stacked_bar" || horizontal
  const stacked = kind === "stacked_bar" || (horizontal && many)
  const zoom = !horizontal && n > 24
  const category = {
    type: "category" as const,
    data: data.labels,
    inverse: horizontal, // the first group on top
    axisTick: { show: false },
    axisLine: { lineStyle: { color: t.border } },
    axisLabel: {
      color: t.muted,
      fontSize: 11,
      hideOverlap: true,
      formatter: (v: string) => short(v, horizontal ? 18 : 12),
    },
  }
  const value = {
    type: "value" as const,
    splitLine: { lineStyle: { color: t.border, type: "dashed" as const } },
    axisLabel: { color: t.muted, fontSize: 11, formatter: (v: number) => compact.format(v) },
  }
  const lastStacked = data.series.length - 1
  return {
    ...base,
    tooltip: {
      ...tooltip,
      trigger: "axis",
      axisPointer: bars
        ? { type: "shadow", shadowStyle: { color: rgba(color(0), 0.08) } }
        : { type: "line", lineStyle: { color: t.border, type: "dashed" } },
    },
    legend: many
      ? {
          top: 0,
          icon: "roundRect",
          itemWidth: 10,
          itemHeight: 10,
          itemGap: 14,
          textStyle: { color: t.text, fontSize: 12 },
        }
      : { show: false },
    grid: {
      left: 4,
      right: horizontal && !many ? 48 : 16,
      top: many ? 34 : 14,
      bottom: zoom ? 34 : 4,
      containLabel: true,
    },
    xAxis: horizontal ? value : { ...category, boundaryGap: bars },
    yAxis: horizontal ? category : value,
    dataZoom: zoom
      ? [
          { type: "inside", start: 0, end: Math.min(100, (24 / n) * 100) },
          {
            type: "slider",
            height: 14,
            bottom: 4,
            borderColor: "transparent",
            backgroundColor: rgba(color(0), 0.06),
            fillerColor: rgba(color(0), 0.18),
            dataBackground: { lineStyle: { color: rgba(color(0), 0.5) }, areaStyle: { color: rgba(color(0), 0.15) } },
            handleStyle: { color: rgba(color(0)), borderColor: rgba(color(0)) },
            textStyle: { color: t.muted, fontSize: 10 },
          },
        ]
      : [],
    series: data.series.map((s, j) => {
      const c = color(j)
      if (bars) {
        const radius = horizontal ? [0, 6, 6, 0] : [6, 6, 0, 0]
        return {
          id: j === 0 ? "main" : `s${j}`,
          type: "bar",
          name: s.name,
          data: s.values,
          stack: stacked ? "total" : undefined,
          barMaxWidth: 44,
          barGap: "18%",
          universalTransition: true,
          itemStyle: {
            borderRadius: !stacked || j === lastStacked ? radius : 0,
            color: new e.graphic.LinearGradient(horizontal ? 1 : 0, 0, 0, horizontal ? 0 : 1, [
              { offset: 0, color: rgba(c) },
              { offset: 1, color: rgba(c, 0.6) },
            ]),
          },
          emphasis: { focus: many ? "series" : "none", itemStyle: { shadowBlur: 12, shadowColor: rgba(c, 0.45) } },
          label:
            !many && n <= (horizontal ? 30 : 12)
              ? {
                  show: true,
                  position: horizontal ? "right" : "top",
                  color: t.muted,
                  fontSize: 11,
                  formatter: (p: { value: number | null }) => (p.value == null ? "" : compact.format(p.value)),
                }
              : { show: false },
        }
      }
      return {
        id: j === 0 ? "main" : `s${j}`,
        type: "line",
        name: s.name,
        data: s.values,
        smooth: 0.35,
        smoothMonotone: "x", // no overshoot past the real values
        symbol: "circle",
        symbolSize: 7,
        showSymbol: n <= 30,
        universalTransition: true,
        lineStyle: { width: 2.5, color: rgba(c), shadowBlur: 8, shadowColor: rgba(c, 0.3), shadowOffsetY: 4 },
        itemStyle: { color: rgba(c), borderColor: t.card, borderWidth: 2 },
        areaStyle:
          kind === "area"
            ? {
                color: new e.graphic.LinearGradient(0, 0, 0, 1, [
                  { offset: 0, color: rgba(c, many ? 0.3 : 0.42) },
                  { offset: 1, color: rgba(c, 0.02) },
                ]),
              }
            : undefined,
        emphasis: { focus: many ? "series" : "none", scale: 1.6 },
      }
    }),
  }
}

/**
 * A chart of grouped values (bar, horizontal bar, stacked bar, line, area, pie or donut) drawn with Apache
 * ECharts (Apache-2.0), loaded the first time a chart shows. Animated, with tooltips, a legend that hides a
 * series when clicked, zoom for long series, a kind switcher (the chart morphs), a table of the numbers and a
 * PNG download. Colors come from the theme's --chart-1…8 and follow light and dark.
 */
/**
 * A chart with its kind switcher, a table of its numbers and a PNG download. ``onSelect``: a bar, point or slice (or a
 * row of the table) was clicked, by its label (Studio's drill-down to the objects behind it).
 */
export function DataChart({
  data,
  className,
  onSelect,
}: {
  data: ChartData
  className?: string
  onSelect?: (label: string) => void
}) {
  const kinds = chartKinds(data)
  const [kind, setKind] = useState<ChartKind>(kinds.includes(data.kind) ? data.kind : "bar")
  const [table, setTable] = useState(false)
  const [lib, setLib] = useState<ECharts | null>(null)
  const [failed, setFailed] = useState<string | null>(null)
  const frame = useRef<HTMLElement>(null)
  const box = useRef<HTMLDivElement>(null)
  const chart = useRef<Chart | null>(null)
  const selectRef = useRef(onSelect)
  selectRef.current = onSelect
  const theme = useTheme(frame)
  const height = heightOf(kind, data.labels.length)
  const total = (data.series[0]?.values ?? []).reduce<number>((a, v) => a + Math.max(0, v ?? 0), 0)

  useEffect(() => {
    let live = true
    loadECharts().then(
      (e) => live && setLib(() => e),
      (err) => live && setFailed(err instanceof Error ? err.message : String(err)),
    )
    return () => {
      live = false
    }
  }, [])

  // one chart per box while the chart (not the table) is shown
  useEffect(() => {
    if (!lib || !box.current || table) return
    const c = lib.init(box.current, undefined, { renderer: "canvas" })
    chart.current = c
    c.on("click", (p: { name?: string }) => {
      if (p.name != null) selectRef.current?.(String(p.name))
    })
    const ro = new ResizeObserver(() => c.resize())
    ro.observe(box.current)
    return () => {
      ro.disconnect()
      c.dispose()
      chart.current = null
    }
  }, [lib, table])

  useEffect(() => {
    if (!lib || !theme || !chart.current) return
    chart.current.resize()
    chart.current.setOption(optionFor(lib, data, kind, theme), { notMerge: true })
  }, [lib, theme, data, kind, table])

  const download = () => {
    const url = chart.current?.getDataURL({ type: "png", pixelRatio: 2, backgroundColor: theme?.card ?? "#fff" })
    if (!url) return
    const a = document.createElement("a")
    a.href = url
    a.download = `${(data.title || "chart").replace(/[^\w\- ]+/g, "").trim() || "chart"}.png`
    a.click()
  }

  const tool = (active: boolean) =>
    cn(
      "text-muted-foreground hover:bg-muted hover:text-foreground focus-visible:ring-ring/50 rounded-md p-1.5 outline-none transition-colors focus-visible:ring-[3px]",
      active && "bg-background text-foreground shadow-sm",
    )

  return (
    <figure
      ref={frame}
      className={cn(
        "bg-card grid gap-2 overflow-hidden rounded-xl border p-3 shadow-sm",
        "bg-gradient-to-b from-[color-mix(in_oklch,var(--chart-1)_6%,transparent)] to-transparent",
        className,
      )}
    >
      <div className="flex flex-wrap items-start gap-2">
        <figcaption className="min-w-0 flex-1 pt-1 text-sm font-semibold tracking-tight">
          {data.title || "Chart"}
        </figcaption>
        <div
          className="bg-muted/60 flex shrink-0 items-center gap-0.5 rounded-lg p-0.5"
          role="group"
          aria-label="Chart kind"
        >
          {KINDS.filter((k) => kinds.includes(k.kind)).map(({ kind: k, label, icon: Icon }) => (
            <button
              key={k}
              type="button"
              title={label}
              aria-label={label}
              aria-pressed={kind === k && !table}
              onClick={() => {
                setKind(k)
                setTable(false)
              }}
              className={tool(kind === k && !table)}
            >
              <Icon className="size-3.5" />
            </button>
          ))}
          <span className="bg-border mx-0.5 h-4 w-px" />
          <button
            type="button"
            title="Show the numbers"
            aria-label="Show the numbers"
            aria-pressed={table}
            onClick={() => setTable((v) => !v)}
            className={tool(table)}
          >
            <Table2 className="size-3.5" />
          </button>
          <button
            type="button"
            title="Download as PNG"
            aria-label="Download as PNG"
            disabled={table || !lib}
            onClick={download}
            className={cn(tool(false), "disabled:opacity-40")}
          >
            <Download className="size-3.5" />
          </button>
        </div>
      </div>
      {table ? (
        <DataTable data={data} onSelect={onSelect} />
      ) : failed ? (
        <p className="text-destructive text-xs">The chart can't be drawn: {failed}</p>
      ) : (
        <div className="relative" style={{ height }}>
          {!lib && <div className="bg-muted/60 absolute inset-0 animate-pulse rounded-lg" />}
          <div ref={box} role="img" aria-label={data.title || "Chart"} className="absolute inset-0" />
          {kind === "donut" && lib && (
            <div className="pointer-events-none absolute inset-0 grid place-content-center text-center">
              <span className="text-xl font-semibold tabular-nums">{compact.format(total)}</span>
              <span className="text-muted-foreground text-[11px]">total</span>
            </div>
          )}
        </div>
      )}
      {!!data.more && (
        <p className="text-muted-foreground text-xs">
          The top {data.labels.length.toLocaleString()} shown; {data.more.toLocaleString()} more not drawn.
        </p>
      )}
    </figure>
  )
}

function DataTable({ data, onSelect }: { data: ChartData; onSelect?: (label: string) => void }) {
  return (
    <div className="max-h-72 overflow-auto rounded-lg border">
      <table className="w-full text-xs">
        <thead className="text-muted-foreground bg-muted/50 sticky top-0">
          <tr>
            <th className="px-2 py-1.5 text-left font-medium" />
            {data.series.map((s) => (
              <th key={s.name} className="px-2 py-1.5 text-right font-medium">
                {s.name}
                {data.unit ? ` (${data.unit})` : ""}
              </th>
            ))}
          </tr>
        </thead>
        <tbody>
          {data.labels.map((l, i) => (
            <tr
              key={i}
              className={cn("border-t", onSelect && "hover:bg-muted/60 cursor-pointer")}
              onClick={onSelect && (() => onSelect(l))}
            >
              <td className="px-2 py-1">{l}</td>
              {data.series.map((s) => (
                <td key={s.name} className="px-2 py-1 text-right tabular-nums">
                  {fmt(s.values[i])}
                </td>
              ))}
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  )
}
