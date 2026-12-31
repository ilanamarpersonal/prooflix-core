import { useState, type ReactNode } from "react"
import { Save, Trash2, X } from "lucide-react"

import { ErrorAlert } from "@prooflix/ui/app/error-alert"
import { Button } from "@prooflix/ui/components/ui/button"
import { Card, CardAction, CardContent, CardDescription, CardHeader, CardTitle } from "@prooflix/ui/components/ui/card"
import { Input } from "@prooflix/ui/components/ui/input"
import { suggestedKey } from "@/components/flow-editor"
import { IDENTIFIER, KindIcon } from "@/components/flow-fields"
import { usePipelineStep } from "@/lib/api"
import type { IngestFlowStep, PipelineDetail, PipelineFlowStep } from "@/lib/types"

const toggle = (list: string[], k: string) => (list.includes(k) ? list.filter((x) => x !== k) : [...list, k])

/** The keys of a pipeline's steps, without one. */
export const otherSteps = (pipeline: PipelineDetail, key?: string) =>
  pipeline.graph.nodes.map((n) => n.key).filter((k) => k !== key)

/**
 * A step of a pipeline, edited on its page: what the step does (``children``), its name and its place among the
 * others. ``saved`` null: a new one. Saving changes only that step's lines in the pipeline's YAML.
 */
export function StepPanel<S extends IngestFlowStep | PipelineFlowStep>({
  pipeline,
  saved,
  step,
  onChange,
  startBefore,
  title,
  description,
  summary,
  problem: missing,
  canDelete,
  onDone,
  children,
}: {
  pipeline: PipelineDetail
  saved: S | null
  step: S
  onChange: (step: S) => void
  /** a new step: the steps that wait for it, to start with */
  startBefore: () => string[]
  /** a new step's title */
  title: string
  description: ReactNode
  /** the description saved when none is written */
  summary?: string
  /** what the step still misses */
  problem: string | null
  /** only an admin removes a step */
  canDelete: boolean
  /** closed: the step to show, or null */
  onDone: (key: string | null) => void
  children: ReactNode
}) {
  const others = otherSteps(pipeline, saved?.key)
  const [before, setBefore] = useState<string[]>(() =>
    saved ? pipeline.graph.edges.filter((e) => e.source === saved.key).map((e) => e.target) : startBefore(),
  )
  const save = usePipelineStep(pipeline.id)
  const remove = usePipelineStep(pipeline.id)

  const base = suggestedKey(step)
  let suggested = base
  for (let n = 2; others.includes(suggested); n++) suggested = `${base}_${n}`
  const key = step.key || suggested
  const after = step.after ?? []
  const problem = !IDENTIFIER.test(key)
    ? "Step name: letters, digits and _"
    : others.includes(key)
      ? `The pipeline already has a step called ${key}`
      : missing

  const submit = () =>
    save.mutate(
      { key: saved?.key ?? null, step: { ...step, key, description: step.description || summary }, before },
      { onSuccess: () => onDone(key) },
    )
  const drop = () => {
    if (
      !confirm(
        `Remove the step ${saved!.key} from ${pipeline.name}? ${others.length ? "" : "The pipeline can't run until you add another step. "}Tables it wrote stay.`,
      )
    )
      return
    remove.mutate({ key: saved!.key, step: null, before: [] }, { onSuccess: () => onDone(null) })
  }

  return (
    <Card aria-label={saved ? `Edit ${saved.key}` : title}>
      <CardHeader>
        <CardTitle className="flex items-center gap-2">
          <KindIcon kind={step.kind} step={step} /> {saved ? `Edit ${saved.key}` : title}
        </CardTitle>
        <CardDescription>{description}</CardDescription>
        <CardAction>
          <Button variant="ghost" size="icon" aria-label="Close" onClick={() => onDone(saved?.key ?? null)}>
            <X />
          </Button>
        </CardAction>
      </CardHeader>
      <CardContent className="grid gap-4">
        {children}
        <div className="grid gap-3 border-t pt-4 sm:grid-cols-2">
          <label className="grid content-start gap-1 text-sm">
            <span className="font-medium">Step name</span>
            <Input
              value={step.key}
              suggestion={suggested}
              className="font-mono"
              aria-invalid={!!step.key && !IDENTIFIER.test(step.key)}
              onChange={(e) => onChange({ ...step, key: e.target.value })}
            />
          </label>
          <label className="grid content-start gap-1 text-sm">
            <span className="font-medium">Description</span>
            <Input
              value={step.description ?? ""}
              suggestion={summary}
              placeholder={summary ? undefined : "shown in the graph (optional)"}
              onChange={(e) => onChange({ ...step, description: e.target.value || null })}
            />
          </label>
        </div>
        {others.length > 0 && (
          <div className="grid gap-3 sm:grid-cols-2">
            <StepChoice
              title="Runs after"
              note="none ticked: starts with the run"
              steps={others}
              chosen={after}
              disabled={before}
              onToggle={(k) => onChange({ ...step, after: toggle(after, k) })}
            />
            <StepChoice
              title="Steps that wait for it"
              note="none ticked: nothing waits"
              steps={others}
              chosen={before}
              disabled={after}
              onToggle={(k) => setBefore(toggle(before, k))}
            />
          </div>
        )}
        {save.error && <ErrorAlert title="Could not save the step" error={save.error} />}
        {remove.error && <ErrorAlert title="Could not remove the step" error={remove.error} />}
        <div className="flex flex-wrap items-center gap-2">
          <Button onClick={submit} disabled={!!problem} loading={save.isPending}>
            <Save /> {saved ? "Save step" : "Add step"}
          </Button>
          <Button variant="outline" onClick={() => onDone(saved?.key ?? null)}>
            Cancel
          </Button>
          {problem && <span className="text-muted-foreground text-sm">{problem}</span>}
          {saved && canDelete && (
            <Button variant="outline" className="ml-auto" onClick={drop} loading={remove.isPending}>
              <Trash2 /> Remove step
            </Button>
          )}
        </div>
      </CardContent>
    </Card>
  )
}

/** Tick some of the pipeline's steps. */
function StepChoice({
  title,
  note,
  steps,
  chosen,
  disabled,
  onToggle,
}: {
  title: string
  note: string
  steps: string[]
  chosen: string[]
  /** ticked on the other side: a step can't run both before and after */
  disabled: string[]
  onToggle: (key: string) => void
}) {
  return (
    <fieldset className="grid content-start gap-1.5 text-sm">
      <legend className="mb-1.5 font-medium">{title}</legend>
      {steps.map((k) => (
        <label key={k} className="flex items-center gap-1.5 font-mono text-xs">
          <input
            type="checkbox"
            className="accent-primary"
            checked={chosen.includes(k)}
            disabled={disabled.includes(k)}
            onChange={() => onToggle(k)}
          />
          {k}
        </label>
      ))}
      <span className="text-muted-foreground text-xs">{note}</span>
    </fieldset>
  )
}
