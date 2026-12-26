import { useEffect, useRef, useState, useSyncExternalStore } from "react"
import {
  Check,
  ChevronRight,
  LayoutDashboard,
  ListTree,
  Loader2,
  RotateCcw,
  SendHorizontal,
  ShieldCheck,
  Sparkles,
  Square,
  Wrench,
  X,
} from "lucide-react"
import { Link, useLocation, useNavigate } from "react-router"
import { useQueryClient } from "@tanstack/react-query"

import { AiAssistHeader, AiAssistSlot, ScreenErrorOffer, useAiAssistDock } from "@prooflix/ui/ai-assist/dock"
import { AiAssistIcon } from "@prooflix/ui/ai-assist/icon"
import { useAuthStatus } from "@prooflix/ui/auth/api"
import { DataChart } from "@prooflix/ui/app/data-chart"
import { ErrorAlert } from "@prooflix/ui/app/error-alert"
import { useCurrentSection } from "@prooflix/ui/app/sections"
import { productHref } from "@prooflix/ui/lib/products"
import { Button } from "@prooflix/ui/components/ui/button"
import { Card } from "@prooflix/ui/components/ui/card"
import { Textarea } from "@prooflix/ui/components/ui/textarea"
import { groupSet, measuredSet } from "@/components/app-widgets"
import { api, useAssist, useObjectTypes } from "@/lib/api"
import type {
  AppChartKind,
  AppWidget,
  AssistChart,
  AssistProposal,
  AssistQuery,
  AssistSource,
  ObjectSetDef,
  PublishedType,
  SetFilter,
} from "@/lib/types"

interface Turn {
  question: string
  answer: string
  proposals: (AssistProposal & { state?: "applied" | "dismissed" | "failed"; error?: string })[]
  charts: AssistChart[]
  sources: AssistSource[]
  model: string
  calls: number
}

// the conversation outlives the panel (it is unmounted for a screen the user has no access to)
let turns: Turn[] = []
const listeners = new Set<() => void>()
const store = {
  get: () => turns,
  set: (next: Turn[]) => {
    turns = next
    listeners.forEach((l) => l())
  },
  subscribe: (l: () => void) => {
    listeners.add(l)
    return () => listeners.delete(l)
  },
}

/**
 * `[[Customer:10442|Dana Cohen]]` in an answer becomes a link to that object; `[Q1]`, a source the answer cites,
 * opens the objects behind that number
 */
const OBJECT_REF = /\[\[([A-Za-z][A-Za-z0-9_]*):([^|\]]+)\|([^\]]+)\]\]|\[(Q\d{1,2})\]/g

/** **bold** in a line of an answer */
function Bold({ text }: { text: string }) {
  return text.split(/\*\*(.+?)\*\*/g).map((s, i) => (i % 2 ? <strong key={i}>{s}</strong> : s))
}

/** One line of an answer: bold, object links and cited sources */
function Inline({ text, onCite }: { text: string; onCite?: (id: string) => void }) {
  const parts: React.ReactNode[] = []
  let last = 0
  for (const m of text.matchAll(OBJECT_REF)) {
    parts.push(<Bold key={`t${m.index}`} text={text.slice(last, m.index)} />)
    const [, type, key, label, source] = m
    if (source) {
      parts.push(
        onCite ? (
          <button
            key={m.index}
            type="button"
            onClick={() => onCite(source)}
            title={`See the objects behind this number (${source})`}
            className="mx-0.5 inline-flex h-4 items-center rounded bg-violet-500/15 px-1 align-[1px] text-[10px] font-semibold text-violet-700 hover:bg-violet-500/25 dark:text-violet-300"
          >
            {source}
          </button>
        ) : (
          <span key={m.index}>[{source}]</span>
        ),
      )
      last = m.index + m[0].length
      continue
    }
    parts.push(
      <Link
        key={m.index}
        to={`/objects/${encodeURIComponent(type)}/${encodeURIComponent(key)}`}
        className="text-primary font-medium underline-offset-2 hover:underline"
      >
        {label}
      </Link>,
    )
    last = m.index + m[0].length
  }
  parts.push(<Bold key="end" text={text.slice(last)} />)
  return parts
}

