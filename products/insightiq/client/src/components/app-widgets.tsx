import { useEffect, useLayoutEffect, useMemo, useRef, useState, type ReactNode } from "react"
import { createPortal } from "react-dom"
import { Link, useNavigate } from "react-router"
import ReactGridLayout, { useContainerWidth, type Layout } from "react-grid-layout"
import {
  ArrowDown,
  ArrowUp,
  ChevronDown,
  ChevronUp,
  GripVertical,
  LayoutDashboard,
  ListTree,
  Trash2,
  X,
} from "lucide-react"
import "react-grid-layout/css/styles.css"
import "react-resizable/css/styles.css"

import { DataChart } from "@prooflix/ui/app/data-chart"
import { ErrorAlert } from "@prooflix/ui/app/error-alert"
import { Button } from "@prooflix/ui/components/ui/button"
import { Input } from "@prooflix/ui/components/ui/input"
import { Skeleton } from "@prooflix/ui/components/ui/skeleton"
import { ObjectPanel, RunButtons, RunDialog, useWidgetActions } from "@/components/app-object-panel"
import { show } from "@/components/ontology-ui"
import { FnLabel, showFn, useFunctionColumns } from "@/components/function-columns"
import { selectClass } from "@/components/set-filters"
import { useAppAggregate, useAppTable, useAppValues } from "@/lib/api"
import type {
  AppAggregate,
  AppChartWidget,
  AppFilterWidget,
  AppLayout,
  AppMetricWidget,
  AppSetWidget,
  AppTableWidget,
  AppWidget,
  Metric,
  ObjectSetDef,
  OntologyObject,
  PublishedType,
  SetFilter,
} from "@/lib/types"
import { cn } from "@/lib/utils"

/** The rows per page a table offers (its setting and its footer) */
export const PAGE_SIZES = [10, 25, 50, 100]

/** What a filter widget is set to while the app is open (never saved) */
export interface FilterValue {
  /** a list filter's ticked values (none: all) */
  values?: string[]
  text?: string
  min?: string
  max?: string
}

export const ROW_HEIGHT = 40
const MARGIN = 12

/** The type each step of a set lands on (undefined where a link isn't known). */
export function chainOf(set: ObjectSetDef, byName: Map<string, PublishedType>): (string | undefined)[] {
  const out: (string | undefined)[] = [set.type]
  for (const step of set.steps) {
    const prev = out[out.length - 1]
    out.push(prev ? byName.get(prev)?.all_links.find((k) => k.name === step.link)?.target : undefined)
  }
  return out
}

function clauses(f: AppFilterWidget, v: FilterValue | undefined): SetFilter[] {
  if (!v) return []
  if (f.control === "select") return v.values?.length ? [{ property: f.property, op: "in", value: v.values }] : []
  if (f.control === "search")
    return v.text?.trim() ? [{ property: f.property, op: "contains", value: v.text.trim() }] : []
  const out: SetFilter[] = []
  if (v.min?.trim() && !Number.isNaN(Number(v.min))) out.push({ property: f.property, op: "gte", value: Number(v.min) })
  if (v.max?.trim() && !Number.isNaN(Number(v.max))) out.push({ property: f.property, op: "lte", value: Number(v.max) })
  return out
}

/** A table's (number's, chart's) set with the app's filters in it: each on the last step of the filter's type. */
export function tableSet(
  table: AppSetWidget,
  widgets: AppWidget[],
  values: Record<string, FilterValue>,
  byName: Map<string, PublishedType>,
): ObjectSetDef {
  const set = structuredClone(table.set)
  const chain = chainOf(set, byName)
  for (const f of widgets) {
    if (f.kind !== "filter" || !f.targets.includes(table.id)) continue
    const extra = clauses(f, values[f.id])
    const at = chain.lastIndexOf(f.type)
    if (!extra.length || at < 0) continue
    if (at === 0) set.filters.push(...extra)
    else set.steps[at - 1]!.filters.push(...extra)
  }
  return set
}

/** The properties a table shows after the title: the chosen ones, else the first four. */
export function tableColumns(t: PublishedType | undefined, columns: string[]) {
  const props = (t?.properties ?? []).filter((p) => p.api_name !== t?.title)
  return columns.length ? columns.flatMap((c) => props.filter((p) => p.api_name === c)) : props.slice(0, 4)
}

