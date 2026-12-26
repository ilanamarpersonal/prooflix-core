import { useEffect, useState } from "react"
import { Link, useSearchParams } from "react-router"
import { CheckCircle2, Pencil, Play, Plug, Plus, Trash2, TriangleAlert, XCircle } from "lucide-react"

import { ConnectionForm, Field, slug } from "@/components/connection-form"
import { DbIcon } from "@/components/db-icon"
import { activeRunsByPipeline } from "@/components/running-badge"
import { StatusBadge } from "@/components/status-badge"
import { StopButton } from "@/components/stop-button"
import { TriggerFields, useTrigger } from "@/components/trigger-card"
import { ErrorAlert } from "@prooflix/ui/app/error-alert"
import { PageHeader } from "@prooflix/ui/app/page-header"
import { Alert, AlertDescription, AlertTitle } from "@prooflix/ui/components/ui/alert"
import { Button } from "@prooflix/ui/components/ui/button"
import { Card, CardContent } from "@prooflix/ui/components/ui/card"
import { Input } from "@prooflix/ui/components/ui/input"
import { Skeleton } from "@prooflix/ui/components/ui/skeleton"
import { Table, TableBody, TableCell, TableHead, TableHeader, TableRow } from "@prooflix/ui/components/ui/table"
import {
  ApiError,
  api,
  useAuthStatus,
  useCatalog,
  useDbConnections,
  useDbExports,
  useDbKinds,
  useDeleteDbConnection,
  useDeleteDbExport,
  useRunDbExport,
  useRuns,
  useSaveDbExport,
} from "@/lib/api"
import { describeCron } from "@/lib/schedule"
import type { CatalogSchema, DbExport, DbExports } from "@/lib/types"
import { cn, formatDateTime } from "@/lib/utils"

const selectClass =
  "border-input bg-background h-9 rounded-md border px-2 text-sm shadow-xs outline-none focus-visible:ring-[3px] focus-visible:ring-ring/50"

const plural = (n: number, word: string) => `${n.toLocaleString()} ${word}${n === 1 ? "" : "s"}`

/** A tenant's gold schema ("tenant1.gold"): the only layer that is exported to databases. */
const isGold = (s: CatalogSchema) => /^\w+\.gold$/.test(s.name)

/**
 * Gold tables copied out to a database: the exports there are, and the form of a new or changed one.
 * The Catalog opens it with what is selected there (?table=tenant1.gold.balances or ?schema=tenant1.gold):
 * a new export with those tables ticked.
 */
