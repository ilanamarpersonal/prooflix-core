import { useLayoutEffect, useMemo, useRef, useState } from "react"
import { useNavigate } from "react-router"
import {
  ArrowDown,
  ArrowLeft,
  ArrowUp,
  CheckCircle2,
  ChevronDown,
  CornerDownRight,
  FileCode2,
  Info,
  RefreshCw,
  RotateCw,
  Timer,
  Play,
  Plus,
  Save,
  ShieldCheck,
  Trash2,
  TriangleAlert,
  X,
} from "lucide-react"

import { ErrorAlert } from "@prooflix/ui/app/error-alert"
import { Badge } from "@prooflix/ui/components/ui/badge"
import { Button } from "@prooflix/ui/components/ui/button"
import { Card, CardContent, CardHeader, CardTitle } from "@prooflix/ui/components/ui/card"
import { Input } from "@prooflix/ui/components/ui/input"
import { Skeleton } from "@prooflix/ui/components/ui/skeleton"
import {
  IDENTIFIER,
  KIND,
  KindIcon,
  ParametersEditor,
  RefChip,
  SearchFields,
  ValueField,
  fullSpec,
  paramRows,
  paramsOf,
  referenceLabel,
  selectClass,
  INGEST_METHOD,
  stepDetail,
  stepLook,
  type ParamRow,
  type RefGroup,
} from "@/components/flow-fields"
import { methodLook } from "@/components/ingestion-steps"
import { PipelineGraph } from "@/components/pipeline-graph"
import { StorageFolderPicker } from "@/components/storage-folder-picker"
import { formatSize, useSharedFolderTables } from "@/components/folder-ingestion"
import { RunPipelineForm } from "@/components/run-pipeline-form"
import { TriggerFields, useTrigger } from "@/components/trigger-card"
import {
  api,
  useDbConnections,
  useDbKinds,
  useFlow,
  useFlows,
  useIngestionJobs,
  useKafkaTopics,
  useRunFlow,
  useSaveFlow,
  useSourceTables,
  useStepCatalog,
} from "@/lib/api"
import type {
  CatalogFunction,
  CatalogPipeline,
  CodeFlowStep,
  DbConnection,
  DbKind,
  Flow,
  FlowIn,
  FlowPreview,
  FlowStep,
  FlowStepKind,
  GraphEdge,
  GraphNode,
  IngestFlowStep,
  JobTable,
  PipelineFlowStep,
  StepCatalog,
} from "@/lib/types"
import { cn } from "@/lib/utils"

const FLOW_ID = /^[a-z0-9][a-z0-9_-]*$/
const TARGET = /^[a-z_][a-z0-9_]*$/

/** "Daily bank flow" -> "daily_bank_flow"; "dbo.Orders" -> "orders" (the last part). */
const slug = (text: string, last = false) =>
  (last ? (text.split(/[./]/).filter(Boolean).pop() ?? "") : text)
    .toLowerCase()
    .replace(/[^a-z0-9]+/g, "_")
    .replace(/^_+|_+$/g, "")
/** "daily_bank" -> "Daily bank" */
const title = (id: string) =>
  id
    .replace(/[_-]+/g, " ")
    .trim()
    .replace(/^./, (c) => c.toUpperCase())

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

/**
 * Each ingest row's clash, by "<step index>:<row index>": a table is ingested once, so a source read by an earlier row
 * (of the same connection) or a bronze table written by an earlier row, a job or another flow is refused.
 */
function clashesOf(steps: FlowStep[], owners: Map<string, string>): Map<string, Clash> {
  const out = new Map<string, Clash>()
  const sources = new Map<string, [number, string]>()
  const targets = new Map<string, [number, string]>()
  steps.forEach((s, si) => {
    if (s.kind !== "ingest") return
    s.tables.forEach((t, ri) => {
      const where = (at: [number, string]) => (at[0] === si ? at[1] : `step ${steps[at[0]].key}`)
      const clash: Clash = {}
      const source = `${s.connection}|${t.source.trim().toLowerCase()}`
      if (t.source.trim()) {
        const at = sources.get(source)
        if (at) clash.source = `${t.source} is already ingested (${where(at)})`
        else sources.set(source, [si, `row ${ri + 1}`])
      }
      const target = t.target.trim()
      if (target) {
        const at = targets.get(target)
        if (owners.has(target)) clash.target = `${owners.get(target)} already writes bronze.${target}`
        else if (at) clash.target = `bronze.${target} is already written (${where(at)})`
        else targets.set(target, [si, `row ${ri + 1}`])
      }
      if (clash.source || clash.target) out.set(`${si}:${ri}`, clash)
    })
  })
  return out
}

type Draft = { uid: string; step: FlowStep }
let seq = 0
const uid = () => `step${++seq}`

/** The steps each step waits for: its own list, else the step before it. */
function dependencies(steps: FlowStep[]): Map<string, string[]> {
  return new Map(steps.map((s, i) => [s.key, s.after ?? (i ? [steps[i - 1].key] : [])]))
}

/** Every step a step runs after, directly or not: the steps whose outputs it can use. */
function ancestors(key: string, deps: Map<string, string[]>): string[] {
  const seen = new Set<string>()
  const walk = (k: string) => {
    for (const d of deps.get(k) ?? []) if (!seen.has(d)) (seen.add(d), walk(d))
  }
  walk(key)
  return [...seen]
}

/** Replace ${tasks.<old>. in every value (a step renamed). */
function renameIn(value: unknown, from: string, to: string): unknown {
  if (typeof value === "string") return value.split(`\${tasks.${from}.`).join(`\${tasks.${to}.`)
  if (Array.isArray(value)) return value.map((v) => renameIn(v, from, to))
  if (value && typeof value === "object")
    return Object.fromEntries(Object.entries(value).map(([k, v]) => [k, renameIn(v, from, to)]))
  return value
}