function TableView({
  widget,
  set,
  byName,
  canOpen,
  preview = false,
}: {
  widget: AppTableWidget
  set: ObjectSetDef
  byName: Map<string, PublishedType>
  canOpen: boolean
  /** in the editor: the buttons show but don't run */
  preview?: boolean
}) {
  const [offset, setOffset] = useState(0)
  // rows per page: the app's setting, which whoever opens it can change for themselves (never saved)
  const [size, setSize] = useState(widget.page_size)
  useEffect(() => setSize(widget.page_size), [widget.page_size])
  const [sort, setSort] = useState({ by: widget.sort, desc: widget.desc })
  useEffect(() => setSort({ by: widget.sort, desc: widget.desc }), [widget.sort, widget.desc])
  const key = JSON.stringify(set)
  useEffect(() => setOffset(0), [key, sort.by, sort.desc])
  const page = useAppTable({ set, limit: size, offset, sort: sort.by, desc: sort.desc })
  const last = chainOf(set, byName).at(-1)
  const t = byName.get(page.data?.type ?? last ?? "")
  // function columns (fn:<name>): computed for this page's objects; scheduled ones are stored and can sort
  const fnNames = widget.columns.filter((c) => c.startsWith("fn:")).map((c) => c.slice(3))
  const keys = useMemo(() => (page.data?.objects ?? []).map((o) => String(o.pk)), [page.data])
  const fc = useFunctionColumns("apps", t?.api_name, keys, fnNames)
  const props = tableColumns(t, widget.columns)
  type Col = { key: string; prop: (typeof props)[number] } | { key: string; fn: (typeof fc.shown)[number] }
  const cols: Col[] = widget.columns.some((c) => c.startsWith("fn:"))
    ? widget.columns.flatMap((c): Col[] => {
        if (!c.startsWith("fn:")) return props.filter((p) => p.api_name === c).map((p) => ({ key: c, prop: p }))
        return fc.shown.filter((f) => f.name === c.slice(3)).map((f) => ({ key: c, fn: f }))
      })
    : props.map((p) => ({ key: p.api_name, prop: p }))
  const buttons = useWidgetActions(widget, t)
  const [run, setRun] = useState<{ run: (typeof buttons.row)[number]; obj: OntologyObject | null } | null>(null)
  const [open, setOpen] = useState<OntologyObject | null>(null)
  const select = widget.details && !preview ? setOpen : undefined
  const sortBy = (by: string) => setSort((s) => (s.by === by ? { by, desc: !s.desc } : { by, desc: false }))
  const head = (by: string, label: ReactNode) => (
    <th key={by || "title"} className="bg-card sticky top-0 px-3 py-2 font-medium">
      <button type="button" className="hover:text-foreground flex items-center gap-1" onClick={() => sortBy(by)}>
        {label}
        {sort.by === by && (sort.desc ? <ArrowDown className="size-3" /> : <ArrowUp className="size-3" />)}
      </button>
    </th>
  )
  if (page.error) return <ErrorAlert title="The table can't load" error={page.error} />
  if (!page.data) return <Skeleton className="m-3 h-[calc(100%-1.5rem)]" />
  const data = page.data
  return (
    <div className="flex min-h-0 flex-1 flex-col">
      {buttons.create.length > 0 && (
        <div className="flex flex-wrap gap-2 px-3 pb-2">
          <RunButtons runs={buttons.create} disabled={preview} onRun={(r) => setRun({ run: r, obj: null })} />
        </div>
      )}
      {run && t && <RunDialog run={run.run} type={t} obj={run.obj} onClose={() => setRun(null)} />}
      {open && (
        <ObjectPanel
          target={{ type: open.type, pk: open.pk ?? "" }}
          widget={widget}
          byName={byName}
          canOpen={canOpen}
          onClose={() => setOpen(null)}
        />
      )}
      <div className={cn("min-h-0 flex-1 overflow-auto", page.isFetching && "opacity-60")}>
        {data.objects.length === 0 ? (
          <p className="text-muted-foreground p-3 text-sm">No objects.</p>
        ) : (
          <table className="w-full text-sm">
            <thead className="text-muted-foreground text-left text-xs">
              <tr>
                {head("", t?.properties.find((p) => p.api_name === t.title)?.label || t?.title || "title")}
                {cols.map((c) =>
                  "prop" in c ? (
                    head(c.prop.api_name, c.prop.label || c.prop.api_name)
                  ) : c.fn.schedule ? (
                    head(c.key, <FnLabel f={c.fn} />)
                  ) : (
                    <th
                      key={c.key}
                      className="bg-card sticky top-0 px-3 py-2 font-medium"
                      title={fc.errors[c.fn.name] ?? "Computed for the rows on screen: it can't sort"}
                    >
                      <FnLabel f={c.fn} />
                    </th>
                  ),
                )}
                {buttons.row.length > 0 && <th className="bg-card sticky top-0 px-3 py-2 font-medium">Actions</th>}
              </tr>
            </thead>
            <tbody>
              {data.objects.map((o) => (
                <tr
                  key={o.pk}
                  className={cn("hover:bg-muted/40 border-t", select && "cursor-pointer")}
                  onClick={select && (() => select(o))}
                >
                  <td className="px-3 py-1.5">
                    {select ? (
                      // a button too, so the keyboard opens it
                      <button
                        type="button"
                        className="text-left font-medium text-violet-700 hover:underline dark:text-violet-300"
                        onClick={(e) => {
                          e.stopPropagation()
                          select(o)
                        }}
                      >
                        {show(o.title)}
                      </button>
                    ) : canOpen ? (
                      <Link
                        to={`/objects/${o.type}/${encodeURIComponent(o.pk ?? "")}`}
                        className="text-left font-medium text-violet-700 hover:underline dark:text-violet-300"
                      >
                        {show(o.title)}
                      </Link>
                    ) : (
                      <span className="font-medium">{show(o.title)}</span>
                    )}
                  </td>
                  {cols.map((c) =>
                    "prop" in c ? (
                      <td key={c.key} className="px-3 py-1.5 tabular-nums">
                        {show(o.properties[c.prop.api_name])}
                      </td>
                    ) : (
                      <td
                        key={c.key}
                        className={cn("px-3 py-1.5 tabular-nums", fc.loading && "opacity-60")}
                        title={fc.errors[c.fn.name]}
                      >
                        {fc.values[String(o.pk)] && c.fn.name in fc.values[String(o.pk)]!
                          ? showFn(fc.values[String(o.pk)]![c.fn.name])
                          : fc.errors[c.fn.name]
                            ? "⚠"
                            : "…"}
                      </td>
                    ),
                  )}
                  {buttons.row.length > 0 && (
                    <td className="px-3 py-1">
                      <div className="flex gap-1.5">
                        <RunButtons runs={buttons.row} disabled={preview} onRun={(r) => setRun({ run: r, obj: o })} />
                      </div>
                    </td>
                  )}
                </tr>
              ))}
            </tbody>
          </table>
        )}
      </div>
      <div className="flex items-center gap-2 border-t px-3 py-1.5 text-xs">
        <span className="text-muted-foreground">
          {data.objects.length
            ? `${(offset + 1).toLocaleString()}–${(offset + data.objects.length).toLocaleString()} of ${data.total.toLocaleString()}`
            : "0 objects"}
        </span>
        <label className="text-muted-foreground ml-auto flex items-center gap-1.5">
          Rows per page
          <select
            className="bg-background text-foreground h-7 rounded-md border px-1.5 text-xs"
            value={size}
            onChange={(e) => {
              const n = Number(e.target.value)
              setOffset(Math.floor(offset / n) * n) // keep the first row shown on the page
              setSize(n)
            }}
          >
            {PAGE_SIZES.map((n) => (
              <option key={n}>{n}</option>
            ))}
          </select>
        </label>
        <Button
          size="sm"
          variant="ghost"
          className="h-7"
          disabled={offset === 0 || page.isFetching}
          onClick={() => setOffset(Math.max(0, offset - size))}
        >
          Previous
        </Button>
        <Button
          size="sm"
          variant="ghost"
          className="h-7"
          disabled={!data.more || page.isFetching}
          onClick={() => setOffset(offset + size)}
        >
          Next
        </Button>
      </div>
    </div>
  )
}

