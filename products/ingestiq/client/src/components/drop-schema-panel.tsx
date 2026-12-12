import { useState } from "react"
import { EyeOff, Loader2, Trash2, X } from "lucide-react"

import { ErrorAlert } from "@prooflix/ui/app/error-alert"
import { Alert, AlertDescription, AlertTitle } from "@prooflix/ui/components/ui/alert"
import { Button } from "@prooflix/ui/components/ui/button"
import { Card, CardContent } from "@prooflix/ui/components/ui/card"
import { Input } from "@prooflix/ui/components/ui/input"
import { Label } from "@prooflix/ui/components/ui/label"
import { useAuthStatus, useDropCatalog, useDropSchema } from "@/lib/api"
import type { CatalogSchema, DropSchemaMode } from "@/lib/types"
import { cn } from "@/lib/utils"

/** What a drop removed, for the notice on the Catalog page. */
export interface Dropped {
  kind: "schema" | "catalog"
  name: string
  mode: DropSchemaMode
  /** the schemas hidden or deleted (one for a schema) */
  schemas: string[]
  /** with mode "delete": the tables whose files were deleted */
  deletedTables: string[]
}

const plural = (n: number, word: string) => `${n.toLocaleString()} ${word}${n === 1 ? "" : "s"}`

/**
 * Drop a schema, or every schema of a catalog (a tenant): hide it from the GUI (its data stays in the data lake),
 * or delete its tables' files permanently.
 */
