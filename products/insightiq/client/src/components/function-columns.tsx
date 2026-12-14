import { useEffect, useRef, useState } from "react"
import { Clock, Sigma } from "lucide-react"

import { Button } from "@prooflix/ui/components/ui/button"
import { show } from "@/components/ontology-ui"
import { useColumnFunctions, useFunctionColumnValues } from "@/lib/api"
import type { ObjectFunction } from "@/lib/types"
import { cn } from "@/lib/utils"

/** A read function's value in a table cell: yes/no, numbers grouped, nothing as a dash */
export function showFn(v: unknown) {
  if (typeof v === "boolean") return v ? "Yes" : "No"
  if (typeof v === "number") return v.toLocaleString(undefined, { maximumFractionDigits: 2 })
  return show(v)
}

/** A function column's header: its label, marked ƒ, with a clock when its values are stored on a schedule */
export function FnLabel({ f }: { f: ObjectFunction }) {
  return (
    <span className="inline-flex items-center gap-1" title={f.description || undefined}>
      <Sigma className="size-3 text-violet-500" aria-label="function" />
      {f.label}
      {f.schedule && <Clock className="size-3 opacity-60" aria-label={`stored, computed on ${f.schedule} (UTC)`} />}
    </span>
  )
}

/**
 * Function columns of a table of one type's objects: the read functions the user may add as columns, the ones
 * picked, and their values for the objects on screen (computed for these rows; scheduled ones: stored values).
 */
export function useFunctionColumns(
  via: "objects" | "apps",
  type: string | undefined,
  keys: string[],
  picked: string[],
) {
  const fns = useColumnFunctions(via, type)
  const available = fns.data ?? []
  const shown = picked.flatMap((n) => available.filter((f) => f.name === n))
  const values = useFunctionColumnValues(
    via,
    type,
    keys,
    shown.map((f) => f.name),
  )
  return {
    available,
    shown,
    values: values.data?.values ?? {},
    errors: values.data?.errors ?? {},
    loading: values.isFetching,
    error: values.error,
  }
}

/** A table's function columns to tick: a button that opens the type's read functions (none: nothing shown). */
export function FunctionColumnsPicker({
  available,
  picked,
  onChange,
  className,
}: {
  available: ObjectFunction[]
  picked: string[]
  onChange: (picked: string[]) => void
  className?: string
}) {
  const [open, setOpen] = useState(false)
  const box = useRef<HTMLDivElement>(null)
  useEffect(() => {
    if (!open) return
    const away = (e: MouseEvent) => !box.current?.contains(e.target as Node) && setOpen(false)
    const esc = (e: KeyboardEvent) => e.key === "Escape" && setOpen(false)
    document.addEventListener("mousedown", away)
    document.addEventListener("keydown", esc)
    return () => {
      document.removeEventListener("mousedown", away)
      document.removeEventListener("keydown", esc)
    }
  }, [open])
  if (available.length === 0) return null
  const on = picked.filter((n) => available.some((f) => f.name === n))
  return (
    <div ref={box} className={cn("relative", className)}>
      <Button variant="outline" size="sm" aria-expanded={open} onClick={() => setOpen((o) => !o)}>
        <Sigma /> Smart fields{on.length ? ` (${on.length})` : ""}
      </Button>
      {open && (
        <div className="bg-popover text-popover-foreground absolute right-0 z-30 mt-1 grid w-72 gap-1 rounded-md border p-2 shadow-md">
          <span className="text-muted-foreground px-1 text-xs">
            Show smart fields as columns: computed for the rows on screen, with your access.
          </span>
          {available.map((f) => (
            <label key={f.name} className="hover:bg-muted flex items-center gap-2 rounded px-1 py-1 text-sm">
              <input
                type="checkbox"
                className="size-4 accent-violet-500"
                checked={on.includes(f.name)}
                disabled={!on.includes(f.name) && on.length >= 8}
                onChange={(e) => onChange(e.target.checked ? [...on, f.name] : on.filter((n) => n !== f.name))}
              />
              <span className="min-w-0 flex-1 truncate">{f.label}</span>
              {f.schedule && (
                <span className="text-muted-foreground inline-flex items-center gap-0.5 text-xs" title={f.schedule}>
                  <Clock className="size-3" /> stored
                </span>
              )}
            </label>
          ))}
        </div>
      )}
    </div>
  )
}

/** A function column's cell: its value for this object, "…" while it computes, ⚠ when the function failed */
export function FnCell({
  name,
  pk,
  fc,
  className,
}: {
  name: string
  pk: string
  fc: ReturnType<typeof useFunctionColumns>
  className?: string
}) {
  const row = fc.values[pk]
  return (
    <td className={cn("py-2 pr-3 tabular-nums", fc.loading && "opacity-60", className)} title={fc.errors[name]}>
      {row && name in row ? showFn(row[name]) : fc.errors[name] ? "⚠" : "…"}
    </td>
  )
}
