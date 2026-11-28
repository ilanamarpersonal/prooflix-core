import { useEffect, useState } from "react"
import { Link, useSearchParams } from "react-router"
import { useQuery, useQueryClient } from "@tanstack/react-query"
import { ChevronRight, FileCode2, FunctionSquare, Play, Sigma, Upload, Undo2 } from "lucide-react"

import { ErrorAlert } from "@prooflix/ui/app/error-alert"
import { PageHeader } from "@prooflix/ui/app/page-header"
import { Badge } from "@prooflix/ui/components/ui/badge"
import { Button } from "@prooflix/ui/components/ui/button"
import { Card, CardContent, CardHeader, CardTitle } from "@prooflix/ui/components/ui/card"
import { Input } from "@prooflix/ui/components/ui/input"
import { Skeleton } from "@prooflix/ui/components/ui/skeleton"
import { EditsTable, functionValue } from "@/components/object-functions"
import { api, useFunctions } from "@/lib/api"
import type { FunctionEdit, FunctionModule, ObjectFunction } from "@/lib/types"
import { cn, formatDateTime } from "@/lib/utils"

const STATE: Record<FunctionModule["state"], { label: string; className: string; hint: string }> = {
  published: {
    label: "published",
    className: "border-emerald-500/50 text-emerald-700 dark:text-emerald-400",
    hint: "",
  },
  changed: {
    label: "changed",
    className: "border-amber-500/50 text-amber-700 dark:text-amber-400",
    hint: "The file differs from the published code: the published version still runs until you publish again.",
  },
  new: { label: "not published", className: "", hint: "Nothing runs until an admin publishes it." },
  removed: {
    label: "file removed",
    className: "border-destructive/50 text-destructive",
    hint: "The file is gone but its published code still runs: unpublish it to stop.",
  },
}

const EXAMPLE = `from prooflix_functions import function

@function(on="Customer", returns="number", label="Accounts over 10,000")
def big_accounts(customer, objects):
    return sum(1 for a in objects.links(customer, "accounts") if (a.balance or 0) > 10_000)

@function(on="Customer", kind="action", label="Freeze all accounts",
          params={"status": "string"}, allowed=["role:user"])
def freeze_all(customer, objects, edits, status="frozen"):
    for a in objects.links(customer, "accounts"):
        edits.set(a, "status", status)`

/** Functions on objects: the workspace's functions/ modules, their code, publishing and test runs. */
export function FunctionsPage() {
  const fns = useFunctions()
  const [params, setParams] = useSearchParams()
  const modules = fns.data?.modules ?? []
  const selected = modules.find((m) => m.module === params.get("module")) ?? modules[0]

  return (
    <div>
      <div className="text-muted-foreground mb-4 flex items-center gap-1 text-sm">
        <Link to="/ontology" className="hover:underline">
          Object Model
        </Link>
        <ChevronRight className="size-3.5" />
        <span>Functions</span>
      </div>
      <PageHeader
        title="Functions"
        description="Python functions on objects, in the workspace's functions/ folder. Read functions compute values shown on object pages (and usable by AI Assist); action functions compute changes users preview and apply. Only published code runs, each run in its own process with the user's access."
      />
      {fns.error && <ErrorAlert title="The functions can't be read" error={fns.error} />}
      {fns.isPending ? (
        <Skeleton className="h-64" />
      ) : !modules.length ? (
        <Card className="max-w-3xl">
          <CardHeader>
            <CardTitle className="text-sm">No functions yet</CardTitle>
            <p className="text-muted-foreground text-sm">
              Add a Python file to the workspace's <code>functions/</code> folder (in IngestIQ's Workspace tab or your
              editor), for example <code>functions/risk.py</code>:
            </p>
          </CardHeader>
          <CardContent>
            <pre className="bg-muted overflow-x-auto rounded-md p-3 font-mono text-xs leading-relaxed">{EXAMPLE}</pre>
          </CardContent>
        </Card>
      ) : (
        <div className="grid gap-4 lg:grid-cols-[16rem_1fr]">
          <nav className="grid content-start gap-1" aria-label="Function modules">
            {modules.map((m) => (
              <button
                key={m.module}
                type="button"
                onClick={() => setParams({ module: m.module }, { replace: true })}
                className={cn(
                  "hover:bg-muted flex items-center gap-2 rounded-md px-3 py-2 text-left text-sm",
                  selected?.module === m.module && "bg-muted font-medium",
                )}
              >
                <FileCode2 className="text-muted-foreground size-4 shrink-0" />
                <span className="flex-1 truncate">{m.module}.py</span>
                <Badge variant="outline" className={cn("text-[10px]", STATE[m.state].className)}>
                  {STATE[m.state].label}
                </Badge>
              </button>
            ))}
          </nav>
          {selected && (
            <ModuleDetails key={selected.module} m={selected} admin={!!fns.data?.admin} db={!!fns.data?.available} />
          )}
        </div>
      )}
    </div>
  )
}

