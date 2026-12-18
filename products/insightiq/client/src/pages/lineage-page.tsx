import { useEffect, useMemo, useState } from "react"
import { Link, useSearchParams } from "react-router"
import {
  Database,
  ExternalLink,
  Filter,
  LayoutDashboard,
  Network,
  ShieldCheck,
  Sigma,
  Table2,
  Workflow,
  X,
  type LucideIcon,
} from "lucide-react"

import { ErrorAlert } from "@prooflix/ui/app/error-alert"
import { PageHeader } from "@prooflix/ui/app/page-header"
import { Badge } from "@prooflix/ui/components/ui/badge"
import { Button } from "@prooflix/ui/components/ui/button"
import { Card, CardContent, CardHeader, CardTitle } from "@prooflix/ui/components/ui/card"
import { Input } from "@prooflix/ui/components/ui/input"
import { Skeleton } from "@prooflix/ui/components/ui/skeleton"
import { productHref } from "@prooflix/ui/lib/products"
import { LayerBadge } from "@/components/ontology-ui"
import { useLineage } from "@/lib/api"
import type { Lineage, LineageNode } from "@/lib/types"
import { useFitToWindow } from "@/lib/use-fit-to-window"
import { cn } from "@/lib/utils"

type Kind = LineageNode["kind"]

const KINDS: Record<Kind, { one: string; many: string; icon: LucideIcon; color: string }> = {
  source: { one: "Source", many: "Sources", icon: Database, color: "#64748B" },
  pipeline: { one: "Pipeline", many: "Pipelines", icon: Workflow, color: "#2563EB" },
  table: { one: "Table", many: "Tables", icon: Table2, color: "#B45309" },
  type: { one: "Object type", many: "Object types", icon: Network, color: "#8B5CF6" },
  function: { one: "Function", many: "Functions", icon: Sigma, color: "#D97706" },
  guard: { one: "Guard", many: "Guards", icon: ShieldCheck, color: "#059669" },
  set: { one: "Object set", many: "Object sets", icon: Filter, color: "#DB2777" },
  app: { one: "Studio app", many: "Studio apps", icon: LayoutDashboard, color: "#0891B2" },
}

const W = 172
const H = 44
const COL = W + 64
const GAP = 14
const LANE = 10 // the room an arrow takes where it passes a column it has nothing to do with

/** Everything reachable from a node, following the arrows (or, `back`, against them) */
function reach(id: string, edges: Lineage["edges"], back = false): Set<string> {
  const next = new Map<string, string[]>()
  for (const e of edges) {
    const [a, b] = back ? [e.to, e.from] : [e.from, e.to]
    next.set(a, [...(next.get(a) ?? []), b])
  }
  const seen = new Set<string>()
  const todo = [id]
  while (todo.length)
    for (const n of next.get(todo.pop()!) ?? [])
      if (!seen.has(n) && n !== id) {
        seen.add(n)
        todo.push(n)
      }
  return seen
}

/**
 * Where each node stands: a column after everything it is made from, its row near those it is joined to. An arrow
 * over several columns gets a lane of its own in each (`via`), so it never runs behind a node it isn't about.
 */
