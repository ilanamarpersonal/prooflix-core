export type Range = "1h" | "6h" | "24h" | "7d"

export const RANGES: { id: Range; label: string; minutes: number }[] = [
  { id: "1h", label: "Last hour", minutes: 60 },
  { id: "6h", label: "Last 6 hours", minutes: 360 },
  { id: "24h", label: "Last 24 hours", minutes: 1440 },
  { id: "7d", label: "Last 7 days", minutes: 10080 },
]

/** Where samples are kept: the object model's database (7 days) or memory (an hour). */
export interface HistoryStatus {
  store: "postgresql" | "sqlite" | "memory"
  keep_seconds: number
  error: string | null
}

/** The monitor's state: "starting" before the first sample, "not_configured" without a source. */
export interface MonitorStatus {
  state: "starting" | "ok" | "not_configured" | "error"
  message: string | null
  /** "prometheus", "metrics-server (in-cluster)" or "metrics-server (kubeconfig)" */
  source: string | null
  context: string | null
  server: string | null
  last_poll: string | null
  last_success: string | null
  interval_seconds: number
  history: HistoryStatus
  /** the chart ranges there is history for */
  ranges: Range[]
}

/** CPU in cores, memory in bytes; a capacity or limit is null when there is none. */
export interface NodeUsage {
  name: string
  cpu: number
  memory: number
  cpu_capacity: number | null
  memory_capacity: number | null
}

export interface NamespaceUsage extends NodeUsage {
  pods: number
}

export interface PodUsage {
  namespace: string
  name: string
  node: string | null
  cpu: number
  memory: number
  cpu_limit: number | null
  memory_limit: number | null
}

export interface Snapshot {
  at: string
  cluster: Omit<NodeUsage, "name">
  nodes: NodeUsage[]
  namespaces: NamespaceUsage[]
  pods: PodUsage[]
}

export interface Point {
  at: string
  cpu: number
  memory: number
}

export interface Usage {
  status: Omit<MonitorStatus, "interval_seconds" | "history" | "ranges">
  interval_seconds: number
  history: HistoryStatus
  ranges: Range[]
  range: Range
  snapshot: Snapshot | null
  series: { cluster: Point[]; nodes: Record<string, Point[]>; namespaces: Record<string, Point[]> }
}

export type Resource = "cpu" | "memory"
export type Scope = "node" | "namespace" | "pod"

export interface LimitIn {
  name: string
  enabled: boolean
  resource: Resource
  scope: Scope
  /** a name or a pattern with * */
  target: string
  /** pods only */
  namespace: string
  kind: "percent" | "absolute"
  /** a percentage, or cores (CPU) or bytes (memory) */
  threshold: number
  severity: "info" | "warning" | "critical"
  /** [] = every channel (Settings & Management → Notifications) */
  channels: string[]
  /** above the limit for this long before an alert (0: the first sample) */
  sustained_minutes: number
  cooldown_seconds: number
}

export interface Limit extends LimitIn {
  id: string
  /** targets above the limit now: firing (alerted) or still counting polls */
  active: { target: string; value: number; since: string; firing: boolean }[]
}

export interface Channel {
  id: string
  name: string
  kind: string
}

export interface MonitoringAlert {
  id: string
  at: string
  rule: string
  severity: string
  state: "firing" | "resolved" // resolved: from before resolutions stopped being recorded
  line: string
  suppressed: number
  note?: string
  dismissed?: { by: string | null; at: string }
  fields: Record<string, string>
  deliveries: Record<
    string,
    { channel: string; kind: string; status: "sending" | "sent" | "failed"; error?: string | null }
  >
}
