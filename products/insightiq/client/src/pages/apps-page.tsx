import { useEffect, useMemo, useState } from "react"
import { Link, useNavigate, useParams } from "react-router"
import { useMutation, useQueryClient } from "@tanstack/react-query"
import {
  ArrowDown,
  ArrowUp,
  ChartColumn,
  Filter,
  Hash,
  LayoutDashboard,
  Pencil,
  Plus,
  Save,
  Share2,
  Table2,
  Trash2,
  Type,
  Waypoints,
  X,
} from "lucide-react"

import { ErrorAlert } from "@prooflix/ui/app/error-alert"
import { PageHeader } from "@prooflix/ui/app/page-header"
import { useAuthStatus } from "@prooflix/ui/auth/api"
import { Badge } from "@prooflix/ui/components/ui/badge"
import { Button } from "@prooflix/ui/components/ui/button"
import { Card, CardContent } from "@prooflix/ui/components/ui/card"
import { Input } from "@prooflix/ui/components/ui/input"
import { Skeleton } from "@prooflix/ui/components/ui/skeleton"
import { Textarea } from "@prooflix/ui/components/ui/textarea"
import { AppCanvas, chainOf, measureLabel, moveWidget, PAGE_SIZES, ROW_HEIGHT } from "@/components/app-widgets"
import { TypeAvatar } from "@/components/ontology-ui"
import { Filters, selectClass } from "@/components/set-filters"
import { api, useApp, useApps, useAppTypes, useColumnFunctions, useObjectFunctions } from "@/lib/api"
import type {
  AppBucket,
  AppChartKind,
  AppChartWidget,
  AppDef,
  AppFilterWidget,
  AppLayout,
  AppMetric,
  AppMetricWidget,
  AppSetWidget,
  AppTableWidget,
  AppTextWidget,
  AppWidget,
  PublishedType,
  SavedApp,
} from "@/lib/types"
import { cn, formatDateTime } from "@/lib/utils"
import { ObjectAssistPanel } from "@/components/object-assist-panel"

const DB_NEEDED =
  "Apps are saved in the object model's database: set PROOFLIX_DATABASE_URL in Settings & Management → System."

/** Who may change an app: its owner or an admin (anyone while users are off). */
function useCanEdit(app: SavedApp | undefined) {
  const auth = useAuthStatus()
  const me = auth.data?.user
  if (!app || !auth.data) return false
  return !auth.data.enabled || me?.role === "admin" || app.owner === me?.username
}

/** Whether the user can open object pages (the Objects or Object Model tab): an app's titles then link to them. */
function useCanOpenObjects() {
  const auth = useAuthStatus()
  if (!auth.data) return false
  if (!auth.data.enabled) return true
  const tabs = auth.data.user?.visible_tabs ?? []
  return tabs.includes("objects") || tabs.includes("ontology")
}

function useTypes() {
  const types = useAppTypes()
  const byName = useMemo(() => new Map((types.data ?? []).map((t) => [t.api_name, t])), [types.data])
  return { types, byName }
}

/** The Studio tab: the user's apps and the shared ones. */
export function AppsPage() {
  const apps = useApps()
  return (
    <div>
      <ObjectAssistPanel />
      <PageHeader
        title="Studio"
        description="Pages built without code on your objects: tables, numbers, charts, filters and notes on a grid you arrange. Everyone who opens an app sees the data their own access allows."
        actions={
          <Button asChild disabled={apps.data?.available === false}>
            <Link to="/studio/new">
              <Plus /> New app
            </Link>
          </Button>
        }
      />
      {apps.error && <ErrorAlert title="The apps can't be read" error={apps.error} />}
      {apps.data?.available === false && <p className="text-muted-foreground text-sm">{DB_NEEDED}</p>}
      {!apps.data && !apps.error && (
        <div className="grid gap-4 @xl/main:grid-cols-2 @5xl/main:grid-cols-3">
          <Skeleton className="h-32" />
          <Skeleton className="h-32" />
        </div>
      )}
      {apps.data?.available && apps.data.apps.length === 0 && (
        <div className="text-muted-foreground grid place-items-center gap-3 rounded-xl border border-dashed p-12 text-center text-sm">
          <LayoutDashboard className="size-10 opacity-50" />
          <span>No apps yet. Build one from your object types: add tables and filters, then arrange them.</span>
          <Button asChild>
            <Link to="/studio/new">
              <Plus /> New app
            </Link>
          </Button>
        </div>
      )}
      <div className="grid gap-4 @xl/main:grid-cols-2 @5xl/main:grid-cols-3">
        {apps.data?.apps.map((a) => (
          <AppCard key={a.id} app={a} />
        ))}
      </div>
    </div>
  )
}

