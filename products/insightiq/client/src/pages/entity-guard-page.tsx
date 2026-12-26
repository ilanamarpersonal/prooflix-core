import { useEffect, useMemo, useRef, useState } from "react"
import { Link, Navigate, useNavigate, useParams, useSearchParams } from "react-router"
import { useQueryClient } from "@tanstack/react-query"
import {
  Bell,
  Check,
  ChartColumn,
  Clock,
  Gauge,
  ListTree,
  Loader2,
  LogOut,
  PencilLine,
  Play,
  Plus,
  RefreshCw,
  Save,
  Settings,
  ShieldCheck,
  Sparkles,
  Trash2,
  TrendingDown,
  TrendingUp,
  Zap,
} from "lucide-react"

import { ErrorAlert } from "@prooflix/ui/app/error-alert"
import { PageHeader } from "@prooflix/ui/app/page-header"
import { Badge } from "@prooflix/ui/components/ui/badge"
import { Button } from "@prooflix/ui/components/ui/button"
import { Card, CardAction, CardContent, CardHeader, CardTitle } from "@prooflix/ui/components/ui/card"
import { Input } from "@prooflix/ui/components/ui/input"
import { Pager } from "@prooflix/ui/components/pager"
import { Skeleton } from "@prooflix/ui/components/ui/skeleton"
import type { Pagination } from "@prooflix/ui/lib/use-pagination"
import { Switch } from "@prooflix/ui/components/ui/switch"
import { Textarea } from "@prooflix/ui/components/ui/textarea"
import { chainOf } from "@/components/app-widgets"
import { myActions } from "@/components/object-actions"
import { show } from "@/components/ontology-ui"
import { selectClass } from "@/components/set-filters"
import {
  api,
  useAutomation,
  useAutomationRuns,
  useAutomations,
  useFunctions,
  useObjectFunctions,
  useObjectTypes,
} from "@/lib/api"
import type {
  Automation,
  AutomationChannel,
  AutomationDef,
  AutomationRun,
  DigestResult,
  GuardDigest,
  GuardThreshold,
  GuardTrigger,
  ObjectSetDef,
  PublishedType,
} from "@/lib/types"
import { cn, formatDateTime } from "@/lib/utils"
import { groupChoices, SetPicker } from "@/pages/apps-page"
import { GuardActivity } from "@/components/guard-activity"
import { NextCheck, StateBadge, useGuardLive } from "@/components/guard-live"
import { RunCurrentDialog, runsOnCurrent } from "@/components/run-current"
import { ObjectAssistPanel } from "@/components/object-assist-panel"
import { useFitToWindow } from "@/lib/use-fit-to-window"

const DEFAULT_SCHEDULE = "*/5 * * * *"
const DIGEST_SCHEDULE = "0 7 * * *" // every day at 07:00 UTC

/** The head of the column of what fired each check */
const FIRED: Record<GuardTrigger, string> = {
  enters_set: "Entered",
  leaves_set: "Left",
  changes: "Changed",
  threshold: "Crossed",
  digest: "",
}

const INTRO =
  "When objects enter or leave an object set, or change (by a pipeline or an action), notify a channel and/or run an action on each of them; tell when a number crosses a line; or send an insight digest of your metrics, telling what stands out. A guard runs as its owner, with the owner's access, and every check is recorded."

/** Reloads what guards did when one of them has run (a new check, or one that finished), however it was started. */
function useReloadActivity(guards: Automation[]) {
  const qc = useQueryClient()
  const checks = guards.map((a) => `${a.id}:${checkOf(a)}`).join()
  const seen = useRef("")
  useEffect(() => {
    if (seen.current && seen.current !== checks)
      void qc.invalidateQueries({ queryKey: ["ontology", "automations", "activity"] })
    seen.current = checks
  }, [checks, qc])
}

/** A guard's newest check and how it stands: another value when a new one starts or it finishes */
const checkOf = (a: Automation) => (a.last ? `${a.last.id} ${a.last.state}` : "")

/** The list's checks: the guards, or why there are none (no database, an error). */
function useGuards() {
  const list = useAutomations()
  useReloadActivity(list.data?.automations ?? [])
  const problem = list.error ? (
    <ErrorAlert title="The guards can't be read" error={list.error} />
  ) : list.isPending ? (
    <Skeleton className="h-64" />
  ) : !list.data?.available ? (
    <ErrorAlert
      title="Entity Guard needs the object model's database"
      error={new Error("Set PROOFLIX_DATABASE_URL in Settings & Management → System, then restart the server.")}
    />
  ) : null
  return { list, problem }
}

/** The tabs of a screen, each with its own address. */
function TabLinks({
  label,
  current,
  tabs,
}: {
  label: string
  current: string
  tabs: { id: string; label: string; to: string; count?: number }[]
}) {
  return (
    <nav className="flex gap-1 border-b" aria-label={label}>
      {tabs.map((t) => (
        <Link
          key={t.id}
          to={t.to}
          replace
          aria-current={current === t.id ? "page" : undefined}
          className={cn(
            "-mb-px border-b-2 px-3 py-2 text-sm",
            current === t.id
              ? "border-primary text-foreground font-medium"
              : "text-muted-foreground hover:text-foreground border-transparent",
          )}
        >
          {t.label}
          {!!t.count && <span className="text-muted-foreground ml-1.5 text-xs">{t.count.toLocaleString()}</span>}
        </Link>
      ))}
    </nav>
  )
}

/** How many objects a guard's action was applied to: in total (opening its activity) and at its last check. */
function ActedOn({ guard }: { guard: Automation }) {
  const total = guard.acted_total ?? 0
  if (!guard.automation.action && !total)
    return (
      <span className="text-muted-foreground" title="It runs no action">
        —
      </span>
    )
  return (
    <>
      <Link to={`/entity-guard/${guard.id}/activity`} className="font-medium tabular-nums hover:underline">
        {total.toLocaleString()}
      </Link>
      {guard.last && !guard.running && (
        <span className="text-muted-foreground text-xs"> · last check {guard.last.acted.toLocaleString()}</span>
      )}
      {!!guard.last?.errors && !!guard.automation.action && (
        <span className="text-destructive text-xs"> · {guard.last.errors.toLocaleString()} failed</span>
      )}
    </>
  )
}

/** Run a guard's check now, from its row in the list; it spins while the check runs. */
function RunGuard({ guard, working, onError }: { guard: Automation; working: boolean; onError: (e: unknown) => void }) {
  const qc = useQueryClient()
  const [sending, setSending] = useState(false)
  const busy = sending || working
  const run = async () => {
    setSending(true)
    onError(null)
    try {
      await api.checkAutomation(guard.id)
    } catch (e) {
      onError(e)
    } finally {
      await qc.invalidateQueries({ queryKey: ["ontology", "automations"] })
      setSending(false)
    }
  }
  return (
    <Button
      variant="ghost"
      size="icon"
      className="text-muted-foreground size-7"
      disabled={busy}
      aria-label={`Check ${guard.name} now`}
      title={busy ? "Checking…" : "Check now"}
      onClick={run}
    >
      {busy ? <Loader2 className="animate-spin" /> : <Play />}
    </Button>
  )
}