export function ExportsPage() {
  const exports = useDbExports()
  const catalog = useCatalog()
  const [params, setParams] = useSearchParams()
  const [asked] = useState(() => ({ table: params.get("table"), schema: params.get("schema") }))
  const hasParams = params.size > 0
  useEffect(() => {
    if (hasParams) setParams({}, { replace: true }) // used once: coming back to this screen shows the list
  }, [hasParams, setParams])
  const columns = Object.fromEntries(
    (catalog.data ?? [])
      .filter(isGold)
      .flatMap((s) => s.tables.map((t) => [`${s.name}.${t.name}`, t.columns.map((c) => c.name)])),
  )
  const tables = Object.keys(columns)
  const picked = tables.filter((t) => t === asked.table || (!!asked.schema && t.startsWith(`${asked.schema}.`)))
  // "new", an export's id, or null: only the list
  const [editing, setEditing] = useState<string | null>(asked.table || asked.schema ? "new" : null)
  const all = exports.data?.exports ?? []
  const current = all.find((e) => e.id === editing) ?? null
  const loading = exports.isLoading || catalog.isLoading
  const showForm = !loading && !!exports.data && (editing === "new" || !!current)

  return (
    <>
      <PageHeader
        title="Exports"
        description="Copies gold tables to PostgreSQL, MySQL, SQL Server, Oracle or ClickHouse, by hand or on a schedule. Each run overwrites the table in the database, or merges the gold rows into it by key: you choose for each table."
        actions={
          <Button onClick={() => setEditing("new")} disabled={loading || !exports.data || editing === "new"}>
            <Plus /> New export
          </Button>
        }
      />
      <div className="grid grid-cols-1 gap-4">
        {exports.error && <ErrorAlert error={exports.error} />}
        {catalog.error && <ErrorAlert title="Could not list the gold tables" error={catalog.error} />}
        {exports.data && !exports.data.task_ready && (
          <ErrorAlert
            title="This workspace can't run exports"
            error={
              new Error("It has no src/runtime/spark_session.py (the workspace's Spark runtime, which exports use).")
            }
          />
        )}
        {loading && <Skeleton className="h-32" />}
        {showForm && exports.data && (
          <Card className="py-4">
            <CardContent className="grid grid-cols-1 gap-4 px-4">
              <h2 className="font-medium">{current ? `Edit ${current.name}` : "New export"}</h2>
              <ExportForm
                key={current?.id ?? "new"}
                current={current}
                data={exports.data}
                columns={columns}
                picked={picked}
                onDone={() => setEditing(null)}
                onCancel={() => setEditing(null)}
              />
            </CardContent>
          </Card>
        )}
        {all.length > 0 ? (
          <Card className="gap-0 overflow-hidden py-0">
            <ExportList exports={all} editing={editing} onEdit={setEditing} />
          </Card>
        ) : (
          !loading &&
          !showForm &&
          exports.data && (
            <Card className="text-muted-foreground p-6 text-sm">
              No exports yet. Click New export to choose a database and the gold tables to copy to it.
            </Card>
          )
        )}
      </div>
    </>
  )
}

/** Where a ticked gold table goes, and how. */
interface Target {
  table: string
  mode: "overwrite" | "merge"
  keys: string[]
}

const newTarget = (source: string): Target => ({ table: source.split(".")[2], mode: "overwrite", keys: [] })