/** An app in the Studio list: opens it; its owner or an admin can delete it from here. */
function AppCard({ app: a }: { app: SavedApp }) {
  const qc = useQueryClient()
  const canEdit = useCanEdit(a)
  const remove = useMutation({
    mutationFn: () => api.deleteApp(a.id),
    onSuccess: () => void qc.invalidateQueries({ queryKey: ["ontology", "apps"] }),
  })
  const types = [...new Set(a.app.widgets.flatMap((w) => ("set" in w ? [w.set.type] : [])))].slice(0, 4)
  return (
    <Link to={`/studio/${a.id}`} className={cn("group min-w-0", remove.isPending && "pointer-events-none opacity-50")}>
      <Card className="h-full transition-shadow group-hover:shadow-md">
        <CardContent className="grid gap-3">
          <div className="flex items-start gap-3">
            <span className="inline-flex size-9 shrink-0 items-center justify-center rounded-xl bg-cyan-600/10 text-cyan-700 dark:text-cyan-300">
              <LayoutDashboard className="size-5" />
            </span>
            <span className="min-w-0 flex-1">
              <span className="block truncate font-semibold">{a.name}</span>
              <span className="text-muted-foreground line-clamp-2 text-sm">
                {a.description || `${a.app.widgets.length} widgets`}
              </span>
            </span>
            {a.shared && (
              <Badge variant="outline" className="gap-1">
                <Share2 className="size-3" /> shared
              </Badge>
            )}
            {canEdit && (
              <Button
                variant="ghost"
                size="icon"
                className="text-muted-foreground hover:text-destructive -mt-1 -mr-2 size-7"
                aria-label={`Delete the app ${a.name}`}
                title="Delete app"
                onClick={(e) => {
                  e.preventDefault() // the card is a link: don't open the app
                  e.stopPropagation()
                  if (
                    window.confirm(
                      `Delete the app ${a.name}?${a.shared ? " It's shared: everyone loses it." : ""} This can't be undone.`,
                    )
                  )
                    remove.mutate()
                }}
              >
                <Trash2 className="size-4" />
              </Button>
            )}
          </div>
          {remove.error && <ErrorAlert title="The app can't be deleted" error={remove.error} />}
          <div className="text-muted-foreground flex flex-wrap items-center gap-2 text-xs">
            <span className="flex -space-x-1.5">
              {types.map((t) => (
                <TypeAvatar key={t} name={t} size="sm" />
              ))}
            </span>
            <span className="ml-auto">
              {a.owner ? `${a.owner} · ` : ""}
              {formatDateTime(a.updated)}
            </span>
          </div>
        </CardContent>
      </Card>
    </Link>
  )
}

/** An app as its users see it. */
export function AppViewPage() {
  const id = Number(useParams().id)
  const app = useApp(Number.isFinite(id) ? id : null)
  const { types, byName } = useTypes()
  const canEdit = useCanEdit(app.data)
  const canOpen = useCanOpenObjects()
  return (
    <div>
      <ObjectAssistPanel />
      <PageHeader
        title={app.data?.name ?? "App"}
        description={app.data?.description || undefined}
        back={{ to: "/studio", label: "Studio" }}
        actions={
          canEdit && (
            <Button variant="outline" asChild>
              <Link to={`/studio/${id}/edit`}>
                <Pencil /> Edit
              </Link>
            </Button>
          )
        }
      />
      {app.error && <ErrorAlert title="The app can't be opened" error={app.error} />}
      {types.error && <ErrorAlert title="The object types can't be read" error={types.error} />}
      {(!app.data || !types.data) && !app.error && <Skeleton className="h-96" />}
      {app.data && types.data && <AppCanvas widgets={app.data.app.widgets} byName={byName} canOpen={canOpen} />}
    </div>
  )
}

const nextId = (widgets: AppWidget[], kind: string) => {
  let n = 1
  while (widgets.some((w) => w.id === `${kind}${n}`)) n++
  return `${kind}${n}`
}

const bottom = (widgets: AppWidget[]) => Math.max(0, ...widgets.map((w) => w.layout.y + w.layout.h))

const isSetWidget = (w: AppWidget): w is AppSetWidget => w.kind === "table" || w.kind === "metric" || w.kind === "chart"

/**
 * A table, number or chart joins the targets of the app's filters on a type its objects reach, when it is added
 * or its objects change to reach that type (``before``: its objects until now): a filter added earlier narrows
 * it too. A filter it already fitted keeps the targets its builder chose.
 */
function linkFilters(
  widgets: AppWidget[],
  w: AppSetWidget,
  before: AppSetWidget["set"] | null,
  byName: Map<string, PublishedType>,
): AppWidget[] {
  const now = chainOf(w.set, byName)
  const then = before ? chainOf(before, byName) : []
  return widgets.map((f) =>
    f.kind === "filter" && now.includes(f.type) && !then.includes(f.type) && !f.targets.includes(w.id)
      ? { ...f, targets: [...f.targets, w.id] }
      : f,
  )
}

