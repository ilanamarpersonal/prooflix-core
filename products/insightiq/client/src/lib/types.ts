import type { ChartData } from "@prooflix/ui/app/data-chart"

/** The ontology's definitions (prooflix/ontology.py on the server). */
export type Layer = "bronze" | "silver" | "gold" | "unclassified"
export type PropType = "auto" | "string" | "integer" | "number" | "decimal" | "boolean" | "date" | "timestamp"
export type Cardinality = "one-to-one" | "one-to-many" | "many-to-one" | "many-to-many"
export type LinkStorage = "property" | "table" | "computed"

export interface RowRules {
  filter?: string | null
  latest_by?: string | null
  latest_desc?: boolean
}

export interface Property {
  api_name: string
  column: string
  label?: string
  description?: string
  type?: PropType
  unit?: string
  searchable?: boolean
  sensitive?: boolean
}

export interface Link {
  api_name: string
  target: string
  cardinality: Cardinality
  reverse?: string | null
  from_property: string
  to_property: string
  description?: string
  /** property: a property on each side; table: a link table your pipelines build; computed: built from sql */
  storage?: LinkStorage
  table?: string | null
  from_column?: string
  to_column?: string
  sql?: string | null
  schedule?: string | null
}

/** role:admin, role:user (every signed-in user) or user:<name> */
export interface Access {
  view: string[]
  sensitive: string[]
}

export interface ActionParam {
  property: string
  label?: string
  required?: boolean
  choices?: string[]
}

export interface Action {
  api_name: string
  label?: string
  description?: string
  /** edit (the default) sets properties, create makes an object, delete removes one; link, unlink: a link table's pair */
  kind?: "edit" | "create" | "delete" | "link" | "unlink"
  /** link, unlink: which link of the type */
  link?: string
  parameters: ActionParam[]
  allowed: string[]
  require_reason?: boolean
}

export type MetricAgg = "count" | "count_distinct" | "sum" | "avg" | "min" | "max" | "ratio"

/**
 * A named business measure over a type's objects: a count, or a property's distinct count, sum, average, minimum or
 * maximum, of the objects that pass its filters; or a ratio of two of its metrics. Studio's numbers and charts use it.
 */
export interface Metric {
  api_name: string
  label?: string
  description?: string
  agg: MetricAgg
  property?: string | null
  filters?: SetFilter[]
  numerator?: string | null
  denominator?: string | null
  format?: "number" | "currency" | "percent"
  decimals?: number
  unit?: string
}

/** One metric run now: its value, as people read it, and how long it took */
export interface MetricRun {
  metric: string
  value: number | null
  shown: string
  seconds: number
}

export interface ObjectType {
  api_name: string
  plural?: string
  description?: string
  icon?: string
  source: { table: string; layer?: Layer; rows?: RowRules }
  primary_key: string
  title: string
  properties: Property[]
  links: Link[]
  access?: Access
  actions?: Action[]
  metrics?: Metric[]
  /** Fast search: an OpenSearch index of its objects */
  index?: boolean
  /** Open to AI Assist: its objects' values (never sensitive ones) can go to Claude; an admin turns it on */
  ai?: boolean
}

export interface SourceTable {
  table: string
  layer: Layer
  delta: boolean
  rows: number
  columns: { name: string; type: string }[]
}

export interface Check {
  step: "source" | "identity" | "properties" | "links" | "actions" | "metrics" | "access"
  name: string
  status: "ok" | "fail" | "info"
  severity: "block" | "warn" | "info"
  detail: string
}

export interface RuleCounts {
  rows: number
  distinct_keys: number
  duplicate_keys: number
  empty_keys: number
}

export interface LinkStats {
  match_rate: number
  matched: number
  total: number
  found: string
  max_per_source: number
  max_per_target: number
}

export interface CheckResult {
  ok: boolean
  checks: Check[]
  stats: { before?: RuleCounts; after?: RuleCounts; links?: Record<string, LinkStats> }
}

export interface OntologyObject {
  type: string
  pk: string | null
  title: unknown
  properties: Record<string, unknown>
  /** properties an action changed: who, when, which action */
  edited?: Record<string, { by: string | null; at: string; action: string }>
}

export interface ObjectLink {
  name: string
  target: string
  here: string
  there: string
  many: boolean
  description: string
  count?: number
  error?: string | null
}

export interface PublishedType extends ObjectType {
  all_links: ObjectLink[]
  my_actions: string[]
  sees_sensitive: boolean
  indexed: boolean
}

export interface IndexJob {
  type: string
  kind: "full" | "update"
  state: "queued" | "running" | "done" | "failed" | "cancelled"
  done: number
  total: number | null
  started: string | null
  finished: string | null
  error: string | null
  note: string
}