function ModuleDetails({ m, admin, db }: { m: FunctionModule; admin: boolean; db: boolean }) {
  const qc = useQueryClient()
  const code = useQuery({ queryKey: ["ontology", "functions", m.module], queryFn: () => api.functionModule(m.module) })
  const [showPublished, setShowPublished] = useState(false)
  const [busy, setBusy] = useState<string | null>(null)
  const [error, setError] = useState<unknown>(null)

  const act = async (what: "publish" | "unpublish") => {
    setBusy(what)
    setError(null)
    try {
      await (what === "publish" ? api.publishFunction(m.module) : api.unpublishFunction(m.module))
    } catch (e) {
      setError(e)
    } finally {
      setBusy(null)
      void qc.invalidateQueries({ queryKey: ["ontology", "functions"] })
      void qc.invalidateQueries({ queryKey: ["ontology", "objects", "functions"] })
    }
  }
  const text = showPublished ? code.data?.published_code : code.data?.code

  return (
    <div className="grid min-w-0 content-start gap-4">
      <Card>
        <CardHeader>
          <div className="flex flex-wrap items-center gap-2">
            <CardTitle className="flex-1 font-mono text-sm">{m.path}</CardTitle>
            <Badge variant="outline" className={STATE[m.state].className}>
              {STATE[m.state].label}
            </Badge>
            {admin && m.state !== "removed" && m.state !== "published" && (
              <Button
                size="sm"
                loading={busy === "publish"}
                disabled={!!busy || !db || m.problems.length > 0}
                onClick={() => act("publish")}
              >
                <Upload /> Publish
              </Button>
            )}
            {admin && m.published && (
              <Button size="sm" variant="outline" loading={busy === "unpublish"} onClick={() => act("unpublish")}>
                <Undo2 /> Unpublish
              </Button>
            )}
          </div>
          <p className="text-muted-foreground text-xs">
            {m.published
              ? `Published version ${m.published.version} by ${m.published.by ?? "—"}, ${formatDateTime(m.published.at)}. `
              : ""}
            {STATE[m.state].hint}
            {!admin && m.state !== "published" && " Only an admin publishes: function code runs on the server."}
            {!db && " Publishing needs the object model's database."}
          </p>
        </CardHeader>
        <CardContent className="grid gap-3">
          {!!error && <ErrorAlert title="That didn't work" error={error} />}
          {m.problems.length > 0 && (
            <ErrorAlert title={`Fix ${m.module}.py before publishing`} error={new Error(m.problems.join("\n"))} />
          )}
          <table className="w-full text-sm">
            <thead className="text-muted-foreground text-left text-xs">
              <tr>
                <th className="py-1 font-medium">Function</th>
                <th className="py-1 font-medium">On</th>
                <th className="py-1 font-medium">Kind</th>
                <th className="py-1 font-medium">Who</th>
              </tr>
            </thead>
            <tbody>
              {m.functions.map((f) => (
                <tr key={f.name} className="border-t align-top">
                  <td className="py-2">
                    <div className="flex items-center gap-1.5 font-medium">
                      {f.kind === "read" ? (
                        <Sigma className="size-3.5 text-violet-500" />
                      ) : (
                        <FunctionSquare className="size-3.5 text-violet-500" />
                      )}
                      {f.label} <span className="text-muted-foreground font-mono text-xs font-normal">{f.name}</span>
                    </div>
                    {f.description && <p className="text-muted-foreground text-xs">{f.description}</p>}
                  </td>
                  <td className="py-2">{f.on}</td>
                  <td className="py-2">
                    {f.kind === "read" ? `read → ${f.returns}` : "action"}
                    {Object.keys(f.params).length > 0 && (
                      <div className="text-muted-foreground text-xs">
                        {Object.entries(f.params)
                          .map(([k, t]) => `${k}: ${t}`)
                          .join(", ")}
                      </div>
                    )}
                  </td>
                  <td className="text-muted-foreground py-2 text-xs">
                    {f.kind === "read"
                      ? "everyone who sees the type"
                      : f.allowed.length
                        ? f.allowed
                            .map((p) => p.replace("role:user", "every user").replace(/^(role|user):/, ""))
                            .join(", ")
                        : "admins only"}
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </CardContent>
      </Card>

      {admin && m.state !== "removed" && m.functions.length > 0 && <TestRun m={m} />}

      <Card>
        <CardHeader>
          <div className="flex items-center gap-2">
            <CardTitle className="flex-1 text-sm">Code</CardTitle>
            {code.data?.published_code && code.data.code && m.state === "changed" && (
              <div className="bg-muted flex rounded-md p-0.5 text-xs">
                {(
                  [
                    [false, "The file"],
                    [true, "Published"],
                  ] as const
                ).map(([v, label]) => (
                  <button
                    key={label}
                    type="button"
                    onClick={() => setShowPublished(v)}
                    className={cn(
                      "rounded px-2.5 py-1",
                      showPublished === v ? "bg-background font-medium shadow-xs" : "text-muted-foreground",
                    )}
                  >
                    {label}
                  </button>
                ))}
              </div>
            )}
          </div>
        </CardHeader>
        <CardContent>
          {code.error && <ErrorAlert title="The code can't be read" error={code.error} />}
          {text != null ? (
            <pre className="bg-muted max-h-[32rem] overflow-auto rounded-md p-3 font-mono text-xs leading-relaxed">
              {text}
            </pre>
          ) : (
            <Skeleton className="h-40" />
          )}
        </CardContent>
      </Card>
    </div>
  )
}

/** Run a function of the file as it is on one object (admins): a read function's value, an action's edits. */
function TestRun({ m }: { m: FunctionModule }) {
  const [fn, setFn] = useState<ObjectFunction>(m.functions[0])
  const [key, setKey] = useState("")
  const [params, setParams] = useState<Record<string, string>>({})
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState<unknown>(null)
  const [result, setResult] = useState<{
    value?: unknown
    error?: string
    edits?: FunctionEdit[]
    output: string
  } | null>(null)
  useEffect(() => {
    setResult(null)
    setParams({})
  }, [fn.name])

  const run = async () => {
    setBusy(true)
    setError(null)
    setResult(null)
    try {
      setResult(await api.testFunction(m.module, { function: fn.name, key, params }))
    } catch (e) {
      setError(e)
    } finally {
      setBusy(false)
    }
  }

  return (
    <Card>
      <CardHeader>
        <CardTitle className="flex items-center gap-2 text-sm">
          <Play className="size-4" /> Test run
        </CardTitle>
        <p className="text-muted-foreground text-xs">
          Runs the file as it is (not what's published) on one object, as you. Action functions only show their changes:
          nothing is applied.
        </p>
      </CardHeader>
      <CardContent className="grid gap-3">
        <form
          className="flex flex-wrap items-end gap-2"
          onSubmit={(e) => {
            e.preventDefault()
            void run()
          }}
        >
          <label className="grid gap-1 text-xs font-medium">
            Function
            <select
              className="border-input bg-background h-9 rounded-md border px-2 text-sm"
              value={fn.name}
              onChange={(e) => setFn(m.functions.find((f) => f.name === e.target.value)!)}
            >
              {m.functions.map((f) => (
                <option key={f.name} value={f.name}>
                  {f.name}
                </option>
              ))}
            </select>
          </label>
          <label className="grid flex-1 gap-1 text-xs font-medium">
            {fn.on} key
            <Input value={key} onChange={(e) => setKey(e.target.value)} placeholder={`a ${fn.on}'s key`} />
          </label>
          {Object.entries(fn.params).map(([k, t]) => (
            <label key={k} className="grid gap-1 text-xs font-medium">
              {k} ({t})
              <Input value={params[k] ?? ""} onChange={(e) => setParams((p) => ({ ...p, [k]: e.target.value }))} />
            </label>
          ))}
          <Button type="submit" loading={busy} disabled={!key.trim()}>
            <Play /> Run
          </Button>
        </form>
        {!!error && <ErrorAlert title="The test didn't run" error={error} />}
        {result && (
          <div className="grid gap-2">
            {result.error ? (
              <pre className="text-destructive bg-destructive/5 overflow-x-auto rounded-md p-2.5 text-xs whitespace-pre-wrap">
                {result.error}
              </pre>
            ) : result.edits ? (
              <EditsTable edits={result.edits} />
            ) : (
              <p className="text-sm">
                Result: <span className="font-semibold">{functionValue(result.value)}</span>
              </p>
            )}
            {result.output && (
              <div className="grid gap-1">
                <span className="text-muted-foreground text-xs font-medium">Printed</span>
                <pre className="bg-muted max-h-48 overflow-auto rounded-md p-2.5 font-mono text-xs">
                  {result.output}
                </pre>
              </div>
            )}
          </div>
        )}
      </CardContent>
    </Card>
  )
}