/** An answer: paragraphs and "- " bullet lists, with bold and object links (Claude writes light Markdown) */
function AnswerText({ text, onCite }: { text: string; onCite?: (id: string) => void }) {
  const blocks: React.ReactNode[] = []
  let items: string[] = []
  let para: string[] = []
  const flush = () => {
    if (para.length)
      blocks.push(
        <p key={blocks.length} className="whitespace-pre-wrap">
          <Inline text={para.join("\n")} onCite={onCite} />
        </p>,
      )
    if (items.length)
      blocks.push(
        <ul key={blocks.length} className="list-disc space-y-0.5 pl-5">
          {items.map((it, i) => (
            <li key={i}>
              <Inline text={it} onCite={onCite} />
            </li>
          ))}
        </ul>,
      )
    para = []
    items = []
  }
  for (const line of text.split("\n")) {
    const bullet = line.match(/^\s*[-*•]\s+(.*)$/)
    if (bullet) {
      if (para.length) flush() // the paragraph before the list
      items.push(bullet[1])
    } else if (!line.trim()) flush()
    else {
      if (items.length) flush()
      para.push(line)
    }
  }
  flush()
  return <div className="grid gap-2">{blocks}</div>
}

const OP_WORDS: Record<SetFilter["op"], string> = {
  eq: "is",
  ne: "is not",
  contains: "contains",
  gt: ">",
  gte: "≥",
  lt: "<",
  lte: "≤",
  in: "is one of",
  is_null: "is empty",
  not_null: "has a value",
}

/** Filters in words: "balance > 20000 and city is Haifa" */
export const filterWords = (fs: SetFilter[]) =>
  fs
    .map((f) =>
      f.op === "is_null" || f.op === "not_null"
        ? `${f.property} ${OP_WORDS[f.op]}`
        : `${f.property} ${OP_WORDS[f.op]} ${Array.isArray(f.value) ? f.value.join(", ") : String(f.value ?? "")}`,
    )
    .join(" and ")

/** An object set in words: "Customer where city is Haifa → accounts where balance > 20000" */
export function setWords(set: ObjectSetDef) {
  const head = set.filters.length ? `${set.type} where ${filterWords(set.filters)}` : `every ${set.type}`
  return [
    head,
    ...set.steps.map((s) => (s.filters.length ? `${s.link} where ${filterWords(s.filters)}` : s.link)),
  ].join(" → ")
}

/** What a query measured, in words: "sum of balance per Customer.city" */
function measureWords(q: AssistQuery) {
  const what =
    q.label || q.measure || (q.metric && q.metric !== "count" ? `${q.metric} of ${q.property}` : `count of ${q.type}`)
  const per = q.group_by ? ` per ${q.group_by}${q.bucket && q.bucket !== "none" ? ` (${q.bucket})` : ""}` : ""
  const split = q.split_by ? `, split by ${q.split_by}` : ""
  return `${what}${per}${split}`
}

const STUDIO_KIND: Record<string, AppChartKind> = {
  bar: "bar",
  stacked_bar: "bar",
  horizontal_bar: "horizontal_bar",
  line: "line",
  area: "area",
  pie: "pie",
  donut: "donut",
}

/** A chart AI Assist drew, as a Studio widget: a chart per group, or a number for one total */
function studioWidget(c: AssistChart, q: AssistQuery): AppWidget {
  const base = {
    id: "w1",
    title: c.title || measureWords(q),
    set: q.set,
    measure: q.measure ?? "",
    metric: q.measure ? ("count" as const) : (q.metric ?? "count"),
    property: q.measure ? "" : (q.property ?? ""),
  }
  if (!q.group_by) return { ...base, kind: "metric", layout: { x: 0, y: 0, w: 4, h: 3 } }
  return {
    ...base,
    kind: "chart",
    layout: { x: 0, y: 0, w: 8, h: 8 },
    chart: STUDIO_KIND[c.kind ?? "bar"] ?? "bar",
    group_by: q.group_by,
    bucket: q.bucket ?? "none",
    limit: Math.max(5, Math.min(50, c.labels.length + (c.more ?? 0))),
  }
}

/**
 * AI Assist on every InsightIQ screen (the router puts it there): questions about objects, answered by Claude with
 * tools that read the Object API as the signed-in user. Only types an admin opened to AI Assist are used, sensitive values are
 * never sent, and actions are only proposed: the user applies them here.
 */
/** Properties worth counting by: categories, not keys or amounts (most types say only "auto", so by name). */
const GROUP_BY = /^(city|country|region|state|segment|status|type|category|currency|channel|kind|account_type)$/

