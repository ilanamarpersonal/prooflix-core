import { useEffect, useState } from "react"
import { useQuery } from "@tanstack/react-query"
import { Zap } from "lucide-react"

import { ErrorAlert } from "@prooflix/ui/app/error-alert"
import { Button } from "@prooflix/ui/components/ui/button"
import { Card, CardContent, CardHeader, CardTitle } from "@prooflix/ui/components/ui/card"
import { Skeleton } from "@prooflix/ui/components/ui/skeleton"
import { show } from "@/components/ontology-ui"
import { api } from "@/lib/api"
import type { Automation } from "@/lib/types"

/** Whether a guard's action can be run on the objects in its set now: those of its set are what it acts on */
export const runsOnCurrent = (a: Automation) =>
  !!a.automation.action && ["enters_set", "changes"].includes(a.automation.trigger.kind)

/** Confirms running a guard's action on the objects in its set now: how many, what is done to them, as whom. */
export function RunCurrentDialog({
  guard,
  onClose,
  onStarted,
}: {
  guard: Automation
  onClose: () => void
  onStarted: () => void
}) {
  const plan = useQuery({
    queryKey: ["ontology", "automations", guard.id, "current"],
    queryFn: () => api.guardCurrent(guard.id),
    gcTime: 0, // counted again each time it opens
    refetchOnWindowFocus: false,
    retry: false,
  })
  const [starting, setStarting] = useState(false)
  const [error, setError] = useState<unknown>(null)
  useEffect(() => {
    const onKey = (e: KeyboardEvent) => e.key === "Escape" && onClose()
    window.addEventListener("keydown", onKey)
    return () => window.removeEventListener("keydown", onKey)
  }, [onClose])
  const p = plan.data
  const count = p ? Math.min(p.todo, p.limit) : 0
  const values = Object.entries(p?.values ?? {})
  const objects = (n: number) => `${n.toLocaleString()} ${n === 1 ? "object" : "objects"}`
  const start = async () => {
    if (!p) return
    setStarting(true)
    setError(null)
    try {
      await api.runGuardOnCurrent(guard.id, p.todo)
      onStarted()
    } catch (e) {
      setError(e)
      setStarting(false)
      void plan.refetch() // there may be more or fewer now
    }
  }
  return (
    <div className="fixed inset-0 z-[60] flex items-center justify-center bg-black/40 p-4" onClick={onClose}>
      <Card
        role="dialog"
        aria-modal
        aria-label="Run on current objects"
        className="max-h-full w-full max-w-md overflow-auto"
        onClick={(e) => e.stopPropagation()}
      >
        <CardHeader>
          <CardTitle className="flex items-center gap-2">
            <Zap className="size-4 text-violet-500" /> Run on current objects
          </CardTitle>
          <p className="text-muted-foreground text-sm">
            Runs the guard's action now on the objects that are in its set already.
          </p>
        </CardHeader>
        <CardContent className="grid gap-4 text-sm">
          {plan.error ? (
            <ErrorAlert title="It can't run on them" error={plan.error} />
          ) : !p ? (
            <Skeleton className="h-20" />
          ) : p.todo === 0 ? (
            <p>
              {p.members === 0
                ? "No objects are in the set now."
                : `Nothing to do: ${p.members === 1 ? "the object" : `all ${objects(p.members)}`} in the set already ${p.members === 1 ? "has" : "have"} these values.`}
            </p>
          ) : (
            <div className="grid gap-2">
              <p>
                <strong>{p.label}</strong> on <strong>{objects(count)}</strong> of {p.type}
                {values.length > 0 && `: ${values.map(([k, v]) => `${k} → ${show(v)}`).join(", ")}`}
              </p>
              <p className="text-muted-foreground text-xs break-words">
                {p.keys.slice(0, 5).join(", ")}
                {count > 5 && ` and ${(count - 5).toLocaleString()} more`}
              </p>
              {p.members > p.todo && (
                <p className="text-muted-foreground text-xs">
                  {objects(p.members - p.todo)} in the set already {p.members - p.todo === 1 ? "has" : "have"} these
                  values and {p.members - p.todo === 1 ? "is" : "are"} left alone.
                </p>
              )}
              {p.todo > p.limit && (
                <p className="text-xs text-amber-700 dark:text-amber-300">
                  {p.todo.toLocaleString()} objects are to be done, at most {p.limit} at a time
                  {p.kind === "edit" || p.kind === "delete" ? ": run it again for the next ones." : "."}
                </p>
              )}
              <p className="text-muted-foreground text-xs">
                {guard.owner ? `Runs as ${guard.owner}. ` : ""}Each object shows in Activity. No notification is sent.
              </p>
            </div>
          )}
          {!!error && <ErrorAlert title="It didn't start" error={error} />}
          <div className="flex justify-end gap-2">
            <Button variant="outline" onClick={onClose}>
              {p?.todo === 0 || plan.error ? "Close" : "Cancel"}
            </Button>
            {!plan.error && p?.todo !== 0 && (
              <Button
                variant={p?.kind === "delete" ? "destructive" : "default"}
                disabled={!p || plan.isFetching}
                loading={starting}
                onClick={start}
              >
                <Zap /> {p ? `Run on ${objects(count)}` : "Run"}
              </Button>
            )}
          </div>
        </CardContent>
      </Card>
    </div>
  )
}