/** What a chart can group by: the last step's properties, then those of the types the earlier steps reached */
export function groupChoices(set: AppSetWidget["set"], byName: Map<string, PublishedType>) {
  const chain = chainOf(set, byName)
  const out: { value: string; label: string; date: boolean }[] = []
  chain.forEach((name, i) => {
    const t = name ? byName.get(name) : undefined
    if (!t) return
    const own = i === chain.length - 1
    for (const p of t.properties) {
      if (p.sensitive || p.api_name === t.primary_key) continue
      out.push({
        value: own ? p.api_name : `${t.api_name}.${p.api_name}`,
        label: own ? p.label || p.api_name : `${t.api_name} › ${p.label || p.api_name}`,
        date: p.type === "date" || p.type === "timestamp",
      })
    }
  })
  return [...out.filter((c) => !c.value.includes(".")), ...out.filter((c) => c.value.includes("."))]
}

/** Building an app: add widgets, drag and resize them on the grid, set each one up on the right. */
export function AppEditorPage() {
  const { id: param } = useParams()
  const id = param ? Number(param) : null
  const navigate = useNavigate()
  const qc = useQueryClient()
  const saved = useApp(id)
  const { types, byName } = useTypes()
  const canOpen = useCanOpenObjects()
  const [def, setDef] = useState<AppDef | null>(id === null ? { widgets: [] } : null)
  const [meta, setMeta] = useState({ name: "", description: "", shared: false })
  const [selected, setSelected] = useState<string | null>(null)

  useEffect(() => {
    if (saved.data) {
      setDef(structuredClone(saved.data.app))
      setMeta({ name: saved.data.name, description: saved.data.description, shared: saved.data.shared })
    }
  }, [saved.data])

  const save = useMutation({
    mutationFn: () => {
      const body = { ...meta, name: meta.name.trim() || "Untitled app", app: def! }
      return id !== null ? api.updateApp(id, body) : api.createApp(body)
    },
    onSuccess: (r) => {
      void qc.invalidateQueries({ queryKey: ["ontology", "apps"] })
      navigate(`/studio/${r.id}`)
    },
  })
  const remove = useMutation({
    mutationFn: () => api.deleteApp(id!),
    onSuccess: () => {
      void qc.invalidateQueries({ queryKey: ["ontology", "apps"] })
      navigate("/studio")
    },
  })

  const firstType = types.data?.[0]
  const add = (kind: AppWidget["kind"]) => {
    if (!def) return
    const wid = nextId(def.widgets, kind)
    const y = bottom(def.widgets)
    const tables = def.widgets.filter(isSetWidget)
    // a number or a chart starts on the objects of the app's first table (else the first type)
    const set = structuredClone(tables[0]?.set ?? { type: firstType?.api_name ?? "", filters: [], steps: [] })
    const widget: AppWidget =
      kind === "metric"
        ? { id: wid, kind, title: "", layout: { x: 0, y, w: 3, h: 3 }, set, metric: "count", property: "" }
        : kind === "chart"
          ? {
              id: wid,
              kind,
              title: "",
              layout: { x: 0, y, w: 6, h: 8 },
              set,
              metric: "count",
              property: "",
              chart: "bar",
              group_by: groupChoices(set, byName)[0]?.value ?? "",
              bucket: "none",
              limit: 10,
            }
          : kind === "table"
            ? {
                id: wid,
                kind,
                title: firstType ? firstType.plural || firstType.api_name : "",
                layout: { x: 0, y, w: 12, h: 8 },
                set: { type: firstType?.api_name ?? "", filters: [], steps: [] },
                columns: [],
                sort: "",
                desc: false,
                page_size: 25,
                actions: [],
                details: true,
              }
            : kind === "filter"
              ? {
                  id: wid,
                  kind,
                  title: "",
                  layout: { x: 0, y, w: 3, h: 2 },
                  type: tables[0]?.set.type ?? firstType?.api_name ?? "",
                  property: "",
                  control: "select",
                  targets: tables.map((t) => t.id),
                }
              : { id: wid, kind, title: "Heading", layout: { x: 0, y, w: 12, h: 2 }, text: "" }
    if (widget.kind === "filter") {
      const t = byName.get(widget.type)
      widget.property = t?.properties.find((p) => p.api_name !== t.primary_key && !p.sensitive)?.api_name ?? ""
    }
    const all = [...def.widgets, widget]
    setDef({ widgets: isSetWidget(widget) ? linkFilters(all, widget, null, byName) : all })
    setSelected(wid)
  }
  const update = (wid: string, patch: Partial<AppWidget>) =>
    setDef((d) => {
      if (!d) return d
      const before = d.widgets.find((w) => w.id === wid)
      const after = before && ({ ...before, ...patch } as AppWidget)
      const widgets = d.widgets.map((w) => (w.id === wid && after ? after : w))
      // new objects for a table, number or chart: the filters of a type it now has narrow it too
      return {
        widgets:
          after && isSetWidget(after) && "set" in patch
            ? linkFilters(widgets, after, (before as AppSetWidget).set, byName)
            : widgets,
      }
    })
  const removeWidget = (wid: string) => {
    setDef(
      (d) =>
        d && {
          widgets: d.widgets
            .filter((w) => w.id !== wid)
            .map((w) => (w.kind === "filter" ? { ...w, targets: w.targets.filter((t) => t !== wid) } : w)),
        },
    )
    if (selected === wid) setSelected(null)
  }
  const relayout = (layouts: Record<string, AppLayout>) =>
    setDef((d) => {
      if (!d) return d
      const same = d.widgets.every((w) => {
        const l = layouts[w.id]
        return !l || (l.x === w.layout.x && l.y === w.layout.y && l.w === w.layout.w && l.h === w.layout.h)
      })
      return same ? d : { widgets: d.widgets.map((w) => (layouts[w.id] ? { ...w, layout: layouts[w.id]! } : w)) }
    })

  const widget = def?.widgets.find((w) => w.id === selected) ?? null
  const ready = def && types.data
  return (
    <div>
      <PageHeader
        title={id === null ? "New app" : `Edit ${saved.data?.name ?? "app"}`}
        back={{ to: id === null ? "/studio" : `/studio/${id}`, label: id === null ? "Studio" : "App" }}
        actions={
          <div className="flex flex-wrap gap-2">
            <Button
              variant="outline"
              onClick={() => navigate(id === null ? "/studio" : `/studio/${id}`)}
              disabled={save.isPending}
            >
              Cancel
            </Button>
            <Button loading={save.isPending} disabled={!ready} onClick={() => save.mutate()}>
              <Save /> {id === null ? "Save app" : "Save changes"}
            </Button>
          </div>
        }
      />
      {saved.error && <ErrorAlert title="The app can't be opened" error={saved.error} />}
      {types.error && <ErrorAlert title="The object types can't be read" error={types.error} />}
      {save.error && <ErrorAlert title="Not saved" error={save.error} />}
      {remove.error && <ErrorAlert title="Not deleted" error={remove.error} />}
      {!ready ? (
        <Skeleton className="h-96" />
      ) : (
        <div className="grid gap-4">
          <Card>
            <CardContent className="grid gap-3 @xl/main:grid-cols-[1fr_1.5fr_auto]">
              <Input
                placeholder="App name"
                aria-label="App name"
                value={meta.name}
                onChange={(e) => setMeta({ ...meta, name: e.target.value })}
              />
              <Input
                placeholder="Description (optional)"
                aria-label="Description"
                value={meta.description}
                onChange={(e) => setMeta({ ...meta, description: e.target.value })}
              />
              <label className="flex items-center gap-2 text-sm" title="Everyone with the Studio tab can open it">
                <input
                  type="checkbox"
                  className="size-4 accent-violet-500"
                  checked={meta.shared}
                  onChange={(e) => setMeta({ ...meta, shared: e.target.checked })}
                />
                <Share2 className="size-4" /> Shared
              </label>
            </CardContent>
          </Card>
          <div className="flex flex-wrap items-center gap-2">
            <span className="text-muted-foreground mr-1 text-sm font-medium">Add</span>
            <Button variant="outline" size="sm" disabled={!firstType} onClick={() => add("table")}>
              <Table2 /> Table
            </Button>
            <Button variant="outline" size="sm" disabled={!firstType} onClick={() => add("metric")}>
              <Hash /> Number
            </Button>
            <Button variant="outline" size="sm" disabled={!firstType} onClick={() => add("chart")}>
              <ChartColumn /> Chart
            </Button>
            <Button variant="outline" size="sm" disabled={!firstType} onClick={() => add("filter")}>
              <Filter /> Filter
            </Button>
            <Button variant="outline" size="sm" onClick={() => add("text")}>
              <Type /> Text
            </Button>
            <span className="text-muted-foreground ml-2 hidden text-xs md:inline">
              Drag a widget by its handle, resize it from its corner, click it to set it up.
            </span>
            {id !== null && (
              <Button
                variant="ghost"
                size="sm"
                className="text-muted-foreground ml-auto"
                loading={remove.isPending}
                onClick={() => window.confirm(`Delete the app ${saved.data?.name}?`) && remove.mutate()}
              >
                <Trash2 /> Delete app
              </Button>
            )}
          </div>
          {!firstType && (
            <p className="text-muted-foreground text-sm">
              No object types to build on yet: publish one in the Object Model first.
            </p>
          )}
          <div className="grid items-start gap-4 @3xl/main:grid-cols-[minmax(0,1fr)_20rem]">
            <div
              className="rounded-xl bg-[radial-gradient(var(--border)_1px,transparent_1px)] p-2"
              style={{ backgroundSize: `${ROW_HEIGHT / 2}px ${ROW_HEIGHT / 2}px` }}
            >
              <AppCanvas
                widgets={def.widgets}
                byName={byName}
                editable
                selected={selected}
                onSelect={setSelected}
                onLayout={relayout}
                onRemove={removeWidget}
                onMove={(wid, dir) => setDef((d) => d && { widgets: moveWidget(d.widgets, wid, dir) })}
                canOpen={canOpen}
              />
            </div>
            <Card className="@3xl/main:sticky @3xl/main:top-4">
              <CardContent className="grid gap-4">
                {widget ? (
                  <>
                    <div className="flex items-center gap-2">
                      <span className="text-sm font-semibold capitalize">
                        {widget.kind === "metric" ? "number" : widget.kind}
                      </span>
                      <span className="text-muted-foreground font-mono text-xs">{widget.id}</span>
                      <Button
                        variant="ghost"
                        size="icon"
                        className="ml-auto size-7"
                        aria-label="Close"
                        onClick={() => setSelected(null)}
                      >
                        <X />
                      </Button>
                    </div>
                    <Field label="Title">
                      <Input value={widget.title} onChange={(e) => update(widget.id, { title: e.target.value })} />
                    </Field>
                    {widget.kind === "table" && (
                      <TableSettings
                        widget={widget}
                        types={types.data!}
                        byName={byName}
                        onChange={(p) => update(widget.id, p)}
                      />
                    )}
                    {(widget.kind === "metric" || widget.kind === "chart") && (
                      <MeasureSettings
                        widget={widget}
                        types={types.data!}
                        byName={byName}
                        onChange={(p) => update(widget.id, p)}
                      />
                    )}
                    {widget.kind === "filter" && (
                      <FilterSettings
                        widget={widget}
                        tables={def.widgets.filter(isSetWidget)}
                        types={types.data!}
                        byName={byName}
                        onChange={(p) => update(widget.id, p)}
                      />
                    )}
                    {widget.kind === "text" && <TextSettings widget={widget} onChange={(p) => update(widget.id, p)} />}
                  </>
                ) : (
                  <p className="text-muted-foreground text-sm">
                    Click a widget to set it up: which objects a table, number or chart shows, what a filter narrows.
                  </p>
                )}
              </CardContent>
            </Card>
          </div>
        </div>
      )}
    </div>
  )
}

