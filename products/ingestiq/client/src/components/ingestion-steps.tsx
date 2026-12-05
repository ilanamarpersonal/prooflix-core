import {
  Check,
  Cloud,
  Database,
  FileUp,
  FolderInput,
  GitCompareArrows,
  Loader2,
  RadioTower,
  type LucideIcon,
} from "lucide-react"

import { cn } from "@/lib/utils"

export type IngestionMethod = "database" | "folder" | "cloud" | "cdc" | "kafka" | "upload"
export const INGESTION_METHODS: IngestionMethod[] = ["database", "folder", "cloud", "cdc", "kafka", "upload"]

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
    id: "cloud",
    title: "Cloud storage",
    icon: Cloud,
    description:
      "New files (CSV, JSON, Parquet, Avro) in Amazon S3, Azure Blob / ADLS or Google Cloud Storage, one folder per table.",
  },
  {
    id: "cdc",
    title: "Database CDC",
    icon: GitCompareArrows,
    description:
      "Read the change log of MySQL, PostgreSQL or SQL Server: every insert, update and delete, applied to bronze by key.",
  },
  {
    id: "kafka",
    title: "Kafka stream",
    icon: RadioTower,
    description: "Append the messages of Kafka topics to bronze; each run reads only the messages not read yet.",
  },
  {
    id: "upload",
    title: "File upload",
    icon: FileUp,
    description:
      "Upload CSV, JSON, Parquet or Avro files from your computer into a bronze table, no connection needed.",
  },
]

/**
 * The ways data reaches bronze, as cards: large on the first visit (nothing chosen yet), a compact
 * switch above the steps once one is chosen. ``running``: how many of a method's ingestions are going
 * (a spinner on its card); ``action``: a control in the card's corner (Start or Stop its ingestions).
 */
export function MethodPicker({
  value,
  onChange,
  running,
  action,
}: {
  value: IngestionMethod | null
  onChange: (method: IngestionMethod) => void
  running?: Partial<Record<IngestionMethod, number>>
  action?: (method: IngestionMethod) => React.ReactNode
}) {
  return (
    <div
      role="radiogroup"
      aria-label="Ingestion method"
      className="grid gap-3 sm:grid-cols-2 lg:grid-cols-3 2xl:grid-cols-6"
    >
      {METHODS.map((m) => {
        const Icon = m.icon
        const on = value === m.id
        const going = running?.[m.id] ?? 0
        return (
          <div
            key={m.id}
            className={cn(
              "bg-card relative rounded-xl border shadow-xs transition-all hover:border-primary/40",
              !value && "hover:-translate-y-0.5 hover:shadow-md",
              on && "border-primary ring-primary/20 ring-2",
            )}
          >
            <button
              type="button"
              role="radio"
              aria-checked={on}
              onClick={() => onChange(m.id)}
              className={cn(
                "group flex w-full items-start gap-4 rounded-xl text-left outline-none",
                "focus-visible:ring-ring/50 focus-visible:ring-[3px]",
                value ? "p-3" : "p-5",
                action && "pr-14",
              )}
            >
              <span
                className={cn(
                  "bg-primary/10 text-primary relative flex shrink-0 items-center justify-center rounded-lg",
                  value ? "size-9" : "size-12",
                  on && "bg-primary text-primary-foreground",
                  going > 0 && "rounded-full",
                  going > 0 && !on && "bg-status-running/15 text-status-running",
                )}
              >
                <Icon className={cn(value ? "size-4" : "size-6", going > 0 && "animate-pulse")} />
                {going > 0 && (
                  <>
                    {/* a ring that keeps turning while the method's ingestions run */}
                    <span
                      aria-hidden
                      className="border-status-running/25 border-t-status-running absolute -inset-1 animate-spin rounded-full border-2"
                    />
                    <span className="bg-status-running absolute -top-1 -right-1 size-2.5 animate-ping rounded-full" />
                    <span className="bg-status-running ring-card absolute -top-1 -right-1 size-2.5 rounded-full ring-2" />
                  </>
                )}
              </span>
              <span className="grid min-w-0 flex-1 grid-cols-[minmax(0,1fr)] gap-1">
                <span className="flex min-w-0 items-center gap-2 font-medium">
                  <span className="min-w-0 truncate">{m.title}</span>
                  {on && <Check className="text-primary size-4 shrink-0" />}
                </span>
                <span className={cn("text-muted-foreground text-sm", value && "line-clamp-1")}>
                  {going > 0 && (
                    <span
                      className="text-status-running mr-1.5 inline-flex items-center gap-1 align-middle font-medium"
                      title={`${going} ingestion${going === 1 ? " is" : "s are"} running`}
                    >
                      <Loader2 className="size-3.5 animate-spin" />
                      {going > 1 ? `${going} running` : "running"}
                      <span aria-hidden>·</span>
                    </span>
                  )}
                  {m.description}
                </span>
              </span>
            </button>
            {action && <div className={cn("absolute right-2", value ? "top-2" : "top-3")}>{action(m.id)}</div>}
          </div>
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