function layout(nodes: LineageNode[], edges: Lineage["edges"]) {
  const before = new Map<string, string[]>(nodes.map((n) => [n.id, []]))
  const after = new Map<string, string[]>(nodes.map((n) => [n.id, []]))
  for (const e of edges) {
    before.get(e.to)?.push(e.from)
    after.get(e.from)?.push(e.to)
  }
  const col = new Map<string, number>()
  const open = new Set<string>() // on the way down: an arrow back to one of these closes a circle, and is skipped
  const place = (id: string): number => {
    const known = col.get(id)
    if (known !== undefined) return known
    open.add(id)
    let c = 0
    for (const b of before.get(id)!) if (!open.has(b)) c = Math.max(c, place(b) + 1)
    open.delete(id)
    col.set(id, c)
    return c
  }
  nodes.forEach((n) => place(n.id))
  // what is made from nothing stands just before what uses it, not at the far left
  for (const n of nodes) {
    const users = after.get(n.id)!
    if (!before.get(n.id)!.length && users.length)
      col.set(n.id, Math.max(0, Math.min(...users.map((u) => col.get(u)!)) - 1))
  }
  const columns: string[][] = Array.from({ length: Math.max(0, ...col.values()) + 1 }, () => [])
  for (const n of nodes) columns[col.get(n.id)!]!.push(n.id)
  const joined = new Map<string, string[]>()
  const join = (a: string, b: string) => {
    joined.set(a, [...(joined.get(a) ?? []), b])
    joined.set(b, [...(joined.get(b) ?? []), a])
  }
  const via = new Map<string, string[]>()
  for (const e of edges) {
    const lanes: string[] = []
    for (let c = col.get(e.from)! + 1; c < col.get(e.to)!; c++) {
      const lane = `${e.from}>${e.to}>${c}`
      columns[c]!.push(lane)
      lanes.push(lane)
    }
    via.set(`${e.from}>${e.to}`, lanes)
    const path = [e.from, ...lanes, e.to]
    path.slice(1).forEach((x, i) => join(path[i]!, x))
  }
  const row = new Map<string, number>()
  columns.forEach((ids) => ids.forEach((id, i) => row.set(id, i / ids.length)))
  // a few sweeps that bring joined nodes to nearby rows, so fewer arrows cross
  for (let sweep = 0; sweep < 8; sweep++)
    for (const ids of sweep % 2 ? [...columns].reverse() : columns) {
      const mean = new Map(
        ids.map((id) => {
          const near = joined.get(id) ?? []
          return [id, near.length ? near.reduce((t, x) => t + row.get(x)!, 0) / near.length : row.get(id)!]
        }),
      )
      ids.sort((a, b) => mean.get(a)! - mean.get(b)!)
      ids.forEach((id, i) => row.set(id, i / ids.length))
    }
  const tall = (id: string) => (via.size && !col.has(id) ? LANE : H)
  const heights = columns.map((ids) => ids.reduce((t, id) => t + tall(id) + GAP, -GAP))
  const height = Math.max(H, ...heights)
  const at = new Map<string, { x: number; y: number }>()
  columns.forEach((ids, c) => {
    let y = (height - heights[c]!) / 2
    for (const id of ids) {
      at.set(id, { x: c * COL, y })
      y += tall(id) + GAP
    }
  })
  return { at, via, width: columns.length * COL - (COL - W), height }
}

/** An arrow's line: from one node to another, through its lanes */
function line(from: { x: number; y: number }, lanes: { x: number; y: number }[], to: { x: number; y: number }) {
  let [x, y] = [from.x + W, from.y + H / 2]
  let d = `M${x} ${y}`
  const curve = (x2: number, y2: number) => {
    const bend = x2 > x ? (x2 - x) / 2 : 60
    d += ` C${x + bend} ${y} ${x2 - bend} ${y2} ${x2} ${y2}`
    ;[x, y] = [x2, y2]
  }
  for (const p of lanes) {
    curve(p.x, p.y + LANE / 2)
    x = p.x + W
    d += ` H${x}`
  }
  curve(to.x - 2, to.y + H / 2)
  return d
}

/** Where a node is opened: a page of InsightIQ, or of IngestIQ (another product, so a plain address) */
function pageOf(n: LineageNode): { to?: string; href?: string } {
  const key = encodeURIComponent(n.key)
  if (n.kind === "type") return { to: `/ontology/${key}` }
  if (n.kind === "guard") return { to: `/entity-guard/${key}` }
  if (n.kind === "set") return { to: `/objects/sets/${key}` }
  if (n.kind === "app") return { to: `/studio/${key}` }
  if (n.kind === "function") return { to: "/functions" }
  if (n.kind === "pipeline") return { href: productHref("ingestiq", `/pipelines/${key}`) }
  if (n.kind === "table" && !n.missing) return { href: productHref("ingestiq", `/catalog?table=${key}`) }
  return {}
}

/**
 * The workspace's lineage: from a source table through the pipelines and tables to the object types, and on to what
 * is built on them. Choosing one shows where it comes from and what a change to it reaches.
 */
