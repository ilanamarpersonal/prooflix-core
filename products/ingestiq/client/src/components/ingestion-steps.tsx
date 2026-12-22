import {
  ArrowRight,
  Check,
  CircleAlert,
  Cloud,
  Database,
  FileUp,
  FolderInput,
  GitCompareArrows,
  Infinity as InfinityIcon,
  Pause,
  RadioTower,
  Timer,
  type LucideIcon,
} from "lucide-react"

import type { MethodStats } from "@/lib/types"
import { cn } from "@/lib/utils"

export type IngestionMethod = "database" | "folder" | "cloud" | "cdc" | "kafka" | "upload"
export const INGESTION_METHODS: IngestionMethod[] = ["database", "folder", "cloud", "cdc", "kafka", "upload"]

/** Each method's colour: its icon tile, its chart (light and dark) and a flow step's rail. */
type Tone = { tile: string; line: string; edge: string }
const TONES: Record<IngestionMethod, Tone> = {
  database: {
    tile: "bg-sky-500/12 text-sky-700 dark:text-sky-300",
    line: "text-sky-500",
    edge: "bg-sky-500",
  },
  folder: {
    tile: "bg-amber-500/15 text-amber-700 dark:text-amber-300",
    line: "text-amber-500",
    edge: "bg-amber-500",
  },
  cloud: {
    tile: "bg-cyan-500/12 text-cyan-700 dark:text-cyan-300",
    line: "text-cyan-500",
    edge: "bg-cyan-500",
  },
  cdc: {
    tile: "bg-violet-500/12 text-violet-700 dark:text-violet-300",
    line: "text-violet-500",
    edge: "bg-violet-500",
  },
  kafka: {
    tile: "bg-orange-500/12 text-orange-700 dark:text-orange-300",
    line: "text-orange-500",
    edge: "bg-orange-500",
  },
  upload: {
    tile: "bg-emerald-500/12 text-emerald-700 dark:text-emerald-300",
    line: "text-emerald-500",
    edge: "bg-emerald-500",
  },
}

const METHODS: {
  id: IngestionMethod
  title: string
  icon: LucideIcon
  description: string
  /** what it reads, as chips on a card not set up yet */
  accepts: string[]
  /** when to choose it, on a card not set up yet */
  hint: string
  /** the button of a card not set up yet */
  setUp: string
  /** what one of its pipelines is called */
  noun: [string, string]
}[] = [
  {
    id: "database",
    title: "Direct from a database",
    icon: Database,
    description: "Copy tables of Oracle, SQL Server, MySQL or PostgreSQL over JDBC, only the new rows on each run.",
    accepts: ["Oracle", "SQL Server", "MySQL", "PostgreSQL"],
    hint: "For tables with a date or id that tells the new rows.",
    setUp: "Connect",
    noun: ["job", "jobs"],
  },
  {
    id: "folder",
    title: "Shared folder",
    icon: FolderInput,
    description: "Files dropped in a shared folder, one sub-folder per table, read by a pipeline such as Bronze.",
    accepts: ["Avro", "Parquet", "CSV", "JSON"],
    hint: "For files landing on a mounted share or a big disk.",
    setUp: "Choose the folder",
    noun: ["pipeline", "pipelines"],
  },
  {
    id: "cloud",
    title: "Cloud storage",
    icon: Cloud,
    description: "New files in Amazon S3, Azure Blob / ADLS or Google Cloud Storage, one folder per table.",
    accepts: ["S3", "Azure", "GCS", "CSV", "JSON", "Parquet", "Avro"],
    hint: "For files landing in a bucket or a container.",
    setUp: "Connect",
    noun: ["job", "jobs"],
  },
  {
    id: "cdc",
    title: "Database CDC",
    icon: GitCompareArrows,
    description: "Every insert, update and delete from the change log of MySQL, PostgreSQL or SQL Server, by key.",
    accepts: ["MySQL", "PostgreSQL", "SQL Server"],
    hint: "For tables that change in place, deletes included.",
    setUp: "Connect",
    noun: ["job", "jobs"],
  },
  {
    id: "kafka",
    title: "Kafka stream",
    icon: RadioTower,
    description: "The messages of Kafka topics, appended to bronze; each run reads only the messages not read yet.",
    accepts: ["JSON", "Text"],
    hint: "For events published to topics.",
    setUp: "Connect",
    noun: ["job", "jobs"],
  },
  {
    id: "upload",
    title: "File upload",
    icon: FileUp,
    description: "Files from your computer into a bronze table, no connection needed.",
    accepts: ["CSV", "TSV", "JSON", "Parquet", "Avro"],
    hint: "For a one-off file or a quick test.",
    setUp: "Upload files",
    noun: ["table", "tables"],
  },
]

