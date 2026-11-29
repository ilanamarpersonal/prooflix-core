import { useEffect, useMemo, useRef, useState } from "react"
import { useNavigate, useParams, useSearchParams } from "react-router"
import { AlertTriangle, BellPlus, CheckCheck, Pencil, PlugZap, RefreshCw, Search, Trash2 } from "lucide-react"

import { ErrorAlert } from "@prooflix/ui/app/error-alert"
import { PageHeader } from "@prooflix/ui/app/page-header"
import { Alert, AlertDescription, AlertTitle } from "@prooflix/ui/components/ui/alert"
import { Badge } from "@prooflix/ui/components/ui/badge"
import { Button } from "@prooflix/ui/components/ui/button"
import { Card, CardContent, CardHeader, CardTitle } from "@prooflix/ui/components/ui/card"
import { Input } from "@prooflix/ui/components/ui/input"
import { Skeleton } from "@prooflix/ui/components/ui/skeleton"
import { Table, TableBody, TableCell, TableHead, TableHeader, TableRow } from "@prooflix/ui/components/ui/table"
import { Tabs, TabsList, TabsTrigger } from "@prooflix/ui/components/ui/tabs"
import { Pager } from "@prooflix/ui/components/pager"
import { productHref } from "@prooflix/ui/lib/products"
import { useFillHeight } from "@prooflix/ui/lib/use-fill-height"
import { usePagination } from "@prooflix/ui/lib/use-pagination"

import { Meter, UsageChart } from "@/components/usage-chart"
import {
  api,
  useChannels,
  useLimits,
  useMonitoringAlerts,
  useMonitoringMutation,
  usePodHistory,
  useUsage,
} from "@/lib/api"
import { formatBytes, formatCpu, formatPercent, percent } from "@/lib/format"
import {
  RANGES,
  type Limit,
  type LimitIn,
  type MonitoringAlert,
  type PodUsage,
  type Range,
  type Resource,
  type Snapshot,
  type Usage,
} from "@/lib/types"
import { cn, formatDateTime } from "@/lib/utils"

const VIEWS = [
  { id: "overview", label: "Overview" },
  { id: "nodes", label: "Nodes" },
  { id: "pods", label: "Pods" },
  { id: "limits", label: "Limits" },
  { id: "alerts", label: "Alerts" },
] as const
type View = (typeof VIEWS)[number]["id"]

const rangeMinutes = (r: Range) => RANGES.find((x) => x.id === r)!.minutes

const selectClass =
  "border-input bg-background h-9 rounded-md border px-2 text-sm shadow-xs outline-none focus-visible:ring-[3px] focus-visible:ring-ring/50"

export function KubernetesPage() {
  const params = useParams()
  const navigate = useNavigate()
  const view: View = VIEWS.some((v) => v.id === params.view) ? (params.view as View) : "overview"
  const [search, setSearch] = useSearchParams()
  const range: Range = RANGES.some((r) => r.id === search.get("range")) ? (search.get("range") as Range) : "1h"
  const usage = useUsage(range)
  const available = usage.data?.ranges ?? ["1h"]
  const limits = useLimits()
  const poll = useMonitoringMutation(api.poll)
  const firing = (limits.data ?? []).reduce((n, l) => n + l.active.filter((a) => a.firing).length, 0)
  const alerts = useMonitoringAlerts()
  const fresh = newAlerts(alerts.data).length

  return (
    <div className="mx-auto max-w-7xl">
      <PageHeader
        title="Kubernetes"
        description="CPU and memory of the cluster's nodes and pods, read from the metrics API. Set limits to raise an alert when usage reaches them."
        actions={
          <>
            {view !== "limits" && view !== "alerts" && (
              <select
                aria-label="Time range"
                className={cn(selectClass, "w-40")}
                value={range}
                onChange={(e) => {
                  const next = new URLSearchParams(search)
                  if (e.target.value === "1h") next.delete("range")
                  else next.set("range", e.target.value)
                  setSearch(next, { replace: true })
                }}
              >
                {RANGES.map((r) => (
                  <option key={r.id} value={r.id} disabled={!available.includes(r.id)}>
                    {r.label}
                    {available.includes(r.id) ? "" : " (needs a database)"}
                  </option>
                ))}
              </select>
            )}
            <Button variant="outline" onClick={() => poll.mutate(undefined)} loading={poll.isPending}>
              <RefreshCw /> Refresh now
            </Button>
          </>
        }
      />
      <Tabs
        value={view}
        onValueChange={(v) => {
          const keep = search.get("range") ? `?range=${search.get("range")}` : ""
          navigate((v === "overview" ? "/kubernetes" : `/kubernetes/${v}`) + keep)
        }}
      >
        <TabsList className="mb-4 max-w-full overflow-x-auto">
          {VIEWS.map((v) => (
            <TabsTrigger key={v.id} value={v.id}>
              {v.label}
              {v.id === "limits" && firing > 0 && (
                <Badge variant="destructive" className="ml-1.5 px-1.5" title="Targets above a limit now">
                  {firing}
                </Badge>
              )}
              {v.id === "alerts" && fresh > 0 && (
                <Badge variant="destructive" className="ml-1.5 px-1.5" title="Alerts not dismissed yet">
                  {fresh}
                </Badge>
              )}
            </TabsTrigger>
          ))}
        </TabsList>
      </Tabs>
      {poll.error && <ErrorAlert title="Couldn't read the cluster" error={poll.error} />}
      {usage.error ? (
        <ErrorAlert title="Couldn't load usage" error={usage.error} />
      ) : !usage.data ? (
        <Skeleton className="h-64 w-full" />
      ) : view === "limits" ? (
        <LimitsView usage={usage.data} />
      ) : view === "alerts" ? (
        <AlertsView />
      ) : (
        <>
          <StatusNotice usage={usage.data} onRetry={() => poll.mutate(undefined)} retrying={poll.isPending} />
          {usage.data.snapshot &&
            (view === "nodes" ? (
              <NodesView usage={usage.data} snapshot={usage.data.snapshot} />
            ) : view === "pods" ? (
              <PodsView usage={usage.data} snapshot={usage.data.snapshot} />
            ) : (
              <Overview usage={usage.data} snapshot={usage.data.snapshot} />
            ))}
        </>
      )}
    </div>
  )
}