export interface TypeIndex {
  enabled: boolean
  ready: boolean
  stale: boolean
  state: { docs: number; built: string; updated: string; fingerprint: string; last_changed?: number } | null
  job: IndexJob | null
}

export interface IndexStatus {
  configured: boolean
  ok: boolean
  error: string | null
  types: Record<string, TypeIndex>
}

export interface SearchStatus {
  configured: boolean
  ok: boolean
  version: string | null
  error: string | null
}

export interface Principal {
  principal: string
  label: string
  role?: string
}

export interface DatabaseStatus {
  configured: boolean
  ok: boolean
  kind: string | null
  error: string | null
}

export interface HistoryRun {
  run: string
  action: string
  reason: string | null
  by: string | null
  at: string
  values: Record<string, unknown>
  /** what it did to the object itself */
  event?: "created" | "deleted" | "restored" | null
  links?: { link: string; to: string; linked: boolean }[]
}

export interface AuditEvent {
  id: number
  at: string
  user: string | null
  event: string
  type: string | null
  pk: string | null
  detail: Record<string, unknown>
}

export interface SetFilter {
  property: string
  op: "eq" | "ne" | "contains" | "gt" | "gte" | "lt" | "lte" | "in" | "is_null" | "not_null"
  value?: string | number | string[] | null
}

export interface SetStep {
  link: string
  filters: SetFilter[]
}

export interface ObjectSetDef {
  type: string
  filters: SetFilter[]
  steps: SetStep[]
}

export interface SavedSet {
  id: number
  name: string
  description: string
  owner: string | null
  shared: boolean
  set: ObjectSetDef
  created: string
  updated: string
}

export interface SetResult {
  steps: { type: string; link: string | null; count: number }[]
  objects: OntologyObject[]
  more: boolean
  sql: string
}

export interface ExportJob {
  id: string
  owner: string | null
  name: string
  type: string
  format: "csv" | "parquet"
  state: "queued" | "running" | "done" | "failed"
  rows: number
  total: number | null
  created: string
  finished: string | null
  error: string | null
  bytes: number
  truncated: boolean
}

/** An action AI Assist proposes; nothing changes until the user applies it */
export interface AssistProposal {
  id: string
  type: string
  key: string
  title: string | null
  action: string
  label: string
  values: Record<string, unknown>
  reason: string
}

/** A chart AI Assist drew from an aggregate of the objects (the numbers come from the server, not the model) */
export interface AssistChart extends ChartData {
  id: string
  metric: string
  property: string
  type: string
  group_by: string
  split_by: string
  /** the query behind it: open a group's objects, or save it as a Studio chart */
  query?: AssistQuery
}

/** A query AI Assist ran: an object set (and what it measured per group) */
export interface AssistQuery {
  kind: "set" | "aggregate"
  set: ObjectSetDef
  type: string
  /** a set: how many objects its last step holds */
  count?: number
  measure?: string
  metric?: AppMetric
  property?: string
  group_by?: string
  bucket?: AppBucket
  split_by?: string
  label?: string
}

/** One of an answer's sources: an answer cites it as [Q1] after a number taken from it */
export interface AssistSource extends AssistQuery {
  id: string
}

export interface AssistReply {
  answer: string
  proposals: AssistProposal[]
  charts?: AssistChart[]
  sources?: AssistSource[]
  tool_calls: number
  model: string
}

/** An action an AI app proposed over MCP, waiting for its user */
export interface Proposal {
  id: string
  user: string | null
  type: string
  key: string
  title: string | null
  action: string
  label: string
  values: Record<string, unknown>
  reason: string
  source: string
  created: string
  state: "pending" | "applied" | "dismissed"
  decided_by: string | null
  decided_at: string | null
}

export interface McpStatus {
  enabled: boolean
  users: boolean
  url: string
  admin: boolean
  days: number[]
}

export interface McpToken {
  id: string
  username: string
  name: string
  hint: string
  created: string
  expires: string
  last_used: string | null
}

/** A function on objects (Python in the workspace's functions/ folder) */
export interface ObjectFunction {
  module: string
  name: string
  on: string
  kind: "read" | "action"
  returns: string
  label: string
  description: string
  params: Record<string, "string" | "number" | "boolean">
  allowed: string[]
  /** cron (UTC): a read function computed for every object on this schedule and stored */
  schedule?: string
  line: number
  /** Objects tab: the user may run it (read functions: always) */
  can_run?: boolean
}

export interface FunctionModule {
  module: string
  path: string
  state: "new" | "published" | "changed" | "removed"
  problems: string[]
  functions: ObjectFunction[]
  published: { version: number; by: string | null; at: string } | null
  /** the published scheduled functions: their last run and the next one */
  schedules?: Record<string, FunctionSchedule>
}

