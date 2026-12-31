import { useState } from "react"

import { ErrorAlert } from "@prooflix/ui/app/error-alert"
import { IngestFields } from "@/components/step-forms"
import { stepLook } from "@/components/step-fields"
import { otherSteps, StepPanel } from "@/components/step-panel"
import { useDbConnections, useDbKinds, usePipelineStepCatalog } from "@/lib/api"
import type { IngestFlowStep, PipelineDetail } from "@/lib/types"

const TARGET = /^[a-z_][a-z0-9_]*$/

/** What is missing before the step can be saved (the server checks the rest). */
function missing(step: IngestFlowStep): string | null {
  if (step.method === "folder") return step.pipeline ? null : "Choose the pipeline that reads the shared folder"
  if (!step.connection) return "Choose a connection"
  if (!step.tables.length)
    return step.method === "stream" ? "Add a topic" : step.method === "files" ? "Choose a folder" : "Add a table"
  const bad = step.tables.find((t) => !TARGET.test(t.target))
  return bad ? `Bronze table "${bad.target}": a-z, 0-9 and _` : null
}

/**
 * A pipeline's ingestion step: its method (the Ingestion tab's: database, CDC, Kafka, cloud storage, shared folder),
 * and what it reads. ``step`` null: a new one.
 */
export function IngestStepPanel({
  pipeline,
  step: saved,
  ingestKeys,
  canDelete,
  onDone,
}: {
  pipeline: PipelineDetail
  step: IngestFlowStep | null
  /** the pipeline's ingestion steps: a new one goes beside them */
  ingestKeys: string[]
  /** only an admin removes a step */
  canDelete: boolean
  /** closed: the step to show, or null */
  onDone: (key: string | null) => void
}) {
  const [step, setStep] = useState<IngestFlowStep>(
    () =>
      saved ?? { kind: "ingest", key: "", method: "query", connection: "", start_date: null, tables: [], after: [] },
  )
  // the steps that wait for the ingestion steps already there wait for this one too; else the first steps do
  const startBefore = () => {
    const { edges } = pipeline.graph
    const next = edges.filter((e) => ingestKeys.includes(e.source)).map((e) => e.target)
    const first = otherSteps(pipeline).filter((k) => !edges.some((e) => e.target === k))
    return [...new Set(ingestKeys.length ? next : first)].filter((k) => !ingestKeys.includes(k))
  }
  const catalog = usePipelineStepCatalog(pipeline.id)
  const connections = useDbConnections()
  const kinds = useDbKinds()
  const loadError = catalog.error ?? connections.error ?? kinds.error
  const where = !("tenant_id" in pipeline.parameter_specs)
    ? "."
    : step.method === "cdc"
      ? " of the default catalog, whatever tenant the run is for."
      : " of the run's tenant."

  // what the graph's card says, unless the user writes something else
  const summary =
    step.connection && step.tables.length
      ? `${step.tables.map((t) => t.target || t.source).join(", ")} from ${step.connection}`
      : undefined

  return (
    <StepPanel
      pipeline={pipeline}
      saved={saved}
      step={step}
      onChange={setStep}
      startBefore={startBefore}
      title="Add step: Ingest tables"
      description={`${stepLook(step).label}, into bronze${where}`}
      summary={summary}
      problem={missing(step)}
      canDelete={canDelete}
      onDone={onDone}
    >
      {loadError && <ErrorAlert title="Could not load the ingestion methods" error={loadError} />}
      <IngestFields
        step={step}
        onChange={(s) => s.kind === "ingest" && setStep(s)}
        connections={connections.data ?? []}
        kinds={kinds.data ?? []}
        clashes={[]}
        usedSources={new Set()}
        catalog={catalog.data}
      />
    </StepPanel>
  )
}
