import { useEffect, useMemo, useState } from "react"
import { Link, useNavigate, useSearchParams } from "react-router"
import {
  AlarmClock,
  CalendarRange,
  CheckCircle2,
  ChevronDown,
  ChevronRight,
  Database,
  ListChecks,
  Loader2,
  Pencil,
  Play,
  Plug,
  RotateCcw,
  Plus,
  RadioTower,
  Cloud,
  RefreshCw,
  Square,
  Trash2,
  X,
  XCircle,
  Download,
  Workflow,
} from "lucide-react"

import { DbIcon } from "@/components/db-icon"
import { FileUploadIngestion } from "@/components/file-upload"
import { FlowIngestion } from "@/components/flow-ingestion"
import { Tabs, TabsContent, TabsList, TabsTrigger } from "@prooflix/ui/components/ui/tabs"
import { FolderIngestion } from "@/components/folder-ingestion"
import {
  INGESTION_METHODS,
  MethodPicker,
  MethodState,
  MethodTitle,
  Step,
  methodDescription,
  type IngestionMethod,
} from "@/components/ingestion-steps"
import { METHOD_OF_JOB, METHOD_TITLE, useMethodActivity, type MethodActivity } from "@/components/ingestion-activity"
import { ErrorAlert } from "@prooflix/ui/app/error-alert"
import { Pager } from "@prooflix/ui/components/pager"
import { activeRunsByPipeline, useJustRan } from "@/components/running-badge"
import { PageHeader } from "@prooflix/ui/app/page-header"
import { StatusBadge } from "@/components/status-badge"
import { StopButton } from "@/components/stop-button"
import { TriggerFields, useTrigger } from "@/components/trigger-card"
import { Badge } from "@prooflix/ui/components/ui/badge"
import { Button } from "@prooflix/ui/components/ui/button"
import { Card, CardContent, CardHeader, CardTitle } from "@prooflix/ui/components/ui/card"
import { Input } from "@prooflix/ui/components/ui/input"
import { Skeleton } from "@prooflix/ui/components/ui/skeleton"
import { Table, TableBody, TableCell, TableHead, TableHeader, TableRow } from "@prooflix/ui/components/ui/table"
import { useMutation, useQueryClient } from "@tanstack/react-query"
import {
  api,
  useDbConnections,
  useDbKinds,
  useDeleteDbConnection,
  useDeleteIngestionJob,
  useFlows,
  useIngestionJobs,
  useIngestionMethods,
  usePipelines,
  useRuns,
  useSqlTables,
  useSaveDbConnection,
  useSaveIngestionJob,
  useSourceTables,
  useAuthStatus,
  useCdcCheck,
  useKafkaTopics,
  useStorageFolders,
  useCancelRun,
} from "@/lib/api"
import { describeCron } from "@/lib/schedule"
import { Switch } from "@prooflix/ui/components/ui/switch"
import type { DbConnection, DbKind, IngestionJob, JobMethod, JobTable, Run, SourceTable } from "@/lib/types"
import { TERMINAL_STATUSES } from "@/lib/types"
import { usePagination } from "@prooflix/ui/lib/use-pagination"
import { cn, formatDateTime } from "@/lib/utils"

const selectClass =
  "border-input bg-background h-9 rounded-md border px-2 text-sm shadow-xs outline-none focus-visible:ring-[3px] focus-visible:ring-ring/50"
const NEW = "\u0000new"

const isMethod = (v: string | null): v is IngestionMethod => INGESTION_METHODS.includes(v as IngestionMethod)

/**
 * How data reaches bronze, in two screens: the menu of methods (wide cards with their state and figures) and,
 * once one is chosen, that method's own screen with its steps and a Back button to the menu. The method is in
 * the address (?method=), so the browser's Back works too.
 */
export function IngestionPage() {
  const [params, setParams] = useSearchParams()
  const fromUrl = params.get("method")
  const method: IngestionMethod | null = isMethod(fromUrl) ? fromUrl : null
  const choose = (m: IngestionMethod) => setParams({ method: m })
  // the menu's two tabs: the sources (the method cards) and the flows (?view=flows)
  const view = params.get("view") === "flows" ? "flows" : "sources"
  const showView = (v: string) => setParams(v === "flows" ? { view: "flows" } : {})
  // the old address of the flows, when they were a method card
  useEffect(() => {
    if (fromUrl === "flow")
      setParams({ view: "flows", ...(params.get("flow") ? { flow: params.get("flow")! } : {}) }, { replace: true })
  }, [fromUrl, params, setParams])
  const flows = useFlows()
  const usedBy: Partial<Record<IngestionMethod, number>> = {}
  for (const f of flows.data ?? []) {
    const cards = new Set(f.steps.flatMap((st) => (st.kind === "ingest" ? [METHOD_OF_JOB[st.method]] : [])))
    for (const c of cards) usedBy[c] = (usedBy[c] ?? 0) + 1
  }
  useEffect(() => {
    window.scrollTo({ top: 0 }) // (it returns a promise in some browsers: not a cleanup)
  }, [method])
  const activity = useMethodActivity()
  const methods = useIngestionMethods()
  const running = Object.fromEntries(INGESTION_METHODS.map((m) => [m, activity[m].active.length]))
  const sourcesRunning = Object.values(running).reduce((a, b) => a + b, 0)
  const toggle = (m: IngestionMethod, labelled: boolean) => (
    <MethodToggle method={m} activity={activity[m]} labelled={labelled} />
  )

  if (method)
    return (
      <div>
        <PageHeader
          back={{ to: "/ingestion", label: "Back to ingestion" }}
          title={<MethodTitle method={method} going={running[method]} />}
          description={methodDescription(method)}
          actions={
            <div className="flex items-center gap-2">
              <MethodState stats={methods.data?.find((s) => s.method === method)} going={running[method]} />
              {toggle(method, true)}
            </div>
          }
        />
        {method === "database" && <JobsIngestion key="query" mode="query" />}
        {method === "folder" && <FolderIngestion />}
        {method === "cdc" && <JobsIngestion key="cdc" mode="cdc" />}
        {method === "kafka" && <JobsIngestion key="stream" mode="stream" />}
        {method === "cloud" && <JobsIngestion key="files" mode="files" />}
        {method === "upload" && <FileUploadIngestion />}
      </div>
    )

  // the cards fill the rest of the screen's height
  return (
    <div className="flex h-full flex-col">
      <PageHeader
        title="Ingestion"
        description="Bring data into the bronze layer: copy tables directly from a database, read the files that arrive in a shared folder, capture a database's changes from its log, or read Kafka topics. Flows chain an ingestion with the steps that follow it."
      />
      <Tabs value={view} onValueChange={showView} className="flex flex-1 flex-col gap-4">
        <TabsList className="grid h-auto w-full grid-cols-2 gap-2 bg-transparent p-0 sm:w-fit sm:grid-cols-[repeat(2,minmax(15rem,auto))]">
          <ViewTab
            value="sources"
            icon={Download}
            title="Sources"
            count={INGESTION_METHODS.length}
            note={sourcesRunning ? `${sourcesRunning} running now` : "Where the data comes from"}
            live={sourcesRunning > 0}
            tone="bg-sky-500/12 text-sky-700 dark:text-sky-300"
            bar="bg-sky-500"
          />
          <ViewTab
            value="flows"
            icon={Workflow}
            title="Flows"
            count={flows.data?.length}
            note="Ingest, then your code and pipelines"
            tone="bg-indigo-500/12 text-indigo-700 dark:text-indigo-300"
            bar="bg-indigo-500"
          />
        </TabsList>
        <TabsContent value="sources" className="flex flex-1 flex-col gap-6">
          <MethodPicker onChange={choose} running={running} stats={methods.data} action={toggle} usedBy={usedBy} />
          <p className="text-muted-foreground text-center text-sm">
            The methods can be used side by side; each one's settings open on their own screen.
          </p>
        </TabsContent>
        <TabsContent value="flows">
          <FlowIngestion />
        </TabsContent>
      </Tabs>
    </div>
  )
}

/** One of the Ingestion menu's two tabs: its icon in its colour, name, count and a line about it. */
function ViewTab({
  value,
  icon: Icon,
  title,
  count,
  note,
  live,
  tone,
  bar,
}: {
  value: string
  icon: typeof Download
  title: string
  count?: number
  note: string
  live?: boolean
  tone: string
  bar: string
}) {
  return (
    <TabsTrigger
      value={value}
      className={cn(
        "group bg-card/40 text-muted-foreground relative h-auto justify-start gap-3 overflow-hidden rounded-xl border px-3.5 py-2.5 text-left font-normal shadow-none transition-all",
        "hover:bg-accent/60 hover:text-foreground",
        "data-[state=active]:bg-card data-[state=active]:text-foreground data-[state=active]:border-foreground/15 data-[state=active]:shadow-md",
        "dark:data-[state=active]:bg-card",
      )}
    >
      <span
        className={cn(
          "relative flex size-9 shrink-0 items-center justify-center rounded-lg opacity-70 transition-opacity group-data-[state=active]:opacity-100",
          tone,
        )}
      >
        <Icon className="size-4.5" />
        {live && (
          <span className="absolute -top-0.5 -right-0.5 flex size-2.5">
            <span className="bg-status-running absolute inline-flex size-full animate-ping rounded-full opacity-60" />
            <span className="bg-status-running relative inline-flex size-2.5 rounded-full" />
          </span>
        )}
      </span>
      <span className="grid min-w-0 gap-0.5">
        <span className="flex items-center gap-2 text-sm font-semibold">
          {title}
          {count !== undefined && (
            <span className="bg-muted text-muted-foreground group-data-[state=active]:bg-foreground group-data-[state=active]:text-background rounded-full px-1.5 py-px text-[11px] font-medium tabular-nums transition-colors">
              {count}
            </span>
          )}
        </span>
        <span className="text-muted-foreground truncate text-xs">{note}</span>
      </span>
      <span
        aria-hidden
        className={cn(
          "absolute inset-x-3 bottom-0 h-0.5 scale-x-0 rounded-full transition-transform group-data-[state=active]:scale-x-100",
          bar,
        )}
      />
    </TabsTrigger>
  )
}

/** A method card's corner: Stop its running ingestions, or Start all of them (each one not running yet). */
function MethodToggle({
  method,
  activity,
  labelled,
}: {
  method: IngestionMethod
  activity: MethodActivity
  /** a text button (Run, Stop) instead of an icon */
  labelled?: boolean
}) {
  const qc = useQueryClient()
  const cancel = useCancelRun()
  const [pending, setPending] = useState(false)
  const [error, setError] = useState<string | null>(null)
  const { active, startable } = activity
  const title = METHOD_TITLE[method]
  const n = (k: number) => `${k} ingestion${k === 1 ? "" : "s"}`

  const stop = async () => {
    if (!window.confirm(`Stop ${n(active.length)} of ${title}? Continuous jobs stay stopped until started again.`))
      return
    setPending(true)
    setError(null)
    const results = await Promise.allSettled(active.map((r) => cancel.mutateAsync(r.id)))
    setPending(false)
    void qc.invalidateQueries({ queryKey: ["ingestion", "methods"] })
    const failed = results.filter((r) => r.status === "rejected").length
    if (failed) setError(`${failed} could not be stopped`)
  }
  const start = async () => {
    if (!window.confirm(`Start ${n(startable.length)} of ${title} now?\n\n${startable.map((s) => s.id).join("\n")}`))
      return
    setPending(true)
    setError(null)
    const results = await Promise.allSettled(startable.map((s) => s.start()))
    setPending(false)
    void qc.invalidateQueries({ queryKey: ["runs"] })
    void qc.invalidateQueries({ queryKey: ["ingestion", "methods"] })
    const failed = results
      .map((r, i) => (r.status === "rejected" ? `${startable[i].id}: ${(r.reason as Error).message}` : null))
      .filter(Boolean)
    if (failed.length) setError(`Not started: ${failed.join("; ")}`)
  }

  const on = active.length > 0
  const label = on
    ? `Stop ${n(active.length)} of ${title}`
    : startable.length
      ? `Start ${n(startable.length)} of ${title}`
      : `${title}: no ingestion to start`
  const icon = pending ? <Loader2 className="animate-spin" /> : on ? <Square className="fill-current" /> : <Play />
  if (labelled)
    return (
      <Button
        size="sm"
        variant="outline"
        onClick={on ? stop : start}
        disabled={pending || (!on && !startable.length)}
        aria-label={label}
        aria-pressed={on}
        title={error ? `${label}. ${error}` : label}
        className={cn(
          "h-7 px-2.5 text-xs",
          on && "text-destructive hover:text-destructive",
          error && "border-destructive",
        )}
      >
        {icon}
        {on ? (active.length > 1 ? "Stop all" : "Stop") : startable.length > 1 ? "Run all" : "Run"}
      </Button>
    )
  return (
    <Button
      size="icon"
      variant="outline"
      onClick={on ? stop : start}
      disabled={pending || (!on && !startable.length)}
      aria-label={label}
      aria-pressed={on}
      title={error ? `${label}. ${error}` : label}
      className={cn("size-8", on && "text-destructive hover:text-destructive", error && "border-destructive")}
    >
      {icon}
    </Button>
  )
}

/** The job methods that read a connection (File upload has its own steps, in file-upload.tsx). */
type ConnectionMethod = Exclude<JobMethod, "upload">

/** What each job method's steps say. */
const MODE_TEXT: Record<
  ConnectionMethod,
  { connect: string; connectText: string; choose: string; chooseText: string; runText: string; newJob: string }
