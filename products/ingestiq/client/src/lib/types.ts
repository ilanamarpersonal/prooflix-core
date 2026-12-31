// Mirrors the server's API schemas (server/prooflix/api/schemas.py, runs/models.py).

export type TaskType = "python" | "shell" | "pipeline"

export type RunStatus = "PENDING" | "RUNNING" | "SUCCEEDED" | "FAILED" | "SKIPPED" | "CANCELLED"

export const TERMINAL_STATUSES: RunStatus[] = ["SUCCEEDED", "FAILED", "SKIPPED", "CANCELLED"]

export interface GraphNode {
  key: string
  type: TaskType
  description?: string | null
  pipeline?: string | null
  /** python tasks: the file holding the entrypoint's module, relative to the workspace */
  source_file?: string | null
}

export interface GraphEdge {
  source: string
  target: string
}

/** A declared pipeline parameter. "any" is the short form (just a default): the value is taken as given. */
export interface ParameterSpec {
  type: "any" | "string" | "identifier" | "integer" | "number" | "boolean" | "date" | "list" | "object"
  default: unknown
  required: boolean
  description: string | null
  choices: unknown[] | null
  pattern: string | null
}

export interface PipelineSummary {
  id: string
  name: string
  description?: string | null
  valid: boolean
  errors: string[]
  task_count: number
  sub_pipelines: string[]
  /** each parameter's default value */
  parameters: Record<string, unknown>
  /** each parameter's declaration: type, default, required, ... (for the run form) */
  parameter_specs: Record<string, ParameterSpec>
  /** project folder relative to the workspace ("" for the workspace root) */
  project: string
  /** the pipeline's YAML file, relative to the workspace */
  file: string | null
  /** null: the pipeline only runs when started */
  schedule: ScheduleInfo | null
}

export interface ScheduleInfo {
  /** minute hour day-of-month month day-of-week */
  cron: string
  /** IANA time zone the cron times are in */
  timezone: string
  enabled: boolean
  /** null while paused */
  next_run: string | null
  last_run_id: string | null
  last_run_at: string | null
  /** a due run skipped because the previous run was still going */
  last_skipped_at: string | null
  last_error: string | null
}

export interface SchedulePreview {
  valid: boolean
  error: string | null
  cron: string | null
  next_runs: string[]
}

export interface PipelineDetail extends PipelineSummary {
  source: string
  spec: Record<string, unknown> | null
  graph: { nodes: GraphNode[]; edges: GraphEdge[] }
  used_by: string[]
}

/** A personal token of the trigger API (/api/v1); the secret itself is only in the create reply. */
export interface TriggerToken {
  id: string
  username: string
  name: string
  hint: string
  created: string
  expires: string
  last_used: string | null
  scope: "pipelines"
  /** null: every pipeline */
  pipelines: string[] | null
}

export interface TriggerTokens {
  tokens: TriggerToken[]
  /** false: users are off and the API needs no token */
  users: boolean
  days: number[]
  admin: boolean
  base_url: string
}

export interface ValidationResult {
  valid: boolean
  errors: string[]
}

export interface TaskRun {
  key: string
  type: TaskType
  depends_on: string[]
  pipeline: string | null
  status: RunStatus
  attempt: number
  max_attempts: number
  started_at: string | null
  ended_at: string | null
  output: unknown
  error: string | null
  logs: string[]
  child_run_id: string | null
}

/** Where a distributed run executes (PROOFLIX_COMPUTE=kubernetes): its worker, shared with its sub-pipeline runs. */
export interface RunCompute {
  profile: string
  max_executors: number
  /** none: no task needed a worker yet */
  state: "none" | "waiting" | "starting" | "running" | "ended"
  /** what it waits for */
  message: string
  worker: string | null
  executors: number
  /** tasks of the Spark stages running now */
  tasks_running: number
  tasks_done: number
  tasks_total: number
}

export interface Run {
  id: string
  pipeline: string
  pipeline_name: string | null
  status: RunStatus
  parameters: Record<string, unknown>
  outputs: Record<string, unknown>
  error: string | null
  created_at: string
  started_at: string | null
  ended_at: string | null
  parent_run_id: string | null
  parent_task_key: string | null
  root_run_id: string | null
  depth: number
  tasks: Record<string, TaskRun>
  /** what started it: "manual", "api" (the trigger API), "schedule", "continuous", "resumed" or "pipeline" */
  trigger?: string
  /** the user who started it, when known (an api run: the token's user) */
  triggered_by?: string | null
  /** for scheduled runs: the cron time it was due */
  scheduled_for?: string | null
  /** for resumed runs: the run a server stop ended, which this one started again */
  resumed_from?: string | null
  /** distributed runs only */
  compute?: RunCompute | null
}

