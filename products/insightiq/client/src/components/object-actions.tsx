import { useEffect, useState } from "react"
import { Undo2, Zap } from "lucide-react"

import { ErrorAlert } from "@prooflix/ui/app/error-alert"
import { Badge } from "@prooflix/ui/components/ui/badge"
import { Button } from "@prooflix/ui/components/ui/button"
import { Card, CardContent, CardHeader, CardTitle } from "@prooflix/ui/components/ui/card"
import { Input } from "@prooflix/ui/components/ui/input"
import { Skeleton } from "@prooflix/ui/components/ui/skeleton"
import { Textarea } from "@prooflix/ui/components/ui/textarea"
import { ApiError } from "@prooflix/ui/lib/api-error"
import { show } from "@/components/ontology-ui"
import { useHistory, useRestore, useRunAction, type Via } from "@/lib/api"
import type { Action, OntologyObject, PublishedType } from "@/lib/types"
import { formatDateTime } from "@/lib/utils"

export const actionKind = (a: Action) => a.kind ?? "edit"

/** The type's actions the user may run on an object (or, `create`, to make a new one). */
export const myActions = (t: PublishedType | undefined, create = false) =>
  (t?.actions ?? []).filter((a) => t!.my_actions.includes(a.api_name) && (actionKind(a) === "create") === create)

const DOES: Record<string, string> = {
  edit: "The change is recorded and audited; the table itself is not written.",
  create: "The new object is kept in the object model's database and shown with the table's; the table is not written.",
  delete: "It disappears from every screen; its table's row stays, and it can be restored.",
  link: "The pair is recorded and audited; the link table itself is not written.",
  unlink: "The pair is hidden from every screen; the link table itself is not written.",
}

/**
 * Run an action: its parameters (with choices) and a reason. On an object, or (`obj` null) to make a new one.
 * `via`: the tab whose routes it uses.
 */
export function ActionDialog({
  type,
  obj,
  action,
  via = "objects",
  onClose,
  onDone,
}: {
  type: PublishedType
  obj: OntologyObject | null
  action: Action
  via?: Via
  onClose: () => void
  /** the object after it: null once deleted */
  onDone?: (object: OntologyObject | null) => void
}) {
  const run = useRunAction(via, type.api_name, obj?.pk ?? null)
  const kind = actionKind(action)
  const pairs = kind === "link" || kind === "unlink"
  const target = type.all_links.find((l) => l.name === action.link)?.target ?? "object"
  const [values, setValues] = useState<Record<string, string>>(() =>
    pairs
      ? { to: "" }
      : Object.fromEntries(
          action.parameters.map((x) => [x.property, String(obj?.properties[x.property] ?? "").replace("••••", "")]),
        ),
  )
  const [reason, setReason] = useState("")
  useEffect(() => {
    const onKey = (e: KeyboardEvent) => e.key === "Escape" && onClose()
    window.addEventListener("keydown", onKey)
    return () => window.removeEventListener("keydown", onKey)
  }, [onClose])
  const missing =
    (pairs && !values.to?.trim()) ||
    action.parameters.some((x) => x.required !== false && !values[x.property]?.trim()) ||
    (action.require_reason !== false && !reason.trim())
  return (
    <div className="fixed inset-0 z-[60] flex items-center justify-center bg-black/40 p-4" onClick={onClose}>
      <Card
        role="dialog"
        aria-modal
        aria-label={action.label || action.api_name}
        className="max-h-full w-full max-w-md overflow-auto"
        onClick={(e) => e.stopPropagation()}
      >
        <CardHeader>
          <CardTitle className="flex items-center gap-2">
            <Zap className="size-4 text-violet-500" /> {action.label || action.api_name}
          </CardTitle>
          <p className="text-muted-foreground text-sm">
            {action.description || (obj ? `On ${type.api_name} ${show(obj.title)}` : `A new ${type.api_name}`)}.{" "}
            {DOES[kind]}
          </p>
        </CardHeader>
        <CardContent className="grid gap-4">
          {pairs && (
            <label className="grid gap-1.5 text-sm">
              <span className="font-medium">
                Key of the {target} to {kind} <span className="text-status-failed">*</span>
              </span>
              <Input value={values.to ?? ""} onChange={(e) => setValues({ to: e.target.value })} />
            </label>
          )}
          {action.parameters.map((x) => {
            const p = type.properties.find((q) => q.api_name === x.property)
            return (
              <label key={x.property} className="grid gap-1.5 text-sm">
                <span className="font-medium">
                  {x.label || p?.label || x.property}
                  {x.required !== false && <span className="text-status-failed"> *</span>}
                  {obj && (
                    <span className="text-muted-foreground ml-2 text-xs font-normal">
                      now: {show(obj.properties[x.property])}
                    </span>
                  )}
                  {!obj && x.property === type.primary_key && x.required === false && (
                    <span className="text-muted-foreground ml-2 text-xs font-normal">empty: generated</span>
                  )}
                </span>
                {x.choices?.length ? (
                  <select
                    className="border-input bg-background h-9 rounded-md border px-2 text-sm"
                    value={values[x.property] ?? ""}
                    onChange={(e) => setValues({ ...values, [x.property]: e.target.value })}
                  >
                    <option value="">Choose…</option>
                    {x.choices.map((c) => (
                      <option key={c}>{c}</option>
                    ))}
                  </select>
                ) : (
                  <Input
                    value={values[x.property] ?? ""}
                    onChange={(e) => setValues({ ...values, [x.property]: e.target.value })}
                  />
                )}
              </label>
            )
          })}
          <label className="grid gap-1.5 text-sm">
            <span className="font-medium">
              Reason{action.require_reason !== false && <span className="text-status-failed"> *</span>}
            </span>
            <Textarea rows={2} value={reason} onChange={(e) => setReason(e.target.value)} placeholder="Why" />
          </label>
          {run.error && <ErrorAlert title="Not applied" error={run.error} />}
          <div className="flex justify-end gap-2">
            <Button variant="outline" onClick={onClose}>
              Cancel
            </Button>
            <Button
              variant={kind === "delete" ? "destructive" : "default"}
              disabled={missing}
              loading={run.isPending}
              onClick={() =>
                run.mutate(
                  { action: action.api_name, values, reason },
                  {
                    onSuccess: (r) => {
                      onClose()
                      onDone?.(r.object)
                    },
                  },
                )
              }
            >
              <Zap />{" "}
              {{ create: "Create", delete: "Delete", link: "Link", unlink: "Unlink" }[kind as string] ?? "Apply"}
            </Button>
          </div>
        </CardContent>
      </Card>
    </div>
  )
}

