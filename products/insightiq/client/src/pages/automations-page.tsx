import { useEffect, useMemo, useState } from "react"
import { Link, useSearchParams } from "react-router"
import { useQueryClient } from "@tanstack/react-query"
import { Bell, ChevronRight, Clock, Loader2, Play, Plus, Save, Trash2, Workflow, Zap } from "lucide-react"

import { ErrorAlert } from "@prooflix/ui/app/error-alert"
import { PageHeader } from "@prooflix/ui/app/page-header"
import { Badge } from "@prooflix/ui/components/ui/badge"
import { Button } from "@prooflix/ui/components/ui/button"
import { Card, CardContent, CardHeader, CardTitle } from "@prooflix/ui/components/ui/card"
import { Input } from "@prooflix/ui/components/ui/input"
import { Skeleton } from "@prooflix/ui/components/ui/skeleton"
import { Switch } from "@prooflix/ui/components/ui/switch"
import { Textarea } from "@prooflix/ui/components/ui/textarea"
import { chainOf } from "@/components/app-widgets"
import { show } from "@/components/ontology-ui"
import { selectClass } from "@/components/set-filters"
import { api, useAutomation, useAutomations, useObjectFunctions, useObjectTypes } from "@/lib/api"
import type { Automation, AutomationChannel, AutomationDef, AutomationRun, PublishedType } from "@/lib/types"
import { cn, formatDateTime } from "@/lib/utils"
import { SetPicker } from "@/pages/apps-page"

const DEFAULT_SCHEDULE = "*/5 * * * *"

const STATE: Record<AutomationRun["state"], { label: string; className: string }> = {
  running: { label: "checking", className: "border-violet-500/40 text-violet-700 dark:text-violet-300" },
  baseline: { label: "started", className: "text-muted-foreground" },
  done: { label: "ok", className: "border-emerald-500/40 text-emerald-700 dark:text-emerald-300" },
  partial: { label: "some failed", className: "border-amber-500/40 text-amber-700 dark:text-amber-300" },
  failed: { label: "failed", className: "border-red-500/40 text-red-700 dark:text-red-300" },
  reset: { label: "before a change", className: "text-muted-foreground" },
  interrupted: { label: "interrupted", className: "border-amber-500/40 text-amber-700 dark:text-amber-300" },
}

function StateBadge({ run }: { run: AutomationRun | null }) {
  if (!run) return <Badge variant="outline">not checked yet</Badge>
  const s = STATE[run.state]
  return (
    <Badge variant="outline" className={s.className}>
      {s.label}
    </Badge>
  )
}