function newStep(kind: FlowStepKind, taken: Set<string>): FlowStep {
  const base = { ingest: "ingest", code: "code", pipeline: "run_pipeline", search: "rebuild_search" }[kind]
  let key = base
  for (let n = 2; taken.has(key); n++) key = `${base}_${n}`
  if (kind === "ingest") return { kind, key, method: "query", connection: "", start_date: null, tables: [] }
  if (kind === "code") return { kind, key, entrypoint: "", arguments: {} }
  if (kind === "search") return { kind, key, types: [], full: false }
  return { kind, key, pipeline: "", parameters: {} }
}

/**
 * A flow's editor (the design's flow editor): its name, parameters and schedule, its steps in order with each
 * step's panel, the graph as it is edited, and Validate (the server's check and the YAML it would write), Save
 * and Run. ``flowId``: null for a new flow.
 */
export function FlowEditor({
  flowId,
  onClose,
  onSaved,
  canOpenRuns,
}: {
  flowId: string | null
  onClose: () => void
  onSaved: (id: string) => void
  canOpenRuns: boolean
}) {
  const flow = useFlow(flowId)
  if (flowId && flow.isLoading) return <Skeleton className="h-96" />
  if (flowId && flow.error) return <ErrorAlert title="Could not load the flow" error={flow.error} />
  return (
    <EditorBody
      key={flowId ?? "new"}
      initial={flowId ? (flow.data ?? null) : null}
      onClose={onClose}
      onSaved={onSaved}
      canOpenRuns={canOpenRuns}
    />
  )
}

