import { keepPreviousData, useMutation, useQuery, useQueryClient } from "@tanstack/react-query"
import { request } from "@prooflix/ui/app/request"
import { ApiError } from "@prooflix/ui/lib/api-error"

import type {
  MetricRun,
  AppAggregate,
  Automation,
  AutomationRun,
  AutomationChannel,
  AutomationDef,
  FunctionColumnValues,
  AppBucket,
  AppDef,
  AppMetric,
  AppTablePage,
  SavedApp,
  AssistReply,
  FunctionEdit,
  GuardActivityFilter,
  GuardActivityPage,
  GuardCurrent,
  FunctionModule,
  FunctionResult,
  ObjectFunction,
  McpStatus,
  McpToken,
  Proposal,
  AuditEvent,
  CheckResult,
  DatabaseStatus,
  HistoryRun,
  Layer,
  ObjectLink,
  ObjectType,
  OntologyObject,
  ExportJob,
  IndexJob,
  IndexStatus,
  Lineage,
  ObjectSetDef,
  SavedSet,
  SetResult,
  Principal,
  PublishedType,
  SearchStatus,
  SourceTable,
} from "./types"

export { ApiError } from "@prooflix/ui/lib/api-error"

const json = (body: unknown) => ({ body: JSON.stringify(body) })
const enc = encodeURIComponent

/** The tab whose routes a screen uses: a user with only Studio can't call the Objects tab's */
export type Via = "objects" | "apps"

const post = <T>(path: string, body: unknown) => request<T>(path, { method: "POST", ...json(body) })

type ObjectDetail = {
  object: OntologyObject
  layer: Layer
  table: string
  links: ObjectLink[]
  database_error?: string | null
}
type LinkedObjects = { link: ObjectLink; layer: Layer; objects: OntologyObject[]; more: boolean }
type ObjectHistory = { available: boolean; error: string | null; runs: HistoryRun[] }