> = {
  query: {
    connect: "Connect to the database",
    connectText:
      "Add a connection to Oracle, SQL Server, MySQL or PostgreSQL and test it. Its password is kept as a secret.",
    choose: "Choose the tables",
    chooseText:
      "An ingestion job copies tables of one connection: choose the tables, their columns and the column that tells which rows are new.",
    runText:
      "Run a job now, give it a schedule (its pencil), ingest only the rows between two dates, or reset it to copy again from its start date.",
    newJob: "New ingestion job",
  },
  cdc: {
    connect: "Connect to the database",
    connectText:
      "Add a connection to MySQL, PostgreSQL or SQL Server. Change data capture reads the database's change log, the way a replica does.",
    choose: "Choose the tables",
    chooseText:
      "A CDC job captures tables of one connection. Its first run copies each table (a snapshot); each run after it applies the inserts, updates and deletes logged since, by the table's key.",
    runText:
      "Run a job now or give it a schedule: run it more often than the database removes its log. Reset takes a new snapshot of every table.",
    newJob: "New CDC job",
  },
  files: {
    connect: "Connect to the storage",
    connectText:
      "Add a connection to a bucket or container: Amazon S3 (or S3-compatible such as MinIO), Azure Blob / ADLS, or Google Cloud Storage, and test it. Its key is kept as a secret.",
    choose: "Choose the folders",
    chooseText:
      "A Cloud storage job reads folders of one bucket, each into its bronze table (one folder per table, like the shared folder): CSV, JSON, Parquet or Avro files.",
    runText:
      "Each run reads the files not read yet and stops, or runs continuously. Run it now or give it a schedule; Reset reads every file again.",
    newJob: "New Cloud storage job",
  },
  stream: {
    connect: "Connect to Kafka",
    connectText: "Add a connection to a Kafka cluster (one bootstrap server) and test it.",
    choose: "Choose the topics",
    chooseText:
      "A Kafka job reads topics of one connection, each into its bronze table: JSON messages become columns, other messages are kept as text.",
    runText:
      "Each run reads the messages not read yet and stops. Run it now or give it a schedule; Reset reads the topics again from the start.",
    newJob: "New Kafka job",
  },
}

/** Whether a connection's type serves a job method: Kafka for streams, a database with a readable log for CDC. */
function fitsMode(kind: DbKind | undefined, mode: JobMethod) {
  if (!kind) return false
  if (mode === "stream") return kind.family === "stream"
  if (mode === "files") return kind.family === "storage"
  return kind.family === "database" && (mode === "query" || kind.cdc)
}

/**
 * Ingestion jobs of one method (by watermark, Database CDC or Kafka), by hand or on a cron schedule:
 * connect, (for CDC) prepare the database, choose, run.
 */
function JobsIngestion({ mode }: { mode: ConnectionMethod }) {
  const text = MODE_TEXT[mode]
  const [editingConnection, setEditingConnection] = useState<string | null>(null)
  const [editingJob, setEditingJob] = useState<string | null>(null)
  // a new Kafka job opened from a connection's "Choose topics": that connection is chosen in it
  const [jobConnection, setJobConnection] = useState<string | null>(null)
  const chooseTopics = (connection: string) => {
    setJobConnection(connection)
    setEditingJob(`${NEW}:${connection}`)
    setTimeout(() => document.getElementById("job-editor")?.scrollIntoView({ behavior: "smooth", block: "start" }), 50)
  }
  const jobs = useIngestionJobs()
  const allConnections = useDbConnections()
  const kinds = useDbKinds()
  const usable = (allConnections.data ?? []).filter((c) =>
    fitsMode(
      kinds.data?.find((k) => k.kind === c.kind),
      mode,
    ),
  )
  const connections = { ...allConnections, data: allConnections.data && kinds.data ? usable : undefined }
  const kindOf = (name: string | null) => allConnections.data?.find((c) => c.name === name)?.kind ?? ""
  const modeJobs = useMemo(
    () => (jobs.data?.jobs ?? []).filter((j) => (j.method ?? "query") === mode),
    [jobs.data, mode],
  )
  const pager = usePagination(jobs.data ? modeJobs : undefined, 10)
  // every job's runs that are going, to skip them in Run all
  const runs = useRuns({ rootOnly: true, limit: 200 })
  const active = useMemo(() => activeRunsByPipeline(runs.data), [runs.data])
  // jobs ticked to run together (on any page)
  const [selected, setSelected] = useState<Set<string>>(new Set())
  const allJobs = modeJobs
  const selectable = allJobs.filter((j) => !j.errors.length)
  const chosen = allJobs.filter((j) => selected.has(j.id))
  const allChosen = selectable.length > 0 && selectable.every((j) => selected.has(j.id))
  // jobs the date range panel will run (null: closed)
  const [rangeFor, setRangeFor] = useState<string[] | null>(null)
  const toggle = (id: string) =>
    setSelected((prev) => {
      const next = new Set(prev)
      if (next.has(id)) next.delete(id)
      else next.add(id)
      return next
    })

  const jobCount = modeJobs.length
  const step = mode === "cdc" ? 1 : 0 // CDC has a "Prepare the database" step
  return (
    <div className="grid">
      <Step n={1} title={text.connect} description={text.connectText} done={!!connections.data?.length}>
        <ConnectionsCard
          mode={mode}
          editing={editingConnection}
          setEditing={setEditingConnection}
          onChooseTopics={mode === "stream" ? chooseTopics : undefined}
        />
      </Step>

      {mode === "cdc" && (
        <Step
          n={2}
          title="Prepare the database"
          description="The database must log whole rows and let the connection's user read the log. Check each connection; a database administrator runs the fixes shown."
          done={false}
        >
          {!connections.data?.length ? (
            <p className="text-muted-foreground text-sm">
              Add a MySQL, PostgreSQL or SQL Server connection first (step 1).
            </p>
          ) : (
            <div className="grid gap-2">
              {connections.data.map((c) => (
                <CdcReadiness key={c.name} connection={c} />
              ))}
            </div>
          )}
        </Step>
      )}

      <Step n={2 + step} title={text.choose} description={text.chooseText} done={jobCount > 0}>
        <div className="flex flex-wrap items-center gap-3">
          <Button
            onClick={() => {
              setJobConnection(null)
              setEditingJob(NEW)
            }}
            disabled={!connections.data?.length || editingJob !== null}
          >
            <Plus /> {text.newJob}
          </Button>
          <span className="text-muted-foreground text-sm">
            {!connections.data?.length
              ? `Add a ${mode === "stream" ? "Kafka" : mode === "cdc" ? "MySQL, PostgreSQL or SQL Server" : mode === "files" ? "storage" : ""} connection first (step 1).`
              : jobCount
                ? `${jobCount} job${jobCount === 1 ? "" : "s"} so far; edit one with its pencil below.`
                : "No jobs yet."}
          </span>
        </div>
        {editingJob !== null &&
          (mode === "files" ? (
            <FilesJobEditor
              key={editingJob}
              job={editingJob === NEW ? null : (modeJobs.find((j) => j.id === editingJob) ?? null)}
              connections={connections.data ?? []}
              onDone={() => setEditingJob(null)}
            />
          ) : mode === "stream" ? (
            <div id="job-editor" className="scroll-mt-16">
              <KafkaJobEditor
                key={editingJob}
                job={editingJob.startsWith(NEW) ? null : (modeJobs.find((j) => j.id === editingJob) ?? null)}
                connections={connections.data ?? []}
                initialConnection={editingJob.startsWith(NEW) ? jobConnection : null}
                onDone={() => {
                  setEditingJob(null)
                  setJobConnection(null)
                }}
              />
            </div>
          ) : (
            <JobEditor
              key={editingJob}
              mode={mode}
              job={editingJob === NEW ? null : (modeJobs.find((j) => j.id === editingJob) ?? null)}
              connections={connections.data ?? []}
              onDone={() => setEditingJob(null)}
            />
          ))}
      </Step>

      <Step n={3 + step} title="Run or schedule the jobs" description={text.runText} last>
        <Card className="gap-0 overflow-hidden py-0">
          <CardHeader className="flex flex-row items-center gap-3 border-b px-4 py-3">
            <CardTitle className="flex-1 text-base">Ingestion jobs</CardTitle>
            {chosen.length > 0 && (
              <>
                <span className="text-muted-foreground text-sm">{chosen.length} selected</span>
                <Button variant="ghost" size="sm" onClick={() => setSelected(new Set())}>
                  Clear
                </Button>
                <RunJobsButton jobs={chosen} active={active} label="Run selected" />
              </>
            )}
            {allJobs.length > 0 && (mode === "query" || mode === "cdc") && (
              <Button
                size="sm"
                variant="outline"
                onClick={() => setRangeFor((chosen.length ? chosen : selectable).map((j) => j.id))}
                title={
                  mode === "cdc"
                    ? "Replay the change log between two dates, filling in what bronze is missing"
                    : "Ingest only the rows between two dates, replacing them in bronze"
                }
              >
                <CalendarRange /> Ingest dates ({chosen.length ? chosen.length : "all"})
              </Button>
            )}
            <RunJobsButton
              jobs={allJobs}
              active={active}
              label="Run all"
              variant={chosen.length ? "outline" : "default"}
            />
          </CardHeader>
          {jobs.error && (
            <div className="p-4">
              <ErrorAlert error={jobs.error} />
            </div>
          )}
          {rangeFor && (
            <DateRangePanel
              key={rangeFor.join(",")}
              jobs={allJobs.filter((j) => rangeFor.includes(j.id))}
              active={active}
              kindOf={kindOf}
              onClose={() => setRangeFor(null)}
            />
          )}
          {jobs.data && !jobs.data.task_ready && (
            <div className="p-4">
              <ErrorAlert
                title="This workspace can't run ingestion jobs"
                error={
                  new Error(
                    `It has no ${jobs.data.task_module} (the workspace's Spark runtime, which the ingestion task uses).`,
                  )
                }
              />
            </div>
          )}
          {jobs.isLoading ? (
            <Skeleton className="m-4 h-20" />
          ) : !modeJobs.length ? (
            <p className="text-muted-foreground p-4 text-sm">
              No jobs of this method yet.{" "}
              {connections.data?.length ? `Click ${text.newJob} to start one.` : "Add a connection first."}
            </p>
          ) : (
            <Table>
              <TableHeader>
                <TableRow>
                  <TableHead className="w-10">
                    <input
                      type="checkbox"
                      aria-label="Select all ingestion jobs"
                      title="Select every job (all pages)"
                      className="accent-primary size-4"
                      checked={allChosen}
                      ref={(el) => {
                        if (el) el.indeterminate = chosen.length > 0 && !allChosen
                      }}
                      onChange={() => setSelected(allChosen ? new Set() : new Set(selectable.map((j) => j.id)))}
                    />
                  </TableHead>
                  <TableHead>Job</TableHead>
                  <TableHead>Connection</TableHead>
                  <TableHead>{mode === "stream" ? "Topics" : mode === "files" ? "Folders" : "Tables"}</TableHead>
                  <TableHead>Trigger</TableHead>
                  <TableHead>Last run</TableHead>
                  <TableHead className="w-0" />
                </TableRow>
              </TableHeader>
              <TableBody>
                {pager.items.map((j) => (
                  <JobRow
                    selected={selected.has(j.id)}
                    onToggle={() => toggle(j.id)}
                    onDates={() => setRangeFor([j.id])}
                    key={j.id}
                    job={j}
                    mode={mode}
                    kind={kindOf(j.connection)}
                    onEdit={() => setEditingJob(j.id)}
                    editing={editingJob === j.id}
                  />
                ))}
              </TableBody>
            </Table>
          )}
          {!!modeJobs.length && (
            <div className="px-2 pb-2">
              <Pager pagination={pager} label="jobs" />
            </div>
          )}
        </Card>
      </Step>
    </div>
  )
}

