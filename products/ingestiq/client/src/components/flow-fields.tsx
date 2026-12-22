import { useEffect, useRef, useState } from "react"
import { Braces, Code2, Database, Plus, Trash2, Workflow, X, Zap } from "lucide-react"

import { Button } from "@prooflix/ui/components/ui/button"
import { Input } from "@prooflix/ui/components/ui/input"
import { methodLook, type IngestionMethod } from "@/components/ingestion-steps"
import type { FlowStep, FlowStepKind, IngestFlowStep, ParameterSpec, SearchFlowStep, StepCatalog } from "@/lib/types"
import { cn } from "@/lib/utils"

export const selectClass =
  "border-input bg-background h-9 w-full rounded-md border px-2 text-sm shadow-xs outline-none focus-visible:ring-[3px] focus-visible:ring-ring/50"

/** Each step kind's look: its icon, name and colour (the same as the design's images). */
export const KIND: Record<FlowStepKind, { label: string; icon: typeof Database; tone: string; edge: string }> = {
  ingest: {
    label: "Ingest tables",
    icon: Database,
    tone: "bg-sky-500/12 text-sky-700 dark:text-sky-300",
    edge: "bg-sky-500",
  },
  code: {
    label: "Run workspace code",
    icon: Code2,
    tone: "bg-violet-500/12 text-violet-700 dark:text-violet-300",
    edge: "bg-violet-500",
  },
  pipeline: {
    label: "Run pipeline",
    icon: Workflow,
    tone: "bg-teal-500/12 text-teal-700 dark:text-teal-300",
    edge: "bg-teal-500",
  },
  search: {
    label: "Rebuild fast search",
    icon: Zap,
    tone: "bg-fuchsia-500/12 text-fuchsia-700 dark:text-fuchsia-300",
    edge: "bg-fuchsia-500",
  },
}

/** The Ingestion card each method of an Ingest step matches. */
export const INGEST_METHOD: Record<IngestFlowStep["method"], IngestionMethod> = {
  query: "database",
  cdc: "cdc",
  stream: "kafka",
  files: "cloud",
  folder: "folder",
}

/** A step's look: an Ingest step takes its method's name, icon and colour, the others their kind's. */
export function stepLook(step: FlowStep): (typeof KIND)[FlowStepKind] {
  if (step.kind !== "ingest") return KIND[step.kind]
  const m = methodLook(INGEST_METHOD[step.method])
  return { label: m.title, icon: m.icon, tone: m.tile, edge: m.edge }
}

/** A step kind's icon, or with `step` the step's own (an Ingest step's method). */
export function KindIcon({ kind, step, className }: { kind: FlowStepKind; step?: FlowStep; className?: string }) {
  const look = step ? stepLook(step) : KIND[kind]
  const Icon = look.icon
  return (
    <span className={cn("flex size-7 shrink-0 items-center justify-center rounded-md", look.tone, className)}>
      <Icon className="size-4" />
    </span>
  )
}

export const IDENTIFIER = /^[A-Za-z_][A-Za-z0-9_]*$/
const REFERENCE = /^\$\{([^}]+)\}$/

/** "${tasks.enrich.output.rows}" -> "enrich.rows"; "${params.run_date}" -> "params.run_date" */
export function referenceLabel(value: unknown): string | null {
  if (typeof value !== "string") return null
  const m = REFERENCE.exec(value.trim())
  if (!m) return null
  const parts = m[1].split(".")
  if (parts[0] === "tasks" && parts[2] === "output") return [parts[1], ...parts.slice(3)].join(".") || parts[1]
  return m[1]
}

/** A value a field can insert: a flow parameter, an earlier step's output, the run or the system. */
export interface RefGroup {
  title: string
  /** the step's key, for a free output key */
  step?: string
  options: { label: string; value: string }[]
}

