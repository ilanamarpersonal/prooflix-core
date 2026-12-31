import { Card, CardContent, CardHeader, CardTitle } from "@prooflix/ui/components/ui/card"
import type { Run, RunCompute } from "@/lib/types"

const STATES: Record<RunCompute["state"], string> = {
  none: "Not needed yet",
  waiting: "Waiting for compute",
  starting: "Starting",
  running: "Running",
  ended: "Ended",
}

/** Where a distributed run executes: its worker, its Spark executors and how far its running stages are. */
export function RunComputeCard({ run, active }: { run: Run; active: boolean }) {
  const c = run.compute
  if (!c) return null
  const progress = active && c.tasks_total > 0 ? Math.round((100 * c.tasks_done) / c.tasks_total) : null
  const rows: [string, string][] = [
    ["Profile", c.profile],
    ["Worker", active ? STATES[c.state] : c.worker ? "Ended" : "None was needed"],
  ]
  if (c.max_executors > 0)
    rows.push(["Executors", active ? `${c.executors} in use, up to ${c.max_executors}` : `Up to ${c.max_executors}`])
  return (
    <Card className="gap-3">
      <CardHeader>
        <CardTitle className="text-sm">Compute</CardTitle>
      </CardHeader>
      <CardContent className="grid gap-3 text-sm">
        <dl className="grid gap-1.5">
          {rows.map(([label, value]) => (
            <div key={label} className="flex justify-between gap-4">
              <dt className="text-muted-foreground">{label}</dt>
              <dd className="text-right">{value}</dd>
            </div>
          ))}
        </dl>
        {active && c.message && <p className="text-muted-foreground text-xs break-words">{c.message}</p>}
        {progress !== null && (
          <div className="grid gap-1">
            <div
              role="progressbar"
              aria-label="Spark stages running now"
              aria-valuenow={progress}
              aria-valuemin={0}
              aria-valuemax={100}
              className="bg-muted h-1.5 overflow-hidden rounded-full"
            >
              <div className="bg-primary h-full rounded-full transition-[width]" style={{ width: `${progress}%` }} />
            </div>
            <p className="text-muted-foreground text-xs">
              {c.tasks_done.toLocaleString()} of {c.tasks_total.toLocaleString()} Spark tasks in the stages running now
            </p>
          </div>
        )}
      </CardContent>
    </Card>
  )
}