// ------------------------------------------------------------ jobs
/** Runs jobs for the rows between two chosen dates only (both days included). */
function DateRangePanel({
  jobs,
  active,
  kindOf,
  onClose,
}: {
  jobs: IngestionJob[]
  active: Map<string, unknown[]>
  /** a connection's kind: a CDC job on PostgreSQL can't replay its log */
  kindOf: (connection: string | null) => string
  onClose: () => void
}) {
  const navigate = useNavigate()
  const qc = useQueryClient()
  const canOpenRuns = useCanOpenRuns()
  const [from, setFrom] = useState("")
  const [to, setTo] = useState("")
  const [pending, setPending] = useState(false)
  const [result, setResult] = useState<{ ok: boolean; text: string } | null>(null)
  const cdc = jobs.some((j) => j.method === "cdc")
  const noReplay = (j: IngestionJob) => j.method === "cdc" && kindOf(j.connection) === "postgresql"
  const runnable = jobs.filter((j) => !active.has(j.id) && !noReplay(j))
  const busy = jobs.filter((j) => active.has(j.id)).length
  const backwards = !!from && !!to && to < from
  // tables a date range can't filter: no watermark, or a numeric one (CDC: jobs on PostgreSQL)
  const undated = cdc
    ? jobs.filter(noReplay).map((j) => `${j.id} (PostgreSQL keeps only the changes not read yet)`)
    : jobs.flatMap((j) => j.tables.filter((t) => !t.watermark).map((t) => `${j.id}: ${t.source}`))

  const run = async () => {
    setPending(true)
    setResult(null)
    const results = await Promise.allSettled(runnable.map((j) => api.runJobForDates(j.id, from || null, to || null)))
    setPending(false)
    void qc.invalidateQueries({ queryKey: ["runs"] })
    void qc.invalidateQueries({ queryKey: ["ingestion", "jobs"] })
    const ok = results.flatMap((r) => (r.status === "fulfilled" ? [r.value] : []))
    const failed = results
      .map((r, i) => (r.status === "rejected" ? `${runnable[i].id}: ${(r.reason as Error).message}` : null))
      .filter(Boolean)
    if (ok.length === 1 && !failed.length && canOpenRuns) return navigate(`/runs/${ok[0].id}`)
    setResult(
      failed.length
        ? { ok: false, text: `Started ${ok.length}; not started: ${failed.join("; ")}` }
        : { ok: true, text: `Started ${ok.length} job${ok.length === 1 ? "" : "s"}` },
    )
  }

  return (
    <div className="bg-muted/30 grid gap-3 border-b px-4 py-4 text-sm">
      <div className="flex items-center gap-2 font-medium">
        <CalendarRange className="text-primary size-4" />
        {cdc ? "Replay the change log between two dates" : "Ingest between two dates"}
        <span className="text-muted-foreground font-normal">
          · {jobs.length === 1 ? jobs[0].name : `${jobs.length} jobs`}
        </span>
        <Button variant="ghost" size="sm" className="ml-auto" onClick={onClose}>
          <X /> Close
        </Button>
      </div>
      <div className="flex flex-wrap items-end gap-4">
        <Field label="From (included)">
          <Input
            type="date"
            className="w-44"
            value={from}
            max={to || undefined}
            onChange={(e) => setFrom(e.target.value)}
          />
        </Field>
        <Field label="To (included)">
          <Input
            type="date"
            className="w-44"
            value={to}
            min={from || undefined}
            onChange={(e) => setTo(e.target.value)}
          />
        </Field>
        <Button onClick={run} disabled={pending || (!from && !to) || backwards || runnable.length === 0}>
          {pending ? <Loader2 className="animate-spin" /> : <Play />} Ingest {from || "…"} to {to || "now"}
        </Button>
      </div>
      <p className="text-muted-foreground text-xs">
        {cdc
          ? "Reads again the changes committed between the two days (both included) that the database's log still has " +
            "(MySQL: its binary logs; SQL Server: its change tables, 3 days by default) and fills in any that bronze " +
            "is missing. A row is changed only by a change newer than it, so nothing newer is overwritten, and the " +
            "next normal run goes on from where it was. Leave a date empty to keep that side open."
          : null}
      </p>
      <p className={cn("text-muted-foreground text-xs", cdc && "hidden")}>
        Each table with a date or timestamp watermark copies the rows between the two days (both included). Rows already
        in bronze are overwritten: by their key columns when the table has some, else the whole range is replaced. So a
        range can be ingested again without duplicates. Leave a date empty to keep that side open. Tables with a numeric
        watermark or none are skipped.
      </p>
      {backwards && <p className="text-destructive text-xs">The to date is before the from date.</p>}
      {busy > 0 && (
        <p className="text-muted-foreground text-xs">
          {busy} job{busy === 1 ? " is" : "s are"} running and will be skipped.
        </p>
      )}
      {undated.length > 0 && (
        <p className="text-muted-foreground text-xs">
          Skipped ({cdc ? "can't replay" : "no watermark"}): {undated.join(", ")}
        </p>
      )}
      {result && (
        <p className={cn("text-xs", result.ok ? "text-status-succeeded" : "text-destructive")}>{result.text}</p>
      )}
    </div>
  )
}

/** Starts the given jobs that are valid and not running already (Run all, Run selected). */
function RunJobsButton({
  jobs,
  active,
  label,
  variant = "default",
  onStarted,
}: {
  jobs: IngestionJob[]
  active: Map<string, unknown[]>
  label: string
  variant?: "default" | "outline"
  onStarted?: () => void
}) {
  const qc = useQueryClient()
  const [pending, setPending] = useState(false)
  const [result, setResult] = useState<{ ok: boolean; text: string } | null>(null)
  const startable = jobs.filter((j) => !j.errors.length && !active.has(j.id))
  const running = jobs.filter((j) => active.has(j.id)).length
  const invalid = jobs.filter((j) => j.errors.length).length

  const runAll = async () => {
    const skipped = [running && `${running} already running`, invalid && `${invalid} with errors`].filter(Boolean)
    const note = skipped.length ? `\n\nSkipped: ${skipped.join(", ")}.` : ""
    if (!window.confirm(`Run ${startable.length} ingestion job${startable.length === 1 ? "" : "s"} now?${note}`)) return
    setPending(true)
    setResult(null)
    const results = await Promise.allSettled(startable.map((j) => api.runJobForDates(j.id, null, null)))
    setPending(false)
    void qc.invalidateQueries({ queryKey: ["runs"] })
    const failed = results
      .map((r, i) => (r.status === "rejected" ? `${startable[i].id}: ${(r.reason as Error).message}` : null))
      .filter(Boolean)
    const started = results.length - failed.length
    onStarted?.()
    setResult(
      failed.length
        ? { ok: false, text: `Started ${started}; not started: ${failed.join("; ")}` }
        : { ok: true, text: `Started ${started} job${started === 1 ? "" : "s"}` },
    )
  }

  if (!jobs.length) return null
  return (
    <div className="flex items-center gap-3">
      {result && (
        <span
          className={cn("max-w-96 truncate text-xs", result.ok ? "text-status-succeeded" : "text-destructive")}
          title={result.text}
        >
          {result.text}
        </span>
      )}
      <Button
        size="sm"
        variant={variant}
        onClick={runAll}
        disabled={pending || startable.length === 0}
        title={startable.length === 0 ? "Every job is running or has errors" : undefined}
      >
        {pending ? <Loader2 className="animate-spin" /> : <Play />} {label} ({startable.length})
      </Button>
    </div>
  )
}

function JobRow({
  job,
  mode,
  kind,
  onEdit,
  editing,
  selected,
  onToggle,
  onDates,
}: {
  job: IngestionJob
  mode: JobMethod
  kind: string
  selected: boolean
  onToggle: () => void
  onDates: () => void
  onEdit: () => void
  editing: boolean
}) {
  const navigate = useNavigate()
  const runs = useRuns({ pipeline: job.id, limit: 5 }, !!job.schedule?.enabled || !!job.continuous)
  const qc = useQueryClient()
  const canOpenRuns = useCanOpenRuns()
  const start = useMutation({
    mutationFn: (id: string) => api.runJobForDates(id, null, null),
    onSuccess: () => qc.invalidateQueries({ queryKey: ["runs"] }),
  })
  // forget the job's progress: run it again from its start date, replacing those rows in bronze
  const reset = useMutation({
    mutationFn: (id: string) => api.resetIngestionJob(id),
    onSuccess: () => qc.invalidateQueries({ queryKey: ["runs"] }),
  })
  const askReset = () => {
    const from = job.start_date ? `its start date ${job.start_date}` : "the system start date (or the beginning)"
    const ok = window.confirm(
      mode === "cdc"
        ? `Reset ${job.name}? It takes a new snapshot of every table now (a full copy, replacing its bronze table), ` +
            "then reads the change log from there."
        : mode === "stream"
          ? `Reset ${job.name}? It reads its topics again from ${from} now, replacing their bronze tables.`
          : mode === "files"
            ? `Reset ${job.name}? It reads every file of its folders again (from ${from}) now, replacing their bronze tables.`
            : `Reset ${job.name}? It forgets what it has copied and runs now from ${from}.\n\n` +
              "Rows already in bronze are replaced, not duplicated (merged by key, or that date range replaced). " +
              "Tables with a numeric watermark (an id) are skipped.",
    )
    if (ok) reset.mutate(job.id, { onSuccess: (run) => canOpenRuns && navigate(`/runs/${run.id}`) })
  }
  const remove = useDeleteIngestionJob()
  // a continuous job's switch off: stop its runs (it stays stopped until started again)
  const cancel = useCancelRun()
  const stop = useMutation({
    mutationFn: (runs: Run[]) => Promise.all(runs.map((r) => cancel.mutateAsync(r.id))),
    onSuccess: () => qc.invalidateQueries({ queryKey: ["runs"] }),
  })
  // pause or resume the job's schedule: only its enabled flag changes, Run now still works
  const toggle = useMutation({
    mutationFn: (enabled: boolean) =>
      api.setSchedule(job.id, { cron: job.schedule!.cron, timezone: job.schedule!.timezone, enabled }),
    onSuccess: () => {
      qc.invalidateQueries({ queryKey: ["ingestion", "jobs"] })
      qc.invalidateQueries({ queryKey: ["pipelines"] })
    },
  })
  const last = runs.data?.[0]
  const active = runs.data?.filter((r) => !TERMINAL_STATUSES.includes(r.status))
  // processing: a run of the job is going, or one is being started (shown before the next refresh finds it)
  const going = active?.[0]
  const busy = start.isPending || !!going
  const justRan = useJustRan(last) // a scheduled run shorter than the refresh: a moment's spinner
  const s = job.schedule
  return (
    <TableRow className={cn((editing || selected) && "bg-accent/40", (busy || justRan) && "bg-status-running/5")}>
      <TableCell>
        <input
          type="checkbox"
          aria-label={`Select ${job.name}`}
          className="accent-primary size-4"
          checked={selected}
          disabled={job.errors.length > 0}
          onChange={onToggle}
        />
      </TableCell>
      <TableCell>
        <span className="flex items-center gap-1.5">
          {(busy || justRan) && (
            <Loader2 className="text-status-running size-3.5 shrink-0 animate-spin" aria-label="processing" />
          )}
          {canOpenRuns ? (
            <Link to={`/pipelines/${job.id}`} className="font-medium hover:underline">
              {job.name}
            </Link>
          ) : (
            <span className="font-medium">{job.name}</span>
          )}
        </span>
        <div className="text-muted-foreground font-mono text-xs">{job.id}</div>
        {job.errors.map((e) => (
          <p key={e} className="text-destructive text-xs">
            {e}
          </p>
        ))}
      </TableCell>
      <TableCell className="font-mono text-sm">
        <span className="flex items-center gap-2">
          <DbIcon kind={kind} className="size-4" />
          {job.connection}
        </span>
      </TableCell>
      <TableCell className="text-sm">
        <span title={job.tables.map((t) => `${t.source} → bronze.${t.target}`).join("\n")}>
          {job.tables.length} table{job.tables.length === 1 ? "" : "s"}
        </span>
        {/* each table as it is named in the database, and the bronze table it lands in */}
        <ul className="grid max-w-80 gap-0.5 text-xs">
          {job.tables.slice(0, 3).map((t) => (
            <li key={t.source} className="flex min-w-0 items-center gap-1" title={`${t.source} → bronze.${t.target}`}>
              <code className="text-foreground truncate font-mono">{t.source}</code>
              <span className="text-muted-foreground shrink-0">→</span>
              <span className="text-muted-foreground truncate">bronze.{t.target}</span>
            </li>
          ))}
          {job.tables.length > 3 && <li className="text-muted-foreground">and {job.tables.length - 3} more</li>}
        </ul>
        <div className="text-muted-foreground text-xs">
          {mode === "cdc"
            ? "inserts, updates and deletes by key"
            : mode === "files"
              ? `new files, from ${job.start_date ?? "the system start date"}`
              : `from ${job.start_date ?? "the system start date"}`}
        </div>
      </TableCell>
      <TableCell className="text-sm">
        {job.continuous ? (
          <div className="flex items-start gap-2.5">
            <Switch
              className="mt-0.5"
              checked={start.isPending ? true : stop.isPending ? false : !!active?.length}
              disabled={start.isPending || stop.isPending || job.errors.length > 0}
              onCheckedChange={(on) =>
                on
                  ? start.mutate(job.id)
                  : window.confirm(`Stop ${job.name}? It stays stopped until switched on again.`) &&
                    stop.mutate(active ?? [])
              }
              aria-label={`${active?.length ? "Stop" : "Start"} ${job.name}`}
              title={
                start.error || stop.error
                  ? `Could not change it: ${(start.error ?? stop.error)!.message}`
                  : active?.length
                    ? "On: runs all the time. Turn off to stop it (it stays stopped)."
                    : "Off: stopped. Turn on to start it again."
              }
            />
            <div className="grid gap-0.5">
              <span className="flex items-center gap-1.5 font-medium">
                <span
                  className={cn(
                    "size-2 rounded-full",
                    active?.length ? "bg-status-succeeded animate-pulse" : "bg-muted-foreground/40",
                  )}
                />
                Continuous
              </span>
              <span className="text-muted-foreground text-xs">
                {active?.length
                  ? "running: changes within seconds"
                  : last
                    ? "stopped: switch on to resume"
                    : "not started yet"}
              </span>
            </div>
          </div>
        ) : !s ? (
          <span className="text-muted-foreground">Manual only</span>
        ) : (
          <div className="flex items-start gap-2.5">
            <Switch
              className="mt-0.5"
              checked={toggle.isPending ? toggle.variables : s.enabled}
              disabled={toggle.isPending || job.errors.length > 0}
              onCheckedChange={(on) => toggle.mutate(on)}
              aria-label={`${s.enabled ? "Disable" : "Enable"} the schedule of ${job.name}`}
              title={
                toggle.error
                  ? `Could not change it: ${toggle.error.message}`
                  : s.enabled
                    ? "Enabled: runs on its schedule. Turn off to pause it (Run now still works)."
                    : "Disabled: the schedule is paused. Turn on to run on it again."
              }
            />
            <div className={cn("grid gap-0.5", !s.enabled && "text-muted-foreground")}>
              <div>{describeCron(s.cron)}</div>
              {s.enabled ? (
                <div className="text-muted-foreground flex items-center gap-1 text-xs">
                  <AlarmClock className="size-3" /> next {formatDateTime(s.next_run)}
                </div>
              ) : (
                <Badge variant="outline">disabled</Badge>
              )}
              {toggle.error && <span className="text-destructive text-xs">{toggle.error.message}</span>}
            </div>
          </div>
        )}
      </TableCell>
      <TableCell className="text-sm">
        {busy ? (
          <Link
            to={going && canOpenRuns ? `/runs/${going.id}` : "#"}
            onClick={(e) => !(going && canOpenRuns) && e.preventDefault()}
            className={cn("flex flex-col gap-0.5", going && canOpenRuns && "hover:underline")}
            title={going ? "Processing now: open the run to follow its output" : "Starting…"}
          >
            <Badge variant="outline" className="text-status-running border-status-running/40 w-fit">
              <Loader2 className="animate-spin" /> {going ? "processing" : "starting"}
            </Badge>
            {going && (
              <span className="text-muted-foreground text-xs">
                since {formatDateTime(going.started_at ?? going.created_at)} ·{" "}
                <Elapsed since={going.started_at ?? going.created_at} />
              </span>
            )}
          </Link>
        ) : last ? (
          <Link
            to={canOpenRuns ? `/runs/${last.id}` : "#"}
            onClick={(e) => !canOpenRuns && e.preventDefault()}
            className={cn("flex flex-col gap-0.5", canOpenRuns && "hover:underline")}
          >
            <StatusBadge status={last.status} />
            <span className="text-muted-foreground text-xs">{formatDateTime(last.started_at ?? last.created_at)}</span>
          </Link>
        ) : (
          <span className="text-muted-foreground">never</span>
        )}
      </TableCell>
      <TableCell>
        <div className="flex justify-end gap-1.5">
          {active?.length ? (
            <StopButton runs={active} size="sm" />
          ) : (
            <Button
              size="sm"
              onClick={() => start.mutate(job.id, { onSuccess: (run) => canOpenRuns && navigate(`/runs/${run.id}`) })}
              disabled={start.isPending || job.errors.length > 0}
            >
              {start.isPending ? <Loader2 className="animate-spin" /> : <Play />} {job.continuous ? "Start" : "Run now"}
            </Button>
          )}
          {(mode === "query" || (mode === "cdc" && kind !== "postgresql")) && (
            <Button
              size="sm"
              variant="outline"
              onClick={onDates}
              disabled={job.errors.length > 0}
              aria-label={`Ingest ${job.name} between two dates`}
              title="Ingest between two dates"
            >
              <CalendarRange />
            </Button>
          )}
          <Button
            size="sm"
            variant="outline"
            onClick={askReset}
            disabled={reset.isPending || !!active?.length || job.errors.length > 0}
            aria-label={`Reset ${job.name}`}
            title={
              mode === "cdc"
                ? "Reset: take a new snapshot of every table"
                : mode === "stream"
                  ? "Reset: read the topics again from the start"
                  : mode === "files"
                    ? "Reset: read every file again"
                    : "Reset: forget its progress and run again from the start date"
            }
          >
            {reset.isPending ? <Loader2 className="animate-spin" /> : <RotateCcw />}
          </Button>
          <Button size="sm" variant="outline" onClick={onEdit} aria-label={`Edit ${job.name}`}>
            <Pencil />
          </Button>
          <Button
            size="sm"
            variant="outline"
            aria-label={`Delete ${job.name}`}
            disabled={remove.isPending}
            onClick={() =>
              window.confirm(`Delete the ingestion job ${job.name}? Its bronze tables and run history stay.`) &&
              remove.mutate(job.id)
            }
          >
            <Trash2 />
          </Button>
        </div>
        {(start.error || reset.error || remove.error) && (
          <p className="text-destructive mt-1 text-xs">{(start.error ?? reset.error ?? remove.error)?.message}</p>
        )}
      </TableCell>
    </TableRow>
  )
}