// ------------------------------------------------------------ status
function StatusNotice({ usage, onRetry, retrying }: { usage: Usage; onRetry: () => void; retrying: boolean }) {
  const s = usage.status
  const h = usage.history
  if (s.state === "ok")
    return (
      <div className="mb-4 space-y-2">
        <p className="text-muted-foreground text-xs">
          {s.source === "prometheus" ? `Prometheus at ${s.server}` : s.source}
          {s.context ? ` · context ${s.context}` : ""} · sampled {formatDateTime(s.last_success)}, every{" "}
          {usage.interval_seconds} s ·{" "}
          {s.source === "prometheus"
            ? "charts from Prometheus's history"
            : h.store === "memory"
              ? "the last hour kept in memory"
              : "kept 7 days in the database"}
        </p>
        {h.store === "memory" && s.source !== "prometheus" && (
          <p className="text-muted-foreground text-xs">
            Set <code>PROOFLIX_DATABASE_URL</code> in Settings → System to keep 7 days of history across restarts.
          </p>
        )}
        {h.error && (
          <Alert>
            <AlertTriangle />
            <AlertTitle>Samples can't be stored in the database</AlertTitle>
            <AlertDescription>{h.error}. The last hour is kept in memory meanwhile.</AlertDescription>
          </Alert>
        )}
      </div>
    )
  if (s.state === "starting")
    return <p className="text-muted-foreground mb-4 text-sm">Reading the cluster for the first time…</p>
  if (s.state === "not_configured")
    return (
      <Card className="mb-4">
        <CardContent className="flex flex-col items-start gap-3 py-6 sm:flex-row">
          <PlugZap className="text-muted-foreground size-8 shrink-0" />
          <div className="min-w-0 flex-1 space-y-2">
            <div className="font-medium">Kubernetes isn't configured</div>
            <p className="text-muted-foreground text-sm">{s.message}</p>
            <ul className="text-muted-foreground list-disc space-y-1 pl-5 text-sm">
              <li>
                In the cluster, the Helm chart gives Prooflix a read-only service account for nodes, pods and their
                metrics (<code>monitoring.enabled</code>).
              </li>
              <li>
                Outside it, the server uses <code>KUBECONFIG</code> or <code>~/.kube/config</code> (its current
                context).
              </li>
              <li>The cluster needs metrics-server for CPU and memory usage.</li>
              <li>
                Or read a Prometheus that has kube-state-metrics, cAdvisor and node-exporter: set{" "}
                <code>PROOFLIX_PROMETHEUS_URL</code> in Settings → System.
              </li>
            </ul>
            <Button variant="outline" size="sm" onClick={onRetry} loading={retrying}>
              <RefreshCw /> Check again
            </Button>
          </div>
        </CardContent>
      </Card>
    )
  return (
    <Alert variant="destructive" className="mb-4">
      <AlertTriangle />
      <AlertTitle>The last read of the cluster failed</AlertTitle>
      <AlertDescription>
        <p>{s.message}</p>
        {s.last_success && <p>Showing the data read {formatDateTime(s.last_success)}.</p>}
      </AlertDescription>
    </Alert>
  )
}

// ------------------------------------------------------------ overview
function Overview({ usage, snapshot }: { usage: Usage; snapshot: Snapshot }) {
  const c = snapshot.cluster
  const topNamespaces = [...snapshot.namespaces].sort((a, b) => b.memory - a.memory).slice(0, 8)
  return (
    <div className="space-y-4">
      <div className="grid gap-4 md:grid-cols-2">
        <ResourceCard
          title="Cluster CPU"
          resource="cpu"
          used={c.cpu}
          capacity={c.cpu_capacity}
          points={usage.series.cluster}
          minutes={rangeMinutes(usage.range)}
        />
        <ResourceCard
          title="Cluster memory"
          resource="memory"
          used={c.memory}
          capacity={c.memory_capacity}
          points={usage.series.cluster}
          minutes={rangeMinutes(usage.range)}
        />
      </div>
      <div className="grid gap-4 lg:grid-cols-2">
        <Card>
          <CardHeader>
            <CardTitle className="text-base">Nodes ({snapshot.nodes.length})</CardTitle>
          </CardHeader>
          <CardContent>
            <NodesTable snapshot={snapshot} />
          </CardContent>
        </Card>
        <Card>
          <CardHeader>
            <CardTitle className="text-base">Namespaces by memory</CardTitle>
          </CardHeader>
          <CardContent>
            <div className="overflow-x-auto">
              <Table>
                <TableHeader>
                  <TableRow>
                    <TableHead>Namespace</TableHead>
                    <TableHead className="text-right">Pods</TableHead>
                    <TableHead className="text-right">CPU</TableHead>
                    <TableHead className="text-right">Memory</TableHead>
                  </TableRow>
                </TableHeader>
                <TableBody>
                  {topNamespaces.map((n) => (
                    <TableRow key={n.name}>
                      <TableCell className="font-medium">{n.name}</TableCell>
                      <TableCell className="text-right tabular-nums">{n.pods}</TableCell>
                      <TableCell className="text-right tabular-nums">{formatCpu(n.cpu)}</TableCell>
                      <TableCell className="text-right tabular-nums">{formatBytes(n.memory)}</TableCell>
                    </TableRow>
                  ))}
                </TableBody>
              </Table>
            </div>
          </CardContent>
        </Card>
      </div>
    </div>
  )
}

