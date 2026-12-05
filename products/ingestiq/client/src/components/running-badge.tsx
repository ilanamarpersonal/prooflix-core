import { useEffect, useRef, useState } from "react"
import { Link } from "react-router"
import { Loader2 } from "lucide-react"

import { Badge } from "@prooflix/ui/components/ui/badge"
import { TERMINAL_STATUSES, type Run } from "@/lib/types"
import { cn, formatDateTime } from "@/lib/utils"

export const isRunActive = (r: Run) => !TERMINAL_STATUSES.includes(r.status)

/**
 * The run that has just finished, for 1.5 s after the runs list first shows it ended (in the last few seconds).
 * A scheduled job's runs can be shorter than the list's refresh, so "running" alone would rarely show.
 */
export function useJustRan(latest: Run | undefined): Run | null {
  const [shown, setShown] = useState<Run | null>(null)
  const seen = useRef<string | null>(null)
  useEffect(() => {
    if (!latest || isRunActive(latest) || !latest.ended_at) return
    const first = seen.current === null
    if (seen.current === latest.id) return
    seen.current = latest.id
    // not on the first load (that run may be old), and only a run that ended moments ago
    if (first || Date.now() - new Date(latest.ended_at).getTime() > 4000) return
    setShown(latest)
    const timer = setTimeout(() => setShown(null), 1500)
    return () => clearTimeout(timer)
  }, [latest])
  return shown
}

/** Runs still going, grouped by pipeline id (newest first, as the runs list is). */
export function activeRunsByPipeline(runs: Run[] | undefined): Map<string, Run[]> {
  const out = new Map<string, Run[]>()
  for (const r of runs ?? []) {
    if (!isRunActive(r)) continue
    const list = out.get(r.pipeline) ?? []
    list.push(r)
    out.set(r.pipeline, list)
  }
  return out
}

/** "running" with a spinner, linking to the newest active run; nothing when none are going. */
export function RunningBadge({ runs, className }: { runs: Run[] | undefined; className?: string }) {
  if (!runs?.length) return null
  const newest = runs[0]
  const label = runs.length > 1 ? `${runs.length} running` : newest.status === "PENDING" ? "starting" : "running"
  return (
    <Badge
      variant="outline"
      className={cn("text-status-running border-status-running/40 bg-status-running/10 gap-1", className)}
      asChild
    >
      <Link
        to={`/runs/${newest.id}`}
        title={`Run ${newest.id}, started ${formatDateTime(newest.started_at ?? newest.created_at)}${
          newest.depth > 0 ? " (as a sub-pipeline)" : ""
        }`}
      >
        <Loader2 className="animate-spin" />
        {label}
      </Link>
    </Badge>
  )
}