/** "now", "12 min ago", "3 h ago", "2 days ago" */
/** When a run was: the time today ("2:59:44 PM"), else with the day ("Dec 4, 2:59:44 PM"). */
function at(iso: string) {
  const d = new Date(iso)
  const time = d.toLocaleTimeString([], { hour: "numeric", minute: "2-digit", second: "2-digit" })
  if (d.toDateString() === new Date().toDateString()) return time
  return `${d.toLocaleDateString([], { month: "short", day: "numeric" })}, ${time}`
}

/** How long until a time: "in 40 s", "in 12 min", "in 3 h", "in 2 days". */
function until(iso: string) {
  const s = Math.max(0, Math.round((new Date(iso).getTime() - Date.now()) / 1000))
  if (s < 1) return "now"
  if (s < 60) return `in ${s} s`
  const min = Math.round(s / 60)
  if (min < 60) return `in ${min} min`
  const h = Math.round(min / 60)
  return h < 48 ? `in ${h} h` : `in ${Math.round(h / 24)} days`
}

function ago(iso: string) {
  const min = Math.round((Date.now() - new Date(iso).getTime()) / 60_000)
  if (min < 1) return "now"
  if (min < 60) return `${min} min ago`
  const h = Math.round(min / 60)
  return h < 48 ? `${h} h ago` : `${Math.round(h / 24)} days ago`
}

const compact = new Intl.NumberFormat(undefined, { notation: "compact", maximumFractionDigits: 1 })
const plural = (n: number, [one, many]: [string, string]) => `${n} ${n === 1 ? one : many}`

type State = { label: string; tone: "live" | "failed" | "ok" | "paused" | "idle" | "none"; detail: string }

/** What a card's badge says: live, failed, paused, OK, ready or not set up. */
function stateOf(s: MethodStats | undefined, going: number): State {
  if (going > 0 || (s?.running ?? 0) > 0) {
    const n = Math.max(going, s?.running ?? 0)
    return s?.continuous
      ? { label: "Live", tone: "live", detail: `${n} running continuously` }
      : { label: "Running", tone: "live", detail: `${n} running now` }
  }
  if (!s) return { label: "", tone: "idle", detail: "" }
  if (!s.pipelines) return { label: "Not set up", tone: "none", detail: "Nothing ingests with it yet" }
  if (s.last_run?.status === "FAILED")
    return { label: "Failed", tone: "failed", detail: `The last run failed ${ago(s.last_run.at)}` }
  if (!s.scheduled && !s.continuous && s.paused)
    return { label: "Paused", tone: "paused", detail: "Every schedule is switched off" }
  if (s.last_run?.status === "SUCCEEDED") return { label: "OK", tone: "ok", detail: `Last run ${ago(s.last_run.at)}` }
  return { label: "Ready", tone: "idle", detail: "Not run yet" }
}

const BADGE: Record<State["tone"], string> = {
  live: "bg-status-running/12 text-status-running",
  failed: "bg-status-failed/12 text-status-failed",
  ok: "bg-status-succeeded/12 text-status-succeeded",
  paused: "bg-muted text-muted-foreground",
  idle: "bg-muted text-muted-foreground",
  none: "bg-muted text-muted-foreground",
}

function StateBadge({ state, small }: { state: State; small?: boolean }) {
  if (!state.label) return null
  const Icon = { live: null, failed: CircleAlert, ok: Check, paused: Pause, idle: null, none: null }[state.tone]
  return (
    <span
      title={state.detail}
      className={cn(
        "inline-flex shrink-0 items-center gap-1 rounded-full font-medium whitespace-nowrap",
        small ? "px-1.5 py-0 text-[11px]" : "px-2 py-0.5 text-xs",
        BADGE[state.tone],
      )}
    >
      {state.tone === "live" && (
        <span className="relative flex size-1.5">
          <span className="absolute inset-0 animate-ping rounded-full bg-current opacity-60" />
          <span className="relative size-1.5 rounded-full bg-current" />
        </span>
      )}
      {Icon && <Icon className="size-3" />}
      {state.label}
    </span>
  )
}

