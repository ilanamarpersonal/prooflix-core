import { useEffect, useMemo, useState } from "react"
import { Link, useNavigate } from "react-router"
import {
  Boxes,
  ChartColumn,
  ChevronDown,
  Database,
  LayoutGrid,
  Network,
  Pencil,
  Plus,
  RefreshCw,
  ScrollText,
  Sparkles,
  Timer,
  Trash2,
  X,
  Zap,
} from "lucide-react"
import { useQueryClient } from "@tanstack/react-query"

import { ErrorAlert } from "@prooflix/ui/app/error-alert"
import { PageHeader } from "@prooflix/ui/app/page-header"
import { Badge } from "@prooflix/ui/components/ui/badge"
import { Button } from "@prooflix/ui/components/ui/button"
import { Card, CardContent } from "@prooflix/ui/components/ui/card"
import { Skeleton } from "@prooflix/ui/components/ui/skeleton"
import { LayerBadge, suggestLinks, TypeAvatar, type LinkSuggestion } from "@/components/ontology-ui"
import { metricWords, shownAs } from "@/lib/metric-words"
import { api, ApiError, useIndexStatus, useObjectsStatus, useOntologyTypes } from "@/lib/api"
import type { IndexJob, Metric, ObjectType } from "@/lib/types"
import { cn, formatDateTime } from "@/lib/utils"
import { ObjectAssistPanel } from "@/components/object-assist-panel"

interface Node {
  type: ObjectType
  draft: boolean
}

/** The Object Model tab (internally: the ontology): the workspace's object types and links as a graph or a list, and the way into the wizard. */
export function OntologyPage() {
  const types = useOntologyTypes()
  const status = useObjectsStatus()
  const db = status.data?.database
  const [view, setView] = useState<"graph" | "list" | "metrics">("graph")
  const [selected, setSelected] = useState<string | null>(null)
  const navigate = useNavigate()

  const nodes = useMemo<Node[]>(() => {
    if (!types.data) return []
    const published = types.data.types.map((t) => ({ type: t, draft: false }))
    const drafts = types.data.drafts
      .filter((d) => !types.data.types.some((t) => t.api_name === d.api_name))
      .map((t) => ({ type: t, draft: true }))
    return [...published, ...drafts]
  }, [types.data])
  const hasDraft = (name: string) => !!types.data?.drafts.some((d) => d.api_name === name)
  const current = nodes.find((n) => n.type.api_name === selected) ?? nodes[0]
  const suggestions = useMemo(
    () =>
      suggestLinks(
        nodes.map((n) => n.type),
        new Set(nodes.filter((n) => !n.draft).map((n) => n.type.api_name)),
      ),
    [nodes],
  )
  const [adding, setAdding] = useState<string | null>(null)
  const indexed = nodes.filter((n) => !n.draft && n.type.index).map((n) => n.type.api_name)
  const [rebuilding, setRebuilding] = useState(false)
  const [rebuilt, setRebuilt] = useState<string | null>(null)
  const [rebuildError, setRebuildError] = useState<unknown>(null)
  const qc = useQueryClient()
  const rebuildAll = async (full = false) => {
    setRebuilding(true)
    setRebuildError(null)
    try {
      const r = await api.rebuildAllIndexes(full)
      setRebuilt(
        !r.queued.length
          ? "No type has Fast search on."
          : r.full
            ? `Rebuilding ${r.queued.join(", ")} from scratch: one after another, progress in each type's details.`
            : `Updating ${r.queued.join(", ")} with their tables' new changes: one after another. A type is built ` +
              "from scratch only where it must be (no index yet, a new definition, or changes that can't be followed).",
      )
      await qc.invalidateQueries({ queryKey: ["ontology", "index"] })
    } catch (e) {
      setRebuildError(e)
    } finally {
      setRebuilding(false)
    }
  }
  const [addError, setAddError] = useState<unknown>(null)

  // a suggestion goes into the source type's draft (started from the published type when there is none),
  // then the wizard opens on its Links step: the link is checked against the data before it is published
  const add = async (s: LinkSuggestion) => {
    setAdding(s.source + s.link.api_name)
    setAddError(null)
    try {
      const draft = await api
        .draft(s.source)
        .catch((e) => (e instanceof ApiError && e.status === 404 ? null : Promise.reject(e)))
      const base = draft?.type ?? nodes.find((n) => n.type.api_name === s.source)!.type
      await api.saveDraft(s.source, { ...base, links: [...base.links, s.link] }, draft?.modified ?? null)
      navigate(`/ontology/${s.source}?step=links`)
    } catch (e) {
      setAddError(e)
      setAdding(null)
    }
  }

  return (
    <div>
      <ObjectAssistPanel />
      <PageHeader
        title="Object Model"
        description="Business objects on top of the catalog's tables, in any layer: bronze, silver or gold. Build an object type step by step, check it against the data, then publish it for the Objects tab and AI Assist."
        actions={
          <>
            <div className="bg-muted flex rounded-md p-0.5">
              {(["graph", "list", "metrics"] as const).map((v) => (
                <button
                  key={v}
                  type="button"
                  onClick={() => setView(v)}
                  className={cn(
                    "flex items-center gap-1.5 rounded px-2.5 py-1 text-sm capitalize",
                    view === v ? "bg-background shadow-xs" : "text-muted-foreground",
                  )}
                >
                  {v === "graph" ? (
                    <Network className="size-4" />
                  ) : v === "list" ? (
                    <LayoutGrid className="size-4" />
                  ) : (
                    <ChartColumn className="size-4" />
                  )}{" "}
                  {v}
                </button>
              ))}
            </div>
            {status.data?.search.ok && indexed.length > 0 && (
              <RebuildButton
                busy={rebuilding}
                label="Update all fast search"
                title="Apply each table's new changes to its fast-search index (one type after another)"
                update={{
                  label: "Update all with new changes",
                  note: "Applies each table's new Delta versions; builds from scratch only where it must.",
                }}
                scratch={{
                  label: "Rebuild all from scratch…",
                  note: "Reads every table in full into new indexes. Use it when an index looks wrong.",
                }}
                confirm={{
                  title: `Rebuild ${indexed.length} indexes from scratch?`,
                  text:
                    `${indexed.join(", ")}: each table is read in full, one type after another, which can take long ` +
                    "on large tables. Search keeps using the current indexes until each new one is complete.",
                }}
                onRebuild={rebuildAll}
              />
            )}
            {status.data?.admin && db?.ok && (
              <Button variant="outline" onClick={() => navigate("/ontology/audit")}>
                <ScrollText /> Audit log
              </Button>
            )}
            <Button onClick={() => navigate("/ontology/new")}>
              <Plus /> New object type
            </Button>
          </>
        }
      />
      {types.error && <ErrorAlert title="The object model can't be read" error={types.error} />}
      {rebuildError != null && (
        <div className="mb-4">
          <ErrorAlert title="Fast search wasn't rebuilt" error={rebuildError} />
        </div>
      )}
      <IndexActivity types={nodes.filter((n) => !n.draft && n.type.index).map((n) => n.type)} />
      {rebuilt && (
        <div className="mb-4 flex items-center gap-2 rounded-lg border border-violet-500/40 bg-violet-500/5 px-3 py-2 text-sm">
          <Zap className="size-4 text-violet-500" /> {rebuilt}
          <button
            type="button"
            className="text-muted-foreground ml-auto"
            onClick={() => setRebuilt(null)}
            aria-label="Close"
          >
            <X className="size-4" />
          </button>
        </div>
      )}
      {db && !db.ok && (
        <div className="text-muted-foreground mb-4 flex items-center gap-2 rounded-lg border border-dashed px-3 py-2 text-sm">
          <Database className="size-4" />
          {db.configured
            ? `The object model's database isn't reachable: ${db.error}`
            : "Actions, versions and the audit log are off: set PROOFLIX_DATABASE_URL in Settings & Management → System."}
        </div>
      )}
      {types.data?.broken.map((b) => (
        <div key={b} className="mb-3">
          <ErrorAlert title="A definition file can't be read" error={new Error(b)} />
        </div>
      ))}
      {types.isLoading ? (
        <Skeleton className="h-96" />
      ) : nodes.length === 0 ? (
        <EmptyState onNew={() => navigate("/ontology/new")} />
      ) : view === "metrics" ? (
        <MetricsView nodes={nodes} drafts={types.data?.drafts ?? []} />
      ) : (
        <div className="grid gap-4 @3xl/main:grid-cols-[1fr_20rem]">
          <div className="grid min-w-0 content-start gap-4">
            {view === "graph" ? (
              <Graph
                nodes={nodes}
                selected={current?.type.api_name}
                onSelect={setSelected}
                suggestions={suggestions}
                onAdd={add}
              />
            ) : (
              <div className="grid content-start gap-3 @xl/main:grid-cols-2">
                {nodes.map((n) => (
                  <TypeCard
                    key={n.type.api_name}
                    node={n}
                    active={current?.type.api_name === n.type.api_name}
                    onClick={() => setSelected(n.type.api_name)}
                  />
                ))}
              </div>
            )}
            {addError != null && <ErrorAlert title="The link wasn't added" error={addError} />}
            {suggestions.length > 0 && <Suggestions suggestions={suggestions} adding={adding} onAdd={add} />}
          </div>
          {current && (
            <Details
              node={current}
              hasDraft={hasDraft(current.type.api_name)}
              version={types.data?.versions?.[current.type.api_name]}
            />
          )}
        </div>
      )}
    </div>
  )
}