export interface RunTree extends Run {
  children: RunTree[]
}

// ---------------------------------------------------------------- workspace
export interface WorkspaceNode {
  name: string
  /** relative to the workspace root, "/" separated; "" for the root */
  path: string
  type: "dir" | "file"
  size?: number | null
  children?: WorkspaceNode[] | null
}

export interface WorkspaceFile {
  path: string
  size: number
  content: string | null
  truncated: boolean
  binary: boolean
  /** when it last changed; saving sends it back so a newer change isn't overwritten */
  modified: number | null
}

export interface ImportWorkspaceResult {
  workspace: WorkspaceEntry
  /** number of files written */
  written: number
  /** ids of the pipelines it brought */
  pipelines: string[]
}

/** The code a task runs (server/prooflix/api/pipelines.py). */
export interface TaskCode {
  task: string
  type: "python" | "shell" | "pipeline"
  language: "python" | "shell" | "yaml"
  /** relative to the workspace root; null for a shell command */
  path: string | null
  content: string
  /** 1-based line where the Python function is defined */
  line: number | null
  truncated: boolean
}

/** A workspace the server knows about (server/prooflix/api/workspaces.py). */
export interface WorkspaceEntry {
  name: string
  /** absolute path on the server */
  path: string
  active: boolean
  /** active until another is chosen: the first workspace in the workspaces folder */
  default: boolean
  /** in the workspaces folder, so listed for as long as its folder is there */
  in_root: boolean
  exists: boolean
  /** the git branch checked out in the folder, when it is a git working folder */
  branch: string | null
  /** a copy Prooflix keeps in PROOFLIX_HOME/workspaces */
  is_copy: boolean
}

export interface FoundFolder {
  path: string
  /** how many of the chosen folder's files it has */
  matches: number
  branch: string | null
}

export interface ImportPathResult {
  workspace: WorkspaceEntry
  mode: "in_place" | "copy"
  source: string
  copied_files: number | null
  pipelines: string[]
}

export interface WorkspaceList {
  /** null while there are no workspaces */
  active: string | null
  /** the folder holding the workspaces */
  root: string | null
  workspaces: WorkspaceEntry[]
}

export interface RemoveResult {
  path: string
  type: "dir" | "file"
  /** number of files removed */
  files: number
  /** where the item was moved, relative to the workspace */
  trash: string
}

export type LinkedFolderKind = "source-data" | "data-lake"

/** where the active workspace's source/ (raw files) or data/ (data lake) points */
export interface LinkedFolder {
  kind: "source_data" | "data_lake"
  /** its name in the workspace: "source" or "data" */
  link: string
  path: string
  /** the workspace's own choice, the server default (PROOFLIX_SOURCE_DATA / PROOFLIX_DATA_LAKE), or its own folder */
  origin: "workspace" | "server" | "default"
  workspace_setting: string | null
  server_default: string | null
  /** the workspace's folder is a link to it */
  linked: boolean
  /** reset to the workspace's own folder, ignoring the server default */
  reset?: boolean
  /** source data: the system start date in use (ISO time, UTC); a table's first run skips files changed before it */
  start_date?: string | null
  /** why loads from a folder can't use it: it is inside the project tree (a local server's rule) */
  problem?: string | null
}

// ------------------------------------------------------------ ingestion
export interface DbField {
  key: string
  label: string
  type: "text" | "number" | "password" | "select" | "bool"
  default: string | number | boolean | null
  required: boolean
  options: [string, string][]
  help: string | null
}

export interface DbKind {
  kind: string
  label: string
  /** "stream": Kafka; "database": the relational databases; "warehouse": ClickHouse, only exported to */
  family: "database" | "stream" | "storage" | "warehouse"
  /** Database CDC can read its change log */
  cdc: boolean
  fields: DbField[]
}

export interface DbConnection {
  name: string
  kind: string
  host: string
  port: number
  database: string
  user: string
  /** "********" when one is saved */
  password: string
  options: Record<string, unknown>
  /** for Kafka, the bootstrap server (host:port) */
  jdbc_url: string
}

export interface DbConnectionIn {
  kind: string
  host: string
  port: number | null
  database: string
  user: string
  password: string
  options: Record<string, unknown>
}

export interface SourceColumn {
  name: string
  type: string
  /** a date, timestamp or integer column: can tell which rows are new */
  watermark: boolean
}