/** The {x} menu: insert a reference instead of a value. */
function RefMenu({ groups, onPick }: { groups: RefGroup[]; onPick: (value: string) => void }) {
  const [open, setOpen] = useState(false)
  const [custom, setCustom] = useState<Record<string, string>>({})
  const box = useRef<HTMLDivElement>(null)
  useEffect(() => {
    if (!open) return
    const close = (e: MouseEvent) => !box.current?.contains(e.target as Node) && setOpen(false)
    const esc = (e: KeyboardEvent) => e.key === "Escape" && setOpen(false)
    document.addEventListener("mousedown", close)
    document.addEventListener("keydown", esc)
    return () => {
      document.removeEventListener("mousedown", close)
      document.removeEventListener("keydown", esc)
    }
  }, [open])
  const pick = (value: string) => {
    onPick(value)
    setOpen(false)
  }
  return (
    <div className="relative" ref={box}>
      <Button
        type="button"
        size="icon"
        variant="outline"
        className="size-9 font-mono text-xs"
        aria-label="Insert a value from a parameter or an earlier step"
        aria-expanded={open}
        title="Insert a value from a parameter or an earlier step"
        onClick={() => setOpen((o) => !o)}
      >
        <Braces className="size-4" />
      </Button>
      {open && (
        <div
          role="menu"
          className="bg-popover text-popover-foreground absolute right-0 z-30 mt-1 grid max-h-80 w-72 gap-2 overflow-auto rounded-md border p-2 shadow-md"
        >
          {groups.map((g) => (
            <div key={g.title} className="grid gap-1">
              <div className="text-muted-foreground px-1 text-[11px] font-semibold tracking-wide uppercase">
                {g.title}
              </div>
              {g.options.map((o) => (
                <button
                  key={o.value}
                  type="button"
                  role="menuitem"
                  onClick={() => pick(o.value)}
                  className="hover:bg-accent flex items-center justify-between gap-2 rounded px-1.5 py-1 text-left"
                >
                  <RefChip label={o.label} />
                  <span className="text-muted-foreground truncate font-mono text-[10px]">{o.value}</span>
                </button>
              ))}
              {g.step && (
                <form
                  className="flex gap-1 px-1"
                  onSubmit={(e) => {
                    e.preventDefault()
                    const key = (custom[g.step!] ?? "").trim()
                    if (key) pick(`\${tasks.${g.step}.output.${key}}`)
                  }}
                >
                  <Input
                    className="h-7 font-mono text-xs"
                    placeholder="another output key"
                    aria-label={`An output key of ${g.step}`}
                    value={custom[g.step] ?? ""}
                    onChange={(e) => setCustom((c) => ({ ...c, [g.step!]: e.target.value }))}
                  />
                  <Button type="submit" size="sm" variant="outline" className="h-7 px-2 text-xs">
                    Use
                  </Button>
                </form>
              )}
              {!g.options.length && !g.step && <div className="text-muted-foreground px-1 text-xs">None</div>}
            </div>
          ))}
          {!groups.length && <div className="text-muted-foreground text-xs">No parameters or earlier steps yet</div>}
        </div>
      )}
    </div>
  )
}

export function RefChip({ label, onClear }: { label: string; onClear?: () => void }) {
  return (
    <span className="inline-flex max-w-full items-center gap-1 rounded-md border border-indigo-300/60 bg-indigo-500/10 px-1.5 py-0.5 font-mono text-xs text-indigo-700 dark:text-indigo-300">
      <span className="truncate">{`{${label}}`}</span>
      {onClear && (
        <button type="button" onClick={onClear} aria-label={`Clear ${label}`} className="hover:text-foreground">
          <X className="size-3" />
        </button>
      )}
    </span>
  )
}

export type FieldType = ParameterSpec["type"]

const toText = (v: unknown) => (v === undefined || v === null ? "" : typeof v === "string" ? v : JSON.stringify(v))

function parseJson(text: string): unknown {
  try {
    return JSON.parse(text)
  } catch {
    return text
  }
}

/**
 * One argument or parameter: a typed field, or a reference chip ({enrich.rows}) inserted with {x}.
 * ``undefined`` means "not set": the function's default (or the pipeline's) applies.
 */
