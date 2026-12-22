import { useState } from "react"
import { Link, useNavigate, useSearchParams } from "react-router"
import { AlarmClock, Loader2, Pencil, Play, Plus, Trash2 } from "lucide-react"

import { ErrorAlert } from "@prooflix/ui/app/error-alert"
import { Badge } from "@prooflix/ui/components/ui/badge"
import { Button } from "@prooflix/ui/components/ui/button"
import { Card, CardContent } from "@prooflix/ui/components/ui/card"
import { Skeleton } from "@prooflix/ui/components/ui/skeleton"
import { Table, TableBody, TableCell, TableHead, TableHeader, TableRow } from "@prooflix/ui/components/ui/table"
import { FlowEditor } from "@/components/flow-editor"
import { KindIcon, fullSpec } from "@/components/flow-fields"
import { Step } from "@/components/ingestion-steps"
import { RunPipelineForm } from "@/components/run-pipeline-form"
import { activeRunsByPipeline } from "@/components/running-badge"
import { StatusBadge } from "@/components/status-badge"
import { StopButton } from "@/components/stop-button"
import { api, useAuthStatus, useDeleteFlow, useFlows, useRunFlow, useRuns, useStepCatalog } from "@/lib/api"
import { describeCron } from "@/lib/schedule"
import type { Flow, Run } from "@/lib/types"
import { cn, formatDateTime } from "@/lib/utils"

const NEW = "new"

/** Users without the Pipelines tab can't open a run's page. */
function useCanOpenRuns(): boolean {
  const auth = useAuthStatus().data
  return !auth?.enabled || !!auth.user?.visible_tabs.includes("pipelines")
}

/** A flow with parameters opens the run form first (its values, defaults filled in). */
const asksValues = (f: Flow) => Object.keys(f.parameters).length > 0

/**
 * The Flow method's screen: its flows (steps, trigger, last run, Run / Stop, edit, delete) and, with
 * ?flow=<id> (or ?flow=new), a flow's editor.
 */
export function FlowIngestion() {
  const [params, setParams] = useSearchParams()
  const open = params.get("flow")
  const canOpenRuns = useCanOpenRuns()
  const show = (flow: string | null) =>
    setParams((p) => {
      const next = new URLSearchParams(p)
      if (flow) next.set("flow", flow)
      else next.delete("flow")
      return next
    })

  if (open)
    return (
      <FlowEditor
        flowId={open === NEW ? null : open}
        onClose={() => show(null)}
        onSaved={(id) => show(id)}
        canOpenRuns={canOpenRuns}
      />
    )
  return <FlowList onOpen={show} canOpenRuns={canOpenRuns} />
}

function FlowList({ onOpen, canOpenRuns }: { onOpen: (flow: string) => void; canOpenRuns: boolean }) {
  const flows = useFlows()
  const catalog = useStepCatalog()
  const runs = useRuns({ rootOnly: true, limit: 200 })
  const going = activeRunsByPipeline(runs.data)
  const [runFor, setRunFor] = useState<Flow | null>(null)
  const list = flows.data ?? []
  const lastOf = (id: string): Run | undefined => runs.data?.find((r) => r.pipeline === id)

  return (
    <div className="grid gap-0">
      <Step
        n={1}
        title="Build a flow"
        done={list.length > 0}
        description="A flow runs steps in order on one schedule: ingest tables, run a function of the workspace's own code, run a pipeline with parameters. A step can use the flow's parameters and the outputs of the steps before it."
      >
        <div className="flex flex-wrap items-center gap-3">
          <Button onClick={() => onOpen(NEW)}>
            <Plus /> New flow
          </Button>
          {catalog.data && (
            <span className="text-muted-foreground text-xs">
              {catalog.data.functions.length} function{catalog.data.functions.length === 1 ? "" : "s"} in{" "}
              <span className="font-mono">{catalog.data.project || "the workspace"}/src/</span> ·{" "}
              {catalog.data.pipelines.length} pipelines
            </span>
          )}
        </div>
      </Step>
      <Step
        n={2}
        title="Run or schedule the flows"
        last
        description="Run a flow now (with its parameters), or give it a schedule in its editor. Its steps' runs and logs are in the run."
      >
        {flows.error && <ErrorAlert title="Could not list the flows" error={flows.error} />}
        {runFor && (
          <Card>
            <CardContent>
              <RunPipelineForm
                pipelineId={runFor.id}
                parameters={Object.fromEntries(Object.entries(runFor.parameters).map(([k, p]) => [k, fullSpec(p)]))}
                startWith={(values) => api.runFlow(runFor.id, values)}
                openRun={canOpenRuns}
                onDone={() => setRunFor(null)}
              />
            </CardContent>
          </Card>
        )}
        {flows.isLoading ? (
          <Skeleton className="h-24" />
        ) : !list.length ? (
          <p className="text-muted-foreground rounded-lg border border-dashed p-4 text-sm">No flows yet.</p>
        ) : (
          <div className="overflow-x-auto rounded-lg border">
            <Table>
              <TableHeader>
                <TableRow>
                  <TableHead>Flow</TableHead>
                  <TableHead>Steps</TableHead>
                  <TableHead>Trigger</TableHead>
                  <TableHead>Last run</TableHead>
                  <TableHead className="text-right">Actions</TableHead>
                </TableRow>
              </TableHeader>
              <TableBody>
                {list.map((f) => (
                  <FlowRow
                    key={f.id}
                    flow={f}
                    active={going.get(f.id)}
                    last={lastOf(f.id)}
                    canOpenRuns={canOpenRuns}
                    locked={
                      !catalog.data
                        ? undefined
                        : !catalog.data.can_code && f.steps.some((st) => st.kind === "code" || st.kind === "pipeline")
                          ? "It runs workspace code or a pipeline: that needs the Pipelines tab"
                          : !catalog.data.can_search && f.steps.some((st) => st.kind === "search")
                            ? "It rebuilds fast search: that needs the Object Model tab"
                            : undefined
                    }
                    onOpen={() => onOpen(f.id)}
                    onRunWithValues={() => setRunFor(f)}
                  />
                ))}
              </TableBody>
            </Table>
          </div>
        )}
      </Step>
    </div>
  )
}

