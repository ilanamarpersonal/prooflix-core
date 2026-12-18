import { useEffect, useState } from "react"
import { createPortal } from "react-dom"
import { Link } from "react-router"
import { ArrowLeft, ExternalLink, FunctionSquare, X, Zap } from "lucide-react"

import { ErrorAlert } from "@prooflix/ui/app/error-alert"
import { Badge } from "@prooflix/ui/components/ui/badge"
import { Button } from "@prooflix/ui/components/ui/button"
import { Skeleton } from "@prooflix/ui/components/ui/skeleton"
import { ActionDialog, History, myActions, ObjectError } from "@/components/object-actions"
import { FunctionDialog } from "@/components/object-functions"
import { show } from "@/components/ontology-ui"
import { useAppLinked, useAppObject, useObjectFunctions } from "@/lib/api"
import type { Action, AppTableWidget, ObjectFunction, ObjectLink, OntologyObject, PublishedType } from "@/lib/types"
import { cn } from "@/lib/utils"

type Run = { action: Action } | { fn: ObjectFunction }

/** The buttons a table offers, of the actions the viewer may run: on a row, and to make a new object. */
export function useWidgetActions(widget: AppTableWidget, t: PublishedType | undefined) {
  const wanted = widget.actions ?? []
  const fns = useObjectFunctions(t?.api_name ?? "", "apps", !!t && wanted.some((a) => a.startsWith("fn:")))
  const mine = [...myActions(t), ...myActions(t, true)]
  const all: Run[] = wanted.flatMap((name): Run[] => {
    if (name.startsWith("fn:")) {
      const fn = fns.data?.find((f) => f.kind === "action" && f.can_run && f.name === name.slice(3))
      return fn ? [{ fn }] : []
    }
    const action = mine.find((a) => a.api_name === name)
    return action ? [{ action }] : []
  })
  const creates = (r: Run) => "action" in r && r.action.kind === "create"
  return { row: all.filter((r) => !creates(r)), create: all.filter(creates) }
}

export function RunButtons({ runs, onRun, disabled }: { runs: Run[]; onRun: (r: Run) => void; disabled?: boolean }) {
  return runs.map((r) => {
    const fn = "fn" in r
    const label = fn ? r.fn.label || r.fn.name : r.action.label || r.action.api_name
    return (
      <Button
        key={fn ? `fn:${r.fn.name}` : r.action.api_name}
        size="sm"
        variant="outline"
        className="h-7 px-2 text-xs"
        disabled={disabled}
        title={(fn ? r.fn.description : r.action.description) || label}
        onClick={(e) => {
          e.stopPropagation()
          onRun(r)
        }}
      >
        {fn ? <FunctionSquare className="size-3.5" /> : <Zap className="size-3.5" />} {label}
      </Button>
    )
  })
}

/** The dialog of an action or an action function, on an object (or, with none, to make one), through Studio's routes. */
export function RunDialog({
  run,
  type,
  obj,
  onClose,
}: {
  run: Run
  type: PublishedType
  obj: OntologyObject | null
  onClose: () => void
}) {
  // on the page body: a widget is moved with a transform, which would keep a fixed dialog inside it
  return createPortal(
    "fn" in run ? (
      <FunctionDialog fn={run.fn} type={type.api_name} pk={obj?.pk ?? ""} via="apps" onClose={onClose} />
    ) : (
      <ActionDialog type={type} obj={obj} action={run.action} via="apps" onClose={onClose} />
    ),
    document.body,
  )
}

type Target = { type: string; pk: string }

/**
 * A table's selected object, in a panel over the app's right side: its properties, the objects linked to it (which
 * open here too, with a way back) and its history, with the table's buttons. Esc closes it.
 */
