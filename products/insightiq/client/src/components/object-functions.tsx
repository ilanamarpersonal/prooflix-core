import { useState } from "react"
import { Link } from "react-router"
import { useQueryClient } from "@tanstack/react-query"
import { Check, Eye, FunctionSquare, Loader2, Sigma } from "lucide-react"

import { ErrorAlert } from "@prooflix/ui/app/error-alert"
import { Button } from "@prooflix/ui/components/ui/button"
import { Card, CardContent, CardHeader, CardTitle } from "@prooflix/ui/components/ui/card"
import { Input } from "@prooflix/ui/components/ui/input"
import { Textarea } from "@prooflix/ui/components/ui/textarea"
import { show } from "@/components/ontology-ui"
import { api, useFunctionValues, useObjectFunctions, type Via } from "@/lib/api"
import type { FunctionEdit, ObjectFunction } from "@/lib/types"

/** A function's value as text: numbers with separators, JSON for lists and objects. */
export function functionValue(v: unknown): string {
  if (typeof v === "number") return v.toLocaleString(undefined, { maximumFractionDigits: 4 })
  if (v !== null && typeof v === "object") return JSON.stringify(v)
  return show(v)
}

/** The published read functions on an object's type, computed for this object (with the user's access). */
export function FunctionValues({ type, pk }: { type: string; pk: string }) {
  const fns = useObjectFunctions(type)
  const reads = (fns.data ?? []).filter((f) => f.kind === "read")
  const values = useFunctionValues(type, pk, reads.length > 0)
  if (!reads.length) return null
  return (
    <Card className="mb-4 gap-2 py-3" aria-label="Smart fields">
      <CardHeader className="px-4">
        <CardTitle className="flex items-center gap-2 text-sm">
          <Sigma className="size-4 text-violet-500" /> Smart fields
          {values.isFetching && <Loader2 className="text-muted-foreground size-3.5 animate-spin" />}
        </CardTitle>
      </CardHeader>
      <CardContent className="px-4">
        {values.error && <ErrorAlert title="The smart fields couldn't run" error={values.error} />}
        <dl className="grid grid-cols-[repeat(auto-fill,minmax(12rem,1fr))] gap-x-6 gap-y-3">
          {reads.map((f) => {
            const r = values.data?.values[f.name]
            return (
              <div key={f.name} title={f.description || undefined}>
                <dt className="text-muted-foreground text-xs">{f.label}</dt>
                <dd className="font-semibold break-words">
                  {!r ? (
                    <span className="text-muted-foreground font-normal">…</span>
                  ) : r.error ? (
                    <span className="text-destructive text-xs font-normal" title={r.error}>
                      failed: {r.error.split("\n").filter(Boolean).pop()?.slice(0, 120)}
                    </span>
                  ) : (
                    functionValue(r.value)
                  )}
                </dd>
              </div>
            )
          })}
        </dl>
      </CardContent>
    </Card>
  )
}

/** Buttons for the action functions the user may run on this object's type. */
export function FunctionActions({ type, onRun }: { type: string; onRun: (f: ObjectFunction) => void }) {
  const fns = useObjectFunctions(type)
  const actions = (fns.data ?? []).filter((f) => f.kind === "action" && f.can_run)
  return actions.map((f) => (
    <Button key={f.name} variant="outline" onClick={() => onRun(f)} title={f.description || undefined}>
      <FunctionSquare /> {f.label}
    </Button>
  ))
}