/** The schedule line of a card's footer. */
function scheduleOf(s: MethodStats, noun: [string, string]) {
  if (s.continuous) return { icon: InfinityIcon, text: `${plural(s.continuous, noun)} continuous` }
  const parts = [s.scheduled && `${s.scheduled} scheduled`, s.paused && `${s.paused} paused`].filter(Boolean)
  if (parts.length) return { icon: s.scheduled ? Timer : Pause, text: parts.join(" · ") }
  return { icon: Timer, text: "Runs when started" }
}

/** The last 24 hours as a line: rows written per hour (runs when no rows were counted); failed hours as red dots. */
function HourLine({ s, tone }: { s: MethodStats; tone: Tone }) {
  const byRows = s.hours.some((h) => h.rows > 0)
  const value = (h: MethodStats["hours"][number]) => (byRows ? h.rows : h.runs)
  const top = Math.max(1, ...s.hours.map(value))
  const last = s.hours.length - 1
  const x = (i: number) => (100 * i) / last
  const y = (v: number) => 22 - (20 * v) / top
  const points = s.hours.map((h, i) => `${x(i)},${y(value(h))}`).join(" ")
  return (
    <div
      className="relative min-h-7 flex-1"
      role="img"
      aria-label={`Last 24 hours: ${s.runs_24h} runs, ${s.failed_24h} failed, ${s.rows_24h} rows`}
      title={`Last 24 hours: ${plural(s.runs_24h, ["run", "runs"])}${s.failed_24h ? `, ${s.failed_24h} failed` : ""}${
        s.rows_24h ? `, ${s.rows_24h.toLocaleString()} rows` : ""
      }`}
    >
      <svg
        viewBox="0 0 100 24"
        preserveAspectRatio="none"
        className={cn("absolute inset-0 size-full overflow-visible", tone.line)}
      >
        <polyline
          points={points}
          fill="none"
          stroke="currentColor"
          strokeWidth="1.5"
          strokeLinejoin="round"
          vectorEffect="non-scaling-stroke"
        />
      </svg>
      {s.hours.map((h, i) =>
        h.failed ? (
          <span
            key={i}
            className="bg-status-failed ring-card absolute size-1.5 -translate-x-1/2 -translate-y-1/2 rounded-full ring-1"
            style={{ left: `${x(i)}%`, top: `${(100 * y(value(h))) / 24}%` }}
          />
        ) : null,
      )}
    </div>
  )
}

/**
 * The ways data reaches bronze, as wide cards (the Ingestion menu): each method's state, its figures of the last
 * 24 hours and what to do next. Choosing one opens its own screen. ``stats``: GET /api/ingestion/methods;
 * ``running``: how many of a method's ingestions are going; ``action``: Start or Stop its ingestions.
 */
export function MethodPicker({
  onChange,
  running,
  stats,
  action,
  usedBy,
}: {
  onChange: (method: IngestionMethod) => void
  running?: Partial<Record<IngestionMethod, number>>
  stats?: MethodStats[]
  action?: (method: IngestionMethod, labelled: boolean) => React.ReactNode
  /** flows with an ingest step of the method */
  usedBy?: Partial<Record<IngestionMethod, number>>
}) {
  const byMethod = new Map(stats?.map((s) => [s.method, s]))
  return (
    <div role="list" aria-label="Ingestion methods" className="grid flex-1 gap-3 md:grid-cols-2 xl:grid-cols-3">
      {METHODS.map((m) => {
        const s = byMethod.get(m.id)
        const going = running?.[m.id] ?? 0
        return (
          <MethodCard
            key={m.id}
            m={m}
            s={s}
            state={stateOf(s, going)}
            going={going}
            onChange={onChange}
            action={action}
            flows={usedBy?.[m.id] ?? 0}
          />
        )
      })}
    </div>
  )
}

/** The method screen's title: its icon in its colour and its name. */
export function MethodTitle({ method, going = 0 }: { method: IngestionMethod; going?: number }) {
  const m = METHODS.find((x) => x.id === method)!
  return (
    <span className="flex items-center gap-3">
      <MethodIcon m={m} going={going} size="lg" />
      {m.title}
    </span>
  )
}