/** Automations: when objects enter an object set, notify channels and/or run an action on each of them. */
export function AutomationsPage() {
  const list = useAutomations()
  const [params, setParams] = useSearchParams()
  const autos = list.data?.automations ?? []
  const want = params.get("id")
  const creating = want === "new"
  const selected = creating ? null : (autos.find((a) => String(a.id) === want) ?? autos[0] ?? null)
  const select = (id: number | "new") => setParams({ id: String(id) }, { replace: true })

  return (
    <div>
      <div className="text-muted-foreground mb-4 flex items-center gap-1 text-sm">
        <Link to="/ontology" className="hover:underline">
          Object Model
        </Link>
        <ChevronRight className="size-3.5" />
        <span>Automations</span>
      </div>
      <PageHeader
        title="Automations"
        description="When objects enter an object set (a pipeline changed their data, or an action edited them), notify a channel and/or run an action on each of them. An automation runs as its owner, with the owner's access, and every check is recorded."
        actions={
          list.data?.available &&
          !creating && (
            <Button onClick={() => select("new")}>
              <Plus /> New automation
            </Button>
          )
        }
      />
      {list.error && <ErrorAlert title="The automations can't be read" error={list.error} />}
      {list.isPending ? (
        <Skeleton className="h-64" />
      ) : !list.data?.available ? (
        <ErrorAlert
          title="Automations need the object model's database"
          error={new Error("Set PROOFLIX_DATABASE_URL in Settings & Management → System, then restart the server.")}
        />
      ) : (
        <div className="grid grid-cols-[minmax(0,1fr)] gap-4 lg:grid-cols-[18rem_minmax(0,1fr)]">
          <nav className="grid content-start gap-1" aria-label="Automations">
            {autos.length === 0 && !creating && (
              <p className="text-muted-foreground px-3 py-2 text-sm">No automations yet.</p>
            )}
            {creating && (
              <span className="bg-muted flex items-center gap-2 rounded-md px-3 py-2 text-sm font-medium">
                <Workflow className="size-4 text-violet-500" /> New automation
              </span>
            )}
            {autos.map((a) => (
              <button
                key={a.id}
                type="button"
                onClick={() => select(a.id)}
                className={cn(
                  "hover:bg-muted grid gap-1 rounded-md px-3 py-2 text-left text-sm",
                  selected?.id === a.id && "bg-muted font-medium",
                )}
              >
                <span className="flex items-center gap-2">
                  <Workflow
                    className={cn("size-4 shrink-0", a.enabled ? "text-violet-500" : "text-muted-foreground")}
                  />
                  <span className="min-w-0 flex-1 truncate">{a.name}</span>
                  {a.running && <Loader2 className="size-3.5 animate-spin" />}
                </span>
                <span className="text-muted-foreground flex items-center gap-1.5 pl-6 text-xs font-normal">
                  {a.enabled ? <StateBadge run={a.last} /> : <Badge variant="outline">off</Badge>}
                  {list.data.admin && a.owner && <span className="truncate">{a.owner}</span>}
                </span>
              </button>
            ))}
          </nav>
          {creating ? (
            <Editor
              key="new"
              automation={null}
              channels={list.data.channels}
              onSaved={(a) => select(a.id)}
              onCancel={() => setParams({}, { replace: true })}
            />
          ) : selected ? (
            <Details key={selected.id} id={selected.id} channels={list.data.channels} />
          ) : (
            <Card className="max-w-3xl">
              <CardHeader>
                <CardTitle className="text-sm">What an automation does</CardTitle>
              </CardHeader>
              <CardContent className="text-muted-foreground grid gap-2 text-sm">
                <p>
                  Choose objects, as in an object set: for example <em>accounts with a balance under 0</em>. Every few
                  minutes the automation looks at which objects are in that set; those that weren't at the last check
                  have <strong>entered</strong> it.
                </p>
                <p>
                  For them it can <strong>notify</strong> a channel (email, Slack, Teams, a webhook: set up by an admin
                  in Settings & Management → Notifications) and <strong>run an action</strong> on each one, as you.
                </p>
                <Button className="justify-self-start" onClick={() => select("new")}>
                  <Plus /> New automation
                </Button>
              </CardContent>
            </Card>
          )}
        </div>
      )}
    </div>
  )
}