/** The edits an action function makes, as a table linking each object. */
export function EditsTable({ edits }: { edits: FunctionEdit[] }) {
  if (!edits.length) return <p className="text-muted-foreground text-sm">It changes nothing.</p>
  return (
    <div className="max-h-64 overflow-auto rounded-md border">
      <table className="w-full text-sm">
        <thead className="bg-muted text-muted-foreground sticky top-0 text-left text-xs">
          <tr>
            <th className="px-2 py-1 font-medium">Object</th>
            <th className="px-2 py-1 font-medium">Property</th>
            <th className="px-2 py-1 font-medium">New value</th>
          </tr>
        </thead>
        <tbody>
          {edits.map((e, i) => (
            <tr key={i} className="border-t">
              <td className="px-2 py-1">
                <Link
                  to={`/objects/${encodeURIComponent(e.type)}/${encodeURIComponent(e.key)}`}
                  className="text-primary hover:underline"
                >
                  {e.type} {e.key}
                </Link>
              </td>
              <td className="px-2 py-1">{e.property}</td>
              <td className="px-2 py-1 font-medium">{functionValue(e.value)}</td>
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  )
}

/** Run an action function: its parameters and a reason, a preview of its edits, then Apply. */
export function FunctionDialog({
  fn,
  type,
  pk,
  via = "objects",
  onClose,
}: {
  fn: ObjectFunction
  type: string
  pk: string
  /** the tab whose routes it uses */
  via?: Via
  onClose: () => void
}) {
  const qc = useQueryClient()
  const [params, setParams] = useState<Record<string, string | boolean>>(() =>
    Object.fromEntries(Object.entries(fn.params).map(([k, t]) => [k, t === "boolean" ? false : ""])),
  )
  const [reason, setReason] = useState("")
  const [edits, setEdits] = useState<FunctionEdit[] | null>(null)
  const [busy, setBusy] = useState<"preview" | "apply" | null>(null)
  const [error, setError] = useState<unknown>(null)
  const [applied, setApplied] = useState(false)

  const run = async (apply: boolean) => {
    setBusy(apply ? "apply" : "preview")
    setError(null)
    try {
      const r = await api.runFunction(type, pk, fn.name, { params, reason, apply }, via)
      setEdits(r.edits)
      if (apply) {
        setApplied(true)
        void qc.invalidateQueries({ queryKey: ["ontology", "objects"] })
        void qc.invalidateQueries({ queryKey: ["ontology", "apps"] })
      }
    } catch (e) {
      setError(e)
    } finally {
      setBusy(null)
    }
  }

  return (
    <div className="fixed inset-0 z-[60] flex items-center justify-center bg-black/40 p-4" onClick={onClose}>
      <Card role="dialog" aria-modal className="w-full max-w-xl" onClick={(e) => e.stopPropagation()}>
        <CardHeader>
          <CardTitle className="flex items-center gap-2">
            <FunctionSquare className="size-4 text-violet-500" /> {fn.label}
          </CardTitle>
          {fn.description && <p className="text-muted-foreground text-sm">{fn.description}</p>}
        </CardHeader>
        <CardContent className="grid gap-3">
          {Object.entries(fn.params).map(([k, t]) => (
            <label key={k} className="grid gap-1 text-sm font-medium">
              {k}
              {t === "boolean" ? (
                <input
                  type="checkbox"
                  className="size-4"
                  checked={!!params[k]}
                  disabled={applied}
                  onChange={(e) => {
                    setParams((p) => ({ ...p, [k]: e.target.checked }))
                    setEdits(null)
                  }}
                />
              ) : (
                <Input
                  type={t === "number" ? "number" : "text"}
                  value={String(params[k] ?? "")}
                  disabled={applied}
                  onChange={(e) => {
                    setParams((p) => ({ ...p, [k]: e.target.value }))
                    setEdits(null)
                  }}
                />
              )}
            </label>
          ))}
          <label className="grid gap-1 text-sm font-medium">
            Reason
            <Textarea
              rows={2}
              value={reason}
              disabled={applied}
              onChange={(e) => setReason(e.target.value)}
              placeholder="Why (goes into the audit log)"
            />
          </label>
          {!!error && <ErrorAlert title="The function didn't run" error={error} />}
          {edits && (
            <div className="grid gap-1">
              <p className="text-sm font-medium">
                {applied ? `Applied: ${edits.length} change${edits.length === 1 ? "" : "s"}` : "It will change:"}
              </p>
              <EditsTable edits={edits} />
            </div>
          )}
          <div className="flex justify-end gap-2">
            <Button variant="ghost" onClick={onClose}>
              {applied ? "Close" : "Cancel"}
            </Button>
            {!applied && (
              <Button variant="outline" loading={busy === "preview"} disabled={!!busy} onClick={() => run(false)}>
                <Eye /> Preview
              </Button>
            )}
            {!applied && (
              <Button loading={busy === "apply"} disabled={!!busy || !edits?.length} onClick={() => run(true)}>
                <Check /> Apply
              </Button>
            )}
          </div>
          {!edits && !applied && (
            <p className="text-muted-foreground text-xs">Preview first: nothing changes until you apply.</p>
          )}
        </CardContent>
      </Card>
    </div>
  )
}
