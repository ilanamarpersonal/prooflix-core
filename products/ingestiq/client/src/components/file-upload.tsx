import { useMemo, useRef, useState } from "react"
import { Link } from "react-router"
import { useQueryClient } from "@tanstack/react-query"
import { FileUp, Loader2, Play, RotateCcw, Trash2, Upload, X } from "lucide-react"

import { Step } from "@/components/ingestion-steps"
import { StatusBadge } from "@/components/status-badge"
import { ErrorAlert } from "@prooflix/ui/app/error-alert"
import { Badge } from "@prooflix/ui/components/ui/badge"
import { Button } from "@prooflix/ui/components/ui/button"
import { Input } from "@prooflix/ui/components/ui/input"
import { Label } from "@prooflix/ui/components/ui/label"
import { Skeleton } from "@prooflix/ui/components/ui/skeleton"
import { Table, TableBody, TableCell, TableHead, TableHeader, TableRow } from "@prooflix/ui/components/ui/table"
import { api, useRuns, useUploads } from "@/lib/api"
import type { Run, UploadedTable } from "@/lib/types"
import { cn, formatDateTime } from "@/lib/utils"

const EXTENSIONS: Record<string, string> = {
  csv: "csv",
  tsv: "csv",
  json: "json",
  jsonl: "json",
  ndjson: "json",
  parquet: "parquet",
  avro: "avro",
}
const ACCEPT = Object.keys(EXTENSIONS)
  .map((e) => `.${e}`)
  .join(",")
const MAX_BYTES = 1 << 30 // the server's limit per file
const TABLE_PATTERN = /^[a-z_][a-z0-9_]*$/

/** The format a file's name says (.gz and other compression extensions skipped), as the server reads it. */
export function formatOf(name: string): string | null {
  const parts = name.toLowerCase().split(".").slice(1)
  const kept = parts.filter((p) => !["gz", "snappy", "zst", "bz2"].includes(p))
  return EXTENSIONS[kept[kept.length - 1] ?? ""] ?? null
}

/** A bronze table name from a file name: sales_2024.csv → sales_2024. */
export function tableFromName(name: string): string {
  const base = name
    .split(".")[0]
    .toLowerCase()
    .replace(/[^a-z0-9_]+/g, "_")
    .replace(/^_+|_+$/g, "")
  return (/^[a-z_]/.test(base) ? base : `t_${base}`).slice(0, 64) || "uploaded"
}

function formatSize(bytes: number) {
  if (bytes < 1024) return `${bytes} B`
  const units = ["KB", "MB", "GB"]
  let v = bytes / 1024
  let i = 0
  while (v >= 1024 && i < units.length - 1) {
    v /= 1024
    i += 1
  }
  return `${v.toFixed(v < 10 ? 1 : 0)} ${units[i]}`
}

/** The newest run of each pipeline (runs come newest first). */
function latestRuns(runs: Run[] | undefined): Map<string, Run> {
  const out = new Map<string, Run>()
  for (const r of runs ?? []) if (!out.has(r.pipeline)) out.set(r.pipeline, r)
  return out
}

/**
 * File upload: files chosen in the browser, kept in the workspace's data lake (data/_uploads/<table>/) and loaded
 * into bronze.<table> by the table's job, in three steps: choose the files, name the table, load.
 */