export const api = {
  lineage: () => request<Lineage>("/ontology/lineage"),
  /** an action on an object, or (no pk) one that makes an object; the object after it (null once deleted) */
  act: (via: Via, type: string, pk: string | null, body: { action: string; values: object; reason: string }) =>
    via === "apps"
      ? post<{ object: OntologyObject | null }>("/ontology/apps/action", { type, key: pk, ...body })
      : pk === null
        ? post<{ object: OntologyObject | null }>(`/ontology/objects/${enc(type)}/create`, body)
        : api.runAction(type, pk, body.action, body.values as Record<string, unknown>, body.reason),
  restore: (via: Via, type: string, pk: string) =>
    via === "apps"
      ? post<ObjectDetail>("/ontology/apps/restore", { type, key: pk })
      : post<ObjectDetail>(`/ontology/objects/${enc(type)}/${enc(pk)}/restore`, {}),
  appObject: (type: string, key: string) => post<ObjectDetail>("/ontology/apps/object", { type, key }),
  appLinked: (type: string, key: string, link: string) =>
    post<LinkedObjects>("/ontology/apps/linked", { type, key, link }),
  sources: () => request<SourceTable[]>("/ontology/sources"),
  types: () =>
    request<{ types: ObjectType[]; drafts: ObjectType[]; broken: string[]; versions: Record<string, number> }>(
      "/ontology/types",
    ),
  type: (name: string) => request<{ type: ObjectType; modified: number; path: string }>(`/ontology/types/${enc(name)}`),
  unpublish: (name: string) => request<void>(`/ontology/types/${enc(name)}`, { method: "DELETE" }),
  draft: (name: string) => request<{ type: ObjectType; modified: number }>(`/ontology/drafts/${enc(name)}`),
  saveDraft: (name: string, type: ObjectType, modified: number | null) =>
    request<{ type: ObjectType; modified: number }>(`/ontology/drafts/${enc(name)}`, {
      method: "PUT",
      ...json({ type, modified }),
    }),
  deleteDraft: (name: string) => request<void>(`/ontology/drafts/${enc(name)}`, { method: "DELETE" }),
  /** the wizard's Run on one metric: its value over every object now (the type as it is being edited) */
  runMetric: (type: ObjectType, metric: string) =>
    request<MetricRun>("/ontology/metrics/run", { method: "POST", ...json({ type, metric }) }),
  check: (type: ObjectType, steps?: string[]) =>
    request<CheckResult>("/ontology/check", { method: "POST", ...json(steps ? { type, steps } : { type }) }),
  preview: (type: ObjectType, limit = 5, asUser?: string) =>
    request<{ sql: string; visible: boolean; objects: OntologyObject[] }>("/ontology/preview", {
      method: "POST",
      ...json({ type, limit, as_user: asUser || null }),
    }),
  principals: () => request<Principal[]>("/ontology/principals"),
  versions: (name: string) =>
    request<{ version: number; by: string | null; at: string }[]>(`/ontology/types/${enc(name)}/versions`),
  audit: (params: { event?: string; type?: string; user?: string }) =>
    request<AuditEvent[]>(
      `/ontology/audit?${new URLSearchParams(Object.entries(params).filter(([, v]) => v) as [string, string][])}`,
    ),
  objectsStatus: () =>
    request<{ database: DatabaseStatus; search: SearchStatus; admin: boolean }>("/ontology/objects/status"),
  indexStatus: () => request<IndexStatus>("/ontology/index"),
  /** full: from scratch; else only the table's new Delta versions */
  rebuildIndex: (name: string, full = false) =>
    request<IndexJob>(`/ontology/index/${enc(name)}/rebuild${full ? "?full=true" : ""}`, { method: "POST" }),
  /** full: every index from scratch; else only the tables' new Delta versions */
  rebuildAllIndexes: (full = false) =>
    request<{ queued: string[]; full: boolean }>(`/ontology/index/rebuild${full ? "?full=true" : ""}`, {
      method: "POST",
    }),
  runSet: (set: ObjectSetDef, offset = 0) =>
    request<SetResult>("/ontology/sets/run", { method: "POST", ...json({ set, limit: 50, offset }) }),
  sets: () => request<{ available: boolean; sets: SavedSet[] }>("/ontology/sets"),
  createSet: (body: { name: string; description: string; shared: boolean; set: ObjectSetDef }) =>
    request<SavedSet>("/ontology/sets", { method: "POST", ...json(body) }),
  updateSet: (id: number, body: { name: string; description: string; shared: boolean; set: ObjectSetDef }) =>
    request<SavedSet>(`/ontology/sets/${id}`, { method: "PUT", ...json(body) }),
  deleteSet: (id: number) => request<void>(`/ontology/sets/${id}`, { method: "DELETE" }),
  startExport: (set: ObjectSetDef, format: "csv" | "parquet", name: string) =>
    request<ExportJob>("/ontology/exports", { method: "POST", ...json({ set, format, name }) }),
  exports: () => request<ExportJob[]>("/ontology/exports"),
  deleteExport: (id: string) => request<void>(`/ontology/exports/${id}`, { method: "DELETE" }),
  cancelIndex: (name: string) =>
    request<{ cancelled: boolean }>(`/ontology/index/${enc(name)}/cancel`, { method: "POST" }),
  suggest: (q: string) =>
    request<{ type: string; pk: string; title: string }[]>(`/ontology/objects/suggest?${new URLSearchParams({ q })}`),
  runAction: (type: string, pk: string, action: string, values: Record<string, unknown>, reason: string) =>
    request<{ object: OntologyObject | null }>(`/ontology/objects/${enc(type)}/${enc(pk)}/actions/${enc(action)}`, {
      method: "POST",
      ...json({ values, reason }),
    }),
  history: (type: string, pk: string, via: Via = "objects") =>
    via === "apps"
      ? post<ObjectHistory>("/ontology/apps/history", { type, key: pk })
      : request<ObjectHistory>(`/ontology/objects/${enc(type)}/${enc(pk)}/history`),
  publish: (type: ObjectType, modified: number | null) =>
    request<{ type: ObjectType; modified: number; path: string }>("/ontology/publish", {
      method: "POST",
      ...json({ type, modified }),
    }),

  assist: (question: string, turns: { question: string; answer: string }[], signal?: AbortSignal) =>
    request<AssistReply>("/ontology/objects/assist", { method: "POST", ...json({ question, turns }), signal }),
  proposals: () =>
    request<{ available: boolean; error: string | null; proposals: Proposal[] }>("/ontology/objects/proposals"),
  applyProposal: (id: string) =>
    request<{ proposal: Proposal; object: OntologyObject }>(`/ontology/objects/proposals/${enc(id)}/apply`, {
      method: "POST",
    }),
  dismissProposal: (id: string) =>
    request<{ proposal: Proposal }>(`/ontology/objects/proposals/${enc(id)}/dismiss`, { method: "POST" }),
  functions: () =>
    request<{ available: boolean; admin: boolean; modules: FunctionModule[]; folder: string }>("/ontology/functions"),
  functionModule: (module: string) =>
    request<{ module: string; code: string | null; sha: string | null; published_code: string | null }>(
      `/ontology/functions/${enc(module)}`,
    ),
  functionTemplate: (type: string) =>
    request<{ code: string }>(`/ontology/functions-template?${new URLSearchParams({ type })}`),
  saveFunctionModule: (module: string, body: { code: string; base: string | null }) =>
    request<{ module: string; sha: string; problems: string[]; functions: ObjectFunction[] }>(
      `/ontology/functions/${enc(module)}`,
      { method: "PUT", ...json(body) },
    ),
  /** unpublish: a published module stops running first */
  deleteFunctionModule: (module: string, base: string, unpublish = false) =>
    request<{ deleted: boolean }>(
      `/ontology/functions/${enc(module)}?${new URLSearchParams({ base, unpublish: String(unpublish) })}`,
      { method: "DELETE" },
    ),
  testFunction: (module: string, body: { function: string; key: string; params: Record<string, unknown> }) =>
    request<{ kind: "read" | "action"; value?: unknown; error?: string; edits?: FunctionEdit[]; output: string }>(
      `/ontology/functions/${enc(module)}/test`,
      { method: "POST", ...json(body) },
    ),
  publishFunction: (module: string) =>
    request<{ version: number }>(`/ontology/functions/${enc(module)}/publish`, { method: "POST" }),
  unpublishFunction: (module: string) =>
    request<{ version: number }>(`/ontology/functions/${enc(module)}/publish`, { method: "DELETE" }),
  runScheduledFunction: (name: string) =>
    request<{ queued: boolean }>(`/ontology/functions/${enc(name)}/run`, { method: "POST" }),
  /** the read functions a type's tables can show as columns (via: "objects" or the Studio tab's "apps") */
  columnFunctions: (via: "objects" | "apps", type: string) =>
    request<ObjectFunction[]>(`/ontology/${via}/column-functions?${new URLSearchParams({ type })}`),
  functionColumnValues: (via: "objects" | "apps", body: { type: string; keys: string[]; functions: string[] }) =>
    request<FunctionColumnValues>(`/ontology/${via}/function-values`, { method: "POST", ...json(body) }),
  objectFunctions: (type: string, via: Via = "objects") =>
    request<ObjectFunction[]>(`/ontology/${via}/functions?${new URLSearchParams({ type })}`),
  functionValues: (type: string, pk: string) =>
    request<{ values: Record<string, FunctionResult> }>(`/ontology/objects/${enc(type)}/${enc(pk)}/functions`, {
      method: "POST",
    }),
  runFunction: (
    type: string,
    pk: string,
    name: string,
    body: { params: Record<string, unknown>; reason: string; apply: boolean },
    via: Via = "objects",
  ) =>
    via === "apps"
      ? post<{ edits: FunctionEdit[]; applied: boolean }>("/ontology/apps/function", { type, key: pk, name, ...body })
      : post<{ edits: FunctionEdit[]; applied: boolean }>(
          `/ontology/objects/${enc(type)}/${enc(pk)}/functions/${enc(name)}`,
          body,
        ),
  mcpStatus: () => request<McpStatus>("/mcp/status"),
  mcpTokens: (everyone = false) => request<McpToken[]>(`/mcp/tokens${everyone ? "?everyone=true" : ""}`),
  createMcpToken: (name: string, days: number) =>
    request<McpToken & { token: string }>("/mcp/tokens", { method: "POST", ...json({ name, days }) }),
  revokeMcpToken: (id: string) => request<void>(`/mcp/tokens/${enc(id)}`, { method: "DELETE" }),
  objectTypes: () => request<PublishedType[]>("/ontology/objects/types"),
  automations: () =>
    request<{ available: boolean; admin: boolean; automations: Automation[]; channels: AutomationChannel[] }>(
      "/ontology/automations",
    ),
  automation: (id: number) => request<Automation>(`/ontology/automations/${id}`),
  automationRuns: (id: number, offset: number, limit: number) =>
    request<{ runs: AutomationRun[]; total: number }>(
      `/ontology/automations/${id}/runs?offset=${offset}&limit=${limit}`,
    ),
  guardActivity: (filter: GuardActivityFilter, offset: number, limit: number) => {
    const given = Object.entries(filter).filter(([, v]) => v !== undefined && v !== "")
    const query = new URLSearchParams(given.map(([k, v]) => [k, String(v)]))
    return request<GuardActivityPage>(`/ontology/automations/activity?${query}&offset=${offset}&limit=${limit}`)
  },
  saveAutomation: (
    id: number | null,
    body: { name: string; description: string; enabled: boolean; automation: AutomationDef },
  ) =>
    request<Automation>(id === null ? "/ontology/automations" : `/ontology/automations/${id}`, {
      method: id === null ? "POST" : "PUT",
      ...json(body),
    }),
  deleteAutomation: (id: number) => request<void>(`/ontology/automations/${id}`, { method: "DELETE" }),
  deleteAutomationRuns: (id: number, which: { ids: number[] } | { all: true }) =>
    request<{ deleted: number }>(`/ontology/automations/${id}/runs/delete`, { method: "POST", ...json(which) }),
  checkAutomation: (id: number) =>
    request<{ queued: boolean }>(`/ontology/automations/${id}/check`, { method: "POST" }),
  guardCurrent: (id: number) => request<GuardCurrent>(`/ontology/automations/${id}/current`),
  runGuardOnCurrent: (id: number, todo: number) =>
    request<{ queued: boolean }>(`/ontology/automations/${id}/current`, { method: "POST", ...json({ todo }) }),
  appTypes: () => request<PublishedType[]>("/ontology/apps/types"),
  apps: () => request<{ available: boolean; apps: SavedApp[] }>("/ontology/apps"),
  app: (id: number) => request<SavedApp>(`/ontology/apps/${id}`),
  createApp: (body: { name: string; description: string; shared: boolean; app: AppDef }) =>
    request<SavedApp>("/ontology/apps", { method: "POST", ...json(body) }),
  updateApp: (id: number, body: { name: string; description: string; shared: boolean; app: AppDef }) =>
    request<SavedApp>(`/ontology/apps/${id}`, { method: "PUT", ...json(body) }),
  deleteApp: (id: number) => request<void>(`/ontology/apps/${id}`, { method: "DELETE" }),
  appTable: (body: { set: ObjectSetDef; limit: number; offset: number; sort: string; desc: boolean }) =>
    request<AppTablePage>("/ontology/apps/run", { method: "POST", ...json(body) }),
  appAggregate: (body: AppAggregateIn) =>
    request<AppAggregate>("/ontology/apps/aggregate", { method: "POST", ...json(body) }),
  appValues: (type: string, property: string) =>
    request<{ values: { value: string; count: number }[]; more: boolean }>("/ontology/apps/values", {
      method: "POST",
      ...json({ type, property }),
    }),
  search: (q: string, type?: string, limit = 10) =>
    request<{
      groups: {
        type: string
        objects: OntologyObject[]
        more: boolean
        error: string | null
        engine?: "index" | "lake"
        note?: string | null
        /** how many objects match over every page; null when it can't be counted */
        total?: number | null
      }[]
    }>(`/ontology/objects/search?${new URLSearchParams({ q, limit: String(limit), ...(type ? { type } : {}) })}`),
  object: (type: string, pk: string) => request<ObjectDetail>(`/ontology/objects/${enc(type)}/${enc(pk)}`),
  linked: (type: string, pk: string, link: string) =>
    request<LinkedObjects>(`/ontology/objects/${enc(type)}/${enc(pk)}/links/${enc(link)}`),
}