/** A guard in the list: how its last check went and when the next one is, live */
function GuardRow({ guard: a, admin, onError }: { guard: Automation; admin: boolean; onError: (e: unknown) => void }) {
  const live = useGuardLive(a)
  return (
    <tr className={cn("border-t align-top transition-colors duration-700", live.fresh && "bg-emerald-500/10")}>
      <td className="py-2 pr-3">
        <Link to={`/entity-guard/${a.id}`} className="flex items-center gap-2 font-medium hover:underline">
          <ShieldCheck className={cn("size-4 shrink-0", a.enabled ? "text-emerald-600" : "text-muted-foreground")} />
          {a.name}
          {TRIGGER_BADGE[a.automation.trigger.kind] && (
            <Badge variant="outline" className="text-[10px] font-normal">
              {TRIGGER_BADGE[a.automation.trigger.kind]}
            </Badge>
          )}
        </Link>
        {a.description && <p className="text-muted-foreground pl-6 text-xs">{a.description}</p>}
      </td>
      <td className="py-2 pr-3">
        {a.enabled ? <StateBadge run={a.last} working={live.working} /> : <Badge variant="outline">off</Badge>}
      </td>
      <td className="py-2 pr-3 whitespace-nowrap">
        <ActedOn guard={a} />
      </td>
      <td className="text-muted-foreground py-2 pr-3 whitespace-nowrap">
        {a.last ? formatDateTime(a.last.started) : "—"}
      </td>
      <td className="text-muted-foreground py-2 pr-3 whitespace-nowrap">
        <NextCheck guard={a} now={live.now} working={live.working} />
      </td>
      {admin && <td className="text-muted-foreground py-2 pr-3">{a.owner ?? "—"}</td>}
      <td className="py-2 text-right whitespace-nowrap">
        <RunGuard guard={a} working={live.working} onError={onError} />
        <Button asChild variant="ghost" size="icon" className="text-muted-foreground ml-6 size-7">
          <Link to={`/entity-guard/${a.id}/settings`} aria-label={`Settings of ${a.name}`} title="Settings">
            <Settings />
          </Link>
        </Button>
      </td>
    </tr>
  )
}

/**
 * Entity Guard: the guards (``/entity-guard``), each opening its own screens, and what they all did
 * (``/entity-guard/activity``).
 */
export function EntityGuardPage({ view = "guards" }: { view?: "guards" | "activity" }) {
  const { list, problem } = useGuards()
  const navigate = useNavigate()
  const [params] = useSearchParams()
  const [runError, setRunError] = useState<unknown>(null)
  const old = params.get("id") // the address before each guard had its own screen: /entity-guard?id=3
  if (old) return <Navigate replace to={`/entity-guard/${old}`} />
  const guards = list.data?.automations ?? []
  return (
    <div>
      <ObjectAssistPanel />
      <PageHeader
        title="Entity Guard"
        description={INTRO}
        actions={
          list.data?.available && (
            <Button onClick={() => navigate("/entity-guard/new")}>
              <Plus /> New guard
            </Button>
          )
        }
      />
      {!problem && (
        <div className="mb-4">
          <TabLinks
            label="Entity Guard"
            current={view}
            tabs={[
              { id: "guards", label: "Guards", to: "/entity-guard", count: guards.length },
              { id: "activity", label: "Activity", to: "/entity-guard/activity" },
            ]}
          />
        </div>
      )}
      {!!runError && view === "guards" && (
        <div className="mb-4">
          <ErrorAlert title="The check didn't start" error={runError} />
        </div>
      )}
      {problem ??
        (view === "activity" ? (
          <GuardActivity />
        ) : guards.length === 0 ? (
          <Card className="max-w-3xl">
            <CardHeader>
              <CardTitle className="text-sm">What a guard does</CardTitle>
            </CardHeader>
            <CardContent className="text-muted-foreground grid gap-2 text-sm">
              <p>
                Choose objects, as in an object set: for example <em>accounts with a balance under 0</em>. Every few
                minutes the guard looks at which objects are in that set; those that weren't at the last check have{" "}
                <strong>entered</strong> it. A guard can also follow those that <strong>left</strong> it, or whose
                watched properties <strong>changed</strong>.
              </p>
              <p>
                For them it can <strong>notify</strong> a channel (email, Slack, Teams, a webhook: set up by an admin in
                Settings & Management → Notifications) and <strong>run an action</strong> on each one, as you.
              </p>
              <p>
                Or it tells you when a number <strong>crosses a line</strong>: a count or a metric over the set.
              </p>
              <p>
                Or it sends an <strong>insight digest</strong>: every day (or on your schedule) it measures metrics of
                the object model, in total and per segment, and tells what changed or stands out, in a few sentences AI
                Assist writes.
              </p>
              <Button className="justify-self-start" onClick={() => navigate("/entity-guard/new")}>
                <Plus /> New guard
              </Button>
            </CardContent>
          </Card>
        ) : (
          <Card>
            <CardContent className="overflow-x-auto">
              {guards.some((a) => a.enabled) && (
                <p
                  className="text-muted-foreground mb-3 flex items-center gap-1.5 text-xs"
                  title="It updates by itself, as soon as a guard has run"
                >
                  <span className="size-2 animate-pulse rounded-full bg-emerald-500" /> Live
                </p>
              )}
              <table className="w-full text-sm">
                <thead className="text-muted-foreground text-left text-xs">
                  <tr>
                    <th className="pr-3 pb-2 font-medium">Guard</th>
                    <th className="pr-3 pb-2 font-medium">Last check</th>
                    <th
                      className="pr-3 pb-2 font-medium"
                      title="How many times its action was applied to an object, and at the last check"
                    >
                      Acted on
                    </th>
                    <th className="pr-3 pb-2 font-medium">Checked</th>
                    <th className="pr-3 pb-2 font-medium">Next</th>
                    {list.data?.admin && <th className="pr-3 pb-2 font-medium">Owner</th>}
                    <th className="pb-2" />
                  </tr>
                </thead>
                <tbody>
                  {guards.map((a) => (
                    <GuardRow key={a.id} guard={a} admin={!!list.data?.admin} onError={setRunError} />
                  ))}
                </tbody>
              </table>
            </CardContent>
          </Card>
        ))}
    </div>
  )
}