function ResourceCard({
  title,
  resource,
  used,
  capacity,
  points,
  minutes,
}: {
  title: string
  resource: Resource
  used: number
  capacity: number | null
  points: Usage["series"]["cluster"]
  minutes: number
}) {
  const p = percent(used, capacity)
  const fmt = resource === "cpu" ? formatCpu : formatBytes
  return (
    <Card>
      <CardHeader className="pb-2">
        <CardTitle className="text-muted-foreground text-sm font-medium">{title}</CardTitle>
        <div className="flex flex-wrap items-baseline gap-x-3">
          <span className="text-3xl font-semibold tabular-nums">{formatPercent(p)}</span>
          <span className="text-muted-foreground text-sm">
            {fmt(used)} of {capacity ? fmt(capacity) : "unknown"} allocatable
          </span>
        </div>
      </CardHeader>
      <CardContent>
        <UsageChart points={points} resource={resource} capacity={capacity} minutes={minutes} />
      </CardContent>
    </Card>
  )
}

// ------------------------------------------------------------ nodes
function NodesTable({ snapshot }: { snapshot: Snapshot }) {
  return (
    <div className="overflow-x-auto">
      <Table>
        <TableHeader>
          <TableRow>
            <TableHead>Node</TableHead>
            <TableHead className="w-40">CPU</TableHead>
            <TableHead className="w-40">Memory</TableHead>
          </TableRow>
        </TableHeader>
        <TableBody>
          {snapshot.nodes.map((n) => (
            <TableRow key={n.name}>
              <TableCell className="font-medium">{n.name}</TableCell>
              <TableCell>
                <UsageCell resource="cpu" used={n.cpu} total={n.cpu_capacity} />
              </TableCell>
              <TableCell>
                <UsageCell resource="memory" used={n.memory} total={n.memory_capacity} />
              </TableCell>
            </TableRow>
          ))}
        </TableBody>
      </Table>
    </div>
  )
}

function UsageCell({ resource, used, total }: { resource: Resource; used: number; total: number | null }) {
  const p = percent(used, total)
  const fmt = resource === "cpu" ? formatCpu : formatBytes
  return (
    <div className="min-w-32 space-y-1">
      <div className="flex justify-between gap-2 text-xs tabular-nums">
        <span>{fmt(used)}</span>
        <span className="text-muted-foreground">{total ? formatPercent(p) : "no limit"}</span>
      </div>
      <Meter value={p} resource={resource} />
    </div>
  )
}

function NodesView({ usage, snapshot }: { usage: Usage; snapshot: Snapshot }) {
  return (
    <div className="grid grid-cols-[repeat(auto-fit,minmax(min(100%,36rem),1fr))] gap-4">
      {snapshot.nodes.map((n) => (
        <Card key={n.name}>
          <CardHeader className="pb-2">
            <CardTitle className="truncate text-base">{n.name}</CardTitle>
          </CardHeader>
          <CardContent className="grid gap-4 sm:grid-cols-2">
            {(["cpu", "memory"] as const).map((r) => (
              <div key={r} className="space-y-2">
                <div className="text-muted-foreground text-xs font-medium">{r === "cpu" ? "CPU" : "Memory"}</div>
                <UsageCell resource={r} used={n[r]} total={n[`${r}_capacity`]} />
                <UsageChart
                  points={usage.series.nodes[n.name] ?? []}
                  resource={r}
                  capacity={n[`${r}_capacity`]}
                  minutes={rangeMinutes(usage.range)}
                  height={80}
                />
              </div>
            ))}
          </CardContent>
        </Card>
      ))}
    </div>
  )
}

// ------------------------------------------------------------ pods