function EditorBody({
  initial,
  onClose,
  onSaved,
  canOpenRuns,
}: {
  initial: Flow | null
  onClose: () => void
  onSaved: (id: string) => void
  canOpenRuns: boolean
}) {
  const [id, setId] = useState(initial?.id ?? "")
  const [name, setName] = useState(initial?.name ?? "")
  const [description, setDescription] = useState(initial?.description ?? "")
  const [params, setParams] = useState<ParamRow[]>(() => paramRows(initial?.parameters ?? {}))
  const trigger = useTrigger(initial?.schedule)
  const [drafts, setDrafts] = useState<Draft[]>(() => (initial?.steps ?? []).map((step) => ({ uid: uid(), step })))
  const [selected, setSelected] = useState<string | null>(null)
  // the steps as they were when a step's panel opened: its Cancel puts them back (a new step goes away)
  const [opened, setOpened] = useState<Draft[] | null>(null)
  const open = (u: string | null, before: Draft[] = drafts) => {
    setSelected(u)
    setOpened(u ? before : null)
  }
  // where Add step's menu is open: the position a new step goes to (drafts.length: the end)
  const [adding, setAdding] = useState<number | null>(null)
  const [preview, setPreview] = useState<FlowPreview | null>(null)
  const [showYaml, setShowYaml] = useState(false)
  const [checking, setChecking] = useState(false)
  const [checkError, setCheckError] = useState<Error | null>(null)
  const [running, setRunning] = useState(false)
  const catalog = useStepCatalog(initial?.id)
  const connections = useDbConnections()
  const kinds = useDbKinds()
  const save = useSaveFlow()
  const runFlow = useRunFlow()
  const navigate = useNavigate()
  const jobs = useIngestionJobs()
  const flows = useFlows()

  const steps = drafts.map((d) => d.step)
  const body = (): FlowIn => ({
    name: name.trim() || null,
    description: description.trim() || null,
    parameters: paramsOf(params),
    schedule: trigger.schedule,
    steps,
  })
  const json = JSON.stringify(body())
  const [savedJson, setSavedJson] = useState(() => (initial ? json : null))
  const dirty = json !== savedJson
  const flowId = initial?.id ?? id.trim()

  // bronze tables a job or another flow writes: a table is ingested once
  const owners = useMemo(() => {
    const out = new Map<string, string>()
    for (const j of jobs.data?.jobs ?? []) for (const t of j.tables) out.set(t.target, `The job ${j.id}`)
    for (const f of flows.data ?? [])
      if (f.id !== initial?.id)
        for (const st of f.steps)
          if (st.kind === "ingest") for (const t of st.tables) out.set(t.target, `The flow ${f.id}`)
    return out
  }, [jobs.data, flows.data, initial?.id])
  // eslint-disable-next-line react-hooks/exhaustive-deps
  const clashes = useMemo(() => clashesOf(steps, owners), [json, owners])
  const problems = useMemo(
    () => problemsOf(initial ? null : id.trim(), params, steps, catalog.data, trigger.blocked, clashes),
    // eslint-disable-next-line react-hooks/exhaustive-deps
    [json, id, catalog.data, trigger.blocked, clashes],
  )
  const deps = dependencies(steps)
  const selectedDraft = drafts.find((d) => d.uid === selected) ?? null

  const update = (u: string, step: FlowStep) => {
    setPreview(null)
    setDrafts((ds) => {
      const old = ds.find((d) => d.uid === u)?.step
      let next = ds.map((d) => (d.uid === u ? { ...d, step } : d))
      if (old && old.key !== step.key && IDENTIFIER.test(step.key))
        next = next.map((d) =>
          d.uid === u
            ? d
            : {
                ...d,
                step: {
                  ...(renameIn(d.step, old.key, step.key) as FlowStep),
                  after: d.step.after?.map((a) => (a === old.key ? step.key : a)) ?? null,
                },
              },
        )
      return next
    })
  }
  const move = (i: number, by: number) => {
    setPreview(null)
    setDrafts((ds) => {
      const next = [...ds]
      const [d] = next.splice(i, 1)
      next.splice(i + by, 0, d)
      return next
    })
  }
  const remove = (d: Draft) => {
    const users = drafts.filter((o) => o.uid !== d.uid && JSON.stringify(o.step).includes(`\${tasks.${d.step.key}.`))
    if (
      !window.confirm(
        `Remove the step ${d.step.key}?` +
          (users.length ? `\n\n${users.map((u) => u.step.key).join(", ")} use its output.` : ""),
      )
    )
      return
    setPreview(null)
    setDrafts((ds) =>
      ds
        .filter((o) => o.uid !== d.uid)
        .map((o) => ({ ...o, step: { ...o.step, after: o.step.after?.filter((a) => a !== d.step.key) ?? null } })),
    )
    if (selected === d.uid) open(null)
  }
  const add = (kind: FlowStepKind, at = drafts.length) => {
    const d = { uid: uid(), step: newStep(kind, new Set(steps.map((s) => s.key))) }
    open(d.uid, drafts) // Cancel takes the new step away
    setDrafts((ds) => [...ds.slice(0, at), d, ...ds.slice(at)])
    setAdding(null)
    setPreview(null)
  }

  const validate = async (thenShowYaml = false) => {
    if (!FLOW_ID.test(flowId)) return setCheckError(new Error("Give the flow an id first"))
    setChecking(true)
    setCheckError(null)
    try {
      setPreview(await api.previewFlow(flowId, body()))
      if (thenShowYaml) setShowYaml(true)
    } catch (e) {
      setPreview(null)
      setCheckError(e as Error)
    } finally {
      setChecking(false)
    }
  }
  const submit = () =>
    save.mutate(
      { id: flowId, body: body(), createOnly: !initial },
      {
        onSuccess: (saved) => {
          setSavedJson(json)
          setPreview(null)
          if (!initial) onSaved(saved.id)
        },
      },
    )

  const declared = paramsOf(params)
  const startNow = () =>
    Object.keys(declared).length
      ? setRunning(true)
      : runFlow.mutate({ id: flowId, parameters: {} }, { onSuccess: (run) => openRun(run.id) })
  const openRun = (runId: string) => canOpenRuns && navigate(`/runs/${runId}`)

  // the graph, as the steps are edited
  const nodes: GraphNode[] = steps.map((s) => ({
    key: s.key,
    type: s.kind === "pipeline" ? "pipeline" : "python",
    description: `${stepLook(s).label}: ${stepDetail(s)}`,
    pipeline: s.kind === "pipeline" ? s.pipeline : null,
  }))
  const keys = new Set(steps.map((s) => s.key))
  const edges: GraphEdge[] = steps.flatMap((s) =>
    (deps.get(s.key) ?? []).filter((d) => keys.has(d)).map((d) => ({ source: d, target: s.key })),
  )

  return (
    <div className="grid gap-4">
      <div className="flex flex-wrap items-center gap-2">
        <Button variant="ghost" size="sm" onClick={onClose}>
          <ArrowLeft /> Flows
        </Button>
        <h2 className="mr-auto text-lg font-semibold">{initial ? initial.name : "New flow"}</h2>
        <Badge variant="secondary">
          Flow · {steps.length} step{steps.length === 1 ? "" : "s"}
        </Badge>
        {initial && !dirty && <Badge variant="outline">Saved</Badge>}
        {dirty && initial && <Badge variant="outline">Not saved</Badge>}
        <Button variant="outline" size="sm" onClick={() => validate()} loading={checking} disabled={!steps.length}>
          <ShieldCheck /> Validate
        </Button>
        <Button
          size="sm"
          onClick={submit}
          loading={save.isPending}
          disabled={problems.length > 0 || (!!initial && !dirty)}
          title={problems.length ? problems.join("\n") : undefined}
        >
          <Save /> {initial ? "Save" : "Create flow"}
        </Button>
        {initial && (
          <Button
            size="sm"
            variant="outline"
            onClick={startNow}
            loading={runFlow.isPending}
            disabled={dirty || initial.errors.length > 0}
            title={dirty ? "Save the flow first" : "Run the flow now"}
          >
            <Play /> Run
          </Button>
        )}
      </div>

      {save.error && <ErrorAlert title="Could not save the flow" error={save.error} />}
      {runFlow.error && <ErrorAlert title="Could not start the flow" error={runFlow.error} />}
      {runFlow.isSuccess && !canOpenRuns && (
        <p className="text-muted-foreground text-sm">Started: its runs are in the flow list.</p>
      )}
      {initial?.errors.length ? (
        <ErrorAlert title="The saved flow has problems" error={new Error(initial.errors.join("; "))} />
      ) : null}
      {running && initial && (
        <Card>
          <CardContent>
            <RunPipelineForm
              pipelineId={initial.id}
              parameters={Object.fromEntries(Object.entries(declared).map(([k, p]) => [k, fullSpec(p)]))}
              startWith={(values) => api.runFlow(initial.id, values)}
              openRun={canOpenRuns}
              onDone={() => setRunning(false)}
            />
          </CardContent>
        </Card>
      )}

      <Card>
        <CardHeader>
          <CardTitle className="text-base">Details</CardTitle>
        </CardHeader>
        <CardContent className="grid gap-4">
          <div className="grid gap-3 sm:grid-cols-[14rem_minmax(0,1fr)]">
            <label className="grid gap-1 text-sm">
              <span className="font-medium">Id</span>
              <Input
                value={initial ? initial.id : id}
                disabled={!!initial}
                onChange={(e) => setId(e.target.value)}
                suggestion={initial ? undefined : slug(name) || "daily_bank"}
                className="font-mono"
                aria-invalid={!initial && !!id && !FLOW_ID.test(id)}
              />
              <span className="text-muted-foreground text-xs">
                {initial ? `pipelines/${initial.id}.yaml` : "lowercase letters, digits, _ and -"}
              </span>
            </label>
            <label className="grid content-start gap-1 text-sm">
              <span className="font-medium">Name</span>
              <Input
                value={name}
                onChange={(e) => setName(e.target.value)}
                suggestion={flowId ? title(flowId) : "Daily bank flow"}
              />
            </label>
          </div>
          <label className="grid gap-1 text-sm">
            <span className="font-medium">Description</span>
            <Input
              value={description}
              onChange={(e) => setDescription(e.target.value)}
              placeholder="What the flow does (optional)"
            />
          </label>
          <div className="grid gap-2">
            <div className="grid gap-0.5">
              <span className="text-sm font-medium">Parameters</span>
              <span className="text-muted-foreground text-xs">
                Values given when the flow runs (its schedule uses the defaults). Steps use them with the {"{x}"}{" "}
                button.
              </span>
            </div>
            <ParametersEditor
              rows={params}
              onChange={(r) => {
                setParams(r)
                setPreview(null)
              }}
            />
          </div>
          <div className="grid gap-2">
            <span className="text-sm font-medium">Schedule</span>
            <TriggerFields trigger={trigger} manualText="The flow runs only when you start it." />
          </div>
        </CardContent>
      </Card>

      <div className="grid items-start gap-4 lg:grid-cols-[minmax(0,1fr)_minmax(0,1fr)]">
        <Card className="gap-0 py-0">
          <div className="flex items-center gap-2 border-b px-5 py-3.5">
            <span className="text-base font-semibold">Steps</span>
            <Badge variant="secondary" className="tabular-nums">
              {steps.length}
            </Badge>
            <span className="text-muted-foreground ml-auto hidden text-xs sm:inline">
              run top to bottom · click a step to edit it
            </span>
          </div>
          <div className="px-5 pt-5 pb-4">
            {!drafts.length && (
              <p className="text-muted-foreground mb-3 rounded-lg border border-dashed p-4 text-sm">
                No steps yet: add the first one. A step can use the outputs of the steps before it.
              </p>
            )}
            {drafts.map((d, i) => (
              <StepCard
                key={d.uid}
                n={i + 1}
                step={d.step}
                deps={deps.get(d.step.key) ?? []}
                defaultAfter={d.step.after == null}
                selected={selected === d.uid}
                problems={problems.filter((p) => p.startsWith(`${d.step.key}:`))}
                note={
                  d.step.kind === "search" &&
                  !d.step.types.length &&
                  catalog.data?.can_search &&
                  !catalog.data.search_types.length
                    ? "no object type has Fast search on yet: rebuilds nothing until one has"
                    : undefined
                }
                onSelect={() => open(selected === d.uid ? null : d.uid)}
                onUp={i ? () => move(i, -1) : undefined}
                onDown={i < drafts.length - 1 ? () => move(i, 1) : undefined}
                onRemove={() => remove(d)}
                insert={
                  i < drafts.length - 1 ? (
                    <AddStepMenu
                      at={i + 1}
                      open={adding === i + 1}
                      onToggle={(o) => setAdding(o ? i + 1 : null)}
                      onAdd={add}
                      catalog={catalog.data}
                      compact
                    />
                  ) : null
                }
              />
            ))}
            <div className="flex items-center gap-3">
              <span className="flex w-9 shrink-0 justify-center">
                <span className="text-muted-foreground flex size-9 items-center justify-center rounded-full border border-dashed">
                  <Plus className="size-4" />
                </span>
              </span>
              <div className="flex-1">
                <AddStepMenu
                  at={drafts.length}
                  open={adding === drafts.length}
                  onToggle={(o) => setAdding(o ? drafts.length : null)}
                  onAdd={add}
                  catalog={catalog.data}
                />
              </div>
            </div>
          </div>
        </Card>

        <div className="grid gap-4">
          {selectedDraft ? (
            <StepPanel
              key={selectedDraft.uid}
              step={selectedDraft.step}
              earlier={steps.slice(0, drafts.indexOf(selectedDraft)).map((s) => s.key)}
              refs={refsFor(selectedDraft.step.key, params, steps, deps, catalog.data)}
              catalog={catalog.data}
              catalogError={catalog.error}
              connections={connections.data ?? []}
              kinds={kinds.data ?? []}
              clashes={
                selectedDraft.step.kind === "ingest"
                  ? selectedDraft.step.tables.map(
                      (_, ri) => clashes.get(`${drafts.indexOf(selectedDraft)}:${ri}`) ?? {},
                    )
                  : []
              }
              usedSources={
                new Set(
                  steps.flatMap((st, si) =>
                    st.kind === "ingest" && si !== drafts.indexOf(selectedDraft)
                      ? st.tables.map((t) => `${st.connection}|${t.source.trim().toLowerCase()}`)
                      : [],
                  ),
                )
              }
              onChange={(s) => update(selectedDraft.uid, s)}
              onClose={() => open(null)}
              onCancel={() => {
                if (opened) setDrafts(opened)
                setPreview(null)
                open(null)
              }}
              save={{
                label: initial ? "Save flow" : "Create flow",
                // keep the step (close its panel), and save the flow when nothing else stops it
                onSave: () => {
                  open(null)
                  if (!problems.length && (!initial || dirty)) submit()
                },
                pending: save.isPending,
                blocked: problems,
                stepProblems: problems.filter((p) => p.startsWith(`${selectedDraft.step.key}:`)),
                saved: !!initial && !dirty,
              }}
            />
          ) : null}
          <Card className="gap-0 py-0">
            <div className="flex flex-wrap items-center gap-2 border-b px-5 py-3">
              <span className="text-base font-semibold">Graph</span>
              <span className="text-muted-foreground text-xs">
                {nodes.length} step{nodes.length === 1 ? "" : "s"} · {edges.length} link{edges.length === 1 ? "" : "s"}{" "}
                · updates as you edit
              </span>
              <Button
                variant="ghost"
                size="sm"
                className="ml-auto"
                onClick={() => (showYaml ? setShowYaml(false) : preview ? setShowYaml(true) : validate(true))}
                disabled={!steps.length}
              >
                <FileCode2 /> {showYaml ? "Hide YAML" : "View YAML"}
              </Button>
            </div>
            <CardContent className="grid gap-3 px-5 py-4">
              {nodes.length ? (
                <PipelineGraph
                  nodes={nodes}
                  edges={edges}
                  selected={selectedDraft?.step.key ?? null}
                  onSelect={(key) => open(drafts.find((d) => d.step.key === key)?.uid ?? null)}
                />
              ) : (
                <p className="text-muted-foreground rounded-lg border border-dashed p-6 text-center text-sm">
                  The steps appear here as you add them.
                </p>
              )}
              {showYaml && preview && (
                <pre className="bg-muted max-h-96 overflow-auto rounded-md p-3 font-mono text-xs">{preview.yaml}</pre>
              )}
            </CardContent>
          </Card>
          <CheckResult preview={preview} error={checkError} problems={problems} />
        </div>
      </div>
    </div>
  )
}

