import { Search } from "lucide-react"
import { useEffect, useState } from "react"
import { Link } from "react-router"

import { ErrorAlert } from "@prooflix/ui/app/error-alert"
import { Pager } from "@prooflix/ui/components/pager"
import { Badge } from "@prooflix/ui/components/ui/badge"
import { Button } from "@prooflix/ui/components/ui/button"
import { Card, CardContent } from "@prooflix/ui/components/ui/card"
import { Input } from "@prooflix/ui/components/ui/input"
import { Skeleton } from "@prooflix/ui/components/ui/skeleton"
import type { Pagination } from "@prooflix/ui/lib/use-pagination"
import { show } from "@/components/ontology-ui"
import { selectClass } from "@/components/set-filters"
import { useGuardActivity } from "@/lib/api"
import type { GuardActivityRow } from "@/lib/types"
import { useFitToWindow } from "@/lib/use-fit-to-window"
import { cn, formatDateTime } from "@/lib/utils"

const KIND: Record<GuardActivityRow["kind"], { label: string; className: string }> = {
  action: { label: "Action", className: "bg-violet-500/15 text-violet-700 dark:text-violet-300" },
  entered: { label: "Entered", className: "bg-sky-500/15 text-sky-700 dark:text-sky-300" },
  left: { label: "Left", className: "bg-amber-500/15 text-amber-700 dark:text-amber-300" },
  changed: { label: "Changed", className: "bg-indigo-500/15 text-indigo-700 dark:text-indigo-300" },
  threshold: { label: "Threshold", className: "bg-rose-500/15 text-rose-700 dark:text-rose-300" },
  digest: { label: "Digest", className: "bg-emerald-500/15 text-emerald-700 dark:text-emerald-300" },
}

/** The start of a day picked in a date field (the viewer's own day), ``days`` later, as a UTC time. */
function dayStart(value: string, days = 0): string | undefined {
  const [y, m, d] = value.split("-").map(Number)
  return value ? new Date(y, m - 1, d + days).toISOString() : undefined
}

const NONE = { guard: "", kind: "", state: "", type: "", from: "", to: "", deleted: false }
type Picked = typeof NONE

/** Something is filtered (showing deleted guards only adds to the list) */
const filters = (p: Picked) => Object.values({ ...p, deleted: false }).some(Boolean)

/**
 * What guards did, newest first: each object an action ran on (or failed on), each object that entered, left or changed in a guard
 * that only notifies, each line crossed, and each digest sent. ``guard``: one guard's; without it, every guard's the user sees.
 */