export function DropSchemaPanel({
  kind,
  name,
  schemas,
  onClose,
  onDropped,
}: {
  kind: "schema" | "catalog"
  /** the schema ("tenant1.bronze") or the catalog ("tenant1") */
  name: string
  /** the schema, or the catalog's schemas */
  schemas: CatalogSchema[]
  onClose: () => void
  onDropped: (result: Dropped) => void
}) {
  const auth = useAuthStatus().data
  // with users on, only an admin may delete data (the server checks it too)
  const canDelete = !auth?.enabled || auth.user?.role === "admin"
  const [mode, setMode] = useState<DropSchemaMode>("hide")
  const [confirm, setConfirm] = useState("")
  const dropSchema = useDropSchema()
  const dropCatalog = useDropCatalog()
  const drop = kind === "schema" ? dropSchema : dropCatalog
  const tables = schemas.flatMap((s) => s.tables.map((t) => (kind === "schema" ? t.name : `${s.name}.${t.name}`)))
  const rows = schemas.reduce((n, s) => n + s.tables.reduce((m, t) => m + t.row_count, 0), 0)
  const ready = mode === "hide" || confirm.trim() === name
  const what = kind === "schema" ? "it" : "its schemas"

  const options = [
    {
      mode: "hide" as const,
      icon: EyeOff,
      title: "Hide from the GUI",
      hint: `The Catalog and the SQL Editor stop listing ${what}. The data stays in the data lake and you can restore ${what}.`,
      disabled: false,
    },
    {
      mode: "delete" as const,
      icon: Trash2,
      title: "Delete permanently from the data lake",
      hint: canDelete
        ? `Deletes the files of ${plural(tables.length, "table")}. This can't be undone.`
        : `Only an admin can delete a ${kind}'s data.`,
      disabled: !canDelete,
    },
  ]

  const submit = () => {
    const done = (r: Omit<Dropped, "kind" | "name">) => onDropped({ kind, name, ...r })
    if (kind === "schema")
      dropSchema.mutate(
        { schema: name, mode },
        { onSuccess: (r) => done({ mode: r.mode, schemas: [r.schema], deletedTables: r.deleted_tables }) },
      )
    else
      dropCatalog.mutate(
        { catalog: name, mode },
        { onSuccess: (r) => done({ mode: r.mode, schemas: r.schemas, deletedTables: r.deleted_tables }) },
      )
  }

  return (
    <Card className="border-destructive/40 m-4 min-w-0 gap-0 py-4">
      <CardContent className="grid min-w-0 gap-4 px-4 [overflow-wrap:anywhere]">
        <div className="flex items-start justify-between gap-2">
          <div>
            <h2 className="font-medium">
              Drop {kind === "schema" ? "schema" : "catalog"} <span className="font-mono">{name}</span>
            </h2>
            <p className="text-muted-foreground text-sm">
              {kind === "catalog" && `${plural(schemas.length, "schema")} · `}
              {plural(tables.length, "table")} · {plural(rows, "row")}
            </p>
          </div>
          <Button variant="ghost" size="icon" className="size-8 shrink-0" onClick={onClose} aria-label="Close drop">
            <X />
          </Button>
        </div>

        <div role="radiogroup" aria-label={`How to drop the ${kind}`} className="grid gap-2">
          {options.map((o) => (
            <label
              key={o.mode}
              className={cn(
                "flex cursor-pointer items-start gap-3 rounded-md border p-3",
                mode === o.mode && (o.mode === "delete" ? "border-destructive bg-destructive/5" : "border-primary"),
                o.disabled && "cursor-not-allowed opacity-60",
              )}
            >
              <input
                type="radio"
                name="drop-mode"
                value={o.mode}
                checked={mode === o.mode}
                disabled={o.disabled || drop.isPending}
                onChange={() => {
                  setMode(o.mode)
                  drop.reset()
                }}
                className="mt-1"
              />
              <o.icon className={cn("mt-0.5 size-4 shrink-0", o.mode === "delete" && "text-destructive")} />
              <span className="grid gap-0.5">
                <span className="text-sm font-medium">{o.title}</span>
                <span className="text-muted-foreground text-xs">{o.hint}</span>
              </span>
            </label>
          ))}
        </div>

        {mode === "delete" && (
          <Alert variant="destructive">
            <Trash2 />
            <AlertTitle>This permanently deletes data</AlertTitle>
            <AlertDescription className="grid gap-2">
              <p>
                The folders of {plural(tables.length, "table")} are deleted from{" "}
                {schemas.map((s, i) => (
                  <span key={s.name}>
                    {i > 0 && ", "}
                    <code className="font-mono">{s.data_dir}/</code>
                  </span>
                ))}
                . Other files in those folders are kept; tables registered in Unity Catalog stay registered there.{" "}
                <strong>Pipelines that stream from these tables will fail</strong> until their checkpoints are deleted
                too.
              </p>
              <details className="group">
                <summary className="cursor-pointer font-medium select-none">
                  The {plural(tables.length, "table")}
                </summary>
                <ul className="mt-1 columns-1 font-mono text-xs sm:columns-2">
                  {tables.map((t) => (
                    <li key={t}>{t}</li>
                  ))}
                </ul>
              </details>
              <details>
                <summary className="cursor-pointer font-medium select-none">Why streaming pipelines fail</summary>
                <p className="mt-1">
                  Their next run re-creates the tables empty, and a stream reading them stops on{" "}
                  <code className="font-mono break-all">DIFFERENT_DELTA_TABLE_READ_BY_STREAMING_SOURCE</code>.
                  Checkpoints are kept, wherever the workspace's code puts them (often a{" "}
                  <code className="font-mono">checkpoint/</code> folder next to the tables). To only stop seeing{" "}
                  {kind === "schema" ? "this schema" : "these schemas"}, choose Hide from the GUI.
                </p>
              </details>
            </AlertDescription>
          </Alert>
        )}

        {drop.error && <ErrorAlert title={`Could not drop the ${kind}`} error={drop.error} />}

        {/* pinned to the bottom of the scrolling panel: the buttons stay in view however long the warning is */}
        <div className="bg-card sticky bottom-0 z-10 -mx-4 -mb-4 grid gap-3 rounded-b-xl border-t px-4 pt-3 pb-4">
          {mode === "delete" && (
            <div className="grid gap-1.5">
              <Label htmlFor="drop-confirm">
                Type <span className="font-mono">{name}</span> to confirm
              </Label>
              <Input
                id="drop-confirm"
                value={confirm}
                onChange={(e) => setConfirm(e.target.value)}
                autoComplete="off"
                spellCheck={false}
                className="font-mono"
                autoFocus
                onKeyDown={(e) => e.key === "Enter" && ready && !drop.isPending && submit()}
              />
            </div>
          )}
          <div className="flex flex-wrap justify-end gap-2">
            <Button variant="outline" onClick={onClose} disabled={drop.isPending}>
              Cancel
            </Button>
            <Button
              variant={mode === "delete" ? "destructive" : "default"}
              disabled={!ready || drop.isPending}
              onClick={submit}
            >
              {drop.isPending ? <Loader2 className="animate-spin" /> : mode === "delete" ? <Trash2 /> : <EyeOff />}
              {mode === "delete" ? "Delete permanently" : kind === "schema" ? "Hide schema" : "Hide catalog"}
            </Button>
          </div>
        </div>
      </CardContent>
    </Card>
  )
}