/** The outcome of Validate (the server's check), or the problems found before sending. */
function CheckResult({
  preview,
  error,
  problems,
}: {
  preview: FlowPreview | null
  error: Error | null
  problems: string[]
}) {
  if (error) return <ErrorAlert title="Could not validate" error={error} />
  const list = preview ? preview.errors : problems
  if (!preview && !list.length) return null
  if (!list.length)
    return (
      <div className="border-status-succeeded/30 bg-status-succeeded/8 flex items-start gap-2 rounded-lg border p-3 text-sm">
        <CheckCircle2 className="text-status-succeeded mt-0.5 size-4 shrink-0" />
        <div>
          <div className="text-status-succeeded font-medium">Valid</div>
          <div className="text-muted-foreground text-xs">
            Functions in src/, connections, pipelines, references and bronze tables checked by the server.
          </div>
        </div>
      </div>
    )
  return (
    <div className="border-status-failed/30 bg-status-failed/5 grid gap-1 rounded-lg border p-3 text-sm">
      <div className="text-status-failed flex items-center gap-2 font-medium">
        <TriangleAlert className="size-4" /> {preview ? "The server found problems" : "Before saving"}
      </div>
      <ul className="text-muted-foreground list-disc pl-5 text-xs">
        {list.map((p) => (
          <li key={p}>{p}</li>
        ))}
      </ul>
    </div>
  )
}

