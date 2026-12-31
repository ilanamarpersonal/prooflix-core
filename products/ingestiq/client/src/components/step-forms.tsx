import { useLayoutEffect, useRef, useState } from "react"
import { ChevronDown, RefreshCw, Plus, Trash2, TriangleAlert } from "lucide-react"

import { ErrorAlert } from "@prooflix/ui/app/error-alert"
import { Button } from "@prooflix/ui/components/ui/button"
import { Input } from "@prooflix/ui/components/ui/input"
import { Skeleton } from "@prooflix/ui/components/ui/skeleton"
import {
  KIND,
  KindIcon,
  RefChip,
  ValueField,
  fullSpec,
  selectClass,
  INGEST_METHOD,
  type RefGroup,
} from "@/components/step-fields"
import { methodLook } from "@/components/ingestion-steps"
import { StorageFolderPicker } from "@/components/storage-folder-picker"
import { formatSize, useSharedFolderTables } from "@/components/folder-ingestion"
import { useKafkaTopics, useSourceTables } from "@/lib/api"
import type {
  CatalogFunction,
  CatalogPipeline,
  CodeFlowStep,
  DbConnection,
  DbKind,
  FlowStep,
  FlowStepKind,
  IngestFlowStep,
  JobTable,
  PipelineFlowStep,
  StepCatalog,
} from "@/lib/types"
import { cn } from "@/lib/utils"

const TARGET = /^[a-z_][a-z0-9_]*$/

/** "Daily bank" -> "daily_bank"; "dbo.Orders" -> "orders" (the last part). */
const slug = (text: string, last = false) =>
  (last ? (text.split(/[./]/).filter(Boolean).pop() ?? "") : text)
    .toLowerCase()
    .replace(/[^a-z0-9]+/g, "_")
    .replace(/^_+|_+$/g, "")
/** A step's name from what it does: the function's name, the pipeline's id, the connection. */
export function suggestedKey(step: FlowStep): string {
  const base =
    step.kind === "code"
      ? step.entrypoint.split(":").pop()
      : step.kind === "pipeline"
        ? step.pipeline && `run_${step.pipeline}`
        : step.kind === "search"
          ? "rebuild_search"
          : step.method === "folder"
            ? "ingest_folder"
            : step.connection && `ingest_${step.connection}`
  return slug(
    base || { ingest: "ingest", code: "code", pipeline: "run_pipeline", search: "rebuild_search" }[step.kind],
  ).replace(/^(\d)/, "_$1")
}

/** Why an ingest row can't be saved as it is: its source or its bronze table is taken. */
export type Clash = { source?: string; target?: string }

/** Where Add step's menu opens: a step's kind, each with what it does (a locked kind says why). */
export function AddStepMenu({
  open,
  onToggle,
  onAdd,
  catalog,
  locked: refused,
  end,
}: {
  open: boolean
  onToggle: (open: boolean) => void
  onAdd: (kind: FlowStepKind) => void
  catalog: StepCatalog | undefined
  /** kinds that can't be added here, and why */
  locked?: Partial<Record<FlowStepKind, string>>
  /** the button is at the right of the page: the menu opens to the left */
  end?: boolean
}) {
  const box = useRef<HTMLDivElement>(null)
  const menu = useRef<HTMLDivElement>(null)
  // open above the button when the menu doesn't fit below it on the screen (and there's more room above)
  const [up, setUp] = useState(false)
  useLayoutEffect(() => {
    if (!open || !box.current || !menu.current) return
    const at = box.current.getBoundingClientRect()
    const height = menu.current.offsetHeight + 4
    const below = window.innerHeight - at.bottom
    setUp(below < height && at.top > below)
  }, [open])
  return (
    <div ref={box} className="relative">
      <Button variant="outline" className="w-full border-dashed" onClick={() => onToggle(!open)} aria-expanded={open}>
        <Plus /> Add step <ChevronDown />
      </Button>
      {open && (
        <div
          ref={menu}
          role="menu"
          className={cn(
            "bg-popover absolute z-30 grid w-72 gap-0.5 rounded-lg border p-1 shadow-lg",
            up ? "bottom-full mb-1" : "top-full mt-1",
            end ? "right-0" : "left-1/2 -translate-x-1/2",
          )}
        >
          {(
            [
              ["ingest", "a method's tables: database, CDC, Kafka, cloud"],
              ["code", "a function in the workspace's src/"],
              ["pipeline", "another pipeline, with parameters"],
              ["search", "the Object Model's fast-search indexes"],
            ] as [FlowStepKind, string][]
          ).map(([kind, note]) => {
            const locked =
              refused?.[kind] ??
              (kind === "ingest"
                ? catalog && !catalog.ingest_ready && "needs the workspace's Spark runtime"
                : kind === "search"
                  ? catalog && !catalog.can_search && "needs the Object Model tab: ask an admin"
                  : null)
            return (
              <button
                key={kind}
                type="button"
                role="menuitem"
                onClick={() => onAdd(kind)}
                disabled={!!locked}
                className="hover:bg-accent flex items-center gap-2.5 rounded-md px-2 py-1.5 text-left disabled:opacity-50"
              >
                <KindIcon kind={kind} />
                <span className="grid">
                  <span className="text-sm font-medium">{KIND[kind].label}</span>
                  <span className="text-muted-foreground text-xs">{locked || note}</span>
                </span>
              </button>
            )
          })}
        </div>
      )}
    </div>
  )
}

