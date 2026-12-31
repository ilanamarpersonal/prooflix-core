import { useEffect, useRef, useState } from "react"
import { Link, Navigate, useNavigate, useParams, useSearchParams } from "react-router"
import { ArrowUpRight, FileCode2, List, Loader2, PanelRightOpen, Pencil, Trash2, Workflow, X } from "lucide-react"

import { ErrorAlert, ValidationErrors } from "@prooflix/ui/app/error-alert"
import { KIND } from "@/components/step-fields"
import { IngestStepPanel } from "@/components/ingest-step-panel"
import { AddStepMenu } from "@/components/step-forms"
import { OtherStepPanel } from "@/components/other-step-panel"
import { KeyValues } from "@/components/key-values"
import { PageHeader } from "@prooflix/ui/app/page-header"
import { PipelineDetailsForm } from "@/components/pipeline-details-form"
import { PipelineApiPanel } from "@/components/pipeline-api-panel"
import { PipelineGraph } from "@/components/pipeline-graph"
import { RunButton } from "@/components/run-button"
import { RunOutput } from "@/components/run-output"
import { RunsTable } from "@/components/runs-table"
import { TaskActionsMenu, type TaskAction } from "@/components/task-actions-menu"
import { StatusBadge } from "@/components/status-badge"
import { TaskTypeIcon } from "@/components/task-type-icon"
import { RunningBadge, isRunActive, useJustRan } from "@/components/running-badge"
import { StopButton } from "@/components/stop-button"
import { TaskCodeView } from "@/components/task-code-view"
import { TriggerCard } from "@/components/trigger-card"
import { YamlEditor } from "@/components/yaml-editor"
import { Button } from "@prooflix/ui/components/ui/button"
import { Card, CardAction, CardContent, CardHeader, CardTitle } from "@prooflix/ui/components/ui/card"
import { Skeleton } from "@prooflix/ui/components/ui/skeleton"
import { Tabs, TabsContent, TabsList, TabsTrigger } from "@prooflix/ui/components/ui/tabs"
import {
  ApiError,
  useAuthStatus,
  useDeletePipeline,
  useIngestSteps,
  usePipeline,
  usePipelineStep,
  usePipelineStepCatalog,
  useRunTree,
  useRuns,
} from "@/lib/api"
import type { FlowStepKind, RunStatus } from "@/lib/types"
import { cn, formatDateTime, formatDuration } from "@/lib/utils"