const slug = (s: string) =>
  s
    .toLowerCase()
    .replace(/[^a-z0-9_]+/g, "_")
    .replace(/^_+|_+$/g, "")

function JobEditor({
  job,
  mode,
  connections,
  onDone,
}: {
  job: IngestionJob | null
  mode: "query" | "cdc"
  connections: DbConnection[]
  onDone: () => void
}) {
  const cdc = mode === "cdc"
  const [id, setId] = useState(job?.id ?? "")
  const [name, setName] = useState(job?.name ?? "")
  const [connection, setConnection] = useState(job?.connection ?? connections[0]?.name ?? "")
  const [startDate, setStartDate] = useState(job?.start_date ?? "")
  // chosen tables by source ("schema.table")
  const [picked, setPicked] = useState<Map<string, JobTable>>(
    () => new Map((job?.tables ?? []).map((t) => [t.source, t])),
  )
  const [open, setOpen] = useState<string | null>(null)
  const [filter, setFilter] = useState("")
  const trigger = useTrigger(job?.schedule)
  const [continuous, setContinuous] = useState(job?.continuous ?? false)
  const tables = useSourceTables(connection || null)
  const save = useSaveIngestionJob()
  // bronze tables other jobs already write (target → job), to warn before two jobs share one
  const allJobs = useIngestionJobs()
  const takenBy = useMemo(() => {
    const m = new Map<string, string>()
    for (const j of allJobs.data?.jobs ?? []) if (j.id !== job?.id) for (const t of j.tables) m.set(t.target, j.id)
    return m
  }, [allJobs.data, job?.id])
  // bronze tables that exist already and no ingestion job writes (they have no _source_table column; another
  // pipeline does, such as Bronze from the shared folder): copying into one mixes two sources and fails when a
  // column's type differs
  const sqlTables = useSqlTables()
  const foreign = useMemo(
    () =>
      new Set(
        (sqlTables.data ?? [])
          .filter((t) => t.schema.split(".").pop() === "bronze" && !t.columns.some((c) => c.name === "_source_table"))
          .map((t) => t.name),
      ),
    [sqlTables.data],
  )
  const clashing = [...picked.values()].filter((t) => foreign.has(t.target))
  const prefixed = (t: JobTable) => slug(`${connection}_${t.target}`)
  const renameClashing = () =>
    setPicked((prev) => {
      const next = new Map(prev)
      for (const t of clashing) next.set(t.source, { ...t, target: prefixed(t) })
      return next
    })
  // picked tables whose bronze table another ingestion job already writes: the job can't be saved like this
  const taken = [...picked.values()].filter((t) => takenBy.has(t.target))
  const freeName = (t: JobTable) => slug(`${cdc ? "cdc" : connection}_${t.target}`)
  const renameTaken = () =>
    setPicked((prev) => {
      const next = new Map(prev)
      for (const t of taken) next.set(t.source, { ...t, target: freeName(t) })
      return next
    })

  // a new job is named after its connection until the user types an id
  const [idTouched, setIdTouched] = useState(!!job)
  useEffect(() => {
    if (!idTouched && connection) setId(`${cdc ? "cdc" : "ingest"}_${slug(connection)}`)
  }, [connection, idTouched, cdc])

  const shown = useMemo(
    () =>
      (tables.data ?? []).filter((t) => `${t.schema}.${t.name}`.toLowerCase().includes(filter.trim().toLowerCase())),
    [tables.data, filter],
  )

  // jobs saved before key columns existed: overwrite by the primary key from now on
  useEffect(() => {
    if (!tables.data) return
    setPicked((prev) => {
      if (![...prev.values()].some((t) => t.keys === undefined)) return prev
      const next = new Map(prev)
      for (const [source, t] of next) {
        if (t.keys !== undefined) continue
        const src = tables.data.find((x) => `${x.schema}.${x.name}` === source)
        next.set(source, { ...t, keys: src?.primary_key ?? [] })
      }
      return next
    })
  }, [tables.data])

  const toggleTable = (t: SourceTable) =>
    setPicked((prev) => {
      const next = new Map(prev)
      const source = `${t.schema}.${t.name}`
      if (next.has(source)) next.delete(source)
      else next.set(source, newTable(t, cdc))
      return next
    })
  // the tables shown (the filter applies): all ticked (keeping the settings of ones already ticked), or none
  const shownSources = shown.map((t) => `${t.schema}.${t.name}`)
  const allShown = shownSources.length > 0 && shownSources.every((src) => picked.has(src))
  const someShown = shownSources.some((src) => picked.has(src))
  const toggleAllShown = () =>
    setPicked((prev) => {
      const next = new Map(prev)
      for (const t of shown) {
        const source = `${t.schema}.${t.name}`
        if (allShown) next.delete(source)
        else if (!next.has(source)) next.set(source, newTable(t, cdc))
      }
      return next
    })
  const updateTable = (source: string, change: Partial<JobTable>) =>
    setPicked((prev) => new Map(prev).set(source, { ...prev.get(source)!, ...change }))

  // a new job's id that is taken: by another ingestion job (offer to update it) or another pipeline (choose another)
  const pipelines = usePipelines()
  const existingJob = !job ? allJobs.data?.jobs.find((j) => j.id === id) : undefined
  const takenByPipeline = !job && !existingJob && !!pipelines.data?.some((p) => p.id === id)
  // CDC applies updates and deletes by key: every table needs key columns
  const keyless = cdc ? [...picked.values()].filter((t) => !t.keys?.length) : []
  // two jobs never write one bronze table; a CDC snapshot would also replace another pipeline's table
  const unsaveable = [...picked.values()].some((t) => takenBy.has(t.target)) || (cdc && clashing.length > 0)

  const submit = (update = false) =>
    save.mutate(
      {
        id,
        createOnly: !job && !update,
        body: {
          method: mode,
          name: name.trim() || null,
          connection,
          start_date: cdc ? null : startDate || null,
          schedule: cdc && continuous ? null : trigger.schedule,
          continuous: cdc && continuous,
          tables: [...picked.values()],
        },
      },
      { onSuccess: onDone },
    )

  return (
    <Card className="gap-0 py-0">
      <CardHeader className="flex flex-row items-center gap-3 border-b px-4 py-3">
        <CardTitle className="flex-1 text-base">
          {job ? `Edit ${job.name}` : cdc ? "New CDC job" : "New ingestion job"}
        </CardTitle>
        <Button variant="ghost" size="sm" onClick={onDone}>
          <X /> Close
        </Button>
      </CardHeader>
      <CardContent className="grid gap-5 px-4 py-4 text-sm">
        <div className="flex flex-wrap items-end gap-4">
          <Field label="Job id (the pipeline it is saved as)">
            <Input
              className="w-56 font-mono"
              value={id}
              disabled={!!job}
              onChange={(e) => {
                setIdTouched(true)
                setId(e.target.value.toLowerCase())
              }}
              placeholder="ingest_bankdb"
            />
          </Field>
          <Field label="Name (optional)">
            <Input className="w-56" value={name} onChange={(e) => setName(e.target.value)} suggestion={id} />
          </Field>
          <Field label="Database connection">
            <select
              className={cn(selectClass, "w-56")}
              value={connection}
              onChange={(e) => {
                setConnection(e.target.value)
                setPicked(new Map())
              }}
            >
              {connections.map((c) => (
                <option key={c.name} value={c.name}>
                  {c.name} ({c.kind})
                </option>
              ))}
            </select>
          </Field>
          {!cdc && (
            <Field label="Start date (first run copies rows from here on)">
              <div className="flex items-center gap-1">
                <Input type="date" className="w-44" value={startDate} onChange={(e) => setStartDate(e.target.value)} />
                {startDate && (
                  <Button variant="ghost" size="sm" onClick={() => setStartDate("")} aria-label="Clear the start date">
                    <X />
                  </Button>
                )}
              </div>
            </Field>
          )}
        </div>
        {!startDate && !cdc && (
          <p className="text-muted-foreground -mt-3 text-xs">
            No start date: the first run starts from the system start date (PROOFLIX_START_DATE), or copies every row
            when that isn't set either.
          </p>
        )}

        <div className="grid gap-2">
          <div className="flex flex-wrap items-center gap-3">
            <span className="font-medium">Tables</span>
            <span className="text-muted-foreground">{picked.size} selected</span>
            <Input
              className="ml-auto h-8 w-56"
              placeholder="Filter tables"
              value={filter}
              onChange={(e) => setFilter(e.target.value)}
            />
          </div>
          {tables.error && <ErrorAlert title={`Can't list the tables of ${connection}`} error={tables.error} />}
          {tables.isLoading ? (
            <Skeleton className="h-24" />
          ) : (
            <div className="max-h-[28rem] overflow-y-auto rounded-md border">
              {shown.length === 0 && tables.data && (
                <p className="text-muted-foreground p-3">{tables.data.length ? "No table matches." : "No tables."}</p>
              )}
              {shown.length > 0 && (
                <label className="bg-muted/40 sticky top-0 z-10 flex items-center gap-2 border-b px-3 py-1.5 text-sm">
                  <input
                    type="checkbox"
                    className="accent-primary size-4"
                    aria-label={filter.trim() ? "Select all matching tables" : "Select all tables"}
                    checked={allShown}
                    ref={(el) => {
                      if (el) el.indeterminate = someShown && !allShown
                    }}
                    onChange={toggleAllShown}
                  />
                  <span className="font-medium">
                    {filter.trim() ? `All ${shown.length} matching tables` : `All ${shown.length} tables`}
                  </span>
                </label>
              )}
              {shown.map((t) => {
                const source = `${t.schema}.${t.name}`
                const chosen = picked.get(source)
                const expanded = open === source
                return (
                  <div key={source} className={cn("border-b last:border-b-0", chosen && "bg-accent/30")}>
                    <div className="flex items-center gap-2 px-3 py-1.5">
                      <input
                        type="checkbox"
                        className="accent-primary size-4"
                        aria-label={`Ingest ${source}`}
                        checked={!!chosen}
                        onChange={() => toggleTable(t)}
                      />
                      <button
                        type="button"
                        className="flex items-center gap-1 font-mono hover:underline"
                        onClick={() => setOpen(expanded ? null : source)}
                        aria-expanded={expanded}
                      >
                        {expanded ? <ChevronDown className="size-3.5" /> : <ChevronRight className="size-3.5" />}
                        {source}
                      </button>
                      <span className="text-muted-foreground text-xs">{t.columns.length} columns</span>
                      {chosen && (
                        // opens the table's settings with the bronze table name ready to edit
                        <button
                          type="button"
                          className="text-muted-foreground hover:text-foreground group ml-auto text-right text-xs"
                          title="Change the bronze table name and the table's settings"
                          onClick={() => {
                            setOpen(source)
                            requestAnimationFrame(() => {
                              const el = document.getElementById(`bronze-${source}`) as HTMLInputElement | null
                              el?.focus()
                              el?.select()
                            })
                          }}
                        >
                          →{" "}
                          <span
                            className={cn(
                              "underline decoration-dotted underline-offset-2 group-hover:decoration-solid",
                              foreign.has(chosen.target) && "text-amber-700 dark:text-amber-400",
                            )}
                          >
                            bronze.{chosen.target}
                            {foreign.has(chosen.target) && " (exists)"}
                          </span>
                          <Pencil className="ml-1 inline size-3 opacity-0 group-hover:opacity-100" /> ·{" "}
                          {chosen.columns.length ? `${chosen.columns.length} columns` : "all columns"} ·{" "}
                          {cdc ? (
                            chosen.keys?.length ? (
                              `changes by ${chosen.keys.join(", ")}`
                            ) : (
                              <span className="text-destructive">no key columns</span>
                            )
                          ) : (
                            <>
                              {chosen.watermark ? `new rows by ${chosen.watermark}` : "full copy"}
                              {chosen.watermark &&
                                (chosen.keys?.length ? ` · overwrite by ${chosen.keys.join(", ")}` : " · append")}
                            </>
                          )}
                        </button>
                      )}
                    </div>
                    {expanded && (
                      <TableSettings
                        cdc={cdc}
                        table={t}
                        chosen={chosen}
                        onPick={() => !chosen && toggleTable(t)}
                        onChange={(c) => updateTable(source, c)}
                        takenBy={chosen ? takenBy.get(chosen.target) : undefined}
                        exists={!!chosen && foreign.has(chosen.target)}
                      />
                    )}
                  </div>
                )
              })}
            </div>
          )}
          {/* tables chosen earlier that the database no longer lists */}
          {tables.data &&
            [...picked.keys()]
              .filter((s) => !tables.data.some((t) => `${t.schema}.${t.name}` === s))
              .map((s) => (
                <p key={s} className="text-destructive text-xs">
                  {s} is not in the database any more.{" "}
                  <button
                    className="underline"
                    onClick={() =>
                      setPicked((p) => {
                        const n = new Map(p)
                        n.delete(s)
                        return n
                      })
                    }
                  >
                    Remove it
                  </button>
                </p>
              ))}
        </div>

        <div className="grid gap-3">
          <span className="font-medium">Trigger</span>
          {cdc && <RunModeChoice continuous={continuous} onChange={setContinuous} />}
          {!(cdc && continuous) && (
            <TriggerFields trigger={trigger} manualText="The job runs only when you click Run now." />
          )}
        </div>

        {taken.length > 0 && (
          <div role="alert" className="border-destructive/40 bg-destructive/5 grid gap-2 rounded-md border p-3 text-sm">
            <span className="font-medium">
              {taken.length === 1 ? "A bronze table is" : `${taken.length} bronze tables are`} already written by
              another job: {taken.map((t) => `bronze.${t.target} (${takenBy.get(t.target)})`).join(", ")}
            </span>
            <span className="text-muted-foreground">
              Two jobs can't write one bronze table, so this job can't be saved yet. Give{" "}
              {taken.length === 1 ? "it" : "each"} another bronze name (open the table), or:
            </span>
            <div>
              <Button size="sm" variant="outline" onClick={renameTaken}>
                Rename to{" "}
                {taken.length === 1 ? `bronze.${freeName(taken[0])}` : `${freeName(taken[0]).split("_")[0]}_…`}
              </Button>
            </div>
          </div>
        )}
        {clashing.length > 0 && (
          <div role="status" className="grid gap-2 rounded-md border border-amber-500/40 bg-amber-500/10 p-3 text-sm">
            <span className="font-medium">
              {clashing.length === 1
                ? "A bronze table exists already"
                : `${clashing.length} bronze tables exist already`}
              : {clashing.map((t) => `bronze.${t.target}`).join(", ")}
            </span>
            <span className="text-muted-foreground">
              Another pipeline writes {clashing.length === 1 ? "it" : "them"} (such as Bronze, from the shared folder).
              {cdc && " A CDC job would replace its rows with the snapshot, so it can't be saved like this."}
              Copying into {clashing.length === 1 ? "it" : "them"} mixes two sources, and the run fails when a column's
              type differs. Give {clashing.length === 1 ? "it" : "each"} another name (open the table), or:
            </span>
            <div>
              <Button size="sm" variant="outline" onClick={renameClashing}>
                Rename to {clashing.length === 1 ? `bronze.${prefixed(clashing[0])}` : `${slug(connection)}_…`}
              </Button>
            </div>
          </div>
        )}
        {existingJob && (
          <div role="status" className="grid gap-1 rounded-md border border-amber-500/40 bg-amber-500/10 p-3 text-sm">
            <span className="font-medium">
              The job <code className="font-mono">{existingJob.id}</code> already exists
            </span>
            <span className="text-muted-foreground">
              It copies {existingJob.tables.length} table{existingJob.tables.length === 1 ? "" : "s"} of{" "}
              {existingJob.connection}. Update it with these settings (its tables, start date and trigger are replaced),
              or type another job id to create a new job.
            </span>
          </div>
        )}
        {takenByPipeline && (
          <ErrorAlert
            title="Choose another job id"
            error={new Error(`A pipeline with id '${id}' already exists and isn't an ingestion job.`)}
          />
        )}
        {keyless.length > 0 && (
          <p className="text-destructive text-sm">
            Choose the key columns of {keyless.map((t) => t.source).join(", ")} (open the table): change data capture
            applies updates and deletes by key.
          </p>
        )}
        {save.error && <ErrorAlert title="Not saved" error={save.error} />}
        <div className="flex items-center gap-2">
          {existingJob ? (
            <Button
              onClick={() => submit(true)}
              disabled={
                save.isPending ||
                !connection ||
                picked.size === 0 ||
                (trigger.blocked && !continuous) ||
                keyless.length > 0 ||
                unsaveable
              }
            >
              {save.isPending && <Loader2 className="animate-spin" />} Update existing job
            </Button>
          ) : (
            <Button
              onClick={() => submit()}
              disabled={
                save.isPending ||
                !id ||
                !connection ||
                picked.size === 0 ||
                (trigger.blocked && !continuous) ||
                takenByPipeline ||
                keyless.length > 0 ||
                unsaveable
              }
            >
              {save.isPending && <Loader2 className="animate-spin" />} {job ? "Save job" : "Create job"}
            </Button>
          )}
          <Button variant="ghost" onClick={onDone}>
            Cancel
          </Button>
        </div>
      </CardContent>
    </Card>
  )
}