export function ValueField({
  id,
  name,
  type,
  required,
  placeholder,
  suggestion,
  hint,
  value,
  onChange,
  refs,
  choices,
}: {
  id: string
  name: string
  type: FieldType
  required: boolean
  /** the default, as a hint */
  placeholder?: string
  /** a value Tab fills into the empty box (a literal default) */
  suggestion?: string
  hint?: string | null
  value: unknown
  onChange: (value: unknown) => void
  refs: RefGroup[]
  choices?: unknown[] | null
}) {
  const ref = referenceLabel(value)
  const [text, setText] = useState(() => (ref ? "" : toText(value)))
  // keep the text in step when the value changes from outside (a reference cleared, another step selected)
  useEffect(() => {
    if (!referenceLabel(value)) setText(toText(value))
  }, [value])
  const set = (t: string) => {
    setText(t)
    if (t === "") return onChange(undefined)
    if (type === "integer" || type === "number") return onChange(/^[+-]?\d+(\.\d+)?$/.test(t) ? Number(t) : t)
    if (type === "list" || type === "object" || type === "any") return onChange(parseJson(t))
    onChange(t)
  }
  const badJson =
    (type === "list" || type === "object") &&
    text.trim() !== "" &&
    !text.trim().startsWith("${") &&
    typeof value === "string"
  const missing = required && value === undefined
  return (
    <div className="grid grid-cols-[minmax(6rem,9rem)_minmax(0,1fr)] items-start gap-x-3">
      <label htmlFor={id} className="truncate pt-2 font-mono text-sm" title={name}>
        {name}
        {required && <span className="text-status-failed"> *</span>}
      </label>
      <div className="grid min-w-0 gap-1">
        <div className="flex gap-1.5">
          <div className="min-w-0 flex-1">
            {ref ? (
              <div className="border-input flex h-9 items-center rounded-md border px-2">
                <RefChip label={ref} onClear={() => onChange(undefined)} />
              </div>
            ) : type === "boolean" ? (
              <select
                id={id}
                className={selectClass}
                value={value === true ? "true" : value === false ? "false" : ""}
                onChange={(e) => onChange(e.target.value === "" ? undefined : e.target.value === "true")}
              >
                <option value="">{placeholder ? `default (${placeholder})` : "not set"}</option>
                <option value="true">true</option>
                <option value="false">false</option>
              </select>
            ) : choices?.length ? (
              <select id={id} className={selectClass} value={toText(value)} onChange={(e) => set(e.target.value)}>
                <option value="">{placeholder ? `default (${placeholder})` : "not set"}</option>
                {choices.map((c) => (
                  <option key={toText(c)} value={toText(c)}>
                    {toText(c)}
                  </option>
                ))}
              </select>
            ) : (
              <Input
                id={id}
                type={type === "date" ? "date" : type === "integer" || type === "number" ? "number" : "text"}
                value={text}
                placeholder={
                  placeholder
                    ? `default: ${placeholder}${suggestion ? " (Tab)" : ""}`
                    : required
                      ? "required"
                      : "optional"
                }
                suggestion={suggestion}
                onChange={(e) => set(e.target.value)}
                aria-invalid={missing || badJson}
                className="font-mono"
                autoComplete="off"
                spellCheck={false}
              />
            )}
          </div>
          <RefMenu groups={refs} onPick={(v) => onChange(v)} />
        </div>
        {badJson ? (
          <p className="text-status-failed text-xs">Not valid JSON: {type === "list" ? "[1, 2]" : '{"a": 1}'}</p>
        ) : (
          (hint || type === "list" || type === "object") && (
            <p className="text-muted-foreground text-xs">
              {hint || (type === "list" ? "a JSON list, like [1, 2]" : 'a JSON object, like {"a": 1}')}
            </p>
          )
        )}
      </div>
    </div>
  )
}

// ------------------------------------------------------------ the flow's parameters
export interface ParamRow {
  name: string
  type: FieldType
  required: boolean
  default: string
  description: string
}

const TYPES: FieldType[] = ["string", "date", "integer", "number", "boolean", "identifier", "list", "object", "any"]