function Field({ label, children, hint }: { label: string; children: React.ReactNode; hint?: string }) {
  return (
    <label className="grid gap-1.5 text-sm">
      <span className="font-medium">{label}</span>
      {children}
      {hint && <span className="text-muted-foreground text-xs">{hint}</span>}
    </label>
  )
}

/** Which objects a widget shows: a type, its filters, and the links followed from it (Search around) */
export function SetPicker({
  set,
  types,
  byName,
  onChange: setSet,
}: {
  set: AppSetWidget["set"]
  types: PublishedType[]
  byName: Map<string, PublishedType>
  onChange: (next: AppSetWidget["set"]) => void
}) {
  const chain = chainOf(set, byName).map((n) => (n ? byName.get(n) : undefined))
  const last = chain[chain.length - 1]
  return (
    <div className="grid gap-2">
      <span className="text-sm font-medium">Objects</span>
      <select
        className={selectClass}
        value={set.type}
        aria-label="Start from"
        onChange={(e) => setSet({ type: e.target.value, filters: [], steps: [] })}
      >
        {types.map((t) => (
          <option key={t.api_name} value={t.api_name}>
            {t.plural || t.api_name}
          </option>
        ))}
      </select>
      <Filters type={chain[0]} filters={set.filters} onChange={(filters) => setSet({ ...set, filters })} />
      {set.steps.map((step, i) => (
        <div key={i} className="grid gap-2 border-l-2 border-violet-400/60 pl-3">
          <div className="flex items-center gap-1.5">
            <Waypoints className="size-4 shrink-0 text-violet-500" />
            <select
              className={cn(selectClass, "min-w-0 flex-1")}
              value={step.link}
              aria-label="Search around"
              onChange={(e) =>
                setSet({ ...set, steps: [...set.steps.slice(0, i), { link: e.target.value, filters: [] }] })
              }
            >
              {(chain[i]?.all_links ?? []).map((k) => (
                <option key={k.name} value={k.name}>
                  {k.name} → {k.target}
                </option>
              ))}
            </select>
            <Button
              variant="ghost"
              size="icon"
              className="size-7"
              aria-label="Remove this step"
              onClick={() => setSet({ ...set, steps: set.steps.slice(0, i) })}
            >
              <X />
            </Button>
          </div>
          <Filters
            type={chain[i + 1]}
            filters={step.filters}
            onChange={(filters) =>
              setSet({ ...set, steps: set.steps.map((s, j) => (j === i ? { ...s, filters } : s)) })
            }
          />
        </div>
      ))}
      <Button
        variant="outline"
        size="sm"
        className="justify-self-start"
        disabled={!last?.all_links.length || set.steps.length >= 4}
        onClick={() => setSet({ ...set, steps: [...set.steps, { link: last!.all_links[0]!.name, filters: [] }] })}
      >
        <Waypoints /> Search around
      </Button>
    </div>
  )
}