const METRIC_LABEL = { count: "Count", sum: "Sum", avg: "Average", min: "Minimum", max: "Maximum" } as const

/** The metric of its type a number or a chart measures with, when it names one */
function metricOf(w: { measure?: string; set: ObjectSetDef }, byName: Map<string, PublishedType>): Metric | undefined {
  if (!w.measure) return undefined
  return byName.get(chainOf(w.set, byName).at(-1) ?? "")?.metrics?.find((m) => m.api_name === w.measure)
}

/** What a number or a chart measures, in words: "Sum of balance", "Count of Accounts", a metric's label */
export function measureLabel(w: AppMetricWidget | AppChartWidget, byName: Map<string, PublishedType>) {
  const t = byName.get(chainOf(w.set, byName).at(-1) ?? "")
  if (w.measure) return metricOf(w, byName)?.label || w.measure
  if (w.metric === "count") return `Count of ${t?.plural || t?.api_name || "objects"}`
  const p = t?.properties.find((x) => x.api_name === w.property)
  return `${METRIC_LABEL[w.metric]} of ${p?.label || w.property}`
}

const big = (v: number | null | undefined) =>
  v == null ? "–" : v.toLocaleString(undefined, { maximumFractionDigits: Math.abs(v) < 100 ? 2 : 0 })

/** A value as its metric shows it: a percent is a ratio times 100, with the metric's decimals */
function shownValue(v: number | null | undefined, shown: AppAggregate["shown"]) {
  if (!shown) return big(v)
  if (v == null) return "–"
  const n = shown.format === "percent" ? v * 100 : v
  const text = n.toLocaleString(undefined, {
    minimumFractionDigits: shown.decimals,
    maximumFractionDigits: shown.decimals,
  })
  return shown.format === "percent" ? `${text}%` : text
}

// ------------------------------------------------------------ drill-down: the objects behind a number or a bar

/** The objects behind a number or a chart's group, shown in a side panel */
export interface Drill {
  title: string
  detail: string
  set: ObjectSetDef
}

const EMPTY = "(empty)" // a group of objects with no value (object_sets.EMPTY)

/** The set with more filters on one of its steps (0: the start) */
function narrowed(set: ObjectSetDef, at: number, extra: SetFilter[]): ObjectSetDef {
  const out = structuredClone(set)
  if (!extra.length || at < 0) return out
  if (at === 0) out.filters.push(...extra)
  else out.steps[at - 1]!.filters.push(...extra)
  return out
}

/** The objects behind a measure over a set: the set, with the metric's filters on its last step */
export function measuredSet(set: ObjectSetDef, measure: string | undefined, byName: Map<string, PublishedType>) {
  const chain = chainOf(set, byName)
  return narrowed(
    set,
    chain.length - 1,
    metricFilters(metricOf({ measure, set }, byName), byName.get(chain.at(-1) ?? "")),
  )
}

/** The objects a metric measures: those its filters keep (a ratio: its numerator's, the part it counts) */
export function metricFilters(m: Metric | undefined, t: PublishedType | undefined): SetFilter[] {
  if (!m) return []
  if (m.agg === "ratio") return t?.metrics?.find((x) => x.api_name === m.numerator)?.filters ?? []
  return m.filters ?? []
}

const iso = (d: Date) => d.toISOString().slice(0, 10)