export const useSources = () => useQuery({ queryKey: ["ontology", "sources"], queryFn: api.sources })
export const useOntologyTypes = () => useQuery({ queryKey: ["ontology", "types"], queryFn: api.types })

/** The wizard's checks for a draft (only the steps given), re-run when the draft settles. */
export const useChecks = (type: ObjectType | null, steps: string[]) =>
  useQuery({
    queryKey: ["ontology", "check", steps, type],
    queryFn: () => api.check(type!, steps),
    enabled: !!type,
    placeholderData: keepPreviousData,
  })

export const usePreview = (type: ObjectType | null, asUser?: string) =>
  useQuery({
    queryKey: ["ontology", "preview", type, asUser ?? null],
    queryFn: () => api.preview(type!, 5, asUser),
    enabled: !!type,
    placeholderData: keepPreviousData,
  })

export function usePublish() {
  const qc = useQueryClient()
  return useMutation({
    mutationFn: ({ type, modified }: { type: ObjectType; modified: number | null }) => api.publish(type, modified),
    // refresh the lists, not the wizard's checks (they would run on the whole table again), and don't wait
    onSuccess: () => {
      void qc.invalidateQueries({
        predicate: (q) => q.queryKey[0] === "ontology" && !["check", "preview", "edit"].includes(String(q.queryKey[1])),
      })
    },
  })
}