type MetricState = "published" | "new in draft" | "edited in draft" | "removed in draft"

/** Every type's metrics in one table: published ones, and what each type's draft adds, changes or removes. */
function MetricsView({ nodes, drafts }: { nodes: Node[]; drafts: ObjectType[] }) {
  const navigate = useNavigate()
  const rows = nodes.flatMap((n) => {
    const name = n.type.api_name
    const draft = n.draft ? n.type : drafts.find((d) => d.api_name === name)
    const live = n.draft ? [] : (n.type.metrics ?? [])
    const drafted = draft?.metrics ?? null
    const out: { type: ObjectType; m: Metric; state: MetricState }[] = live.map((m) => {
      const d = drafted?.find((x) => x.api_name === m.api_name)
      const state: MetricState =
        drafted === null
          ? "published"
          : !d
            ? "removed in draft"
            : JSON.stringify(d) !== JSON.stringify(m)
              ? "edited in draft"
              : "published"
      return { type: n.type, m: state === "edited in draft" ? d! : m, state }
    })
    for (const d of drafted ?? [])
      if (!live.some((m) => m.api_name === d.api_name)) out.push({ type: draft!, m: d, state: "new in draft" })
    return out
  })
  const typesWithout = nodes.filter((n) => !rows.some((r) => r.type.api_name === n.type.api_name))
  return (
    <Card>
      <CardContent className="grid gap-4">
        <p className="text-muted-foreground text-sm">
          Every type's metrics: named business measures that Studio's numbers and charts, AI Assist and Entity Guard's
          digests use. Click one to edit it in its type's wizard; a change goes live when the type is published. Each
          metric's value over all objects is in the wizard's checks.
        </p>
        {rows.length === 0 ? (
          <p className="text-muted-foreground rounded-lg border border-dashed px-3 py-6 text-center text-sm">
            No metrics yet. Open a type in the wizard and add them on its Metrics step.
          </p>
        ) : (
          <div className="overflow-x-auto">
            <table className="w-full text-sm">
              <thead className="text-muted-foreground text-left text-xs">
                <tr className="border-b">
                  <th className="py-2 pr-4 font-medium">Type</th>
                  <th className="py-2 pr-4 font-medium">Metric</th>
                  <th className="py-2 pr-4 font-medium">Name</th>
                  <th className="py-2 pr-4 font-medium">Formula</th>
                  <th className="py-2 pr-4 font-medium">Shown as</th>
                  <th className="py-2 font-medium">State</th>
                </tr>
              </thead>
              <tbody>
                {rows.map(({ type, m, state }) => (
                  <tr
                    key={`${type.api_name}.${m.api_name}`}
                    className="hover:bg-muted/50 cursor-pointer border-b last:border-0"
                    onClick={() => navigate(`/ontology/${type.api_name}?step=metrics`)}
                  >
                    <td className="py-2 pr-4">
                      <span className="flex items-center gap-2">
                        <TypeAvatar name={type.api_name} size="sm" /> {type.api_name}
                      </span>
                    </td>
                    <td className="py-2 pr-4">
                      <div className="font-medium">{m.label || m.api_name}</div>
                      {m.description && <div className="text-muted-foreground text-xs">{m.description}</div>}
                    </td>
                    <td className="py-2 pr-4 font-mono text-xs">{m.api_name}</td>
                    <td className="py-2 pr-4">{metricWords(m, type.api_name)}</td>
                    <td className="text-muted-foreground py-2 pr-4">{shownAs(m)}</td>
                    <td className="py-2">
                      <Badge variant={state === "published" ? "secondary" : "outline"}>{state}</Badge>
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        )}
        {typesWithout.length > 0 && (
          <p className="text-muted-foreground text-xs">
            No metrics on {typesWithout.map((n) => n.type.api_name).join(", ")}.
          </p>
        )}
      </CardContent>
    </Card>
  )
}

function EmptyState({ onNew }: { onNew: () => void }) {
  return (
    <Card>
      <CardContent className="grid justify-items-center gap-3 py-14 text-center">
        <span className="bg-muted flex size-14 items-center justify-center rounded-full">
          <Network className="text-muted-foreground size-7" />
        </span>
        <h2 className="text-lg font-semibold">No object types yet</h2>
        <p className="text-muted-foreground max-w-md text-sm">
          Pick a table from the catalog (bronze, silver or gold), give its rows an identity and meaning, link it to
          other types, and publish it. Each step is checked against the data.
        </p>
        <Button onClick={onNew}>
          <Plus /> New object type
        </Button>
      </CardContent>
    </Card>
  )
}

function TypeCard({ node, active, onClick }: { node: Node; active?: boolean; onClick: () => void }) {
  const t = node.type
  return (
    <button
      type="button"
      onClick={onClick}
      className={cn(
        "bg-card hover:bg-accent/40 flex w-full flex-col gap-3 rounded-xl border p-3 text-left shadow-xs transition",
        active && "border-violet-500 ring-2 ring-violet-500/20",
        node.draft && "border-dashed",
      )}
    >
      <div className="flex items-center gap-3">
        <TypeAvatar name={t.api_name} muted={node.draft} />
        <div className="min-w-0">
          <div className="truncate font-semibold">{t.api_name}</div>
          <div className="text-muted-foreground truncate font-mono text-xs">{t.source.table}</div>
        </div>
      </div>
      <div className="flex items-center justify-between gap-2">
        <LayerBadge layer={t.source.layer} short />
        <Badge variant={node.draft ? "outline" : "secondary"}>{node.draft ? "draft" : "published"}</Badge>
      </div>
    </button>
  )
}

const W = 760
const H = 440
const NW = 196
const NH = 92

/** The types on an ellipse, their links as labelled arrows. */
function Graph({
  nodes,
  selected,
  onSelect,
  suggestions,
  onAdd,
}: {
  nodes: Node[]
  selected?: string
  onSelect: (n: string) => void
  suggestions: LinkSuggestion[]
  onAdd: (s: LinkSuggestion) => void
}) {
  const pos = useMemo(() => {
    const out: Record<string, { x: number; y: number }> = {}
    nodes.forEach((n, i) => {
      if (nodes.length === 1) out[n.type.api_name] = { x: W / 2, y: H / 2 }
      else {
        const a = (2 * Math.PI * i) / nodes.length - Math.PI / 2
        out[n.type.api_name] = { x: W / 2 + Math.cos(a) * (W / 2 - NW / 2 - 16), y: H / 2 + Math.sin(a) * (H / 2 - 60) }
      }
    })
    return out
  }, [nodes])
  const edges = nodes.flatMap((n) =>
    n.type.links
      .filter((l) => pos[l.target] && l.target !== n.type.api_name)
      .map((l) => ({
        from: pos[n.type.api_name]!,
        to: pos[l.target]!,
        label: l.api_name,
        draft: n.draft,
        suggestion: null as LinkSuggestion | null,
      })),
  )
  for (const s of suggestions)
    if (pos[s.source] && pos[s.link.target])
      edges.push({ from: pos[s.source]!, to: pos[s.link.target]!, label: s.link.api_name, draft: true, suggestion: s })
  return (
    <div className="bg-muted/30 relative overflow-x-auto rounded-xl border">
      <div
        className="relative mx-auto"
        style={{
          width: W,
          height: H,
          backgroundImage: "radial-gradient(var(--border) 1px, transparent 1px)",
          backgroundSize: "22px 22px",
        }}
      >
        <svg width={W} height={H} className="absolute inset-0">
          <defs>
            <marker id="ont-arrow" viewBox="0 0 10 10" refX="9" refY="5" markerWidth="7" markerHeight="7" orient="auto">
              <path d="M0 0L10 5L0 10z" className="fill-violet-400" />
            </marker>
            <marker
              id="ont-arrow-s"
              viewBox="0 0 10 10"
              refX="9"
              refY="5"
              markerWidth="7"
              markerHeight="7"
              orient="auto"
            >
              <path d="M0 0L10 5L0 10z" className="fill-muted-foreground/60" />
            </marker>
          </defs>
          {edges.map((e, i) => {
            const dx = e.to.x - e.from.x
            const dy = e.to.y - e.from.y
            const len = Math.hypot(dx, dy) || 1
            // stop at the edge of the target card
            const t = Math.min(NW / 2 / Math.abs(dx || 1e-9), NH / 2 / Math.abs(dy || 1e-9)) * len
            const end = { x: e.to.x - (dx / len) * (t + 6), y: e.to.y - (dy / len) * (t + 6) }
            const mid = { x: (e.from.x + end.x) / 2, y: (e.from.y + end.y) / 2 }
            return (
              <g key={i}>
                <line
                  x1={e.from.x}
                  y1={e.from.y}
                  x2={end.x}
                  y2={end.y}
                  className={e.suggestion ? "stroke-muted-foreground/50" : "stroke-violet-400"}
                  strokeWidth={2}
                  strokeDasharray={e.draft ? "6 5" : undefined}
                  markerEnd={e.suggestion ? "url(#ont-arrow-s)" : "url(#ont-arrow)"}
                />
                <foreignObject x={mid.x - 70} y={mid.y - 13} width={140} height={26}>
                  <div className="flex justify-center">
                    {e.suggestion ? (
                      <button
                        type="button"
                        onClick={() => onAdd(e.suggestion!)}
                        title={`Suggested: ${e.suggestion.via}. Add it to a draft and check it.`}
                        className="bg-background text-muted-foreground hover:border-violet-400 hover:text-violet-700 flex items-center gap-1 rounded-full border border-dashed px-2 text-xs font-medium"
                      >
                        <Sparkles className="size-3" /> {e.label}?
                      </button>
                    ) : (
                      <span className="bg-background rounded-full border border-violet-300 px-2 text-xs font-medium text-violet-700 dark:text-violet-300">
                        {e.label}
                      </span>
                    )}
                  </div>
                </foreignObject>
              </g>
            )
          })}
        </svg>
        {nodes.map((n) => {
          const p = pos[n.type.api_name]!
          return (
            <div
              key={n.type.api_name}
              className="absolute"
              style={{ left: p.x - NW / 2, top: p.y - NH / 2, width: NW, height: NH }}
            >
              <TypeCard node={n} active={selected === n.type.api_name} onClick={() => onSelect(n.type.api_name)} />
            </div>
          )
        })}
      </div>
    </div>
  )
}

/** Links the columns suggest, each added with one click (to a draft, checked in the wizard before publishing). */
function Suggestions({
  suggestions,
  adding,
  onAdd,
}: {
  suggestions: LinkSuggestion[]
  adding: string | null
  onAdd: (s: LinkSuggestion) => void
}) {
  return (
    <Card>
      <CardContent className="grid gap-3">
        <div>
          <div className="flex items-center gap-2 text-sm font-semibold">
            <Sparkles className="size-4 text-violet-500" /> Suggested links
          </div>
          <p className="text-muted-foreground text-xs">
            Found from columns named like another type's key. Adding one opens the wizard on its Links step, where the
            match rate is checked before you publish.
          </p>
        </div>
        <ul className="divide-y">
          {suggestions.map((s) => (
            <li key={s.source + s.link.api_name} className="flex flex-wrap items-center gap-3 py-2">
              <TypeAvatar name={s.source} size="sm" />
              <span className="min-w-0 flex-1">
                <span className="block text-sm font-medium">
                  {s.source} <span className="text-violet-600 dark:text-violet-300">{s.link.api_name}</span> →{" "}
                  {s.link.target}
                  <span className="text-muted-foreground ml-2 text-xs font-normal">
                    {s.link.cardinality.replace(/-/g, " ")}
                  </span>
                </span>
                <code className="text-muted-foreground block truncate text-xs">{s.via}</code>
              </span>
              <Button
                size="sm"
                variant="outline"
                disabled={adding !== null}
                loading={adding === s.source + s.link.api_name}
                onClick={() => onAdd(s)}
              >
                <Plus /> Add link
              </Button>
            </li>
          ))}
        </ul>
      </CardContent>
    </Card>
  )
}

function Details({ node, hasDraft, version }: { node: Node; hasDraft: boolean; version?: number }) {
  const t = node.type
  const navigate = useNavigate()
  const qc = useQueryClient()
  const rules = [t.source.rows?.filter && "filter", t.source.rows?.latest_by && `latest per ${t.primary_key}`]
    .filter(Boolean)
    .join(", ")
  const remove = async () => {
    const what = node.draft ? `the draft of ${t.api_name}` : `the published type ${t.api_name}`
    if (!window.confirm(`Remove ${what}? Its definition file is deleted.`)) return
    await (node.draft ? api.deleteDraft(t.api_name) : api.unpublish(t.api_name))
    qc.invalidateQueries({ queryKey: ["ontology"] })
  }
  const rows: [string, React.ReactNode][] = [
    ["Source", <span className="font-mono text-xs break-all">{t.source.table}</span>],
    ["Row rules", rules || "none"],
    ["Key", t.primary_key],
    ["Title", t.title],
    ["Properties", `${t.properties.length} (${t.properties.filter((p) => p.sensitive).length} sensitive)`],
    ["Links", t.links.map((l) => `${l.api_name} → ${l.target}`).join(", ") || "none"],
    ["Actions", (t.actions ?? []).map((a) => a.label || a.api_name).join(", ") || "none"],
    ["Metrics", (t.metrics ?? []).map((m) => m.label || m.api_name).join(", ") || "none yet (add them in the wizard)"],
    ["AI Assist", t.ai ? "open (no sensitive values)" : "closed"],
    [
      "Seen by",
      (t.access?.view ?? []).length
        ? t
            .access!.view.map((p) =>
              p.replace("role:admin", "admins").replace("role:user", "everyone").replace("user:", ""),
            )
            .join(", ")
        : "everyone with the Objects tab",
    ],
    ...(version ? [["Version", `v${version}`] as [string, React.ReactNode]] : []),
  ]
  return (
    <Card className="h-fit">
      <CardContent className="grid gap-4">
        <div className="flex items-start gap-3">
          <TypeAvatar name={t.api_name} />
          <div className="min-w-0">
            <div className="text-lg font-semibold">{t.api_name}</div>
            <p className="text-muted-foreground text-sm">{t.description || "No description yet"}</p>
          </div>
        </div>
        {!node.draft && t.index && <IndexPanel name={t.api_name} source={t.source.table} />}
        <dl className="grid grid-cols-[6rem_1fr] gap-x-3 gap-y-2 text-sm">
          {rows.map(([k, v]) => (
            <div key={k} className="contents">
              <dt className="text-muted-foreground">{k}</dt>
              <dd className="min-w-0">{v}</dd>
            </div>
          ))}
        </dl>
        <div className="flex flex-wrap items-center gap-2">
          <LayerBadge layer={t.source.layer} />
          {node.draft ? <Badge variant="outline">draft</Badge> : <Badge variant="secondary">published</Badge>}
          {!node.draft && hasDraft && <Badge variant="outline">draft open</Badge>}
        </div>
        {t.source.layer === "bronze" && (
          <p className="text-muted-foreground text-xs">
            Raw data: rows may repeat per key and hold unmasked personal fields. Mark them sensitive in the wizard.
          </p>
        )}
        <div className="grid gap-2">
          <Button onClick={() => navigate(`/ontology/${t.api_name}`)}>
            <Pencil /> {node.draft || hasDraft ? "Continue in the wizard" : "Edit in the wizard"}
          </Button>
          {!node.draft && (
            <Button variant="outline" asChild>
              <Link to={`/objects?type=${t.api_name}`}>
                <Boxes /> Open in Objects
              </Link>
            </Button>
          )}
          <Button variant="ghost" className="text-muted-foreground" onClick={remove}>
            <Trash2 /> {node.draft ? "Discard the draft" : "Unpublish"}
          </Button>
        </div>
      </CardContent>
    </Card>
  )
}

/** A type's fast-search index: building (with progress), ready, stale or failed; rebuild or cancel. */
function IndexPanel({ name, source }: { name: string; source: string }) {
  const status = useIndexStatus()
  const qc = useQueryClient()
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState<unknown>(null)
  const idx = status.data?.types[name]
  const job = idx?.job
  const running = !!job && (job.state === "queued" || job.state === "running")
  const act = async (fn: () => Promise<unknown>) => {
    setBusy(true)
    setError(null)
    try {
      await fn()
      await qc.invalidateQueries({ queryKey: ["ontology", "index"] })
    } catch (e) {
      setError(e)
    } finally {
      setBusy(false)
    }
  }
  return (
    <div className="grid gap-2 rounded-lg border p-3 text-sm">
      <div className="flex items-center gap-2 font-medium">
        <Zap className="size-4 text-violet-500" /> Fast search
        <span className="ml-auto">
          {!status.data ? null : !status.data.configured ? (
            <Badge variant="outline">OpenSearch not set</Badge>
          ) : !status.data.ok ? (
            <Badge variant="outline">unreachable</Badge>
          ) : running ? (
            <Badge className="border-transparent bg-violet-500/15 text-violet-700 dark:text-violet-300">
              {job!.kind === "full" ? "building" : "updating"}
            </Badge>
          ) : idx?.ready ? (
            <Badge className="bg-status-succeeded/15 text-status-succeeded border-transparent">ready</Badge>
          ) : job?.state === "failed" ? (
            <Badge className="bg-status-failed/15 text-status-failed border-transparent">failed</Badge>
          ) : (
            <Badge variant="outline">{idx?.stale ? "out of date" : "not built"}</Badge>
          )}
        </span>
      </div>
      {status.data && !status.data.ok && status.data.error && (
        <p className="text-muted-foreground text-xs">{status.data.error}</p>
      )}
      {status.data && !status.data.configured && (
        <p className="text-muted-foreground text-xs">
          Set PROOFLIX_SEARCH_URL in Settings &amp; Management → System; until then search reads the lake.
        </p>
      )}
      {running && <IndexProgress job={job!} name={name} source={source} />}
      {idx?.state && !running && (
        <span className="text-muted-foreground text-xs">
          {idx.state.docs.toLocaleString()} objects · updated {formatDateTime(idx.state.updated)}
          {idx.state.fingerprint.startsWith("delta:") ? ` · Delta version ${idx.state.fingerprint.slice(6)}` : ""}
        </span>
      )}
      {job?.state === "failed" && job.error && <p className="text-status-failed text-xs break-words">{job.error}</p>}
      {error != null && <ErrorAlert title="Not done" error={error} />}
      {status.data?.ok && (
        <div className="flex gap-2">
          {running ? (
            <Button size="sm" variant="outline" loading={busy} onClick={() => act(() => api.cancelIndex(name))}>
              <X /> Cancel
            </Button>
          ) : (
            <RebuildButton
              size="sm"
              align="left"
              busy={busy}
              label="Update"
              title={`Apply ${source}'s new changes to the index (from scratch only where it must)`}
              update={{
                label: "Update with new changes",
                note: `Applies ${source}'s new Delta versions; builds from scratch only where it must.`,
              }}
              scratch={{ label: "Rebuild from scratch…", note: `Reads ${source} in full into a new index.` }}
              confirm={{
                title: `Rebuild ${name}'s index from scratch?`,
                text:
                  `${source} is read in full${idx?.state ? ` (${idx.state.docs.toLocaleString()} objects now)` : ""}, ` +
                  "which can take long on a large table. Search keeps using the current index until the new one is complete.",
              }}
              onRebuild={(full) => act(() => api.rebuildIndex(name, full))}
            />
          )}
        </div>
      )}
    </div>
  )
}

const compact = new Intl.NumberFormat(undefined, { notation: "compact", maximumFractionDigits: 1 })

/** "1 h 4 min", "13 min", "42 s" */
function span(seconds: number): string {
  const s = Math.max(0, Math.round(seconds))
  if (s < 60) return `${s} s`
  const m = Math.round(s / 60)
  if (m < 60) return `${m} min`
  return `${Math.floor(m / 60)} h ${m % 60} min`
}

/** A fast-search build as it runs: how far (a percentage and a bar), how fast, and how long is left. */
function IndexProgress({ job, name, source }: { job: IndexJob; name: string; source: string }) {
  // tick every second: the elapsed time, the speed and the time left move between polls
  const [now, setNow] = useState(() => Date.now())
  useEffect(() => {
    const t = window.setInterval(() => setNow(Date.now()), 1000)
    return () => window.clearInterval(t)
  }, [])
  const exact = job.total ? (job.done / job.total) * 100 : null
  const pct = exact === null ? null : Math.min(100, exact)
  const elapsed = job.started ? Math.max(0, (now - new Date(job.started).getTime()) / 1000) : null
  const rate = elapsed && elapsed > 2 && job.done > 0 ? job.done / elapsed : null
  const left = rate && job.total ? (job.total - job.done) / rate : null
  const queued = job.state === "queued"
  return (
    <div className="grid gap-3">
      <div className="bg-muted/40 grid gap-0.5 rounded-md px-2.5 py-2 text-xs">
        <span>
          {job.kind === "full" ? "Building" : "Updating"} the index of <span className="font-semibold">{name}</span>
        </span>
        <span className="text-muted-foreground truncate" title={source}>
          from <code className="font-mono">{source}</code>
        </span>
        <span className="font-medium tabular-nums">
          {job.done.toLocaleString()}
          {job.total ? ` of ${job.total.toLocaleString()}` : ""} {name} objects indexed
        </span>
      </div>
      <div className="flex items-end justify-between gap-3">
        <div className="flex items-baseline gap-1">
          <span className="text-3xl font-semibold tracking-tight tabular-nums">
            {queued ? "—" : pct === null ? compact.format(job.done) : pct < 10 ? pct.toFixed(1) : Math.floor(pct)}
          </span>
          {!queued && pct !== null && <span className="text-muted-foreground text-lg font-medium">%</span>}
        </div>
        <span className="text-muted-foreground pb-1 text-right text-xs">
          {queued ? "waiting to start" : left !== null ? `about ${span(left)} left` : "measuring the speed…"}
        </span>
      </div>

      <div className="bg-muted relative h-2.5 overflow-hidden rounded-full">
        <div
          className={cn(
            "relative h-full overflow-hidden rounded-full bg-gradient-to-r from-violet-500 via-fuchsia-500 to-pink-600 transition-[width] duration-700 ease-out",
            (pct === null || queued) && "w-1/3 animate-pulse",
          )}
          style={pct !== null && !queued ? { width: `${Math.max(pct, 1.5)}%` } : undefined}
        >
          {/* a light sweeping across the filled part while it works */}
          <span className="absolute inset-y-0 -left-1/2 w-1/2 animate-[index-sweep_1.8s_ease-in-out_infinite] bg-gradient-to-r from-transparent via-white/45 to-transparent" />
        </div>
      </div>
      <style>{"@keyframes index-sweep{from{transform:translateX(0)}to{transform:translateX(400%)}}"}</style>

      <div className="grid grid-cols-3 gap-2 text-xs">
        {[
          [
            "Left",
            job.total ? compact.format(Math.max(0, job.total - job.done)) : "—",
            job.total ? `${Math.max(0, job.total - job.done).toLocaleString()} objects still to index` : undefined,
          ],
          [
            "Speed",
            rate ? `${compact.format(rate)}/s` : "—",
            rate ? `${Math.round(rate).toLocaleString()} objects a second` : undefined,
          ],
          [
            "Elapsed",
            elapsed !== null ? span(elapsed) : "—",
            job.started ? `started ${formatDateTime(job.started)}` : undefined,
          ],
        ].map(([label, value, title]) => (
          <div key={label} className="bg-muted/50 grid gap-0.5 rounded-md px-2 py-1.5" title={title}>
            <span className="text-muted-foreground text-[11px]">{label}</span>
            <span className="truncate font-medium tabular-nums">{value}</span>
          </div>
        ))}
      </div>
      {job.note && <span className="text-muted-foreground text-xs">{job.note}</span>}
    </div>
  )
}

/**
 * Every type with Fast search, while any of them is being built (Rebuild all builds them one after another): which
 * one is building now, which wait, how many of each type's objects are indexed out of its total, how long each took
 * or has taken so far, and the run's total time (with an estimate of what is left). It stays after the last type is
 * done, showing the total, until closed.
 */
function IndexActivity({ types }: { types: ObjectType[] }) {
  const status = useIndexStatus()
  const all = status.data?.types ?? {}
  const jobOf = (name: string) => all[name]?.job ?? null
  const isActive = (name: string) => ["queued", "running"].includes(jobOf(name)?.state ?? "")
  const anyActive = types.some((t) => isActive(t.api_name))

  // the run: from the first job started while the panel watched, until it is closed
  const [since, setSince] = useState<number | null>(null)
  const [now, setNow] = useState(() => Date.now())
  useEffect(() => {
    if (anyActive && since === null) {
      const starts = types
        .map((t) => jobOf(t.api_name))
        .filter((j) => j && ["queued", "running"].includes(j.state) && j.started)
        .map((j) => new Date(j!.started!).getTime())
      setSince(starts.length ? Math.min(...starts) : Date.now())
    }
  })
  useEffect(() => {
    if (!anyActive) return
    const t = window.setInterval(() => setNow(Date.now()), 1000)
    return () => window.clearInterval(t)
  }, [anyActive])
  if (since === null) return null

  const ms = (iso: string | null | undefined) => (iso ? new Date(iso).getTime() : null)
  // the jobs of this run: still to do, or started since it began
  const inRun = (name: string) => {
    const j = jobOf(name)
    return !!j && (isActive(name) || (ms(j.started) ?? 0) >= since - 1000)
  }
  const rows = types.filter((t) => inRun(t.api_name))
  const building = rows.filter((t) => jobOf(t.api_name)?.state === "running")
  const waiting = rows.filter((t) => jobOf(t.api_name)?.state === "queued")
  const finished = rows.filter((t) => !isActive(t.api_name))

  // speed so far (objects a second over the run's finished and running jobs), to estimate what is left
  let objects = 0
  let seconds = 0
  for (const t of rows) {
    const j = jobOf(t.api_name)!
    const start = ms(j.started)
    if (!start || j.state === "queued") continue
    objects += j.done
    seconds += ((ms(j.finished) ?? now) - start) / 1000
  }
  const rate = seconds > 2 && objects > 0 ? objects / seconds : null
  const leftOf = (name: string): number | null => {
    const j = jobOf(name)!
    if (!rate) return null
    if (j.state === "running") return j.total ? Math.max(0, j.total - j.done) / rate : null
    if (j.state === "queued") {
      const expected = j.total ?? all[name]?.state?.docs ?? null // its current index's size, until it starts
      return expected ? expected / rate : null
    }
    return 0
  }
  const lefts = rows.map((t) => leftOf(t.api_name))
  const totalLeft = anyActive && lefts.every((l) => l !== null) ? lefts.reduce((a, b) => a! + b!, 0) : null
  const ends = finished.map((t) => ms(jobOf(t.api_name)!.finished) ?? since)
  const elapsed = ((anyActive ? now : Math.max(since, ...ends)) - since) / 1000
  const failed = finished.filter((t) => jobOf(t.api_name)!.state !== "done").length

  return (
    <div className="mb-4 grid gap-3 rounded-xl border border-violet-500/30 bg-violet-500/[0.04] p-4">
      <div className="flex flex-wrap items-center gap-x-3 gap-y-1 text-sm">
        <Zap className="size-4 text-violet-500" />
        <span className="font-semibold">Fast search</span>
        <span className="text-muted-foreground">
          {anyActive
            ? `${building.length ? `building ${building.map((t) => t.api_name).join(", ")}` : "starting"}${
                waiting.length ? ` · ${waiting.length} waiting` : ""
              }`
            : failed
              ? `finished: ${finished.length - failed} done, ${failed} not`
              : `all ${finished.length} done`}
        </span>
        <span className="ml-auto flex items-center gap-2">
          <span className="bg-background flex items-center gap-1.5 rounded-full border px-2.5 py-0.5 text-xs tabular-nums">
            <Timer className="text-muted-foreground size-3.5" />
            <span className="text-muted-foreground">{anyActive ? "Total so far" : "Total time"}</span>
            <span className="font-semibold">{span(elapsed)}</span>
            {totalLeft !== null && <span className="text-muted-foreground">· about {span(totalLeft)} left</span>}
          </span>
          {!anyActive && (
            <button
              type="button"
              className="text-muted-foreground hover:text-foreground"
              onClick={() => setSince(null)}
              aria-label="Close"
            >
              <X className="size-4" />
            </button>
          )}
        </span>
      </div>
      <div className="grid gap-2">
        {rows.map((t) => {
          const idx = all[t.api_name]
          const job = jobOf(t.api_name)!
          const running = job.state === "running"
          const queued = job.state === "queued"
          const doneOk = job.state === "done"
          const total = job.total ?? (queued ? null : (idx?.state?.docs ?? null))
          const done = doneOk && !job.total ? (idx?.state?.docs ?? job.done) : job.done
          const pct = doneOk ? 100 : total ? Math.min(100, (done / total) * 100) : null
          const took = job.started ? ((ms(job.finished) ?? now) - ms(job.started)!) / 1000 : null
          const left = leftOf(t.api_name)
          const state = running
            ? {
                text: job.kind === "full" ? "building now" : "updating now",
                tone: "text-violet-700 dark:text-violet-300",
              }
            : queued
              ? { text: "waiting", tone: "text-muted-foreground" }
              : doneOk
                ? { text: job.kind === "full" ? "built" : "updated", tone: "text-status-succeeded" }
                : { text: job.state, tone: "text-status-failed" }
          const time = running
            ? `${took !== null ? span(took) : "—"} so far${left !== null ? ` · about ${span(left)} left` : ""}`
            : queued
              ? left !== null
                ? `about ${span(left)}`
                : "not started"
              : took !== null
                ? `took ${span(took)}`
                : ""
          return (
            <div
              key={t.api_name}
              className={cn(
                "bg-card grid gap-1.5 rounded-lg border px-3 py-2",
                running && "border-violet-500/50 shadow-sm",
              )}
            >
              <div className="flex min-w-0 items-center gap-2 text-sm">
                {running ? (
                  <span className="relative flex size-2">
                    <span className="absolute inline-flex size-full animate-ping rounded-full bg-violet-500 opacity-60" />
                    <span className="relative inline-flex size-2 rounded-full bg-violet-500" />
                  </span>
                ) : (
                  <span
                    className={cn(
                      "size-2 rounded-full",
                      doneOk ? "bg-status-succeeded" : queued ? "bg-muted-foreground/40" : "bg-status-failed",
                    )}
                  />
                )}
                <span className="font-medium">{t.api_name}</span>
                <code className="text-muted-foreground min-w-0 truncate font-mono text-xs">{t.source.table}</code>
                <span className="ml-auto flex shrink-0 items-center gap-2 text-xs">
                  {time && (
                    <span className="text-muted-foreground flex items-center gap-1 tabular-nums">
                      <Timer className="size-3.5" /> {time}
                    </span>
                  )}
                  <span className={cn("font-medium", state.tone)}>{state.text}</span>
                </span>
              </div>
              <div className="flex items-center gap-3">
                <div className="bg-muted h-1.5 flex-1 overflow-hidden rounded-full">
                  <div
                    className={cn(
                      "h-full rounded-full transition-[width] duration-700",
                      running
                        ? "bg-gradient-to-r from-violet-500 to-pink-600"
                        : doneOk
                          ? "bg-status-succeeded/60"
                          : "bg-muted-foreground/30",
                    )}
                    style={{ width: `${queued ? 0 : (pct ?? 0)}%` }}
                  />
                </div>
                <span className="text-muted-foreground shrink-0 text-xs tabular-nums">
                  {queued
                    ? "not started"
                    : `${done.toLocaleString()}${total ? ` of ${total.toLocaleString()}` : ""} objects${pct !== null && running ? ` · ${pct < 10 ? pct.toFixed(1) : Math.floor(pct)}%` : ""}`}
                </span>
              </div>
              {!running && !queued && !doneOk && job.error && (
                <p className="text-status-failed text-xs break-words">{job.error}</p>
              )}
            </div>
          )
        })}
      </div>
    </div>
  )
}

/**
 * Fast search's split button: the button applies the tables' new Delta versions (the indexer builds from scratch
 * only where it must); the menu beside it rebuilds from scratch, after saying what that means. Used in the header
 * (every type) and in a type's panel.
 */
function RebuildButton({
  busy,
  label,
  title,
  update,
  scratch,
  confirm,
  onRebuild,
  size,
  align = "right",
}: {
  busy: boolean
  label: string
  title: string
  /** the menu's two items: the delta (what the button does) and from scratch */
  update: { label: string; note: string }
  scratch: { label: string; note: string }
  /** the question before rebuilding from scratch */
  confirm: { title: string; text: string }
  onRebuild: (full: boolean) => void
  size?: "sm"
  /** the menu's side */
  align?: "left" | "right"
}) {
  const [open, setOpen] = useState(false)
  const [confirming, setConfirming] = useState(false)
  const close = () => {
    setOpen(false)
    setConfirming(false)
  }
  return (
    <div className="relative flex">
      <Button
        variant="outline"
        size={size}
        className="rounded-r-none"
        loading={busy}
        onClick={() => onRebuild(false)}
        title={title}
      >
        <RefreshCw /> {label}
      </Button>
      <Button
        variant="outline"
        size="icon"
        className={cn("-ml-px rounded-l-none", size === "sm" && "size-8")}
        disabled={busy}
        onClick={() => (open ? close() : setOpen(true))}
        aria-expanded={open}
        aria-label="More ways to rebuild fast search"
      >
        <ChevronDown />
      </Button>
      {open && (
        <>
          <div className="fixed inset-0 z-20" onClick={close} aria-hidden />
          <div
            role="menu"
            className={cn(
              "bg-popover absolute top-full z-30 mt-1 w-80 max-w-[calc(100vw-2rem)] rounded-lg border p-1 shadow-lg",
              align === "right" ? "right-0" : "left-0",
            )}
          >
            {!confirming ? (
              <>
                <button
                  type="button"
                  role="menuitem"
                  onClick={() => {
                    close()
                    onRebuild(false)
                  }}
                  className="hover:bg-accent flex w-full items-start gap-2.5 rounded-md px-2.5 py-2 text-left"
                >
                  <Zap className="mt-0.5 size-4 shrink-0 text-violet-500" />
                  <span className="grid gap-0.5">
                    <span className="text-sm font-medium">
                      {update.label} <span className="text-muted-foreground text-xs font-normal">· default</span>
                    </span>
                    <span className="text-muted-foreground text-xs">{update.note}</span>
                  </span>
                </button>
                <button
                  type="button"
                  role="menuitem"
                  onClick={() => setConfirming(true)}
                  className="hover:bg-accent flex w-full items-start gap-2.5 rounded-md px-2.5 py-2 text-left"
                >
                  <RefreshCw className="text-muted-foreground mt-0.5 size-4 shrink-0" />
                  <span className="grid gap-0.5">
                    <span className="text-sm font-medium">{scratch.label}</span>
                    <span className="text-muted-foreground text-xs">{scratch.note}</span>
                  </span>
                </button>
              </>
            ) : (
              <div className="grid gap-3 p-2">
                <div className="grid gap-1">
                  <span className="text-sm font-semibold">{confirm.title}</span>
                  <span className="text-muted-foreground text-xs">{confirm.text}</span>
                </div>
                <div className="flex justify-end gap-2">
                  <Button size="sm" variant="ghost" onClick={close}>
                    Cancel
                  </Button>
                  <Button
                    size="sm"
                    onClick={() => {
                      close()
                      onRebuild(true)
                    }}
                  >
                    <RefreshCw /> Rebuild from scratch
                  </Button>
                </div>
              </div>
            )}
          </div>
        </>
      )}
    </div>
  )
}
