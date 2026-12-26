import { useState } from "react"

import { DbIcon } from "@/components/db-icon"
import { ErrorAlert } from "@prooflix/ui/app/error-alert"
import { Button } from "@prooflix/ui/components/ui/button"
import { Input } from "@prooflix/ui/components/ui/input"
import { useDbConnections, useSaveDbConnection } from "@/lib/api"
import type { DbConnection, DbKind } from "@/lib/types"
import { cn } from "@/lib/utils"

const selectClass =
  "border-input bg-background h-9 rounded-md border px-2 text-sm shadow-xs outline-none focus-visible:ring-[3px] focus-visible:ring-ring/50"

/** A name as the server accepts them: lowercase letters, digits and _. */
export const slug = (s: string) =>
  s
    .toLowerCase()
    .replace(/[^a-z0-9_]+/g, "_")
    .replace(/^_+|_+$/g, "")

const BASE_KEYS = new Set(["host", "port", "database", "user", "password"])

function initialValues(kind: DbKind, current: DbConnection | null): Record<string, unknown> {
  const values: Record<string, unknown> = {}
  for (const f of kind.fields) {
    if (current && current.kind === kind.kind) {
      values[f.key] = BASE_KEYS.has(f.key)
        ? current[f.key as keyof DbConnection]
        : (current.options[f.key] ?? f.default)
    } else values[f.key] = f.default ?? ""
  }
  return values
}