/** The method's name, icon and colour, for something that ingests with it (a flow's Ingest step). */
export function methodLook(method: IngestionMethod): { title: string; icon: LucideIcon } & Tone {
  const m = METHODS.find((x) => x.id === method)!
  return { title: m.title, icon: m.icon, ...TONES[method] }
}

/** What the method does, under its screen's title. */
export const methodDescription = (method: IngestionMethod) => METHODS.find((x) => x.id === method)!.description

/** The method's state badge (Live, Failed, Paused, OK, Ready, Not set up). */
export function MethodState({ stats, going = 0 }: { stats?: MethodStats; going?: number }) {
  return <StateBadge state={stateOf(stats, going)} />
}

type CardProps = {
  m: (typeof METHODS)[number]
  s: MethodStats | undefined
  state: State
  going: number
  onChange: (method: IngestionMethod) => void
  action?: (method: IngestionMethod, labelled: boolean) => React.ReactNode
  /** flows that ingest with it (the Flows tab) */
  flows: number
}

/** The method's icon in its colour; a turning ring while its ingestions run. */
function MethodIcon({ m, going, size }: { m: CardProps["m"]; going: number; size: "sm" | "lg" }) {
  const Icon = m.icon
  const tone = TONES[m.id]
  return (
    <span
      className={cn(
        "relative flex shrink-0 items-center justify-center rounded-lg transition-colors",
        size === "lg" ? "size-9" : "size-8",
        tone.tile,
        going > 0 && "rounded-full",
      )}
    >
      <Icon className={cn("size-4.5", size === "sm" && "size-4", going > 0 && "animate-pulse")} />
      {going > 0 && (
        <span
          aria-hidden
          className="border-status-running/25 border-t-status-running absolute -inset-1 animate-spin rounded-full border-2"
        />
      )}
    </span>
  )
}

