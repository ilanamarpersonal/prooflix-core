import { useEffect, useRef, useState } from "react"
import { Link } from "react-router"
import { AlarmClock, FileStack, FolderOpen, RefreshCw } from "lucide-react"

import { LinkedFolderSection } from "@/components/linked-folder-section"
import { RunButton } from "@/components/run-button"
import { Step } from "@/components/ingestion-steps"
import { ErrorAlert } from "@prooflix/ui/app/error-alert"
import { Badge } from "@prooflix/ui/components/ui/badge"
import { Button } from "@prooflix/ui/components/ui/button"
import { Skeleton } from "@prooflix/ui/components/ui/skeleton"
import { Table, TableBody, TableCell, TableHead, TableHeader, TableRow } from "@prooflix/ui/components/ui/table"
import { useLinkedFolder, usePipelines, useWorkspaceTree } from "@/lib/api"
import { describeCron } from "@/lib/schedule"
import type { PipelineSummary, WorkspaceNode } from "@/lib/types"

interface FolderTable {
  name: string
  files: number
  bytes: number
  formats: string[]
}

/** The tables a source folder holds: each sub-folder with files is one (source/accounts/*.avro → accounts). */
function tablesOf(source: WorkspaceNode | undefined): FolderTable[] {
  const walk = (n: WorkspaceNode, acc: { files: number; bytes: number; formats: Set<string> }) => {
    for (const c of n.children ?? []) {
      if (c.type === "dir") walk(c, acc)
      else {
        acc.files += 1
        acc.bytes += c.size ?? 0
        const ext = c.name.includes(".") ? c.name.split(".").pop()!.toLowerCase() : ""
        if (ext) acc.formats.add(ext)
      }
    }
    return acc
  }
  return (source?.children ?? [])
    .filter((c) => c.type === "dir")
    .map((c) => {
      const acc = walk(c, { files: 0, bytes: 0, formats: new Set() })
      return { name: c.name, files: acc.files, bytes: acc.bytes, formats: [...acc.formats].sort() }
    })
    .filter((t) => t.files > 0)
    .sort((a, b) => a.name.localeCompare(b.name))
}

function formatSize(bytes: number) {
  if (bytes < 1024) return `${bytes} B`
  const units = ["KB", "MB", "GB", "TB"]
  let v = bytes / 1024
  let i = 0
  while (v >= 1024 && i < units.length - 1) {
    v /= 1024
    i += 1
  }
  return `${v.toFixed(v < 10 ? 1 : 0)} ${units[i]}`
}

/** A pipeline reads the shared folder when it declares a source_dir parameter (Bronze does). */
export const readsFolder = (p: PipelineSummary) => "source_dir" in p.parameters

/** It can read only some of the sub-folders when it also declares a tables parameter (Bronze does). */
const picksTables = (p: PipelineSummary) => "tables" in p.parameter_specs

const PICKED_KEY = "prooflix.folder-ingestion.tables"

/** The sub-folders chosen to ingest, kept in the browser: null is all of them (new ones included). */
function usePickedTables() {
  const [picked, setPicked] = useState<string[] | null>(() => {
    try {
      const v = JSON.parse(localStorage.getItem(PICKED_KEY) ?? "null")
      return Array.isArray(v) ? v.map(String) : null
    } catch {
      return null
    }
  })
  useEffect(() => {
    try {
      if (picked === null) localStorage.removeItem(PICKED_KEY)
      else localStorage.setItem(PICKED_KEY, JSON.stringify(picked))
    } catch {
      /* storage unavailable */
    }
  }, [picked])
  return [picked, setPicked] as const
}

/** A checkbox that can show "some" (indeterminate), which only the DOM property sets. */
function Check({
  checked,
  some,
  label,
  onChange,
}: {
  checked: boolean
  some?: boolean
  label: string
  onChange: () => void
}) {
  const ref = useRef<HTMLInputElement>(null)
  useEffect(() => {
    if (ref.current) ref.current.indeterminate = !!some && !checked
  }, [some, checked])
  return (
    <input
      ref={ref}
      type="checkbox"
      className="accent-primary size-4 align-middle"
      aria-label={label}
      checked={checked}
      onChange={onChange}
    />
  )
}

/**
 * Ingestion from a shared folder, in three steps: choose the folder (source/ links to it), check the tables
 * found in it, and run or schedule the pipeline that reads it.
 */