export interface SourceTable {
  schema: string
  name: string
  /** the source table's primary key columns, in order */
  primary_key: string[]
  columns: SourceColumn[]
}

export interface JobTable {
  /** "schema.table" in the database */
  source: string
  /** bronze table name */
  target: string
  /** [] = every column */
  columns: string[]
  /** null = full copy each run */
  watermark: string | null
  /** columns identifying a row: rows already in bronze are overwritten; [] = append. Missing in jobs saved before keys existed */
  keys?: string[]
  /** Kafka: how a message's value is read */
  format?: "json" | "text" | "csv" | "parquet" | "avro" | null
}

/** query: new rows by a watermark; cdc: the database's change log; stream: Kafka topics */
export type JobMethod = "query" | "cdc" | "stream" | "files" | "upload"

export interface IngestionJobIn {
  method: JobMethod
  /** Database CDC and Kafka: runs all the time (no schedule), started again after a failure or a server restart */
  continuous?: boolean
  name: string | null
  /** null: runs only when started */
  schedule: { cron: string; timezone: string; enabled: boolean } | null
  connection: string
  start_date: string | null
  tables: JobTable[]
}

export interface IngestionJob extends Omit<IngestionJobIn, "schedule"> {
  id: string
  name: string
  schedule: { cron: string; timezone: string; enabled: boolean; next_run: string | null } | null
  errors: string[]
}

/** A gold table and where it goes in the database (MySQL, ClickHouse: schema is the database). */
export interface ExportTable {
  source: string
  schema: string
  table: string
  /** "overwrite" (the default): the table gets exactly the gold rows; "merge": update and add rows by key */
  mode?: "overwrite" | "merge"
  /** merge: the columns that identify a row */
  keys?: string[]
}

export interface DbExportIn {
  name: string | null
  connection: string
  tables: ExportTable[]
  schedule: { cron: string; timezone: string; enabled: boolean } | null
}

/** Gold tables copied out to a database: a pipeline, run by hand or on its schedule. */
export interface DbExport extends Omit<DbExportIn, "schedule"> {
  id: string
  name: string
  schedule: { cron: string; timezone: string; enabled: boolean; next_run: string | null } | null
  errors: string[]
}

export interface DbExports {
  exports: DbExport[]
  /** the saved connections tables can be exported to */
  destinations: { name: string; kind: string; label: string; default_schema: string }[]
  task_ready: boolean
}

/** A folder of a storage connection that holds files: a possible table. */
export interface StorageFolder {
  /** the folder's prefix in the bucket ("" = the top) */
  name: string
  files: number
  bytes: number
  /** the most common file format in it */
  format: "csv" | "json" | "parquet" | "avro" | null
  modified: string | null
}

export interface KafkaTopic {
  name: string
  partitions: number
  messages: number
}

export interface CdcCheck {
  /** every required check passes */
  ready: boolean
  checks: { key: string; label: string; ok: boolean; detail: string; fix: string | null }[]
}

export interface IngestionJobs {
  jobs: IngestionJob[]
  task_ready: boolean
  task_module: string
}

// ------------------------------------------------------------ users and sign-in
// the shape /api/auth answers, shared by every product
export type { AuthStatus, AuthUser as AppUser } from "@prooflix/ui/auth/api"

// ------------------------------------------------------------ alerts
export interface AlertChannelKind {
  kind: "email" | "slack" | "teams" | "webhook"
  label: string
  fields: { key: string; label: string; secret: boolean; required: boolean }[]
}

export interface AlertChannel {
  id: string
  kind: AlertChannelKind["kind"]
  name: string
  /** secrets are "********" */
  config: Record<string, string>
}

export interface AlertRuleIn {
  name: string
  enabled: boolean
  /** format: text with {fields}; regex: a regular expression */
  mode: "format" | "regex"
  pattern: string
  severity: "info" | "warning" | "critical"
  /** [] = every pipeline */
  pipelines: string[]
  /** [] = every channel */
  channels: string[]
  cooldown_seconds: number
}

export interface AlertRule extends AlertRuleIn {
  id: string
}

export interface AlertEvent {
  id: string
  at: string
  /** "monitoring": raised by a CPU or memory limit of the Monitoring product (no pipeline, task or run) */
  source?: "monitoring"
  rule: string
  severity: string
  pipeline: string
  run_id: string
  task: string
  line: string
  fields: Record<string, string>
  suppressed: number
  note?: string
  deliveries: Record<
    string,
    { channel: string; kind: string; status: "sending" | "sent" | "failed"; error?: string | null }
  >
}

