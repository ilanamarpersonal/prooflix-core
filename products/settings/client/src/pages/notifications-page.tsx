import { useState } from "react"
import {
  CheckCircle2,
  Copy,
  Loader2,
  Mail,
  MessageSquare,
  Pencil,
  Plus,
  Save,
  Send,
  Trash2,
  Users,
  Webhook,
  XCircle,
  type LucideIcon,
} from "lucide-react"

import { ErrorAlert } from "@prooflix/ui/app/error-alert"
import { PageHeader } from "@prooflix/ui/app/page-header"
import { Button } from "@prooflix/ui/components/ui/button"
import { Card, CardContent, CardHeader, CardTitle } from "@prooflix/ui/components/ui/card"
import { Input } from "@prooflix/ui/components/ui/input"
import { Skeleton } from "@prooflix/ui/components/ui/skeleton"
import { Table, TableBody, TableCell, TableHead, TableHeader, TableRow } from "@prooflix/ui/components/ui/table"
import { api, useChannels, useNotifyKinds, useNotifyMutation } from "@/lib/api"
import type { Channel, ChannelKind } from "@/lib/types"
import { cn } from "@/lib/utils"

const ICONS: Record<ChannelKind["kind"], LucideIcon> = {
  email: Mail,
  slack: MessageSquare,
  teams: Users,
  webhook: Webhook,
}
const MASK = "********"
const selectClass =
  "border-input bg-background h-9 rounded-md border px-2 text-sm shadow-xs outline-none focus-visible:ring-[3px] focus-visible:ring-ring/50"

/** An email channel's settings in plain words: label, hint, placeholder (the mailbox alerts are sent from). */
const EMAIL_HELP: Record<string, { label: string; hint: string; placeholder?: string }> = {
  smtp_host: {
    label: "Outgoing mail server",
    hint: "Your provider's SMTP address: smtp.office365.com, smtp.gmail.com…",
    placeholder: "smtp.office365.com",
  },
  smtp_port: { label: "Port", hint: "Usually 587, or 465 for SSL" },
  security: { label: "Encryption", hint: "STARTTLS for port 587" },
  username: { label: "Account", hint: "The mailbox that sends the alerts", placeholder: "alerts@example.com" },
  password: { label: "Password", hint: "That mailbox's password or app password" },
  sender: { label: "Sent from", hint: "The address alerts come from", placeholder: "alerts@example.com" },
  recipients: {
    label: "Send to",
    hint: "One or more addresses or mailing lists, separated by commas",
    placeholder: "ops@example.com, dba@example.com",
  },
}
const DEFAULTS: Partial<Record<ChannelKind["kind"], Record<string, string>>> = {
  email: { smtp_port: "587", security: "starttls" },
}

const NAME_SUGGESTION: Record<ChannelKind["kind"], string> = {
  email: "Ops mailing list",
  slack: "#data-alerts",
  teams: "Data alerts",
  webhook: "Incident webhook",
}

/** What Tab fills in an empty field: an example, or what's typed already ("Sent from" follows the account). */
function suggestionFor(kind: ChannelKind["kind"], key: string, config: Record<string, string>): string | undefined {
  if (kind === "email" && key === "sender" && /^[^@\s]+@[^@\s]+$/.test(config.username ?? "")) return config.username
  if (kind === "email" && key === "recipients") {
    // the mailbox typed above (alerts to yourself), else an address at example.com, which no mail ever reaches
    const own = [config.username, config.sender].find((a) => /^[^@\s]+@[^@\s]+$/.test(a ?? ""))
    return own ?? "ops@example.com"
  }
  if (kind === "email") return EMAIL_HELP[key]?.placeholder
  if (key === "url") return kind === "slack" ? "https://hooks.slack.com/services/…" : "https://…"
  return undefined
}

/** What the channel form edits: a new channel, an existing one, or a copy of one (its secrets kept). */
type Editing = { mode: "new" } | { mode: "edit"; channel: Channel } | { mode: "copy"; channel: Channel }

type TestResult = { ok: boolean; text: string } | "pending"

/**
 * Where alerts go: named channels (Email, Slack, Microsoft Teams, webhook), several of a kind when they differ in one
 * setting. IngestIQ's alert rules and Monitoring's limits choose among them by name.
 */