export interface FunctionSchedule {
  schedule: string
  running: boolean
  next: string | null
  last: {
    started: string
    finished: string | null
    state: "running" | "done" | "partial" | "failed" | "cancelled" | "interrupted"
    objects: number | null
    errors: number | null
    detail: string
    by: string | null
  } | null
}

/** Read functions' values for the objects on screen (a table's function columns) */
export interface FunctionColumnValues {
  /** by object key, then function name */
  values: Record<string, Record<string, unknown>>
  /** a function that failed: its first error */
  errors: Record<string, string>
  /** the scheduled ones: stored values */
  stored: string[]
}

export interface FunctionEdit {
  type: string
  key: string
  property: string
  value: unknown
}

export interface FunctionResult {
  value?: unknown
  error?: string
  ms?: number
}

/** A widget's place on an app's 12-column grid (rows of 40 px) */
export interface AppLayout {
  x: number
  y: number
  w: number
  h: number
}

interface AppWidgetBase {
  id: string
  title: string
  layout: AppLayout
}

/** A table of an object set's last step */
export interface AppTableWidget extends AppWidgetBase {
  kind: "table"
  set: ObjectSetDef
  /** the properties shown after the title; none: the first four */
  columns: string[]
  sort: string
  desc: boolean
  page_size: number
  /** buttons: actions of the type by name, action functions as fn:<name> */
  actions?: string[]
  /** a row opens its object in a side panel */
  details?: boolean
}

/** Narrows the tables it targets: a value from a list, a text search or a number range on one property */
export interface AppFilterWidget extends AppWidgetBase {
  kind: "filter"
  type: string
  property: string
  control: "select" | "search" | "range"
  targets: string[]
}

export type AppMetric = "count" | "sum" | "avg" | "min" | "max"
export type AppBucket = "none" | "day" | "week" | "month" | "quarter" | "year"
export type AppChartKind = "bar" | "horizontal_bar" | "line" | "area" | "pie" | "donut"

/** What a number or a chart measures over its set's last step: a count, or a property's sum, avg, min or max */
interface AppMeasure {
  set: ObjectSetDef
  /** one of the last step's type's metrics, in place of metric and property */
  measure?: string
  metric: AppMetric
  /** the property summed (averaged…); empty for a count */
  property: string
}

/** One value over an object set: a count, or a property's sum, average, minimum or maximum */
export interface AppMetricWidget extends AppWidgetBase, AppMeasure {
  kind: "metric"
}

/** That value per group (a property's values, or a date's day…year) as a chart */
export interface AppChartWidget extends AppWidgetBase, AppMeasure {
  kind: "chart"
  chart: AppChartKind
  /** a property of the last step's type, or Type.property of an earlier step's */
  group_by: string
  bucket: AppBucket
  /** the top groups by value (time buckets: in time order) */
  limit: number
}

export interface AppTextWidget extends AppWidgetBase {
  kind: "text"
  text: string
}

export type AppWidget = AppTableWidget | AppMetricWidget | AppChartWidget | AppFilterWidget | AppTextWidget
/** The widgets that run an object set: a filter can narrow them */
export type AppSetWidget = AppTableWidget | AppMetricWidget | AppChartWidget

export interface AppDef {
  widgets: AppWidget[]
}

export interface SavedApp {
  id: number
  name: string
  description: string
  owner: string | null
  shared: boolean
  app: AppDef
  created: string
  updated: string
}

export interface AppAggregate {
  type: string
  metric: AppMetric
  property: string
  measure?: string
  unit: string
  /** a metric's name and how it is shown (a percent is a ratio times 100) */
  shown: { label: string; format: "number" | "currency" | "percent"; decimals: number } | null
  /** the groups before the limit */
  groups_total: number
  rows: { group: string; value: number | null }[]
}

export interface AppTablePage {
  type: string
  objects: OntologyObject[]
  more: boolean
  total: number
}

export type GuardTrigger = "enters_set" | "leaves_set" | "changes" | "threshold" | "digest"

/** A measure over the set ("" is the count of objects) and the line it crosses */
export interface GuardThreshold {
  measure: string
  op: "gt" | "gte" | "lt" | "lte"
  value: number
}

/** What an insight digest measures, and what counts as standing out */
export interface GuardDigest {
  /** metrics of the set's last type; "" is the count of objects */
  measures: string[]
  /** a property of the last type, or Type.property of an earlier step's; "" for totals only */
  segment_by: string
  /** a change worth telling, in percent */
  threshold: number
  /** send even when nothing stands out */
  always: boolean
  /** AI Assist writes the summary (types open to AI Assist) */
  ai_summary: boolean
}

