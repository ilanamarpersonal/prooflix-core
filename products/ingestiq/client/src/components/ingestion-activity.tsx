import { useMemo } from "react"

import { readsFolder } from "@/components/folder-ingestion"
import { INGESTION_METHODS, type IngestionMethod } from "@/components/ingestion-steps"
import { activeRunsByPipeline } from "@/components/running-badge"
import { api, useIngestionJobs, usePipelines, useRuns } from "@/lib/api"
import type { JobMethod, Run } from "@/lib/types"

export const METHOD_OF_JOB: Record<JobMethod, IngestionMethod> = {
  query: "database",
  cdc: "cdc",
  stream: "kafka",
  files: "cloud",
  upload: "upload",
}
export const METHOD_TITLE: Record<IngestionMethod, string> = {
  database: "Direct from a database",
  folder: "Shared folder",
  cloud: "Cloud storage",
  cdc: "Database CDC",
  kafka: "Kafka stream",
  upload: "File upload",
}

/** Per method: the pipelines that ingest with it (that can start now) and their runs that are going. */
export type MethodActivity = { startable: { id: string; start: () => Promise<Run> }[]; active: Run[] }

export function useMethodActivity(): Record<IngestionMethod, MethodActivity> {
  const jobs = useIngestionJobs()
  const pipelines = usePipelines()
  const runs = useRuns({ rootOnly: true, limit: 200 })
  return useMemo(() => {
    const going = activeRunsByPipeline(runs.data)
    const out = Object.fromEntries(
      INGESTION_METHODS.map((m) => [m, { startable: [], active: [] } as MethodActivity]),
    ) as Record<IngestionMethod, MethodActivity>
    const add = (m: IngestionMethod, id: string, ok: boolean, start: () => Promise<Run>) => {
      const active = going.get(id)
      if (active) out[m].active.push(...active)
      else if (ok) out[m].startable.push({ id, start })
    }
    for (const j of jobs.data?.jobs ?? [])
      add(METHOD_OF_JOB[j.method ?? "query"], j.id, !j.errors.length, () => api.runJobForDates(j.id, null, null))
    for (const p of (pipelines.data ?? []).filter(readsFolder)) add("folder", p.id, true, () => api.startRun(p.id, {}))
    return out
  }, [jobs.data, pipelines.data, runs.data])
}

/** IngestIQ's tabs with work running now: Ingestion while any ingestion runs (the side menu's live dot). */
export function useIngestiqBusy(): Partial<Record<string, number>> {
  const activity = useMethodActivity()
  const running = INGESTION_METHODS.reduce((n, m) => n + activity[m].active.length, 0)
  return useMemo(() => (running ? { ingestion: running } : {}), [running])
}