function ExportForm({
  current,
  data,
  columns,
  picked,
  onDone,
  onCancel,
}: {
  current: DbExport | null
  data: DbExports
  /** the gold tables of the Catalog, with their columns */
  columns: Record<string, string[]>
  picked: string[]
  onDone: () => void
  onCancel: () => void
}) {
  const [connection, setConnection] = useState(current?.connection ?? data.destinations[0]?.name ?? "")
  const [name, setName] = useState(current?.name ?? "")
  const [schema, setSchema] = useState<string | null>(current?.tables[0]?.schema ?? null) // null: the default
  const tables = Object.keys(columns)
  // the ticked gold tables
  const [targets, setTargets] = useState<Record<string, Target>>(() =>
    Object.fromEntries(
      current
        ? current.tables.map((t) => [t.source, { table: t.table, mode: t.mode ?? "overwrite", keys: t.keys ?? [] }])
        : picked.map((t) => [t, newTarget(t)]),
    ),
  )
  const trigger = useTrigger(current?.schedule)
  const save = useSaveDbExport()

  const destination = data.destinations.find((d) => d.name === connection)
  const where = schema ?? destination?.default_schema ?? ""
  // tables of a saved export that are no longer in the Catalog stay listed, to be unticked
  const listed = [...tables, ...Object.keys(targets).filter((t) => !tables.includes(t))]
  const chosen = listed.filter((t) => t in targets)
  const suggestedName = chosen.length
    ? `${chosen.length === 1 ? chosen[0].split(".")[2] : plural(chosen.length, "gold table")} to ${connection}`
    : ""
  const title = name.trim() || suggestedName

  const exists =
    save.error instanceof ApiError && save.error.status === 409
      ? ((save.error.detail as { code?: string; tables?: string[] } | undefined)?.tables ?? [])
      : []
  // a changed form is a new question: the tables that were there may not be the ones chosen now
  const change = (apply: () => void) => {
    save.reset()
    apply()
  }

  const setTarget = (source: string, part: Partial<Target>) =>
    change(() => setTargets((all) => ({ ...all, [source]: { ...all[source], ...part } })))
  // of the tables that are in the database already, those whose rows would all go
  const replaced = exists.filter((e) =>
    chosen.some((t) => targets[t].mode === "overwrite" && e === `${where.trim()}.${targets[t].table.trim()}`),
  )
  const merged = exists.filter((e) => !replaced.includes(e))

  const submit = (run: boolean, replaceExisting = false) => {
    const taken = new Set(data.exports.map((e) => e.id))
    const base = `export_${slug(title)}`.slice(0, 80)
    let id = base
    for (let i = 2; taken.has(id); i++) id = `${base}_${i}`
    save.mutate(
      {
        id: current?.id ?? id,
        body: {
          name: title,
          connection,
          tables: chosen.map((source) => ({
            ...targets[source],
            source,
            schema: where.trim(),
            table: targets[source].table.trim(),
          })),
          schedule: trigger.schedule,
        },
        createOnly: !current,
        replaceExisting,
        run,
      },
      { onSuccess: onDone },
    )
  }
  const [lastRun, setLastRun] = useState(true)
  const start = (run: boolean) => {
    setLastRun(run)
    submit(run)
  }

  const keyless = chosen.find((t) => targets[t].mode === "merge" && !targets[t].keys.length)
  const missing = !connection
    ? "Add a connection first"
    : !chosen.length
      ? "Tick at least one table"
      : !where.trim() || chosen.some((t) => !targets[t].table.trim())
        ? "Fill in the schema and the table names"
        : keyless
          ? `Choose the key columns of ${keyless}`
          : null
  const blocked = !!missing || trigger.blocked || !data.task_ready

  return (
    <div className="grid grid-cols-1 gap-4">
      <ConnectionPicker
        value={connection}
        destinations={data.destinations}
        onChange={(c) =>
          change(() => {
            setConnection(c)
            setSchema(null)
          })
        }
      />
      <div className="flex flex-wrap items-start gap-4">
        <Field label={/mysql|clickhouse/.test(destination?.kind ?? "") ? "Into the database" : "Into the schema"}>
          <Input
            className="w-44 font-mono"
            value={where}
            onChange={(e) => change(() => setSchema(e.target.value))}
            disabled={!connection}
          />
        </Field>
        <Field label="Export name">
          <Input
            className="w-60 sm:w-96"
            value={name}
            placeholder={suggestedName}
            onChange={(e) => setName(e.target.value)}
            aria-label="Export name"
          />
        </Field>
      </div>

      <div className="grid gap-1">
        <span className="text-muted-foreground text-xs">
          Gold tables, their names in the database, and what each run does
        </span>
        {!listed.length ? (
          <p className="text-muted-foreground text-sm">There are no gold tables in the Catalog yet.</p>
        ) : (
          <div className="grid max-h-96 gap-1 overflow-auto rounded-md border p-2">
            {listed.map((t) => (
              <div key={t} className="flex min-h-8 flex-wrap items-center gap-x-3 gap-y-1 text-sm">
                <label className="flex min-w-0 flex-1 basis-56 items-center gap-2 font-mono">
                  <input
                    type="checkbox"
                    className="accent-primary size-4"
                    checked={t in targets}
                    onChange={(e) =>
                      change(() =>
                        setTargets((all) => {
                          const next = { ...all }
                          if (e.target.checked) next[t] = newTarget(t)
                          else delete next[t]
                          return next
                        }),
                      )
                    }
                  />
                  <span className="break-all">{t}</span>
                  {!tables.includes(t) && (
                    <span className="text-destructive font-sans text-xs">not in the Catalog</span>
                  )}
                </label>
                {t in targets && (
                  <>
                    <Input
                      className="h-8 w-64 font-mono"
                      value={targets[t].table}
                      aria-label={`Name of ${t} in the database`}
                      onChange={(e) => setTarget(t, { table: e.target.value })}
                    />
                    <select
                      className={cn(selectClass, "h-8")}
                      value={targets[t].mode}
                      aria-label={`What a run does with ${t}`}
                      onChange={(e) => setTarget(t, { mode: e.target.value as Target["mode"] })}
                    >
                      <option value="overwrite">Full refresh (overwrite)</option>
                      <option value="merge">Merge (update and add)</option>
                    </select>
                    {targets[t].mode === "merge" && (
                      <KeyColumns
                        source={t}
                        columns={columns[t] ?? []}
                        keys={targets[t].keys}
                        onChange={(keys) => setTarget(t, { keys })}
                      />
                    )}
                  </>
                )}
              </div>
            ))}
          </div>
        )}
      </div>

      <div className="grid gap-3 text-sm">
        <TriggerFields trigger={trigger} manualText="The export runs only when you click Run." />
      </div>

      {exists.length > 0 ? (
        <Alert>
          <TriangleAlert />
          <AlertTitle>
            {exists.join(", ")} {exists.length === 1 ? "is" : "are"} already in {connection}
          </AlertTitle>
          <AlertDescription>
            {replaced.length > 0 && (
              <p>
                {merged.length > 0 && `${replaced.join(", ")}: `}The export would delete the rows there now and put the
                gold table's rows in their place. If the columns differ, the table is made again.
              </p>
            )}
            {merged.length > 0 && (
              <p>
                {replaced.length > 0 && `${merged.join(", ")}: `}The export would update the rows with the same key and
                add the new ones. The other rows stay.
              </p>
            )}
            <div className="mt-2 flex gap-2">
              <Button
                size="sm"
                variant="outline"
                className={cn(replaced.length > 0 && "text-destructive hover:text-destructive")}
                loading={save.isPending}
                onClick={() => submit(lastRun, true)}
              >
                {!merged.length ? "Replace what is there" : !replaced.length ? "Merge into it" : "Replace and merge"}
              </Button>
              <Button size="sm" variant="ghost" onClick={() => save.reset()}>
                Choose another name
              </Button>
            </div>
          </AlertDescription>
        </Alert>
      ) : (
        save.error && <ErrorAlert title="Not saved" error={save.error} />
      )}

      <div className="flex flex-wrap items-center gap-2">
        <Button onClick={() => start(true)} loading={save.isPending && lastRun} disabled={blocked || save.isPending}>
          <Play /> Save and run
        </Button>
        <Button
          variant="outline"
          onClick={() => start(false)}
          loading={save.isPending && !lastRun}
          disabled={blocked || save.isPending}
        >
          Save
        </Button>
        <Button variant="ghost" onClick={onCancel}>
          Cancel
        </Button>
        {missing && <span className="text-muted-foreground text-xs">{missing}</span>}
      </div>
    </div>
  )
}