function Details({ id, channels }: { id: number; channels: AutomationChannel[] }) {
  const one = useAutomation(id)
  const qc = useQueryClient()
  const [, setParams] = useSearchParams()
  const [busy, setBusy] = useState<"check" | "delete" | null>(null)
  const [error, setError] = useState<unknown>(null)
  if (one.error) return <ErrorAlert title="The automation can't be read" error={one.error} />
  if (!one.data) return <Skeleton className="h-64" />
  const a = one.data
  const refresh = () => void qc.invalidateQueries({ queryKey: ["ontology", "automations"] })
  const check = async () => {
    setBusy("check")
    setError(null)
    try {
      await api.checkAutomation(a.id)
    } catch (e) {
      setError(e)
    } finally {
      setBusy(null)
      refresh()
    }
  }
  const remove = async () => {
    if (!window.confirm(`Delete the automation “${a.name}”? Its checks are deleted with it.`)) return
    setBusy("delete")
    try {
      await api.deleteAutomation(a.id)
      setParams({}, { replace: true })
    } catch (e) {
      setError(e)
    } finally {
      setBusy(null)
      refresh()
    }
  }
  return (
    <div className="grid min-w-0 grid-cols-[minmax(0,1fr)] content-start gap-4">
      <Card>
        <CardHeader>
          <div className="flex flex-wrap items-center gap-2">
            <CardTitle className="flex-1">{a.name}</CardTitle>
            <Button size="sm" variant="outline" loading={busy === "check"} disabled={a.running} onClick={check}>
              <Play /> {a.running ? "Checking…" : "Check now"}
            </Button>
            <Button size="sm" variant="ghost" className="text-destructive" loading={busy === "delete"} onClick={remove}>
              <Trash2 /> Delete
            </Button>
          </div>
          <div className="text-muted-foreground flex flex-wrap gap-x-4 gap-y-1 text-xs">
            {a.owner && <span>Runs as {a.owner}</span>}
            <span className="inline-flex items-center gap-1">
              <Clock className="size-3" /> {a.enabled ? `checked on ${a.automation.trigger.schedule} (UTC)` : "off"}
            </span>
            {a.last && <span>Last check {formatDateTime(a.last.started)}</span>}
            {a.next && !a.running && <span>Next {formatDateTime(a.next)}</span>}
          </div>
        </CardHeader>
        {!!error && (
          <CardContent>
            <ErrorAlert title="That didn't work" error={error} />
          </CardContent>
        )}
      </Card>
      <Editor key={a.updated} automation={a} channels={channels} onSaved={() => one.refetch()} />
      <Runs runs={a.runs ?? []} />
    </div>
  )
}