function PodsView({ usage, snapshot }: { usage: Usage; snapshot: Snapshot }) {
  const [params, setParams] = useSearchParams()
  const namespace = params.get("namespace") ?? ""
  const [query, setQuery] = useState("")
  const [sort, setSort] = useState<Resource>("memory")
  const [open, setOpen] = useState<string | null>(null)
  const pods = useMemo(
    () =>
      snapshot.pods
        .filter((p) => (!namespace || p.namespace === namespace) && p.name.includes(query.trim()))
        .sort((a, b) => b[sort] - a[sort]),
    [snapshot.pods, namespace, query, sort],
  )
  const pager = usePagination(pods, 10)
  const { setPage } = pager
  useEffect(() => setPage(1), [namespace, query, sort]) // a new filter or order starts at the first page
  const ns = snapshot.namespaces.find((n) => n.name === namespace)
  return (
    <div className="space-y-4">
      <div className="flex flex-wrap items-center gap-2">
        <select
          aria-label="Namespace"
          className={cn(selectClass, "w-56 max-w-full")}
          value={namespace}
          onChange={(e) => {
            const next = new URLSearchParams(params)
            if (e.target.value) next.set("namespace", e.target.value)
            else next.delete("namespace")
            setParams(next, { replace: true })
          }}
        >
          <option value="">All namespaces ({snapshot.pods.length} pods)</option>
          {snapshot.namespaces.map((n) => (
            <option key={n.name} value={n.name}>
              {n.name} ({n.pods})
            </option>
          ))}
        </select>
        <div className="relative w-64 max-w-full">
          <Search className="text-muted-foreground absolute top-2.5 left-2.5 size-4" />
          <Input
            aria-label="Search pods"
            placeholder="Search pods"
            className="pl-8"
            value={query}
            onChange={(e) => setQuery(e.target.value)}
          />
        </div>
        <select
          aria-label="Sort by"
          className={cn(selectClass, "w-44")}
          value={sort}
          onChange={(e) => setSort(e.target.value as Resource)}
        >
          <option value="memory">Most memory first</option>
          <option value="cpu">Most CPU first</option>
        </select>
      </div>
      {ns && (
        <div className="grid gap-4 md:grid-cols-2">
          {(["cpu", "memory"] as const).map((r) => (
            <Card key={r}>
              <CardHeader className="pb-2">
                <CardTitle className="text-muted-foreground text-sm font-medium">
                  {ns.name}: {r === "cpu" ? `${formatCpu(ns.cpu)} CPU` : `${formatBytes(ns.memory)} memory`} (
                  {formatPercent(percent(ns[r], ns[`${r}_capacity`]))} of the cluster)
                </CardTitle>
              </CardHeader>
              <CardContent>
                <UsageChart
                  points={usage.series.namespaces[ns.name] ?? []}
                  resource={r}
                  minutes={rangeMinutes(usage.range)}
                  height={80}
                />
              </CardContent>
            </Card>
          ))}
        </div>
      )}
      <FillCard>
        <div className="flex-1 overflow-x-auto">
          <Table>
            <TableHeader>
              <TableRow>
                <TableHead>Pod</TableHead>
                <TableHead className="hidden md:table-cell">Node</TableHead>
                <TableHead className="w-40">CPU (of its limit)</TableHead>
                <TableHead className="w-40">Memory (of its limit)</TableHead>
              </TableRow>
            </TableHeader>
            <TableBody>
              {pager.items.map((p) => {
                const key = `pod/${p.namespace}/${p.name}`
                return (
                  <PodRow
                    key={key}
                    pod={p}
                    open={open === key}
                    onToggle={() => setOpen(open === key ? null : key)}
                    minutes={rangeMinutes(usage.range)}
                    range={usage.range}
                  />
                )
              })}
              {pods.length === 0 && (
                <TableRow>
                  <TableCell colSpan={4} className="text-muted-foreground py-6 text-center text-sm">
                    No pods match.
                  </TableCell>
                </TableRow>
              )}
            </TableBody>
          </Table>
        </div>
        <Pager pagination={pager} label="pods" />
      </FillCard>
    </div>
  )
}

function PodRow({
  pod,
  open,
  onToggle,
  minutes,
  range,
}: {
  pod: PodUsage
  open: boolean
  onToggle: () => void
  minutes: number
  range: Range
}) {
  const history = usePodHistory(open ? `pod/${pod.namespace}/${pod.name}` : null, range)
  return (
    <>
      <TableRow className="cursor-pointer" onClick={onToggle} aria-expanded={open}>
        <TableCell className="max-w-80">
          <div className="truncate font-medium">{pod.name}</div>
          <div className="text-muted-foreground truncate text-xs">{pod.namespace}</div>
        </TableCell>
        <TableCell className="text-muted-foreground hidden text-xs md:table-cell">{pod.node ?? "—"}</TableCell>
        <TableCell>
          <UsageCell resource="cpu" used={pod.cpu} total={pod.cpu_limit} />
        </TableCell>
        <TableCell>
          <UsageCell resource="memory" used={pod.memory} total={pod.memory_limit} />
        </TableCell>
      </TableRow>
      {open && (
        <TableRow className="hover:bg-transparent">
          <TableCell colSpan={4}>
            {history.error ? (
              <ErrorAlert title="Couldn't load this pod's history" error={history.error} />
            ) : (
              <div className="grid gap-4 py-2 md:grid-cols-2">
                {(["cpu", "memory"] as const).map((r) => (
                  <div key={r}>
                    <div className="text-muted-foreground mb-1 text-xs font-medium">
                      {r === "cpu" ? "CPU" : "Memory"}
                      {pod[`${r}_limit`] ? " (of its limit)" : ""}
                    </div>
                    <UsageChart
                      points={history.data?.points ?? []}
                      resource={r}
                      capacity={pod[`${r}_limit`]}
                      minutes={minutes}
                      height={90}
                    />
                  </div>
                ))}
              </div>
            )}
          </TableCell>
        </TableRow>
      )}
    </>
  )
}