function TableSettings({
  widget,
  types,
  byName,
  onChange,
}: {
  widget: AppTableWidget
  types: PublishedType[]
  byName: Map<string, PublishedType>
  onChange: (p: Partial<AppTableWidget>) => void
}) {
  const set = widget.set
  const chain = chainOf(set, byName).map((n) => (n ? byName.get(n) : undefined))
  const last = chain[chain.length - 1]
  const props = (last?.properties ?? []).filter(
    (p) => p.api_name !== last?.title && (!p.sensitive || last?.sees_sensitive),
  )
  // read functions on the last type can be columns too (fn:<name>); scheduled ones can also sort
  const fns = useColumnFunctions("apps", last?.api_name).data ?? []
  const items = [
    ...props.map((p) => ({ key: p.api_name, label: p.label || p.api_name, fn: false })),
    ...fns.map((f) => ({ key: `fn:${f.name}`, label: `ƒ ${f.label}${f.schedule ? " (stored)" : ""}`, fn: true })),
  ]
  // buttons: the type's actions, and the action functions on it. Whoever opens the app sees those they may run
  const runs = (useObjectFunctions(last?.api_name ?? "", "apps").data ?? []).filter((f) => f.kind === "action")
  const actions = [
    ...(last?.actions ?? []).map((a) => ({ key: a.api_name, label: a.label || a.api_name, kind: a.kind ?? "edit" })),
    ...runs.map((f) => ({ key: `fn:${f.name}`, label: `ƒ ${f.label}`, kind: "edit" })),
  ]
  const picked = widget.actions ?? []
  // a new last type: its own columns, sort and buttons
  const setSet = (next: typeof set) => {
    const lastBefore = chain[chain.length - 1]?.api_name
    const lastAfter = chainOf(next, byName).at(-1)
    onChange(lastBefore === lastAfter ? { set: next } : { set: next, columns: [], sort: "", desc: false, actions: [] })
  }
  return (
    <>
      <SetPicker set={set} types={types} byName={byName} onChange={setSet} />
      <Field
        label="Columns"
        hint="None ticked: the first four properties. Ticked ones show in this order: move them with the arrows. ƒ: a smart field (a read function), computed for the rows shown (stored ones on a schedule). At most 12."
      >
        <div className="grid max-h-64 gap-1 overflow-auto rounded-md border p-2">
          {[
            ...widget.columns.flatMap((c) => items.filter((p) => p.key === c)),
            ...items.filter((p) => !widget.columns.includes(p.key)),
          ].map((p) => {
            const at = widget.columns.indexOf(p.key)
            const move = (by: number) => {
              const next = [...widget.columns]
              ;[next[at], next[at + by]] = [next[at + by], next[at]]
              onChange({ columns: next })
            }
            return (
              <div
                key={p.key}
                className={cn("flex items-center gap-2 text-sm", p.fn && "text-violet-700 dark:text-violet-300")}
              >
                <label className="flex min-w-0 flex-1 items-center gap-2">
                  <input
                    type="checkbox"
                    className="size-4 accent-violet-500"
                    checked={at >= 0}
                    disabled={at < 0 && widget.columns.length >= 12}
                    onChange={(e) =>
                      onChange({
                        columns: e.target.checked
                          ? [...widget.columns, p.key] // a ticked column goes last
                          : widget.columns.filter((c) => c !== p.key),
                      })
                    }
                  />
                  <span className="truncate">{p.label}</span>
                </label>
                {at >= 0 && (
                  <>
                    <Button
                      size="icon"
                      variant="ghost"
                      className="size-6"
                      disabled={at === 0}
                      aria-label={`Move ${p.label} left`}
                      title="Move left (earlier column)"
                      onClick={() => move(-1)}
                    >
                      <ArrowUp className="size-3.5" />
                    </Button>
                    <Button
                      size="icon"
                      variant="ghost"
                      className="size-6"
                      disabled={at === widget.columns.length - 1}
                      aria-label={`Move ${p.label} right`}
                      title="Move right (later column)"
                      onClick={() => move(1)}
                    >
                      <ArrowDown className="size-3.5" />
                    </Button>
                  </>
                )}
              </div>
            )
          })}
        </div>
      </Field>
      <div className="grid grid-cols-[1fr_auto] items-end gap-2">
        <Field label="Sort by">
          <select className={selectClass} value={widget.sort} onChange={(e) => onChange({ sort: e.target.value })}>
            <option value="">Title</option>
            {props.map((p) => (
              <option key={p.api_name} value={p.api_name}>
                {p.label || p.api_name}
              </option>
            ))}
            {fns
              .filter((f) => f.schedule)
              .map((f) => (
                <option key={f.name} value={`fn:${f.name}`}>
                  ƒ {f.label} (stored)
                </option>
              ))}
          </select>
        </Field>
        <label className="flex h-9 items-center gap-2 text-sm">
          <input
            type="checkbox"
            className="size-4 accent-violet-500"
            checked={widget.desc}
            onChange={(e) => onChange({ desc: e.target.checked })}
          />
          Descending
        </label>
      </div>
      <Field
        label="Buttons"
        hint={
          actions.length
            ? "Each shows only to people who may run it, on every row (one that creates an object: above the table). At most 8."
            : `${last?.api_name ?? "This type"} has no actions yet: add them in the Object Model wizard's Actions step.`
        }
      >
        {actions.length > 0 && (
          <div className="grid max-h-48 gap-1 overflow-auto rounded-md border p-2">
            {actions.map((a) => (
              <label key={a.key} className="flex items-center gap-2 text-sm">
                <input
                  type="checkbox"
                  className="size-4 accent-violet-500"
                  checked={picked.includes(a.key)}
                  disabled={!picked.includes(a.key) && picked.length >= 8}
                  onChange={(e) =>
                    onChange({ actions: e.target.checked ? [...picked, a.key] : picked.filter((x) => x !== a.key) })
                  }
                />
                <span className="min-w-0 flex-1 truncate">{a.label}</span>
                {a.kind !== "edit" && <Badge variant="outline">{a.kind}</Badge>}
              </label>
            ))}
          </div>
        )}
      </Field>
      <label className="flex items-center gap-2 text-sm">
        <input
          type="checkbox"
          className="size-4 accent-violet-500"
          checked={!!widget.details}
          onChange={(e) => onChange({ details: e.target.checked })}
        />
        A click on a row opens its object beside the app
      </label>
      <Field label="Rows per page">
        <select
          className={selectClass}
          value={widget.page_size}
          onChange={(e) => onChange({ page_size: Number(e.target.value) })}
        >
          {PAGE_SIZES.map((n) => (
            <option key={n}>{n}</option>
          ))}
        </select>
      </Field>
    </>
  )
}