/** What is wrong before sending (the server has the last word, with Validate). */
function problemsOf(
  newId: string | null,
  params: ParamRow[],
  steps: FlowStep[],
  catalog: StepCatalog | undefined,
  scheduleBlocked: boolean,
  clashes: Map<string, Clash>,
): string[] {
  const out: string[] = []
  if (newId !== null && !FLOW_ID.test(newId)) out.push("Id: lowercase letters, digits, _ and -")
  const names = params.map((p) => p.name.trim()).filter(Boolean)
  for (const n of names) if (!IDENTIFIER.test(n)) out.push(`Parameter ${n}: letters, digits and _`)
  if (new Set(names).size !== names.length) out.push("Two parameters have the same name")
  if (scheduleBlocked) out.push("Schedule: fix the schedule")
  if (!steps.length) out.push("Add a step")
  if (catalog && !catalog.can_code && steps.some((s) => s.kind === "code" || s.kind === "pipeline"))
    out.push("Run workspace code and Run pipeline steps need the Pipelines tab")
  if (catalog && !catalog.can_search && steps.some((s) => s.kind === "search"))
    out.push("Rebuild fast search steps need the Object Model tab")
  const seen = new Set<string>()
  steps.forEach((s, i) => {
    const k = s.key
    if (s.kind === "ingest")
      s.tables.forEach((_, ri) => {
        const c = clashes.get(`${i}:${ri}`)
        if (c?.source) out.push(`${k}: ${c.source}`)
        if (c?.target) out.push(`${k}: ${c.target}`)
      })
    if (!IDENTIFIER.test(k)) out.push(`${k || `Step ${i + 1}`}: a step's name is letters, digits and _`)
    if (seen.has(k)) out.push(`${k}: two steps have this name`)
    for (const a of s.after ?? []) if (!seen.has(a)) out.push(`${k}: runs after ${a}, which isn't a step before it`)
    seen.add(k)
    if (s.kind === "ingest" && s.method === "folder") {
      if (!s.pipeline) out.push(`${k}: choose the pipeline that reads the shared folder`)
    } else if (s.kind === "ingest") {
      if (!s.connection) out.push(`${k}: choose a connection`)
      if (!s.tables.length) out.push(`${k}: add a table`)
      for (const t of s.tables) if (!TARGET.test(t.target)) out.push(`${k}: bronze table "${t.target}": a-z, 0-9 and _`)
    } else if (s.kind === "code") {
      const fn = catalog?.functions.find((f) => f.entrypoint === s.entrypoint)
      if (!s.entrypoint) out.push(`${k}: choose a function`)
      else if (catalog && !fn) out.push(`${k}: ${s.entrypoint} isn't in ${catalog.project || "the workspace"}/src/`)
      for (const a of fn?.arguments ?? [])
        if (a.required && s.arguments[a.name] === undefined) out.push(`${k}: ${a.name} needs a value`)
    } else if (s.kind === "search") {
      const known = new Set(catalog?.search_types.map((t) => t.api_name) ?? [])
      // none at all is no problem: the step then rebuilds nothing (its card says so), as the server runs it
      for (const t of s.types) if (catalog?.can_search && !known.has(t)) out.push(`${k}: ${t} has no Fast search`)
    } else {
      const p = catalog?.pipelines.find((x) => x.id === s.pipeline)
      if (!s.pipeline) out.push(`${k}: choose a pipeline`)
      for (const [n, d] of Object.entries(p?.parameters ?? {}))
        if (d.required && (d.default === undefined || d.default === null) && s.parameters[n] === undefined)
          out.push(`${k}: ${n} needs a value`)
    }
  })
  return out
}

/** The {x} menu of a step: the flow's parameters, the outputs of the steps it runs after, the run and the system. */
function refsFor(
  key: string,
  params: ParamRow[],
  steps: FlowStep[],
  deps: Map<string, string[]>,
  catalog: StepCatalog | undefined,
): RefGroup[] {
  const groups: RefGroup[] = []
  const names = params.map((p) => p.name.trim()).filter((n) => IDENTIFIER.test(n))
  if (names.length)
    groups.push({
      title: "Flow parameters",
      options: names.map((n) => ({ label: `params.${n}`, value: `\${params.${n}}` })),
    })
  const before = new Set(ancestors(key, deps))
  for (const s of steps) {
    if (!before.has(s.key)) continue
    const outputs =
      s.kind === "code"
        ? (catalog?.functions.find((f) => f.entrypoint === s.entrypoint)?.outputs ?? [])
        : s.kind === "ingest"
          ? ["rows"]
          : s.kind === "search"
            ? ["objects"]
            : []
    groups.push({
      title: `Output of ${s.key}`,
      step: s.key,
      options: outputs.map((o) => ({ label: `${s.key}.${o}`, value: `\${tasks.${s.key}.output.${o}}` })),
    })
  }
  groups.push({
    title: "Run",
    options: [
      { label: "run.id", value: "${run.id}" },
      { label: "system.start_date", value: "${system.start_date}" },
    ],
  })
  return groups
}

