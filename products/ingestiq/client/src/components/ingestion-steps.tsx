import { Check, Database, FolderInput, GitCompareArrows, RadioTower, type LucideIcon } from "lucide-react"

import { cn } from "@/lib/utils"

export type IngestionMethod = "database" | "folder" | "cdc" | "kafka"
export const INGESTION_METHODS: IngestionMethod[] = ["database", "folder", "cdc", "kafka"]

const METHODS: { id: IngestionMethod; title: string; icon: LucideIcon; description: string }[] = [
  {
    id: "database",
    title: "Direct from a database",
    icon: Database,
    description: "Copy tables of Oracle, SQL Server, MySQL or PostgreSQL over JDBC, only the new rows on each run.",
  },
  {
    id: "folder",
    title: "Shared folder",
    icon: FolderInput,
    description:
      "Files (Avro, Parquet, CSV, JSON) dropped in a shared folder, one sub-folder per table, read by a pipeline.",
  },
  {
    id: "cdc",
    title: "Database CDC",
    icon: GitCompareArrows,
    description:
      "Read the change log of MySQL or PostgreSQL: every insert, update and delete, applied to bronze by key.",
  },
  {
    id: "kafka",
    title: "Kafka stream",
    icon: RadioTower,
    description: "Append the messages of Kafka topics to bronze; each run reads only the messages not read yet.",
  },
]

/**
 * The ways data reaches bronze, as cards: large on the first visit (nothing chosen yet), a compact
 * switch above the steps once one is chosen.
 */
export function MethodPicker({
  value,
  onChange,
}: {
  value: IngestionMethod | null
  onChange: (method: IngestionMethod) => void
}) {
  return (
    <div role="radiogroup" aria-label="Ingestion method" className="grid gap-3 sm:grid-cols-2 xl:grid-cols-4">
      {METHODS.map((m) => {
        const Icon = m.icon
        const on = value === m.id
        return (
          <button
            key={m.id}
            type="button"
            role="radio"
            aria-checked={on}
            onClick={() => onChange(m.id)}
            className={cn(
              "bg-card group flex items-start gap-4 rounded-xl border text-left shadow-xs transition-all outline-none",
              "focus-visible:ring-ring/50 hover:border-primary/40 focus-visible:ring-[3px]",
              value ? "p-3" : "p-5 hover:-translate-y-0.5 hover:shadow-md",
              on && "border-primary ring-primary/20 ring-2",
            )}
          >
            <span
              className={cn(
                "bg-primary/10 text-primary flex shrink-0 items-center justify-center rounded-lg",
                value ? "size-9" : "size-12",
                on && "bg-primary text-primary-foreground",
              )}
            >
              <Icon className={value ? "size-4" : "size-6"} />
            </span>
            <span className="grid min-w-0 flex-1 gap-1">
              <span className="flex items-center gap-2 font-medium">
                {m.title}
                {on && <Check className="text-primary size-4" />}
              </span>
              <span className={cn("text-muted-foreground text-sm", value && "line-clamp-1")}>{m.description}</span>
            </span>
          </button>
        )
      })}
    </div>
  )
}

/** A numbered step of a guide: its number (a tick when done), title, what to do, and its content. */
export function Step({
  n,
  title,
  description,
  done,
  last,
  children,
}: {
  n: number
  title: string
  description?: React.ReactNode
  done?: boolean
  last?: boolean
  children?: React.ReactNode
}) {
  return (
    <section aria-label={`Step ${n}: ${title}`} className="grid grid-cols-[2rem_minmax(0,1fr)] gap-x-3">
      <div className="flex flex-col items-center">
        <span
          className={cn(
            "flex size-8 shrink-0 items-center justify-center rounded-full border text-sm font-semibold",
            done ? "bg-primary border-primary text-primary-foreground" : "bg-background text-foreground",
          )}
          aria-label={done ? "done" : undefined}
        >
          {done ? <Check className="size-4" /> : n}
        </span>
        {!last && <span className={cn("my-1 w-0.5 flex-1 rounded-full", done ? "bg-primary/50" : "bg-border")} />}
      </div>
      <div className={cn("grid min-w-0 content-start gap-3", !last && "pb-6")}>
        <div className="grid gap-0.5 pt-1">
          <h2 className="text-base font-semibold">{title}</h2>
          {description && <p className="text-muted-foreground text-sm">{description}</p>}
        </div>
        {children}
      </div>
    </section>
  )
}