const METRICS: { value: AppMetric; label: string }[] = [
  { value: "count", label: "Count of objects" },
  { value: "sum", label: "Sum of a property" },
  { value: "avg", label: "Average of a property" },
  { value: "min", label: "Minimum of a property" },
  { value: "max", label: "Maximum of a property" },
]
const CHART_KINDS: { value: AppChartKind; label: string }[] = [
  { value: "bar", label: "Bar" },
  { value: "horizontal_bar", label: "Horizontal bar" },
  { value: "line", label: "Line" },
  { value: "area", label: "Area" },
  { value: "pie", label: "Pie" },
  { value: "donut", label: "Donut" },
]
const BUCKETS: { value: AppBucket; label: string }[] = [
  { value: "none", label: "Each value" },
  { value: "day", label: "Day" },
  { value: "week", label: "Week" },
  { value: "month", label: "Month" },
  { value: "quarter", label: "Quarter" },
  { value: "year", label: "Year" },
]
const NUMERIC = new Set([undefined, "auto", "integer", "number", "decimal"])

/** A number's or a chart's settings: its objects, what it measures and (a chart) how it groups and draws them */
function MeasureSettings({
  widget,
  types,
  byName,
  onChange,
}: {
  widget: AppMetricWidget | AppChartWidget
  types: PublishedType[]
  byName: Map<string, PublishedType>
  onChange: (p: Partial<Omit<AppChartWidget, "kind" | "id">>) => void
}) {
  const last = byName.get(chainOf(widget.set, byName).at(-1) ?? "")
  // sum, average, min and max take a number: the last step's properties that aren't sensitive or text
  const measurable = (last?.properties ?? []).filter(
    (p) => !p.sensitive && p.api_name !== last?.primary_key && NUMERIC.has(p.type),
  )
  const groups = groupChoices(widget.set, byName)
  const date = groups.find((g) => g.value === (widget.kind === "chart" ? widget.group_by : ""))?.date ?? false
  // a new last type: measure and group by its own properties
  const setSet = (next: AppSetWidget["set"]) => {
    const same = chainOf(next, byName).at(-1) === last?.api_name
    if (same) return onChange({ set: next })
    onChange({
      set: next,
      measure: "",
      metric: "count",
      property: "",
      ...(widget.kind === "chart"
        ? { group_by: groupChoices(next, byName)[0]?.value ?? "", bucket: "none" as const }
        : {}),
    })
  }
  return (
    <>
      <SetPicker set={widget.set} types={types} byName={byName} onChange={setSet} />
      <Field
        label="Measure"
        hint={
          widget.measure
            ? last?.metrics?.find((m) => m.api_name === widget.measure)?.description || measureLabel(widget, byName)
            : measureLabel(widget, byName)
        }
      >
        <select
          className={selectClass}
          value={widget.measure ? `m:${widget.measure}` : widget.metric}
          onChange={(e) => {
            const v = e.target.value
            if (v.startsWith("m:")) return onChange({ measure: v.slice(2), metric: "count", property: "" })
            const metric = v as AppMetric
            onChange({
              measure: "",
              metric,
              property: metric === "count" ? "" : widget.property || measurable[0]?.api_name || "",
            })
          }}
        >
          {!!last?.metrics?.length && (
            <optgroup label={`Metrics of ${last.api_name}`}>
              {last.metrics.map((m) => (
                <option key={m.api_name} value={`m:${m.api_name}`}>
                  {m.label || m.api_name}
                </option>
              ))}
            </optgroup>
          )}
          <optgroup label="Measure directly">
            {METRICS.map((m) => (
              <option key={m.value} value={m.value} disabled={m.value !== "count" && measurable.length === 0}>
                {m.label}
              </option>
            ))}
          </optgroup>
        </select>
      </Field>
      {!widget.measure && widget.metric !== "count" && (
        <Field label="Property" hint="Numeric properties of the objects shown; sensitive ones can't be measured.">
          <select
            className={selectClass}
            value={widget.property}
            onChange={(e) => onChange({ property: e.target.value })}
          >
            {measurable.map((p) => (
              <option key={p.api_name} value={p.api_name}>
                {p.label || p.api_name}
              </option>
            ))}
          </select>
        </Field>
      )}
      {widget.kind === "chart" && (
        <>
          <Field label="Group by" hint="A property of these objects, or of the objects they were reached from.">
            <select
              className={selectClass}
              value={widget.group_by}
              onChange={(e) => {
                const g = groups.find((x) => x.value === e.target.value)
                onChange({ group_by: e.target.value, bucket: g?.date ? "month" : "none" })
              }}
            >
              {groups.map((g) => (
                <option key={g.value} value={g.value}>
                  {g.label}
                </option>
              ))}
            </select>
          </Field>
          {date && (
            <Field label="Per">
              <select
                className={selectClass}
                value={widget.bucket}
                onChange={(e) => onChange({ bucket: e.target.value as AppBucket })}
              >
                {BUCKETS.map((b) => (
                  <option key={b.value} value={b.value}>
                    {b.label}
                  </option>
                ))}
              </select>
            </Field>
          )}
          <div className="grid grid-cols-2 gap-2">
            <Field label="Chart">
              <select
                className={selectClass}
                value={widget.chart}
                onChange={(e) => onChange({ chart: e.target.value as AppChartKind })}
              >
                {CHART_KINDS.map((k) => (
                  <option key={k.value} value={k.value}>
                    {k.label}
                  </option>
                ))}
              </select>
            </Field>
            <Field label={widget.bucket === "none" ? "Top groups" : "Groups"}>
              <select
                className={selectClass}
                value={widget.limit}
                onChange={(e) => onChange({ limit: Number(e.target.value) })}
              >
                {[5, 10, 20, 30, 50].map((n) => (
                  <option key={n}>{n}</option>
                ))}
              </select>
            </Field>
          </div>
        </>
      )}
    </>
  )
}