/** A date group's first day and the day after its last: 2024-03 → [2024-03-01, 2024-04-01) */
export function bucketRange(bucket: AppChartWidget["bucket"], label: string): [string, string] | null {
  const utc = (y: number, m: number, d = 1) => new Date(Date.UTC(y, m, d))
  if (bucket === "day" || bucket === "week") {
    const d = new Date(`${label}T00:00:00Z`)
    if (Number.isNaN(d.getTime())) return null
    const end = new Date(d)
    end.setUTCDate(d.getUTCDate() + (bucket === "day" ? 1 : 7))
    return [iso(d), iso(end)]
  }
  if (bucket === "month") {
    const [y, m] = label.split("-").map(Number)
    return y && m ? [iso(utc(y, m - 1)), iso(utc(y, m))] : null
  }
  if (bucket === "quarter") {
    const q = /^(\d{4}) Q([1-4])$/.exec(label)
    if (!q) return null
    const y = Number(q[1]),
      first = (Number(q[2]) - 1) * 3
    return [iso(utc(y, first)), iso(utc(y, first + 3))]
  }
  if (bucket === "year") {
    const y = Number(label)
    return y ? [iso(utc(y, 0)), iso(utc(y + 1, 0))] : null
  }
  return null
}

/** The set of a chart's group: its group's value (or date range) on the step it groups by, and the metric's filters */
export function groupSet(
  widget: { group_by: string; bucket: AppChartWidget["bucket"]; measure?: string; set: ObjectSetDef },
  set: ObjectSetDef,
  label: string,
  byName: Map<string, PublishedType>,
) {
  const chain = chainOf(set, byName)
  const [typeName, prop] = widget.group_by.includes(".") ? widget.group_by.split(".") : [undefined, widget.group_by]
  const at = typeName ? chain.lastIndexOf(typeName) : chain.length - 1
  let where: SetFilter[]
  if (label === EMPTY) where = [{ property: prop!, op: "is_null" }]
  else if (widget.bucket !== "none") {
    const range = bucketRange(widget.bucket, label)
    where = range
      ? [
          { property: prop!, op: "gte", value: range[0] },
          { property: prop!, op: "lt", value: range[1] },
        ]
      : []
  } else where = [{ property: prop!, op: "in", value: [label] }]
  const last = byName.get(chain.at(-1) ?? "")
  return narrowed(narrowed(set, at, where), chain.length - 1, metricFilters(metricOf(widget, byName), last))
}

/** The objects behind a number or a bar, in a panel over the app's right side: a table, and Open as an object set */
function DrillPanel({
  drill,
  byName,
  canOpen,
  onClose,
}: {
  drill: Drill
  byName: Map<string, PublishedType>
  canOpen: boolean
  onClose: () => void
}) {
  const navigate = useNavigate()
  useEffect(() => {
    const onKey = (e: KeyboardEvent) => e.key === "Escape" && onClose()
    window.addEventListener("keydown", onKey)
    return () => window.removeEventListener("keydown", onKey)
  }, [onClose])
  const table: AppTableWidget = {
    id: "drill",
    kind: "table",
    title: "",
    layout: { x: 0, y: 0, w: 12, h: 8 },
    set: drill.set,
    columns: [],
    sort: "",
    desc: false,
    page_size: 25,
  }
  return createPortal(
    <div className="fixed inset-0 z-50 flex justify-end" role="dialog" aria-label={drill.title}>
      <button type="button" aria-label="Close" className="absolute inset-0 bg-black/20" onClick={onClose} />
      <aside className="bg-card relative flex h-full w-full max-w-2xl flex-col border-l shadow-xl">
        <div className="flex items-start gap-2 border-b px-4 py-3">
          <ListTree className="mt-0.5 size-4 shrink-0 text-violet-500" />
          <div className="min-w-0 flex-1">
            <p className="truncate text-sm font-semibold">{drill.title}</p>
            <p className="text-muted-foreground text-xs">{drill.detail}</p>
          </div>
          {canOpen && (
            <Button
              size="sm"
              variant="outline"
              onClick={() => navigate("/objects/sets", { state: { set: drill.set } })}
            >
              Open as an object set
            </Button>
          )}
          <Button size="icon" variant="ghost" className="size-8" aria-label="Close" onClick={onClose}>
            <X />
          </Button>
        </div>
        <div className="flex min-h-0 flex-1 flex-col">
          <TableView key={JSON.stringify(drill.set)} widget={table} set={drill.set} byName={byName} canOpen={canOpen} />
        </div>
      </aside>
    </div>,
    document.body,
  )
}