// ------------------------------------------------------------ limits
const EMPTY: LimitIn = {
  name: "",
  enabled: true,
  resource: "memory",
  scope: "node",
  target: "*",
  namespace: "*",
  kind: "percent",
  threshold: 85,
  severity: "warning",
  channels: [],
  sustained_minutes: 2,
  cooldown_seconds: 900,
}

function describeLimit(l: LimitIn): string {
  const what = `${l.resource === "cpu" ? "CPU" : "Memory"} of ${
    l.scope === "pod"
      ? `pod ${l.target === "*" ? "any" : l.target}${l.namespace !== "*" ? ` in ${l.namespace}` : ""}`
      : `${l.scope} ${l.target === "*" ? "any" : l.target}`
  }`
  const at =
    l.kind === "percent"
      ? `${l.threshold}%${l.scope === "pod" ? " of its limit" : l.scope === "namespace" ? " of the cluster" : ""}`
      : l.resource === "cpu"
        ? formatCpu(l.threshold)
        : formatBytes(l.threshold)
  return `${what} at or above ${at}`
}

function LimitsView({ usage }: { usage: Usage }) {
  const limits = useLimits()
  const channels = useChannels()
  const [params, setParams] = useSearchParams()
  const [editing, setEditing] = useState<Limit | "new" | null>(params.get("new") ? "new" : null)
  const save = useMonitoringMutation((l: LimitIn & { id?: string }) =>
    l.id ? api.updateLimit(l.id, l) : api.createLimit(l),
  )
  const remove = useMonitoringMutation(api.deleteLimit)
  const pager = usePagination(limits.data, 10)
  const close = () => {
    setEditing(null)
    save.reset()
    if (params.get("new")) setParams({}, { replace: true })
  }
  const channelName = (id: string) => channels.data?.find((c) => c.id === id)?.name ?? id
  return (
    <div className="space-y-4">
      <div className="flex flex-wrap items-center justify-between gap-2">
        <p className="text-muted-foreground max-w-3xl text-sm">
          A limit raises an alert once every sample (one each {usage.interval_seconds} s) has been at or above it for
          the minutes you choose, so a short spike doesn't, then not again for that node, namespace or pod until its
          cooldown is over. Alerts go by Email, Slack, Microsoft Teams or webhook to the channels set in{" "}
          <a className="underline-offset-4 hover:underline" href={productHref("settings", "/notifications")}>
            Settings & Management → Notifications
          </a>{" "}
          and appear in IngestIQ's Recent alerts too.
        </p>
        {editing === null && (
          <Button onClick={() => setEditing("new")}>
            <BellPlus /> Add limit
          </Button>
        )}
      </div>
      {editing !== null && (
        <LimitEditor
          key={editing === "new" ? "new" : editing.id}
          initial={editing === "new" ? EMPTY : editing}
          channels={channels.data ?? []}
          saving={save.isPending}
          error={save.error}
          onCancel={close}
          onSave={(l) => save.mutate({ ...l, id: editing === "new" ? undefined : editing.id }, { onSuccess: close })}
        />
      )}
      {limits.error && <ErrorAlert title="Couldn't load the limits" error={limits.error} />}
      {remove.error && <ErrorAlert title="Couldn't delete the limit" error={remove.error} />}
      {limits.data && limits.data.length === 0 && editing === null && (
        <Card>
          <CardContent className="text-muted-foreground py-8 text-center text-sm">
            No limits yet. Add one to be alerted when a node, namespace or pod uses too much CPU or memory.
          </CardContent>
        </Card>
      )}
      {limits.data && limits.data.length > 0 && (
        <FillCard>
          <div className="flex-1 overflow-x-auto">
            <Table>
              <TableHeader>
                <TableRow>
                  <TableHead>Limit</TableHead>
                  <TableHead>Now</TableHead>
                  <TableHead className="hidden lg:table-cell">Sends to</TableHead>
                  <TableHead className="w-0" />
                </TableRow>
              </TableHeader>
              <TableBody>
                {pager.items.map((l) => (
                  <TableRow key={l.id} className={cn(!l.enabled && "opacity-60")}>
                    <TableCell className="max-w-md whitespace-normal">
                      <div className="font-medium">
                        {l.name}{" "}
                        <span className={cn("text-xs font-normal", SEVERITY_STYLE[l.severity])}>{l.severity}</span>
                        {!l.enabled && <span className="text-muted-foreground text-xs font-normal"> · off</span>}
                      </div>
                      <div className="text-muted-foreground text-xs">
                        {describeLimit(l)} · {l.sustained_minutes ? `for ${l.sustained_minutes} min` : "at once"} ·
                        cooldown {Math.round(l.cooldown_seconds / 60)} min
                      </div>
                    </TableCell>
                    <TableCell className="text-xs whitespace-normal">
                      {l.active.length === 0 ? (
                        <span className="text-status-succeeded">Below the limit</span>
                      ) : (
                        <div className="space-y-0.5">
                          {l.active.slice(0, 4).map((a) => (
                            <div key={a.target} className={a.firing ? "text-status-failed" : "text-status-cancelled"}>
                              {a.target}:{" "}
                              {l.kind === "percent"
                                ? formatPercent(a.value)
                                : l.resource === "cpu"
                                  ? formatCpu(a.value)
                                  : formatBytes(a.value)}{" "}
                              {a.firing ? "· alerted" : "· counting"}
                            </div>
                          ))}
                          {l.active.length > 4 && (
                            <div className="text-muted-foreground">and {l.active.length - 4} more</div>
                          )}
                        </div>
                      )}
                    </TableCell>
                    <TableCell className="text-muted-foreground hidden text-xs whitespace-normal lg:table-cell">
                      {l.channels.length ? l.channels.map(channelName).join(", ") : "Every channel"}
                    </TableCell>
                    <TableCell>
                      <div className="flex gap-1">
                        <Button size="icon" variant="ghost" aria-label={`Edit ${l.name}`} onClick={() => setEditing(l)}>
                          <Pencil />
                        </Button>
                        <Button
                          size="icon"
                          variant="ghost"
                          aria-label={`Delete ${l.name}`}
                          loading={remove.isPending && remove.variables === l.id}
                          onClick={() => {
                            if (confirm(`Delete the limit ${l.name}?`)) remove.mutate(l.id)
                          }}
                        >
                          <Trash2 />
                        </Button>
                      </div>
                    </TableCell>
                  </TableRow>
                ))}
              </TableBody>
            </Table>
          </div>
          <Pager pagination={pager} label="limits" />
        </FillCard>
      )}
    </div>
  )
}