/** Adds a connection, or changes one (`current`); `kinds`: the types it offers. */
export function ConnectionForm({
  kinds,
  current,
  onDone,
}: {
  kinds: DbKind[]
  current: DbConnection | null
  onDone: (saved: string | null) => void
}) {
  const [name, setName] = useState(current?.name ?? "")
  const [kindId, setKindId] = useState(current?.kind ?? kinds[0].kind)
  const kind = kinds.find((k) => k.kind === kindId)!
  const [values, setValues] = useState<Record<string, unknown>>(() => initialValues(kind, current))
  const save = useSaveDbConnection()

  const chooseKind = (k: string) => {
    setKindId(k)
    const next = kinds.find((x) => x.kind === k)!
    // keep what was typed in the shared fields; the port follows the type
    const fresh = initialValues(next, current)
    const defaultHost = kind.fields.find((f) => f.key === "host")?.default
    for (const key of ["host", "database", "user", "password"])
      if (values[key] && !(key === "host" && values[key] === defaultHost)) fresh[key] = values[key]
    setValues(fresh)
  }

  const missingFields = [
    ...(name.trim() ? [] : ["Connection name"]),
    ...kind.fields
      .filter((f) => f.required && f.type !== "bool" && !String(values[f.key] ?? "").trim())
      .map((f) => f.label),
  ]
  const badName = !!name && !/^[a-z][a-z0-9_]*$/.test(name)
  // the name Tab fills in: the type and the database (or the host), not one already taken ("mysql_bank", "kafka_local")
  const taken = new Set((useDbConnections().data ?? []).map((c) => c.name))
  const host = String(values.host ?? "").split(/[.:/]/)[0]
  const place = String(values.database ?? "") || (/^(localhost|127|0)$/.test(host) || !host ? "local" : host)
  const base = slug(`${kindId}_${place}`) || kindId
  let suggestedName = base
  for (let i = 2; taken.has(suggestedName); i++) suggestedName = `${base}_${i}`
  const submit = () => {
    const options: Record<string, unknown> = {}
    for (const f of kind.fields) if (!BASE_KEYS.has(f.key)) options[f.key] = values[f.key]
    save.mutate(
      {
        name,
        body: {
          kind: kindId,
          host: String(values.host ?? ""),
          port: values.port ? Number(values.port) : null,
          database: String(values.database ?? ""),
          user: String(values.user ?? ""),
          password: String(values.password ?? ""),
          options,
        },
      },
      { onSuccess: () => onDone(name) },
    )
  }

  return (
    <div className="bg-muted/30 grid gap-4 border-b px-4 py-4 text-sm">
      <div role="radiogroup" aria-label="Connection type" className="flex flex-wrap gap-1.5">
        {kinds.map((k) => (
          <button
            key={k.kind}
            type="button"
            role="radio"
            aria-checked={k.kind === kindId}
            onClick={() => chooseKind(k.kind)}
            className={cn(
              "flex items-center gap-2 rounded-md border px-3 py-1.5 text-sm transition-colors",
              k.kind === kindId
                ? "border-button bg-button text-button-foreground"
                : "hover:bg-accent text-muted-foreground hover:text-foreground",
            )}
          >
            <span className={cn("contents", k.kind === kindId && "[&_svg]:rounded-sm [&_svg]:bg-white [&_svg]:p-px")}>
              <DbIcon kind={k.kind} className="size-4" />
            </span>
            {k.label}
          </button>
        ))}
      </div>
      <div className="flex flex-wrap items-start gap-4">
        <Field label="Connection name">
          <Input
            className="w-44 font-mono"
            value={name}
            disabled={!!current}
            onChange={(e) => setName(e.target.value.toLowerCase())}
            suggestion={current ? undefined : suggestedName}
            aria-invalid={badName || undefined}
          />
        </Field>
        {kind.fields.map((f) => (
          <Field key={f.key} label={f.label + (f.required || f.type === "bool" ? "" : " (optional)")} help={f.help}>
            {f.type === "select" ? (
              <select
                className={cn(selectClass, "w-40")}
                value={String(values[f.key] ?? "")}
                onChange={(e) => setValues((v) => ({ ...v, [f.key]: e.target.value }))}
              >
                {f.options.map(([value, label]) => (
                  <option key={value} value={value}>
                    {label}
                  </option>
                ))}
              </select>
            ) : f.type === "bool" ? (
              <label className="flex h-9 items-center gap-2">
                <input
                  type="checkbox"
                  className="accent-primary size-4"
                  checked={!!values[f.key]}
                  onChange={(e) => setValues((v) => ({ ...v, [f.key]: e.target.checked }))}
                />
                {values[f.key] ? "yes" : "no"}
              </label>
            ) : (
              <Input
                type={f.type === "password" ? "password" : f.type === "number" ? "number" : "text"}
                className={f.type === "number" ? "w-24" : f.key === "host" ? "w-56" : "w-44"}
                value={String(values[f.key] ?? "")}
                autoComplete={f.type === "password" ? "new-password" : "off"}
                onFocus={(e) => f.type === "password" && e.target.value === "********" && e.target.select()}
                onChange={(e) => setValues((v) => ({ ...v, [f.key]: e.target.value }))}
                suggestion={f.key === "host" ? "localhost" : undefined}
              />
            )}
          </Field>
        ))}
      </div>
      {save.error && <ErrorAlert title="Not saved" error={save.error} />}
      <div className="flex items-center gap-2">
        <Button onClick={submit} loading={save.isPending} disabled={missingFields.length > 0 || badName}>
          Save and test
        </Button>
        <Button variant="ghost" onClick={() => onDone(null)}>
          Cancel
        </Button>
        {missingFields.length > 0 ? (
          <span className="text-destructive text-xs">Fill in: {missingFields.join(", ")}</span>
        ) : badName ? (
          <span className="text-destructive text-xs">
            Connection name: lowercase letters, digits and _, starting with a letter
          </span>
        ) : (
          <span className="text-muted-foreground text-xs">
            Saved on the Prooflix server only, readable by its user; jobs refer to it by name.
          </span>
        )}
      </div>
    </div>
  )
}

export function Field({ label, help, children }: { label: string; help?: string | null; children: React.ReactNode }) {
  return (
    <div className="grid gap-1">
      <span className="text-muted-foreground text-xs" title={help ?? undefined}>
        {label}
      </span>
      {children}
    </div>
  )
}