/** A large card (nothing chosen yet): state, figures, the last 24 hours and the next step. */
function MethodCard({ m, s, state, going, onChange, action, flows }: CardProps) {
  const tone = TONES[m.id]
  const unused = state.tone === "none"
  const schedule = s && !unused ? scheduleOf(s, m.noun) : null
  return (
    <div
      className={cn(
        "bg-card group/card relative flex flex-col rounded-xl border shadow-xs transition-all",
        "hover:-translate-y-0.5 hover:shadow-md",
        unused && "border-dashed",
      )}
      role="listitem"
    >
      <button
        type="button"
        onClick={() => onChange(m.id)}
        aria-label={`${m.title}: open its settings`}
        className="focus-visible:ring-ring/50 flex flex-1 flex-col gap-3 rounded-xl p-5 pb-2 text-left outline-none focus-visible:ring-[3px]"
      >
        <span className="flex items-start gap-3">
          <MethodIcon m={m} going={going} size="lg" />
          <span className="grid min-w-0 flex-1 gap-1">
            <span className="flex items-start gap-2">
              <span className="flex-1 text-sm leading-snug font-medium">{m.title}</span>
              <StateBadge state={state} />
            </span>
            <span className="text-muted-foreground text-xs leading-snug">{m.description}</span>
          </span>
        </span>

        {unused ? (
          <span className="grid gap-2 border-t pt-3">
            <span className="flex flex-wrap gap-1">
              {m.accepts.map((a) => (
                <span key={a} className="text-muted-foreground rounded-full border px-2 py-0.5 text-xs">
                  {a}
                </span>
              ))}
            </span>
            <span className="text-muted-foreground text-xs">{m.hint}</span>
          </span>
        ) : s ? (
          <>
            <span className="grid grid-cols-[repeat(4,auto)] justify-between gap-3 border-t pt-3">
              <Figure label={m.noun[1][0].toUpperCase() + m.noun[1].slice(1)} value={String(s.pipelines)} />
              <Figure
                label="Rows, 24 h"
                value={s.rows_24h ? compact.format(s.rows_24h) : "—"}
                title={`${s.rows_24h.toLocaleString()} rows in ${plural(s.runs_24h, ["run", "runs"])}`}
              />
              <Figure
                label="Last run"
                value={s.last_run ? at(s.last_run.at) : "—"}
                sub={s.last_run ? ago(s.last_run.at) : undefined}
                tone={s.last_run?.status === "FAILED" ? "text-status-failed" : undefined}
                title={
                  s.last_run
                    ? `${s.last_run.status.toLowerCase()} ${new Date(s.last_run.at).toLocaleString()}`
                    : "Not run yet"
                }
              />
              <Figure
                label="Next run"
                value={s.next_run ? at(s.next_run) : s.continuous ? "Continuous" : "—"}
                sub={s.next_run ? until(s.next_run) : undefined}
                title={
                  s.next_run
                    ? `The next scheduled start: ${new Date(s.next_run).toLocaleString()}`
                    : s.continuous
                      ? "Runs all the time"
                      : "Nothing is scheduled"
                }
              />
            </span>
            <HourLine s={s} tone={tone} />
          </>
        ) : (
          <span className="bg-muted h-[4.5rem] animate-pulse rounded-md" />
        )}
      </button>

      <div className="text-muted-foreground flex min-h-12 items-center gap-2 px-5 pb-4 text-xs">
        {unused ? (
          <>
            <span className="flex-1">
              {s?.connections ? plural(s.connections, ["connection", "connections"]) + " ready" : state.detail}
              {flows > 0 && <> · used by {plural(flows, ["flow", "flows"])}</>}
            </span>
            <button
              type="button"
              onClick={() => onChange(m.id)}
              className="text-foreground hover:bg-accent inline-flex items-center gap-1 rounded-md border px-2.5 py-1 text-xs font-medium"
            >
              {s?.connections && m.setUp === "Connect" ? "New job" : m.setUp} <ArrowRight className="size-3.5" />
            </button>
          </>
        ) : (
          <>
            {schedule && <schedule.icon className="size-3.5 shrink-0" />}
            <span className="flex-1 truncate">
              {schedule?.text}
              {s?.failed_24h ? <span className="text-status-failed"> · {s.failed_24h} failed in 24 h</span> : null}
              {flows > 0 && <> · used by {plural(flows, ["flow", "flows"])}</>}
            </span>
            {action?.(m.id, true)}
            <button
              type="button"
              onClick={() => onChange(m.id)}
              className="text-foreground hover:bg-accent inline-flex h-7 items-center gap-1 rounded-md border px-2.5 text-xs font-medium"
            >
              Settings <ArrowRight className="size-3.5" />
            </button>
          </>
        )}
      </div>
    </div>
  )
}

function Figure({
  label,
  value,
  sub,
  title,
  tone,
}: {
  label: string
  value: string
  /** a line under the value ("3 h ago") */
  sub?: string
  title?: string
  tone?: string
}) {
  return (
    <span className="grid min-w-0 gap-0.5" title={title}>
      <span className="text-muted-foreground truncate text-[11px]">{label}</span>
      <span className={cn("truncate text-sm font-semibold tabular-nums", tone)}>{value}</span>
      {sub && <span className="text-muted-foreground truncate text-[11px]">{sub}</span>}
    </span>
  )
}

/** A numbered step of a guide: its number (a tick when done), title, what to do, and its content. */
export function Step({
  n,
  title,
  description,
  done,
  last,
  children,
}: {
  n: number
  title: string
  description?: React.ReactNode
  done?: boolean
  last?: boolean
  children?: React.ReactNode
}) {
  return (
    <section aria-label={`Step ${n}: ${title}`} className="grid grid-cols-[2rem_minmax(0,1fr)] gap-x-3">
      <div className="flex flex-col items-center">
        <span
          className={cn(
            "flex size-8 shrink-0 items-center justify-center rounded-full border text-sm font-semibold",
            done ? "bg-primary border-primary text-primary-foreground" : "bg-background text-foreground",
          )}
          aria-label={done ? "done" : undefined}
        >
          {done ? <Check className="size-4" /> : n}
        </span>
        {!last && <span className={cn("my-1 w-0.5 flex-1 rounded-full", done ? "bg-primary/50" : "bg-border")} />}
      </div>
      <div className={cn("grid min-w-0 content-start gap-3", !last && "pb-6")}>
        <div className="grid gap-0.5 pt-1">
          <h2 className="text-base font-semibold">{title}</h2>
          {description && <p className="text-muted-foreground text-sm">{description}</p>}
        </div>
        {children}
      </div>
    </section>
  )
}