/** A guard's next check is due and hasn't been seen yet (for up to 30 s: then the server isn't running them) */
export const isDue = (a: Automation, now = Date.now()) => {
  const late = a.enabled && a.next ? now - new Date(a.next).getTime() : -1
  return late >= 0 && late < 30_000
}
/** How soon to look at guards again: every second while one runs or is due, else when the next is due (5 s at most) */
const lookAgain = (guards: Automation[]) => {
  if (guards.some((a) => a.running || isDue(a))) return 1000
  const on = guards.filter((a) => a.enabled)
  if (!on.length) return false
  const until = on.map((a) => (a.next ? new Date(a.next).getTime() - Date.now() : 5000)).filter((ms) => ms > 0)
  return Math.max(500, Math.min(5000, ...until))
}
export const useAutomations = () =>
  useQuery({
    queryKey: ["ontology", "automations"],
    queryFn: api.automations,
    // what a guard did shows on its own (only while visible)
    refetchInterval: (q) => lookAgain(q.state.data?.automations ?? []),
  })
export const useAutomation = (id: number | null) =>
  useQuery({
    queryKey: ["ontology", "automations", id],
    queryFn: () => api.automation(id!),
    enabled: id !== null,
    refetchInterval: (q) => lookAgain(q.state.data ? [q.state.data] : []),
  })