export function FileUploadIngestion() {
  const qc = useQueryClient()
  const uploads = useUploads()
  const runs = useRuns({ rootOnly: true, limit: 200 })
  const latest = useMemo(() => latestRuns(runs.data), [runs.data])
  const input = useRef<HTMLInputElement>(null)
  const [files, setFiles] = useState<File[]>([])
  const [table, setTable] = useState("")
  const [replace, setReplace] = useState(false)
  const [dragging, setDragging] = useState(false)
  const [progress, setProgress] = useState<string | null>(null)
  const [error, setError] = useState<unknown>(null)
  const [started, setStarted] = useState<Run | null>(null)

  const existing = uploads.data?.find((t) => t.table === table)
  const formats = [...new Set(files.map((f) => formatOf(f.name)))]
  const problems = [
    ...files.filter((f) => !formatOf(f.name)).map((f) => `${f.name}: not a csv, json, parquet or avro file`),
    ...files.filter((f) => f.size > MAX_BYTES).map((f) => `${f.name} is over 1 GB: use a shared folder for it`),
    ...files.filter((f) => f.size === 0).map((f) => `${f.name} is empty`),
    ...(formats.length > 1 ? ["The files have different formats: upload each format to its own table"] : []),
    ...(existing?.format && formats.length === 1 && formats[0] && formats[0] !== existing.format
      ? [`${table} is loaded from ${existing.format} files: upload ${existing.format} files to it`]
      : []),
  ]
  const tableOk = TABLE_PATTERN.test(table)
  const replacing = files.filter((f) => existing?.files.some((e) => e.name === f.name)).map((f) => f.name)

  const add = (list: FileList | null) => {
    if (!list?.length) return
    const next = [...files, ...[...list].filter((f) => !files.some((g) => g.name === f.name))]
    setFiles(next)
    setStarted(null)
    setError(null)
    if (!table && next.length) setTable(tableFromName(next[0].name))
  }

  const upload = async () => {
    setError(null)
    setStarted(null)
    try {
      for (const [i, f] of files.entries()) {
        setProgress(`Uploading ${f.name} (${i + 1} of ${files.length})`)
        await api.uploadFile(table, f, true)
      }
      setProgress("Starting the load")
      // a file uploaded again under its name: its old rows are in bronze, so the table is read again whole
      const run = await api.loadUploads(table, replace || replacing.length > 0)
      setStarted(run)
      setFiles([])
      qc.invalidateQueries({ queryKey: ["ingestion"] })
      qc.invalidateQueries({ queryKey: ["runs"] })
    } catch (e) {
      setError(e)
    } finally {
      setProgress(null)
      qc.invalidateQueries({ queryKey: ["ingestion", "uploads"] })
    }
  }

  const startedRun = started ? (runs.data?.find((r) => r.id === started.id) ?? started) : null

  return (
    <div className="grid">
      <Step
        n={1}
        title="Choose the files"
        description="CSV, TSV, JSON (one record per line), Parquet or Avro files from your computer, up to 1 GB each. Files of one table share a format."
        done={files.length > 0 || !!uploads.data?.length}
      >
        <div
          role="button"
          tabIndex={0}
          aria-label="Choose files to upload"
          onClick={() => input.current?.click()}
          onKeyDown={(e) => (e.key === "Enter" || e.key === " ") && input.current?.click()}
          onDragOver={(e) => {
            e.preventDefault()
            setDragging(true)
          }}
          onDragLeave={() => setDragging(false)}
          onDrop={(e) => {
            e.preventDefault()
            setDragging(false)
            add(e.dataTransfer.files)
          }}
          className={cn(
            "hover:border-primary/60 hover:bg-primary/5 flex cursor-pointer flex-col items-center gap-2 rounded-md border",
            "border-dashed p-6 text-center text-sm transition-colors outline-none focus-visible:ring-[3px]",
            "focus-visible:ring-ring/50",
            dragging && "border-primary bg-primary/10",
          )}
        >
          <FileUp className="text-primary size-6" />
          <span className="font-medium">Drop files here, or click to choose them</span>
          <span className="text-muted-foreground text-xs">.csv .tsv .json .jsonl .parquet .avro</span>
          <input
            ref={input}
            type="file"
            multiple
            accept={ACCEPT}
            className="hidden"
            onChange={(e) => {
              add(e.target.files)
              e.target.value = ""
            }}
          />
        </div>
        {files.length > 0 && (
          <ul className="divide-y rounded-md border text-sm">
            {files.map((f) => (
              <li key={f.name} className="flex items-center gap-2 px-3 py-1.5">
                <span className="min-w-0 flex-1 truncate font-mono text-xs">{f.name}</span>
                {formatOf(f.name) && <Badge variant="outline">{formatOf(f.name)}</Badge>}
                <span className="text-muted-foreground w-16 text-right text-xs">{formatSize(f.size)}</span>
                <Button
                  size="icon"
                  variant="ghost"
                  className="size-7"
                  aria-label={`Remove ${f.name}`}
                  onClick={() => setFiles(files.filter((g) => g !== f))}
                  disabled={!!progress}
                >
                  <X />
                </Button>
              </li>
            ))}
          </ul>
        )}
      </Step>

      <Step
        n={2}
        title="Name the bronze table and load"
        description={
          <>
            The files load into <code className="font-mono text-xs">&lt;tenant&gt;.bronze.{table || "table"}</code>, one
            row per record, with the file each row came from. Uploading to an existing table adds its files.
          </>
        }
        done={!!started}
        last={!uploads.data?.length}
      >
        <div className="grid gap-3 sm:grid-cols-[minmax(0,20rem)_minmax(0,1fr)] sm:items-end">
          <div className="grid gap-1.5">
            <Label htmlFor="upload-table">Bronze table</Label>
            <Input
              id="upload-table"
              value={table}
              onChange={(e) => setTable(e.target.value.toLowerCase())}
              placeholder="sales"
              aria-invalid={!!table && !tableOk}
              list="upload-tables"
              className="font-mono"
            />
            <datalist id="upload-tables">
              {uploads.data?.map((t) => (
                <option key={t.table} value={t.table} />
              ))}
            </datalist>
          </div>
          <fieldset className="flex flex-wrap items-center gap-4 text-sm" aria-label="How to load">
            <label className="flex items-center gap-2">
              <input type="radio" name="upload-mode" checked={!replace} onChange={() => setReplace(false)} />
              Add the new files
            </label>
            <label className="flex items-center gap-2">
              <input type="radio" name="upload-mode" checked={replace} onChange={() => setReplace(true)} />
              Replace the table (read every file again)
            </label>
          </fieldset>
        </div>
        {table && !tableOk && (
          <p className="text-destructive text-sm">
            A table name is lowercase letters, digits and _, starting with a letter or _.
          </p>
        )}
        {existing && tableOk && (
          <p className="text-muted-foreground text-sm">
            {table} already has {existing.files.length} file{existing.files.length === 1 ? "" : "s"}.
            {replacing.length > 0 &&
              ` ${replacing.join(", ")} will replace the file${replacing.length === 1 ? "" : "s"} of that name, so the table is read again whole.`}
          </p>
        )}
        {problems.map((p) => (
          <p key={p} className="text-destructive text-sm">
            {p}
          </p>
        ))}
        <div className="flex flex-wrap items-center gap-3">
          <Button onClick={upload} disabled={!files.length || !tableOk || problems.length > 0 || !!progress}>
            {progress ? <Loader2 className="animate-spin" /> : <Upload />}
            Upload {files.length ? `${files.length} file${files.length === 1 ? "" : "s"}` : "files"} and load
          </Button>
          {progress && <span className="text-muted-foreground text-sm">{progress}…</span>}
          {startedRun && (
            <span className="flex items-center gap-2 text-sm">
              <StatusBadge status={startedRun.status} />
              <Link to={`/runs/${startedRun.id}`} className="hover:underline">
                Loading bronze.{startedRun.pipeline.replace(/^upload_/, "")}: see the run
              </Link>
            </span>
          )}
        </div>
        {!!error && <ErrorAlert title="The upload failed" error={error} />}
      </Step>

      {!!uploads.data?.length && (
        <Step n={3} title="Uploaded tables" description="Load new files, read a table again, or delete its files." last>
          <UploadedTables tables={uploads.data} latest={latest} />
        </Step>
      )}
      {uploads.isLoading && <Skeleton className="ml-11 h-16" />}
      {!!uploads.error && <ErrorAlert title="Could not list the uploaded files" error={uploads.error} />}
    </div>
  )
}