export function FolderIngestion() {
  const folder = useLinkedFolder("source-data")
  const tree = useWorkspaceTree()
  const pipelines = usePipelines()
  const source = tree.data?.children?.find((c) => c.name === (folder.data?.link ?? "source"))
  const tables = tablesOf(source)
  const readers = (pipelines.data ?? []).filter(readsFolder)
  const chosen = !!folder.data && (folder.data.origin !== "default" || tables.length > 0)
  const [picked, setPicked] = usePickedTables()
  const names = tables.map((t) => t.name)
  const selected = picked === null ? names : names.filter((n) => picked.includes(n))
  const all = picked === null || (names.length > 0 && selected.length === names.length)
  const toggle = (name: string) => {
    const next = selected.includes(name) ? selected.filter((n) => n !== name) : [...selected, name]
    setPicked(next.length === names.length ? null : next)
  }

  return (
    <div className="grid">
      <Step
        n={1}
        title="Choose the shared folder"
        description="The folder where the files arrive: a mounted share, a big disk or a synced bucket. Prooflix only reads it."
        done={chosen}
      >
        <LinkedFolderSection kind="source-data" />
      </Step>

      <Step
        n={2}
        title="Choose the tables to ingest"
        description={
          <>
            Each sub-folder is a table: <code className="font-mono text-xs">accounts/*.avro</code> becomes{" "}
            <code className="font-mono text-xs">&lt;tenant&gt;.bronze.accounts</code>. Tick the ones to ingest, or All.
            Add new data as new files.
          </>
        }
        done={selected.length > 0}
      >
        <div className="overflow-hidden rounded-md border">
          <div className="flex items-center gap-2 border-b px-3 py-2">
            <FolderOpen className="text-primary size-4" />
            <code className="min-w-0 flex-1 truncate font-mono text-xs">{folder.data?.path ?? "source/"}</code>
            <Button
              size="sm"
              variant="ghost"
              onClick={() => tree.refetch()}
              disabled={tree.isFetching}
              title="Look in the folder again"
            >
              <RefreshCw className={tree.isFetching ? "animate-spin" : undefined} /> Refresh
            </Button>
          </div>
          {tree.error ? (
            <div className="p-3">
              <ErrorAlert title="Could not read the folder" error={tree.error} />
            </div>
          ) : tree.isLoading ? (
            <Skeleton className="m-3 h-16" />
          ) : !tables.length ? (
            <p className="text-muted-foreground flex items-center gap-2 p-3 text-sm">
              <FileStack className="size-4" />
              No tables yet: the folder has no sub-folder with files. Put each table's files in its own sub-folder.
            </p>
          ) : (
            <Table>
              <TableHeader>
                <TableRow>
                  <TableHead className="w-10">
                    <Check
                      checked={all}
                      some={selected.length > 0}
                      label="Ingest all the tables"
                      onChange={() => setPicked(all ? [] : null)}
                    />
                  </TableHead>
                  <TableHead>Table</TableHead>
                  <TableHead>Files</TableHead>
                  <TableHead>Size</TableHead>
                  <TableHead>Format</TableHead>
                </TableRow>
              </TableHeader>
              <TableBody>
                {tables.map((t) => (
                  <TableRow
                    key={t.name}
                    data-state={selected.includes(t.name) ? "selected" : undefined}
                    className="cursor-pointer"
                    onClick={(e) => {
                      if ((e.target as HTMLElement).tagName !== "INPUT") toggle(t.name)
                    }}
                  >
                    <TableCell>
                      <Check
                        checked={selected.includes(t.name)}
                        label={`Ingest ${t.name}`}
                        onChange={() => toggle(t.name)}
                      />
                    </TableCell>
                    <TableCell className="font-mono text-sm">{t.name}</TableCell>
                    <TableCell className="tabular-nums">{t.files.toLocaleString()}</TableCell>
                    <TableCell className="tabular-nums">{formatSize(t.bytes)}</TableCell>
                    <TableCell>
                      <div className="flex flex-wrap gap-1">
                        {t.formats.map((f) => (
                          <Badge key={f} variant="outline" className="font-mono">
                            {f}
                          </Badge>
                        ))}
                      </div>
                    </TableCell>
                  </TableRow>
                ))}
              </TableBody>
            </Table>
          )}
          {tables.length > 0 && (
            <p className="text-muted-foreground border-t px-3 py-2 text-xs">
              {all
                ? `All ${names.length} tables are ingested, and any sub-folder added later.`
                : selected.length
                  ? `${selected.length} of ${names.length} tables are ingested: ${selected.join(", ")}.`
                  : "No table is chosen: tick at least one to ingest."}
            </p>
          )}
        </div>
      </Step>

      <Step
        n={3}
        title="Run or schedule the pipeline"
        description="Run reads the tables chosen above, only the files it hasn't read yet (its checkpoint remembers them), and appends their rows to bronze. A schedule reads all the tables."
        last
      >
        {pipelines.error ? (
          <ErrorAlert title="Could not list the pipelines" error={pipelines.error} />
        ) : pipelines.isLoading ? (
          <Skeleton className="h-16" />
        ) : !readers.length ? (
          <p className="text-muted-foreground text-sm">
            No pipeline of this workspace reads the shared folder (one with a{" "}
            <code className="font-mono text-xs">source_dir</code> parameter, like Bronze).{" "}
            <Link to="/pipelines/new" className="underline">
              Create one
            </Link>
            .
          </p>
        ) : (
          <div className="grid gap-2">
            {readers.map((p) => (
              <div key={p.id} className="flex flex-wrap items-center gap-3 rounded-md border p-3">
                <div className="grid min-w-0 flex-1 gap-0.5">
                  <Link to={`/pipelines/${p.id}`} className="font-medium hover:underline">
                    {p.name}
                  </Link>
                  <span className="text-muted-foreground truncate text-xs">
                    reads {!picksTables(p) || all ? "every table of " : `${selected.join(", ")} of `}
                    <code className="font-mono">{String(p.parameters.source_dir)}/</code>
                    {p.parameters.file_format ? (
                      <>
                        {" "}
                        as <code className="font-mono">{String(p.parameters.file_format)}</code>
                      </>
                    ) : null}
                  </span>
                </div>
                <span className="text-muted-foreground flex items-center gap-1.5 text-sm">
                  <AlarmClock className="size-4" />
                  {p.schedule?.enabled ? describeCron(p.schedule.cron) : "Runs when started"}
                </span>
                <Button size="sm" variant="outline" asChild>
                  <Link to={`/pipelines/${p.id}`}>Schedule…</Link>
                </Button>
                {picksTables(p) && !selected.length ? (
                  <span className="text-muted-foreground text-sm">Choose a table to run</span>
                ) : (
                  <RunButton pipeline={p} size="sm" parameters={picksTables(p) && !all ? { tables: selected } : {}} />
                )}
              </div>
            ))}
          </div>
        )}
      </Step>
    </div>
  )
}
