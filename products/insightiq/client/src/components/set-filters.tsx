import { X } from "lucide-react"

import { Button } from "@prooflix/ui/components/ui/button"
import { Input } from "@prooflix/ui/components/ui/input"
import type { PublishedType, SetFilter } from "@/lib/types"

export const selectClass =
  "border-input bg-background h-9 rounded-md border px-2 text-sm shadow-xs outline-none focus-visible:ring-[3px] focus-visible:ring-ring/50"
export const OPS: { op: SetFilter["op"]; label: string; value: boolean }[] = [
  { op: "eq", label: "is", value: true },
  { op: "ne", label: "is not", value: true },
  { op: "contains", label: "contains", value: true },
  { op: "gt", label: ">", value: true },
  { op: "gte", label: "≥", value: true },
  { op: "lt", label: "<", value: true },
  { op: "lte", label: "≤", value: true },
  { op: "in", label: "is one of", value: true },
  { op: "not_null", label: "has a value", value: false },
  { op: "is_null", label: "is empty", value: false },
]

/** The filters of one step of an object set: property, operator, value (Object sets, and an app's tables). */
export function Filters({
  type,
  filters,
  onChange,
}: {
  /** a published type, or a draft's (a metric's filters: its sensitive properties are left out) */
  type?: Pick<PublishedType, "api_name" | "plural" | "properties"> & { sees_sensitive?: boolean }
  filters: SetFilter[]
  onChange: (f: SetFilter[]) => void
}) {
  if (!type) return null
  const props = type.properties.filter((p) => !p.sensitive || type.sees_sensitive)
  const set = (i: number, patch: Partial<SetFilter>) =>
    onChange(filters.map((f, j) => (j === i ? { ...f, ...patch } : f)))
  return (
    <div className="grid gap-2">
      {filters.map((f, i) => {
        const op = OPS.find((o) => o.op === f.op)!
        return (
          <div key={i} className="flex flex-wrap items-center gap-2">
            <span className="text-muted-foreground w-12 text-right text-xs">{i === 0 ? "where" : "and"}</span>
            <select className={selectClass} value={f.property} onChange={(e) => set(i, { property: e.target.value })}>
              {props.map((p) => (
                <option key={p.api_name}>{p.api_name}</option>
              ))}
            </select>
            <select
              className={selectClass}
              value={f.op}
              onChange={(e) => set(i, { op: e.target.value as SetFilter["op"] })}
            >
              {OPS.map((o) => (
                <option key={o.op} value={o.op}>
                  {o.label}
                </option>
              ))}
            </select>
            {op.value && (
              <Input
                className="h-9 w-48"
                placeholder={f.op === "in" ? "a, b, c" : "value"}
                value={f.value == null ? "" : String(f.value)}
                onChange={(e) => set(i, { value: e.target.value })}
              />
            )}
            <Button
              variant="ghost"
              size="icon"
              aria-label="Remove filter"
              onClick={() => onChange(filters.filter((_, j) => j !== i))}
            >
              <X />
            </Button>
          </div>
        )
      })}
      <div className="pl-14">
        <button
          type="button"
          className="text-xs text-violet-700 hover:underline dark:text-violet-300"
          onClick={() => onChange([...filters, { property: props[0]?.api_name ?? "", op: "eq", value: "" }])}
        >
          + filter {type.plural || type.api_name}
        </button>
      </div>
    </div>
  )
}