const SEVERITY_STYLE: Record<string, string> = {
  info: "text-status-running",
  warning: "text-status-cancelled",
  critical: "text-status-failed",
}

/** Absolute values are typed in a unit and saved in cores or bytes. */
const UNITS: Record<Resource, { id: string; label: string; size: number }[]> = {
  cpu: [
    { id: "m", label: "millicores", size: 0.001 },
    { id: "cores", label: "cores", size: 1 },
  ],
  memory: [
    { id: "MiB", label: "MiB", size: 2 ** 20 },
    { id: "GiB", label: "GiB", size: 2 ** 30 },
  ],
}

function initialUnit(l: LimitIn): string {
  if (l.kind === "percent") return l.resource === "cpu" ? "m" : "MiB"
  if (l.resource === "cpu") return l.threshold < 1 ? "m" : "cores"
  return l.threshold < 2 ** 30 ? "MiB" : "GiB"
}

function LimitEditor({
  initial,
  channels,
  saving,
  error,
  onSave,
  onCancel,
}: {
  initial: LimitIn
  channels: { id: string; name: string; kind: string }[]
  saving: boolean
  error: unknown
  onSave: (l: LimitIn) => void
  onCancel: () => void
}) {
  const [form, setForm] = useState<LimitIn>(initial)
  const [unit, setUnit] = useState(initialUnit(initial))
  const size = UNITS[form.resource].find((u) => u.id === unit)?.size ?? 1
  const [amount, setAmount] = useState(() =>
    String(initial.kind === "percent" ? initial.threshold : +(initial.threshold / size).toPrecision(6)),
  )
  const set = (patch: Partial<LimitIn>) => setForm((f) => ({ ...f, ...patch }))
  const suggestedName = `${{ node: "Node", namespace: "Namespace", pod: "Pod" }[form.scope]} ${
    form.resource === "cpu" ? "CPU" : "memory"
  } high`
  const threshold = form.kind === "percent" ? Number(amount) : Number(amount) * size
  const submit = (e: React.FormEvent) => {
    e.preventDefault()
    onSave({ ...form, threshold })
  }
  return (
    <Card>
      <CardHeader>
        <CardTitle className="text-base">{initial.name ? `Edit ${initial.name}` : "New limit"}</CardTitle>
      </CardHeader>
      <CardContent>
        <form onSubmit={submit} className="space-y-4">
          <Field label="Name">
            <Input
              required
              maxLength={100}
              value={form.name}
              placeholder={`${suggestedName} (Tab to use)`}
              onChange={(e) => set({ name: e.target.value })}
              onKeyDown={(e) => {
                // Tab in an empty name takes the suggestion, like an autocomplete; Tab again moves on
                if (e.key === "Tab" && !e.shiftKey && !form.name) {
                  e.preventDefault()
                  set({ name: suggestedName })
                }
              }}
            />
          </Field>
          <div className="flex flex-wrap gap-4">
            <Field label="Resource">
              <select
                className={cn(selectClass, "w-32")}
                value={form.resource}
                onChange={(e) => {
                  const resource = e.target.value as Resource
                  set({ resource })
                  setUnit(UNITS[resource][0].id)
                }}
              >
                <option value="memory">Memory</option>
                <option value="cpu">CPU</option>
              </select>
            </Field>
            <Field label="On">
              <select
                className={cn(selectClass, "w-36")}
                value={form.scope}
                onChange={(e) => set({ scope: e.target.value as LimitIn["scope"] })}
              >
                <option value="node">Nodes</option>
                <option value="namespace">Namespaces</option>
                <option value="pod">Pods</option>
              </select>
            </Field>
            {form.scope === "pod" && (
              <Field label="Namespace">
                <Input
                  className="w-44"
                  value={form.namespace}
                  onChange={(e) => set({ namespace: e.target.value })}
                  placeholder="* for any"
                />
              </Field>
            )}
            <Field label={form.scope === "pod" ? "Pod" : form.scope === "node" ? "Node" : "Namespace"}>
              <Input
                className="w-56"
                value={form.target}
                onChange={(e) => set({ target: e.target.value })}
                placeholder="* for any, web-* for a prefix"
              />
            </Field>
          </div>
          <div className="flex flex-wrap items-end gap-4">
            <Field label="Limit">
              <div className="flex gap-2">
                <select
                  aria-label="Kind of limit"
                  className={cn(selectClass, "w-40")}
                  value={form.kind}
                  onChange={(e) => set({ kind: e.target.value as LimitIn["kind"] })}
                >
                  <option value="percent">Percentage</option>
                  <option value="absolute">Absolute value</option>
                </select>
                <Input
                  aria-label="Limit value"
                  required
                  type="number"
                  min="0"
                  step="any"
                  className="w-28"
                  value={amount}
                  onChange={(e) => setAmount(e.target.value)}
                />
                {form.kind === "percent" ? (
                  <span className="self-center text-sm">%</span>
                ) : (
                  <select
                    aria-label="Unit"
                    className={cn(selectClass, "w-32")}
                    value={unit}
                    onChange={(e) => setUnit(e.target.value)}
                  >
                    {UNITS[form.resource].map((u) => (
                      <option key={u.id} value={u.id}>
                        {u.label}
                      </option>
                    ))}
                  </select>
                )}
              </div>
            </Field>
            <Field label="Severity">
              <select
                className={cn(selectClass, "w-32")}
                value={form.severity}
                onChange={(e) => set({ severity: e.target.value as LimitIn["severity"] })}
              >
                <option value="info">Info</option>
                <option value="warning">Warning</option>
                <option value="critical">Critical</option>
              </select>
            </Field>
            <Field label="For (minutes)">
              <Input
                type="number"
                min="0"
                max="60"
                className="w-24"
                value={form.sustained_minutes}
                onChange={(e) => set({ sustained_minutes: Number(e.target.value) })}
              />
            </Field>
            <Field label="Cooldown (minutes)">
              <Input
                type="number"
                min="0"
                max="1440"
                className="w-24"
                value={Math.round(form.cooldown_seconds / 60)}
                onChange={(e) => set({ cooldown_seconds: Number(e.target.value) * 60 })}
              />
            </Field>
          </div>
          {form.kind === "percent" && (
            <p className="text-muted-foreground text-xs">
              {form.scope === "node"
                ? "A percentage of the node's allocatable capacity."
                : form.scope === "namespace"
                  ? "A percentage of the whole cluster's allocatable capacity."
                  : "A percentage of the pod's limits (the sum of its containers'). Pods without a limit are skipped: use an absolute value for them."}
            </p>
          )}
          <Field label="Send to">
            {channels.length === 0 ? (
              <p className="text-muted-foreground text-sm">
                No channels yet: alerts are only recorded.{" "}
                <a className="underline-offset-4 hover:underline" href={productHref("settings", "/notifications")}>
                  Add an Email or Slack channel in Settings & Management → Notifications
                </a>
                .
              </p>
            ) : (
              <div className="flex flex-wrap items-center gap-3">
                <select
                  className={cn(selectClass, "w-72 max-w-full")}
                  value={form.channels.length === 0 ? "" : form.channels.length === 1 ? form.channels[0] : KEEP}
                  onChange={(e) => {
                    if (e.target.value !== KEEP) set({ channels: e.target.value ? [e.target.value] : [] })
                  }}
                >
                  <option value="">Every channel</option>
                  {channels.map((c) => (
                    <option key={c.id} value={c.id}>
                      {c.name}
                    </option>
                  ))}
                  {form.channels.length > 1 && (
                    // a limit saved with several channels keeps them until another choice is made
                    <option value={KEEP}>
                      {form.channels.map((id) => channels.find((c) => c.id === id)?.name ?? id).join(", ")}
                    </option>
                  )}
                </select>
                <a
                  className="text-muted-foreground text-xs underline-offset-4 hover:underline"
                  href={productHref("settings", "/notifications")}
                >
                  Manage channels
                </a>
              </div>
            )}
          </Field>
          <label className="flex items-center gap-2 text-sm">
            <input
              type="checkbox"
              className="accent-primary size-4"
              checked={form.enabled}
              onChange={(e) => set({ enabled: e.target.checked })}
            />
            On
          </label>
          {!!error && <ErrorAlert title="Couldn't save the limit" error={error} />}
          <div className="flex gap-2">
            <Button type="submit" loading={saving}>
              Save
            </Button>
            <Button type="button" variant="ghost" onClick={onCancel}>
              Cancel
            </Button>
          </div>
        </form>
      </CardContent>
    </Card>
  )
}