/** A table as it is first ticked: same name in bronze, new rows by its timestamp column, keyed by its primary key. */
function newTable(t: SourceTable, cdc = false): JobTable {
  return {
    source: `${t.schema}.${t.name}`,
    target: slug(t.name), // the same name as in the database; editable in its settings
    columns: [],
    watermark: cdc ? null : suggestWatermark(t),
    keys: t.primary_key,
  }
}

/** An "updated_at"-like timestamp column, else none (a full copy). */
function suggestWatermark(t: SourceTable): string | null {
  const ok = t.columns.filter((c) => c.watermark)
  const prefer = [/updated|modified|changed/i, /_ts$|timestamp|created|_at$/i, /date/i]
  for (const re of prefer) {
    const hit = ok.find((c) => re.test(c.name) && !/^(int|bigint|smallint|number)/i.test(c.type))
    if (hit) return hit.name
  }
  return null
}

function TableSettings({
  cdc,
  table,
  chosen,
  onPick,
  onChange,
  takenBy,
  exists,
}: {
  cdc?: boolean
  table: SourceTable
  chosen: JobTable | undefined
  onPick: () => void
  onChange: (c: Partial<JobTable>) => void
  /** another job that already writes this bronze table */
  takenBy?: string
  /** the bronze table exists already, written by another pipeline */
  exists?: boolean
}) {
  const all = table.columns.map((c) => c.name)
  const selected = chosen ? (chosen.columns.length ? new Set(chosen.columns) : new Set(all)) : new Set<string>()
  const setColumns = (next: Set<string>) => {
    const ordered = all.filter((c) => next.has(c))
    const watermark = chosen?.watermark && !next.has(chosen.watermark) ? null : chosen?.watermark
    const keys = (chosen?.keys ?? []).filter((k) => next.has(k))
    onChange({ columns: ordered.length === all.length ? [] : ordered, watermark: watermark ?? null, keys })
  }
  if (!chosen)
    return (
      <div className="bg-muted/40 px-9 py-2 text-xs">
        <div className="text-muted-foreground mb-1">{table.columns.map((c) => `${c.name} ${c.type}`).join(" · ")}</div>
        <button className="underline" onClick={onPick}>
          Ingest this table
        </button>
      </div>
    )
  return (
    <div className="bg-muted/40 grid gap-3 px-9 py-3">
      <div className="flex flex-wrap items-end gap-4">
        <Field label="Bronze table" help="By default the same name as in the database; type another to rename it.">
          <div className="flex items-center gap-1">
            <span className="text-muted-foreground font-mono text-xs">bronze.</span>
            <Input
              id={`bronze-${chosen.source}`}
              className="h-8 w-56 font-mono"
              value={chosen.target}
              aria-invalid={!!takenBy}
              suggestion={slug(table.name)}
              onChange={(e) => onChange({ target: e.target.value.toLowerCase() })}
            />
            {chosen.target !== slug(table.name) && (
              <Button
                type="button"
                variant="ghost"
                size="sm"
                className="h-8"
                onClick={() => onChange({ target: slug(table.name) })}
                title={`Name it ${slug(table.name)}, as in the database`}
              >
                <RotateCcw /> Same as database
              </Button>
            )}
          </div>
          {exists && !takenBy && (
            <p className="text-xs text-amber-700 dark:text-amber-400">
              bronze.{chosen.target} exists already, written by another pipeline: choose another name.
            </p>
          )}
          {takenBy && (
            <p className="text-destructive text-xs">
              The job {takenBy} already writes bronze.{chosen.target}: choose another name.
            </p>
          )}
        </Field>
        {!cdc && (
          <Field label="Which rows each run copies">
            <select
              className={cn(selectClass, "h-8 w-80")}
              value={chosen.watermark ?? ""}
              onChange={(e) => onChange({ watermark: e.target.value || null })}
            >
              <option value="">The whole table, replacing the copy (no watermark)</option>
              {table.columns
                .filter((c) => c.watermark && selected.has(c.name))
                .map((c) => (
                  <option key={c.name} value={c.name}>
                    New rows by {c.name} ({c.type})
                  </option>
                ))}
            </select>
          </Field>
        )}
      </div>
      {(chosen.watermark || cdc) && (
        <div>
          <div className="mb-1 flex flex-wrap items-center gap-3 text-xs">
            <span className="text-muted-foreground">
              {cdc
                ? "Key columns (required): each change is applied to the bronze row with the same key"
                : "Key columns: a row whose key is already in bronze is overwritten (none: new rows are appended)"}
            </span>
            {table.primary_key.length > 0 && (
              <button className="underline" onClick={() => onChange({ keys: table.primary_key })}>
                primary key
              </button>
            )}
          </div>
          <div className="flex flex-wrap gap-1.5">
            {table.columns
              .filter((c) => selected.has(c.name))
              .map((c) => {
                const on = (chosen.keys ?? []).includes(c.name)
                return (
                  <button
                    key={c.name}
                    type="button"
                    aria-pressed={on}
                    onClick={() =>
                      onChange({
                        keys: on
                          ? (chosen.keys ?? []).filter((k) => k !== c.name)
                          : all.filter((x) => x === c.name || (chosen.keys ?? []).includes(x)),
                      })
                    }
                    className={cn(
                      "rounded-md border px-2 py-0.5 font-mono text-xs",
                      on ? "border-primary bg-primary/10 text-foreground" : "text-muted-foreground",
                    )}
                  >
                    {c.name}
                    {table.primary_key.includes(c.name) && <span className="text-muted-foreground"> · PK</span>}
                  </button>
                )
              })}
          </div>
        </div>
      )}
      <div>
        <div className="mb-1 flex items-center gap-3 text-xs">
          <span className="text-muted-foreground">Columns</span>
          <button className="underline" onClick={() => setColumns(new Set(all))}>
            all
          </button>
          <span className="text-muted-foreground">
            {selected.size} of {all.length}
          </span>
        </div>
        <div className="grid grid-cols-[repeat(auto-fill,minmax(14rem,1fr))] gap-x-4 gap-y-1">
          {table.columns.map((c) => (
            <label key={c.name} className="flex items-center gap-2 text-xs">
              <input
                type="checkbox"
                className="accent-primary size-3.5"
                checked={selected.has(c.name)}
                disabled={selected.size === 1 && selected.has(c.name)}
                onChange={() => {
                  const next = new Set(selected)
                  if (next.has(c.name)) next.delete(c.name)
                  else next.add(c.name)
                  setColumns(next)
                }}
              />
              <span className="font-mono">{c.name}</span>
              <span className="text-muted-foreground truncate">{c.type}</span>
            </label>
          ))}
        </div>
      </div>
    </div>
  )
}