function MetricView({
  widget,
  set,
  byName,
  onDrill,
}: {
  widget: AppMetricWidget
  set: ObjectSetDef
  byName: Map<string, PublishedType>
  onDrill?: (d: Drill) => void
}) {
  const r = useAppAggregate({
    set,
    measure: widget.measure || undefined,
    metric: widget.metric,
    property: widget.property,
  })
  if (r.error) return <ErrorAlert title="The number can't load" error={r.error} />
  if (!r.data) return <Skeleton className="m-3 h-[calc(100%-1.5rem)]" />
  const m = metricOf(widget, byName)
  // no objects: a count or a sum is 0, an average, minimum, maximum or ratio has no value
  const zero = m ? ["count", "count_distinct", "sum"].includes(m.agg) : ["count", "sum"].includes(widget.metric)
  const value = r.data.rows[0]?.value ?? (zero ? 0 : null)
  const label = measureLabel(widget, byName)
  const chain = chainOf(set, byName)
  const t = byName.get(chain.at(-1) ?? "")
  const drill = () =>
    onDrill?.({
      title: widget.title || label,
      detail:
        m?.agg === "ratio"
          ? `The ${t?.plural || t?.api_name || "objects"} counted in ${label}`
          : `The ${t?.plural || t?.api_name || "objects"} behind ${label}`,
      set: narrowed(set, chain.length - 1, metricFilters(m, t)),
    })
  const body = (
    <>
      <span className="truncate text-3xl font-semibold tracking-tight tabular-nums" title={String(value ?? "")}>
        {shownValue(value, r.data.shown)}
        {r.data.unit && r.data.shown?.format !== "percent" && (
          <span className="text-muted-foreground ml-1 text-base font-normal">{r.data.unit}</span>
        )}
      </span>
      <span className="text-muted-foreground truncate text-xs">{label}</span>
    </>
  )
  const cls = cn("flex min-h-0 flex-1 flex-col justify-center px-3 pb-3 text-left", r.isFetching && "opacity-60")
  return onDrill ? (
    <button type="button" className={cn(cls, "hover:bg-muted/40 rounded-b-xl")} onClick={drill} title="See the objects">
      {body}
    </button>
  ) : (
    <div className={cls}>{body}</div>
  )
}

function ChartView({
  widget,
  set,
  byName,
  onDrill,
}: {
  widget: AppChartWidget
  set: ObjectSetDef
  byName: Map<string, PublishedType>
  onDrill?: (d: Drill) => void
}) {
  const r = useAppAggregate(
    {
      set,
      measure: widget.measure || undefined,
      metric: widget.metric,
      property: widget.property,
      group_by: widget.group_by,
      bucket: widget.bucket,
      order: widget.bucket === "none" ? "value_desc" : "label",
      limit: widget.limit,
    },
    !!widget.group_by,
  )
  const data = useMemo(
    () =>
      r.data && {
        kind: widget.chart,
        title: `${measureLabel(widget, byName)} by ${widget.group_by.replace(".", " ")}${
          widget.bucket === "none" ? "" : ` (${widget.bucket})`
        }`,
        labels: r.data.rows.map((x) => x.group),
        // a percent metric is drawn as a percent (a ratio times 100)
        series: [
          {
            name: measureLabel(widget, byName),
            values: r.data.rows.map((x) =>
              x.value != null && r.data!.shown?.format === "percent" ? Math.round(x.value * 10000) / 100 : x.value,
            ),
          },
        ],
        unit: r.data.shown?.format === "percent" ? "%" : r.data.unit,
        more: Math.max(0, r.data.groups_total - r.data.rows.length),
      },
    [r.data, widget, byName],
  )
  if (!widget.group_by) return <p className="text-muted-foreground p-3 text-sm">Choose what to group by.</p>
  if (r.error) return <ErrorAlert title="The chart can't load" error={r.error} />
  if (!data) return <Skeleton className="m-3 h-[calc(100%-1.5rem)]" />
  if (data.labels.length === 0) return <p className="text-muted-foreground p-3 text-sm">No objects.</p>
  return (
    <div className={cn("min-h-0 flex-1 overflow-auto px-1 pb-1", r.isFetching && "opacity-60")}>
      {/* the chart's own kind switcher stays: viewers may look at it another way (not saved) */}
      <DataChart
        key={widget.chart}
        data={data}
        className="rounded-none border-0 bg-none p-2 shadow-none"
        onSelect={
          onDrill &&
          ((label) => {
            const t = byName.get(chainOf(set, byName).at(-1) ?? "")
            onDrill({
              title: `${widget.title || measureLabel(widget, byName)}: ${label}`,
              detail: `The ${t?.plural || t?.api_name || "objects"} in ${label} (${widget.group_by.replace(".", " ")}${
                widget.bucket === "none" ? "" : `, ${widget.bucket}`
              })`,
              set: groupSet(widget, set, label, byName),
            })
          })
        }
      />
    </div>
  )
}

