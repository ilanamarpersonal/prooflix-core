import { useState } from "react"
import { RefreshCw, TriangleAlert } from "lucide-react"

import { ErrorAlert } from "@prooflix/ui/app/error-alert"
import { Button } from "@prooflix/ui/components/ui/button"
import { Input } from "@prooflix/ui/components/ui/input"
import { Skeleton } from "@prooflix/ui/components/ui/skeleton"
import { useStorageFolders } from "@/lib/api"
import type { JobTable } from "@/lib/types"
import { cn, formatDateTime } from "@/lib/utils"

const selectClass =
  "border-input bg-background h-9 w-full rounded-md border px-2 text-sm shadow-xs outline-none focus-visible:ring-[3px] focus-visible:ring-ring/50"

export const FILE_FORMATS = [
  { value: "csv", label: "CSV (with a header row)" },
  { value: "json", label: "JSON (one record per line)" },
  { value: "parquet", label: "Parquet" },
  { value: "avro", label: "Avro" },
] as const

export const formatBytes = (n: number) =>
  n < 1024
    ? `${n} B`
    : n < 1 << 20
      ? `${(n / 1024).toFixed(1)} KB`
      : n < 1 << 30
        ? `${(n / (1 << 20)).toFixed(1)} MB`
        : `${(n / (1 << 30)).toFixed(1)} GB`

/** "landing/accounts/" -> "accounts"; the top of the bucket -> "files" */
const targetOf = (folder: string) =>
  (folder.split("/").filter(Boolean).pop() ?? "")
    .toLowerCase()
    .replace(/[^a-z0-9_]+/g, "_")
    .replace(/^_+|_+$/g, "") || "files"

/**
 * The folders of a storage connection's bucket, each with a checkbox: a ticked folder is a table, with its bronze
 * table and its files' format. Used by the Cloud storage screen's job editor and by a pipeline's Ingest tables step.
 */