export function LineagePage() {
  const lineage = useLineage()
  const [params, setParams] = useSearchParams()
  const [find, setFind] = useState("")
  const [off, setOff] = useState<Set<Kind>>(new Set())
  const [only, setOnly] = useState(true)
  const fit = useFitToWindow<HTMLDivElement>()
  const data = lineage.data
  const byId = useMemo(() => new Map((data?.nodes ?? []).map((n) => [n.id, n])), [data])
  const chosen = byId.get(params.get("at") ?? "")
  const choose = (id: string | null) => setParams(id ? { at: id } : {})
  const up = useMemo(() => (chosen && data ? reach(chosen.id, data.edges, true) : new Set<string>()), [chosen, data])
  const down = useMemo(() => (chosen && data ? reach(chosen.id, data.edges) : new Set<string>()), [chosen, data])

  const { nodes, edges, alone } = useMemo(() => {
    const joined = new Set((data?.edges ?? []).flatMap((e) => [e.from, e.to]))
    const shown = (data?.nodes ?? []).filter((n) =>
      chosen && only
        ? n.id === chosen.id || up.has(n.id) || down.has(n.id)
        : !off.has(n.kind) && (joined.has(n.id) || n.id === chosen?.id),
    )
    const ids = new Set(shown.map((n) => n.id))
    return {
      nodes: shown,
      edges: (data?.edges ?? []).filter((e) => ids.has(e.from) && ids.has(e.to)),
      alone: (data?.nodes ?? []).filter((n) => !joined.has(n.id)),
    }
  }, [data, chosen, only, up, down, off])
  const { at, via, width, height } = useMemo(() => layout(nodes, edges), [nodes, edges])
  // drawn smaller to fit its card, down to 75%; a bigger graph scrolls, to the chosen node
  const [room, setRoom] = useState(0)
  useEffect(() => {
    const el = fit.ref.current
    if (!el) return
    const seen = new ResizeObserver(() => setRoom(el.clientWidth - 48))
    seen.observe(el)
    return () => seen.disconnect()
  }, [fit.ref, data])
  const scale = room > 0 ? Math.min(1, Math.max(0.75, room / width)) : 1
  useEffect(() => {
    const el = fit.ref.current
    const p = chosen && at.get(chosen.id)
    if (el && p)
      el.scrollTo({
        left: (p.x + W / 2) * scale + 24 - el.clientWidth / 2,
        top: (p.y + H / 2) * scale + 24 - el.clientHeight / 2,
      })
  }, [fit.ref, chosen, at, scale])
  const text = find.trim().toLowerCase()
  const matches = text
    ? (data?.nodes ?? []).filter((n) => `${n.label} ${n.key}`.toLowerCase().includes(text)).slice(0, 12)
    : []
  const present = (Object.keys(KINDS) as Kind[]).filter((k) => data?.nodes.some((n) => n.kind === k))
  const lit = (id: string) => !chosen || id === chosen.id || up.has(id) || down.has(id)
  const inferred = edges.some((e) => e.how === "inferred")

  return (
    <>
      <PageHeader
        title="Lineage"
        description="Where each object's data comes from, and what a change to a table, a pipeline or a type reaches."
      />
      {lineage.error && <ErrorAlert title="The lineage can't be read" error={lineage.error} />}
      {lineage.isLoading && <Skeleton className="h-96" />}
      {data && (
        <div className="grid gap-3">
          <div className="flex flex-wrap items-center gap-2">
            <div className="relative w-72">
              <Input
                placeholder="Find a table, a pipeline, a type…"
                value={find}
                onChange={(e) => setFind(e.target.value)}
                onKeyDown={(e) => {
                  if (e.key === "Escape") setFind("")
                  if (e.key === "Enter" && matches[0]) {
                    choose(matches[0].id)
                    setFind("")
                  }
                }}
              />
              {text && (
                <ul className="bg-popover absolute inset-x-0 top-10 z-20 max-h-80 overflow-auto rounded-lg border shadow-lg">
                  {matches.map((n) => (
                    <li key={n.id}>
                      <button
                        type="button"
                        className="hover:bg-accent flex w-full items-center gap-2 px-3 py-2 text-left text-sm"
                        onClick={() => {
                          choose(n.id)
                          setFind("")
                        }}
                      >
                        <KindIcon kind={n.kind} />
                        <span className="min-w-0 flex-1 truncate">{n.label}</span>
                        <span className="text-muted-foreground text-xs">{KINDS[n.kind].one}</span>
                      </button>
                    </li>
                  ))}
                  {!matches.length && (
                    <li className="text-muted-foreground px-3 py-2 text-sm">Nothing has that name.</li>
                  )}
                </ul>
              )}
            </div>
            {chosen ? (
              <label className="flex items-center gap-2 text-sm">
                <input
                  type="checkbox"
                  className="size-4 accent-violet-500"
                  checked={only}
                  onChange={(e) => setOnly(e.target.checked)}
                />
                Only what {chosen.label} is joined to
              </label>
            ) : (
              present.map((k) => (
                <Button
                  key={k}
                  size="sm"
                  variant="outline"
                  aria-pressed={!off.has(k)}
                  className={cn(off.has(k) && "opacity-50")}
                  onClick={() => {
                    const next = new Set(off)
                    if (!next.delete(k)) next.add(k)
                    setOff(next)
                  }}
                >
                  <KindIcon kind={k} /> {KINDS[k].many}
                </Button>
              ))
            )}
          </div>
          <div className={cn("grid gap-3", chosen && "@4xl/main:grid-cols-[minmax(0,1fr)_20rem]")}>
            <Card className="min-w-0 py-0">
              <div ref={fit.ref} style={fit.style} className="min-h-80 overflow-auto p-6">
                {nodes.length === 0 ? (
                  <p className="text-muted-foreground text-sm">
                    {data.nodes.length
                      ? "Nothing to show with these kinds hidden."
                      : "Nothing yet: the lineage fills in as pipelines write tables and object types are published."}
                  </p>
                ) : (
                  <div style={{ width: width * scale, height: height * scale }}>
                    <div className="relative origin-top-left" style={{ width, height, transform: `scale(${scale})` }}>
                      <svg width={width} height={height} className="absolute inset-0" aria-hidden>
                        <defs>
                          <marker
                            id="lineage-arrow"
                            viewBox="0 0 8 8"
                            refX="7"
                            refY="4"
                            markerWidth="7"
                            markerHeight="7"
                            orient="auto"
                          >
                            <path d="M0 0 L8 4 L0 8 z" className="fill-muted-foreground" />
                          </marker>
                        </defs>
                        {edges.map((e) => {
                          const key = `${e.from}>${e.to}`
                          return (
                            <path
                              key={key}
                              d={line(
                                at.get(e.from)!,
                                via.get(key)!.map((x) => at.get(x)!),
                                at.get(e.to)!,
                              )}
                              fill="none"
                              className="stroke-muted-foreground"
                              strokeWidth={1.25}
                              strokeDasharray={e.how === "inferred" ? "4 4" : undefined}
                              opacity={lit(e.from) && lit(e.to) ? 0.7 : 0.12}
                              markerEnd="url(#lineage-arrow)"
                            />
                          )
                        })}
                      </svg>
                      {nodes.map((n) => {
                        const p = at.get(n.id)!
                        return (
                          <button
                            key={n.id}
                            type="button"
                            title={`${KINDS[n.kind].one} ${n.label}`}
                            aria-pressed={n.id === chosen?.id}
                            onClick={() => choose(n.id === chosen?.id ? null : n.id)}
                            className={cn(
                              "bg-card absolute flex items-center gap-2 rounded-lg border px-2.5 text-left text-xs shadow-xs transition-opacity",
                              n.id === chosen?.id ? "ring-2 ring-violet-500" : "hover:border-violet-500/60",
                              n.missing && "border-dashed",
                              !lit(n.id) && "opacity-25",
                            )}
                            style={{ left: p.x, top: p.y, width: W, height: H }}
                          >
                            <KindIcon kind={n.kind} />
                            <span className="min-w-0 flex-1">
                              <span className="block truncate font-medium">{shortName(n)}</span>
                              <span className="text-muted-foreground block truncate text-[10px]">
                                {n.kind === "table" ? prefix(n) : KINDS[n.kind].one}
                              </span>
                            </span>
                          </button>
                        )
                      })}
                    </div>
                  </div>
                )}
              </div>
            </Card>
            {chosen && (
              <Details
                key={chosen.id}
                node={chosen}
                byId={byId}
                up={up}
                down={down}
                hidden={data.hidden}
                onChoose={choose}
              />
            )}
          </div>
          <div className="text-muted-foreground grid gap-1 text-xs">
            {inferred && (
              <p>
                A dashed arrow is a guess from a task&apos;s parameters and names. To make it certain, list the
                task&apos;s tables in its pipeline: <code className="font-mono">reads: [silver.accounts]</code> and{" "}
                <code className="font-mono">writes: [gold.balances]</code>.
              </p>
            )}
            {data.hidden > 0 && (
              <p>
                {data.hidden.toLocaleString()} more (types, guards, sets or apps of others) use the workspace&apos;s
                data and aren&apos;t shown to you.
              </p>
            )}
            {alone.length > 0 && !chosen && (
              <p>
                Joined to nothing:{" "}
                {alone.slice(0, 20).map((n, i) => (
                  <span key={n.id}>
                    {i > 0 && ", "}
                    <button type="button" className="hover:underline" onClick={() => choose(n.id)}>
                      {n.label}
                    </button>
                  </span>
                ))}
                {alone.length > 20 && ` and ${alone.length - 20} more`}.
              </p>
            )}
          </div>
        </div>
      )}
    </>
  )
}