/** A guard's checks, a page at a time; the first page follows new checks while the guard is on (only while visible) */
export const useAutomationRuns = (id: number, page: number, size: number, live: boolean) =>
  useQuery({
    queryKey: ["ontology", "automations", id, "runs", page, size],
    queryFn: () => api.automationRuns(id, (page - 1) * size, size),
    placeholderData: keepPreviousData,
    refetchInterval: live && page === 1 ? 10_000 : false,
  })
/** What guards did, a page at a time; the first page follows new activity (only while visible) */
export const useGuardActivity = (filter: GuardActivityFilter, page: number, size: number) =>
  useQuery({
    queryKey: ["ontology", "automations", "activity", filter, page, size],
    queryFn: () => api.guardActivity(filter, (page - 1) * size, size),
    placeholderData: keepPreviousData,
    refetchInterval: page === 1 ? 10_000 : false,
  })
export const useObjectTypes = () => useQuery({ queryKey: ["ontology", "objects", "types"], queryFn: api.objectTypes })
export const useSearch = (q: string, type?: string) =>
  useQuery({
    queryKey: ["ontology", "objects", "search", q, type ?? null],
    queryFn: () => api.search(q, type, type ? 50 : 8),
    placeholderData: keepPreviousData,
  })
export const useObject = (type: string, pk: string) =>
  useQuery({ queryKey: ["ontology", "objects", type, pk], queryFn: () => api.object(type, pk) })
