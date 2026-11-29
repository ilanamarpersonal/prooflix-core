import { formatPercent, formatUsage } from "@/lib/format"
import type { Point, Resource } from "@/lib/types"
import { cn } from "@/lib/utils"

const COLOR: Record<Resource, string> = { cpu: "text-chart-cpu", memory: "text-chart-memory" }
const BAR: Record<Resource, string> = { cpu: "bg-chart-cpu", memory: "bg-chart-memory" }

/**
 * Recent usage of one resource (up to the history the server keeps) as an area chart. With a capacity (a node's allocatable, a pod's limit)
 * it is drawn as a percentage of it, from 0 to 100% (or higher when usage goes above); without one, from
 * 0 to a little above the highest value.
 */
export function UsageChart({
  points,
  resource,
  capacity,
  minutes,
  height = 120,
  compact = false,
  className,
}: {
  points: Point[]
  resource: Resource
  capacity?: number | null
  /** the range shown, for the time axis */
  minutes: number
  height?: number
  /** a sparkline: no axis labels */
  compact?: boolean
  className?: string
}) {
  const values = points.map((p) => (capacity ? (p[resource] / capacity) * 100 : p[resource]))
  const top = capacity ? Math.max(100, ...values) : Math.max(...values, 0) * 1.2 || 1
  const now = Date.now()
  // the time axis covers what has been collected (at least 5 minutes), up to the history kept
  const oldest = points.length ? now - new Date(points[0].at).getTime() : 0
  const span = Math.min(minutes * 60_000, Math.max(5 * 60_000, oldest))
  const x = (at: string) => Math.max(0, Math.min(100, 100 - ((now - new Date(at).getTime()) / span) * 100))
  const y = (v: number) => 40 - (v / top) * 40
  const line = points.map((p, i) => `${i ? "L" : "M"}${x(p.at).toFixed(2)},${y(values[i]).toFixed(2)}`).join(" ")
  const last = values.at(-1)
  const label = (v: number) => (capacity ? formatPercent(v) : formatUsage(resource, v))
  return (
    <div className={cn("relative", className)} style={{ height }}>
      {points.length < 2 ? (
        <div className="text-muted-foreground flex h-full items-center justify-center rounded-md border border-dashed text-xs">
          {points.length ? "Collecting points: the chart starts after the next poll" : "No points yet"}
        </div>
      ) : (
        <svg
          viewBox="0 0 100 40"
          preserveAspectRatio="none"
          className={cn("h-full w-full overflow-visible", COLOR[resource])}
          role="img"
          aria-label={`${resource === "cpu" ? "CPU" : "Memory"} over the last ${minutes} minutes, now ${
            last === undefined ? "unknown" : label(last)
          }`}
        >
          {!compact &&
            [0.25, 0.5, 0.75].map((f) => (
              <line
                key={f}
                x1="0"
                x2="100"
                y1={40 * f}
                y2={40 * f}
                className="stroke-border"
                strokeWidth="1"
                vectorEffect="non-scaling-stroke"
              />
            ))}
          {capacity && top > 100 && (
            <line
              x1="0"
              x2="100"
              y1={y(100)}
              y2={y(100)}
              className="stroke-status-failed"
              strokeDasharray="4 3"
              strokeWidth="1"
              vectorEffect="non-scaling-stroke"
            />
          )}
          <path
            d={`${line} L${x(points.at(-1)!.at).toFixed(2)},40 L${x(points[0].at).toFixed(2)},40 Z`}
            fill="currentColor"
            fillOpacity="0.15"
          />
          <path d={line} fill="none" stroke="currentColor" strokeWidth="1.75" vectorEffect="non-scaling-stroke" />
        </svg>
      )}
      {!compact && points.length >= 2 && (
        <>
          <span className="text-muted-foreground bg-card/80 absolute top-0 left-1 rounded px-1 text-[10px]">
            {label(top)}
          </span>
          <div className="text-muted-foreground mt-1 flex justify-between text-[10px]">
            <span>{ago(span)}</span>
            <span>now</span>
          </div>
        </>
      )}
    </div>
  )
}

function ago(ms: number): string {
  const minutes = Math.round(ms / 60_000)
  if (minutes < 120) return `${minutes} min ago`
  if (minutes < 2880) return `${Math.round(minutes / 60)} h ago`
  return `${Math.round(minutes / 1440)} days ago`
}

/** A horizontal bar for a percentage, amber from 75% and red from 90%. */
export function Meter({ value, resource }: { value: number | null; resource: Resource }) {
  if (value === null) return <div className="bg-muted h-1.5 w-full rounded-full" title="No capacity or limit" />
  return (
    <div className="bg-muted h-1.5 w-full overflow-hidden rounded-full" aria-hidden>
      <div
        className={cn(
          "h-full rounded-full",
          value >= 90 ? "bg-status-failed" : value >= 75 ? "bg-status-cancelled" : BAR[resource],
        )}
        style={{ width: `${Math.min(100, value)}%` }}
      />
    </div>
  )
}