/** A text field that tells its value after typing stops (a search or a range bound). */
function Debounced({
  value,
  onChange,
  ...props
}: { value: string; onChange: (v: string) => void } & Omit<React.ComponentProps<typeof Input>, "value" | "onChange">) {
  const [text, setText] = useState(value)
  useEffect(() => setText(value), [value])
  useEffect(() => {
    if (text === value) return
    const timer = setTimeout(() => onChange(text), 400)
    return () => clearTimeout(timer)
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [text])
  return <Input {...props} value={text} onChange={(e) => setText(e.target.value)} />
}

/**
 * A list filter's control: a button that opens a list of the values with checkboxes (none ticked: all). The list
 * is drawn on the page body, so the widget's frame doesn't cut it off.
 */
function MultiSelect({
  label,
  options,
  more,
  picked,
  onChange,
}: {
  label: string
  options: { value: string; count: number }[]
  more: boolean
  picked: string[]
  onChange: (picked: string[]) => void
}) {
  const [open, setOpen] = useState(false)
  const [find, setFind] = useState("")
  const [at, setAt] = useState<{ left: number; top: number; width: number } | null>(null)
  const button = useRef<HTMLButtonElement>(null)
  const panel = useRef<HTMLDivElement>(null)

  // under the button, following it while the page scrolls
  useLayoutEffect(() => {
    if (!open) return
    const place = () => {
      const r = button.current?.getBoundingClientRect()
      if (r) setAt({ left: r.left, top: r.bottom + 4, width: Math.max(r.width, 220) })
    }
    place()
    window.addEventListener("scroll", place, true)
    window.addEventListener("resize", place)
    return () => {
      window.removeEventListener("scroll", place, true)
      window.removeEventListener("resize", place)
    }
  }, [open])

  // a click outside or Esc closes it
  useEffect(() => {
    if (!open) return
    const down = (e: MouseEvent) => {
      const t = e.target as Node
      if (!button.current?.contains(t) && !panel.current?.contains(t)) setOpen(false)
    }
    const key = (e: KeyboardEvent) => e.key === "Escape" && setOpen(false)
    document.addEventListener("mousedown", down)
    document.addEventListener("keydown", key)
    return () => {
      document.removeEventListener("mousedown", down)
      document.removeEventListener("keydown", key)
    }
  }, [open])

  const toggle = (v: string) => onChange(picked.includes(v) ? picked.filter((x) => x !== v) : [...picked, v])
  const shown = options.filter((o) => o.value.toLowerCase().includes(find.trim().toLowerCase()))
  const summary = picked.length === 0 ? "All" : picked.length <= 2 ? picked.join(", ") : `${picked.length} selected`
  return (
    <>
      <button
        ref={button}
        type="button"
        aria-label={label}
        aria-haspopup="listbox"
        aria-expanded={open}
        onMouseDown={(e) => e.stopPropagation()}
        onClick={() => setOpen((o) => !o)}
        className={cn(selectClass, "flex w-full items-center gap-2 text-left")}
      >
        <span className={cn("min-w-0 flex-1 truncate", picked.length === 0 && "text-muted-foreground")}>{summary}</span>
        <ChevronDown className="text-muted-foreground size-4 shrink-0" />
      </button>
      {open &&
        at &&
        createPortal(
          <div
            ref={panel}
            role="listbox"
            aria-multiselectable
            aria-label={label}
            style={{ left: at.left, top: at.top, width: at.width }}
            className="bg-popover text-popover-foreground fixed z-50 grid max-h-80 grid-rows-[auto_1fr_auto] rounded-md border shadow-md"
          >
            {options.length > 8 ? (
              <div className="border-b p-1.5">
                <Input
                  autoFocus
                  value={find}
                  placeholder="Find a value…"
                  className="h-8"
                  onChange={(e) => setFind(e.target.value)}
                />
              </div>
            ) : (
              <span />
            )}
            <div className="overflow-auto p-1">
              {shown.length === 0 && <p className="text-muted-foreground px-2 py-1.5 text-sm">No values.</p>}
              {shown.map((o) => (
                <label
                  key={o.value}
                  role="option"
                  aria-selected={picked.includes(o.value)}
                  className="hover:bg-muted flex cursor-pointer items-center gap-2 rounded-sm px-2 py-1.5 text-sm"
                >
                  <input
                    type="checkbox"
                    className="size-4 accent-violet-500"
                    checked={picked.includes(o.value)}
                    onChange={() => toggle(o.value)}
                  />
                  <span className="min-w-0 flex-1 truncate">{o.value}</span>
                  <span className="text-muted-foreground text-xs tabular-nums">{o.count.toLocaleString()}</span>
                </label>
              ))}
              {more && (
                <p className="text-muted-foreground px-2 py-1.5 text-xs">The 50 most common values are listed.</p>
              )}
            </div>
            <div className="flex items-center gap-2 border-t px-2 py-1.5 text-xs">
              <span className="text-muted-foreground">
                {picked.length ? `${picked.length} of ${options.length}` : "None ticked: all"}
              </span>
              <button
                type="button"
                className="text-violet-700 hover:underline disabled:opacity-40 dark:text-violet-300 ml-auto"
                disabled={picked.length === 0}
                onClick={() => onChange([])}
              >
                Clear
              </button>
              <button
                type="button"
                className="text-violet-700 hover:underline disabled:opacity-40 dark:text-violet-300"
                disabled={shown.length === 0}
                onClick={() => onChange([...new Set([...picked, ...shown.map((o) => o.value)])])}
              >
                {find.trim() ? "Tick these" : "Tick all"}
              </button>
            </div>
          </div>,
          document.body,
        )}
    </>
  )
}

function FilterView({
  widget,
  value,
  onChange,
}: {
  widget: AppFilterWidget
  value: FilterValue
  onChange: (v: FilterValue) => void
}) {
  const values = useAppValues(widget.control === "select" ? widget.type : "", widget.property)
  if (widget.control === "select")
    return (
      <div className="px-3 pb-3">
        <MultiSelect
          label={widget.title || widget.property}
          options={values.data?.values ?? []}
          more={values.data?.more ?? false}
          picked={value.values ?? []}
          onChange={(picked) => onChange({ values: picked.length ? picked : undefined })}
        />
        {values.error && <p className="text-status-failed mt-1 text-xs">The values can't load.</p>}
      </div>
    )
  if (widget.control === "search")
    return (
      <div className="px-3 pb-3">
        <Debounced
          placeholder={`Search ${widget.property}…`}
          value={value.text ?? ""}
          onChange={(text) => onChange({ text })}
          aria-label={widget.title || widget.property}
        />
      </div>
    )
  return (
    <div className="flex items-center gap-2 px-3 pb-3">
      <Debounced
        type="number"
        placeholder="min"
        value={value.min ?? ""}
        onChange={(min) => onChange({ ...value, min })}
        aria-label={`${widget.title || widget.property} from`}
      />
      <span className="text-muted-foreground text-xs">to</span>
      <Debounced
        type="number"
        placeholder="max"
        value={value.max ?? ""}
        onChange={(max) => onChange({ ...value, max })}
        aria-label={`${widget.title || widget.property} to`}
      />
    </div>
  )
}

/** The widgets in reading order: top to bottom, then left to right (as they stack on a narrow screen). */
const readingOrder = (widgets: AppWidget[]) =>
  [...widgets].sort((a, b) => a.layout.y - b.layout.y || a.layout.x - b.layout.x)

const overlaps = (a: AppLayout, b: AppLayout) =>
  a.x < b.x + b.w && b.x < a.x + a.w && a.y < b.y + b.h && b.y < a.y + a.h

/**
 * Moves a widget one place up or down in reading order: it takes the place of the widget before (or after) it,
 * which goes right below it; then every widget slides up as far as it can without overlapping another.
 */
export function moveWidget(widgets: AppWidget[], id: string, dir: -1 | 1): AppWidget[] {
  const order = readingOrder(widgets)
  const at = order.findIndex((w) => w.id === id)
  const [upper, lower] = dir === -1 ? [order[at - 1], order[at]] : [order[at], order[at + 1]]
  if (at < 0 || !upper || !lower) return widgets
  // the lower widget takes the upper one's place; the upper one goes right below it
  const placed: Record<string, AppLayout> = {
    [lower.id]: { ...lower.layout, x: upper.layout.x, y: upper.layout.y },
    [upper.id]: { ...upper.layout, x: lower.layout.x, y: upper.layout.y + lower.layout.h },
  }
  if (placed[lower.id]!.x + placed[lower.id]!.w > 12) placed[lower.id]!.x = 12 - placed[lower.id]!.w
  if (placed[upper.id]!.x + placed[upper.id]!.w > 12) placed[upper.id]!.x = 12 - placed[upper.id]!.w
  // the swapped pair first, then the others in reading order: each pushed down below what it overlaps
  const queue = [lower.id, upper.id, ...order.filter((w) => w.id !== lower.id && w.id !== upper.id).map((w) => w.id)]
  const byId = new Map(widgets.map((w) => [w.id, w]))
  const done: AppLayout[] = []
  const out: Record<string, AppLayout> = {}
  for (const wid of queue) {
    const l = { ...(placed[wid] ?? byId.get(wid)!.layout) }
    while (done.some((d) => overlaps(d, l))) l.y++
    done.push(l)
    out[wid] = l
  }
  // compact: slide each widget up (top ones first) while nothing is in the way
  for (const l of [...done].sort((a, b) => a.y - b.y)) {
    while (l.y > 0 && !done.some((d) => d !== l && overlaps(d, { ...l, y: l.y - 1 }))) l.y--
  }
  return widgets.map((w) => ({ ...w, layout: out[w.id]! }))
}

function WidgetFrame({
  widget,
  editable,
  selected,
  onSelect,
  onRemove,
  onMove,
  first = false,
  last = false,
  children,
}: {
  widget: AppWidget
  editable: boolean
  selected: boolean
  onSelect?: () => void
  onRemove?: () => void
  onMove?: (dir: -1 | 1) => void
  first?: boolean
  last?: boolean
  children: ReactNode
}) {
  const title = widget.title || (widget.kind === "filter" ? widget.property : widget.kind === "table" ? "" : "")
  return (
    <div
      onMouseDown={editable ? onSelect : undefined}
      className={cn(
        "bg-card flex h-full flex-col overflow-hidden rounded-xl border shadow-xs",
        editable && "cursor-default",
        selected && "ring-2 ring-violet-500",
      )}
    >
      {(title || editable) && (
        <div
          className={cn(
            "flex shrink-0 items-center gap-1.5 px-3 pt-2.5 pb-1.5",
            widget.kind === "text" && !editable && "pb-0",
          )}
        >
          {editable && (
            <span className="app-drag text-muted-foreground -ml-1 cursor-grab" title="Drag to move">
              <GripVertical className="size-4" />
            </span>
          )}
          <span
            className={cn(
              "min-w-0 flex-1 truncate",
              widget.kind === "filter" ? "text-muted-foreground text-xs font-medium" : "text-sm font-semibold",
            )}
          >
            {title || <span className="text-muted-foreground font-normal italic">Untitled {widget.kind}</span>}
          </span>
          {editable &&
            onMove &&
            ([-1, 1] as const).map((dir) => (
              <Button
                key={dir}
                variant="ghost"
                size="icon"
                className="size-6"
                disabled={dir === -1 ? first : last}
                aria-label={dir === -1 ? "Move widget up" : "Move widget down"}
                title={dir === -1 ? "Move up (before the widget above)" : "Move down (after the widget below)"}
                onMouseDown={(e) => e.stopPropagation()}
                onClick={() => onMove(dir)}
              >
                {dir === -1 ? <ChevronUp className="size-3.5" /> : <ChevronDown className="size-3.5" />}
              </Button>
            ))}
          {editable && (
            <Button
              variant="ghost"
              size="icon"
              className="size-6"
              aria-label="Remove widget"
              onMouseDown={(e) => e.stopPropagation()}
              onClick={onRemove}
            >
              <Trash2 className="size-3.5" />
            </Button>
          )}
        </div>
      )}
      {children}
    </div>
  )
}

/** The widgets on the 12-column grid: dragged and resized while editing; stacked on narrow screens. */
export function AppCanvas({
  widgets,
  byName,
  editable = false,
  selected,
  onSelect,
  onLayout,
  onRemove,
  onMove,
  canOpen,
}: {
  widgets: AppWidget[]
  byName: Map<string, PublishedType>
  editable?: boolean
  selected?: string | null
  onSelect?: (id: string) => void
  onLayout?: (layouts: Record<string, AppLayout>) => void
  onRemove?: (id: string) => void
  /** move a widget one place up or down in reading order (the editor's arrows) */
  onMove?: (id: string, dir: -1 | 1) => void
  canOpen: boolean
}) {
  const { width, containerRef, mounted } = useContainerWidth()
  const [values, setValues] = useState<Record<string, FilterValue>>({})
  // the objects behind a number or a bar the viewer clicked (not while the app is edited: a click selects there)
  const [drill, setDrill] = useState<Drill | null>(null)
  const onDrill = editable ? undefined : setDrill
  const narrow = width > 0 && width < 640
  const layout = useMemo<Layout>(
    () =>
      widgets.map((w) => ({
        i: w.id,
        ...w.layout,
        minW: w.kind === "table" || w.kind === "chart" ? 3 : 2,
        minH: w.kind === "table" || w.kind === "chart" ? 4 : w.kind === "filter" || w.kind === "metric" ? 2 : 1,
      })),
    [widgets],
  )
  const order = readingOrder(widgets).map((w) => w.id)
  const render = (w: AppWidget) => (
    <WidgetFrame
      widget={w}
      editable={editable}
      selected={editable && selected === w.id}
      onSelect={() => onSelect?.(w.id)}
      onRemove={() => onRemove?.(w.id)}
      onMove={onMove && ((dir) => onMove(w.id, dir))}
      first={order[0] === w.id}
      last={order.at(-1) === w.id}
    >
      {w.kind === "table" ? (
        <TableView
          widget={w}
          set={tableSet(w, widgets, values, byName)}
          byName={byName}
          canOpen={canOpen}
          preview={editable}
        />
      ) : w.kind === "metric" ? (
        <MetricView widget={w} set={tableSet(w, widgets, values, byName)} byName={byName} onDrill={onDrill} />
      ) : w.kind === "chart" ? (
        <ChartView widget={w} set={tableSet(w, widgets, values, byName)} byName={byName} onDrill={onDrill} />
      ) : w.kind === "filter" ? (
        <FilterView
          widget={w}
          value={values[w.id] ?? {}}
          onChange={(v) => setValues((all) => ({ ...all, [w.id]: v }))}
        />
      ) : (
        <p className="text-muted-foreground min-h-0 flex-1 overflow-auto px-3 pb-3 text-sm whitespace-pre-wrap">
          {w.text}
        </p>
      )}
    </WidgetFrame>
  )
  const changed = (next: Layout) => {
    if (!onLayout) return
    const out: Record<string, AppLayout> = {}
    for (const item of next) out[item.i] = { x: item.x, y: item.y, w: item.w, h: item.h }
    onLayout(out)
  }
  return (
    <div
      ref={containerRef}
      className="[&_.react-grid-item.react-grid-placeholder]:rounded-xl [&_.react-grid-item.react-grid-placeholder]:!bg-violet-500"
    >
      {widgets.length === 0 ? (
        <div className="text-muted-foreground grid place-items-center gap-2 rounded-xl border border-dashed p-12 text-center text-sm">
          <LayoutDashboard className="size-8 opacity-50" />
          {editable ? "Add a table, a filter or a text from the bar above." : "This app has no widgets yet."}
        </div>
      ) : !mounted ? null : narrow ? (
        <div className="grid gap-3">
          {readingOrder(widgets).map((w) => (
            <div key={w.id} style={{ height: w.layout.h * ROW_HEIGHT + (w.layout.h - 1) * MARGIN }}>
              {render(w)}
            </div>
          ))}
        </div>
      ) : (
        <ReactGridLayout
          layout={layout}
          width={width}
          gridConfig={{ cols: 12, rowHeight: ROW_HEIGHT, margin: [MARGIN, MARGIN], containerPadding: [0, 0] }}
          dragConfig={{ enabled: editable, handle: ".app-drag" }}
          resizeConfig={{ enabled: editable }}
          onLayoutChange={editable ? changed : undefined}
        >
          {widgets.map((w) => (
            <div key={w.id}>{render(w)}</div>
          ))}
        </ReactGridLayout>
      )}
      {drill && <DrillPanel drill={drill} byName={byName} canOpen={canOpen} onClose={() => setDrill(null)} />}
    </div>
  )
}
