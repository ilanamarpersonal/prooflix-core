import { useState } from "react"
import { useQueryClient } from "@tanstack/react-query"
import { Check, Copy, KeyRound, Trash2 } from "lucide-react"

import { ErrorAlert } from "@prooflix/ui/app/error-alert"
import { Button } from "@prooflix/ui/components/ui/button"
import { Card, CardContent, CardHeader, CardTitle } from "@prooflix/ui/components/ui/card"
import { Input } from "@prooflix/ui/components/ui/input"
import { Skeleton } from "@prooflix/ui/components/ui/skeleton"
import { api, useTriggerTokens } from "@/lib/api"
import type { ParameterSpec, PipelineDetail } from "@/lib/types"
import { formatDateTime } from "@/lib/utils"

function CopyBlock({ label, text }: { label: string; text: string }) {
  const [copied, setCopied] = useState(false)
  return (
    <div className="grid gap-1">
      <div className="flex items-center gap-2">
        <span className="text-muted-foreground flex-1 text-xs font-medium">{label}</span>
        <Button
          variant="ghost"
          size="sm"
          className="h-6 px-2 text-xs"
          onClick={() => {
            void navigator.clipboard?.writeText(text).then(() => {
              setCopied(true)
              setTimeout(() => setCopied(false), 1500)
            })
          }}
        >
          {copied ? <Check className="size-3" /> : <Copy className="size-3" />} {copied ? "Copied" : "Copy"}
        </Button>
      </div>
      <pre className="bg-muted overflow-x-auto rounded-md p-2.5 font-mono text-xs leading-relaxed">{text}</pre>
    </div>
  )
}

/** A value to show for a parameter in the example: its default, else one of its type. */
function example(p: ParameterSpec): unknown {
  if (p.default !== null && p.default !== undefined && p.default !== "") return p.default
  if (p.choices?.length) return p.choices[0]
  switch (p.type) {
    case "date":
      return new Date().toISOString().slice(0, 10)
    case "integer":
    case "number":
      return 1
    case "boolean":
      return true
    case "list":
      return []
    case "object":
      return {}
    case "identifier":
      return "name1"
    default:
      return "value"
  }
}