/**
 * Questions about the user's own objects, offered as quick links: from the types open to AI Assist, their links
 * between them and a category property; on an object's page, about that object.
 */
export function dataSuggestions(open: PublishedType[], object?: { type: string; pk: string }): string[] {
  const names = new Set(open.map((t) => t.api_name))
  if (object) {
    const t = open.find((x) => x.api_name === object.type)
    if (!t) return []
    const link = t.all_links.find((l) => l.many && names.has(l.target))
    return [
      `Summarize this ${t.api_name}.`,
      ...(link ? [`List this ${t.api_name}'s ${link.name}.`] : []),
      `What stands out about this ${t.api_name}?`,
    ]
  }
  const out: string[] = []
  const linked = open.find((t) => t.all_links.some((l) => l.many && names.has(l.target)))
  if (linked) {
    const l = linked.all_links.find((x) => x.many && names.has(x.target))!
    out.push(`Which ${linked.api_name} has the most ${l.name}?`)
  }
  for (const t of open) {
    const p = t.properties.find(
      (x) => !x.sensitive && x.api_name !== t.primary_key && x.api_name !== t.title && GROUP_BY.test(x.api_name),
    )
    if (p) {
      out.push(`Show ${t.api_name} objects per ${(p.label || p.api_name).replace(/_/g, " ")} as a pie chart.`)
      break
    }
  }
  const other = open.find((t) => t !== linked) ?? open[0]
  if (other) out.push(`How many ${other.api_name} objects are there?`)
  return out.slice(0, 3)
}