function FilterSettings({
  widget,
  tables,
  types,
  byName,
  onChange,
}: {
  widget: AppFilterWidget
  tables: AppSetWidget[]
  types: PublishedType[]
  byName: Map<string, PublishedType>
  onChange: (p: Partial<AppFilterWidget>) => void
}) {
  const t = byName.get(widget.type)
  const props = (t?.properties ?? []).filter((p) => !p.sensitive || t?.sees_sensitive)
  return (
    <>
      <Field label="Objects">
        <select
          className={selectClass}
          value={widget.type}
          onChange={(e) => {
            const next = byName.get(e.target.value)
            onChange({
              type: e.target.value,
              property: next?.properties.find((p) => !p.sensitive)?.api_name ?? "",
              targets: tables.filter((x) => chainOf(x.set, byName).includes(e.target.value)).map((x) => x.id),
            })
          }}
        >
          {types.map((x) => (
            <option key={x.api_name} value={x.api_name}>
              {x.plural || x.api_name}
            </option>
          ))}
        </select>
      </Field>
      <Field label="Property">
        <select
          className={selectClass}
          value={widget.property}
          onChange={(e) => onChange({ property: e.target.value })}
        >
          {props.map((p) => (
            <option key={p.api_name} value={p.api_name}>
              {p.label || p.api_name}
            </option>
          ))}
        </select>
      </Field>
      <Field label="Control">
        <select
          className={selectClass}
          value={widget.control}
          onChange={(e) => onChange({ control: e.target.value as AppFilterWidget["control"] })}
        >
          <option value="select">Pick a value from a list</option>
          <option value="search">Text search (contains)</option>
          <option value="range">Number range (from – to)</option>
        </select>
      </Field>
      <Field
        label="Narrows these widgets"
        hint={`Tables, numbers and charts with a ${widget.type || "matching"} step can be narrowed.`}
      >
        <div className="grid gap-1 rounded-md border p-2">
          {tables.length === 0 && (
            <span className="text-muted-foreground text-xs">Add a table, a number or a chart first.</span>
          )}
          {tables.map((x) => {
            const fits = chainOf(x.set, byName).includes(widget.type)
            return (
              <label key={x.id} className={cn("flex items-center gap-2 text-sm", !fits && "opacity-50")}>
                <input
                  type="checkbox"
                  className="size-4 accent-violet-500"
                  disabled={!fits}
                  checked={fits && widget.targets.includes(x.id)}
                  onChange={(e) =>
                    onChange({
                      targets: e.target.checked
                        ? [...widget.targets, x.id]
                        : widget.targets.filter((id) => id !== x.id),
                    })
                  }
                />
                <span className="truncate">{x.title || x.id}</span>
                {!fits && <span className="text-muted-foreground ml-auto text-xs">no {widget.type}</span>}
              </label>
            )
          })}
        </div>
      </Field>
    </>
  )
}

function TextSettings({ widget, onChange }: { widget: AppTextWidget; onChange: (p: Partial<AppTextWidget>) => void }) {
  return (
    <Field label="Text" hint="Plain text, shown under the title.">
      <Textarea rows={5} value={widget.text} maxLength={4000} onChange={(e) => onChange({ text: e.target.value })} />
    </Field>
  )
}