/** A new guard's screen (``/entity-guard/new``). */
export function NewGuardPage() {
  const { list, problem } = useGuards()
  const navigate = useNavigate()
  return (
    <div>
      <PageHeader title="New guard" description={INTRO} />
      {problem ?? (
        <Editor
          automation={null}
          channels={list.data!.channels}
          onSaved={(a) => navigate(`/entity-guard/${a.id}`, { replace: true })}
          onCancel={() => navigate("/entity-guard")}
        />
      )}
    </div>
  )
}

/** One guard's screens: Checks (``/entity-guard/3``), Activity (``…/activity``) and Settings (``…/settings``). */
export function GuardPage({ view }: { view: "settings" | "checks" | "activity" }) {
  const { id } = useParams()
  const { list, problem } = useGuards()
  const valid = /^\d+$/.test(id ?? "")
  const one = useAutomation(valid ? Number(id) : null)
  const qc = useQueryClient()
  const navigate = useNavigate()
  const [busy, setBusy] = useState<"check" | "delete" | null>(null)
  const [error, setError] = useState<unknown>(null)
  const [onCurrent, setOnCurrent] = useState(false)
  useReloadActivity(one.data ? [one.data] : [])
  const live = useGuardLive(one.data)
  if (!valid) return <Navigate replace to="/entity-guard" />
  const a = one.data
  const refresh = () => void qc.invalidateQueries({ queryKey: ["ontology", "automations"] })
  const check = async () => {
    setBusy("check")
    setError(null)
    try {
      await api.checkAutomation(Number(id))
    } catch (e) {
      setError(e)
    } finally {
      setBusy(null)
      refresh()
    }
  }
  const remove = async () => {
    if (!a || !window.confirm(`Delete the guard “${a.name}”? Its checks are deleted with it.`)) return
    setBusy("delete")
    try {
      await api.deleteAutomation(a.id)
      refresh()
      navigate("/entity-guard", { replace: true })
    } catch (e) {
      setError(e)
      setBusy(null)
    }
  }
  return (
    <div>
      <ObjectAssistPanel />
      <PageHeader
        title={a?.name ?? "Guard"}
        description={a?.description || undefined}
        actions={
          a && (
            <>
              {runsOnCurrent(a) && (
                <Button
                  disabled={a.running}
                  title="Run its action now on the objects that are in its set already"
                  onClick={() => setOnCurrent(true)}
                >
                  <Zap /> Run on current objects
                </Button>
              )}
              <Button variant="outline" loading={busy === "check" || live.working} onClick={check}>
                <Play /> {live.working ? "Checking…" : "Check now"}
              </Button>
              <Button variant="ghost" className="text-destructive" loading={busy === "delete"} onClick={remove}>
                <Trash2 /> Delete
              </Button>
            </>
          )
        }
      />
      {a && onCurrent && (
        <RunCurrentDialog
          guard={a}
          onClose={() => setOnCurrent(false)}
          onStarted={() => {
            setOnCurrent(false)
            refresh()
            navigate(`/entity-guard/${a.id}/activity`)
          }}
        />
      )}
      {problem ??
        (one.error ? (
          <ErrorAlert title="The guard can't be read" error={one.error} />
        ) : !a ? (
          <Skeleton className="h-64" />
        ) : (
          <div className="grid min-w-0 grid-cols-[minmax(0,1fr)] content-start gap-4">
            <div className="text-muted-foreground flex flex-wrap items-center gap-x-4 gap-y-1 text-xs">
              {a.enabled ? <StateBadge run={a.last} working={live.working} /> : <Badge variant="outline">off</Badge>}
              {a.owner && <span>Runs as {a.owner}</span>}
              <span className="inline-flex items-center gap-1">
                <Clock className="size-3" /> {a.enabled ? `checked on ${a.automation.trigger.schedule} (UTC)` : "off"}
              </span>
              {a.last && <span>Last check {formatDateTime(a.last.started)}</span>}
              {a.next && a.enabled && (
                <span>
                  Next <NextCheck guard={a} now={live.now} working={live.working} />
                </span>
              )}
            </div>
            {!!error && <ErrorAlert title="That didn't work" error={error} />}
            <TabLinks
              label="Guard"
              current={view}
              tabs={[
                { id: "checks", label: "Checks", to: `/entity-guard/${a.id}`, count: a.run_count },
                { id: "activity", label: "Activity", to: `/entity-guard/${a.id}/activity` },
                { id: "settings", label: "Settings", to: `/entity-guard/${a.id}/settings` },
              ]}
            />
            {view === "settings" ? (
              <Editor key={a.id} automation={a} channels={list.data!.channels} onSaved={() => one.refetch()} />
            ) : view === "activity" ? (
              <GuardActivity key={a.id} guard={a.id} />
            ) : (
              <Runs
                id={a.id}
                latest={checkOf(a)}
                live={a.enabled}
                trigger={a.automation.trigger.kind}
                onRefresh={() => one.refetch()}
              />
            )}
          </div>
        ))}
    </div>
  )
}

/** One insight digest: its summary, what stood out (each opening the objects behind it) and today's values */
function DigestView({ d }: { d: DigestResult }) {
  const navigate = useNavigate()
  const open = (set: ObjectSetDef) => navigate("/objects/sets", { state: { set } })
  return (
    <div className="text-foreground grid gap-2">
      <p className="font-medium">
        {d.headline}
        {!d.sent && <span className="text-muted-foreground font-normal"> · not sent</span>}
      </p>
      {d.summary && (
        <p className="flex gap-1.5 rounded-md bg-violet-500/5 px-2 py-1.5">
          <Sparkles className="mt-0.5 size-3.5 shrink-0 text-violet-500" /> {d.summary}
        </p>
      )}
      {d.findings.length > 0 && (
        <ul className="grid gap-1">
          {d.findings.map((f, i) => (
            <li key={i} className="flex items-start gap-1.5">
              {f.kind === "down" || f.kind === "gone" ? (
                <TrendingDown className="mt-0.5 size-3.5 shrink-0 text-amber-600" />
              ) : (
                <TrendingUp className="mt-0.5 size-3.5 shrink-0 text-violet-600" />
              )}
              <span className="flex-1">{f.text}</span>
              <button
                type="button"
                className="text-primary inline-flex shrink-0 items-center gap-1 hover:underline"
                onClick={() => open(f.set)}
              >
                <ListTree className="size-3" /> objects
              </button>
            </li>
          ))}
        </ul>
      )}
      <p className="text-muted-foreground">
        {Object.values(d.values)
          .map((v) => `${v.label}: ${v.shown}`)
          .join(" · ")}
      </p>
    </div>
  )
}