export function ObjectAssistPanel({ object }: { object?: { type: string; pk: string } }) {
  const section = useCurrentSection()
  const { pathname } = useLocation()
  const screen = section ? `${section.label} (${pathname})` : pathname
  // what the user is looking at, so "this customer" or "this screen" means something
  const context = object ? `the ${object.type} object with key ${object.pk}` : screen
  const dock = useAiAssistDock()
  const ready = dock.ready
  const types = useObjectTypes()
  const open = (types.data ?? []).filter((t) => t.ai)
  const suggestions = dataSuggestions(open, object)
  const ask = useAssist()
  const qc = useQueryClient()
  const navigate = useNavigate()
  const auth = useAuthStatus()
  const byName = new Map((types.data ?? []).map((t) => [t.api_name, t]))
  // Save to Studio: for users with the Studio tab
  const canStudio = !!auth.data && (!auth.data.enabled || !!auth.data.user?.visible_tabs.includes("apps"))
  const seeObjects = (set: ObjectSetDef) => navigate("/objects/sets", { state: { set } })
  const openSource = (q: AssistQuery) => seeObjects(measuredSet(q.set, q.measure, byName))
  const [saving, setSaving] = useState<string | null>(null)
  const [saveError, setSaveError] = useState<{ id: string; error: string } | null>(null)
  const saveToStudio = async (c: AssistChart, q: AssistQuery, question: string) => {
    setSaving(c.id)
    setSaveError(null)
    try {
      const app = await api.createApp({
        name: (c.title || measureWords(q)).slice(0, 100),
        description: `From AI Assist: ${question}`.slice(0, 500),
        shared: false,
        app: { widgets: [studioWidget(c, q)] },
      })
      void qc.invalidateQueries({ queryKey: ["ontology", "apps"] })
      navigate(`/studio/${app.id}/edit`)
    } catch (e) {
      setSaveError({ id: c.id, error: e instanceof Error ? e.message : String(e) })
    } finally {
      setSaving(null)
    }
  }
  const history = useSyncExternalStore(store.subscribe, store.get)
  const [question, setQuestion] = useState("")
  const end = useRef<HTMLDivElement>(null)
  const asking = useRef<AbortController | null>(null)
  const [stopped, setStopped] = useState<string | null>(null)
  // Stop: the request is aborted (the server notices and stops asking Claude); the question stays to edit
  const stop = () => {
    if (!asking.current) return
    const q = asking.current
    asking.current = null
    q.abort()
    ask.reset()
    setStopped("Stopped. Edit the question or ask again.")
  }
  useEffect(() => () => asking.current?.abort(), []) // leaving InsightIQ stops the question too

  useEffect(() => {
    if (history.length || ask.isPending) end.current?.scrollIntoView({ block: "nearest", behavior: "smooth" })
  }, [history.length, ask.isPending])

  const send = (text: string) => {
    const q = text.trim()
    if (!q || ask.isPending) return
    const full = `(On screen: ${context})\n${q}`
    const controller = new AbortController()
    asking.current = controller
    setStopped(null)
    ask.mutate(
      {
        question: full,
        turns: history.map((t) => ({ question: t.question, answer: t.answer })),
        signal: controller.signal,
      },
      {
        onSettled: () => {
          if (asking.current === controller) asking.current = null
        },
        onSuccess: (r) => {
          if (controller.signal.aborted) return
          store.set([
            ...store.get(),
            {
              question: q,
              answer: r.answer,
              proposals: r.proposals,
              charts: r.charts ?? [],
              sources: r.sources ?? [],
              model: r.model,
              calls: r.tool_calls,
            },
          ])
          setQuestion("")
        },
      },
    )
  }

  // a question typed in the top bar's "Ask AI Assist…" box is answered here
  const { takeQuestions, question: topQuestion, consumeQuestion } = dock
  const canAnswer = ready && open.length > 0
  useEffect(() => (canAnswer ? takeQuestions() : undefined), [canAnswer, takeQuestions])
  const sendRef = useRef(send)
  sendRef.current = send
  useEffect(() => {
    if (!topQuestion || !canAnswer || ask.isPending) return
    consumeQuestion(topQuestion.id)
    sendRef.current(topQuestion.text)
  }, [topQuestion, canAnswer, ask.isPending, consumeQuestion])

  const mark = (turn: number, id: string, change: Partial<Turn["proposals"][number]>) =>
    store.set(
      store
        .get()
        .map((t, i) =>
          i === turn ? { ...t, proposals: t.proposals.map((p) => (p.id === id ? { ...p, ...change } : p)) } : t,
        ),
    )
  const [applying, setApplying] = useState<string | null>(null)
  const apply = async (turn: number, p: AssistProposal) => {
    setApplying(p.id)
    try {
      await api.runAction(p.type, p.key, p.action, p.values, p.reason)
      mark(turn, p.id, { state: "applied", error: undefined })
      void qc.invalidateQueries({ queryKey: ["ontology", "objects"] })
    } catch (e) {
      mark(turn, p.id, { state: "failed", error: e instanceof Error ? e.message : String(e) })
    } finally {
      setApplying(null)
    }
  }

  // the user can't read objects (a Studio-only account): leave the dock to the general chat
  if (types.error && !types.data) return null
  return (
    <AiAssistSlot>
      {/* overflow-clip (not -hidden): clips to the corners without becoming the scroller, so the question box
          below stays pinned to the bottom of the dock's scrolling area */}
      <Card aria-label="AI Assist" className="flex flex-[1_0_auto] flex-col gap-0 overflow-clip py-0">
        <AiAssistHeader onClose={() => dock.setOpen(false)} />
        <div className="flex flex-1 flex-col gap-4 p-3 text-sm">
          {ready && <ScreenErrorOffer page={screen} />}
          {!ready ? (
            <div className="grid gap-2">
              <p>AI Assist answers questions about your objects, but it isn't set up yet.</p>
              {dock.canSetUp ? (
                <Button asChild size="sm" className="justify-self-start">
                  <a href={productHref("settings", "/ai-assist")}>
                    <AiAssistIcon /> Set up AI Assist
                  </a>
                </Button>
              ) : (
                <p className="text-muted-foreground text-xs">
                  Ask an admin to add a Claude account in Settings & Management (AI Assist).
                </p>
              )}
            </div>
          ) : types.isPending ? (
            <p className="text-muted-foreground flex items-center gap-2">
              <Loader2 className="size-4 animate-spin" /> Loading…
            </p>
          ) : !open.length ? (
            <div className="text-muted-foreground grid gap-2">
              <p>No object type you see is open to AI Assist yet.</p>
              <p className="text-xs">
                An admin opens a type in the Object Model: edit the type, step Access, "Open to AI Assist".
              </p>
            </div>
          ) : (
            <>
              <div className="grid flex-1 content-start gap-4">
                {!history.length && !ask.isPending && (
                  <div className="text-muted-foreground grid gap-2">
                    <p>
                      Ask about your objects, for example "which customers in Haifa have accounts over 20,000?", or ask
                      for a chart ("accounts per type as a pie chart"). AI Assist can propose an action; nothing changes
                      until you apply it.
                    </p>
                    <p className="text-xs">Types it uses: {open.map((t) => t.api_name).join(", ")}.</p>
                    {suggestions.length > 0 && (
                      <div className="grid gap-1.5" aria-label="Suggested questions">
                        <p className="text-xs font-medium">Try asking</p>
                        {suggestions.map((q) => (
                          <button
                            key={q}
                            type="button"
                            onClick={() => send(q)}
                            className="text-foreground hover:bg-muted focus-visible:ring-ring/50 flex items-start gap-2 rounded-md border px-2.5 py-1.5 text-left text-sm outline-none focus-visible:ring-[3px]"
                          >
                            <Sparkles className="text-primary mt-0.5 size-3.5 shrink-0" />
                            {q}
                          </button>
                        ))}
                      </div>
                    )}
                  </div>
                )}
                {history.map((t, i) => (
                  <div key={i} className="grid gap-2">
                    <p className="bg-muted justify-self-end rounded-lg px-3 py-2 whitespace-pre-wrap">{t.question}</p>
                    <AnswerText
                      text={t.answer}
                      onCite={(id) => {
                        const src = t.sources.find((x) => x.id === id)
                        if (src) openSource(src)
                      }}
                    />
                    {t.charts.map((c) => {
                      const q = c.query
                      return (
                        <div key={c.id} className="grid gap-1.5">
                          <DataChart
                            data={c}
                            onSelect={
                              q &&
                              ((label) =>
                                seeObjects(
                                  groupSet(
                                    { ...q, bucket: q.bucket ?? "none", group_by: q.group_by ?? "" },
                                    q.set,
                                    label,
                                    byName,
                                  ),
                                ))
                            }
                          />
                          {q && (
                            <div className="flex flex-wrap items-center gap-2">
                              <Button size="sm" variant="outline" className="h-7 text-xs" onClick={() => openSource(q)}>
                                <ListTree /> See the objects
                              </Button>
                              {canStudio && (
                                <Button
                                  size="sm"
                                  variant="outline"
                                  className="h-7 text-xs"
                                  loading={saving === c.id}
                                  onClick={() => void saveToStudio(c, q, t.question)}
                                >
                                  <LayoutDashboard /> Save to Studio
                                </Button>
                              )}
                              <span className="text-muted-foreground text-xs">Click a bar for its objects.</span>
                            </div>
                          )}
                          {saveError?.id === c.id && <p className="text-destructive text-xs">{saveError.error}</p>}
                        </div>
                      )
                    })}
                    {t.sources.length > 0 && (
                      <details className="group rounded-md border px-2.5 py-1.5 text-xs">
                        <summary className="text-muted-foreground flex cursor-pointer list-none items-center gap-1.5 select-none">
                          <ChevronRight className="size-3.5 transition-transform group-open:rotate-90" />
                          How this was found: {t.sources.length} {t.sources.length === 1 ? "query" : "queries"}
                        </summary>
                        <ul className="mt-2 grid gap-2" aria-label="Sources">
                          {t.sources.map((src) => (
                            <li key={src.id} className="flex items-start gap-2">
                              <span className="mt-0.5 rounded bg-violet-500/15 px-1 text-[10px] font-semibold text-violet-700 dark:text-violet-300">
                                {src.id}
                              </span>
                              <div className="min-w-0 flex-1">
                                <p className="break-words">{setWords(src.set)}</p>
                                <p className="text-muted-foreground">
                                  {src.kind === "set"
                                    ? `${(src.count ?? 0).toLocaleString()} ${src.type} ${src.count === 1 ? "object" : "objects"}`
                                    : measureWords(src)}
                                </p>
                              </div>
                              <button
                                type="button"
                                onClick={() => openSource(src)}
                                className="text-primary shrink-0 hover:underline"
                              >
                                See the objects
                              </button>
                            </li>
                          ))}
                        </ul>
                      </details>
                    )}
                    {t.proposals.map((p) => (
                      <Card key={p.id} className="gap-2 px-3 py-2.5" aria-label={`Proposed action ${p.label}`}>
                        <div className="flex items-center gap-2">
                          <Wrench className="text-muted-foreground size-4" />
                          <span className="font-medium">{p.label}</span>
                          <span className="text-muted-foreground">on</span>
                          <Link
                            to={`/objects/${encodeURIComponent(p.type)}/${encodeURIComponent(p.key)}`}
                            className="text-primary truncate font-medium hover:underline"
                          >
                            {p.title ?? p.key}
                          </Link>
                        </div>
                        <ul className="text-xs">
                          {Object.entries(p.values).map(([k, v]) => (
                            <li key={k}>
                              <span className="text-muted-foreground">{k}</span> → {String(v ?? "")}
                            </li>
                          ))}
                        </ul>
                        {p.reason && <p className="text-muted-foreground text-xs">{p.reason}</p>}
                        {p.state === "applied" ? (
                          <p className="flex items-center gap-1.5 text-emerald-700 dark:text-emerald-400">
                            <Check className="size-4" /> Applied
                          </p>
                        ) : p.state === "dismissed" ? (
                          <p className="text-muted-foreground text-xs">Dismissed</p>
                        ) : (
                          <>
                            {p.state === "failed" && <p className="text-destructive text-xs">{p.error}</p>}
                            <div className="flex gap-2">
                              <Button size="sm" loading={applying === p.id} onClick={() => apply(i, p)}>
                                <Check /> Apply
                              </Button>
                              <Button size="sm" variant="ghost" onClick={() => mark(i, p.id, { state: "dismissed" })}>
                                <X /> Dismiss
                              </Button>
                            </div>
                          </>
                        )}
                      </Card>
                    ))}
                    <p className="text-muted-foreground text-xs">
                      {t.model} · {t.calls} {t.calls === 1 ? "lookup" : "lookups"}
                    </p>
                  </div>
                ))}
                {ask.isPending && (
                  <p className="text-muted-foreground flex items-center gap-2">
                    <Loader2 className="size-4 animate-spin" /> AI Assist is looking at your objects…
                    <Button variant="ghost" size="sm" className="ml-auto h-6 px-2 text-xs" onClick={stop}>
                      <Square className="size-3 fill-current" /> Stop
                    </Button>
                  </p>
                )}
                {ask.error && <ErrorAlert title="AI Assist couldn't answer" error={ask.error} assist={false} />}
                {stopped && !ask.isPending && <p className="text-muted-foreground text-xs">{stopped}</p>}
                <div ref={end} />
              </div>
              <div className="bg-card sticky bottom-0 z-10 -mx-3 -mb-3 grid gap-2 border-t px-3 pt-3 pb-3 shadow-[0_24px_0_0_var(--card)]">
                <form
                  className="flex items-end gap-2"
                  onSubmit={(e) => {
                    e.preventDefault()
                    send(question)
                  }}
                >
                  <Textarea
                    aria-label="Question for AI Assist"
                    placeholder="Ask about your objects…"
                    className="min-h-10 resize-none"
                    rows={2}
                    value={question}
                    onChange={(e) => setQuestion(e.target.value)}
                    onKeyDown={(e) => {
                      if (e.key === "Escape" && ask.isPending) {
                        e.preventDefault()
                        stop()
                      } else if (e.key === "Enter" && !e.shiftKey) {
                        e.preventDefault()
                        send(question)
                      }
                    }}
                  />
                  {ask.isPending ? (
                    <Button
                      type="button"
                      size="icon"
                      variant="outline"
                      onClick={stop}
                      aria-label="Stop"
                      title="Stop (Esc)"
                      className="group relative"
                    >
                      <Loader2 className="absolute size-8! animate-spin opacity-40 group-hover:opacity-0" />
                      <Square className="fill-current" />
                    </Button>
                  ) : (
                    <Button type="submit" size="icon" disabled={!question.trim()} aria-label="Ask" title="Ask">
                      <SendHorizontal />
                    </Button>
                  )}
                </form>
                <div className="text-muted-foreground flex items-center gap-2 text-xs">
                  <ShieldCheck className="size-3.5 shrink-0" />
                  <span className="flex-1">Runs with your access. Sensitive values are never sent to Claude.</span>
                  {history.length > 0 && (
                    <Button
                      variant="ghost"
                      size="sm"
                      className="h-6 px-2 text-xs"
                      onClick={() => {
                        store.set([])
                        ask.reset()
                      }}
                    >
                      <RotateCcw className="size-3" /> New chat
                    </Button>
                  )}
                </div>
              </div>
            </>
          )}
        </div>
      </Card>
    </AiAssistSlot>
  )
}