/** A change AI Assist proposes to a workspace file to fix a failed run; saved only when the user applies it. */
export interface AiAssistFileChange {
  /** relative to the workspace */
  path: string
  reason: string
  before: string
  after: string
  /** the file's version when proposed, for the save's conflict check */
  modified: number
  /** for a pipeline's YAML: what the validator found wrong with the change */
  problems: string[]
}

export interface AiAssistRunFix {
  summary: string
  changes: AiAssistFileChange[]
  model: string
}

export interface AiAssistRunReply {
  answer: string
  model: string
}

export interface AiAssistRunHelp {
  diagnosis: string
  /** where the failure started, "task (pipeline)"; empty when unclear */
  failed_task: string
  steps: string[]
  confidence: "high" | "medium" | "low"
  model: string
}

// ---------------------------------------------------------------- sql
export interface SqlTable {
  /** table name inside its schema */
  name: string
  /** "main" (the workspace's own data), a project's schema, or "<catalog>.<schema>" such as "tenant1.bronze" */
  schema: string
  /** "tenant1" for three-level names (data/<catalog>/<schema>/), "" otherwise */
  catalog: string
  /** how to write it in SQL: "orders" in main, "my_project.orders", "tenant1.bronze.orders" */
  qualified: string
  /** file path: relative to the workspace, or "catalog/…" for the catalog folder */
  source: string
  /** the file is part of the workspace (a project's data), not the catalog folder */
  in_workspace: boolean
  row_count: number
  columns: { name: string; type: string }[]
}

export interface CatalogSchema {
  /** as written in SQL: "my_project" or "tenant1.bronze" */
  name: string
  /** "tenant1" for a schema inside a catalog folder, "" otherwise */
  catalog: string
  /** a project's data in the workspace, or the catalog folder */
  location: "workspace" | "catalog"
  /** project folder relative to the workspace; "" for the workspace's own data */
  project: string
  /** folder its tables come from; null when the project has no data/ folder */
  data_dir: string | null
  tables: SqlTable[]
}

export interface CatalogImportResult {
  schema: string
  /** the data folder the files were written to, relative to the workspace */
  folder: string
  tables: string[]
  created_schema: boolean
}

/** How a schema is dropped: hide it from the GUI (its data stays), or delete its tables' files. */
export type DropSchemaMode = "hide" | "delete"

export interface DropSchemaResult {
  schema: string
  mode: DropSchemaMode
  /** with mode "delete": the tables whose files were deleted */
  deleted_tables: string[]
}

export interface DropCatalogResult {
  catalog: string
  mode: DropSchemaMode
  /** the catalog's schemas that were hidden or deleted */
  schemas: string[]
  /** with mode "delete": qualified names ("tenant1.bronze.accounts") of the tables whose files were deleted */
  deleted_tables: string[]
}

export interface SqlResult {
  columns: string[]
  rows: unknown[][]
  row_count: number
  truncated: boolean
  elapsed_ms: number
}

/** AI Assist's answer about a failed SQL query */
/** AI Assist's query for what the user described in words (nothing run) */
export interface AiAssistSqlWrite {
  sql: string
  explanation: string
  /** sql is one read-only SELECT */
  runnable: boolean
  problem: string | null
  model: string
}

export interface AiAssistSqlFix {
  diagnosis: string
  explanation: string
  fixed_sql: string
  confidence: "high" | "medium" | "low"
  /** fixed_sql is one read-only SELECT */
  runnable: boolean
  problem: string | null
  model: string
}

// AI Assist on every screen: shared by every product
export type {
  AiAssistGeneralReply,
  AiAssistRunTurn,
  AiAssistSettingChange,
  AiAssistSettingsFix,
  AiAssistStatus,
} from "@prooflix/ui/ai-assist/api"

/** A file uploaded in the Ingestion tab (File upload) */
export interface UploadedFile {
  name: string
  bytes: number
  modified: string
}

/** A bronze table loaded from uploaded files: data/_uploads/<table>/, loaded by the job ``job`` */
export interface UploadedTable {
  table: string
  format: string | null
  files: UploadedFile[]
  job: string | null
}

export interface UploadResult {
  name: string
  bytes: number
  replaced: boolean
}

// ---------------------------------------------------------------- ingestion method cards
export interface MethodHour {
  runs: number
  failed: number
  rows: number
}