export const useLinked = (type: string, pk: string, link: string | null) =>
  useQuery({
    queryKey: ["ontology", "objects", type, pk, "links", link],
    queryFn: () => api.linked(type, pk, link!),
    enabled: !!link,
  })

export const usePrincipals = () => useQuery({ queryKey: ["ontology", "principals"], queryFn: api.principals })
export const useObjectsStatus = () =>
  useQuery({ queryKey: ["ontology", "objects", "status"], queryFn: api.objectsStatus })
export const useHistory = (type: string, pk: string, enabled: boolean, via: Via = "objects") =>
  useQuery({
    queryKey: ["ontology", via, type, pk, "history"],
    queryFn: () => api.history(type, pk, via),
    enabled,
  })
export const useAudit = (params: { event?: string; type?: string; user?: string }) =>
  useQuery({ queryKey: ["ontology", "audit", params], queryFn: () => api.audit(params) })

/** After an action every object, number, chart and link may read differently: all that shows objects reads again */
function useObjectsChanged() {
  const qc = useQueryClient()
  return () => {
    void qc.invalidateQueries({ queryKey: ["ontology", "objects"] })
    void qc.invalidateQueries({ queryKey: ["ontology", "apps"] })
  }
}

export function useRunAction(via: Via, type: string, pk: string | null) {
  const changed = useObjectsChanged()
  return useMutation({
    mutationFn: (body: { action: string; values: Record<string, unknown>; reason: string }) =>
      api.act(via, type, pk, body),
    onSuccess: changed,
  })
}

export function useRestore(via: Via, type: string, pk: string) {
  const changed = useObjectsChanged()
  return useMutation({ mutationFn: () => api.restore(via, type, pk), onSuccess: changed })
}

export const useAppObject = (type: string, pk: string) =>
  useQuery({
    queryKey: ["ontology", "apps", type, pk],
    queryFn: () => api.appObject(type, pk),
    retry: (n, e) => n < 2 && !(e instanceof ApiError),
  })
export const useAppLinked = (type: string, pk: string, link: string, enabled: boolean) =>
  useQuery({
    queryKey: ["ontology", "apps", type, pk, "links", link],
    queryFn: () => api.appLinked(type, pk, link),
    enabled,
  })
export const useLineage = () => useQuery({ queryKey: ["ontology", "lineage"], queryFn: api.lineage })

/** The fast-search indexes; polled every 2 seconds while a job runs. */
export const useIndexStatus = () =>
  useQuery({
    queryKey: ["ontology", "index"],
    queryFn: api.indexStatus,
    refetchInterval: (q) =>
      Object.values(q.state.data?.types ?? {}).some((t) => t.job && ["queued", "running"].includes(t.job.state))
        ? 2000
        : 30000,
  })
export const useSuggest = (q: string) =>
  useQuery({
    queryKey: ["ontology", "objects", "suggest", q],
    queryFn: () => api.suggest(q),
    enabled: q.trim().length > 0,
  })

export const useSets = () => useQuery({ queryKey: ["ontology", "sets"], queryFn: api.sets })
export const useAppTypes = () => useQuery({ queryKey: ["ontology", "apps", "types"], queryFn: api.appTypes })
export const useApps = () => useQuery({ queryKey: ["ontology", "apps"], queryFn: api.apps })
export const useApp = (id: number | null) =>
  useQuery({ queryKey: ["ontology", "apps", id], queryFn: () => api.app(id!), enabled: id !== null })