function FlowRow({
  flow,
  active,
  last,
  canOpenRuns,
  locked,
  onOpen,
  onRunWithValues,
}: {
  flow: Flow
  active: Run[] | undefined
  last: Run | undefined
  canOpenRuns: boolean
  /** it runs code or a pipeline, and the user hasn't the Pipelines tab: seen, not run, changed or deleted */
  /** why the user may not run or delete it (undefined: they may) */
  locked?: string
  onOpen: () => void
  onRunWithValues: () => void
}) {
  const navigate = useNavigate()
  const run = useRunFlow()
  const del = useDeleteFlow()
  const s = flow.schedule
  const broken = flow.errors.length > 0
  const lockedWhy = locked
  const start = () =>
    asksValues(flow)
      ? onRunWithValues()
      : run.mutate({ id: flow.id, parameters: {} }, { onSuccess: (r) => canOpenRuns && navigate(`/runs/${r.id}`) })
  const remove = () =>
    window.confirm(`Delete the flow ${flow.name}? Its bronze tables and run history stay.`) && del.mutate(flow.id)
  return (
    <TableRow>
      <TableCell className="align-top">
        <button type="button" onClick={onOpen} className="grid gap-0.5 text-left hover:underline">
          <span className="font-medium">{flow.name}</span>
          <span className="text-muted-foreground font-mono text-xs">{flow.id}</span>
        </button>
        {flow.description && <div className="text-muted-foreground mt-0.5 max-w-sm text-xs">{flow.description}</div>}
        {broken && <div className="text-status-failed mt-1 max-w-sm text-xs">{flow.errors[0]}</div>}
        {(run.error || del.error) && (
          <div className="text-status-failed mt-1 max-w-sm text-xs">{(run.error ?? del.error)!.message}</div>
        )}
      </TableCell>
      <TableCell className="align-top">
        <div className="flex items-center gap-1" title={flow.steps.map((st) => st.key).join(" → ")}>
          {flow.steps.slice(0, 6).map((st) => (
            <KindIcon key={st.key} kind={st.kind} step={st} className="size-6" />
          ))}
          <span className="text-muted-foreground ml-1 text-xs">{flow.steps.length}</span>
        </div>
      </TableCell>
      <TableCell className="align-top text-sm">
        {!s ? (
          <span className="text-muted-foreground">Manual only</span>
        ) : (
          <div className={cn("grid gap-0.5", !s.enabled && "text-muted-foreground")}>
            <div>{describeCron(s.cron)}</div>
            {s.enabled ? (
              <div className="text-muted-foreground flex items-center gap-1 text-xs">
                <AlarmClock className="size-3" /> next {formatDateTime(s.next_run)}
              </div>
            ) : (
              <Badge variant="outline">disabled</Badge>
            )}
          </div>
        )}
      </TableCell>
      <TableCell className="align-top text-sm">
        {active?.length ? (
          <Badge variant="outline" className="text-status-running border-status-running/40 w-fit">
            <Loader2 className="animate-spin" /> running
          </Badge>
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
      <TableCell className="align-top">
        <div className="flex justify-end gap-1.5">
          {active?.length ? (
            <StopButton runs={active} size="sm" />
          ) : (
            <Button size="sm" onClick={start} loading={run.isPending} disabled={broken || !!locked} title={lockedWhy}>
              <Play /> Run now
            </Button>
          )}
          <Button size="sm" variant="outline" onClick={onOpen} aria-label={`Edit ${flow.name}`} title="Edit">
            <Pencil />
          </Button>
          <Button
            size="sm"
            variant="outline"
            onClick={remove}
            loading={del.isPending}
            disabled={!!active?.length || !!locked}
            aria-label={`Delete ${flow.name}`}
            title={lockedWhy ?? "Delete"}
          >
            <Trash2 />
          </Button>
        </div>
      </TableCell>
    </TableRow>
  )
}