/** Why an object can't be opened; one an action deleted can be restored (by whoever may delete it). */
export function ObjectError({
  type,
  pk,
  error,
  via = "objects",
}: {
  type: string
  pk: string
  error: unknown
  via?: Via
}) {
  const restore = useRestore(via, type, pk)
  if (!(error instanceof ApiError) || error.status !== 410)
    return <ErrorAlert title="The object can't be opened" error={error} />
  return (
    <Card>
      <CardContent className="grid justify-items-start gap-3 text-sm">
        <p>{error.message}. Its history is kept.</p>
        {restore.error && <ErrorAlert title="Not restored" error={restore.error} />}
        <Button variant="outline" loading={restore.isPending} onClick={() => restore.mutate()}>
          <Undo2 /> Restore it
        </Button>
      </CardContent>
    </Card>
  )
}

const EVENT: Record<string, string> = { created: "created", deleted: "deleted", restored: "restored" }

/** The actions applied to one object, newest first. */
export function History({ type, pk, def, via }: { type: string; pk: string; def?: PublishedType; via?: Via }) {
  const history = useHistory(type, pk, true, via)
  if (history.isLoading) return <Skeleton className="h-32" />
  if (history.error) return <ErrorAlert title="The history can't be read" error={history.error} />
  if (!history.data?.available)
    return (
      <p className="text-muted-foreground text-sm">
        {history.data?.error
          ? `The history can't be read: ${history.data.error}`
          : "No history: actions and their history need the object model's database."}
      </p>
    )
  if (history.data.runs.length === 0)
    return <p className="text-muted-foreground text-sm">No action has changed this object yet.</p>
  const label = (name: string) => def?.actions?.find((a) => a.api_name === name)?.label || name
  return (
    <ol className="relative grid gap-4 border-l pl-6">
      {history.data.runs.map((r) => (
        <li key={r.run} className="relative">
          <span className="absolute top-1 -left-[1.95rem] flex size-5 items-center justify-center rounded-full bg-violet-500 text-white">
            <Zap className="size-3" />
          </span>
          <div className="text-sm">
            <span className="font-semibold">{label(r.action)}</span>
            <span className="text-muted-foreground">
              {" "}
              by {r.by ?? "(users off)"} · {formatDateTime(r.at)}
            </span>
          </div>
          <div className="mt-1 flex flex-wrap gap-1.5">
            {r.event && <Badge variant="secondary">{EVENT[r.event] ?? r.event}</Badge>}
            {r.links?.map((l) => (
              <Badge key={`${l.link}/${l.to}`} variant="outline">
                {l.linked ? "linked" : "unlinked"} {l.link} → {l.to}
              </Badge>
            ))}
            {Object.entries(r.values).map(([k, v]) => (
              <Badge key={k} variant="outline">
                {k} → {show(v)}
              </Badge>
            ))}
          </div>
          {r.reason && <p className="text-muted-foreground mt-1 text-sm italic">“{r.reason}”</p>}
        </li>
      ))}
    </ol>
  )
}
