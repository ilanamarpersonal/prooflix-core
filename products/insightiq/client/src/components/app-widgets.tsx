import { useEffect, useMemo, useState, type ReactNode } from "react"
import { Link } from "react-router"
import ReactGridLayout, { useContainerWidth, type Layout } from "react-grid-layout"
import { ArrowDown, ArrowUp, GripVertical, LayoutDashboard, Trash2 } from "lucide-react"
import "react-grid-layout/css/styles.css"
import "react-resizable/css/styles.css"

import { ErrorAlert } from "@prooflix/ui/app/error-alert"
import { Button } from "@prooflix/ui/components/ui/button"
import { Input } from "@prooflix/ui/components/ui/input"
import { Skeleton } from "@prooflix/ui/components/ui/skeleton"
import { show } from "@/components/ontology-ui"
import { selectClass } from "@/components/set-filters"
import { useAppTable, useAppValues } from "@/lib/api"
import type {
  AppFilterWidget,
  AppLayout,
  AppTableWidget,
  AppWidget,
  ObjectSetDef,
  PublishedType,
  SetFilter,
} from "@/lib/types"
import { cn } from "@/lib/utils"

/** The rows per page a table offers (its setting and its footer) */
export const PAGE_SIZES = [10, 25, 50, 100]

/** What a filter widget is set to while the app is open (never saved) */
export interface FilterValue {
  value?: string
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
  if (f.control === "select") return v.value ? [{ property: f.property, op: "in", value: [v.value] }] : []
  if (f.control === "search")
    return v.text?.trim() ? [{ property: f.property, op: "contains", value: v.text.trim() }] : []
  const out: SetFilter[] = []
  if (v.min?.trim() && !Number.isNaN(Number(v.min))) out.push({ property: f.property, op: "gte", value: Number(v.min) })
  if (v.max?.trim() && !Number.isNaN(Number(v.max))) out.push({ property: f.property, op: "lte", value: Number(v.max) })
  return out
}

/** A table's set with the app's filters in it: each on the last step of the filter's type. */
export function tableSet(
  table: AppTableWidget,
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
}: {
  widget: AppTableWidget
  set: ObjectSetDef
  byName: Map<string, PublishedType>
  canOpen: boolean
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
  const cols = tableColumns(t, widget.columns)
  const sortBy = (by: string) => setSort((s) => (s.by === by ? { by, desc: !s.desc } : { by, desc: false }))
  const head = (by: string, label: string) => (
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
      <div className={cn("min-h-0 flex-1 overflow-auto", page.isFetching && "opacity-60")}>
        {data.objects.length === 0 ? (
          <p className="text-muted-foreground p-3 text-sm">No objects.</p>
        ) : (
          <table className="w-full text-sm">
            <thead className="text-muted-foreground text-left text-xs">
              <tr>
                {head("", t?.properties.find((p) => p.api_name === t.title)?.label || t?.title || "title")}
                {cols.map((p) => head(p.api_name, p.label || p.api_name))}
              </tr>
            </thead>
            <tbody>
              {data.objects.map((o) => (
                <tr key={o.pk} className="hover:bg-muted/40 border-t">
                  <td className="px-3 py-1.5">
                    {canOpen ? (
                      <Link
                        to={`/objects/${o.type}/${encodeURIComponent(o.pk ?? "")}`}
                        className="font-medium text-violet-700 hover:underline dark:text-violet-300"
                      >
                        {show(o.title)}
                      </Link>
                    ) : (
                      <span className="font-medium">{show(o.title)}</span>
                    )}
                  </td>
                  {cols.map((p) => (
                    <td key={p.api_name} className="px-3 py-1.5 tabular-nums">
                      {show(o.properties[p.api_name])}
                    </td>
                  ))}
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
        <select
          className={cn(selectClass, "w-full")}
          value={value.value ?? ""}
          onChange={(e) => onChange({ value: e.target.value || undefined })}
          aria-label={widget.title || widget.property}
        >
          <option value="">All</option>
          {(values.data?.values ?? []).map((v) => (
            <option key={v.value} value={v.value}>
              {v.value} ({v.count.toLocaleString()})
            </option>
          ))}
        </select>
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

function WidgetFrame({
  widget,
  editable,
  selected,
  onSelect,
  onRemove,
  children,
}: {
  widget: AppWidget
  editable: boolean
  selected: boolean
  onSelect?: () => void
  onRemove?: () => void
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
  canOpen,
}: {
  widgets: AppWidget[]
  byName: Map<string, PublishedType>
  editable?: boolean
  selected?: string | null
  onSelect?: (id: string) => void
  onLayout?: (layouts: Record<string, AppLayout>) => void
  onRemove?: (id: string) => void
  canOpen: boolean
}) {
  const { width, containerRef, mounted } = useContainerWidth()
  const [values, setValues] = useState<Record<string, FilterValue>>({})
  const narrow = width > 0 && width < 640
  const layout = useMemo<Layout>(
    () =>
      widgets.map((w) => ({
        i: w.id,
        ...w.layout,
        minW: w.kind === "table" ? 3 : 2,
        minH: w.kind === "table" ? 4 : w.kind === "filter" ? 2 : 1,
      })),
    [widgets],
  )
  const render = (w: AppWidget) => (
    <WidgetFrame
      widget={w}
      editable={editable}
      selected={editable && selected === w.id}
      onSelect={() => onSelect?.(w.id)}
      onRemove={() => onRemove?.(w.id)}
    >
      {w.kind === "table" ? (
        <TableView widget={w} set={tableSet(w, widgets, values, byName)} byName={byName} canOpen={canOpen} />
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
          {[...widgets]
            .sort((a, b) => a.layout.y - b.layout.y || a.layout.x - b.layout.x)
            .map((w) => (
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
    </div>
  )
}