/** The columns a merge finds a table's rows by. */
function KeyColumns({
  source,
  columns,
  keys,
  onChange,
}: {
  source: string
  columns: string[]
  keys: string[]
  onChange: (keys: string[]) => void
}) {
  // a saved key column that is no longer in the gold table stays listed, to be unticked
  const listed = [...columns, ...keys.filter((k) => !columns.includes(k))]
  return (
    <fieldset className="bg-muted/40 grid w-full gap-1.5 rounded-md p-2">
      <legend className="sr-only">Key columns of {source}</legend>
      <p className="text-muted-foreground text-xs">
        Key columns: together they identify one row. A run updates the rows with the same key, adds the new ones, and
        leaves rows that are only in the database.
      </p>
      <div className="flex max-h-28 flex-wrap gap-x-4 gap-y-1 overflow-auto">
        {listed.map((c) => (
          <label key={c} className="flex items-center gap-1.5 font-mono text-xs">
            <input
              type="checkbox"
              className="accent-primary size-3.5"
              checked={keys.includes(c)}
              onChange={(e) => onChange(e.target.checked ? [...keys, c] : keys.filter((k) => k !== c))}
            />
            {c}
            {!columns.includes(c) && <span className="text-destructive font-sans">not in the table</span>}
          </label>
        ))}
      </div>
    </fieldset>
  )
}