// ------------------------------------------------------------ connections
function ConnectionsCard({
  mode,
  editing,
  setEditing,
  onChooseTopics,
}: {
  mode: JobMethod
  editing: string | null
  setEditing: (name: string | null) => void
  /** Kafka: open a new job for this connection, its topics listed to tick */
  onChooseTopics?: (connection: string) => void
}) {
  const all = useDbConnections()
  const allKinds = useDbKinds()
  // only the types this method reads: Kafka for streams, MySQL, PostgreSQL and SQL Server for CDC
  const kinds = { ...allKinds, data: allKinds.data?.filter((k) => fitsMode(k, mode)) }
  const connections = {
    ...all,
    data: kinds.data && all.data?.filter((c) => kinds.data!.some((k) => k.kind === c.kind)),
  }
  const stream = mode === "stream"
  const storage = mode === "files"
  const remove = useDeleteDbConnection()
  // jobs reading from each connection that are running now: the row shows it is in use
  const jobs = useIngestionJobs()
  const runs = useRuns({ rootOnly: true, limit: 200 })
  const activeRuns = activeRunsByPipeline(runs.data)
  const workingJobs = (name: string) =>
    (jobs.data?.jobs ?? []).filter((j) => j.connection === name && activeRuns.has(j.id)).map((j) => j.name)
  const [tests, setTests] = useState<Record<string, { ok: boolean; text: string } | "pending">>({})
  const kindLabel = (k: string) => kinds.data?.find((x) => x.kind === k)?.label ?? k

  const test = async (name: string) => {
    setTests((t) => ({ ...t, [name]: "pending" }))
    try {
      const r = await api.testDbConnection(name)
      setTests((t) => ({
        ...t,
        [name]: r.ok
          ? {
              ok: true,
              text: `connected · ${r.tables} ${stream ? "topics" : storage ? "folders with files" : "tables"}`,
            }
          : { ok: false, text: r.error ?? "failed" },
      }))
    } catch (e) {
      setTests((t) => ({ ...t, [name]: { ok: false, text: (e as Error).message } }))
    }
  }

  return (
    <Card className="gap-0 overflow-hidden py-0">
      <CardHeader className="flex flex-row items-center gap-3 border-b px-4 py-3">
        {stream ? (
          <RadioTower className="text-primary size-4" />
        ) : storage ? (
          <Cloud className="text-primary size-4" />
        ) : (
          <Database className="text-primary size-4" />
        )}
        <CardTitle className="flex-1 text-base">
          {stream ? "Kafka connections" : storage ? "Storage connections" : "Database connections"}
        </CardTitle>
        <Button variant="outline" size="sm" onClick={() => setEditing(NEW)} disabled={editing !== null}>
          <Plus /> Add connection
        </Button>
      </CardHeader>
      {connections.error && (
        <div className="p-4">
          <ErrorAlert error={connections.error} />
        </div>
      )}
      {editing !== null && kinds.data && (
        <ConnectionForm
          key={editing}
          kinds={kinds.data}
          current={editing === NEW ? null : (connections.data?.find((c) => c.name === editing) ?? null)}
          onDone={(saved) => {
            setEditing(null)
            if (saved) void test(saved)
          }}
        />
      )}
      {connections.isLoading ? (
        <Skeleton className="m-4 h-16" />
      ) : !connections.data?.length ? (
        editing === null && (
          <p className="text-muted-foreground p-4 text-sm">
            {storage
              ? "No storage connections yet. Add one for each bucket or container to read from (Amazon S3 or S3-compatible, Azure Blob / ADLS, Google Cloud Storage). Its key stays on the Prooflix server (not in the workspace or git); read access is enough."
              : stream
                ? "No Kafka connections yet. Add one for each cluster to read from. A password stays on the Prooflix server (not in the workspace or git)."
                : mode === "cdc"
                  ? "No MySQL, PostgreSQL or SQL Server connections yet. The password stays on the Prooflix server; the user needs the right to read the change log (step 2 checks it)."
                  : "No connections yet. Add one for each database to ingest from. The password stays on the Prooflix server (not in the workspace or git); a read-only database user is enough."}
          </p>
        )
      ) : (
        <Table>
          <TableHeader>
            <TableRow>
              <TableHead>Name</TableHead>
              <TableHead>Type</TableHead>
              <TableHead>{stream ? "Bootstrap server" : storage ? "Location" : "JDBC URL"}</TableHead>
              <TableHead>User</TableHead>
              <TableHead>Status</TableHead>
              <TableHead className="w-0" />
            </TableRow>
          </TableHeader>
          <TableBody>
            {connections.data.map((c) => {
              const t = tests[c.name]
              return (
                <TableRow key={c.name}>
                  <TableCell className="font-mono font-medium">{c.name}</TableCell>
                  <TableCell>
                    <span className="flex items-center gap-2">
                      <DbIcon kind={c.kind} />
                      {kindLabel(c.kind)}
                    </span>
                  </TableCell>
                  <TableCell className="max-w-96 font-mono text-xs break-all whitespace-normal">{c.jdbc_url}</TableCell>
                  <TableCell className="font-mono text-sm">{c.user || "—"}</TableCell>
                  <TableCell className="max-w-80 text-xs whitespace-normal">
                    {workingJobs(c.name).length > 0 && (
                      <span
                        className="text-status-running mb-1 flex items-center gap-1 font-medium"
                        title={`Running now: ${workingJobs(c.name).join(", ")}`}
                      >
                        <Loader2 className="size-3.5 shrink-0 animate-spin" />
                        {stream ? "ingesting" : "in use"} · {workingJobs(c.name).join(", ")}
                      </span>
                    )}
                    {t === "pending" ? (
                      <Loader2 className="size-4 animate-spin" />
                    ) : t ? (
                      <span
                        className={cn("flex items-start gap-1", t.ok ? "text-status-succeeded" : "text-destructive")}
                      >
                        {t.ok ? <CheckCircle2 className="size-4 shrink-0" /> : <XCircle className="size-4 shrink-0" />}
                        {t.ok && onChooseTopics ? (
                          <button
                            type="button"
                            className="underline-offset-2 hover:underline"
                            onClick={() => onChooseTopics(c.name)}
                            title="Choose the topics to ingest"
                          >
                            {t.text}
                          </button>
                        ) : (
                          t.text
                        )}
                      </span>
                    ) : (
                      <span className="text-muted-foreground">not tested</span>
                    )}
                  </TableCell>
                  <TableCell>
                    <div className="flex justify-end gap-1.5">
                      <Button size="sm" variant="outline" onClick={() => test(c.name)} disabled={t === "pending"}>
                        <Plug /> Test
                      </Button>
                      {onChooseTopics && (
                        <Button size="sm" variant="outline" onClick={() => onChooseTopics(c.name)}>
                          <ListChecks /> Choose topics
                        </Button>
                      )}
                      <Button
                        size="sm"
                        variant="outline"
                        onClick={() => setEditing(c.name)}
                        aria-label={`Edit ${c.name}`}
                        disabled={editing !== null}
                      >
                        <Pencil />
                      </Button>
                      <Button
                        size="sm"
                        variant="outline"
                        aria-label={`Delete ${c.name}`}
                        onClick={() => window.confirm(`Delete the connection ${c.name}?`) && remove.mutate(c.name)}
                      >
                        <Trash2 />
                      </Button>
                    </div>
                  </TableCell>
                </TableRow>
              )
            })}
          </TableBody>
        </Table>
      )}
      {remove.error && (
        <div className="p-4 pt-0">
          <ErrorAlert title="Not deleted" error={remove.error} />
        </div>
      )}
    </Card>
  )
}

const BASE_KEYS = new Set(["host", "port", "database", "user", "password"])

function initialValues(kind: DbKind, current: DbConnection | null): Record<string, unknown> {
  const values: Record<string, unknown> = {}
  for (const f of kind.fields) {
    if (current && current.kind === kind.kind) {
      values[f.key] = BASE_KEYS.has(f.key)
        ? current[f.key as keyof DbConnection]
        : (current.options[f.key] ?? f.default)
    } else values[f.key] = f.default ?? ""
  }
  return values
}

function ConnectionForm({
  kinds,
  current,
  onDone,
}: {
  kinds: DbKind[]
  current: DbConnection | null
  onDone: (saved: string | null) => void
}) {
  const [name, setName] = useState(current?.name ?? "")
  const [kindId, setKindId] = useState(current?.kind ?? kinds[0].kind)
  const kind = kinds.find((k) => k.kind === kindId)!
  const [values, setValues] = useState<Record<string, unknown>>(() => initialValues(kind, current))
  const save = useSaveDbConnection()

  const chooseKind = (k: string) => {
    setKindId(k)
    const next = kinds.find((x) => x.kind === k)!
    // keep what was typed in the shared fields; the port follows the type
    const fresh = initialValues(next, current)
    const defaultHost = kind.fields.find((f) => f.key === "host")?.default
    for (const key of ["host", "database", "user", "password"])
      if (values[key] && !(key === "host" && values[key] === defaultHost)) fresh[key] = values[key]
    setValues(fresh)
  }

  const missingFields = [
    ...(name.trim() ? [] : ["Connection name"]),
    ...kind.fields
      .filter((f) => f.required && f.type !== "bool" && !String(values[f.key] ?? "").trim())
      .map((f) => f.label),
  ]
  const badName = !!name && !/^[a-z][a-z0-9_]*$/.test(name)
  // the name Tab fills in: the type and the database (or the host), not one already taken ("mysql_bank", "kafka_local")
  const taken = new Set((useDbConnections().data ?? []).map((c) => c.name))
  const host = String(values.host ?? "").split(/[.:/]/)[0]
  const place = String(values.database ?? "") || (/^(localhost|127|0)$/.test(host) || !host ? "local" : host)
  const base = slug(`${kindId}_${place}`) || kindId
  let suggestedName = base
  for (let i = 2; taken.has(suggestedName); i++) suggestedName = `${base}_${i}`
  const submit = () => {
    const options: Record<string, unknown> = {}
    for (const f of kind.fields) if (!BASE_KEYS.has(f.key)) options[f.key] = values[f.key]
    save.mutate(
      {
        name,
        body: {
          kind: kindId,
          host: String(values.host ?? ""),
          port: values.port ? Number(values.port) : null,
          database: String(values.database ?? ""),
          user: String(values.user ?? ""),
          password: String(values.password ?? ""),
          options,
        },
      },
      { onSuccess: () => onDone(name) },
    )
  }

  return (
    <div className="bg-muted/30 grid gap-4 border-b px-4 py-4 text-sm">
      <div role="radiogroup" aria-label="Connection type" className="flex flex-wrap gap-1.5">
        {kinds.map((k) => (
          <button
            key={k.kind}
            type="button"
            role="radio"
            aria-checked={k.kind === kindId}
            onClick={() => chooseKind(k.kind)}
            className={cn(
              "flex items-center gap-2 rounded-md border px-3 py-1.5 text-sm transition-colors",
              k.kind === kindId
                ? "border-primary bg-primary text-primary-foreground"
                : "hover:bg-accent text-muted-foreground hover:text-foreground",
            )}
          >
            <span className={cn("contents", k.kind === kindId && "[&_svg]:rounded-sm [&_svg]:bg-white [&_svg]:p-px")}>
              <DbIcon kind={k.kind} className="size-4" />
            </span>
            {k.label}
          </button>
        ))}
      </div>
      <div className="flex flex-wrap items-start gap-4">
        <Field label="Connection name">
          <Input
            className="w-44 font-mono"
            value={name}
            disabled={!!current}
            onChange={(e) => setName(e.target.value.toLowerCase())}
            suggestion={current ? undefined : suggestedName}
            aria-invalid={badName || undefined}
          />
        </Field>
        {kind.fields.map((f) => (
          <Field key={f.key} label={f.label + (f.required || f.type === "bool" ? "" : " (optional)")} help={f.help}>
            {f.type === "select" ? (
              <select
                className={cn(selectClass, "w-40")}
                value={String(values[f.key] ?? "")}
                onChange={(e) => setValues((v) => ({ ...v, [f.key]: e.target.value }))}
              >
                {f.options.map(([value, label]) => (
                  <option key={value} value={value}>
                    {label}
                  </option>
                ))}
              </select>
            ) : f.type === "bool" ? (
              <label className="flex h-9 items-center gap-2">
                <input
                  type="checkbox"
                  className="accent-primary size-4"
                  checked={!!values[f.key]}
                  onChange={(e) => setValues((v) => ({ ...v, [f.key]: e.target.checked }))}
                />
                {values[f.key] ? "yes" : "no"}
              </label>
            ) : (
              <Input
                type={f.type === "password" ? "password" : f.type === "number" ? "number" : "text"}
                className={f.type === "number" ? "w-24" : f.key === "host" ? "w-56" : "w-44"}
                value={String(values[f.key] ?? "")}
                autoComplete={f.type === "password" ? "new-password" : "off"}
                onFocus={(e) => f.type === "password" && e.target.value === "********" && e.target.select()}
                onChange={(e) => setValues((v) => ({ ...v, [f.key]: e.target.value }))}
                suggestion={f.key === "host" ? "localhost" : undefined}
              />
            )}
          </Field>
        ))}
      </div>
      {save.error && <ErrorAlert title="Not saved" error={save.error} />}
      <div className="flex items-center gap-2">
        <Button onClick={submit} disabled={save.isPending || missingFields.length > 0 || badName}>
          {save.isPending && <Loader2 className="animate-spin" />} Save and test
        </Button>
        <Button variant="ghost" onClick={() => onDone(null)}>
          Cancel
        </Button>
        {missingFields.length > 0 ? (
          <span className="text-destructive text-xs">Fill in: {missingFields.join(", ")}</span>
        ) : badName ? (
          <span className="text-destructive text-xs">
            Connection name: lowercase letters, digits and _, starting with a letter
          </span>
        ) : (
          <span className="text-muted-foreground text-xs">
            Saved on the Prooflix server only, readable by its user; jobs refer to it by name.
          </span>
        )}
      </div>
    </div>
  )
}