/** One digest: its values, and what stood out against the last one, each with the objects behind it */
export interface DigestResult {
  at: string
  type: string
  members: number
  segment_by: string
  values: Record<
    string,
    { label: string; total: number | null; shown: string; segments: Record<string, number | null> }
  >
  findings: {
    measure: string
    label: string
    kind: "up" | "down" | "new" | "gone" | "outlier"
    segment: string | null
    before: number | null
    now: number | null
    score: number
    text: string
    set: ObjectSetDef
  }[]
  headline: string
  summary: string
  previous: string | null
  sent: boolean
}

/**
 * An automation: when objects enter a set, notify channels and/or run an action on each (as its owner); or an
 * insight digest of metrics over a set, sent to channels
 */
export interface AutomationDef {
  trigger: {
    kind: GuardTrigger
    set: ObjectSetDef
    schedule: string
    /** changes: the properties whose new values fire it */
    watch?: string[]
    threshold?: GuardThreshold | null
    digest?: GuardDigest | null
  }
  notify: { channels: string[]; severity: "info" | "warning" | "critical"; message: string } | null
  action: { kind: "action" | "function"; name: string; values: Record<string, unknown>; reason: string } | null
}

export interface AutomationRun {
  id: number
  started: string
  finished: string | null
  state: "running" | "baseline" | "done" | "partial" | "failed" | "reset" | "interrupted"
  /** objects in the set at this check */
  members: number | null
  entered: number
  acted: number
  errors: number
  detail: string
  /** the objects that entered (the first 100), titles masked */
  objects: { key: string; title: unknown }[]
  by: string | null
  /** an insight digest's check */
  digest?: DigestResult | null
}

export interface Automation {
  id: number
  name: string
  description: string
  owner: string | null
  enabled: boolean
  automation: AutomationDef
  created: string
  updated: string
  last: AutomationRun | null
  next: string | null
  running: boolean
  /** in the list: how many times its action was applied to an object, over all its checks */
  acted_total?: number
  /** one automation: its last 20 checks */
  runs?: AutomationRun[]
  /** how many checks it has had (one automation read alone) */
  run_count?: number
}

/** What running a guard's action on the objects in its set now would do */
export interface GuardCurrent {
  type: string
  /** the action's name, what it does and the values it sets (sensitive ones masked) */
  label: string
  kind: "edit" | "delete" | "link" | "unlink" | "function"
  values: Record<string, unknown>
  /** objects in the set, and those that don't have the values yet */
  members: number
  todo: number
  /** the first of those, at most ``limit``: how many are done at a time */
  keys: string[]
  limit: number
}

/** One thing a guard did (the Activity screen). */
export interface GuardActivityRow {
  id: number
  automation: number
  /** the guard's name (the one it had, once deleted) */
  name: string
  deleted: boolean
  at: string
  /** an action on an object, an object that entered, left or changed, a number that crossed its line, or a digest */
  kind: "action" | "entered" | "left" | "changed" | "threshold" | "digest"
  state: "done" | "failed"
  type: string | null
  key: string | null
  title: string | null
  detail: {
    action?: string
    reason?: string
    /** the properties an action set (sensitive values masked) */
    values?: Record<string, unknown>
    /** an action function's changes: the first 20, and how many there were */
    changes?: FunctionEdit[]
    change_count?: number | null
    /** objects that entered without a row of their own */
    count?: number
    more?: boolean
    notified?: boolean
    /** a guard on changes: the watched properties that have another value */
    changed?: { property: string; before: string | null; after: string | null }[]
    /** run by hand on the objects that were in the set (Run on current objects) */
    current?: boolean
    /** it left because it is gone (deleted) */
    gone?: boolean
    headline?: string
    summary?: string
    error?: string
  }
}

export interface GuardActivityFilter {
  guard?: number
  kind?: string
  state?: string
  type?: string
  since?: string
  until?: string
  /** false: leaves out what since deleted guards did */
  deleted?: boolean
}

export interface GuardActivityPage {
  activity: GuardActivityRow[]
  total: number
  guards: { id: number; name: string; deleted: boolean }[]
  types: string[]
}

export interface AutomationChannel {
  id: string
  name: string
  kind: string
}

/** The workspace's lineage: what each thing is made from, and how that is known */
export interface LineageNode {
  id: string
  kind: "source" | "pipeline" | "table" | "type" | "function" | "guard" | "set" | "app"
  key: string
  label: string
  layer?: Layer
  /** a table something names that isn't in the catalog */
  missing?: boolean
  rows?: number | null
  connection?: string
  schedule?: string | null
  /** the pipelines a pipeline runs */
  runs?: string[]
  columns?: string[]
  module?: string
  action?: boolean
  enabled?: boolean
}

export interface Lineage {
  nodes: LineageNode[]
  edges: { from: string; to: string; how: "declared" | "known" | "inferred" }[]
  /** types, guards, sets and apps the user may not see */
  hidden: number
}