export function NotificationsPage() {
  const kinds = useNotifyKinds()
  const channels = useChannels()
  const [editing, setEditing] = useState<Editing | null>(null)
  // each channel's last test, shown in its row: a failed one never stops a channel from being saved
  const [tests, setTests] = useState<Record<string, TestResult>>({})
  const test = async (id: string) => {
    setTests((t) => ({ ...t, [id]: "pending" }))
    try {
      const r = await api.testChannel(id)
      setTests((t) => ({
        ...t,
        [id]: r.ok ? { ok: true, text: "test alert sent" } : { ok: false, text: r.error ?? "" },
      }))
    } catch (e) {
      setTests((t) => ({ ...t, [id]: { ok: false, text: (e as Error).message } }))
    }
  }
  return (
    <div className="grid gap-4">
      <PageHeader
        title="Notifications"
        description="Where alerts go: Email, Slack, Microsoft Teams or a webhook. Add as many channels as you need, for example one per Slack group or mailing list; Duplicate copies one so you change only what differs. IngestIQ's alert rules and Monitoring's limits send to the channels you choose there."
        actions={
          <Button onClick={() => setEditing({ mode: "new" })} disabled={editing !== null || !kinds.data}>
            <Plus /> Add channel
          </Button>
        }
      />
      {(kinds.error || channels.error) && (
        <ErrorAlert title="The notification settings can't be read" error={kinds.error ?? channels.error} />
      )}
      {kinds.data && editing && (
        <ChannelForm
          key={editing.mode === "new" ? "new" : `${editing.mode}-${editing.channel.id}`}
          kinds={kinds.data.channels}
          editing={editing}
          taken={(channels.data ?? []).map((c) => c.id)}
          onDone={(saved) => {
            setEditing(null)
            if (saved) void test(saved) // its result shows in the channel's row
          }}
        />
      )}
      <ChannelsCard
        kinds={kinds.data?.channels ?? []}
        editing={editing}
        setEditing={setEditing}
        tests={tests}
        test={test}
      />
    </div>
  )
}