function Field({ label, help, children }: { label: string; help?: string | null; children: React.ReactNode }) {
  return (
    <div className="grid gap-1">
      <span className="text-muted-foreground text-xs" title={help ?? undefined}>
        {label}
      </span>
      {children}
    </div>
  )
}

/** Run pages belong to the Pipelines tab: open them only for users who have it. */
function useCanOpenRuns(): boolean {
  const auth = useAuthStatus().data
  return !auth?.enabled || !!auth.user?.visible_tabs.includes("pipelines")
}

// ------------------------------------------------------------ Database CDC
/** Whether a connection's database can be captured: each requirement, and the statement that fixes it. */
function CdcReadiness({ connection }: { connection: DbConnection }) {
  const check = useCdcCheck(connection.name)
  // A check takes milliseconds and usually finds the same answer: keep the spinner a moment and show when it ran.
  const [checking, setChecking] = useState(false)
  const recheck = async () => {
    setChecking(true)
    await Promise.all([check.refetch(), new Promise((done) => setTimeout(done, 700))])
    setChecking(false)
  }
  const busy = checking || check.isFetching
  return (
    <div className="rounded-md border">
      <div className="flex items-center gap-2 border-b px-3 py-2 text-sm">
        <DbIcon kind={connection.kind} className="size-4" />
        <span className="font-mono font-medium">{connection.name}</span>
        {check.data &&
          (check.data.ready ? (
            <Badge variant="outline" className="text-status-succeeded">
              <CheckCircle2 /> ready
            </Badge>
          ) : (
            <Badge variant="outline" className="text-destructive">
              <XCircle /> not ready
            </Badge>
          ))}
        <span className="text-muted-foreground ml-auto text-xs whitespace-nowrap" aria-live="polite">
          {busy
            ? "Checking…"
            : check.dataUpdatedAt > 0 &&
              `Checked ${new Date(check.dataUpdatedAt).toLocaleTimeString([], { hour: "2-digit", minute: "2-digit", second: "2-digit" })}`}
        </span>
        <Button size="sm" variant="outline" onClick={recheck} disabled={busy} title="Check again">
          <RefreshCw className={busy ? "animate-spin" : undefined} /> {busy ? "Checking" : "Check"}
        </Button>
      </div>
      {check.error ? (
        <div className="p-3">
          <ErrorAlert title={`Can't check ${connection.name}`} error={check.error} />
        </div>
      ) : check.isLoading ? (
        <Skeleton className="m-3 h-12" />
      ) : (
        <ul className="grid gap-1.5 p-3 text-sm">
          {check.data?.checks.map((c) => (
            <li key={c.key} className="grid grid-cols-[1rem_minmax(0,1fr)] items-start gap-x-2">
              {c.ok ? (
                <CheckCircle2 className="text-status-succeeded mt-0.5 size-4" />
              ) : (
                <XCircle className="text-destructive mt-0.5 size-4" />
              )}
              <span>
                {c.label} <span className="text-muted-foreground text-xs">· {c.detail}</span>
              </span>
              {c.fix && (
                <code className="bg-muted col-start-2 mt-1 block rounded px-2 py-1 font-mono text-xs break-all">
                  {c.fix}
                </code>
              )}
            </li>
          ))}
        </ul>
      )}
    </div>
  )
}

// ------------------------------------------------------------ Kafka
/** A Kafka job: its connection, the topics it reads (each into a bronze table), how values are read, its trigger. */
function KafkaJobEditor({
  job,
  connections,
  initialConnection = null,
  onDone,
}: {
  job: IngestionJob | null
  connections: DbConnection[]
  /** a new job's connection (from that connection's "Choose topics") */
  initialConnection?: string | null
  onDone: () => void
}) {
  const [id, setId] = useState(job?.id ?? "")
  const [idTouched, setIdTouched] = useState(!!job)
  const [name, setName] = useState(job?.name ?? "")
  const [connection, setConnection] = useState(job?.connection ?? initialConnection ?? connections[0]?.name ?? "")
  const [startDate, setStartDate] = useState(job?.start_date ?? "")
  const [picked, setPicked] = useState<Map<string, JobTable>>(
    () => new Map((job?.tables ?? []).map((t) => [t.source, t])),
  )
  const trigger = useTrigger(job?.schedule)
  const [continuous, setContinuous] = useState(job?.continuous ?? false)
  const topics = useKafkaTopics(connection || null)
  const save = useSaveIngestionJob()
  const allJobs = useIngestionJobs()
  const pipelines = usePipelines()
  useEffect(() => {
    if (!idTouched && connection)
      setId(slug(connection).startsWith("kafka") ? slug(connection) : `kafka_${slug(connection)}`)
  }, [connection, idTouched])
  const takenBy = useMemo(() => {
    const m = new Map<string, string>()
    for (const j of allJobs.data?.jobs ?? []) if (j.id !== job?.id) for (const t of j.tables) m.set(t.target, j.id)
    return m
  }, [allJobs.data, job?.id])
  const existingJob = !job ? allJobs.data?.jobs.find((j) => j.id === id) : undefined
  const takenById = !job && !!(existingJob ? existingJob.method !== "stream" : pipelines.data?.some((p) => p.id === id))
  const clashes = [...picked.values()].filter((t) => takenBy.has(t.target))
  const toggle = (topic: string) =>
    setPicked((prev) => {
      const next = new Map(prev)
      if (next.has(topic)) next.delete(topic)
      else next.set(topic, { source: topic, target: slug(topic), columns: [], watermark: null, format: "json" })
      return next
    })
  const update = (topic: string, change: Partial<JobTable>) =>
    setPicked((prev) => new Map(prev).set(topic, { ...prev.get(topic)!, ...change }))
  // the "All N topics" box: tick every topic (keeping the settings of those already ticked), or untick them all
  const names = (topics.data ?? []).map((t) => t.name)
  const allPicked = names.length > 0 && names.every((n) => picked.has(n))
  const somePicked = names.some((n) => picked.has(n))
  const toggleAll = () =>
    setPicked((prev) => {
      const next = new Map(prev)
      for (const n of names)
        if (allPicked) next.delete(n)
        else if (!next.has(n)) next.set(n, { source: n, target: slug(n), columns: [], watermark: null, format: "json" })
      return next
    })
  const submit = () =>
    save.mutate(
      {
        id,
        createOnly: !job && !existingJob,
        body: {
          method: "stream",
          name: name.trim() || null,
          connection,
          start_date: startDate || null,
          schedule: continuous ? null : trigger.schedule,
          continuous,
          tables: [...picked.values()],
        },
      },
      { onSuccess: onDone },
    )

  return (
    <Card className="gap-0 py-0">
      <CardHeader className="flex flex-row items-center gap-3 border-b px-4 py-3">
        <CardTitle className="flex-1 text-base">{job ? `Edit ${job.name}` : "New Kafka job"}</CardTitle>
        <Button variant="ghost" size="sm" onClick={onDone}>
          <X /> Close
        </Button>
      </CardHeader>
      <CardContent className="grid gap-5 px-4 py-4 text-sm">
        <div className="flex flex-wrap items-end gap-4">
          <Field label="Job id (the pipeline it is saved as)">
            <Input
              className="w-56 font-mono"
              value={id}
              disabled={!!job}
              onChange={(e) => {
                setIdTouched(true)
                setId(e.target.value.toLowerCase())
              }}
              placeholder="kafka_events"
            />
          </Field>
          <Field label="Name (optional)">
            <Input className="w-56" value={name} onChange={(e) => setName(e.target.value)} suggestion={id} />
          </Field>
          <Field label="Kafka connection">
            <select
              className={cn(selectClass, "w-56")}
              value={connection}
              onChange={(e) => {
                setConnection(e.target.value)
                setPicked(new Map())
              }}
            >
              {connections.map((c) => (
                <option key={c.name} value={c.name}>
                  {c.name} ({c.jdbc_url})
                </option>
              ))}
            </select>
          </Field>
          <Field label="Start date (first run reads messages from here on)">
            <div className="flex items-center gap-1">
              <Input type="date" className="w-44" value={startDate} onChange={(e) => setStartDate(e.target.value)} />
              {startDate && (
                <Button variant="ghost" size="sm" onClick={() => setStartDate("")} aria-label="Clear the start date">
                  <X />
                </Button>
              )}
            </div>
          </Field>
        </div>
        {!startDate && (
          <p className="text-muted-foreground -mt-3 text-xs">
            No start date: the first run starts from the system start date (PROOFLIX_START_DATE), or from the earliest
            message Kafka keeps.
          </p>
        )}

        <div className="grid gap-2">
          <div className="flex items-center gap-3">
            <span className="font-medium">Topics</span>
            <span className="text-muted-foreground">{picked.size} selected</span>
            <Button
              size="sm"
              variant="ghost"
              className="ml-auto"
              onClick={() => topics.refetch()}
              disabled={topics.isFetching || !connection}
            >
              <RefreshCw className={topics.isFetching ? "animate-spin" : undefined} /> Refresh
            </Button>
          </div>
          {topics.error && <ErrorAlert title={`Can't list the topics of ${connection}`} error={topics.error} />}
          {topics.isLoading ? (
            <Skeleton className="h-24" />
          ) : (
            <div className="max-h-[28rem] overflow-y-auto rounded-md border">
              {topics.data?.length === 0 && <p className="text-muted-foreground p-3">The cluster has no topics.</p>}
              {names.length > 1 && (
                <label className="bg-muted/40 sticky top-0 z-10 flex items-center gap-2 border-b px-3 py-1.5 text-sm">
                  <input
                    type="checkbox"
                    className="accent-primary size-4"
                    aria-label="Select all topics"
                    checked={allPicked}
                    ref={(el) => {
                      if (el) el.indeterminate = somePicked && !allPicked
                    }}
                    onChange={toggleAll}
                  />
                  <span className="font-medium">All {names.length} topics</span>
                </label>
              )}
              {topics.data?.map((t) => {
                const chosen = picked.get(t.name)
                return (
                  <div
                    key={t.name}
                    className={cn(
                      "flex flex-wrap items-center gap-3 border-b px-3 py-1.5 last:border-b-0",
                      chosen && "bg-accent/30",
                    )}
                  >
                    <label className="flex min-w-48 items-center gap-2">
                      <input
                        type="checkbox"
                        className="accent-primary size-4"
                        aria-label={`Read ${t.name}`}
                        checked={!!chosen}
                        onChange={() => toggle(t.name)}
                      />
                      <span className="font-mono">{t.name}</span>
                    </label>
                    <span className="text-muted-foreground text-xs">
                      {t.partitions} partition{t.partitions === 1 ? "" : "s"} · {t.messages.toLocaleString()} messages
                    </span>
                    {chosen && (
                      <div className="ml-auto flex flex-wrap items-center gap-2">
                        <span className="text-muted-foreground font-mono text-xs">→ bronze.</span>
                        <Input
                          aria-label={`Bronze table of ${t.name}`}
                          className="h-8 w-48 font-mono"
                          value={chosen.target}
                          aria-invalid={takenBy.has(chosen.target) || undefined}
                          onChange={(e) => update(t.name, { target: e.target.value.toLowerCase() })}
                        />
                        <select
                          aria-label={`How ${t.name}'s messages are read`}
                          className={cn(selectClass, "h-8")}
                          value={chosen.format ?? "json"}
                          onChange={(e) => update(t.name, { format: e.target.value as "json" | "text" })}
                        >
                          <option value="json">JSON: fields become columns</option>
                          <option value="text">Text: key and value columns</option>
                        </select>
                      </div>
                    )}
                  </div>
                )
              })}
            </div>
          )}
          {/* topics chosen earlier that the cluster no longer has */}
          {topics.data &&
            [...picked.keys()]
              .filter((n) => !topics.data.some((t) => t.name === n))
              .map((n) => (
                <p key={n} className="text-destructive text-xs">
                  {n} is not in the cluster any more.{" "}
                  <button className="underline" onClick={() => toggle(n)}>
                    Remove it
                  </button>
                </p>
              ))}
        </div>

        <div className="grid gap-3">
          <span className="font-medium">Trigger</span>
          <RunModeChoice continuous={continuous} onChange={setContinuous} />
          {!continuous && <TriggerFields trigger={trigger} manualText="The job runs only when you click Run now." />}
        </div>

        {clashes.length > 0 && (
          <p className="text-destructive text-sm">
            {clashes.map((t) => `bronze.${t.target} (job ${takenBy.get(t.target)})`).join(", ")}: another job already
            writes it. Choose another name.
          </p>
        )}
        {existingJob && !takenById && (
          <p className="text-sm text-amber-700 dark:text-amber-400">
            The job {existingJob.id} already exists: saving replaces its topics, start date and trigger.
          </p>
        )}
        {takenById && (
          <ErrorAlert title="Choose another job id" error={new Error(`'${id}' is already used by another pipeline.`)} />
        )}
        {save.error && <ErrorAlert title="Not saved" error={save.error} />}
        <div className="flex items-center gap-2">
          <Button
            onClick={submit}
            disabled={
              save.isPending ||
              !id ||
              !connection ||
              picked.size === 0 ||
              (trigger.blocked && !continuous) ||
              takenById ||
              clashes.length > 0
            }
          >
            {save.isPending && <Loader2 className="animate-spin" />}{" "}
            {job ? "Save job" : existingJob ? "Update existing job" : "Create job"}
          </Button>
          <Button variant="ghost" onClick={onDone}>
            Cancel
          </Button>
        </div>
      </CardContent>
    </Card>
  )
}