export function GuardActivity({ guard }: { guard?: number }) {
  // what the fields say, and what the list shows: Search applies the one to the other
  const [picked, setPicked] = useState(NONE)
  const [applied, setApplied] = useState(NONE)
  const [page, setPage] = useState(1)
  const [size, setSize] = useState(25)
  const list = useGuardActivity(
    {
      guard: guard ?? (applied.guard ? Number(applied.guard) : undefined),
      kind: applied.kind,
      state: applied.state,
      type: applied.type,
      since: dayStart(applied.from),
      until: dayStart(applied.to, 1),
      deleted: guard === undefined && !applied.deleted ? false : undefined,
    },
    page,
    size,
  )
  const rows = list.data?.activity ?? []
  const total = list.data?.total ?? 0
  const pageCount = Math.max(1, Math.ceil(total / size))
  useEffect(() => {
    if (page > pageCount) setPage(pageCount)
  }, [page, pageCount])
  const pagination: Pagination<GuardActivityRow> = {
    items: rows,
    page,
    pageSize: size,
    pageCount,
    total,
    from: rows.length ? (page - 1) * size + 1 : 0,
    to: (page - 1) * size + rows.length,
    setPage: (p) => setPage(Math.min(Math.max(1, p), pageCount)),
    setPageSize: (n) => {
      setSize(n)
      setPage(1)
    },
  }
  const pick = (change: Partial<Picked>) => setPicked((was) => ({ ...was, ...change }))
  const changed = JSON.stringify(picked) !== JSON.stringify(applied)
  // Search spins until the answer is here, and for at least a moment (a quick one would show nothing); the list's own
  // polling and turning pages don't spin it
  const [searching, setSearching] = useState(false)
  const [moment, setMoment] = useState(false)
  const search = (next: Picked) => {
    setSearching(true)
    setMoment(true)
    setPicked(next)
    setApplied(next)
    setPage(1)
    if (JSON.stringify(next) === JSON.stringify(applied)) void list.refetch()
  }
  useEffect(() => {
    if (!moment) return
    const timer = setTimeout(() => setMoment(false), 600)
    return () => clearTimeout(timer)
  }, [moment])
  useEffect(() => {
    if (searching && !moment && !list.isFetching) setSearching(false)
  }, [searching, moment, list.isFetching])
  const guards = list.data?.guards ?? []
  const anyDeleted = guard === undefined && guards.some((g) => g.deleted)
  const filtered = filters(applied)
  const fit = useFitToWindow<HTMLDivElement>()
  return (
    <div className="grid min-w-0 grid-cols-[minmax(0,1fr)] gap-3">
      <form
        className="flex flex-wrap items-center gap-2 text-sm"
        onSubmit={(e) => {
          e.preventDefault()
          if (!searching) search(picked)
        }}
      >
        {guard === undefined && (
          <select
            className={cn(selectClass, "max-w-56")}
            aria-label="Guard"
            value={picked.guard}
            onChange={(e) => pick({ guard: e.target.value })}
          >
            <option value="">Every guard</option>
            {guards
              .filter((g) => picked.deleted || !g.deleted)
              .map((g) => (
                <option key={g.id} value={g.id}>
                  {g.name}
                  {g.deleted ? " (deleted)" : ""}
                </option>
              ))}
          </select>
        )}
        <select
          className={selectClass}
          aria-label="What"
          value={picked.kind}
          onChange={(e) => pick({ kind: e.target.value })}
        >
          <option value="">Everything</option>
          <option value="action">Actions on objects</option>
          <option value="entered">Objects that entered</option>
          <option value="left">Objects that left</option>
          <option value="changed">Objects that changed</option>
          <option value="threshold">Thresholds crossed</option>
          <option value="digest">Digests</option>
        </select>
        <select
          className={selectClass}
          aria-label="Result"
          value={picked.state}
          onChange={(e) => pick({ state: e.target.value })}
        >
          <option value="">Any result</option>
          <option value="done">ok</option>
          <option value="failed">failed</option>
        </select>
        {guard === undefined && (
          <select
            className={selectClass}
            aria-label="Object type"
            value={picked.type}
            onChange={(e) => pick({ type: e.target.value })}
          >
            <option value="">Every type</option>
            {list.data?.types.map((t) => (
              <option key={t}>{t}</option>
            ))}
          </select>
        )}
        <label className="text-muted-foreground flex items-center gap-1.5 text-xs">
          From
          <Input
            type="date"
            className="h-9 w-auto"
            value={picked.from}
            max={picked.to || undefined}
            onChange={(e) => pick({ from: e.target.value })}
          />
        </label>
        <label className="text-muted-foreground flex items-center gap-1.5 text-xs">
          to
          <Input
            type="date"
            className="h-9 w-auto"
            value={picked.to}
            min={picked.from || undefined}
            onChange={(e) => pick({ to: e.target.value })}
          />
        </label>
        {anyDeleted && (
          <label className="text-muted-foreground flex items-center gap-1.5 text-xs">
            <input
              type="checkbox"
              className="accent-violet-600"
              checked={picked.deleted}
              onChange={(e) => {
                const deleted = e.target.checked
                // a deleted guard that was picked is no longer in the list
                const gone = !deleted && guards.some((g) => g.deleted && String(g.id) === picked.guard)
                pick(gone ? { deleted, guard: "" } : { deleted })
              }}
            />
            Show deleted guards
          </label>
        )}
        <Button type="submit" size="sm" loading={searching}>
          <Search /> Search
        </Button>
        {(filtered || filters(picked)) && (
          <Button
            type="button"
            variant="ghost"
            size="sm"
            disabled={searching}
            onClick={() => search({ ...NONE, deleted: picked.deleted })}
          >
            Clear
          </Button>
        )}
        {changed && <span className="text-xs text-amber-700 dark:text-amber-300">Press Search to apply.</span>}
      </form>
      {list.error && <ErrorAlert title="The activity can't be read" error={list.error} />}
      <Card ref={fit.ref} style={fit.style} className="min-h-0">
        <CardContent className="flex min-h-0 flex-1 flex-col gap-2">
          <div className="min-h-0 flex-1 overflow-auto">
            {!list.data ? (
              !list.error && <Skeleton className="h-24" />
            ) : rows.length === 0 ? (
              <p className="text-muted-foreground text-sm">
                {filtered
                  ? "Nothing matches these filters."
                  : "Nothing yet. What a guard does shows here: each object its action ran on, each object that entered or left its set or changed, each line crossed, and each digest it sent. Checks that found nothing new are only on the guard's Checks screen."}
              </p>
            ) : (
              <table className="w-full text-sm">
                <thead className="text-muted-foreground bg-card sticky top-0 z-10 text-left text-xs">
                  <tr>
                    <th className="pr-3 pb-2 font-medium">When</th>
                    {guard === undefined && <th className="pr-3 pb-2 font-medium">Guard</th>}
                    <th className="pr-3 pb-2 font-medium">What</th>
                    <th className="pr-3 pb-2 font-medium">Object</th>
                    <th className="min-w-56 pr-3 pb-2 font-medium">Details</th>
                    <th className="pb-2 font-medium">Result</th>
                  </tr>
                </thead>
                <tbody>
                  {rows.map((r) => (
                    <tr key={r.id} className="border-t align-top">
                      <td className="py-2 pr-3 whitespace-nowrap">{formatDateTime(r.at)}</td>
                      {guard === undefined && (
                        <td className="py-2 pr-3">
                          {r.deleted ? (
                            <span className="text-muted-foreground">{r.name} (deleted)</span>
                          ) : (
                            <Link to={`/entity-guard/${r.automation}`} className="font-medium hover:underline">
                              {r.name}
                            </Link>
                          )}
                        </td>
                      )}
                      <td className="py-2 pr-3">
                        <Badge className={cn("border-transparent", KIND[r.kind].className)}>{KIND[r.kind].label}</Badge>
                      </td>
                      <td className="py-2 pr-3">
                        <ActivityObject row={r} />
                      </td>
                      <td className="py-2 pr-3">
                        <ActivityDetail row={r} />
                      </td>
                      <td className="py-2">
                        <Badge
                          variant="outline"
                          className={
                            r.state === "done"
                              ? "border-emerald-500/40 text-emerald-700 dark:text-emerald-300"
                              : "border-red-500/40 text-red-700 dark:text-red-300"
                          }
                        >
                          {r.state === "done" ? "ok" : "failed"}
                        </Badge>
                      </td>
                    </tr>
                  ))}
                </tbody>
              </table>
            )}
          </div>
          <Pager pagination={pagination} label="entries" />
        </CardContent>
      </Card>
    </div>
  )
}