/** The saved databases, with the means to add, change, test and delete one here. */
function ConnectionPicker({
  value,
  destinations,
  onChange,
}: {
  value: string
  destinations: DbExports["destinations"]
  onChange: (name: string) => void
}) {
  const kinds = useDbKinds().data?.filter((k) => k.family === "database" || k.family === "warehouse")
  const connections = useDbConnections()
  const remove = useDeleteDbConnection()
  const [form, setForm] = useState<"new" | "edit" | null>(destinations.length ? null : "new")
  const [test, setTest] = useState<{ name: string; ok?: boolean; text: string } | null>(null)
  const kind = destinations.find((d) => d.name === value)?.kind

  const check = async (name: string) => {
    setTest({ name, text: "Testing…" })
    try {
      const r = await api.testDbConnection(name)
      setTest({ name, ok: r.ok, text: r.ok ? "connected" : (r.error ?? "failed") })
    } catch (e) {
      setTest({ name, ok: false, text: (e as Error).message })
    }
  }

  return (
    <div className="grid grid-cols-1 gap-2">
      <div className="flex flex-wrap items-end gap-2">
        <Field label="Database connection">
          <span className="flex items-center gap-2">
            {kind && <DbIcon kind={kind} className="size-5" />}
            <select
              className={cn(selectClass, "min-w-56")}
              aria-label="Database connection"
              value={value}
              onChange={(e) => {
                setTest(null)
                onChange(e.target.value)
              }}
            >
              {!value && <option value="">None yet</option>}
              {destinations.map((d) => (
                <option key={d.name} value={d.name}>
                  {d.name} ({d.label})
                </option>
              ))}
            </select>
          </span>
        </Field>
        {value && (
          <>
            <Button
              variant="outline"
              onClick={() => check(value)}
              loading={test?.name === value && test.ok === undefined}
            >
              <Plug /> Test
            </Button>
            <Button variant="outline" size="icon" onClick={() => setForm("edit")} aria-label={`Edit ${value}`}>
              <Pencil />
            </Button>
            <Button
              variant="outline"
              size="icon"
              loading={remove.isPending}
              aria-label={`Delete ${value}`}
              onClick={() =>
                window.confirm(`Delete the connection ${value}?`) &&
                remove.mutate(value, {
                  onSuccess: () => onChange(destinations.find((d) => d.name !== value)?.name ?? ""),
                })
              }
            >
              <Trash2 />
            </Button>
          </>
        )}
        <Button variant="outline" onClick={() => setForm("new")} disabled={form === "new"}>
          <Plus /> New connection
        </Button>
        {test?.name === value && test.ok !== undefined && (
          <span
            className={cn(
              "flex items-center gap-1 self-center text-xs",
              test.ok ? "text-status-succeeded" : "text-destructive",
            )}
          >
            {test.ok ? <CheckCircle2 className="size-4 shrink-0" /> : <XCircle className="size-4 shrink-0" />}
            {test.text}
          </span>
        )}
      </div>
      {remove.error && <ErrorAlert title="Not deleted" error={remove.error} />}
      {form && kinds && (form === "new" || connections.data) && (
        <div className="overflow-hidden rounded-md border">
          <ConnectionForm
            key={form === "new" ? "new" : value}
            kinds={kinds}
            current={form === "edit" ? (connections.data?.find((c) => c.name === value) ?? null) : null}
            onDone={(saved) => {
              setForm(null)
              if (saved) {
                onChange(saved)
                void check(saved)
              }
            }}
          />
        </div>
      )}
    </div>
  )
}

