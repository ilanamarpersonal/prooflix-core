import { useEffect, useRef, useState } from "react"
import { Loader2 } from "lucide-react"

import { Badge } from "@prooflix/ui/components/ui/badge"
import { isDue } from "@/lib/api"
import type { Automation, AutomationRun } from "@/lib/types"
import { formatDateTime } from "@/lib/utils"

const STATE: Record<AutomationRun["state"], { label: string; className: string }> = {
  running: { label: "checking", className: "border-violet-500/40 text-violet-700 dark:text-violet-300" },
  baseline: { label: "started", className: "text-muted-foreground" },
  done: { label: "ok", className: "border-emerald-500/40 text-emerald-700 dark:text-emerald-300" },
  partial: { label: "some failed", className: "border-amber-500/40 text-amber-700 dark:text-amber-300" },
  failed: { label: "failed", className: "border-red-500/40 text-red-700 dark:text-red-300" },
  reset: { label: "before a change", className: "text-muted-foreground" },
  interrupted: { label: "interrupted", className: "border-amber-500/40 text-amber-700 dark:text-amber-300" },
}

/** How a check stands; ``working``: one is under way */
export function StateBadge({ run, working = false }: { run: AutomationRun | null; working?: boolean }) {
  if (!run && !working) return <Badge variant="outline">not checked yet</Badge>
  const s = STATE[working ? "running" : run!.state]
  return (
    <Badge variant="outline" className={s.className}>
      {s.label === "checking" && <Loader2 className="animate-spin" aria-hidden />}
      {s.label}
    </Badge>
  )
}

/**
 * What a guard is doing, second by second. ``working``: a check is due or runs, or one was just found (most take
 * under a second: they show as working for a moment, or nothing would be seen); ``fresh``: it finished just now.
 */
export function useGuardLive(guard: Automation | undefined) {
  const [now, setNow] = useState(() => Date.now())
  const ticking = !!guard?.enabled
  useEffect(() => {
    if (!ticking) return
    const t = window.setInterval(() => setNow(Date.now()), 1000)
    return () => window.clearInterval(t)
  }, [ticking])
  const [phase, setPhase] = useState<"found" | "fresh" | null>(null)
  const check = guard?.last ? `${guard.id}/${guard.last.id}` : guard ? `${guard.id}/` : ""
  const seen = useRef("")
  useEffect(() => {
    const before = seen.current
    seen.current = check
    if (!before || before === check || before.split("/")[0] !== check.split("/")[0]) return
    setPhase("found")
    const timers = [window.setTimeout(() => setPhase("fresh"), 1000), window.setTimeout(() => setPhase(null), 4000)]
    return () => timers.forEach((t) => window.clearTimeout(t))
  }, [check])
  const working = !!guard && (guard.running || isDue(guard, now) || phase === "found")
  return { now, working, fresh: !working && phase === "fresh" }
}

/** When the next check is, counting down when it is near */
export function NextCheck({ guard, now, working }: { guard: Automation; now: number; working: boolean }) {
  if (!guard.enabled || !guard.next) return <>—</>
  if (working) return <>now</>
  const s = Math.ceil((new Date(guard.next).getTime() - now) / 1000)
  const left = s <= 0 ? "" : s < 60 ? `in ${s} s` : s < 3600 ? `in ${Math.ceil(s / 60)} min` : ""
  return (
    <>
      {formatDateTime(guard.next)}
      {left && <span className="text-xs tabular-nums"> · {left}</span>}
    </>
  )
}