export const useAppTable = (body: { set: ObjectSetDef; limit: number; offset: number; sort: string; desc: boolean }) =>
  useQuery({
    queryKey: ["ontology", "apps", "run", body],
    queryFn: () => api.appTable(body),
    placeholderData: keepPreviousData,
  })
/** What a number or a chart asks for: one row, or one per group of group_by */
export interface AppAggregateIn {
  set: ObjectSetDef
  measure?: string
  metric: AppMetric
  property: string
  group_by?: string
  bucket?: AppBucket
  order?: "value_desc" | "label"
  limit?: number
}

export const useAppAggregate = (body: AppAggregateIn, enabled = true) =>
  useQuery({
    queryKey: ["ontology", "apps", "aggregate", body],
    queryFn: () => api.appAggregate(body),
    placeholderData: keepPreviousData,
    enabled,
  })
export const useAppValues = (type: string, property: string) =>
  useQuery({
    queryKey: ["ontology", "apps", "values", type, property],
    queryFn: () => api.appValues(type, property),
    enabled: !!type && !!property,
    staleTime: 60_000,
  })
/** Exports; polled every 2 seconds while one runs. */
export const useExports = () =>
  useQuery({
    queryKey: ["ontology", "exports"],
    queryFn: api.exports,
    refetchInterval: (q) => (q.state.data?.some((e) => e.state === "queued" || e.state === "running") ? 2000 : false),
  })
export const exportFileUrl = (id: string) => `/api/ontology/exports/${id}/file`

export const useAssist = () =>
  useMutation({
    mutationFn: ({
      question,
      turns,
      signal,
    }: {
      question: string
      turns: { question: string; answer: string }[]
      /** aborts the question (Stop): the server stops asking Claude too */
      signal?: AbortSignal
    }) => api.assist(question, turns, signal),
  })

export const useProposals = () => useQuery({ queryKey: ["ontology", "proposals"], queryFn: api.proposals })
export const useMcpStatus = () => useQuery({ queryKey: ["mcp", "status"], queryFn: api.mcpStatus })
export const useMcpTokens = (everyone: boolean) =>
  useQuery({ queryKey: ["mcp", "tokens", everyone], queryFn: () => api.mcpTokens(everyone) })

export const useFunctions = () =>
  useQuery({
    queryKey: ["ontology", "functions"],
    queryFn: api.functions,
    // while a scheduled function computes, its state is checked again every few seconds
    refetchInterval: (q) =>
      q.state.data?.modules.some((m) => Object.values(m.schedules ?? {}).some((s) => s.running)) ? 3000 : false,
  })
export const useColumnFunctions = (via: "objects" | "apps", type: string | undefined) =>
  useQuery({
    queryKey: ["ontology", via, "column-functions", type],
    queryFn: () => api.columnFunctions(via, type!),
    enabled: !!type,
    staleTime: 60_000,
  })
/** Function columns' values for the objects on screen (none asked: no request) */
export const useFunctionColumnValues = (
  via: "objects" | "apps",
  type: string | undefined,
  keys: string[],
  functions: string[],
) =>
  useQuery({
    queryKey: ["ontology", via, "function-values", type, keys, functions],
    queryFn: () => api.functionColumnValues(via, { type: type!, keys, functions }),
    enabled: !!type && keys.length > 0 && functions.length > 0,
    placeholderData: keepPreviousData,
  })
export const useObjectFunctions = (type: string, via: Via = "objects", enabled = true) =>
  useQuery({
    queryKey: ["ontology", via, "functions", type],
    queryFn: () => api.objectFunctions(type, via),
    enabled: enabled && !!type,
  })
export const useFunctionValues = (type: string, pk: string, enabled: boolean) =>
  useQuery({
    queryKey: ["ontology", "objects", type, pk, "function-values"],
    queryFn: () => api.functionValues(type, pk),
    enabled,
  })