/** An Ingest step's methods; family: the connections it reads (none for the shared folder). */
const METHODS: { id: IngestFlowStep["method"]; label: string; family: DbKind["family"] | null }[] = [
  { id: "query", label: "Database: new rows by a watermark", family: "database" },
  { id: "cdc", label: "Database CDC: the change log", family: "database" },
  { id: "stream", label: "Kafka topics", family: "stream" },
  { id: "files", label: "Cloud storage folders", family: "storage" },
  { id: "folder", label: "Shared folder sub-folders", family: null },
]

/** An Ingest step's method, connection and tables (a pipeline's ingestion step too: ingest-step-panel.tsx). */
export function IngestFields({
  step,
  onChange,
  connections,
  kinds,
  clashes,
  usedSources,
  catalog,
}: {
  step: IngestFlowStep
  onChange: (step: FlowStep) => void
  connections: DbConnection[]
  kinds: DbKind[]
  clashes: Clash[]
  usedSources: Set<string>
  catalog: StepCatalog | undefined
}) {
  const method = METHODS.find((m) => m.id === step.method)!
  const kindOf = new Map(kinds.map((k) => [k.kind, k]))
  const usable = connections.filter((c) => {
    const k = kindOf.get(c.kind)
    return k?.family === method.family && (step.method !== "cdc" || k.cdc)
  })
  const conn = usable.some((c) => c.name === step.connection) ? step.connection : null
  const readers = catalog?.folder_readers ?? []
  const database = step.method === "query" || step.method === "cdc"
  const tables = useSourceTables(database ? conn : null)
  const topics = useKafkaTopics(step.method === "stream" ? conn : null)
  const sources: string[] = database
    ? (tables.data ?? []).map((t) => `${t.schema}.${t.name}`)
    : step.method === "stream"
      ? (topics.data ?? []).map((t) => t.name)
      : []
  const loadError = tables.error ?? topics.error
  const listId = `sources-${step.key}`

  const setTables = (t: JobTable[]) => onChange({ ...step, tables: t })
  const setRow = (i: number, change: Partial<JobTable>) =>
    setTables(step.tables.map((t, j) => (j === i ? { ...t, ...change } : t)))
  const pickSource = (i: number, source: string) => {
    const row = step.tables[i]
    const known = tables.data?.find((t) => `${t.schema}.${t.name}` === source)
    setRow(i, { source, keys: row.keys?.length ? row.keys : (known?.primary_key ?? []) })
  }

  return (
    <div className="grid gap-3">
      <div className="grid gap-3 sm:grid-cols-2">
        <label className="grid gap-1 text-sm">
          <span className="font-medium">Method</span>
          <select
            className={selectClass}
            value={step.method}
            onChange={(e) => {
              const next = e.target.value as IngestFlowStep["method"]
              onChange({
                ...step,
                method: next,
                connection: "",
                tables: [],
                start_date: next === "folder" ? null : step.start_date,
                pipeline: next === "folder" ? (catalog?.folder_readers?.[0]?.id ?? null) : undefined,
              })
            }}
          >
            {METHODS.map((m) => (
              <option key={m.id} value={m.id}>
                {m.label}
              </option>
            ))}
          </select>
        </label>
        {step.method === "folder" ? (
          <label className="grid gap-1 text-sm">
            <span className="font-medium">Read by</span>
            <select
              className={selectClass}
              value={step.pipeline ?? ""}
              onChange={(e) => onChange({ ...step, pipeline: e.target.value || null })}
            >
              <option value="">{readers.length ? "Choose…" : "No pipeline reads the shared folder"}</option>
              {readers.map((r) => (
                <option key={r.id} value={r.id}>
                  {r.name} ({r.id}
                  {r.file_format ? `, ${String(r.file_format)} files` : ""})
                </option>
              ))}
            </select>
            <span className="text-muted-foreground text-xs">
              The pipeline that reads the sub-folders into bronze, as on{" "}
              {/* a new tab: the step being edited stays open here */}
              <a
                href={`${import.meta.env.BASE_URL}ingestion?method=folder`}
                target="_blank"
                rel="noreferrer"
                className="text-primary underline-offset-2 hover:underline"
              >
                the Shared folder screen
              </a>
              .
            </span>
          </label>
        ) : (
          <label className="grid gap-1 text-sm">
            <span className="font-medium">Connection</span>
            <select
              className={selectClass}
              value={conn ?? ""}
              onChange={(e) => onChange({ ...step, connection: e.target.value })}
            >
              <option value="">{usable.length ? "Choose…" : "No connection of this type"}</option>
              {usable.map((c) => (
                <option key={c.name} value={c.name}>
                  {c.name} ({kindOf.get(c.kind)?.label ?? c.kind})
                </option>
              ))}
            </select>
            {!usable.length && (
              <span className="text-muted-foreground text-xs">
                Add one on {/* a new tab: the step being edited stays open here */}
                <a
                  href={`${import.meta.env.BASE_URL}ingestion?method=${INGEST_METHOD[step.method]}`}
                  target="_blank"
                  rel="noreferrer"
                  className="text-primary underline-offset-2 hover:underline"
                >
                  the {methodLook(INGEST_METHOD[step.method]).title} screen
                </a>{" "}
                first.
              </span>
            )}
          </label>
        )}
      </div>
      {step.method !== "cdc" && step.method !== "folder" && (
        <label className="grid gap-1 text-sm sm:w-1/2">
          <span className="font-medium">Start date</span>
          <Input
            type="date"
            value={step.start_date ?? ""}
            onChange={(e) => onChange({ ...step, start_date: e.target.value || null })}
          />
          <span className="text-muted-foreground text-xs">empty: the system start date</span>
        </label>
      )}
      <div className="grid gap-2">
        <span className="text-sm font-medium">
          {step.method === "stream"
            ? "Topics"
            : step.method === "files" || step.method === "folder"
              ? "Folders"
              : "Tables"}
        </span>
        {step.method === "folder" && (
          <SharedFolderPicker
            tables={step.tables}
            onChange={setTables}
            problemOf={(t) => {
              const c = clashes[step.tables.indexOf(t)]
              return c && (c.source || c.target) ? [c.source, c.target].filter(Boolean).join("; ") : undefined
            }}
          />
        )}
        {step.method === "files" && (
          <StorageFolderPicker
            connection={conn}
            tables={step.tables}
            onChange={setTables}
            problemOf={(t) => {
              const c = clashes[step.tables.indexOf(t)]
              return c && (c.source || c.target) ? `${[c.source, c.target].filter(Boolean).join("; ")}` : undefined
            }}
            usedElsewhere={(folder) =>
              usedSources.has(`${step.connection}|${folder.toLowerCase()}`) ? "another step" : undefined
            }
          />
        )}
        {step.method !== "files" && step.method !== "folder" && loadError && (
          <p className="text-muted-foreground text-xs">
            Could not list them ({(loadError as Error).message}): type the names.
          </p>
        )}
        <datalist id={listId}>
          {sources
            .filter((s) => {
              const k = s.toLowerCase()
              return (
                !usedSources.has(`${step.connection}|${k}`) &&
                !step.tables.some((t) => t.source.trim().toLowerCase() === k)
              )
            })
            .map((s) => (
              <option key={s} value={s} />
            ))}
        </datalist>
        {step.method !== "files" &&
          step.method !== "folder" &&
          step.tables.map((t, i) => {
            const known = tables.data?.find((x) => `${x.schema}.${x.name}` === t.source)
            return (
              <div key={i} className="grid gap-2 rounded-md border p-2 sm:grid-cols-2">
                <Input
                  aria-label="Source"
                  placeholder={
                    database ? "schema.table" : step.method === "stream" ? "topic" : "folder (empty: the top)"
                  }
                  list={listId}
                  className="font-mono"
                  value={t.source}
                  aria-invalid={!!clashes[i]?.source}
                  onChange={(e) => pickSource(i, e.target.value)}
                />
                <div className="flex gap-1.5">
                  <Input
                    aria-label="Bronze table"
                    suggestion={slug(t.source, true) || undefined}
                    placeholder={slug(t.source, true) ? undefined : "bronze table"}
                    className="font-mono"
                    value={t.target}
                    aria-invalid={(!!t.target && !TARGET.test(t.target)) || !!clashes[i]?.target}
                    onChange={(e) => setRow(i, { target: e.target.value })}
                  />
                  <Button
                    size="icon"
                    variant="ghost"
                    aria-label="Remove"
                    onClick={() => setTables(step.tables.filter((_, j) => j !== i))}
                  >
                    <Trash2 />
                  </Button>
                </div>
                {step.method === "query" &&
                  (known ? (
                    <select
                      aria-label="Watermark"
                      className={selectClass}
                      value={t.watermark ?? ""}
                      onChange={(e) => setRow(i, { watermark: e.target.value || null })}
                    >
                      <option value="">Full copy each run</option>
                      {known.columns
                        .filter((c) => c.watermark)
                        .map((c) => (
                          <option key={c.name} value={c.name}>
                            new rows by {c.name}
                          </option>
                        ))}
                    </select>
                  ) : (
                    <Input
                      aria-label="Watermark"
                      placeholder="watermark column (empty: full copy)"
                      className="font-mono"
                      value={t.watermark ?? ""}
                      onChange={(e) => setRow(i, { watermark: e.target.value || null })}
                    />
                  ))}
                {database && (
                  <Input
                    aria-label="Key columns"
                    suggestion={known?.primary_key.length ? known.primary_key.join(", ") : undefined}
                    placeholder={
                      known?.primary_key.length
                        ? undefined
                        : step.method === "cdc"
                          ? "key columns (required)"
                          : "key columns (empty: append)"
                    }
                    className="font-mono"
                    value={(t.keys ?? []).join(", ")}
                    onChange={(e) =>
                      setRow(i, {
                        keys: e.target.value
                          .split(",")
                          .map((k) => k.trim())
                          .filter(Boolean),
                      })
                    }
                  />
                )}
                {!database && (
                  <select
                    aria-label="Format"
                    className={selectClass}
                    value={t.format ?? (step.method === "stream" ? "json" : "")}
                    onChange={(e) => setRow(i, { format: (e.target.value || null) as JobTable["format"] })}
                  >
                    {step.method === "files" && <option value="">Choose the files' format…</option>}
                    {(step.method === "stream" ? ["json", "text"] : ["csv", "json", "parquet", "avro"]).map((f) => (
                      <option key={f} value={f}>
                        {f}
                      </option>
                    ))}
                  </select>
                )}
                {(clashes[i]?.source || clashes[i]?.target) && (
                  <p className="text-status-failed flex items-start gap-1 text-xs sm:col-span-2">
                    <TriangleAlert className="mt-0.5 size-3 shrink-0" />
                    {[clashes[i].source, clashes[i].target].filter(Boolean).join("; ")}: a table is ingested once
                  </p>
                )}
              </div>
            )
          })}
        {step.method !== "files" && step.method !== "folder" && (
          <div>
            <Button
              size="sm"
              variant="outline"
              onClick={() =>
                setTables([
                  ...step.tables,
                  {
                    source: "",
                    target: "",
                    columns: [],
                    watermark: null,
                    keys: [],
                    format: step.method === "stream" ? "json" : null,
                  },
                ])
              }
            >
              <Plus /> Add {step.method === "stream" ? "topic" : "table"}
            </Button>
          </div>
        )}
      </div>
    </div>
  )
}

const shown = (v: unknown) =>
  v === undefined || v === null ? undefined : typeof v === "string" ? v : JSON.stringify(v)

export function CodeFields({
  step,
  onChange,
  catalog,
  refs,
}: {
  step: CodeFlowStep
  onChange: (step: CodeFlowStep) => void
  catalog: StepCatalog | undefined
  refs: RefGroup[]
}) {
  const [filter, setFilter] = useState("")
  const fns = catalog?.functions ?? []
  const fn = fns.find((f) => f.entrypoint === step.entrypoint)
  const visible = fns.filter((f) => !filter || f.entrypoint.toLowerCase().includes(filter.toLowerCase()))
  const modules = [...new Set(visible.map((f) => f.module))]
  const known = new Set(fn?.arguments.map((a) => a.name))
  const extra = Object.keys(step.arguments).filter((k) => fn && !known.has(k))
  const setArg = (name: string, value: unknown) => {
    const next = { ...step.arguments }
    if (value === undefined) delete next[name]
    else next[name] = value
    onChange({ ...step, arguments: next })
  }
  const choose = (f: CatalogFunction | undefined, entrypoint: string) => {
    // keep the values of arguments the new function also takes
    const keep = Object.fromEntries(
      Object.entries(step.arguments).filter(([k]) => f?.arguments.some((a) => a.name === k)),
    )
    onChange({ ...step, entrypoint, arguments: keep })
  }
  return (
    <div className="grid gap-3">
      <div className="grid gap-1 text-sm">
        <span className="font-medium">Function</span>
        <div className="flex gap-2">
          <Input
            aria-label="Filter the functions"
            placeholder="filter"
            className="w-32"
            value={filter}
            onChange={(e) => setFilter(e.target.value)}
          />
          <select
            aria-label="Function"
            className={cn(selectClass, "font-mono")}
            value={step.entrypoint}
            onChange={(e) =>
              choose(
                fns.find((f) => f.entrypoint === e.target.value),
                e.target.value,
              )
            }
          >
            <option value="">
              {catalog ? `Choose… (${fns.length} in ${catalog.project || "the workspace"}/src/)` : "Loading…"}
            </option>
            {step.entrypoint && !fn && <option value={step.entrypoint}>{step.entrypoint} (not found)</option>}
            {modules.map((m) => (
              <optgroup key={m} label={m}>
                {visible
                  .filter((f) => f.module === m)
                  .map((f) => (
                    <option key={f.entrypoint} value={f.entrypoint}>
                      {f.entrypoint}
                    </option>
                  ))}
              </optgroup>
            ))}
          </select>
        </div>
        {fn ? (
          <span className="text-muted-foreground text-xs">
            {fn.description ?? "No docstring."}{" "}
            <span className="font-mono">
              {fn.file}:{fn.line}
            </span>
          </span>
        ) : step.entrypoint ? (
          <span className="text-status-failed text-xs">
            Not in {catalog?.project || "the workspace"}/src/ any more: choose another function.
          </span>
        ) : (
          <span className="text-muted-foreground text-xs">
            The workspace's own Python code. It's edited in the Workspace tab; the step calls it by its name.
          </span>
        )}
        {catalog?.problems.length ? (
          <span className="text-muted-foreground text-xs">
            Not read: {catalog.problems.slice(0, 2).join("; ")}
            {catalog.problems.length > 2 && ` (+${catalog.problems.length - 2})`}
          </span>
        ) : null}
      </div>
      {fn && (
        <div className="grid gap-3">
          <span className="text-sm font-medium">Arguments</span>
          {!fn.arguments.length && <span className="text-muted-foreground text-xs">It takes no arguments.</span>}
          {fn.arguments.map((a) => (
            <ValueField
              key={a.name}
              id={`arg-${step.key}-${a.name}`}
              name={a.name}
              type={a.type}
              required={a.required}
              placeholder={a.default_text ?? shown(a.default)}
              suggestion={a.default_text ? undefined : shown(a.default)}
              hint={a.annotation ? `${a.annotation}` : null}
              value={step.arguments[a.name]}
              onChange={(v) => setArg(a.name, v)}
              refs={refs}
            />
          ))}
          {extra.map((k) => (
            <div key={k} className="text-status-failed flex items-center gap-2 text-xs">
              <TriangleAlert className="size-3" /> {k}: the function doesn't take it
              <Button size="sm" variant="ghost" className="h-6 px-2 text-xs" onClick={() => setArg(k, undefined)}>
                Remove
              </Button>
            </div>
          ))}
          <div className="bg-muted/50 rounded-md px-3 py-2 text-xs">
            <span className="text-muted-foreground">Output: </span>
            {fn.outputs.length ? (
              <span className="inline-flex flex-wrap gap-1 align-middle">
                {fn.outputs.map((o) => (
                  <RefChip key={o} label={`${step.key}.${o}`} />
                ))}
                <span className="text-muted-foreground">from its last successful run</span>
              </span>
            ) : (
              <span className="text-muted-foreground">what it returns (a dict's keys are known once it has run)</span>
            )}
          </div>
        </div>
      )}
    </div>
  )
}

/** The pipeline a step runs and its parameters (a pipeline's own step too: pipeline-step-panel.tsx). */
export function PipelineFields({
  step,
  onChange,
  pipelines: listed,
  refs,
}: {
  step: PipelineFlowStep
  onChange: (step: PipelineFlowStep) => void
  /** undefined: loading */
  pipelines: CatalogPipeline[] | undefined
  refs: RefGroup[]
}) {
  const pipelines = listed ?? []
  const p = pipelines.find((x) => x.id === step.pipeline)
  const declared = Object.entries(p?.parameters ?? {})
  const extra = Object.keys(step.parameters).filter((k) => p && !(k in p.parameters))
  const setParam = (name: string, value: unknown) => {
    const next = { ...step.parameters }
    if (value === undefined) delete next[name]
    else next[name] = value
    onChange({ ...step, parameters: next })
  }
  return (
    <div className="grid gap-3">
      <label className="grid gap-1 text-sm">
        <span className="font-medium">Pipeline</span>
        <select
          className={selectClass}
          value={step.pipeline}
          onChange={(e) => {
            const next = pipelines.find((x) => x.id === e.target.value)
            const keep = Object.fromEntries(
              Object.entries(step.parameters).filter(([k]) => next && k in next.parameters),
            )
            onChange({ ...step, pipeline: e.target.value, parameters: keep })
          }}
        >
          <option value="">{listed ? "Choose…" : "Loading…"}</option>
          {step.pipeline && !p && <option value={step.pipeline}>{step.pipeline} (not found)</option>}
          {pipelines.map((x) => (
            <option key={x.id} value={x.id}>
              {x.name === x.id ? x.id : `${x.name} (${x.id})`}
            </option>
          ))}
        </select>
        <span className="text-muted-foreground text-xs">
          {p?.description ??
            "Runs as a child run; the step succeeds when it does, and its output is the pipeline's outputs."}
        </span>
      </label>
      {p && (
        <div className="grid gap-3">
          <span className="text-sm font-medium">Parameters</span>
          {!declared.length && <span className="text-muted-foreground text-xs">It declares no parameters.</span>}
          {declared.map(([n, d]) => {
            const spec = fullSpec(d)
            return (
              <ValueField
                key={n}
                id={`param-${step.key}-${n}`}
                name={n}
                type={spec.type}
                required={spec.required && spec.default == null}
                placeholder={shown(spec.default)}
                suggestion={shown(spec.default)}
                hint={spec.description}
                choices={spec.choices}
                value={step.parameters[n]}
                onChange={(v) => setParam(n, v)}
                refs={refs}
              />
            )
          })}
          {extra.map((k) => (
            <div key={k} className="text-status-failed flex items-center gap-2 text-xs">
              <TriangleAlert className="size-3" /> {k}: the pipeline doesn't declare it
              <Button size="sm" variant="ghost" className="h-6 px-2 text-xs" onClick={() => setParam(k, undefined)}>
                Remove
              </Button>
            </div>
          ))}
        </div>
      )}
    </div>
  )
}

/**
 * A Shared folder step's sub-folders, as on the Shared folder screen: each with files is a table, ticked to read it;
 * All (none named) reads every sub-folder, new ones included.
 */
function SharedFolderPicker({
  tables,
  onChange,
  problemOf,
}: {
  tables: JobTable[]
  onChange: (tables: JobTable[]) => void
  problemOf: (table: JobTable) => string | undefined
}) {
  const { folder, tree, tables: found } = useSharedFolderTables()
  const all = tables.length === 0
  const chosen = new Set(tables.map((t) => t.source))
  const row = (name: string): JobTable => ({ source: name, target: name, columns: [], watermark: null })
  const toggle = (name: string) => {
    // from All, unticking one keeps the others
    const now = all ? found.map((t) => t.name) : [...chosen]
    const next = now.includes(name) ? now.filter((n) => n !== name) : [...now, name]
    onChange(next.length === found.length ? [] : next.sort().map(row))
  }
  const missing = tables.filter((t) => !found.some((f) => f.name === t.source))
  return (
    <div className="grid gap-2 text-sm">
      <div className="flex items-center gap-2">
        <code className="text-muted-foreground w-0 min-w-0 flex-1 truncate font-mono text-xs" title={folder.data?.path}>
          {folder.data?.path ?? "source/"}
        </code>
        <Button size="sm" variant="ghost" onClick={() => tree.refetch()} disabled={tree.isFetching}>
          <RefreshCw className={tree.isFetching ? "animate-spin" : undefined} /> Refresh
        </Button>
      </div>
      {tree.error ? (
        <ErrorAlert title="Could not read the shared folder" error={tree.error} />
      ) : tree.isLoading ? (
        <Skeleton className="h-24" />
      ) : !found.length ? (
        <p className="text-muted-foreground rounded-md border border-dashed p-3">
          The shared folder has no sub-folder with files yet: each table's files go in their own sub-folder.
        </p>
      ) : (
        <div className="max-h-[28rem] overflow-y-auto rounded-md border">
          <label className="flex items-center gap-2 border-b px-3 py-1.5 font-medium">
            <input
              type="checkbox"
              className="accent-primary size-4"
              aria-label="Read every sub-folder"
              checked={all}
              onChange={() => onChange(all ? [row(found[0].name)] : [])}
            />
            All, and any sub-folder added later
          </label>
          {found.map((t) => {
            const on = all || chosen.has(t.name)
            const picked = tables.find((x) => x.source === t.name)
            const problem = picked && problemOf(picked)
            return (
              <div
                key={t.name}
                className={cn(
                  "flex flex-wrap items-center gap-x-3 gap-y-1 border-b px-3 py-1.5 last:border-b-0",
                  on && "bg-accent/30",
                )}
              >
                <label className="flex min-w-48 items-center gap-2">
                  <input
                    type="checkbox"
                    className="accent-primary size-4"
                    aria-label={`Read ${t.name}`}
                    checked={on}
                    onChange={() => toggle(t.name)}
                  />
                  <span className="font-mono">{t.name}/</span>
                </label>
                <span className="text-muted-foreground text-xs">
                  {t.files.toLocaleString()} file{t.files === 1 ? "" : "s"} · {formatSize(t.bytes)}
                  {t.formats.length ? ` · ${t.formats.join(", ")}` : ""}
                </span>
                {on && <span className="text-muted-foreground ml-auto font-mono text-xs">→ bronze.{t.name}</span>}
                {problem && (
                  <p className="text-status-failed flex w-full items-start gap-1 text-xs">
                    <TriangleAlert className="mt-0.5 size-3 shrink-0" />
                    {problem}
                  </p>
                )}
              </div>
            )
          })}
        </div>
      )}
      {!tree.isLoading &&
        !tree.error &&
        missing.map((t) => (
          <p key={t.source} className="text-destructive text-xs">
            <span className="font-mono">{t.source}/</span> has no files any more.{" "}
            <button type="button" className="underline" onClick={() => onChange(tables.filter((x) => x !== t))}>
              Remove it
            </button>
          </p>
        ))}
    </div>
  )
}