/** GET /api/ingestion/methods: one per method card */
export interface MethodStats {
  method: string
  /** its jobs (the shared folder: the pipelines that read it) */
  pipelines: number
  /** connections it can use */
  connections: number
  running: number
  continuous: number
  /** with a schedule switched on */
  scheduled: number
  /** with a schedule switched off */
  paused: number
  runs_24h: number
  failed_24h: number
  rows_24h: number
  last_run: { id: string; status: RunStatus; at: string } | null
  /** the soonest scheduled start of its pipelines, when any is scheduled */
  next_run: string | null
  /** the last 24 hours, oldest first */
  hours: MethodHour[]
}

// ------------------------------------------------------------ ingestion flows (/api/ingestion/flows)
/** Values may hold ${params.<name>} and ${tasks.<step>.output.<key>}. */
interface FlowStepBase {
  key: string
  description?: string | null
  /** the steps it waits for; null: the step before it; []: none (starts with the first) */
  after?: string[] | null
  retries?: number
  timeout_seconds?: number | null
}
export interface IngestFlowStep extends FlowStepBase {
  kind: "ingest"
  /** folder: the shared folder's sub-folders, read by its reader pipeline (Bronze) */
  method: "query" | "cdc" | "stream" | "files" | "folder"
  connection: string
  start_date?: string | null
  /** folder: the sub-folders, each into the bronze table of its name; []: all of them, new ones included */
  tables: JobTable[]
  /** folder: the pipeline that reads the shared folder */
  pipeline?: string | null
}
/** A pipeline's steps that are ingestion methods (``after`` is always a list there) */
export interface PipelineIngestSteps {
  steps: IngestFlowStep[]
  /** why they can't be changed here: made by another screen, no Ingestion tab, broken YAML */
  refused: string | null
  /** made by another screen: none of its steps can be changed or deleted here */
  generated: boolean
  /** its steps that run another pipeline */
  pipeline_steps: PipelineFlowStep[]
  /** pipelines that load the shared folder: run by an ingestion step instead */
  folder_readers: string[]
}
export interface CodeFlowStep extends FlowStepBase {
  kind: "code"
  /** module:function in the project's src/ */
  entrypoint: string
  arguments: Record<string, unknown>
}
export interface PipelineFlowStep extends FlowStepBase {
  kind: "pipeline"
  pipeline: string
  parameters: Record<string, unknown>
}
/** Rebuild the Object Model's fast-search indexes (prooflix.tasks.fast_search:rebuild) */
export interface SearchFlowStep extends FlowStepBase {
  kind: "search"
  /** object types; []: every published type with Fast search on */
  types: string[]
  /** from scratch; false: only the table's new Delta versions */
  full?: boolean
}
export type FlowStep = IngestFlowStep | CodeFlowStep | PipelineFlowStep | SearchFlowStep
export type FlowStepKind = FlowStep["kind"]

export interface FlowIn {
  name: string | null
  description: string | null
  /** declared like a pipeline's parameters */
  parameters: Record<string, Partial<ParameterSpec>>
  schedule: { cron: string; timezone: string; enabled: boolean } | null
  steps: FlowStep[]
}

export interface Flow extends Omit<FlowIn, "schedule"> {
  id: string
  name: string
  schedule: { cron: string; timezone: string; enabled: boolean; next_run: string | null } | null
  /** "" for the workspace root: code steps call functions in its src/ */
  project: string
  errors: string[]
}

export interface FlowPreview {
  yaml: string
  errors: string[]
}

export interface CatalogArgument {
  name: string
  type: "string" | "integer" | "number" | "boolean" | "date" | "list" | "object" | "any"
  required: boolean
  annotation: string | null
  default: unknown
  /** a default that is an expression, as written */
  default_text?: string | null
}

export interface CatalogFunction {
  entrypoint: string
  module: string
  name: string
  file: string
  line: number
  description: string | null
  arguments: CatalogArgument[]
  takes_ctx: boolean
  /** keys of its newest successful run's output; [] until it ran */
  outputs: string[]
}

export interface CatalogPipeline {
  id: string
  name: string
  description: string | null
  is_flow: boolean
  parameters: Record<string, Partial<ParameterSpec>>
}

export interface StepCatalog {
  project: string
  functions: CatalogFunction[]
  pipelines: CatalogPipeline[]
  problems: string[]
  ingest_ready: boolean
  /** Run workspace code and Run pipeline steps: they need the Pipelines tab too */
  can_code: boolean
  /** Rebuild fast search steps: they need the Object Model tab */
  can_search: boolean
  /** published object types with Fast search on */
  search_types: { api_name: string; table: string }[]
  /** pipelines a Shared folder step can run: they read the shared folder and can pick its sub-folders (Bronze) */
  folder_readers?: { id: string; name: string; source_dir: unknown; file_format: unknown }[]
}
