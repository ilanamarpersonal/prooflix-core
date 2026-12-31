import { useMemo, useState } from "react"

import { ErrorAlert } from "@prooflix/ui/app/error-alert"
import { CodeFields, PipelineFields } from "@/components/step-forms"
import { SearchFields, stepLook, type RefGroup } from "@/components/step-fields"
import { otherSteps, StepPanel } from "@/components/step-panel"
import { usePipelines, usePipelineStepCatalog } from "@/lib/api"
import type { OtherFlowStep, PipelineDetail, StepCatalog } from "@/lib/types"

const TENANT = "tenant_id"

const ABOUT: Record<OtherFlowStep["kind"], string> = {
  pipeline: "Runs another pipeline of this workspace as a step.",
  code: "Calls a function of the workspace's src/.",
  search: "Brings the Object Model's fast-search indexes up to date.",
}

const EMPTY: { [K in OtherFlowStep["kind"]]: Extract<OtherFlowStep, { kind: K }> } = {
  pipeline: { kind: "pipeline", key: "", pipeline: "", parameters: {} },
  code: { kind: "code", key: "", entrypoint: "", arguments: {} },
  search: { kind: "search", key: "", types: [], full: false },
}

/** What a step still misses. */
function missing(step: OtherFlowStep, catalog: StepCatalog | undefined): string | null {
  if (step.kind === "search") return null
  if (step.kind === "pipeline") {
    if (!step.pipeline) return "Choose a pipeline"
    const specs = catalog?.pipelines.find((p) => p.id === step.pipeline)?.parameters ?? {}
    const empty = Object.entries(specs).find(
      ([n, p]) => p.required && p.default == null && (step.parameters[n] ?? "") === "",
    )
    return empty ? `Fill in ${empty[0]}` : null
  }
  if (!step.entrypoint) return "Choose a function"
  const fn = catalog?.functions.find((f) => f.entrypoint === step.entrypoint)
  if (catalog && !fn) return `${step.entrypoint} isn't in the workspace's src/`
  const empty = fn?.arguments.find((a) => a.required && step.arguments[a.name] === undefined)
  return empty ? `Fill in ${empty.name}` : null
}

/** A step that isn't an ingestion method, with its form (step-forms.tsx). ``step`` null: a new one, after the last. */
export function OtherStepPanel({
  pipeline,
  kind,
  step: saved,
  steps,
  folderReaders,
  canDelete,
  onDone,
}: {
  pipeline: PipelineDetail
  kind: OtherFlowStep["kind"]
  step: OtherFlowStep | null
  /** the pipeline's steps of these kinds, for what they return */
  steps: OtherFlowStep[]
  /** pipelines that load the shared folder: they are ingestion steps */
  folderReaders: string[]
  canDelete: boolean
  onDone: (key: string | null) => void
}) {
  const [step, setStep] = useState<OtherFlowStep>(
    () =>
      saved ?? {
        ...EMPTY[kind],
        after: otherSteps(pipeline).filter((k) => !pipeline.graph.edges.some((e) => e.source === k)),
      },
  )
  const { data: catalog, error } = usePipelineStepCatalog(pipeline.id)
  const all = usePipelines().data
  const was = saved?.kind === "pipeline" ? saved.pipeline : null
  const choices = useMemo(() => {
    const callers = new Set(all?.filter((p) => p.sub_pipelines.includes(pipeline.id)).map((p) => p.id))
    return catalog?.pipelines.filter((p) => !callers.has(p.id) && (!folderReaders.includes(p.id) || p.id === was))
  }, [catalog, all, folderReaders, pipeline.id, was])
  const own = Object.keys(pipeline.parameter_specs)

  const refs: RefGroup[] = [
    ...(own.length
      ? [{ title: "Parameters", options: own.map((n) => ({ label: `params.${n}`, value: `\${params.${n}}` })) }]
      : []),
    ...(step.after ?? []).map((k) => {
      const from = steps.find((s) => s.key === k)
      const outputs =
        from?.kind === "code" ? (catalog?.functions.find((f) => f.entrypoint === from.entrypoint)?.outputs ?? []) : []
      return {
        title: `Output of ${k}`,
        step: k,
        options: outputs.map((o) => ({ label: `${k}.${o}`, value: `\${tasks.${k}.output.${o}}` })),
      }
    }),
    { title: "Run", options: [{ label: "run.id", value: "${run.id}" }] },
  ]
  // the run's tenant goes on to the pipeline or the function that takes one
  const tenant = own.includes(TENANT) ? { [TENANT]: `\${params.${TENANT}}` } : {}

  return (
    <StepPanel
      pipeline={pipeline}
      saved={saved}
      step={step}
      onChange={setStep}
      startBefore={() => []}
      title={`Add step: ${stepLook(step).label}`}
      description={ABOUT[step.kind]}
      problem={missing(step, catalog)}
      canDelete={canDelete}
      onDone={onDone}
    >
      {error && <ErrorAlert title="Could not read what the steps can call" error={error} />}
      {step.kind === "pipeline" && (
        <PipelineFields
          step={step}
          onChange={(next) => {
            const takes = TENANT in (choices?.find((p) => p.id === next.pipeline)?.parameters ?? {})
            const passOn = next.pipeline !== step.pipeline && takes
            setStep(passOn ? { ...next, parameters: { ...tenant, ...next.parameters } } : next)
          }}
          pipelines={choices}
          refs={refs}
        />
      )}
      {step.kind === "code" && (
        <CodeFields
          step={step}
          onChange={(next) => {
            const fn = catalog?.functions.find((f) => f.entrypoint === next.entrypoint)
            const passOn = next.entrypoint !== step.entrypoint && fn?.arguments.some((a) => a.name === TENANT)
            setStep(passOn ? { ...next, arguments: { ...tenant, ...next.arguments } } : next)
          }}
          catalog={catalog}
          refs={refs}
        />
      )}
      {step.kind === "search" && <SearchFields step={step} onChange={setStep} catalog={catalog} />}
      {step.kind === "pipeline" && !step.pipeline && folderReaders.length > 0 && (
        <p className="text-muted-foreground text-xs">
          Not listed: {folderReaders.join(", ")}. It loads the shared folder, so use Ingest tables (Shared folder).
        </p>
      )}
    </StepPanel>
  )
}
