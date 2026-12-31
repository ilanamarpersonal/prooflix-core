import { useMemo, useState } from "react"

import { ErrorAlert } from "@prooflix/ui/app/error-alert"
import { PipelineFields } from "@/components/flow-editor"
import type { RefGroup } from "@/components/flow-fields"
import { otherSteps, StepPanel } from "@/components/step-panel"
import { usePipelines } from "@/lib/api"
import type { PipelineDetail, PipelineFlowStep } from "@/lib/types"

const TENANT = "tenant_id"

/** A step that runs another pipeline: which one, and its parameters. ``step`` null: a new one, after the last steps. */
export function PipelineStepPanel({
  pipeline,
  step: saved,
  folderReaders,
  canDelete,
  onDone,
}: {
  pipeline: PipelineDetail
  step: PipelineFlowStep | null
  /** pipelines that load the shared folder: they are ingestion steps */
  folderReaders: string[]
  canDelete: boolean
  onDone: (key: string | null) => void
}) {
  const [step, setStep] = useState<PipelineFlowStep>(
    () =>
      saved ?? {
        kind: "pipeline",
        key: "",
        pipeline: "",
        parameters: {},
        after: otherSteps(pipeline).filter((k) => !pipeline.graph.edges.some((e) => e.source === k)),
      },
  )
  const all = usePipelines()
  const choices = useMemo(
    () =>
      all.data
        ?.filter((p) => p.valid && p.id !== pipeline.id && !p.sub_pipelines.includes(pipeline.id))
        .filter((p) => !folderReaders.includes(p.id) || p.id === saved?.pipeline)
        .map((p) => ({
          id: p.id,
          name: p.name,
          description: p.description ?? null,
          is_flow: false,
          parameters: p.parameter_specs,
        })),
    [all.data, folderReaders, pipeline.id, saved?.pipeline],
  )
  const chosen = choices?.find((p) => p.id === step.pipeline)
  const own = Object.keys(pipeline.parameter_specs)

  const refs: RefGroup[] = [
    ...(own.length
      ? [{ title: "Parameters", options: own.map((n) => ({ label: `params.${n}`, value: `\${params.${n}}` })) }]
      : []),
    ...(step.after ?? []).map((k) => ({ title: `Output of ${k}`, step: k, options: [] })),
    { title: "Run", options: [{ label: "run.id", value: "${run.id}" }] },
  ]
  const change = (next: PipelineFlowStep) => {
    const specs = choices?.find((p) => p.id === next.pipeline)?.parameters ?? {}
    // the run's tenant goes on to the pipeline it runs
    const passOn = next.pipeline !== step.pipeline && TENANT in specs && own.includes(TENANT)
    setStep(passOn ? { ...next, parameters: { [TENANT]: `\${params.${TENANT}}`, ...next.parameters } } : next)
  }
  const required = Object.entries(chosen?.parameters ?? {}).find(
    ([n, p]) => p.required && p.default == null && (step.parameters[n] ?? "") === "",
  )

  return (
    <StepPanel
      pipeline={pipeline}
      saved={saved}
      step={step}
      onChange={setStep}
      startBefore={() => []}
      title="Add pipeline step"
      description="Runs another pipeline of this workspace as a step."
      problem={!step.pipeline ? "Choose a pipeline" : required ? `Fill in ${required[0]}` : null}
      canDelete={canDelete}
      onDone={onDone}
    >
      {all.error && <ErrorAlert title="Could not load the pipelines" error={all.error} />}
      <PipelineFields step={step} onChange={change} pipelines={choices} refs={refs} />
      {!step.pipeline && folderReaders.length > 0 && (
        <p className="text-muted-foreground text-xs">
          Not listed: {folderReaders.join(", ")}. It loads the shared folder, so use Add ingestion step.
        </p>
      )}
    </StepPanel>
  )
}