function Runs({ runs }: { runs: AutomationRun[] }) {
  return (
    <Card>
      <CardHeader>
        <CardTitle className="text-sm">Checks</CardTitle>
        <p className="text-muted-foreground text-xs">
          The last 20. The first check (and the first after its objects change) takes note of the objects already in the
          set; from then on, objects new in the set have entered it.
        </p>
      </CardHeader>
      <CardContent className="overflow-x-auto">
        {runs.length === 0 ? (
          <p className="text-muted-foreground text-sm">Not checked yet.</p>
        ) : (
          <table className="w-full text-sm">
            <thead className="text-muted-foreground text-left text-xs">
              <tr>
                <th className="pr-3 pb-2 font-medium">When</th>
                <th className="pr-3 pb-2 font-medium">Result</th>
                <th className="pr-3 pb-2 text-right font-medium">In the set</th>
                <th className="pr-3 pb-2 text-right font-medium">Entered</th>
                <th className="pr-3 pb-2 text-right font-medium">Acted on</th>
                <th className="min-w-56 pb-2 font-medium">Details</th>
              </tr>
            </thead>
            <tbody>
              {runs.map((r) => (
                <tr key={r.id} className="border-t align-top">
                  <td className="py-2 pr-3 whitespace-nowrap">{formatDateTime(r.started)}</td>
                  <td className="py-2 pr-3">
                    <StateBadge run={r} />
                  </td>
                  <td className="py-2 pr-3 text-right tabular-nums">{r.members?.toLocaleString() ?? "—"}</td>
                  <td className="py-2 pr-3 text-right tabular-nums">{r.entered.toLocaleString()}</td>
                  <td className="py-2 pr-3 text-right tabular-nums">
                    {r.acted.toLocaleString()}
                    {r.errors > 0 && <span className="text-destructive"> · {r.errors} failed</span>}
                  </td>
                  <td className="text-muted-foreground py-2 text-xs">
                    {r.objects.length > 0 && (
                      <div className="text-foreground">
                        {r.objects.slice(0, 8).map((o, i) => (
                          <span key={o.key}>
                            {i > 0 && ", "}
                            {show(o.title ?? o.key)}
                          </span>
                        ))}
                        {r.entered > 8 && ` and ${(r.entered - 8).toLocaleString()} more`}
                      </div>
                    )}
                    {r.detail}
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        )}
      </CardContent>
    </Card>
  )
}

function blank(type: string): AutomationDef {
  return {
    trigger: { kind: "enters_set", set: { type, filters: [], steps: [] }, schedule: DEFAULT_SCHEDULE },
    notify: { channels: [], severity: "warning", message: "" },
    action: null,
  }
}

function Editor({
  automation,
  channels,
  onSaved,
  onCancel,
}: {
  automation: Automation | null
  channels: AutomationChannel[]
  onSaved: (a: Automation) => void
  onCancel?: () => void
}) {
  const types = useObjectTypes()
  const qc = useQueryClient()
  const all = useMemo(() => types.data ?? [], [types.data])
  const byName = useMemo(() => new Map(all.map((t) => [t.api_name, t])), [all])
  const [name, setName] = useState(automation?.name ?? "")
  const [description, setDescription] = useState(automation?.description ?? "")
  const [enabled, setEnabled] = useState(automation?.enabled ?? true)
  const [def, setDef] = useState<AutomationDef | null>(automation?.automation ?? null)
  const [saving, setSaving] = useState(false)
  const [error, setError] = useState<unknown>(null)
  useEffect(() => {
    if (!def && all[0]) setDef(blank(all[0].api_name))
  }, [def, all])
  if (types.error) return <ErrorAlert title="The object types can't be read" error={types.error} />
  if (!def) return <Skeleton className="h-64" />
  const last = byName.get(chainOf(def.trigger.set, byName).at(-1) ?? "")
  const save = async () => {
    setSaving(true)
    setError(null)
    try {
      const saved = await api.saveAutomation(automation?.id ?? null, { name, description, enabled, automation: def })
      void qc.invalidateQueries({ queryKey: ["ontology", "automations"] })
      onSaved(saved)
    } catch (e) {
      setError(e)
    } finally {
      setSaving(false)
    }
  }
  return (
    <Card>
      <CardHeader>
        <CardTitle className="text-sm">{automation ? "Settings" : "New automation"}</CardTitle>
      </CardHeader>
      <CardContent className="grid gap-5">
        <div className="grid gap-3 sm:grid-cols-[minmax(0,1fr)_auto]">
          <Field label="Name">
            <Input value={name} maxLength={100} onChange={(e) => setName(e.target.value)} placeholder="Big accounts" />
          </Field>
          <label className="flex items-center gap-2 self-end pb-2 text-sm">
            <Switch checked={enabled} onCheckedChange={setEnabled} aria-label="On" /> {enabled ? "On" : "Off"}
          </label>
        </div>
        <Field label="Description">
          <Input value={description} maxLength={1000} onChange={(e) => setDescription(e.target.value)} />
        </Field>

        <Section icon={<Zap className="size-4 text-violet-500" />} title="When objects enter">
          {all.length === 0 ? (
            <p className="text-muted-foreground text-sm">Publish an object type first.</p>
          ) : (
            <SetPicker
              set={def.trigger.set}
              types={all}
              byName={byName}
              onChange={(set) => {
                const lastBefore = chainOf(def.trigger.set, byName).at(-1)
                const lastAfter = chainOf(set, byName).at(-1)
                // another type at the end: its action no longer applies
                setDef({
                  ...def,
                  trigger: { ...def.trigger, set },
                  action: lastBefore === lastAfter ? def.action : null,
                })
              }}
            />
          )}
          <Field
            label="Check"
            hint="A cron schedule (UTC): */5 * * * * is every 5 minutes, 0 * * * * every hour. An object that enters and leaves between two checks isn't seen."
          >
            <Input
              className="font-mono"
              value={def.trigger.schedule}
              onChange={(e) => setDef({ ...def, trigger: { ...def.trigger, schedule: e.target.value } })}
            />
          </Field>
        </Section>

        <Section
          icon={<Bell className="size-4 text-violet-500" />}
          title="Notify"
          on={!!def.notify}
          onToggle={(on) => setDef({ ...def, notify: on ? { channels: [], severity: "warning", message: "" } : null })}
        >
          {def.notify && (
            <NotifySettings value={def.notify} channels={channels} onChange={(notify) => setDef({ ...def, notify })} />
          )}
        </Section>

        <Section
          icon={<Play className="size-4 text-violet-500" />}
          title="Run an action on each object"
          on={!!def.action}
          onToggle={(on) =>
            setDef({ ...def, action: on ? { kind: "action", name: "", values: {}, reason: "" } : null })
          }
        >
          {def.action && last && (
            <ActionSettings type={last} value={def.action} onChange={(action) => setDef({ ...def, action })} />
          )}
        </Section>

        {!!error && <ErrorAlert title="It can't be saved" error={error} />}
        <div className="flex items-center gap-2">
          <Button
            loading={saving}
            disabled={!name.trim() || (!def.notify && !def.action) || (!!def.action && !def.action.name)}
            onClick={save}
          >
            <Save /> {automation ? "Save" : "Create automation"}
          </Button>
          {onCancel && (
            <Button variant="ghost" onClick={onCancel}>
              Cancel
            </Button>
          )}
          <span className="text-muted-foreground text-xs">
            {automation
              ? "Changing which objects it follows starts again from the objects in the set now."
              : "Its first check takes note of the objects already in the set: only those that enter later fire it."}
          </span>
        </div>
      </CardContent>
    </Card>
  )
}

function Field({ label, hint, children }: { label: string; hint?: string; children: React.ReactNode }) {
  return (
    <label className="grid gap-1.5 text-sm">
      <span className="font-medium">{label}</span>
      {children}
      {hint && <span className="text-muted-foreground text-xs">{hint}</span>}
    </label>
  )
}

function Section({
  icon,
  title,
  on,
  onToggle,
  children,
}: {
  icon: React.ReactNode
  title: string
  on?: boolean
  onToggle?: (on: boolean) => void
  children: React.ReactNode
}) {
  return (
    <section className="grid gap-3 rounded-md border p-3">
      <div className="flex items-center gap-2 text-sm font-medium">
        {icon}
        <span className="flex-1">{title}</span>
        {onToggle && <Switch checked={!!on} onCheckedChange={onToggle} aria-label={title} />}
      </div>
      {(on ?? true) && children}
    </section>
  )
}

function NotifySettings({
  value,
  channels,
  onChange,
}: {
  value: NonNullable<AutomationDef["notify"]>
  channels: AutomationChannel[]
  onChange: (v: NonNullable<AutomationDef["notify"]>) => void
}) {
  return (
    <div className="grid gap-3">
      {channels.length === 0 ? (
        <p className="text-muted-foreground text-sm">
          No channels yet: an admin adds them in Settings & Management → Notifications. Until then the alert is only
          recorded.
        </p>
      ) : (
        <div className="grid gap-1 text-sm">
          <span className="font-medium">Channels</span>
          {channels.map((c) => (
            <label key={c.id} className="flex items-center gap-2">
              <input
                type="checkbox"
                className="size-4 accent-violet-500"
                checked={value.channels.includes(c.id)}
                onChange={(e) =>
                  onChange({
                    ...value,
                    channels: e.target.checked ? [...value.channels, c.id] : value.channels.filter((x) => x !== c.id),
                  })
                }
              />
              {c.name} <span className="text-muted-foreground text-xs">{c.kind}</span>
            </label>
          ))}
          <span className="text-muted-foreground text-xs">None ticked: every channel, including ones added later.</span>
        </div>
      )}
      <div className="grid items-start gap-3 sm:grid-cols-[10rem_minmax(0,1fr)]">
        <Field label="Severity">
          <select
            className={selectClass}
            value={value.severity}
            onChange={(e) => onChange({ ...value, severity: e.target.value as typeof value.severity })}
          >
            <option value="info">Info</option>
            <option value="warning">Warning</option>
            <option value="critical">Critical</option>
          </select>
        </Field>
        <Field label="Message" hint="Sent with how many objects entered and their titles (sensitive values never).">
          <Textarea
            rows={2}
            maxLength={1000}
            value={value.message}
            onChange={(e) => onChange({ ...value, message: e.target.value })}
          />
        </Field>
      </div>
    </div>
  )
}

function ActionSettings({
  type,
  value,
  onChange,
}: {
  type: PublishedType
  value: NonNullable<AutomationDef["action"]>
  onChange: (v: NonNullable<AutomationDef["action"]>) => void
}) {
  const fns = useObjectFunctions(type.api_name)
  const actions = (type.actions ?? []).filter((a) => type.my_actions.includes(a.api_name))
  const functions = (fns.data ?? []).filter((f) => f.kind === "action" && f.on === type.api_name && f.can_run)
  const choice = `${value.kind}:${value.name}`
  const action = value.kind === "action" ? actions.find((a) => a.api_name === value.name) : undefined
  const fn = value.kind === "function" ? functions.find((f) => f.name === value.name) : undefined
  const fields: { key: string; label: string; choices?: string[]; required?: boolean }[] = action
    ? action.parameters.map((p) => ({
        key: p.property,
        label: p.label || p.property,
        choices: p.choices,
        required: p.required,
      }))
    : fn
      ? Object.keys(fn.params).map((k) => ({ key: k, label: `${k} (${fn.params[k]})` }))
      : []
  const setValue = (k: string, v: string) => onChange({ ...value, values: { ...value.values, [k]: v } })
  return (
    <div className="grid gap-3">
      <Field
        label={`On each ${type.api_name} that enters`}
        hint="Runs as you, with your access when it runs. At most 100 objects per check."
      >
        <select
          className={selectClass}
          value={value.name ? choice : ""}
          onChange={(e) => {
            const [kind, ...rest] = e.target.value.split(":")
            onChange({ ...value, kind: kind as "action" | "function", name: rest.join(":"), values: {} })
          }}
        >
          <option value="" disabled>
            Choose an action
          </option>
          {actions.length > 0 && (
            <optgroup label="Actions">
              {actions.map((a) => (
                <option key={a.api_name} value={`action:${a.api_name}`}>
                  {a.label || a.api_name}
                </option>
              ))}
            </optgroup>
          )}
          {functions.length > 0 && (
            <optgroup label="Action functions">
              {functions.map((f) => (
                <option key={f.name} value={`function:${f.name}`}>
                  ƒ {f.label || f.name}
                </option>
              ))}
            </optgroup>
          )}
        </select>
      </Field>
      {!actions.length && !functions.length && (
        <p className="text-muted-foreground text-sm">{type.api_name} has no action you may run.</p>
      )}
      {fields.map((f) => (
        <Field key={f.key} label={f.label + (f.required ? " *" : "")}>
          {f.choices?.length ? (
            <select
              className={selectClass}
              value={String(value.values[f.key] ?? "")}
              onChange={(e) => setValue(f.key, e.target.value)}
            >
              <option value="">—</option>
              {f.choices.map((c) => (
                <option key={c} value={c}>
                  {c}
                </option>
              ))}
            </select>
          ) : (
            <Input value={String(value.values[f.key] ?? "")} onChange={(e) => setValue(f.key, e.target.value)} />
          )}
        </Field>
      ))}
      {value.name && (
        <Field label="Reason" hint="Recorded with each edit; empty: “Automation “name””.">
          <Input
            value={value.reason}
            maxLength={500}
            onChange={(e) => onChange({ ...value, reason: e.target.value })}
          />
        </Field>
      )}
    </div>
  )
}