/** The flow's own parameters, set when it runs (or by its schedule's defaults). */
export function ParametersEditor({ rows, onChange }: { rows: ParamRow[]; onChange: (rows: ParamRow[]) => void }) {
  const set = (i: number, change: Partial<ParamRow>) =>
    onChange(rows.map((r, j) => (j === i ? { ...r, ...change } : r)))
  return (
    <div className="grid gap-2">
      {rows.map((r, i) => (
        <div key={i} className="grid gap-2 rounded-md border p-2 sm:grid-cols-[10rem_8rem_auto_minmax(0,1fr)_auto]">
          <Input
            aria-label="Parameter name"
            suggestion={rows.some((o) => o.name === "run_date") ? undefined : "run_date"}
            className="font-mono"
            value={r.name}
            aria-invalid={!!r.name && !IDENTIFIER.test(r.name)}
            onChange={(e) => set(i, { name: e.target.value })}
          />
          <select
            aria-label="Type"
            className={selectClass}
            value={r.type}
            onChange={(e) => set(i, { type: e.target.value as FieldType })}
          >
            {TYPES.map((t) => (
              <option key={t}>{t}</option>
            ))}
          </select>
          <label className="flex h-9 items-center gap-1.5 text-sm whitespace-nowrap">
            <input
              type="checkbox"
              className="accent-primary size-4"
              checked={r.required}
              onChange={(e) => set(i, { required: e.target.checked })}
            />
            required
          </label>
          <Input
            aria-label="Default"
            placeholder={r.type === "date" ? "default, YYYY-MM-DD" : "default"}
            className="font-mono"
            value={r.default}
            onChange={(e) => set(i, { default: e.target.value })}
          />
          <Button
            type="button"
            size="icon"
            variant="ghost"
            aria-label={`Remove ${r.name || "parameter"}`}
            onClick={() => onChange(rows.filter((_, j) => j !== i))}
          >
            <Trash2 />
          </Button>
          <Input
            aria-label="Description"
            placeholder="description, shown in the run form"
            className="sm:col-span-5"
            value={r.description}
            onChange={(e) => set(i, { description: e.target.value })}
          />
        </div>
      ))}
      <div>
        <Button
          type="button"
          size="sm"
          variant="outline"
          onClick={() =>
            onChange([...rows, { name: "", type: "string", required: false, default: "", description: "" }])
          }
        >
          <Plus /> Add parameter
        </Button>
      </div>
    </div>
  )
}

/** Rows from a flow's saved parameters (long form, or a short form's bare default). */
export function paramRows(params: Record<string, unknown>): ParamRow[] {
  return Object.entries(params).map(([name, p]) => {
    const d = (p && typeof p === "object" && !Array.isArray(p) ? p : { default: p }) as Partial<ParameterSpec>
    return {
      name,
      type: (d.type as FieldType) ?? "any",
      required: !!d.required,
      default: toText(d.default),
      description: d.description ?? "",
    }
  })
}

/** The parameters to save: the long form, empty fields left out. */
export function paramsOf(rows: ParamRow[]): Record<string, Partial<ParameterSpec>> {
  const out: Record<string, Partial<ParameterSpec>> = {}
  for (const r of rows) {
    if (!r.name.trim()) continue
    const spec: Partial<ParameterSpec> = { type: r.type }
    if (r.required) spec.required = true
    if (r.default.trim() !== "")
      spec.default = ["list", "object", "any", "integer", "number", "boolean"].includes(r.type)
        ? parseJson(r.default.trim())
        : r.default.trim()
    if (r.description.trim()) spec.description = r.description.trim()
    out[r.name.trim()] = spec
  }
  return out
}

/** A full declaration (the run form wants every field). */
export function fullSpec(p: unknown): ParameterSpec {
  const d = (p && typeof p === "object" && !Array.isArray(p) ? p : { default: p }) as Partial<ParameterSpec>
  return {
    type: d.type ?? "any",
    default: d.default ?? null,
    required: !!d.required,
    description: d.description ?? null,
    choices: d.choices ?? null,
    pattern: d.pattern ?? null,
  }
}

