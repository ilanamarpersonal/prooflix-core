import { useEffect, useState } from "react"
import { useSearchParams } from "react-router"
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query"
import {
  Clock,
  FileCode2,
  FunctionSquare,
  Loader2,
  Pencil,
  Play,
  Plus,
  Save,
  Sigma,
  Trash2,
  Upload,
  Undo2,
} from "lucide-react"

import { ErrorAlert } from "@prooflix/ui/app/error-alert"
import { PageHeader } from "@prooflix/ui/app/page-header"
import { Badge } from "@prooflix/ui/components/ui/badge"
import { Button } from "@prooflix/ui/components/ui/button"
import { Card, CardContent, CardHeader, CardTitle } from "@prooflix/ui/components/ui/card"
import { Input } from "@prooflix/ui/components/ui/input"
import { Skeleton } from "@prooflix/ui/components/ui/skeleton"
import { Textarea } from "@prooflix/ui/components/ui/textarea"
import { EditsTable, functionValue } from "@/components/object-functions"
import { api, useFunctions, useObjectTypes } from "@/lib/api"
import type { FunctionEdit, FunctionModule, FunctionSchedule, ObjectFunction } from "@/lib/types"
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

/** Smart Fields & Actions: functions on objects, the workspace's functions/ modules, their code, publishing and test runs. */
export function FunctionsPage() {
  const fns = useFunctions()
  const [params, setParams] = useSearchParams()
  const modules = fns.data?.modules ?? []
  const selected = modules.find((m) => m.module === params.get("module")) ?? modules[0]
  const admin = !!fns.data?.admin
  // ?new=Customer: opened from Entity Guard to write an action function on that type
  const [creating, setCreating] = useState(params.has("new"))

  return (
    <div>
      <PageHeader
        title="Smart Fields & Actions"
        description="Your business logic on objects, written as Python functions in the workspace's functions/ folder. Smart fields (read functions) compute values shown on object pages, as columns and to AI Assist; actions (action functions) compute changes users preview and apply. Only published code runs, each run in its own process with the user's access."
        actions={
          admin &&
          !creating && (
            <Button onClick={() => setCreating(true)}>
              <Plus /> New module
            </Button>
          )
        }
      />
      {creating && admin && (
        <NewModule
          taken={modules.map((m) => m.module)}
          initialType={params.get("new") ?? ""}
          onClose={() => setCreating(false)}
          onCreated={(module) => {
            setCreating(false)
            setParams({ module }, { replace: true })
          }}
        />
      )}
      {fns.error && <ErrorAlert title="The functions can't be read" error={fns.error} />}
      {fns.isPending ? (
        <Skeleton className="h-64" />
      ) : !modules.length ? (
        <Card className="max-w-3xl">
          <CardHeader>
            <CardTitle className="text-sm">No smart fields or actions yet</CardTitle>
            <p className="text-muted-foreground text-sm">
              {admin ? "Click New module, or add" : "Add"} a Python file to the workspace's <code>functions/</code>{" "}
              folder (in IngestIQ's Workspace tab or your editor), for example <code>functions/risk.py</code>:
            </p>
          </CardHeader>
          <CardContent>
            <pre className="bg-muted overflow-x-auto rounded-md p-3 font-mono text-xs leading-relaxed">{EXAMPLE}</pre>
          </CardContent>
        </Card>
      ) : (
        <div className="grid grid-cols-[minmax(0,1fr)] gap-4 @3xl/main:grid-cols-[16rem_minmax(0,1fr)]">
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
          {selected && <ModuleDetails key={selected.module} m={selected} admin={admin} db={!!fns.data?.available} />}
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
  const [draft, setDraft] = useState<string | null>(null) // the code being edited (admins)
  const [saveError, setSaveError] = useState<unknown>(null)
  const dirty = draft !== null && draft !== code.data?.code
  useEffect(() => {
    if (!dirty) return
    const warn = (e: BeforeUnloadEvent) => e.preventDefault()
    window.addEventListener("beforeunload", warn)
    return () => window.removeEventListener("beforeunload", warn)
  }, [dirty])

  const refresh = () => {
    void qc.invalidateQueries({ queryKey: ["ontology", "functions"] })
    void qc.invalidateQueries({ queryKey: ["ontology", "objects", "functions"] })
  }
  const save = async () => {
    if (draft === null) return
    setBusy("save")
    setSaveError(null)
    try {
      await api.saveFunctionModule(m.module, { code: draft, base: code.data?.sha ?? null })
      setDraft(null)
    } catch (e) {
      setSaveError(e)
    } finally {
      setBusy(null)
      refresh()
    }
  }
  const remove = async () => {
    const names = m.functions.map((f) => f.label || f.name).join(", ")
    const ask = m.published
      ? `Delete ${m.path}? It is published: its functions (${names}) stop running for everyone, any stored ` +
        `values of scheduled ones are dropped, and the file is removed from the workspace.`
      : `Delete ${m.path}? The file is removed from the workspace.`
    if (!code.data?.sha || !window.confirm(ask)) return
    setBusy("delete")
    setError(null)
    try {
      await api.deleteFunctionModule(m.module, code.data.sha, !!m.published)
    } catch (e) {
      setError(e)
    } finally {
      setBusy(null)
      refresh()
    }
  }

  const act = async (what: "publish" | "unpublish") => {
    setBusy(what)
    setError(null)
    try {
      await (what === "publish" ? api.publishFunction(m.module) : api.unpublishFunction(m.module))
    } catch (e) {
      setError(e)
    } finally {
      setBusy(null)
      refresh()
    }
  }
  const text = showPublished ? code.data?.published_code : code.data?.code

  return (
    <div className="grid min-w-0 grid-cols-[minmax(0,1fr)] content-start gap-4">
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
                disabled={!!busy || !db || m.problems.length > 0 || dirty}
                title={dirty ? "Save your changes first: what's published is the saved file" : undefined}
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
            {admin && m.state !== "removed" && (
              <Button
                size="sm"
                variant="ghost"
                className="text-destructive"
                loading={busy === "delete"}
                disabled={!!busy || draft !== null}
                title={m.published ? "Unpublish it and delete the file" : "Delete the file"}
                onClick={remove}
              >
                <Trash2 /> Delete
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
          <div className="overflow-x-auto">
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
                          <Sigma className="size-3.5 text-amber-600" />
                        ) : (
                          <FunctionSquare className="size-3.5 text-violet-500" />
                        )}
                        {f.label} <span className="text-muted-foreground font-mono text-xs font-normal">{f.name}</span>
                      </div>
                      {f.description && <p className="text-muted-foreground text-xs">{f.description}</p>}
                      {f.schedule && (
                        <ScheduleLine name={f.name} cron={f.schedule} state={m.schedules?.[f.name]} admin={admin} />
                      )}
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
          </div>
        </CardContent>
      </Card>

      {admin && m.state !== "removed" && m.functions.length > 0 && <TestRun m={m} />}

      <Card>
        <CardHeader>
          <div className="flex items-center gap-2">
            <CardTitle className="flex-1 text-sm">Code</CardTitle>
            {draft === null && code.data?.published_code && code.data.code && m.state === "changed" && (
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
            {admin && m.state !== "removed" && code.data?.code != null && draft === null && (
              <Button
                size="sm"
                variant="outline"
                onClick={() => {
                  setShowPublished(false)
                  setSaveError(null)
                  setDraft(code.data?.code ?? "")
                }}
              >
                <Pencil /> Edit
              </Button>
            )}
            {draft !== null && (
              <>
                <Button
                  size="sm"
                  variant="ghost"
                  disabled={busy === "save"}
                  onClick={() => (!dirty || window.confirm("Discard your changes?")) && setDraft(null)}
                >
                  Cancel
                </Button>
                <Button size="sm" loading={busy === "save"} disabled={!!busy || !dirty} onClick={save}>
                  <Save /> Save
                </Button>
              </>
            )}
          </div>
          {draft !== null && (
            <p className="text-muted-foreground text-xs">
              Saving writes the file and runs nothing: test it below, then publish. Ctrl/⌘ S saves.
            </p>
          )}
        </CardHeader>
        <CardContent>
          {code.error && <ErrorAlert title="The code can't be read" error={code.error} />}
          {!!saveError && <ErrorAlert title="It wasn't saved" error={saveError} />}
          {draft !== null ? (
            <CodeEditor value={draft} onChange={setDraft} onSave={() => dirty && !busy && void save()} />
          ) : text != null ? (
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
const RUN_STATE: Record<string, string> = {
  running: "running",
  done: "done",
  partial: "done with errors",
  failed: "failed",
  cancelled: "cancelled",
  interrupted: "interrupted (the server stopped)",
}

/** A scheduled read function: its schedule, its last run (objects stored, errors) and the next, and Run now. */
function ScheduleLine({
  name,
  cron,
  state,
  admin,
}: {
  name: string
  cron: string
  state: FunctionSchedule | undefined
  admin: boolean
}) {
  const qc = useQueryClient()
  const run = useMutation({
    mutationFn: () => api.runScheduledFunction(name),
    onSettled: () => void qc.invalidateQueries({ queryKey: ["ontology", "functions"] }),
  })
  const last = state?.last
  return (
    <div className="mt-1 grid gap-1 rounded-md border border-dashed px-2 py-1.5 text-xs">
      <div className="flex flex-wrap items-center gap-x-2 gap-y-1">
        <span className="inline-flex items-center gap-1 font-medium">
          <Clock className="size-3" /> Stored for every object on{" "}
          <code className="font-mono whitespace-nowrap">{cron}</code> (UTC)
        </span>
        {!state && <span className="text-muted-foreground">publish it to schedule it</span>}
        {state && admin && (
          <Button
            size="sm"
            variant="outline"
            className="ml-auto h-6 px-2 text-xs"
            loading={run.isPending}
            disabled={state.running}
            onClick={() => run.mutate()}
          >
            <Play className="size-3" /> {state.running ? "Running…" : "Run now"}
          </Button>
        )}
      </div>
      {state && (
        <div className="text-muted-foreground flex flex-wrap gap-x-3">
          {state.running ? (
            <span className="text-foreground inline-flex items-center gap-1">
              <Loader2 className="size-3 animate-spin" /> computing every object…
            </span>
          ) : last ? (
            <span className={cn(last.state === "failed" && "text-destructive")}>
              Last run {formatDateTime(last.started)}: {RUN_STATE[last.state] ?? last.state}
              {last.objects != null && ` · ${last.objects.toLocaleString()} values stored`}
              {!!last.errors && ` · ${last.errors.toLocaleString()} failed`}
            </span>
          ) : (
            <span>Not run yet</span>
          )}
          {state.next && !state.running && <span>Next {formatDateTime(state.next)}</span>}
        </div>
      )}
      {last?.detail && !state?.running && (
        <span className="text-muted-foreground truncate font-mono" title={last.detail}>
          {last.detail}
        </span>
      )}
      {run.error && <span className="text-destructive">{(run.error as Error).message}</span>}
    </div>
  )
}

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

/** A plain code editor: monospace, Tab indents four spaces, Ctrl/⌘ S saves. */
function CodeEditor({ value, onChange, onSave }: { value: string; onChange: (v: string) => void; onSave: () => void }) {
  return (
    <Textarea
      aria-label="Code"
      spellCheck={false}
      autoCapitalize="off"
      autoCorrect="off"
      value={value}
      onChange={(e) => onChange(e.target.value)}
      onKeyDown={(e) => {
        if ((e.metaKey || e.ctrlKey) && e.key === "s") {
          e.preventDefault()
          onSave()
        } else if (e.key === "Tab" && !e.shiftKey && !e.metaKey && !e.ctrlKey && !e.altKey) {
          e.preventDefault()
          const el = e.currentTarget
          const { selectionStart: a, selectionEnd: b } = el
          onChange(value.slice(0, a) + "    " + value.slice(b))
          requestAnimationFrame(() => el.setSelectionRange(a + 4, a + 4))
        }
      }}
      className="h-[32rem] resize-y font-mono text-xs leading-relaxed"
    />
  )
}

/** Create a module (admins): a file name and the object type its starter function works on. */
function NewModule({
  taken,
  initialType = "",
  onClose,
  onCreated,
}: {
  taken: string[]
  initialType?: string
  onClose: () => void
  onCreated: (module: string) => void
}) {
  const qc = useQueryClient()
  const types = useObjectTypes()
  const [name, setName] = useState("")
  const [type, setType] = useState(initialType)
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState<unknown>(null)
  const chosen = type || types.data?.[0]?.api_name || ""
  const valid = /^[a-z][a-z0-9_]{0,63}$/.test(name)
  const exists = taken.includes(name)

  const create = async () => {
    setBusy(true)
    setError(null)
    try {
      const { code } = await api.functionTemplate(chosen)
      await api.saveFunctionModule(name, { code, base: null })
      await qc.invalidateQueries({ queryKey: ["ontology", "functions"] })
      onCreated(name)
    } catch (e) {
      setError(e)
    } finally {
      setBusy(false)
    }
  }

  return (
    <Card className="mb-4 max-w-3xl">
      <CardHeader>
        <CardTitle className="text-sm">New module</CardTitle>
        <p className="text-muted-foreground text-xs">
          Creates <code>functions/{name || "name"}.py</code> with a starter read function on the type you pick. Edit it,
          test it, then publish: nothing runs before that.
        </p>
      </CardHeader>
      <CardContent className="grid gap-3">
        <form
          className="flex flex-wrap items-end gap-2"
          onSubmit={(e) => {
            e.preventDefault()
            if (valid && !exists && chosen) void create()
          }}
        >
          <label className="grid flex-1 gap-1 text-xs font-medium">
            File name
            <div className="flex items-center gap-1">
              <Input
                autoFocus
                value={name}
                onChange={(e) => setName(e.target.value.trim())}
                suggestion="risk"
                aria-invalid={!!name && (!valid || exists)}
              />
              <span className="text-muted-foreground text-sm">.py</span>
            </div>
          </label>
          <label className="grid gap-1 text-xs font-medium">
            On
            <select
              className="border-input bg-background h-9 rounded-md border px-2 text-sm"
              value={chosen}
              onChange={(e) => setType(e.target.value)}
            >
              {(types.data ?? []).map((t) => (
                <option key={t.api_name} value={t.api_name}>
                  {t.api_name}
                </option>
              ))}
            </select>
          </label>
          <Button type="button" variant="ghost" onClick={onClose}>
            Cancel
          </Button>
          <Button type="submit" loading={busy} disabled={!valid || exists || !chosen}>
            <Plus /> Create
          </Button>
        </form>
        {name && !valid && (
          <p className="text-destructive text-xs">Lowercase letters, digits and _, starting with a letter.</p>
        )}
        {exists && <p className="text-destructive text-xs">{name}.py already exists.</p>}
        {!types.isPending && !types.data?.length && (
          <p className="text-muted-foreground text-xs">Publish an object type first: functions work on objects.</p>
        )}
        {!!error && <ErrorAlert title="The module wasn't created" error={error} />}
      </CardContent>
    </Card>
  )
}