const FILE_FORMATS = [
  { value: "csv", label: "CSV (with a header row)" },
  { value: "json", label: "JSON (one record per line)" },
  { value: "parquet", label: "Parquet" },
  { value: "avro", label: "Avro" },
] as const

const formatBytes = (n: number) =>
  n < 1024
    ? `${n} B`
    : n < 1 << 20
      ? `${(n / 1024).toFixed(1)} KB`
      : n < 1 << 30
        ? `${(n / (1 << 20)).toFixed(1)} MB`
        : `${(n / (1 << 30)).toFixed(1)} GB`

/** A Cloud storage job: folders of one bucket, each into its bronze table, with the files' format. */
function FilesJobEditor({
  job,
  connections,
  onDone,
}: {
  job: IngestionJob | null
  connections: DbConnection[]
  onDone: () => void
}) {
  const [id, setId] = useState(job?.id ?? "")
  const [idTouched, setIdTouched] = useState(!!job)
  const [name, setName] = useState(job?.name ?? "")
  const [connection, setConnection] = useState(job?.connection ?? connections[0]?.name ?? "")
  const [startDate, setStartDate] = useState(job?.start_date ?? "")
  const [filter, setFilter] = useState("")
  const [picked, setPicked] = useState<Map<string, JobTable>>(
    () => new Map((job?.tables ?? []).map((t) => [t.source, t])),
  )
  const trigger = useTrigger(job?.schedule)
  const [continuous, setContinuous] = useState(job?.continuous ?? false)
  const folders = useStorageFolders(connection || null)
  const save = useSaveIngestionJob()
  const allJobs = useIngestionJobs()
  const pipelines = usePipelines()
  useEffect(() => {
    if (!idTouched && connection) setId(`files_${slug(connection)}`)
  }, [connection, idTouched])
  const takenBy = useMemo(() => {
    const m = new Map<string, string>()
    for (const j of allJobs.data?.jobs ?? []) if (j.id !== job?.id) for (const t of j.tables) m.set(t.target, j.id)
    return m
  }, [allJobs.data, job?.id])
  const existingJob = !job ? allJobs.data?.jobs.find((j) => j.id === id) : undefined
  const takenById = !job && !!(existingJob ? existingJob.method !== "files" : pipelines.data?.some((p) => p.id === id))
  const clashes = [...picked.values()].filter((t) => takenBy.has(t.target))
  const unformatted = [...picked.values()].filter((t) => !t.format)
  const shown = (folders.data ?? []).filter((f) => f.name.toLowerCase().includes(filter.toLowerCase()))
  const targetOf = (folder: string) => slug(folder.split("/").filter(Boolean).pop() ?? "") || "files"
  const toggle = (folder: string, format: JobTable["format"]) =>
    setPicked((prev) => {
      const next = new Map(prev)
      if (next.has(folder)) next.delete(folder)
      else next.set(folder, { source: folder, target: targetOf(folder), columns: [], watermark: null, format })
      return next
    })
  const update = (folder: string, change: Partial<JobTable>) =>
    setPicked((prev) => new Map(prev).set(folder, { ...prev.get(folder)!, ...change }))
  const submit = () =>
    save.mutate(
      {
        id,
        createOnly: !job && !existingJob,
        body: {
          method: "files",
          name: name.trim() || null,
          connection,
          start_date: startDate || null,
          schedule: continuous ? null : trigger.schedule,
          continuous,
          tables: [...picked.values()],
        },
      },
      { onSuccess: onDone },
    )

  return (
    <Card className="gap-0 py-0">
      <CardHeader className="flex flex-row items-center gap-3 border-b px-4 py-3">
        <CardTitle className="flex-1 text-base">{job ? `Edit ${job.name}` : "New Cloud storage job"}</CardTitle>
        <Button variant="ghost" size="sm" onClick={onDone}>
          <X /> Close
        </Button>
      </CardHeader>
      <CardContent className="grid gap-5 px-4 py-4 text-sm">
        <div className="flex flex-wrap items-end gap-4">
          <Field label="Job id (the pipeline it is saved as)">
            <Input
              className="w-56 font-mono"
              value={id}
              disabled={!!job}
              onChange={(e) => {
                setIdTouched(true)
                setId(e.target.value.toLowerCase())
              }}
              placeholder="files_landing"
            />
          </Field>
          <Field label="Name (optional)">
            <Input className="w-56" value={name} onChange={(e) => setName(e.target.value)} suggestion={id} />
          </Field>
          <Field label="Storage connection">
            <select
              className={cn(selectClass, "w-64")}
              value={connection}
              onChange={(e) => {
                setConnection(e.target.value)
                setPicked(new Map())
              }}
            >
              {connections.map((c) => (
                <option key={c.name} value={c.name}>
                  {c.name} ({c.jdbc_url})
                </option>
              ))}
            </select>
          </Field>
          <Field label="Start date (first run reads files written from here on)">
            <div className="flex items-center gap-1">
              <Input type="date" className="w-44" value={startDate} onChange={(e) => setStartDate(e.target.value)} />
              {startDate && (
                <Button variant="ghost" size="sm" onClick={() => setStartDate("")} aria-label="Clear the start date">
                  <X />
                </Button>
              )}
            </div>
          </Field>
        </div>
        {!startDate && (
          <p className="text-muted-foreground -mt-3 text-xs">
            No start date: the first run reads the files written since the system start date (PROOFLIX_START_DATE), or
            every file.
          </p>
        )}

        <div className="grid gap-2">
          <div className="flex flex-wrap items-center gap-3">
            <span className="font-medium">Folders</span>
            <span className="text-muted-foreground">{picked.size} selected</span>
            <Input
              className="h-8 w-56"
              placeholder="Filter folders"
              aria-label="Filter folders"
              value={filter}
              onChange={(e) => setFilter(e.target.value)}
            />
            <Button
              size="sm"
              variant="ghost"
              className="ml-auto"
              onClick={() => folders.refetch()}
              disabled={folders.isFetching || !connection}
            >
              <RefreshCw className={folders.isFetching ? "animate-spin" : undefined} /> Refresh
            </Button>
          </div>
          <p className="text-muted-foreground text-xs">
            Each folder that holds files can be a table: the files directly in it are read (not those in its
            sub-folders).
          </p>
          {folders.error && <ErrorAlert title={`Can't list the files of ${connection}`} error={folders.error} />}
          {folders.isLoading ? (
            <Skeleton className="h-24" />
          ) : (
            <div className="max-h-[28rem] overflow-y-auto rounded-md border">
              {folders.data?.length === 0 && <p className="text-muted-foreground p-3">The bucket has no files.</p>}
              {folders.data && folders.data.length > 0 && shown.length === 0 && (
                <p className="text-muted-foreground p-3">No folder matches the filter.</p>
              )}
              {shown.map((f) => {
                const chosen = picked.get(f.name)
                return (
                  <div
                    key={f.name}
                    className={cn(
                      "flex flex-wrap items-center gap-3 border-b px-3 py-1.5 last:border-b-0",
                      chosen && "bg-accent/30",
                    )}
                  >
                    <label className="flex min-w-56 items-center gap-2">
                      <input
                        type="checkbox"
                        className="accent-primary size-4"
                        aria-label={`Read ${f.name || "the top folder"}`}
                        checked={!!chosen}
                        onChange={() => toggle(f.name, f.format)}
                      />
                      <span className="font-mono">{f.name ? `${f.name}/` : "(top of the bucket)"}</span>
                    </label>
                    <span className="text-muted-foreground text-xs">
                      {f.files.toLocaleString()} file{f.files === 1 ? "" : "s"} · {formatBytes(f.bytes)}
                      {f.format ? ` · ${f.format}` : ""}
                      {f.modified ? ` · newest ${formatDateTime(f.modified)}` : ""}
                    </span>
                    {chosen && (
                      <div className="ml-auto flex flex-wrap items-center gap-2">
                        <span className="text-muted-foreground font-mono text-xs">→ bronze.</span>
                        <Input
                          aria-label={`Bronze table of ${f.name || "the top folder"}`}
                          className="h-8 w-48 font-mono"
                          value={chosen.target}
                          aria-invalid={takenBy.has(chosen.target) || undefined}
                          onChange={(e) => update(f.name, { target: e.target.value.toLowerCase() })}
                        />
                        <select
                          aria-label={`Format of the files in ${f.name || "the top folder"}`}
                          className={cn(selectClass, "h-8")}
                          value={chosen.format ?? ""}
                          aria-invalid={!chosen.format || undefined}
                          onChange={(e) => update(f.name, { format: e.target.value as JobTable["format"] })}
                        >
                          {!chosen.format && <option value="">Choose the format…</option>}
                          {FILE_FORMATS.map((o) => (
                            <option key={o.value} value={o.value}>
                              {o.label}
                            </option>
                          ))}
                        </select>
                      </div>
                    )}
                  </div>
                )
              })}
            </div>
          )}
          {/* folders chosen earlier that the bucket no longer has files in */}
          {folders.data &&
            [...picked.keys()]
              .filter((n) => !folders.data.some((f) => f.name === n))
              .map((n) => (
                <p key={n} className="text-destructive text-xs">
                  {n || "The top of the bucket"} has no files any more.{" "}
                  <button className="underline" onClick={() => toggle(n, null)}>
                    Remove it
                  </button>
                </p>
              ))}
        </div>

        <div className="grid gap-3">
          <span className="font-medium">Trigger</span>
          <RunModeChoice continuous={continuous} onChange={setContinuous} />
          {!continuous && <TriggerFields trigger={trigger} manualText="The job runs only when you click Run now." />}
        </div>

        {clashes.length > 0 && (
          <p className="text-destructive text-sm">
            {clashes.map((t) => `bronze.${t.target} (job ${takenBy.get(t.target)})`).join(", ")}: another job already
            writes it. Choose another name.
          </p>
        )}
        {unformatted.length > 0 && (
          <p className="text-destructive text-sm">
            Choose the format of {unformatted.map((t) => t.source || "the top folder").join(", ")}.
          </p>
        )}
        {existingJob && !takenById && (
          <p className="text-sm text-amber-700 dark:text-amber-400">
            The job {existingJob.id} already exists: saving replaces its folders, start date and trigger.
          </p>
        )}
        {takenById && (
          <ErrorAlert title="Choose another job id" error={new Error(`'${id}' is already used by another pipeline.`)} />
        )}
        {save.error && <ErrorAlert title="Not saved" error={save.error} />}
        <div className="flex items-center gap-2">
          <Button
            onClick={submit}
            disabled={
              save.isPending ||
              !id ||
              !connection ||
              picked.size === 0 ||
              (trigger.blocked && !continuous) ||
              takenById ||
              clashes.length > 0 ||
              unformatted.length > 0
            }
          >
            {save.isPending && <Loader2 className="animate-spin" />}{" "}
            {job ? "Save job" : existingJob ? "Update existing job" : "Create job"}
          </Button>
          <Button variant="ghost" onClick={onDone}>
            Cancel
          </Button>
        </div>
      </CardContent>
    </Card>
  )
}

/** Scheduled (runs on its trigger, then stops) or continuous (runs all the time, changes land within seconds). */
function RunModeChoice({ continuous, onChange }: { continuous: boolean; onChange: (c: boolean) => void }) {
  const options = [
    {
      value: false,
      title: "Scheduled",
      text: "Runs on its schedule (or when started), applies what is new, then stops.",
    },
    {
      value: true,
      title: "Continuous",
      text: "Runs all the time and applies changes within seconds. Stop pauses it; it starts again by itself after a failure or a server restart.",
    },
  ]
  return (
    <div role="radiogroup" aria-label="How the job runs" className="grid max-w-3xl gap-2 sm:grid-cols-2">
      {options.map((o) => (
        <button
          key={o.title}
          type="button"
          role="radio"
          aria-checked={continuous === o.value}
          onClick={() => onChange(o.value)}
          className={cn(
            "grid gap-0.5 rounded-md border p-3 text-left transition-colors",
            continuous === o.value ? "border-primary ring-primary/20 ring-2" : "hover:bg-accent",
          )}
        >
          <span className="font-medium">{o.title}</span>
          <span className="text-muted-foreground text-xs">{o.text}</span>
        </button>
      ))}
    </div>
  )
}

/** Seconds (then minutes) since `since`, counting up while shown. */
function Elapsed({ since }: { since: string }) {
  const [now, setNow] = useState(() => Date.now())
  useEffect(() => {
    const timer = setInterval(() => setNow(Date.now()), 1000)
    return () => clearInterval(timer)
  }, [])
  const seconds = Math.max(0, Math.round((now - new Date(since).getTime()) / 1000))
  return <>{seconds < 60 ? `${seconds} s` : `${Math.floor(seconds / 60)} min ${seconds % 60} s`}</>
}