const shortName = (n: LineageNode) => (n.kind === "table" ? n.label.split(".").at(-1)! : n.label)
const prefix = (n: LineageNode) =>
  [n.label.split(".").slice(0, -1).join("."), n.missing && "not in the catalog"].filter(Boolean).join(" · ")

function KindIcon({ kind }: { kind: Kind }) {
  const { icon: Icon, color } = KINDS[kind]
  return <Icon className="size-4 shrink-0" style={{ color }} />
}

/** What is known of the chosen node, what it is made from and what a change to it reaches */
function Details({
  node,
  byId,
  up,
  down,
  hidden,
  onChoose,
}: {
  node: LineageNode
  byId: Map<string, LineageNode>
  up: Set<string>
  down: Set<string>
  hidden: number
  onChoose: (id: string | null) => void
}) {
  const page = pageOf(node)
  const open = (
    <>
      <ExternalLink /> Open
    </>
  )
  return (
    <Card className="content-start">
      <CardHeader>
        <CardTitle className="flex items-start gap-2 text-sm">
          <KindIcon kind={node.kind} />
          <span className="min-w-0 flex-1 break-words">{node.label}</span>
          <Button
            size="icon"
            variant="ghost"
            className="-mt-1.5 size-7"
            aria-label="Close"
            onClick={() => onChoose(null)}
          >
            <X />
          </Button>
        </CardTitle>
      </CardHeader>
      <CardContent className="grid gap-4 text-sm">
        <div className="flex flex-wrap items-center gap-2">
          <Badge variant="outline">{KINDS[node.kind].one}</Badge>
          {node.kind === "table" && <LayerBadge layer={node.layer} short />}
          {node.missing && <Badge variant="outline">not in the catalog</Badge>}
          {node.rows != null && <span className="text-muted-foreground">{node.rows.toLocaleString()} rows</span>}
          {node.connection && <span className="text-muted-foreground">connection {node.connection}</span>}
          {node.kind === "pipeline" && (
            <span className="text-muted-foreground">{node.schedule ? `runs ${node.schedule}` : "no schedule"}</span>
          )}
          {node.enabled === false && <Badge variant="outline">off</Badge>}
        </div>
        {!!node.runs?.length && <p className="text-muted-foreground">Runs the pipelines {node.runs.join(", ")}.</p>}
        {!!node.columns?.length && (
          <details>
            <summary className="text-muted-foreground cursor-pointer">Reads {node.columns.length} columns</summary>
            <p className="mt-1 font-mono text-xs">{node.columns.join(", ")}</p>
          </details>
        )}
        {(page.to || page.href) && (
          <Button size="sm" variant="outline" className="justify-self-start" asChild>
            {page.to ? <Link to={page.to}>{open}</Link> : <a href={page.href}>{open}</a>}
          </Button>
        )}
        <Found title="A change reaches" none="Nothing uses it." ids={down} byId={byId} onChoose={onChoose} />
        {hidden > 0 && (
          <p className="text-muted-foreground text-xs">
            {hidden.toLocaleString()} things of others aren&apos;t shown to you, and may use it too.
          </p>
        )}
        <Found title="Made from" none="Nothing known." ids={up} byId={byId} onChoose={onChoose} />
      </CardContent>
    </Card>
  )
}

function Found({
  title,
  none,
  ids,
  byId,
  onChoose,
}: {
  title: string
  none: string
  ids: Set<string>
  byId: Map<string, LineageNode>
  onChoose: (id: string) => void
}) {
  const nodes = [...ids].map((id) => byId.get(id)!)
  return (
    <section className="grid gap-2">
      <h3 className="flex items-center gap-2 font-semibold">
        {title} <Badge variant="secondary">{nodes.length}</Badge>
      </h3>
      {!nodes.length && <p className="text-muted-foreground">{none}</p>}
      {(Object.keys(KINDS) as Kind[]).map((k) => {
        const some = nodes.filter((n) => n.kind === k)
        return (
          !!some.length && (
            <div key={k}>
              <p className="text-muted-foreground text-xs">{KINDS[k].many}</p>
              <ul>
                {some.map((n) => (
                  <li key={n.id}>
                    <button
                      type="button"
                      className="max-w-full truncate text-left hover:underline"
                      onClick={() => onChoose(n.id)}
                    >
                      {n.label}
                    </button>
                  </li>
                ))}
              </ul>
            </div>
          )
        )
      })}
    </section>
  )
}