export function ObjectPanel({
  target,
  widget,
  byName,
  canOpen,
  onClose,
}: {
  target: Target
  widget: AppTableWidget
  byName: Map<string, PublishedType>
  canOpen: boolean
  onClose: () => void
}) {
  const [path, setPath] = useState<Target[]>([target])
  const [tab, setTab] = useState<"properties" | "links" | "history">("properties")
  const [run, setRun] = useState<Run | null>(null)
  const now = path.at(-1)!
  const t = byName.get(now.type)
  const obj = useAppObject(now.type, now.pk)
  const buttons = useWidgetActions(widget, byName.get(target.type))
  useEffect(() => {
    // Esc closes a dialog first
    const onKey = (e: KeyboardEvent) => e.key === "Escape" && (run ? setRun(null) : onClose())
    window.addEventListener("keydown", onKey)
    return () => window.removeEventListener("keydown", onKey)
  }, [onClose, run])
  const o = obj.error ? undefined : obj.data?.object // deleted meanwhile: only the way to restore it
  const links = obj.data?.links ?? []
  return createPortal(
    <div className="fixed inset-0 z-50 flex justify-end" role="dialog" aria-label={`${now.type} ${now.pk}`}>
      <button type="button" aria-label="Close" className="absolute inset-0 bg-black/20" onClick={onClose} />
      <aside className="bg-card relative flex h-full w-full max-w-xl flex-col border-l shadow-xl">
        <div className="flex items-start gap-2 border-b px-4 py-3">
          {path.length > 1 && (
            <Button
              size="icon"
              variant="ghost"
              className="size-8"
              aria-label="Back"
              onClick={() => setPath(path.slice(0, -1))}
            >
              <ArrowLeft />
            </Button>
          )}
          <div className="min-w-0 flex-1">
            <p className="truncate font-semibold">{o ? show(o.title) : now.pk}</p>
            <p className="text-muted-foreground font-mono text-xs">
              {now.type}:{now.pk}
            </p>
          </div>
          {canOpen && (
            <Button size="sm" variant="outline" asChild>
              <Link to={`/objects/${encodeURIComponent(now.type)}/${encodeURIComponent(now.pk)}`}>
                <ExternalLink /> Object page
              </Link>
            </Button>
          )}
          <Button size="icon" variant="ghost" className="size-8" aria-label="Close" onClick={onClose}>
            <X />
          </Button>
        </div>
        {o && now.type === target.type && buttons.row.length > 0 && (
          <div className="flex flex-wrap gap-2 border-b px-4 py-2">
            <RunButtons runs={buttons.row} onRun={setRun} />
          </div>
        )}
        {o && (
          <div className="flex gap-1 border-b px-4" role="tablist">
            {(["properties", "links", "history"] as const).map((x) => (
              <button
                key={x}
                type="button"
                role="tab"
                aria-selected={tab === x}
                onClick={() => setTab(x)}
                className={cn(
                  "-mb-px border-b-2 px-3 py-2 text-sm capitalize",
                  tab === x ? "border-violet-500 font-semibold" : "text-muted-foreground border-transparent",
                )}
              >
                {x}
                {x === "links" && ` (${links.length})`}
              </button>
            ))}
          </div>
        )}
        <div className="min-h-0 flex-1 overflow-auto p-4">
          {obj.error ? (
            <ObjectError type={now.type} pk={now.pk} error={obj.error} via="apps" />
          ) : !o ? (
            <Skeleton className="h-64" />
          ) : tab === "properties" ? (
            <dl className="grid gap-x-4 gap-y-2 text-sm sm:grid-cols-[12rem_1fr]">
              {(t?.properties ?? []).map((p) => (
                <div key={p.api_name} className="contents">
                  <dt className="text-muted-foreground" title={p.description || undefined}>
                    {p.label || p.api_name}
                  </dt>
                  <dd className="break-words">
                    {show(o.properties[p.api_name])}
                    {p.unit && <span className="text-muted-foreground ml-1 text-xs">{p.unit}</span>}
                    {o.edited?.[p.api_name] && (
                      <Badge variant="secondary" className="ml-2" title={`By ${o.edited[p.api_name]!.by ?? "someone"}`}>
                        <Zap /> edited
                      </Badge>
                    )}
                  </dd>
                </div>
              ))}
            </dl>
          ) : tab === "links" ? (
            <div className="grid gap-5">
              {links.length === 0 && <p className="text-muted-foreground text-sm">This type has no links.</p>}
              {links.map((l) => (
                <Linked key={l.name} from={now} link={l} onOpen={(x) => setPath([...path, x])} />
              ))}
            </div>
          ) : (
            <History type={now.type} pk={now.pk} def={t} via="apps" />
          )}
        </div>
      </aside>
      {run && o && t && <RunDialog run={run} type={t} obj={o} onClose={() => setRun(null)} />}
    </div>,
    document.body,
  )
}

function Linked({ from, link, onOpen }: { from: Target; link: ObjectLink; onOpen: (t: Target) => void }) {
  const linked = useAppLinked(from.type, from.pk, link.name, !!link.count)
  return (
    <section>
      <h3 className="mb-1 flex items-center gap-2 text-sm font-semibold">
        {link.name} <span className="text-muted-foreground font-normal">→ {link.target}</span>
        <Badge variant="secondary">{(link.count ?? 0).toLocaleString()}</Badge>
      </h3>
      {link.error && <p className="text-destructive text-xs">{link.error}</p>}
      {linked.error && <ErrorAlert title="The linked objects can't be read" error={linked.error} />}
      <ul className="text-sm">
        {linked.data?.objects.map((o) => (
          <li key={o.pk} className="border-t">
            <button
              type="button"
              className="hover:bg-muted/40 flex w-full items-center gap-2 px-1 py-1.5 text-left"
              onClick={() => onOpen({ type: o.type, pk: o.pk ?? "" })}
            >
              <span className="font-medium text-violet-700 dark:text-violet-300">{show(o.title)}</span>
              {o.title !== o.pk && <span className="text-muted-foreground font-mono text-xs">{o.pk}</span>}
            </button>
          </li>
        ))}
      </ul>
      {linked.data?.more && <p className="text-muted-foreground text-xs">The first 50.</p>}
    </section>
  )
}