// ------------------------------------------------------------ channels
function ChannelsCard({
  kinds,
  editing,
  setEditing,
  tests,
  test,
}: {
  kinds: ChannelKind[]
  editing: Editing | null
  setEditing: (e: Editing) => void
  tests: Record<string, TestResult>
  test: (id: string) => void
}) {
  const channels = useChannels()
  const remove = useNotifyMutation((id: string) => api.deleteChannel(id))
  const labelOf = (k: string) => kinds.find((c) => c.kind === k)?.label ?? k

  return (
    <Card>
      <CardHeader>
        <CardTitle className="flex items-center gap-2 text-base">
          <Send className="text-primary size-4" /> Channels
        </CardTitle>
      </CardHeader>
      <CardContent>
        {channels.isLoading ? (
          <Skeleton className="h-16" />
        ) : !channels.data?.length ? (
          <p className="text-muted-foreground text-sm">
            No channels yet: alerts are only recorded. Add an Email, Slack, Microsoft Teams or webhook channel; webhook
            URLs and passwords stay on the Prooflix server.
          </p>
        ) : (
          <div className="overflow-x-auto">
            <Table>
              <TableHeader>
                <TableRow>
                  <TableHead>Channel</TableHead>
                  <TableHead>Type</TableHead>
                  <TableHead>Sends to</TableHead>
                  <TableHead className="hidden lg:table-cell">Used by</TableHead>
                  <TableHead>Test</TableHead>
                  <TableHead className="w-0" />
                </TableRow>
              </TableHeader>
              <TableBody>
                {channels.data.map((c) => {
                  const Icon = ICONS[c.kind]
                  const t = tests[c.id]
                  return (
                    <TableRow key={c.id}>
                      <TableCell>
                        <div className="font-medium">{c.name}</div>
                        <div className="text-muted-foreground font-mono text-xs">{c.id}</div>
                      </TableCell>
                      <TableCell>
                        <span className="flex items-center gap-2">
                          <Icon className="size-4" /> {labelOf(c.kind)}
                        </span>
                      </TableCell>
                      <TableCell className="text-muted-foreground max-w-72 text-xs break-all whitespace-normal">
                        {c.kind === "email"
                          ? c.config.recipients
                          : c.kind === "webhook"
                            ? "a webhook URL"
                            : `a ${labelOf(c.kind)} webhook`}
                      </TableCell>
                      <TableCell className="text-muted-foreground hidden max-w-56 text-xs whitespace-normal lg:table-cell">
                        {c.used_by.length ? c.used_by.join(", ") : "nothing yet"}
                      </TableCell>
                      <TableCell className="max-w-72 text-xs whitespace-normal">
                        {t === "pending" ? (
                          <Loader2 className="size-4 animate-spin" />
                        ) : t ? (
                          <div className="grid justify-items-start gap-1">
                            <span
                              className={cn(
                                "flex items-start gap-1",
                                t.ok ? "text-status-succeeded" : "text-destructive",
                              )}
                            >
                              {t.ok ? (
                                <CheckCircle2 className="size-4 shrink-0" />
                              ) : (
                                <XCircle className="size-4 shrink-0" />
                              )}
                              {t.ok ? t.text : `Test failed: ${t.text}`}
                            </span>
                            <Button size="sm" variant="ghost" className="h-7 px-2" onClick={() => test(c.id)}>
                              <Send /> Test again
                            </Button>
                          </div>
                        ) : (
                          <Button size="sm" variant="outline" onClick={() => test(c.id)}>
                            <Send /> Test
                          </Button>
                        )}
                      </TableCell>
                      <TableCell>
                        <div className="flex justify-end gap-1">
                          <Button
                            size="icon"
                            variant="ghost"
                            title="Duplicate"
                            aria-label={`Duplicate ${c.name}`}
                            disabled={editing !== null}
                            onClick={() => setEditing({ mode: "copy", channel: c })}
                          >
                            <Copy />
                          </Button>
                          <Button
                            size="icon"
                            variant="ghost"
                            title="Edit"
                            aria-label={`Edit ${c.name}`}
                            disabled={editing !== null}
                            onClick={() => setEditing({ mode: "edit", channel: c })}
                          >
                            <Pencil />
                          </Button>
                          <Button
                            size="icon"
                            variant="ghost"
                            title={c.used_by.length ? `Used by ${c.used_by.join(", ")}` : "Delete"}
                            aria-label={`Delete ${c.name}`}
                            disabled={c.used_by.length > 0 || remove.isPending}
                            onClick={() => window.confirm(`Delete the channel ${c.name}?`) && remove.mutate(c.id)}
                          >
                            <Trash2 />
                          </Button>
                        </div>
                      </TableCell>
                    </TableRow>
                  )
                })}
              </TableBody>
            </Table>
          </div>
        )}
        {remove.error && <ErrorAlert title="Not deleted" error={remove.error} />}
      </CardContent>
    </Card>
  )
}

/** A free id near the one given: ops-slack → ops-slack-2, -3, … */
function nextId(id: string, taken: string[]) {
  const base = id.replace(/-\d+$/, "")
  for (let n = 2; ; n++) if (!taken.includes(`${base}-${n}`)) return `${base}-${n}`
}