function ExportList({
  exports,
  editing,
  onEdit,
}: {
  exports: DbExport[]
  editing: string | null
  onEdit: (id: string | null) => void
}) {
  const runs = useRuns({ rootOnly: true, limit: 200 })
  const active = activeRunsByPipeline(runs.data)
  const run = useRunDbExport()
  const remove = useDeleteDbExport()
  const auth = useAuthStatus().data
  // run pages belong to the Pipelines tab
  const canOpenRuns = !auth?.enabled || !!auth.user?.visible_tabs.includes("pipelines")

  return (
    <div className="overflow-x-auto">
      <Table>
        <TableHeader>
          <TableRow>
            <TableHead>Export</TableHead>
            <TableHead>Tables</TableHead>
            <TableHead>Schedule</TableHead>
            <TableHead>Last run</TableHead>
            <TableHead className="w-0" />
          </TableRow>
        </TableHeader>
        <TableBody>
          {exports.map((e) => {
            const last = runs.data?.find((r) => r.pipeline === e.id)
            const error = last?.status === "FAILED" ? last.error : null
            return (
              <TableRow key={e.id} className={cn(editing === e.id && "bg-muted/50")}>
                <TableCell className="font-medium whitespace-normal">
                  {e.name}
                  {e.errors.length > 0 && <p className="text-destructive text-xs">{e.errors.join("; ")}</p>}
                </TableCell>
                <TableCell className="font-mono text-xs whitespace-normal">
                  {e.tables.slice(0, 5).map((t) => (
                    <p key={t.source}>
                      {t.source} → {e.connection}: {t.schema}.{t.table}{" "}
                      <span className="text-muted-foreground font-sans">
                        ({t.mode === "merge" ? `merge by ${t.keys?.join(", ")}` : "overwrite"})
                      </span>
                    </p>
                  ))}
                  {e.tables.length > 5 && <p>and {plural(e.tables.length - 5, "more table")}</p>}
                </TableCell>
                <TableCell className="text-sm whitespace-normal">
                  {!e.schedule ? "By hand" : `${describeCron(e.schedule.cron)}${e.schedule.enabled ? "" : " (paused)"}`}
                  {e.schedule?.next_run && (
                    <p className="text-muted-foreground text-xs">Next: {formatDateTime(e.schedule.next_run)}</p>
                  )}
                </TableCell>
                <TableCell className="max-w-80 text-xs whitespace-normal">
                  {!last ? (
                    <span className="text-muted-foreground">Not run yet</span>
                  ) : (
                    <>
                      {canOpenRuns ? (
                        <Link to={`/runs/${last.id}`} title="Open the run">
                          <StatusBadge status={last.status} />
                        </Link>
                      ) : (
                        <StatusBadge status={last.status} />
                      )}{" "}
                      <span className="text-muted-foreground">
                        {formatDateTime(last.ended_at ?? last.started_at ?? last.created_at)}
                      </span>
                      {error && <p className="text-destructive mt-1 line-clamp-3 break-words">{error}</p>}
                    </>
                  )}
                </TableCell>
                <TableCell>
                  <div className="flex justify-end gap-1.5">
                    {active.has(e.id) ? (
                      <StopButton runs={active.get(e.id)} size="sm" />
                    ) : (
                      <Button
                        size="sm"
                        variant="outline"
                        onClick={() => run.mutate(e.id)}
                        loading={run.isPending && run.variables === e.id}
                      >
                        <Play /> Run
                      </Button>
                    )}
                    <Button size="sm" variant="outline" onClick={() => onEdit(e.id)} aria-label={`Edit ${e.name}`}>
                      <Pencil />
                    </Button>
                    <Button
                      size="sm"
                      variant="outline"
                      aria-label={`Delete ${e.name}`}
                      loading={remove.isPending && remove.variables === e.id}
                      onClick={() =>
                        window.confirm(`Delete the export ${e.name}? The tables it made in the database stay.`) &&
                        remove.mutate(e.id, { onSuccess: () => editing === e.id && onEdit(null) })
                      }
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
      {(run.error || remove.error) && (
        <div className="p-3">
          <ErrorAlert title={run.error ? "Not started" : "Not deleted"} error={run.error ?? remove.error} />
        </div>
      )}
    </div>
  )
}