export function PipelineDetailPage() {
  const { pipelineId = "" } = useParams()
  const navigate = useNavigate()
  const { data: pipeline, isLoading, error } = usePipeline(pipelineId)
  // a pipeline that starts on its own: watch every second, so its short runs show as running
  const startsByItself = !!pipeline?.schedule?.enabled || !!pipeline?.spec?.continuous
  const runs = useRuns({ pipeline: pipelineId, rootOnly: false }, startsByItself)
  const del = useDeletePipeline()
  const [params, setParams] = useSearchParams()
  const [selected, setSelected] = useState<string | null>(null)
  const ingest = useIngestSteps(pipelineId, !!pipeline?.valid)
  const removeStep = usePipelineStep(pipelineId)
  const auth = useAuthStatus().data
  // with users on, only an admin may delete a pipeline or a step (the server checks it too)
  const canDelete = !auth?.enabled || auth.user?.role === "admin"
  // the step being edited (key null: one being added), instead of the selected task
  const [editing, setEditing] = useState<{ kind: FlowStepKind; key: string | null } | null>(() => {
    const kind = params.get("add") // from New pipeline: its first step
    return kind && kind in KIND ? { kind: kind as FlowStepKind, key: null } : null
  })
  useEffect(() => {
    if (params.has("add")) setParams({}, { replace: true })
  }, [params, setParams])
  const [adding, setAdding] = useState(false)
  const catalog = usePipelineStepCatalog(pipelineId)
  const [renaming, setRenaming] = useState(false)
  // Open task: brings the task's card into view and outlines it for a moment (it is below the graph)
  const taskCard = useRef<HTMLDivElement>(null)
  const [opened, setOpened] = useState(0)
  useEffect(() => {
    if (!opened) return
    taskCard.current?.scrollIntoView({ block: "nearest", behavior: "smooth" })
    const timer = setTimeout(() => setOpened(0), 1500)
    return () => clearTimeout(timer)
  }, [opened])
  const edit = (kind: FlowStepKind, key: string | null) => {
    setSelected(null)
    setEditing({ kind, key })
  }
  const show = (key: string | null) => {
    setEditing(null)
    setSelected(key)
  }
  // a run of this pipeline that is (or was, on this visit) running: its printout shows under the graph
  const activeId = runs.data?.find((r) => r.pipeline === pipelineId && isRunActive(r))?.id
  const [watched, setWatched] = useState<string | null>(null)
  const justRan = useJustRan(runs.data?.find((r) => r.pipeline === pipelineId && r.depth === 0))
  useEffect(() => {
    if (activeId) setWatched(activeId)
  }, [activeId])

  if (isLoading) return <Skeleton className="h-96 w-full" />
  // The pipeline was removed from the workspace: show the list (empty if none are left).
  if (error instanceof ApiError && error.status === 404) return <Navigate to="/pipelines" replace />
  // (a failed background refresh keeps what is on screen)
  if (!pipeline) return <ErrorAlert title="Could not load pipeline" error={error} />

  // newest run started from this pipeline (not as a sub-run of another one)
  const latest = runs.data?.find((r) => r.pipeline === pipeline.id && r.depth === 0) ?? runs.data?.[0]
  // runs of this pipeline still going, also as a sub-pipeline of another (newest first)
  const activeRuns = runs.data?.filter((r) => r.pipeline === pipeline.id && isRunActive(r)) ?? []
  const running = activeRuns[0]
  const shown = running ?? latest // the run the card shows
  const pulse = !running && justRan ? justRan : null
  // while a run is going, the graph shows each task's live status (the runs list polls every second)
  const liveStatuses = running
    ? (Object.fromEntries(Object.entries(running.tasks).map(([k, t]) => [k, t.status])) as Record<string, RunStatus>)
    : undefined
  const runningTasks = running
    ? Object.entries(running.tasks)
        .filter(([, t]) => t.status === "RUNNING")
        .map(([k]) => k)
    : []
  const tasks = (pipeline.spec?.tasks as Record<string, unknown>[] | undefined) ?? []
  const selectedTask = tasks.find((t) => t.key === selected)

  // A task's links: its source code and the pipeline it calls.
  const deleteStep = (key: string) => {
    const waiting = pipeline.graph.edges.filter((e) => e.source === key).map((e) => e.target)
    const after = pipeline.graph.edges.filter((e) => e.target === key).map((e) => e.source)
    const only = pipeline.graph.nodes.length === 1
    const then = only
      ? " It is the only step: the pipeline can't run until you add another."
      : !waiting.length
        ? ""
        : after.length
          ? ` ${waiting.join(", ")} will run after ${after.join(", ")} instead.`
          : ` ${waiting.join(", ")} will no longer wait for it.`
    if (!confirm(`Delete the step ${key} from ${pipeline.name}?${then} Tables it wrote stay.`)) return
    removeStep.mutate({ key, step: null, before: [] }, { onSuccess: () => show(null) })
  }
  const taskLinks = (key: string): TaskAction[] => {
    const node = pipeline.graph.nodes.find((n) => n.key === key)
    const links: TaskAction[] = []
    if (ingest.data?.steps.some((s) => s.key === key))
      links.push({ label: "Edit ingestion", icon: Pencil, onSelect: () => edit("ingest", key) })
    const other = ingest.data?.other_steps.find((s) => s.key === key)
    if (other && (other.kind !== "search" || catalog.data?.can_search))
      links.push({ label: "Edit step", icon: Pencil, onSelect: () => edit(other.kind, key) })
    if (node?.source_file)
      links.push({
        label: "Open source code",
        icon: FileCode2,
        onSelect: () => navigate(`/workspace?${new URLSearchParams({ path: node.source_file! })}`),
      })
    if (node?.pipeline)
      links.push({
        label: `Open pipeline ${node.pipeline}`,
        icon: Workflow,
        onSelect: () => navigate(`/pipelines/${node.pipeline}`),
      })
    if (canDelete && pipeline.valid && ingest.data && !ingest.data.generated)
      links.push({ label: "Delete step", icon: Trash2, onSelect: () => deleteStep(key) })
    return links
  }

  const remove = () => {
    if (!confirm(`Delete pipeline '${pipeline.id}'? This deletes its YAML file.`)) return
    del.mutate(pipeline.id, { onSuccess: () => navigate("/pipelines") })
  }

  return (
    <>
      <PageHeader
        eyebrow={
          <Link to="/pipelines" className="hover:underline">
            Pipelines
          </Link>
        }
        title={
          <span className="flex min-w-0 items-center gap-2">
            <span className="truncate">{pipeline.name}</span>
            {pipeline.valid && ingest.data && !ingest.data.generated && !renaming && (
              <Button
                variant="ghost"
                size="icon"
                className="text-muted-foreground size-7 shrink-0"
                aria-label="Edit name and description"
                title="Edit name and description"
                onClick={() => setRenaming(true)}
              >
                <Pencil />
              </Button>
            )}
            <RunningBadge runs={activeRuns} className="text-sm" />
          </span>
        }
        description={pipeline.description}
        actions={
          <>
            <Button variant="outline" asChild>
              <Link to="/pipelines">
                <List /> All pipelines
              </Link>
            </Button>
            {canDelete && (
              <Button variant="outline" onClick={remove} disabled={del.isPending}>
                <Trash2 /> Delete
              </Button>
            )}
            {pipeline.file && (
              <Button variant="outline" asChild>
                <Link to={`/workspace?${new URLSearchParams({ path: pipeline.file })}`}>
                  <FileCode2 /> Source
                </Link>
              </Button>
            )}
            <StopButton runs={activeRuns} />
            <RunButton pipeline={pipeline} openParameters={params.get("run") === "1"} />
          </>
        }
      />

      <div className="mb-4 grid gap-4">
        {renaming && <PipelineDetailsForm pipeline={pipeline} onDone={() => setRenaming(false)} />}
        {del.error && <ErrorAlert title="Could not delete" error={del.error} />}
        <ValidationErrors errors={pipeline.errors} />
        {pipeline.valid && <TriggerCard pipeline={pipeline} />}
        {shown && (
          <Card className={cn("py-3", (running || pulse) && "border-status-running/50 bg-status-running/5")}>
            <CardContent className="flex flex-wrap items-center gap-3 px-4 text-sm">
              <span className="font-medium">
                {running
                  ? activeRuns.length > 1
                    ? `Running now (${activeRuns.length} runs)`
                    : "Running now"
                  : "Latest run"}
              </span>
              <StatusBadge status={shown.status} />
              {pulse && (
                <span className="text-status-running flex items-center gap-1.5 font-medium">
                  <Loader2 className="size-3.5 animate-spin" />
                  just ran · {formatDuration(pulse.started_at, pulse.ended_at)}
                </span>
              )}
              <span className="text-muted-foreground">
                <span className="font-mono">{shown.id}</span> · {running ? "started " : ""}
                {formatDateTime(shown.started_at ?? shown.created_at)}
                {running && running.depth > 0 && " · as a sub-pipeline"}
              </span>
              {runningTasks.length > 0 && (
                <span className="text-status-running flex items-center gap-1.5 font-medium">
                  <Loader2 className="size-3.5 animate-spin" />
                  now: <span className="font-mono">{runningTasks.join(", ")}</span>
                </span>
              )}
              <Button variant="outline" size="sm" className="ml-auto" asChild>
                <Link to={`/runs/${shown.id}`}>
                  Open tasks and printout <ArrowUpRight />
                </Link>
              </Button>
            </CardContent>
          </Card>
        )}
      </div>

      <Tabs defaultValue="graph">
        <TabsList>
          <TabsTrigger value="graph">Graph</TabsTrigger>
          <TabsTrigger value="yaml">YAML</TabsTrigger>
          <TabsTrigger value="runs">Runs</TabsTrigger>
          <TabsTrigger value="api">API</TabsTrigger>
        </TabsList>

        <TabsContent value="graph" className="grid grid-cols-[minmax(0,1fr)] gap-4">
          <div className="grid min-w-0 content-start gap-4">
            {pipeline.valid && ingest.data && (
              <div className="flex flex-wrap items-center justify-end gap-3">
                {ingest.data.generated ? (
                  <span className="text-muted-foreground text-xs">{ingest.data.refused}</span>
                ) : (
                  <div className="w-44">
                    <AddStepMenu
                      end
                      open={adding}
                      onToggle={setAdding}
                      onAdd={(kind) => {
                        setAdding(false)
                        edit(kind, null)
                      }}
                      catalog={catalog.data}
                      locked={ingest.data.refused ? { ingest: ingest.data.refused } : undefined}
                    />
                  </div>
                )}
              </div>
            )}
            {pipeline.graph.nodes.length ? (
              <PipelineGraph
                nodes={pipeline.graph.nodes}
                edges={pipeline.graph.edges}
                statuses={liveStatuses}
                selected={editing ? editing.key : selected}
                onSelect={show}
                actions={(n) => [
                  selected === n.key && !editing
                    ? { label: "Close task", icon: X, onSelect: () => show(null) }
                    : {
                        label: "Open task",
                        icon: PanelRightOpen,
                        onSelect: () => {
                          show(n.key)
                          setOpened((c) => c + 1)
                        },
                      },
                  ...taskLinks(n.key),
                ]}
              />
            ) : (
              <p className="text-muted-foreground rounded-lg border border-dashed p-6 text-center text-sm">
                {pipeline.valid
                  ? "No steps yet. Choose one with Add step, or write it in the YAML tab."
                  : "Fix the YAML errors to see the graph."}
              </p>
            )}
            {removeStep.error && (
              <ErrorAlert title={`Could not delete ${removeStep.variables?.key}`} error={removeStep.error} />
            )}
            {editing && editing.kind !== "ingest" && ingest.data && (
              <OtherStepPanel
                key={editing.key ?? `new ${editing.kind}`}
                pipeline={pipeline}
                kind={editing.kind}
                step={ingest.data.other_steps.find((s) => s.key === editing.key) ?? null}
                steps={ingest.data.other_steps}
                folderReaders={ingest.data.folder_readers}
                canDelete={canDelete}
                onDone={show}
              />
            )}
            {editing?.kind === "ingest" && ingest.data && (
              <IngestStepPanel
                key={editing.key ?? "new"}
                pipeline={pipeline}
                step={ingest.data.steps.find((s) => s.key === editing.key) ?? null}
                canDelete={canDelete}
                ingestKeys={ingest.data.steps.map((s) => s.key)}
                onDone={show}
              />
            )}
            {selectedTask && !editing && (
              <Card
                ref={taskCard}
                className={cn("scroll-my-4 gap-3 transition-shadow", !!opened && "ring-primary ring-2")}
              >
                <CardHeader>
                  <CardTitle className="flex items-center gap-2">
                    <TaskTypeIcon type={selectedTask.type as "python"} /> {String(selectedTask.key)}
                  </CardTitle>
                  <CardAction>
                    <TaskActionsMenu
                      taskKey={String(selectedTask.key)}
                      actions={[
                        ...taskLinks(String(selectedTask.key)),
                        { label: "Close", icon: X, onSelect: () => setSelected(null) },
                      ]}
                    />
                  </CardAction>
                </CardHeader>
                <CardContent className="grid gap-4">
                  <TaskCodeView pipelineId={pipeline.id} taskKey={String(selectedTask.key)} />
                  <KeyValues
                    values={Object.fromEntries(
                      Object.entries(selectedTask).filter(
                        ([k, v]) =>
                          k !== "key" &&
                          v !== null &&
                          !(Array.isArray(v) && !v.length) &&
                          !(typeof v === "object" && !Array.isArray(v) && !Object.keys(v as object).length),
                      ),
                    )}
                  />
                </CardContent>
              </Card>
            )}
            {watched && <LiveRunOutput runId={watched} />}
          </div>
        </TabsContent>

        <TabsContent value="yaml">
          {/* re-mount when the saved file changes so the editor shows the new text */}
          <YamlEditor key={pipeline.source} pipelineId={pipeline.id} savedSource={pipeline.source} />
        </TabsContent>

        <TabsContent value="runs">
          <Card className="py-2">
            <CardContent className="px-2">
              <RunsTable runs={runs.data} loading={runs.isLoading} showPipeline={false} />
            </CardContent>
          </Card>
        </TabsContent>

        <TabsContent value="api">
          <PipelineApiPanel pipeline={pipeline} />
        </TabsContent>
      </Tabs>
    </>
  )
}

/** The printout of a run of this pipeline, live while it runs (the same Output panel as the run's page). */
function LiveRunOutput({ runId }: { runId: string }) {
  const tree = useRunTree(runId)
  if (tree.error) return <ErrorAlert title="Could not load the run's printout" error={tree.error} assist={false} />
  if (!tree.data) return <Skeleton className="h-40 w-full" />
  return (
    <RunOutput
      run={tree.data}
      description={`What each task of run ${runId} printed, in the order they ran. Open tasks and printout shows one task's own.`}
    />
  )
}