/** One line about a step, for its card. */
export function stepDetail(step: FlowStep): string {
  if (step.kind === "ingest" && step.method === "folder") {
    const n = step.tables.length
    return `${step.pipeline || "no pipeline"} · ${n ? `${n} table${n === 1 ? "" : "s"}` : "every table"}`
  }
  if (step.kind === "ingest") {
    const n = step.tables.length
    const what = step.method === "stream" ? "topic" : step.method === "files" ? "folder" : "table"
    return `${step.connection || "no connection"} · ${n} ${what}${n === 1 ? "" : "s"}`
  }
  if (step.kind === "code") return step.entrypoint || "choose a function"
  if (step.kind === "search")
    return `${step.types.length ? step.types.join(", ") : "every type with Fast search on"} · ${step.full ? "from scratch" : "new changes only"}`
  return step.pipeline || "choose a pipeline"
}

/** A Rebuild fast search step: which object types, and whether to follow the table's changes or start over. */
export function SearchFields({
  step,
  onChange,
  catalog,
}: {
  step: SearchFlowStep
  onChange: (step: SearchFlowStep) => void
  catalog: StepCatalog | undefined
}) {
  const types = catalog?.search_types ?? []
  const all = step.types.length === 0
  const toggle = (name: string) => {
    const picked = all ? [] : step.types
    const next = picked.includes(name) ? picked.filter((t) => t !== name) : [...picked, name]
    onChange({ ...step, types: next.length === types.length ? [] : next })
  }
  const missing = step.types.filter((t) => !types.some((x) => x.api_name === t))
  return (
    <div className="grid gap-4">
      <div className="grid gap-2">
        <span className="text-sm font-medium">Object types</span>
        {catalog && !types.length ? (
          <p className="text-muted-foreground rounded-md border border-dashed px-3 py-2 text-xs">
            No published object type has Fast search on. Turn it on in InsightIQ → Object Model, in a type&apos;s
            wizard.
          </p>
        ) : (
          <div className="grid gap-1 rounded-lg border p-1">
            <label className="hover:bg-accent flex cursor-pointer items-center gap-2 rounded-md px-2 py-1.5 text-sm">
              <input
                type="checkbox"
                checked={all}
                onChange={() => onChange({ ...step, types: all ? types.slice(0, 1).map((t) => t.api_name) : [] })}
              />
              <span className="font-medium">Every type with Fast search on</span>
              <span className="text-muted-foreground ml-auto text-xs">{types.length}, and types added later</span>
            </label>
            <div className="bg-border mx-2 h-px" />
            {types.map((t) => (
              <label
                key={t.api_name}
                className="hover:bg-accent flex cursor-pointer items-center gap-2 rounded-md px-2 py-1.5 text-sm"
              >
                <input
                  type="checkbox"
                  checked={all || step.types.includes(t.api_name)}
                  onChange={() => toggle(t.api_name)}
                />
                <span>{t.api_name}</span>
                <code className="text-muted-foreground ml-auto truncate font-mono text-xs">{t.table}</code>
              </label>
            ))}
          </div>
        )}
        {missing.length > 0 && (
          <p className="text-status-failed text-xs">{missing.join(", ")}: no longer published with Fast search on</p>
        )}
      </div>
      <div className="grid gap-2">
        <span className="text-sm font-medium">How</span>
        <div className="grid gap-2 sm:grid-cols-2">
          {(
            [
              [
                false,
                "New changes only",
                "Applies the table's new Delta versions; builds from scratch only when it must",
              ],
              [true, "From scratch", "Reads the whole table into a new index, swapped in when complete"],
            ] as [boolean, string, string][]
          ).map(([full, label, note]) => (
            <button
              key={label}
              type="button"
              onClick={() => onChange({ ...step, full })}
              aria-pressed={!!step.full === full}
              className={cn(
                "grid gap-0.5 rounded-lg border px-3 py-2 text-left transition-colors",
                !!step.full === full ? "border-primary bg-primary/5 ring-primary/15 ring-2" : "hover:bg-accent",
              )}
            >
              <span className="text-sm font-medium">{label}</span>
              <span className="text-muted-foreground text-xs">{note}</span>
            </button>
          ))}
        </div>
      </div>
    </div>
  )
}