function Runs({
  id,
  latest,
  live,
  trigger,
  onRefresh,
}: {
  id: number
  /** the guard's newest check: a new one (or one that finished) reloads the page shown */
  latest: string
  live: boolean
  trigger: GuardTrigger
  onRefresh: () => Promise<unknown>
}) {
  const digest = trigger === "digest"
  const [page, setPage] = useState(1)
  const [size, setSize] = useState(25)
  const list = useAutomationRuns(id, page, size, live)
  const runs = list.data?.runs ?? []
  const total = list.data?.total ?? 0
  const pageCount = Math.max(1, Math.ceil(total / size))
  const { refetch } = list
  useEffect(() => {
    if (latest) void refetch()
  }, [latest, refetch])
  useEffect(() => {
    if (page > pageCount) setPage(pageCount)
  }, [page, pageCount])
  const pagination: Pagination<AutomationRun> = {
    items: runs,
    page,
    pageSize: size,
    pageCount,
    total,
    from: runs.length ? (page - 1) * size + 1 : 0,
    to: (page - 1) * size + runs.length,
    setPage: (p) => setPage(Math.min(Math.max(1, p), pageCount)),
    setPageSize: (n) => {
      setSize(n)
      setPage(1)
    },
  }
  // a click spins the icon for at least a moment (a quick reply would show nothing), then says when it was updated;
  // the list's own polling refreshes it silently
  const [refreshing, setRefreshing] = useState(false)
  const [updated, setUpdated] = useState<Date | null>(null)
  const refresh = async () => {
    setRefreshing(true)
    try {
      await Promise.all([onRefresh(), refetch(), new Promise((r) => setTimeout(r, 600))])
      setUpdated(new Date())
    } finally {
      setRefreshing(false)
    }
  }
  const fit = useFitToWindow<HTMLDivElement>()
  // ticked checks (on any page); a running one can't be ticked
  const [ticked, setTicked] = useState<Set<number>>(new Set())
  const [deleting, setDeleting] = useState(false)
  const [deleteError, setDeleteError] = useState<unknown>(null)
  const done = runs.filter((r) => r.state !== "running")
  const allTicked = done.length > 0 && done.every((r) => ticked.has(r.id))
  const tick = (ids: number[], on: boolean) =>
    setTicked((was) => {
      const next = new Set(was)
      for (const i of ids) {
        if (on) next.add(i)
        else next.delete(i)
      }
      return next
    })
  const startsAgain = digest
    ? "its next digest is a first one again, with that day's values"
    : "its next check takes note of the objects in the set again, without firing"
  const remove = async (all: boolean) => {
    const n = all ? total : ticked.size
    const message = all
      ? `Delete all ${n.toLocaleString()} checks of this guard? Then ${startsAgain}. This can't be undone.`
      : `Delete ${n.toLocaleString()} ${n === 1 ? "check" : "checks"}? If no other check is left, ${startsAgain}. This can't be undone.`
    if (!window.confirm(message)) return
    setDeleting(true)
    setDeleteError(null)
    try {
      await api.deleteAutomationRuns(id, all ? { all: true } : { ids: [...ticked] })
      setTicked(new Set())
      await Promise.all([onRefresh(), refetch()])
    } catch (e) {
      setDeleteError(e)
    } finally {
      setDeleting(false)
    }
  }
  return (
    <Card ref={fit.ref} style={fit.style} className="min-h-0">
      <CardHeader>
        <CardTitle className="text-sm">Checks</CardTitle>
        <CardAction className="flex items-center gap-2">
          {ticked.size > 0 && (
            <>
              <Button variant="ghost" size="sm" onClick={() => setTicked(new Set())}>
                Clear
              </Button>
              <Button variant="destructive" size="sm" loading={deleting} onClick={() => void remove(false)}>
                <Trash2 /> Delete {ticked.size.toLocaleString()}
              </Button>
            </>
          )}
          {ticked.size === 0 && total > 0 && (
            <Button
              variant="ghost"
              size="sm"
              className="text-muted-foreground hover:text-destructive"
              loading={deleting}
              onClick={() => void remove(true)}
            >
              <Trash2 /> Delete all
            </Button>
          )}
          {updated && !refreshing && (
            <span className="text-muted-foreground text-xs" aria-live="polite">
              Updated {updated.toLocaleTimeString()}
            </span>
          )}
          <Button
            variant="outline"
            size="icon"
            className="size-8 active:scale-95"
            title="Refresh the list"
            aria-label="Refresh the list"
            aria-busy={refreshing}
            disabled={refreshing}
            onClick={() => void refresh()}
          >
            <RefreshCw className={refreshing ? "animate-spin" : undefined} />
          </Button>
        </CardAction>
        <p className="text-muted-foreground text-xs">
          {digest
            ? "Its digests, newest first. Each compares with the one before it; the first shows today's values. A digest is sent when something stands out (or always, if set)."
            : "Its checks, newest first. The first check (and the first after what it follows changes) takes note of how things are; from then on, what happened since the last check fires it."}
        </p>
      </CardHeader>
      <CardContent className="flex min-h-0 flex-1 flex-col gap-2">
        {list.error && <ErrorAlert title="The checks can't be read" error={list.error} />}
        {!!deleteError && <ErrorAlert title="The checks can't be deleted" error={deleteError} />}
        <div className="min-h-0 flex-1 overflow-auto">
          {!list.data && !list.error ? (
            <Skeleton className="h-24" />
          ) : runs.length === 0 ? (
            <p className="text-muted-foreground text-sm">Not checked yet.</p>
          ) : (
            <table className="w-full text-sm">
              <thead className="text-muted-foreground bg-card sticky top-0 z-10 text-left text-xs">
                <tr>
                  <th className="w-8 pr-2 pb-2">
                    <input
                      type="checkbox"
                      className="accent-violet-600"
                      aria-label="Tick every check on this page"
                      title="Tick every check on this page"
                      checked={allTicked}
                      disabled={done.length === 0}
                      onChange={(e) =>
                        tick(
                          done.map((r) => r.id),
                          e.target.checked,
                        )
                      }
                    />
                  </th>
                  <th className="pr-3 pb-2 font-medium">When</th>
                  <th className="pr-3 pb-2 font-medium">Result</th>
                  <th className="pr-3 pb-2 text-right font-medium">In the set</th>
                  {!digest && <th className="pr-3 pb-2 text-right font-medium">{FIRED[trigger]}</th>}
                  {!digest && <th className="pr-3 pb-2 text-right font-medium">Acted on</th>}
                  <th className="min-w-56 pb-2 font-medium">Details</th>
                </tr>
              </thead>
              <tbody>
                {runs.map((r) => (
                  <tr key={r.id} className={cn("border-t align-top", ticked.has(r.id) && "bg-violet-500/5")}>
                    <td className="py-2.5 pr-2">
                      <input
                        type="checkbox"
                        className="accent-violet-600"
                        aria-label={`Tick the check of ${formatDateTime(r.started)}`}
                        checked={ticked.has(r.id)}
                        disabled={r.state === "running"}
                        title={r.state === "running" ? "It's still running" : undefined}
                        onChange={(e) => tick([r.id], e.target.checked)}
                      />
                    </td>
                    <td className="py-2 pr-3 whitespace-nowrap">{formatDateTime(r.started)}</td>
                    <td className="py-2 pr-3">
                      <StateBadge run={r} />
                    </td>
                    <td className="py-2 pr-3 text-right tabular-nums">{r.members?.toLocaleString() ?? "—"}</td>
                    {!digest && <td className="py-2 pr-3 text-right tabular-nums">{r.entered.toLocaleString()}</td>}
                    {!digest && (
                      <td className="py-2 pr-3 text-right tabular-nums">
                        {r.acted.toLocaleString()}
                        {r.errors > 0 && <span className="text-destructive"> · {r.errors} failed</span>}
                      </td>
                    )}
                    <td className="text-muted-foreground py-2 text-xs">
                      {r.digest ? <DigestView d={r.digest} /> : null}
                      {r.objects.length > 0 && (
                        <div className="text-foreground">
                          {r.objects.slice(0, 8).map((o, i) => (
                            <span key={o.key}>
                              {i > 0 && ", "}
                              {show(o.title ?? o.key)}
                            </span>
                          ))}
                          {r.entered > 8 && ` and ${(r.entered - 8).toLocaleString()} more`}
                        </div>
                      )}
                      {!r.digest && r.detail}
                      {r.digest && r.errors > 0 && <p className="text-destructive">{r.detail}</p>}
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          )}
        </div>
        <Pager pagination={pagination} label="checks" />
      </CardContent>
    </Card>
  )
}

function blank(type: string): AutomationDef {
  return {
    trigger: { kind: "enters_set", set: { type, filters: [], steps: [] }, schedule: DEFAULT_SCHEDULE },
    notify: { channels: [], severity: "warning", message: "" },
    action: null,
  }
}

function Editor({
  automation,
  channels,
  onSaved,
  onCancel,
}: {
  automation: Automation | null
  channels: AutomationChannel[]
  onSaved: (a: Automation) => void
  onCancel?: () => void
}) {
  const types = useObjectTypes()
  const qc = useQueryClient()
  const all = useMemo(() => types.data ?? [], [types.data])
  const byName = useMemo(() => new Map(all.map((t) => [t.api_name, t])), [all])
  const [name, setName] = useState(automation?.name ?? "")
  const [description, setDescription] = useState(automation?.description ?? "")
  const [enabled, setEnabled] = useState(automation?.enabled ?? true)
  const [def, setDef] = useState<AutomationDef | null>(automation?.automation ?? null)
  const [saving, setSaving] = useState(false)
  const [error, setError] = useState<unknown>(null)
  // what was last saved (or loaded), to tell unsaved changes from none and say when it was saved
  const snapshot = (n: string, d: string, e: boolean, a: AutomationDef | null) =>
    JSON.stringify({ n: n.trim(), d: d.trim(), e, a })
  const [baseline, setBaseline] = useState(() =>
    automation ? snapshot(automation.name, automation.description, automation.enabled, automation.automation) : "",
  )
  const [savedAt, setSavedAt] = useState<Date | null>(null)
  const dirty = !automation || snapshot(name, description, enabled, def) !== baseline
  // why it can't be saved yet, said next to the button (null: it can)
  const missing = !def
    ? null
    : !name.trim()
      ? "Give it a name (at the top)."
      : def.trigger.kind === "digest" && !def.trigger.digest?.measures.filter(Boolean).length
        ? "Tick at least one metric."
        : def.trigger.kind === "changes" && !def.trigger.watch?.length
          ? "Tick at least one property to watch."
          : !def.notify && !def.action
            ? "Choose what it does: notify, run an action, or both."
            : def.action && !def.action.name
              ? "Choose the action to run."
              : null
  useEffect(() => {
    if (!def && all[0]) setDef(blank(all[0].api_name))
  }, [def, all])
  if (types.error) return <ErrorAlert title="The object types can't be read" error={types.error} />
  if (!def) return <Skeleton className="h-64" />
  const last = byName.get(chainOf(def.trigger.set, byName).at(-1) ?? "")
  const save = async () => {
    setSaving(true)
    setError(null)
    try {
      const saved = await api.saveAutomation(automation?.id ?? null, { name, description, enabled, automation: def })
      void qc.invalidateQueries({ queryKey: ["ontology", "automations"] })
      // the form shows what the server kept, and that it is saved
      setName(saved.name)
      setDescription(saved.description)
      setEnabled(saved.enabled)
      setDef(saved.automation)
      setBaseline(snapshot(saved.name, saved.description, saved.enabled, saved.automation))
      setSavedAt(new Date())
      onSaved(saved)
    } catch (e) {
      setError(e)
    } finally {
      setSaving(false)
    }
  }
  return (
    <Card>
      <CardHeader>
        <CardTitle className="text-sm">{automation ? "Settings" : "New guard"}</CardTitle>
      </CardHeader>
      <CardContent className="grid gap-5">
        <div className="grid gap-3 @xl/main:grid-cols-[minmax(0,1fr)_auto]">
          <Field label="Name">
            <Input value={name} maxLength={100} onChange={(e) => setName(e.target.value)} suggestion="Big accounts" />
          </Field>
          <label className="flex items-center gap-2 self-end pb-2 text-sm">
            <Switch checked={enabled} onCheckedChange={setEnabled} aria-label="On" /> {enabled ? "On" : "Off"}
          </label>
        </div>
        <Field label="Description">
          <Input value={description} maxLength={1000} onChange={(e) => setDescription(e.target.value)} />
        </Field>

        <div className="flex flex-wrap gap-2" role="radiogroup" aria-label="Kind of guard">
          {(
            [
              ["enters_set", "Objects enter a set", <Zap key="z" />],
              ["leaves_set", "Objects leave a set", <LogOut key="l" />],
              ["changes", "Objects change", <PencilLine key="p" />],
              ["threshold", "A number crosses a line", <Gauge key="g" />],
              ["digest", "Insight digest", <ChartColumn key="c" />],
            ] as const
          ).map(([kind, label, icon]) => (
            <Button
              key={kind}
              role="radio"
              aria-checked={def.trigger.kind === kind}
              variant={def.trigger.kind === kind ? "default" : "outline"}
              size="sm"
              onClick={() => {
                if (def.trigger.kind === kind) return
                setDef(
                  kind === "digest"
                    ? {
                        trigger: {
                          ...def.trigger,
                          kind,
                          schedule: DIGEST_SCHEDULE,
                          watch: [],
                          threshold: null,
                          digest: {
                            measures: [last?.metrics?.[0]?.api_name ?? ""],
                            segment_by: "",
                            threshold: 20,
                            always: false,
                            ai_summary: true,
                          },
                        },
                        notify: def.notify ?? { channels: [], severity: "info", message: "" },
                        action: null,
                      }
                    : {
                        ...def,
                        trigger: {
                          ...def.trigger,
                          kind,
                          schedule: def.trigger.kind === "digest" ? DEFAULT_SCHEDULE : def.trigger.schedule,
                          digest: null,
                          watch: [],
                          threshold: kind === "threshold" ? { measure: "", op: "gt", value: 0 } : null,
                        },
                        // a threshold only notifies
                        notify:
                          kind === "threshold"
                            ? (def.notify ?? { channels: [], severity: "warning", message: "" })
                            : def.notify,
                        action: kind === "threshold" ? null : def.action,
                      },
                )
              }}
            >
              {icon} {label}
            </Button>
          ))}
        </div>

        <Section
          icon={
            def.trigger.kind === "digest" ? (
              <ChartColumn className="size-4 text-violet-500" />
            ) : (
              <Zap className="size-4 text-violet-500" />
            )
          }
          title={TRIGGER_TITLE[def.trigger.kind]}
        >
          {all.length === 0 ? (
            <p className="text-muted-foreground text-sm">Publish an object type first.</p>
          ) : (
            <SetPicker
              set={def.trigger.set}
              types={all}
              byName={byName}
              onChange={(set) => {
                const lastBefore = chainOf(def.trigger.set, byName).at(-1)
                const lastAfter = chainOf(set, byName).at(-1)
                const same = lastBefore === lastAfter
                // another type at the end: its action and its metrics no longer apply
                const dg = def.trigger.digest
                setDef({
                  ...def,
                  trigger: {
                    ...def.trigger,
                    set,
                    watch: same ? def.trigger.watch : [],
                    threshold:
                      def.trigger.threshold && !same
                        ? { ...def.trigger.threshold, measure: "" }
                        : def.trigger.threshold,
                    digest:
                      dg && !same
                        ? {
                            ...dg,
                            measures: [byName.get(lastAfter ?? "")?.metrics?.[0]?.api_name ?? ""],
                            segment_by: "",
                          }
                        : dg,
                  },
                  action: same ? def.action : null,
                })
              }}
            />
          )}
          {def.trigger.kind === "changes" && last && (
            <WatchSettings
              type={last}
              value={def.trigger.watch ?? []}
              onChange={(watch) => setDef({ ...def, trigger: { ...def.trigger, watch } })}
            />
          )}
          {def.trigger.kind === "threshold" && def.trigger.threshold && last && (
            <ThresholdSettings
              type={last}
              value={def.trigger.threshold}
              onChange={(threshold) => setDef({ ...def, trigger: { ...def.trigger, threshold } })}
            />
          )}
          {def.trigger.kind === "digest" && def.trigger.digest && last && (
            <DigestSettings
              type={last}
              set={def.trigger.set}
              byName={byName}
              value={def.trigger.digest}
              onChange={(digest) => setDef({ ...def, trigger: { ...def.trigger, digest } })}
            />
          )}
          <Field
            label={def.trigger.kind === "digest" ? "Send" : "Check"}
            hint={
              def.trigger.kind === "digest"
                ? "A cron schedule (UTC): 0 7 * * * is every day at 07:00, 0 7 * * 1 every Monday. Each digest compares with the last one."
                : "A cron schedule (UTC): */5 * * * * is every 5 minutes, 0 * * * * every hour. What happens and is undone between two checks isn't seen."
            }
          >
            <Input
              className="font-mono"
              value={def.trigger.schedule}
              onChange={(e) => setDef({ ...def, trigger: { ...def.trigger, schedule: e.target.value } })}
            />
          </Field>
        </Section>

        <Section
          icon={<Bell className="size-4 text-violet-500" />}
          title={def.trigger.kind === "digest" ? "Send it to" : "Notify"}
          on={!!def.notify}
          onToggle={
            def.trigger.kind === "digest" || def.trigger.kind === "threshold"
              ? undefined // they only notify: always on
              : (on) => setDef({ ...def, notify: on ? { channels: [], severity: "warning", message: "" } : null })
          }
        >
          {def.notify && (
            <NotifySettings
              value={def.notify}
              channels={channels}
              digest={def.trigger.kind === "digest"}
              onChange={(notify) => setDef({ ...def, notify })}
            />
          )}
        </Section>

        {def.trigger.kind !== "digest" && def.trigger.kind !== "threshold" && (
          <Section
            icon={<Play className="size-4 text-violet-500" />}
            title="Run an action on each object"
            on={!!def.action}
            onToggle={(on) =>
              setDef({ ...def, action: on ? { kind: "action", name: "", values: {}, reason: "" } : null })
            }
          >
            {def.action && last && (
              <ActionSettings
                type={last}
                trigger={def.trigger.kind}
                value={def.action}
                onChange={(action) => setDef({ ...def, action })}
              />
            )}
          </Section>
        )}

        {/* always in view, so a long form can be saved from anywhere in it */}
        <div className="bg-card sticky bottom-0 z-10 -mx-6 -mb-6 grid gap-3 rounded-b-xl border-t px-6 py-3">
          {!!error && <ErrorAlert title="It can't be saved" error={error} />}
          <div className="flex flex-wrap items-center gap-2">
            <Button loading={saving} disabled={!dirty || !!missing} onClick={save}>
              {automation && !dirty ? <Check /> : <Save />} {!automation ? "Create guard" : dirty ? "Save" : "Saved"}
            </Button>
            {onCancel && (
              <Button variant="ghost" onClick={onCancel}>
                Cancel
              </Button>
            )}
            {automation && !dirty && savedAt && (
              <span className="text-xs text-emerald-700 dark:text-emerald-300">
                Saved at {savedAt.toLocaleTimeString()}.
              </span>
            )}
            {automation && dirty && !missing && (
              <span className="text-xs text-amber-700 dark:text-amber-300">Unsaved changes.</span>
            )}
            {dirty && missing && <span className="text-xs text-amber-700 dark:text-amber-300">{missing}</span>}
            <span className="text-muted-foreground text-xs">
              {def.trigger.kind === "digest"
                ? automation
                  ? "Changing its objects, metrics or segments starts again from today's values."
                  : "Its first digest is sent at once with today's values; later ones tell what changed. Check now is on its page once it's created."
                : automation
                  ? "Changing what it follows starts again from how things are now."
                  : "Its first check only takes note of how things are: what happens later fires it. Check now is on its page once it's created."}
            </span>
          </div>
        </div>
      </CardContent>
    </Card>
  )
}

/** An insight digest's settings: its metrics, its segments and what counts as standing out */
function DigestSettings({
  type,
  set,
  byName,
  value,
  onChange,
}: {
  type: PublishedType
  set: ObjectSetDef
  byName: Map<string, PublishedType>
  value: GuardDigest
  onChange: (d: GuardDigest) => void
}) {
  const options = [
    { name: "", label: `Count of ${type.plural || type.api_name}`, hint: "" },
    ...(type.metrics ?? []).map((m) => ({ name: m.api_name, label: m.label || m.api_name, hint: m.description ?? "" })),
  ]
  const segments = groupChoices(set, byName).filter((g) => !g.date)
  const toggle = (name: string, on: boolean) =>
    onChange({ ...value, measures: on ? [...value.measures, name] : value.measures.filter((x) => x !== name) })
  return (
    <div className="grid gap-3">
      <div className="grid gap-1.5 text-sm">
        <span className="font-medium">Metrics</span>
        <div className="flex flex-wrap gap-x-4 gap-y-1.5">
          {options.map((o) => (
            <label key={o.name || "count"} className="flex items-center gap-1.5" title={o.hint}>
              <input
                type="checkbox"
                className="accent-violet-600"
                checked={value.measures.includes(o.name)}
                disabled={!value.measures.includes(o.name) && value.measures.length >= 5}
                onChange={(e) => toggle(o.name, e.target.checked)}
              />
              {o.label}
            </label>
          ))}
        </div>
        <span className="text-muted-foreground text-xs">
          Up to 5. {type.api_name}&apos;s metrics are defined in the Object Model wizard&apos;s Metrics step
          {!(type.metrics ?? []).length && <> (it has none yet)</>}.
        </span>
      </div>
      <div className="grid gap-3 @xl/main:grid-cols-2">
        <Field label="Per segment" hint="Changes and outliers are looked for in each segment too, as well as in total.">
          <select
            className={selectClass}
            value={value.segment_by}
            onChange={(e) => onChange({ ...value, segment_by: e.target.value })}
          >
            <option value="">No segments: totals only</option>
            {segments.map((g) => (
              <option key={g.value} value={g.value}>
                {g.label}
              </option>
            ))}
          </select>
        </Field>
        <Field label="Stands out from a change of" hint="In percent, up or down, since the last digest.">
          <div className="flex items-center gap-2">
            <Input
              type="number"
              min={1}
              max={1000}
              className="w-24"
              value={value.threshold}
              onChange={(e) =>
                onChange({ ...value, threshold: Math.max(1, Math.min(1000, Number(e.target.value) || 1)) })
              }
            />
            <span className="text-muted-foreground text-sm">%</span>
          </div>
        </Field>
      </div>
      <label className="flex items-center gap-2 text-sm">
        <Switch checked={value.ai_summary} onCheckedChange={(ai_summary) => onChange({ ...value, ai_summary })} />
        AI Assist writes a short summary
        <span className="text-muted-foreground text-xs">
          {type.ai
            ? "(only the digest's numbers go to Claude, never objects)"
            : `(${type.api_name} isn't open to AI Assist: the digest lists what stands out without one)`}
        </span>
      </label>
      <label className="flex items-center gap-2 text-sm">
        <Switch checked={value.always} onCheckedChange={(always) => onChange({ ...value, always })} />
        Send it even when nothing stands out
      </label>
    </div>
  )
}

function Field({ label, hint, children }: { label: string; hint?: string; children: React.ReactNode }) {
  return (
    <label className="grid gap-1.5 text-sm">
      <span className="font-medium">{label}</span>
      {children}
      {hint && <span className="text-muted-foreground text-xs">{hint}</span>}
    </label>
  )
}

function Section({
  icon,
  title,
  on,
  onToggle,
  children,
}: {
  icon: React.ReactNode
  title: string
  on?: boolean
  onToggle?: (on: boolean) => void
  children: React.ReactNode
}) {
  return (
    <section className="grid gap-3 rounded-md border p-3">
      <div className="flex items-center gap-2 text-sm font-medium">
        {icon}
        <span className="flex-1">{title}</span>
        {onToggle && <Switch checked={!!on} onCheckedChange={onToggle} aria-label={title} />}
      </div>
      {(on ?? true) && children}
    </section>
  )
}

function NotifySettings({
  value,
  channels,
  digest = false,
  onChange,
}: {
  value: NonNullable<AutomationDef["notify"]>
  channels: AutomationChannel[]
  digest?: boolean
  onChange: (v: NonNullable<AutomationDef["notify"]>) => void
}) {
  return (
    <div className="grid gap-3">
      {channels.length === 0 ? (
        <p className="text-muted-foreground text-sm">
          No channels yet: an admin adds them in Settings & Management → Notifications. Until then the alert is only
          recorded.
        </p>
      ) : (
        <div className="grid gap-1 text-sm">
          <span className="font-medium">Channels</span>
          {channels.map((c) => (
            <label key={c.id} className="flex items-center gap-2">
              <input
                type="checkbox"
                className="size-4 accent-violet-500"
                checked={value.channels.includes(c.id)}
                onChange={(e) =>
                  onChange({
                    ...value,
                    channels: e.target.checked ? [...value.channels, c.id] : value.channels.filter((x) => x !== c.id),
                  })
                }
              />
              {c.name} <span className="text-muted-foreground text-xs">{c.kind}</span>
            </label>
          ))}
          <span className="text-muted-foreground text-xs">None ticked: every channel, including ones added later.</span>
        </div>
      )}
      <div className="grid items-start gap-3 @xl/main:grid-cols-[10rem_minmax(0,1fr)]">
        <Field label="Severity">
          <select
            className={selectClass}
            value={value.severity}
            onChange={(e) => onChange({ ...value, severity: e.target.value as typeof value.severity })}
          >
            <option value="info">Info</option>
            <option value="warning">Warning</option>
            <option value="critical">Critical</option>
          </select>
        </Field>
        <Field
          label="Message"
          hint={
            digest
              ? "Sent with the digest: its summary, what stands out and today's values."
              : "Sent with how many objects it is about and their titles, or the number that crossed its line (sensitive values never)."
          }
        >
          <Textarea
            rows={2}
            maxLength={1000}
            value={value.message}
            onChange={(e) => onChange({ ...value, message: e.target.value })}
          />
        </Field>
      </div>
    </div>
  )
}

const TRIGGER_BADGE: Partial<Record<GuardTrigger, string>> = {
  leaves_set: "leaves",
  changes: "changes",
  threshold: "threshold",
  digest: "digest",
}

const TRIGGER_TITLE: Record<GuardTrigger, string> = {
  enters_set: "When objects enter",
  leaves_set: "When objects leave",
  changes: "When objects change in",
  threshold: "When a number crosses a line, over",
  digest: "A digest of",
}

/** The properties whose new values fire a guard on changes */
function WatchSettings({
  type,
  value,
  onChange,
}: {
  type: PublishedType
  value: string[]
  onChange: (v: string[]) => void
}) {
  const props = type.properties.filter((p) => p.api_name !== type.primary_key && !p.sensitive)
  return (
    <div className="grid gap-1.5 text-sm">
      <span className="font-medium">Watch</span>
      <div className="flex flex-wrap gap-x-4 gap-y-1.5">
        {props.map((p) => (
          <label key={p.api_name} className="flex items-center gap-1.5" title={p.description}>
            <input
              type="checkbox"
              className="accent-violet-600"
              checked={value.includes(p.api_name)}
              disabled={!value.includes(p.api_name) && value.length >= 10}
              onChange={(e) =>
                onChange(e.target.checked ? [...value, p.api_name] : value.filter((x) => x !== p.api_name))
              }
            />
            {p.label || p.api_name}
          </label>
        ))}
      </div>
      <span className="text-muted-foreground text-xs">
        Up to 10. An object of the set fires it when one of these has another value than at the last check, changed by a
        pipeline or an action (but not by this guard&apos;s own). Sensitive properties can&apos;t be watched.
      </span>
    </div>
  )
}

/** The number of a threshold, and the line it crosses */
function ThresholdSettings({
  type,
  value,
  onChange,
}: {
  type: PublishedType
  value: GuardThreshold
  onChange: (v: GuardThreshold) => void
}) {
  const metric = type.metrics?.find((m) => m.api_name === value.measure)
  // kept as typed, so a minus or a decimal point can be written; only a whole number reaches the guard
  const [text, setText] = useState(String(value.value))
  return (
    <div className="grid gap-3 @xl/main:grid-cols-3">
      <Field label="Number">
        <select
          className={selectClass}
          value={value.measure}
          onChange={(e) => onChange({ ...value, measure: e.target.value })}
        >
          <option value="">Count of {type.plural || type.api_name}</option>
          {(type.metrics ?? []).map((m) => (
            <option key={m.api_name} value={m.api_name}>
              {m.label || m.api_name}
            </option>
          ))}
        </select>
      </Field>
      <Field label="Gets">
        <select
          className={selectClass}
          value={value.op}
          onChange={(e) => onChange({ ...value, op: e.target.value as GuardThreshold["op"] })}
        >
          <option value="gt">above</option>
          <option value="gte">to at least</option>
          <option value="lt">below</option>
          <option value="lte">to at most</option>
        </select>
      </Field>
      <Field
        label={metric?.format === "percent" ? "Line (percent)" : "Line"}
        hint="It fires when the number gets past it, not at every check it stays there."
      >
        <Input
          type="number"
          step="any"
          value={text}
          onChange={(e) => {
            setText(e.target.value)
            if (e.target.value.trim() && Number.isFinite(Number(e.target.value)))
              onChange({ ...value, value: Number(e.target.value) })
          }}
        />
      </Field>
    </div>
  )
}

function ActionSettings({
  type,
  trigger,
  value,
  onChange,
}: {
  type: PublishedType
  trigger: GuardTrigger
  value: NonNullable<AutomationDef["action"]>
  onChange: (v: NonNullable<AutomationDef["action"]>) => void
}) {
  const fns = useObjectFunctions(type.api_name)
  const modules = useFunctions()
  const actions = myActions(type)
  const functions = (fns.data ?? []).filter((f) => f.kind === "action" && f.on === type.api_name && f.can_run)
  const choice = `${value.kind}:${value.name}`
  const action = value.kind === "action" ? actions.find((a) => a.api_name === value.name) : undefined
  const fn = value.kind === "function" ? functions.find((f) => f.name === value.name) : undefined
  const fields: { key: string; label: string; choices?: string[]; required?: boolean }[] = action?.link
    ? [{ key: "to", label: `Key of the object to ${action.kind}`, required: true }]
    : action
      ? action.parameters.map((p) => ({
          key: p.property,
          label: p.label || p.property,
          choices: p.choices,
          required: p.required,
        }))
      : fn
        ? Object.keys(fn.params).map((k) => ({ key: k, label: `${k} (${fn.params[k]})` }))
        : []
  const setValue = (k: string, v: string) => onChange({ ...value, values: { ...value.values, [k]: v } })
  return (
    <div className="grid gap-3">
      <Field
        label={`On each ${type.api_name} that ${{ enters_set: "enters", leaves_set: "leaves", changes: "changes" }[trigger as string]}`}
        hint="Runs as you, with your access when it runs. At most 100 objects per check."
      >
        <select
          className={selectClass}
          value={value.name ? choice : ""}
          onChange={(e) => {
            const [kind, ...rest] = e.target.value.split(":")
            onChange({ ...value, kind: kind as "action" | "function", name: rest.join(":"), values: {} })
          }}
        >
          <option value="" disabled>
            Choose an action
          </option>
          {actions.length > 0 && (
            <optgroup label="Actions">
              {actions.map((a) => (
                <option key={a.api_name} value={`action:${a.api_name}`}>
                  {a.label || a.api_name}
                </option>
              ))}
            </optgroup>
          )}
          {functions.length > 0 && (
            <optgroup label="Action functions">
              {functions.map((f) => (
                <option key={f.name} value={`function:${f.name}`}>
                  ƒ {f.label || f.name}
                </option>
              ))}
            </optgroup>
          )}
        </select>
      </Field>
      {!actions.length && !functions.length && (
        <p className="text-muted-foreground text-sm">{type.api_name} has no action you may run.</p>
      )}
      <div className="text-muted-foreground flex flex-wrap items-center gap-x-4 gap-y-1 text-xs">
        <span>Opens in a new tab; this list updates when you come back.</span>
        <a
          href={`${import.meta.env.BASE_URL}ontology/${encodeURIComponent(type.api_name)}?step=actions`}
          target="_blank"
          rel="noopener"
          className="text-primary inline-flex items-center gap-1 hover:underline"
        >
          <Plus className="size-3" /> New action on {type.api_name}
        </a>
        {modules.data?.admin && (
          <a
            href={`${import.meta.env.BASE_URL}functions?new=${encodeURIComponent(type.api_name)}`}
            target="_blank"
            rel="noopener"
            className="text-primary inline-flex items-center gap-1 hover:underline"
          >
            <Plus className="size-3" /> New action function
          </a>
        )}
      </div>
      {fields.map((f) => (
        <Field key={f.key} label={f.label + (f.required ? " *" : "")}>
          {f.choices?.length ? (
            <select
              className={selectClass}
              value={String(value.values[f.key] ?? "")}
              onChange={(e) => setValue(f.key, e.target.value)}
            >
              <option value="">—</option>
              {f.choices.map((c) => (
                <option key={c} value={c}>
                  {c}
                </option>
              ))}
            </select>
          ) : (
            <Input value={String(value.values[f.key] ?? "")} onChange={(e) => setValue(f.key, e.target.value)} />
          )}
        </Field>
      ))}
      {value.name && (
        <Field label="Reason" hint="Recorded with each edit; empty: “Entity Guard “name””.">
          <Input
            value={value.reason}
            maxLength={500}
            onChange={(e) => onChange({ ...value, reason: e.target.value })}
          />
        </Field>
      )}
    </div>
  )
}