function UploadedTables({ tables, latest }: { tables: UploadedTable[]; latest: Map<string, Run> }) {
  const qc = useQueryClient()
  const [busy, setBusy] = useState<string | null>(null)
  const [error, setError] = useState<unknown>(null)

  const act = async (key: string, fn: () => Promise<unknown>) => {
    setBusy(key)
    setError(null)
    try {
      await fn()
    } catch (e) {
      setError(e)
    } finally {
      setBusy(null)
      qc.invalidateQueries({ queryKey: ["ingestion"] })
      qc.invalidateQueries({ queryKey: ["runs"] })
    }
  }

  return (
    <div className="grid gap-3">
      <div className="overflow-hidden rounded-md border">
        <Table>
          <TableHeader>
            <TableRow>
              <TableHead>Bronze table</TableHead>
              <TableHead>Files</TableHead>
              <TableHead>Size</TableHead>
              <TableHead>Last upload</TableHead>
              <TableHead>Last load</TableHead>
              <TableHead className="text-right">Actions</TableHead>
            </TableRow>
          </TableHeader>
          <TableBody>
            {tables.map((t) => {
              const run = t.job ? latest.get(t.job) : undefined
              const running = run?.status === "RUNNING" || run?.status === "PENDING"
              const last = t.files.reduce((m, f) => (f.modified > m ? f.modified : m), "")
              return (
                <TableRow key={t.table}>
                  <TableCell>
                    <span className="font-mono text-sm">{t.table}</span>{" "}
                    {t.format && <Badge variant="outline">{t.format}</Badge>}
                  </TableCell>
                  <TableCell title={t.files.map((f) => f.name).join("\n")}>{t.files.length}</TableCell>
                  <TableCell>{formatSize(t.files.reduce((n, f) => n + f.bytes, 0))}</TableCell>
                  <TableCell className="text-muted-foreground text-sm">{last ? formatDateTime(last) : "—"}</TableCell>
                  <TableCell>
                    {run ? (
                      <Link to={`/runs/${run.id}`} className="hover:underline">
                        <StatusBadge status={run.status} />
                      </Link>
                    ) : (
                      <span className="text-muted-foreground text-sm">not loaded</span>
                    )}
                  </TableCell>
                  <TableCell className="text-right whitespace-nowrap">
                    <Button
                      size="sm"
                      variant="ghost"
                      disabled={!!busy || running || !t.files.length}
                      onClick={() => act(`load:${t.table}`, () => api.loadUploads(t.table, false))}
                      title="Load the files not in bronze yet"
                    >
                      {busy === `load:${t.table}` ? <Loader2 className="animate-spin" /> : <Play />} Load
                    </Button>
                    <Button
                      size="sm"
                      variant="ghost"
                      disabled={!!busy || running || !t.files.length}
                      onClick={() =>
                        window.confirm(`Read every file of ${t.table} again and replace bronze.${t.table}?`) &&
                        act(`replace:${t.table}`, () => api.loadUploads(t.table, true))
                      }
                      title="Read every file again and replace the table"
                    >
                      <RotateCcw /> Replace
                    </Button>
                    <Button
                      size="sm"
                      variant="ghost"
                      className="text-destructive"
                      disabled={!!busy || running}
                      onClick={() =>
                        window.confirm(
                          `Delete the ${t.files.length} uploaded file${t.files.length === 1 ? "" : "s"} of ${t.table} ` +
                            `and its load job? bronze.${t.table} itself stays (drop it in the Catalog).`,
                        ) && act(`delete:${t.table}`, () => api.deleteUpload(t.table))
                      }
                      aria-label={`Delete the uploaded files of ${t.table}`}
                    >
                      <Trash2 />
                    </Button>
                  </TableCell>
                </TableRow>
              )
            })}
          </TableBody>
        </Table>
      </div>
      {!!error && <ErrorAlert title="That didn't work" error={error} />}
    </div>
  )
}
