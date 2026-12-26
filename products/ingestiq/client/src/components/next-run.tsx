import { useEffect, useState } from "react"

import { timeAt, timeUntil } from "@/lib/schedule"

/** When a schedule starts next, counting down. `onDue` is called once the time has come: to ask for the one after. */
export function NextRun({ at, onDue }: { at: string; onDue: () => void }) {
  const [now, setNow] = useState(() => Date.now())
  useEffect(() => {
    const t = setInterval(() => setNow(Date.now()), 1000)
    return () => clearInterval(t)
  }, [])
  const due = new Date(at).getTime() <= now
  // asked again every few seconds while the server still answers with this time
  const asked = due ? Math.floor((now - new Date(at).getTime()) / 3000) : -1
  useEffect(() => {
    if (asked >= 0) onDue()
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [asked])
  return (
    <span title={new Date(at).toLocaleString()}>
      {timeAt(at)}
      <span className="text-muted-foreground block tabular-nums">{due ? "starting…" : timeUntil(at)}</span>
    </span>
  )
}