function Field({ label, children }: { label: string; children: React.ReactNode }) {
  return (
    <label className="flex flex-col gap-1.5">
      <span className="text-sm font-medium">{label}</span>
      {children}
    </label>
  )
}

// ------------------------------------------------------------ alerts
/** The alerts still to look at: not dismissed, and not the old "resolved" entries (no longer recorded). */
const newAlerts = (all: MonitoringAlert[] | undefined) =>
  (all ?? []).filter((e) => !e.dismissed && e.state !== "resolved")

function AlertsView() {
  const alerts = useMonitoringAlerts()
  const dismiss = useMonitoringMutation(api.dismissAlerts)
  const [showDismissed, setShowDismissed] = useState(false)
  const fresh = newAlerts(alerts.data)
  const dismissed = (alerts.data ?? []).filter((e) => e.dismissed && e.state !== "resolved")
  const rows = showDismissed ? [...fresh, ...dismissed] : fresh
  const pager = usePagination(rows, 10)
  const { setPage } = pager
  useEffect(() => setPage(1), [showDismissed]) // showing or hiding dismissed ones starts at the first page
  if (alerts.error) return <ErrorAlert title="Couldn't load the alerts" error={alerts.error} />
  if (!alerts.data) return <Skeleton className="h-40 w-full" />
  return (
    <div className="space-y-3">
      <div className="flex flex-wrap items-center gap-2">
        <span className="text-muted-foreground flex-1 text-sm">
          {fresh.length ? `${fresh.length} alert${fresh.length === 1 ? "" : "s"} to look at` : "No new alerts"}
        </span>
        {dismissed.length > 0 && (
          <label className="flex items-center gap-2 text-sm">
            <input
              type="checkbox"
              className="accent-primary size-4"
              checked={showDismissed}
              onChange={(e) => setShowDismissed(e.target.checked)}
            />
            Show dismissed ({dismissed.length})
          </label>
        )}
        {fresh.length > 1 && (
          <Button
            variant="outline"
            size="sm"
            loading={dismiss.isPending && dismiss.variables === null}
            disabled={dismiss.isPending}
            onClick={() => dismiss.mutate(null)}
          >
            <CheckCheck /> Dismiss all
          </Button>
        )}
      </div>
      {dismiss.error && <ErrorAlert title="Couldn't dismiss" error={dismiss.error} />}
      {rows.length === 0 ? (
        <Card>
          <CardContent className="text-muted-foreground py-8 text-center text-sm">
            {alerts.data.length
              ? "Nothing new: every alert has been dismissed."
              : "No alerts from limits yet. They are kept with IngestIQ's Recent alerts (the last 200 of every kind)."}
          </CardContent>
        </Card>
      ) : (
        <FillCard>
          <div className="flex-1 overflow-x-auto">
            <Table>
              <TableHeader>
                <TableRow>
                  <TableHead>When</TableHead>
                  <TableHead>Limit</TableHead>
                  <TableHead>What</TableHead>
                  <TableHead className="hidden md:table-cell">Delivered</TableHead>
                  <TableHead className="w-28" />
                </TableRow>
              </TableHeader>
              <TableBody>
                {pager.items.map((e) => (
                  <TableRow key={e.id} className={cn(e.dismissed && "opacity-60")}>
                    <TableCell className="text-xs whitespace-nowrap">{formatDateTime(e.at)}</TableCell>
                    <TableCell className="text-sm">
                      <div className="font-medium">{e.rule}</div>
                      <div className={cn("text-xs", SEVERITY_STYLE[e.severity])}>
                        {e.severity}
                        {e.suppressed > 0 && ` · +${e.suppressed} during cooldown`}
                      </div>
                    </TableCell>
                    <TableCell className="max-w-96 text-xs whitespace-normal">{e.line}</TableCell>
                    <TableCell className="hidden text-xs whitespace-normal md:table-cell">
                      {e.note && <div className="text-muted-foreground">{e.note}</div>}
                      <div className="flex flex-wrap gap-1">
                        {Object.entries(e.deliveries).map(([cid, d]) => (
                          <Badge
                            key={cid}
                            variant="outline"
                            title={d.error ?? d.status}
                            className={cn(
                              "font-normal",
                              d.status === "failed" && "text-destructive",
                              d.status === "sent" && "text-status-succeeded",
                            )}
                          >
                            {d.channel} · {d.status}
                          </Badge>
                        ))}
                      </div>
                    </TableCell>
                    <TableCell className="text-right text-xs">
                      {e.dismissed ? (
                        <span className="text-muted-foreground" title={formatDateTime(e.dismissed.at)}>
                          Dismissed{e.dismissed.by ? ` by ${e.dismissed.by}` : ""}
                        </span>
                      ) : (
                        <Button
                          variant="ghost"
                          size="icon"
                          aria-label={`Dismiss the ${e.rule} alert of ${formatDateTime(e.at)}`}
                          title="Dismiss"
                          loading={dismiss.isPending && dismiss.variables?.[0] === e.id}
                          disabled={dismiss.isPending}
                          onClick={() => dismiss.mutate([e.id])}
                        >
                          <Trash2 />
                        </Button>
                      )}
                    </TableCell>
                  </TableRow>
                ))}
              </TableBody>
            </Table>
          </div>
          <Pager pagination={pager} label="alerts" />
        </FillCard>
      )}
    </div>
  )
}

const KEEP = "__several__" // the option for a limit saved with several channels

/** A card holding a table that reaches down to the bottom of the window (on wider screens), its pager at the
 * card's foot; the table scrolls sideways inside it when it's wider than the card. */
function FillCard({ children }: { children: React.ReactNode }) {
  const ref = useRef<HTMLDivElement>(null)
  const height = useFillHeight(ref)
  return (
    <Card ref={ref} style={{ minHeight: height }}>
      <CardContent className="flex flex-1 flex-col">{children}</CardContent>
    </Card>
  )
}