export function StorageFolderPicker({
  connection,
  tables,
  onChange,
  invalidTarget,
  problemOf,
  usedElsewhere,
}: {
  connection: string | null
  /** the folders chosen, in order */
  tables: JobTable[]
  onChange: (tables: JobTable[]) => void
  /** marks a chosen folder's bronze table as taken */
  invalidTarget?: (table: JobTable) => boolean
  /** why a chosen folder can't be saved as it is, shown under it */
  problemOf?: (table: JobTable) => string | undefined
  /** who else reads this folder (another step): shown in place of its checkbox */
  usedElsewhere?: (folder: string) => string | undefined
}) {
  const [filter, setFilter] = useState("")
  const folders = useStorageFolders(connection)
  const picked = new Map(tables.map((t) => [t.source, t]))
  const shown = (folders.data ?? []).filter((f) => f.name.toLowerCase().includes(filter.toLowerCase()))
  const toggle = (folder: string, format: JobTable["format"]) =>
    onChange(
      picked.has(folder)
        ? tables.filter((t) => t.source !== folder)
        : [...tables, { source: folder, target: targetOf(folder), columns: [], watermark: null, format }],
    )
  const update = (folder: string, change: Partial<JobTable>) =>
    onChange(tables.map((t) => (t.source === folder ? { ...t, ...change } : t)))
  // chosen folders the list doesn't show: no files any more, or the bucket can't be listed now
  const unlisted = folders.isLoading ? [] : tables.filter((t) => !folders.data?.some((f) => f.name === t.source))

  if (!connection)
    return (
      <p className="text-muted-foreground rounded-md border border-dashed p-3 text-sm">
        Choose a connection to list the folders of its bucket.
      </p>
    )
  return (
    <div className="grid gap-2 text-sm">
      <div className="flex flex-wrap items-center gap-3">
        <span className="text-muted-foreground">{tables.length} selected</span>
        <Input
          className="h-8 w-48"
          placeholder="Filter folders"
          aria-label="Filter folders"
          value={filter}
          onChange={(e) => setFilter(e.target.value)}
        />
        <Button
          size="sm"
          variant="ghost"
          className="ml-auto"
          onClick={() => folders.refetch()}
          disabled={folders.isFetching}
        >
          <RefreshCw className={folders.isFetching ? "animate-spin" : undefined} /> Refresh
        </Button>
      </div>
      <p className="text-muted-foreground text-xs">
        Each folder that holds files can be a table: the files directly in it are read (not those in its sub-folders).
      </p>
      {folders.error && <ErrorAlert title={`Can't list the files of ${connection}`} error={folders.error} />}
      {folders.isLoading ? (
        <Skeleton className="h-24" />
      ) : (
        folders.data && (
          <div className="max-h-[28rem] overflow-y-auto rounded-md border">
            {folders.data.length === 0 && <p className="text-muted-foreground p-3">The bucket has no files.</p>}
            {folders.data.length > 0 && shown.length === 0 && (
              <p className="text-muted-foreground p-3">No folder matches the filter.</p>
            )}
            {shown.map((f) => {
              const chosen = picked.get(f.name)
              const elsewhere = chosen ? undefined : usedElsewhere?.(f.name)
              const problem = chosen && problemOf?.(chosen)
              const label = f.name || "the top folder"
              return (
                <div
                  key={f.name}
                  className={cn(
                    "flex flex-wrap items-center gap-x-3 gap-y-1.5 border-b px-3 py-1.5 last:border-b-0",
                    chosen && "bg-accent/30",
                  )}
                >
                  <label className={cn("flex min-w-56 items-center gap-2", elsewhere && "opacity-60")}>
                    <input
                      type="checkbox"
                      className="accent-primary size-4"
                      aria-label={`Read ${label}`}
                      checked={!!chosen}
                      disabled={!!elsewhere}
                      onChange={() => toggle(f.name, f.format)}
                    />
                    <span className="font-mono">{f.name ? `${f.name}/` : "(top of the bucket)"}</span>
                  </label>
                  <span className="text-muted-foreground text-xs">
                    {elsewhere
                      ? `read by ${elsewhere}`
                      : `${f.files.toLocaleString()} file${f.files === 1 ? "" : "s"} · ${formatBytes(f.bytes)}${
                          f.format ? ` · ${f.format}` : ""
                        }${f.modified ? ` · newest ${formatDateTime(f.modified)}` : ""}`}
                  </span>
                  {chosen && (
                    <div className="ml-auto flex flex-wrap items-center gap-2">
                      <span className="text-muted-foreground font-mono text-xs">→ bronze.</span>
                      <Input
                        aria-label={`Bronze table of ${label}`}
                        className="h-8 w-44 font-mono"
                        value={chosen.target}
                        aria-invalid={invalidTarget?.(chosen) || !!problem || undefined}
                        onChange={(e) => update(f.name, { target: e.target.value.toLowerCase() })}
                      />
                      <select
                        aria-label={`Format of the files in ${label}`}
                        className={cn(selectClass, "h-8 w-auto")}
                        value={chosen.format ?? ""}
                        aria-invalid={!chosen.format || undefined}
                        onChange={(e) => update(f.name, { format: e.target.value as JobTable["format"] })}
                      >
                        {!chosen.format && <option value="">Choose the format…</option>}
                        {FILE_FORMATS.map((o) => (
                          <option key={o.value} value={o.value}>
                            {o.label}
                          </option>
                        ))}
                      </select>
                    </div>
                  )}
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
        )
      )}
      {unlisted.map((t) => (
        <p key={t.source} className={cn("text-xs", folders.data ? "text-destructive" : "text-muted-foreground")}>
          <span className="font-mono">{t.source ? `${t.source}/` : "The top of the bucket"}</span>{" "}
          {folders.data ? "has no files any more." : `→ bronze.${t.target} (can't be checked now).`}{" "}
          <button type="button" className="underline" onClick={() => toggle(t.source, null)}>
            Remove it
          </button>
        </p>
      ))}
    </div>
  )
}