function ObjectLink({ type, pk, title }: { type: string; pk: string; title?: string | null }) {
  return (
    <Link
      to={`/objects/${encodeURIComponent(type)}/${encodeURIComponent(pk)}`}
      className="text-violet-700 hover:underline dark:text-violet-300"
    >
      {type} {title || pk}
      {title && title !== pk && <span className="text-muted-foreground"> ({pk})</span>}
    </Link>
  )
}

/** The object it is about; for a digest, its type; for objects counted together, how many. */
function ActivityObject({ row }: { row: GuardActivityRow }) {
  const { type, key, title, detail } = row
  if (type && key) return <ObjectLink type={type} pk={key} title={title} />
  if (detail.count)
    return (
      <span>
        {detail.count.toLocaleString()} {detail.more ? "more " : ""}
        {type}
      </span>
    )
  return <span className="text-muted-foreground">{type ?? "—"}</span>
}

const WORDS: Partial<Record<GuardActivityRow["kind"], string>> = {
  entered: "Entered the set",
  left: "Left the set",
  changed: "Changed",
}

function ActivityDetail({ row }: { row: GuardActivityRow }) {
  const d = row.detail
  const values = Object.entries(d.values ?? {})
  const changes = d.changes ?? []
  const count = d.change_count ?? changes.length
  return (
    <div className="grid gap-0.5">
      {(row.kind === "digest" || row.kind === "threshold") && (
        <>
          <span>{d.headline}</span>
          {d.summary && <span className="text-muted-foreground text-xs">{d.summary}</span>}
        </>
      )}
      {WORDS[row.kind] && (
        <span>
          {d.more ? `${WORDS[row.kind]} too: only counted, past a check's 100 objects` : WORDS[row.kind]}
          {d.gone && " (it was deleted)"}
          {d.notified && <span className="text-muted-foreground"> · notified</span>}
        </span>
      )}
      {row.kind === "action" && (
        <>
          <span>
            <span className="font-medium">{d.action}</span>
            {values.length > 0 && `: ${values.map(([k, v]) => `${k} → ${show(v)}`).join(", ")}`}
            {d.notified && <span className="text-muted-foreground"> · notified</span>}
            {d.current && <span className="text-muted-foreground"> · run on current objects</span>}
          </span>
          {changes.length > 0 ? (
            <details className="text-xs">
              <summary className="text-muted-foreground cursor-pointer">
                {count.toLocaleString()} {count === 1 ? "change" : "changes"}
              </summary>
              <ul className="mt-1 grid gap-0.5">
                {changes.map((c, i) => (
                  <li key={i}>
                    <ObjectLink type={c.type} pk={c.key} />: {c.property} → {show(c.value)}
                  </li>
                ))}
                {count > changes.length && <li>and {(count - changes.length).toLocaleString()} more</li>}
              </ul>
            </details>
          ) : (
            d.change_count != null && (
              <span className="text-muted-foreground text-xs">
                {count.toLocaleString()} {count === 1 ? "change" : "changes"}
              </span>
            )
          )}
          {d.reason && <span className="text-muted-foreground text-xs">{d.reason}</span>}
        </>
      )}
      {d.changed?.map((c) => (
        <span key={c.property} className="text-xs">
          {c.property}: {show(c.before)} → {show(c.after)}
        </span>
      ))}
      {d.error && <span className="text-destructive text-xs">{d.error}</span>}
    </div>
  )
}