// ------------------------------------------------------------ a step's card
/** Where Add step's menu opens: a step's kind, each with what it does (a locked kind says why). */
function AddStepMenu({
  at,
  open,
  onToggle,
  onAdd,
  catalog,
  compact,
}: {
  at: number
  open: boolean
  onToggle: (open: boolean) => void
  onAdd: (kind: FlowStepKind, at: number) => void
  catalog: StepCatalog | undefined
  /** the small + on the line between two steps */
  compact?: boolean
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
      {compact ? (
        <button
          type="button"
          onClick={() => onToggle(!open)}
          aria-expanded={open}
          aria-label={`Insert a step here (position ${at + 1})`}
          title="Insert a step here"
          className={cn(
            "bg-background text-muted-foreground hover:border-primary hover:text-primary flex size-5 items-center justify-center rounded-full border transition-all",
            open
              ? "border-primary text-primary scale-110"
              : "opacity-0 group-hover/rail:opacity-100 focus-visible:opacity-100",
          )}
        >
          <Plus className="size-3" />
        </button>
      ) : (
        <Button variant="outline" className="w-full border-dashed" onClick={() => onToggle(!open)} aria-expanded={open}>
          <Plus /> Add step <ChevronDown />
        </Button>
      )}
      {open && (
        <div
          ref={menu}
          role="menu"
          className={cn(
            "bg-popover absolute z-30 grid w-72 gap-0.5 rounded-lg border p-1 shadow-lg",
            up ? "bottom-full mb-1" : "top-full mt-1",
            compact ? "left-0" : "left-1/2 -translate-x-1/2",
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
              kind === "ingest"
                ? catalog && !catalog.ingest_ready && "needs the workspace's Spark runtime"
                : kind === "search"
                  ? catalog && !catalog.can_search && "needs the Object Model tab: ask an admin"
                  : catalog && !catalog.can_code && "needs the Pipelines tab: ask an admin"
            return (
              <button
                key={kind}
                type="button"
                role="menuitem"
                onClick={() => onAdd(kind, at)}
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

/** A step on the flow's timeline: its kind's icon on the rail, a card with what it does, and its links. */
function StepCard({
  n,
  step,
  deps,
  defaultAfter,
  selected,
  problems,
  note,
  onSelect,
  onUp,
  onDown,
  onRemove,
  insert,
}: {
  n: number
  step: FlowStep
  deps: string[]
  defaultAfter: boolean
  selected: boolean
  problems: string[]
  /** something to know that doesn't stop the flow being saved */
  note?: string
  onSelect: () => void
  onUp?: () => void
  onDown?: () => void
  onRemove: () => void
  /** the + on the line to the next step (none after the last) */
  insert: React.ReactNode
}) {
  const look = stepLook(step)
  const Icon = look.icon
  const values: [string, unknown][] =
    step.kind === "code"
      ? Object.entries(step.arguments)
      : step.kind === "pipeline"
        ? Object.entries(step.parameters)
        : []
  const after = defaultAfter
    ? n > 1
      ? "after the step before"
      : "starts the flow"
    : deps.length
      ? `after ${deps.join(", ")}`
      : "starts with the first"
  const pills: [typeof Timer, string][] = [
    [CornerDownRight, after],
    ...(step.retries
      ? [[RotateCw, `${step.retries} retr${step.retries === 1 ? "y" : "ies"}`] as [typeof Timer, string]]
      : []),
    ...(step.timeout_seconds
      ? [[Timer, `${Math.round(step.timeout_seconds / 60)} min`] as [typeof Timer, string]]
      : []),
  ]
  const tables =
    step.kind === "ingest"
      ? step.tables.map((t) => t.target || t.source).filter(Boolean)
      : step.kind === "search"
        ? step.types
        : []
  return (
    <div className="group/step flex gap-3">
      {/* the rail: the kind's icon with the step's number, and the line to the next step */}
      <div className="group/rail relative flex w-9 shrink-0 flex-col items-center">
        <span
          className={cn(
            "relative flex size-9 items-center justify-center rounded-full ring-4 ring-transparent transition-shadow",
            look.tone,
            selected && "ring-primary/20",
          )}
        >
          <Icon className="size-4" />
          <span className="bg-background absolute -right-1 -bottom-1 flex size-4 items-center justify-center rounded-full border text-[10px] font-semibold tabular-nums">
            {n}
          </span>
        </span>
        <span className={cn("my-1 w-px flex-1", look.edge, "opacity-30")} />
        {insert && <div className="absolute bottom-0 left-1/2 z-10 -translate-x-1/2 translate-y-1/2">{insert}</div>}
      </div>

      <div
        className={cn(
          "bg-card mb-5 min-w-0 flex-1 rounded-xl border transition-all",
          selected
            ? "border-primary/60 ring-primary/15 shadow-sm ring-4"
            : "hover:border-foreground/20 hover:shadow-sm",
          problems.length > 0 && !selected && "border-status-failed/40",
        )}
      >
        <div className="flex items-start gap-2 px-4 pt-3">
          <button
            type="button"
            onClick={onSelect}
            className="grid min-w-0 flex-1 gap-0.5 text-left outline-none"
            aria-label={`${selected ? "Close" : "Edit"} step ${step.key}`}
            aria-expanded={selected}
          >
            <span className="flex min-w-0 items-center gap-2">
              <span className="truncate text-sm font-semibold">{look.label}</span>
              <span className="bg-muted text-muted-foreground shrink-0 rounded px-1.5 py-px font-mono text-[11px]">
                {step.key}
              </span>
            </span>
            <span className="text-muted-foreground truncate font-mono text-xs">{stepDetail(step)}</span>
          </button>
          <div
            className={cn(
              "flex shrink-0 items-center transition-opacity",
              selected ? "opacity-100" : "opacity-0 group-hover/step:opacity-100 focus-within:opacity-100",
            )}
          >
            <Button size="icon" variant="ghost" className="size-7" onClick={onUp} disabled={!onUp} aria-label="Move up">
              <ArrowUp />
            </Button>
            <Button
              size="icon"
              variant="ghost"
              className="size-7"
              onClick={onDown}
              disabled={!onDown}
              aria-label="Move down"
            >
              <ArrowDown />
            </Button>
            <Button
              size="icon"
              variant="ghost"
              className="text-muted-foreground hover:text-destructive size-7"
              onClick={onRemove}
              aria-label={`Remove step ${step.key}`}
            >
              <Trash2 />
            </Button>
          </div>
        </div>

        <button type="button" tabIndex={-1} onClick={onSelect} className="grid w-full gap-2 px-4 pt-2 pb-3 text-left">
          {tables.length > 0 && (
            <span className="flex flex-wrap gap-1">
              {tables.slice(0, 6).map((t) => (
                <span key={t} className="rounded-md border px-1.5 py-px font-mono text-[11px]">
                  {t}
                </span>
              ))}
              {tables.length > 6 && <span className="text-muted-foreground text-[11px]">+{tables.length - 6}</span>}
            </span>
          )}
          {values.length > 0 && (
            <span className="bg-muted/50 grid gap-1 rounded-lg px-2.5 py-2">
              {values.slice(0, 4).map(([k, v]) => {
                const ref = referenceLabel(v)
                return (
                  <span key={k} className="flex min-w-0 items-center gap-2 text-xs">
                    <span className="text-muted-foreground w-28 shrink-0 truncate font-mono">{k}</span>
                    {ref ? (
                      <RefChip label={ref} />
                    ) : (
                      <span className="truncate font-mono">{typeof v === "string" ? v : JSON.stringify(v)}</span>
                    )}
                  </span>
                )
              })}
              {values.length > 4 && <span className="text-muted-foreground text-xs">+{values.length - 4} more</span>}
            </span>
          )}
          <span className="flex flex-wrap items-center gap-1.5">
            {pills.map(([PillIcon, text]) => (
              <span
                key={text}
                className="text-muted-foreground bg-muted/60 inline-flex items-center gap-1 rounded-full px-2 py-0.5 text-[11px]"
              >
                <PillIcon className="size-3" /> {text}
              </span>
            ))}
          </span>
          {problems.length > 0 && (
            <span className="text-status-failed flex items-center gap-1 text-xs">
              <TriangleAlert className="size-3 shrink-0" /> {problems[0].slice(step.key.length + 2)}
              {problems.length > 1 && ` (+${problems.length - 1})`}
            </span>
          )}
          {note && !problems.length && (
            <span className="text-muted-foreground flex items-center gap-1 text-xs">
              <Info className="size-3 shrink-0" /> {note}
            </span>
          )}
        </button>
      </div>
    </div>
  )
}

// ------------------------------------------------------------ a step's panel
function StepPanel({
  step,
  earlier,
  refs,
  catalog,
  catalogError,
  connections,
  kinds,
  clashes,
  usedSources,
  onChange,
  onClose,
  onCancel,
  save,
}: {
  step: FlowStep
  earlier: string[]
  refs: RefGroup[]
  catalog: StepCatalog | undefined
  catalogError: Error | null
  connections: DbConnection[]
  kinds: DbKind[]
  /** an ingest step's rows: why each can't be saved */
  clashes: Clash[]
  /** "<connection>|<source>" read by the flow's other steps */
  usedSources: Set<string>
  onChange: (step: FlowStep) => void
  onClose: () => void
  /** put the steps back as they were when the panel opened, and close it */
  onCancel: () => void
  /** the flow's Save, here too: the editor's own is at the top of the page */
  save: {
    label: string
    onSave: () => void
    pending: boolean
    /** every problem of the flow: Save waits for none */
    blocked: string[]
    /** this step's */
    stepProblems: string[]
    saved: boolean
  }
}) {
  const others = save.blocked.length - save.stepProblems.length
  const status = save.stepProblems.length
    ? save.stepProblems[0].slice(step.key.length + 2) +
      (save.stepProblems.length > 1 ? ` (+${save.stepProblems.length - 1})` : "")
    : others
      ? `Save keeps this step; ${others} problem${others === 1 ? "" : "s"} elsewhere before the flow can be saved`
      : save.saved
        ? "Saved"
        : "Save keeps this step and saves the flow"
  return (
    <Card className="gap-3 pb-0">
      <CardHeader className="flex flex-row items-center gap-2">
        <KindIcon kind={step.kind} step={step} className="size-8" />
        <CardTitle className="flex-1 text-base">{stepLook(step).label}</CardTitle>
        <Button size="icon" variant="ghost" className="size-8" onClick={onClose} aria-label="Close the step">
          <X />
        </Button>
      </CardHeader>
      <CardContent className="grid gap-4">
        {catalogError && <ErrorAlert title="Could not read the step catalog" error={catalogError} />}
        {step.kind === "ingest" && (
          <IngestFields
            step={step}
            onChange={onChange}
            connections={connections}
            kinds={kinds}
            clashes={clashes}
            usedSources={usedSources}
            catalog={catalog}
          />
        )}
        {step.kind === "code" && <CodeFields step={step} onChange={onChange} catalog={catalog} refs={refs} />}
        {step.kind === "pipeline" && (
          <PipelineFields step={step} onChange={onChange} pipelines={catalog?.pipelines} refs={refs} />
        )}
        {step.kind === "search" && <SearchFields step={step} onChange={onChange} catalog={catalog} />}
        <CommonFields
          step={step}
          earlier={earlier}
          onChange={onChange}
          suggestedDescription={
            step.kind === "code"
              ? catalog?.functions.find((f) => f.entrypoint === step.entrypoint)?.description?.split("\n")[0]
              : step.kind === "pipeline"
                ? (catalog?.pipelines.find((x) => x.id === step.pipeline)?.description?.split("\n")[0] ??
                  catalog?.pipelines.find((x) => x.id === step.pipeline)?.name)
                : step.kind === "search"
                  ? `Bring ${step.types.length ? step.types.join(", ") : "every"} fast-search index up to date`
                  : step.connection && step.tables.length
                    ? `${step.tables.map((t) => t.target || t.source).join(", ")} from ${step.connection}`
                    : undefined
          }
        />
      </CardContent>
      {/* pinned to the bottom of the screen while the panel is long: Save without scrolling back up */}
      <div className="bg-card sticky bottom-0 z-10 flex flex-wrap items-center gap-2 rounded-b-xl border-t px-6 py-3">
        <span
          className={cn(
            "mr-auto flex min-w-0 items-center gap-1.5 text-xs",
            save.stepProblems.length ? "text-status-failed" : "text-muted-foreground",
          )}
          title={save.blocked.join("\n") || undefined}
        >
          {save.stepProblems.length ? (
            <TriangleAlert className="size-3.5 shrink-0" />
          ) : save.saved ? (
            <CheckCircle2 className="text-status-succeeded size-3.5 shrink-0" />
          ) : null}
          <span className="truncate">{status}</span>
        </span>
        <Button
          size="sm"
          variant="outline"
          onClick={onCancel}
          disabled={save.pending}
          title="Undo this panel's changes"
        >
          Cancel
        </Button>
        <Button
          size="sm"
          onClick={save.onSave}
          loading={save.pending}
          disabled={save.stepProblems.length > 0}
          title={save.stepProblems.join("\n") || undefined}
        >
          <Save /> Save
        </Button>
      </div>
    </Card>
  )
}

function CommonFields({
  step,
  earlier,
  onChange,
  suggestedDescription,
}: {
  step: FlowStep
  earlier: string[]
  onChange: (step: FlowStep) => void
  /** offered in the empty description box, Tab fills it in */
  suggestedDescription?: string | null
}) {
  const custom = step.after != null
  return (
    <div className="grid gap-3 border-t pt-4">
      <div className="grid gap-3 sm:grid-cols-2">
        <label className="grid gap-1 text-sm">
          <span className="font-medium">Step name</span>
          <Input
            value={step.key}
            className="font-mono"
            suggestion={suggestedKey(step)}
            aria-invalid={!IDENTIFIER.test(step.key)}
            onChange={(e) => onChange({ ...step, key: e.target.value })}
          />
          <span className="text-muted-foreground text-xs">later steps use its output by this name</span>
        </label>
        <label className="grid content-start gap-1 text-sm">
          <span className="font-medium">Description</span>
          <Input
            value={step.description ?? ""}
            suggestion={suggestedDescription || undefined}
            placeholder={suggestedDescription ? undefined : "shown in the graph (optional)"}
            onChange={(e) => onChange({ ...step, description: e.target.value || null })}
          />
        </label>
      </div>
      {earlier.length > 0 && (
        <div className="grid gap-1.5 text-sm">
          <span className="font-medium">Runs after</span>
          <div className="flex flex-wrap gap-x-4 gap-y-1.5">
            <label className="flex items-center gap-1.5">
              <input
                type="radio"
                className="accent-primary"
                checked={!custom}
                onChange={() => onChange({ ...step, after: null })}
              />
              the step before ({earlier[earlier.length - 1]})
            </label>
            <label className="flex items-center gap-1.5">
              <input
                type="radio"
                className="accent-primary"
                checked={custom}
                onChange={() => onChange({ ...step, after: [earlier[earlier.length - 1]] })}
              />
              chosen steps
            </label>
          </div>
          {custom && (
            <div className="flex flex-wrap gap-x-4 gap-y-1.5 pl-5">
              {earlier.map((k) => (
                <label key={k} className="flex items-center gap-1.5 font-mono text-xs">
                  <input
                    type="checkbox"
                    className="accent-primary"
                    checked={step.after!.includes(k)}
                    onChange={(e) =>
                      onChange({
                        ...step,
                        after: e.target.checked ? [...step.after!, k] : step.after!.filter((a) => a !== k),
                      })
                    }
                  />
                  {k}
                </label>
              ))}
              <span className="text-muted-foreground text-xs">none ticked: starts with the first step</span>
            </div>
          )}
        </div>
      )}
      <div className="grid gap-3 sm:grid-cols-2">
        <label className="grid gap-1 text-sm">
          <span className="font-medium">Retries</span>
          <Input
            type="number"
            min={0}
            max={10}
            value={step.retries ?? 0}
            onChange={(e) => onChange({ ...step, retries: Math.min(10, Math.max(0, +e.target.value || 0)) })}
          />
          <span className="text-muted-foreground text-xs">extra attempts after a failure</span>
        </label>
        <label className="grid content-start gap-1 text-sm">
          <span className="font-medium">Timeout, minutes</span>
          <Input
            type="number"
            min={0}
            value={step.timeout_seconds ? step.timeout_seconds / 60 : ""}
            placeholder="none"
            onChange={(e) =>
              onChange({ ...step, timeout_seconds: +e.target.value > 0 ? Math.round(+e.target.value * 60) : null })
            }
          />
        </label>
      </div>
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
              {/* a new tab: the flow being edited stays open here */}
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
                Add one on {/* a new tab: the flow being edited stays open here */}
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

function CodeFields({
  step,
  onChange,
  catalog,
  refs,
}: {
  step: CodeFlowStep
  onChange: (step: FlowStep) => void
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
            The workspace's own Python code. It's edited in the Workspace tab; the flow calls it by its name.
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
              {x.is_flow ? " · flow" : ""}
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