const shellQuote = (s: string) => `'${s.replace(/'/g, `'\\''`)}'`

/** How another system starts this pipeline: the trigger API's calls with an example, and pipelines tokens. */
export function PipelineApiPanel({ pipeline }: { pipeline: PipelineDetail }) {
  const qc = useQueryClient()
  const [everyone, setEveryone] = useState(false)
  const tokens = useTriggerTokens(everyone)
  const [name, setName] = useState("")
  const [days, setDays] = useState(90)
  const [onlyThis, setOnlyThis] = useState(true)
  const [busy, setBusy] = useState<string | null>(null)
  const [error, setError] = useState<unknown>(null)
  const [created, setCreated] = useState<{ token: string; name: string } | null>(null)

  const base = `${window.location.origin}/api/v1`
  const specs = pipeline.parameter_specs ?? {}
  const body = JSON.stringify({
    parameters: Object.fromEntries(Object.entries(specs).map(([k, p]) => [k, example(p)])),
  })
  const users = tokens.data?.users ?? true
  const auth = (token: string | null) =>
    users ? ` \\\n  -H ${shellQuote(`Authorization: Bearer ${token ?? "pfx_YOUR_TOKEN"}`)}` : ""
  const trigger = (token: string | null) =>
    `curl -X POST ${base}/pipelines/${pipeline.id}/runs${auth(token)} \\\n` +
    `  -H 'Content-Type: application/json' \\\n  -d ${shellQuote(body)}`
  const status = (token: string | null) => `curl ${base}/runs/RUN_ID${auth(token)}`

  const refresh = () => void qc.invalidateQueries({ queryKey: ["trigger-tokens"] })
  const create = async () => {
    setBusy("create")
    setError(null)
    try {
      const t = await api.createTriggerToken(name.trim(), days, onlyThis ? [pipeline.id] : null)
      setCreated({ token: t.token, name: t.name })
      setName("")
    } catch (e) {
      setError(e)
    } finally {
      setBusy(null)
      refresh()
    }
  }
  const revoke = async (id: string) => {
    setBusy(id)
    setError(null)
    try {
      await api.revokeTriggerToken(id)
    } catch (e) {
      setError(e)
    } finally {
      setBusy(null)
      refresh()
    }
  }

  // tokens that can start this pipeline: limited to it, or to none (every pipeline)
  const shown = (tokens.data?.tokens ?? []).filter((t) => !t.pipelines || t.pipelines.includes(pipeline.id))

  return (
    <div className="grid gap-4">
      <Card>
        <CardHeader>
          <CardTitle className="text-sm">Start this pipeline from another system</CardTitle>
          <p className="text-muted-foreground text-xs">
            POST the parameters; the run starts in the background and the reply has its <code>run_id</code> and{" "}
            <code>status_url</code>. Parameters are checked like a run from here: a missing required value, an unknown
            name or a wrong type answers 422 with the errors. GET{" "}
            <code>
              {base}/pipelines/{pipeline.id}
            </code>{" "}
            lists the parameters; POST <code>…/runs/RUN_ID/cancel</code> stops a run.
            {users && " Sign in with a pipelines token (below): it acts as you and needs the Pipelines tab."}
          </p>
        </CardHeader>
        <CardContent className="grid gap-3">
          <CopyBlock label="Start a run" text={trigger(null)} />
          <CopyBlock label="Its status (SUCCEEDED, FAILED or CANCELLED when it ends)" text={status(null)} />
          {!Object.keys(specs).length && (
            <p className="text-muted-foreground text-xs">This pipeline declares no parameters: send an empty body.</p>
          )}
        </CardContent>
      </Card>

      {tokens.isLoading ? (
        <Skeleton className="h-40 w-full" />
      ) : !users ? (
        <p className="text-muted-foreground text-sm">Users are off on this server: the trigger API needs no token.</p>
      ) : (
        <>
          <Card>
            <CardHeader>
              <CardTitle className="flex items-center gap-2 text-sm">
                <KeyRound className="size-4" /> New pipelines token
              </CardTitle>
              <p className="text-muted-foreground text-xs">
                One per system, so you can revoke it alone. It only opens the trigger API (not the MCP server or the
                rest of Prooflix); keep it like a password.
              </p>
            </CardHeader>
            <CardContent className="grid gap-4">
              <form
                className="flex flex-wrap items-end gap-2"
                onSubmit={(e) => {
                  e.preventDefault()
                  void create()
                }}
              >
                <label className="grid flex-1 gap-1 text-xs font-medium">
                  Name
                  <Input value={name} onChange={(e) => setName(e.target.value)} placeholder="e.g. Airflow" />
                </label>
                <label className="grid gap-1 text-xs font-medium">
                  Expires after
                  <select
                    className="border-input bg-background h-9 rounded-md border px-2 text-sm"
                    value={days}
                    onChange={(e) => setDays(Number(e.target.value))}
                  >
                    {(tokens.data?.days ?? [90]).map((d) => (
                      <option key={d} value={d}>
                        {d} days
                      </option>
                    ))}
                  </select>
                </label>
                <label className="flex h-9 items-center gap-1.5 text-xs">
                  <input type="checkbox" checked={onlyThis} onChange={(e) => setOnlyThis(e.target.checked)} />
                  Only this pipeline
                </label>
                <Button type="submit" loading={busy === "create"} disabled={!name.trim()}>
                  <KeyRound /> Create token
                </Button>
              </form>
              {error != null && <ErrorAlert title="That didn't work" error={error} assist={false} />}
              {created && (
                <div className="grid gap-3 rounded-md border border-amber-500/40 bg-amber-500/5 p-3">
                  <p className="text-sm font-medium">“{created.name}”: copy it now, it isn't shown again.</p>
                  <CopyBlock label="Token" text={created.token} />
                  <CopyBlock label="Start a run with it" text={trigger(created.token)} />
                  <Button size="sm" variant="ghost" className="justify-self-start" onClick={() => setCreated(null)}>
                    Done, hide it
                  </Button>
                </div>
              )}
            </CardContent>
          </Card>

          <Card>
            <CardHeader>
              <div className="flex items-center gap-2">
                <CardTitle className="flex-1 text-sm">
                  {everyone ? "Everyone's tokens" : "Your tokens"} that can start this pipeline
                </CardTitle>
                {tokens.data?.admin && (
                  <label className="text-muted-foreground flex items-center gap-1.5 text-xs">
                    <input type="checkbox" checked={everyone} onChange={(e) => setEveryone(e.target.checked)} />
                    Everyone's (admin)
                  </label>
                )}
              </div>
            </CardHeader>
            <CardContent>
              {tokens.error && <ErrorAlert title="The tokens can't be read" error={tokens.error} assist={false} />}
              {!shown.length ? (
                <p className="text-muted-foreground text-sm">No tokens yet.</p>
              ) : (
                <table className="w-full text-sm">
                  <thead className="text-muted-foreground text-left text-xs">
                    <tr>
                      <th className="py-1 font-medium">Name</th>
                      {everyone && <th className="py-1 font-medium">User</th>}
                      <th className="py-1 font-medium">Token</th>
                      <th className="py-1 font-medium">Pipelines</th>
                      <th className="py-1 font-medium">Last used</th>
                      <th className="py-1 font-medium">Expires</th>
                      <th />
                    </tr>
                  </thead>
                  <tbody>
                    {shown.map((t) => (
                      <tr key={t.id} className="border-t">
                        <td className="py-2">{t.name}</td>
                        {everyone && <td className="py-2">{t.username}</td>}
                        <td className="py-2 font-mono text-xs">pfx_…{t.hint}</td>
                        <td className="text-muted-foreground py-2 text-xs">
                          {t.pipelines ? t.pipelines.join(", ") : "every pipeline"}
                        </td>
                        <td className="text-muted-foreground py-2 text-xs">
                          {t.last_used ? formatDateTime(t.last_used) : "never"}
                        </td>
                        <td className="text-muted-foreground py-2 text-xs">{formatDateTime(t.expires)}</td>
                        <td className="py-2 text-right">
                          <Button
                            size="sm"
                            variant="ghost"
                            loading={busy === t.id}
                            onClick={() => revoke(t.id)}
                            aria-label={`Revoke ${t.name}`}
                          >
                            <Trash2 /> Revoke
                          </Button>
                        </td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              )}
            </CardContent>
          </Card>
        </>
      )}
    </div>
  )
}