function ChannelForm({
  kinds,
  editing,
  taken,
  onDone,
}: {
  kinds: ChannelKind[]
  editing: Editing
  taken: string[]
  onDone: (saved: string | null) => void
}) {
  const source = editing.mode === "new" ? null : editing.channel
  const [kind, setKind] = useState<ChannelKind["kind"]>(source?.kind ?? "email")
  const [id, setId] = useState(editing.mode === "edit" ? editing.channel.id : source ? nextId(source.id, taken) : "")
  const [name, setName] = useState(editing.mode === "copy" ? `${editing.channel.name} (copy)` : (source?.name ?? ""))
  const [config, setConfig] = useState<Record<string, string>>(source?.config ?? DEFAULTS.email ?? {})
  const spec = kinds.find((k) => k.kind === kind)!
  const save = useNotifyMutation(() =>
    api.saveChannel(id, { kind, name, config, ...(editing.mode === "copy" ? { copy_from: editing.channel.id } : {}) }),
  )
  const idTaken = editing.mode !== "edit" && taken.includes(id)
  const missing = !id || idTaken || spec.fields.some((f) => f.required && !(config[f.key] ?? "").trim())
  const title =
    editing.mode === "new"
      ? "New channel"
      : editing.mode === "copy"
        ? `Duplicate ${editing.channel.name}`
        : `Edit ${editing.channel.name}`

  return (
    <Card>
      <CardHeader>
        <CardTitle className="text-base">{title}</CardTitle>
        {editing.mode === "copy" && (
          <p className="text-muted-foreground text-sm">
            A copy of {editing.channel.name}: change what differs, such as the mailing list or the webhook URL. Secrets
            left as ******** keep the copied value.
          </p>
        )}
      </CardHeader>
      <CardContent className="grid gap-4 text-sm">
        <div role="radiogroup" aria-label="Channel type" className="flex flex-wrap gap-1.5">
          {kinds.map((k) => {
            const Icon = ICONS[k.kind]
            return (
              <button
                key={k.kind}
                type="button"
                role="radio"
                aria-checked={k.kind === kind}
                disabled={!!source && source.kind !== k.kind}
                onClick={() => {
                  setKind(k.kind)
                  setConfig(DEFAULTS[k.kind] ?? {})
                }}
                className={cn(
                  "flex items-center gap-2 rounded-md border px-3 py-1.5 text-sm disabled:opacity-40",
                  k.kind === kind
                    ? "border-primary bg-primary text-primary-foreground"
                    : "text-muted-foreground hover:bg-accent",
                )}
              >
                <Icon className="size-4" /> {k.label}
              </button>
            )
          })}
        </div>
        <div className="flex flex-wrap items-start gap-4">
          <Field label="Id">
            <Input
              className="w-44 font-mono"
              value={id}
              disabled={editing.mode === "edit"}
              aria-invalid={idTaken}
              onChange={(e) => setId(e.target.value.toLowerCase())}
              suggestion={`ops-${kind}`}
            />
            {idTaken && <span className="text-destructive text-xs">There is a channel {id} already</span>}
          </Field>
          <Field label="Name">
            <Input
              className="w-56"
              value={name}
              onChange={(e) => setName(e.target.value)}
              suggestion={NAME_SUGGESTION[kind]}
            />
          </Field>
          {spec.fields.map((f) => {
            const help = kind === "email" ? EMAIL_HELP[f.key] : undefined
            return (
              <Field key={f.key} label={(help?.label ?? f.label) + (f.required ? "" : " (optional)")} hint={help?.hint}>
                {f.key === "security" ? (
                  <select
                    className={cn(selectClass, "w-36")}
                    value={config[f.key] ?? "starttls"}
                    onChange={(e) => setConfig((c) => ({ ...c, [f.key]: e.target.value }))}
                  >
                    <option value="starttls">STARTTLS</option>
                    <option value="ssl">SSL/TLS</option>
                    <option value="none">None</option>
                  </select>
                ) : (
                  <Input
                    type={f.secret ? "password" : f.key === "smtp_port" ? "number" : "text"}
                    autoComplete={f.secret ? "new-password" : "off"}
                    className={
                      f.key === "smtp_port"
                        ? "w-24"
                        : f.key === "url" || f.key === "recipients"
                          ? "w-96 max-w-full"
                          : "w-56"
                    }
                    value={config[f.key] ?? ""}
                    onFocus={(e) => f.secret && e.target.value === MASK && e.target.select()}
                    onChange={(e) => setConfig((c) => ({ ...c, [f.key]: e.target.value }))}
                    suggestion={f.secret && f.key !== "url" ? undefined : suggestionFor(kind, f.key, config)}
                  />
                )}
              </Field>
            )
          })}
        </div>
        {save.error && <ErrorAlert title="Not saved" error={save.error} />}
        <div className="flex items-center gap-2">
          <Button
            onClick={() => save.mutate(undefined, { onSuccess: () => onDone(id) })}
            disabled={save.isPending || missing}
          >
            {save.isPending ? <Loader2 className="animate-spin" /> : <Save />} Save
          </Button>
          <Button variant="ghost" onClick={() => onDone(null)}>
            Cancel
          </Button>
          <span className="text-muted-foreground text-xs">
            After saving, a test alert is sent and its result shows in the list; the channel is saved either way.
          </span>
        </div>
      </CardContent>
    </Card>
  )
}

function Field({ label, hint, children }: { label: string; hint?: string; children: React.ReactNode }) {
  return (
    <label className="flex flex-col gap-1.5">
      <span className="text-sm font-medium">{label}</span>
      {children}
      {hint && <span className="text-muted-foreground max-w-56 text-xs">{hint}</span>}
    </label>
  )
}
